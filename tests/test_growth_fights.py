"""推荐队伍那一块背后的计算：有哪些关能选、今天要刷的是哪几关、名册怎么盖上自己填的、三队怎么说。样本全是现编的。"""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest

from src.kibo.battle import data as battle_data, roster as rosters
from src.kibo.growth import fights as F, today as T
from src.kibo.records import BEIJING
from tests import test_battle_roster as battle_sample
from tests.test_growth_data import sample as growth_sample

NOW = datetime(2026, 12, 22, 17, tzinfo=BEIJING)


class Base(unittest.TestCase):
    def setUp(self):
        self.facts = battle_data.BattleData(battle_sample.sample())

    def team(self, *rows, kibo=None):
        return rosters.from_dict({"characters": list(rows), "kibo": kibo}, self.facts)


class ListTests(Base):
    def test_one_line_for_one_fight(self):
        """同一关分几档的合成一行，档次另选；世界首领按世界等级选。"""
        rows = {one.name: one for one in F.fights(self.facts)}
        self.assertEqual({"木桩大会", "电线杆子", "四不像", "一堆木桩"}, set(rows))
        self.assertEqual([(501, None, 60), (502, None, 80)], [level[1:] for level in rows["木桩大会"].levels])
        self.assertEqual([(504, 1, 30), (504, 2, 50)], [level[1:] for level in rows["四不像"].levels])
        self.assertIn("50 级", rows["四不像"].levels[1][0])

    def test_found_by_name_by_enemy_and_by_kind(self):
        rows = F.fights(self.facts)
        find = lambda word, kind="": [one.name for one in F.sift(rows, word, kind)]
        self.assertEqual(["木桩大会"], find("大会"))
        self.assertIn("木桩大会", find("大木桩"), "记得首领、不记得关名的也找得到")
        self.assertEqual({"电线杆子", "一堆木桩"}, set(find("", "委托")))
        self.assertEqual([], find("没有这个"))
        self.assertEqual(4, len(find("  ")))

    def test_the_stage_you_farm_is_the_one_you_fight(self):
        """养成那边叫「材料·木桩大会 Ⅱ」，等级 80，就是这边 80 级的那一关。"""
        self.assertEqual(502, F.fight_of(self.facts, "材料·木桩大会 Ⅱ", 80))
        self.assertIsNone(F.fight_of(self.facts, "材料·木桩大会 Ⅱ", 70))
        self.assertIsNone(F.fight_of(self.facts, "别的", 80))


class CrewTests(Base):
    def setUp(self):
        super().setUp()
        self.data = growth_sample(heroes={**growth_sample().part("heroes")})

    def test_mine_goes_on_top(self):
        people = (T.Person("1", "阿扇", {"level": 60, "spirit": 30, "rank": 2, "filled": [1, 2]}, True), T.Person("2", "小旗", {"level": 20}))
        crew = F.crew(self.data, T.Now(people=people), self.team({"id": 1, "level": 50, "gear": 4, "skills": {"普攻": 9}}, {"id": 3, "level": 7}))
        rows = {one.id: one for one in crew.characters}
        self.assertEqual((60, 30, 4), (rows[1].level, rows[1].spirit, rows[1].gear))
        self.assertEqual(9, rows[1].skills["普攻"], "读到的技能不动")
        self.assertEqual((2, 5), (rows[1].skills["星决技"], rows[1].skills["星鸣技"]), "没读清的照规则推：第 1 阶全亮，第 2 阶亮了头两个")
        self.assertEqual((20, 7), (rows[2].level, rows[3].level))


class AnswerTests(Base):
    ROWS = ({"id": 1, "level": 60}, {"id": 2, "level": 60}, {"id": 3, "level": 40}, {"id": 4, "level": 60})

    def test_what_each_one_does(self):
        roles = {member.name: member.role for member in F.answer(self.facts, self.team({"id": 1}, {"id": 4}, {"id": 3}), 501).squads[0].members}
        self.assertEqual({"阿扇": "lead", "石头哥": "break", "灯灯": "help"}, roles)

    def test_three_teams_in_plain_words(self):
        answer = F.answer(self.facts, self.team(*self.ROWS), 501)
        self.assertEqual(3, len(answer.squads))
        best = answer.squads[0]
        self.assertEqual(3, len({member.key for member in best.members}))
        self.assertEqual("lead", next(member.role for member in best.members if member.name == best.lead))
        self.assertEqual(best.lead, best.members[0].name, "主打的写在最前面")
        self.assertTrue(best.reason and best.parts)
        self.assertIn("60 级", answer.title)

    def test_who_is_too_low(self):
        """等级不够的点得出来，好一键加进养成方案。"""
        best = F.answer(self.facts, self.team(*self.ROWS[:3]), 501).squads[0]
        self.assertEqual([("3", "灯灯")], [(one.key, one.name) for one in best.members if one.low])
        self.assertEqual(20, next(one.low for one in best.members if one.name == "灯灯"))

    def test_far_too_low_is_not_offered(self):
        """打 60 级的关，别把 1 级的排进来。只剩不够三个人的时候才算上，照实说。"""
        crew = self.team(*self.ROWS, {"id": 5, "level": 1}, {"id": 6, "level": 20})
        answer = F.answer(self.facts, crew, 501)
        self.assertFalse({"雷子", "回声"} & {member.name for squad in answer.squads for member in squad.members})
        self.assertTrue(any("2 个角色" in line and "30 级" in line for line in answer.missing), answer.missing)
        few = F.answer(self.facts, self.team(*self.ROWS[:2], {"id": 5, "level": 1}), 501)
        self.assertEqual({"阿扇", "小旗", "雷子"}, {member.name for member in few.squads[0].members})

    def test_kibo_yours_first_then_what_the_game_says(self):
        official = F.answer(self.facts, self.team(*self.ROWS[:3]), 501).squads[0]
        self.assertEqual({"阿扇": ("风团子", False), "灯灯": ("灯团子", False)}, {who: (name, own) for who, name, own in official.kibo},
                         "没读过仓库：写游戏推荐的；同一只只写给一个人")
        mine = F.answer(self.facts, self.team(*self.ROWS[:3], kibo=[902]), 501).squads[0]
        self.assertIn(("阿扇", "亮团子", True), mine.kibo)

    def test_world_boss_needs_a_level(self):
        self.assertIn("50 级", F.answer(self.facts, self.team(*self.ROWS), 504, 2).title)
        self.assertTrue(any("等级" in line for line in F.answer(self.facts, self.team(*self.ROWS), 504).missing))

    def test_nobody_yet(self):
        answer = F.answer(self.facts, self.team(), 501)
        self.assertEqual((), answer.squads)
        self.assertTrue(answer.missing)

    def test_a_stage_that_is_gone(self):
        self.assertIsNone(F.answer(self.facts, self.team(*self.ROWS), 99999))


class PackTests(unittest.TestCase):
    """从战斗资料原文里挑主力技能，和读装备推荐。没有就什么都不说。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def write(self, name, raw, version="7"):
        (self.root / version).mkdir(exist_ok=True)
        (self.root / version / name).write_text(json.dumps(raw, ensure_ascii=False), "utf-8")

    def test_main_skills(self):
        hit = lambda n: f"造成{n}%攻击力的风属性伤害。"
        people = [{"id": 1, "profession": "猛攻", "skills": [hit(300), hit(100), hit(900), hit(200)]},
                  {"id": 2, "profession": "增幅", "skills": [hit(300), hit(100), hit(90), hit(20)]}, {"id": 3, "profession": "猛攻", "skills": ["没写"]}]
        self.write("battle.json", {"characters": people})
        self.assertEqual({"1": (2, 0), "2": (1, 2)}, F.mains(self.root), "输出看写的伤害，帮手看两个大招；说明不齐的不说")
        self.assertEqual({}, F.mains(self.root / "没有"))

    def test_outfits(self):
        self.write("outfits.json", {"schema": 1, "heroes": {"1": [{"level": 15, "gears": ["铁剑", "皮甲"]}, {"level": 45, "gears": ["神剑", "神甲"]}]}})
        suits = F.outfits(self.root)
        self.assertEqual(("铁剑", "皮甲"), F.outfit_for(suits, "1", 20))
        self.assertEqual(("神剑", "神甲"), F.outfit_for(suits, "1", 60))
        self.assertEqual(("铁剑", "皮甲"), F.outfit_for(suits, "1", 3), "还没到最低那一档，就写最低那一档")
        self.assertEqual((), F.outfit_for(suits, "2", 60))
        self.assertEqual({}, F.outfits(self.root / "没有"))

    def test_build_outfits(self):
        """从解包产物里只拿装备，名字照养成资料写；版本对不上就停。"""
        from tests.test_growth_data import SAMPLE
        from tools import build_outfit_data as builder
        self.write("growth.json", {**SAMPLE, "meta": {"schema": 1, "version": "7"}})
        plan = {"case": 1, "name": "新手", "star_level": 15, **dict.fromkeys(("weapon", "top", "bottom", "head", "hand"), 9001)}
        ext = {"source": "资源版本 7 的表", "team_recommend": {"accessory_plans": {"1": [plan], "77": [plan]}, "heroes": {"1": {"soulessence_top": [5]}}}}
        folder = self.root / "harvest" / "gapfill/tables/combat"
        folder.mkdir(parents=True)
        (folder / "combat_ext.json").write_text(json.dumps(ext, ensure_ascii=False), "utf-8")
        made = builder.build(self.root / "harvest", self.root, log=lambda _text: None)
        self.assertEqual({"schema": 1, "version": "7", "heroes": {"1": [{"level": 15, "gears": ["铁剑"] * 5}]}}, json.loads(made.read_text("utf-8")))
        self.assertEqual(("铁剑",) * 5, F.outfit_for(F.outfits(self.root), "1", 15))
        (folder / "combat_ext.json").write_text(json.dumps({**ext, "source": "资源版本 17 的表"}, ensure_ascii=False), "utf-8")
        with self.assertRaisesRegex(ValueError, "不是同一个资源版本"):
            builder.build(self.root / "harvest", self.root, log=lambda _text: None)


@unittest.skipUnless(battle_data.load() is not None, "本机没有战斗资料")
class RealPack(unittest.TestCase):
    def test_every_farming_stage_is_found(self):
        """养成那边每个副本都对得上配队这边的一关，不然「用哪队」点了没反应。"""
        from src.kibo.growth.data import NoData, open_data
        try:
            data = open_data()
        except NoData:
            self.skipTest("本机没有养成资料")
        facts = battle_data.load()
        for row in data.part("stages"):
            with self.subTest(row["id"]):
                found = facts.stages[F.fight_of(facts, row["name"], row["recommend"])]
                self.assertEqual(row["recommend"], found.level)
        self.assertEqual(set(data.part("heroes")), set(F.mains()))


if __name__ == "__main__":
    unittest.main()
