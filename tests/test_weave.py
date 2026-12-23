"""前方找低处穿过去（weave）。"""
import math
import unittest

import numpy as np

from src.kibo.weave import HALF, weave
from tests.test_exact_ground import make, px

RISE, REACT = .58, 5.


class WeaveTest(unittest.TestCase):
    def way(self, ground, *line, z=115.5, **more):
        out = weave(ground, [px(*p) for p in line], z, RISE, REACT, **more)
        return None if out is None else [ground.data.world(*p) for p in out]

    def highest(self, ground, way):
        """照这条线飞，途中哪里最高。"""
        points = [px(*p) for p in way]
        return float(np.nanmax(ground.ahead(points, 200.).need))

    def test_nothing_to_do_on_flat_ground(self):
        self.assertIsNone(self.way(make(), (-100, 0), (100, 0)))

    def test_goes_round_a_tall_rock_instead_of_over_it(self):
        ground = make(items=[(-6, -6, 6, 6, 100, 190)])
        way = self.way(ground, (-70, 0), (100, 0))
        self.assertLess(self.highest(ground, way), 116)
        self.assertEqual((-70, 0), tuple(round(v) for v in way[0]))
        self.assertEqual((100, 0), tuple(round(v) for v in way[-1]))
        self.assertLessEqual(max(abs(z) for _, z in way), 20)              # 偏得刚好够，不绕远

    def test_turns_early_and_gently(self):
        """2026-12-22 模拟：拖到跟前才偏，坐骑来不及转，只好停下来爬。"""
        ground = make(items=[(-6, -6, 6, 6, 100, 190)])
        way = self.way(ground, (-70, 0), (100, 0))
        first = [p for p in way if p[0] < -45]
        self.assertGreater(max(abs(z) for _, z in first), 3)
        for (ax, az), (bx, bz) in zip(way, way[1:]):
            self.assertLessEqual(abs(bz - az), .75 * max(1., bx - ax))

    def test_threads_between_rocks(self):
        ground = make(items=[(-6, -40, 6, -12, 100, 190), (-6, 12, 6, 40, 100, 190), (54, -10, 66, 10, 100, 190)])
        way = self.way(ground, (-25, 0), (150, 0))
        self.assertLess(self.highest(ground, way), 116)

    def test_low_things_are_simply_flown_over(self):
        """只高出两米的东西不值得绕。"""
        ground = make(items=[(-6, -40, 6, 40, 100, 104)])
        way = self.way(ground, (-70, 0), (100, 0))
        self.assertTrue(way is None or max(abs(z) for _, z in way) < 3)

    def test_long_wall_is_climbed_not_circled(self):
        ground = make(items=[(-6, -200, 6, 200, 100, 150)])
        way = self.way(ground, (-70, 0), (100, 0))
        self.assertTrue(way is None or max(abs(z) for _, z in way) < 6)

    def test_prefers_the_valley_beside_the_ridge(self):
        """直飞也够高，但旁边低二十米：往低处偏一点。"""
        ground = make(height=lambda x, z: 100 + 20 * math.exp(-(z / 9) ** 2))
        way = self.way(ground, (-100, 0), (150, 0), z=136.)
        self.assertGreater(max(abs(z) for _, z in way), 8)

    def test_forbidden_ground_is_avoided(self):
        ground = make(items=[(-6, -6, 6, 6, 100, 190)])
        north = lambda a, b: ground.data.world(*b)[1] > -1e-6
        self.assertGreater(max(z for _, z in self.way(ground, (-70, 0), (100, 0), allowed=north)), 8)
        south = lambda a, b: ground.data.world(*b)[1] < 1e-6
        self.assertLess(min(z for _, z in self.way(ground, (-70, 0), (100, 0), allowed=south)), -8)
        self.assertIsNone(self.way(ground, (-70, 0), (100, 0), allowed=lambda a, b: False))

    def test_keeps_the_side_it_chose(self):
        ground = make(items=[(-6, -6, 6, 6, 100, 190)])
        for side in (1, -1):
            last = [px(-70, 0), px(-40, side * 8), px(-5, side * 13), px(40, side * 6)]
            way = self.way(ground, (-68, side * .5), (100, 0), last=last)
            self.assertGreater(side * max((z for _, z in way), key=abs), 8)

    def test_ends_near_the_last_waypoint(self):
        ground = make(items=[(0, -6, 12, 6, 100, 190)])
        way = self.way(ground, (-60, 0), (24, 0))
        self.assertLessEqual(math.dist(way[-1], (24, 0)), 9)

    def test_odd_input(self):
        ground = make()
        self.assertIsNone(self.way(ground, (0, 0), (0, 0)))
        self.assertIsNone(self.way(ground, (0, 0), (5, 0)))
        self.assertIsNone(self.way(ground, (0, 0), (100, 0), z=None))
        self.assertIsNone(self.way(ground, (0, 0), (100, 0), z=math.nan))
        self.assertIsNone(self.way(ground, (-390, 0), (-300, 0)))          # 图边没有数据也不出错


if __name__ == "__main__":
    unittest.main()
