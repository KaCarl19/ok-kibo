"""分区轮廓从游戏自己的表里来（tools/build_regions）。前两条用现编的小表；后两条看随软件带的那一份。"""
import json
from pathlib import Path
import tempfile
import unittest

import cv2
from PIL import Image

from apmap.bsm import regions
from tools import build_regions as builder

ROOT = Path(__file__).resolve().parents[1]


def row(id, parent, scene=100, at="100|0|-40", line="0#0#0|10#0#0|10#0#20"):
    return {"id": id, "name": str(id), "sceneId": scene, "mainArea": parent, "areaPos": at, "vertices": line}


class BuildTests(unittest.TestCase):
    def build(self, *rows):
        with tempfile.TemporaryDirectory() as box:
            table = {"rows": rows, "texts": {"zh-CN": {str(one["id"]): f"名字{one['id']}" for one in rows}}, "source": "PC CN client, x (raw, hot 123)"}
            (Path(box) / "world_area.json").write_text(json.dumps(table), "utf-8")
            return builder.build(Path(box))

    def test_metres_become_map_pixels(self):
        text = self.build(row(100001, 100000), row(100000, 0), row(100012, 100001), row(101001, 101000, 101), row(200001, 200000, 200))
        maps = json.loads(text.partition("=")[2].rstrip(";"))
        self.assertEqual({"tc-100000": [100001], "tc-101000": [101001]}, {key: [one["id"] for one in rows] for key, rows in maps["maps"].items()}, "只要一张图下面那一层")
        self.assertEqual("123", maps["resourceVersion"])
        (name, line), = regions.decode_regions(text)["xysg"]
        self.assertEqual("名字100001", name)
        for (x, z), (px, py) in zip(((100, -40), (110, -40), (110, -20)), line.tolist(), strict=True):      # 图的正中是 (11, -44)，一边 2100 米
            self.assertAlmostEqual(4096 + (x - 11) * 8192 / 2100, px, 2)
            self.assertAlmostEqual(4096 - (z + 44) * 8192 / 2100, py, 2)

    def test_an_empty_table_writes_nothing(self):
        with self.assertRaises(ValueError):
            self.build(row(100000, 0))


class ShippedTests(unittest.TestCase):
    NAMES = {"xysg": ["倚风林地", "雾叶密林", "缘岩山地", "狼嚎平原", "迹影崖谷"], "fls": ["丰饶谷地", "融冬湖", "迷迹森林", "终战之痕"]}

    def test_nine_regions_and_nothing_of_the_website(self):
        text = regions.REGION_FILE.read_text("utf-8")
        shipped = regions.decode_regions(text)
        self.assertEqual(self.NAMES, {region: [name for name, _line in rows] for region, rows in shipped.items()})
        self.assertEqual(320, sum(len(line) for rows in shipped.values() for _name, line in rows))
        self.assertEqual({"id", "name", "outline"}, {key for rows in json.loads(text.partition("=")[2].rstrip(";"))["maps"].values() for one in rows for key in one}, "网站那份还带着探索度的点")
        self.assertEqual(self.NAMES, {key: [one.name for one in value.regions] for key, value in regions.load_regions().items() if value.regions})

    def test_a_known_place_is_in_its_region(self):
        """倚风林地的星脉节点在 (294.7, -348.0) 米。拿它核一遍换算，不然轮廓整个歪了也看不出来。"""
        point = 4096 + (294.7 - 11) * 8192 / 2100, 4096 - (-348. + 44) * 8192 / 2100
        inside = [name for name, line in regions.decode_regions(regions.REGION_FILE.read_text("utf-8"))["xysg"] if cv2.pointPolygonTest(line, point, False) >= 0]
        self.assertEqual(["倚风林地"], inside)

    def test_no_website_points_or_pins_are_shipped(self):
        """星原档案室整理的点位和它画的小图标是非商用许可，随包走有风险，不带。素素地图的游戏图标不动。"""
        poi = ROOT / "apmap" / "maps" / "poi"
        self.assertEqual(["region-exploration-data.js"], [path.name for path in poi.iterdir() if path.is_file()])
        self.assertEqual(["game"], [path.name for path in (poi / "icons").iterdir()])

    def test_old_window_icons_are_the_same_pictures(self):
        """老窗口的游戏图标是素素地图的 WebP 转存成的 PNG，README 写着画面没改。每一张都要在随包的素素图标里对得上，来路不明的不带。"""
        maps = ROOT / "apmap" / "maps"
        source = {path.stem: path for path in (maps / "susu" / "icons").rglob("*.webp")}
        icons = list((maps / "poi" / "icons" / "game").glob("*.png"))
        self.assertTrue(icons)
        for path in icons:
            with self.subTest(path.name), Image.open(path) as ours, Image.open(source[path.stem]) as theirs:
                self.assertEqual((theirs.size, theirs.convert("RGBA").tobytes()), (ours.size, ours.convert("RGBA").tobytes()))

    def test_everyone_is_credited(self):
        """以前带过的、现在还带着的，来源、许可、版本、改没改，四样写全。"""
        from src.ui.texts import t
        readme = (ROOT / "README.md").read_text("utf-8").partition("## 许可证")[2]
        for word in ("lsxy.susudesu.com", "promilia.wiki", "CC BY-NC 4.0", "creativecommons.org/licenses/by-nc/4.0", "3217420", "未修改", "没有为本软件背书"):
            self.assertIn(word, readme)
        for word in ("lsxy.susudesu.com", "CC BY-NC 4.0", "没改过"):
            self.assertIn(word, t("map.credit"))
        self.assertIn("promilia.wiki", t("map.thanks"))


if __name__ == "__main__":
    unittest.main()
