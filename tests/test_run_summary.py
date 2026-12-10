import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo.coverage import Coverage
from src.kibo.apmap_client import MapState
from src.kibo.route import Route, Waypoint, Stuck
from src.kibo.run_summary import BackfillEnd, RunSummary
from src.tasks.KiboRouteTask import KiboRouteTask, FULL_MAP, SENSITIVITY


def book(*coords):
    return Coverage(NS(id=i, x=x, y=y) for i, (x, y) in enumerate(coords, 1))


class SummaryTests(unittest.TestCase):
    def test_non_boolean_risk_acknowledgement_cannot_start_route(self):
        for value in (None, False, 1, "false"):
            task = Mock(config={"我已了解键鼠模拟的封号风险": value})
            KiboRouteTask.run(task)
            task._start_child.assert_not_called()
            task._take_over.assert_not_called()
            task.log_info.assert_called_once()

    def test_two_maps_priority_dedup_and_real_confirmation_only(self):
        s = RunSummary()
        books = {"fls": book((1, 1), (3, 3), (4, 4)), "xysg": book((0, 0))}
        for r, b in books.items():
            s.maps[r].targets.update(b.targets)
        for name, i in (("甲", 1), ("甲", 1), ("乙", 8)):
            s.gap("fls", name, i, Waypoint(1, 1), "传送失败")
        s.gap("xysg", "丙", 4, Waypoint(9, 9), "受阻")
        s.gap("xysg", "丙原路线", 2, Waypoint(-5, -5), "裁剪", False)
        books["xysg"].scanned.add(1)
        calls = []
        def nav(region, point, label):
            calls.append((region, point.x))
            if point.x == 3:
                books[region].scanned.update([2, 3])  # 沿途扫到下一目标，不再专程访问
            return point.x != 9, "再次受阻" if point.x == 9 else "已到达"
        for _ in range(2):
            s.backfill(20, books, nav, Waypoint)
        self.assertEqual(calls, [("fls", 1), ("xysg", 9), ("fls", 3)])
        self.assertEqual(sum(g.resolved for g in s.gaps.values()), 2)
        self.assertEqual(s.maps["fls"].attempts[1], "已到达，上界仍未确认")
        self.assertEqual(s.maps["fls"].attempts[2], "上界已确认")

    def test_deadline_during_navigation_and_zero_minutes(self):
        clock = [100.]
        s = RunSummary(lambda: clock[0])
        for i in range(3):
            s.gap("fls", "甲", i+1, Waypoint(i, i), "受阻")
        def slow(*args):
            clock[0] += 60
            s.check()
        nav = Mock(side_effect=slow)
        s.backfill(1, {}, nav, Waypoint)
        nav.assert_called_once()
        self.assertEqual(s.outcome, "补飞时间已到")
        self.assertIsNone(s.deadline)
        self.assertEqual([g.result for g in s.gaps.values()], ["补飞时间已到", "未尝试", "未尝试"])
        other = RunSummary()
        other.gap("fls", "乙", 1, Waypoint(1, 2), "障碍")
        other.backfill(0, {}, self.fail, Waypoint)
        self.assertIn("关闭", other.outcome)
        for invalid in ("", None, "inf", "无穷"):
            s = RunSummary()
            s.backfill(invalid, {}, self.fail, Waypoint)
            self.assertIn("时限无效", s.outcome)

    def test_targets_are_visited_nearest_first_and_only_coverage_confirms_them(self):
        s = RunSummary()
        b = book((1, 1), (100, 100), (90, 90))
        s.maps["fls"].targets.update(b.targets)
        calls = []
        def nav(region, point, label):
            calls.append(point.x)
            return True, "抵达"
        def observe(region, key):
            if key == 3:
                b.scanned.update({2, 3})
        s.backfill(2, {"fls": b}, nav, Waypoint, ("fls", 91, 91), observe)
        self.assertEqual(calls, [90, 1])
        self.assertIn("仍未确认", s.maps["fls"].attempts[1])
        self.assertNotIn(2, s.maps["fls"].attempts)

    def test_log_and_file_use_same_map_scoped_numbers(self):
        s = RunSummary()
        books = {"xysg": book((0, 0), (1, 2), (3, 4))}
        b = books["xysg"]
        b.scanned.add(1)
        b.estimate.scanned.update({1, 3})
        stats = s.maps["xysg"]
        stats.segments.update({"第 3 段": "到段尾", "第 4 段": "未到段尾"})
        stats.sightings["合成标记"] = (11, 22, "小地图位置")
        stats.touches = [(20, 30), (40, 30), (10, 15)]
        stats.targets.update(b.targets)
        s.maps["fls"].segments["第 1 段"] = "未到段尾"
        s.gap("xysg", "第 4 段", 2, Waypoint(55, 4), "落点未定位")
        with tempfile.TemporaryDirectory() as temp:
            lines = []
            path = Path(temp)
            s.write(path, books, {"xysg": "新芽山谷", "fls": "弗利斯城邦"}, lines.append)
            text = (path / "summary.md").read_text(encoding="utf8")
            self.assertEqual(text.splitlines(), lines)
        for term in ["执行 2 段，跑到段尾 1 段", "第 4 段第 2 点", "补飞前 1，补飞后剩余 1",
                     "上界确认 1", "含已确认 2", "（11, 22）", "实测中位数 20.0", "估算中位数 30.0",
                     "中位数 +5.0", "（MAE）8.3", "本轮无触地配对"]:
            self.assertIn(term, text)

    def test_failed_single_point_never_enters_route_recovery(self):
        t = Mock(_run_summary=RunSummary(), _transfer_failures=0)
        route = Route("补飞", "fls", [Waypoint(1, 2)])
        previous = Mock()
        nav = Mock(on_skip=previous)
        nav.walk.side_effect = Stuck(1, None)
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True):
            ok, _ = KiboRouteTask._backfill_point(t, nav, route, lambda: NS(mounted=True), Mock())
        self.assertFalse(ok)
        self.assertIs(nav.on_skip, previous)
        nav.walk.assert_called_once()
        t._transfer.assert_called_once()
        t._segment_start.assert_not_called()
        t._walk.assert_not_called()

    def test_previously_saved_sighting_is_counted_once_this_run(self):
        t = Mock(_run_summary=RunSummary())
        t.book.add.return_value = None
        fix = NS(region="fls", special_kibo=True)
        route = Route("合成", "fls")
        mark = dict(id="同一只", source="边缘方向", x=11, y=12)
        with patch("src.kibo.kibo_marks.recent_mark", return_value=mark):
            self.assertFalse(KiboRouteTask._check_kibo(t, fix, route))
            mark.update(x=12, precise_hits=2, source="小地图位置")
            self.assertFalse(KiboRouteTask._check_kibo(t, fix, route))
        self.assertEqual(list(t._run_summary.maps["fls"].sightings.values()),
                         [(12, 12, "精确命中或手动确认，小地图位置")])

    def test_fifth_transfer_failure_in_backfill_does_not_relaunch_or_retry(self):
        summary = RunSummary()
        summary.deadline = float("inf")
        t = Mock(_run_summary=summary, _transfer_failures=4, _child=object())
        t._teleport_to_start.side_effect = RuntimeError("传送失败")
        with self.assertRaises(RuntimeError):
            KiboRouteTask._transfer(t, Route("合成", "fls"), Mock())
        t._teleport_to_start.assert_called_once()
        t._restore_game.assert_not_called()

    def test_backfill_blocks_paid_unknown_and_expired_before_input(self):
        t = Mock(config={"我已了解键鼠模拟的封号风险": True})
        t._route_screen_warning.side_effect = lambda frame: KiboRouteTask._route_screen_warning(t, frame)
        s = RunSummary()
        for word in ("抽卡", "充值", "商城", "购买", "礼包", "续费", "前往商城", "￥6", "9.9元", "$2"):
            t.ocr.return_value = [NS(name=word)]
            with self.subTest(word=word), self.assertRaises(BackfillEnd):
                KiboRouteTask._verify_backfill_screen(t, s)
        t.ocr.return_value = []
        with self.assertRaises(BackfillEnd):
            KiboRouteTask._verify_backfill_screen(t, s)
        t.ocr.return_value = [NS(name="冒险地图")]
        KiboRouteTask._verify_backfill_screen(t, s)
        t.ocr.return_value = [NS(name="露村居民最常前往的狩猎、垂钓"), NS(name="传送")]  # 地点介绍不算付费画面
        KiboRouteTask._verify_backfill_screen(t, s)
        s.deadline = 0
        t.next_frame.reset_mock()
        with self.assertRaises(BackfillEnd):
            KiboRouteTask._verify_backfill_screen(t, s)
        t.next_frame.assert_not_called()

    def test_desktop_takeover_does_not_click_a_paid_overlay_or_an_open_map(self):
        from src.kibo.game_launcher import LaunchPaused
        t = Mock(_child=None)
        t._wheel_requested.return_value = False
        t._route_screen_warning.return_value = "发现付费相关画面"
        with self.assertRaises(LaunchPaused):
            KiboRouteTask._take_over(t)
        t.click.assert_not_called()
        t._route_screen_warning.return_value = None
        t._world_hud.return_value = False
        t._map_title_visible.return_value = True
        KiboRouteTask._take_over(t)
        t.click.assert_not_called()

    def run_two_maps(self, early=False):
        task = Mock(config={"我已了解键鼠模拟的封号风险": True, "路线来源": FULL_MAP,
                    "画面预判撞墙": False, "骑乘方式": "不骑乘", SENSITIVITY: 8, "从第几段开始": 1,
                    "受阻灵敏度": .35, "纠偏间隔(秒)": .35, "到点半径(米)": 10}, _child=None, _ai_on=False)
        task._full_regions.return_value = ["xysg", "fls"]
        task._wheel_requested.return_value = False
        task._full_segments.side_effect = lambda r: [Path(r)]
        if early:
            def run_until_stopped(regions, run_segment, optimizer):
                run_segment(regions[0], 1, 2, Path(regions[0]))
                return False
            task._run_full.side_effect = run_until_stopped
        else:
            task._run_full.side_effect = lambda *args: KiboRouteTask._run_full(task, *args)
        def walk(nav, route, *args, **kwargs):
            task._record_gap(0, "测试受阻")
        task._walk_with_transfers.side_effect = walk
        task._backfill_point.side_effect = lambda nav, r, *_: (r.region == "fls", "再次受阻")
        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            def mock(path, **kwargs):
                return stack.enter_context(patch(path, **kwargs))
            mock("src.kibo.map_service.uses_child_session", return_value=False)
            service = mock("src.kibo.map_service.MapService")
            service.running.return_value.state.return_value = MapState(
                region="xysg", x=0, y=0, heading=0, score=.9, fix=True, m_per_px=.25,
                notice=None, t=1, mounted=True)
            mock("src.kibo.run_recorder.RunRecorder").return_value.folder = Path(folder)
            mock("src.kibo.route_optimizer.RouteOptimizer")
            mock("src.kibo.route.avoid_field_obstacles")
            mock("src.kibo.boundary.clip_route", return_value=0)
            mock("src.kibo.susu.load")
            mock("src.kibo.sweep_store.region_index").return_value.points = []
            mock("src.kibo.route.Route.load", side_effect=lambda p: Route("合成", p.name, [Waypoint(1, 2)]))
            mock("src.tasks.KiboRouteTask._probe_avoid_spots", return_value=())
            mock("src.tasks.KiboRouteTask.live")
            KiboRouteTask.run(task)
            report = (Path(folder) / "summary.md").read_text(encoding="utf8")
        return task, report

    def test_finished_two_map_task_writes_summary_in_run_folder(self):
        task, report = self.run_two_maps()
        self.assertIn("## 新芽山谷", report)
        self.assertIn("## 弗利斯城邦", report)
        self.assertIn("补飞前 1，补飞后剩余 1", report)
        self.assertIn("补飞前 1，补飞后剩余 0", report)
        self.assertEqual(task._backfill_point.call_count, 2)

    def test_aborted_full_task_summarizes_without_starting_backfill(self):
        task, report = self.run_two_maps(early=True)
        task._backfill_point.assert_not_called()
        self.assertIn("未启动补飞", report)
        self.assertNotIn("## 弗利斯城邦", report)
