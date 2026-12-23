"""高度账本：按键怎么按、游戏怎么算，高度就怎么推；知道自己有多大把握。"""
import math
import unittest

from src.kibo.altitude_ledger import GAME_STEP_S, AltitudeLedger
from src.kibo.flight_motion import FIXED, HANG, FlightKeys
from src.kibo.flight_rates import FlightRates


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.keys = FlightKeys(clock=lambda: self.now)
        self.rates = FlightRates()
        self.rates.kind, self.rates.level, self.rates.pitch = HANG, 10.24, 14.2
        self.book = AltitudeLedger(self.rates, self.keys)

    def press(self, name, seconds, wait=0.):
        self.keys.key(name, True)
        self.now += seconds
        self.keys.key(name, False)
        self.now += wait

    def test_unknown_until_anchored(self):
        self.assertIsNone(self.book.value)
        self.assertIsNone(self.book.settled())
        self.assertEqual(math.inf, self.book.sigma)
        self.press("up", 1.)
        self.assertIsNone(self.book.value)
        self.book.anchor(105.)
        self.assertAlmostEqual(105., self.book.value)
        self.assertLess(self.book.sigma, 2)

    def test_follows_the_keys_by_itself(self):
        """没有人来报「升了多少」：只要按键记了账，什么时候看都是现在的高度。"""
        self.book.anchor(100., rest=True)
        self.press("up", 4., wait=1.5)
        self.assertAlmostEqual(100. + 4 * 10.24, self.book.value, delta=.6)
        self.press("down", 2., wait=1.5)
        self.assertAlmostEqual(100. + 2 * 10.24, self.book.value, delta=.6)

    def test_keeps_rising_after_the_key_is_let_go(self):
        self.book.anchor(100., rest=True)
        self.keys.key("forward", True)
        self.now += 3.
        level = self.book.value
        self.keys.key("forward", False)
        self.press("up", 2.)
        self.keys.key("forward", True)
        released, expected = self.book.value, self.book.settled()
        self.assertGreater(expected - released, 5.)              # 松键那一刻就知道还会再升多少
        self.now += 3.
        self.assertAlmostEqual(expected, self.book.value, delta=.1)
        self.assertAlmostEqual(expected, self.book.settled(), delta=.1)
        self.assertAlmostEqual(self.rates.gain(1, 2., False), expected - level, delta=.4)

    def test_counts_what_other_code_pressed(self):
        """脱困、网络卡顿时松键……不管谁按的都算进去。"""
        self.book.anchor(100., rest=True)
        self.keys.key("up", True)
        self.now += 1.
        self.keys.clear()                                        # 卡顿：全部松开
        self.now += 60.
        self.assertAlmostEqual(110.2, self.book.value, delta=.5)

    def test_never_sinks_below_where_it_stands(self):
        """落地以后还按着下降：人不会到地底下；再起飞时速度要先转过来，头一秒升得慢。"""
        self.book.anchor(100., rest=True)
        self.press("up", 3., wait=1.)
        self.keys.key("down", True)
        self.now += 4.
        self.book.land(100.)
        self.now += .5
        self.keys.key("down", False)
        self.assertAlmostEqual(100., self.book.value)
        self.press("up", 1.)
        self.assertTrue(100. < self.book.value < 105., self.book.value)

    def test_starting_aloft_nothing_holds_it_up(self):
        """召唤坐骑时人已经被带高了十米：起点在半空，马上往下降也要算；后来读到真的速度，从起飞重新推也一样。"""
        self.book.anchor(110., rest=True)
        self.press("down", .8, wait=1.)
        self.assertAlmostEqual(110., self.book.value)
        self.book.anchor(100., rest=True, lifted=lambda: 10.)
        self.assertAlmostEqual(110., self.book.value)
        self.press("down", .8, wait=1.)
        self.assertAlmostEqual(110. - .8 * 10.24, self.book.value, delta=.3)
        self.rates.level, self.rates.seen = 8.9, self.rates.seen + 1
        self.assertAlmostEqual(110. - .8 * 8.9, self.book.value, delta=.3)

    def test_lift_is_worked_out_again_once_the_mount_is_known(self):
        """上次骑的是吊挂的，这次换成龙：召唤带高多少按哪一类算差四米，起飞认出来以后要跟着改。"""
        from src.kibo.flight_motion import FIXED, HANG, summon_rise
        self.rates.kind = HANG
        self.book.anchor(100., rest=True, lifted=lambda: summon_rise(self.rates.model, 1.5))
        self.assertAlmostEqual(100. + summon_rise(HANG, 1.5), self.book.value, delta=.1)
        self.rates.kind, self.rates.seen = FIXED, self.rates.seen + 1
        self.assertAlmostEqual(100. + summon_rise(FIXED, 1.5), self.book.value, delta=.1)

    def test_how_long_to_hold_to_come_out_that_high(self):
        from src.kibo.flight_motion import FIXED, HANG, summon_hold, summon_rise
        for kind in (FIXED, HANG):
            for metres in (0., 10., 32.):
                self.assertAlmostEqual(metres, summon_rise(kind, summon_hold(kind, metres)))

    def test_no_lift_means_standing_on_the_ground(self):
        self.book.anchor(100., rest=True, lifted=lambda: 0.)
        self.press("down", .8, wait=1.)
        self.assertAlmostEqual(100., self.book.value)

    def test_standing_still_after_landing_makes_the_next_climb_start_at_once(self):
        """有时一落地读数就掉到 0，游戏让人站住了：再升不用先掉头，同样按 1 秒多升五米。"""
        rises = []
        for stood in (False, True):
            self.book.anchor(120.)
            self.press("down", 3.)
            self.book.land(100., stood=stood)
            self.press("up", 1., wait=1.)
            rises.append(self.book.value - 100.)
        self.assertAlmostEqual(10.24 ** 2 / 20, rises[1] - rises[0], delta=.8)

    def test_cannot_be_under_the_ground(self):
        self.book.anchor(100.)
        self.book.at_least(103.)
        self.assertAlmostEqual(103., self.book.value)
        self.book.at_least(50.)
        self.assertAlmostEqual(103., self.book.value)

    def test_confidence_shrinks_with_every_move(self):
        self.book.anchor(100., rest=True)
        self.keys.key("forward", True)
        self.now += 60.
        self.assertLess(self.book.sigma, 1.2)                    # 一直平飞：没有新的误差
        for _ in range(8):
            self.press("up", 1., wait=1.)
            self.press("down", .8, wait=1.)
        self.assertTrue(2. < self.book.sigma < 6., self.book.sigma)
        self.book.anchor(100.)
        self.assertLess(self.book.sigma, 1.2)

    def test_bumping_into_something(self):
        self.book.anchor(100.)
        self.book.disturb()
        first = self.book.sigma
        self.assertGreater(first, 7.)
        self.book.disturb()
        self.assertAlmostEqual(first, self.book.sigma)           # 同一次擦碰不重复加
        self.book.anchor(100.)
        self.book.disturb(3.)
        self.assertLess(self.book.sigma, 4.)

    def test_first_reading_after_takeoff_redoes_the_climb(self):
        """传送后坐骑从最低一档起步（8.91），软件记着的还是上次的 10.24：读到以后从起飞重新算。"""
        self.book.anchor(100., rest=True)
        self.keys.key("up", True)
        self.now += 3.
        self.assertGreater(self.book.value, 127.)
        self.rates.learn_hover(891)
        self.assertAlmostEqual(100 + 8.91 * (3 - .223), self.book.value, delta=.3)
        self.rates.learn_hover(935)                              # 之后涨档：前面的不重算
        self.assertAlmostEqual(100 + 8.91 * (3 - .223), self.book.value, delta=.3)

    def test_recognising_the_mount_late_redoes_the_climb(self):
        """第一次起飞时还不知道是龙：认出来以后，从起飞重新算。"""
        self.rates.kind = None
        self.book.anchor(100., rest=True)
        self.keys.key("up", True)
        self.now += 2.
        self.assertGreater(self.book.value, 116.)
        self.rates.learn_hover(550)
        self.assertEqual(FIXED, self.rates.kind)
        self.assertAlmostEqual(100 + 5.5 * 2, self.book.value, delta=1.)

    def test_a_mount_you_sit_on_climbs_like_the_others_while_flying(self):
        """飞行坐骑停稳了按，每秒 5.5 米；飞着按，照飞行速度算。倒回去重推时也要记得当时停稳了没有。"""
        self.rates.kind, self.rates.level, self.rates.pitch = FIXED, 9.33, 17.
        self.book.anchor(100., rest=True)
        self.press("up", 2.)
        self.now += 1.
        self.assertAlmostEqual(111., self.book.value, delta=1.)
        self.keys.key("forward", True)
        self.now += 2.
        self.keys.key("forward", False)
        self.keys.key("up", True)
        self.now += 1.7
        self.keys.key("up", False)
        self.now += 1.5
        self.assertAlmostEqual(111. + 15.7, self.book.value, delta=1.6)

    def test_redoing_the_climb_does_not_count_the_way_twice(self):
        """实飞 20261222_103841：起飞十来秒后才读到速度，从起飞重推高度时把飞过的路又加了一遍，
        凭空多出一百米，「该走的」远大于实际走的，三次里两次因此误判成顶住。"""
        self.book.anchor(100., rest=True)
        self.press("up", 1.5)
        self.keys.key("forward", True)
        self.now += 10.
        before = self.book.far
        self.assertAlmostEqual(100., before, delta=4.)
        self.rates.level, self.rates.seen = 8.91, self.rates.seen + 1
        self.assertAlmostEqual(before, self.book.far, delta=.01)
        self.now += 2.
        self.assertAlmostEqual(before + 2 * 8.91, self.book.far, delta=.3)

    def test_nothing_is_redone_once_something_else_moved_us(self):
        """中途被地形托了一下、顶住过：按键推不出真实经过，不能从头重算。"""
        for bump in (lambda: self.book.at_least(200.), self.book.disturb, lambda: self.book.anchor(200.)):
            self.book.anchor(100., rest=True)
            self.press("up", 2.)
            bump()
            before = self.book.value
            self.rates.learn_hover(891)
            self.assertAlmostEqual(before, self.book.value)

    def test_something_overhead_stops_the_climb(self):
        """头顶 20 米有石板：按 6 秒也只到石板底下。原来账本照样往上加，偏高四十米，之后按错的高度往山里降。"""
        self.book.anchor(100., rest=True)
        self.book.lid(120.)
        self.press("up", 6., wait=1.5)
        self.assertAlmostEqual(120., self.book.value, delta=.1)
        self.assertAlmostEqual(120., self.book.settled(), delta=.1)
        self.book.lid(None)                                  # 从石板底下出来了
        self.press("up", 1., wait=1.5)
        self.assertGreater(self.book.value, 126.)

    def test_lid_a_little_below_the_estimate_pulls_it_under(self):
        """位置慢半拍：认出头顶有东西时，推算已经多升了一两米。"""
        self.book.anchor(121.5)
        self.book.lid(120.)
        self.assertAlmostEqual(120., self.book.value, delta=.1)

    def test_lid_far_below_means_we_are_above_it(self):
        self.book.anchor(150.)
        self.book.lid(120.)
        self.press("up", 1., wait=1.)
        self.assertGreater(self.book.value, 156.)

    def test_redoing_the_climb_keeps_the_lid(self):
        self.rates.level = 8.
        self.book.anchor(100., rest=True)
        self.book.lid(110.)
        self.press("up", 4., wait=.5)
        self.assertAlmostEqual(110., self.book.value, delta=.1)
        self.book.lid(None)
        self.now += 1.
        self.rates.learn_hover(1024)                         # 途中才读到真实速度：从起飞重推，那时头顶还有东西
        self.assertAlmostEqual(110., self.book.value, delta=.1)

    def test_new_fix_forgets_the_lid(self):
        self.book.anchor(100.)
        self.book.lid(105.)
        self.book.anchor(200., rest=True)
        self.press("up", 2., wait=1.)
        self.assertGreater(self.book.value, 215.)

    def test_a_press_that_did_nothing_is_taken_back(self):
        """2026-12-22 实飞 2268 秒：卡在枝叶里按了六秒多上升，速度读数一直是 0、人没动，账本却涨了七十米。"""
        self.book.anchor(250.)
        since = self.now
        self.press("up", 5.4, wait=.2)
        self.assertGreater(self.book.value, 290.)
        self.book.undo(since)
        self.assertAlmostEqual(250., self.book.value, delta=.5)
        self.assertGreater(self.book.sigma, 7.)
        self.now += 3.
        self.assertAlmostEqual(250., self.book.value, delta=.5)      # 松键后的惯性也不算

    def test_undo_without_a_known_height(self):
        self.book.undo(0.)
        self.assertIsNone(self.book.value)

    def test_time_does_not_pass_while_the_game_hangs(self):
        """实飞 20261222：按着降时画面卡了 2.3 秒，人只往前走了 12.9 米（该走 25 米）——卡住时游戏里的时间几乎没走。"""
        self.book.anchor(200.)
        self.press("up", 3.6, wait=2.)
        smooth = self.book.value - 200.
        self.book.anchor(200.)
        start = self.now
        self.press("up", 3.6 + 2., wait=2.)                 # 中间卡了 2 + GAME_STEP_S 秒
        self.assertGreater(self.book.value - 200., smooth + 15.)
        self.book.froze(start + 1., start + 3. + GAME_STEP_S)
        self.assertAlmostEqual(200. + smooth, self.book.value, delta=.5)
        self.assertGreater(self.book.sigma, 3.)
        self.now += 5.
        self.assertAlmostEqual(200. + smooth, self.book.value, delta=.5)

    def test_hang_is_known_while_the_key_is_still_down(self):
        self.book.anchor(200.)
        self.keys.key("down", True)
        self.now += 1.
        before = self.book.value
        self.now += 2.5
        self.book.froze(self.now - 2.5, self.now)
        self.assertAlmostEqual(before - GAME_STEP_S * 10.24, self.book.value, delta=.4)
        self.now += 1.
        self.assertAlmostEqual(before - (1. + GAME_STEP_S) * 10.24, self.book.value, delta=.4)

    def test_same_hang_reported_twice_counts_once(self):
        self.book.anchor(200.)
        self.keys.key("up", True)
        self.now += 4.
        self.book.froze(1., 3.4)
        once = self.book.value, self.book.sigma
        self.book.froze(1., 3.4)
        self.book.froze(1.6, 3.4)
        self.assertAlmostEqual(once[0], self.book.value, delta=.3)
        self.assertAlmostEqual(once[1], self.book.sigma, delta=.3)

    def test_hang_while_flying_level_costs_way_but_no_height(self):
        self.book.anchor(200.)
        self.keys.key("forward", True)
        self.now += 5.
        far, sigma = self.book.far, self.book.sigma
        self.book.froze(2., 4. + GAME_STEP_S)
        self.assertAlmostEqual(far - 2 * 10.24, self.book.far, delta=.2)
        self.assertAlmostEqual(200., self.book.value, delta=.01)
        self.assertAlmostEqual(sigma, self.book.sigma, delta=.01)

    def test_hang_reported_later_still_takes_the_way_off_once(self):
        self.book.anchor(200., rest=True)
        self.keys.key("forward", True)
        self.now += 6.
        far = self.book.far
        self.book.froze(2., 4. + GAME_STEP_S)
        self.rates.learn_slanted(1024)                     # 重推高度时，路不能又加一遍、也不能又减一遍
        self.now += 1.
        self.assertAlmostEqual(far - 10.24, self.book.far, delta=.3)

    def test_hang_before_the_last_fix_changes_nothing(self):
        self.book.anchor(200.)
        self.press("up", 2., wait=1.)
        self.book.anchor(150.)
        self.press("up", 1., wait=1.)
        value = self.book.value
        self.book.froze(.5, 2.)
        self.assertAlmostEqual(value, self.book.value, delta=.01)

    def test_hang_survives_redoing_the_takeoff(self):
        """起飞后第一次读到真实速度会从起飞重推一遍：卡住的那一段还是不能算。"""
        self.book.anchor(100., rest=True)
        start = self.now
        self.press("up", 4., wait=2.)
        self.book.froze(start + 1., start + 2. + GAME_STEP_S)
        self.rates.learn_hover(1024)
        self.assertAlmostEqual(100. + 3 * 10.24, self.book.value, delta=1.)

    def test_hang_right_after_a_fix(self):
        for fix in (lambda: self.book.anchor(100., rest=True), lambda: self.book.land(100.), lambda: self.book.bump(100., 1.)):
            fix()
            self.press("up", 2.4)
            self.book.froze(self.now - 2.4, self.now)
            self.assertLess(self.book.value, 100. + GAME_STEP_S * 10.24 + .1)
            self.assertGreater(self.book.settled(), 101.)
            self.now += 3.

    def test_short_or_odd_hangs(self):
        self.book.froze(0., 5.)                                    # 高度不知道时也不能出错
        self.assertIsNone(self.book.value)
        self.book.anchor(200.)
        self.press("up", 2., wait=1.)
        value = self.book.value
        for a, b in ((1., 1.2), (2., 1.), (50., 60.), (math.nan, 3.), (None, 1.)):
            self.book.froze(a, b)
            self.assertAlmostEqual(value, self.book.value, delta=.01)

    def test_forgets_when_told(self):
        self.book.anchor(100.)
        self.book.lose()
        self.assertIsNone(self.book.value)
        self.assertEqual(math.inf, self.book.sigma)
        self.book.at_least(100.)
        self.assertIsNone(self.book.value)

    def test_nonsense_heights_are_refused(self):
        self.book.anchor(100.)
        for value in (None, math.nan, math.inf, "3"):
            self.book.anchor(value)
            self.assertAlmostEqual(100., self.book.value)

    def test_knows_how_high_it_was_a_few_seconds_ago(self):
        """落地以后画面要停一会儿才认得出来，这段时间推算还在往下掉：要能查碰到那一刻推算有多高。"""
        self.book.anchor(150.)
        seen = {}
        self.keys.key("down", True)
        for _ in range(40):
            self.now += .1
            seen[round(self.now, 1)] = self.book.value
        self.assertAlmostEqual(seen[2.], self.book.at(2.), delta=.3)
        self.assertAlmostEqual(seen[3.1], self.book.at(3.1), delta=.3)
        self.assertAlmostEqual(self.book.value, self.book.at(99.), delta=.01)
        self.assertAlmostEqual(150., self.book.at(-5.), delta=.2)

    def test_the_past_starts_at_the_last_fix(self):
        self.book.anchor(100., rest=True)
        self.press("up", 3., wait=1.)
        self.book.anchor(80.)
        self.assertAlmostEqual(80., self.book.at(1.), delta=.01)
        self.book.lose()
        self.assertIsNone(self.book.at(1.))

    def test_distance_flown_is_counted(self):
        self.keys.key("forward", True)
        before = self.book.far
        self.now += 2.
        self.assertAlmostEqual(2 * 10.24 - 2.6, self.book.far - before, delta=.3)

    def test_old_track_interface_still_works(self):
        """旧代码会来报按键时长；这里已经照按键算过了，不能再加一遍。"""
        self.book.anchor(100.)
        moves = self.book.moves
        self.book.climbed(1.)
        self.book.descended(1., rate=2.)
        self.book.moved(None)
        self.assertGreater(self.book.moves, moves)
        self.assertAlmostEqual(100., self.book.value)
        self.assertAlmostEqual(10.24, self.book.up)
        self.assertAlmostEqual(10.24, self.book.down)


if __name__ == "__main__":
    unittest.main()
