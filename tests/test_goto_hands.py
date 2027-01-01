"""去一个地方：直接飞还是先传送、没飞到再试一次、最后怎么说；路线来源接没接上。不碰游戏。"""
from pathlib import Path
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo import goto, run_index, tested
from src.kibo.game_launcher import LaunchPaused
from src.kibo.goto import Goal
from src.kibo.run_summary import FOUND, BackfillEnd, RunSummary
from src.tasks import KiboRouteTask as module, goto_hands
from src.tasks.KiboRouteTask import GOTO, KiboRouteTask

DOOR = NS(name="甲站", x=5000., y=5000., region="xysg", category="transfer", sub="transfer")
EDGE = NS(name="出口", x=1100., y=1000., region="xysg", category="transfer", sub="sceneBorderTransfer")


def fix(x=1000., y=1000., region="xysg", located=True, mounted=True):
    return NS(located=located, region=region, x=x, y=y, mounted=mounted, m_per_px=.2563, heading=90.)


def bare(**more):
    task = KiboRouteTask.__new__(KiboRouteTask)
    task.config = {"前进键": "w"}
    vars(task).update(_run_summary=RunSummary(), **more)
    for name in ("log_info", "info_set", "sleep", "_mark_teleport_ground", "_release_forward_hard"):
        setattr(task, name, Mock())
    return task


class TripTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(module, "_transfer_data", lambda *a: (NS(points=[DOOR, EDGE]),) * 2))
        self.walled = self.enterContext(patch("src.kibo.no_go.walled_off", return_value=False))
        self.enterContext(patch("src.kibo.no_go.zones", return_value=[]))
        self.legal = self.enterContext(patch("src.kibo.planner.flight_edge_check", return_value=lambda a, b: True))
        self.enterContext(patch.object(goto, "shut", lambda region, allowed=None: lambda x, y: self.shut(region, x, y)))
        self.enterContext(patch.object(goto, "_grounds", lambda region: self.grounds))
        self.shut, self.grounds = lambda region, x, y: "", []
        self.task, self.at, self.flown, self.forced, self.short = bare(), fix(), [], [], 0.

    def go(self, goal, *results):
        """results：每一程的结果，(到没到, 为什么) 或者要抛的。"""
        results = iter(results or [(True, "已到达")])

        def fly(region, point, label, direct):
            self.flown.append((region, point.x, label, direct, bool(vars(self.task).get("_backfill_blocked"))))
            self.forced.append(vars(self.task).pop("_backfill_relocate", False))
            got = next(results)
            if isinstance(got, BaseException):
                raise got
            if got[0]:
                self.at = fix(point.x - self.short / .2563, point.y, region)
            else:
                self.task._backfill_relocate = True           # 真的那边没飞成都会记这一笔（_backfill_point）
            return got
        why = goto_hands.run(self.task, goal, Mock(), lambda: self.at, fly)
        return why, self.task.went

    def test_near_is_flown_and_far_is_a_teleport_first(self):
        self.assertEqual(("", (True, "跑完了：到了甲站传送点（新芽山谷），停在那里。")), self.go(Goal("xysg", 5000., 5000., "甲站传送点")))
        self.at = fix()
        self.go(Goal("xysg", 1300., 1000., "新芽山谷坐标 1, 2"))
        self.assertEqual([("xysg", 5000., "去甲站传送点", False, False), ("xysg", 1300., "去新芽山谷坐标 1, 2", True, False)], self.flown)
        self.assertEqual("跑完了：到了新芽山谷坐标 1, 2，停在那里。", self.task.went[1])      # 名字里已经有图名，不说两遍
        self.at = fix(region="fls")                                       # 在另一张图：只能传送
        self.go(Goal("xysg", 1300., 1000., "菜鸡的刷新点"))
        self.assertFalse(self.flown[-1][3])

    def test_already_there_does_not_move(self):
        self.assertEqual("", self.go(Goal("xysg", 1035., 1000., "唤雷遗迹"))[0])
        self.assertEqual([], self.flown)
        self.assertIn("到了唤雷遗迹", self.task.went[1])

    def test_a_dozen_metres_off_is_not_there(self):
        """2026-12-31 实机 212616、212813：离要去的地方 11、14 米，一秒就说到了，人没动过。飞的那边十米以内就算到，所以这一小段要它停得近一点，飞完放回去。"""
        for x in (1044., 1055.):
            self.at, self.flown, seen, nav = fix(), [], [], NS(arrive_m=10.)

            def fly(region, point, label, direct, seen=seen, nav=nav):
                seen.append((point.x, direct, nav.arrive_m))
                self.at = fix(point.x - 4. / .2563)
                return True, "已到达"
            with self.subTest(x=x):
                self.assertEqual("", goto_hands.run(self.task, Goal("xysg", x, 1000., "唤雷遗迹"), nav, lambda: self.at, fly))
                self.assertEqual([(x, True, goto_hands.ARRIVE_M)], seen)
                self.assertEqual(10., nav.arrive_m)
        for fails in (LaunchPaused("坐骑饱腹不够"), None):                  # 飞坏了也放回去；远处去的照他设的半径
            nav, self.at, seen = NS(arrive_m=10.), fix(), []
            far = Mock(side_effect=lambda *_: seen.append(nav.arrive_m) or (True, "已到达"))
            if fails:
                with self.assertRaises(LaunchPaused):
                    goto_hands.run(self.task, Goal("xysg", 1055., 1000., "唤雷遗迹"), nav, lambda: self.at, Mock(side_effect=fails))
            else:
                goto_hands.run(self.task, Goal("xysg", 1300., 1000., "唤雷遗迹"), nav, lambda: self.at, far)
                self.assertEqual({10.}, set(seen))
            self.assertEqual(10., nav.arrive_m)

    def test_a_dozen_metres_that_are_blocked(self):
        """只差十来米、中间过不去的：停在原地说还差几米，不传送走再绕一大圈飞回来。离得远的照旧再试一次。"""
        self.assertEqual("路上有东西挡着，绕不过去", self.go(Goal("xysg", 1055., 1000., "唤雷遗迹"), (False, "补飞受阻"), (True, "已到达"))[0])
        self.assertEqual(1, len(self.flown))
        self.assertIn("停在离它约 14 米的地方", self.task.went[1])
        self.assertFalse(vars(self.task).get("_backfill_relocate"))
        self.at, self.flown, self.short = fix(), [], 12.                   # 飞的那边绕着打转够久了也说到了：还差十来米的照实说
        self.assertFalse(self.go(Goal("xysg", 1055., 1000., "唤雷遗迹"), (True, "已到达"), (True, "已到达"))[1][0])
        self.assertIn("停在离它约 12 米的地方", self.task.went[1])
        self.assertEqual(1, len(self.flown))
        self.at, self.flown, self.short = fix(), [], 0.
        self.go(Goal("xysg", 1065., 1000., "唤雷遗迹"), (False, "补飞受阻"), (True, "已到达"))
        self.assertEqual(2, len(self.flown))

    def test_a_second_try_forgets_where_it_got_stuck(self):
        self.task._backfill_blocked = [("xysg", (1300., 1000.))]
        self.assertEqual("", self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"), (False, "补飞受阻"), (True, "已到达"))[0])
        self.assertEqual(["去唤雷遗迹", "去唤雷遗迹，再试一次"], [row[2] for row in self.flown])
        self.assertEqual([False, False], [row[4] for row in self.flown])

    def test_not_getting_there_says_why_and_how_far(self):
        self.assertEqual("路上有东西挡着，绕不过去", self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"), *[(False, "补飞受阻")] * 2)[0])
        self.assertEqual((False, "没跑完（路上有东西挡着，绕不过去）：没到唤雷遗迹（新芽山谷），停在离它约 77 米的地方。"), self.task.went)
        self.task.log_info.assert_called_with(self.task.went[1], notify=True)
        self.assertEqual(("help", "other"), run_index.ending([self.task.went[1]]))
        self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"))
        self.assertEqual(("done", ""), run_index.ending([self.task.went[1]]))

    def test_the_words_of_catching_up_do_not_reach_the_user(self):
        for end, says in ((BackfillEnd("发现付费相关画面，结束补飞"), "没跑完（路上碰到付费画面，停下了）"), (BackfillEnd("连续五次传送失败，结束补飞"), "没跑完（没能传送过去）"),
                          (BackfillEnd("风险确认已取消，结束补飞"), "没跑完（你收回了键鼠风险那个勾）"), ((False, "冒险地图配准失败"), "没跑完（没能传送过去）"),
                          ((False, "加载后 25 秒未等到稳定的大世界技能栏"), "没跑完（没能传送过去）"), ((False, "三维脱困方向未在原侧绕回执中确认，已停止盲目绕行"), "没跑完（路上有东西挡着，绕不过去）"),
                          ((False, "无法确认当前位置，停止飞往航点"), "没跑完（认不出人在哪）"), ((False, "KeyError: 'x'"), "没跑完（中途出了岔子）"),
                          ((False, "边界或禁飞区限制"), "没跑完（那里飞不进去）")):
            self.at = fix()
            self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"), end, end)
            self.assertIn(says, self.task.went[1])
            self.assertNotIn("补飞", self.task.went[1])
        self.task._release_forward_hard.assert_not_called()

    def test_the_words_about_a_cave(self):
        from src.tasks import cave_hands
        for why, says in ((cave_hands.FELL, "从坐骑上掉下来了"), ("游戏更新过，洞里还没重新核对", "游戏更新过，这个洞软件要重新核对，先去不了"), ("高度对不上洞里的走廊", "认不准自己飞多高"),
                          ("坐骑没飞起来", "坐骑没飞起来"), ("在洞里没骑上坐骑", "没骑上坐骑"), (cave_hands.FOUGHT, "洞里的首领打起来了，先躲开了")):
            self.assertEqual(says, goto_hands._plain(why))

    def test_a_special_one_on_the_way_through_the_cave_stops_it(self):
        """洞里自己一步一步飞，每一眼也要查特殊奇波：设了「记录并停止」的当场停下。"""
        from src.tasks import cave_hands
        found = Mock(side_effect=BackfillEnd(FOUND))
        self.at = fix(1000., 4000.)

        def through(task, nav, state, cave, path, visit=None):
            visit(state())
            return ""
        with patch.object(cave_hands, "through", through), patch.object(cave_hands, "port_in", return_value=""):
            why = goto_hands.run(self.task, Goal("xysg", 1163.2, 3047.7, "小夜蝠的刷新点"), NS(exact_source=lambda region: NS(data=NS(version="35614636"))), lambda: self.at, Mock(), found)
        found.assert_called_once_with(self.at)
        self.assertEqual((goto_hands.FOUND_SAID, False), (why, self.task.went[0]))
        self.task._release_forward_hard.assert_called_once()

    def test_where_to_stop_is_chosen_when_it_leaves(self):
        """交代的时候还不知道会从哪边过去：先传送到东边的，就停在东边。说的也是真停的那一处。"""
        self.shut = lambda region, x, y: "首领的领地里" if (x - 4000.) ** 2 + (y - 5000.) ** 2 < (75 / .2563) ** 2 else ""
        self.grounds = [((4000., 5000.), 60.)]
        asked = Goal("xysg", 3680., 5000., "首领某某", "停在它的领地外面，离它 80 米", (4000., 5000.))      # 人在西边时挑的
        self.at = fix(500., 5000.)
        self.go(asked)
        [(_, x, _, direct, _)] = self.flown
        self.assertGreater(x, 4000.)
        self.assertFalse(direct)
        self.assertIn("停在它的领地外面，离它 80 米", self.task.went[1])
        self.at = fix(3000., 5000.)                                       # 近，照直飞：停在西边
        self.go(asked)
        self.assertLess(self.flown[-1][1], 4000.)
        self.assertTrue(self.flown[-1][3])

    def test_already_standing_there_in_town(self):
        """人就在城里那个地方：不替他换成单人模式，也不先传送走再飞回来。"""
        from src.tasks import city_hands
        self.at = fix(1055., 1000.)                                       # 城里照旧十五米以内就算在了
        with patch.object(goto_hands.no_go, "in_city", return_value=True), patch.object(city_hands, "solo", return_value="还是多人模式") as solo:
            self.go(Goal("xysg", 1000., 1000., "城里"))
            solo.assert_not_called()
            self.assertEqual([], self.flown)
            self.assertTrue(self.task.went[0])

    def boss(self, x, y=1000.):
        self.shut = lambda region, a, b: "首领的领地里" if (a - x) ** 2 + (b - y) ** 2 < (75 / .2563) ** 2 else ""
        self.grounds = [((x, y), 60.)]

    def test_what_was_chosen_is_what_is_done(self):
        """首领挡在中间，算出来先传送。可是人离那里比传送点近：不说死的话，飞的那边会改成「直接飞过去」，正好从首领头顶过。"""
        self.boss(1500.)
        self.go(goal := Goal("xysg", 2000., 1000., "对面"))
        self.assertEqual((False, True), (self.flown[0][3], self.forced[0]))
        # 真的飞的那边，看到这一笔就一定去传送
        self.task._transfer, self.task._backfill_relocate = Mock(side_effect=RuntimeError("看到这里就够了")), True
        for name in ("_coverage_break", "_reset_wall", "_verify_backfill_screen"):
            setattr(self.task, name, Mock())
        nav = NS(on_skip=None, flight=NS(target=60., height=0.), touch_probe=None)
        route = module.Route("去对面", "xysg", [module.Waypoint(goal.x, goal.y, mount=True)])
        self.assertFalse(KiboRouteTask._backfill_point(self.task, nav, route, lambda: fix(), Mock(), True, False)[0])
        self.assertTrue(self.task._transfer.call_args.kwargs["force"])

    def test_it_turns_aside_when_a_boss_stands_in_between(self):
        """只有真实地形用得上时才拐：没有的话，一串点飞的那边只飞头一个。"""
        self.boss(3000., 5000.)
        for ready in (True, False):
            points, self.at = [], fix(region="fls")
            with patch.object(KiboRouteTask, "_exact_ready", staticmethod(lambda nav, region: ready)), \
                    patch.object(module, "_transfer_data", lambda *a: (NS(points=[NS(**{**vars(DOOR), "x": 2000.})]),) * 2):
                goto_hands.run(self.task, Goal("xysg", 4000., 5000., "对面"), Mock(), lambda: self.at,
                               lambda region, point, label, direct: points.append((point, direct)) or (False, "补飞受阻"))
            point, direct = points[0]
            self.assertFalse(direct)
            self.assertIs(ready, isinstance(point, list))
            last = point[-1] if ready else point
            self.assertEqual((4000., 5000., True), (last.x, last.y, last.mount))
            if ready:
                self.assertEqual((2, True), (len(point), point[0].mount))
                self.assertGreater(abs(point[0].y - 5000.) * .2563, 60)

    def test_the_second_try_is_planned_again(self):
        """第一次照直飞，停的点挑在西边。没飞成，第二次要从东边的传送点过去：停的点也要换到东边。"""
        self.boss(2000., 5000.)
        self.at = fix(1200., 5000.)
        self.go(Goal("xysg", 2000., 5000., "首领某某"), (False, "补飞受阻"), (True, "已到达"))
        self.assertEqual([(True, False), (False, True)], [(row[3], forced) for row, forced in zip(self.flown, self.forced)])
        self.assertLess(self.flown[0][1], 2000.)
        self.assertGreater(self.flown[1][1], 2000.)

    def test_a_helper_that_broke_on_the_way_costs_no_try(self):
        """照直飞到一半助手断了，接上以后要从传送点过去：停的点也要换到那一侧，不能照原样再飞一遍，那样会从首领头顶过。这一次也不算用掉。"""
        self.boss(2000., 5000.)
        self.at, broke = fix(1200., 5000.), iter((True, False))
        with patch.object(KiboRouteTask, "_helpers_back", lambda task, ask=False: next(broke, False)):
            self.go(Goal("xysg", 2000., 5000., "首领某某"), (False, "输入助手没有回话"), (False, "补飞受阻"), (True, "已到达"))
        self.assertEqual([(True, False), (False, True), (False, True)], [(row[3], forced) for row, forced in zip(self.flown, self.forced)])
        self.assertEqual(["去首领某某", "去首领某某", "去首领某某，再试一次"], [row[2] for row in self.flown])
        self.assertLess(self.flown[0][1], 2000.)
        self.assertGreater(self.flown[1][1], 2000.)
        source = Path(module.__file__).read_text(encoding="utf-8")                  # 接上以后重不重来由它自己定，外面那一层不能先照原样重飞一遍
        self.assertIn("fly(region, point, label, True, direct, mend=False)", source)

    def test_a_helper_that_broke_once_does_not_excuse_the_next_failures(self):
        """助手断过一次，早就接上了。后面两次真没飞成的不能还算在它头上，又往同一个地方飞第四遍。"""
        def back(task, ask=False):
            if len(self.flown) == 1 and "_helper_back_at" not in vars(task):
                task._helper_back_at = time.monotonic()                             # 真的那边接上以后会记下这个时刻，两分钟里都认
                return True
            return False
        with patch.object(KiboRouteTask, "_helpers_back", back):
            self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"), *[(False, "补飞受阻")] * 9)
        self.assertEqual(["去唤雷遗迹", "去唤雷遗迹", "去唤雷遗迹，再试一次"], [row[2] for row in self.flown])

    def test_what_the_last_trip_left_behind_does_not_count(self):
        self.task._backfill_relocate = True
        self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"))
        self.assertEqual((True, False), (self.flown[0][3], self.forced[0]))

    def test_beside_a_boss_means_outside_its_ground(self):
        """停的点只比领地多留十几米，飞的那边说「到了」时可能差二三十米：飘进领地里的不算到，再飞一次。"""
        self.boss(2000., 5000.)
        self.at, self.short = fix(1200., 5000.), -25.                       # 停过了头，朝着首领那一边
        self.go(Goal("xysg", 2000., 5000., "首领某某"), (True, "已到达"), (True, "已到达"))
        self.assertEqual(2, len(self.flown))
        self.assertFalse(self.task.went[0])

    def test_how_far_off_is_measured_to_the_place_itself(self):
        """停的点离首领 80 米。没到时说的「离它」，是离首领，不是离那个点。"""
        self.boss(2000., 5000.)
        self.at = fix(1200., 5000.)
        self.go(Goal("xysg", 2000., 5000., "首领某某"), *[(False, "补飞受阻")] * 2)
        self.assertIn(f"离它约 {800 * .2563:.0f} 米", self.task.went[1])

    def test_waiting_for_somebody_does_not_ask_where_it_is_again(self):
        """助手断了等不回来：这时再问一次人在哪，又要从头等三分钟，还会再抛一次，最后什么都没说。"""
        gone, seen = LaunchPaused("后台桌面的助手断了，等了 3 分钟没接上"), []

        def state():
            seen.append(1)
            if len(seen) > limit:
                raise gone
            return self.at
        for limit in (0, 1, 99):                                            # 一开始就断着、飞到一半断、飞完那一眼正好断
            seen.clear()
            self.task.went = None
            with self.assertRaises(LaunchPaused):
                goto_hands.run(self.task, Goal("xysg", 1300., 1000., "唤雷遗迹"), Mock(), state, Mock(side_effect=gone if limit == 99 else [(True, "已到达")]))
            self.assertEqual((False, "没跑完（后台桌面的助手断了，等了 3 分钟没接上）：没到唤雷遗迹（新芽山谷）。"), self.task.went)
            self.assertLessEqual(len(seen), limit + 1)

    def test_on_foot_all_the_way(self):
        """没召出坐骑、走着去的，会卡在水边、崖下。说「路上有东西挡着」，他不知道要改设置（玩家 2026-12-25）。"""
        said = tested.stop_mount(None, None).rstrip("。")
        for why, never, rode, mounted, tells in (("补飞受阻", 1, False, False, True), ("没到", 2, False, False, True), ("补飞受阻", 0, False, False, False), ("补飞受阻", 1, True, False, False),
                                                 ("补飞受阻", 1, False, True, False), ("在空气墙围住的地方里，飞不进去", 1, False, False, False)):
            with self.subTest(why=why, never=never, rode=rode, mounted=mounted):
                self.at = fix(mounted=mounted)
                vars(self.task).update(_no_mount=never, _rode=rode)
                self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"), *[(False, why)] * 2)
                self.assertEqual(tells, self.task.went[1].startswith(f"没跑完（{said}）："), self.task.went[1])
                self.assertEqual(tells, ("游戏准备", f"{said}。") in [call.args for call in self.task.info_set.call_args_list], "首页要整句的，才摆得出步骤")
                self.task.info_set.reset_mock()

    def test_the_flight_and_the_choice_go_by_the_same_rules(self):
        """有真实地形的不看老的障碍图，没有的要看，不然刚出发就说飞不进去。"""
        for ready in (True, False):
            with patch.object(KiboRouteTask, "_exact_ready", staticmethod(lambda nav, region: ready)):
                self.at = fix()
                self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"))
            self.assertEqual(not ready, self.legal.call_args.kwargs["rocks"])

    def test_said_to_be_there_but_still_a_long_way_off(self):
        """飞的那边给扫图放宽过：绕着打转 20 秒、离 80 米以内也算到了。这里要真的到了才说到了。"""
        self.short = 60.
        self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"), (True, "已到达"), (True, "已到达"))
        self.assertEqual(2, len(self.flown))
        self.assertEqual((False, "没跑完（没能停到跟前）：没到唤雷遗迹（新芽山谷），停在离它约 60 米的地方。"), self.task.went)
        self.at, self.short = fix(), 20.
        self.assertEqual("", self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"))[0])

    def test_stopped_by_the_user_says_nothing_about_parts(self):
        """叫停抛的是框架自己的异常。路上看到过特殊奇波的话，收尾会按跑图说「0/0 段到了终点」。"""
        class Stopped(Exception):
            pass
        self.task._run_summary.maps["xysg"].sightings["甲"] = 1
        with self.assertRaises(Stopped):
            self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"), Stopped())
        self.assertFalse(self.task._run_summary.maps)

    def test_a_find_on_the_way_stops_beside_it(self):
        self.task._run_summary.maps["xysg"].sightings["甲"] = 1
        self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"), BackfillEnd(FOUND))
        self.task._release_forward_hard.assert_called_once()
        self.assertIn("路上看到了特殊奇波，照你的设置停在它旁边", self.task.went[1])
        self.assertIn("特殊奇波 1 只", self.task.went[1])
        self.assertFalse(self.task._run_summary.maps)                     # 不清掉的话，收尾还会再说一句「没跑完，0/0 段」

    def test_waiting_for_the_user_is_told_and_passed_on(self):
        """游戏在后台桌面里，用户在忙别的：助手等不回来、回不到大世界的，那边只写日志，这里要弹出来。"""
        with self.assertRaises(LaunchPaused):
            self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"), LaunchPaused("坐骑饱腹不够"))
        self.assertFalse(self.task.went[0])
        self.task.log_info.assert_called_with(self.task.went[1], notify=True)

    def test_sets_off_knowing_where_it_stands(self):
        seen = iter([fix(mounted=None), fix(located=False), foot := fix(mounted=False), *[fix(1300.)] * 3])
        goto_hands.run(self.task, Goal("xysg", 1300., 1000., "唤雷遗迹"), Mock(), lambda: next(seen), lambda *a: (True, ""))
        self.task._mark_teleport_ground.assert_called_once_with(foot)
        for pending, walled, away in ((False, False, False), (True, False, True), (False, True, True)):
            self.task._backfill_relocate, self.task._transfer_pending, self.walled.return_value, self.at = False, pending, walled, fix()
            self.go(Goal("xysg", 1300., 1000., "唤雷遗迹"))
            self.assertIs(away, self.forced[-1], (pending, walled))
            self.assertIs(not away, self.flown[-1][3], "要先传送走的，停在哪也照传送过去的那一侧挑")

    def test_says_where_it_really_stopped(self):
        self.shut = lambda region, x, y: "首领的领地里" if (x - 1300.) ** 2 + (y - 1000.) ** 2 < (75 / goto.METERS_PER_PIXEL["fls"]) ** 2 else ""
        self.go(Goal("fls", 1300., 1000., "首领柯瑞夏"))
        self.assertEqual("跑完了：到了首领柯瑞夏（弗利斯城邦），停在它的领地外面，离它 80 米。", self.task.went[1])


class StartTests(unittest.TestCase):
    def start(self, order):
        task = bare(went="上一趟的")
        task.config["路线来源"] = GOTO
        for name in ("_migrate_defaults", "_default_route_source", "_start_child"):
            setattr(task, name, Mock())
        task._restore_game = Mock(side_effect=InterruptedError)
        with patch("src.kibo.map_service.uses_child_session", return_value=True), patch.object(goto, "read_order", side_effect=[order]):
            try:
                task._run_route()
            except InterruptedError:
                return task, "开游戏去了"
        return task, task.log_info.call_args.args[0]

    def test_needs_to_know_where_before_it_opens_the_game(self):
        task, said = self.start(ValueError("还没说要去哪。"))
        self.assertEqual("没有出发。还没说要去哪。", said)
        task._restore_game.assert_not_called()
        self.assertIsNone(task.went)
        self.assertEqual("开游戏去了", self.start(Goal("xysg", 1., 2., "那里"))[1])

    def test_is_a_route_source_the_user_can_pick(self):
        self.assertEqual("去一个地方", GOTO)
        source = Path(module.__file__).read_text(encoding="utf-8")
        options = source.split('"路线来源": {"type": "drop_down", "options": [')[1].split("]")[0]
        self.assertIn("GOTO", options)


if __name__ == "__main__":
    unittest.main()
