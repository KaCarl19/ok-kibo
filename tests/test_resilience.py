import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import PropertyMock, patch

import numpy as np

from ok.task.exceptions import TaskDisabledException
from src.kibo.route import FlightHeight, Navigator, Route, Stuck, Waypoint
from src.kibo.route_sim import SimWorld
from src.tasks.KiboRouteTask import KiboRouteTask, _select_transfer


class ResilienceTests(unittest.TestCase):
    def setUp(self):
        self.task = KiboRouteTask.__new__(KiboRouteTask)
        self.task.config = {"从第几段开始": 1}
        self.task._skipped = []
        self.task.log_info = Mock()
        self.task._box_next = float("inf")                  # 不演「退出登录」的框，那个在 test_kicked
        self.task._full_segments = lambda region: [Path("1"), Path("2")]
        self.opt = Mock()
        self.opt.apply.return_value = False
        self.route = Route("测试", "模拟", [Waypoint(0, -85), Waypoint(0, -95)])

    def test_recovery_climbs_before_sideways_and_books_hover(self):
        world = SimWorld(obstacle=lambda _: True)
        world.mounted = True
        flight = FlightHeight(target=50, height=50)
        events = []
        def forward(on):
            events.append(("前进", on))
            world.forward(on)
        nav = Navigator(world.state, Mock(), forward, self.fail, world.sleep, lambda: world.time,
                        Mock(), flight=flight, climb=world.sleep, reverse=world.sleep,
                        route_event=lambda k, *p: events.append((k, flight.height)))
        nav.walk(Route("测试", "模拟", [Waypoint(0, -40)]))
        for kind, gain in (("L1", 12), ("L2", 48)):
            start = next(i for i, e in enumerate(events) if e[0] == kind)
            end = next(i for i in range(start, len(events)) if events[i][0] == "climb_end")
            self.assertAlmostEqual(events[end][1] - events[start][1], gain)
            self.assertNotIn(("前进", True), events[start:end])
        self.assertGreaterEqual(flight.floor, 90)
        self.assertIn(("模拟", 0, 0), nav._hit_spots)

    def test_repeat_spot_margin_applies_once(self):
        world = SimWorld()
        flight = FlightHeight(target=50, floor=70)
        nav = Navigator(world.state, Mock(), Mock(), Mock(), world.sleep,
                        lambda: world.time, Mock(), flight=flight)
        nav._hit_spots = {("模拟", 0, 0): False}
        nav._hold_hit_floor("另一张图", (0, 0), .5)
        nav._hold_hit_floor("模拟", (121, 0), .5)
        self.assertEqual(flight.floor, 70)
        for x in (120, 118, 116):
            nav._hold_hit_floor("模拟", (x, 0), .5)
            self.assertEqual(flight.floor, 90)
            self.assertEqual(flight.floor_xy, (120, 0))

    def test_skip_climb_books_thirty_meters(self):
        from src.kibo.route import TransferRemainder
        world = SimWorld()
        world.mounted = True
        flight = FlightHeight(height=50)
        nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep,
                        lambda: world.time, Mock(), flight=flight, climb=world.sleep)
        def skip(*args):
            nav.last_route_position = ("模拟", 0, 0)
            return "skip"
        nav._point = skip
        with self.assertRaises(TransferRemainder):
            nav.walk(self.route)
        self.assertEqual(flight.height, 80)
        self.assertFalse(world.holding)

    def test_navigator_stuck_on_takeoff_blocked(self):
        world = SimWorld()
        world.mounted = True
        tick = Mock()
        flight = FlightHeight(awaiting_takeoff=True, takeoff_blocked=True)
        nav = Navigator(world.state, Mock(), world.forward, world.recover, world.sleep,
                        lambda: world.time, Mock(), flight=flight, on_tick=tick)
        with self.assertRaises(Stuck):
            nav.walk(self.route, teleported=True)
        tick.assert_called_once()
        self.assertFalse(flight.takeoff_blocked)

    def test_teleport_skips_takeoff_trap(self):
        near, far = [SimpleNamespace(region="xysg", x=x, y=4378, category="transfer", sub="transfer")
                     for x in (5760, 5860)]
        self.task._takeoff_traps = [("xysg", 5761, 4378)]
        with patch("src.kibo.susu.load", return_value=SimpleNamespace(points=[near, far])), \
                patch("src.kibo.no_go.zones", return_value=[]):
            def select():
                return _select_transfer(self.task, "xysg", near, 1., allowed=lambda *_: True)[0]
            self.assertIs(select(), far)
            self.task._takeoff_bad = {("xysg", 5860, 4378)}
            self.assertIs(select(), near)
        self.task.log_info.assert_called_once_with("起飞受困点已排除后无可用传送点，仍用最近点")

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

    def test_landing_without_fix_counts_as_transfer_failure(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        self.task._transfer_failures = 4
        self.task._teleport_to_start = Mock(side_effect=LandingUnlocated())
        with self.assertRaises(LandingUnlocated):
            self.task._transfer(self.route,Mock())
        self.assertEqual(self.task._transfer_failures,5)

    def test_repeated_unlocated_landings_recover_then_pause(self):
        from src.tasks.KiboRouteTask import LandingUnlocated
        self.task._full_segments = lambda r: [Path(str(i)) for i in range(9)]
        self.task._last_transfer = ("fls", 1, 1)
        self.task._teleport_to_start = Mock(side_effect=LandingUnlocated())
        self.task._close_map_ui = Mock()
        self.task.sleep = Mock()
        self.task._await_world_after_transfer = Mock()
        state = Mock(return_value=SimpleNamespace(located=False))
        with patch("src.tasks.KiboRouteTask._alternate_station", return_value=object()):
            self.assertFalse(self.task._run_full(["fls"], lambda *a:
                self.task._segment_start(self.route, state), self.opt))
        self.assertEqual(self.task._teleport_to_start.call_count, 8)
        self.task._close_map_ui.assert_called_once()
        self.task.log_info.assert_called_with("连续五次传送失败，暂停跑图", notify=True)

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

    def test_user_stop_ends_it_and_a_bad_segment_is_skipped_without_retry(self):
        def run(error):
            self.task._teleport_to_start = Mock(side_effect=error)
            return self.task._run_full(["fls"], lambda *a: self.task._segment_start(self.route, Mock()), self.opt)
        with self.assertRaises(TaskDisabledException):
            run(TaskDisabledException())
        self.task._teleport_to_start.assert_called_once()
        self.assertFalse(self.task._skipped)
        run(ValueError("这一段的文件写坏了"))
        self.assertEqual(self.task._teleport_to_start.call_count, len(self.task._skipped))       # 有几段就跳过几段，没有哪段试第二次
        self.assertTrue(self.task._skipped)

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
