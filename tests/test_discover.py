import ipaddress, os, socket, sys, threading, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
import discover as d  # noqa: E402

NET = ("192.168.1.10", ipaddress.ip_network("192.168.1.0/24"))
ONVIF = "onvif://www.onvif.org/"


def answer(types="tds:Device dn:NetworkVideoTransmitter", scopes=ONVIF + "manufacturer/INSTAR " + ONVIF + "name/IN-9420 " + ONVIF + "hardware/IN-9420-2K " + ONVIF + "Profile/Streaming",
           xaddrs="http://192.168.1.20:8080/onvif/device_service", head=""):
    """same structure as the answer of a real INSTAR IN-9420 2K+"""
    return (head + '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:wsa="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
            'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"><s:Header/><s:Body><d:ProbeMatches><d:ProbeMatch>'
            '<wsa:EndpointReference><wsa:Address>urn:uuid:1</wsa:Address></wsa:EndpointReference><d:Types>%s</d:Types><d:Scopes>%s</d:Scopes>'
            '<d:XAddrs>%s</d:XAddrs></d:ProbeMatch></d:ProbeMatches></s:Body></s:Envelope>' % (types, scopes, xaddrs)).encode()


class Answers(unittest.TestCase):
    def test_instar(self):
        self.assertEqual(d.parse_probe(answer(head='<?xml version="1.0" encoding="utf-8"?>')), {"vendor": "INSTAR", "model": "IN-9420-2K", "ports": {8080}})

    def test_other_makers(self):
        a = d.parse_probe(answer(scopes=ONVIF + "name/HIKVISION%20DS-2CD2043 " + ONVIF + "hardware/DS-2CD2043"))
        self.assertEqual((a["vendor"], a["model"]), ("Hikvision", "DS-2CD2043"))
        a = d.parse_probe(answer(scopes=ONVIF + "manufacturer/Praxis%20Cam"))
        self.assertEqual(a["vendor"], "Praxis Cam")                   # not Axis

    def test_no_camera(self):
        for t in ("wsdp:Device pub:Computer", "wsdp:Device wprt:PrintDeviceType", ""):
            self.assertIsNone(d.parse_probe(answer(types=t, scopes="")))

    def test_unusable(self):
        bomb = b'<!DOCTYPE x [<!ENTITY a "aaaa">]>' + answer()
        for x in (b"", b"\x00\xff\xfe", b"hello", answer()[:-20], b"<a/>", bomb, ("<!DOCTYPE x>" + answer().decode()).encode("utf-16"), b"<a>" * 5000):
            self.assertIsNone(d.parse_probe(x))
        self.assertEqual(d.parse_probe(answer(scopes="", xaddrs="http://[::1:99999999/ x"))["vendor"], "")

    def test_names_are_cleaned(self):
        a = d.parse_probe(answer(scopes=ONVIF + "hardware/A%0A%1Bb%00" + "x" * 500))
        self.assertTrue(a["model"].startswith("A b x") and len(a["model"]) == 60)


class Suggestions(unittest.TestCase):
    def test_addresses(self):
        self.assertEqual([u["url"] for u in d.addresses("INSTAR", "1.2.3.4", 80, True)], ["http://1.2.3.4/snap.cgi?chn=11", "rtsp://1.2.3.4:554/livestream/11"])
        self.assertEqual([u["url"] for u in d.addresses("Axis", "1.2.3.4", 8080, True)], ["http://1.2.3.4:8080/axis-cgi/jpg/image.cgi"])
        self.assertEqual(d.addresses("INSTAR", "1.2.3.4", 0, False), [])
        self.assertEqual(d.addresses("Unbekannt", "1.2.3.4", 80, True), [])
        for v in d.PATHS:
            self.assertIn(v, [n for n, _ in d.VENDORS])
            for u in d.addresses(v, "1.2.3.4", 80, True):
                self.assertRegex(u["url"], r"^(http|rtsp)://1\.2\.3\.4[:/][^\s\"'<>@{}]+$")


class Network(unittest.TestCase):
    ADDR = ("1: lo    inet 127.0.0.1/8 scope host lo\\\n2: eth0    inet 192.168.1.60/%d brd 192.168.1.255 scope global dynamic eth0\\\n"
            "3: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0\\\n")

    def test_own(self):
        r = "default via 192.168.1.1 dev eth0 \n"
        self.assertEqual(d.parse_network(r, self.ADDR % 24), ("192.168.1.60", ipaddress.ip_network("192.168.1.0/24")))
        self.assertEqual(d.parse_network(r, self.ADDR % 8)[1].num_addresses, 256)       # large networks are cut
        self.assertEqual(d.parse_network(r, self.ADDR % 28)[1].num_addresses, 16)
        self.assertIsNone(d.parse_network("", self.ADDR % 24))
        self.assertIsNone(d.limited("8.8.8.8", 24))


class Search(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(d, k) for k in ("onvif", "is_open", "talk", "own_network", "macs")}

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(d, k, v)

    def test_discover(self):
        ports = {("192.168.1.20", 80), ("192.168.1.20", 554), ("192.168.1.20", 8080), ("192.168.1.30", 554), ("192.168.1.30", 80), ("192.168.1.40", 554), ("192.168.1.50", 80)}
        asked = []

        def talk(ip, port, req, limit=0):
            asked.append(req)
            if port == 554:
                return "RTSP/1.0 200 OK\r\n\r\n" if ip != "192.168.1.40" else "SSH-2.0"
            return "HTTP/1.0 200 OK\r\nServer: x\r\n\r\n<title>AXIS</title>"
        d.onvif = lambda own, net: {"192.168.1.20": d.parse_probe(answer())}
        d.is_open, d.talk = lambda ip, p: (ip, p) in ports, talk
        r = d.discover(NET)
        self.assertEqual([(c["ip"], c["vendor"], c["onvif"]) for c in r["cameras"]], [("192.168.1.20", "INSTAR", True), ("192.168.1.30", "Axis", False)])
        self.assertEqual(r["cameras"][0]["urls"][0]["url"], "http://192.168.1.20/snap.cgi?chn=11")
        self.assertFalse([a for a in asked if "authorization" in a.lower() or "@" in a])      # never a login
        d.own_network = lambda: None
        self.assertFalse(d.discover()["ok"])

    def test_unknown_devices(self):
        web = {"192.168.1.25": "Server: nginx\r\n\r\n<title>Synology NAS</title>", "192.168.1.38": "Server: ShellyHTTP/1.0.0\r\n\r\n"}
        asked = []

        def talk(ip, port, req, limit=0):
            asked.append(req)
            if port != 554:
                return "HTTP/1.0 200 OK\r\n" + web[ip]
            if req.startswith("OPTIONS"):
                return "RTSP/1.0 200 OK\r\n\r\n"
            return "RTSP/1.0 %s\r\n\r\n" % ("401 Unauthorized" if ip == "192.168.1.77" or ip == "192.168.1.76" and "/Preview_01_main " in req else "404 Not Found")
        d.onvif, d.talk = lambda own, net: {}, talk
        d.is_open = lambda ip, p: p == 554 and ip in ("192.168.1.25", "192.168.1.38", "192.168.1.76", "192.168.1.77", "192.168.1.92") or p == 80 and ip in web
        d.macs = lambda: {"192.168.1.92": "8c:85:80:00:00:01"}
        c = {x["ip"][10:]: x for x in d.discover(NET)["cameras"]}
        self.assertEqual([u["url"] for u in c["38"]["urls"]], ["http://192.168.1.38/camera/0/snapshot", "rtsp://192.168.1.38:554/stream/0"])
        self.assertEqual((c["25"]["camera"], c["25"]["urls"]), (False, []))
        self.assertEqual((c["92"]["vendor"], c["92"]["guess"], c["92"]["urls"][0]["url"]), ("eufy", True, "rtsp://192.168.1.92:554/live0"))
        self.assertEqual([u["url"] for u in c["76"]["urls"]], ["rtsp://192.168.1.76:554/Preview_01_main"])      # knows this path
        self.assertEqual(c["77"]["urls"], [])                                                                   # 401 to everything tells nothing
        self.assertFalse([a for a in asked if "authorization" in a.lower() or "@" in a])

    def test_slow_device_is_limited(self):
        s = socket.create_server(("127.0.0.1", 0))

        def drip():
            c, _ = s.accept()
            try:
                while True:
                    c.sendall(b"x")
                    time.sleep(0.1)
            except OSError:
                pass
        threading.Thread(target=drip, daemon=True).start()
        t = time.time()
        d.talk("127.0.0.1", s.getsockname()[1], "GET / HTTP/1.0\r\n\r\n")
        self.assertLess(time.time() - t, d.TALK_S + 1)
        s.close()


if __name__ == "__main__":
    unittest.main()
