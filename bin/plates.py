# -*- coding: utf-8 -*-
"""Plates without any image library: normalising, comparing with the known vehicles, voting over several pictures."""
import re

# characters that OCR mixes up: compared as equal when "tolerant" is on
LOOKALIKE = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "B": "8", "S": "5", "Z": "2", "G": "6"})
UMLAUT = str.maketrans({"Ä": "A", "Ö": "O", "Ü": "U"})


def normalize(text):
    """'RI-123 AB' -> 'RI123AB' (upper case, letters and digits only)"""
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper().translate(UMLAUT))


def same(a, b, tolerant=True):
    a, b = normalize(a), normalize(b)
    if not a or not b:
        return False
    return a == b or (tolerant and a.translate(LOOKALIKE) == b.translate(LOOKALIKE))


def nearly(a, b):
    """same length and at most two characters read differently"""
    a, b = normalize(a).translate(LOOKALIKE), normalize(b).translate(LOOKALIKE)
    return bool(a) and len(a) == len(b) and sum(x != y for x, y in zip(a, b)) <= 2


# what a blurred or overexposed plate is mistaken for; wider than LOOKALIKE, therefore never enough to recognise a vehicle
BLURRED = ("MHNWK", "38B96", "BDRP8E", "17ITLJ", "CG60OQ", "S5689", "0ODQUC", "VYU", "FPE", "2Z7", "A4", "XK")


def misread(text, vehicles):
    """the own vehicle whose plate this very likely is: one or two characters differ, and only by ones that look alike.
    Good for not calling it a foreign vehicle, not good enough for recognising it"""
    t, hits = normalize(text), []
    for v in vehicles:
        p = normalize(v["plate"])
        if not v.get("enabled", True) or len(p) != len(t) or not t:
            continue
        diff = [(x, y) for x, y in zip(t, p) if x != y and x.translate(LOOKALIKE) != y.translate(LOOKALIKE)]
        if len(diff) <= 2 and all(any(x in g and y in g for g in BLURRED) for x, y in diff):
            hits.append(v)
    return hits[0] if len(hits) == 1 else None


def find_vehicle(text, vehicles, tolerant=True):
    """exact match first; a tolerant match only if it is unambiguous"""
    active = [v for v in vehicles if v.get("enabled", True)]
    for v in active:
        if same(text, v["plate"], False):
            return v
    if tolerant:
        hits = [v for v in active if same(text, v["plate"], True)]
        if len(hits) == 1:
            return hits[0]
    return None


class Vote:
    """Collects the readings of one scan. A plate counts once per picture."""

    def __init__(self, vehicles, min_hits=2, min_conf=0.85, tolerant=True):
        self.vehicles, self.tolerant = vehicles, tolerant
        self.min_hits, self.min_conf = max(1, int(min_hits)), float(min_conf)
        self.known, self.unknown, self.frames, self.weak = {}, {}, 0, 0

    def add(self, readings):
        self.frames += 1
        seen_k, seen_u = {}, {}
        for r in readings:
            text, conf = normalize(r.get("text")), float(r.get("conf") or 0)
            if not 4 <= len(text) <= 10:
                continue
            if conf < self.min_conf or float(r.get("weakest", conf)) < 0.5:
                self.weak += 1
                continue
            v = find_vehicle(text, self.vehicles, self.tolerant)
            box = seen_k if v else seen_u
            key = v["id"] if v else text
            box[key] = max(conf, box.get(key, 0))
        for src, dst in ((seen_k, self.known), (seen_u, self.unknown)):
            for key, conf in src.items():
                h = dst.setdefault(key, {"hits": 0, "conf": 0.0})
                h["hits"] += 1
                h["conf"] = max(h["conf"], conf)

    def confirmed_known(self):
        return {k: v for k, v in self.known.items() if v["hits"] >= self.min_hits}

    def confirmed_unknown(self):
        return {k: v for k, v in self.unknown.items() if v["hits"] >= self.min_hits}

    def unsure(self):
        """something was read, but nothing often or clearly enough"""
        return not self.confirmed_known() and not self.confirmed_unknown() and bool(self.known or self.unknown or self.weak)
