#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Watches the video of a camera for a headlight flash (two or three short flashes, then rest). Own process in the plugin's environment.

One JSON request on stdin (camera, seconds, out), JSON lines on stdout:
  {"type": "ready", "size": [w, h]}   {"type": "flash", "n": 2, "ts": ..., "pos": [x, y], "grey": false, "weak": false, "car": true, "road": false}   {"type": "end", "fps": 14.2}
  {"type": "film"}: pictures of something that drives are waiting on the RAM disk, only if the request names a folder in "film"
weak: too little light for a headlight flash (lamps that flicker). car: something as big as a car drove there shortly before.
road: the light is on the public road, only told if the request asks for it ("road"): a car that has just left may close the door behind it.
It decides nothing: a flash can be imitated by everybody.

Told apart from
  lamps that flicker: too weak, or at a place the service has told ("lamps")     cars on the road: light outside the own ground
  a car that drives past: its two headlights light up a place one after the other, but the light is never gone
  the camera changing between its grey night picture and colour: nothing counts across that change
  indicator / hazard lights: orange, or they go on blinking     garage light, sun, camera exposure: one step, not two short pulses
In grey night pictures there is no colour: two blinks of the hazard lights (unlocking) look the same there -> "grey".
"""
import json
import os
import queue
import sys
import threading
import time

import numpy as np

W, H = 96, 54                  # the picture is reduced to these cells
WINDOW_S, QUIET_S = 4.5, 0.9   # what is looked at, and how long it has to be quiet afterwards
ON_S, GAP_S = (0.05, 1.1), (0.08, 1.2)
RISE = 28                      # brighter by this much (0-255) counts as "on"
STRONG = 45                    # so much for a headlight flash. A lamp in the carport flickered by 28 to 43 (2026-12-30), a real flash in the dark had 53 (2026-12-31)
MIN_CELLS = 5
DARK = 0.7                     # so much of the light may be left between two flashes: up to 0.3 when a car flashes, about 1 when it only drives past with its lights on
GREY = (1, 4)                  # difference between red and blue: below it is a grey night picture, above it surely one in colour
LAMP = (0.06, 0.09)            # so far around a lamp nothing counts (part of the width and height)
CAR_S, CAR_EDGE = 120, 0.05    # something big has driven there within this time, with a margin around it
CAR_SIZE = 0.05                # part of the picture. The light of a car that is still round the corner moved 0.03 on a parked van (2026-12-31)
LIVE_S = 1.0                   # so often a picture for the page on the phone
STALL_S, OPEN_MAX = 3.0, 3        # no picture for so long: open the video anew; so many failures in a row end it


class Flash:
    """feed(time, small BGR picture W x H) -> None or a dict"""

    def __init__(self, visible=None, own=None, lamps=(), road=False, strong=STRONG, dark=DARK):
        """visible: cells that are not blackened (public area); own: cells of the own ground; None = all; road: also tell flashes outside of it
        strong, dark: the loosest values of all kinds of light, the service knows which one counts"""
        self.strong, self.dark = strong, dark
        self.seen = np.ones((H, W), bool) if visible is None else visible
        self.own = self.seen if own is None else own & self.seen
        self.road = self.seen & ~self.own if road else np.zeros((H, W), bool)
        self.t, self.f, self.checked, self.block, self.told = [], [], 0, 0, 0
        self.without(lamps)

    def without(self, lamps):
        """places [x, y] that keep flickering"""
        y, x = np.mgrid[0:H, 0:W]
        self.lamps, self.good = list(lamps), self.own | self.road
        for lx, ly in lamps:
            self.good &= (((x + .5) / W - lx) / LAMP[0]) ** 2 + (((y + .5) / H - ly) / LAMP[1]) ** 2 > 1

    def feed(self, t, bgr):
        f = np.asarray(bgr, dtype=np.uint8)
        grey = f.max(axis=2).astype(np.int16)                  # orange and blue light count as bright, too
        grey = grey - np.int16(np.median(grey[self.seen]))     # the camera adjusts its exposure
        g = grey                                               # neighbours: the car rolls on between two flashes
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                g = np.maximum(g, np.roll(np.roll(grey, dy, 0), dx, 1))
        self.t.append(t)
        colour = float(np.abs(f[self.seen][:, 2].astype(np.int16) - f[self.seen][:, 0]).mean())
        self.f.append((f, grey, g, colour))                     # worked out once for each picture, not again for each look
        while self.t[0] < t - WINDOW_S:
            self.t.pop(0)
            self.f.pop(0)
        if t - self.checked < 0.15 or t < self.block or len(self.t) < 10 or t - self.t[0] < 1.6:
            return None
        self.checked = t
        if min(x[3] for x in self.f) < GREY[0] and max(x[3] for x in self.f) > GREY[1]:                    # the camera has changed between night and day picture: everything became brighter or darker
            return None
        hit = self.look(self.strong)
        if not hit and self.road.any():
            hit = self.look(self.strong, True)
        if not hit and t >= self.told:
            hit = self.look(RISE)
            if hit:                                             # goes on looking: a real flash may follow at once
                self.told = t + WINDOW_S + 0.1              # not the same one again
                return dict(hit, weak=True)
        if hit:
            hit["weak"] = False
            self.block = t + 2.5                                # the same flash is reported once
            self.t, self.f = [], []
        return hit

    def look(self, rise, road=False):
        good, home = self.good & (self.road if road else self.own), self.road if road else self.own
        g = np.stack([x[2] for x in self.f])
        top = g.max(axis=0)
        some = (top - g.min(axis=0) > rise) & good        # nearly everywhere nothing has become brighter: no need to look closer there
        if some.sum() < MIN_CELLS:
            return None
        low = top.astype(float)
        low[some] = np.percentile(g[:, some], 35, axis=0)
        on = g > low + np.maximum(rise, 0.45 * (top - low))
        step = np.diff(on.astype(np.int8), axis=0)
        ups = (step == 1).sum(axis=0)
        cells = (ups >= 2) & (ups <= 8) & ~on[0] & ~on[-1] & good
        if cells.sum() < MIN_CELLS:
            return None
        t, f, grey = np.array(self.t), np.stack([x[0] for x in self.f]).astype(np.int16), np.stack([x[1] for x in self.f])
        # the cells that blink together
        groups = {}
        for y, x in zip(*np.nonzero(cells)):
            groups.setdefault(on[:, y, x].tobytes(), []).append((y, x))
        best = max(groups.values(), key=len)
        ref = on[:, best[0][0], best[0][1]]
        same = cells & ((on != ref[:, None, None]).mean(axis=0) < 0.07)
        if same.sum() < MIN_CELLS:
            return None
        s = on[:, same].mean(axis=1) > 0.5
        edge = np.diff(s.astype(np.int8))
        up, down = np.nonzero(edge == 1)[0] + 1, np.nonzero(edge == -1)[0] + 1
        if s[0] or s[-1] or not 2 <= len(up) <= 3 or len(up) != len(down):
            return None                                        # one step, or it goes on blinking
        lasts, gaps = t[down] - t[up], t[up[1:]] - t[down[:-1]]
        if lasts.min() < ON_S[0] or lasts.max() > ON_S[1] or gaps.min() < GAP_S[0] or gaps.max() > GAP_S[1]:
            return None
        if t[-1] - t[down[-1]] < QUIET_S or t[up[0]] - t[0] < 0.3:
            return None
        plain = grey - np.percentile(grey, 35, axis=0)         # every flash is a patch of light, not one noisy cell
        if min(int((plain[a:b][:, same].mean(axis=0) > 0.6 * rise).sum()) for a, b in zip(up, down)) < MIN_CELLS - 1:
            return None
        ys, xs = np.nonzero(same)
        # colour of the added light, only where the picture is not simply white
        add = f[s][:, same].mean(axis=0) - f[~s][:, same].mean(axis=0)
        full = f[s][:, same].max(axis=2).mean(axis=0) > 245
        part = add[~full] if (~full).sum() >= 3 else add
        blue, green, red = [float(v) for v in part.mean(axis=0)]
        colourless = float(np.mean([x[3] for x in self.f])) < 1.5
        if not colourless and (blue < 0.45 * red or green < 0.75 * red and blue < 0.6 * red):
            return None                                        # orange: indicator
        more = np.where(self.seen, grey[s].mean(axis=0) - grey[~s].mean(axis=0), -999)
        y0, x0 = max(0, ys.min() - 8), max(0, xs.min() - 12)   # where the light comes from: a car on the road also lights up the drive
        part = more[y0:ys.max() + 9, x0:xs.max() + 13]
        cy, cx = np.nonzero(part >= 0.8 * part.max())
        if not home[y0 + int(round(cy.mean())), x0 + int(round(cx.mean()))]:
            return None
        # two headlights that pass a place one after the other look like two flashes there. But then the light is just beside it in between
        wide = np.zeros((H, W), bool)
        wide[max(0, ys.min() - 14):ys.max() + 15, max(0, xs.min() - 30):xs.max() + 31] = True
        light = np.clip(plain[:, wide & self.seen] - 12, 0, None).sum(axis=1)
        dark = max(float(np.median(light[a:b])) / max(1.0, min(float(np.median(light[up[i]:a])), float(np.median(light[b:down[i + 1]]))))
                   for i, (a, b) in enumerate(zip(down[:-1], up[1:])))
        if dark > self.dark:
            return None
        return {"n": int(len(up)), "dark": round(dark, 2), "ago": float(t[-1] - t[up[0]]), "at": int(up[0]), "pos": [round(float(xs.mean()) / W, 3), round(float(ys.mean()) / H, 3)],
                "cells": int(same.sum()), "grey": bool(colourless), "road": road, "rise": int(np.median((g.max(axis=0) - low)[same]))}


LIGHTS, FILM = 15, 10                     # pictures a second: for the flash (eight are enough), only for the pictures of a drive


def at_car(things, start, pos):
    """things: [(time, box)] that moved. Before the flash: the light itself is a change of the picture, too"""
    n = sum(1 for t, (x, y, w, h) in things if start - CAR_S <= t <= start - 0.3
            and w * h >= CAR_SIZE and x - CAR_EDGE <= pos[0] <= x + w + CAR_EDGE and y - CAR_EDGE <= pos[1] <= y + h + CAR_EDGE)
    return n >= 2


def cells(cam, shape, worker):
    """-> (cells that are not blackened, cells of the own ground)"""
    import cv2
    white = lambda: np.full(shape, 255, np.uint8)  # noqa: E731
    fine = lambda img: cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)[:, :, 0] > 250  # noqa: E731
    seen, own = fine(worker.cover(white(), cam)), worker.cover(white(), dict(cam, hide_show=0))
    if cam.get("ground"):
        only = np.zeros(shape, np.uint8)
        z = cam["ground"]
        p = z if isinstance(z, list) else z.get("poly") or [[z["x"], z["y"]], [z["x"] + z["w"], z["y"]], [z["x"] + z["w"], z["y"] + z["h"]], [z["x"], z["y"] + z["h"]]]
        cv2.fillPoly(only, [np.array([[int(round(x * shape[1])), int(round(y * shape[0]))] for x, y in p], np.int32)], (255, 255, 255))
        own = np.minimum(own, only)
    own = fine(own)
    seen = seen if seen.any() else None
    return seen, own if own.any() else None


def say(**kw):
    sys.__stdout__.write(json.dumps(kw) + "\n")
    sys.__stdout__.flush()


class Video:
    """reads in its own thread: a stream that hangs (the camera switches between day and night) is given up and opened anew"""

    def __init__(self, open_it, stall=STALL_S):
        self.open_it, self.stall, self.src, self.fails, self.again = open_it, stall, None, 0, 0
        self.start()

    def start(self):
        self.src = self.open_it()                              # raises if it cannot be opened
        self.q = queue.Queue(20)                               # more would only take memory
        threading.Thread(target=self._read, args=(self.src, self.q), daemon=True).start()

    @staticmethod
    def _read(src, q):
        while True:
            got = src.next()
            try:
                q.put(got, timeout=30)
            except queue.Full:
                return                                         # nobody listens any more
            if got is None:
                return

    def next(self, error):
        """-> (time, picture), None = just opened anew; raises the given error when that fails several times"""
        try:
            got = self.q.get(timeout=self.stall)
        except queue.Empty:
            got = None
        if got is not None:
            self.fails = 0
            return got
        while True:
            self.fails += 1
            if self.fails > OPEN_MAX:
                raise error("Videostrom abgebrochen")
            try:
                self.start()
                self.again += 1
                return None
            except error:
                time.sleep(1)


def longer(state):
    """the service tells that it is to look longer: {"until": time}, and that somebody is coming who may flash: "flash": true"""
    for raw in sys.stdin.buffer:
        try:
            m = json.loads(raw.decode("utf-8"))
            state["lamps"] = m.get("lamps", state.get("lamps"))
            state["flash"] = state.get("flash") or m.get("flash") is True
            state["until"] = max(state["until"], float(m["until"]))
        except (ValueError, KeyError, TypeError, AttributeError):
            pass


def main():
    req = json.loads(sys.stdin.buffer.readline().decode("utf-8"))
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import cv2
    import film
    import worker
    if hasattr(os, "nice"):
        os.nice(5)                                             # before the recognition: a missed picture cannot be read again
    cv2.setNumThreads(1)
    limits = {"strong": float(req.get("strong") or STRONG), "dark": float(req.get("dark") or DARK)}
    state = {"flash": req.get("flash", True), "lamps": req.get("lamps") or [], "road": bool(req.get("road"))}
    try:
        src = Video(lambda: worker.RtspCamera(req["camera"], every=True, rate=lambda: LIGHTS if state["flash"] else FILM))
    except worker.CameraError as e:
        say(type="end", error=worker.mask(e, req["camera"]), fps=0)
        return 1
    look, n, begin, error, img, hits = Flash(), 0, time.time(), "", None, 0
    state["until"] = begin + float(req["seconds"])
    threading.Thread(target=longer, args=(state,), daemon=True).start()
    drive, told, new = None, 0, False                          # collects pictures of the drive
    live = 0
    keep = []                                                  # (time, picture): the one with the light on is shown in the journal
    try:
        while time.time() < state["until"]:
            try:
                got = src.next(worker.CameraError)
            except worker.CameraError:
                error = "Videostrom abgebrochen"
                break
            if got is None:
                look, keep = Flash(look.seen, look.own, look.lamps, state["road"], **limits), []      # nothing may be compared across the gap
                continue
            t, img = got
            n += 1
            if n == 1:
                state["until"], begin = state["until"] + time.time() - begin, time.time()
                say(type="ready", size=[img.shape[1], img.shape[0]])
                look = Flash(*cells(req["camera"], img.shape, worker), state["lamps"], state["road"], **limits)
                if worker.turned(req["camera"], src.src.view):
                    req["out"] = ""                             # no picture: the public area would be on it
                drive = film.Collector("" if worker.turned(req["camera"], src.src.view) else req.get("film") or "", req["camera"]["id"])
            new = bool(drive and drive.feed(t, img)) or new
            if new and time.time() - told > 1:
                told, new = time.time(), False
                say(type="film")
            if req.get("live") and req.get("out") and time.time() - live >= LIVE_S:      # "out" is empty when the public area would be on it
                live = time.time()
                try:
                    worker.write_jpeg(cv2.resize(img, (960, int(img.shape[0] * 960.0 / img.shape[1]))), req["live"], 75)
                except (OSError, worker.CameraError):
                    pass
            if not state["flash"]:
                continue
            if state["lamps"] != look.lamps:
                look.without(state["lamps"])
            if not keep or t - keep[-1][0] >= 0.12:            # some small pictures: all of them would take a gigabyte
                keep.append((t, cv2.resize(img, (1280, int(img.shape[0] * 1280.0 / img.shape[1]))) if img.shape[1] > 1280 else img))
            while keep[0][0] < t - WINDOW_S:
                keep.pop(0)
            hit = look.feed(t, cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA))
            if hit:
                hit["car"] = at_car(drive.things, t - hit["ago"], hit["pos"])
            if hit and hit["weak"]:
                say(type="flash", ts=t - hit["ago"], need=int(limits["strong"]), **hit)
            elif hit:
                hits += 1
                on = t - hit["ago"] + 0.08
                best = min(keep, key=lambda k: abs(k[0] - on))[1]
                try:
                    if req.get("out"):
                        worker.write_jpeg(best, req["out"], 88)
                except (OSError, worker.CameraError):
                    pass
                say(type="flash", ts=t - hit["ago"], **hit)
        if new:
            say(type="film")
        if state["flash"] and not hits and img is not None and req.get("out"):    # what the camera saw instead
            try:
                worker.write_jpeg(img, req["out"], 88)
            except (OSError, worker.CameraError):
                pass
    finally:
        say(type="end", error=error, fps=round(n / max(0.1, time.time() - begin), 1), again=src.again)
        os._exit(0)                                            # a hanging video thread must not keep the process alive


if __name__ == "__main__":
    sys.exit(main())
