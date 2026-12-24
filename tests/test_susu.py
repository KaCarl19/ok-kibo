import json
import unittest

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from src.kibo.susu import MAP_FILE, SusuData, icon_file, icon_url, load


class SusuFallbackTest(unittest.TestCase):
    def test_partial_tables_and_other_search(self):
        raw = {
            "meta": {"nodeSizeMult": {}},
            "categories": [{"key": "ore", "name": "矿物", "subs": [{"key": "iron", "name": "铁"}],
                            "node": {"iron": {"root": [1, 1]}}},
                           {"key": "empty", "name": "空"}],
            "map": {"areas": []},
            "entities": {"$col": ["name", "sub", "icon"], "c": [["甲", "乙"], ["iron", None], [None, None]]},
            "variants": {"$col": ["sub", "icon", "fam"], "c": [[None], [None], [None]]},
            "spots": {"unknown": {}, "ore": {"$col": ["sid", "e", "v", "scene", "x", "y"],
                      "c": [["a", "b"], [0, 1], [0, 0], [100, 100], [0, 50], [0, 50]]}},
        }
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            data = load(path)
        self.assertEqual([(p.sid, p.sub) for p in data.points], [("a", "iron"), ("b", None)])
        for query in ("其他", "矿物其他"):
            self.assertEqual(data.search(query), [data.points[1]])


@unittest.skipUnless(MAP_FILE.is_file(), "缺少素素地图数据")
class SusuTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load(MAP_FILE)

    def test_teleports(self):
        for name, region, x, y in (("狼嚎平原·星脉节点", "xysg", 3166.32, 6275.93),
                                   ("夏露露村·星脉节点", "xll", 4383.36, 3750.41)):
            points = [p for p in self.data.search(name) if p.region == region and p.category == "transfer"]
            self.assertTrue(any(abs(p.x - x) < 0.01 and abs(p.y - y) < 0.01 for p in points))

    def test_regions(self):
        self.assertEqual({p.region for p in self.data.points}, {"xysg", "fls", "xll"})
        for p in self.data.points:
            self.assertTrue(0 <= p.x <= 8192 and 0 <= p.y <= 8192, p.sid)
        for region in self.data.by_region:
            self.assertEqual(sum(self.data.counts(region).values()), sum(p.region == region for p in self.data.points))

    def test_categories(self):
        categories = json.loads(MAP_FILE.read_text(encoding="utf-8"))["categories"]
        self.assertEqual([c.key for c in self.data.categories], [c["key"] for c in categories])
        self.assertEqual({cat for cat, sub in self.data.defaults}, {c["key"] for c in categories if c.get("dflt") == 1})

    def test_visible(self):
        args = ("xysg", (4096, 4096), 1, 8192, 8192)
        self.assertFalse(self.data.visible(*args, set()))
        self.assertEqual(len(self.data.visible(*args, self.data.keys)), 600)
        key = ("transfer", "transfer")
        points = self.data.visible(*args, {key})
        self.assertTrue(points)
        self.assertEqual({(p.category, p.sub) for p in points}, {key})
        self.assertEqual([p.sid for p in points], sorted(p.sid for p in points))
        p = points[0]
        self.assertEqual(self.data.visible("xysg", (p.x, p.y), 1, 1, 1, {key}, {p.sid}), [p])

    def test_world_anchored_culling(self):
        p = next(p for p in self.data.points if p.category == "transfer")
        points = [replace(p, sid=str(x), x=x, y=100) for x in (87, 89, 98)]
        data = SusuData(self.data.categories, points, self.data.sizes)
        for center in ((100, 100), (103, 102)):
            visible = data.visible(p.region, center, 1, 200, 200, data.keys)
            self.assertEqual([v.x for v in visible], [87, 98])

    def test_skipping_does_not_hide_a_neighbour(self):
        """跳过的那个别处会画。它不能先占着格子，把旁边那个也弄没。"""
        p = next(p for p in self.data.points if p.category == "transfer")
        points = [replace(p, sid=str(x), x=x, y=100) for x in (87, 89)]
        data = SusuData(self.data.categories, points, self.data.sizes)
        args = p.region, (100, 100), 1, 200, 200, data.keys
        self.assertEqual(["87"], [v.sid for v in data.visible(*args)])
        self.assertEqual(["89"], [v.sid for v in data.visible(*args, skip={"87"})])

    def test_plate_resolution(self):
        expected = {"boss": "UI/Icon/MapNode/tex_icon_mapnode_boss_02.png",
                    "transfer": "Assets/Arts/UI/Icon/MapNode/tex_areamap_bg_O03.png",
                    "wumi": None}
        for category, path in expected.items():
            point = next(p for p in self.data.points if p.category == category)
            self.assertEqual(point.plate_path, path)
            if path:
                self.assertIn(path, self.data.plate_assets)

    def test_icon_mapping(self):
        for path, expected in (
            ("UI/Icon/MapNode/tex_icon_mapnode_csd.png", "MapNode/mapnode_csd.webp"),
            ("UI/Atlas/MapNode/tex_icon_mapnode_box.png", "MapNode/mapnode_box.webp"),
            ("Assets/Arts/UI/Icon/MapNode/tex_areamap_bg_O03.png", "MapNode/areamap_bg_O03.webp"),
        ):
            self.assertEqual(icon_url(path), "https://lsxy.susudesu.com/assets/icon/" + expected)
            self.assertEqual(icon_file(path), MAP_FILE.parent / "icons" / expected)

