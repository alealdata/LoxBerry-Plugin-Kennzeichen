#!/bin/bash
# Runs before an upgrade: stop the daemon, keep configuration, recognition and events
PFOLDER=$3
LBHOME=${5:-$LBHOMEDIR}
DATA="$LBHOME/data/plugins/$PFOLDER"
KEEP="$LBHOME/data/plugins/$PFOLDER.upgrade"
CFG="$LBHOME/config/plugins/$PFOLDER/kennzeichen.json"
BACK="$LBHOME/data/plugins/$PFOLDER.backup"

# cameras and vehicles in a settings file; -1: missing or broken
count() {
    python3 - "$1" 2>/dev/null <<'PY' || echo -1
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    c = json.load(f)
print(len(c.get("cameras") or []) + len(c.get("vehicles") or []))
PY
}

# an earlier update was cut off: the settings still lie there, and the empty ones of now must not replace them
if [ "$(count "$KEEP/kennzeichen.json")" -gt 0 ] && [ "$(count "$CFG")" -le 0 ]; then
    cp -p "$KEEP/kennzeichen.json" "$CFG" && echo "<OK> Einstellungen aus einem abgebrochenen Update uebernommen"
fi

# a backup of its own that stays: the last five. Without it the update does not start
if [ "$(count "$CFG")" -gt 0 ]; then
    OLD=$(sed -n 's/^VERSION = "\([0-9.]*\)".*/\1/p' "$LBHOME/bin/plugins/$PFOLDER/kennzeichen.py" 2>/dev/null | head -1)
    NEW="$BACK/kennzeichen-$(date +%Y%m%d-%H%M%S)${OLD:+-$OLD}.json"
    if (umask 077; mkdir -p "$BACK" && cp "$CFG" "$NEW") && cmp -s "$CFG" "$NEW"; then
        chmod 700 "$BACK"; chmod 600 "$NEW"
        ls -1 "$BACK"/kennzeichen-*.json | sort -r | tail -n +6 | while read -r f; do rm -f "$f"; done
        echo "<OK> Backup der Einstellungen angelegt: $NEW"
    else
        rm -f "$NEW"
        echo "<FAIL> Backup der Einstellungen nicht moeglich (Speicher voll?). Das Update wird nicht ausgefuehrt, es bleibt alles, wie es ist"
        exit 2
    fi
fi
LBHOMEDIR="$LBHOME" bash "$LBHOME/bin/plugins/$PFOLDER/kennzeichen.sh" stop >/dev/null 2>&1
mkdir -p "$KEEP"
if [ -f "$CFG" ]; then
    cp -p "$CFG" "$KEEP/kennzeichen.json" && echo "<OK> Einstellungen gesichert"
fi
for x in venv models events.json journal.json presence.json tune.json focus.json views.json lamps.json flash.json clear.json before_restore.json unknown.json suggest.json wrong.json waste.json pictures spots seen phones; do
    [ -e "$DATA/$x" ] && { rm -rf "${KEEP:?}/$x"; mv "$DATA/$x" "$KEEP/$x"; }
done
exit 0
