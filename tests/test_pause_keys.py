"""用户按暂停：按着的键要松开，继续以后再按回去（不然角色会一直往前飞）。"""
import threading
import time
import types
import unittest
from unittest import mock

from src.kibo.flight_motion import FlightKeys
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask


class PauseTests(unittest.TestCase):
    def setUp(self):
        self.now, self.calls = 100., []
        task = self.task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {"前进键": "w"}
        task._pressed, task._holding, task._forward_since = {"w"}, True, 0.
        task._child = types.SimpleNamespace(call=self.call)
        task._flight_keys = FlightKeys(clock=lambda: self.now, drop_s=2.)
        task._flight_keys.key("forward", True)
        task._paused, task._require_front, task._keep_forward = False, lambda: None, lambda: None
        task.log_info = mock.Mock()
        self.executor = types.SimpleNamespace(is_executor_thread=lambda: False)
        task.__dict__["executor"] = self.executor
        self.enterContext(mock.patch.object(module.time, "sleep", self.pass_time))
        self.enterContext(mock.patch.object(module, "Thread", self.run_now))
        self.enterContext(mock.patch.object(KiboRouteTask, "_keep_forward", lambda task: None))
        self.enterContext(mock.patch.object(KiboRouteTask.__mro__[1], "pause", create=True,
                                            new=lambda task: self.calls.append("暂停") or setattr(task, "_paused", True)))

    def pass_time(self, seconds):
        self.now += seconds

    def run_now(self, target, daemon=True):
        return types.SimpleNamespace(start=target)

    def call(self, cmd, **options):
        self.calls.append((cmd, options.get("key")))
        self.task._child_called(cmd, options)

    def test_everything_is_released_after_the_task_has_stopped(self):
        self.task.pause()
        self.assertEqual("暂停", self.calls[0])
        self.assertIn(("release_all", None), self.calls)
        self.assertFalse(self.task._flight_keys.forward_at(self.now))

    def test_long_forward_needs_one_more_tap(self):
        """长按前进约三秒，游戏会自己一直往前走，松开也不停。"""
        with mock.patch.object(module.time, "monotonic", lambda: 50.):
            self.task.pause()
        self.assertIn(("tap", "w"), self.calls)

    def test_forward_is_pressed_again_afterwards(self):
        self.task.pause()
        self.task._paused = False
        self.calls.clear()
        self.task._hold_forward(True)
        self.assertEqual([("key_down", "w")], self.calls)
        self.assertTrue(self.task._holding)
        self.calls.clear()
        self.task._hold_forward(True)
        self.assertEqual([], self.calls)

    def test_a_key_pressed_just_as_it_paused_is_caught(self):
        """按暂停的那一刻，任务可能正要按键：过一会儿再松一遍。"""
        self.task.pause()
        self.assertGreaterEqual(self.calls.count(("release_all", None)), 2)

    def test_resumed_quickly_is_left_alone(self):
        def released(cmd, **options):
            self.call(cmd, **options)
            self.task._paused = False                  # 刚松一次用户就点了继续
        self.task._child.call = released
        self.task.pause()
        self.assertEqual(1, self.calls.count(("release_all", None)))

    def test_foreground_mode_releases_each_key(self):
        self.task._child, freed = None, []
        self.task._pressed = {"w", "space"}
        self.task._force_release = freed.append
        self.task.pause()
        self.assertEqual({"w", "space"}, set(freed))

    def test_a_broken_helper_does_not_break_the_pause(self):
        self.task._child.call = mock.Mock(side_effect=OSError("断了"))
        self.task.pause()
        self.assertTrue(self.task._paused)

    def test_ui_is_told_that_keys_are_up(self):
        self.assertIs(True, KiboRouteTask.KEYS_UP_ON_PAUSE)


class StillTests(unittest.TestCase):
    """框架的暂停不拦单个任务：主线程自己要停住。用真的 pause、sleep、_hold_forward、_require_front，只有键盘和前台是假的。"""

    def setUp(self):
        self.enterContext(mock.patch.multiple(module, PAUSE_LIFT_S=(0., .02, .05), FORWARD_PING_S=.05))
        self.enterContext(mock.patch("ok.task.task.communicate"))
        self.down, self.log, self.front, self.over = set(), [], True, threading.Event()
        controller = types.SimpleNamespace(press=self.press, release=lambda key: (self.log.append("松"), self.down.discard(key)))
        keys = types.SimpleNamespace(_key_controller=lambda key: (controller, key),
                                     send_key_down=lambda key: self.front and self.press(key), send_key_up=lambda key: self.front and controller.release(key))
        task = self.task = KiboRouteTask.__new__(KiboRouteTask)
        task._executor = types.SimpleNamespace(interaction=keys, reset_scene=lambda **_: None, check_enabled=lambda **_: None, start=lambda: None,
                                               pause=lambda one: None, is_executor_thread=lambda: False)
        vars(task).update(config={"前进键": "w"}, _holding=False, _paused=False, _child=None, _pressed=set(), _took_over=True, _ai_on=False,
                          log_info=mock.Mock(), _game_front=lambda: self.front)
        self.addCleanup(lambda: vars(task).update(_holding=False, _paused=False))
        self.addCleanup(self.over.set)

    def press(self, key):
        self.log.append("按")
        self.down.add(key)

    def fly(self, *steps):
        """主线程一圈一圈往前飞；steps 是 (第几秒, 做什么)。返回每一步做完以后按下了几回。"""
        begun, seen = time.monotonic(), []

        def go():
            for at, do in steps:
                time.sleep(max(0., begun + at - time.monotonic()))
                do()
                seen.append((self.log.count("按"), set(self.down)))
            self.over.set()
        threading.Thread(target=go, daemon=True).start()
        while not self.over.is_set():
            self.task._hold_forward(True)
            self.task.sleep(.03)
        return seen

    def test_nothing_is_pressed_until_he_goes_on(self):
        _, first, last, _, on = self.fly((.2, self.task.pause), (.4, lambda: None), (.9, lambda: None), (1., self.task.unpause), (1.9, lambda: None))
        self.assertEqual((first, set()), (last, last[1]), "暂停着又按了键")
        self.assertEqual({"w"}, on[1], "点了继续要接着往前飞")

    def test_he_plays_himself_while_it_is_paused(self):
        """暂停着切出去、又切回游戏自己玩：一个键都不能按。点了继续，人还没回来的，等他回来。"""
        go = lambda front: lambda: setattr(self, "front", front)
        seen = self.fly((.2, go(False)), (.4, self.task.pause), (.6, go(True)), (1.6, go(False)), (1.7, self.task.unpause), (2.5, lambda: None), (2.6, go(True)), (3.5, lambda: None))
        self.assertEqual((1, set()), seen[3])
        self.assertEqual((1, set()), seen[5], "人还在别的窗口里")
        self.assertEqual({"w"}, seen[7][1])

    def test_the_pause_is_not_counted_as_time_spent_flying(self):
        self.fly((.2, self.task.pause), (1.2, self.task.unpause), (2., lambda: None))
        self.assertAlmostEqual(1., self.task._refresh_paused, delta=.25)
        self.assertEqual(1, self.task._aways, "停着的时候他可能转过镜头、挪过地图，先前看到的不算数")

    def test_those_that_wait_by_themselves_are_not_held_up(self):
        """打群落、去抓奇波的，停下来以后自己在等他点继续，还要听别处来的「继续」：不能把它们卡在一次等待里。键一样不按。"""
        for name, value in (("hunt", object()), ("_waits_itself", True)):
            with self.subTest(name):
                setattr(self.task, name, value)
                self.task._paused, begun = True, time.monotonic()
                self.task._hold_forward(True)
                self.task.sleep(.05)
                self.assertLess(time.monotonic() - begun, .5)
                self.assertEqual((set(), False), (self.down, self.task._holding))
                self.task._paused = False
                delattr(self.task, name)

    def test_a_pause_left_over_from_last_time(self):
        """上一趟暂停着就停了：框架不清，这一趟一开始就会停在那里等「继续」，首页却写着正在跑。"""
        self.task._paused, seen = True, []
        with mock.patch.object(KiboRouteTask, "_run_route", lambda task: seen.append(task._paused)), mock.patch("src.kibo.stall_watch.StallWatch"):
            self.task._run_watched()
        self.assertEqual([False], seen)

    def test_a_measured_turn_does_not_count_the_pause_twice(self):
        """量镜头转速的那十来秒本来就整段不算。里面暂停过的再扣一遍，导航的钟会往回走，卡住了也发现不了。"""
        task, now = self.task, [100.]
        vars(task).update(_rates_due="量一下，十来秒", _rates_next=0., _refresh_paused=5., _in_navigation=True, _in_combat=lambda: False, _mounted=lambda: True,
                          _wheel_hud=lambda: "空中", _recorder=None, next_frame=lambda: None, info_set=mock.Mock())

        def follow(*_):
            now[0] += 60.                       # 量到一半停了一分钟
            task._refresh_paused += 60.
            return None, "没量成"
        with mock.patch.object(module, "time", types.SimpleNamespace(monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))), \
                mock.patch("src.kibo.camera_rate.follow", follow):
            task._learn_rates()
        self.assertAlmostEqual(5. + now[0] - 100., task._refresh_paused, delta=.01)


if __name__ == "__main__":
    unittest.main()
