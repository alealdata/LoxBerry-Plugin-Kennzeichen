import json, os, shutil, sys, tempfile, threading, time, types, unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp()
os.environ["LBHOMEDIR"] = TMP
sys.path.insert(0, os.path.join(HERE, "..", "bin"))
import lettering
import plates, presence, worker, kennzeichen as kz  # noqa: E402
import watch as kz_watch  # noqa: E402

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

    def test_misread(self):
        cars = [{"id": 1, "plate": "GX-837KB"}, {"id": 2, "plate": "MD-311CD"}]
        for t, want in (("GX887KB", 1), ("GK887KB", 1), ("GX837KD", 1), ("GX837KB", 1), ("GX847KB", None), ("GX887KDX", None), ("GX887RP", None), ("", None), ("MD311CD", 2), ("MD388CD", None)):
            v = plates.misread(t, cars)
            self.assertEqual(v and v["id"], want, t)
        self.assertIsNone(plates.find_vehicle("GK887KB", cars))      # never enough to recognise or to open anything
        self.assertIsNone(plates.misread("GX887KB", [cars[0], {"id": 3, "plate": "GX867KB"}]))
        e = [{"id": 1, "pos": [.5, .5], "width": .04}]
        p = lambda text, x, conf=.97: {"text": text, "conf": conf, "box": [x - 20, 490, x + 20, 510]}  # noqa: E731
        self.assertTrue(worker.stands(p("GK887KB", 505), e, cars, 1000, 1000))
        self.assertTrue(worker.stands(p("7X", 505, .4), e, cars, 1000, 1000))
        self.assertFalse(worker.stands(p("GK887KB", 600), e, cars, 1000, 1000))
        self.assertFalse(worker.stands(p("W12345X", 505), e, cars, 1000, 1000))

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

    def test_garage(self):
        """gone into the garage: stays present without being seen, until it is seen leaving"""
        g, T = [[0, .77], [.3, .5], [.64, .25], [.68, 0], [1, 0], [1, 1], [0, 1]], 10000    # road at the upper left
        road, road2, yard, near = (.1, .5), (.4, .2), (.4, .7), (.68, .3)

        def go(st, t, now=T, gate=False, zone=GARAGE, ground=g):
            e, new = presence.decide(st, t, zone, True, ground, gate, now)
            return e, new.get("present"), bool(new.get("hidden")), new
        away, seen = {"present": 0, "since": 1}, lambda *p: track(*p, visible=False)  # noqa: E731
        for zone in (GARAGE, None):                                                          # the property alone is enough, too
            e, p, h, st = go(away, seen(road, yard), zone=zone)                              # vanishes before it is in the garage area
            self.assertEqual((e, p, h), ("arrived", 1, True))
            for n in range(5):                                                               # never seen again: still there
                e, p, h, st = go(st, None, T + 100 * n, zone=zone)
                self.assertEqual((e, p, h), ("", 1, True))
            self.assertEqual(go(st, seen(yard, road), T + 9000, zone=zone)[:3], ("left", 0, False))
            self.assertEqual(go(st, seen(road, road2), T + 9000, zone=zone)[:3], ("left", 0, False))      # read only when it was on the road already
        self.assertEqual(go(away, seen(yard, near))[:3], ("arrived", 1, True))               # towards the garage
        self.assertEqual(go({"present": 1, "pos": [.8, .2]}, seen(near, yard))[:2], ("left", 0))
        self.assertEqual(go(away, seen(road, road2))[:2], ("", 0))                           # only drove past

    def test_hidden_road(self):
        """the road is blackened: cars are seen on the property only. Garage at the lower edge, parking place at the upper right"""
        g, zone = [[0, .78], [.27, .575], [.44, .39], [.64, .25], [.69, 0], [1, 0], [1, 1], [0, 1]], {"x": .2, "y": .7, "w": .8, "h": .3}
        away, inside, parked = {"present": 0, "since": 1}, {"present": 1, "since": 1, "hidden": True, "pos": [.6, .9]}, {"present": 1, "since": 1, "pos": [.81, .24]}
        for st, way, want in ((parked, [(.81, .24), (.6, .4), (.4, .5)], ("left", 0)), (parked, [(.81, .24), (.6, .33)], ("left", 0)), (parked, [(.81, .24), (.6, .45), (.25, .63)], ("left", 0)),
                              (parked, [(.81, .24), (.7, .5), (.6, .66)], ("", 1)), (away, [(.35, .62), (.5, .65)], ("arrived", 1)), (away, [(.55, .4), (.55, .6)], ("arrived", 1)),
                              (inside, [(.6, .85), (.35, .6)], ("left", 0)), (inside, [(.6, .85), (.5, .45)], ("left", 0))):
            t = presence.Track(way[0], .045)
            for p in way[1:]:
                t.add(p, .045)
            e, new = presence.decide(st, t, zone, True, g, False, 10000)
            self.assertEqual((e, new["present"]), want, way)

    def test_yard(self):
        """29 Dec: from the parking place across the yard and away, passing near the garage area; the garage door did not move"""
        g, zone = [[0, .78], [.27, .575], [.44, .39], [.64, .25], [.69, 0], [1, 0], [1, 1], [0, 1]], {"x": .2, "y": .7, "w": .8, "h": .3}
        parked, T = {"present": 1, "since": 1, "pos": [.81, .24]}, 10000

        def go(way, gate=False, contact=True, st=parked, now=T):
            t = presence.Track(way[0], .045) if way else None
            for p in way[1:]:
                t.add(p, .045)
            e, new = presence.decide(st, t, zone, True, g, gate, now, contact)
            return e, new["present"], new
        left, shut = [(.72, .34), (.42, .6)], [(.72, .34), (.6, .66)]
        self.assertEqual([go(left, contact=c)[:2] for c in (True, False)], [("left", 0)] * 2)
        self.assertEqual(go([(.72, .34), (.295, .64)])[:2], ("left", 0))
        self.assertEqual(go(left, gate=True)[:2], ("", 1))                                   # the door has moved: into the garage
        self.assertEqual([go(shut, contact=c)[:2] for c in (True, False)], [("left", 0), ("", 1)])
        self.assertEqual(go([(.72, .34), (.6, .75)])[:2], ("", 1))                           # seen in the garage area
        self.assertEqual(go([], gate=True, st=go(shut)[2], now=T + 60)[:2], ("arrived", 1))  # the door closes behind it
        self.assertEqual(go([], gate=False, st=go(left)[2], now=T + 60)[:2], ("", 0))
        self.assertEqual(go([(.35, .62), (.5, .65)], st={"present": 0, "since": 1})[:2], ("arrived", 1))

    def test_areas(self):
        """carport and garage: names, and what a car that vanishes there means"""
        g = [[0, .78], [.27, .575], [.44, .39], [.64, .25], [.69, 0], [1, 0], [1, 1], [0, 1]]
        zone, second = {"x": .2, "y": .7, "w": .8, "h": .3}, {"id": 2, "name": "Halle", "kind": "garage", "x": 0, "y": .85, "w": .15, "h": .15}
        port = {"id": 1, "name": "Carport", "kind": "open", "x": .7, "y": 0, "w": .3, "h": .4}
        cam = {"zone": zone, "areas": [port, second], "ground": g}

        def go(st, *way, gate=False):
            t = presence.Track(way[0], .045)
            for p in way[1:]:
                t.add(p, .045)
            e, new = presence.decide(st, t, presence.garage_for(kz.garages(cam), t, st), True, g, gate, 10000, True, [port])
            return e, kz.place(cam, new)
        away, parked = {"present": 0, "since": 1}, {"present": 1, "since": 1, "pos": [.81, .24]}
        self.assertEqual(go(away, (.3, .62), (.6, .45), (.78, .28)), ("arrived", "Carport"))
        self.assertEqual(go(parked, (.72, .34), (.42, .6)), ("left", "weg"))
        self.assertEqual(go(parked, (.78, .3), (.6, .8)), ("", "Garage"))
        self.assertEqual(go({"present": 1, "since": 1, "hidden": True, "pos": [.6, .9]}, (.6, .85), (.78, .28)), ("", "Carport"))
        self.assertEqual([kz.place(cam, p) for p in ({"present": None}, {"present": 1, "pos": [.6, .5]}, {"present": 1, "pos": None}, {"present": 1, "hidden": True, "pos": [.1, .9]},
                                                     {"present": 1, "hidden": True, "pos": [.6, .6]})], ["-", "Grundstück", "da", "Halle", "Garage"])
        self.assertEqual((kz.place({}, {"present": 1, "hidden": True, "pos": [.6, .6]}), presence.garage_for([], None, {})), ("Garage", None))

    def test_corners(self):
        """areas with free corners; the rectangle around them alone does not count"""
        tri = {"x": .2, "y": .2, "w": .6, "h": .6, "poly": [[.2, .2], [.8, .8], [.2, .8]]}
        self.assertEqual([presence.inside(p, tri) for p in ((.3, .7), (.7, .3), (.9, .9), None)], [True, False, False, False])
        self.assertEqual(presence.gap((.3, .7), tri), 0)
        self.assertAlmostEqual(presence.gap((.1, .5), tri), .1)
        self.assertGreater(presence.gap((.7, .3), tri), .1)
        cam = {"areas": [dict(tri, id=1, name="Carport", kind="open")], "zone": {"x": 0, "y": .9, "w": 1, "h": .1, "poly": [[0, .9], [1, .9], [1, 1], [0, 1]]}}
        self.assertEqual([kz.place(cam, {"present": 1, "pos": p}) for p in ([.3, .7], [.7, .3], [.5, .95])], ["Carport", "Grundstück", "Garage"])
        box = lambda x, y: [x * 1000 - 50, y * 500 - 10, x * 1000 + 50, y * 500 + 10]  # noqa: E731
        self.assertEqual([worker.in_roi(tri, box(*p), 1000, 500) for p in ((.3, .7), (.7, .3), (.1, .1))], [True, False, False])
        self.assertEqual([worker.in_roi(q, box(.7, .3), 1000, 500) for q in (None, {"x": .5, "y": 0, "w": .5, "h": .5}, {"x": 0, "y": 0, "w": .5, "h": .5})], [True, True, False])

        class A:
            def analyze(self, img, roi, parts=None, tile=0): return [{"text": t, "conf": 1, "box": box(.7, .3)} for t in ("X99999Y", "W12345X")]
        found = worker.find_plates(A(), __import__("numpy").zeros((500, 1000, 3), "uint8"), {"camera": {"roi": tri}, "vehicles": [{"id": 1, "name": "x", "plate": "W-12345X", "enabled": True}]})
        self.assertEqual([p["text"] for p in found], ["W12345X"])                            # foreign ones only inside the corners

    def test_gate(self):
        """nothing drawn: the contact of the garage door decides"""
        T, seen = 10000, lambda *p: track(*p, visible=False)  # noqa: E731
        go = lambda st, t, now=T, gate=True: presence.decide(st, t, None, True, None, gate, now)  # noqa: E731
        away = {"present": 0, "since": 1}
        e, st = go(away, seen(EDGE, OUT))
        self.assertEqual((e, st["present"], st["hidden"]), ("arrived", 1, True))
        self.assertEqual(go(st, None, T + 60, False)[1]["present"], 1)
        e, out = go(st, seen(OUT, EDGE), T + 9000)
        self.assertEqual((e, out["present"]), ("left", 0))
        out["since"] = T + 9000                                                              # the door closes behind it
        self.assertEqual(go(out, None, T + 9030)[1]["present"], 0)
        self.assertEqual(go(out, seen(OUT, EDGE), T + 9030)[0], "")
        e, st = go(away, seen(EDGE, OUT), gate=False)                                        # the door closes later
        self.assertEqual((e, st["present"]), ("", 0))
        self.assertEqual(go(st, None, T + 60)[0], "arrived")
        self.assertEqual(go(st, None, T + 600)[0], "")
        e, st = go({"present": 1, "since": T - 30, "pos": list(OUT)}, seen(OUT, IN))         # waited in front of the door, then drove in
        self.assertEqual((e, st["hidden"]), ("", True))
        e, st = go({"present": 1, "since": 1, "pos": list(OUT)}, None)                       # the same, but it was not seen moving
        self.assertEqual((e, st["missing"]), ("", 1))
        self.assertEqual(go(st, None, T + 150, False)[1]["hidden"], True)
        e, st = go({"present": 1, "since": 1, "hidden": True, "pos": list(IN)}, track(IN, OUT))   # comes out, stands in front of it, then leaves
        self.assertEqual((e, "hidden" in st), ("", False))
        self.assertEqual(go(st, seen(OUT, EDGE), T + 60)[0], "left")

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

    def test_own_vehicle(self):
        """lettering as an additional sign of an own vehicle"""
        cars = [{"id": 1, "name": "Bus", "words": ["Unterwegs", "zukunft", "Musterwerk"]}, {"id": 2, "name": "Kombi", "words": ["Tischlerei Holz"]}, {"id": 3, "name": "Rad"}]
        who = lambda *t, **k: (lettering.own_vehicle(said(*t, **k), cars) or {}).get("id")  # noqa: E731
        self.assertEqual([who("Unterwegs", "für die"), who("rwegs", "zukunft."), who("Unterwegs"), who("Holz"), who("TISCHLEREI HOLZ"), who(), who("Musterwerk", "zukunft", conf=.3)], [None, 1, None, None, 2, None, None])
        cars.append({"id": 4, "name": "Bus 2", "words": ["Unterwegs", "zukunft"]})
        self.assertEqual([who("Unterwegs", "zukunft"), who("Unterwegs", "zukunft", "Musterwerk")], [None, 1])   # both look the same: nobody
        self.assertEqual(lettering.own_vehicle(said("Tischlerei Holz"), [dict(cars[1], enabled=False)]), None)

    def test_generic(self):
        """words of many company cars never decide alone; the page knows the same words"""
        car = [{"id": 1, "words": ["Energie", "für die", "Musterwerk"]}]
        who = lambda *t: bool(lettering.own_vehicle(said(*t), car))  # noqa: E731
        self.assertEqual([who("Energie", "für die"), who("Energie", "Musterwerk"), who("Musterwerk")], [False, True, False])
        self.assertEqual([lettering.generic(t) for t in ("Unser Service", "Für die", "Komm mit", "Gärtnerei Blume")], [True, True, False, False])
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "webfrontend", "htmlauth", "ui.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertEqual(set(__import__("re").search(r'COMMON = new Set\("([^"]*)"', js).group(1).split()), lettering.COMMON)

    def test_suggest(self):
        s = lettering.suggest
        a = s([], ["Komm mit!", "Energie", "DPD", "Unterwegs"], ["unterwegs"], 1000)
        self.assertEqual(a, [{"text": "Komm mit!", "n": 1, "ts": 1000}])
        self.assertEqual(s(a, ["KOMM MIT"], [], 1100)[0]["n"], 1)                             # still the same drive
        a = s(a, ["KOMM MIT"], [], 5000)
        self.assertEqual((a[0]["n"], len(a)), (2, 1))
        self.assertEqual(s(a, [], ["Komm mit"], 5001), [])                                     # adopted or refused
        self.assertEqual(s(a, [], [], 5001 + 61 * 86400), [])

    def test_learn(self):
        """the service reads the own car only when the scan says so, and forgets what was adopted"""
        self.own_scan([("", 0, 0)], (), {"present": 0}, ())
        if os.path.exists(kz.SUGGEST_FILE):
            os.remove(kz.SUGGEST_FILE)
        d, asked = kz.Daemon(), []
        d.apply_config()

        def call(req, timeout, on_frame=None):
            if req["cmd"] == "lettering":
                asked.append(req.get("own"))
                return {"ok": True, "texts": said("Komm mit", "W 12345")}
            return {"ok": True, "foreign": 0, "own": 1}
        d.worker.call = call
        d.scan("einfahrt", "HTTP")
        rows = kz.read_json(kz.SUGGEST_FILE)
        self.assertEqual((asked, [r["text"] for r in rows["1"]]), ([True], ["Komm mit"]))
        d.cfg["vehicles"][0]["words"] = ["Komm mit"]
        d.apply_config()
        self.assertEqual(kz.read_json(kz.SUGGEST_FILE), {})
        d.cfg["courier"]["lettering"] = False
        d.scan("einfahrt", "HTTP")
        self.assertEqual(asked, [True])

    def own_scan(self, plates, texts, state, words=("Unterwegs", "zukunft")):
        """one recognition with a foreign looking vehicle -> (state, events of the journal, is there an unknown vehicle)"""
        for d in (kz.CFGDIR, kz.DATADIR, kz.LOGDIR, kz.RAMDIR):
            os.makedirs(d, exist_ok=True)
        for p in (kz.JOURNAL_FILE, kz.PRESENCE_FILE, kz.UNKNOWN_FILE):
            if os.path.exists(p):
                os.remove(p)
        kz.write_json(kz.CFG_FILE, {"cameras": [{"id": "einfahrt", "url": "http://x/"}], "vehicles": [{"id": 1, "name": "Bus", "plate": "RI-123AB", "enabled": True, "words": list(words)}],
                                    "mqtt": {"enabled": False}, "pictures": {"days": 0}, "waste": {"enabled": False}})
        d = kz.Daemon()
        d.apply_config()
        c, ready = d.cams["einfahrt"], kz.ocr_ready
        kz.ocr_ready = lambda: True
        self.addCleanup(setattr, kz, "ocr_ready", ready)
        c.presence[1] = dict(state)

        def call(req, timeout, on_frame=lambda f: None):
            if req["cmd"] == "lettering":
                return {"ok": True, "place": None, "moving": {"texts": said(*texts)}, "still": None, "there": None}
            if req["cmd"] != "scan":
                return {"ok": True}
            for n, (text, conf, y) in enumerate(plates):
                on_frame({"plates": [{"text": text, "conf": conf, "weakest": .3, "box": [1230, y, 1330, y + 30]}] if text else [], "size": [2560, 1440], "ms": 1, "final": n == len(plates) - 1, "view": list(range(576))})
            return {"ok": True, "foreign": 1}
        d.worker.call = call
        d.scan("einfahrt", "ONVIF (Bewegung)")
        return c.presence[1].get("present"), [(e["event"], e["id"]) for e in reversed(kz.read_json(kz.JOURNAL_FILE, []) or [])], bool(kz.read_json(kz.UNKNOWN_FILE, []))

    def test_own_lettering(self):
        there, away, text = {"present": 1, "pos": [.5, .3], "width": .04, "missing": 0, "since": 1}, {"present": 0, "since": 1}, ("Unterwegs", "zukunft")
        come = [("", 0, 0), ("RI123AB", .6, 700)]
        self.assertEqual(self.own_scan([("", 0, 0)], text, away), (0, [("lettering", 1)], False))              # lettering alone: only the journal
        self.assertEqual(self.own_scan([("", 0, 0)], text, away, ()), (0, [("lettering", 0)], True))            # not adopted yet: foreign
        self.assertEqual(self.own_scan([("", 0, 0)], ("Gärtnerei", "Blume"), away), (0, [("lettering", 0)], True))
        self.assertEqual(self.own_scan(come, text, away), (1, [("arrived", 1), ("lettering", 1)], False))       # plate read badly and the lettering
        self.assertEqual(self.own_scan(come, (), away)[:2], (0, []))                                          # badly read plate alone
        drive = [("RI123AB", .6, 700), ("RI128AB", .95, 1000), ("", 0, 0)]                                      # one plate right, one nearly
        self.assertEqual([self.own_scan(drive, t, there)[0] for t in (text, ())], [0, 1])                      # drives away: only with the lettering
        self.assertEqual(self.own_scan([("RI999ZZ", .6, 700), ("", 0, 0)], text, there)[1], [("lettering", 1)])

    def test_adopt(self):
        """entries from before belong to the vehicle as soon as its lettering is adopted"""
        self.own_scan([("", 0, 0)], ("Unterwegs", "zukunft"), {"present": 0}, ())
        cfg = kz.read_json(kz.CFG_FILE)
        cfg["vehicles"][0]["words"] = ["Unterwegs", "zukunft", 5, ""]
        kz.write_json(kz.CFG_FILE, cfg)
        d = kz.Daemon()
        d.apply_config()
        self.assertEqual([(e["id"], e["vehicle"], e["text"]) for e in kz.read_json(kz.JOURNAL_FILE)], [(1, "Bus", "Unterwegs, zukunft")])
        self.assertEqual((kz.read_json(kz.UNKNOWN_FILE), d.cfg["vehicles"][0]["words"]), ([], ["Unterwegs", "zukunft"]))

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
        self.assertEqual((c.vals["present_1"], c.presence[1]["pos"]), (1, [.1, .1]))             # it is looked for where it vanished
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
        d.flash_event(c, me, {"type": "flash", "ts": ts, "n": 2, "grey": False, "pos": [.5, .5], "rise": 99, "car": True})
        return kz.read_json(kz.JOURNAL_FILE, []) or []

    def test_lamp(self):
        """2026-12-30: a lamp in the carport flickered 34 times within an hour, a car on the road had its lights on"""
        now = time.time()
        d, c = self.make("plate", [])
        if os.path.exists(kz.LAMPS_FILE):
            os.remove(kz.LAMPS_FILE)
        base = {"type": "flash", "n": 2, "grey": False, "pos": [.88, .09], "rise": 31}
        told = []
        c.watcher = mock.Mock(alive=lambda: True, tell=lambda **kw: told.append(kw))
        c.near[1] = now
        c.flash = me = {"hits": [], "test": True}
        for i in range(8):                                                          # the test teaches nothing: there the user tries until it works
            d.flash_event(c, me, dict(base, ts=now + 60 * i, weak=True, need=50))
        self.assertEqual((kz.lamps("einfahrt"), me["hits"], me["weak"][-1]["rise"]), ([], [], 31))
        c.flash = me = {"hits": []}
        for i, x in enumerate((.88, .90, .87)):
            d.flash_event(c, me, dict(base, ts=now + 90 * i, pos=[x, .09], weak=True))
        self.assertEqual((kz.lamps("einfahrt"), told), ([], []))
        d.flash_event(c, me, dict(base, ts=now + 275, weak=True))
        self.assertEqual([len(kz.lamps("einfahrt", now + 300)), len(told[0]["lamps"])], [1, 1])
        self.assertAlmostEqual(kz.lamps("einfahrt", now + 300)[0][0], .88, 1)
        self.assertEqual(kz.lamps("einfahrt", now + 8 * 86400), [])
        self.assertEqual((me["hits"], kz.read_json(kz.JOURNAL_FILE, []) or []), ([], []))
        self.assertEqual(c.vals["open_1"], 0)

    def test_at_vehicle(self):
        """bright enough, but no car there: nothing, although the plate was read"""
        now = time.time()
        d, c = self.make("plate", [])
        c.near[1], c.at[1] = now, (.3, .8, .04)
        c.flash = me = {"hits": []}
        far = {"type": "flash", "ts": now, "n": 2, "grey": False, "pos": [.7, .2], "rise": 99, "weak": False, "car": False}
        d.flash_event(c, me, far)
        self.assertEqual((kz.read_json(kz.JOURNAL_FILE, []) or [], c.vals["open_1"]), ([], 0))
        d.flash_event(c, me, dict(far, pos=[.38, .85]))                             # at its plate
        self.assertEqual([e["sent"] for e in kz.read_json(kz.JOURNAL_FILE)], [True])

    def test_close(self):
        """2026-12-31: whoever leaves flashes to close the door; it must never close on a car that comes or is still in the doorway"""
        now = time.time()
        zone = {"x": .7, "y": .6, "w": .3, "h": .4}

        def run(p, gates, close=True, plate=True, road=False, pos=(.4, .3), car=True, test=False, contact=True, at=0):
            d, c = self.make("plate", [])
            d.cfg["vehicles"][0]["access"]["close"] = close
            d.cfg["cameras"][0].update(zone=zone, watch=[{"kind": "state", "topic": "shelly/tor/contact", "name": "tor"}] if contact else [])
            c.vals.update(close=0, close_1=0)
            c.presence[1], c.gates = dict(p), [now - g for g in gates]
            if plate:
                c.near[1] = now
            c.flash = me = {"hits": [], "test": test}
            d.flash_event(c, me, {"type": "flash", "ts": now - at, "n": 2, "grey": False, "pos": list(pos), "rise": 60, "car": car, "road": road})
            return [k for k in ("open", "open_1", "close", "close_1") if c.vals.get(k)], d, c
        # leaving without "close": the door is never opened (wish of the user)
        home, gone, away, came = [{"present": n, "since": now - s} for n, s in ((1, 9000), (0, 30), (0, 9000), (1, 20))]
        self.assertTrue(kz.has_contact({"watch": [{"kind": "state", "topic": "shelly/tor/contact"}]}))
        shut, up = ["close", "close_1"], ["open", "open_1"]
        for name, want, kw in (("steht davor", shut, {"p": home, "gates": [40]}), ("schon weg", shut, {"p": gone, "gates": [60]}), ("auf der Straße", shut, {"p": home, "gates": [40], "road": True}),
                               ("ohne Kontakt", shut, {"p": home, "gates": [], "contact": False}),
                               ("kommt", up, {"p": away, "gates": []}), ("kommt, Tor schon offen", up, {"p": away, "gates": [40]}), ("eben eingetroffen", up, {"p": came, "gates": [40]}),
                               ("Tor nicht bewegt", up, {"p": home, "gates": [4000]}), ("nicht eingeschaltet", [], {"p": home, "gates": [40], "close": False}),
                               ("noch in der Garage", [], {"p": home, "gates": [40], "pos": (.8, .8)}), ("Tor bewegt sich", [], {"p": home, "gates": [4]}), ("Tor danach bewegt", [], {"p": home, "gates": [40, 2], "at": 8}),
                               ("kein Kennzeichen", [], {"p": home, "gates": [40], "plate": False}), ("kein Auto", [], {"p": home, "gates": [40], "car": False}), ("Test", [], {"p": home, "gates": [40], "test": True}),
                               ("Ankunft auf der Straße", [], {"p": away, "gates": [40], "road": True}), ("Straße, aus", [], {"p": home, "gates": [40], "road": True, "close": False})):
            with self.subTest(name):
                self.assertEqual(run(**kw)[0], want)
        _on, d, c = run(home, [40])
        self.assertEqual([(e["sent"], e.get("close")) for e in kz.read_json(kz.JOURNAL_FILE)], [(True, True)])
        c.closed[1] -= 4
        d.release(c)
        self.assertEqual((c.vals["close"], c.vals["close_1"]), (0, 0))
        self.assertEqual([k for k, _l in kz.output_list(d.cfg) if k.startswith("close")], ["close", "close_1"])
        fob = dict(self.FOB)
        d.cfg["vehicles"][0]["access"]["proofs"] = [fob]
        d.proofs.fresh = lambda p, now=None: True                                   # the fob has just come: an arrival, whatever the state says
        self.assertFalse(d.leaving(c, d.cfg["vehicles"][0], now))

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
        d.flash_event(c, me, {"type": "flash", "ts": now, "n": 2, "grey": False, "pos": [.5, .5], "rise": 99, "car": True})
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
        self.assertEqual(kz.proofs.clean({"access": "kaputt"}), {"flash": False, "output": False, "close": False, "spot": False, "mode": "all", "proofs": []})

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

    def test_misread(self):
        """an own plate with one wrong character is no foreign vehicle, neither now nor in what was stored before"""
        self.d.cfg["keep_unknown"] = True
        self.drive("RI123AE")
        self.assertEqual((self.rows(), self.d.events, self.c.last_scan["result"]), ([], [], "unsicher"))
        self.drive("W12345X")
        self.assertEqual(([e["plate"] for e in self.d.events], len(self.rows())), (["W12345X"], 1))
        self.d.events.append(dict(self.d.events[0], plate="RI123AE"))
        kz.write_json(kz.UNKNOWN_FILE, kz.read_json(kz.UNKNOWN_FILE) + [{"ts": int(time.time()), "plate": "RI123AE", "text": "", "count": 1, "camera": "einfahrt"}])
        self.d.tidy_unknown()
        self.assertEqual(([e["plate"] for e in self.d.events], [r[0] for r in self.rows()]), (["W12345X"], ["W12345X"]))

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


class Speech(unittest.TestCase):
    """spoken messages: quiet times, wording, sending"""
    def at(self, day, clock):                                  # 2026-12-28 is a Monday
        return time.mktime(time.strptime("2026-12-%d %s" % (28 + day, clock), "%Y-%m-%d %H:%M")) if day < 4 else time.mktime(time.strptime("2027-01-0%d %s" % (day - 3, clock), "%Y-%m-%d %H:%M"))

    def test_quiet(self):
        q = lambda d, a, b, on=True: {"enabled": on, "times": [{"days": d, "from": a, "to": b}]}  # noqa: E731
        every, sp = list(range(7)), kz.speech.is_quiet
        for clock, want in (("20:59", False), ("21:00", True), ("23:59", True), ("00:00", True), ("06:59", True), ("07:00", False)):
            self.assertEqual(sp(q(every, "21:00", "07:00"), self.at(1, clock)), want, clock)
        fri = q([4], "22:00", "08:00")
        self.assertEqual([sp(fri, self.at(d, c)) for d, c in ((4, "07:00"), (4, "22:00"), (5, "07:59"), (5, "08:00"), (5, "22:30"))], [False, True, True, False, False])
        self.assertTrue(sp(q([6], "22:00", "06:00"), self.at(0, "05:00")))                 # Sunday night reaches into Monday
        self.assertEqual([sp(q([2], "00:00", "00:00"), self.at(d, "12:00")) for d in (1, 2, 3)], [False, True, False])
        self.assertEqual([sp(q([1], "12:00", "14:00"), self.at(1, c)) for c in ("11:59", "12:00", "14:00")], [False, True, False])
        self.assertFalse(sp(q(every, "00:00", "23:59", False), self.at(1, "12:00")) or sp(q(every, "x", "07:00")) or sp({}) or sp(None))

    def test_text(self):
        c = kz.speech.compose
        self.assertEqual(c("", "arrived", "Enyaq"), "Enyaq ist eingetroffen")
        self.assertEqual(c("", "gone", "Huber", "Müllabfuhr"), "Müllabfuhr: Huber war da")
        self.assertNotIn("RI", c("", "here", "RI-123 AB", "Besuch", ["ri123ab"]))
        self.assertEqual(c("en|a/b {name}", "arrived", "x"), "en a b x")
        self.assertLessEqual(len(c("y" * 900, "arrived")), 200)
        a = kz.speech.differ("Hallo", None)
        b = kz.speech.differ("Hallo", a)
        self.assertEqual((a, b, kz.speech.differ("Hallo", b)), ("Hallo.", "Hallo!", "Hallo."))

    def test_send(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from urllib.parse import unquote
        got = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                got.append((unquote(self.path), self.headers.get("Authorization")))
                code = 401 if "Gesperrt" in unquote(self.path) else 404 if "Fehlt" in self.path else 200
                b = b'<LL control="x" value="1" Code="200"/>'
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        s = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        ms = kz.speech.miniserver({"Miniserver": {"1": {"Ipaddress": "127.0.0.1", "Port": str(s.server_port), "Admin": "a%40b", "Pass": "p"}}}, "1")
        kz.speech.send(ms, "TTS Büro", "Müll ist da.")
        self.assertEqual(got[0], ("/dev/sps/io/TTS Büro/Müll ist da.", "Basic YUBiOnA="))
        self.assertRaises(kz.speech.Denied, kz.speech.send, ms, "Gesperrt", "x")
        with self.assertRaisesRegex(kz.speech.SpeechError, "kennt den Texteingang"):
            kz.speech.send(ms, "Fehlt", "x")
        self.assertRaises(kz.speech.SpeechError, kz.speech.miniserver, {}, "1")

    def test_events(self):
        """only chosen messages, only outside of the quiet time, skipped vehicles stay silent"""
        t = {"enabled": True, "zones": [{"id": 1, "name": "Büro", "input": "TTS"}], "events": [{"event": "arrived", "zones": [1, 9]}, {"event": "left", "zones": []}], "skip": [2], "quiet": {"enabled": False, "times": []}}
        P = Pictures()
        P.setUp()
        self.addCleanup(P.doCleanups)
        cars = CARS[:1] + [dict(CARS[0], id=2, name="Combo", plate="RI456CD")]
        d, c = P.service(tts=t, vehicles=cars)
        d.journal(c, cars[0], "arrived", {}); d.journal(c, cars[0], "left", {}); d.journal(c, cars[1], "arrived", {})
        self.assertEqual([x[1:] for x in list(d.speak_q.queue)], [("arrived", "Enyaq ist eingetroffen")])
        for tts in (dict(t, quiet={"enabled": True, "times": [{"days": list(range(7)), "from": "00:00", "to": "00:00"}]}), dict(t, enabled=False), {}):
            d, c = P.service(tts=tts, vehicles=cars)
            d.journal(c, cars[0], "arrived", {})
            self.assertTrue(d.speak_q.empty())


class FakeLens:
    """sharpest at `best`; the autofocus lands at `auto` (None: not supported)"""
    def __init__(self, at, best, auto, tells=True):
        self.at, self.best, self.auto, self.tells, self.moves = at, best, auto, tells, []

    def value(self): return max(1.0, 40 - 2 * abs(self.at - self.best))
    def position(self): return self.at if self.tells else None

    def autofocus(self):
        if self.auto is None:
            raise kz.focus.FocusError("kennt den Befehl nicht")
        self.at = self.auto

    def go(self, n):
        self.at = n
        self.moves.append(n)


class Focus(unittest.TestCase):
    def go(self, lens, stop=lambda: False):
        return kz.focus.run({}, lens.value, stop, lambda s: None, lens)

    def test_run(self):
        a = FakeLens(30, 47, 47)                                   # the autofocus does it
        self.assertEqual((self.go(a)["better"], a.at, a.moves), (True, 47, []))
        for auto in (None, 5):                                     # no autofocus, or it lands at the wrong place: search by hand
            for best in (47, 13) if auto is None else (47,):
                b = FakeLens(30, best, auto)
                r = self.go(b)
                self.assertTrue(r["better"])
                self.assertLessEqual(abs(b.at - best), 3)
                self.assertLessEqual(len(b.moves), kz.focus.STEPS_MAX + 1)
        c = FakeLens(47, 47, 5)                                    # already sharp: everything as before
        self.assertEqual((self.go(c)["better"], c.at), (False, 47))
        d = FakeLens(30, 47, 5)                                    # a car comes: back to the best place at once
        self.go(d, lambda: True)
        self.assertEqual(d.at, 30)
        e = FakeLens(30, 47, 47, tells=False)
        self.assertEqual((self.go(e)["better"], e.moves), (True, []))
        with self.assertRaises(kz.focus.FocusError):
            self.go(FakeLens(30, 47, None, tells=False))
        with self.assertRaises(kz.focus.FocusError):
            kz.focus.run({}, lambda: None, ctl=c)

    def serve(self):
        import base64, threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        log = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                user = base64.b64decode((self.headers.get("Authorization") or "Basic ").split(" ")[1]).decode()
                code, b = 200, 'cmd="x";\r\nresponse="200";'
                if user != "steuern:pw":
                    code, b = 401, ""
                elif "getptzstate" in self.path:
                    b = 'cmd="getptzstate";\r\nzoom="20";\r\nfocus="47";\r\nresponse="200";'
                elif "falsch" in self.path:
                    b = 'cmd="x";\r\nresponse="217";'
                log.append((code, self.path))
                self.send_response(code)
                if code == 401:
                    self.send_header("WWW-Authenticate", 'Basic realm="x"')
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b.encode())
        s = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        return "http://127.0.0.1:%d/snap.cgi?chn=11" % s.server_port, log

    def test_instar(self):
        url, log = self.serve()
        cam = {"id": "e", "url": url, "user": "bild", "password": "geheim"}
        with self.assertRaises(kz.focus.Refused) as e:
            kz.focus.control(cam).test()
        self.assertNotIn("geheim", str(e.exception))
        cam["focus"] = {"user": "steuern", "password": "pw"}
        c = kz.focus.control(cam)
        self.assertIsInstance(c, kz.focus.Instar)
        self.assertIn("47 %", c.test())
        c.autofocus(); c.go(50)
        self.assertEqual([p for k, p in log if k == 200][-2:], ["/param.cgi?cmd=ptzctrl&act=autofocus", "/param.cgi?cmd=gotorelposition&focus=50"])
        with self.assertRaises(kz.focus.FocusError):
            c.cmd("cmd=falsch")
        n = len(log)
        for bad in ("http://203.0.113.9/af", "http://u:p@127.0.0.1/af", "file:///etc/passwd", ""):      # the login goes to the camera only
            with self.assertRaises(kz.focus.FocusError):
                kz.focus.control(dict(cam, focus=dict(cam["focus"], how="url", url=bad))).autofocus()
        self.assertEqual(len(log), n)
        d, _c = self.daemon()                                      # the own access also counts for the alarms
        d.worker = d.mqtt = None
        d.cfg["cameras"][0].update(onvif=True, user="bild", password="geheim", focus={"user": "steuern", "password": "pw"})
        from unittest import mock
        with mock.patch.object(kz.onvif.Listener, "start"):
            d.listen()
            first = d.onvif["e"]
            d.listen()
        self.assertEqual((first.key[1:], d.onvif["e"] is first), (("steuern", "pw"), True))
        self.assertEqual(kz.focus.way({"url": "rtsp://192.0.2.1:554/stream1"}), "onvif")

    def daemon(self, **f):
        d = kz.Daemon()
        d.cams = {"e": kz.Camera("e")}
        d.cfg = dict(d.cfg, enabled=True, cameras=[{"id": "e", "name": "E", "url": "http://192.0.2.1/x", "focus": dict({"watch": True}, **f)}])
        d.cfg["consent"] = dict(d.cfg["consent"], ask=False)
        d.sharp, d.save_sharp = {}, lambda: None
        return d, d.cams["e"]

    def jobs(self, d):
        out = []
        while not d.jobs.empty():
            out.append(d.jobs.get()[1])
        return out

    def test_tune(self):
        """picture settings: a proposal, nothing stays changed without consent, everything can be undone"""
        class Cam:
            def __init__(self, best_ir=50):
                self.v, self.best, self.broken, self.dark = {"wdr": 0, "ir": 100, "iso": 16}, best_ir, False, True
            def night(self): return self.dark
            def read(self): return dict(self.v)
            def write(self, values):
                if self.broken:
                    raise kz.focus.FocusError("Kamera antwortet nicht")
                self.v.update(values)
        T, cam, old = kz.tune, Cam(), {"wdr": 0, "ir": 100, "iso": 16}
        score = lambda: round(1 - abs(cam.v["ir"] - cam.best) / 100.0, 3)  # noqa: E731
        r = T.run(cam, old, score, sleep=lambda s: None)
        self.assertEqual((r["found"], r["before"], r["after"], cam.v), ({"ir": 50}, .5, 1.0, old))
        with self.assertRaises(T.Stopped):
            T.run(cam, old, score, lambda: cam.v["ir"] < 100, lambda s: None)
        self.assertEqual(cam.v, old)
        self.assertEqual((T.steps("wdr", 1), T.steps("ir", 12), T.steps("iso", 3), T.steps("iso", 2)), ([0], [], [2], []))
        if os.path.exists(kz.TUNE_FILE):
            os.remove(kz.TUNE_FILE)
        d, c = self.daemon()
        real, settle = T.Camera, T.SETTLE_S
        T.Camera, T.SETTLE_S = lambda _cam: cam, 0
        self.addCleanup(setattr, T, "Camera", real); self.addCleanup(setattr, T, "SETTLE_S", settle)
        sleep = T.run.__defaults__
        T.run.__defaults__ = (sleep[0], lambda s: None, sleep[2])
        self.addCleanup(setattr, T.run, "__defaults__", sleep)
        d.worker.call = lambda req, timeout, on_frame=None: {"ok": True, "scores": {"1": score()}}
        d.do_tune("e", "Kameratest")
        self.assertIn("geparkt", c.tune["text"])
        c.presence[1] = {"present": 1, "pos": [.5, .2], "width": .04}
        d.do_tune("e", "Kameratest")
        n = lambda: c.tune["night"]  # noqa: E731
        self.assertEqual((c.tune["ok"], n()["found"], n().get("applied"), c.tune["testing"], cam.v), (True, {"ir": 50}, None, False, old))
        d.do_tune("e", "Kamerawerte")
        d.do_tune("e", "Kamerawerte")                                      # twice: the first values are the old ones
        self.assertEqual((cam.v, n()["applied"], n()["old"]), ({"wdr": 0, "ir": 50, "iso": 16}, True, {"ir": 100}))
        d.do_tune("e", "Kameratest")
        self.assertFalse(c.tune["ok"])
        d.do_tune("e", "Kamerawerte zurück")
        self.assertEqual((cam.v, n().get("applied"), n().get("found")), (old, None, None))
        # the camera is lost in the middle of the test: remembered and repeated until it works
        def lost(req, timeout, on_frame=None):
            cam.broken = cam.v["ir"] < 100
            return {"ok": True, "scores": {"1": score()}}
        d.worker.call = lost
        d.do_tune("e", "Kameratest")
        self.assertTrue(c.tune["testing"] and not c.tune["ok"] and cam.v != old)
        cam.broken, c.tune, d.tune_ts = False, {}, 0                         # as after a restart
        self.jobs(d)
        d.tune_check()
        self.assertEqual(self.jobs(d), ["Kameratest zurück"])
        self.assertFalse(d.trigger("e", "ONVIF (Bewegung)"))                # not while it is being changed
        d.do_tune("e", "Kameratest zurück")
        self.assertEqual((cam.v, c.tune["testing"]), (old, False))
        self.assertTrue(d.trigger("e", "ONVIF (Bewegung)"))
        self.jobs(d)
        d.cfg["cameras"][0]["focus"]["auto"] = True
        d.on_turned(c)                                                      # it was the test, not the camera
        self.assertEqual(self.jobs(d), [])

    def test_weather(self):
        """fog: an error instead of a wrong departure"""
        if os.path.exists(kz.CLEAR_FILE):
            os.remove(kz.CLEAR_FILE)
        d, c = self.daemon()
        d.clear = {}
        said = []
        self.addCleanup(setattr, kz, "notify", kz.notify)
        kz.notify = said.append
        d.cfg["notify"].update(enabled=True, camera=True)
        cam, two = d.cfg["cameras"][0], [{"id": 1}, {"id": 2}]
        go = lambda value, exp, known, read=False, gate=False: d.bad_weather(c, cam, {"clear": [value, "d2"]}, exp, known, read, gate)  # noqa: E731
        for _ in range(6):
            self.assertFalse(go(40, two[:1], {1: 0}, True))
        for light, bad in (("d4", True), ("n2", False)):                    # brighter by the fog; nothing known about the night
            self.assertEqual(d.bad_weather(c, cam, {"clear": [10, light]}, two[:1], {}, False, False), bad)
            c.hazy = c.hazy_ts = 0
        self.assertFalse(go(39, two[:1], {}))                               # clear view: the car has left
        self.assertTrue(go(10, two[:1], {}))
        self.assertEqual((c.weather, said), (0, []))
        self.assertTrue(go(10, two[:1], {}))
        self.assertTrue(c.weather and "Schlechtwetter" in said[0])
        self.assertTrue(go(10, two[:1], {}))
        self.assertEqual((len(said), len(c.recheck) <= 4), (1, True))
        with self.assertRaises(kz.focus.FocusError):
            c.presence[1] = {"present": 1, "pos": [.5, .2]}
            self.addCleanup(setattr, kz.tune, "mode", kz.tune.mode)
            kz.tune.mode = lambda n, t: "day"
            d.tune_test(c, cam, type("C", (), {"night": lambda s: False})())
        self.assertFalse(go(12, two[:1], {1: 0}, True))                     # a plate can be read: no error
        self.assertEqual((c.weather, c.hazy), (0, 0))
        self.assertTrue(go(40, two, {}))                                    # snow: both at once
        self.assertTrue(go(40, two, {}))
        self.assertTrue(c.weather)
        self.assertFalse(go(40, two, {}, gate=True))
        c.hazy_ts = time.time() - kz.GONE_S - 1                             # that long: they have really left
        self.assertFalse(go(40, two, {}))
        self.assertFalse(go(40, two, {}))
        self.assertEqual(c.weather, 0)

    def test_tune_day(self):
        """one set of values for daylight and floodlight: only what is good in both"""
        T = kz.tune
        self.assertEqual([T.mode(False, t) for t in (1798455600, 1798485600, 1782043200)], ["day", "light", "day"])   # 28 Dec 12:00, 20:20, 21 June 14:00
        with self.assertRaises(kz.focus.FocusError):
            T.mode(False, 1798471200)                                       # 28 Dec 16:20
        self.assertEqual(T.mode(True, 1798471200), "dark")
        self.assertEqual(len(T.grid({"dwdr": 1, "diso": 8})), 8)
        self.assertEqual(T.grid({"diso": 2}), [{"diso": 2}, {"diso": 3}])

        class Cam:
            v = {"wdr": 0, "ir": 40, "iso": 6, "dwdr": 1, "diso": 8}
            def night(self): return False
            def read(self): return dict(self.v)
            def write(self, values): self.v.update(values)
        cam, start = Cam(), dict(Cam.v)
        cam.v = dict(start)
        now = ["light"]
        likes = {"light": lambda v: .9 if v["dwdr"] == 0 and v["diso"] == 12 else .8 if v["dwdr"] == 0 and v["diso"] == 6 else .5, "day": lambda v: .6 if v["diso"] == 12 else .95}
        if os.path.exists(kz.TUNE_FILE):
            os.remove(kz.TUNE_FILE)
        kz.write_json(kz.TUNE_FILE, {"e": {"old": {"iso": 8}, "found": {"iso": 6}, "rows": [], "applied": True}})      # from 0.9.11
        d, c = self.daemon()
        for o, k, v in ((T, "Camera", lambda _c: cam), (T, "SETTLE_S", 0), (T, "mode", lambda n, t: now[0]), (kz, "TUNE_WAIT_S", 0)):
            self.addCleanup(setattr, o, k, getattr(o, k)); setattr(o, k, v)
        d.worker.call = lambda req, timeout, on_frame=None: {"ok": True, "scores": {"1": likes[now[0]](cam.v)}}
        c.presence[1] = {"present": 1, "pos": [.5, .2], "width": .04}
        d.do_tune("e", "Kameratest")
        self.assertEqual((c.tune["ok"], c.tune["day"]["found"], cam.v), (True, {"dwdr": 0, "diso": 12}, start))
        self.assertEqual((c.tune["night"]["applied"], c.tune["night"]["old"]), (True, {"iso": 8}))
        now[0] = "day"
        d.do_tune("e", "Kameratest")
        self.assertEqual((sorted(c.tune["day"]["modes"]), c.tune["day"]["found"]), (["day", "light"], {"dwdr": 0, "diso": 6}))
        d.do_tune("e", "Kamerawerte Tag")
        self.assertEqual((cam.v, c.tune["day"]["old"]), (dict(start, dwdr=0, diso=6), {"dwdr": 1, "diso": 8}))
        d.do_tune("e", "Kameratest")                                        # once more although applied: the applied values come back
        self.assertEqual((c.tune["ok"], cam.v["diso"], c.tune["day"]["first"]), (True, 6, {"dwdr": 1, "diso": 8}))
        d.do_tune("e", "Kamerawerte Tag zurück")
        self.assertEqual((cam.v, c.tune["day"].get("applied")), (start, None))
        d.do_tune("e", "Kamerawerte zurück")
        self.assertEqual(cam.v["iso"], 8)
        now[0] = "light"                                                    # the button of another light
        d.do_tune("e", "Kameratest day")
        self.assertEqual((c.tune["ok"], c.tune["testing"]), (False, False))
        self.assertIn("Tageslicht", c.tune["text"])
        d.do_tune("e", "Kameratest dark")
        self.assertIn("Scheinwerfer am Haus aus", c.tune["text"])
        d.do_tune("e", "Kameratest light")
        self.assertEqual((c.tune["ok"], "„Scheinwerfer“ fertig" in c.tune["text"]), (True, True))
        d.worker.call = lambda req, timeout, on_frame=None: {"ok": True, "scores": {"1": .05}}
        d.do_tune("e", "Kameratest light")
        self.assertEqual((c.tune["ok"], c.tune["testing"], "Schlechtwetter" in c.tune["text"]), (False, False, True))
        now[0] = "day"
        n = [0]                                                             # a cloud, or the floodlight goes out
        def drift(req, timeout, on_frame=None):
            n[0] += 1
            return {"ok": True, "scores": {"1": .9 if n[0] < 5 else .3}}
        d.worker.call = drift
        d.do_tune("e", "Kameratest")
        self.assertEqual((c.tune["ok"], c.tune["testing"], cam.v["diso"]), (False, False, 8))
        cam.night = lambda: n[0] > 14
        d.do_tune("e", "Kameratest")
        self.assertIn("Licht geändert", c.tune["text"])
        self.assertEqual((cam.v["diso"], cam.v["dwdr"]), (8, 1))

    def test_tune_own(self):
        """values of the user for each light; the set for the colour picture is exchanged with the sun"""
        import re
        T = kz.tune
        self.assertEqual(T.own_values("dark", "ir=300,dwdr=1,iso=0,x=1"), {"ir": 100, "iso": 1})
        self.assertEqual([T.colour(t) for t in (1798455600, 1798485600)], ["day", "light"])
        self.assertTrue(re.match(kz.OWN_RE, "light dwdr=0,diso=12") and re.match(kz.OWN_RE, "dark "))
        self.assertFalse(re.match(kz.OWN_RE, "light diso=1;x") or re.match(kz.OWN_RE, "zurück "))

        class Cam:
            v, broken = {"wdr": 0, "ir": 40, "iso": 6, "dwdr": 1, "diso": 8}, False
            def read(self): return dict(self.v)
            def write(self, values):
                if self.broken:
                    raise kz.focus.FocusError("Kamera antwortet nicht")
                self.v.update(values)
        cam, start, due = Cam(), dict(Cam.v), ["light"]
        cam.v = dict(start)
        if os.path.exists(kz.TUNE_FILE):
            os.remove(kz.TUNE_FILE)
        d, c = self.daemon()
        for o, k, v in ((T, "Camera", lambda _c: cam), (T, "colour", lambda ts: due[0]), (kz.focus, "way", lambda _c: "instar")):
            self.addCleanup(setattr, o, k, getattr(o, k)); setattr(o, k, v)

        def check():
            d.tune_ts = c.tune_next = 0
            d.tune_check()
            jobs = self.jobs(d)
            for j in jobs:
                d.do_tune("e", j)
            return jobs
        self.jobs(d)
        self.assertEqual((check(), c.tune["now"], check()), (["Kamerawerte lesen"], start, []))
        d.do_tune("e", "Kamerawerte eigene day dwdr=0,diso=4")               # it is dark: kept, not written yet
        self.assertEqual((c.tune["ok"], c.tune["own"], cam.v), (True, {"day": {"dwdr": 0, "diso": 4}}, start))
        d.do_tune("e", "Kamerawerte eigene light dwdr=1,diso=20")
        d.do_tune("e", "Kamerawerte eigene dark ir=30")
        self.assertEqual(cam.v, dict(start, diso=20, ir=30))
        self.assertEqual(check(), [])
        due[0], cam.broken = "day", True
        self.assertEqual((check(), c.tune["ok"]), (["Kamerawerte Licht"], False))
        cam.broken = False
        self.assertEqual((check(), cam.v["dwdr"], cam.v["diso"], check()), (["Kamerawerte Licht"], 0, 4, []))
        d.do_tune("e", "Kamerawerte eigene day ")                            # back, the others stay
        self.assertEqual((cam.v, sorted(c.tune["own"])), (dict(start, ir=30), ["dark", "light"]))
        d.do_tune("e", "Kamerawerte eigene light ")
        d.do_tune("e", "Kamerawerte eigene dark ")
        self.assertEqual((cam.v, c.tune["own"], c.tune["base"]), (start, {}, {}))
        # a proposal replaces the own values, going back brings the ones of before
        rows = lambda *s: [{"values": {"diso": 8 + i}, "score": x} for i, x in enumerate(s)]  # noqa: E731
        self.assertEqual(T.recommended({"night": {"rows": [1], "old": {"ir": 100, "iso": 8}, "found": {"iso": 6}}, "day": {"modes": {"light": {"rows": rows(.5, .9, .9)}, "day": {"rows": rows(.9, .91)}}}}),
                         {"dark": {"ir": 100, "iso": 6}, "light": {"diso": 9}, "day": {"diso": 8}})
        self.assertEqual(T.recommended({}), {})
        kz.write_json(kz.TUNE_FILE, {"e": {"day": {"first": {"dwdr": 1, "diso": 8}, "modes": {"day": {"rows": [{"values": {"dwdr": 1, "diso": 8}, "score": .5, "text": ""}, {"values": {"dwdr": 1, "diso": 12}, "score": .9, "text": ""}]}}}}})
        d.do_tune("e", "Kamerawerte eigene day dwdr=0,diso=4")
        d.do_tune("e", "Kamerawerte Tag")
        self.assertEqual((cam.v, c.tune["own"], c.tune["day"]["old"]), (dict(start, diso=12), {}, {"dwdr": 0, "diso": 4}))
        d.do_tune("e", "Kamerawerte Tag zurück")
        self.assertEqual((cam.v["dwdr"], cam.v["diso"]), (0, 4))
        os.makedirs(kz.QUEUE_DIR, exist_ok=True)
        with open(os.path.join(kz.QUEUE_DIR, "tuneown.e"), "w") as f:
            f.write("light diso=9")
        d.read_queue()
        self.assertEqual(self.jobs(d), ["Kamerawerte eigene light diso=9"])

    def test_tune_instar(self):
        url, log = self.serve()
        cam = {"id": "e", "url": url, "focus": {"user": "steuern", "password": "pw"}}
        c = kz.tune.Camera(cam)
        with self.assertRaises(kz.focus.FocusError):
            c.read()                                                       # answers, but knows none of the values
        c.cmd("setlightstrength&ir=50")
        self.assertEqual(log[-1][1], "/param.cgi?cmd=setlightstrength&ir=50")
        with self.assertRaises(kz.focus.Refused) as e:
            kz.tune.Camera(dict(cam, focus={})).read()
        self.assertIn("Bildeinstellungen", str(e.exception))
        with self.assertRaises(kz.focus.FocusError):
            kz.tune.Camera({"id": "e", "url": "http://192.0.2.1/other.jpg"})

    def test_watching(self):
        from unittest import mock
        view = [i % 50 for i in range(576)]
        sharp = lambda v, night=False: {"type": "sharp", "id": "e", "value": v, "night": night, "view": view}  # noqa: E731
        for auto in (False, True):
            with mock.patch.object(kz, "notify") as say:
                d, c = self.daemon(auto=auto)
                for _ in range(8):
                    d.on_look(None, sharp(40))
                d.on_look(None, sharp(10, True))                   # at night other values are usual
                self.assertEqual((c.focus["bad"], c.blur), (False, 0))
                for _ in range(5):
                    d.on_look(None, sharp(12))
                self.assertTrue(c.focus["bad"])
                self.assertEqual((self.jobs(d), say.call_count), (["Scharfstellen"], 0) if auto else ([], 1))
                c.focus["busy"] = False
                d.on_look(None, sharp(12))
                self.assertEqual(self.jobs(d), [])                 # not again and again
                d.on_look(None, sharp(39))
                self.assertFalse(c.focus["bad"])

    def test_turned(self):
        d, c = self.daemon(auto=True)
        d.on_look(None, {"type": "turned", "id": "e"})
        self.assertEqual(self.jobs(d), ["Scharfstellen"])
        c.focus["busy"] = False
        d.on_look(None, {"type": "turned", "id": "e"})
        self.assertEqual(self.jobs(d), [])                         # a tour of the camera must not wear out the motor
        d.sharp["e"]["turned"] = [time.time() - 200]
        c.focus["refused"] = True
        d.on_look(None, {"type": "turned", "id": "e"})
        self.assertEqual(self.jobs(d), [])
        d, c = self.daemon()
        d.on_look(None, {"type": "turned", "id": "e"})
        self.assertEqual(self.jobs(d), [])
        t, a, b = kz_watch.Turned(), [i % 32 for i in range(576)], [i // 32 for i in range(576)]
        self.assertEqual([t.step(v, n) for n, v in ((0, a), (2, a), (4, b), (6, a), (8, b), (12, b), (19, b), (21, b), (40, b))], [False] * 6 + [True] + [False] * 2)

    def test_do_focus(self):
        from unittest import mock
        d, c = self.daemon(auto=True)
        d.worker = mock.Mock()
        d.worker.call.return_value = {"ok": True, "value": 20.0, "night": False, "view": None}
        with mock.patch.object(kz.focus, "run", side_effect=lambda cam, measure, stop: {"before": measure(), "after": 40.0, "better": True}):
            d.do_focus("e")
        self.assertEqual((c.focus["ok"], c.focus["busy"], c.focus["value"]), (True, False, 40.0))
        with mock.patch.object(kz.focus, "run", side_effect=kz.focus.Refused("kein Recht")):
            d.do_focus("e")
        self.assertEqual((c.focus["ok"], c.focus["busy"], c.focus["refused"]), (False, False, True))


class Movement(unittest.TestCase):
    """needs the picture library, so it runs only where the recognition is installed"""
    def setUp(self):
        try:
            import cv2, numpy  # noqa: F401
        except ImportError:
            self.skipTest("ohne Bildbibliothek")

    def scene(self, seed=1):
        import cv2, numpy as np
        r = np.random.RandomState(seed)
        g = cv2.resize(r.randint(40, 200, (18, 32), np.uint8), (640, 360), interpolation=cv2.INTER_CUBIC)
        return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR), r

    def test_place(self):
        import numpy as np
        base, r = self.scene()
        noisy = lambda f, k=1.0: np.clip(f.astype(int) * k + r.randint(-6, 7, f.shape), 0, 255).astype(np.uint8)  # noqa: E731
        car = base.copy()
        car[150:210, 270:370] = 60
        car[175:185, 300:340] = 250
        pos, width = (320 / 640.0, 180 / 360.0), 40 / 640.0
        ref = worker.place(noisy(car), pos, width)
        self.assertEqual(len(ref), 24 * 14)
        self.assertTrue(presence.same_place(ref, worker.place(noisy(car, .7), pos, width)))
        self.assertFalse(presence.same_place(ref, worker.place(noisy(base), pos, width)))
        self.assertFalse(presence.same_place(ref, worker.place(np.zeros_like(car), pos, width)))
        self.assertEqual(worker.place(car, (2, 2), width), [])

    def test_kept_picture(self):
        """a car that drives without a readable plate leaves a picture for an entry that is made later; a lamp does not"""
        import cv2, numpy as np
        import queue
        import tempfile
        base = np.random.RandomState(1).randint(60, 120, (9, 16, 3), np.uint8).repeat(80, 0).repeat(80, 1)

        def at(x, shade=20):
            i = base.copy()
            i[250:550, x:x + 400] = shade
            return i
        way = [base, base, at(100), at(250), at(400), at(550), base, base]

        class Src:
            view = None
            def __init__(self): self.n = 0
            def grab(self): time.sleep(.05); self.n += 1; return way[min(self.n // 3, len(way) - 1)].copy()
            def close(self): pass
        fake = mock.Mock()
        fake.analyze = lambda *a, **k: []
        fake.alpr.detector.predict = lambda i: []
        cam, out = {"id": "e", "url": "x"}, os.path.join(tempfile.mkdtemp(), "a.jpg")
        worker.ENDS.clear()
        worker.RECENT.clear()
        t = time.time()
        with mock.patch.object(worker, "analyzer", lambda *a: fake), mock.patch.object(worker, "answer", lambda **k: None), mock.patch.object(worker, "open_camera", lambda c: Src()):
            worker.scan({"camera": cam, "vehicles": [], "seconds": 3, "wait": 3, "expect": []}, queue.Queue())
            self.assertEqual(len(worker.RECENT), 1)
            ask = {"near": [t - 5, t + 60], "camera": cam, "out": out}
            worker.shot(ask, None)
            self.assertLess(cv2.imread(out)[300:380, 300:600].min(), 45)                     # the car is on it
            for other in (dict(ask, near=[t - 90, t - 60]), dict(ask, camera=dict(cam, id="x")), dict(ask, camera=dict(cam, hide=[[[0, 0], [1, 0], [1, 1]]]))):
                self.assertRaises(worker.CameraError, worker.shot, other, None)
        worker.remember(cam, t + worker.RECENT_S + 60, .2, base)
        self.assertEqual(len(worker.RECENT), 1)                                              # the old one is gone

    def test_film(self):
        """pictures of a drive: only while something big moves, few, read with the best place first, deleted after reading"""
        import film, numpy as np, queue, tempfile
        base = np.random.RandomState(1).randint(60, 120, (9, 16, 3), np.uint8).repeat(80, 0).repeat(80, 1)
        folder, at = tempfile.mkdtemp(), lambda x, w=400: np.concatenate([base[:, :x], np.full((720, w, 3), 20, np.uint8), base[:, x + w:]], 1)
        car = lambda i: np.where((np.arange(720) >= 250)[:, None, None] & (np.arange(720) < 550)[:, None, None], i, base)  # noqa: E731
        c, t0 = film.Collector(folder, "e"), time.time() - 20
        for i in range(60):                                                                 # 4 s of nothing at 15 pictures a second
            self.assertEqual(c.feed(t0 + i / 15.0, base), 0)
        for i in range(60):                                                                 # 4 s of driving to the right
            c.feed(t0 + 4 + i / 15.0, car(at(60 + 12 * i)))
        for i in range(60):
            c.feed(t0 + 8 + i / 15.0, car(at(768)))
        got = film.waiting(folder, "e")
        self.assertTrue(12 <= len(got) <= 24, len(got))
        self.assertGreater(got[-1][0], t0 + 8.4)                                            # and when it stands still
        self.assertEqual(film.waiting(folder, "x"), [])
        z = {"kind": "garage", "name": "Garage", "x": .8, "y": .4, "w": .2, "h": .4}
        self.assertEqual(film.direction([g[:2] for g in got], [z])[0], "near")
        self.assertEqual(film.direction([g[:2] for g in got], [dict(z, x=0)])[0], "away")
        fake, said = mock.Mock(), []
        fake.analyze = lambda img, roi, parts=None, tile=840: [{"text": "AB123CD", "conf": .95, "weakest": .9, "box": [600, 500, 700, 530], "region": ""}]
        car1 = {"id": 1, "name": "A", "plate": "AB-123CD", "enabled": True}
        req = {"cmd": "film", "camera": {"id": "e"}, "film": folder, "vehicles": [car1], "seconds": 20, "expect": []}
        worker.FILM.clear()
        with mock.patch.object(worker, "analyzer", lambda *a: fake), mock.patch.object(worker, "answer", lambda **k: said.append(k)):
            q = queue.Queue()
            q.put({"cmd": "stop"})
            self.assertEqual(worker.read_films(req, q), {"read": 1})                       # somebody else is waiting
            self.assertEqual(worker.read_films(req, q), {"read": len(got) - 1})
        self.assertEqual((film.waiting(folder), len(said), said[0]["film"]), ([], len(got), True))
        self.assertLess(abs(said[1]["ts"] - said[0]["ts"]), 1.6)                            # next to the hit
        with open(os.path.join(folder, film.name("e", 1000, (0, 0, .5, .5))), "wb"):
            pass
        film.tidy(folder, time.time() - 5)
        self.assertEqual(os.listdir(folder), [])

    def test_new_car(self):
        """a car that already stands there in the first picture: looked for at once where the picture has changed since the last scan"""
        import numpy as np
        import queue
        from unittest import mock
        img = np.random.RandomState(1).randint(60, 120, (9, 16, 3), np.uint8).repeat(160, 0).repeat(160, 1)
        car, asked = img.copy(), []
        car[250:550, 1800:2300] = 20

        class Src:
            view = None

            def __init__(self, i): self.i = i
            def grab(self): time.sleep(0.05); return self.i.copy()
            def close(self): pass
        fake = mock.Mock()
        fake.analyze = lambda i, roi, parts=None, tile=840: asked.append(parts) or ([{"text": "W12345X", "conf": .99, "weakest": .9, "box": [2000, 390, 2100, 410], "region": ""}] if i[400, 2050, 0] == 20 else [])
        req = {"camera": {"id": "neu", "url": "x"}, "vehicles": [{"id": 1, "name": "x", "plate": "W-12345X", "enabled": True}], "seconds": 2, "wait": 0, "expect": []}
        worker.ENDS.clear()
        with mock.patch.object(worker, "analyzer", lambda *a: fake), mock.patch.object(worker, "answer", lambda **k: None), mock.patch.object(worker, "open_camera", side_effect=[Src(img), Src(car)]):
            worker.scan(req, queue.Queue())
            self.assertFalse(asked[0])                                      # nothing to compare with: the whole picture
            asked.clear()
            worker.scan(req, queue.Queue())
        self.assertTrue(asked[0] and len(asked[0]) <= 3)
        self.assertEqual((len(asked[1]), asked[1][0][2]), (1, 560))         # the second reading around the plate

    def test_edge(self):
        """a parked car whose plate is only found when looked for at its place; and the own car that drives is no foreign vehicle"""
        import numpy as np
        import queue
        from unittest import mock
        img = np.random.RandomState(1).randint(60, 120, (9, 16, 3), np.uint8).repeat(160, 0).repeat(160, 1)
        plate = {"text": "W12345X", "conf": .99, "weakest": .9, "box": [2450, 430, 2550, 500], "region": ""}

        class Src:
            view = None

            def __init__(self, drive): self.n, self.drive = 0, drive

            def grab(self):
                time.sleep(0.05)
                self.n += 1
                i = img.copy()
                if self.drive:
                    x = 200 * min(self.n, 8)
                    i[400:900, x:x + 700] = 20
                return i

            def close(self): pass

        def run(drive, expect, find):
            frames, fake = [], mock.Mock()
            fake.analyze = find
            req = {"camera": {"id": "rand", "url": "x"}, "vehicles": [{"id": 1, "name": "x", "plate": "W-12345X", "enabled": True}], "seconds": 5, "wait": 0, "expect": expect}
            worker.ENDS.clear()
            with mock.patch.object(worker, "analyzer", lambda *a: fake), mock.patch.object(worker, "answer", lambda **k: frames.append(k)), mock.patch.object(worker, "open_camera", lambda c: Src(drive)), mock.patch.object(worker, "QUIET_S", 0.5):
                res = worker.scan(req, queue.Queue())
            own.append(res["own"])
            return [f for f in frames if f["plates"]], res["foreign"]
        own = []
        near = lambda i, roi, parts=None, tile=840: [dict(plate)] if parts and any(p[2] <= 560 and p[0] > 1900 for p in parts) else []  # noqa: E731
        home = [{"id": 1, "pos": [.977, .323], "width": .04}]
        self.assertGreaterEqual(len(run(False, home, near)[0]), 2)
        self.assertEqual(len(run(False, [], near)[0]), 0)
        seen = [0]

        def late(i, roi, parts=None, tile=840):                              # the plate comes into view only after a while
            seen[0] += 1
            return [dict(plate)] if seen[0] > 3 else []
        self.assertEqual(run(True, [], late)[1], 0)
        self.assertGreater(run(True, [], lambda *a, **k: [])[1], 0)              # really a foreign one
        self.assertEqual(own[-2:], [1, 0])                                        # the lettering of the first one belongs to the own car
        self.assertGreater(run(True, home, near)[1], 0)                           # passes while the own car stands still

    def test_closer(self):
        """a plate that touches the edge of the picture is read with a margin around it; the misread one there does not count"""
        import queue
        import numpy as np
        img, seen = np.full((1440, 2560, 3), 90, np.uint8), []

        def read(i, roi, parts=None, tile=840):
            seen.append(i.shape)
            if i.shape[:2] != (360, 360):
                return [{"text": "W99999Z", "conf": .99, "weakest": .9, "box": [2460, 450, 2556, 490], "region": ""}]
            self.assertEqual((int(i[180, 10, 0]), int(i[180, 350, 0])), (90, 114))
            return [{"text": "W12345X", "conf": .95, "weakest": .9, "box": [140, 160, 241, 200], "region": ""}]
        fake = mock.Mock()
        fake.analyze = read
        car = {"id": 1, "name": "x", "plate": "W-12345X", "enabled": True}
        x, y = int(.979 * 2560) - 180, int(.327 * 1440) - 180
        self.assertEqual([p["box"] for p in worker.closer(fake, img, (.979, .327), car, True)], [[140 + x, 160 + y, 2560, 200 + y]])
        self.assertEqual(worker.closer(fake, img, (.979, .327), dict(car, plate="W-777X"), True), [])
        self.assertEqual(worker.closer(fake, img, (2, 2), car, True), [])
        e = [{"id": 1, "pos": [.979, .327], "width": .04}]
        self.assertEqual(worker.stirred(e, (.9, .1, .1, .4)), [1])
        self.assertEqual((worker.stirred(e, (.95, .1, .05, .4)), worker.stirred(e, (.3, .1, .3, .4))), ([], []))      # a person; elsewhere

        class Src:
            view = None

            def grab(self): return img.copy()

            def close(self): pass
        for key in ("expect", "lost"):
            frames = []
            worker.ENDS.clear()
            with mock.patch.object(worker, "analyzer", lambda *a: fake), mock.patch.object(worker, "answer", lambda **k: frames.append(k)), mock.patch.object(worker, "open_camera", lambda c: Src()), mock.patch.object(worker, "QUIET_S", 0.3):
                res = worker.scan({"camera": {"id": "rand2", "url": "x"}, "vehicles": [car], "seconds": 1, "wait": 0, key: e}, queue.Queue())
            self.assertEqual(([p["text"] for p in [f for f in frames if f.get("final")][-1]["plates"]], res["stirred"]), (["W12345X"], []))

    def test_stay(self):
        """after the garage door has moved it does not stop looking when nothing moves for a while; an own car that has driven ends it"""
        import numpy as np
        import queue
        img = np.random.RandomState(1).randint(60, 120, (9, 16, 3), np.uint8).repeat(160, 0).repeat(160, 1)

        class Src:
            view = None

            def __init__(self): self.n = 0

            def grab(self):
                time.sleep(0.05)
                self.n += 1
                i = img.copy()
                x = 300 + 200 * min(self.n, 8)
                i[250:550, x:x + 500] = 20                                  # drives, then stands
                return i

            def close(self): pass

        def run(stay, own):
            def read(i, roi, parts=None, tile=840):
                x = int(np.argmax(i[400, :, 0] == 20))
                return [{"text": "W12345X" if own else "W1X", "conf": .99, "weakest": .9, "box": [x + 200, 390, x + 300, 410], "region": ""}]
            fake = mock.Mock()
            fake.analyze = read
            req = {"camera": {"id": "tor", "url": "x"}, "vehicles": [{"id": 1, "name": "x", "plate": "W-12345X", "enabled": True}], "seconds": 8, "wait": 0, "stay": stay, "expect": []}
            worker.ENDS.clear()
            t = time.time()
            with mock.patch.object(worker, "analyzer", lambda *a: fake), mock.patch.object(worker, "answer", lambda **k: None), mock.patch.object(worker, "open_camera", lambda c: Src()), mock.patch.object(worker, "QUIET_S", 0.5):
                worker.scan(req, queue.Queue())
            return time.time() - t
        short, long, drove = run(0, False), run(6, False), run(6, True)
        self.assertLess(short, 5)
        self.assertGreaterEqual(long, 6)
        self.assertLess(drove, 5.5)

    def test_show(self):
        """blackened, or only a border that is drawn into the picture"""
        import cv2
        import numpy as np
        img = np.random.RandomState(1).randint(60, 200, (900, 1600, 3), np.uint8)
        cam = {"hide": [[[0, 0], [1, 0], [1, .5], [0, .5]]], "hide_views": [[1] * 576]}
        show = dict(cam, hide_show=1)
        self.assertEqual(int(worker.cover(img.copy(), cam)[:440].max()), 0)
        self.assertTrue((worker.cover(img.copy(), show) == img).all())
        view = list(np.random.RandomState(2).randint(0, 255, 576))
        self.assertEqual((worker.turned(cam, view), worker.turned(show, view), worker.turned(dict(show, hide_ask=True), view)), (True, False, True))
        for f in (worker.sharpness, worker.clearness):                       # the usual values stay valid
            self.assertEqual(f(worker.cover(img.copy(), cam), cam), f(img.copy(), show))
        out = os.path.join(TMP, "b.jpg")
        grey = np.full((900, 1600, 3), 100, np.uint8)
        worker.save_picture(grey, [], out, cam=show)
        self.assertGreater(int(cv2.imread(out)[450, 800, 2]), 180)
        worker.save_picture(grey, [], out, cam=cam)
        self.assertLess(int(cv2.imread(out)[450, 800, 2]), 120)
        self.assertEqual([bool(kz_watch.area(c)[10, 80]) for c in (cam, show)], [False, True])

    def test_clear(self):
        import cv2
        import numpy as np
        W, r = worker, np.random.RandomState(1)
        img = cv2.GaussianBlur(r.randint(0, 255, (900, 1600, 3), np.uint8), (0, 0), 6).astype(np.float32)
        img = np.clip((img - img.mean()) * 4 + 110, 1, 255)
        fog = img * 0.25 + 190 * 0.75
        good, bad = W.clearness(img.astype(np.uint8), {}), W.clearness(fog.astype(np.uint8), {})
        self.assertLess(bad[0], 0.4 * good[0])

    def test_light(self):
        """floodlight: other picture, but the parked car is at its place, so the camera has not turned"""
        import queue
        img, _r = self.scene()
        dark, light, other = [list(v) for v in ([i % 32 for i in range(576)], [(i * 7) % 31 for i in range(576)], [(i * i) % 29 for i in range(576)])]

        def run(views, x=320, fix=(.5, .5, .0625), ask=False):
            class Src:
                n, view = 0, None
                def grab(self):
                    self.view = views[min(self.n, len(views) - 1)]
                    self.n += 1
                    return img.copy()
                def close(self): pass

            class A:
                def analyze(self, *a, **k):
                    return [{"text": "RI123AB", "conf": .97, "weakest": .9, "box": [x - 20, 170, x + 20, 190], "region": ""}]
            real = worker.open_camera, worker.analyzer
            worker.open_camera, worker.analyzer = lambda cam: Src(), lambda *a: A()
            try:
                r = worker.scan({"camera": {"id": "e", "hide": [[[0, 0], [.1, 0], [0, .1]]], "hide_views": [dark], "hide_ask": ask}, "vehicles": [{"id": 1, "plate": "RI-123 AB", "enabled": True}],
                                 "seconds": 1, "wait": 0, "expect": [{"id": 1, "pos": [x / 640.0, .5], "width": .0625, "fix": list(fix) if fix else None}]}, queue.Queue())
            finally:
                worker.open_camera, worker.analyzer = real
            return r["turned"], r["light"] == light
        out, worker.OUT = worker.OUT, open(os.devnull, "w")
        self.addCleanup(setattr, worker, "OUT", out)
        self.assertEqual(run([dark]), (False, False))
        self.assertEqual(run([light]), (False, True))
        self.assertEqual(run([dark, light]), (False, True))                                  # goes on during the scan
        self.assertEqual(run([other, light]), (True, False))                                 # something else in between
        self.assertEqual(run([light], x=360), (True, False))                                 # car at another place: camera turned
        self.assertEqual(run([light], fix=None), (True, False))
        self.assertEqual(run([light], ask=True), (True, False))

    def test_motion(self):
        import numpy as np
        base, r = self.scene()
        run = lambda cam, frames, level=2: [m.step(kz_watch.small(f)) for m in [kz_watch.Motion(kz_watch.area(cam), level)] for f in frames]  # noqa: E731
        noisy = lambda f: np.clip(f.astype(int) + r.randint(-12, 13, f.shape), 0, 255).astype(np.uint8)  # noqa: E731

        def car(x, w=70, h=40):
            f = base.copy()
            f[200:200 + h, x:x + w] = 230
            return noisy(f)
        still = [noisy(base) for _ in range(20)]
        self.assertFalse(any(run({}, still)))
        self.assertFalse(any(run({}, [np.clip(base.astype(int) + 2 * i, 0, 255).astype(np.uint8) for i in range(20)])))      # clouds
        self.assertFalse(any(run({}, still[:5] + [noisy(255 - base)] * 10)))                            # light switched
        self.assertTrue(any(run({}, still[:5] + [car(100), car(130), car(160)])))
        self.assertFalse(any(run({}, still[:5] + [car(100)] + still[:5])))                              # an insect in one picture
        self.assertFalse(any(run({}, still[:5] + [car(100, 12, 8), car(130, 12, 8), car(160, 12, 8)])))
        right = {"ground": [[.6, 0], [1, 0], [1, 1], [.6, 1]]}

        def stir(cam, frames):                                                                          # notices less, and outside the own ground, too
            m = kz_watch.Motion(kz_watch.area(cam), 2, kz_watch.area({}))
            return [(m.step(kz_watch.small(f)), m.stir)[1] for f in frames]
        self.assertEqual(stir(right, still), [True] + [False] * 19)
        self.assertEqual(stir(right, still[:5] + [car(100, 40, 24)])[-1], True)
        self.assertFalse(any(run(right, still[:5] + [car(100), car(130), car(160)])))                    # on the road
        self.assertTrue(any(run(right, still[:5] + [car(420), car(450), car(480)])))
        self.assertFalse(any(run({"hide": right["ground"] and [right["ground"]]}, still[:5] + [car(420), car(450), car(480)])))

    def test_process(self):
        """the whole process with a camera that delivers pictures: movement, then a turned camera"""
        import cv2, subprocess
        a, b = self.scene(1)[0], self.scene(7)[0]
        t0 = [None]

        class H(BaseHTTPRequestHandler):
            def log_message(self, *x): pass

            def do_GET(self):
                t0[0] = t0[0] or time.time()
                t = time.time() - t0[0]
                f = (a if t < 45 else b).copy()
                if 5 < t < 12:
                    f[200:250, int(t * 30):int(t * 30) + 90] = 235
                f = cv2.resize(f, (2560, 1440))
                data = cv2.imencode(".jpg", f)[1].tobytes()
                self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
                try:
                    self.wfile.write(data)
                except OSError:
                    pass
        s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        got, beats, done = [], [], threading.Event()

        def event(_l, m):
            if m["type"] == "beat":
                beats.append(m)
                return
            got.append((m["type"], m.get("text")))
            if m["type"] == "turned":
                done.set()
        old, kz.VENV_PY, kz.DATADIR = (kz.VENV_PY, kz.DATADIR), sys.executable, TMP
        self.addCleanup(lambda: (setattr(kz, "VENV_PY", old[0]), setattr(kz, "DATADIR", old[1])))
        x = kz.Looker([{"id": "e", "url": "http://127.0.0.1:%d/snap" % s.server_port, "motion": {"on": True, "level": 2}, "focus": {"watch": True}}], event)
        self.addCleanup(x.stop)
        self.assertTrue(done.wait(80), got)
        if os.path.exists("/proc/%d/stat" % x.p.pid):
            v = open("/proc/%d/stat" % x.p.pid).read().rsplit(")", 1)[1].split()
            rss = [l for l in open("/proc/%d/status" % x.p.pid) if l.startswith("VmRSS")][0].split()[1]
            print("watch.py: %.1f %% eines Kerns, %d MB" % ((int(v[11]) + int(v[12])) / os.sysconf("SC_CLK_TCK") / (time.time() - x.started) * 100, int(rss) // 1024))
        self.assertEqual(got[:2], [("state", "läuft"), ("motion", None)])
        self.assertTrue(any(b["stir"] >= b["ts"] for b in beats) and any(b["stir"] < b["ts"] - 4 for b in beats), beats)      # moves, still
        self.assertTrue(x.alive())
        x.stop()
        self.assertFalse(x.alive())

    def test_sharpness(self):
        import cv2, numpy as np
        r = np.random.RandomState(3)
        img = np.zeros((720, 1280, 3), np.uint8)
        for _ in range(400):
            x, y = int(r.randint(0, 1200)), int(r.randint(0, 680))
            cv2.rectangle(img, (x, y), (x + int(r.randint(10, 80)), y + int(r.randint(10, 80))), tuple(int(v) for v in r.randint(0, 255, 3)), -1)
        vals = []
        for s in (0, 1.5, 3, 6):
            f = cv2.GaussianBlur(img, (0, 0), s) if s else img.copy()
            cv2.putText(f, "Einfahrt 12:00", (10, 30), 0, 1, (255, 255, 255), 2)
            vals.append(kz_watch.worker.sharpness(f, {})[0])
        self.assertEqual(vals, sorted(vals, reverse=True))
        self.assertLess(vals[1], 0.6 * vals[0])
        dark = np.clip(img.astype(int) // 2 + 20, 0, 255).astype(np.uint8)                               # evening is not blurred
        self.assertLess(abs(kz_watch.worker.sharpness(dark, {})[0] / vals[0] - 1), 0.1)
        grey = cv2.cvtColor(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        self.assertEqual((kz_watch.worker.sharpness(img, {})[1], kz_watch.worker.sharpness(grey, {})[1]), (False, True))
        self.assertIsNone(kz_watch.worker.sharpness(np.full((720, 1280, 3), 90, np.uint8), {})[0])
        f = cv2.GaussianBlur(img, (0, 0), 3)
        hidden = {"hide": [[[0, 0], [.5, 0], [.5, 1], [0, 1]]]}
        self.assertLess(kz_watch.worker.sharpness(kz_watch.worker.cover(f, hidden), hidden)[0], 0.6 * vals[0])      # its hard edge does not count


class Onvif(unittest.TestCase):
    """alarms over ONVIF against a camera that checks the login like a real one"""
    TOPIC = "tns1:RuleEngine/CellMotionDetector/Motion"

    @staticmethod
    def note(topic, op, name=None, value=None):
        return ('<wsnt:NotificationMessage><wsnt:Topic Dialect="x">%s</wsnt:Topic><wsnt:Message><tt:Message UtcTime="2026-12-28T17:00:00Z" PropertyOperation="%s"><tt:Source><tt:SimpleItem Name="Src" Value="0"/></tt:Source>'
                '<tt:Data>%s</tt:Data></tt:Message></wsnt:Message></wsnt:NotificationMessage>' % (topic, op, '<tt:SimpleItem Name="%s" Value="%s"/>' % (name, value) if name else ""))

    def camera(self, pulls, other="203.0.113.9", shift=7200, http=False):
        import base64, hashlib, re, threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        seen = []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(self):
                x = self.rfile.read(int(self.headers["Content-Length"])).decode()
                what = re.search(r"<s:Body><(\w+)", x).group(1)
                seen.append((what, self.path, x))
                code, now = 200, time.gmtime(time.time() + shift)
                if http and what not in ("GetSystemDateAndTime", "GetCapabilities"):      # like an INSTAR: login in the HTTP part, a login in the message is refused
                    a = dict(re.findall(r'(\w+)="?([^",]*)"?', self.headers.get("Authorization") or ""))
                    md = lambda *t: hashlib.md5(":".join(t).encode()).hexdigest()  # noqa: E731
                    good = a and "Security" not in x and a.get("response") == md(md("u&", "ipc", "geheim"), a["nonce"], a["nc"], a["cnonce"], "auth", md("POST", self.path))
                    if a or "Security" in x:
                        seen.append(("Anmeldung", bool(good), x))
                    if not good:
                        self.send_response(401); self.send_header("WWW-Authenticate", 'Digest realm="ipc",qop="auth",algorithm=MD5,nonce="%d"' % len(seen))
                        self.send_header("Content-Length", "0"); self.end_headers(); return
                elif not http and what != "GetSystemDateAndTime":
                    g = lambda k: re.search(r"<\w+:%s(?: [^>]*)?>([^<]*)<" % k, x).group(1)  # noqa: E731
                    try:
                        ok = g("Username") == "u&amp;" and g("Password") == base64.b64encode(hashlib.sha1(base64.b64decode(g("Nonce")) + g("Created").encode() + b"geheim").digest()).decode()
                        ok = ok and abs(kz.onvif.calendar.timegm(time.strptime(g("Created"), "%Y-%m-%dT%H:%M:%SZ")) - time.time() - shift) < 5
                    except AttributeError:
                        ok = False
                    if not ok:
                        what, code = "Fault", 400
                port = self.server.server_port
                b = {"GetSystemDateAndTime": "<GetSystemDateAndTimeResponse><UTCDateTime><Time><Hour>%d</Hour><Minute>%d</Minute><Second>%d</Second></Time><Date><Year>%d</Year><Month>%d</Month><Day>%d</Day></Date></UTCDateTime></GetSystemDateAndTimeResponse>" % (now[3:6] + now[:3]),
                     "GetCapabilities": "<Capabilities><Events><XAddr>http://%s:%d/onvif/ev</XAddr></Events></Capabilities>" % (other, port),
                     "CreatePullPointSubscription": '<R><SubscriptionReference><Address>http://%s:%d/onvif/sub?n=1&amp;m=2</Address><ReferenceParameters><z:Id xmlns:z="urn:z">77</z:Id></ReferenceParameters></SubscriptionReference></R>' % (other, port),
                     "PullMessages": "<PullMessagesResponse>%s</PullMessagesResponse>" % (pulls.pop(0) if pulls and what == "PullMessages" else ""),
                     "Fault": "<s:Fault><s:Code><s:Subcode><s:Value>ter:NotAuthorized</s:Value></s:Subcode></s:Code></s:Fault>"}.get(what, "<x/>")
                b = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:wsnt="http://docs.oasis-open.org/wsn/b-2" xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body>%s</s:Body></s:Envelope>' % b).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        old = kz.onvif.PORTS
        kz.onvif.PORTS = (s.server_port,)
        self.addCleanup(setattr, kz.onvif, "PORTS", old)
        return {"id": "einfahrt", "url": "http://127.0.0.1/snap", "user": "u&", "password": "geheim", "onvif": True}, seen

    def test_http_login(self):
        """cameras that check the login in the HTTP part and refuse the one in the message"""
        cam, seen = self.camera([self.note(self.TOPIC, "Changed", "IsMotion", "true")], shift=0, http=True)
        r = kz.onvif.test(cam)
        self.assertEqual([t["kind"] for t in r["topics"]], ["Bewegung"])
        self.assertTrue(all(x[1] for x in seen if x[0] == "Anmeldung"))
        self.assertFalse(any("Security" in x[2] for x in seen))
        cam, seen = self.camera([], shift=0, http=True)
        with self.assertRaises(kz.onvif.Denied):
            kz.onvif.test(dict(cam, password="falsch"))
        self.assertEqual([x[1] for x in seen if x[0] == "Anmeldung"], [False])          # one try only, otherwise the camera locks the user

    def test_edges(self):
        e, T = kz.onvif.Edges(), self.TOPIC
        m = lambda op, v, topic=T, src="0": {"topic": topic, "op": op, "source": {"s": src}, "data": {"IsMotion": v} if v else {}}  # noqa: E731
        got = [e.alarm(m(*x), now) for x, now in ((("Initialized", "true"), 0), (("Changed", "true"), 1), (("Changed", "false"), 2), (("Changed", "true"), 3), (("Changed", "true"), 4),
                                                 (("Changed", "1", T, "1"), 5), (("Changed", "true"), 40), (("Changed", None), 41), (("Deleted", "true"), 99))]
        self.assertEqual(got, ["", "", "", "Bewegung", "", "Bewegung", "Bewegung", "", ""])
        self.assertEqual(e.alarm(m("Changed", None, "tns1:RuleEngine/LineDetector/Crossed")), "Linie überschritten")
        k = kz.onvif.kind
        self.assertEqual([k("tns1:" + t) for t in ("VideoSource/MotionAlarm", "RuleEngine/MyRuleDetector/VehicleDetect", "RuleEngine/MyRuleDetector/PeopleDetect", "RuleEngine/FieldDetector/ObjectsInside", "Device/Trigger/DigitalInput")],
                         ["Bewegung", "Fahrzeug", "Person", "Bereich betreten", "Alarmeingang"])
        self.assertEqual([k("tns1:" + t) for t in ("AudioAnalytics/Audio/DetectedSound", "RuleEngine/MyRuleDetector/DogCatDetect", "RuleEngine/TamperDetector/Tamper", "VideoSource/GlobalSceneChange/ImagingService", "RuleEngine/MyRuleDetector/Visitor", "Monitoring/ProcessorUsage")], [""] * 6)

    def test_camera(self):
        """whole way: port, clock two hours off, subscription, alarm starts the recognition; foreign addresses in answers are not used"""
        n = self.note
        cam, seen = self.camera([n(self.TOPIC, "Initialized", "IsMotion", "false"), n(self.TOPIC, "Changed", "IsMotion", "true"), n(self.TOPIC, "Changed", "IsMotion", "false")])
        P = Pictures()
        P.setUp()
        self.addCleanup(P.doCleanups)
        d, c = P.service(cameras=[cam])
        for _ in range(250):
            if d.jobs.qsize() and any(s[0] == "PullMessages" for s in seen):
                break
            time.sleep(.1)
        x = d.onvif["einfahrt"]
        self.assertEqual((d.jobs.get(timeout=1), x.state["ok"], x.state["kind"]), (("einfahrt", "ONVIF (Bewegung)"), True, "Bewegung"))
        pull = next(s for s in seen if s[0] == "PullMessages")
        self.assertEqual(pull[1], "/onvif/sub?n=1&m=2")
        self.assertIn(">77<", pull[2])
        self.assertFalse(any("geheim" in s[2] for s in seen))
        d.write_state()
        self.assertTrue(kz.read_json(kz.STATE_FILE)["cameras"]["einfahrt"]["onvif"]["ok"])
        d.cfg["consent"]["ask"] = True                                                      # nothing before the privacy information is confirmed
        d.listen()
        self.assertEqual((d.onvif, x.halt.is_set()), ({}, True))

    def test_silent(self):
        """a camera that answers only when something happens: the question stays open, nothing is asked meanwhile"""
        o = kz.onvif
        cam, seen = self.camera([])
        c = o.Client(cam)
        c.connect()
        real, limits, note = c.send, [], self.note(self.TOPIC, "Changed", "IsMotion", "true")
        answers = {"PullMessages": [note, note, ""]}

        def send(url, body, action, ws, timeout, refs):
            if "PullMessages" in body:
                limits.append(int(timeout))
                x = answers["PullMessages"].pop(0)
                if x is None:
                    raise o.Silent("still")
                return o.parse(("<x xmlns:wsnt='a' xmlns:tt='b'>%s</x>" % x).encode())
            return real(url, body, action, ws, timeout, refs)
        c.send = send
        self.assertEqual(c.life, 120)                                                        # the camera has not said how long
        c.life, c.until = 600, time.time() + 500
        self.assertEqual([len(c.pull()), len(c.pull())], [1, 1])
        self.assertTrue(all(490 <= x <= 495 for x in limits), limits)
        self.assertFalse(any(s[0] == "Renew" for s in seen))
        c.until = time.time() + 200                                                          # less than half is left
        c.pull()
        self.assertEqual((sum(s[0] == "Renew" for s in seen), c.until - time.time() > 100, c.prompt), (1, True, False))
        answers["PullMessages"] = [None]
        self.assertRaises(o.Silent, c.pull)
        self.assertEqual(sum(s[0] == "Renew" for s in seen), 1)
        c.prompt, answers["PullMessages"] = True, [note]                                       # this one answers in time: a silence means it has gone
        c.pull()
        self.assertEqual(limits[-1], 30)
        g = lambda a, b: c.granted(o.parse(("<x><CurrentTime>2026-12-29T10:00:00%s</CurrentTime><TerminationTime>%s</TerminationTime></x>" % (a, b)).encode()))  # noqa: E731
        self.assertEqual([g("Z", "2026-12-29T10:10:00Z"), g(".5Z", "2026-12-29T10:01:00Z"), g("Z", "2027-12-29T10:01:00Z"), g("Z", "x"), c.granted(o.parse(b"<x/>"))], [600, 60, 120, 120, 120])

    def test_short(self):
        """a camera that refuses the long subscription gets the short one"""
        o = kz.onvif
        c = o.Client(self.camera([])[0])
        real, asked = c.send, []

        def send(url, body, *a):
            if "CreatePull" in body:
                asked.append(body.count("PT600S"))
                if asked[-1]:
                    raise o.OnvifError("zu lang")
            return real(url, body, *a)
        c.send = send
        c.connect()
        self.assertEqual((asked[-2:], c.life), ([1, 0], 120))

    def test_lost(self):
        """after a silence that was too long it subscribes anew at once, without waiting for an answer to the farewell"""
        o, waits, logs = kz.onvif, [], []
        cam, seen = self.camera([])
        x = o.Listener(cam, None, lambda *a: logs.append(a[1]))
        x.halt.wait = lambda s: (waits.append(s), x.halt.set() if len(waits) > 1 else None)
        with mock.patch.object(o.Client, "pull", side_effect=o.Silent("still")):
            x.run()
        self.assertEqual((waits, x.state["again"], len(logs), any(s[0] == "Unsubscribe" for s in seen)), ([1, 1], 2, 1, False))

    def test_timeout(self):
        """really no answer from a connected camera"""
        import socket
        s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(5); self.addCleanup(s.close)
        c = kz.onvif.Client({"url": "http://127.0.0.1/", "user": "", "password": ""})
        with self.assertRaises(kz.onvif.Silent):
            c.send("http://127.0.0.1:%d/x" % s.getsockname()[1], "<x/>", "", False, 0.3, "")

    def test_errors(self):
        cam, seen = self.camera([])
        self.assertEqual(kz.onvif.test(cam)["ok"], True)
        self.assertEqual(seen[-1][0], "Unsubscribe")
        self.assertRaises(kz.onvif.Denied, kz.onvif.test, dict(cam, password="falsch"))
        x = kz.onvif.Listener(dict(cam, password="falsch"), None, lambda *a: None)
        waits = []
        x.halt.wait = lambda s: (waits.append(s), x.halt.set())
        x.run()
        self.assertEqual((waits, x.state["ok"]), ([kz.onvif.DENIED_S], False))
        kz.onvif.PORTS = (1,)
        with self.assertRaisesRegex(kz.onvif.OnvifError, "Kein ONVIF"):
            kz.onvif.test(cam)
        for bad in (b"<html", b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>', b""):
            self.assertRaises(kz.onvif.OnvifError, kz.onvif.parse, bad)
        c = kz.onvif.Client(cam)
        for bad in ("file:///etc/passwd", "https://x/y", "http://x", "http://x/a b", ""):
            self.assertRaises(kz.onvif.OnvifError, c.own, bad)
        self.assertEqual(c.own("http://203.0.113.9:81/a"), "http://127.0.0.1:81/a")


class Watch(unittest.TestCase):
    """the garage door as trigger, parked cars at night"""
    def make(self):
        P = Pictures()
        P.setUp()
        self.addCleanup(P.doCleanups)
        return P.service(cameras=[{"id": "einfahrt", "url": "http://x/", "watch": [{"name": "Tor", "topic": "shelly/tor/window"}, {"name": "Taste", "topic": "t/button/0/event", "value": "single_push", "kind": "event"}]}])

    def test_door(self):
        d, c = self.make()
        go = lambda *m: (d.on_value(*m), d.pending.clear(), [d.jobs.get()[1] for _ in range(d.jobs.qsize())])[2]  # noqa: E731
        self.assertEqual(go("shelly/tor/window", "0", True), [])                            # kept by the broker
        self.assertEqual(go("shelly/tor/window", "0", False), [])                           # the same again
        self.assertEqual(go("shelly/tor/window", "1", False), ["Auslöser Tor"])
        self.assertEqual(go("shelly/tor/window", "0", False), ["Auslöser Tor"])
        self.assertEqual(go("t/button/0/event", "single_push", True), [])
        self.assertEqual([go("t/button/0/event", x, False) for x in ("single_push", "single_push", "long_push")], [["Auslöser Taste"], ["Auslöser Taste"], []])
        d.worker.call = lambda req, *a: self.asked.append(req) or {"ok": True}
        self.asked = []
        d.scan("einfahrt", "Auslöser Tor")
        self.assertEqual((self.asked[0]["seconds"], self.asked[0]["wait"], self.asked[0]["stay"], len(c.recheck)), (100, 100, 100, 2))
        c.gate = 0                                                                          # only a button
        d.scan("einfahrt", "Auslöser Taste")
        self.assertEqual((self.asked[1]["seconds"], self.asked[1]["stay"]), (40, 0))

    def test_border(self):
        """the public area may be visible: the border still tells what is on the road"""
        area = [[0, 0], [1, 0], [1, .5], [0, .5]]
        road, yard = (.5, .3), (.5, .8)
        for cam, has, a, b in (({}, False, False, False), ({"hide": [area]}, False, False, False), ({"hide": [area], "hide_show": 1}, True, True, False),
                               ({"ground": [[0, .5], [1, .5], [1, 1], [0, 1]]}, True, True, False)):
            self.assertEqual((kz.has_border(cam), kz.public(cam, road), kz.public(cam, yard)), (has, a, b))
        d, c = self.make()
        d.cfg["cameras"][0].update(hide=[area], hide_show=1)
        d.worker.call = lambda *a: {"ok": True}
        said = []
        d.remember_unknown = lambda c, seen, text: said.append(seen)
        with mock.patch.object(kz, "ocr_ready", lambda: True):
            for p in (road, yard):
                d.look_for_courier(c, 1, {"W99999X": 1}, spots={"W99999X": [p]})
        self.assertEqual(said, [{}, {"W99999X": 1}])                                         # no plates from the road

    def test_blind(self):
        """nothing gets lost while the lettering is read; the garage door cuts another recognition short"""
        d, c = self.make()
        ran, booked = [], []
        d.look_for_courier = lambda *a: ran.append("lettering") or (d.trigger("einfahrt", "Bewegung im Bild") if len(ran) == 2 else None)
        d.update_presence = lambda *a: booked.append(1)

        def call(req, timeout, on_frame=lambda f: None):
            ran.append(req["stay"])
            f = {"plates": [], "size": [2560, 1440], "ms": 1, "final": False, "view": []}
            if len(ran) == 3:
                self.assertFalse(on_frame(f))
                d.trigger("einfahrt", "ONVIF (Bewegung)")                                    # while it looks anyway: nothing to remember
                self.assertFalse(on_frame(f))
                d.on_value("shelly/tor/window", "1", False)
                self.assertTrue(on_frame(f))
            return {"ok": True}
        d.worker.call = call
        d.on_value("shelly/tor/window", "0", True)
        t = threading.Thread(target=d.scan_loop, daemon=True)
        t.start()
        d.trigger("einfahrt", "HTTP")
        end = time.time() + 10
        while time.time() < end and (len(ran) < 5 or d.pending):
            time.sleep(0.05)
        d.running = False
        t.join(5)
        self.assertEqual((ran, len(booked)), ([0, "lettering", 0, 100, "lettering"], 2))     # the one cut short decides nothing

    def tags(self, present=None, **more):
        d, c = self.make()
        d.cfg["vehicles"][0]["access"]["proofs"] = [dict(Access.FOB, name="Enyaq", car=True)]
        c.presence[1] = dict({"present": present, "since": 1}, **more)
        if os.path.exists(kz.JOURNAL_FILE):
            os.remove(kz.JOURNAL_FILE)

        def say(here, now, seen=0, gates=()):
            d.proofs.message(Access.FOB["topic"], json.dumps({"is_online": here, "timestamp": now, "last_seen": seen or now}), False, now)
            c.gates = list(gates)
            with mock.patch.object(kz.time, "time", lambda: now):
                d.tag_check()
            return c.presence[1].get("present"), [e["event"] for e in kz.read_json(kz.JOURNAL_FILE, []) or []]
        return d, c, say

    def test_tag(self):
        """the plate was not readable: the tag in the car and the garage door tell it"""
        T = int(time.time()) - 5000
        d, c, say = self.tags()                                                             # nothing known, as after the installation
        self.assertEqual(say(1, T), (None, []))
        self.assertEqual(say(0, T + 235, T + 80, [T, T + 90]), (0, ["left"]))               # as measured: open, 80 s, away; reported 155 s later
        row = kz.read_json(kz.JOURNAL_FILE)[0]
        self.assertEqual((row["ts"], row["by"], c.vals["left_1"], c.vals["present_1"]), (T + 80, "Enyaq", 1, 0))
        self.assertEqual(say(0, T + 300, T + 80, [T, T + 90]), (0, ["left"]))
        self.assertEqual(say(1, T + 3000, 0, [T, T + 90]), (1, ["arrived", "left"]))         # comes back and stands outside
        self.assertEqual(say(1, T + 3020, 0, [T + 3015]), (1, ["arrived", "left"]))

        d, c, say = self.tags(0)                                                            # the door opens after the tag has come near
        d.tags.clear()
        say(0, T, T - 900)
        self.assertEqual(say(1, T + 1000), (0, []))
        self.assertEqual(say(1, T + 1040, 0, [T + 1035]), (1, ["arrived"]))
        self.assertTrue(c.presence[1]["hidden"])

    def test_tag_not(self):
        T = int(time.time()) - 5000
        d, c, say = self.tags(1, hidden=True)
        say(1, T)
        self.assertEqual(say(0, T + 200, T + 40), (1, []))                                  # no door: only a gap in the radio signal
        self.assertEqual(say(1, T + 900), (1, []))
        self.assertEqual(say(0, T + 1200, T + 1000, [T + 990]), (0, ["left"]))              # another car drove, and just then a gap
        self.assertEqual(say(1, T + 1300, 0, [T + 990, T + 1050])[0], 1)                    # it is taken back
        d, c, say = self.tags(1, pos=[.5, .5])                                              # stands in the picture: the camera knows better
        say(1, T)
        self.assertEqual(say(0, T + 200, T + 40, [T]), (1, []))
        d, c, say = self.tags(0)                                                            # the camera has seen it leaving
        say(1, T)
        self.assertEqual(say(0, T + 200, T + 40, [T]), (0, []))
        d, c, say = self.tags(1, hidden=True)                                               # the sender has stopped, its last word stays "here"
        say(1, T)
        c.gates = [T + 400]
        d.tag_check()
        self.assertEqual(c.presence[1]["present"], 1)

    def test_in_car(self):
        f, car = kz.proofs.in_car, {"name": "Golf Alex"}
        fob = {"name": "golf-alex", "field": "is_online", "kind": "state"}
        self.assertTrue(f(fob, car))
        self.assertEqual([f(dict(fob, **x), car) for x in ({"car": False}, {"name": "Alex"}, {"name": ""}, {"kind": "event", "car": True}, {"field": "anwesend"}, {"name": "x", "car": True})], [False] * 5 + [True])
        self.assertEqual(kz.proofs.clean({"name": "Taster", "access": {"proofs": [Access.FOB]}})["proofs"][0]["car"], True)

    def test_alarm(self):
        """alarm of an INSTAR camera over MQTT: every value but 0, also the same one twice"""
        T = "instar/AB12/status/alarm/triggered/triggers"
        r = kz.proofs.trigger_list({T: '{"val":"0"}', "instar/AB12/status/alarm/triggered/object": '{"val":"0"}'})
        self.assertEqual([(x["name"], x["field"], x["kind"]) for x in r], [("Alarm der Kamera AB12", "val", "alarm")])
        d, c = self.make()
        d.cfg["cameras"][0]["watch"] = r
        n = []
        for v, kept in (("1", True), ("0", False), ("1", False), ("1", False), ("17", False), ("0", False)):
            d.on_value(T, '{"val":"%s"}' % v, kept)
            d.pending.clear()
            n.append(d.jobs.qsize())
        self.assertEqual(n, [0, 0, 1, 2, 3, 3])

    def test_garage(self):
        """whole way with the contact of the garage door: drive in, stay unseen, drive out"""
        d, c = self.make()
        d.report = lambda *a: None
        c.presence[1] = {"present": 0, "since": 1}

        def drive(*way):
            def call(req, timeout, on_frame=lambda f: None):
                box = lambda x: [{"text": "RI123AB", "conf": .97, "weakest": .9, "box": [x - 50, 705, x + 50, 735]}]  # noqa: E731
                for x in way:
                    for _ in range(2):
                        on_frame({"plates": box(x), "size": [2560, 1440], "ms": 1, "final": False, "view": list(range(576))})
                for _ in range(2):
                    on_frame({"plates": [], "size": [2560, 1440], "ms": 1, "final": True, "view": list(range(576))})
                self.req = req
                return {"ok": True}
            d.worker.call = call
            d.scan("einfahrt", "Auslöser Tor")
            return c.presence[1]["present"], bool(c.presence[1].get("hidden")), c.vals["present_1"]
        d.on_value("shelly/tor/window", "0", True)
        self.assertEqual(c.gate, 0)
        d.on_value("shelly/tor/window", "1", False)
        self.assertEqual(drive(300, 1500), (1, True, 1))
        self.assertEqual(drive(), (1, True, 1))
        self.assertEqual((self.req["expect"], kz.read_json(kz.PRESENCE_FILE)["einfahrt"]["1"]["hidden"]), ([], True))
        c.presence[1]["since"], c.gate = 1, time.time()
        self.assertEqual(drive(1500, 300), (0, False, 0))
        self.assertEqual(drive(), (0, False, 0))

    def test_list(self):
        r = kz.proofs.trigger_list({"shelly/ble_garagentor/window": "0", "a/window": "kaputt", "shelly/i4/input/1/state": "1", "shelly/t/button/0/event": "single_push"})
        self.assertEqual([(x["name"], x["kind"]) for x in r], [("garagentor", "state"), ("t (Shelly)", "event"), ("i4 Eingang 2", "state")])

    def test_night(self):
        """an overexposed plate exactly where the car is parked: no departure, no foreign vehicle, but also no recognition"""
        d, c = self.make()
        c.presence[1] = {"present": 1, "pos": [.5, .5], "width": 100 / 2560.0, "missing": 1}
        told = []
        d.report = lambda c, vid, *a: told.append(vid)

        def night(text, conf, x=1280):
            def call(req, timeout, on_frame=lambda f: None):
                for final in (False, True, True):
                    on_frame({"plates": [{"text": text, "conf": conf, "weakest": .8, "box": [x - 50, 705, x + 50, 735]}], "size": [2560, 1440], "ms": 1, "final": final, "view": list(range(576))})
                return {"ok": True}
            d.worker.call = call
            d.scan("einfahrt", "HTTP")
        night("RI128AB", .95)
        self.assertEqual((c.presence[1]["present"], c.presence[1]["missing"], told, c.near), (1, 0, [], {}))
        night("X", .3)
        self.assertEqual((c.presence[1]["present"], told), (1, []))
        night("W99999X", .97)                                                               # really another car
        self.assertEqual(told, [0])
        c.presence[1]["missing"] = 1
        night("RI128AB", .95, x=400)                                                        # somewhere else
        self.assertEqual(c.presence[1]["present"], 0)

    def test_place(self):
        """no plate can be read at all, but the place looks the same: the car is still there"""
        d, c = self.make()
        d.report = lambda *a: None
        c.presence[1] = {"present": 1, "pos": [.5, .5], "width": .04, "missing": 0, "look": [1, 2, 3]}

        def scan(stands, plates=(), looks=None, once=False):
            def call(req, timeout, on_frame=lambda f: None):
                if req["cmd"] != "scan":
                    return {"ok": True}
                self.asked = req["expect"]
                for final in (False, True):
                    on_frame({"plates": [] if once and not final else list(plates), "size": [2560, 1440], "ms": 1, "final": final, "view": list(range(576)), "looks": looks or {}, "stands": stands if final else {}})
                return {"ok": True}
            d.worker.call = call
            d.scan("einfahrt", "ONVIF (Bewegung)")
            return c.presence[1]["present"], c.presence[1]["missing"], c.presence[1].get("look")
        for _ in range(3):
            self.assertEqual(scan({"1": [4, 5, 6]}), (1, 0, [4, 5, 6]))
        self.assertEqual(self.asked[0]["look"], [4, 5, 6])
        plate = {"text": "RI123AB", "conf": .97, "weakest": .9, "box": [1230, 705, 1330, 735]}
        self.assertEqual(scan({}, [plate], {"1": [7, 8, 9]})[2], [7, 8, 9])
        for _ in range(3):                                                                   # read once in every scan: it has not left
            self.assertEqual(scan({}, [plate], once=True)[:2], (1, 0))
        self.assertEqual([scan({})[0], scan({})[0]], [1, 0])                                # really gone
        self.assertEqual(scan({}, [dict(plate, box=[830, 705, 930, 735])], once=True)[0], 0)            # read once somewhere else: not enough for arriving
        self.assertEqual(scan({"1": [7, 8, 9]})[0], 0)                                       # a place alone brings nobody back

    def test_edge(self):
        """parked at the edge of the picture, unreadable for a while: no departure as long as nothing has moved there. If it was
        counted as gone and stands exactly where it stood, the entry disappears again"""
        d, c = self.make()
        told, clock = [], [1800000000.0]
        d.report = lambda c, vid, *a: told.append(vid)
        plate = lambda x: [{"text": "RI123AB", "conf": .99, "weakest": .9, "box": [x - 50, 705, x + 50, 735]}]  # noqa: E731

        def scan(plates, stirred, source="ONVIF (Bewegung)"):
            def call(req, timeout, on_frame=lambda f: None):
                if req["cmd"] != "scan":
                    return {"ok": True}
                self.asked = req
                for final in (False, True):
                    on_frame({"plates": list(plates), "size": [2560, 1440], "ms": 1, "final": final, "view": list(range(576))})
                return {"ok": True, "stirred": stirred}
            d.worker.call = call
            with mock.patch.object(kz.time, "time", lambda: clock[0]):
                d.scan("einfahrt", source)
            clock[0] += 60
            return c.presence[1]["present"]
        rows = lambda: [(e["event"], e["how"]) for e in kz.read_json(kz.JOURNAL_FILE, []) or [] if e["id"] == 1]  # noqa: E731

        def start():
            kz.write_json(kz.JOURNAL_FILE, [])
            c.presence[1] = {"present": 1, "since": int(clock[0]) - 5000, "pos": [2500 / 2560.0, .5], "width": 100 / 2560.0, "view": list(range(576)), "missing": 0}
            c.stirs, c.recheck = None, []
        start()
        self.assertEqual([scan([], []) for _ in range(8)], [1] * 8)                         # nothing has moved there
        self.assertTrue(any(t > clock[0] for t in c.recheck))
        self.assertEqual((scan(plate(2500), []), "lost" in c.presence[1], rows()), (1, False, []))
        self.assertEqual([scan([], [1]), scan([], [])], [1, 0])                              # something big has moved there
        self.assertEqual((rows(), c.vals["left_1"]), ([("left", "gone")], 1))
        since = c.presence[1]["since"]
        self.assertEqual((scan([], []), [x["id"] for x in self.asked["lost"]]), (0, [1]))
        self.assertEqual((scan(plate(2510), []), rows(), told), (1, [], []))                 # it was never away
        self.assertLess(c.presence[1]["since"], since - 4000)
        self.assertEqual((scan([], []), "unseen" in c.presence[1]), (1, False))
        start()
        self.assertEqual([scan([], []) for _ in range(12)][-1], 0)                           # gone all the same, only later
        self.assertEqual((scan(plate(2300), []), rows()[0][0]), (1, "arrived"))              # another place: it was away
        start()
        scan([], [1]), scan([], [])
        self.assertEqual((scan(plate(2100) + plate(2500), []), rows()[0][0]), (1, "arrived"))   # seen driving

    def test_edge_old(self):
        """a departure of this kind saved by an older version can be taken back, too"""
        for how, there in (("gone", True), ("plate", False)):
            d, c = self.make()
            c.presence[1] = {"present": 0, "pos": [.9, .5], "width": .04, "since": 1000}
            d.save_presence()
            kz.write_json(kz.JOURNAL_FILE, [{"ts": 1000, "camera": "einfahrt", "k": "a", "id": 1, "vehicle": "x", "event": "left", "how": how}])
            c.presence.clear()
            d.apply_config()
            self.assertEqual("unseen" in c.presence[1], there)

    def test_street(self):
        """a visitor parks on the road: arrived and left there, too, if the user wants that; passing by never counts, nor does the own garage door"""
        for street in (True, False):
            d, c = self.make()
            cam = d.cfg["cameras"][0]
            cam.update(ground=[[0, .6], [1, .6], [1, 1], [0, 1]], zone={"x": .7, "y": .7, "w": .3, "h": .3})
            d.cfg["vehicles"][0]["street"] = street
            d.report = lambda *a: None
            kz.write_json(kz.JOURNAL_FILE, [])
            c.presence[1] = {"present": 0, "since": 1}

            def scan(*way, stays=False, source="ONVIF (Bewegung)"):
                def call(req, timeout, on_frame=lambda f: None):
                    if req["cmd"] != "scan":
                        return {"ok": True}
                    box = lambda x: [{"text": "RI123AB", "conf": .97, "weakest": .9, "box": [x - 50, 305, x + 50, 335]}]  # noqa: E731
                    for x in way:
                        on_frame({"plates": box(x), "size": [2560, 1440], "ms": 1, "final": False, "view": list(range(576))})
                    for _ in range(2):
                        on_frame({"plates": box(way[-1]) if stays else [], "size": [2560, 1440], "ms": 1, "final": True, "view": list(range(576))})
                    return {"ok": True, "stirred": []}
                d.worker.call = call
                d.scan("einfahrt", source)
                return c.presence[1]["present"]
            events = lambda: [e["event"] for e in kz.read_json(kz.JOURNAL_FILE, []) or []]  # noqa: E731
            c.gate = time.time() if street else 0
            self.assertEqual((scan(300, 900, 1500), events(), bool(c.presence[1].get("hidden"))), (0, [], False))      # passes, while the garage door moves
            c.gate = 0
            self.assertEqual((scan(300, 900, 1500, stays=True), events()), (1, ["arrived"]) if street else (0, []))
            self.assertEqual(kz.place(cam, c.presence[1]), "Straße" if street else "weg")
            if street:
                self.assertEqual((scan(1500, stays=True), scan(1500, 900, 300), events()), (1, 0, ["left", "arrived"]))

    def test_street_own(self):
        """an own car with garage may be allowed on the road, too: the garage still counts, and its fob tells that it stands inside"""
        ground, zone = [[0, .6], [1, .6], [1, 1], [0, 1]], {"x": .7, "y": .7, "w": .3, "h": .3}
        go = lambda st, t, **k: presence.decide(st, t, zone, True, ground, now=1e6, contact=True, **k)  # noqa: E731
        on_road, inside = track((.1, .3), (.6, .3)), track((.1, .7), (.6, .8), (.8, .85), visible=False)
        self.assertEqual([go({"present": 0, "since": 1}, on_road, street=s)[0] for s in (True, False)], ["arrived", ""])
        e, new = go({"present": 0, "since": 1}, inside, street=True, gate=True)
        self.assertEqual((e, presence.inside(new["pos"], zone)), ("arrived", True))
        st = {"present": 1, "pos": [.45, .23], "width": .03, "missing": 0, "since": 1}
        e, st = go(st, None, gate=True, street=True)
        self.assertEqual((e, st["missing"], st["gate"]), ("", 1, True))
        e, st = presence.decide(st, None, zone, False, ground, now=1e6, street=True)        # it has become dark
        self.assertEqual((e, st["missing"], st["gate"]), ("", 1, True))
        e, st = go(st, None, street=True)
        self.assertEqual((e, st["present"], st["hidden"]), ("", 1, True))
        for here in (True, False):
            d, c = self.make()
            v = d.cfg["vehicles"][0]
            v["street"] = True
            v["access"] = dict(v["access"], proofs=[{"name": "Auto", "topic": "x", "car": True}])
            d.proofs = mock.Mock()
            d.proofs.near.return_value = (here, 1)
            cam, same = dict(d.cfg["cameras"][0], ground=ground, zone=zone), list(range(576))
            c.presence[1] = {"present": 1, "pos": [.45, .23], "width": .03, "missing": 0, "since": 1, "garaged": True, "view": same}
            c.recheck, counts = [], []
            for _ in range(2):
                d.update_presence(c, cam, {}, same, "ONVIF (Bewegung)", time.time(), only=1)
                counts.append(len(c.recheck))
            self.assertEqual((c.presence[1]["present"], bool(c.presence[1].get("hidden"))), (1, True) if here else (0, False))
            c.presence[1] = {"present": 1, "pos": [.45, .23], "width": .03, "missing": 1, "since": 1, "view": same}
            c.recheck = []
            d.update_presence(c, cam, {}, same[::-1], "ONVIF (Bewegung)", time.time(), only=1)
            self.assertEqual((counts[0], c.recheck), (4, []))                                # nothing new: no endless looking again

    def test_edge_wrong(self):
        """the user marks such a departure as wrong: the car is looked for where it stands"""
        row = {"ts": 1000, "camera": "einfahrt", "k": "a", "id": 1, "vehicle": "x", "event": "left"}
        for how, pos in (("gone", [.9, .5]), ("plate", None)):
            d, c = self.make()
            c.presence[1] = {"present": 0, "pos": [.9, .5], "width": .04, "since": 1000, "unseen": 1000, "fix": [.91, .5, .04]}
            kz.write_json(kz.JOURNAL_FILE, [dict(row, how=how)])
            kz.write_json(kz.WRONG_FILE, {"a": {"ts": 1}})
            d.wrong, d.wrong_mtime = {}, -1
            d.read_wrong()
            self.assertEqual((c.presence[1]["present"], c.presence[1]["pos"], "unseen" in c.presence[1]), (1, pos, False))
            c.presence[1]["pos"] = None                                                      # marked with an older version
            d.save_presence()
            c.presence.clear()
            d.apply_config()
            self.assertEqual(c.presence[1]["pos"], [.91, .5] if pos else None)
        os.remove(kz.WRONG_FILE)

    def test_dazzled(self):
        """headlights: the plate of an own car is read, but never clearly"""
        d, c = self.make()
        d.cfg["cameras"][0]["zone"] = {"x": .2, "y": .7, "w": .8, "h": .3}
        told = []
        d.report = lambda c, vid, *a: told.append(vid)

        def out(readings, source="Auslöser Tor", y0=1200):
            c.presence[1] = {"present": None}
            c.near.clear()

            def call(req, timeout, on_frame=lambda f: None):
                if req["cmd"] != "scan":
                    return {"ok": True}
                for n, (text, conf) in enumerate(readings):
                    y = y0 - 150 * n
                    on_frame({"plates": [{"text": text, "conf": conf, "weakest": .3 if conf < .85 else .9, "box": [1230, y, 1330, y + 30]}], "size": [2560, 1440], "ms": 1, "final": False, "view": list(range(576))})
                on_frame({"plates": [], "size": [2560, 1440], "ms": 1, "final": True, "view": list(range(576))})
                return {"ok": True}
            d.worker.call = call
            d.scan("einfahrt", source)
            return c.presence[1]["present"]
        self.assertEqual(out([("RI123AB", .6), ("X1", .4), ("RI123AB", .7)]), 0)            # left
        self.assertEqual((told, c.near), ([], {}))                                          # but not "recognised"
        self.assertEqual(out([("RI123AB", .4)] * 3), None)
        self.assertEqual(out([("RI123AB", .6)]), None)
        self.assertEqual(out([("RI128AB", .95), ("RI128AB", .95), ("RI123AB", .6)]), 0)      # out of the own garage
        self.assertEqual(out([("RI128AB", .95), ("RI128AB", .95), ("RI123AB", .6)], y0=700), None)
        self.assertEqual(out([("RI128AB", .95)] * 3, source="HTTP"), None)
        self.assertEqual(out([("W99999X", .7)] * 3), None)

    def test_views(self):
        """the place of a parked car is remembered only while the camera looks the right way; learned views belong to one border"""
        d, c = self.make()
        d.report = lambda *a: None
        cam = d.cfg["cameras"][0]
        cam.update(hide=[[[0, 0], [.1, 0], [0, .1]]], hide_views=[[1] * 576])
        if os.path.exists(kz.VIEWS_FILE):
            os.remove(kz.VIEWS_FILE)

        def scan(x, **res):
            def call(req, timeout, on_frame=lambda f: None):
                if req["cmd"] != "scan":
                    return {"ok": True}
                self.asked = req
                for final in (False, True, True):
                    on_frame({"plates": [{"text": "RI123AB", "conf": .97, "weakest": .9, "box": [x - 50, 705, x + 50, 735]}], "size": [2560, 1440], "ms": 1, "final": final, "view": list(range(576))})
                return dict({"ok": True}, **res)
            d.worker.call = call
            d.scan("einfahrt", "HTTP")
            return c.presence[1].get("fix")
        self.assertIsNone(scan(1280, turned=True))
        self.assertEqual(scan(1280)[0], .5)
        self.assertEqual(scan(1500, turned=True)[0], .5)                                     # never from a camera that looks elsewhere
        self.assertEqual(len(self.asked["camera"]["hide_views"]), 1)
        scan(1280, light=[2] * 576)
        scan(1280)
        self.assertEqual([v[0] for v in self.asked["camera"]["hide_views"]], [1, 2])
        cam["hide"] = [[[0, 0], [.2, 0], [0, .2]]]                                           # drawn anew
        scan(1280)
        self.assertEqual(len(self.asked["camera"]["hide_views"]), 1)

    def test_alarm(self):
        """a camera that reports motion all the time is slowed down, but no alarm gets lost"""
        d, c = self.make()
        d.report, told = lambda *a: None, []
        d.worker.call = lambda req, timeout, on_frame=None: {"ok": True}
        d.trigger = lambda cid, source: told.append(source)
        c.look = {"ok": True}
        for _ in range(3):
            d.alarm("einfahrt", "Bewegung")
            d.scan("einfahrt", "ONVIF (Bewegung)")
        self.assertEqual((len(told), c.idle), (3, 3))
        d.alarm("einfahrt", "Bewegung")
        self.assertEqual(len(told), 3)
        self.assertTrue(time.time() < c.late <= time.time() + kz.IDLE_S)
        d.alarm("einfahrt", "Fahrzeug")                                                      # says more than motion
        self.assertEqual(told[-1], "ONVIF (Fahrzeug)")
        c.look = {"ok": False}                                                               # nobody else watches the picture
        d.alarm("einfahrt", "Bewegung")
        self.assertEqual(len(told), 5)
        d.scan("einfahrt", "Bewegung im Bild")
        self.assertEqual((c.idle, c.late), (0, 0))

    def test_calm(self):
        """an alarm without anything moving in the picture needs no recognition; in doubt there is one"""
        d, c = self.make()
        d.report, told = lambda *a: None, []
        d.worker.call = lambda req, timeout, on_frame=None: {"ok": True}
        d.trigger = lambda cid, source: told.append(source)
        now = time.time()

        def alarm(stir=-100, beat=0, begun=-50, done=-40, **more):
            told.clear()
            c.idle, c.late, c.quiet, c.done, c.begun, c.gate, c.recheck, c.courier = 9, 0, 0, now - 130 + done, now + begun, 0, [], None
            c.look = {"ok": True, "beat": now + beat, "stir": now + stir}
            for k, v in more.items():
                setattr(c, k, v)
            d.alarm("einfahrt", "Bewegung")
            if c.late:
                d.late_alarm(c)
            return len(told)
        self.assertEqual((alarm(), c.saved, c.late, c.quiet > 0), (0, 1, 0, True))
        for x in ({"stir": -10}, {"beat": -20}, {"begun": -700, "stir": -900}, {"recheck": [1]}, {"courier": {"id": 1}}, {"weather": 5}, {"weather": 0, "gate": now}, {"look": {}}):
            if "look" in x:
                c.look = {}
                told.clear()
                d.alarm("einfahrt", "Bewegung")
                self.assertEqual(len(told), 1)
            else:
                self.assertEqual(alarm(**x), 1, x)
        self.assertEqual(alarm(), 0)                                                          # skipped; the next alarm waits, but a movement ends that
        d.alarm("einfahrt", "Bewegung")
        self.assertGreater(c.late, time.time() + 60)
        looker = d.looker = object()
        d.on_look(looker, {"type": "beat", "id": "einfahrt", "ts": now, "stir": now - 5})
        self.assertGreater(c.late, time.time() + 60)
        d.on_look(looker, {"type": "beat", "id": "einfahrt", "ts": now, "stir": now})
        self.assertLessEqual(c.late, time.time())
        d.looker = None


class Film(unittest.TestCase):
    """the plate is read afterwards in the pictures of the drive, and the entry says whether it is confirmed"""
    FOB = dict(Access.FOB, car=True)

    def setUp(self):
        self.d, self.c = Access.make(self, "plate", [self.FOB])
        self.cam = self.d.cfg["cameras"][0]
        self.now = time.time()
        self.d.proofs.message(self.FOB["topic"], '{"is_online": 1, "timestamp": %d}' % self.now, True)

    def rows(self):
        return kz.read_json(kz.JOURNAL_FILE, []) or []

    def picture(self, ts, thing=(.4, .4, .2, .2), text=CARS[0]["plate"], conf=.95, x=900):
        self.d.on_film(self.c, {"type": "frame", "film": True, "ts": ts, "thing": thing, "size": [1920, 1080], "ms": 1,
                                "plates": [{"text": text, "conf": conf, "weakest": conf, "box": [x, 500, x + 100, 530], "region": ""}] if text else []})

    def test_confirm(self):
        self.d.tag_book(self.c, self.d.cfg["vehicles"][0], {"name": "Taster"}, "arrived", self.now - 5)
        self.d.annotate()
        self.assertNotIn("plate", self.rows()[0])
        self.picture(self.now - 20)
        self.d.annotate()
        self.assertNotIn("plate", self.rows()[0])                                          # one picture alone proves nothing
        self.picture(self.now - 19, conf=.6)
        self.picture(self.now - 19, text="ZZ999ZZ")
        self.assertEqual(self.c.read, {})
        self.picture(self.now - 18)
        self.d.annotate()
        self.assertEqual((len(self.rows()), self.rows()[0]["plate"], self.rows()[0]["how"]), (1, True, "tag"))
        self.assertNotIn("ZZ999ZZ", open(kz.JOURNAL_FILE, encoding="utf-8").read())
        self.assertEqual(self.c.vals["open_1"], 0)                                          # never opens a gate alone

    def test_parked(self):
        """it only stands there while somebody else drives"""
        self.c.presence[1] = {"present": 1, "pos": [950 / 1920.0, 515 / 1080.0], "since": 1}
        for i in range(4):
            self.picture(self.now - 10 + i)
        self.assertEqual(self.c.read, {})

    def test_direction(self):
        z = {"x": .8, "y": .4, "w": .2, "h": .4}
        cam = dict(self.cam, zone=z)
        for i in range(8):
            self.picture(self.now - 10 + i, (.1 + .08 * i, .4, .2, .2), "")
        self.assertEqual(self.d.heading(self.c, cam, self.now - 6), ("near", "Garage"))
        self.assertEqual(self.d.heading(self.c, dict(cam, zone=dict(z, x=0)), self.now - 6), ("away", "Garage"))
        self.assertEqual(self.d.heading(self.c, cam, self.now - 500), ("", ""))
        road = [[.9, .9], [1, .9], [1, 1], [.9, 1]]
        self.assertEqual(self.d.heading(self.c, dict(cam, ground=road), self.now - 6), ("", ""))      # only on the road

    def test_missed(self):
        """neither fob nor recognition have noticed it: plate, direction and door together are enough, the plate without the door is not"""
        self.cam.update(zone={"x": .8, "y": .4, "w": .2, "h": .4}, watch=[{"kind": "state", "topic": "tor/contact", "value": "1"}])
        with mock.patch.object(kz, "has_contact", lambda cam: True):
            for gates, want in (([], []), ([self.now - 40], ["arrived"])):
                self.c.presence[1], self.c.read, self.c.reads, self.c.gates = {"present": 0, "since": 1}, {}, [], gates
                for i in range(6):
                    self.picture(self.now - 60 + i, (.1 + .1 * i, .4, .2, .2))
                self.c.film_due = [(0,) + x[1:] for x in self.c.film_due]
                self.d.film_check()
                self.assertEqual([(e["event"], e.get("how")) for e in self.rows()], [(w, "plate") for w in want])
        self.assertEqual((self.rows()[0]["plate"], self.rows()[0]["way"], "by" in self.rows()[0]), (True, "near", False))

    def test_light(self):
        """less light, less detail: every light has its own usual sharpness"""
        for _ in range(kz.SHARP_MIN):
            self.d.on_sharp(self.c, {"value": 258, "night": True, "light": "n2"})
        for _ in range(kz.SHARP_TIMES + 1):
            self.d.on_sharp(self.c, {"value": 112, "night": True, "light": "n0"})
        self.assertFalse(self.c.focus["bad"])
        for _ in range(kz.SHARP_TIMES):
            self.d.on_sharp(self.c, {"value": 112, "night": True, "light": "n2"})
        self.assertTrue(self.c.focus["bad"])


class History(unittest.TestCase):
    """only what drives gets an entry"""
    def setUp(self):
        if os.path.exists(kz.EVENTS_FILE):
            os.remove(kz.EVENTS_FILE)
        self.d, self.c = Access.make(self, "plate", [])

    def scan(self, xs, text=CARS[0]["plate"], source="HTTP"):
        def call(req, timeout, on_frame=None):
            for n, x in enumerate(xs):
                on_frame({"type": "frame", "n": n + 1, "ms": 1, "size": [1920, 1080], "full": True, "final": n == len(xs) - 1, "view": list(range(576)),
                          "plates": [{"text": text, "conf": .97, "weakest": .9, "box": [x, 500, x + 100, 530], "region": ""}]})
            return {"ok": True, "foreign": 0}
        with mock.patch.object(self.d.worker, "call", call), mock.patch.object(self.d, "watch_flash", lambda *a, **k: None):
            self.d.scan("einfahrt", source)
        return [(e["id"], e.get("event"), e["conf"]) for e in self.d.events]

    def test_own(self):
        n = self.c.vals["counter"]
        self.assertEqual(self.scan([900] * 3), [])                                          # stands there when it is seen for the first time
        self.assertEqual((self.c.vals["counter"], self.c.vals["vehicle_1"]), (n + 1, 1))    # the Miniserver is told as before
        self.assertEqual(self.scan([900] * 3), [])
        self.assertEqual(self.scan([900, 1000, 1200, 1200]), [(1, "moved", 97)])
        self.assertEqual(self.scan([1200, 1300, 1400, 1400]), [(1, "moved", 97)])           # the same drive
        self.d.events[0]["ts"] -= 1000
        self.assertEqual(len(self.scan([500] * 3)), 2)                                      # stands somewhere else now

    def test_foreign(self):
        self.assertEqual(self.scan([900] * 3, "ZZ999ZZ", "Start"), [])
        self.assertEqual(self.scan([900] * 3, "ZZ999ZZ"), [])
        n = self.c.vals["counter"]
        self.assertEqual(self.scan([300, 400, 500], "ZZ999ZZ"), [(0, None, 97)])
        self.assertEqual(self.scan([500] * 3, "ZZ999ZZ"), [(0, None, 97)])
        self.assertEqual(self.c.vals["counter"], n + 2)

    def test_order(self):
        """a drive that is entered later stands where it belongs"""
        now = time.time()
        self.d.drove(self.c, 1, .9, now)
        self.d.drove(self.c, 2, .9, now - 500)
        self.d.drove(self.c, 2, .9, now + 5)
        self.assertEqual([e["id"] for e in kz.read_json(kz.EVENTS_FILE)], [2, 1, 2])


class Site(unittest.TestCase):
    """test of the headlight flash with the page on the phone: each try is explained, the place is remembered for each kind of light"""
    FOB = {"name": "Enyaq", "topic": "presence/aggregated/discovery/AA", "field": "is_online", "value": "1", "kind": "state"}

    def setUp(self):
        if os.path.exists(kz.FLASH_FILE):
            os.remove(kz.FLASH_FILE)
        self.addCleanup(lambda: os.path.exists(kz.FLASH_FILE) and os.remove(kz.FLASH_FILE))
        self.d, self.c = Access.make(self, "any", [self.FOB])
        self.made, self.photos, me = [], [], self
        self.d.cfg["pictures"] = {"days": 7}
        live = os.path.join(kz.RAMDIR, "live_einfahrt.jpg")

        def shot(req, *a):
            self.photos.append(req["out"])
            shutil.copyfile(req["file"], req["out"])
            return {"ok": True}

        class Now:                                             # no second thread in the test
            def __init__(self, target, args=(), daemon=None): self.go = lambda: target(*args)
            def start(self): self.go()

        class Watcher:
            def __init__(self, cam, seconds, out, on_event, flash=True, folder="", places=(), road=False, more=None):
                with open(live, "wb") as f:
                    f.write(b"x")
                self.on = True; me.made.append(dict(more, road=road, seconds=seconds))
            def alive(self): return self.on
            def longer(self, s, flash=False): pass
            def tell(self, **kw): pass
            def stop(self): self.on = False
        for x in (mock.patch.object(kz, "Watcher", Watcher), mock.patch.object(self.d.worker, "installed", lambda: True), mock.patch.object(kz.tune, "colour", lambda ts: "day"),
                  mock.patch.object(self.d.worker, "call", shot), mock.patch.object(kz.threading, "Thread", Now)):
            x.start()
            self.addCleanup(x.stop)

    def light(self, **kw):
        self.d.flash_event(self.c, self.c.flash, dict({"type": "flash", "ts": time.time(), "n": 2, "grey": False, "pos": [.5, .5], "rise": 90, "dark": .2, "car": False, "road": False}, **kw))
        return self.c.flash["tries"][-1]

    def plate(self, x=.5):
        self.d.plate_seen(self.c, 1, types.SimpleNamespace(last=(x, .5), width=.05))

    def test_tries(self):
        self.d.flash_site("einfahrt", "1 open")
        self.assertEqual((self.made[-1]["seconds"], self.made[-1]["road"], self.made[-1]["dark"]), (kz.FLASH_SITE_S, True, .9))
        self.assertIn("live_", self.made[-1]["live"])
        self.d.on_value(self.FOB["topic"], '{"is_online": 1}', False)
        t = self.light()
        self.assertEqual((t["bright"], t["place"], t["plate"], t["ok"]), (True, False, False, False))          # nobody knows whose light it is
        self.plate()                                                                        # read a moment after the flash
        self.assertEqual((t["place"], t["allowed"], t["ok"]), (True, True, True))
        s = self.d.flash_state("einfahrt")
        self.assertEqual((s["spots"]["1 open"]["day"]["pos"], s["spots"]["1 open"]["day"]["plate"]), ([.5, .5], [.5, .5, .05]))
        self.assertEqual((s["lights"]["day"]["best"], s["lights"]["dark"]["best"]), ({"need": 67, "gap": 45}, None))
        t = self.light(rise=33, weak=True, need=45, grey=True)
        self.assertEqual((t["light"], t["bright"], t["ok"]), ("dark", False, False))
        self.assertFalse(self.light(road=True)["place"])
        self.assertEqual([self.c.vals.get(k, 0) for k in ("open", "close")], [0, 0])        # a test never moves the door
        self.assertEqual([e for e in kz.read_json(kz.JOURNAL_FILE, []) or [] if e["event"] == "flash"], [])
        name = os.path.join(kz.SPOT_DIR, "einfahrt_1_open_day.jpg")                         # a picture of how the car stood
        self.assertEqual(self.photos, [name])
        self.assertTrue(s["spots"]["1 open"]["day"]["pic"])
        self.d.flash_all = None                                                             # after a restart
        self.assertIn("1 open", self.d.flash_state("einfahrt")["spots"])
        self.d.flash_set("einfahrt", False, "1 open")
        self.assertEqual(self.d.flash_state("einfahrt")["spots"], {})
        self.assertFalse(os.path.exists(name))

    def test_stop(self):
        self.d.flash_site("einfahrt", "1 close")
        me = self.c.flash
        self.d.flash_stop("einfahrt")
        self.d.flash_event(self.c, me, {"type": "end", "error": "Videoauswertung abgebrochen", "fps": 0})
        self.assertEqual((self.c.flash["running"], self.c.flash["error"], self.c.watcher.alive()), (False, "", False))
        for bad in ("1", "9 open", "x open", "1 open; rm"):
            n = len(self.made)
            self.d.flash_site("einfahrt", bad)
            self.assertEqual(len(self.made), n)

    def test_values(self):
        """own values for one kind of light count in everyday life, too"""
        self.d.flash_set("einfahrt", True, "day need=95,gap=10")
        self.assertEqual(self.d.flash_state("einfahrt")["lights"]["day"]["now"], {"need": 95, "gap": 20})
        self.assertEqual(self.d.flash_loosest("einfahrt"), {"strong": 45, "dark": .7})
        me = self.c.flash = {"hits": []}
        flash = {"type": "flash", "ts": time.time(), "n": 2, "grey": False, "pos": [.5, .5], "rise": 90, "dark": .1, "car": True}
        self.d.flash_event(self.c, me, flash)
        self.assertEqual(me["hits"], [])
        self.d.flash_event(self.c, me, dict(flash, grey=True))                              # in the dark the usual values count
        self.assertEqual(len(me["hits"]), 1)
        self.d.flash_event(self.c, me, dict(flash, rise=99, dark=.3))
        self.assertEqual(len(me["hits"]), 1)
        self.d.flash_set("einfahrt", True, "day")
        self.assertFalse(self.d.flash_state("einfahrt")["lights"]["day"]["own"])


class Why(unittest.TestCase):
    """why the door does not move: many lights at different places, wrong place, leaving; and what is kept of lights that did not count"""
    FOB = Site.FOB
    # 2027-01-01 from 01:41:25, something small in front of the lens in the grey night picture: seconds, place
    NIGHT = ((0, .657, .471), (8, .892, .277), (42, .508, .877), (51, .358, .777), (99, .299, .693), (108, .434, .564), (120, .257, .914), (131, .881, .335))

    def setUp(self):
        Site.setUp(self)
        self.now, self.told, self.said = time.time(), [], []
        for x in (mock.patch.object(kz.time, "time", lambda: self.now), mock.patch.object(kz, "notify", lambda t, *a: self.told.append(t))):
            x.start()
            self.addCleanup(x.stop)
        for folder in (kz.SEEN_DIR, kz.HIT_DIR):
            shutil.rmtree(folder, ignore_errors=True)
        with open(os.path.join(kz.RAMDIR, "flash_einfahrt.jpg"), "wb") as f:
            f.write(b"x")
        self.d.speak = lambda *a: a[0] == "blocked" and self.said.append(a[:3])
        self.c.flash = {"hits": []}
        self.a = self.d.cfg["vehicles"][0]["access"]

    def flash(self, pos=(.5, .5), plate=True, **kw):
        if plate:
            self.c.near[1] = self.now
        self.d.flash_event(self.c, self.c.flash, dict({"type": "flash", "ts": self.now, "n": 2, "grey": True, "pos": list(pos), "rise": 99, "dark": .1, "car": True}, **kw))
        return self.c.vals["flash_why"], self.c.vals.get("open", 0)

    def fob(self):
        for near in (0, 1):
            self.d.on_value(self.FOB["topic"], '{"is_online": %d}' % near, False)
            self.d.proof_state(self.d.cfg["vehicles"][0])                                   # the service looks every two seconds
            self.now += 300 * (1 - near)

    def test_flurry(self):
        self.fob()
        start = self.now
        for s, x, y in self.NIGHT:
            self.now = start + s
            self.flash((x, y), plate=False)
        self.assertEqual((len(self.told), self.c.locked > self.now), (1, True))
        self.assertEqual(self.flash(), (15, 0))                                             # even with plate and fob
        self.assertIn("Gesperrt", self.c.texts["flash_text"])
        self.assertEqual(self.said[-1], ("blocked", "Enyaq", kz.WHY["flurry"][1]))
        self.now += kz.FLURRY_LOCK_S + 1
        self.c.presence[1] = {"present": 1, "since": self.now - 5}
        self.fob()
        self.assertEqual(self.flash(), (1, 1))
        self.now += 11
        self.d.release(self.c)
        self.assertEqual(self.c.vals["flash_why"], 0)

    def test_same_place(self):
        """somebody who tries again and again in the same place is not locked out"""
        self.fob()
        for i in range(8):
            self.now += 5
            self.flash((.5 + i * .01, .5))
        self.assertEqual((self.c.locked, self.told), (0, []))

    def test_place(self):
        self.fob()
        self.a["spot"] = True
        self.assertEqual(self.flash(), (13, 0))
        self.d.flash_data("einfahrt")["spots"] = {"1 open": {"day": {"ts": 1, "pos": [.5, .5], "plate": None, "rise": 90, "dark": .1}}}
        self.assertEqual(self.flash((.8, .3)), (12, 0))
        self.assertEqual(self.flash((.55, .52)), (1, 1))
        row = kz.read_json(kz.JOURNAL_FILE)
        self.assertEqual([(e["sent"], e.get("why")) for e in row], [(True, None), (False, kz.WHY["place"][1]), (False, kz.WHY["unknown_place"][1])])

    def test_reasons(self):
        self.assertEqual(self.flash(), (11, 0))                                             # no proof
        self.c.presence[1] = {"present": 1, "since": self.now - 9000}
        self.d.proofs.check = lambda p, now=None: (True, "")
        self.assertEqual(self.flash(), (14, 0))                                             # drives away
        self.c.presence[1] = {"present": 0, "since": self.now - 9000}
        self.a["output"] = False
        self.said.clear()
        self.assertEqual((self.flash(), self.said), ((16, 0), []))
        self.a["output"] = True
        self.assertEqual(self.flash(), (1, 1))
        self.assertEqual(self.flash()[0], 17)

    def test_seen(self):
        """a light without an own car is kept with its picture for three days; only with a fob that has just come it is told"""
        self.flash(plate=False)
        self.flash((.52, .5), plate=False, car=False)
        self.now += kz.FLASH_S + 1
        self.d.match_flash(self.c)
        self.assertEqual((self.c.vals["flash_why"], self.said), (0, []))
        self.fob()
        self.flash(plate=False)
        self.now += kz.FLASH_S + 1
        self.d.match_flash(self.c)
        self.assertEqual((self.c.vals["flash_why"], self.said), (10, [("blocked", "Enyaq", "Kennzeichen fehlt")]))
        while not self.d.photo_q.empty():
            self.d.seen_photo(*self.d.photo_q.get())
        rows = self.d.flash_state("einfahrt")["seen"]
        self.assertEqual([(r["why"], r["pic"]) for r in rows], [("Enyaq: Kennzeichen fehlt", 1), ("Kein Auto an dieser Stelle", 1), ("Kein eigenes Auto", 1)])
        self.assertEqual((len(os.listdir(kz.SEEN_DIR)), os.listdir(kz.HIT_DIR)), (3, []))
        self.now += kz.SEEN_S
        self.d.seen_tidy()
        self.assertEqual((os.listdir(kz.SEEN_DIR), self.d.flash_state("einfahrt")["seen"]), ([], []))
        self.d.cfg["pictures"]["days"] = 0                                                  # the user wants no pictures
        self.assertEqual(self.d.hit_file(self.c), "")


class Coming(unittest.TestCase):
    """headlight flash without the camera having read the plate, pictures for entries made by the fob, light instead of a turned camera"""
    FOB = {"name": "Enyaq", "topic": "presence/aggregated/discovery/AA", "field": "is_online", "value": "1", "kind": "state"}
    T = 1800000000

    def setUp(self):
        self.now = self.T
        p = mock.patch.object(kz.time, "time", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)
        self.d, self.c = Access.make(self, "plate", [self.FOB])
        self.d.begun = self.T - 1
        self.asked, me = [], self

        class Watcher:
            def __init__(self, cam, seconds, out, on_event, flash=True, folder="", places=(), road=False, more=None): self.on = True; me.asked.append(("new", seconds))
            def alive(self): return self.on
            def longer(self, s, flash=False): me.asked.append(("longer", s) + (("flash",) if flash else ()))
            def stop(self): self.on = False
        for x in (mock.patch.object(kz, "Watcher", Watcher), mock.patch.object(self.d.worker, "installed", lambda: True)):
            x.start()
            self.addCleanup(x.stop)

    def fob(self, t, near):
        self.now = self.T + t
        self.d.on_value(self.FOB["topic"], '{"is_online": %d}' % near, False)
        self.d.flash_check()

    def light(self, t):
        self.now = self.T + t
        self.d.flash_event(self.c, self.c.flash, {"type": "flash", "ts": self.now, "n": 2, "grey": False, "pos": [.5, .5], "rise": 99, "car": True})
        return [(e["plate"], e["sent"]) for e in kz.read_json(kz.JOURNAL_FILE, []) or [] if e["event"] == "flash"]

    def test_fob(self):
        self.fob(0, 1)
        self.assertEqual(self.asked, [])                                                    # it was here before the service: says nothing
        self.fob(10, 0)
        self.fob(100, 1)
        self.assertEqual(self.asked, [])                                                    # only a gap in the radio signal
        self.fob(200, 0)
        self.fob(500, 1)
        self.d.flash_check()
        self.assertEqual(self.asked, [("new", kz.COMING_S)])                                # looked for at once, only one time
        self.assertEqual(self.light(520), [(False, True)])
        self.assertEqual(self.c.vals["open_1"], 1)

    def test_locked(self):
        """the car is through the door: blinking when it is locked must not open again"""
        self.fob(1, 0)
        self.fob(500, 1)
        self.c.gates = [self.T + 510]
        self.assertEqual(self.light(560), [])
        self.c.near[1] = self.now                                                           # with its plate it is a new drive
        self.assertEqual(self.light(561), [(True, True)])

    def test_lights(self):
        """any movement: only pictures of the drive. The flash is looked for as soon as somebody comes, also in the running video"""
        cam = self.d.cfg["cameras"][0]
        self.d.worker.call = lambda *a: {"ok": True}
        self.d.film_on = lambda cam: True
        self.c.presence[1] = {"present": 1}
        self.d.scan(cam["id"], "ONVIF (Bewegung)")
        self.assertEqual((len(self.asked), self.asked[0][0], self.c.flash["lights"]), (1, "new", False))
        self.fob(1, 0)
        self.fob(500, 1)
        self.assertEqual((self.asked[1:], self.c.flash["lights"]), ([("longer", kz.COMING_S, "flash")], True))
        self.d.scan(cam["id"], "Bewegung im Bild")
        self.assertEqual((self.asked[-1][0], len(self.asked[-1]), self.c.flash["lights"]), ("longer", 2, True))

    def test_early(self):
        """the flash was a little earlier than the message of the fob"""
        self.fob(1, 0)
        self.c.flash = {"hits": []}
        self.assertEqual(self.light(490), [])
        self.fob(500, 1)
        self.assertEqual([e["sent"] for e in kz.read_json(kz.JOURNAL_FILE)], [True])

    def test_motion(self):
        cam = self.d.cfg["cameras"][0]
        self.d.worker.call = lambda *a: {"ok": True}
        run = lambda source: (self.asked.clear(), self.d.scan(cam["id"], source), list(self.asked))[2]  # noqa: E731
        self.assertEqual(run("ONVIF (Bewegung)"), [])                                       # nobody expected
        self.c.presence[1] = {"present": 1}
        self.assertEqual(run("ONVIF (Bewegung)"), [])
        self.c.presence[1] = {"present": 0}
        self.assertEqual([run("Nachkontrolle"), run("Start")], [[], []])
        self.assertEqual([len(run("ONVIF (Bewegung)")), run("Bewegung im Bild")[0][0]], [1, "longer"])
        self.c.watcher.on = False
        self.c.flash.update(error="Videostrom laesst sich nicht oeffnen", ts=self.now)
        self.assertEqual(run("ONVIF (Bewegung)"), [])                                       # does not lock the user by trying again and again
        self.now += 601
        self.assertEqual(run("ONVIF (Bewegung)")[0][0], "new")

    def test_picture(self):
        """arrival noticed only by the fob: a picture is asked for until the recognition that shows the car is over"""
        self.d.cfg["pictures"]["days"] = 3
        answers = [{"ok": False, "error": "x"}, {"ok": True}]
        calls = []
        self.d.worker.call = lambda req, *a: calls.append(req) or answers.pop(0)
        self.d.tag_book(self.c, self.d.cfg["vehicles"][0], self.FOB, "arrived", self.now - 30)
        self.d.take_shots(self.c)
        self.assertEqual(len(calls), 0)
        for t in (50, 55, 80, 85):
            self.now = self.T + t
            self.d.take_shots(self.c)
        self.assertEqual((len(calls), calls[0]["near"][0], calls[0]["camera"]["id"], calls[0]["what"], self.d.shots), (2, self.T - 150, "einfahrt", None, []))
        self.assertTrue(kz.read_json(kz.JOURNAL_FILE)[0]["pic"])

    def test_no_picture(self):
        self.d.cfg["pictures"]["days"] = 3
        n = []
        self.d.worker.call = lambda req, *a: n.append(1) or {"ok": False, "error": "Kein Bild"}
        self.d.tag_book(self.c, self.d.cfg["vehicles"][0], self.FOB, "left", self.now - 30)
        for t in range(0, 400, 5):
            self.now = self.T + t
            self.d.take_shots(self.c)
        self.assertEqual((self.d.shots, len(n) < 9), ([], True))
        self.d.cfg["pictures"]["days"] = 0
        self.d.tag_book(self.c, self.d.cfg["vehicles"][0], self.FOB, "arrived", self.now)
        self.assertEqual(self.d.shots, [])

    def test_only_light(self):
        """the floodlight goes out: the picture looks different, but the parked car stands at the same place"""
        self.d.cfg["cameras"][0]["focus"] = {"auto": True, "watch": True}
        self.c.presence[2] = {"present": 1, "pos": [.5, .5], "width": .04, "view": list(range(576))}
        jobs = lambda: [self.d.jobs.get()[1] for _ in range(self.d.jobs.qsize())]  # noqa: E731
        plate = self.d.cfg["vehicles"][1]["plate"].replace("-", "")
        self.d.on_turned(self.c)
        self.assertEqual((jobs(), bool(self.c.recheck)), ([], True))

        def with_plate(x):
            def call(req, timeout, on_frame=None):
                for final in (False, False, True):
                    on_frame({"plates": [{"text": plate, "conf": .97, "weakest": .9, "box": [x, 700, x + 100, 740]}] if x else [], "size": [2560, 1440], "ms": 1, "final": final, "view": list(range(576))})
                return {"ok": True}
            self.d.worker.call = call
            self.now += 5
            self.d.scan("einfahrt", "Nachkontrolle")
        with_plate(1230)
        self.assertEqual((jobs(), self.c.turn), ([], 0))
        self.d.on_turned(self.c)
        with_plate(0)                                                                       # not at its place any more: the camera has turned
        self.assertEqual((jobs(), self.c.turn), (["Scharfstellen"], 0))


class Adapters(unittest.TestCase):
    """plugins Wo ist? and Shelly Manager"""
    T = 1800000000

    def setUp(self):
        for d in (kz.CFGDIR, kz.DATADIR, kz.LOGDIR, kz.RAMDIR):
            os.makedirs(d, exist_ok=True)
        for f in (kz.JOURNAL_FILE, kz.PRESENCE_FILE, kz.WRONG_FILE):
            if os.path.exists(f):
                os.remove(f)
        zone = {"x": .7, "y": .1, "w": .3, "h": .4}
        self.conf = {"cameras": [{"id": "einfahrt", "url": "http://x/", "zone": zone, "watch": [{"name": "Tor", "topic": "shelly/ble_tor/window", "field": "", "value": "1", "kind": "state"}]}],
                     "vehicles": [{"id": 1, "name": "Rot", "plate": "RI-123AB", "enabled": True}, {"id": 2, "name": "Blau", "plate": "RI-456CD", "enabled": True}],
                     "mqtt": {"enabled": False}, "waste": {"enabled": False}, "woist": {"enabled": True, "drivers": [{"id": 1, "who": ["max"]}, {"id": 2, "who": ["anna"]}]},
                     "shelly": {"enabled": True, "start": [{"topic": "shelly/ble_melder/motion", "name": "Melder"}]}}
        self.notes = []
        kz.notify = lambda text, error=False: self.notes.append(text)
        self.now = self.T
        p = mock.patch.object(kz.time, "time", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)
        self.start()

    def start(self, **more):
        kz.write_json(kz.CFG_FILE, dict(self.conf, **more))
        self.d = kz.Daemon()
        self.d.apply_config()
        self.c = self.d.cams["einfahrt"]
        self.said = []
        self.d.speak = lambda *a: self.said.append(a[:2])

    def at(self, t, topic=None, value=None, kept=False):
        self.now = self.T + t
        if topic:
            self.d.on_value(topic, str(value), kept)

    def settle(self):
        """the triggered recognition is over"""
        self.d.pending.clear()
        self.d.person_check()

    def events(self):
        return [(e["vehicle"], e["event"], e["ts"] - self.T, e["how"]) for e in kz.read_json(kz.JOURNAL_FILE, []) or []]

    def test_off(self):
        self.assertEqual((kz.DEFAULTS["woist"]["enabled"], kz.DEFAULTS["shelly"]["enabled"]), (False, False))
        self.start(woist={"enabled": False, "drivers": [{"id": 1, "who": ["max"]}]}, shelly={"enabled": False, "start": self.conf["shelly"]["start"]})
        self.assertEqual((kz.adapters.person_topics(self.d.cfg["woist"]), kz.adapters.starts(self.d.cfg["shelly"]), self.d.shelly_devices()), (set(), {}, {}))
        for v in (1, 0):
            self.at(v, "woist/presence/max", v)
            self.at(v, "shelly/ble_melder/motion", 1 - v)
        self.assertEqual((self.d.jobs.qsize(), self.d.moves, self.d.on_way(), self.d.adapter_state()), (0, [], {}, {}))

    def test_missed_departure(self):
        self.c.presence[1] = {"present": 1, "hidden": True, "since": 1}
        self.at(0, "woist/presence/max", 1, True)
        self.at(100, "shelly/ble_tor/window", 0, True)
        self.at(200, "shelly/ble_tor/window", 1)
        self.at(260, "shelly/ble_tor/window", 0)
        self.at(1500, "woist/presence/max", 0)
        self.assertGreater(self.d.jobs.qsize(), 0)                                          # the camera looks first
        self.settle()
        self.assertEqual(self.events(), [])
        self.at(1570)
        self.settle()
        self.assertEqual(self.events(), [("Rot", "left", 260, "person")])
        self.assertEqual((self.c.vals["present_1"], self.c.vals["left_1"], self.said), (0, 0, []))       # too late for an impulse or an announcement
        self.settle()
        self.assertEqual(len(self.events()), 1)
        # and home again: the door opens only after the telephone is at home
        self.at(9000, "woist/presence/max", 1)
        self.at(9060, "shelly/ble_tor/window", 1)
        self.at(9120, "shelly/ble_tor/window", 0)
        self.settle()
        self.assertEqual(len(self.events()), 1)
        self.at(9190)
        self.settle()
        self.assertEqual(self.events()[0], ("Rot", "arrived", 9120, "person"))
        self.assertEqual((self.c.vals["present_1"], self.c.vals["arrived_1"], self.c.presence[1]["hidden"], self.said), (1, 1, True, [("arrived", "Rot")]))

    def test_missed_rules(self):
        """in doubt nothing is entered"""
        car = {"id": 1, "present": 1, "hidden": True, "garaged": True, "since": 0, "tag": None}
        m = lambda event="left", cars=(car,), gates=(9000, 9060), drives=(), at=10000: kz.adapters.missed(event, at, list(cars), list(gates), list(drives))[0]  # noqa: E731
        self.assertEqual(m(), 1)
        self.assertEqual(m(gates=()), 0)
        self.assertEqual(m(gates=(9000, 9060, 9500)), 0)                                     # two movements
        self.assertEqual(m(gates=(9000, 9060, 9500), drives=(9550,)), 1)                     # another car explains the second one
        self.assertEqual(m(drives=(9100,)), 0)
        self.assertEqual(m(at=9000 + 78 * 60), 0)                                            # too long ago
        self.assertEqual(m(cars=(car, dict(car, id=2))), 0)                                  # two cars
        self.assertEqual(m(cars=(dict(car, hidden=False),)), 0)                              # stands in the picture: the camera knows better
        self.assertEqual(m(cars=(car, dict(car, id=2, present=0, since=9100))), 0)           # went with the other one, already recognised
        self.assertEqual((m(cars=(dict(car, tag=True),)), m(cars=(dict(car, tag=False),))), (0, 1))
        away = dict(car, present=0, hidden=False)
        self.assertEqual((m("arrived", (away,)), m("arrived", (dict(away, garaged=False),)), m("arrived", (dict(away, tag=False),))), (1, 0, 0))

    def test_not_booked(self):
        self.start(woist=dict(self.conf["woist"], book=False))
        self.c.presence[1] = {"present": 1, "hidden": True, "since": 1}
        self.c.gates = [self.T + 200]
        self.at(0, "woist/presence/max", 1, True)
        self.at(500, "woist/presence/max", 0)
        self.at(600)
        self.settle()
        self.assertEqual((self.events(), self.d.moves), ([], []))

    def test_retained(self):
        """what the broker has kept, the stop of the other plugin and strange values are no news"""
        for v, kept in ((1, True), (0, True), (1, True), ("", False), (0, False), ("nan", False), ("1e999", False)):
            self.at(1, "woist/presence/max", v, kept)
        self.at(2, "woist/presence/fremd", 1)
        self.at(2, "woist/presence/fremd", 0)
        self.at(2, "woist/presence/max/zone1/left", 1)
        self.at(2, "woist/anything", 1)
        self.assertEqual((self.d.moves, self.d.jobs.qsize()), ([], 0))

    def test_on_way(self):
        self.at(0, "woist/presence/max", 0, True)
        self.assertEqual(self.d.on_way(), {})
        self.at(0, "woist/presence/max/coming", 1)
        self.assertEqual(self.d.on_way(), {1: 60})                                           # older version without a time
        for eta, want in ((12, {1: 12}), (999, {}), (4, {1: 4})):
            self.at(1, "woist/presence/max/eta", eta)
            self.assertEqual(self.d.on_way(), want)
        c = self.c
        c.idle, c.done, c.look = 9, self.now, {"ok": True}
        self.d.alarm("einfahrt", "Bewegung")
        self.assertEqual((c.late, self.d.jobs.qsize()), (0, 1))                              # no pause while somebody comes round the corner
        self.d.pending.clear()
        self.at(1, "woist/service/online", 0)
        self.assertEqual(self.d.on_way(), {})
        self.d.alarm("einfahrt", "Bewegung")
        self.assertEqual((c.late > 0, self.d.jobs.qsize()), (True, 1))
        self.at(2, "woist/service/online", 1)
        self.at(3000)
        self.assertEqual(self.d.on_way(), {})                                                # nothing heard any more
        self.at(3001, "woist/presence/max", 1)
        self.assertEqual(self.d.on_way(), {1: 0})
        self.at(3700)
        self.assertEqual(self.d.on_way(), {})

    def test_soft(self):
        """two bad readings are enough for the car that is expected, but never for one that only stands there"""
        def soft(moved, present=0):
            t = kz.presence.Track((.3, .8), .05)
            t.add((.5, .5) if moved else (.3, .8), .05)
            self.c.presence[1] = {"present": present}
            return self.d.likely(self.c, self.d.cfg["cameras"][0], {1: {"exact": 0, "like": 2, "conf": .9, "track": t}}, set(), False, mock.Mock(weak=0))
        self.assertEqual(soft(True), set())
        self.at(0, "woist/presence/max", 0, True)
        self.at(0, "woist/presence/max/eta", 3)
        self.assertEqual((soft(True), soft(False), soft(True, 1)), ({1}, set(), set()))

    def test_shelly(self):
        cam = self.d.cfg["cameras"][0]
        self.assertEqual(self.d.shelly_devices(), {"ble_tor": True, "ble_melder": False})
        for v, kept, n in ((1, True, 0), (0, False, 0), (1, False, 1), (1, False, 1), (0, False, 1), (1, False, 2)):
            self.at(1, "shelly/ble_melder/motion", v, kept)
            self.d.pending.clear()
            self.assertEqual(self.d.jobs.qsize(), n)
        self.assertFalse(self.d.door_open(cam))
        self.at(2, "shelly/ble_tor/window", 1, True)
        self.assertTrue(self.d.door_open(cam))
        self.at(3, "shelly/ble_tor/window", 0)
        self.assertFalse(self.d.door_open(cam))
        self.at(4, "shelly/ble_tor/battery", 95)
        self.d.shelly_check()
        self.assertEqual(self.notes, [])
        self.at(5, "shelly/ble_tor/battery", 12)
        self.d.shelly_check()
        self.d.shelly_check()
        self.assertEqual((len(self.notes), "„tor“: Batterie nur noch 12 %" in self.notes[0], "Fahrten" in self.notes[0]), (1, True, True))
        self.at(6, "shelly/ble_tor/battery", 100)
        self.d.shelly_check()
        self.at(7 + 25 * 3600)
        self.d.shelly_check()
        self.assertEqual((len(self.notes), "nichts empfangen" in self.notes[-1]), (2, True))          # the motion sensor may be silent
        self.assertEqual([x["door"] for x in self.d.adapter_state()["shelly"]], [False, True])

    def test_lists(self):
        a = kz.adapters
        m = {"woist/presence/anyone": "1", "woist/service/online": "1", "woist/presence/max": "1", "woist/presence/anna": "0", "woist/presence/max/eta": "999", "x/presence/anyone": "1", "x/presence/y": "1",
             "shelly/ble_melder/motion": "0", "shelly/cam_1/camerazone/200/motion": "0", "shelly/plug/switch/0/output": "0", "shelly/plug/switch/0/power": "1", "shelly/plug/switch/1/output": "0", "other/a/motion": "1"}
        self.assertEqual(a.persons_of(m), ("woist", ["anna", "max"]))
        self.assertEqual(a.persons_of({}), ("woist", []))
        self.assertEqual([x["name"] for x in a.starters(m, "shelly", {"plug": "Scheinwerfer"})], ["cam 1 Zone 200", "melder", "Scheinwerfer", "Scheinwerfer Ausgang 2"])
        self.assertEqual([a.device(t, "shelly") for t in ("shelly/ble_tor/window", "shelly/plugin", "shellies/x/y", "a/shelly/x/y")], ["ble_tor", "", "", ""])
        self.assertEqual(a.drivers({"drivers": [{"id": 1, "who": ["max", "../x", 5]}, {"id": "2", "who": ["a"]}, 7, {"id": 3, "who": []}]}), {1: ["max"]})


if __name__ == "__main__":
    unittest.main()
