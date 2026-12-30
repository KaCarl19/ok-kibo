"""「不骑乘」不能悄悄让一整趟飞不起来；自动排好的路线按真实地形飞时，传送点怎么选。
起因：1.1.0 的用户骑笑面蝠，「骑乘方式」是从 1.0 带过来的「不骑乘」，每段一起飞就卡住，首页「离地」一直写「还不知道」。"""
from collections import Counter
from math import dist
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo import game_version, goto, no_go, susu
from src.kibo.plain_words import classify
from src.kibo.route import Route, Waypoint
from src.kibo.teleport import METERS_PER_PIXEL
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import (AUTO_PLAN, EGGS, FLOWN, FOLLOW_SWITCH, FULL_MAP, GOTO, HUNT, MESH_ENTRY_SMOKE, MESH_ROUTE, MY_REPLAY,
                                     KiboRouteTask)

RIDE, HOLD, HOP, WALK = "骑乘方式", "长按空格", "连续跳跃", "不骑乘"
DESIGNED = Path(__file__).resolve().parents[1] / "assets" / "routes" / "designed"


def bare(**config):
    task = KiboRouteTask.__new__(KiboRouteTask)
    task.config = {"路线来源": FULL_MAP, "整图地图": "两图都跑", RIDE: HOLD, FOLLOW_SWITCH: True, "地形提前爬升": True, **config}
    task.log_info, task.info_set = Mock(), Mock()
    return task


def said(task):
    return "\n".join(str(call.args[0]) for call in task.log_info.call_args_list)


class RideTests(unittest.TestCase):
    def test_routes_that_only_fly_put_it_back(self):
        for source in (FULL_MAP, MY_REPLAY, AUTO_PLAN, EGGS, HUNT, GOTO):
            with self.subTest(source):
                task = bare(**{"路线来源": source, RIDE: WALK})
                self.assertTrue(task._ride_to_fly())
                self.assertEqual(HOLD, task.config[RIDE])
                self.assertIs(True, task.ride_put_back)
                call, = task.log_info.call_args_list
                for words in (WALK, HOLD, "自动跑图", "飞"):
                    self.assertIn(words, call.args[0], "改了什么、为什么、在哪改回来，都要说")
                self.assertIs(True, call.kwargs["notify"])

    def test_left_alone_when_walking_can_be_meant(self):
        for source in ("路线文件", MESH_ROUTE, MESH_ENTRY_SMOKE):
            task = bare(**{"路线来源": source, RIDE: WALK})
            self.assertFalse(task._ride_to_fly())
            self.assertEqual(WALK, task.config[RIDE])
            task.log_info.assert_not_called()
        task = bare()
        self.assertFalse(task._ride_to_fly())
        self.assertEqual(HOLD, task.config[RIDE])
        task.log_info.assert_not_called()

    def test_double_jump_goes_back_whatever_the_route(self):
        """连跳几下、会带高多少，一趟实机都没有；两边都选了「连续跳跃」的，以前没人拦。"""
        for source in ("路线文件", FULL_MAP, MESH_ROUTE):
            for only in (False, True):
                task = bare(**{"路线来源": source, RIDE: HOP, "仅校准转向": only})
                self.assertTrue(task._ride_to_fly())
                self.assertEqual(HOLD, task.config[RIDE])
                self.assertNotIn(WALK, said(task))

    def test_left_alone_when_only_measuring(self):
        """只量一次、测一次的不跑路线：不改设置，也不说「这种路线要骑着坐骑飞」。"""
        from src.ui.window_fixes import TEST_ONLY
        self.assertEqual(set(TEST_ONLY), set(module.MEASURE_ONLY), "哪些开关是只测不跑，两处要一样")
        for source in FLOWN:
            for switch in TEST_ONLY:
                with self.subTest(source, switch=switch):
                    task = bare(**{"路线来源": source, RIDE: WALK, switch: True})
                    self.assertFalse(task._ride_to_fly())
                    self.assertEqual(WALK, task.config[RIDE])
                    self.assertIs(False, task.ride_put_back)
                    task.log_info.assert_not_called()

    def test_measuring_is_not_stopped_over_the_mount_setting(self):
        """重现审查那一例：整图、不骑乘、只点「重新校准」，游戏里是「连续跳跃」。照旧只是量，不该被坐骑那一项拦下。"""
        from src.kibo import game_settings
        now = {game_settings.MOUNT: HOP}
        for only, stops in ((True, False), (False, True)):
            task = bare(**{RIDE: WALK, "仅校准转向": only})
            task._ride_to_fly()
            self.assertEqual(stops, any(one.stop for one in game_settings.problems(now, (game_settings.RUN,), task.config)))

    def test_what_it_says_is_shown_as_it_is(self):
        """这句不能被当成「要你帮忙」的哪一种，也不能被换成别的话。"""
        from src.ui.ui_state import toast
        task = bare(**{RIDE: WALK})
        task._ride_to_fly()
        words = task.log_info.call_args.args[0]
        self.assertEqual("other", classify(words))
        self.assertEqual(words, toast(words))

    def test_put_back_before_the_game_settings_are_checked(self):
        """没选文件的「路线文件」先变成整图，再轮到这一步；核对游戏设置时已经是「长按空格」，那一项才会看。"""
        task, seen = bare(**{"路线来源": "路线文件", "路线文件": "", RIDE: WALK}), []
        for name in ("_migrate_defaults", "_restore_game", "_start_child"):
            setattr(task, name, Mock())

        def fits(self, doing):
            seen.append((self.config["路线来源"], self.config[RIDE]))
            return False
        with patch("src.kibo.map_service.uses_child_session", return_value=True), patch.object(KiboRouteTask, "_settings_fit", fits), \
                patch.object(module.kicked, "why", return_value=""), patch("src.kibo.absorb_diagnostics.AbsorbDiagnostics"):
            task._run_route()
        self.assertEqual([(FULL_MAP, HOLD)], seen)


class SaysSoTests(unittest.TestCase):
    def test_not_riding_is_said_when_the_terrain_is_left_unused(self):
        task = bare(**{"路线来源": "路线文件", RIDE: WALK})
        nav = NS(flight=None, exact_source=None)
        task._attach_exact(nav, 15.)
        self.assertIsNone(nav.exact_source)
        self.assertIn("不骑坐骑", said(task))
        self.assertIn(RIDE, said(task))

    def test_not_riding_never_flies_by_the_terrain(self):
        ground = NS(data=NS(version="100"))
        with patch.object(KiboRouteTask, "_real_ground", return_value=ground), patch("src.kibo.game_version.outdated", return_value=None):
            self.assertTrue(bare()._will_fly_exact("fls"))
            self.assertFalse(bare(**{RIDE: WALK})._will_fly_exact("fls"))


class MountWordsTests(unittest.TestCase):
    """整图路线不换坐骑，开头说的那一句。"""

    def words(self, exact, choice="两图都跑"):
        task = bare(**{"整图地图": choice, module.mounts.USE: module.mounts.NONE})
        with patch.object(KiboRouteTask, "_will_fly_exact", lambda self, region: region in exact):
            task._say_mount()
        return said(task)

    def test_by_the_terrain_any_flying_mount_is_fine(self):
        words = self.words(("xysg", "fls"))
        self.assertIn("不用和录制时骑同一只", words)
        for wrong in ("手飞录制", "高度不同", "未实测"):
            self.assertNotIn(wrong, words)
        self.assertEqual(words, self.words(("fls",), "弗利斯城邦"), "不跑的那张图不算")

    def test_by_the_recording_it_has_to_be_the_butterfly(self):
        words = self.words(())
        self.assertIn("录制", words)
        self.assertIn("蝴蝶", words)
        self.assertNotIn("不用和录制时骑同一只", words)

    def test_one_of_each(self):
        words = self.words(("fls",))
        self.assertIn("新芽山谷", words)
        self.assertNotIn("弗利斯城邦", words)
        self.assertIn("蝴蝶", words)


class StationTests(unittest.TestCase):
    """真的函数、随包的路线，一个点一个点问。"""
    # 从哪个传送点照直飞过去，都要穿过城区、别的禁飞区或者首领领地的。卡在这几个点上就跳到后面能去的点，漏了的由补漏去
    NOWHERE = {("fls", 5): {12}, ("fls", 7): {16, 17, 18, 23, 25}}            # 理会以前手画的圈时（没有真实地形）是 9 个

    def setUp(self):
        nothing = Path(__file__).with_name("没有这个文件.json")
        for target, name in ((goto, "TERRITORY"), (no_go, "CONFIG")):         # 只看随包的，不看这台电脑学到的
            self.enterContext(patch.object(target, name, nothing))
        self.enterContext(patch.object(no_go, "_known", return_value=True))        # 照真实地形飞的：这台电脑有没有数据包都照有的算
        self.enterContext(patch.object(game_version, "server", return_value=None))

    @staticmethod
    def segment(**more):
        return NS(**{"_by_terrain": True, "_off_bosses": True, "log_info": Mock(), **more})

    def test_every_point_has_a_station_or_a_reason(self):
        stations = {region: [p for p in susu.load().points if p.region == region and p.category == "transfer" and p.sub in ("transfer", "subTransfer")]
                    for region in ("xysg", "fls")}
        files = sorted(DESIGNED.glob("full-*.json"))
        self.assertEqual({"fls": 8, "xysg": 5}, Counter(path.stem[5:-3] for path in files))
        none = {}
        for path in files:
            route = Route.load(path)
            region, scale, k = route.region, METERS_PER_PIXEL[route.region], int(path.stem[-2:])
            cities, grounds = no_go.zones(region, scale, True), goto._grounds(region)
            may, clear = (module._way_rule(self.segment(), region, scale, spare) for spare in (0., 5.))

            def through(p, at):
                """照直飞过去会穿过什么。"""
                return any(zone.crosses((p.x, p.y), at) for zone in cities) or bool(goto._crossed(grounds, scale, (p.x, p.y), at))
            for i, point in enumerate(route.waypoints, 1):
                at = point.x, point.y
                with self.subTest(route=path.stem, point=i):
                    got, _far = module._select_transfer(self.segment(), region, point, scale, next_legal=False, into_obstacle=False)
                    if got is not None:
                        self.assertFalse(through(got, at), f"从{got.name}过去要穿过城区或者首领领地")
                        self.assertLessEqual(dist((got.x, got.y), at) * scale, module.FAR_TRANSFER_M)
                        if goto._crossed(grounds, scale, (got.x, got.y), at, 5.):          # 擦着首领领地边过去的，得是没有离得开的
                            self.assertFalse([p.name for p in stations[region] if dist((p.x, p.y), at) * scale <= module.FAR_TRANSFER_M and clear((p.x, p.y), at)])
                        continue
                    none.setdefault((region, k), set()).add(i)
                    near = [p for p in stations[region] if dist((p.x, p.y), at) * scale <= module.FAR_TRANSFER_M]
                    self.assertTrue(near and not any(may((p.x, p.y), at) for p in near), "有能去的却没选")
        self.assertEqual(self.NOWHERE, none)

    def test_the_old_map_said_no_to_most_of_these(self):
        """重现用户那一趟：老的障碍图照地图颜色认，路线上三十几个点都说附近没有传送点。"""
        lost = sum(module._select_transfer(NS(log_info=Mock()), "fls", point, METERS_PER_PIXEL["fls"])[0] is None
                   for path in DESIGNED.glob("full-fls-*.json") for point in Route.load(path).waypoints)
        self.assertGreater(lost, 30)

    def test_keeps_a_little_off_the_boss_when_it_can(self):
        """落脚处和图标差几米，照直的线擦着领地边会蹭进去。先挑离边上有几米的传送点，一个都没有才用贴边的。"""
        scale = METERS_PER_PIXEL["fls"]
        (x, y), far = goto._grounds("fls")[0]
        point = NS(x=x + 1.5 * far / scale, y=y + (far + 2.) / scale)                  # 往左照直飞，离领地边只有 2 米
        tight = NS(region="fls", category="transfer", sub="transfer", x=point.x - 3 * far / scale, y=point.y, name="贴边的")
        clear = NS(region="fls", category="transfer", sub="transfer", x=point.x + 3.2 * far / scale, y=point.y, name="离得开的")
        for points, name in (((tight, clear), "离得开的"), ((tight,), "贴边的")):
            with patch("src.kibo.planner.flight_edge_check", return_value=lambda a, b: True), \
                    patch.object(goto, "_grounds", return_value=[((x, y), far)]), patch.object(module, "_transfer_data", lambda *a: (NS(points=points),) * 2):
                self.assertEqual(name, module._select_transfer(self.segment(), "fls", point, scale)[0].name)
                if len(points) == 2:
                    self.assertEqual("贴边的", module._select_transfer(self.segment(_off_bosses=False), "fls", point, scale)[0].name, "别的跑法规矩不动")

    def test_landing_and_station_follow_the_same_rule(self):
        """落地以后从落脚处照直飞过去，也不许穿过首领领地。"""
        scale = METERS_PER_PIXEL["fls"]
        (x, y), far = goto._grounds("fls")[0]
        gap = 1.5 * far / scale
        route = Route("段", "fls", [Waypoint(x + gap, y)])
        fix = NS(located=True, region="fls", x=x - gap, y=y, m_per_px=scale)
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda a, b: True):
            with self.assertRaises(RuntimeError):
                KiboRouteTask._check_approach(self.segment(), route, 0, lambda: fix)
            KiboRouteTask._check_approach(NS(_by_terrain=True, log_info=Mock()), route, 0, lambda: fix)        # 补漏、捡蛋、去一个地方自己绕，规矩不动

    def test_another_station_after_a_lost_landing_follows_it_too(self):
        rocky = lambda region, scale, rocks=True: lambda a, b: not rocks
        port = NS(region="xysg", category="transfer", sub="transfer", x=900., y=0., name="站")
        route = Route("段", "xysg", [Waypoint(1000., 0.)])
        with patch("src.kibo.planner.flight_edge_check", side_effect=rocky), patch.object(module, "_transfer_data", lambda *a: (NS(points=[port]),) * 2), \
                patch("src.kibo.goto._grounds", return_value=[]):
            self.assertIs(port, module._alternate_station(self.segment(), route, set()).point)
            self.assertIsNone(module._alternate_station(NS(log_info=Mock()), route, set()))


class NoStationTests(unittest.TestCase):
    def test_not_counted_as_a_failed_teleport(self):
        """连着五次传送失败会停下整趟。没有能去的传送点，什么都还没点，不是传送坏了。"""
        for error, count in ((module.NoStation("没有"), 0), (RuntimeError("坏了"), 1)):
            task = Mock(_transfer_failures=0, _transfer_window=None, _owner_replay=False, _out=None)
            task._teleport_to_start.side_effect = error
            with patch.object(KiboRouteTask, "_mind_box", return_value=False), self.assertRaises(RuntimeError):
                KiboRouteTask._transfer(task, None, None, force=True)
            self.assertEqual(count, task._transfer_failures)

    def test_not_asked_again_at_the_start_of_a_segment(self):
        """没有能去的传送点是算出来的，马上再问一遍还是没有。照旧看看能不能从站着的地方直接飞过去。"""
        here = NS(located=True, region="fls", x=1., y=1., m_per_px=.25)
        for error, times in ((module.NoStation("没有"), 1), (RuntimeError("坏了"), 2)):
            task = Mock(_transfer_failures=0, _transfer=Mock(side_effect=error))
            for screen in ("_panel_visible", "_loading_screen", "_map_title_visible"):
                getattr(task, screen).return_value = False
            with patch.object(no_go, "zones", return_value=[]):
                self.assertIsNone(KiboRouteTask._segment_start(task, Route("段", "fls", [Waypoint(9., 9.)]), lambda: here))
            self.assertEqual(times, task._transfer.call_count)
            self.assertIn("直接飞往起点", task._diagnostic.call_args.args[0])
            if times == 1:
                self.assertNotIn("重试", str(task._diagnostic.call_args_list), "没重试过，不能说重试")

    def test_says_why_there_is_none(self):
        here = NS(located=True, region="fls", x=1., y=1., m_per_px=.25)
        for off, words in ((True, "首领领地"), (False, "没有可用传送点")):
            task = Mock(config={"路线来源": FULL_MAP}, _off_bosses=off, _by_terrain=off)
            with patch.object(module, "_select_transfer", return_value=(None, False)), self.assertRaisesRegex(module.NoStation, words):
                KiboRouteTask._teleport(task, Route("段", "fls", [Waypoint(3000., 3000.)]), lambda: here, force=True)


if __name__ == "__main__":
    unittest.main()
