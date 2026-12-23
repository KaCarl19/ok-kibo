"""养成资料的读取层，外加其余养成测试共用的小样本。样本里的名字和数字全是编的，和游戏资料无关。"""
import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.kibo.growth import data as D

GOLD, TICKET, GLASS, FIRE = "10:2", "10:9", "10:8", "10:71"
BOOK, TOME, BERRY = "3:1", "3:2", "3:5"
RED1, RED2, RED3, BLUE, FANG = "3:11", "3:12", "3:13", "3:21", "3:31"
GRIT, SHINE, PLUME = "3:41", "3:42", "3:43"
SAP, ECHO, STONE, BRAVE, POWER, BOX = "3:51", "3:52", "3:53", "3:54", "3:55", "3:90"
SWORD = "15:9001"


def fixed(n):
    return [n, n, n, 0]


def gem(item, skill=None):
    return {"item": item, "cost": {GOLD: 200 if item == RED2 else 100, FIRE: 4 if item == RED2 else 2}, "skill": skill or []}


def stage(sid, name, stamina, drops, **kw):
    return {"id": sid, "name": name, "kind": sid.split(":")[0], "stamina": stamina, "drops": drops,
            **{"tickets": {}, "player": 1, "story": 0, "recommend": 10, "free_first": False, "before": "", **kw}}


SAMPLE = {
    "meta": {"schema": 1, "version": "1"},
    "terms": {"player": "冒险等级", "gift": "刻石", "rank": "石阶"},
    "items": {
        GOLD: {"name": "铜板"}, TICKET: {"name": "票根"}, GLASS: {"name": "碎玻璃", "where": ["打碎瓶子"]},
        FIRE: {"name": "火尘", "where": ["野外的奇波"], "hold": 500},
        BOOK: {"name": "小书", "exp": ["hero", 100]}, TOME: {"name": "大书", "exp": ["hero", 1000]},
        BERRY: {"name": "小果", "exp": ["kibo", 100], "where": ["家园果树"]},
        RED1: {"name": "红石一"}, RED2: {"name": "红石二"}, RED3: {"name": "红石三"}, BLUE: {"name": "蓝石一"}, FANG: {"name": "兽牙"},
        GRIT: {"name": "磨石"}, SHINE: {"name": "亮磨石"}, PLUME: {"name": "鸟羽", "where": ["野外的奇波：小鸟"]},
        SAP: {"name": "青果", "where": ["家园果树"]}, ECHO: {"name": "小鸟的回声", "where": ["图鉴调查"]},
        STONE: {"name": "进化石"}, BRAVE: {"name": "勇气果", "where": ["家园果树"]}, POWER: {"name": "力量果", "where": ["家园果树"]},
        BOX: {"name": "挑一个的盒子"}, SWORD: {"name": "铁剑"}, "3:98": {"name": "同名货"}, "3:99": {"name": "同名货"},
    },
    "levels": {
        "hero": {"exp": [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000], "player": [1] * 5 + [10] * 3 + [20] * 2, "gold": 2000},
        "soul3": {"exp": [100, 100, 200, 200, 300, 300, 400, 400, 500, 0], "player": [], "gold": 2000},
        "kibo": {"exp": [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000], "player": [1] * 5 + [10] * 5, "gold": 0},
    },
    "skills": ["平砍", "小招", "大招", "换人招"],
    "heroes": {
        "1": {"name": "阿木", "ranks": [
            {"level": 1, "world": 1, "cost": {GOLD: 1000},
             "runes": [gem(RED1), gem(RED1, [[0, 1]]), gem(BLUE, [[1, 1]]), gem(RED1), gem(RED2, [[1, 1]])]},
            {"level": 5, "world": 1, "cost": {GOLD: 2000, FANG: 1},
             "runes": [gem(RED2, [[1, 2]]), gem(RED2, [[2, 1]]), gem(BLUE), gem(RED1), gem(RED1, [[0, 1]])]},
            {"level": 8, "world": 1, "cost": {}, "runes": [gem(RED3, [[1, 1]]), gem(RED2), gem(BLUE), gem(RED2, [[2, 1]]), gem(RED1)]}]},
        "2": {"name": "双生子", "ranks": [{"level": 1, "world": 1, "cost": {}, "runes": [gem(RED1)] * 5}]},
        "3": {"name": "双生子", "ranks": [{"level": 1, "world": 1, "cost": {}, "runes": [gem(BLUE)] * 5}]},
    },
    "souls": {"7": {"name": "木牌", "table": "soul3", "ranks": [
        {"cap": 4, "player": 10, "cost": {GOLD: 500}}, {"cap": 7, "player": 20, "cost": {GOLD: 800}}, {"cap": 10, "player": 0, "cost": {}}]}},
    "gears": {"9001": {"name": "铁剑", "rarity": 2, "levels": [
        {GRIT: 2, PLUME: 8, FIRE: 10, GOLD: 50}, {GRIT: 4, PLUME: 12, FIRE: 10, GOLD: 100}, {SHINE: 1, PLUME: 16, FIRE: 20, GOLD: 150}],
        "stars": [{"same": 1, "cost": {GOLD: 100}}, {"same": 2, "cost": {GOLD: 200}}]}},
    "kibos": {
        key: {"name": name, "next": following, "line": "1", "echo": ECHO, "factors": ["62", "61"], "attrs": ["攻"]} for key, name, following in (
            ("501", "小鸟", {"to": "502", "level": 4, "cost": {}}), ("502", "大鸟", {"to": "503", "level": 6, "cost": {STONE: 1}}), ("503", "神鸟", None))
    },
    "source_lines": {"1": [
        {"stage": 1, "node": 1, "level": 0, "cost": {GOLD: 50}, "echo": 0}, {"stage": 1, "node": 2, "level": 0, "cost": {GOLD: 100}, "echo": 0},
        {"stage": 2, "node": 1, "level": 5, "cost": {SAP: 4, GOLD: 160}, "echo": 1}]},
    "potential": {"fruit": {"攻": POWER}, "need": 100, "gives": 100, "max": 9},
    "factors": {"61": {"name": "勇气·一", "text": "力气加一。", "fruit": BRAVE}, "62": {"name": "勇气·二", "text": "力气加二。", "fruit": None}},
    "factor_slots": 8,
    "stages": [
        stage("daily:1", "日常·数钱 一", 30, {GOLD: fixed(10000)}),
        stage("daily:2", "日常·看书 一", 30, {BOOK: [10, 9, 11, 2 / 3], TOME: fixed(2)}),
        stage("boss:1", "首领·石像 一", 30, {RED1: fixed(4), GOLD: fixed(1000)}),
        stage("boss:2", "首领·石像 二", 30, {RED2: fixed(3), GOLD: fixed(2000)}, player=10, before="boss:1"),
        stage("boss:3", "首领·石像 三", 30, {RED3: fixed(1), RED2: fixed(1), GOLD: fixed(3000)}, player=20, before="boss:2"),
        stage("story:1", "主线 1-1", 30, {BLUE: fixed(2), RED1: fixed(1), FIRE: [20, 16, 24, 6.7]}, free_first=True, label="1-1"),
        stage("weekly:1", "每周·大蛇 一", 40, {FANG: fixed(2), GOLD: fixed(2400)}, tickets={TICKET: 1}),
        stage("forge:1", "日常·打铁 一", 30, {GRIT: fixed(10), SHINE: fixed(2)}),
        stage("gear:1", "装备·铁匠铺 一", 40, {SWORD: [.5, 0, 1, .25]}),
    ],
    "recipes": [{"make": RED2, "count": 1, "use": {RED1: 5}, "story": 0}, {"make": RED3, "count": 1, "use": {RED2: 6}, "story": 3}],
    "shops": [{"shop": "杂货铺", "make": SHINE, "count": 1, "use": {GLASS: 25}, "stock": 4, "per": "month", "player": 0},
              {"shop": "杂货铺", "make": STONE, "count": 1, "use": {GLASS: 80}, "stock": 1, "per": "week", "player": 15}],
    "boxes": [{"use": BOX, "choices": {RED1: 1, BLUE: 1}}],
    "tickets": {TICKET: {"per_week": 3, "cap": 3}},
    "stamina": {"item": "10:3", "seconds": 360, "cap": [100] * 9 + [120] * 21, "hard_cap": 500},
}


def sample(**sections):
    """样本资料；想改哪一节就传哪一节。"""
    return D.GrowthData(D.DictStore({**copy.deepcopy(SAMPLE), **sections}))


class Lookup(unittest.TestCase):
    def test_find_by_name_or_number(self):
        data = sample()
        self.assertEqual(data.find("hero", "阿木"), "1")
        self.assertEqual(data.find("hero", 1), "1")
        self.assertEqual(data.find("gear", " 铁剑 "), "9001")
        self.assertEqual(data.row("hero", "1")["name"], "阿木")

    def test_unknown_name_suggests_close_ones(self):
        with self.assertRaises(D.Unknown) as caught:
            sample().find("kibo", "小乌")
        self.assertIn("没有叫「小乌」的奇波", str(caught.exception))
        self.assertIn("小鸟", str(caught.exception))

    def test_same_name_asks_for_number(self):
        with self.assertRaises(D.Unknown) as caught:
            sample().find("hero", "双生子")
        self.assertIn("2、3", str(caught.exception))
        with self.assertRaises(D.Unknown) as caught:
            sample().item("同名货")
        self.assertIn("3:98", str(caught.exception))

    def test_same_name_same_content_is_no_question(self):
        """主角有两个编号，名字和花费完全一样：随便用哪个都行，不必问玩家。"""
        twins = {key: copy.deepcopy(SAMPLE["heroes"]["2"]) for key in ("2", "3")}
        self.assertEqual(sample(heroes=twins).find("hero", "双生子"), "2")

    def test_items(self):
        data = sample()
        self.assertEqual(data.item("铜板"), GOLD)
        self.assertEqual(data.item("3:11"), RED1)
        self.assertEqual(data.name(RED1), "红石一")
        self.assertEqual(data.name("3:123456"), "没有名字的材料（3:123456）")
        self.assertRaises(D.Unknown, data.item, "3:123456")

    def test_exp_items_share_one_pool(self):
        data = sample()
        self.assertEqual(data.pool(BOOK), ("exp:hero", 100))
        self.assertEqual(data.pool(BERRY), ("exp:kibo", 100))
        self.assertIsNone(data.pool(GOLD))
        self.assertEqual(data.smallest_book("exp:hero"), 100)
        self.assertEqual(data.name("exp:hero"), "角色和灵子的经验")

    def test_terms_fall_back_to_plain_words(self):
        self.assertEqual(sample().term("player"), "冒险等级")
        self.assertEqual(sample(terms={}).term("player"), "账号等级")


class Open(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def tearDown(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def folder(self, version):
        path = self.root / version
        path.mkdir()
        return path

    def test_no_data_is_said_plainly(self):
        for root in (self.root, self.root / "没有这个目录"):
            with self.assertRaises(D.NoData) as caught:
                D.open_data(root)
            self.assertIn("本机没有养成资料", str(caught.exception))

    def test_newest_version_json(self):
        for version in ("9", "10"):
            (self.folder(version) / "growth.json").write_text(
                json.dumps({**SAMPLE, "meta": {"schema": 1, "version": version}}, ensure_ascii=False), encoding="utf-8")
        data = D.open_data(self.root)
        self.assertEqual(data.version, "10")
        self.assertEqual(data.name(RED1), "红石一")
        self.assertEqual(D.open_data(path=self.root / "9" / "growth.json").version, "9")

    def test_broken_or_foreign_files_are_skipped(self):
        (self.folder("11") / "growth.json").write_text("{", encoding="utf-8")
        (self.folder("12") / "growth.json").write_text(json.dumps({"meta": {"schema": 99}}), encoding="utf-8")
        self.assertRaises(D.NoData, D.open_data, self.root)

    def test_knowledge_base_backend(self):
        """资料搬进知识库以后只换读取层：库里有 growth 表就用库，没有就还用 json。"""
        folder = self.folder("10")
        (folder / "growth.json").write_text(json.dumps(SAMPLE, ensure_ascii=False), encoding="utf-8")
        base = sqlite3.connect(folder / "knowledge.sqlite")
        base.execute("create table other(a)")
        base.commit()
        self.assertEqual(D.open_data(self.root).version, "1")
        base.execute("create table growth(section text primary key, body text)")
        for section, body in {**SAMPLE, "meta": {"schema": 1, "version": "库"}}.items():
            base.execute("insert into growth values(?, ?)", (section, json.dumps(body, ensure_ascii=False)))
        base.commit()
        base.close()
        data = D.open_data(self.root)
        self.assertEqual((data.version, data.name(RED1)), ("库", "红石一"))
        data.close()

    def test_missing_section_reads_empty(self):
        data = D.GrowthData(D.DictStore({"meta": {"schema": 1, "version": "1"}}))
        self.assertEqual(data.part("shops"), [])
        self.assertEqual(data.part("items"), {})


if __name__ == "__main__":
    unittest.main()
