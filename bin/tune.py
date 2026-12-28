# -*- coding: utf-8 -*-
"""Picture settings of the camera for reading plates at night: tries a few values on the parked own cars, measures how surely
their plates are read, puts everything back and only makes a proposal. The user decides whether it is applied.

Only INSTAR 2K+ (param.cgi). Three values: hardware WDR at night, strength of the infrared light, highest amplification (ISO) at night.
"""
import time

import focus

SETTLE_S = 7                                                   # until the exposure has settled after a change
GAIN, SAME = 0.01, 0.01                                        # better by at least / still as good as before
# key: (command to read, command to write, name in the answer, lowest, highest)
VALUES = {"wdr": ("getvideoattr", "setvideoattr", "wdrmodenight", 0, 1),
          "ir": ("getlightstrength", "setlightstrength", "ir", 0, 100),
          "iso": ("getimagenightattr", "setimagenightattr", "isomax", 1, 32)}
NAMES = {"wdr": "WDR bei Nacht", "ir": "Infrarot-Stärke", "iso": "ISO-Obergrenze"}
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


def steps(key, old):
    if key == "wdr":
        return [1] if old == 0 else []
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
                tell("%s auf %s" % (NAMES[key], "ein" if key == "wdr" else n))
                ctl.write(dict(best, **{key: n}))
                sleep(SETTLE_S)
                check()
                score = measure()
                rows.append({"text": "%s %s" % (NAMES[key], "ein" if key == "wdr" else n), "score": score})
                # WDR helps against headlights, which cannot be measured on parked cars: taken if it does no harm
                if score > top + GAIN or key == "wdr" and score >= top - SAME:
                    top, best = max(top, score), dict(best, **{key: n})
                elif score < top - 0.05:
                    break                                      # it only gets darker from here
    finally:
        ctl.write(old)
    return {"before": before, "after": top, "found": {k: n for k, n in best.items() if n != old[k]}, "rows": rows}
