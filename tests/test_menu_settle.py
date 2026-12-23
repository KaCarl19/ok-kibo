"""在模拟时钟下核对各类菜单首次采样的时限。不启动应用或子会话。"""
import unittest
from unittest.mock import Mock, patch

from src.kibo import mesh_station

if __package__:
    from .test_ai_control import Task
    from .test_mesh_station import box, screen
else:
    from test_ai_control import Task
    from test_mesh_station import box, screen


class Clock:
    def __init__(self):
        self.elapsed = self.wall_shift = 0.
        self.sleeps = []

    def sleep(self, delta):
        self.sleeps.append(delta)
        self.elapsed += delta+.00001

    def time(self):
        return self.elapsed+900.+self.wall_shift

    def monotonic(self):
        return self.elapsed+15.

    def perf_counter(self):
        return self.elapsed


class SettleTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.reader = Mock()
        self.reader.read.return_value = (object(), None, 0., 0.)

    def sample(self, intent="open_map", *, ttl=2., effect=None):
        task = Task()
        task._ai_deadline = self.clock.monotonic()+ttl

        def guard(*args, **kwargs):
            self.assertFalse(kwargs["before"])
            if effect:
                effect(self.clock)

        with patch.dict(task._post_frame.__globals__, time=self.clock), \
                patch.object(task, "_guard_child", side_effect=guard) as check:
            task._post_frame({"intent": intent}, self.reader)
        return check.call_count

    def test_only_map_open_and_exit_wait_longer(self):
        self.assertEqual(mesh_station.WORLD["open_map"], "m")
        for intent, expect in (("open_map", 1.12), ("open_cards", .6), ("exit_map", 1.12),
                               ("exit_cards", .6), ("card_hover", .6), ("card_back", .6),
                               ("card_down", .6), ("select", .15), ("pan", .15), ("transfer", .15)):
            with self.subTest(intent=intent):
                self.clock = Clock()
                self.reader.reset_mock()
                self.sample(intent)
                self.reader.read.assert_called_once_with()
                self.assertGreaterEqual(self.clock.elapsed, expect)
                self.assertAlmostEqual(self.clock.elapsed, expect, places=4)
                if expect > .15:
                    self.assertLessEqual(max(self.clock.sleeps), .10)

    def test_wait_with_guard_delay(self):
        for delay in (.001, .015625, .032):
            def delayed(clock):
                clock.elapsed += delay

            self.clock = Clock()
            self.assertLessEqual(self.sample(effect=delayed), 13)
            self.assertGreaterEqual(self.clock.elapsed, 1.12)
            self.assertLess(self.clock.elapsed, 1.2)

    def test_first_frame_rejection_survives_late_transition(self):
        # 标题以实际采样时刻为准。识字期间即使页面已就绪，仍不能改用后来的成功帧。
        for ready in (.30, 1.02, 1.03, 1.10, 1.12, 1.121, 1.18, float("inf")):
            for latency in (.08, .15):
                with self.subTest(ready=ready, latency=latency):
                    clock, reader, task = Clock(), Mock(), Task()
                    task._ai_deadline = clock.monotonic()+4.
                    taken = []

                    def read():
                        taken.append(clock.elapsed)
                        clock.elapsed += latency
                        return screen(), None, clock.monotonic(), 0.

                    def boxes(_, *, fresh):
                        self.assertTrue(fresh)
                        clock.elapsed += .30
                        return [box("冒险地图" if taken[-1] >= ready else "合成过渡")]

                    reader.read.side_effect = read
                    reader.timing_ms = (round(latency*1000), 0)
                    with patch.dict(task._post_frame.__globals__, time=clock), \
                            patch.object(task, "_guard_child"), patch.object(task, "_boxes", side_effect=boxes):
                        if ready <= 1.12:
                            task._review_menu(dict(intent="open_map"), reader)
                            self.assertEqual(len(taken), 2)
                            self.assertGreater(taken[-1], 1.20)
                        else:
                            with self.assertRaisesRegex(mesh_station.Hold, "开图后未确认") as caught:
                                task._review_menu(dict(intent="open_map"), reader)
                            self.assertEqual(caught.exception.map_page_v1["frame"], 1)
                            self.assertFalse(caught.exception.map_page_v1["left"])
                            self.assertEqual(len(taken), 1)
                        self.assertAlmostEqual(taken[0], 1.12, places=4)

    def test_extension_rechecks_focus_deadline_max_wait_and_clocks(self):
        def abort(clock):
            if clock.elapsed > .68:
                raise ValueError("changed")

        def wall(clock):
            if clock.elapsed > .68:
                clock.wall_shift = .04

        def too_late(clock):
            if clock.elapsed > .68:
                clock.elapsed = 1.201

        def reversal(clock):
            if clock.elapsed > .68:
                clock.elapsed = .58

        for effect, ttl, why in ((abort, 2., "changed"), (None, .85, "过期"), (None, 1.119, "过期"), (wall, 2., "时钟"),
                                 (too_late, 2., "过期"), (reversal, 2., "时钟")):
            with self.subTest(effect=effect, ttl=ttl):
                self.clock = Clock()
                with self.assertRaisesRegex(ValueError, why):
                    self.sample(ttl=ttl, effect=effect)
                self.reader.read.assert_not_called()
