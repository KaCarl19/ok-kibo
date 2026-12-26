"""每天轮换的宝箱在哪：从游戏的表里挑出来，和随包那一份、本机的地形对得上。"""
from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.kibo import chest_book, game_data, no_go
from tools import build_chests as builder

SHIPPED = json.loads(chest_book.SHIPPED.read_text(encoding="utf-8"))


def row(id, group, scene, *actions, at="1.5|20.25|-3"):
    return {"id": id, "groupId": group, "sceneId": scene, "position": at, "worldDiffRule": "|".join(f"{k}#{one}" for k, one in enumerate(actions, 1))}


class PickTests(unittest.TestCase):
    """小表：什么该收、什么不该收。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tables = {
            "world_reborn_group": [dict(id=id, rebornCycle=cycle, rebornQuantity=n) for id, cycle, n in
                                   ((1, "2|4", 4), (2, "2|4", 1), (3, "2|4", 1), (4, "3|3|4", 20), (5, "2|4", 3), (6, "2|4", 2))],
            "world_reborn_pos": [row(101, 1, 100, 11), row(102, 1, 100, 12), row(103, 1, 100, 11, 12), row(201, 2, 200, 11), row(301, 3, 101, 13),
                                 row(401, 4, 100, 14), row(501, 5, 100, 15), row(901, 99, 101, 11)],
            "world_reborn_action": [dict(id=11, actionList="1000#50"), dict(id=12, actionList="800#50|200#60#3861"), dict(id=13, actionList="1000#60#3860"),
                                    dict(id=14, actionList="1000#70"), dict(id=15, actionList="500#50|500#70")],
            "world_spawner": [dict(id=50, objectType=33), dict(id=60, objectType=52), dict(id=70, objectType=7)]}
        folder = self.root / builder.TABLES
        folder.mkdir(parents=True)
        for name, rows in tables.items():
            (folder / f"{name}.json").write_text(json.dumps({"rows": rows}), encoding="utf-8")

    def test_only_daily_chests_on_the_two_maps(self):
        """别的图、一周一换的、采集物、组表里没有的，一样都不收。"""
        found = builder.chests(self.root)
        self.assertEqual({"xysg": {1: 4}, "fls": {3: 1}}, {region: one["groups"] for region, one in found.items()})
        self.assertEqual([(101, 1), (102, 2), (103, 2)], [(spot[0], spot[5]) for spot in found["xysg"]["spots"]], "哪一档有宝箱怪，就当可能是")
        self.assertEqual([[301, 3, 1.5, 20.25, -3., 3]], found["fls"]["spots"])


class ShippedTests(unittest.TestCase):
    """随包那一份。"""

    def test_every_daily_chest_and_nothing_else(self):
        kinds = {region: Counter(spot[5] for spot in SHIPPED[region]["spots"]) for region in ("xysg", "fls")}
        self.assertEqual([46, 48], [kind[1] + kind[2] for kind in kinds.values()])
        self.assertEqual([1, 1], [kind[3] for kind in kinds.values()])
        self.assertEqual(16, sum(kind[1] for kind in kinds.values()), "稳是宝箱的")
        groups = {region: SHIPPED[region]["groups"] for region in kinds}
        self.assertEqual({"xysg": {"1007": 4, "1008": 4, "1009": 4, "1010": 4, "1011": 4, "30011": 1},
                          "fls": {"1020": 8, "1021": 8, "1022": 7, "1023": 7, "30021": 1}}, groups)
        for region in kinds:
            self.assertEqual({int(group) for group in groups[region]}, {spot[1] for spot in SHIPPED[region]["spots"]})

    def test_only_numbers_and_places(self):
        """不收掉落、不收名字。"""
        self.assertEqual({"schema", "data", "xysg", "fls"}, set(SHIPPED))
        whys = {spot[6] for region in ("xysg", "fls") for spot in SHIPPED[region]["spots"]}
        self.assertEqual({"", "在禁飞区里", "在首领的领地里", "在山洞里，从旁边也飞不进去", "头顶有东西盖着，从旁边也飞不进去", "旁边没有落脚的地方", "像是裹在石头里，要先看过画面"}, whys)
        self.assertLess(chest_book.SHIPPED.stat().st_size, 12_000)

    @unittest.skipUnless((builder.HARVEST / builder.TABLES).is_dir(), "这台电脑上没有解包的表")
    def test_same_as_the_tables(self):
        found = builder.chests(builder.HARVEST)
        for region in ("xysg", "fls"):
            self.assertEqual([spot[:6] for spot in SHIPPED[region]["spots"]], found[region]["spots"])


@unittest.skipUnless(game_data.packages(game_data.ROOT), "本机没有数据包")          # 只看展开好的。不写在哪找，会把随软件带的包展开到项目自己的 user_data 里
class TerrainTests(unittest.TestCase):
    """和本机的地形、碰撞体对。"""

    @classmethod
    def setUpClass(cls):
        cls.data = {region: game_data.load(region, game_data.ROOT) for region in ("xysg", "fls")}

    def test_the_same_place_on_the_map(self):
        for region, data in self.data.items():
            for spot in chest_book.spots(region):
                x, y = data.pixel(*next((row[2], row[4]) for row in SHIPPED[region]["spots"] if row[0] == spot.id))
                self.assertLess(max(abs(x - spot.x), abs(y - spot.y)), .1, spot.id)

    def test_reasons_and_ways_out_are_what_the_terrain_says(self):
        with patch.object(no_go, "CONFIG", no_go.BUNDLED):
            for region, data in self.data.items():
                if data.version != SHIPPED["data"]:
                    self.skipTest("本机的地形不是随包这份算的时候那一版")
                rows = SHIPPED[region]["spots"]
                self.assertEqual(rows, builder.judge(region, data, [spot[:6] for spot in rows]))

    def test_the_list_of_ones_to_look_at_is_still_true(self):
        from src.kibo import chest_pick
        reasons = {row[0]: row[6] for region in self.data for row in SHIPPED[region]["spots"]}         # 从旁边进得去的，spots 里不写缘故了
        wrapped = {spot.id for region, data in self.data.items() for spot in chest_book.spots(region)
                   if reasons[spot.id] in ("", chest_pick.WRAPPED, chest_pick.NO_FOOT) and chest_pick.wrapped(builder.ground(data), spot)}
        self.assertEqual({100703, 100704, 100804, 100902, 100908, 101004}, wrapped)
        self.assertEqual(wrapped, {*builder.LOOK_FIRST, *builder.OPEN})

    def test_a_chest_high_on_a_rock(self):
        """101003 站在比大片地面高二十多米的石头上：只问地面会说没处落脚。"""
        from src.kibo import chest_pick
        spot = next(spot for spot in chest_book.spots("xysg") if spot.id == 101003)
        ground = builder.ground(self.data["xysg"])
        self.assertLess(ground.surface(spot.x, spot.y), spot.height - 20)
        self.assertAlmostEqual(spot.height, chest_pick.tread(ground, *ground.data.world(spot.x, spot.y), spot.height + 4), delta=.5)
        self.assertEqual(8, len(chest_pick.beside(ground, spot, (), ())))


if __name__ == "__main__":
    unittest.main()
