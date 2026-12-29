# -*- coding: utf-8 -*-
"""Lettering of a foreign vehicle: which delivery service or known visitor is it, and what is written on it?

The upper part needs no image library (matching, privacy filter), the class Reader reads text with the PP-OCR models
of the package rapidocr (Apache 2.0) through onnxruntime.
"""
import re

# number (stays the same for Loxone), name, words on the vehicle
SERVICES = (
    (1, "Post", ("post", "österreichische post", "post.at", "postag")),
    (2, "DHL", ("dhl",)),
    (3, "DPD", ("dpd", "dpdgroup")),
    (4, "GLS", ("gls",)),
    (5, "UPS", ("ups",)),
    (6, "Amazon", ("amazon", "prime")),
    (7, "FedEx", ("fedex",)),
    (8, "Hermes", ("hermes",)),
)
COURIER = "Zusteller"
OWN_FIRST = 21           # numbers of the services the user adds
PLATE = re.compile(r"^[A-Z]{1,3}[0-9]{1,5}[A-Z]{0,3}$|^[A-Z]{1,3}[0-9]{1,3}[A-Z0-9]{2,4}$")


def words(text):
    return re.findall(r"[^\W_]+", str(text or "").lower())


def distance(a, b, most):
    """number of wrong, missing or additional characters; gives up above most"""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        old, row = row, [i]
        for j, y in enumerate(b, 1):
            row.append(min(old[j] + 1, row[j - 1] + 1, old[j - 1] + (x != y)))
        if min(row) > most:
            return most + 1
    return row[-1]


def near(a, b):
    """equal, or a few wrong characters in longer words: one from five letters on, two from ten, three from fifteen.
    Short names like DPD must fit exactly"""
    if a == b:
        return True
    most = min(len(a), len(b)) // 5
    return most > 0 and abs(len(a) - len(b)) <= most and distance(a, b, most) <= most


def service_list(cfg):
    """built-in services that are switched on, then the user's own letterings: [(number, name, words, kind, category, plate)]
    The category is free text (Müllabfuhr, Rauchfangkehrer ...). kind: "courier" for the category Zusteller, otherwise visit"""
    def clean(s):
        return tuple(str(x).lower().strip() for x in s.get("words") or [] if len(str(x).strip()) >= 3)
    off, more = set(cfg.get("off") or []), {m.get("no"): m for m in cfg.get("more") or []}          # more: the user's additions to built-in ones
    out = [(no, name, w + clean(more.get(no, {})), "courier", COURIER, str(more.get(no, {}).get("plate") or "")) for no, name, w in SERVICES if no not in off]
    for i, s in enumerate(cfg.get("own") or []):
        w = clean(s)
        if s.get("name") and (w or s.get("plate")):
            cat = str(s.get("category") or COURIER)
            out.append((int(s.get("no") or OWN_FIRST + i), str(s["name"]), w, "courier" if cat.lower() == COURIER.lower() else "visit", cat, str(s.get("plate") or "")))
    return out


def find_service(texts, services):
    """-> (number, name, certainty in %) or None. All words of an entry must be on the vehicle, no matter in which line"""
    said = [(w, t["conf"]) for t in texts for w in words(t["text"])]
    best = None
    for no, name, keys, *_rest in services:
        for key in keys:
            sure = []
            need = words(key)
            for k in need:
                # long words also inside a longer one: the reader likes to swallow the blank between two words
                sure.append(max([c for w, c in said if near(k, w) or len(k) >= (5 if len(need) > 1 else 6) and k in w] or [0]))
            if sure and min(sure) > 0:
                rank = (len(sure), min(sure))                  # "Post Huber" beats "Post"
                if not best or rank > best[0]:
                    best = (rank, (no, name, int(round(100 * min(sure)))))
    return best[1] if best else None


# on many company cars; the same list is in ui.js (COMMON)
COMMON = {"alles", "aller", "angebot", "at", "auf", "aus", "bei", "beratung", "com", "das", "dein", "deine", "dem", "den", "der", "die", "dienst", "dienste", "ein", "eine", "elektro", "elektrotechnik", "energie", "euch", "euer", "fax", "firma", "für", "fuer", "gas", "gmbh", "gut", "handel", "haus", "heizung", "ihr", "ihre", "info", "installation", "internet", "ist", "kundendienst", "lieferservice", "meister", "meisterbetrieb", "mehr", "mit", "montage", "netz", "neu", "notdienst", "office", "online", "partner", "planung", "qualität", "reparatur", "sanitär", "service", "sie", "solar", "strom", "team", "technik", "tel", "telefon", "transport", "transporte", "und", "uns", "unser", "unsere", "verkauf", "vermietung", "vom", "von", "wasser", "web", "wir", "www", "zum", "zur"}


def generic(text):
    """says nothing about whose car it is"""
    return all(len(w) < 3 or w in COMMON for w in words(text))


def suggest(rows, texts, have, now, gap=600, most=20, keep=60 * 86400):
    """letterings that were read on an own car whose plate was certain. rows: [{"text", "n", "ts"}], n = on how many drives -> new rows"""
    flat = lambda t: "".join(words(t))  # noqa: E731
    known = lambda t: any(near(flat(t), flat(h)) for h in have)  # noqa: E731
    rows = [dict(r) for r in rows if now - r["ts"] < keep and not known(r["text"])]
    for t in texts:
        t = t.strip(" .,;:-–|/\\\"'")
        if sum(c.isalpha() for c in t) < 5 or generic(t) or known(t):
            continue
        r = next((r for r in rows if near(flat(r["text"]), flat(t))), None)
        if not r:
            rows.append({"text": t, "n": 1, "ts": now})
        elif now - r["ts"] > gap:                              # coming and parking is one drive
            r.update(n=r["n"] + 1, ts=now)
    return sorted(rows, key=lambda r: (-r["n"], -r["ts"]))[:most]


def own_vehicle(texts, vehicles):
    """-> the own vehicle with this lettering or None. Companies have many cars that look the same: of several texts two must fit,
    and if two own vehicles fit equally well it is neither. Words like "Service" alone say nothing. Good for the journal, never enough for coming, leaving or a door"""
    said, best = [w for t in texts for w in words(t["text"]) if t.get("conf", 1) >= 0.5], []
    fits = lambda k, w: near(k, w) or len(k) >= 5 and k in w or len(w) >= 5 and w in k  # noqa: E731
    for v in vehicles:
        keys = [k for k in ([p for p in words(x) if len(p) >= 3] for x in v.get("words") or []) if k] if v.get("enabled", True) else []
        hit = [k for k in keys if all(any(fits(p, w) for w in said) for p in k)]
        n = len(hit)
        if keys and n >= min(2, len(keys)) and not all(generic(" ".join(k)) for k in hit):
            best.append((n, v))
    best.sort(key=lambda b: -b[0])
    return best[0][1] if best and (len(best) == 1 or best[0][0] > best[1][0]) else None


def added(texts, before):
    """texts that were not already at the same place before"""
    def same(a, b):
        return abs(a["at"][0] - b["at"][0]) + abs(a["at"][1] - b["at"][1]) < 25 and (near("".join(words(a["text"])), "".join(words(b["text"]))) or b["conf"] < 0.9)
    return [t for t in texts if not any(same(t, b) for b in before)]


def presentable(texts, most=6):
    """lettering for people: no plates, no phone numbers, no camera clock, every text once"""
    out = []
    for t in sorted(texts, key=lambda t: -t.get("size", 0)):
        s = re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in str(t["text"]))).strip()[:60]
        flat = re.sub(r"[^A-Z0-9]", "", s.upper())
        digits = sum(c.isdigit() for c in s)
        if t["conf"] < 0.85 or sum(c.isalpha() for c in s) < 3 or digits >= 6 or digits > len(flat) / 2.0 or digits and PLATE.match(flat):
            continue
        if any(near(flat.lower(), re.sub(r"[^a-z0-9]", "", o.lower())) for o in out):
            continue
        out.append(s)
    return out[:most]


def courier_step(state, moving, still, there, place, now):
    """A delivery = a delivery vehicle stood here and drove away again. Driving past is none.
    state: None or {"id", "name", "since", "place", "missing"}; moving/still/there: results of find_service for the
    moving vehicle, the place where it stopped and the place where it stood before -> (event, new state)"""
    if state:
        if there and there[0] == state["id"] or still and still[0] == state["id"]:
            return "", dict(state, missing=0, place=place if still and still[0] == state["id"] and place else state["place"])
        missing = state.get("missing", 0) + 1            # twice: somebody may simply have walked past
        if missing >= 2:
            return "delivered", None
        return "", dict(state, missing=missing)
    if still:
        return "stopped", {"id": still[0], "name": still[1], "sure": still[2], "since": now, "place": place, "missing": 0}
    if moving:
        return "passed", None
    return "", None


class Reader:
    """text detection (picture shrunk to 480 px) and reading of the largest texts: 1.2 to 2 s on a Celeron J4125"""

    def __init__(self, folder, threads=2):
        import os
        import onnxruntime as ort

        def load(name):
            o = ort.SessionOptions()
            o.intra_op_num_threads, o.inter_op_num_threads, o.log_severity_level = threads, 1, 3
            o.add_session_config_entry("session.intra_op.allow_spinning", "0")
            return ort.InferenceSession(os.path.join(folder, name), o, providers=["CPUExecutionProvider"])
        self.det, self.rec = load(MODELS[0][0]), load(MODELS[1][0])
        self.chars = [""] + self.rec.get_modelmeta().custom_metadata_map["character"].splitlines() + [" "]

    def boxes(self, img, side):
        import cv2
        import numpy as np
        h, w = img.shape[:2]
        k = min(1.0, side / float(max(h, w)))
        tw, th = max(32, int(round(w * k / 32)) * 32), max(32, int(round(h * k / 32)) * 32)
        x = ((cv2.resize(img, (tw, th)).astype(np.float32) / 255 - 0.5) / 0.5).transpose(2, 0, 1)[None]
        p = self.det.run(None, {self.det.get_inputs()[0].name: x})[0][0, 0]
        out = []
        for c in cv2.findContours((p > 0.3).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
            if cv2.contourArea(c) < 12:
                continue
            (cx, cy), (bw, bh), a = cv2.minAreaRect(c)
            if bw < bh:
                bw, bh, a = bh, bw, a - 90
            a = (a + 90) % 180 - 90
            if abs(a) > 45 or bh < 3:
                continue
            g = 1.6 * bw * bh / (bw + bh)                      # the detector marks only the core of the letters
            out.append((cx * w / tw, cy * h / th, (bw + g) * w / tw, (bh + g) * h / th, a))
        return sorted(out, key=lambda b: -b[2] * b[3])

    def read(self, img, side=480, most=8):
        import cv2
        import numpy as np
        out = []
        for cx, cy, bw, bh, a in self.boxes(img, side)[:most]:
            tw = int(min(320, max(48, bw * 48 / bh)))
            m = cv2.getRotationMatrix2D((cx, cy), a, 1.0)
            m[:, 2] += (bw / 2 - cx, bh / 2 - cy)
            m[0] *= tw / bw
            m[1] *= 48 / bh
            x = ((cv2.warpAffine(img, m, (tw, 48)).astype(np.float32) / 255 - 0.5) / 0.5).transpose(2, 0, 1)[None]
            p = self.rec.run(None, {self.rec.get_inputs()[0].name: x})[0][0]
            idx, val, text, conf = p.argmax(1), p.max(1), "", []
            for j, i in enumerate(idx):
                if i and (j == 0 or i != idx[j - 1]) and i < len(self.chars):
                    text += self.chars[i]
                    conf.append(float(val[j]))
            if text.strip() and sum(conf) / len(conf) >= 0.7:
                out.append({"text": text.strip(), "conf": round(sum(conf) / len(conf), 2), "size": int(bw * bh), "at": (cx, cy)})
        return out


PACKAGE = "rapidocr==3.10.1"
MODELS = (("PP-OCRv6_det_small.onnx", "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f"),
          ("PP-OCRv6_rec_small.onnx", "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"))
