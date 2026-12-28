# -*- coding: utf-8 -*-
"""Sharpness of the picture: the plugin lets the camera focus, checks the result itself and keeps the best setting.

Ways to the camera: INSTAR (param.cgi), ONVIF (imaging service) or an own address. Requests go only to the host of the
camera. Zoom and direction are never touched.
"""
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import onvif
import worker

SETTLE_S, STEP_S = 8, 2                                        # after the autofocus, after one step
STEPS_MAX = 14
BETTER = 1.03                                                  # less is noise of the measurement


class FocusError(Exception):
    pass


class Refused(FocusError):
    pass


NO_RIGHT = ("Kamera erlaubt diesem Benutzer das Scharfstellen nicht. Trage unten einen eigenen Zugang zum Steuern ein "
            "oder gib dem Benutzer in der Kamera das Recht zum Steuern")


def settings(cam):
    f = cam.get("focus")
    return f if isinstance(f, dict) else {}


def account(cam):
    """the own access for controlling if one is entered, otherwise the one for the pictures"""
    f = settings(cam)
    return (f["user"], f.get("password") or "") if f.get("user") else (cam.get("user") or "", cam.get("password") or "")


def with_account(cam):
    user, pw = account(cam)
    return dict(cam, user=user, password=pw)


def way(cam):
    how = settings(cam).get("how")
    if how in ("instar", "onvif", "url"):
        return how
    p = urlsplit(cam["url"])
    return "instar" if "snap.cgi" in p.path or p.path.startswith("/livestream/") else "onvif"


class Http:
    def __init__(self, cam):
        self.cam, p = cam, urlsplit(cam["url"])
        self.host = p.hostname or ""
        if not self.host:
            raise FocusError("Adresse der Kamera fehlt")
        self.base = "%s://%s" % (p.scheme, p.netloc) if p.scheme in ("http", "https") else "http://%s" % (
            "[%s]" % self.host if ":" in self.host else self.host)

    def get(self, url):
        user, pw = account(self.cam)
        m = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        m.add_password(None, url, user, pw)
        login = [worker.DigestOnce(m), worker.BasicOnce(m)] if user else []
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({}), onvif.NoRedirect(), *login).open(url, timeout=8) as r:
                return r.read(65536).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise Refused(NO_RIGHT)
            raise FocusError("Kamera meldet beim Scharfstellen Fehler %d" % e.code)
        except Exception as e:                                 # noqa: BLE001 - never show the address, it may hold a login
            if "digest" in str(e).lower() or "401" in str(e):
                raise Refused(NO_RIGHT)
            raise FocusError("Kamera antwortet nicht auf das Scharfstellen (%s)" % type(getattr(e, "reason", e)).__name__)

    def position(self):
        return None


class Instar(Http):
    def cmd(self, query):
        text = self.get(self.base + "/param.cgi?" + query)
        v = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', text))
        code = v.get("response", "200")
        if code in ("401", "403"):
            raise Refused(NO_RIGHT)
        if code != "200" or "[Error]" in text:
            raise FocusError("Kamera kennt den Befehl zum Scharfstellen nicht (%s)" % code[:10])
        return v

    def autofocus(self):
        self.cmd("cmd=ptzctrl&act=autofocus")

    def position(self):
        """1–100 or None if the camera does not tell"""
        try:
            n = int(self.cmd("cmd=getptzstate").get("focus", ""))
        except Refused:
            raise
        except (FocusError, ValueError):
            return None
        return n if 1 <= n <= 100 else None

    def go(self, n):
        self.cmd("cmd=gotorelposition&focus=%d" % n)

    def test(self):
        n = self.position()
        return "Zugang klappt. Fokus steht auf %d %%" % n if n else "Zugang klappt. Die Kamera nennt ihren Fokus nicht, das Plugin nutzt nur ihren Autofokus"


class Address(Http):
    """an address the user has entered; the login goes only to the camera itself"""
    def autofocus(self):
        url = str(settings(self.cam).get("url") or "")
        p = urlsplit(url)
        if p.scheme not in ("http", "https") or p.hostname != self.host or "@" in p.netloc:
            raise FocusError("Die eigene Adresse muss zur selben Kamera führen")
        self.get(url)

    def test(self):
        return "Eine eigene Adresse lässt sich nur durch Scharfstellen testen"


TIMG, TRT, TT = "http://www.onvif.org/ver20/imaging/wsdl", "http://www.onvif.org/ver10/media/wsdl", "http://www.onvif.org/ver10/schema"


class Onvif(Http):
    def prepare(self):
        c = onvif.Client(with_account(self.cam))
        c.locate()
        caps = c.call(c.device, '<GetCapabilities xmlns="http://www.onvif.org/ver10/device/wsdl"><Category>All</Category></GetCapabilities>')
        img, media = (onvif.find(onvif.find(caps, k), "XAddr") for k in ("Imaging", "Media"))
        if img is None or media is None:
            raise FocusError("Kamera lässt sich über ONVIF nicht scharfstellen")
        profile = onvif.find(c.call(c.own(media.text), '<GetProfiles xmlns="%s"/>' % TRT), "VideoSourceConfiguration")
        token = onvif.find(profile, "SourceToken")
        if token is None or not re.match(r"^[\w.:\-]{1,80}$", token.text or ""):
            raise FocusError("Kamera nennt über ONVIF keine Bildquelle")
        return c, c.own(img.text), "<VideoSourceToken>%s</VideoSourceToken>" % token.text

    def ask(self, change):
        try:
            c, url, token = self.prepare()
            if onvif.find(c.call(url, '<GetImagingSettings xmlns="%s">%s</GetImagingSettings>' % (TIMG, token)), "Focus") is None:
                raise FocusError("Kamera hat keinen steuerbaren Fokus")
            if change:
                c.call(url, '<SetImagingSettings xmlns="%s">%s<ImagingSettings><Focus xmlns="%s"><AutoFocusMode>AUTO</AutoFocusMode></Focus></ImagingSettings></SetImagingSettings>' % (TIMG, token, TT))
        except onvif.Denied:
            raise Refused(NO_RIGHT)
        except onvif.OnvifError as e:
            raise FocusError(str(e))

    def autofocus(self):
        self.ask(True)

    def test(self):
        self.ask(False)
        return "Zugang klappt. Die Kamera hat einen steuerbaren Fokus"


def control(cam):
    return {"instar": Instar, "onvif": Onvif, "url": Address}[way(cam)](cam)


def run(cam, measure, stop=lambda: False, sleep=time.sleep, ctl=None):
    """measure() -> sharpness or None. -> {"before", "after", "better"}; the best setting found stays, also after an error"""
    c = ctl or control(cam)
    before = measure()
    if not before:
        raise FocusError("Das Bild ist zu dunkel oder zu leer, um die Schärfe zu messen")
    start = c.position()
    best, how, auto_ok = before, start, False                  # how: position, or "auto" for the result of the autofocus
    try:
        c.autofocus()
        auto_ok = True
        sleep(SETTLE_S)
        after = measure() or 0
        if after > best * BETTER:
            best, how = after, "auto"
    except Refused:
        raise
    except FocusError:
        if start is None:
            raise
        after = 0
    at = c.position() if auto_ok else start
    if start is None:                                          # nothing to compare: the camera has decided
        return {"before": before, "after": after, "better": after > before * BETTER}
    try:
        if how != "auto" and at is not None:                   # the autofocus did not help: search by hand from the old place
            middle, n = start, 0
            for step in (5, 2):
                for sign in (1, -1):
                    p = middle + sign * step
                    while 1 <= p <= 100 and n < STEPS_MAX and not stop():
                        n += 1
                        c.go(p)
                        at = p
                        sleep(STEP_S)
                        v = measure() or 0
                        if v <= best * BETTER:
                            break
                        best, how, p = v, p, p + sign * step
                    if how != middle:
                        middle = how
                        break
    finally:
        if how != "auto" and how != at:
            c.go(how)
            sleep(STEP_S)
    return {"before": before, "after": best, "better": best > before * BETTER}
