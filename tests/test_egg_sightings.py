"""飞过时认出哪些蛋巢有蛋：米数对得上哪个巢就是哪个，靠近看过又没有才说没有，每周三凌晨四点重来。"""
import json
import math
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.kibo import egg_sightings as eggs
from src.kibo.records import BEIJING

# 一像素一米的地图：像素 (x, y) 就是世界 (x, 0, -y)
DATA = SimpleNamespace(region="xysg", version="1", world=lambda px, py: (px, -py), pixel=lambda x, z: (x, -z), scale=1.)
NESTS = [{"id": 1, "name": "随机蛋巢", "x": 100., "y": 50., "z": -100.}, {"id": 2, "name": "随机蛋巢", "x": 400., "y": 60., "z": -100.},
         {"id": 3, "name": "固定蛋点", "x": 700., "y": 50., "z": -100.}, {"id": 4, "name": "随机蛋巢", "x": 2000., "y": 50., "z": -100.}]


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=BEIJING)


class SightingsTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(eggs, "FILE", self.folder / "eggs.json"))
        self.enterContext(patch.object(eggs, "_map", lambda region: (DATA, NESTS) if region == "xysg" else None))

    def fly(self, name, *with_egg, region="xysg", start=0, stop=800):
        """沿 y=100、离地 80 米从左飞到右，每 5 米看一眼；有蛋的巢在 100 米内就读得到米数（去尾）。"""
        run = self.folder / name
        run.mkdir()
        with open(run / "log.jsonl", "w", encoding="utf-8") as stream:
            for k, x in enumerate(range(start, stop, 5)):
                far = {n["id"]: math.dist((x, 80., -100.), (n["x"], n["y"], n["z"])) for n in NESTS}
                read = [int(d) for i, d in far.items() if i in with_egg and d < 100]
                stream.write(json.dumps({"t": k * .5, "type": "flight", "region": region, "located_fix": True, "x": x, "y": 100., "exact_z": 80.}) + "\n")
                if read:
                    stream.write(json.dumps({"t": k * .5, "type": "flight", "nest": {"eggs": read}, "nest_at": [x, 100.], "nest_guess": [80., 1.]}) + "\n")
        return run

    def states(self, when, region="xysg"):
        return {nest.id: nest.state for nest in eggs.known(region, at(when))}

    def test_nests_with_an_egg_are_told_from_empty_ones(self):
        self.assertEqual({"xysg": (2, 1)}, eggs.update(self.fly("20261222_160000", 1, 3)))
        self.assertEqual({1: eggs.HAS, 2: eggs.NONE, 3: eggs.HAS, 4: eggs.UNKNOWN}, self.states("2026-12-22 20:00"))
        todo = eggs.todo("xysg", at("2026-12-22 20:00"))
        self.assertEqual([(1, 100., 100., 50.), (3, 700., 100., 50.)], [(n.id, n.x, n.y, n.height) for n in todo])

    def test_nests_out_of_reach_are_known_but_not_left(self):
        """地形挡着的照随包的表；首领旁边的照这台电脑学到的圈现比；地形换了版、表没跟上的，当都去得了。"""
        table = {"data": "1", "xysg": {"shut": {"1": "头顶有东西盖着，从旁边也飞不进去"}, "bosses": {"2": [[400, 160, 60.]], "3": [[700, 200, 100.]], "1": [[90, 100, 10.]]}}}
        self.enterContext(patch.object(eggs, "_shipped", lambda: table))
        self.enterContext(patch.object(eggs, "TERRITORY", self.folder / "boss_territory.json"))
        eggs.update(self.fly("20261222_160000", 1, 2, 3))
        when = at("2026-12-22 20:00")
        self.assertEqual(({1: "在首领的领地里", 2: "在首领的领地里", 3: ""}, [3]),
                         ({nest.id: nest.shut for nest in eggs.there("xysg", when)}, [nest.id for nest in eggs.todo("xysg", when)]))
        eggs.boss_territory.record(eggs.TERRITORY, "xysg", (700, 200), 90.)          # 学到更大的圈
        self.assertEqual([], eggs.todo("xysg", when))
        self.assertEqual(3, len(eggs.there("xysg", when)))
        with patch.object(eggs.no_go, "zones", return_value=[SimpleNamespace(contains=lambda at: at == (100., 100.))]):
            self.assertEqual("在禁飞区里", eggs.there("xysg", when)[0].shut, "几样都占的，和 egg_pick.closed 说得一样")
        table["data"] = "2"
        self.assertEqual([1, 2, 3], [nest.id for nest in eggs.todo("xysg", when)])

    def test_one_with_a_way_in_from_the_side_is_left_to_do(self):
        """从上面下不去、从旁边进得去的：算还剩，带着从哪面进；在首领圈里的照样不去。"""
        side = eggs.side_way.Side(20., 20., 0., 0., 0., 2.)
        table = {"data": "1", "xysg": {"shut": {"1": "头顶有东西盖着，从旁边也飞不进去", "2": "头顶有东西盖着，从旁边也飞不进去"}, "bosses": {"2": [[400, 160, 60.]]}}}
        self.enterContext(patch.object(eggs, "_shipped", lambda: table))
        self.enterContext(patch.object(eggs, "TERRITORY", self.folder / "boss_territory.json"))
        self.enterContext(patch.object(eggs.side_way, "sides", lambda region, version: {1: side, 2: side} if (region, version) == ("xysg", "1") else {}))
        eggs.update(self.fly("20261222_160000", 1, 2))
        when = at("2026-12-22 20:00")
        self.assertEqual([(1, side)], [(nest.id, nest.side) for nest in eggs.todo("xysg", when)])
        self.assertEqual("在首领的领地里", eggs.there("xysg", when)[1].shut)
        table["xysg"]["bosses"]["1"] = [[100, 5, 95.]]                  # 巢离首领 95 米，起点只有 76 米
        self.assertEqual([1], [nest.id for nest in eggs.todo("xysg", when)])
        eggs.boss_territory.record(eggs.TERRITORY, "xysg", (100, 5), 65.)
        self.assertEqual("在首领的领地里", eggs.there("xysg", when)[0].shut, "巢在圈外，飞进去的那条线在圈里")
        with patch.object(eggs.no_go, "zones", return_value=[SimpleNamespace(contains=lambda at: 80. < at[1] < 90.)]):
            self.assertEqual("在禁飞区里", eggs.there("xysg", when)[0].shut)

    def test_the_shipped_table_goes_with_the_shipped_terrain(self):
        """换了数据包没重做这张表，就又会一直叫人「接着做」。"""
        pack, = (eggs.ROOT / "assets" / "game_data").glob("ok-kibo-data-*.zip")
        table = eggs._shipped()
        self.assertEqual(pack.stem.rpartition("-")[2], table["data"], "重跑 tools/build_nest_shut.py")
        with patch.object(eggs, "TERRITORY", self.folder / "none.json"):
            shut = {region: eggs._shut(region, SimpleNamespace(version=table["data"], scale=1., pixel=None), []) for region in ("xysg", "fls")}
        nine = {"fls": (150218, 150226), "xysg": (150101, 150145, 2100026)}         # 玩家 2026-12-26 的日志里那九个，除了禁飞区那一个：那要真的地形才算得出；150211、150234、150149 后来从旁边进得去了
        self.assertEqual([], [nest for region, some in {"fls": (150211, 150234), "xysg": (150149,)}.items() for nest in some if nest in shut[region]])
        self.assertEqual([], [nest for region, some in nine.items() for nest in some if nest not in shut[region]])

    def test_a_map_nothing_was_ever_seen_on_does_not_need_the_terrain(self):
        """新电脑第一次打开，画大地图时就会来问。为它去读地形，要等数据包展开完，窗口才出得来。"""
        with patch.object(eggs, "_map", side_effect=AssertionError("不该去读地形")):
            self.assertEqual([[], [], []], [eggs.todo(region) for region in (None, "xysg", "fls")])
        eggs.update(self.fly("20261222_160000", 1))
        self.assertEqual([], eggs.todo("fls"), "别的图记过，这张没有")
        self.assertEqual([1], [nest.id for nest in eggs.todo("xysg", at("2026-12-22 20:00"))])

    def test_the_latest_look_wins_and_a_picked_egg_is_gone(self):
        eggs.update(self.fly("20261222_160000", 1, 2))
        eggs.update(self.fly("20261222_180000", 2))                    # 后来再飞过，1 号没有了：用户自己捡走了
        self.assertEqual({1: eggs.NONE, 2: eggs.HAS}, {i: s for i, s in self.states("2026-12-22 20:00").items() if i < 3})
        eggs.update(self.fly("20261222_170000", 1))                    # 补算更早的一趟，不能把新的盖掉
        self.assertEqual({1: eggs.NONE, 2: eggs.HAS}, {i: s for i, s in self.states("2026-12-22 20:00").items() if i < 3})
        eggs.picked("xysg", 2, at("2026-12-22 19:00"))
        self.assertEqual(eggs.TAKEN, self.states("2026-12-22 20:00")[2])
        self.assertEqual([], [n.id for n in eggs.todo("xysg", at("2026-12-22 20:00"))])

    def test_the_run_that_picked_an_egg_does_not_put_it_back(self):
        """捡之前一路都看得见它，捡完飞走时也还在旁边：这趟自己捡的，不再拿这趟看到的说它有。"""
        run = self.fly("20261222_160000", 1, 2)
        with open(run / "log.jsonl", "a", encoding="utf-8") as stream:
            stream.write(json.dumps({"t": 60., "type": "flight", "egg_done": 1}) + "\n")
        eggs.picked("xysg", 1, at("2026-12-22 16:01"))
        self.assertEqual({"xysg": (1, 1)}, eggs.update(run))                 # 3 号飞过没有蛋
        self.assertEqual({1: eggs.TAKEN, 2: eggs.HAS}, {i: s for i, s in self.states("2026-12-22 20:00").items() if i < 3})
        eggs.gone("xysg", 2, at("2026-12-22 19:00"))                   # 走到跟前看过，没有
        self.assertEqual(eggs.NONE, self.states("2026-12-22 20:00")[2])

    def test_everything_random_starts_over_on_wednesday_at_four(self):
        """2026-12-23 是星期三。随机蛋巢每周那时候换一批；固定的那几个捡了以后隔 70 小时才再有。"""
        eggs.update(self.fly("20261222_160000", 1, 2, 3))
        self.assertEqual(eggs.HAS, self.states("2026-12-23 03:59")[1])
        self.assertEqual({1: eggs.UNKNOWN, 2: eggs.UNKNOWN, 3: eggs.HAS}, {i: s for i, s in self.states("2026-12-23 04:00").items() if i < 4})
        eggs.picked("xysg", 3, at("2026-12-23 05:00"))
        self.assertEqual(eggs.TAKEN, self.states("2026-12-26 02:00")[3])
        self.assertEqual(eggs.UNKNOWN, self.states("2026-12-26 03:30")[3])

    def test_a_short_glimpse_is_not_proof_of_an_empty_nest(self):
        eggs.update(self.fly("20261222_160000", start=0, stop=60))     # 只在 1 号边上掠过几拍
        self.assertEqual(eggs.UNKNOWN, self.states("2026-12-22 20:00")[1])

    def test_an_icon_seen_on_the_way_means_there_is_an_egg(self):
        """捡蛋时到了上面却看不到图标，要问一声刚才飞过来看见过没有。和跑完算账同一套判法，不写盘。"""
        far = lambda nest, x: math.dist((x, 80., -100.), (nest["x"], nest["y"], nest["z"]))
        looks = lambda nest: [(k * .5, x, 100., 80., [int(far(nest, x))]) for k, x in enumerate(range(20, 80, 10))]
        first, second = NESTS[0], NESTS[1]
        self.assertTrue(eggs.glimpsed("xysg", first["id"], looks(first)))
        self.assertFalse(eggs.glimpsed("xysg", second["id"], looks(first)))              # 看见的是旁边那个巢的
        self.assertFalse(eggs.glimpsed("xysg", first["id"], looks(first)[:2]))           # 就两眼，说不准
        self.assertFalse(eggs.glimpsed("xysg", first["id"], []))
        self.assertFalse(eggs.glimpsed("fls", first["id"], looks(first)))                # 这张图没有本机资料
        self.assertFalse(eggs.FILE.exists())

    def test_nothing_to_go_by_changes_nothing(self):
        (self.folder / "20261222_150000").mkdir()
        self.assertEqual({}, eggs.update(self.folder / "20261222_150000"))              # 没有记录
        self.assertEqual({}, eggs.update(self.fly("20261222_160000", 1, region="fls")))  # 这张图没有本机资料
        self.assertEqual([], eggs.known("fls", at("2026-12-22 20:00")))
        eggs.FILE.write_text("{坏的", encoding="utf-8")
        self.assertEqual(eggs.UNKNOWN, self.states("2026-12-22 20:00")[1])


if __name__ == "__main__":
    unittest.main()
