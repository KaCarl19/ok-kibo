"""自动星结的算盘（src/kibo/capture_plan.py）：机会怎么算、挑哪张卡、账、清单和一次性的凭证。资料都是编的，不碰游戏。"""
import json
import random
import re
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.kibo import capture_plan as plan, catch_cards, catch_skips
from src.kibo.capture_cards import BLUE, GOLD, KINDS, RAINBOW, WHITE
from src.kibo.capture_plan import Book, Plus, Purse, Refused, Rules, Stock, Target, by_tier, chance, choose, weigh
from src.kibo.catch_cards import Pick, Picks
from src.kibo.catch_skips import Row, Skips, could_be
from src.kibo.records import BEIJING

PLAIN, FANCY, FINE, PRECIOUS, GREAT, SHINY, SUPERB, GILDED, FLAWLESS = sorted(KINDS, key=lambda key: KINDS[key].power)
EASY, HARD = "500057", "500042"
SEVEN = [1.1] * 7
FACTS = plan.Facts("1", areas={"xysg": {key: [0, 10, 20, 30, 40, 50, 60] for key in KINDS}},
                   boost={key: {"小怪": SEVEN, "精英": SEVEN, "首领": [1.] * 7} for key in KINDS},
                   fade={rank: [.9, .5, .1] for rank in plan.RANKS}, species={EASY: (15000, 500), HARD: (10000, 500)}, bosses={HARD: .3})


MINE = Skips(rows=(Row(EASY, "猪古力", frozenset({"闪光异色"})),))


def at(text):
    """北京时间 → 秒数。"""
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=BEIJING).timestamp()


class ChanceTests(unittest.TestCase):
    def odds(self, card=PRECIOUS, code=EASY, level=20, hp=1., **plus):
        return chance(FACTS, card, code, level, hp, Plus(**{"survey": 0, **plus}))

    def test_worked_example_from_the_client(self):
        """还原资料里的例子：20 级满血，珍贵卡，连结力 20 是 78.1%，24 以上是 93.75%。"""
        self.assertAlmostEqual(self.odds(link=20), .78125)
        self.assertAlmostEqual(self.odds(link=24), .9375)
        self.assertAlmostEqual(self.odds(link=60), .9375)

    def test_not_knowing_the_link_counts_as_equal(self):
        self.assertEqual(self.odds(), self.odds(link=20))

    def test_three_ranges_of_the_formula(self):
        self.assertAlmostEqual(self.odds(PLAIN, level=60), 1.5 * (1 - 66 / 310) * .005)                  # 卡比等级还弱
        self.assertAlmostEqual(self.odds(PLAIN, level=18), 1.5 * (2 ** 2 / (2 * 6 * 20 + 1) + .005))      # 不上不下
        self.assertAlmostEqual(self.odds(PLAIN, level=8), 1.5 * (1 - .5 * (14 + 8) / 20))

    def test_link_below_the_kibo_fades_fast(self):
        full = self.odds(link=20)
        self.assertAlmostEqual(self.odds(link=19), full * .9)
        self.assertAlmostEqual(self.odds(link=17), full * .1)
        self.assertEqual(self.odds(link=16), 0.)                    # 表里没有的，差太多了，抓不住

    def test_area_bonus_needs_region_and_tier(self):
        self.assertEqual(self.odds(tier=3), self.odds())
        self.assertGreater(self.odds(region="xysg", tier=3), self.odds(region="xysg", tier=1))
        self.assertEqual(self.odds(region="xysg", tier=1), self.odds())

    def test_each_card_already_used_raises_it(self):
        one = self.odds(link=19)
        self.assertAlmostEqual(self.odds(link=19, used=1), one * 1.1)
        self.assertAlmostEqual(self.odds(link=19, used=2), one * 1.1 ** 2)
        self.assertEqual(self.odds(link=60, used=9), 1.)
        self.assertEqual(self.odds(link=19, used=2, rank="首领"), one)

    def test_better_card_lower_blood_never_hurts(self):
        rnd = random.Random(3)
        for _ in range(400):
            level, hp, link = rnd.randint(1, 90), rnd.random(), rnd.randint(1, 90)
            row = [self.odds(key, level=level, hp=hp, link=link) for key in sorted(KINDS, key=lambda key: KINDS[key].power)]
            self.assertTrue(all(0 <= p <= 1 for p in row))
            for a, b in zip(row, row[1:]):
                self.assertLessEqual(a, b + .006 * 1.8)             # 算式三段接缝处有个千分之五的小台阶，客户端里就这样
            self.assertGreaterEqual(self.odds(level=level, hp=hp / 2, link=link) + 1e-9, self.odds(level=level, hp=hp, link=link))

    def test_unknown_things_have_no_number(self):
        for change in (dict(card=RAINBOW), dict(card="别的"), dict(code="1"), dict(level=None), dict(level=0)):
            self.assertIsNone(self.odds(**change), change)
        self.assertIsNone(chance(None, PRECIOUS, EASY, 20))

    def test_odds_at_every_tier_before_raising_it(self):
        """调高大世界档位，奇波的等级跟着涨，连结力不涨：调之前先看每一档许用的卡最好有多大把握。"""
        levels = [[1, 20], [2, 24], [3, 60]]
        got = by_tier(FACTS, EASY, levels, "xysg", Rules(), Plus(link=20, survey=0))
        self.assertEqual([1, 2, 3], list(got))
        best = max((key for key in KINDS if KINDS[key].tint <= BLUE), key=lambda key: KINDS[key].power)
        self.assertAlmostEqual(chance(FACTS, best, EASY, 20, 1., Plus("xysg", 1, 20, 0)), got[1])
        self.assertEqual(0., got[3])                                # 等级高出太多，什么卡都抓不住
        self.assertGreater(got[1], got[2])
        self.assertLess(by_tier(FACTS, EASY, levels, "xysg", Rules(cap=WHITE), Plus(link=20, survey=0))[1], got[1])
        self.assertEqual({}, by_tier(None, EASY, levels, "xysg", Rules()))
        self.assertEqual({}, by_tier(FACTS, "1", levels, "xysg", Rules()))

    def test_stay_or_raise_in_one_sentence(self):
        """默认就在这一档抓。两边的好处坏处都列给用户：把握，和潜能最高能到哪。"""
        tiers = [dict(no=1, name="初之星溯", high=20, potential="C"), dict(no=2, name="启之星泉", high=21, potential="B"), dict(no=5, name="灵之星流", high=70, potential="S")]
        fair, text = weigh(FACTS, EASY, tiers, "xysg", Rules(), 1, 5, Plus(link=20, survey=0))
        self.assertFalse(fair)
        now, high = text.split("；")
        self.assertIn("第 1 档「初之星溯」", now)
        self.assertIn("潜能最高到 C", now)
        self.assertIn("第 5 档「灵之星流」", high)
        self.assertIn("把握大约 0%", high)
        self.assertIn("潜能最高到 S", high)
        self.assertTrue(weigh(FACTS, EASY, tiers, "xysg", Rules(), 1, 2, Plus(link=60, survey=0))[0])
        for facts, code in ((None, EASY), (FACTS, "1")):                # 算不出来就不许替用户调高
            fair, text = weigh(facts, code, tiers, "xysg", Rules(), 1, 5)
            self.assertFalse(fair)
            self.assertIn("把握算不出来", text)
        self.assertEqual((False, ""), weigh(FACTS, EASY, tiers, "xysg", Rules(), 1, 7))         # 没有这一档的资料


class ChooseTests(unittest.TestCase):
    def pick(self, *stocks, left=3, rules=Rules(), **more):
        return choose(stocks, rules, left, **more)

    def test_cheapest_that_is_good_enough(self):
        cards = [Stock(GREAT, 9, .99), Stock(PLAIN, 9, .5), Stock(PRECIOUS, 9, .85), Stock(FANCY, 9, .7)]
        got = self.pick(*cards)
        self.assertEqual((got.do, got.key, got.most), ("throw", PRECIOUS, 3))
        self.assertAlmostEqual(got.total, 1 - .15 ** 3)
        self.assertIn("珍贵的星结卡", got.why)
        self.assertIn("85%", got.why)

    def test_only_the_screen_can_say_throw(self):
        got = self.pick(Stock(PLAIN, 9, None, .3), Stock(PRECIOUS, 9, None, .9))
        self.assertEqual((got.do, got.key), ("look", PRECIOUS))     # 算出来够用，也得先选上它看画面
        got = self.pick(Stock(PLAIN, 9, None, .3), Stock(PRECIOUS, 9, .4, .9), Stock(GREAT, 9, None, .95))
        self.assertEqual((got.do, got.key), ("look", GREAT))        # 画面写的比算的低，换更好的看

    def test_without_the_formula_looks_from_the_cheapest(self):
        cards = [Stock(PLAIN, 9), Stock(FANCY, 9), Stock(PRECIOUS, 9)]
        self.assertEqual((self.pick(*cards).do, self.pick(*cards).key), ("look", PLAIN))
        cards[0] = Stock(PLAIN, 9, .2)
        self.assertEqual(self.pick(*cards).key, FANCY)

    def test_none_is_enough_uses_the_best_allowed(self):
        got = self.pick(Stock(PLAIN, 9, .2), Stock(PRECIOUS, 9, .39), Stock(GREAT, 9, .4), Stock(FLAWLESS, 9, None, .9))
        self.assertEqual((got.do, got.key), ("throw", PRECIOUS))    # 只差一点点的，用便宜的那张
        got = self.pick(Stock(PLAIN, 9, .2), Stock(GREAT, 9, .4))
        self.assertEqual((got.do, got.key), ("throw", GREAT))

    def test_not_worth_it_says_what_would_be(self):
        got = self.pick(Stock(PLAIN, 9, .01), Stock(GREAT, 9, .06), Stock(FLAWLESS, 9, None, .5))
        self.assertEqual((got.do, got.key), ("leave", ""))
        self.assertIn("6%", got.why)
        self.assertIn("金卡", got.why)
        self.assertNotIn("放宽", self.pick(Stock(PLAIN, 9, .01)).why)

    def test_worked_out_too_low_is_looked_at_first(self):
        """算式偏低，高的那几档常常算成零：说不值得投以前，先选上许可的里面最好的那张，看画面写多少。画面上也不到一成才不投。"""
        cards = [Stock(PLAIN, 9, None, .0), Stock(GREAT, 9, None, .0), Stock(FLAWLESS, 9, None, .0)]
        got = self.pick(*cards)
        self.assertEqual(("look", GREAT), (got.do, got.key))
        cards[1] = Stock(GREAT, 9, .6, .0)
        self.assertEqual(("throw", GREAT), (lambda one: (one.do, one.key))(self.pick(*cards)))
        cards[1] = Stock(GREAT, 9, .04, .0)
        got = self.pick(*cards)
        self.assertEqual("leave", got.do)
        self.assertIn(plan.NOT_WORTH, got.why)
        one = choose((Stock(PLAIN, 9, None, .01),), Rules(), 3, only=PLAIN)
        self.assertEqual(("look", PLAIN), (one.do, one.key))

    def test_cap_is_the_users(self):
        gold = Stock(FLAWLESS, 141, .9)
        got = self.pick(gold)
        self.assertEqual(got.do, "leave")
        self.assertIn("蓝卡", got.why)
        self.assertEqual(self.pick(gold, rules=Rules(cap=GOLD)).key, FLAWLESS)

    def test_rainbow_is_never_an_option(self):
        got = self.pick(Stock(RAINBOW, 4, 1., 1.), rules=Rules(cap=GOLD))
        self.assertEqual(got.do, "leave")
        self.assertIn("幻彩", got.why)
        got = self.pick(Stock(RAINBOW, 4, 1., 1.), Stock(PLAIN, 1, .3), rules=Rules(cap=GOLD))
        self.assertEqual(got.key, PLAIN)

    def test_empty_stock_and_no_cards_left(self):
        self.assertEqual(self.pick(Stock(PLAIN, 0, .9)).do, "leave")
        self.assertEqual(self.pick().do, "leave")
        self.assertEqual(self.pick(Stock(PLAIN, 9, .9), left=0).do, "leave")
        self.assertEqual(self.pick(Stock(PLAIN, 2, .9)).most, 2)

    def test_boss_must_be_low_first(self):
        card = Stock(PLAIN, 9, .9)
        self.assertEqual(self.pick(card, line=.3, hp=.8, special=False).do, "weaken")
        self.assertEqual(self.pick(card, line=.3, hp=.25, special=False).do, "throw")
        got = self.pick(card, line=.3, hp=None, special=False)
        self.assertEqual(got.do, "leave")
        self.assertIn("看不清", got.why)

    def test_special_is_never_hit(self):
        for hp in (1., .8, None):
            got = self.pick(Stock(PLAIN, 9, .9), line=.3, hp=hp, special=True)
            self.assertEqual(got.do, "leave")
            self.assertIn("不动手打它", got.why)
        self.assertEqual(self.pick(Stock(PLAIN, 9, .2), softer=.9, special=True).do, "throw")

    def test_ordinary_can_be_weakened_when_it_helps_a_lot(self):
        self.assertEqual(self.pick(Stock(PLAIN, 9, .2), softer=.6, special=False).do, "weaken")
        self.assertEqual(self.pick(Stock(PLAIN, 9, .2), softer=.25, special=False).do, "throw")

    def test_only_the_one_he_picked(self):
        """用户给它指定了卡：不管最高用到哪种，也不用别的卡顶替。"""
        stocks = Stock(PLAIN, 9, .9), Stock(GILDED, 2, .5), Stock(FLAWLESS, 9, .99)
        choice = choose(stocks, Rules(cap=WHITE), 3, only=GILDED)
        self.assertEqual(("throw", GILDED, 2), (choice.do, choice.key, choice.most))
        self.assertEqual(("look", GILDED), (lambda one: (one.do, one.key))(choose((Stock(PLAIN, 9, .9), Stock(GILDED, 2)), Rules(cap=WHITE), 3, only=GILDED)))
        for gone in ((Stock(PLAIN, 9, .9), Stock(GILDED, 0)), (Stock(PLAIN, 9, .9),), ()):
            self.assertEqual(("leave", "你给它指定的「鎏光的星结卡」用完了，没有用别的卡顶替。"), (lambda one: (one.do, one.why))(choose(gone, Rules(), 3, only=GILDED)))
        weak = choose((Stock(PLAIN, 9, .04), Stock(FLAWLESS, 9, .99)), Rules(cap=GOLD), 3, only=PLAIN)
        self.assertEqual(("leave", "你给它指定的「普通的星结卡」只有 4% 的把握，不值得投，也没有用别的卡顶替。"), (weak.do, weak.why))
        self.assertEqual("leave", choose(stocks, Rules(), 0, only=GILDED).do, "张数用完了一样不投")

    def test_words_are_plain(self):
        rnd = random.Random(5)
        for _ in range(300):
            cards = [Stock(key, rnd.randint(0, 3), rnd.choice((None, rnd.random())), rnd.choice((None, rnd.random())))
                     for key in rnd.sample([*KINDS, RAINBOW], rnd.randint(0, 6))]
            got = self.pick(*cards, left=rnd.randint(0, 3), rules=Rules(cap=rnd.randint(WHITE, GOLD)), hp=rnd.choice((None, rnd.random())),
                            line=rnd.choice((.3, 1.)), softer=rnd.choice((None, .9)), special=rnd.random() < .5)
            self.assertTrue(got.why)
            self.assertIsNone(re.search("[A-Za-z_]|None", got.why), got.why)
            self.assertEqual(bool(got.key), got.do in ("throw", "look"))
            self.assertNotEqual(got.key, RAINBOW)


class RulesTests(unittest.TestCase):
    def test_defaults_are_the_owners(self):
        self.assertEqual(plan.rules({}), Rules(cap=BLUE, per_day=10, each=3))
        self.assertEqual(plan.rules(None), Rules())

    def test_reads_settings_and_clamps(self):
        got = plan.rules({plan.CAP: "金卡", plan.PER_DAY: 999, plan.EACH: 99})
        self.assertEqual((got.cap, got.per_day, got.each), (GOLD, plan.MOST_DAY, plan.MOST_EACH))
        got = plan.rules({plan.CAP: "幻彩卡", plan.PER_DAY: -3, plan.EACH: True})
        self.assertEqual((got.cap, got.per_day, got.each), (BLUE, 0, 3))        # 写了没有的颜色，回到默认；张数不能是负的
        self.assertEqual(plan.rules({plan.PER_DAY: "多一点"}).per_day, 10)

    def test_the_three_limits_are_settings_of_the_route_task(self):
        """登记在跑图任务里，默认和没设过一样。能选的里面没有幻彩卡。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask(Mock(), Mock())
        self.assertEqual(["蓝卡", 10, 3], [task.default_config[name] for name in (plan.CAP, plan.PER_DAY, plan.EACH)])
        self.assertEqual(Rules(), plan.rules(task.default_config))
        self.assertEqual({"type": "drop_down", "options": ["白卡", "绿卡", "蓝卡", "紫卡", "金卡"]}, task.config_type[plan.CAP])
        for name, word in ((plan.CAP, "幻彩卡从来不自动用"), (plan.PER_DAY, "最多 50"), (plan.EACH, "最多 10")):
            self.assertIn(word, task.config_description[name])


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.now = Path(folder.name) / "deep" / "capture_log.jsonl", at("2026-12-22 21:00")
        self.enterContext(patch.object(catch_skips, "PATH", Path(folder.name) / "kibo_skips.json"))
        self.enterContext(patch.object(catch_cards, "PATH", Path(folder.name) / "kibo_cards.json"))
        self.enterContext(patch.dict(catch_skips._told, clear=True))
        plan._tickets.clear()

    def book(self):
        return Book(self.path, clock=lambda: self.now)

    def lines(self):
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]


class WholeMarkTests(Case):
    def test_a_card_thrown_before_the_name_was_read(self):
        """离得远、照标记投的，账上还没有是哪一种。走近看清了名字，那一张也算在它身上：不然每只三张会用掉四张。"""
        with patch.object(plan, "faces", return_value={}):
            purse = Purse(plan.agree(plan.Offer("路上碰到的", (), (PLAIN,), 3, 10, (None,)), clock=lambda: self.now), lambda: Rules(per_day=20), self.book(), clock=lambda: self.now)
            for who, result in (("甲", "escaped"), ("乙", "escaped"), ("甲/500132", "escaped")):
                purse.settle(purse.spend(PLAIN, Target(who, EASY), .5), result)
            self.assertEqual((1, ""), purse.left("甲/500132"))
            self.assertEqual((2, ""), purse.left("甲"), "没看清名字的只数自己那几张；飞过去以前问的是 whole")
            self.assertEqual((1, ""), purse.left("甲", whole=True))

    def test_a_card_thrown_after_the_name_was_read(self):
        """反过来：先看清名字投过，后来离得远、照标记再投。还不知道是哪一种的那张，要把这条标记名下的都算上。"""
        with patch.object(plan, "faces", return_value={}):
            purse = Purse(plan.agree(plan.Offer("路上碰到的", (), (PLAIN,), 3, 10, (None,)), clock=lambda: self.now), lambda: Rules(per_day=20), self.book(), clock=lambda: self.now)
            for _ in range(2):
                purse.settle(purse.spend(PLAIN, Target("甲/500132", EASY), .5), "escaped")
            purse.settle(purse.spend(PLAIN, Target("甲", "", special="特殊"), .5), "escaped")
            with self.assertRaisesRegex(plan.Refused, "已经用了 3 张"):
                purse.spend(PLAIN, Target("甲", "", special="特殊"), .5)
            with self.assertRaisesRegex(plan.Refused, "已经用了 3 张"):
                purse.spend(PLAIN, Target("甲/500132", EASY), .5)
            purse.settle(purse.spend(PLAIN, Target("甲/500133", EASY), .5), "escaped")          # 走近看清了是另一只的，照它自己的算

    def test_before_flying_there_every_kind_under_the_mark_counts(self):
        """账上记的是「标记/哪一种」。还没飞过去、不知道是哪一种的，拿光标记去问也要数得出来；抓到了、跑没了的从头数。"""
        with patch.object(plan, "faces", return_value={}):
            offer = plan.Offer("路上碰到的", (), (PLAIN,), 3, 10, (None,))
            purse = Purse(plan.agree(offer, clock=lambda: self.now), lambda: Rules(per_day=20), self.book(), clock=lambda: self.now)
            for who, result in (("甲/500132", "escaped"), ("甲/500132", "escaped"), ("甲/500133", "escaped"), ("甲乙/500132", "escaped")):
                purse.settle(purse.spend(PLAIN, Target(who, EASY), .5), result)
            self.assertEqual((3, ""), purse.left("甲"))
            self.assertEqual((0, "在它身上已经用了 3 张，每只最多 3 张。"), purse.left("甲", whole=True))
            again = Purse(plan.agree(offer, clock=lambda: self.now), lambda: Rules(per_day=20), self.book(), clock=lambda: self.now)
            self.assertEqual(0, again.left("甲", whole=True)[0], "下一趟照账数")
            self.assertEqual((2, 3), (again.left("甲乙", whole=True)[0], again.left("乙", whole=True)[0]))
            self.book().finish(self.book().begin(card=PLAIN, target="甲/500132", special=""), "caught")
            self.assertEqual(2, again.left("甲", whole=True)[0])


class BookTests(Case):
    def test_counts_survive_a_restart(self):
        book = self.book()
        self.assertEqual(book.used(), 0)
        one, two, three = (book.begin(card=PLAIN, target="甲") for _ in range(3))
        book.finish(one, "escaped")
        book.finish(two, "back")                                    # 没碰到，卡退回来了
        self.assertEqual(self.book().used(), 2)                     # 第三张没等到结果，算用掉了
        self.book().finish(three, "caught")
        self.assertEqual((self.book().used(), self.book().used(target="甲"), self.book().used(target="乙")), (2, 2, 0))

    def test_day_changes_at_four(self):
        book = self.book()
        book.begin(card=PLAIN)
        self.now = at("2026-12-23 03:59")
        self.assertEqual(book.used(), 1)
        self.now = at("2026-12-23 04:00")
        self.assertEqual(book.used(), 0)
        book.begin(card=PLAIN)
        self.assertEqual(book.used(), 1)

    def test_half_a_line_counts_as_a_card(self):
        """写到一半断电：那一张多半已经投了，宁可多算。"""
        self.book().begin(card=PLAIN)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write('{"id": "x", "at": "2026-')
        self.assertEqual(self.book().used(), 2)
        self.book().begin(card=PLAIN)                               # 接着写不能粘在那半行后面
        self.assertEqual(self.book().used(), 3)

    def test_unreadable_is_not_zero(self):
        self.path.mkdir(parents=True)
        with self.assertRaises(OSError):
            self.book().used()

    def test_nothing_secret_nothing_odd(self):
        id = self.book().begin(card=PLAIN, shown=.5, worked=.6)
        self.book().finish(id, "escaped")
        first, last = self.lines()
        self.assertEqual((first["event"], first["name"], first["shown"], last["event"], last["result"]), ("throw", "普通的星结卡", .5, "result", "escaped"))
        self.assertEqual(first["at"], "2026-12-22 21:00:00")
        with self.assertRaises(ValueError):
            self.book().finish(id, "赢了")

    def test_screen_against_formula(self):
        book = self.book()
        for shown, worked in ((.5, .6), (.3, .3), (None, .2), (.4, None)):
            book.begin(card=PLAIN, shown=shown, worked=worked)
        self.assertEqual([(row["shown"], row["worked"]) for row in book.pairs()], [(.5, .6), (.3, .3)])


class TicketTests(Case):
    def setUp(self):
        super().setUp()
        self.faces = self.enterContext(patch.object(plan, "faces", return_value={}))

    def test_no_card_pictures_no_list(self):
        """没有卡面图样就投不了：清单都不列，别让用户白点头。点过头以后图样没了的，开跑之前也问得出来，凭证还在。"""
        ticket = plan.agree(self.offer(), clock=lambda: self.now)
        self.faces.return_value = None
        for ask in (self.offer, lambda: plan.peek(ticket, lambda: self.now)):
            with self.assertRaisesRegex(Refused, "图样"):
                ask()
        self.faces.return_value = {}
        self.assertEqual(3, plan.peek(ticket, lambda: self.now).each)

    def offer(self, **change):
        given = dict(who="眼前这只异色猪古力", stocks=(Stock(PLAIN, 9, None, .4), Stock(PRECIOUS, 9, None, .8), Stock(FLAWLESS, 9, None, .99), Stock(RAINBOW, 4)),
                     rules=Rules(), book=self.book(), codes=(EASY,))
        return plan.offer(**{**given, **change})

    def purse(self, offer=None, rules=lambda: Rules(), **change):
        return Purse(plan.agree(offer or self.offer(**change), clock=lambda: self.now), rules, self.book(), clock=lambda: self.now)

    def test_list_says_who_what_how_many(self):
        offer = self.offer()
        self.assertEqual((offer.cards, offer.each, offer.most), ((PLAIN, PRECIOUS), 3, 3))
        for word in ("眼前这只异色猪古力", "普通的星结卡", "珍贵的星结卡", "最多 3 张", "40%", "80%", "幻彩"):
            self.assertIn(word, offer.text())
        self.assertNotIn("无瑕", offer.text())
        self.assertIsNone(re.search("[A-Za-z_]|None", offer.text()))

    def test_list_for_a_whole_trip(self):
        offer = self.offer(who="这一趟遇到的特殊奇波", kibos=5, codes=(), stocks=None)
        self.assertEqual(offer.most, 10)                            # 每只 3 张、五只，今天只剩 10 张
        self.assertEqual(offer.cards, (PLAIN, FANCY, FINE, PRECIOUS, GREAT))
        self.assertNotIn("%", offer.text())
        for _ in range(4):
            self.book().begin(card=PLAIN)
        self.assertEqual(self.offer(kibos=5).most, 6)

    def test_list_says_what_is_left_alone(self):
        """点头的人要看得到：哪几种不抓。"""
        self.assertIn("没有点名不抓的，哪种特殊的都抓。", self.offer().text())
        catch_skips.save(MINE)
        self.assertEqual(MINE, self.offer().skips)
        self.assertIn("每只最多 3 张，这一回一共最多 3 张。\n不抓、只叫你来的：猪古力的闪光异色。\n星结卡用掉就没了", self.offer().text())
        self.assertEqual(Skips(), self.offer(skips=Skips()).skips)

    def test_no_list_when_the_skips_cannot_be_read(self):
        catch_skips.PATH.write_text("坏的", encoding="utf-8")
        with self.assertLogs(catch_skips.logger, "WARNING"), self.assertRaisesRegex(Refused, "^不抓的名单读不出来，先一只都不抓。$"):
            self.offer()
        with self.assertRaisesRegex(Refused, "一只都不抓"):
            self.offer(skips=Skips(broken=True))

    def test_skipped_ones_are_refused_and_never_booked(self):
        catch_skips.save(MINE)
        purse = self.purse()
        for kinds, why in ((could_be("异色"), "也可能是你点过名的闪光异色"), ((), "没看清")):
            with self.assertRaisesRegex(Refused, why):
                self.spend(purse, kinds=kinds)
            self.assertRegex(purse.spared(EASY, kinds), why)
        self.assertFalse(self.path.exists(), "账上一行都不能多")
        self.assertEqual((3, ""), purse.left("甲"))
        self.assertEqual("", purse.spared(EASY, could_be("星彩")))
        self.spend(purse, kinds=could_be("星彩"))
        self.assertEqual(["星彩", "闪光星彩"], self.lines()[0]["kinds"])

    def test_other_rules_are_asked_first(self):
        """卡不对、超了张数的，照旧说那一条。"""
        catch_skips.save(MINE)
        with self.assertRaisesRegex(Refused, "幻彩"):
            self.spend(self.purse(), RAINBOW)

    def test_ordinary_ones_do_not_ask_the_list(self):
        catch_skips.save(Skips(frozenset(catch_skips.KINDS)))
        purse = self.purse()
        purse.spend(PLAIN, Target("甲", EASY), .5)
        row, = self.lines()
        self.assertNotIn("kinds", row)

    def test_naming_one_more_counts_at_once_taking_one_away_does_not(self):
        catch_skips.save(MINE)
        purse = self.purse()
        catch_skips.save(Skips())
        with self.assertRaisesRegex(Refused, "闪光异色"):
            self.spend(purse, kinds=could_be("异色"))
        catch_skips.save(Skips(rows=(Row(EASY, "猪古力", frozenset({"星彩"})),)))
        with self.assertRaisesRegex(Refused, "点过名不抓"):
            self.spend(purse, kinds=could_be("星彩"))
        catch_skips.PATH.write_text("坏的", encoding="utf-8")
        with self.assertLogs(catch_skips.logger, "WARNING"), self.assertRaisesRegex(Refused, "读不出来"):
            self.spend(purse, kinds=("闪光",))
        self.assertFalse(self.path.exists())

    def test_a_list_from_another_account_is_not_used(self):
        who = Mock(tag="甲号")
        self.enterContext(patch.object(plan.account, "at", return_value=who))
        ticket = plan.agree(self.offer(), clock=lambda: self.now)
        who.tag = "乙号"
        for ask in (lambda: plan.peek(ticket, lambda: self.now), lambda: Purse(ticket, Rules, self.book(), clock=lambda: self.now)):
            with self.assertRaisesRegex(Refused, "另一个游戏号"):
                ask()
        who.tag = "甲号"
        Purse(ticket, Rules, self.book(), clock=lambda: self.now)
        who.tag = ""
        ticket = plan.agree(self.offer(), clock=lambda: self.now)
        who.tag = "甲号"
        self.assertEqual(3, plan.peek(ticket, lambda: self.now).each, "点头时还没认出过号的，不算换过")

    def test_the_list_itself_knows_whose_it_is(self):
        """两个号的张数正好一样，也不是同一张清单；看清单的时候是谁，凭证就是谁的，不管点头那一刻是谁。"""
        who = Mock(tag="甲号")
        self.enterContext(patch.object(plan.account, "at", return_value=who))
        first = self.offer()
        who.tag = "乙号"
        self.assertNotEqual(first, self.offer())
        self.assertEqual(first.text(), self.offer().text())
        with self.assertRaisesRegex(Refused, "另一个游戏号"):
            plan.peek(plan.agree(first, clock=lambda: self.now), lambda: self.now)

    def test_nothing_to_offer_says_why(self):
        with self.assertRaisesRegex(Refused, "蓝卡"):
            self.offer(stocks=(Stock(FLAWLESS, 141), Stock(RAINBOW, 4)))
        with self.assertRaisesRegex(Refused, "今天"):
            self.offer(rules=Rules(per_day=0))

    def test_only_the_user_can_agree(self):
        caught = []

        def sneak():
            try:
                plan.agree(self.offer())
            except PermissionError as error:
                caught.append(error)
        thread = threading.Thread(target=sneak)
        thread.start()
        thread.join()
        self.assertEqual(len(caught), 1)

    def test_a_ticket_works_once(self):
        ticket = plan.agree(self.offer(), clock=lambda: self.now)
        Purse(ticket, lambda: Rules(), self.book(), clock=lambda: self.now)
        for bad in (ticket, "没有这一张", "", None):
            with self.assertRaises(Refused):
                Purse(bad, lambda: Rules(), self.book(), clock=lambda: self.now)

    def test_a_ticket_goes_stale_and_can_be_taken_back(self):
        ticket = plan.agree(self.offer(minutes=30), clock=lambda: self.now)
        self.now += 31 * 60
        with self.assertRaisesRegex(Refused, "太久"):
            Purse(ticket, lambda: Rules(), self.book(), clock=lambda: self.now)
        ticket = plan.agree(self.offer(), clock=lambda: self.now)
        plan.withdraw(ticket)
        with self.assertRaises(Refused):
            Purse(ticket, lambda: Rules(), self.book(), clock=lambda: self.now)

    def spend(self, purse, key=PLAIN, code=EASY, id="甲", shown=.5, **more):
        return purse.spend(key, Target(id, code, special="异色"), shown, **more)

    def test_every_throw_is_checked_and_booked_first(self):
        purse = self.purse()
        with self.assertRaisesRegex(Refused, "幻彩"):
            self.spend(purse, RAINBOW)
        with self.assertRaisesRegex(Refused, "清单"):
            self.spend(purse, GREAT)
        with self.assertRaisesRegex(Refused, "清单"):
            self.spend(purse, code=HARD)
        with self.assertRaisesRegex(Refused, "成功率"):
            self.spend(purse, shown=None)
        self.assertFalse(self.path.exists())
        id = self.spend(purse, worked=.4, level=20)
        row, = self.lines()
        self.assertEqual((row["id"], row["card"], row["target"], row["shown"], row["worked"], row["level"], row["special"]), (id, PLAIN, "甲", .5, .4, 20, "异色"))

    def test_limits_each_round_day(self):
        purse = self.purse(kibos=2, rules=lambda: Rules(per_day=5))
        self.assertEqual(purse.left("甲"), (3, ""))
        for _ in range(3):
            purse.settle(self.spend(purse), "escaped")
        self.assertEqual(purse.left("甲")[0], 0)
        with self.assertRaisesRegex(Refused, "3 张"):
            self.spend(purse)
        self.assertEqual(purse.left("乙")[0], 2)
        purse.settle(self.spend(purse, id="乙"), "back")            # 退回来的不占张数
        self.assertEqual(purse.left("乙")[0], 2)
        for _ in range(2):
            self.spend(purse, id="乙")
        with self.assertRaisesRegex(Refused, "今天"):
            self.spend(purse, id="乙")

    def test_what_was_used_on_one_does_not_start_over_at_four(self):
        """挂夜刷跨过凌晨 4 点：每天的张数重新算，它身上用过几张不清零。"""
        self.now = at("2026-12-23 03:59")
        purse = self.purse(kibos=5)
        for _ in range(3):
            purse.settle(self.spend(purse), "escaped")
        self.now = at("2026-12-23 04:01")
        self.assertEqual((0, 3), (purse.left("甲")[0], purse.left("乙")[0]))

    def test_the_next_one_in_the_same_place_starts_from_nothing(self):
        """同一处先后出来两只，编号可能一样。前一只抓到了、跑没了，后一只从头数；重开过、照账数也一样。"""
        for end in ("caught", "fled"):
            with self.subTest(end):
                self.path = self.path.with_name(f"{end}.jsonl")
                purse = self.purse(kibos=5)
                for result in ("escaped", "escaped", end):
                    purse.settle(self.spend(purse), result)
                self.assertEqual(purse.left("甲")[0], 3)
                purse.settle(self.spend(purse), "escaped")
                self.assertEqual((2, 2), (purse.left("甲")[0], self.purse(kibos=5).left("甲")[0]))
                self.assertEqual(4, self.book().used())

    def test_another_one_was_caught_in_the_same_place(self):
        """同一处两只同一种的，编号一样，等级、种类对不上：抓到了后来那只，用在前面那只身上的几张照样算。软件重开过、只看账本也一样。"""
        for first, second, left in (((73, "异色"), (75, "异色"), 1), ((73, "异色"), (73, "星彩"), 1), ((73, "异色"), (73, "异色"), 3), ((None, "异色"), (73, "异色"), 1)):
            with self.subTest(first=first, second=second):
                self.path = self.path.with_name(f"{first}-{second}.jsonl".replace("'", ""))
                purse = self.purse(kibos=5, rules=lambda: Rules(per_day=20))
                for (level, special), result in ((first, "escaped"), (first, "escaped"), (second, "caught")):
                    purse.settle(purse.spend(PLAIN, Target("甲", EASY, "嘟噜", special), .5, level=level), result)
                self.assertEqual((left, left), (purse.left("甲")[0], self.purse(kibos=5, rules=lambda: Rules(per_day=20)).left("甲")[0]))

    def test_the_user_says_it_is_done_with(self):
        """三张都没抓住，用户自己抓到了：那一处以后再出来的是另一只，从头数。今天一共用掉几张照样算。"""
        purse = self.purse(kibos=5, rules=lambda: Rules(per_day=20))
        for name in ("甲/500132", "甲/500057", "甲乙"):
            purse.settle(purse.spend(PLAIN, Target(name, EASY), .5), "escaped")
        purse.over("甲")
        for one in (purse, self.purse(kibos=5, rules=lambda: Rules(per_day=20))):
            self.assertEqual([3, 3, 3, 2], [one.left(name)[0] for name in ("甲", "甲/500132", "甲/500057", "甲乙")])
        self.assertEqual(3, self.book().used())
        purse.settle(purse.spend(PLAIN, Target("甲/500132", EASY), .5), "escaped")
        self.assertEqual(2, purse.left("甲/500132")[0])
        with patch.object(plan.Book, "_add", side_effect=OSError("盘满了")), self.assertLogs("src.kibo.capture_plan", "WARNING"):
            purse.over("甲")
        self.assertEqual(3, purse.left("甲/500132")[0] + 1, "账本记不上，少投几张，不多投")

    def test_a_card_that_caught_the_neighbour_still_counts(self):
        """抓到的是旁边那只：它还在原处，用在它身上的几张不能从头数。软件重开过、只看账本也一样。"""
        for each, results, left in ((1, ["wrong"], 0), (3, ["escaped", "escaped", "wrong"], 0), (3, ["wrong", "wrong"], 1), (3, ["wrong", "caught"], 3), (3, ["wrong", "fled", "wrong"], 2)):
            with self.subTest(each=each, results=results):
                self.path = self.path.with_name(f"{each}-{'-'.join(results)}.jsonl")
                purse = self.purse(kibos=5, rules=lambda: Rules(each=each, per_day=20))
                for result in results:
                    purse.settle(self.spend(purse), "caught" if result == "wrong" else result, **({"wrong": True} if result == "wrong" else {}))
                self.assertEqual((left, left), (purse.left("甲")[0], self.purse(kibos=5, rules=lambda: Rules(each=each, per_day=20)).left("甲")[0]))
                self.assertEqual(len(results), self.book().used())

    def test_asking_does_not_use_the_ticket_up(self):
        """开跑前先问一声还能不能用，真要投的时候才换。"""
        clock = lambda: self.now
        ticket = plan.agree(self.offer(), clock=clock)
        for _ in range(3):
            self.assertEqual(3, plan.peek(ticket, clock).most)
        Purse(ticket, lambda: Rules(), self.book(), clock=clock)
        for bad in (ticket, "没有这一张"):
            with self.assertRaisesRegex(Refused, "已经用掉了" if bad == ticket else "还没看过"):          # 点过头的、没点过的，话不能一样
                plan.peek(bad, clock)
        ticket = plan.agree(self.offer(), clock=clock)
        self.now += 31 * 60
        with self.assertRaisesRegex(Refused, "太久"):
            plan.peek(ticket, clock)

    def test_the_round_has_its_own_limit(self):
        purse = self.purse(kibos=1)
        for _ in range(3):
            self.spend(purse)
        self.assertRegex(purse.left("乙")[1], "这一回")

    def test_lowering_the_settings_counts_at_once(self):
        now = [Rules()]
        purse = self.purse(rules=lambda: now[0])
        self.spend(purse, PRECIOUS)
        now[0] = Rules(cap=WHITE)
        with self.assertRaisesRegex(Refused, "白卡"):
            self.spend(purse, PRECIOUS)
        now[0] = Rules(per_day=1)
        with self.assertRaisesRegex(Refused, "今天"):
            self.spend(purse)

    def test_raising_the_settings_does_not_stretch_the_list(self):
        now = [Rules()]
        purse = self.purse(rules=lambda: now[0])
        now[0] = Rules(cap=GOLD, per_day=50, each=10)
        with self.assertRaises(Refused):
            self.spend(purse, FLAWLESS)
        self.assertEqual(purse.left("甲")[0], 3)

    def test_no_booking_no_throw(self):
        purse = self.purse()
        with patch.object(plan.os, "fsync", side_effect=OSError("盘满了")), self.assertRaisesRegex(Refused, "记不上"):
            self.spend(purse)
        self.path.unlink(missing_ok=True)
        self.path.mkdir(parents=True)
        self.assertEqual(purse.left("甲")[0], 0)                    # 账读不出来，不知道用了几张，就一张都不许

    def test_no_setting_ever_lets_the_rainbow_or_the_cap_through(self):
        rnd, spent = random.Random(11), 0
        self.enterContext(patch.object(plan.os, "fsync"))           # 几百次真的落盘太慢
        for n in range(60):
            self.path = self.path.with_name(f"{n}.jsonl")
            allowed, stocks = Rules(cap=rnd.randint(WHITE, GOLD), per_day=rnd.randint(0, 12), each=rnd.randint(0, 6)), [
                Stock(key, rnd.randint(0, 9)) for key in rnd.sample([*KINDS, RAINBOW], 5)]
            try:
                purse = self.purse(plan.offer("它", stocks, allowed, self.book(), kibos=rnd.randint(1, 4)), rules=lambda allowed=allowed: allowed)
            except Refused:
                continue
            on = {}
            for _ in range(15):
                key, id = rnd.choice([*KINDS, RAINBOW]), rnd.choice("甲乙丙")
                try:
                    done = purse.spend(key, Target(id, EASY), rnd.choice((None, .4)))
                except Refused:
                    continue
                spent += 1
                self.assertNotEqual(key, RAINBOW)
                self.assertLessEqual(KINDS[key].tint, allowed.cap)
                back = rnd.random() < .3
                purse.settle(done, "back" if back else "escaped")
                on[id] = on.get(id, 0) + (not back)
            self.assertLessEqual(max(on.values(), default=0), allowed.each)
            self.assertLessEqual(sum(on.values()), min(allowed.per_day, purse.offer.most))
        self.assertGreater(spent, 50)


class PickedCardTests(Case):
    """指定用哪种卡：清单上写出来，投之前照这一只查。下面这几张卡，平常最高只许用到蓝卡。"""
    RED, SHINY = could_be("异色"), could_be("闪光")
    MINE = Pick(EASY, "猪古力", "异色", GILDED)
    offer, purse, spend = TicketTests.offer, TicketTests.purse, TicketTests.spend

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(plan, "faces", return_value={}))

    def begin(self, *rows, **change):
        catch_cards.save(Picks(rows or (self.MINE,)))
        return self.purse(codes=(), **{"kibos": 5, **change})

    def test_the_list_says_so(self):
        plain = self.offer()
        catch_cards.save(Picks((self.MINE,)))
        offer = self.offer()
        self.assertEqual((plain.cards, (*plain.cards, GILDED)), (offer.cards, offer.listed), "许用的卡一种都没多")
        self.assertIn("一共最多 3 张。\n指定了卡的：猪古力的异色用「鎏光的星结卡」。", offer.text())
        self.assertNotIn("指定", plain.text())
        self.assertNotEqual(plain, offer, "摊着清单的时候改了，要重新给他看")

    def test_no_list_when_it_cannot_be_read(self):
        catch_cards.PATH.write_text("坏的", encoding="utf-8")
        with self.assertLogs(catch_skips.logger, "WARNING"), self.assertRaisesRegex(Refused, "^指定用哪种卡的单子读不出来，先一张都不投。$"):
            self.offer()

    def test_only_that_one_and_only_for_it(self):
        """他肯给猪古力的异色用金卡：不看最高用到哪种。别的奇波、它的别样特殊借不走，它自己也不用别的卡顶替。"""
        purse = self.begin(rules=lambda: Rules(cap=WHITE))
        self.assertEqual((GILDED, ""), purse.named(EASY, self.RED))
        for key, code, kinds in ((GILDED, HARD, self.RED), (GILDED, EASY, self.SHINY), (PLAIN, EASY, self.RED), (FLAWLESS, EASY, self.RED), (RAINBOW, EASY, self.RED)):
            with self.subTest(key=key, code=code, kinds=kinds), self.assertRaises(Refused):
                self.spend(purse, key, code, kinds=kinds)
        self.assertFalse(self.path.exists(), "账上一行都不能多")
        self.spend(purse, GILDED, kinds=self.RED)
        self.spend(purse, PLAIN, HARD, id="乙", kinds=self.RED)
        self.assertEqual([GILDED, PLAIN], [row["card"] for row in self.lines()])
        with self.assertRaisesRegex(Refused, "清单"):
            purse.spend(GILDED, Target("丙", EASY), .5)
        self.assertEqual(2, len(self.lines()), "普通的奇波不归它管")

    def test_every_other_rule_still_holds(self):
        purse = self.begin(rules=lambda: Rules(per_day=4))
        for _ in range(3):
            self.spend(purse, GILDED, kinds=self.RED)
        with self.assertRaisesRegex(Refused, "每只最多 3 张"):
            self.spend(purse, GILDED, kinds=self.RED)
        with self.assertRaisesRegex(Refused, "成功率"):
            self.spend(purse, GILDED, id="乙", shown=None, kinds=self.RED)
        with patch.object(plan.os, "fsync", side_effect=OSError("盘满了")), self.assertRaisesRegex(Refused, "记不上"):
            self.spend(purse, GILDED, id="乙", kinds=self.RED)
        with self.assertRaisesRegex(Refused, "今天不再投"):
            self.spend(purse, GILDED, id="丙", kinds=self.RED)

    def test_the_skips_always_come_first(self):
        catch_skips.save(MINE)
        purse = self.begin()
        with self.assertRaisesRegex(Refused, "你点过名的闪光异色"):
            self.spend(purse, GILDED, kinds=self.RED)
        with self.assertRaisesRegex(Refused, "你点过名的"):
            self.spend(purse, GILDED)

    def test_not_seen_clearly(self):
        """可能的几样指定的是同一种卡才照它；对不上就一张都不投。"""
        purse = self.begin()
        for key in (GILDED, PLAIN):
            with self.assertRaisesRegex(Refused, "没看清它是哪一种特殊奇波，不知道该用你指定的哪种卡"):
                self.spend(purse, key)
            with self.assertRaisesRegex(Refused, "没看清它是哪一种奇波，不知道该用你指定的哪种卡"):
                self.spend(purse, key, "", kinds=self.RED)
        self.assertFalse(self.path.exists())
        self.assertEqual(("", ""), purse.named(HARD), "和写到的那种不相干的，看不清也照平常的规矩")
        self.spend(self.begin(replace(self.MINE, mark="")), GILDED)

    def test_changed_after_the_nod(self):
        """加的、换上的没给他看过，不算进这一趟。去掉的、换掉的马上不用了，也不退回去用平常的卡：留给他。"""
        purse = self.begin()
        added = Pick(HARD, "另一种", "", FLAWLESS), Pick(EASY, "猪古力", "闪光", FLAWLESS)
        catch_cards.save(Picks((self.MINE, *added)))
        self.assertEqual(((GILDED, ""), ("", ""), ("", "")), (purse.named(EASY, self.RED), purse.named(EASY, self.SHINY), purse.named(HARD, self.RED)))
        for rows in ((), (replace(self.MINE, card=FLAWLESS),)):
            catch_cards.save(Picks(rows))
            for key in (GILDED, FLAWLESS, PLAIN):
                with self.subTest(rows=rows, key=key), self.assertRaisesRegex(Refused, "刚去掉或者换过" if key != FLAWLESS else ""):
                    self.spend(purse, key, kinds=self.RED)
            self.assertEqual(("", ""), purse.named(EASY, self.SHINY), "别的照旧")
        self.assertFalse(self.path.exists())
        catch_cards.save(Picks((self.MINE,)))
        self.spend(purse, GILDED, kinds=self.RED)

    def test_broken_half_way_no_card_at_all(self):
        purse = self.begin()
        catch_cards.PATH.write_text("坏的", encoding="utf-8")
        with self.assertLogs(catch_skips.logger, "WARNING"), self.assertRaisesRegex(Refused, "指定用哪种卡的单子读不出来"):
            self.spend(purse, PLAIN, HARD, kinds=self.RED)
        with self.assertRaisesRegex(Refused, "指定用哪种卡的单子读不出来"):
            purse.spend(PLAIN, Target("乙", HARD), .5)
        self.assertFalse(self.path.exists(), "说好了一张都不投，普通的也算")

    def test_no_use_going(self):
        """还没飞过去就知道投不了的：亲眼看过已经没有的卡，刚去掉的那一条。说不准的照去。"""
        other = Pick(HARD, "另一种", "", FLAWLESS)
        purse = self.begin(self.MINE, other)
        self.assertEqual("", purse.hopeless(HARD), "还没看过手上有什么")
        purse.saw({PLAIN: 5, GILDED: 1, FLAWLESS: 0})
        self.assertEqual("你给它指定的「无瑕的星结卡」用完了，没有用别的卡顶替。", purse.hopeless(HARD))
        self.assertEqual(("", ""), (purse.hopeless(EASY), purse.hopeless("")), "不知道是哪一种、是谁的，去看了才知道")
        purse.saw({PLAIN: 0, GILDED: 1, FLAWLESS: 1})
        self.assertEqual("", purse.hopeless(EASY), "是异色的话还有卡")
        purse.saw({PLAIN: 0, GILDED: 0, FLAWLESS: 1})
        self.assertRegex(purse.hopeless(EASY), "没有了")
        self.assertEqual("", purse.hopeless(""))
        purse.saw({})
        self.assertRegex(purse.hopeless(""), "没有了")
        purse.saw({PLAIN: 5, GILDED: 5, FLAWLESS: 5})
        catch_cards.save(Picks((self.MINE,)))
        self.assertRegex(purse.hopeless(HARD), "刚去掉或者换过")
        self.assertEqual("", purse.hopeless(EASY))
        catch_cards.PATH.write_text("坏的", encoding="utf-8")
        with self.assertLogs(catch_skips.logger, "WARNING"):
            self.assertEqual(catch_cards.UNREAD, purse.hopeless(EASY))

    def test_no_use_going_without_picks(self):
        purse = self.purse(codes=(), kibos=5, rules=lambda: Rules(cap=WHITE))
        purse.saw({GILDED: 3, PRECIOUS: 3})
        self.assertRegex(purse.hopeless(HARD), "^许用的星结卡都用完了")

    def test_picked_by_a_looser_look(self):
        """挑卡可以照宽一点的认，不抓的名单照旧用严的那几样。"""
        purse = self.begin(replace(self.MINE, mark="闪光"))
        self.spend(purse, GILDED, kinds=(), seems=self.SHINY)
        self.assertNotIn("kinds", self.lines()[0], "账上照旧写说不准")
        catch_skips.save(MINE)
        with self.assertRaisesRegex(Refused, "没看清"):
            self.spend(self.begin(replace(self.MINE, mark="闪光")), GILDED, kinds=(), seems=self.SHINY)


class PackTests(unittest.TestCase):
    def harvest(self, root):
        """照解包产物的样子编一份。"""
        def put(name, value):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        pity = {rank: {"start_num": [1] * 7, "up_rate": [11000] * 7, "guarantee_num": [9999] * 7} for rank in ("normal", "elite")}
        pity["boss"] = {"start_num": [9999] * 7, "up_rate": [10000] * 7, "guarantee_num": [9999] * 7}
        cards = [dict(card_type=n, item_id=int(key), catch_value=KINDS[key].power if key in KINDS else 9999, quality=KINDS[key].tint if key in KINDS else 4,
                      name={"zh-CN": KINDS[key].name if key in KINDS else "幻彩的星结卡"}, is_fixed=key == RAINBOW, pity=pity) for n, key in enumerate((*KINDS, RAINBOW), 1)]
        rows = [dict(type=n, worldDifficultyPlus=tier, areaPlus={"100012": tier, "100013": tier, "101012": 10 * tier})
                for n in range(1, 11) for tier in range(1, 8)]
        put(plan.CAPTURE, dict(resource_version="123", starlink_cards=cards, kibo_species=[
            dict(id=500057, catchable=True, catch_modulus=15000, catch_radian_modulus=500), dict(id=1, catchable=False, catch_modulus=0, catch_radian_modulus=0)],
            catch_mechanics=dict(pet_catchitem_world=dict(rows=rows), enemy_catch=dict(rows=[
                dict(pet_id=500042, enemy_type=1, catch_hp=3000), dict(pet_id=500042, enemy_type=1, catch_hp=2500), dict(pet_id=500057, enemy_type=3, catch_hp=0)]))))
        put(plan.PATCH, {"catch_mechanics.level_decay": {"rows": [dict(level_diff=n, **{rank: {"catch_decay": max(0, 10000 - 2000 * n)} for rank in ("normal", "elite", "boss")})
                                                                 for n in range(1, 8)]}})
        put(f"{plan.TABLES}/pet.json", {"rows": [dict(id=500057, size=1700000), dict(id=500035, size=2400000), dict(id=500001, size=900000)]})
        put(f"{plan.TABLES}/enemy.json", {"rows": [dict(petId=500035, unitId=2, enemyType=3), dict(petId=500035, unitId=3, enemyType=1), dict(petId=500057, unitId=1, enemyType=2),
                                                   dict(petId=0, unitId=1, enemyType=3), dict(petId=500001, unitId=4, enemyType=3)]})
        put(f"{plan.TABLES}/unit.json", {"rows": [dict(id=1, bloodBarNode="Spine", bloodBarPos="0|1.15|0|0.75|1.5457"), dict(id=2, bloodBarNode="Head", bloodBarPos="0|1.8|0|0.75|3.4098"),
                                                  dict(id=3, bloodBarNode="Head", bloodBarPos="0|9|0|0.75|3.4098"), dict(id=4, bloodBarNode="Spine", bloodBarPos="")]})
        for name in plan.PICTURES.values():
            path = root / plan.FOLDER / f"{name}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(cv2.imencode(".png", np.full((166, 118, 4), (10, 20, 30, 255), np.uint8))[1].tobytes())

    def test_writes_and_reads_back(self):
        with tempfile.TemporaryDirectory() as folder:
            root, out = Path(folder) / "harvest", Path(folder) / "out"
            self.harvest(root)
            path = plan.write(root, out)
            self.assertEqual((path.name, path.parent.name), ("capture.json", "123"))
            facts = plan.load(out)
            self.assertEqual((facts.areas["xysg"][PLAIN], facts.areas["fls"][PLAIN][:2]), ([1, 2, 3, 4, 5, 6, 7], [10, 20]))
            self.assertEqual((facts.species, facts.bosses), ({"500057": (15000, 500)}, {"500042": .25}))        # 两个首领是同一种，按低的那个
            self.assertEqual(facts.fade["小怪"], [.8, .6, .4, .2])
            self.assertEqual((facts.boost[PLAIN]["精英"][0], facts.boost[PLAIN]["首领"][0]), (1.1, 1.))
            self.assertNotIn(RAINBOW, facts.boost)
            # 挂在脊背上的，抬高多少就是多少；挂在头上的，再加上从头到身子正中。同一种有首领也有小怪，照野外的小怪；没写的不编
            self.assertEqual({"500057": [1.15, 1.7], "500035": [4.01, 2.4]}, facts.bodies)
            faces = plan.faces(out)
            self.assertEqual(set(faces), {*KINDS, RAINBOW})
            self.assertEqual(faces[PLAIN].shape, (166, 118, 3))
            self.assertGreater(chance(facts, PRECIOUS, "500057", 20), .7)

    def test_a_changed_table_is_noticed(self):
        """游戏改了卡的系数，代码里那张表也得跟着改，不能悄悄用旧的。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.harvest(root)
            data = json.loads((root / plan.CAPTURE).read_text(encoding="utf-8"))
            data["starlink_cards"][0]["catch_value"] = 21
            (root / plan.CAPTURE).write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "普通的星结卡"):
                plan.write(root, root / "out")

    def test_an_older_file_still_works(self):
        with tempfile.TemporaryDirectory() as folder:
            self.harvest(Path(folder) / "harvest")
            path = plan.write(Path(folder) / "harvest", Path(folder) / "out")
            doc = json.loads(path.read_text(encoding="utf-8"))
            del doc["bodies"]
            path.write_text(json.dumps(doc), encoding="utf-8")
            facts = plan.load(Path(folder) / "out")
            self.assertEqual(({}, {"500057": (15000, 500)}), (facts.bodies, facts.species))

    def test_no_pack_is_none(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(plan.load(folder))
            self.assertIsNone(plan.faces(folder))
            bad = Path(folder) / "9"
            bad.mkdir()
            (bad / plan.FILE).write_text("{", encoding="utf-8")
            (bad / plan.FACES).write_bytes(b"xx")
            self.assertIsNone(plan.load(folder))
            self.assertIsNone(plan.faces(folder))

    def test_real_pack_if_there_is_one(self):
        facts = plan.load()
        if facts is None:
            self.skipTest("本机没有星结资料")
        self.assertEqual(set(facts.boost), set(KINDS))
        self.assertGreater(len(facts.species), 200)
        self.assertTrue(all(0 < line <= .3 for line in facts.bosses.values()))
        if facts.bodies:                            # 叶冠驼的名牌在头顶上方老远，加多利的就在背上
            self.assertGreater(len(facts.bodies), 180)
            self.assertTrue(3.5 < facts.bodies["500035"][0] < 4.5 and facts.bodies["500133"] == [1., .9], facts.bodies["500035"])
            self.assertTrue(all(.2 <= lift <= 6 and .1 <= size <= 6 for lift, size in facts.bodies.values()))
        # 还原资料里的例子：猪古力那样的奇波，20 级满血，珍贵卡，没有地区加成
        self.assertAlmostEqual(chance(facts, PRECIOUS, EASY, 20, 1., replace(Plus(), link=20, survey=0)), .78125)


if __name__ == "__main__":
    unittest.main()
