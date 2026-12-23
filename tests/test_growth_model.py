"""现状、目标、库存的录入：填对了能建出来，填错了要说清哪里不对。"""
import unittest

from src.kibo.growth import model as M
from tests.test_growth_data import FANG, GOLD, RED1, sample


def request(goals=(), **kw):
    return M.read_request({"goals": list(goals), **kw}, sample())


def hero(now=None, goal=None, **kw):
    return {"kind": "hero", "name": "阿木", "now": now or {}, "goal": goal or {"level": 2}, **kw}


class Reading(unittest.TestCase):
    def problems(self, *goals, **kw):
        with self.assertRaises(M.BadInput) as caught:
            request(goals, **kw)
        self.assertEqual(str(caught.exception), "\n".join(caught.exception.problems))
        return caught.exception.problems

    def test_hero(self):
        got = request([hero({"level": "3", "exp": 20, "rank": 1, "filled": [1, 5]}, {"level": 8, "rank": 2, "skills": {"小招": 4}})]).goals[0]
        self.assertEqual((got.kind, got.key, got.name), ("hero", "1", "阿木"))
        self.assertEqual((got.now.level, got.now.exp, got.now.rank, got.now.filled), (3, 20, 1, frozenset({0, 4})))
        self.assertEqual((got.want.level, got.want.rank, got.want.skills), (8, 2, ((1, 4),)))

    def test_missing_now_means_brand_new(self):
        got = request([{"kind": "角色", "name": "阿木", "goal": {"level": 5}}]).goals[0]
        self.assertEqual((got.now.level, got.now.rank, got.now.filled), (1, 1, frozenset()))
        self.assertEqual((got.want.level, got.want.rank), (5, 1))     # 目标没提的就是保持现状

    def test_filled_number_means_first_slots(self):
        self.assertEqual(request([hero({"filled": 3})]).goals[0].now.filled, frozenset({0, 1, 2}))

    def test_soul_gear_kibo(self):
        got = request([
            {"kind": "soul", "name": "木牌", "now": {"level": 5}, "goal": {"level": 9}},
            {"kind": "gear", "name": "铁剑", "now": {"level": 1}, "goal": {"level": 3, "star": 2}},
            {"kind": "kibo", "name": "小鸟", "now": {"level": 2, "source": "1-2", "potential": {"攻": 2}, "factors": ["勇气·二"]},
             "goal": {"level": 6, "form": "神鸟", "source": 3, "potential": {"攻": 4}, "factors": ["勇气·一"]}}]).goals
        self.assertEqual((got[0].now.rank, got[0].want.rank), (2, 3))     # 没填突破就按等级推
        self.assertEqual((got[1].want.level, got[1].want.star), (3, 2))
        self.assertEqual((got[2].now.source, got[2].want.source), (2, 3))
        self.assertEqual((got[2].now.form, got[2].want.form), ("501", "503"))
        self.assertEqual((got[2].now.potential, got[2].want.potential), ({"攻": 2}, {"攻": 4}))
        self.assertEqual((got[2].now.factors, got[2].want.factors), (("62",), ("61",)))

    def test_stock_and_player(self):
        got = request([hero()], stock={"铜板": 1200, "3:11": "4"}, player={"level": 12, "story": 1}, options={"per_day": 200, "fuel": 90})
        self.assertEqual(got.stock, {GOLD: 1200, RED1: 4})
        self.assertEqual((got.level, got.story, got.options.per_day, got.options.fuel), (12, 1, 200, 90))
        plain = request([hero()])
        self.assertEqual((plain.stock, plain.level, plain.options.per_day), ({}, None, 240))   # 360 秒回 1 点，一天 240

    def test_story_by_label(self):
        """主线打到哪，填第几关或者「1-1」这种编号都行。"""
        self.assertEqual(request([hero()], player={"story": "1-1"}).story, 1)
        self.assertEqual(request([hero()], player={"story": 0}).story, 0)
        self.assertIn("没有「9-9」这一关", self.problems(hero(), player={"story": "9-9"})[0])

    def test_numbers_out_of_range(self):
        self.assertEqual(self.problems(hero({"level": 130})), ["阿木 现在的等级：130 不对，要在 1 到 10 之间"])
        self.assertIn("目标的石阶：4 不对，要在 1 到 3 之间", self.problems(hero(goal={"rank": 4}))[0])
        self.assertIn("现在的经验：100 不对，要在 0 到 99 之间", self.problems(hero({"exp": 100}))[0])
        self.assertIn("目标的星级：3 不对", self.problems({"kind": "gear", "name": "铁剑", "goal": {"star": 3}})[0])

    def test_not_a_number(self):
        for value in ("很高", 3.5, True, None, [3]):
            with self.subTest(value=value):
                self.assertIn("要填整数", self.problems(hero({"level": value}))[0])

    def test_every_problem_is_listed(self):
        found = self.problems(hero({"level": 0}, {"skills": {"绝招": 3}}), {"kind": "gear", "name": "木剑", "goal": {"level": 1}},
                              stock={"铜板": -1, "金币": 3})
        self.assertEqual(len(found), 5)
        self.assertTrue(any("没有叫「绝招」的技能，能填的有：平砍、小招、大招、换人招" in p for p in found), found)
        self.assertTrue(any("第 2 个目标：没有叫「木剑」的装备" in p for p in found), found)
        self.assertTrue(any("库存「铜板」：-1 不对，不能是负数" in p for p in found), found)
        self.assertTrue(any("库存：没有叫「金币」的材料" in p for p in found), found)

    def test_unknown_fields(self):
        self.assertIn("不认识「等级」，能填的有：level", self.problems(hero({"等级": 3}))[0])
        self.assertIn("不认识「speed」", self.problems(hero(), options={"speed": 1})[0])
        self.assertIn("种类「宠物」不对，能填的有：角色、灵子、装备、奇波", self.problems({"kind": "宠物", "name": "x", "goal": {}})[0])

    def test_goal_has_no_exp(self):
        """目标只到整级。填了经验却不理会，会让人以为算进去了。"""
        for kind, name in (("hero", "阿木"), ("soul", "木牌"), ("kibo", "小鸟")):
            self.assertIn("不认识「exp」", self.problems({"kind": kind, "name": name, "goal": {"level": 3, "exp": 5}})[0])

    def test_hero_has_no_breakthrough(self):
        self.assertIn("角色没有突破，等级上限只看冒险等级；石阶请填 rank", self.problems(hero({"突破": 2}))[0])

    def test_contradictions(self):
        self.assertIn("石阶 3 至少要 8 级，现在填的是 5 级", self.problems(hero({"level": 5, "rank": 3}))[0])
        self.assertIn("突破 1 最高 4 级，现在填的是 6 级", self.problems({"kind": "soul", "name": "木牌", "now": {"level": 6, "rank": 1}, "goal": {"level": 7}})[0])
        self.assertIn("进化不到", self.problems({"kind": "kibo", "name": "神鸟", "goal": {"form": "小鸟"}})[0])

    def test_same_thing_twice(self):
        self.assertIn("阿木 填了两次", self.problems(hero(), hero())[0])

    def test_two_of_a_kind(self):
        """同一种装备、奇波、灵子可以有好几个，各练各的；角色只有一个。"""
        sword = {"kind": "gear", "name": "铁剑", "goal": {"level": 1}}
        bird = {"kind": "kibo", "name": "小鸟", "goal": {"level": 3}}
        got = request([sword, sword, bird, bird])
        self.assertEqual([goal.name for goal in got.goals], ["铁剑", "铁剑", "小鸟", "小鸟"])

    def test_empty(self):
        self.assertIn("一个目标都没填", self.problems()[0])
        self.assertIn("没写目标", self.problems({"kind": "hero", "name": "阿木", "now": {}})[0])
        for raw in (None, [], "x"):
            with self.assertRaises(M.BadInput):
                M.read_request(raw, sample())

    def test_options(self):
        got = request([hero()], options={"start": "2026-12-22", "skip": ["首领·石像 三", "weekly:1"], "max_recommend": 70, "farm_free": True})
        self.assertEqual(got.options.weekday, 2)       # 2026-12-22 是周二
        self.assertEqual(got.options.skip, frozenset({"boss:3", "weekly:1"}))
        self.assertIn("没有叫「石像」的副本", self.problems(hero(), options={"skip": ["石像"]})[0])
        self.assertIn("日期", self.problems(hero(), options={"start": "明天"})[0])

    def test_weekly_tickets_only_for_known_ones(self):
        got = request([hero()], options={"weekly": {"票根": 2}})
        self.assertEqual(got.options.weekly, {"10:9": 2})
        self.assertIn("一周最多 3", self.problems(hero(), options={"weekly": {"票根": 5}})[0])
        self.assertIn("不是每周限次的票", self.problems(hero(), options={"weekly": {FANG: 5}})[0])


if __name__ == "__main__":
    unittest.main()
