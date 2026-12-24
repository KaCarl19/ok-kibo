"""看门狗：没有进展时只触发一次，暂停不计时。"""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

from src.kibo.stall_watch import MESSAGE, StallWatch


class StallWatchTest(unittest.TestCase):
    def make(self, **kwargs):
        self.now, self.hits = 0.0, []
        return StallWatch(self.hits.append, clock=lambda: self.now, limit=180, **kwargs)

    def test_fires_once_after_the_limit(self) -> None:
        watch = self.make()
        self.now = 179
        self.assertFalse(watch.check())
        self.now = 181
        self.assertTrue(watch.check())
        self.now = 500
        self.assertFalse(watch.check())
        self.assertEqual(self.hits, [181])

    def test_beat_restarts_the_count(self) -> None:
        watch = self.make()
        self.now = 170
        watch.beat()
        self.now = 340
        self.assertFalse(watch.check())
        self.now = 351
        self.assertTrue(watch.check())

    def test_pause_does_not_count(self) -> None:
        state = {"paused": True}
        watch = self.make(paused=lambda: state["paused"])
        self.now = 1000
        self.assertFalse(watch.check())
        state["paused"] = False
        self.now = 1100
        self.assertFalse(watch.check())
        self.now = 1181
        self.assertTrue(watch.check())

    def test_repeated_status_and_noisy_or_missing_fixes_cannot_hide_stall(self):
        watch = self.make()
        watch.travel("xysg", 10, 8, .25)
        for self.now in range(1, 180):
            watch.beat()
            watch.travel("xysg", 10 + self.now % 8, 8, .25)
            watch.travel("xysg", float("nan"), 8, .25)
            watch.travel(None, None, None, None)
            self.assertFalse(watch.check())
        self.now = 180
        self.assertTrue(watch.check())
        self.assertIn("位移", watch.reason)
        self.assertEqual(self.hits, [180])

    def test_motion_rest_and_new_region_each_require_a_new_anchor(self):
        watch = self.make()
        for self.now, region, x in ((0, "fls", 0), (170, "fls", 8), (340, "xysg", 8)):
            watch.travel(region, x, 8, .25)
            self.assertFalse(watch.check())
        watch.rest()
        self.now = 520
        watch.beat()
        self.assertFalse(watch.check())
        self.now = 700
        self.assertTrue(watch.check())
        self.assertIn("线程", watch.reason)

    def test_pause_failure_does_not_kill_monitor(self):
        watch = self.make(paused=Mock(side_effect=[RuntimeError(), False]))
        with self.assertLogs("src.kibo.stall_watch", level="ERROR"):
            self.assertFalse(watch.check())
        self.now = 180
        self.assertTrue(watch.check())

    def test_concurrent_timeout_is_delivered_once(self):
        watch = self.make()
        self.now = 182
        with ThreadPoolExecutor(max_workers=8) as pool:
            hits = list(pool.map(lambda _: watch.check(), range(64)))
        self.assertEqual(sum(hits), 1)
        self.assertEqual(self.hits, [182])

    def test_stop_during_pause_probe_prevents_stale_timeout(self):
        entered, resume = Event(), Event()

        def paused():
            entered.set()
            resume.wait(2)
            return False

        watch = self.make(paused=paused)
        self.now = 360
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(watch.check)
            self.assertTrue(entered.wait(1))
            watch.stop()
            resume.set()
            self.assertFalse(result.result(timeout=1))
        self.assertFalse(self.hits)

    def test_start_and_stop_are_idempotent(self):
        watch = self.make().start()
        self.addCleanup(watch.stop)
        thread = watch._thread
        self.assertIs(watch.start()._thread, thread)
        watch.stop()
        self.assertFalse(thread.is_alive())
        watch.stop()
        self.now = 360
        self.assertFalse(watch.start().check())
        self.assertFalse(watch._thread.is_alive())

    def test_sleep_is_not_a_stall_and_the_count_starts_over(self):
        """电脑睡了 8 小时，看门狗比跑图先醒：不能说成 8 小时没有进展。醒来以后真没动静，照样停。"""
        watch = self.make()
        for self.now in (5, 10):
            self.assertFalse(watch.tick())
        self.now = woke = 10 + 8 * 3600
        with self.assertLogs("src.kibo.stall_watch", level="WARNING") as logs:
            self.assertFalse(watch.tick())
        self.assertIn("电脑刚才停了 480 分钟，重新开始计时", logs.output[0])
        for step in range(5, 180, 5):
            self.now = woke + step
            self.assertFalse(watch.tick())
        self.now = woke + 180
        self.assertTrue(watch.tick())
        self.assertEqual(([180], "任务线程没有响应"), (self.hits, watch.reason))

    def test_sleep_while_flying_does_not_count_as_no_movement(self):
        """正往前飞着睡过去。跑图先醒、报过平安，人还在原地，也不能怪它没动。醒来以后真的不动，照样停。"""
        watch = self.make()
        watch.travel("fls", 10, 8, .25)
        self.now = woke = 8 * 3600
        watch.travel("fls", 10, 8, .25)
        with self.assertLogs("src.kibo.stall_watch", level="WARNING"):
            self.assertFalse(watch.tick())
        for step in range(5, 185, 5):
            self.now = woke + step
            watch.travel("fls", 10, 8, .25)
            self.assertFalse(watch.tick())
        self.now = woke + 185
        self.assertTrue(watch.tick())
        self.assertEqual(([180], "持续前进但未确认位移"), (self.hits, watch.reason))

    def test_ordinary_checks_never_restart_the_count(self):
        """平时 5 秒一次、偶尔慢到二十几秒，都不算电脑停过，180 秒照停，也不记那句话。"""
        for gap in (5, 29):
            with self.subTest(gap=gap):
                watch = self.make()
                with self.assertNoLogs("src.kibo.stall_watch"):
                    while not watch.tick():
                        self.now += gap
                        self.assertLess(self.now, 180 + gap)
                self.assertEqual([self.now], self.hits)

    def test_a_short_stop_is_told_in_seconds(self):
        watch = self.make()
        self.now = 40
        with self.assertLogs("src.kibo.stall_watch", level="WARNING") as logs:
            self.assertFalse(watch.tick())
        self.assertIn("停了 40 秒", logs.output[0])

    def test_the_running_watch_survives_sleep(self):
        """真的线程也走这条路，不只是那个方法自己对。"""
        watch = self.make()
        with self.assertLogs("src.kibo.stall_watch", level="WARNING") as logs:
            watch.start(.01)
            self.addCleanup(watch.stop)
            self.now = 8 * 3600
            until = time.monotonic() + 3
            while not logs.output and not watch.fired and time.monotonic() < until:
                time.sleep(.01)
        self.assertFalse(watch.fired)
        self.assertEqual([], self.hits)
        self.assertTrue(watch._thread.is_alive())

    def test_message_is_plain_chinese(self) -> None:
        text = MESSAGE.format(seconds=200)
        self.assertIn("自动松开按键并停止", text)
        self.assertIn("开始跑图", text)

    def test_route_task_wires_the_watchdog(self) -> None:
        from pathlib import Path

        source = Path("src/tasks/KiboRouteTask.py").read_text(encoding="utf-8")
        self.assertIn("KiboRouteTask._on_stall(self, seconds)", source)
        self.assertIn("self._stall.stop()", source)
        body = source.split("def _on_stall", 1)[1].split("def log_info", 1)[0]
        self.assertIn('child.call("release_all")', body)
        self.assertIn("self.disable()", body)


if __name__ == "__main__":
    unittest.main()
