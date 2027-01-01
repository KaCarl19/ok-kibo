"""落下来站不站得住：用几块三角面搭的房脊、栏杆、棚子试；开发机上再拿真的碰撞面对一遍随包那两张表。"""
import json
import math
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np

from src.kibo import chest_book, side_way

with patch.object(sys, "path", sys.path[:]):               # 那几个脚本会往前面加文件夹，别留给别的测试
    from tools import build_chests, build_side_ways
    from tools.landing import Landing, around


def slab(x0, x1, z0, z1, high, other=None):
    """一块长方形的面，两片三角。西边高 high，东边高 other（不给就是平的）。"""
    other = high if other is None else other
    a, b, c, d = (x0, high, z0), (x1, other, z0), (x1, other, z1), (x0, high, z1)
    return [(a, b, c), (a, c, d)]


def wall(x, z0, z1, low, high):
    return [((x, low, z0), (x, low, z1), (x, high, z1)), ((x, low, z0), (x, high, z1), (x, high, z0))]


RIDGE = [*slab(-.55, .55, -20, 20, 0.), *slab(.55, 3., -20, 20, 0., -8.), *slab(-3., -.55, -20, 20, -8., 0.)]          # 南北走向、顶上 1.1 米宽的房脊，两边是陡坡
FLAT = slab(-9, 9, -9, 9, 0.)


class LandingTests(unittest.TestCase):
    def test_along_the_ridge_is_steady_and_the_slope_is_not(self):
        """102013：以前算「正东 1.4 米」是平地，其实在斜坡外面，落下去就滑到底。"""
        ridge = Landing(RIDGE)
        for north in (1.4, -1.4):
            self.assertTrue(ridge.good(0., north, 7.))
            self.assertGreater(ridge.share(0., north, 7., .6), .75)
        for east in (1.4, -1.4):
            self.assertFalse(ridge.good(east, 0., 7.))
            self.assertLess(ridge.share(east, 0., 7., .6), .3)
        self.assertGreater(ridge.share(0., 1.4, 7., .3), ridge.share(0., 1.4, 7., .6), "落得越准越稳")
        self.assertEqual(1., Landing(FLAT).share(1.4, 0., 7., .6))

    def test_nothing_underneath(self):
        """101001 停在栏杆外面，底下 60 米空着。"""
        deck = Landing([*slab(-1., 1., -9, 9, 0.), *slab(-9, 9, -9, 9, -60.)])
        self.assertAlmostEqual(-60., deck.first(1.5, 0., 7.))
        self.assertFalse(deck.good(1.5, 0., 7.))
        self.assertIsNone(Landing(slab(-1., 1., -9, 9, 0.)).first(1.5, 0., 7.))
        self.assertFalse(Landing(slab(-1., 1., -9, 9, 0.)).good(1.5, 0., 7.))
        self.assertTrue(deck.good(.95, 0., 7.))
        self.assertFalse(Landing(slab(-1., 1., -1., 1., 0.)).good(.95, .95, 7.), "踩在角上，身边一多半是空的")

    def test_against_a_wall(self):
        """卡在矮墙的角里：身边一多半都比脚高，真站上去会被挤开。"""
        corner = Landing([*FLAT, *slab(1.55, 9., -9, 9, .9), *slab(-9., 9., 1.55, 9, .9)])
        self.assertFalse(corner.good(1.5, 1.5, 2.))
        self.assertTrue(corner.good(1.1, 1.1, 2.))
        self.assertFalse(corner.good(2., 0., 7.), "落在墙头上，和箱子差一截")

    def test_a_low_ceiling(self):
        for high, fine in ((1.4, False), (2.4, True)):
            self.assertEqual(fine, Landing([*FLAT, *slab(1., 9, -9, 9, high)]).good(1.5, 0., high - .1), high)

    def test_what_is_met_first_on_the_way_down(self):
        """从棚子上头落下来踩到的是棚顶，从棚子底下落才是地。"""
        shed = Landing([*FLAT, *slab(1., 9, -9, 9, 3.)])
        self.assertEqual((3., 0.), (shed.first(2., 0., 7.), shed.first(2., 0., 2.5)))
        self.assertEqual([0., 3.], shed.hits(2., 0.))
        self.assertEqual((False, True), (shed.good(2., 0., 7.), shed.good(2., 0., 2.5)))

    def test_the_chest_must_be_within_a_walk(self):
        """落脚的那块和箱子中间断开、隔着台阶的，都走不过去。"""
        self.assertFalse(Landing([*slab(-1, .7, -9, 9, 0.), *slab(1.2, 9, -9, 9, 0.)]).good(2., 0., 7.), "中间是空的")
        self.assertFalse(Landing([*slab(-1, .9, -9, 9, 1.), *slab(.9, 9, -9, 9, 0.)]).good(2., 0., 7.), "箱子那边高一米")
        self.assertTrue(Landing([*slab(-1, .9, -9, 9, .5), *slab(.9, 9, -9, 9, 0.)]).good(2., 0., 7.), "半米迈得上去")

    def test_upright_faces_are_not_stood_on(self):
        self.assertEqual([0.], Landing([*FLAT, *wall(1.4, -9, 9, 0., 5.)]).hits(1.4, .3))

    def test_the_ground_counts_too(self):
        """没有碰撞体的地方照地形，一格四个角之间匀着算。"""
        heights = np.fromfunction(lambda i, j: 100. + i, (40, 40))
        mesh = NS(faces=lambda low, high: np.array(slab(119., 121., 219., 221., 131.)))
        land = around(mesh, (heights, 100., 200.), (120., 119.5, 220.))
        self.assertAlmostEqual(11.5, land.first(.5, 0., 20.), msg="碰撞面换成从箱子算")
        self.assertAlmostEqual(119.5 + 3. - 119.5, land.first(3., 0., 20.))
        self.assertAlmostEqual(3.25, land.first(3.25, 0., 20.))
        self.assertIsNone(land.first(40., 0., 20.), "出了地形")


class MeshTests(unittest.TestCase):
    def test_faces_near_a_box(self):
        """方盒子、三角网都收，看不见的那一层（24）和离得远的不收。取点那一步用的是同一批面。"""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        matrix = lambda x: [[1., 0., 0., x], [0., 1., 0., 0.], [0., 0., 1., 0.]]
        np.savez(folder / "1.npz", kind=[0, 2, 2, 0], matrix=[matrix(0.), matrix(4.), matrix(4.), matrix(90.)], mesh=[0, 0, 0, 0], layer=[0, 0, 24, 0],
                 center=[[0., 0., 0.]] * 4, size=[[2., 2., 2.]] * 4, mesh_vertices=[[0., 0., 0.], [1., 0., 0.], [0., 0., 1.]], mesh_triangles=[[0, 1, 2]],
                 mesh_vertex_starts=[0], mesh_triangle_starts=[0])
        mesh, low, high = build_side_ways.Mesh(folder, 1), np.array([-9., -9., -9.]), np.array([9., 9., 9.])
        faces = mesh.faces(low, high)
        self.assertEqual((13, 3, 3), faces.shape)
        self.assertEqual((5., 1.), (faces[-1][:, 0].max(), faces[-1][:, 2].max()))
        self.assertAlmostEqual(1., Landing(faces).first(.5, .5, 7.))
        points = mesh.inside(low, high)
        self.assertEqual(([-1., -1., -1.], [5., 1., 1.]), (points.min(0).tolist(), points.max(0).tolist()))
        self.assertEqual((0, 3, 3), mesh.faces(low + 40., low + 41.).shape)
        self.assertEqual((0, 3), mesh.inside(low + 40., low + 41.).shape)


@unittest.skipUnless((build_chests.HARVEST / "world" / "colliders_pc").is_dir(), "这台电脑上没有解包的碰撞面")
class ShippedTests(unittest.TestCase):
    """随包那两张表，照真的碰撞面再算一遍。"""

    @classmethod
    def setUpClass(cls):
        cls.table = json.loads(chest_book.SHIPPED.read_text(encoding="utf-8"))
        cls.worlds = {region: build_side_ways.world(build_chests.HARVEST, scene) for region, scene in build_chests.SCENES.items()}

    def land(self, id):
        region, row = next((region, row) for region in self.worlds for row in self.table[region]["spots"] if row[0] == id)
        return region, around(*self.worlds[region], row[2:5])

    def test_the_seven_footholds(self):
        for region, world in self.worlds.items():
            found = build_chests.feet(self.table[region]["spots"], lambda at: around(*world, at))
            self.assertEqual(self.table[region]["feet"], found)

    def test_the_five_that_stop_somewhere_else(self):
        """101001 原来停在栏杆外面。这五处停的地方，偏出去 0.8 米上下也有九成落得住。"""
        for id in (101001, 100908, 102011, 100801, 102102):
            region, land = self.land(id)
            side = side_way.Side(*json.loads(side_way.SHIPPED.read_text(encoding="utf-8"))[region][str(id)])
            self.assertGreaterEqual(land.share(side.east, side.north, side.high, build_side_ways.OFF_M), build_side_ways.STEADY, id)
            self.assertLessEqual(math.hypot(side.east, side.north), build_side_ways.NEAR_M)

    def test_a_metre_low_they_still_clear_the_railing(self):
        """进去的最后 6 米，人低一米也碰不到东西。101001 栏杆外面是 54 米的半空，撞上了就在那里下坐骑。"""
        def touched(id, high=None):
            region, _ = self.land(id)
            side = side_way.Side(*json.loads(side_way.SHIPPED.read_text(encoding="utf-8"))[region][str(id)])
            side = side if high is None else replace(side, high=high)
            at, a = np.array(next(row for row in self.table[region]["spots"] if row[0] == id)[2:5]), math.radians(side.way)
            points = self.worlds[region][0].inside(at - [9., 3., 9.], at + [9., 9., 9.]) - at
            east, up, north = points[:, 0] - side.east, points[:, 1] - side.high + build_side_ways.SAG_M, points[:, 2] - side.north
            along, across = east * math.sin(a) + north * math.cos(a), east * math.cos(a) - north * math.sin(a)
            return int(((along > 0.) & (along < build_side_ways.NEARLY_M) & (abs(across) < 1.) & (up > .1) & (up < build_side_ways.TALL)).sum())
        for id in (101001, 100908, 102011, 100801, 102102):
            self.assertEqual(0, touched(id), id)
        self.assertTrue(touched(101001, 2.) and touched(102011, 2.5), "以前写的高度")


if __name__ == "__main__":
    unittest.main()
