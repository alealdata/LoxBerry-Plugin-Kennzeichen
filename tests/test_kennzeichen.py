import json, os, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp()
os.environ["LBHOMEDIR"] = TMP
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import lettering
import plates, presence, worker, kennzeichen as kz  # noqa: E402

CARS = [{"id": 1, "name": "Enyaq", "plate": "RI-123AB", "enabled": True}, {"id": 2, "name": "Combo", "plate": "RI-O5S CD", "enabled": True},
        {"id": 3, "name": "alt", "plate": "RI999XX", "enabled": False}]


def r(text, conf=0.95, weakest=0.9):
    return {"text": text, "conf": conf, "weakest": weakest}


class Plates(unittest.TestCase):
    def test_match(self):
        self.assertEqual(plates.normalize("ri-123 ab"), "RI123AB")
        self.assertEqual(plates.find_vehicle("RI123A8", CARS)["id"], 1)
        self.assertIsNone(plates.find_vehicle("RI123A8", CARS, tolerant=False))
        self.assertEqual(plates.find_vehicle("RI055CD", CARS)["id"], 2)
        self.assertIsNone(plates.find_vehicle("RI999XX", CARS))
        self.assertIsNone(plates.find_vehicle("RI124AB", CARS))      # another real plate must never match

    def test_ambiguous(self):
        two = [{"id": 1, "plate": "RI0AB1"}, {"id": 2, "plate": "RIOAB1"}]
        self.assertEqual(plates.find_vehicle("RIOAB1", two)["id"], 2)
        self.assertIsNone(plates.find_vehicle("RIQAB1", two))

    def test_vote(self):
        v = plates.Vote(CARS)
        v.add([r("RI123AB"), r("RI123A8")])                          # twice in ONE picture counts once
        self.assertEqual(v.confirmed_known(), {})
        self.assertTrue(v.unsure())
        v.add([r("RI123AB")])
        self.assertIn(1, v.confirmed_known())
        w = plates.Vote(CARS)
        for _ in range(5):
            w.add([r("RI123AB", 0.7), r("W12345X", 0.95, 0.3), r("X1")])
        self.assertEqual((w.confirmed_known(), w.confirmed_unknown()), ({}, {}))


class Geometry(unittest.TestCase):
    def test_tiles_cover(self):
        for w, h in ((2560, 1440), (640, 480), (1000, 900), (1111, 3000)):
            t = worker.tiles(w, h)
            for x in range(0, w, 37):
                for y in range(0, h, 41):
                    self.assertTrue(any(a <= x < a + c and b <= y < b + d for a, b, c, d in t))
            self.assertTrue(all(a >= 0 and b >= 0 and a + c <= w and b + d <= h for a, b, c, d in t))

    def test_roi(self):
        self.assertEqual(worker.roi_pixels(None, 100, 80), (0, 0, 100, 80))
        self.assertEqual(worker.roi_pixels({"x": .5, "y": .5, "w": .9, "h": .5}, 1000, 800), (500, 400, 500, 400))

    def test_overlay(self):
        for b in ((-3, -9, 308, 82), (3, -7, 307, 83), (3, 5, 304, 80), (1960, 10, 2540, 60), (700, 1395, 900, 1436)):       # camera name, clock
            self.assertTrue(worker.is_overlay(b, 2560, 1440), b)
        for b in ((2409, 438, 2510, 504), (1994, 324, 2093, 389), (1000, 80, 1100, 110)):
            self.assertFalse(worker.is_overlay(b, 2560, 1440), b)

    def test_whole_picture(self):
        class Img:
            shape = (1440, 2560, 3)

        class A:
            def __init__(self, area, whole): self.r, self.n = {True: area, False: whole}, []
            def analyze(self, img, roi, parts=None, tile=0): self.n.append(roi); return self.r[bool(roi)]
        box = lambda t, x: dict(r(t), box=[x, 500, x + 100, 540])  # noqa: E731
        roi = {"x": .5, "y": .1, "w": .4, "h": .4}
        q = lambda **k: dict({"camera": {"roi": roi}, "vehicles": CARS}, **k)  # noqa: E731
        texts = lambda a, req: [p["text"] for p in worker.find_plates(a, Img, req)]  # noqa: E731
        a = A([box("RI123AB", 1500)], [])
        self.assertEqual((texts(a, q()), len(a.n)), (["RI123AB"], 1))                   # own car in the area: no second search
        a = A([], [box("RI123AB", 100), box("W12345X", 900)])
        self.assertEqual((texts(a, q()), len(a.n)), (["RI123AB"], 2))                   # turned camera; the foreign car outside does not count
        self.assertEqual(texts(A([], [box("RI123AB", 100)]), q(whole=False)), [])
        a = A([], [box("W12345X", 900)])
        self.assertEqual((texts(a, q(camera={"roi": None})), len(a.n)), (["W12345X"], 1))

    def test_mask(self):
        t = worker.mask("rtsp://a:ge%2Fheim@1.2.3.4 ge/heim", {"password": "ge/heim"})
        self.assertNotIn("heim", t)


FAKE = r'''
import json, sys, time, os
mode = os.environ.get("FAKE", "ok")
def a(**k): print(json.dumps(k), flush=True)
for line in sys.stdin:
    q = json.loads(line)
    if q["cmd"] == "stop": continue
    if mode == "crash": os._exit(3)
    if mode == "hang": time.sleep(60)
    if mode == "camera": a(type="done", ok=False, kind="camera", error="Kamera nicht erreichbar", rss=1); continue
    for n in range(4): a(type="frame", n=n, ms=5, plates=[{"text": os.environ.get("FAKE_PLATE", "RI123AB"), "conf": .97, "weakest": .9}])
    a(type="done", ok=True, rss=int(os.environ.get("FAKE_RSS", "1")))
'''


class Red(unittest.TestCase):
    """red plates of mopeds; needs OpenCV"""

    def test_places(self):
        try:
            import cv2                                      # noqa: F401
            import numpy as np
        except ImportError:
            self.skipTest("OpenCV fehlt")
        import worker
        img = np.full((1440, 2560, 3), 110, np.uint8)
        img[700:810, 1000:1080] = (40, 30, 180)              # plate, BGR
        img[100:900, 1900:2500] = (40, 30, 180)              # a red car is too big
        img[300:306, 300:306] = (40, 30, 180)                # a small light
        full = [(0, 0, 2560, 1440)]
        boxes = worker.red_plates(img, full)
        self.assertEqual(len(boxes), 1)
        x1, y1, x2, y2 = boxes[0]
        self.assertTrue(x1 < 1000 and y1 < 700 and x2 > 1080 and y2 > 810 and x2 - x1 < 130)
        self.assertEqual(worker.red_plates(img, [(0, 0, 500, 500)]), [])


class Service(unittest.TestCase):
    def setUp(self):
        for d in (kz.CFGDIR, kz.DATADIR, kz.LOGDIR, kz.RAMDIR):
            os.makedirs(d, exist_ok=True)
        self.bin = tempfile.mkdtemp()
        with open(os.path.join(self.bin, "worker.py"), "w") as f:
            f.write(FAKE)
        kz.BINDIR, kz.VENV_PY = self.bin, sys.executable
        kz.write_json(kz.CFG_FILE, {"cameras": [{"id": "einfahrt", "url": "http://x/"}], "vehicles": CARS, "mqtt": {"enabled": False}, "udp": {"enabled": True, "port": 7072}})
        self.sent = []
        kz.udp.send = lambda host, port, p: (self.sent.extend(x.decode() for x in p), (True, ""))[1]
        self.notes = []
        kz.notify = lambda text, error=False: self.notes.append(text)
        for k in ("FAKE", "FAKE_PLATE", "FAKE_RSS"):
            os.environ.pop(k, None)
        if os.path.exists(kz.EVENTS_FILE):
            os.remove(kz.EVENTS_FILE)
        self.d = kz.Daemon()
        self.d.apply_config()
        self.c = self.d.cams["einfahrt"]

    def tearDown(self):
        self.d.worker.stop()

    def test_known(self):
        self.d.scan("einfahrt")
        self.assertEqual((self.c.vals["known"], self.c.vals["vehicle_id"], self.c.vals["vehicle_1"], self.c.vals["busy"]), (1, 1, 1, 0))
        self.assertIn("einfahrt vehicle_1=1", self.sent)
        self.d.scan("einfahrt")
        self.assertEqual(self.c.vals["counter"], 1)                    # parked car: not again
        self.c.hold_until = 1
        self.d.release(self.c)
        self.d.publish(self.c)
        self.assertEqual(self.sent.count("einfahrt known=0"), 2)
        self.assertEqual(self.c.vals["vehicle_1"], 0)

    def test_unknown_is_private(self):
        os.environ["FAKE_PLATE"] = "W12345X"
        self.d.scan("einfahrt")
        self.assertEqual((self.c.vals["unknown"], self.c.vals["vehicle_id"]), (1, -1))
        for p in (kz.EVENTS_FILE, kz.LOG_FILE):
            self.assertNotIn("W12345X", open(p, encoding="utf-8").read())

    def test_camera_error(self):
        os.environ["FAKE"] = "camera"
        for _ in range(4):
            self.d.scan("einfahrt")
        self.assertEqual((self.c.vals["camera_ok"], len(self.notes)), (0, 1))

    def test_crash_limit(self):
        os.environ["FAKE"] = "crash"
        for _ in range(8):
            self.d.scan("einfahrt")
        self.assertEqual(len(self.d.worker.starts), kz.START_LIMIT)
        self.assertIn("nächster Versuch", self.d.worker_error)
        self.assertEqual(self.c.vals["busy"], 0)

    def test_hang(self):
        os.environ["FAKE"] = "hang"
        with self.assertRaises(kz.WorkerError):
            self.d.worker.call({"cmd": "scan"}, 1)
        self.assertFalse(self.d.worker.alive())

    def test_memory_limit(self):
        os.environ["FAKE_RSS"] = "2000"
        self.d.scan("einfahrt")
        self.assertFalse(self.d.worker.alive())
        self.assertEqual(self.c.vals["known"], 1)

    def test_queue(self):
        os.makedirs(kz.QUEUE_DIR, exist_ok=True)
        for n in ("scan.einfahrt", "scan.fremd", "scan.x;y"):
            open(os.path.join(kz.QUEUE_DIR, n), "w").close()
        self.d.read_queue()
        self.assertEqual((self.d.jobs.qsize(), os.listdir(kz.QUEUE_DIR)), (1, []))

    def test_first_look(self):
        d = kz.Daemon()
        d.first_look(d.apply_config())
        self.assertEqual(d.jobs.get_nowait(), ("einfahrt", "Start"))
        d.pending.clear()
        d.first_look(d.apply_config())                                 # saved again: no new recognition
        self.assertTrue(d.jobs.empty())
        d.cfg["cameras"].append({"id": "hof", "url": "http://x/"})
        d.first_look(d.apply_config())
        self.assertEqual(d.jobs.get_nowait(), ("hof", "Start"))

    def test_templates(self):
        import xml.dom.minidom as x
        for k in ("udp", "mqtt", "out"):
            t = kz.template(self.d.cfg, k, "http://lb")
            x.parseString(t.encode())
            self.assertIn({"udp": "einfahrt vehicle_1=\\v", "mqtt": "MQTT:\\ikennzeichen/einfahrt/known=\\i\\v", "out": "camera=einfahrt"}[k], t)


class BasicLogin(unittest.TestCase):
    """the INSTAR 2K+ asks for Basic (realm "ipc") on snap.cgi"""

    def test_basic(self):
        import base64, urllib.error

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                good = self.headers.get("Authorization") == "Basic " + base64.b64encode("gast:p:ä$ %&/1".encode()).decode()
                self.send_response(200 if good else 401)
                if not good:
                    self.send_header("WWW-Authenticate", 'Basic realm="ipc"')
                self.send_header("Content-Length", "2" if good else "0")
                self.end_headers()
                if good:
                    self.wfile.write(b"ok")
        s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        try:
            for path in ("snap.cgi", "snap.cgi?chn=11"):
                cam = {"url": "http://127.0.0.1:%d/%s" % (s.server_port, path), "user": "gast", "password": "p:ä$ %&/1"}
                for _ in range(3):
                    with worker.HttpCamera(cam).opener.open(cam["url"], timeout=5) as r:
                        self.assertEqual(r.read(), b"ok")
                with self.assertRaises(urllib.error.HTTPError):
                    worker.HttpCamera(dict(cam, password="falsch")).opener.open(cam["url"], timeout=5)
        finally:
            s.shutdown()
            s.server_close()


class Camera(unittest.TestCase):
    """the login is asked for only once, and pictures are fetched ahead"""

    def serve(self, scheme, delay=0.0):
        import hashlib
        import re
        log = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                a = self.headers.get("Authorization") or ""
                if scheme == "Basic":
                    good, ask = a == "Basic Z2FzdDpwdw==", 'Basic realm="ipc"'
                else:
                    f = dict(re.findall(r'(\w+)="?([^",]+)"?', a))
                    md = lambda s: hashlib.md5(s.encode()).hexdigest()  # noqa: E731
                    nonce = "n%d" % (len(log) // 6)                       # the camera changes it now and then
                    good = f.get("nonce") == nonce and f.get("response") == md(":".join((md("gast:cam:pw"), nonce, f["nc"], f["cnonce"], "auth", md("GET:" + self.path))))
                    ask = 'Digest realm="cam", nonce="%s", qop="auth"' % nonce
                log.append(200 if good else 401)
                time.sleep(delay if good else 0)
                self.send_response(log[-1])
                if not good:
                    self.send_header("WWW-Authenticate", ask)
                body = b"%d" % len(log) if good else b""
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return {"url": "http://127.0.0.1:%d/snap.cgi?chn=11" % s.server_port, "user": "gast", "password": "pw"}, log

    def test_one_login(self):
        for scheme, most in (("Basic", 1), ("Digest", 3)):
            cam, log = self.serve(scheme)
            c = worker.HttpCamera(cam)
            for _ in range(8):
                self.assertTrue(c.fetch())
            self.assertEqual(log.count(200), 8)
            self.assertLessEqual(log.count(401), most, scheme)
            with self.assertRaisesRegex(worker.CameraError, "Passwort"):
                worker.HttpCamera(dict(cam, password="falsch")).fetch()

    def test_ahead(self):
        cam, _log = self.serve("Basic", 0.2)
        c = worker.HttpCamera(cam)
        c.decode = int
        a = worker.Ahead(c)
        try:
            first = a.grab()
            time.sleep(0.7)
            t = time.time()
            second = a.grab()
            self.assertLess(time.time() - t, 0.05)                    # was already there
            self.assertGreater(second, first + 1)                     # the newest, not the next one
            self.assertGreater(a.grab(), second)                      # never the same twice
        finally:
            a.close()
        bad = worker.Ahead(worker.HttpCamera(dict(cam, password="falsch")))
        with self.assertRaises(worker.CameraError):
            bad.grab()
        bad.close()


GARAGE = {"x": .7, "y": 0, "w": .3, "h": .4}
IN, IN2, OUT, EDGE = (.8, .2), (.9, .3), (.4, .6), (.02, .9)


def track(*pos, visible=True):
    t = presence.Track(pos[0], .04)
    for p in pos[1:]:
        t.add(p, .04)
    t.visible = visible
    return t


class Presence(unittest.TestCase):
    def go(self, present, t, zone=GARAGE, pos=IN, view=True, missing=0):
        e, new = presence.decide({"present": present, "pos": list(pos), "missing": missing}, t, zone, view)
        return e, new["present"]

    def test_arrive(self):
        self.assertEqual(self.go(0, track(EDGE, OUT, IN)), ("arrived", 1))
        self.assertEqual(self.go(0, track(EDGE, IN, visible=False)), ("arrived", 1))            # the door closes behind it
        self.assertEqual(self.go(0, track(OUT)), ("arrived", 1))                                 # came unseen, stands there
        self.assertEqual(self.go(None, track(IN)), ("", 1))                                      # first recognition: no arrival
        self.assertEqual(self.go(1, track(EDGE, IN)), ("arrived", 1))                            # departure was missed

    def test_leave(self):
        self.assertEqual(self.go(1, track(IN, OUT, EDGE, visible=False)), ("left", 0))
        self.assertEqual(self.go(0, track(IN, EDGE, visible=False)), ("left", 0))                # arrival was missed
        self.assertEqual(self.go(1, track(IN, OUT, visible=False), zone=None), ("left", 0))

    def test_no_change(self):
        self.assertEqual(self.go(1, track(IN)), ("", 1))
        self.assertEqual(self.go(1, track(IN, IN2)), ("", 1))                                    # shunting inside
        self.assertEqual(self.go(1, track(IN, visible=False)), ("", 1))                          # door closed
        self.assertEqual(self.go(1, None), ("", 1))                                              # behind the door
        self.assertEqual(self.go(0, track(EDGE, OUT, visible=False)), ("", 0))                   # only drove past
        self.assertEqual(self.go(0, None), ("", 0))

    def test_vanished(self):
        self.assertEqual(self.go(1, None, pos=OUT), ("", 1))                                     # once proves nothing
        self.assertEqual(self.go(1, None, pos=OUT, missing=1), ("left", 0))
        self.assertEqual(self.go(1, None, pos=OUT, missing=1, view=False), ("", 1))              # camera turned
        self.assertEqual(self.go(1, track(OUT, visible=False), pos=OUT), ("", 1))                # somebody stands in front of it

    def test_ground(self):
        g = [[0, .77], [.3, .5], [.64, .25], [.68, 0], [1, 0], [1, 1], [0, 1]]             # road at the upper left
        for p, own in ((IN, True), (OUT, True), ((.05, .9), True), ((.05, .5), False), ((.4, .1), False), ((.6, .1), False)):
            self.assertEqual(presence.inside(p, g), own, p)
        road, road2 = (.1, .5), (.4, .2)
        go = lambda p, t, pos=IN: presence.decide({"present": p, "pos": list(pos)}, t, GARAGE, True, g)[0]  # noqa: E731
        self.assertEqual(go(0, track(road, road2)), "")                                          # stands on the road
        self.assertEqual(go(0, track(road, OUT)), "arrived")
        self.assertEqual(go(1, track(IN, OUT, road)), "left")                                    # stops on the road, still visible
        self.assertEqual(go(1, track(IN)), "")

    def test_view(self):
        import random
        rnd = random.Random(1)
        a, b = [rnd.randrange(200) for _ in range(576)], [rnd.randrange(200) for _ in range(576)]
        self.assertTrue(presence.same_view(a, [x // 2 + 20 for x in a]))
        self.assertFalse(presence.same_view(a, b) or presence.same_view(a, []) or presence.same_view([5] * 576, [5] * 576))


class Journal(unittest.TestCase):
    """a day of the Enyaq through the whole service"""

    def test_day(self):
        for d in (kz.CFGDIR, kz.DATADIR, kz.LOGDIR, kz.RAMDIR):
            os.makedirs(d, exist_ok=True)
        for p in (kz.JOURNAL_FILE, kz.PRESENCE_FILE):
            if os.path.exists(p):
                os.remove(p)
        kz.write_json(kz.CFG_FILE, {"cameras": [{"id": "einfahrt", "url": "http://x/", "zone": GARAGE}], "vehicles": CARS, "mqtt": {"enabled": False}, "pictures": {"days": 0}, "waste": {"enabled": False}})
        d = kz.Daemon()
        d.apply_config()
        c, asked, view = d.cams["einfahrt"], [], list(range(576))

        def drive(*way, end=True, source="HTTP"):
            def call(req, timeout, on_frame):
                asked.append(req)
                f = lambda p, final: {"plates": [{"text": "RI123AB", "conf": .97, "weakest": .9, "box": [int(p[0] * 2560) - 50, int(p[1] * 1440) - 15, int(p[0] * 2560) + 50, int(p[1] * 1440) + 15]}] if p else [],  # noqa: E731
                                      "size": [2560, 1440], "ms": 1, "final": final, "view": view}
                for p in way:
                    on_frame(f(p, False)); on_frame(f(p, False))
                for _ in range(2):
                    on_frame(f(way[-1] if end and way else None, True))
                return {"ok": True}
            d.worker.call = call
            d.scan("einfahrt", source)
            return c.vals["present_1"], c.vals["arrived_1"], c.vals["left_1"], c.vals["counter"]
        self.assertEqual(drive(IN), (1, 0, 0, 1))
        self.assertEqual(drive(IN), (1, 0, 0, 1))                          # stands there: no message
        c.last_seen = {}
        self.assertEqual(drive(IN, OUT, EDGE, end=False), (0, 0, 1, 2))
        self.assertEqual(c.texts["last_event"], "Enyaq weggefahren")
        c.hold_until = 1
        d.release(c)
        self.assertEqual((c.vals["left_1"], c.vals["present_1"]), (0, 0))
        c.last_seen = {}
        self.assertEqual(drive(EDGE, OUT, IN, end=False), (1, 1, 0, 3))
        self.assertEqual(len(c.recheck), 3)
        self.assertEqual(drive(source="Nachkontrolle")[0], 1)              # behind the door
        self.assertEqual(asked[-1]["expect"], [])                          # nothing to search behind it
        j = kz.read_json(kz.JOURNAL_FILE)
        self.assertEqual([(e["event"], e["vehicle"], "seconds" in e) for e in j], [("arrived", "Enyaq", True), ("left", "Enyaq", True)])
        e = kz.Daemon()                                                     # after a restart
        e.apply_config()
        self.assertEqual(e.cams["einfahrt"].vals["present_1"], 1)


def said(*texts, at=(100, 100), conf=.95):
    return [{"text": t, "conf": conf, "size": 100, "at": at} for t in texts]


class Lettering(unittest.TestCase):
    def test_service(self):
        s = lettering.service_list({"off": [6], "own": [{"name": "Gurkerl", "words": ["gurkerl"]}, {"name": "x", "words": ["ab"]}]})
        f = lambda *t: (lettering.find_service(said(*t), s) or (0,))[0]  # noqa: E731
        for text, no in (("Post", 1), ("post.at", 1), ("Österreichische Post", 1), ("dpd", 3), ("DPD.at", 3), ("GLS", 4), ("ups", 5), ("FedEx Express", 7),
                         ("Hernes", 8), ("gurkerl.at", 21), ("Postbus Reisen", 0), ("amazon", 0), ("Postler", 0), ("Upsala", 0), ("dpa", 0), ("Poster GmbH", 0), ("", 0)):
            self.assertEqual(f(text), no, text)

    def test_own_lettering(self):
        s = lettering.service_list({"own": [{"no": 25, "name": "Rauchfangkehrer", "words": ["Rauchfangkehrer Huber", "Kaminkehrer"], "category": "Müllabfuhr"}, {"no": 21, "name": "Bote", "words": ["Post Huber"]}]})
        self.assertEqual([(x[0], x[3], x[4]) for x in s[-2:]], [(25, "visit", "Müllabfuhr"), (21, "courier", "Zusteller")])
        f = lambda *t: (lettering.find_service(said(*t), s) or (0,))[0]  # noqa: E731
        for t, no in ((("Rauchfangkehrer Huber",), 25), (("HUBER", "Rauchfangkehrer"), 25), (("Rauchfangkehrermeister", "Huber GmbH"), 25), (("Rauchfanqkehrar", "Huber"), 25),
                      (("RauchfangkehrerHuber",), 25), (("Kaminkehrer",), 25), (("Rauchfangkehrer", "Maier"), 0), (("Huber",), 0), (("Post", "Huber"), 21), (("Post",), 1)):
            self.assertEqual(f(*t), no, t)

    def test_more_for_built_in(self):
        s = lettering.service_list({"off": [2], "own": [], "more": [{"no": 1, "words": ["Landzusteller Huber"], "plate": "W-12345X"}, {"no": 2, "words": ["abc"]}]})
        f = lambda *t: (lettering.find_service(said(*t), s) or (0,))[0]  # noqa: E731
        self.assertEqual([f("Landzusteller", "Huber"), f("Post"), f("GLS"), f("dhl"), f("abc")], [1, 1, 4, 0, 0])
        self.assertEqual((s[0][5], s[1][5]), ("W-12345X", ""))

    def test_text_for_people(self):
        self.assertEqual(lettering.presentable(said("Elektro Huber", "ELEKTRO HUBER", "RI123AB", "W-12345X", "0664 1234567", "2026-12-28-13:15:24", "N")), ["Elektro Huber"])
        self.assertEqual(lettering.presentable(said("unsicher", conf=.8)), [])

    def test_background(self):
        self.assertEqual(lettering.added(said("Energie"), said("Energie", at=(105, 98))), [])
        self.assertEqual(len(lettering.added(said("Energie"), said("Energie", at=(400, 98)))), 1)

    def test_step(self):
        step, post, box = lettering.courier_step, (1, "Post", 95), [.1, .1, .3, .3]
        self.assertEqual(step(None, post, None, None, box, 5), ("passed", None))
        e, st = step(None, post, post, None, box, 5)
        self.assertEqual((e, st["since"]), ("stopped", 5))
        self.assertEqual(step(st, None, None, post, None, 9)[0], "")
        e, st = step(st, None, None, None, None, 9)                         # somebody in front of it
        self.assertEqual((e, st["missing"]), ("", 1))
        e, st = step(st, None, None, post, None, 9)
        self.assertEqual(st["missing"], 0)
        e, st = step(*[step(st, None, None, None, None, 9)[1]], None, None, None, None, 9)
        self.assertEqual((e, st), ("delivered", None))

    def test_whole_visit(self):
        for d in (kz.CFGDIR, kz.DATADIR, kz.LOGDIR, kz.RAMDIR):
            os.makedirs(d, exist_ok=True)
        for p in (kz.JOURNAL_FILE, kz.PRESENCE_FILE):
            if os.path.exists(p):
                os.remove(p)
        kz.write_json(kz.CFG_FILE, {"cameras": [{"id": "einfahrt", "url": "http://x/"}], "vehicles": CARS, "mqtt": {"enabled": False}, "pictures": {"days": 0}, "waste": {"enabled": False}})
        d = kz.Daemon()
        d.apply_config()
        c, ready = d.cams["einfahrt"], kz.ocr_ready
        kz.ocr_ready = lambda: True
        self.addCleanup(setattr, kz, "ocr_ready", ready)

        def visit(moving=(), still=(), there=None, foreign=1):
            d.worker.call = lambda req, timeout, on_frame=None: {"ok": True, "place": [.1, .1, .3, .3], "moving": {"texts": said(*moving)},
                                                                 "still": {"texts": said(*still)}, "there": there and {"texts": said(*there)}}
            d.look_for_courier(c, foreign)
            return c.vals["courier"], c.vals["courier_id"], c.vals["delivered"]
        self.assertEqual(visit(("GLS",), ("GLS",)), (1, 4, 0))
        self.assertEqual(visit(there=("GLS",), foreign=0), (1, 4, 0))
        self.assertEqual(visit(foreign=0), (1, 4, 0))
        self.assertEqual(visit(foreign=0), (0, 4, 1))
        self.assertTrue(c.texts["last_delivery"].startswith("GLS "))
        c.hold_until = 1
        d.release(c)
        self.assertEqual((c.vals["delivered"], c.vals["courier_id"]), (0, 0))
        self.assertEqual((c.vals["courier_day_4"], c.vals["courier_day_3"]), (2, 0))
        visit(("GLS",))                                                     # drives home: still "delivered", no new entry
        visit(("Elektro Huber",)); visit(("Elektro Huber",)); visit(("dpd",)); visit(("dpd",))
        self.assertEqual((c.vals["passed"], c.vals["courier_id"], c.vals["courier_day_3"], c.vals["courier_day_4"]), (1, 3, 1, 2))
        self.assertIn("DPD: vorbeigefahren, nichts dabei", c.texts["courier_today"])
        e = kz.Daemon()                                                     # restart, then the next day
        e.apply_config()
        self.assertEqual(e.cams["einfahrt"].vals["courier_day_3"], 1)
        j = kz.read_json(kz.JOURNAL_FILE)
        kz.write_json(kz.JOURNAL_FILE, [dict(x, ts=x["ts"] - 86400) for x in j])
        e.courier_day(e.cams["einfahrt"])
        self.assertEqual((e.cams["einfahrt"].vals["courier_day_3"], e.cams["einfahrt"].texts["courier_today"]), (0, "-"))
        kz.write_json(kz.JOURNAL_FILE, j)
        self.assertEqual([(e["event"], e["vehicle"]) for e in kz.read_json(kz.JOURNAL_FILE)],
                         [("passed", "DPD"), ("lettering", "fremdes Fahrzeug"), ("delivered", "GLS"), ("stopped", "GLS")])
        d.cfg["courier"]["own"] = [{"no": 30, "name": "Rauchfangkehrer", "words": ["Rauchfangkehrer Huber"], "category": "Müllabfuhr"}]
        c.hold_until = 1
        d.release(c)
        d.apply_config()
        s = ("Rauchfangkehrer", "Huber")
        self.assertEqual((visit(s, s), c.vals["seen_30"]), ((0, 0, 0), 1))               # no courier
        c.hold_until = 1
        d.release(c)
        self.assertEqual(c.vals["seen_30"], 1)                                          # as long as it stands there
        c.courier["since"] -= 3600                                                      # may stay longer than a courier
        self.assertEqual(visit(there=s, foreign=0), (0, 0, 0))
        visit(foreign=0)
        self.assertEqual((visit(foreign=0), c.vals["courier_day_30"]), ((0, 0, 0), 2))
        self.assertIn("Rauchfangkehrer: war da", c.texts["courier_today"])
        c.hold_until = 1
        d.release(c)
        self.assertEqual(c.vals["seen_30"], 0)
        self.assertEqual([e["event"] for e in kz.read_json(kz.JOURNAL_FILE)][:2], ["gone", "here"])
        self.assertEqual(kz.read_json(kz.JOURNAL_FILE)[0]["category"], "Müllabfuhr")
        self.assertTrue(c.texts["last_visit"].startswith("Müllabfuhr: Rauchfangkehrer war da"))


class Pictures(unittest.TestCase):
    """pictures of the journal, "Falsch erkannt" and the garbage truck"""
    K = ("Huber", 21)

    def setUp(self):
        import shutil
        for d in (kz.CFGDIR, kz.DATADIR, kz.LOGDIR, kz.RAMDIR):
            os.makedirs(d, exist_ok=True)
        for p in (kz.JOURNAL_FILE, kz.PRESENCE_FILE, kz.WRONG_FILE, kz.WASTE_FILE):
            if os.path.exists(p):
                os.remove(p)
        shutil.rmtree(kz.PICTURE_DIR, ignore_errors=True)
        self.abf = [os.path.join(kz.LBHOME, x, "plugins", "abfallkalender") for x in ("config", "data")]
        for d in self.abf:
            shutil.rmtree(d, ignore_errors=True)
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        self.told, tell = [], kz.notify
        kz.notify = lambda t, error=False: self.told.append(t)
        self.addCleanup(setattr, kz, "notify", tell)

    def service(self, **cfg):
        kz.write_json(kz.CFG_FILE, dict({"cameras": [{"id": "einfahrt", "url": "http://x/"}], "vehicles": CARS, "mqtt": {"enabled": False},
                                         "courier": {"own": [{"no": 21, "name": "Huber", "words": ["huber"], "category": "Müllabfuhr"}]}}, **cfg))
        d, self.asked = kz.Daemon(), []

        def call(req, timeout, on_frame=None):
            self.asked.append(req)
            with open(req["out"], "wb") as f:
                f.write(b"jpg")
            return {"ok": True}
        d.worker.call = call
        d.apply_config()
        return d, d.cams["einfahrt"]

    def calendar(self, **days):
        import datetime
        day = lambda n: (datetime.date.today() + datetime.timedelta(days=n)).isoformat()  # noqa: E731
        kz.write_json(os.path.join(self.abf[0], "abfall.json"), {"home_name": "Daheim", "locations": [{"id": "arbeit", "name": "Arbeit"}, {"id": "../x", "name": "y"}]})
        kz.write_json(os.path.join(self.abf[1], "events.json"), {"events": [{"date": day(n), "name": t} for t, n in days.items()] + [{"date": "kaputt"}, None]})

    def test_picture_and_wrong(self):
        d, c = self.service()
        d.journal(c, CARS[0], "arrived", {})
        d.journal(c, CARS[0], "left", {"present": 1, "since": 5})
        c.presence[1] = {"present": 0, "pos": [.1, .1]}
        d.take_shots(c)
        rows = kz.read_json(kz.JOURNAL_FILE)
        self.assertEqual([r["what"] for r in self.asked], [1, 1])
        self.assertEqual(sorted(os.listdir(kz.PICTURE_DIR)), sorted(e["pic"] for e in rows))
        old, new = rows[1], rows[0]
        kz.write_json(kz.WRONG_FILE, {new["k"]: {"ts": 1, "note": ""}})            # it did not leave
        d.read_wrong()
        self.assertEqual((c.vals["present_1"], c.presence[1]["pos"]), (1, None))
        os.remove(kz.WRONG_FILE)
        d.read_wrong()
        self.assertEqual(c.vals["present_1"], 0)
        kz.write_json(kz.WRONG_FILE, {old["k"]: {"ts": 1, "note": ""}})            # an older entry changes nothing
        d.read_wrong()
        self.assertEqual(c.vals["present_1"], 0)
        for n, days in (("%d_00000001.jpg", 8), ("%d_00000002.jpg", 6), ("%d_" + old["k"] + ".jpg", 20)):
            open(os.path.join(kz.PICTURE_DIR, n % (time.time() - days * 86400)), "w").close()
        d.tidy_pictures()
        left = [n.split("_")[1][:8] for n in os.listdir(kz.PICTURE_DIR)]
        self.assertEqual(sorted(left), sorted([old["k"], old["k"], new["k"], "00000002"]))
        d.cfg["pictures"]["days"] = 0
        d.tidy_pictures()
        self.assertEqual(os.listdir(kz.PICTURE_DIR), [])
        d.journal(c, CARS[0], "arrived", {})
        self.assertEqual(d.shots, [])

    def test_consent(self):
        """a new installation takes no picture before the privacy information is confirmed; one from before goes on"""
        d, c = self.service(consent={"ask": True})
        self.assertFalse(d.trigger("einfahrt", "HTTP"))
        d.flash_test("einfahrt")
        self.assertTrue(d.jobs.empty() and not self.asked)
        told, old, mark = [], kz.notify, os.path.join(kz.DATADIR, "datenschutz_gemeldet")
        kz.notify = lambda t, *a: told.append(t)
        try:
            if os.path.exists(mark):
                os.remove(mark)
            d.ask_consent()
            d.ask_consent()
            self.assertEqual(len(told), 1)
            os.remove(mark)
            d, c = self.service(consent={"ask": False, "info": {"ts": 5, "info_text": 1, "user": "x"}, "plates": 0})
            d.ask_consent()
            self.assertEqual(len(told), 1)
        finally:
            kz.notify = old
        self.assertTrue(d.trigger("einfahrt", "HTTP"))
        self.assertTrue(self.service()[0].trigger("einfahrt", "HTTP"))

    def test_journal_expires(self):
        d, c = self.service()
        rows = [{"ts": int(time.time() - n * 86400), "k": "0000000%d" % n, "event": "arrived"} for n in (1, 5, 9)]
        kz.write_json(kz.JOURNAL_FILE, rows)
        d.cfg["journal"]["days"] = 0
        d.tidy_journal()
        self.assertEqual(kz.read_json(kz.JOURNAL_FILE), rows)
        d.cfg["journal"]["days"] = 6
        d.tidy_journal()
        self.assertEqual(kz.read_json(kz.JOURNAL_FILE), rows[:2])

    def test_no_picture_no_harm(self):
        d, c = self.service()

        def broken(*a):
            raise kz.WorkerError("weg")
        d.worker.call = broken
        d.journal(c, CARS[0], "arrived", {})
        d.take_shots(c)
        self.assertEqual([("pic" in e, e["event"]) for e in kz.read_json(kz.JOURNAL_FILE)], [(False, "arrived")])

    def truck(self, d, c, event="gone"):
        d.entry(c, {"id": 0, "service": 21, "category": "Müllabfuhr", "vehicle": "Huber", "event": event}, 30)
        self.assertEqual(d.waste_ts, 0)                                         # the main loop looks at once
        d.waste_update()
        return c.vals["waste_done"]

    def test_garbage(self):
        self.calendar(Altpapier=0, Restabfall=1)
        d, c = self.service(waste={"hour": 0})
        self.assertEqual([p["name"] for p in d.waste["places"]], ["Daheim"])    # "Arbeit" has no dates
        self.assertEqual([c.vals["waste_" + k] for k in ("today", "tomorrow", "done")], [1, 1, 0])
        self.assertEqual(c.texts["waste_text"], "Heute: Altpapier; Morgen: Restabfall")
        d.waste_update()
        self.assertEqual(self.told, ["Morgen wird abgeholt: Restabfall. Bitte hinausstellen."])      # only once
        self.assertEqual(self.truck(d, c, "by"), 0)
        self.assertEqual(self.truck(d, c), 1)
        self.assertEqual(self.truck(d, c), 1)
        self.assertEqual(len(self.told), 2)
        self.assertIn("Tonne kann herein", self.told[1])
        self.assertIn("waste_done", [k for k, _l in kz.output_list(d.cfg)])
        kz.write_json(kz.WRONG_FILE, {e["k"]: {} for e in kz.read_json(kz.JOURNAL_FILE)})
        d.read_wrong()
        self.assertEqual((c.vals["waste_done"], c.vals["courier_day_21"]), (0, 0))
        kz.Daemon().apply_config()                                              # a restart does not repeat the messages
        self.assertEqual(len(self.told), 2)

    def test_garbage_other_day_or_off(self):
        self.calendar(Altpapier=3)
        d, c = self.service()
        self.assertEqual(self.truck(d, c), 0)
        self.assertEqual((self.told, d.waste["next_names"], c.texts["waste_text"]), ([], ["Altpapier"], "-"))
        d.cfg["waste"]["enabled"] = False
        d.waste_update()
        self.assertNotIn("waste_done", c.vals)
        import shutil
        shutil.rmtree(self.abf[1])
        d, c = self.service()                                                   # plugin missing
        self.assertNotIn("waste_done", c.vals)
        self.assertNotIn("waste_done", [k for k, _l in kz.output_list(d.cfg)])


class Access(unittest.TestCase):
    """headlight flash together with the plate and the second proofs"""
    FOB = {"name": "Taster", "topic": "presence/aggregated/discovery/AA", "field": "is_online", "value": "1", "kind": "state"}
    PRESS = {"name": "Taste", "topic": "shelly/t/button/0/event", "field": "", "value": "single_push", "kind": "event"}

    def make(self, mode="all", used=None, output=True):
        for p in (kz.JOURNAL_FILE, kz.PRESENCE_FILE, kz.WRONG_FILE):
            if os.path.exists(p):
                os.remove(p)
        for x in (kz.CFGDIR, kz.DATADIR, kz.LOGDIR, kz.RAMDIR):
            os.makedirs(x, exist_ok=True)
        cars = [dict(CARS[0], access={"flash": True, "output": output, "mode": mode, "proofs": used if used is not None else [self.FOB, self.PRESS]}), CARS[1]]
        kz.write_json(kz.CFG_FILE, {"cameras": [{"id": "einfahrt", "url": "http://10.1.1.1/snap.cgi?chn=11"}], "vehicles": cars, "mqtt": {"enabled": False}, "pictures": {"days": 0}, "waste": {"enabled": False}})
        d = kz.Daemon()
        d.apply_config()
        return d, d.cams["einfahrt"]

    def flash(self, d, c, ts):
        c.flash = me = {"hits": []}
        d.flash_event(c, me, {"type": "flash", "ts": ts, "n": 2, "grey": False, "pos": [.5, .5], "rise": 99})
        return kz.read_json(kz.JOURNAL_FILE, []) or []

    def test_match(self):
        now = time.time()
        d, c = self.make()
        self.assertEqual(self.flash(d, c, now), [])                                 # no plate: nothing
        d.plate_seen(c, 2)                                                          # not switched on for this one
        self.assertEqual(kz.read_json(kz.JOURNAL_FILE, []) or [], [])
        d.plate_seen(c, 1)                                                          # the flash came just before the plate was confirmed
        row = kz.read_json(kz.JOURNAL_FILE)[0]
        self.assertEqual((row["event"], row["vehicle"], row["allowed"], [p["ok"] for p in row["proofs"]]), ("flash", "Enyaq", False, [False, False]))
        self.assertEqual(len(self.flash(d, c, now)), 1)                             # used up: needs the plate again
        d.proofs.message(self.FOB["topic"], '{"is_online": 1, "timestamp": %d}' % now, True)
        d.proofs.message(self.PRESS["topic"], "single_push", False)
        c.near[1] = now - 20
        self.assertTrue(self.flash(d, c, now + .1)[0]["allowed"])
        c.near[1] = now - 40
        self.assertEqual(len(self.flash(d, c, now + .2)), 2)                        # too late
        self.assertEqual(c.vals["open_1"], 1)
        c.opened[1] -= 4
        d.release(c)
        self.assertEqual(c.vals["open_1"], 0)
        c.near[1] = time.time()                                                     # not twice within a minute
        self.assertEqual([(e["allowed"], e["sent"]) for e in self.flash(d, c, time.time())[:1]], [(True, False)])
        self.assertEqual(c.vals["open_1"], 0)

    def test_output(self):
        now = time.time()
        d, c = self.make("plate", [], output=False)                                 # ab Werk: nothing leaves the plugin
        c.near[1] = now
        self.assertEqual([(e["allowed"], e["sent"]) for e in self.flash(d, c, now)], [(True, False)])
        self.assertNotIn("open_1", c.vals)
        self.assertNotIn("open_1", [k for k, _l in kz.output_list(d.cfg)])
        d, c = self.make("plate", [])
        self.assertIn("open_1", [k for k, _l in kz.output_list(d.cfg)])
        c.near[1] = now
        c.flash = me = {"hits": [], "test": True}                                   # the test never opens
        d.flash_event(c, me, {"type": "flash", "ts": now, "n": 2, "grey": False, "pos": [.5, .5], "rise": 99})
        self.assertEqual(c.vals["open_1"], 0)
        c.near[1] = now
        self.assertTrue(self.flash(d, c, now)[0]["sent"])
        self.assertEqual(len(self.flash(d, c, now)), 2)                             # a flash without plate and proof: nothing

    def test_mail(self):
        d, c = self.make("any", [self.FOB])
        sent, calls = [], []
        old = kz.mailer.send
        kz.mailer.send = lambda home, subject, text, picture=None: sent.append((subject, text, picture)) or ""
        self.addCleanup(setattr, kz.mailer, "send", old)
        source, base = os.path.join(kz.RAMDIR, "flash_einfahrt.jpg"), {"ts": time.time(), "test": True, "fps": 14.8, "error": "", "mail": "wait"}

        def call(req, timeout, on_frame=None):
            calls.append(req["cmd"])
            with open(req["out"], "wb") as f:
                f.write(b"masked")
            return {"ok": True}
        d.worker.call = call
        with open(source, "wb") as f:
            f.write(b"raw")
        me = dict(base, hits=[{"ts": time.time(), "n": 2, "grey": True}])
        d.send_mail(c, me)
        self.assertEqual((me["mail"], calls, sent[0][0], sent[0][2]), ("sent", ["shot"], "Lichthupen-Test: erkannt", b"masked"))
        for t in ("2-mal aufgeblendet (graues Nachtbild)", "14,8 Bilder", "Enyaq: Taster nein (noch keine Meldung)", "nicht angesteuert"):
            self.assertIn(t, sent[0][1])
        d.worker.call = lambda *a: {"ok": False}                                    # not masked: never send the raw picture
        d.send_mail(c, dict(base, hits=[], fps=5))
        self.assertEqual((sent[1][0], sent[1][2]), ("Lichthupen-Test: nicht erkannt", None))
        self.assertIn("zu wenige", sent[1][1])
        d.send_mail(c, dict(base, hits=[], error="Videostrom weg"))
        self.assertIn("nicht möglich: Videostrom weg", sent[2][1])
        kz.mailer.send = lambda *a, **k: "kaputt"
        me = dict(base, hits=[])
        d.send_mail(c, me)
        self.assertEqual((me["mail"], me["mail_error"]), ("error", "kaputt"))
        c.flash = me = dict(base, hits=[])
        del me["mail"]
        d.start_mail(c, me)                                                         # not ticked: nothing
        self.assertEqual((len(sent), "mail" in me), (3, False))

    def test_statement_as_text(self):
        with open(os.path.join(HERE, "..", "webfrontend", "htmlauth", "datenschutz.html"), encoding="utf-8") as f:
            t = kz.mailer.plain(f.read() + "<h4>A &amp; B</h4>")
        self.assertIn("\n- Ein Hinweisschild gut sichtbar", t)
        self.assertTrue(t.startswith("Was das Plugin verarbeitet\n") and t.endswith("A & B\n") and "<" not in t)

    def test_mail_settings(self):
        import shutil
        import tempfile
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home)
        os.makedirs(os.path.join(home, "config", "system"))
        self.assertIn("kein Mailserver", kz.mailer.send(home, "x", "y"))
        for smtp, want in (({"ACTIVATE_MAIL": "1", "EMAIL": "a@example.com"}, True), ({"ACTIVATE_MAIL": "0", "EMAIL": "a@example.com"}, False), ({"ACTIVATE_MAIL": "1"}, False), ({"ACTIVATE_MAIL": True, "EMAIL": "a@example.com"}, True)):
            kz.write_json(os.path.join(home, "config", "system", "mail.json"), {"SMTP": smtp})
            self.assertEqual(kz.mailer.settings(home)["active"], want)

    def test_turned_no_pictures(self):
        d, c = self.make("any", [self.FOB])
        calls = []
        d.worker.call = lambda req, *a: calls.append(req["cmd"]) or {"ok": True}
        c.turned = {"why": "view", "view": []}
        d.shots = [("0000000a", int(time.time()), "scene")]
        d.take_shots(c)
        self.assertEqual((calls, d.shots), ([], []))
        me = {"ts": time.time(), "test": True, "fps": 15, "error": "", "hits": []}
        self.assertIn("anders steht", d.mail_text(c, me)[1])
        c.turned = None
        d.shots = [("0000000a", int(time.time()), "scene")]
        d.take_shots(c)
        self.assertEqual(calls, ["shot"])

    def test_several(self):
        now = time.time()
        d, c = self.make("plate", [])
        cfg = kz.read_json(kz.CFG_FILE)
        cfg["vehicles"][1]["access"] = {"flash": True, "output": True, "mode": "any", "proofs": [self.FOB]}
        kz.write_json(kz.CFG_FILE, cfg)
        d.cfg = kz.load_config()
        d.apply_config()
        d.proofs.message(self.FOB["topic"], '{"is_online": 1}', False)
        self.assertEqual([k for k, _l in kz.output_list(d.cfg) if k.startswith("open")], ["open", "open_1", "open_2"])
        c.near[1] = now - 9
        self.assertEqual(self.flash(d, c, now)[0]["vehicle"], "Enyaq")
        c.near[2] = now + 5                                                         # the next car right behind it
        self.assertEqual(self.flash(d, c, now + 6)[0]["vehicle"], "Combo")
        self.assertEqual([c.vals[k] for k in ("open", "open_1", "open_2")], [1, 1, 1])
        c.opened[1] -= 4
        d.release(c)
        self.assertEqual([c.vals[k] for k in ("open", "open_1", "open_2")], [1, 0, 1])
        c.opened[2] -= 4
        d.release(c)
        self.assertEqual([c.vals[k] for k in ("open", "open_1", "open_2")], [0, 0, 0])
        for v in cfg["vehicles"]:
            v["access"]["output"] = False
        kz.write_json(kz.CFG_FILE, cfg)
        d.cfg = kz.load_config()
        d.apply_config()
        self.assertEqual([k for k in c.vals if k.startswith("open")], [])

    def test_without_plate(self):
        now, on, off = time.time(), '{"is_online": 1}', '{"is_online": 0}'
        for mode in ("one", "plate", "any", "all"):
            d, c = self.make(mode, [self.FOB])
            fob, topic = d.cfg["vehicles"][0]["access"]["proofs"][0], self.FOB["topic"]
            d.proofs.message(topic, on, True)
            d.proof_state(d.cfg["vehicles"][0])
            self.assertEqual(self.flash(d, c, now), [], mode)                       # the fob in the parked car
            c.lit = []
            d.proofs.message(topic, off, False)
            d.proofs.check(fob, now - 100)
            d.proofs.message(topic, on, False)
            d.proofs.check(fob, now - 50)
            self.assertEqual(self.flash(d, c, now), [], mode)                       # only a gap in the signal
            c.lit = []
            d.proofs.message(topic, off, False)
            d.proofs.check(fob, now - 900)
            d.proofs.message(topic, on, False)
            d.proofs.check(fob, now - 20)
            rows = self.flash(d, c, now)
            self.assertEqual([(e["plate"], e["sent"]) for e in rows], [(False, True)] if mode in ("one", "plate") else [], mode)

    def test_mode(self):
        now = time.time()
        for mode, used, want in (("any", None, True), ("all", None, False), ("all", [], False), ("any", [], False), ("one", [], False), ("one", None, True), ("plate", [], True)):
            d, c = self.make(mode, used)
            d.proofs.message(self.FOB["topic"], '{"is_online": true}', False)
            c.near[1] = now
            self.assertEqual(self.flash(d, c, now + 1)[0]["allowed"], want)

    def test_proofs(self):
        P, now = kz.proofs.Proofs(), time.time()
        say = lambda p, text, retained=False, at=None: (P.message(p["topic"], text, retained, at or now), P.check(p, now))[1][0]  # noqa: E731
        self.assertFalse(P.check(self.FOB)[0])
        self.assertTrue(say(self.FOB, '{"is_online": 1, "timestamp": %d}' % (now - 10), True))
        self.assertEqual(P.check(self.FOB, now + 400), (False, "Meldung veraltet"))
        for bad in ('{"is_online": 0}', "kaputt", "[1]", "{}", '{"is_online": null}', ""):
            self.assertFalse(say(self.FOB, bad), bad)
        self.assertTrue(say(self.PRESS, "single_push"))
        self.assertFalse(P.check(self.PRESS, now + 61)[0])
        self.assertFalse(say(self.PRESS, "single_push", True))                      # kept by the broker
        self.assertFalse(say(self.PRESS, "long_push"))
        home = {"name": "x", "topic": "a/at_home", "value": "1", "kind": "state"}
        self.assertTrue(say(home, "home"))
        self.assertFalse(say(home, "not_home"))
        self.assertFalse(say(dict(home, value="garage"), "home"))
        self.assertEqual(kz.proofs.clean({"access": {"proofs": [None, {"name": "x"}, self.FOB], "mode": "quatsch"}})["proofs"], [self.FOB])
        self.assertEqual(kz.proofs.clean({"access": "kaputt"}), {"flash": False, "output": False, "mode": "all", "proofs": []})

    def test_suggest(self):
        fob = '{"alias": "Enyaq", "is_online": 1}'
        r = kz.proofs.suggest({"presence/a1/discovery/AA": fob, "presence/aggregated/discovery/AA": fob, "presence/aggregated/events/AA": '{"alias": "Enyaq", "event": "press"}',
                               "presence/aggregated/person/x": '{"name": "Alex", "anwesend": false}', "shelly/ble_taster_enyaq/button/0/event": "single_push", "stellantis/combo/at_home": "1",
                               "stellantis/W0L00000000000001/at_home": "1", "zigbee/flur/occupancy": "true", "ble_presence_abruf/1": fob, "x/presence": "17", "kaputt/x": "{"})
        self.assertEqual([(p["name"], p["kind"], p["now"]) for p in r], [("combo", "state", True), ("Alex", "state", False), ("Enyaq", "state", True), ("flur", "state", True), ("Enyaq", "event", False), ("taster enyaq (Shelly)", "event", False)])
        self.assertIn("/aggregated/", r[2]["topic"])

        now, off = time.time(), '{"alias": "Uhr", "is_online": 0, "timestamp": %d}' % (time.time() - 3 * 86400)
        both = {"p/aggregated/discovery/a": off, "p/x/discovery/A": '{"alias": "Uhr", "is_online": 1}', "s/fern/channel/0/button/1/event": "single_push"}
        r = kz.proofs.suggest(both, {t: now for t in both}, now)                    # the combined topic has fallen silent
        self.assertEqual([(p["name"], p["topic"], p["now"]) for p in r], [("Uhr", "p/x/discovery/A", True), ("fern (Shelly, Taste 2)", "s/fern/channel/0/button/1/event", False)])
        self.assertEqual([p["days"] for p in kz.proofs.suggest({"p/aggregated/discovery/a": off})], [3])

    def test_video_url(self):
        for cam, want in (({"url": "http://10.1.1.1/snap.cgi?chn=11"}, "rtsp://10.1.1.1:554/livestream/12"), ({"url": "rtsp://a/b"}, "rtsp://a/b"), ({"url": "http://a/x.jpg"}, ""),
                          ({"url": "http://a/x.jpg", "video": "rtsp://c/d"}, "rtsp://c/d"), ({"url": "rtsp://a/b", "video": "http://c"}, "")):
            self.assertEqual(kz.video_url(cam), want)


class Unknown(unittest.TestCase):
    def setUp(self):
        for d in (kz.CFGDIR, kz.DATADIR, kz.LOGDIR, kz.RAMDIR):
            os.makedirs(d, exist_ok=True)
        for p in (kz.JOURNAL_FILE, kz.PRESENCE_FILE, kz.UNKNOWN_FILE, kz.EVENTS_FILE):
            if os.path.exists(p):
                os.remove(p)
        kz.write_json(kz.CFG_FILE, {"cameras": [{"id": "einfahrt", "url": "http://x/"}], "vehicles": CARS, "mqtt": {"enabled": False}, "pictures": {"days": 0}, "waste": {"enabled": False}})
        self.d = kz.Daemon()
        self.d.apply_config()
        self.c, ready = self.d.cams["einfahrt"], kz.ocr_ready
        kz.ocr_ready = lambda: True
        self.addCleanup(setattr, kz, "ocr_ready", ready)

    def drive(self, plate="", text="", stays=False, source="HTTP"):
        def call(req, timeout, on_frame=None):
            if req["cmd"] == "lettering":
                return {"ok": True, "place": [.1, .1, .3, .3], "moving": {"texts": said(text) if text else []}, "still": None, "there": None}
            f = {"plates": [{"text": plate, "conf": .97, "weakest": .9, "box": [900, 700, 1000, 730]}] if plate else [], "size": [2560, 1440], "ms": 1, "view": list(range(576))}
            for last in (False, False, True):
                on_frame(dict(f, final=last, plates=f["plates"] if stays or not last else []))
            return {"ok": True, "foreign": 1}
        self.d.worker.call = call
        self.d.scan("einfahrt", source)

    def rows(self):
        return [(r["plate"], r["text"], r["count"]) for r in kz.read_json(kz.UNKNOWN_FILE, [])]

    def stored(self):
        """everything the service wrote to the disk"""
        return "".join(open(os.path.join(p, n), encoding="utf-8").read() for p in {kz.DATADIR, kz.LOGDIR} for n in os.listdir(p) if n.endswith((".json", ".log")))

    def test_plate_only_on_request(self):
        self.drive("W12345X", "Elektro Maier")
        self.drive("W12345X")                                               # nothing legible, plate not allowed
        self.assertEqual(self.rows(), [("", "Elektro Maier", 1)])
        self.assertNotIn("W12345X", self.stored())
        self.d.cfg["keep_unknown"] = True
        self.drive("W12345X", "Elektro Maier")
        self.drive("W12345X")
        self.drive("L999AB")
        self.assertEqual(self.rows(), [("L999AB", "", 1), ("W12345X", "Elektro Maier", 3)])
        self.d.cfg["keep_unknown"] = False
        self.d.apply_config()
        self.assertEqual(self.rows(), [("", "Elektro Maier", 3)])
        self.assertNotIn("W12345X", self.stored())                          # gone from the history as well
        kz.write_json(kz.UNKNOWN_FILE, [dict(r, ts=r["ts"] - 8 * 86400) for r in kz.read_json(kz.UNKNOWN_FILE)])
        self.d.tidy_unknown()
        self.assertEqual(self.rows(), [])

    def test_no_plates_from_the_road(self):
        self.d.cfg["keep_unknown"] = True
        for ground, plate, where in (([[0, 0], [.2, 0], [.2, .2]], "", "street"), ([[0, 0], [1, 0], [1, 1], [0, 1]], "W12345X", "own")):
            self.c.said = {}
            kz.write_json(kz.UNKNOWN_FILE, [])
            self.d.cfg["cameras"][0]["ground"] = ground
            self.drive("W12345X", "Elektro Maier")
            self.assertEqual(self.rows(), [(plate, "Elektro Maier", 1)])
            self.assertEqual("W12345X" in self.stored(), bool(plate))
            self.assertEqual(kz.read_json(kz.JOURNAL_FILE)[0]["where"], where)

    def test_adopted_by_plate(self):
        self.d.cfg["courier"]["own"] = [{"no": 21, "name": "Huber", "words": [], "plate": "W-12345 X", "category": "Müllabfuhr"}]
        self.d.apply_config()
        self.drive("W12345X")
        c = self.c.vals
        self.assertEqual((c["seen_21"], c["courier_day_21"], c["unknown"], self.rows()), (1, 1, 0, []))
        self.c.said = {}
        self.drive("W12345X", stays=True)
        self.assertEqual(self.c.courier["id"], 21)
        self.drive("W12345X", stays=True, source="Nachkontrolle")
        self.assertEqual(self.c.courier["missing"], 0)
        self.drive(source="Nachkontrolle"); self.drive(source="Nachkontrolle")
        self.assertEqual((self.c.courier, c["courier_day_21"]), (None, 2))
        self.assertEqual([e["event"] for e in kz.read_json(kz.JOURNAL_FILE)], ["gone", "here", "by"])


IMG = os.environ.get("KZ_TEST_IMAGE")          # photo with plate 5AU5341, needs the recognition libraries (KZ_REAL_PY)


@unittest.skipUnless(IMG and os.environ.get("KZ_REAL_PY"), "KZ_TEST_IMAGE/KZ_REAL_PY nicht gesetzt")
class Real(unittest.TestCase):
    """real recognition over a camera with Digest login"""

    def test_scan(self):
        data = open(IMG, "rb").read()

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                import hashlib, re
                h = lambda s: hashlib.md5(s.encode()).hexdigest()  # noqa: E731
                f = dict(re.findall(r'(\w+)="?([^",]+)"?', self.headers.get("Authorization") or ""))
                good = f and f.get("response") == h(":".join((h("kz:cam:pw/1"), f["nonce"], f.get("nc", ""), f.get("cnonce", ""), "auth", h("GET:" + self.path))))
                self.send_response(200 if good else 401)
                if not good:
                    self.send_header("WWW-Authenticate", 'Digest realm="cam", nonce="abc", qop="auth"')
                self.send_header("Content-Length", str(len(data) if good else 0))
                self.end_headers()
                if good:
                    self.wfile.write(data)
        s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        kz.BINDIR, kz.VENV_PY = os.path.join(HERE, "..", "bin"), os.environ["KZ_REAL_PY"]
        kz.MODEL_HOME = os.environ.get("KZ_MODELS") or os.path.expanduser("~")
        os.makedirs(kz.DATADIR, exist_ok=True)
        w = kz.Worker()
        cam = {"url": "http://127.0.0.1:%d/snap.cgi" % s.server_port, "user": "kz", "password": "pw/1"}
        frames = []
        try:
            res = w.call({"cmd": "scan", "camera": cam, "seconds": 20, "interval": 0.3}, 60, lambda f: frames.append(f) or len(frames) >= 2)
            self.assertTrue(res["ok"], res)
            print("\nBild %s: %s, %s ms, Kamera %s ms, %s MB" % (frames[1]["size"], frames[1]["plates"], frames[1]["ms"], frames[1]["camera_ms"], res["rss"]))
            self.assertEqual([p["text"] for p in frames[1]["plates"]], ["5AU5341"])
            if os.path.exists("/proc/self/statm"):
                self.assertGreater(res["rss"], 100)
            self.assertLessEqual(len(frames), 3)                      # "stop" ends the scan early
            out = os.path.join(TMP, "p.jpg")
            self.assertTrue(w.call({"cmd": "picture", "camera": cam, "recognize": True, "out": out}, 60)["ok"])
            self.assertGreater(os.path.getsize(out), 5000)
            bad = w.call({"cmd": "scan", "camera": dict(cam, password="falsch99"), "seconds": 5}, 60)
            self.assertEqual((bad["ok"], bad["error"]), (False, "Benutzer oder Passwort der Kamera falsch"))
        finally:
            w.stop()
            s.shutdown()


if __name__ == "__main__":
    unittest.main()
