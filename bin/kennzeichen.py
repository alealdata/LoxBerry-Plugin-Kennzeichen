#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Kennzeichenerkennung - known vehicles from a camera picture -> MQTT / UDP for the Loxone Miniserver.

  kennzeichen.py daemon                              service (started by daemon/daemon and the watchdog)
  kennzeichen.py picture --camera=<id> [--recognize] one picture for the web UI (written to the RAM disk)
  kennzeichen.py trigger --camera=<id>               start a recognition
  kennzeichen.py setup                               (re)install the recognition libraries
  kennzeichen.py discover                            search cameras in the own subnet
  kennzeichen.py notify-test | udp-ports | template --kind=udp|mqtt|out
Every CLI action except "setup" and "template" prints one JSON line ({"ok": ...}).

The service itself only needs the Python of the system. Recognition runs in worker.py (own virtual environment,
low priority): if it crashes or hangs, only the worker is restarted.
"""
import argparse
import datetime
import json
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from xml.sax.saxutils import quoteattr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import discover  # noqa: E402
import lettering
import mailer
import onvif
import plates
import focus
import film
import adapters
import presence
import proofs
import speech
import tune
import udp
import waste

VERSION = "0.9.32"
BINDIR = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.basename(BINDIR)
LBHOME = os.environ.get("LBHOMEDIR") or os.path.abspath(os.path.join(BINDIR, "..", "..", ".."))
CFGDIR = os.path.join(LBHOME, "config", "plugins", FOLDER)
DATADIR = os.path.join(LBHOME, "data", "plugins", FOLDER)
LOGDIR = os.path.join(LBHOME, "log", "plugins", FOLDER)
# written every few seconds: always in RAM, the log directory is on the disk on some LoxBerrys
RAMDIR = "/dev/shm/" + FOLDER if os.path.isdir("/dev/shm") else LOGDIR
CFG_FILE = os.path.join(CFGDIR, "kennzeichen.json")
STATE_FILE = os.path.join(RAMDIR, "state.json")
EVENTS_FILE = os.path.join(DATADIR, "events.json")
JOURNAL_FILE = os.path.join(DATADIR, "journal.json")          # arrivals and departures of the own vehicles
SUGGEST_FILE = os.path.join(DATADIR, "suggest.json")          # letterings read on own cars: {vehicle id: [{"text", "n", "ts"}]}
UNKNOWN_FILE = os.path.join(DATADIR, "unknown.json")
WRONG_FILE = os.path.join(DATADIR, "wrong.json")              # {entry key: {"ts", "note"}}, written only by the web page
PICTURE_DIR = os.path.join(DATADIR, "pictures")
PICTURES_MAX, WRONG_DAYS = 400, 30
SPOKEN_FILE = os.path.join(DATADIR, "spoken.json")            # last sentence of each text input, also after a restart
WASTE_FILE = os.path.join(DATADIR, "waste.json")              # which messages have been sent
UNKNOWN_MAX, UNKNOWN_S = 50, 7 * 86400
VIEWS_FILE = os.path.join(DATADIR, "views.json")              # what the camera shows in other light, learned from the parked cars
LAMPS_FILE = os.path.join(DATADIR, "lamps.json")              # places in the picture that keep flickering: no headlight flash there
FLASH_FILE = os.path.join(DATADIR, "flash.json")              # test of the headlight flash by kind of light: own values, tries, where the car stood
TUNE_FILE = os.path.join(DATADIR, "tune.json")                # picture settings of the camera: old values, proposal
FOCUS_FILE = os.path.join(DATADIR, "focus.json")              # usual sharpness of each camera for each kind of light
TUNE_WAIT_S = 5
OWN_RE = r"^(?:dark|light|day) (?:[a-z]+=[0-9]{1,3},?){0,3}$"       # values of the user for one light
SPOT_DIR = os.path.join(DATADIR, "spots")                     # one picture for each place: how the car has to stand for the headlight flash
SEEN_DIR = os.path.join(DATADIR, "seen")                      # pictures of lights that were not taken for a headlight flash of an own car
SEEN_S, SEEN_MAX = 3 * 86400, 100
HIT_DIR = os.path.join(RAMDIR, "hits")                        # the picture of each flash until it is known what becomes of it
HIT_S, HIT_MAX = 1800, 40
# many flashes at different places within a short time are no headlights (35 in the night to 2027-01-01): nothing moves the door for a while
FLURRY_N, FLURRY_S, FLURRY_LOCK_S, FLURRY_APART, FLURRY_TELL_S = 4, 600, 1800, 0.1, 12 * 3600
SPOT_NEAR = 0.12                                # the headlights are so near to the remembered place (part of the picture width)
# why the door does not move: number for the Miniserver, text; spoken only if the user was surely waiting for it
WHY = {"open": (1, "Tor auf"), "close": (2, "Tor zu"), "plate": (10, "Kennzeichen fehlt"), "proof": (11, "Nachweis fehlt"), "place": (12, "Auto steht nicht am gemerkten Platz"),
       "unknown_place": (13, "Platz noch nicht gemerkt, zuerst den Test am Handy machen"), "leaving": (14, "Beim Wegfahren wird nicht geöffnet"), "flurry": (15, "Gesperrt, zu viele Lichter in kurzer Zeit"),
       "off": (16, "Signal ist ausgeschaltet"), "pause": (17, "Signal wurde gerade erst gesendet"), "doorway": (18, "Auto ist noch am Tor, oder das Tor bewegt sich gerade")}
NOT_SPOKEN = ("open", "close", "leaving", "off", "pause", "doorway")
FLASH_WORDS = {"flash-clear": r"^$", "flash-site": r"^\d{1,6} (open|close)$", "flash-forget": r"^\d{1,6} (open|close)$", "flash-own": r"^(dark|light|day)( need=\d{1,3},gap=\d{1,3})?$"}
TESTS = {"Kameratest": "", "Kameratest dark": "dark", "Kameratest light": "light", "Kameratest day": "day"}
SOFT_CONF = 0.5                                                # readings of an own plate below that are worthless
COMING_S = 180                                                 # so long the headlight flash is looked for after a proof has come near
SHOT_S = 150                                                   # so long a picture for an entry without the camera may still turn up
FILM_DIR = os.path.join(RAMDIR, "film") if RAMDIR.startswith("/dev/shm/") else ""      # pictures of a drive, only in the memory, never on the disk
DRIVE_S, NOTE_S = 150, 300                                    # a plate read in these pictures belongs to an entry so near; so long an entry is completed
LATE_S = 600                                                   # a drive entered later than that gives no impulse and no announcement
HOW_S = 300                                                    # a departure belongs to the drive that was seen so long before
CALM_S, CALM_MAX_S = 6, 600                                       # an alarm waits so long whether anything moves at all; at the latest then a real look
IDLE_MAX, IDLE_S, IDLE_LONG_S = 3, 20, 120                    # alarms without a result before the next one waits, by how much more each time
PRESENCE_FILE = os.path.join(DATADIR, "presence.json")
JOURNAL_MAX = 5000
COURIER_S = 45                 # how often to look whether the delivery vehicle is still there
COURIER_MAX_S, VISIT_MAX_S = 1800, 4 * 3600
DOOR_S, STAY_S, DOOR_RECHECK_S = 40, 100, (60, 150)        # a garage door moves long before or after the car is in the picture; measured: gone 60 to 80 s after it opened
TAG_BEFORE_S, TAG_AFTER_S, TAG_AWAY_S, TAG_BACK_S = 180, 60, 180, 900   # a tag in the car falls silent so long after or before the door has moved; shorter silence is a gap in the radio signal
CLEAR_FILE = os.path.join(DATADIR, "clear.json")              # usual contrast of each camera by kind of light
HAZE, CLEAR_KEEP, CLEAR_MIN, GONE_S = 0.5, 60, 6, 1800         # hazy below this share, readings kept and needed, how long it may be the weather that all cars are gone
WEATHER = "Keine Auswertung möglich, vermutlich wegen Schlechtwetter (Nebel, starker Regen oder Schnee)"
SHARP_KEEP, SHARP_MIN, SHARP_BAD, SHARP_TIMES = 150, 6, 0.6, 3  # readings kept, needed to know the usual value, blurred below this share, times in a row
TURN_GAP_S, TURN_DAY = 120, 20                             # the same after the camera has moved
FOCUS_GAP_S, FOCUS_DAY = 2 * 3600, 3                       # by itself not more often than this
GATE_S = 120              # a car that vanishes so soon after the garage door has moved has gone through it
RECHECK_S = (30, 90, 240)      # look again after somebody moved: did the car stay or leave?
LOG_FILE = os.path.join(LOGDIR, "kennzeichen.log")
SETUP_LOG = os.path.join(LOGDIR, "setup.log")
HEARTBEAT = os.path.join(RAMDIR, "heartbeat")
QUEUE_DIR = os.path.join(RAMDIR, "queue")
VENV = os.path.join(DATADIR, "venv")
MODEL_HOME = os.path.join(DATADIR, "models")
OCR_DIR = os.path.join(MODEL_HOME, "lettering")
VENV_PY = os.environ.get("KZ_PYTHON") or os.path.join(VENV, "bin", "python")
GENERAL_JSON = os.path.join(LBHOME, "config", "system", "general.json")

FULL_S = 60                  # resend everything every minute
MAX_RSS_MB = 900             # restart the worker above this
FLASH_S, FLASH_BEFORE_S = 30, 4                # a headlight flash counts this long after the plate, and a little before it was confirmed
FLASH_TEST_S = 60
FLASH_SITE_S = 180                              # test with the page on the phone: time to drive there and to try several times
FLASH_LIMITS = {"need": (30, 150, 45), "gap": (20, 90, 70)}      # lowest, highest, usual: so much brighter; percent of the light that may be left between two flashes
FLASH_NEAR = 0.05                               # the car stands where it stood before (part of the picture width)
LAMP_N, LAMP_SPAN_S, LAMP_GAP_S, LAMP_NEAR = 4, 180, 20, 0.06      # so many weak lights at one place within an hour, over this time, count as a lamp
LAMP_KEEP_S = 7 * 86400                        # then it is learned anew: the lamp may be gone
OPEN_S, OPEN_PAUSE_S = 3, 60                    # length of the trigger for the gate, and the time until the next one
CLOSE_HOME_S, CLOSE_LEFT_S = 300, 120           # closing is for leaving: the car has been at home for so long, or has left only so long ago
CLOSE_DOOR_S, CLOSE_WAIT_S = 300, 10            # the door has moved within this time, but not just now: it may still be opening
START_LIMIT, START_WINDOW = 4, 1800      # give up after 4 crashes within 30 min (until a new trigger 30 min later)

DEFAULTS = {
    "enabled": True,
    "mqtt": {"enabled": True, "prefix": "kennzeichen"},
    "udp": {"enabled": False, "ms": "1", "port": 7072},
    "trigger_key": "",
    "recognition": {"seconds": 12, "interval": 1.0, "threads": 3, "min_hits": 2, "min_conf": 0.85, "tolerant": True, "whole": True, "film": True},
    "hold_seconds": 10,
    "repeat_minutes": 2,
    "keep_unknown": False,
    "courier": {"enabled": True, "lettering": True, "off": [], "own": [], "more": []},
    "notify": {"enabled": True, "camera": True, "worker": True, "waste": True},
    "pictures": {"days": 7},
    "journal": {"days": 0},                                    # 0 = no limit; new installations start with 90 (config/kennzeichen.json)
    "waste": {"enabled": True, "place": "", "hour": 18},
    "tts": {"enabled": False, "ms": "1", "zones": [], "events": [], "skip": [], "quiet": {"enabled": True, "times": [{"days": [0, 1, 2, 3, 4, 5, 6], "from": "21:00", "to": "07:00"}]}},
    "woist": {"enabled": False, "prefix": "woist", "book": True, "drivers": []},
    "shelly": {"enabled": False, "start": []},
    "consent": {"ask": False, "info": {"ts": 0}},              # ask: new installation, no picture is taken before the privacy information is confirmed in the plugin
    "cameras": [],
    "vehicles": [],
}


# ------------------------------------------------------------------ files

def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    if mode:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def merge(defaults, cfg):
    out = {}
    for k, v in defaults.items():
        c = cfg.get(k) if isinstance(cfg, dict) else None
        out[k] = merge(v, c) if isinstance(v, dict) else (c if c is not None and type(c) == type(v) or
                                                          (isinstance(v, (int, float)) and isinstance(c, (int, float)) and not isinstance(c, bool)) else v)
    return out


def load_config():
    cfg = merge(DEFAULTS, read_json(CFG_FILE, {}) or {})
    cfg["cameras"] = [c for c in cfg["cameras"] if isinstance(c, dict) and c.get("id") and c.get("url")]
    cfg["vehicles"] = [v for v in cfg["vehicles"] if isinstance(v, dict) and v.get("id") and plates.normalize(v.get("plate"))]
    for v in cfg["vehicles"]:
        v["access"] = proofs.clean(v)
        v["street"] = v.get("street") is True                  # a visitor who parks on the road: there it counts as arrived, too
        for k, most in (("words", 10), ("skip", 30)):          # its lettering, and suggestions the user does not want
            v[k] = [w for w in v[k] if isinstance(w, str) and w.strip()][:most] if isinstance(v.get(k), list) else []
    r = cfg["recognition"]
    r["seconds"], r["interval"] = max(2, min(60, r["seconds"])), max(0.3, min(10, r["interval"]))
    cfg["pictures"]["days"], cfg["waste"]["hour"] = max(0, min(30, int(cfg["pictures"]["days"]))), max(0, min(23, int(cfg["waste"]["hour"])))
    cfg["journal"]["days"] = max(0, min(3650, int(cfg["journal"]["days"])))
    r["threads"], r["min_hits"] = max(1, min(4, int(r["threads"]))), max(1, min(10, int(r["min_hits"])))
    return cfg


def picture_file(cid):
    """picture of the last recognition: only in RAM, replaced by the next one"""
    return os.path.join(RAMDIR, "last_%s.jpg" % cid)


def picture_time(cid):
    try:
        return int(os.path.getmtime(picture_file(cid)))
    except OSError:
        return 0


def log(level, text):
    os.makedirs(LOGDIR, exist_ok=True)
    try:
        if os.path.getsize(LOG_FILE) > 1024 * 1024:
            os.replace(LOG_FILE, LOG_FILE + ".1")
    except OSError:
        pass
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write("%s %-7s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), level, text))


# ------------------------------------------------------------------ LoxBerry notification

def notify(text, error=False):
    """LoxBerry notification (bash lib, otherwise PHP lib). Runs in the background."""
    def run():
        env = dict(os.environ, LBHOMEDIR=LBHOME)
        bash_lib = os.path.join(LBHOME, "libs", "bashlib", "notify.sh")
        php_lib = os.path.join(LBHOME, "libs", "phplib", "loxberry_log.php")
        try:
            if os.path.exists(bash_lib):
                subprocess.run(["bash", "-c", '. "$0"; notify "$1" "$2" "$3" $4', bash_lib, FOLDER, "daemon", text,
                                "err" if error else ""], env=env, timeout=30, capture_output=True)
            elif os.path.exists(php_lib):
                subprocess.run(["php", "-r", 'require_once $argv[1]; notify($argv[2], "daemon", $argv[3], $argv[4] === "1");',
                                php_lib, FOLDER, text, "1" if error else "0"], env=env, timeout=30, capture_output=True)
        except (OSError, subprocess.SubprocessError) as e:
            log("WARNING", "Benachrichtigung nicht möglich: %s" % e)
    threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------------ MQTT

def mqtt_details():
    try:
        sys.path.insert(0, os.path.join(LBHOME, "libs", "pythonlib"))
        from loxberry import io as lbio  # type: ignore  # LoxBerry >= 4.0.1
        d = lbio.mqtt_connectiondetails()
        if d and d.get("brokerhost"):
            return {"host": d.get("brokerhost"), "port": int(d.get("brokerport") or 1883),
                    "user": d.get("brokeruser") or None, "password": d.get("brokerpass") or None}
    except Exception:  # noqa: BLE001
        pass
    m = (read_json(GENERAL_JSON, {}) or {}).get("Mqtt") or {}
    try:
        port = int(m.get("Brokerport") or 1883)
    except (TypeError, ValueError):
        port = 1883
    return {"host": m.get("Brokerhost") or "localhost", "port": port,
            "user": m.get("Brokeruser") or None, "password": m.get("Brokerpass") or None}


class Mqtt:
    def __init__(self, prefix, on_command):
        self.prefix, self.on_command = prefix, on_command
        self.client, self.connected, self.error = None, False, ""
        self.on_connect_cb = None
        self.topics, self.on_value = set(), None              # proofs: topics of other plugins

    def start(self):
        try:
            import paho.mqtt.client as mqtt  # type: ignore
        except ImportError:
            self.error = "Python-Modul paho-mqtt fehlt (python3-paho-mqtt)"
            log("ERROR", self.error)
            return
        d = mqtt_details()
        try:
            c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION1, client_id="kennzeichen-%d" % os.getpid())
        except AttributeError:
            c = mqtt.Client(client_id="kennzeichen-%d" % os.getpid())
        if d["user"]:
            c.username_pw_set(d["user"], d["password"])
        c.will_set(self.prefix + "/service/online", "0", qos=1, retain=True)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        c.reconnect_delay_set(2, 60)
        self.client = c
        try:
            c.connect_async(d["host"], d["port"], 30)
            c.loop_start()
        except Exception as e:  # noqa: BLE001
            self.error = "MQTT %s:%s – %s" % (d["host"], d["port"], e)
            log("ERROR", self.error)

    def _on_connect(self, c, userdata, flags, rc, *a):
        rc = getattr(rc, "value", rc)
        if rc != 0:
            self.connected, self.error = False, "Broker lehnt ab (Code %s) – Benutzer/Passwort?" % rc
            log("ERROR", self.error)
            return
        self.connected, self.error = True, ""
        c.publish(self.prefix + "/service/online", "1", qos=1, retain=True)
        c.subscribe(self.prefix + "/+/cmd/#", qos=1)
        for t in list(self.topics):
            c.subscribe(t, qos=0)
        log("INFO", "MQTT verbunden")
        if self.on_connect_cb:
            self.on_connect_cb()

    def _on_disconnect(self, c, userdata, rc, *a):
        if self.connected:
            log("WARNING", "MQTT getrennt (%s)" % getattr(rc, "value", rc))
        self.connected = False

    def watch(self, topics):
        old, self.topics = self.topics, set(topics)
        if self.client and self.connected:
            for t in old - self.topics:
                self.client.unsubscribe(t)
            for t in self.topics - old:
                self.client.subscribe(t, qos=0)

    def _on_message(self, c, userdata, msg):
        if msg.topic in self.topics and self.on_value:
            self.on_value(msg.topic, msg.payload.decode("utf-8", "replace"), msg.retain)
        parts = msg.topic[len(self.prefix) + 1:].split("/")
        if len(parts) >= 3 and parts[1] == "cmd":
            payload = msg.payload.decode("utf-8", "replace").strip()
            if msg.retain or payload in ("", "0"):
                return                                   # a retained or "0" command is no command
            threading.Thread(target=self.on_command, args=(parts[0], parts[2]), daemon=True).start()

    def publish(self, topic, value, retain=True):
        if self.client and self.connected:
            self.client.publish(topic, str(value), qos=0, retain=retain)

    def stop(self):
        if self.client:
            try:
                self.client.publish(self.prefix + "/service/online", "0", qos=1, retain=True).wait_for_publish(2)
            except Exception:  # noqa: BLE001
                pass
            self.client.loop_stop()
            self.client.disconnect()


# ------------------------------------------------------------------ worker process

class WorkerError(Exception):
    pass


def has_border(cam):
    """is it known what is public? A blackened area shows nothing, so it only counts while it is visible"""
    return bool(cam.get("ground") or cam.get("hide_show") and cam.get("hide"))


def garages(cam):
    """areas with a door: the first one and the additional ones"""
    return [z for z in [cam.get("zone")] + [a for a in cam.get("areas") or [] if a["kind"] == "garage"] if z]


def in_garage(cam, pos):
    return any(presence.inside(pos, z) for z in garages(cam))


def place(cam, p):
    """where a car is, for the page and the Miniserver"""
    if p.get("present") is None:
        return "-"
    if not p["present"]:
        return "weg"
    hidden, areas = p.get("hidden"), cam.get("areas") or []
    if not hidden:
        a = next((a for a in areas if a["kind"] == "open" and presence.inside(p.get("pos"), a)), None)
        if a:
            return a["name"]
    if hidden or in_garage(cam, p.get("pos")):
        z = presence.garage_for(garages(cam), None, p)
        return z.get("name") or "Garage" if z else "Garage"
    if p.get("pos") and cam.get("ground") and not presence.inside(p["pos"], cam["ground"]):
        return "Straße"
    return "Grundstück" if p.get("pos") else "da"


def has_contact(cam):
    """is the contact of a garage door among the additional triggers?"""
    return any(w.get("kind") == "state" and is_contact(w.get("topic") or "") for w in cam.get("watch") or [])


def is_contact(topic):
    m = proofs.CONTACT.search(topic)
    return bool(m) and not m.group(2).startswith("input")


def public(cam, pos):
    """on the road or on other people's ground"""
    return bool(cam.get("hide_show")) and any(presence.inside(pos, a) for a in cam.get("hide") or []) or bool(cam.get("ground")) and not presence.inside(pos, cam["ground"])


def view_key(cam):
    return json.dumps([cam.get("hide"), cam.get("hide_views")])


def with_views(cam):
    """the camera with the learned views; they count only as long as the border is the same one"""
    d = (read_json(VIEWS_FILE, {}) or {}).get(cam["id"]) or {}
    return dict(cam, hide_views=(cam.get("hide_views") or []) + d["views"]) if cam.get("hide") and d.get("key") == view_key(cam) else cam


def lamps(cid, now=None):
    """places [x, y] that keep flickering"""
    now = now or time.time()
    return [[p["x"], p["y"]] for p in (read_json(LAMPS_FILE, {}) or {}).get(cid) or [] if p.get("lamp") and now - p["ts"] < LAMP_KEEP_S]


def learn_lamp(cid, pos, ts):
    """a light that was no headlight flash -> True if this place is new as a lamp"""
    d = read_json(LAMPS_FILE, {}) or {}
    rows = [p for p in d.get(cid) or [] if ts - p["ts"] < (LAMP_KEEP_S if p.get("lamp") else 3600)]
    far = lambda p: ((p["x"] - pos[0]) ** 2 + ((p["y"] - pos[1]) * 0.5625) ** 2) ** 0.5  # noqa: E731
    p = min(rows, key=far) if rows else None
    if not p or far(p) > LAMP_NEAR:
        p = {"x": pos[0], "y": pos[1], "n": 0, "first": ts, "ts": 0}
        rows.append(p)
    new = False
    if ts - p["ts"] >= LAMP_GAP_S:                             # several at once are one event
        p["n"] += 1
        if not p.get("lamp"):
            p["x"], p["y"] = (round(p[k] + (v - p[k]) / p["n"], 3) for k, v in (("x", pos[0]), ("y", pos[1])))
            new = p["lamp"] = p["n"] >= LAMP_N and ts - p["first"] >= LAMP_SPAN_S
        p["ts"] = ts
        d[cid] = rows[-20:]
        try:
            write_json(LAMPS_FILE, d, 0o600)
        except OSError as e:
            log("WARNING", "Lampen nicht speicherbar: %s" % e)
    return new


def learn_view(cam, view):
    d = read_json(VIEWS_FILE, {}) or {}
    old = d.get(cam["id"]) or {}
    d[cam["id"]] = {"key": view_key(cam), "views": ((old["views"] if old.get("key") == view_key(cam) else []) + [list(view)])[-8:]}
    try:
        write_json(VIEWS_FILE, d, 0o600)
    except OSError as e:
        log("WARNING", "Ansicht der Kamera nicht speicherbar: %s" % e)


def flash_values(d, light):
    """what counts as a headlight flash in this light: own values, else the usual ones"""
    own = ((d or {}).get("own") or {}).get(light) or {}
    return {k: own.get(k, x[2]) for k, x in FLASH_LIMITS.items()}


def flash_advice(tries, light):
    """values from the last tries at the own car -> dict or None. Some distance to what was measured, never looser than the limits"""
    rows = [t for t in tries if t["light"] == light and t["place"]][-5:]
    if not rows:
        return None
    want = {"need": 0.75 * min(t["rise"] for t in rows), "gap": 100 * max(t["dark"] for t in rows) + 25}
    return {k: int(min(max(want[k], FLASH_LIMITS[k][0]), {"need": 100, "gap": FLASH_LIMITS[k][1]}[k])) for k in want}


class Watcher:
    """bin/flash.py for one camera: looks for a headlight flash while a vehicle arrives"""

    def __init__(self, cam, seconds, out, on_event, flash=True, folder="", places=(), road=False, more=None):
        self.on_event, self.end = on_event, time.time() + seconds + 25      # opening the video, also a second time
        env = dict(os.environ, HOME=MODEL_HOME, USERPROFILE=MODEL_HOME, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", ORT_DISABLE_TELEMETRY="1")
        self.p = subprocess.Popen([VENV_PY, os.path.join(BINDIR, "flash.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=DATADIR)
        self.p.stdin.write((json.dumps({"camera": cam, "seconds": seconds, "out": out, "flash": flash, "film": folder, "lamps": list(places), "road": road, **(more or {})}) + "\n").encode("utf-8"))      # never as argument: it holds the password
        self.p.stdin.flush()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        done = False
        for raw in self.p.stdout:
            try:
                m = json.loads(raw.decode("utf-8"))
            except ValueError:
                continue
            done = done or m.get("type") == "end"
            self.on_event(m)
        if not done:
            self.on_event({"type": "end", "error": "Videoauswertung abgebrochen", "fps": 0})

    def longer(self, seconds, flash=False):
        """looks at least so long from now on; flash: from now on also for the headlight flash"""
        if flash or time.time() + seconds + 25 > self.end + 1:
            self.end = max(self.end, time.time() + seconds + 25)
            self.tell(until=time.time() + seconds, flash=flash)

    def tell(self, **kw):
        try:
            self.p.stdin.write((json.dumps(kw) + "\n").encode("utf-8"))
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass                                               # it has just ended

    def alive(self):
        if self.p.poll() is None and time.time() > self.end:
            self.stop()
        return self.p.poll() is None

    def stop(self):
        if self.p.poll() is None:
            self.p.kill()


class Looker:
    """bin/watch.py for all cameras that are to be looked at all the time"""

    def __init__(self, cams, on_event):
        self.key, self.on_event, self.started = json.dumps(cams, sort_keys=True), on_event, time.time()
        env = dict(os.environ, HOME=MODEL_HOME, USERPROFILE=MODEL_HOME, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", ORT_DISABLE_TELEMETRY="1")
        self.p = subprocess.Popen([VENV_PY, os.path.join(BINDIR, "watch.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=DATADIR)
        try:
            self.p.stdin.write((json.dumps({"cameras": cams}) + "\n").encode("utf-8"))
            self.p.stdin.flush()
        except OSError:
            pass                                               # it has ended already: alive() tells
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for raw in self.p.stdout:
            try:
                self.on_event(self, json.loads(raw.decode("utf-8")))
            except (ValueError, KeyError, TypeError) as e:
                log("WARNING", "Bildüberwachung: unbrauchbare Meldung (%s)" % type(e).__name__)

    def alive(self):
        return self.p.poll() is None

    def stop(self):
        if self.alive():
            self.p.kill()
        try:
            self.p.wait(5)
        except subprocess.TimeoutExpired:
            pass


def video_url(cam):
    """the video for the headlight flash: entered by the user, the camera address itself, or the small stream of an INSTAR"""
    url = str(cam.get("video") or "").strip()
    if url:
        return url if url.startswith("rtsp://") else ""
    url = str(cam.get("url") or "")
    if url.startswith("rtsp://"):
        return url
    u = urlsplit(url)
    if u.path.endswith("/snap.cgi") and "chn=" in u.query:
        return "rtsp://%s:554/livestream/12" % u.hostname
    if u.path == "/camera/0/snapshot":
        return "rtsp://%s:554/stream/0" % u.hostname
    return ""


class Worker:
    """starts worker.py on demand, talks JSON lines with it, kills it if it hangs"""

    def __init__(self):
        self.p, self.lines, self.starts, self.lock = None, None, [], threading.Lock()
        self.error = ""

    def installed(self):
        return os.path.exists(VENV_PY)

    def alive(self):
        return bool(self.p and self.p.poll() is None)

    def start(self):
        if self.alive():
            return
        if not self.installed():
            raise WorkerError("Erkennung ist nicht installiert (Reiter Einstellungen → Erkennung installieren)")
        now = time.time()
        self.starts = [t for t in self.starts if now - t < START_WINDOW]
        if len(self.starts) >= START_LIMIT:
            raise WorkerError("Erkennung ist %d-mal abgestürzt – nächster Versuch in %d min" % (
                len(self.starts), int((self.starts[0] + START_WINDOW - now) / 60) + 1))
        self.starts.append(now)
        os.makedirs(MODEL_HOME, exist_ok=True)
        env = dict(os.environ, HOME=MODEL_HOME, USERPROFILE=MODEL_HOME, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", ORT_DISABLE_TELEMETRY="1")
        self.p = subprocess.Popen([VENV_PY, os.path.join(BINDIR, "worker.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=env, cwd=DATADIR)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, args=(self.p, self.lines), daemon=True).start()

    @staticmethod
    def _read(p, lines):
        for raw in p.stdout:
            try:
                lines.put(json.loads(raw.decode("utf-8")))
            except ValueError:
                pass
        lines.put(None)

    def send(self, req):
        try:
            self.p.stdin.write((json.dumps(req) + "\n").encode("utf-8"))
            self.p.stdin.flush()
        except (OSError, ValueError, AttributeError):
            raise WorkerError("Erkennung abgestürzt")

    def call(self, req, timeout, on_frame=None):
        """-> the final answer; on_frame(frame) may return True to finish early"""
        with self.lock:
            self.start()
            self.send(req)
            end = time.time() + timeout
            while True:
                try:
                    m = self.lines.get(timeout=max(0.1, end - time.time()))
                except queue.Empty:
                    self.stop()
                    raise WorkerError("Erkennung antwortet nicht – neu gestartet")
                if m is None:
                    self.stop()
                    raise WorkerError("Erkennung abgestürzt")
                if m.get("type") == "frame":
                    if on_frame and on_frame(m):
                        self.send({"cmd": "stop"})
                        on_frame = None
                    continue
                if m.get("rss", 0) > MAX_RSS_MB:
                    log("WARNING", "Erkennung braucht %d MB – wird neu gestartet" % m["rss"])
                    self.stop()
                if m.get("ok") and self.starts:
                    self.starts = self.starts[-1:]          # it works: earlier crashes no longer count
                return m

    def stop(self):
        p, self.p = self.p, None
        if p and p.poll() is None:
            p.kill()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                pass


# ------------------------------------------------------------------ service

class Camera:
    """output values of one camera"""

    def __init__(self, cid):
        self.id = cid
        self.vals = {"busy": 0, "known": 0, "unknown": 0, "vehicle_id": 0, "confidence": 0, "counter": 0, "camera_ok": 1,
                     "courier": 0, "courier_id": 0, "delivered": 0, "passed": 0, "flash_why": 0}
        self.texts = {"flash_text": "-", "vehicle": "-", "event_ts": "-", "last_event": "-", "courier_name": "-", "last_delivery": "-", "lettering": "-", "courier_today": "-", "last_visit": "-", "waste_text": "-"}
        self.courier, self.said, self.day = None, {}, ""
        self.hold_until, self.last_seen, self.fails = 0, {}, 0
        self.error, self.last_scan, self.turned = "", {}, None
        self.hazy, self.hazy_ts, self.weather = 0, 0, 0        # scans without a view in a row, since when, shown as error since
        self.presence, self.recheck = {}, []
        self.stirs = None                                      # own cars at whose place something big has moved {id: time}, None = not known
        self.sent, self.full = {}, 0
        self.watcher, self.flash = None, {}                    # headlight flash: process and what the page shows
        self.opened, self.closed, self.film_due = {}, {}, []   # when a gate was opened or closed; plates read afterwards that may still have to be entered
        self.idle, self.late, self.done = 0, 0, 0              # alarms of the camera without any result in a row, one put off, end of the last scan
        self.begun, self.quiet, self.saved = 0, 0, 0           # start of the last complete scan, last alarm without any movement, how many of them
        self.light, self.how = "", {}                          # day, light (floodlights) or dark; how own cars were recognised {id: (kind, ts)}
        self.tuned_at, self.turn = 0, 0                         # when the picture looked as if the camera had turned; checked with the parked cars
        self.tune_next, self.tune_read = 0, False              # when the values of the camera are looked at again; already read
        self.tune = {}                                         # test of the picture settings, for the page
        self.look, self.focus, self.blur = {}, {}, 0           # movement in the picture, sharpness for the page, blurred readings in a row
        self.gate, self.gates = 0, []                          # last movement of the garage door, and the ones before
        self.scanning, self.stay, self.after, self.again = False, False, False, ""   # recognition runs, it waits for a car behind the door, only the lettering is still being read, what came meanwhile
        self.sure, self.stand = {}, []                         # how sure an own plate was read {id: (percent, time)}, where foreign cars stand [(x, y, time)]
        self.reads, self.things, self.read = [], [], {}        # from the pictures of the drive: readings of own plates, what moved where, confirmed {id: [times]}
        self.flurry, self.locked, self.lock_told = [], 0, 0    # lights lately [(ts, pos)], no signal until, when the user was told
        self.why_until = 0
        self.near, self.lit = {}, []                           # plates just confirmed {id: ts}, flashes not used yet
        self.at = {}                                           # where these plates were {id: (x, y, width)}


EVENT_TEXT = {"arrived": "eingetroffen", "left": "weggefahren", "stopped": "ist da (Zusteller)", "delivered": "Zustellung erfolgt",
              "passed": "vorbeigefahren",
              "here": "ist da", "gone": "war da", "by": "vorbeigefahren", "lettering": "Aufschrift gelesen", "flash": "Lichthupe erkannt"}
EVENT_NAME = dict(EVENT_TEXT, unknown="unbekanntes Fahrzeug", waste="morgen Abholung", waste_done="Müllabfuhr war da", blocked="Lichthupe ohne Signal")


def ocr_ready():
    return all(os.path.exists(os.path.join(OCR_DIR, n)) for n, _h in lettering.MODELS)


class Daemon:
    def __init__(self):
        self.cfg, self.mtime = load_config(), self._mtime()
        self.running, self.started = True, time.time()
        self.mqtt, self.udp_error, self.counter = None, "", 0
        self.cams, self.jobs = {}, queue.Queue()
        self.pending, self.lock = set(), threading.RLock()
        self.worker, self.events = Worker(), read_json(EVENTS_FILE, []) or []
        self.photo_q, self.hit_no = queue.Queue(HIT_MAX), 0    # pictures of lights that did not count
        self.flash_all = None                                  # content of FLASH_FILE, read when it is needed
        self.notes, self.films, self.film_ts = [], set(), 0    # entries that may still be confirmed, cameras with a waiting job
        self.flash_from, self.begun = {}, time.time()          # proofs that have already started looking for the headlight flash
        self.shots, self.waste, self.waste_ts, self.tidy_ts = [], {}, 0, 0
        self.wrong, self.wrong_mtime = read_json(WRONG_FILE, {}) or {}, self._mtime(WRONG_FILE)
        self.worker_error, self.warned = "", {}
        self.proofs = proofs.Proofs()
        self.tags = {}                                        # tags in the cars: near or not
        self.persons, self.moves = adapters.Persons(), []     # plugin Wo ist?: who is at home or coming, [(person, event, time)] still to be matched
        self.shelly, self.shelly_ts, self.shelly_names = adapters.Devices(time.time()), 0, ("shelly", {})
        self.tune_ts = 0
        self.onvif = {}                                       # camera id: subscription to the alarms of this camera
        self.looker, self.look_ts = None, 0
        self.sharp, self.clear = read_json(FOCUS_FILE, {}) or {}, read_json(CLEAR_FILE, {}) or {}
        self.watched = {}                                     # last value of the additional triggers
        self.speak_q, self.spoken, self.speech = queue.Queue(maxsize=20), read_json(SPOKEN_FILE, {}) or {}, {}

    def _mtime(self, path=None):
        try:
            return os.stat(path or CFG_FILE).st_mtime_ns
        except OSError:
            return 0

    def apply_config(self):
        ids = [c["id"] for c in self.cfg["cameras"]]
        with self.lock:
            fresh = [i for i in ids if i not in self.cams]
            self.cams = {i: self.cams.get(i) or Camera(i) for i in ids}
            for c in self.cams.values():
                c.sent, c.full = {}, 0
                saved = (read_json(PRESENCE_FILE, {}) or {}).get(c.id) or {}
                rows = [e for e in read_json(JOURNAL_FILE, []) or [] if e.get("camera") == c.id and e.get("event") in ("arrived", "left")]
                known = {"%s_%d" % (p, v["id"]) for v in self.cfg["vehicles"] for p in ("vehicle", "arrived", "left", "present")}
                known |= {"open_%d" % v["id"] for v in self.cfg["vehicles"] if v["access"]["flash"] and v["access"]["output"]}
                known |= {"close_%d" % v["id"] for v in self.cfg["vehicles"] if v["access"]["flash"] and v["access"]["close"]}
                known |= {n for n in ("open", "close") if any(k.startswith(n + "_") for k in known)}       # one trigger for all vehicles
                known |= {"%s_%d" % (p, s[0]) for s in self.services() for p in ("courier_day", "seen")}
                for k in known:
                    c.vals.setdefault(k, 0)
                for v in self.cfg["vehicles"]:
                    p = c.presence.setdefault(v["id"], saved.get(str(v["id"])) or {"present": None})
                    if p.get("hidden"):
                        p["garaged"] = True
                    e = next((e for e in rows if e.get("id") == v["id"]), {})
                    if p.get("present") == 0 and p.get("pos") and e.get("how") == "gone" and abs(e["ts"] - p.get("since", 0)) <= 5:
                        p.setdefault("unseen", p["since"])     # saved by an older version
                    if p.get("present") and "pos" in p and not p["pos"] and not p.get("hidden") and p.get("fix") and e.get("how") == "gone" and e.get("k") in self.wrong:
                        p["pos"] = list(p["fix"][:2])          # the same, marked as wrong by the user
                    c.vals["present_%d" % v["id"]] = 1 if c.presence[v["id"]].get("present") else 0
                for k in [k for k in c.vals if re.match(r"((vehicle|arrived|left|present|courier_day|seen|open|close)_\d+|open|close)$", k) and k not in known]:
                    del c.vals[k]
                for i in [i for i in c.presence if "present_%d" % i not in known]:
                    del c.presence[i]
                    c.texts.pop("place_%d" % i, None)
                self.courier_day(c)
        self.tidy_pictures()
        self.waste_update()
        self.learn_lettering(None)
        self.tidy_lettering()
        self.tidy_unknown()                                   # plates go as soon as the switch is off
        want = self.cfg["mqtt"]["prefix"] if self.cfg["mqtt"]["enabled"] else None
        if self.mqtt and self.mqtt.prefix != want:
            self.mqtt.stop()
            self.mqtt = None
        if want and not self.mqtt:
            self.mqtt = Mqtt(want, self.on_command)
            self.mqtt.on_connect_cb = self.resend
            self.mqtt.on_value = self.on_value
            self.mqtt.start()
        topics = {p["topic"] for v in self.cfg["vehicles"] for p in v["access"]["proofs"]}
        watch = {w["topic"] for cam in self.cfg["cameras"] for w in proofs.watches(cam)}
        self.watched = {k: v for k, v in self.watched.items() if k[0] in watch}
        for t in [t for t in list(self.proofs.last) if t not in topics]:
            self.proofs.last.pop(t, None)
        if self.cfg["shelly"]["enabled"]:
            self.shelly_names = adapters.shelly_names(LBHOME)
        self.shelly_ts = 0
        if self.mqtt:
            self.mqtt.watch(topics | watch | adapters.person_topics(self.cfg["woist"]) | set(adapters.starts(self.cfg["shelly"]))
                            | {"%s/%s/%s" % (self.shelly_names[0], d, x) for d in self.shelly_devices() for x in ("battery", "rssi", "online")})
        self.listen()
        return fresh

    def services(self):
        return lettering.service_list(self.cfg["courier"]) if self.cfg["courier"]["enabled"] else []

    def courier_day(self, c):
        """0 = not here yet today, 1 = drove past (a courier had nothing for us), 2 = delivered or visited. From the journal, so it survives a restart"""
        c.day = time.strftime("%Y-%m-%d")
        best = {}
        for e in read_json(JOURNAL_FILE, []) or []:
            if time.strftime("%Y-%m-%d", time.localtime(e["ts"])) != c.day:
                break                                          # newest first
            if e.get("k") in self.wrong:
                continue
            n = {"passed": 1, "by": 1, "delivered": 2, "gone": 2}.get(e["event"], 0)
            if n and e["camera"] == c.id and n > best.get(e.get("service"), (0,))[0]:
                best[e.get("service")] = (n, e["ts"])
        said = []
        for s in self.services():
            n, ts = best.get(s[0], (0, 0))
            c.vals["courier_day_%d" % s[0]] = n
            if n:
                said.append((ts, "%s: %s %s" % (s[1], ("war da" if n == 2 else "vorbeigefahren") if s[3] == "visit" else "zugestellt" if n == 2 else "vorbeigefahren, nichts dabei", time.strftime("%H:%M", time.localtime(ts)))))
        c.texts["courier_today"] = "; ".join(t for _ts, t in sorted(said)) or "-"

    def ask_consent(self):
        """one LoxBerry notification per installed version until the privacy information is confirmed"""
        mark = os.path.join(DATADIR, "datenschutz_gemeldet")
        if self.cfg["consent"]["info"]["ts"] or os.path.exists(mark):
            return
        notify("Kennzeichenerkennung: Bitte das Plugin öffnen und die Datenschutzerklärung bestätigen."
               + (" Vorher werden keine Kamerabilder geholt." if self.cfg["consent"]["ask"] else ""))
        try:
            open(mark, "w").close()
        except OSError as e:
            log("WARNING", "Merker nicht speicherbar: %s" % e)

    def first_look(self, cams):
        """who is there right now? At the start of the service and for a new camera (after an update the settings arrive a moment later)"""
        for cid in cams:
            self.trigger(cid, "Start")

    def resend(self):
        for c in list(self.cams.values()):
            c.full = 0

    # ---- triggers
    def listen(self):
        """alarms of the cameras over ONVIF; a changed address or login starts anew"""
        go = self.cfg["enabled"] and not self.cfg["consent"]["ask"]
        want = {c["id"]: focus.with_account(c) for c in self.cfg["cameras"] if go and c.get("onvif") is True}
        for i in [i for i, x in self.onvif.items() if i not in want or x.key != onvif.key(want[i])]:
            self.onvif.pop(i).stop()
        for i, c in want.items():
            if i not in self.onvif:
                self.onvif[i] = onvif.Listener(c, self.alarm, log)
                self.onvif[i].start()

    def look_check(self):
        """the process that looks at the pictures runs exactly as long as a camera needs it"""
        go = self.cfg["enabled"] and not self.cfg["consent"]["ask"] and self.worker.installed()
        keys = ("id", "url", "user", "password", "roi", "ground", "hide", "hide_show", "motion")
        want = [dict({k: c.get(k) for k in keys}, focus={"watch": bool(focus.settings(c).get("watch"))}) for c in self.cfg["cameras"]
                if go and (self.motion_on(c) or focus.settings(c).get("watch"))]
        x = self.looker
        if x and (not want or x.key != json.dumps(want, sort_keys=True) or not x.alive()):
            if want and not x.alive():
                log("WARNING", "Bildüberwachung beendet, Neustart in einer Minute")
                self.look_ts = time.time() + 60
            x.stop()
            self.looker = None
        for c in self.cams.values():
            if not any(w["id"] == c.id for w in want):
                c.look = {}
        if want and not self.looker and time.time() >= self.look_ts:
            self.looker = Looker(want, self.on_look)

    @staticmethod
    def motion_on(cam):
        return isinstance(cam.get("motion"), dict) and cam["motion"].get("on") is True

    def on_look(self, looker, m):
        c = self.cams.get(m["id"])
        if not c or looker is not self.looker and self.looker:
            return
        if m["type"] == "motion":
            c.look = dict(c.look, last=int(time.time()))
            self.trigger(c.id, "Bewegung im Bild")
        elif m["type"] == "beat":
            c.look = dict(c.look, beat=m["ts"], stir=m["stir"])
            if c.late and m["stir"] >= m["ts"] and c.quiet > c.done:      # something moves after all: do not wait any longer
                c.late = min(c.late, time.time())
        elif m["type"] == "state":
            c.look = dict(c.look, ok=m["ok"], text=m["text"])
            log("INFO" if m["ok"] else "WARNING", "%s: Bildüberwachung: %s" % (c.id, m["text"]))
        elif m["type"] == "sharp":
            self.on_sharp(c, m)
        elif m["type"] == "turned":
            self.on_turned(c)

    # ---- sharpness of the picture
    def usual(self, cid, m):
        """readings of this camera in the same light: without the floodlight the same picture has fewer details. A camera that looks somewhere else starts anew"""
        d = self.sharp.setdefault(cid, {}).setdefault(m.get("light") or ("night" if m.get("night") else "day"), {"vals": [], "view": None})
        if m.get("view"):
            if d["view"] and not presence.same_view(d["view"], m["view"]):
                d["vals"] = []
            d["view"] = m["view"]
        v = sorted(d["vals"])
        return d, v[int(len(v) * 0.75)] if len(v) >= SHARP_MIN else None

    def save_sharp(self):
        for i in [i for i in self.sharp if i not in self.cams]:
            del self.sharp[i]
        try:
            write_json(FOCUS_FILE, self.sharp)
        except OSError as e:
            log("WARNING", "Schärfewerte nicht speicherbar: %s" % e)

    def on_sharp(self, c, m):
        cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), {})
        if c.tune.get("busy") or c.weather:                    # not the usual picture; focusing does not help against fog
            return
        d, ref = self.usual(c.id, m)
        bad = bool(ref and m["value"] < SHARP_BAD * ref)
        c.blur = c.blur + 1 if bad else 0
        if not bad:
            d["vals"] = (d["vals"] + [m["value"]])[-SHARP_KEEP:]
        was = c.focus.get("bad")
        c.focus = dict(c.focus, value=m["value"], ref=ref, ts=int(time.time()), bad=c.blur >= SHARP_TIMES)
        self.save_sharp()
        if c.blur < SHARP_TIMES:
            if was:
                log("INFO", "%s: Bild ist wieder scharf" % c.id)
            return
        if focus.settings(cam).get("auto") and self.auto_focus(c, "tries", FOCUS_GAP_S, FOCUS_DAY):
            return
        if not was:
            log("WARNING", "%s: Bild ist unscharf (%s statt %s)" % (c.id, m["value"], ref))
            if self.cfg["notify"]["enabled"] and self.cfg["notify"]["camera"] and not focus.settings(cam).get("auto"):
                notify("Kennzeichenerkennung: Das Bild der Kamera %s ist unscharf." % (cam.get("name") or c.id))

    def auto_focus(self, c, name, gap, most):
        """-> True if the camera is told to focus; not too often, and not after it has refused"""
        d = self.sharp.setdefault(c.id, {})
        tries = [t for t in d.get(name) or [] if time.time() - t < 86400]
        if c.focus.get("busy") or c.focus.get("refused") or len(tries) >= most or tries and time.time() - tries[-1] < gap:
            return False
        d[name] = tries + [time.time()]
        self.save_sharp()
        c.focus = dict(c.focus, busy=True)
        self.jobs.put((c.id, "Scharfstellen"))
        return True

    def on_turned(self, c):
        """the camera has turned or zoomed: what was sharp before need not be sharp now"""
        cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), {})
        if c.tune.get("busy") or time.time() - c.tuned_at < 60:    # the test of the picture settings has changed the picture
            return
        c.blur = 0
        if any(p.get("present") and p.get("pos") and not p.get("hidden") for p in c.presence.values()):
            c.turn = time.time()                               # or only another light? The parked cars tell
            c.recheck = sorted(c.recheck + [time.time() + 1])
            return
        self.refocus(c, cam)

    def refocus(self, c, cam):
        c.turn = 0
        go = focus.settings(cam).get("auto") and self.auto_focus(c, "turned", TURN_GAP_S, TURN_DAY)
        log("INFO", "%s: Kamera hat sich bewegt%s" % (c.id, ", Schärfe wird nachgestellt" if go else ""))

    def do_focus(self, cid):
        c, cam = self.cams.get(cid), next((x for x in self.cfg["cameras"] if x["id"] == cid), None)
        if not c or not cam or self.cfg["consent"]["ask"]:
            return
        c.focus = dict(c.focus, busy=True, text="")
        last = {}

        def measure():
            r = self.worker.call({"cmd": "sharp", "camera": cam}, 45)
            if not r.get("ok"):
                raise focus.FocusError(r.get("error") or "Kein Bild der Kamera")
            last.update(r)
            return r["value"]
        log("INFO", "%s: Kamera wird scharfgestellt" % cid)
        try:
            r = focus.run(cam, measure, lambda: cid in self.pending or not self.running)
            text = "Schärfe von %s auf %s verbessert" % (r["before"], r["after"]) if r["better"] else "Schärfer geht es nicht, das Bild bleibt wie vorher (%s)" % r["before"]
            d, ref = self.usual(cid, last)
            if r["better"]:
                c.blur = 0
                d["vals"] = (d["vals"] + [r["after"]])[-SHARP_KEEP:]
            c.focus = dict(c.focus, ok=True, text=text, value=r["after"], ref=ref, ts=int(time.time()), bad=bool(ref and r["after"] < SHARP_BAD * ref), refused=False)
            self.save_sharp()
            log("INFO", "%s: %s" % (cid, text))
        except (focus.FocusError, WorkerError) as e:
            c.focus = dict(c.focus, ok=False, text=str(e), refused=isinstance(e, focus.Refused))
            log("WARNING", "%s: Scharfstellen: %s" % (cid, e))
        finally:
            c.focus = dict(c.focus, busy=False)
        if c.focus.get("bad") and self.cfg["notify"]["enabled"] and self.cfg["notify"]["camera"]:
            notify("Kennzeichenerkennung: Das Bild der Kamera %s ist unscharf und ließ sich nicht scharfstellen." % (cam.get("name") or cid))

    # ---- picture settings of the camera
    def tuned(self, cid, part="", **change):
        """what is known about the settings of a camera; written to the disk so that a test that was cut off can be put back.
        {"testing": values to put back, "night": {old, found, rows, applied, ...}, "day": {first, applied, modes: {light, day}}}"""
        d = read_json(TUNE_FILE, {}) or {}
        x = d.get(cid) or {}
        if any(k in x for k in ("old", "found", "rows", "applied")):       # 0.9.10 and 0.9.11 knew only the night
            old = x.pop("testing", None)
            x = {"night": x} if not old else {"night": {}, "testing": x.get("old") or {}}
        if change:
            old = (x.get(part) or {}) if part else x
            new = {k: v for k, v in dict(old, **change).items() if v is not None}
            d[cid] = dict(x, **{part: new}) if part else new
            write_json(TUNE_FILE, d, 0o600)
            x = d[cid]
        return x

    def tune_state(self, c, **change):
        d = self.tuned(c.id)
        n, y = d.get("night") or {}, d.get("day") or {}
        c.tune = {"busy": False, "text": "", "ok": True, "testing": d.get("testing") is not None, "night": n,
                  "day": dict(y, found=y.get("applied") or tune.best_day({m: x["rows"] for m, x in (y.get("modes") or {}).items()}, y.get("first") or {}))}
        c.tune.update(best=tune.recommended(d), own=d.get("own") or {}, base=d.get("base") or {}, now=d.get("now") or {})
        c.tune.update(change)

    def ask_tune(self, cid, what):
        c = self.cams.get(cid)
        if c and not c.tune.get("busy"):
            self.tune_state(c, busy=True, text="Test startet" if what in TESTS else "Werte werden gelesen" if what == "Kamerawerte lesen" else "Alte Werte werden eingestellt" if what.endswith("zurück") else "Werte werden übernommen")
            self.jobs.put((cid, what))

    def tune_check(self):
        """a restart or a lost connection in the middle of a test: the camera must not stay like that"""
        if time.time() < self.tune_ts:
            return
        self.tune_ts = time.time() + 60
        for c in list(self.cams.values()):
            if self.tuned(c.id).get("testing") is not None:
                self.ask_tune(c.id, "Kameratest zurück")
                continue
            if not c.tune:
                self.tune_state(c)
            cam, d = next((x for x in self.cfg["cameras"] if x["id"] == c.id), None), self.tuned(c.id)
            if not cam or focus.way(cam) != "instar" or c.tune.get("busy") or time.time() < c.tune_next:
                continue
            c.tune_next = time.time() + 600                        # not every minute if the camera does not answer
            if any(m in (d.get("own") or {}) for m in ("light", "day")) and d.get("lit") != tune.colour(time.time()):
                self.ask_tune(c.id, "Kamerawerte Licht")
            elif not c.tune_read:
                self.ask_tune(c.id, "Kamerawerte lesen")
            else:
                c.tune_next = 0

    def do_tune(self, cid, what):
        c, cam = self.cams.get(cid), next((x for x in self.cfg["cameras"] if x["id"] == cid), None)
        if not c or not cam or self.cfg["consent"]["ask"]:
            return
        text, ok, part = "", True, "day" if "Tag" in what else "night"
        quiet = what in ("Kamerawerte lesen", "Kamerawerte Licht")
        try:
            ctl = tune.Camera(cam)
            d = self.tuned(cid)
            if what in TESTS:
                if d.get("testing") is not None:
                    raise focus.FocusError("Zuerst müssen die alten Werte zurückgestellt werden")
                text = self.tune_test(c, cam, ctl, TESTS[what])
            elif what == "Kameratest zurück":
                ctl.write(d.get("testing") or {})
                self.tuned(cid, testing=None)
                text = "Die alten Werte gelten wieder"
            elif what == "Kamerawerte lesen":
                pass
            elif what == "Kamerawerte Licht" or what.startswith("Kamerawerte eigene "):
                if d.get("testing") is not None:
                    raise focus.FocusError("Zuerst müssen die alten Werte zurückgestellt werden")
                text = self.tune_own(cid, ctl, d, what)
            elif what.endswith("zurück"):
                ctl.write(dict((d.get("base") or {}).get(part) or {}, **((d.get(part) or {}).get("old") or {})))
                self.drop_own(cid, part)
                self.tuned(cid, part, applied=None, old=None, **({"found": None, "rows": None} if part == "night" else {}))
                text = "Die alten Werte gelten wieder"
            else:
                self.tune_state(c, busy=True, text="Werte werden übernommen")
                found = c.tune[part].get("found")
                if not found:
                    raise focus.FocusError("Zuerst testen")
                # by day the proposal was measured together with the other values of "first"; own values may apply at the moment
                new = dict((d.get("day") or {}).get("first") or {}, **found) if part == "day" else found
                if not (d.get(part) or {}).get("applied"):
                    now = ctl.read()                           # what applies now, not at the time of the test
                    self.tuned(cid, part, old={k: now[k] for k in new if k in now}, applied=found if part == "day" else True)
                ctl.write(new)
                self.drop_own(cid, part)
                text = "Neue Werte übernommen"
            try:
                self.tuned(cid, now=ctl.read())
                c.tune_read = True
            except focus.FocusError:
                if what == "Kamerawerte lesen":
                    raise
            if what not in TESTS and not quiet:             # the usual sharpness is another one now
                self.sharp.pop(cid, None)
                self.save_sharp()
            if text:
                log("INFO", "%s: Kamerawerte: %s" % (cid, text))
            text = "" if quiet else text
        except (focus.FocusError, WorkerError, OSError) as e:
            ok, text = False, str(e) if not isinstance(e, OSError) else "Werte nicht speicherbar"
            if self.tuned(cid).get("testing") is not None:
                text += ". Die alten Werte sind noch nicht zurückgestellt, das Plugin versucht es jede Minute wieder"
            if what != "Kamerawerte lesen":                    # tried again and again, the page shows it
                log("WARNING", "%s: Kamerawerte: %s" % (cid, text))
        finally:
            self.tune_state(c, ok=ok, text=text)
            c.tuned_at = time.time()
            c.recheck = sorted(c.recheck + [time.time() + 5])       # alarms were ignored meanwhile

    def tune_own(self, cid, ctl, d, what):
        """Values the user has set for one light; "" = back to those of before. The camera only has one set for the colour picture,
        so the values for floodlight and daylight are exchanged when it gets dark or light (tune_check)"""
        own, base, due = dict(d.get("own") or {}), dict(d.get("base") or {}), tune.colour(time.time())
        if what == "Kamerawerte Licht":
            ctl.write(dict(base.get("day") or {}, **(own.get(due) or {})))
            self.tuned(cid, lit=due)
            return "Werte für %s eingestellt" % tune.MODES[due]
        mode, _, text = what[len("Kamerawerte eigene "):].partition(" ")
        part, new = tune.PART[mode], tune.own_values(mode, text)
        if not new and mode not in own:
            return "Es gelten schon die Werte von vorher"
        if part not in base:
            now = ctl.read()
            base[part] = {k: now[k] for k in tune.KEYS[part] if k in now}
            self.tuned(cid, base=base)
        new = {k: n for k, n in new.items() if k in base[part]}
        own.pop(mode, None)
        if new:
            own[mode] = new
        ctl.write(dict(base[part], **(own.get("dark" if part == "night" else due) or {})))
        if not any(tune.PART[m] == part for m in own):
            base.pop(part)
        self.tuned(cid, own=own, base=base, **({"lit": due} if part == "day" else {}))
        return "Werte für %s %s" % (tune.MODES[mode], "gespeichert: " + tune.words(new) if new else "zurückgesetzt")

    def drop_own(self, cid, part):
        d = self.tuned(cid)
        if part in (d.get("base") or {}):
            self.tuned(cid, own={m: v for m, v in (d.get("own") or {}).items() if tune.PART[m] != part}, base={p: v for p, v in d["base"].items() if p != part})

    def tune_test(self, c, cam, ctl, want=""):
        """want: the light the user has chosen, empty = whatever there is now"""
        cars = [{"id": i, "pos": p["pos"]} for i, p in c.presence.items()
                if p.get("present") and p.get("pos") and not p.get("hidden") and not in_garage(cam, p["pos"])]
        if not cars:
            raise focus.FocusError("Zum Messen muss mindestens ein eigenes Auto sichtbar geparkt sein")
        night, r, t0 = ctl.night(), self.cfg["recognition"], time.time()
        mode, part = tune.mode(night, t0), "night" if night else "day"
        if want and mode != want:
            raise focus.FocusError("Test „%s“ nicht möglich: %s" % (tune.MODES[want], {
                "dark": "Die Kamera ist im Nachtmodus. Schalte zuerst die Scheinwerfer am Haus ein und warte eine halbe Minute" if want == "light" else "Es ist dunkel. Bitte am Tag testen",
                "light": "Es ist dunkel. Bitte am Tag testen" if want == "day" else "Die Kamera zeigt gerade ein Farbbild. Schalte zuerst die Scheinwerfer am Haus aus und warte eine halbe Minute",
                "day": "Es ist noch hell. Bitte nach Einbruch der Dunkelheit testen"}[mode]))
        d = self.tuned(c.id).get(part) or {}
        if c.weather:
            raise focus.FocusError(WEATHER + ". Bitte bei guter Sicht testen")
        if night and d.get("applied"):
            raise focus.FocusError("Die Werte für Dunkelheit sind schon übernommen. Für einen neuen Test zuerst „Werte zurücksetzen“ anklicken")

        def measure():
            for again in (True, False):
                x = self.worker.call({"cmd": "readable", "camera": cam, "threads": r["threads"], "vehicles": self.cfg["vehicles"], "tolerant": r["tolerant"], "expect": cars}, 90)
                if x.get("ok"):
                    return round(sum(x["scores"].values()) / len(cars), 3)
                if again:                                      # some cameras stop their pictures for a moment after a change
                    time.sleep(TUNE_WAIT_S)
            raise focus.FocusError(x.get("error") or "Kein Bild der Kamera")

        def stop():
            if c.id in self.pending or c.gate > t0 or not self.running:
                return True
            if ctl.night() != night:
                raise tune.Stopped("Abgebrochen, weil sich das Licht geändert hat. Die alten Werte gelten wieder")
            return False

        def check():
            if stop():
                raise tune.Stopped("Abgebrochen, weil eine Erkennung ansteht. Die alten Werte gelten wieder")
        old = {k: n for k, n in ctl.read().items() if k in tune.KEYS[part]}
        if not old:
            raise focus.FocusError("Die Kamera nennt für diese Beleuchtung keine Bildeinstellungen")
        tell = lambda t: c.tune.update(text="%s, teste: %s" % (tune.MODES[mode], t))  # noqa: E731
        log("INFO", "%s: Kamerawerte werden getestet (%s), bisher: %s" % (c.id, tune.MODES[mode], tune.words(old)))
        self.tuned(c.id, testing=old)
        try:
            if night:
                x = tune.run(ctl, old, measure, stop, tell=tell)
            else:
                first = d.get("first") if d.get("applied") or (d.get("first") or {}) == old or "day" in (self.tuned(c.id).get("base") or {}) else None      # values changed by hand: start anew
                rows = tune.run_day(ctl, old, first or old, measure, check, tell=tell)
        finally:
            now = ctl.read()
            if all(now.get(k) == n for k, n in old.items()):   # otherwise tune_check goes on trying
                self.tuned(c.id, testing=None)
        if max(row["score"] for row in (x["rows"] if night else rows)) < 0.3:
            raise focus.FocusError("Test nicht auswertbar: Die Kennzeichen der geparkten Autos waren mit keiner Einstellung lesbar. Vermutlich liegt es am Schlechtwetter (Nebel, starker Regen, Schnee) oder an Schmutz auf Kamera oder Kennzeichen. Es gelten wieder die Werte von vorher")
        if night:
            rows = x["rows"]
            self.tuned(c.id, "night", ts=int(time.time()), old=old, before=x["before"], after=x["after"], rows=rows, found=x["found"] or None)
        else:
            self.tuned(c.id, "day", first=first or old, modes=dict(d.get("modes") or {} if first else {}, **{mode: {"ts": int(time.time()), "rows": rows}}))
        for row in rows:
            log("INFO", "%s: Kamerawerte (%s): %s: %d %%" % (c.id, tune.MODES[mode], row["text"], round(100 * row["score"])))
        self.tune_state(c, busy=True)
        better = c.tune["best"].get(mode) != (rows[0].get("values") or old)
        return "Test „%s“ fertig. Es gelten wieder die Werte von vorher%s" % (tune.MODES[mode], ". Die empfohlenen Werte sind markiert" if better else ". Besser als bisher geht es nicht")

    def on_value(self, topic, payload, retained):
        self.proofs.message(topic, payload, retained)
        self.on_adapter(topic, payload, retained)
        for cam in self.cfg["cameras"]:
            for w in proofs.watches(cam):
                if w["topic"] != topic:
                    continue
                key = (topic, w["field"], cam["id"])
                value, old = proofs.value_of(payload, w["field"])[0], self.watched.get(key)
                if value is None:
                    continue
                self.watched[key] = value
                if retained:
                    continue                                   # what the broker has kept is the state from before
                if w["kind"] == "alarm":
                    hit = str(value).strip() not in ("", "0")
                else:
                    hit = proofs.equal(value, w["value"]) if w["kind"] == "event" else old is not None and old != value
                if hit:
                    if w["kind"] == "state" and is_contact(topic) and cam["id"] in self.cams:
                        self.cams[cam["id"]].gate = time.time()
                        self.cams[cam["id"]].gates = self.cams[cam["id"]].gates[-19:] + [time.time()]
                    self.trigger(cam["id"], "Auslöser " + w["name"])

    # ---- adapters: other plugins on this LoxBerry
    def on_adapter(self, topic, payload, retained):
        w, now = self.cfg["woist"], time.time()
        if w["enabled"] and topic.startswith(w["prefix"] + "/"):
            hit = self.persons.message(w["prefix"], topic, payload, retained, now)
            if hit and self.persons.online and any(hit[0] in who for who in adapters.drivers(w).values()):
                self.moves.append(hit + (now,))
                for cid in list(self.cams):
                    self.trigger(cid, "Adapter Wo ist?")
        if not self.cfg["shelly"]["enabled"]:
            return
        dev = adapters.device(topic, self.shelly_names[0])
        if dev:
            self.shelly.message(dev, topic, payload, retained, now)
        name = adapters.starts(self.cfg["shelly"]).get(topic)
        if name:
            on, old = str(payload).strip().lower() in adapters.YES, self.watched.get((topic, "", ""))
            self.watched[(topic, "", "")] = on
            if on and old is False and not retained:            # goes on
                for cid in list(self.cams):
                    self.trigger(cid, "Shelly " + name)

    def shelly_devices(self):
        """{device: has to be heard all the time} of the Shellys behind the triggers and proofs"""
        out = {}
        if self.cfg["shelly"]["enabled"]:
            for t, door in [(w["topic"], w["kind"] == "state" and is_contact(w["topic"])) for cam in self.cfg["cameras"] for w in proofs.watches(cam)] \
                    + [(p["topic"], False) for v in self.cfg["vehicles"] for p in v["access"]["proofs"]] + [(t, False) for t in adapters.starts(self.cfg["shelly"])]:
                dev = adapters.device(t, self.shelly_names[0])
                if dev:
                    out[dev] = out.get(dev) or door
        return out

    def shelly_check(self):
        """tells (once a week) when a sensor is going to fail: without the contact of the garage door drives are missed"""
        self.shelly_ts = time.time()
        for dev, door in self.shelly_devices().items():
            kind, text = self.shelly.trouble(dev, self.shelly_ts, door)
            if kind and time.time() - self.warned.get("shelly " + dev, 0) > 7 * 86400:
                self.warned["shelly " + dev] = time.time()
                text = "Shelly „%s“: %s.%s" % (adapters.nice(dev, self.shelly_names[1]), text, " Ohne den Kontakt am Tor entgehen dem Plugin Fahrten aus der Garage." if door else "")
                log("WARNING", text)
                self.warn("camera", text)
            elif not kind:
                self.warned.pop("shelly " + dev, None)

    def door_open(self, cam):
        """the contact of the garage door is a Shelly and says "open". Only with the adapter: other contacts may mean it the other way round"""
        return self.cfg["shelly"]["enabled"] and any(
            w["kind"] == "state" and w["topic"].endswith(("/window", "/contact", "/door")) and adapters.device(w["topic"], self.shelly_names[0])
            and str(self.watched.get((w["topic"], w["field"], cam["id"]))).strip().lower() in adapters.YES for w in proofs.watches(cam))

    def on_way(self):
        """{vehicle id: minutes} of the cars whose driver is coming home or has just come"""
        w, out, now = self.cfg["woist"], {}, time.time()
        for i, who in adapters.drivers(w).items() if w["enabled"] else ():
            n = [m for m in (self.persons.minutes(k, now) for k in who) if m is not None]
            if n:
                out[i] = min(n)
        return out

    def person_check(self):
        """somebody has gone or come: has a car driven that the camera could not recognise?"""
        now = time.time()
        for m in [m for m in list(self.moves) if now - m[2] >= adapters.WAIT_S[m[1]]]:
            busy = any(i in self.pending for i in self.cams)
            if busy and now - m[2] < 600:
                continue                                        # the camera first
            self.moves.remove(m)
            if self.cfg["woist"]["enabled"] and self.cfg["woist"]["book"]:
                self.person_drive(*m)

    def person_drive(self, who, event, at):
        own = {i for i, keys in adapters.drivers(self.cfg["woist"]).items() if who in keys}
        for c in list(self.cams.values()):
            cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), None)
            if not cam or not garages(cam) or not has_contact(cam):
                continue
            cars = []
            for v in self.cfg["vehicles"]:
                if v["id"] in own and v.get("enabled", True):
                    p, near = c.presence.get(v["id"]) or {}, [self.proofs.near(x)[0] for x in v["access"]["proofs"] if x.get("car")]
                    hidden = bool(p.get("hidden") or in_garage(cam, p.get("pos")))
                    cars.append({"id": v["id"], "present": p.get("present"), "hidden": hidden, "garaged": bool(p.get("garaged")), "since": p.get("since", 0),
                                 "tag": True if True in near else False if False in near else None})
            others = [e["ts"] for e in (read_json(JOURNAL_FILE, []) or [])[:200] if e.get("id") and e["id"] not in own and e.get("event") in ("arrived", "left") and e.get("k") not in self.wrong]
            vid, t = adapters.missed(event, at, cars, c.gates, others)
            way = self.heading(c, cam, t)[0] if vid else ""
            if way == ("away" if event == "arrived" else "near"):      # the pictures show the opposite
                vid, t = 0, "die Bilder zeigen die andere Richtung"
            if vid:
                self.tag_book(c, next(v for v in self.cfg["vehicles"] if v["id"] == vid), {"name": "Wo ist?"}, event, t, "person")
            else:
                log("INFO", "%s: Wo ist? meldet %s, keine Fahrt nachgetragen: %s" % (c.id, "eine Ankunft" if event == "arrived" else "eine Abfahrt", t))

    def on_command(self, cid, cmd):
        if cmd == "scan":
            self.trigger(cid, "MQTT")

    def alarm(self, cid, name):
        """alarm of the camera. Many cameras report "motion" all the time (rain, insects, trees). When that has led to nothing several
        times and the plugin watches the picture itself, the next one waits a little; it is never dropped"""
        c = self.cams.get(cid)
        near = any(n <= adapters.ETA_NEAR for n in self.on_way().values())       # an own car may come round the corner at any moment
        if c and name == "Bewegung" and c.idle >= IDLE_MAX and c.look.get("ok") and not near:
            pause = min(IDLE_S * (c.idle - IDLE_MAX + 1), IDLE_LONG_S)
            if time.time() < max(c.done, c.quiet) + pause:
                c.late = c.late or max(c.done, c.quiet) + pause
                return
            if self.calm(c):                                   # the pictures lag behind the alarm by a few seconds
                c.late = c.late or time.time() + CALM_S
                return
        self.trigger(cid, "ONVIF (%s)" % name)

    def calm(self, c):
        """-> True: the plugin watches the picture itself, and not even something small has moved since the last complete recognition.
        In doubt False"""
        now, look = time.time(), c.look
        return bool(look.get("ok") and now - look.get("beat", 0) < 15 and look.get("stir", now) < c.begun and now - c.begun < CALM_MAX_S
                    and now - c.gate > GATE_S and not (c.courier or c.recheck or c.weather or c.error or self.worker_error))

    def late_alarm(self, c):
        """an alarm was put off; now decide"""
        if self.calm(c):
            c.late, c.quiet, c.saved = 0, time.time(), c.saved + 1
        else:
            self.trigger(c.id, "ONVIF (Bewegung)")

    def trigger(self, cid, source):
        if self.cfg["consent"]["ask"]:
            log("WARNING", "Keine Erkennung: Die Datenschutzerklärung im Plugin ist noch nicht bestätigt")
            return False
        with self.lock:
            if not self.cfg["enabled"] or cid not in self.cams:
                if cid not in self.cams:
                    log("WARNING", "Auslösung für unbekannte Kamera „%s“ (%s)" % (cid[:40], source))
                return False
            if self.cams[cid].tune.get("busy") and source.startswith(("ONVIF", "Bewegung im Bild", "Nachkontrolle")):
                return False                              # the test itself changes the picture; it looks again at the end
            if cid in self.pending:                       # already waiting or running
                c = self.cams[cid]
                door = source.startswith("Auslöser ") and time.time() - c.gate < 5
                # a car may drive while the lettering is read; the garage door is worth more than any other running recognition
                if c.scanning and (c.after or door and not c.stay) and (door or not c.again):
                    c.again = source
                return True
            self.pending.add(cid)
        log("INFO", "%s: %s" % (cid, {"Nachkontrolle": source, "Start": "Erkennung beim Start"}.get(source) or "Auslösung durch " + source))
        self.jobs.put((cid, source))
        return True

    def read_queue(self):
        try:
            names = sorted(os.listdir(QUEUE_DIR))
        except OSError:
            return
        for n in names:
            m = re.match(r"^(?:scan|flash|flashmail|flashsite|flashstop|flashown|flashforget|flashclear|focus|focusok|tune|tunedark|tunelight|tuneday|tuneset|tuneundo|tunedayset|tunedayundo|tuneread|tuneown)\.([a-z0-9_]{1,20})$", n)
            path = os.path.join(QUEUE_DIR, n)
            try:
                age = time.time() - os.path.getmtime(path)
                with open(path, encoding="utf-8", errors="replace") as f:
                    words = f.read(100)
                os.remove(path)
            except OSError:
                continue
            if m and age < 20:                            # nothing from the time before a restart
                if n.startswith("focusok."):                  # the user says: this is sharp
                    self.sharp.pop(m.group(1), None)
                    self.save_sharp()
                    if m.group(1) in self.cams:
                        self.cams[m.group(1)].focus, self.cams[m.group(1)].blur = {}, 0
                elif n.startswith("tuneown."):
                    if re.match(OWN_RE, words):
                        self.ask_tune(m.group(1), "Kamerawerte eigene " + words)
                elif n.startswith("tune"):
                    self.ask_tune(m.group(1), {"tune": "Kameratest", "tunedark": "Kameratest dark", "tunelight": "Kameratest light", "tuneday": "Kameratest day", "tuneset": "Kamerawerte", "tuneundo": "Kamerawerte zurück", "tunedayset": "Kamerawerte Tag", "tunedayundo": "Kamerawerte Tag zurück", "tuneread": "Kamerawerte lesen"}[n.split(".")[0]])
                elif n.startswith("focus."):
                    c = self.cams.get(m.group(1))
                    if c and not c.focus.get("busy"):
                        c.focus = dict(c.focus, busy=True, text="", refused=False)
                        self.jobs.put((c.id, "Scharfstellen"))
                elif n.startswith("flashsite."):
                    self.flash_site(m.group(1), words)
                elif n.startswith("flashstop."):
                    self.flash_stop(m.group(1))
                elif n.startswith("flashclear."):
                    self.seen_clear(m.group(1))
                elif n.startswith(("flashown.", "flashforget.")):
                    self.flash_set(m.group(1), n.startswith("flashown."), words)
                elif n.startswith("flash"):
                    self.flash_test(m.group(1), n.startswith("flashmail."))
                else:
                    self.trigger(m.group(1), "HTTP")

    def scan_loop(self):
        while self.running:
            try:
                cid, source = self.jobs.get(timeout=0.5)
            except queue.Empty:
                if self.shots and self.cams:                   # a headlight flash after the end of the recognition
                    self.take_shots(next(iter(self.cams.values())))
                continue
            if source == "Nachlesen":
                try:
                    self.do_film(cid)
                except Exception as e:  # noqa: BLE001
                    log("ERROR", "%s: Nachlesen: interner Fehler: %s" % (cid, type(e).__name__))
                continue
            if source == "Scharfstellen":                      # one after the other: a recognition must not see a blurred picture
                try:
                    self.do_focus(cid)
                except Exception as e:  # noqa: BLE001
                    log("ERROR", "%s: Scharfstellen: interner Fehler: %s" % (cid, type(e).__name__))
                continue
            if source.startswith(("Kameratest", "Kamerawerte")):
                try:
                    self.do_tune(cid, source)
                except Exception as e:  # noqa: BLE001
                    log("ERROR", "%s: Kamerawerte: interner Fehler: %s" % (cid, type(e).__name__))
                continue
            me = self.cams.get(cid)
            if me:
                me.scanning, me.stay, me.after, me.again = True, source.startswith("Auslöser ") and time.time() - me.gate < GATE_S, False, ""
            try:
                self.scan(cid, source)
            except Exception as e:  # noqa: BLE001
                log("ERROR", "%s: interner Fehler: %s: %s" % (cid, type(e).__name__, e))
            finally:
                with self.lock:
                    self.pending.discard(cid)
                    again = me.again if me else ""
                    if me:
                        me.scanning, me.stay, me.after, me.again = False, False, False, ""
            if again:
                self.trigger(cid, again)

    def situation(self, c):
        """what a scan can change; the same before and after = nothing has happened"""
        return c.vals["counter"], [(i, p.get("present"), p.get("hidden"), p.get("missing")) for i, p in sorted(c.presence.items())], bool(c.courier)

    # ---- one recognition
    def scan(self, cid, source=""):
        cam = next((c for c in self.cfg["cameras"] if c["id"] == cid), None)
        c = self.cams.get(cid)
        if not cam or not c:
            return
        r, t0 = self.cfg["recognition"], time.time()
        vote = plates.Vote(self.cfg["vehicles"], r["min_hits"], r["min_conf"], r["tolerant"])
        res = {}
        reported, times, repeat = set(), [], self.cfg["repeat_minutes"] * 60
        tracks, view, r_min, final, spots, held, looks, fixes = {}, [], r["min_conf"], set(), {}, set(), {}, {}
        # behind the garage door nothing can be seen: do not search there
        expected = [{"id": i, "pos": p["pos"], "width": p.get("width"), "look": p.get("look"), "fix": p.get("fix")} for i, p in c.presence.items()
                    if p.get("present") and p.get("pos") and not p.get("hidden") and not in_garage(cam, p["pos"])]
        lost = [{"id": i, "pos": p["pos"], "width": p.get("width")} for i, p in c.presence.items() if p.get("present") == 0 and p.get("unseen") and p.get("pos")]      # vanished without being seen driving
        stood = set()                                          # own vehicles read at their parking place
        hints, sure = {}, set()                                # own vehicles that were read too badly to count, and those that count
        soft = {}                                              # own vehicles that were read, but not clearly: headlights dazzle the camera
        c.vals["busy"], c.late = 1, 0
        before, stay = self.situation(c), {i: dict(p) for i, p in c.presence.items()}
        self.publish(c)
        door = source.startswith("Auslöser ")
        by_hand, seconds = door or source in ("HTTP", "MQTT"), max(r["seconds"], STAY_S if t0 - c.gate < GATE_S else DOOR_S) if door else r["seconds"]
        if by_hand and any(v.get("enabled", True) and v["access"]["flash"] for v in self.cfg["vehicles"]):
            self.watch_flash(c, cam, seconds + FLASH_S)
        elif by_hand and self.film_on(cam):
            self.watch_flash(c, cam, seconds, auto=True, lights=False)
        elif source not in ("Nachkontrolle", "Start") and self.may_come(c):       # the camera has seen a movement, and a car is on its way
            self.watch_flash(c, cam, seconds + FLASH_S, auto=True)
        elif source not in ("Nachkontrolle", "Start") and self.film_on(cam):      # whoever drives there: its pictures are read afterwards
            self.watch_flash(c, cam, seconds + 15, auto=True, lights=False)

        def on_frame(f):
            if f.get("film"):                                  # a picture from before, read in between
                self.on_film(c, f)
                return bool(c.again)
            times.append(f["ms"])
            still = self.parked(c, f)                          # before the vote: a misread plate of a parked car is no foreign vehicle
            vote.add(f["plates"])
            if f.get("final"):
                final.update(plates.normalize(p["text"]) for p in f["plates"])
            view[:] = f.get("view") or view
            w, h = f.get("size") or (0, 0)
            for p in f["plates"]:
                v = plates.find_vehicle(p["text"], self.cfg["vehicles"], r["tolerant"])
                self.soften(soft, p, v, w, h, bool(f.get("final")))
                if not v and w and p.get("box"):
                    spots.setdefault(plates.normalize(p["text"]), []).append(((p["box"][0] + p["box"][2]) / 2.0 / w, (p["box"][1] + p["box"][3]) / 2.0 / h))
                if not v or not w or p["conf"] < r_min or p.get("weakest", 1) < 0.5 or not p.get("box"):
                    continue
                x1, y1, x2, y2 = p["box"]
                pos, width = ((x1 + x2) / 2.0 / w, (y1 + y2) / 2.0 / h), (x2 - x1) / float(w)
                t = tracks.setdefault(v["id"], presence.Track(pos, width))
                t.add(pos, width)
                t.visible = t.visible or bool(f.get("final"))
                s = c.presence.get(v["id"]) or {}              # read once where it is parked: enough to know that it has not left
                if s.get("present") and s.get("pos") and not s.get("hidden") and not t.moved and not presence.moved(s["pos"], pos, width) or presence.back(s, t):
                    stood.add(v["id"])
            looks.update({int(i): x for i, x in (f.get("looks") or {}).items()})
            for i, x in (f.get("stands") or {}).items():       # its place looks the same: plate unreadable, but the car is there
                p = c.presence.get(int(i)) or {}
                if p.get("present") and p.get("pos") and not p.get("hidden") and int(i) not in tracks:
                    still.setdefault(int(i), (tuple(p["pos"]), p.get("width") or 0.03))
                    looks[int(i)] = x
            for vid, (pos, width) in still.items():
                held.add(vid)
                t = tracks.setdefault(vid, presence.Track(pos, width))
                t.visible = t.visible or bool(f.get("final"))
            for vid, h in vote.confirmed_known().items():
                if vid in reported:
                    continue
                was, t = c.presence.get(vid, {}), tracks.get(vid)
                if source == "Nachkontrolle" or presence.back(was, t) or t and was.get("present") and not t.moved and not presence.moved(was.get("pos"), t.last, t.width):
                    continue                              # simply stands where it stood: not worth a message
                reported.add(vid)
                c.sure[vid] = (int(round(100 * h["conf"])), time.time())
                self.plate_seen(c, vid, t)
                fresh = time.time() - c.last_seen.get(vid, 0) > repeat
                c.last_seen[vid] = time.time()
                if fresh:                                 # a car that is simply parked there is not reported again and again
                    self.report(c, vid, h)
            return bool(c.again)                          # look on: does the car stay or leave? Only the garage door cuts it short
        try:
            res = self.worker.call({"cmd": "scan", "camera": with_views(cam), "seconds": seconds, "interval": r["interval"],
                                    "threads": r["threads"], "out": picture_file(cid), "vehicles": self.cfg["vehicles"],
                                    "tolerant": r["tolerant"], "whole": r["whole"], "show_unknown": self.cfg["keep_unknown"],
                                    "film": FILM_DIR if self.film_on(cam) else "", "min_conf": r["min_conf"],
                                    "expect": expected, "lost": lost,
                                    # after a trigger the car may still be on its way, otherwise do not wait
                                    # behind the garage door a driver may still be getting in: no early end, unless an own car has driven
                                    "wait": seconds if by_hand else 0, "stay": seconds if door and t0 - c.gate < GATE_S else 0}, seconds + 150, on_frame)
            if c.again:                                        # cut short, says nothing about who is there
                return
            self.worker_error = ""
            if not res["ok"]:
                if res.get("kind") == "camera":
                    self.camera_failed(c, res["error"])
                else:
                    self.worker_failed(res["error"])
            else:
                if c.fails >= 3:
                    self.warn("camera", "Kamera %s liefert wieder Bilder" % cid, clear=cid)
                c.fails, c.error, c.vals["camera_ok"] = 0, "", 1
                if res.get("turned") and not c.turned:
                    log("WARNING", "%s: %s, keine Bilder gespeichert" % (cid, "Öffentliche Grenze noch nicht festgelegt" if cam.get("hide_ask") else "Blick der Kamera passt nicht zur öffentlichen Grenze"))
                c.turned = {"why": "ask" if cam.get("hide_ask") else "view", "view": list(view)} if res.get("turned") else None
                if res.get("light"):
                    learn_view(cam, res["light"])
                    log("INFO", "%s: Anderes Licht, aber die geparkten Autos stehen an derselben Stelle im Bild: Die öffentliche Grenze passt" % cid)
                if res.get("clear"):
                    c.light = "dark" if str(res["clear"][1])[:1] == "n" else tune.colour(time.time())
                c.begun = t0
                ok = vote.confirmed_known()
                if c.turn and t0 >= c.turn:
                    if stood or held:
                        c.turn = 0
                        log("INFO", "%s: Anderes Licht, die geparkten Autos stehen an derselben Stelle: Die Kamera hat sich nicht bewegt" % cid)
                    else:
                        self.refocus(c, cam)
                if cam.get("hide") and not cam.get("hide_show") and not c.turned:
                    fixes = {i: [t.last[0], t.last[1], t.width] for i, t in tracks.items() if i in ok and i not in held and t.visible}
                likely = self.likely(c, cam, soft, set(ok) | held | stood, door or c.gate > t0 - GATE_S or self.door_open(cam), vote)
                tracks.update({i: soft[i]["track"] for i in likely})
                known = {i: t for i, t in tracks.items() if i in ok or i in held or i in stood or i in likely}
                if self.bad_weather(c, cam, res, expected, known, bool(ok or likely), door or c.gate > t0 - GATE_S):
                    view = []                                  # who cannot be seen now has not left
                for i, t in known.items():
                    if t.moved or not (c.presence.get(i) or {}).get("present"):
                        c.how[i] = ("soft" if i in likely else "plate", time.time())
                if res.get("stirred") is not None:             # who has something big moving at its place may be driving away
                    now = time.time()
                    c.stirs = {i: t for i, t in (c.stirs or {}).items() if now - t < presence.STILL_S}
                    c.stirs.update({i: now for i in res["stirred"]})
                self.update_presence(c, cam, known, view, source, t0, looks, fixes)
                for i in [i for i in ok if i in tracks and i not in held]:
                    t, was = tracks[i], stay.get(i) or {}
                    if t.moved or was.get("present") and was.get("pos") and not was.get("hidden") and presence.same_view(was.get("view"), view) and presence.moved(was["pos"], t.last, t.width):
                        self.drove(c, i, ok[i]["conf"])
                sure = set(known)
                hints = {i: dict(s, view=view, t0=t0) for i, s in soft.items() if i not in known}
                if door:
                    c.recheck = sorted(c.recheck + [time.time() + s for s in DOOR_RECHECK_S])
        except WorkerError as e:
            self.worker_failed(str(e))
        finally:
            c.vals["busy"] = 0
        foreign = {t: h for t, h in vote.confirmed_unknown().items() if not plates.misread(t, self.cfg["vehicles"])}
        unknown = {t: h for t, h in foreign.items() if not self.service_of([t])}      # adopted ones have their own values
        if not vote.confirmed_known() and unknown and source != "Nachkontrolle":
            text, h = max(unknown.items(), key=lambda kv: (kv[1]["hits"], kv[1]["conf"]))
            road = has_border(cam) and all(public(cam, p) for p in spots.get(text, [])[-1:])
            self.report(c, 0, h, "" if road else text, not self.standing(c, spots.get(text) or [], source))      # no plates from the public road
            if not road and time.time() - c.said.get("unknown", 0) > 900:
                c.said["unknown"] = time.time()
                self.speak("unknown")
        result = "wetter" if c.weather and not vote.confirmed_known() else "erkannt" if vote.confirmed_known() else "unbekannt" if foreign else "unsicher" if vote.unsure() or vote.confirmed_unknown() else "nichts"
        c.last_scan = {"ts": int(t0), "frames": vote.frames, "seconds": round(time.time() - t0, 1), "result": result,
                       "ms": int(sum(times) / len(times)) if times else 0}
        if not c.error and not self.worker_error:
            log("INFO", "%s: %s nach %d Bildern (%.1f s, %d ms je Bild)" % (cid, result, vote.frames, c.last_scan["seconds"], c.last_scan["ms"]))
        self.publish(c)
        if res.get("foreign") and not foreign and not [i for i in tracks if tracks[i].moved]:
            log("INFO", "%s: Ein Fahrzeug ist gefahren, ein Kennzeichen war daran nicht zu lesen (%d undeutlich)" % (cid, vote.weak))
        c.after = True
        if not c.error and not self.worker_error:
            self.look_for_courier(c, res.get("foreign", 0), foreign, final, source, spots, hints, sure)
            if res.get("own") and not c.again:
                self.learn_lettering(c, res["own"])
        c.done = time.time()
        if self.situation(c) != before or not source.startswith(("ONVIF (Bewegung)", "Nachkontrolle")):
            c.idle = 0
        elif source != "Nachkontrolle":
            c.idle += 1
        self.take_shots(c)                                     # last, so that no message has to wait for it

    def bad_weather(self, c, cam, res, expected, known, read, gate):
        """-> True: this scan says nothing about who is there. The picture has much less contrast than usual in this light and no own plate
        could be read, or all parked cars (at least two) vanished at once without driving. The error is shown from the second time on"""
        value, light = res.get("clear") or (None, "")
        vals, now = self.clear.get(c.id, {}).get(light, []), time.time()
        middle = lambda v: sorted(v)[len(v) // 2]  # noqa: E731
        # fog also makes the picture brighter: a brightness not known yet is compared with the least contrast that is usual by day or by night
        others = [middle(v) for k, v in self.clear.get(c.id, {}).items() if k[:1] == light[:1] and len(v) >= CLEAR_MIN]
        usual = middle(vals) if len(vals) >= CLEAR_MIN else min(others or [0])
        hazy = bool(value is not None and usual and value < HAZE * usual and not read)
        gone = len(expected) >= 2 and not known and not gate and not c.turned and now - (c.hazy_ts or now) < GONE_S
        if not hazy and not gone:
            if c.weather:
                log("INFO", "%s: Sicht ist wieder gut" % c.id)
            c.hazy, c.hazy_ts, c.weather = 0, 0 if known or not expected else c.hazy_ts, 0
            if read and value and not c.tune.get("busy"):      # only pictures in which a plate can be read are usual ones
                self.clear = {i: x for i, x in self.clear.items() if i in self.cams}
                self.clear.setdefault(c.id, {})[light] = (vals + [value])[-CLEAR_KEEP:]
                try:
                    write_json(CLEAR_FILE, self.clear)
                except OSError as e:
                    log("WARNING", "Kontrastwerte nicht speicherbar: %s" % e)
            return False
        c.hazy, c.hazy_ts = c.hazy + 1, c.hazy_ts or now
        if c.hazy >= 2 and not c.weather:
            c.weather = int(now)
            log("WARNING", "%s: %s. %s" % (c.id, WEATHER, "Kontrast %s statt %s" % (value, usual) if hazy else "Alle geparkten Autos sind auf einmal nicht mehr zu sehen"))
            if self.cfg["notify"]["enabled"] and self.cfg["notify"]["camera"]:
                notify("Kennzeichenerkennung, Kamera %s: %s." % (cam.get("name") or c.id, WEATHER))
        c.recheck = sorted(c.recheck + [now + (60 if c.hazy < 2 else 600)])[:4]       # tells by itself when the view is good again
        return True

    def soften(self, soft, p, v, w, h, final=False):
        """collects the readings of own vehicles that are not good enough one by one"""
        exact = bool(v)
        v = v or p["conf"] >= self.cfg["recognition"]["min_conf"] and plates.misread(p["text"], self.cfg["vehicles"])
        if not v or not w or not p.get("box") or p["conf"] < SOFT_CONF:
            return
        x1, y1, x2, y2 = p["box"]
        pos, width = ((x1 + x2) / 2.0 / w, (y1 + y2) / 2.0 / h), (x2 - x1) / float(w)
        s = soft.setdefault(v["id"], {"exact": 0, "like": 0, "conf": 0, "track": presence.Track(pos, width)})
        s["exact" if exact else "like"] += 1
        s["conf"] = max(s["conf"], p["conf"])
        s["track"].add(pos, width)
        s["track"].visible = s["track"].visible or final

    def likely(self, c, cam, soft, clear, gate, vote):
        """which of them count for coming and leaving: the whole plate read several times, or a car that comes out of the own garage and was
        read nearly right. It never counts as recognised: no message to the Miniserver "vehicle recognised", nothing for opening a door"""
        out, names, way = set(), {v["id"]: v["name"] for v in self.cfg["vehicles"]}, self.on_way()
        for i, s in soft.items():
            if i in clear:
                continue
            t = s["track"]
            if s["exact"] >= 2 or gate and s["exact"] + s["like"] >= 3 and t.moved and in_garage(cam, t.first) or i in way and s["exact"] + s["like"] >= 2 and t.moved and not (c.presence.get(i) or {}).get("present"):
                out.add(i)
            if t.moved or not (c.presence.get(i) or {}).get("present"):
                log("INFO", "%s: %s nur unsicher gelesen (%d Bilder, höchstens %d %%)%s" % (c.id, names.get(i, "?"), s["exact"] + s["like"], round(100 * s["conf"]),
                                                                                          ", zählt für Ankunft und Abfahrt" if i in out else ""))
        if gate and not out and vote.weak:
            log("INFO", "%s: Torbewegung: %d Kennzeichen waren nicht lesbar" % (c.id, vote.weak))
        return out

    def parked(self, c, f):
        """At night a plate may be overexposed: unreadable, or one or two characters wrong. If it is exactly where an own car is parked,
        that car is still there. Such a plate is taken out of the picture's list; it never counts as recognised"""
        (w, h), r, out = f.get("size") or (0, 0), self.cfg["recognition"], {}
        for p in list(f["plates"]) if w else []:
            if not p.get("box") or plates.find_vehicle(p["text"], self.cfg["vehicles"], r["tolerant"]) and p["conf"] >= r["min_conf"]:
                continue
            x1, y1, x2, y2 = p["box"]
            pos, width = ((x1 + x2) / 2.0 / w, (y1 + y2) / 2.0 / h), (x2 - x1) / float(w)
            for v in self.cfg["vehicles"]:
                s = c.presence.get(v["id"]) or {}
                if not s.get("present") or s.get("hidden") or not s.get("pos") or presence.moved(s["pos"], pos, min(width, s.get("width") or width)):
                    continue
                if p["conf"] < r["min_conf"] or p.get("weakest", 1) < 0.5 or plates.nearly(p["text"], v["plate"]):
                    out[v["id"]] = (tuple(s["pos"]), s.get("width") or width)
                    f["plates"].remove(p)
                    break
        return out

    # ---- spoken messages
    def speak(self, event, name="", category="", vid=0, vehicle=False):
        """only puts it into the queue, nobody has to wait for the Miniserver"""
        t = self.cfg["tts"]
        e = speech.clean(t)[1].get(event) if t["enabled"] else None
        if not e or not e["zones"] or vehicle and vid in t["skip"]:
            return
        if speech.is_quiet(t["quiet"]):
            log("INFO", "Sprachmitteilung unterdrückt (Sperrzeit): %s" % EVENT_NAME[event])
            return
        known = [v["plate"] for v in self.cfg["vehicles"]] + [o.get("plate") for k in ("own", "more") for o in self.cfg["courier"][k] if isinstance(o, dict)]
        try:
            self.speak_q.put_nowait((time.time(), event, speech.compose(e["text"], event, name, category, known)))
        except queue.Full:
            log("WARNING", "Sprachmitteilung verworfen: zu viele auf einmal")

    def speak_loop(self):
        denied = 0
        while self.running:
            try:
                ts, event, text = self.speak_q.get(timeout=0.5)
            except queue.Empty:
                continue
            t, now = self.cfg["tts"], time.time()
            zones, events = speech.clean(t)
            if now - ts > speech.OLD_S or not t["enabled"] or now < denied or speech.is_quiet(t["quiet"]):
                continue                                       # late news is no news
            error, n = "", 0
            for z in [z for z in zones if z["id"] in events.get(event, {}).get("zones", [])]:
                try:
                    say = speech.differ(text, self.spoken.get(z["input"]))
                    speech.send(speech.miniserver(read_json(GENERAL_JSON, {}), t["ms"]), z["input"], say)
                    self.spoken[z["input"]] = say
                    n += 1
                except speech.Denied as e:
                    error, denied = str(e), now + speech.DENIED_S
                    break
                except speech.SpeechError as e:
                    error = str(e)
            try:
                write_json(SPOKEN_FILE, self.spoken, 0o600)
            except OSError as e:
                log("WARNING", "Sprachmitteilung: Merker nicht speicherbar: %s" % e)
            self.speech = {"ts": int(now), "text": text, "zones": n, "error": error}
            log("WARNING" if error else "INFO", "Sprachmitteilung: %s" % (error or "„%s“ an %d Zone(n)" % (text, n)))
            for _ in range(int(2 * (4 + len(text) / 12.0))):   # let it finish, the next one would cut it off
                if not self.running:
                    return
                time.sleep(0.5)

    # ---- headlight flash: the trigger for a gate, if plate or proofs of the vehicle allow it. The test sends nothing
    # ---- pictures of the drive, read afterwards
    def film_on(self, cam):
        return bool(FILM_DIR and self.cfg["recognition"].get("film") and video_url(cam) and not cam.get("hide_ask"))

    def film_ready(self, c):
        """pictures are waiting. A running recognition reads them itself when it has time"""
        if c.id not in self.films:
            self.films.add(c.id)
            self.jobs.put((c.id, "Nachlesen"))

    def do_film(self, cid):
        self.films.discard(cid)
        c, cam = self.cams.get(cid), next((x for x in self.cfg["cameras"] if x["id"] == cid), None)
        if not c or not cam or not self.film_on(cam) or not film.waiting(FILM_DIR, cid):
            return
        r = self.cfg["recognition"]

        def on_frame(f):
            self.on_film(c, f)
            return not self.jobs.empty()                       # whatever happens now is more important
        try:
            self.worker.call({"cmd": "film", "camera": with_views(cam), "film": FILM_DIR, "seconds": 30, "vehicles": self.cfg["vehicles"], "tolerant": r["tolerant"], "threads": r["threads"],
                              "min_conf": r["min_conf"], "expect": [{"id": i, "pos": p["pos"]} for i, p in c.presence.items() if p.get("present") and p.get("pos") and not p.get("hidden")]}, 90, on_frame)
        except WorkerError as e:
            log("WARNING", "%s: Bilder der Fahrt nicht lesbar: %s" % (cid, e))
            film.tidy(FILM_DIR, time.time())
            return
        if film.waiting(FILM_DIR, cid):
            self.film_ready(c)

    def on_film(self, c, f):
        """one picture of the drive has been read"""
        r, (w, h), ts, now = self.cfg["recognition"], f["size"], f["ts"], time.time()
        c.things = [x for x in c.things if now - x[0] < film.KEEP_S] + [(ts, tuple(f["thing"]))]
        c.reads = [x for x in c.reads if now - x[0] < film.KEEP_S]
        for p in f["plates"]:
            v = plates.find_vehicle(p["text"], self.cfg["vehicles"], r["tolerant"])
            if not v or p["conf"] < r["min_conf"] or p.get("weakest", 1) < 0.5:
                continue
            x1, y1, x2, y2 = p["box"]
            pos, width, s = ((x1 + x2) / 2.0 / w, (y1 + y2) / 2.0 / h), (x2 - x1) / float(w), c.presence.get(v["id"]) or {}
            if s.get("present") and s.get("pos") and not s.get("hidden") and not presence.moved(s["pos"], pos, width):
                continue                                       # only parked there while something else drives
            c.reads.append((ts, v["id"], p["conf"]))
            mine = [x for x in c.reads if x[1] == v["id"] and abs(x[0] - ts) <= 60]
            if len(mine) >= r["min_hits"] and not any(abs(t - ts) <= DRIVE_S for t in c.read.get(v["id"]) or []):
                self.film_read(c, v, max(x[0] for x in mine), max(x[2] for x in mine), len(mine))

    def film_read(self, c, v, ts, conf, n):
        """the plate of this car was on the pictures of the drive"""
        now = time.time()
        c.sure[v["id"]] = (int(round(100 * conf)), now)
        c.read[v["id"]] = [t for t in c.read.get(v["id"]) or [] if now - t < 3600] + [ts]
        log("INFO", "%s: %s: Kennzeichen in den Bildern der Fahrt gelesen (%d Bilder, %d %%)" % (c.id, v["name"], n, round(100 * conf)))
        if now - ts < 90 and now - c.last_seen.get(v["id"], 0) > self.cfg["repeat_minutes"] * 60:
            c.last_seen[v["id"]] = now
            self.report(c, v["id"], {"hits": n, "conf": conf})
        if v["access"]["flash"] and now - ts <= FLASH_S and not any(g > ts for g in c.gates):
            with self.lock:                                    # it counts from when the plate was seen, not from now
                c.near[v["id"]] = max(ts, c.near.get(v["id"], 0))
                c.at.pop(v["id"], None)                        # where it was then says nothing about now
            self.match_flash(c)
        c.film_due = c.film_due + [(now + 100, v["id"], ts)]

    def heading(self, c, cam, at, before=60, after=60):
        """-> ("near" | "away" | "", name of the area) of what drove around this time"""
        own = [x for x in c.things if not public(cam, (x[1][0] + x[1][2] / 2.0, x[1][1] + x[1][3] / 2.0))]       # not who passes on the road
        way, z = film.direction(film.drive(own, at, before, after), garages(cam) + [a for a in cam.get("areas") or [] if a["kind"] == "open"])
        return way, (z.get("name") or "Garage") if z else ""

    def film_check(self):
        """the plate was read afterwards, and neither the recognition nor the fob has noticed that the car has come or gone"""
        now = time.time()
        for c in list(self.cams.values()):
            cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), {})
            for due in [d for d in c.film_due if now >= d[0]]:
                c.film_due.remove(due)
                vid, ts = due[1:]
                v, p = next((x for x in self.cfg["vehicles"] if x["id"] == vid), None), c.presence.get(vid) or {}
                if v and p.get("since", 0) < ts - DRIVE_S:
                    self.drove(c, vid, c.sure.get(vid, (0, 0))[0] / 100.0, ts)
                if not v or v.get("street") or not garages(cam) or not has_contact(cam) or p.get("since", 0) >= ts - DRIVE_S:
                    continue
                way = self.heading(c, cam, ts)[0]
                if p.get("present") == 0 and way != "away" and any(ts - 30 <= g <= ts + 120 for g in c.gates):
                    self.tag_book(c, v, {"name": ""}, "arrived", ts, "plate")
                elif p.get("present") == 1 and p.get("hidden") and way == "away" and any(ts - 180 <= g <= ts + 30 for g in c.gates):
                    self.tag_book(c, v, {"name": ""}, "left", ts, "plate")
        self.annotate()

    def annotate(self):
        """The plate decides, everything else confirms it: completes the newest entries with what else says so"""
        now, new = time.time(), {}
        self.notes = [n for n in self.notes if now < n["until"]]
        for n in self.notes:
            c, cam, v = self.cams.get(n["camera"]), next((x for x in self.cfg["cameras"] if x["id"] == n["camera"]), {}), next((x for x in self.cfg["vehicles"] if x["id"] == n["id"]), None)
            if not c or not v:
                continue
            got, came = {}, n["event"] == "arrived"
            if n["how"] == "plate" or any(abs(t - n["ts"]) <= DRIVE_S for t in c.read.get(v["id"]) or []):
                got["plate"] = True
            for p in v["access"]["proofs"]:
                if p.get("car") and (self.proofs.near(p, now)[0] is True and now - self.proofs.since(p) < 1800 if came else self.proofs.near(p, now)[0] is False):
                    got["by"] = p["name"]
            who = [self.persons.who.get(k) or {} for k in adapters.drivers(self.cfg["woist"]).get(v["id"], [])] if self.cfg["woist"]["enabled"] and self.persons.online else []
            if any(p.get("home") == 1 and now - p.get("came", 0) < 1800 if came else p.get("home") == 0 and now - p.get("went", 0) < 5400 for p in who):
                got["person"] = True                           # not who it was
            way, area = self.heading(c, cam, n["ts"])
            if way:
                got.update(way=way, area=area)
            if {k: x for k, x in got.items() if n["got"].get(k) != x}:
                n["got"].update(got)
                new[n["k"]] = dict(n["got"])
        if not new:
            return
        with self.lock:
            rows = read_json(JOURNAL_FILE, []) or []
            for e in rows[:200]:
                e.update(new.get(e.get("k"), {}))
            try:
                write_json(JOURNAL_FILE, rows, 0o600)
            except OSError as e:
                log("ERROR", "Protokoll nicht speicherbar: %s" % e)

    def may_come(self, c):
        """does a car with the headlight flash come home? Its fob has just appeared, or it is away"""
        way = self.on_way()
        return any(v.get("enabled", True) and v["access"]["flash"] and (v["id"] in way or (c.presence.get(v["id"]) or {}).get("present") == 0
                                                                       or any(self.proofs.fresh(p) for p in v["access"]["proofs"])) for v in self.cfg["vehicles"])

    def flash_check(self):
        """the fob in the car comes near: look at the video at once, whether or not the camera has noticed the car"""
        now, every = time.time(), any(self.film_on(cam) for cam in self.cfg["cameras"])
        for v in self.cfg["vehicles"]:
            for p in v["access"]["proofs"] if v.get("enabled", True) and (v["access"]["flash"] or every) else []:
                fresh = self.proofs.fresh(p, now)              # first: this is what notices the coming and going
                k, at = (v["id"],) + self.proofs.key(p), self.proofs.since(p)
                if at <= self.flash_from.get(k, self.begun) or not fresh:
                    continue
                self.flash_from[k] = at
                if now - at > COMING_S:
                    continue
                for cam in self.cfg["cameras"]:
                    c = self.cams.get(cam["id"])
                    if c and video_url(cam):
                        log("INFO", "%s: %s: „%s“ ist gekommen, der Videostrom wird beobachtet" % (c.id, v["name"], p["name"]))
                        self.watch_flash(c, cam, COMING_S, auto=True)
        for c in list(self.cams.values()):
            if c.lit:                                          # a flash was there before the fob was heard
                self.match_flash(c)

    def watch_flash(self, c, cam, seconds, test=False, mail=False, auto=False, lights=True, site=None):
        """site: {"vehicle", "kind"}, test with the page on the phone
        auto: nobody has asked for it, so nothing is reported when it does not work. lights=False: nobody is expected who may flash,
        only pictures of the drive are collected; looking for the flash takes three times as much of the processor"""
        lights = test or lights and any(v.get("enabled", True) and v["access"]["flash"] for v in self.cfg["vehicles"])
        if c.watcher and c.watcher.alive():
            if not test:
                if not c.flash.get("test"):
                    c.watcher.longer(seconds, lights and not c.flash.get("lights", True))
                    c.flash["lights"] = lights or c.flash.get("lights", True)
                return
            c.watcher.stop()
        if auto and (not video_url(cam) or not self.worker.installed() or c.flash.get("error") and time.time() - c.flash.get("ts", 0) < 600):
            return                                             # a wrong password over and over again would lock the user
        url = video_url(cam)
        c.flash = {"lights": lights, "running": bool(url), "test": test, "ts": int(time.time()), "hits": [], "weak": [], "fps": 0, "error": "" if url else "Adresse des Videostroms fehlt"}
        if mail:
            c.flash["mail"] = "wait"
        if site:
            c.flash.update(site=site, tries=[], until=int(time.time() + seconds))
        if not url or not self.worker.installed():
            c.flash.update(running=False, error=c.flash["error"] or "Erkennung ist nicht installiert")
            log("WARNING", "%s: Lichthupe: %s" % (c.id, c.flash["error"]))
            self.start_mail(c, c.flash)
            return
        try:
            os.remove(os.path.join(RAMDIR, "flash_%s.jpg" % c.id))      # an old picture must not go with a new result
        except OSError:
            pass
        me = c.flash                                           # a late answer of an earlier process must not change this one
        try:
            c.watcher = Watcher(dict(with_views(cam), url=url), seconds, os.path.join(RAMDIR, "flash_%s.jpg" % c.id), lambda m: self.flash_event(c, me, m), lights, FILM_DIR if self.film_on(cam) else "", lamps(c.id),
                                bool(site) or any(v.get("enabled", True) and v["access"]["flash"] and v["access"]["close"] for v in self.cfg["vehicles"]),
                                dict(self.flash_loosest(c.id, bool(site)), **({"live": os.path.join(RAMDIR, "live_%s.jpg" % c.id)} if site else {})))
        except OSError as e:
            c.flash.update(running=False, error=str(e))
            self.start_mail(c, me)

    def flash_test(self, cid, mail=False):
        cam, c = next((x for x in self.cfg["cameras"] if x["id"] == cid), None), self.cams.get(cid)
        if cam and c and not self.cfg["consent"]["ask"]:
            log("INFO", "%s: Lichthupen-Test gestartet" % cid)
            self.watch_flash(c, cam, FLASH_TEST_S, True, mail)

    # ---- test with the page on the phone: several tries, each one is explained; where the car stood is remembered
    def flash_data(self, cid):
        if self.flash_all is None:
            self.flash_all = read_json(FLASH_FILE, {}) or {}
        return self.flash_all.setdefault(cid, {})

    def flash_keep(self):
        try:
            with self.lock:                                    # the video, the pictures and the recognition run in threads of their own
                write_json(FLASH_FILE, {k: v for k, v in self.flash_all.items() if v}, 0o600)
        except OSError as e:
            log("WARNING", "Werte der Lichthupe nicht speicherbar: %s" % e)

    def flash_loosest(self, cid, test=False):
        """for bin/flash.py, which does not know the kind of light; a test shows what was only just missed, too"""
        rows = [flash_values(self.flash_data(cid), m) for m in tune.MODES]
        return {"strong": min(r["need"] for r in rows), "dark": 0.9 if test else max(r["gap"] for r in rows) / 100.0}

    def flash_site(self, cid, words):
        cam, c = next((x for x in self.cfg["cameras"] if x["id"] == cid), None), self.cams.get(cid)
        m = re.match(r"^(\d{1,6}) (open|close)$", words)
        v = m and next((x for x in self.cfg["vehicles"] if x["id"] == int(m.group(1))), None)
        if not cam or not c or not v or self.cfg["consent"]["ask"]:
            return
        log("INFO", "%s: Lichthupen-Test am Handy gestartet: %s, %s" % (cid, v["name"], "Wegfahren" if m.group(2) == "close" else "Ankommen"))
        try:
            os.remove(os.path.join(RAMDIR, "live_%s.jpg" % cid))
        except OSError:
            pass
        self.watch_flash(c, cam, FLASH_SITE_S, True, site={"vehicle": v["id"], "kind": m.group(2)})

    def flash_stop(self, cid):
        c = self.cams.get(cid)
        if c and c.flash.get("site") and c.flash.get("running"):
            c.flash = dict(c.flash, running=False, stopped=True)      # a new object: what the process still says does not count any more
            if c.watcher:
                c.watcher.stop()

    def flash_set(self, cid, own, words):
        """own values for one kind of light ("dark need=60,gap=50", without values: the usual ones again), or forget a place ("1 open")"""
        if cid not in self.cams:
            return
        d, w = self.flash_data(cid), words.split(" ")
        if own and w[0] in tune.MODES:
            try:
                new = {k: int(v) for k, v in (x.split("=") for x in w[1].split(","))} if len(w) > 1 else {}
            except ValueError:
                return
            new = {k: min(max(v, FLASH_LIMITS[k][0]), FLASH_LIMITS[k][1]) for k, v in new.items() if k in FLASH_LIMITS}
            d.setdefault("own", {}).pop(w[0], None)
            if new:
                d["own"][w[0]] = new
            log("INFO", "%s: Lichthupe bei %s: %s" % (cid, tune.MODES[w[0]], "mindestens %(need)d heller, dazwischen höchstens %(gap)d %%" % flash_values(d, w[0])))
        elif not own and len(w) == 2:
            (d.get("spots") or {}).pop("%s %s" % (w[0], w[1]), None)
            for m in tune.MODES:
                try:
                    os.remove(os.path.join(SPOT_DIR, "%s_%d_%s_%s.jpg" % (cid, int(w[0]), w[1], m)))
                except (OSError, ValueError):
                    pass
        self.flash_keep()

    def flash_judge(self, c, me):
        """what was right and what was wrong with the last try; again when the plate is read after the flash"""
        site, t = me.get("site"), (me.get("tries") or [None])[-1]
        v = site and next((x for x in self.cfg["vehicles"] if x["id"] == site["vehicle"]), None)
        if not t or not v or t.get("done"):
            return
        a, res, close = v["access"], self.proof_state(v), site["kind"] == "close"
        ok, plate, limit = [p["ok"] for p in res], me.get("plate"), flash_values(self.flash_data(c.id), t["light"])
        cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), {})
        near = bool(plate) and self.at_vehicle(c, v["id"], t)
        t["bright"], t["short"] = t["rise"] >= limit["need"], t["dark"] * 100 <= limit["gap"]
        t["place"] = (near or t["car"] and not t["road"]) and (close or not t["road"]) and not (close and in_garage(cam, t["pos"]))
        t["garage"] = close and in_garage(cam, t["pos"])
        t["plate"] = near
        t["proofs"] = [{"name": p["name"], "ok": p["ok"], "why": p["why"]} for p in res]
        if near:
            t["allowed"] = {"all": bool(ok) and all(ok), "any": any(ok), "one": any(ok), "plate": True}[a["mode"]]
        else:
            t["allowed"] = not close and a["mode"] in ("one", "plate") and t["car"] and any(self.proofs.fresh(p) for p in a["proofs"])
        t["limit"], t["ok"] = limit, bool(t["bright"] and t["short"] and t["place"] and t["allowed"])
        if t["place"] and not t.get("noted"):
            t["noted"] = True
            d = self.flash_data(c.id)
            d["tries"] = (d.get("tries") or [])[-29:] + [{k: t[k] for k in ("ts", "light", "rise", "dark", "pos", "n", "place")}]
            self.flash_keep()
        if t["ok"]:
            t["done"] = True
            d = self.flash_data(c.id)
            old = d.setdefault("spots", {}).setdefault("%d %s" % (v["id"], site["kind"]), {})
            old[t["light"]] = {"ts": int(t["ts"]), "pos": t["pos"], "plate": [round(x, 4) for x in plate["at"]] if plate and plate.get("at") else None, "rise": t["rise"], "dark": t["dark"], "pic": 0}
            self.flash_keep()
            if self.cfg["pictures"]["days"]:                   # 0 = the user wants no pictures on the disk
                threading.Thread(target=self.flash_photo, args=(c, old[t["light"]], "%s_%d_%s_%s.jpg" % (c.id, v["id"], site["kind"], t["light"])), daemon=True).start()
            log("INFO", "%s: Lichthupen-Test bestanden: %s, %s, %s (Stelle %s, %d heller, dazwischen %d %%). Der Platz ist gemerkt" % (c.id, v["name"], "Wegfahren" if close else "Ankommen", tune.MODES[t["light"]], t["pos"], t["rise"], round(100 * t["dark"])))

    def flash_photo(self, c, spot, name):
        """how the car stands: the live picture right after the flash, the headlights do not dazzle any more. Foreign plates become unreadable"""
        tmp = os.path.join(RAMDIR, "spot_%s.jpg" % c.id)
        try:
            shutil.copyfile(os.path.join(RAMDIR, "live_%s.jpg" % c.id), tmp)      # at once: the next one is written within a second
            os.makedirs(SPOT_DIR, mode=0o700, exist_ok=True)
            if self.worker.call({"cmd": "shot", "file": tmp, "out": os.path.join(SPOT_DIR, name), "vehicles": self.cfg["vehicles"], "tolerant": self.cfg["recognition"]["tolerant"],
                                 "threads": self.cfg["recognition"]["threads"]}, 60).get("ok"):
                spot["pic"] = int(time.time())
                self.flash_keep()
        except (WorkerError, OSError) as e:                    # the test itself has passed
            log("WARNING", "%s: Kein Foto vom gemerkten Platz: %s" % (c.id, e))
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def flash_state(self, cid):
        """for the page: values, advice and remembered places by kind of light"""
        d = self.flash_data(cid)
        tries = d.get("tries") or []
        return {"lights": {m: {"now": flash_values(d, m), "own": m in (d.get("own") or {}), "best": flash_advice(tries, m), "ts": max([int(t["ts"]) for t in tries if t["light"] == m] or [0])} for m in tune.MODES},
                "spots": {k: s for k, s in (d.get("spots") or {}).items() if any(k.split(" ")[0] == str(v["id"]) for v in self.cfg["vehicles"])}, "sky": tune.colour(time.time()),
                "seen": (d.get("seen") or [])[:30], "locked": int(self.cams[cid].locked) if cid in self.cams and self.cams[cid].locked > time.time() else 0}

    def flash_event(self, c, me, m):
        if m["type"] == "film":
            self.film_ready(c)
            return
        if me is not c.flash:
            return
        if m["type"] == "ready":
            me["ready"] = True
            if me.get("site"):
                self.trigger(c.id, "Lichthupen-Test")           # reads the plate of the car that stands there
        elif m["type"] == "end":
            me.update(running=False, fps=m.get("fps") or 0, error=m.get("error") or "")
            if me["error"]:
                log("WARNING", "%s: Lichthupe und Bilder der Fahrt: %s" % (c.id, me["error"]))
            elif not me["hits"] and me.get("lights", True):
                log("INFO", "%s: keine Lichthupe gesehen (%s Bilder/s)" % (c.id, me["fps"]))
            self.start_mail(c, me)
        elif m["type"] == "flash" and me.get("site"):
            me["tries"] = me["tries"][-9:] + [{"ts": m["ts"], "n": m["n"], "light": self.flash_light(m), "rise": m["rise"], "dark": m.get("dark", 0), "pos": m["pos"], "car": bool(m.get("car")), "road": bool(m.get("road"))}]
            t = me["tries"][-1]
            self.flash_judge(c, me)
            log("INFO", "%s: Lichthupen-Test: %s, Stelle %s, %d heller, dazwischen %d %%, am Fahrzeug %s, Kennzeichen %s, Freigabe %s" % (
                c.id, tune.MODES[t["light"]], t["pos"], t["rise"], round(100 * t["dark"]), *["ja" if t.get(k) else "nein" for k in ("place", "plate", "allowed")]))
        elif m["type"] == "flash" and not m.get("weak") and not self.flash_counts(c, m):
            log("INFO", "%s: Licht zählt bei %s nicht als Lichthupe (Stelle %s, %d heller, dazwischen %d %%)" % (c.id, tune.MODES[self.flash_light(m)], m["pos"], m["rise"], round(100 * m.get("dark", 0))))
            if me.get("test"):
                me["weak"] = (me.get("weak") or [])[-9:] + [{"ts": int(m["ts"]), "rise": m["rise"], "need": flash_values(self.flash_data(c.id), self.flash_light(m))["need"]}]
            else:
                self.no_flash(c, m)
                self.reject(c, dict(m, file=self.hit_file(c)), "Werte für dieses Licht nicht erreicht")
        elif m["type"] == "flash" and m.get("weak"):
            me["weak"] = (me.get("weak") or [])[-9:] + [{"ts": int(m["ts"]), "rise": m["rise"], "need": m.get("need", 0)}]
            if me.get("test"):
                log("INFO", "%s: Licht zu schwach für eine Lichthupe (Stelle %s, %d heller)" % (c.id, m["pos"], m["rise"]))
            else:
                self.no_flash(c, m)
        elif m["type"] == "flash":
            me["hits"] = me["hits"][-9:] + [{"ts": int(m["ts"]), "n": m["n"], "grey": m["grey"], "road": bool(m.get("road"))}]
            log("INFO", "%s: Lichthupe: %d-mal aufgeblendet (Stelle %s, %d heller, dazwischen %d %%%s%s%s)" % (c.id, m["n"], m["pos"], m["rise"], round(100 * m.get("dark", 0)), ", Graubild" if m["grey"] else "", ", auf der Straße" if m.get("road") else "", "" if m.get("car") else ", dort ist bisher kein Fahrzeug gefahren"))
            if not me.get("test"):
                self.flurry(c, m)
            with self.lock:
                c.lit = c.lit[-4:] + [dict(m, test=bool(me.get("test")), file="" if me.get("test") else self.hit_file(c))]
            self.match_flash(c)

    @staticmethod
    def flash_light(m):
        return "dark" if m["grey"] else tune.colour(m["ts"])

    def flash_counts(self, c, m):
        x = flash_values(self.flash_data(c.id), self.flash_light(m))
        return m["rise"] >= x["need"] and m.get("dark", 0) * 100 <= x["gap"]

    def no_flash(self, c, m):
        """too weak, or no car there: when it goes on like that, it is a lamp"""
        if learn_lamp(c.id, m["pos"], m["ts"]):
            log("INFO", "%s: Licht flackert immer wieder an derselben Stelle (%s): Dort zählt keine Lichthupe mehr" % (c.id, m["pos"]))
            if c.watcher and c.watcher.alive():
                c.watcher.tell(lamps=lamps(c.id))

    @staticmethod
    def at_vehicle(c, vid, m):
        """the light has to be where a car has just driven or where the plate of this car was read"""
        p = c.at.get(vid)
        return bool(m.get("car")) or bool(p) and ((p[0] - m["pos"][0]) ** 2 + ((p[1] - m["pos"][1]) * 0.5625) ** 2) ** 0.5 <= max(0.1, 4 * p[2])

    def leaving(self, c, v, ts):
        """is this car on its way out of the garage? Known from where it was before and from the door"""
        p = c.presence.get(v["id"]) or {}
        if any(x.get("kind") != "event" and self.proofs.fresh(x) for x in v["access"]["proofs"]):
            return False                                       # its fob has just come: it arrives
        away = ts - p.get("since", 0)
        if not (p.get("present") == 1 and away > CLOSE_HOME_S or p.get("present") == 0 and away <= CLOSE_LEFT_S):
            return False
        cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), {})
        return not has_contact(cam) or any(0 <= ts - g <= CLOSE_DOOR_S for g in c.gates)

    def in_doorway(self, c, m):
        """the door must not close on the car: its lights are still at the garage, or the door has only just moved"""
        cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), {})
        return in_garage(cam, m["pos"]) or any(-FLASH_S <= m["ts"] - g < CLOSE_WAIT_S for g in c.gates)

    # ---- result of the test by e-mail, only if the user has ticked it for this test
    def start_mail(self, c, me):
        if me.get("mail") == "wait":
            threading.Thread(target=self.send_mail, args=(c, me), daemon=True).start()

    def send_mail(self, c, me):
        try:
            picture, source, out = None, os.path.join(RAMDIR, "flash_%s.jpg" % c.id), os.path.join(RAMDIR, "mail_%s.jpg" % c.id)
            if os.path.exists(source):
                try:                                           # foreign plates become unreadable before it leaves the house
                    if self.worker.call({"cmd": "shot", "file": source, "out": out, "vehicles": self.cfg["vehicles"], "tolerant": self.cfg["recognition"]["tolerant"],
                                         "threads": self.cfg["recognition"]["threads"]}, 60).get("ok"):
                        with open(out, "rb") as f:
                            picture = f.read()
                        os.remove(out)
                except (WorkerError, OSError) as e:
                    log("WARNING", "%s: E-Mail ohne Bild: %s" % (c.id, e))
            error = mailer.send(LBHOME, *self.mail_text(c, me), picture=picture)
        except Exception as e:  # noqa: BLE001 - the page waits for an answer
            error = "E-Mail nicht möglich (%s)" % type(e).__name__
        me["mail"], me["mail_error"] = "error" if error else "sent", error
        log("WARNING" if error else "INFO", "%s: %s" % (c.id, error or "Ergebnis des Lichthupen-Tests per E-Mail gesendet"))

    def mail_text(self, c, me):
        cam = next((x.get("name") or x["id"] for x in self.cfg["cameras"] if x["id"] == c.id), c.id)
        clock = lambda ts: time.strftime("%H:%M:%S", time.localtime(ts))  # noqa: E731
        hits, slow = me["hits"], not me["error"] and me["fps"] < 8
        subject = "Lichthupen-Test: %s" % ("nicht möglich" if me["error"] else "erkannt" if hits else "nicht erkannt")
        lines = ["Lichthupen-Test vom %s, Kamera %s" % (time.strftime("%d.%m.%Y %H:%M", time.localtime(me["ts"])), cam), ""]
        if me["error"]:
            lines.append("Der Test war nicht möglich: %s" % me["error"])
        else:
            lines += ["%s  %d-mal aufgeblendet%s" % (clock(h["ts"]), h["n"], (" (graues Nachtbild)" if h["grey"] else "") + (" (auf der Straße, zählt nur zum Schließen)" if h.get("road") else "")) for h in hits] or ["Es wurde keine Lichthupe erkannt."]
            if not hits and me.get("weak"):
                w = max(me["weak"], key=lambda x: x["rise"])
                lines.append("Ein Licht war zu schwach: %d Stufen heller, nötig sind %d." % (w["rise"], w["need"]))
            lines += ["", "Videostrom: %s Bilder je Sekunde%s" % (str(me["fps"]).replace(".", ","), " – zu wenige, bitte in der Kamera mindestens 10 einstellen" if slow else "")]
        if c.turned:
            lines += ["", "Ohne Bild, weil die öffentliche Grenze noch fehlt." if c.turned["why"] == "ask" else "Ohne Bild, weil die Kamera anders steht als beim Festlegen der öffentlichen Grenze."]
        cars = [v for v in self.cfg["vehicles"] if v.get("enabled", True) and v["access"]["flash"]]
        if cars:
            lines += ["", "Nachweise am Ende des Tests:"]
            lines += ["  %s: %s" % (v["name"], ", ".join("%s %s" % (p["name"], "ja" if p["ok"] else "nein (%s)" % p["why"]) for p in self.proof_state(v)) or "keiner gewählt") for v in cars]
        return subject, "\n".join(lines + ["", "Das war nur ein Test, das Tor wurde nicht angesteuert.", "Gesendet vom LoxBerry-Plugin Kennzeichenerkennung.", ""])

    def plate_seen(self, c, vid, track=None):
        v = next((x for x in self.cfg["vehicles"] if x["id"] == vid), None)
        if v and v["access"]["flash"]:
            with self.lock:
                c.near[vid] = time.time()
                c.at[vid] = (track.last[0], track.last[1], track.width) if track else None
                site = c.flash.get("site") or {}
                if site.get("vehicle") == vid and c.flash.get("running"):
                    c.flash["plate"] = {"ts": int(time.time()), "at": list(c.at[vid]) if track else None}
                    self.flash_judge(c, c.flash)
            self.match_flash(c)
            cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), None)
            if cam:
                self.watch_flash(c, cam, FLASH_S, auto=True)

    def match_flash(self, c):
        """Who flashed? First a vehicle whose plate was just read, then one that needs no plate and has just come. One entry, and the trigger if allowed"""
        with self.lock:
            for m in [m for m in c.lit if time.time() - m["ts"] > FLASH_S]:
                c.lit.remove(m)
                if not m.get("car") and not m.get("test") and not m.get("road"):
                    self.no_flash(c, m)
                if not m.get("test"):
                    self.unmatched(c, m)
            for m in list(c.lit):
                cars = [v for v in self.cfg["vehicles"] if v.get("enabled", True) and v["access"]["flash"]]
                near = [v for v in cars if v["id"] in c.near and -FLASH_BEFORE_S <= m["ts"] - c.near[v["id"]] <= FLASH_S and self.at_vehicle(c, v["id"], m)]
                out = {v["id"] for v in near if v["access"]["close"] and self.leaving(c, v, m["ts"])}
                if m.get("road"):                              # out there it can only close, and only behind the car that has just left
                    near = [v for v in near if v["id"] in out]
                # the door has moved since the fob came: the car is already through, blinking lights when it is locked must not open again
                come = [v for v in cars if v["access"]["mode"] in ("one", "plate") and m.get("car") and not m.get("road")
                        and any(self.proofs.fresh(p) and not any(g > self.proofs.since(p) + 1 for g in c.gates if g < m["ts"]) for p in v["access"]["proofs"])]
                v = max(near, key=lambda x: c.near[x["id"]]) if near else come[0] if come else None
                if not v or time.time() - m["ts"] > FLASH_S:
                    continue
                c.lit.remove(m)
                shut = v["id"] in out and bool(near)
                if shut and self.in_doorway(c, m):
                    log("INFO", "%s: %s: Lichthupe zum Schließen zählt noch nicht, das Auto ist noch am Tor oder das Tor bewegt sich gerade" % (c.id, v["name"]))
                    if not m.get("test"):
                        self.tell_why(c, v, "doorway")
                    continue
                plate = c.near.pop(v["id"], None) is not None and bool(near)
                res, a = self.proof_state(v), v["access"]
                ok = [p["ok"] for p in res]
                allowed = {"all": plate and bool(ok) and all(ok), "any": plate and any(ok), "one": any(ok) if plate else True, "plate": True}[a["mode"]]
                name, times = ("close", c.closed) if shut else ("open", c.opened)
                test = bool(c.flash.get("test"))
                why = self.why_not(c, v, m, name, allowed, plate, ok, time.time() - times.get(v["id"], 0) <= OPEN_PAUSE_S)
                sent = not why and not test
                if sent:                                       # before everything else: somebody is waiting at the gate
                    times[v["id"]] = time.time()
                    for k in [k for k in c.vals if re.match(r"(open|close)(_\d+)?$", k) and not k.startswith(name)]:
                        c.vals[k] = 0                          # never both at once
                    c.vals["%s_%d" % (name, v["id"])] = c.vals[name] = 1
                if not test:
                    self.tell_why(c, v, why or name, not shut)
                if sent:
                    self.publish(c)
                self.entry(c, {"id": v["id"], "vehicle": v["name"], "event": "flash", **({"why": WHY[why][1]} if why else {}), "n": m["n"], "grey": m["grey"], "plate": plate, "proofs": [{"name": p["name"], "ok": p["ok"]} for p in res],
                               "allowed": bool(allowed), "sent": bool(sent), **({"close": True} if shut else {})}, None, {"file": m.get("file") or os.path.join(RAMDIR, "flash_%s.jpg" % c.id)})

    def why_not(self, c, v, m, name, allowed, plate, ok, pause):
        """"" = the signal may be sent, else a key of WHY"""
        a = v["access"]
        if time.time() < c.locked:
            return "flurry"
        if not allowed:
            return "proof" if plate or not any(ok) else "plate"
        if name == "open" and self.leaving(c, v, m["ts"]):
            return "leaving"
        if a["spot"]:
            at = self.at_spot(c, v, name, m)
            if not at:
                return "place" if at is False else "unknown_place"
        return "off" if not a["close" if name == "close" else "output"] else "pause" if pause else ""

    def at_spot(self, c, v, name, m):
        """None: no place is remembered for this car and this direction"""
        rows = list(((self.flash_data(c.id).get("spots") or {}).get("%d %s" % (v["id"], name)) or {}).values())
        return any(((s["pos"][0] - m["pos"][0]) ** 2 + ((s["pos"][1] - m["pos"][1]) * 0.5625) ** 2) ** 0.5 <= SPOT_NEAR for s in rows) if rows else None

    def flurry(self, c, m):
        """lights that flash here and there: insects or drops in front of the lens, not a car"""
        now = time.time()
        c.flurry = [x for x in c.flurry if now - x[0] < FLURRY_S][-30:] + [(now, m["pos"])]
        places = []
        for _ts, p in c.flurry:
            if all(((p[0] - q[0]) ** 2 + ((p[1] - q[1]) * 0.5625) ** 2) ** 0.5 > FLURRY_APART for q in places):
                places.append(p)
        if len(places) < FLURRY_N:
            return
        if now >= c.locked:
            log("WARNING", "%s: %d Lichthupen an %d verschiedenen Stellen in %d Minuten: %d Minuten lang kein Signal ans Tor" % (c.id, len(c.flurry), len(places), FLURRY_S // 60, FLURRY_LOCK_S // 60))
            if now - c.lock_told > FLURRY_TELL_S and any(v["access"]["flash"] and (v["access"]["output"] or v["access"]["close"]) for v in self.cfg["vehicles"]):
                c.lock_told = now
                notify("Kennzeichenerkennung: Zu viele Lichter vor der Kamera. Die Lichthupe ist gesperrt, bis %d Minuten Ruhe ist. Das Tor lässt sich weiter mit dem Taster öffnen." % (FLURRY_LOCK_S // 60))
        c.locked = now + FLURRY_LOCK_S

    def tell_why(self, c, v, key, speak=True):
        """for the Miniserver: what has become of the flash"""
        c.vals["flash_why"], c.texts["flash_text"] = WHY[key][0], "%s: %s" % (v["name"], WHY[key][1])
        c.why_until = time.time() + max(3, self.cfg["hold_seconds"])
        if key not in ("open", "close"):
            log("INFO", "%s: %s: Lichthupe ohne Signal: %s" % (c.id, v["name"], WHY[key][1]))
            if speak and key not in NOT_SPOKEN and v["access"]["output"]:
                self.speak("blocked", v["name"], WHY[key][1], v["id"], True)

    def unmatched(self, c, m):
        """a light that belongs to no car. Only if the fob of an own car has just come somebody may be waiting for the door"""
        v = next((v for v in self.cfg["vehicles"] if v.get("enabled", True) and v["access"]["flash"] and v["access"]["mode"] in ("all", "any") and m.get("car") and not m.get("road")
                  and time.time() >= c.locked and any(self.proofs.fresh(p) for p in v["access"]["proofs"])), None)
        if v:
            self.tell_why(c, v, "plate")
        self.reject(c, m, "%s: Kennzeichen fehlt" % v["name"] if v else "Auf der Straße" if m.get("road") else "Kein eigenes Auto" if m.get("car") else "Kein Auto an dieser Stelle")

    def hit_file(self, c):
        """keeps the picture of this flash: the next one overwrites it. Nothing if there is none, because the public area would be on it"""
        try:
            os.makedirs(HIT_DIR, mode=0o700, exist_ok=True)
            if not self.cfg["pictures"]["days"] or len(os.listdir(HIT_DIR)) >= HIT_MAX:
                return ""
            self.hit_no += 1
            name = os.path.join(HIT_DIR, "%s_%d_%d.jpg" % (c.id, int(time.time()), self.hit_no))
            shutil.copyfile(os.path.join(RAMDIR, "flash_%s.jpg" % c.id), name)
            return name
        except OSError:
            return ""

    def reject(self, c, m, why):
        d = self.flash_data(c.id)
        row = {"k": "%d_%s" % (int(m["ts"]), secrets.token_hex(4)), "ts": int(m["ts"]), "light": self.flash_light(m), "pos": m["pos"], "rise": m["rise"], "dark": m.get("dark", 0), "why": why, "pic": 0}
        with self.lock:
            d["seen"] = ([row] + (d.get("seen") or []))[:SEEN_MAX]
        self.flash_keep()
        if m.get("file"):
            try:
                self.photo_q.put_nowait((c.id, row, m["file"]))
            except queue.Full:
                pass                                           # tidied up later

    def photo_loop(self):
        while self.running:
            try:
                self.seen_photo(*self.photo_q.get(timeout=1))
            except queue.Empty:
                pass

    def seen_photo(self, cid, row, source):
        try:
            os.makedirs(SEEN_DIR, mode=0o700, exist_ok=True)
            out = os.path.join(SEEN_DIR, row["k"] + ".jpg")
            ok = self.worker.call({"cmd": "shot", "file": source, "out": out, "vehicles": self.cfg["vehicles"], "tolerant": self.cfg["recognition"]["tolerant"], "threads": self.cfg["recognition"]["threads"]}, 60).get("ok")
            if ok and not any(r is row for r in self.flash_data(cid).get("seen") or []):
                os.remove(out)                                 # deleted meanwhile
            elif ok:
                row["pic"] = 1
                self.flash_keep()
        except (WorkerError, OSError) as e:
            log("WARNING", "%s: Kein Bild zum verworfenen Licht: %s" % (cid, e))
        finally:
            if os.path.exists(source):
                os.remove(source)

    def seen_clear(self, cid):
        if cid in self.cams:
            self.flash_data(cid).pop("seen", None)
            self.flash_keep()
            self.seen_tidy()

    def seen_tidy(self):
        """three days, then rows and pictures go; also pictures without a row"""
        now, known = time.time(), set()
        for cid in list(self.cams):
            d = self.flash_data(cid)
            rows = [r for r in d.get("seen") or [] if now - r["ts"] < SEEN_S]
            if len(rows) != len(d.get("seen") or []):
                d["seen"] = rows
                self.flash_keep()
            known.update(r["k"] + ".jpg" for r in rows)
        for folder, old in ((SEEN_DIR, lambda n, p: n not in known or not self.cfg["pictures"]["days"]), (HIT_DIR, lambda n, p: now - os.path.getmtime(p) > HIT_S)):
            try:
                for n in os.listdir(folder):
                    p = os.path.join(folder, n)
                    if old(n, p):
                        os.remove(p)
            except OSError:
                pass

    def proof_state(self, v):
        out = []
        for p in v["access"]["proofs"]:
            ok, why = self.proofs.check(p)
            out.append({"name": p["name"], "ok": ok, "why": why})
        return out

    def service_of(self, texts):
        """the user's own entry with one of these plates, like the result of find_service"""
        own = [{"id": s[0], "name": s[1], "plate": s[5]} for s in self.services() if s[5]]
        for t in texts:
            v = plates.find_vehicle(t, own, self.cfg["recognition"]["tolerant"])
            if v:
                return v["id"], v["name"], 99
        return None

    def remember_unknown(self, c, seen, text):
        """for "Unbekannte Fahrzeuge": the plate only if the user switched that on; everything is deleted after seven days"""
        now, rows = int(time.time()), read_json(UNKNOWN_FILE, []) or []
        plate = max(seen, key=lambda t: seen[t]["hits"]) if seen and self.cfg["keep_unknown"] else ""
        if plate or text:
            old = next((r for r in rows if plate and r["plate"] == plate or text and r["text"] == text and not (plate and r["plate"])), None)
            row = dict(old or {"count": 0, "text": "", "plate": ""}, ts=now, camera=c.id)
            row.update(count=row["count"] + 1, plate=plate or row["plate"], text=text or row["text"])
            rows = [row] + [r for r in rows if r is not old]
        self.save_unknown([r for r in rows if now - r["ts"] < UNKNOWN_S][:UNKNOWN_MAX])

    def save_unknown(self, rows):
        if not self.cfg["keep_unknown"]:
            rows = [dict(r, plate="") for r in rows if r["text"]]
        if rows != (read_json(UNKNOWN_FILE, []) or []):
            try:
                write_json(UNKNOWN_FILE, rows, 0o600)
            except OSError as e:
                log("ERROR", "Liste der unbekannten Fahrzeuge nicht speicherbar: %s" % e)

    def tidy_unknown(self):
        if not self.cfg["keep_unknown"] and any(e.get("plate") for e in self.events):
            self.events = [{k: x for k, x in e.items() if k != "plate"} for e in self.events]
            try:
                write_json(EVENTS_FILE, self.events, 0o600)
            except OSError as e:
                log("ERROR", "Ereignisse nicht speicherbar: %s" % e)
        own = lambda e: bool(e.get("plate")) and plates.misread(e["plate"], self.cfg["vehicles"])  # noqa: E731
        self.save_unknown([r for r in read_json(UNKNOWN_FILE, []) or [] if time.time() - r["ts"] < UNKNOWN_S and not own(r)])
        good = [e for e in self.events if e.get("id") or not own(e)]      # own vehicles that were read wrongly are no foreign ones
        if len(good) != len(self.events):
            self.events = good
            try:
                write_json(EVENTS_FILE, self.events, 0o600)
            except OSError as e:
                log("ERROR", "Ereignisse nicht speicherbar: %s" % e)

    def tidy_lettering(self):
        """a lettering was adopted for an own vehicle: entries of the journal that show it belong to that vehicle, too"""
        cars = [v for v in self.cfg["vehicles"] if v["words"]]
        if not cars:
            return
        whose = lambda text: lettering.own_vehicle([{"text": t} for t in str(text or "").split(", ")], cars)  # noqa: E731
        try:
            with self.lock:
                rows, n = read_json(JOURNAL_FILE, []) or [], 0
                for e in rows:
                    v = whose(e.get("text")) if e.get("event") == "lettering" and not e.get("id") else None
                    if v:
                        e.update(id=v["id"], vehicle=v["name"])
                        n += 1
                if n:
                    write_json(JOURNAL_FILE, rows, 0o600)
                    log("INFO", "Protokoll: %d Aufschrift(en) einem eigenen Fahrzeug zugeordnet" % n)
        except OSError as e:
            log("ERROR", "Protokoll nicht speicherbar: %s" % e)
        self.save_unknown([r for r in read_json(UNKNOWN_FILE, []) or [] if r.get("plate") or not whose(r.get("text"))])

    def learn_lettering(self, c, vid=0):
        """an own car drove, its plate was certain and nobody else was there: what is written on it is suggested to the user, never used by itself.
        vid 0: only tidy up after a change of the settings"""
        cfg, now, texts = self.cfg["courier"], int(time.time()), []
        car = next((v for v in self.cfg["vehicles"] if v["id"] == vid), None)
        if car and cfg["enabled"] and cfg["lettering"] and len(car["words"]) < 10 and ocr_ready():
            try:
                r = self.worker.call({"cmd": "lettering", "own": True, "folder": OCR_DIR, "threads": self.cfg["recognition"]["threads"]}, 60)
                texts = lettering.presentable(r.get("texts") or [])
            except WorkerError as e:
                log("WARNING", "%s: Aufschrift nicht lesbar: %s" % (c.id, e))
        old, new = read_json(SUGGEST_FILE, {}) or {}, {}
        for v in self.cfg["vehicles"]:
            rows = lettering.suggest(old.get(str(v["id"])) or [], texts if v is car else [], v["words"] + v["skip"], now)
            if rows:
                new[str(v["id"])] = rows
        if new != old:
            try:
                write_json(SUGGEST_FILE, new, 0o600)
            except OSError as e:
                log("ERROR", "Vorschläge für Aufschriften nicht speicherbar: %s" % e)

    def look_for_courier(self, c, foreign, seen=None, final=(), source="", spots=None, hints=None, sure=()):
        """after the own vehicles, so that they never have to wait for it"""
        cfg = self.cfg["courier"]
        seen, read = seen or {}, bool(foreign or c.courier) and ocr_ready()
        if not cfg["enabled"] or not (read or seen or c.courier):
            return
        try:
            res = {"ok": True}
            if read:
                res = self.worker.call({"cmd": "lettering", "folder": OCR_DIR, "threads": self.cfg["recognition"]["threads"],
                                        "place": c.courier["place"] if c.courier else None}, 60)
        except WorkerError as e:
            log("WARNING", "%s: Aufschrift nicht lesbar: %s" % (c.id, e))
            return
        if not res.get("ok"):
            log("WARNING", "%s: Aufschrift nicht lesbar: %s" % (c.id, res.get("error")))
            return
        services = self.services()
        visits, category = {s[0] for s in services if s[3] == "visit"}, {s[0]: s[4] for s in services}
        find = lambda k: lettering.find_service(res[k]["texts"], services) if res.get(k) else None  # noqa: E731
        moving, still, now, old = find("moving"), find("still"), int(time.time()), c.courier
        there, plate = find("there"), self.service_of(final)
        moving, still, there = moving or self.service_of(seen), still or plate, there or plate
        if moving and not still and res.get("stands"):         # stopped, but the lettering is not legible from here
            still = moving
        said = lettering.presentable([t for k in ("moving", "still") if res.get(k) for t in res[k]["texts"]])
        cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), {})
        mine = lettering.own_vehicle([t for k in ("moving", "still") if res.get(k) for t in res[k]["texts"]], self.cfg["vehicles"])
        if mine:                                               # no service and no foreign vehicle
            moving = still = None
            res["place"] = None
            h = (hints or {}).get(mine["id"])
            if h:                                              # plate hardly legible, but the lettering fits as well: together that is enough
                log("INFO", "%s: %s an Kennzeichen (unsicher) und Aufschrift erkannt, zählt für Ankunft und Abfahrt" % (c.id, mine["name"]))
                c.how[mine["id"]] = ("soft", time.time())
                self.update_presence(c, cam, {mine["id"]: h["track"]}, h["view"], source, h["t0"], only=mine["id"])
        elif not moving and not still:                         # its lettering is not known yet, but its plate was read once while it drove
            mine = next((v for v in self.cfg["vehicles"] for h in [(hints or {}).get(v["id"])] if h and h["exact"] and h["track"].moved), None)
        event, c.courier = lettering.courier_step(old, moving, still, there, res.get("place"), now)
        if event == "passed" and now - max(c.said.get("%s %s" % (k, moving[0]), 0) for k in ("delivered", "passed", "gone", "by")) < 900:
            event = ""                                         # on the way back, or turned round
        box, at = res.get("place"), [p for t in seen for p in (spots or {}).get(t, [])[-1:]]
        if box:                                                # where its wheels are
            at.append((box[0] + box[2] / 2.0, min(0.99, box[1] + box[3])))
        where = ("street" if all(public(cam, p) for p in at) else "own") if has_border(cam) and at else ""
        if c.courier:
            c.courier.setdefault("where", where)
        text = ", ".join(said) if cfg["lettering"] else ""
        if text:
            c.texts["lettering"] = text
        hit = old or c.courier or (moving and {"id": moving[0], "name": moving[1], "sure": moving[2]}) or None
        visit = bool(hit) and hit["id"] in visits
        here = c.courier if c.courier and not visit else None      # these values are only for delivery services
        c.vals["courier"] = 1 if here else 0
        if here or not (c.vals["delivered"] or c.vals["passed"]):
            c.vals["courier_id"] = here["id"] if here else 0
        if hit and ("seen_%d" % hit["id"]) in c.vals and (event or c.courier):
            c.vals["seen_%d" % hit["id"]] = 1
            c.hold_until = max(c.hold_until, time.time() + self.cfg["hold_seconds"])
        if c.courier:
            stay = now - c.courier["since"]
            if here:
                c.texts["courier_name"] = c.courier["name"]
            if stay < (VISIT_MAX_S if visit else COURIER_MAX_S):
                c.recheck = sorted(c.recheck + [time.time() + (8 if c.courier["missing"] else COURIER_S if stay < 900 else 180)])
            else:
                c.courier, event, hit = None, "delivered", old or c.courier
                c.vals["courier"] = c.vals["courier_id"] = 0
        if visit:
            event = {"stopped": "here", "delivered": "gone", "passed": "by"}.get(event, event)
            if event:
                c.texts["last_visit"] = "%s: %s %s %s" % (category[hit["id"]], hit["name"], EVENT_TEXT[event], time.strftime("%d.%m. %H:%M"))
        if event == "delivered":
            c.vals["delivered"], c.vals["courier_id"] = 1, hit["id"]
            c.texts.update(courier_name=hit["name"], last_delivery="%s %s" % (hit["name"], time.strftime("%d.%m. %H:%M")))
            c.hold_until = time.time() + self.cfg["hold_seconds"]
        if event == "passed":
            c.vals["passed"], c.vals["courier_id"], c.texts["courier_name"] = 1, hit["id"], hit["name"]
            c.hold_until = time.time() + self.cfg["hold_seconds"]
        if event:
            self.entry(c, {"id": 0, "service": hit["id"], "category": category.get(hit["id"], ""), "vehicle": hit["name"], "event": event, "text": text or (old or {}).get("text", ""), "sure": hit.get("sure", 0), "where": hit.get("where", where)},
                       now - old["since"] if old and event in ("delivered", "gone") else None,
                       old if old and event in ("delivered", "gone") else "end" if event in ("stopped", "here") else "scene")
            c.said["%s %s" % (event, hit["id"])] = now
            self.courier_day(c)
        elif text and mine:
            if mine["id"] not in sure and now - c.said.get("own %d" % mine["id"], 0) > 900:      # otherwise its plate has told everything
                self.entry(c, {"id": mine["id"], "vehicle": mine["name"], "event": "lettering", "text": text, "where": where}, None, "" if where == "street" else "scene")
                c.said["own %d" % mine["id"]] = now
        elif text and not old and not moving and now - c.said.get(text, 0) > 900:
            self.entry(c, {"id": 0, "vehicle": "fremdes Fahrzeug", "event": "lettering", "text": text, "where": where}, None, "" if where == "street" else "scene")
            c.said[text] = now
        if c.courier and text:
            c.courier["text"] = text
        if not old and not moving and not mine and source != "Nachkontrolle":
            # on the public road only the lettering counts, never the plate
            self.remember_unknown(c, {} if where == "street" else seen, text)
        c.said = {k: t for k, t in c.said.items() if now - t < 3600}
        self.publish(c)

    def update_presence(self, c, cam, tracks, view, source, t0=0, looks=None, fixes=None, only=0):
        """decides for every own vehicle (or only one): arrived, left or no change"""
        changed, again = False, False
        for v in self.cfg["vehicles"]:
            if not v.get("enabled", True) or only and v["id"] != only:
                continue
            old, t = c.presence.get(v["id"]) or {"present": None}, tracks.get(v["id"])
            if presence.back(old, t):
                self.take_back(c, v, old)
                old = c.presence[v["id"]]
                changed = True
            cars = [p for p in v["access"]["proofs"] if p.get("car")]
            guest = bool(v.get("street")) and not old.get("garaged") and not cars      # a visitor on the road: the own garage does not matter for it
            # not to be seen, but its fob is here: it stands in the garage
            fob = not t and old.get("present") == 1 and any(self.proofs.near(p, time.time())[0] is True for p in cars)
            event, new = presence.decide(old, t, None if guest else presence.garage_for(garages(cam), t, old), presence.same_view(old.get("view"), view), None if guest else cam.get("ground"), fob or not guest and c.gate > (t0 or time.time()) - GATE_S, time.time(),
                                         has_contact(cam), [a for a in cam.get("areas") or [] if a["kind"] == "open"],
                                         c.stirs is None or v["id"] in c.stirs, bool(v.get("street")))
            if t and view:
                new["view"] = list(view)
            if (fixes or {}).get(v["id"]) and new.get("present"):   # only while the camera certainly looks the right way
                changed = changed or not old.get("fix")
                new["fix"] = fixes[v["id"]]
            look = (looks or {}).get(v["id"])
            if t and look and new.get("present"):
                changed = changed or not old.get("look")
                new["look"] = look
            if new.get("hidden") and not old.get("hidden"):
                changed = new["garaged"] = True
                log("INFO", "%s: %s ist in der Garage" % (c.id, v["name"]))
            if event or new.get("present") != old.get("present"):
                new["since"], changed = int(time.time()), True
            elif t and presence.moved(old.get("pos"), t.last, t.width):
                changed = True
            # it moved, or it vanished once: look again soon
            again = again or bool(event == "arrived" or t and t.moved and new.get("present") or new.get("missing", 0) > old.get("missing", 0))
            c.presence[v["id"]] = new
            c.vals["present_%d" % v["id"]] = 1 if new.get("present") else 0
            if event:
                self.journal(c, v, event, old)
                c.vals["%s_%d" % (event, v["id"])] = 1
                c.texts.update(last_event="%s %s" % (v["name"], "eingetroffen" if event == "arrived" else "weggefahren"),
                               event_ts=time.strftime("%Y-%m-%d %H:%M:%S"))
                c.hold_until = time.time() + self.cfg["hold_seconds"]
        if again and source != "Nachkontrolle":
            c.recheck = [time.time() + s for s in RECHECK_S]
        # nothing has moved at its place: look again when it may count as gone
        c.recheck = sorted(set(c.recheck) | {p["lost"] + presence.STILL_S + 5 for p in c.presence.values() if p.get("lost") and p["lost"] + presence.STILL_S > time.time()})
        if changed:                                       # the disk is written only when something happened
            self.save_presence()

    def take_back(self, c, v, old):
        """it had only not been readable: no arrival, and the departure is removed from the journal"""
        with self.lock:
            rows = read_json(JOURNAL_FILE, []) or []
            e = next((e for e in rows if e.get("id") == v["id"] and e.get("camera") == c.id and e.get("event") in ("arrived", "left")), None)
            wrong = bool(e and e["event"] == "left" and e.get("how") == "gone" and abs(e["ts"] - old.get("since", 0)) <= 5)
            if wrong:
                try:
                    write_json(JOURNAL_FILE, [x for x in rows if x is not e], 0o600)
                except OSError as x:
                    log("ERROR", "Protokoll nicht speicherbar: %s" % x)
        new = {k: x for k, x in old.items() if k not in ("unseen", "went")}
        new.update(present=1, missing=0, since=e["ts"] - e["seconds"] if wrong and e.get("seconds") else old.get("since", int(time.time())))
        c.presence[v["id"]] = new
        c.vals["present_%d" % v["id"]] = 1
        log("INFO", "%s: %s steht an derselben Stelle wie vorher und war nicht weg%s" % (c.id, v["name"], ", Abfahrt aus dem Verlauf entfernt" if wrong else ""))

    def tag_check(self):
        """A tag in the car (key fob) falls silent or comes back together with a movement of the garage door: the car has left or arrived, even if the
        camera could not read its plate. Only for the presence, never for opening a door"""
        now = time.time()
        for v in self.cfg["vehicles"]:
            for p in v["access"]["proofs"] if v.get("enabled", True) else []:
                if not p.get("car"):
                    continue
                k = (v["id"],) + self.proofs.key(p)
                here, at = self.proofs.near(p, now)
                t = self.tags.setdefault(k, {"here": here, "gone": 0, "wait": None}) if here is not None else None
                if t is None:
                    continue
                if here != t["here"]:
                    if here:
                        t["wait"] = ("arrived", now) if now - t["gone"] >= TAG_AWAY_S else None
                        if t.pop("left", None):                # it had been counted as departure
                            self.tag_back(v, p, now - t["gone"] < TAG_BACK_S, t["gone"], now)
                    else:
                        t["gone"], t["wait"] = at, ("left", at)
                    t["here"] = here
                if t["wait"]:
                    done = self.tag_event(v, p, *t["wait"])
                    if done == "left":
                        t["left"] = True
                    if done or now - t["wait"][1] > (TAG_BEFORE_S if here else 2 * TAG_BEFORE_S):
                        t["wait"] = None

    def tag_back(self, v, p, soon, gone, now):
        """near again after a departure: if it was short and the door has not moved, it was only a gap in the radio signal"""
        for c in self.cams.values():
            old = c.presence.get(v["id"]) or {}
            if old.get("present") != 0:
                continue
            if soon and not any(g > gone + TAG_AFTER_S for g in c.gates):
                c.presence[v["id"]] = dict(old, present=1, hidden=True, missing=0)
                c.vals["present_%d" % v["id"]] = 1
                log("INFO", "%s: %s: „%s“ ist gleich wieder da, ohne dass sich das Tor bewegt hat. Das Auto war nicht weg" % (c.id, v["name"], p["name"]))
                self.save_presence()
            else:
                self.tag_book(c, v, p, "arrived", now)

    def tag_event(self, v, p, event, at):
        """-> which event has been entered, True: nothing to do, False: the door has not moved (yet)"""
        for c in list(self.cams.values()):
            after = TAG_AFTER_S if event == "left" else TAG_BEFORE_S
            if not any(at - TAG_BEFORE_S <= g <= at + after for g in c.gates):
                continue
            cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), {})
            old = c.presence.get(v["id"]) or {"present": None}
            if event == "arrived" and old.get("present") == 1 or event == "left" and old.get("present") == 0:
                return True                                    # the camera has seen it
            if event == "left" and old.get("present") and old.get("pos") and not old.get("hidden") and not in_garage(cam, old["pos"]):
                return True                                    # stands in the picture, there the camera decides
            self.tag_book(c, v, p, event, at)
            return event
        return False

    def tag_book(self, c, v, p, event, at, how="tag"):
        old = c.presence.get(v["id"]) or {"present": None}
        new = {k: x for k, x in old.items() if k not in ("hidden", "out", "went", "gate")}
        new.update(present=1 if event == "arrived" else 0, missing=0, since=int(at))
        if old.get("hidden"):
            new["garaged"] = True                             # this car uses the garage
        if event == "arrived":
            new["hidden"] = new["garaged"] = True
        c.presence[v["id"]] = new
        c.vals["present_%d" % v["id"]] = new["present"]
        c.texts.update(last_event="%s %s" % (v["name"], EVENT_TEXT[event]), event_ts=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)))
        if how == "tag" or time.time() - at < LATE_S:           # an impulse that comes much too late would only confuse
            c.vals["%s_%d" % (event, v["id"])] = 1
            c.hold_until = time.time() + self.cfg["hold_seconds"]
        if how == "plate":
            log("INFO", "%s: %s: Fahrt um %s laut Kennzeichen in den Bildern der Fahrt und Garagentor" % (c.id, v["name"], time.strftime("%H:%M", time.localtime(at))))
        elif how == "tag":
            log("INFO", "%s: %s: Sender „%s“ im Auto %s" % (c.id, v["name"], p["name"], "wieder da" if event == "arrived" else "nicht mehr zu empfangen"))
        else:
            log("INFO", "%s: %s: Fahrt um %s nachgetragen, laut Wo ist? und Garagentor" % (c.id, v["name"], time.strftime("%H:%M", time.localtime(at))))
        known = old.get("since") and old.get("present") == (0 if event == "arrived" else 1)
        # the camera has not read the plate, but it may have seen the car; the fob is noticed later than the car leaves
        near = [at - 180, at + 90] if how in ("person", "plate") or event == "left" else [at - 120, time.time() + SHOT_S]
        self.entry(c, {"id": v["id"], "vehicle": v["name"], "event": event, "ts": int(at), "how": how, "light": c.light, **({"by": p["name"]} if p["name"] else {})}, max(0, int(at) - old["since"]) if known else None,
                   {"near": near, "camera": c.id, "until": time.time() + SHOT_S, "next": time.time() + 45})
        self.save_presence()
        self.publish(c)

    def save_presence(self):
        try:
            write_json(PRESENCE_FILE, {i: {str(k): p for k, p in x.presence.items()} for i, x in self.cams.items()}, 0o600)
        except OSError as e:
            log("ERROR", "Anwesenheit nicht speicherbar: %s" % e)

    def journal(self, c, v, event, old):
        """arrivals and departures of the own vehicles; no foreign plates in here"""
        known = old.get("since") and old.get("present") == (0 if event == "arrived" else 1)
        # away before the arrival / stay before the departure
        how, at = c.how.get(v["id"], ("", 0))
        how = how if time.time() - at < HOW_S else "plate" if event == "arrived" else "gone"
        conf, at = c.sure.get(v["id"], (0, 0))
        self.entry(c, {"id": v["id"], "vehicle": v["name"], "event": event, "how": how, "light": c.light, **({"conf": conf} if how == "plate" and time.time() - at < HOW_S else {})}, int(time.time()) - old["since"] if known else None, v["id"])

    def entry(self, c, ev, seconds, shot=""):
        """shot: which picture belongs to it; a dict = the stay that ends here, it has already got one"""
        ev = dict({"ts": int(time.time()), "camera": c.id, "k": secrets.token_hex(4)}, **ev)
        if isinstance(shot, dict) and "file" not in shot and "near" not in shot:
            if shot.get("pic"):
                ev["pic"] = shot["pic"]
        elif shot and self.cfg["pictures"]["days"]:
            self.shots.append((ev["k"], ev["ts"], shot))
        if seconds is not None:
            ev["seconds"] = seconds
        if ev["event"] in ("arrived", "left") and ev.get("id") and ev.get("how"):
            self.notes = self.notes[-19:] + [{"k": ev["k"], "id": ev["id"], "event": ev["event"], "ts": ev["ts"], "how": ev["how"], "camera": c.id, "until": time.time() + NOTE_S, "got": {}}]
        log("INFO", "%s: %s %s" % (c.id, ev["vehicle"], EVENT_TEXT[ev["event"]]))
        try:
            with self.lock:                                    # a flash and the recognition may write at the same time
                write_json(JOURNAL_FILE, ([ev] + (read_json(JOURNAL_FILE, []) or []))[:JOURNAL_MAX], 0o600)
        except OSError as e:
            log("ERROR", "Protokoll nicht speicherbar: %s" % e)
        if ev.get("how") != "person" or time.time() - ev["ts"] < LATE_S:
            self.speak(ev["event"], ev["vehicle"], ev.get("category", ""), ev["id"], not ev.get("service"))
        if waste.TRUCK.search(str(ev.get("category") or "")):
            self.waste_ts = 0                                  # the main loop does it at once

    # ---- pictures of the journal
    def take_shots(self, c):
        todo, self.shots, done = self.shots, [], {}
        for k, ts, what in todo:
            near = isinstance(what, dict) and what.get("near")
            if near and time.time() < what["next"]:
                self.shots.append((k, ts, what))
                continue
            if c.turned and not near:                          # the ones kept for later do not show the public area
                continue
            cam = next((x for x in self.cfg["cameras"] if near and x["id"] == what["camera"]), {})
            name = "%d_%s.jpg" % (ts, k)
            try:
                os.makedirs(PICTURE_DIR, mode=0o700, exist_ok=True)
                res = self.worker.call({"cmd": "shot", "near": near or None, "camera": with_views(cam) if cam else {}, "what": what if not isinstance(what, dict) else None, "file": what.get("file", "") if isinstance(what, dict) else "", "out": os.path.join(PICTURE_DIR, name), "vehicles": self.cfg["vehicles"],
                                        "tolerant": self.cfg["recognition"]["tolerant"], "threads": self.cfg["recognition"]["threads"]}, 60)
                if res.get("ok"):
                    done[k] = name
                elif near and time.time() < what["until"]:     # the recognition that shows the car may still be running
                    self.shots.append((k, ts, dict(what, next=time.time() + 20)))
                else:
                    log("WARNING", "%s: kein Bild zum Ereignis: %s" % (c.id, res.get("error")))
            except (WorkerError, OSError) as e:
                log("WARNING", "%s: kein Bild zum Ereignis: %s" % (c.id, e))
        if not done:
            return
        with self.lock:
            rows = read_json(JOURNAL_FILE, []) or []
            for e in rows[:200]:
                if e.get("k") in done:
                    e["pic"] = done[e["k"]]
                    if c.courier and e["event"] in ("stopped", "here"):
                        c.courier["pic"] = e["pic"]            # also for the entry when it leaves
            try:
                write_json(JOURNAL_FILE, rows, 0o600)
            except OSError as e:
                log("ERROR", "Protokoll nicht speicherbar: %s" % e)
        self.tidy_pictures()

    def tidy_journal(self):
        """entries older than the user wants to keep"""
        days = self.cfg["journal"]["days"]
        if not days:
            return
        with self.lock:
            rows = read_json(JOURNAL_FILE, []) or []
            keep = [e for e in rows if time.time() - e["ts"] <= days * 86400]
            if len(keep) == len(rows):
                return
            try:
                write_json(JOURNAL_FILE, keep, 0o600)
            except OSError as e:
                log("ERROR", "Protokoll nicht speicherbar: %s" % e)

    def tidy_pictures(self):
        """old ones go; those marked as wrong stay longer, they show what has to become better"""
        days, now = self.cfg["pictures"]["days"], time.time()
        try:
            names = sorted((n for n in os.listdir(PICTURE_DIR) if re.match(r"^\d+_[0-9a-f]{8}\.jpg(\.tmp)?$", n)), reverse=True)
        except OSError:
            return
        for i, n in enumerate(names):
            keep = 0 if not days else max(days, WRONG_DAYS) if n.split("_")[1][:8] in self.wrong else days
            if i >= PICTURES_MAX or now - int(n.split("_")[0]) > keep * 86400 or n.endswith(".tmp"):
                try:
                    os.remove(os.path.join(PICTURE_DIR, n))
                except OSError as e:
                    log("WARNING", "Bild nicht löschbar: %s" % e)

    def read_wrong(self):
        """the user marked an entry as wrong or took that back: correct the state of the day and who is there"""
        m = self._mtime(WRONG_FILE)
        if m == self.wrong_mtime:
            return
        self.wrong_mtime, old = m, self.wrong
        self.wrong = read_json(WRONG_FILE, {}) or {}
        changed, newest = set(old) ^ set(self.wrong), set()
        for e in read_json(JOURNAL_FILE, []) or []:
            who = (e.get("camera"), e.get("id"))
            if not e.get("id") or who in newest or e["event"] not in ("arrived", "left"):
                continue
            newest.add(who)                                    # only the last entry of a vehicle says where it is now
            c = self.cams.get(who[0])
            if e.get("k") in changed and c and e["id"] in c.presence:
                here = int((e["event"] == "arrived") != (e["k"] in self.wrong))
                p = {k: x for k, x in c.presence[e["id"]].items() if k not in ("unseen", "lost", "went")}
                # it was only not readable and still stands there: look for it at its place. Otherwise without a place: only a new sighting can say that it left
                stays = here and e["event"] == "left" and e.get("how") == "gone"
                c.presence[e["id"]] = dict(p, present=here, pos=p.get("pos") if stays else None, missing=0, hidden=False, since=e["ts"])
                c.vals["present_%d" % e["id"]] = here
                self.save_presence()
        for c in list(self.cams.values()):
            self.courier_day(c)
        self.waste_update()

    # ---- garbage truck
    def waste_update(self):
        """pickup dates of the plugin Abfallkalender together with the garbage truck that was seen"""
        w, self.waste_ts = self.cfg["waste"], time.time()
        found = waste.places(LBHOME) if w["enabled"] else []
        self.waste = {"places": found}
        if not found:
            for c in list(self.cams.values()):
                c.texts["waste_text"] = "-"
                for k in ("waste_today", "waste_tomorrow", "waste_done"):
                    c.vals.pop(k, None)
            return
        now = datetime.datetime.now()
        o = waste.outlook(waste.dates(LBHOME, w["place"]), now.date())
        done = 0
        for e in read_json(JOURNAL_FILE, []) or []:
            if datetime.date.fromtimestamp(e["ts"]) != now.date():
                break
            if e["event"] == "gone" and e.get("k") not in self.wrong and waste.TRUCK.search(str(e.get("category") or "")):
                done = e["ts"]
                break
        done = done if o["today"] else 0
        self.waste.update(o, done=done)
        parts = []
        if o["today"]:
            parts.append("Heute: %s%s" % (", ".join(o["today"]), " (war da %s)" % time.strftime("%H:%M", time.localtime(done)) if done else ""))
        if o["tomorrow"]:
            parts.append("Morgen: " + ", ".join(o["tomorrow"]))
        for c in list(self.cams.values()):
            c.vals.update(waste_today=int(bool(o["today"])), waste_tomorrow=int(bool(o["tomorrow"])), waste_done=int(bool(done)))
            c.texts["waste_text"] = "; ".join(parts) or "-"
        sent = read_json(WASTE_FILE, {}) or {}
        day, tell, say = now.date().isoformat(), [], []
        if o["tomorrow"] and now.hour >= w["hour"] and sent.get("reminded") != day:
            sent["reminded"] = day
            tell.append("Morgen wird abgeholt: %s. Bitte hinausstellen." % ", ".join(o["tomorrow"]))
            say.append(("waste", ", ".join(o["tomorrow"])))
        if done and sent.get("done") != day:
            sent["done"] = day
            tell.append("Müllabfuhr war um %s da (%s). Die Tonne kann herein." % (time.strftime("%H:%M", time.localtime(done)), ", ".join(o["today"])))
            say.append(("waste_done", ""))
        if tell:
            try:
                write_json(WASTE_FILE, sent)                   # first, otherwise a full disk would send it every minute
            except OSError as e:
                log("ERROR", "Müllabfuhr: Zustand nicht speicherbar: %s" % e)
                return
            for t in tell:
                log("INFO", t)
                self.warn("waste", t)
            for event, name in say:
                self.speak(event, name)

    def standing(self, c, ps, source):
        """a foreign car that only stands there is no new entry. Only places are remembered, in the memory, no plates"""
        now = time.time()
        c.stand = [s for s in c.stand if now - s[2] < 86400][-20:]
        if not ps:
            return False
        near = [s for s in c.stand if not presence.moved(s, ps[-1], 0.03)]
        c.stand = [s for s in c.stand if s not in near] + [(ps[-1][0], ps[-1][1], now)]
        return not any(presence.moved(ps[0], p, 0.03) for p in ps) and bool(near or source == "Start")

    def drove(self, c, vid, conf, at=None):
        """an own car has moved. Arrivals and departures are in the journal, the page shows them from there and leaves this one out"""
        v, at = next((x for x in self.cfg["vehicles"] if x["id"] == vid), None), at or time.time()
        if v and not any(e.get("id") == vid and e.get("event") == "moved" and abs(e["ts"] - at) < DRIVE_S for e in self.events):
            self.history({"ts": int(at), "camera": c.id, "vehicle": v["name"], "id": vid, "event": "moved", "conf": int(round(100 * conf))})

    def history(self, ev):
        self.events = sorted([ev] + self.events, key=lambda e: -e["ts"])[:100]
        try:
            write_json(EVENTS_FILE, self.events, 0o600)
        except OSError as e:
            log("ERROR", "Ereignisse nicht speicherbar: %s" % e)

    def report(self, c, vid, hit, text="", new=True):
        """tells the Miniserver. The history gets only foreign cars from here, and only new ones; see drove() for the own ones"""
        v = next((x for x in self.cfg["vehicles"] if x["id"] == vid), None)
        name = v["name"] if v else "unbekannt"
        for k in c.vals:
            if k.startswith("vehicle_"):
                c.vals[k] = 0
        c.vals.update(known=1 if v else 0, unknown=0 if v else 1, vehicle_id=vid if v else -1,
                      confidence=int(round(hit["conf"] * 100)), counter=(c.vals["counter"] + 1) % 1000)
        if v:
            c.vals["vehicle_%d" % vid] = 1
        c.texts.update(vehicle=name, event_ts=time.strftime("%Y-%m-%d %H:%M:%S"))
        c.hold_until = time.time() + self.cfg["hold_seconds"]
        ev = {"ts": int(time.time()), "camera": c.id, "vehicle": name, "id": vid, "conf": c.vals["confidence"], "hits": hit["hits"]}
        if not v and text and self.cfg["keep_unknown"]:
            ev["plate"] = text                            # foreign plates are personal data: only on request
        if not v and new:
            self.history(ev)
        log("INFO", "%s: %s (%d %%)" % (c.id, name if v else "unbekanntes Fahrzeug", c.vals["confidence"]))
        self.publish(c)

    def camera_failed(self, c, error):
        c.fails += 1
        c.error, c.vals["camera_ok"] = error, 0
        log("WARNING", "%s: %s" % (c.id, error))
        if c.fails == 3:
            self.warn("camera", "Kamera %s: %s" % (c.id, error), error=True)

    def worker_failed(self, error):
        new = error != self.worker_error
        self.worker_error = error
        if new:
            log("ERROR", error)
            if time.time() - self.warned.get("worker", 0) > 6 * 3600:
                self.warned["worker"] = time.time()
                self.warn("worker", error, error=True)

    def warn(self, kind, text, error=False, clear=None):
        if self.cfg["notify"]["enabled"] and self.cfg["notify"][kind]:
            notify(text, error)

    # ---- output
    def places(self, c):
        cam = next((x for x in self.cfg["cameras"] if x["id"] == c.id), {})
        return {"place_%d" % i: place(cam, p) for i, p in c.presence.items()}

    def publish(self, c):
        with self.lock:
            now = time.time()
            c.texts.update(self.places(c))
            full = now - c.full > FULL_S
            vals = {k: v for k, v in c.vals.items() if full or c.sent.get(k) != v}
            texts = {k: v for k, v in c.texts.items() if full or c.sent.get(k) != v}
            if not vals and not texts:
                return
            if self.mqtt and self.mqtt.connected:
                for k, v in list(texts.items()) + list(vals.items()):
                    # a retained "known" would open or switch something again after a restart of the gateway
                    self.mqtt.publish("%s/%s/%s" % (self.mqtt.prefix, c.id, k), v, retain=k in ("camera_ok", "event_ts", "courier", "last_delivery", "courier_today", "last_visit") or k.startswith(("present_", "place_", "courier_day_", "waste_")))
            u = self.cfg["udp"]
            if u["enabled"] and vals:
                _ok, err = udp.send(udp.target_host(LBHOME, u["ms"]), u["port"], [p for _k, p in udp.datagrams(vals, c.id)])
                if err and err != self.udp_error:
                    log("WARNING", err)
                self.udp_error = err
            c.sent.update(vals)
            c.sent.update(texts)
            if full:
                c.full = now

    def release(self, c):
        for name, times in (("open", c.opened), ("close", c.closed)):
            for i, ts in list(times.items()):
                if c.vals.get("%s_%d" % (name, i)) and time.time() - ts >= OPEN_S:
                    c.vals["%s_%d" % (name, i)] = 0
                    if not any(v for k, v in c.vals.items() if k.startswith(name + "_")):
                        c.vals[name] = 0
        if c.why_until and time.time() >= c.why_until:
            c.why_until, c.vals["flash_why"] = 0, 0
        if c.hold_until and time.time() >= c.hold_until:
            c.hold_until = 0
            for k in c.vals:
                if c.courier and k in ("courier_id", "seen_%d" % c.courier["id"]) and (k != "courier_id" or c.vals["courier"]):
                    continue
                if k in ("known", "unknown", "vehicle_id", "delivered", "passed", "courier_id") or k.startswith(("vehicle_", "arrived_", "left_", "seen_")):
                    c.vals[k] = 0

    def adapter_state(self):
        """for the page; persons only in the memory, nothing of it is stored"""
        now, w, out = time.time(), self.cfg["woist"], {}
        if w["enabled"]:
            keys = sorted({k for who in adapters.drivers(w).values() for k in who})
            out["woist"] = {"online": self.persons.online, "persons": [{"key": k, "home": (self.persons.who.get(k) or {}).get("home"), "minutes": self.persons.minutes(k, now)} for k in keys]}
        if self.cfg["shelly"]["enabled"]:
            out["shelly"] = [{"name": adapters.nice(d, self.shelly_names[1]), "door": door, "battery": self.shelly.battery.get(d), "heard": int(self.shelly.heard.get(d, 0)),
                              "trouble": self.shelly.trouble(d, now, door)[1]} for d, door in sorted(self.shelly_devices().items())]
        return out

    def write_state(self):
        st = {"ts": int(time.time()), "version": VERSION, "pid": os.getpid(), "started": int(self.started),
              "installed": self.worker.installed(), "lettering": ocr_ready(), "worker_running": self.worker.alive(), "worker_error": self.worker_error,
              "mqtt": {"connected": bool(self.mqtt and self.mqtt.connected), "error": self.mqtt.error if self.mqtt else ""},
              "udp": {"error": self.udp_error}, "speech": dict(self.speech, quiet=speech.is_quiet(self.cfg["tts"]["quiet"])), "waste": self.waste, "cameras": {},
              "adapters": self.adapter_state(),
              "proofs": {str(v["id"]): self.proof_state(v) for v in self.cfg["vehicles"] if v["access"]["proofs"]}}
        for c in list(self.cams.values()):
            st["cameras"][c.id] = {"values": dict(c.vals), "texts": dict(c.texts), "error": c.error, "last_scan": c.last_scan, "flash": c.flash, "flash_site": self.flash_state(c.id),
                                   "onvif": dict(self.onvif[c.id].state) if c.id in self.onvif else None, "look": c.look, "focus": c.focus, "tune": c.tune, "weather": c.weather, "picture_ts": picture_time(c.id), "turned": c.turned,
                                   "presence": {str(i): {"present": p.get("present"), "since": p.get("since", 0), "hidden": bool(p.get("hidden")), "place": c.texts.get("place_%d" % i, "")} for i, p in c.presence.items()}}
        write_json(STATE_FILE, st)

    def run(self):
        os.makedirs(RAMDIR, mode=0o700, exist_ok=True)
        os.makedirs(QUEUE_DIR, exist_ok=True)
        log("INFO", "Dienst gestartet (Version %s, %d Kamera(s), %d Fahrzeug(e))" % (VERSION, len(self.cfg["cameras"]), len(self.cfg["vehicles"])))
        shutil.rmtree(os.path.join(MODEL_HOME, ".cache", "Microsoft"), ignore_errors=True)      # device id and event store of the ONNX telemetry of older versions
        signal.signal(signal.SIGTERM, lambda *a: setattr(self, "running", False))
        signal.signal(signal.SIGINT, lambda *a: setattr(self, "running", False))
        self.ask_consent()
        self.first_look(self.apply_config())
        threading.Thread(target=self.scan_loop, daemon=True).start()
        threading.Thread(target=self.speak_loop, daemon=True).start()
        threading.Thread(target=self.photo_loop, daemon=True).start()
        last = 0
        while self.running:
            m = self._mtime()
            if m != self.mtime:
                self.mtime, self.cfg = m, load_config()
                log("INFO", "Einstellungen neu geladen")
                self.first_look(self.apply_config())
            self.read_queue()
            self.read_wrong()
            if time.time() - self.waste_ts >= 60:
                self.waste_update()
            if time.time() - self.tidy_ts >= 3600:
                self.tidy_ts = time.time()
                self.tidy_pictures()
                self.seen_tidy()
                self.tidy_journal()
                for c in self.cams.values():
                    if c.saved:
                        log("INFO", "%s: %d Alarme der Kamera ohne Bewegung im Bild, dafür keine Erkennung" % (c.id, c.saved))
                        c.saved = 0
            for c in list(self.cams.values()):
                self.release(c)
                if c.day != time.strftime("%Y-%m-%d"):
                    self.courier_day(c)
                    self.tidy_unknown()
                    self.tidy_lettering()
                self.publish(c)
                if c.late and time.time() >= c.late:
                    self.late_alarm(c)
                if c.recheck and time.time() >= c.recheck[0]:
                    c.recheck.pop(0)
                    self.trigger(c.id, "Nachkontrolle")
            if time.time() - last >= 2:
                last = time.time()
                self.look_check()
                self.tune_check()
                self.tag_check()
                self.flash_check()
                self.film_check()
                if FILM_DIR and last - self.film_ts >= 60:
                    self.film_ts = last
                    film.tidy(FILM_DIR, last - film.KEEP_S)
                self.person_check()
                if self.cfg["shelly"]["enabled"] and last - self.shelly_ts >= 600:
                    self.shelly_check()
                self.counter = (self.counter + 1) % 1000
                if self.mqtt and self.mqtt.connected:
                    self.mqtt.publish(self.mqtt.prefix + "/status/zaehler", self.counter, retain=False)
                try:
                    self.write_state()
                    with open(HEARTBEAT, "w") as f:
                        f.write(str(int(last)))
                except OSError as e:
                    log("ERROR", "Zustand nicht schreibbar: %s" % e)
            time.sleep(0.2)
        self.worker.stop()
        if self.looker:
            self.looker.stop()
        for x in self.onvif.values():
            x.stop()
        for c in self.cams.values():
            if c.watcher:
                c.watcher.stop()
        if self.mqtt:
            self.mqtt.stop()
        log("INFO", "Dienst beendet")


# ------------------------------------------------------------------ setup of the recognition

def setup_lettering(low, env):
    """two models (31 MB) out of the pinned package rapidocr; nothing else of it is used"""
    import hashlib
    import tempfile
    import zipfile

    def good(path, want):
        try:
            with open(path, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest() == want
        except OSError:
            return False
    if all(good(os.path.join(OCR_DIR, n), h) for n, h in lettering.MODELS):
        return True
    print("<INFO> Modelle fuer Aufschriften laden …", flush=True)
    os.makedirs(OCR_DIR, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="lettering", dir=DATADIR)
    try:
        if subprocess.run(low + [VENV_PY, "-m", "pip", "download", "-q", "--no-cache-dir", "--no-deps", "--only-binary=:all:", "-d", tmp, lettering.PACKAGE], env=env).returncode:
            return False
        with zipfile.ZipFile(os.path.join(tmp, os.listdir(tmp)[0])) as z:
            for name, want in lettering.MODELS:
                part = os.path.join(OCR_DIR, name + ".part")
                with z.open("rapidocr/models/" + name) as src, open(part, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                if not good(part, want):
                    os.remove(part)
                    print("<WARNING> Pruefsumme von %s stimmt nicht" % name)
                    return False
                os.replace(part, os.path.join(OCR_DIR, name))
        return True
    except (OSError, KeyError, IndexError, zipfile.BadZipFile) as e:
        print("<WARNING> %s" % e)
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def setup():
    """creates the virtual environment and loads libraries and models (about 350 MB); needs the internet"""
    if sys.version_info < (3, 11):
        print("<FAIL> Die Erkennung braucht Python 3.11 oder neuer (LoxBerry mit Debian 12/13), vorhanden ist %s" % sys.version.split()[0])
        return 2
    if sys.maxsize < 2 ** 32:
        print("<FAIL> Die Erkennung braucht ein 64-Bit-System")
        return 2
    os.makedirs(DATADIR, exist_ok=True)
    os.makedirs(MODEL_HOME, exist_ok=True)
    env = dict(os.environ, HOME=MODEL_HOME, ORT_DISABLE_TELEMETRY="1", PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONUTF8="1")
    low = ["nice", "-n", "15"]
    steps = [] if os.path.exists(VENV_PY) else [("Umgebung anlegen", [sys.executable, "-m", "venv", VENV])]
    steps.append(("Bibliotheken laden", low + [VENV_PY, "-m", "pip", "install", "-q", "--no-cache-dir", "-r", os.path.join(BINDIR, "requirements.txt")]))
    for name, cmd in steps:
        print("<INFO> %s …" % name, flush=True)
        if subprocess.run(cmd, env=env).returncode:
            print("<FAIL> %s fehlgeschlagen" % name)
            return 1
    print("<INFO> Modelle laden und Probelauf …", flush=True)
    w = Worker()
    try:
        r = w.call({"cmd": "ping"}, 180)
    except WorkerError as e:
        r = {"ok": False, "error": str(e)}
    finally:
        w.stop()
    if not r["ok"]:
        print("<FAIL> Probelauf fehlgeschlagen: %s" % r["error"])
        return 1
    if not setup_lettering(low, env):
        print("<WARNING> Zusteller und Aufschriften sind noch nicht verfuegbar, Kennzeichen schon")
    print("<OK> Erkennung ist einsatzbereit (%d MB Arbeitsspeicher)" % r.get("rss", 0))
    return 0


# ------------------------------------------------------------------ Loxone templates

def output_list(cfg):
    out = [("known", "bekanntes Fahrzeug"), ("unknown", "unbekanntes Fahrzeug"), ("vehicle_id", "Fahrzeug-Nr. (-1 = unbekannt)"),
           ("busy", "Erkennung läuft"), ("confidence", "Sicherheit in %"), ("counter", "Zähler"), ("camera_ok", "Kamera in Ordnung"),
           ("courier", "Zusteller da"), ("courier_id", "Zusteller-Nr."), ("delivered", "Zustellung erfolgt"), ("passed", "Zusteller vorbeigefahren")]
    if cfg["courier"]["enabled"]:
        out += [("courier_day_%d" % s[0], ("%s heute (1 = vorbeigefahren, 2 = war da)" if s[3] == "visit" else "%s heute (1 = nichts dabei, 2 = zugestellt)") % s[1]) for s in lettering.service_list(cfg["courier"])]
        out += [("seen_%d" % s[0], "%s erkannt" % s[1]) for s in lettering.service_list(cfg["courier"])]
    if cfg["waste"]["enabled"] and waste.places(LBHOME):
        out += [("waste_tomorrow", "Müllabfuhr morgen"), ("waste_today", "Müllabfuhr heute"), ("waste_done", "Müllabfuhr war da")]
    if any(v["access"]["flash"] and v["access"]["output"] for v in cfg["vehicles"]):
        out.append(("open", "Lichthupe mit Freigabe, alle Fahrzeuge (Tor auf)"))
    out += [("open_%d" % v["id"], "%s Lichthupe mit Freigabe (Tor auf)" % v["name"]) for v in cfg["vehicles"] if v["access"]["flash"] and v["access"]["output"]]
    if any(v["access"]["flash"] and v["access"]["close"] for v in cfg["vehicles"]):
        out.append(("close", "Lichthupe beim Wegfahren, alle Fahrzeuge (Tor zu)"))
    out += [("close_%d" % v["id"], "%s Lichthupe beim Wegfahren (Tor zu)" % v["name"]) for v in cfg["vehicles"] if v["access"]["flash"] and v["access"]["close"]]
    if any(v["access"]["flash"] for v in cfg["vehicles"]):
        out.append(("flash_why", "Lichthupe Ergebnis (1 auf, 2 zu, ab 10 kein Signal)"))
    return out + [("%s_%d" % (k, v["id"]), "%s %s" % (v["name"], t)) for v in cfg["vehicles"]
                  for k, t in (("vehicle", "erkannt"), ("arrived", "eingetroffen"), ("left", "weggefahren"), ("present", "anwesend"))]


def template(cfg, kind, base=""):
    q = lambda s: quoteattr(str(s), {'"': "&quot;"})  # noqa: E731
    x = ['<?xml version="1.0" encoding="utf-8"?>']
    note = "LoxBerry Plugin Kennzeichenerkennung"
    if kind == "out":
        x.append('<VirtualOut Title="Kennzeichenerkennung" Comment=%s Address=%s CmdInit="" CloseAfterSend="true" CmdSep="">' % (q(note), q(base)))
        for c in cfg["cameras"]:
            x.append('\t<VirtualOutCmd Title=%s Comment="Impuls startet die Erkennung" CmdOnMethod="GET" CmdOn=%s CmdOnHTTP="" CmdOnPost="" '
                     'CmdOffMethod="GET" CmdOff="" CmdOffHTTP="" CmdOffPost="" Analog="false" Repeat="0" RepeatRate="0"/>' % (
                         q("Erkennung %s" % (c.get("name") or c["id"])), q("/plugins/%s/trigger.php?key=%s&camera=%s" % (FOLDER, cfg["trigger_key"], c["id"]))))
        return "\r\n".join(x + ["</VirtualOut>", ""])
    port = cfg["udp"]["port"]
    if kind == "mqtt":
        gw = (read_json(os.path.join(LBHOME, "config", "system", "mqttgateway.json"), {}) or {}).get("Main") or {}
        port = gw.get("udpport") or 11883
    x.append('<VirtualInUdp Title=%s Comment=%s Address="" Port=%s>' % (q("Kennzeichenerkennung" + (" MQTT" if kind == "mqtt" else "")), q(note), q(port)))
    for c in cfg["cameras"]:
        for key, label in output_list(cfg):
            check = "MQTT:\\i%s/%s/%s=\\i\\v" % (cfg["mqtt"]["prefix"], c["id"], key) if kind == "mqtt" else "%s %s=\\v" % (c["id"], key)
            title = label if len(cfg["cameras"]) == 1 else "%s %s" % (c.get("name") or c["id"], label)
            x.append('\t<VirtualInUdpCmd Title=%s Comment="" Address="" Check=%s Signed="true" Analog="true" SourceValLow="0" DestValLow="0" '
                     'SourceValHigh="100" DestValHigh="100" DefVal="0" MinVal="-2147483648" MaxVal="2147483647"/>' % (q(title), q(check)))
    return "\r\n".join(x + ["</VirtualInUdp>", ""])


# ------------------------------------------------------------------ CLI

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action")
    ap.add_argument("--camera", default="")
    ap.add_argument("--recognize", default="0")
    ap.add_argument("--raw", default="0")
    ap.add_argument("--kind", default="udp")
    ap.add_argument("--base", default="")
    ap.add_argument("--file", default="")
    ap.add_argument("--values", default="")
    a = ap.parse_args()
    if a.action == "daemon":
        os.makedirs(DATADIR, exist_ok=True)
        Daemon().run()
        return 0
    if a.action == "setup":
        return setup()
    cfg = load_config()
    if a.action == "template":
        sys.stdout.write(template(cfg, a.kind, a.base))
        return 0
    try:
        if a.action == "picture":
            cam = next((c for c in cfg["cameras"] if c["id"] == a.camera), None)
            if not cam:
                raise ValueError("Kamera nicht gefunden")
            raw = a.raw == "1"                                 # uncovered, only to draw the border; the page deletes it at once
            if raw:
                cam = dict(cam, hide=None)
            cam = with_views(cam)
            w = Worker()
            os.makedirs(RAMDIR, mode=0o700, exist_ok=True)
            try:
                out = w.call({"cmd": "picture", "camera": cam, "recognize": a.recognize == "1",
                              "vehicles": cfg["vehicles"], "tolerant": cfg["recognition"]["tolerant"], "whole": cfg["recognition"]["whole"], "threads": cfg["recognition"]["threads"],
                              "out": os.path.join(RAMDIR, ("raw_%s.jpg" if raw else "preview_%s.jpg") % cam["id"])}, 60)
            finally:
                w.stop()
            for p in out.get("plates", []):
                v = plates.find_vehicle(p["text"], cfg["vehicles"], cfg["recognition"]["tolerant"])
                p["vehicle"] = v["name"] if v else ""
                p["enough"] = p["conf"] >= cfg["recognition"]["min_conf"] and p["weakest"] >= 0.5
                p["width"] = p["box"][2] - p["box"][0]
        elif a.action == "try":                            # test picture of a camera that is not entered yet; the login comes in a file, not as argument
            if not re.match(r"^try_[a-f0-9]{16}$", a.camera):
                raise ValueError("Angaben fehlen")
            path = os.path.join(RAMDIR, a.camera)
            cam = read_json(path, None)
            try:
                os.remove(path)
            except OSError:
                pass
            if not cam:
                raise ValueError("Angaben fehlen")
            w = Worker()
            try:
                out = w.call({"cmd": "picture", "camera": cam, "out": os.path.join(RAMDIR, "preview__test.jpg")}, 40)
            finally:
                w.stop()
        elif a.action == "discover":
            out = discover.discover()
            own = {urlsplit(c["url"]).hostname: c["id"] for c in cfg["cameras"]}
            for c in out.get("cameras", []):
                c["known"] = own.get(c["ip"], "")
        elif a.action == "onvif-test":
            cam = next((c for c in cfg["cameras"] if c["id"] == a.camera), None)
            if not cam:
                raise ValueError("Kamera nicht gefunden")
            try:
                out = onvif.test(focus.with_account(cam))
            except onvif.OnvifError as e:
                out = {"ok": False, "error": str(e)}
        elif a.action == "focus-test":
            cam = next((c for c in cfg["cameras"] if c["id"] == a.camera), None)
            if not cam:
                raise ValueError("Kamera nicht gefunden")
            try:
                out = {"ok": True, "message": focus.control(cam).test()}
            except focus.FocusError as e:
                out = {"ok": False, "error": str(e)}
        elif a.action == "adapters":
            m, (prefix, names) = proofs.known()[0], adapters.shelly_names(LBHOME)
            who = adapters.persons_of(m)
            out = {"ok": True, "installed": adapters.installed(LBHOME), "prefix": who[0], "persons": who[1], "start": adapters.starters(m, prefix, names), "waste": waste.places(LBHOME)}
        elif a.action == "triggers":
            out = {"ok": True, "list": proofs.trigger_list(*proofs.known())}
        elif a.action == "speech-test":
            t = cfg["tts"]
            z = next((z for z in speech.clean(t)[0] if str(z["id"]) == a.camera), None)
            if not z:
                raise ValueError("Audiozone nicht gefunden, zuerst speichern")
            speech.send(speech.miniserver(read_json(GENERAL_JSON, {}), t["ms"]), z["input"], "Testmeldung der Kennzeichenerkennung um %s." % time.strftime("%H Uhr %M und %S Sekunden"))
            out = {"ok": True, "message": "An %s gesendet" % z["name"]}
        elif a.action == "proofs":
            out = {"ok": True, "list": proofs.suggest(*proofs.known())}
        elif a.action in ("trigger", "flash-test", "flash-mail", "flash-site", "flash-stop", "flash-own", "flash-forget", "flash-clear", "focus", "focus-ok", "tune", "tune-dark", "tune-light", "tune-day", "tune-set", "tune-undo", "tune-day-set", "tune-day-undo", "tune-read", "tune-own"):
            if not re.match(r"^[a-z0-9_]{1,20}$", a.camera):
                raise ValueError("Kamera fehlt")
            os.makedirs(QUEUE_DIR, exist_ok=True)
            if a.action == "tune-own" and not re.match(OWN_RE, a.values):
                raise ValueError("Werte ungültig")
            if a.action in FLASH_WORDS and not re.match(FLASH_WORDS[a.action], a.values):
                raise ValueError("Werte ungültig")
            path = os.path.join(QUEUE_DIR, {"flash-site": "flashsite.", "flash-stop": "flashstop.", "flash-own": "flashown.", "flash-forget": "flashforget.", "flash-clear": "flashclear.", "trigger": "scan.", "flash-test": "flash.", "flash-mail": "flashmail.", "focus": "focus.", "focus-ok": "focusok.", "tune": "tune.", "tune-dark": "tunedark.", "tune-light": "tunelight.", "tune-day": "tuneday.", "tune-set": "tuneset.", "tune-undo": "tuneundo.", "tune-day-set": "tunedayset.", "tune-day-undo": "tunedayundo.", "tune-read": "tuneread.", "tune-own": "tuneown."}[a.action] + a.camera)
            tmp = "%s.%d.tmp" % (QUEUE_DIR, os.getpid())        # complete at once: the service empties the directory at any time
            with open(tmp, "w") as f:
                f.write(a.values)
            os.replace(tmp, path)
            out = {"ok": True}
        elif a.action == "info-mail":
            with open(a.file, encoding="utf-8") as f:
                text = mailer.plain(f.read())
            error = mailer.send(LBHOME, "Kennzeichenerkennung: Datenschutzerklärung", "Datenschutzerklärung zum LoxBerry-Plugin Kennzeichenerkennung\n\n" + text)
            log("WARNING" if error else "INFO", "Datenschutzerklärung: %s" % (error or "bestätigt und per E-Mail gesendet"))
            out = {"ok": not error, "error": error}
        elif a.action == "notify-test":
            notify("Testmeldung der Kennzeichenerkennung")
            time.sleep(3)
            out = {"ok": True, "message": "Benachrichtigung gesendet"}
        elif a.action == "udp-ports":
            known = udp.known_ports(LBHOME, FOLDER)
            ms_ip = udp.resolve(udp.target_host(LBHOME, cfg["udp"]["ms"]))
            out = {"ok": True, "known": known, "suggest": udp.suggest(known), "conflicts": udp.conflicts(known, cfg["udp"]["port"], ms_ip)}
        else:
            out = {"ok": False, "error": "Unbekannte Aktion"}
    except (WorkerError, speech.SpeechError, ValueError, OSError, KeyError) as e:
        out = {"ok": False, "error": str(e)}
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
