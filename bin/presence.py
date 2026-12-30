# -*- coding: utf-8 -*-
"""Arrival and departure of the own vehicles, decided at the end of a scan from where a plate was seen first and last.

A plate that disappears is no proof of a departure: a garage door may hide it. Therefore a "garage" area can be marked;
a car last seen inside it stays present. No evidence (camera turned, too dark) never changes anything.
Positions are fractions of the picture (centre of the plate), so they do not depend on the resolution.
"""
TURN_S, OUT_S = 180, 300 # one drive in or out; standing in front of the garage after coming out
STILL_S = 600            # a parked car that cannot be read any more, although nothing has moved at its place, counts as gone only after this
PLACE_SAME = 0.85        # the same for a parking place; measured: the same car 0.95 and more, other places up to 0.4
VIEW_SAME = 0.6          # correlation of two small pictures above which the camera looks at the same place


def inside(pos, zone):
    """zone: polygon [[x, y], ...], or an area {"x", "y", "w", "h"} whose "poly" holds its corners; without one it is a rectangle"""
    if isinstance(zone, dict) and zone.get("poly"):
        zone = zone["poly"]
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


def back(state, track):
    """the car stands exactly where it had vanished without being seen driving: it was never away"""
    if not track or track.moved or state.get("present") != 0 or not state.get("unseen") or not state.get("pos"):
        return False
    a, b = state["pos"], track.last
    return ((a[0] - b[0]) ** 2 + ((a[1] - b[1]) * 0.5625) ** 2) ** 0.5 <= 0.25 * track.width


def same_place(a, b):
    """small pictures of a parking place (worker.place): does the same car still stand there? Blackened parts do not count"""
    if not a or not b or len(a) != len(b):
        return False
    both = [(x, y) for x, y in zip(a, b) if x > 0 and y > 0]
    return len(both) >= 0.6 * len(a) and same_view([x for x, _ in both], [y for _, y in both], PLACE_SAME)


def same_view(a, b, limit=VIEW_SAME):
    """compares two small grey pictures (lists of the same length); brightness does not matter"""
    if not a or not b or len(a) != len(b):
        return False
    ma, mb = sum(a) / float(len(a)), sum(b) / float(len(b))
    va, vb = sum((x - ma) ** 2 for x in a), sum((y - mb) ** 2 for y in b)
    return va > 0 and vb > 0 and sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5 >= limit


class Track:
    """where one vehicle was seen during a scan"""

    def __init__(self, pos, width):
        self.first, self.last, self.width, self.moved, self.visible = pos, pos, width, False, False

    def add(self, pos, width):
        self.last, self.width = pos, width
        self.moved = self.moved or moved(self.first, pos, width)


def distance(pos, zone):
    """from a position to the middle of an area"""
    return ((pos[0] - zone["x"] - zone["w"] / 2.0) ** 2 + ((pos[1] - zone["y"] - zone["h"] / 2.0) * 0.5625) ** 2) ** 0.5


def gap(pos, zone):
    """from a position to the nearest edge of an area, 0 inside"""
    if zone.get("poly"):
        p = zone["poly"]
        return 0.0 if inside(pos, p) else min(segment(pos, a, b) for a, b in zip(p, p[1:] + p[:1]))
    x, y = max(zone["x"] - pos[0], 0, pos[0] - zone["x"] - zone["w"]), max(zone["y"] - pos[1], 0, pos[1] - zone["y"] - zone["h"])
    return (x ** 2 + (y * 0.5625) ** 2) ** 0.5


def segment(pos, a, b):
    """from a position to the line between two points"""
    ax, ay, bx, by, x, y = a[0], a[1] * 0.5625, b[0], b[1] * 0.5625, pos[0], pos[1] * 0.5625
    n = (bx - ax) ** 2 + (by - ay) ** 2
    t = min(1.0, max(0.0, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / n)) if n else 0.0
    return ((x - ax - t * (bx - ax)) ** 2 + (y - ay - t * (by - ay)) ** 2) ** 0.5


def road(pos, ground):
    """from a position to the border between property and road; the edge of the picture is no border"""
    best = 9.0
    for a, b in zip(ground, list(ground[1:]) + [ground[0]]):
        if any(a[i] <= 0.02 and b[i] <= 0.02 or a[i] >= 0.98 and b[i] >= 0.98 for i in (0, 1)):
            continue
        best = min(best, segment(pos, a, b))
    return best


def garage_for(zones, track, state):
    """several garages: the one that matters for this car now"""
    for pos in (track and track.last, track and track.first, state.get("pos")):
        for z in zones:
            if inside(pos, z):
                return z
    pos = track.last if track else state.get("pos")
    return min(zones, key=lambda z: gap(pos, z)) if zones and pos else zones[0] if zones else None


def direction(track, zone, ground):
    """"in" = from the road onto the property or towards the garage, "out" = the other way, "" = cannot be told"""
    if not track or not track.moved or not ground:
        return ""
    a, b = inside(track.first, ground), inside(track.last, ground)
    if a != b:
        return "in" if b else "out"
    if a and isinstance(zone, dict):
        # a road that is blackened cannot be seen: who vanishes near it, after driving towards it, has left
        near = road(track.last, ground)
        if near < gap(track.last, zone) and road(track.first, ground) - near > track.width:
            return "out"
        d = distance(track.first, zone) - distance(track.last, zone)
        return "in" if d > track.width else "out" if d < -track.width else ""
    return ""


def decide(state, track, zone, view_ok, ground=None, gate=False, now=0, contact=False, opens=(), drove=True, street=False):
    """state: {"present": None|0|1, "pos": [x, y], "missing": n, "hidden": in the garage} -> ("arrived"|"left"|"", new state)
    ground: the own property as polygon. A car that stands outside, on the road, is not at home.
    gate: the contact of the garage door has changed during this scan or shortly before.
    contact: there is such a contact at all, so "not moved" means something.
    opens: carports and parking places: a car there is seen all the time, no door can hide it.
    drove: something as big as a car has moved at its place lately. Otherwise an unreadable plate proves nothing for a while.
    street: parked on the road it is here, too.
    A car that has gone into the garage stays present without being seen until it is seen leaving"""
    new = {k: v for k, v in state.items() if k not in ("went", "gate", "lost")}
    present, zone = state.get("present"), zone or None
    hidden = bool(present and (state.get("hidden") or inside(state.get("pos"), zone)))
    fresh = now - state.get("since", 0) < TURN_S              # has only just arrived or left: still the same drive

    def garage(event=""):
        new.update(present=1, hidden=True, missing=0)
        return event, new

    def gone(event="left"):
        new.update(present=0, missing=0)
        new.pop("hidden", None)
        new.pop("out", None)
        return event, new

    if track:
        new.pop("unseen", None)
        new.update(pos=list(track.last), width=track.width, missing=0)
        started, ended = inside(track.first, zone), inside(track.last, zone)
        reached = any(inside(track.last, o) and not inside(track.first, o) for o in opens)
        if track.visible and (not ground or street or inside(track.last, ground)) or ended or reached:
            new["present"] = 1
            new.pop("hidden", None)
            if state.get("hidden") and not ended:
                new["out"] = now                               # came out of the garage and stands in front of it
            if present == 0 or present is None and track.moved:
                return "arrived", new
            # drove in although it counted as present: the departure before was missed
            if present == 1 and track.moved and zone and not started and ended and inside(state.get("pos"), zone):
                return "arrived", new
            return "", new
        if track.moved:
            way = direction(track, zone, ground)
            # A parked car that crosses the yard comes nearer to the garage, too: only the door, or vanishing right in front of it, proves more
            if way == "in" and present == 1 and not hidden and not gate and zone and inside(track.first, ground) and (contact or gap(track.last, zone) > track.width):
                new["went"] = now                              # the garage door may still close behind it
                return gone()
            if way == "in" and not (present == 0 and fresh):
                return garage("" if present else "arrived")
            if not way and not started and gate:
                if present == 0 and not fresh:
                    return garage("arrived")
                if present == 1 and not hidden and now - state.get("out", 0) >= OUT_S:
                    return garage()
            if present == 0 and not started and not way and not fresh:
                new["went"] = now                              # the garage door may still close behind it
            if present == 1 or present is None and (started or not zone or way == "out") or present == 0 and started:
                return gone()
            return gone("")
        view_ok, new["missing"] = True, state.get("missing", 0)       # stood still and vanished: somebody may be in front of it
    elif present == 0 and gate and state.get("went") and now - state["went"] < TURN_S:
        return garage("arrived")
    if present == 0 and not track and state.get("went") and now - state["went"] < TURN_S:
        new["went"] = state["went"]
    if present == 1 and view_ok and new.get("pos") and not inside(new["pos"], zone) and not new.get("hidden"):
        new["missing"] = state.get("missing", 0) + 1
        by_gate = (gate or state.get("gate")) and now - state.get("out", 0) >= OUT_S
        new["lost"] = state.get("lost") or now
        if new["missing"] >= 2 and (drove or now - new["lost"] >= STILL_S):      # two scans in a row: not only hidden behind somebody
            new.pop("lost")
            if by_gate:
                return garage()
            new["unseen"] = now
            return gone()
        if by_gate:
            new["gate"] = True
    elif present == 1 and not track and state.get("gate") and new.get("missing"):
        new["gate"] = True                                     # it has become dark meanwhile: decided when the camera sees the same as before
    return "", new
