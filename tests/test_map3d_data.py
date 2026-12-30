"""3D 地图的网格：写进去、读出来，按块取，远近怎么挑，后台线程。用一小块假的地，不要真数据。"""
import copy
import dataclasses
import json
import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np

from src.kibo import colliders, game_data, map3d_data as m3
from tools import build_map3d as made

SIDE = 200


def land(bump=0.):
    """200 米见方的平地，高 10 米；东北角有一块水，中间缺一格地形。"""
    ground = np.full((SIDE, SIDE), round(10 / game_data.UNIT_M), np.int16)
    ground[:, 100] += round(bump / game_data.UNIT_M)
    flags = np.zeros((SIDE, SIDE), np.uint8)
    flags[150:, 150:] = game_data.WATER
    ground[70, 70] = game_data.NODATA
    grid = game_data.Grid(-100., -100., 1., ground)
    empty = colliders.Table(-100., -100., SIDE, SIDE, 1., np.zeros(SIDE * SIDE + 1, np.int32), np.zeros(0, np.float32), np.zeros(0, np.float32))
    return game_data.RegionData("xysg", "1", (0., 0.), 200., grid, grid, flags, empty, None)


def ball(n=24):
    """半径 5 米的球，三角形多到够减。"""
    up, round_ = np.meshgrid(np.linspace(0, np.pi, n), np.linspace(0, 2 * np.pi, 2 * n, endpoint=False), indexing="ij")
    points = 5 * np.stack([np.sin(up) * np.cos(round_), np.cos(up), np.sin(up) * np.sin(round_)], axis=-1).reshape(-1, 3)
    i, j = np.meshgrid(np.arange(n - 1), np.arange(2 * n), indexing="ij")
    a, b, c, d = (x.ravel() for x in (i * 2 * n + j, (i + 1) * 2 * n + j, i * 2 * n + (j + 1) % (2 * n), (i + 1) * 2 * n + (j + 1) % (2 * n)))
    return points, np.concatenate([np.stack([a, c, b], 1), np.stack([b, c, d], 1)])


def around(angle):
    s, c = np.sin(angle), np.cos(angle)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


class PackTests(unittest.TestCase):
    """真的走一遍 tools/build_map3d.py：只有简化那一步换成假的（那个小包只有做网格的电脑有）。"""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = cls.root = Path(cls.temp.name)
        points, faces = ball()
        cls.turn = [around(.7) @ np.diag([1, 2, 1.]), np.diag([-1, 1, 1.]), np.eye(3) * .05, np.eye(3), np.eye(3), np.eye(3)]
        cls.move = np.array([[0, 12, 0], [60, 12, -60], [-50, 10, -50], [30, -20, 30], [30, -20, 30], [900, 0, 0.]])
        n = len(cls.move) + 1
        matrix = np.concatenate([np.array([*cls.turn, np.eye(3)]), np.append(cls.move, [[-60, 20, 60.]], axis=0)[:, :, None]], axis=2)
        zero = np.zeros(n, np.int32)
        arrays = dict(kind=np.array([2] * (n - 1) + [0], np.uint8), matrix=matrix.astype(np.float32), center=np.zeros((n, 3), np.float32), size=np.full((n, 3), 4, np.float32),
                      radius=zero.astype(np.float32), height=zero.astype(np.float32), direction=zero.astype(np.uint8), mesh=np.r_[zero[:-1], -1].astype(np.int32),
                      layer=zero.astype(np.uint8), mesh_vertex_starts=np.array([0], np.int32), mesh_vertices=points.astype(np.float32),
                      mesh_triangle_starts=np.array([0], np.int32), mesh_triangles=faces.astype(np.int32))
        (root / "world/colliders_pc").mkdir(parents=True)
        (root / "world/dl_apd/repo/apc/nav_mesh").mkdir(parents=True)
        (root / "terrain").mkdir()
        np.savez(root / "world/colliders_pc/100.npz", **arrays)
        (root / "world/colliders_pc.json").write_text(json.dumps([{"scene": 100, "mesh_names": ["ast_fbx_gen_rock_large_01_col.asset"]}]), encoding="utf-8")
        np.savez(root / "world/dl_apd/repo/apc/nav_mesh/100.npz", vertices=np.array([[-9, 10, -9], [9, 10, -9], [0, 10, 9.]], np.float32), triangles=np.array([[0, 1, 2]], np.uint32))
        np.savez(root / "terrain/xysg_terrain_1m.npz", h_max=np.full((SIDE, SIDE), 7, np.float32), origin_xz=np.array([-100., -100.]), version=np.array("1"))
        cls.whole = points, faces
        cls.keep, made.ladder = made.ladder, lambda at, tri, most: [(0., at, tri), (1., *made.BOX)] if most > 1 else [(0., at, tri)]
        cls.data = land()
        cls.data.solids = colliders.Table.build(arrays, 1., (-100, -100, 99, 99))
        edge = [[(4096 + a * 4000, 4096 + b * 4000) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]]
        cls.path = made.build("xysg", root, root / "out", cls.data, {"xysg": edge}, log=lambda *_: None)
        cls.world = m3.read(cls.path, cls.data)

    @classmethod
    def tearDownClass(cls):
        made.ladder = cls.keep
        cls.temp.cleanup()

    def nearest(self, at):
        return int(np.linalg.norm((self.world.lo + self.world.hi) / 2 - at, axis=1).argmin())

    def test_what_is_kept(self):
        # 压扁在一起的两个只留一个，那一个又整个埋在地下；900 米外的够不着。剩两个球、一个小球、一个盒子
        self.assertEqual(len(self.world.mesh), 4)

    def test_everything_stands_where_it_stood(self):
        points, faces = self.whole
        for turn, move in zip(self.turn[:3], self.move):
            with self.subTest(move=move):
                mesh = self.world.bake(np.array([self.nearest(move)]), whole=True)
                away = np.linalg.norm(mesh.vertices["at"][:, None] - (points @ turn.T + move)[None], axis=2)
                self.assertLess(max(away.min(axis=1).max(), away.min(axis=0).max()), .03)

    def test_faces_look_outward_even_when_mirrored(self):
        for move in self.move[:2]:
            mesh = self.world.bake(np.array([self.nearest(move)]), whole=True)
            out = mesh.vertices["at"] - move
            self.assertGreater((out * mesh.vertices["normal"]).sum(axis=1).min(), 0)
            corners = mesh.vertices["at"][mesh.triangles].astype(float)
            face = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
            self.assertGreaterEqual(((corners.mean(axis=1) - move) * face).sum(axis=1).min(), -1e-3)

    def test_far_blocks_are_coarse_and_skip_small_things(self):
        near, far = (sum(len(self.world.solids(level, ix, iz).triangles) for ix in range(self.world.count(level)) for iz in range(self.world.count(level))) for level in (0, 3))
        self.assertGreater(near, 3 * len(self.whole[1]) // 2)
        self.assertLessEqual(far, 24)

    def test_buried_faces_are_left_out(self):
        k = np.array([self.nearest(self.move[1])])
        self.assertLess(len(self.world.bake(k).triangles), len(self.world.bake(k, whole=True).triangles))

    def test_kind_and_cave_roof(self):
        rock = self.world.bake(np.array([self.nearest(self.move[0])]), whole=True).vertices
        self.assertEqual({int(k) & 7 for k in rock["kind"]}, {m3.ROCK})
        roof = rock["kind"] & m3.ROOF > 0
        self.assertTrue(roof[(rock["at"][:, 1] > 13) & (np.hypot(rock["at"][:, 0], rock["at"][:, 2]) < 3)].all())
        self.assertFalse(roof[rock["at"][:, 1] < 12].any())
        box = self.world.bake(np.array([self.nearest([-60, 20, 60])]), whole=True).vertices
        self.assertEqual(set(box["kind"].tolist()), {m3.BUILDING})

    def test_what_stands_over_you(self):
        # 半径 5 米、竖着拉长一倍的球浮在 2 到 22 米，地面 10 米：底面埋在地里，不算有一层。盒子在 18 到 22 米，底下空着 8 米
        self.assertEqual(self.world.floors(0., 0.), [])
        self.assertEqual([tuple(round(v) for v in row) for row in self.world.floors(-60., 60.)], [(10, 18)])
        self.assertEqual(self.world.floors(-20., 60.), [])
        self.assertEqual(self.world.floors(500., 500.), [])

    def test_same_file_twice(self):
        again = made.build("xysg", self.root, self.root / "again", self.data, {"xysg": [[(96, 96), (8096, 96), (8096, 8096), (96, 8096)]]}, log=lambda *_: None)
        self.assertEqual(self.path.read_bytes(), again.read_bytes())

    def test_wrong_ground_is_refused(self):
        other = land()
        other.ground = game_data.Grid(-99., -100., 1., other.ground.values)
        with self.assertRaises(ValueError):
            m3.read(self.path, other)

    def test_broken_file_is_no_file(self):
        folder = self.root / "broken"
        folder.mkdir()
        (folder / "xysg-map3d.npz").write_bytes(self.path.read_bytes()[:5000])
        old, light = m3.FOLDERS, game_data.light
        m3.FOLDERS, game_data.light = (folder,), lambda region: self.data
        try:
            with self.assertLogs(m3.logger, "WARNING"):
                self.assertIsNone(m3.load("xysg"))
            self.assertIsNone(m3.load("fls"))
        finally:
            m3.FOLDERS, game_data.light = old, light

    # ---- 地面、水 ----

    def test_ground_is_flat_faces_up_and_has_the_hole(self):
        mesh = self.world.ground(0, 1, 1)
        top = mesh.vertices[mesh.vertices["at"][:, 1] > 9.5]
        self.assertTrue(np.allclose(top["at"][:, 1], 10))
        self.assertTrue((top["normal"] == (0, 127, 0)).all())
        self.assertEqual(self.faces_up(mesh, 9.5), 64 * 64 * 2 - 8)              # 缺一格，挨着它的四块方格都不画

    @staticmethod
    def faces_up(mesh, above):
        corners = mesh.vertices["at"][mesh.triangles].astype(float)
        up = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])[:, 1]
        flat = corners[:, :, 1].min(axis=1) > above
        assert (up[flat] > 0).all()
        return int(flat.sum())

    def test_neighbours_share_their_edge(self):
        left, right = (self.world.ground(0, ix, 0).vertices["at"] for ix in (0, 1))
        self.assertEqual(left[:, 0].max(), right[:, 0].min())
        coarse = self.world.ground(1, 0, 0).vertices["at"]
        self.assertEqual(set(coarse[:, 0]) - set(left[:, 0]) - set(right[:, 0]), set())

    def test_water_lies_on_top_of_its_bed(self):
        water, ground = self.world.water(0, 2, 2), self.world.ground(0, 2, 2)
        self.assertTrue(np.allclose(water.vertices["at"][:, 1], 10))
        self.assertEqual(set(water.vertices["kind"].tolist()), {m3.WATER})
        deep = ground.vertices["at"][(ground.vertices["at"][:, 0] > 60) & (ground.vertices["at"][:, 2] > 60)]
        self.assertAlmostEqual(float(deep[:, 1].max()), 7, places=3)
        self.assertEqual(len(self.world.water(0, 0, 0).triangles), 0)

    def test_pool_walled_in_ends_where_the_water_ends(self):
        z, x = np.mgrid[:SIDE, :SIDE] - 32.
        wet = np.hypot(x, z) < 12                                         # 池子里 10 米高，外头低一米：没有岸，靠墙围着
        flat = np.where(wet, 500, 450).astype(np.int16)
        world = copy.copy(self.world)
        world.data = dataclasses.replace(self.data, ground=dataclasses.replace(self.data.ground, values=flat), flags=wet * game_data.WATER)
        world._water = world._shore()
        for level in (0, 1):
            pool = world.water(level, 0, 0)
            used = pool.vertices["at"][np.unique(pool.triangles)]
            far = np.hypot(used[:, 0] + 100 - 32.5, used[:, 2] + 100 - 32.5)
            self.assertLess(far.max(), 12.4)
            self.assertGreater(far[far > 11.3].size, 20)
        flat[~wet] = 550                                                  # 岸比水高：照旧伸进岸里，不露缝
        self.assertGreater(np.hypot(*(world.water(0, 0, 0).vertices["at"][:, [0, 2]] + 100 - 32.5).T).max(), 13)

    def test_slope_leans_the_right_way(self):
        world = object.__new__(m3.World)
        world.__dict__.update(self.world.__dict__, data=land(bump=2.))
        rows = world.ground(0, 1, 0).vertices
        west, east = (rows[(rows["at"][:, 0] == x) & (rows["at"][:, 1] > 9.5)]["normal"] for x in (-.5, 1.5))      # 垄在 x = 0.5
        self.assertTrue((west[:, 0] < 0).all() and (east[:, 0] > 0).all())

    # ---- 挑哪些块 ----

    def test_blocks_cover_everything_once(self):
        for eye in ((0, 10, 0), (0, 400, 0), (3000, 3000, 0), (-90, 12, 90)):
            seen = np.zeros((8, 8), int)
            for level, ix, iz in self.world.visible(eye):
                seen[iz << level:(iz + 1) << level, ix << level:(ix + 1) << level] += 1
            self.assertTrue((seen[:4, :4] == 1).all(), eye)
        self.assertEqual({key[0] for key in self.world.visible((0, 5000, 0))}, {3})
        self.assertEqual(self.world.visible((0, 10, 0))[0][0], 0)

    def test_behind_the_camera_is_dropped(self):
        view = np.array([[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 1, 0.]])        # 站在原点朝北看，左右上下各 45 度
        blocks = self.world.visible((0, 0, 0), view)
        self.assertTrue(blocks)
        self.assertTrue(all(self.world.z0 + (iz + 1) * self.world.size(level) > 0 for level, _, iz in blocks))

    # ---- 后台 ----

    def test_loader_makes_what_is_wanted(self):
        told = threading.Event()
        loader = m3.Loader("xysg", told.set, lambda region: self.world)
        self.addCleanup(loader.close)
        loader.want([(0, 1, 1), (3, 0, 0)])
        got = {}
        for _ in range(200):
            told.wait(.05)
            told.clear()
            got.update(loader.take(1))
            if len(got) == 2:
                break
        self.assertEqual(set(got), {(0, 1, 1), (3, 0, 0)})
        self.assertGreater(len(got[0, 1, 1].solids.triangles), 0)
        self.assertEqual(loader.take(), [])
        self.assertNotEqual(loader._thread, threading.current_thread())

    def test_loader_says_it_cannot(self):
        told = threading.Event()
        loader = m3.Loader("xysg", told.set, lambda region: None)
        self.assertTrue(told.wait(5))
        self.assertTrue(loader.failed)
        self.assertEqual(loader.take(), [])


class SmallTests(unittest.TestCase):
    def test_numbers_there_and_back(self):
        values = np.array([0, 1, -1, 127, -128, 40000, -4_000_000, 4_194_303])
        self.assertEqual(m3.numbers(m3.planes(values, 3), 3).tolist(), values.tolist())

    def test_faces_there_and_back(self):
        faces = [np.array([[5, 2, 9], [9, 2, 5], [7, 9, 2]]), np.array([[1, 0, 2]])]
        codes = [m3.pack_faces(one) for one in faces]
        back = m3.unpack_faces(np.concatenate([c for c, _ in codes]), np.array([0, 9, 12]))
        self.assertEqual(codes[0][1][back[:9]].tolist(), faces[0].ravel().tolist())
        self.assertEqual(codes[1][1][back[9:]].tolist(), faces[1].ravel().tolist())

    def test_spin_there_and_back(self):
        pick = np.random.default_rng(2)
        turn = np.linalg.qr(pick.normal(size=(200, 3, 3)))[0] * pick.uniform(.1, 5, (200, 1, 3))
        spin, scale = made.spins(turn)
        self.assertLess(np.abs(m3.turned(spin, scale) - turn).max(), 1e-9)

    def test_names(self):
        for name, kind in (("ast_fbx_gen_rock_large_16_col.asset", m3.ROCK), ("ast_fbx_c_tree_trunk_001_collision.asset", m3.PLANT), ("ast_fbx_homeland_streetlamps_01_collision.asset", m3.BUILDING),
                           ("ast_fbx_windbreakrock_platform_11_collision.asset", m3.BUILDING), ("ast_fbx_lihuazhou_woodenbridge_02_08.asset", m3.BRIDGE)):
            self.assertEqual(made.kind_of(name), kind, name)

    def test_distance_to_a_triangle(self):
        corners = np.array([[[0, 0, 0], [4, 0, 0], [0, 4, 0.]]])
        self.assertTrue(np.allclose(made.away(np.array([[1, 1, 3], [-3, -4, 0], [2, -5, 0], [4, 4, 0.]]), corners), [3, 5, 5, 8 ** .5]))


if __name__ == "__main__":
    unittest.main()
