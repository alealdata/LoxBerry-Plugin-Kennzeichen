# -*- coding: utf-8 -*-
"""Alarms of a camera over ONVIF: the plugin subscribes (PullPoint) and fetches the messages, the camera needs no address of the LoxBerry.

Requests go only to the host that is entered for the camera, whatever address its answers name. The password is never sent
in clear text (WS-Security digest or HTTP digest). Answers are untrusted: size limited, no DTD, names shortened.
"""
import base64
import calendar
import hashlib
import http.client
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

import discover

PORTS = (80, 8080, 8000, 8899, 2020, 5000)
LIMIT, HOLD_S, LIFE_S, LONG_S = 512 * 1024, 20, 120, 600       # length of a subscription: LONG_S if the camera accepts that
RETRY_S, DENIED_S, AGAIN_S = 60, 1800, 30                      # after a refused login long pauses: many cameras lock the user otherwise

SOAP = "http://www.w3.org/2003/05/soap-envelope"
WSA = "http://www.w3.org/2005/08/addressing"
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-"
TEV = "http://www.onvif.org/ver10/events/wsdl"
WSNT = "http://docs.oasis-open.org/wsn/b-2"

# what starts a recognition; the first match gives the name
KINDS = (("Fahrzeug", r"vehicle|\bcar\b|cardetect"), ("Person", r"people|person|human"),
         ("Linie überschritten", r"linedetector|crossed|linecross|tripwire"), ("Bereich betreten", r"fielddetector|objectsinside|intrusion|enter"),
         ("Alarmeingang", r"digitalinput"), ("Bewegung", r"motion"))
IGNORE = re.compile(r"tamper|audio|sound|dogcat|animal|/pet|face|visitor|scenechange|toodark|toobright|tooblurry|recording|monitoring|ptz|storage|relay", re.I)


class OnvifError(Exception):
    pass


class Denied(OnvifError):
    pass


class Silent(OnvifError):
    """connected, but no answer in time"""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


class Kept(http.client.HTTPConnection):
    """notices within a minute when the camera restarts or disappears while the plugin waits for an alarm"""
    def connect(self):
        super().connect()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, v in (("TCP_KEEPIDLE", 20), ("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 3)):
            if hasattr(socket, name):
                self.sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), v)


class KeptHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(Kept, req)


class Digest(urllib.request.HTTPDigestAuthHandler):
    """answers a camera once; the original tries a wrong password up to six times, and the camera locks the user"""
    answered = False

    def http_error_401(self, req, fp, code, msg, headers):
        if req.has_header("Authorization") or "digest" not in (headers.get("WWW-Authenticate") or "").lower():
            return None
        self.answered = True
        return self.retry_http_digest_auth(req, " ".join(v for v in headers.get_all("WWW-Authenticate") if v.lower().startswith("digest")))


def local(e):
    return str(e.tag).rpartition("}")[2]


def find(tree, name):
    return next((e for e in tree.iter() if local(e) == name), None) if tree is not None else None


def parse(data):
    text = data.decode("utf-8", "replace")
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise OnvifError("Antwort der Kamera ist kein ONVIF")
    try:
        return ET.fromstring(text.strip())
    except (ET.ParseError, ValueError, RecursionError):
        raise OnvifError("Antwort der Kamera ist kein ONVIF")


def security(user, password, shift=0, now=None, nonce=None):
    """WS-Security header; shift = clock of the camera minus own clock"""
    if not user:
        return ""
    nonce = nonce or os.urandom(16)
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime((time.time() if now is None else now) + shift))
    digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()
    return ('<o:Security xmlns:o="%swssecurity-secext-1.0.xsd" s:mustUnderstand="1"><o:UsernameToken><o:Username>%s</o:Username>'
            '<o:Password Type="%susername-token-profile-1.0#PasswordDigest">%s</o:Password>'
            '<o:Nonce EncodingType="%ssoap-message-security-1.0#Base64Binary">%s</o:Nonce>'
            '<u:Created xmlns:u="%swssecurity-utility-1.0.xsd">%s</u:Created></o:UsernameToken></o:Security>'
            % (WSSE, escape(user), WSSE, digest, WSSE, base64.b64encode(nonce).decode(), WSSE, created))


def events(tree):
    """messages of an answer -> [{"topic", "op", "source", "data"}]"""
    out = []
    for n in (e for e in tree.iter() if local(e) == "NotificationMessage"):
        topic = find(n, "Topic")
        body = next((e for e in n.iter() if local(e) == "Message" and len(e) and local(e[0]) != "Message"), None)
        if topic is None or not (topic.text or "").strip():
            continue
        def items(name):
            p = find(body, name)
            return {str(i.get("Name"))[:60]: str(i.get("Value"))[:80] for i in (p.iter() if p is not None else ()) if local(i) == "SimpleItem"}
        out.append({"topic": topic.text.strip()[:200], "op": (body.get("PropertyOperation") or "") if body is not None else "", "source": items("Source"), "data": items("Data")})
    return out[:200]


def kind(topic):
    if IGNORE.search(topic):
        return ""
    return next((name for name, r in KINDS if re.search(r, topic, re.I)), "")


class Edges:
    """from messages to alarms: only a beginning counts, not the state at the start of the subscription"""
    def __init__(self):
        self.on = {}

    def alarm(self, m, now=None):
        now, name = time.time() if now is None else now, kind(m["topic"])
        if not name or m["op"] == "Deleted":
            return ""
        key = (m["topic"], tuple(sorted(m["source"].items())))
        flags = [v.strip().lower() in ("true", "1") for v in m["data"].values() if v.strip().lower() in ("true", "false", "1", "0")]
        if len(self.on) > 500:
            self.on.clear()
        if flags and not any(flags):
            self.on.pop(key, None)
            return ""
        if not flags and name != "Linie überschritten":
            return ""
        last = self.on.get(key)
        self.on[key] = now
        if m["op"] == "Initialized":
            return ""
        return name if not flags or last is None or now - last > AGAIN_S else ""      # some cameras never report the end


class Client:
    def __init__(self, cam):
        p = urlsplit(cam["url"])
        self.host, self.user, self.password = p.hostname or "", cam.get("user") or "", cam.get("password") or ""
        if not self.host:
            raise OnvifError("Adresse der Kamera fehlt")
        self.shift, self.service, self.sub, self.refs = 0, "", "", ""
        self.life, self.until, self.prompt = LIFE_S, 0, False  # prompt: answers in time even if there is nothing to tell
        m = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        self.digest, self.way = Digest(m), ""                  # way: "http" or "ws", as soon as the camera has shown what it wants
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(), KeptHandler(), *([self.digest] if self.user else []))
        if self.user:
            m.add_password(None, "http://%s/" % self.netloc(80), self.user, self.password)
        self.passwords = m

    def netloc(self, port):
        return "%s:%d" % ("[%s]" % self.host if ":" in self.host else self.host, port)

    def own(self, address):
        """address from an answer -> the same path at the entered host"""
        p = urlsplit((address or "").strip())
        try:
            port = p.port or 80
        except ValueError:
            port = 80
        if p.scheme != "http" or not p.path.startswith("/") or re.search(r"[\s\"'<>]", address.strip()):
            raise OnvifError("Kamera nennt keine brauchbare ONVIF-Adresse")
        return "http://%s%s%s" % (self.netloc(port), p.path, "?" + p.query if p.query else "")

    def call(self, url, body, action="", login=True, timeout=8, refs=""):
        """with the login the camera asks for, never both at once: an INSTAR refuses the one in the message although the other is right"""
        if not login or not self.user:
            return self.send(url, body, action, False, timeout, refs)
        if self.way != "ws":
            self.digest.answered = False
            try:
                tree = self.send(url, body, action, False, timeout, refs)
                self.way = "http" if self.digest.answered else self.way
                return tree
            except Denied:
                if self.digest.answered or self.way:
                    raise
        tree = self.send(url, body, action, True, timeout, refs)
        self.way = "ws"
        return tree

    def send(self, url, body, action, ws, timeout, refs):
        head = '<a:Action>%s</a:Action><a:MessageID>urn:uuid:%s</a:MessageID><a:To>%s</a:To>' % (action, uuid.uuid4(), escape(url)) if action else ""
        x = '<?xml version="1.0" encoding="UTF-8"?><s:Envelope xmlns:s="%s" xmlns:a="%s"><s:Header>%s%s%s</s:Header><s:Body>%s</s:Body></s:Envelope>' % (
            SOAP, WSA, head, refs, security(self.user, self.password, self.shift) if ws else "", body)
        if self.user:
            self.passwords.add_password(None, "http://%s/" % urlsplit(url).netloc, self.user, self.password)
        r = urllib.request.Request(url, x.encode(), {"Content-Type": "application/soap+xml; charset=utf-8" + ('; action="%s"' % action if action else "")})
        try:
            with self.opener.open(r, timeout=timeout) as f:
                tree = parse(f.read(LIMIT))
        except urllib.error.HTTPError as e:
            data = e.read(LIMIT)
            if e.code in (401, 403) or re.search(rb"NotAuthorized|FailedAuthentication", data, re.I):
                raise Denied("Kamera lehnt die Anmeldung über ONVIF ab. Manche Kameras brauchen dafür einen eigenen ONVIF-Benutzer")
            raise OnvifError("Kamera meldet Fehler %d" % e.code)
        except ValueError:                                     # urllib: unknown kind of login
            raise Denied("Kamera verlangt eine Anmeldung, die das Plugin nicht unterstützt")
        except (socket.timeout, TimeoutError):                 # while waiting for the answer; a failed connection is an URLError
            raise Silent("Kamera antwortet nicht (TimeoutError)")
        except (OSError, EOFError) as e:
            raise OnvifError("Kamera antwortet nicht (%s)" % type(getattr(e, "reason", e)).__name__)
        except Exception as e:                                 # http.client: broken answer
            raise OnvifError("Antwort der Kamera unbrauchbar (%s)" % type(e).__name__)
        fault = find(tree, "Fault")
        if fault is not None:
            t = " ".join(ET.tostring(fault, encoding="unicode").split())
            if re.search(r"NotAuthorized|FailedAuthentication", t, re.I):
                raise Denied("Kamera lehnt die Anmeldung über ONVIF ab. Manche Kameras brauchen dafür einen eigenen ONVIF-Benutzer")
            raise OnvifError("Kamera meldet einen ONVIF-Fehler")
        return tree

    def ports(self):
        """the camera itself says which port it is, otherwise the usual ones"""
        out = []
        try:
            fam = socket.AF_INET6 if ":" in self.host else socket.AF_INET
            with socket.socket(fam, socket.SOCK_DGRAM) as s:
                s.settimeout(1.5)
                s.connect((self.host, 3702))
                s.send((discover.PROBE % uuid.uuid4()).encode())
                out = sorted((discover.parse_probe(s.recv(65535)) or {}).get("ports") or ())
        except OSError:
            pass
        return out + [p for p in PORTS if p not in out]

    def locate(self):
        """finds the service and reads the clock"""
        for port in self.ports():
            try:
                with socket.create_connection((self.host, port), 1.5):
                    pass
                url = "http://%s/onvif/device_service" % self.netloc(port)
                t = self.call(url, '<GetSystemDateAndTime xmlns="http://www.onvif.org/ver10/device/wsdl"/>', login=False, timeout=5)
            except (OSError, OnvifError):
                continue
            if find(t, "GetSystemDateAndTimeResponse") is not None:
                self.device = url
                self.clock(t)
                break
        else:
            raise OnvifError("Kein ONVIF gefunden. In der Kamera einschalten")

    def connect(self):
        """finds the service, subscribes"""
        self.locate()
        body = '<GetCapabilities xmlns="http://www.onvif.org/ver10/device/wsdl"><Category>Events</Category></GetCapabilities>'
        e = find(find(self.call(self.device, body), "Events"), "XAddr")
        if e is None:
            raise OnvifError("Kamera meldet keine Alarme über ONVIF")
        self.service = self.own(e.text)
        create = lambda s: self.call(self.service, '<CreatePullPointSubscription xmlns="%s"><InitialTerminationTime>PT%dS</InitialTerminationTime></CreatePullPointSubscription>' % (TEV, s),  # noqa: E731
                                     TEV + "/EventPortType/CreatePullPointSubscriptionRequest")
        self.life = LONG_S
        try:
            t = create(LONG_S)
        except (Denied, Silent):
            raise
        except OnvifError:                                     # too long for this camera
            self.life = LIFE_S
            t = create(LIFE_S)
        ref = find(t, "SubscriptionReference")
        a, p = find(ref, "Address"), find(ref, "ReferenceParameters")
        self.sub = self.own(a.text) if a is not None and a.text else self.service
        self.refs = "".join(ET.tostring(c, encoding="unicode") for c in (p if p is not None else ()))[:4000]
        self.life = self.granted(t)                            # some cameras shorten it: renew in time, not after every message
        self.until = time.time() + self.life

    def granted(self, tree):
        """how long the subscription really lasts; without a usable answer the short time"""
        try:
            a, b = [calendar.timegm(time.strptime(find(tree, k).text.strip()[:19], "%Y-%m-%dT%H:%M:%S")) for k in ("CurrentTime", "TerminationTime")]
        except (AttributeError, ValueError, OverflowError):
            return min(self.life, LIFE_S)
        return b - a if 20 <= b - a <= self.life else min(self.life, LIFE_S)

    def clock(self, tree):
        try:
            u = find(tree, "UTCDateTime")
            v = [int(find(u, k).text) for k in ("Year", "Month", "Day", "Hour", "Minute", "Second")]
            self.shift = calendar.timegm(tuple(v) + (0, 0, 0)) - time.time()
        except (AttributeError, TypeError, ValueError, OverflowError):
            self.shift = 0

    def pull(self, hold=HOLD_S, limit=0):
        """Some cameras (INSTAR) answer only when there is something to tell, however short the time they are asked to wait, and they do not
        answer anything else about the subscription meanwhile. So the question stays open nearly as long as the subscription lasts"""
        t0 = time.time()
        t = self.call(self.sub, '<PullMessages xmlns="%s"><Timeout>PT%dS</Timeout><MessageLimit>50</MessageLimit></PullMessages>' % (TEV, hold),
                      TEV + "/PullPointSubscription/PullMessagesRequest", timeout=limit or (hold + 10 if self.prompt else max(hold + 10, self.until - t0 - 5)), refs=self.refs)
        out = events(t)
        if not out and hold * 0.8 < time.time() - t0 < hold + 10:
            self.prompt = True
        if self.until - time.time() < self.life / 2:
            r = self.call(self.sub, '<Renew xmlns="%s"><TerminationTime>PT%dS</TerminationTime></Renew>' % (WSNT, self.life),
                          WSNT.replace("/b-2", "/bw-2") + "/SubscriptionManager/RenewRequest", refs=self.refs)
            self.until = time.time() + self.granted(r)
        return out

    def close(self):
        if self.sub:
            try:
                self.call(self.sub, '<Unsubscribe xmlns="%s"/>' % WSNT, WSNT.replace("/b-2", "/bw-2") + "/SubscriptionManager/UnsubscribeRequest", timeout=3, refs=self.refs)
            except OnvifError:
                pass
            self.sub = ""


def key(cam):
    return tuple(str(cam.get(k) or "") for k in ("url", "user", "password"))


class Listener(threading.Thread):
    """one camera: subscription in the background, on_alarm(camera id, kind) at every beginning of an alarm"""
    def __init__(self, cam, on_alarm, log):
        super().__init__(daemon=True)
        self.cam, self.key, self.on_alarm, self.log = cam, key(cam), on_alarm, log
        self.halt, self.state = threading.Event(), {"ok": False, "text": "verbindet …", "last": 0, "kind": "", "again": 0, "waited": 0}      # again: subscriptions that ended, waited: longest silence after which something arrived

    def stop(self):
        self.halt.set()

    def run(self):
        said, edges = None, Edges()                            # said: None nothing yet, "" connected, "…" just lost, otherwise the error
        while not self.halt.is_set():
            c, wait = None, RETRY_S
            try:
                c = Client(self.cam)
                c.connect()
                self.state.update(ok=True, text="verbunden")
                if said not in ("", "…"):
                    self.log("INFO", "%s: ONVIF-Alarm verbunden" % self.cam["id"])
                said = ""
                while not self.halt.is_set():
                    t0 = time.time()
                    got = c.pull()
                    took = int(time.time() - t0)
                    if got and took > self.state["waited"]:
                        if took > HOLD_S + 10 >= self.state["waited"]:
                            self.log("INFO", "%s: ONVIF-Alarm: Kamera antwortet nur bei Ereignissen, die Verbindung bleibt auch bei Ruhe bestehen" % self.cam["id"])
                        self.state["waited"] = took
                    for m in got:
                        name = edges.alarm(m)
                        if name and not self.halt.is_set():
                            self.state.update(last=int(time.time()), kind=name)
                            self.on_alarm(self.cam["id"], name)
                    if time.time() - t0 < 1:                   # this camera answers at once instead of waiting
                        self.halt.wait(1)
            except OnvifError as e:
                if isinstance(e, Denied):
                    wait = DENIED_S
                lost = said == ""
                self.state.update(ok=False, text=str(e))
                if said != str(e) and not lost:
                    self.log("WARNING", "%s: ONVIF-Alarm: %s" % (self.cam["id"], e))
                if lost:                                       # subscriptions end now and then: reconnect at once, report only if that fails
                    said, wait = "…", 1
                    self.state["again"] += 1
                    if isinstance(e, Silent):                  # it would not answer to that either; the old subscription ends by itself
                        c.sub = ""
                else:
                    said = str(e)
            except Exception as e:
                self.state.update(ok=False, text="Fehler: %s" % type(e).__name__)
                self.log("ERROR", "%s: ONVIF-Alarm: %s" % (self.cam["id"], type(e).__name__))
            finally:
                if c:
                    c.close()
            self.halt.wait(wait)


def test(cam):
    """for the web page: connects once and shows what the camera reports"""
    c = Client(cam)
    try:
        c.connect()
        seen = {}
        try:
            for m in c.pull(3, 8):
                seen.setdefault(m["topic"], kind(m["topic"]))
        except Silent:                                         # nothing to tell, but the subscription has worked
            c.sub = ""
        return {"ok": True, "port": urlsplit(c.device).port, "topics": [{"topic": t, "kind": k} for t, k in sorted(seen.items())][:40]}
    finally:
        c.close()
