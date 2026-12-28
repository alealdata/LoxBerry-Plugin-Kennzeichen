#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Recognition worker: runs in the plugin's own virtual environment as a separate process with low priority.

One JSON request per line on stdin (so that camera passwords never appear in the process list), JSON answers on stdout:
  {"cmd": "ping"}                                                     -> {"type": "done", "ok": true, ...}
  {"cmd": "scan", "camera": {...}, "seconds": 12, "interval": 1}      -> {"type": "frame", ...} per picture, then "done"
  {"cmd": "stop"}            during a scan: finish early
  {"cmd": "picture", "camera": {...}, "out": path, "recognize": bool} -> one picture (JPEG, optionally with boxes)

ANALYZERS is the place where further recognitions (step 2: objects) are added.
"""
import json
import os
import queue
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import plates as plate_rules  # noqa: E402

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
    (measured with a plate of 95 px: detector 0.58 with parts of 960 px, 0.87 with 720 px)"""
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


class HttpCamera:
    def __init__(self, cam):
        self.url, user, pw = cam["url"], cam.get("user") or "", cam.get("password") or ""
        handlers = [urllib.request.ProxyHandler({})]
        if user:
            m = urllib.request.HTTPPasswordMgrWithDefaultRealm()
            m.add_password(None, self.url, user, pw)
            handlers += [urllib.request.HTTPDigestAuthHandler(m), urllib.request.HTTPBasicAuthHandler(m)]
        self.opener = urllib.request.build_opener(*handlers)

    def grab(self):
        import cv2
        import numpy as np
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
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
        if img is None:
            raise CameraError("Die Kamera-Adresse liefert kein Bild (JPEG erwartet)")
        return img

    def close(self):
        pass


class RtspCamera:
    """keeps only the newest picture, so that slow recognition never works on old ones"""

    def __init__(self, cam):
        import cv2
        u = urllib.parse.urlsplit(cam["url"])
        url = cam["url"]
        if cam.get("user") and "@" not in u.netloc:
            cred = "%s:%s@" % (urllib.parse.quote(cam["user"], safe=""), urllib.parse.quote(cam.get("password") or "", safe=""))
            url = urllib.parse.urlunsplit((u.scheme, cred + u.netloc, u.path, u.query, ""))
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
        self.cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 8000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 8000])
        if not self.cap.isOpened():
            raise CameraError("Videostrom lässt sich nicht öffnen (Adresse, Benutzer oder Passwort prüfen)")
        self.frame, self.no, self.taken, self.end = None, 0, 0, False
        self.cond = threading.Condition()
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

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
            self.taken = self.no
            return self.frame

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

class PlateAnalyzer:
    name = "plates"

    def __init__(self, threads=2):
        import onnxruntime as ort
        from fast_alpr import ALPR

        def opts():
            o = ort.SessionOptions()
            o.intra_op_num_threads, o.inter_op_num_threads = threads, 1
            o.add_session_config_entry("session.intra_op.allow_spinning", "0")
            return o
        cpu = ["CPUExecutionProvider"]
        self.alpr = ALPR(detector_model="yolo-v9-t-384-license-plate-end2end", ocr_model="cct-xs-v2-global-model",
                         detector_providers=cpu, ocr_providers=cpu, detector_sess_options=opts(), ocr_sess_options=opts())

    def analyze(self, img, roi):
        h, w = img.shape[:2]
        rx, ry, rw, rh = roi_pixels(roi, w, h)
        found = []
        for tx, ty, tw, th in tiles(rw, rh):
            ox, oy = rx + tx, ry + ty
            for r in self.alpr.predict(img[oy:oy + th, ox:ox + tw].copy()):
                if not r.ocr or not r.ocr.text:
                    continue
                c = r.ocr.confidence
                # one value per character position; the empty positions at the end would only embellish the average
                c = [float(x) for x in c][:len(r.ocr.text)] if hasattr(c, "__len__") else [float(c)]
                b = r.detection.bounding_box
                found.append({"text": r.ocr.text, "conf": round(sum(c) / len(c), 3), "weakest": round(min(c), 3),
                              "box": [int(b.x1) + ox, int(b.y1) + oy, int(b.x2) + ox, int(b.y2) + oy], "region": r.ocr.region or ""})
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


def save_picture(img, found, out, vehicles=None, tolerant=True, show_unknown=True):
    """JPEG with a frame around every plate (green = own vehicle, orange = other); foreign plates are made unreadable on request"""
    import cv2
    img, w = img.copy(), img.shape[1]
    for p in found:
        x1, y1, x2, y2 = p["box"]
        own = vehicles is None or plate_rules.find_vehicle(p["text"], vehicles, tolerant)
        if not own and not show_unknown:
            part = img[max(0, y1 - 4):y2 + 4, max(0, x1 - 4):x2 + 4]
            if part.size:
                part[:] = part.mean(axis=(0, 1))
        cv2.rectangle(img, (x1 - 3, y1 - 3), (x2 + 3, y2 + 3), (0, 200, 0) if own else (0, 140, 255), max(2, w // 800))
    if w > 1600:
        img = cv2.resize(img, (1600, int(img.shape[0] * 1600.0 / w)), interpolation=cv2.INTER_AREA)
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if not ok:
        raise CameraError("Bild nicht speicherbar")
    fd = os.open(out + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(jpg.tobytes())
    os.replace(out + ".tmp", out)


def find_plates(a, img, req):
    """the marked area first; without an own vehicle there also the whole picture (camera was turned).
    Outside the area only own vehicles count: the street and other people's ground are nobody's business."""
    roi, rules = req["camera"].get("roi"), (req.get("vehicles") or [], bool(req.get("tolerant", True)))
    own = lambda r: plate_rules.find_vehicle(r["text"], *rules)  # noqa: E731
    found = a.analyze(img, roi)
    h, w = img.shape[:2]
    if req.get("whole", True) and roi_pixels(roi, w, h) != (0, 0, w, h) and not any(own(r) for r in found):
        found = merge_boxes(found + [r for r in a.analyze(img, None) if own(r)])
    return found


def scan(req, requests):
    cam = req["camera"]
    a = analyzer("plates", int(req.get("threads") or 2))
    src = open_camera(cam)
    end, interval, errors, n = time.time() + float(req.get("seconds") or 12), float(req.get("interval") or 1), 0, 0
    vehicles, tolerant, best = req.get("vehicles") or [], bool(req.get("tolerant", True)), None
    try:
        while time.time() < end:
            t0 = time.time()
            try:
                img = src.grab()
                errors = 0
            except CameraError:
                errors += 1
                if errors >= 3 or isinstance(src, RtspCamera):
                    raise
                time.sleep(0.5)
                continue
            t1 = time.time()
            res = find_plates(a, img, req)
            n += 1
            score = (sum(1 for p in res if plate_rules.find_vehicle(p["text"], vehicles, tolerant)), len(res))
            if best is None or score >= best[0]:                       # the most telling picture, otherwise the newest
                best = (score, img, res)
            answer(type="frame", n=n, plates=res, camera_ms=int((t1 - t0) * 1000), ms=int((time.time() - t1) * 1000),
                   size=[img.shape[1], img.shape[0]])
            stop = False
            try:
                nxt = requests.get(timeout=max(0.02, interval - (time.time() - t0)))
                stop = nxt is None or nxt.get("cmd") == "stop"
            except queue.Empty:
                pass
            if stop:
                break
    finally:
        src.close()
    if not n:
        raise CameraError("Kein Bild von der Kamera")
    if req.get("out"):
        save_picture(best[1], best[2], req["out"], vehicles, tolerant, bool(req.get("show_unknown")))
    return {"frames": n}


def picture(req, _requests):
    import cv2
    cam = req["camera"]
    if req.get("file"):
        img = cv2.imread(req["file"])
        if img is None:
            raise CameraError("Datei ist kein lesbares Bild")
    else:
        src = open_camera(cam)
        try:
            img = src.grab()
        finally:
            src.close()
    h, w = img.shape[:2]
    out = {"size": [w, h], "plates": []}
    if req.get("recognize"):
        a = analyzer("plates", int(req.get("threads") or 2))
        t = time.time()
        out["plates"] = find_plates(a, img, req)
        out["ms"] = int((time.time() - t) * 1000)
    save_picture(img, out["plates"], req["out"], req.get("vehicles"), bool(req.get("tolerant", True)))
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
        fn = {"ping": ping, "scan": scan, "picture": picture}.get(req.get("cmd"))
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
