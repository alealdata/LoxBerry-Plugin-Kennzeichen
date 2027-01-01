#!/bin/bash
# Runs as user loxberry after the files have been copied
PNAME=$2
PFOLDER=$3
PVERSION=$4
LBHOME=${5:-$LBHOMEDIR}
BIN="$LBHOME/bin/plugins/$PFOLDER"
DATA="$LBHOME/data/plugins/$PFOLDER"
KEEP="$LBHOME/data/plugins/$PFOLDER.upgrade"

echo "<INFO> Installiere $PNAME $PVERSION"
chmod +x "$BIN/kennzeichen.py" "$BIN/worker.py" "$BIN/kennzeichen.sh"
mkdir -p "$DATA" "$LBHOME/log/plugins/$PFOLDER"
chmod 600 "$LBHOME/config/plugins/$PFOLDER/kennzeichen.json" 2>/dev/null

# upgrade: take over the recognition (about 350 MB) and the events instead of loading everything again
for x in venv models events.json journal.json presence.json tune.json focus.json views.json lamps.json flash.json clear.json before_restore.json unknown.json suggest.json wrong.json waste.json pictures spots seen phones; do
    [ -e "$KEEP/$x" ] && [ ! -e "$DATA/$x" ] && mv "$KEEP/$x" "$DATA/$x"
done

if python3 -c "import paho.mqtt.client" 2>/dev/null; then
    echo "<OK> Python-Modul paho-mqtt vorhanden"
else
    echo "<WARNING> Python-Modul paho-mqtt fehlt (python3-paho-mqtt) - MQTT nicht verfuegbar"
fi

echo "<INFO> Erkennung einrichten (laedt beim ersten Mal rund 350 MB, dauert einige Minuten)"
if ! LBHOMEDIR="$LBHOME" PYTHONUTF8=1 python3 "$BIN/kennzeichen.py" setup; then
    echo "<WARNING> Erkennung ist noch nicht einsatzbereit - im Plugin unter 'Einstellungen' erneut versuchen"
fi

# privacy information; it cannot be confirmed here (the installation takes no input), the plugin asks when it is opened
if ! grep -q '"info_text"' "$KEEP/kennzeichen.json" 2>/dev/null; then
    echo "<INFO> ---------------- Datenschutzerklaerung ----------------"
    echo "<INFO> Das Plugin wertet Kamerabilder aus und erkennt Kennzeichen. Das sind personenbezogene Daten (DSGVO)."
    echo "<INFO> Verantwortlich ist, wer das Plugin betreibt:"
    echo "<INFO>  - Strasse, Gehsteig und Nachbargrund nicht erfassen (Werkzeug: Oeffentliche Grenze festlegen)"
    echo "<INFO>  - Hinweisschild vor dem ueberwachten Bereich anbringen, Haushalt und Besuch informieren"
    echo "<INFO>  - Bilder und Protokoll nur so lange wie noetig aufheben (Richtwert fuer Aufnahmen: 72 Stunden)"
    echo "<INFO> Die Auswertung laeuft auf dem LoxBerry. Bilder verlassen ihn nur, wenn eine E-Mail mit Bild gewaehlt wird."
    echo "<WARNING> Bitte jetzt das Plugin oeffnen und die Datenschutzerklaerung bestaetigen. Sie geht dabei per E-Mail an die im LoxBerry eingetragene Adresse (Mailserver muss eingerichtet sein). Bei einer neuen Installation holt es vorher keine Kamerabilder."
fi
exit 0
