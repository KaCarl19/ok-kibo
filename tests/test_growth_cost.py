"""从现状到目标要多少材料。每个数字都能对着样本资料手算出来。"""
import unittest

from src.kibo.growth import cost as C
from src.kibo.growth.model import read_request
from tests.test_growth_data import BLUE, BRAVE, ECHO, FANG, FIRE, GOLD, GRIT, PLUME, POWER, RED1, RED2, RED3, SAP, SHINE, STONE, SWORD, sample

DATA = sample()


def cost(kind, name, now, goal, data=DATA):
    request = read_request({"goals": [{"kind": kind, "name": name, "now": now, "goal": goal}]}, data)
    return C.cost_of(request.goals[0], data)


class HeroCost(unittest.TestCase):
    def test_level_only(self):
        got = cost("hero", "阿木", {"level": 3, "exp": 20}, {"level": 8})
        # 300+400+500+600+700-20 = 2480，经验道具最小一个 100，要喂 2500；每点经验 0.2 铜板
        self.assertEqual(got.total, {"exp:hero": 2500, GOLD: 500})
        self.assertEqual(got.player, 10)
        self.assertEqual([part for part, _ in got.parts], ["等级 3→8"])

    def test_rank_needs_every_slot_of_the_ranks_below(self):
        got = cost("hero", "阿木", {"level": 5, "rank": 1, "filled": [1, 2]}, {"rank": 2})
        self.assertEqual(got.total, {BLUE: 1, RED1: 1, RED2: 1, GOLD: 1000 + 100 + 100 + 200, FIRE: 2 + 2 + 4})
        full = cost("hero", "阿木", {"level": 5, "rank": 1, "filled": [1, 2]}, {"rank": 2, "filled": 5})
        self.assertEqual(full.total, {BLUE: 2, RED1: 3, RED2: 3, GOLD: 1400 + 200 * 2 + 100 * 3, FIRE: 8 + 4 * 2 + 2 * 3})

    def test_filled_slots_in_the_same_rank(self):
        got = cost("hero", "阿木", {"filled": [1]}, {"filled": [1, 5]})
        self.assertEqual(got.total, {RED2: 1, GOLD: 200, FIRE: 4})

    def test_one_skill_takes_the_shortest_way(self):
        """小招：第一阶两格各加 1，第二阶第一格加 2。到 2 级只要赋予一格，到 4 级要先临阶。"""
        self.assertEqual(cost("hero", "阿木", {"level": 5}, {"skills": {"小招": 2}}).total, {BLUE: 1, GOLD: 100, FIRE: 2})
        got = cost("hero", "阿木", {"level": 5}, {"skills": {"小招": 4}})
        first = {RED1: 3, BLUE: 1, RED2: 1}
        self.assertEqual(got.total, {**first, RED2: 2, GOLD: 1000 + 400 + 200 + 200, FIRE: 8 + 4 + 4})
        self.assertEqual((got.want.rank, got.want.filled), (2, frozenset({0})))

    def test_skill_already_there(self):
        got = cost("hero", "阿木", {"level": 5, "rank": 2}, {"skills": {"小招": 3}})
        self.assertEqual(got.total, {})
        self.assertTrue(any("已经达到" in note for note in got.notes), got.notes)

    def test_skill_counts_slots_already_filled(self):
        """小招的第二格先赋予了：已经是 2 级，不能再叫人去赋予第一格。"""
        self.assertEqual(cost("hero", "阿木", {"level": 5, "filled": [5]}, {"skills": {"小招": 2}}).total, {})
        self.assertEqual(cost("hero", "阿木", {"level": 5, "filled": [5]}, {"skills": {"小招": 3}}).total, {BLUE: 1, GOLD: 100, FIRE: 2})

    def test_two_skills_share_the_way(self):
        got = cost("hero", "阿木", {"level": 5}, {"skills": {"小招": 4, "平砍": 2}})
        self.assertEqual((got.want.rank, got.want.filled), (2, frozenset({0})))    # 平砍 2 级在第一阶就有了
        got = cost("hero", "阿木", {"level": 5}, {"skills": {"小招": 4, "大招": 2}})
        self.assertEqual((got.want.rank, got.want.filled), (2, frozenset({0, 1})))

    def test_rank_pulls_the_level_up(self):
        """石阶 3 要 8 级，等级目标没写够就一起提上去，并说一声。"""
        got = cost("hero", "阿木", {"level": 5, "rank": 2}, {"rank": 3})
        self.assertEqual(got.want.level, 8)
        self.assertEqual(got.total["exp:hero"], 500 + 600 + 700)
        self.assertEqual(got.total[FANG], 1)
        self.assertTrue(any("石阶 3 要 8 级" in note for note in got.notes), got.notes)
        self.assertNotIn(RED3, got.total)

    def test_lower_goal_costs_nothing(self):
        got = cost("hero", "阿木", {"level": 8, "rank": 2}, {"level": 5, "rank": 1})
        self.assertEqual(got.total, {})
        self.assertTrue(any("目标 5 级比现在的 8 级低" in note for note in got.notes), got.notes)
        self.assertTrue(any("目标石阶 1 比现在的 2 低" in note for note in got.notes), got.notes)


class OtherCosts(unittest.TestCase):
    def test_soul(self):
        got = cost("soul", "木牌", {"level": 5, "exp": 50}, {"level": 9})
        self.assertEqual(got.total, {"exp:hero": 1400, GOLD: 280 + 800})      # 1350 进位到 1400
        self.assertEqual(got.player, 20)
        self.assertEqual(cost("soul", "木牌", {"level": 4}, {"rank": 2}).total, {GOLD: 500})

    def test_soul_rank_pulls_the_level_up(self):
        """只写「突破到 3」：要先到 7 级，等级一起算上，不用玩家自己查。和角色临阶一样。"""
        got = cost("soul", "木牌", {}, {"rank": 3})
        self.assertEqual((got.want.level, got.want.rank), (7, 3))
        self.assertEqual(got.total, {"exp:hero": 1200, GOLD: 240 + 500 + 800})
        self.assertIn("等级一起算到 7 级", got.notes[0])
        self.assertEqual(cost("soul", "木牌", {}, {"level": 5, "rank": 3}).total, got.total)
        self.assertEqual(cost("soul", "木牌", {"level": 8}, {"rank": 3}).total, {})

    def test_gear(self):
        got = cost("gear", "铁剑", {"level": 1}, {"level": 3, "star": 2})
        self.assertEqual(got.total, {GRIT: 4, SHINE: 1, PLUME: 28, FIRE: 30, GOLD: 250 + 300, SWORD: 3})

    def test_kibo(self):
        got = cost("kibo", "小鸟", {"level": 2, "source": 2, "potential": {"攻": 2}},
                   {"level": 6, "form": "神鸟", "source": 3, "potential": {"攻": 4}, "factors": ["勇气·一", "勇气·二"]})
        self.assertEqual(got.total, {"exp:kibo": 1400, STONE: 1, SAP: 4, GOLD: 160, ECHO: 1, POWER: 2, BRAVE: 1})
        self.assertEqual(got.player, 10)
        self.assertTrue(any("勇气·二" in note and "突变" in note for note in got.notes), got.notes)

    def test_kibo_steps_pull_the_level_up(self):
        got = cost("kibo", "小鸟", {"level": 2, "source": 2}, {"form": "大鸟", "source": 3})
        self.assertEqual(got.want.level, 5)
        self.assertEqual(got.total["exp:kibo"], 200 + 300 + 400)

    def test_factor_already_there(self):
        self.assertEqual(cost("kibo", "小鸟", {"factors": ["勇气·一"]}, {"factors": ["勇气·一"]}).total, {})

    def test_total_of_several_goals(self):
        many = [cost("gear", "铁剑", {}, {"star": 1}), cost("soul", "木牌", {"level": 4}, {"rank": 2})]
        self.assertEqual(C.total(many), {SWORD: 1, GOLD: 600})


if __name__ == "__main__":
    unittest.main()
