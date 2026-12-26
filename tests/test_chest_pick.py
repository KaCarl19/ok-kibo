"""箱子旁边哪里落得下脚、往哪边跑得开：石头顶、水、头顶盖着、首领圈、禁飞区、悬崖、墙。全部用小块假地形。"""
import math
import unittest
from types import SimpleNamespace

from src.kibo import chest_pick, egg_pick, no_go, side_way
from tests.test_exact_ground import SIDE, make, px

SCALE = SIDE / 8192
PEAK = lambda x, z: 100. if 0 < x < 1 and 0 < z < 1 else 80.        # 只有一平米的尖顶


def spot(x=0., z=0., height=100., closed=""):
    u, v = px(x, z)
    return SimpleNamespace(x=u, y=v, height=height, closed=closed)


def boss(x, z, metres):
    return px(x, z), metres / SCALE


def zone(x0, z0, x1, z1, margin=0.):
    return no_go.Zone({"polygon": [px(x0, z0), px(x1, z0), px(x1, z1), px(x0, z1)], "margin_m": margin}, SCALE)


class TreadTests(unittest.TestCase):
    def test_what_is_stepped_on_first_coming_down(self):
        """窄石柱不算地面，ground.surface 说的是柱子底下；从上面下来踩到的是柱子顶。"""
        ground = make(items=[(0, 0, 1, 1, 90, 157)])
        self.assertAlmostEqual(100, ground.surface(*px(.5, .5)), delta=.1)
        self.assertAlmostEqual(157, chest_pick.tread(ground, .5, .5, 161), delta=.1)
        self.assertAlmostEqual(100, chest_pick.tread(ground, .5, .5, 120), delta=.1, msg="从比柱子顶还低的地方下来，踩不到柱子顶")
        self.assertAlmostEqual(100, chest_pick.tread(ground, 50, 50, 161), delta=.1)

    def test_nothing_below_or_outside_the_map(self):
        ground = make()
        self.assertIsNone(chest_pick.tread(ground, 0, 0, 90))
        self.assertIsNone(chest_pick.tread(ground, 900, 0, 200))


class BesideTests(unittest.TestCase):
    def beside(self, ground, at=None, shut=(), bosses=(), near=()):
        """能落脚的，换回离箱子往东、往北几米。"""
        at = at or spot()
        x, z = ground.data.world(at.x, at.y)
        found = []
        for u, v, high in chest_pick.beside(ground, at, shut, bosses, near):
            east, north = ground.data.world(u, v)
            found.append((round(east - x, 2), round(north - z, 2), round(high, 1)))
        return found

    def test_open_ground_gives_every_side_at_arms_length(self):
        found = self.beside(make())
        self.assertEqual(8, len(found))
        for east, north, high in found:
            self.assertAlmostEqual(1.4, math.hypot(east, north), delta=.02)
            self.assertAlmostEqual(100, high, delta=.1)

    def test_a_top_too_small_to_stand_beside_it(self):
        self.assertEqual([], self.beside(make(height=PEAK), spot(.5, .5)))

    def test_a_ledge_only_gives_the_side_that_has_ground(self):
        found = self.beside(make(height=lambda x, z: 100. if x < 1 else 60.))
        self.assertTrue(found)
        self.assertTrue(all(east < 1 for east, _, _ in found), found)

    def test_a_rock_a_metre_away_is_not_under_the_feet(self):
        """平常连周围一格的石头也算到脚下；四边都这样、一处都没有的，才只看脚下那一格。本来就有落脚点的一处不多。"""
        rocks = [(x, z, x + 1, z + 1, 99, 102) for x, z in ((1, 1), (-2, 1), (1, -2), (-2, -2))]
        ground = make(items=rocks)
        self.assertTrue(self.beside(ground))
        self.assertEqual([], [*chest_pick._beside(ground, spot(), (), (), (), False)])
        some = make(items=rocks[:1])
        self.assertEqual(chest_pick._beside(some, spot(), (), (), (), False), chest_pick.beside(some, spot(), (), ()))

    def test_not_in_water(self):
        found = self.beside(make(height=lambda x, z: 90. if x > 1 else 100., water=100.), spot(0, 0, 100.))
        self.assertTrue(found)
        self.assertTrue(all(east < 1 for east, _, _ in found), found)

    def test_not_under_something(self):
        self.assertEqual([], self.beside(make(items=[(-10, -10, 10, 10, 103, 110)])))

    def test_not_in_a_boss_ring_or_a_closed_zone(self):
        self.assertEqual([], self.beside(make(), bosses=[boss(20, 0, 30)]))
        self.assertEqual([], self.beside(make(), shut=[zone(-5, -5, 5, 5)]))
        half = self.beside(make(), bosses=[boss(30, 0, 30)])
        self.assertTrue(half)
        self.assertTrue(all(east <= .01 for east, _, _ in half), half)

    def test_the_side_away_from_the_kibo_comes_first(self):
        found = self.beside(make(), near=[px(8, 0)])
        self.assertTrue(all(east < -.9 for east, _, _ in found[:3]), found)
        self.assertEqual(8, len(found), "别的那几边也留着，只是排在后面")
        self.assertEqual(self.beside(make()), self.beside(make(), near=[px(40, 0)]), "离得远的不管")

    def test_then_the_side_nearest_the_way_out(self):
        ground = make(height=lambda x, z: 100. if x < 6 and abs(z) < 6 or x < 0 and abs(z) < 2 + abs(x) else 60.)
        ways = chest_pick.ways(ground, spot(), (), ())
        self.assertTrue(ways)
        self.assertTrue(all(180 < way < 360 for way in ways), ways)
        self.assertLess(self.beside(ground)[0][0], -.9)

    def test_a_spot_with_room_to_stand_comes_before_one_inside_a_rock(self):
        """碰撞体比真石头胖，撞着的不删，排到后面。"""
        found = self.beside(make(items=[(4, -10, 8, 10, 95, 130)]), spot(1.6, 0))
        self.assertEqual(8, len(found))
        self.assertLess(found[0][0], .1)
        self.assertGreater(found[-1][0], 0)


class WayTests(unittest.TestCase):
    def ways(self, ground, at=None, shut=(), bosses=()):
        return chest_pick.ways(ground, at or spot(), shut, bosses)

    def test_open_ground_lets_you_run_anywhere(self):
        self.assertEqual([k * 22.5 for k in range(16)], sorted(self.ways(make())))

    def test_directions_are_the_same_as_the_camera(self):
        """0 度朝上（北），顺时针：东边是悬崖，就没有 90 度那一片。"""
        found = self.ways(make(height=lambda x, z: 100. if x < 10 else 60.))
        self.assertIn(270., found)
        self.assertNotIn(90., found)
        self.assertNotIn(45., found)

    def test_never_off_a_cliff(self):
        self.assertEqual((), self.ways(make(height=lambda x, z: 100. if math.hypot(x, z) < 12 else 80.)))

    def test_a_slope_is_fine_a_wall_is_not(self):
        self.assertEqual(16, len(self.ways(make(height=lambda x, z: 100. - .5 * abs(x)))))
        found = self.ways(make(items=[(14, -60, 18, 60, 95, 130)]))
        self.assertNotIn(90., found)
        self.assertIn(270., found)

    def test_never_towards_a_boss(self):
        """100902 离首领 61 米，圈 60 米：朝圈里去的一条都不给，离圈边不到 5 米的也不给。"""
        found = self.ways(make(), bosses=[boss(70, 0, 60)])
        self.assertTrue(found)
        for way in found:
            for step in range(2, 31):
                x, z = step * math.sin(math.radians(way)), step * math.cos(math.radians(way))
                self.assertGreater(math.dist((x, z), (70, 0)), 65, way)
        self.assertEqual((), self.ways(make(), bosses=[boss(61, 0, 60)]), "一开始就挨着圈")

    def test_never_within_five_metres_of_a_closed_zone(self):
        self.assertNotIn(90., self.ways(make(), shut=[zone(34, -50, 60, 50)]))
        self.assertIn(90., self.ways(make(), shut=[zone(36, -50, 60, 50)]))

    def test_the_wide_open_way_comes_first(self):
        """往后退隔几秒会横着挪：两边也是路的排前面，要过水的排最后。"""
        ground = make(height=lambda x, z: 100. if x < 3 or abs(z) < 2 else 80.)
        found = self.ways(ground)
        self.assertIn(90., found)
        self.assertTrue(180 < found[0] < 360, found)
        self.assertEqual(90., found[-1])
        wet = self.ways(make(height=lambda x, z: 99. if x > 10 else 100., water=99.5))
        self.assertEqual([22.5 * k for k in range(1, 8)], sorted(wet[-7:]))


class ClosedTests(unittest.TestCase):
    def test_why_a_spot_is_left_out(self):
        self.assertEqual("", chest_pick.closed(make(), spot(), (), ()))
        self.assertEqual("在首领的领地里", chest_pick.closed(make(), spot(), (), [boss(0, 0, 60)]))
        self.assertEqual("旁边没有落脚的地方", chest_pick.closed(make(height=PEAK), spot(.5, .5), (), ()))

    def test_with_a_way_in_from_the_side_only_bosses_and_zones_count(self):
        one = spot(height=50.)                          # 比地面低五十米：在地底下
        self.assertEqual(egg_pick.CAVED, chest_pick.closed(make(), one, (), ()))
        one.side = side_way.Side(90., 20., 0., 0., 0., 2.)
        self.assertEqual("", chest_pick.closed(make(), one, (), ()))
        self.assertIn("首领", chest_pick.closed(make(), one, (), [boss(0, 0, 60)]))
        self.assertIn("首领", chest_pick.closed(make(), one, (), [boss(70, 0, 55)]), "箱子在圈外，起点在圈里")

    def test_one_that_must_be_looked_at_first_stays_closed(self):
        self.assertEqual("像是裹在石头里，要先看过画面", chest_pick.closed(make(), spot(closed=chest_pick.WRAPPED), (), ()))
        self.assertEqual("", chest_pick.closed(make(), spot(closed="旁边没有落脚的地方"), (), ()), "别的缘故照现在的地形重算")

    def test_wrapped_in_a_rock(self):
        self.assertTrue(chest_pick.wrapped(make(items=[(-3, -3, 3, 3, 98, 106)]), spot()))
        self.assertFalse(chest_pick.wrapped(make(items=[(-3, -3, 3, 3, 98, 100)]), spot()))
        self.assertFalse(chest_pick.wrapped(make(items=[(-3, -3, 3, 3, 108, 112)]), spot()), "悬在头顶上的不算裹着")


if __name__ == "__main__":
    unittest.main()
