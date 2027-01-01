"""飞过时认出哪些蛋巢有蛋：米数对得上哪个巢就是哪个，靠近看过又没有才说没有，每 3 天凌晨四点重来。"""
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

    def test_a_run_across_the_change_is_judged_by_what_it_saw_after(self):
        """3 点 40 分开跑，路过时 1 号有蛋；4 点换了一批，4 点 20 分又从旁边过，没有。以前照「认出过图标」算有，害「去捡蛋」白飞一趟。固定的不换，照旧。"""
        run = self.fly("20261231_034000", 1, 3)
        with open(run / "log.jsonl", "a", encoding="utf-8") as stream:
            for x in range(60, 141, 5):
                stream.write(json.dumps({"t": 2400. + x * .1, "type": "flight", "region": "xysg", "located_fix": True, "x": x, "y": 100., "exact_z": 80.}) + "\n")
        eggs.update(run)
        self.assertEqual({1: eggs.NONE, 2: eggs.UNKNOWN, 3: eggs.HAS, 4: eggs.UNKNOWN}, self.states("2026-12-31 04:30"), "3 号是固定的，不换")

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

    def test_everything_random_starts_over_every_third_day_at_four(self):
        """随机蛋巢 12-22、12-25、12-28 凌晨 4 点换，星期三不换；固定的那几个捡了以后隔 70 小时又有。"""
        eggs.update(self.fly("20261222_160000", 1, 2, 3))
        self.assertEqual([eggs.HAS] * 2, [self.states(when)[1] for when in ("2026-12-23 04:00", "2026-12-25 03:59")])
        self.assertEqual({1: eggs.UNKNOWN, 2: eggs.UNKNOWN, 3: eggs.HAS}, {i: s for i, s in self.states("2026-12-25 04:00").items() if i < 4})
        eggs.picked("xysg", 3, at("2026-12-23 05:00"))
        self.assertEqual(eggs.TAKEN, self.states("2026-12-26 02:00")[3])
        self.assertNotIn(3, [nest.id for nest in eggs.todo("xysg", at("2026-12-26 02:00"))])
        due = {nest.id: nest for nest in eggs.known("xysg", at("2026-12-26 03:00"))}[3]
        self.assertEqual((eggs.DUE, at("2026-12-26 03:00")), (due.state, due.at))
        self.assertIn(3, [nest.id for nest in eggs.todo("xysg", at("2026-12-26 03:00"))], "满了就直接去捡，不用先飞过看见")
        for day, begun in ((21, 19), (22, 22), (24, 22), (25, 25), (30, 28), (31, 31)):
            self.assertEqual(at(f"2026-12-{begun} 04:00"), eggs.round_of(at(f"2026-12-{day} 04:00")))
        self.assertEqual("1 月 3 日凌晨 4 点", eggs.next_day(at("2026-12-31 04:00")))

    def test_an_empty_fixed_one_counts_from_the_first_time_it_was_empty(self):
        """捡走以后又飞过看见是空的，还是上回那一次，不能重新数 70 小时；随机的照旧记最新的。"""
        eggs.picked("xysg", 3, at("2026-12-28 05:00"))
        eggs.gone("xysg", 3, at("2026-12-29 05:00"))
        eggs.picked("xysg", 1, at("2026-12-28 05:00"))
        eggs.gone("xysg", 1, at("2026-12-29 05:00"))
        nests = {nest.id: nest for nest in eggs.known("xysg", at("2026-12-29 06:00"))}
        self.assertEqual((eggs.TAKEN, at("2026-12-28 05:00")), (nests[3].state, nests[3].at))
        self.assertEqual((eggs.NONE, at("2026-12-29 05:00")), (nests[1].state, nests[1].at))
        self.assertEqual((at("2026-12-31 03:00"), at("2026-12-31 04:00")), tuple(eggs.next_at(nests[i], at("2026-12-29 06:00")) for i in (3, 1)))
        self.assertIsNone(eggs.next_at(eggs.Nest(9, "固定蛋点", 0., 0., 0.)))
        eggs.gone("xysg", 3, at("2026-12-31 05:00"))                         # 满了去看，还是没有：从这一回重新数
        self.assertEqual(eggs.NONE, {nest.id: nest for nest in eggs.known("xysg", at("2026-12-31 06:00"))}[3].state)

    def test_what_changes_by_itself(self):
        """界面攒着的几时要重新问：换了一批、哪一处等满了。"""
        eggs.picked("xysg", 3, at("2026-12-28 05:00"))
        before, full, new = (eggs.turns(at(when)) for when in ("2026-12-31 02:59", "2026-12-31 03:00", "2026-12-31 04:00"))
        self.assertEqual(3, len({before, full, new}))
        self.assertEqual(before, eggs.turns(at("2026-12-28 06:00")))
        eggs.FILE.unlink()
        self.assertEqual((at("2026-12-28 04:00"), 0), eggs.turns(at("2026-12-29 04:00")))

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

    def test_two_writers_keep_both_updates(self):
        """第一份读完旧账后慢了一步，不能把另一份刚记下的抹掉。"""
        from threading import Event
        from concurrent.futures import ThreadPoolExecutor

        first, second = Event(), Event()
        load = eggs._load

        def slow(*args, **kwargs):
            rows = load(*args, **kwargs)
            if not first.is_set():
                first.set()
                second.wait(.2)
            return rows

        def pick():
            self.assertTrue(first.wait(2))
            eggs.picked("fls", 2)
            second.set()

        with patch.object(eggs, "_load", slow), ThreadPoolExecutor(1) as pool:
            later = pool.submit(pick)
            eggs.picked("xysg", 1)
            later.result(timeout=2)
        self.assertEqual({"fls", "xysg"}, set(eggs._load()))

    def test_a_broken_book_is_set_aside_and_picking_goes_on(self):
        """蓝屏、断电留下一份全是零的，以后还得接着记。坏的改名留着。"""
        for k, bad in enumerate((bytes(40), b"{\xe5", b"[]", b'{"xysg": []}', b'{"xysg": {"2": null}}')):
            with self.subTest(bad), patch.object(eggs, "now", lambda k=k: at("2026-12-22 20:00") + timedelta(seconds=k)):
                eggs.FILE.write_bytes(bad)
                with self.assertLogs(eggs.logger, "WARNING"):
                    eggs.picked("xysg", 1)
                self.assertEqual({"xysg"}, set(eggs._load()))
                self.assertEqual(eggs.TAKEN, self.states("2026-12-22 20:01")[1])
                self.assertIn(bad, [path.read_bytes() for path in self.folder.glob("eggs.bad_*.json")])

    def test_someone_reading_the_book_only_delays_the_save(self):
        """每日那页自己读这份账，不排队。Windows 上正开着的文件换不掉，等它看完再换。"""
        from threading import Timer
        eggs.picked("xysg", 1)
        reading = eggs.FILE.open("rb")
        self.addCleanup(reading.close)
        Timer(.05, reading.close).start()
        eggs.picked("xysg", 2)
        self.assertEqual({"1", "2"}, set(eggs._load()["xysg"]))

    def test_unreadable_book_is_not_overwritten(self):
        eggs.picked("xysg", 1)
        old = eggs.FILE.read_bytes()
        with patch.object(Path, "read_text", side_effect=PermissionError), self.assertRaises(PermissionError):
            eggs.picked("xysg", 2)
        self.assertEqual(old, eggs.FILE.read_bytes())

    def test_failed_replace_keeps_the_book_and_cleans_the_draft(self):
        eggs.picked("xysg", 1)
        old = eggs.FILE.read_bytes()
        with patch("os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            eggs.picked("xysg", 2)
        self.assertEqual(old, eggs.FILE.read_bytes())
        self.assertEqual([eggs.FILE], list(self.folder.iterdir()))

    def test_long_run_reads_one_line_at_a_time_and_ignores_an_unfinished_pick(self):
        folder = self.fly("20261231_230000", 1)
        path = folder / "log.jsonl"
        tail = b'{"t": 123, "egg_done": 1}'
        with path.open("ab") as stream:
            stream.write(tail)
        with patch.object(Path, "read_bytes", side_effect=AssertionError("不把整份记录搬进内存")):
            eggs.update(folder)
        self.assertEqual(eggs.HAS, self.states("2027-01-01 00:01")[1])
        eggs.FILE.unlink()
        with path.open("ab") as stream:
            stream.write(b"\r\n")
        eggs.update(folder)
        self.assertNotIn("1", eggs._load()["xysg"])

    def test_bad_complete_observation_does_not_save_part_of_the_run(self):
        folder = self.fly("20261231_230000", 1)
        with (folder / "log.jsonl").open("ab") as stream:
            stream.write(b'{"exact_z": broken}\n')
        self.assertEqual({}, eggs.update(folder))
        self.assertFalse(eggs.FILE.exists())


if __name__ == "__main__":
    unittest.main()
