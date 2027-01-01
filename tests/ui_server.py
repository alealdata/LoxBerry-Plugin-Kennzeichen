"""Serves the web UI with a fake ajax.php for a browser check: python tests/ui_server.py <plugin dir> [port] [picture] [--empty]
--empty starts without cameras and vehicles (first setup); saving works in memory."""
import json, os, re, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

WRONG = {}
FL = {"ts": 0}
TU = {}
ST = {"ts": 0}                 # test with the phone
SITE = {"sky": "day", "locked": 1798800000, "seen": [{"k": "1798767000_aaaaaaaa", "ts": 1798767000, "light": "dark", "pos": [.3, .7], "rise": 125, "dark": .08, "why": "Kein eigenes Auto", "pic": 1}, {"k": "1798767100_bbbbbbbb", "ts": 1798767100, "light": "day", "pos": [.3, .7], "rise": 66, "dark": .68, "why": "<b>Enyaq</b>: Kennzeichen fehlt", "pic": 0}], "lights": {"dark": {"now": {"need": 45, "gap": 70}, "own": False, "best": {"need": 72, "gap": 40}, "ts": 1798769960}, "light": {"now": {"need": 45, "gap": 70}, "own": False, "best": None, "ts": 0}, "day": {"now": {"need": 60, "gap": 50}, "own": True, "best": {"need": 60, "gap": 50}, "ts": 1798769960}},
        "spots": {"1 open": {"dark": {"ts": 1798769960, "pos": [.6, .5], "plate": [.55, .6, .06], "rise": 96, "dark": .1, "pic": 5}}}}
EMPTY = "--empty" in sys.argv
if EMPTY:
    sys.argv.remove("--empty")
WEB = os.path.join(sys.argv[1], "webfrontend", "htmlauth")
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8766
PIC = sys.argv[3] if len(sys.argv) > 3 else ""
CFG = {"enabled": True, "mqtt": {"enabled": True, "prefix": "kennzeichen"}, "udp": {"enabled": True, "ms": "1", "port": 7072}, "trigger_key": "abc123",
       "recognition": {"seconds": 12, "interval": 1.0, "threads": 2, "min_hits": 2, "min_conf": 0.85, "tolerant": True}, "hold_seconds": 10, "repeat_minutes": 2,
       "keep_unknown": False, "courier": {"enabled": True, "lettering": True, "off": [8], "own": [{"no": 21, "name": "Gurkerl", "words": ["gurkerl"], "category": "Zusteller"}, {"no": 24, "name": "Huber", "words": ["Müllabfuhr Huber"], "category": "Müllabfuhr"}]}, "notify": {"enabled": True, "camera": True, "worker": True, "waste": True}, "pictures": {"days": 7}, "journal": {"days": 0}, "consent": {"ask": EMPTY, "info": {"ts": 0 if EMPTY else 1798460000, "info_text": 1, "user": "<b>admin</b>", "version": "0.9.5"}, "plates": 0, "unknown": 0, "tts": 0}, "tts": {"enabled": False, "ms": "1", "zones": [], "events": [], "skip": [], "quiet": {"enabled": True, "times": [{"days": [0, 1, 2, 3, 4, 5, 6], "from": "21:00", "to": "07:00"}]}}, "waste": {"enabled": True, "place": "", "hour": 18},
       "cameras": [{"id": "einfahrt", "name": "Einfahrt", "url": "http://192.168.1.20/snap.cgi", "user": "x", "password": "********", "roi": None}],
       "vehicles": [{"id": 1, "name": "Enyaq", "plate": "RI-123AB", "enabled": True}, {"id": 2, "name": "Combo", "plate": "RI-456CD", "enabled": True}]}

CFG.update(woist={"enabled": False, "prefix": "woist", "book": True, "drivers": []}, shelly={"enabled": False, "start": []})
SCAN = {"ts": 0}
CFG["phones"] = {"enabled": False, "list": []}
CFG["consent"]["phones"] = 0
HTML = os.path.join(sys.argv[1], "webfrontend", "html")
if EMPTY:
    CFG.update(cameras=[], vehicles=[])
CAMS = [{"ip": "192.168.1.20", "onvif": True, "rtsp": True, "vendor": "INSTAR", "model": "IN-9420-2K", "urls": [
            {"label": "Einzelbild", "url": "http://192.168.1.20/snap.cgi?chn=11"}, {"label": "Videostrom", "url": "rtsp://192.168.1.20:554/livestream/11"}]},
        {"ip": "192.168.1.31", "onvif": True, "rtsp": False, "vendor": "<img src=x onerror=alert(1)>", "model": "\"><b>x</b>", "urls": []},
        {"ip": "192.168.1.32", "onvif": False, "rtsp": True, "vendor": "", "model": "", "urls": []},
        {"ip": "192.168.1.38", "onvif": False, "rtsp": True, "vendor": "Shelly", "model": "", "web": "http://192.168.1.38/", "camera": True, "urls": [
            {"label": "Einzelbild", "url": "http://192.168.1.38/camera/0/snapshot"}, {"label": "Videostrom", "url": "rtsp://192.168.1.38:554/stream/0"}]},
        {"ip": "192.168.1.92", "onvif": False, "rtsp": True, "vendor": "eufy", "guess": True, "model": "", "camera": True, "urls": [{"label": "Videostrom", "url": "rtsp://192.168.1.92:554/live0"}]},
        {"ip": "192.168.1.25", "onvif": False, "rtsp": True, "vendor": "Synology", "model": "", "web": "http://192.168.1.25/", "camera": False, "urls": []}]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, b, ctype="application/json"):
        b = b.encode() if isinstance(b, str) else b
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = urlparse(self.path)
        if p.path in ("/", "/index.html", "/index.php"):
            tab = parse_qs(p.query).get("tab", ["overview"])[0]
            return self.send("<!doctype html><meta charset=utf-8><meta name=viewport content=width=device-width><body><link rel=stylesheet href=ui.css><div id=kz-app><div id=kz-status></div><div id=kz-root></div></div><div id=kz-toast></div>"
                             "<script>window.onerror=function(m,s,l){document.title='JSERR '+m+' @'+l};const TAB=%s;const TRIGGER_BASE='http://lb/plugins/kennzeichen/trigger.php';"
                             "const MINISERVERS={'1':{name:'MS Haus',ip:'192.168.1.5'}};const PLUGIN_VERSION='0.4.0';</script><script src=ui.js></script>" % json.dumps(tab), "text/html; charset=utf-8")
        if p.path == "/lichthupe.php":
            page = open(os.path.join(WEB, "lichthupe.php"), encoding="utf-8").read().split("?>", 1)[1]
            return self.send(re.sub(r"<\?=.*?\?>", "1", page, flags=re.S), "text/html; charset=utf-8")
        if p.path == "/handy.php":
            page, test = open(os.path.join(HTML, "handy.php"), encoding="utf-8").read(), "p=test" in p.query
            page = page.split("?>", 1)[1]
            page = page[:page.index("<?php if (!$phone)")] + page[page.index("<?php else: ?>") + 14:]
            css = "".join("<style>%s</style>" % open(os.path.join(WEB, f), encoding="utf-8").read() for f in ("ui.css", "lichthupe.css"))
            page = page.replace("<?= $css('ui.css') . $css('lichthupe.css') ?>", css).replace("<?= json_encode($phone['key'], $js) ?>", '"abc"')
            page = re.sub(r"<\?= \$test \? '(.*?)' : 'Meine Autos' \?>", lambda m: m.group(1).replace("' . h($phone['key']) . '", "abc") if test else "Meine Autos", page)
            a, b = page.index("<?php if ($test): ?>"), page.index("<?php endif; endif; ?>")
            page = page[:a] + ("<script>%s</script>" % open(os.path.join(WEB, "lichthupe.js"), encoding="utf-8").read() if test else "<script src=handy.js></script>") + page[b + 22:]
            return self.send(re.sub(r"<\?.*?\?>", "", page, flags=re.S), "text/html; charset=utf-8")
        if p.path.startswith("/handy"):
            f = os.path.join(HTML, os.path.basename(p.path))
            return self.send(open(f, "rb").read(), "text/css" if f.endswith(".css") else "image/png" if f.endswith(".png") else "application/javascript; charset=utf-8")
        if p.path in ("/ajax.php", "/api.php") and PIC and "ffffffff" not in p.query:
            return self.send(open(PIC, "rb").read(), "image/jpeg")
        f = os.path.join(WEB, os.path.basename(p.path))
        if os.path.isfile(f):
            return self.send(open(f, "rb").read(), "text/css" if f.endswith(".css") else "application/javascript; charset=utf-8")
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        q = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        a, now, r = q.get("action"), int(time.time()), {"ok": True, "message": "ok"}
        if a == "get" and os.path.exists(os.path.join(sys.argv[1], "tests", "updating.tmp")):
            r = {"ok": False, "updating": True, "error": "Update"}
        elif a == "get":
            r = {"ok": True, "info": open(os.path.join(WEB, "datenschutz.html"), encoding="utf-8").read(), "info_ok": bool(CFG["consent"]["info"]["ts"]), "config": CFG, "running": True, "stopped_by_user": False, "setup_running": False, "now": now, "mail": True,
                 "state": {"ts": now, "installed": True, "worker_error": "", "mqtt": {"connected": True}, "udp": {}, "waste": {"places": [{"id": "", "name": "Zuhause"}, {"id": "arbeit", "name": "<b>Arbeit</b>"}], "today": ["Altpapier"], "tomorrow": ["Restabfall"], "next": "2027-01-21", "next_names": ["Restabfall"], "done": now - 3600}, "cameras": {"einfahrt": {
                     "values": {"known": 1, "busy": 0, "courier": 1, "courier_day_1": 2, "courier_day_3": 1, "courier_day_24": 2}, "texts": {"vehicle": "Enyaq", "courier_name": "GLS"}, "error": "", "presence": {"1": {"present": 1, "since": now - 700}, "2": {"present": 0, "since": now - 90000}}, "picture_ts": 0 if EMPTY else 1798458000, "last_scan": {"ts": now - 8, "frames": 2, "seconds": 2.9, "ms": 410, "result": "erkannt"}}}},
                 "events": [{"ts": now - 8, "camera": "einfahrt", "id": 1, "vehicle": "Enyaq", "event": "arrived", "how": "plate", "person": True, "way": "near", "area": "Garage", "conf": 99}, {"ts": now - 90, "camera": "einfahrt", "id": 1, "vehicle": "<b>Enyaq</b>", "event": "left", "how": "tag", "by": "Taster"}, {"ts": now - 500, "camera": "einfahrt", "id": 2, "vehicle": "Combo", "event": "moved", "conf": 97}, {"ts": now - 700, "camera": "einfahrt", "id": 2, "vehicle": "Combo", "event": "left", "conf": 100}, {"ts": now - 900, "camera": "einfahrt", "id": 0, "vehicle": "unbekannt", "plate": "W-1", "conf": 93}]}
            r["state"]["proofs"] = {"1": [{"name": p["name"], "ok": p["kind"] == "state", "why": "" if p["kind"] == "state" else "nicht gedrückt"} for p in CFG["vehicles"][0].get("access", {}).get("proofs", [])]} if CFG["vehicles"] else {}
            r["state"]["cameras"]["einfahrt"].update(tune=TU, weather=now - 600 if os.environ.get("FOG") else 0)
            r["state"]["adapters"] = {"woist": {"online": True, "persons": [{"key": "anna", "home": 0, "minutes": 7}, {"key": "max", "home": 1, "minutes": None}]},
                                      "shelly": [{"name": "garagentor", "door": True, "battery": 9, "heard": now - 20, "trouble": "Batterie nur noch 9 %"}, {"name": "taster", "door": False, "battery": None, "heard": 0, "trouble": ""}]}
            if FL["ts"]:
                age = now - FL["ts"]
                r["state"]["cameras"]["einfahrt"]["flash"] = {"running": age < 5, "ready": age > 1, "test": True, "ts": FL["ts"], "hits": [{"ts": now, "n": 2, "grey": False}] if age > 2 else [], "fps": 14.8, "error": "", **({"mail": "wait" if age < 7 else "sent"} if FL.get("mail") else {})}
            r["state"]["cameras"]["einfahrt"]["flash_site"] = SITE
            if ST["ts"]:                                       # first try fails, the second one passes
                age, on = now - ST["ts"], not ST.get("off")
                t = {"ts": now - 2, "n": 2, "light": "dark", "rise": 38, "dark": .12, "pos": [.62, .5], "car": True, "road": False, "bright": False, "short": True, "place": True, "garage": False, "plate": False, "allowed": False, "limit": {"need": 45, "gap": 70}, "ok": False, "proofs": [{"name": "<b>Taster</b>", "ok": False, "why": "nicht gedrückt"}]}
                good = dict(t, rise=96, bright=True, plate=True, allowed=True, ok=True, proofs=[])
                r["state"]["cameras"]["einfahrt"]["flash"] = {"running": on and age < 40, "ready": age > 2, "test": True, "ts": ST["ts"], "until": ST["ts"] + 40, "fps": 11.4, "error": "", "hits": [], "site": {"vehicle": ST["vehicle"], "kind": ST["kind"]},
                                                              "tries": [good] if age > 14 else [t] if age > 7 else [], **({"plate": {"ts": now, "at": [.55, .6, .06]}} if age > 10 else {})}
            if EMPTY:
                r["events"] = []
                s = r["state"]["cameras"]["einfahrt"]
                s["last_scan"] = dict(s["last_scan"], ts=SCAN["ts"]) if 0 < SCAN["ts"] <= now else {}
        elif a == "overview":
            row = lambda ago, v, e, **k: dict({"ts": now - ago, "vehicle": v, "event": e, "category": ""}, **k)  # noqa: E731
            r = {"ok": True, "now": now, "pics": True, "hidden": False, "test": True, "running": True, "cars": [{"id": 1, "name": "Enyaq", "present": 1, "since": now - 700, "place": "Garage"}, {"id": 2, "name": "<b>Combo</b>", "present": 0, "since": now - 90000, "place": ""}, {"id": 3, "name": "Golf", "present": None, "since": 0, "place": ""}],
                 "cameras": [{"id": "einfahrt", "name": "Einfahrt", "ts": now // 60 * 60 - 60, "busy": False}],
                 "rows": [row(700, "Enyaq", "arrived", pic="1_0000000a.jpg"), row(4000, "DPD", "delivered", pic="2_ffffffff.jpg"), row(5000, "Huber", "gone", category="<i>Rauchfangkehrer</i>"), row(90000, "<b>Combo</b>", "left")] + [row(180000 + i * 3000, "Enyaq", "left" if i % 2 else "arrived") for i in range(9)]}
        elif a in ("phones_on", "save_phone", "delete_phone", "phone_link"):
            print(json.dumps(q, ensure_ascii=False), flush=True)
            l = CFG["phones"]["list"]
            if a == "phones_on":
                CFG["phones"]["enabled"] = q["on"]
            elif a == "delete_phone":
                l[:] = [x for x in l if x["id"] != q["id"]]
            elif a == "save_phone":
                x = {"id": q["id"] or len(l) + 1, "name": q["name"], "pics": q["pics"], "test": q["test"], "used": 0}
                l[:] = [x if y["id"] == q["id"] else y for y in l] if q["id"] else l + [x]
                CFG["phones"]["enabled"] = True
            r = {"ok": True, "config": CFG, "url": "http://192.168.1.10/plugins/kennzeichen/handy.php?k=" + "0123456789abcdef" * 2, "svg": "PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAxMCAxMCI+PHBhdGggZD0iTTEgMWgzdjNoLTN6TTYgMWgzdjNoLTN6TTEgNmgzdjNoLTN6Ii8+PC9zdmc+"}
        elif a == "add_words":
            print(json.dumps(q, ensure_ascii=False), flush=True)
            v = next(x for x in CFG["vehicles"] if x["id"] == q["id"])
            v["words"] = v.get("words", []) + q["words"]
            r = {"ok": True, "config": CFG}
        elif a == "auto_backups":
            r = {"ok": True, "rows": [{"name": "kennzeichen-20260101-120000-0.9.21.json", "ts": now - 90000, "version": "0.9.21", "cameras": ["Einfahrt", "<b>Hof</b>"], "ids": ["einfahrt", "hof"], "vehicles": 2}]}
        elif a == "auto_restore":
            r = {"ok": True, "config": CFG}
        elif a == "suggestions":
            r = {"ok": True, "rows": [x for x in [{"id": 2, "text": "Komm mit", "n": 3}, {"id": 1, "text": "<i>Muster</i>", "n": 2}] if not any(x["text"] in v.get("words", []) + v.get("skip", []) for v in CFG["vehicles"])]}
        elif a == "skip_words":
            v = next(x for x in CFG["vehicles"] if x["id"] == q["id"])
            v["skip"] = v.get("skip", []) + q["words"]
            r = {"ok": True, "config": CFG}
        elif a == "unknown":
            r = {"ok": True, "rows": [{"ts": now - 60, "camera": "einfahrt", "plate": "W12345X", "text": "Elektro Maier, 24h", "count": 3}, {"ts": now - 600, "camera": "einfahrt", "plate": "", "text": "<img src=x onerror=alert(1)>", "count": 1}]}
        elif a == "try":
            r = {"ok": True, "size": [1280, 720]} if "38" in q["url"] or q["password"] == "geheim" else {"ok": False, "error": "Videostrom lässt sich nicht öffnen (Adresse, Benutzer oder Passwort prüfen)"}
        elif a == "discover":
            time.sleep(1)
            own = {urlparse(c["url"]).hostname: c["id"] for c in CFG["cameras"]}
            r = {"ok": True, "network": "192.168.1.0/24", "seconds": 4.0, "cameras": [dict(c, known=own.get(c["ip"], "")) for c in CAMS]}
        elif EMPTY and a == "trigger":
            SCAN["ts"] = now + 3
        elif EMPTY and a == "save_camera":
            c = q["camera"]
            CFG["cameras"] = [x for x in CFG["cameras"] if x["id"] != c["orig_id"]] + [{"id": c["id"], "name": c["name"], "url": c["url"], "user": c["user"], "password": "********", "roi": None, "hide_ask": True}]
            r = {"ok": True, "config": CFG}
        elif EMPTY and a == "save_vehicle":
            CFG["vehicles"].append(dict(q["vehicle"], id=len(CFG["vehicles"]) + 1))
            r = {"ok": True, "config": CFG}
        elif EMPTY and a == "picture" and "falsch" in CFG["cameras"][0]["user"]:
            r = {"ok": False, "error": "Benutzer oder Passwort der Kamera falsch"}
        elif a == "picture":
            r = {"ok": True, "size": [2560, 1440], "view": [1] * 576, "ms": 1700, "plates": [{"text": "5AU5341", "vehicle": "", "conf": 1, "enough": True, "width": 91}] if q.get("recognize") else []}
        elif a == "save_roi":
            CFG["cameras"][0]["zone" if q.get("what") == "zone" else "roi"] = q["roi"]
            print(json.dumps(q), flush=True)
            r = {"ok": True, "config": CFG}
        elif a == "save_area":
            print(json.dumps(q, ensure_ascii=False), flush=True)
            l, n = CFG["cameras"][0].setdefault("areas", []), q["area"].get("id")
            l[:] = [x for x in l if x["id"] != n] if q.get("del") else [q["area"] if x["id"] == n else x for x in l] if n else l + [dict(q["area"], id=len(l) + 1)]
            r = {"ok": True, "config": CFG}
        elif a == "proofs":
            r = {"ok": True, "list": [{"group": "Schlüsselanhänger oder Gerät in der Nähe", "name": "Enyaq", "topic": "presence/aggregated/discovery/AA", "field": "is_online", "value": "1", "kind": "state", "now": True},
                                      {"group": "Taste gedrückt", "name": "Enyaq", "topic": "presence/aggregated/events/AA", "field": "event", "value": "press", "kind": "event", "now": False},
                                      {"group": "Person anwesend", "name": "<b>Alex</b>", "topic": "p/alex", "field": "anwesend", "value": "1", "kind": "state", "now": False}]}
        elif a == "save_access":
            print(json.dumps(q, ensure_ascii=False), flush=True)
            next(v for v in CFG["vehicles"] if v["id"] == q["id"])["access"] = {k: q[k] for k in ("flash", "output", "close", "spot", "mode", "proofs")}
            r = {"ok": True, "config": CFG}
        elif a in ("flash_site", "flash_stop", "flash_own", "flash_forget", "flash_clear"):
            print(json.dumps(q), flush=True)
            if a == "flash_site":
                ST.clear()
                ST.update(ts=now, vehicle=q["vehicle"], kind=q["kind"])
            elif a == "flash_stop":
                ST["off"] = True
            elif a == "flash_clear":
                SITE["seen"] = []
            elif a == "flash_forget":
                SITE["spots"].pop("%s %s" % (q["vehicle"], q["kind"]), None)
            else:
                SITE["lights"][q["mode"]].update(now={"need": int(q.get("need", 45)), "gap": int(q.get("gap", 70))}, own="need" in q)
        elif a == "flash_test":
            print(json.dumps(q), flush=True)
            FL.update(ts=now, mail=q.get("mail"))
        elif a == "journal_wrong":
            WRONG.pop(q["k"], None)
            if q["on"]:
                WRONG[q["k"]] = {"ts": now, "note": q["note"]}
            r = {"ok": True, "wrong": WRONG}
        elif a == "triggers":
            r = {"ok": True, "list": [{"group": "Tor, Tür oder Fenster", "name": "garagentor", "topic": "shelly/ble_garagentor/window", "field": "", "value": "1", "kind": "state"}, {"group": "Taste gedrückt", "name": "<b>Enyaq</b>", "topic": "t/button/0/event", "field": "", "value": "single_push", "kind": "event"}]}
        elif a == "save_onvif":
            CFG["cameras"][0]["onvif"] = q["on"]
            r = {"ok": True, "config": CFG}
        elif a == "save_motion":
            CFG["cameras"][0]["motion"] = {"on": q["on"], "level": q["level"]}
            r = {"ok": True, "config": CFG}
        elif a == "save_focus":
            CFG["cameras"][0]["focus"] = dict(q["focus"], password="********" if q["focus"]["password"] else "")
            r = {"ok": True, "config": CFG}
        elif a == "focus_test":
            r = {"ok": True, "message": "Zugang klappt. Fokus steht auf 47 %"}
        elif a == "backup":
            r = {"ok": True, "backup": {"type": "kennzeichen-sicherung", "format": 1, "ts": now, "config": CFG, "journal": []}}
        elif a == "restore":
            r = {"ok": True, "config": CFG, "missing": ["Einfahrt"]}
        elif a == "tune" and q["do"] == "own":
            print(json.dumps(q), flush=True)
            v = {k: int(n) for k, n in q["values"].items()}
            own = dict(TU.get("own") or {}, **{q["mode"]: v})
            TU.update(ok=True, busy=False, text="Werte gespeichert", own={m: x for m, x in own.items() if x}, base={"day": {"dwdr": 1, "diso": 8}})
            r = {"ok": True}
        elif a == "tune":
            rows = [{"text": "WDR ein, ISO-Obergrenze 8", "score": .62, "values": {"dwdr": 1, "diso": 8}}, {"text": "WDR aus, ISO-Obergrenze 8", "score": .7, "values": {"dwdr": 0, "diso": 8}}, {"text": "WDR aus, ISO-Obergrenze 12", "score": .94, "values": {"dwdr": 0, "diso": 12}}]
            night = {"ts": now, "rows": [{"text": "wie bisher", "score": .89}, {"text": "ISO-Obergrenze 6", "score": 1}], "found": {"iso": 6}, "old": {"iso": 8}, "applied": True}
            day = {"found": {"dwdr": 0, "diso": 12}, "old": {"dwdr": 1, "diso": 8}, "applied": q["do"] == "dayset", "modes": {"light": {"ts": now, "rows": rows}}}
            TU.clear()
            TU.update(best={"dark": {"wdr": 0, "ir": 100, "iso": 6}, "light": {"dwdr": 0, "diso": 12}}, now={"wdr": 0, "ir": 100, "iso": 8, "dwdr": 1, "diso": 8}, ok=True, busy=False, text="Test „Scheinwerfer“ fertig. Es gelten wieder die Werte von vorher" if q["do"] in ("dark", "light", "day") else "Erledigt", night=night, day=day)
            r = {"ok": True}
        elif a == "focus":
            r = {"ok": True}
        elif a == "onvif_test":
            r = {"ok": True, "port": 8080, "topics": [{"topic": "tns1:RuleEngine/CellMotionDetector/Motion", "kind": "Bewegung"}, {"topic": "<b>x</b>", "kind": ""}]}
        elif a == "save_watch":
            CFG["cameras"][0]["watch"] = q["list"]
            r = {"ok": True, "config": CFG}
        elif a == "save_tts":
            print(json.dumps(q["tts"], ensure_ascii=False), flush=True)
            CFG["tts"] = q["tts"]
            r = {"ok": True, "config": CFG}
        elif a == "adapters":
            r = {"ok": True, "installed": dict.fromkeys(("woist", "shelly", "waste"), not os.environ.get("KZ_BARE")), "prefix": "woist", "persons": ["anna", "enyaq", "max"], "waste": [{"id": "", "name": "Zuhause"}, {"id": "arbeit", "name": "<b>Arbeit</b>"}],
                 "start": [{"group": "Bewegungsmelder", "topic": "shelly/ble_motion/motion", "name": "motion <b>x</b>"}, {"group": "Schalter und Lampen", "topic": "shelly/plug/switch/0/output", "name": "Scheinwerfer"}]}
        elif a == "save_adapters":
            CFG.update({k: q["adapters"][k] for k in ("woist", "shelly", "waste")})
            r = {"ok": True, "config": CFG}
        elif a == "save_settings":
            print(json.dumps(q["settings"], ensure_ascii=False), flush=True)
            r = {"ok": True, "config": CFG}
        elif a == "save_courier":
            k = q["courier"]
            print(json.dumps(k, ensure_ascii=False), flush=True)
            split = lambda o: {"no": o["no"] or 40, "name": o.get("name", ""), "words": [w.strip() for w in o["text"].split(",") if w.strip()], "plate": o["plate"], "category": o.get("category", "")}  # noqa: E731
            CFG["courier"] = {"enabled": k["enabled"], "lettering": k["lettering"], "off": k["off"], "own": [split(o) for o in k["own"]], "more": [split(o) for o in k["more"]]}
            r = {"ok": True, "config": CFG}
        elif a == "save_hide":
            print(json.dumps({k: v for k, v in q.items() if k != "view"}), len(q.get("view") or []), flush=True)
            if not q.get("same"):
                CFG["cameras"][0].update(hide=q["areas"], hide_ask=False, hide_skip=0 if q["areas"] or q.get("undo") else now)
            r = {"ok": True, "config": CFG}
        elif a == "save_hide_show":
            CFG["cameras"][0]["hide_show"] = now if q["on"] else 0
            r = {"ok": True, "config": CFG}
        elif a == "pictures_clear":
            r = {"ok": True, "n": 7}
        elif a == "save_consent":
            on = not q.get("off")
            CFG["consent"][q["what"]] = {"ts": now * on, "info_text": 1, "user": "admin", "version": "0.9.5"} if q["what"] == "info" else now * on
            if q["what"] == "info":
                CFG["consent"]["ask"] = not on
            r = {"ok": True, "config": CFG}
        elif a == "save_unknown":
            CFG["keep_unknown"] = q["on"]
            CFG.setdefault("consent", {})["unknown"] = int(q["on"])
            r = {"ok": True, "config": CFG}
        elif a == "save_ground":
            CFG["cameras"][0]["ground"] = q["points"] or None
            r = {"ok": True, "config": CFG}
        elif a.startswith(("save", "delete")):
            r = {"ok": True, "config": CFG}
        elif a == "journal":
            row = lambda **k: dict({"n": 0, "plate": 0, "soft": 0, "gone": 0, "tag": 0, "old": 0, "wrong": 0}, **k)
            stats = {"weeks": [row(**{"from": now - 86400, "n": 12, "plate": 8, "soft": 2, "gone": 1, "wrong": 1}), row(**{"from": now - 8 * 86400, "n": 9, "old": 9})],
                     "light": {"day": row(n=8, plate=7, wrong=1), "light": row(), "dark": row(n=4, plate=1, soft=2, gone=1)}}
            r = {"ok": True, "now": now, "wrong": WRONG, "stats": stats, "journal": [{"k": "0000000c", "ts": now - 5, "camera": "einfahrt", "id": 1, "vehicle": "Enyaq", "event": "flash", "n": 2, "grey": False, "plate": True, "allowed": True, "sent": True, "proofs": [{"name": "Enyaq", "ok": True}, {"name": "<i>Taste</i>", "ok": False}]}, {"k": "0000000a", "pic": "1_0000000a.jpg", "ts": now - 30, "camera": "einfahrt", "id": 0, "service": 24, "vehicle": "Huber", "category": "Müllabfuhr", "event": "gone", "seconds": 120, "text": "Müllabfuhr, Huber"}, {"k": "0000000b", "pic": "1_ffffffff.jpg", "ts": now - 60, "camera": "einfahrt", "id": 0, "service": 1, "vehicle": "Post", "event": "delivered", "seconds": 240, "text": "Post, post.at"}, {"ts": now - 400, "camera": "einfahrt", "id": 0, "service": 3, "vehicle": "DPD", "event": "passed", "text": "dpd"}, {"ts": now - 500, "camera": "einfahrt", "id": 0, "vehicle": "fremdes Fahrzeug", "event": "lettering", "text": "<img src=x onerror=alert(1)>"}, {"k": "000000d1", "ts": now - 600, "camera": "einfahrt", "id": 1, "vehicle": "Enyaq", "event": "arrived", "how": "tag", "by": "<i>Taster</i>", "plate": True, "person": True, "way": "near", "area": "<b>Garage</b>"}, {"k": "000000d2", "ts": now - 620, "camera": "einfahrt", "id": 1, "vehicle": "Enyaq", "event": "arrived", "how": "tag", "by": "Taster", "way": "near", "area": "Garage"}, {"k": "000000d3", "ts": now - 640, "camera": "einfahrt", "id": 1, "vehicle": "Enyaq", "event": "left", "how": "tag", "by": "Taster"}, {"k": "000000d4", "ts": now - 660, "camera": "einfahrt", "id": 1, "vehicle": "Enyaq", "event": "left", "how": "tag", "by": "Taster", "person": True, "way": "near", "area": "Garage"}, {"k": "000000d5", "ts": now - 680, "camera": "einfahrt", "id": 1, "vehicle": "Enyaq", "event": "left", "how": "plate"}, {"ts": now - 700, "camera": "einfahrt", "id": 1, "vehicle": "Enyaq", "event": "arrived", "seconds": 30000}, {"ts": now - 30700, "camera": "einfahrt", "id": 1, "vehicle": "Enyaq", "event": "left", "seconds": 200000},
                                       {"ts": now - 90000, "camera": "einfahrt", "id": 2, "vehicle": "<b>Combo</b>", "event": "left"}]}
        elif a == "udp_ports":
            r = {"ok": True, "known": [{"port": 7072, "side": "miniserver", "source": "Plugin x", "what": "udp_port"}], "suggest": 7073}
        elif a == "log":
            r = {"ok": True, "log": "2026-12-28 10:00:00 INFO    Dienst gestartet"}
        self.send(json.dumps(r))


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
