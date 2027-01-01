# -*- coding: utf-8 -*-
"""Second proofs besides the plate: key fob, button, person, position of the car. Everything arrives by MQTT, no matter from which plugin.

A proof: {"name", "topic", "field" ("" = the whole message, otherwise a JSON field), "value", "kind"}
  kind "state": the last message says so    kind "event": the message came within the last EVENT_S seconds (a button)
"""
import json
import re
import time

EVENT_S, STALE_S = 60, 300
FRESH_S, AWAY_S = 300, 180     # without the plate only somebody who has just come counts: a fob in the parked car is always near
MODES = ("all", "any", "one", "plate")
YES = {"1", "true", "on", "yes", "ja", "home", "online", "anwesend", "present", "zuhause"}
FINDER = "/dev/shm/mqttfinder.json"            # LoxBerry's MQTT finder: which topics exist


def value_of(payload, field):
    """-> (text, time in the message or 0)"""
    if not field:
        return str(payload).strip(), 0
    try:
        d = json.loads(payload)
    except ValueError:
        return None, 0
    if not isinstance(d, dict) or d.get(field) is None:
        return None, 0
    v, ts = d[field], d.get("timestamp")
    return ("1" if v is True else "0" if v is False else str(v).strip()), ts if isinstance(ts, (int, float)) and not isinstance(ts, bool) else 0


def equal(have, want):
    have, want = str(have).lower(), str(want).lower()
    return have == want or want == "1" and have in YES


class Proofs:
    def __init__(self):
        self.last = {}                          # topic -> (payload, received, retained)
        self.gone, self.came = {}, {}           # when a proof went away / came back

    def message(self, topic, payload, retained, now=None):
        self.last[topic] = (payload[:4000], now or time.time(), bool(retained))

    def fresh(self, p, now=None):
        """has it just come? Buttons always have"""
        now = now or time.time()
        return self.check(p, now)[0] and (p.get("kind") == "event" or now - self.came.get(self.key(p), 0) <= FRESH_S)

    def since(self, p):
        """when it came: the button was pressed or the fob was heard again, 0 = not known"""
        return self.last.get(p["topic"], ("", 0))[1] if p.get("kind") == "event" else self.came.get(self.key(p), 0)

    @staticmethod
    def key(p):
        return p["topic"], p.get("field") or "", str(p["value"])

    def check(self, p, now=None):
        """-> (ok, why not); has to be called regularly to know who has just come"""
        now, k = now or time.time(), self.key(p)
        ok, why = self._check(p, now)
        if p["topic"] in self.last:                             # before the first message nothing is known about earlier
            if not ok:
                self.gone.setdefault(k, now)
            elif k in self.gone:
                if now - self.gone.pop(k) >= AWAY_S:            # not only a gap in the radio signal
                    self.came[k] = now
        return ok, why

    def near(self, p, now=None):
        """for a tag in a car -> (near?, since when at the latest). None: nothing known; a sender that has stopped says nothing"""
        now, got = now or time.time(), self.last.get(p["topic"])
        v, ts = value_of(got[0], p.get("field") or "") if got else (None, 0)
        if v is None:
            return None, 0
        try:                                                    # when it was really received for the last time
            seen = json.loads(got[0]).get("last_seen")
        except (ValueError, AttributeError):
            seen = None
        ok = isinstance(seen, (int, float)) and not isinstance(seen, bool) and 0 <= now - seen < 1800
        return equal(v, p["value"]), seen if ok else ts if ts and 0 <= now - ts < 1800 else got[1]

    def _check(self, p, now):
        got = self.last.get(p["topic"])
        if not got:
            return False, "noch keine Meldung"
        payload, at, retained = got
        v, ts = value_of(payload, p.get("field") or "")
        if v is None:
            return False, "Wert fehlt in der Meldung"
        if p.get("kind") == "event":
            if retained:                        # an old press that the broker has kept
                return False, "nicht gedrückt"
            return (True, "") if equal(v, p["value"]) and now - at <= EVENT_S else (False, "nicht gedrückt")
        if ts and now - ts > STALE_S:           # the sender has stopped, its last word stays in the broker
            return False, "Meldung veraltet"
        return (True, "") if equal(v, p["value"]) else (False, "nicht da")


def suggest(messages, times=None, now=None):
    """messages: {topic: payload}, times: {topic: received} -> [{"group", "name", "topic", "field", "value", "kind", "now", "days"}]"""
    out, seen, times, now = [], set(), times or {}, now or time.time()

    def rank(t):
        """a combined topic knows more than that of a single receiver, unless it has fallen silent while another one says "here" """
        here = re.search(r'"is_online"\s*:\s*(1|true)', str(messages[t])) and now - times.get(t, now) < STALE_S
        return (0 if here and "/aggregated/" in t else 1 if here else 2 if "/aggregated/" in t else 3, t)

    def add(group, name, topic, field, value, kind, key):
        if key in seen:
            return
        seen.add(key)
        v, ts = value_of(messages[topic], field)
        age = now - min(x for x in (ts, times.get(topic), now) if x)
        out.append({"group": group, "name": str(name)[:60], "topic": topic, "field": field, "value": value, "kind": kind,
                    "now": kind == "state" and v is not None and equal(v, value) and (not ts or age < STALE_S), "days": int(age // 86400)})

    for t in sorted(messages, key=rank):
        raw = messages[t]
        if len(t) > 200 or "+" in t or "#" in t or t.startswith("ble_presence_abruf/"):
            continue
        d = None
        if str(raw).lstrip().startswith("{"):
            try:
                d = json.loads(raw)
            except ValueError:
                pass
        if isinstance(d, dict):
            who = d.get("alias") or d.get("name")
            if who and "is_online" in d:
                add("Schlüsselanhänger oder Gerät in der Nähe", who, t, "is_online", "1", "state", ("near", str(who).lower()))
            elif who and d.get("event") == "press":
                add("Taste gedrückt", who, t, "event", "press", "event", ("press", str(who).lower()))
            elif who and isinstance(d.get("anwesend"), bool):
                add("Person anwesend", who, t, "anwesend", "1", "state", ("person", str(who).lower()))
            continue
        m = re.search(r"/([^/]+)(?:/channel/\d+)?/button/(\d+)/event$", t)
        if m:
            nice = m.group(1).replace("ble_", "").replace("_", " ")
            add("Taste gedrückt", "%s (Shelly%s)" % (nice, ", Taste %d" % (int(m.group(2)) + 1) if m.group(2) != "0" else ""), t, "", "single_push", "event", ("shelly", t))
            continue
        m = re.search(r"([^/]+)/at_home$", t)
        if m and not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", m.group(1)):            # the same car also exists under its VIN
            add("Fahrzeug laut Hersteller zu Hause", m.group(1), t, "", "1", "state", ("car", t))
            continue
        m = re.search(r"([^/]+)/(presence|occupancy|anwesend|is_home|present)$", t)
        if m and str(raw).strip().lower() in YES | {"0", "false", "off", "no", "nein", "offline", "not_home", "away"}:
            add("Sonstige Anwesenheit", m.group(1), t, "", "1", "state", ("other", t))
    return sorted(out, key=lambda p: (p["group"], p["name"].lower()))[:200]


CONTACT = re.compile(r"([^/]+)/(window|contact|door|opening|garage_door|gate|input/\d+/state)$")

ALARM = re.compile(r"(?:^|/)([^/]+)/status/alarm/triggered/triggers$")       # INSTAR cameras: 0 = nothing, otherwise the sum of what has raised the alarm


def trigger_list(messages, times=None):
    """what may start a recognition: contacts of gates and doors, inputs, buttons, fobs"""
    out = []
    for t in sorted(messages):
        m = CONTACT.search(t)
        if m and len(t) <= 200 and str(messages[t]).strip().lower() in YES | {"0", "false", "off", "no", "open", "closed", "opening", "closing"}:
            name, inp = m.group(1).replace("ble_", "").replace("_", " "), m.group(2).startswith("input")
            out.append({"group": "Schalteingang" if inp else "Tor, Tür oder Fenster", "name": ("%s Eingang %d" % (name, int(m.group(2).split("/")[1]) + 1) if inp else name)[:60],
                        "topic": t, "field": "", "value": "1", "kind": "state"})
        m = ALARM.search(t)
        if m and len(t) <= 200:
            out.append({"group": "Alarm einer INSTAR-Kamera", "name": ("Alarm der Kamera " + m.group(1))[:60], "topic": t, "field": "val", "value": "1", "kind": "alarm"})
    order = {"Alarm einer INSTAR-Kamera": -1, "Tor, Tür oder Fenster": 0, "Taste gedrückt": 1}
    out += [{k: p[k] for k in ("group", "name", "topic", "field", "value", "kind")} for p in suggest(messages, times)]
    return sorted(out, key=lambda p: (order.get(p["group"], 2), p["group"], p["name"].lower()))[:200]


def watches(cam):
    """additional triggers of a camera, complete ones only"""
    return [{"name": str(w["name"]), "topic": str(w["topic"]), "field": str(w.get("field") or ""), "value": str(w.get("value") or "1"), "kind": w["kind"] if w.get("kind") in ("event", "alarm") else "state"}
            for w in cam.get("watch") or [] if isinstance(w, dict) and w.get("topic") and w.get("name")]


def known(path=FINDER):
    """what the MQTT finder has seen -> ({topic: payload}, {topic: received})"""
    out, times = {}, {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            stack = [json.load(f)]
    except (OSError, ValueError):
        return out, times
    while stack:
        o = stack.pop()
        if not isinstance(o, dict):
            continue
        for k, v in o.items():
            if isinstance(v, dict) and "p" in v and "/" in str(k):
                if v["p"] not in (None, ""):
                    out[str(k)] = v["p"] if isinstance(v["p"], str) else json.dumps(v["p"])
                    if isinstance(v.get("t"), (int, float)):
                        times[str(k)] = v["t"]
            elif isinstance(v, dict):
                stack.append(v)
    return out, times


def in_car(p, vehicle):
    """does this tag drive with the car? As the user has set it, otherwise if it is called like the car"""
    if p.get("kind") == "event":
        return False
    if isinstance(p.get("car"), bool):
        return p["car"]
    plain = lambda t: re.sub(r"\W", "", str(t or "")).lower()  # noqa: E731
    return p.get("field") == "is_online" and bool(plain(p.get("name"))) and plain(p.get("name")) == plain(vehicle.get("name"))


def clean(vehicle):
    """settings of one vehicle: {"flash": bool, "output": bool (opens), "close": bool (closes when leaving), "spot": bool (only at the remembered place), "mode": ..., "proofs": [...]}
    mode "all": plate and all proofs, "any": plate and one of them, "one": one of them, plate not needed, "plate": plate or one of them"""
    a = vehicle.get("access") if isinstance(vehicle.get("access"), dict) else {}
    ps = [p for p in a.get("proofs") or [] if isinstance(p, dict) and p.get("topic") and p.get("name")]
    return {"flash": bool(a.get("flash")), "output": bool(a.get("output")), "close": bool(a.get("close")), "spot": bool(a.get("spot")), "mode": a["mode"] if a.get("mode") in MODES else "all",
            "proofs": [dict({"name": str(p["name"]), "topic": str(p["topic"]), "field": str(p.get("field") or ""), "value": str(p.get("value") or "1"),
                             "kind": "event" if p.get("kind") == "event" else "state"}, **({"car": True} if in_car(p, vehicle) else {})) for p in ps]}
