"""自动配队：从技能描述抽印记和入场留场，六项分，前三名。样本是现编的；真数据的核对在最后，没有资料时跳过。"""
import json
import random
import time
import unittest
from itertools import combinations

from src.kibo.battle import data as battle_data
from src.kibo.battle import roster as rosters
from src.kibo.battle import team
from tests.test_battle_roster import sample

PAID = ("抽卡", "充值", "商城", "通行证", "月卡", "礼包", "卡池", "祈愿", "购买", "付费")


class DescriptionTest(unittest.TestCase):
    """从技能描述里抽事实的规则。"""

    def person(self, name):
        return battle_data.BattleData(sample()).character(name)

    def test_marks_given_and_spent(self):
        fan = self.person("阿扇").marks
        self.assertEqual({"风": 1}, fan.gain)
        self.assertEqual([((1, "风"),), ((1, "光"),), ((3, "风"),), ((2, "光"),)], list(fan.spend))
        self.assertEqual({"风": 7}, self.person("小旗").marks.gain, "被动里的「2 个风印记」也要认")
        self.assertEqual({"光": 4, "冰": 1}, self.person("灯灯").marks.gain)

    def test_either_or(self):
        """「2 枚地印记或 2 枚木印记」是二选一，不是两样都要。"""
        self.assertEqual([((2, "地"), (2, "木"))], list(self.person("石头哥").marks.spend))

    def test_hold(self):
        thunder = self.person("雷子").marks
        self.assertEqual(((), (((2, "雷"), (2, "光")),)), (thunder.spend, thunder.hold))

    def test_copy(self):
        self.assertEqual(1, self.person("回声").marks.copy)

    def test_lookalikes_are_not_marks(self):
        """「每消耗 1 枚印记」「获得印记时」没说哪种印记；预告下一招会给的，那一招自己还会写一遍。"""
        got = battle_data.marks(["【星鸣技】每消耗1枚印记就多扇一下。获得印记时歇口气。阿扇下次施放重击能获得1枚风印记。获得1枚风印记。"])
        self.assertEqual(({"风": 1}, ()), (got.gain, got.spend))

    def test_upgraded_version_replaces_the_plain_one(self):
        got = battle_data.marks(["【星鸣技】获得1枚地印记。\n憋足了气能强化星鸣技，获得2枚地印记。"])
        self.assertEqual({"地": 2}, got.gain)

    def test_situational_sections_do_not_count(self):
        """招架、闪避反击、合击不是想放就能放，不算进一轮里。"""
        got = battle_data.marks(["【精准防御】获得1枚风印记。\n【极限反击】消耗1枚风印记。\n【星结合击】获得1枚风印记。"])
        self.assertEqual(({}, ()), (got.gain, got.spend))

    def test_same_text_twice_counts_once(self):
        """被动升一档会整段再写一遍。"""
        text = "被挠痒痒时获得1枚风印记。"
        self.assertEqual({"风": 1}, battle_data.marks([text, text]).gain)

    def test_swap_kind(self):
        self.assertEqual("入场", self.person("阿扇").swap)
        self.assertEqual("留场", self.person("小旗").swap)
        self.assertEqual("", battle_data.swap(["【星鸣技】造成107%攻击力的风属性伤害。"]))

    def test_damage_follows_the_words_not_the_badge(self):
        """按技能实际打出的属性算：小图标写着风，可星携技打的是光；闪击和合击不算。"""
        share = self.person("阿扇").damage
        self.assertEqual({"风", "光"}, set(share))
        self.assertAlmostEqual(.8, share["风"])
        self.assertEqual({"木": 1.}, battle_data.damage_share(["没写伤害"], "木"), "一句伤害都没写就按主属性")

    def test_team_buffs(self):
        self.assertEqual({"风": 20.}, self.person("小旗").buffs)
        got = battle_data.buffs(["【星决技】喊一嗓子，全队木属性伤害与冰属性伤害提高21%。",
                                 "【星鸣技】给敌方贴「纸条」：受到的雷属性伤害提高7%，能叠加4层。", "【星携技】拍拍主控角色，攻击力提高9%。",
                                 "【普攻】敌方防御力降低12%。"])
        self.assertEqual({"木": 21., "冰": 21., "雷": 28., "攻击力": 9., "敌方防御": 12.}, got)

    def test_own_buffs_do_not_help_the_team(self):
        self.assertEqual({}, battle_data.buffs(["【星决技】自身攻击力提高23%。打中敌方时，自身火属性伤害提高13%。",
                                                "【星携技】全队套上护盾，挨打受到的伤害降低18%。"]))

    def test_buffs_for_one_move_are_not_general(self):
        """只加某一招、只加超限的，不能当成什么伤害都加。"""
        self.assertEqual({}, battle_data.buffs(["【星决技】全队星鸣技伤害提高31%。全队超限伤害提高22%。全队闪击伤害提高13%。"]))
        self.assertEqual({"重击伤害": 14., "伤害": 6.}, battle_data.buffs(["【星决技】全队重击伤害提高14%。全队伤害提高6%。"]))

    def test_named_effect_counts_once(self):
        """同一个效果好几招都能挂，不会叠着加。"""
        self.assertEqual({"防御穿透": 11.}, battle_data.buffs([
            "【重击】全队进入「亮堂」：防御穿透提高11%。", "【星鸣技】再来一次，全队进入「亮堂」：防御穿透提高11%。"]))

    def test_kibo_gives(self):
        kibo = battle_data.BattleData(sample()).kibo
        self.assertEqual({("印记", "风")}, set(kibo[901].gives))
        self.assertEqual({("增益", "光")}, set(kibo[902].gives))
        self.assertEqual({("印记", "风")}, set(kibo[906].gives))
        self.assertEqual({("增益", "通用")}, battle_data.kibo_gives(["唱支歌，提高友方全体攻击力。"]))
        self.assertEqual({("增益", "暗"), ("增益", "火")}, battle_data.kibo_gives(["使敌方受到的暗与火属性伤害提高1%。"]), "两种属性共用一个词")
        self.assertEqual({("增益", "通用")}, battle_data.kibo_gives(["撞一下，使敌方架势被破坏效率提高。"]))
        self.assertEqual(set(), battle_data.kibo_gives(["提高自身攻击力。友方全体受治疗效果提高12%。"]))


class PartTest(unittest.TestCase):
    """六项分，一项一项单独看。"""

    def setUp(self):
        self.data = battle_data.BattleData(sample())
        self.stage = self.data.stages[501]

    def scorer(self, rows=None, stage=None, kibo=None):
        rows = rows or [{"id": i, "level": 60} for i in range(1, 7)]
        return team.Scorer(rosters.from_dict({"characters": rows, "kibo": kibo}, self.data), stage or self.stage, self.data)

    def test_every_part_is_there_with_a_reason(self):
        got = self.scorer().team((1, 2, 3))
        self.assertEqual(list(team.PARTS), list(got.parts))
        for name, part in got.parts.items():
            self.assertTrue(part.reason.strip(), name)
            self.assertNotIn("\n", part.reason)
        self.assertAlmostEqual(got.total, sum(p.points for p in got.parts.values()))

    def test_restraint(self):
        """风克木、怕雷；主力的分量比辅助重。"""
        good = self.scorer().restraint((1, 2, 3), 1)
        bad = self.scorer(stage=self.data.stages[503]).restraint((1, 2, 5), 1)
        self.assertGreater(good.points, 15)
        self.assertLess(bad.points, -5)
        self.assertIn("克制大木桩（木）", good.reason)
        self.assertIn("被电线杆（雷）克制", bad.reason)
        weak_support = self.scorer(stage=self.data.stages[503]).restraint((2, 3, 5), 5).points
        weak_main = self.scorer(stage=self.data.stages[503]).restraint((1, 3, 4), 1).points
        self.assertGreater(weak_support, weak_main)

    def test_big_enemy_weighs_more(self):
        """一个首领比四只小怪分量重：首领怕光、小怪怕风时，光更划算。"""
        raw = sample()
        raw["restraint"] = {"风": {"火": 2500}, "光": {"冰": 2500}}
        raw["enemies"] += [{"id": 91, "name": "冰首领", "rank": "首领", "elements": ["冰"], "stance": False},
                           {"id": 92, "name": "火小怪", "rank": "小怪", "elements": ["火"], "stance": False}]
        raw["stages"].append({"id": 599, "name": "混编", "kind": "委托", "level": 60, "advice": [], "enemies": [[91, 1], [92, 4]]})
        data = battle_data.BattleData(raw)
        self.assertGreater(team.matchup(data, data.stages[599], {"光": 1.}), team.matchup(data, data.stages[599], {"风": 1.}))

    def test_profession_needs_someone_to_deal_damage(self):
        s = self.scorer()
        self.assertLess(s.profession((2, 3, 6), 2).points, s.profession((1, 2, 3), 1).points - 40)
        self.assertIn("没有输出", s.profession((2, 3, 6), 2).reason)

    def test_two_mains_fight_for_the_floor(self):
        s = self.scorer(stage=self.data.stages[505])
        self.assertLess(s.profession((1, 5, 6), 1).points, s.profession((1, 2, 6), 1).points)

    def test_breaker_only_matters_with_a_stance_bar(self):
        with_bar = self.scorer().profession((1, 2, 4), 1)
        without = self.scorer(stage=self.data.stages[505]).profession((1, 2, 4), 1)
        self.assertGreater(with_bar.points, without.points + 5)
        self.assertIn("架势", with_bar.reason)
        self.assertNotIn("架势", without.reason)

    def test_buff_must_fit_the_main(self):
        """给风伤加成的辅助，跟着风系主力才有用。"""
        s = self.scorer(stage=self.data.stages[505])
        self.assertGreater(s.profession((1, 2, 6), 1).points, s.profession((2, 5, 6), 5).points)
        self.assertIn("小旗的加成大半对不上主力", s.profession((2, 5, 6), 5).reason)
        self.assertIn("回声的加成主力用得上", s.profession((2, 5, 6), 5).reason)

    def test_marks_connect(self):
        """有人叠、有人用才加分；靠印记打伤害的角色吃不饱要扣分，缺哪一种要说出来。"""
        s = self.scorer()
        both, wind_only, nobody = s.marks((1, 2, 3), 1), s.marks((1, 2, 4), 1), s.marks((2, 3, 6), 2)
        self.assertGreater(both.points, 0)
        self.assertIn("叠得够", both.reason)
        self.assertLess(wind_only.points, 0)
        self.assertIn("缺 3 枚光印记", wind_only.reason)
        self.assertEqual(0, nobody.points)
        self.assertIn("没人用", nobody.reason)

    def test_marks_are_not_spent_twice(self):
        """自己叠出来 1 枚，只能抵 1 枚的消耗。"""
        part = self.scorer().marks((1,), 1)
        self.assertIn("要用 7 枚印记，只叠得出 1 枚", part.reason)
        self.assertAlmostEqual(team.WEIGHTS["用上一枚印记"] + 6 * team.WEIGHTS["缺一枚印记"], part.points)

    def test_either_or_shortage_names_both(self):
        """二选一的印记不够时，两种都要说，不能只报其中一种。"""
        self.assertIn("缺 2 枚地或木印记", self.scorer().marks((4,), 4).reason)

    def test_holding_marks(self):
        s = self.scorer()
        self.assertGreater(s.marks((3, 5), 5).points, 0, "灯灯叠的光印记够雷子留着用")
        self.assertLess(s.marks((2, 5), 5).points, 0)

    def test_copied_mark_needs_something_to_copy(self):
        s = self.scorer()
        self.assertGreater(s.marks((1, 6), 1).points, s.marks((1,), 1).points)
        self.assertEqual(s.marks((4,), 4).points, s.marks((4, 6), 4).points, "没人先叠，复制不出来")

    def test_swap(self):
        s = self.scorer()
        self.assertEqual(team.WEIGHTS["切人联动"], s.swap((1, 2, 3), 1).points)
        self.assertEqual(0, s.swap((1, 4, 5), 1).points)
        self.assertIn("入场", s.swap((1, 4, 5), 1).reason)

    def test_training_follows_the_level_gap(self):
        def points(level):
            return self.scorer([{"id": i, "level": level} for i in (1, 2, 3)]).training((1, 2, 3), 1).points
        self.assertAlmostEqual(0, points(60), 3)
        self.assertLess(points(50), points(59))
        self.assertLess(points(59), points(60))
        self.assertAlmostEqual(0, points(80), 3, msg="大家都超过关卡等级就是够打，不再往上加")

    def test_training_is_mostly_about_the_main(self):
        def points(**low):
            return self.scorer([{"id": i, "level": low.get(f"n{i}", 60)} for i in (1, 2, 3)]).training((1, 2, 3), 1).points
        self.assertLess(points(n1=30), points(n2=30))
        self.assertGreater(points(n1=80), points(n2=80), "多出来的等级也是给主力更值")

    def test_training_names_who_is_too_low(self):
        rows = [{"id": 1, "level": 60}, {"id": 2, "level": 35}, {"id": 3, "level": 60}]
        self.assertIn("小旗低 25 级", self.scorer(rows).training((1, 2, 3), 1).reason)
        self.assertIn("主力低 25 级", self.scorer([rows[0] | {"level": 35}] + rows[2:]).training((1, 3), 1).reason)

    def test_unknown_training_is_not_zero(self):
        """没填就按其他角色的中间值估，并且说出来。"""
        s = self.scorer([{"id": 1, "level": 60}, {"id": 2, "level": 60}, {"id": 3}])
        part = s.training((1, 2, 3), 1)
        self.assertAlmostEqual(0, part.points, 3)
        self.assertIn("灯灯", part.reason)
        self.assertIn("没填", part.reason)
        full = {"level": 60, "skills": {"普攻": 8}, "spirit": 70, "gear": 12}
        rows = [{"id": 1, "level": 60}] + [{"id": i} | full for i in (2, 3)]
        self.assertAlmostEqual(0, self.scorer(rows).training((1, 2, 3), 1).points, 3, "技能、灵子、装备没填也一样")
        nothing = self.scorer([{"id": 1}, {"id": 2}, {"id": 3}]).training((1, 2, 3), 1)
        self.assertEqual(0, nothing.points)
        self.assertIn("没填", nothing.reason)

    def test_skill_spirit_gear_and_rank_count(self):
        base = [{"id": 1, "level": 60, "skills": {"普攻": 4}, "spirit": 40, "gear": 6, "rank": 1}, {"id": 2, "level": 60, "skills": {"普攻": 4},
                "spirit": 40, "gear": 6, "rank": 1}, {"id": 3, "level": 60, "skills": {"普攻": 4}, "spirit": 40, "gear": 6, "rank": 1}]
        plain = self.scorer(base).training((1, 2, 3), 1).points
        for change in ({"skills": {"普攻": 10}}, {"spirit": 90}, {"gear": 15}, {"rank": 5}):
            self.assertGreater(self.scorer([base[0] | change] + base[1:]).training((1, 2, 3), 1).points, plain, change)

    def test_kibo_official_beats_same_kind_beats_none(self):
        def points(*kibo):
            return self.scorer(kibo=list(kibo)).kibo((1, 2, 4), 1).points
        self.assertGreater(points(901), points(906), "官方点名的比同类的好")
        self.assertGreater(points(906), 0, "官方推荐「风印记」这一类，别的风印记奇波也算")
        self.assertGreater(points(901, 902), points(901), "一只奇波只能给一个人带")
        self.assertGreater(points(904), 0)
        self.assertGreater(points(905), 0, "专属奇波")

    def test_kibo_with_the_same_name(self):
        """原始表里同名奇波可能有两个编号，玩家看到的是同一种：官方点名一个，另一个也算。"""
        raw = sample()
        raw["kibo"].append(raw["kibo"][0] | {"id": 900})
        self.data = battle_data.BattleData(raw)
        self.stage = self.data.stages[501]
        self.assertIn("（官方推荐）", self.scorer(kibo=[900]).kibo((1, 2, 4), 1).reason)
        self.assertEqual(900, rosters.from_dict({"kibo": ["风团子"]}, self.data).kibo[0].id)

    def test_kibo_not_filled(self):
        part = self.scorer(kibo=None).kibo((1, 2, 3), 1)
        self.assertEqual(0, part.points)
        self.assertIn("没填", part.reason)
        empty = self.scorer(kibo=[]).kibo((1, 2, 3), 1)
        self.assertEqual(0, empty.points)
        self.assertNotIn("没填", empty.reason)

    def test_parts_work_without_a_stage(self):
        s = team.Scorer(rosters.from_dict({"characters": [{"id": i} for i in (1, 2, 3)]}, self.data), None, self.data)
        got = s.team((1, 2, 3))
        self.assertEqual(0, got.parts["克制"].points)
        self.assertIn("没有这一关", got.parts["克制"].reason)


class RecommendTest(unittest.TestCase):
    def setUp(self):
        self.data = battle_data.BattleData(sample())
        self.stage = self.data.stages[501]

    def roster(self, *rows, kibo=None):
        return rosters.from_dict({"characters": [r if isinstance(r, dict) else {"id": r, "level": 60} for r in rows], "kibo": kibo}, self.data)

    def test_top_three(self):
        got = team.recommend(self.roster(1, 2, 3, 4, 5, 6), self.stage, self.data)
        self.assertEqual(3, len(got.teams))
        self.assertEqual({"阿扇", "小旗", "灯灯"}, set(got.teams[0].names), "风系主力，风光印记都有人叠")
        self.assertEqual("阿扇", got.teams[0].lead)
        self.assertEqual("阿扇", got.teams[0].order[-1], "主力最后上，前面的人先叠印记")
        totals = [t.total for t in got.teams]
        self.assertEqual(sorted(totals, reverse=True), totals)
        for t in got.teams:
            self.assertTrue(t.reason)
        self.assertEqual((), got.missing)

    def test_low_level_perfect_counter_loses(self):
        """克制再好，1 级的主力也打不动 60 级的关。"""
        got = team.recommend(self.roster({"id": 1, "level": 1}, 2, 3, 4, 5, 6), self.stage, self.data)
        self.assertNotEqual("阿扇", got.teams[0].lead)

    def test_input_order_does_not_matter(self):
        rows = [1, 2, 3, 4, 5, 6, 7]
        want = [t.names for t in team.recommend(self.roster(*rows), self.stage, self.data).teams]
        for seed in range(6):
            random.Random(seed).shuffle(rows)
            self.assertEqual(want, [t.names for t in team.recommend(self.roster(*rows), self.stage, self.data).teams])

    def test_ties_go_to_the_smaller_ids(self):
        """两个人数值一模一样时，排在前面的永远是编号小的。"""
        raw = sample()
        raw["characters"].append(raw["characters"][1] | {"id": 8, "name": "小幡"})
        data = battle_data.BattleData(raw)
        for rows in ((8, 2, 1, 3), (3, 1, 2, 8)):
            roster = rosters.from_dict({"characters": [{"id": i, "level": 60} for i in rows]}, data)
            got = [t for t in team.recommend(roster, data.stages[501], data).teams if {1, 3} <= set(t.members)]
            self.assertEqual([(1, 2, 3), (1, 3, 8)], [t.members for t in got])
            self.assertEqual(got[0].total, got[1].total)

    def test_close_scores_are_told(self):
        """权重是估的，差一两分说明不了什么：照实说差不多，别让人以为第一名一定最强。"""
        raw = sample()
        raw["characters"].append(raw["characters"][1] | {"id": 8, "name": "小幡"})
        data = battle_data.BattleData(raw)
        roster = rosters.from_dict({"characters": [{"id": i, "level": 60} for i in (1, 2, 3, 8)]}, data)
        got = team.recommend(roster, data.stages[501], data)
        self.assertEqual(got.teams[0].total, got.teams[1].total)
        self.assertIn("前 2 队", got.note)
        self.assertEqual(got.note, got.to_dict()["note"])
        apart = team.recommend(self.roster(1, 2, 3, {"id": 4, "level": 1}), self.stage, self.data)
        self.assertGreater(apart.teams[0].total, apart.teams[1].total + 10)
        self.assertEqual("", apart.note)
        self.assertEqual("", team.recommend(self.roster(1, 2, 3), self.stage, self.data).note)

    def test_two_versions_of_the_hero_are_one_person(self):
        """主角男女两版名字一样、是同一个人：不能同队，也不该占掉两个名次。练得高的那个算数。"""
        roster = self.roster(1, 2, {"id": 6, "level": 40}, {"id": 7, "level": 60})
        got = team.recommend(roster, self.stage, self.data)
        self.assertEqual([(1, 2, 7)], [t.members for t in got.teams])

    def test_not_enough_people(self):
        three = team.recommend(self.roster(1, 2, 3), self.stage, self.data)
        self.assertEqual(1, len(three.teams))
        two = team.recommend(self.roster(1, 2), self.stage, self.data)
        self.assertEqual([2], [len(t.names) for t in two.teams])
        self.assertIn("只有 2 个角色", "".join(two.missing))
        one = team.recommend(self.roster(3), self.stage, self.data)
        self.assertEqual(["灯灯"], list(one.teams[0].names))
        none = team.recommend(self.roster(), self.stage, self.data)
        self.assertEqual(((), True), (none.teams, "还没填" in "".join(none.missing)))

    def test_no_data(self):
        got = team.recommend(self.roster(1, 2, 3), self.stage, None)
        self.assertEqual((), got.teams)
        self.assertEqual(("本机没有战斗资料",), got.missing)

    def test_no_stage(self):
        got = team.recommend(self.roster(1, 2, 3, 4), None, self.data)
        self.assertEqual(3, len(got.teams))
        self.assertIn("没有这一关", "".join(got.missing))

    def test_half_known_stage(self):
        """敌人不认识、世界首领没选难度：照样给队伍，说清楚哪一项没算。"""
        strange = self.data.custom_stage([("没见过的怪", 2)], level=60)
        self.assertIn("没有没见过的怪的资料", "".join(team.recommend(self.roster(1, 2, 3), strange, self.data).missing))
        boss = team.recommend(self.roster(1, 2, 3), self.data.stages[504], self.data)
        self.assertIn("先选世界难度", "".join(boss.missing))
        self.assertEqual((), team.recommend(self.roster(1, 2, 3), self.data.stages[504].at(difficulty=2), self.data).missing)

    def test_unknown_levels_are_told(self):
        got = team.recommend(self.roster({"id": 1}, 2, {"id": 3}), self.stage, self.data)
        said = "".join(got.teams[0].unsure)
        self.assertIn("阿扇、灯灯没填等级", said)
        self.assertNotIn("小旗", said)
        self.assertIn("没填技能等级、灵子等级、装备强化，没算进来", said)
        full = {"id": 1, "level": 60, "skills": {"普攻": 5}, "spirit": 50, "gear": 9}
        some = team.recommend(self.roster(full, {"id": 2, "level": 60, "spirit": 40}, 3), self.stage, self.data).teams[0].unsure
        self.assertEqual(("小旗没填技能等级、装备强化，灯灯没填技能等级、灵子等级、装备强化，先按其他角色的中间值算",), some)

    def test_headline_says_why_and_what_to_watch(self):
        """一句话说清为什么是这队；练度太低、缺印记这类短板也要带上。"""
        good = team.recommend(self.roster(1, 2, 3), self.stage, self.data).teams[0].reason
        for words in ("阿扇当主力", "克制大木桩", "印记叠得够"):
            self.assertIn(words, good)
        self.assertNotIn("要注意", good)
        weak = team.recommend(self.roster({"id": 1, "level": 40}, 4), self.stage, self.data).teams[0].reason
        self.assertIn("要注意", weak)
        self.assertIn("低 20 级", weak)

    def test_characters_missing_from_data_are_told(self):
        """名单是旧版本存的，新资料里没有这个编号：跳过，并且说出来。"""
        old = rosters.Roster((rosters.OwnedCharacter(999, "搬走的人"), rosters.OwnedCharacter(1, "阿扇")))
        got = team.recommend(old, self.stage, self.data)
        self.assertIn("搬走的人", "".join(got.missing))
        self.assertEqual(1, len(got.teams))

    def test_what_is_lacking_names_a_role_not_a_person(self):
        """只说缺哪种位置，不提名单以外的角色：不能变成劝人去抽。"""
        got = team.recommend(self.roster(1, 2, 3), self.stage, self.data)
        words = json.dumps(got.to_dict(), ensure_ascii=False)
        self.assertIn("破坏", "".join(got.teams[0].lacks))
        for name in ("石头哥", "雷子", "回声"):
            self.assertNotIn(name, words)
        for word in PAID:
            self.assertNotIn(word, words)

    def test_wild_kibo_can_be_suggested(self):
        """奇波能自己去抓、去孵，所以能提名字，顺带说去哪；弄不到的不提，已经有的也不提。"""
        got = "".join(team.recommend(self.roster(1, 2, 3, kibo=[]), self.stage, self.data).teams[0].lacks)
        self.assertIn("风团子", got)
        self.assertIn("可前往风车坡寻找", got)
        self.assertNotIn("灯团子", got)
        self.assertNotIn("风团子", "".join(team.recommend(self.roster(1, 2, 3, kibo=[901]), self.stage, self.data).teams[0].lacks))

    def test_only_the_three_can_be_picked(self):
        got = team.recommend(self.roster(1, 2, 3, 4, 5, 6), self.stage, self.data)
        self.assertEqual(got.teams[1], got.pick(2))
        for bad in (0, 4, -1, "1", None, True):
            with self.assertRaises(ValueError):
                got.pick(bad)

    def test_to_dict_is_plain_json(self):
        got = team.recommend(self.roster(1, 2, 3, 4, kibo=[901, 902]), self.stage, self.data).to_dict()
        self.assertEqual(got, json.loads(json.dumps(got, ensure_ascii=False)))
        first = got["teams"][0]
        self.assertEqual(list(team.PARTS), [p["name"] for p in first["parts"]])
        self.assertEqual(1, first["rank"])
        self.assertIn("木桩大会", got["stage"])

    def test_same_input_same_answer(self):
        def words():
            roster = self.roster(1, 2, 3, 4, 5, 6, kibo=[901, 902, 906, 904])
            return json.dumps(team.recommend(roster, self.stage, self.data).to_dict(), ensure_ascii=False)
        self.assertEqual(words(), words())


REAL = battle_data.load()


@unittest.skipUnless(REAL, "本机没有战斗资料")
class RealDataTest(unittest.TestCase):
    """拿本机资料核对规则站不站得住。这里不写任何游戏里的名字和数字。"""

    @classmethod
    def setUpClass(cls):
        cls.people = [{"id": i, "level": 60} for i in REAL.characters]
        cls.roster = rosters.from_dict({"characters": cls.people, "kibo": list(REAL.kibo)}, REAL)

    def need(self, have):
        """官方写的推荐属性、试炼队，只有本机从游戏里取的资料有；随软件带的数据包不带，拿来核对打分的这几条就不跑。"""
        if not have:
            self.skipTest("这份资料里没有官方写的这一样")

    def test_restraint_agrees_with_official_advice(self):
        """官方给危机讨伐写了推荐属性：正好是照克制表对首领算出来大于 1 的那几种。"""
        self.need(any(stage.advice for stage in REAL.stages.values()))
        checked = 0
        for stage in REAL.stages.values():
            boss = [e for e in stage.enemies if e.rank == "首领"]
            if not stage.advice or not boss:
                continue
            checked += 1
            self.assertEqual(set(stage.advice), {e for e in battle_data.ELEMENTS if REAL.restraint(e, boss[0].elements) > 1}, stage.id)
        self.assertGreater(checked, 40)

    def test_swap_kind_matches_the_table(self):
        for person in REAL.characters.values():
            self.assertEqual(person.table_swap, person.swap, person.id)

    def test_everyone_has_facts(self):
        for person in REAL.characters.values():
            self.assertAlmostEqual(1, sum(person.damage.values()), 6)
            marks = person.marks
            self.assertTrue(marks.gain or marks.spend or marks.hold or marks.copy, person.id)
            self.assertLessEqual(max(marks.gain.values(), default=0), 9, person.id)

    def test_kibo_kinds_match_official_ones(self):
        """官方给推荐奇波分了类。照描述抽出来的类别应当对得上九成。"""
        named = {(kind, i) for p in REAL.characters.values() for kind, i in p.kibo if i in REAL.kibo}
        good = [1 for kind, i in named if battle_data.kind_of(kind) & REAL.kibo[i].gives]
        self.assertGreaterEqual(len(good) / len(named), .9)

    def test_official_trial_teams_rank_high(self):
        """官方给角色试炼配的三人队，在全部组合里多数应当靠前。等级都一样，不看关卡。"""
        self.need(REAL.trial_teams)
        scorer = team.Scorer(rosters.from_dict({"characters": self.people}, REAL), None, REAL)
        everyone = [t for t in combinations(sorted(REAL.characters), 3) if len({REAL.characters[i].name for i in t}) == 3]
        order = {t: k for k, t in enumerate(sorted(everyone, key=lambda t: -scorer.team(t).total))}
        places = sorted(order[tuple(sorted(t))] / len(everyone) for t in REAL.trial_teams)
        self.assertGreater(len(places), 15)
        self.assertLess(places[len(places) // 2], .15, places)
        self.assertGreaterEqual(sum(p < .3 for p in places) / len(places), .8, places)

    def test_official_advice_shows_up_in_the_first_team(self):
        """角色齐、等级一样时，首选队伍的主力大多打得出官方推荐的属性。"""
        self.need(any(stage.advice for stage in REAL.stages.values()))
        hit = total = 0
        for stage in REAL.stages.values():
            if stage.advice and stage.level == 60:
                lead = REAL.character(team.recommend(self.roster, stage, REAL).teams[0].lead)
                total += 1
                hit += max(lead.damage, key=lead.damage.get) in stage.advice
        self.assertGreaterEqual(hit / total, .8)

    def test_every_stage_gives_three_teams_in_time(self):
        slowest = 0
        for stage in list(REAL.stages.values())[::12]:
            began = time.perf_counter()
            got = team.recommend(self.roster, stage, REAL)
            slowest = max(slowest, time.perf_counter() - began)
            self.assertEqual(3, len(got.teams), stage.id)
            words = json.dumps(got.to_dict(), ensure_ascii=False)
            for word in PAID:
                self.assertNotIn(word, words)
        self.assertLess(slowest, 1.)


if __name__ == "__main__":
    unittest.main()
