#!/bin/bash
# Runs after an upgrade (after postinstall): restore the configuration
PFOLDER=$3
LBHOME=${5:-$LBHOMEDIR}
KEEP="$LBHOME/data/plugins/$PFOLDER.upgrade"
if [ -f "$KEEP/kennzeichen.json" ]; then
    if cp -p "$KEEP/kennzeichen.json" "$LBHOME/config/plugins/$PFOLDER/kennzeichen.json"; then
        rm -f "$KEEP/kennzeichen.json"
        rmdir "$KEEP" 2>/dev/null
        echo "<OK> Einstellungen zurueckgespielt"
    else
        echo "<WARNING> Einstellungen konnten nicht zurueckgespielt werden - Sicherung liegt in $KEEP"
    fi
fi
exit 0
