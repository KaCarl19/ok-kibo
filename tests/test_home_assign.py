"""家园派驻：找最好的派法。小规模一律和穷举的结果比。"""
import itertools
import random
import time
import unittest

import numpy as np

from src.kibo.home.assign import Goal, fewest, plan, solve
from src.kibo.home.model import read_home
from tests.test_home_model import sample

DATA = sample()


def home(buildings, pets, **more):
    return read_home({"level": 3, "buildings": buildings, "pets": pets, **more}, DATA)


def pet(uid, species, labors, **more):
    return {"id": uid, "species": species, "labors": labors, **more}


def every_layout(values, seat, room):
    """所有守规矩的派法：每个岗位放一只会干的，或者空着。"""
    choices = [[-1] + [p for p in range(values.shape[1]) if values[b, p] > -np.inf] for b in range(len(values))]
    for pick in itertools.product(*choices):
        used = [p for p in pick if p >= 0]
        if len(used) == len(set(used)) and sum(p >= 0 and seat[b] for b, p in enumerate(pick)) <= room:
            yield np.array(pick)


def total(values, empty, pick):
    return sum(empty[b] if p < 0 else values[b, p] for b, p in enumerate(pick))


def random_case(rng, posts, pets):
    values = np.array([[rng.choice([-np.inf, rng.uniform(.5, 3)]) for _ in range(pets)] for _ in range(posts)])
    empty = np.array([rng.choice([0., rng.uniform(0, .5)]) for _ in range(posts)])
    seat = np.array([rng.random() < .7 for _ in range(posts)])
    return values, empty, seat, rng.randint(0, posts)


class SolverTests(unittest.TestCase):
    def test_best_layout_equals_brute_force(self):
        rng = random.Random(7)
        for case in range(250):
            values, empty, seat, room = random_case(rng, rng.randint(1, 4), rng.randint(0, 5))
            pick = solve(values, empty, seat, room)
            best = max(total(values, empty, p) for p in every_layout(values, seat, room))
            self.assertAlmostEqual(total(values, empty, pick), best, places=9, msg=str(case))
            self.assertLessEqual(sum(seat[pick >= 0]), room)
            self.assertEqual(len(set(pick[pick >= 0])), sum(pick >= 0))

    def test_huge_weights_still_finish_and_stay_right(self):
        """看重几倍写得很大时，浮点误差不能让倒换的链条绕成圈。"""
        rng = random.Random(13)
        for case in range(60):
            values, empty, seat, room = random_case(rng, rng.randint(2, 4), rng.randint(2, 5))
            values, empty = np.round(values, 1) * 1e6 / 3, empty * 0
            best = max(total(values, empty, p) for p in every_layout(values, seat, room))
            self.assertAlmostEqual(total(values, empty, solve(values, empty, seat, room)) / 1e6, best / 1e6, places=6, msg=str(case))

    def test_small_change_cannot_be_beaten_with_the_same_number_of_changes(self):
        """改同样多的岗位不可能更好；而且绝大多数时候就是真正的最少，偶尔多一处。"""
        rng = random.Random(11)
        beyond = 0
        for case in range(150):
            values, empty, seat, room = random_case(rng, rng.randint(2, 4), rng.randint(2, 5))
            layouts = list(every_layout(values, seat, room))
            now = rng.choice(layouts)
            best = solve(values, empty, seat, room)
            pick = fewest(values, empty, seat, room, now, best, .8)
            enough = total(values, empty, now) + .8 * (total(values, empty, best) - total(values, empty, now)) - 1e-6
            mine, moved = total(values, empty, pick), int((pick != now).sum())
            self.assertGreaterEqual(mine, enough, case)
            rival = max(total(values, empty, p) for p in layouts if (p != now).sum() <= moved)
            self.assertAlmostEqual(mine, rival, places=3, msg=str(case))
            least = min(int((p != now).sum()) for p in layouts if total(values, empty, p) >= enough)
            self.assertLessEqual(moved - least, 1, case)
            beyond += moved > least
        self.assertLessEqual(beyond, 5)


class PlanTests(unittest.TestCase):
    BUILDINGS = [{"name": "木工房"}, {"name": "砍树点"}]

    def test_right_pet_on_the_right_post(self):
        plans = plan(home(self.BUILDINGS, [pet("a", "毛团", {"木工": 60, "砍树": 50}), pet("b", "毛团", {"木工": 10, "砍树": 60})]))
        self.assertEqual(plans.best.layout, {"木工房": "a", "砍树点": "b"})
        self.assertIn("估算", plans.headline)
        why = {c.post.id: c.why for c in plans.best.changes}
        self.assertIn("木工 60 分", why["木工房"])
        self.assertIn("砍树 60 分", why["砍树点"])

    def test_already_best_means_no_change(self):
        plans = plan(home([{"name": "木工房", "pets": "a"}], [pet("a", "毛团", {"木工": 60}), pet("b", "毛团", {"木工": 60})]))
        self.assertEqual((plans.best.changes, plans.small.changes), ((), ()))
        self.assertIn("已经是最好", plans.headline)

    def test_scarce_places_go_to_buildings_that_stop_without_a_pet(self):
        """名额不够时，没人就停产的采集先有人，加工只是快慢。"""
        pets = [pet("a", "毛团", {"木工": 90}), pet("b", "毛团", {"砍树": 5}), pet("c", "石墩", {"挖晶": 5})]
        plans = plan(home(self.BUILDINGS + [{"name": "水晶台"}], pets, workers=2))
        self.assertEqual(plans.best.layout, {"砍树点": "b", "水晶台": "c"})
        self.assertIn("名额", plans.empty["木工房"])

    def test_weights_change_the_choice(self):
        pets = [pet("a", "毛团", {"木工": 90, "砍树": 40})]
        state = home(self.BUILDINGS, pets)
        self.assertEqual(plan(state).best.layout, {"砍树点": "a"})
        for weights in ({"加工": 3}, {"木工房": 3}, {"木头": .1, "树皮": .1}):
            with self.subTest(weights=weights):
                self.assertEqual(plan(state, Goal(weights=weights)).best.layout, {"木工房": "a"})
        with self.assertRaises(ValueError) as caught:
            plan(state, Goal(weights={"木头头": 2}))
        self.assertIn("「木头头」", str(caught.exception))
        for bad in (-1, 101, "多", True, float("nan")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(state, Goal(weights={"木头": bad}))
        with self.assertRaises(ValueError):
            plan(state, Goal(by="心情"))

    def test_by_value_prefers_what_sells(self):
        pets = [pet("a", "石墩", {"砍树": 50, "挖晶": 50})]
        state = home([{"name": "水晶台"}, {"name": "砍树点"}], pets)
        plans = plan(state, Goal(by="价值"))
        self.assertTrue(any("没有售价" in note for note in plans.notes))
        graze = home([{"name": "大草场"}], [pet("a", "毛团", {"砍树": 1}), pet("b", "石墩", {"砍树": 1}), pet("c", "铁豆", {"打铁": 1})],
                     level=1)
        self.assertEqual(set(plan(graze, Goal(by="价值")).best.layout.values()), {"a", "b"})   # 铁屑没有售价

    def test_marked_pets_and_frozen_posts_stay(self):
        pets = [pet("a", "毛团", {"木工": 10}, keep=True), pet("b", "毛团", {"木工": 90}, keep=True),
                pet("c", "毛团", {"木工": 50, "砍树": 50}), pet("d", "毛团", {"砍树": 5})]
        plans = plan(home([{"name": "木工房", "pets": "a"}, {"name": "砍树点", "pets": "d"}], pets))
        self.assertEqual(plans.best.layout, {"木工房": "a", "砍树点": "c"})     # a、b 都标了别动
        plans = plan(home([{"name": "木工房"}, {"name": "砍树点", "pets": "d", "frozen": True}], pets))
        self.assertEqual(plans.best.layout, {"木工房": "c", "砍树点": "d"})
        self.assertTrue(any("别动" in note for note in plans.notes))

    def test_locked_and_special_can_work_but_plain_ones_go_first(self):
        special = pet("a", "毛团", {"木工": 50}, special=True, locked=True)
        self.assertEqual(plan(home([{"name": "木工房"}], [special])).best.layout, {"木工房": "a"})
        plain = pet("b", "毛团", {"木工": 50})
        self.assertEqual(plan(home([{"name": "木工房"}], [special, plain])).best.layout, {"木工房": "b"})

    def test_team_members_are_left_alone_unless_allowed(self):
        state = home([{"name": "木工房"}], [pet("a", "毛团", {"木工": 90}, busy="战斗编队"), pet("b", "毛团", {"木工": 20})])
        plans = plan(state)
        self.assertEqual(plans.best.layout, {"木工房": "b"})
        self.assertTrue(any("编队" in note for note in plans.notes))
        self.assertEqual(plan(state, use_team=True).best.layout, {"木工房": "a"})

    def test_size_labor_and_minimum_score(self):
        pets = [pet("a", "石墩", {"照看": 90}), pet("b", "铁豆", {"照看": 30}), pet("c", "铁豆", {"打铁": 55})]
        plans = plan(home([{"name": "暖蛋窝"}, {"name": "铁匠棚", "min_score": 60}], pets))
        self.assertEqual(plans.best.layout, {"暖蛋窝": "b"})
        self.assertIn("60", plans.empty["铁匠棚"])

    def test_too_few_pets_or_none_that_fit(self):
        everything = [{"name": kind.name} for kind in DATA.buildings.values()]
        plans = plan(home(everything, [pet("a", "毛团", {"砍树": 30})]))
        self.assertEqual(plans.best.layout, {"砍树点": "a"})
        self.assertIn("没有会", plans.empty["铁匠棚"])
        plans = plan(home(everything, []))
        self.assertEqual((plans.best.layout, plans.small.layout), ({}, {}))
        self.assertIn("没有可以派的奇波", plans.headline)
        plans = plan(home([{"name": "铁匠棚"}], [pet("a", "毛团", {"砍树": 30})]))
        self.assertEqual(plans.best.layout, {})
        self.assertIn("没有一只", plans.headline)
        plans = plan(home([], [pet("a", "毛团", {"砍树": 30})]))
        self.assertIn("没有岗位", plans.headline)

    def test_reason_when_the_only_able_pet_works_elsewhere(self):
        pets = [pet("a", "石墩", {"砍树": 80, "挖晶": 10})]
        plans = plan(home([{"name": "水晶台"}, {"name": "砍树点"}], pets, workers=1))
        self.assertEqual(plans.best.layout, {"砍树点": "a"})
        self.assertIn("会挖晶的都派去", plans.empty["水晶台"])

    def test_short_recipes_do_not_waste_good_pets(self):
        """3 秒的东西 38 分就快到顶了，高分的该去做久的那座。"""
        pets = [pet("a", "毛团", {"木工": 90}), pet("b", "毛团", {"木工": 67})]
        plans = plan(home([{"name": "木工房", "recipe": "小板凳"}, {"name": "木工房", "recipe": "大柜子"}], pets))
        self.assertEqual(plans.best.layout, {"木工房": "b", "木工房#2": "a"})
        self.assertFalse(any("没写" in note for note in plans.notes))
        plans = plan(home([{"name": "木工房"}], pets))
        self.assertTrue(any("没写在做什么" in note for note in plans.notes))

    def test_small_plan_does_most_with_little(self):
        pets = [pet("a", "毛团", {"木工": 50}), pet("b", "毛团", {"木工": 52}), pet("c", "毛团", {"砍树": 1}),
                pet("d", "毛团", {"砍树": 60}), pet("e", "石墩", {"挖晶": 50}), pet("f", "石墩", {"挖晶": 51})]
        plans = plan(home([{"name": "木工房", "pets": "a"}, {"name": "砍树点", "pets": "c"}, {"name": "水晶台", "pets": "e"}], pets))
        self.assertEqual(plans.best.layout, {"木工房": "b", "砍树点": "d", "水晶台": "f"})
        self.assertEqual(plans.small.layout, {"木工房": "a", "砍树点": "d", "水晶台": "e"})
        self.assertLess(plans.now.score, plans.small.score)
        self.assertLess(plans.small.score, plans.best.score)

    def test_never_worse_than_the_games_own_suggestion(self):
        rng = random.Random(3)
        kinds = list(DATA.buildings.values())
        names = {k.id: k.name for k in DATA.species.values()}
        for case in range(25):
            pets = [pet(f"p{i}", names[kind], {labor: rng.randint(1, 100) for labor in DATA.species[kind].labors})
                    for i in range(rng.randint(0, 12)) for kind in [rng.choice(list(names))]]
            state = home([{"name": k.name} for k in rng.sample(kinds, 4)], pets, workers=rng.randint(0, 8))
            plans = plan(state, Goal(by=rng.choice(["产量", "价值"])))
            self.assertGreaterEqual(plans.best.score, plans.official.score - 1e-9, case)
            for post, uid in plans.official.layout.items():
                self.assertTrue(DATA.species[state.pets[uid].species].recommended, (case, post))

    def test_same_question_same_answer(self):
        pets = [pet(f"p{i}", "毛团", {"木工": 50, "砍树": 50}) for i in range(8)]
        state = home(self.BUILDINGS, pets)
        self.assertEqual(plan(state).best.layout, plan(state).best.layout)

    def test_says_where_the_replaced_pet_went(self):
        pets = [pet("a", "毛团", {"木工": 60}), pet("b", "石墩", {"砍树": 1}), pet("c", "毛团", {"砍树": 1})]
        plans = plan(home([{"name": "木工房"}, {"name": "大草场", "pets": {"放养": ["a"]}, "slots": 1}], pets, workers=1))
        self.assertEqual(plans.best.layout["木工房"], "a")
        why = {c.post.id: c.why for c in plans.best.changes}["大草场/放养1"]
        self.assertIn("原来是毛团，调去「木工房」了", why)

    def test_no_money_words_anywhere(self):
        plans = plan(home(self.BUILDINGS, [pet("a", "毛团", {"木工": 60})]))
        text = plans.headline + "".join(plans.notes) + "".join(plans.empty.values()) + "".join(c.why for c in plans.best.changes)
        for word in ("充值", "抽卡", "商城", "购买", "月卡"):
            self.assertNotIn(word, text)

    def test_big_home_is_quick(self):
        rng = random.Random(5)
        species = list(DATA.species.values())
        pets = []
        for i in range(300):
            kind = rng.choice(species)
            pets.append(pet(f"p{i}", kind.id, {labor: rng.randint(1, 100) for labor in kind.labors}))
        one = [{"name": kind.name} for kind in DATA.buildings.values() if kind.kind != "牧场"]
        raw = {"level": 3, "workers": 32, "buildings": one * 5 + [{"name": "大草场", "slots": 36}], "pets": pets}
        state = read_home(raw, DATA)
        self.assertGreaterEqual(len(state.posts), 70)
        began = time.perf_counter()
        plans = plan(state)
        self.assertLess(time.perf_counter() - began, 5)
        self.assertEqual(sum(p.seat for p in state.posts if p.id in plans.best.layout), 32)


if __name__ == "__main__":
    unittest.main()
