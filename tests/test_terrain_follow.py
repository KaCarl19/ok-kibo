"""高度控制（terrain_follow）：决定什么时候升、什么时候降。含一段用真实升降规律的模拟飞行。"""
import math
import unittest

import numpy as np

from src.kibo.exact_ground import LOW_M, Ahead
from src.kibo.flight_motion import FIXED, HANG, Motion
from src.kibo.flight_rates import FlightRates
from src.kibo.terrain_follow import Move, keep_going, plan

LEVEL = 10.24


def rates(pitch=14.2, kind=HANG, level=LEVEL):
    r = FlightRates()
    r.kind, r.level, r.pitch = kind, level, pitch
    return r


def road(need, length=90., step=2., margin=15. - LOW_M):
    """margin：净空里可以暂时少掉的那部分（平时净空 15 米，再低于 LOW_M 就危险）。"""
    s = np.arange(0., length + 1, step)
    n = np.array([need(v) for v in s], float)
    return Ahead(s, n, n - 15, floor=n - margin)


class PlanTest(unittest.TestCase):
    def test_nothing_to_do_when_the_height_is_right(self):
        self.assertIsNone(plan(road(lambda s: 115.), 117., rates()))
        self.assertIsNone(plan(road(lambda s: 115.), 114., rates()))

    def test_climbs_a_gentle_slope_while_flying(self):
        move = plan(road(lambda s: 115. + .3 * s), 113., rates())
        self.assertIsNotNone(move); self.assertEqual(1, move.direction); self.assertFalse(move.hover)
        self.assertLessEqual(move.seconds, 1.2)

    def test_waits_until_a_far_hill_needs_it(self):
        # 80 米外才高 20 米：现在不必升
        self.assertIsNone(plan(road(lambda s: 115. if s < 80 else 135.), 116., rates()))

    def test_stops_and_climbs_when_a_cliff_is_too_close(self):
        move = plan(road(lambda s: 115. if s < 14 else 175.), 116., rates())
        self.assertTrue(move.hover); self.assertEqual(1, move.direction)
        # 升完之后边飞边升要够得着：不必一次升满 59 米，但也不能差太多
        self.assertGreater(move.seconds * 10.24, 40); self.assertLess(move.seconds * 10.24, 66)

    def test_a_little_less_clearance_for_a_moment_is_no_reason_to_stop(self):
        """实飞 20261222_103841：身边的崖壁挤进净空范围，差 6 到 8 米就停下来原地升，二十分钟停了七十多次。
        离撞上还远，边飞边补就行；真的要撞上了才停。"""
        beside = lambda s: 115. if s < 5 else 123.
        self.assertTrue(plan(road(beside, margin=0.), 115., rates()).hover)
        move = plan(road(beside), 115., rates())
        self.assertEqual((1, False), (move.direction, move.hover))
        self.assertTrue(plan(road(lambda s: 115. if s < 5 else 140.), 115., rates()).hover)

    def test_stops_only_as_long_as_it_must(self):
        """停下来升只升到「之后边飞边升不会太低」，剩下的边飞边补。"""
        cliff = lambda s: 115. if s < 14 else 175.
        full, less = (plan(road(cliff, margin=m), 116., rates()) for m in (0., 8.))
        self.assertTrue(full.hover and less.hover)
        self.assertLess(less.seconds, full.seconds - .4)

    def test_too_low_right_here_climbs_at_once(self):
        """贴在地上：先原地升出危险高度，剩下的边飞边补。"""
        move = plan(road(lambda s: 115.), 100., rates())
        self.assertTrue(move.hover)
        self.assertAlmostEqual(LOW_M + 3, rates().gain(1, move.seconds, False), delta=1)   # 连松键后的惯性一起算

    def test_descends_while_flying_not_below_what_comes_next(self):
        move = plan(road(lambda s: 115.), 140., rates())
        self.assertEqual(-1, move.direction); self.assertFalse(move.hover)
        # 前面 30 米又有坡：降了还得升，干脆不降
        self.assertIsNone(plan(road(lambda s: 115. if s < 20 else 138.), 140., rates()))

    def test_small_surplus_is_left_alone(self):
        self.assertIsNone(plan(road(lambda s: 115.), 119., rates()))

    def test_never_plans_above_the_ceiling(self):
        move = plan(road(lambda s: 400.), 300., rates(), limit_y=330.1)
        self.assertLessEqual(300 + move.seconds * 10.24, 330.1)
        self.assertIsNone(plan(road(lambda s: 400.), 328.5, rates(), limit_y=330.1))

    def test_unknown_ground_keeps_the_height(self):
        self.assertIsNone(plan(road(lambda s: math.nan), 200., rates()))
        # 前方一段没数据、后面是山：照有数据的部分算
        move = plan(road(lambda s: math.nan if s < 10 else 175.), 116., rates())
        self.assertEqual(1, move.direction)

    def test_a_ridden_mount_stops_and_climbs_longer(self):
        """骑在背上的停下来升，每次先空一下，只有 5.5 米/秒。2026-12-23 实飞：照飞行速度算，每次少升六七米，撞了两次。"""
        cliff = road(lambda s: 115. if s < 14 else 145.)
        fast, dragon, slow = (plan(cliff, 116., r) for r in (rates(), rates(kind=FIXED), rates(level=6.)))
        self.assertTrue(fast.hover)
        need = fast.seconds * LEVEL + .878 * LEVEL ** 2 / 20                    # 吊挂的紧接着往前飞，松键后还冲一段
        self.assertAlmostEqual(need / 5.5, dragon.seconds, delta=.1 * need / 5.5)
        self.assertGreater(slow.seconds, fast.seconds * 1.3)

    def test_dives_in_time_to_pass_under_a_ledge(self):
        ahead = road(lambda s: 115.)
        ledge = Ahead(ahead.s, ahead.need, ahead.surface, np.where((ahead.s > 30) & (ahead.s < 60), 124., np.inf))
        self.assertIsNone(plan(ledge, 119., rates()))
        # 只高出 5 米，平时不管；前面有岩架要钻，就得降
        self.assertIsNone(plan(ahead, 120.9, rates()))
        low = Ahead(ahead.s, ahead.need, ahead.surface, np.where((ahead.s > 4) & (ahead.s < 60), 118., np.inf))
        move = plan(low, 120.9, rates())
        self.assertEqual(-1, move.direction)
        self.assertGreaterEqual(120.9 - move.seconds * rates().vertical(-1, True), 114.)

    def test_does_not_climb_into_a_ledge(self):
        ahead = road(lambda s: 115.)
        low = Ahead(ahead.s, ahead.need, ahead.surface, np.full(len(ahead.s), 117.))
        move = plan(low, 110., rates())
        self.assertLessEqual(110 + move.seconds * rates().vertical(1, not move.hover), 117.3)

    def test_move_describes_itself(self):
        move = plan(road(lambda s: 115.), 140., rates())
        self.assertIsInstance(move, Move)
        self.assertIn("米", move.why)


class KeepGoingTest(unittest.TestCase):
    """键正按着：每一拍问一次要不要接着按。"""

    def test_climbs_until_it_clears_what_is_ahead(self):
        ahead = road(lambda s: 115. if s < 60 else 150.)
        self.assertTrue(keep_going(ahead, 118., rates(), 1))
        self.assertFalse(keep_going(ahead, 150., rates(), 1))

    def test_descends_to_just_above_the_needed_height(self):
        flat = road(lambda s: 115.)
        self.assertTrue(keep_going(flat, 135., rates(), -1))
        self.assertFalse(keep_going(flat, 117., rates(), -1))

    def test_keeps_climbing_past_a_wall_that_is_only_close(self):
        ahead = road(lambda s: 115. if s < 5 else 123.)
        self.assertTrue(keep_going(ahead, 116., rates(), 1))

    def test_lets_go_when_the_wall_is_too_steep_to_climb_flying(self):
        """审查 2026-12-22：按着前进升到墙跟前也升不过去，要松开，换成停下来升。"""
        wall = road(lambda s: 115. if s < 20 else 175.)
        self.assertFalse(keep_going(wall, 118., rates(), 1))
        self.assertTrue(plan(wall, 118., rates()).hover)

    def test_stops_descending_in_time_for_the_next_wall(self):
        wall = road(lambda s: 115. if s < 30 else 150.)
        self.assertTrue(keep_going(wall, 146., rates(), -1))
        self.assertFalse(keep_going(wall, 138., rates(), -1))

    def test_stops_at_the_ceiling_and_when_the_ground_is_unknown(self):
        self.assertFalse(keep_going(road(lambda s: 400.), 299., rates(), 1, limit_y=300.))
        self.assertFalse(keep_going(road(lambda s: math.nan), 120., rates(), 1))
        self.assertFalse(keep_going(road(lambda s: 115.), None, rates(), 1))

    def test_keeps_diving_to_get_under_a_ledge(self):
        ahead = road(lambda s: 115.)
        ahead.cap[ahead.s > 30] = 125.
        self.assertTrue(keep_going(ahead, 160., rates(), -1))
        self.assertFalse(keep_going(ahead, 130., rates(), 1))

    def test_agrees_with_the_plan_that_started_it(self):
        """刚决定要升（降），下一刻不能马上又说不用：会变成一下一下地点按。"""
        for need, z in ((lambda s: 115. + .3 * s, 113.), (lambda s: 115. if s < 50 else 145., 115.), (lambda s: 115., 140.)):
            move = plan(road(need), z, rates())
            self.assertTrue(keep_going(road(need), z + move.direction * .5, rates(), move.direction), (z, move))


class FlightTest(unittest.TestCase):
    """照游戏的算法飞一段：每 0.35 秒看一次前方，斜着升降时按着键也看；高度是推算的，可能有误差。"""

    def fly(self, ground, *, seconds=150., clearance=15., error=0., pitch=14.2, kind=HANG):
        r, truth = rates(kind=kind), Motion(LEVEL, 0.)
        z, s, t = ground(0) + clearance, 0., 0.
        low, agl, hovered, moves = math.inf, [], 0., 0
        move, until = None, 0.
        while t < seconds:
            stations = np.arange(0., 90., 2.)
            need = np.array([ground(s + d) + clearance for d in stations])
            ahead, end = Ahead(stations, need, need - clearance, floor=need - 8), z + truth.settle(LEVEL, pitch, True, kind) + error
            if move is not None and (t >= until or not move.hover and not keep_going(ahead, end, r, move.direction)):
                move = None
            elif move is None:
                move = plan(ahead, end, r)
                if move is not None:
                    until, moves = t + (move.seconds if move.hover else 4.), moves + 1
            span = min(.35, until - t) if move is not None and move.hover else .35
            for _ in range(max(1, round(span / .05))):
                far, rise = truth.advance(.05, move is None or not move.hover, move.direction if move else 0, LEVEL, pitch, kind)
                s, z, t = s + far, z + rise, t + .05
                hovered += .05 if move is not None and move.hover else 0.
                low = min(low, z - ground(s))
                agl.append(z - ground(s))
        return low, float(np.median(agl)), hovered, moves

    def test_rolling_hills(self):
        low, middle, hovered, _ = self.fly(lambda s: 100 + 25 * math.sin(s / 45))
        self.assertGreater(low, 6); self.assertLess(middle, 26)
        self.assertLess(hovered, 10)       # 缓坡不该停下来升

    def test_cliffs_up_and_down(self):
        # 每 150 米一道 60 米高的崖：要提前升，离地中位会高一些
        low, middle, _, _ = self.fly(lambda s: 100 + 60 * (int(s // 150) % 2))
        self.assertGreater(low, 5); self.assertLess(middle, 42)

    def test_one_cliff_does_not_leave_us_high(self):
        # 从 60 米高的台地飞出去，100 米之后应该已经贴地
        low, middle, _, _ = self.fly(lambda s: 160. if s < 60 else 100., seconds=60.)
        self.assertGreater(low, 5); self.assertLess(middle, 24)

    def test_flat_ground_is_calm(self):
        low, middle, hovered, moves = self.fly(lambda s: 100.)
        self.assertGreater(low, 10); self.assertLess(middle, 20); self.assertLessEqual(moves, 2)

    def test_survives_a_wrong_estimate(self):
        # 推算比实际高 5 米，镜头比以为的更低头（升得慢）：仍不撞地
        low, _, _, _ = self.fly(lambda s: 100 + 25 * math.sin(s / 45), error=5., pitch=20., seconds=60.)
        self.assertGreater(low, 0)

    def test_dragons_make_it_too(self):
        low, middle, _, _ = self.fly(lambda s: 100 + 25 * math.sin(s / 45), kind=FIXED)
        self.assertGreater(low, 5); self.assertLess(middle, 32)


if __name__ == "__main__":
    unittest.main()
