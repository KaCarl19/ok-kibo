"""反复打奇波那一页：一种一种往上加，当场说清这张图上有没有、大概要多久；开始以前把该问的问完；跑起来以后换成和首页一样的一块。
奇波用的是真名字，住在哪、概率多少都是编的，从源头喂进去：几处能去、怎么排路线走的都是真的那一套。"""
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
import logging
import threading
import time
import types
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox

from tests import _floating_env as env
from tests.test_home_panels import Board, clipped, settle, space, words
from tests.test_shell import Shelled
from tests.test_ui_state import HUNT, SWEEP, facts, hunting, over, running

load_tests = env.own_process(__name__)
BABY, CHILD, GROWN, RABBIT, CHICK, HEN = "500002", "500003", "500004", "500093", "500023", "500024"       # 水灵仔 → 水灵偶 → 汐灵偶；目绒兔没有进化形态；苗鸡 → 菜鸡
CODES, BOTH = (BABY, CHILD, GROWN, RABBIT, CHICK, HEN), frozenset({"xysg", "fls"})


@dataclass
class World:
    """这台电脑上的资料。homes：图 → 每一处；level：你的队伍几级，不知道是 None。"""
    homes: dict = field(default_factory=dict)
    gates: dict = field(default_factory=dict)
    rate: float = .001
    level: int | None = None

    def load(self, region, root=None):
        from src.kibo.hunt_plan import Book
        return Book("1", tuple(self.homes[region]), self.gates.get(region, {})) if self.homes.get(region) else None

    def rates(self, *_args, **_more):
        from src.kibo.hunt_plan import Rates
        return Rates(dict.fromkeys(CODES, self.rate), dict.fromkeys(CODES, 5 * self.rate), "测试") if self.homes else None


def spot(n, region, x, *members, level=9, **more):
    """level：每一级上它们都是几级；写成一串的，一级一个。弗利斯城邦没有第 1 级。"""
    from src.kibo.hunt_plan import Spot
    levels = tuple(level) if isinstance(level, (list, tuple)) else (level, level)
    return Spot(f"{region}:{n}", region, f"演示{n}", float(x), 0., members, 600., tuple((i, one) for i, one in enumerate(levels, 1) if region == "xysg" or i > 1), site=f"群落{n}", **more)


def land(only=("xysg", "fls"), **more):
    homes = {"xysg": (spot(1, "xysg", 0, (BABY, 3)), spot(2, "xysg", 60, (CHILD, 2)), spot(3, "xysg", 120, (RABBIT, 4)), spot(6, "xysg", 180, (CHICK, 1))),
             "fls": (spot(4, "fls", 0, (HEN, 5)), spot(5, "fls", 90, (HEN, 3)))}
    return World({region: homes[region] for region in only}, **more)


def crowd(*rows, level=9, **more):
    """自己摆的一张图：(在哪, 住着谁)。谁写成「首领」就是一只首领。level 是它们几级。"""
    return World({"xysg": tuple(spot(i, "xysg", x, *([(GROWN, 1)] if who == "首领" else [(code, 2) for code in who]), level=level, kind="首领" if who == "首领" else "群落")
                                for i, (x, who) in enumerate(rows))}, **more)


def fed(case, world):
    """把 world() 给的那份资料喂到源头。返回值换了，下一次读就是新的。"""
    from src.kibo import hunt_plan
    from src.tasks import hunt_hands
    for part in (patch.object(hunt_plan, "load", lambda region, root=None: world().load(region)), patch.object(hunt_plan, "load_rates", lambda *_a, **_k: world().rates()),
                 patch.object(hunt_hands, "team_level", lambda: world().level)):
        case.enterContext(part)


class Site:
    """看过地形的一张图（hunt_hands.Site）。caves：在哪几个横坐标上的那几处在洞里。"""
    bosses, shut = (), None

    def __init__(self, spots, caves=()):
        self.spots, self.caves = spots, caves

    def fit(self, spots):
        return [replace(one, land=None, rough=float("inf"), cave=True) if one.x in self.caves else replace(one, land=(one.x + 15., one.z), rough=0.) for one in spots]


class Prefs:
    def __init__(self, **data):
        self.data = data

    def put(self, **values):
        self.data.update(values)


class Sums(unittest.TestCase):
    """只算不画的那一半。"""

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")

    def setUp(self):
        fed(self, lambda: self.world)

    def draft(self, *wants, **more):
        from src.ui.panels.p_hunt import Draft, Want
        return Draft(wants=tuple(Want(*one) if isinstance(one, tuple) else Want(one) for one in wants), **more)

    def guess(self, world, *wants, swept=False, **more):
        from src.ui.panels.p_hunt import guess, survey
        self.world = world
        return guess(survey(), self.draft(*wants, **more), swept)

    def order(self, world, *wants, **more):
        from src.ui.panels.p_hunt import order_of
        told = self.guess(world, *wants, **more)
        return order_of(told.draft, told)

    def test_the_list_counts_each_kind_alone(self):
        from src.ui.panels.p_hunt import survey
        self.world = land(gates={"xysg": {CHILD: 2}})
        low, high = {BABY: 1, CHICK: 1, RABBIT: 1}, {BABY: 1, CHILD: 1, CHICK: 1, RABBIT: 1}
        self.assertEqual({("xysg", 1): low, **{("xysg", n): high for n in range(2, 8)}, **{("fls", n): {HEN: 2} for n in range(2, 8)}},
                         survey().kinds, "第 1 级碰不上要高一级才出现的；弗利斯城邦没有第 1 级")
        self.world = land(only=("xysg",))
        self.assertEqual({"xysg"}, set(survey().books))
        self.world = World()
        self.assertEqual(({}, {}), (survey().books, survey().kinds))

    def test_it_counts_what_the_order_counts(self):
        """列表里写的几处，和写单子那边数的是同一个数，七级都是：挨着别的种类的、等级高的、要高一级才出现的，都一样。"""
        from src.tasks import hunt_hands
        from src.ui.panels.p_hunt import survey
        rows = (0, [RABBIT]), (10, [CHICK]), (100, [RABBIT, CHICK]), (200, [CHICK]), (300, [BABY]), (310, [CHILD])
        seen = []
        for level in (12, 60, None):
            self.world = crowd(*rows, level=(30, 40, 50, 60, 70, 80, 90), gates={"xysg": {CHILD: 2}})
            self.world.level = level
            made = survey()
            for low in range(1, 8):
                kinds = made.kinds["xysg", low]
                for code in CODES:
                    with self.subTest(level=level, low=low, code=code):
                        self.assertEqual([kinds.get(code, 0)], [maps["xysg"][0] for maps in hunt_hands.places([(code, False)], region="xysg", low=low).values()])
            seen.append([made.kinds["xysg", low].get(RABBIT, 0) for low in (1, 5, 7)])
            self.assertEqual([made.kinds["xysg", 1].get(code, 0) for code in CODES], [maps["xysg"][0] for code in CODES for maps in hunt_hands.places([(code, False)], tiers=False).values()])
        self.assertEqual([[0, 0, 0], [2, 2, 0], [2, 2, 2]], seen, "队伍才 12 级的去不了 30 级的，60 级的打到 74 级；不知道几级就不按等级挑")

    def test_the_level_counts_with_and_without_the_quest(self):
        """做没做完主线、看没看过地形，每一级几处都和单子那边数的一样。"""
        from src.tasks import hunt_hands
        from src.ui.panels.p_hunt import FULL_ORDER, dig, survey
        homes = spot(1, "xysg", 0, (BABY, 3), level=(10, 30, 60)), replace(spot(3, "xysg", 120, (RABBIT, 4), level=(10, 30, 60)), quest=True), spot(4, "xysg", 900, (RABBIT, 4), level=(40, 80, 90))
        self.world = World({"xysg": homes, "fls": (spot(5, "fls", 0, (RABBIT, 2), level=(0, 30, 60)),)}, level=30)
        made = survey()
        with patch.object(hunt_hands, "site_of", lambda region, mark=(): Site(self.world.homes[region], (900.,))):
            _stamp, _region, site, (kinds, full) = dig(made, "xysg")
        for low in (1, 2, 3):
            for past, book in ((False, made.kinds), (True, made.full)):
                with self.subTest(low=low, past=past):
                    asked = {region: found[0] for maps in hunt_hands.places([(BABY, False)], region="xysg", low=low, past=past).values() for region, found in maps.items()}
                    self.assertEqual(asked["xysg"], book["xysg", low].get(BABY, 0))
            asked = {region: found[0] for maps in hunt_hands.places([(RABBIT, False)], region="xysg", low=low, past={one: True for one in FULL_ORDER}).values() for region, found in maps.items()}
            self.assertEqual([asked["xysg"], asked["fls"]], [made.full["xysg", low].get(RABBIT, 0), made.full["fls", max(low, 2)].get(RABBIT, 0)], low)
        self.assertEqual(([2, 1, 0], [1, 1, 0]), ([made.full["xysg", low].get(RABBIT, 0) for low in (1, 2, 3)], [full["xysg", low].get(RABBIT, 0) for low in (1, 2, 3)]), "看过地形的，洞里那一处不算")
        self.assertEqual({1, 2, 3, 4, 5, 6, 7}, {level for _region, level in kinds})

    def test_the_guess_is_the_plan_of_that_level(self):
        """选了第几级，算的就是那一级的：去哪几处、碰不上谁，和单子交过去以后排的一样。队伍再强也不替他往上调。"""
        from src.kibo import hunt_plan
        rows = (0, [BABY]), (200, [CHILD]), (400, [RABBIT])
        for team in (None, 30, 99):
            for low in (1, 2, 3):
                world = crowd(*rows, level=(10, 30, 60), gates={"xysg": {CHILD: 2}})
                world.level = team
                told = self.guess(world, BABY, RABBIT, low=low)
                lines = hunt_plan.pick([(BABY, True), (RABBIT, True)])
                want = hunt_plan.Want(tuple(code for line in lines for code in line.codes), tier=low, max_level=None if team is None else team + 14, lines=lines)
                with self.subTest(team=team, low=low):
                    try:
                        plan = hunt_plan.build(world.homes["xysg"], want, world.rates(), region="xysg", gates={CHILD: 2}, climb=False, pure=True)
                    except ValueError:
                        self.assertEqual((0, True), (told.kills, bool(told.why)))
                        continue
                    self.assertEqual((len(plan.spots), low), (sum(one.places for one in told.shares), plan.want.tier))
                    self.assertEqual({CHILD: 2} if low == 1 else {}, told.needs)
                    self.assertEqual({(30, 30), (10, 10), (60, 60)} & {told.foes}, {({1: 10, 2: 30, 3: 60}[low],) * 2})

    def test_which_level_would_be_better(self):
        """还不出现的，往上找最近的、原来打得到的一种不少的那一级；太强的，往下找最高的、低一点打得到的全都打得到的那一级。没有就不出主意。"""
        gates, levels = {"xysg": {CHILD: 2}}, (10, 30, 50, 70, 90, 100, 110)

        def ask(team, low, *wants, rows=((0, [BABY]), (200, [CHILD]), (400, [RABBIT])), **more):
            world = crowd(*rows, level=levels, gates=gates)
            world.level = team
            return self.guess(world, *wants, low=low, **more)
        self.assertEqual(2, ask(30, 1, BABY).better, "带着的进化形态，第 2 级就有")
        self.assertEqual(0, ask(30, 1, BABY, tiers=False).better, "这个号还不能调")
        self.assertEqual(0, ask(10, 1, BABY).better, "第 2 级打不过，去了也碰不上")
        self.assertEqual(0, ask(30, 1, RABBIT).better)
        self.assertEqual((2, "选的这几种要世界等级 2 级才出现。改成 2 级再打。"), (lambda one: (one.better, one.why))(ask(30, 1, (CHILD, False))))
        got = ask(40, 5, BABY, RABBIT)
        self.assertEqual((2, True, "选的这几种在这一级比你的队伍高太多，打不过。把世界等级选低一点。", (90, 90)), (got.better, got.calm, got.why, got.foes), "第 3 级打得过，可比队伍高：换过去又会叫他选低，不如一次说到位")
        mixed = World({"xysg": (spot(1, "xysg", 0, (BABY, 2), level=levels), spot(2, "xysg", 200, (RABBIT, 2), level=(10, 12, 14, 16)))}, level=40)
        got = self.guess(mixed, BABY, RABBIT, low=4)
        self.assertEqual((2, "", (16, 16)), (got.better, got.why, got.foes), "一种太强、一种正好：先打正好的，说一声改成几级都打得过")
        lost = World({"xysg": (spot(1, "xysg", 0, (CHILD, 2), level=(10, 30)), spot(2, "xysg", 200, (RABBIT, 2), level=(10, 90)))}, level=40, gates=gates)
        self.assertEqual(0, self.guess(lost, (CHILD, False), RABBIT, low=1).better, "调上去碰得上它，可目绒兔就打不过了：不出这个主意")
        self.assertEqual(0, self.guess(lost, (CHILD, False), RABBIT, low=2).better, "调下来也一样，会丢一种")

    def test_the_way_down_never_takes_itself_back(self):
        """说「就都打得过」的，换过去就真没有一处太强，也不比队伍高：不能点完又叫他选低。做不到的，指最低的那一级，只说多一些。"""
        from src.ui.panels.p_hunt import _levels
        rows = World({"xysg": (spot(1, "xysg", 0, (BABY, 2), level=(10, 30, 45, 60, 80, 90, 99)), spot(2, "xysg", 200, (BABY, 2), level=(22, 57, 60, 70, 88, 90, 99)),
                               spot(3, "xysg", 400, (CHILD, 2), level=(12, 40, 60, 75, 80, 90, 99)), spot(4, "xysg", 600, (RABBIT, 2), level=(20, 28, 32, 50, 74, 90, 99)))}, gates={"xysg": {CHILD: 2}})
        seen = set()
        for team in (8, 25, 45, 60):
            for wants in ((BABY,), (RABBIT,), (BABY, RABBIT), ((CHILD, False), RABBIT)):
                rows.level = team
                told = {low: self.guess(rows, *wants, low=low) for low in _levels("xysg")}
                for low, one in told.items():
                    if not 0 < one.better < low:
                        self.assertFalse(one.calm)
                        continue
                    there = told[one.better]
                    seen.add(one.calm)
                    with self.subTest(team=team, wants=wants, low=low, better=one.better):
                        self.assertGreater(there.own, one.own)
                        if one.calm:
                            self.assertLessEqual(there.foes[1], team)
                            self.assertEqual(0, sum(maps["xysg"][1].get("等级太高", 0) for maps in there.found.values()))
                            self.assertEqual(one.needs, there.needs, "低到有的都不出现了，不算都打得过")
        self.assertEqual({True, False}, seen)

    def test_a_form_that_no_level_brings(self):
        """要高一级才出现、可换过去也打不到的：写真正的缘故。只在夜里的、太强的都算；换一级就打得到的不算。已经在别处说过的（要做完主线的那几处）不重复。"""
        gates = {"xysg": {CHILD: 2}}
        night = World({"xysg": (spot(1, "xysg", 0, (BABY, 2)), *(spot(n, "xysg", 100 * n, (CHILD, 2), appear="夜晚") for n in (2, 3)), replace(spot(4, "xysg", 600, (CHILD, 2)), quest=True))}, gates=gates)
        self.assertEqual({CHILD: "2 处只在夜晚出现，软件还不会挑时候"}, self.guess(night, BABY).vain)
        self.assertEqual({}, self.guess(night, BABY, low=2).vain, "已经出现了，就不是等级的事")
        self.assertEqual({}, self.guess(night, BABY, done=("xysg",)).vain, "做完主线的那一处，2 级打得到")
        self.assertEqual({}, self.guess(night, BABY, tiers=False).vain)
        strong = World({"xysg": (spot(1, "xysg", 0, (BABY, 2), level=(10, 50)), spot(2, "xysg", 200, (CHILD, 2), level=(10, 48)), spot(3, "xysg", 400, (CHILD, 2), level=(10, 52)))}, level=20, gates=gates)
        got = self.guess(strong, BABY)
        self.assertEqual(({CHILD: "它大约 48 到 52 级，比你的队伍高太多"}, 0), (got.vain, got.better))
        self.assertEqual({}, self.guess(replace(strong, level=45), BABY).vain)

    def test_the_level_belongs_to_the_map(self):
        """弗利斯城邦没有第 1 级：选 1 的，在那里照第 2 级看。换回新芽山谷还是 1。"""
        draft = self.draft(HEN, region="fls")
        self.assertEqual((2, 1, 1), (draft.at(), draft.at("xysg"), draft.low))
        self.assertEqual((5, 5), (lambda one: (one.at(), one.at("xysg")))(replace(draft, low=5)))
        self.assertEqual((2, 1), (lambda one: (one.at(), one.at("xysg")))(replace(draft, low=5, tiers=False)))
        world = World({"xysg": (), "fls": (spot(4, "fls", 0, (HEN, 5), level=(0, 20, 60)),)}, level=30)
        got = self.guess(world, HEN, region="fls")
        self.assertEqual((1, (20, 20), 0), (got.shares[0].places, got.foes, got.better))

    def test_each_kind_says_where_it_can_go(self):
        """一家子住在一起的那一处只算一处；这张图上没有的、去不了的，带着哪张图有、为什么。"""
        from src.ui.panels.p_hunt import Want
        told = self.guess(land(), BABY, (HEN, False))
        self.assertEqual([2, 0], [told.of(Want(code))["xysg"][0] for code in (BABY, HEN)])
        self.assertEqual({"xysg": (0, {}), "fls": (2, {})}, told.of(Want(HEN)))
        self.assertIsNone(told.of(Want(RABBIT)))
        strong = self.guess(crowd((0, [RABBIT]), level=60, **{}), RABBIT)
        self.assertEqual("", strong.why)
        strong.found.clear()
        world = crowd((0, [RABBIT]), level=60)
        world.level = 20
        strong = self.guess(world, RABBIT)
        self.assertEqual(({"xysg": (0, {"等级太高": 1})}, "选的这几种，新芽山谷一处都去不了。换一张图，或者换几种。"), (strong.of(Want(RABBIT)), strong.why))
        self.assertEqual([], self.order(world, RABBIT)["kinds"])

    def test_next_to_a_boss(self):
        """旁边就是首领的，流程不去。数的时候还不知道，算过才看得出来，那一行也得说；一种都去不了的也一样。"""
        from src.ui.panels.p_hunt import Want
        near = (0, [RABBIT]), (30, "首领"), (500, [CHICK])
        told = self.guess(crowd(*near), RABBIT, CHICK)
        self.assertEqual(({"xysg": (0, {"在首领领地里": 1})}, ""), (told.of(Want(RABBIT)), told.why))
        self.assertEqual([("苗鸡一系", 1)], [(one.name, one.places) for one in told.shares])
        self.assertEqual([(CHICK, True)], self.order(crowd(*near), RABBIT, CHICK)["kinds"])
        alone = self.guess(crowd(*near), RABBIT)
        self.assertEqual((0, {"xysg": (0, {"在首领领地里": 1})}, "选的这几种，新芽山谷一处都去不了。换一张图，或者换几种。"),
                         (alone.kills, alone.of(Want(RABBIT)), alone.why))
        higher = self.guess(crowd((0, [BABY]), (30, "首领"), (500, [CHILD]), gates={"xysg": {CHILD: 2}}), BABY, tiers=False)
        self.assertEqual(((0, {"首领": 1, "在首领领地里": 1, "要到更高的世界等级才出现": 1}), alone.why), (higher.of(Want(BABY))["xysg"], higher.why), "别的那几处是还不出现，不能又写着有一处")

    def test_only_its_other_forms_can_be_reached(self):
        """他挑的那种自己全在首领旁边，去的是它进化形态的地方：几处、打得到谁，都照真去得了的说。"""
        from src.ui.panels.p_hunt import Want
        told = self.guess(crowd((0, [BABY]), (30, "首领"), (500, [CHILD]), (600, [CHILD, BABY])), BABY)
        self.assertEqual((2, {BABY, CHILD}), (told.of(Want(BABY))["xysg"][0], set(told.own)))
        told = self.guess(crowd((0, [BABY]), (30, "首领"), (500, [CHILD])), BABY)
        self.assertEqual((1, {CHILD}), (told.of(Want(BABY))["xysg"][0], set(told.own)))

    def test_every_kind_gets_a_place(self):
        """住得再远、再不划算，单子上写了的，一圈里至少去一处。"""
        far = crowd(*((i * 60, [RABBIT]) for i in range(12)), (9_000, [CHICK]))
        told = self.guess(far, RABBIT, CHICK)
        self.assertEqual([("目绒兔", True), ("苗鸡一系", True)], [(one.name, one.places > 0) for one in told.shares])
        self.assertEqual(24, self.order(far, RABBIT, CHICK)["most"], "处数放到顶，去几处由一圈十分钟那条管：估的和真去的才一样")

    def test_what_else_lives_there(self):
        """只能去混着的几处，单子上没有的那几种流程不碰，那几处可能就打不光、不重生。流程开头会说，这里当场就说，他好一起加上。"""
        here = crowd((0, [RABBIT, CHICK]), (100, [RABBIT, CHICK, BABY]))
        self.assertEqual({"苗鸡", "水灵仔"}, set(self.guess(here, RABBIT).others))
        self.assertEqual((), self.guess(here, RABBIT, CHICK, BABY).others)
        self.assertEqual((), self.guess(here, RABBIT, CHICK).others, "头一处不混着别的，就只去那一处")
        beside = crowd((0, [RABBIT]), (10, [CHICK]), (400, [RABBIT]))
        self.assertEqual(((), 2), (lambda one: (one.others, one.shares[0].places))(self.guess(beside, RABBIT)), "挨着的是另一处，不算混着")

    def test_one_that_only_comes_out_higher_up(self):
        """有的进化形态要高一级才出现：照他选的那一级说，碰不上的写明要第几级，不替他往上调。队伍几级都一样。"""
        world = land(gates={"xysg": {CHILD: 2, HEN: 3}}, level=30)
        for level in (None, 8, 30):
            with self.subTest(level=level):
                there = replace(world, level=level)
                self.assertEqual([({CHILD: 2}, 1), ({}, 2)], [(one.needs, one.shares[0].places) for one in (self.guess(there, BABY, low=low) for low in (1, 2))])
                alone = self.guess(there, (CHILD, False))
                self.assertEqual((0, {CHILD: 2}, 2), (alone.kills, alone.needs, alone.better), "只打它一种的，第 1 级开始不了，告诉他改成几级")
        self.assertEqual([{}, {}], [self.guess(world, one).needs for one in (RABBIT, (BABY, False))])
        low = self.guess(world, BABY, tiers=False, low=5)
        self.assertEqual(({CHILD: 2}, 1, 0), (low.needs, low.shares[0].places, low.better), "这个号还不能调：选过几都不算")
        self.assertIn("世界等级", str(self.guess(world, (CHILD, False), tiers=False).found))

    def test_only_what_is_on_the_list_is_counted(self):
        """混着的那几处，每小时几只、多久出一只都只算单子上的。凌晨 4 点那一批头一回去看，混着的也是新的：和流程问的时候说的是一个数。"""
        pure, mixed = (self.guess(crowd(*((i * 60, who) for i in range(4))), RABBIT) for who in ([RABBIT], [RABBIT, CHICK]))
        self.assertEqual(pure.kills, mixed.kills)
        self.assertEqual((5, 10), (pure.richer, mixed.richer))

    def test_already_swept_today(self):
        """今天两张图都扫过的，头一圈见到的早看过了，不能还按凌晨 4 点那一批的机会算：写短了，一开打数字就变长。"""
        from src.kibo.hunt_plan import span
        many = crowd(*((i * 60, [RABBIT] * 3) for i in range(8)), rate=.01)
        fresh, swept = self.guess(many, RABBIT), self.guess(many, RABBIT, swept=True)
        self.assertNotEqual(fresh.mean, swept.mean)
        self.assertEqual((fresh.kills, True), (swept.kills, swept.swept))
        self.assertTrue(span(1.))
        few = [self.guess(crowd(*((i * 60, [RABBIT]) for i in range(8)), rate=.0004), RABBIT, hours=1, swept=swept).chance for swept in (False, True)]
        self.assertGreater(few[0], few[1], "头一圈是凌晨 4 点那一批，机会也要算进「打 1 小时，出一只的机会」里，和旁边的平均是一个算法")

    def test_past_four_in_the_morning(self):
        from datetime import datetime
        from src.ui.panels.p_hunt import past_four
        for hour, hours, want in ((21, 2, False), (21, 8, True), (3, 1, False), (3, 2, True), (4, 12, False), (23, 4, False), (0, 12, True)):
            with self.subTest(hour=hour, hours=hours):
                self.assertIs(want, past_four(datetime(2026, 12, 22, hour), hours))

    def test_guess(self):
        one = self.guess(land(), RABBIT)
        self.assertGreater(one.kills, 0)
        self.assertRegex(one.mean, r"^[\d.]+ (分钟|小时|天)$")
        self.assertEqual(5, one.richer, "凌晨 4 点那一批是平时的几倍，照概率表算")
        longer = self.guess(land(), RABBIT, hours=8)
        self.assertGreater(longer.chance, one.chance)
        self.assertEqual(one.kills, longer.kills)

    def test_each_kind_apart(self):
        told = self.guess(land(), BABY, RABBIT)
        self.assertEqual([("水灵仔一系", 2), ("目绒兔", 1)], [(one.name, one.places) for one in told.shares])
        self.assertAlmostEqual(told.kills, sum(one.kills for one in told.shares), delta=2)
        self.assertNotEqual(told.mean, told.shares[0].mean, "单算一种，比几种一起要久")

    def test_nothing_there_and_no_chance(self):
        self.assertEqual((0, ""), (lambda one: (one.kills, one.mean))(self.guess(land(), (HEN, False))))
        self.assertEqual((0, "", ""), (lambda one: (one.kills, one.mean, one.why))(self.guess(land())))
        none = self.guess(land(rate=0.), RABBIT)
        self.assertGreater(none.kills, 0)
        self.assertEqual(("", "", 0), (none.mean, none.most, none.chance), "照概率出不了的，不能写成无穷大")

    def test_too_many_kinds(self):
        """一张单子最多放 24 种。说清楚去掉几种，不能叫他去调这一页上没有的「处数」。"""
        from src.kibo.lineage import attackable
        from src.kibo.species_index import SPECIES
        names, many = set(), []
        for code, row in SPECIES.items():
            if attackable(code) and row[0] not in names:
                names.add(row[0])
                many.append(code)
        many = many[:25]
        world = World({"xysg": tuple(spot(i, "xysg", 60 * i, (code, 2)) for i, code in enumerate(many))})
        with patch.object(World, "rates", lambda *_a: __import__("src.kibo.hunt_plan", fromlist=["x"]).Rates(dict.fromkeys(many, .001), {}, "测试")):
            told = self.guess(world, *((code, False) for code in many))
            self.assertIn("最多", told.why)
            self.assertNotIn("处数", told.why)
            self.assertEqual("", self.guess(world, *((code, False) for code in many[:24])).why)

    def test_what_is_handed_over(self):
        """一种一种地交过去，各自写着带不带进化形态；这张图上去不了的那几种不带。"""
        got = self.order(land(), BABY, (CHICK, False), (HEN, False), hours=4, after="continue", tiers=False)
        self.assertEqual(dict(kinds=[(BABY, True), (CHICK, False)], region="xysg", hours=4., after="continue", low=None, tiers=False, who=0, raise_first=True, dress=True, squads=True, past=False, most=24, anyway=True), got,
                         "该问的这一页都问过了，进了游戏不再问一遍，那时候人可能走开了")
        self.assertEqual([1, 4], [self.order(land(), BABY, low=low)["low"] for low in (1, 4)], "第几级每次都写：流程就在那一级打，不替他往上调")

    def test_goes_on_unless_he_said_stop(self):
        """主人 2026-12-24：默认接着打。1.1.1 以前没动过也存着「停下」，分不出是不是他选的，照新的默认；以后亲手选的停下记得住。"""
        from src.ui.panels import p_hunt
        of = p_hunt.Draft.of
        self.assertEqual(["continue"] * 4, [of(saved).after for saved in (None, {}, {"after": "stop"}, {"after": "continue"})])
        for pick in ("stop", "continue"):
            self.assertEqual(pick, of(replace(of(None), after=pick).row()).after)
        self.assertEqual("stop", of({"after": "continue", "then": "stop"}).after)

    def test_remembered_and_mended(self):
        """存盘的样子读回来还是它；哪一项坏了只丢那一项。"""
        from src.ui.panels.p_hunt import Draft
        mine = self.draft(BABY, (RABBIT, False), region="fls", hours=8, after="continue", low=4, tiers=False, who=3, raise_first=False, dress=False, squads=False)
        self.assertEqual(mine, Draft.of(mine.row()))
        self.assertEqual([1, 2, 7], [Draft.of({"low": low}).low for low in (1, 2, 7)])
        self.assertEqual([1] * 8, [Draft.of(saved).low for saved in ({}, *({"low": low} for low in (0, 8, -1, True, "2", 2., None)))], "以前的单子没有这一项，写坏了的也是，都当第 1 级")
        self.assertEqual(-1, Draft.of({"who": -1}).who)
        for bad in (None, [], "x", {"wants": 5}, {"wants": True}, {"hours": 2.0}, {"region": "别处", "hours": True, "after": 3, "tiers": "是", "who": 4, "raise_first": 1, "dress": 0, "squads": 0}, {"who": True}, {"who": "2"}):
            self.assertEqual(Draft(), Draft.of(bad))
        got = Draft.of({"wants": [["没有这种", True], ["500297", True], [BABY], [RABBIT, "是"], [CHICK, True], [CHICK, False]], "hours": 7, "region": "fls"})
        self.assertEqual((1, CHICK, "fls", 2), (len(got.wants), got.wants[0].code, got.region, got.hours))

    def test_the_level_is_called_one_thing(self):
        """页面上选的是「几级」：说它的话里不混着写「第几档」，也没有数字以外的英文。"""
        from src.ui.texts import TEXTS
        mine = {key: text for key, text in TEXTS.items() if key.startswith(("hunt.low", "hunt.row_need", "hunt.row_part", "hunt.row_missed", "hunt.row_never", "hunt.list_", "hunt.need_higher", "hunt.need_weaker", "hunt.guess_high"))}
        self.assertGreater(len(mine), 15)
        for key, text in mine.items():
            self.assertNotIn("档", text, key)
        self.assertNotIn("hunt.late", TEXTS)

    def test_overlapping_kinds_from_a_file(self):
        """界面上拼不出来，存盘的文件里可能有：两种的进化形态重了。合成一系算，两行都说得出话。"""
        from src.ui.panels.p_hunt import Want
        told = self.guess(land(), BABY, CHILD)
        self.assertEqual([("水灵仔一系", 2)], [(one.name, one.places) for one in told.shares])
        self.assertEqual([2, 2], [told.of(Want(code))["xysg"][0] for code in (BABY, CHILD)])

    def test_real_order_accepts_it(self):
        """流程那边改了单子的写法，这里先知道。"""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.tasks import hunt_hands
        from src.ui.panels.p_hunt import WHO
        order = self.order(land(), BABY, (CHICK, False), hours=1, who=2, raise_first=False, low=3)
        with TemporaryDirectory() as folder, patch.object(hunt_hands, "ORDER", Path(folder) / "order.json"):
            made = hunt_hands.write_order(**order)
            self.assertEqual(hunt_hands.HERE, hunt_hands.write_order(**{**order, "who": WHO[-1]}).who)
            self.assertEqual((3, None), (made.low, hunt_hands.write_order(**{**order, "low": None, "tiers": False}).low))
        from src.kibo.hunt_loop import TIERS
        from src.ui.panels.p_hunt import TOP
        self.assertEqual(len(TIERS), TOP)
        self.assertEqual((hunt_hands.AUTO, hunt_hands.HERE, False, None), (WHO[0], WHO[-1], made.raise_first, made.high))
        self.assertEqual(("xysg", 1., "continue", True, True, 24, 2), (made.region, made.hours, made.after, made.tiers, made.anyway, made.most, made.who))
        self.assertEqual([("水灵仔一系", (BABY, CHILD, GROWN)), ("苗鸡", (CHICK,))], [(line.text, line.codes) for line in made.lines])


class Page(Board):
    def setUp(self):
        from src.ui import actions
        from src.ui.panels import p_hunt
        self.p, self.a, self.prefs, self.stamp, self.bad, self.more = p_hunt, actions, Prefs(), ("甲",), {}, {}
        self.land, stack = land(), self.enterContext(ExitStack())
        fed(self, lambda: self.land)
        for part in (patch.object(p_hunt, "stamp", lambda: self.stamp),
                     patch.object(p_hunt, "grounds", lambda: self.bad), patch.object(p_hunt, "LOOK_S", 0), patch.object(actions, "FLIP_S", 0)):
            stack.enter_context(part)
        from src.ui import hunting as reader
        reader.passed.clear()
        self.tops = {}                                                   # 上次看到这个号最高能选第几级
        stack.enter_context(patch.object(p_hunt, "unlocked", lambda: self.tops))
        self.site, self.waits = lambda region, mark: None, True          # 默认没有地形：照资料说「大约」
        from src.tasks import hunt_hands
        stack.enter_context(patch.object(hunt_hands, "site_of", lambda region, mark=(): self.site(region, mark)))
        self.given = True
        stack.enter_context(patch.object(p_hunt.consent, "given", lambda *_who: self.given))

    def page(self, width=480, height=640, **more):
        panel = self.p.HuntPanel()
        self.put(panel, width, height)
        panel.window()._kibo_mode = types.SimpleNamespace(advanced=True, prefs=self.prefs)
        panel.draft = None                                               # 真的窗口一开始就有这份记录，这里是摆出来以后才给的，叫它重读
        self.last = facts(done_today=BOTH, **more)
        self.feed(panel, self.last)
        self.ready(panel)
        return panel

    def ready(self, panel):
        """等后台算完。"""
        until = time.monotonic() + 20
        while (panel.behind.busy or panel.land is None or self.waits and panel.digging.busy) and time.monotonic() < until:
            env.pump(.02)
        self.feed(panel, self.last, **self.more)
        settle()

    def again(self, panel):
        """资料换过了：重读一遍。先喂一下它才知道要读，不然干等到超时。"""
        panel.land = None
        self.feed(panel, self.last)
        self.ready(panel)

    def add(self, panel, name):
        panel.add.clicked.emit()
        panel.word.setText(name)
        panel.word.returnPressed.emit()
        self.ready(panel)

    def notes(self, panel):
        return [(row.name.text(), row.note.text()) for row in panel.rows]


class Adding(Page):
    """一种一种往上加。"""

    def test_first_time(self):
        panel = self.page()
        self.assertEqual("加一种奇波", panel.add.text())
        self.assertIn("先加一种想打的。几种可以一起打，软件会排好路线，轮着去。", words(panel))
        self.assertEqual((False, "先加一种想打的奇波。"), (panel.go.isEnabled(), panel.why.text()))
        self.assertFalse(panel.card.isVisible() or panel.finder.isVisible())

    def test_my_own_desktop_can_hunt_too(self):
        """主人 2026-12-25：每一样两种桌面都能用。用自己桌面的人，这一页和在后台跑的一样填，不叫他换。"""
        panel = self.page(where="desk")
        self.assertEqual(("先加一种想打的奇波。", False), (panel.why.text(), panel.back.isVisible()))
        self.assertEqual(("", False), self.p.barred("xysg", facts(where="desk"), {}))
        self.assertIn("没有新芽山谷的地形", self.p.barred("xysg", facts(where="desk"), {"xysg": "none"})[0])
        self.assertEqual([("", False)] * 2, [self.p.barred("xysg", facts(server=server), {}) for server in ("繁中服", "日服")], "先试一圈的不拦在这里，点开始的时候问")
        self.enterContext(patch.dict("src.kibo.servers.CAN", {"zh-TW": {}}))
        self.assertEqual(("繁中服现在还不能反复打奇波，还在做。玩的不是繁中服、软件认错了的，才到「设置」里「是哪个服」改。", False), self.p.barred("xysg", facts(server="繁中服"), {}))

    def test_where_not_picked_is_said_before_anything_else(self):
        """还没选在哪里跑的：一种都还没加，头一眼就知道要先去选，旁边就能去。不替他选。"""
        panel = self.page(where=None)
        self.assertEqual(("还没选在哪里跑。先回首页选一个，两种都能打。", "回首页去选", True), (panel.why.text(), panel.back.text(), panel.back.isVisible()))
        panel.back.clicked.emit()
        self.assertEqual([("go_home", None)], self.did())

    def test_one_after_another(self):
        panel = self.page()
        self.add(panel, "水灵仔")
        self.assertEqual([("水灵仔", "连同水灵偶，新芽山谷大约有 2 处。")], self.notes(panel))
        self.assertTrue(panel.rows[0].family.isChecked(), "默认连同进化形态")
        self.assertEqual("再加一种", panel.add.text())
        self.assertTrue(panel.go.isEnabled())
        self.add(panel, "目绒兔")
        self.assertEqual(["水灵仔", "目绒兔"], [name for name, _note in self.notes(panel)])
        self.assertFalse(panel.rows[1].family.isVisible(), "只有一种样子的，不问要不要连同进化形态")
        self.assertRegex(panel.all.text(), r"^每小时大约打 \d+ 只。平均 .+出一只特殊的，九成把握要 .+。\n一圈 \d+ 处 \d+ 只，大约 .+，在 10 分钟以内。$")
        self.assertRegex(panel.within.text(), r"^打 2 小时，出一只的机会大约 \d+%。$")
        self.assertRegex(panel.why.text(), r"^平均 .+出一只特殊的，每小时大约打 \d+ 只。会自己打开游戏", "窗口小的时候，不用往下翻也看得到")
        self.assertEqual(2, len(panel.each.text().splitlines()), "先写总的，再一种一种分开")
        self.assertEqual({"region": "xysg", "wants": [[BABY, True], [RABBIT, True]], "hours": 2, "then": "continue", "low": 1, "tiers": True, "who": 0, "raise_first": True, "dress": True, "squads": True, "done": [], "guessed": []}, self.prefs.data["hunt"])

    def test_who_fights(self):
        """没进游戏就能选，下次打开还在，跟着单子交过去。没选过的是「自动」，以前存着 0 的也是；谁在场谁打另有一项。"""
        panel = self.page()
        self.assertEqual("0", panel.who.current_key())
        self.assertIn("自动：从队里挑练度最高的，差不多的挑远程。要先看过一遍角色和背包；认不清队里是谁，就谁在场谁打。", words(panel))
        panel.who.set_current("2")
        self.add(panel, "水灵仔")
        self.assertEqual(2, self.prefs.data["hunt"]["who"])
        self.assertEqual(2, self.p.order_of(panel.draft, panel.told)["who"])
        self.assertEqual("2", self.page().who.current_key())
        panel.who.set_current("-1")
        self.assertEqual(-1, self.p.order_of(panel.draft, panel.told)["who"])

    def test_which_tier_to_catch_in(self):
        """抓之前先调到最高档，是默认；关掉的照他的，下次还在。这个号还不能调世界等级的，不问。"""
        panel = self.page()
        self.add(panel, "水灵仔")
        self.assertEqual(("top", True), (panel.raising.current_key(), self.p.order_of(panel.draft, panel.told)["raise_first"]))
        panel.raising.set_current("stay")
        self.assertEqual((False, False), (self.prefs.data["hunt"]["raise_first"], self.p.order_of(panel.draft, panel.told)["raise_first"]))
        self.assertEqual("stay", self.page().raising.current_key())
        self.assertFalse(panel.raise_row.isHidden())
        panel._set(tiers=False)
        self.assertTrue(panel.raise_row.isHidden())

    def test_still_there_next_time(self):
        panel = self.page()
        self.add(panel, "水灵仔")
        space(panel.rows[0].family)
        panel.hours.set_current("8")
        self.ready(panel)
        again = self.page()
        self.assertEqual([("水灵仔", "新芽山谷大约有 1 处。")], self.notes(again))
        self.assertEqual((False, "8"), (again.rows[0].family.isChecked(), again.hours.current_key()))
        self.assertIn("打 8 小时", again.within.text())

    def test_not_on_this_map(self):
        """这张图上没有的，那一行当场写明哪里有，不等开跑才说。别的几种照样能打。"""
        panel = self.page()
        self.add(panel, "菜鸡")
        self.assertEqual("新芽山谷打不到菜鸡，只有苗鸡，大约 1 处。", self.notes(panel)[0][1], "只写「连同苗鸡有 1 处」的话，他以为这里打得到菜鸡")
        self.assertEqual("warn", panel.rows[0].note.property("ink"))
        space(panel.rows[0].family)
        self.ready(panel)
        self.assertEqual("新芽山谷没有，弗利斯城邦有 2 处能去。这次不打它。", self.notes(panel)[0][1])
        self.assertEqual("warn", panel.rows[0].note.property("ink"))
        self.assertEqual((False, "选的这几种，新芽山谷一处都去不了。换一张图，或者换几种。"), (panel.go.isEnabled(), panel.why.text()))
        self.add(panel, "目绒兔")
        self.assertTrue(panel.go.isEnabled())
        self.assertEqual("", panel.each.text(), "只有一种真能打，不用分开写")
        panel.region.set_current("fls")
        self.ready(panel)
        self.assertEqual([("菜鸡", "弗利斯城邦大约有 2 处。"), ("目绒兔", "新芽山谷有 1 处能去，弗利斯城邦没有。这次不打它。")], self.notes(panel))

    def test_why_it_cannot_go_there(self):
        """有是有，去不了：当场写明为什么。首领旁边的，数的时候还不知道，算过以后才补上。"""
        self.land = crowd((0, [RABBIT]), (30, "首领"), (500, [CHICK]))
        panel = self.page()
        self.add(panel, "目绒兔")
        no = "目绒兔", "新芽山谷有 1 处，去不了（在首领领地里 1 处）。这次不打它。"
        self.assertEqual(([no], False, "选的这几种，新芽山谷一处都去不了。换一张图，或者换几种。"), (self.notes(panel), panel.go.isEnabled(), panel.why.text()),
                         "只有它一种的时候也得写在那一行上，不能一边写着有 1 处，一边说去不了")
        self.add(panel, "苗鸡")
        self.assertTrue(panel.go.isEnabled())
        self.assertEqual([no, ("苗鸡", "新芽山谷大约有 1 处。")], self.notes(panel), "菜鸡这张图上没有，不能写「连同菜鸡」")
        with patch.object(panel, "_reckon"):                              # 改了打几小时，新的还没算出来：去不去得了和这个没关系，不能闪回「大约有 1 处」
            panel.hours.set_current("4")
            self.assertEqual((no, True), (self.notes(panel)[0], panel.go.isEnabled()))

    def test_why_not_the_others(self):
        """玩家问「蝙蝠为什么只有 2 处」：去得了几处后面，接着说别的几处为什么不去。"""
        self.land = crowd((0, [RABBIT]), (30, "首领"), (500, [RABBIT]), (900, [RABBIT]))
        self.land.homes["xysg"] = tuple(replace(one, special=one.x != 900.) for one in self.land.homes["xysg"])
        panel = self.page()
        self.add(panel, "目绒兔")
        (_, note), = self.notes(panel)
        self.assertTrue(note.startswith("新芽山谷大约有 1 处。另外 1 处"), note)
        self.assertIn("1 处在首领领地里", note)
        self.assertIn("1 处不出特殊奇波", note)

    def test_only_where_it_is_mixed(self):
        """有不混的就只去不混的，只能去混着的那一种照样去，混着谁写在「大概会怎样」里。"""
        self.land = crowd((0, [RABBIT]), (100, [CHICK, BABY]), (200, [CHICK, BABY]))
        panel = self.page()
        self.add(panel, "目绒兔")
        self.assertFalse(panel.others.isVisible(), "目绒兔那一处不混着别的")
        self.add(panel, "苗鸡")
        self.assertIn("还混着水灵仔，", panel.others.text())

    def test_what_else_lives_there_is_named(self):
        self.land = crowd((0, [RABBIT, CHICK]), (100, [RABBIT, CHICK]))
        panel = self.page()
        self.add(panel, "目绒兔")
        self.assertEqual("这几处还混着苗鸡，挡在跟前的才顺手打。见到特殊的，不管是哪一种都停手。", panel.others.text())
        self.assertTrue(panel.others.isVisible())
        self.add(panel, "苗鸡")
        self.assertFalse(panel.others.isVisible())

    def test_an_evolved_form_that_only_comes_out_higher_up(self):
        """带着的进化形态这一级碰不上：那一行写明要第几级，旁边给「改成 2 级」。他点了才换，加奇波、换图都不替他换。"""
        self.land = replace(land(), gates={"xysg": {CHILD: 2}}, level=30)
        panel = self.page()
        self.assertFalse(panel.low_go.isVisible())
        self.add(panel, "水灵仔")
        self.assertEqual(("新芽山谷大约有 1 处。水灵偶要世界等级 2 级才出现，这次碰不上。", 1), (self.notes(panel)[0][1], panel.draft.low))
        self.assertEqual(("text2", True, "改成 2 级，水灵偶也打得到"), (panel.rows[0].note.property("ink"), panel.low_go.isVisible(), panel.low_go.text()))
        panel.low_go.clicked.emit()
        self.ready(panel)
        self.assertEqual((1, 2, False), (panel.low.currentIndex(), self.prefs.data["hunt"]["low"], panel.low_go.isVisible()))
        self.assertIs(panel.low, panel.window().focusWidget(), "那一行收起来了，键盘留在下拉框上")
        self.assertEqual("连同水灵偶，新芽山谷大约有 2 处。", self.notes(panel)[0][1])
        self.assertIn("等级越高它们越耐打", panel.higher.text())
        space(panel.tiers)                                               # 这个号还不能调
        self.ready(panel)
        self.assertEqual("新芽山谷大约有 1 处。水灵偶要更高的世界等级才出现，这个号现在碰不上。", self.notes(panel)[0][1])
        self.assertFalse(panel.low_go.isVisible() or panel.low_row.isVisible() or panel.higher.isVisible())
        panel.add.clicked.emit()
        self.assertNotIn("水灵偶", [one.name for one in panel.list.rows.rows], "调不了的，列表里也别叫他去调")

    def test_the_one_you_picked_does_not_come_out_at_this_level(self):
        """他挑的正是要高一级才出现的那种：那一行说清要第几级、现在选的是几级。不能调等级的，不叫他去选。"""
        self.land = replace(land(), gates={"xysg": {CHILD: 2}})
        panel = self.page()
        self.add(panel, "水灵偶")
        self.assertEqual("水灵偶要世界等级 2 级才出现，这次只打水灵仔，新芽山谷大约 1 处。", self.notes(panel)[0][1])
        self.assertEqual(("warn", True), (panel.rows[0].note.property("ink"), panel.go.isEnabled()))
        space(panel.tiers)
        self.ready(panel)
        self.assertEqual("新芽山谷打不到水灵偶，只有水灵仔，大约 1 处。水灵偶要更高的世界等级才出现，这个号现在碰不上。", self.notes(panel)[0][1])
        space(panel.tiers)
        self.ready(panel)
        space(panel.rows[0].family)
        self.ready(panel)
        self.assertEqual("水灵偶要世界等级 2 级才出现，现在选的是 1 级，这次不打它。", self.notes(panel)[0][1])
        self.assertEqual((False, "选的这几种要世界等级 2 级才出现。改成 2 级再打。"), (panel.go.isEnabled(), panel.why.text()))
        panel.low_go.clicked.emit()
        self.ready(panel)
        self.assertEqual(("新芽山谷大约有 1 处。", True), (self.notes(panel)[0][1], panel.go.isEnabled()))

    def test_waiting_for_the_level_and_for_the_quest(self):
        """夜猫鸮：几处要高一级才出现，另外几处要先做完主线。两样都要说。另一张图上打得到的，也告诉他。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (CHILD, 2)), spot(2, "xysg", 200, (CHILD, 2)), replace(spot(3, "xysg", 400, (CHILD, 2)), quest=True)), "fls": (spot(4, "fls", 0, (CHILD, 5)),)},
                          gates={"xysg": {CHILD: 2}})
        self.prefs.data["hunt"] = {"wants": [[CHILD, False]]}
        panel = self.page()
        self.assertEqual("水灵偶要世界等级 2 级才出现，现在选的是 1 级，这次不打它。另外 1 处要做完主线「约定的夙愿之星」才出现。弗利斯城邦有 1 处能去。", self.notes(panel)[0][1])

    def test_which_level_to_fight_at(self):
        """主人 2026-12-29：「可以选择刷多少世界等级的怪，默认1级」。七级都摆着，选了记得住，跟着单子交过去；排在奇波前面。"""
        from src.kibo.hunt_loop import TIERS
        panel = self.page()
        self.assertEqual([f"{n} 级 {name}" for n, name in enumerate(TIERS, 1)], [panel.low.itemText(i) for i in range(panel.low.count())])
        self.assertEqual((0, "世界等级"), (panel.low.currentIndex(), panel.low.accessibleName()))
        self.assertIn("软件只用普攻，免得技能收不住、误伤特殊奇波。觉得打得慢，就选低一级：越高它们越强。停下时调回你原来的。", panel.low_row.note.text())
        self.add(panel, "目绒兔")
        self.assertEqual(1, self.p.order_of(panel.draft, panel.told)["low"], "没动过的也写着：就在第 1 级，不替他往上调")
        panel.low.setCurrentIndex(4)
        panel.low.activated.emit(4)
        self.ready(panel)
        self.assertEqual((5, 5), (self.prefs.data["hunt"]["low"], self.p.order_of(panel.draft, panel.told)["low"]))
        self.assertEqual(4, self.page().low.currentIndex(), "下次打开还在")
        self.assertLess(panel.low.mapTo(panel, panel.low.rect().topLeft()).y(), panel.add.mapTo(panel, panel.add.rect().topLeft()).y())
        space(panel.tiers)
        self.ready(panel)
        self.assertEqual((True, 5, None), (panel.low_row.isHidden(), self.prefs.data["hunt"]["low"], self.p.order_of(panel.draft, panel.told)["low"]), "收起来，记着，不交过去")
        space(panel.tiers)
        self.assertEqual((False, 4), (panel.low_row.isHidden(), panel.low.currentIndex()))

    def test_how_strong_they_are_there(self):
        """选高了的，说清它们几级、比不比队伍高。只提醒，照样能开始；一种都打不过了才不让，告诉他改成几级。"""
        self.land = crowd((0, [RABBIT]), (200, [RABBIT]), level=(10, 40, 90))
        self.land.level = 30
        panel = self.page()
        self.add(panel, "目绒兔")
        note = lambda: (panel.low_say.text(), panel.low_say.property("ink"))
        plain = "软件只用普攻，免得技能收不住、误伤特殊奇波。觉得打得慢，就选低一级：越高它们越强。停下时调回你原来的。"
        self.assertEqual(("这次去打的奇波大约 10 级，你的队伍大约 30 级。", "text2"), note())
        self.assertEqual(plain + note()[0], panel.low.accessibleDescription())
        panel._set(low=2)
        self.ready(panel)
        self.assertEqual(("这次去打的奇波大约 40 级，比你的队伍（大约 30 级）高，打得慢，也容易倒下。选低一点更稳。", "warn"), note())
        self.assertEqual((plain, "text2"), (panel.low_row.note.text(), panel.low_row.note.property("ink")), "平常那句另起一行，不跟着变颜色")
        self.assertEqual(note()[0], panel.low.accessibleDescription(), "要提醒的时候，念的就是提醒的那句")
        self.assertTrue(panel.go.isEnabled())
        panel._set(low=3)
        self.ready(panel)
        self.assertEqual((False, "选的这几种在这一级比你的队伍高太多，打不过。把世界等级选低一点。", "改成 1 级，就都打得过", True), (panel.go.isEnabled(), panel.why.text(), panel.low_go.text(), panel.low_go.isVisible()))
        self.assertEqual(("它们大约 90 级，比你的队伍（大约 30 级）高太多。", "warn"), note(), "打不过的，不说「打得慢」")
        panel.low_go.clicked.emit()
        self.ready(panel)
        self.assertEqual(("text2", False), (note()[1], panel.low_go.isVisible()), "点完不能又叫他选低")
        self.land = replace(self.land, level=5)                          # 最低那一级就比队伍高：没有更低的可选，不叫他选低一级
        panel._set(low=1)
        self.again(panel)
        self.assertEqual(("warn", True, False), (note()[1], "已经是最低的一级了，先把队伍练高一点更稳。" in note()[0], "选低一点" in note()[0]))
        self.land = replace(self.land, level=None)
        self.again(panel)
        self.assertEqual(("这次去打的奇波大约 10 级。", "text2"), note())
        panel._set(low=2)
        self.ready(panel)
        self.assertEqual(("还不知道你的队伍几级，选高了可能打不过。先让软件看一遍角色和背包。这次去打的奇波大约 40 级。", "warn"), note())

    def test_the_link_says_what_it_brings(self):
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3)), spot(2, "xysg", 100, (CHILD, 3)), spot(3, "xysg", 200, (GROWN, 3)))}, gates={"xysg": {CHILD: 2, GROWN: 2}})
        panel = self.page()
        self.add(panel, "水灵仔")
        self.assertEqual("改成 2 级，水灵偶等 2 种也打得到", panel.low_go.text())
        self.assertEqual("世界等级改成 2 级，水灵偶等 2 种也打得到", panel.low_go.accessibleName())
        self.assertEqual("新芽山谷大约有 1 处。水灵偶、汐灵偶要世界等级 2 级才出现，这次碰不上。", self.notes(panel)[0][1])
        self.assertFalse(panel.low_cost.isVisible(), "处数没少、也没更强，没什么要付出的")

    def test_the_link_says_what_it_costs(self):
        """换高一级能多打一种，可别的可能去不了、奇波也比队伍高：写在链接下面，点以前就看得到。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3), level=(22, 52)), spot(2, "xysg", 300, (BABY, 3), level=(30, 64)), spot(3, "xysg", 600, (BABY, 3), level=(32, 66)),
                                    spot(4, "xysg", 900, (CHILD, 3), level=(32, 57)))}, level=45, gates={"xysg": {CHILD: 2}})
        panel = self.page()
        self.add(panel, "水灵仔")
        self.assertEqual(("改成 2 级，水灵偶也打得到", "那样的话，它们会到 57 级，比你的队伍高，能去的从 3 处变成 2 处。", True), (panel.low_go.text(), panel.low_cost.text(), panel.low_cost.isVisible()))
        self.assertEqual(panel.low_cost.text(), panel.low_go.accessibleDescription())
        panel.low_go.clicked.emit()
        self.ready(panel)
        self.assertEqual((2, False, False), (panel.draft.low, panel.low_go.isVisible(), panel.low_cost.isVisible()))
        self.land = replace(self.land, level=None)                       # 不知道队伍几级：不说比它高，说会到几级
        panel._set(low=1)
        self.again(panel)
        self.assertEqual("那样的话，它们会到 66 级。", panel.low_cost.text())

    def test_only_what_it_goes_for_is_counted(self):
        """太强的那几处不去，写的几级就是真去打的那几处的，后面说一声更强的不去。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3), level=12), spot(2, "xysg", 300, (RABBIT, 3), level=88))}, level=40)
        panel = self.page()
        self.add(panel, "水灵仔")
        self.assertEqual("这次去打的奇波大约 12 级，你的队伍大约 40 级。", panel.low_say.text())
        panel._wants([*panel.draft.wants, self.p.Want(RABBIT)])
        self.ready(panel)
        self.assertEqual("这次去打的奇波大约 12 级（更强的不去），你的队伍大约 40 级。", panel.low_say.text())

    def test_the_wheel_leaves_the_level_alone(self):
        """选完以后下拉框还拿着键盘。鼠标停在它上面往下翻，翻的是页面，存着的世界等级不能悄悄变。方向键照旧能换。"""
        from PySide6.QtCore import QEvent, QPoint, QPointF
        from PySide6.QtGui import QKeyEvent, QWheelEvent
        self.land = replace(land(), gates={"xysg": {CHILD: 2}})
        panel = self.page(height=420)
        self.add(panel, "水灵仔")
        panel.low_go.clicked.emit()
        self.ready(panel)
        self.assertTrue(panel.low.hasFocus())
        at = QPointF(panel.low.rect().center())
        for down in (-120, 120):
            wheel = QWheelEvent(at, panel.low.mapToGlobal(at), QPoint(), QPoint(0, down), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(panel.low, wheel)
            self.assertFalse(wheel.isAccepted(), "没人要的滚轮会交给外面，翻的是页面")
        settle()
        self.assertEqual((2, 1), (self.prefs.data["hunt"]["low"], panel.low.currentIndex()))
        QApplication.sendEvent(panel.low, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier))
        self.ready(panel)
        self.assertEqual(3, self.prefs.data["hunt"]["low"])

    def test_the_link_does_what_it_says(self):
        """正重读资料的时候，算好的清空了，链接还摆着：点了就换成它写着的那一级，不能存成 1 级。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (RABBIT, 3), level=(10, 20, 30, 38, 60, 70, 80)),)}, level=40)
        self.prefs.data["hunt"] = {"wants": [[RABBIT, True]], "low": 7}
        panel = self.page()
        self.assertEqual("改成 4 级，就都打得过", panel.low_go.text())
        panel.told = self.p.Guess()
        panel._sync_level()
        self.assertTrue(panel.low_go.isVisible())
        panel.low_go.clicked.emit()
        self.assertEqual(4, self.prefs.data["hunt"]["low"])
        self.ready(panel)
        self.assertFalse(panel.low_go.isVisible())
        panel._take_better()
        self.assertEqual(4, self.prefs.data["hunt"]["low"], "没摆出来的不算")

    def test_what_is_under_the_button_says_it_is_the_lowest_ones_pace(self):
        """高一级一只要打多久没量过。「大概会怎样」窗口小的时候要翻才看得到，按钮下面那句里也要说。"""
        panel = self.page()
        self.add(panel, "目绒兔")
        self.assertRegex(panel.why.text(), r"^平均 .+出一只特殊的，每小时大约打 \d+ 只。会自己")
        panel._set(low=2)
        self.ready(panel)
        self.assertRegex(panel.why.text(), r"^照最低一级的快慢估，平均 .+出一只特殊的，每小时打 \d+ 只；真打起来会慢。会自己")
        self.add(panel, "菜鸡")
        panel._set(region="fls", low=1)
        self.ready(panel)
        self.assertRegex(panel.why.text(), r"^平均 ", "弗利斯城邦最低就是 2 级")
    def test_from_which_level_to_which(self):
        self.land = World({"xysg": (spot(1, "xysg", 0, (RABBIT, 3), level=12), spot(2, "xysg", 100, (RABBIT, 3), level=17))}, level=30)
        panel = self.page()
        self.add(panel, "目绒兔")
        self.assertEqual("这次去打的奇波大约 12 到 17 级，你的队伍大约 30 级。", panel.low_say.text())
        self.land = replace(self.land, level=15)
        self.again(panel)
        self.assertIn("大约 12 到 17 级，有的比你的队伍（大约 15 级）高，打得慢，也容易倒下", panel.low_say.text())

    def test_the_map_without_a_first_level(self):
        """弗利斯城邦没有 1 级：说清在那里照几级打。换回新芽山谷还是 1 级。"""
        panel = self.page()
        self.add(panel, "菜鸡")
        self.assertNotIn("没有 1 级", panel.low_row.note.text())
        panel.region.set_current("fls")
        self.ready(panel)
        self.assertIn("弗利斯城邦没有 1 级，在这里照 2 级打。", panel.low_row.note.text())
        self.assertEqual((0, 7, False), (panel.low.currentIndex(), panel.low.count(), panel.higher.isVisible()))
        panel.region.set_current("xysg")
        self.ready(panel)
        self.assertEqual((0, 1), (panel.low.currentIndex(), panel.draft.low))
        self.assertNotIn("没有 1 级", panel.low_row.note.text())

    def test_not_unlocked_the_last_time_it_looked(self):
        """上次看到最高能选第 3 级：选高了只提醒一句，照样能开始，他可能刚解锁。"""
        self.tops, self.land = {"xysg": 3}, crowd((0, [RABBIT]), level=(10,) * 7)
        self.land.level = 30
        panel = self.page()
        self.add(panel, "目绒兔")
        for low, said in ((3, False), (4, True)):
            panel._set(low=low)
            self.ready(panel)
            self.assertIs(said, "上次看到这个号最高能选「3 级 跃之星涌」。还没解锁的话，就照最高能选的那一级打。" in panel.low_say.text())
            self.assertEqual((True, "text2"), (panel.go.isEnabled(), panel.low_say.property("ink")))

    def test_not_unlocked_and_a_form_needs_it(self):
        """上次看到最高能选第 1 级，单子上有要第 2 级才出现的：不给「改成 2 级」的链接，说要先解锁；他还是选了 2 级的，说会停下来，不说「照最高能选的打」。"""
        self.tops = {"xysg": 1}
        self.land = replace(land(), gates={"xysg": {CHILD: 2}}, level=30)
        panel = self.page()
        self.add(panel, "水灵仔")
        self.assertEqual((False, True), (panel.low_go.isVisible(), panel.go.isEnabled()))
        self.assertIn("水灵偶要 2 级才出现，上次看到这个号最高能选「1 级 初之星溯」，要先在游戏里解锁。", panel.low_say.text())
        panel._set(low=2)
        self.ready(panel)
        self.assertTrue(panel.low_say.text().startswith("上次看到这个号最高能选「1 级 初之星溯」，单子上有的要 2 级才出现。还没解锁的话，它不会打，会停下来请你改。"), "最要紧的在前")
        self.assertEqual((False, "warn", True), ("照最高能选的" in panel.low_say.text(), panel.low_say.property("ink"), panel.go.isEnabled()), "他可能刚解锁了，不拦")
        panel._wants([self.p.Want(BABY, False)])
        self.ready(panel)
        self.assertIn("就照最高能选的那一级打。", panel.low_say.text())
        panel._set(low=1, wants=[[CHILD, False]])
        self.ready(panel)
        self.assertEqual((False, False, "选的这几种要世界等级 2 级才出现，上次看到这个号最高能选 1 级。先在游戏里解锁，或者换几种。"), (panel.low_go.isVisible(), panel.go.isEnabled(), panel.why.text()))
        self.tops = {}
        self.ready(panel)
        self.assertEqual((True, "选的这几种要世界等级 2 级才出现。改成 2 级再打。"), (panel.low_go.isVisible(), panel.why.text()))

    def test_a_form_that_no_level_brings_is_said(self):
        """换一级也打不到的，别只写要几级：他照着换过去，还是打不到。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 2)), spot(2, "xysg", 200, (CHILD, 2), appear="夜晚"), spot(3, "xysg", 400, (GROWN, 2)))}, gates={"xysg": {CHILD: 2, GROWN: 2}})
        panel = self.page()
        self.add(panel, "水灵仔")
        self.assertEqual("新芽山谷大约有 1 处。水灵偶要世界等级 2 级才出现，换过去也打不了：1 处只在夜晚出现，软件还不会挑时候。汐灵偶要世界等级 2 级才出现，这次碰不上。", self.notes(panel)[0][1])
        self.assertEqual("改成 2 级，汐灵偶也打得到", panel.low_go.text())
        panel._wants([self.p.Want(CHILD)])
        self.ready(panel)
        self.assertEqual("水灵偶要世界等级 2 级才出现，换过去也打不了：1 处只在夜晚出现，软件还不会挑时候。这次只打水灵仔，新芽山谷大约 1 处。汐灵偶要世界等级 2 级才出现，这次碰不上。", self.notes(panel)[0][1])
        panel._wants([self.p.Want(CHILD, False)])
        self.ready(panel)
        self.assertEqual("水灵偶要世界等级 2 级才出现，换过去也打不了：1 处只在夜晚出现，软件还不会挑时候。这次不打它。", self.notes(panel)[0][1])
        self.assertEqual("选的这几种，新芽山谷一处都去不了。换一张图，或者换几种。", panel.why.text())

    def test_the_list_names_the_other_level(self):
        """这一级打不到、换一级就打得到的，排在打得到的后面，写着要第几级；选高了，列表不能一下子空掉。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3), level=(10, 30, 60)), spot(2, "xysg", 60, (CHILD, 2), level=(10, 30, 60)), spot(3, "xysg", 120, (RABBIT, 4), level=(10, 12, 14)),
                                    replace(spot(5, "xysg", 180, (CHICK, 4), level=(10, 30, 60)), quest=True)), "fls": (spot(4, "fls", 0, (HEN, 5), level=(0, 20, 60)),)}, gates={"xysg": {CHILD: 2}}, level=20)
        panel = self.page()
        panel.add.clicked.emit()
        settle()
        said = lambda: [panel.list.rows.said(one) for one in panel.list.rows.rows]
        self.assertEqual(["水灵仔，约 1 处", "目绒兔，约 1 处", "苗鸡，做完主线才有，约 1 处"], sorted(said()[:3], key=lambda one: "主线" in one))
        self.assertEqual(["水灵偶，要世界等级 2 级", "菜鸡，要去弗利斯城邦打"], said()[3:])
        panel._set(low=3)
        self.assertEqual("目绒兔，约 1 处", said()[0])
        self.assertEqual({"水灵仔，这一级太强，2 级打得过", "水灵偶，这一级太强，2 级打得过", "苗鸡，做完主线才有，这一级太强，2 级打得过"}, set(said()[1:4]))
        self.assertEqual(["菜鸡，要去弗利斯城邦打，选 2 级"], said()[4:])
        self.assertFalse(panel.left_out.isVisible())
        panel.word.setText("水灵偶")
        self.assertFalse(panel.nothing.isVisible())
        panel._pick(panel.list.rows.rows[0])
        self.assertEqual(3, panel.draft.low, "加一种，不替他换等级")

    def test_the_tick_stays_when_the_level_hides_it(self):
        """替他勾的「主线做完了」，不能因为这会儿选的这一级碰不上它就勾掉。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3)), spot(2, "xysg", 60, (RABBIT, 4), level=(60, 60)), replace(spot(3, "xysg", 120, (RABBIT, 4), level=(10, 60)), quest=True)), "fls": ()}, level=20)
        self.site = lambda region, mark: Site(self.land.homes[region])
        self.prefs.data["hunt"] = {"region": "xysg", "wants": [[RABBIT, True]], "done": ["xysg"], "guessed": ["xysg"], "low": 2}
        panel = self.page()
        self.assertTrue(panel.land.sure("xysg"))
        self.assertEqual({}, panel.land.hidden("xysg", 2))
        self.add(panel, "水灵仔")
        self.assertEqual(["xysg"], self.prefs.data["hunt"]["done"])
        panel._drop(panel.draft.wants[0])
        self.assertEqual([], self.prefs.data["hunt"]["done"])

    def test_not_knowing_how_strong_the_team_is_is_said(self):
        panel = self.page()
        self.add(panel, "目绒兔")
        self.assertIn("还不知道你的队伍几级", panel.level.text())
        self.land = replace(land(), level=30)
        self.again(panel)
        self.assertFalse(panel.level.isVisible())

    def test_list(self):
        """这张图上有的在前；另一张图上才有的排后面，写着在哪；加过的那一家子变灰，点了不算。"""
        panel = self.page()
        self.add(panel, "水灵仔")
        panel.add.clicked.emit()
        settle()
        self.assertTrue(panel.finder.isVisible())
        self.assertFalse(panel.add.isVisible())
        said = [panel.list.rows.said(one) for one in panel.list.rows.rows]
        self.assertEqual({"水灵仔，加过了", "水灵偶，加过了", "目绒兔，约 1 处", "苗鸡，约 1 处"}, set(said[:4]))
        self.assertEqual("菜鸡，要去弗利斯城邦打", said[4])
        have = next(one for one in panel.list.rows.rows if one.have)
        panel.list.pressed_row.emit(have)
        self.assertEqual(1, len(panel.rows))
        panel.word.setText("没有这种")
        self.assertEqual("没找到。名字不对，或者这两张图上都没有它。换个名字试试。", panel.nothing.text())
        self.assertTrue(panel.nothing.isVisible())
        panel.word.returnPressed.emit()                                  # 一种都没找到，回车什么都不加
        self.assertEqual(1, len(panel.rows))
        panel.shut.clicked.emit()
        settle()
        self.assertFalse(panel.finder.isVisible())
        self.assertIs(panel.add, panel.window().focusWidget())

    def test_looking_for_one_that_cannot_be_had(self):
        """他在游戏里见过它、也知道它出特殊的。搜不到要说真正的缘故，不能说「没有这种奇波」。"""
        self.land = crowd((0, [RABBIT]), (100, [RABBIT]), level=60)
        self.land.level = 20
        panel = self.page()
        panel.add.clicked.emit()
        for word in ("目绒", "目绒兔"):
            panel.word.setText(word)
            self.assertEqual("目绒兔现在打不了：新芽山谷有 2 处，去不了（等级太高 2 处）。", panel.nothing.text())
        panel.word.setText("")
        self.assertIn("没找到", panel.nothing.text())

    def test_what_only_shows_after_the_main_quest(self):
        """主人 2026-12-29：「反复打奇波那里有少奇波选项」。做完主线才有的照样摆出来，写明白；没列出来的说还有几种。"""
        homes = spot(1, "xysg", 0, (BABY, 3)), replace(spot(3, "xysg", 120, (RABBIT, 4)), quest=True), spot(6, "xysg", 900, (CHICK, 1), kind="首领")
        self.land = World({"xysg": homes, "fls": ()})
        panel = self.page()
        panel.add.clicked.emit()
        settle()
        said = [panel.list.rows.said(one) for one in panel.list.rows.rows]
        self.assertIn("目绒兔，做完主线才有，约 1 处", said)
        self.assertIn("水灵仔，约 1 处", said)
        self.assertNotIn("苗鸡", " ".join(said))
        self.assertTrue(panel.left_out.isVisible())
        self.assertIn("还有 1 种现在打不了", panel.left_out.text())
        panel._pick(next(one for one in panel.list.rows.rows if one.name == "目绒兔"))
        self.ready(panel)
        self.assertEqual("新芽山谷大约有 1 处。", self.notes(panel)[0][1])
        self.assertTrue(panel.told.kills, "选了就去得了，不能说「一种都打不了」")
        self.assertEqual((True, True, "主线「约定的夙愿之星」做完了"), (panel.done.isVisible(), panel.done.isChecked(), panel.done.text()))
        self.assertEqual((["xysg"], True), (self.prefs.data["hunt"]["done"], self.p.order_of(panel.draft, panel.told)["past"]))
        space(panel.done)                                                # 其实没做完
        self.ready(panel)
        self.assertEqual("新芽山谷有 1 处，去不了（要做完主线「约定的夙愿之星」才出现 1 处）。这次不打它。", self.notes(panel)[0][1])
        self.assertTrue(panel.done.isVisible(), "还能勾回来")

    def test_elsewhere_too_but_out_of_reach_there(self):
        """火烈鹰：新芽有五处，不用做主线的那几处落不下去，去得了的只有主线后面那一处。也要摆出来、写明白，选了替他勾上。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3)), spot(2, "xysg", 60, (RABBIT, 4), level=60), replace(spot(3, "xysg", 120, (RABBIT, 4)), quest=True)), "fls": ()})
        self.land.level = 20
        panel = self.page()
        panel.add.clicked.emit()
        settle()
        rabbit = next(one for one in panel.list.rows.rows if one.id == RABBIT)
        self.assertEqual("目绒兔，做完主线才有，约 1 处", panel.list.rows.said(rabbit))
        self.assertFalse(panel.left_out.isVisible(), "已经摆出来了，不能又算成打不了的")
        panel._pick(rabbit)
        self.ready(panel)
        self.assertEqual((["xysg"], ["xysg"], True), (self.prefs.data["hunt"]["done"], self.prefs.data["hunt"]["guessed"], panel.done.isChecked()))
        self.add(panel, "水灵仔")
        self.assertEqual(["xysg"], self.prefs.data["hunt"]["done"], "再加别的，勾还在")
        panel._drop(panel.draft.wants[0])
        self.assertEqual([], self.prefs.data["hunt"]["done"])

    def test_the_tick_waits_for_the_ground(self):
        """昨天选了火烈鹰、替他勾上了。今天一打开就加别的，地形还没看好，看不出它离不开主线后面那一处：勾先留着。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3)), spot(2, "xysg", 60, (RABBIT, 4)), replace(spot(3, "xysg", 120, (RABBIT, 4)), quest=True)), "fls": ()})
        self.prefs.data["hunt"] = {"region": "xysg", "wants": [[RABBIT, True]], "done": ["xysg"], "guessed": ["xysg"]}
        panel = self.page()
        self.assertFalse(panel.land.sure("xysg"))
        self.add(panel, "水灵仔")
        self.assertEqual(["xysg"], self.prefs.data["hunt"]["done"])
        panel._drop(panel.draft.wants[0])
        self.assertEqual([], self.prefs.data["hunt"]["done"])

    def test_the_tick_goes_with_what_brought_it(self):
        """只是点来看看又去掉的，替他勾的跟着勾掉；他自己勾的不动。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3)), replace(spot(3, "xysg", 120, (RABBIT, 4)), quest=True)), "fls": ()})
        panel = self.page()
        self.add(panel, "水灵仔")
        self.add(panel, "目绒兔")
        self.assertEqual((["xysg"], ["xysg"]), (self.prefs.data["hunt"]["done"], self.prefs.data["hunt"]["guessed"]))
        panel._drop(panel.draft.wants[1])
        self.assertEqual(([], []), (self.prefs.data["hunt"]["done"], self.prefs.data["hunt"]["guessed"]))
        self.add(panel, "目绒兔")
        space(panel.done)
        space(panel.done)                                                # 他自己点过了
        panel._drop(panel.draft.wants[1])
        self.assertEqual((["xysg"], []), (self.prefs.data["hunt"]["done"], self.prefs.data["hunt"]["guessed"]))

    def test_chosen_from_the_other_map(self):
        """在弗利斯那一页选新芽主线后面的：列表里先写明，勾的是新芽；换过去几处对得上。"""
        self.land = World({"xysg": (replace(spot(3, "xysg", 120, (RABBIT, 4)), quest=True),), "fls": (spot(4, "fls", 0, (HEN, 5)),)})
        panel = self.page()
        panel._set(region="fls")
        panel.add.clicked.emit()
        settle()
        rabbit = next(one for one in panel.list.rows.rows if one.id == RABBIT)
        self.assertEqual("目绒兔，要去新芽山谷打，做完主线才有", panel.list.rows.said(rabbit))
        panel._pick(rabbit)
        self.ready(panel)
        self.assertEqual(["xysg"], self.prefs.data["hunt"]["done"])
        self.assertIn("新芽山谷有 1 处能去", self.notes(panel)[0][1])
        panel._set(region="xysg")
        self.ready(panel)
        self.assertEqual("新芽山谷大约有 1 处。", self.notes(panel)[0][1])

    def test_the_tick_shows_only_when_it_matters(self):
        """两边都有的：没勾只去不用做主线的那一处，勾了都去。跟主线没关系的不摆这个勾。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3)), spot(3, "xysg", 120, (RABBIT, 4)), replace(spot(4, "xysg", 240, (RABBIT, 4)), quest=True)), "fls": ()})
        panel = self.page()
        self.add(panel, "水灵仔")
        self.assertFalse(panel.done.isVisible())
        self.add(panel, "目绒兔")
        self.assertEqual((True, False), (panel.done.isVisible(), panel.done.isChecked()), "它别处就有，不能替他认")
        self.assertEqual("新芽山谷大约有 1 处。另外 1 处要做完主线「约定的夙愿之星」才出现。", self.notes(panel)[1][1])
        space(panel.done)
        self.ready(panel)
        self.assertEqual("新芽山谷大约有 2 处。", self.notes(panel)[1][1])
        panel.add.clicked.emit()
        settle()
        self.assertEqual({(BABY, 1), (RABBIT, 2)}, {(one.id, one.here) for one in panel.list.rows.rows if one.id in (BABY, RABBIT)})

    def test_too_strong_here_but_not_there(self):
        """这张图上有、可是去不了：列表里写「要去哪张图打」，和加上以后那一行说的对得上。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (RABBIT, 3), level=60),), "fls": (spot(2, "fls", 0, (RABBIT, 3)),)}, level=20)
        panel = self.page()
        panel.add.clicked.emit()
        settle()
        self.assertEqual(["目绒兔，要去弗利斯城邦打"], [panel.list.rows.said(one) for one in panel.list.rows.rows])
        panel.word.returnPressed.emit()
        self.ready(panel)
        self.assertEqual("新芽山谷有 1 处，去不了（等级太高 1 处），弗利斯城邦有 1 处能去。这次不打它。", self.notes(panel)[0][1])

    def test_family_is_not_counted_twice(self):
        """小的单独加过，再加大的：大的就只算它自己。"""
        panel = self.page()
        self.add(panel, "水灵仔")
        space(panel.rows[0].family)
        self.ready(panel)
        self.add(panel, "水灵偶")
        self.assertEqual([[BABY, False], [CHILD, False]], self.prefs.data["hunt"]["wants"])

    def test_ticking_the_family_again_takes_the_others_in(self):
        """先去掉大的那个勾、单独加了小的，再把勾打回来：小的那一行收掉，不然分开写的预计里它算两遍。"""
        panel = self.page()
        self.add(panel, "水灵仔")
        space(panel.rows[0].family)
        self.ready(panel)
        self.add(panel, "水灵偶")
        space(panel.rows[0].family)
        self.ready(panel)
        self.assertEqual([[BABY, True]], self.prefs.data["hunt"]["wants"])
        self.assertEqual([("水灵仔", "连同水灵偶，新芽山谷大约有 2 处。")], self.notes(panel))

    def test_ticking_keeps_the_row(self):
        """勾一下就重造那一行的话，键盘会跳到下一种的勾上，再按一下空格，改到的是另一种。"""
        panel = self.page()
        self.add(panel, "水灵仔")
        self.add(panel, "苗鸡")
        row = panel.rows[0]
        row.family.setFocus()
        space(row.family)
        self.ready(panel)
        self.assertIs(row, panel.rows[0])
        self.assertIs(row.family, panel.window().focusWidget())
        self.assertEqual("新芽山谷大约有 1 处。", row.note.text())
        space(row.family)
        self.ready(panel)
        self.assertEqual("连同水灵偶，新芽山谷大约有 2 处。", row.note.text())

    def test_the_list_keeps_what_the_keyboard_picked(self):
        """外壳每一拍都喂一次。每次都重排的话，方向键刚选中的那一行过一秒就没了，靠后的用键盘永远选不到。"""
        panel = self.page()
        panel.add.clicked.emit()
        settle()
        second = panel.list.rows.rows[1].id
        panel.list.pick(second)
        self.feed(panel, self.last)
        self.assertEqual(1, panel.list.currentIndex().row())
        panel.word.setText("鸡")
        settle()
        self.assertEqual({"苗鸡", "菜鸡"}, {one.name for one in panel.list.rows.rows})

    def test_nothing_flashes_up_on_its_own(self):
        """还没放进来的控件叫它露出来，会先闪一个单独的小窗口。"""
        seen = []
        real = QCheckBox.setVisible

        def spy(box, on):
            if on and box.parent() is None:
                seen.append(box.text())
            real(box, on)
        with patch.object(QCheckBox, "setVisible", spy):
            self.p.WantRow(self.p.Want(BABY), lambda *_a: None, lambda *_a: None).deleteLater()
        self.assertEqual([], seen)

    def test_through_the_night(self):
        panel = self.page()
        self.add(panel, "目绒兔")
        self.last = replace(self.last, now=self.last.now.replace(hour=22))
        for hours, said in (("2", ""), ("8", "中间过了凌晨 4 点也接着打，不停下来问你。有月卡的，那时候会出来领取画面，软件自己关掉再接着打。你把「4 点的月卡画面自动关掉」关了的，要你去点掉它。")):
            panel.hours.set_current(hours)
            self.ready(panel)
            self.assertEqual(said, panel.night.text())

    def test_taking_one_off(self):
        panel = self.page()
        self.add(panel, "水灵仔")
        self.add(panel, "目绒兔")
        row = panel.rows[1]
        self.assertEqual("去掉水灵仔", panel.rows[0].drop.accessibleName())
        panel.rows[0].drop.clicked.emit()
        self.ready(panel)
        self.assertEqual(["目绒兔"], [name for name, _note in self.notes(panel)])
        self.assertIs(row, panel.rows[0], "别的几行不重造，正按着的不会被换掉")
        self.assertIs(panel.add, panel.window().focusWidget())
        panel.add.clicked.emit()                                 # 找奇波的框开着：「再加一种」正藏着，焦点给不了它
        settle()
        panel.rows[0].drop.setFocus()
        panel.rows[0].drop.clicked.emit()
        settle()
        self.assertIs(panel.word, panel.window().focusWidget())

    def test_new_data_is_picked_up(self):
        """装了新的资料包，不用重开软件。"""
        self.land, self.prefs = World(), Prefs(hunt={"wants": [[RABBIT, True]]})
        panel = self.page()
        self.assertEqual((False, "这台电脑上没有奇波住在哪的资料，暂时不能打。"), (panel.go.isEnabled(), panel.why.text()))
        self.assertEqual([("目绒兔", "")], self.notes(panel), "没有资料的时候不知道有没有，什么都不说")
        self.assertFalse(panel.add.isEnabled())
        self.land, self.stamp = land(), ("乙",)
        self.feed(panel, self.last)
        self.ready(panel)
        self.assertTrue(panel.add.isEnabled())
        self.assertEqual([("目绒兔", "新芽山谷大约有 1 处。")], self.notes(panel))

    def test_not_worked_out_yet_cannot_start(self):
        """单子刚改过、还没算完：去不去得了还不知道，点了也不算，不然白开一次游戏。算完就好，中间不闪。"""
        panel = self.page()
        self.add(panel, "目绒兔")
        self.assertTrue(panel.go.isEnabled())
        with patch.object(panel, "_reckon"):
            panel._wants((*panel.draft.wants, self.p.Want(CHICK)))
            before = panel.go.isEnabled(), panel.why.text()
            self.asked.clear()
            panel.go.clicked.emit()
            settle()
        self.assertEqual((True, []), (before[0], self.did()))
        panel._reckon()
        self.ready(panel)
        panel.go.clicked.emit()
        settle()
        self.assertEqual(["start_hunt"], [do for do, _arg in self.did()])

    def test_swept_in_the_meantime(self):
        """这一页摊着的时候图扫完了，平均多久跟着重算。"""
        self.land = crowd(*((i * 60, [RABBIT] * 3) for i in range(8)), rate=.01)
        panel = self.page()
        self.last = facts(done_today=frozenset())
        self.ready(panel)
        self.add(panel, "目绒兔")
        before = panel.told.mean
        self.last = facts(done_today=BOTH)
        self.feed(panel, self.last)
        self.ready(panel)
        self.assertNotEqual(before, panel.told.mean)

    def test_failing_to_read_is_said(self):
        def broken():
            raise OSError("读不了")
        with patch.object(self.p, "survey", broken), self.assertLogs("src.ui.panels.p_box", "ERROR"):
            panel = self.page()
        self.assertIn("没有奇波住在哪的资料", panel.why.text())


class Going(Page):
    """开始。该问的在这里问完，人走开了，软件不会在游戏里干等。"""

    def ordered(self, **more):
        panel = self.page(**more)
        self.add(panel, "目绒兔")
        self.asked.clear()
        return panel

    def press(self, button):
        button.clicked.emit()
        settle()

    def test_after_pick_reaches_prefs_reopened_panel_and_task(self):
        panel = self.ordered()
        for choice in ("stop", "continue"):
            with self.subTest(choice=choice):
                panel.after.set_current(choice)
                self.ready(panel)
                self.assertEqual(choice, panel.draft.after)
                self.assertEqual(choice, self.prefs.data["hunt"]["then"])
                self.assertEqual(choice, self.p.order_of(panel.draft, panel.told)["after"])
                panel = self.page()
                self.assertEqual(choice, panel.after.current_key())
                self.press(panel.go)
                self.assertEqual(choice, self.did()[-1][1]["after"])

    def test_manual_capture_note_does_not_promise_card_use(self):
        panel = self.ordered()
        self.assertTrue(panel.catch_row.isHidden())
        self.assertIn("手动", self.p.t("hunt.raise_note"))
        self.assertNotIn("软件自己抓", self.p.t("hunt.raise_note"))

    def test_straight_on(self):
        panel = self.ordered()
        self.press(panel.go)
        self.assertEqual([("start_hunt", dict(kinds=[(RABBIT, True)], region="xysg", hours=2., after="continue", low=1, tiers=True, who=0, raise_first=True, dress=True, squads=True, past=False, most=24, anyway=True))], self.did())
        panel.refuse("单子上哪里不对。")
        self.assertEqual(("单子上哪里不对。", "bad"), (panel.why.text(), panel.why.property("ink")))
        panel.hours.set_current("4")
        self.assertNotIn("不对", panel.why.text(), "改过单子，刚才那句就不算数了")

    def test_first_time_needs_a_nod(self):
        """第一次：把它要做什么说清楚，点了同意才去。按回车不会误点，先落在「算了」上。"""
        from src.tasks.hunt_hands import FIRST
        self.given = False
        panel = self.ordered()
        panel._set(dress=False)                                                  # 换编队那一句另外问，见下一条
        with patch.object(self.p.consent, "agree", return_value=True) as agree:
            self.press(panel.go)
            self.assertEqual((FIRST, "知道了，开始打"), (panel.question.text.text(), panel.question.yes.text()))
            self.assertIs(panel.question.no, panel.window().focusWidget())
            self.assertFalse(panel.go.isVisible(), "问的时候大按钮让开，不然点哪个说不清")
            self.press(panel.question.no)
            self.assertEqual(([], True, panel.go), (self.did(), panel.go.isVisible(), panel.window().focusWidget()))
            self.press(panel.go)
            self.press(panel.question.yes)
            agree.assert_called_once_with(*self.a.HUNTING)
            self.assertEqual(["start_hunt"], [do for do, _arg in self.did()])
        self.asked.clear()
        with patch.object(self.p.consent, "agree", return_value=False):          # 没存下来就不能当成同意过
            self.press(panel.go)
            self.press(panel.question.yes)
        self.assertEqual([], self.did())
        self.assertIn("没存下来", panel.why.text())
        with patch.object(self.p.consent, "agree", return_value=True):
            self.press(panel.go)
            self.press(panel.question.yes)
        self.assertEqual(["start_hunt"], [do for do, _arg in self.did()])
        self.assertNotIn("没存下来", panel.why.text(), "这回成了，那句红字不能一直挂着")

    def test_dressing_is_asked_about_on_its_own(self):
        """换编队另外问一句，只问一回。不让换的照样开始，开关替他关上；点了「谁在场谁打」、自己关了的不问。"""
        given = {self.a.HUNTING}
        self.enterContext(patch.object(self.p.consent, "given", lambda *who: who in given))
        self.enterContext(patch.object(self.p.consent, "agree", lambda *who: given.add(who) or True))
        panel = self.ordered()
        self.assertTrue(panel.dress_row.isVisibleTo(panel))
        panel._set(squads=False)                                                 # 挑队那一句另外问，见下面
        self.press(panel.go)
        for word in ("星云伊欧", "换回去", "不卸装备"):
            self.assertIn(word, panel.question.text.text())
        self.assertEqual([], self.did())
        self.press(panel.question.no)
        self.assertEqual([("start_hunt", False)], [(do, order["dress"]) for do, order in self.did()])
        self.assertEqual((False, {self.a.HUNTING}), (self.prefs.data["hunt"]["dress"], given))
        self.asked.clear()
        self.press(panel.go)                                                     # 关着的：不问，直接去
        self.assertEqual([("start_hunt", False)], [(do, order["dress"]) for do, order in self.did()])
        self.asked.clear()
        panel._set(dress=True, who=-1)
        self.assertFalse(panel.dress_row.isVisibleTo(panel))
        self.press(panel.go)
        self.assertEqual(["start_hunt"], [do for do, _arg in self.did()])
        self.asked.clear()
        panel._set(who=0)
        self.press(panel.go)
        self.press(panel.question.yes)
        self.assertEqual([("start_hunt", True)], [(do, order["dress"]) for do, order in self.did()])
        self.assertIn(self.a.DRESSING, given)
        self.asked.clear()
        self.press(panel.go)
        self.assertEqual(["start_hunt"], [do for do, _arg in self.did()])

    def test_switching_it_on_again_starts_afresh(self):
        """上回换不回去、一直拦着的那份账：他把开关关掉再打开，就从头来。关掉的时候不动它。"""
        panel = self.ordered()
        with patch.object(self.p.outfit, "forget") as forget:
            panel._set_dress(False)
            forget.assert_not_called()
            panel._set_dress(True)
            forget.assert_called_once_with()
        self.assertTrue(self.prefs.data["hunt"]["dress"])

    def test_abroad_dressing_is_not_offered(self):
        """外服那几页的字没核对过：没有这一行，也不问。"""
        from src.kibo import servers
        panel = self.ordered()
        self.assertTrue(panel._can_dress())
        with patch.object(self.p, "lang_of", return_value=next(iter(servers.NAMES))):
            self.assertFalse(panel._can_dress())

    def test_the_very_first_run_asks_both(self):
        """头一回：先问打不打，再问换不换编队，两句都答了才走。"""
        given = set()
        self.enterContext(patch.object(self.p.consent, "given", lambda *who: who in given))
        self.enterContext(patch.object(self.p.consent, "agree", lambda *who: given.add(who) or True))
        panel = self.ordered()
        self.press(panel.go)
        self.press(panel.question.yes)
        self.assertEqual(([], {self.a.HUNTING}), (self.did(), given))
        self.assertEqual("好，帮我换", panel.question.yes.text())
        self.press(panel.question.yes)
        self.assertEqual(([], {self.a.HUNTING, self.a.DRESSING}), (self.did(), given))
        self.assertEqual("好，帮我挑", panel.question.yes.text())
        self.press(panel.question.yes)
        self.assertEqual((["start_hunt"], {self.a.HUNTING, self.a.DRESSING, self.a.PICKING_SQUAD}), ([do for do, _arg in self.did()], given))

    def test_another_squad_is_asked_about_on_its_own(self):
        """以前只问过换编队，那一句还答应过「不碰别的队」：换到他编好的另一队又单独问一回。不让换的照样打，记住，不再问。"""
        given = {self.a.HUNTING, self.a.DRESSING}
        self.enterContext(patch.object(self.p.consent, "given", lambda *who: who in given))
        self.enterContext(patch.object(self.p.consent, "agree", lambda *who: given.add(who) or True))
        panel = self.ordered()
        self.press(panel.go)
        self.assertIn("只是换用哪一队", panel.question.text.text())
        self.assertEqual([], self.did())
        self.press(panel.question.no)
        self.assertEqual([("start_hunt", True, False)], [(do, order["dress"], order["squads"]) for do, order in self.did()])
        self.asked.clear()
        self.press(panel.go)
        self.assertEqual([("start_hunt", True, False)], [(do, order["dress"], order["squads"]) for do, order in self.did()])
        self.asked.clear()
        self.assertTrue(panel.squads_row.isVisibleTo(panel))
        panel._set(squads=True, who=2)                                          # 点名几号位的，说的是现在这一队：不挑，也不问
        self.assertFalse(panel.squads_row.isVisibleTo(panel))
        self.press(panel.go)
        self.assertEqual(["start_hunt"], [do for do, _order in self.did()])
        panel._set(who=0, dress=False)
        self.assertFalse(panel.squads_row.isVisibleTo(panel), "编队都不换，也就不挑队")

    def test_the_first_to_try_it_on_another_server_is_asked(self):
        """外服还没人试过的：先问这一句，再问第一次用的那一句。哪一句没点头都不开始。"""
        from src.kibo import game_version
        given = set()
        self.enterContext(patch.object(game_version, "server", return_value="ja"))
        self.enterContext(patch.object(self.p.consent, "given", lambda *who: who in given))
        self.enterContext(patch.object(self.p.consent, "agree", lambda *who: given.add(who) or True))
        panel = self.ordered()
        panel._set(dress=False)
        self.press(panel.go)
        for word in ("日服反复打奇波还没有人试过", "只打 1 圈", "只有游戏画面是简体中文的才打"):
            self.assertIn(word, panel.question.text.text())
        self.press(panel.question.no)
        self.assertEqual(([], set()), (self.did(), given))
        self.press(panel.go)
        self.press(panel.question.yes)
        self.assertEqual(([], {("new_server", "ja:hunt")}), (self.did(), given))
        self.assertEqual("知道了，开始打", panel.question.yes.text())
        self.press(panel.question.yes)
        self.assertEqual(["start_hunt"], [do for do, _arg in self.did()])

    def test_after_the_first_try_it_asks_how_it_went(self):
        """外服先试过一回：点开始先问做对了没有。先不说的什么都不做，下回再问；存不下来的说一声；做对了的接着开始；没做对的关上，写着等软件更新。"""
        import tempfile
        from pathlib import Path
        from src.kibo import game_version, hunt_loop, server_trial
        from src.tasks import hunt_hands
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(server_trial, "STORE", folder / "trial.json"))
        self.enterContext(patch.object(hunt_hands, "STATE", folder / "hunt_state.json"))
        self.enterContext(patch.object(game_version, "server", return_value="zh-TW"))
        tried = lambda whole=True: server_trial._write("zh-TW:hunt", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": None, "whole": whole})
        tried(False)
        half = self.ordered(server="繁中服")
        self.press(half.go)
        self.press(half.question.yes)
        self.assertEqual(([], 1, "上回没打完，再试一圈。再点一次就开始。"), (self.did(), server_trial.left("zh-TW", "hunt"), half.why.text()))
        tried()
        panel = self.ordered(server="繁中服")
        self.press(panel.go)
        for word in ("繁中服先试过一回反复打奇波了", "世界等级换回来没有"):
            self.assertIn(word, panel.question.text.text())
        self.assertEqual(["先不说", "没做对", "做对了"], [button.text() for button in (panel.question.no, panel.question.other, panel.question.yes)])
        self.press(panel.question.no)
        self.assertEqual(([], True, True), (self.did(), server_trial.pending("zh-TW", "hunt"), panel.question.isHidden()))
        self.press(panel.go)
        with patch.object(server_trial, "_write", side_effect=OSError("满了")):
            self.press(panel.question.yes)
        self.assertEqual([], self.did())
        self.assertIn("没存下来", panel.why.text())
        self.press(panel.go)
        self.press(panel.question.yes)
        self.assertEqual((["start_hunt"], None), ([do for do, _arg in self.did()], server_trial.left("zh-TW", "hunt")))
        tried()
        self.asked.clear()
        self.press(panel.go)
        self.press(panel.question.other)
        self.assertEqual(([], True), (self.did(), server_trial.wrong("zh-TW", "hunt")))
        self.assertIn("还不能打", panel.go.text())
        from src.ui import actions
        with patch.object(actions, "owed_level", return_value="软件换过世界等级，还没换回去。"):
            panel._barred = panel._trouble()
            panel.sync()
            self.assertIn("还不能打", panel.go.text(), "多写一句原来是哪一档，按钮上的话不能变回「开始打」")
        self.ready(panel)
        shut = "你说过繁中服上回没做对，这一样先关着，等软件更新了再试。"
        self.assertEqual((False, shut), (panel.go.isEnabled(), panel.why.text()))
        hunt_loop.Store(hunt_hands.STATE).save({"schema": hunt_loop.SCHEMA, "ledger": {"restore": {"xysg": {"original": 5, "ours": [1]}}}})
        self.ready(panel)
        self.assertTrue(panel.why.text().startswith(shut))
        self.assertIn("新芽山谷原来是「灵之星流」", panel.why.text(), "关着以后软件不会再替他换回去，写明原来是哪一档")

    def test_maps_not_swept_today(self):
        """今天还没扫过图：先说凌晨那一批划算得多，再让他选。"""
        panel = self.ordered()
        self.last = facts(done_today=frozenset({"xysg"}))
        self.ready(panel)
        self.assertIn("大约是平时的 5 倍", panel.sweep.text())
        self.press(panel.go)
        self.assertIn("今天弗利斯城邦还没从头扫过", panel.question.text.text(), "新芽山谷今天扫过了")
        self.press(panel.question.no)
        self.assertEqual([("see_block", "start")], self.did(), "带去选图，不替他开始")
        self.asked.clear()
        self.press(panel.go)
        self.press(panel.question.yes)
        self.assertEqual(["start_hunt"], [do for do, _arg in self.did()])
        self.last = facts(done_today=frozenset())
        self.ready(panel)
        self.assertIn("今天两张图都还没从头扫过", panel.sweep.text())
        self.press(panel.go)
        self.assertTrue(panel.question.isVisible())
        self.last = facts(done_today=BOTH)                                # 问着没答，他自己去把两张图都跑完了
        self.ready(panel)
        self.assertEqual((False, True), (panel.question.isVisible(), panel.go.isVisible()), "明明刚跑完，不能还劝他先去跑图")

    def find(self, id, region="xysg", wrong=""):
        return types.SimpleNamespace(id=id, region=region, wrong=wrong)

    def test_some_found_today_and_maybe_not_caught(self):
        """今天标出过特殊奇波：世界等级一调，没抓的会不会不见，没人试过。流程也会问，可那时候人可能走开了。"""
        panel = self.ordered()
        self.more = dict(today=(self.find("a"), self.find("b", "fls"), self.find("c", wrong="you")))
        self.ready(panel)
        self.press(panel.go)
        self.assertIn("今天新芽山谷标出过 1 只特殊奇波", panel.question.text.text())
        self.press(panel.question.no)
        self.assertEqual([("see_found", None)], self.did())
        self.asked.clear()
        self.press(panel.go)
        self.press(panel.question.yes)
        self.press(panel.go)
        self.assertFalse(panel.question.isVisible(), "答过一次，同样这几只不再问")
        self.assertEqual(["start_hunt"] * 2, [do for do, _arg in self.did()])
        self.asked.clear()
        self.more = dict(today=(self.find("a"), self.find("b")))
        self.ready(panel)
        self.press(panel.go)
        self.assertIn("标出过 2 只", panel.question.text.text())
        self.more = dict(today=(self.find("a"), self.find("b"), self.find("c")))          # 没答，先去跑了一趟图，又标出来一只
        self.ready(panel)
        self.press(panel.question.yes)
        self.assertEqual([], self.did(), "问的时候还没有那一只")
        self.assertIn("标出过 3 只", panel.question.text.text())
        self.last = facts(done_today=BOTH, where="desk", link="none", located=False)      # 又换成了用自己的桌面，游戏没开着
        self.ready(panel)
        self.press(panel.question.yes)
        self.assertEqual([], self.did())
        self.assertIn("先自己打开游戏", panel.why.text())
        self.last = facts(done_today=BOTH)
        self.asked.clear()
        self.more = dict(today=(self.find("a"), self.find("d")))
        self.ready(panel)
        self.press(panel.go)
        self.assertTrue(panel.question.isVisible(), "又标出来一只新的")
        self.press(panel.question.no)
        self.asked.clear()
        space(panel.tiers)                                  # 不动世界等级，就没有这回事
        self.ready(panel)
        self.press(panel.go)
        self.assertEqual(["start_hunt"], [do for do, _arg in self.did()])

    def test_what_to_mind_on_my_own_desktop(self):
        """用自己的桌面：第一次用的那段话后面多说几句；以前点过同意的看不到那一段，所以按钮下面那一句必须写全。"""
        from src.tasks.hunt_hands import FIRST
        panel = self.ordered()
        self.assertNotIn("别碰鼠标键盘", panel.why.text())
        self.last = facts(done_today=BOTH, where="desk")
        self.ready(panel)
        must = "别碰鼠标键盘", "3 分钟", "F9", "头几次请在旁边看着"
        for words_ in ("先数 5 秒", "停手等你", *must):
            self.assertIn(words_, panel.why.text())
        self.assertNotIn("会自己打开游戏", panel.why.text())
        self.given = False
        self.press(panel.go)
        asked = panel.question.text.text()
        self.assertTrue(asked.startswith(FIRST))
        for words_ in ("自己打开游戏", "挨打", "小窗", *must):
            self.assertIn(words_, asked[len(FIRST):])
        self.press(panel.question.no)
        self.last = facts(done_today=BOTH, where="desk", hotkey="", hotkey_ok=False)
        self.ready(panel)
        self.assertIn("停止键", panel.why.text())

    def test_the_month_card_on_my_own_desktop(self):
        """过了凌晨 4 点那句：用自己的桌面，月卡画面还没试过能不能自己关掉，先说清楚。"""
        from datetime import datetime
        late = datetime(2026, 12, 22, 3, tzinfo=facts().now.tzinfo)
        panel = self.ordered()
        for where, there in (("back", False), ("desk", True)):
            self.last = replace(facts(done_today=BOTH, where=where), now=late)
            self.ready(panel)
            self.assertIn("凌晨 4 点", panel.night.text())
            self.assertEqual(there, "还没试过" in panel.night.text(), where)

    def test_double_click_cannot_agree_to_the_next_question(self):
        """两句接着问，「好」在同一个地方。双击第一句，第二下不能把没看过的那段说明也点过去。"""
        self.given = False
        panel = self.ordered()
        self.last = facts(done_today=frozenset())
        self.ready(panel)
        self.press(panel.go)
        with patch.object(self.p.consent, "agree") as agree:
            clock = [time.monotonic()]
            with patch.object(self.a, "FLIP_S", .8), patch.object(self.a, "_now", lambda: clock[0]):
                clock[0] += 5
                panel.question.yes.clicked.emit()                        # 不扫了，直接打
                panel.question.yes.clicked.emit()                        # 双击的第二下
                settle()
                agree.assert_not_called()
                self.assertTrue(panel.question.isVisible())
                clock[0] += 1
                panel.question.yes.clicked.emit()
                agree.assert_called_once()

    def test_risk_is_ticked_right_here(self):
        """没勾过封号风险：在这里看清、在这里勾。带去首页的话，勾完那里只有「开始跑图」，单子没人接着。"""
        panel = self.ordered()
        self.last = facts(done_today=BOTH, risk=False)
        self.ready(panel)
        self.assertEqual((False, "先看清上面的风险，打个勾"), (panel.go.isEnabled(), panel.why.text()))
        self.assertTrue(panel.danger.isVisible() and panel.agree.isVisible())
        self.assertIn("封你的号", panel.danger.text())
        self.assertFalse(panel.agree.isChecked())
        self.press(panel.go)
        self.assertEqual([], self.did())
        space(panel.agree)
        self.assertEqual([("set_risk", True)], self.did())
        self.last = facts(done_today=BOTH)
        self.ready(panel)
        self.assertEqual((True, False, False), (panel.go.isEnabled(), panel.danger.isVisible(), panel.agree.isVisible()))

    def test_changing_the_order_while_asked(self):
        """正问着又去改单子：那一句收掉，也不当成他点了「先去跑图」。"""
        panel = self.ordered()
        self.last = facts(done_today=frozenset())
        self.ready(panel)
        self.press(panel.go)
        panel.hours.set_current("8")
        settle()
        self.assertEqual((True, True, []), (panel.question.isHidden(), panel.go.isVisible(), self.did()))

    def test_changing_the_level_while_asked(self):
        """正问着又去换世界等级：那一句收掉；几处能去还没重算出来以前，点了也不算。"""
        panel = self.ordered()
        self.last = facts(done_today=frozenset())
        self.ready(panel)
        self.press(panel.go)
        self.assertTrue(panel.question.isVisible())
        with patch.object(panel, "_reckon"):
            panel.low.activated.emit(1)
            settle()
            self.assertEqual((True, True, []), (panel.question.isHidden(), panel.go.isVisible(), self.did()))
            self.press(panel.go)
            self.assertTrue(panel.question.isHidden())
        panel._reckon()
        self.ready(panel)
        self.press(panel.go)
        self.press(panel.question.yes)
        self.assertEqual([("start_hunt", 2)], [(do, order["low"]) for do, order in self.did()])

    def test_why_it_cannot_start(self):
        from src.ui.ui_state import Chore
        panel = self.ordered()
        for more, why, back in ((dict(where="desk", link="none", located=False), "先自己打开游戏，走到能走动的画面，再点开始。", False),
                                (dict(where=None), "还没选在哪里跑。先回首页选一个，两种都能打。", True),
                                (dict(phase="run"), "软件正忙着，停下来以后才能开始。", False),
                                (dict(chore=Chore(1, "看一遍家园")), "软件正忙着，停下来以后才能开始。", False)):
            with self.subTest(why):
                self.last = facts(done_today=BOTH, **more)
                self.ready(panel)
                self.assertEqual((False, why, back), (panel.go.isEnabled(), panel.why.text(), panel.back.isVisible()))
                self.press(panel.go)
                self.assertEqual([], self.did())
        self.last = facts(done_today=BOTH, where="desk", link="none", located=False)
        self.ready(panel)
        panel.refuse("先自己打开游戏，走到能走动的画面，再点开始。")          # 从首页「再打一次」被拦下、带到这里来的
        self.last = facts(done_today=BOTH, where="desk")
        self.ready(panel)
        self.assertNotIn("先自己打开游戏", panel.why.text(), "已经开好了，那句就不该还在")
        self.assertTrue(panel.go.isEnabled())
        self.last = facts(done_today=BOTH, chore=Chore(1, "看一遍家园", ok=True, text="看完了。"))
        self.ready(panel)
        self.assertTrue(panel.go.isEnabled(), "看完了的不算")
        self.last = facts(done_today=BOTH)
        for bad, why in (("none", "这台电脑上没有新芽山谷的地形，软件不敢落到它们旁边，暂时不能打。"),):
            self.bad = {"xysg": bad}
            self.ready(panel)
            self.assertEqual((False, why), (panel.go.isEnabled(), panel.why.text()))
        with patch.object(self.p.data_pack, "why", lambda: "游戏数据没装上：硬盘满了。"):
            self.bad = {"xysg": "none"}
            self.ready(panel)
            self.assertEqual("游戏数据没装上：硬盘满了。", panel.why.text(), "没装成的，说真正的缘故")
        self.bad = {"fls": "none"}
        self.ready(panel)
        self.assertTrue(panel.go.isEnabled())

    def test_the_keyboard_stays_in_here(self):
        """单子和跑起来那一块互相换的时候，手上的按钮收起来了，焦点会自己跳到这一块外面，再按一下回车就误触。"""
        panel = self.ordered()
        inside = lambda: panel.isAncestorOf(QApplication.focusWidget() or panel.window())
        panel.go.setFocus()
        self.last = hunting()
        self.feed(panel, self.last)
        self.assertIs(panel.now.go, panel.window().focusWidget())
        self.last = over("done", flown="hunt", hunt=replace(HUNT, tier=""), told="好了。", carry=None, done_today=BOTH)
        self.feed(panel, self.last)
        self.assertTrue(inside())
        self.last = facts(done_today=frozenset())
        self.ready(panel)
        self.press(panel.go)
        self.press(panel.question.yes)                                    # 没开始成（别的程序占着），单子还露着
        self.assertIs(panel.go, panel.window().focusWidget())
        self.press(panel.go)
        with patch.object(panel, "ask", lambda _press: (setattr(self, "last", hunting()), self.feed(panel, self.last))):      # 这回开始成了
            self.press(panel.question.yes)
        self.assertIs(panel.now.go, panel.window().focusWidget())

    def test_which_ground_is_good(self):
        """只看文件名。没有地形的才拦；游戏更新过、地形还是上一版的照样能打。"""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.kibo import game_version
        self.doCleanups()                                                # 前面换成假的那几样放回来
        with TemporaryDirectory() as folder, patch.object(self.p.game_data, "ROOT", Path(folder)):
            for name in ("7/xysg-ground.npy", "9/xysg-ground.npy", "7/fls-ground.npy", "草稿/fls-ground.npy"):
                (Path(folder) / name).parent.mkdir(exist_ok=True)
                (Path(folder) / name).touch()
            for seen, bad in ((None, {}), (9, {}), (7, {}), (11, {})):       # 游戏更新了也不拦（主人 2026-12-24）
                with self.subTest(seen=seen), patch.object(game_version, "last_seen", lambda *_a: seen):
                    self.assertEqual(bad, self.p.grounds())
            (Path(folder) / "7/fls-ground.npy").unlink()
            with patch.object(game_version, "last_seen", lambda *_a: 9):
                self.assertEqual({"fls": "none"}, self.p.grounds())

    def test_does_not_promise_a_look_that_never_comes(self):
        """关了「开跑前核对游戏设置」的，任务开跑前不会再看，按钮上就别写。"""
        from src.ui.panels import p_auto
        with patch.object(self.p, "unfit", lambda *_: ("键不对", True)):
            for off, said in ((False, "改好了，开始前再看一遍"), (True, "改好了")):
                with self.subTest(off=off), patch.object(p_auto, "plan", lambda: types.SimpleNamespace(get=lambda key: not off if key == p_auto.CHECK else None)):
                    panel = self.page()
                    self.add(panel, "目绒兔")
                    self.assertEqual((True, said), (panel.fixed.isVisible(), panel.fixed.text()))

    def test_catching_is_not_ready(self):
        """还没做好的不摆出来，免得点不动又看不懂。"""
        panel = self.page()
        self.assertEqual((True, False), (panel.call.radio.isChecked(), panel.catch.isEnabled()))
        self.assertTrue(panel.catch_row.isHidden())


class Digging(Page):
    """看地形：放在后台，看好以前照资料说「大约」，看好了换成和开跑时一样的几处。"""

    def setUp(self):
        super().setUp()
        self.asked, self.gate, self.caves = [], threading.Event(), ()
        self.addCleanup(self.gate.set)
        self.gate.set()

        def site(region, mark):
            self.asked.append((region, threading.current_thread() is threading.main_thread()))
            self.gate.wait(10)
            return Site(self.land.homes[region], self.caves)
        self.site = site

    def test_about_until_the_ground_has_been_read(self):
        self.land, self.caves, self.waits = crowd(*((x, [RABBIT]) for x in (0, 200, 400))), (200., 400.), False
        self.gate.clear()
        panel = self.page()
        self.add(panel, "目绒兔")
        self.assertEqual([("目绒兔", "新芽山谷大约有 3 处。")], self.notes(panel))
        self.assertTrue(panel.go.isEnabled(), "没看完也能开始打，不用等它")
        panel.add.clicked.emit()
        settle()
        self.assertIn("加过了", panel.list.rows.said(panel.list.rows.rows[0]))
        panel.shut.clicked.emit()
        self.gate.set()
        self.waits = True
        self.ready(panel)
        self.assertEqual([("目绒兔", "新芽山谷有 1 处。另外 2 处在洞里，头顶盖着，骑着坐骑落不下去。")], self.notes(panel))
        self.assertIn("一圈 1 处", panel.all.text())
        self.assertEqual([("xysg", False)], self.asked, "不在界面线程里看")

    def test_the_list_too(self):
        self.land, self.caves = crowd((0, [RABBIT]), (200, [RABBIT]), (400, [CHICK])), (200., 400.)
        panel = self.page()
        panel.add.clicked.emit()
        settle()
        self.assertEqual(["目绒兔，1 处"], [panel.list.rows.said(one) for one in panel.list.rows.rows], "全在洞里的不摆出来")
        panel.word.setText("苗鸡")
        self.assertIn("在洞里 1 处", panel.nothing.text())

    def test_all_of_them_are_in_caves(self):
        self.land, self.caves = crowd((0, [RABBIT]), (200, [RABBIT])), (0., 200.)
        self.prefs.data["hunt"] = {"wants": [[RABBIT, True]]}
        panel = self.page()
        self.assertIn("新芽山谷有 2 处，去不了（在洞里 2 处）", self.notes(panel)[0][1])
        self.assertFalse(panel.go.isEnabled())

    def test_each_map_is_read_once(self):
        panel = self.page()
        for region in ("fls", "xysg", "fls"):
            panel.region.set_current(region)
            self.ready(panel)
        self.assertEqual(["xysg", "fls"], [region for region, _ in self.asked])
        self.add(panel, "菜鸡")
        self.assertEqual([("菜鸡", "弗利斯城邦有 2 处。")], self.notes(panel))

    def test_no_ground_on_this_computer(self):
        """看不成的照旧说「大约」，不一遍遍地试；没有地形文件的，看都不看。"""
        def broken(region, mark):
            self.asked.append(region)
            raise OSError("读不了")
        self.site = broken
        logging.disable(logging.NOTSET)                                     # 离屏环境平时不让写日志
        self.addCleanup(logging.disable, logging.WARNING)
        with self.assertLogs("src.ui.panels.p_hunt", "WARNING"):
            panel = self.page()
            self.ready(panel)
        self.add(panel, "目绒兔")
        self.ready(panel)
        self.assertEqual((["xysg"], [("目绒兔", "新芽山谷大约有 1 处。")]), (self.asked, self.notes(panel)))
        self.asked, self.bad = [], {"xysg": "none"}
        self.page()
        self.assertEqual([], self.asked)

    def test_leaving_while_it_is_being_read(self):
        """看到一半换了图、资料换了、这一页关了：都不能崩。换了图的，看好的那张记着；资料换过的不要了，照新的再看。"""
        self.gate.clear()
        self.waits = False
        panel = self.page()
        panel.region.set_current("fls")
        self.ready(panel)
        self.gate.set()
        self.waits = True
        self.ready(panel)
        self.ready(panel)
        self.assertEqual((["xysg", "fls"], True, True), ([region for region, _ in self.asked], panel.land.sure("xysg"), panel.land.sure("fls")))
        self.gate.clear()
        self.asked, self.stamp, self.waits = [], ("乙",), False
        for _ in range(3):
            self.ready(panel)
        self.assertEqual(["fls"], [region for region, _ in self.asked])
        self.stamp = ("丙",)
        for _ in range(3):
            self.ready(panel)
        self.gate.set()
        self.waits = True
        for _ in range(3):
            self.ready(panel)
        self.assertEqual((["fls", "fls"], True), ([region for region, _ in self.asked], panel.land.sure("fls")))
        self.gate.clear()
        self.waits = False
        gone = self.page()
        self.assertTrue(gone.digging.busy)
        gone.hide()
        gone.setParent(None)
        gone.deleteLater()
        env.pump(.05)
        self.gate.set()
        env.pump(.2)

    def test_not_while_the_software_is_running_something(self):
        panel = self.page(phase="run", maps=("xysg",), seg=2, total=3, pct=43)
        self.assertEqual([], self.asked)
        self.last = facts(done_today=BOTH)
        self.ready(panel)
        self.assertEqual(["xysg"], [region for region, _ in self.asked])


class Under(Page):
    """跑起来以后，和跑完。"""

    def test_says_what_the_front_page_says(self):
        panel = self.page()
        self.add(panel, "目绒兔")
        self.last = hunting(phase="ask", ask=SWEEP)
        self.feed(panel, self.last)
        self.assertEqual((True, False), (panel.now.isVisible(), panel.form.isVisible()))
        self.assertIn(SWEEP[1], words(panel))
        self.assertFalse(panel.now.pill.isVisible(), "标题旁边已经挂着「会动鼠标键盘」")
        panel.now.option_buttons[1].clicked.emit()
        panel.now.go.clicked.emit()
        self.assertEqual([("answer_hunt", ("sweep", "不扫了，直接刷")), ("stop_all", None)], self.did())

    def test_narrow_still_shows_what_to_choose(self):
        """这一块窄的时候，里面那份不能缩成小条：缩了的话，问什么、能选什么都没有，「放大」也不管用。"""
        for width, height in ((452, 460), (420, 420)):
            with self.subTest(size=(width, height)):
                panel = self.page(width, height)
                self.last = hunting(phase="ask", ask=SWEEP)
                self.feed(panel, self.last)
                self.assertFalse(panel.now.tiny)
                self.assertTrue(all(button.isVisible() for button in panel.now.option_buttons[:2]))
                self.assertEqual("stop_all", panel.now.go.press.do)

    def test_each_kind_apart_while_it_goes_on(self):
        """不止一种的，跑起来以后也一种一种分开写。停下来问、要人帮忙的时候不写：地方留给问的话和能选的，总结里也已经分开说过了。"""
        panel = self.page()
        each = "目绒兔：打了 12 只，出了 0 只。", "苗鸡一系：打了约 8 只，出了 1 只。"
        help = over("help:dropped", flown="hunt", hunt=replace(HUNT, each=each), told="掉线了。", carry=None)
        for now, rows in ((hunting(each=each), each), (hunting(each=()), ()), (hunting(each=each, phase="ask", ask=SWEEP), ()), (help, ()), (hunting(each=each), each)):
            self.last = now
            self.feed(panel, self.last)
            self.assertEqual((bool(rows), "\n".join(rows)), (panel.parts.isVisible(), panel.parts.text()))
        self.last = hunting(each=each, lap="一圈 13 处 29 只，上一圈实测 9 分 21 秒，在 10 分钟以内")
        self.feed(panel, self.last)
        self.assertEqual(["一圈 13 处 29 只，上一圈实测 9 分 21 秒，在 10 分钟以内。", *each], panel.parts.text().splitlines(), "先说一圈多久，再一种一种分开")

    def test_another_run_is_not_ours(self):
        panel = self.page()
        self.last = running()
        self.feed(panel, self.last)
        self.assertTrue(panel.form.isVisible())

    def test_over(self):
        told = "到了你设的时长。这次刷了 2 小时，打了 312 只，抓到 0 只特殊奇波。"
        panel = self.page()
        self.add(panel, "目绒兔")
        self.last = over("done", flown="hunt", hunt=replace(HUNT, tier=""), told=told, carry=None, done_today=BOTH)
        self.feed(panel, self.last)
        self.assertTrue(panel.form.isVisible())
        self.assertIn(f"上一趟：{told}", words(panel))
        self.assertEqual("text2", panel.last.property("ink"))
        self.assertTrue(panel.go.isEnabled(), "单子还在，点一下就能再打一次")
        self.feed(panel, over("stopped", flown="hunt", hunt=HUNT, told="档位没调回「灵之星流」。", carry=None, done_today=BOTH))
        self.assertEqual("warn", panel.last.property("ink"))
        self.feed(panel, over("help:dropped", flown="hunt", hunt=HUNT, told=told, carry=None))
        self.assertTrue(panel.now.isVisible(), "要人帮忙的，三步写在这里")


class Looks(Page):
    def test_fits(self):
        """窄的小窗、1280 的窗口、大屏：字不切，「开始打」一直露着。"""
        from tests.test_home_panels import inside
        for width, height in ((452, 420), (452, 460), (480, 560), (780, 620), (1100, 900)):
            with self.subTest(size=(width, height)):
                self.prefs = Prefs(hunt={"region": "xysg", "wants": [[BABY, True], [RABBIT, True], [HEN, False]]})
                panel = self.page(width, height)
                self.assertEqual([], clipped(panel))
                self.assertTrue(inside(panel, panel.go))
                self.assertEqual(0, panel.area.horizontalScrollBar().maximum())
                self.given = False
                panel.go.clicked.emit()
                settle()
                self.assertEqual([], clipped(panel))
                self.assertTrue(inside(panel, panel.question.yes))
                self.given = True
                panel.question.no.clicked.emit()
                self.last = facts(done_today=BOTH, risk=False)
                self.ready(panel)
                self.assertEqual([], clipped(panel))
                self.assertTrue(inside(panel, panel.go) and inside(panel, panel.agree))
                self.last = facts(done_today=BOTH, where="desk")          # 用自己的桌面，按钮下面、第一次那段话都长一截
                self.ready(panel)
                self.assertEqual([], clipped(panel))
                self.assertTrue(inside(panel, panel.go))
                self.given = False
                panel.go.clicked.emit()
                settle()
                self.assertEqual([], clipped(panel))
                self.assertTrue(inside(panel, panel.question.yes))
                self.given = True
                panel.question.no.clicked.emit()
                each = tuple(f"{name}：打了约 312 只，出了 0 只。每小时约打 48 只、约 11.3 小时出一只。" for name in ("水灵仔一系", "目绒兔", "菜鸡一系", "木灵苞一系"))
                yours = "yours", "找到一只异色奇波，软件停下来等你抓，不是出错。它在「目绒兔」旁边。回不到它那里：它旁边没有能落脚的平地，请你自己过去。处理完告诉我，我就收尾：", ("抓到了", "没抓到", "先不管它", "看过了，没有")
                for more in (dict(each=each), dict(each=each * 6), dict(each=each * 6, phase="ask", ask=yours)):
                    self.last = hunting(**more)
                    self.feed(panel, self.last)
                    settle()
                    self.assertEqual([], clipped(panel))
                    self.assertTrue(inside(panel, panel.now.go))
                    self.assertTrue(all(not one.visibleRegion().isEmpty() for one in panel.now.option_buttons if one.isVisible()), "种类再多，能选的也得看得见")

    def test_fits_with_everything_to_say_about_the_level(self):
        """世界等级那一行下面的话最长的时候（没有 1 级以外的都说），窄窗口里也不切字，左右不用滚。"""
        for region, low, team in (("xysg", 2, 5), ("xysg", 3, 20), ("fls", 1, 5), ("xysg", 2, None)):
            for width, height in ((452, 420), (480, 560), (780, 620), (1100, 900)):
                with self.subTest(size=(width, height), region=region, low=low, team=team):
                    self.tops = {"xysg": 1, "fls": 1}
                    self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3), level=(10, 18, 60)), spot(2, "xysg", 60, (CHILD, 2), level=(10, 15, 60))),
                                       "fls": (spot(4, "fls", 0, (HEN, 5), level=(0, 18, 60)),)}, gates={"xysg": {GROWN: 4, CHILD: 2}}, level=team)
                    self.prefs = Prefs(hunt={"region": region, "low": low, "wants": [[BABY, True], [HEN, False]]})
                    panel = self.page(width, height)
                    self.assertIn("上次看到这个号最高能选", panel.low_say.text())
                    self.assertEqual([], clipped(panel))
                    self.assertEqual(0, panel.area.horizontalScrollBar().maximum())
                    self.assertGreaterEqual(panel.low.width(), panel.low.sizeHint().width())

    def test_the_link_and_its_cost_fit(self):
        """「改成几级」和换过去要付出什么，最长的时候窄窗口里也不切字。链接只有一行，不会自己换行。"""
        self.land = World({"xysg": (spot(1, "xysg", 0, (BABY, 3), level=(22, 52)), spot(2, "xysg", 300, (BABY, 3), level=(30, 64)), spot(3, "xysg", 600, (CHILD, 3), level=(32, 57)), spot(4, "xysg", 900, (GROWN, 3), level=(32, 57)))},
                          level=45, gates={"xysg": {CHILD: 2, GROWN: 2}})
        self.prefs = Prefs(hunt={"wants": [[BABY, True]]})
        for width, height in ((452, 420), (780, 620)):
            with self.subTest(width=width):
                panel = self.page(width, height)
                self.assertTrue(panel.low_go.isVisible() and panel.low_cost.isVisible())
                self.assertEqual([], clipped(panel))
                self.assertGreaterEqual(panel.low_go.width(), panel.low_go.sizeHint().width())
                self.assertLessEqual(panel.low_go.mapTo(panel, panel.low_go.rect().bottomRight()).x(), panel.low_row.mapTo(panel, panel.low_row.rect().bottomRight()).x())
                self.assertEqual(0, panel.area.horizontalScrollBar().maximum())

    def test_everything_has_a_name(self):
        from PySide6.QtWidgets import QAbstractButton
        self.prefs = Prefs(hunt={"wants": [[BABY, True]]})
        panel = self.page()
        panel.add.clicked.emit()
        settle()
        for button in panel.form.findChildren(QAbstractButton):
            if button.isVisible():
                self.assertTrue(button.accessibleName() or button.text(), button.objectName())

    def test_pictures(self):
        """小图是像素画，只按整数倍放大。没有图的不出错。"""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from PySide6.QtGui import QPixmap
        from src.kibo import susu
        with TemporaryDirectory() as folder, patch.object(susu, "ROOT", Path(folder)), patch.dict(self.p._faces, clear=True):
            place, small = Path(folder) / "icons" / "PetPixelIcon", QPixmap(20, 14)
            place.mkdir(parents=True)
            small.fill(Qt.GlobalColor.red)
            self.assertTrue(small.save(str(place / f"pet_{BABY}_1.webp"), "WEBP"))
            got = self.p.face(BABY, 44, 1.)
            self.assertEqual((40, 28), (got.width(), got.height()), "放大两倍；三倍就放不下了")
            self.assertTrue(self.p.face("没有这种", 44, 1.).isNull())


class FirstTimeInTheBack(Page):
    """换成在后台跑，后台桌面还没弄好的。"""

    def test_what_is_left_to_do_is_written_here_too(self):
        from src.ui.desk import Desk
        panel = self.page(where="desk")
        self.add(panel, "目绒兔")
        self.assertEqual((False, False), (panel.back.isVisible(), panel.desk_row.isVisible()))
        new = dict(where="back", done_today=BOTH, desk_new=True, link="none", located=False)
        for desk, said in ((Desk(on=True), "还差 3 步"), (Desk(on=True, stage="password"), "密码")):
            with self.subTest(said):
                self.last = facts(**new, desk=desk)
                self.feed(panel, self.last)
                self.assertFalse(panel.back.isVisible())
                self.assertTrue(panel.desk_row.isVisible())
                self.assertIn(said, " ".join(words(panel.desk_row)))
                self.assertEqual([], clipped(panel))
        panel.desk_row.go.clicked.emit()
        self.assertEqual(("see_desk", None), self.did()[-1])
        self.last = facts(done_today=BOTH, where="back")
        self.feed(panel, self.last)
        self.assertFalse(panel.desk_row.isVisible())


class InTheWindow(Shelled):
    """装进主窗口：在左栏，顶替了「定点蹲守」；开始、答话都由外壳去办。"""
    tabs = [env.HOME, env.MAP, env.AGENT, env.CYCLE]

    def setUp(self):
        from src.ui.panels import p_hunt
        super().setUp()
        self.p = p_hunt
        fed(self, land)
        for part in (patch.object(p_hunt, "stamp", lambda: ("甲",)), patch.object(p_hunt, "grounds", dict)):
            self.enterContext(part)
        self.window._kibo_mode.choose("advanced")
        env.pump()

    def test_took_the_place_of_the_old_page(self):
        self.assertIn("hunt", self.shown_nav())
        self.shell.switch_to(self.page("HabitatCycleTab"))
        env.pump()
        self.assertEqual("hunt", self.shell.bench.current)
        self.window._kibo_mode.choose("simple")
        env.pump()
        self.assertNotIn("hunt", self.shown_nav(), "只在进阶")

    def test_start(self):
        from src.ui import actions
        from src.ui.ui_state import Button as Press
        self.shell.go("hunt")
        env.pump(.2)
        block, order = self.shell.widgets["hunt"], dict(kinds=[(RABBIT, True)], region="xysg")
        for answer, seen in (("", ""), ("busy", "软件正忙着，先停下才能开始"), (ValueError("没有第 9 档"), "")):
            with self.subTest(answer=answer), patch.object(actions, "hunt", side_effect=[answer]) as hunt:
                before = len(self.says())
                self.shell.do(Press("", "start_hunt", order))
                env.pump()
                hunt.assert_called_once_with(self.window, ask=True, **order)
                self.assertEqual([seen] if seen else [], self.says()[before:])
        self.assertEqual("没有第 9 档", block.refused)

    def test_once_more_after_it_needed_help(self):
        """停在「要你帮忙」，弄好以后点大按钮：照刚才那张单子再打一次。单子读不出来的，那一页换回单子，写明为什么，不能还摆着那三步。"""
        from src.kibo.hunt_plan import group
        from src.tasks import hunt_hands
        from src.ui import actions
        self.shell.go("hunt")
        env.pump(.2)
        block = self.shell.widgets["hunt"]
        order = hunt_hands.Order("xysg", group((RABBIT,)), hours=4., anyway=True)
        self.now(flown="hunt", ending="help:hungry", maps=("xysg",))
        self.assertTrue(block.now.isVisible())
        with patch.object(actions, "hunt", return_value="") as hunt, patch.object(hunt_hands, "read_order", return_value=order):
            self.shell.do(block.now.go.press)
            hunt.assert_called_once_with(self.window, ask=True)            # 不另写单子，就照文件里那一张
        with patch.object(hunt_hands, "read_order", side_effect=ValueError("单子读不出来，请重新选一遍。")), \
                patch.object(self.shell.state, "dismiss", side_effect=self.now) as dismiss:
            self.shell.do(block.now.go.press)
            env.pump()
            dismiss.assert_called_once_with()
        self.assertTrue(block.form.isVisible())
        self.assertEqual("单子读不出来，请重新选一遍。", block.refused)
        for why in ("first", "risk"):                                    # 点头、风险勾后来收回了
            self.now(flown="hunt", ending="help:hungry", maps=("xysg",), risk=why != "risk")
            with self.subTest(why), patch.object(actions, "hunt", return_value=why), patch.object(hunt_hands, "read_order", return_value=order), \
                    patch.object(self.shell.state, "dismiss", side_effect=lambda: self.now(risk=why != "risk")):
                self.shell.do(block.now.go.press)
                env.pump()
                self.assertTrue(block.form.isVisible())
                self.assertEqual("hunt", self.shell.bench.current)
                self.assertEqual(why == "risk", block.agree.isVisible())

    def test_desk_gone_does_not_start_a_map_run(self):
        from src.tasks import hunt_hands
        from src.ui import actions
        from src.ui.ui_state import Button as Press
        with patch.object(actions, "start_run") as run, patch.object(type(self.shell), "_do_start_hunt") as start, \
                patch.object(hunt_hands, "read_order", return_value=hunt_hands.Order("xysg", ())):
            self.now(flown="hunt", ending="help:desk")
            self.shell.do(Press("", "reconnect", "hunt"))
            run.assert_not_called()
            start.assert_called_once()

    def test_question_is_not_said_twice(self):
        """这一页自己问着的时候，上面的提醒条不再说一遍；翻到别的页又出来。"""
        from src.ui.hunting import Hunting
        self.shell.go("hunt")
        env.pump(.2)
        self.now(phase="run", flown="hunt", maps=("xysg",), hunt=Hunting("甲", (1, 4), "ask", ask=SWEEP))
        self.assertEqual([], self.shell.stack.rows)
        self.assertTrue(self.shell.widgets["hunt"].now.isVisible())
        self.shell.go("found")
        env.pump()
        self.assertEqual(["停下来了，等你选一个"], [row.title.full for row in self.shell.stack.rows])


if __name__ == "__main__":
    unittest.main()
