#!/bin/bash
# Runs as root at the very end (after postupgrade): start the service
PFOLDER=$3
LBHOME=${5:-$LBHOMEDIR}
su loxberry -s /bin/bash -c "LBHOMEDIR='$LBHOME' bash '$LBHOME/bin/plugins/$PFOLDER/kennzeichen.sh' check" >/dev/null 2>&1 && echo "<OK> Dienst geprueft und gestartet"
echo "<OK> Fertig - Kamera im Plugin unter 'Kameras' eintragen"
exit 0
