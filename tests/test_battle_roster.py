"""配队的读取层和「我有哪些角色」。样本全是现编的，名字、数字都不是游戏里的。"""
import ast
import json
import tempfile
import unittest
from pathlib import Path

from src.kibo.battle import data as battle_data
from src.kibo.battle import roster as rosters
from tools import build_battle_data as builder

ROOT = Path(__file__).resolve().parents[1]


def sample():
    """读取层要的原始字典：键和含义见 docs/spec/team.md。克制关系故意和游戏里不一样，免得代码偷偷写死。"""
    def person(i, name, element, profession, *skills, sub="", tags=(), kibo=(), own=None):
        return {"id": i, "name": name, "element": element, "sub_element": sub, "profession": profession, "tags": list(tags),
                "skills": list(skills), "kibo": [list(k) for k in kibo], "own_kibo": own}

    def foe(i, name, rank, elements, stance=False):
        return {"id": i, "name": name, "rank": rank, "elements": list(elements), "stance": stance}

    return {
        "schema": battle_data.SCHEMA, "version": "7",
        "restraint": {"风": {"木": 2500, "雷": -2500}, "光": {"雷": 2500, "木": 2500}, "雷": {"风": 2500}},
        "pressure": [round(.95 ** n, 6) for n in range(1, 111)],
        "hero_attack": [10 + 4 * n for n in range(1, 101)], "spirit_attack": [5 + 4 * n for n in range(1, 101)], "rank_attack": 20,
        "enemy_hp": {"首领": [800] * 100, "精英": [300] * 100, "小怪": [100] * 100},
        "characters": [
            person(1, "阿扇", "风", "猛攻",
                   "【普攻】连着扇，造成310%攻击力的<color=#fff>风属性伤害</color>。扇到最后一下，获得1枚<img name=\"x\" />"
                   "<link=explain#1><color=#fff>风印记</color></link>。\n\n【重击】抡圆了扇，造成90%攻击力的风属性伤害，顺手消耗1枚风印记。"
                   "\n\n【闪击】造成47%攻击力的火属性伤害。",
                   "【星鸣技】扇出一阵风，造成210%攻击力的风属性伤害，还能消耗1枚光印记。\n\n【星结合击】造成910%攻击力的暗属性伤害。",
                   "【星决技】刮大风，造成390%攻击力的风属性伤害，还能消耗至多3枚风印记与至多2枚光印记，每消耗1枚印记就多扇一下。",
                   "【星携技】入场时触发。\n造成250%攻击力的光属性伤害。\n\n【完美招架】反手一扇，消耗1枚风印记。",
                   sub="光", tags=("重击伤害",), kibo=(("风印记搭档", 901), ("光增益辅助", 902)), own=905),
            person(2, "小旗", "风", "增幅",
                   "【星鸣技】插一面旗，造成52%攻击力的风属性伤害。获得1枚风印记。让全队风属性伤害提高20%，管一阵子。",
                   "【星决技】挥大旗，造成103%攻击力的风属性伤害。挥中了至多获得3枚风印记。",
                   "【星携技】离场时触发。\n获得1枚风印记。", "挨打时自己挡一下，获得2个风印记。",
                   kibo=(("风印记辅助", 901),)),
            person(3, "灯灯", "光", "增幅",
                   "【星决技】点大灯，造成101%攻击力的光属性伤害，再获得2枚光印记与1枚冰印记。", "【星鸣技】照一照，全队攻击力提高5%。获得1枚光印记。",
                   "【星携技】离场时触发。\n获得1枚光印记。", kibo=(("光印记辅助", 903),)),
            person(4, "石头哥", "地", "破坏",
                   "【星决技】砸地，造成510%攻击力的地属性伤害，还能消耗至多2枚地印记或至多2枚木印记，专砸架势。",
                   "【星携技】入场时触发。\n造成99%攻击力的地属性伤害。", kibo=(("通用增益辅助", 904),)),
            person(5, "雷子", "雷", "爆发",
                   "【星决技】打个雷，造成613%攻击力的雷属性伤害。拥有2枚及以上雷印记或2枚及以上光印记时，雷声更大。",
                   "【星携技】入场时触发。\n造成98%攻击力的雷属性伤害。"),
            person(6, "回声", "无", "增幅",
                   "【星鸣技】嗡的一声，造成55%攻击力的无属性伤害。再次获得1枚上次获得的印记。跟着喊，友方全体攻击力提高5%。",
                   "【星携技】离场时触发。\n造成53%攻击力的无属性伤害。"),
            person(7, "回声", "无", "增幅", "【星携技】离场时触发。\n造成53%攻击力的无属性伤害。"),
        ],
        "kibo": [
            {"id": 901, "name": "风团子", "elements": ["风"], "role": "辅助", "catchable": True, "how": "可前往风车坡寻找",
             "skills": ["吹口气，造成风属性伤害，友方全体获得1枚风印记。"]},
            {"id": 902, "name": "亮团子", "elements": ["光"], "role": "辅助", "catchable": True,
             "skills": ["眨眨眼，提高友方全体打出的光属性伤害。"]},
            {"id": 903, "name": "灯团子", "elements": ["光"], "role": "恢复", "catchable": False,
             "skills": ["亮一下，友方全体获得2枚光印记。"]},
            {"id": 904, "name": "锤团子", "elements": ["地"], "role": "击破", "catchable": True, "skills": ["磨磨锤子，提高自身架势破坏效率。"]},
            {"id": 905, "name": "老朋友", "elements": ["暗"], "role": "输出", "catchable": False, "skills": ["陪着你，造成暗属性伤害。"]},
            {"id": 906, "name": "另一只风团子", "elements": ["风"], "role": "输出", "catchable": True,
             "skills": ["给队伍添加1枚风印记，再撞过去。"]},
        ],
        "enemies": [foe(31, "大木桩", "首领", "木", True), foe(32, "小木桩", "小怪", "木"), foe(33, "电线杆", "精英", "雷", True),
                    foe(34, "木雷怪", "首领", "木雷"), foe(35, "小木桩", "精英", "木", True)],
        "stages": [
            {"id": 501, "name": "木桩大会", "kind": "材料", "level": 60, "advice": ["风", "光"], "enemies": [[31, 1], [32, 4]]},
            {"id": 502, "name": "木桩大会", "kind": "材料", "level": 80, "advice": [], "enemies": [[31, 1], [32, 4]]},
            {"id": 503, "name": "电线杆子", "kind": "委托", "level": 60, "advice": [], "enemies": [[33, 1]]},
            {"id": 504, "name": "四不像", "kind": "世界首领", "level": None, "levels": [[1, 30], [2, 50]], "advice": [], "enemies": [[34, 1]]},
            {"id": 505, "name": "一堆木桩", "kind": "委托", "level": 60, "advice": [], "enemies": [[32, 12]]},
        ],
        "trial_teams": [[1, 2, 3]],
    }


def package(folder, version, raw):
    target = Path(folder) / version
    target.mkdir(parents=True)
    (target / battle_data.FILE).write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return target


class LoadTest(unittest.TestCase):
    def test_no_data_is_none(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(battle_data.load(folder))
            self.assertIsNone(battle_data.load(Path(folder) / "没有这个文件夹"))

    def test_newest_readable_version_wins(self):
        """坏的、格式对不上的、不是版本号的文件夹都跳过，不报错。"""
        with tempfile.TemporaryDirectory() as folder:
            for version in ("9", "10", "11"):
                package(folder, version, sample() | {"version": version})
            package(folder, "12", sample() | {"schema": 999})
            package(folder, "13", {"schema": battle_data.SCHEMA, "characters": [{"id": 1}]})
            (Path(folder) / "14").mkdir()
            (Path(folder) / "14" / battle_data.FILE).write_text("{坏的", encoding="utf-8")
            package(folder, "_building", sample())
            self.assertEqual("11", battle_data.load(folder).version)

    def test_lookups(self):
        data = battle_data.BattleData(sample())
        self.assertEqual("阿扇", data.character(1).name)
        self.assertEqual(1, data.character("阿扇").id)
        self.assertEqual(6, data.character("回声").id, "同名的取编号小的")
        self.assertIsNone(data.character("没有这个人"))
        self.assertEqual("风团子", data.find_kibo("风团子").name)
        self.assertEqual([501, 502], [s.id for s in data.find_stages("木桩大会")])
        self.assertEqual([501], [s.id for s in data.find_stages("木桩大会", level=60)])
        self.assertEqual([], data.find_stages("没有这一关"))

    def test_restraint_reads_the_table(self):
        """敌人有两个属性就把两边加起来；表里没写的就是不克不被克。"""
        data = battle_data.BattleData(sample())
        self.assertAlmostEqual(1.25, data.restraint("风", ["木"]))
        self.assertAlmostEqual(.75, data.restraint("风", ["雷"]))
        self.assertAlmostEqual(1., data.restraint("风", ["木", "雷"]))
        self.assertAlmostEqual(1.5, data.restraint("光", ["木", "雷"]))
        self.assertAlmostEqual(1., data.restraint("无", ["木"]))
        self.assertAlmostEqual(1., data.restraint("风", []))

    def test_pressure(self):
        data = battle_data.BattleData(sample())
        self.assertEqual(1., data.pressure(0))
        self.assertEqual(1., data.pressure(-20), "等级比关卡高不吃亏")
        self.assertAlmostEqual(.95, data.pressure(1), 5)
        self.assertAlmostEqual(.95 ** 10, data.pressure(10), 5)
        self.assertGreater(data.pressure(999), 0, "差得再多也不能是 0，后面要取对数")

    def test_world_boss_level_by_difficulty(self):
        stage = battle_data.BattleData(sample()).stages[504]
        self.assertIsNone(stage.level)
        self.assertEqual(50, stage.at(difficulty=2).level)
        self.assertEqual(33, stage.at(level=33).level)
        self.assertIsNone(stage.at(difficulty=9).level, "没有这一档就照实说没有")

    def test_custom_stage(self):
        """野外的一群怪没有关卡编号：报名字和数量就能打分；不认识的名字也要留着。"""
        data = battle_data.BattleData(sample())
        stage = data.custom_stage([("小木桩", 5), ("没见过的怪", 1)], level=40)
        self.assertEqual([("小木桩", 5, ("木",)), ("没见过的怪", 1, ())], [(e.name, e.count, e.elements) for e in stage.enemies])
        self.assertEqual("小怪", stage.enemies[0].rank, "同名的先当小怪，不夸大")
        self.assertEqual(40, stage.level)

    def test_team_scoring_never_touches_files(self):
        """换数据来源只该动 data.py：打分代码里不许出现读文件、读 JSON、连数据库。"""
        tree = ast.parse((ROOT / "src/kibo/battle/team.py").read_text(encoding="utf-8"))
        used = {n.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for n in node.names}
        used |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertFalse(used & {"json", "sqlite3", "pathlib", "os", "io", "csv"}, used)
        self.assertNotIn("open", {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)})


class BuildTest(unittest.TestCase):
    """生成工具自己的核对：和原始表有一格对不上就要说出来。"""

    def check(self, raw, rows):
        """原始表的样子：文字列存的是键，克制写成「编号#万分比」用竖线隔开。"""
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / builder.TABLES
            target.mkdir(parents=True)
            names = {str(k): name for k, name in enumerate("风木雷")}
            table = {"rows": [{"id": k, "abbrName": str(k), "restraint": r} for k, r in enumerate(rows)], "texts": {"zh-CN": names}}
            (target / "element_type.json").write_text(json.dumps(table, ensure_ascii=False), encoding="utf-8")
            return builder.check(raw, Path(folder))

    def test_every_cell_is_compared(self):
        raw = sample() | {"characters": []}
        same = ["0#0|1#2500|2#-2500", "0#0|1#0|2#0", "0#2500|1#0|2#0"]
        self.assertEqual((9, []), self.check(raw, same))
        cells, bad = self.check(raw, [same[0], "0#0|1#0|2#2500", same[2]])
        self.assertEqual((9, 1), (cells, len(bad)))
        self.assertIn("木打雷", bad[0])

    def test_swap_kind_and_missing_texts_are_reported(self):
        fan = sample()["characters"][0]
        _, bad = self.check(sample() | {"characters": [fan | {"swap": "留场", "skills": fan["skills"][-1:]}]}, [])
        self.assertEqual(2, len(bad), bad)
        self.assertEqual([], self.check(sample() | {"characters": [fan | {"swap": "入场"}]}, [])[1])

    def test_facts_list_everyone(self):
        text = builder.facts(sample())
        for name in ("阿扇", "石头哥", "风团子"):
            self.assertIn(name, text)
        self.assertIn("2枚地或2枚木", text)


class RosterTest(unittest.TestCase):
    def setUp(self):
        self.data = battle_data.BattleData(sample())

    def build(self, characters, kibo=None):
        return rosters.from_dict({"characters": characters, "kibo": kibo}, self.data)

    def test_blank_is_unknown_not_zero(self):
        got = self.build([{"name": "阿扇"}, {"id": 2, "level": "", "skills": {"星鸣技": None}, "gear": 0}])
        self.assertEqual([1, 2], [c.id for c in got.characters])
        fan, flag = got.characters
        self.assertIsNone(fan.level)
        self.assertIsNone(fan.skill)
        self.assertIsNone(flag.level)
        self.assertEqual(0, flag.gear, "装备强化 0 级是真的 0，不是没填")
        self.assertIsNone(got.kibo, "没填奇波和一只都没有是两回事")
        self.assertEqual((), self.build([], []).kibo)
        self.assertEqual((), got.problems)

    def test_out_of_range_is_told_and_ignored(self):
        got = self.build([{"name": "阿扇", "level": 0, "rank": 9, "spirit": 101, "gear": 16, "skills": {"星决技": 13, "普攻": 4, "跳舞": 1}}])
        fan = got.characters[0]
        self.assertEqual((None, None, None, None, 4.), (fan.level, fan.rank, fan.spirit, fan.gear, fan.skill))
        said = "\n".join(got.problems)
        for word in ("等级", "突破", "灵子", "装备", "星决技", "跳舞"):
            self.assertIn(word, said)
        self.assertIn("1 到 100", said)

    def test_strange_values_do_not_crash(self):
        got = self.build([{"name": "阿扇", "level": "六十"}, {"name": "小旗", "level": "58"}, {"name": "灯灯", "level": 40.0},
                          {"name": "石头哥", "level": True}, "乱写的", {}, {"name": "没有这个人", "level": 3}, {"id": True},
                          {"name": "雷子", "level": 30, "skills": [5, 5]}])
        self.assertEqual([None, 58, 40, None, 30], [c.level for c in got.characters])
        self.assertIsNone(got.characters[-1].skill)
        said = "\n".join(got.problems)
        for words in ("没有这个人", "六十", "雷子的技能"):
            self.assertIn(words, said)

    def test_changed_id_falls_back_to_name(self):
        """存过的名单里编号变了，名字还认得出就接着用。"""
        got = self.build([{"id": 999, "name": "阿扇", "level": 60}])
        self.assertEqual([(1, 60)], [(c.id, c.level) for c in got.characters])

    def test_same_person_twice_keeps_first(self):
        got = self.build([{"name": "阿扇", "level": 60}, {"id": 1, "level": 20}])
        self.assertEqual([60], [c.level for c in got.characters])
        self.assertIn("阿扇", got.problems[0])

    def test_typical_is_the_middle_of_known(self):
        got = self.build([{"name": "阿扇", "level": 60}, {"name": "小旗"}, {"name": "灯灯", "level": 20}, {"name": "石头哥", "level": 50}])
        self.assertEqual(50, got.typical("level"))
        self.assertIsNone(got.typical("spirit"))

    def test_best_is_the_strongest_team_not_everyone(self):
        """大半角色没练是常事（实机：21 个里 10 个 1 级，中间值只有 12），打哪一档要看最强的那一队。"""
        got = self.build([{"name": "阿扇", "level": 1}, {"name": "小旗", "level": 100}, {"name": "灯灯", "level": 90}, {"name": "石头哥", "level": 80},
                          {"name": "雷子"}])
        self.assertEqual(90, got.best("level"))
        self.assertEqual(40, self.build([{"name": "阿扇", "level": 40}]).best("level"))
        self.assertIsNone(got.best("spirit"))

    def test_kibo_rows(self):
        got = self.build([], [{"name": "风团子", "level": 30}, 902, "灯团子", {"name": "没有这只"}, {"name": "风团子", "level": 99}])
        self.assertEqual([(901, 30), (902, None), (903, None), (901, 99)], [(k.id, k.level) for k in got.kibo], "同一种可以有好几只")
        self.assertIn("没有这只", got.problems[0])

    def test_save_and_load(self):
        got = self.build([{"name": "阿扇", "level": 60, "rank": 2, "skills": {"普攻": 3}, "spirit": 50, "gear": 9}], [901])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "子目录" / "我的角色.json"
            rosters.save(got, path)
            self.assertEqual(got, rosters.load(self.data, path))
            path.write_text("{坏的", encoding="utf-8")
            broken = rosters.load(self.data, path)
            self.assertEqual((), broken.characters)
            self.assertIn("读不出来", broken.problems[0])
            self.assertEqual(rosters.Roster(), rosters.load(self.data, Path(folder) / "没有.json"))

    def test_recognised_values_fill_in_without_erasing(self):
        """背包识别没读到的，不能盖掉手填的。"""
        mine = self.build([{"name": "阿扇", "level": 60, "gear": 9}, {"name": "小旗"}], [901])
        seen = self.build([{"name": "阿扇", "level": 62}, {"name": "灯灯", "level": 40}])
        both = mine.merged(seen)
        self.assertEqual([(1, 62, 9), (2, None, None), (3, 40, None)], [(c.id, c.level, c.gear) for c in both.characters])
        self.assertEqual([901], [k.id for k in both.kibo])

    def test_without_data_nothing_is_lost(self):
        """数据包没了，存过的名单还在；只有名字、没有编号的照实说认不出。"""
        got = rosters.from_dict({"characters": [{"id": 1, "name": "阿扇", "level": 60}, {"name": "小旗"}], "kibo": [901]}, None)
        self.assertEqual([(1, 60)], [(c.id, c.level) for c in got.characters])
        self.assertEqual([901], [k.id for k in got.kibo])
        self.assertIn("小旗", got.problems[0])


if __name__ == "__main__":
    unittest.main()
