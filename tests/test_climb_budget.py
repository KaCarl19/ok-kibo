"""同一处一共最多升多少（climb_budget）：撞上山体、推算的高度被一回回改低，也不能一直升到高度上限（用户反馈 2026-12-24）。"""
import math
import unittest
from unittest.mock import Mock

from src.kibo.climb_budget import APART_M, BLIND_MOST_M, MOST_M, SPARE_M, ClimbBudget
from src.kibo.flight_motion import FIXED, HANG
from src.kibo.flight_rates import FlightRates, Hold, HoldWatch
from src.kibo.route import FlightHeight, Navigator, Route, Waypoint
from src.kibo.route_sim import SimWorld
from tests import test_exact_follow as fly
from tests.test_exact_ground import make, px


def hold(metres, **more):
    return Hold(metres, False, 1024, **more)


class BudgetTest(unittest.TestCase):
    def setUp(self):
        self.budget = ClimbBudget()

    def test_no_limit_until_it_starts(self):
        self.budget.add(hold(500.))
        self.assertEqual(math.inf, self.budget.left((0., 0.)))
        self.budget.begin((0., 0.), 1., 0.)
        self.assertEqual(MOST_M, self.budget.left((0., 0.)), "开头以前正常爬的山不算")

    def test_same_place_shares_one_allowance(self):
        for x in (0., 10., 29.):
            self.budget.begin((x, 0.), 1., 0.)
            self.budget.add(hold(20.))
        self.assertEqual(MOST_M - 60., self.budget.left((29., 0.)))
        self.budget.add(hold(-15.))
        self.assertEqual(15., self.budget.left((29., 0.)))

    def test_leaving_forgets_it(self):
        self.budget.begin((0., 0.), .5, 0.)
        self.budget.add(hold(60.))
        self.budget.rounded = True
        self.assertEqual(0., self.budget.left((APART_M, 0.)))                 # 底图像素，一个 0.5 米：才 15 米
        self.assertEqual(math.inf, self.budget.left((2 * APART_M, 0.)))
        self.assertEqual(math.inf, self.budget.left((0., 0.)), "中间翻过的山不能算在这一处")
        self.assertFalse(self.budget.rounded)

    def test_a_real_cliff_gets_what_it_needs(self):
        self.budget.begin((0., 0.), 1., 100.)
        self.assertEqual(100. + SPARE_M, self.budget.left((0., 0.)))
        self.budget.begin((0., 0.), 1., 400.)                 # 账本被改低以后，看着又差了很多：不算
        self.assertEqual(100. + SPARE_M, self.budget.left((0., 0.)))

    def test_a_real_measurement_afterwards_makes_up_the_difference(self):
        """顶住时推算偏高三十米，以为不用升多少；过一会儿真量出来还差 50 米：补够，已经升的照记着。"""
        self.budget.measured((0., 0.), 400.)
        self.assertEqual(math.inf, self.budget.left((0., 0.)), "没开过头的，量不量都一样")
        self.budget.begin((0., 0.), 1., 0.)
        self.budget.add(hold(40.))
        self.budget.measured((0., 0.), 50.)
        self.assertEqual(50. + SPARE_M, self.budget.left((0., 0.)))
        self.budget.measured((0., 0.), 0.)
        self.assertEqual(50. + SPARE_M, self.budget.left((0., 0.)))

    def test_not_knowing_how_high_it_is_gets_a_bit_more(self):
        self.budget.begin((0., 0.), 1.)
        self.assertEqual(BLIND_MOST_M, self.budget.left((0., 0.)))


class WentTest(unittest.TestCase):
    """只算真动了的那一截。"""

    def press(self, direction, seconds, still=lambda t: None, reading=1024, moved=True):
        rates = FlightRates()
        rates.level, rates.kind = 10., HANG
        watch, t = HoldWatch(rates, direction, False), 0.
        while t < seconds and not watch.sample(reading, t, still(t), moved):
            t += .1
        return watch.finish(t)

    def test_a_press_that_did_nothing(self):
        got, budget = self.press(1, 3., reading=0), ClimbBudget()
        self.assertTrue(got.idle)
        budget.begin((0., 0.), 1., 0.)
        budget.add(got)
        self.assertEqual(MOST_M, budget.left((0., 0.)))

    def test_pushing_against_a_roof(self):
        got = self.press(1, 5., still=lambda t: max(0., t - 2.75))             # 两秒时顶到，镜头又过大半秒才停稳
        self.assertTrue(got.blocked)
        self.assertAlmostEqual(20., got.went, delta=1.5)
        self.assertGreater(got.metres, got.went + 7.)

    def test_standing_on_the_ground_all_along(self):
        got = self.press(-1, 5., still=lambda t: t, moved=False)
        self.assertTrue(got.blocked)
        self.assertAlmostEqual(0., got.went, delta=.5)

    def test_a_free_press_counts_in_full(self):
        got = self.press(1, 2.)
        self.assertEqual(got.metres, got.went)


class ExactLiftTest(unittest.TestCase):
    """贴着真实地形飞，在一处反复顶住。"""
    nav, wire = fly.ResetTest.nav, staticmethod(fly.ResetTest.wire)

    def start(self, ground, kind=HANG, height=120.):
        self.ground = ground
        self.navigator, self.world = self.nav(ground)
        rates = self.navigator.flight_rates
        rates.level, rates.kind, self.world.kind = self.world.speed, kind, kind
        self.book = self.navigator._exact_book()
        self.world.z = self.world.eye[0] = height
        self.book.anchor(height, sigma=2.)
        self.navigator.reverse, self.navigator.owner_actions, self.navigator.owner_index, self.logs = Mock(), (), 0, []
        self.navigator.log = self.logs.append

    def bump(self, x, waypoint=0, low=None):
        """在 x 处顶住一次。low：账本被改低到多高。"""
        nav = self.navigator
        if low is not None:
            self.book.anchor(low, sigma=2.)
        nav.remaining_index = waypoint
        nav._exact_lift(*px(x, 0), self.ground.scale, self.ground)

    def test_book_pulled_down_every_time_and_other_waypoints(self):
        """每撞一次账本就低一回，换个航点次数又清零：按键真升的加起来也不超过 60 米，然后退开绕一次，再顶住就放弃这一段。"""
        for kind in (HANG, FIXED):
            with self.subTest(kind=kind):
                self.start(make(), kind)
                self.navigator._exact_front = lambda *_: 135.
                for turn in range(12):
                    self.bump(0., waypoint=turn // 3, low=120.)
                    if self.navigator._exact_quit:
                        break
                self.assertLess(self.world.z - 120., MOST_M + 2.)
                self.assertGreater(self.world.z - 120., MOST_M - 20.)
                self.assertTrue(self.navigator._exact_quit)
                self.assertEqual(1, sum("退开从旁边绕" in line and "够多" in line for line in self.logs))

    def test_bumped_once_then_a_long_climb_far_away(self):
        """撞过一次，飞开两百米，前面要停下来连着升一百米：照样升得完，不算被困。"""
        self.start(make(height=lambda x, z: 215. if x > 90 else 100.), height=112.)
        nav = self.navigator
        self.bump(-120.)
        self.book.anchor(self.world.z, sigma=1.)
        self.world.x, self.world.y = px(82, 0)
        nav.exact_target, nav._exact_course = px(200, 0), 90.
        for _ in range(12):
            nav._exact_step(*px(82, 0), self.ground.scale, self.ground)
            self.world.x, self.world.y = px(82, 0)            # 就停在崖前面
            self.world.motion.stop()
        self.assertGreater(self.world.z, 215.)
        self.assertFalse(nav._exact_quit)

    def test_a_real_cliff_is_still_climbed(self):
        """前面真有一百米的崖：账本是准的，照样升得过去。"""
        self.start(make(height=lambda x, z: 210. if x > 20 else 100.), height=115.)
        self.navigator.exact_target, self.navigator._exact_course = px(100, 0), 90.
        for turn in range(9):
            self.bump(12., waypoint=turn // 2)
        self.assertGreater(self.world.z, 210.)

    def test_a_low_book_does_not_stop_it_from_climbing(self):
        """账本说自己很高，却真撞上了：多半是账本偏高、人其实很低，正需要升。"""
        self.start(make(), height=130.)
        was = self.world.z
        self.bump(0.)
        self.assertGreater(self.world.z - was, 5.)

    def test_planned_climbs_count_too(self):
        """刚顶住过、账本被改低了，接着飞的时候又说「还差几十米，停下原地升」：算在同一份里。"""
        self.start(make(height=lambda x, z: 100. + max(0., x)))
        nav = self.navigator
        self.bump(0.)
        nav.climb_budget.add(hold(MOST_M + 40.))
        was = self.world.z
        self.book.anchor(60., sigma=2.)
        nav.exact_target, nav._exact_course = px(100, 0), 90.
        self.world.x, self.world.y = px(0, 0)
        nav._exact_step(*px(0, 0), self.ground.scale, self.ground)
        self.assertLess(self.world.z - was, 3.)
        self.assertEqual(1, self.navigator.reverse.call_count)

    def test_eggs_nearby_show_it_is_lower_than_thought(self):
        """推算偏高三十米撞上崖：蛋图标量出真的高度以后，照样升得过去。"""
        self.start(make(height=lambda x, z: 175. if x > 20 else 100.), height=108.)
        nav, spot = self.navigator, px(12., 0.)
        nav.exact_target, nav._exact_course = px(100, 0), 90.
        self.book.anchor(138., sigma=6.)
        self.bump(12.)
        nav.climb_budget.add(hold(MOST_M + 20.))
        self.assertLess(nav.climb_budget.left(spot), 0.)
        nav.nest_height = lambda *_: (self.world.z, 1.)
        nav._exact_nest(*spot, self.ground.scale)
        self.assertGreater(nav.climb_budget.left(spot), 175. - self.world.z)

    def test_mounting_again_at_the_foot_is_a_measurement_too(self):
        """顶崖时升过一截、被甩下来掉回崖脚，原地重新骑上：脚下的地面定准了高度，照它重算还要升多少。"""
        self.start(make(height=lambda x, z: 155. if x > 20 else 100.), height=115.)
        nav, spot = self.navigator, px(12., 0.)
        nav.exact_target, nav._exact_course = px(100, 0), 90.
        self.bump(12.)
        nav.climb_budget.add(hold(MOST_M))
        self.assertLess(nav.climb_budget.left(spot), 30.)
        nav._exact_anchor(self.ground, *spot)
        self.assertGreater(nav.climb_budget.left(spot), 55. + SPARE_M - 1.)

    def test_blind_glide_asks_too(self):
        """丢了定位，前面不够高，这一处又升够了：不升，也不许往前滑。"""
        self.start(make(height=lambda x, z: 100. + 25. * min(1., max(0., (x + 4) / 8.))), height=110.)
        nav = self.navigator
        nav._owner_xy, nav._exact_course, nav.owner_scale = px(-25, 0), 90., self.ground.scale
        nav.climb_budget.begin(px(-25, 0), self.ground.scale, 0.)
        nav.climb_budget.add(hold(MOST_M))
        before = self.world.taps
        self.assertIs(False, nav._exact_blind())
        self.assertEqual(before, self.world.taps)
        nav.climb_budget.clear()
        self.assertIs(True, nav._exact_blind())
        self.assertGreater(self.world.taps, before)

    def test_only_a_teleport_clears_it(self):
        self.start(make())
        nav, line = self.navigator, fly.route((0, 0), (100, 0))
        nav._point = lambda *_: False
        for teleported, left in ((False, 0.), (True, math.inf)):
            nav.climb_budget.begin((0., 0.), 1., 0.)
            nav.climb_budget.add(hold(MOST_M))
            nav.walk(line, teleported=teleported)
            self.assertEqual(left, nav.climb_budget.left((0., 0.)))


class OldFlightTest(unittest.TestCase):
    """没有真实地形。"""

    def nav(self, world, **more):
        self.risen = 0.

        def climb(seconds):
            self.risen += seconds * 8. * (1.5 if world.holding else 1.)
            world.sleep(seconds)
        nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep, lambda: world.time, Mock(),
                        flight=FlightHeight(target=50, height=50), climb=climb, descend=world.sleep, reverse=world.sleep, **more)
        nav.forward_held = lambda: world.holding
        return nav

    def test_a_cliff_ahead_does_not_raise_it_for_ever(self):
        """顶在崖前走不了，「前方地形升层」每 8 秒来一次，画面测高又一回回说还很低：升到 80 米就停。"""
        world = SimWorld(obstacle=lambda _: True)
        world.mounted = True
        nav = self.nav(world)
        nav.lookahead = lambda _: Mock(green_profile=lambda *a: (float("inf"), 5, 0), green_rise=lambda *a: (float("inf"), 5), point=lambda *a: (0, False))
        nav._height_trusted = lambda: False

        def visit(_):
            nav.flight.height = 50.
            return world.time > 120
        try:
            nav.walk(Route("测试", "模拟", [Waypoint(0, -80), Waypoint(0, -600)]), visit=visit, teleported=True)
        except RuntimeError:
            pass
        self.assertGreater(self.risen, 60.)
        self.assertLess(self.risen, BLIND_MOST_M + 2.)

    def test_replay_wall_lift_gives_way_to_the_side(self):
        world = SimWorld()
        world.mounted = True
        nav = self.nav(world)
        nav.owner_replay, nav.owner_scale, nav.last_route_position = True, 1., ("模拟", 0., 0.)
        lifted = []
        for waypoint in range(8):
            nav.remaining_index = waypoint
            lifted.append(nav._owner_wall_lift(1., xy=(0., 0.)))
        self.assertTrue(lifted[0])
        self.assertFalse(lifted[-1])
        self.assertLess(self.risen, BLIND_MOST_M + 2.)


if __name__ == "__main__":
    unittest.main()
