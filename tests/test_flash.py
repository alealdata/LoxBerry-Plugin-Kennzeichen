# -*- coding: utf-8 -*-
"""Headlight flash with drawn videos: car rolls in, two or three flashes, and everything that must not count."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
try:
    import numpy as np
    import flash
except ImportError:
    np = None

WHITE, ORANGE = (235, 240, 245), (20, 120, 240)


def video(light, fps=15, seconds=8, base=70, colour=WHITE, spot=False, grey=False, noise=3, roll=0.0, exposure=0, seed=1, size=2.2):
    """light(t) -> 0..1; spot: also a bright patch on the garage door"""
    r = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:flash.H, 0:flash.W]
    back = base + 25 * np.sin(xx / 9.0) + 15 * np.cos(yy / 7.0)
    back = np.stack([back, back + 4, back + 10], axis=2)
    for i in range(int(seconds * fps)):
        t = i / float(fps)
        x, on, img = 60 + roll * t, light(t), back.copy()
        img[26:40, int(x) - 9:int(x) + 9] = (60, 40, 30)
        lamps = sum(np.exp(-((xx - x - d) ** 2 + (yy - 33) ** 2) / (2 * size ** 2)) for d in (-6, 6))
        if spot:
            lamps = lamps + 0.35 * np.exp(-((xx - 80) ** 2 + (yy - 14) ** 2) / 60.0)
        img = img + on * lamps[:, :, None] * np.array(colour) * 1.4 - exposure * on
        img = np.clip(img + r.normal(0, noise, img.shape), 0, 255)
        if grey:
            img[:] = img.mean(axis=2)[:, :, None]
        yield 1000 + t, img.astype(np.uint8)


def pulses(times, last=0.3):
    return lambda t: 1.0 if any(a <= t < a + last for a in times) else 0.0


@unittest.skipIf(np is None, "numpy fehlt")
class FlashTest(unittest.TestCase):
    def hits(self, *a, **kw):
        f = flash.Flash()
        return [h for h in (f.feed(t, i) for t, i in video(*a, **kw)) if h]

    def test_flash(self):
        two = pulses([3, 3.6])
        for name, kw in {"Tag": {}, "Nacht": {"base": 25}, "hell": {"base": 140, "size": 2.8}, "grau": {"grey": True, "base": 30}, "rollt": {"roll": 1.5}, "Belichtung": {"exposure": 25},
                         "Fleck am Tor": {"spot": True}, "8 Bilder/s": {"fps": 8}, "25 Bilder/s": {"fps": 25}, "Rauschen": {"noise": 8}}.items():
            with self.subTest(name):
                h = self.hits(two, **kw)
                self.assertEqual([x["n"] for x in h], [2])
                self.assertEqual(h[0]["grey"], name == "grau")
        self.assertEqual([x["n"] for x in self.hits(pulses([3, 3.5, 4.0], 0.25))], [3])
        self.assertEqual([x["n"] for x in self.hits(pulses([3, 3.9], 0.6))], [2])          # slowly
        low = lambda t: 0.25 + 0.75 * two(t)  # noqa: E731                                    low beam is on already
        self.assertEqual(len(self.hits(low)), 1)

    def test_covered(self):
        """two thirds of the picture are blackened: colour and exposure are judged only by what can be seen"""
        seen = np.zeros((flash.H, flash.W), bool)
        seen[:, 40:] = True
        two = pulses([3, 3.6])

        def hits(light, mask=seen, **kw):
            f = flash.Flash(mask)
            return [h for h in (f.feed(t, np.where(mask[:, :, None], i, 0).astype(np.uint8)) for t, i in video(light, **kw)) if h]
        self.assertEqual([(x["n"], x["grey"]) for x in hits(two)], [(2, False)])
        self.assertEqual([x["n"] for x in hits(two, exposure=25)], [2])
        self.assertEqual(hits(two, colour=ORANGE), [])
        self.assertEqual(hits(two, mask=~seen), [])                                  # the lights are in the public area

    def test_weak(self):
        """a lamp that flickers by 30 is told as weak, once; a real flash right after it still counts"""
        r, yy, xx = np.random.default_rng(3), *np.mgrid[0:flash.H, 0:flash.W]
        lamp = np.exp(-((xx - 84) ** 2 + (yy - 5) ** 2) / 40.0)
        dim, two = pulses([1, 1.6, 6, 6.6]), pulses([4, 4.6])

        def run(real, lamps=()):
            f, out = flash.Flash(lamps=lamps), []
            for i in range(150):
                t = i / 15.0
                img = 60 + 38 * dim(t) * lamp + (150 * two(t) * np.exp(-((xx - 40) ** 2 + (yy - 35) ** 2) / 20.0) if real else 0) + r.normal(0, 2, (flash.H, flash.W))
                out.append(f.feed(1000 + t, np.repeat(np.clip(img, 0, 255)[:, :, None], 3, 2).astype(np.uint8)))
            return [x for x in out if x]
        self.assertTrue(run(False) and all(x["weak"] and x["pos"][0] > .8 for x in run(False)))
        self.assertEqual([round(x["pos"][0], 1) for x in run(True) if not x["weak"]], [.4])
        self.assertEqual(run(False, [[.88, .1]]), [])

    def test_own_ground(self):
        """the car flashes on the road: its light on the own ground does not count"""
        own = np.zeros((flash.H, flash.W), bool)
        own[:, 68:] = True                                                          # both lamps are left of it, their glow is not
        two = pulses([3, 3.6])

        def hits(mask):
            f = flash.Flash(None, mask)
            return [h for h in (f.feed(t, i) for t, i in video(two, size=4)) if h]
        self.assertEqual(hits(own), [])
        self.assertEqual([h["weak"] for h in hits(~own)], [False])
        f = flash.Flash(None, own, road=True)                                       # who leaves may close the door from the road
        self.assertEqual([(h["road"], h["weak"]) for h in (f.feed(t, i) for t, i in video(two, size=4)) if h], [(True, False)])
        f = flash.Flash(None, ~own, road=True)
        self.assertEqual([h["road"] for h in (f.feed(t, i) for t, i in video(two, size=4)) if h], [False])

    def test_passing(self):
        """headlights that drive past are no flash, however fast (seen on the road with the real camera, 2026-12-31)"""
        yy, xx = np.mgrid[0:flash.H, 0:flash.W]
        for speed in (10, 20, 30, 40, 60):
            for base in (25, 70):
                f, r, back = flash.Flash(), np.random.default_rng(speed), base + 25 * np.sin(xx / 9.0) + 15 * np.cos(yy / 7.0)
                out = []
                for k in range(90):
                    x = -20 + speed * (k / 11.4 - 2.5)
                    lamps = sum(np.exp(-((xx - x - d) ** 2 + (yy - 20) ** 2) / 6.5) for d in (-5, 5))
                    img = back[:, :, None] + (0, 4, 10) + lamps[:, :, None] * 300 + r.normal(0, 3, (flash.H, flash.W, 3))
                    out.append(f.feed(1000 + k / 11.4, np.clip(img, 0, 255).astype(np.uint8)))
                self.assertEqual([h for h in out if h], [], (speed, base))
        for low in (0.25, 0.4):                                                     # with the low beam on it still counts
            two = pulses([3, 3.6])
            self.assertEqual(len(self.hits(lambda t: low + (1 - low) * two(t), roll=2)), 1)

    def test_switch(self):
        """the camera changes from the grey night picture to colour at the first flash: nothing; long before it: counts"""
        two = pulses([3, 3.6])
        for at, n in ((3.2, 0), (0, 1)):
            f = flash.Flash()
            out = [f.feed(t, np.repeat(i.mean(axis=2).astype(np.uint8)[:, :, None], 3, 2) if t < 1000 + at else i) for t, i in video(two)]
            self.assertEqual(len([h for h in out if h]), n)

    def test_at_car(self):
        lit = [(9, (.86, .08, .134, .233)), (9.4, (.87, .09, .125, .25))]             # 2026-12-31: headlights round the corner light up the parked van
        self.assertFalse(flash.at_car(lit, 10, (.96, .23)))
        things = [(10, (.5, .4, .3, .3)), (10.4, (.5, .4, .3, .3)), (20.1, (.0, .0, .2, .2)), (20.2, (.0, .0, .2, .2))]
        self.assertTrue(flash.at_car(things, 20, (.6, .5)))
        self.assertFalse(flash.at_car(things, 20, (.1, .1)))                        # only the flash itself moved the picture there
        self.assertFalse(flash.at_car(things, 200, (.6, .5)))                       # long ago
        self.assertFalse(flash.at_car(things[1:], 20, (.6, .5)))

    def test_no_flash(self):
        blink = lambda t: 1.0 if t > 2 and (t % 0.7) < 0.35 else 0.0  # noqa: E731
        for name, (light, kw) in {
            "nichts": (lambda t: 0, {}), "Rauschen": (lambda t: 0, {"noise": 12}), "einmal": (pulses([3]), {}), "Licht geht an": (lambda t: float(t > 3), {}),
            "Blinker": (blink, {"colour": ORANGE}), "Blinker weiß": (blink, {}), "Blinker grau": (blink, {"grey": True}),
            "Aufsperren": (pulses([3, 3.7], 0.35), {"colour": ORANGE}), "Spurwechsel": (pulses([3, 3.7, 4.4], 0.35), {"colour": ORANGE}),
            "langsam": (pulses([2.5, 5], 1.5), {}), "fährt vorbei": (lambda t: 0.6, {"roll": 4}), "fährt mit Licht": (lambda t: 1, {"roll": -5})}.items():
            with self.subTest(name):
                self.assertEqual(self.hits(light, **kw), [])


class Video(unittest.TestCase):
    """a stream that hangs or ends is opened anew"""
    def test_again(self):
        import threading
        hang = threading.Event()
        self.addCleanup(hang.set)
        todo = [[1, 2, "hang"], [3, None], [4]]

        class Src:
            def __init__(self):
                if not todo:
                    raise OSError("weg")
                self.p = todo.pop(0)

            def next(self):
                x = self.p.pop(0) if self.p else "hang"
                if x == "hang":
                    hang.wait(20)
                return x if x != "hang" else None
        v = flash.Video(Src, stall=.2)
        flash.time.sleep, old = (lambda s: None), flash.time.sleep
        self.addCleanup(setattr, flash.time, "sleep", old)
        self.assertEqual([v.next(OSError) for _ in range(6)], [1, 2, None, 3, None, 4])
        self.assertEqual(v.again, 2)
        self.assertRaises(OSError, v.next, OSError)


if __name__ == "__main__":
    unittest.main()
