"""空气墙：墙围住的地方登记成禁区，规划、补飞、绕行都不往里飞（主人 2026-12-22 看着实飞指出来的）。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from src.kibo import no_go
from tools.build_air_walls import live_splines, pockets, standing, tall_boxes

ROOT = Path(__file__).resolve().parents[1]
SCALE = {"xysg": .25634765625, "fls": .25634765625}


def wall(**changes):
    box = {"trigger": False, "enabled": True, "go_active": True, "y_min": 100., "y_max": 500.,
           "xz_footprint": [[0, 0], [10, 0], [10, 4], [0, 4]]}
    row = {"scene": 100, "init_hidden": False, "appear": [], "disappear": [], "boxes": [{**box, **changes.pop("box", {})}]}
    return {**row, **changes}


class PocketTests(unittest.TestCase):
    """1000 像素见方的一张图，4 像素约 1 米；东北角用两道墙隔开一块。"""
    ring = [[(40, 40), (960, 40), (960, 960), (40, 960)]]
    walls = [[(600, 20), (616, 20), (616, 400), (600, 400)], [(600, 384), (980, 384), (980, 400), (600, 400)]]
    outside = [(100, 100), (200, 800), (800, 700)]

    def find(self, walls=None, stations=None, lines=()):
        return pockets(self.ring, self.walls if walls is None else walls, self.outside if stations is None else stations,
                       lines, size=1000, scale=.25)

    def test_walled_corner_is_found(self):
        (polygon, area, inside), = self.find()
        ring = np.array(polygon, np.float32)
        import cv2
        for point, expected in (((800, 200), True), ((920, 80), True), ((500, 200), False), ((800, 500), False)):
            self.assertEqual(cv2.pointPolygonTest(ring, point, False) >= 0, expected, point)
        self.assertEqual(inside, [])
        self.assertAlmostEqual(area, (932 - 616) * (384 - 68) * .25 ** 2, delta=400)      # 贴着红线 7 米的边不算

    def test_wall_drawn_as_a_line(self):
        """样条墙只有走线，没有厚度：一格宽也要拦得住。"""
        line = [[(600, 20), (600, 200), (640, 390), (980, 390)]]
        (polygon, area, _), = self.find(walls=[], lines=line)
        self.assertGreater(area, 5000)
        self.assertLess(max(y for _, y in polygon), 400)

    def test_strip_along_the_boundary_is_left_out(self):
        self.assertEqual(self.find(walls=[], lines=[[(20, 60), (980, 60)]]), [])           # 离红线 5 米：本来就不去
        self.assertEqual(len(self.find(walls=[], lines=[[(20, 140), (980, 140)]])), 1)     # 25 米宽的一条要登记

    def test_wall_thickness_is_covered_but_not_the_open_side(self):
        import cv2
        ring = np.array(self.find()[0][0], np.float32)
        self.assertGreaterEqual(cv2.pointPolygonTest(ring, (606, 200), True), 0)      # 墙身也算在里面
        self.assertLess(cv2.pointPolygonTest(ring, (590, 200), True), 0)              # 墙外这一侧还能飞

    def test_side_with_most_stations_is_the_open_world(self):
        (polygon, _, inside), = self.find(stations=[(800, 100), (800, 200), (900, 300), (100, 100)])
        self.assertEqual(inside, [3])                # 传送点多的一侧才是大世界，另一侧算围住的

    def test_open_gap_leaves_only_the_wall_itself(self):
        (polygon, area, inside), = self.find(walls=self.walls[:1])
        self.assertEqual((area, inside), (0., []))
        self.assertLess(max(x for x, _ in polygon), 640)               # 墙后面的地方还能绕过去

    def test_no_walls_inside_the_boundary(self):
        self.assertEqual(self.find(walls=[]), [])

    def test_neighbouring_corner_and_leaning_wall_are_one_area(self):
        # 2026-12-22 实飞最后卡在两堵墙的夹角里：斜墙底面很宽，整个都不能飞
        wide = [(600, 384), (980, 384), (980, 440), (600, 440)]
        cut = [(780, 20), (796, 20), (796, 400), (780, 400)]
        self.assertEqual(len(self.find(walls=[self.walls[0], wide, cut])), 1)

    def test_no_stations_known(self):
        self.assertEqual(len(self.find(stations=[])), 1)


class WhichWallsTests(unittest.TestCase):
    def test_only_walls_that_are_always_there(self):
        self.assertTrue(standing(wall()))
        self.assertFalse(standing(wall(init_hidden=True)))
        self.assertFalse(standing(wall(disappear=[{"code": 1}])))      # 做完任务就没了
        self.assertFalse(standing(wall(appear=[{"code": 1}])))

    def test_only_solid_tall_boxes_of_this_map(self):
        rows = [wall(), wall(scene=101), wall(box={"trigger": True}), wall(box={"enabled": False}),
                wall(box={"go_active": False}), wall(box={"y_max": 130.}), wall(boxes=0)]
        self.assertEqual(len(tall_boxes(rows, 100)), 1)


    def test_only_the_copy_that_is_switched_on(self):
        """同一堵样条墙在预制体里放了十七份，只有一份开着；用错了会把地图中间切得乱七八糟。"""
        spline = lambda go: {"go": go, "closed": 1, "points_xyz": [[0, 200, 0], [9, 200, 0], [9, 200, 9]]}
        row = wall(prefab="FieldItem/World/pre_x.prefab", splines=[spline("旧"), spline("新")])
        clips = {"pre_x": [{"kind": "MeshCollider", "go": "旧", "active": False, "enabled": True},
                           {"kind": "MeshCollider", "go": "新", "active": True, "enabled": True},
                           {"kind": "SplineMesh", "go": "旧", "active": True, "enabled": 1}]}
        lines = live_splines([row, {**row, "scene": 101}, {**row, "disappear": [{"code": 1}]}], clips, 100)
        self.assertEqual([[(0, 0), (9, 0), (9, 9), (0, 0)]], [[tuple(p) for p in line] for line in lines])
        self.assertEqual([], live_splines([row], {}, 100))


class RegisteredTests(unittest.TestCase):
    """登记好的数据：来自 2026-12-22 的解包，和当天实飞碰到的位置对得上。"""

    def zones(self, region):
        return [no_go.Zone(d, SCALE[region]) for d in no_go.definitions(region) if d.get("air_wall")]

    def test_local_no_go_file_does_not_hide_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "no_go.json"
            local.write_text(json.dumps({"xysg": [], "fls": []}), encoding="utf-8")
            with mock.patch.object(no_go, "CONFIG", local):
                self.assertTrue(self.zones("xysg"))
                self.assertTrue(self.zones("fls"))

    def test_unknown_map_has_none(self):
        self.assertEqual([d for d in no_go.definitions("nowhere") if d.get("air_wall")], [])

    def test_missing_or_broken_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "air_walls.json"
            for text in (None, "{", "[]", '{"xysg": 3}'):
                if text is not None:
                    broken.write_text(text, encoding="utf-8")
                with mock.patch.object(no_go, "AIR_WALLS", broken):
                    no_go._air_walls.cache_clear()
                    self.assertEqual(self.zones("xysg"), [])
        no_go._air_walls.cache_clear()

    def cave(self):
        return next(z for z in self.zones("xysg") if z.contains((1322, 3160)))

    def test_the_cave_targets_that_wasted_the_refly(self):
        cave = self.cave()
        for x, y in ((1204, 3147), (1322, 3160), (1248, 3054), (1163, 3048), (1202, 2999)):
            self.assertTrue(cave.contains((x, y)))
        # 2026-12-22 实飞在这几处贴着墙推了一分多钟：往洞里的目标去就会穿墙
        for x, y in ((1138, 3382), (1126, 3376), (1084, 3348)):
            self.assertTrue(cave.crosses((x, y), (1204, 3147)))

    def test_the_corner_where_it_got_stuck(self):
        self.assertTrue(self.cave().contains((986, 3286)))

    def test_the_crater_in_the_middle(self):
        """新芽中间的大坑整圈都是墙：全部实飞记录没有一次进去过。"""
        zones = self.zones("xysg")
        self.assertTrue(any(z.crosses((3000, 4000), (4700, 4000)) for z in zones))
        self.assertTrue(any(z.contains((3850, 4000)) for z in zones))

    def test_places_flown_through_stay_open(self):
        cave = self.cave()
        # 同一趟主线飞过的地方，离墙 4 米和 9 米
        for x, y in ((1626, 3192), (1644, 3202)):
            self.assertFalse(cave.contains((x, y)), (x, y))

    def test_recorded_routes_never_cross_a_wall(self):
        for path in sorted((ROOT / "assets" / "routes").rglob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            region = data.get("region") if isinstance(data, dict) else None
            if region not in SCALE:
                continue
            # 主人录的线有一处离墙不到 2 米，在余量里面；墙身本身不能穿
            zones = [no_go.Zone({**d, "margin_m": 0.}, SCALE[region]) for d in no_go.definitions(region) if d.get("air_wall")]
            points = [(p["x"], p["y"]) for p in data.get("waypoints") or ()]
            for a, b in zip(points, points[1:]):
                self.assertFalse(any(z.crosses(a, b) for z in zones), (path.name, a, b))


if __name__ == "__main__":
    unittest.main()
