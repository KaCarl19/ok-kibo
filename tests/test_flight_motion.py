"""坐骑怎么动（flight_motion）。标定数据来自 2026-12-22 一次两分钟的专门飞行：
六次从平地起飞、做一串动作、再垂直降回地面；碰地时刻由画面定出，地面高度来自游戏地形。"""
import math
import unittest

from src.kibo.flight_motion import (ACCEL, FIXED, HANG, FlightKeys, Motion, aim, gain, seconds_for, slope, summon_rise, vertical_share)

PITCH = 14.2
# 速度上限会自己一档一档往上涨：(从什么时候起, 厘米/秒)
CAPS = [(0., 891), (27.45, 935), (37.44, 980), (47.39, 1024)]
# 名称、碰地时刻、碰地处比起飞处高多少米、实测平移多少米、按键 (时刻, 键, 按下)
LEGS = [
    ("只升降", 30.22, 0., .5, [(20.22, "up", 1), (24.25, "up", 0), (25.75, "down", 1)]),
    ("平飞中停下升", 55.66, -.1, 61., [
        (33.86, "up", 1), (37.91, "up", 0), (39.16, "forward", 1), (42.12, "forward", 0), (42.25, "up", 1), (44.77, "up", 0),
        (44.77, "forward", 1), (47.28, "forward", 0), (48.95, "down", 1)]),
    ("边飞边升", 78.55, -.3, 57.4, [
        (60.97, "up", 1), (64., "up", 0), (65.2, "forward", 1), (66.72, "up", 1), (69.72, "up", 0), (71.22, "forward", 0),
        (72.92, "down", 1)]),
    ("平飞中停下降", 104.65, .2, 61.5, [
        (84.36, "up", 1), (90.38, "up", 0), (91.59, "forward", 1), (94.41, "forward", 0), (94.53, "down", 1), (96.59, "down", 0),
        (96.59, "forward", 1), (99.11, "forward", 0), (100.75, "down", 1)]),
    ("边飞边降", 128.6, 1.9, 52.8, [
        (109.78, "up", 1), (115.81, "up", 0), (117.02, "forward", 1), (118.52, "down", 1), (121.55, "down", 0),
        (123.05, "forward", 0), (124.78, "down", 1)]),
    ("连着轻点四下", 152.05, 8.6, 60.5, [
        (134.26, "up", 1), (138.26, "up", 0), (139.5, "forward", 1), (140.56, "up", 1), (141.06, "up", 0), (141.8, "up", 1),
        (142.3, "up", 0), (143.05, "up", 1), (143.55, "up", 0), (144.28, "up", 1), (144.81, "up", 0), (145.51, "forward", 0),
        (147.17, "down", 1)]),
]


# 飞行坐骑（骑在背上的）：2026-12-23 悬在蛋巢旁边，拿蛋图标上写的米数当尺子，每个动作前后各站住量一次。镜头低头 17 度。
# 速度 → [(动作, 先往前飞几秒, 按哪个键, 是不是一直按着前进, 按几秒, 松开前进后空几秒, 实际升降多少米)]
RIDES = {
    7.18: [("站着升", 0., "up", False, 2., 0., 10.31), ("边飞边升", 1.2, "up", True, 2.5, 0., 10.27), ("边飞边降", 1.2, "down", True, 2.5, 0., -14.11),
           ("飞着紧接着升", 2., "up", False, 1.7, 0., 12.11), ("空半秒再降", 1.2, "down", False, 1.7, .5, -9.47),
           ("飞着紧接着降", 2., "down", False, 1.7, 0., -12.79), ("边飞边升", 1.2, "up", True, 2., 0., 9.23), ("边飞边降", 1.2, "down", True, 2., 0., -12.78)],
    9.33: [("站着升", 0., "up", False, 2., 0., 11.), ("边飞边升", 1.2, "up", True, 2.5, 0., 14.09), ("边飞边降", 1.2, "down", True, 2.5, 0., -19.57),
           ("飞着紧接着升", 2., "up", False, 1.7, 0., 15.68), ("空半秒再降", 1.2, "down", False, 1.7, .5, -10.43),
           ("飞着紧接着降", 2., "down", False, 1.7, 0., -14.03), ("边飞边升", 1.2, "up", True, 2., 0., 10.57), ("边飞边降", 1.2, "down", True, 2., 0., -16.86)]}


def ride(run, key, along, press, gap):
    """一个动作的按键 (时刻, 键, 按下)，和实机按的一样：停的时候松开前进、隔 0.08 秒再点 0.05 秒，取消游戏的自动前进。"""
    stop = lambda t: [(t, "forward", 0), (t + .08, "forward", 1), (t + .13, "forward", 0)]
    if along:
        return [(0., "forward", 1), (run, key, 1), (run + press, key, 0), *stop(run + press + .45)]
    began = run + .13 + gap if run else 0.
    return [*([(0., "forward", 1), *stop(run)] if run else ()), (began, key, 1), (began + press, key, 0)]


def cap_at(t):
    return max((row for row in CAPS if row[0] <= t))[1] / 100


def replay(keys, end, cap=cap_at, pitch=PITCH, kind=HANG):
    """照按键推：返回 (水平米, 竖直米)。"""
    log = FlightKeys(clock=lambda: 0.)
    for t, name, on in keys:
        log.key(name, bool(on), t)
    motion, far, rise = Motion(), 0., 0.
    for start, stop, forward, vertical in log.spans(keys[0][0], end):
        t = start
        while t < stop - 1e-9:
            step = min(.1, stop - t)
            dx, dz = motion.advance(step, forward, vertical, cap(t), pitch, kind)
            far, rise, t = far + dx, rise + dz, t + step
    return far, rise


class CalibrationFlightTest(unittest.TestCase):
    def test_height_at_every_touch(self):
        """从起飞到碰地，推出来的净升降应当等于两处地面的高差。"""
        errors = {}
        for name, end, ground, _, keys in LEGS:
            errors[name] = replay(keys, end)[1] - ground
        self.assertLess(max(map(abs, errors.values())), 5.5, errors)
        self.assertLess(sum(map(abs, errors.values())) / len(errors), 3.2, errors)

    def test_distance_flown(self):
        for name, end, _, metres, keys in LEGS:
            self.assertAlmostEqual(replay(keys, end)[0], metres, delta=3.5, msg=name)


class RidingOnItsBackTest(unittest.TestCase):
    def test_every_measured_move(self):
        """停稳了再按升降，固定每秒 5.5 米；别的时候和吊挂的一样算。原来一律当 5.5：边飞边升多记三成半，边飞边降少记三成。"""
        for cap, moves in RIDES.items():
            for name, *how, metres in moves:
                with self.subTest(name, cap=cap):
                    keys = ride(*how)
                    self.assertAlmostEqual(metres, replay(keys, keys[-1][0] + 2., lambda t: cap, 17., FIXED)[1], delta=1.8)

    def test_the_formula_agrees_with_stepping_through_it(self):
        for cap in RIDES:
            for direction in (1, -1):
                for seconds in (.5, 1.5, 3.):
                    for forward, rest in ((True, False), (False, False), (False, True)):
                        motion = Motion()
                        if not rest:
                            motion.advance(2., True, 0, cap, 17., FIXED)
                        rise = motion.advance(seconds, forward, direction, cap, 17., FIXED)[1] + motion.settle(cap, 17., not rest, FIXED)
                        self.assertAlmostEqual(rise, gain(FIXED, 17., cap, direction, seconds, forward, rest), delta=.3, msg=(cap, direction, seconds, forward, rest))

    def test_a_blink_without_keys_is_not_standing_still(self):
        """松开前进和按下升降之间只差几毫秒：游戏没有哪一帧是什么都没按的，照飞着算。"""
        for gap, slow in ((.005, False), (.12, True)):
            motion = Motion()
            motion.advance(2., True, 0, 9., 17., FIXED)
            motion.advance(gap, False, 0, 9., 17., FIXED)
            motion.advance(1.5, False, 1, 9., 17., FIXED)
            self.assertAlmostEqual(5.5 if slow else 9., motion.vz, delta=.2, msg=gap)

    def test_standing_still_is_part_of_the_state(self):
        motion = Motion()
        motion.advance(2., True, 0, 9., 17., FIXED)
        self.assertFalse(motion.rest)
        again = Motion(*motion.state)
        for each in (motion, again):
            each.advance(1.5, False, -1, 9., 17., FIXED)
        self.assertEqual(motion.state, again.state)
        motion.advance(1., False, 0, 9., 17., FIXED)
        self.assertTrue(motion.rest)
        motion.advance(1., True, 1, 9., 17., FIXED)
        motion.stop()
        self.assertTrue(motion.rest)


class DirectionTest(unittest.TestCase):
    def test_level_flight_ignores_where_the_camera_looks(self):
        self.assertEqual((1., 0.), aim(30., True, 0))
        self.assertEqual((0., 0.), aim(30., False, 0))
        self.assertEqual((0., -1.), aim(30., False, -1))

    def test_looking_down_makes_climbs_flatter_and_dives_steeper(self):
        up, level, down = (vertical_share(p, 1) for p in (-10., 0., 14.2))
        self.assertGreater(up, level)
        self.assertGreater(level, down)
        self.assertAlmostEqual(math.sqrt(.5), level, places=6)
        self.assertAlmostEqual(.614, down, delta=.005)
        self.assertAlmostEqual(.789, vertical_share(14.2, -1), delta=.005)

    def test_odd_pitch_stays_sane(self):
        for pitch in (None, math.nan, math.inf, 400., -400.):
            self.assertTrue(.4 < vertical_share(pitch, 1) < .95, pitch)


class CoastTest(unittest.TestCase):
    """松键以后还会接着升降。"""

    def test_from_a_standstill_the_formula_agrees_with_standing_still_after(self):
        for kind, cap in ((FIXED, 8.5), (HANG, 8.)):
            for direction in (1, -1):
                for seconds in (.1, .3, .5, 1., 2.):
                    with self.subTest(kind=kind, direction=direction, seconds=seconds):
                        motion = Motion()
                        rise = motion.advance(seconds, False, direction, cap, 17., kind)[1]
                        rise += motion.advance(2., False, 0, cap, 17., kind)[1]
                        metres = gain(kind, 17., cap, direction, seconds, False, rest=True)
                        self.assertLess(abs(metres - rise), .25)
                        held = seconds_for(kind, 17., cap, direction, abs(metres), False, rest=True)
                        self.assertLess(abs(held - seconds), .01)

    def test_moving_climbs_keep_their_previous_values(self):
        for kind in (FIXED, HANG):
            for forward, rest, rise, held in (
                    (True, False, 4.929380254879947, 1.2221422849812837),
                    (True, True, 4.929380254879947, 1.2221422849812837),
                    (False, False, 10.305797557969045, .5664847373962404)):
                self.assertAlmostEqual(rise, gain(kind, 17., 8., 1, 1., forward, rest), places=12)
                self.assertAlmostEqual(held, seconds_for(kind, 17., 8., 1, 6., forward, rest), places=12)

    def test_flying_on_after_a_second_of_vertical_motion(self):
        """蛋图标量的高度差：身子已朝前就走，或松开升降键等 0.6 秒再走。"""
        for kind, cap, direction, gap, measured in (
                (FIXED, 8.5, 1, 0., 7.9), (FIXED, 8.5, -1, 0., -9.8),
                (FIXED, 8.5, -1, .6, -5.1), (HANG, 8., 1, .6, 8.6)):
            motion = Motion()
            rise = motion.advance(1., False, direction, cap, 17., kind)[1]
            rise += motion.advance(gap, False, 0, cap, 17., kind)[1]
            rise += motion.advance(3., True, 0, cap, 17., kind)[1]
            self.assertLess(abs(rise - measured), 1.8, (kind, direction, gap))

    def test_a_hover_climb_gains_more_than_speed_times_time(self):
        self.assertAlmostEqual(2.5 * 10.24 + .878 * 10.24 ** 2 / ACCEL, gain(HANG, 14.2, 10.24, 1, 2.5, False), delta=.2)

    def test_formula_agrees_with_stepping_through_it(self):
        for forward in (True, False):
            for direction in (1, -1):
                for seconds in (.3, .8, 2., 4.):
                    motion = Motion()
                    motion.advance(2., True, 0, 10.24, 14.2)
                    rise = motion.advance(seconds, forward, direction, 10.24, 14.2)[1]
                    rise += motion.settle(10.24, 14.2, True)
                    self.assertAlmostEqual(rise, gain(HANG, 14.2, 10.24, direction, seconds, forward), delta=.25,
                                           msg=(forward, direction, seconds))

    def test_settle_matches_what_really_follows(self):
        motion = Motion()
        motion.advance(2., False, 1, 9., 10.)
        guess = motion.settle(9., 10., True)
        self.assertAlmostEqual(guess, motion.advance(6., True, 0, 9., 10.)[1], delta=.05)
        self.assertGreater(guess, 5.)
        motion.advance(1., False, -1, 9., 10.)
        self.assertLess(motion.settle(9., 10., False), 0.)

    def test_how_long_to_hold_for_a_given_climb(self):
        for kind in (HANG, FIXED):
            for forward, rest in ((True, False), (False, False), (False, True)):
                for direction in (1, -1):
                    for metres in (2., 9., 30.):
                        t = seconds_for(kind, 14.2, 10.24, direction, metres, forward, rest)
                        self.assertAlmostEqual(metres, abs(gain(kind, 14.2, 10.24, direction, t, forward, rest)), delta=.15,
                                               msg=(kind, forward, rest, direction, metres))
        self.assertAlmostEqual(2., seconds_for(FIXED, 14.2, 10.24, 1, 11., False, True), delta=.01)
        self.assertEqual(0., seconds_for(HANG, 14.2, 10.24, 1, 0., True))
        self.assertEqual(0., seconds_for(HANG, 14.2, 10.24, 1, -5., True))

    def test_slope_of_a_climbing_flight(self):
        self.assertAlmostEqual(.614 / .789, slope(14.2, 1), delta=.01)

    def test_stops_when_nothing_is_pressed(self):
        motion = Motion()
        motion.advance(1., False, 1, 10., 0.)
        motion.advance(1., False, 0, 10., 0.)
        self.assertEqual((0., 0.), (motion.vh, motion.vz))


class FlightKeysTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.log = FlightKeys(clock=lambda: self.now)

    def spans(self, a, b):
        return [(round(s, 3), round(e, 3), f, v) for s, e, f, v in self.log.spans(a, b)]

    def test_spans_cover_the_time_without_gaps(self):
        for t, name, on in ((1., "forward", True), (2., "up", True), (3., "up", False), (3.5, "down", True)):
            self.log.key(name, on, t)
        self.assertEqual([(0., 1., False, 0), (1., 2., True, 0), (2., 3., True, 1), (3., 3.5, True, 0), (3.5, 4., True, -1)],
                         self.spans(0., 4.))
        self.assertEqual([(2.5, 2.75, True, 1)], self.spans(2.5, 2.75))
        self.assertEqual([], self.spans(3., 3.))

    def test_repeats_and_unknown_keys_change_nothing(self):
        self.log.key("up", True, 1.)
        self.log.key("up", True, 1.5)
        self.log.key("t", True, 1.6)
        self.assertEqual([(1., 2., False, 1)], self.spans(1., 2.))

    def test_both_vertical_keys_cancel_out(self):
        self.log.key("up", True, 0.)
        self.log.key("down", True, 1.)
        self.assertEqual([(0., 1., False, 1), (1., 2., False, 0)], self.spans(0., 2.))

    def test_everything_let_go(self):
        self.log.key("forward", True, 0.)
        self.log.key("up", True, 0.)
        self.log.clear(1.)
        self.assertEqual([(0., 1., True, 1), (1., 2., False, 0)], self.spans(0., 2.))

    def test_helper_lets_go_by_itself_when_it_hears_nothing(self):
        """子会话输入助手 2 秒没收到命令会松开所有键：飞得多远要按真的算。"""
        self.log = FlightKeys(clock=lambda: self.now, drop_s=2.)
        self.log.key("forward", True, 0.)
        self.log.alive(1.)
        self.assertEqual([(0., 3., True, 0), (3., 5., False, 0)], self.spans(0., 5.))
        self.assertFalse(self.log.forward_at(5.))
        self.log.key("forward", True, 6.)
        self.assertTrue(self.log.forward_at(7.))

    def test_since_when_it_is_held_and_when_it_was_let_go(self):
        self.assertIsNone(self.log.since("forward"))
        self.assertIsNone(self.log.let_go("down"))
        self.log.key("forward", True, 1.)
        self.log.key("down", True, 2.)
        self.log.key("forward", True, 3.)                    # 重复按不算重新按
        self.assertEqual((1., 2.), (self.log.since("forward"), self.log.since("down")))
        self.log.key("down", False, 4.)
        self.assertEqual((None, 4.), (self.log.since("down"), self.log.let_go("down")))
        self.log.clear(5.)
        self.assertEqual((None, 5., 4.), (self.log.since("forward"), self.log.let_go("forward"), self.log.let_go("down")))

    def test_held_starts_over_after_the_helper_let_go(self):
        self.log = FlightKeys(clock=lambda: self.now, drop_s=2.)
        self.log.key("forward", True, 0.)
        self.now = 1.
        self.assertEqual(0., self.log.since("forward"))
        self.now = 5.
        self.assertIsNone(self.log.since("forward"))
        self.log.key("forward", True, 6.)
        self.assertEqual(6., self.log.since("forward"))
        self.assertEqual(2., self.log.let_go("forward"))

    def test_old_presses_are_forgotten_but_the_present_state_is_not(self):
        self.log.key("forward", True, 0.)
        for k in range(3000):
            self.log.key("up", k % 2 == 0, 1. + k * .1)
        self.assertLess(len(self.log), 1000)
        self.assertTrue(self.log.forward_at(400.))

    def test_knows_whether_the_press_began_from_a_standstill(self):
        """现在按着的这一下升降，按下以前空出过一刻什么都没按没有。"""
        self.assertTrue(self.log.rested(0.), "一下都没按过")
        for t, name, on in ride(2., "up", False, 1.7, 0.):
            self.log.key(name, bool(on), t)
        self.assertFalse(self.log.rested(2.5), "刚松开前进就按")
        self.assertTrue(self.log.rested(4.2), "松开以后停住了")
        self.log.key("down", True, 5.)
        self.assertTrue(self.log.rested(5.5))
        self.log.key("down", False, 6.)
        self.log.key("forward", True, 6.01)
        self.log.key("up", True, 7.)
        self.assertFalse(self.log.rested(7.5), "边飞边升")

    def test_uses_the_clock_when_no_time_is_given(self):
        self.now = 4.
        self.log.key("forward", True)
        self.assertEqual([(3., 4., False, 0), (4., 5., True, 0)], self.spans(3., 5.))


class SummonTest(unittest.TestCase):
    def test_the_long_press_that_summons_also_lifts(self):
        """2026-12-22 实机：站在蛋旁边按 1.5 秒召唤，低头看蛋的图标，五次都比原地高 10 米上下。"""
        self.assertAlmostEqual(10.2, summon_rise(HANG, 1.5), delta=.3)
        self.assertEqual(0., summon_rise(HANG, .2))
        self.assertLess(summon_rise(FIXED, 1.5), 7.)


if __name__ == "__main__":
    unittest.main()
