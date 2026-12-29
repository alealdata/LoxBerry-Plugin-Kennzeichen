# -*- coding: utf-8 -*-
"""Picture settings of the camera for reading plates at night: tries a few values on the parked own cars, measures how surely
their plates are read, puts everything back and only makes a proposal. The user decides whether it is applied.

Only INSTAR 2K+ (param.cgi). The camera has two sets of values. Night (black and white, infrared): WDR, infrared light, highest
amplification (ISO). Day (colour): WDR and ISO; this set also applies in the evening with floodlights. Therefore it is tested in both
situations and only what is good in every tested one is proposed.
"""
import math
import time

import focus

SETTLE_S = 7                                                   # until the exposure has settled after a change
GAIN, SAME = 0.01, 0.01                                        # better by at least / still as good as before
# key: (command to read, command to write, name in the answer, lowest, highest)
VALUES = {"wdr": ("getvideoattr", "setvideoattr", "wdrmodenight", 0, 1),
          "ir": ("getlightstrength", "setlightstrength", "ir", 0, 100),
          "iso": ("getimagenightattr", "setimagenightattr", "isomax", 1, 32),
          "dwdr": ("getvideoattr", "setvideoattr", "wdrmode", 0, 1),
          "diso": ("getimageattr", "setimageattr", "isomax", 1, 32)}
NAMES = {"wdr": "WDR bei Nacht", "ir": "Infrarot-Stärke", "iso": "ISO-Obergrenze", "dwdr": "WDR", "diso": "ISO-Obergrenze"}
KEYS = {"night": ("wdr", "ir", "iso"), "day": ("dwdr", "diso")}
MODES = {"dark": "Dunkelheit", "light": "Scheinwerfer", "day": "Tageslicht"}
PART = {"dark": "night", "light": "day", "day": "day"}
DRIFT = 0.15                                                   # the same values read this differently: the light has changed
NO_RIGHT = ("Kamera erlaubt diesem Benutzer das Ändern der Bildeinstellungen nicht. Trage bei „Zugang zum Steuern und für ONVIF“ einen "
            "Benutzer ein, der Einstellungen ändern darf")


class Stopped(focus.FocusError):
    pass


class Camera:
    def __init__(self, cam):
        if focus.way(cam) != "instar":
            raise focus.FocusError("Das geht derzeit nur mit INSTAR-Kameras der Serie 2K+")
        self.ctl = focus.Instar(cam)

    def cmd(self, query):
        try:
            return self.ctl.cmd("cmd=" + query)
        except focus.Refused:
            raise focus.Refused(NO_RIGHT)
        except focus.FocusError as e:
            if "nicht auf" in str(e):
                raise focus.FocusError("Kamera antwortet nicht")
            raise focus.FocusError("Die Kamera kennt diese Bildeinstellungen nicht")

    def night(self):
        return self.cmd("getnightstate").get("state") == "1"

    def read(self):
        """only what this camera really has"""
        out = {}
        for k, (get, _set, name, low, high) in VALUES.items():
            try:
                n = int(self.cmd(get).get(name, ""))
            except focus.Refused:
                raise
            except (focus.FocusError, ValueError):
                continue
            if low <= n <= high:
                out[k] = n
        if not out:
            raise focus.FocusError("Die Kamera nennt keine der Bildeinstellungen")
        return out

    def write(self, values):
        """and checks that the camera has really taken them"""
        for k, n in values.items():
            _get, put, name, low, high = VALUES[k]
            self.cmd("%s&%s=%d" % (put, name, min(high, max(low, int(n)))))
        now = self.read()
        if any(now.get(k) != n for k, n in values.items()):
            raise focus.FocusError("Die Kamera hat die Werte nicht übernommen")


def sun(ts, lat=48.0, lon=12.0):
    """height of the sun in degrees; for the middle of the German-speaking countries, exact to a few degrees elsewhere there"""
    d = ts / 86400.0 + 2440587.5 - 2451545.0
    g = math.radians(357.529 + 0.98560028 * d)
    lam = math.radians(280.459 + 0.98564736 * d + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    e = math.radians(23.439)
    ra, dec = math.atan2(math.cos(e) * math.sin(lam), math.cos(lam)), math.asin(math.sin(e) * math.sin(lam))
    hour = math.radians((280.46061837 + 360.98564736629 * d + lon) % 360) - ra
    a = math.radians(lat)
    return math.degrees(math.asin(math.sin(a) * math.sin(dec) + math.cos(a) * math.cos(dec) * math.cos(hour)))


def mode(night, ts):
    if night:
        return "dark"
    h = sun(ts)
    if -8 < h < 3:
        raise focus.FocusError("In der Dämmerung ändert sich das Licht zu schnell. Bitte bei Tageslicht oder nach Einbruch der Dunkelheit testen")
    return "day" if h >= 3 else "light"


def colour(ts):
    """The camera has only one set of values for the colour picture; the plugin exchanges it: which one is due now?"""
    return "day" if sun(ts) >= -3 else "light"


def recommended(d):
    """d: what is known about a camera (tune.json). -> {light: the values that were read best there}, the ones of before if nothing is clearly better"""
    out, n = {}, d.get("night") or {}
    if n.get("rows"):
        out["dark"] = dict(n.get("old") or {}, **(n.get("found") or {}))
    for m, x in ((d.get("day") or {}).get("modes") or {}).items():
        rows = [r for r in x.get("rows") or [] if r.get("values")]
        if rows:
            top = max(rows, key=lambda r: r["score"])          # the first of equals: the fewest changes
            out[m] = (top if top["score"] > rows[0]["score"] + 2 * GAIN else rows[0])["values"]
    return out


def own_values(mode, text):
    """"dwdr=0,diso=8" -> only what belongs to this light and is within the limits"""
    out = {}
    for x in text.split(","):
        k, _, n = x.partition("=")
        if k in KEYS[PART[mode]] and n.isdigit():
            out[k] = min(VALUES[k][4], max(VALUES[k][3], int(n)))
    return out


def words(values):
    return ", ".join("%s %s" % (NAMES[k], ("ein" if n else "aus") if k in ("wdr", "dwdr") else n) for k, n in values.items())


def grid(first):
    """every combination that is tried by day; first: the values of the camera before the plugin changed anything"""
    out = [{}]
    if "dwdr" in first:
        out = [dict(c, dwdr=n) for n in (first["dwdr"], 1 - first["dwdr"]) for c in out]
    if "diso" in first:
        o = first["diso"]
        isos = [o] + [n for n in sorted({max(2, int(round(o * 0.5))), max(2, int(round(o * 0.75))), min(32, int(round(o * 1.5)))}) if n != o]
        out = [dict(c, diso=n) for c in out for n in isos]
    return out


def run_day(ctl, old, first, measure, check=lambda: None, sleep=time.sleep, tell=lambda text: None):
    """-> [{"values", "text", "score"}], the first row = the values of before. Puts everything back like run()"""
    rows, combos = [], grid(first)
    try:
        for c in combos + combos[:1]:                          # the first once more at the end: is the light still the same?
            check()
            tell(words(c))
            ctl.write(c)
            sleep(SETTLE_S)
            check()
            rows.append({"values": c, "text": words(c), "score": measure()})
        check()
    finally:
        ctl.write(old)
    last = rows.pop()
    if abs(last["score"] - rows[0]["score"]) > DRIFT:
        raise focus.FocusError("Das Licht oder die Autos haben sich während des Tests geändert, das Ergebnis zählt nicht. Bitte wiederholen")
    rows[0]["score"] = round((last["score"] + rows[0]["score"]) / 2, 3)
    return rows


def best_day(modes, first):
    """modes: {"light"|"day": rows}. The combination that is best on average and in no situation worse than before; None = keep"""
    tables = [{tuple(sorted(r["values"].items())): r["score"] for r in rows} for rows in modes.values()]
    if not tables:
        return None
    start = tuple(sorted(first.items()))
    if any(start not in t for t in tables):
        return None
    mean = lambda k: sum(t[k] for t in tables) / len(tables)  # noqa: E731
    good = [k for k in tables[0] if all(k in t and t[k] >= t[start] - SAME for t in tables)]
    changes = lambda k: sum(a != b for a, b in zip(k, start))  # noqa: E731
    top = max(good, key=lambda k: (round(mean(k), 2), -changes(k)))
    return {a: n for a, n in top if first[a] != n} if mean(top) > mean(start) + 2 * GAIN else None


def steps(key, old):
    if key == "wdr":
        return [1 - old]
    low = 10 if key == "ir" else 2
    out = []
    for part in (0.75, 0.5, 0.3):
        n = int(round(old * part))
        if low <= n < old and n not in out:
            out.append(n)
    return out


def run(ctl, old, measure, stop=lambda: False, sleep=time.sleep, tell=lambda text: None):
    """old: the values of the camera, already stored by the caller. measure() -> 0..1. Everything is put back, also after an error;
    if that fails the caller has to repeat it. -> {"before", "after", "found": {only what differs}, "rows"}"""
    best, rows = dict(old), []

    def check():
        if stop():
            raise Stopped("Abgebrochen, weil eine Erkennung ansteht. Die alten Werte gelten wieder")
    try:
        before = top = measure()
        rows.append({"text": "wie bisher", "score": before})
        for key in ("wdr", "ir", "iso"):
            for n in steps(key, old[key]) if key in old else []:
                check()
                tell(words({key: n}))
                ctl.write(dict(best, **{key: n}))
                sleep(SETTLE_S)
                check()
                score = measure()
                rows.append({"text": words({key: n}), "score": score})
                if score > top + GAIN:
                    top, best = score, dict(best, **{key: n})
                elif score < top - 0.05:
                    break                                      # it only gets darker from here
    finally:
        ctl.write(old)
    return {"before": before, "after": top, "found": {k: n for k, n in best.items() if n != old[k]}, "rows": rows}
