"""排整图路线（src/kibo/route_cost.py、route_design.py、tools/design_routes.py）。约定见 docs/spec/route-design.md。

前面几组用一公里见方的假地图，不需要本机数据包；最后一组拿真实地图和模拟飞行对账，没有数据包就跳过。
"""
import itertools
import json
import math
import random
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.kibo import game_data, snap, swept, teleport
from src.kibo import route_cost as rc
from src.kibo.colliders import Table
from src.kibo.exact_ground import ExactGround, need_grid, obstacle_grid, roof_grid
from src.kibo.game_data import Grid, RegionData
from src.kibo.no_go import Zone
from src.kibo.route import Route
from src.kibo.route_design import (NO_TIME, TOO_TIGHT, Block, Options, Sight, Spot, Tour, catch_up, coast, design, flown_room, in_order, outline, room, shut_in,
                                    spots_at, tidy)
from src.kibo.swept import Rule
from tools import design_routes as tool

SIDE = 1024
SCALE = SIDE / 8192


def P(x, y):
    """假地图上都写米，原点在左上角，x 向右、y 向下；这里换成底图像素。"""
    return x / SCALE, y / SCALE


def flat(x, y):
    return np.full(x.shape, 100.)


@lru_cache(maxsize=6)
def ground(height=flat, limit=300., solids=()):
    """假地形：height(x, y) 给每一处多高；solids 是悬空或立着的东西 (x0, y0, x1, y1, 底, 顶)。"""
    c = np.arange(SIDE) + .5
    xx, yy = np.meshgrid(c, c)
    values = np.round(height(xx, yy)[::-1] / game_data.UNIT_M).astype(np.int16)      # 世界 z 朝上，和底图的 y 相反
    grid = Grid(-SIDE / 2, -SIDE / 2, 1., values)
    count, lo, hi = np.zeros((SIDE, SIDE), np.int32), np.zeros((SIDE, SIDE)), np.zeros((SIDE, SIDE))
    for x0, y0, x1, y1, bottom, top in solids:
        at = np.s_[x0:x1, SIDE - y1:SIDE - y0]
        count[at], lo[at], hi[at] = 1, bottom, top
    on = count.ravel() > 0
    table = Table(-SIDE / 2, -SIDE / 2, SIDE, SIDE, 1., np.r_[0, np.cumsum(count.ravel())].astype(np.int32),
                  lo.ravel()[on].astype(np.float32), hi.ravel()[on].astype(np.float32))
    data = RegionData("test", "1", (0., 0.), float(SIDE), grid, grid, np.zeros(values.shape, np.uint8), table, limit, ())
    tops = obstacle_grid(data, 33.)
    return ExactGround(data, 15., tops, roof_grid(data), need_grid(data, 15., tops))


def box(x0, y0, x1, y1):
    return [P(x0, y0), P(x1, y0), P(x1, y1), P(x0, y1)]


@lru_cache(maxsize=8)
def sky(height=flat, limit=300., solids=(), stations=((100, 512),), bosses=(), zones=(), edge=(20, 20, 1004, 1004)):
    g = ground(height, limit, solids)
    shut = rc.shut_grid(SCALE, SIDE, [np.array(box(*edge), float)], [Zone({"polygon": box(*z), "margin_m": 0.}, SCALE) for z in zones],
                        [(*P(x, y), r) for x, y, r in bosses])
    return rc.Sky("test", g, shut, [rc.Station(f"传送点{k}", P(x, y), P(x, y), g.surface(*P(x, y))) for k, (x, y) in enumerate(stations, 1)])


def cliff(x, y):
    return np.where(x > 400., 180., 100.)


def platform(x, y):
    """中间一座九十米高的台子。"""
    return np.where(np.hypot(x - 500., y - 512.) < 30., 290., 200.)


def ridge(x, y):
    """中间一道南北向的山梁，60 米高，两边是缓坡。"""
    return 100. + np.clip(60. - np.abs(x - 512.), 0., 60.)


class Cost(unittest.TestCase):
    def test_slow_start_costs_under_three_seconds(self):
        self.assertEqual(rc.slow_start(0.), 0.)
        self.assertAlmostEqual(rc.slow_start(89.), 89. / (.87 * 10.24) - 89. / 10.24, places=2)
        self.assertAlmostEqual(rc.slow_start(400.), rc.slow_start(2000.))
        self.assertAlmostEqual(rc.slow_start(2000.), 2.6, delta=.05)

    def test_flat_ground_is_flown_at_full_speed(self):
        for a, b in (((200, 200), (600, 200)), ((200, 200), (500, 500)), ((300, 700), (420, 310))):
            self.assertAlmostEqual(sky().seconds(P(*a), P(*b)), math.dist(a, b) / 10.24, delta=1.6)

    def test_climbing_over_a_ridge_costs_time(self):
        a, b = P(300, 500), P(700, 500)
        self.assertGreater(sky(ridge).seconds(a, b), sky().seconds(a, b) + 4.)

    def test_climb_starts_before_the_hill(self):
        s = sky(ridge)
        height = lambda x, way: float(s.high[way].flat[s.cell(*P(x, 500))])
        self.assertGreater(height(430, 0), 125.)                # 离坡脚 22 米，已经在升了
        self.assertAlmostEqual(height(250, 0), 100. + 15. + rc.LIFT_M, delta=1.)
        self.assertGreater(height(512, 0), 170.)

    def test_a_forbidden_area_is_flown_around(self):
        s = sky(zones=((400, 300, 600, 700),))
        a, b = s.cell(*P(300, 500)), s.cell(*P(700, 500))
        self.assertGreater(s.straight(a, b), rc.NEVER)
        seconds, cells = s.way(a, b)
        self.assertAlmostEqual(seconds, 668 / 10.24, delta=2.)  # 贴着两个角绕，离它 7 米
        for p, q in zip(cells, cells[1:]):
            line = np.linspace((s.x[p], s.y[p]), (s.x[q], s.y[q]), 200)
            inside = (line[:, 0] > 400) & (line[:, 0] < 600) & (line[:, 1] > 300) & (line[:, 1] < 700)
            self.assertFalse(inside.any())
        self.assertEqual(s.way(b, a), (seconds, cells[::-1]))

    def test_clearance_is_checked_finer_than_the_grid(self):
        s = sky(zones=((400, 300, 600, 700),))
        self.assertFalse(s.clear((300, 500), (700, 500)))
        self.assertTrue(s.clear((391, 320), (391, 680)))        # 离禁区 9 米
        self.assertFalse(s.clear((397, 320), (397, 680)))       # 只剩 3 米，不到该让的 7 米

    def test_a_closed_in_place_cannot_be_reached(self):
        s = sky(zones=((400, 300, 600, 310), (400, 690, 600, 700), (400, 300, 410, 700), (590, 300, 600, 700)))
        self.assertEqual(s.seconds(P(300, 500), P(500, 500)), math.inf)

    def test_boss_land_and_map_edge_are_closed(self):
        s = sky(bosses=((500, 500, 60.),))
        self.assertFalse(s.open[s.cell(*P(500, 560))])
        self.assertTrue(s.open[s.cell(*P(500, 580))])
        self.assertFalse(s.open[s.cell(*P(28, 500))])           # 离红线不到 10 米
        self.assertTrue(s.open[s.cell(*P(60, 500))])

    def test_a_hill_above_the_ceiling_is_closed(self):
        self.assertFalse(sky(ridge, limit=150.).open[sky(ridge, limit=150.).cell(*P(512, 500))])

    def test_a_hill_nobody_can_fly_over_is_passed_at_a_distance(self):
        s = sky(cliff, limit=150.)                              # 400 米处一堵 80 米高的直壁，比限高还高
        self.assertFalse(s.clear((394, 300), (394, 700)))       # 离它 6 米，转弯甩出去就贴上了
        self.assertTrue(s.clear((384, 300), (384, 700)))

    def test_flying_under_a_rock_shelf_is_worth_avoiding(self):
        s, clear = sky(solids=((480, 400, 540, 600, 150., 160.),)), sky()
        a, b = s.cell(*P(300, 500)), s.cell(*P(700, 500))
        self.assertGreater(s.straight(a, b), clear.straight(a, b) + 3.)      # 挑走法时折合多几秒
        self.assertAlmostEqual(s.straight(a, b, s.plain), clear.straight(a, b, clear.plain), delta=.5)

    def test_places_where_it_just_got_stuck_are_flown_around(self):
        with patch("src.kibo.exact_ground.ground_for", lambda region, clearance: ground()):
            s = rc.open_sky("test", avoid=[(*P(500, 500), 40.)])
        self.assertFalse(s.open[s.cell(*P(532, 500))])
        self.assertTrue(s.open[s.cell(*P(560, 500))])

    def test_takeoff_climbs_to_flying_height(self):
        s = sky()
        self.assertAlmostEqual(s.takeoff(s.stations[0], s.cell(*P(100, 512))), 1.4 + 19. / 10., delta=.2)


FLAT70 = Rule(ball=math.inf, flat=70., tall=100.)
QUICK = Options(starts=1, search=6000)


def spots(*places):
    return [Spot(f"点{k}", *P(x, y), 100., f"某只{k}") for k, (x, y) in enumerate(places)]


def scattered(count, seed=4):
    rng = random.Random(seed)
    return spots(*((rng.uniform(80, 940), rng.uniform(80, 940)) for _ in range(count)))


def glide(points, station, cut=12., high=19., speed=10.):
    """假的飞行：匀速照着航点飞，离航点还有 cut 米就转向下一个；软件每半秒看一眼。"""
    at, stops = np.array(station.spot) * SCALE, np.array(points) * SCALE
    track, passed, t = [(0., *station.spot, 100.)], [], 0.
    for stop in stops:
        while math.dist(at, stop) > cut:
            at = at + (stop - at) / math.dist(at, stop) * speed * .25
            t += .25
            track.append((t, *(at / SCALE), 100. + high))
        passed.append(t)
    return SimpleNamespace(seconds=t, metres=t * speed, track=np.array(track), looks=np.array(track[::2]), passed=np.array(passed), hits=[], stuck=[], jumps=[])


def closest(plan, spot):
    """照航点连成的线，离这个站位最近多少米（离地 19 米飞）。"""
    best = math.inf
    for block in plan.blocks:
        line = np.array([block.station.spot, *block.points]) * SCALE
        for a, b in zip(line, line[1:]):
            d, p = b - a, np.array((spot.x, spot.y)) * SCALE
            t = np.clip((p - a) @ d / max(1e-9, d @ d), 0., 1.)
            best = min(best, math.hypot(math.dist(a + t * d, p), 19.))
    return best


class Reach(unittest.TestCase):
    def test_room_left_before_out_of_range(self):
        self.assertAlmostEqual(float(room(Rule(), 60., 0.)), 40.)
        self.assertAlmostEqual(float(room(Rule(), 60., 80.)), 0.)
        self.assertAlmostEqual(float(room(FLAT70, 60., 99.)), 10.)
        self.assertLess(float(room(FLAT70, 60., 101.)), 0.)

    def test_zero_horizontal_distance_cannot_cancel_excess_height(self):
        """正上方也必须在球内且没超高差。刚好在球面上仍算够得着。"""
        high = np.array([-130., -100., -99., 0., 99., 100., 130.])
        for rule in (Rule(), FLAT70, Rule(ball=96., flat=70., tall=80.)):
            with self.subTest(rule=rule):
                np.testing.assert_array_equal(room(rule, 0., high) >= 0., rule.holds(0., np.abs(high)))
                self.assertLess(float(room(rule, 0., 130.)), 0.)

    def test_overhead_flight_must_stay_in_the_sphere_for_the_whole_interval(self):
        spot = Spot("点", *P(500, 500), 100.)
        for height, covered in ((200., True), (230., False), (-30., False)):
            track = np.array([(t, *P(500, 500), height if t == .5 else 100.) for t in (0., .5, 1., 1.5)])
            self.assertEqual(covered, flown_room(Rule(), [spot], SCALE, [track])[0] >= 0.)

    def test_unknown_time_or_position_breaks_dwell_without_poisoning_later_passes(self):
        spot = Spot("点", *P(500, 500), 100.)
        track = np.array([(t, *P(500, 500), 100., np.nan) for t in (0., .5, 1., 1.5, 2., 2.5)])
        for column in range(4):
            for bad in (np.nan, np.inf, -np.inf):
                with self.subTest(column=column, bad=bad):
                    broken = track.copy()
                    broken[1, column] = bad
                    self.assertLess(flown_room(Rule(), [spot], SCALE, [broken[:4]])[0], 0.)
                    self.assertGreaterEqual(flown_room(Rule(), [spot], SCALE, [broken])[0], 0.)
                    self.assertGreaterEqual(flown_room(Rule(), [spot], SCALE, [track, broken[:4]])[0], 0.)
        for far in (np.nan, np.inf, -np.inf):
            self.assertLess(float(room(Rule(), far, 0.)), 0.)

    def test_rewound_clock_cannot_join_two_short_glimpses(self):
        spot = Spot("点", *P(500, 500), 100.)
        track = np.array([(t, *P(500, 500), 100.) for t in (0., 1., .5, 1.5, 2.)])
        self.assertLess(flown_room(Rule(), [spot], SCALE, [track[:4]])[0], 0.)
        self.assertGreaterEqual(flown_room(Rule(), [spot], SCALE, [track])[0], 0.)

    def test_a_glimpse_is_not_a_scan(self):
        spot = Spot("点", *P(500, 500), 100.)
        track = lambda y: np.array([(t, *P(300 + 10 * t, y), 100.) for t in np.arange(0., 40., .25)])
        near, edge, far = (float(flown_room(Rule(), [spot], SCALE, [track(500 + gap)])[0]) for gap in (60., 99.9, 130.))
        self.assertGreater(near, 35.)
        self.assertLess(edge, 0.)                    # 只在范围里待了不到一秒
        self.assertLess(far, -29.)

    def test_only_what_the_software_looks_at_counts(self):
        """人在范围里，软件没看画面，账上就没有，跑完还要回来补：卡住几秒、丢了定位、一到终点就传送。规矩和 swept.py 的「确认扫到」一样。"""
        spot, looks = Spot("点", *P(500, 500), 100.), np.array([(t, *P(300 + 10 * t, 580), 100., 1.) for t in np.arange(0., 40., .5)])
        t, places = looks[:, 0], swept.Spots.build(SimpleNamespace(data=SimpleNamespace(
            surface=SimpleNamespace(sample=lambda x, z: np.full(len(x), 100.)), world=lambda x, y: (x, y)), scale=SCALE), [("点", "某只", spot.x, spot.y)])
        empty, blank = np.zeros((0, 0)), np.array([1., *(np.nan,) * 4])
        for name, some, right in (("一直在看", looks, True), ("在范围里的十二秒都没看", looks[(t < 14.2) | (t > 25.8)], False),
                                  ("后来又看够了", looks[(t < 14.2) | (t > 21.)], True), ("隔四秒，前后各看到一眼", looks[(t < 15.2) | (t > 25.2)], False),
                                  ("进了范围一秒多就传送走", looks[t < 15.3], False), ("进了范围两秒多才走", looks[t < 16.8], True),
                                  ("定位断断续续", np.where(((t % 1.5) < .4)[:, None], blank, 1.) * looks, False), ("一眼都没看", looks[:0], False)):
            with patch.multiple(swept, SLACK_M=0., NEAR_M=0.):                # 它确认时多留的几米误差，这里算在富余里
                book = swept.Book("test", "", swept.Cells("test", "", SCALE, *(empty,) * 4, SimpleNamespace()), places)
                for row in some.tolist():
                    book.observe(*row[:4], sigma=0.) if math.isfinite(row[3]) else book.lose(row[0])
            self.assertEqual(book.seen[0] == swept.SURE, right, name)
            self.assertEqual(float(flown_room(Rule(), [spot], SCALE, [some])[0]) >= 0., right, name)


class SeenFrom(unittest.TestCase):
    def test_all_at_once_is_the_same_as_one_by_one(self):
        """判据是个球的时候一次算一整片，和一格一格算的一模一样；只有压在边上的，小数点后几位不同可以差一两格。"""
        s = sky(cliff, stations=((100, 512),))
        reached = np.random.default_rng(2).random(s.size ** 2) < .95
        for ball in (100., 260., 700.):
            with self.subTest(ball=ball):
                fast, slow = (Sight(s, scattered(70), Rule(ball=ball, tall=tall), 14., reached) for tall in (math.inf, 1e9))
                off = sum((a ^ b).bit_count() for one, two in zip((*fast.view, fast.always), (*slow.view, slow.always)) for a, b in zip(one, two))
                self.assertLessEqual(off, 3)
                for one, two in zip(fast.cells, slow.cells):
                    self.assertLessEqual(len(one), Sight.MOST)
                    self.assertGreaterEqual(len(set(one.tolist()) & set(two.tolist())), len(one) - 2)


class Places(unittest.TestCase):
    def test_places_become_spots(self):
        """同一个刷新点的几处站位编号相同；不知道脚下多高的取地表。"""
        found = spots_at(ground(), [snap.Stand("kiboHabitat.7~0", "某只", *P(300, 500), 130.), snap.Stand("kiboHabitat.7~1", "某只", *P(310, 500))])
        self.assertEqual([(s.key, s.name, s.z) for s in found], [("7", "某只", 130.), ("7", "某只", 100.)])

    def test_places_in_a_walled_cave_are_seen_from_the_boss(self):
        """怯影之翼的洞四面是空气墙，只能传送到它旁边去看。"""
        places = [(1322, 3160), (1426, 3663), (1204, 3147), (4000, 4000)]                  # 洞里、洞外 84 米、洞里、别处
        port, = teleport.BOSS_PORTS["xysg"][4:]
        self.assertEqual((shut_in("xysg", places), shut_in("fls", places), shut_in("xysg", [])), ([(port, [0, 2])], [], []))
        with patch.dict(teleport.BOSS_PORTS, {"xysg": ()}):                                # 没有能传送进去的
            self.assertEqual(shut_in("xysg", places), [])

    def test_two_caves_take_two_looks(self):
        near, far = (teleport.BossPort(name, *at, at) for name, at in (("甲", (1300, 3200)), ("乙", (1300, 3000))))
        with patch.dict(teleport.BOSS_PORTS, {"xysg": (near, far)}), patch("src.kibo.route_design.walled_off", lambda region, x, y: True):
            self.assertEqual(shut_in("xysg", [(1300, 2700), (1300, 3500), (1310, 3510), (4000, 4000)]), [(near, [1, 2]), (far, [0])])


class Design(unittest.TestCase):
    def test_every_reachable_spot_is_scanned(self):
        s = sky(stations=((100, 512), (800, 200), (700, 850)))
        wanted = scattered(40)
        plan = design(s, wanted, QUICK)
        self.assertEqual(plan.missed, ())
        self.assertLess(max(closest(plan, w) for w in wanted), 100.)
        self.assertLess(plan.seconds, 420.)          # 逐个飞过去要十分钟以上

    def test_same_seed_gives_the_same_route(self):
        s, wanted = sky(stations=((100, 512), (800, 200))), scattered(15)
        first, second = (design(s, wanted, QUICK) for _ in range(2))
        self.assertEqual([b.points for b in first.blocks], [b.points for b in second.blocks])

    def test_a_far_corner_is_reached_by_teleport(self):
        """两头各一堆，中间 700 米：各从自己旁边的传送点起飞，不直接飞过去。"""
        s = sky(stations=((100, 512), (900, 512)))
        plan = design(s, spots((120, 420), (150, 600), (880, 430), (860, 610)), QUICK)
        self.assertEqual({b.station.name for b in plan.blocks}, {"传送点1", "传送点2"})
        self.assertLess(sum(b.metres for b in plan.blocks), 300.)

    def test_routes_stay_out_of_forbidden_places(self):
        s = sky(stations=((100, 512),), zones=((350, 250, 650, 750),), bosses=((800, 800, 60.),))
        plan = design(s, spots((300, 500), (700, 500), (800, 800), (500, 200), (330, 760)), QUICK)
        self.assertEqual(plan.missed, ())
        for block in plan.blocks:
            line = np.array([block.station.spot, *block.points]) * SCALE
            for a, b in zip(line, line[1:]):
                at = np.linspace(a, b, 200)
                self.assertFalse(((at[:, 0] > 350) & (at[:, 0] < 650) & (at[:, 1] > 250) & (at[:, 1] < 750)).any())
                self.assertGreater(np.hypot(*(at - (800, 800)).T).min(), 60.)

    def test_spots_out_of_reach_are_listed_with_the_reason(self):
        s = sky(zones=((300, 300, 700, 700),))
        plan = design(s, spots((200, 512), (500, 500)), QUICK)
        self.assertEqual([(w.key, "能飞到的地方离它最近 20" in why) for w, why in plan.missed], [("点1", True)])

    def test_a_pocket_nobody_can_fly_into_does_not_count_as_reachable(self):
        """站位在一圈墙里面：里面也有能飞的格子，可是哪个传送点都飞不进去。"""
        s = sky(zones=((400, 300, 700, 310), (400, 690, 700, 700), (400, 300, 410, 700), (690, 300, 700, 700)))
        plan = design(s, spots((200, 512), (550, 500)), QUICK)
        self.assertEqual([w.key for w, _ in plan.missed], ["点1"])
        self.assertLess(plan.seconds, 60.)

    def fit(self, s, wanted, fly, **more):
        """排好、修过，再照修好的飞一遍：(排的结果, 每个站位富余几米)。"""
        plan = design(s, wanted, Options(starts=1, search=6000, margin_m=2., **more), fly)
        return plan, flown_room(Rule(), wanted, SCALE, [fly(b.points, b.station, 1).looks for b in plan.blocks])

    def test_real_flight_decides_what_was_scanned(self):
        """实际飞的时候切弯、飞得高，照估计排的会漏；照实际航迹修过以后全扫到，也没有绕太远。"""
        s, wanted = sky(stations=((100, 512), (800, 200), (700, 850))), scattered(40)
        plan, left = self.fit(s, wanted, lambda points, station, run: glide(points, station, cut=15., high=30.))
        self.assertGreater(plan.log[0]["missing"][0], 0)
        self.assertEqual(plan.late, ())
        self.assertLess(plan.log[-1]["minutes"], 1.25 * plan.log[0]["minutes"])
        self.assertGreaterEqual(left.min(), 0.)
        self.assertGreater(np.percentile(left, 10), 8.)      # 实飞和模拟会差几米到十几米，不能压着边扫

    def test_a_spot_seen_only_from_beside_a_wall_is_scanned(self):
        """站位在禁区里面 80 米，只有贴着禁区边上那几米宽的地方才看得到；飞的时候又会提前转弯。"""
        s = sky(stations=((100, 512),), zones=((400, 300, 600, 700),))
        plan, _ = self.fit(s, spots((480, 500), (200, 300)), lambda points, station, run: glide(points, station, cut=15., high=30.))
        self.assertEqual((plan.missed, plan.late), ((), ()))
        for block in plan.blocks:
            line = np.array([block.station.spot, *block.points]) * SCALE
            self.assertLess(line[:, 0].max(), 400. - 3.)

    def test_a_spot_missed_only_in_other_runs_is_fixed_too(self):
        """修的那一趟扫到了、换一趟就漏的，也要补上。"""
        s, wanted = sky(stations=((100, 512), (800, 200), (700, 850))), scattered(40)
        plan, _ = self.fit(s, wanted, lambda points, station, run: glide(points, station, cut=6. if run == 11 else 26., high=25.))
        self.assertEqual(plan.late, ())

    def test_a_place_where_any_run_bumps_is_dodged(self):
        """模拟里在哪里擦碰过，就从旁边绕开；修的那一趟没碰到、换一趟才碰到的也算。"""
        for bumpy in (range(99), (21, 22, 23)):
            def fly(points, station, run):
                flight = glide(points, station)
                near = np.nonzero(np.hypot(*(flight.track[:, 1:3] * SCALE - (300, 512)).T) < 8.)[0]
                flight.hits = [tuple(flight.track[near[0], :3])] if len(near) and run in bumpy else []
                return flight
            s, wanted = sky(stations=((100, 512),)), spots((500, 512), (640, 512))
            plan, left = self.fit(s, wanted, fly)
            self.assertEqual(plan.log[-1]["bumps"], [0, 0, 0])
            self.assertGreater(len(fly(plan.blocks[0].points, plan.blocks[0].station, 21).track), 100)
            self.assertGreaterEqual(left.min(), 0.)

    def test_a_flight_that_swings_into_a_forbidden_place_is_moved_away(self):
        """画的线没进禁区，可是转弯甩进去了：航点要再让开一些。"""
        def fly(points, station, run):
            flight = glide(points, station, cut=3.)
            step = np.gradient(flight.track[:, 1:3], axis=0)
            flight.track[:, 1:3] += 8. * np.column_stack([-step[:, 1], step[:, 0]])[np.maximum(0, np.arange(len(step)) - 3)]       # 一直偏在航线右边二十米
            flight.looks = flight.track[::2]
            return flight
        s, wanted = sky(stations=((100, 512),), zones=((400, 200, 600, 800),)), spots((440, 300), (440, 400), (440, 500), (440, 600), (440, 700))
        plan, left = self.fit(s, wanted, fly)
        self.assertGreaterEqual(left.min(), 0.)
        for b in plan.blocks:
            x, y = fly(b.points, b.station, 11).track[:, 1:3].T * SCALE
            self.assertFalse(((x > 400.) & (x < 600.) & (y > 200.) & (y < 800.)).any())

    def test_a_spot_in_reach_from_outside_a_pocket_is_not_given_up(self):
        """一圈墙里外都有能飞的格子，里面的更近可是飞不进去：外面够得着就要算能扫到。"""
        s = sky(zones=((400, 300, 700, 310), (400, 690, 700, 700), (400, 300, 410, 700), (690, 300, 700, 700)))
        self.assertEqual(design(s, spots((480, 500)), QUICK).missed, ())

    def test_simulated_design_repeats_exactly(self):
        s, wanted = sky(stations=((100, 512), (800, 200))), scattered(15)
        fly = lambda points, station, run: glide(points, station, cut=15. + run % 3, high=30.)
        first, second = (design(s, wanted, Options(starts=2, search=2000), fly) for _ in range(2))
        self.assertEqual(([b.points for b in first.blocks], first.log), ([b.points for b in second.blocks], second.log))

    def test_a_lucky_run_does_not_decide_which_start_is_best(self):
        """从头找几遍走法以后要挑一遍：修边用的那一趟碰巧飞得快不算数，换几趟飞，照平均挑。"""
        def minutes(late):
            """每遍走法报的分钟数。late：修边那一趟看不出来、换几趟每块都要多飞的秒数。"""
            def fly(points, station, run):
                flight = glide(points, station)
                flight.seconds += late * (run != 11)
                return flight
            said = []
            design(sky(stations=((100, 512), (800, 200))), scattered(12), Options(starts=2, search=2000, trims=0), fly, tell=said.append)
            return [float(text.split("模拟 ")[1].split(" 分钟")[0]) for text in said if "遍找走法" in text]
        for usual, slow in zip(minutes(0.), minutes(300.)):
            self.assertGreaterEqual(slow, usual + 4.9)

    def test_places_where_it_gets_stuck_or_climbs_on_the_spot_are_dodged(self):
        """被困、原地猛升几十米，也从旁边绕开。"""
        def fly(points, station, run, kind):
            flight = glide(points, station)
            near = np.nonzero(np.hypot(*(flight.track[:, 1:3] * SCALE - (300, 512)).T) < 8.)[0]
            if len(near) and kind == "被困":
                flight.stuck = [tuple(flight.track[near[0], :3])]
            elif len(near):                                  # 停在那里四秒，升四十米
                at, tail = flight.track[near[0]], flight.track[near[0] + 1:].copy()
                rise = np.array([(at[0] + .25 * k, at[1], at[2], at[3] + 2.5 * k) for k in range(1, 17)])
                tail[:, 0] += 4.
                flight.track, flight.seconds = np.vstack([flight.track[:near[0] + 1], rise, tail]), flight.seconds + 4.
                flight.passed = np.where(flight.passed > at[0], flight.passed + 4., flight.passed)
            return flight
        s, wanted = sky(stations=((100, 512),)), spots((500, 512), (640, 512))
        for kind in ("被困", "猛升"):
            plan, left = self.fit(s, wanted, lambda points, station, run: fly(points, station, run, kind))
            line = np.vstack([glide(b.points, b.station).track[:, 1:3] * SCALE for b in plan.blocks])
            self.assertGreater(np.hypot(*(line - (300, 512)).T).min(), 8., kind)
            self.assertGreaterEqual(left.min(), 0.)

    def test_a_long_block_is_split_where_the_software_would_cut_it(self):
        """中间经过另一个传送点、又太长：软件会切开，切口前那一段就不飞了，所以排的时候就分成两块。"""
        s = sky(stations=((60, 512), (512, 560)))
        cut = lambda points: [(k, s.stations[1]) for k, p in enumerate(points) if k and math.dist(p, s.stations[1].spot) * SCALE < 90.][:1]
        plan = design(s, spots(*((x, 512) for x in range(120, 1000, 80))), QUICK, cut=cut)
        for block in plan.blocks:
            self.assertEqual(cut(block.points), [])
        self.assertEqual(plan.missed, ())

    def test_blocks_the_software_would_cut_cost_more(self):
        s = sky(stations=((60, 512), (512, 560)))
        short = Options(starts=1, search=6000, block_m=800.)
        tour = Tour(s, spots((500, 300)), short)
        run = [s.cell(*P(x, y)) for x, y in ((100, 512), (480, 512), (512, 512), (980, 512))]
        self.assertEqual(tour._cuts(run, 920.), 1)
        self.assertEqual(tour._cuts([*run[:3], s.cell(*P(700, 512))], 640.), 0)            # 不到 800 米，不切
        alone = Tour(sky(stations=((60, 512),)), spots((500, 300)), short)
        self.assertEqual(alone._cuts(run, 920.), 0)                                        # 半路没有传送点，不切
        lap = [s.cell(*P(x, y)) for x, y in ((480, 512), (540, 512), (980, 512), (980, 900), (540, 620), (480, 620), (60, 900))]
        metres = tour.entry(run[0])[2] + sum(tour.leg(a, b)[2] for a, b in zip([run[0], *lap], lap))
        self.assertEqual(tour._cuts([run[0], *lap], metres), 2)                            # 绕一大圈两次经过同一个传送点：切两刀，罚两次

    def test_design_only_uses_stations_the_software_would_pick(self):
        s, wanted = sky(stations=((100, 512), (800, 200))), spots((300, 500), (700, 260))
        plan = design(s, wanted, QUICK, legal=lambda station, p: station.name == "传送点2" and math.dist(p, station.spot) * SCALE < 70.)
        self.assertEqual({b.station.name for b in plan.blocks}, {"传送点2"})
        for b in plan.blocks:
            self.assertLess(math.dist(b.points[0], b.station.spot) * SCALE, 70.)

    def test_a_place_seen_only_while_flying_along_the_cliff(self):
        """崖脚下的，沿着崖飞才够低、看得到；从传送点直着过去已经在爬坡了，看不到。要换个方向飞一小段，不能试一次就放弃。"""
        tour = Tour(sky(), spots((500, 512)), QUICK)
        tour.sight.view = [view if way == 4 else [0] * len(view) for way, view in enumerate(tour.sight.view)]         # 只有南北向飞过去看得到
        self.assertEqual(tour.total(tour.solve([], 1500))[1], 1)

    def test_never_takes_off_under_a_rock(self):
        s = sky(solids=((85, 497, 115, 527, 130., 145.),), stations=((100, 512), (800, 200)))
        self.assertEqual({b.station.name for b in design(s, spots((200, 500), (700, 260)), QUICK).blocks}, {"传送点2"})

    def test_no_block_has_a_single_or_a_repeated_waypoint(self):
        """只有一个点、或者有重复点的，软件会当成坏路线。"""
        a, b = P(300, 500), P(400, 500)
        for points, count in (([a], 2), ([a, a], 2), ([a, a, b, b], 2), ([a, (a[0] + .1, a[1]), b], 2), ([a, b, a], 3)):
            fixed = tidy(points, P(260, 500), SCALE)
            self.assertEqual((fixed[0], len(fixed)), (a, count))
            self.assertTrue(all(math.dist(p, q) * SCALE > 1. for p, q in zip(fixed, fixed[1:])))
        for route in design(sky(), spots((160, 530)), QUICK).routes():
            line = [(w.x, w.y) for w in route.waypoints]
            self.assertGreaterEqual(len(line), 2)
            self.assertTrue(all(p != q for p, q in zip(line, line[1:])))

    def test_first_waypoint_is_where_the_software_picks_that_station(self):
        s = sky(stations=((100, 512),))
        tour = SimpleNamespace(sky=s, entry=lambda cell: (0., 0, 0., 0, ()))
        run = [s.cell(*P(300, 512)), s.cell(*P(400, 512))]
        points, station = outline(tour, run)
        self.assertAlmostEqual(math.dist(points[0], station.spot) * SCALE, 40., delta=.1)
        self.assertEqual(points[1:], [s.pixel(c) for c in run])
        far = lambda _, p: math.dist(p, station.spot) * SCALE > 45.          # 太近的地方软件会选别的传送点
        self.assertAlmostEqual(math.dist(outline(tour, run, far)[0][0], station.spot) * SCALE, 50., delta=.1)

    def test_a_block_never_ends_where_the_next_one_starts(self):
        """离得不到 60 米，软件不传送，却会在空中按一次「退出骑乘」。"""
        make = lambda x0, x1: Block(None, (P(x0, 500), P(x1, 500)), 0., 0.)
        blocks = [make(100, 300), make(340, 500), make(700, 900)]
        for order in (in_order(blocks, SCALE), in_order(blocks[::-1], SCALE)):
            self.assertEqual(len(order), 3)
            for a, b in zip(order, order[1:]):
                self.assertGreater(math.dist(a.points[-1], b.points[0]) * SCALE, 60.)

    def test_saved_files_read_like_the_bundled_routes(self):
        plan = design(sky(), spots((300, 500), (400, 600)), QUICK)
        with tempfile.TemporaryDirectory() as folder:
            paths = plan.save(folder, data_version="1")
            self.assertEqual([p.name for p in paths], [f"full-test-{k:02d}.json" for k in range(1, len(paths) + 1)])
            route = Route.load(paths[0])
            self.assertEqual((route.region, route.source, route.arrive_m, route.replay), ("test", "planned", 10., True))
            self.assertEqual(set(json.loads(paths[0].read_text(encoding="utf-8"))),
                             {"source", "name", "region", "arrive_m", "waypoints", "replay", "mesh_metadata"})
            self.assertEqual(route.mesh_metadata["data_version"], "1")


class Coast(unittest.TestCase):
    """不进模拟，照估计飞一遍。"""

    def test_it_flies_like_the_estimate(self):
        s = sky(ridge)
        flight = coast(s, s.stations[0], [P(300, 512), P(800, 512)])
        t, x, y, z = flight.track.T
        self.assertAlmostEqual(flight.seconds, s.seconds(P(100, 512), P(800, 512)) + rc.slow_start(700.) + 2.4, delta=3.)
        self.assertAlmostEqual(flight.metres, 690., delta=1.)
        self.assertGreater(np.interp(512., x * SCALE, z), 170.)                # 翻得过中间那道六十米高的山梁
        self.assertAlmostEqual(np.interp(250., x * SCALE, z), 119., delta=2.)
        self.assertTrue((np.diff(t) >= 0.).all() and np.diff(flight.looks[:, 0]).max() < 1.)
        self.assertGreater(flight.looks[0, 0], 2.)                             # 从地上升起来那两秒，软件还不知道自己多高，不记账

    def test_it_waits_and_looks_at_the_end(self):
        """软件离最后一个点 10 米就停下，悬停着再看两秒才传送走。"""
        flight = coast(sky(), sky().stations[0], [P(300, 512), P(300, 700)])
        self.assertAlmostEqual(math.dist(flight.looks[-1, 1:3], P(300, 700)) * SCALE, 10., delta=.1)
        self.assertAlmostEqual(math.dist(flight.track[np.searchsorted(flight.track[:, 0], flight.passed[0]), 1:3], P(300, 512)) * SCALE, 10., delta=.1)
        self.assertEqual((len(flight.passed), flight.passed[-1] + 2.), (2, flight.seconds))
        still = flight.looks[flight.looks[:, 0] >= flight.passed[-1]]
        self.assertEqual((len(still), np.ptp(still[:, 1:], axis=0).tolist()), (5, [0., 0., 0.]))

    def test_it_comes_down_no_faster_after_a_turn(self):
        """高度表每个方向一张，换个方向，悬崖边上能一下子低六七十米；人每往前一米最多降 0.7 米。"""
        s = sky(cliff, stations=((460, 512),))
        flight = coast(s, s.stations[0], [P(380, 512), P(380, 700)])
        far, z = np.r_[0., np.cumsum(np.hypot(*np.diff(flight.track[:, 1:3], axis=0).T) * SCALE)], flight.track[:, 3]
        for k in range(len(z)):                                                # 表是八米一格的，差一格不算
            self.assertGreater((z[k:] - z[k] + rc.SINK * (far[k:] - far[k])).min(), -rc.SINK * rc.CELL_M - .01, far[k])
        self.assertAlmostEqual(flight.track[-1, 3], 119., delta=4.5)           # 该降的还是降到位

    def test_a_point_next_to_the_last_one_takes_no_time(self):
        flight = coast(sky(), sky().stations[0], [P(300, 512), P(292, 512)])
        self.assertEqual(flight.passed[0], flight.passed[1])


class CatchUp(unittest.TestCase):
    """跑完以后回头补漏：漏掉的几处排成几程（KiboRouteTask._backfill_tour 用它）。"""
    STOPS = (100, 512), (800, 200), (700, 850)

    def places(self, *at, z=100.):
        return [snap.Stand(f"kiboHabitat.{k}~0", f"某只{k}", *P(x, y), z) for k, (x, y) in enumerate(at)]

    def seen(self, plan, places):
        """真的去飞：离航点 10 米就转弯，软件每 0.75 秒才看一眼，到最后一个点跟前停下再看两秒。三种凑巧里最差的那种，每处富余几米。"""
        wanted, least = spots_at(ground(), places), []
        for late in range(3):
            tracks = [glide(b.points, b.station, cut=10., high=25.).track for b in plan.blocks]
            looks = [np.vstack([t[1 + late::3], *(t[-1:] + [.5 * k, 0., 0., 0.] for k in range(1, 5))]) for t in tracks]
            least.append(flown_room(Rule(), wanted, SCALE, looks))
        return np.min(least, axis=0)

    def test_everything_missed_is_seen_this_time(self):
        rng = random.Random(3)
        for count in (1, 2, 5, 14):
            places = self.places(*((rng.uniform(80, 940), rng.uniform(80, 940)) for _ in range(count)))
            plan = catch_up(sky(stations=self.STOPS), places)
            self.assertEqual(plan.missed, ())
            self.assertGreater(self.seen(plan, places).min(), 10., count)      # 12-22 实飞：一程的末尾只看了 1.27 秒，白飞一程
            self.assertLess(plan.seconds, 60. * count + 30.)

    def test_a_place_seen_only_from_beside_a_wall(self):
        """只有贴着禁区边上那几米宽的地方看得到：留不了那么多余地，也要去，而且要看够一秒半。"""
        s, places = sky(zones=((400, 300, 600, 700),)), self.places((475, 500))
        plan = catch_up(s, places)
        self.assertEqual(plan.missed, ())
        self.assertGreaterEqual(self.seen(plan, places)[0], 0.)

    def test_the_leg_that_shows_most_per_second_goes_first(self):
        s = sky(stations=self.STOPS[:2])
        places = self.places((900, 480), *((130 + 12 * k, 560) for k in range(5)))
        plan = catch_up(s, places)
        self.assertEqual([b.station.name for b in plan.blocks], ["传送点1", "传送点2"])

    def test_what_does_not_fit_in_the_time_left_is_not_flown(self):
        s = sky(stations=self.STOPS[:2])
        places = self.places((900, 480), *((130 + 12 * k, 560) for k in range(5)))
        whole = catch_up(s, places)
        plan = catch_up(s, places, left_s=whole.seconds - 5.)
        self.assertEqual([b.station.name for b in plan.blocks], ["传送点1"])
        self.assertEqual([(w.key, why) for w, why in plan.missed], [("kiboHabitat.0~0", NO_TIME)])
        self.assertLessEqual(plan.seconds, whole.seconds - 5.)
        none = catch_up(s, places, left_s=20.)                                 # 光传送一次就要 26 秒
        self.assertEqual((none.blocks, {why for _, why in none.missed}, len(none.missed)), ((), {NO_TIME}, 6))

    def test_a_long_leg_is_flown_as_far_as_time_allows(self):
        s, places = sky(), self.places(*((x, 512) for x in range(150, 960, 90)))
        plan = catch_up(s, places, left_s=75.)
        self.assertEqual(len(plan.blocks), 1)
        self.assertTrue(55. < plan.seconds <= 75.)
        flown = self.seen(plan, places) >= 0.
        self.assertGreaterEqual(flown.sum(), 5)
        self.assertEqual({w.key for w, why in plan.missed if why == NO_TIME}, {p.id for p, on in zip(places, flown) if not on})

    def test_places_out_of_reach_say_why(self):
        plan = catch_up(sky(zones=((300, 300, 700, 700),)), self.places((200, 512), (500, 500)))
        self.assertEqual([(w.key, "能飞到的地方离它最近 20" in why) for w, why in plan.missed], [("kiboHabitat.1~0", True)])
        nowhere = catch_up(sky(zones=((300, 300, 700, 700),)), self.places((500, 500)))
        self.assertEqual((nowhere.blocks, len(nowhere.missed)), ((), 1))

    def test_a_place_nobody_can_aim_at_is_not_flown_to(self):
        """石柱顶上的那只：全图只有一格、朝一个方向飞的时候看得到，排不进去。别拿「时间不够」搪塞，也别回回白飞。"""
        with patch.object(Tour, "solve", lambda self, runs, tries: []):
            plan = catch_up(sky(), self.places((300, 500)))
        self.assertEqual((plan.blocks, [why for _, why in plan.missed]), ((), [TOO_TIGHT]))

    def test_a_place_seen_only_when_flown_at_from_the_right_side(self):
        """2026-12-22 复查：崖脚下的一只，南边进不去，只有北边一道窄边看得到它；横着飞要翻悬崖，太高看不到，要从北边直着进去。
        原来只在那道窄边里挑两格飞，方向总是横着的，写成「飞不准」就不去了。新芽真有六处。"""
        for edge, x, closer in itertools.product((436, 446), (380, 390), (False, True)):
            s, places = sky(cliff, stations=((100, 100),), zones=((250, edge, 400, 1000),)), self.places((x, 512))
            plan = catch_up(s, places, closer=closer)
            self.assertEqual((len(plan.blocks), plan.missed), (1, ()), (edge, x, closer))
            block = plan.blocks[0]
            self.assertGreaterEqual(float(flown_room(Rule(), spots_at(s.ground, places), SCALE, [coast(s, block.station, block.points).looks])[0]), 0., (edge, x, closer))

    def test_taking_off_from_a_high_platform_it_first_comes_down(self):
        """2026-12-22 复查：弗利斯「执言者祭坛」的落脚处比旁边高九十米，一百多米外的几只，刚到跟前人还在半空，看不到；排线却以为已经降下来了，两遍都白飞。"""
        s = sky(platform, limit=420., stations=((500, 512),))
        for at in ((610, 512), (590, 590), (500, 400), (420, 440)):
            places = self.places(at, z=200.)
            for closer in (False, True):
                plan = catch_up(s, places, closer=closer)
                self.assertEqual((len(plan.blocks), plan.missed), (1, ()), (at, closer))
                self.assertGreaterEqual(self.down(s, plan, places)[0], 0., (at, closer))

    def down(self, s, plan, places):
        """从高台上起飞：每往前 1 米最多降 0.7 米，也不低过地面上 15 米。每处富余几米。"""
        looks = []
        for block in plan.blocks:
            track, z = glide(block.points, block.station, cut=10.).track, block.station.z + 15.
            for row, step in zip(track[1:], np.hypot(*np.diff(track[:, 1:3], axis=0).T) * SCALE):
                z = row[3] = max(s.ground.surface(*row[1:3]) + 15., z - .7 * step)
            looks.append(np.vstack([track[2::2], *(track[-1:] + [.5 * k, 0., 0., 0.] for k in range(1, 5))]))
        return flown_room(Rule(), spots_at(s.ground, places), SCALE, looks)

    def test_a_flight_that_would_see_nothing_is_not_flown(self):
        """照着飞一遍，离看得到还差得远：不去，说飞不准，别白飞一趟。"""
        with patch("src.kibo.route_design.flown_room", lambda rule, spots, scale, looks: np.full(len(spots), -40.)):
            plan = catch_up(sky(), self.places((300, 500)))
        self.assertEqual((plan.blocks, [why for _, why in plan.missed]), ((), [TOO_TIGHT]))

    def test_the_second_time_it_goes_closer(self):
        """上一遍飞过了还没算扫到，多半是离得远：原样再飞一遍，多半还是不算。"""
        s, places = sky(stations=self.STOPS), self.places((400, 300), (600, 640))
        first, second = (self.seen(catch_up(s, places, closer=closer), places).min() for closer in (False, True))
        self.assertGreater(second, first + 10.)

    def test_only_stations_the_software_would_pick(self):
        plan = catch_up(sky(stations=self.STOPS), self.places((300, 500), (700, 260)), legal=lambda station, p: station.name == "传送点2")
        self.assertEqual({b.station.name for b in plan.blocks}, {"传送点2"})


class Tool(unittest.TestCase):
    """tools/design_routes.py：只换自己写的文件，起飞点照软件的规矩挑。"""

    def test_only_its_own_old_files_are_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = design(sky(), spots((300, 500)), QUICK).save(folder)
            self.assertEqual(tool.written(folder, "test"), paths)
            Path(folder, "full-test-99.json").write_text('{"name": "别人放的"}', encoding="utf-8")
            with self.assertRaises(SystemExit):
                tool.written(folder, "test")
            self.assertEqual(len(list(Path(folder).glob("*.json"))), len(paths) + 1)       # 一个都没动

    def test_first_waypoint_must_be_reachable_wherever_it_lands(self):
        """落地会偏几米；偏了以后到第一个航点的连线不合法，软件就不直飞了。"""
        for y, fine in ((490, True), (500, False)):
            station = rc.Station("甲", P(100, y), P(100, y), 100.)
            soft = SimpleNamespace(scale=SCALE, gate=lambda *a, **k: station, legal=lambda a, b: a == b or a[1] <= P(0, 505)[1])
            with patch.object(tool.cr, "software", lambda region: soft):
                self.assertIs(tool.pilot("test")[1](station, P(140, y)), fine)

    def test_report_says_what_cannot_be_scanned(self):
        plan = design(sky(zones=((300, 300, 700, 700),)), spots((200, 512), (500, 500)), QUICK)
        told = json.loads(json.dumps(tool.report(plan, QUICK, "1"), ensure_ascii=False))
        self.assertEqual(([row["point"] for row in told["cannot_scan"]], len(told["blocks"])), (["点1"], len(plan.blocks)))


@unittest.skipUnless(game_data.packages(game_data.ROOT), "本机没有数据包")          # 只看展开好的。不写在哪找，会把随软件带的包展开到项目自己的 user_data 里
class Real(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch("src.kibo.data_pack.prepare", return_value=False))

    def test_estimated_seconds_match_the_simulated_flight(self):
        """真实地形上随便挑两点：估的用时（起飞、爬升、绕路都算）和模拟里飞出来的，误差中位不到一成。"""
        from tools import compare_routes as cr
        s = rc.open_sky("xysg", territory=Path("没有这个文件"))     # 首领领地用默认的：本机学到新的，挑的点就全变了
        soft, rng, errors = cr.software("xysg"), random.Random(2), []
        free = np.nonzero(s.free.ravel())[0].tolist()
        while len(errors) < 12:
            a, b = rng.choice(free), rng.choice(free)
            seconds, cells = s.way(a, b)
            land = soft.ground.surface(*s.pixel(a))
            if not 10. < seconds < 60. or land is None:
                continue
            metres = sum(math.dist((s.x[p], s.y[p]), (s.x[q], s.y[q])) for p, q in zip(cells, cells[1:]))
            guess = s.takeoff(rc.Station("", s.pixel(a), s.pixel(a), land), a) + seconds + rc.slow_start(metres)
            flight = cr.fly("xysg", soft.ground, [s.pixel(c) for c in cells[1:]], s.pixel(a), len(errors), lost=0., allowed=soft.allowed)
            if not flight.stuck:
                errors.append(abs(guess / flight.seconds - 1.))
        self.assertLess(float(np.median(errors)), .1)


if __name__ == "__main__":
    unittest.main()
