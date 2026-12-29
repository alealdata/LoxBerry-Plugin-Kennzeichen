# -*- coding: utf-8 -*-
"""Adapters to other plugins on the same LoxBerry: "Wo ist?" (woist) and "Shelly Manager" (shellymgr). Each can be switched on by itself.
They only help the recognition of arrivals and departures. Nothing here ever counts as a proof for opening a door.

Wo ist?: is a person at home or on the way? Read by MQTT, never a position. Its answers may be late: it asks Apple only every
10 to 60 minutes, so a departure is matched with the movements of the garage door before it.
"""
import json
import os
import re

FOLDERS = {"woist": "woist", "shelly": "shellymgr", "waste": "abfallkalender"}
KEY = re.compile(r"^[a-z0-9_]{1,30}$")
ETA_MAX, ETA_NEAR, STALE_S, JUST_S = 60, 5, 45 * 60, 600      # minutes; an answer older than that says nothing; just come home
LEFT_S, CAME_S, WAIT_S = 75 * 60, 25 * 60, {"left": 60, "arrived": 180}      # how long before the answer the door may have moved; time for the camera first
GAP_S, OTHER_S = 180, (60, 300)               # movements of the door that belong together; a drive of another car explains them
LOW, SILENT_S = 15, 24 * 3600                 # battery in per cent; a sensor that has not been heard so long


def installed(lbhome):
    return {k: os.path.isdir(os.path.join(lbhome, "bin", "plugins", f)) for k, f in FOLDERS.items()}


# ------------------------------------------------------------------ Wo ist?
def drivers(cfg):
    """settings -> {vehicle id: [persons]}"""
    out = {}
    for d in cfg.get("drivers") or []:
        if isinstance(d, dict) and isinstance(d.get("id"), int) and isinstance(d.get("who"), list):
            who = [k for k in d["who"] if isinstance(k, str) and KEY.match(k)]
            if who:
                out[d["id"]] = who
    return out


def person_topics(cfg):
    keys = {k for who in drivers(cfg).values() for k in who}
    return {cfg["prefix"] + "/service/online"} | {"%s/presence/%s%s" % (cfg["prefix"], k, x) for k in keys for x in ("", "/coming", "/eta")} if cfg["enabled"] and keys else set()


class Persons:
    def __init__(self):
        self.who, self.online = {}, True

    def message(self, prefix, topic, payload, retained, now):
        """-> (person, "left" or "arrived") when somebody has just gone or come, otherwise None"""
        rest, text = topic[len(prefix) + 1:].split("/"), str(payload).strip()
        if rest == ["service", "online"]:
            self.online = text != "0"
            return None
        if rest[0] != "presence" or len(rest) not in (2, 3):
            return None
        try:
            n = int(float(text))
        except (ValueError, OverflowError):
            n = None                                            # the person was removed there
        p = self.who.setdefault(rest[1], {"home": None, "coming": 0, "eta": None, "ts": 0, "came": 0, "went": 0})
        p["ts"] = now
        if len(rest) == 3:
            if rest[2] in ("coming", "eta"):
                p[rest[2]] = n
            return None
        old, p["home"] = p["home"], n if n in (0, 1) else None
        if retained or old is None or p["home"] is None or old == p["home"]:
            return None                                         # what the broker has kept is no news
        p["came" if p["home"] else "went"] = now
        return rest[1], "arrived" if p["home"] else "left"

    def minutes(self, key, now):
        """until the person is at home; 0 = has just come, None = not on the way or not known"""
        p = self.who.get(key)
        if not p or not self.online or now - p["ts"] > STALE_S:
            return None
        if p["home"] == 1:
            return 0 if now - p["came"] < JUST_S else None
        if p["eta"] is not None:
            return p["eta"] if 1 <= p["eta"] <= ETA_MAX else None
        return ETA_MAX if p["coming"] == 1 else None            # older versions of Wo ist? tell no time


def movements(gates, start, end, drives):
    """gates: times at which the garage door has moved, drives: times at which other cars drove -> [(begin, end)] that nobody explains"""
    out = []
    for g in sorted(gates):
        if out and g - out[-1][1] <= GAP_S:
            out[-1][1] = g
        else:
            out.append([g, g])
    return [(a, b) for a, b in out if b >= start and a <= end and not any(a - OTHER_S[0] <= t <= b + OTHER_S[1] for t in drives)]


def missed(event, at, cars, gates, drives):
    """A person has left or come home. Which car has driven without being recognised? In doubt none.
    cars: [{"id", "present", "hidden", "garaged", "since", "tag": True near, False away, None unknown}] of this person,
    drives: times of the drives of all other cars -> (vehicle id, time) or (0, why not)"""
    start, end = at - (LEFT_S if event == "left" else CAME_S), at + WAIT_S[event]
    want = 1 if event == "arrived" else 0
    if any(c["present"] == want and c["since"] >= start for c in cars):
        return 0, "schon erkannt"
    if event == "left":
        fit = [c for c in cars if c["present"] == 1 and c["hidden"] and c["tag"] is not True]
    else:
        fit = [c for c in cars if c["present"] == 0 and c["garaged"] and c["tag"] is not False]
    if len(fit) != 1:
        return 0, "mehrere Autos möglich" if fit else "kein Auto in der Garage möglich"
    found = movements(gates, start, end, drives)
    if len(found) != 1:
        return 0, "mehrere Torbewegungen" if found else "keine passende Torbewegung"
    return fit[0]["id"], found[0][1]


def persons_of(messages):
    """messages of the broker -> (prefix, [keys])"""
    best = ("woist", [])
    for t in sorted(messages):
        if t.endswith("/presence/anyone") and t[:-len("/presence/anyone")] + "/service/online" in messages:
            prefix = t[:-len("/presence/anyone")]
            keys = sorted({k[len(prefix) + 10:] for k in messages if k.startswith(prefix + "/presence/")} - {"anyone"})
            keys = [k for k in keys if KEY.match(k)]
            if re.match(r"^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*$", prefix) and len(keys) >= len(best[1]):
                best = (prefix, keys)
    return best


# ------------------------------------------------------------------ Shelly Manager
SENSOR = re.compile(r"^([^/]+)/((?:camera|camerazone|motion|presence)/\d+/)?(motion|occupancy)$")
LAMP = re.compile(r"^([^/]+)/(switch|light|rgb|rgbw)/(\d+)/output$")
YES = ("1", "true", "on", "open")


def shelly_names(lbhome):
    """-> (first part of the topics, {device: name}); only these two are taken from the settings of the plugin"""
    try:
        with open(os.path.join(lbhome, "config", "plugins", FOLDERS["shelly"], "shelly.json"), encoding="utf-8") as f:
            d = json.load(f)
        return str(d.get("topic") or "shelly"), {str(x["id"]): str(x.get("name") or x["id"]) for k in ("devices", "ble") for x in d.get(k) or [] if isinstance(x, dict) and x.get("id")}
    except (OSError, ValueError, AttributeError, TypeError):
        return "shelly", {}


def device(topic, prefix):
    """"shelly/ble_tor/window" -> "ble_tor", "" if it is no Shelly"""
    return topic[len(prefix) + 1:].split("/")[0] if topic.startswith(prefix + "/") and topic.count("/") > prefix.count("/") + 1 else ""


def nice(dev, names):
    return names.get(dev) or re.sub(r"^(ble|zb)_", "", dev).replace("_", " ")


def starters(messages, prefix, names):
    """motion sensors and lamps that may start a recognition"""
    out = []
    for t in sorted(messages):
        if not t.startswith(prefix + "/") or len(t) > 200:
            continue
        rest = t[len(prefix) + 1:]
        m, lamp = SENSOR.match(rest), LAMP.match(rest)
        if m:
            zone = re.sub(r"\D", "", m.group(2) or "")
            out.append({"group": "Bewegungsmelder", "topic": t, "name": (nice(m.group(1), names) + (" Zone " + zone if (m.group(2) or "").startswith("camerazone") else ""))[:60]})
        elif lamp:
            n = int(lamp.group(3))
            out.append({"group": "Schalter und Lampen", "topic": t, "name": (nice(lamp.group(1), names) + (" Ausgang %d" % (n + 1) if n else ""))[:60]})
    return sorted(out, key=lambda x: (x["group"], x["name"].lower()))[:200]


def starts(cfg):
    return {s["topic"]: s["name"] for s in cfg.get("start") or [] if isinstance(s, dict) and s.get("topic") and s.get("name")} if cfg["enabled"] else {}


class Devices:
    """battery and signs of life of the Shellys that the recognition relies on"""

    def __init__(self, now):
        self.since, self.battery, self.heard, self.online = now, {}, {}, {}

    def message(self, dev, topic, payload, retained, now):
        if topic.endswith("/battery"):
            try:
                self.battery[dev] = max(0, min(100, int(float(payload))))
            except (ValueError, OverflowError):
                pass
        if topic.endswith("/online"):
            self.online[dev] = str(payload).strip().lower() in YES
        if not retained and not (topic.endswith("/online") and not self.online[dev]):
            self.heard[dev] = now

    def trouble(self, dev, now, watch):
        """what the user has to do; watch: it has to be heard all the time (contact of the door), not only when a button is pressed"""
        n = self.battery.get(dev)
        if n is not None and n <= LOW:
            return "low", "Batterie nur noch %d %%" % n
        if watch and self.online.get(dev) is False:
            return "silent", "nicht erreichbar"
        if watch and now - self.heard.get(dev, self.since) > SILENT_S:
            return "silent", "seit über einem Tag nichts empfangen"
        return "", ""
