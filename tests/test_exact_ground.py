"""精确地面（game_data、exact_ground、tools/build_game_data 的整理步骤）。全部用小块假地形，不需要本机数据包。"""
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from src.kibo import game_data
from src.kibo.colliders import Table
from src.kibo.exact_ground import LOW_M, OBSTACLE_MARGIN_M as MARGIN
from src.kibo.exact_ground import ExactGround, gap_for, obstacle_grid, roof_grid
from src.kibo.game_data import Grid, Place, RegionData, WATER
from tools import build_game_data as builder

SIDE, HALF = 400., 200


def table(items, cell=1.):
    """items: [(x0, z0, x1, z1, 底, 顶)]，世界米。做成 1 米一格的高度区间表。"""
    cells = {}
    for x0, z0, x1, z1, lo, hi in items:
        for i in range(math.floor(x0), math.ceil(x1)):
            for j in range(math.floor(z0), math.ceil(z1)):
                cells.setdefault((i + HALF, j + HALF), []).append((lo, hi))
    n = 2 * HALF
    starts, lo, hi = [0], [], []
    for i in range(n):
        for j in range(n):
            for a, b in sorted(cells.get((i, j), ())):
                lo.append(a); hi.append(b)
            starts.append(len(lo))
    return Table(-HALF, -HALF, n, n, cell, np.array(starts, np.int32), np.array(lo, np.float32), np.array(hi, np.float32))


def region(height=lambda x, z: 100., items=(), water=None, places=(), limit=300.):
    c = np.arange(2 * HALF) - HALF + .5
    zz, xx = np.meshgrid(c, c, indexing="ij")
    ground = np.vectorize(height, otypes=[float])(xx, zz)
    flags = np.zeros(ground.shape, np.uint8)
    if water is not None:
        wet = ground < water
        ground = np.where(wet, water, ground)
        flags[wet] = WATER
    solids = table(items)
    box = (-HALF, -HALF, 2 * HALF, 2 * HALF)
    surface = builder.wide_surface(ground.astype(np.float32), builder.stacked_top(ground.astype(np.float32), solids, box))
    grid = lambda v: Grid(-HALF, -HALF, 1., builder.pack(v))
    return RegionData("test", "1", (0., 0.), SIDE, grid(ground), grid(surface), flags, solids, limit, tuple(places))


def make(clearance=15., **kwargs):
    data = region(**kwargs)
    return ExactGround(data, clearance, obstacle_grid(data, gap_for(clearance)))


def px(x, z):
    return 4096 + x * 8192 / SIDE, 4096 - z * 8192 / SIDE


class GridTest(unittest.TestCase):
    def test_one_point_matches_a_batch_at_every_cell_edge(self):
        values = np.array([[game_data.NODATA, -32767, 0], [1, 32767, -173]], np.int16)
        values.setflags(write=False)
        for cell in (.1, 1., 2.5):
            grid = Grid(-1.25, .7, cell, values)

            def edges(start, count):
                return [v for edge in start + cell * np.arange(count + 1)
                        for v in (np.nextafter(edge, -np.inf), edge, np.nextafter(edge, np.inf))]

            xs, zs = np.meshgrid(edges(grid.x0, 3), edges(grid.z0, 2))
            batch = grid.sample(xs, zs)
            for x, z, height in zip(xs.flat, zs.flat, batch.flat):
                self.assertEqual(None if np.isnan(height) else float(height), grid.at(x, z), (x, z, cell))
            with np.errstate(invalid="ignore"):
                for bad in (np.nan, np.inf, -np.inf, None):
                    self.assertIsNone(grid.at(bad, .7))
                    self.assertIsNone(grid.at(-1.25, bad))

    def test_reading_a_single_height_and_water_does_not_build_arrays(self):
        from src.kibo.exact_ground import LAND_TAG, WATER_TAG

        ground = make(height=lambda x, z: 70. if x < 0 else 100., water=90.)
        with patch.object(Grid, "_index", side_effect=AssertionError("单点不用建数组")):
            self.assertEqual(90., ground.surface(*px(-1., 0.)))
            self.assertEqual(((90., WATER_TAG),), ground.tagged(*px(-1., 0.)))
            self.assertEqual(((100., LAND_TAG),), ground.tagged(*px(.5, 0.)))
            self.assertEqual((), ground.tagged(*px(220., 0.)))

    def test_pixels_and_world_agree_with_the_route_maps(self):
        data = region()
        for x, z in ((0, 0), (-150.5, 33.25), (199, -199)):
            u, v = px(x, z)
            self.assertAlmostEqual(x, data.world(u, v)[0]); self.assertAlmostEqual(z, data.world(u, v)[1])
            self.assertAlmostEqual(u, data.pixel(x, z)[0]); self.assertAlmostEqual(v, data.pixel(x, z)[1])

    def test_outside_and_holes_have_no_height(self):
        values = builder.pack(np.array([[1., np.nan], [3., 4.]]))
        grid = Grid(0., 0., 1., values)
        self.assertEqual(1., grid.at(.5, .5))
        self.assertIsNone(grid.at(1.5, .5))
        self.assertIsNone(grid.at(-.1, .5)); self.assertIsNone(grid.at(.5, 2.1))
        self.assertAlmostEqual(3., grid.at(.5, 1.5))


class RoofAboveTest(unittest.TestCase):
    """头顶悬着的东西。"""

    def test_slab_overhead(self):
        ground = make(items=[(-10, -10, 10, 10, 127, 142)])
        self.assertEqual([(127., 142.)], [tuple(map(round, row)) for row in ground.overhead(*px(0, 0))])
        self.assertEqual([], ground.overhead(*px(30, 0)))
        self.assertEqual([], ground.overhead(*px(11.4, 0)))         # 只是挨着边：定位有误差，不算在底下

    def test_layers_come_from_low_to_high(self):
        ground = make(items=[(-10, -10, 10, 10, 160, 164), (-10, -10, 10, 10, 127, 130)])
        self.assertEqual([127, 160], [round(lo) for lo, _ in ground.overhead(*px(0, 0))])

    def test_rock_standing_on_the_ground_is_not_overhead(self):
        self.assertEqual([], make(items=[(-10, -10, 10, 10, 100, 142)]).overhead(*px(0, 0)))

    def test_outside_the_map(self):
        self.assertEqual([], make().overhead(*px(500, 0)))


class SurfaceTest(unittest.TestCase):
    def test_wide_rock_is_ground_and_a_tree_is_an_obstacle(self):
        ground = make(items=[(20, -10, 40, 10, 99, 112), (-40, -1, -38, 1, 99, 125)])
        self.assertAlmostEqual(112, ground.surface(*px(30, 0)), delta=.1)
        self.assertAlmostEqual(100, ground.surface(*px(-39, 0)), delta=.1)
        self.assertAlmostEqual(125, ground.obstacle(*px(-39, 0)), delta=.1)
        self.assertIsNone(ground.obstacle(*px(0, 0)))

    def test_obstacle_is_widened_by_the_body(self):
        ground = make(items=[(-40, -1, -38, 1, 99, 125)])
        self.assertIsNotNone(ground.obstacle(*px(-36, 0)))
        self.assertIsNone(ground.obstacle(*px(-30, 0)))

    def test_floating_island_is_neither_ground_nor_obstacle(self):
        ground = make(items=[(-20, -20, 20, 20, 160, 200)])
        self.assertAlmostEqual(100, ground.surface(*px(0, 0)), delta=.1)
        self.assertIsNone(ground.obstacle(*px(0, 0)))

    def test_low_bridge_must_be_flown_over(self):
        ground = make(items=[(-20, -20, 20, 20, 112, 116)])
        self.assertAlmostEqual(116, ground.obstacle(*px(0, 0)), delta=.1)

    def test_water_counts_as_the_surface(self):
        ground = make(height=lambda x, z: 80. if x > 0 else 100., water=95.)
        self.assertEqual(((95., 1),), ground.tagged(*px(50, 0)))
        self.assertEqual(((100., 0),), ground.tagged(*px(-50, 0)))


class AheadTest(unittest.TestCase):
    def test_flat_ground_needs_just_the_clearance(self):
        ahead = make().ahead([px(-50, 0), px(50, 0)], 80)
        self.assertAlmostEqual(115, ahead.highest(), delta=.1)
        self.assertAlmostEqual(80, ahead.s[-1], delta=2)

    def test_looks_along_the_real_position_not_the_route(self):
        # 角色偏在路线北边 60 米，那里有一座山
        ground = make(height=lambda x, z: 160. if z > 40 and x > 0 else 100.)
        on_route = ground.ahead([px(-20, 0), px(60, 0)], 60).highest()
        real = ground.ahead([px(-20, 60), px(60, 60)], 60).highest()
        self.assertAlmostEqual(115, on_route, delta=.1)
        self.assertAlmostEqual(175, real, delta=.1)

    def test_a_cliff_beside_the_line(self):
        """2026-12-22：离崖壁 5 米以外就擦不到，不用从崖顶上飞；再近要高出崖顶一点，贴着崖边走按足额净空。"""
        path = [px(-50, 0), px(50, 0)]
        for gap, need in ((8, 115.), (5, 130 + 6), (3, 130 + 15)):
            ground = make(height=lambda x, z: 130. if z >= gap else 100.)
            self.assertAlmostEqual(need, ground.ahead(path, 60).highest(), delta=.2, msg=gap)

    def test_lowest_acceptable_height_is_told_apart_from_the_wanted_one(self):
        """想要的净空是 15 米；边飞边升的途中，高出地面和树顶 7 米就还安全。"""
        path = [px(-50, 0), px(50, 0)]
        self.assertAlmostEqual(100 + LOW_M, np.nanmax(make().ahead(path, 60).floor), delta=.1)
        tree = make(items=[(0, -1, 2, 1, 99, 125)]).ahead(path, 80)
        self.assertAlmostEqual(125 + LOW_M, np.nanmax(tree.floor), delta=.1)
        near = make(height=lambda x, z: 130. if z >= 5 else 100.).ahead(path, 60)     # 5 米外的崖：擦不到
        self.assertAlmostEqual(100 + LOW_M, np.nanmax(near.floor), delta=.1)
        self.assertTrue((near.floor <= near.need).all())
        slab = make(items=[(0, -30, 6, 30, 140, 150)]).ahead(path, 90, z=149., up=.5, down=.8)    # 从上面翻的岩架
        self.assertAlmostEqual(150 + LOW_M, np.nanmax(slab.floor), delta=.1)

    def test_tree_on_the_line_needs_its_top_plus_margin(self):
        ground = make(items=[(0, -1, 2, 1, 99, 125)])
        ahead = ground.ahead([px(-50, 0), px(50, 0)], 80)
        self.assertAlmostEqual(125 + MARGIN, ahead.highest(), delta=.1)
        self.assertAlmostEqual(115, ahead.highest(30), delta=.1)
        # 树在线旁 10 米：不管它
        self.assertAlmostEqual(115, ground.ahead([px(-50, 10), px(50, 10)], 80).highest(), delta=.1)

    def test_follows_the_bend_in_the_path(self):
        ground = make(height=lambda x, z: 150. if z < -30 else 100.)
        ahead = ground.ahead([px(-20, 0), px(0, 0), px(0, -80)], 80)
        self.assertAlmostEqual(115, ahead.highest(20), delta=.1)
        self.assertAlmostEqual(165, ahead.highest(), delta=.1)

    def test_envelope_starts_climbing_in_time(self):
        ground = make(height=lambda x, z: 140. if x > 0 else 100.)
        ahead = ground.ahead([px(-60, 0), px(60, 0)], 90)
        self.assertAlmostEqual(155 - .5 * 60, ahead.envelope(.5), delta=1.)
        self.assertAlmostEqual(115, ahead.envelope(5), delta=.2)

    def test_holes_are_unknown_not_zero(self):
        data = region()
        data.surface.values[:] = game_data.NODATA
        ground = ExactGround(data, 15., None)
        ahead = ground.ahead([px(-50, 0), px(50, 0)], 60)
        self.assertIsNone(ahead.highest()); self.assertIsNone(ahead.envelope(.5))

    def test_standing_still_and_repeated_points(self):
        ground = make()
        for path in ([px(0, 0)], [px(0, 0), px(0, 0)], [px(0, 0), px(0, 0), px(30, 0)]):
            self.assertAlmostEqual(115, ground.ahead(path, 60).highest(), delta=.1)


class NearTest(unittest.TestCase):
    def test_tree_just_beside_the_line_counts(self):
        """飞起来会偏离直线一两米：离线 4 米的树也要算，8 米外的不管。"""
        path = [px(0, 0), px(100, 0)]
        self.assertAlmostEqual(125 + MARGIN, make(items=[(40, 4, 43, 7, 100, 125)]).ahead(path, 90).highest(), delta=.2)
        self.assertLess(make(items=[(40, 8, 43, 11, 100, 125)]).ahead(path, 90).highest(), 118)

    def test_missing_ground_is_unknown_not_zero(self):
        ground = make()
        self.assertTrue(np.isnan(ground.need_near(np.array([5000.]), np.array([0.]))[0]))
        ground.data.surface.values[:] = game_data.NODATA
        bare = ExactGround(ground.data, 15., None)
        self.assertTrue(np.isnan(bare.need_near(np.zeros(3), np.zeros(3))).all())

    def test_straight_on_only_asks_not_to_crash(self):
        """照现在的航向再飞一小段：只问会不会真撞上，不要求平时的净空。"""
        ground = make(items=[(8, -4, 12, 4, 100, 160)])
        ahead = ground.straight(*px(0, 0), 90., 14.)
        self.assertAlmostEqual(160 + 4, np.nanmax(ahead.need), delta=.2)
        self.assertAlmostEqual(100 + 4, np.nanmax(ground.straight(*px(0, 0), 0., 14.).need), delta=.2)
        self.assertAlmostEqual(100 + 4, np.nanmax(ground.straight(*px(0, 0), 270., 14.).need), delta=.2)


class OverheadTest(unittest.TestCase):
    """悬空的岩架、桥：要么整段从下面钻，要么整段从上面翻，不能撞在中间。"""
    SLAB = [(20, -30, 60, 30, 135, 142)]          # 离地 35 米、厚 7 米
    PATH = [px(-50, 0), px(100, 0)]

    def look(self, ground, z, path=None):
        return ground.ahead(path or self.PATH, 90, z=z, up=.55, down=1.)

    def test_low_enough_goes_under(self):
        ahead = self.look(make(items=self.SLAB), 118.)
        self.assertAlmostEqual(115, ahead.highest(), delta=.1)
        under = ahead.cap[(ahead.s > 72) & (ahead.s < 88)]
        self.assertTrue(np.isfinite(under).all())
        self.assertAlmostEqual(135 - 6, under.min(), delta=.2)
        self.assertTrue(np.isinf(ahead.cap[ahead.s < 60]).all())

    def test_goes_over_when_already_that_high_or_nearly(self):
        """能轻松从上面过的就从上面过，不为了省几米钻到底下去。"""
        self.assertAlmostEqual(142 + MARGIN, self.look(make(items=self.SLAB), 160.).highest(), delta=.2)
        self.assertAlmostEqual(142 + MARGIN, self.look(make(items=self.SLAB), 135.).highest(), delta=.2)

    def test_a_thick_roof_far_above_is_passed_below(self):
        """要多爬几十米才翻得过去的：从下面钻。"""
        thick = [(20, -30, 60, 30, 135, 185)]
        self.assertAlmostEqual(115, self.look(make(items=thick), 130.).highest(), delta=.1)

    def test_too_high_and_too_close_goes_over(self):
        ahead = self.look(make(items=self.SLAB), 150., path=[px(12, 0), px(100, 0)])
        self.assertAlmostEqual(142 + MARGIN, ahead.highest(), delta=.2)

    def test_hill_right_behind_forces_going_over(self):
        ground = make(items=self.SLAB, height=lambda x, z: 170. if x > 62 else 100.)
        ahead = ground.ahead([px(-10, 0), px(120, 0)], 90, z=116., up=.55, down=1.)
        # 要翻后面的山，到岩架那里已经在它上方：不能当成「从下面钻」
        inside = (ahead.s > 32) & (ahead.s < 68)
        self.assertTrue(np.isinf(ahead.cap[inside]).all())
        for at in ahead.s[inside]:
            later = ahead.s >= at
            track = float((ahead.need[later] - .55 * (ahead.s[later] - at)).max())
            self.assertGreaterEqual(track, 142 + MARGIN - .2)

    def test_far_overhead_is_ignored(self):
        ahead = self.look(make(items=[(20, -30, 60, 30, 220, 260)]), 118.)
        self.assertAlmostEqual(115, ahead.highest(), delta=.1)

    def test_without_a_height_nothing_is_decided(self):
        ahead = make(items=self.SLAB).ahead(self.PATH, 90)
        self.assertAlmostEqual(115, ahead.highest(), delta=.1)
        self.assertTrue(np.isinf(ahead.cap).all())


class RoofShortcutTest(unittest.TestCase):
    def test_skipping_open_sky_never_changes_the_answer(self):
        """先查一张「头顶最高底面」的图来跳过空旷处，只为省时间：结果必须和逐处细查一模一样。"""
        rng = np.random.default_rng(5)
        items = [(x, z, x + w, z + d, lo, lo + t) for x, z, w, d, lo, t in
                 zip(rng.uniform(-150, 140, 60), rng.uniform(-60, 55, 60), rng.uniform(1, 25, 60), rng.uniform(1, 25, 60),
                     rng.uniform(95, 190, 60), rng.uniform(1, 30, 60))]
        slow = make(items=items, height=lambda x, z: 100 + 20 * math.sin(x / 30))
        fast = ExactGround(slow.data, slow.clearance, slow._tops, roof_grid(slow.data))
        capped = 0
        for k in range(120):
            path = [px(rng.uniform(-195, 100), rng.uniform(-60, 60)), px(rng.uniform(-100, 195), rng.uniform(-60, 60))]
            z = rng.uniform(105, 200)
            a, b = (g.ahead(path, 90, z=z, up=.5, down=.8) for g in (slow, fast))
            np.testing.assert_array_equal(a.need, b.need); np.testing.assert_array_equal(a.cap, b.cap)
            capped += bool(np.isfinite(a.cap).any())
        self.assertGreater(capped, 5)          # 确实遇到过头顶有东西的情况


class StandTest(unittest.TestCase):
    def test_picks_the_level_nearest_to_the_estimate(self):
        ground = make(items=[(-20, -20, 20, 20, 112, 116), (20, -10, 40, 10, 99, 112)])
        self.assertAlmostEqual(100, ground.stand(*px(0, 0)), delta=.1)
        self.assertAlmostEqual(116, ground.stand(*px(0, 0), near=119), delta=.1)
        self.assertAlmostEqual(100, ground.stand(*px(0, 0), near=103), delta=.1)
        self.assertAlmostEqual(112, ground.stand(*px(30, 0), near=113), delta=.1)
        self.assertAlmostEqual(100, ground.stand(*px(0, 0), near=250), delta=.1)  # 估计离谱：按地面

    def test_footing_on_flat_ground_is_certain(self):
        height, spread = make().footing(*px(0, 0), near=103., sigma=3.)
        self.assertAlmostEqual(100., height, delta=.1); self.assertLess(spread, .2)

    def test_footing_beside_a_rock_is_uncertain(self):
        """定位误差一两米，说不清踩在 107 的石头上还是 100 的地上。"""
        ground = make(items=[(0, -20, 40, 20, 100, 107)])
        _, spread = ground.footing(*px(0, 0), near=103.5, sigma=4.)
        self.assertGreater(spread, 2.)
        height, spread = ground.footing(*px(0, 0), near=107., sigma=1.)      # 推算很准时，分得清
        self.assertAlmostEqual(107., height, delta=.2); self.assertLess(spread, 1.)

    def test_footing_picks_the_known_landing_level(self):
        """传送点在台子上：用登记的落地高度认出是台面，不是台子底下的地面。"""
        ground = make(items=[(-4, -4, 4, 4, 118, 120)])
        self.assertAlmostEqual(120., ground.footing(*px(1, 0), near=120., sigma=2.)[0], delta=.2)
        self.assertAlmostEqual(100., ground.footing(*px(1, 0), near=101., sigma=2.)[0], delta=.2)

    def test_footing_without_an_estimate_takes_the_common_level(self):
        self.assertAlmostEqual(100., make().footing(*px(0, 0))[0], delta=.1)
        ground = make(); ground.data.surface.values[:] = game_data.NODATA
        self.assertIsNone(ground.footing(*px(0, 0)))

    def test_teleport_landing_height(self):
        ground = make(places=[Place(10., 123.4, 0.), Place(-100., 50., 0.)])
        self.assertEqual(123.4, ground.place(*px(13, 0)))
        self.assertIsNone(ground.place(*px(40, 0)))


class PackageTest(unittest.TestCase):
    def write(self, root, version="35614636", schema=game_data.SCHEMA):
        data = region(places=[Place(1., 2., 3., "甲")])
        folder = Path(root) / version
        folder.mkdir(parents=True)
        np.save(folder / "xysg-ground.npy", data.ground.values)
        np.save(folder / "xysg-surface.npy", data.surface.values)
        np.save(folder / "xysg-flags.npy", data.flags)
        data.solids.save(folder / "xysg-solids.npz")
        (folder / "places.json").write_text(json.dumps({"xysg": [{"x": 1., "y": 2., "z": 3., "name": "甲"}]}), encoding="utf-8")
        import hashlib
        files = {p.name: {"bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                 for p in folder.iterdir()}
        (folder / "manifest.json").write_text(json.dumps({
            "schema": schema, "version": version, "files": files,
            "regions": {"xysg": {"x0": -HALF, "z0": -HALF, "cell": 1., "cx": 0., "cz": 0., "side": SIDE, "limit_y": 300.}}}),
            encoding="utf-8")
        return folder

    def test_round_trip_and_newest_version_first(self):
        with tempfile.TemporaryDirectory() as root:
            self.write(root, "100"); self.write(root, "35614636")
            data = game_data.load("xysg", root)
            self.assertEqual("35614636", data.version)
            self.assertAlmostEqual(100., data.surface.at(0, 0))
            self.assertEqual("甲", data.places[0].name)
            self.assertIsNone(game_data.load("fls", root))
            del data
            game_data._load.cache_clear()

    def test_the_light_one_leaves_the_solid_things_on_disk(self):
        """只要地面、水面、传送点的，不读碰撞体：那一份一张图占六七十兆。别的和整份一样。"""
        from src.kibo import colliders
        with tempfile.TemporaryDirectory() as root:
            self.write(root)
            whole = game_data.load("xysg", root)
            with patch.object(colliders.Table, "load", side_effect=AssertionError("不该读碰撞体")):
                light = game_data.light("xysg", root)
            self.assertIsNone(light.solids)
            self.assertIsNotNone(whole.solids)
            for name in ("region", "version", "centre", "side", "limit_y", "places"):
                self.assertEqual(getattr(whole, name), getattr(light, name))
            for mine, theirs in ((light.ground.values, whole.ground.values), (light.surface.values, whole.surface.values), (light.flags, whole.flags)):
                np.testing.assert_array_equal(mine, theirs)
            self.assertIsNone(game_data.light("fls", root))
            del whole, light, mine, theirs
            game_data._load.cache_clear()

    def test_landing_points_without_a_height_are_dropped(self):
        """弗利斯有三个传送点表里高度是 0：当真的话，落地就把高度算成地下二百多米。"""
        with tempfile.TemporaryDirectory() as root:
            folder = self.write(root)
            rows = {"xysg": [{"x": 1., "y": 0., "z": 3., "name": "没填"}, {"x": 5., "y": 101.5, "z": 3., "name": "乙"}]}
            text = json.dumps(rows)
            (folder / "places.json").write_text(text, encoding="utf-8")
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            manifest["files"]["places.json"]["bytes"] = (folder / "places.json").stat().st_size
            (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            game_data._load.cache_clear()
            data = game_data.load("xysg", root)
            self.assertEqual(["乙"], [p.name for p in data.places])
            del data
            game_data._load.cache_clear()

    def test_missing_short_or_unknown_packages_are_ignored(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(game_data.load("xysg", root))
            self.assertIsNone(game_data.load("xysg", Path(root) / "没有这个目录"))
            folder = self.write(root)
            self.assertEqual([], game_data.verify(folder))
            with (folder / "places.json").open("a", encoding="utf-8") as f:
                f.write(" ")
            self.assertIsNone(game_data.load("xysg", root))
        with tempfile.TemporaryDirectory() as root:
            self.write(root, schema=99)
            self.assertIsNone(game_data.load("xysg", root))

    def test_rebuilding_keeps_what_other_tools_put_there(self):
        """战斗、养成、知识库的资料也放在同一个版本文件夹里：重做地形不能把它们删掉。"""
        with tempfile.TemporaryDirectory() as root:
            target, work = Path(root) / "7", Path(root) / "_building"
            for folder, rows in ((target, {"manifest.json": "旧", "a.npy": "旧", "battle.json": "战斗"}),
                                 (work, {"manifest.json": "新", "a.npy": "新"})):
                folder.mkdir()
                for name, text in rows.items():
                    (folder / name).write_text(text, encoding="utf-8")
            builder.install(work, target)
            self.assertEqual({"manifest.json": "新", "a.npy": "新", "battle.json": "战斗"},
                             {p.name: p.read_text(encoding="utf-8") for p in target.iterdir()})
            self.assertEqual(["7"], [p.name for p in Path(root).iterdir()])

    def test_verify_finds_changed_content_of_the_same_size(self):
        with tempfile.TemporaryDirectory() as root:
            folder = self.write(root)
            raw = bytearray((folder / "xysg-flags.npy").read_bytes()); raw[-1] ^= 1
            (folder / "xysg-flags.npy").write_bytes(raw)
            self.assertEqual(["xysg-flags.npy"], game_data.verify(folder))


if __name__ == "__main__":
    unittest.main()
