"""用本机的真资料核对养成规划。没有资料就跳过；只查性质，资料里的名字和数字不写进来。"""
import json
import random
import time
import unittest
from collections import Counter

from src.kibo.growth import cost as C, data as D, explain as E, plan_growth, schedule as P, sources as S
from src.kibo.growth.model import Gear, Goal, Hero, Kibo, Soul, read_request

try:
    DATA = D.open_data()
except D.NoData:
    DATA = None


def full(kind, key):
    """从零练到满的目标。"""
    row = DATA.row(kind, key)
    if kind == "hero":
        now = Hero()
        want = Hero(len(DATA.part("levels")["hero"]["exp"]), 0, len(row["ranks"]), frozenset(range(len(row["ranks"][-1]["runes"]))))
    elif kind == "soul":
        now, want = Soul(), Soul(row["ranks"][-1]["cap"], 0, len(row["ranks"]))
    elif kind == "gear":
        now, want = Gear(), Gear(len(row["levels"]), len(row["stars"]))
    else:
        form = key
        while DATA.row("kibo", form)["next"]:
            form = DATA.row("kibo", form)["next"]["to"]
        now = Kibo(form=key)
        want = Kibo(form, len(DATA.part("levels")["kibo"]["exp"]), 0, len(DATA.part("source_lines").get(row["line"], ())))
    return Goal(kind, key, row["name"], now, want)


def everyone():
    return [(kind, key) for kind, (section, _) in D.KINDS.items() for key in DATA.part(section)]


def heroes(count):
    return [{"kind": "hero", "name": key, "goal": {"level": 100, "rank": len(row["ranks"]), "filled": 5}}
            for key, row in list(DATA.part("heroes").items())[:count]]


@unittest.skipUnless(DATA, "本机没有养成资料")
class RealData(unittest.TestCase):
    def test_everything_can_be_costed(self):
        """每个角色、灵子、装备、奇波都能从零算到满，用到的每一种材料都有名字、都说得出从哪来。"""
        used = set()
        for kind, key in everyone():
            with self.subTest(kind=kind, key=key):
                cost = C.cost_of(full(kind, key), DATA)
                self.assertTrue(cost.parts)
                self.assertTrue(all(isinstance(n, int) and n > 0 for n in cost.total.values()))
                used |= set(cost.total)
        for key in used:
            self.assertNotIn("没有名字", DATA.name(key))
            found = S.ways(DATA, key)
            self.assertTrue(found and all(way.text for way in found), key)
            self.assertNotEqual(found[0].kind, "none", DATA.name(key))

    def test_names_are_unique(self):
        """结果里材料用名字当钥匙，重名会互相盖掉。"""
        for section in ("items", "kibos", "souls", "gears", "factors"):
            names = [row["name"] for row in DATA.part(section).values()]
            self.assertEqual(len(names), len(set(names)), section)
        names = [row["name"] for row in DATA.part("stages")]
        self.assertEqual(len(names), len(set(names)))

    def test_two_halves_make_a_whole(self):
        """先练到一半、再从一半练到满，材料加起来和一口气练到满一样（经验道具拆不开，最多多出一个的零头）。"""
        for key in DATA.part("heroes"):
            whole = full("hero", key)
            half = Hero(60, 0, 5, frozenset((0, 2)))
            first = C.cost_of(Goal("hero", key, "", Hero(), half), DATA).total
            second = C.cost_of(Goal("hero", key, "", half, whole.want), DATA).total
            both, once = {k: first.get(k, 0) + second.get(k, 0) for k in {*first, *second}}, C.cost_of(whole, DATA).total
            self.assertEqual(set(both), set(once))
            for item in once:
                room = DATA.smallest_book("exp:hero") if item in ("exp:hero", D.GOLD) else 0
                self.assertTrue(0 <= both[item] - once[item] <= room, (key, DATA.name(item), both[item], once[item]))

    def test_runs_really_cover_the_need(self):
        """不看求解器怎么说：库存、每个副本的平均掉落、合成和兑换重新加一遍，每种材料都要够。库存随机给。"""
        rng, items = random.Random(4), sorted(key for key in DATA.part("items") if not key.startswith("15:"))
        for people in (2, 1, 1, 1):
            stock = {key: rng.choice((1, 3, 6, 20)) for key in rng.sample(items, rng.choice((0, 60, 200)))} | {D.GOLD: rng.randint(0, 300000)}
            plan = P.make_plan(read_request({"goals": heroes(people), "stock": stock}, DATA), DATA)
            self.assertTrue(plan.complete and plan.proven)
            have = Counter(P.pooled(DATA, stock))
            for run in plan.runs:
                self.assertGreaterEqual(run.safe, run.count)
                for key, drop in run.stage.gain.items():
                    have[key] += drop.mean * run.count
            for row, n in plan.crafts + plan.swaps + plan.boxes:
                have[row["make"]] += row["count"] * n
                for key, count in row["use"].items():
                    have[key] -= count * n
            for row in plan.gather:
                have[row.key] += row.missing
            short = {DATA.name(key): (plan.need.get(key, 0), have[key]) for key in {*plan.need, *have} if have[key] < plan.need.get(key, 0) - 1e-6}
            self.assertEqual(short, {})
            self.assertEqual(plan.stamina, sum(run.count * run.stage.stamina for run in plan.runs))
            self.assertTrue(all(day.left >= 0 for day in plan.daily))

    def test_nothing_paid_anywhere(self):
        for key in DATA.part("items"):
            for way in S.ways(DATA, key):
                self.assertNotRegex(way.text, E.PAID)
        kibo = max(DATA.part("kibos"), key=lambda key: len(DATA.row("kibo", key)["factors"]))
        got = plan_growth({"goals": heroes(1) + [{"kind": "kibo", "name": kibo, "goal": {"level": 50, "source": 10}}]}, data=DATA)
        self.assertNotRegex(json.dumps(got, ensure_ascii=False), E.PAID)
        self.assertNotRegex(got["text"], r"exp:|\d+:\d+")
        self.assertLessEqual(len(got["summary"]), 200)

    def test_under_a_second(self):
        more = [{"kind": kind, "name": list(DATA.part(D.KINDS[kind][0]))[-1], "goal": {"level": 10}} for kind in ("soul", "gear")]
        raw = {"goals": heroes(1) + more}
        spent = []
        for _ in range(3):      # 电脑忙的时候会偶尔慢一下，取最快的一次
            start = time.perf_counter()
            self.assertTrue(plan_growth(raw, data=DATA)["ok"])
            spent.append(time.perf_counter() - start)
        self.assertLess(min(spent), 1)


if __name__ == "__main__":
    unittest.main()
