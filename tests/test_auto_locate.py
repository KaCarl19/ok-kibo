import types
import unittest
import unittest.mock

from src.kibo.map_service import MapService


class EnsureRunningTests(unittest.TestCase):
    def tearDown(self):
        MapService.ui_start = None
        MapService._instance = None

    def test_requests_ui_start_and_waits(self):
        MapService._instance = None
        calls = []

        def ui_start():
            calls.append(1)
            MapService.instance().worker = object()

        MapService.ui_start = ui_start
        self.assertIs(MapService.ensure_running(sleep=lambda s: None), MapService.instance())
        self.assertEqual(calls, [1])
        MapService.ensure_running(sleep=lambda s: None)
        self.assertEqual(calls, [1])  # 已经在跑就不再请求

    def test_without_ui_returns_none(self):
        MapService._instance = None
        self.assertIsNone(MapService.ensure_running(timeout=0, sleep=lambda s: None))


class EnsureLocatedTests(unittest.TestCase):
    def make(self, fixes):
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        log, keys = [], []
        task.log_info = lambda msg, **kw: log.append(msg)
        task.sleep = lambda s: None
        task._require_front = lambda: None
        task.send_key = lambda k, **kw: keys.append(k)
        task._close_map_ui = lambda: keys.append("close")
        task.config = {"前进键": "w"}
        task._tap = lambda k, seconds: keys.append(f"tap {k}")
        seq = iter(fixes)
        state = lambda: types.SimpleNamespace(located=next(seq, fixes[-1]))
        return task, state, log, keys

    def test_already_located(self):
        task, state, log, keys = self.make([True])
        self.assertIs(task._ensure_located(state), True)
        self.assertEqual((log, keys), ([], []))

    def test_opens_map_once_then_succeeds(self):
        task, state, log, keys = self.make([False] * 4 + [True, False])
        task._ensure_located(state, first_wait=0, retry_wait=0)
        self.assertEqual(keys, ["m", "close"])
        self.assertEqual(log[-1], "已定位")

    def test_gives_clear_error(self):
        task, state, log, keys = self.make([False])
        with self.assertRaises(ValueError):
            task._ensure_located(state, first_wait=0, retry_wait=0)
        self.assertEqual(keys, ["m", "close", "tap w", "tap w", "tap w"])

    def test_optional_returns_false_instead_of_error(self):
        task, state, log, keys = self.make([False])
        self.assertFalse(task._ensure_located(state, first_wait=0, retry_wait=0, required=False))
        self.assertEqual(log[-1], "小地图认不出当前位置，改为打开地图直接传送到起点")

    def test_another_map_is_open_goes_straight_to_the_teleport(self):
        """2026-12-22 实跑：人卡在新芽，要飞弗利斯。原来在原地挪三次、白等一分多钟才去传送。"""
        task, state, log, keys = self.make([False])
        task._map_region = lambda: "xysg"
        self.assertFalse(task._ensure_located(state, first_wait=0, retry_wait=0, required=False, going_to="fls"))
        self.assertEqual(keys, ["m", "close"])
        self.assertEqual(task._cross_target, "fls")
        self.assertIn("新芽山谷", log[-1])

    def test_a_map_the_software_does_not_have(self):
        """1.1 版多了镜花洲：认得出不是要去的那张就行，不能因为没有它的名字报错。"""
        from src.tasks import KiboRouteTask as module
        task, state, log, keys = self.make([False])
        text = ["镜花洲"]
        task.ocr = lambda *_: [types.SimpleNamespace(name=text[0])]
        self.assertFalse(task._ensure_located(state, first_wait=0, retry_wait=0, required=False, going_to="fls"))
        self.assertEqual((["m", "close"], "fls"), (keys, task._cross_target))
        self.assertIn("别的地图", log[-1])
        for text[0], want in (("壬阳关", module.ELSEWHERE), ("新芽山谷", "xysg"), ("弗利斯城邦 镜花洲", "fls"), ("看不清", None)):
            self.assertEqual(want, task._map_region(), text[0])
        with unittest.mock.patch.dict(module.REGION_NAMES, jhz="镜花洲"):            # 以后加进来了，就是它自己
            text[0] = "镜花洲"
            self.assertEqual("jhz", task._map_region())

    def test_a_map_that_opens_slowly_is_read_and_shut(self):
        """按了 M 过两三秒地图才出来：还没出来就去关，会一下不按就走，地图随后打开，一直盖着小地图。"""
        for late in (.5, 2.5, 3.5):
            task, state, log, keys = self.make([False])
            now, begun, shut = [0.], [], []
            del task._close_map_ui                      # 用真的那个关

            def press(key, **_):
                keys.append(key)
                (begun if key == "m" else shut).append(now[0])

            def shown(frame=None):
                return bool(begun) and not shut and now[0] >= begun[0] + late - .01
            task.sleep, task.send_key = lambda seconds: now.__setitem__(0, now[0] + seconds), press
            task.next_frame, task._map_title_visible, task._panel_visible = object, shown, lambda frame: False
            task.ocr = lambda *zone, **_: [types.SimpleNamespace(name="新芽山谷")] if shown() and zone[0] == .35 else []
            with self.subTest(late):
                self.assertFalse(task._ensure_located(state, first_wait=0, retry_wait=0, required=False, going_to="fls"))
                self.assertEqual((["m", "esc"], "fls"), (keys, task._cross_target))
                self.assertIn("新芽山谷", log[-1])
                if late < 1:
                    self.assertAlmostEqual(1.5, shut[0] - begun[0], msg="开得快的不比以前慢")

    def test_right_map_but_unreadable_spot_teleports_without_wandering(self):
        for shown in ("fls", None):
            task, state, log, keys = self.make([False])
            task._map_region = lambda shown=shown: shown
            self.assertFalse(task._ensure_located(state, first_wait=0, retry_wait=0, required=False, going_to="fls"))
            self.assertEqual(keys, ["m", "close"])
            self.assertIsNone(vars(task).get("_cross_target"))
            self.assertEqual(log[-1], "小地图认不出当前位置，改为打开地图直接传送到起点")

    def timed(self, located=lambda now: False, status=lambda now: "定位中", shown=None, **more):
        """时间照等的动作走。located、status：第几秒认不认得出、定位线程在做什么。返回 (认出来没有, 第几秒开的地图，没开是 None)。"""
        task, _state, self.log, keys = self.make([False])
        now, opened = [0.], []
        task.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
        task.send_key = lambda key, **kw: opened.append(now[0]) if key == "m" else None
        task._map_region = lambda: shown
        task._route_locator = type("Locator", (), {"status": property(lambda one: status(now[0]))})()
        self.task, self.now = task, now
        found = task._ensure_located(lambda: types.SimpleNamespace(located=located(now[0])), required=False, **more)
        return found, opened[0] if opened else None

    def test_slow_but_there(self):
        """12-23 起 48 次：认得出来的最久 13.2 秒，再等下去一次都没成过。"""
        self.assertEqual((True, None), self.timed(lambda now: now >= 13))

    def test_nothing_after_sixteen_seconds(self):
        found, opened = self.timed()
        self.assertFalse(found)
        self.assertTrue(16 <= opened <= 18, opened)

    def test_somewhere_else_goes_to_the_teleport_sooner(self):
        found, opened = self.timed(going_to="fls", shown="xysg")
        self.assertFalse(found)
        self.assertTrue(10 <= opened <= 12, opened)
        self.assertEqual("fls", self.task._cross_target)
        self.assertLess(self.now[0], 15)

    def test_the_map_is_still_loading(self):
        """慢电脑头一次读地图要很久：从读好那一刻起重新数，不提前打断。"""
        for more in ({}, dict(going_to="fls")):
            with self.subTest(more):
                self.assertEqual((True, None), self.timed(lambda now: now >= 26, lambda now: "正在加载地图" if now < 19 else "定位中", **more))

    def test_the_locator_was_restarted_half_way(self):
        """2026-12-25 000643：第 8 秒没有新画面，定位线程重开，又读一遍地图，第 12 秒认出来。"""
        self.assertEqual((True, None), self.timed(lambda now: now >= 13, lambda now: "正在加载地图" if 9 <= now < 12 else "定位中", going_to="fls"))

    def test_loading_that_never_ends(self):
        found, opened = self.timed(status=lambda now: "正在加载地图", going_to="fls")
        self.assertFalse(found)
        self.assertLess(opened, 45)

    def test_last_known_region_from_recordings(self):
        import json, tempfile
        from pathlib import Path
        from src.tasks.KiboRouteTask import KiboRouteTask
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, rows in (("zzz_backup", [{"located": True, "region": "fls"}]),
                               ("20261209_1", [{"located": True, "region": "xysg"}, {"event": "x"},
                                               {"located": False, "region": None}])):
                (root / name).mkdir()
                (root / name / "log.jsonl").write_text(
                    "\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            import os
            os.utime(root / "zzz_backup" / "log.jsonl", (100, 100))
            self.assertEqual(KiboRouteTask._last_known_region(root), "xysg")
            self.assertIsNone(KiboRouteTask._last_known_region(root / "missing"))

    def test_moves_away_from_unreadable_spot(self):
        # 开关地图后还认不出：往前走一次后定位成功
        task, state, log, keys = self.make([False] * 5 + [True])
        task._ensure_located(state, first_wait=0, retry_wait=0)
        self.assertEqual(keys, ["m", "close", "tap w"])
        self.assertEqual(log[-1], "已定位")


if __name__ == "__main__":
    unittest.main()


class StuckEscapeTests(unittest.TestCase):
    def test_teleports_and_resumes_after_stuck(self):
        from src.kibo.route import Route, Stuck, Waypoint
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        log, teleports, walked, shown = [], [], [], []
        task.log_info = lambda msg, **kw: log.append(msg)
        task._hold_forward = lambda down: None
        task._mount = lambda: True
        task._state = lambda: types.SimpleNamespace(mounted=True)
        task._teleport_to_start = lambda route, state, force=False: teleports.append((len(route.waypoints), force)) or True
        route = Route("r", "fls", [Waypoint(i, i) for i in range(5)])

        class Nav:
            calls = 0

            def walk(self, route, laps, visit, progress, teleported):
                Nav.calls += 1
                walked.append(len(route.waypoints))
                progress(0, 0)
                if Nav.calls == 1:
                    raise Stuck(2)

        task._walk(Nav(), route, 1, None, lambda lap, i: shown.append(i), False)
        self.assertEqual(walked, [5, 4])
        self.assertEqual(teleports, [(4, True)])
        self.assertEqual(shown, [0, 1])  # 进度编号接着原路线

    def test_gives_up_segment_that_never_gets_anywhere(self):
        """一直被困、一个点都没走过：以前二十个点每个传送两回，全磨完才换段。现在连着 6 次就换。"""
        from src.kibo.route import Route, Stuck, Waypoint
        from src.tasks.KiboRouteTask import STUCK_IN_ROW, KiboRouteTask, NoHeadway
        task = KiboRouteTask.__new__(KiboRouteTask)
        log = []
        task.log_info = lambda msg, **kw: log.append(msg)
        task._hold_forward = lambda down: None
        task._mount = lambda: True
        task._state = lambda: types.SimpleNamespace(mounted=True)
        task._teleport_to_start = lambda route, state, force=False: True
        route = Route("r", "fls", [Waypoint(i, i) for i in range(20)])

        class Nav:
            def walk(self, route, laps, visit, progress, teleported):
                raise Stuck(1)

        with self.assertRaises(NoHeadway):
            task._walk(Nav(), route, 1, None, lambda lap, i: None, False)
        self.assertEqual(STUCK_IN_ROW - 1, sum("被地形困住：传送脱困" in line for line in log))


class BreakOffTests(unittest.TestCase):
    """整图路上看准了特殊奇波：断开去抓，办完从断的那个点接着飞（route_catch.Spotted）。"""

    def walk(self, *stops, clear=True, mounted=True, mount=True, segment="第 1 段", source="planned", laps=1, approach=None, points=5, start=0, at=(0., 0.), actions=()):
        """stops 是一趟一趟飞到第几个点时出什么事：("看到", 1)、("卡住", 1)；没有的就飞到头。at 是抓完站在哪；approach 填 "真的" 就照真的看连线。"""
        from src.kibo.route import Route, Stuck, Waypoint
        from src.tasks.KiboRouteTask import KiboRouteTask
        from src.tasks.route_catch import AGAIN_M, Spotted
        task, stops = KiboRouteTask.__new__(KiboRouteTask), list(stops)
        self.task, self.log, self.walked, self.shown, self.free, self.jumps, self.order, self.how = task, [], [], [], [], [], [], []
        self.fix = types.SimpleNamespace(mounted=mounted, located=True, region="fls", x=at[0], y=at[1], m_per_px=1.)
        said = lambda name, result=None: lambda *args, **more: self.order.append(name) or result
        task.log_info = lambda message, **more: self.log.append(message)
        task._hold_forward = lambda down: self.order.append("松开前进") if not down else None
        task._state = lambda: self.fix
        task._camera_leveled, task._level_camera, task.sleep = True, said("放平"), lambda seconds: None

        def up():
            self.order.append("上坐骑")
            self.fix.mounted = mount
            return mount
        task._mount = up
        if approach != "真的":
            task._check_approach = approach or said("看连线")
        task._learn_replay_stuck = lambda origin: self.fail("不是卡住的，不许记成卡点")
        task._note_skip, task._record_gap = (lambda label, reason: self.order.append(("跳过", label))), lambda index, reason: self.order.append(("漏", index))
        task._transfer = lambda route, state, force=False: self.jumps.append([p.x for p in route.waypoints]) or setattr(self.fix, "mounted", True) or True
        catch = clear if callable(clear) else lambda: clear
        task._catcher = catcher = types.SimpleNamespace(free=False, clear=lambda near=None: self.order.append(("去抓", near, catcher.free, task._in_navigation)) or catch())
        test = self

        class Nav:
            initial_denial, last_route_position = True, None

            def walk(self, route, laps, visit, progress, teleported):
                test.walked.append(([p.x for p in route.waypoints], teleported, self.owner_segment_offset))
                test.free.append(catcher.free)
                test.how.append((route.actions, route.replay))
                what, at = stops.pop(0) if stops else ("到头", len(route.waypoints) - 1)
                for index in range(at + 1):
                    progress(0, index)
                if what == "看到":
                    raise Spotted("看准了一只")
                if what == "卡住":
                    raise Stuck(at + 1)
        self.nav = Nav()
        task._walk(self.nav, Route("r", "fls", [Waypoint(i, i) for i in range(points)], source=source, actions=list(actions)), laps, None, lambda lap, i: self.shown.append(i), False, segment=segment, start_index=start)
        self.assertEqual((False, False, 0), (catcher.free, task._in_navigation, self.nav.owner_segment_offset))
        self.assertEqual("", task.catching)
        return AGAIN_M

    def test_goes_on_from_the_point_it_broke_off_at(self):
        near = self.walk(("看到", 2), mounted=True)
        self.assertEqual([([0, 1, 2, 3, 4], False, 0), ([2, 3, 4], True, 2)], self.walked)
        self.assertEqual([0, 1, 2, 2, 3, 4], self.shown, "编号接着原路线")
        self.assertEqual(["松开前进", ("去抓", near, False, False), "看连线"], self.order, "先松开前进，再去抓；抓的时候不算在飞")
        self.assertEqual(([True, True], []), (self.free, self.jumps))
        self.assertIn("从第 3 点接着飞", self.log)

    def test_numbers_of_a_slice(self):
        """从半截开始飞的那一段，断两次也对得上。"""
        self.walk(("看到", 1), ("看到", 1), start=10)
        self.assertEqual([([0, 1, 2, 3, 4], False, 10), ([1, 2, 3, 4], True, 11), ([2, 3, 4], True, 12)], self.walked)
        self.assertEqual([10, 11, 11, 12, 12, 13, 14], self.shown)

    def test_mounts_up_before_moving(self):
        self.walk(("看到", 1), mounted=False)
        self.assertEqual(["松开前进", "上坐骑", "看连线"], [step for step in self.order if not isinstance(step, tuple)])
        self.assertIs(False, self.nav.initial_denial)
        self.assertEqual([], self.jumps)

    def test_lowers_the_view_before_going_on(self):
        """落地、瞄准都转过镜头。「连续跳跃」召出坐骑不会自己放平，就这么接着飞是仰着、歪着的。"""
        def aimed():
            self.task._camera_leveled = False
            return True
        for mounted in (False, True):
            with self.subTest(mounted=mounted):
                self.walk(("看到", 1), mounted=mounted, clear=aimed)
                self.assertEqual(["放平", "看连线"], [step for step in self.order if step in ("放平", "看连线")])

    def test_cannot_go_on_from_here(self):
        """停在半路、上不去坐骑、连线穿过不许飞的地方：传送到那个点附近接着跑。没骑上绝不往前走，不记成卡点，也不跳过那个点。"""
        def blocked(*args, **more):
            raise RuntimeError("当前位置到第 1 个航点之间存在障碍，停止直飞")
        for more in (dict(clear=False), dict(mounted=False, mount=False), dict(approach=blocked)):
            with self.subTest(more):
                self.walk(("看到", 2), **more)
                self.assertEqual([[2, 3, 4]], self.jumps)
                self.assertEqual([[0, 1, 2, 3, 4], [2, 3, 4]], [points for points, *_ in self.walked])
                self.assertEqual([], [step for step in self.order if step[0] in ("跳过", "漏")])

    def line(self, allowed=lambda a, b: True, rocks=lambda a, b: True, bosses=()):
        """连线让不让飞、老障碍图拦不拦、首领在哪（底图上在哪, 半径几米）。"""
        from unittest.mock import patch
        from src.kibo import goto, planner
        self.enterContext(patch.object(planner, "flight_edge_check", lambda region, scale, rocks=True, _rocks=rocks: lambda a, b: allowed(a, b) and (not rocks or _rocks(a, b))))
        self.enterContext(patch.object(planner, "grid_detour", lambda *args, **more: None))
        self.enterContext(patch.object(goto, "_grounds", lambda region: bosses))
        self.enterContext(patch.dict(goto.METERS_PER_PIXEL, fls=1.))
        self.enterContext(patch.object(goto, "shut", lambda region, allowed=None: lambda x, y: ""))

    def test_a_recorded_route_does_not_cross_a_town_either(self):
        """带着录制按键的路线：人已经不在他那条线上了，回去的直线穿过不许飞的地方一样要传送，不能说一句「照飞」就过去。"""
        self.line(allowed=lambda a, b: a == b)
        self.walk(("看到", 2), approach="真的", at=(90., 0.), actions=[dict(t=0.)])
        self.assertEqual([[2, 3, 4]], self.jumps)
        self.assertFalse([line for line in self.log if "照飞" in line], self.log)

    def test_the_old_obstacle_map_does_not_stop_it(self):
        """去抓的图都有真实地形，山石归它管：只有照地图颜色认的老障碍图拦着的，接着飞，不用白白传送一次。"""
        self.line(rocks=lambda a, b: False)
        self.walk(("看到", 2), approach="真的", at=(90., 0.))
        self.assertEqual([], self.jumps)
        self.assertIsNot(True, vars(self.task).get("_by_terrain"), "用完还原")

    def test_a_boss_between_here_and_the_route(self):
        """正经航线绕开了首领，抓完飞回去的这条直线没有：先拐一下；拐不开就传送。"""
        from src.kibo import goto
        boss = (48., 1.), 20.
        self.line(bosses=[boss])
        self.walk(("看到", 2), approach="真的", at=(96., 0.), actions=[dict(t=0.)])
        self.assertEqual([], self.jumps)
        (bends, *_), = self.walked[1:-1]
        self.assertEqual(1, len(bends))
        self.assertEqual([[0, 1, 2, 3, 4], bends, [2, 3, 4]], [points for points, *_ in self.walked])
        self.assertNotEqual(2, bends[0])
        self.assertEqual([([dict(t=0.)], False), ([], True), ([dict(t=0.)], False)], self.how, "拐弯的那几点上没有录过的升降：按真实地形飞，不放录的")
        self.line(bosses=[boss], allowed=lambda a, b: abs(a[1]) < 9. and abs(b[1]) < 9.)
        self.walk(("看到", 2), approach="真的", at=(96., 0.))
        self.assertEqual([[2, 3, 4]], self.jumps, "两边都是墙")
        self.assertEqual(2, len(self.walked))
        self.assertTrue(goto._crossed([boss], 1., (96., 0.), (2., 2.)))

    def test_the_way_round_a_town_does_not_cross_a_boss(self):
        """绕开禁飞区的那几个折点，也不能从首领头顶过。"""
        from unittest.mock import patch
        from src.kibo import planner
        self.line(bosses=[((48., 40.), 20.)], allowed=lambda a, b: a == b)
        with patch.object(planner, "grid_detour", lambda *args, **more: [(48., 40.)]):
            self.walk(("看到", 2), approach="真的", at=(96., 0.))
        self.assertEqual(([[2, 3, 4]], 2), (self.jumps, len(self.walked)))

    def test_two_of_them_at_the_same_point(self):
        """同一个点上断开过两次、都接不上：都是传送过去接着飞，不能当成在这里连着卡了两回，把点跳过去。"""
        self.walk(("看到", 2), ("看到", 0), clear=False)
        self.assertEqual([[2, 3, 4], [2, 3, 4]], self.jumps)
        self.assertEqual([], [step for step in self.order if step[0] in ("跳过", "漏")])
        self.walk(("看到", 2), ("卡住", 0), clear=False)
        self.assertEqual([("跳过", "第 1 段第 3 点")], [step for step in self.order if step[0] == "跳过"], "传送过去了还是卡在那里的，照旧跳过")

    def test_only_on_the_real_route(self):
        """绕路进场、剩余航点改传送（没有段名）、画的线、转圈跑的：都不断开。"""
        for more in (dict(segment=None), dict(source="drawn"), dict(laps=2)):
            with self.subTest(more):
                self.walk(**more)
                self.assertEqual([False], self.free)

    def test_a_run_that_does_not_catch_is_untouched(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.assertIsNone(KiboRouteTask._catcher)

    def test_stop_goes_straight_out(self):
        from src.kibo.game_launcher import LaunchPaused

        def stop():
            raise LaunchPaused("跑图已停止或授权已撤销")
        with self.assertRaises(LaunchPaused):
            self.walk(("看到", 1), clear=stop)
        self.assertEqual((False, False, 0, 1), (self.task._catcher.free, self.task._in_navigation, self.nav.owner_segment_offset, len(self.walked)))


class StaleFixTests(unittest.TestCase):
    def test_same_source_frame_keeps_stamp_between_queries(self):
        import time
        from src.kibo import map_service as ms
        service = ms.MapService(marks=types.SimpleNamespace(version=0, ensure_day=lambda: None))
        fix = types.SimpleNamespace(region="fls", x=1, y=2, score=.9)
        captured = time.time() - .1
        for _ in range(2):
            service._apply("frame", (service.generation, fix, "已定位", 0, 8, 90., captured, False))
            self.assertEqual(service.state().fix_at, captured)
        service._apply("frame", (service.generation, None, "定位中", 0, 8, None))
        self.assertIsNone(service.state().fix_at)

    def test_what_the_log_says_about_locating(self):
        """停着不动时，定位线程死了和小地图认不出，日志里要分得开。人在哪不写。"""
        import threading
        from src.kibo import map_service as ms
        service = ms.MapService(marks=types.SimpleNamespace(version=0, ensure_day=lambda: None))
        self.assertIn("还没认出过位置", service.locator_facts())
        service._apply("frame", (0, types.SimpleNamespace(region="fls", x=4321, y=2, score=.9), "已定位", 0, 8, 90.0))
        service.worker = types.SimpleNamespace(thread=threading.Thread(target=lambda: None))
        facts = service.locator_facts()
        for part in ("「已定位」", "秒前认出过位置", "0.90 分", "秒前看过画面", "定位线程没了"):
            self.assertIn(part, facts)
        self.assertNotIn("4321", facts)
        service.worker.thread = threading.current_thread()
        self.assertIn("定位线程在跑", service.locator_facts())

    def test_the_last_sure_place(self):
        """刚丢了位置：几秒里还拿得到最后认准的那一处，朝向不给、也不算已定位。临时认的、太久的、传送过换过图的都没有。"""
        import time
        from src.kibo import map_service as ms
        service = ms.MapService(marks=types.SimpleNamespace(version=0, ensure_day=lambda: None))
        self.assertIsNone(service.lately(5.))
        fix = types.SimpleNamespace(region="fls", x=1, y=2, score=.9)
        service._apply("frame", (0, fix, "已定位", 0, 8, 90.0))
        service._apply("frame", (0, None, "定位中", 0, 8, None))
        service._apply("frame", (0, types.SimpleNamespace(region="fls", x=7, y=7, score=.9, provisional=True), "已定位", 0, 8, 90.0))
        last, age = service.lately(5.)
        self.assertEqual(("fls", 1., 2., False, None, None), (last.region, last.x, last.y, last.fix, last.heading, last.view))
        self.assertTrue(last.m_per_px and 0. <= age < 5.)
        service._sure_at = time.time() - 6.
        self.assertIsNone(service.lately(5.))
        service._sure_at = time.time()
        service._next_generation()
        self.assertIsNone(service.lately(5.), "换过图、传送过，那一处不算数了")

    def test_old_fix_is_not_located(self):
        import time
        from src.kibo import map_service as ms
        service = ms.MapService(marks=types.SimpleNamespace(version=0, ensure_day=lambda: None))
        fix = types.SimpleNamespace(region="fls", x=1, y=2, score=.9)
        service._apply("frame", (0, fix, "已定位", 0, 8, 90.0))
        self.assertTrue(service.state().located)
        service.fix_at = time.time() - ms.FIX_STALE_SECONDS - 1  # 画面卡住，定位没再更新
        self.assertFalse(service.state().located)
