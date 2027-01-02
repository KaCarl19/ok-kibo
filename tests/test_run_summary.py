import tempfile
import time
import unittest
from contextlib import ExitStack
from itertools import product
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo import run_index
from src.kibo.coverage import Coverage
from src.kibo.apmap_client import MapState
from src.kibo.route import Route, Waypoint, Stuck
from src.kibo.route_design import NO_TIME
from src.kibo.run_summary import FOUND, KEPT, LOOK_S, SPARE_S, TIME_UP, BackfillEnd, Look, RunSummary
from src.tasks.KiboRouteTask import AUTO_PLAN, FOLLOW_SWITCH, KiboRouteTask, FULL_MAP, SENSITIVITY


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
        self.assertEqual(s.outcome, TIME_UP)
        self.assertIsNone(s.deadline)
        self.assertEqual([g.result for g in s.gaps.values()], [TIME_UP, "未尝试", "未尝试"])
        other = RunSummary()
        other.gap("fls", "乙", 1, Waypoint(1, 2), "障碍")
        other.backfill(0, {}, self.fail, Waypoint)
        self.assertIn("补漏关着", other.outcome)
        for invalid in ("", None, "inf", "无穷"):
            s = RunSummary()
            s.backfill(invalid, {}, self.fail, Waypoint)
            self.assertIn("填得不对", s.outcome)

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

    def test_unclear_ones_are_looked_at_even_with_the_refill_off(self):
        """主人 2026-12-25：补漏关着，跑完说没遇到特殊奇波，其实小地图边上看到过四处。补漏关了也去看，只看它们；没看成的，总结里要说。"""
        s, b, calls = RunSummary(), book((50, 50)), []
        s.maps["fls"].targets.update(b.targets)
        s.maps["fls"].segments["第 1 段"] = "到段尾"
        s.gap("fls", "第 1 段", 3, Waypoint(30, 30), "受阻")
        def nav(region, point, label):
            calls.append((point.x, label))
            return point.x != 9, "受阻" if point.x == 9 else "已到达"
        s.backfill(0, {"fls": b}, nav, Waypoint, ("fls", 0, 0), None, looks=[Look("fls", 9, 9, "甲"), Look("fls", 7, 7, "乙"), Look("xysg", 1, 1, "丙")])
        self.assertEqual([(9, "没看清的特殊奇波"), (7, "没看清的特殊奇波")], calls)
        now, marks = time.time() + 1, Mock()
        marks.same.return_value = {}
        marks.likely.side_effect = lambda region: [dict(id=id, last=at, x=1000., y=1000.) for id, at in (("甲", now), ("乙", now), ("旧", now - 3600))]
        s.count_unsure(marks)                                               # 飞到跟前看过的、这一趟没看到过的不算
        self.assertEqual((1, ["fls"]), (s.unsure, [call.args[0] for call in marks.likely.call_args_list]), "没跑的那张图不算")
        self.assertIn("这趟没发现特殊奇波，有 1 个点没飞到，可能还有 1 只没看清", s.headline({}))
        self.assertIsNotNone(run_index.head_numbers(s.headline({})))
        quiet = RunSummary()
        quiet.maps["fls"].targets.update(b.targets)
        quiet.backfill(0, {"fls": b}, Mock(side_effect=AssertionError("没有要看的就不飞")), Waypoint, ("fls", 0, 0), None)
        self.assertEqual("补漏关着，也没有没看清的特殊奇波", quiet.outcome)

    def test_one_that_turned_out_to_be_the_same_is_counted_once(self):
        """路上先晃到一眼，记了一只；后来才看准真的那只，那一眼算到它头上。总结里的只数要和地图上的星对得上。"""
        from tempfile import TemporaryDirectory
        from src.kibo.kibo_marks import KiboMarks
        mark = lambda id, x, **more: dict(id=id, region="fls", x=x, y=50., edge=False, first=time.time(), last=time.time(), hits=3, precise_hits=3, **more)
        with TemporaryDirectory() as folder:
            store = KiboMarks(Path(folder) / "marks.json")
            store.data["marks"] = [mark("晃到的", 90., same_as="真的"), mark("真的", 50.), mark("别的", 900.)]
            for before in (("晃到的", "别的"), ("晃到的", "真的", "别的")):
                s = RunSummary()
                s.maps["fls"].segments["第 1 段"] = "到段尾"
                s.maps["fls"].sightings.update({id: (90., 50., "精确命中") for id in before})
                s.count_unsure(store)
                self.assertEqual({"真的", "别的"}, set(s.maps["fls"].sightings))
                self.assertIn("发现特殊奇波 2 只", s.headline({}))
                self.assertEqual("真的" in before and 90. or 50., s.maps["fls"].sightings["真的"][0], "写真的那只在哪")

    def test_one_noticed_on_the_last_flight_is_looked_at_too(self):
        """2026-12-23 实飞：最后一程补漏时小地图边上又冒出一只，那时已经看完一轮，就没人去了。看过的位置会挪，照编号认；挨着的另一只照样去。"""
        s, calls = RunSummary(), []
        s.maps["fls"].targets = set()
        s.backfill(20, {"fls": book()}, lambda region, point, label: calls.append(point.x) or (True, "已到达"), Waypoint, ("fls", 0, 0), None,
                   looks=[Look("fls", 100, 0, "甲")], more=lambda: [Look("fls", 140, 0, "甲"), Look("fls", 160, 0, "乙"), Look("xysg", 1, 1, "丙")])
        self.assertEqual([100, 160], calls)

    def test_one_found_on_the_way_is_not_said_to_be_left(self):
        """发现了就停的，去看的那只看准了：不能又说它没来得及去。时间到了才停的，照样算没去成。"""
        for why, left in ((FOUND, 0), (TIME_UP, 1)):
            s = RunSummary()
            s.maps["fls"].targets = set()
            s.backfill(0, {}, lambda *_: s.stop(why), Waypoint, ("fls", 0, 0), None, looks=[Look("fls", 9, 9, "甲")])
            self.assertEqual(left, s.unseen, why)

    def looks_flown(self, before=lambda task: None, **more):
        """整趟跑一遍，补漏关着，弗利斯和新芽各有一处没看清。返回专程去看了哪几处、最后那句话。"""
        mark = lambda x: dict(id=x, x=x, y=x, last=time.time() + 60)

        def rig(task):
            task.config["跑完后补飞(分钟)"] = 0
            self.service.kibo_marks.likely.side_effect = lambda region: [mark(900 if region == "fls" else 700)]
            before(task)
        task, _ = self.run_two_maps(rig=rig, **more)
        said = [call.args[1] for call in task.info_set.call_args_list if call.args[0] == "跑图状态"][-1]
        return [call.args[1].waypoints[0].x for call in task._backfill_point.call_args_list], said

    def test_only_a_whole_map_run_goes_back_to_look(self):
        """画一条短线去飞、回放一条录制的，补漏是特意关的：不满地图地去看，只在最后说一声。"""
        went, said = self.looks_flown()
        self.assertEqual({900, 700}, {round(x, -2) for x in went})
        self.assertIn("可能还有 1 只没看清", said)                            # 新芽那处没飞到，弗利斯那处看过了

        def line(task):
            walk = task._walk_with_transfers.side_effect
            task._walk_with_transfers.side_effect = lambda *args, **more: setattr(task, "_replay_plan", "画的线") or walk(*args, **more)
        went, said = self.looks_flown(line)
        self.assertEqual([], went)
        self.assertIn("可能还有 2 只没看清", said)

    def test_only_looking_flies_no_route(self):
        """停在回头看那一步的接着看：一段路线都不飞，每一只都先传送过去；去过两张图也只说看了哪几只。"""
        from src.tasks.KiboRouteTask import LOOKS_ONLY
        first = []

        def only(task):
            task.config[LOOKS_ONLY], task._transfer_failures = True, 4
            fly = task._backfill_point.side_effect
            task._backfill_point.side_effect = lambda nav, route, *rest: first.append((task._backfill_relocate, task._transfer_failures, rest[2])) or fly(nav, route, *rest)
        went, said = self.looks_flown(only)
        self.assertEqual({900, 700}, {round(x, -2) for x in went})
        self.assertEqual((True, 0, True), first[0], "不知道人停在哪、多高：先传送；贴着地面飞，和跑完以后回头看一样")
        self.assertTrue(said.startswith("跑完了：新芽山谷、弗利斯城邦，回头看没看清的特殊奇波，用时 0 分钟，这趟没发现特殊奇波，可能还有 1 只没看清。"), said)
        self.assertNotRegex(said, "段|补飞")

        def paid(task):
            only(task)
            task._backfill_point.side_effect = lambda *_: self.task_stop(task)
        went, said = self.looks_flown(paid)
        self.assertTrue(said.startswith("没跑完（发现付费相关画面）：新芽山谷、弗利斯城邦，"), said)

    @staticmethod
    def task_stop(task):
        task._run_summary.stop("发现付费相关画面")

    def test_the_report_says_where_they_are(self):
        """没看清的在哪，写传送点名和方向，不写坐标。"""
        s, marks = RunSummary(), Mock()
        s.maps["xysg"].segments["第 1 段"] = "未到段尾"
        marks.same.return_value, marks.likely.side_effect = {}, lambda region: [dict(id="甲", last=time.time() + 1, x=5001., y=1915.)]
        s.count_unsure(marks)
        told = "\n".join(s.lines({}, {"xysg": "新芽山谷"}))
        self.assertRegex(told, "没看清的在：新芽山谷，唤雷遗迹传送点东边 1[12]0 米")
        self.assertNotIn("补飞", told)

    def test_a_run_stopped_halfway_mentions_them(self):
        went, said = self.looks_flown(early=True)
        self.assertEqual([], went)
        self.assertIn("可能还有", said)

    def test_one_map_is_finished_before_changing_to_the_next(self):
        """两张图都跑，人在弗利斯：弗利斯看完、补完，再换到新芽看和补，只换一次图。换一次要四五十秒。
        以前先把两张图的都看完再补，次序是弗利斯、新芽、新芽、新芽、弗利斯，要换两次。"""
        s = RunSummary()
        near, far = book((50, 50)), book((60, 60))
        s.maps["xysg"].targets.update(near.targets)
        s.maps["fls"].targets.update(far.targets)
        went = []
        s.backfill(20, {"xysg": near, "fls": far}, lambda region, point, label: went.append(region) or (True, "已到达"), Waypoint, ("fls", 0, 0), None,
                   looks=[("xysg", 1, 1), ("xysg", 2, 2), ("fls", 9, 9)])
        self.assertEqual(["fls", "fls", "xysg", "xysg", "xysg"], went)

    def two_maps(self, legs=0, each=60., first=60., look=60.):
        """人在弗利斯，漏了 legs 处，一处要飞 each 秒；新芽有几只没看清的，头一只连换图 first 秒，后面一只 look 秒。返回 (总结, 开始补漏用的参数, 去过哪, 钟)。"""
        clock, went = [0.], []
        s = RunSummary(lambda: clock[0])
        far = book(*((10 * i, 10) for i in range(1, legs + 1)))
        s.maps["xysg"]
        s.maps["fls"].targets.update(far.targets)

        def fly(region, point, label):
            went.append((region, label))
            seen = sum("特殊奇波" in one for _, one in went)
            clock[0] += each if "特殊奇波" not in label else first if seen == 1 else look
            s.check()
            return True, "已到达"
        return s, (20, {"xysg": book((50, 50)), "fls": far}, fly, Waypoint, ("fls", 0, 0)), went, clock

    LOOKS = [("xysg", 1, 1), ("xysg", 2, 2)]

    def test_time_is_kept_for_the_special_ones_on_the_next_map(self):
        """前一张图补漏把 20 分钟用满还不够，后一张图的几只照样都要看到。实飞：换图后头一只 72 到 87 秒，后面平均 59 秒，补漏一程常要一分半。
        正飞着的一程不打断，多飞的也要算在留的里面。一个一个飞的、排成几程却估少了的都一样。"""
        def tour(region, targets):
            return [([Waypoint(*xy)], f"第 {k} 程") for k, xy in targets.items()], {}
        for each in (50., 75., 85., 95.):
            for looks in (1, 2, 3):
                for way in (None, tour):
                    with self.subTest(each=each, looks=looks, tour=way is not None):
                        s, args, went, clock = self.two_maps(legs=34, each=each, first=87., look=59.)
                        s.backfill(*args, looks=[("xysg", i, i) for i in range(looks)], tour=way)
                        self.assertEqual([("xysg", "没看清的特殊奇波")] * looks, went[-looks:])
                        flown = len(went) - looks
                        self.assertGreaterEqual(flown * each, 1200 - looks * LOOK_S - SPARE_S)      # 剩下的照样用来补漏
                        told = list(s.maps["fls"].attempts.values())
                        self.assertEqual((flown, 34 - flown), (told.count("已到达，上界仍未确认"), told.count(KEPT)))
                        self.assertEqual(("回头补漏补完了一轮", 0), (s.outcome, s.unseen))

    def test_the_plan_only_gets_the_time_that_is_left_over(self):
        """排补漏的时候拿到的剩余时间，已经扣掉了留给后面图的；排的时候出错，时限也要还回去。轮到最后一张图就不用再留。"""
        left = []
        s, args, *_ = self.two_maps(legs=1)
        s.maps["xysg"].targets.add(1)
        s.backfill(*args, looks=self.LOOKS, tour=lambda region, targets: left.append((region, s.deadline - s.clock())) or ([], {}))
        self.assertEqual([("fls", 1200 - 2 * LOOK_S - SPARE_S), ("xysg", 1200 - 120)], left[::2])

        s, args, *_ = self.two_maps(legs=1)
        seen = []

        def broken(region, targets):
            seen.append(s.deadline)
            s.__class__ = Watched
            raise ValueError("排不了")

        class Watched(RunSummary):
            def __setattr__(self, name, value):
                if name == "deadline":
                    seen.append(value)
                super().__setattr__(name, value)
        with self.assertRaises(ValueError):
            s.backfill(*args, looks=self.LOOKS, tour=broken)
        self.assertEqual([1200 - 2 * LOOK_S - SPARE_S, 1200, None], seen)

    def test_a_map_without_a_ledger_still_gets_its_look(self):
        s, (minutes, books, *rest), went, _ = self.two_maps()
        del books["xysg"]
        s.backfill(minutes, books, *rest, looks=self.LOOKS)
        self.assertEqual(["xysg", "xysg"], [region for region, _ in went])

    def test_the_summary_says_how_many_were_not_looked_at(self):
        """没看成的，总结里要说，不管是时间到了还是别的事停下的。看到一半停的那只也算；都看完了的不说。"""
        s, (_, books, *rest), went, clock = self.two_maps()
        s.backfill(1.5, books, *rest, looks=[*self.LOOKS, ("xysg", 3, 3)])
        self.assertEqual((2, TIME_UP, 2), (len(went), s.outcome, s.unseen))
        self.assertIn("还有 2 只没看清的特殊奇波没来得及去。", list(s.lines(books, {})))
        s, (minutes, books, _, *rest), *_ = self.two_maps(legs=1)
        s.backfill(minutes, books, lambda *_: s.stop("连续五次传送失败"), *rest, looks=self.LOOKS)
        self.assertIn("还有 2 只没看清的特殊奇波没来得及去。", list(s.lines(books, {})))

        def broken(*_):
            raise ValueError("出错了")
        s, (minutes, books, _, *rest), *_ = self.two_maps(legs=1)
        with self.assertRaises(ValueError):
            s.backfill(minutes, books, broken, *rest, looks=self.LOOKS)
        self.assertEqual(2, s.unseen)
        s, (minutes, books, fly, *rest), *_ = self.two_maps()
        s.gap("fls", "第 1 段", 1, Waypoint(5, 5), "受阻")
        s.backfill(minutes, books, lambda region, point, label: s.stop(FOUND) if "第 1 段" in label else fly(region, point, label), *rest, looks=self.LOOKS)
        self.assertEqual((FOUND, 2), (s.outcome, s.unseen))             # 还在补跳点就停了
        s, (minutes, books, *rest), *_ = self.two_maps()
        s.backfill(minutes, books, *rest, looks=self.LOOKS)
        self.assertNotIn("没来得及去", "".join(s.lines(books, {})))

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
        self.assertEqual("回头补漏补完了一轮", s.outcome)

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
        self.assertEqual(TIME_UP, s.outcome)
        self.assertEqual({1: TIME_UP, 2: TIME_UP}, s.maps["fls"].attempts)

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
        self.assertEqual(TIME_UP, s.outcome)
        self.assertEqual({1: "上界已确认", 2: "上界已确认", 3: "上界已确认", 4: TIME_UP}, s.maps["fls"].attempts)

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
        self.assertEqual(s.outcome, TIME_UP)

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
        for term in ["执行 2 段，跑到段尾 1 段", "第 4 段第 2 点", "回头补之前 1 个，补完还剩 1 个",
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

    def run_two_maps(self, early=False, lose_after_bend=False, bend_error=None, bend_stop=False, broken=None, eggs=None, rig=None, many=1, setup=lambda task: None, **kind):
        """rig(task)：开跑之前再改几样；many：一段有几个点。"""
        self.enterContext(patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)))    # 已点头用卡的假游戏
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
        task._picks_after.return_value = ""
        if eggs is not None:
            task._picks_after.side_effect = lambda *_: eggs.append(task._run_summary.cancelled)
        setup(task)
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
            mock("src.kibo.place_text.portals", return_value={})          # 点位表是假的，别让它记成一直没有地名
            mock("src.kibo.sweep_store.region_index").return_value.points = []
            mock("src.kibo.coverage.Coverage.of", side_effect=lambda region: book())       # 不看本机有没有数据包
            mock("src.kibo.swept.prepare")                    # 点位表是假的，不能记进整个进程共用的缓存
            points = [Waypoint(1, 2), Waypoint(4, 5)] if lose_after_bend or bend_stop or bend_error else [Waypoint(1 + 3 * n, 2 + 3 * n) for n in range(many)]
            self.service = service.instance.return_value
            if rig:
                rig(task)
            mock("src.kibo.route.Route.load", side_effect=lambda p: Route("合成", p.name, list(points), **kind))
            mock("src.tasks.KiboRouteTask._probe_avoid_spots", return_value=())
            mock("src.tasks.KiboRouteTask.live")
            mock("src.tasks.KiboRouteTask.tested.notes", return_value=NS(has=lambda which, row: True, kind=lambda who: "", checked=lambda who: True, rode=lambda who, kind, speed=None: None, speed=lambda who: 0.))      # 「让软件规划」问过了；不碰这台电脑上记的
            try:
                KiboRouteTask.run(task)
            except ValueError as error:
                self.assertIs(broken, error)
            report = (Path(folder) / "summary.md").read_text(encoding="utf8")
        return task, report

    def test_the_first_tries_abroad_are_asked_about_in_the_last_line(self):
        """外服先试过的，跟在最后那句后面请他看，弹出来的也是这一句。没试过的一个字都不多。"""
        ask = "繁中服先试的 1 个蛋、1 个箱子做完了，请看看做对了没有。软件都忙完以后，到「每天刷新」说一声。"
        for tried, tail in (({"egg": True, "chest": True}, ask), ({"egg": False}, ""), ({}, "")):
            def setup(task, tried=tried):
                task._picks_after.side_effect = lambda *_: vars(task).update(_trial_over=dict(tried), _game_lang="zh-TW") or ""
            task, _report = self.run_two_maps(setup=setup)
            said = next(call for call in task.log_info.call_args_list if call.args[0].startswith("跑完了"))
            self.assertTrue(said.kwargs["notify"])
            self.assertEqual(bool(tail), said.args[0].endswith(ask), said.args[0])
            self.assertEqual(bool(tail), "先试的" in said.args[0])

    def test_a_whole_map_is_flown_at_the_height_that_was_tried(self):
        """设了 60 米的，以前跑整图一开头就报错停下。"""
        from src.kibo.route import FlightHeight
        with patch("src.tasks.KiboRouteTask.FlightHeight", side_effect=FlightHeight) as made:
            self.run_two_maps(setup=lambda task: task.config.update({"巡航离地高度(米)": 60}))
        self.assertEqual({50.}, {call.args[0] for call in made.call_args_list})

    # ---- 半路去抓特殊奇波：断开、摆回去（docs/spec/route-catch.md）----

    def with_catcher(self, walk=None, clear=lambda: True, **more):
        """路上去抓的那一位换成假的。walk(catcher, route, visit, progress) 是飞一段的时候做什么，clear() 是办排着队的那几只。"""
        self.catcher = catcher = Mock()

        def rig(task):
            task._out_of_replay = lambda: KiboRouteTask._out_of_replay(task)
            task._check_kibo.return_value = False
            task.cards, self.task = "凭证", task

            def make(nav, state, fly, aside, regions, ticket, chests=()):
                catcher.fly, catcher.aside, catcher.made, catcher.chest_maps = fly, aside, (regions, ticket), chests
                return catcher
            task._catcher_for.side_effect = make
            catcher.clear.side_effect = lambda near=None: clear()
            if walk:
                task._walk_with_transfers.side_effect = lambda nav, route, laps, visit, progress, *_, **__: walk(catcher, route, visit, progress)
        return self.run_two_maps(rig=rig, **more)

    def test_the_route_is_put_back_after_going_aside(self):
        """去抓的时候 fly() 会改路线、段名、点号：回来都摆回去，点数不多算，漏的点照样记在原来那一段上。"""
        seen = []

        def walk(catcher, route, visit, progress):
            if route.region != "xysg":
                return
            progress(0, 0), progress(0, 1), progress(0, 2)
            sample = Mock()
            self.assertFalse(visit(sample))
            catcher.look.assert_called_once_with(sample)
            self.task._owner_replay, self.task._owner_region = True, "xysg"
            for _ in range(2):                                      # 在同一个地方接连办了两只
                with catcher.aside():
                    self.assertEqual((False, None), (self.task._owner_replay, self.task._owner_region))
                    catcher.fly("xysg", Waypoint(90, 90), "特殊奇波旁边", True)
                    seen.append(self.service.set_route.call_args.args[0].waypoints[0].x)
                self.assertIs(route, self.service.set_route.call_args.args[0])
                self.assertEqual((True, "xysg"), (self.task._owner_replay, self.task._owner_region))
            progress(0, 2), progress(0, 3)
            self.task._record_gap(2, "测试受阻")
        _, report = self.with_catcher(walk, many=4)
        self.assertEqual([90, 90], seen)
        self.assertEqual([(0, 0), (1, 1), (2, 2), (2, 2), (3, 3)], [(call.args[0], call.kwargs["reached"]) for call in self.service.set_progress.call_args_list][:5])
        gap, = [line for line in report.splitlines() if "测试受阻" in line]
        self.assertIn("新芽山谷 第 1/1 段第 3 点（7, 8）", gap)
        self.assertEqual((["xysg", "fls"], "凭证"), self.catcher.made)
        self.assertEqual("", self.task.cards, "点过的头用一次就没了")

    def test_only_the_maps_that_are_flown_get_ready_for_catching(self):
        """「每天刷新」只跑弗利斯、两张图都捡：去捡的时候不抓，新芽用不着准备。捡宝箱的是哪几张另外说：选了「特殊的就抓」的才一起备好（_catcher_for）。"""
        from src.kibo.day_plan import Day

        def setup(task):
            task.daily, task.chest_cards = Day("两图都跑", ("run", "chest", "egg"), ("fls",), 1, ("fls", "xysg"), ("xysg",)), ""
            task._full_regions.return_value = ["fls"]
        self.with_catcher(setup=setup)
        self.assertEqual((["fls"], "凭证", ("fls", "xysg")), (*self.catcher.made, self.catcher.chest_maps))
        self.assertEqual(["fls"], self.task._run_full.call_args.args[0], "跑的还是那一张")

    def test_a_trip_only_for_chests_has_one_too(self):
        """只去捡宝箱的：捡以前就造好（选了「特殊的就抓」、点过头才真造，见 _catcher_for），走开、飞过去用的和跑图路上一样，完了收好。只去捡蛋的不造。"""
        from src.kibo import consent
        from src.kibo.day_plan import Day
        from src.tasks import chest_hands
        for source, day in (("去捡宝箱", Day("两图都跑", ("chest",), chest=("fls", "xysg"))), ("去捡蛋", Day("两图都跑", ("egg",), egg=("fls",)))):
            seen = []

            def setup(task, source=source, day=day):
                task.config["路线来源"], task.daily, task.chest_cards = source, day, "宝箱怪的"
                task._day_trips.return_value = ["哪几样"]

                def trips(_trips, _nav, _state, fly, *_):
                    seen.append(task._catcher)
                    fly("fls", Waypoint(50, 50), "第 1/2 处宝箱", True)
                    if task._catcher is not None:
                        with self.catcher.aside():
                            self.catcher.fly("fls", Waypoint(90, 90), "特殊奇波旁边", True)
                    self.assertEqual(50, self.service.set_route.call_args.args[0].waypoints[0].x, "地图上那条线摆回去")
                    task._run_summary.maps["fls"].sightings["它"] = 1., 2., "开出来的宝箱怪"
                    return ""
                task._pick_trips.side_effect = trips
            with self.subTest(source), patch.object(chest_hands, "barred", return_value=""), patch.object(consent, "given", return_value=True):
                task, _report = self.with_catcher(setup=setup)
                if source == "去捡蛋":
                    task._catcher_for.assert_not_called()
                    self.assertEqual([None], seen)
                    continue
                self.assertEqual(([self.catcher], ((), ""), ("fls", "xysg")), (seen, self.catcher.made, self.catcher.chest_maps))
                self.catcher.close.assert_called_once()
                self.assertEqual("宝箱怪的", task._chest_cards)

    def test_an_error_on_the_way_still_puts_it_back(self):
        def walk(catcher, route, visit, progress):
            with self.assertRaises(ValueError), catcher.aside():
                catcher.fly(route.region, Waypoint(90, 90), "特殊奇波旁边", True)
                raise ValueError("出错")
            self.assertIs(route, self.service.set_route.call_args.args[0])
        self.with_catcher(walk)

    def test_backfill_time_stands_still_meanwhile(self):
        """补漏的时候碰到一只：飞完手上这一程再去，补漏剩下的时间没少，正抓着的时候也不会当成时间到了。"""
        left, clock = [], [0.]

        def clear():
            summary = self.task._run_summary
            if summary.deadline is None:
                return True
            summary.clock = lambda: clock[0]
            summary.deadline = 700.
            with self.catcher.aside():
                self.assertIsNone(summary.deadline)
                clock[0] += 5000.
                summary.check()
            left.append(summary.deadline - summary.clock())
            clock[0] = 0.
            return False
        task, _ = self.with_catcher(clear=clear)
        self.assertEqual([700., 700.], left)
        self.assertIs(True, task._backfill_relocate, "骑着停在半路的，下一程先传送")

    def test_when_the_waiting_ones_are_seen_to(self):
        """补漏之前、每一程飞完、补漏完了各办一次，去捡蛋的路上看到的不去；付费画面停下的，后面都不去了。"""
        steps = []
        task, _ = self.with_catcher(lambda *_: self.task._record_gap(0, "测试受阻"), lambda: steps.append("办") or True, eggs=[])
        self.assertEqual(["办"] * 4, steps)
        self.assertEqual(2, task._backfill_point.call_count)
        self.catcher.close.assert_called_once()
        self.assertEqual((None, ""), (task._catcher, task.catching))
        steps.clear()

        def paid(summary, *_, **__):
            summary.cancelled = "发现付费相关画面"
        with patch.object(RunSummary, "backfill", paid):
            self.with_catcher(clear=lambda: steps.append("办") or True)
        self.assertEqual(["办"], steps)

    def test_time_runs_out_with_one_still_waiting(self):
        """补漏的时间到了的那一程看到的，也要去：时限只管补漏。"""
        steps = []

        def late(summary, *_, **__):
            steps.append("到点")
            summary.cancelled = TIME_UP
        with patch.object(RunSummary, "backfill", late):
            self.with_catcher(clear=lambda: steps.append(self.task._run_summary.cancelled) or True)
        self.assertEqual([None, "到点", None], steps)

    def test_the_record_is_closed_whatever_happens(self):
        from src.kibo.game_launcher import LaunchPaused

        def stop(*_):
            raise LaunchPaused("需要手动登录")
        self.with_catcher(stop)
        self.catcher.close.assert_called_once()
        self.assertIsNone(self.task._catcher)

    def test_eggs_cut_short_are_told_and_nothing_is_caught_on_the_way(self):
        """去捡蛋以前就跟去抓的那位说好了：路上看到的只记不抓。半路停下了（比如蛋的背包满了），总结里说为什么。"""
        steps = []

        def eggs(*_):
            steps.append("捡蛋")
            self.assertIn("只记下来", self.catcher.busy)
            self.task._run_summary.flown = True
            return "蛋的背包满了"

        def walk(*_):
            self.assertNotIsInstance(self.catcher.busy, str, "跑图的时候照抓")
            self.task._picks_after.side_effect = eggs
        task, _ = self.with_catcher(walk, lambda: steps.append("办") or True)
        self.assertEqual("捡蛋", steps[-1])
        self.assertTrue(any("捡蛋半路停下了（蛋的背包满了）" in call.args[0] and call.kwargs.get("notify") for call in task.log_info.call_args_list))

    def test_looks_at_what_was_not_clear_on_the_way(self):
        """拐过去看没看清的那一位：每一眼都给它，抓的那一位先看；收尾时撤掉。总结里写拐了几次。"""
        looker, order = Mock(), []

        def walk(catcher, route, visit, progress):
            self.assertIs(looker, self.task._looker)
            catcher.look.side_effect, looker.look.side_effect = lambda sample: order.append("抓"), lambda sample: order.append("看")
            visit(Mock())
            self.task._run_summary.asides = 3, 2
        task, report = self.with_catcher(walk, setup=lambda task: setattr(task, "_looker_for", lambda nav, state: looker))
        self.assertEqual(["抓", "看"], order[:2])
        self.assertIsNone(task._looker)
        self.assertIn("路上拐过去看了 3 次，当场看清 2 次。", report)

    def test_found_and_stop_does_not_reach_the_catcher(self):
        def walk(catcher, route, visit, progress):
            self.task._check_kibo.return_value = True
            self.assertTrue(visit(Mock()))
            catcher.look.assert_not_called()
        self.with_catcher(walk, early=True)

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

    def test_designed_segments_do_not_ask_the_old_obstacle_map(self):
        """自动排好的一段又真按真实地形飞：选传送点、进场都不查老的障碍图，要绕开首领领地。段尾关掉，补漏、捡蛋不受影响。"""
        plan = dict(replay=True, mesh_metadata={"planner": "route_design"})
        for ready, kind, want in ((True, plan, True), (False, plan, False), (True, dict(replay=True), False)):
            for broken in (None, RuntimeError("传送失败")):
                seen = []

                def setup(task):
                    def start(*_):
                        seen.append((task._by_terrain, task._off_bosses))
                    task._segment_start.side_effect = start

                    def walk(*_, **__):
                        seen.append((task._by_terrain, task._off_bosses))
                        if broken:
                            raise broken
                    task._walk_with_transfers.side_effect = walk
                with self.subTest(ready=ready, kind=kind, broken=broken), patch.object(KiboRouteTask, "_exact_ready", return_value=ready), \
                        patch.object(KiboRouteTask, "_recover_game", return_value=False):
                    task, _ = self.run_two_maps(setup=setup, **kind)
                    self.assertEqual({(want, want)}, set(seen))
                    self.assertGreaterEqual(len(seen), 4)
                    self.assertEqual((False, False), (task._by_terrain, task._off_bosses))

    def fly_laps(self, walk=lambda task, nav, progress: None, source="路线文件", **more):
        """「路线文件」或者软件规划的飞两圈，走真的圈循环。每传送、进场、起飞一次，记下 (做什么, _by_terrain, _exact_region)。"""
        seen = []

        def setup(task):
            task.config.update({"路线来源": source, "路线文件": Path("fls"), "循环次数": 2, "自动传送到起点": True, "骑乘方式": "长按空格", "巡航离地高度(米)": 50, "跑完后补飞(分钟)": 20})
            task._check_kibo.return_value = False
            task._backfill_minutes = lambda replay: KiboRouteTask._backfill_minutes(task, replay)
            see = lambda what: lambda *_, **__: seen.append((what, task._by_terrain, task._exact_region))
            task._teleport_to_start.side_effect = see("传送")
            task._auto_route.side_effect = lambda *_: Route("自动规划", "fls", [Waypoint(1, 2)])
            task._check_approach.side_effect = see("进场")

            def fly(nav, route, laps, visit, progress, *_, **__):
                see("飞")()
                self.flown.append(route)
                walk(task, nav, progress)
            task._walk_with_transfers.side_effect = fly
        self.flown = []
        with patch("src.kibo.planner.safe_drawing", side_effect=lambda points, *_, **__: points), \
                patch.object(KiboRouteTask, "_recover_game", return_value=False):
            task, report = self.run_two_maps(setup=setup, **more)
        return task, seen, report

    def test_laps_on_the_terrain_go_in_by_the_terrain_too(self):
        """画的线真按真实地形飞：传送、进场的时候就要知道，镜头才会低头，才不查老的障碍图。飞完了、半路出错都要清掉。"""
        broken = ValueError("半路坏了")

        def crash(task, nav, progress):
            raise broken
        for exact, source in product((True, False), ("路线文件", AUTO_PLAN)):
            # 设置故意和导航说的相反：开跑以后在「任务列表」里改的开关，这一趟的导航不认（用户还能当场改）
            with self.subTest(exact=exact, source=source), patch.object(KiboRouteTask, "_will_fly_exact", return_value=not exact), patch.object(KiboRouteTask, "_exact_ready", return_value=exact):
                task, seen, _ = self.fly_laps(source=source)
                self.assertEqual([(what, exact, "fls" if exact else None) for what in ("传送", "进场", "飞") * 2], seen)
                self.assertEqual([exact] * 2, [route.replay for route in self.flown])
                self.assertEqual((False, None), (task._by_terrain, task._exact_region))
                self.assertEqual(exact, task._level_camera.called, "没下坐骑的，镜头还是游戏摆的，要先低头")
                task, seen, _ = self.fly_laps(crash, source, broken=broken)
                self.assertEqual(3, len(seen))
                self.assertEqual((False, None), (task._by_terrain, task._exact_region))

    def test_a_low_run_is_mended_low(self):
        """贴着飞完的，回头补漏也贴着：不然一趟的后二十分钟又飞到顶上去了。"""
        def miss(task, nav, progress):
            task._record_gap(0, "测试受阻")
        for exact in (True, False):
            with self.subTest(exact=exact), patch.object(KiboRouteTask, "_exact_ready", return_value=exact):
                task, _, _ = self.fly_laps(miss)
                self.assertTrue(task._backfill_point.call_args_list)
                self.assertEqual({exact}, {call.args[4] for call in task._backfill_point.call_args_list})
                with patch.object(RunSummary, "backfill") as mend:
                    self.fly_laps(miss)
                self.assertEqual((exact, exact), tuple(mend.call_args.kwargs[key] is not None for key in ("covered", "tour")), "看够了的不补，漏掉的排成一程一程飞")

    def one_map_short(self, task):
        """只有新芽有地形数据，弗利斯没有。接在 setup 里用。"""
        def attach(nav, _):
            nav.flight, nav.floor_follow, nav.exact_source = Mock(), True, lambda region: Mock() if region == "xysg" else None
        task._attach_terrain.side_effect = attach

    def test_mending_and_eggs_say_how_they_fly_themselves(self):
        """两张图连跑，后一张没有数据：回到前一张补漏、捡蛋都贴着飞，首页那句要收掉；去后一张补漏的才写着。"""
        seen = []

        def mend(summary, minutes, books, navigate, *_, **__):
            for region in ("xysg", "fls", "xysg"):
                navigate(region, Waypoint(1, 2), "漏掉的")

        def setup(task):
            self.one_map_short(task)
            task.config.update({"骑乘方式": "长按空格", "巡航离地高度(米)": 50, "跑完后补飞(分钟)": 20, FOLLOW_SWITCH: True, "地形提前爬升": True, "贴地时绕开山体": True})
            task._backfill_point.side_effect = lambda nav, route, *_: seen.append((route.region, task.flies_high, task.flies_over)) or (True, "")
            task._walk_with_transfers.side_effect = lambda *_, **__: setattr(task, "flies_high", "none")
            task._picks_after.side_effect = lambda regions, nav, state, fly: [fly(region, Waypoint(3, 4), "第 1/1 个蛋", False) for region in ("fls", "xysg")]
        with patch.object(RunSummary, "backfill", mend), patch.object(KiboRouteTask, "_no_ground", side_effect=lambda _, region: "" if region == "xysg" else "none"):
            task, _ = self.run_two_maps(setup=setup, replay=True)
        self.assertEqual([("xysg", "", "xysg"), ("fls", "none", "fls"), ("xysg", "", "xysg"), ("fls", "none", "fls"), ("xysg", "", "xysg")], seen)

    def test_back_from_catching_the_words_are_put_back(self):
        """半路去抓一只，去的时候贴着飞。回来接着飞原来那一段，那句话也要摆回去。"""
        def walk(catcher, route, visit, progress):
            self.task.flies_high, self.task.flies_over = "route", "fls"
            with catcher.aside():
                self.task.flies_high, self.task.flies_over = "", "xysg"
            self.back = self.task.flies_high, self.task.flies_over
        self.with_catcher(walk, early=True)
        self.assertEqual(("route", "fls"), self.back)

    def test_the_words_go_when_the_run_ends(self):
        """不清的话，下一趟只去捡蛋，首页还挂着上一趟的「没贴着地面飞」。"""
        during = []
        for broken in (None, ValueError("半路坏了")):
            def go(task, nav, progress):
                progress(0, 0)
                during.append(task.flies_high)
                if broken:
                    raise broken
            with self.subTest(broken=broken):
                task, _, _ = self.fly_laps(go, broken=broken)
                self.assertEqual(("", ""), (task.flies_high, task.flies_over))
        self.assertEqual({True}, set(map(bool, during)))

    def test_says_how_it_flies_once_a_lap_and_once_a_map(self):
        def go(task, nav, progress):
            for index in range(2):
                progress(0, index)
        with patch.object(KiboRouteTask, "_say_flight_way") as say:
            self.fly_laps(go, many=2)
            self.assertEqual(["合成 第 1 圈", "合成 第 2 圈"], [call.args[3] for call in say.call_args_list])
            say.reset_mock()

            def setup(task):
                task._full_segments.side_effect = lambda region: [Path(region)] * 2
                task._walk_with_transfers.side_effect = lambda nav, route, laps, visit, progress, *_, **__: go(task, nav, progress)
            self.run_two_maps(setup=setup, many=2)
            self.assertEqual(["新芽山谷 第 1/2 段", "弗利斯城邦 第 1/2 段"], [call.args[3] for call in say.call_args_list], "一张图说一次")

    def test_the_way_round_after_another_station_still_flies_by_the_terrain(self):
        """换了传送点、要先拐一下的：不查老障碍图的，拐弯那几点也得按真实地形飞。照录制飞的照旧。"""
        for ready in (True, False):
            with patch.object(KiboRouteTask, "_exact_ready", return_value=ready):
                task, _ = self.run_two_maps(early=True, lose_after_bend=True, replay=True, mesh_metadata={"planner": "route_design"})
            self.assertIs(ready, task._fly_approach.call_args.args[1].replay)

    def test_a_planned_run_only_fills_in_what_it_set_out_to_see(self):
        """「让软件规划」：今天看过的都不在要看的里面。以前补漏照整张图来，两分钟飞完，又花二十分钟去飞看过的地方。"""
        from src.kibo.sweep_plan import Left
        from src.tasks.KiboRouteTask import LEFT_ONLY
        three = book((1, 2), (500, 500), (900, 900))
        for only in (True, False):
            def setup(task):
                task.config[LEFT_ONLY] = only
                task._full_sets = None, {("xysg", "要看的"): Left(frozenset({2, 99}), 2), ("fls", "要看的"): Left(frozenset({1, 3}), 2)}
            wanted = {}
            with (patch.object(RunSummary, "backfill", lambda summary, *_, **__: wanted.update({region: set(one.targets) for region, one in summary.maps.items()})),
                  patch(f"{__name__}.book", lambda: Coverage(NS(id=i, x=x, y=y) for i, (x, y) in three.targets.items()))):
                self.run_two_maps(setup=setup)
            self.assertEqual({"xysg": {2}, "fls": {1, 3}} if only else {"xysg": {1, 2, 3}, "fls": {1, 2, 3}}, wanted)

    def test_a_map_planned_again_on_the_way_is_counted_again(self):
        """两张图连着跑，开跑时第二张数出来 1 段，轮到它的时候重新排成 3 段：以前最后一段会出错，整趟停下。"""
        def setup(task):
            asked = []

            def files(region):
                asked.append(region)
                return [Path(str(k)) / region for k in range(3 if region == "fls" and asked.count("fls") > 1 else 1)]
            task._full_segments.side_effect = files
            task._walk_with_transfers.side_effect = lambda nav, route, laps, visit, progress, *_, **__: progress(0, 0)
        task, _ = self.run_two_maps(setup=setup)
        said = [call.args[1] for call in task.info_set.call_args_list if call.args[0] == "跑图状态"][-1]
        self.assertIn("4/4 段到了终点", said)

    def test_a_map_with_nothing_left_is_not_a_failure(self):
        """两张图都跑，新芽今天都看过了：不能说「没跑完（新芽山谷没跑成）」，也不能不说跑完了。"""
        from src.tasks.KiboRouteTask import LEFT_ONLY

        def setup(task):
            task.config[LEFT_ONLY], task._full_sets = True, (None, {})
            task._full_segments.side_effect = lambda region: [] if region == "xysg" else [Path(region)]
            task._walk_with_transfers.side_effect = lambda nav, route, laps, visit, progress, *_, **__: progress(0, 0)
        task, _ = self.run_two_maps(setup=setup)
        self.assertTrue(any(call == (("整图全部跑完",), {"notify": True}) for call in map(tuple, task.log_info.call_args_list)), task.log_info.call_args_list)
        said = [call.args[1] for call in task.info_set.call_args_list if call.args[0] == "跑图状态"][-1]
        self.assertTrue(said.startswith("跑完了：弗利斯城邦"), said)

    def test_finished_two_map_task_writes_summary_in_run_folder(self):
        task, report = self.run_two_maps()
        self.assertIn("## 新芽山谷", report)
        self.assertIn("## 弗利斯城邦", report)
        self.assertIn("回头补之前 1 个，补完还剩 1 个", report)
        self.assertIn("回头补之前 1 个，补完还剩 0 个", report)
        self.assertEqual(task._backfill_point.call_count, 2)

    def test_running_out_of_time_to_backfill_does_not_linger(self):
        """补飞的时限到了只是不再补。一直记着「已停」的话，以后松开前进都不会取消游戏的自动前进，人停不住，会往前面的崖上冲。"""
        paid, pressed = "发现付费相关画面", {}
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

    def said(self, **more):
        task, _ = self.run_two_maps(**more)
        return [call.args[1] for call in task.info_set.call_args_list if call.args[0] == "跑图状态"][-1]

    def test_the_second_map_that_was_skipped_all_the_way_is_said(self):
        """取不到画面不算传送失败：第二张一段一段全跳过，照样走到末段，以前写的是「跑完了」。"""
        from ok.task.exceptions import CaptureException

        def rig(task):
            def start(route, state):
                if route.region == "fls":
                    raise CaptureException("取不到游戏画面")
            task._segment_start.side_effect = start
            task._walk_with_transfers.side_effect = lambda nav, route, laps, visit, progress, *_, **__: progress(0, 0)
        with patch.object(KiboRouteTask, "_recover_game", return_value=False):
            said = self.said(rig=rig)
        self.assertTrue(said.startswith("没跑完（弗利斯城邦没跑成，取不到游戏画面）：新芽山谷、弗利斯城邦，"), said)

    def go(self, bad, task=None, segments=4, raises="_segment_start"):
        """一张图四段；bad(图, 第几段) 是真的那几段起不了飞。"""
        def rig(task):
            task._full_segments.side_effect = lambda region: [Path(f"{region}-{k}") for k in range(1, segments + 1)]
            self.at = None

            def approach(*_, **__):
                region, k = self.at
                if bad(region, k):
                    raise self.error
            task._full_regions.return_value = ["xysg", "fls"]
            getattr(task, raises).side_effect = approach
            task._run_full.side_effect = lambda regions, run, optimizer: KiboRouteTask._run_full(
                task, regions, lambda region, k, total, path: (setattr(self, "at", (region, k)), run(region, k, total, Path(region)))[1], optimizer)
            task._walk_with_transfers.side_effect = lambda nav, route, laps, visit, progress, *_, **__: progress(0, 0)
            self.task = task
        with patch.object(KiboRouteTask, "_recover_game", return_value=False):
            return self.said(rig=rig)

    def told(self, text):
        return next(call for call in self.task.log_info.call_args_list if call.args[0].startswith(text))

    def test_only_the_first_part_of_the_second_map_was_flown(self):
        """弗利斯只飞了第 1 段，后面取不到画面全跳过：以前写「跑完了，但有路段没到终点」。中间漏一段、后面又飞起来的，还是原来那句。"""
        from ok.task.exceptions import CaptureException
        self.error = CaptureException("取不到游戏画面")
        said = self.go(lambda region, k: region == "fls" and k > 1)
        self.assertTrue(said.startswith("没跑完（弗利斯城邦第 2 段起没跑成，取不到游戏画面）：新芽山谷、弗利斯城邦，"), said)
        self.assertIn("5/8 段到了终点", said)
        self.assertIsNot(True, self.told("整图").kwargs.get("notify"), "先弹一条「跑到末段」，紧跟着又说没跑完")
        said = self.go(lambda region, k: region == "fls" and k == 2)
        self.assertTrue(said.startswith("跑完了，但有路段没到终点："), said)
        self.assertIs(True, self.told("整图").kwargs.get("notify"))
        said = self.go(lambda region, k: k > 2)
        self.assertTrue(said.startswith("没跑完（新芽山谷第 3 段起、弗利斯城邦第 3 段起没跑成，取不到游戏画面）："), said)

    def test_the_second_map_whose_place_was_never_made_out(self):
        """传送过去了，却认不出人在哪：一个点一个点跳完，不算这一段出错。也要说为什么。"""
        self.error = RuntimeError("无法确认当前位置，停止飞往航点")
        said = self.go(lambda region, k: region == "fls", raises="_check_approach")
        self.assertTrue(said.startswith("没跑完（弗利斯城邦没跑成，无法确认当前位置，停止飞往航点）："), said)

    def test_the_reason_is_that_of_the_parts_left_over(self):
        """前面零星漏过一段、后来飞起来了：写的是后面那一串为什么没飞成，不是早先那一回的。"""
        def bad(region, k):
            self.error = RuntimeError("早先的缘故" if k == 1 else "后来的缘故")
            return region == "fls" and k != 2
        said = self.go(bad, raises="_check_approach")
        self.assertTrue(said.startswith("没跑完（弗利斯城邦第 3 段起没跑成，后来的缘故）："), said)

    def test_stopping_early_says_why(self):
        """换图的传送一直不成、发现了就停：以前都写「跑完了，但有路段没到终点」。"""
        def portal(task):
            def run(regions, run_segment, optimizer):
                run_segment(regions[0], 1, 1, Path(regions[0]))
                task._gave_up = "连续五次传送失败"
                return False
            task._run_full.side_effect = run

        def found(task):
            task._check_kibo.return_value = True
            task._walk_with_transfers.side_effect = lambda nav, route, laps, visit, progress, *_, **__: (progress(0, 0), visit(Mock()))
        for rig, why in ((portal, "连续五次传送失败"), (found, "发现了特殊奇波，照你选的停下了")):
            with self.subTest(why):
                said = self.said(rig=rig, early=rig is found)
                self.assertTrue(said.startswith(f"没跑完（{why}）：新芽山谷，"), said)
                self.assertIn("，弗利斯城邦没跑", said)

    def test_any_other_error_does_not_say_it_finished(self):
        def rig(task):
            def run(regions, run_segment, optimizer):
                run_segment(regions[0], 1, 1, Path(regions[0]))
                raise KeyError("想不到的错")
            task._run_full.side_effect = run
        with self.assertRaises(KeyError):
            self.run_two_maps(rig=lambda task: (rig(task), setattr(self, "task", task)))
        said = [call.args[1] for call in self.task.info_set.call_args_list if call.args[0] == "跑图状态"][-1]
        self.assertTrue(said.startswith("没跑完（出错停下了）："), said)

    def test_aborted_full_task_summarizes_without_starting_backfill(self):
        task, report = self.run_two_maps(early=True)
        task._backfill_point.assert_not_called()
        self.assertIn("没有回头补漏", report)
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
                               "发现特殊奇波 1 只，有 1 个点没飞到。去「地图」看位置。")
        summary.maps["fls"].segments["2"] = "到段尾"
        summary.gaps.clear()
        summary.maps["fls"].sightings.clear()
        self.assertTrue(summary.headline({}).startswith("跑完了：xysg、fls，用时 50 分钟，4/4 段到了终点，这趟没发现特殊奇波"))
        self.assertTrue(summary.headline({}, "中途停止了").startswith("没跑完（中途停止了）"))
        summary.flown = True                                       # 路线和补漏都完了，停在顺便捡蛋那一段
        self.assertTrue(summary.headline({}, "中途停止了").startswith("跑完了："))
        self.assertIn("捡蛋半路停下了（中途停止了）", summary.headline({}, "中途停止了"))
        self.assertNotIn("半路停下", summary.headline({}))

    def test_a_map_that_never_took_off_is_not_finished(self):
        """玩家（1.1.2）：两张图一起跑，「跑完一张就停了，显示跑完了」。说好要跑的有一张一段没飞成，就写它没跑成、为什么。"""
        names = {"xysg": "新芽山谷", "fls": "弗利斯城邦"}
        summary = RunSummary(clock=lambda: 0.)
        summary.planned = "xysg", "fls"
        summary.maps["xysg"].segments["1"], summary.maps["xysg"].flown = "到段尾", {"1"}
        self.assertTrue(summary.headline(names).startswith("没跑完（弗利斯城邦没跑成）：新芽山谷，"), "没轮到的，也没有缘故可说")
        summary.maps["fls"].segments["1"], summary.maps["fls"].why = "未到段尾", "取不到画面：等了 10 秒。"
        self.assertTrue(summary.headline(names).startswith("没跑完（弗利斯城邦没跑成，取不到画面，等了 10 秒）："), summary.headline(names))
        summary.maps["fls"].why = "OpenCV(4.10) error: (-215)"
        self.assertTrue(summary.headline(names).startswith("没跑完（弗利斯城邦没跑成）："), "识图库报的英文，用户看不懂")
        self.assertIn("1/2 段到了终点，这趟没发现特殊奇波，弗利斯城邦没跑", summary.headline(names, "中途停止了"))
        self.assertTrue(summary.headline(names, "中途停止了").startswith("没跑完（中途停止了）："))
        summary.maps["fls"].flown.add("1")                         # 起飞过、没到头的，还是原来那句
        self.assertTrue(summary.headline(names).startswith("跑完了，但有路段没到终点："))
        summary.maps["fls"].segments["1"] = "到段尾"
        self.assertTrue(summary.headline(names).startswith("跑完了："))
        self.assertNotIn("没跑", summary.headline(names))

    def test_what_became_of_the_special_ones(self):
        """最后多两句：抓到几只、留给他几只。没有就不写；跑掉的不在了，不算留着的。"""
        summary = RunSummary()
        summary.maps["xysg"].segments["1"] = "到段尾"
        self.assertNotRegex(summary.headline({}), "抓到|留给你")
        for hows, said in ((("caught", "spared", "left"), "，抓到 1 只，留给你 2 只。"), (("caught", "caught"), "，抓到 2 只。"), (("unsure",), "，留给你 1 只。"), (("gone",), "这趟没发现特殊奇波。")):
            summary.catches = [NS(how=how) for how in hows]
            with self.subTest(hows):
                self.assertTrue(summary.headline({}).endswith(said), summary.headline({}))

    def chests(self, *states, **more):
        now = [0.]
        summary = RunSummary(clock=lambda: now[0])
        now[0] = 60. * more.pop("minutes", 17)
        summary.chests = [("xysg", NS(id=100900 + i, x=1., y=2.), state, why) for i, (state, why) in enumerate(states)]
        for name, value in more.items():
            setattr(summary, name, value)
        return summary

    def test_chests_on_their_own(self):
        opened, none, odd, mimic = ("开了", ""), ("没有", ""), ("没看清", "认不出自己在哪"), ("宝箱怪", "跑开了")
        name = {"xysg": "新芽山谷", "fls": "弗利斯城邦"}
        self.assertEqual("捡宝箱结束：新芽山谷，用时 17 分钟，开了 7 个，10 处今天没有，2 处没看清，碰到 1 只宝箱怪（没理它）。",
                         self.chests(*[opened] * 7, *[none] * 10, *[odd] * 2, mimic, ("", "旁边没有路跑，没去")).headline(name))
        self.assertEqual("没捡完（你按了停止）：新芽山谷，用时 9 分钟，开了 5 个，还有 17 处没看。",
                         self.chests(*[opened] * 5, minutes=9, chest_left={"xysg": 17}).headline(name, "你按了停止"))
        self.assertEqual("没捡完（要花东西才能开）：新芽山谷，用时 17 分钟，开了 0 个，1 处没开成，还有 3 处没看。",
                         self.chests(("没开成", "要花东西才能开"), chest_left={"xysg": 3}, chest_shut="要花东西才能开").headline(name))
        near = ("没看清", "旁边有特殊奇波"), ("没看清", "旁边有特殊奇波。照今天的名额算，那里应该有一个")
        self.assertEqual("捡宝箱结束：新芽山谷，用时 17 分钟，开了 1 个，1 处没看清，2 处旁边有特殊奇波，没去开，还有 3 处没看。",
                         self.chests(opened, odd, *near, chest_left={"xysg": 3}).headline(name), "旁边有特殊奇波的单说，不混在没看清里")
        self.assertEqual("捡宝箱结束：新芽山谷，用时 17 分钟，开了 0 个，2 处旁边有特殊奇波，没去开。", self.chests(*near).headline(name))
        both = self.chests(opened, eggs=[("fls", NS(id=1, x=1., y=2.), "天使的蛋", "")])
        self.assertEqual("捡宝箱结束：新芽山谷、弗利斯城邦，用时 17 分钟，开了 1 个，顺便捡到 1 个蛋。", both.headline(name))
        rare = self.chests(opened, mimic, mimic, catches=[NS(how="caught"), NS(how="left")], chest_left={"xysg": 3})
        self.assertEqual("捡宝箱结束：新芽山谷，用时 17 分钟，开了 1 个，碰到 2 只宝箱怪，抓到 1 只特殊奇波，留给你 1 只特殊奇波，还有 3 处没看。", rare.headline(name), "去抓过的不说「没理它」")

    def test_chests_on_the_way(self):
        summary = self.chests(*[("开了", "")] * 7, eggs=[("xysg", NS(), "天使的蛋", "")] * 8, minutes=71)
        summary.maps["xysg"].segments["1"] = "到段尾"
        self.assertEqual("跑完了：新芽山谷，用时 71 分钟，1/1 段到了终点，这趟没发现特殊奇波，顺便开了 7 个宝箱，顺便捡到 8 个蛋。", summary.headline({"xysg": "新芽山谷"}))
        summary.chests += [("xysg", NS(id=1, x=1., y=2.), "没看清", why) for why in ("旁边有特殊奇波", "认不出自己在哪")]
        self.assertIn("，顺便开了 7 个宝箱，1 处宝箱旁边有特殊奇波，没去开，顺便捡到 8 个蛋。", summary.headline({}))
        summary.flown, summary.picking = True, "捡宝箱"
        self.assertIn("跑完了：", summary.headline({}, "中途停止了"))
        self.assertIn("捡宝箱半路停下了（中途停止了）", summary.headline({}, "中途停止了"))

    def test_a_map_only_picked_on_is_not_called_run(self):
        """只跑弗利斯，在新芽捡的时候看到一只：不能说新芽也跑完了。"""
        summary = self.chests(("开了", ""), minutes=71)
        summary.maps["fls"].segments["1"] = "到段尾"
        summary.maps["xysg"].sightings["a"] = (1, 2, "精确命中")
        self.assertEqual("跑完了：弗利斯城邦，用时 71 分钟，1/1 段到了终点，发现特殊奇波 1 只，顺便开了 1 个宝箱。去「地图」看位置。",
                         summary.headline({"xysg": "新芽山谷", "fls": "弗利斯城邦"}))

    def test_every_chest_has_a_line(self):
        summary = self.chests(("开了", ""), ("没有", ""), ("没看清", "旁边有特殊奇波"), ("宝箱怪", "跑开了"), ("", "旁边没有路跑，没去"))
        text = [line for line in summary.lines({}, {"xysg": "新芽山谷"}) if line.startswith("- 宝箱")]
        self.assertEqual(["- 宝箱 100900（新芽山谷 1, 2）：开了", "- 宝箱 100901（新芽山谷 1, 2）：今天没有", "- 宝箱 100902（新芽山谷 1, 2）：没去开，旁边有特殊奇波",
                          "- 宝箱 100903（新芽山谷 1, 2）：这里有一只宝箱怪，跑开了", "- 宝箱 100904（新芽山谷 1, 2）：旁边没有路跑，没去"], text)

    def test_home_shows_last_result_when_idle(self):
        from src.ui.HomeTab import view

        base = dict(window=True, located=True, region="xysg", risk=True, pending=False, paused=False)
        idle = view(**base, running=False, status="跑完了：新芽山谷，用时 20 分钟。")
        self.assertEqual(idle.headline, "上一趟的结果")
        self.assertIn("用时 20 分钟", idle.detail)
        self.assertEqual(view(**base, running=False, status="正在准备").headline, "准备好了")
