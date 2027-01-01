"""空气墙围着的地方（怯影之翼的洞）：人也在里面才算看过；传送进去以后原地转一整圈；只看到方向的说出来。"""
import json
import math
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import kibo_marks, line_route, no_go, route_design, swept, teleport
from src.kibo.coverage import Coverage
from src.kibo.kibo_marks import KiboMarks, is_confirmed, is_likely, judge
from src.kibo.records import BEIJING
from src.kibo.route import MotionDirection, TouchProbe
from src.kibo.run_recorder import RunRecorder
from src.kibo.run_summary import FOUND, RunSummary
from src.kibo.snap import Stand
from src.kibo.swept import MISSED, SURE
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask
from tests.test_swept import land

DAY, S = "2026-12-24", swept.METERS_PER_PIXEL["xysg"]
STAND = 1296., 3300.                    # 传送到怯影之翼旁边、往前挪过以后站的地方
FAR = 1552., 3069.                      # 洞里离它最远的一处，88 米
EDGE, OUTSIDE = (1265., 3050.), (1324., 2872.)       # 洞里靠边的一处，和墙外离它 48 米的地方
OPEN = 1400., 2700.                     # 墙外的一处
T = 1800000000


def flying(at, seconds=3., step=.5, start=0.):
    return [(start + k * step, *at) for k in range(int(seconds / step) + 1)]


class Ledgers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = land(side=2104)      # 比例和真的新芽一样，坐标才对得上真的围墙
        cls.cells = swept.Cells.build("xysg", cls.data)
        cls.cells.scale = S

    def books(self, rows, spots=(FAR, EDGE, OPEN), walls=True, z=130.):
        """同一段路喂两本账：(大地图上的, 决定补漏的)。walls=False：当没有围墙，就是旧的规矩。"""
        with patch.object(no_go, "AIR_WALLS", no_go.AIR_WALLS if walls else Path("没有这个文件")):
            mine = swept.Book("xysg", DAY, self.cells, swept.Spots.build(self.cells, [(str(k), "某只", *at, 101.) for k, at in enumerate(spots)]))
            again = Coverage([Stand(str(k), "某只", *at, 101.) for k, at in enumerate(spots)], lambda x, y: 100., region="xysg")
            for t, x, y in rows:
                mine.observe(t, x, y, z=z, sigma=1.)
                again.observe_fixed(t, (x, y), S)
                again.observe_exact(t, (x, y), S, z, 1., z - 100., lambda x, y: 100.)
        return mine, again

    def test_flying_past_outside_the_wall_is_not_seeing_it(self):
        """整图实录 20261223_041245：洞里 11 处有 5 处是在洞外、隔着石头飞过时就算看过了。"""
        old, was = self.books(flying(OUTSIDE), walls=False)
        self.assertEqual(([SURE] * 3, {"0", "1", "2"}), (old.seen.tolist(), was.covered()))
        new, now = self.books(flying(OUTSIDE))
        self.assertEqual(([MISSED, MISSED, SURE], {"2"}), (new.seen.tolist(), now.covered()))
        for book in (now.estimate, now.fixed, now.near):
            self.assertEqual({"2"}, book.scanned)

    def test_standing_inside_counts_to_the_far_end(self):
        new, now = self.books(flying(STAND), z=101.)
        self.assertEqual(([SURE, SURE], {"0", "1"}), (new.seen.tolist()[:2], now.covered() & {"0", "1"}))

    def test_another_pocket_does_not_count_either(self):
        for spot, here, hidden in ((0, 0, False), (0, 3, False), (3, 3, False), (3, 0, True), (3, 2, True)):
            self.assertEqual(hidden, bool(no_go.hidden(spot, here)))

    def test_ground_scan_beside_the_boss_counts(self):
        with patch("src.kibo.coverage.target_bound", return_value=0.):
            book = Coverage([Stand("洞里", "某只", *FAR, 101.6), Stand("也在洞里", "某只", *EDGE, 101.5)], lambda x, y: 101., region="xysg")
            for t, x, y in flying(STAND, 1.5):
                book.observe_bound(t, (x, y), S, 0., None, "xysg", None, None)
            self.assertEqual({"洞里", "也在洞里"}, book.scanned)
            book = Coverage([Stand("洞里", "某只", *EDGE, 101.6)], lambda x, y: 101., region="xysg")
            for t, x, y in flying(OUTSIDE, 1.5):
                book.observe_bound(t, (x, y), S, 0., None, "xysg", None, None)
            self.assertEqual(set(), book.scanned)

    def test_flying_past_outside_does_not_go_down_for_one_inside(self):
        """洞里的在墙外永远算没扫到：不能为它降高度、点地。墙外的照旧。"""
        def asks(spot, at):
            book, sample = Coverage([Stand("1", "某只", *spot, 101.)], region="xysg"), NS(x=at[0], y=at[1], m_per_px=S)
            return book.near_left(at, S, 90.), TouchProbe.target_ahead(sample, [NS(x=spot[0], y=spot[1])], book, 90.)
        self.assertEqual((False, False), asks(EDGE, OUTSIDE))
        self.assertEqual((True, True), asks(EDGE, STAND))
        self.assertEqual((True, True), asks(OPEN, (OPEN[0], OPEN[1] + 100)))
        self.assertEqual((False, False), asks(OPEN, (OPEN[0], OPEN[1] + 800)))

    def test_everywhere_else_stays_the_same_cell_by_cell(self):
        """擦着洞飞一大圈：不在围墙里的格子和站位，和旧规矩一格不差；涂色也不会涂到洞里去。"""
        ring = [(k * .5, 1230. + 700 * math.cos(k / 60), 3150. + 700 * math.sin(k / 60)) for k in range(400)]
        rng = np.random.default_rng(4)
        spots = [tuple(at) for at in rng.uniform((200, 2200), (2300, 4200), (200, 2))]
        (old, was), (new, now) = self.books(ring, spots, walls=False), self.books(ring, spots)
        middle = (np.arange(self.cells.size) + .5) * swept.CELL_M / S
        walled = np.array([[no_go.pocket("xysg", x, y) == 3 for x in middle] for y in middle])
        inside = np.array([no_go.walled_off("xysg", *at) for at in spots])
        self.assertGreater(inside.sum(), 3)
        self.assertTrue(np.array_equal(old.state[~walled], new.state[~walled]))
        self.assertGreater((old.state[walled] > MISSED).sum(), 0)
        self.assertEqual(0, (new.state[walled] > MISSED).sum())
        self.assertTrue(np.array_equal(old.seen[~inside], new.seen[~inside]))
        self.assertGreater((new.seen[~inside] == SURE).sum(), 20)
        self.assertEqual(was.covered() - {str(k) for k in np.flatnonzero(inside)}, now.covered())

    def test_what_was_already_seen_today_is_kept(self):
        """旧规矩存下来的、今天看过的，换了规矩不会又变成没看过。"""
        old, _ = self.books(flying(OUTSIDE), walls=False)
        with TemporaryDirectory() as folder:
            swept.save(old, folder)
            with patch.object(swept, "cells_for", return_value=self.cells), patch.object(swept, "spots_for", return_value=self.books([])[0].spots):
                again = swept.load(DAY, "xysg", folder)
        self.assertEqual([SURE] * 3, again.seen.tolist())
        self.assertFalse(again.carried)


class Planning(unittest.TestCase):
    def test_a_boss_outside_the_wall_is_no_lookout(self):
        port = teleport.BossPort("墙外的", 1324, 2860, (1324, 2872))
        with patch.dict(teleport.BOSS_PORTS, {"xysg": (port,)}):
            self.assertEqual((None, ()), teleport.lookout("xysg", [EDGE]))
            self.assertEqual((port, (0,)), teleport.lookout("xysg", [OPEN]))
        self.assertEqual("怯影之翼", teleport.lookout("xysg", [EDGE])[0].name)

    def test_routes_do_not_count_on_seeing_through_the_wall(self):
        spots = line_route._Spots(NS(region="xysg", scale=S, ground=None), [Stand("1", "洞里", *EDGE), Stand("2", "洞外", *OPEN)], swept.rule_now())
        self.assertEqual([False, True], (np.zeros(2) <= spots.reach(None, np.arange(2))).tolist())
        size = 263
        sky = NS(region="xysg", scale=S, size=size, high=[np.full((size, size), 130.)] * route_design.WAYS)
        sight = route_design.Sight(sky, [route_design.Spot("1", *EDGE, 101., "洞里"), route_design.Spot("2", *OPEN, 101., "洞外")],
                                   swept.rule_now(), 0., np.ones(size * size, bool))
        self.assertEqual([True, False], [len(cells) == 0 for cells in sight.cells])


    def test_the_reason_is_not_a_distance(self):
        """洞里靠边的离墙外的航线只有三五十米，写米数看着像算错了。"""
        sky = NS(region="xysg", scale=S, x=np.array([OUTSIDE[0] * S]), y=np.array([OUTSIDE[1] * S]))
        inside, outside = (route_design.why_not(sky, route_design.Spot("1", *at, 101., "某只"), np.array([True])) for at in (EDGE, OPEN))
        self.assertEqual("在空气墙围住的地方里，从外面看不到", inside)
        self.assertIn(" 米", outside)


class Marks(unittest.TestCase):
    def store(self):
        self.now = T
        return KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: self.now)

    def look(self, store, metres=None, way=0., at=STAND, times=1, beat=None):
        """站在 at 看：小地图边上往 way 度有一个图标；metres 是画面上的浮标写着几米；beat 是哪一拍，同一拍里的是两个图标。"""
        from apmap.bsm.kibo_screen import estimate
        angle = math.radians(way)
        for _ in range(times):
            fix = NS(region="xysg", x=at[0], y=at[1])
            x, y, edge, source, radius = estimate(fix, (at[0] + math.sin(angle) * 40 / S, at[1] - math.cos(angle) * 40 / S, True), way, metres and (.5, metres))
            mark = store.observe("xysg", x, y, edge, source=source, radius=radius, ray=(*at, angle), frame_key=beat)
            self.now += .25
        return mark

    def test_the_metres_on_the_screen_pin_it_down_inside_a_wall(self):
        """洞里飞不近：小地图的方向和画面上的米数对得上，看过两眼就算看准了，位置照米数来。"""
        for metres, way in ((60, 90.), (88, 48.), (98, 0.)):
            store = self.store()
            self.look(store, None, way, times=8)
            self.assertFalse(is_confirmed(self.look(store, metres, way)))
            self.look(store, None, way, times=3)
            mark = self.look(store, metres, way)
            self.look(store, None, way, times=8)
            mark, = store.marks()
            self.assertTrue(is_confirmed(mark))
            self.assertAlmostEqual(metres, math.dist(STAND, (mark["x"], mark["y"])) * S, delta=5)
            self.assertLessEqual(mark["radius"], 12)

    def test_one_that_walks_about_inside_is_still_one(self):
        """里面只能看个方向，它走动几米、方向就差好几度。量得到米数的两眼就算看准，不能又多出一颗星。"""
        for metres in (50, 60, 88):
            store = self.store()
            for beat in range(80):
                side = min(9, max(-9, (beat - 40) / 2))                                  # 从这一头走到那一头，走着的时候读不出米数
                self.look(store, metres if abs(side) == 9 else None, 48 + math.degrees(math.atan2(side, metres)), beat=beat)
            self.assertEqual((1, 0), (len(store.marks()), len(store.likely())), metres)

    def test_two_inside_seen_at_the_same_time_are_two(self):
        store = self.store()
        for beat in range(20):
            for way in (48., 80.):
                self.look(store, 70, way, beat=beat)
        self.assertEqual(2, len(store.marks()))

    def test_outside_nothing_changes(self):
        """外面飞得近，照旧要近处看准。"""
        store = self.store()
        mark = self.look(store, 80, at=OPEN, times=30)
        self.assertEqual((False, False), (is_confirmed(mark), is_likely(mark)))
        self.assertFalse({"measured", "inside"} & set(mark))
        self.assertGreater(mark["radius"], 30)

    def test_only_a_direction_after_a_whole_turn_stays_as_maybe(self):
        store = self.store()
        self.assertFalse(is_likely(self.look(store, way=90., times=3)))              # 一闪而过的几乎都是看错
        self.assertTrue(is_likely(self.look(store, way=90., times=20)))
        mark, = store.likely("xysg")
        self.assertEqual(3, no_go.pocket("xysg", mark["x"], mark["y"]))
        store = self.store()
        self.assertGreater(3300., self.look(store, way=0., times=1)["y"])
        mark = self.look(store, way=180., times=1)                                   # 往南二十来米就是墙：它不会在墙外面
        self.assertEqual(3, no_go.pocket("xysg", mark["x"], mark["y"]))

    def test_flying_past_outside_says_nothing_about_one_inside(self):
        """站在洞里看到的，人在墙外飞过没看到，不能说是看错了。人在洞里走过没看到的照旧。"""
        def flight(at):
            return [(T + 60 + k * .5, "xysg", *at, True) for k in range(12)]
        mark = {"region": "xysg", "x": EDGE[0], "y": EDGE[1], "edge": True, "precise_hits": 0, "radius": 8, "last": T}
        self.assertEqual("", judge(mark, [flight(OUTSIDE)]))
        self.assertIn("多半看错了", judge(mark, [flight((1265., 3100.))]))
        self.assertIn("多半看错了", judge({**mark, "x": OPEN[0], "y": OPEN[1]}, [flight((1400., 2750.))]))


class Turning(unittest.TestCase):
    PORT = teleport.BOSS_PORTS["xysg"][4]

    def setUp(self):
        self.done, self.faces = [], []
        self.marks = Mock(likely=Mock(return_value=[]), clock=lambda: 100.)
        self.enterContext(patch.object(kibo_marks.KiboMarks, "shared", return_value=self.marks))
        self.nav = NS(direction=MotionDirection(), _turn=lambda degrees: (self.done.append(("转", degrees)), self.nav.direction.turn(degrees)))
        self.me = Mock(config={"前进键": "w"}, _route_locator=NS(face=self.faces.append), _boss_seen={}, _run_summary=RunSummary())
        self.me._in_combat.return_value = False
        self.me._route_screen_warning.return_value = None
        self.me._tap.side_effect = lambda key, seconds: self.done.append(("按", key))
        self.me.sleep.side_effect = lambda seconds: self.done.append(("等", seconds))
        self.me._ground_scan.side_effect = lambda *a, **k: self.done.append(("记账", 1.5))

    def state(self):
        return NS(located=True, region="xysg", x=STAND[0], y=STAND[1], heading=20., m_per_px=S, mounted=True)

    def go(self, visit=None):
        route = module.Route("补飞", "xysg", [module.Waypoint(*self.PORT.land)])
        return KiboRouteTask._look_from_boss(self.me, self.nav, route, self.state, visit or (lambda sample: self.done.append(("看", 0))), self.PORT)

    def test_a_whole_turn_with_a_look_every_way(self):
        self.go()
        turns = [k for k, (what, _) in enumerate(self.done) if what == "转"]
        each = [self.done[a:b] for a, b in zip(turns, [*turns[1:], None])]
        self.assertAlmostEqual(360., sum(self.done[k][1] for k in turns))
        self.assertTrue(all(0 < self.done[k][1] <= 60. for k in turns))              # 画面最窄按 82 度算，两格要叠一点
        for part in each:
            self.assertGreaterEqual(sum(1 for what, _ in part if what == "看"), 4)
            self.assertGreaterEqual(sum(s for what, s in part if what == "等"), 1.5)  # 画面上的浮标半秒才读一次
        self.assertEqual([("按", "w")], [row for row in self.done if row[0] == "按"])  # 转的时候不往前走
        self.assertLess(self.done.index(("按", "w")), turns[0])
        self.assertGreater(self.done.index(("记账", 1.5)), turns[-1])                 # 转完一圈才算看过
        self.assertLessEqual(sum(s for what, s in self.done if what in ("等", "记账")) + .3 * len(turns) - 3.1, 15.)

    def test_the_marker_counts_while_he_stands_and_looks(self):
        """站着转一圈就是冲着那里去看的：画面上的标记对得上三眼就算，转完就不算了。"""
        screen, keen = NS(keen=0), []
        with patch.dict("sys.modules", apmap_app=NS(kibo_screen=screen)):
            self.go(visit=lambda sample: keen.append(screen.keen))
        self.assertEqual({1}, set(keen))
        self.assertEqual(0, screen.keen)

    def test_the_locator_is_told_where_the_camera_looks(self):
        """人站着只转镜头，小地图的箭头不动：不告诉它，画面上的浮标和小地图上的方向就对不上，全扔了。"""
        self.go()
        self.assertEqual([80., 140., 200., 260., 320., 20.], [round(way % 360, 6) for way in self.faces[:-1]])
        self.assertIsNone(self.faces[-1])

    def test_one_bad_glance_does_not_spoil_the_whole_turn(self):
        """开转前那一眼正好没读到箭头、或者定位断了一拍：等一下再看，不能一整圈都不说镜头朝哪边。"""
        good = self.state()
        for bad in (NS(**{**vars(good), "heading": None}), NS(**{**vars(good), "located": False, "region": None, "x": None, "y": None, "heading": None})):
            looks = iter([bad, bad])
            self.state = lambda: next(looks, good)
            self.faces.clear(), self.done.clear(), self.me.log_info.reset_mock()
            self.marks.likely.return_value = [dict(id="1", region="xysg", x=EDGE[0], y=EDGE[1], last=101.)]
            self.go()
            self.assertEqual([80., 140., 200., 260., 320., 20.], [round(way % 360, 6) for way in self.faces[:-1]])
            self.assertEqual({"怯影之翼": 1}, self.me._run_summary.afar)
            self.me.log_info.assert_not_called()

    def test_never_seeing_which_way_is_written_down(self):
        self.state = lambda: NS(located=True, region="xysg", x=STAND[0], y=STAND[1], heading=None, m_per_px=S, mounted=True)
        self.go()
        self.assertEqual([None], self.faces)
        self.assertEqual(6, sum(what == "转" for what, _ in self.done))
        self.assertIn("没认出人朝哪边", self.me.log_info.call_args.args[0])
        self.assertLessEqual(sum(s for what, s in self.done if what == "等" and s == .3), 1.6)

    def test_a_fight_halfway_runs_away_from_the_boss_at_once(self):
        """人站着转镜头，箭头不动：照箭头跑，头一秒会往首领那边去。"""
        boss = 1296., 3180.                                 # 在正北，该往正南跑
        for cell in range(1, 7):
            fights, sent = iter([False] * (4 * cell - 1) + [True]), []
            self.nav.direction = MotionDirection()
            self.me._in_combat.side_effect = lambda: next(fights, False)
            self.me._combat_scan.return_value, self.me._bosses, self.me._combat_next, self.me._holding = (True, None), {"xysg": [boss]}, 0., True
            self.me._route_direction, self.me._pixels.side_effect = self.nav.direction, lambda pixels, **_: sent.append(pixels)
            with self.subTest(cell), self.assertRaisesRegex(RuntimeError, "打起来"):
                self.go()
            want = (180. - 20. - 60. * cell + 180) % 360 - 180
            turned = sum(sent) / KiboRouteTask._view(self.me).yaw
            self.assertAlmostEqual(max(-90., min(90., want)) if abs(want) > 15 else 0., turned, delta=1.)

    def test_what_the_turn_saw_is_written_down_and_can_clear_an_old_mark(self):
        """标在洞里、其实没有的：进洞转一圈没再看到，问号要收掉。转圈那几行不能让扫描账当成看过了。"""
        clock, now = [500.], datetime(2026, 12, 24, 12, tzinfo=BEIJING)
        recorder = self.me._recorder = RunRecorder(self.enterContext(TemporaryDirectory()), clock=lambda: clock[0], now=now)
        self.addCleanup(recorder._log.close)
        self.me.sleep.side_effect = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        self.go()
        flight = kibo_marks.flown(recorder.folder)
        old = {"region": "xysg", "x": STAND[0], "y": STAND[1] - 13 / S, "edge": True, "precise_hits": 0, "radius": 8, "last": now.timestamp() - 60}
        self.assertIn("多半看错了", judge(old, [flight]))
        self.assertEqual("", judge({**old, "last": now.timestamp() + 11}, [flight]))        # 转圈的时候还看到的，不收
        rows = [json.loads(line) for line in (recorder.folder / "log.jsonl").read_text("utf-8").splitlines()]
        self.assertEqual(24, len(rows))
        self.assertEqual({None}, {swept.reading(row) for row in rows})

    def test_landing_beside_the_boss_is_not_booked_yet(self):
        """转完一圈才算看过：落地那一下就记的话，转到一半打起来，账上已经是看过了。"""
        self.go()
        self.assertIs(False, self.me._transfer.call_args.kwargs["station"].scan)

    def test_whatever_stops_it_stops_it_at_once(self):
        def on(n, act):
            left = [n]

            def visit(sample):
                left[0] -= 1
                if not left[0]:
                    act()
            return visit
        stop = lambda: self.me._run_summary.stop(FOUND)
        for name, visit, error in (("发现了就停", on(6, stop), Exception), ("叫停", on(6, Mock(side_effect=KeyboardInterrupt)), KeyboardInterrupt)):
            with self.subTest(name):
                self.done.clear(), self.faces.clear()
                with self.assertRaises(error):
                    self.go(visit)
                self.assertEqual(2, sum(what == "转" for what, _ in self.done))
                self.me._ground_scan.assert_not_called()
                self.assertIsNone(self.faces[-1])

    def test_a_fight_or_a_shop_stops_it_too(self):
        fights = iter([False] * 5 + [True] * 9)
        self.me._in_combat.side_effect = lambda: next(fights)
        with patch.object(KiboRouteTask, "_combat_tick") as away, self.assertRaisesRegex(RuntimeError, "打起来"):
            self.go()
        away.assert_called_once()                          # 照原来的规矩背着首领跑开
        self.assertEqual(2, sum(what == "转" for what, _ in self.done))
        self.me._ground_scan.assert_not_called()
        self.assertFalse(self.me._boss_seen[self.PORT][0])
        self.done.clear()
        self.me._in_combat.side_effect, self.me._route_screen_warning.side_effect = None, [None, "发现付费相关画面"]
        with self.assertRaisesRegex(Exception, "付费"):
            self.go()
        self.assertEqual(2, sum(what == "转" for what, _ in self.done))

    def leg(self, **more):
        from tests.test_backfill_reference import setup
        me, nav = setup()
        vars(me).update(more)
        me._look_from_boss = Mock()
        go = lambda: KiboRouteTask._backfill_point(me, nav, module.Route("补飞", "xysg", [module.Waypoint(*FAR)]), self.state, Mock(), True)
        return me, go

    def test_once_a_run_is_enough_and_the_next_leg_teleports_away(self):
        me, go = self.leg()
        me._look_from_boss.side_effect = lambda *a: vars(me).setdefault("_boss_seen", {}).update({self.PORT: (True, "已到达")})
        self.assertEqual((True, "已到达"), go())
        self.assertTrue(me._backfill_relocate)             # 洞里飞不出去，镜头也转过了：下一程先传送
        self.assertEqual((True, "已到达"), go())
        me._look_from_boss.assert_called_once()
        me, go = self.leg(_boss_seen={self.PORT: (False, "首领打起来了，没看完")})
        self.assertEqual((False, "首领打起来了，没看完"), go())
        me._look_from_boss.assert_not_called()

    def test_without_terrain_a_fight_still_means_teleport_first(self):
        """没有真实地形、没贴着地飞的，没看完也还在洞里：下一程不能直接起飞。"""
        from tests.test_backfill_reference import setup
        me, nav = setup()
        me._look_from_boss = Mock(side_effect=RuntimeError("首领打起来了，没看完"))
        got = KiboRouteTask._backfill_point(me, nav, module.Route("补飞", "xysg", [module.Waypoint(*FAR)]), self.state, Mock(), False)
        self.assertEqual((False, "首领打起来了，没看完"), got)
        self.assertIs(True, vars(me).get("_backfill_relocate"))

    def test_only_a_direction_is_said_in_the_summary(self):
        seen = [dict(id=str(k), region="xysg", x=x, y=y, last=last) for k, (x, y, last) in enumerate(((*EDGE, 101.), (*OPEN, 101.), (*EDGE, 50.)))]
        self.marks.likely.return_value = seen              # 一只是这一圈看到的；一只在墙外；一只是早先看到、这回没再看到的
        self.go()
        summary = self.me._run_summary
        summary.maps["xysg"].segments["第 1 段"] = "到段尾"
        line = summary.headline({"xysg": "新芽山谷"})
        self.assertIn("怯影之翼那里面可能还有 1 只特殊奇波，只看到方向，要你自己进去看。", line)
        self.assertIn("怯影之翼那里面可能还有 1 只特殊奇波", "\n".join(summary.lines({}, {})))
        self.assertNotIn("可能还有", RunSummary().headline({}))

    def test_one_measured_in_the_cave_is_recorded_as_found(self):
        mark = dict(id="洞里那只", region="xysg", x=FAR[0], y=FAR[1], edge=True, source="画面测距＋小地图", radius=12, precise_hits=0, measured=2, last=99.)
        self.marks.marks.return_value = [mark]
        me = Mock(config={"发现后": "记录并停止"}, _run_summary=RunSummary(), _kibo_recorded=set(), hunt=None, _route_locator=None)
        self.assertTrue(KiboRouteTask._check_kibo(me, NS(**vars(self.state()), special_kibo=False), NS(name="补飞")))
        me.book.add.assert_called_once()
        me, mark["measured"] = Mock(config={}, _run_summary=RunSummary(), _kibo_recorded=set(), _route_locator=None), 1
        self.assertFalse(KiboRouteTask._check_kibo(me, NS(**vars(self.state()), special_kibo=False), NS(name="补飞")))
        me.book.add.assert_not_called()


class Locator(unittest.TestCase):
    def test_the_marker_is_matched_against_the_camera_not_the_arrow(self):
        from apmap.bsm import kibo_screen
        from src.kibo.screen_marker import WorkerScreen
        screen, fix = WorkerScreen(kibo_screen), NS(region="xysg", x=0., y=0.)
        west = -40 / S, 0., True                           # 图标在正西，人的箭头朝东
        self.assertNotIn("测距", screen.estimate(fix, west, 90., (.5, 80))[3])
        screen.facing = 270.
        self.assertIn("测距", screen.estimate(fix, west, 90., (.5, 80))[3])
        self.assertIsNone(screen.estimate(fix, (40 / S, 0., True), 90., (.5, 80), single_channel=True))


if __name__ == "__main__":
    unittest.main()
