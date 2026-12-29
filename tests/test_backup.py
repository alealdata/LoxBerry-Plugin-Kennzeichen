# -*- coding: utf-8 -*-
"""Backup and restore through ajax.php. Needs php, so it runs on the LoxBerry: python3 tests/test_backup.py"""
import copy
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WEB, PORT = os.path.join(os.path.dirname(HERE), "webfrontend", "htmlauth"), 18799
VIEW = [7] * 576
CFG = {"trigger_key": "ab" * 12, "consent": {"ask": False, "info": {"ts": 5, "info_text": 1}, "plates": 0, "unknown": 9, "tts": 0}, "keep_unknown": True, "hold_seconds": 11,
       "cameras": [{"id": "hof", "name": "Hof", "url": "http://192.0.2.5/snap.cgi?user=x&pwd=geheim3", "user": "u", "password": "geheim1", "hide": [[[0, 0], [1, 0], [0, 1]]], "hide_show": 1700000000, "hide_views": [VIEW], "hide_ask": False,
                    "ground": [[0, 0], [1, 0], [1, 1]], "zone": {"x": .1, "y": .1, "w": .2, "h": .2, "poly": [[.1, .1], [.3, .2], [.2, .3]]}, "areas": [{"id": 1, "name": "Carport", "kind": "open", "x": .6, "y": .1, "w": .3, "h": .3}], "focus": {"watch": True, "auto": False, "how": "instar", "url": "", "user": "a", "password": "geheim2"}}],
       "vehicles": [{"id": 3, "name": "Auto", "plate": "W-12345X", "enabled": True, "words": ["Muster Energie", "Unterwegs"], "skip": ["Gute Fahrt"], "access": {"flash": True, "output": True, "mode": "all", "proofs": [{"name": "Taster", "topic": "a/b", "field": "", "value": "1", "kind": "event"}, {"name": "Auto", "topic": "a/c", "field": "is_online", "value": "1", "kind": "state", "car": False}]}}]}
EVENT = {"ts": 100, "camera": "hof", "k": "0011aabb", "id": 3, "vehicle": "Auto", "event": "left", "seconds": 60}


class Backup(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.write("kennzeichen.json", CFG)
        self.write("journal.json", [EVENT])
        self.p = subprocess.Popen(["php", "-d", "include_path=.:" + os.path.join(HERE, "php"), "-S", "127.0.0.1:%d" % PORT, "-t", WEB], env=dict(os.environ, KZ_TEST=self.dir), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                self.post("journal")
                break
            except OSError:
                time.sleep(0.1)

    def tearDown(self):
        self.p.terminate()
        self.p.wait()
        shutil.rmtree(self.dir)

    def write(self, name, d):
        with open(os.path.join(self.dir, name), "w") as f:
            json.dump(d, f)

    def read(self, name):
        with open(os.path.join(self.dir, name)) as f:
            return json.load(f)

    def post(self, action, **kw):
        r = urllib.request.Request("http://127.0.0.1:%d/ajax.php" % PORT, json.dumps(dict(kw, action=action)).encode(), {"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(r, timeout=20).read().decode())

    def test_all(self):
        plain = self.post("backup", journal=True)["backup"]
        self.assertNotIn("geheim", json.dumps(plain))
        self.assertNotIn("trigger_key", plain["config"])
        full = self.post("backup", secrets=True)["backup"]
        self.assertEqual((full["config"]["cameras"][0]["password"], "journal" in full), ("geheim1", False))

        # the same LoxBerry: everything as before, the hidden passwords stay
        self.write("kennzeichen.json", dict(CFG, hold_seconds=30, vehicles=[]))
        self.write("journal.json", [dict(EVENT, k="99999999", ts=200)])
        r = self.post("restore", backup=plain)
        self.assertEqual((r["ok"], r["missing"], "geheim1" in json.dumps(r) or "geheim2" in json.dumps(r)), (True, [], False))
        now = self.read("kennzeichen.json")
        self.assertEqual((now["hold_seconds"], now["vehicles"], now["trigger_key"], now["keep_unknown"]), (11, CFG["vehicles"], CFG["trigger_key"], True))
        for k, v in CFG["cameras"][0].items():
            self.assertEqual(now["cameras"][0][k], v, k)
        self.assertEqual([e["k"] for e in self.read("journal.json")], ["99999999", "0011aabb"])
        self.assertEqual(oct(os.stat(os.path.join(self.dir, "before_restore.json")).st_mode & 0o777), "0o600")
        self.assertTrue(self.post("restore_undo")["ok"])
        self.assertEqual((self.read("kennzeichen.json")["hold_seconds"], os.path.exists(os.path.join(self.dir, "before_restore.json"))), (30, False))

        # another LoxBerry: passwords are missing, the privacy statement has to be confirmed there
        self.write("kennzeichen.json", {"trigger_key": "cd" * 12, "consent": {"ask": True, "info": {"ts": 0}}})
        r = self.post("restore", backup=plain)
        now = self.read("kennzeichen.json")
        self.assertEqual((r["missing"], now["cameras"][0]["password"], now["consent"]["ask"], now["consent"]["info"]["ts"], now["trigger_key"]), (["Hof"], "", True, 0, "cd" * 12))
        self.assertNotIn("*", now["cameras"][0]["url"])
        self.post("restore", backup=full)
        self.assertEqual(self.read("kennzeichen.json")["cameras"][0]["focus"]["password"], "geheim2")

    def test_bad(self):
        plain = self.post("backup")["backup"]
        # another address with the same name must not get the password
        x = copy.deepcopy(plain)
        x["config"]["cameras"][0].update(url="http://198.51.100.9/a.jpg", video="rtsp://198.51.100.9/a")
        self.assertEqual(self.post("restore", backup=x)["missing"], ["Hof"])
        self.assertNotIn("geheim", json.dumps(self.read("kennzeichen.json")))
        self.write("kennzeichen.json", CFG)
        for change in (lambda b: b.update(type="x"), lambda b: b.update(format=2), lambda b: b["config"]["cameras"][0].update(url="file:///etc/passwd"), lambda b: b["config"]["cameras"][0].update(id="../x"),
                       lambda b: b["config"]["vehicles"][0].update(id="<b>"), lambda b: b["config"]["cameras"][0].update(ground=[[0, 5]]), lambda b: b["config"]["cameras"][0].update(name="x" * 700)):
            x = copy.deepcopy(plain)
            change(x)
            r = self.post("restore", backup=x)
            self.assertEqual((r["ok"], bool(r["error"])), (False, True))
        self.assertFalse(self.post("restore", backup="x")["ok"])
        self.assertEqual(self.read("kennzeichen.json"), CFG)
        x = copy.deepcopy(plain)
        x["config"].update(recognition="x", hold_seconds="<b>", consent={}, tts={"enabled": True, "zones": "x"})
        self.assertTrue(self.post("restore", backup=x)["ok"])
        now = self.read("kennzeichen.json")
        self.assertEqual((now["hold_seconds"], now["recognition"]["seconds"], now["keep_unknown"], now["tts"]["enabled"]), (11, 12, False, False))


if __name__ == "__main__":
    unittest.main()
