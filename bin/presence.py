# -*- coding: utf-8 -*-
"""Arrival and departure of the own vehicles, decided at the end of a scan from where a plate was seen first and last.

A plate that disappears is no proof of a departure: a garage door may hide it. Therefore a "garage" area can be marked;
a car last seen inside it stays present. No evidence (camera turned, too dark) never changes anything.
Positions are fractions of the picture (centre of the plate), so they do not depend on the resolution.
"""
VIEW_SAME = 0.6          # correlation of two small pictures above which the camera looks at the same place


def inside(pos, zone):
    """zone: rectangle {"x", "y", "w", "h"} or polygon [[x, y], ...]"""
    if isinstance(zone, list):
        if not pos or len(zone) < 3:
            return False
        hit = False
        for (x1, y1), (x2, y2) in zip(zone, zone[1:] + zone[:1]):
            if (y1 > pos[1]) != (y2 > pos[1]) and pos[0] < (x2 - x1) * (pos[1] - y1) / float(y2 - y1) + x1:
                hit = not hit
        return hit
    return bool(zone and pos) and zone["x"] <= pos[0] <= zone["x"] + zone["w"] and zone["y"] <= pos[1] <= zone["y"] + zone["h"]


def moved(a, b, width):
    """more than half a plate width"""
    return bool(a and b) and ((a[0] - b[0]) ** 2 + ((a[1] - b[1]) * 0.5625) ** 2) ** 0.5 > max(0.01, 0.5 * width)


def same_view(a, b):
    """compares two small grey pictures (lists of the same length); brightness does not matter"""
    if not a or not b or len(a) != len(b):
        return False
    ma, mb = sum(a) / float(len(a)), sum(b) / float(len(b))
    va, vb = sum((x - ma) ** 2 for x in a), sum((y - mb) ** 2 for y in b)
    return va > 0 and vb > 0 and sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5 >= VIEW_SAME


class Track:
    """where one vehicle was seen during a scan"""

    def __init__(self, pos, width):
        self.first, self.last, self.width, self.moved, self.visible = pos, pos, width, False, False

    def add(self, pos, width):
        self.last, self.width = pos, width
        self.moved = self.moved or moved(self.first, pos, width)


def decide(state, track, zone, view_ok, ground=None):
    """state: {"present": None|0|1, "pos": [x, y], "missing": n} -> ("arrived"|"left"|"", new state)
    ground: the own property as polygon. A car that stands outside, on the road, is not at home"""
    new = dict(state)
    present, zone = state.get("present"), zone or None
    if track:
        new.update(pos=list(track.last), width=track.width, missing=0)
        started, ended = inside(track.first, zone), inside(track.last, zone)
        if track.visible and (not ground or inside(track.last, ground)) or ended:
            new["present"] = 1
            if present == 0 or present is None and track.moved:
                return "arrived", new
            # drove in although it counted as present: the departure before was missed
            if present == 1 and track.moved and zone and not started and ended and inside(state.get("pos"), zone):
                return "arrived", new
            return "", new
        if track.moved:
            new["present"] = 0
            if present == 1 or present is None and (started or not zone) or present == 0 and started:
                return "left", new
            return "", new
        view_ok, new["missing"] = True, state.get("missing", 0)       # stood still and vanished: somebody may be in front of it
    if present == 1 and view_ok and new.get("pos") and not inside(new["pos"], zone):
        new["missing"] = state.get("missing", 0) + 1
        if new["missing"] >= 2:                           # two scans in a row: not only hidden behind somebody
            new.update(present=0, missing=0)
            return "left", new
    return "", new
