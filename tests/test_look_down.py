"""镜头压到最低往下看：画面上的位置换成偏几米，和实机转圈量到的对得上。"""
import math
import unittest

from src.kibo.look_down import offset, project

# 2026-12-22 弗利斯：悬在一个蛋巢上方，每个高度转一圈（0、90、180、270 度），蛋图标在 1920×1080 画面上的位置
RINGS = {21.5: ((955, 806), (948, 828), (968, 833), (972, 812)), 17.5: ((947, 797), (950, 822), (974, 818), (968, 793)),
         14.5: ((943, 792), (952, 819), (978, 808), (965, 782)), 10.5: ((936, 778), (961, 804), (984, 778), (956, 755))}


class LookDownTests(unittest.TestCase):
    def test_there_and_back(self):
        for below in (3., 8., 20.):
            for right, ahead in ((0., 0.), (1.5, -.7), (-2., 3.)):
                self.assertAlmostEqual(0., math.dist((right, ahead), offset(*project(right, ahead, below), below)), places=9)

    def test_turning_round_does_not_move_the_egg(self):
        """悬着不动转一圈，算出来的蛋应该一直在同一个地方：换回同一个方向看，差不到 0.15 米。"""
        for below, ring in RINGS.items():
            spots = []
            for quarter, (x, y) in enumerate(ring):
                right, ahead = offset((x - 960) / 1080, (y - 540) / 1080, below)
                a = math.radians(90 * quarter)
                spots.append((right * math.cos(a) + ahead * math.sin(a), ahead * math.cos(a) - right * math.sin(a)))
            middle = tuple(sum(v) / 4 for v in zip(*spots))
            self.assertLess(max(math.dist(spot, middle) for spot in spots), .15, (below, spots))
            self.assertLess(math.hypot(*middle), .45)

    def test_straight_below_is_in_the_lower_half(self):
        u, v = project(0., 0., 12.)
        self.assertEqual(0., u)
        self.assertTrue(.1 < v < .3)


if __name__ == "__main__":
    unittest.main()
