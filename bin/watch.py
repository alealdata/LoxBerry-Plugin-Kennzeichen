#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Looks at small pictures of the cameras all the time: movement starts a recognition, now and then the sharpness is measured.

Runs in the plugin's own virtual environment with low priority. The settings come as one JSON line on stdin (they hold
passwords), messages go out as JSON lines. Pictures stay in memory and are thrown away at once. Ends when stdin closes.
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import presence  # noqa: E402
import worker  # noqa: E402

W, H = 160, 90
IDLE_S, HOT_S = 2.0, 0.5                                        # between two pictures; faster while something moves
PAUSE_S = 30                                                   # after an alarm the recognition is at work
BEAT_S = 5                                                     # how often it tells whether anything at all has moved
SHARP_S, SHARP_FIRST_S = 600, 60
RETRY_S, DENIED_S = 30, 1800
STILL_S = 10                                                   # the camera has stopped moving
LEVELS = {1: 0.012, 2: 0.004, 3: 0.002}                        # smallest moving object as part of the picture
_lock = threading.Lock()


def say(**kw):
    with _lock:
        sys.stdout.write(json.dumps(kw, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def small(img):
    import cv2
    return cv2.GaussianBlur(cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (W, H), interpolation=cv2.INTER_AREA), (3, 3), 0).astype("float32")


def area(cam):
    """where movement counts: the own property, otherwise the search area, otherwise everything. The public area only if the user
    has confirmed that it stays visible: lettering of passing vehicles"""
    import cv2
    import numpy as np
    points = lambda poly: [np.array([[int(round(x * W)), int(round(y * H))] for x, y in poly], np.int32)]  # noqa: E731
    m = np.zeros((H, W), np.uint8)
    if cam.get("ground"):
        cv2.fillPoly(m, points(cam["ground"]), 1)
    else:
        x, y, w, h = worker.roi_pixels(cam.get("roi"), W * 16, H * 16)
        if (cam.get("roi") or {}).get("poly"):
            cv2.fillPoly(m, points(cam["roi"]["poly"]), 1)
        else:
            m[y // 16:(y + h + 15) // 16, x // 16:(x + w + 15) // 16] = 1
    for poly in cam.get("hide") or []:
        cv2.fillPoly(m, points(poly), 1 if cam.get("hide_show") else 0)
    m[:H // 20], m[-(H // 20):] = 0, 0                          # clock and name of the camera
    return m.astype(bool)


class Motion:
    """compares with a slowly learned background. Something counts if it is big enough in two of three pictures"""

    def __init__(self, mask, level=2, wide=None):
        """wide: where even something much smaller is noticed (stir), usually the whole visible picture"""
        self.mask, self.limit, self.wide = mask, LEVELS.get(level, LEVELS[2]) * W * H, mask if wide is None else wide
        self.back, self.hits, self.stir = None, 0, True

    def step(self, now):
        import cv2
        import numpy as np
        self.stir = True                                       # unless it is certain that nothing has changed
        if self.back is None or not self.mask.any():
            self.back = now.copy()
            return False
        d = now - self.back
        d -= np.median(d[self.mask])                           # a cloud changes everything a little
        hot = ((np.abs(d) > 20) & self.mask).astype(np.uint8)
        if hot.sum() > 0.5 * self.mask.sum():                  # light switched, day/night mode, camera turned
            self.back, self.hits = now.copy(), 0
            return False
        def largest(x):
            if not x.any():
                return 0
            _n, _l, stats, _c = cv2.connectedComponentsWithStats(cv2.morphologyEx(x, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)))
            return stats[1:, cv2.CC_STAT_AREA].max() if len(stats) > 1 else 0
        big = largest(hot)
        self.stir = bool(max(big, largest(((np.abs(d) > 15) & self.wide).astype(np.uint8))) >= self.limit / 3)
        self.back += 0.1 * (now - self.back)
        self.hits = (self.hits << 1 | int(big >= self.limit)) & 7
        if bin(self.hits).count("1") >= 2:
            self.back, self.hits = None, 0
            return True
        return False


class Turned:
    """tells once when the camera has turned or zoomed and stands still again"""

    def __init__(self):
        self.base, self.new, self.since = None, None, 0

    def step(self, view, now):
        if self.base is None or presence.same_view(view, self.base):
            self.base, self.new = view, None                   # follows the light slowly
            return False
        if self.new is None or not presence.same_view(view, self.new):
            self.since = now
        self.new = view
        if now - self.since < STILL_S:
            return False
        self.base, self.new = view, None
        return True


def pictures(cam):
    """-> (small colour picture, function for the whole picture). JPEGs are decoded at a quarter: a fraction of the work"""
    import cv2
    import numpy as np
    src = worker.open_camera(cam)

    def one():
        if not isinstance(src, worker.HttpCamera):
            img = src.grab()
            return img, lambda: img
        data = src.fetch()
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_REDUCED_COLOR_4) if data else None
        if img is None:
            raise worker.CameraError("Die Kamera-Adresse liefert kein Bild (JPEG erwartet)")
        return worker.cover(img, cam), lambda: src.decode(data)
    return src, one


def look(cam):
    motion = (cam.get("motion") or {}).get("on")
    sharp = (cam.get("focus") or {}).get("watch")
    due, said, turned = time.time() + SHARP_FIRST_S, None, Turned()
    stir, beat = time.time(), 0
    wide = area({k: v for k, v in cam.items() if k not in ("ground", "roi")}) if motion else None
    while True:
        src, wait = None, RETRY_S
        try:
            m = Motion(area(cam), int(cam["motion"].get("level") or 2), wide) if motion else None
            src, one = pictures(cam)
            while True:
                t0 = time.time()
                if motion or sharp:
                    img, whole = one()
                    if said != "":
                        said = ""
                        say(type="state", id=cam["id"], ok=True, text="läuft")
                    if sharp and turned.step([int(v) for v in worker.view_of(img)], t0):
                        say(type="turned", id=cam["id"])
                        due = max(due, t0 + 90)                # the camera focuses first
                    hit = m.step(small(img)) if m else False
                    if m and (m.stir and t0 - stir > BEAT_S or t0 - beat >= BEAT_S):
                        beat = t0
                        say(type="beat", id=cam["id"], ts=round(t0, 1), stir=round(t0 if m.stir else stir, 1))
                    stir = t0 if m and m.stir else stir
                    if hit:
                        say(type="motion", id=cam["id"])
                        time.sleep(PAUSE_S)
                        continue
                    if sharp and t0 >= due and not (m and m.hits):
                        full = whole()
                        value, night = worker.sharpness(full, cam)
                        light = (worker.clearness(full, cam) or (0, ""))[1]
                        due = time.time() + SHARP_S
                        if value:
                            say(type="sharp", id=cam["id"], value=value, night=night, light=light, view=src.view)
                pause = HOT_S if m and m.hits else IDLE_S if motion else 10
                time.sleep(max(0.2, pause - (time.time() - t0)))
        except worker.CameraError as e:
            text = worker.mask(e, cam)
            wait = DENIED_S if "Passwort" in text and "Videostrom" not in text else RETRY_S      # the camera would lock the user
        except Exception as e:  # noqa: BLE001
            text = "Fehler: %s" % type(e).__name__
        finally:
            if src:
                src.close()
        if text != said:
            said = text
            say(type="state", id=cam["id"], ok=False, text=text)
        time.sleep(wait)


def main():
    if hasattr(os, "nice"):
        os.nice(15)
    import cv2
    cv2.setNumThreads(1)
    for cam in json.loads(sys.stdin.buffer.readline().decode("utf-8"))["cameras"]:
        threading.Thread(target=look, args=(cam,), daemon=True).start()
    sys.stdin.buffer.read()                                    # until the service ends
    os._exit(0)


if __name__ == "__main__":
    main()
