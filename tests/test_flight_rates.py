"""认坐骑的速度和类别（flight_rates）。读数序列取自 2026-12-10 和 2026-12-22 的真实画面。"""
import json
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from src.kibo.flight_motion import FIXED, HANG
from src.kibo.flight_rates import LEVEL_DEFAULT_MPS, ClimbProof, FlightRates, HoldWatch
from src.kibo.still_watch import GAP_S, StillWatch

# 从地上起飞（2026-12-22，悬挂坐骑，每 0.065 秒一个读数）：画面上的数字慢慢变过去，约 1 秒才到真正的速度
TAKEOFF = [0, 0, 0, 13, 109, 312, 395, 428, 437, 482, 668, 815, 868, 881, None] + [891] * 12
# 实飞里原地升，画面静了一下、被当成头顶有东西的几次：[(按下多久, 速度读数, 画面停住多久)]。真假拿蛋巢测高和地形数据核对过。
_, N = 0., None
LIFTOFFS = {           # 都是刚点完地或者刚从地面起飞，头顶是空的。之后高度少算 10 到 17 米
    "115306 趟 515.8 秒": [(.24, 10, N), (.33, 101, N), (.42, N, _), (.53, 366, _), (.66, 438, _), (.78, 915, _), (.88, 1021, .09), (.99, 1024, .2)],
    "115306 趟 713.5 秒": [(.2, 1024, N), (.3, 969, N), (.42, 561, _), (.53, N, _), (.66, 415, _), (.78, 277, _), (.91, 258, _), (1.08, 781, _), (1.2, 912, .12)],
    "115306 趟 1172.2 秒": [(.23, 1009, N), (.34, 668, N), (.47, 536, _), (.59, 489, _), (.73, 222, _), (.83, 163, _), (1.33, 859, _), (1.45, 970, .12)],
    "115306 趟 1277.9 秒": [(.11, 16, N), (.28, 2, N), (.41, 0, _), (.53, 347, _), (.66, 647, _), (.77, 691, _), (.91, 926, .14)],
    "115306 趟 2431.7 秒": [(.19, 12, N), (.28, 89, N), (.41, 121, _), (.53, 192, _), (.66, 696, _), (.78, 807, _), (.91, 864, _), (1.03, 1004, _), (1.14, 1023, _), (1.28, 1024, .14)],
    "124122 趟 327.8 秒": [(.36, 779, N), (.49, 706, _), (.61, 203, _), (.75, 92, _), (.91, 215, _), (1.03, 573, _), (1.14, 611, _), (1.24, 815, N), (1.38, 1003, _),
                       (1.49, 1024, _), (1.61, 1024, _), (1.78, 1024, _), (1.91, 1024, .12)],
    "124122 趟 893.1 秒": [(.36, 775, N), (.48, 603, _), (.58, 203, _), (.67, 103, _), (.8, 139, _), (.91, 452, _), (1.03, 587, _), (1.14, 640, _), (1.23, 902, _), (1.36, 1015, .12)],
}
CEILINGS = {           # 真的到顶了：石板底下、限高面。第二项是这一按里画面动过没有
    "103841 趟 1814.7 秒": ([(k * .11, 1024, _ if k > 3 else N) for k in range(1, 29)] + [(3.27, 1024, .12)], True),
    "103841 趟 1904.6 秒": ([(.28, 32, N), (.41, 268, _), (.55, 320, _), (.67, 493, _), (.76, 943, _), (.89, 1009, _), (1., 1013, _), (1.09, 1021, _)]
                         + [(1.2 + k * .11, 1024, _) for k in range(8)] + [(2.06, 1024, .11), (2.16, 1024, .2)], True),
    "115306 趟 2472.8 秒": ([(k * .12, 1024, _ if k > 3 else N) for k in range(1, 14)] + [(1.69, 1024, .12)], True),
    "115306 趟 2505.6 秒": ([(.12, 1024, N), (.25, 1024, N), (.38, 1024, _)] + [(.53 + k * .105, 1024, .16 + k * .105) for k in range(11)], False),
}
# 原地升得好好的，画面慢下来一下就当成了「头顶有东西」：[(按下多久, 速度读数, 画面移动了多少像素)]
OPEN_SKY = {           # 前两次头顶什么都没有，十几秒后蛋巢测高说高度少算了 7 米和 13 米；后两次贴着一座石塔升，塔顶伸出来的那块在旁边，两次一共少算 26 米
    "143632 趟 490.0 秒": [(.11, 1024, N), (.22, 1024, N), (.34, 1024, N), (.44, 1024, 5.3), (.55, 1024, 5.7), (.67, 1024, 9.4), (.78, 1024, 19.5), (.89, 1024, 4.2), (1.02, 1024, 4.7)],
    "143632 趟 628.5 秒": [(.09, 1024, N), (.2, 1024, N), (.33, 1024, N), (.42, 1024, 10.7), (.52, 1024, .8), (.61, 1024, 41.5), (.75, 1024, 2.2), (.88, 1024, 9.1)],
    "221641 趟 604.1 秒": [(2.03, 980, 49.6), (2.12, 980, 28.), (2.22, 980, 47.9), (2.28, 980, 44.4), (2.41, 980, 39.4), (2.53, 980, 42.1), (2.62, 980, 27.7),
                       (2.72, 980, 28.), (2.81, 980, 26.3), (2.91, 980, 34.3), (2.97, 980, 41.5), (3.06, 980, 41.1), (3.16, 980, 45.1), (3.28, 980, 22.4),
                       (3.34, 980, 6.2), (3.41, 980, 23.7), (3.5, 980, 21.6), (3.56, 980, 21.8), (3.7, 980, 12.6), (3.91, 980, 6.4), (4., 980, 7.), (4.06, 980, 7.3)],
    "221641 趟 606.8 秒": [(.08, N, N), (.17, 6, N), (.27, 14, N), (.33, 102, 19.), (.39, 302, 23.3), (.48, 376, 27.4), (.58, 393, 38.7), (.66, 448, 38.2),
                       (.77, 895, 18.7), (.83, 950, 6.), (.92, 980, 26.6), (1.02, 980, 11.7), (1.11, 980, 6.), (1.17, 980, 19.9), (1.27, 980, 15.3), (1.36, 980, 7.6),
                       (1.45, 980, 10.3), (1.55, 980, 20.), (1.64, 980, 4.2), (1.7, 980, 5.), (1.77, 980, 7.8)],
}
# 升到飞行限高（330 米）：速度涨到全速，到顶以后读数自己掉到 0。最后三眼画面也停了
LIMIT = [(.08, 19), (.14, 0), (.23, 37), (.33, 193), (.42, 242), (.52, 260), (.61, 524), (.7, 846), (.77, 919), (.86, 941), (.95, 954), (1.05, 972), (1.14, 979),
         *((round(1.2 + k * .095, 2), 980) for k in range(19)), (3.05, 903), (3.14, 360), (3.2, 113), (3.27, 25), (3.33, 1), (3.39, 0), (3.45, 0), (3.52, 0)]
# 龙：停下来升，稳定 550
DRAGON = [6, 6, 156, 187, 371, 542, 550, 550, 550, 550, 550, 550]


# 停着降，画面慢下来一下就当成碰到了地面：推算高度一次改低 22 米、一次 6 米，之后飞高这么多。后面补的几眼是接着降该看到的
NOT_LANDED = {
    "1223 164306 趟 314.6 秒": [(.11, 0, N), (.2, 0, N), (.27, 0, N), (.36, 0, 14.5), (.49, 280, 27.5), (.58, 498, 22.5), (.67, 547, 42.7), (.78, 550, 46.5), (.86, N, 52.7),
                             (.99, N, 9.1), (1.08, N, 41.8), (1.17, 550, 41.), (1.27, 550, 8.7), (1.36, N, 23.4), (1.52, 550, 39.3), (1.61, 550, 58.), (1.74, N, 9.8), (1.88, N, 53.2),
                             (1.99, N, 53.5), (2.12, 550, 33.1), (2.25, 550, 10.6), (2.36, N, 13.2), (2.49, N, 14.4), (2.6, 550, 35.), (2.7, 550, 38.)],
    "1223 141124 趟 783.0 秒": [(.11, 15, N), (.17, 3, N), (.26, 11, N), (.36, 190, 35.8), (.42, N, 57.3), (.51, 366, 48.5), (.58, 374, 29.3), (.7, 418, 16.2), (.8, 529, 9.),
                             (.89, 548, 8.6), (.98, 550, 13.6), (1.08, 550, 34.), (1.17, 550, 39.)],
}
# 真碰到了地面。后两次当时一慢下来就松了键，后面补的几眼照标定飞行里碰到平地的样子
LANDED = {
    "1222 标定飞行": [(round(.13 * k, 2), 1024, v) for k, v in enumerate([N, N, 42, 45, 47, 53, 44, 45, 49, 17, 12, 6, 3, 1, 0, 0, 0], 1)],
    "1223 184030 趟 244.1 秒": [(.11, 0, N), (.2, 0, N), (.27, 0, N), (.33, 0, N), (.39, 0, 27.1), (.49, 171, 45.6), (.58, 572, 74.6), (.67, 672, 28.7), (.77, 697, 5.9), (.86, 858, 14.3),
                             (.95, 992, 28.2), (1.02, 1017, 28.6), (1.14, 1024, 42.9), (1.2, 1024, 40.6), (1.27, 1024, 36.), (1.36, 1024, 24.5), (1.45, 1024, 16.9), (1.55, 1024, 12.3),
                             (1.64, 1024, 9.2), (1.73, 1024, 6.), (1.83, 1024, 3.), (1.93, 1024, 1.), (2.03, 1024, 0.), (2.13, 1024, 0.)],
    "1223 180135 趟 167.6 秒": [(.08, 20, N), (.17, 1, N), (.27, N, N), (.36, 223, 20.9), (.45, 296, 35.9), (.55, 312, 50.3), (.67, 662, 25.8), (.77, 933, 20.5), (.86, 995, 10.7), (.95, 1001, 20.8),
                             (1.06, 1017, 21.2), (1.14, 1023, 41.1), (1.23, 1024, 39.4), (1.33, 1024, 30.2), (1.42, 1024, 21.), (1.52, 1024, 15.9), (1.66, 1024, 11.4), (1.73, 1024, 10.1),
                             (1.83, 1024, 8.7), (1.93, 1024, 5.), (2.03, 1024, 2.), (2.13, 1024, .5), (2.23, 1024, 0.)],
    "落在草上，画面一直停不死": [(round(.1 * k, 2), 1024, v) for k, v in enumerate([N, N, 42, 45, 47, 53, 44, 45, 20, 8, 5, 3, 2.5, 3, 2.2, 2.6, 2.1], 1)],
}


def watched(trace, roof=True, direction=1):
    """拿记下来的移动量，用软件里同一个「画面停住没有」重放一次原地升降。返回第几秒判成碰到了东西，没判是 None。"""
    watch, times, now = HoldWatch(FlightRates(), direction, False, roof=roof), [], [0., N]

    def shift(_old, _new):
        since = max(t for t in times[:-1] if now[0] - t >= GAP_S)
        return None if now[1] is None else now[1] * (now[0] - since) / GAP_S      # 记录里已经折成每 0.25 秒的了
    scene = StillWatch(shift, watch.slowed)
    for t, reading, moved in trace:
        times.append(t)
        now[:] = t, moved
        if watch.sample(reading, t, scene.feed(np.zeros((8, 8, 3), np.uint8), t), scene.moved, scene.stopped):
            return t
    return None


def hold(rates, direction, readings, step=.065, *, forward=False, still=None, moved=True):
    watch = HoldWatch(rates, direction, forward)
    for k, value in enumerate(readings, 1):
        if watch.sample(value, k * step, None if still is None else still(k * step), moved):
            return watch.finish(k * step), k * step
    return watch.finish(len(readings) * step), None


class LevelTest(unittest.TestCase):
    def test_needs_agreement(self):
        rates = FlightRates()
        self.assertEqual(LEVEL_DEFAULT_MPS, rates.cap)
        for v in (1024, 317, 1024, None, 1024, 8):
            rates.learn_level(v)
        self.assertAlmostEqual(10.24, rates.level)

    def test_follows_a_mount_change(self):
        rates = FlightRates()
        for v in [1024] * 5 + [804] * 3:
            rates.learn_level(v)
        self.assertAlmostEqual(8.04, rates.level)

    def test_new_step_is_followed_after_three_equal_readings(self):
        """2026-12-22 实跑：同一只坐骑的速度 935、980、1024 一档一档涨。"""
        rates = FlightRates()
        for v in [935] * 10 + [980] * 2:
            rates.learn_level(v)
        self.assertAlmostEqual(9.35, rates.level)
        rates.learn_level(980)
        self.assertAlmostEqual(9.8, rates.level)

    def test_nonsense_readings_are_ignored(self):
        rates = FlightRates()
        for v in (0, 0, 0, 7, 7, 7, 9000, 9000, 9000, None, None, None, "1024", True):
            rates.learn_level(v)
            rates.learn_hover(v)
        self.assertIsNone(rates.level)
        self.assertIsNone(rates.kind)


class HoldWatchTest(unittest.TestCase):
    def test_takeoff_tells_the_speed_only_after_the_number_has_settled(self):
        rates = FlightRates()
        result, stopped = hold(rates, 1, TAKEOFF)
        self.assertIsNone(stopped)
        self.assertEqual((HANG, 891), (rates.kind, result.reading))
        self.assertAlmostEqual(8.91, rates.level)
        short, _ = hold(FlightRates(), 1, TAKEOFF[:12])
        self.assertIsNone(short.reading)

    def test_dragon_is_recognised(self):
        rates = FlightRates()
        rates.level = 10.24
        hold(rates, 1, DRAGON, step=.13)
        self.assertEqual(FIXED, rates.kind)
        self.assertAlmostEqual(10.24, rates.level)                 # 平飞还是原来那么快
        self.assertEqual((5.5, 5.5), (rates.vertical(1, False, rest=True), rates.vertical(-1, False, rest=True)))
        self.assertEqual(10.24, rates.vertical(1, False), "飞着紧接着按，和吊挂的一样快")

    def test_a_press_that_began_in_flight_does_not_tell_the_kind(self):
        """2026-12-23 实机：骑鸟（飞行坐骑，速度 718）往前飞着紧接着按上升，读数一直是 718。原来因此改判成吊挂，那一趟后面全照错的算。"""
        rates = FlightRates()
        hold(rates, 1, DRAGON, step=.13)
        for known in (FIXED, None):
            rates.kind = known
            watch = HoldWatch(rates, 1, False, rest=False)
            for n in range(20):
                watch.sample(718, n * .1)
            self.assertEqual((known, 718), (rates.kind, watch.reading))
            self.assertAlmostEqual(7.18, rates.level)
            self.assertAlmostEqual(1.9 * 7.18, watch.finish(1.9).metres, delta=3.)
        watch = HoldWatch(rates, 1, False)
        for n in range(20):
            watch.sample(718, n * .1)
        self.assertEqual(HANG, rates.kind, "停稳了再按还是这么快：是吊挂的")

    def test_hold_reports_the_climb_with_its_coasting(self):
        rates = FlightRates()
        rates.kind, rates.level, rates.pitch = HANG, 10.24, 14.2
        # 站着按的：松开以后停稳再走，起步少走的和松手后多走的正好抵消（以前算成马上接着往前飞，多出三米多）
        self.assertAlmostEqual(2. * 10.24, hold(rates, 1, [1024] * 20, step=.1)[0].metres, delta=.2)
        self.assertAlmostEqual(-2. * 10.24, hold(rates, -1, [1024] * 20, step=.1)[0].metres, delta=.2)
        self.assertAlmostEqual(2 * 6.29, hold(rates, 1, [1024] * 20, step=.1, forward=True)[0].metres, delta=.6)

    def test_only_a_known_ridden_mount_pauses_before_climbing(self):
        rates = FlightRates()
        for kind, pauses in ((None, False), (HANG, False), (FIXED, True)):
            rates.kind = kind
            self.assertEqual(pauses, rates.pauses)

    def test_landing_stops_the_hold_even_though_the_number_stays_up(self):
        """碰到地面后读数仍是 1024：只看画面有没有停住。"""
        rates = FlightRates()
        result, stopped = hold(rates, -1, [1024] * 60, step=.1, still=lambda t: max(0., t - 3.))
        self.assertTrue(result.blocked)
        self.assertAlmostEqual(3.2, stopped, delta=.11)
        result, stopped = hold(rates, -1, [1024] * 60, step=.1, still=lambda t: 0.)
        self.assertFalse(result.blocked)
        self.assertIsNone(stopped)

    def test_hold_tells_how_long_the_picture_had_been_still(self):
        watch = HoldWatch(FlightRates(), -1, False)
        for t, still in ((.5, 0.), (1., 0.), (1.5, .05), (1.6, .15)):
            watch.sample(1024, t, still, True)
        self.assertEqual((True, .15), (watch.finish(1.6).blocked, watch.finish(1.6).still_s))
        watch = HoldWatch(FlightRates(), -1, False)
        watch.sample(1024, 1., .05, True)
        self.assertEqual((False, 0.), (watch.finish(1.).blocked, watch.finish(1.).still_s))

    def test_a_moment_of_slow_picture_is_not_the_ground(self):
        """停着降，近处的东西晃过去以后画面会慢到刚才的四分之一，下一眼又快起来：不是碰到地面。"""
        for name, trace in NOT_LANDED.items():
            with self.subTest(name):
                self.assertIsNone(watched(trace, direction=-1))

    def test_real_landings_are_all_noticed(self):
        for name, trace in LANDED.items():
            with self.subTest(name):
                self.assertIsNotNone(watched(trace, direction=-1))

    def test_number_dropping_away_means_standing_at_once(self):
        """画面还没停死，读数已经掉下去了：游戏让人站住了，不多等。刚按下、人还没动起来的 0 不算。"""
        def press(readings):
            watch = HoldWatch(FlightRates(), -1, False)
            return next((round(k * .1, 1) for k, value in enumerate(readings, 1) if watch.sample(value, k * .1, .15 if k >= 5 else 0., True, False)), None)
        self.assertEqual(.5, press([550, 550, 400, 200, 60, 20]))
        self.assertIsNone(press([0, 0, 0, 0, 30, 60]))
        self.assertIsNone(press([550] * 6))

    def test_picture_that_never_moved_takes_longer_to_believe(self):
        result, stopped = hold(FlightRates(), 1, [891] * 40, step=.1, still=lambda t: t, moved=False)
        self.assertTrue(result.blocked)
        self.assertGreaterEqual(stopped, 1.19)

    def test_lifting_off_is_not_mistaken_for_a_ceiling(self):
        """刚落地就升：人要先掉头，镜头又正好停稳，画面会静一下。三趟实飞里十次当成顶到了东西。"""
        for name, trace in LIFTOFFS.items():
            with self.subTest(name):
                watch = HoldWatch(FlightRates(), 1, False)
                self.assertFalse(any([watch.sample(reading, t, still, True) for t, reading, still in trace]))
                self.assertFalse(watch.finish(trace[-1][0]).blocked)

    def test_real_ceilings_are_still_noticed(self):
        """记录到判成到顶就断了。真到了顶，画面会一直停着，接着再看一两眼。"""
        for name, (trace, moved) in CEILINGS.items():
            with self.subTest(name):
                watch, (last, reading, still) = HoldWatch(FlightRates(), 1, False), trace[-1]
                more = [(last + k * .1, reading, still + k * .1) for k in range(1, 6)]
                stopped = next(t for t, reading, still in trace + more if watch.sample(reading, t, still, moved))
                self.assertLess(stopped, last + .25)
                self.assertTrue(watch.blocked)

    def test_a_slower_picture_is_not_a_ceiling(self):
        """升过石塔的顶、对着远处，画面都会一下子慢下来。慢不是停。"""
        for name, trace in OPEN_SKY.items():
            with self.subTest(name):
                self.assertIsNone(watched(trace))

    def test_reaching_the_limit_counts_as_climbing(self):
        """实飞：升了快 30 米到了限高，读数自己掉到 0，被当成「这一按人没动」，升的都没算；接着又按了二十多次。"""
        rates = FlightRates()
        rates.kind, rates.level = HANG, 9.8
        for still in (None, 0.):                                           # 画面看不出来，或者旁边的草还在动
            watch = HoldWatch(rates, 1, False)
            ended = next(t for t, reading in LIMIT if watch.sample(reading, t, still, True))
            hold = watch.finish(ended)
            self.assertEqual((True, False), (hold.blocked, hold.idle))
            self.assertAlmostEqual(.25, hold.still_s, delta=.1)           # 从读数掉下去的时候算起
            self.assertGreater(hold.metres, 25.)
        watch = HoldWatch(rates, 1, True)                                  # 边飞边升：键照样松，升了的照算，有没有顶住由导航看位置
        ended = next(t for t, reading in LIMIT if watch.sample(reading, t, None, False))
        self.assertEqual((False, False), (watch.finish(ended).blocked, watch.finish(ended).idle))
        self.assertGreater(watch.finish(ended).metres, 10.)

    def test_coasting_into_a_press_without_effect(self):
        """平飞着停下来按升，人卡住了：头半秒的读数是平飞剩下的，不是升起来了。"""
        watch = HoldWatch(FlightRates(), 1, False)
        trace = [(.1 * k, max(0, 980 - 200 * k)) for k in range(1, 30)]
        ended = next(t for t, reading in trace if watch.sample(reading, t, None, True))
        self.assertTrue(watch.finish(ended).idle)

    def test_far_scenery_standing_still_is_not_a_ceiling_either(self):
        """230123 趟 735.3 秒：头顶空着、满眼是远山。后来蛋巢测高说高度少算了 13 米。"""
        trace = [(.42, 852, 1.3), (.52, 852, 7.9), (.58, 852, 18.), (.67, 852, 5.5), (.8, 852, 1.), (.89, 852, .8), (.98, 852, .6), (1.05, 852, .9), (1.3, 852, .7)]
        self.assertIsNone(watched(trace, roof=False))
        self.assertEqual(1.05, watched(trace))                             # 数据里头顶真有东西，停成这样就是顶到了

    def test_ceiling_is_noticed_soon_after_the_camera_settles(self):
        """镜头大半秒停稳，再看两眼就认得出。"""
        trace = [(k * .11, 1024, N if k < 4 else 20. if k < 15 else 20. * .55 ** (k - 14)) for k in range(1, 40)]
        self.assertLess(watched(trace), 15 * .11 + 1.)

    def test_ceiling_is_noticed_without_a_readable_number(self):
        result, stopped = hold(FlightRates(), 1, [None] * 40, step=.1, still=lambda t: max(0., t - .5))
        self.assertTrue(result.blocked)
        self.assertLess(stopped, 2.)

    def test_hold_tells_the_last_number_seen(self):
        """落地后读数掉到 0：游戏让人站住了；还是 1024 就是还在往下使劲。"""
        self.assertEqual(15, hold(FlightRates(), -1, [1024] * 20 + [924, 180, 15, None], step=.1)[0].last)
        self.assertEqual(1024, hold(FlightRates(), -1, [1024] * 20, step=.1)[0].last)
        self.assertIsNone(hold(FlightRates(), -1, [None] * 5, step=.1)[0].last)

    def test_press_that_does_nothing_is_noticed(self):
        """卡在枝叶里按上升，速度读数一直是 0：游戏没让人动，这一按不能算。"""
        for forward in (False, True):
            rates = FlightRates()
            rates.kind, rates.level = HANG, 10.24
            watch = HoldWatch(rates, 1, forward)
            ends = next(k for k in range(1, 60) if watch.sample(0 if k % 5 else None, k * .1, None, False))
            self.assertLess(ends * .1, 2.)
            hold = watch.finish(ends * .1)
            self.assertTrue(hold.idle)
            self.assertFalse(hold.blocked)
            self.assertEqual(0., hold.metres)

    def test_a_blind_descent_is_not_a_press_without_effect(self):
        """按下时读数还是 0，中间一秒多全读不出来，落地后又是 0：头尾两段接在一起数，就成了「这一按人没动」，降下来的十来米一米都没算。"""
        rates = FlightRates()
        rates.kind, rates.level = HANG, 9.8
        watch = HoldWatch(rates, -1, False)
        ended = next(.1 * k for k in range(1, 40) if watch.sample(0 if k < 4 or k > 16 else None, .1 * k, None, True))
        hold = watch.finish(ended)
        self.assertEqual((True, False), (hold.blocked, hold.idle))
        self.assertLess(hold.metres, -8.)

    def test_a_blind_gap_with_a_still_picture_is_a_press_without_effect(self):
        """卡住的那一按：中间半秒读不出数，可是画面从头到尾没动过。以前判成「降了 12 米、到底了」，高度就一直错着。"""
        rates = FlightRates()
        rates.kind, rates.level = HANG, 9.8
        watch = HoldWatch(rates, -1, False)
        ended = next(.1 * k for k in range(1, 40) if watch.sample(None if 3 < k < 10 else 0, .1 * k, .1 * k, False))
        hold = watch.finish(ended)
        self.assertEqual((True, 0.), (hold.idle, hold.metres))

    def test_slow_takeoff_still_counts(self):
        """实飞 1712 秒：起飞头半秒读数是 0，之后才涨上去。最慢的一次用了 0.66 秒。"""
        watch = HoldWatch(FlightRates(), 1, False)
        for k, reading in enumerate([0, 0, 0, 0, 68, 171, 571, 671, 696, 1007] + [1024] * 10):
            self.assertFalse(watch.sample(reading, .1 * (k + 1), 0., True))
        self.assertFalse(watch.finish(2.).idle)

    def test_flying_forward_is_never_judged_by_the_picture_here(self):
        """边飞边升降由导航看位置决定，不归这里管。"""
        result, stopped = hold(FlightRates(), 1, [1024] * 40, step=.1, forward=True, still=lambda t: t)
        self.assertIsNone(stopped)
        self.assertFalse(result.blocked)

    def test_speed_step_during_a_forward_climb_is_followed(self):
        rates = FlightRates()
        rates.kind, rates.level = HANG, 9.35
        hold(rates, 1, [935] * 12 + [980] * 5, step=.1, forward=True)
        self.assertAlmostEqual(9.8, rates.level)

    def test_odd_durations(self):
        for held in (None, math.nan, -1., 0.):
            self.assertEqual(0., HoldWatch(FlightRates(), 1, False).finish(held).metres)


class ClimbProofTest(unittest.TestCase):
    """骑的是苗鸡、菜鸡时要说出来，不能一直按上升；会飞的一次都不能冤枉。"""

    def press(self, reading, seconds=2., forward=False):
        """停下来按着上升，读数 0.3 秒后稳在 reading。"""
        watch, t = HoldWatch(FlightRates(), 1, forward), 0.
        while t < seconds:
            t += .1
            if watch.sample(reading if t > .3 or reading is None else 0, t):
                break
        return watch.finish(t)

    def feed(self, proof, reading, *spots, **more):
        return [proof.feed(self.press(reading, **more), x, 0.) for x in spots]

    def test_every_mount_that_flies_is_cleared_by_its_first_climb(self):
        for reading in (550, 735, 804, 891, 935, 980, 1024):
            with self.subTest(reading):
                proof = ClimbProof()
                self.feed(proof, reading, 0.)
                self.assertTrue(proof.rose)
                self.assertNotIn(True, self.feed(proof, 0, 0., 40., 80., 120.))        # 后来卡在枝叶里、顶到限高，都不算

    def test_mount_that_never_rises_is_found_out_in_a_few_places(self):
        for reading in (0, 60, 300):                          # 滑翔的那几只读数是多少还没有实机见过：没动、慢慢往下掉都算没往上飞
            with self.subTest(reading):
                self.assertEqual([False] * 4 + [True], self.feed(ClimbProof(), reading, 0., 5., 3., 200., 205.))
                self.assertEqual([False] * 3 + [True], self.feed(ClimbProof(), reading, 0., 30., 60., 90.))     # 边往前滑边试
                self.assertNotIn(True, self.feed(ClimbProof(), reading, *[3.] * 12, 200.))      # 卡在一处，换个地方头一下也没起来

    def test_unreadable_or_forward_presses_prove_nothing(self):
        proof = ClimbProof()
        self.assertNotIn(True, self.feed(proof, None, 0., 30., 60., 90.) + self.feed(proof, 300, 0., 30., 60., 90., forward=True))
        self.assertEqual((False, []), (proof.rose, proof.places))


class UseTest(unittest.TestCase):
    def test_climb_and_dive_are_consistent(self):
        rates = FlightRates()
        rates.kind, rates.level, rates.pitch = HANG, 10.24, 14.2
        for d in (1, -1):
            v, h = rates.vertical(d, True), rates.horizontal(d)
            self.assertAlmostEqual(10.24, math.hypot(v, h), places=6)
            self.assertAlmostEqual(v / h, rates.slope(d))
            self.assertAlmostEqual(12., abs(rates.gain(d, rates.seconds(d, 12., True), True)), delta=.1)
        self.assertGreater(rates.vertical(-1, True), rates.vertical(1, True))      # 低头看：往下更陡


class StoreTest(unittest.TestCase):
    def test_picks_up_where_the_last_session_left_off(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder) / "sub" / "rates.json"
            first = FlightRates(store=store)
            first.save()
            self.assertFalse(store.exists())                       # 什么都没认出来，不写
            first.kind, first.level = FIXED, 8.5
            first.save()
            again = FlightRates(store=store)
            self.assertEqual((FIXED, 8.5), (again.kind, again.level))

    def test_broken_or_older_store(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Path(folder) / "rates.json"
            for text in ("{", "[]", json.dumps({"last": ["吊挂", "x"]}), json.dumps({"last": ["别的", 10]}),
                         json.dumps({"last": 3}), json.dumps({"last": ["吊挂", 900]}), json.dumps({"1024": {"up": 10.2}})):
                store.write_text(text, encoding="utf-8")
                self.assertIsNone(FlightRates(store=store).level, text)
            store.write_text(json.dumps({"last": ["吊挂", 10.24], "吊挂": [1.1, .9, .05]}), encoding="utf-8")
            self.assertAlmostEqual(10.24, FlightRates(store=store).level)   # 旧格式里的升降比例不再用


if __name__ == "__main__":
    unittest.main()
