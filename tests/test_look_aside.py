"""路上看到像特殊奇波、没看准的，当场拐过去看一眼（docs/spec/special-kibo.md「当场拐过去看一眼」）。"""
from contextlib import contextmanager
import math
import tempfile
import types
import unittest
from math import dist
from pathlib import Path
from unittest.mock import Mock, patch

from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import goto, kibo_marks, no_go, planner, scan_range
from src.kibo.kibo_marks import KiboMarks
from src.kibo.map_service import MapService
from src.kibo.records import LOOSE
from src.kibo.route import Route, Stuck, Waypoint
from src.tasks import look_aside, route_catch
from src.tasks.KiboRouteTask import FOLLOW_SWITCH, FULL_MAP, LOOK_ASIDE, KiboRouteTask
from src.tasks.look_aside import AHEAD_M, MOST_S, OFF_M, STAND_M, TIMES, Aside, Looker

NOON, SPEED = 1_798_257_600., 8.        # 北京时间 2026-12-26 12:00；坐骑每秒飞几米


class Field(unittest.TestCase):
    """一张空地：一个像素一米。飞行、钟、标记都是假的。"""

    def setUp(self):
        self.t, self.wall, self.bosses, self.allowed, self.high = 0., NOON, [], lambda a, b: True, lambda x, z: 10.
        self.fix = types.SimpleNamespace(located=True, region="fls", x=0., y=0., m_per_px=1., mounted=True)
        self.likely, self.sure, self.log, self.flew, self.rows, self.order = [], [], [], [], [], []
        self.see = lambda: None                  # 每一眼以前叫一次
        marks = types.SimpleNamespace(likely=lambda region: [dict(one) for one in self.likely if one["region"] == region],
                                      marks=lambda region: [dict(one) for one in self.sure if one["region"] == region], clock=lambda: self.wall + self.t)
        ground = types.SimpleNamespace(data=types.SimpleNamespace(world=lambda x, y: (x, y), surface=types.SimpleNamespace(at=lambda x, z: self.high(x, z))))
        self.nav = types.SimpleNamespace(floor_follow=True, exact_source=lambda region: ground)
        self.task = task = KiboRouteTask.__new__(KiboRouteTask)
        task.log_info = lambda message, **more: self.log.append(message)
        task.config = {"路线来源": FULL_MAP, LOOK_ASIDE: True}
        task.sleep, task._hold_forward, task._state = self.sleep, lambda on: self.order.append("按着" if on else "松开前进"), lambda: self.fix
        task._recorder = types.SimpleNamespace(flight=lambda **row: self.rows.append(row), still=lambda *_: None)
        task._fly_approach, task._check_approach, task._camera_leveled = self.fly, lambda *_, **__: self.order.append("看连线"), True
        self.enterContext(patch.object(KiboRouteTask, "frame", None))
        self.looker = Looker(task, self.nav, lambda: self.fix, marks=marks, clock=lambda: self.t)
        self.looker.ahead = lambda: [Waypoint(1000., 0.)]
        self.route = Route("r", "fls", [Waypoint(1000., 0.), Waypoint(2000., 0.)], actions=[dict(t=0.)])
        self.enterContext(patch.object(look_aside, "_wall", lambda: self.wall + self.t))
        self.enterContext(patch.object(planner, "flight_edge_check", lambda region, scale, rocks=True: (lambda a, b: self.allowed(a, b)) if not rocks else self.fail("山石归真实地形管，不问老的障碍图")))
        self.enterContext(patch.object(goto, "_grounds", lambda region: self.bosses))
        self.enterContext(patch.object(no_go, "walled_off", lambda region, x, y: False))
        self.enterContext(patch.object(no_go, "zones", lambda region, scale, by_land=False, enter=False: []))
        self.enterContext(patch.object(goto, "inside", lambda *_: True))
        self.enterContext(patch.dict(goto.METERS_PER_PIXEL, fls=1.))

    def sleep(self, seconds):
        self.t += seconds

    def fly(self, nav, route, index, bends, visit, progress):
        """照直飞过去，每半秒看一眼。visit 说停就停。"""
        self.flew.append((tuple(bends), route.actions, route.replay, self.task.glancing, vars(self.task).get("_by_terrain")))
        for to in bends:
            while (left := dist((self.fix.x, self.fix.y), to)) > 1.:
                step = min(1., SPEED / 2 / left)
                self.fix.x, self.fix.y, self.t = self.fix.x + (to[0] - self.fix.x) * step, self.fix.y + (to[1] - self.fix.y) * step, self.t + .5
                self.see()
                if visit(self.fix):
                    return

    def mark(self, x=0., y=60., name="一", ago=0., **more):
        """像特殊奇波的一条。加上认图标的固定偏差：where() 会扣掉。"""
        from src.kibo.snap import ICON_PX
        one = dict(id=name, region="fls", x=x + ICON_PX[0], y=y + ICON_PX[1], first=self.wall + self.t - ago - 5, last=self.wall + self.t - ago, precise_hits=0, **more)
        self.likely.append(one)
        return one

    @staticmethod
    def mark_at(x, y):
        from src.kibo.snap import ICON_PX
        return dict(x=x + ICON_PX[0], y=y + ICON_PX[1])

    def turned(self, t=1.):
        self.t += t
        try:
            self.looker.look(self.fix)
        except Aside:
            return True
        return False


class TurningTests(Field):
    def test_turns_when_abeam(self):
        self.mark()
        with self.assertRaises(Aside):
            self.looker.look(self.fix)
        self.assertFalse(issubclass(Aside, (RuntimeError, ValueError, OSError)), "不然会被当成这一段飞坏了")
        self.assertEqual(1, self.looker.times)
        self.assertFalse(self.turned(), "同一只这一趟只拐一次")

    def test_waits_while_the_route_itself_gets_closer(self):
        """20261227_040733 那只叶冠驼：离 56 米就像真的了，航线接着飞四秒就从它旁边过。这种不拐。"""
        self.mark(x=60.)
        self.assertFalse(self.turned(), "前面正好从它头顶过")
        self.likely.clear()
        self.mark(x=60., y=50.)
        self.assertFalse(self.turned(), "还会再近二十多米")
        self.fix.x = 55.
        self.assertTrue(self.turned(), "最近的时候了，还是没看清")

    def test_only_looks_so_far_ahead(self):
        self.looker.ahead = lambda: [Waypoint(AHEAD_M, 0.), Waypoint(AHEAD_M, 60.), Waypoint(0., 60.)]
        self.mark()
        self.assertTrue(self.turned(), "绕一大圈才回来的不算，早看早提醒")

    def test_too_far_or_too_old(self):
        self.mark(y=OFF_M + 1)
        self.mark(name="早先几趟的", ago=look_aside.FRESH_S + 5)
        self.assertFalse(self.turned())
        self.assertEqual(0, self.looker.times)

    def test_four_times_at_most(self):
        for k in range(TIMES + 2):
            self.mark(name=str(k))
        self.assertEqual([True] * TIMES + [False] * 2, [self.turned() for _ in range(TIMES + 2)])

    def test_only_on_the_real_route(self):
        self.mark()
        self.looker.ahead = None
        self.assertFalse(self.turned(), "绕路、传送、补漏的时候")
        self.looker.ahead = lambda: [Waypoint(1000., 0.)]
        for more in (dict(located=False), dict(m_per_px=None), dict(mounted=False), dict(mounted=None)):
            with self.subTest(more):
                fix = types.SimpleNamespace(**{**vars(self.fix), **more})
                self.t += 1
                self.looker.look(fix)
        self.assertEqual(0, self.looker.times)

    def test_places_it_does_not_go(self):
        """首领的圈、边界、禁飞区、空气墙、陡坡：不拐，也不占次数。换个地方看能去了，照样去。"""
        self.mark()
        spots = dict(
            首领=lambda: self.bosses.append(((0., 60.), 40.)), 半路上的首领=lambda: self.bosses.append(((10., 25.), 9.)),
            禁飞区=lambda: setattr(self, "allowed", lambda a, b: a == b), 陡坡=lambda: setattr(self, "high", lambda x, z: 10. + z),
            没有地形的格子=lambda: setattr(self, "high", lambda x, z: None))
        for name, build in spots.items():
            with self.subTest(name):
                self.bosses.clear()
                self.allowed, self.high = lambda a, b: True, lambda x, z: 10.
                build()
                self.looker._maps.clear()
                self.assertFalse(self.turned())
        self.bosses.clear()
        self.allowed, self.high = lambda a, b: True, lambda x, z: 10.
        for name in ("walled_off", "inside"):
            with self.subTest(name), patch.object(no_go if name == "walled_off" else goto, name, lambda *_: name == "walled_off"):
                self.looker._maps.clear()
                self.assertFalse(self.turned())
        self.assertEqual(0, self.looker.times)
        self.assertTrue(self.turned())

    def test_no_terrain_no_turn(self):
        self.mark()
        self.nav.exact_source = lambda region: None
        self.assertFalse(self.turned())

    def test_not_around_four_in_the_morning(self):
        self.assertEqual(route_catch.NIGHT, look_aside.NIGHT)
        self.mark()
        base = NOON + 16 * 3600                                      # 第二天凌晨 4 点
        for minutes, want in ((-6, True), (-5, False), (0, False), (9, False), (10, True)):
            with self.subTest(minutes):
                self.looker.met.clear()
                self.likely.clear()
                self.wall = base + minutes * 60 - self.t - 1
                self.mark()
                self.assertEqual(want, self.turned())

    def test_the_real_ones_from_the_last_runs(self):
        """12-24 到 12-27 几趟整图里头一回像真的那一刻：人在哪、它在哪、后面几个航点。除了马上会从旁边飞过的那只，都够得着。"""
        runs = (("fls", (1704, 5804), (1945, 5709), ((1516, 6415), (1298, 6593))),
                ("fls", (5574, 2044), (5698, 2093), ((5623, 2005), (5675, 1874), (5689, 1862), (5780, 1691))),
                ("fls", (3536, 6014), (3370, 5960), ((3592, 6392), (3326, 6907))),
                ("fls", (3552, 6140), (3334, 6157), ((3592, 6392), (3326, 6907))),
                ("fls", (5252, 2300), (5278, 2435), ((5438, 2259), (5454, 2242), (5623, 2005))),
                ("fls", (5664, 1908), (5879, 2062), ((5675, 1874), (5689, 1862), (5780, 1691), (6041, 1775), (6665, 1626))),
                ("fls", (2630, 5582), (2532, 5824), ((2790, 5725), (3230, 5261))),
                ("fls", (6036, 1772), (5983, 1981), ((6665, 1626), (7000, 1339))),
                ("fls", (6280, 1704), (6156, 1808), ((6665, 1626), (7000, 1339))))
        for region, here, spot, points in runs:
            with self.subTest(spot):
                scale, way = METERS_PER_PIXEL[region] if region != "fls" else self.real_scale, [Waypoint(*p) for p in points]
                gap = dist(here, spot) * scale
                self.assertLessEqual(gap, OFF_M)
                self.assertGreater(look_aside.nearest(spot, here, way, scale), gap - look_aside.CLOSER_M, "已经是最近的时候了")
        scale = METERS_PER_PIXEL["xysg"]
        camel = look_aside.nearest((3575, 1634), (3730, 1482), [Waypoint(3698, 1518), Waypoint(3385, 1579)], scale)
        self.assertLess(camel, dist((3575, 1634), (3730, 1482)) * scale - look_aside.CLOSER_M, "四秒后自己看准的那只，不拐")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.real_scale = METERS_PER_PIXEL["fls"]


class GoingTests(Field):
    def go(self, visit=lambda sample: False, **mark):
        self.one = self.mark(**mark)
        self.assertTrue(self.turned())
        self.began = self.t
        return self.looker.go(self.nav, self.route, visit)

    def close(self, metres=43., hits=3, **more):
        """离它这么近以后，小地图上的图标就看准了。"""
        def see():
            if dist((self.fix.x, self.fix.y), (0., 60.)) <= metres:
                one = next((one for one in self.sure if one["id"] == "一"), None) or self.sure.append({**self.one, **more}) or self.sure[-1]
                one["precise_hits"] += 1
                one["last"] = self.wall + self.t
        self.see = see

    def test_goes_closer_and_comes_away_as_soon_as_it_is_sure(self):
        self.close()
        self.assertTrue(self.go())
        (bends, actions, replay, glancing, terrain), = self.flew
        self.assertAlmostEqual(STAND_M, dist(bends[0], (0., 60.)), delta=.1)
        self.assertEqual(([], True, True, True), (actions, replay, glancing, terrain), "没有录过的升降，按真实地形飞")
        self.assertLess(self.t - self.began, 5., "看准两眼就不再往前飞")
        self.assertEqual((1, False, False), (self.looker.seen, self.task.glancing, vars(self.task)["_by_terrain"]))
        self.assertEqual("松开前进", self.order[-1])
        row, = self.rows
        self.assertEqual(("一", 1, 60, True, ""), tuple(row[key] for key in ("glance", "glance_nth", "glance_m", "glance_ok", "glance_why")))
        self.assertIn("看清了，是特殊奇波", self.log[-1])

    def test_nothing_there(self):
        """飞到了还是没有：停着再看一小会儿就走，标记不动，跑完照旧回头看。"""
        self.assertFalse(self.go())
        self.assertLess(self.t - self.began, 12.)
        self.assertGreaterEqual(self.t - self.began, 40 / SPEED + look_aside.STARE_S)
        self.assertEqual(0, self.looker.seen)
        self.assertIn("跑完再回头看一眼", self.log[-1])

    def test_never_longer_than_said(self):
        slow = self.fly

        def crawl(*args):
            with patch(f"{__name__}.SPEED", .5):
                slow(*args)
        self.task._fly_approach = crawl
        self.assertFalse(self.go())
        self.assertLessEqual(self.t - self.began, MOST_S + 1.)

    def test_stuck_on_the_way(self):
        def stuck(*_):
            raise RuntimeError("画线航点受阻，停止本次扫线")
        self.task._fly_approach = stuck
        self.assertFalse(self.go())
        self.assertEqual("画线航点受阻，停止本次扫线", self.rows[0]["glance_why"])
        self.assertFalse(self.task.glancing)

    def test_the_star_next_to_it_is_not_it(self):
        """旁边早就看准的那颗又亮了，不算看清了这一只。拐过来以后才冒出来的算。"""
        def see():
            self.sure[:] = [dict(id="旁边", region="fls", first=first, last=self.wall + self.t, precise_hits=9, x=30., y=60.)]
        self.see, first = see, NOON - 600
        self.assertFalse(self.go())
        self.setUp()
        self.see, first = see, NOON + 2
        self.assertTrue(self.go())

    def test_found_and_stop(self):
        self.assertTrue(self.go(visit=lambda sample: True))
        self.assertTrue(self.looker.halt)

    def test_paused_or_signed_out_goes_straight_out(self):
        from src.kibo.game_launcher import LaunchPaused

        def out(*_):
            raise LaunchPaused("跑图已停止或授权已撤销")
        self.task._fly_approach = out
        with self.assertRaises(LaunchPaused):
            self.go()
        self.assertFalse(self.task.glancing)

    def test_back_to_the_line_so_nothing_is_missed(self):
        """飞回断开那一处再往前，不抄近路去下一个点：中间那一截还没扫。"""
        self.go()
        self.flew.clear()
        self.assertTrue(self.looker.back(self.nav, self.route, lambda sample: False))
        (bends, *_), = self.flew
        self.assertEqual([(0., 0.)], [tuple(round(v, 3) for v in at) for at in bends])
        self.assertEqual("看连线", self.order[-1], "再看去下一个点的连线让不让飞")
        self.assertEqual(("", False), (self.task.catching, self.task.glancing), "没有去抓，界面不能写正在去抓")

    def test_joins_further_on_if_it_drifted_forward(self):
        self.go(x=0.)
        self.fix.x = 35.
        self.looker.back(self.nav, self.route, lambda sample: False)
        self.assertEqual((35., 0.), self.flew[-1][0][0])

    def test_the_way_it_came_when_the_short_way_is_shut(self):
        self.go()
        self.fix.x, self.allowed = 35., lambda a, b: b != (35., 0.)
        self.looker.back(self.nav, self.route, lambda sample: False)
        self.assertEqual((0., 0.), self.flew[-1][0][0])

    def test_cannot_get_back(self):
        self.go()

        def shut(*_, **__):
            raise RuntimeError("存在障碍")
        self.task._check_approach = shut
        self.assertFalse(self.looker.back(self.nav, self.route, lambda sample: False))
        self.assertIn("看完以后接不上原来的路线，传送过去接着跑：存在障碍", self.log)


class MarkerTests(Field):
    """小地图图标给别的图标盖住了，画面上它头上的标记却看得清清楚楚（玩家 2026-12-30：28 米外，三次路过都没报）。"""
    go = GoingTests.go

    def setUp(self):
        super().setUp()
        self.keen, self.shown = [], lambda gap: None              # shown：离它这么近时画面上的标记推出来在哪、说不出在哪是 ()、看不到是 None
        self.at = (0., 60.)

        @contextmanager
        def looking():
            self.keen.append("专门看")
            yield
            self.keen.append("看完了")
        self.enterContext(patch.object(MapService, "looking", looking))
        self.enterContext(patch.object(MapService, "floating", lambda: None if (seen := self.shown(self.gap())) is None else ("fls", round(self.gap()), seen or None)))

    def gap(self):
        return dist((self.fix.x, self.fix.y), self.at)

    def spots(self, metres, at=None, **more):
        """离它这么近以后，照头上的标记算看到了：一直没有近处看准。标记挪到推出来的地方。"""
        self.at = at or self.at

        def see():
            if self.gap() <= metres:
                self.likely.clear()
                self.sure[:] = [{**self.one, **self.mark_at(*self.at), "spotted": self.wall + self.t, "last": self.wall + self.t, "radius": 15., **more}]
        self.see = see

    def test_the_marker_counts_but_it_still_goes_up_close(self):
        """照标记看到了，不马上走：再飞近一点，图标多半就看准了，位置准得多。"""
        self.spots(55.)
        self.assertTrue(self.go())
        self.assertAlmostEqual(STAND_M, dist((self.fix.x, self.fix.y), (0., 60.)), delta=1.1)
        self.assertLess(self.t - self.began, 40 / SPEED + look_aside.STARE_S + 2.)
        self.assertEqual((1, True), (self.looker.seen, self.rows[0]["glance_ok"]))
        self.assertIn("看到它头上的标记了", self.log[-1])
        self.assertEqual(["专门看", "看完了"], self.keen)

    def test_up_close_is_still_better(self):
        self.spots(55., precise_hits=2)
        self.assertTrue(self.go())
        self.assertLess(self.t - self.began, 3., "近处看准了就不再往前飞")
        self.assertIn("看清了", self.log[-1])

    def test_goes_where_the_marker_says(self):
        """先前猜的地方差了四十米：标记推出来在别处，改飞过去。"""
        self.spots(75., at=(40., 60.))
        self.assertTrue(self.go())
        self.assertAlmostEqual(STAND_M, self.gap(), delta=1.1)
        self.assertEqual(2, len(self.flew))

    def test_does_not_turn_away_while_it_can_still_see_it(self):
        """到了，标记还在画面里、眼数还没凑够：不扭头就走，朝标记那处再飞过去，凑够了才走。"""
        self.shown, self.at = lambda gap: (0., 60., 20.) if gap < 45 else None, (0., 60.)
        self.spots(5.)
        self.assertTrue(self.go())
        self.assertLess(self.gap(), 6.)
        self.assertEqual(2, len(self.flew))

    def test_not_for_ever(self):
        """标记一直在、就是说不清：到时限为止，还算没看清。"""
        self.shown = lambda gap: ()
        self.assertFalse(self.go())
        self.assertGreater(self.t - self.began, 40 / SPEED + look_aside.STARE_S + 5.)
        self.assertLessEqual(self.t - self.began, MOST_S + 1.)

    def test_not_past_where_it_may_fly(self):
        """标记那处在首领的圈里：不飞过去，就在这里看到时限。"""
        self.shown = lambda gap: (0., 60., 20.)
        self.bosses.append(((0., 60.), 8.))
        with patch.object(self.looker, "why_not", side_effect=lambda *a, aim=None: "首领的领地里" if aim else ""):
            self.assertFalse(self.go())
        self.assertEqual(1, len(self.flew))

    def test_the_marker_of_a_star_he_already_has_does_not_keep_it(self):
        """旁边那颗星早就标准了，它的标记一百米外都看得到：看完要看的那处就走，不朝它飞、不守着它。"""
        star = dict(id="早先的星", region="fls", **self.mark_at(30., 90.), first=NOON - 900, last=NOON - 900)
        for name, more in (("近处看准的", dict(precise_hits=9)), ("早先照标记看到的", dict(precise_hits=0, spotted=NOON - 900))):
            with self.subTest(name):
                self.setUp()
                self.sure[:], self.shown = [{**star, **more}], lambda gap: (31., 88., 10.)
                self.assertFalse(self.go())
                self.assertEqual(1, len(self.flew))
                self.assertLess(self.t - self.began, 40 / SPEED + look_aside.STARE_S + 2.)
        self.setUp()
        self.sure[:], self.shown = [{**star, "precise_hits": 9, "mine": {"how": "caught"}}], lambda gap: (31., 88., 10.)
        self.go()
        self.assertEqual(2, len(self.flew), "那一只已经抓走了，标记还在：是又来的一只，照样飞过去看")

    def test_found_by_the_marker_and_stop(self):
        self.spots(55.)
        self.assertTrue(self.go(visit=lambda sample: bool(self.sure)))
        self.assertTrue(self.looker.halt)


class BackfillTests(unittest.TestCase):
    """跑完专程去看一只没看清的：到了猜的地方，画面上还看得见它的标记，就不转头去下一处。"""

    def setUp(self):
        from tests.test_backfill_terrain import nav_for, task
        self.t, self.wall, self.seen, self.where, self.flew, self.keen = 0., NOON, [], (0., 0.), [], False
        self.unclear = [dict(id="远处的", region="xysg", x=900., y=0., first=NOON - 900), dict(id="老问号", region="xysg", x=101., y=1., first=NOON - 900)]
        marks = types.SimpleNamespace(likely=lambda region: self.unclear, marks=lambda region: self.seen, clock=lambda: self.wall + self.t)
        self.enterContext(patch.object(KiboMarks, "shared", return_value=marks))
        self.enterContext(patch.dict(Looker.__init__.__kwdefaults__, clock=lambda: self.t))
        self.enterContext(patch.object(MapService, "floating", lambda: ("xysg", 34, (100., 40., 10.)) if self.shown() else None))
        self.enterContext(patch.object(planner, "flight_edge_check", lambda *_, **__: lambda a, b: True))
        self.enterContext(patch.object(Looker, "why_not", lambda *_, **__: ""))
        self.enterContext(patch.object(Looker, "_way", lambda _self, region, here, aim, scale: [aim]))
        self.task, self.nav, self.shown = task(), nav_for(), lambda: True
        self.nav.floor_follow, self.nav.exact_source = True, lambda region: "地面"
        self.nav.walk.side_effect = self.walk
        self.task.sleep.side_effect = self.sleep

    def sleep(self, seconds):
        self.t += seconds

    def walk(self, route, laps, visit, *_, **__):
        for point in route.waypoints:
            self.flew.append((point.x, point.y))
            self.t, self.where = self.t + dist(self.where, self.flew[-1]) / SPEED, self.flew[-1]
            visit(self.state())

    def state(self):
        return types.SimpleNamespace(located=True, region="xysg", x=self.where[0], y=self.where[1], mounted=True, m_per_px=1.)

    def go(self, on=True, visit=lambda sample: False):
        with KiboRouteTask._seek(self.task, on and "xysg", Waypoint(100., 0.)):
            return KiboRouteTask._backfill_point(self.task, self.nav, Route("补飞 没看清的特殊奇波", "xysg", [Waypoint(100., 0.)]), self.state, visit, True)

    def test_follows_the_marker_until_it_counts(self):
        def visit(sample):
            if self.where == (100., 40.) and not self.seen:
                self.seen = [dict(id="新", region="xysg", x=100., y=40., first=self.wall + self.t, last=self.wall + self.t, spotted=self.wall + self.t)]
        self.assertEqual((True, "已到达"), self.go(visit=visit))
        self.assertEqual([(100., 0.), (100., 40.)], self.flew)
        self.assertLess(self.t, 140 / SPEED + 2., "照标记看到了、人也到跟前了，就走")

    def test_stays_only_so_long(self):
        self.go()
        self.assertGreater(self.t, 100 / SPEED + look_aside.STAY_S - 1.)
        self.assertLess(self.t, 140 / SPEED + look_aside.STAY_S + 1.)

    def test_seen_up_close_is_enough(self):
        """地图上早就画着的那处问号，飞过去近处看准了：标记还在画面里也马上走，不多等二十秒。"""
        def visit(sample):
            self.seen = [dict(id="老问号", region="xysg", x=100., y=0., first=NOON - 900, last=self.wall + self.t, precise_hits=5)]
        self.go(visit=visit)
        self.assertEqual(([(100., 0.)], 100 / SPEED), (self.flew, self.t))

    def test_another_one_seen_on_the_way_is_not_this_one(self):
        """半路上看准的是早先另一处问号：这一处还没看清，标记又还在，照旧留下来看。"""
        def visit(sample):
            self.seen = [dict(id="远处的", region="xysg", x=900., y=0., first=NOON - 900, last=self.wall + self.t, precise_hits=5)]
        self.go(visit=visit)
        self.assertEqual([(100., 0.), (100., 40.)], self.flew)

    def test_a_star_he_already_has_does_not_keep_it(self):
        self.seen = [dict(id="早先的星", region="xysg", x=100., y=45., first=NOON - 900, last=NOON - 900, precise_hits=9)]
        self.go()
        self.assertEqual(([(100., 0.)], 100 / SPEED), (self.flew, self.t))

    def test_stays_at_the_mouth_of_a_cave(self):
        """那处在山洞里：先飞到洞口。洞里那只的标记隔着山也看得到，照着飞就离开洞口了，再往里飞会撞上。"""
        from src.kibo import caves
        from src.tasks import cave_hands
        cave, at = types.SimpleNamespace(name="洞", walled=False), []

        def sweep(task, nav, state, visit, cave, outside):
            task._cave_swept.add(cave.name)
            at.append((outside(Waypoint(50., 0., scan=False, mount=True)), self.where))
            return ""
        self.task._cave_swept = set()
        with patch.object(caves, "way_in", lambda *_, **__: cave), patch.object(caves, "version_of", lambda _: "1"), patch.object(cave_hands, "sweep", sweep):
            self.assertEqual((True, "已到达"), self.go())
        self.assertEqual([("", (50., 0.))], at)

    def test_leaves_as_before(self):
        """看不到标记的、不是专程去看的，照旧到了就走。"""
        self.shown = lambda: False
        self.go()
        self.shown = lambda: True
        self.where, self.t = (0., 0.), 0.
        self.go(on=False)
        self.assertEqual([(100., 0.)] * 2, self.flew)
        self.assertEqual(100 / SPEED, self.t)

    def test_the_marker_counts_only_meanwhile(self):
        screen = types.SimpleNamespace(keen=0)
        with patch.dict("sys.modules", apmap_app=types.SimpleNamespace(kibo_screen=screen)):
            with KiboRouteTask._seek(self.task, "xysg", Waypoint(100., 0.)):
                self.assertEqual(1, screen.keen)
            with KiboRouteTask._seek(self.task, "", Waypoint(100., 0.)):
                self.assertEqual(0, screen.keen)
        self.assertEqual(0, screen.keen)
        self.assertIsNone(self.task._seeking)


class RecordTests(unittest.TestCase):
    """照头上的标记算看到了的：记下来、说一声、「发现了就停」也认；后来近处看准了，再写一回，位置换成准的。"""

    def setUp(self):
        from src.kibo.run_summary import RunSummary
        self.mark = dict(id="它", region="xysg", x=10., y=20., edge=True, source="照画面标记推的位置", radius=18., precise_hits=0, onscreen=3, spotted=99., last=99.)
        self.enterContext(patch.object(KiboMarks, "shared", return_value=types.SimpleNamespace(marks=lambda *_, **__: [self.mark], clock=lambda: 100.)))
        self.task = Mock(config={"发现后": "记录并停止"}, _run_summary=RunSummary(), _kibo_recorded=set(), hunt=None, _route_locator=None, _catcher=None)

    def check(self):
        return KiboRouteTask._check_kibo(self.task, types.SimpleNamespace(located=True, region="xysg", x=0., y=0., m_per_px=1., special_kibo=False), types.SimpleNamespace(name="补飞"))

    def test_recorded_once_and_again_when_seen_up_close(self):
        self.assertTrue(self.check())
        self.task.book.add.assert_called_once()
        more = self.task.book.add.call_args.kwargs
        self.assertEqual((18., LOOSE), (more["accuracy_m"], more["snap"]), "位置是推的，不拿它去对刷新点")
        self.assertIn("可能差 18 米", self.task.log_info.call_args.args[0])
        self.assertTrue(self.task.log_info.call_args.kwargs["notify"])
        (_, _, how), = self.task._run_summary.maps["xysg"].sightings.values()
        self.assertIn("它头上的标记", how)
        self.assertFalse(self.check(), "一只只说一回")
        self.mark.update(precise_hits=2, edge=False, radius=8, source="小地图图标推算", snap={"id": 5})
        self.task.book.add.return_value = None                    # 并进了刚才那一条
        self.assertFalse(self.check())
        self.assertEqual({"id": 5}, self.task.book.add.call_args.kwargs["snap"])
        self.assertEqual(2, self.task.book.add.call_count)

    def test_not_the_loops_doing(self):
        """跑图时照标记标上的，后来在群落循环里又看到：它是当天就在的，不能写成循环里刷出来的，不然机会会算高。"""
        self.task.hunt = types.SimpleNamespace(port=types.SimpleNamespace(known=set(), opened=self.mark["spotted"] + 60.))          # 标上以后才开工的
        self.mark.update(precise_hits=2, edge=False, radius=8, source="小地图图标推算")
        self.check()
        self.assertEqual("apmap_notice", self.task.book.add.call_args.args[4])
        self.mark.pop("spotted")
        self.task._kibo_recorded.clear()
        self.check()
        self.assertEqual("hunt", self.task.book.add.call_args.args[4], "没有先标过的照旧")


class WideTests(Field):
    """扫描范围三百米：看到的常在两百米外，按多花几秒算，不按离多远算。"""

    def setUp(self):
        super().setUp()
        self.enterContext(scan_range.pretend(300))

    def finish(self):
        self.looker.ahead = None
        self.looker.finish(self.nav, self.route, lambda sample: False)
        return [bends[-1] for bends, *_ in self.flew]

    def test_what_it_costs(self):
        now, best = look_aside.detour((0., 0.), (0., 110.), [Waypoint(0., 90.)], 1.)
        self.assertEqual((2 * 90 / 9 + 4, 4.), (now, best), "接着飞到头，它就在跟前，看完也不用飞回来")
        self.assertEqual((14., 14.), look_aside.detour((0., 0.), (0., 110.), [], 1.))
        now, best = look_aside.detour((0., 0.), (0., 110.), [Waypoint(1000., 0.)], 1.)
        self.assertEqual(now, best, "越飞越远：要拐就现在")

    def test_turns_when_it_saves_time(self):
        self.mark(y=150.)
        self.assertTrue(self.turned(), "一百米以外的也拐")
        self.mark(y=260., name="太远")
        self.assertFalse(self.turned(), "来回要一分钟，不如跑完再传送过来")

    def test_waits_for_a_better_place(self):
        self.mark(y=150.)
        self.looker.ahead = lambda: [Waypoint(0., 120.)]
        self.assertFalse(self.turned(), "这一段飞到头就在它旁边")

    def test_waits_until_it_knows_where(self):
        self.mark(y=150., radius=90.)
        self.assertFalse(self.turned(), "方向上有好几处，再飞一会儿就分得清")
        self.likely[0]["radius"] = 12.
        self.assertTrue(self.turned())

    def test_at_the_end_it_goes_without_coming_back(self):
        """飞到头了反正要传送走：两百多米外的、还说不准在哪的也顺路去看；一只看完接着看下一只，近的先去。"""
        self.mark(y=260., name="远", radius=90.)
        self.mark(y=-100., name="近")
        self.mark(y=700., name="太远")
        spots = self.finish()
        self.assertEqual([(0., -80.), (0., 240.)], [tuple(round(v) for v in at) for at in spots])
        self.assertEqual({"远", "近"}, self.looker.met)

    def test_at_a_hundred_metres_nothing_is_new(self):
        self.mark()
        with scan_range.pretend(100):
            self.assertEqual([], self.finish())

    def test_not_at_the_end_when(self):
        for name, build in dict(没骑着=lambda: setattr(self.fix, "mounted", False), 认不出=lambda: setattr(self.fix, "located", False),
                                 看过了=lambda: self.looker.met.add("一"), 次数用完=lambda: setattr(self.looker, "times", look_aside.WIDE_TIMES),
                                 四点前后=lambda: setattr(self, "wall", NOON + 16 * 3600), 该停了=lambda: setattr(self.looker, "halt", True)).items():
            with self.subTest(name):
                self.setUp()
                build()
                self.mark()
                self.assertEqual([], self.finish())

    def test_what_to_catch_comes_first(self):
        """看清了、说好去抓的，先回去抓眼前这只，别的等抓完再看。"""
        self.mark(y=60.)
        self.mark(y=-90., name="二")
        self.task._catcher = types.SimpleNamespace(queue=["一只"])
        self.assertEqual(1, len(self.finish()))

    def test_follows_a_better_guess(self):
        """半路上方向越看越准，它其实在另一处：改飞过去，不白跑一趟。"""
        self.mark(y=150.)
        self.assertTrue(self.turned())

        def see():
            if self.fix.y > 40.:
                self.likely[0].update(self.mark_at(90., 150.))
        self.see = see
        self.looker.go(self.nav, self.route, lambda sample: False)
        self.assertEqual(2, len(self.flew))
        self.assertAlmostEqual(STAND_M, dist(self.flew[-1][0][-1], (90., 150.)), delta=.2)
        self.assertEqual("", self.rows[0]["glance_why"])

    def test_gives_up_when_the_better_guess_is_out_of_bounds(self):
        self.mark(y=150.)
        self.assertTrue(self.turned())
        self.bosses.append(((90., 150.), 40.))
        self.looker._maps.clear()
        self.see = lambda: self.likely[0].update(self.mark_at(90., 150.))
        self.looker.go(self.nav, self.route, lambda sample: False)
        self.assertEqual(1, len(self.flew))
        self.assertIn("首领的领地里", self.rows[0]["glance_why"])

    def test_around_a_boss(self):
        """连线要从首领的领地里过的，先拐一下，回来也照样拐。"""
        self.bosses.append(((5., 75.), 25.))
        self.mark(y=170.)
        self.assertTrue(self.turned())
        self.looker.go(self.nav, self.route, lambda sample: False)
        bends = self.flew[0][0]
        self.assertEqual(2, len(bends))
        for a, b in zip([(0., 0.), *bends], bends):
            self.assertFalse(goto._crossed(self.bosses, 1., a, b))
        self.flew.clear()
        self.looker.back(self.nav, self.route, lambda sample: False)
        self.assertEqual(2, len(self.flew[0][0]))
        self.assertEqual((0., 0.), self.flew[0][0][-1])

    def test_no_way_back_is_told_not_flown(self):
        """看完了，照直回去、绕一下回去都要穿过不许飞的地方：不飞，交给传送。"""
        self.mark(y=170.)
        self.assertTrue(self.turned())
        self.looker.go(self.nav, self.route, lambda sample: False)
        self.bosses.append(((0., 75.), 25.))
        self.looker._maps.clear()
        self.flew.clear()
        with patch.object(goto, "around", return_value=None):
            self.assertIs(False, self.looker.back(self.nav, self.route, lambda sample: False))
        self.assertEqual([], self.flew)

    def test_lost_at_the_end_is_not_flown_straight_back(self):
        """看完那一刻认不出位置：来的那条可能拐过弯，不照直飞回去，交给接下去的等定位、再查。"""
        self.mark(y=170.)
        self.assertTrue(self.turned())
        self.looker.go(self.nav, self.route, lambda sample: False)
        self.flew.clear()
        self.fix.located = False
        self.assertIsNone(self.looker._join(self.route))
        with scan_range.pretend(100):
            self.assertEqual(self.looker.due[2], self.looker._join(self.route))

    def test_a_better_guess_too_far_off_is_left_for_later(self):
        self.mark(y=100.)
        self.assertTrue(self.turned())
        self.see = lambda: self.likely[0].update(self.mark_at(0., 900.))
        self.looker.go(self.nav, self.route, lambda sample: False)
        self.assertEqual(1, len(self.flew))
        self.assertIn("更远的地方", self.rows[0]["glance_why"])

    def test_a_better_guess_close_by_is_worth_the_last_stretch(self):
        """飞了半天快到了，它其实再过去几十米：路上花掉的不算在里面，接着去看。"""
        self.enterContext(scan_range.pretend(500))
        self.mark(y=380.)
        self.looker.due = self.likely[0], (0., 380.), (0., 0.), 1.
        self.assertEqual("", self.looker.why_not("fls", (0., 0.), (0., 380.), 1.))

        def see():
            if self.fix.y > 330.:
                self.likely[0].update(self.mark_at(30., 410.))
        self.see = see
        self.looker.go(self.nav, self.route, lambda sample: False)
        self.assertEqual((2, ""), (len(self.flew), self.rows[0]["glance_why"]))

    def test_climbing_counts(self):
        """去的路上要多升一百来米的，算上爬升就不比跑完再来省了；要去的，多给爬升的时间。"""
        self.mark(y=150.)
        real = self.looker.why_not

        def steep(*args):
            why, self.looker.rise = real(*args), 140.
            return why
        with patch.object(self.looker, "why_not", steep):
            self.assertFalse(self.turned())
        self.assertTrue(self.turned())


class WalkTests(unittest.TestCase):
    """_walk 里断开、去看、接着飞。"""

    def walk(self, *stops, fine=True, halt=None, queue=(), segment="第 1 段", source="planned", laps=1, catcher=True):
        task, stops = KiboRouteTask.__new__(KiboRouteTask), list(stops)
        self.order, self.walked, self.ahead, self.jumps, self.shown = [], [], [], [], []
        fix = types.SimpleNamespace(mounted=True, located=True, region="fls", x=0., y=0., m_per_px=1.)
        task.log_info, task._state, task.sleep = lambda *_, **__: None, lambda: fix, lambda seconds: None
        task._hold_forward = lambda down: self.order.append("松开前进") if not down else None
        task._note_skip = task._record_gap = lambda *_: self.fail("没有漏点")
        task._transfer = lambda route, state, force=False: self.jumps.append([p.x for p in route.waypoints]) or True
        task._recorder = None
        test = self

        class Look:
            ahead, halt = None, False

            def go(self, nav, route, visit):
                test.order.append(("看", self.ahead, task._in_navigation))
                self.halt = halt == "看"

            def watching(self, visit):
                return visit

            def finish(self, nav, route, visit):
                test.order.append("到头")

            def back(self, nav, route, visit):
                test.order.append(("回去", route.waypoints[0].x))
                self.halt = halt == "回去"
                return fine
        task._looker = looker = Look()
        if catcher:
            task._catcher = types.SimpleNamespace(free=False, queue=list(queue), clear=lambda near=None: self.order.append("去抓") or True)

        class Nav:
            initial_denial, last_route_position = True, None

            def walk(self, route, laps, visit, progress, teleported):
                test.walked.append([p.x for p in route.waypoints])
                what, at = stops.pop(0) if stops else ("到头", len(route.waypoints) - 1)
                for index in range(at + 1):
                    progress(0, index)
                    test.ahead.append(looker.ahead and [p.x for p in looker.ahead()])
                if what == "像":
                    raise Aside("像")
        with patch.object(KiboRouteTask, "_back_on_route", lambda self, nav, route, visit, by=None: test.order.append("抓完回去") or fine), \
                patch.object(KiboRouteTask, "_mount_up", return_value=True), patch.object(KiboRouteTask, "_finish_transfer_timing"):
            task._walk(Nav(), Route("r", "fls", [Waypoint(i, i) for i in range(5)], source=source), laps, None, lambda lap, i: self.shown.append(i), False, segment=segment)
        self.assertIsNone(looker.ahead)
        self.assertIs(False, task._in_navigation)

    def test_goes_on_from_the_same_point(self):
        self.walk(("像", 2))
        self.assertEqual([[0, 1, 2, 3, 4], [2, 3, 4]], self.walked)
        self.assertEqual(["松开前进", ("看", None, False), ("回去", 2), "到头"], self.order, "看的时候不许再拐")
        self.assertEqual([0, 1, 2, 2, 3, 4], self.shown)
        self.assertEqual([[0, 1, 2, 3, 4], [1, 2, 3, 4], [2, 3, 4], [2, 3, 4], [3, 4], [4]], self.ahead)
        self.assertEqual([], self.jumps)

    def test_twice_from_the_same_point_is_not_being_stuck(self):
        self.walk(("像", 2), ("像", 0), fine=False)
        self.assertEqual([[2, 3, 4], [2, 3, 4]], self.jumps, "接不上的传送过去，不跳过那个点")

    def test_one_to_catch_goes_the_old_way(self):
        """选了「去抓」的，看清了照路上去抓那一套办，不另外先飞回航线。"""
        self.walk(("像", 1), queue=["一只"])
        self.assertEqual(["去抓", "抓完回去", "到头", "去抓"], self.order[2:], "飞到头还排着的，也就近去抓")

    def test_without_catching(self):
        self.walk(("像", 1), catcher=False)
        self.assertEqual([("回去", 1), "到头"], self.order[-2:])

    def test_found_and_stop(self):
        for halt in ("看", "回去"):
            with self.subTest(halt):
                self.walk(("像", 1), halt=halt)
                self.assertEqual(1, len(self.walked))

    def test_not_on_a_way_round_or_a_drawn_line(self):
        for more in (dict(segment=None), dict(source="drawn"), dict(laps=2)):
            with self.subTest(more):
                self.walk(**more)
                self.assertEqual({None}, {ahead and tuple(ahead) for ahead in self.ahead})


class SwitchTests(unittest.TestCase):
    def looker(self, follow=True, plan=None, **config):
        task = Mock(config={"路线来源": FULL_MAP, LOOK_ASIDE: True, **config})
        task._replay_plan = plan
        with patch.object(KiboMarks, "shared"):
            return KiboRouteTask._looker_for(task, Mock(floor_follow=follow), None)

    def test_when(self):
        self.assertIsInstance(self.looker(), Looker)
        self.assertIsNone(self.looker(**{LOOK_ASIDE: False}))
        self.assertIsNone(self.looker(**{"路线来源": "路线文件"}))
        self.assertIsNone(self.looker(follow=False), "没贴着真实地形飞的不拐")
        self.assertIsNone(self.looker(plan=["他自己录的"]))

    def test_one_name(self):
        from src.ui.panels import p_auto
        self.assertEqual({LOOK_ASIDE}, {look_aside.SWITCH, p_auto.ASIDE})
        self.assertIsNone(KiboRouteTask._looker)
        self.assertIs(False, KiboRouteTask.glancing)
        get = {p_auto.SOURCE: FULL_MAP, p_auto.FOLLOW: True, p_auto.LIFT: True}.get
        self.assertEqual("", p_auto.why_no_aside(get))
        for change in ({FOLLOW_SWITCH: False}, {p_auto.LIFT: False}, {p_auto.SOURCE: "路线文件"}):
            self.assertTrue(p_auto.why_no_aside({p_auto.SOURCE: FULL_MAP, p_auto.FOLLOW: True, p_auto.LIFT: True, **change}.get))


class NotTwiceTests(unittest.TestCase):
    def test_seen_on_the_spot_is_not_visited_again(self):
        """当场看清的，跑完那次回头看就没有它了；没看清的还在。用真的标记本。"""
        with tempfile.TemporaryDirectory() as folder:
            now = [NOON]
            marks = KiboMarks(Path(folder) / "marks.json", clock=lambda: now[0])
            scale = METERS_PER_PIXEL["fls"]
            for spot in ((3000., 3000.), (6000., 3000.)):
                for k in range(kibo_marks.LIKELY + 4):               # 从旁边飞过，方向线交在一处
                    now[0] += 1
                    x, y = spot[0] - 150 + k * 20, spot[1] - 60 / scale
                    ray = (x, y, math.atan2(spot[0] - x, -(spot[1] - y)))
                    marks.observe("fls", *spot, True, source=kibo_marks.CROSSED, radius=8, ray=ray)
            self.assertEqual(2, len(KiboRouteTask._looks(marks, ["fls"])))
            for _ in range(3):
                now[0] += 1
                marks.observe("fls", 3000., 3000., False)
            left = KiboRouteTask._looks(marks, ["fls"])
            self.assertEqual([6000.], [round(look[1] / 1000) * 1000. for look in left])


if __name__ == "__main__":
    unittest.main()
