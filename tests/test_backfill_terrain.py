"""补飞按三维地形定线和高度（第八趟新芽西南台地四次「脱困失败」）。"""
import math
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo import route_cost, route_design, snap
from src.kibo.route import FlightHeight, Route, Waypoint, DESIRED_CAP_M
from src.kibo.teleport import BOSS_PORTS
from src.kibo.terrain_floor import make_builder
from src.tasks.KiboRouteTask import BOSS_LOOK_S, KiboRouteTask, RerouteLimits


class Mesh:
    """x 在 [40, 60]、|y| < 30 是高出 50 米的台子，其余地面 100 米。"""
    def world(self, px, py):
        return px, py

    def hits(self, x, z):
        return ((150., 0),) if 40 <= x <= 60 and abs(z) < 30 else ((100., 0),)


def terrain(mesh=None):
    return NS(mesh=mesh or Mesh(), scale=1.)


def nav_for(t=None, follow_clearance=15.):
    t = t or terrain()
    flight = FlightHeight(50.)
    nav = NS(flight=flight, touch_probe=object(), on_skip=None, local_obstacles=(),
             floor_profile=make_builder(lambda region: t, clearance=follow_clearance),
             walk=Mock())
    return nav


def task(t=None):
    t = t or terrain()
    me = Mock(_run_summary=Mock(), _transfer_failures=0)
    me._grid_context = lambda region: (t, ("v",))
    me._reroute_limits = lambda region, scale, nav: RerouteLimits(None, None, (), ())
    return me


def fix(x, y, region="xysg"):
    return NS(located=True, region=region, x=x, y=y, mounted=True, m_per_px=1.)


class BackfillTerrainPlanTests(unittest.TestCase):
    def setUp(self):
        # 这里只测挪线取舍；挪过的线每段过禁飞区和障碍图见 test_backfill_reference.DetourSafetyTests
        edges = patch("src.kibo.planner.flight_edge_check", return_value=lambda a, b: True)
        edges.start()
        self.addCleanup(edges.stop)

    def test_goal_is_highest_need_above_departure_ground(self):
        nav, me = nav_for(), task()
        route = Route("补飞", "xysg", [Waypoint(100., 0.)])
        bends, goal = KiboRouteTask._backfill_terrain(me, nav, route, fix(0., 0.), 1.)
        # 台子 150 米 + 净空 15 米（含两侧 12 米、陡处余量）减出发处地面 100 米
        profile = nav.floor_profile("xysg", [(0., 0.), (100., 0.)])
        self.assertEqual(goal, max(v for v in profile.need_m if v is not None) - 100.)
        self.assertGreaterEqual(goal, 65.)
        self.assertEqual(bends, [])

    def test_no_mesh_wrong_region_or_unlocated_keeps_old_flight(self):
        route = Route("补飞", "xysg", [Waypoint(100., 0.)])
        me = task()
        self.assertIsNone(KiboRouteTask._backfill_terrain(me, NS(floor_profile=None), route, fix(0., 0.), 1.))
        self.assertIsNone(KiboRouteTask._backfill_terrain(me, nav_for(), route, fix(0., 0., "fls"), 1.))
        self.assertIsNone(KiboRouteTask._backfill_terrain(me, nav_for(), route, NS(located=False), 1.))

        class Empty(Mesh):
            def hits(self, x, z):
                return ()
        self.assertIsNone(KiboRouteTask._backfill_terrain(task(terrain(Empty())), nav_for(terrain(Empty())),
                                                           route, fix(0., 0.), 1.))

    def test_real_reroute_takes_the_cheaper_side(self):
        # 不打桩的 _avoid_hills：高 300 米、只有 60 像素宽的石柱，往旁边挪 45 像素就绕开了
        class Pillar(Mesh):
            def hits(self, x, z):
                return ((400., 0),) if 40 <= x <= 60 and abs(z) < 30 else ((100., 0),)
        t = terrain(Pillar())
        bends, goal = KiboRouteTask._backfill_terrain(task(t), nav_for(t), Route("补飞", "xysg", [Waypoint(100., 0.)]),
                                                      fix(0., 0.), 1.)
        self.assertTrue(bends)
        self.assertLess(goal, 50.)

    def test_goal_is_capped(self):
        class Tower(Mesh):
            def hits(self, x, z):
                return ((400., 0),) if 40 <= x <= 60 else ((100., 0),)   # 横贯全图，绕不开
        t = terrain(Tower())
        _, goal = KiboRouteTask._backfill_terrain(task(t), nav_for(t), Route("补飞", "xysg", [Waypoint(100., 0.)]),
                                                  fix(0., 0.), 1.)
        self.assertEqual(goal, DESIRED_CAP_M)

    def test_detour_only_when_it_lowers_the_needed_height(self):
        route = Route("补飞", "xysg", [Waypoint(100., 0.)])
        me, nav = task(), nav_for()
        def shift(r, *_):
            for w in r.waypoints[1:-1]:
                w.y = 80.   # 挪到台子外
            return len(r.waypoints) - 2, 80.
        with patch("src.tasks.KiboRouteTask._avoid_hills", side_effect=shift):
            bends, goal = KiboRouteTask._backfill_terrain(me, nav, route, fix(0., 0.), 1.)
        self.assertTrue(bends and all(y == 80. for _, y in bends))
        self.assertLess(goal, 65.)
        def useless(r, *_):
            r.waypoints[1].y += 1.
            return 1, 1.
        with patch("src.tasks.KiboRouteTask._avoid_hills", side_effect=useless):
            bends, _ = KiboRouteTask._backfill_terrain(me, nav, route, fix(0., 0.), 1.)
        self.assertEqual(bends, [])

    def test_detour_that_moves_the_target_is_rejected(self):
        def drag(r, *_):
            for w in r.waypoints[1:]:
                w.y = 80.
            return len(r.waypoints) - 1, 80.
        with patch("src.tasks.KiboRouteTask._avoid_hills", side_effect=drag):
            bends, _ = KiboRouteTask._backfill_terrain(task(), nav_for(), Route("补飞", "xysg", [Waypoint(100., 0.)]),
                                                       fix(0., 0.), 1.)
        self.assertEqual(bends, [])

    def test_grid_errors_fall_back_to_straight_flight(self):
        me = task()
        me._grid_context = Mock(side_effect=RuntimeError("坏网格"))
        self.assertIsNone(KiboRouteTask._backfill_terrain(me, nav_for(), Route("补飞", "xysg", [Waypoint(100., 0.)]),
                                                          fix(0., 0.), 1.))
        me.log_info.assert_called_once()


class TourTests(unittest.TestCase):
    """漏掉的一起排：传送到哪、怎么飞，绕开首领领地，够得着就行。怎么排的在 test_route_design.CatchUp 里测。"""
    AT = {"甲": (10., 20.), "乙": (30., 40.), "夜蝠": (1204., 3147.), "影蝠": (1265., 3050.)}      # 后两只在怯影之翼的洞里

    def setUp(self):
        self.me, self.nav = task(), nav_for()
        self.me._run_summary = NS(deadline=1000., clock=lambda: 100.)
        self.nav.floor_follow, self.nav.exact_source = True, lambda region: NS(clearance=15.)
        places = [snap.Stand(key, key, *at, 100.) for key, at in self.AT.items()]
        for patcher in (patch.object(snap, "places", lambda region: places), patch("src.kibo.planner.flight_edge_check", return_value=lambda a, b: True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def plan(self, *keys, blocks=(), missed=()):
        """排一次，返回 ([(每个航点, 叫什么)], 去不了的, 交给排法的参数)。"""
        made = route_design.Plan("xysg", blocks, tuple((route_design.Spot(key, *self.AT[key], 100.), why) for key, why in missed))
        with patch.object(route_cost, "open_sky", return_value="地图") as self.opened, patch.object(route_design, "catch_up", return_value=made) as self.planner:
            legs, why = KiboRouteTask._backfill_tour(self.me, self.nav, "xysg", {key: self.AT[key] for key in keys}, Waypoint)
        return [([(p.x, p.y) for p in points], label) for points, label in legs], why

    def asked(self):
        """排法收到的：哪几处、还剩几秒、是不是第二遍。"""
        (sky, places, left, _), more = self.planner.call_args
        self.assertEqual("地图", sky)
        return [p.id for p in places], left, more["closer"]

    def test_blocks_become_legs_and_reasons_find_their_targets(self):
        def block(name, *points):
            return route_design.Block(route_cost.Station(name, (0., 0.), (0., 0.), 100.), points, 60., 300.)
        legs, why = self.plan("甲", "乙", blocks=(block("甲站", (1., 2.), (3., 4.)), block("乙站", (5., 6.), (7., 8.))), missed=[("乙", "太远")])
        self.assertEqual([([(1., 2.), (3., 4.)], "漏掉的 第 1/2 程，从甲站出发"), ([(5., 6.), (7., 8.)], "漏掉的 第 2/2 程，从乙站出发")], legs)
        self.assertEqual({"乙": "太远"}, why)
        self.assertEqual((["甲", "乙"], 900., False), self.asked())

    def test_what_a_boss_port_can_see_is_looked_at_first(self):
        """飞不进去的，附近有能直接传送的首领就去那里看：一次看几处，先去；去过一次还没算扫到的，看能不能从外面看到，不再传送过去。"""
        legs, why = self.plan("夜蝠", "影蝠", "甲")
        self.assertEqual([[(1298, 3360)]], [points for points, _ in legs])
        self.assertIn("2 处，去首领怯影之翼那里看", legs[0][1])
        ids, left, _ = self.asked()
        self.assertEqual(["甲"], ids)
        self.assertTrue(850. < left <= 900. - BOSS_LOOK_S)                     # 去看一趟要大半分钟，剩下的时间里扣掉
        again, still = self.plan("影蝠", missed=[("影蝠", "在空气墙围住的地方里")])
        self.assertEqual(([], {"影蝠": "在空气墙围住的地方里"}), (again, still))

    def test_what_happened_beside_the_boss_is_the_reason(self):
        """在首领旁边打起来、没看完的，第二遍排的时候别盖成「从外面看不到」。"""
        port = BOSS_PORTS["xysg"][4]
        for been, why in (((False, "首领打起来了，没看完"), "首领打起来了，没看完"), ((True, "已到达"), "已到达，上界仍未确认")):
            self.me._boss_seen = {port: been}
            self.assertEqual(([], {"夜蝠": why, "甲": "太远"}), self.plan("夜蝠", "甲", missed=[("甲", "太远")]))
            self.assertEqual(["甲"], self.asked()[0])
            self.assertEqual(([], {"夜蝠": why}), self.plan("夜蝠"))

    def test_only_the_cave_is_left(self):
        legs, why = self.plan("夜蝠")
        self.assertEqual((1, {}), (len(legs), why))
        self.planner.assert_not_called()                                       # 没有要飞的，不用在半空等着算

    def test_the_second_time_goes_closer_and_around_where_it_got_stuck(self):
        self.plan("甲")
        self.opened.assert_called_once_with("xysg", 15., avoid=[])
        self.me._backfill_blocked = [("xysg", (50., 60.)), ("fls", (70., 80.))]
        self.plan("甲")
        self.assertTrue(self.asked()[2])
        (x, y, metres), = self.opened.call_args.kwargs["avoid"]
        self.assertEqual((50., 60.), (x, y))
        self.assertGreaterEqual(metres, 40.)                                   # 离卡住的地方 40 米以内起飞，_backfill_point 会直接跳过

    def test_a_leg_starts_from_the_station_the_app_would_pick(self):
        station, picked = lambda x, y: route_cost.Station("某站", (x, y), (x, y), 100.), NS(x=5., y=6.)
        for found, at, open_line, right in ((picked, (5., 6.), True, True), (picked, (7., 8.), True, False), (None, (5., 6.), True, False),
                                            (picked, (5., 6.), False, False)):
            with patch("src.kibo.planner.flight_edge_check", return_value=lambda a, b: open_line), patch("src.tasks.KiboRouteTask._ranked_transfer", return_value=found) as rank:
                self.plan("甲")
                self.assertIs(right, self.planner.call_args.args[3](station(*at), (9., 9.)))
        doors = rank.call_args.args[1].points
        self.assertTrue(5 < len(doors) < 60 and {(p.region, p.category) for p in doors} == {("xysg", "transfer")})       # 要问几百次，不能每次翻一万多个点

    def test_it_is_planned_for_the_height_it_will_fly_at(self):
        """飞得越高，平着看得到的范围越小：用户把离地高度调到八十米，还照十五米排，好几处飞到了也看不到。"""
        self.nav.exact_source = lambda region: NS(clearance=80.)
        self.plan("甲")
        self.opened.assert_called_once_with("xysg", 80., avoid=[])

    def test_nothing_can_be_reached(self):
        self.assertEqual(([], {"甲": "太远", "乙": "太远"}), self.plan("甲", "乙", missed=[("甲", "太远"), ("乙", "太远")]))

    def test_without_terrain_or_when_planning_fails_the_old_way_is_used(self):
        """没排成的，没去看过首领，也不算排过一遍。"""
        ask = lambda: KiboRouteTask._backfill_tour(self.me, self.nav, "xysg", {"甲": (10., 20.), "夜蝠": (1204., 3147.)}, Waypoint)
        with patch.object(route_cost, "open_sky", side_effect=OSError("数据坏了")):
            self.assertIsNone(ask())
        self.assertIn("一个一个", self.me.log_info.call_args.args[0])
        legs, _ = self.plan("甲", "夜蝠")
        self.assertEqual((1, False), (len(legs), self.asked()[2]))
        self.nav.exact_source = None
        self.assertIsNone(ask())


class BackfillPointTests(unittest.TestCase):
    def run_point(self, terrain_on, walk=None, plan=((), 90.)):
        me, nav = task(), nav_for()
        nav.walk.side_effect = walk
        route = Route("补飞", "xysg", [Waypoint(100., 0.)])
        seen = {}
        def record(*args, **kwargs):
            seen.setdefault("target", nav.flight.target)
            seen.setdefault("probe", nav.touch_probe)
            seen.setdefault("route", args[0])
            if walk:
                return walk(*args, **kwargs)
        nav.walk.side_effect = record
        probe = nav.touch_probe
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), \
                patch.object(KiboRouteTask, "_backfill_terrain", return_value=plan) as planner:
            result = KiboRouteTask._backfill_point(me, nav, route, lambda: fix(0., 0.), Mock(), terrain_on)
        return result, nav, seen, probe, planner

    def test_leg_flies_at_the_terrain_height_and_restores_after(self):
        (ok, _), nav, seen, probe, _ = self.run_point(True)
        self.assertTrue(ok)
        self.assertEqual(seen["target"], 90.)
        self.assertIsNone(seen["probe"])
        self.assertEqual((nav.flight.target, nav.touch_probe), (50., probe))

    def test_exact_terrain_flies_straight_there_and_manages_height_itself(self):
        """有真实地形时补飞也按它飞：不再另算巡航目标，也不用旧的点地。"""
        me, nav = task(), nav_for()
        nav.floor_follow, nav.exact_source = True, lambda region: "地面"
        seen = {}
        nav.walk.side_effect = lambda leg, *a, **k: seen.update(replay=leg.replay, points=len(leg.waypoints), probe=nav.touch_probe,
                                                               target=nav.flight.target)
        probe = nav.touch_probe
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), \
                patch.object(KiboRouteTask, "_backfill_terrain") as planner:
            ok, _ = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(100., 0.)]),
                                                  lambda: fix(0., 0.), Mock(), True)
        self.assertTrue(ok)
        planner.assert_not_called()
        self.assertEqual(dict(replay=True, points=1, probe=None, target=50.), seen)
        self.assertIs(probe, nav.touch_probe)
        nav.exact_source = Mock(side_effect=OSError("数据坏了"))
        self.assertFalse(KiboRouteTask._exact_ready(nav, "xysg"))     # 按没有数据处理

    def test_the_camera_is_set_for_this_flight_from_the_moment_it_mounts(self):
        """上坐骑的时候就会放平，那时就得知道这一程按真实地形飞，镜头要低着头。2026-12-22 实飞 233231 捡蛋：
        骑上去以后才记下来，30 次放平有 19 次照设置里的像素抬，镜头仰着十八九度，上下各一百米就差出十米。"""
        me, nav, seen = task(), nav_for(), {}
        nav.floor_follow, nav.exact_source = True, lambda region: "地面"
        look, stood = lambda: KiboRouteTask._look_region(me), fix(0., 0.)
        stood.mounted = False
        me._transfer.side_effect = lambda *a, **k: seen.update(传送=look())
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), \
                patch.object(KiboRouteTask, "_mount_up", side_effect=lambda me: seen.update(上坐骑=look())):
            KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(100., 0.)]), lambda: stood, Mock(), True)
            self.assertEqual({"传送": "xysg", "上坐骑": "xysg"}, seen)
            self.assertIsNone(look())                                              # 这一程完了就还原
            nav.exact_source = None                                               # 没有真实地形的，照设置里的像素
            KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(100., 0.)]), lambda: stood, Mock(), True)
        self.assertEqual({"传送": None, "上坐骑": None}, seen)

    def test_a_planned_leg_is_flown_point_by_point(self):
        """排好的一程有好几个点：从传送点起照着飞，卡住时记下的是卡住的地方，不是这一程的起点。"""
        me, nav = task(), nav_for()
        nav.floor_follow, nav.exact_source = True, lambda region: "地面"
        leg, nav.observe, visit = Route("补飞", "xysg", [Waypoint(x, 0.) for x in (100., 200., 300.)]), Mock(), Mock()
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True):
            ok, _ = KiboRouteTask._backfill_point(me, nav, leg, lambda: fix(0., 0.), visit, True)
            self.assertTrue(ok)
            flown = nav.walk.call_args.args[0]
            self.assertEqual(([100., 200., 300.], True), ([p.x for p in flown.waypoints], flown.replay))
            # 飞到头悬停着再看两秒：接连看够一秒半才算扫到，刚进范围就传送走等于白飞
            self.assertEqual((4, 4, 2.), (nav.observe.call_count, visit.call_count, sum(c.args[0] for c in me.sleep.call_args_list)))
            self.assertTrue(all(c.args[1] for c in nav.observe.call_args_list))
            nav.last_route_position = (0., 250., 0.)
            nav.walk.side_effect = lambda *a, **k: nav.on_skip()
            ok, _ = KiboRouteTask._backfill_point(me, nav, leg, lambda: fix(0., 0.), Mock(), True)
        self.assertFalse(ok)
        self.assertEqual([("xysg", (250., 0.))], me._backfill_blocked)

    def test_leaving_because_of_the_camera_is_not_a_bad_spot(self):
        """镜头放不平才走的，那里没有过不去：旁边 40 米的目标第二遍照样去。"""
        for lens, by_skip in ((True, True), (True, False), (False, True), (False, False)):
            with self.subTest(lens=lens, by_skip=by_skip):
                me, nav = task(), nav_for()
                nav.floor_follow, nav.exact_source, nav._exact_sky_out = True, lambda region: "地面", lens

                def walk(*_a, **_k):
                    nav.last_route_position = (0., 250., 0.)
                    if by_skip:
                        nav.on_skip()
                    raise RuntimeError("受阻")
                nav.walk.side_effect = walk
                with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True):
                    ok, _ = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(x, 0.) for x in (100., 200.)]), lambda: fix(0., 0.), Mock(), True)
                self.assertEqual((False, [] if lens else [("xysg", (250., 0.))]), (ok, me._backfill_blocked))
                self.assertTrue(me._backfill_relocate)

    def test_a_leg_that_never_took_off_did_not_get_stuck(self):
        """传送没成：人还在上一程的末尾，那里什么事也没有，不能当成卡住的地方，第二遍绕开。"""
        me, nav = task(), nav_for()
        nav.floor_follow, nav.exact_source, nav.last_route_position = True, lambda region: "地面", (0., 900., 0.)
        me._transfer.side_effect = RuntimeError("未确认传送点面板")
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True):
            ok, _ = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(x, 0.) for x in (100., 200.)]), lambda: fix(0., 0.), Mock(), True)
        self.assertEqual((False, []), (ok, me._backfill_blocked))

    def test_a_boss_port_it_did_not_reach_is_tried_again(self):
        """传送到首领旁边没成，等于没去看过：第二遍还要去，也不能把那里当成卡住的地方。"""
        me, nav, port = task(), nav_for(), BOSS_PORTS["xysg"][4]
        nav.floor_follow, nav.exact_source = True, lambda region: "地面"
        me._boss_looks, me._look_from_boss = {port}, Mock(side_effect=RuntimeError("未确认传送点面板"))
        ok, _ = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(*port.land)]), lambda: fix(0., 0.), Mock(), True)
        self.assertEqual((False, set(), []), (ok, me._boss_looks, me._backfill_blocked))

    def test_a_boss_port_is_looked_at_even_when_something_went_wrong_beside_it(self):
        """洞里离落点三十来米的那只刚才没去成，不能连「到首领旁边看」也跳过，还当成看过了。"""
        me, nav, port = task(), nav_for(), BOSS_PORTS["xysg"][4]
        nav.floor_follow, nav.exact_source = True, lambda region: "地面"
        me._boss_looks, me._look_from_boss, me._backfill_blocked = {port}, Mock(), [("xysg", tuple(map(float, port.land)))]
        ok, _ = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(*port.land)]), lambda: fix(0., 0.), Mock(), True)
        self.assertEqual((True, {port}), (ok, me._boss_looks))
        me._look_from_boss.assert_called_once()

    def test_no_picture_or_no_answer_is_not_an_obstacle(self):
        """取不到画面、输入助手断线，都没撞上什么：那一片第二遍还要去，不用绕开。去首领旁边看的那一程也还没看过。"""
        from ok.task.exceptions import CaptureException
        from src.kibo.camera_agent import ChildInputError
        port, errors = BOSS_PORTS["xysg"][4], (CaptureException("没有画面"), ChildInputError("断开了"), OSError("管道坏了"))
        for error, points in ((e, p) for e in errors for p in ([Waypoint(100., 0.)], [Waypoint(100., 0.), Waypoint(200., 0.)], [Waypoint(*port.land)])):
            for early in (True, False):
                me, nav = task(), nav_for()
                nav.floor_follow, nav.exact_source, me._boss_looks = True, lambda region: "地面", {port}
                me._verify_backfill_screen.side_effect = error if early else None
                nav.walk.side_effect = me._look_from_boss = Mock(side_effect=error)
                with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True):
                    ok, _ = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", points), lambda: fix(0., 0.), Mock(), True)
                self.assertEqual((False, []), (ok, me._backfill_blocked), (error, len(points), early))
                self.assertEqual(set() if points[0].x == port.land[0] else {port}, me._boss_looks)

    def test_a_single_place_it_never_teleported_to_did_not_get_stuck(self):
        me, nav = task(), nav_for()
        nav.floor_follow, nav.exact_source = True, lambda region: "地面"
        me._transfer.side_effect = RuntimeError("未确认传送点面板")
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True):
            ok, _ = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(100., 0.)]), lambda: fix(0., 0.), Mock(), True)
        self.assertEqual((False, []), (ok, me._backfill_blocked))

    def test_never_lowers_the_cruise_target(self):
        _, nav, seen, _, _ = self.run_point(True, plan=((), 20.))
        self.assertEqual(seen["target"], 50.)

    def test_bends_are_flown_before_the_target_without_scanning(self):
        _, _, seen, _, _ = self.run_point(True, plan=([(30., 80.), (70., 80.)], 40.))
        points = seen["route"].waypoints
        self.assertEqual([(w.x, w.y, w.scan) for w in points[:2]], [(30., 80., False), (70., 80., False)])
        self.assertEqual((points[-1].x, points[-1].y), (100., 0.))

    def test_contact_failure_restarts_height_from_zero(self):
        def blocked(*_args, **_kw):
            nav_holder[0].on_skip()
        nav_holder = [None]
        me, nav = task(), nav_for()
        nav_holder[0] = nav
        nav.flight.height = 177.
        nav.walk.side_effect = blocked
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True), \
                patch.object(KiboRouteTask, "_backfill_terrain", return_value=((), 90.)):
            ok, why = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(100., 0.)]),
                                                    lambda: fix(0., 0.), Mock(), True)
        self.assertEqual((ok, why), (False, "路上有东西挡着"))
        self.assertEqual(nav.flight.height, 0.)
        self.assertEqual(nav.flight.target, 50.)

    def test_normal_run_backfill_is_unchanged(self):
        (ok, _), nav, seen, probe, planner = self.run_point(False)
        self.assertTrue(ok)
        planner.assert_not_called()
        self.assertEqual((seen["target"], seen["probe"]), (50., probe))
        self.assertEqual(len(seen["route"].waypoints), 1)

    def test_contact_failure_in_normal_run_keeps_the_estimate(self):
        me, nav = task(), nav_for()
        nav.flight.height = 77.
        nav.walk.side_effect = lambda *a, **k: nav.on_skip()
        with patch("src.kibo.planner.flight_edge_check", return_value=lambda *_: True):
            ok, _ = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(100., 0.)]),
                                                  lambda: fix(0., 0.), Mock())
        self.assertFalse(ok)
        self.assertEqual(nav.flight.height, 77.)


class RealTakeoffTests(unittest.TestCase):
    """抬高的巡航目标确实进了普通跑图的起飞和巡航控制（不另起一套）。"""
    def test_takeoff_and_cruise_use_the_raised_target(self):
        flight = FlightHeight(50.)
        flight.target = 90.
        flight.height = 40.
        # 起飞：takeoff_goal = max(target, floor)
        self.assertEqual(max(flight.target, flight.floor), 90.)
        # 巡航：靠近目标时 coverage 会放开保底，但不会放开巡航目标
        self.assertGreater(flight.correction(0, False, True), 0.)
        flight.height = 95.
        self.assertEqual(flight.correction(0, False, True), 0.)


if __name__ == "__main__":
    unittest.main()
