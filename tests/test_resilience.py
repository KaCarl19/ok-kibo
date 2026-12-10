import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import PropertyMock, patch

import numpy as np

from ok.task.exceptions import TaskDisabledException
from src.kibo.route import Navigator, Route, Stuck, Waypoint
from src.kibo.route_sim import SimWorld
from src.tasks.KiboRouteTask import KiboRouteTask


class ResilienceTests(unittest.TestCase):
    def setUp(self):
        self.task = KiboRouteTask.__new__(KiboRouteTask)
        self.task.config = {"从第几段开始": 1}
        self.task._skipped = []
        self.task.log_info = Mock()
        self.task._full_segments = lambda region: [Path("1"), Path("2")]
        self.opt = Mock()
        self.opt.apply.return_value = False
        self.route = Route("测试", "模拟", [Waypoint(0, -85), Waypoint(0, -95)])

    def test_retry_then_fly_to_far_start(self):
        world = SimWorld()
        self.task.next_frame = Mock(return_value=np.full((100, 200, 3), 90, dtype=np.uint8))
        self.task.ocr = Mock(return_value=[])
        self.task._teleport_to_start = Mock(side_effect=RuntimeError("配准失败"))
        self.task._segment_start(self.route, world.state)
        nav = Navigator(world.state, self.fail, world.forward, world.recover,
                        world.sleep, lambda: world.time, self.fail)
        self.task._walk(nav, self.route, 1, lambda s: False, lambda lap, i: None, True, "测试段")
        self.assertEqual(self.task._teleport_to_start.call_count, 2)
        self.assertLessEqual(abs(world.y + 95), self.route.arrive_m)

    def test_missing_or_wrong_region_skips_and_continues(self):
        for located in (False, True):
            with self.subTest(located=located):
                self.task._teleport_to_start = Mock(side_effect=[RuntimeError(), RuntimeError(), True])
                state = lambda: SimpleNamespace(located=located, region="别处", m_per_px=1)
                self.assertTrue(self.task._run_full(["fls"], lambda *a: self.task._segment_start(
                    self.route, state), self.opt))
                self.assertEqual(self.task._teleport_to_start.call_count, 3)
                self.assertIn("第 1/2 段", self.task._skipped[-1])

    def test_three_consecutive_failures_across_regions(self):
        run = Mock(side_effect=RuntimeError("失败"))
        self.assertTrue(self.task._run_full(["fls", "xysg"], run, self.opt))
        self.assertEqual(run.call_count, 4)
        self.assertEqual(len(self.task._skipped), 4)

    def test_only_five_actual_transfer_failures_pause(self):
        self.task._full_segments = lambda r:[Path(str(i)) for i in range(9)]
        self.task._teleport_to_start = Mock(side_effect=RuntimeError("面板失败"))
        self.task._await_world_after_transfer = Mock()
        self.task.sleep = Mock()
        self.task._close_map_ui = Mock()
        state = lambda:SimpleNamespace(located=False)
        self.assertFalse(self.task._run_full(["fls"],lambda *a:self.task._segment_start(self.route,state),self.opt))
        # 5 次失败 → 自救一次并重试本段（计数回到 2 后再失败）→ 再失败两段 → 暂停
        self.assertEqual(self.task._teleport_to_start.call_count,8)
        self.task._close_map_ui.assert_called_once()
        self.task.log_info.assert_called_with("连续五次传送失败，暂停跑图", notify=True)

    def test_landing_without_fix_does_not_count_as_transfer_failure(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        self.task._transfer_failures = 4
        self.task._teleport_to_start = Mock(side_effect=LandingUnlocated())
        with self.assertRaises(LandingUnlocated):
            self.task._transfer(self.route,Mock())
        self.assertEqual(self.task._transfer_failures,0)

    def test_success_resets_count(self):
        run = Mock(side_effect=[RuntimeError(), True, RuntimeError(), RuntimeError()])
        self.assertTrue(self.task._run_full(["fls", "xysg"], run, self.opt))

    def test_escape_failure_skips_remaining_points(self):
        self.task._teleport_to_start = Mock(side_effect=RuntimeError("配准失败"))
        self.task._hold_forward = Mock()
        self.task._state = Mock()
        nav = Mock()
        nav.walk.side_effect = [Stuck(1), None]
        def segment(region, k, total, path):
            self.task._walk(nav, self.route, 1, Mock(), Mock(), True, f"第 {k} 段")
        self.assertTrue(self.task._run_full(["fls"], segment, self.opt))
        self.assertEqual(nav.walk.call_count, 2)
        self.assertIn("第 2 点（传送失败", self.task._skipped[-1])
        self.assertTrue(self.task._teleport_to_start.call_args.kwargs["force"])

    def test_config_and_user_stop_propagate_without_retry(self):
        for exc in (ValueError("配置错误"), TaskDisabledException()):
            self.task._teleport_to_start = Mock(side_effect=exc)
            with self.assertRaises(type(exc)):
                self.task._run_full(["fls"], lambda *a: self.task._segment_start(self.route, Mock()), self.opt)
            self.task._teleport_to_start.assert_called_once()
            self.assertFalse(self.task._skipped)

    def test_escape_requires_new_map_title_each_time(self):
        self.task.next_frame = Mock(return_value=np.zeros((100, 200, 3)))
        self.task.ocr = Mock(side_effect=[[SimpleNamespace(name="冒险地图")], []])
        self.task._require_front = Mock()
        self.task.send_key = Mock()
        self.task.sleep = Mock()
        self.task._close_map_ui()
        self.task.send_key.assert_called_once_with("esc")

    def test_two_recoveries_keep_both_events_and_stills(self):
        from src.kibo.run_recorder import RunRecorder
        with tempfile.TemporaryDirectory() as tmp:
            recorder = RunRecorder(Path(tmp) / "user_data/runs")
            self.task._recorder = recorder
            del self.task.log_info
            with patch.object(KiboRouteTask, "frame", new_callable=PropertyMock,
                              return_value=np.zeros((32, 64, 3), dtype=np.uint8)), \
                    patch("ok.BaseTask.log_info"):
                try:
                    self.task._diagnostic("重试一次")
                    self.task._note_skip("第 2 段", "没有定位")
                finally:
                    recorder.close()
            rows = [json.loads(line) for line in (recorder.folder / "log.jsonl").read_text(
                encoding="utf-8").splitlines()]
            self.assertEqual([row["event"] for row in rows if "event" in row],
                             ["重试一次", "跳过第 2 段：没有定位"])
            stills = {row["still"] for row in rows if "still" in row}
            self.assertEqual(len(stills), 2)
            for name in stills:
                self.assertGreater((recorder.folder / f"{name}.jpg").stat().st_size, 0)
