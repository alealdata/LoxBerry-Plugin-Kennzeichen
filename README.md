# Kennzeichenerkennung – LoxBerry-Plugin

Erkennt eigene Fahrzeuge am Kennzeichen aus dem Bild einer Kamera (z. B. INSTAR 2K+) und meldet sie per UDP und MQTT an den Loxone Miniserver. Die Auswertung läuft lokal auf dem LoxBerry; nur bei der Installation werden Bibliotheken und Modelle geladen.

**Voraussetzungen:** LoxBerry 3 oder 4 mit Debian 12 oder 13 (Python 3.11+), 64 Bit (PC oder Raspberry Pi 4/5 mit 64-Bit-Image), rund 450 MB Platz und 300 MB freier Arbeitsspeicher. AVX ist nicht nötig.

## Installation und Updates
ZIP aus dem [neuesten Release](https://github.com/alealdata/LoxBerry-Plugin-Kennzeichen/releases/latest) in der LoxBerry-Plugin-Verwaltung installieren. Der LoxBerry findet neue Versionen selbst (Onlineupdate).

Die Installation zeigt im Protokoll eine Datenschutzerklärung. Bestätigt wird sie beim ersten Öffnen des Plugins, dabei geht sie verpflichtend per E-Mail an die im LoxBerry eingetragene Adresse (LoxBerry-Mailserver muss eingerichtet sein); bei einer Neuinstallation holt es vorher keine Kamerabilder. Die Bestätigung (Zeitpunkt, Version, LoxBerry-Benutzer) steht in der Konfiguration des Plugins und lässt sich unter „Einstellungen“ zurücknehmen.

## Einrichten
Die ausführliche Hilfe steht im Plugin im Reiter **Hilfe**, mit Suche und Fehlersuche.

Der Reiter **Assistent** führt durch alles: Kamera suchen, Testbild, Bereich, Probe, Fahrzeuge, Loxone, Probeauslösung.

Die Kamerasuche (`bin/discover.py`) läuft nur auf Knopfdruck und nur im eigenen Netz (höchstens 254 Adressen): ONVIF WS-Discovery und eine Prüfung auf RTSP an Port 554. Sie meldet sich nirgends an. Bildadressen werden nur für Hersteller vorgeschlagen, die sie dokumentieren (INSTAR 2K+/4K, Hikvision, Dahua, Amcrest, Reolink, Axis, Shelly) oder üblich sind (eufy). „Testbild“ zeigt das Bild, ohne die Kamera einzutragen. Mit echten Geräten geprüft: INSTAR IN-9420 2K+ (gefunden) und Shelly Camera (Einzelbild und Videostrom).

## Ablauf
1. Auslöser (Bewegungsmelder, Kameraalarm) ruft `/plugins/kennzeichen/trigger.php?key=…&camera=…` auf oder sendet `<präfix>/<kamera>/cmd/scan` = 1.
2. Der Dienst liest einige Sekunden lang Bilder, sucht im markierten Bereich Kennzeichen und liest sie. Ist dort kein eigenes Fahrzeug (Kameraschwenk), sucht er die eigenen Fahrzeuge im ganzen Bild. Einblendungen am Bildrand (Kameraname, Uhr) zählen nicht.
3. Zeigen genug Bilder dasselbe Kennzeichen, geht das Fahrzeug an Loxone.

Die Erkennung (`bin/worker.py`) läuft als eigener Prozess mit niedriger Priorität in eigener Python-Umgebung. Hängt oder stürzt sie ab, wird nur sie neu gestartet, höchstens viermal in 30 Minuten.

## Kommen und Gehen
Zu jedem eigenen Fahrzeug meldet das Plugin `arrived_N` und `left_N` (Impuls) sowie `present_N` (bleibt stehen) und führt ein Protokoll (Reiter „Kommen & Gehen“, CSV).
Bei einer Auslösung liest der Dienst zuerst die Stellen, an denen sich etwas bewegt (fahrende Autos), folgt dem Fahrzeug und sieht zum Schluss das ganze Bild an. Die Entscheidung fällt in `bin/presence.py`: aufgetaucht und geblieben = eingetroffen, bewegt und verschwunden = weggefahren. Im markierten Garagenbereich gilt Verschwinden nicht als Wegfahren (Tor). Nach Bewegung folgen Nachkontrollen nach 30, 90 und 240 s. Ist das Kennzeichen eines geparkten Autos nicht mehr lesbar, zählt das erst als Abfahrt, wenn sich an seinem Platz etwas Großes bewegt hat, sonst frühestens nach 10 Minuten. Steht es danach unverändert dort, verschwindet der Eintrag wieder.
**Andere Länder:** Das Lesemodell kennt Kennzeichen aus über 60 Ländern. Mit gezeichneten Schildern aus 23 europäischen Ländern geprüft, nicht mit echten Fahrzeugen.

**Geschwindigkeit:** Mit 3 Prozessorkernen (Einstellungen, ab 4 vorhandenen) werden zwei Bildteile gleichzeitig gelesen, das nächste Kamerabild wird schon währenddessen geholt.

**Motorräder und Mopeds:** Zweizeilige Kennzeichen werden gelesen, auch die roten der Mopeds mit weißer Schrift (als Negativ). Zweiräder haben das Kennzeichen nur hinten, sie werden also nur von hinten erkannt.

**Grundstück:** Je Kamera lässt sich die Grenze als Vieleck einzeichnen. Außerhalb ist Straße: Ein eigenes Auto ist dort nicht zu Hause, fremde Kennzeichen werden von dort nie gespeichert, und das Protokoll nennt den Ort.
Nach einem Kameraschwenk passen Garage und Grundstück nicht mehr; ohne Beleg ändert sich die Anwesenheit nicht.

Beim Start des Dienstes läuft sofort eine Erkennung, damit gleich klar ist, wer da ist.

## Post und Paketdienste
Fährt ein fremdes Fahrzeug durch das Bild, liest das Plugin danach dessen Aufschrift (`bin/lettering.py`) und sucht Post, DHL, DPD, GLS, UPS, Amazon, FedEx, Hermes und selbst eingetragene Namen.
- Hält an und fährt wieder weg: `delivered` (Impuls), Tagesstand `courier_day_N` = 2.
- Fährt nur vorbei: `passed` (Impuls), `courier_day_N` = 1, also heute schon da, aber nichts dabei. Dafür muss auch das Vorbeifahren eine Erkennung auslösen.
- `courier` = steht gerade da, `courier_id` = Nummer, `last_delivery` und `courier_today` als Text (MQTT). Der Tagesstand geht um Mitternacht auf 0.

Die Liste ist erweiterbar: Eingebaute Dienste bekommen weitere Texte oder ein Kennzeichen, fehlende Paketdienste fügst du hinzu (Nummern ab 21).

**Eigene Einträge** (Einstellungen, getrennt von den Paketdiensten): Name, Text auf dem Fahrzeug und/oder Kennzeichen, freie Kategorie (Müllabfuhr, Rauchfangkehrer …). Jeder Eintrag N hat `seen_N` (0/1, 1 solange er da steht) und `courier_day_N` (1 = vorbeigefahren, 2 = war da), dazu `last_visit` als Text. `delivered` und `passed` lösen nur Paketdienste aus.

**Müllabfuhr:** Ist auf demselben LoxBerry das Plugin „Abfallkalender“ eingerichtet und im Reiter Adapter eingeschaltet, liest das Plugin dessen Termine mit: `waste_tomorrow`, `waste_today`, `waste_done` (0/1) und `waste_text` (MQTT). Hält am Abholtag ein eigener Eintrag der Kategorie Müllabfuhr an und fährt wieder weg, heißt es „Tonne kann herein“. Kommen mehrere Müllautos, gilt das schon nach dem ersten.

**Protokoll:** Zu jedem Eintrag gehört ein kleines Bild (Standard 7 Tage, einstellbar, 0 = aus). Gefundene fremde Kennzeichen sind darauf unkenntlich, Personen nicht. „Falsch erkannt“ nimmt den Eintrag aus dem Tagesstand und berichtigt die Anwesenheit.

**Garagentor mit der Lichthupe (in Erprobung):** Bei „Fahrzeuge“ lässt sich je Fahrzeug einschalten, dass das Plugin nach dem Lesen des Kennzeichens 30 s lang im Videostrom auf zwei- bis dreimaliges Aufblenden achtet. Das Ergebnis steht mit Bild im Protokoll, zusammen mit gewählten Nachweisen aus MQTT (BLE-Anhänger in der Nähe, Tastendruck, Person, Fahrzeugstandort oder ein eigenes Thema). Ist „Auslöser an Loxone senden“ eingeschaltet (ab Werk aus) und stimmt die gewählte Freigabe, gehen `open` (gemeinsam für alle Fahrzeuge) und `open_N` für 3 s auf 1, je Fahrzeug höchstens einmal je Minute. Auf Wunsch (ab Werk aus) sendet die Lichthupe beim Wegfahren stattdessen `close` und `close_N`, um das Tor zu schließen: nur mit gelesenem Kennzeichen, nicht solange das Auto noch am Tor ist, und nur für Tore mit Lichtschranke oder Hinderniserkennung. In Loxone nur mit „Zu“ verbinden. Jedes bekannte Fahrzeug lässt sich einzeln einrichten. Mit `open` in Loxone nur „Auf“ ansteuern, nie umschalten, und nur bei geschlossenem Tor und unscharfer Alarmanlage. Kennzeichen allein ist unsicher: Es lässt sich ausdrucken, und aufblenden kann jeder. Eine eigene **Testseite fürs Handy** zeigt im Auto das Kamerabild, erklärt jeden Versuch und merkt sich den passenden Platz, getrennt für Dunkelheit, Scheinwerfer am Haus und Tageslicht. Aus den Versuchen schlägt sie Werte vor, die sich je Licht einstellen lassen. Das Ergebnis des Lichthupen-Tests kommt auf Wunsch mit Bild per E-Mail, über den Mailserver des LoxBerry und nur an die dort eingetragene Adresse. Der Videostrom braucht mindestens 8, besser 15 Bilder je Sekunde. Auf grauen Nachtbildern ist zweimaliges Warnblinken (Aufsperren) nicht von der Lichthupe zu unterscheiden.

**Unbekannte Fahrzeuge** (Reiter Fahrzeuge): Beschriftung und, nur wenn eingeschaltet, Kennzeichen der letzten 7 Tage, zum Übernehmen als eigener Eintrag.

Dass etwas abgegeben wurde, sieht das Plugin nicht; es schließt aus dem Anhalten darauf. Andere Aufschriften (Firmennamen) kommen ohne Telefonnummern und Kennzeichen ins Protokoll, abschaltbar.

**Alarm über ONVIF** (Reiter Kameras): Das Plugin holt Bewegungs-, Personen- und Fahrzeugalarme selbst bei der Kamera ab (ONVIF PullPoint, `bin/onvif.py`). Es spricht nur mit der eingetragenen Adresse und schickt das Passwort nie im Klartext. Geprüft gegen eine nachgebaute Kamera.

**Eigene Bewegungssuche** (Reiter Kameras): Das Plugin holt alle 2 Sekunden ein Bild und startet die Erkennung bei Bewegung (`bin/watch.py`). Das geht mit jeder Kamera, die ein Bild liefert.

**Bildschärfe** (Reiter Kameras): Das Plugin überwacht die Schärfe und stellt die Kamera auf Wunsch scharf, auch nachdem sie sich bewegt hat (`bin/focus.py`): INSTAR, ONVIF oder eigene Adresse, bei Bedarf mit einem eigenen Zugang zum Steuern.

**Kamera für Kennzeichen einstellen** (INSTAR 2K+): testet an den geparkten eigenen Autos WDR, Infrarot-Stärke und ISO-Obergrenze, getrennt bei Dunkelheit, mit Scheinwerfern am Haus und bei Tageslicht, je mit eigenem Knopf, schlägt Werte vor und stellt auf Wunsch alles zurück (`bin/tune.py`).

**Kennzeichen zuerst:** Während ein Auto fährt, sammelt `bin/flash.py` bis zu fünf Bilder pro Sekunde aus dem Videostrom (`bin/film.py`, nur im Arbeitsspeicher). `bin/worker.py` liest sie, sobald Zeit ist, auch vergrößert und mit mehr Kontrast. Aus denselben Bildern ergibt sich die Richtung: nähert sich der Garage oder dem Carport oder entfernt sich. Im Protokoll steht „sicher erkannt“ (Kennzeichen und Sender oder Person), „erkannt“, „über Sensoren erkannt“ (kein Kennzeichen lesbar, aber zum Garagentor passen mindestens zwei von Sender, Person und Fahrtrichtung) oder „nicht bestätigt“.

**Adapter** (Reiter Adapter, je Plugin einzeln einschaltbar, `bin/adapters.py`): „Wo ist?“ liefert über MQTT, ob eine Person zu Hause oder auf dem Heimweg ist (keine Positionen). Das Plugin achtet dann genauer auf ihr Auto und trägt nicht erkannte Garagenfahrten nach, wenn genau eine Torbewegung und ein Auto passen. „Shelly Manager“ liefert den Zustand des Garagentors, zusätzliche Auslöser (Bewegungsmelder, Schalter) und Warnungen bei leerer Batterie. „Abfallkalender“ liefert die Abholtermine. Kein Adapter zählt als Nachweis zum Öffnen eines Tors.

**Schlechtwetter**: Ist bei Nebel, starkem Regen oder Schnee kein Kennzeichen lesbar, erscheint eine Fehlermeldung, und geparkte Autos bleiben solange „da“. Das Plugin schließt aus dem Bild auf das Wetter.

**Handy-Seite** (Einstellungen, ab Werk aus): „Meine Autos“ zeigt am Handy, wer da ist, die letzten Fahrten und Zusteller, auf Wunsch Fotos und den Lichthupen-Test. Jedes Handy bekommt per QR-Code einen eigenen geheimen Link ohne LoxBerry-Anmeldung, einzeln sperrbar. Die Seite lässt sich als Symbol auf den Home-Bildschirm legen. Das Tor bewegt sie nie. Nur im Heimnetz oder über VPN verwenden, den LoxBerry nicht ins Internet stellen.

**Sicherung**: Einstellungen und auf Wunsch das Protokoll als Datei herunterladen und wieder einspielen, Passwörter nur auf Wunsch. Vor jedem Update legt das Plugin selbst ein Backup der Einstellungen am LoxBerry an (die letzten fünf, mit Passwörtern) und bietet es an, wenn eine Kamera fehlt.

**Garage**: Ein Auto, das von der Straße hereinfährt und verschwindet, gilt als da, bis es beim Wegfahren gesehen wird. Entschieden wird nach der Fahrtrichtung (Grundstück und Garage einzeichnen) und nach dem Kontakt am Garagentor.

**Sender im Auto**: Ein Taster oder Anhänger im Auto (z. B. Shelly BLU über MQTT) meldet zusammen mit dem Torkontakt Abfahrt und Ankunft, auch wenn das Kennzeichen nicht lesbar war. Das gilt nur für die Anwesenheit, nie zum Öffnen des Tors.

**Zusätzliche Auslöser** (Reiter Kameras): Startet die Erkennung auch, wenn sich ein MQTT-Wert ändert, zum Beispiel der Kontakt am Garagentor, eine INSTAR-Kamera über MQTT Alarm meldet oder ein Taster gedrückt wird. Sie läuft dann bis zu 100 s, Nachkontrollen folgen nach 60 und 150 s.

**Sprachmitteilungen** (Reiter Sprache, ab Werk aus): Schreibt den Text in virtuelle Texteingänge des Miniservers, die mit dem Eingang TTS der Audio Player verbunden sind. Wählbar je Meldung und Audiozone, mit eigenem Text und Sperrzeiten je Wochentag. Loxone wandelt den Text im Internet in Sprache um; Kennzeichen werden nie angesagt.

## Sicherheit und Datenschutz
- Ein Kennzeichen lässt sich fälschen: Tor oder Garage nie allein damit öffnen.
- Nur das eigene Grundstück erfassen. Öffentliche Bereiche (höchstens 6 Flächen je Kamera) lassen sich selbst einzeichnen; sie werden gleich nach dem Holen des Bildes geschwärzt, vor Erkennung, Anzeige und Speichern. Wer Schriftzüge auch auf der Straße lesen will, kann die Schwärzung nach einer Warnung aufheben; die Grenze trennt dann weiter Grundstück und Straße. Passt der Blick der Kamera nicht mehr dazu, oder ist bei einer neuen Kamera die Grenze noch nicht festgelegt, werden keine Bilder gespeichert oder verschickt. Bilder werden nicht aufgezeichnet (nur das letzte Vorschaubild und das Bild der letzten Erkennung bleiben bis zum Neustart im Arbeitsspeicher, gelesene fremde Kennzeichen darin unkenntlich), fremde Kennzeichen nur auf Wunsch und nach einem Datenschutzhinweis, den man bestätigen muss.
- Bilder und Protokoll haben eine einstellbare Löschfrist (bei Neuinstallation 3 und 90 Tage).
- Keine Nutzungsdaten: Die Telemetrie von ONNX Runtime an Microsoft ist abgeschaltet.
- Wer das Plugin betreibt, ist für die Videoüberwachung selbst verantwortlich (Hinweisschild, kein öffentlicher oder fremder Grund, kurze Speicherdauer). Keine Rechtsberatung.
- Das Kamerapasswort steht in `config/plugins/kennzeichen/kennzeichen.json` (nur für den Benutzer loxberry lesbar).

## Vorgemerkt: Schritt 2 – Objekterkennung
Person, Auto, Paket, Tier. Vorgesehene Stelle: `ANALYZERS` in `bin/worker.py`. Offen: Modell mit vertretbarer Rechenzeit auf einem Celeron ohne AVX, Dauerbetrieb oder nur nach Auslösung, Anbindung eines Frigate auf einem anderen Rechner.

## Verwendete Software
[fast-alpr](https://github.com/ankandrew/fast-alpr) (MIT) mit ONNX Runtime und OpenCV. Bibliotheken und Modelle werden bei der Installation von ihren Anbietern geladen und sind nicht Teil dieses Pakets. Alle Lizenzen und offenen Punkte: [THIRD-PARTY.md](THIRD-PARTY.md).

Aufschriften: Modelle PP-OCRv6 aus [RapidOCR](https://github.com/RapidAI/RapidOCR) 3.10.1 (Apache 2.0, Modelle von PaddleOCR), mit Prüfsumme geladen.

## Entwicklung
`python -m unittest tests/test_discover.py tests/test_kennzeichen.py` · `python tests/ui_server.py .` · `.\build.ps1`
