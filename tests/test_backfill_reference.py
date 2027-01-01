"""补飞三维高度的参照地面、同簇受阻跳过（复核第八趟补丁）。"""
import math
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo import teleport
from src.kibo.route import DESIRED_CAP_M, FlightHeight, Route, Stuck, Waypoint
from src.kibo.terrain_floor import make_builder
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask, RerouteLimits


class Valley:
    """出发处 x<10 是 160 米的高地，40≤x≤60 是横贯全图、绕不开的 220 米台子，其余（含上次触地处）是 100 米的谷底。"""
    def world(self, px, py):
        return px, py

    def hits(self, x, z):
        if x < 10:
            return ((160., 0),)
        if 40 <= x <= 60:
            return ((220., 0),)
        return ((100., 0),)


def setup(ground_xy=None):
    t = NS(mesh=Valley(), scale=1.)
    flight = FlightHeight(50.)
    flight.ground_xy = ground_xy
    nav = NS(flight=flight, touch_probe=object(), on_skip=None, local_obstacles=(),
             floor_profile=make_builder(lambda region: t, clearance=15.), walk=Mock())
    me = Mock(_run_summary=Mock(), _transfer_failures=0)
    me._grid_context = lambda region: (t, ("v",))
    me._reroute_limits = lambda region, scale, nav: RerouteLimits(None, None, (), ())
    return me, nav


def fix(x, y):
    return NS(located=True, region="xysg", x=x, y=y, mounted=True, m_per_px=1.)


class ReferenceTests(unittest.TestCase):
    route = Route("补飞", "xysg", [Waypoint(100., 0.)])

    def top(self, nav):
        profile = nav.floor_profile("xysg", [(0., 0.), (100., 0.)])
        return max(v for v in profile.need_m if v is not None)

    def test_direct_flight_measures_from_the_last_touch_ground(self):
        # flight.height 从上次触地（谷底 100 米）起算：出发处 160 米的高地不能当参照，否则少爬 60 米
        me, nav = setup(ground_xy=(200., 0.))
        _, goal = KiboRouteTask._backfill_terrain(me, nav, self.route, fix(0., 0.), 1.)
        self.assertEqual(goal, min(DESIRED_CAP_M, self.top(nav) - 100.))

    def test_without_touch_reference_departure_ground_is_used(self):
        me, nav = setup()
        _, goal = KiboRouteTask._backfill_terrain(me, nav, self.route, fix(0., 0.), 1.)
        self.assertEqual(goal, self.top(nav) - 160.)

    def test_higher_touch_ground_does_not_lower_the_goal(self):
        me, nav = setup(ground_xy=(50., 0.))   # 上次触地在 220 米的台子上
        _, goal = KiboRouteTask._backfill_terrain(me, nav, self.route, fix(0., 0.), 1.)
        self.assertEqual(goal, self.top(nav) - 160.)

    def test_bad_position_falls_back(self):
        me, nav = setup()
        self.assertIsNone(KiboRouteTask._backfill_terrain(me, nav, self.route, fix(math.nan, 0.), 1.))
        self.assertIsNone(KiboRouteTask._backfill_terrain(me, nav, self.route, fix(100., 0.), 1.))


class ClusterTests(unittest.TestCase):
    def fly(self, me, nav, x, terrain=True, blocked=False):
        nav.walk.side_effect = (lambda *a, **k: nav.on_skip()) if blocked else None
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), \
                patch.object(KiboRouteTask, "_backfill_terrain", return_value=None):
            return KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(x, 0.)]),
                                                 lambda: fix(0., 0.), Mock(), terrain)

    def test_neighbours_of_a_blocked_colony_are_skipped(self):
        me, nav = setup()
        self.assertEqual(self.fly(me, nav, 1000., blocked=True), (False, "路上有东西挡着"))
        me._transfer.reset_mock()
        self.assertEqual(self.fly(me, nav, 1100.), (False, "刚才在旁边被东西挡着，先跳过"))   # 约 26 米
        me._transfer.assert_not_called()
        self.assertEqual(self.fly(me, nav, 1400.), (True, "已到达"))                    # 约 102 米
        me._transfer.assert_called_once()

    def test_after_getting_stuck_the_next_one_starts_with_a_teleport(self):
        """2026-12-22 实飞：卡在两堵墙的夹角里没飞成，下一个目标离得近就直接从夹角里起飞，又耗了一分钟。"""
        me, nav = setup()
        nav.walk.side_effect = Stuck(1, (0., 0.))
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), \
                patch.object(KiboRouteTask, "_backfill_terrain", return_value=None):
            ok, why = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(1000., 0.)]),
                                                    lambda: fix(0., 0.), Mock(), True)
        self.assertFalse(ok)
        self.assertIn("困住", why)
        me._transfer.reset_mock()
        self.assertEqual(self.fly(me, nav, 1400.), (True, "已到达"))
        self.assertTrue(me._transfer.call_args.kwargs["force"])
        me._transfer.reset_mock()
        self.assertEqual(self.fly(me, nav, 1800.), (True, "已到达"))
        self.assertFalse(me._transfer.call_args.kwargs["force"])                       # 只强制一次

    def test_no_mount_no_walking_when_only_riding_will_do(self):
        """从宝箱怪旁边走开（_ride_only）：坐骑叫不出来就当场说没成，不沿来路走八秒；早先没飞到的地方也不添。别的照旧走出去再召。"""
        for only, mounted, walks in ((True, module.MOUNT_FAILED, 0), (True, module.MOUNT_DENIED, 0), (True, False, 0), (True, True, 1), (False, module.MOUNT_FAILED, 1)):
            with self.subTest(only=only, mounted=mounted):
                me, nav = setup()
                me._ride_only = only
                foot = NS(located=True, region="xysg", x=0., y=0., mounted=False, m_per_px=1.)
                with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), patch.object(KiboRouteTask, "_exact_ready", return_value=True), \
                        patch.object(KiboRouteTask, "_mount_up", return_value=mounted), patch.object(module.city_hands, "refused"):
                    done = KiboRouteTask._backfill_point(me, nav, Route("离开", "xysg", [Waypoint(1000., 0.)]), lambda: foot, Mock(), True, True)
                self.assertEqual((walks, bool(walks)), (nav.walk.call_count, done[0]))
                if not walks:
                    self.assertEqual("坐骑叫不出来", done[1])
                    self.assertEqual([], me._backfill_blocked)

    def test_a_doubtful_height_is_left_by_teleport(self):
        """抓完一只停在半空、高度说不准了（_adrift）：下一程离得再近也先传送，不照那个高度起飞。"""
        me, nav = setup()
        me._adrift = True
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), patch.object(KiboRouteTask, "_exact_ready", return_value=True):
            KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(1000., 0.)]), lambda: fix(0., 0.), Mock(), True, True)
        self.assertTrue(me._transfer.call_args.kwargs["force"])

    def test_into_the_city_only_one_teleport(self):
        """为了换单人模式刚传送进城：就从那里起飞，不再打开地图传送到同一个点。先前就是单人模式的，照原来的办。"""
        from src.kibo import no_go
        self.addCleanup(no_go.solo, no_go.solo())
        for before, again in ((False, False), (True, True)):
            with self.subTest(before=before):
                no_go.solo(before)
                me, nav = setup()
                with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), patch.object(KiboRouteTask, "_exact_ready", return_value=True), \
                        patch("src.kibo.no_go.in_city", return_value=True), patch.object(module.city_hands, "tidy"), \
                        patch.object(module.city_hands, "solo", side_effect=lambda *_: no_go.solo(True) and ""):
                    KiboRouteTask._backfill_point(me, nav, Route("去捡蛋", "xysg", [Waypoint(1000., 0.)]), lambda: fix(0., 0.), Mock(), True)
                self.assertEqual(again, me._transfer.called)

    def test_camera_looks_down_before_flying_by_real_terrain(self):
        """实飞 20261222：补飞传送时没下坐骑，镜头还是游戏摆的，之后又按别的飞法抬高了十五度，升降推算全偏。"""
        for look, times in ((0, 1), (212, 0)):              # 已经按录制视角低着头就不用再摆
            me, nav = setup()
            me._look_px, me._camera_leveled, seen = look, True, []
            nav.walk.side_effect = lambda *a, **k: seen.append(KiboRouteTask._look_region(me))
            me._owner_replay = False
            with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), \
                    patch.object(KiboRouteTask, "_exact_ready", return_value=True):
                self.assertEqual((True, "已到达"), KiboRouteTask._backfill_point(
                    me, nav, Route("补飞", "xysg", [Waypoint(1000., 0.)]), lambda: fix(0., 0.), Mock(), True))
            self.assertEqual(times, me._level_camera.call_count)
            self.assertEqual(["xysg"], seen)                 # 飞的时候重新放平，也按这张图的视角
            self.assertIsNone(KiboRouteTask._look_region(me))

    def test_real_terrain_does_not_ask_the_old_obstacle_map(self):
        """岩壁边上的蛋巢、群落，老的障碍图都圈成障碍，去不了。按真实地形飞就不用它，只认边界和禁飞区。"""
        rocky = lambda region, scale, rocks=True: lambda a, b: not rocks
        for exact, want in ((True, (True, "已到达")), (False, (False, "边界或禁飞区限制"))):
            me, nav = setup()
            seen = []
            me._transfer.side_effect = lambda *a, **k: seen.append(vars(me).get("_by_terrain"))
            with patch("src.kibo.planner.flight_edge_check", side_effect=rocky), \
                    patch.object(KiboRouteTask, "_exact_ready", return_value=exact):
                self.assertEqual(want, KiboRouteTask._backfill_point(
                    me, nav, Route("补飞", "xysg", [Waypoint(1000., 0.)]), lambda: fix(0., 0.), Mock(), True))
            self.assertEqual([True] if exact else [], seen)              # 选传送点也按这个规矩
            self.assertFalse(vars(me)["_by_terrain"])

    def test_the_approach_and_the_station_follow_the_same_rule(self):
        rocky = lambda region, scale, rocks=True: lambda a, b: not rocks
        port = NS(region="xysg", category="transfer", sub="transfer", x=900., y=0., name="站")
        with patch("src.kibo.planner.flight_edge_check", side_effect=rocky), patch.object(module, "_transfer_data", lambda *a: (NS(points=[port]),) * 2):
            for by_terrain in (True, False):
                task = NS(_by_terrain=by_terrain, log_info=Mock())
                got = module._select_transfer(task, "xysg", Waypoint(1000., 0.), .25)[0]
                self.assertEqual(port if by_terrain else None, got)
                go = lambda: KiboRouteTask._check_approach(task, Route("补飞", "xysg", [Waypoint(1000., 0.)]), 0, lambda: fix(900., 0.))
                go() if by_terrain else self.assertRaises(RuntimeError, go)

    def test_target_behind_an_air_wall_is_not_flown_to(self):
        """四面都是空气墙、附近又没有能传送的首领：不飞，说清楚为什么。"""
        me, nav = setup()
        with patch.object(teleport, "BOSS_PORTS", {}):
            ok, why = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(1204., 3147.)]),
                                                    lambda: fix(1300., 3600.), Mock(), True)
        self.assertEqual((False, "在空气墙围住的地方里，飞不进去"), (ok, why))
        me._transfer.assert_not_called()

    def test_target_in_the_cave_is_looked_at_from_beside_the_boss(self):
        """主人 2026-12-22：怯影之翼就在洞里，大地图上点它能直接传送进去。落地往前挪几米，停下看一会儿，不用飞。"""
        me, nav = setup()
        visit = Mock(return_value=False)
        me._look_from_boss = lambda *a: KiboRouteTask._look_from_boss(me, *a)
        me._in_combat.return_value, me._route_screen_warning.return_value, nav._turn, nav.direction = False, None, Mock(), Mock()
        me._run_summary.afar = {}
        ok, why = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(1204., 3147.)]),
                                                lambda: NS(**vars(fix(1298., 3360.)), heading=0.), visit, True)
        self.assertEqual((True, "已到达"), (ok, why))
        station = me._transfer.call_args.kwargs["station"]
        self.assertEqual(("怯影之翼", (1298, 3360)), (station.point.name, station.point.land))
        me._tap.assert_called_once()                               # 往前挪几米
        me._ground_scan.assert_called_once()                       # 停着看，记进扫描账
        self.assertTrue(me._ground_scan.call_args.kwargs["teleport"])
        self.assertGreaterEqual(visit.call_count, 3)               # 看有没有特殊奇波
        nav.walk.assert_not_called()

    def test_normal_run_backfill_never_skips_neighbours(self):
        me, nav = setup()
        self.assertEqual(self.fly(me, nav, 1000., terrain=False, blocked=True), (False, "路上有东西挡着"))
        self.assertEqual(self.fly(me, nav, 1100., terrain=False), (True, "已到达"))


class Pillar(Valley):
    """平地 100 米，(40..60, |y|<30) 一根 400 米的石柱：往旁边挪线就能绕开。"""
    def hits(self, x, z):
        return ((400., 0),) if 40 <= x <= 60 and abs(z) < 30 else ((100., 0),)


def pillar_setup():
    me, nav = setup()
    t = NS(mesh=Pillar(), scale=1.)
    nav.floor_profile = make_builder(lambda region: t, clearance=15.)
    me._grid_context = lambda region: (t, ("v",))
    return me, nav


class DetourSafetyTests(unittest.TestCase):
    """审查 2026-12-22：挪过的线每一段都要过禁飞区和障碍图；剖面按真实出发处起算。"""
    route = Route("补飞", "xysg", [Waypoint(100., 0.)])

    def test_detour_is_taken_when_every_segment_is_allowed(self):
        me, nav = pillar_setup()
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda a, b: True):
            bends, goal = KiboRouteTask._backfill_terrain(me, nav, self.route, fix(0., 0.), 1.)
        self.assertTrue(bends)
        self.assertLess(goal, 100.)

    def test_detour_through_a_no_fly_segment_is_not_taken(self):
        # 禁飞带 x∈[80,90]：挪线后 (75,0)→(100,0) 这一段穿过它，原来只查出发处到第一个折点
        me, nav = pillar_setup()
        checked = []

        def no_fly_band(a, b):   # 出发处以外、跨过 x∈[80,90] 的段都不通
            checked.append((a, b))
            return a == (0., 0.) or not (min(a[0], b[0]) < 90 and max(a[0], b[0]) > 80)
        with patch("src.kibo.planner.flight_edge_check", return_value=no_fly_band):
            bends, goal = KiboRouteTask._backfill_terrain(me, nav, self.route, fix(0., 0.), 1.)
        self.assertEqual(bends, [])
        self.assertEqual(goal, DESIRED_CAP_M)   # 照直线越过 400 米石柱，按封顶
        self.assertGreater(len(checked), 1)     # 不只查了出发处到第一个折点

    def test_no_obstacle_map_keeps_the_straight_line(self):
        me, nav = pillar_setup()
        with patch("src.kibo.planner.flight_edge_check", side_effect=ValueError("缺少障碍地图")):
            bends, _ = KiboRouteTask._backfill_terrain(me, nav, self.route, fix(0., 0.), 1.)
        self.assertEqual(bends, [])

    def test_detour_profile_starts_at_the_real_start(self):
        # 出发处在首领领地里时 reroute 会挪开起点：实际飞的线和剖面都必须从真实出发处起
        me, nav = pillar_setup()
        build, paths = nav.floor_profile, []
        nav.floor_profile = lambda region, path: paths.append(list(path)) or build(region, path)

        def shift_start(moved, terrain, *limits):
            pts = [(w.x, w.y) for w in moved.waypoints]
            moved.waypoints[:] = [Waypoint(0., -45.), Waypoint(50., -45.), Waypoint(pts[-1][0], pts[-1][1])]
            return True, None
        with patch("src.tasks.KiboRouteTask._avoid_hills", side_effect=shift_start), \
                patch("src.kibo.planner.flight_edge_check", return_value=lambda a, b: True):
            bends, _ = KiboRouteTask._backfill_terrain(me, nav, self.route, fix(0., 0.), 1.)
        self.assertEqual(bends, [(50., -45.)])
        self.assertEqual(paths[-1][0], (0., 0.))
        self.assertNotIn((0., -45.), paths[-1])


class MidLegLandingTests(unittest.TestCase):
    def test_landing_mid_leg_retargets_from_the_new_ground(self):
        me, nav = setup()
        seen = []

        def walk(route, laps, visit, teleported=False):
            seen.append(nav.flight.target)
            nav.flight.ground_time = 123.          # 中途落地（右下角「起飞」提示、重新骑乘）
            visit(fix(5., 0.))
            seen.append(nav.flight.target)
        nav.walk.side_effect = walk
        plan = __import__("src.tasks.KiboRouteTask", fromlist=["BackfillPlan"]).BackfillPlan(
            [], 60., retarget=lambda x, y: 140. if (x, y) == (5., 0.) else None)
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), \
                patch.object(KiboRouteTask, "_backfill_terrain", return_value=plan):
            result = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(100., 0.)]),
                                                   lambda: fix(0., 0.), Mock(return_value=False), True)
        self.assertEqual(result, (True, "已到达"))
        self.assertEqual(seen, [60., 140.])
        self.assertEqual(nav.flight.target, 50.)   # 飞完还原

    def test_unknown_landing_spot_uses_the_lowest_ground_along_the_line(self):
        me, nav = setup()
        plan = KiboRouteTask._backfill_terrain(me, nav, ReferenceTests.route, fix(0., 0.), 1.)
        top_minus_valley = plan.retarget(None, None)
        self.assertEqual(top_minus_valley, min(DESIRED_CAP_M, ReferenceTests().top(nav) - 100.))


class RelocateAfterBlockTests(unittest.TestCase):
    def test_next_leg_teleports_after_a_block(self):
        me, nav = setup()
        fly = ClusterTests().fly
        self.assertEqual(fly(me, nav, 1000., blocked=True), (False, "路上有东西挡着"))
        me._transfer.reset_mock()
        self.assertEqual(fly(me, nav, 1400.), (True, "已到达"))
        self.assertIs(me._transfer.call_args.kwargs.get("force"), True)
        me._transfer.reset_mock()
        self.assertEqual(fly(me, nav, 2000.), (True, "已到达"))
        self.assertIs(me._transfer.call_args.kwargs.get("force"), False)

    def test_normal_run_backfill_never_forces_a_teleport(self):
        me, nav = setup()
        fly = ClusterTests().fly
        fly(me, nav, 1000., terrain=False, blocked=True)
        me._transfer.reset_mock()
        fly(me, nav, 1400., terrain=False)
        self.assertIs(me._transfer.call_args.kwargs.get("force"), False)


if __name__ == "__main__":
    unittest.main()
