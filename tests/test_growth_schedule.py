"""排期：哪个副本几次、共几天。小规模的和穷举对比，天数和每周次数逐天验算。"""
import itertools
import math
import random
import unittest
from collections import Counter

from src.kibo.growth import schedule as P
from src.kibo.growth.model import read_request
from tests.test_growth_data import (BERRY, BLUE, BOOK, BOX, ECHO, FANG, FIRE, GLASS, GOLD, PLUME, RED1, RED2, RED3, SAP, SHINE, SWORD,
                                    TICKET, TOME, fixed, sample, stage)

DATA = sample()


def plan(goals, stock=None, player=None, data=DATA, **options):
    if isinstance(goals, dict):
        goals = [goals]
    return P.make_plan(read_request({"goals": goals, "stock": stock or {}, "player": player or {}, "options": options}, data), data)


def hero(now, goal):
    return {"kind": "hero", "name": "阿木", "now": now, "goal": goal}


def counts(result):
    return {run.stage.id: run.count for run in result.runs}


class WhatToRun(unittest.TestCase):
    def test_one_material(self):
        got = plan(hero({}, {"skills": {"平砍": 2}}), {GOLD: 10 ** 6, FIRE: 99})     # 只要 1 个红石一
        self.assertEqual((counts(got), got.stamina, got.days), ({"boss:1": 1}, 30, 1))
        self.assertTrue(got.proven)

    def test_stock_is_used_first(self):
        got = plan(hero({}, {"skills": {"平砍": 2}}), {GOLD: 10 ** 6, FIRE: 99, RED1: 1})
        self.assertEqual((got.runs, got.stamina, got.days), ([], 0, 0))
        self.assertEqual(got.gap, {})

    def test_crafting_from_stock(self):
        """缺红石二，但手里有 5 个红石一：合成就够，一次都不用打。"""
        got = plan(hero({"filled": [1, 2, 3, 4]}, {"rank": 2}), {GOLD: 10 ** 6, FIRE: 99, RED1: 5, TOME: 9})
        self.assertEqual(got.runs, [])
        self.assertEqual([(row["make"], n) for row, n in got.crafts], [(RED2, 1)])
        self.assertEqual(got.gap, {RED2: 1})

    def test_crafting_beats_more_runs(self):
        """要 1 个红石二和 5 个红石一：打两次石像一（8 个红石一）合一个会差 2 个，打一次一、一次二最省。"""
        data = sample(heroes={"1": {"name": "阿木", "ranks": [{"level": 1, "world": 1, "cost": {}, "runes": [
            {"item": key, "cost": {}, "skill": []} for key in (RED1, RED1, RED1, RED1, RED2)]}]}})
        got = plan(hero({}, {"filled": 5}), data=data)
        self.assertEqual((got.stamina, counts(got)), (60, {"boss:1": 1, "boss:2": 1}))
        # 只开了第一个难度：4 + 5 = 9 个红石一，要打 3 次
        low = plan(hero({}, {"filled": 5}), data=data, player={"level": 5})
        self.assertEqual((low.stamina, counts(low), [(row["make"], n) for row, n in low.crafts]), (90, {"boss:1": 3}, [(RED2, 1)]))

    def test_crafting_leaves_enough_for_the_goal_itself(self):
        """手里 5 个红石一，目标自己要 1 个：只剩 4 个能拿去合成，不够合红石二，还得打一次。"""
        got = plan(hero({}, {"filled": [1, 5]}), {GOLD: 10 ** 6, FIRE: 99, RED1: 5})
        self.assertEqual(got.stamina, 30)

    def test_by_products_count(self):
        """石像顺带给铜板：铜板够了就不用再去数钱。"""
        got = plan(hero({"filled": [1, 2, 3, 4], "level": 5}, {"rank": 2}), {FIRE: 99})
        self.assertEqual(got.gap, {RED2: 1, GOLD: 1200})
        self.assertEqual(counts(got), {"boss:2": 1})        # 给 3 个红石二和 2000 铜板

    def test_exp_books_are_one_pool(self):
        got = plan(hero({}, {"level": 10}), {GOLD: 10 ** 6, BOOK: 3, TOME: 1})
        self.assertEqual(got.gap, {"exp:hero": 4500 - 1300})
        self.assertEqual(counts(got), {"daily:2": 2})

    def test_box_in_stock(self):
        got = plan(hero({}, {"skills": {"平砍": 2}}), {GOLD: 10 ** 6, FIRE: 99, BOX: 1})
        self.assertEqual(got.stamina, 0)
        self.assertEqual([(row["use"], row["make"], n) for row, n in got.boxes], [({BOX: 1}, RED1, 1)])

    def test_exchange_needs_the_money(self):
        goal = {"kind": "gear", "name": "铁剑", "now": {"level": 2}, "goal": {"level": 3}}       # 要 1 个亮磨石
        rich = plan(goal, {GOLD: 999, FIRE: 99, PLUME: 99, GLASS: 30})
        self.assertEqual((rich.stamina, [(row["make"], n) for row, n in rich.swaps]), (0, [(SHINE, 1)]))
        self.assertEqual(plan(goal, {GOLD: 999, FIRE: 99, PLUME: 99, GLASS: 24}).stamina, 30)

    def test_free_materials_are_listed_not_farmed(self):
        got = plan({"kind": "gear", "name": "铁剑", "goal": {"level": 1}}, {GOLD: 999})
        self.assertEqual(counts(got), {"forge:1": 1})
        self.assertEqual({row.key: row.missing for row in got.gather}, {PLUME: 8, FIRE: 10})
        # 选了「也用副本刷」：火尘有副本出，就排进去；鸟羽没有副本，照旧自己收集
        got = plan({"kind": "gear", "name": "铁剑", "goal": {"level": 1}}, {GOLD: 999}, farm_free=True)
        self.assertEqual(counts(got), {"forge:1": 1, "story:1": 1})
        self.assertEqual({row.key: row.missing for row in got.gather}, {PLUME: 8})

    def test_kibo_goals(self):
        got = plan({"kind": "kibo", "name": "小鸟", "now": {"level": 5, "source": 2}, "goal": {"source": 3}}, {GOLD: 200})
        self.assertEqual((got.runs, {row.key: row.missing for row in got.gather}), ([], {SAP: 4, ECHO: 1}))
        got = plan({"kind": "kibo", "name": "小鸟", "goal": {"level": 3}}, {})
        self.assertEqual({row.key: row.missing for row in got.gather}, {"exp:kibo": 300})
        self.assertTrue(any(BERRY == key for key, _ in DATA.books("exp:kibo")))

    def test_locked_material_is_reported(self):
        data = sample(recipes=[])
        got = plan(hero({"level": 8, "rank": 3}, {"filled": [1]}), {GOLD: 999, FIRE: 99}, {"level": 12}, data=data)
        self.assertEqual([(row.key, row.why) for row in got.stuck], [(RED3, "要冒险等级 20")])
        self.assertEqual(got.runs, [])
        self.assertFalse(got.complete)

    def test_goal_below_now(self):
        got = plan(hero({"level": 8}, {"level": 3}))
        self.assertEqual((got.need, got.stamina, got.days, got.complete), ({}, 0, 0, True))


class LeastStamina(unittest.TestCase):
    """和穷举对比。穷举：每个副本 0 到 N 次全试，低级的能合就合。"""

    STAGES = ("boss:1", "boss:2", "boss:3", "daily:1", "story:1")

    def brute(self, need, stock, top=7):
        rows = {s["id"]: s for s in DATA.part("stages")}
        best = math.inf
        for times in itertools.product(range(top + 1), repeat=len(self.STAGES)):
            stamina = sum(n * rows[sid]["stamina"] for sid, n in zip(self.STAGES, times))
            if stamina >= best:
                continue
            have = {key: stock.get(key, 0) + sum(n * rows[sid]["drops"].get(key, [0])[0] for sid, n in zip(self.STAGES, times))
                    for key in (RED1, RED2, RED3, BLUE, GOLD)}
            have[RED2] += max(0, have[RED1] - need.get(RED1, 0)) // 5
            have[RED3] += max(0, have[RED2] - need.get(RED2, 0)) // 6
            if all(have[key] >= need.get(key, 0) for key in have):
                best = stamina
        return best

    def test_same_as_trying_everything(self):
        rng = random.Random(7)
        for _ in range(25):
            slots = [rng.choice((RED1, RED1, RED2, RED2, RED3, BLUE)) for _ in range(rng.randint(2, 6))]
            gold = rng.choice((0, 3000, 9000, 14000))
            data = sample(heroes={"1": {"name": "阿木", "ranks": [{"level": 1, "world": 1, "cost": {}, "runes": [
                {"item": key, "cost": {GOLD: gold} if i == 0 and gold else {}, "skill": []} for i, key in enumerate(slots)]}]}})
            stock = {key: rng.randint(0, 12) for key in rng.sample((RED1, RED2, BLUE), 2)}
            need = {key: slots.count(key) for key in set(slots)} | {GOLD: gold}
            got = plan(hero({}, {"filled": len(slots)}), stock, data=data)
            self.assertTrue(got.proven)
            self.assertEqual(got.stamina, self.brute(need, stock, 4), (slots, gold, stock, counts(got)))


class AddsUp(unittest.TestCase):
    """不看求解器怎么说：库存、掉落、合成、兑换、盒子重新加一遍，每种材料都要够，中途也不能用成负数。"""

    def check(self, got):
        have = Counter(P.pooled(DATA, got.request.stock))
        for run in got.runs:
            for key, drop in run.stage.gain.items():
                have[key] += drop.mean * run.count
        for row, n in got.crafts + got.swaps + got.boxes:
            have[row["make"]] += row["count"] * n
            for key, count in row["use"].items():
                have[key] -= count * n
        for row in got.gather + got.stuck:
            have[row.key] += row.missing
        detail = ([(goal.now, goal.want) for goal in got.request.goals], got.request.stock, counts(got), got.crafts, got.swaps, got.boxes)
        for key in {*have, *got.need}:
            self.assertGreaterEqual(have[key] - got.need.get(key, 0), -1e-6, (DATA.name(key), detail))

    def test_random_goals_and_stock(self):
        rng = random.Random(11)
        pool = [key for key in DATA.part("items") if key not in ("3:98", "3:99")]
        for _ in range(300):
            rank = rng.randint(1, 3)
            goals = [hero({"level": 8, "rank": rank, "filled": rng.sample(range(1, 6), rng.randint(0, 3))},
                          {"rank": rng.randint(rank, 3), "filled": 5, "level": rng.randint(8, 10)}),
                     {"kind": "gear", "name": "铁剑", "goal": {"level": rng.randint(0, 3), "star": rng.randint(0, 2)}}]
            stock = {key: rng.choice((1, 2, 5, 6, 9, 30, 2000)) for key in rng.sample(pool, rng.randint(0, 9))}
            self.check(plan(goals, stock, {"level": rng.choice((5, 10, 20)), "story": rng.choice((None, 0, 1))}))


class Days(unittest.TestCase):
    def replay(self, got, per_day, fuel=0, weekday=1, per_week=3):
        """逐天验算：体力不透支、每周限次不超、次数加起来正好。"""
        have, left, done = fuel, per_week, {}
        for i, day in enumerate(got.daily):
            if i and (weekday - 1 + i) % 7 == 0:
                left = per_week
            have += per_day
            for item, n in day.runs:
                have -= item.stamina * n
                left -= item.tickets.get(TICKET, 0) * n
                done[item.id] = done.get(item.id, 0) + n
            self.assertGreaterEqual(have, 0, day)
            self.assertGreaterEqual(left, 0, day)
            self.assertEqual(day.left, have)
        self.assertEqual(done, counts(got))
        self.assertEqual(len(got.daily), got.days)
        self.assertTrue(got.days == 0 or got.daily[-1].runs)

    def test_stamina_days(self):
        got = plan(hero({}, {"level": 10}), {GOLD: 10 ** 6}, per_day=50)     # 4500 经验，每次 3000，两次 60 体力
        self.assertEqual((got.stamina, got.days), (60, 2))
        self.replay(got, 50)
        self.assertEqual(plan(hero({}, {"level": 10}), {GOLD: 10 ** 6}, per_day=50, fuel=10).days, 1)

    def test_leftover_carries_over(self):
        """每天 50：第一天打 1 次剩 20，第二天 70 打 2 次，第三天剩 10+50 再打 2 次。"""
        data = sample(stages=[stage("daily:1", "数钱", 30, {GOLD: fixed(100)})])
        got = plan(hero({"level": 5, "rank": 2, "filled": 5}, {"rank": 3, "level": 8}), {TOME: 99, FANG: 9, GOLD: 2360 - 500}, data=data, per_day=50)
        self.assertEqual(counts(got), {"daily:1": 5})
        self.assertEqual([sum(n for _, n in day.runs) for day in got.daily], [1, 2, 2])
        self.replay(got, 50)

    def fangs(self, n, **options):
        data = sample(heroes={"1": {"name": "阿木", "ranks": [
            {"level": 1, "world": 1, "cost": {FANG: n}, "runes": []}, {"level": 1, "world": 1, "cost": {}, "runes": []}]}})
        return plan(hero({}, {"rank": 2}), {TICKET: options.pop("ticket")} if "ticket" in options else {}, data=data, **options)

    def test_weekly_limit(self):
        got = self.fangs(16)                                    # 8 次，每周 3 次：第 1、8、15 天
        self.assertEqual((counts(got), got.days), ({"weekly:1": 8}, 15))
        self.replay(got, 240)
        late = self.fangs(16, start="2026-12-27")               # 从周日开始：第 1 天 3 次，第 2 天（周一）又有 3 次，第 9 天收尾
        self.assertEqual(late.days, 9)
        self.replay(late, 240, weekday=7)
        self.assertEqual(self.fangs(6, ticket=1).days, 8)       # 这周只剩 1 次

    def test_bottleneck_is_the_weekly_one(self):
        got = self.fangs(16)
        self.assertEqual((got.bottleneck.key, got.bottleneck.kind), (FANG, "week"))

    def test_bottleneck_is_the_costly_one(self):
        got = plan([hero({"level": 1}, {"level": 10}), {"kind": "gear", "name": "铁剑", "goal": {"star": 2}}], {GOLD: 10 ** 6})
        self.assertEqual(counts(got), {"daily:2": 2, "gear:1": 6})      # 铁剑每次半把，要 3 把
        self.assertEqual((got.bottleneck.key, got.bottleneck.kind, got.bottleneck.saves), (SWORD, "stamina", 240))

    def test_bottleneck_looks_at_every_material(self):
        """五个副本各打一次、都是固定掉落：不管按什么顺序试，总有一种不缺就能少打一次。"""
        sword = {"kind": "gear", "name": "铁剑", "goal": {"level": 1}}
        got = plan([hero({"level": 8, "rank": 3}, {"filled": 5}), sword], {GOLD: 10 ** 6, FIRE: 99, PLUME: 9})
        self.assertGreater(len(got.runs), 3)
        self.assertGreaterEqual(got.bottleneck.saves, 30)

    def test_no_single_bottleneck(self):
        """一次石像同时给红石和铜板，两样都缺：少缺哪一样都还得打这一次。"""
        got = plan(hero({}, {"skills": {"平砍": 2}}), {FIRE: 99})
        self.assertEqual((counts(got), got.bottleneck.kind, got.bottleneck.saves), ({"boss:1": 1}, "none", 0))

    def test_first_goal_comes_first(self):
        sword = {"kind": "gear", "name": "铁剑", "goal": {"level": 2}}
        book = hero({}, {"level": 10})
        for goals, first in (((sword, book), "forge:1"), ((book, sword), "daily:2")):
            got = plan(list(goals), {GOLD: 10 ** 6}, per_day=30)
            self.assertEqual(got.daily[0].runs[0][0].id, first)


class BadLuck(unittest.TestCase):
    def test_safe_count_is_larger_only_for_random_drops(self):
        got = plan({"kind": "gear", "name": "铁剑", "goal": {"star": 2}}, {GOLD: 999})
        run = got.runs[0]
        self.assertEqual((run.count, run.stage.id), (6, "gear:1"))
        # 每次一半机会，九成把握凑够 3 把：正好是 9 次（二项分布算出来的）
        chance = lambda n: sum(math.comb(n, k) for k in range(3, n + 1)) / 2 ** n
        self.assertGreaterEqual(chance(run.safe), .9)
        self.assertLessEqual(run.safe, 10)
        self.assertEqual(got.safe_stamina, run.safe * 40)
        sure = plan(hero({}, {"skills": {"平砍": 2}}), {GOLD: 999, FIRE: 9})
        self.assertEqual((sure.runs[0].safe, sure.safe_stamina, sure.safe_days), (1, 30, 1))


class FreeTickets(unittest.TestCase):
    """不花体力、每周限次的副本：玩家说了每周打几次才算进来。"""

    def data(self):
        return sample(tickets={TICKET: {"per_week": 5, "cap": 10, "most": 10}}, shops=[
            {"shop": "杂货铺", "make": SHINE, "count": 1, "use": {GLASS: 20}, "stock": 4, "per": "month", "player": 0}],
            stages=[stage("crisis:1", "讨伐·山怪", 0, {GLASS: fixed(10)}, tickets={TICKET: 1}), stage("forge:1", "打铁", 30, {SHINE: fixed(1)})],
            gears={"9001": {"name": "铁剑", "levels": [{SHINE: 6}], "stars": []}})

    def test_ignored_by_default(self):
        got = plan({"kind": "gear", "name": "铁剑", "goal": {"level": 1}}, data=self.data(), per_day=30)
        self.assertEqual((counts(got), got.stamina, got.days), ({"forge:1": 6}, 180, 6))

    def test_used_when_asked(self):
        got = plan({"kind": "gear", "name": "铁剑", "goal": {"level": 1}}, data=self.data(), per_day=30, weekly={TICKET: 4})
        self.assertEqual(counts(got), {"crisis:1": 4, "forge:1": 4})     # 一周 4 次换 40 块碎玻璃，抵 2 个亮磨石
        self.assertEqual([(row["make"], n) for row, n in got.swaps], [(SHINE, 2)])
        self.assertEqual((got.stamina, got.days), (120, 4))


class OddInput(unittest.TestCase):
    """怪输入也要给出说得通的结果，不能卡住、报错，更不能悄悄少算。"""

    def test_no_weekly_times_left(self):
        data = sample(heroes={"1": {"name": "阿木", "ranks": [
            {"level": 1, "world": 1, "cost": {FANG: 2}, "runes": []}, {"level": 1, "world": 1, "cost": {}, "runes": []}]}})
        got = plan(hero({}, {"rank": 2}), data=data, weekly={TICKET: 0})
        self.assertEqual([(row.key, row.why) for row in got.stuck], [(FANG, "你填的每周次数不够打一次")])
        self.assertEqual((got.runs, got.days, got.complete), ([], 0, False))

    def test_one_box_for_two_materials(self):
        """两种材料都只能靠同一个盒子：盒子先用在一种上，只有另一种算刷不到。"""
        data = sample(stages=[stage("boss:1", "石像", 30, {RED1: fixed(4), BLUE: fixed(4)}, player=10)], recipes=[])
        got = plan(hero({}, {"filled": [1, 3]}), {GOLD: 999, FIRE: 99, BOX: 1}, {"level": 5}, data=data)
        self.assertEqual(([row["make"] for row, _ in got.boxes], [row.key for row in got.stuck]), ([RED1], [BLUE]))
        self.assertEqual(got.runs, [])

    def test_stuck_material_does_not_hide_the_rest(self):
        got = plan([hero({"level": 8, "rank": 3}, {"filled": [1]}), {"kind": "gear", "name": "铁剑", "goal": {"star": 1}}], {GOLD: 999, FIRE: 99},
                   {"level": 12}, data=sample(recipes=[]))
        self.assertEqual(([row.key for row in got.stuck], counts(got)), ([RED3], {"gear:1": 2}))

    def test_free_runs_that_never_suffice(self):
        """限次的免费副本攒多久都不够（商店每月只换 4 次）：直说刷不到。"""
        data = sample(tickets={TICKET: {"per_week": 5, "cap": 10}}, shops=[
            {"shop": "杂货铺", "make": SHINE, "count": 1, "use": {GLASS: 20}, "stock": 4, "per": "month", "player": 0}],
            stages=[stage("crisis:1", "讨伐", 0, {GLASS: fixed(10)}, tickets={TICKET: 1}), stage("forge:1", "打铁", 30, {SHINE: fixed(1)}, player=20)],
            gears={"9001": {"name": "铁剑", "levels": [{SHINE: 6}], "stars": []}})
        got = plan({"kind": "gear", "name": "铁剑", "goal": {"level": 1}}, player={"level": 5}, data=data, weekly={TICKET: 5})
        self.assertEqual([(row.key, row.why) for row in got.stuck], [(SHINE, "要冒险等级 20")])

    def test_waits_only_as_long_as_needed(self):
        """免费副本每周 1 次、要 3 次，体力那边一天就完：第 15 天结束，不会多等。"""
        data = sample(tickets={TICKET: {"per_week": 5, "cap": 10}}, shops=[
            {"shop": "杂货铺", "make": SHINE, "count": 1, "use": {GLASS: 10}, "stock": 9, "per": "month", "player": 0}],
            stages=[stage("crisis:1", "讨伐", 0, {GLASS: fixed(10)}, tickets={TICKET: 1}), stage("forge:1", "打铁", 30, {SHINE: fixed(1)}, player=20)],
            gears={"9001": {"name": "铁剑", "levels": [{SHINE: 3}], "stars": []}})
        got = plan({"kind": "gear", "name": "铁剑", "goal": {"level": 1}}, player={"level": 5}, data=data, weekly={TICKET: 1})
        self.assertEqual((counts(got), got.stamina, got.days, got.complete), ({"crisis:1": 3}, 0, 15, True))

    def test_too_long_to_list(self):
        data = sample(gears={"9001": {"name": "铁剑", "levels": [{GOLD: 10 ** 7}], "stars": []}})
        got = plan({"kind": "gear", "name": "铁剑", "goal": {"level": 1}}, data=data, per_day=1)
        self.assertEqual((got.stamina, got.days, got.cut), (30000, P.LONGEST, True))
        self.assertFalse(plan(hero({}, {"level": 3})).cut)


if __name__ == "__main__":
    unittest.main()
