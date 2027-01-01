# -*- coding: utf-8 -*-
"""Spoken messages: a text goes to a virtual text input of the Miniserver, which is connected to the TTS input of an Audio Player.

Settings "tts": {"enabled", "ms", "zones": [{"id", "name", "input"}], "events": [{"event", "zones": [ids], "text"}], "skip": [vehicle ids],
                 "quiet": {"enabled", "times": [{"days": [0..6, 0 = Monday], "from": "21:00", "to": "07:00"}]}}
Loxone turns the text into speech on the internet: plates are therefore never spoken.
The Miniserver login is the one entered in LoxBerry. After a refusal there is a pause, otherwise the Miniserver would lock the LoxBerry out.
"""
import base64
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

import plates

TIMEOUT, OLD_S, DENIED_S = 8, 120, 900
MAX_TEXT = 200
EVENTS = {
    "arrived": "{name} ist eingetroffen", "left": "{name} ist weggefahren",
    "stopped": "{name} ist da", "delivered": "{name} hat etwas zugestellt", "passed": "{name} ist vorbeigefahren, heute ist nichts dabei",
    "here": "{kategorie}: {name} ist da", "gone": "{kategorie}: {name} war da",
    "unknown": "Ein unbekanntes Fahrzeug ist in der Einfahrt",
    "blocked": "Das Tor bleibt zu. {grund}",
    "waste": "Morgen wird abgeholt: {name}. Bitte hinausstellen", "waste_done": "Die Müllabfuhr war da. Die Tonne kann herein",
}


class SpeechError(Exception):
    pass


class Denied(SpeechError):
    pass


def minutes(t):
    m = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", str(t or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def is_quiet(quiet, now=None):
    """a time past midnight belongs to the day on which it began; from = to means the whole day"""
    if not (quiet or {}).get("enabled"):
        return False
    t = time.localtime(now)
    day, m = t.tm_wday, t.tm_hour * 60 + t.tm_min
    for q in quiet.get("times") or []:
        a, b, days = minutes(q.get("from")), minutes(q.get("to")), q.get("days") or []
        if a is None or b is None:
            continue
        if a < b:
            if day in days and a <= m < b:
                return True
        elif day in days and (m >= a or a == b) or a != b and (day - 1) % 7 in days and m < b:
            return True
    return False


def compose(template, event, name="", category="", plate_list=()):
    """a name that is a plate is replaced: the text leaves the house"""
    key = plates.normalize(name)
    if key and any(key == plates.normalize(p) for p in plate_list if p):
        name = "Ein eingetragenes Fahrzeug"
    text = (template or EVENTS[event]).replace("{name}", str(name)).replace("{kategorie}", str(category or "Besuch")).replace("{grund}", str(category))
    text = text.replace("{zeit}", time.strftime("%H:%M"))
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f|/\\<>%#?&]", " ", text)).strip()[:MAX_TEXT]        # "|" would choose a language


def differ(text, last):
    """the input only reacts to a change: the same sentence again gets another ending, which cannot be heard"""
    text = text.rstrip(".! ")
    return text + ("!" if last == text + "." else ".")


def miniserver(general, nr):
    for n, m in ((general or {}).get("Miniserver") or {}).items():
        if str(n) != str(nr) or not isinstance(m, dict) or not m.get("Ipaddress"):
            continue
        tls = str(m.get("Preferhttps") or "").lower() in ("1", "true", "on") or m.get("Transport") == "https"
        host, port = str(m["Ipaddress"]), m.get("Porthttps") if tls else m.get("Port")
        user = m.get("Admin_raw") or urllib.parse.unquote(str(m.get("Admin") or ""))
        pw = m.get("Pass_raw") or urllib.parse.unquote(str(m.get("Pass") or ""))
        return {"base": "%s://%s%s" % ("https" if tls else "http", "[%s]" % host if ":" in host else host, ":%s" % port if port else ""),
                "auth": "Basic " + base64.b64encode(("%s:%s" % (user, pw)).encode("utf-8")).decode("ascii")}
    raise SpeechError("Miniserver %s ist im LoxBerry nicht eingetragen" % nr)


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None                                      # the login must not travel to another address


def send(ms, name, text):
    """writes the text into the virtual text input"""
    q = lambda s: urllib.parse.quote(s, safe="")  # noqa: E731
    req = urllib.request.Request("%s/dev/sps/io/%s/%s" % (ms["base"], q(name), q(text)), headers={"Authorization": ms["auth"], "User-Agent": "LoxBerry-Kennzeichen"})
    missing = "Der Miniserver kennt den Texteingang „%s“ nicht, oder der Benutzer darf ihn nicht bedienen" % name
    try:
        with urllib.request.build_opener(_Stay).open(req, timeout=TIMEOUT) as r:
            body = r.read(4000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise Denied("Der Miniserver lehnt die Anmeldung ab. Zugang im LoxBerry unter „Miniserver“ prüfen") from None
        raise SpeechError(missing if e.code in (404, 500) else "Miniserver antwortet mit HTTP %d" % e.code) from None
    except (urllib.error.URLError, OSError) as e:
        why = getattr(e, "reason", e)
        raise SpeechError("Das Zertifikat des Miniservers passt nicht zur eingetragenen Adresse" if isinstance(why, ssl.SSLError)
                          else "Miniserver nicht erreichbar (%s)" % type(why).__name__) from None
    m = re.search(r'Code"?\s*[=:]\s*"?(\d+)', body, re.I)
    if not m or m.group(1) != "200":
        raise SpeechError(missing)


def clean(tts):
    """only complete zones and known events"""
    zones = [{"id": z["id"], "name": str(z.get("name") or z["input"]), "input": str(z["input"])} for z in tts.get("zones") or []
             if isinstance(z, dict) and isinstance(z.get("id"), int) and z.get("input")]
    ids = {z["id"] for z in zones}
    events = {e["event"]: {"zones": [i for i in e.get("zones") or [] if i in ids], "text": str(e.get("text") or "")}
              for e in tts.get("events") or [] if isinstance(e, dict) and e.get("event") in EVENTS}
    return zones, events
