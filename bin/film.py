# -*- coding: utf-8 -*-
"""Pictures of a drive. While something as big as a car moves, bin/flash.py puts several pictures a second from the video onto the RAM disk;
bin/worker.py reads them as soon as it has time and deletes each one at once. A plate that can be seen only for a moment is found this way.
The names say when it was and where something moved: <camera>_<milliseconds>_<x>_<y>_<w>_<h>.jpg (thousandths of the picture).
"""
import os
import re

EVERY_S, SLOW_S, FULL = 0.2, 0.5, 40           # five pictures a second, fewer when many are waiting to be read
MOST, KEEP_S = 90, 600                         # never more on the RAM disk, never longer
SMALL, LARGE = 0.03, 0.7                       # size of what moves, as part of the picture
AFTER_S = (0.6, 1.6)                           # and two more when it stands still: nothing is blurred then
STEP, SAME_S = 0.06, 20                        # how much nearer or farther counts as a direction; a longer rest separates two drives
NAME = re.compile(r"^([a-z0-9_]{1,20})_(\d{13})_(\d{1,4})_(\d{1,4})_(\d{1,4})_(\d{1,4})\.jpg$")


def name(cid, ts, box):
    return "%s_%013d_%d_%d_%d_%d.jpg" % ((cid, int(ts * 1000)) + tuple(max(0, min(1000, int(round(1000 * v)))) for v in box))


def waiting(folder, cid=""):
    """-> [(time, box, path)], the oldest first"""
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for n in names:
        m = NAME.match(n)
        if m and (not cid or m.group(1) == cid):
            out.append((int(m.group(2)) / 1000.0, tuple(int(v) / 1000.0 for v in m.groups()[2:]), os.path.join(folder, n)))
    return sorted(out)


def tidy(folder, before):
    for ts, _box, path in waiting(folder):
        if ts < before:
            try:
                os.remove(path)
            except OSError:
                pass


class Collector:
    """gets every picture of the video, keeps those on which something drives"""

    def __init__(self, folder, cid):
        self.folder, self.cid, self.old, self.last, self.box, self.after = folder, cid, [], 0, None, []
        self.new, self.things = 0, []                          # what moved in the last minutes [(time, box)]
        if folder:                                             # "": only notices what moves, keeps no pictures
            os.makedirs(folder, mode=0o700, exist_ok=True)

    def feed(self, t, img):
        """-> number of pictures that wait to be read, 0 = nothing new"""
        import worker
        n = 0
        if t - self.last >= EVERY_S - 0.02:                    # the pictures of the video do not come exactly on time
            now = worker.small(img)
            before = next((s for ts, s in reversed(self.old) if t - ts >= 0.35), None)
            self.old = [x for x in self.old if t - x[0] < 1] + [(t, now)]
            thing = worker.moving_object(before, now, True) if before is not None else None
            if thing and not SMALL <= thing[2] * thing[3] <= LARGE:
                thing = None
            self.things = [x for x in self.things if t - x[0] < 120] + ([(t, thing)] if thing else [])
            if not self.folder:
                self.last = t
                return 0
            wait = SLOW_S if len(waiting(self.folder, self.cid)) >= FULL else EVERY_S
            if thing and t - self.last >= wait - 0.02:
                self.box, self.after = thing, [t + s for s in AFTER_S]
                n = self.save(t, img)
            elif not thing and self.after and t >= self.after[0]:
                self.after.pop(0)
                n = self.save(t, img)
        return n

    def save(self, t, img):
        import cv2
        self.last = t
        if len(waiting(self.folder, self.cid)) >= MOST:
            return 0
        ok, data = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])
        path = os.path.join(self.folder, name(self.cid, t, self.box))
        try:
            fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(data.tobytes() if ok else b"")
            os.replace(path + ".tmp", path)
        except OSError:
            return 0
        self.new += 1
        return self.new


def choose(files, read, hits):
    """which picture next? Around one on which an own plate was found, otherwise the one farthest from all that have been read"""
    near = [f for f in files if any(abs(f[0] - h) <= 1.5 for h in hits)]
    if near:
        return min(near, key=lambda f: min(abs(f[0] - h) for h in hits))
    if not read:
        return files[len(files) // 2]
    return max(files, key=lambda f: min(abs(f[0] - r) for r in read))


def centre(area):
    p = area.get("poly") or [[area["x"], area["y"]], [area["x"] + area["w"], area["y"]], [area["x"] + area["w"], area["y"] + area["h"]], [area["x"], area["y"] + area["h"]]]
    return sum(x for x, _ in p) / float(len(p)), sum(y for _, y in p) / float(len(p))


def direction(things, areas):
    """things: [(time, box)] of one drive, areas: garage, carport ... -> ("near" or "away", area) or ("", None)
    Only what is nearly as big as the biggest thing counts: the driver who walks to the door has no direction"""
    if not areas or len(things) < 3:
        return "", None
    big = max(b[2] * b[3] for _t, b in things)
    way = [(b[0] + b[2] / 2.0, b[1] + b[3] / 2.0) for _t, b in sorted(things) if b[2] * b[3] >= 0.4 * big]
    if len(way) < 3:
        return "", None
    n = max(1, len(way) // 4)
    mid = lambda ps: (sorted(p[0] for p in ps)[len(ps) // 2], sorted(p[1] for p in ps)[len(ps) // 2])  # noqa: E731
    a, b = mid(way[:n]), mid(way[-n:])
    far = lambda p, z: ((p[0] - z[0]) ** 2 + ((p[1] - z[1]) * 0.5625) ** 2) ** 0.5  # noqa: E731
    rows = [(far(a, centre(z)), far(b, centre(z)), z) for z in areas]
    start, end, z = min(rows, key=lambda r: min(r[0], r[1]))   # the area the drive began or ended at
    return ("near", z) if start - end >= STEP else ("away", z) if end - start >= STEP else ("", None)


def drive(things, at, before=60, after=60):
    """what belongs to the drive around this time: a long rest separates it from the next one"""
    out = []
    for t, b in sorted(things):
        if at - before <= t <= at + after:
            if out and t - out[-1][0] > SAME_S:
                if abs(out[-1][0] - at) <= abs(t - at):
                    break
                out = []
            out.append((t, b))
    return out
