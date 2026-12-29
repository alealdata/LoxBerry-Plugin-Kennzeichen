#!/bin/bash
# Runs before an upgrade: stop the daemon, keep configuration, recognition and events
PFOLDER=$3
LBHOME=${5:-$LBHOMEDIR}
DATA="$LBHOME/data/plugins/$PFOLDER"
KEEP="$LBHOME/data/plugins/$PFOLDER.upgrade"
LBHOMEDIR="$LBHOME" bash "$LBHOME/bin/plugins/$PFOLDER/kennzeichen.sh" stop >/dev/null 2>&1
mkdir -p "$KEEP"
if [ -f "$LBHOME/config/plugins/$PFOLDER/kennzeichen.json" ]; then
    cp -p "$LBHOME/config/plugins/$PFOLDER/kennzeichen.json" "$KEEP/kennzeichen.json" && echo "<OK> Einstellungen gesichert"
fi
for x in venv models events.json journal.json presence.json tune.json focus.json views.json clear.json before_restore.json unknown.json suggest.json wrong.json waste.json pictures; do
    [ -e "$DATA/$x" ] && { rm -rf "${KEEP:?}/$x"; mv "$DATA/$x" "$KEEP/$x"; }
done
exit 0
