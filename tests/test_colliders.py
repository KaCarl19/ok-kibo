"""游戏场景静态碰撞体做成的高度区间表（2026-12-22：体素在唤雷遗迹北崖只看到 175 米，碰撞体里的树干顶到 192 米）。"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.kibo import colliders as c


def scene(*items):
    """items: (kind, centre xyz, size xyz, radius, height, layer[, mesh index]) 用单位矩阵摆在世界坐标里。"""
    n = len(items)
    arrays = dict(kind=np.zeros(n, np.uint8), matrix=np.zeros((n, 3, 4), np.float32),
                  center=np.zeros((n, 3), np.float32), size=np.zeros((n, 3), np.float32),
                  radius=np.zeros(n, np.float32), height=np.zeros(n, np.float32),
                  direction=np.ones(n, np.uint8), mesh=np.full(n, -1, np.int32),
                  layer=np.zeros(n, np.uint8))
    for i, item in enumerate(items):
        kind, centre, size, radius, height, layer = item[:6]
        arrays["kind"][i], arrays["center"][i], arrays["size"][i] = kind, centre, size
        arrays["radius"][i], arrays["height"][i], arrays["layer"][i] = radius, height, layer
        arrays["matrix"][i] = np.hstack([np.eye(3), np.zeros((3, 1))])
        if len(item) > 6:
            arrays["mesh"][i] = item[6]
    # 一个网格：40×40 米的平板（两块三角），世界高度由中心给出
    arrays["mesh_vertices"] = np.array([[0, 0, 0], [40, 0, 0], [40, 0, 40], [0, 0, 40]], np.float32)
    arrays["mesh_vertex_starts"] = np.array([0], np.int32)
    arrays["mesh_triangles"] = np.array([[0, 1, 2], [0, 2, 3]], np.int32)
    arrays["mesh_triangle_starts"] = np.array([0], np.int32)
    return arrays


TREE = (c.KIND_CAPSULE, (10., 115., 20.), (0., 0., 0.), .5, 30., 0)          # 地面 100 米上 30 米高的树干
ROCK = (c.KIND_BOX, (60., 105., 20.), (6., 10., 6.), 0., 0., 0)              # 100–110 米的石头
ISLAND = (c.KIND_MESH, (0., 0., 0.), (0., 0., 0.), 0., 0., 0, 0)            # 下面单独平移到 200 米
STEP = (c.KIND_BOX, (90., 102., 20.), (4., 4., 4.), 0., 0., 24)             # 台阶落脚的 IK 碰撞体，不算


class TableTest(unittest.TestCase):
    def table(self, *items, island_y=None):
        arrays = scene(*items)
        if island_y is not None:
            k = [i for i, it in enumerate(items) if it[0] == c.KIND_MESH][0]
            arrays["matrix"][k, :, 3] = (100., island_y, 100.)
        return c.Table.build(arrays)

    def test_tree_trunk_top_from_the_ground(self):
        t = self.table(TREE)
        self.assertAlmostEqual(t.top(10., 20., 100.), 130., delta=.6)

    def test_a_trunk_next_to_the_sample_point_still_counts(self):
        t = self.table(TREE)
        self.assertAlmostEqual(t.top(12., 21., 100.), 130., delta=.6)   # 树干只有 1 米粗，采样点每 4 米一个

    def test_open_ground_has_nothing(self):
        self.assertIsNone(self.table(TREE).top(30., 20., 100.))

    def test_box_rock(self):
        self.assertAlmostEqual(self.table(ROCK).top(60., 20., 100.), 110., delta=.6)

    def test_floating_island_above_the_flight_height_is_ignored(self):
        t = self.table(ISLAND, island_y=200.)
        self.assertIsNone(t.top(120., 120., 100.))

    def test_low_overhang_within_the_flight_height_counts(self):
        # 离地 12 米的桥面：贴地 15 米飞会撞上，要从它上面过
        t = self.table(ISLAND, island_y=112.)
        self.assertAlmostEqual(t.top(120., 120., 100.), 112., delta=.6)

    def test_ik_step_colliders_are_ignored(self):
        self.assertIsNone(self.table(STEP).top(90., 20., 100.))

    def test_only_the_map_square_is_kept(self):
        # 场景里有离地图几公里的碰撞体，按全部碰撞体的范围建表要 2100 万格、一百多兆内存；只留地图范围
        far = (c.KIND_BOX, (5000., 105., 5000.), (6., 10., 6.), 0., 0., 0)
        t = c.Table.build(scene(TREE, far), bounds=(-100., -100., 100., 100.))
        self.assertLess(t.nx * t.nz, 200)
        self.assertAlmostEqual(t.top(10., 20., 100.), 130., delta=.6)
        self.assertIsNone(t.top(5000., 5000., 100.))
        self.assertEqual(t.starts.dtype, np.int32)

    def test_large_triangles_are_filled_inside(self):
        # 审查 2026-12-22：包围盒超过 4096 格的大三角（遗迹、大岩石的面）原来只采边和顶点，中间整片没有
        arrays = scene(ISLAND)
        k = 0
        arrays["matrix"][k, :, :3] = np.eye(3) * 6.     # 40 米的板放大到 240 米：包围盒 120×120 格
        arrays["matrix"][k, :, 3] = (0., 110., 0.)
        t = c.Table.build(arrays)
        self.assertAlmostEqual(t.top(180., 60., 100.), 110., delta=.6)   # 三角内部，离三条边都六十米以上

    def test_corrupt_table_file_means_no_colliders(self):
        # 审查 2026-12-22：截断的表抛 BadZipFile，会让整段剖面都没了（连网格和体素保护一起丢）
        with tempfile.TemporaryDirectory() as tmp, patch.object(c, "ROOT", Path(tmp)):
            c.load_table.cache_clear()
            c.table_file("xysg").write_bytes(b"PK\x03\x04 truncated")
            self.assertIsNone(c.load_table("xysg"))
        c.load_table.cache_clear()

    def test_gap_can_be_widened_for_a_higher_planned_flight(self):
        # 审查 2026-12-22：默认档离地 30 米时，底部在地面以上 23–30 米的东西原来不接，所需高度会落在它里面
        t = self.table(ISLAND, island_y=128.)
        self.assertIsNone(t.top(120., 120., 100.))
        self.assertAlmostEqual(t.top(120., 120., 100., gap=38.), 128., delta=.6)

    def test_cache_round_trip(self):
        t = self.table(TREE, ROCK)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.npz"
            t.save(path)
            again = c.Table.load(path)
        self.assertAlmostEqual(again.top(10., 20., 100.), 130., delta=.6)
        self.assertAlmostEqual(again.top(60., 20., 100.), 110., delta=.6)


class SolidTest(unittest.TestCase):
    class Mesh:
        region = "xysg"

        def world(self, px, py):
            return px, py

    def test_solid_converts_map_pixels_to_world(self):
        t = TableTest().table(TREE)
        solid = c.solid(t, self.Mesh())
        self.assertAlmostEqual(solid(10., 20., 100.), 130., delta=.6)

    def test_missing_table_gives_no_solid(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(c, "ROOT", Path(tmp)):
            c.load_table.cache_clear()
            self.assertIsNone(c.load_table("xysg"))
        c.load_table.cache_clear()

    def test_terrain_colliders_come_from_the_local_table(self):
        from src.kibo import terrain_floor as tf
        t = TableTest().table(TREE)
        terrain = SimpleNamespace(mesh=self.Mesh(), volumes=())
        with patch.object(c, "load_table", lambda region: t):
            self.assertAlmostEqual(tf.terrain_colliders(terrain)(10., 20., 100.), 130., delta=.6)
        with patch.object(c, "load_table", lambda region: None):
            self.assertIsNone(tf.terrain_colliders(terrain))

    def test_centre_line_takes_the_higher_of_voxels_and_colliders(self):
        from src.kibo import terrain_floor as tf
        sampler = tf.Sampler(self.Mesh(), solid=lambda x, y, g: 120., centre_solid=lambda x, y, g, gap=None: 130.)
        self.assertEqual(sampler.top(10., 20., 100., centre=True), 130.)
        self.assertEqual(sampler.top(10., 20., 100.), 120.)

    def test_profile_chains_colliders_up_to_the_planned_height(self):
        from src.kibo import terrain_floor as tf
        t = TableTest().table(ISLAND, island_y=128.)

        class Flat:
            def world(self, px, py):
                return px, py

            def hits(self, x, z):
                return ((100., 0),)
        p = tf.build_profile([(100., 120.), (140., 120.)], tf.Sampler(Flat(), centre_solid=c.solid(t, Flat())), 1.,
                             clearance=30., steep_extra=0.)
        self.assertGreaterEqual(p.need(120., 120.), 128. + tf.OBSTACLE_MARGIN_M - .6)

    def test_broken_collider_lookup_does_not_lose_the_terrain_profile(self):
        from src.kibo import terrain_floor as tf

        def broken(region):
            raise RuntimeError("坏表")
        terrain = SimpleNamespace(mesh=self.Mesh(), volumes=())
        with patch.object(c, "load_table", broken):
            self.assertIsNone(tf.terrain_colliders(terrain))

    def test_trees_beside_the_line_do_not_raise_the_flight(self):
        # 两侧 12 米查的是坡；碰撞体（多半是树干）只看航线本身，不然林子里处处都抬高（离线：中位 16→22 米）
        from src.kibo import terrain_floor as tf

        class Flat:
            def world(self, px, py):
                return px, py

            def hits(self, x, z):
                return ((100., 0),)
        beside = lambda x, y, g, gap=None: 125. if 300 <= x <= 320 and abs(y) > 5 else None
        on_line = lambda x, y, g, gap=None: 125. if 300 <= x <= 320 and abs(y) < 1 else None
        side = tf.build_profile([(0., 0.), (600., 0.)], tf.Sampler(Flat(), centre_solid=beside), 1.,
                                clearance=15., steep_extra=0.)
        line = tf.build_profile([(0., 0.), (600., 0.)], tf.Sampler(Flat(), centre_solid=on_line), 1.,
                                clearance=15., steep_extra=0.)
        self.assertEqual(side.need(310., 310.), 115.)
        self.assertEqual(line.need(310., 310.), 125. + tf.OBSTACLE_MARGIN_M)


if __name__ == "__main__":
    unittest.main()
