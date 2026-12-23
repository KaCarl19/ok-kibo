import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo.coverage import Coverage
from src.kibo.apmap_client import MapState
from src.kibo.route import Route, Waypoint, Stuck
from src.kibo.route_design import NO_TIME
from src.kibo.run_summary import FOUND, TIME_UP, BackfillEnd, RunSummary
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

    def test_a_segment_flown_again_counts_by_its_last_try(self):
        """2026-12-23 实飞 041245：电脑卡死，第 8 段六个点一个没飞成；重启定位以后整段重飞成功了，收尾还说「有 8 个点没飞到」。"""
        s = RunSummary()
        s.begin("fls", "第 7 段")
        s.gap("fls", "第 7 段", 18, Waypoint(1, 1), "传送失败")
        s.maps["fls"].segments["第 7 段"] = "到段尾"
        s.begin("fls", "第 8 段")
        for index in (1, 2):
            s.gap("fls", "第 8 段", index, Waypoint(index, 2), "传送失败")
        s.gap("fls", "第 8 段原路线", 3, Waypoint(-5, -5), "边界裁剪", safe=False)
        self.assertIn("有 4 个点没飞到", s.headline({}))
        self.assertIn("1/2 段到了终点", s.headline({}))
        s.begin("fls", "第 8 段")
        s.gap("fls", "第 8 段", 2, Waypoint(2, 2), "受阻")                    # 重飞时又卡住的照记
        s.maps["fls"].segments["第 8 段"] = "到段尾"
        self.assertIn("有 3 个点没飞到", s.headline({}))
        self.assertEqual(["传送失败", "边界裁剪", "受阻"], [g.reason for g in s.gaps.values()])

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

    def test_follow_mode_backfill_skips_colonies_the_flown_track_already_passed(self):
        # 2026-12-22 实跑：回放时账本几乎确认不了任何目标（767 个里 15 个），20 分钟补飞全花在航线早就飞过的群落上。
        # 贴地绕山时只补航迹没经过的（按离地 30 米的航迹覆盖算）
        s = RunSummary()
        b = book((1, 1), (100, 100), (90, 90))
        s.maps["fls"].targets.update(b.targets)
        for now in (0., 1., 2.):  # 航迹在 (1, 1) 上空停留 2 秒
            b.observe_fixed(now, (1., 1.), 1.)
        self.assertIn(1, b.fixed.scanned)
        calls = []
        def nav(region, point, label):
            calls.append(point.x)
            return True, "抵达"
        s.backfill(2, {"fls": b}, nav, Waypoint, ("fls", 91, 91), None,
                   covered=lambda book: book.scanned | (book.fixed.scanned if book.fixed else set()))
        self.assertEqual(calls, [90, 100])
        self.assertNotIn(1, s.maps["fls"].attempts)

    def test_replay_backfill_does_not_refly_skipped_route_points(self):
        # 审查 2026-12-22：回放的跳点就是卡住过的地方（主人 2026-12-10 因此关了回放补飞），只补群落
        s = RunSummary()
        b = book((50, 50))
        s.maps["fls"].targets.update(b.targets)
        s.gap("fls", "甲", 3, Waypoint(1, 1), "原地脱困失败")
        calls = []
        def nav(region, point, label):
            calls.append(point.x)
            return True, "抵达"
        s.backfill(2, {"fls": b}, nav, Waypoint, ("fls", 0, 0), None, gaps=False)
        self.assertEqual(calls, [50])
        self.assertEqual([g.result for g in s.gaps.values()], ["回放不补点"])

    def test_places_worth_a_look_come_first_and_are_flown_once(self):
        """跑图时没看清的特殊奇波，跑完飞过去看一眼。飞不到的不耽误后面的，正好也是没扫到的点就不飞第二次。"""
        s = RunSummary()
        b = book((50, 50), (7, 7))
        s.maps["fls"].targets.update(b.targets)
        calls = []
        def nav(region, point, label):
            calls.append((point.x, label))
            return point.x != 9, "受阻" if point.x == 9 else "已到达"
        s.backfill(2, {"fls": b}, nav, Waypoint, ("fls", 0, 0), None, looks=[("fls", 9, 9), ("fls", 7, 7), ("xysg", 1, 1)])
        self.assertEqual([9, 7, 50], [x for x, _ in calls])                 # 没跑的那张图不去
        self.assertEqual(["没看清的特殊奇波"] * 2, [label for _, label in calls[:2]])
        self.assertIn("仍未确认", s.maps["fls"].attempts[2])

    def test_looks_on_this_map_come_before_changing_maps(self):
        """两张图都跑：人在弗利斯，先看弗利斯的，再换到新芽看；接着补新芽漏的，最后才回弗利斯。换一次图要四五十秒。"""
        s = RunSummary()
        near, far = book((50, 50)), book((60, 60))
        s.maps["xysg"].targets.update(near.targets)
        s.maps["fls"].targets.update(far.targets)
        went = []
        s.backfill(20, {"xysg": near, "fls": far}, lambda region, point, label: went.append(region) or (True, "已到达"), Waypoint, ("fls", 0, 0), None,
                   looks=[("xysg", 1, 1), ("xysg", 2, 2), ("fls", 9, 9)])
        self.assertEqual(["fls", "xysg", "xysg", "xysg", "fls"], went)

    def test_looks_go_to_the_spawn_point_not_to_the_raw_spot(self):
        """去看的是对上的那个刷新点。没对上的，扣掉认图标的固定偏差。"""
        rows = {"fls": [{"x": 500., "y": 600., "snap": {"id": 7, "x": 480., "y": 590.}}], "xysg": [{"x": 109., "y": 104.7}]}
        got = KiboRouteTask._looks(NS(likely=rows.get), ["fls", "xysg"])
        self.assertEqual([("fls", 480., 590.), ("xysg", 100., 100.)], [(region, round(x, 1), round(y, 1)) for region, x, y in got])

    def test_missed_targets_are_flown_as_a_planned_tour(self):
        """漏掉的一起排成几程飞，不再一个一个飞到头顶上。去不了的写明为什么；飞完还没扫到的再排一次，就一次。"""
        s = RunSummary()
        b = book((10, 10), (20, 20), (30, 30), (40, 40), (50, 50))
        s.maps["fls"].targets.update(b.targets)
        asked, flown = [], []
        def tour(region, targets):
            asked.append((region, targets))
            if len(asked) == 1:
                return [([Waypoint(1, 1), Waypoint(2, 2)], "漏掉的 第 1/2 程"), ([Waypoint(5, 5)], "漏掉的 第 2/2 程")], {4: "在空气墙围住的地方里"}
            return [([Waypoint(9, 9)], "漏掉的 第 1/1 程")], {}
        def nav(region, points, label):
            flown.append((region, [p.x for p in points], label))
            b.scanned.update({1: [1], 2: [], 3: [2, 3]}[len(flown)])
            return True, "已到达"
        s.backfill(20, {"fls": b}, nav, Waypoint, tour=tour)
        self.assertEqual([("fls", {k: b.targets[k] for k in (1, 2, 3, 4, 5)}), ("fls", {k: b.targets[k] for k in (2, 3, 5)})], asked)
        self.assertEqual([("fls", [1, 2], "漏掉的 第 1/2 程"), ("fls", [5], "漏掉的 第 2/2 程"), ("fls", [9], "漏掉的 第 1/1 程")], flown)
        self.assertEqual({1: "上界已确认", 2: "上界已确认", 3: "上界已确认", 4: "在空气墙围住的地方里", 5: "已到达，上界仍未确认"}, s.maps["fls"].attempts)
        self.assertEqual("已完成一轮补飞", s.outcome)

    def test_what_there_was_no_time_for_is_tried_again_when_there_is(self):
        """第一遍说来不及去的，飞完一看还有时间，第二遍要再排进去；顺路看到了的也不再写「时间不够」。"""
        s = RunSummary()
        b = book((10, 10), (20, 20), (30, 30), (40, 40))
        s.maps["fls"].targets.update(b.targets)
        asked = []
        def tour(region, targets):
            asked.append(sorted(targets))
            return [([Waypoint(1, 1)], "一程")], ({2: NO_TIME, 3: NO_TIME, 4: "够不着"} if len(asked) == 1 else {})
        flown = Mock(side_effect=lambda *a: b.scanned.update([1, 3] if flown.call_count == 1 else [2]) or (True, "已到达"))
        s.backfill(20, {"fls": b}, flown, Waypoint, tour=tour)
        self.assertEqual([[1, 2, 3, 4], [2]], asked)
        self.assertEqual({1: "上界已确认", 2: "上界已确认", 3: "上界已确认", 4: "够不着"}, s.maps["fls"].attempts)

    def test_a_leg_nobody_needs_any_more_is_not_flown(self):
        s = RunSummary()
        b = book((10, 10), (20, 20))
        s.maps["fls"].targets.update(b.targets)
        nav = Mock(side_effect=lambda *a: b.scanned.update([1, 2]) or (True, "已到达"))
        s.backfill(20, {"fls": b}, nav, Waypoint, tour=lambda region, targets: ([([Waypoint(1, 1)], "甲"), ([Waypoint(2, 2)], "乙")], {}))
        nav.assert_called_once()

    def test_without_a_tour_each_target_is_visited_as_before(self):
        s = RunSummary()
        b = book((10, 10))
        s.maps["fls"].targets.update(b.targets)
        nav = Mock(side_effect=lambda *a: b.scanned.update([1]) or (True, "已到达"))
        s.backfill(20, {"fls": b}, nav, Waypoint, tour=lambda region, targets: None)
        self.assertEqual("扫描目标 1", nav.call_args.args[2])
        self.assertEqual({1: "上界已确认"}, s.maps["fls"].attempts)

    def test_a_tour_cut_short_says_what_was_left(self):
        """时间到了：没轮到的也有交代。"""
        clock = [0.]
        s = RunSummary(lambda: clock[0])
        b = book((10, 10), (20, 20))
        s.maps["fls"].targets.update(b.targets)
        def nav(*args):
            clock[0] += 60
            s.check()
        s.backfill(1, {"fls": b}, nav, Waypoint, tour=lambda region, targets: ([([Waypoint(1, 1)], "甲")], {}))
        self.assertEqual("补飞时间已到", s.outcome)
        self.assertEqual({1: "补飞时间已到", 2: "补飞时间已到"}, s.maps["fls"].attempts)

    def test_what_was_seen_before_the_time_ran_out_is_not_left_undone(self):
        """三程排满了剩下的时间，第三程飞到一半到点：前两程看到的、这一程前半段看到的，都不能写「时间已到」。"""
        clock = [0.]
        s = RunSummary(lambda: clock[0])
        b = book((10, 10), (20, 20), (30, 30), (40, 40))
        s.maps["fls"].targets.update(b.targets)
        def nav(region, points, label):
            clock[0] += 25
            b.scanned.update({"甲": [1], "乙": [2], "丙": [3]}[label])
            s.check()
            return True, "已到达"
        s.backfill(1, {"fls": b}, nav, Waypoint, tour=lambda region, targets: ([([Waypoint(k, k)], name) for k, name in ((10, "甲"), (20, "乙"), (35, "丙"))], {}))
        self.assertEqual("补飞时间已到", s.outcome)
        self.assertEqual({1: "上界已确认", 2: "上界已确认", 3: "上界已确认", 4: "补飞时间已到"}, s.maps["fls"].attempts)

    def test_each_place_says_what_became_of_the_leg_next_to_it(self):
        """一程没传送成，别的程飞到了：没去过的那几处不能写「已到达」；飞到了只是没看清的，也不能写成没传送成。"""
        s = RunSummary()
        b = book((10, 10), (12, 12), (50, 50))
        s.maps["fls"].targets.update(b.targets)
        nav = lambda region, points, label: (False, "未确认传送点面板") if label == "甲" else (True, "已到达")
        s.backfill(20, {"fls": b}, nav, Waypoint, tour=lambda region, targets: ([([Waypoint(11, 11)], "甲"), ([Waypoint(30, 30), Waypoint(49, 49)], "乙")], {}))
        self.assertEqual({1: "未确认传送点面板", 2: "未确认传送点面板", 3: "已到达，上界仍未确认"}, s.maps["fls"].attempts)

    def test_a_place_given_up_but_seen_on_the_way_says_so(self):
        s = RunSummary()
        b = book((10, 10), (20, 20), (30, 30))
        s.maps["fls"].targets.update(b.targets)
        nav = lambda *args: b.scanned.update([1, 2]) or (True, "已到达")
        s.backfill(20, {"fls": b}, nav, Waypoint, tour=lambda region, targets: ([([Waypoint(10, 10)], "甲")], {2: "只有很窄的一小块地方勉强看得到它，飞不准", 3: "够不着"}))
        self.assertEqual({1: "上界已确认", 2: "上界已确认", 3: "够不着"}, s.maps["fls"].attempts)

    def test_a_look_stops_when_the_time_is_up(self):
        clock = [0.]
        s = RunSummary(lambda: clock[0])
        s.maps["fls"]
        def slow(*args):
            clock[0] += 60
            s.check()
        nav = Mock(side_effect=slow)
        s.backfill(1, {}, nav, Waypoint, looks=[("fls", 1, 1), ("fls", 2, 2)])
        nav.assert_called_once()
        self.assertEqual(s.outcome, "补飞时间已到")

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
        t = Mock(_run_summary=summary, _transfer_failures=4, _child=object(), _box_next=float("inf"))
        t._teleport_to_start.side_effect = RuntimeError("传送失败")
        with self.assertRaises(RuntimeError):
            KiboRouteTask._transfer(t, Route("合成", "fls"), Mock())
        t._teleport_to_start.assert_called_once()
        t._restore_game.assert_not_called()

    def test_backfill_blocks_paid_unknown_and_expired_before_input(self):
        t = Mock(config={"我已了解键鼠模拟的封号风险": True}, _out=None, _box_next=float("inf"))       # 不演「退出登录」的框，那个在 test_kicked
        t._route_screen_warning.side_effect = lambda frame: KiboRouteTask._route_screen_warning(t, frame)
        t._known.return_value = False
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
        t.ocr.return_value = [NS(name="在商店购买 3 个面包 0/3")]              # 左侧追踪的任务里写着「购买」，认准了是大世界：照飞
        t._known.return_value = True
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

    def run_two_maps(self, early=False, lose_after_bend=False, bend_error=None, bend_stop=False, broken=None, eggs=None):
        task = Mock(config={"我已了解键鼠模拟的封号风险": True, "路线来源": FULL_MAP,
                    "画面预判撞墙": False, "骑乘方式": "不骑乘", SENSITIVITY: 8, "从第几段开始": 1,
                    "受阻灵敏度": .35, "纠偏间隔(秒)": .35, "到点半径(米)": 10}, _child=None, _ai_on=False)
        task._transfer_failures = 0
        task._full_regions.return_value = ["xysg", "fls"]
        task._meet_account.side_effect = lambda order: order
        task._wheel_requested.return_value = False
        task._segment_start.return_value = None
        if bend_stop or bend_error:
            def fly(nav, route, index, bends, visit, progress):
                if bend_stop:
                    task._check_kibo.return_value = True
                    self.assertTrue(visit(Mock()))
                if bend_error:
                    raise bend_error
            task._fly_approach.side_effect = fly
        if lose_after_bend or bend_stop or bend_error:
            task._segment_start.side_effect = [object(), None]

            def approach(route, index, state, detour=None, *, strict=False):
                if detour is not None:
                    detour([(2, 3)])
                elif strict:
                    raise RuntimeError("折点后仍未取得正式定位")

            task._check_approach.side_effect = approach
        task._full_segments.side_effect = lambda r: [Path(r)]
        if early:
            def run_until_stopped(regions, run_segment, optimizer):
                run_segment(regions[0], 1, 2, Path(regions[0]))
                return False
            task._run_full.side_effect = run_until_stopped
        else:
            def run_full(*args):
                KiboRouteTask._run_full(task, *args)
                if broken:
                    raise broken
                return True
            task._run_full.side_effect = run_full
        def walk(nav, route, *args, **kwargs):
            task._record_gap(0, "测试受阻")
        task._walk_with_transfers.side_effect = walk
        task._backfill_point.side_effect = lambda nav, r, *_: (r.region == "fls", "再次受阻")
        if eggs is not None:
            task._eggs_after.side_effect = lambda *_: eggs.append(task._run_summary.cancelled)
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
            mock("src.kibo.coverage.Coverage.of", side_effect=lambda region: book())       # 不看本机有没有数据包
            mock("src.kibo.swept.prepare")                    # 点位表是假的，不能记进整个进程共用的缓存
            points = [Waypoint(1, 2), Waypoint(4, 5)] if lose_after_bend or bend_stop or bend_error else [Waypoint(1, 2)]
            mock("src.kibo.route.Route.load", side_effect=lambda p: Route("合成", p.name, list(points)))
            mock("src.tasks.KiboRouteTask._probe_avoid_spots", return_value=())
            mock("src.tasks.KiboRouteTask.live")
            try:
                KiboRouteTask.run(task)
            except ValueError as error:
                self.assertIs(broken, error)
            report = (Path(folder) / "summary.md").read_text(encoding="utf8")
        return task, report

    def test_stop_during_bend_stops_full_run(self):
        for error in (None, RuntimeError("停止后失锁")):
            with self.subTest(error=error):
                task, _ = self.run_two_maps(bend_stop=True, bend_error=error)
                task._fly_approach.assert_called_once()
                task._segment_start.assert_called_once()
                task._walk_with_transfers.assert_not_called()
                task._note_skip.assert_not_called()

    def test_bend_walk_failure_only_skips_current_point(self):
        from src.kibo.route import TransferRemainder
        for error in (RuntimeError("折点途中失锁"), TransferRemainder(1, 0)):
            with self.subTest(error=error):
                task, report = self.run_two_maps(early=True, bend_error=error)
                self.assertEqual([c.args[0].waypoints[0].x for c in task._segment_start.call_args_list], [1, 4])
                self.assertEqual(task._walk_with_transfers.call_args.args[8], 1)
                self.assertIn(str(error), report)

    def test_post_bend_failure_retries_next_point_with_normal_approach(self):
        task, report = self.run_two_maps(early=True, lose_after_bend=True)
        task._fly_approach.assert_called_once()
        self.assertEqual([c.args[0].waypoints[0].x for c in task._segment_start.call_args_list], [1, 4])
        self.assertEqual([(c.args[1], c.kwargs.get("strict", False))
                          for c in task._check_approach.call_args_list], [(0, True), (0, True), (1, False)])
        self.assertEqual(task._walk_with_transfers.call_args.args[8], 1)
        self.assertIn("折点后仍未取得正式定位", report)

    def test_finished_two_map_task_writes_summary_in_run_folder(self):
        task, report = self.run_two_maps()
        self.assertIn("## 新芽山谷", report)
        self.assertIn("## 弗利斯城邦", report)
        self.assertIn("补飞前 1，补飞后剩余 1", report)
        self.assertIn("补飞前 1，补飞后剩余 0", report)
        self.assertEqual(task._backfill_point.call_count, 2)

    def test_running_out_of_time_to_backfill_does_not_linger(self):
        """补飞的时限到了只是不再补。一直记着「已停」的话，以后松开前进都不会取消游戏的自动前进，人停不住，会往前面的崖上冲。"""
        paid, pressed = "发现付费相关画面，结束补飞", {}
        for reason, left in ((None, None), (TIME_UP, None), (FOUND, FOUND), (paid, paid)):
            with self.subTest(reason=reason):
                def backfill(summary, *_, **__):
                    summary.cancelled = reason
                eggs = []
                with patch.object(RunSummary, "backfill", backfill):
                    task, _ = self.run_two_maps(eggs=eggs)
                self.assertEqual([left], eggs)
                pressed[reason] = task._release_forward_hard.call_count
        # 停下的那一刻记着「已停」，松键没补那一下，游戏还在自动往前飞：发现了就停的也要补上。付费画面上一个键都不按
        self.assertEqual([1, 1, 0], [pressed[reason] - pressed[None] for reason in (TIME_UP, FOUND, paid)])

    def test_a_run_that_breaks_off_does_not_say_it_finished(self):
        """2026-12-22 实飞：第 5 分钟出错停下，首页写的却是「跑完了，但有路段没到终点」。"""
        from src.kibo.game_launcher import LaunchPaused
        for error, why in ((ValueError("路线坏了"), "出错停下了"), (LaunchPaused("需要手动登录"), "需要手动登录")):
            with self.subTest(error=error):
                task, _ = self.run_two_maps(broken=error)
                said = [call.args[1] for call in task.info_set.call_args_list if call.args[0] == "跑图状态"][-1]
                self.assertTrue(said.startswith(f"没跑完（{why}）："), said)

    def test_aborted_full_task_summarizes_without_starting_backfill(self):
        task, report = self.run_two_maps(early=True)
        task._backfill_point.assert_not_called()
        self.assertIn("未启动补飞", report)
        self.assertNotIn("## 弗利斯城邦", report)


class HeadlineTest(unittest.TestCase):
    def test_one_sentence_for_players(self):
        now = [0.]
        summary = RunSummary(clock=lambda: now[0])
        summary.maps["xysg"].segments.update({"1": "到段尾", "2": "到段尾"})
        summary.maps["fls"].segments.update({"1": "到段尾", "2": "传送失败"})
        summary.maps["fls"].sightings[1] = (1, 2, "画面")
        summary.gap("fls", "第 2 段", 3, NS(x=1, y=2), "原地脱困失败")
        now[0] = 3000
        line = summary.headline({"xysg": "新芽山谷", "fls": "弗利斯城邦"})
        self.assertEqual(line, "跑完了，但有路段没到终点：新芽山谷、弗利斯城邦，用时 50 分钟，3/4 段到了终点，"
                               "发现特殊奇波 1 只，有 1 个点没飞到。去「大地图」看位置。")
        summary.maps["fls"].segments["2"] = "到段尾"
        summary.gaps.clear()
        summary.maps["fls"].sightings.clear()
        self.assertTrue(summary.headline({}).startswith("跑完了：xysg、fls，用时 50 分钟，4/4 段到了终点，这趟没发现特殊奇波"))
        self.assertTrue(summary.headline({}, "中途停止了").startswith("没跑完（中途停止了）"))
        summary.flown = True                                       # 路线和补漏都完了，停在顺便捡蛋那一段
        self.assertTrue(summary.headline({}, "中途停止了").startswith("跑完了："))
        self.assertIn("捡蛋半路停下了（中途停止了）", summary.headline({}, "中途停止了"))
        self.assertNotIn("半路停下", summary.headline({}))

    def test_home_shows_last_result_when_idle(self):
        from src.ui.HomeTab import view

        base = dict(window=True, located=True, region="xysg", risk=True, pending=False, paused=False)
        idle = view(**base, running=False, status="跑完了：新芽山谷，用时 20 分钟。")
        self.assertEqual(idle.headline, "上一趟的结果")
        self.assertIn("用时 20 分钟", idle.detail)
        self.assertEqual(view(**base, running=False, status="正在准备").headline, "准备好了")
