"""照着自己摆：去掉不想动的几处马上重算，每座建筑一天多出多少，先做什么后做什么。样本全是编的。"""
import json
from pathlib import Path
import random
import tempfile
import unittest

from src.kibo.home import by_hand
from src.kibo.home.assign import plan
from src.kibo.home.model import read_home
from src.kibo.home.read import ELSEWHERE, leavers
from tests.test_home_model import sample

DATA = sample()
MANY = sample(levels=[[2, 2], [3, 2], [30, 4]])


def pet(uid, species, labors, **more):
    return {"id": uid, "species": species, "labors": labors, **more}


def home(buildings, pets, data=DATA, **more):
    return read_home({"level": 3, "buildings": buildings, "pets": pets, **more}, data)


def follow(steps, chosen, state):
    """照单子一步一步做，每一步都要做得到：叫进来时有空位，换上去的那只已经在中枢、手上没活。返回最后谁在哪、中枢最挤的时候几只。"""
    hub = {uid for uid in state.pets if uid.startswith("中枢")} | set(state.now.values())
    now, fullest = dict(state.now), len(hub)
    for step in steps:
        uid = step.pet.id if step.pet else None
        if step.do == "out":
            assert uid in hub, step
            hub.remove(uid)
            now = {post: who for post, who in now.items() if who != uid}
        elif step.do == "in":
            assert uid not in hub, step
            hub.add(uid)
        elif step.do == "clear":
            assert now.pop(step.post.id) == step.before.id
        else:
            assert uid in hub or not step.post.seat, step
            assert uid not in now.values(), f"{step} 还在别处干活"
            now[step.post.id] = uid
        fullest = max(fullest, len(hub))
    return now, fullest


class Leave(unittest.TestCase):
    """不想动的几处照旧，别的重新排。"""

    BUILDINGS = [{"name": "木工房", "pets": "a"}, {"name": "砍树点", "pets": "b"}, {"name": "水晶台"}]
    PETS = [pet("a", "毛团", {"木工": 20, "砍树": 50}), pet("b", "毛团", {"木工": 60, "砍树": 10}), pet("c", "石墩", {"挖晶": 30, "砍树": 5})]

    def test_the_rest_is_planned_again(self):
        state = home(self.BUILDINGS, self.PETS)
        self.assertEqual({"木工房": "b", "砍树点": "a", "水晶台": "c"}, plan(state).best.layout)
        left = plan(by_hand.leave(state, ["木工房"])).best
        self.assertEqual("a", left.layout["木工房"], "说了不动的，还是原来那只")
        self.assertNotIn("a", [uid for post, uid in left.layout.items() if post != "木工房"], "它也不会同时出现在别处")
        self.assertEqual("c", left.layout["水晶台"])
        self.assertNotIn("木工房", [change.post.id for change in left.changes])

    def test_an_empty_one_stays_empty(self):
        state = by_hand.leave(home(self.BUILDINGS, self.PETS), ["水晶台"])
        self.assertNotIn("水晶台", plan(state).best.layout)

    def test_one_post_of_a_building_does_not_hold_the_others(self):
        state = home([{"name": "菜园小屋"}], [pet("a", "水泡", {"种地": 60, "浇花": 60}), pet("b", "水泡", {"种地": 30, "浇花": 30})])
        layout = plan(by_hand.leave(state, ["菜园小屋/播种"])).best.layout
        self.assertEqual({"菜园小屋/浇水", "菜园小屋/收获"}, set(layout))

    def test_nothing_left_out_changes_nothing(self):
        state = home(self.BUILDINGS, self.PETS)
        self.assertEqual(plan(state).best.layout, plan(by_hand.leave(state, [])).best.layout)
        self.assertEqual(plan(state).best.layout, plan(by_hand.leave(state, ["没有这一处"])).best.layout)

    def test_random_homes_stay_within_the_rules(self):
        for seed in range(60):
            dice = random.Random(seed)
            state = crowd(dice)
            first = plan(state)
            skip = [change.post.id for change in first.best.changes if dice.random() < .5]
            again = plan(by_hand.leave(state, skip))
            for made in (again.best, again.small):
                with self.subTest(seed=seed):
                    self.assertEqual({post: state.now.get(post) for post in skip}, {post: made.layout.get(post) for post in skip})
                    self.assertEqual(len(made.layout), len(set(made.layout.values())), "一只只能在一处")
                    self.assertLessEqual(len(made.layout), state.workers)
                    self.assertGreaterEqual(made.score, again.now.score - 1e-6)


def crowd(dice, workers=None):
    """随便一个家园：几座建筑、一群奇波，有的在中枢里，有的在小屋里。"""
    kinds = [kind for kind in MANY.buildings.values() if len(kind.posts) == 1]
    buildings = [{"id": f"{kind.name}（第 {n} 座）", "name": kind.id} for n, kind in enumerate(dice.choices(kinds, k=dice.randint(1, 7)), 1)]
    species, pets, hub = list(MANY.species.values()), [], 0
    for n in range(dice.randint(2, 14)):
        kind, inside = dice.choice(species), dice.random() < .5
        hub += inside
        pets.append(pet(f"中枢第 {hub} 只" if inside else f"第 1 间小屋第 1 行第 {n} 只", kind.id, {job: dice.randint(1, 100) for job in kind.labors}))
    room = workers or max(hub, dice.randint(1, 8))
    free = [one for one in pets if one["id"].startswith("中枢")]
    for building in buildings:
        post = MANY.buildings[building["name"]].posts[0]
        fits = [one for one in free if set(one["labors"]) & set(post.labors) and MANY.species[one["species"]].size in post.sizes]
        if fits and dice.random() < .7:
            building["pets"] = fits[0]["id"]
            free.remove(fits[0])
    return home(buildings, pets, MANY, workers=room)


class Steps(unittest.TestCase):
    """照着单子做，每一步都做得到，做完就是方案的样子。"""

    def test_full_hub_makes_room_first(self):
        state = home([{"name": "砍树点", "pets": "中枢第 1 只"}], [pet("中枢第 1 只", "毛团", {"砍树": 10}), pet("第 2 间小屋第 1 行第 4 只", "毛团", {"砍树": 90})],
                     workers=1)
        steps = by_hand.steps(plan(state).best, state)
        self.assertEqual([("out", "中枢第 1 只"), ("in", "第 2 间小屋第 1 行第 4 只"), ("put", "第 2 间小屋第 1 行第 4 只")], [(s.do, s.pet.id) for s in steps])
        self.assertEqual("中枢第 1 只", steps[-1].before.id)
        self.assertEqual(3, len({step.id for step in steps}), "打勾按编号记，不能重")

    def test_room_to_spare_moves_nobody_out(self):
        state = home([{"name": "砍树点", "pets": "中枢第 1 只"}], [pet("中枢第 1 只", "毛团", {"砍树": 10}), pet("第 2 间小屋第 1 行第 4 只", "毛团", {"砍树": 90})],
                     workers=2)
        self.assertEqual(["in", "put"], [step.do for step in by_hand.steps(plan(state).best, state)])

    def test_two_trading_places(self):
        """两只对调：总得先让一只空出手来。"""
        state = home([{"name": "木工房", "pets": "中枢第 1 只"}, {"name": "砍树点", "pets": "中枢第 2 只"}],
                     [pet("中枢第 1 只", "毛团", {"木工": 10, "砍树": 90}), pet("中枢第 2 只", "毛团", {"木工": 90, "砍树": 10})])
        chosen = plan(state).best
        steps = by_hand.steps(chosen, state)
        self.assertEqual(["clear", "put", "put"], [step.do for step in steps])
        self.assertEqual(chosen.layout, follow(steps, chosen, state)[0])

    def test_random_homes_can_be_done_step_by_step(self):
        kinds = set()
        for seed in range(400):
            state = crowd(random.Random(seed))
            for chosen in (plan(state).best, plan(state).small):
                steps = by_hand.steps(chosen, state)
                kinds |= {step.do for step in steps}
                with self.subTest(seed=seed):
                    now, fullest = follow(steps, chosen, state)
                    self.assertEqual(chosen.layout, now)
                    self.assertLessEqual(fullest, max(state.workers, sum(uid.startswith("中枢") for uid in state.pets)))
                    self.assertEqual(len(steps), len({step.id for step in steps}))
        self.assertEqual({"out", "in", "put", "clear"}, kinds, "四种步子都考到了")

    def test_same_ones_leave_as_the_reader_says(self):
        """读画面那边也会算要先撤下来哪几只（要拿着当时看到的画面）。存下来的只有现状，这里照现状算，两边要一样。"""
        from types import SimpleNamespace
        for seed in range(200):
            state = crowd(random.Random(seed))
            hub = sum(uid.startswith("中枢") for uid in state.pets)
            seen = SimpleNamespace(crews=[SimpleNamespace(room=state.workers, used=hub)])
            chosen = plan(state).best
            with self.subTest(seed=seed):
                self.assertEqual({one.id for one in leavers(chosen, state, seen)}, {step.pet.id for step in by_hand.steps(chosen, state) if step.do == "out"})

    def test_from_the_back_so_places_still_hold(self):
        """拿走一只以后，排在它后面的可能往前挪一格。从后往前拿，单子上写的位置一直是对的。"""
        spots = ["第 9 间小屋第 1 行第 4 只", "第 9 间小屋第 2 行第 1 只", "第 10 间小屋第 1 行第 2 只", "第 2 间小屋第 8 行第 3 只"]
        old = [pet(f"中枢第 {n} 只", "毛团", {"砍树": 9 + n}) for n in (2, 3, 11, 12)]
        state = home([{"id": f"砍树点（第 {n} 座）", "name": "砍树点", "pets": one["id"]} for n, one in enumerate(old, 1)],
                     old + [pet(spot, "毛团", {"砍树": 80}) for spot in spots], MANY, workers=4)
        steps = by_hand.steps(plan(state).best, state)
        self.assertEqual(["中枢第 12 只", "中枢第 11 只", "中枢第 3 只", "中枢第 2 只"], [step.pet.id for step in steps if step.do == "out"])
        self.assertEqual(["第 2 间小屋第 8 行第 3 只", "第 9 间小屋第 2 行第 1 只", "第 9 间小屋第 1 行第 4 只", "第 10 间小屋第 1 行第 2 只"],
                         [step.pet.id for step in steps if step.do == "in"], "一间一间来，同一间里从后往前")

    def test_those_working_somewhere_unread_are_left_alone(self):
        """中枢里没对上建筑的（在没读的地方干活）不能叫人撤下来，也占着名额。"""
        state = home([{"name": "砍树点", "pets": "中枢第 1 只"}],
                     [pet("中枢第 1 只", "毛团", {"砍树": 10}), pet("中枢第 2 只", "毛团", {"木工": 5}, busy=ELSEWHERE), pet("第 1 间小屋第 1 行第 1 只", "毛团", {"砍树": 90})],
                     workers=1)
        self.assertEqual(["中枢第 1 只"], [step.pet.id for step in by_hand.steps(plan(state).best, state) if step.do == "out"])


class Gains(unittest.TestCase):
    """多多少，写得出数的就给数。"""

    def test_things_per_day(self):
        state = home([{"name": "砍树点", "pets": "a"}], [pet("a", "毛团", {"砍树": 10}), pet("b", "毛团", {"砍树": 60})])
        plans = plan(state)
        got = by_hand.gains(plans.now, plans.best)["砍树点"]
        before, after = (next(line for line in made.report.lines if line.building.id == "砍树点").per_day for made in (plans.now, plans.best))
        self.assertEqual([("木头", after["木头"] - before["木头"]), ("树皮", after["树皮"] - before["树皮"])], list(got.items), "多得多的写在前面")
        self.assertFalse(got.idle)

    def test_a_place_nobody_works_at(self):
        state = home([{"name": "砍树点"}], [pet("a", "毛团", {"砍树": 60})])
        plans = plan(state)
        got = by_hand.gains(plans.now, plans.best)["砍树点"]
        self.assertTrue(got.idle, "原来没人，停着的")
        self.assertGreater(dict(got.items)["木头"], 3456)

    def test_making_things_faster(self):
        """不知道在做什么的，说同样的工夫能多做几件；知道的，说一件从几秒到几秒。"""
        pets = [pet("a", "毛团", {"木工": 10}), pet("b", "毛团", {"木工": 60})]
        plans = plan(home([{"name": "木工房", "pets": "a"}], pets))
        got = by_hand.gains(plans.now, plans.best)["木工房"]
        self.assertAlmostEqual((1 - .09) / (1 - .54), got.faster, places=6)
        self.assertEqual(((), None), (got.items, got.seconds))
        plans = plan(home([{"name": "木工房", "pets": "a", "recipe": "大柜子"}], pets))
        self.assertEqual((54, 27), by_hand.gains(plans.now, plans.best)["木工房"].seconds)

    def test_only_the_ones_that_change(self):
        state = home([{"name": "砍树点", "pets": "a"}, {"name": "木工房", "pets": "b"}], [pet("a", "毛团", {"砍树": 60}), pet("b", "毛团", {"木工": 60})])
        plans = plan(state)
        self.assertEqual({}, by_hand.gains(plans.now, plans.best))

    def test_all_together(self):
        state = home([{"name": "砍树点", "pets": "a"}, {"name": "水晶台"}],
                     [pet("a", "毛团", {"砍树": 10}), pet("b", "毛团", {"砍树": 60}), pet("c", "石墩", {"挖晶": 60})])
        plans = plan(state)
        got = by_hand.gains(plans.now, plans.best)
        total = dict(by_hand.together(got))
        self.assertEqual({"木头", "树皮", "红水晶", "蓝水晶"}, set(total))
        self.assertAlmostEqual(dict(got["砍树点"].items)["木头"], total["木头"])
        self.assertEqual(sorted(total.values(), reverse=True), list(total.values()))


class Saved(unittest.TestCase):
    """上次看到的家园：什么时候看的、看到什么、哪里没看清。"""

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "now.json"

    def test_never_looked(self):
        self.assertIsNone(by_hand.saved(self.path))

    def test_what_was_kept(self):
        self.path.write_text(json.dumps({"at": "2026-12-22 16:40:51", "home": {"level": 3}, "missing": ["家园等级没有读到。"]}, ensure_ascii=False), "utf-8")
        got = by_hand.saved(self.path)
        self.assertEqual(("2026-12-22 16:40:51", {"level": 3}, ("家园等级没有读到。",)), (got.at, got.home, got.missing))

    def test_broken_file(self):
        for text in ("{", "[]", '{"at": 3}', '{"at": "2026-12-22 16:40:51", "home": [], "missing": []}'):
            self.path.write_text(text, "utf-8")
            with self.subTest(text=text), self.assertRaises(by_hand.Broken):
                by_hand.saved(self.path)


if __name__ == "__main__":
    unittest.main()
