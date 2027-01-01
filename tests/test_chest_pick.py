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


class FeetTests(unittest.TestCase):
    """随包写着落脚点的那几处：排在前面，当场再查一遍；一处都用不了的回到原来那一套。"""

    def beside(self, ground, *feet, shut=(), bosses=(), near=(), at=None):
        """feet 是从箱子往东、往北、比箱底高几米。返回 (用的是不是随包的, 换回同样三个数)。"""
        one, plain = at or spot(), at or spot()
        old = chest_pick.beside(ground, SimpleNamespace(**vars(plain)), shut, bosses, near)
        one.feet = feet
        x, z = ground.data.world(one.x, one.y)
        got = chest_pick.beside(ground, one, shut, bosses, near)
        places = [(east - x, north - z, high - one.height) for east, north, high in ((*ground.data.world(u, v), high) for u, v, high in got)]
        return got != old, [tuple(round(float(value), 2) for value in place) for place in places]

    def test_they_come_first_in_the_order_given(self):
        """方向、先后照写的来，附近的刷新点、往哪边跑得开都不改它。"""
        feet = (0., 1.4, -.04), (-.87, -.5, .27)
        self.assertEqual((True, [*feet]), self.beside(make(), *feet))
        self.assertEqual((True, [*feet]), self.beside(make(), *feet, near=[px(0, 5)]))
        found = chest_pick.beside(make(), SimpleNamespace(**vars(spot()), feet=feet), (), ())
        self.assertLess(found[0][1], 4096., "北边在图的上头")

    def test_the_height_is_the_one_that_was_shipped(self):
        """开发机照真碰撞面算的，比这台电脑一米一格的准。"""
        self.assertEqual((True, [(1., 0., .9)]), self.beside(make(), (1., 0., .9)))
        self.assertEqual((True, [(1., 0., -.9)]), self.beside(make(), (1., 0., -.9)))

    def test_a_computer_that_disagrees_is_believed(self):
        """差到一米以上的当没有：游戏更新以后，不会照旧数往下跳。脚下什么都没有的也一样。"""
        for more in (1.2, -1.2):
            self.assertEqual((True, [(0., 1.4, 0.)]), self.beside(make(), (1., 0., more), (0., 1.4, 0.)))
        ground = make(height=lambda x, z: 100. if x < 1 else 60.)
        self.assertEqual((True, [(-1.4, 0., 0.)]), self.beside(ground, (1.4, 0., 0.), (-1.4, 0., 0.)))

    def test_only_the_square_under_the_feet_counts(self):
        """窄地方旁边一米就有石头、栏杆：连旁边一圈一起看，好好的也会说对不上。"""
        self.assertEqual((True, [(.6, .6, 0.)]), self.beside(make(items=[(1, 1, 2, 2, 99, 102)]), (.6, .6, 0.)))

    def test_never_in_water(self):
        """真碰撞面里没有水，算出来满分的四个方向其实全是水（100707）。"""
        ground = make(height=lambda x, z: 90. if x > 1 else 100., water=100.)
        self.assertEqual((True, [(-1.4, 0., 0.)]), self.beside(ground, (1.4, 0., 0.), (-1.4, 0., 0.)))

    def test_never_in_a_ring_or_under_something(self):
        for more in (dict(bosses=[boss(31, 0, 30)]), dict(shut=[zone(1, -5, 9, 5)])):
            self.assertEqual((True, [(-1.4, 0., 0.)]), self.beside(make(), (1.4, 0., 0.), (-1.4, 0., 0.), **more))
        self.assertEqual((True, [(-2.2, 0., 0.)]), self.beside(make(items=[(1, -4, 9, 4, 103, 110)]), (2.2, 0., 0.), (-2.2, 0., 0.)))

    def test_none_left_goes_back_to_the_old_way(self):
        for ground, feet in ((make(), ((1., 0., 3.),)), (make(height=lambda x, z: 90. if x > 1 else 100., water=100.), ((1.4, 0., 0.),))):
            used, found = self.beside(ground, *feet)
            self.assertFalse(used)
            self.assertTrue(found)

    def test_nothing_shipped_changes_nothing(self):
        for ground in (make(), make(height=lambda x, z: 100. if x < 1 else 60.), make(items=[(4, -10, 8, 10, 95, 130)])):
            self.assertFalse(self.beside(ground)[0])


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


class LookoutTests(unittest.TestCase):
    """旁边没有路跑的：传送走再飞回来，停在哪处半空看它（chest_pick.lookouts）。"""

    def at(self, ground, one=None, shut=(), bosses=()):
        """[(离箱子往东, 往北, 比它高)]。"""
        one = one or spot()
        x, z = ground.data.world(one.x, one.y)
        return [(*(a - b for a, b in zip(ground.data.world(u, v), (x, z))), high - one.height) for u, v, high in chest_pick.lookouts(ground, one, shut, bosses)]

    def test_near_enough_and_above_it(self):
        found = self.at(make())
        self.assertTrue(found)
        for east, north, up in found:
            self.assertTrue(24.9 <= math.hypot(east, north) <= 35.1, (east, north))
            self.assertGreaterEqual(up, 5.)
        self.assertAlmostEqual(30., math.hypot(*found[0][:2]), delta=.1)

    def test_on_a_peak_too(self):
        """站在尖顶上、四面都是崖，哪边都跑不开的：照样停得住。比它高，不是比那边的地高。"""
        ground = make(height=lambda x, z: 100. if math.hypot(x, z) < 4 else 40.)
        self.assertEqual((), chest_pick.ways(ground, spot(), (), ()))
        self.assertTrue(self.at(ground) and all(up >= 5. for *_, up in self.at(ground)))

    def test_nothing_around_and_nothing_overhead(self):
        """四周一圈的树、石头都在脚底下，头上一直到天都没有盖的；太高的山包旁边不去。"""
        trees = [(14, -60, 60, 60, 95, 112), (-60, 20, 60, 60, 160, 170), (-60, -60, 60, -20, 95, 190)]
        for east, north, up in self.at(make(items=trees)):
            self.assertLess(north, 20 - 5., "头顶盖着的")
            self.assertGreater(north, -20 + 5., "一百米高的崖")
            if east > 14 - 5.:
                self.assertGreaterEqual(up, 12. + 2.)

    def test_never_in_a_boss_ring_or_a_closed_zone(self):
        for more, far in ((dict(bosses=[boss(70, 0, 60)]), lambda east, north: math.dist((east, north), (70, 0)) - 60.), (dict(shut=[zone(10, -60, 60, 60)]), lambda east, north: 10. - east)):
            found = self.at(make(), **more)
            self.assertTrue(found)
            for east, north, _ in found:
                self.assertGreaterEqual(far(east, north), 4.9, (east, north))
        self.assertEqual([], self.at(make(), bosses=[boss(0, 0, 60)]))

    def test_the_ones_that_can_see_it_come_first(self):
        """中间有石头挡着的排后面。从旁边进去的只要看得见的：一处都没有，就是在里面。"""
        wall = make(items=[(8, -30, 12, 30, 95, 106)])
        found = self.at(wall)
        self.assertEqual((True, True), (found[0][0] < 8., found[-1][0] > 12.))
        cave = [(-15, -15, 15, 15, 104, 110), (-15, -15, 15, -5, 95, 110), (-15, 5, 15, 15, 95, 110), (-15, -15, -5, 15, 95, 110)]
        for walls, seen in ((cave, True), ([*cave, (13, -15, 15, 15, 95, 110)], False)):           # 东边开着口；口也堵上
            one = spot()
            self.assertTrue(self.at(make(items=walls), one))
            one.side = side_way.Side(90., 20., 0., 0., 0., 2.)
            found = self.at(make(items=walls), one)
            self.assertEqual(seen, bool(found))
            self.assertTrue(all(east > 20. for east, *_ in found))

    def test_not_past_the_edge(self):
        """出了能飞的边界的那几处不要：一起飞就被挡回来。"""
        ground = make()
        for allowed, some in ((lambda a, b: a[0] > 0. and ground.data.world(*a)[0] < 0., True), (lambda a, b: False, False)):
            found = chest_pick.lookouts(ground, spot(), (), (), allowed)
            self.assertEqual(some, bool(found))
            self.assertTrue(all(ground.data.world(*at[:2])[0] < 0. for at in found))

    def test_seeing_it_from_where_you_really_are(self):
        """停得比挑好的高，洞口的上沿就把箱子挡住了：同一处，低的看得见，高的看不见。"""
        ground = make(items=[(-15, -15, 15, 15, 104, 110), (-15, -15, -5, 15, 95, 110)])
        x, z = ground.data.world(spot().x, spot().y)
        out = ground.data.pixel(x + 30., z)
        self.assertEqual((True, False), tuple(chest_pick.sees(ground, spot(), out, high) for high in (105., 135.)))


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
