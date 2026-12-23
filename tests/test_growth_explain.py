"""结果说成人话，和给 AI 通道用的结构化结果。"""
import json
import tempfile
import unittest

from src.kibo.growth import explain as E, plan_growth, schedule as P
from src.kibo.growth.model import read_request
from tests.test_growth_data import BLUE, BOX, FANG, FIRE, GLASS, GOLD, PLUME, RED1, TICKET, sample

DATA = sample()
HERO = {"kind": "hero", "name": "阿木", "now": {"level": 3}, "goal": {"level": 8, "rank": 2}}
SWORD = {"kind": "gear", "name": "铁剑", "goal": {"level": 1, "star": 1}}


def plan(*goals, stock=None, player=None, **options):
    return P.make_plan(read_request({"goals": list(goals), "stock": stock or {}, "player": player or {}, "options": options}, DATA), DATA)


class Text(unittest.TestCase):
    def test_says_everything_the_player_needs(self):
        text = E.to_text(plan(HERO, SWORD, stock={RED1: 1}, player={"level": 12}), DATA)
        for part in ("阿木：等级 3→8", "红石一", "去刷这些副本", "首领·石像 二 ×1（30 体力）", "按每天 240 体力", "不花体力", "鸟羽 差 8 个：野外的奇波：小鸟",
                     "主要卡在铁剑", "第 1 天"):
            self.assertIn(part, text)
        self.assertNotIn("exp:", text)
        self.assertNotRegex(text, r"\d+:\d+")           # 编号不给人看

    def test_skills_say_from_and_to(self):
        """技能写清从几级到几级；已经够了的不提。"""
        goal = {"kind": "hero", "name": "阿木", "now": {"level": 5, "filled": [2, 3]}, "goal": {"skills": {"平砍": 2, "小招": 3}}}
        text = E.to_text(plan(goal), DATA)
        self.assertIn("- 阿木：第 1 阶赋予 1 个刻石，小招 2→3\n", text)

    def test_nothing_to_do(self):
        text = E.to_text(plan({**HERO, "goal": {"level": 2}}), DATA)
        self.assertIn("什么都不用刷", text)
        self.assertNotIn("第 1 天", text)

    def test_locked_and_missing_level(self):
        got = plan({"kind": "hero", "name": "阿木", "now": {"level": 8, "rank": 3}, "goal": {"level": 10, "filled": [1]}},
                   stock={GOLD: 10 ** 6, FIRE: 99}, player={"level": 12, "story": 0})
        text = E.to_text(got, DATA)
        self.assertIn("红石三 差 1 个：要冒险等级 20", text)
        self.assertIn("冒险等级要到 20，现在是 12", text)
        self.assertIn("这份清单刷完还到不了目标", text)

    def test_unknown_level_is_mentioned(self):
        self.assertIn("没填冒险等级，先当副本都开了", E.to_text(plan(HERO), DATA))
        self.assertNotIn("没填冒险等级", E.to_text(plan(HERO, player={"level": 12}), DATA))

    def test_unproven_is_said(self):
        got = plan(HERO)
        got.proven, got.bound = False, got.stamina - 20
        self.assertIn("最多还能再省 20 体力", E.to_text(got, DATA))

    def test_bad_luck_only_when_it_matters(self):
        self.assertIn("手气差一些", E.to_text(plan({"kind": "gear", "name": "铁剑", "goal": {"star": 2}}, stock={GOLD: 999}), DATA))
        self.assertNotIn("手气差一些", E.to_text(plan({"kind": "hero", "name": "阿木", "goal": {"skills": {"平砍": 2}}}, stock={GOLD: 999, FIRE: 9}), DATA))

    def test_no_single_bottleneck(self):
        text = E.to_text(plan({"kind": "hero", "name": "阿木", "goal": {"skills": {"平砍": 2}}}, stock={FIRE: 9}), DATA)
        self.assertIn("没有哪一种材料单独卡住", text)
        self.assertNotIn("少 0 体力", text)

    def test_free_ways_come_first(self):
        """自己收集的材料：先说不花体力的来源，副本只提最划算的一个，不然一行写不下。"""
        more = {**DATA.part("stages")[5], "id": "story:2", "name": "主线 1-2", "label": "1-2", "drops": {FIRE: [50, 50, 50, 0]}}
        data = sample(stages=[*DATA.part("stages"), more])
        got = P.make_plan(read_request({"goals": [SWORD], "stock": {PLUME: 99}}, data), data)
        want = "野外的奇波；急的话刷主线 1-2：每次 50 个，30 体力，第一次不花体力"
        self.assertIn(f"- 火尘 差 10 个：{want}\n", E.to_text(got, data))
        self.assertEqual(E.to_dict(got, data)["gather"], [{"material": "火尘", "missing": 10, "ways": want.split("；")}])

    def test_long_lists_of_ways_are_cut(self):
        shops = [{"shop": f"第{n}家店", "make": PLUME, "count": 1, "use": {GLASS: n}, "stock": None, "per": "once", "player": 0} for n in range(1, 9)]
        data = sample(shops=shops)
        got = P.make_plan(read_request({"goals": [SWORD], "stock": {FIRE: 99}}, data), data)
        ways = E.to_dict(got, data)["gather"][0]["ways"]
        self.assertEqual((ways[0], len(ways), ways[-1]), ("野外的奇波：小鸟", 6, "另外还有 4 种途径"))    # 白拿的排在要换的前面

    def test_hardest_stage_is_mentioned(self):
        hint = "推荐等级最高的是首领·石像 二（10 级），打不过或还没开，就把「推荐等级上限」填低一点再算"
        goal = {"kind": "hero", "name": "阿木", "now": {"filled": [1, 2, 3, 4]}, "goal": {"filled": 5}}
        for options, said in (({}, True), ({"max_recommend": 50}, False)):
            self.assertEqual(hint in E.to_text(plan(goal, stock={GOLD: 999, FIRE: 9}, **options), DATA), said)

    def test_carry_limit(self):
        data = sample(items={**DATA.part("items"), FIRE: {"name": "火尘", "where": ["野外"], "hold": 5}})
        got = P.make_plan(read_request({"goals": [SWORD]}, data), data)
        self.assertIn("一次最多带 5 个，要分几次用掉", E.to_text(got, data))

    def test_long_calendars_are_cut(self):
        text = E.to_text(plan({"kind": "gear", "name": "铁剑", "goal": {"star": 2}}, stock={GOLD: 999}, per_day=20), DATA)
        self.assertIn("第 1 天：攒体力", text)
        self.assertRegex(text, "后面还有 \\d+ 天")

    def test_weekly_times_follow_what_the_player_set(self):
        data = sample(heroes={"1": {"name": "阿木", "ranks": [
            {"level": 1, "world": 1, "cost": {FANG: 6}, "runes": []}, {"level": 1, "world": 1, "cost": {}, "runes": []}]}})
        for weekly, said in (({}, None), ({TICKET: 2}, "每周·大蛇 一每周最多 2 次，3 次要跨 2 周")):
            got = P.make_plan(read_request({"goals": [{**HERO, "now": {}, "goal": {"rank": 2}}], "options": {"weekly": weekly}}, data), data)
            self.assertEqual([note for note in E.notes(got, data) if "跨" in note], [said] if said else [])

    def test_too_long_to_list(self):
        data = sample(gears={"9001": {"name": "铁剑", "levels": [{GOLD: 10 ** 7}], "stars": []}})
        got = P.make_plan(read_request({"goals": [{**SWORD, "goal": {"level": 1}}], "options": {"per_day": 1}}, data), data)
        self.assertIn(f"要 {P.LONGEST} 天以上", E.to_text(got, data))

    def test_no_paid_words(self):
        for got in (plan(HERO, SWORD), plan({"kind": "kibo", "name": "小鸟", "goal": {"level": 6, "form": "神鸟"}})):
            self.assertNotRegex(E.to_text(got, DATA) + json.dumps(E.to_dict(got, DATA), ensure_ascii=False), E.PAID)


class Structured(unittest.TestCase):
    def test_fields(self):
        got = E.to_dict(plan(HERO, SWORD, stock={RED1: 1}, player={"level": 12}), DATA)
        self.assertEqual(json.loads(json.dumps(got, ensure_ascii=False)), got)      # 直接就能发出去
        self.assertEqual({"ok", "summary", "goals", "missing", "runs", "crafts", "exchanges", "gather", "stuck", "stamina", "days", "unlucky",
                          "least_proven", "at_least", "bottleneck", "calendar", "notes"}, set(got))
        run = next(run for run in got["runs"] if run["id"] == "boss:2")
        self.assertEqual(run, {"id": "boss:2", "stage": "首领·石像 二", "times": 1, "times_if_unlucky": 1, "stamina_each": 30, "for": run["for"],
                               "recommended_level": 10, "gives": {"红石二": 3, "铜板": 2000}})
        self.assertEqual(sum(r["times"] * r["stamina_each"] for r in got["runs"]), got["stamina"])
        self.assertEqual(got["gather"][0].keys(), {"material", "missing", "ways"})
        self.assertTrue(got["ok"] and got["least_proven"])
        self.assertLessEqual(len(got["summary"]), 200)

    def test_crafts_and_exchanges_say_what_to_use(self):
        got = E.to_dict(plan({"kind": "hero", "name": "阿木", "now": {"filled": [1, 2, 3, 4], "level": 5}, "goal": {"rank": 2}},
                             {"kind": "gear", "name": "铁剑", "now": {"level": 2}, "goal": {"level": 3}},
                             stock={GOLD: 99999, FIRE: 99, PLUME: 99, RED1: 5, GLASS: 25}), DATA)
        self.assertEqual(got["crafts"], [{"make": "红石二", "count": 1, "use": {"红石一": 5}}])
        self.assertEqual(got["exchanges"], [{"shop": "杂货铺", "make": "亮磨石", "count": 1, "use": {"碎玻璃": 25}, "limit": "每月最多换 4 次"}])

    def test_boxes_say_how_many_come_out(self):
        """一个盒子能开出 3 个：写清开几个盒子、一共得几个。"""
        data = sample(boxes=[{"use": BOX, "choices": {RED1: 3, BLUE: 3}}])
        goal = {"kind": "hero", "name": "阿木", "goal": {"filled": [1, 2, 4]}}
        got = P.make_plan(read_request({"goals": [goal], "stock": {GOLD: 999, FIRE: 9, BOX: 2}}, data), data)
        self.assertIn("- 打开 1 个挑一个的盒子，选红石一，得 3 个", E.to_text(got, data))
        self.assertEqual(E.to_dict(got, data)["exchanges"],
                         [{"shop": "", "make": "红石一", "count": 3, "use": {"挑一个的盒子": 1}, "limit": "手里有的盒子"}])

    def test_calendar_merges_equal_days(self):
        got = E.to_dict(plan({"kind": "gear", "name": "铁剑", "goal": {"star": 2}}, stock={GOLD: 999}, per_day=80), DATA)
        self.assertEqual(got["calendar"], [{"days": "1-3", "runs": {"装备·铁匠铺 一": 2}}])

    def test_factor_tips(self):
        """推荐因子只照搬游戏自己的推荐，每一类取最高档，并说清怎么得到。"""
        tips = E.factor_tips(DATA, "501")
        self.assertEqual(tips, [{"factor": "勇气·二", "effect": "力气加二。", "get": "没有对应的果实，靠突变碰"}])
        with_fruit = E.factor_tips(sample(kibos={"501": {**DATA.part("kibos")["501"], "factors": ["61"]}}), "501")
        self.assertEqual(with_fruit[0]["get"], "喂勇气果：家园果树")
        got = E.to_dict(plan({"kind": "kibo", "name": "小鸟", "goal": {"level": 2}}), DATA)
        self.assertEqual(got["goals"][0]["recommended_factors"], tips)


class OneCall(unittest.TestCase):
    def test_works_end_to_end(self):
        got = plan_growth({"goals": [HERO]}, data=DATA)
        self.assertTrue(got["ok"])
        self.assertIn("阿木", got["text"])

    def test_bad_input_lists_problems(self):
        got = plan_growth({"goals": [{**HERO, "now": {"level": 99}}]}, data=DATA)
        self.assertEqual((got["ok"], got["problems"]), (False, ["阿木 现在的等级：99 不对，要在 1 到 10 之间"]))
        self.assertIn("有 1 处填得不对", got["summary"])

    def test_no_data(self):
        with tempfile.TemporaryDirectory() as empty:
            got = plan_growth({"goals": [HERO]}, root=empty)
        self.assertEqual(got["ok"], False)
        self.assertIn("本机没有养成资料", got["summary"])


if __name__ == "__main__":
    unittest.main()
