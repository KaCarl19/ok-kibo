"""家园派驻：资料读取和现状填写。样本里的名字和数字都是编的，不是游戏数据。"""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from src.kibo.home import data as home_data
from src.kibo.home.data import HomeData, NoHomeData
from src.kibo.home.model import BadHome, read_home

ALL = [1, 2, 3]
RAW_DATA = {
    "kind": "home", "schema": 1, "version": "1",
    "sizes": {"1": "小个", "2": "中个", "3": "大个"},
    "labors": {"2": "木工", "3": "砍树", "4": "挖晶", "5": "种地", "6": "浇花", "9": "照看", "11": "打铁"},
    "curves": {
        "加工": {"buff": 0, "table": [90 * s for s in range(1, 101)]},
        "锻造": {"buff": 0, "table": [1000 + 50 * s for s in range(1, 101)]},
        "采集": {"buff": 0, "table": [50 * s for s in range(1, 101)]},
        "孵化": {"buff": 0, "table": [1500 + 50 * s for s in range(1, 101)]},
        "拾取": {"buff": 5, "table": [50 * s for s in range(1, 101)]},
        "播种": {"buff": 7, "table": [15 * s for s in range(1, 101)]},
        "浇水": {"buff": 6, "table": [30 * s for s in range(1, 101)]},
        "收获": {"buff": 8, "table": [15 * s for s in range(1, 101)]},
    },
    "levels": [[2, 2], [3, 2], [8, 4]],
    "tired_below": 20, "tired_keep": 5000, "shortest": 1, "recommend_max": 2,
    "quality": [[1, 25, 1], [26, 70, 2], [71, 100, 3]],
    "buildings": [
        {"id": 1, "name": "木工房", "kind": "加工", "line": 6, "group": 100, "type": 2, "limit": [[1, 1], [3, 1]],
         "posts": [{"role": "加工", "labors": [2], "sizes": [1, 2]}], "recipes": [1, 2]},
        {"id": 2, "name": "砍树点", "kind": "采集", "group": 200, "type": 24, "limit": [[1, 1]],
         "posts": [{"role": "采集", "labors": [3], "sizes": ALL}],
         "output": [{"item": "木头", "count": 4, "seconds": 100, "price": 2},
                    {"item": "树皮", "count": 1, "seconds": 200}]},
        {"id": 3, "name": "水晶台", "kind": "采集", "group": 201, "type": 24, "limit": [[1, 1]],
         "posts": [{"role": "采集", "labors": [4], "sizes": ALL}],
         "output": [{"item": "红水晶", "count": 1, "seconds": 300, "element": 1},
                    {"item": "蓝水晶", "count": 1, "seconds": 300, "element": 2}]},
        {"id": 4, "name": "菜园小屋", "kind": "耕作", "group": 300, "type": 16, "limit": [[1, 1]],
         "posts": [{"role": "播种", "labors": [5], "sizes": ALL}, {"role": "浇水", "labors": [6], "sizes": ALL},
                   {"role": "收获", "labors": [5], "sizes": ALL}]},
        {"id": 5, "name": "暖蛋窝", "kind": "孵化", "group": 400, "type": 12, "limit": [[1, 3]],
         "posts": [{"role": "孵化", "labors": [9], "sizes": [1]}]},
        {"id": 6, "name": "大草场", "kind": "牧场", "group": 500, "type": 53, "limit": [[1, 1]],
         "posts": [{"role": "拾取", "labors": [9], "sizes": ALL},
                   {"role": "放养", "labors": [], "sizes": ALL, "many": True}]},
        {"id": 7, "name": "铁匠棚", "kind": "装备", "line": 7, "group": 600, "type": 8, "limit": [[1, 1]],
         "posts": [{"role": "锻造", "labors": [11], "sizes": ALL}]},
    ],
    "recipes": {"1": {"name": "小板凳", "seconds": 3}, "2": {"name": "大柜子", "seconds": 60}},
    "species": [
        {"id": 1, "name": "毛团", "size": 1, "labors": {"2": [10, 60], "3": [10, 60]}, "recommended": True,
         "graze": [{"item": "绒毛", "count": 1, "seconds": 600, "price": 2}]},
        {"id": 2, "name": "石墩", "size": 3, "labors": {"3": [10, 60], "4": [10, 60]}, "recommended": False,
         "graze": [{"item": "石片", "count": 1, "seconds": 900, "price": 7}]},
        {"id": 3, "name": "水泡", "size": 2, "labors": {"5": [10, 60], "6": [10, 60]}, "recommended": True,
         "graze": [{"item": "水珠", "count": 1, "seconds": 600, "price": 2}]},
        {"id": 4, "name": "铁豆", "size": 1, "labors": {"11": [10, 60], "9": [10, 60]}, "recommended": True,
         "graze": [{"item": "铁屑", "count": 1, "seconds": 600}]},
    ],
    "bonuses": [
        {"id": 11, "from": "心得", "name": "快斧头", "effect": "用时", "buff": 1, "merge": 3, "value": 500,
         "roles": ["采集"], "on": [["group", 200]]},
        {"id": 12, "from": "心得", "name": "勤快手册", "effect": "用时", "buff": 1, "merge": 3, "value": 1000,
         "roles": ["采集"], "on": []},
        {"id": 13, "from": "心得", "name": "好刨子", "effect": "用时", "buff": 2, "merge": 3, "value": 2000,
         "roles": ["加工", "锻造"], "on": [["line", 6]]},
        {"id": 14, "from": "野外", "name": "风车", "effect": "用时", "buff": 2, "merge": 3, "value": 400,
         "roles": ["加工", "锻造"], "on": [["line", 6]]},
        {"id": 15, "from": "心得", "name": "多砍一点", "effect": "产物", "buff": 3, "merge": 8, "value": 0,
         "roles": ["采集"], "on": [["group", 200]], "output": {"item": "木头", "count": 1, "seconds": 480, "price": 2}},
        {"id": 16, "from": "心得", "name": "好牧草", "effect": "用时", "buff": 5, "merge": 3, "value": 1000,
         "roles": ["拾取"], "on": []},
        {"id": 17, "from": "心得", "name": "多一把", "effect": "多得", "buff": 4, "merge": 3, "value": 1000,
         "roles": ["加工"], "on": [["line", 6]]},
        {"id": 21, "from": "天赋", "name": "双份", "effect": "翻倍", "buff": 9, "merge": 3, "value": 1000,
         "roles": ["采集"], "on": [["group", 200]]},
        {"id": 22, "from": "天赋", "name": "红手", "effect": "翻倍", "buff": 9, "merge": 3, "value": 5000,
         "roles": ["采集"], "on": [["element", 1]]},
        {"id": 23, "from": "天赋", "name": "快手", "effect": "用时", "buff": 2, "merge": 3, "value": 1000,
         "roles": ["加工"], "on": [["line", 6]]},
    ],
}


def sample(**changes):
    raw = copy.deepcopy(RAW_DATA)
    raw.update(changes)
    return HomeData.from_dict(raw)


def small_home(**changes):
    raw = {
        "level": 3,
        "buildings": [{"name": "木工房", "pets": "a"}, {"name": "砍树点"}, {"name": "大草场", "pets": {"放养": ["d"]}}],
        "techs": ["快斧头"],
        "pets": [
            {"id": "a", "species": "毛团", "labors": {"木工": 20, "砍树": 50}},
            {"id": "b", "species": "毛团", "name": "小二", "labors": {"木工": 60, "砍树": 10}},
            {"id": "c", "species": 2, "labors": {"砍树": 30}},
            {"id": "d", "species": "石墩", "labors": {"砍树": 5}},
        ],
    }
    raw.update(changes)
    return raw


class DataTests(unittest.TestCase):
    def test_missing_data_says_so_plainly(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(NoHomeData) as caught:
                home_data.load(lambda: home_data.from_file(folder))
            self.assertIn("本机没有家园资料", str(caught.exception))

    def test_broken_or_foreign_file_counts_as_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            place = Path(folder) / "123"
            place.mkdir()
            for text in ("{", "[]", '{"kind": "home", "schema": 99}', '{"kind": "home", "schema": 1}'):
                (place / "home.json").write_text(text, encoding="utf-8")
                with self.subTest(text=text), self.assertRaises(NoHomeData):
                    home_data.load(lambda: home_data.from_file(folder))

    def test_newest_version_wins(self):
        with tempfile.TemporaryDirectory() as folder:
            for version in ("9", "10"):
                (Path(folder) / version).mkdir()
                (Path(folder) / version / "home.json").write_text(
                    json.dumps(dict(RAW_DATA, version=version), ensure_ascii=False), encoding="utf-8")
            (Path(folder) / "11").mkdir()    # 新版本还没有家园资料，用旧的
            self.assertEqual(home_data.load(lambda: home_data.from_file(folder)).version, "10")

    def test_any_source_that_returns_the_same_dict_works(self):
        """以后换成知识库，只要换一个返回同样字典的函数。"""
        self.assertEqual(home_data.load(lambda: copy.deepcopy(RAW_DATA)).labors[2], "木工")

    def test_real_data_shape(self):
        try:
            real = home_data.load()
        except NoHomeData as error:
            self.skipTest(str(error))
        self.assertTrue(real.buildings and real.species and real.recipes and real.bonuses)
        self.assertTrue(all(len(curve.table) == 100 for curve in real.curves.values()))
        self.assertTrue(all(0 <= v < 10000 for curve in real.curves.values() for v in curve.table))
        self.assertTrue(all(a <= b for curve in real.curves.values() for a, b in zip(curve.table, curve.table[1:])))
        for kind in real.buildings.values():
            for post in kind.posts:
                self.assertTrue(post.many or post.role in real.curves, (kind.name, post.role))
                self.assertTrue(set(post.sizes) <= set(real.sizes), kind.name)


class ReadHomeTests(unittest.TestCase):
    def setUp(self):
        self.data = sample()

    def problems(self, **changes):
        with self.assertRaises(BadHome) as caught:
            read_home(small_home(**changes), self.data)
        self.assertEqual(str(caught.exception), "\n".join(caught.exception.problems))
        return caught.exception.problems

    def test_reads_names_and_numbers(self):
        home = read_home(small_home(), self.data)
        self.assertEqual((home.level, home.workers), (3, 8))
        self.assertEqual([p.id for p in home.posts],
                         ["木工房", "砍树点", "大草场/拾取"] + [f"大草场/放养{i}" for i in range(1, 5)])
        self.assertEqual(home.now, {"木工房": "a", "大草场/放养1": "d"})
        self.assertEqual(home.pets["c"].name, "石墩")
        self.assertEqual(home.pets["b"].name, "小二")
        self.assertEqual(home.pets["a"].labors, {2: 20, 3: 50})
        self.assertEqual([b.name for b in home.bonuses], ["快斧头"])

    def test_same_building_twice_gets_its_own_name(self):
        home = read_home(small_home(buildings=[{"name": "木工房"}, {"name": "木工房", "pets": "b"}]), self.data)
        self.assertEqual([p.id for p in home.posts], ["木工房", "木工房#2"])
        self.assertEqual(home.now, {"木工房#2": "b"})

    def test_every_problem_is_listed_with_its_place(self):
        found = self.problems(
            level=0,
            buildings=[{"name": "木工坊"}, {"name": "砍树点", "pets": "没有这只"}],
            pets=[{"id": "a", "species": "毛团", "labors": {"木工": 130}},
                  {"id": "a", "species": "毛团", "labors": {"木匠": 30}}])
        text = "\n".join(found)
        self.assertGreaterEqual(len(found), 5)
        for words in ("家园等级", "「木工坊」", "是不是「木工房」", "没有这只", "130", "1 到 100", "「木匠」", "写了两次"):
            self.assertIn(words, text)

    def test_wrong_scores(self):
        for bad in (0, 101, -3, 12.5, "高", True, None):
            with self.subTest(bad=bad):
                text = "\n".join(self.problems(
                    buildings=[], pets=[{"id": "a", "species": "毛团", "labors": {"木工": bad}}]))
                self.assertIn("木工评分", text)
                self.assertIn("「毛团」", text)

    def test_current_layout_must_obey_the_rules(self):
        cases = {
            "同时在": dict(buildings=[{"name": "木工房", "pets": "a"}, {"name": "砍树点", "pets": "a"}]),
            "不会木工": dict(buildings=[{"name": "木工房", "pets": "c"}]),
            "体型": dict(buildings=[{"name": "暖蛋窝", "pets": "big"}], pets=[
                {"id": "big", "species": "石墩", "labors": {"照看": 30}}]),
            "最多 2 只": dict(level=1, buildings=[{"name": "菜园小屋", "pets": {"播种": "x", "浇水": "y", "收获": "z"}}], pets=[
                {"id": i, "species": "水泡", "labors": {"种地": 30, "浇花": 30}} for i in "xyz"]),
            "没有「砍柴」这个岗位": dict(buildings=[{"name": "菜园小屋", "pets": {"砍柴": "a"}}]),
            "没有读到评分": dict(buildings=[{"name": "木工房", "pets": "n"}], pets=[{"id": "n", "species": "毛团"}]),
        }
        for words, changes in cases.items():
            with self.subTest(words=words):
                self.assertIn(words, "\n".join(self.problems(**changes)))

    def test_other_fields_are_checked(self):
        cases = {
            "「不存在」": dict(techs=["不存在"]),
            "做不了「大铁锅」": dict(buildings=[{"name": "木工房", "recipe": "大铁锅"}]),
            "最低评分": dict(buildings=[{"name": "木工房", "min_score": 200}]),
            "饱腹值": dict(buildings=[], pets=[{"id": "a", "species": "毛团", "labors": {"木工": 3}, "satiety": 500}]),
            "没写是什么建筑": dict(buildings=[{"pets": "a"}]),
            "没写体型": dict(buildings=[], pets=[{"id": "a", "labors": {"木工": 3}}]),
            "名额": dict(workers=-1),
        }
        for words, changes in cases.items():
            with self.subTest(words=words):
                self.assertIn(words, "\n".join(self.problems(**changes)))

    def test_not_even_a_dict(self):
        for raw in (None, [], "家园", {"level": 1, "pets": 3, "buildings": 3}):
            with self.subTest(raw=raw), self.assertRaises(BadHome):
                read_home(raw, self.data)

    def test_pet_without_scores_is_not_an_error(self):
        raw = small_home()
        raw["pets"].append({"id": "n", "species": "毛团"})
        home = read_home(raw, self.data)
        self.assertEqual([p.id for p in home.unread], ["n"])

    def test_odd_labor_is_pointed_out(self):
        pets = [{"id": "a", "species": "石墩", "labors": {"打铁": 30}}]
        home = read_home(small_home(buildings=[], pets=pets), self.data)
        self.assertIn("「石墩」写着会打铁", "\n".join(home.notes))

    def test_same_name_bonuses_need_a_number(self):
        raw = copy.deepcopy(RAW_DATA["bonuses"])
        raw.append(dict(raw[3], id=99))
        self.data = sample(bonuses=raw)
        self.assertIn("写编号", "\n".join(self.problems(wild=["风车"])))
        home = read_home(small_home(wild=[14, 99], techs="全部"), self.data)
        self.assertEqual(sum(b.source == "野外" for b in home.bonuses), 2)
        self.assertEqual(sum(b.source == "心得" for b in home.bonuses), 6)

    def test_one_facility_can_bring_several_bonuses(self):
        raw = copy.deepcopy(RAW_DATA["bonuses"])
        raw.append(dict(raw[3], value=100))        # 同一座风车的第二条加成
        self.data = sample(bonuses=raw)
        home = read_home(small_home(wild=["风车"], techs=[]), self.data)
        self.assertEqual([b.value for b in home.bonuses], [400, 100])

    def test_too_many_buildings_is_only_a_reminder(self):
        """几级能造几座是从表里推的，和用户说的对不上时信用户的，只提醒一句。"""
        home = read_home(small_home(level=1, buildings=[{"name": "木工房"}, {"name": "木工房"}]), self.data)
        self.assertIn("木工房", "\n".join(home.notes))


if __name__ == "__main__":
    unittest.main()
