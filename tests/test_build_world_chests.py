"""每日宝箱以外的宝箱：从游戏的表里挑出来，和随包那一份对得上。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.kibo import world_chests
from tools import build_world_chests as builder

SHIPPED = json.loads(world_chests.SHIPPED.read_text(encoding="utf-8"))
NAMES = {"1": "木质宝箱", "2": "金质宝箱", "3": "宝箱怪-银", "4": "晶石", "5": "玩法", "6": "初见新芽山谷"}


def put(id, spawner, at="10|20|30", *, site=0, more="", need="", quest=0):
    return {"id": id, "spawnerId": spawner, "position": at, "expandId": site, "expandParams": more, "appearCond": need, "isstory": quest, "initStatus": 0}


class PickTests(unittest.TestCase):
    """小表：什么该收、什么不该收。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        chained = "eventGroup#event_7_8|switchTarget#graph_7_8:1"
        self.tables = {
            "world_spawner": [dict(id=50000, name=1, objectType=32), dict(id=50034, name=2, objectType=81), dict(id=50030, name=2, objectType=35),
                              dict(id=50022, name=3, objectType=52), dict(id=70, name=4, objectType=7), dict(id=90, name=5, objectType=101)],
            "playable": [dict(id=1, type=2, statusReward="1|2", objectAoiRanges="0#70#0#0#0|1#50030#40#1.04#0|2#50000#41#0#0"),
                         dict(id=2, type=7, statusReward="1", objectAoiRanges="0#50030#0#0#0"), dict(id=3, type=21, statusReward="1", objectAoiRanges=""),
                         dict(id=4, type=31, statusReward="1", objectAoiRanges=""), dict(id=5, type=9, statusReward="1", objectAoiRanges="")],
            "task": [dict(id=6, name=6)],
            "worldmap_100": [put(11, 50000), put(12, 50000, quest=1), put(13, 50022), put(20, 50034, more=chained), put(21, 70, "1|2|3", more=chained),
                             put(22, 70, "4|5|6", more=chained), put(23, 70, "7|8|9", more=chained), put(24, 70, more="event_70_80"),
                             put(31, 90, site=1, need="12045#6#3|2004#20"), put(32, 90, site=2), put(33, 90, site=3), put(34, 90, site=4), put(35, 90, site=5)],
            "worldmap_101": [], "worldmap_200": [put(9, 50030, need="2007#6")]}
        self.save()
        self.enterContext(patch.object(builder, "archive", lambda: {(100, 35): {3: (50030, [10., 20., 30.])}}))

    def save(self):
        folder = self.root / builder.TABLES
        folder.mkdir(parents=True, exist_ok=True)
        for name, rows in self.tables.items():
            columns = [{"name": key, "text": key == "name"} for key in (rows[0] if rows else ())]
            (folder / f"{name}.json").write_text(json.dumps({"rows": rows, "columns": columns, "texts": {"zh-CN": NAMES}}, ensure_ascii=False), encoding="utf-8")

    def test_only_chests_that_stay(self):
        """任务里的、宝箱怪、直接给奖励的不收。"""
        self.assertEqual([
            ["100:11", "木", 0, [], []],
            ["100:20", "金", 0, [], [[1, 1., 2., 3.], [1, 4., 5., 6.], [1, 7., 8., 9.]]],
            ["100:31", "木金", 0, ["做到任务「初见新芽山谷」", "星识等级到 20 级"], [[4, 50., 21., 30.]]],
            ["100:34", "", 0, [], []],
            ["100:35", "金", 0, [], []],
            ["200:9", "金", 0, ["做完任务「初见新芽山谷」"], []]], builder.rows(self.root))

    def test_a_condition_it_does_not_know_is_an_error(self):
        self.tables["worldmap_100"][0]["appearCond"] = "999#1"
        self.save()
        with self.assertRaises(KeyError):
            builder.rows(self.root)

    def test_one_gone_and_nothing_is_written(self):
        """少了一处，标过它的人就丢了。先停下来问，改了号的写进 was 才接着做。"""
        out = self.root / "out.json"
        ids = {row[0]: "木质宝箱" for row in builder.rows(self.root)}
        self.enterContext(patch.object(builder.susu, "load", lambda: type("Points", (), {"points": [
            type("Point", (), {"sid": f"chest.{id.split(':')[1]}~{id.split(':')[0]}", "sub": sub}) for id, sub in ids.items()]})))
        self.assertEqual("", builder.build(self.root, out))
        first = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual((1, {}, 6), (first["schema"], first["was"], len(first["places"])))
        self.tables["worldmap_100"][0]["id"] = 19                    # 11 改叫 19
        self.save()
        ids["100:19"] = ids.pop("100:11")
        before = out.read_bytes()
        self.assertIn("100:11", builder.build(self.root, out))
        self.assertEqual(before, out.read_bytes())
        out.write_text(json.dumps(first | {"was": {"100:11": "100:19"}}), encoding="utf-8")
        self.assertEqual("", builder.build(self.root, out))
        again = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual({"100:11": "100:19"}, again["was"])
        self.assertIn("100:19", [row[0] for row in again["places"]])
        del ids["100:19"]
        self.assertIn("地图点位里没有", builder.build(self.root, out))


class ShippedTests(unittest.TestCase):
    def test_small_and_only_what_the_map_does_not_have(self):
        self.assertEqual({"schema", "data", "was", "places"}, set(SHIPPED))
        self.assertLess(world_chests.SHIPPED.stat().st_size, 20_000)

    @unittest.skipUnless((builder.HARVEST / builder.TABLES).is_dir() and all((builder.ROOT / "apmap/maps/poi" / name).is_file() for name in builder.poi.FILES.values()),
                         "这台电脑上没有解包的表，或者没有那份点位（1.1.2 起不随包）")
    def test_same_as_the_tables(self):
        self.assertEqual(SHIPPED["places"], builder.rows(builder.HARVEST))


if __name__ == "__main__":
    unittest.main()
