"""小地图边上只有方向的，拿官方刷新点去对。刷新点是造的；真数据的那一条，没有数据包时跳过。"""
import math
import random
import unittest
from types import SimpleNamespace as NS

import numpy as np

from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import bearing, snap
from src.kibo.snap import ICON_PX, Table

REGION = "xysg"
S = METERS_PER_PIXEL[REGION]


def table(*spots, expect=()):
    """spots 每处 (东, 南)，离 (4000, 4000) 几米。编号从 1 起。"""
    rows = [{"id": n, "x": 4000 + e / S, "y": 4000 + s / S, "ground": 0., "site": "群落", "expect": (expect or [1e-3] * len(spots))[n - 1], "kibo": [["某只", 1.]],
             "stand": [[4000 + e / S, 4000 + s / S, 0.]]} for n, (e, s) in enumerate(spots, 1)]
    return Table(rows, S, "1")


def look(here, there, metres=None, off=0.):
    """人在 here、它在 there（离 (4000, 4000) 几米），小地图上量出来的那一眼：带着认图标的固定偏差。"""
    way = math.atan2(there[0] - here[0], here[1] - there[1]) + math.radians(off)
    way = math.atan2(math.sin(way) * bearing.RIM_PX + ICON_PX[0], math.cos(way) * bearing.RIM_PX - ICON_PX[1])
    return (4000 + here[0] / S, 4000 + here[1] / S, way, *(() if metres is None else (metres,)))


class Pointing(unittest.TestCase):
    def test_the_offset_is_taken_out(self):
        for degrees in range(0, 360, 15):
            way = math.radians(degrees)
            there = 200 * math.sin(way), -200 * math.cos(way)
            got = bearing.true_way(look((0, 0), there)[2])
            self.assertLess(math.degrees(abs(math.remainder(got - way, 2 * math.pi))), .15, degrees)

    def test_one_look_picks_the_point_on_the_line(self):
        t = table((200, 0), (200, 30), (-150, 0), (0, 260))
        got = bearing.guess(REGION, [look((0, 0), (200, 0))], 300., t)
        self.assertEqual((1, True, 12.), (got.best[0], got.sure, got.radius))
        self.assertAlmostEqual(4000 + 200 / S, got.best[1], 3)

    def test_two_on_one_line_need_a_second_look(self):
        """一前一后两处都在这个方向上：先说不准，换个地方再看一眼就分得清。"""
        t = table((120, 0), (280, 0))
        got = bearing.guess(REGION, [look((0, 0), (280, 0))], 300., t)
        self.assertFalse(got.sure)
        self.assertGreater(got.radius, 50.)
        got = bearing.guess(REGION, [look((0, 0), (280, 0)), look((0, 40), (280, 0))], 300., t)
        self.assertEqual((2, True), (got.best[0], got.sure))

    def test_metres_on_the_marker_settle_it_at_once(self):
        t = table((120, 0), (280, 0))
        self.assertEqual((2, True), (lambda g: (g.best[0], g.sure))(bearing.guess(REGION, [look((0, 0), (280, 0), 283)], 300., t)))
        self.assertEqual((1, True), (lambda g: (g.best[0], g.sure))(bearing.guess(REGION, [look((0, 0), (120, 0), 131)], 300., t)))        # 高低差五十来米

    def test_out_of_range_or_too_near_is_not_it(self):
        t = table((280, 0), (20, 0))
        self.assertEqual((), bearing.guess(REGION, [look((0, 0), (280, 0))], 100., t).spots)
        self.assertEqual(1, bearing.guess(REGION, [look((0, 0), (280, 0))], 300., t).best[0])

    def test_one_wrong_look_does_not_rule_it_out(self):
        t = table((200, 0), (0, 200), (-200, 0))
        looks = [look((0, k * 10), (200, 0)) for k in range(4)] + [look((0, 40), (200, 0), off=70)]
        self.assertEqual((1, True), (lambda g: (g.best[0], g.sure))(bearing.guess(REGION, looks, 300., t)))

    def test_nothing_registered_there(self):
        self.assertEqual(bearing.Guess(), bearing.guess(REGION, [look((0, 0), (200, 0))], 300., table((0, 200), (-200, 0))))
        self.assertEqual(bearing.Guess(), bearing.guess(REGION, [], 300., table((200, 0))))
        self.assertEqual((None, False), (bearing.Guess().best, bearing.Guess().sure))

    def test_likely_points_win_a_tie(self):
        t = table((120, 0), (200, 0), expect=(1e-4, 1e-2))
        self.assertEqual(2, bearing.guess(REGION, [look((0, 0), (200, 0))], 300., t).best[0])

    def test_was_it_this_one(self):
        """近处看准了一只，回头看以前那条只有方向的是不是它。"""
        looks, spot = [look((0, k * 20), (200, 0)) for k in range(5)], (4000 + 200 / S, 4000.)
        self.assertEqual(1., bearing.points_at(looks, spot, S, 300.))
        self.assertEqual(0., bearing.points_at(looks, (4000 + 150 / S, 4000 + 120 / S), S, 300.))
        self.assertEqual(0., bearing.points_at(looks, spot, S, 100.), "那么远扫不到")
        self.assertEqual(0., bearing.points_at([], spot, S, 300.))


class RealPoints(unittest.TestCase):
    def test_flying_eighty_metres_is_enough(self):
        """真的刷新点、造的方向（差半度，一成差三度）：范围 300 米，边飞边看 80 米，九成以上认得出是哪一处；说有把握的，错不到百分之二。"""
        rng = random.Random(5)
        for region in ("xysg", "fls"):
            t = snap.table_for(region)
            if t is None:
                self.skipTest("本机没有刷新点资料")
            scale, right, sure, wrong = t.scale, 0, 0, 0
            for _ in range(120):
                k = rng.randrange(len(t.ids))
                far, side, course = rng.uniform(80, 290), rng.uniform(0, 2 * math.pi), rng.uniform(0, 2 * math.pi)
                x, y, looks = t.x[k] + far * math.cos(side) / scale, t.y[k] + far * math.sin(side) / scale, []
                for gone in range(0, 81, 10):
                    u, v = x + gone * math.cos(course) / scale, y + gone * math.sin(course) / scale
                    if 45 < math.hypot(t.x[k] - u, t.y[k] - v) * scale <= 300:
                        way = math.atan2(t.x[k] - u, v - t.y[k]) + math.radians(rng.gauss(0, 3 if rng.random() < .1 else .5))
                        looks.append((u, v, math.atan2(math.sin(way) * bearing.RIM_PX + ICON_PX[0], math.cos(way) * bearing.RIM_PX - ICON_PX[1])))
                got = bearing.guess(region, looks, 300., t)
                hit = got.best is not None and got.best[0] == t.ids[k]
                right, sure, wrong = right + hit, sure + got.sure, wrong + (got.sure and not hit)
            with self.subTest(region):
                self.assertGreater(right, 108)
                self.assertGreater(sure, 96)
                self.assertLessEqual(wrong, 2)


if __name__ == "__main__":
    unittest.main()
