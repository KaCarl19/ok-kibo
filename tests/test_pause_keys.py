"""用户按暂停：按着的键要松开，继续以后再按回去（不然角色会一直往前飞）。"""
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


if __name__ == "__main__":
    unittest.main()
