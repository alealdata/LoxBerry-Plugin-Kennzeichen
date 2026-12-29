#!/bin/bash
# Runs after an upgrade (after postinstall): restore the configuration
PFOLDER=$3
LBHOME=${5:-$LBHOMEDIR}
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
if [ -f "$KEEP/kennzeichen.json" ]; then
    if cp -p "$KEEP/kennzeichen.json" "$CFG" && cmp -s "$KEEP/kennzeichen.json" "$CFG"; then
        rm -f "$KEEP/kennzeichen.json"
        rmdir "$KEEP" 2>/dev/null
        echo "<OK> Einstellungen zurueckgespielt"
    else
        echo "<WARNING> Einstellungen konnten nicht zurueckgespielt werden - Sicherung liegt in $KEEP"
    fi
fi
# is everything back? Otherwise from the backup that was made a few minutes ago
LAST=$(find "$BACK" -maxdepth 1 -name 'kennzeichen-*.json' -mmin -120 2>/dev/null | sort | tail -1)
if [ -n "$LAST" ] && [ "$(count "$CFG")" -lt "$(count "$LAST")" ]; then
    if cp "$LAST" "$CFG" && chmod 600 "$CFG" && cmp -s "$LAST" "$CFG"; then
        rm -f "$KEEP/kennzeichen.json"
        rmdir "$KEEP" 2>/dev/null
        echo "<OK> Einstellungen aus dem Backup zurueckgeholt"
    else
        echo "<WARNING> Einstellungen fehlen. Das Backup liegt in $LAST"
    fi
elif [ -n "$LAST" ]; then
    echo "<OK> Kameras und Fahrzeuge geprueft, alles da"
fi
exit 0
