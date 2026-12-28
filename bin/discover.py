# -*- coding: utf-8 -*-
"""Finds cameras in the LoxBerry's own subnet: ONVIF WS-Discovery plus a check for RTSP video on port 554.

Only on request, only the own network (at most 254 addresses), never with a login. Whatever a device answers is
untrusted: only its sender address is used for suggestions, names are shortened and cleaned (the web UI escapes them).
"""
import ipaddress
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

GROUP = ("239.255.255.250", 3702)
LISTEN_S, CONNECT_S, TALK_S = 3.5, 0.7, 2.5
MAX_PACKETS, MAX_CAMERAS = 500, 40
RTSP_PORT, WEB_PORTS = 554, (80, 8080)

PROBE = ('<?xml version="1.0" encoding="UTF-8"?><e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
         'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
         'xmlns:dn="http://www.onvif.org/ver10/network/wsdl"><e:Header><w:MessageID>uuid:%s</w:MessageID>'
         '<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
         '<w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>'
         '<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>')

VENDORS = (("INSTAR", r"\binstar\b"), ("Hikvision", r"\bhikvision\b"), ("Dahua", r"\bdahua\b"), ("Amcrest", r"\bamcrest\b"),
           ("Reolink", r"\breolink\b"), ("Axis", r"\baxis\b"), ("Shelly", r"\bshelly"), ("eufy", r"\beufy\b"), ("Synology", r"\bsynology\b"))
NO_CAMERA = ("Synology",)            # offers a video stream (Surveillance Station) but is none
MACS = {"8c:85:80": "eufy"}          # Smart Innovation (Anker): only a guess

# picture addresses from the documentation of the makers; {w} = address of the web server, {ip} = address.
# INSTAR: wiki.instar.com "UltraHD Series CGI List"; Axis: developer.axis.com "Video streaming";
# Shelly: shelly-api-docs.shelly.cloud "Camera" (snapshot: tried with a S1CM-0DXW00); eufy: usual address, the app shows the real one;
# Reolink: support article 900000630706; Hikvision: "RTSP and HTTP URLs"; Dahua/Amcrest: Amcrest HTTP API
PATHS = {
    "INSTAR": (("Einzelbild", "{w}/snap.cgi?chn=11"), ("Videostrom", "rtsp://{ip}:554/livestream/11")),
    "Hikvision": (("Einzelbild", "{w}/ISAPI/Streaming/channels/1/picture"), ("Videostrom", "rtsp://{ip}:554/Streaming/Channels/101")),
    "Dahua": (("Einzelbild", "{w}/cgi-bin/snapshot.cgi?channel=1"),),
    "Amcrest": (("Einzelbild", "{w}/cgi-bin/snapshot.cgi?channel=1"),),
    "Reolink": (("Videostrom", "rtsp://{ip}:554/Preview_01_main"),),
    "Axis": (("Einzelbild", "{w}/axis-cgi/jpg/image.cgi"),),
    "Shelly": (("Einzelbild", "{w}/camera/0/snapshot"), ("Videostrom", "rtsp://{ip}:554/stream/0")),
    "eufy": (("Videostrom", "rtsp://{ip}:554/live0"),),
}


def clean(text, n=60):
    return re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in str(text or ""))).strip()[:n]


def vendor(text):
    return next((name for name, rx in VENDORS if re.search(rx, str(text or ""), re.I)), "")


# ------------------------------------------------------------------ own network

def parse_network(route, addr):
    """output of 'ip -4 route show default' and 'ip -o -4 addr' -> (own address, network) of the default interface"""
    m = re.search(r"^default .*?\bdev (\S+)", route, re.M)
    if not m:
        return None
    a = re.search(r"^\d+:\s+%s\s+inet (\d+\.\d+\.\d+\.\d+)/(\d+)" % re.escape(m.group(1)), addr, re.M)
    return limited(a.group(1), int(a.group(2))) if a else None


def limited(ip, prefix):
    """never more than the 254 addresses around the LoxBerry, never public addresses"""
    i = ipaddress.ip_interface("%s/%d" % (ip, max(24, prefix)))
    if not i.ip.is_private or i.ip.is_loopback:
        return None
    return str(i.ip), i.network


def own_network():
    exe = shutil.which("ip") or shutil.which("ip", path="/usr/sbin:/sbin:/usr/bin:/bin")
    if exe:
        try:
            run = lambda *a: subprocess.run([exe] + list(a), capture_output=True, text=True, timeout=5).stdout  # noqa: E731
            n = parse_network(run("-4", "route", "show", "default"), run("-o", "-4", "addr"))
            if n:
                return n
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(GROUP)                              # sends nothing, only picks the interface
            return limited(s.getsockname()[0], 24)
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ ONVIF

def parse_probe(data):
    """answer to the probe -> {"vendor", "model", "ports"} or None if it is no camera or unusable"""
    try:
        text = data.decode("utf-8")
        if "<!DOCTYPE" in text or "<!ENTITY" in text:
            return None
        tree = ET.fromstring(text)
    except (ValueError, ET.ParseError, RecursionError):
        return None
    for match in (e for e in tree.iter() if str(e.tag).rpartition("}")[2] == "ProbeMatch"):
        f = {}
        for e in match:
            f[str(e.tag).rpartition("}")[2]] = e.text or ""
        if "NetworkVideoTransmitter" not in f.get("Types", ""):      # printers, NAS and PCs answer as well
            continue
        scopes = {}
        for s in f.get("Scopes", "").split():
            m = re.match(r"onvif://www\.onvif\.org/(manufacturer|mfr|name|hardware)/(.+)$", s, re.I)
            if m:
                scopes.setdefault(m.group(1).lower(), clean(urllib.parse.unquote(m.group(2))))
        maker = scopes.get("manufacturer") or scopes.get("mfr") or ""
        name, hard = scopes.get("name", ""), scopes.get("hardware", "")
        ports = {int(p) for p in re.findall(r"https?://[^/\s:]+:(\d{1,5})/", f.get("XAddrs", ""))}
        return {"vendor": vendor(" ".join((maker, name, hard))) or maker, "model": hard or name, "ports": ports}
    return None


def onvif(own, net, listen=LISTEN_S):
    found = {}
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(own))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            s.bind((own, 0))
            s.settimeout(0.3)
            t0, sent, packets = time.time(), 0, 0
            while time.time() - t0 < listen and packets < MAX_PACKETS:
                if sent < 2 and time.time() - t0 >= sent * 0.8:       # UDP may get lost: ask twice
                    s.sendto((PROBE % uuid.uuid4()).encode(), GROUP)
                    sent += 1
                try:
                    data, (ip, _port) = s.recvfrom(65535)
                except socket.timeout:
                    continue
                packets += 1
                if ip in found or ip == own or ipaddress.ip_address(ip) not in net:
                    continue
                d = parse_probe(data)
                if d:
                    found[ip] = d
    except OSError:
        pass
    return found


# ------------------------------------------------------------------ ports

def is_open(ip, port):
    try:
        with socket.create_connection((ip, port), CONNECT_S):
            return True
    except OSError:
        return False


def talk(ip, port, request, limit=65536):
    """one request, at most TALK_S seconds and limit bytes"""
    out, end = b"", time.time() + TALK_S
    try:
        with socket.create_connection((ip, port), CONNECT_S) as s:
            s.sendall(request.encode())
            while len(out) < limit and time.time() < end:
                s.settimeout(max(0.05, end - time.time()))
                part = s.recv(8192)
                if not part:
                    break
                out += part
                if not request.startswith("GET") and b"\r\n\r\n" in out:
                    break
    except OSError:
        pass
    return out.decode("utf-8", "replace")


def is_rtsp(ip):
    return talk(ip, RTSP_PORT, "OPTIONS rtsp://%s:%d/ RTSP/1.0\r\nCSeq: 1\r\n\r\n" % (ip, RTSP_PORT), 4096).startswith("RTSP/1.")


def rtsp_paths(ip):
    """addresses of other makers this device knows, asked without a login. Many devices say 401 to everything: then this tells nothing"""
    def code(path):
        a = talk(ip, RTSP_PORT, "DESCRIBE rtsp://%s:%d%s RTSP/1.0\r\nCSeq: 1\r\nAccept: application/sdp\r\n\r\n" % (ip, RTSP_PORT, path), 200)
        return a[9:12] if a.startswith("RTSP/1.") else ""
    if code("/kennzeichen-gibt-es-nicht") not in ("400", "404"):
        return []
    paths = sorted({p.split(":554", 1)[1] for v in PATHS.values() for _l, p in v if p.startswith("rtsp")})
    return [{"label": "Videostrom", "url": "rtsp://%s:554%s" % (ip, p)} for p in paths if code(p) in ("200", "401")]


def macs():
    exe = shutil.which("ip") or shutil.which("ip", path="/usr/sbin:/sbin:/usr/bin:/bin")
    try:
        t = subprocess.run([exe, "-4", "neigh"], capture_output=True, text=True, timeout=5).stdout if exe else ""
    except (OSError, subprocess.SubprocessError):
        t = ""
    return {ip: mac.lower() for ip, mac in re.findall(r"^(\S+) .*?lladdr ([0-9a-fA-F:]{17})", t, re.M)}


def web_name(ip, port):
    """title and server name of the start page (no login)"""
    t = talk(ip, port, "GET / HTTP/1.0\r\nHost: %s\r\nConnection: close\r\n\r\n" % ip)
    head = re.search(r"^server:([^\r\n]*)", t.partition("\r\n\r\n")[0], re.I | re.M)
    title = re.search(r"<title[^>]*>([^<]{0,200})", t, re.I)
    return " ".join(m.group(1) for m in (title, head) if m)


# ------------------------------------------------------------------ result

def addresses(maker, ip, web_port, rtsp):
    """picture addresses worth trying; empty for makers without documented ones"""
    web = "http://%s%s" % (ip, "" if web_port == 80 else ":%d" % web_port) if web_port else ""
    return [{"label": label, "url": p.format(w=web, ip=ip)} for label, p in PATHS.get(maker, ())
            if (rtsp if p.startswith("rtsp") else web)]


def describe(ip, info, rtsp, mac=""):
    d = {"ip": ip, "onvif": bool(info), "rtsp": rtsp, "vendor": (info or {}).get("vendor", ""), "model": (info or {}).get("model", "")}
    special = (info or {}).get("ports", set()) - {80}                 # the ONVIF port usually delivers no pictures
    ports = [p for p in WEB_PORTS if is_open(ip, p)]
    port = next((p for p in ports if p not in special), ports[0] if ports else 0)
    if port and not d["vendor"]:
        d["vendor"] = vendor(web_name(ip, port))
    d["guess"] = not d["vendor"] and mac[:8] in MACS
    if d["guess"]:
        d["vendor"] = MACS[mac[:8]]
    d["web"] = "http://%s%s/" % (ip, "" if port == 80 else ":%d" % port) if port else ""
    d["camera"] = d["vendor"] not in NO_CAMERA
    d["urls"] = addresses(d["vendor"], ip, port, rtsp) or (rtsp_paths(ip) if rtsp and d["camera"] else [])
    return d


def discover(network=None):
    own, net = network or own_network() or (None, None)
    if not own:
        return {"ok": False, "error": "Das eigene Netz des LoxBerry lässt sich nicht bestimmen – Kamera bitte von Hand eintragen"}
    t0, cams = time.time(), {}
    listener = threading.Thread(target=lambda: cams.update(onvif(own, net)), daemon=True)
    listener.start()
    hosts = [str(h) for h in net.hosts() if str(h) != own]
    with ThreadPoolExecutor(64) as pool:
        video = [h for h, ok in zip(hosts, pool.map(lambda h: is_open(h, RTSP_PORT), hosts)) if ok]
        video = {h for h, ok in zip(video, pool.map(is_rtsp, video)) if ok}
        listener.join(LISTEN_S + 2)
        onv = dict(cams)
        ips = sorted(set(onv) | video, key=lambda i: (i not in onv, ipaddress.ip_address(i)))[:MAX_CAMERAS]
        mac = macs()
        out = list(pool.map(lambda i: describe(i, onv.get(i), i in video, mac.get(i, "")), ips))
        out.sort(key=lambda c: not c["camera"])
    return {"ok": True, "network": str(net), "seconds": round(time.time() - t0, 1), "cameras": out}
