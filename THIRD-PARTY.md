# Fremde Software, Modelle und Marken

Das Plugin selbst steht unter der MIT-Lizenz ([LICENSE](LICENSE)). Das Paket enthält keine fremden Programme oder Modelle.
Bei der Installation lädt der LoxBerry sie direkt von ihren Anbietern (PyPI, GitHub). Es gelten deren Lizenzen; die Texte liegen
danach unter `data/plugins/kennzeichen/venv/lib/python3.*/site-packages/*.dist-info/`.

| Bestandteil | Lizenz |
|---|---|
| fast-alpr, fast-plate-ocr, open-image-models (ankandrew) | MIT |
| ONNX Runtime (Microsoft), Telemetrie abgeschaltet | MIT |
| OpenCV (opencv-python-headless) | Apache-2.0 |
| FFmpeg in OpenCV | LGPL-2.1 |
| NumPy | BSD-3-Clause und weitere freie Lizenzen |
| flatbuffers | Apache-2.0 |
| protobuf | BSD-3-Clause |
| PyYAML, rich, markdown-it-py, mdurl | MIT |
| Pygments | BSD-2-Clause |
| packaging | Apache-2.0 oder BSD-2-Clause |
| tqdm | MPL-2.0 und MIT |
| Modelle PP-OCRv6 (PaddleOCR, aus RapidOCR 3.10.1) | Apache-2.0 |
| Modell für Kennzeichen-Text `cct-xs-v2-global` | Projekt MIT, für die Modelldatei nicht eigens angegeben |
| Modell zum Finden der Kennzeichen `yolo-v9-t-384-license-plate-end2end` | **nicht geklärt**, siehe unten |

## Offen: das Modell zum Finden der Kennzeichen

Das Projekt open-image-models steht unter MIT. Laut seinem Autor wurde das Modell aber mit einer abgewandelten Fassung von
[WongKinYiu/yolov9](https://github.com/WongKinYiu/yolov9) (GPL-3.0) trainiert, und ob das für die Modelldatei Folgen hat, lässt er offen
([Issue 22](https://github.com/ankandrew/open-image-models/issues/22)). Dieses Plugin gibt die Datei nicht weiter.
Wer das Plugin gewerblich einsetzen oder samt Modell weitergeben will, sollte das vorher klären.

## Marken

Loxone, LoxBerry, INSTAR, Shelly, eufy sowie die Namen der Post- und Paketdienste gehören ihren Inhabern. Sie werden nur genannt, um
Geräte und Aufschriften zu beschreiben. Das Plugin ist mit keinem dieser Unternehmen oder Projekte verbunden und wird von keinem unterstützt.
