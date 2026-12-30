"""操作清单和放生把关（petbox.plan）：排除的永远不进清单；没有用户亲手点的、对得上这一份清单的确认，一只都不放。"""
import ast
import hashlib
import hmac
import json
import time
import unittest
from collections import namedtuple
from dataclasses import asdict, fields, replace
from pathlib import Path
from unittest.mock import patch

from src.kibo.home import crew, data as homes
from src.kibo.petbox import plan, rules
from src.kibo.petbox.data import NOTHING
from src.kibo.petbox.store import Sight

try:
    from . import test_petbox_store as other
    from .test_home_model import RAW_DATA as HOME_DATA
    from .test_petbox_kit import GRID, NOW, PLAIN, anyone, facts, fill, open_store, pet, ready, rng, sight, snapshot
except ImportError:
    import test_petbox_store as other
    from test_home_model import RAW_DATA as HOME_DATA
    from test_petbox_kit import GRID, NOW, PLAIN, anyone, facts, fill, open_store, pet, ready, rng, sight, snapshot

BOOK = facts(wild=[11, 21, 31, 32, 33, 100, 101])          # 102 只能孵蛋得到，22 也是
OFF = {name: {"on": False} for name in rules.RULES}
Clicked = namedtuple("Clicked", "plan count at nonce seal")


class Dialog:
    """假的确认窗口。真的那个在界面里：密钥只在它手上，点一下出一张。"""

    def __init__(self):
        self.key, self.pressed = b"only the dialog knows", 0

    def seal(self, *parts):
        return hmac.new(self.key, repr(parts).encode(), hashlib.sha256).hexdigest()

    def press(self, sheet, now=NOW, **lie):
        self.pressed += 1
        parts = {"plan": sheet.digest, "count": sheet.count, "at": now, "nonce": f"第{self.pressed}次"} | lie
        return Clicked(**parts, seal=self.seal(*parts.values()))

    def genuine(self, approval):
        return hmac.compare_digest(self.seal(*approval[:4]), approval.seal)


def sheets(*pets, settings=OFF, now=NOW, book=BOOK, needs=ready(), **more):
    return plan.make(snapshot(*pets, **more), book, settings, needs, now)


class RandomWarehouses(unittest.TestCase):
    """1000 份随机仓库、任意开关：放生清单里从不出现该排除的。判断「该不该排除」在这里另写一遍，不借用规则模块。"""
    MATTERS = set(PLAIN) - {"hobby", "labour", "talents", "trained"}           # 有一样没看清就不许放的；这四样现在的画面上读不到，只写明白

    def settings(self, dice):
        loose = dice.random() ** 3                    # 每份仓库松紧不一样，多数很松：放得多才考得出排除项
        def some(rule):
            return {"on": dice.random() < loose} | {key: dice.randint(low, high) for key, (_, low, high) in rule.numbers.items()}
        if dice.random() < .1:
            return dice.choice((OFF, None, "乱写", *rules.PRESETS.values()))
        return {name: some(rule) for name, rule in rules.RULES.items()} | {
            "daily": dice.randint(-5, 60), "boxes": {"home": dice.randint(0, 2), "release": dice.randint(0, 2)}}

    def warehouse(self, dice):
        pets, stay = [], set()
        for n in range(1, dice.randint(10, 60)):
            values = anyone(dice, (11, 12, 13, 21, 22, 31, 32, 33, 100, 101, 102, 999))
            if dice.random() < .7:                    # 多造一些真能放的
                values |= {"special": 0, "nickname": "", "locked": False, "duty": "idle", "trained": False}
                values |= {"potentials": [min(v, 6) for v in values["potentials"]]} if dice.random() < .9 else {}
            fixed = {k: anyone(dice, (11, 31))[k] for k in dice.sample(sorted(PLAIN), 2)} if dice.random() < .2 else {}
            fixed |= {"pinned": True} if dice.random() < .08 else {}
            one = pet(n, at=NOW - dice.choice((0, 60, 3600, 90000)) if dice.random() < .2 else NOW, box=1 + n // 30, slot=1 + n % 30,
                      doubt="说不准" if dice.random() < .04 else "", mine=fixed, **values)
            hazy = {k for k in PLAIN if dice.random() < .01}
            for k in hazy:
                one.cells[k] = replace(one.cells[k], sure=dice.choice((0., .5, .89)), read=dice.choice((None, one.cells[k].read)))
            pets.append(one)
            says = {k: {values[k]} - ({values[k]} if k in hazy else set()) | ({fixed[k]} if k in fixed else set())
                    for k in ("species", "special", "nickname", "locked", "duty", "trained")}
            six = [v for k, v in (*values.items(), *fixed.items()) if k == "potentials" and (k in fixed and v is fixed[k] or k not in hazy)]
            if (says["special"] - {0} or says["species"] & {22, 31, 32, 102, 999} or any(max(v) > 6 for v in six) or True in says["locked"] or True in says["trained"]
                    or says["duty"] - {"idle"} or says["nickname"] - {""} or "pinned" in fixed or one.doubt
                    or hazy & self.MATTERS - set(fixed) or (one.last < NOW - 86400 and self.MATTERS - set(fixed))):
                stay.add(n)
        return pets, stay

    def test_the_excluded_never_appear(self):
        released = excluded = 0
        started = time.perf_counter()
        for seed in range(1000):
            dice = rng(seed)
            pets, stay = self.warehouse(dice)
            done, settings = dice.choice((0, 0, 0, 7, 19, 20, 25)), self.settings(dice)
            made = sheets(*pets, settings=settings, released=done, boxes={1: NOW, 2: NOW})
            chosen = {item.pet for item in made["release"].items}
            self.assertEqual(set(), chosen & stay, f"第 {seed} 份仓库")
            unread = [i for i in made["release"].items if any(not p.cell(n).clear for p in pets if p.id == i.pet for n in set(PLAIN) - self.MATTERS)]
            self.assertFalse([i for i in unread if "放之前自己看一眼" not in i.why])
            self.assertEqual(bool(unread), "放之前自己看一眼" in made["release"].note)
            self.assertLessEqual(len(chosen) + done, max(20, done))
            for op in ("lock", "relocate", "release"):
                self.assertFalse([i for i in made[op].items if any(p.id == i.pet and p.pinned for p in pets)])
            released, excluded = released + len(chosen), excluded + len(stay)
        self.assertGreater(released, 2000, "放出来的太少，这个测试就是空的")
        self.assertGreater(excluded, 15000)
        self.assertLess(time.perf_counter() - started, 60)


class PinnedForReal(other.SimulationTests):
    """端到端推演：标了别动（标的时候细节看过）→ 仓库大乱 → 只看格子读一遍 → 逐只点开看 → 规则全关出清单。"""
    test_with_full_details_everyone_is_recognised = test_a_pin_never_silently_falls_off = None      # 只借它造世界的办法

    def test_the_marked_one_is_never_on_the_list(self):
        listed = 0
        for seed in range(150):
            dice, box, fresh = rng(seed), open_store(self), iter(range(1000, 2000))
            world = {place: one | {"nickname": "", "trained": False, "potentials": [min(v, 6) for v in one["potentials"]]} for place, one in self.world(dice, True).items()}
            self.read(dice, box, world)
            marked = dice.sample([p.id for p in box.pets()], 4)
            for pid in marked:
                box.pin(pid)
            truth = {world[p.box, p.slot]["true"] for p in box.pets() if p.id in marked}
            self.change(dice, world, fresh, True)
            self.read(dice, box, world, GRID)
            again = set()
            for place, one in world.items():
                if box.detail(*place, {k: (v, .99) for k, v in one.items() if k != "true" and k not in GRID}) is None:
                    again.add(place[0])
            if again:                                   # 格子里已经换了一只：那一屋连细节重读
                box.take({b: [Sight(*p, {k: (v, .99) for k, v in one.items() if k != "true"}) for p, one in world.items() if p[0] == b]
                          for b in again}, len(world))
            for item in plan.make(box.snapshot(), BOOK, OFF, ready(), NOW)["release"].items:
                listed += 1
                self.assertNotIn(world[item.box, item.slot]["true"], truth, f"第 {seed} 轮")
        self.assertGreater(listed, 500)


class ReleaseSheet(unittest.TestCase):
    def test_what_is_on_the_sheet(self):
        made = sheets(pet(1), pet(2, locked=True), pet(3, grade=1, box=4))["release"]
        self.assertEqual((2, 3, 1, [3, 1]), (made.count, made.total, made.after, [i.pet for i in made.items]))     # 最差的排前面
        item = made.items[0]
        self.assertEqual(("石一", 4, 3), (item.name, item.box, item.slot))
        self.assertIn("第 4 屋第 3 格", made.text)
        for word in ("石一", "10 级", "评分 F", "打瞌睡", "规则全关着"):
            self.assertIn(word, made.text)

    def test_what_was_not_looked_at_is_on_top_and_on_the_line(self):
        """爱好、工分这几样没看过的能放，可是用户点头之前要看得见：清单开头写有几只，那一行写是哪几样。"""
        made = sheets(pet(1, blank=("labour", "hobby")), pet(2), pet(3, blank=("trained",)))["release"]
        self.assertEqual([1, 2, 3], [item.pet for item in made.items])
        self.assertEqual("有 2 只没看在家园的工分、爱好、养没养过，放之前自己看一眼", made.note)
        self.assertEqual(made.note, made.text.splitlines()[1])
        said = [item.why.partition("没看它")[2] for item in made.items]
        self.assertEqual(["在家园的工分、爱好，放之前自己看一眼", "", "养没养过，放之前自己看一眼"], said)
        self.assertNotIn("工种评分没看清", made.text)                  # 同一件事不说两遍
        self.assertEqual("", sheets(pet(1))["release"].note)
        self.assertNotIn("自己看一眼", sheets(pet(1, blank=("labour",)), released=20)["release"].note)       # 一只都没排上，就不说这个

    def test_only_todays_share(self):
        many = [pet(n) for n in range(1, 31)]
        self.assertEqual((plan.BATCH, 18), (sheets(*many)["release"].count, sheets(*many)["release"].left))            # 一张最多 12 只
        fewer = sheets(*many, settings=OFF | {"daily": 3})["release"]
        self.assertEqual((3, 27), (fewer.count, fewer.left))
        self.assertEqual(plan.BATCH, sheets(*many, settings=OFF | {"daily": 99})["release"].count)
        self.assertEqual(5, sheets(*many, released=15)["release"].count)
        full = sheets(*many, released=20)["release"]
        self.assertEqual((0, 30), (full.count, full.left))
        self.assertIn("名额", full.note)
        for released, most in ((0, 20), (15, 5), (20, 0)):                          # 一张放不完的，今天还能再出一张
            sheet = sheets(*many, released=released)["release"]
            self.assertEqual(most, plan.today(sheet, snapshot(*many, released=released), rules.tidy(OFF)))

    def test_numbers_must_add_up_before_there_is_a_sheet(self):
        for more, word in (({"shown": 3}, "对不上"), ({"shown": None}, "总数"), ({"lost": (pet(9, hobby=2, mine={"pinned": True}),)}, "没找到")):
            with self.subTest(word=word):
                made = sheets(pet(1), pet(2), **more)["release"]
                self.assertEqual((0, ()), (made.count, made.items))
                self.assertIn(word, made.note)
        self.assertIn("没有奇波资料", sheets(pet(1), book=NOTHING)["release"].note)

    def test_the_home_comes_first(self):
        """没看过家园、还有换上去更好的，一只都不放。不说家园怎么样的，就当没看过。"""
        for needs, word in ((rules.Needs(), "还没看过家园"), (rules.Needs(first="家园还有 2 只换上去更好"), "换上去更好")):
            made = sheets(pet(1), needs=needs)
            self.assertEqual(0, made["release"].count)
            self.assertIn(word, made["release"].note)
        self.assertEqual(1, sheets(pet(1))["release"].count)
        self.assertEqual([2], [item.pet for item in sheets(pet(1), pet(2), needs=ready(hold={1: "先留着"}))["release"].items])


class HomeFirst(unittest.TestCase):
    """家园还差什么、哪几只先留着。换谁听 home/crew.py 的 choose()，这里不另算一套；小屋里谁在哪一格，看 now.json 那一份。"""
    AT = "2027-01-15 15:00:00"

    def setUp(self):
        self.data = self.enterContext(patch.object(homes, "load", return_value=homes.HomeData.from_dict(HOME_DATA)))

    @staticmethod
    def one(where, labor, score, species="毛团"):
        """where：数字是中枢第几只，(间, 格) 是还在小屋里的。"""
        spot = f"中枢第 {where} 只" if type(where) is int else f"第 {where[0]} 间小屋第 {(where[1] - 1) // 4 + 1} 行第 {(where[1] - 1) % 4 + 1} 只"
        return {"id": spot, "species": species, "labors": {labor: score}}

    def crew(self, inside=(50,), boxed=(), labor=3, places=((2, "采集", True),), at=AT, species=1, **more):
        """家园中枢的那一份，照 crew.json 存着的样子给。inside 是中枢里几只的分，boxed 是筛出来的名单上几只的分，None 是名单没看成。"""
        def kibo(n, score, busy=""):
            return crew.Kibo(species, HOME_DATA["species"][species - 1]["name"], False, ((labor, score, ""),), f"{'中枢' if busy else '筛出来的'}第 {n} 只", busy)
        saved = crew.Saved(at, len(inside), len(inside), list(map(list, places)), hub=[kibo(n, score, crew.IN_HUB) for n, score in enumerate(inside, 1)],
                           lists={} if boxed is None else {labor: [kibo(n, score) for n, score in enumerate(boxed, 1)]}, **more)
        return json.loads(json.dumps(asdict(saved)))

    def ask(self, *pets, box=None, **more):
        raw = {"at": self.AT, "missing": [], "level": 1, "buildings": [], "pets": list(pets or [self.one((1, 1), "砍树", 20)]), "crew": self.crew(), "hole": ""} | more
        return plan.home_first(raw, box or snapshot(), now=NOW)

    def test_never_looked(self):
        self.assertEqual(rules.Needs(), plan.home_first(None, snapshot()))
        self.assertIn(plan.WHOLE, rules.Needs().first)

    def test_the_switch_is_called_what_the_page_calls_it(self):
        from src.ui.texts import t
        self.assertEqual(t("homework.c_whole"), plan.WHOLE)

    def test_cannot_make_sense_of_it(self):
        self.assertEqual("", self.ask().first)
        for more in ({"level": "乱写"}, {"at": None}, {"crew": {"hub": 1}}, {"crew": self.crew(places=((99, "采集", True),))}):
            self.assertIn("看不明白", self.ask(**more).first)
        self.data.side_effect = homes.NoHomeData("没有")
        self.assertIn("看不明白", self.ask().first)

    def test_half_a_look_is_no_look(self):
        """小屋里一只都没有、中枢里该换谁没看过、那一份是更早一趟的，都当没看过。"""
        self.assertIn("没看全", self.ask(self.one(1, "砍树", 20)).first)
        for old in (None, self.crew(at="2027-01-15 14:59:59")):
            said = self.ask(crew=old).first
            self.assertIn("还不知道家园中枢里该换谁", said)
            self.assertIn(f"不用打开「{plan.WHOLE}」", said)         # 小屋那一份是新的，只缺中枢，别叫他从头翻

    def test_the_boxes_have_to_be_looked_at_after_a_swap(self):
        """自己进游戏换了，又只重看了中枢：小屋那一份还当刚换上去的那只闲着，要带着小屋再看一遍。"""
        pets = self.one(1, "砍树", 30), self.one((1, 1), "砍树", 60), self.one((1, 2), "砍树", 20)
        ask = lambda *scores: self.ask(*pets, crew=self.crew(scores, (), at="2027-01-15 15:30:00", places=[(2, "采集", True)] * len(scores)), box=snapshot(pet(1, species=1))).first
        self.assertEqual("", ask(30))
        said = ask(60)
        self.assertIn("家园中枢里换过奇波", said)
        self.assertIn(plan.LOOK, said)
        self.assertIn("家园中枢里换过奇波", ask(30, 60), "空着的位置补了一只，也一样")
        self.assertEqual("", ask(31), "涨了分、那一趟没认清的，小屋里没有一样的：不拦，不然怎么看都过不去")

    def test_an_old_look_does_not_count(self):
        self.assertIn("家园是 10 天前看的", self.ask(at="2027-01-05 15:00:00").first)
        self.assertIn("家园是 1 天前看的", self.ask(at="2027-01-14 15:00:00").first)

    def test_it_says_what_the_home_page_says(self):
        """那边劝换几只、换谁，这里就等换了那几只，话也一样；那边说不用换，小屋里分再高一点也不拦。"""
        for inside, boxed, many in (((40, 45), (60, 70), 2), ((50, 45), (60,), 1), ((50,), (51,), 0), ((50,), (), 0)):
            with self.subTest(inside=inside, boxed=boxed):
                hub = self.crew(inside, boxed, places=[(2, "采集", True)] * len(inside))
                swaps, _notes = crew.choose(crew.Saved.load(hub), self.data.return_value)
                said = self.ask(*(self.one((1, n), "砍树", score) for n, score in enumerate(boxed, 1)), self.one((1, 9), "砍树", 10), crew=hub, box=snapshot(pet(1, species=1)))
                self.assertEqual(many, len(swaps))
                if not many:
                    self.assertEqual(rules.Needs(first=""), said)
                    continue
                self.assertIn(f"家园还有 {many} 只换上去更好", said.first)
                for swap in swaps:
                    self.assertIn(swap.building, said.first)

    def test_marked_ones_need_not_move_in(self):
        """不想换上去的，标了「别动」就不再拦着：它本来也放不掉。标在看完家园以后也算。"""
        pets, hub = self.one((1, 1), "砍树", 60), self.crew((30,), (60,))
        self.assertIn("换上去更好", self.ask(pets, crew=hub, box=snapshot(pet(1, species=1))).first)
        self.assertEqual(rules.Needs(first=""), self.ask(pets, crew=hub, box=snapshot(pet(1, species=1, mine={"pinned": True}))))

    def test_another_of_the_marked_kind_stays(self):
        """同一种的两只，只有一只标了「别动」：家园里认不出是哪一只，整种没比。没标的那只没有人说过用不上，先留着。"""
        pets = self.one((1, 1), "砍树", 10), self.one((1, 2), "砍树", 60)
        box = snapshot(pet(1, species=1, mine={"pinned": True}), pet(2, species=1))
        said = self.ask(*pets, crew=self.crew((30,), (60, 10)), box=box)
        self.assertEqual(("", [2]), (said.first, list(said.hold)))
        self.assertIn("有一种标了「别动」，没比", said.hold[2])
        self.assertEqual(rules.Needs(first=""), self.ask(*pets, crew=self.crew((59,), (60, 10)), box=box), "比了也不会劝换的，不多留")

    def test_one_whose_talent_was_not_read_stays(self):
        """名单上有天赋、卡没看成的：分不在最前面也留住它，它可能才是该换上去的。"""
        hub = self.crew((60,), (62, 63))
        hub["lists"]["3"][0]["labors"] = [[3, 62, "金"]]
        said = self.ask(self.one((1, 1), "砍树", 62), self.one((1, 2), "砍树", 63), crew=hub, box=snapshot(pet(1, species=1), pet(2, species=1)))
        self.assertEqual(("", [1, 2]), (said.first, sorted(said.hold)))
        self.assertIn("天赋没看到", said.hold[1])

    def test_a_place_left_empty_comes_first(self):
        """上一回撤了一只没补上：撤下来的那只正闲在小屋里，补上以前不许放。"""
        self.assertEqual("上一回没换完。请你去补上，再看一遍家园", self.ask(hole="上一回没换完。请你去补上，再看一遍家园。").first)

    def test_work_that_was_not_compared_keeps_its_best(self):
        """名单没看成的、锁着没认出是谁的、中枢里人不够的、这会儿停着的：那边没有劝换，可也没说够用。小屋里会的先留住，和位置一样多。"""
        pets = [self.one((1, 1), "砍树", 20), self.one((1, 2), "砍树", 60), self.one((1, 3), "砍树", 40)]
        box = snapshot(*(pet(n, species=1) for n in (1, 2, 3)))
        two = [(2, "采集", True)] * 2
        for hub, want, why in ((self.crew((50,), None), [2], "名单没看成"), (self.crew((50,), (), frozen=[3]), [2], "锁着精确派驻"),
                               (self.crew((50,), (), places=two), [2, 3], "要 2 只，中枢里只有 1 只会"), (self.crew((50,), ()), [], ""),
                               (self.crew((50,), None, places=[(2, "采集", False)]), [2], "这会儿都停着"),
                               (self.crew((50,), (), places=[(2, "采集", True), (2, "采集", False)]), [2, 3], "有几座这会儿停着")):
            with self.subTest(why=why):
                said = self.ask(*pets, crew=hub, box=box)
                self.assertEqual(("", want), (said.first, sorted(said.hold)))
                self.assertTrue(all(why in words and "会砍树，" in words for words in said.hold.values()))

    def test_what_the_home_could_not_read_stays(self):
        """种类、几分没看清的，算不出用不用得上，只留住那一只。在中枢里的不算。"""
        seats = [[1, 1, 1, ""], [1, 2, None, ""], [1, 3, 11, "派驻中"], [2, 5, 11, ""]]
        said = self.ask(seats=seats, box=snapshot(pet(1, species=1), pet(2), pet(3), pet(5, box=2)))
        self.assertEqual(("", [2, 5]), (said.first, list(said.hold)))
        moved = self.ask(seats=seats, box=snapshot(pet(1, species=1), pet(5, box=2, species=12), boxes={1: NOW, 2: NOW}))
        self.assertIn("换过位置", moved.first)

    def test_what_was_left_out_is_written_down(self):
        """小屋没看全的不拦，写在单子上；和小屋无关的不写。"""
        said = self.ask(missing=["小屋看了 3 间，别的小屋里的奇波没算进来。", "点亮了哪些心得没有读，估出来的产量会偏低。", "第 4 座没看清是什么建筑，没算进去。"])
        self.assertEqual(("", "家园有 1 处没看清，那里的奇波没算进来（小屋看了 3 间，别的小屋里的奇波没算进来）"), (said.first, said.note))
        self.assertIn(said.note, sheets(pet(1), needs=said)["release"].note)


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.box, self.dialog = open_store(self), Dialog()
        fill(self.box, *(sight(1, n) for n in range(1, 31)))
        self.sheet = self.make()

    def make(self, now=NOW, **settings):
        return plan.make(self.box.snapshot(now), BOOK, OFF | settings, ready(), now)["release"]

    def ask(self, sheet=None, approval=None, now=NOW + 1, genuine=None, needs=ready()):
        return plan.accept(sheet or self.sheet, approval, self.box, genuine or self.dialog.genuine, now, needs)

    def refused(self, word, *args, **kwargs):
        before = self.box.released_today(NOW)
        problems = self.ask(*args, **kwargs)
        self.assertIn(word, "；".join(problems))
        self.assertEqual(before, self.box.released_today(NOW))      # 拒绝了就不占名额、也不作废别的东西
        return problems

    def test_a_real_click_works_once(self):
        approval = self.dialog.press(self.sheet)
        self.assertEqual((), self.ask(approval=approval))
        self.assertEqual(plan.BATCH, self.box.released_today(NOW))
        self.refused("用过", approval=approval)

    def test_the_home_is_asked_about_again_at_the_door(self):
        """出清单以后又看了一遍家园：还有更好的没换，就不放行。不给的当没看过。"""
        self.refused("家园还有 1 只换上去更好", approval=self.dialog.press(self.sheet), needs=rules.Needs(first="家园还有 1 只换上去更好"))
        self.refused("第 1 格）：先留着", approval=self.dialog.press(self.sheet), needs=ready(hold={self.sheet.items[0].pet: "先留着"}))
        self.assertIn("还没看过家园", "；".join(plan.accept(self.sheet, self.dialog.press(self.sheet), self.box, self.dialog.genuine, NOW + 1)))

    def test_more_than_fit_on_the_last_sheet(self):
        with patch.object(plan, "BATCH", 20):
            many = self.make()
        self.refused("一次最多放 12 只", sheet=many, approval=self.dialog.press(many))

    def test_no_approval(self):
        self.refused("亲手")

    def test_forged_approval(self):
        real = self.dialog.press(self.sheet)
        self.refused("不是你", approval=real._replace(seal="0" * 64))
        self.refused("不是你", approval=real._replace(at=NOW + 1))
        self.refused("不是你", approval=real, genuine=lambda approval: "看着像")     # 只认明确的 True
        other = Dialog()
        other.key = b"someone else"
        self.refused("不是你", approval=other.press(self.sheet))

    def test_expired(self):
        approval = self.dialog.press(self.sheet)
        self.refused("过期", approval=approval, now=NOW + plan.CONFIRM_S + 1)
        self.refused("过期", approval=approval, now=NOW - 1)
        self.refused("过期", approval=self.dialog.press(self.sheet, at=float("nan")))
        self.assertEqual((), self.ask(approval=approval, now=NOW + plan.CONFIRM_S))

    def test_changing_one_word_voids_it(self):
        approval, first = self.dialog.press(self.sheet), self.sheet.items[0]
        changed = {"pet": 999, "box": 9, "slot": 99, "name": "石二", "looks": first.looks + " ", "why": "别的理由", "to": (1, 1),
                   "stamp": "x"}
        self.assertEqual(set(changed), {f.name for f in fields(first)})
        for name, value in changed.items():
            with self.subTest(item=name):
                other = replace(self.sheet, items=(replace(first, **{name: value}), *self.sheet.items[1:]))
                self.refused("改过", sheet=other, approval=approval)
        changed = {"op": "lock", "made_at": NOW + 1, "total": 31, "count": 19, "left": 9, "note": "。", "items": self.sheet.items[::-1]}
        self.assertEqual(set(changed), {f.name for f in fields(self.sheet)})
        for name, value in changed.items():
            with self.subTest(plan=name):
                self.refused("改过", sheet=replace(self.sheet, **{name: value}), approval=approval)
        self.assertEqual((), self.ask(approval=approval))

    def test_numbers_do_not_match(self):
        self.refused("数量", approval=self.dialog.press(self.sheet, count=19))
        items = self.sheet.items
        for wrong in (replace(self.sheet, count=19), replace(self.sheet, items=items[:-1]), replace(self.sheet, items=(*items[:-1], items[0]))):
            self.refused("数量", sheet=wrong, approval=self.dialog.press(wrong))      # 清单本身就写错了，点了也不行

    def test_the_warehouse_changed_meanwhile(self):
        approval = self.dialog.press(self.sheet)
        fill(self.box, *(sight(1, n) for n in range(1, 32)))
        self.refused("多了或少了", approval=approval)
        fill(self.box, *(sight(1, n) for n in range(1, 31)), total=31)
        self.refused("对不上", approval=approval)

    def test_one_of_them_changed_meanwhile(self):
        victim = self.sheet.items[3]
        for name, change in (("别动", lambda: self.box.pin(victim.pet)), ("锁", lambda: self.box.correct(victim.pet, "locked", True)),
                             ("不一样", lambda: self.box.correct(victim.pet, "grade", 9)),
                             ("不一样", lambda: fill(self.box, *(sight(1, n, level=11 if n == victim.slot else 10) for n in range(1, 31))))):
            with self.subTest(name=name):
                approval = self.dialog.press(self.sheet)
                change()
                self.refused(victim.name, approval=approval)
                self.refused(name, approval=approval)
                self.box.pin(victim.pet, False)
                self.box.undo(victim.pet, "locked")
                self.box.undo(victim.pet, "grade")

    def test_what_was_not_looked_at_does_not_stop_it_at_the_door(self):
        """没看工分、爱好的，清单上写明白了、用户也点了：放得过去，动手前再问一次也一样。"""
        self.box.wipe()
        fill(self.box, *(sight(1, n, only=set(PLAIN) - {"labour", "hobby", "talents", "trained"}) for n in range(1, 31)))
        sheet = self.make()
        self.assertEqual(plan.BATCH, sheet.count)
        self.assertIn("放之前自己看一眼", sheet.note)
        self.assertEqual((), self.ask(sheet=sheet, approval=self.dialog.press(sheet)))
        self.assertEqual("", plan.recheck(sheet.items[0], self.box, NOW + 60))
        fill(self.box, *(sight(1, n, trained=n == sheet.items[0].slot) for n in range(1, 31)))       # 后来看出来养过
        self.assertIn("养过", plan.recheck(sheet.items[0], self.box, NOW + 60))

    def test_readings_get_old(self):
        later = NOW + rules.FRESH_S + 5
        self.refused("超过一天", approval=self.dialog.press(self.sheet, now=later), now=later)

    def test_daily_limit(self):
        self.assertTrue(self.box.book("早上那次", "别的清单", range(100, 115), 20, NOW - 60))
        self.refused("超过今天的名额", approval=self.dialog.press(self.sheet))
        small = self.make()
        self.assertEqual(5, small.count)
        self.assertEqual((), self.ask(sheet=small, approval=self.dialog.press(small)))
        self.assertEqual(0, self.make().count)

    def test_the_users_lower_limit_counts_at_the_door_too(self):
        """清单出好以后用户才把上限改小：按改小以后的算。"""
        self.box.save_settings({"daily": 4})
        self.refused("超过今天的名额", approval=self.dialog.press(self.sheet))
        self.box.save_settings({"daily": 500})
        self.assertEqual((), self.ask(approval=self.dialog.press(self.sheet)))

    def test_a_new_day_starts_at_four(self):
        """NOW 是北京时间下午 4 点：过了凌晨 4 点才有新名额。"""
        self.assertTrue(self.box.book("今天", "别的清单", range(100, 120), 20, NOW))
        self.assertEqual([20, 0], [self.box.released_today(NOW + 3600 * h) for h in (11.9, 12.1)])

    def test_only_release_sheets(self):
        lock = plan.make(self.box.snapshot(), BOOK, now=NOW)["lock"]
        self.refused("放生清单", sheet=lock, approval=self.dialog.press(lock))
        empty = replace(self.sheet, items=(), count=0)
        self.refused("放生清单", sheet=empty, approval=self.dialog.press(empty))

    def test_nonce_must_be_there(self):
        for nonce in (None, "", 7):
            self.refused("用过", approval=self.dialog.press(self.sheet, nonce=nonce))

    def test_after_the_work_is_done(self):
        """做到一半停了：放掉的记下来，没放成的名额还回来。"""
        approval = self.dialog.press(self.sheet)
        with self.assertRaises(ValueError):
            self.box.mark_released(self.sheet.items[0].pet, approval.nonce)        # 还没放行
        self.assertEqual((), self.ask(approval=approval))
        for item in self.sheet.items[:3]:
            self.box.mark_released(item.pet, approval.nonce)
        with self.assertRaises(ValueError):
            self.box.mark_released(self.sheet.items[0].pet, approval.nonce)
        self.box.close_release(approval.nonce)
        self.assertEqual((3, 27), (self.box.released_today(NOW), len(self.box.pets())))
        self.refused("用过", approval=approval)
        self.assertEqual(0, self.make().count)                  # 游戏显示的总数还是旧的：先重新读一遍
        fill(self.box, *(sight(p.box, p.slot) for p in self.box.pets()))
        self.assertEqual((plan.BATCH, 15), (self.make().count, self.make().left))

    def test_only_what_was_on_the_sheet_can_be_booked_off(self):
        approval = self.dialog.press(self.sheet)
        self.assertEqual((), self.ask(approval=approval))
        others = {p.id for p in self.box.pets()} - {i.pet for i in self.sheet.items}
        with self.assertRaisesRegex(ValueError, "不在"):
            self.box.mark_released(min(others), approval.nonce)

    def test_wiping_the_list_does_not_give_the_share_back(self):
        """放完、清空、再结一次账：今天的名额还是用掉了。"""
        approval = self.dialog.press(self.sheet)
        self.assertEqual((), self.ask(approval=approval))
        for item in self.sheet.items:
            self.box.mark_released(item.pet, approval.nonce)
        self.box.wipe()
        self.box.close_release(approval.nonce)
        self.assertEqual(plan.BATCH, self.box.released_today(NOW))

    def test_ask_again_before_each_one(self):
        """放行以后要一只只做上好几分钟：中途用户点了别动、锁上了，轮到它时就得停。"""
        self.assertEqual((), self.ask(approval=self.dialog.press(self.sheet)))
        first, second = self.sheet.items[:2]
        self.assertEqual("", plan.recheck(first, self.box, NOW + 60))
        self.box.pin(second.pet)
        self.assertIn("别动", plan.recheck(second, self.box, NOW + 60))
        fill(self.box, *(sight(1, n) for n in range(1, 31) if n != first.slot))
        self.assertIn("不在原来的格子里", plan.recheck(first, self.box, NOW + 60))

    def test_this_package_cannot_make_an_approval(self):
        """整个包里没有造确认的代码：不生成随机数、不签名，也没有哪个函数返回一张确认。"""
        for path in Path(plan.__file__).parent.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = {a.name.split(".")[0] for a in node.names} | {(getattr(node, "module", "") or "").split(".")[0]}
                    self.assertFalse(names & {"secrets", "hmac", "random", "uuid", "os"}, path.name)
                if isinstance(node, ast.Call):
                    self.assertNotIn("Approval", ast.unparse(node.func), path.name)
                if isinstance(node, ast.FunctionDef) and node.returns:
                    self.assertNotIn("Approval", ast.unparse(node.returns), path.name)
        with self.assertRaises(TypeError):
            plan.Approval()


class OtherSheets(unittest.TestCase):
    def test_lock_the_ones_worth_keeping(self):
        on = OFF | {"good": {"on": True, "grade": 6}}
        made = sheets(pet(1, special=1), pet(2, grade=8), pet(3), pet(4, grade=8, locked=True), pet(5, special=1, mine={"pinned": True}),
                      pet(6, special=1, blank=("locked",)), settings=on)["lock"]
        self.assertEqual([1, 2], [i.pet for i in made.items])
        self.assertIn("特殊", made.items[0].why)

    def test_what_needs_a_look(self):
        made = sheets(pet(1, blank=("factors", "labour")), pet(2, blank=("labour",)), pet(3, locked=True, doubt="请看一眼"))["mark"]
        self.assertEqual({1: "没看清：因子", 3: "请看一眼"}, {i.pet: i.why for i in made.items})

    def test_gather_them_in_one_box(self):
        pets = [pet(1, box=1), pet(2, box=1), pet(3, box=5, slot=1), pet(4, box=5, slot=2, locked=True), pet(5, box=1, duty="team")]
        wanted = OFF | {"boxes": {"release": 5}}
        made = sheets(*pets, settings=wanted, boxes={1: NOW, 5: NOW})["relocate"]
        self.assertEqual([(1, (5, 3)), (2, (5, 4))], [(i.pet, i.to) for i in made.items])
        self.assertIn("第 5 屋第 3 格", made.text)
        self.assertEqual(0, sheets(*pets, settings=OFF, boxes={1: NOW, 5: NOW})["relocate"].count)      # 默认不挪
        unread = sheets(*pets, settings=wanted, boxes={1: NOW})["relocate"]
        self.assertEqual(0, unread.count)
        self.assertIn("第 5 屋", unread.note)

    def test_the_target_box_fills_up(self):
        pets = [pet(n, box=2, slot=n) for n in range(1, 5)] + [pet(10 + n, box=5, slot=n, locked=True) for n in range(1, 29)]
        made = sheets(*pets, settings=OFF | {"boxes": {"release": 5}}, boxes={2: NOW, 5: NOW})["relocate"]
        self.assertEqual(([(5, 29), (5, 30)], 2), ([i.to for i in made.items], made.left))

    def test_already_sorted_is_not_sorted_again(self):
        """界面自己已经分过一遍，两千只再分一遍要多花一百多毫秒。只要两张的，别的不出。"""
        settings = rules.tidy(OFF | {"good": {"on": True}, "boxes": {"home": 0, "release": 5}})
        snap = snapshot(*(pet(slot, grade=grade, locked=slot % 2 == 0, special=slot == 3) for slot, grade in enumerate((1, 9, 9, 2, 9, 1), 1)))
        whole, sorted_out = plan.make(snap, BOOK, settings, ready(), NOW), rules.sort_out(snap, BOOK, settings, now=NOW)
        with patch.object(rules, "sort_out", side_effect=AssertionError("又分了一遍")):
            self.assertEqual(whole, plan.draw_up(sorted_out, snap, BOOK, settings, NOW, needs=ready()))
            self.assertEqual({op: whole[op] for op in ("lock", "release")}, plan.draw_up(sorted_out, snap, BOOK, settings, NOW, ("lock", "release"), ready()))
        self.assertTrue(whole["lock"].count and whole["release"].count, "两张都有东西，才比得出来")

    def test_two_thousand_in_two_seconds(self):
        dice, ids = rng(2), [s.id for s in BOOK.everyone()]
        pets = [pet(n, box=1 + n // 30, slot=1 + n % 30, **anyone(dice, ids)) for n in range(1, 2001)]
        started = time.perf_counter()
        made = sheets(*pets, settings=None)
        self.assertLess(time.perf_counter() - started, 2)
        self.assertEqual(2000, made["release"].total)


if __name__ == "__main__":
    unittest.main()
