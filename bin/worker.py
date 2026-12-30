#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Recognition worker: runs in the plugin's own virtual environment as a separate process with low priority.

One JSON request per line on stdin (so that camera passwords never appear in the process list), JSON answers on stdout:
  {"cmd": "ping"}                                                     -> {"type": "done", "ok": true, ...}
  {"cmd": "scan", "camera": {...}, "seconds": 12, "interval": 1}      -> {"type": "frame", ...} per picture, then "done"
  {"cmd": "stop"}            during a scan: finish early
  {"cmd": "shot", "what": vehicle id | "scene" | "end", "out": path}  -> picture of the last scan for the journal, foreign plates unreadable
  {"cmd": "sharp", "camera": {...}}                                   -> sharpness of the picture
  {"cmd": "picture", "camera": {...}, "out": path, "recognize": bool} -> one picture (JPEG, optionally with boxes)

ANALYZERS is the place where further recognitions (step 2: objects) are added.
"""
import base64
import json
import os
os.environ["ORT_DISABLE_TELEMETRY"] = "1"       # ONNX Runtime reports to Microsoft by default; must be set before it is loaded
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import film  # noqa: E402
import lettering
import plates as plate_rules  # noqa: E402
import presence

MAX_PICTURE = 20 * 1024 * 1024
OUT = None
_out_lock = threading.Lock()


class CameraError(Exception):
    pass


def answer(**kw):
    with _out_lock:
        OUT.write(json.dumps(kw, ensure_ascii=False) + "\n")
        OUT.flush()


# ------------------------------------------------------------------ geometry (no image library needed)

def in_roi(roi, box, w, h):
    """is the middle of a plate inside the drawn search area? roi_pixels only knows the rectangle around it"""
    x, y, rw, rh = roi_pixels(roi, w, h)
    mx, my = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    return x <= mx <= x + rw and y <= my <= y + rh and (not (roi or {}).get("poly") or presence.inside((mx / w, my / h), roi))


def roi_pixels(roi, w, h):
    """area as fractions {"x","y","w","h"} -> pixels; anything invalid = whole picture"""
    try:
        x, y, rw, rh = (min(1.0, max(0.0, float(roi[k]))) for k in ("x", "y", "w", "h"))
    except (TypeError, KeyError, ValueError):
        return 0, 0, w, h
    x0, y0 = int(x * w), int(y * h)
    x1, y1 = min(w, int(round((x + rw) * w))), min(h, int(round((y + rh) * h)))
    return (x0, y0, x1 - x0, y1 - y0) if x1 - x0 >= 32 and y1 - y0 >= 32 else (0, 0, w, h)


def _cuts(length, tile, overlap):
    if length <= tile * 1.15:
        return [(0, length)]
    n = 1
    while n * tile - (n - 1) * overlap < length:
        n += 1
    step = (length - tile) / float(n - 1)
    return [(int(round(i * step)), tile) for i in range(n)]


def tiles(w, h, tile=720, overlap=200):
    """overlapping parts, because the detector shrinks every part to 384 px and would lose small plates
    (measured with a plate of 95 px: detector 0.58 with parts of 960 px, 0.83 with 840 px, 0.87 with 720 px;
    840 px needs 8 parts for a 2560 x 1440 picture and 1.4 s, 720 px 15 parts and 2.5 s)"""
    return [(x, y, tw, th) for y, th in _cuts(h, tile, overlap) for x, tw in _cuts(w, tile, overlap)]


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return inter / float(small) if small > 0 else 0.0


def is_overlay(box, w, h):
    """camera name or clock written into the picture: they sit at the edge. A plate there is cut off and unreliable anyway."""
    x1, y1, x2, y2 = box
    middle = (y1 + y2) / 2.0
    return x1 <= 2 or y1 <= 2 or x2 >= w - 2 or y2 >= h - 2 or middle < 0.04 * h or middle > 0.96 * h


def merge_boxes(found):
    """the same plate in two overlapping parts counts once (the clearer reading wins)"""
    out = []
    for r in sorted(found, key=lambda r: -r["conf"]):
        if all(iou(r["box"], o["box"]) < 0.4 for o in out):
            out.append(r)
    return out


# ------------------------------------------------------------------ camera

def mask(text, cam):
    text = re.sub(r"//[^/@\s]+@", "//***@", str(text))
    for k in ("password",):
        pw = str(cam.get(k) or "")
        for p in {pw, urllib.parse.quote(pw, safe="")}:
            if len(p) >= 3:
                text = text.replace(p, "***")
    return text


class DigestOnce(urllib.request.HTTPDigestAuthHandler):
    """logs in with the challenge of the previous picture, otherwise every picture would need two requests"""
    known = None

    def get_authorization(self, req, chal):
        self.known = chal
        return super().get_authorization(req, chal)

    def http_request(self, req):
        if self.known:
            auth = super().get_authorization(req, self.known)
            if auth:
                req.add_unredirected_header(self.auth_header, "Digest " + auth)
        return req
    https_request = http_request


class BasicOnce(urllib.request.HTTPBasicAuthHandler):
    """the same for Basic, but only after the camera itself has asked for it, and only for its own address"""
    asked = False

    def retry_http_basic_auth(self, host, req, realm):
        self.asked = True
        return super().retry_http_basic_auth(host, req, realm)

    def http_request(self, req):
        user, pw = self.passwd.find_user_password(None, req.full_url) if self.asked else (None, None)
        if pw is not None:
            req.add_unredirected_header(self.auth_header, "Basic " + base64.b64encode(("%s:%s" % (user, pw)).encode()).decode())
        return req
    https_request = http_request


def cover(img, cam):
    """blackens the public areas the user has drawn, before anything else sees the picture. "hide_show": the user has confirmed that they stay
    visible, then they are only a border"""
    if cam.get("hide") and not cam.get("hide_show"):
        import cv2
        import numpy as np
        h, w = img.shape[:2]
        for area in cam["hide"]:
            cv2.fillPoly(img, [np.array([[int(round(x * w)), int(round(y * h))] for x, y in area], np.int32)], (0, 0, 0))
    return img


def own_ground(img, cam):
    """for measuring sharpness and contrast: always without the public area, so that the usual values stay valid"""
    return cover(img.copy(), dict(cam, hide_show=0)) if cam.get("hide_show") else img


def turned(cam, view):
    """the camera looks somewhere else than when the areas were drawn: they are at the wrong place now"""
    if cam.get("hide_ask"):                                    # new camera: the user has not said yet what is public
        return True
    if cam.get("hide_show"):                                   # nothing is hidden, so nothing can be uncovered by mistake
        return False
    views = cam.get("hide_views") or []
    return bool(cam.get("hide") and views) and view is not None and not any(presence.same_view(v, view) for v in views)


def at_place(expect, boxes, w, h):
    """a parked own car is read exactly where it was seen when the camera looked the right way ("fix": x, y, width of its plate)"""
    for e in expect or []:
        b, f = boxes.get(e["id"]), e.get("fix")
        if b and f:
            x, y, width = (b[0] + b[2]) / 2.0 / w, (b[1] + b[3]) / 2.0 / h, (b[2] - b[0]) / float(w)
            if abs(x - f[0]) <= 0.25 * f[2] and abs(y - f[1]) * h / w <= 0.25 * f[2] and abs(width - f[2]) <= 0.12 * f[2]:
                return True
    return False


class HttpCamera:
    view = None

    def __init__(self, cam):
        self.cam = cam
        self.url, user, pw = cam["url"], cam.get("user") or "", cam.get("password") or ""
        handlers = [urllib.request.ProxyHandler({})]
        if user:
            m = urllib.request.HTTPPasswordMgrWithDefaultRealm()
            m.add_password(None, self.url, user, pw)
            handlers += [DigestOnce(m), BasicOnce(m)]
        self.opener = urllib.request.build_opener(*handlers)

    def grab(self):
        return self.decode(self.fetch())

    def fetch(self):
        try:
            with self.opener.open(self.url, timeout=8) as r:
                data = r.read(MAX_PICTURE + 1)
        except urllib.error.HTTPError as e:
            raise CameraError("Benutzer oder Passwort der Kamera falsch" if e.code in (401, 403) else "Kamera antwortet mit HTTP %d" % e.code)
        except (OSError, ValueError) as e:
            if "digest" in str(e).lower() or "401" in str(e):
                raise CameraError("Benutzer oder Passwort der Kamera falsch")
            raise CameraError("Kamera nicht erreichbar: %s" % getattr(e, "reason", e))
        if len(data) > MAX_PICTURE:
            raise CameraError("Bild der Kamera ist zu groß")
        return data

    def decode(self, data):
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
        if img is None:
            raise CameraError("Die Kamera-Adresse liefert kein Bild (JPEG erwartet)")
        self.view = [int(v) for v in view_of(img)]            # of the uncovered picture: 32 x 18 grey values show no person
        return cover(img, self.cam)

    def close(self):
        pass


class Ahead:
    """fetches the next picture of a HTTP camera while the last one is still being read; grab() gives the newest"""

    def __init__(self, cam):
        self.cam, self.item, self.end = cam, None, False
        self.cond = threading.Condition()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        while not self.end:
            t = time.time()
            try:
                item = (self.cam.fetch(), None)
            except CameraError as e:
                item = (None, e)
            except Exception as e:                            # noqa: BLE001 - the scan must hear of it, not wait for ever
                item = (None, CameraError("Kamera nicht erreichbar: %s" % type(e).__name__))
            with self.cond:
                self.item = item
                self.cond.notify_all()
                self.cond.wait_for(lambda: self.end, max(0.0, (0.5 if item[1] else 0.15) - (time.time() - t)))

    def grab(self):
        with self.cond:
            if not self.cond.wait_for(lambda: self.item, 20):
                raise CameraError("Kamera antwortet nicht")
            (data, error), self.item = self.item, None
        if error:
            raise error
        img = self.cam.decode(data)
        self.view = self.cam.view
        return img

    def close(self):
        with self.cond:
            self.end = True
            self.cond.notify_all()
        self.cam.close()


class RtspCamera:
    """keeps only the newest picture, so that slow recognition never works on old ones. every=True: the caller takes each picture himself with next()"""

    def __init__(self, cam, every=False, rate=None):
        """rate: function that tells how many pictures a second next() needs. All are decoded, but turning them into pictures costs more than that"""
        import cv2
        u = urllib.parse.urlsplit(cam["url"])
        url = cam["url"]
        if cam.get("user") and "@" not in u.netloc:
            cred = "%s:%s@" % (urllib.parse.quote(cam["user"], safe=""), urllib.parse.quote(cam.get("password") or "", safe=""))
            url = urllib.parse.urlunsplit((u.scheme, cred + u.netloc, u.path, u.query, ""))
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp" + ("|analyzeduration;1500000" if every else "")      # a flash does not wait
        self.cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 8000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 8000] + ([cv2.CAP_PROP_N_THREADS, 2] if every else []))
        if not self.cap.isOpened():
            raise CameraError("Videostrom lässt sich nicht öffnen (Adresse, Benutzer oder Passwort prüfen)")
        self.frame, self.no, self.taken, self.end, self.cam, self.view = None, 0, 0, False, cam, None
        self.start_pos, self.rate, self.sent = None, rate, None
        self.cond = threading.Condition()
        self.thread = threading.Thread(target=self._read, daemon=True)
        if not every:
            self.thread.start()

    def next(self):
        """-> (time the picture was taken, picture) or None. The network delivers in bursts, the time stamps of the stream do not"""
        import cv2
        while True:
            if not self.cap.grab():
                return None
            now, pos = time.time(), self.cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            if self.start_pos is None or pos <= 0 or abs(self.start_pos + pos - now) > 3:
                self.start_pos = now - pos
            self.start_pos = min(self.start_pos, now - pos)
            t = self.start_pos + pos
            if not self.rate or self.sent is None or not 0 <= t - self.sent < 1.0 / self.rate() - 0.005:
                break
        self.sent = t
        ok, img = self.cap.retrieve()
        if not ok:
            return None
        if self.view is None:
            self.view = [int(v) for v in view_of(img)]
        return t, cover(img, self.cam)

    def _read(self):
        while not self.end:
            ok, img = self.cap.read()
            with self.cond:
                if not ok:
                    self.end = True
                else:
                    self.frame, self.no = img, self.no + 1
                self.cond.notify_all()

    def grab(self):
        with self.cond:
            self.cond.wait_for(lambda: self.end or self.no > self.taken, 9)
            if self.no <= self.taken:
                raise CameraError("Videostrom abgebrochen")
            self.taken, img = self.no, self.frame.copy()
        self.view = [int(v) for v in view_of(img)]
        return cover(img, self.cam)

    def close(self):
        self.end = True
        self.thread.join(9)
        if not self.thread.is_alive():
            self.cap.release()


def open_camera(cam):
    url = str(cam.get("url") or "")
    if url.startswith("rtsp://"):
        return RtspCamera(cam)
    if url.startswith(("http://", "https://")):
        return HttpCamera(cam)
    raise CameraError("Kamera-Adresse muss mit http://, https:// oder rtsp:// beginnen")


# ------------------------------------------------------------------ recognition

def negative(img):
    import cv2
    return 255 - cv2.cvtColor(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)


def red_plates(img, parts, most=6):
    """boxes of red things the size of a plate, biggest first. Mopeds in Austria have white letters on red (motorcycles: black on white), which the
    detector does not know; the red area itself is the plate and is read directly as a negative, 15 % wider"""
    import cv2
    import numpy as np
    h, w = img.shape[:2]
    k = min(1.0, 1280.0 / w)
    hsv = cv2.cvtColor(cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (0, 110, 60), (9, 255, 255)) | cv2.inRange(hsv, (170, 110, 60), (180, 255, 255))
    st = cv2.connectedComponentsWithStats(cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)))[2]
    out = []
    for x, y, bw, bh, area in sorted(st[1:].tolist(), key=lambda c: -c[4]):
        cx, cy, pad = (x + bw / 2.0) / k, (y + bh / 2.0) / k, 0.15 * max(bw, bh)
        if 16 <= bw <= 200 and 12 <= bh <= 200 and 0.2 <= bh / float(bw) <= 2.6 and area > 0.45 * bw * bh and any(
                px <= cx <= px + pw and py <= cy <= py + ph for px, py, pw, ph in parts):
            out.append((max(0, int((x - pad) / k)), max(0, int((y - pad) / k)), min(w, int((x + bw + pad) / k)), min(h, int((y + bh + pad) / k))))
    return out[:most]


class PlateAnalyzer:
    name = "plates"

    def __init__(self, threads=2):
        from concurrent.futures import ThreadPoolExecutor
        import onnxruntime as ort
        from fast_alpr import ALPR
        # two parts at a time with two threads each: 1.0 s instead of 1.3 s for a picture on a J4125; that keeps three cores busy
        self.pool, threads = ThreadPoolExecutor(2) if threads > 2 and (os.cpu_count() or 1) >= 4 else None, min(2, threads)

        def opts():
            o = ort.SessionOptions()
            o.intra_op_num_threads, o.inter_op_num_threads = threads, 1
            o.add_session_config_entry("session.intra_op.allow_spinning", "0")
            return o
        cpu = ["CPUExecutionProvider"]
        self.alpr = ALPR(detector_model="yolo-v9-t-384-license-plate-end2end", ocr_model="cct-xs-v2-global-model",
                         detector_providers=cpu, ocr_providers=cpu, detector_sess_options=opts(), ocr_sess_options=opts())

    def read_red(self, img, x1, y1, x2, y2):
        """five slightly different cuttings vote (20 ms each); a single one often mistakes one letter"""
        size, votes = max(x2 - x1, y2 - y1) / 1.3, {}
        for extra in (0, -0.05, 0.05, 0.1, 0.15):
            d = int(extra * size)
            o = self.alpr.ocr.predict(negative(img[max(0, y1 - d):y2 + d, max(0, x1 - d):x2 + d]))
            if not o or len(o.text or "") < 5:
                if not extra:
                    return None                               # a tail light, not a plate
                continue
            c = o.confidence
            c = [float(x) for x in c][:len(o.text)] if hasattr(c, "__len__") else [float(c)]
            votes.setdefault(o.text.replace("I", "1").replace("O", "0"), []).append((sum(c) / len(c), o))
        best = max(votes.values(), key=lambda v: sum(x[0] for x in v))
        return max(best, key=lambda x: x[0])[1] if len(best) > 1 else None

    def analyze(self, img, roi, parts=None, tile=840):
        h, w = img.shape[:2]
        rx, ry, rw, rh = roi_pixels(roi, w, h)
        found, parts = [], parts or [(rx + x, ry + y, tw, th) for x, y, tw, th in tiles(rw, rh, tile)]
        parts = [p for p in parts if img[p[1]:p[1] + p[3]:16, p[0]:p[0] + p[2]:16].any()]       # nothing to read in a blackened part

        def add(ocr, box, least=1):
            if not ocr or len(ocr.text or "") < least:
                return
            c = ocr.confidence
            # one value per character position; the empty positions at the end would only embellish the average
            c = [float(x) for x in c][:len(ocr.text)] if hasattr(c, "__len__") else [float(c)]
            found.append({"text": ocr.text, "conf": round(sum(c) / len(c), 3), "weakest": round(min(c), 3), "box": box, "region": ocr.region or ""})
        read = lambda p: self.alpr.predict(img[p[1]:p[1] + p[3], p[0]:p[0] + p[2]].copy())  # noqa: E731
        for (ox, oy, _w, _h), plates in zip(parts, (self.pool.map if self.pool and len(parts) > 1 else map)(read, parts)):
            for r in plates:
                b = r.detection.bounding_box
                add(r.ocr, [int(b.x1) + ox, int(b.y1) + oy, int(b.x2) + ox, int(b.y2) + oy])
        for x1, y1, x2, y2 in red_plates(img, parts):
            add(self.read_red(img, x1, y1, x2, y2), [x1, y1, x2, y2], 5)
        return merge_boxes([f for f in found if not is_overlay(f["box"], w, h)])


ANALYZERS = {"plates": PlateAnalyzer}          # step 2: "objects"
_loaded = {}


def analyzer(name, threads):
    if name not in _loaded:
        _loaded[name] = ANALYZERS[name](threads)
    return _loaded[name]


def rss_mb():
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") // 1048576
    except (OSError, ValueError, AttributeError):
        return 0


def stands(p, expect, vehicles, w, h):
    """a plate that is hard to read, exactly where an own car is parked"""
    x, y = (p["box"][0] + p["box"][2]) / 2.0 / w, (p["box"][1] + p["box"][3]) / 2.0 / h
    for e in expect or []:
        v = next((v for v in vehicles or [] if v["id"] == e["id"]), None)
        near = abs(e["pos"][0] - x) + abs(e["pos"][1] - y) <= 0.5 * (e.get("width") or 0.03)
        if v and near and (plate_rules.nearly(p["text"], v["plate"]) or p.get("conf", 1) < 0.85):
            return True
    return False


def closer(a, img, pos, vehicle, tolerant, size=360):
    """looks for the plate of one car exactly where it was parked. With a margin around it, a plate at the edge of the picture is found, too,
    which is otherwise missed or taken for a cut one"""
    import cv2
    h, w = img.shape[:2]
    x, y = int(pos[0] * w) - size // 2, int(pos[1] * h) - size // 2
    x1, y1, x2, y2 = max(0, x), max(0, y), min(w, x + size), min(h, y + size)
    if x2 - x1 < 32 or y2 - y1 < 32:
        return []
    part = cv2.copyMakeBorder(img[y1:y2, x1:x2], y1 - y, y + size - y2, x1 - x, x + size - x2, cv2.BORDER_CONSTANT, value=(114, 114, 114))
    out = []
    for p in a.analyze(part, None, [(0, 0, size, size)]):
        if plate_rules.find_vehicle(p["text"], [vehicle], tolerant):
            b = p["box"]
            out.append(dict(p, box=[max(0, b[0] + x), max(0, b[1] + y), min(w, b[2] + x), min(h, b[3] + y)]))
    return out


def stirred(expect, thing):
    """-> parked own cars at whose place something as big as a car has moved"""
    x, y, w, h = thing
    return [e["id"] for e in expect or [] if w >= 2 * (e.get("width") or 0.03) and x - 0.02 <= e["pos"][0] <= x + w + 0.02 and y - 0.02 <= e["pos"][1] <= y + h + 0.02]


def save_picture(img, found, out, vehicles=None, tolerant=True, show_unknown=True, expect=None, cam=None):
    """JPEG with a frame around every plate (green = own vehicle, orange = other); foreign plates are made unreadable on request"""
    import cv2
    img, w = img.copy(), img.shape[1]
    for p in found:
        x1, y1, x2, y2 = p["box"]
        own = vehicles is None or plate_rules.find_vehicle(p["text"], vehicles, tolerant) or stands(p, expect, vehicles, w, img.shape[0])
        if not own and not show_unknown:
            part = img[max(0, y1 - 4):y2 + 4, max(0, x1 - 4):x2 + 4]
            if part.size:
                part[:] = part.mean(axis=(0, 1))
        cv2.rectangle(img, (x1 - 3, y1 - 3), (x2 + 3, y2 + 3), (0, 200, 0) if own else (0, 140, 255), max(2, w // 800))
    if cam and cam.get("hide_show"):                           # the border itself stays visible
        import numpy as np
        for area in cam.get("hide") or []:
            cv2.polylines(img, [np.array([[int(round(x * w)), int(round(y * img.shape[0]))] for x, y in area], np.int32)], True, (0, 140, 255), max(2, w // 800))
    if w > 1600:
        img = cv2.resize(img, (1600, int(img.shape[0] * 1600.0 / w)), interpolation=cv2.INTER_AREA)
    write_jpeg(img, out, 82)


def write_jpeg(img, out, quality):
    import cv2
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise CameraError("Bild nicht speicherbar")
    fd = os.open(out + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(jpg.tobytes())
    os.replace(out + ".tmp", out)


def find_plates(a, img, req, tile=840):
    """the marked area first; without an own vehicle there also the whole picture (camera was turned).
    Outside the area only own vehicles count: the street and other people's ground are nobody's business."""
    roi, rules = req["camera"].get("roi"), (req.get("vehicles") or [], bool(req.get("tolerant", True)))
    own = lambda r: plate_rules.find_vehicle(r["text"], *rules)  # noqa: E731
    h, w = img.shape[:2]
    found = a.analyze(img, roi, None, tile)
    if roi and roi.get("poly"):
        found = [r for r in found if own(r) or in_roi(roi, r["box"], w, h)]
    if req.get("whole", True) and roi_pixels(roi, w, h) != (0, 0, w, h) and not any(own(r) for r in found):
        found = merge_boxes(found + [r for r in a.analyze(img, None, None, tile) if own(r)])
    return found


def small(img):
    import cv2
    g = cv2.cvtColor(cv2.resize(img, (320, 180), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    return cv2.GaussianBlur(g, (5, 5), 0)


def movement(a, b):
    import cv2
    import numpy as np
    return cv2.morphologyEx((cv2.absdiff(a, b) > 18).astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))


def moving_object(a, b, join=False):
    """the largest moving thing if it is as big as a vehicle -> box as fractions or None.
    join: front and rear of a plain car change, its sides do not; two pieces at the same height are one car"""
    import cv2
    import numpy as np
    m = cv2.dilate(movement(a, b), np.ones((13, 13), np.uint8))
    if m.mean() > 0.6:
        return None
    n, _lab, st, _c = cv2.connectedComponentsWithStats(m)
    if n < 2:
        return None
    i = 1 + int(st[1:, cv2.CC_STAT_AREA].argmax())
    x, y, w, h = (int(v) for v in st[i][:4])
    for s in st[1:] if join else []:
        x1, y1, w1, h1 = (int(v) for v in s[:4])
        gap = max(x, x1) - min(x + w, x1 + w1)
        if w1 * h1 >= 0.3 * w * h and gap < 110 and min(y + h, y1 + h1) - max(y, y1) > 0.5 * min(h, h1):
            x, y, w, h = min(x, x1), min(y, y1), max(x + w, x1 + w1) - min(x, x1), max(y + h, y1 + h1) - min(y, y1)
    if w < 32 or h < 20:
        return None
    return x / 320.0, y / 180.0, w / 320.0, h / 180.0


def cut(img, box):
    h, w = img.shape[:2]
    x0, y0, x1, y1 = max(0, int(box[0] * w)), max(0, int(box[1] * h)), min(w, int((box[0] + box[2]) * w)), min(h, int((box[1] + box[3]) * h))
    return img[y0:y1, x0:x1]


# what the last scan leaves for "lettering": the biggest views of a foreign moving vehicle, where it was last, the final picture
LAST = {"views": [], "place": None, "first": None, "final": None, "own": None}      # own: (vehicle id, views of it while driving, first picture)
SHOTS = {}                # small pictures of the last scan for the journal: {vehicle id | "scene" | "end": picture}
ENDS = {}                 # small picture at the end of the last scan of each camera: {id: (picture, time)}; what is different now is new
RECENT = []               # the biggest moving object of each scan, for entries that are made later: (camera, time, size, JPEG); only in the memory
RECENT_S, RECENT_MAX = 90 * 60, 40
ENDS_S = 6 * 3600         # after that the light is another one
START_S = 1.0            # so long only movement counts before the whole picture is searched
QUIET_S = 4.0            # nothing moved for so long: the scan ends early


def moving_parts(a, b, w, h, most=5):
    """parts of the picture in which something moved between two small pictures; None = everything changed (camera turns, light)"""
    m = movement(a, b)
    if m.mean() > 0.5:
        return None
    out, todo = [], []
    for t in tiles(w, h):
        x, y, tw, th = (int(v) for v in (t[0] * 320 / w, t[1] * 180 / h, t[2] * 320 / w, t[3] * 180 / h))
        todo.append((t, x, y, tw, th))
    while todo and len(out) < most:                       # the part with the most movement first, then what it does not cover
        n, best = max(((int(m[y:y + th, x:x + tw].sum()), (t, x, y, tw, th)) for t, x, y, tw, th in todo), key=lambda q: q[0])
        if n < 40:
            break
        t, x, y, tw, th = best
        m[y:y + th, x:x + tw] = 0
        out.append(t)
        todo.remove(best)
    return out


FOLLOW_S, FOLLOW_MAX = 6, 30
OWN_S = 20               # an own car needs so long to cross the yard


def scan(req, requests):
    """First the places where something moves (0.2 to 1 s per picture, a driving car needs that), otherwise everything (2.5 s).
    Continues while an own vehicle drives and ends with a look at the whole picture: who is still there?"""
    cam, a = req["camera"], analyzer("plates", int(req.get("threads") or 2))
    vehicles, tolerant = req.get("vehicles") or [], bool(req.get("tolerant", True))
    interval, base = float(req.get("interval") or 1), float(req.get("seconds") or 12)
    src = open_camera(cam)
    if isinstance(src, HttpCamera):
        src = Ahead(src)
    st = {"n": 0, "best": None, "errors": 0, "stop": False, "turned": False, "odd": [], "light": None, "sure": set()}
    own = lambda p: plate_rules.find_vehicle(p["text"], vehicles, tolerant)  # noqa: E731
    places, seen, begin = {}, set(), time.time()
    end, wait = begin + base, float(req.get("wait", base))
    LAST.update(views=[], place=None, first=None, final=None, own=None)
    SHOTS.clear()
    moved, confirm, strange, standing = False, [], {}, set()
    mine = []                                                # the largest views of own cars that drive, for their lettering
    drives, home = [], {e["id"]: e["pos"] for e in req.get("expect") or []}      # when an own car was seen driving
    big, before = None, None                                 # biggest moving object of this scan; a lamp that is switched moves only once
    stirs = set()                                            # parked own cars at whose place something big has moved
    stay, drove = float(req.get("stay") or 0), False         # the garage door has moved: a driver may still be getting in

    def grab():
        while True:
            try:
                img = src.grab()
                st["errors"] = 0
                if turned(cam, src.view):
                    st["turned"] = True
                    st["odd"] = (st["odd"] + [src.view])[-200:]
                return img
            except CameraError:
                st["errors"] += 1
                if st["errors"] >= 3 or isinstance(src, RtspCamera):
                    raise
                time.sleep(0.5)

    def look(img, parts, final, tile=840):
        t = time.time()
        if parts:
            h, w = img.shape[:2]
            res = [p for p in a.analyze(img, None, parts) if own(p) or in_roi(cam.get("roi"), p["box"], w, h)]
        else:
            res = find_plates(a, img, req, tile)
            if not final:                                      # at the edge of the picture a plate is easily missed: look where the own cars are parked
                have = {v["id"] for v in map(own, res) if v}
                miss = [spot(e["pos"], img.shape[1], img.shape[0]) for e in req.get("expect") or [] if e["id"] not in have]
                res = merge_boxes(res + [p for p in a.analyze(img, None, miss) if own(p)]) if miss else res
        if final:                                              # before anybody counts as gone: once more exactly at its place
            have = {v["id"] for v in map(own, res) if v}
            for e in (req.get("expect") or []) + (req.get("lost") or []):
                v = next((v for v in vehicles if v["id"] == e["id"]), None)
                for p in closer(a, img, e["pos"], v, tolerant) if v and e["id"] not in have else []:
                    res = [r for r in res if iou(r["box"], p["box"]) < 0.4] + [p]      # the same plate, misread before
        st["n"] += 1
        ids, little = {}, None
        for p in res:
            v = own(p)
            if v:                                              # for the journal: the last picture of each own vehicle
                little = shrink(img) if little is None else little
                SHOTS[v["id"]] = little
            if v:
                ids[v["id"]] = p["box"]
                if p["conf"] >= 0.85:
                    st["sure"].add(v["id"])
            else:                                              # where foreign plates were last
                strange[p["text"]] = ((p["box"][0] + p["box"][2]) / 2.0 / img.shape[1], (p["box"][1] + p["box"][3]) / 2.0 / img.shape[0])
        score = (len(ids), len(res))
        if st["best"] is None or score >= st["best"][0]:            # the most telling picture, otherwise the newest
            st["best"] = (score, img, res)
        extra = {} if parts and not final else {"view": src.view}
        if final:                                              # the plate may be overexposed: does the car itself still stand there?
            h, w = img.shape[:2]
            if not cam.get("hide_ask") and turned(cam, src.view) and at_place(req.get("expect"), {v["id"]: p["box"] for p in res for v in [own(p)] if v and p["conf"] >= 0.85}, w, h):
                st["light"] = src.view                         # the picture looks different, but the camera has not turned: floodlight, dawn
            looks = {i: place(img, ((b[0] + b[2]) / 2.0 / w, (b[1] + b[3]) / 2.0 / h), (b[2] - b[0]) / float(w)) for i, b in ids.items()}
            stay = {}
            for e in req.get("expect") or []:
                if e["id"] not in ids and e.get("look") and e.get("width"):
                    now = place(img, e["pos"], e["width"])
                    if presence.same_place(e["look"], now):
                        stay[e["id"]] = now
            standing.update(stay)
            extra.update(looks=looks, stands=stay)
        answer(type="frame", n=st["n"], plates=res, ms=int((time.time() - t) * 1000), size=[img.shape[1], img.shape[0]],
               full=not parts, final=final, **extra)
        return ids

    def pause(s):
        try:
            q = requests.get(timeout=max(0.02, s))
            st["stop"] = q is None or q.get("cmd") == "stop"
        except queue.Empty:
            pass

    try:
        img = LAST["first"] = grab()
        old, last_full, last_move = small(img), 0, time.time()
        was, hits = ENDS.get(cam.get("id")), {}
        around = lambda boxes, size=560: [spot(((b[0] + b[2]) / 2.0 / img.shape[1], (b[1] + b[3]) / 2.0 / img.shape[0]), img.shape[1], img.shape[0], size) for b in boxes]  # noqa: E731
        new = moving_parts(was[0], old, img.shape[1], img.shape[0], 3) if was and was[0].shape == old.shape and time.time() - was[1] < ENDS_S else None
        if new and movement(was[0], old).mean() < 0.25:        # it may have left before the first picture; a lamp changes more than that
            thing = moving_object(was[0], old)
            stirs.update(stirred(req.get("expect"), thing) if thing else [])
        if new:                                               # a car that already stands there when the first picture arrives: 1 to 2 s earlier
            for vid, b in look(img, new, False).items():
                seen.add(vid)
                places[vid], hits[vid] = (b[0], b[1]), 1
                confirm += around([b])
        else:
            pause(0.2)
        while time.time() < end and not st["stop"]:
            t0 = time.time()
            img = grab()
            now = small(img)
            parts = moving_parts(old, now, img.shape[1], img.shape[0])
            thing = moving_object(old, now) if parts else None
            stirs.update(stirred(req.get("expect"), thing) if thing else [])
            if thing and 0.05 <= thing[2] * thing[3] <= 0.55:
                size = thing[2] * thing[3] * (1 if before else 0.3)
                if not big or size > big[1]:
                    big = (t0, size, shrink(img))
            before = thing
            old = now
            if parts is None or parts:
                last_move, moved = t0, moved or last_full > 0 or bool(parts)
            elif last_full and not confirm and t0 - last_move > QUIET_S and (moved or t0 - begin > wait) and (drove or t0 - begin > stay):
                break                                           # nothing moves any more: no reason to wait for the full time
            if parts == [] and not confirm and not last_full and t0 - begin < START_S:
                pause(0.05)                                     # the car may just be starting; the whole picture would block for a second
                continue
            if not parts and confirm:                          # the second reading that counts, only where the vehicles stand
                parts = confirm
            again, confirm = confirm if parts is not confirm else [], []
            if parts or not last_full or parts is None and t0 - last_full > 2:
                if not parts:
                    last_full = t0
                # a driving car was read once: the second reading only around the plate, everything else in the next picture
                full, found = not parts, look(img, again, False) if again and parts else {}
                found = found or look(img, parts, False)
                for vid in found:
                    hits[vid] = hits.get(vid, 0) + 1
                confirm = around(found.values()) if full else around([b for vid, b in found.items() if hits[vid] == 1], 840)
                if thing:
                    x, y, w, h = thing
                    mids = [((b[0] + b[2]) / 2.0 / img.shape[1], (b[1] + b[3]) / 2.0 / img.shape[0]) for b in found.values()]
                    if any(x <= p[0] <= x + w and y <= p[1] <= y + h for p in mids):
                        LAST["place"] = None                    # an own vehicle drives: no foreign lettering
                        who = [vid for (vid, _b), p in zip(found.items(), mids) if x <= p[0] <= x + w and y <= p[1] <= y + h]
                        if len(who) == 1 and w * h > min([v[0] for v in mine] if len(mine) > 1 else [0]):
                            mine = sorted(mine + [(w * h, cut(img, thing).copy(), thing, who[0])], key=lambda v: -v[0])[:2]
                    else:
                        if w * h > max([v[0] for v in LAST["views"]] or [0]):
                            SHOTS["scene"] = shrink(img)
                        if w * h > 0.4 * max([v[0] for v in LAST["views"]] or [0]):
                            LAST["place"] = thing               # not the driver who walks to the door afterwards
                        LAST["views"] = sorted(LAST["views"] + [(w * h, cut(img, thing).copy(), thing, t0)], key=lambda v: -v[0])[:2]
                for vid, b in found.items():
                    seen.add(vid)
                    x, width = b[0], b[2] - b[0]
                    if vid not in places and (vid not in home or presence.moved(home[vid], ((b[0] + b[2]) / 2.0 / img.shape[1], (b[1] + b[3]) / 2.0 / img.shape[0]), width / float(img.shape[1]))):
                        drives.append((t0, vid))
                    if vid in places and abs(places[vid][0] - x) + abs(places[vid][1] - b[1]) > 0.3 * width:
                        drives.append((t0, vid))
                        end, drove = min(begin + base + FOLLOW_MAX, max(end, time.time() + FOLLOW_S)), True
                    places[vid] = (x, b[1])
                pause(0.05)
            else:
                if not (req.get("film") and read_film(req, a)):    # nothing moves: time for the pictures of the drive
                    pause(min(interval, 0.5) - (time.time() - t0))
                else:
                    pause(0)
        who = {vid for _t, vid in drives if vid in st["sure"]}
        drives = [t for t, vid in drives if vid in st["sure"]]      # hardly read: its lettering may tell more
        if drives:                                             # what drove just before or after was the own car with its plate out of sight
            out = [v for v in LAST["views"] if any(abs(v[3] - t) <= OWN_S for t in drives)]
            LAST["views"] = [v for v in LAST["views"] if all(abs(v[3] - t) > OWN_S for t in drives)]
            LAST["place"] = LAST["place"] if LAST["views"] else None
            if len(who) == 1 and not LAST["views"]:            # nobody else was there: this lettering is certainly on that car
                views = out + [v for v in mine if v[3] in who]
                LAST["own"] = (list(who)[0], views[:3], LAST["first"]) if views else None
        if not st["stop"]:
            img = LAST["final"] = grab()
            h, w = img.shape[:2]
            spots = {i: (p[0] / float(w), p[1] / float(h)) for i, p in places.items()}
            for e in req.get("expect") or []:
                spots.setdefault(e["id"], e["pos"])
            must = set(spots)
            there = set()
            if last_full and spots:                              # quick: only where the own vehicles were last
                there = set(look(img, [spot(p, w, h) for p in list(spots.values()) + list(strange.values())[-3:]], True)) | standing
            if last_full and not spots:
                look(img, None, True, 720)                       # nobody found: once more with smaller parts
            elif not last_full or must - there:
                there |= set(look(img, None, True))
                if must - there:                                 # one picture alone proves nothing; smaller parts see more
                    img = LAST["final"] = grab()
                    look(img, None, True, 720)
            SHOTS["end"] = shrink(img)
            ENDS[cam.get("id")] = (small(img), time.time())
    finally:
        src.close()
        if big and not st["turned"]:
            remember(cam, *big)
    if st["light"] and all(presence.same_view(v, st["light"]) for v in st["odd"]):
        st["turned"] = False
    else:                                                      # also when it was dark, light and something else during this scan
        st["light"] = None
    if st["turned"]:                                          # the public area would be on the pictures
        SHOTS.clear()
    elif req.get("out") and st["best"]:
        try:
            save_picture(st["best"][1], st["best"][2], req["out"], vehicles, tolerant, bool(req.get("show_unknown")), req.get("expect"), cam)
        except (OSError, CameraError):
            pass                                              # the result counts, not the picture
    end = LAST["final"] if LAST["final"] is not None else LAST["first"]
    return {"clear": clearness(end, cam) if end is not None else None, "frames": st["n"], "stirred": sorted(stirs), "foreign": len(LAST["views"]), "own": LAST["own"][0] if LAST["own"] else 0, "turned": st["turned"], "light": st["light"]}


def place(img, pos, width):
    """small grey picture of a parked car around its plate: 3 plates wide, 2 plate widths high"""
    import cv2
    h, w = img.shape[:2]
    bw, bh = 1.5 * width * w, width * w
    part = img[int(max(0, pos[1] * h - bh)):int(pos[1] * h + bh), int(max(0, pos[0] * w - bw)):int(pos[0] * w + bw)]
    if min(part.shape[:2]) < 8:
        return []
    return [int(v) for v in cv2.cvtColor(cv2.resize(part, (24, 14), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).flatten()]


def shrink(img, width=1280):
    import cv2
    h, w = img.shape[:2]
    return cv2.resize(img, (width, int(h * float(width) / w)), interpolation=cv2.INTER_AREA) if w > width else img.copy()


FILM = {}                 # what has been read of the last drive: {camera: [(time, was an own plate on it?)]}


def read_film(req, a):
    """reads one picture of the drive, thoroughly: small parts, and a plate that is hard to read once more, enlarged and with more contrast"""
    import cv2
    cam = req["camera"]
    files = film.waiting(req["film"], cam.get("id"))
    if not files:
        return False
    t0 = time.time()
    done = FILM[cam.get("id")] = [x for x in FILM.get(cam.get("id")) or [] if t0 - x[0] < film.KEEP_S]
    ts, box, path = film.choose(files, [t for t, _ in done], [t for t, hit in done if hit])
    img = cv2.imread(path)
    try:
        os.remove(path)
    except OSError:
        pass
    done.append((ts, False))
    if img is None:
        return True
    h, w = img.shape[:2]
    x0, y0 = max(0, int((box[0] - 0.04) * w)), max(0, int((box[1] - 0.06) * h))
    x1, y1 = min(w, int((box[0] + box[2] + 0.04) * w)), min(h, int((box[1] + box[3] + 0.06) * h))
    res = a.analyze(img, None, [(x0 + x, y0 + y, tw, th) for x, y, tw, th in tiles(x1 - x0, y1 - y0, 640)])
    least, vehicles, tolerant = float(req.get("min_conf") or 0.85), req.get("vehicles") or [], bool(req.get("tolerant", True))
    for p in [p for p in res if p["conf"] < least or p.get("weakest", 1) < 0.5]:
        better = larger(img, p["box"], a)
        if better and better["conf"] > p["conf"]:
            p.update({k: better[k] for k in ("text", "conf", "weakest", "region")})
    for p in res:
        v = plate_rules.find_vehicle(p["text"], vehicles, tolerant)
        pos, width = ((p["box"][0] + p["box"][2]) / 2.0 / w, (p["box"][1] + p["box"][3]) / 2.0 / h), (p["box"][2] - p["box"][0]) / float(w)
        if v and not any(e["id"] == v["id"] and e.get("pos") and not presence.moved(e["pos"], pos, width) for e in req.get("expect") or []):
            done[-1] = (ts, True)                               # not one that is only parked there
            remember(cam, ts, 1 + p["conf"], shrink(img))      # the best picture for the journal
    answer(type="frame", film=True, ts=ts, thing=box, plates=res, size=[w, h], ms=int((time.time() - t0) * 1000))
    return True


def larger(img, box, a):
    import cv2
    h, w = img.shape[:2]
    bw, bh = box[2] - box[0], box[3] - box[1]
    x0, y0, x1, y1 = max(0, box[0] - bw), max(0, box[1] - 2 * bh), min(w, box[2] + bw), min(h, box[3] + 2 * bh)
    part = img[y0:y1, x0:x1]
    if min(part.shape[:2]) < 16:
        return None
    lab = cv2.cvtColor(cv2.resize(part, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), cv2.COLOR_BGR2LAB)
    lab[:, :, 0] = cv2.createCLAHE(2.0, (4, 4)).apply(lab[:, :, 0])
    part = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    found = a.analyze(part, None, [(0, 0, part.shape[1], part.shape[0])])
    return max(found, key=lambda p: p["conf"]) if found else None


def read_films(req, requests):
    """the same when no recognition runs. Ends as soon as somebody else needs the recognition"""
    a, end, n = analyzer("plates", int(req.get("threads") or 2)), time.time() + float(req.get("seconds") or 30), 0
    while time.time() < end and read_film(req, a):
        n += 1
        try:
            q = requests.get(timeout=0.02)
            if q is None or q.get("cmd") == "stop":
                break
        except queue.Empty:
            pass
    return {"read": n}


def view_id(cam):
    """which camera with which public area: a picture from before a change must not be used any more"""
    return repr([cam.get(k) for k in ("id", "url", "hide", "hide_show", "hide_skip", "hide_ask")])


def remember(cam, ts, size, img):
    import cv2
    ok, data = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if ok:
        RECENT.append((view_id(cam), ts, size, data))
    RECENT[:] = [x for x in RECENT if ts - x[1] < RECENT_S][-RECENT_MAX:]


def shot(req, _requests):
    """picture for the journal. Every plate that is not an own one is made unreadable, even if it could only be found and not read"""
    import cv2
    if req.get("file"):                                        # headlight flash: a picture of the video
        img = cv2.imread(req["file"])
    elif req.get("near"):                                      # a drive that was noticed later by something else than the camera
        a, b = req["near"]
        hits = [x for x in RECENT if x[0] == view_id(req.get("camera") or {}) and a <= x[1] <= b]
        img = cv2.imdecode(max(hits, key=lambda x: x[2])[3], cv2.IMREAD_COLOR) if hits else None
    else:
        img = next((SHOTS[k] for k in [req.get("what"), "scene", "end"] if k in SHOTS), None)
    if img is None:
        raise CameraError("Kein Bild vorhanden")
    a, img = analyzer("plates", int(req.get("threads") or 2)), img.copy()
    h, w = img.shape[:2]
    parts, own, other = tiles(w, h, 640), [], []
    for p in a.analyze(img, None, parts):
        (own if plate_rules.find_vehicle(p["text"], req.get("vehicles") or [], bool(req.get("tolerant", True))) else other).append(p["box"])
    for width in [w] + [v for v in (1280, 960, 640) if v < w]:      # in one size alone a plate is sometimes missed
        f = w / float(width)
        small = img if width == w else cv2.resize(img, (width, int(round(h / f))), interpolation=cv2.INTER_AREA)
        for x, y, tw, th in tiles(width, small.shape[0], 640):
            if not small[y:y + th:16, x:x + tw:16].any():
                continue
            for d in a.alpr.detector.predict(small[y:y + th, x:x + tw].copy()):
                b = d.bounding_box
                other.append([int((b.x1 + x) * f), int((b.y1 + y) * f), int((b.x2 + x) * f), int((b.y2 + y) * f)])
    for x1, y1, x2, y2 in other:
        if all(iou((x1, y1, x2, y2), o) < 0.3 for o in own):
            part = img[max(0, y1 - 4):y2 + 4, max(0, x1 - 4):x2 + 4]
            if part.size:
                part[:] = part.mean(axis=(0, 1))
    for x1, y1, x2, y2 in own:
        cv2.rectangle(img, (x1 - 3, y1 - 3), (x2 + 3, y2 + 3), (0, 200, 0), 2)
    write_jpeg(shrink(img, 960), req["out"], 75)
    return {}


def spot(pos, w, h, size=560):
    """part of the picture around a position given as fractions"""
    sw, sh = min(size, w), min(size, h)
    return int(min(w - sw, max(0, pos[0] * w - sw / 2))), int(min(h - sh, max(0, pos[1] * h - sh / 2))), sw, sh


def read_lettering(req, _requests):
    """reads the vehicle of the last scan while driving, at the place where it stopped, and at "place" (where one stood before)"""
    if "reader" not in _loaded:
        _loaded["reader"] = lettering.Reader(req["folder"], int(req.get("threads") or 2))
    rd, first, final = _loaded["reader"], LAST["first"], LAST["final"]
    if req.get("own"):                                         # the own car of the last scan
        first = LAST["own"][2] if LAST["own"] else None

    def read(part, box):
        """texts with their place in the whole picture"""
        texts = rd.read(part) if min(part.shape[:2]) >= 24 else []
        return [dict(t, at=(t["at"][0] + box[0] * first.shape[1], t["at"][1] + box[1] * first.shape[0])) for t in texts]

    def one(part, box, new_only=True):
        texts = read(part, box)
        if texts and new_only:                                 # what was already written there belongs to the background
            texts = lettering.added(texts, read(cut(first, box), box))
        return {"texts": [{k: t[k] for k in ("text", "conf", "size")} for t in texts]}
    if req.get("own"):
        texts = [t for v in LAST["own"][1] for t in one(v[1], v[2])["texts"]] if LAST["own"] else []
        LAST["own"] = None
        return {"texts": texts}
    place = LAST["place"]
    out = {"moving": {"texts": [t for v in LAST["views"] for t in one(v[1], v[2])["texts"]]}, "place": place,
           "still": one(cut(final, place), place) if final is not None and place else None,
           "there": one(cut(final, req["place"]), req["place"], False) if final is not None and req.get("place") else None}
    if final is not None and place:                            # something stands there that was not there before
        out["stands"] = bool(cut(movement(small(first), small(final)), place).mean() > 0.3)
    LAST.update(views=[], place=None, first=None, final=None)
    return out


def view_of(img):
    import cv2
    return cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (32, 18), interpolation=cv2.INTER_AREA).ravel()


def sharpness(img, cam):
    """-> (fine details in relation to coarse ones, grey night picture?). A blurred picture has lost the fine ones.
    Name and clock written into the picture are always sharp and do not count, neither does the hidden area. None: nothing to see"""
    import cv2
    import numpy as np
    img = own_ground(img, cam)
    h, w = img.shape[:2]
    x, y, rw, rh = roi_pixels(cam.get("roi"), w, h)
    y, y1 = max(y, int(0.06 * h)), min(y + rh, int(0.94 * h))
    part = img[y:max(y1, y + 32), x:x + rw]
    night = bool((part[::8, ::8].max(axis=2).astype(int) - part[::8, ::8].min(axis=2)).mean() < 5)
    g = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY)
    use = cv2.erode((g > 0).astype(np.uint8), np.ones((25, 25), np.uint8)).astype(bool) if cam.get("hide") else np.ones(g.shape, bool)
    if use.sum() < 5000:
        return None, night
    g = g.astype(np.float32)
    blur = lambda s: cv2.GaussianBlur(g, (0, 0), s)  # noqa: E731
    b1, b2, b4 = blur(1), blur(2), blur(4)
    fine, coarse = float((np.abs(g - b1)[use] ** 2).mean()) ** 0.5, float((np.abs(b2 - b4)[use] ** 2).mean()) ** 0.5
    return (round(100 * fine / coarse, 1) if coarse > 0.8 else None), night


def clearness(img, cam):
    """-> [contrast of the details in relation to the brightness, kind of light]; fog, spray and a wet lens make it small.
    Measured without the text in the picture and the hidden area. None: nothing to see"""
    import cv2
    import numpy as np
    img = own_ground(img, cam)
    small = cv2.resize(img, (640, max(32, int(640.0 * img.shape[0] / img.shape[1]))), interpolation=cv2.INTER_AREA)
    part = small[int(0.06 * small.shape[0]):int(0.94 * small.shape[0])]
    night = (part.max(axis=2).astype(int) - part.min(axis=2)).mean() < 5
    g = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY)
    use = cv2.erode((g > 0).astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool) if cam.get("hide") else np.ones(g.shape, bool)
    if use.sum() < 2000:
        return None
    g = g.astype(np.float32)
    b = cv2.GaussianBlur(g, (0, 0), 6)
    # the median of squares would be blind to edges, the mean is ruled by single lamps: most of the picture counts
    d = np.sort((np.abs(g - b) / (b + 16))[use])
    return [round(1000 * float(d[int(0.5 * len(d)):int(0.98 * len(d))].mean()), 1), "%s%d" % ("n" if night else "d", int(g[use].mean() // 48))]


def sharp(req, _requests):
    src, out = open_camera(req["camera"]), []
    try:
        for _ in range(3):
            img = src.grab()
            out.append(sharpness(img, req["camera"]))
            light = (clearness(img, req["camera"]) or (0, ""))[1]
            time.sleep(0.2)
    finally:
        src.close()
    vals = sorted(v for v, _n in out if v)
    return {"value": vals[len(vals) // 2] if vals else None, "night": out[-1][1], "light": light, "view": src.view}


def readable(req, _requests):
    """how surely the plates of the parked own cars are read, 0..1 on average over several pictures"""
    a, vehicles, spots = analyzer("plates", int(req.get("threads") or 2)), req.get("vehicles") or [], req["expect"]
    src, sums, n = open_camera(req["camera"]), dict.fromkeys([e["id"] for e in spots], 0.0), 6
    try:
        for _ in range(n):
            img = src.grab()
            h, w = img.shape[:2]
            best = {}
            for p in a.analyze(img, None, [spot(e["pos"], w, h) for e in spots]):
                v = plate_rules.find_vehicle(p["text"], vehicles, bool(req.get("tolerant", True)))
                if v and v["id"] in sums:
                    best[v["id"]] = max(best.get(v["id"], 0), (p["conf"] + p["weakest"]) / 2.0)
            for i, x in best.items():
                sums[i] += x
            time.sleep(0.5)
    finally:
        src.close()
    return {"scores": {str(i): round(x / n, 3) for i, x in sums.items()}}


def picture(req, _requests):
    import cv2
    cam, view = req["camera"], None
    if req.get("file"):
        img = cv2.imread(req["file"])
        if img is None:
            raise CameraError("Datei ist kein lesbares Bild")
    else:
        src = open_camera(cam)
        try:
            img, view = src.grab(), src.view
        finally:
            src.close()
    h, w = img.shape[:2]
    out = {"size": [w, h], "plates": [], "view": view, "turned": turned(cam, view)}
    if req.get("recognize"):
        a = analyzer("plates", int(req.get("threads") or 2))
        t = time.time()
        out["plates"] = find_plates(a, img, req)
        out["ms"] = int((time.time() - t) * 1000)
    save_picture(img, out["plates"], req["out"], req.get("vehicles"), bool(req.get("tolerant", True)), cam=cam)
    return out


def ping(req, _requests):
    analyzer("plates", int(req.get("threads") or 2))
    return {}


def main():
    global OUT
    # libraries may print: keep the answer channel clean
    OUT = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    if hasattr(os, "nice"):
        os.nice(int(os.environ.get("KZ_NICE", "15")))
    requests = queue.Queue()

    def reader():
        for line in sys.stdin.buffer:
            try:
                requests.put(json.loads(line.decode("utf-8")))
            except ValueError:
                pass
        requests.put(None)
    threading.Thread(target=reader, daemon=True).start()
    while True:
        req = requests.get()
        if req is None:
            break
        fn = {"ping": ping, "scan": scan, "picture": picture, "lettering": read_lettering, "shot": shot, "sharp": sharp, "readable": readable, "film": read_films}.get(req.get("cmd"))
        if not fn:
            continue                                    # a late "stop"
        cam = req.get("camera") or {}
        try:
            result = fn(req, requests)
            answer(type="done", ok=True, rss=rss_mb(), **result)       # memory after the work, not before
        except CameraError as e:
            answer(type="done", ok=False, kind="camera", error=mask(e, cam), rss=rss_mb())
        except Exception as e:  # noqa: BLE001
            answer(type="done", ok=False, kind="internal", error=mask("%s: %s" % (type(e).__name__, e), cam)[:400], rss=rss_mb())
    os._exit(0)                                         # a hanging video thread must not keep the process alive


if __name__ == "__main__":
    main()
