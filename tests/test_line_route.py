"""画线变路线、给登记点排走法（src/kibo/line_route.py）。约定见 docs/spec/line-route.md。

前面几组用 1 公里见方的假地图，不需要本机数据包；最后一组用真实地图，没有数据包就跳过。
假地图里的坐标都写米，原点在左上角，x 向右、y 向下。
"""
import math
import random
import tempfile
import time
import unittest
from collections import Counter
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from src.kibo import caves, game_data, line_route as lr
from src.kibo.colliders import Table
from src.kibo.exact_ground import ExactGround, need_grid
from src.kibo.game_data import Grid, RegionData
from src.kibo.no_go import Zone
from src.kibo.route import Route
from src.kibo.swept import Rule

SIDE = 1024
SCALE = SIDE / 8192


def P(x, y):
    return x / SCALE, y / SCALE


def metres(points):
    return np.array(points, float) * SCALE


def flat(x, y):
    return np.full(x.shape, 100.)


@lru_cache(maxsize=2)
def ground(height=flat, limit=300., clearance=15.):
    """假地形：height(x, y) 给每一处多高。"""
    c = np.arange(SIDE) + .5
    xx, yy = np.meshgrid(c, c)
    values = np.round(height(xx, yy)[::-1] / game_data.UNIT_M).astype(np.int16)      # 世界 z 朝上，和底图的 y 相反
    grid = Grid(-SIDE / 2, -SIDE / 2, 1., values)
    solids = Table(-SIDE / 2, -SIDE / 2, SIDE, SIDE, 1., np.zeros(SIDE * SIDE + 1, np.int32), np.zeros(0, np.float32), np.zeros(0, np.float32))
    data = RegionData("test", "1", (0., 0.), float(SIDE), grid, grid, np.zeros(values.shape, np.uint8), solids, limit, ())
    return ExactGround(data, clearance, None, needs=need_grid(data, clearance))


def box(x0, y0, x1, y1):
    return [P(x0, y0), P(x1, y0), P(x1, y1), P(x0, y1)]


@lru_cache(maxsize=6)
def world(height=flat, limit=300., stations=((100, 512),), bosses=(), zones=(), edge=(20, 20, 1004, 1004), targets=(), bare=False, clearance=15.):
    """targets 每一处是 (x, y)，或者 (x, y, 站的地方多高)。"""
    return lr.build_map(
        "test", SCALE, edges=[np.array(box(*edge), np.float32)],
        stations=[lr.Station(*P(x, y), f"传送点{k}") for k, (x, y) in enumerate(stations, 1)],
        bosses=[lr.Boss(*P(x, y), r, name) for x, y, r, name in bosses],
        zones=[("城区", Zone({"polygon": box(*z), "margin_m": 0.}, SCALE)) for z in zones],
        ground=None if bare else ground(height, limit, clearance),
        targets=[SimpleNamespace(id=f"t{k}", x=P(x, y)[0], y=P(x, y)[1], z=z[0] if z else None) for k, (x, y, *z) in enumerate(targets)])


def line(*points, step=5.):
    """把几个拐点连成鼠标拖出来那样密的点。"""
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        n = max(1, round(math.dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
    return [P(*p) for p in out]


def dense(result):
    """路线上每半米取一点（米），块和块之间不连。"""
    out = []
    for block in result.blocks:
        for a, b in zip(metres(block.points), metres(block.points)[1:]):
            n = max(1, math.ceil(math.dist(a, b) * 2))
            out += [a + (b - a) * k / n for k in range(n + 1)]
    return np.array(out)


def gap_to(points, path):
    """每个点离折线 path（米）最近多远。"""
    a, b = np.array(path[:-1], float), np.array(path[1:], float)
    d = b - a
    size = np.maximum(1e-9, (d * d).sum(1))
    p = np.asarray(points, float)[:, None, :]
    t = np.clip(((p - a) * d).sum(2) / size, 0, 1)
    return np.hypot(*np.moveaxis(p - (a + t[..., None] * d), 2, 0)).min(1)


def kinds(result):
    return [c.kind for c in result.changes]


def unexplained(world, drawn, result, most=30.):
    """路线上离画线超过 most 米、又没有写进改动里的点：应该一个都没有。"""
    path = [p for b in result.blocks for a, c in zip(b.points, b.points[1:]) for p in np.linspace(a, c, 9)]
    path = np.array(path) * world.scale
    far = path[gap_to(path, np.array(drawn) * world.scale) > most]
    for change in result.changes:
        if change.kind != "smooth" and len(change.route) > 1 and len(far):
            far = far[gap_to(far, np.array(change.route) * world.scale) > 6.]
    return far


class LineTest(unittest.TestCase):
    def test_a_straight_line_stays_where_it_was_drawn(self):
        w = world()
        result = lr.from_line(w, line((150, 512), (650, 512)))
        self.assertTrue(result.flyable)
        self.assertEqual((), result.troubles)
        points = metres(result.blocks[0].points)
        self.assertLess(math.dist(points[0], (150, 512)), 1.)
        self.assertLess(math.dist(points[-1], (650, 512)), 1.)
        self.assertLess(gap_to(dense(result), [(150, 512), (650, 512)]).max(), 1.)
        steps = np.hypot(*np.diff(points, axis=0).T)
        self.assertLessEqual(steps.max(), lr.GAP_M + 1e-6)
        self.assertAlmostEqual(550, result.metres, delta=5)      # 从传送点飞过去的 50 米也算
        self.assertEqual("传送点1", result.blocks[0].station.name)

    def test_shaky_hand_is_smoothed_and_reported(self):
        rng = random.Random(3)
        drawn = [(x, 512 + rng.uniform(-7, 7)) for x in range(150, 700, 4)]
        result = lr.from_line(world(), [P(*p) for p in drawn])
        points = metres(result.blocks[0].points)
        self.assertLessEqual(len(points), 14)
        self.assertLess(gap_to(points, [(150, 512), (700, 512)]).max(), 6.)
        turns = np.degrees(np.abs(np.diff(np.unwrap(np.arctan2(*np.diff(points, axis=0).T)))))
        self.assertLess(turns.max(), 30)
        self.assertIn("smooth", kinds(result))

    def test_length_counts_every_bend(self):
        """第一步就拐弯时，取样的间隔不能按两点直线算（弗利斯一条 281 米的线算成过 82 米）。"""
        result = lr.from_line(world(stations=((148, 510),)), line((150, 512), (152, 700), (500, 700)))
        block = result.blocks[0]
        path = metres([block.station.spot, *block.points])
        self.assertAlmostEqual(np.hypot(*np.diff(path, axis=0).T).sum(), block.metres, delta=1.)

    def test_a_bend_drawn_on_purpose_survives(self):
        corners = [(150, 512), (450, 512), (450, 800)]
        result = lr.from_line(world(), line(*corners))
        self.assertLess(gap_to(dense(result), corners).max(), 15.)
        self.assertLess(gap_to(np.array(corners, float), dense(result)).max(), 15.)

    def test_a_circle_keeps_its_shape(self):
        ring = [(500 + 180 * math.cos(a), 512 + 180 * math.sin(a)) for a in np.linspace(math.pi, 3 * math.pi, 200)]
        result = lr.from_line(world(), [P(*p) for p in ring])
        self.assertTrue(result.flyable)
        away = np.abs(np.hypot(*(dense(result) - (500, 512)).T) - 180)
        self.assertLess(np.median(away), 6.)
        self.assertLess(gap_to(np.array(ring), dense(result)).max(), 20.)

    def test_two_points_are_enough_but_a_dot_is_not(self):
        result = lr.from_line(world(), [P(150, 512), P(230, 512)])
        self.assertTrue(result.flyable)
        self.assertGreaterEqual(len(result.blocks[0].points), 3)      # 「回放我的录制」不收两个点的线
        for points in ([], [P(150, 512)], [P(150, 512), P(150, 512)], [P(150, 512), P(155, 512)], [(math.nan, 5.), P(150, 512)]):
            result = lr.from_line(world(), points)
            self.assertFalse(result.flyable, points)
            self.assertEqual("short", result.troubles[0].kind)
            self.assertTrue(result.troubles[0].why and result.troubles[0].fix)

    def test_too_little_left_to_fly_is_explained(self):
        """画得不短，但抹平、挪开以后没剩多少：也要说为什么飞不了。"""
        scribble = [(300 + 3 * (k % 2), 512) for k in range(40)]
        outside = line((300, 12), (322, 12))
        for points in ([P(*p) for p in scribble], outside):
            result = lr.from_line(world(), points)
            self.assertFalse(result.flyable)
            self.assertTrue(result.troubles and result.troubles[0].why and result.troubles[0].fix)

    def test_a_long_dense_drawing_is_still_quick(self):
        """来回扫 16 公里、一万六千个鼠标点（曾经要算几分钟）。"""
        rows = [((150, 60 + 45 * k), (950, 60 + 45 * k))[::1 if k % 2 == 0 else -1] for k in range(20)]
        drawn = line(*(p for row in rows for p in row), step=1.)
        start = time.process_time()
        result = lr.from_line(world(), drawn)
        self.assertLess(time.process_time() - start, 5.)
        self.assertGreater(result.metres, 15000)

    def test_same_drawing_same_answer(self):
        w = world(bosses=((400, 512, 60, "大块头"),))
        first, second = (lr.from_line(w, line((150, 512), (650, 530))) for _ in range(2))
        self.assertEqual(first, second)


class AvoidTest(unittest.TestCase):
    def test_a_mountain_above_the_limit_is_flown_around(self):
        peak = lambda x, y: np.where((np.abs(x - 400) < 25) & (np.abs(y - 512) < 70), 320., 100.)
        result = lr.from_line(world(peak), line((150, 512), (650, 512)))
        self.assertTrue(result.flyable)
        path = dense(result)
        self.assertFalse(((np.abs(path[:, 0] - 400) < 25) & (np.abs(path[:, 1] - 512) < 70)).any())
        change = next(c for c in result.changes if c.kind == "hill")
        self.assertIn("限高", change.why)
        self.assertGreater(change.off_m, 60)
        self.assertLess(gap_to(metres(change.line), [(150, 512), (650, 512)]).max(), 2.)     # 原来画的那一段，给界面标出来
        self.assertGreater(gap_to(metres(change.route), [(150, 512), (650, 512)]).max(), 60)  # 改成的那一段
        self.assertLess(math.dist(path[-1], (650, 512)), 1.)

    def test_a_mountain_that_can_be_flown_over_changes_nothing(self):
        hill = lambda x, y: np.where(np.abs(x - 400) < 60, 220., 100.)
        result = lr.from_line(world(hill), line((150, 512), (650, 512)))
        self.assertEqual([], [k for k in kinds(result) if k != "smooth"])
        level = lr.from_line(world(), line((150, 512), (650, 512)))
        self.assertGreater(result.seconds, level.seconds + 5)       # 翻山要多花时间

    def test_the_boss_is_named_and_left_alone(self):
        result = lr.from_line(world(bosses=((400, 520, 60, "大块头"),)), line((150, 512), (650, 512)))
        away = np.hypot(*(dense(result) - (400, 520)).T)
        self.assertGreater(away.min(), 60)
        change = next(c for c in result.changes if c.kind == "boss")
        self.assertIn("大块头", change.why)

    def test_only_the_blocked_part_moves(self):
        result = lr.from_line(world(bosses=((400, 512, 60, "大块头"),)), line((150, 512), (900, 512)))
        path = dense(result)
        self.assertLess(gap_to(path[path[:, 0] > 540], [(150, 512), (900, 512)]).max(), 3.)
        self.assertLess(gap_to(path[path[:, 0] < 260], [(150, 512), (900, 512)]).max(), 3.)

    def test_a_long_way_round_becomes_a_teleport(self):
        w = world(stations=((100, 512), (800, 560)), zones=((300, 60, 650, 960),))
        result = lr.from_line(w, line((150, 512), (950, 512)))
        self.assertEqual(2, len(result.blocks))
        self.assertTrue(result.blocks[1].jump)
        self.assertEqual("传送点2", result.blocks[1].station.name)
        change = next(c for c in result.changes if c.kind == "jump")
        self.assertIn("城区", change.why)
        self.assertIn("传送点2", change.why)
        path = dense(result)
        self.assertFalse(((path[:, 0] > 300) & (path[:, 0] < 650)).any())

    def test_a_line_along_the_outside_of_the_border_is_pulled_in(self):
        result = lr.from_line(world(stations=((150, 60),)), line((150, 10), (800, 10)))
        self.assertTrue(result.flyable)
        path = dense(result)
        self.assertGreaterEqual(path[:, 1].min(), 20 + 10)          # 红线往里 10 米
        self.assertLess(path[path[:, 0] > 200][:, 1].max(), 20 + 10 + 25)
        self.assertGreater(path[:, 0].max() - path[:, 0].min(), 600)   # 没有整段丢掉
        self.assertIn("edge", kinds(result))

    def test_every_detour_is_marked(self):
        w = world(stations=((100, 512), (800, 560)), bosses=((330, 500, 60, "大块头"),), zones=((560, 420, 640, 600),))
        drawn = line((150, 480), (500, 540), (940, 500))
        result = lr.from_line(w, drawn)
        self.assertGreaterEqual(len([k for k in kinds(result) if k in ("boss", "zone")]), 2)
        self.assertEqual(0, len(unexplained(w, drawn, result)))

    def test_thin_walls_get_a_wide_berth(self):
        """空气墙自己只留 3 米余量，飞行时左右会偏几米：贴着墙画的线要让开一些。"""
        result = lr.from_line(world(zones=((300, 520, 700, 560),)), line((150, 512), (900, 512)))
        path = dense(result)
        beside = path[(path[:, 0] > 300) & (path[:, 0] < 700)]
        self.assertLess(beside[:, 1].max(), 520 - 9)
        self.assertGreater(beside[:, 1].min(), 520 - 30)

    def test_corners_are_cut_so_everything_gets_a_few_metres_more(self):
        """转弯会甩出去几米：什么都多让六格（真的地图上一格约一米）。画得只离开十米的，要再推开一点。"""
        result = lr.from_line(world(zones=((300, 522, 700, 560),)), line((150, 512), (900, 512)))
        path = dense(result)
        self.assertLess(path[(path[:, 0] > 300) & (path[:, 0] < 700)][:, 1].max(), 522 - lr.WALL_M - 6 * SIDE / lr.FINE + .1)

    def test_a_station_close_to_something_still_works(self):
        """紧挨着禁飞区、首领领地的传送点：多让的那几米不能把落脚的地方也圈进去，不然这个传送点就白白用不了了（弗利斯有两个）。"""
        for name, near in (("禁飞区", dict(zones=((110, 100, 300, 900),))), ("首领", dict(bosses=((157, 512, 50, "大块头"),)))):
            with self.subTest(name):
                w = world(**near)
                self.assertIsNotNone(w.station(*P(80, 480)))
                self.assertTrue(lr.from_line(w, line((80, 480), (80, 200))).flyable)

    def test_starting_inside_a_boss_area_starts_at_its_edge(self):
        result = lr.from_line(world(bosses=((200, 512, 60, "大块头"),)), line((200, 512), (700, 512)))
        self.assertTrue(result.flyable)
        self.assertGreater(np.hypot(*(dense(result) - (200, 512)).T).min(), 60)
        self.assertIn("boss", kinds(result))

    def test_everything_blocked_says_where_why_and_what_to_do(self):
        result = lr.from_line(world(zones=((300, 60, 900, 960),)), line((500, 300), (700, 700)))
        self.assertFalse(result.flyable)
        self.assertEqual((), result.blocks)
        trouble = result.troubles[0]
        self.assertIn("城区", trouble.why)
        self.assertTrue(trouble.fix)
        self.assertLess(gap_to(metres(trouble.line), [(500, 300), (700, 700)]).max(), 2.)

    def test_buildings_marked_on_the_map(self):
        """地图上标的建筑是从底图颜色猜的：不知道真实高度时躲开；知道就照画的飞。"""
        mask = np.zeros((lr.FINE, lr.FINE), bool)
        k = lr.FINE / SIDE
        mask[round(490 * k):round(530 * k), round(380 * k):round(420 * k)] = True
        base = world()
        for real, marked, away in ((base.ground, None, False), (base.ground, True, True), (None, None, True)):
            w = lr.build_map("test", SCALE, edges=[np.array(box(20, 20, 1004, 1004), np.float32)], stations=base.stations,
                             ground=real, buildings=mask, marked=marked)
            result = lr.from_line(w, line((150, 512), (650, 512)))
            path = dense(result)
            hit = ((path[:, 0] > 380) & (path[:, 0] < 420) & (path[:, 1] > 490) & (path[:, 1] < 530)).any()
            self.assertEqual(away, not hit, (marked, real is None))
            self.assertEqual(away, "building" in kinds(result))


class FollowedTest(unittest.TestCase):
    """画的线有几成真照着飞到了。"""

    def share(self, points, **options):
        return lr.followed(lr.from_line(world(**options), points), points)

    def test_all_of_it(self):
        self.assertEqual(1., self.share(line((150, 512), (650, 512))))
        self.assertEqual(1., self.share(line((150, 512), (250, 512), (150, 512), (250, 512))), "来回画的，经过了就算")

    def test_the_way_in_is_not_part_of_the_drawing(self):
        """起点离传送点很远：飞得比画的长，也不会多算。"""
        self.assertEqual(1., self.share(line((600, 900), (900, 900))))

    def test_only_what_is_left_counts(self):
        """画到边界外面一大截的，只剩里面那一小截。"""
        share = self.share(line((150, 512), (1000, 512)), edge=(20, 20, 400, 1004))
        self.assertAlmostEqual((400 - 150 + lr.FOLLOW_M) / 850, share, delta=.03)

    def test_a_wide_detour_does_not_count(self):
        """绕着首领飞过去的那一段，离画的线太远，不算照着飞。"""
        self.assertLess(self.share(line((150, 512), (650, 512)), bosses=((400, 512, 70, "巨兽"),)), .8)


class StationTest(unittest.TestCase):
    def test_no_station_near_the_start_adds_the_way_in(self):
        result = lr.from_line(world(stations=((100, 512),)), line((600, 300), (900, 300)))
        block = result.blocks[0]
        points = metres(block.points)
        self.assertLessEqual(math.dist(points[0], (100, 512)), 60)       # 跑图时按第一个航点选传送点
        self.assertLess(gap_to([(600, 300)], points).max(), 1.)
        change = next(c for c in result.changes if c.kind == "approach")
        self.assertIn("传送点1", change.why)
        self.assertGreater(result.metres, 300 + 500)

    def test_the_way_in_is_legal_as_well(self):
        w = world(stations=((100, 512),), bosses=((350, 400, 60, "大块头"),))
        result = lr.from_line(w, line((600, 290), (900, 290)))
        self.assertGreater(np.hypot(*(dense(result) - (350, 400)).T).min(), 60)

    def test_a_long_line_is_cut_at_stations(self):
        w = world(stations=((100, 512), (500, 540), (900, 540)))
        zigzag = line((130, 500), (950, 500), (950, 700), (130, 700))
        result = lr.from_line(w, zigzag)
        self.assertGreater(len(result.blocks), 1)
        self.assertFalse(any(b.jump for b in result.blocks[1:]))
        self.assertEqual(len(result.blocks), result.transfers)
        one = lr.from_line(w, zigzag, lr.Options(block_m=0))
        self.assertEqual(1, len(one.blocks))

    def test_the_replay_really_teleports_across_a_thin_wall(self):
        """跑图时离下一笔的第一个航点不到 60 米就不传送。墙两边挨得近，要从传送点旁边开始排航点。"""
        w = world(stations=((100, 512), (570, 560)), zones=((480, 60, 486, 960),))
        first, second = lr.from_line(w, line((150, 512), (850, 512))).blocks
        self.assertTrue(second.jump)
        self.assertLess(metres(first.points)[-1][0], 480)
        self.assertGreater(math.dist(metres(first.points)[-1], metres(second.points)[0]), 60)
        self.assertLess(gap_to([(500, 512)], metres(second.points)).max(), 5.)

    def test_no_station_at_all(self):
        result = lr.from_line(world(stations=()), line((150, 512), (650, 512)))
        self.assertFalse(result.flyable)
        self.assertEqual("station", result.troubles[0].kind)

    def test_a_walled_off_pocket_is_reported(self):
        # 四面都是城区，中间空着：人进不去
        ring = ((500, 300, 900, 340), (500, 660, 900, 700), (500, 300, 540, 700), (860, 300, 900, 700))
        result = lr.from_line(world(zones=ring), line((620, 450), (780, 550)))
        self.assertFalse(result.flyable)
        self.assertIn("传送点", result.troubles[0].why)


class JobTest(unittest.TestCase):
    def test_progress_goes_up_to_one(self):
        for run in (lambda w, **k: lr.from_line(w, line((150, 512), (650, 512)), **k),
                    lambda w, **k: lr.over_targets(w, w.targets, **k)):
            seen = []
            run(world(targets=((300, 400), (700, 600))), progress=lambda share, text: seen.append((share, text)))
            shares = [s for s, _ in seen]
            self.assertEqual(sorted(shares), shares)
            self.assertEqual(1., shares[-1])
            self.assertTrue(all(0 <= s <= 1 and t for s, t in seen))

    def test_it_can_be_cancelled(self):
        w = world(targets=((300, 400), (700, 600)))
        with self.assertRaises(lr.Cancelled):
            lr.from_line(w, line((150, 512), (650, 512)), stopped=lambda: True)
        calls = []

        def stopped():
            calls.append(1)
            return len(calls) > 5
        with self.assertRaises(lr.Cancelled):
            lr.over_targets(w, w.targets, stopped=stopped)


class SightTest(unittest.TestCase):
    def test_line_reports_the_points_it_passes(self):
        result = lr.from_line(world(targets=((400, 560), (400, 700))), line((150, 512), (650, 512)))
        self.assertEqual(("t0",), result.seen)

    def test_height_difference_counts(self):
        """扫描范围是球：登记点在 97 米深的坑里，飞在坑沿上面就看不到。"""
        pit = lambda x, y: np.where(np.hypot(x - 400, y - 560) < 12, 3., 100.)
        result = lr.from_line(world(pit, targets=((400, 560), (500, 560))), line((150, 512), (650, 512)))
        self.assertEqual(("t1",), result.seen)

    def test_where_the_kibo_stands_counts_not_the_ground_below(self):
        """站在石柱顶上、站在洞里的，脚下多高资料里写着。照地表算会说看得到，飞过去其实没看到。"""
        spots = ((300, 530), (400, 530, 100.), (500, 530, 230.), (600, 530, 10.))      # 地表 100 米：不知道多高的、就在地上的、石柱顶上的、洞里的
        w = world(targets=spots)
        self.assertEqual(("t0", "t1"), lr.from_line(w, line((150, 512), (800, 512))).seen)
        result = lr.over_targets(w, w.targets)
        self.assertEqual((("t0", "t1"), ["t2", "t3"]), (result.seen, [key for key, _ in result.missed]))
        self.assertEqual([False, True], ["山洞" in why for _, why in result.missed], "洞里的说清楚是在洞里，不赖周围的山")

    def test_one_above_the_other_are_two_places(self):
        w = world(targets=((400, 530, 230.), (400, 530, 100.)))
        self.assertEqual(("t1",), lr.from_line(w, line((150, 512), (650, 512))).seen)

    def test_flying_higher_sees_less(self):
        """路线照用户选的离地高度算：飞得高，边上的就看不到了。"""
        spots = ((400, 582), (400, 530))
        self.assertEqual([("t0", "t1"), ("t1",)], [lr.from_line(world(targets=spots, clearance=high), line((150, 512), (650, 512))).seen for high in (15., 60.)])

    def test_the_scan_rule_can_be_changed(self):
        """离多近算扫到，全项目用同一个 swept.RULE；实测出别的数以后换掉就行。"""
        drawn, w = line((150, 512), (650, 512)), world(targets=((400, 560), (400, 592)))
        self.assertEqual(("t0", "t1"), lr.from_line(w, drawn).seen)
        self.assertEqual(("t0",), lr.from_line(w, drawn, lr.Options(rule=Rule(flat=70., tall=100.))).seen)
        far = lr.over_targets(w, w.targets, lr.Options(rule=Rule(flat=35., tall=100.)))
        self.assertEqual((), far.missed)
        for x, y in ((400, 560), (400, 592)):
            self.assertLess(gap_to([(x, y)], dense(far)).max(), 31.)

    def test_every_target_is_covered(self):
        rng = random.Random(5)
        spots = tuple((rng.uniform(60, 960), rng.uniform(60, 960)) for _ in range(40))
        w = world(targets=spots, bosses=((500, 500, 60, "大块头"),))
        result = lr.over_targets(w, w.targets)
        self.assertEqual((), result.missed)
        self.assertEqual((), result.changes)            # 没有画线，谈不上改了哪里
        self.assertEqual({t.id for t in w.targets}, set(result.seen))
        path = dense(result)
        for x, y in spots:
            self.assertLess(np.hypot(*(path - (x, y)).T).min(), 100)
        self.assertGreater(np.hypot(*(path - (500, 500)).T).min(), 60)

    def test_it_teleports_when_that_is_faster(self):
        spots = ((130, 130), (150, 180), (900, 900), (880, 850))
        near = world(stations=((100, 100), (930, 930)), targets=spots)
        result = lr.over_targets(near, near.targets)
        self.assertEqual(2, len(result.blocks))
        self.assertTrue(result.blocks[1].jump)
        far = world(stations=((100, 100),), targets=spots)
        self.assertGreater(lr.over_targets(far, far.targets).seconds, result.seconds + 30)

    def test_what_cannot_be_seen_is_listed_with_the_reason(self):
        w = world(targets=((300, 500), (600, 510)), zones=((450, 360, 750, 660),))
        result = lr.over_targets(w, w.targets)
        self.assertEqual(("t0",), result.seen)
        (key, why), = result.missed
        self.assertEqual("t1", key)
        self.assertIn("城区", why)

    def test_a_map_without_stations_says_so(self):
        result = lr.over_targets(world(stations=()), [P(300, 400)])
        self.assertFalse(result.flyable)
        self.assertEqual("blocked", result.troubles[0].kind)
        self.assertIn("没有能用的传送点", result.missed[0][1])

    def test_plain_coordinates_work_as_targets(self):
        result = lr.over_targets(world(), [P(300, 400), P(700, 600)])
        self.assertEqual((0, 1), result.seen)

    def test_no_targets_is_not_an_error(self):
        result = lr.over_targets(world(), [])
        self.assertFalse(result.flyable)
        self.assertEqual("empty", result.troubles[0].kind)


class WithoutGameDataTest(unittest.TestCase):
    def test_line_and_targets_still_work(self):
        w = world(bare=True, bosses=((400, 512, 60, "大块头"),), targets=((400, 400), (800, 640)))
        result = lr.from_line(w, line((150, 512), (650, 512)))
        self.assertTrue(result.flyable)
        self.assertFalse(result.exact)
        self.assertGreater(result.seconds, 40)
        tour = lr.over_targets(w, w.targets)
        self.assertEqual((), tour.missed)


class SaveTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "我画的线.json"

    def test_saved_file_is_an_ordinary_route(self):
        w = world(stations=((100, 512), (800, 560)), zones=((300, 60, 650, 960),))
        result = lr.from_line(w, line((150, 512), (950, 512)))
        result.save(self.path, "我画的线")
        route = Route.load(self.path)
        self.assertEqual(("我画的线", "test", "drawn", True), (route.name, route.region, route.source, route.replay))
        strokes = [[(p.x, p.y) for p in stroke] for _, stroke in route.strokes()]
        self.assertEqual([[tuple(p) for p in b.points] for b in result.blocks], strokes)

    def test_replay_my_recording_accepts_it(self):
        """「回放我的录制」读同一个文件：每一笔变成一段回放，按真实地形贴地飞。"""
        from src.kibo import player_replay
        w = world(stations=((100, 512), (800, 560)), zones=((300, 60, 650, 960),))
        result = lr.from_line(w, line((150, 512), (950, 512)))
        result.save(self.path, "我画的线")
        region, parts = player_replay.build(self.path, log=lambda text: None)
        self.assertEqual("test", region)
        self.assertEqual(2, len(parts))
        for path, block in zip(parts, result.blocks):
            part = Route.load(path)
            self.assertTrue(part.replay)
            self.assertEqual([tuple(p) for p in block.points], [(p.x, p.y) for p in part.waypoints])

    def test_a_recording_with_the_same_name_is_left_alone(self):
        """旁边有同名录制的按键文件：存进去会盖掉那份录制，回放时还会照它的按键升降。"""
        result = lr.from_line(world(), line((150, 512), (650, 512)))
        self.path.with_suffix(".keys.json").write_text("{}", encoding="utf-8")
        self.path.write_text("录制", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "录制"):
            result.save(self.path)
        self.assertEqual("录制", self.path.read_text(encoding="utf-8"))
        self.assertFalse(self.path.with_suffix(".track.json").exists())

    def test_the_name_may_contain_a_dot(self):
        saved = lr.from_line(world(), line((150, 512), (650, 512))).save(self.path.with_name("1.5 公里"))
        self.assertEqual({"1.5 公里.json", "1.5 公里.track.json"}, {f.name for f in self.path.parent.iterdir()})
        self.assertEqual("1.5 公里", Route.load(saved).name)

    def test_an_empty_result_is_not_saved(self):
        with self.assertRaises(ValueError):
            lr.from_line(world(), []).save(self.path, "空的")
        self.assertFalse(self.path.exists())


@unittest.skipUnless(game_data.packages(game_data.ROOT), "本机没有游戏数据包")          # 只看展开好的。不写在哪找，会把随软件带的包展开到项目自己的 user_data 里
class RealMapTest(unittest.TestCase):
    """真实地图：路线的每一条边都要通过跑图时用的那套检查，回放代码才不会改它、拒绝它。"""

    @classmethod
    def setUpClass(cls):
        from src.kibo import susu
        cls.enterClassContext(mock.patch("src.kibo.data_pack.prepare", return_value=False))
        cls.data = susu.load()
        cls.worlds = {region: lr.open_map(region) for region in ("xysg", "fls")}
        cls.strict = {region: lr.open_map(region, marked=True) for region in ("xysg", "fls")}

    def check(self, world, result):
        from src.kibo.boundary import inside
        from src.kibo.no_go import zones
        from src.kibo.planner import flight_edge_check, safe_drawing, safe_edge
        from src.kibo.route import Waypoint, block_cuts, route_transfer
        region, scale = world.region, world.scale
        allowed, areas = flight_edge_check(region, scale), zones(region, scale)
        circles = [(b.x, b.y, b.radius_m / scale) for b in world.bosses]
        for block in result.blocks:
            for a, b in zip(block.points, block.points[1:]):
                self.assertTrue(safe_edge(a, b, lambda x, y: inside(region, x, y, scale), scale, circles, areas), (region, a, b))
                if world.marked:
                    self.assertTrue(allowed(a, b), (region, a, b))
            tops = [v for x, y in block.points for v in (world.ground.surface(x, y), world.ground.obstacle(x, y)) if v is not None]
            self.assertLess(max(tops), world.ground.data.limit_y)
            # 跑图时按第一个航点挑传送点、再查一次能不能直飞过去：挑的要和这里说的是同一个
            first, station = block.points[0], block.station
            found = route_transfer(self.data, region, *first, max_m=150, allowed=allowed)
            self.assertIsNotNone(found)
            self.assertEqual((station.x, station.y), (found.x, found.y))
            self.assertTrue(allowed(station.spot, first))
        for _, stroke in result.to_route("查").strokes():
            points = [Waypoint(p.x, p.y) for p in stroke]
            if world.marked:                     # 「路线文件」开跑前会再绕一遍：应该一个点都不动
                self.assertEqual([(p.x, p.y) for p in points], [(p.x, p.y) for p in safe_drawing(points, scale, allowed, follow_line=True)])
            cuts = block_cuts(SimpleNamespace(waypoints=points, region=region), self.data, scale, rise=world.rise,
                              station=lambda w: route_transfer(self.data, region, w.x, w.y, allowed=allowed))
            starts, heads = [(points[i].x, points[i].y) for _, i in cuts], {b.points[0] for b in result.blocks if not b.jump}
            # 真跑挑切口不看首领，这里看：落地以后飞过去要贴着首领的那几处，真跑会多传送一次。别的切口必须一样
            self.assertEqual([], [p for p in starts if p not in heads and not self.past_a_boss(world, p)])

    def past_a_boss(self, world, p):
        """离它最近的传送点，从站的地方或者落脚的地方直着飞过来，会不会进首领的圈。"""
        from src.kibo.line_route import KINDS
        boss, = (kind for kind, name in KINDS.items() if name == "boss")
        s = min(world.stations, key=lambda one: math.dist((one.x, one.y), p))
        return world.station(*p) is None and any(world.crosses(boss, a, p) for a in ((s.x, s.y), s.spot))

    def test_looks_at_the_same_places_as_a_run(self):
        from src.kibo import snap
        for region, world in self.worlds.items():
            self.assertEqual([p.id for p in snap.places(region)], [t.id for t in world.targets])

    def test_a_changed_no_fly_file_is_noticed(self):
        """跑图时改了 no_go.json 马上生效，这里也不能一直用旧的地图。"""
        from src.kibo import no_go
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "no_go.json"
            path.write_text('{"xysg": [{"name": "新画的", "polygon": [[4000, 4500], [4200, 4500], [4200, 4700], [4000, 4700]], "margin_m": 25}]}',
                            encoding="utf-8")
            with mock.patch.object(no_go, "CONFIG", path):
                changed = lr.open_map("xysg")
        self.assertIn("新画的", [name for name, _ in changed.zones])
        self.assertNotIn("新画的", [name for name, _ in lr.open_map("xysg").zones])

    def test_clear_never_says_yes_when_the_replay_check_says_no(self):
        from src.kibo.planner import flight_edge_check
        rng = random.Random(7)
        for region, world in self.worlds.items():
            allowed, wrong, yes = flight_edge_check(region, world.scale), 0, 0
            for _ in range(500):
                a = rng.uniform(800, 7000), rng.uniform(800, 7000)
                b = a[0] + rng.uniform(-300, 300), a[1] + rng.uniform(-300, 300)
                if world.clear(a, b, tight=True):
                    yes += 1
                    wrong += not allowed(a, b)
            self.assertEqual(0, wrong, region)
            self.assertGreater(yes, 40)

    def test_lines_drawn_on_the_real_maps(self):
        lines = {"xysg": [[(2600, 3900), (3300, 5000)], [(3500, 2950), (4900, 3150)], [(3166, 6276), (3000, 5000), (2300, 4200)]],
                 "fls": [[(2100, 4100), (2500, 4900)], [(1800, 3800), (4300, 3700)], [(4256, 5766), (4700, 5200), (4400, 4600)]]}
        for region, drawn in lines.items():
            for points in drawn:
                for world in (self.worlds[region], self.strict[region]):
                    start = time.process_time()
                    result = lr.from_line(world, points)
                    self.assertLess(time.process_time() - start, 5.)
                    self.assertTrue(result.flyable, (region, points))
                    self.assertEqual(0, len(unexplained(world, points, result)), (region, points))
                    self.check(world, result)

    def test_a_hundred_targets_in_ten_seconds(self):
        """跑完后补飞用：剩下的点不多时要很快排出来。"""
        for region, world in self.worlds.items():
            some = [p for p in world.targets if not caves.room(region, p.x, p.y, p.z)][::8]          # 墙里、洞里的另外飞进去看，不归这里排
            start = time.process_time()
            result = lr.over_targets(world, some)
            self.assertLess(time.process_time() - start, 20.)      # 平时 7 到 8 秒。算处理器时间，电脑正忙时不受影响
            self.check(world, result)
            self.assertGreaterEqual(len(result.seen), .97 * len(some))
            self.assertEqual(len(some), len(result.seen) + len(result.missed))

    def test_only_the_kibo_you_ask_for(self):
        """只看某一种奇波：调用方把它的登记点挑出来传进来就行，路线比全看短得多。"""
        world = self.worlds["fls"]
        (name, _), = Counter(p.name for p in world.targets).most_common(1)
        picked = [p for p in world.targets if p.name == name]
        result = lr.over_targets(world, picked)
        self.check(world, result)
        self.assertEqual({p.id for p in picked}, set(result.seen) | {key for key, _ in result.missed})
        self.assertGreaterEqual(len(result.seen), .97 * len(picked))
        self.assertLess(result.seconds, 15 * 60)


if __name__ == "__main__":
    unittest.main()
