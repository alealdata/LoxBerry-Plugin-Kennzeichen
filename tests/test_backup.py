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
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WEB, PORT = os.path.join(os.path.dirname(HERE), "webfrontend", "htmlauth"), 18799
VIEW = [7] * 576
CFG = {"trigger_key": "ab" * 12, "consent": {"ask": False, "info": {"ts": 5, "info_text": 1}, "plates": 0, "unknown": 9, "tts": 0}, "keep_unknown": True, "hold_seconds": 11,
       "cameras": [{"id": "hof", "name": "Hof", "url": "http://192.0.2.5/snap.cgi?user=x&pwd=geheim3", "user": "u", "password": "geheim1", "hide": [[[0, 0], [1, 0], [0, 1]]], "hide_show": 1700000000, "hide_views": [VIEW], "hide_ask": False,
                    "ground": [[0, 0], [1, 0], [1, 1]], "zone": {"x": .1, "y": .1, "w": .2, "h": .2, "poly": [[.1, .1], [.3, .2], [.2, .3]]}, "areas": [{"id": 1, "name": "Carport", "kind": "open", "x": .6, "y": .1, "w": .3, "h": .3}], "focus": {"watch": True, "auto": False, "how": "instar", "url": "", "user": "a", "password": "geheim2"}}],
       "vehicles": [{"id": 3, "name": "Auto", "plate": "W-12345X", "enabled": True, "words": ["Muster Energie", "Unterwegs"], "skip": ["Gute Fahrt"], "access": {"flash": True, "output": True, "close": True, "spot": True, "mode": "all", "proofs": [{"name": "Taster", "topic": "a/b", "field": "", "value": "1", "kind": "event"}, {"name": "Auto", "topic": "a/c", "field": "is_online", "value": "1", "kind": "state", "car": False}]}}]}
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

    def test_auto(self):
        back = self.dir + ".backup"
        os.mkdir(back)
        try:
            self.assertEqual(self.post("auto_backups")["rows"], [])
            for n, d in (("kennzeichen-20260102-030405-0.9.21.json", CFG), ("kennzeichen-20260101-030405.json", dict(CFG, vehicles=[])), ("fremd.json", CFG)):
                with open(os.path.join(back, n), "w") as f:
                    json.dump(d, f)
            rows = self.post("auto_backups")["rows"]
            self.assertEqual([(r["version"], r["vehicles"], len(r["cameras"])) for r in rows], [("0.9.21", len(CFG["vehicles"]), len(CFG["cameras"])), ("", 0, len(CFG["cameras"]))])
            self.assertNotIn("geheim", json.dumps(rows))
            self.assertEqual(rows[0]["ids"], [c["id"] for c in CFG["cameras"]])
            self.write("kennzeichen.json", dict(CFG, cameras=[]))
            for bad in ("../kennzeichen.json", "fremd.json", "kennzeichen-20260109-030405.json"):
                self.assertFalse(self.post("auto_restore", name=bad)["ok"], bad)
            self.assertEqual(self.read("kennzeichen.json")["cameras"], [])
            r = self.post("auto_restore", name=rows[0]["name"])
            self.assertEqual((r["ok"], "geheim1" in json.dumps(r) or "geheim2" in json.dumps(r), self.read("kennzeichen.json")), (True, False, CFG))
            self.assertTrue(self.post("restore_undo")["ok"])
            self.assertEqual(self.read("kennzeichen.json")["cameras"], [])
            self.assertTrue(self.post("auto_clear")["ok"])
            self.assertEqual(os.listdir(back), ["fremd.json"])
        finally:
            shutil.rmtree(back)

    def test_updating(self):
        up = self.dir + ".upgrade"
        os.mkdir(up)
        try:
            with open(os.path.join(up, "kennzeichen.json"), "w") as f:
                f.write("{}")
            for a in ("get", "auto_backups", "restore_undo"):
                r = self.post(a)
                self.assertEqual((r["ok"], r.get("updating")), (False, True), a)
            os.utime(up, (1, 1))                                   # a failed update does not lock for ever
            self.assertTrue(self.post("auto_backups")["ok"])
        finally:
            shutil.rmtree(up)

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


class Phones(Backup):
    """the page for a phone without login: only with the key of an allowed phone, and nothing that is not meant for it"""
    test_all = test_auto = test_updating = test_bad = None
    HTML = os.path.join(os.path.dirname(WEB), "html")

    def setUp(self):
        super().setUp()
        self.q = subprocess.Popen(["php", "-d", "include_path=.:" + os.path.join(HERE, "php"), "-S", "127.0.0.1:%d" % (PORT + 1), "-t", self.HTML], env=dict(os.environ, KZ_TEST=self.dir), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                urllib.request.urlopen("http://127.0.0.1:%d/handy.css" % (PORT + 1), timeout=5).read()
                break
            except OSError:
                time.sleep(0.1)
        row = lambda ts, event, i=3, **kw: dict({"ts": ts, "camera": "hof", "id": i, "vehicle": "Auto", "event": event, "k": "%08x" % ts}, **kw)  # noqa: E731
        self.write("journal.json", [row(90, "stopped", 0, vehicle="DPD", service=3), row(80, "arrived", pic="80_0000000a.jpg"), row(70, "gone", 0, vehicle="Huber", service=24, category="Handwerker"), row(60, "here", 0, vehicle="Huber", service=24),
                                    row(50, "lettering", 0, vehicle="Fremde Firma", pic="50_0000000b.jpg"), row(40, "left"), row(30, "flash")])
        self.write("wrong.json", {"%08x" % 40: {"ts": 1, "note": ""}})
        os.mkdir(os.path.join(self.dir, "pictures"))
        for n in ("80_0000000a.jpg", "50_0000000b.jpg"):
            with open(os.path.join(self.dir, "pictures", n), "w") as f:
                f.write("bild")

    def tearDown(self):
        self.q.terminate()
        self.q.wait()
        super().tearDown()

    def web(self, path, data=None):
        r = urllib.request.Request("http://127.0.0.1:%d/%s" % (PORT + 1, path), None if data is None else json.dumps(data).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=20) as x:
                return x.status, x.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def call(self, key, action, **kw):
        code, text = self.web("api.php", dict(kw, k=key, action=action))
        return code, json.loads(text)

    def add(self, name="Handy 1", **kw):
        r = self.post("save_phone", id=0, name=name, **kw)
        self.assertTrue(r["ok"], r)
        self.assertNotIn("key", json.dumps(r["config"]["phones"]))
        return self.read("kennzeichen.json")["phones"]["list"][-1]["key"]

    def test_access(self):
        self.assertFalse(self.post("save_phone", id=0, name="x")["ok"])                     # the warning comes first
        self.assertFalse(self.post("phones_on", on=True)["ok"])
        self.post("save_consent", what="phones")
        key = self.add()
        self.assertEqual(len(key), 32)
        self.assertFalse(self.post("save_phone", id=0, name="handy 1")["ok"])
        for bad in ("", "0" * 32, key[:-1], key + "0", CFG["trigger_key"], None, [key], True):
            self.assertEqual(self.call(bad, "overview")[0], 403, bad)
        self.assertEqual((self.web("handy.php?k=" + "0" * 32)[0], self.web("handy.php")[0], self.web("handy.php?p=app&k=1")[0], self.web("handy.php?k[]=1")[0]), (403,) * 4)
        code, page = self.web("handy.php?k=" + key)
        self.assertEqual((code, key in page, "geheim" in page), (200, True, False))
        self.assertEqual(json.loads(self.web("handy.php?p=app&k=" + key)[1])["start_url"], "handy.php?k=" + key)
        self.assertEqual(self.call(key, "overview")[0], 200)
        self.assertGreater(self.post("get")["config"]["phones"]["list"][0]["used"], 0)
        # a new link, locked, switched off, warning taken back
        link = self.post("phone_link", id=1)
        self.assertEqual(link["url"], "http://127.0.0.1/plugins/kennzeichen/handy.php?k=" + key)
        self.assertTrue(link["svg"])
        new = self.post("phone_link", id=1, renew=True)["url"][-32:]
        self.assertEqual((self.call(key, "overview")[0], self.call(new, "overview")[0]), (403, 200))
        self.post("phones_on", on=False)
        self.assertEqual(self.call(new, "overview")[0], 403)
        self.post("phones_on", on=True)
        second = self.add("Handy 2")
        self.post("delete_phone", id=1)
        self.assertEqual((self.call(new, "overview")[0], self.call(second, "overview")[0]), (403, 200))
        self.post("save_consent", what="phones", off=True)
        self.assertEqual(self.call(second, "overview")[0], 403)

    def test_content(self):
        self.post("save_consent", what="phones")
        plain, full = self.add(), self.add("Handy 2", pics=True, test=True)
        r = self.call(plain, "overview")[1]
        self.assertEqual([(x["vehicle"], x["event"]) for x in r["rows"]], [("DPD", "stopped"), ("Auto", "arrived"), ("Huber", "gone")])
        self.assertEqual(([c["name"] for c in r["cars"]], "pic" in json.dumps(r["rows"])), (["Auto"], False))
        everything = json.dumps([self.call(full, a)[1] for a in ("overview", "get")])
        for secret in ("geheim", CFG["vehicles"][0]["plate"], "192.0.2.5", CFG["trigger_key"], "Fremde Firma", "a/b"):
            self.assertNotIn(secret, everything)
        pic = "api.php?k=%s&action=event_image&name=%s"
        self.assertEqual([self.web(pic % x)[0] for x in ((full, "80_0000000a.jpg"), (plain, "80_0000000a.jpg"), (full, "50_0000000b.jpg"), (full, "../kennzeichen.json"), ("0" * 32, "80_0000000a.jpg"))], [200, 404, 404, 404, 403])
        for a in ("get", "flash_site", "flash_stop", "trigger"):
            self.assertEqual(self.call(plain, a, id="hof", vehicle=3)[0], 403, a)
        for a in ("save_settings", "flash_own", "flash_forget", "backup", "delete_camera", ""):           # nothing can be set up from a phone
            self.assertFalse(self.call(full, a, id="hof", vehicle=3)[1]["ok"], a)
        self.assertFalse(json.loads(self.web("api.php?action=overview&k=" + full)[1])["ok"])
        self.assertTrue(self.call(full, "overview")[1]["hidden"])                            # foreign plates are kept (CFG), so no last picture
        self.assertIn("lichthupe", self.web("handy.php?p=test&k=" + full)[1].lower())
        self.assertNotIn("flash_site", self.web("handy.php?p=test&k=" + plain)[1])

    def test_backup(self):
        self.post("save_consent", what="phones")
        key = self.add()
        plain, full = self.post("backup")["backup"], self.post("backup", secrets=True)["backup"]
        self.assertNotIn(key, json.dumps(plain))
        self.assertIn(key, json.dumps(full))
        self.assertTrue(self.post("restore", backup=plain)["ok"])
        self.assertEqual(self.call(key, "overview")[0], 200)                                 # the same LoxBerry: nothing changes
        new = self.post("phone_link", id=1, renew=True)["url"][-32:]
        self.assertTrue(self.post("restore", backup=full)["ok"])
        self.assertEqual((self.call(key, "overview")[0], self.call(new, "overview")[0]), (403, 200))   # a void link does not come back
        self.write("kennzeichen.json", CFG)
        self.assertTrue(self.post("restore", backup=full)["ok"])                             # another LoxBerry
        self.assertEqual(self.call(key, "overview")[0], 200)
        full["config"]["phones"] = {"enabled": True, "list": [{"id": 1, "name": "x", "key": "kurz"}, "y"]}
        self.write("kennzeichen.json", CFG)
        self.assertTrue(self.post("restore", backup=full)["ok"])
        self.assertEqual(self.read("kennzeichen.json")["phones"]["list"], [])


class HistoryRows(Backup):
    test_all = test_auto = test_updating = None

    def test_rows(self):
        row = lambda ts, event, i=3, **kw: dict({"ts": ts, "camera": "hof", "id": i, "vehicle": "Auto", "event": event}, **kw)  # noqa: E731
        self.write("journal.json", [row(9000, "arrived", k="0000000a", how="tag", by="Taster", plate=True, person=True, way="near", area="Garage"), row(5000, "left", k="0000000b"), row(4000, "left", k="0000000c", how="plate"), row(3000, "lettering", 0)])
        self.write("wrong.json", {"0000000c": {"ts": 1, "note": ""}})
        self.write("events.json", [row(9050, "moved", conf=90), {"ts": 8000, "camera": "hof", "id": 0, "vehicle": "unbekannt", "conf": 91}, row(7000, "moved", conf=92), {"ts": 6000, "camera": "hof", "id": 3, "vehicle": "Auto", "conf": 93},
                                   {"ts": 4990, "camera": "hof", "id": 3, "vehicle": "Auto", "conf": 94}])
        self.assertEqual([(e["ts"], e.get("event"), e.get("conf")) for e in self.post("get")["events"]], [(9000, "arrived", None), (8000, None, 91), (7000, "moved", 92), (5000, "left", 94)])
        b = self.post("backup", journal=True)["backup"]
        self.write("journal.json", [])
        self.assertTrue(self.post("restore", backup=b, journal=True)["ok"])
        e = self.read("journal.json")[0]
        self.assertEqual([e.get(k) for k in ("plate", "person", "way", "area")], [True, True, "near", "Garage"])


class AdapterSettings(Backup):
    test_all = test_auto = test_updating = None

    def test_save(self):
        w = {"enabled": True, "prefix": "woist", "book": False, "drivers": [{"id": 1, "who": ["max", "max", "../x"]}, {"id": "2", "who": ["a"]}]}
        waste = {"enabled": True, "place": "", "hour": 19, "notify": False}
        s = {"enabled": True, "start": [{"topic": "shelly/a/motion", "name": "<b>Melder</b>"}, {"topic": "shelly/#", "name": "x"}]}
        r = self.post("save_adapters", adapters={"woist": w, "shelly": s, "waste": waste})
        want = ({"enabled": True, "prefix": "woist", "book": False, "drivers": [{"id": 1, "who": ["max"]}]}, {"enabled": True, "start": [{"topic": "shelly/a/motion", "name": "bMelder/b"}]})
        now = self.read("kennzeichen.json")
        self.assertEqual((r["ok"], now["woist"], now["shelly"], now["waste"]["hour"], now["notify"]["waste"]), (True,) + want + (19, False))
        self.assertEqual(now["cameras"], CFG["cameras"])
        b = self.post("backup")["backup"]
        self.write("kennzeichen.json", CFG)
        self.assertTrue(self.post("restore", backup=b)["ok"])
        now = self.read("kennzeichen.json")
        self.assertEqual((now["woist"], now["shelly"]), want)
        b["config"]["woist"] = {"enabled": 1, "prefix": "a/#", "drivers": [["x"], {"id": 1, "who": [["y"]]}]}
        b["config"]["shelly"] = "x"
        self.assertTrue(self.post("restore", backup=b)["ok"])
        now = self.read("kennzeichen.json")
        self.assertEqual((now["woist"]["prefix"], now["woist"]["drivers"], now["shelly"]), ("woist", [], {"enabled": False, "start": []}))
        self.assertFalse(self.post("save_adapters", adapters={"woist": {"enabled": True}, "waste": waste})["ok"])
        self.assertFalse(self.post("save_adapters", adapters={"waste": dict(waste, place="../x")})["ok"])


class Upgrade(unittest.TestCase):
    """preupgrade.sh and postupgrade.sh in a folder of their own, with what LoxBerry does in between"""
    def setUp(self):
        self.lb = tempfile.mkdtemp()
        self.conf, self.data = (os.path.join(self.lb, x, "plugins", "kennzeichen") for x in ("config", "data"))
        self.bin = os.path.join(self.lb, "bin", "plugins", "kennzeichen")
        for d in (self.conf, self.data, self.bin):
            os.makedirs(d)
        with open(os.path.join(self.bin, "kennzeichen.py"), "w") as f:
            f.write('VERSION = "0.9.21"\n')
        self.cfg = os.path.join(self.conf, "kennzeichen.json")
        self.put(CFG)

    def tearDown(self):
        subprocess.call(["chmod", "-R", "u+rwX", self.lb])
        shutil.rmtree(self.lb)

    def put(self, d):
        with open(self.cfg, "w") as f:
            json.dump(d, f)

    def get(self):
        with open(self.cfg) as f:
            return json.load(f)

    def run_script(self, name):
        p = subprocess.run(["bash", os.path.join(os.path.dirname(HERE), name), "x", "kennzeichen", "kennzeichen", "0.9.22", self.lb], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        return p.returncode, p.stdout

    def purge(self):
        """LoxBerry removes the old folders and copies the empty settings of the package"""
        for d in (self.conf, self.data):
            shutil.rmtree(d)
            os.makedirs(d)
        shutil.copy(os.path.join(os.path.dirname(HERE), "config", "kennzeichen.json"), self.cfg)

    def backups(self):
        d = self.data + ".backup"
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def test_normal(self):
        for n in range(7):
            if n:
                time.sleep(1.1)
            code, out = self.run_script("preupgrade.sh")
            self.assertEqual((code, "Backup der Einstellungen angelegt" in out), (0, True), out)
            self.purge()
            code, out = self.run_script("postupgrade.sh")
            self.assertEqual((code, "alles da" in out, self.get(), os.path.exists(self.data + ".upgrade")), (0, True, CFG, False), out)
        self.assertEqual(len(self.backups()), 5)
        self.assertTrue(all(b.endswith("-0.9.21.json") for b in self.backups()))
        d = self.data + ".backup"
        self.assertEqual({oct(os.stat(p).st_mode & 0o777) for p in [d]} | {oct(os.stat(os.path.join(d, b)).st_mode & 0o777) for b in self.backups()}, {"0o700", "0o600"})

    def test_no_backup_no_update(self):
        with open(self.data + ".backup", "w"):                     # a file is in the way: like a full disk
            pass
        code, out = self.run_script("preupgrade.sh")
        self.assertEqual((code, "nicht ausgefuehrt" in out, self.get(), os.path.exists(self.data + ".upgrade")), (2, True, CFG, False), out)

    def test_cut_off(self):
        self.run_script("preupgrade.sh")
        self.purge()                                               # power failure here; then the update once more
        code, out = self.run_script("preupgrade.sh")
        self.assertIn("abgebrochenen Update", out)
        self.purge()
        self.run_script("postupgrade.sh")
        self.assertEqual(self.get(), CFG)

    def test_lost(self):
        self.run_script("preupgrade.sh")
        self.purge()
        shutil.rmtree(self.data + ".upgrade")
        code, out = self.run_script("postupgrade.sh")
        self.assertEqual((code, "aus dem Backup zurueckgeholt" in out, self.get()), (0, True, CFG), out)

    def test_broken_copy(self):
        self.run_script("preupgrade.sh")
        self.purge()
        with open(self.data + ".upgrade/kennzeichen.json", "w") as f:
            f.write("{")
        self.run_script("postupgrade.sh")
        self.assertEqual(self.get(), CFG)

    def test_new_installation(self):
        self.purge()
        code, out = self.run_script("preupgrade.sh")
        self.assertEqual((code, self.backups()), (0, []), out)


if __name__ == "__main__":
    unittest.main()
