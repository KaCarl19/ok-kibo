"""奇波资料的读取层（petbox.data）和整理工具（tools/build_petbox_data.py）：都用编的小样本，不碰真资料。"""
import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from src.kibo.petbox import data
from tools import build_petbox_data as build

try:
    from .test_petbox_kit import VERSION, facts, raw
except ImportError:
    from test_petbox_kit import VERSION, facts, raw


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def put(self, path, value):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path


class ReadingTests(Folder):
    def test_species_names_and_labels(self):
        book = facts()
        one = book.species(12)
        self.assertEqual(("石二", 5, 2, 13), (one.name, one.line, one.stage, one.next))
        self.assertEqual(((1, 30, 50),), one.labour)
        self.assertIn(71, one.good)
        self.assertEqual("搬石头", book.label("labour", 1))
        self.assertEqual("", book.label("labour", 99))
        self.assertEqual("", book.label("没有这一类", 1))
        self.assertEqual(30, book.per_box)
        self.assertIsNone(book.species(999))
        self.assertIsNone(book.species(None))

    def test_same_name_gives_every_species(self):
        """游戏里真有同名的不同物种：不替调用方挑一个。"""
        self.assertEqual((21, 22), facts().named("布团"))
        self.assertEqual((11,), facts().named(" 花石一 "))        # 特殊个体的叫法也认
        self.assertEqual((), facts().named("没有这种"))

    def test_grade_letters_become_comparable_scores(self):
        """同一个字母，阶别高的分数高；字母要换成最低分才能跨物种比。"""
        book = facts()
        low, high = book.species(100), book.species(103)
        self.assertLess(book.floor(low, 5), book.floor(high, 5))
        self.assertEqual(0, book.floor(low, 0))
        self.assertEqual(0, book.floor(data.Species(1, "表里没有的阶别", stage=9, rarity=9), 5))

    def test_growing_up_goes_one_way(self):
        book = facts()
        self.assertTrue(data.grows_into(book, 11, 11))
        self.assertTrue(data.grows_into(book, 11, 13))
        self.assertFalse(data.grows_into(book, 13, 11))
        self.assertFalse(data.grows_into(book, 11, 21))
        looped = data.Book(raw([{"id": 41, "name": "转圈甲", "next": 42}, {"id": 42, "name": "转圈乙", "next": 41}]))
        self.assertFalse(data.grows_into(looped, 41, 11))         # 资料写错了也不能死循环

    def test_what_can_be_caught_in_the_wild(self):
        """野外有石一，就养得出石二、石三；只在任务里露面的、做完任务就换掉的，都不算。没有资料库、坏了、是空的，就说不知道。"""
        folder = self.put(f"{VERSION}/petbox.json", raw()).parent
        self.assertEqual({None}, {one.wild for one in data.load(self.root).everyone()})
        (folder / data.LIBRARY).write_text("这不是资料库" * 200, encoding="utf-8")
        self.assertEqual({None}, {one.wild for one in data.load(self.root).everyone()})
        (folder / data.LIBRARY).unlink()
        with closing(sqlite3.connect(folder / data.LIBRARY)) as file, file:
            file.execute("CREATE TABLE habitat(pet INTEGER, phase INTEGER, hidden INTEGER)")
        self.assertIsNone(data.load(self.root).species(11).wild)
        with closing(sqlite3.connect(folder / data.LIBRARY)) as file, file:
            file.executemany("INSERT INTO habitat VALUES(?, ?, ?)", [(11, 0, 0), (21, 0, 1), (22, 1, 0), (100, 2, 0)])
        book = data.load(self.root)
        self.assertEqual({11: True, 12: True, 13: True, 21: False, 22: False, 100: True, 101: False}, {sid: book.species(sid).wild for sid in (11, 12, 13, 21, 22, 100, 101)})
        self.assertTrue(data.Book(raw(), [12]).species(13).wild)
        self.assertFalse(data.Book(raw(), [12]).species(11).wild)            # 只抓得到大的，小的还是要孵

    def test_no_data_says_so(self):
        """没有资料：什么都答不知道，不猜。"""
        nothing = data.load(self.root / "没有这个文件夹")
        self.assertIs(data.NOTHING, nothing)
        self.assertEqual("", nothing.version)
        self.assertIsNone(nothing.species(11))
        self.assertEqual((), nothing.everyone())
        self.assertEqual((), nothing.named("石一"))
        self.assertEqual(0, nothing.per_box)

    def test_newest_readable_version_wins(self):
        old, new = raw(), raw()
        new["version"] = "100000001"
        self.put(f"{VERSION}/petbox.json", old)
        self.put("100000001/petbox.json", new)
        self.put("_building/petbox.json", new)
        self.put("100000002/manifest.json", {})
        self.assertEqual("100000001", data.load(self.root).version)
        self.put("100000001/petbox.json", '{"schema": 1, "vers')     # 写了一半的文件
        self.assertEqual(VERSION, data.load(self.root).version)

    def test_unknown_format_is_not_guessed(self):
        for change in ({"schema": 99}, {"version": ""}, {"species": None}, {"species": [{"name": "没有编号"}]}, {"labels": []}):
            with self.subTest(change=change):
                self.put(f"{VERSION}/petbox.json", raw() | change)
                self.assertIs(data.NOTHING, data.load(self.root))


def harvest():
    """缩小版的解包产物：只留整理工具要用的那几列。"""
    def table(rows, texts=None):
        return {"rows": rows, "texts": {"zh-CN": texts or {}}}
    kibo = {"id": 11, "name": {"zh-CN": "石一"}, "name_color_variant_zh": "花石一", "name_starcolor_zh": None, "in_codex": True,
            "element": [1, 2], "rarity": 2, "stage": 1, "pet_group": 5, "evo_next": 12}
    grown = kibo | {"id": 12, "name": {"zh-CN": "石二"}, "name_color_variant_zh": None, "stage": 2, "evo_next": None}
    flags = {"is_release": True, "is_special": 0}
    pet = {"battleTag": "2001", "dnaRecommend": "71|72"}
    return {
        "capture/capture.json": {"resource_version": f"{VERSION} (编的)", "kibo_species": [kibo, grown]},
        "gapfill/tables/petbox/petbox.json": {
            "source": f"编的表（热更 {VERSION}）",
            "species_flags": {"rows": [{"id": 11} | flags, {"id": 12} | flags | {"is_special": 1}]},
            "grade_tiers": {"rows": [{"pet_rank": s, "pet_rare": 2, "score_range": [k * 100, k * 100 + 99]}
                                     for s in (1, 2) for k in range(9)]},
            "aptitude_tiers": {"rows": [{"filter_content": 20, "filter_name": "甲"}, {"filter_content": 20, "filter_name": "甲"},
                                        {"filter_content": 21, "filter_name": "乙"}]},
            "filter_types": {"2": {"options": [{"id": 1, "name": "沙"}, {"id": 2, "name": "雾"}]}},
            "battle_tags": [{"id": 1001, "type": 1, "title": "别的"}, {"id": 2001, "type": 2, "title": "打手"}],
            "hobbies": {"rows": [{"id": 1, "name_zh": "晒太阳"}]},
            "constants": {"PET_BOX_NUM": {"value": "20"}, "PET_BOX_LIMIT": {"value": "30"}}},
        "tables/local/tables/pet.json": table([{"id": 11} | pet, {"id": 12} | pet | {"battleTag": "", "dnaRecommend": ""}]),
        "tables/local/tables/pet_home_talent.json": table([{"id": 11, "laborType": "1|3", "laborScoreLimit": "20#40|5#9"}]),
        "tables/local/tables/pet_dna.json": table([{"id": 71, "name": "900"}, {"id": 72, "name": "901"}], {"900": "硬壳", "901": "快手"}),
        "tables/local/tables/home_talent.json": table([{"talentId": 601, "talentName": "700", "talentLevel": 1}], {"700": "力气大"}),
        "tables/local/tables/home_labor_type.json": table([{"id": 1, "name": "800"}, {"id": 3, "name": "801"}], {"800": "搬石头", "801": "看炉子"}),
    }


class BuildTests(Folder):
    def lay(self, files):
        for name, value in files.items():
            self.put(f"harvest/{name}", value)
        return self.root / "harvest", self.root / "out"

    def test_builds_a_file_the_reader_understands(self):
        source, out = self.lay(harvest())
        path = build.build(source, out, log=lambda *_: None)
        self.assertEqual(out / VERSION / "petbox.json", path)
        self.assertNotIn(b"\r\n", path.read_bytes())
        book = data.load(out)
        one, two = book.species(11), book.species(12)
        self.assertEqual((VERSION, 30), (book.version, book.per_box))
        self.assertEqual(("石一", 5, 1, 12, 1, 2001, True, False, True),
                         (one.name, one.line, one.stage, one.next, one.element, one.role, one.codex, one.unique, one.releasable))
        self.assertEqual((frozenset({71, 72}), ((1, 20, 40), (3, 5, 9))), (one.good, one.labour))
        self.assertEqual((0, True, frozenset(), ()), (two.role, two.unique, two.good, two.labour))
        self.assertEqual((11,), book.named("花石一"))
        self.assertEqual(["硬壳", "看炉子", "力气大 1 级", "雾", "打手", "乙", "晒太阳"],
                         [book.label(*key) for key in (("factor", 71), ("labour", 3), ("talent", 601), ("element", 2), ("role", 2001),
                                                       ("aptitude", 2), ("hobby", 1))])
        self.assertEqual(300, book.floor(one, 4))

    def test_never_touches_what_is_already_there(self):
        source, out = self.lay(harvest())
        other = self.put(f"out/{VERSION}/manifest.json", "别人的文件")
        path = build.build(source, out, log=lambda *_: None)
        before = path.read_bytes()
        with self.assertRaises(FileExistsError):
            build.build(source, out, log=lambda *_: None)
        self.assertEqual(before, path.read_bytes())
        build.build(source, out, replace=True, log=lambda *_: None)
        self.assertEqual("别人的文件", other.read_text(encoding="utf-8"))
        self.assertEqual({"manifest.json", "petbox.json"}, {p.name for p in other.parent.iterdir()})

    def test_mixed_versions_are_refused(self):
        files = copy.deepcopy(harvest())
        files["capture/capture.json"]["resource_version"] = "90000002"
        source, out = self.lay(files)
        with self.assertRaisesRegex(ValueError, "版本"):
            build.build(source, out, log=lambda *_: None)
        self.assertFalse(out.exists())


class RealDataTests(unittest.TestCase):
    """真资料只在有它的电脑上核对，没有就跳过。只看数目和合不合理，不把内容写进测试。"""

    def setUp(self):
        self.book = data.load()
        if not self.book.version:
            self.skipTest("本机没有奇波资料")

    def test_every_catchable_line_is_complete(self):
        everyone = self.book.everyone()
        self.assertGreater(len(everyone), 200)
        ids = {s.id for s in everyone}
        self.assertEqual([], [s.id for s in everyone if s.next and s.next not in ids])
        codex = [s for s in everyone if s.codex]
        self.assertGreater(len(codex), 150)
        self.assertEqual([], [s.id for s in codex if not s.name or not s.labour])
        labels = [self.book.label("labour", job) for s in codex for job, _, _ in s.labour]
        self.assertTrue(all(labels))
        self.assertTrue(all(0 < low <= high <= 100 for s in codex for _, low, high in s.labour))
        self.assertTrue(all(self.book.label("factor", f) for s in codex for f in s.good))
        self.assertEqual([], [s.id for s in everyone if s.name not in ("",) and s.id not in self.book.named(s.name)])


if __name__ == "__main__":
    unittest.main()
