"""跑图任务把真实地形飞行接上去的几处：按键时读速度、挂钩子、按真实高度算扫描覆盖、绕山、补飞。"""
import math
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from ok.task.exceptions import CaptureException

from src.kibo.altitude_ledger import AltitudeLedger
from src.kibo.coverage import Coverage
from src.kibo.exact_ground import Skyline
from src.kibo.flight_motion import FlightKeys
from src.kibo.flight_rates import FlightRates
from src.kibo.route import Route, Waypoint
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import FOLLOW_CLEARANCE, FOLLOW_SWITCH, KiboRouteTask, _avoid_hills
from tests.test_exact_ground import make, px


class Keys:
    """只有按键、时钟和画面的假任务。读数由 speed(按下后多少秒) 给出，画面停住多少秒由 still 给出。"""

    def __init__(self, speed, holding=False, ready=True, capture=None, still=lambda t: 0.):
        self.now, self.pressed, self.speed, self.capture, self.still = 100., [], speed, capture, still
        self._holding, self._in_navigation, self._pressed = holding, True, set()
        self._flight_rates = FlightRates()
        self._watch_ready = (lambda: ready) if ready is not None else None
        self._recorder = Mock()
        self.started = None

    def _require_front(self):
        pass

    def send_key_down(self, key):
        self.started = self.now
        self.pressed.append((key, "down", self.now))

    def send_key_up(self, key):
        self.pressed.append((key, "up", self.now))

    def sleep(self, seconds):
        self.now += seconds

    def press(self, key, seconds):
        def shoot(task):
            self.now += .03
            if self.capture:
                raise self.capture
            return "画面"

        class Scene:
            moved, shift = True, None

            def __init__(scene, slowed):
                self.slowed = slowed

            def feed(scene, frame, t):
                return None if frame is None else self.still(t)
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)
        with patch.object(module, "time", clock), patch.object(module, "_short_capture", shoot), \
                patch("src.kibo.still_watch.StillWatch", Scene), \
                patch("src.kibo.speed_gauge.read_speed", lambda frame: None if frame is None else self.speed(self.now - self.started)):
            return KiboRouteTask._tap(self, key, seconds)

    @property
    def last(self):
        return vars(self).get("_last_hold")


def ramp(top):
    """画面上的数字按下后约 0.9 秒才跟上。"""
    return lambda t: 0 if t < .2 else top if t > .9 else round(top * (t - .2) / .7)


class WatchedPressTests(unittest.TestCase):
    def test_only_a_real_stop_counts_on_the_way_up(self):
        """往上升，画面慢下来不算，要真的停住；往下降，慢下来就是快碰到地了，早点松键。"""
        from src.kibo.still_watch import SLOWED
        for key, slowed in (("space", 0.), ("ctrl", SLOWED)):
            with self.subTest(key):
                keys = Keys(ramp(935))
                keys.press(key, 1.)
                self.assertEqual(slowed, keys.slowed)

    def test_a_still_picture_only_counts_when_something_is_overhead(self):
        """弗利斯实飞：头顶空着、满眼是远山，升着画面也几乎不动，当成顶到了东西，高度少算 13 米。先问数据，头顶空的就不看画面。"""
        for near, key, held in ((False, "space", 3.), (True, "space", 1.7), (False, "ctrl", .9)):
            with self.subTest(near=near, key=key):
                keys = Keys(ramp(935), still=lambda t: max(0., t - .6))
                keys._roof_near = Mock(return_value=near)
                self.assertAlmostEqual(held, keys.press(key, 3.), delta=.3)
                self.assertEqual(held < 3., keys.last.blocked)
                self.assertEqual(key == "space", keys._roof_near.called)

    def test_hover_climb_learns_the_speed(self):
        keys = Keys(ramp(935))
        self.assertAlmostEqual(2., keys.press("space", 2.), delta=.05)
        self.assertEqual((935, "吊挂"), (keys.last.reading, keys._flight_rates.kind))
        self.assertAlmostEqual(9.35, keys._flight_rates.level)
        self.assertAlmostEqual(9.35 * 2, keys.last.metres, delta=.5)             # 站着按的，松开以后停稳了才走
        self.assertEqual([("space", "down"), ("space", "up")], [k[:2] for k in keys.pressed])

    def test_touching_ground_releases_the_key_although_the_number_stays_up(self):
        """2026-12-22 标定飞行：碰地后读数仍是全速，只有画面停住。"""
        keys = Keys(ramp(935), still=lambda t: max(0., t - 2.))
        held = keys.press("ctrl", 8.)
        self.assertLess(held, 2.5)
        self.assertTrue(keys.last.blocked)

    def test_lifting_off_right_after_landing_is_not_cut_short(self):
        """实飞 20261222_124122 第 893 秒：点完地马上升，人先掉头，画面正好静了一下，被当成顶到东西。"""
        turning = lambda t: round(1024 * abs(t - .65) / .65) if t < 1.3 else 1024
        keys = Keys(turning, still=lambda t: t - 1.2 if 1.2 < t < 1.5 else 0.)
        self.assertAlmostEqual(1.95, keys.press("space", 1.95), delta=.05)
        self.assertFalse(keys.last.blocked)

    def test_capture_failure_never_shortens_or_sticks_the_press(self):
        keys = Keys(ramp(935), capture=CaptureException("画面断了"))
        self.assertAlmostEqual(1.5, keys.press("space", 1.5), delta=.05)
        self.assertEqual("up", keys.pressed[-1][1])
        self.assertFalse(keys.last.blocked)
        self.assertIsNone(keys.last.reading)

    def test_navigation_decides_when_to_release_while_flying_forward(self):
        keys, asked = Keys(ramp(1024), holding=True, still=lambda t: 9.), []
        keys._hold_hook = lambda t: asked.append(t) or len(asked) >= 3
        held = keys.press("space", 4.)
        self.assertLess(held, 1.4)
        self.assertEqual(3, len(asked))
        self.assertTrue(keys.last.forward)
        self.assertFalse(keys.last.blocked)

    def test_hover_presses_are_not_interrupted_by_navigation(self):
        keys = Keys(ramp(935))
        keys._hold_hook = Mock(return_value=True)
        self.assertAlmostEqual(2., keys.press("space", 2.), delta=.05)
        keys._hold_hook.assert_not_called()

    def test_error_in_navigation_still_releases_the_key(self):
        keys = Keys(ramp(1024), holding=True)
        keys._hold_hook = Mock(side_effect=ValueError("算错了"))
        with self.assertRaises(ValueError):
            keys.press("space", 4.)
        self.assertEqual("up", keys.pressed[-1][1])

    def test_other_keys_and_other_modes_are_untouched(self):
        for keys, key in ((Keys(ramp(935)), "f"), (Keys(ramp(935), ready=False), "space"), (Keys(ramp(935), ready=None), "space")):
            self.assertAlmostEqual(.5, keys.press(key, .5), delta=.01)
            self.assertIsNone(keys.last)
        keys = Keys(ramp(935))
        keys._in_navigation = False
        keys.press("space", .5)
        self.assertIsNone(keys.last)

    def test_result_is_taken_only_once_and_never_left_from_before(self):
        keys = Keys(ramp(935))
        keys.press("space", 1.5)
        self.assertIsNotNone(KiboRouteTask._take_hold(keys))
        self.assertIsNone(KiboRouteTask._take_hold(keys))
        keys.press("space", 1.5)
        keys.press("f", .1)
        self.assertIsNone(KiboRouteTask._take_hold(keys))

    def hang(self, keys, at, seconds):
        """按下 at 秒以后，下一次取画面要等 seconds 秒：游戏卡住了。"""
        sleep, hung = keys.sleep, []

        def slow(wait):
            sleep(wait)
            if not hung and keys.started is not None and keys.now - keys.started > at:
                hung.append(keys.now)
                keys.now += seconds
        keys.sleep = slow
        return hung

    def test_press_is_made_up_for_while_the_game_hangs(self):
        """实飞 20261222_115306：按着降时画面卡了 2.3 秒，人只走了一半的路。卡住的时间不算，补按回来。"""
        keys, told = Keys(ramp(935)), []
        keys._stall_hook = lambda a, b: told.append((a - keys.started, b - a)) or b - a - .4
        self.hang(keys, 1., 2.)
        held = keys.press("space", 2.)
        self.assertEqual(1, len(told))
        self.assertAlmostEqual(1., told[0][0], delta=.15)
        self.assertAlmostEqual(2.1, told[0][1], delta=.15)
        self.assertAlmostEqual(2. + told[0][1] - .4, held, delta=.06)
        self.assertAlmostEqual(keys._flight_rates.gain(1, 2., False, rest=True), keys.last.metres, delta=.6)      # 记下的升降也不含卡住那段

    def test_short_waits_are_not_a_hang(self):
        keys = Keys(ramp(935))
        keys._stall_hook = Mock(return_value=0.)
        self.hang(keys, 1., .4)
        self.assertAlmostEqual(2., keys.press("space", 2.), delta=.05)
        keys._stall_hook.assert_not_called()

    def test_hang_that_let_the_key_go_ends_the_press(self):
        """卡得太久，子会话助手自己把键松了：不再空等，回主循环重新看。"""
        keys = Keys(ramp(935))
        keys._stall_hook = lambda a, b: None
        self.hang(keys, .5, 3.)
        self.assertLess(keys.press("space", 6.), 3.8)

    def test_helper_is_kept_awake_while_the_press_is_longer_than_planned(self):
        keys = Keys(ramp(935))
        keys._child = Mock()
        keys._stall_hook = lambda a, b: b - a - .4
        self.hang(keys, .3, 1.8)
        keys.press("space", 1.4)
        self.assertGreaterEqual(keys._child.call.call_count, 2)

    def test_hang_without_anyone_listening(self):
        keys = Keys(ramp(935))
        self.hang(keys, .5, 1.5)
        self.assertAlmostEqual(2., keys.press("space", 2.), delta=.15)

    def test_interrupted_press_counts_only_until_the_interruption(self):
        keys = Keys(ramp(935))
        sleep = keys.sleep

        def interrupted(seconds):
            sleep(seconds)
            if keys._tap_interrupted is None and keys.now - keys.started > 1.:
                keys._tap_interrupted = keys.now
        keys.sleep = interrupted
        self.assertLess(keys.press("space", 5.), 1.2)


class KeyRecordTests(unittest.TestCase):
    """高度是照按键推的：每一次按下松开都要记到，不管是哪段代码发的。"""

    def setUp(self):
        self.now = 100.
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=Mock())
        patched = patch.object(module, "time", clock)
        patched.start()
        self.addCleanup(patched.stop)
        self.child = Mock()
        self.task = SimpleNamespace(config={"前进键": "e"}, _child=self.child, _pressed={"e"}, _holding=True, log_info=Mock())
        self.task.send_key_down = lambda key: self.child.pressed(key)
        self.task.send_key_up = lambda key: self.child.released(key)
        self.task._require_front = Mock()
        self.keys = KiboRouteTask._open_flight_keys(self.task)

    def heard(self, cmd, **kwargs):
        KiboRouteTask._child_called(self.task, cmd, kwargs)

    def spans(self, a, b):
        return [(round(s - 100, 2), round(e - 100, 2), f, v) for s, e, f, v in self.keys.spans(a + 100, b + 100)]

    def test_what_is_already_held_counts_from_the_start(self):
        self.assertEqual([(0., 1., True, 0)], self.spans(0., 1.))
        self.assertIs(self.keys, KiboRouteTask._open_flight_keys(self.task))

    def test_every_command_of_the_helper_is_noted(self):
        self.now = 101.; self.heard("key_down", key="space")
        self.now = 102.; self.heard("key_up", key="space")
        self.now = 102.5; self.heard("tap", key="ctrl", seconds=.3)
        self.now = 103.; self.heard("move_relative", dx=3, dy=0)
        self.now = 104.; self.heard("release_all")
        self.assertEqual([(0., 1., True, 0), (1., 2., True, 1), (2., 2.2, True, 0), (2.2, 2.5, True, -1), (2.5, 4., True, 0), (4., 5., False, 0)],
                         self.spans(0., 5.))

    def test_silence_means_the_helper_let_go(self):
        self.now = 101.; self.heard("ping")
        self.assertEqual([(0., 3., True, 0), (3., 4., False, 0)], self.spans(0., 4.))

    def test_forward_is_pressed_again_after_the_helper_let_go(self):
        """隔了好几秒没发消息，助手已经松了前进：软件以为还按着，会当成撞墙。"""
        self.now = 106.
        with patch.object(KiboRouteTask, "_keep_forward"):
            KiboRouteTask._hold_forward(self.task, True)
        self.child.pressed.assert_called_once_with("e")
        self.assertTrue(self.task._holding)

    def test_forward_is_left_alone_while_it_is_really_held(self):
        self.now = 101.
        with patch.object(KiboRouteTask, "_keep_forward"):
            KiboRouteTask._hold_forward(self.task, True)
        self.child.pressed.assert_not_called()

    def test_starts_over_when_the_keys_go_another_way(self):
        """同一次开着软件，先在后台桌面跑、再改成前台窗口跑：前台没有助手，按久了不会有人替它松键。"""
        self.task._child = None
        host = KiboRouteTask._open_flight_keys(self.task)
        self.assertIsNot(self.keys, host)
        self.assertIsNone(host.drop_s)
        self.assertTrue(host.forward_at(self.now + 60))
        self.task._child = self.child
        self.assertIsNotNone(KiboRouteTask._open_flight_keys(self.task).drop_s)

    def test_nothing_is_noted_before_it_is_needed(self):
        del self.task._flight_keys
        self.heard("key_down", key="space")
        KiboRouteTask._note_key(self.task, "space", True)
        self.assertNotIn("_flight_keys", vars(self.task))


class KeepForwardTests(unittest.TestCase):
    def run_thread(self, *, quiet_after=math.inf, stop_after=math.inf):
        """跑一遍保活线程，返回打了几次招呼。"""
        now, child = [0.], Mock()
        task = SimpleNamespace(_child=child, _holding=True)

        def sleep(seconds):
            now[0] += seconds
            if now[0] < quiet_after:
                task._main_beat = now[0]
            if now[0] >= stop_after:
                task._holding = False
        with patch.object(module, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)), patch.object(module, "Thread") as thread:
            KiboRouteTask._keep_forward(task)
            thread.call_args.kwargs["target"]()
        return child.call.call_count, now[0]

    def test_pings_until_forward_is_released(self):
        count, _ = self.run_thread(stop_after=30.)
        self.assertGreater(count, 40)

    def test_stops_when_the_program_has_hung(self):
        """软件卡死时不能一直替它按着前进。"""
        _, ended = self.run_thread(quiet_after=10.)
        self.assertLess(ended, 18.)


class AttachTests(unittest.TestCase):
    def attach(self, ground, follow=True, flying=True):
        task = SimpleNamespace(config={FOLLOW_SWITCH: follow, FOLLOW_CLEARANCE: 15.}, log_info=Mock(), frame=None,
                               _grid_context=lambda region: None, _take_hold=lambda: "量到的")
        nav = SimpleNamespace(exact_during=lambda t: False, exact_froze=lambda a, b: 0., exact_roof_near=lambda: False)
        if flying:
            nav.flight = SimpleNamespace(up=7., down=6.)
        with patch("src.kibo.exact_ground.ground_for", return_value=ground) as asked, \
                patch.object(module, "FLIGHT_RATES_FILE", Path("不存在/flight_rates.json")), \
                patch("src.kibo.game_version.last_seen", return_value=None):      # 别读本机真实记录
            KiboRouteTask._attach_terrain(task, nav, False)
            if hasattr(nav, "exact_source"):
                nav.found = nav.exact_source("xysg")
                asked.assert_called_with("xysg", 15.)
        return task, nav

    def test_everything_is_hooked_up(self):
        ground = make()
        task, nav = self.attach(ground)
        self.assertIs(ground, nav.found)
        self.assertIs(task._flight_rates, nav.flight_rates)
        self.assertIs(task._flight_keys, nav.flight_keys)
        task._flight_rates.sure = True
        KiboRouteTask._attach_exact(task, nav, 15.)            # 下一趟：坐骑可能换了，重新认
        self.assertFalse(task._flight_rates.sure)
        self.assertEqual("量到的", nav.take_hold())
        self.assertIsNone(nav.speed_now())
        self.assertEqual(0, nav.pitch_now())
        task._look_px = 212
        self.assertAlmostEqual(212 / 12.5 + .8, nav.pitch_now(), delta=.1)      # 斜着升降的角度照镜头真的低头多少算，不打折
        for value in (20., 20.5, 19.8):
            task._camera_pitch.feed(value)                      # 画面量到的比设定的准
        self.assertAlmostEqual(20., nav.pitch_now(), delta=.1)
        self.assertTrue(nav.exact_holds)
        self.assertIs(task._hold_hook, nav.exact_during)
        self.assertIs(task._stall_hook, nav.exact_froze)
        self.assertIs(task._roof_near, nav.exact_roof_near)
        self.assertIsNone(nav.scene_still())                   # 头一张画面还没有可比的
        self.assertTrue(nav.exact_level_sure())
        task._level_doubt = module.time.monotonic() + 9.       # 镜头有没有放平没看准：丢了定位不能照推算的位置接着飞
        self.assertFalse(nav.exact_level_sure())

    def test_flying_past_while_climbing_still_counts_as_seen(self):
        """2026-12-22 实飞：22 个登记点从旁边飞过去了，可是那几秒正按着空格边飞边升，主循环停着没记账，回头又补飞一遍。"""
        from src.kibo import swept
        ground = make()
        x, y = px(0., 0.)
        book, task = Coverage([SimpleNamespace(id="旁边那只", x=x, y=y)]), Mock()
        task._recorder = Mock()
        nav = SimpleNamespace(_exact=lambda: ground, owner_alt=SimpleNamespace(value=ground.surface(x, y) + 20., sigma=2.))
        with patch.object(module, "time") as clock:
            for beat in range(8):                                  # 每 0.35 秒一拍，一共 2.45 秒
                clock.monotonic.return_value = 50. + .35 * beat
                nav._exact_fix = SimpleNamespace(located=True, region="xysg", x=x + beat, y=y, m_per_px=.25, mounted=True)
                KiboRouteTask._book_while_holding(task, nav, "xysg", book)
        self.assertEqual({"旁边那只"}, book.scanned)
        rows = [{"type": "flight", "t": i, **call.kwargs} for i, call in enumerate(task._recorder.flight.call_args_list)]
        self.assertEqual(8, len(rows))
        self.assertEqual(8, sum(swept.reading(row) is not None and swept.reading(row)[3] is not None for row in rows))        # 大地图上「看过的地方」也算

    def test_nothing_is_booked_while_holding_without_a_position(self):
        ground, book, task = make(), Mock(), Mock()
        nav = SimpleNamespace(_exact=lambda: ground, owner_alt=SimpleNamespace(value=100., sigma=2.))
        good = dict(located=True, region="xysg", x=1., y=1., m_per_px=.25, mounted=True)
        for fix in (None, *(SimpleNamespace(**good | bad) for bad in ({"located": False}, {"region": "fls"}, {"mounted": None}, {"m_per_px": None}))):
            nav._exact_fix = fix
            KiboRouteTask._book_while_holding(task, nav, "xysg", book)
        nav._exact_fix, nav.owner_alt = SimpleNamespace(**good), None          # 高度不知道
        KiboRouteTask._book_while_holding(task, nav, "xysg", book)
        self.assertEqual([], book.mock_calls)
        task._recorder.flight.assert_not_called()

    def test_nest_icons_are_read_from_the_current_picture(self):
        """奇波蛋测高：每张图一个，喂的是现在的画面；看到了什么都写进记录。坏了就不再用，跑图照飞。"""
        task, nav = self.attach(make())
        nav._exact, task._recorder = lambda: nav.found, Mock()
        task.frame = "这一拍的画面"
        gauge = Mock(note={"eggs": [49]})
        gauge.feed.return_value = (118., 2.)
        with patch("src.kibo.nest_gauge.NestGauge", return_value=gauge) as made:
            self.assertEqual((118., 2.), nav.nest_height(1., 2., .25, 9., 120., 5.))
            self.assertEqual((118., 2.), nav.nest_height(1., 3., .25, 9.5, 120., 5.))
        made.assert_called_once_with(nav.found.data)
        gauge.feed.assert_any_call("这一拍的画面", 1., 2., .25, 9., 120., 5.)
        first = task._recorder.flight.call_args_list[0].kwargs
        self.assertEqual({"eggs": [49]}, first["nest"])
        self.assertEqual([1., 2.], first["nest_at"])
        gauge.note = {}
        nav.nest_height(1., 3., .25, 9.8, 120., 5.)
        self.assertEqual(2, task._recorder.flight.call_count)          # 没看到蛋就不写
        gauge.feed.side_effect = ValueError("画面坏了")
        self.assertIsNone(nav.nest_height(1., 3., .25, 10., 120., 5.))
        gauge.feed.side_effect = None
        self.assertIsNone(nav.nest_height(1., 3., .25, 10.5, 120., 5.))
        self.assertEqual(1, sum("奇波蛋" in str(c) for c in task.log_info.call_args_list))

    def test_forward_flight_only_believes_a_picture_that_really_stands_still(self):
        """刚停下来升完重新往前飞，画面比刚才慢很多但没停：不能当成顶住。"""
        with patch("src.kibo.still_watch.StillWatch") as watch:
            self.attach(make())
        watch.assert_called_once_with(slowed=0.)

    def test_switching_it_off_in_the_same_session_unhooks_everything(self):
        """审查：先开后关，按键还照新飞法提前松开。"""
        task, _ = self.attach(make())
        task.config[FOLLOW_SWITCH] = False
        KiboRouteTask._attach_terrain(task, SimpleNamespace(flight=SimpleNamespace(up=7., down=6.)), False)
        self.assertIsNone(task._hold_hook)
        self.assertIsNone(task._stall_hook)
        task._in_navigation, task._holding = True, True
        self.assertIsNone(KiboRouteTask._hold_watch(task, "space"))

    def test_nothing_changes_when_the_switch_is_off_or_on_foot(self):
        self.assertFalse(hasattr(self.attach(make(), follow=False)[1], "exact_source"))
        self.assertFalse(hasattr(self.attach(make(), flying=False)[1], "exact_source"))

    def test_side_step_stays_out_of_boss_land_and_cities(self):
        task, nav = self.attach(make())
        nav.owner_route, nav.owner_scale = SimpleNamespace(region="xysg"), 1.
        task._bosses = {"xysg": [(100., 0.)]}
        city = SimpleNamespace(crosses=lambda a, b: b[1] > 500)
        with patch("src.kibo.boundary.inside", lambda region, x, y, scale: x < 900), \
                patch("src.kibo.no_go.zones", return_value=[city]), \
                patch.object(module, "TERRITORY_FILE", "不存在.json"):
            self.assertTrue(nav.exact_allowed((0., 0.), (30., 0.)))
            self.assertFalse(nav.exact_allowed((0., 0.), (50., 0.)))     # 进了首领领地
            self.assertTrue(nav.exact_allowed((90., 0.), (110., 0.)))    # 已经在里面：往外走要放行
            self.assertFalse(nav.exact_allowed((0., 0.), (0., 600.)))
            self.assertFalse(nav.exact_allowed((800., 0.), (950., 0.)))

    def test_mounts_that_run_take_off_again_after_touching_down(self):
        """一碰地就在地上跑的坐骑：双击起飞，当场没认出飞起来也不许再按住升。还在空中的、提示认不出的照旧升。"""
        task, nav = self.attach(make())
        here = object()
        for hint, off in ((False, False), (None, False), (True, True)):
            with self.subTest(hint=hint):
                task._landed, task._state = Mock(return_value=hint), lambda: here
                task._takeoff_if_landed = Mock(return_value=False)
                self.assertEqual(off, nav.exact_leave_ground())
                self.assertEqual([call(here, confirmed=True)] if off else [], task._takeoff_if_landed.mock_calls)

    def test_does_not_touch_down_in_dangerous_places(self):
        task, nav = self.attach(make())
        nav.owner_route, nav.owner_scale = SimpleNamespace(region="xysg"), 1.
        task._in_combat = lambda: False
        task._bosses = {"xysg": []}
        clear = dict(probe_avoided=False, wet=False)

        def allowed(**change):
            state = {**clear, **change}
            with patch.object(module, "probe_avoided", return_value=state["probe_avoided"]), \
                    patch.object(nav, "_exact", lambda: SimpleNamespace(wet=lambda x, y, metres: state["wet"]), create=True), \
                    patch.object(KiboRouteTask, "_nearest_boss", lambda self, *a: state.get("boss")), \
                    patch("src.kibo.no_go.zones", return_value=state.get("zones", [])):
                return nav.exact_touch_ok(1., 2.)
        self.assertTrue(allowed())
        self.assertFalse(allowed(probe_avoided=True))
        self.assertFalse(allowed(wet=True))
        self.assertFalse(allowed(boss=(20., (0., 0.))))
        self.assertFalse(allowed(zones=[SimpleNamespace(contains=lambda p: True)]))
        task._level_doubt = module.time.monotonic() + 9.                # 镜头有没有放平没看准：可能在看天，画面不动不等于碰到地面
        self.assertFalse(allowed())
        task._level_doubt = module.time.monotonic() - 1.
        self.assertTrue(allowed())
        task._in_combat = lambda: True
        self.assertFalse(allowed())


class RowTests(unittest.TestCase):
    def test_record_tells_how_old_the_position_is(self):
        """位置是多久以前的画面认出来的：飞得快时差半秒就是五米，要能事后查。"""
        ground = make()
        x, y = px(0, 0)
        nav = SimpleNamespace(_exact=lambda: ground, owner_alt=None, fix_age=lambda fix: .4321)
        row = KiboRouteTask._exact_fields(SimpleNamespace(frame=None), nav, SimpleNamespace(x=x, y=y))
        self.assertEqual((.43, 100., None), (row["fix_age"], row["exact_ground"], row["exact_z"]))
        nav.fix_age = lambda fix: None
        self.assertIsNone(KiboRouteTask._exact_fields(SimpleNamespace(frame=None), nav, SimpleNamespace(x=x, y=y))["fix_age"])
        nav._exact = lambda: None
        self.assertEqual({}, KiboRouteTask._exact_fields(SimpleNamespace(frame=None), nav, SimpleNamespace(x=x, y=y)))


class CoverageTests(unittest.TestCase):
    """扫描范围是 100 米的球：人和奇波脚下的地面高度都知道，就能算准。"""

    def scan(self, z, base, sigma=1., at=(0., 0.), seconds=3.):
        book = Coverage([SimpleNamespace(id="甲", x=60., y=0.)])
        t = 0.
        while t <= seconds:
            book.observe_exact(t, at, 1., z, sigma, None, lambda x, y: base)
            t += .5
        return "甲" in book.scanned and "甲" in book.segment_scanned

    def test_uses_the_height_above_the_target_not_above_our_own_feet(self):
        self.assertTrue(self.scan(130., 100.))
        self.assertFalse(self.scan(130., 40.))     # 奇波在 90 米深的谷底，扫不到
        self.assertTrue(self.scan(130., 190.))     # 奇波在旁边山上，高 60 米，扫得到

    def test_doubtful_height_is_not_confirmed(self):
        self.assertFalse(self.scan(130., 100., sigma=30.))

    def test_needs_a_moment_and_known_ground(self):
        self.assertFalse(self.scan(130., 100., seconds=1.))
        self.assertFalse(self.scan(130., None))

    def test_height_comes_from_the_ledger(self):
        ground = make()
        book = AltitudeLedger(FlightRates(), FlightKeys(clock=lambda: 0.))
        nav = SimpleNamespace(_exact=lambda: ground, owner_alt=book)
        self.assertIsNone(KiboRouteTask._exact_height(nav, px(0, 0)))
        book.anchor(130., sigma=2.)
        value, sigma, agl, at = KiboRouteTask._exact_height(nav, px(0, 0))
        self.assertEqual((130., 2.), (value, sigma))
        self.assertAlmostEqual(30., agl, delta=.1)
        self.assertAlmostEqual(100., at(*px(5, 5)), delta=.1)
        nav._exact = lambda: None
        self.assertIsNone(KiboRouteTask._exact_height(nav, px(0, 0)))


class RerouteTests(unittest.TestCase):
    LINE = [(-160, 0), (-100, 0), (-40, 0), (20, 0), (80, 0), (140, 0)]

    def shift(self, ground):
        route = Route("线", "test", [Waypoint(*px(x, z)) for x, z in self.LINE])
        moved, far = _avoid_hills(route, None, ground=ground)
        return moved, far, [ground.data.world(p.x, p.y) for p in route.waypoints]

    def test_goes_round_a_hill_it_can_go_round(self):
        hill = make(height=lambda x, z: 100 + 60 * math.exp(-((x + 40) ** 2 + z ** 2) / 300))
        moved, far, after = self.shift(hill)
        self.assertGreater(moved, 0)
        self.assertGreaterEqual(abs(after[2][1]), 14)

    def test_flat_ground_stays_as_recorded(self):
        self.assertEqual((0, 0.), self.shift(make())[:2])

    def test_mountain_above_the_flight_ceiling_is_a_wall(self):
        ground = make(height=lambda x, z: 296. if abs(x) < 10 else 100., limit=300.)
        self.assertGreater(Skyline(ground).layers(*px(0, 0))[0], 500)
        self.assertAlmostEqual(100., Skyline(ground).layers(*px(50, 0))[0], delta=.1)


if __name__ == "__main__":
    unittest.main()
