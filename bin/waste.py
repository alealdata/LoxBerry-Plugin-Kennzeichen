# -*- coding: utf-8 -*-
"""Pickup dates of the plugin "Abfallkalender" on the same LoxBerry; its files are only read."""
import datetime
import json
import os
import re

FOLDER = "abfallkalender"
# how the user may have named the category of the garbage truck
TRUCK = re.compile(r"m(ü|ue)ll|abfall|entsorg|altpapier|gelber sack|biotonne", re.I)


def _json(*path):
    try:
        with open(os.path.join(*path), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def places(lbhome):
    """[{"id", "name"}] with dates; empty if the plugin is missing. The id "" is the home municipality"""
    cfg = _json(lbhome, "config", "plugins", FOLDER, "abfall.json")
    rows = [("", cfg.get("home_name") or cfg.get("gemeinde") or "Zuhause")]
    for x in cfg.get("locations") or []:
        if isinstance(x, dict) and re.match(r"^[a-z0-9_]{1,40}$", str(x.get("id") or "")):
            rows.append((x["id"], x.get("name") or x["id"]))
    return [{"id": i, "name": str(n)} for i, n in rows if dates(lbhome, i)]


def dates(lbhome, place=""):
    """{"2026-12-28": ["Altpapier"]}"""
    if place and not re.match(r"^[a-z0-9_]{1,40}$", place):
        return {}
    out = {}
    for e in _json(lbhome, "data", "plugins", FOLDER, "events_%s.json" % place if place else "events.json").get("events") or []:
        if isinstance(e, dict) and re.match(r"^\d{4}-\d\d-\d\d$", str(e.get("date"))) and e.get("name"):
            names = out.setdefault(e["date"], [])
            if str(e["name"]) not in names:
                names.append(str(e["name"]))
    return out


def outlook(days, today):
    """what is picked up today, tomorrow and next (days: result of dates, today: date)"""
    one = datetime.timedelta(days=1)
    coming = min((d for d in days if d > today.isoformat()), default="")
    return {"today": days.get(today.isoformat(), []), "tomorrow": days.get((today + one).isoformat(), []), "next": coming, "next_names": days.get(coming, [])}
