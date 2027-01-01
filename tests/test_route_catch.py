"""跑图路上碰到特殊奇波，断开去抓（src/tasks/route_catch.py）。飞、落、收奇波、跑开都是真的端口代码，地形、奇波、键鼠是假的；投卡那一段换成给好的结果。不碰游戏。"""
import json
import logging
import math
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np

import tests.test_hunt_hands as port_tests           # 只借里面的假世界；测试类直接引进来会再跑一遍
from ok.task.exceptions import CaptureException, TaskDisabledException
from src.kibo import capture_plan, catch_cards, catch_skips, chest_book, game_settings, hunt_loop, hunt_plan, mimics, run_index, snap
from src.kibo.capture_cards import KINDS as CARDS
from src.kibo.catch_cards import Picks
from src.kibo.catch_skips import Row, Skips
from src.kibo.channel.work import Halted, SignedOut
from src.kibo.game_launcher import LaunchPaused
from src.kibo.kibo_marks import KiboMarks, outcome
from src.kibo.records import BEIJING
from src.kibo.route import MotionDirection
from src.kibo.run_summary import BackfillEnd
from src.kibo.species_index import SPECIES
from src.tasks import KiboRouteTask as module
from src.tasks import capture_hands, chest_hands, hunt_hands, route_catch
from src.tasks.capture_hands import Outcome
from src.tasks.KiboRouteTask import KiboRouteTask
from src.tasks.route_catch import Catcher, RoutePort, Spotted
from tests.test_hunt_hands import KIND, NAME, dist

G = "游戏可能还停在星结界面里，是的话请按一下 G 退出来，在那里别点左键。"
CAUGHT = Outcome("caught", "抓到了。", 1, stirred=True, alone=True, code=KIND, kinds=("异色", "闪光异色"))
FLED = Outcome("gone", "没抓住，它跑了。", 1, stirred=True, alone=True, code=KIND)
SHOOK_OFF = Outcome("escaped", "没抓住，它跑开了几步。", 1, stirred=True, code=KIND)
UNCLEAR = Outcome("left", "卡用掉了，没看清抓没抓到，请到奇波小屋里看一眼。", 1, stirred=True, unsure=True, code=KIND)
SPARED = Outcome("left", "点过名。", spared=True, code=KIND, kinds=("异色", "闪光异色"))
NOT_SEEN = Outcome("escaped", "转了几圈都没看到它。")
CUT = Outcome("left", "你按了暂停，已经停手。", back=False, stuck=G)
NOON = datetime(2030, 1, 1, 12, tzinfo=BEIJING).timestamp()
ALL = frozenset(catch_skips.KINDS)


class Ends(list):
    """一回一个结果，到用的时候才现算：要照那时候人在哪来编。"""

    def pop(self, index=0):
        return super().pop(index)()


class World(port_tests.World):
    """群落循环测试里的那片平地，再加上记「怎么样了」的那本账。"""

    def __init__(self, **more):
        super().__init__(**{"n": 1, "each": 1, **more})
        self.notes, self.texts = [], {}
        self.joined, self.same = {}, set()                  # 离得近的两只：并进谁的标记里；和别的对上了同一个刷新点、不单独列出来的

    def waits_for_mimic(self, region):
        return False                                        # 没有要对宝箱账的

    def note_catch(self, mark_id, how, text):
        self.notes.append((mark_id, how))
        self.texts[mark_id] = text
        return True

    def marks(self, region=None):
        rows = {key: dict(mark) for key, mark in self.marks_.items() if key not in self.same}
        for mate, first in self.joined.items():             # 并成一条的，跟着还看得到的那只走
            if (row := rows.pop(mate, None)) and row["last"] > rows.get(first, row)["last"]:
                rows[first].update({key: row[key] for key in ("x", "y", "last", "snap")})
        return [{**row, "x": row["x"] + snap.ICON_PX[0], "y": row["y"] + snap.ICON_PX[1]} for row in rows.values()]          # 认图标的总是偏这么多，标记里存的是没扣过的


class Wings(port_tests.Wings):
    """朝向照真的算：飞行那边只知道自己转过的、飞出来的航迹。别人转了镜头（瞄准的快手），它不知道，照旧按前进就走错。镜头低着头往前是往下扎。"""

    def __init__(self, world):
        super().__init__(world)
        self.low, self.levels, self.path = False, 0, []         # 镜头低着头没有；放平过几回；挪的时候一路上在哪
        world.nav.direction = MotionDirection()

    def yaw(self):
        known = self.world.nav.direction.yaw
        return self.world.face if known is None else known

    def turn(self, degrees):
        super().turn(degrees)
        self.world.nav.direction.turn(degrees)

    def level(self):
        self.low, self.levels = False, self.levels + 1

    def forward(self, seconds):
        was = self.world.at
        super().forward(seconds)
        if dist(was, self.world.at) >= 1.5:
            self.world.nav.direction.yaw = self.world.yaw % 360
        if self.low:
            self.world.z -= .35 * dist(was, self.world.at)
        self.path += [(*(a + (b - a) * n / 9. for a, b in zip(was, self.world.at)), self.world.z) for n in range(10)]


class Bench(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "frames").mkdir()
        self.now, self.skips, self.zones, self.bosses, self.ends, self.given, self.asides = NOON, Skips(), [], [], [], [], []
        self.picks = Picks()                                # 指定用哪种卡的单子
        self.radius, self.door, self.helpers = 60., (60., 0.), Mock(return_value=None)       # 首领的圈有多大；传送点在哪；助手断没断
        self.file = self.folder / "state.json"
        for target, value in (("src.kibo.hunt_loop.os.fsync", lambda number: None), ("src.kibo.capture_plan.os.fsync", lambda number: None),
                              ("src.tasks.hunt_hands.STATE", self.file), ("src.tasks.route_catch._wall", lambda: self.now),
                              ("src.kibo.catch_skips.load", lambda path=None: self.skips), ("src.kibo.catch_skips.tell", lambda one, then="": f"{one.how}：{one.name}{one.why}"),
                              ("src.kibo.snap.table_for", lambda region, root=None: None), ("src.kibo.hunt_plan.load", lambda region: self.book),
                              ("src.kibo.susu.load", lambda: NS(points=[])), ("src.kibo.no_go.zones", lambda region, scale, by_land=False, enter=False: self.zones),
                              ("src.kibo.no_go.walled_off", lambda *a: False), ("src.kibo.boundary.inside", lambda *a: True),
                              ("src.kibo.boss_territory.load", lambda path: {}), ("src.kibo.kibo_marks.KiboMarks.shared", lambda: self.world),
                              ("src.kibo.boss_territory.radius", lambda *a: self.radius), ("src.kibo.goto._grounds", lambda region: [(at, self.radius) for at in self.bosses]),
                              ("src.kibo.planner.flight_edge_check", lambda region, scale, rocks=True: lambda a, b: True),
                              ("src.tasks.KiboRouteTask._select_transfer", lambda task, region, start, scale, **more: (self.door and NS(**dict(zip("xy", self.world.data.pixel(*self.door)))), False)),
                              ("src.tasks.KiboRouteTask.KiboRouteTask._helpers_back", self.helpers),
                              ("src.tasks.capture_hands.for_route", self.for_route)):
            self.enterContext(patch(target, value))
        self.enterContext(patch.object(route_catch, "WAYS", capture_hands.Ways()))        # 骑着投的在 RideTests；这里别的都看落地那一套
        self.enterContext(patch.dict("apmap.bsm.render.METERS_PER_PIXEL", xysg=World().data.scale))        # 假世界只有两百米宽
        self.enterContext(patch.object(hunt_hands.Record, "picture", lambda record, frame, t: None))       # 假画面是字典，存不成图

    def purse(self, *, each=3, most=6, per_day=10, mimics=True):
        ticket = capture_plan.agree(capture_plan.Offer("路上碰到的", (), tuple(CARDS)[:2], each, most, skips=self.skips, picks=self.picks, mimics=mimics))
        return capture_plan.Purse(ticket, lambda: capture_plan.Rules(per_day=per_day, each=each), capture_plan.Book(self.folder / "cards.jsonl"), skips=lambda: self.skips, picks=lambda: self.picks)

    def begin(self, world=None, at=(-50., 6.), **cards):
        """人骑着坐骑停在 (-85, -60)，离群落 0 七十来米；at 是特殊奇波站的地方，None 就先不放。"""
        self.world = world = world or World()
        self.book = hunt_plan.Book("1", world.plan.spots, {})
        self.task = task = port_tests.Task(world, self.folder)
        task.catches, task.catching, task.asks, task.steps = (), "", "", []
        task._boss_points = lambda region: self.bosses
        task.config["发现后"] = route_catch.GO
        self.wings, task._kibo_stowed = Wings(world), True          # 开头传送落地那一下就看到收好了
        self.hands = NS(quick=lambda: port_tests.Quick(world), look=Mock(return_value=None), picture=Mock(return_value=None), fresh=False, sleep=world.advance, read=lambda part: "", errand=NS(title=""), task=task)
        self.senses = port_tests.Senses(world)
        self.catcher = Catcher(task, world.nav, world.state, self.fly, self.aside, self.purse(**cards), ["xysg"], clock=world.clock,
                               port=lambda *args, **more: RoutePort(*args, hands=self.hands, wings=lambda: self.wings, senses=self.senses, marks=world, clock=world.clock, **more))
        self.addCleanup(self.catcher.close)
        self.port = self.catcher.ports["xysg"]
        self.special = world.put("xysg:0", at=at) if at else None
        world.advance(.1)
        return self.catcher

    def fly(self, region, point, label, direct):
        self.assertTrue(self.asides and self.asides[-1] == "出去", "飞之前先把跑图的那些收起来")
        self.task.steps.append(self.task.catching)
        self.legs = point if isinstance(point, list) else [point]
        if not self.world.mounted:                          # 召坐骑以前看一眼
            self.task._kibo_stowed = "召出" in self.task._hint_text()
        for leg in self.legs:
            done = self.world.fly(region, leg, label, direct)
        self.world.nav.direction.yaw, self.wings.low = self.world.yaw % 360, False           # 飞起来以前放平过，飞出来的航迹是准的
        return done

    @contextmanager
    def aside(self):
        self.asides.append("出去")
        try:
            yield
        finally:
            self.asides.append("回来")

    def for_route(self, hands, purse, mark, place, region, *, around=(), diary=None, halt=lambda: "", roam=None, facing=None, **more):
        end, one = self.ends.pop(0), min(self.world.specials(), key=lambda one: dist(one.at, place), default=self.special)
        self.given.append(NS(mark=mark, place=place, region=region, around=list(around), far=dist(self.world.at, one.at), mounted=self.world.mounted, roam=roam, at=self.world.at, facing=facing, more=more,
                             off=hunt_loop.is_off(self.file, region, place, self.now), catching=self.task.catching, keys=len(self.world.keys), halt=halt))
        self.assertEqual("", halt())
        diary.row(t=1., press="mode")
        self.world.advance(20.)
        if isinstance(end, tuple):                          # (抓的时候出了什么事, 结果)
            end[0]()
            end = end[1]
        if isinstance(end, Exception):
            raise end
        if end.how in ("caught", "gone"):
            one.hp = 0.
        if end.stuck:
            self.world.scene = "page"
        return end

    def run_one(self, *ends):
        """看见它、排上队、办完。返回 (办完的那几只, 能不能从现在的地方接着飞)。"""
        self.ends += ends
        self.catcher.look(self.world.state())
        fine = self.catcher.clear()
        self.assertEqual(self.asides, ["出去", "回来"] * (len(self.asides) // 2))
        self.assertEqual(("", "", False), (self.task.catching, self.task.asks, self.world.keys_held()))
        self.assertEqual(([], 0), (self.world.fought, self.world.missed), "从头到尾没有出过手")
        return self.task.catches, fine

    def off(self, place=(-50., 6.)):
        return hunt_loop.is_off(self.file, "xysg", place, self.now)

    def said(self):
        return [text for text, notify in self.task.said if notify]


class WholeTests(Bench):
    def test_caught_from_seeing_it_to_standing_ready(self):
        """看准了 → 飞过去 → 落在十来米外 → 收好奇波、看见它还在 → 先封那里 → 抓 → 跑开 → 站着等上坐骑。"""
        self.begin()
        (one,), fine = self.run_one(CAUGHT)
        self.assertTrue(fine)
        self.assertEqual(("caught", NAME, ("异色", "闪光异色"), 1, "xysg"), (one.how, one.name, one.kinds, one.thrown, one.region))
        got, = self.given
        self.assertTrue(12. <= got.far <= 21., got.far)
        self.assertEqual((False, True, "正在用星结卡抓", [KIND]), (got.mounted, got.off, got.catching, got.around), "动手之前那里已经封上了")
        self.assertLess(dist(got.place, self.special.at), 1.)
        self.assertEqual(self.world.notes, [(got.mark, "caught")])
        self.assertEqual([catch_skips.SAYS + one.text], self.said())
        self.assertEqual([one], self.task._run_summary.catches)
        self.assertFalse(self.off(), "头一张就抓到、转过一圈没有别的：放开")
        self.assertFalse(self.world.mounted)
        self.assertEqual(["正在飞过去"], self.task.steps)
        self.assertTrue(self.world.hands_up, "投过卡的先跑开")
        self.assertEqual((None, False, None), (self.task._look_px, self.task._camera_leveled, self.world.nav.exact_stood), "镜头、高度都要重新来")

    def test_everything_is_written_down(self):
        self.begin()
        self.run_one(CAUGHT)
        self.catcher.close()
        rows = [json.loads(line) for line in (self.folder / "catch.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(row.get("press") == "mode" for row in rows))
        self.assertIn("caught", (self.folder / "catch.md").read_text(encoding="utf-8"))
        self.assertEqual("frames/catch_", self.catcher.record.name)
        self.assertFalse((self.folder / "hunt.jsonl").exists(), "和打群落的分开放")

    def test_named_ones_are_only_told(self):
        self.begin()
        self.skips = Skips(rows=(Row(KIND, NAME, frozenset({"闪光异色"})),))
        (one,), fine = self.run_one(SPARED)
        self.assertEqual(("spared", 0, True), (one.how, one.thrown, fine))
        self.assertIn("也可能是你点过名的闪光异色", one.why)
        self.assertFalse(self.off(), "从头到尾没碰过它")
        self.assertEqual([], self.world.hands_up, "没惹过它，不用跑")
        self.assertEqual(0, self.catcher.tired)

    def test_one_that_shook_it_off_gets_one_more_round(self):
        self.begin()
        (one,), fine = self.run_one(SHOOK_OFF, CAUGHT)
        self.assertEqual(("caught", 2, 2), (one.how, one.thrown, len(self.given)))
        self.assertEqual(1, len({got.mark for got in self.given}), "同一只前后是同一个编号")
        self.assertTrue(self.off(), "前一回碰过它：后来抓到的说不准就是它")
        (one,), _ = self.once_more(SHOOK_OFF, SHOOK_OFF, SHOOK_OFF)
        self.assertEqual(("left", 2, 1), (one.how, one.thrown, len(self.ends)), "最多两回")
        self.assertIn("跑开了几步", one.why)

    def once_more(self, *ends):
        self.file.unlink(missing_ok=True)
        self.given, self.ends, self.asides = [], [], []
        self.begin()
        return self.run_one(*ends)

    def test_no_new_round_after_too_long(self):
        self.begin()
        (one,), _ = self.run_one((lambda: self.world.advance(route_catch.MOST_S), SHOOK_OFF), CAUGHT)
        self.assertEqual(("left", 1), (one.how, len(self.given)))

    def two(self, kind="", at=(-62., 6.)):
        """甲旁边十来米还有一只乙。kind：joined 并进了甲的标记，same 和甲对上了同一个刷新点，空的是乙自己有一条标记。"""
        self.file.unlink(missing_ok=True)
        self.given, self.ends, self.asides = [], [], []
        self.begin()
        self.mate = self.world.put("xysg:0", at=at)
        if kind == "joined":
            self.world.joined[id(self.mate)] = id(self.special)
        elif kind == "same":
            self.world.same.add(id(self.mate))
        self.world.advance(.1)

    def test_another_one_beside_it(self):
        """抓到一只，旁边还看到过一只、两只并成一条标记：用剩下的那一回再抓。另一只怎么样了另说一条，不能跟着「抓到了」一起没了。"""
        both = replace(CAUGHT, others=1, alone=False)
        self.two("joined")
        (one, two), _ = self.run_one(both, CAUGHT)
        self.assertEqual(("caught", 1, "caught", 1), (one.how, one.thrown, two.how, two.thrown))
        self.assertEqual(1, len({got.mark for got in self.given}))
        self.two("joined")
        (one, two), _ = self.run_one(replace(FLED, others=1, alone=False), CAUGHT)
        self.assertEqual(["gone", "caught"], [one.how, two.how], "跑掉一只，旁边那只照样去抓")
        self.two("joined")
        (one, two, three), _ = self.run_one(both, both)
        self.assertEqual(["caught", "caught", "left"], [one.how, two.how, three.how])
        self.assertIn("旁边还看到过", three.why)
        self.assertTrue(self.off())
        self.two("joined")
        (one, two), _ = self.run_one(both, replace(SPARED, code="", kinds=()))
        self.assertEqual(["caught", "spared"], [one.how, two.how])
        self.assertEqual(one.text + two.text, self.world.texts[one.mark], "那条标记现在是乙的：两句都写着，「抓到了」没被盖掉")

    def test_the_other_one_has_its_own_mark(self):
        """乙自己有一条标记、也排着队：轮到它自己去抓，不再替甲多说一条「没再看到它」。"""
        self.two()
        both = replace(CAUGHT, others=1, alone=False)
        catches, _ = self.run_one(both, CAUGHT)
        self.assertEqual(["caught", "caught"], [one.how for one in catches])
        self.assertEqual(2, len({one.mark for one in catches}))
        self.assertEqual([(one.mark, "caught") for one in catches], self.world.notes)
        self.two()                                          # 乙那条标记刚冒出来，还没排过队：替它排上
        self.world.signs = lambda real=self.world.signs: [one for one in real() if one is not self.mate or self.given]
        self.world.marks_.pop(id(self.mate))
        catches, _ = self.run_one(both, CAUGHT)
        self.assertEqual((["caught", "caught"], 2), ([one.how for one in catches], len({got.mark for got in self.given})))

    def test_the_other_one_shares_its_spot(self):
        """乙和甲对上同一个刷新点，标记列表里没有它：甲没了以后等不到标记。照实说旁边还有一只，不许说成「没再看到它」，也不许把甲的「抓到了」盖掉。"""
        self.two("same")
        catches, _ = self.run_one(replace(CAUGHT, others=1, alone=False))
        self.assertEqual(["caught", "left"], [one.how for one in catches])
        self.assertIn("旁边还看到过一只", catches[1].why)
        self.assertEqual([(catches[0].mark, "caught")], self.world.notes)
        self.assertEqual(0, self.catcher.tired)

    def test_the_other_one_is_told_whatever_became_of_the_first(self):
        """点过名的、没看清结果的：话里不写旁边还有一只，所以另说一条。"""
        for end in (SPARED, UNCLEAR):
            self.two("same")
            with self.subTest(end.why):
                catches, _ = self.run_one(replace(end, others=1))
                self.assertEqual(1, len(self.given))
                self.assertEqual(("left", ""), (catches[1].how, catches[1].name))
                self.assertIn("旁边还看到过一只", catches[1].why)
                self.assertEqual(1, len(self.world.notes))
        self.two()
        catches, _ = self.run_one(replace(SPARED, others=1), CAUGHT)
        self.assertEqual(["spared", "caught"], [one.how for one in catches], "它自己有标记的，轮到它自己")

    def test_not_seen_after_a_card_flew(self):
        self.begin()
        (one,), _ = self.run_one(UNCLEAR)
        self.assertEqual(("unsure", 1, 1), (one.how, one.thrown, len(self.given)))
        self.assertTrue(self.off())

    def test_what_is_let_go_of_and_what_stays_shut(self):
        """先封再动手。没碰过的、看清它没了的才放开；早就封着的不归它管。"""
        for ends, stays in (((FLED,), False), ((NOT_SEEN, NOT_SEEN), False), ((replace(CAUGHT, alone=False),), True), ((replace(NOT_SEEN, stirred=True), CAUGHT), True),
                            ((replace(NOT_SEEN, stirred=True), NOT_SEEN), True), ((UNCLEAR,), True)):
            for before in (False, True):
                self.file.unlink(missing_ok=True)
                self.given, self.asides = [], []
                self.begin()
                if before:
                    self.assertTrue(hunt_loop.shut_off(self.file, "xysg", (-50., 6.), self.now))
                with self.subTest(ends=[end.why for end in ends], before=before):
                    self.run_one(*ends)
                    self.assertTrue(all(got.off for got in self.given))
                    self.assertEqual(stays or before, self.off())

    def test_the_book_cannot_be_written(self):
        """封不上就不抓：打群落那边会把它当普通的打死。"""
        self.begin()
        with patch.object(hunt_loop.Store, "save", side_effect=OSError("磁盘满了")):
            (one,), fine = self.run_one()
        self.assertEqual(("left", [], True), (one.how, self.given, fine))
        self.assertIn("这只先不抓", one.why)


SHIPPED = route_catch.WAYS      # 软件里真用的那一套，下面的测试会把它换掉


class RideTests(Bench):
    """骑着停在它旁边半空就投（route_catch.WAYS）。"""

    def test_misses_from_afar_are_not_walks_for_nothing(self):
        """连着三只都压住过、投飞空了退回来：第四只照去，不说成「前面几只都没走到跟前」。"""
        self.start()
        self.ends = [replace(NOT_SEEN, why="骑着投没碰到它，卡退回来了。", reached=True)] * 9 + [CAUGHT] * 3
        for n in range(4):
            if n:
                self.special.hp = 0.
                self.special = self.world.put("xysg:0", at=(-50. - 3 * n, 6. + 25 * n))
                self.world.advance(.1)
            self.catcher.look(self.world.state())
            self.catcher.clear()
        self.assertEqual((0, "caught"), (self.catcher.tired, self.task.catches[-1].how), self.task.catches[-1].why)
        self.ends = []

    def test_what_this_road_uses(self):
        """骑着投、十米以外照标记投，只有这条路开着；别处还是慢的那一套。"""
        self.assertEqual(capture_hands.Ways(ride=True, far=True), SHIPPED)
        self.assertFalse(capture_hands.WAYS.far)

    def start(self, ride=True, stowed=True, world=None):
        self.enterContext(patch.object(route_catch, "WAYS", capture_hands.Ways(ride=ride)))
        self.begin(world)
        self.task._kibo_stowed, self.swing = stowed, 137.          # swing：每回瞄的时候快手把镜头转了几度
        self.legs_by = []                                   # 每回动手之前一共飞过几程
        self.perched = []                                   # 每回动手的时候：平着离它几米、比它高几米、从它那里看过来在哪边
        real = self.for_route

        def for_route(hands, purse, mark, place, region, **more):
            one = min(self.world.specials(), key=lambda one: dist(one.at, self.world.at), default=self.special)
            self.perched.append((dist(self.world.at, one.at), self.world.z - self.world.data.surface.at(*one.at), RoutePort._side(one.at, self.world.at)))
            self.legs_by.append(len(self.world.flown))
            hung = self.world.mounted
            end = real(hands, purse, mark, place, region, **more)
            if hung and hasattr(end, "turned"):
                self.world.yaw, self.wings.low = self.world.yaw + self.swing, True
                end = replace(end, turned=self.swing)
            return end
        self.enterContext(patch.object(capture_hands, "for_route", for_route))

    def rows(self):
        return [json.loads(line) for line in (self.folder / "catch.jsonl").read_text(encoding="utf-8").splitlines()]

    def lose_it(self, when):
        """飞过去以后 when(第几程, 是不是直飞) 是真的，那里就一直认不出自己在哪。返回每一程是不是直飞。"""
        world, fly, state, lost, legs = self.world, self.world.fly, self.port.state, [False], []
        self.port.state = lambda: NS(**{**vars(state()), "located": False}) if lost[0] else state()

        def flying(region, point, label, direct):
            legs.append(direct)
            out = fly(region, point, label, direct)
            lost[0] = when(len(legs), direct)
            self.wings.blind = 10 ** 6 if lost[0] else 0
            return out
        world.fly = flying
        return legs

    def test_lost_its_bearings_beside_it(self):
        """悬着试过两回，第三回飞到旁边认不出自己在哪：先传送再来一回，不当场丢下它（2026-12-30 实机：闪光叶冠驼）。"""
        moved = replace(NOT_SEEN, why="停得比它高了约 9 米，看下去太陡，没有投。", restand=True, below=9., away=(0., 12.), code=KIND, kinds=("闪光",))
        slow = lambda: self.world.advance(65.)
        for always in (False, True):
            with self.subTest(always=always):
                self.given = []
                self.start()
                legs = self.lose_it(lambda n, direct: len(self.given) >= 2 and (always or direct))
                self.ends = [(slow, moved), (slow, moved), CAUGHT]
                self.catcher.look(self.world.state())
                self.catcher.clear()
                one = self.task.catches[-1]
                if always:
                    self.assertEqual("left", one.how)
                    self.assertEqual("停在半空试了 2 回，都没抓成。后来认不出自己在哪，没有落下去。", one.why)
                    self.assertLessEqual(sum(not direct for direct in legs), 2, "只重来一次")
                else:
                    self.assertEqual("caught", one.how, one.why)
                    self.assertFalse(legs[-1], "重来的那一程先传送")
                self.ends = []

    def test_lost_before_it_even_left(self):
        """不知道自己的奇波收没收好，动身那一下又没有定位：多等几眼，不当场留给他。"""
        for seconds in (1., 4.5):
            with self.subTest(seconds=seconds):
                self.given = []
                self.start(stowed=False)
                state, until, at = self.port.state, self.world.t + seconds, self.port._at
                self.port.state = lambda state=state, until=until: NS(**{**vars(state()), "located": self.world.t > until})
                self.port._at = lambda at=at, until=until: at() if self.world.t > until else None
                self.ends = [CAUGHT]
                self.catcher.look(self.world.state())
                self.catcher.clear()
                self.assertEqual("caught", self.task.catches[-1].how, self.task.catches[-1].why)

    def unsure(self, begin, grows=0.):
        """自己有多高差着 begin 米，每飞一程再多 grows 米；碰一下地、传送一次就准了。返回 [差几米]。"""
        world, doubt, lift, fly = self.world, [begin], self.wings.lift, self.world.fly

        def felt(way, seconds):
            hit = lift(way, seconds)
            if world.z <= world.data.surface.at(*world.at) + .1:
                doubt[0] = 1.
                self.assertGreater(dist(world.at, self.special.at), 20., "踩地的地方要离它远一点")
            return hit

        def flying(region, point, label, direct):
            out = fly(region, point, label, direct)
            doubt[0] = doubt[0] + grows if direct else 1.
            return out
        self.wings.lift, world.fly = felt, flying
        world.nav._exact_book = lambda: NS(value=world.z, sigma=doubt[0], disturb=lambda sway: None)
        return doubt

    def test_touches_down_first_when_it_does_not_know_how_high_it_is(self):
        """飞了一阵没碰过地，自己有多高说不准：先在旁边清静处踩一下地，再停到它旁边半空，不落到它跟前去惹它（2026-12-30 实机：差着 12 米，三个站位都没停住）。
        动身时还准、飞到跟前才攒大的也一样（同一晚另一只：3.4 米动身，到站位 4.0 米）。"""
        for n, (begin, grows) in enumerate(((12., 0.), (3.4, .7)), 1):
            with self.subTest(begin=begin):
                self.given = []
                self.start()
                doubt = self.unsure(begin, grows)
                (one,), _ = self.run_one(CAUGHT)
                self.assertEqual(("caught", [True]), (one.how, [got.mounted for got in self.given]), one.why)
                self.assertLess(doubt[0], 4.)
                self.assertEqual(["踩过地了"] * n, [row["feel"] for row in self.rows() if "feel" in row])          # 两回写在同一本记录里

    def test_slid_down_a_slope_without_a_word(self):
        """按到底了，画面上却没说落地（贴着坡往下滑）：照脚下的地面定高度，不白踩一趟（12-31 弗利斯实机：踩完误差还是 12 米，三个站位照旧停不住）。"""
        self.start()
        world, book = self.world, NS(sigma=12., disturb=lambda sway: None)

        def anchor(z, sigma):
            self.assertAlmostEqual(world.data.surface.at(*world.at), z, delta=.5)
            book.sigma = sigma
        world.nav._exact_book = lambda: NS(value=world.z, sigma=book.sigma, disturb=book.disturb, anchor=anchor)
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual(("caught", [True], route_catch.FELT_M), (one.how, [got.mounted for got in self.given], book.sigma), one.why)

    def test_lost_and_unsure_goes_the_old_way(self):
        """认不出自己在哪、高度又说不准的：照旧先传送，高度一起就准了。不等在原地，也不把重来的那一次用掉。"""
        self.start()
        self.unsure(12.)
        self.task._backfill_relocate = True
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual(("caught", [True]), (one.how, [got.mounted for got in self.given]), one.why)
        self.assertEqual([], [row for row in self.rows() if "feel" in row])

    def test_he_paused_while_it_was_touching_down(self):
        """踩地的时候他停过又接着：和别处一样从头再来，会重新看一眼自己的奇波收好没有。"""
        self.start()
        self.unsure(12.)
        feel, stops, count = self.port._feel, self.port._stops, [0]
        self.port._stops = lambda: (stops(), count[0])

        def paused(place):
            count[0] += count[0] < 1
            return feel(place)
        above, said = self.port.above, []
        self.port._feel, self.port.above = paused, lambda *place: said.append(above(*place)) or said[-1]
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual((route_catch.PAUSED, "", "caught"), (said[0], said[-1], one.how), said)

    def test_he_paused_while_it_was_looking_for_itself(self):
        """落好了地、认不出自己站在哪，这时候他按了暂停：和别处一样等他继续，重来一次。"""
        self.start(ride=False)
        room, state, blind = self.port.room, self.port.state, [False]

        def ask(at):
            if not blind[0]:
                blind[0] = True
                self.task.paused = True
                self.port.state = lambda: NS(**{**vars(state()), "located": False})
                self.world.on_tick = lambda until=self.world.t + 8.: self.world.t > until and self.task.paused and (self.task.unpause(), setattr(self.port, "state", state))
            return room(at)
        self.port.room = ask
        self.ends = [CAUGHT]
        self.catcher.look(self.world.state())
        self.catcher.clear()
        self.assertEqual(("caught", 1), (self.task.catches[-1].how, len(self.given)), self.task.catches[-1].why)

    def test_what_is_said_after_one_try(self):
        """只试过一回的不说「都」。"""
        self.start()
        self.ends = [replace(NOT_SEEN, thrown=1, stirred=True, code=KIND)]
        self.port.seen, seen, asked = lambda *a, **k: (asked.append(1), seen(*a, **k) if len(asked) < 2 else None)[1], self.port.seen, []
        self.catcher.look(self.world.state())
        self.catcher.clear()
        self.assertEqual("停在半空试了 1 回，没抓成。后来飞过去没再看到它。", self.task.catches[-1].why)
        self.ends = []

    def test_goes_back_to_see_whether_it_broke_free(self):
        """十几米外投中、一眼都没再看到它：抓到了，或者挣脱了还没消气。再去看一眼标记：还在就接着抓，不在就照没看清说。"""
        unseen = Outcome("left", "卡用掉了，没看清抓没抓到，请到奇波小屋里看一眼。", 1, unsure=True, stirred=True, unseen=True, reached=True)
        for there in (True, False):
            with self.subTest(there=there):
                self.given = []
                self.start()
                self.ends = [unseen if there else (lambda: setattr(self.special, "hp", 0.), unseen), CAUGHT]
                self.catcher.look(self.world.state())
                self.catcher.clear()
                one = self.task.catches[-1]
                self.assertEqual(("caught", 2, 2) if there else ("unsure", 1, 1), (one.how, one.thrown, len(self.given)), one.why)
                self.assertEqual("" if there else unseen.why, "" if there else one.why)
                self.ends = []

    def test_told_not_to_walk_up_again(self):
        """上一回因为把握不大走近过、没投成：下一回告诉快手从远处投。"""
        self.start()
        self.ends = [replace(NOT_SEEN, how="escaped", why="停得比它高了约 9 米，看下去太陡，没有投。", timid=True, reached=True), CAUGHT]
        self.catcher.look(self.world.state())
        self.catcher.clear()
        self.assertEqual([False, True], [one.more["bold"] for one in self.given])

    def test_one_look_without_a_position(self):
        """落好了地，动手前那一眼定位正好没认出来：等下一眼，不当场走开。"""
        for ride in (False, True):
            with self.subTest(ride=ride):
                self.given = []
                self.start(ride=ride)
                real, state, blind = self.port.room, self.port.state, [0]

                def room(at):
                    blind[0] = 2
                    return real(at)

                def seen():
                    blind[0] -= blind[0] > 0
                    return NS(**{**vars(state()), "located": False}) if blind[0] else state()
                self.port.room, self.port.state = room, seen
                self.ends = [CAUGHT]
                self.catcher.look(self.world.state())
                self.catcher.clear()
                self.assertEqual(("caught", 1), (self.task.catches[-1].how, len(self.given)), self.task.catches[-1].why)

    def test_thrown_from_the_saddle(self):
        self.start()
        (one,), _ = self.run_one(CAUGHT)
        got, = self.given
        self.assertEqual(("caught", True), (one.how, got.mounted))
        self.assertTrue(got.more["perch"] and got.more["riding"])
        self.assertEqual(capture_hands.ROAM_M, got.roam, "一个站位往前最多挪几米，抓的那一段自己数")
        (flat, up, _), = self.perched
        self.assertTrue(11. <= flat <= 18. and 2. <= up <= 6.5, self.perched)
        self.assertLessEqual(math.degrees(math.atan2(up, flat)), 27., "看下去不能太陡")
        self.assertEqual(capture_hands.Ways(ride=True), got.more["ways"], "只有这一条路用快做法")
        self.assertTrue(got.off, "动手之前那里已经封上了")
        self.assertEqual([], self.world.landed, "没落过地")
        self.assertEqual([], self.world.hands_up, "骑着的不用跑开")

    def test_comes_down_when_it_did_not_work(self):
        """骑着没投成的换个方向再来一回；还不成才落下去，站着的只来一回：四只都没成要多花十几分钟。"""
        self.start()
        (one,), _ = self.run_one(NOT_SEEN, NOT_SEEN, SHOOK_OFF, CAUGHT)
        self.assertEqual([True, True, False], [got.mounted for got in self.given])
        self.assertEqual("left", one.how)
        first, second = (side for _, _, side in self.perched[:2])
        self.assertGreater(abs((first - second + 180.) % 360. - 180.), 50., "换了个方向")
        self.assertEqual([1, 1, 2], self.legs_by[:3], "换方向是升高了直接挪过去的，没有另起一程；落地才又飞一程")
        self.assertTrue(any(way > 0 for way, _ in self.wings.lifts), "先升高再挪")

    def test_told_what_was_tried(self):
        self.start()
        (one,), _ = self.run_one(*[replace(NOT_SEEN, why="离它还有 32 米，太远了，没有投。请先走到它二十米以内，再来一次。")] * 3)
        self.assertEqual("停在半空试了 2 回、落地试了 1 回，都没抓成。离它还有 32 米，太远了，没有投。", one.why)

    def test_a_way_blocked_by_a_wall_is_not_taken(self):
        """人和它中间隔着墙、坡的方向不去；一处都没有就落地。"""
        wall = lambda x, z: [(0., 40.)] if x > -44. and x < -41. or abs(z - 12.) < 1. or abs(z) < 1. else []
        world = World()
        world.data = replace(world.data, solids=NS(intervals=wall))
        world.ground = port_tests.ExactGround(world.data, 15., None)
        self.start(world=world)
        self.run_one(CAUGHT)
        self.assertLess(self.world.at[0], -56., "只剩西边那一片看得见它")
        self.file.unlink()
        self.given, self.asides = [], []
        with patch.object(hunt_plan, "perches", return_value=[]):
            self.start()
            self.run_one(CAUGHT)
        self.assertEqual([False], [got.mounted for got in self.given])

    def test_one_place_that_cannot_be_reached_is_changed_for_another(self):
        self.start()
        real, tried = self.port._hover, []

        def hover(spot, near=False):
            tried.append(spot)
            return "落点前面有东西挡着，过不去" if len(tried) == 1 else real(spot, near)
        self.port._hover = hover
        self.run_one(CAUGHT)
        self.assertEqual((2, [True]), (len(set(tried)), [got.mounted for got in self.given]))

    def test_no_solids_to_ask_uses_the_old_way(self):
        """看不出中间挡没挡着：停在一块平地上空，远近高低还是那样。"""
        self.start()
        with patch.object(hunt_plan, "perches", return_value=None):
            self.run_one(CAUGHT)
        (flat, up, _), = self.perched
        self.assertTrue(9. <= flat <= 19. and 2. <= up <= 6., self.perched)

    def test_height_not_known_well_enough_comes_down(self):
        self.start()
        self.world.nav._exact_book = lambda: NS(value=self.world.z, sigma=9., anchor=lambda z, sigma: None)          # 踩了地也对不准的
        self.run_one(CAUGHT)
        self.assertEqual([False], [got.mounted for got in self.given])

    def test_looks_at_our_own_kibo_first(self):
        """一路骑着来的，没看到过「召出奇波」：找块清静的平地下来看一眼，收好了再骑上去；收不回来的不骑着投，也不站着投。"""
        self.start(stowed=False)
        self.run_one(CAUGHT)
        self.assertEqual([True], [got.mounted for got in self.given])
        (at, _), = self.world.landed
        self.assertGreater(min(dist(at, mob.at) for mob in self.world.living() + [self.special]), 35., "离哪一只都远")
        self.assertTrue(self.task._kibo_stowed)
        self.file.unlink()
        self.given, self.asides = [], []
        self.start(stowed=False)
        self.task._hint_text.return_value = "开启骑乘轮盘长按T唤回奇波Z"
        (one,), _ = self.run_one()
        self.assertEqual(("left", []), (one.how, self.given))
        self.assertIn("收不回来", one.why)
        self.assertEqual(1, len(self.world.landed), "在清静的地方就没收回来，不再落到它跟前去")

    def test_paused_for_long_while_hanging(self):
        """悬着的时候按了暂停、停了很久：继续以后还是骑着再来，先下来再看一眼自己的奇波（他可能召出来过）。"""
        self.start()
        (one,), _ = self.run_one((lambda: self.world.advance(900.), Outcome("left", "你按了暂停，已经停手。")), CAUGHT)
        self.assertEqual(("caught", [True] * 2), (one.how, [got.mounted for got in self.given]))
        self.assertEqual(1, len(self.world.landed))

    def test_both_ends_are_shut_when_it_walked_away(self):
        self.start()
        self.port.seen = lambda mark, since=0., seconds=0.: (-50., 6.)
        self.port.live = lambda mark: (20., 40.)
        self.ends = [NOT_SEEN]
        self.catcher._throw = Mock(side_effect=ValueError("到这里就行"))
        self.catcher.look(self.world.state())
        with patch.object(self.catcher, "_unseal"):
            self.catcher.clear()
        self.assertTrue(self.off() and self.off((20., 40.)))

    def test_no_quiet_place_leaves_it_alone(self):
        """不知道自己的奇波收没收好，又没有清静的地方看：不落到它跟前去，那一两秒就够自己的奇波冲上去。四十米的没有，二十五米的也行。"""
        self.start(stowed=False)
        with patch.object(route_catch, "QUIET_M", (900., 800.)):
            (one,), _ = self.run_one()
        self.assertEqual(("left", [], []), (one.how, self.given, self.world.landed))
        self.assertIn("清静的平地", one.why)
        self.asides = []
        self.start(stowed=False)
        with patch.object(route_catch, "QUIET_M", (900., 25.)):
            self.run_one(CAUGHT)
        self.assertEqual([True], [got.mounted for got in self.given])

    def spoils(self, times, how):
        """飞去它旁边的头几程，半路上出了什么事。"""
        real, left = self.port._fly, [how] * times

        def fly(place, label):
            why = real(place, label)
            if "特殊" in label and left:
                left.pop()()
            return why
        self.port._fly = fly

    def test_our_kibo_is_asked_about_again_when_we_get_there(self):
        """飞的半路重新召过坐骑、没看清，或者他切走过：先前看到的不算数了。以前只在起飞前问一次，照样骑着投，自己的奇波在外面会冲上去打它。"""
        for ride in (True, False):
            for times, thrown in ((1, 1), (9, 0)):
                self.file.unlink(missing_ok=True)
                self.given, self.asides, self.ends = [], [], []
                self.start(ride=ride)
                self.spoils(times, lambda: setattr(self.task, "_kibo_stowed", False))
                with self.subTest(ride=ride, times=times):
                    (one,), _ = self.run_one(*[CAUGHT] * thrown)
                    self.assertEqual(([ride] * thrown, "caught" if thrown else "left"), ([got.mounted for got in self.given], one.how), one.why)
                    quiet = [at for at, _ in self.world.landed if dist(at, self.special.at) > 35.]
                    self.assertEqual(len(self.world.landed), len(quiet) + (thrown and not ride), "没看清以前，不落到它跟前")
                    self.assertTrue(quiet)

    def test_a_pause_nobody_saw_on_the_way(self):
        """按了暂停又马上接着：飞的那一头没看到，可是他可能自己把奇波召出来过。从头再来，先下去看一眼。"""
        for ride in (True, False):
            self.file.unlink(missing_ok=True)
            self.given, self.asides = [], []
            self.start(ride=ride)
            self.spoils(1, lambda: setattr(self.task, "_pauses", 1))
            with self.subTest(ride=ride):
                (one,), _ = self.run_one(CAUGHT)
                self.assertEqual(("caught", [ride]), (one.how, [got.mounted for got in self.given]))
                self.assertGreater(dist(self.world.landed[0][0], self.special.at), 35.)

    def test_changing_sides_does_not_fly_at_it(self):
        """瞄准的快手把镜头转走、压低了，飞行那边不知道：以前照旧的朝向按前进，头几下朝它飞过去，还往下扎。"""
        for swing in (137., -90., 200., 45.):
            self.file.unlink(missing_ok=True)
            self.given, self.asides = [], []
            self.start()
            self.swing = swing
            self.run_one(NOT_SEEN, CAUGHT)
            with self.subTest(swing=swing):
                self.assertEqual([True, True], [got.mounted for got in self.given])
                self.assertEqual([1, 1], self.legs_by, "直接挪过去的")
                self.assertEqual(1, self.wings.levels, "往前按以前放平")
                near = min(math.hypot(dist(at, self.special.at), at[2] - 10.) for at in self.wings.path)
                self.assertGreater(near, 9.5)
                self.assertLess(max(dist(at, self.special.at) for at in self.wings.path), 19., "没有先飞远再折回来")
                (flat, up, _) = self.perched[1]
                self.assertTrue(11. <= flat <= 18. and 2. <= up <= 6.5, self.perched)

    def test_no_track_yet_goes_by_the_arrow(self):
        """飞行那边还没有航迹：转镜头的时候小地图箭头不跟着动，转过的度数要加在进去那一刻的朝向上。"""
        self.start()
        self.port.look, self.world.nav.direction = 350., MotionDirection()
        self.port.aimed(30.)
        self.assertEqual(20., self.world.nav.direction.yaw)

    def test_hanging_adds_up(self):
        """悬着一共瞄够了 ALOFT_S，不再骑着开新的一回：坐骑的力气没量过。"""
        self.start()
        self.run_one((lambda: self.world.advance(route_catch.ALOFT_S), NOT_SEEN), CAUGHT)
        self.assertEqual([True, False], [got.mounted for got in self.given])

    def test_touching_something_once_is_not_the_end(self):
        """降到站位的时候碰了一下，多半是高度推算差了几米，碰完已经校准：照新的高度再停一回，不另飞一程。连着两回才算停不住。"""
        for times, legs in ((1, 1), (2, 2)):
            self.file.unlink(missing_ok=True)
            self.given, self.asides = [], []
            self.start()
            self.world.fly, real = (lambda *args, fly=self.world.fly: (fly(*args), setattr(self.world, "z", 30.))[0]), self.wings.lift
            left = [1] * times

            def lift(way, seconds):
                hit = real(way, seconds)
                if way < 0 and left:                        # 还在上面就碰着了
                    left.pop()
                    self.world.z = 18.
                    return True
                return hit
            self.wings.lift = lift
            with self.subTest(times=times):
                self.run_one(CAUGHT)
                self.assertEqual((legs, [True]), (len(self.world.flown), [got.mounted for got in self.given]))
                self.assertLessEqual(self.perched[0][1], 6.5)

    def test_goes_by_the_last_look_when_only_the_middle_is_known(self):
        """2026-12-27 实机：标记只对到那一群正中，它其实站在离正中 13 米的另一处，落下去离它 32 米。最后一眼离开正中的，照最后一眼。"""
        self.start(ride=False)
        data = self.world.data
        raw = lambda x, z: dict(zip("xy", (v + off for v, off in zip(data.pixel(x, z), snap.ICON_PX))))
        home = {"id": 1, **dict(zip("xy", data.pixel(-50., 6.))), "ground": 10.}
        mark = lambda *at, **more: dict(snap={**home, **more}, **raw(*at))
        near = lambda want, got: self.assertTrue(dist(want, got) < .2, (want, got))
        self.port.spots = tuple(replace(spot, stands=((-50., 0., 10.),)) for spot in self.port.spots)
        near((-50., 6.), self.port.place(mark(-48.5, 7.)))                   # 图标就停在正中
        near((-50., 19.), self.port.place(mark(-50., 19.)))
        near((-50., 6.), self.port.place(mark(-50., 19., stand=[*data.pixel(-50., 6.), 10.])))         # 看得出站在哪的照站位
        self.assertIsNone(self.port.place(mark(-50., 19.))[2], "那里没有站位，多高不知道，照地面算")
        self.assertEqual(10., self.port.place(mark(-50., 3.))[2], "就在一个站位旁边")
        high = self.port.too_high(mark(-50., 19., ground=40.))
        self.assertIn("够不着", high, "飘多高还是照登记的")
        self.world.marks = lambda region=None, real=self.world.marks: [{**row, "snap": home} for row in real()]
        self.special.at = (-50., 19.)
        self.world.advance(.1)
        self.run_one(CAUGHT)
        self.assertLessEqual(self.given[0].far, 21.)
        near((-50., 6.), self.given[0].place)

    def test_too_close_to_a_ring_from_this_side(self):
        """停的这一处离首领的圈太近、不敢往前挪：换个方向，不是就此不抓。它自己走进圈里的照旧不去。"""
        self.start()
        asked = []
        self.port.room = lambda at: (asked.append(at), (6., "它在首领的地盘边上，再走近会把首领惹过来，没有抓。") if len(asked) == 1 else (28., ""))[1]
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual(("caught", [True], 2), (one.how, [got.mounted for got in self.given], len(asked)))
        self.file.unlink()
        self.given, self.asides = [], []
        self.start()
        self.port.room, asked = (lambda at: (asked.append(at), (0., "它在首领的地盘边上。"))[1]), []
        (one,), _ = self.run_one()
        self.assertEqual(("left", 3), (one.how, len(asked)), "两个方向，落地再问一回")
        self.assertIn("首领", one.why)

    def test_the_last_heading_is_not_kept(self):
        """算方向的时候出错：不留着上一回的朝向，不然再飞近会算错地方。"""
        self.start()
        self.port.look, self.port.hung = 90., True
        self.port.state = Mock(side_effect=ValueError("认不出"))
        with self.assertRaises(ValueError):
            self.port.facing((0., 0.))
        self.assertIsNone(self.port.look)

    def lifted(self, high):
        """登记的站位比地面高这么多：站在石台上、飞着的。"""
        home = lambda mark, port=self.port: (*(at := port.data.world(*snap.where(mark["x"], mark["y"], mark["snap"]))), float(port.data.surface.at(*at)) + high)
        self.enterContext(patch.object(self.port, "_home", home))

    def test_one_up_in_the_air_is_thrown_at_from_the_saddle(self):
        """2026-12-27 实机：飞着的那只离地 11 米，软件说够不着没去；首席停在离它 14 米、比它高几米的地方，一张就中。骑着投不用落地，照它的高度停。"""
        for high in (11., 31.):
            self.file.unlink(missing_ok=True)
            self.given, self.asides = [], []
            self.start()
            self.lifted(high)
            with self.subTest(high=high):
                (one,), _ = self.run_one(CAUGHT)
                self.assertEqual(("caught", [True], []), (one.how, [got.mounted for got in self.given], self.world.landed), one.why)
                (flat, up, _), = self.perched
                self.assertTrue(11. <= flat <= 18. and high + 2. <= up <= high + 6.5, self.perched)
        self.file.unlink()
        self.given, self.asides = [], []
        self.start()
        self.lifted(11.)
        (one,), _ = self.run_one(NOT_SEEN, NOT_SEEN, CAUGHT)
        self.assertEqual(("left", [True] * 2, []), (one.how, [got.mounted for got in self.given], self.world.landed), "落下去够不着：两个方向都不成就留给他，不落地")
        self.assertEqual("停在半空试了 2 回，都没抓成。转了几圈都没看到它。", one.why)

    def test_one_in_the_air_that_moved_is_still_in_the_air(self):
        """飞着的挪了地方：再飞近的时候还照它离地那么高停，不停到它脚底下去。"""
        self.start()
        self.lifted(11.)
        self.port.seen = lambda mark, since=0., seconds=0.: (-50., 6.)
        self.port.facing = lambda at: setattr(self.port, "look", self.world.yaw)
        ends = [lambda: replace(NOT_SEEN, away=(70. - self.world.yaw, 33.)), lambda: CAUGHT]
        self.ends = Ends(ends)
        self.catcher.look(self.world.state())
        self.catcher.clear()
        self.assertEqual([True, True], [got.mounted for got in self.given])
        self.assertTrue(all(13. <= up <= 17.5 for _, up, _ in self.perched), self.perched)

    def test_nowhere_to_hang_near_one_up_in_the_air(self):
        self.start()
        self.lifted(11.)
        with patch.object(hunt_plan, "perches", return_value=[]):
            self.assertIn("够不着", self.catcher._not_going(self.world.marks()[0]).why)
        self.assertIsNone(self.catcher._not_going(self.world.marks()[0]))
        with patch.object(hunt_plan, "perches", return_value=None):
            self.run_one(CAUGHT)
        self.assertTrue(13. <= self.perched[0][1] <= 17.5, "看不出中间挡没挡着的，也照它的高低停")
        self.file.unlink()
        self.asides = []
        self.start(ride=False)
        self.lifted(11.)
        (one,), _ = self.run_one()
        self.assertIn("够不着", one.why)

    def test_one_by_the_edge_of_a_town(self):
        """2026-12-27 实机：弗利斯城边那只，「去这里」会停到二十米外的城外，从那里抓到了；这里却说在城里、不去。
        它站的地方不许落，旁边城外停得住、看得见它的，就骑着从那里投；一直不落下去。城里头、四周都不许去的照旧不去。"""
        for far, goes in ((-58., True), (-64., True), (-69., True), (-75., False)):         # 城墙离它 8、14、19、25 米
            self.file.unlink(missing_ok=True)
            self.given, self.asides = [], []
            self.zones = [NS(contains=lambda p, far=far: World().data.world(*p)[0] > far, town=True)]
            self.start()
            with self.subTest(far=far):
                (one,), _ = self.run_one(*[NOT_SEEN, CAUGHT] * goes)
                self.assertEqual([], self.world.landed)
                self.assertTrue(all(got.roam == capture_hands.PERCH_M for got in self.given), "一共只往里挪这么几米，退过也不重新算")
                if goes:
                    self.assertTrue(self.given and all(got.mounted and got.at[0] <= far + 3. for got in self.given), [got.at for got in self.given])
                else:
                    self.assertIn("在城里", one.why)
        self.ends = []

    def test_only_a_town_has_room_to_go_in(self):
        """不许飞的地方有好几种。城区边上留了四十米，停在外面往里挪几米没事；岩壁、村落、单独的房子只留了二十来米，以前就在那里卡死过，照旧不去。
        又在城边、又在首领圈里的，也不去。认不出镜头朝哪边的，问不了前面有没有东西，不往前挪。"""
        east = lambda p: World().data.world(*p)[0] > -58.
        for name, town, bosses, goes in (("岩壁", False, [], False), ("首领圈里", True, [World().data.pixel(-50., 6.)], False), ("城边", True, [], True)):
            self.zones, self.bosses, self.radius = [NS(contains=east, town=town)], bosses, 5.
            self.start()
            with self.subTest(name):
                self.assertEqual(goes, self.catcher._not_going(self.world.marks()[0]) is None)
        self.port.facing = Mock(side_effect=ValueError("认不出"))
        self.run_one(CAUGHT)
        self.assertEqual([0.], [got.roam for got in self.given])

    def test_it_never_goes_deep_into_a_town(self):
        """从停的地方往城里挪，最多十八米；退出来的不受影响。"""
        self.zones = [NS(contains=lambda p: World().data.world(*p)[0] > 0., town=True)]
        self.start()
        port, self.port.hung, self.port.look, self.port.hung_at, self.world.z = self.port, True, 90., (-4., 0.), 20.
        self.assertTrue(17. <= port.glide(0., (0., 0.), 40.) <= 18.)
        self.assertTrue(7. <= port.glide(0., (0., 10.), 40.) <= 8.)
        self.assertEqual(20., port.glide(180., (0., 10.), 20.))
        self.zones[0].town = False
        self.assertEqual(4., port.glide(0., (0., 0.), 40.))

    def test_how_far_we_can_back_off(self):
        """悬着往后退以前，照地形、障碍、不许去的地方算退得了几米：抓的那一段看不到小地图。went 是照进去时的镜头方向说的往右、往前。"""
        self.start()
        data = self.world.data
        wall = replace(data, solids=NS(intervals=lambda x, z: [(0., 40.)] if x > 10. else []))
        port, self.port.hung, self.port.look, self.port.hung_at, self.world.z = self.port, True, 270., (0., 0.), 20.           # 镜头朝西，往后退是往东
        self.assertEqual(9., port.glide(180., (0., 0.), 9.))
        port.data = wall
        self.assertTrue(7. <= port.glide(180., (0., 0.), 20.) <= 9., "离墙还空着两米")
        self.assertEqual(20., port.glide(0., (0., 0.), 20.), "往前是往西")
        self.assertTrue(17. <= port.glide(180., (0., 10.), 20.) <= 19., "先往前（西）挪了十米的，退得了的也多十米")
        self.assertTrue(12. <= port.glide(180., (0., 5.), 20.) <= 14.)
        port.data = data
        port.land = replace(port.land, shut=lambda x, z: "那里在首领的地盘里" if x > 6. else "")
        self.assertTrue(5. <= port.glide(180., (0., 0.), 20.) <= 6.)
        self.world.z = 11.
        self.assertEqual(0., port.glide(0., (0., 0.), 20.), "离地太近，一动就蹭着")
        self.world.z = 13.
        self.assertEqual((20., 0.), (port.glide(0., (0., 0.), 20.), port.glide(0., (0., 0.), 20., 2.)), "里面挪过、高低说不准的，照低的那头也要空着")
        self.world.z = 20.
        self.world.nav._exact_book = lambda: NS(value=20., sigma=9.)
        self.assertIsNone(port.glide(0., (0., 0.), 20.), "自己有多高说不准")
        port.look = None
        self.assertIsNone(port.glide(0., (0., 0.), 20.))
        port.data = replace(data, solids=None)
        self.assertIsNone(port.glide(0., (0., 0.), 20.))

    def test_height_is_less_sure_after_moving_about_in_there(self):
        """在星结界面里平着挪过：高低可能差了几米，记进高度的误差，出来以后不贴着地飞。没挪过的不记。"""
        self.start()
        told = []
        self.world.nav._exact_book = lambda: NS(value=self.world.z, sigma=1., disturb=told.append)
        self.port.look = 0.
        self.port.aimed(10.)
        self.port.aimed(10., 1.8)
        self.assertEqual([1.8], told)

    def test_another_one_seen_before_is_not_forgotten(self):
        """上一回看到过旁边另有一只，或者小地图上它旁边另有一条没了结的标记：下一回挣脱出来没名字的，不能就当是它。"""
        self.start()
        self.run_one(NOT_SEEN, replace(NOT_SEEN, paired=True), NOT_SEEN)
        self.assertEqual([False, False, True], [got.more["paired"] for got in self.given])
        for hp, paired in ((1., True), (None, False)):
            self.file.unlink(missing_ok=True)
            self.given, self.asides, self.ends = [], [], []
            self.start()
            if hp:
                self.world.put("xysg:0", at=(-62., 6.))
                self.world.advance(.1)
            self.ends = [NOT_SEEN] * 9
            self.catcher.look(self.world.state())
            self.catcher.clear()
            self.assertEqual(paired, self.given[0].more["paired"])
        self.ends = []

    def test_a_place_it_cannot_tell_is_tried_from_the_other_side(self):
        """说站位不对、可是说不出它现在在哪的：换的还是同一个站位，等于白来两遍。照旧算一回，换到另一边。说得出、挑出来的却还是刚才那一处的，也换一边。"""
        self.start()
        self.run_one(*[replace(NOT_SEEN, restand=True)] * 3)
        self.assertEqual([True, True, False], [got.mounted for got in self.given])
        self.assertGreater(dist(self.given[0].at, self.given[1].at), 10.)
        self.file.unlink(missing_ok=True)
        self.given, self.asides = [], []
        self.start()
        self.port.facing = lambda at: setattr(self.port, "look", self.world.yaw)
        here = lambda: (math.degrees(math.atan2(-50. - self.world.at[0], 6. - self.world.at[1])) - self.world.yaw, math.hypot(dist(self.world.at, (-50., 6.)), self.world.z - 10.))
        blocked = lambda: replace(NOT_SEEN, why="前面有东西挡着。", restand=True, away=here(), below=self.world.z - 10.)
        self.ends = Ends([blocked, lambda: CAUGHT])
        self.catcher.look(self.world.state())
        self.catcher.clear()
        self.assertGreater(dist(self.given[0].at, self.given[1].at), 10., "站位没变就换一边")

    def test_a_better_place_to_hang_is_not_counted(self):
        """抓的那一段说站位不对（它在脚底下没地方退、比它高太多）：照量到的地方换个站位，不占回数，最多两次；停的高低照它低几米算。"""
        self.start()
        self.port.seen = lambda mark, since=0., seconds=0.: (-50., 6.)
        self.port.facing = lambda at: setattr(self.port, "look", self.world.yaw)
        moved = Outcome("escaped", "停得比它高了约 9 米，看下去太陡，没有投。", restand=True, below=9., away=(0., 12.))
        spots = []

        def higher():
            spots.append((self.world.at, self.world.z))
            return moved
        self.ends = Ends([higher, higher, lambda: NOT_SEEN, lambda: NOT_SEEN, lambda: NOT_SEEN])
        self.catcher.look(self.world.state())
        self.catcher.clear()
        self.assertEqual([True] * 4 + [False], [got.mounted for got in self.given], "换站位的两次不算；半空两回、落地一回照旧")
        for (at, z), got in zip(spots, self.given[1:]):
            self.assertTrue(10. <= dist(at, got.at) <= 32.)
        self.assertEqual(2, sum("restand" in row for row in self.rows()))
        self.assertIn("转了几圈", self.task.catches[0].why)

    def test_lower_by_what_it_measured(self):
        """量到它比我们低几米：平着多远照这个算，它在多高也照这个算，不照地面猜。算到地底下去的不信。"""
        self.start()
        self.world.at, self.world.z, self.port.hung, self.port.look = (0., 0.), 30., True, 90.
        x, z, feet = self.port.toward((0., 15.), below=12.)
        self.assertEqual((9., 18.), (round(x, 3), round(feet, 3)))
        self.assertEqual(10., self.port.toward((0., 30.), below=25.)[2])

    def test_ride_off_stays_on_the_ground(self):
        self.start(ride=False)
        self.run_one(CAUGHT)
        self.assertEqual([False], [got.mounted for got in self.given])

    def test_goes_nearer_by_what_it_measured(self):
        """2026-12-27 实机：停下来量出它在 32 米外（它走开了），当场放弃。照镜头转过的角度和米数算它在哪，再飞近，不占回数，最多两次。"""
        self.start()
        self.special.at = (-50., 6.)

        def strays(metres=33., to=70.):
            """它走开了，标记还写着老地方；转过去量到的方向、米数。"""
            def go():
                self.special.at = self.world.at[0] + metres * math.sin(math.radians(to)), self.world.at[1] + metres * math.cos(math.radians(to))
                self.world.signs = lambda: []
            return go
        far = replace(NOT_SEEN, why="离它还有 33 米，太远了，没有投。请先走到它二十米以内，再来一次。")
        self.port.seen = lambda mark, since=0., seconds=0.: (-50., 6.)
        self.port.facing = lambda at: setattr(self.port, "look", self.world.yaw)

        def away(to):
            return replace(far, away=(to - self.world.yaw, 33.))
        ends = [lambda: (strays(to=70.), away(70.)), lambda: (strays(to=200.), away(200.)), lambda: (lambda: None, CAUGHT)]
        self.ends = Ends(ends)
        self.catcher.look(self.world.state())
        self.catcher.clear()
        (one,) = self.task.catches
        self.assertEqual(("caught", [True] * 3), (one.how, [got.mounted for got in self.given]))
        for flat, up, _ in self.perched[1:]:
            self.assertTrue(9. <= flat <= 19., self.perched)
        self.assertEqual([33, 33], [row["nearer"] for row in self.rows() if "nearer" in row])

    def test_gives_up_after_two_times_nearer(self):
        self.start()
        self.port.seen = lambda mark, since=0., seconds=0.: (-50., 6.)
        self.port.facing = lambda at: setattr(self.port, "look", 0.)
        (one,), _ = self.run_one(*[replace(NOT_SEEN, away=(0., 34.))] * 5)
        self.assertEqual(5, len(self.given), "飞近的两次不算；半空两回、落地一回照旧")
        self.assertIn("又飞近了 2 次，还是离着 34 米，没追上。", one.why)

    def test_the_minimap_says_where_it_is_now(self):
        """标记写的是它住的地方。小地图上看到它已经走远的，不进星结界面，先飞近。"""
        self.start()
        self.port.seen = lambda mark, since=0., seconds=0.: (-50., 6.)
        self.world.on_tick = lambda: self.world.flown and setattr(self.special, "at", (-20., 40.))
        self.world.latest = lambda mark: tuple(v + off for v, off in zip(self.world.data.pixel(*self.special.at), snap.ICON_PX))
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual(("caught", 1), (one.how, len(self.given)))
        self.assertLess(self.perched[0][0], 19.)
        self.assertTrue(any("nearer" in row for row in self.rows()))

    def test_where_a_measured_one_stands(self):
        """斜着量的米数换成平着的：照我们多高、那头的地多高。"""
        self.start()
        self.world.at, self.world.z, self.port.hung, self.port.look = (0., 0.), 30., True, 90.
        x, z, ground = self.port.toward((0., 25.))
        self.assertAlmostEqual(math.hypot(25. ** 2 - 20. ** 2) ** .5, x, delta=1.)
        self.assertAlmostEqual(0., z, delta=.1)
        self.assertEqual(10., ground)
        self.port.look = None
        self.assertIsNone(self.port.toward((0., 25.)), "不知道镜头朝哪边就不算")

    def test_the_card_is_picked_by_what_lives_there(self):
        """几级照资料：上次看到的世界等级；看清过真的等级，就照它认现在第几档。"""
        self.start()
        self.port.spots = tuple(replace(spot, levels=((2, 57), (3, 68), (6, 95))) for spot in self.port.spots)
        with patch("src.kibo.channel.work.saved_tiers", return_value={"新芽山谷": {"level": 6}}):
            self.assertEqual(([KIND], 95), self.port.expects((-50., 6.)))
            self.run_one(replace(NOT_SEEN, level=56), CAUGHT)
            self.assertEqual([(6, 95), (2, 57)], [(got.more["tier"], got.more["expect"][1]) for got in self.given])
        with patch("src.kibo.channel.work.saved_tiers", return_value={}):
            self.port.levels = {}
            self.assertEqual((0, None), (self.port.tier(), self.port.expects((-50., 6.))))

    def test_where_it_is_from_here(self):
        """落地以后照地图告诉抓的那一段它在哪边。"""
        self.start(ride=False)
        self.run_one(CAUGHT)
        self.assertIsNotNone(self.given[0].facing)
        self.assertLessEqual(abs(self.given[0].facing), 180.)

    def test_not_knowing_where_it_is_does_not_stop_us(self):
        """算方向的时候出错：这时候还没进星结界面，不能说成「人还在里面」，照旧去抓，转着找。"""
        self.start(ride=False)
        self.port.facing = Mock(side_effect=ValueError("认不出朝哪边"))
        (one,), fine = self.run_one(CAUGHT)
        self.assertEqual(("caught", True), (one.how, fine))
        self.assertIsNone(self.given[0].facing)


class Here:
    """自己点「抓眼前这一只」的那个人：悬在半空，按 W 往镜头那边挪，Ctrl 降、空格升。坐骑比算的快 fast 倍。"""

    def __init__(self, data, it, *, at=(0., 0.), z=24., view=0., fast=1., wall=None):
        self.data, self.it, self.at, self.z, self.view, self.fast, self.wall = data, it, at, z, view, fast, wall or (lambda x, z: False)
        self.keys, self.path, self.lost, self.icon, self.mounted = [], [(*at, z)], False, True, True
        self.task = None

    def here(self):
        x, y = self.data.pixel(*self.at)
        return None, None if self.lost else NS(region="xysg", x=x, y=y, m_per_px=self.data.scale, view=self.view, fix=True, mounted=self.mounted)

    def marks(self, region=None):
        x, y = self.data.pixel(*self.it[:2])
        return [dict(id="它", region="xysg", x=x + snap.ICON_PX[0], y=y + snap.ICON_PX[1])]

    def latest(self, mark_id):
        mark = self.marks()[0]
        return (mark["x"], mark["y"]) if self.icon else None

    def key(self, name, hold=.05):
        self.keys.append(name)
        far = min(20. * hold ** 2, 9. * hold) * (self.fast if name == "w" else min(self.fast, 1.04))          # 升降的快慢量过，差得少
        for _ in range(20):
            step = {"w": (far / 20 * math.sin(math.radians(self.view)), far / 20 * math.cos(math.radians(self.view)), 0.), "ctrl": (0., 0., -far / 20), "space": (0., 0., far / 20)}[name]
            to = self.at[0] + step[0], self.at[1] + step[1]
            if not self.wall(*to):
                self.at, self.z = to, self.z + step[2]
            self.path.append((*self.at, self.z))

    def flat(self, hands, cards, right=0., level=True):
        self.view = (self.view + right) % 360.
        return True

    def sleep(self, seconds):
        pass

    def say(self, text):
        pass


class HereTests(Bench):
    """自己点「抓眼前这一只」的站位、退路（route_catch.HerePort）：没有飞行那一套，只看小地图、照量到的它低几米算。"""

    def setUp(self):
        super().setUp()
        self.book = None
        self.enterContext(patch.object(KiboRouteTask, "_boss_points", lambda asked, region: self.bosses))

    def port(self, *, height=lambda x, z: x * 0. + 10., solids=lambda x, z: [], **more):
        data = replace(port_tests.GroundTests.land(height, solids=lambda x, z: []), solids=NS(intervals=solids))
        self.man = man = Here(data, **more)
        self.enterContext(patch.object(capture_hands, "_here", man.here))
        self.enterContext(patch.object(capture_hands, "_flat", man.flat))
        return route_catch.HerePort(man, man.here()[1], data, man)

    def away(self, port, head=.8, **more):
        """照真的样子报它在哪：镜头往右转了几度、斜着几米、低几米。标记在头顶上，比它脚下高 head 米。"""
        man = self.man
        flat, low = dist(man.at, man.it[:2]), man.z - 10. - head
        turned = math.degrees(math.atan2(man.it[0] - man.at[0], man.it[1] - man.at[1])) - port.look
        return Outcome("escaped", "停得比它高了约 14 米，看下去太陡，没有投。", away=(turned, round(math.hypot(flat, low))), below=round(low, 1), restand=True, **more)

    def test_it_moves_to_where_it_can_throw(self):
        """2026-12-31 实机：悬在它头顶十三米（212447）、停在二十九、三十六米外（212741、212823）。挪到平着十几米、高几米的地方。"""
        for it, z in (((3., 5.), 24.), ((0., 1.), 23.), ((20., 20.), 22.), ((-25., 22.), 26.)):
            for fast in (.8, 1., 1.45):
                port = self.port(it=it, z=z, view=70., fast=fast)
                with self.subTest(it=it, fast=fast):
                    facing = port.start()
                    self.assertAlmostEqual(math.degrees(math.atan2(*it)) % 360., (facing + 70.) % 360., delta=1.)
                    port.rise(facing, (0., 0.), dist((0., 0.), it), z - 10. - .8)
                    self.assertEqual("", port.restand((), self.away(port)))
                    gap, high = dist(self.man.at, it), self.man.z - 10.
                    self.assertTrue(10. <= gap <= 19., gap)
                    self.assertTrue(1.5 <= high <= 10., high)
                    self.assertLess(math.degrees(math.atan2(high, gap)), 35.)
                    self.assertTrue(set(self.man.keys) <= {"w", "ctrl", "space"})

    def test_only_a_plate_was_seen(self):
        """没看到米数、只看到名牌的：低几米是估的，少降几米。"""
        for before in (False, True):                        # before：早先看到过米数、后来那一眼只有名牌：一样照估的算
            port = self.port(it=(0., 2.), z=20.)
            port.start()
            self.assertIsNone(port.z)
            if before:
                port.rise(0., (0., 0.), 2., 8.)
            with self.subTest(before=before):
                self.assertEqual("", port.restand((), replace(self.away(port), below=8., rough=True)))
                self.assertEqual(port.VAGUE_M, port.doubt)
                self.assertGreater(self.man.z, 17.)

    def test_the_mark_floats_above_its_head(self):
        """标记、名牌在头顶上，不在脚下：高出 0.8、2、3.5 米的都不能停低了，也不能停得太陡。"""
        for head in (.8, 2., 3.5):
            port = self.port(it=(3., 5.), z=24.)
            port.start()
            port.rise(0., (0., 0.), 6., 14. - head)
            with self.subTest(head=head):
                self.assertAlmostEqual(24., port.z, delta=1.6)
                self.assertEqual("", port.restand((), self.away(port, head)))
                high = self.man.z - 10.
                self.assertTrue(2.8 <= high <= 8., high)
                self.assertLess(math.degrees(math.atan2(high, dist(self.man.at, self.man.it))), 35.)

    def test_not_into_the_city(self):
        """自己点的站在城边：一步都不往城里挪。跑图路上那一份照旧许往里十八米。"""
        self.zones = [NS(contains=lambda p: World().data.world(*p)[1] < -4., town=True)]
        port = self.port(it=(0., 6.), z=24.)
        port.start()
        for known in (False, True):
            if known:
                port.rise(0., (0., 0.), 6., 13.)
            with self.subTest(known=known):
                self.assertLessEqual(port.glide(180., (0., 0.), 18.), 4.)
        self.assertEqual((0., route_catch.DEEP_M), (route_catch.HerePort.DEEP, RoutePort.DEEP))

    def test_off_the_mount(self):
        """换站位以前、挪到一半、升降以前从坐骑上掉下来了：一个键都不再按，说清楚。认不出骑没骑的照旧。"""
        for after, keys in ((0, 0), (1, 1), (2, 2)):
            port = self.port(it=(20., 20.))
            port.start()
            end, key = self.away(port), self.man.key
            self.man.mounted = after > 0
            self.man.key = lambda *args, key=key, after=after: (key(*args), setattr(self.man, "mounted", len(self.man.keys) < after))
            with self.subTest(after=after):
                self.assertIn("不在坐骑上", port.restand((), end))
                self.assertEqual(keys, len(self.man.keys))
        port = self.port(it=(0., 3.), z=30.)
        port.start()
        port.z, self.man.mounted = 30., False
        self.assertIn("不在坐骑上", port._sink(15.))
        self.assertEqual([], self.man.keys)
        self.man.mounted = None
        self.assertEqual("", port._sink(15.))

    def test_the_camera_on_the_map_lags(self):
        """转完镜头，小地图上那块扇形慢一两拍才跟过来：转之前拍的不算，等到新的再说转没转到。一直没有新的才停。"""
        for lag, moves in ((1, True), (3, True), (99, False)):
            port, clock = self.port(it=(20., 20.)), [1000.]
            man, old = self.man, [None, 0, 0.]
            see, flat = man.here, man.flat

            def turn(*args, man=man, old=old, flat=flat, lag=lag, clock=clock):
                old[:] = man.view, lag, clock[0]
                return flat(*args)

            def here(old=old, see=see, clock=clock):
                state = see()[1]
                state.view_at = clock[0]
                if old[1]:
                    old[1] -= 1
                    state.view, state.view_at = old[0], old[2]
                return None, state
            man.sleep = lambda seconds, clock=clock: clock.__setitem__(0, clock[0] + seconds)
            with self.subTest(lag=lag), patch.object(capture_hands, "_here", here), patch.object(capture_hands, "_flat", turn), patch.object(route_catch.time, "time", lambda clock=clock: clock[0]):
                port.start()
                why = port.restand((), self.away(port))
                self.assertEqual(moves, why == "", why)
                self.assertEqual(moves, bool(man.keys))

    def test_it_waits_for_the_place_it_moved_to(self):
        """刚往旁边挪开过：小地图给的还是挪以前的位置，照它算退路会退进墙里。等到新的；一直没有就当不知道自己在哪。"""
        wall = lambda x, z: [(0., 60.)] if z < -24. else []
        for late, known in ((2, True), (99, False)):
            port, clock = self.port(it=(0., 3.), solids=wall), [1000.]
            man, left = self.man, [late]
            see = man.here
            man.at = (0., -14.)

            def here(left=left, see=see, man=man):
                left[0] -= 1
                state = see()[1]
                state.fix_at = 990. if left[0] >= 0 else 1000.5
                if left[0] >= 0:
                    state.x, state.y = man.data.pixel(0., 0.)
                return None, state
            with self.subTest(late=late), patch.object(capture_hands, "_here", here):
                facing = port.start(1000.)
                self.assertEqual(known, facing is not None)
                self.assertEqual(known, port.hung_at is not None)
                if known:
                    self.assertAlmostEqual(-14., port.hung_at[1], delta=.1)
                    port.rise(0., (0., 0.), 17., 12.)
                    self.assertLessEqual(port.glide(180., (0., 0.), 18.), 9.)
                else:
                    self.assertIsNone(port.glide(180., (0., 0.), 18.))

    def test_what_is_in_the_way(self):
        """中间有墙的方向不去，换一边；四面都有东西的一步不动；没说清它在哪、和小地图上对不上的也不动。"""
        def east(x, z):
            return [(0., 60.)] if 5. < x < 8. else []
        port = self.port(it=(0., 3.), solids=east)
        port.start()
        self.assertEqual("", port.restand((), self.away(port)))
        self.assertTrue(all(x < 4. for x, *_ in self.man.path))
        around = lambda x, z: [(0., 60.)] if 6. < math.hypot(x, z) < 9. else []
        port = self.port(it=(0., 3.), solids=around)
        port.start()
        self.assertIn("没有挪得过去", port.restand((), self.away(port)))
        self.assertEqual([], self.man.keys)
        port = self.port(it=(20., 20.))
        port.start()
        for end in (replace(self.away(port), below=None), replace(self.away(port), away=None), replace(self.away(port), away=(200., 28)), replace(self.away(port), below=27.)):
            with self.subTest(end=end):
                self.assertIn("说不准", port.restand((), end))
                self.assertEqual([], self.man.keys)

    def test_not_into_the_ground_of_a_boss(self):
        """首领的圈，外面再留十米，都不挪进去；站位也不挑在里面。"""
        boss, self.radius = (24., 0.), 8.
        self.bosses = [World().data.pixel(*boss)]
        port = self.port(it=(0., 3.))
        port.start()
        self.assertEqual("", port.restand((), self.away(port)))
        self.assertTrue(all(dist(boss, at[:2]) > 18. for at in self.man.path))
        port = self.port(it=(0., 3.))
        port.start()
        self.assertLessEqual(port.glide(90., (0., 0.), 20.), 6., "没量清高低的，也不往圈里挪")

    def test_it_loses_its_way(self):
        """挪到一半认不出人在哪、镜头没转过去、顶着东西不动的：马上停下，说为什么。"""
        port = self.port(it=(20., 20.))
        port.start()
        end, key = self.away(port), self.man.key
        self.man.key = lambda *args: (key(*args), setattr(self.man, "lost", True))
        self.assertIn("认不出自己在哪", port.restand((), end))
        self.assertEqual(["w"], self.man.keys)
        port = self.port(it=(20., 20.))
        port.start()
        self.man.flat = None
        with patch.object(capture_hands, "_flat", lambda *_: True):
            self.assertIn("镜头没转到", port.restand((), self.away(port)))
        self.assertEqual([], self.man.keys)
        port = self.port(it=(20., 20.), wall=lambda x, z: x > 2.)
        port.start()
        self.assertIn("挡着", port.restand((), self.away(port)))
        self.assertLessEqual(len(self.man.keys), 4)

    def test_an_old_look_at_the_map_does_not_count(self):
        """小地图慢一拍，给的还是挪以前的位置：等到新的才接着挪，不多按。一直没有新的就停下。"""
        port, now = self.port(it=(20., 20.)), [1000.]
        man, stale = self.man, [None, 0]
        see = man.here

        def slow():
            state = see()[1]
            if stale[1]:
                stale[1] -= 1
                return None, stale[0]
            state.fix_at = now[0]
            stale[0] = state
            return None, state
        key = man.key
        man.key = lambda *args: (key(*args), stale.__setitem__(1, lag))
        man.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
        with patch.object(capture_hands, "_here", slow), patch.object(route_catch.time, "time", lambda: now[0]):
            lag = 2
            port.start()
            self.assertEqual("", port.restand((), self.away(port)))
            self.assertTrue(10. <= dist(man.at, man.it) <= 19.)
            lag, man.at, man.z, port.sides = 99, (0., 0.), 24., []
            man.keys.clear()
            port.start()
            self.assertIn("认不出自己在哪", port.restand((), self.away(port)))
            self.assertEqual(1, man.keys.count("w"))

    def test_how_far_it_may_back_off(self):
        """没量清人有多高的：往坏里算，脚下平的才退；量清了的照跑图那一套问，头顶、脚下有东西也分得清。"""
        ledge = lambda x, z: np.where(z < -6., 14., 10.)
        port = self.port(it=(0., 3.), height=ledge, z=24.)
        port.start()
        self.assertIsNone(port.glide(180., (0., 0.), 12.), "后面的地高出四米，不知道自己多高：不退")
        self.assertEqual(12., port.glide(0., (0., 0.), 12.))
        port.rise(0., (0., 0.), 3., 11.)
        self.assertAlmostEqual(23., port.z, delta=.5)
        self.assertEqual(12., port.glide(180., (0., 0.), 12.), "量清了：高出它十来米，过得去")
        port.start()
        self.assertIsNone(port.z, "换过地方的从头量")

    def test_who_lives_there(self):
        port = self.port(it=(0., 3.))
        port.start()
        self.assertFalse(port.paired)
        self.assertEqual({"around", "expect", "paired"}, set(port.told()))
        two = self.man.marks()
        self.man.marks = lambda region=None: [*two, {**two[0], "id": "另一只"}]
        port.start()
        self.assertTrue(port.told()["paired"], "旁边另有一只：挣脱出来没了名字的，不能就当是它")


class BossTests(Bench):
    """首领的圈：人在星结界面里看不到小地图，走进去就是首领战。"""

    def ring(self, x, z, radius=60.):
        self.bosses, self.radius = [World().data.pixel(x, z)], radius

    def edge(self, at):
        return dist(at, World().data.world(*self.bosses[0])) - self.radius

    def test_it_walks_into_the_ring_after_we_land(self):
        """起飞前问的是老位置。落下来以后它自己走进了圈里：一张不投，人也不跟过去。"""
        self.ring(22., 6.)
        self.begin()
        self.world.on_tick = lambda: self.world.landed and setattr(self.special, "at", (-30., 6.))
        (one,), fine = self.run_one()
        self.assertEqual(("left", 0, [], True), (one.how, one.thrown, self.given, fine))
        self.assertIn("首领", one.why)
        self.assertEqual([], self.world.hands_up)
        self.assertFalse(self.off(), "没动过手，不用封")

    def test_it_walks_into_a_shut_place_after_we_land(self):
        """不是首领的圈也要再问：它走进了城里这种进不去的地方，一样不跟过去。"""
        self.begin()
        self.port.edge = lambda here: math.inf
        self.port.land = replace(self.port.land, shut=lambda x, z: "飞不进去的地方" if self.world.landed else "")
        (one,), fine = self.run_one()
        self.assertEqual(("left", 0, [], True), (one.how, one.thrown, self.given, fine))
        self.assertIn("它挪了地方", one.why)
        self.assertEqual([], self.world.hands_up)

    def test_asked_again_on_the_second_round(self):
        self.ring(22., 6.)
        self.begin()
        (one,), _ = self.run_one((lambda: setattr(self.special, "at", (-30., 6.)), SHOOK_OFF), CAUGHT)
        self.assertEqual(("left", 1, 1), (one.how, one.thrown, len(self.given)))
        self.assertIn("首领", one.why)

    def test_how_far_he_may_walk(self):
        """离领地边有多远就最多走多远，还要留一点：走多快是估的。没有首领的照旧。"""
        self.begin()
        self.run_one(CAUGHT)
        self.assertEqual(capture_hands.ROAM_M, self.given[0].roam)
        self.given, self.asides = [], []
        self.ring(26., 6.)
        self.begin()
        self.run_one(CAUGHT)
        got, = self.given
        self.assertTrue(got.far - capture_hands.NEAR_M <= got.roam < .8 * self.edge(got.at), (got.roam, got.far, self.edge(got.at)))

    def test_too_close_to_the_ring_to_walk_up_to_it(self):
        """走不到看得清它的地方，就不进星结界面白转。"""
        self.ring(22., 6.)
        self.begin()
        self.port.edge = lambda here: 6.
        (one,), fine = self.run_one()
        self.assertEqual(("left", [], True), (one.how, self.given, fine))
        self.assertIn("首领的地盘边上", one.why)

    def test_running_off_stops_short_of_the_ring(self):
        """抓完跑开，往哪边跑看不出来：离圈近的少跑一会儿。"""
        from src.kibo.battle import play
        ran = []
        self.enterContext(patch.object(play.Play, "retreat", lambda fight, seconds=25.: ran.append((seconds, self.world.at)) or True))
        self.begin()
        self.run_one(CAUGHT)
        self.given, self.asides = [], []
        self.ring(26., 6.)
        self.begin()
        self.run_one(CAUGHT)
        (free, _), (near, at) = ran
        self.assertEqual(25., free)
        self.assertLess(near * 5., self.edge(at))

    def flies(self, *ends):
        """飞的时候离首领最近有多近。"""
        gaps = []
        self.world.on_tick = lambda: self.world.mounted and gaps.append(self.edge(self.world.at))
        got = self.run_one(*ends)
        return min(gaps, default=math.inf), got

    def test_goes_round_a_boss_on_the_way(self):
        """首领正好在直线中间：先拐一下。正经航线绕开了它，断开以后这一段没人管。"""
        self.ring(-68., -28., 15.)
        self.begin()
        near, ((one,), fine) = self.flies(CAUGHT)
        self.assertEqual(("caught", True, 2), (one.how, fine, len(self.legs)))
        self.assertGreater(near, 0.)
        self.assertEqual([True, True], [direct for *_, direct in self.world.flown])

    def test_transfers_when_there_is_no_way_round(self):
        """拐不开的先传送：要说死，不然那边看人离得近，又改成照直飞。"""
        self.ring(-68., -28., 15.)
        self.begin()
        real, forced = route_catch.goto.around, []
        self.world.fly = lambda *args, real=self.world.fly: (forced.append(vars(self.task).pop("_backfill_relocate", False)), real(*args))[1]
        with patch.object(route_catch.goto, "around", lambda goal, here, door, allowed: None if here else real(goal, here, door, allowed)):
            (one,), _ = self.run_one(CAUGHT)
        self.assertEqual(("caught", [True], [False], 1), (one.how, forced, [direct for *_, direct in self.world.flown], len(self.legs)))

    def test_no_way_at_all(self):
        self.ring(-68., -28., 15.)
        self.begin()
        self.door = None
        with patch.object(route_catch.goto, "around", return_value=None):
            (one,), fine = self.run_one()
        self.assertEqual(("left", [], True), (one.how, self.world.flown, fine), "没离开过，原地接着飞")
        self.assertIn("首领", one.why)

    def breaks(self, *, again=()):
        """飞到一半助手断开。没飞成的，跑图那边叫下一程先传送：人就从传送点出发。again 里的第几程也断。返回每一程从哪出发、怎么飞。"""
        real, legs, down = self.world.fly, [], []
        self.helpers.side_effect = lambda task, ask=False: bool(down) and (down.clear() or True)

        def fly(region, point, label, direct):
            if len(legs) == 0 or direct or vars(self.task).get("_backfill_relocate"):
                if vars(self.task).pop("_backfill_relocate", False):
                    self.world.at = self.door
                legs.append((self.world.at, direct))
            if len(legs) in (1, *again):
                goal, start = self.world.data.world(point.x, point.y), self.world.at
                self.world.flown.append((label, goal, direct))
                self.world.at = tuple((a + b) / 2 for a, b in zip(start, goal))
                self.world.advance(1.)
                down.append(1)
                self.task._backfill_relocate = True
                return False, "输入助手没有回话"
            return real(region, point, label, direct)
        self.world.fly = fly
        return legs

    def test_the_way_is_worked_out_again_after_a_helper_broke(self):
        """照直飞不穿领地，助手断过以后要从传送点过去，那条线正好从首领头顶过：不能照原样重飞，要照新的出发点重新算。"""
        self.ring(10., 3., 15.)
        self.begin()
        legs = self.breaks()
        near, ((one,), fine) = self.flies(CAUGHT)
        self.assertEqual(("caught", True, 2), (one.how, fine, len(legs)))
        self.assertEqual([((-85., -60.), True), (self.door, False)], legs)
        self.assertEqual(2, len(self.legs), "第二程先拐一下")
        self.assertGreater(near, 0.)
        self.assertEqual(0, self.catcher.tired)
        source = Path(module.__file__).read_text(encoding="utf-8")                  # 外面那一层不能先照原样重飞一遍，它不知道从哪出发要绕
        self.assertRegex(source, r"_catcher_for\(nav, state, to_spot, aside")
        self.assertRegex(source, r"def to_spot\(region, point, label, direct\):[^\n]*\n(?: +\"\"\".*\"\"\"\n)? +return fly\(region, point, label, True, direct, mend=False\)")

    def test_a_helper_that_breaks_again_leaves_it_to_him(self):
        self.begin()
        legs = self.breaks(again=(2,))
        (one,), fine = self.run_one()
        self.assertEqual(("left", 2, 1, False), (one.how, len(legs), self.catcher.tired, fine), "只重来一次")

    def test_a_break_it_had_waited_out_itself_counts_too(self):
        """飞着的时候里面自己等过、已经接上了的：再问一声说没断，看的是接上的时刻。很早以前断过的不算。"""
        for fresh, flights in ((True, 2), (False, 1)):
            self.given, self.asides = [], []
            self.begin()
            self.task._helper_back_at, real = 5., self.world.fly

            def fly(*args):
                if self.world.flown:
                    return real(*args)
                self.world.flown.append(args)
                self.task._helper_back_at = 9. if fresh else 5.
                return False, "补飞受阻"
            self.world.fly = fly
            with self.subTest(fresh):
                (one,), _ = self.run_one(*[CAUGHT] * fresh)
                self.assertEqual(("caught" if fresh else "left", flights), (one.how, len(self.world.flown)))

    def test_a_helper_that_breaks_while_coming_down(self):
        """落地那几步抛出来的也一样：接上了就重来，不当成出了岔子。"""
        self.begin()
        real, down = self.port._land, []
        self.helpers.side_effect = lambda task, ask=False: bool(down) and (down.clear() or True)

        def land(*args):
            if len(self.world.flown) == 1:
                down.append(1)
                raise RuntimeError("输入助手没有回话")
            return real(*args)
        self.port._land = land
        (one,), fine = self.run_one(CAUGHT)
        self.assertEqual(("caught", 2, True), (one.how, len(self.world.flown), fine))

    def test_a_clear_line_is_left_alone(self):
        self.ring(40., 60., 15.)
        self.begin()
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual(("caught", 1, [True]), (one.how, len(self.legs), [direct for *_, direct in self.world.flown]))


class NotGoingTests(Bench):
    """不去的：当场说，没有断开、没有按键。"""

    def stays(self, word, how="left"):
        self.catcher.free = True
        self.catcher.look(self.world.state())                # 没抛 Spotted 就是没断开
        self.assertEqual((1, [], []), (len(self.task.catches), self.catcher.queue, self.asides))
        one, = self.task.catches
        self.assertEqual(how, one.how)
        self.assertIn(word, one.why)
        self.assertTrue(one.why.endswith("。"), one.why)
        self.assertEqual(([], []), (self.world.flown, self.world.hands_up))
        self.assertEqual([(one.mark, how)], self.world.notes)
        self.catcher.look(self.world.state())
        self.assertEqual(1, len(self.task.catches), "一只只说一次")
        return one

    def test_close_to_four_in_the_morning(self):
        for hour, minute, going in ((3, 54, True), (3, 55, False), (4, 9, False), (4, 10, True)):
            self.now = datetime(2030, 1, 1, hour, minute, tzinfo=BEIJING).timestamp()
            self.begin()
            with self.subTest(hour=hour, minute=minute):
                if going:
                    self.assertIsNone(self.catcher._not_going(self.world.marks()[0]))
                else:
                    self.stays("凌晨 4 点")

    def test_four_o_clock_comes_while_flying_there(self):
        """起飞的时候还没到点，落下来已经到了：不进星结界面。弹出来的月卡、奖励会盖住它。"""
        self.now = datetime(2030, 1, 1, 3, 54, tzinfo=BEIJING).timestamp()
        self.begin()
        fly = self.fly

        def late(*args):
            self.now = datetime(2030, 1, 1, 3, 56, tzinfo=BEIJING).timestamp()
            return fly(*args)
        self.port.fly = late
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual(("left", []), (one.how, self.given))
        self.assertIn("凌晨 4 点", one.why)

    def test_on_the_way_to_pick_things_up(self):
        """跑完图去捡蛋、捡宝箱的路上看到的：不去，当场说一声，只说一次。"""
        self.begin()
        self.catcher.busy = "去捡东西的路上，没有去抓。"
        self.stays("去捡东西的路上")
        self.assertEqual([], self.catcher.queue)

    def test_the_list_of_picked_cards_cannot_be_read(self):
        self.begin()
        self.picks = Picks(broken=True)
        self.stays(catch_cards.UNREAD)

    def test_its_card_is_all_gone(self):
        """亲眼看过已经没有的那种卡、刚去掉的那一条：明知投不了，不飞过去白落一趟。住着谁说不准的照去。"""
        gold = tuple(CARDS)[-1]
        mine = catch_cards.Pick(KIND, NAME, "", gold)
        for names, held, now, word in (([[NAME, 1.]], {tuple(CARDS)[0]: 5}, (mine,), "用完了"), ([[NAME, 1.]], {gold: 5}, (), "刚去掉或者换过"), ([[NAME, .6]], {tuple(CARDS)[0]: 5}, (mine,), ""),
                                       ([[NAME, 1.]], {gold: 5}, (mine,), ""), ([[NAME, .6]], {}, (mine,), "没有了")):
            self.picks = Picks((mine,))
            self.begin()
            self.catcher.purse.saw(held)
            self.picks = Picks(now)
            mark, = self.world.marks_.values()
            mark["snap"].update(kibo=names, sure=.9)
            self.world.signs = lambda: []
            with self.subTest(names=names, held=held, now=now):
                if word:
                    self.stays(word)
                else:
                    self.assertIsNone(self.catcher._not_going(self.world.marks()[0]))

    def test_no_cards_left_today(self):
        self.begin(per_day=0)
        self.stays("每天 0 张")

    def test_this_one_has_had_its_share_already(self):
        """上一趟在它身上用满了、没抓到的：账上记的编号后面还跟着是哪一种，照样要认得出，别白飞一趟。"""
        self.begin()
        mark, = self.world.marks()
        target = capture_plan.Target(f"{mark['id']}/{KIND}", KIND, NAME, "异色")
        for _ in range(3):
            self.catcher.purse.book.finish(self.catcher.purse.book.begin(tuple(CARDS)[0], target=target.id, code=KIND, kibo=NAME, special="异色", shown=.2), "escaped")
        self.stays("已经用了 3 张")

    def test_he_changed_his_mind_on_the_way(self):
        """卡用掉收不回来：半路改成不去抓的，马上算数。"""
        self.begin()
        self.task.config["发现后"] = "记录并继续"
        self.stays("改成了不去抓")
        self.begin()
        self.world.on_tick = lambda: self.world.landed and self.task.config.update({"发现后": "记录并继续"})
        self.given, self.asides = [], []
        (one,), fine = self.run_one()
        self.assertEqual(("left", [], True), (one.how, self.given, fine), "飞过去以后才改的也算")

    def test_the_nod_on_his_list_is_gone(self):
        """挂机单子上点的那一次头作废了：没去的不去，瞄着的当场停。位置照记。"""
        gone = "你收回了这张单子用卡的同意，不再投。"
        self.begin()
        with patch.object(self.catcher.purse, "off", return_value=gone):
            self.stays("收回了这张单子")
        self.begin()
        self.given, told = [], []

        def aiming():
            told.append(self.given[-1].halt())
            self.catcher.purse.off = lambda: gone
            told.append(self.given[-1].halt())
        (one,), fine = self.run_one((aiming, Outcome("left", "没抓成。", back=True)))
        self.assertEqual((["", gone], "left", 1, True), (told, one.how, len(self.given), fine))

    def test_every_kind_of_all_kibos_was_named(self):
        """「所有奇波」五样全点了：不知道住着哪几种也不用飞过去看。"""
        self.skips = Skips(every=ALL)
        self.begin()
        mark, = self.world.marks_.values()
        mark["snap"].pop("id")
        self.world.signs = lambda: []
        one = self.stays("所有奇波", "spared")
        self.assertNotIn("没看清", one.why)

    def test_every_kind_living_there_was_named(self):
        """对得准刷新点、住在那里的几种全都五样点全了，才不飞过去。只点了一部分、把握不够、资料没记全的，都过去看清。"""
        other = next(code for code in SPECIES if code != KIND)
        rows = Row(KIND, NAME, ALL), Row(other, SPECIES[other][0], ALL)
        both = [[NAME, .6], [SPECIES[other][0], .4]]
        for names, sure, named, stays in (([[NAME, 1.]], .9, rows[:1], True), ([[NAME, 1.]], .7, rows[:1], False), (both, .9, rows, True), (both, .9, rows[:1], False),
                                          ([[NAME, .6]], .9, rows, False), ([[NAME, 1.]], .9, (Row(KIND, NAME, frozenset({"闪光"})),), False)):
            self.skips = Skips(rows=named)
            self.begin()
            mark, = self.world.marks_.values()
            mark["snap"].update(kibo=names, sure=sure)
            self.world.signs = lambda: []                     # 别让假世界把它改回去
            with self.subTest(names=names, sure=sure, named=len(named)):
                if stays:
                    one = self.stays("你" if len(names) > 1 else "你点过名不抓", "spared")
                    self.assertEqual(NAME if len(names) == 1 else "", one.name)
                else:
                    self.assertIsNone(self.catcher._not_going(self.world.marks()[0]))

    def test_the_list_cannot_be_read(self):
        self.begin()
        self.skips = Skips(broken=True)
        self.stays("名单读不出来", "spared")

    def test_a_boss_a_town_is_near(self):
        """首领领地外面再多留十米。"""
        from src.kibo.boss_territory import DEFAULT_M
        pixel = World().data.pixel
        for bosses, zones, word in (([pixel(-50. + DEFAULT_M + 8., 6.)], [], "首领"), ([], [NS(contains=lambda p: True, town=True)], "城里"), ([], [NS(contains=lambda p: True, town=False)], "不能飞")):
            self.bosses, self.zones = bosses, zones
            self.begin()
            with self.subTest(word):
                self.stays(word)
        self.bosses, self.zones = [pixel(-50. + DEFAULT_M + 12., 6.)], []
        self.begin()
        self.assertIsNone(self.catcher._not_going(self.world.marks()[0]))

    def test_which_shut_places_are_a_town(self):
        """随软件带的那份禁飞区里，边上留得宽的只有城区；岩壁、村落、单独的房子留得窄。"""
        from src.kibo import no_go
        found = json.loads(no_go.BUNDLED.read_text(encoding="utf-8"))["fls"] + no_go.outer_buildings("fls") + no_go.outer_buildings("xysg") + no_go.DEFAULT["fls"]
        town = [spec for spec in found if no_go.Zone(spec, .3).town]
        self.assertEqual({("弗利斯城邦城区", 40)}, {(spec["name"], spec["margin_m"]) for spec in town})
        self.assertGreater(len(found), 8)

    def test_the_boss_itself_is_special(self):
        """能传送的首领也会出闪光、星彩、异色（主人 2026-12-30）：不去抓，说清楚它是首领、要先打掉血，不含糊地说在首领的地盘里、绕不开。
        没对准刷新点的、对到首领旁边普通奇波身上的，没有把握是首领：照旧。他点过名不抓的，照名单说。"""
        self.begin()
        mark, scale = self.world.marks()[0], World().data.scale
        x, y = self.world.data.pixel(-50., 6.)
        self.bosses = [(x, y)]
        snap = lambda metres=0., **more: {**mark, "snap": dict(id=7, x=x + metres / scale, y=y, sure=.97, kibo=[["铁鬃霸主", 1.]], **more)}
        told = self.catcher._not_going(snap())
        self.assertEqual(("left", "铁鬃霸主", "它是首领，要先打掉血才能抓，软件先不动手。"), (told.how, told.name, told.why))
        self.port.land = replace(self.port.land, shut=lambda *_: "那里在首领的地盘里")
        self.assertEqual("它是首领，要先打掉血才能抓，软件先不动手。", self.catcher._not_going(snap()).why)
        for other in (snap(10.5), {**mark, "snap": {"why": "旁边有 2 个刷新点分不清", "kibo": [["铁鬃霸主", .6]]}}, {**mark, "snap": None}):
            self.assertEqual("那里在首领的地盘里", self.catcher._not_going(other).why)
        self.catcher.tired = 99
        self.assertIn("它是首领", self.catcher._not_going(snap()).why, "卡用完了、前面没走成的，说的也是它是首领")
        from src.kibo.species_index import SPECIES
        self.catcher.tired, self.skips = 0, Skips(rows=(Row(next(code for code, row in SPECIES.items() if row[0] == "铁鬃霸主"), "铁鬃霸主", ALL),))
        self.assertEqual("spared", self.catcher._not_going(snap()).how)

    def test_it_floats_high_above_the_ground(self):
        """2026-12-24 实机：摩空球离地 31 米，落在正下方瞄了七十秒，一眼都没看到。够不着的不飞过去。"""
        self.begin()
        mark, port = self.world.marks()[0], self.port
        x, z = port.place(mark)[:2]
        ground = float(port.data.surface.at(x, z))
        for feet, goes in ((ground + 31., False), (ground + route_catch.HIGH_M + .5, False), (ground + route_catch.HIGH_M - .5, True), (ground, True), (None, True)):
            with self.subTest(feet=feet), patch.object(port, "_home", lambda mark, feet=feet: (x, z, feet)):
                told = self.catcher._not_going(mark)
                self.assertEqual(goes, told is None)
                if feet == ground + 31.:
                    self.assertIn("离地约 31 米高", told.why)
                    self.assertEqual("left", told.how)
        with patch.object(port, "_home", lambda mark: (x, z, ground)):
            self.assertIn("宝箱怪", self.catcher._not_going({**mark, "mimic": 102106}).why, "开出来的宝箱怪留给他自己抓")

    def test_a_map_without_the_same_terrain(self):
        self.begin()
        self.catcher.ports = {}
        self.stays("地形")

    def test_three_in_a_row_did_not_work_out(self):
        self.begin()
        self.catcher.tired = route_catch.TIRED
        self.stays("连着 3 只")

    def test_the_mount_is_hungry(self):
        self.begin()
        self.port.loop.stop("坐骑饱腹不足，请先喂一下坐骑")
        self.stays("喂一下坐骑。")

    def test_only_the_ones_seen_for_sure(self):
        """看准的条件和记下来那边一样：确认过、近处看准两眼、10 秒内还看得见、150 米以内。"""
        self.begin()
        self.world.signs = lambda: []
        mark, = self.world.marks_.values()
        for change in (dict(precise_hits=1), dict(review="历史零散命中"), dict(last=self.world.t - 11.), dict(x=mark["x"] + 151. / self.world.data.scale)):
            kept = dict(mark)
            mark.update(change)
            self.catcher.look(self.world.state())
            with self.subTest(change):
                self.assertEqual(((), [], set()), (self.task.catches, self.catcher.queue, self.catcher.met))
            mark.clear()
            mark.update(kept)
        self.catcher.look(NS(located=False, m_per_px=None, region=None, x=None, y=None))
        self.assertEqual([], self.catcher.queue)
        self.catcher.look(self.world.state())
        self.assertEqual(1, len(self.catcher.queue))


class MimicTests(Bench):
    """开出来的特殊宝箱怪（主人 2026-12-30）：选了「特殊的就抓」才去，用的还是这一套；捡宝箱的路上只放行它一只。"""
    CODE, NAME = mimics.CODE, "宝箱怪"

    def start(self, choice="catch", *, high=0., side=None, trip=True, **cards):
        self.choice, self.asides, self.given = choice, [], []
        self.begin(**cards)
        world, real = self.world, self.world.marks
        x, y = world.data.pixel(*self.special.at)
        spot = chest_book.Spot(102106, 1, "xysg", x, y, float(world.data.surface.at(*self.special.at)) + high, chest_book.MAYBE, "", True, side=side)
        done = lambda id: {"catch": {"how": how, "text": "", "at": 0.} for mark, how in world.notes if mark == id}          # 抓到了、跑了的，标记上写着
        world.marks = lambda region=None: [{**row, "mimic": 102106, "snap": {"why": "宝箱怪不住在刷新点上"}, **done(row["id"])} if row["id"] == str(id(self.special)) else row for row in real(region)]
        self.enterContext(patch.object(chest_book, "spots", lambda region: (spot,)))
        self.enterContext(patch.object(chest_hands, "mimic", lambda task: self.choice))
        if trip:
            self.catcher.busy, self.catcher.chests, self.task.config["发现后"] = route_catch.ERRAND, True, "记录并继续"
        self.mark, = world.marks()
        return self.catcher

    def take(self, *ends):
        self.ends += ends
        fine = self.catcher.take(self.mark)
        self.assertEqual((None, route_catch.ERRAND), (self.catcher.only, self.catcher.busy), "放行的只有这一只，办完照旧")
        self.assertEqual(([], 0), (self.world.fought, self.world.missed), "从头到尾没有出过手")
        return self.task.catches, fine

    def test_caught_on_the_way_round_the_chests(self):
        """「发现后」没选去抓也去：这一样照「碰到宝箱怪」那一项。"""
        self.start()
        self.catcher.look(self.world.state())
        self.assertEqual(((), []), (self.task.catches, self.catcher.queue), "由捡宝箱那一头说、那一头办")
        (one,), fine = self.take(replace(CAUGHT, code=self.CODE, level=66))
        self.assertEqual((True, "caught", self.NAME, 1), (fine, one.how, one.name, one.thrown))
        got, = self.given
        self.assertEqual((self.CODE, None), (got.around[0], got.more["expect"]), "旁边那一群几级，不能拿来给它挑卡")
        self.assertEqual({}, self.port.levels, "它几级，看不出这张图第几档")
        self.assertEqual([(self.mark["id"], "caught")], self.world.notes)
        self.assertEqual([one], self.task._run_summary.catches)
        self.catcher.look(self.world.state())
        self.assertEqual(1, len(self.task.catches), "不会再去一回")

    def test_the_cards_are_for_it_alone(self):
        """清单上什么都许抓的（路上也去抓的那一张），抓它的时候也只许投给宝箱怪：旁边另一只特殊的站得更近，投过去会把它记成抓到。路上别的照旧不挑。"""
        self.start()
        self.take(replace(CAUGHT, code=self.CODE))
        self.assertEqual((self.CODE,), self.given[0].more["codes"])
        self.given.clear()
        self.begin()
        self.run_one(CAUGHT)
        self.assertEqual((), self.given[0].more.get("codes", ()))

    def test_only_this_one_is_let_through(self):
        """旁边另有一只普通地方刷出来的特殊奇波：捡宝箱的路上照旧只记下来。"""
        self.start()
        other = self.world.put("xysg:0", at=(-70., 6.))
        self.world.advance(.1)
        self.catcher.look(self.world.state())
        self.assertEqual([(str(id(other)), route_catch.ERRAND)], [(one.mark, one.why) for one in self.task.catches])
        self.take(replace(CAUGHT, code=self.CODE))
        self.assertEqual([self.mark["id"]], [got.mark for got in self.given])

    def test_his_lists_and_limits_hold(self):
        """不抓的名单、每天每只的张数、指定的卡都照旧，飞过去以前就查。"""
        gold = tuple(CARDS)[-1]
        for name, cards, how, word in (("点过名", {}, "spared", "你点过名不抓"), ("今天用完了", {"per_day": 0}, "left", "每天 0 张"), ("指定的卡没有了", {}, "left", "用完了")):
            with self.subTest(name):
                self.skips = Skips(rows=(Row(self.CODE, self.NAME, ALL),)) if name == "点过名" else Skips()
                self.picks = Picks((catch_cards.Pick(self.CODE, self.NAME, "", gold),)) if name == "指定的卡没有了" else Picks()
                self.start(**cards)
                self.catcher.purse.saw({tuple(CARDS)[0]: 5})
                (one,), fine = self.take()
                self.assertEqual((True, how, self.NAME, [], []), (fine, one.how, one.name, self.given, self.world.flown))
                self.assertIn(word, one.why)

    def test_he_took_it_back(self):
        """半路改成「不管它」、收回了同意：当场不去；飞过去以后才改的也算。"""
        self.start("leave")
        (one,), _ = self.take()
        self.assertEqual(("left", route_catch.HIS_MIMIC, []), (one.how, one.why, self.world.flown))
        self.start()
        self.world.on_tick = lambda: self.world.landed and setattr(self, "choice", "leave")
        (one,), _ = self.take()
        self.assertEqual(("left", route_catch.HIS_MIMIC, []), (one.how, one.why, self.given))

    def test_he_took_it_back_while_it_was_aiming(self):
        """正瞄着的时候改成「不管它」、收回了同意、到了 3 点 55 分：当场停，后面的卡不投，也不再飞过去试一回。路上别的特殊奇波也一样。"""
        late = datetime(2030, 1, 1, 3, 55, tzinfo=BEIJING).timestamp()
        for name, trip, change, word in (("改成不管它", True, lambda: setattr(self, "choice", "leave"), route_catch.HIS_MIMIC), ("到点了", True, lambda: setattr(self, "now", late), "快到凌晨 4 点"),
                                         ("路上的改成不去抓", False, lambda: self.task.config.update({"发现后": "记录并继续"}), "你半路改成了不去抓。")):
            with self.subTest(name):
                self.now, self.given, told = NOON, [], []
                self.start() if trip else self.begin()

                def aiming():
                    self.assertEqual("", self.given[-1].halt())
                    change()
                    told.append(self.given[-1].halt())
                ends = (aiming, Outcome("escaped", "没抓住。", thrown=1, stirred=True)),
                (one,), _ = self.take(*ends) if trip else self.run_one(*ends)
                self.assertIn(word, told[0])
                self.assertEqual((1, 1, "left", 1), (len(self.given), len(self.world.flown), one.how, one.thrown))
                self.assertIn(word, one.why)
        self.now, self.given = NOON, []                          # 骑着投的：不成会换个方向再停一回，叫停了的不换
        with patch.object(route_catch, "WAYS", capture_hands.Ways(ride=True)):
            self.start()
            self.task._kibo_stowed = True
            with patch.object(self.catcher, "_above", wraps=self.catcher._above) as above:
                (one,), _ = self.take((lambda: setattr(self, "choice", "leave"), Outcome("escaped", "没抓住。", thrown=1, stirred=True)))
        self.assertEqual((1, [True], "left"), (above.call_count, [got.mounted for got in self.given], one.how))
        self.assertIn(route_catch.HIS_MIMIC, one.why)

    def test_together_with_the_chest_side(self):
        """两头接在一起走一遍：捡宝箱那一头认准、叫它去抓。落了地没抓成的，那一头记着人还在它旁边、要走开；抓到了的不用。"""
        for end, beside in ((Outcome("left", "成功率一直看不清。"), True), (replace(CAUGHT, code=self.CODE), False)):
            with self.subTest(end.how):
                self.start()
                self.task._chest_marks, self.task._chest_told, self.task._chest_agreed, self.task._chest_mimic, self.task._catcher = self.world, set(), True, None, self.catcher
                self.ends.append(end)
                with patch.object(chest_hands.consent, "given", return_value=True), patch.object(chest_hands.place_text, "near", return_value="这里"):          # 假世界的比例尺不对，真去算地名会把算错的记住，后面别的测试跟着错
                    chest_hands._special_mimic(self.task, self.world.state, None)
                self.assertEqual(1, len(self.given))
                self.assertEqual(beside, self.task._chest_mimic is not None)
                if beside:
                    self.assertFalse(self.world.mounted)
                    self.assertEqual((102106, True), (self.task._chest_mimic[1].id, self.task._backfill_relocate))

    def test_the_list_did_not_say_mimics(self):
        """跑到一半才改成「特殊的就抓」：他点过头的那张清单上没写宝箱怪，这一趟只记不抓，写明下一趟开始算。照的是凭证上写的。"""
        for trip in (True, False):
            with self.subTest(trip=trip):
                self.start(trip=trip, mimics=False)
                self.assertFalse(self.catcher.mimics)
                self.assertFalse(self.catcher.handles(self.mark))
                (one,), _ = self.take() if trip else self.run_one()
                self.assertEqual(("left", [], []), (one.how, self.given, self.world.flown))
                self.assertIn("这一趟只记不抓，留给你", one.why)
                self.assertIn("下一趟", one.why)
        self.start()
        self.assertTrue(self.catcher.mimics and self.catcher.handles(self.mark))

    def test_on_a_run_over_the_map(self):
        """跑整张图、选了去抓的，早先标出来的那只也照「碰到宝箱怪」那一项。"""
        self.start(trip=False)
        (one,), _ = self.run_one(replace(CAUGHT, code=self.CODE))
        self.assertEqual("caught", one.how)
        for choice, found, why in (("leave", route_catch.GO, route_catch.HIS_MIMIC), ("catch", "记录并继续", "你半路改成了不去抓。")):
            self.start(choice, trip=False)
            self.task.config["发现后"] = found
            (one,), _ = self.run_one()
            self.assertEqual((why, []), (one.why, self.world.flown))

    def test_where_it_cannot_be_reached(self):
        """从旁边才进得去的不去。箱子在台子上的，地形里没有那块台子：不落地，只骑着投。"""
        self.start(side=object())
        (one,), _ = self.take()
        self.assertIn("从旁边进去", one.why)
        self.assertEqual([], self.world.flown)
        self.start(high=20.)
        self.assertEqual(20., round(self.port.place(self.mark)[2] - self.world.data.surface.at(*self.special.at)))
        self.assertIn("落在下面够不着", self.port.no_ground(self.mark))
        for far in ({"region": "fls"}, {}):                  # 换了图、走远了才认准的
            self.start()
            with patch.object(route_catch, "AGAIN_M", 400. if far else 10.):
                self.mark |= far
                (one,), fine = self.take()
            self.assertEqual((True, "认准它的时候已经走远了，没有回头去抓。", []), (fine, one.why, self.world.flown))

    def test_he_only_asked_for_the_mimics(self):
        """「发现后」没选去抓：路上别的特殊奇波照旧只标出来，不另说一句「没抓成」。"""
        self.start(trip=False)
        self.catcher.only_rare = True
        self.catcher.look(self.world.state())
        self.assertEqual(((), []), (self.task.catches, self.catcher.queue))

    def test_a_star_that_was_not_known_for_a_mimic_yet(self):
        """刚看准、还没对过宝箱账的：先对一遍，不能先说成「只记下来」。"""
        self.start()
        known, settled = self.world.marks, []
        self.world.marks = lambda region=None: known(region) if settled else [{**row, "mimic": None} for row in known(region)]
        with patch.object(mimics, "settle", lambda store: settled.append(1)):
            self.assertTrue(self.catcher.handles(self.world.marks()[0]))
            self.assertEqual([1], settled)
            self.choice = "leave"
            self.assertFalse(self.catcher.handles(self.world.marks()[0]))
            settled.clear()
            self.catcher.look(self.world.state())
        self.assertEqual([(route_catch.HIS_MIMIC, self.NAME)], [(one.why, one.name) for one in self.task.catches], "选的是「不管它」：说清是哪一种、为什么")


class QueueTests(Bench):
    def test_only_a_marker_neither_queues_nor_refreshes_a_star(self):
        catcher = self.begin(at=None)
        store = catcher.marks = self.port.marks = KiboMarks(self.folder / "marks.json", lambda: self.now)
        catcher.free = True
        here = self.world.state()
        for _ in range(2):
            store.observe("xysg", here.x, here.y, True, source="只有画面标记", radius=30.)
        self.assertTrue(store.likely())
        catcher.look(here)
        self.assertFalse(catcher.queue)
        for _ in range(2):
            star = store.observe("xysg", here.x, here.y, False)
        self.assertIsNotNone(self.port.seen(star["id"], seconds=0))
        self.now += 20
        self.assertIsNone(self.port.seen(star["id"], seconds=0))
        store.observe("xysg", here.x, here.y, True, source="只有画面标记", radius=30.)
        self.assertIsNone(self.port.seen(star["id"], seconds=0))
        catcher.look(here)
        self.assertFalse(catcher.queue)

    def test_its_floating_mark_counts_when_the_minimap_icon_is_dark(self):
        """站在它旁边，小地图图标灭着，画面上的浮标还挂着：米数对得上、连着两眼，就是它还在。"""
        self.begin(at=None)
        self.world.mounted = False
        x, z = self.world.at
        mark = dict(id="甲", x=x + 11., z=z, last=-9e9, near=-9e9)
        self.hands.picture.return_value, self.hands.fresh = np.zeros((4, 4, 3), np.uint8), True
        look = lambda *metres: patch.object(route_catch.screen_marker, "look", side_effect=[[NS(metres=one)] for one in metres] + [[]] * 99)
        with patch.object(self.port, "_today", lambda: [mark]):
            with look(11, 14):
                self.assertEqual((mark["x"], z), self.port.seen("甲", seconds=2.))
            for wrong in ((11,), (11, None, 11), (30, 31, 30)):              # 只有一眼、断开了、是远处另一只的
                with self.subTest(wrong=wrong), look(*wrong):
                    self.assertIsNone(self.port.seen("甲", seconds=2.))
            with look(11, 11):
                self.assertIsNone(self.port.seen("乙", seconds=2.), "问的不是这一只")
            self.assertIsNone(self.port.seen("甲", seconds=2.), "真的认一遍：黑画面上什么都没有，也不能出错")
            self.hands.fresh = False
            with look(11, 11, 11):
                self.assertIsNone(self.port.seen("甲", seconds=2.), "画面停着不动，同一眼不算两眼")

    def test_rounds_release_screen_on_error(self):
        catcher = self.begin()
        screen = NS(held=0)

        def fail(mark):
            self.assertGreater(screen.held, 0)
            raise ValueError("中断")

        with (patch.dict("sys.modules", apmap_app=NS(kibo_screen=screen)),
              patch.object(self.port, "place", fail), self.assertRaisesRegex(ValueError, "中断")):
            catcher._rounds(dict(region="xysg"), self.port)
        self.assertEqual(0, screen.held)

    def test_breaks_off_only_on_the_real_route(self):
        self.begin()
        self.catcher.look(self.world.state())
        self.assertEqual(1, len(self.catcher.queue), "绕路、传送、补漏的时候只排队")
        self.catcher.free = True
        with self.assertRaises(Spotted):
            self.catcher.look(self.world.state())
        self.assertFalse(issubclass(Spotted, (RuntimeError, ValueError, OSError)), "不然会被当成这一段飞坏了")

    def test_the_ones_far_away_wait(self):
        """排着队的离得远：不断开；断开时办掉的至少有一只，不会办完马上又断开打转。"""
        self.begin()
        self.catcher.look(self.world.state())
        far = replace_state(self.world.state(), x=self.world.state().x + 500. / self.world.data.scale)
        self.world.signs = lambda: []
        self.catcher.free = True
        self.catcher.look(far)
        self.assertEqual(1, len(self.catcher.queue))
        with self.assertRaises(Spotted):
            self.catcher.look(self.world.state())
        self.catcher.go = Mock()
        self.catcher.state = lambda: replace_state(self.world.state(), x=self.world.state().x + 420. / self.world.data.scale)       # 松开前进以后又滑出去一截
        self.assertTrue(self.catcher.clear(route_catch.AGAIN_M))
        self.catcher.go.assert_called_once()
        self.catcher.look(self.world.state())
        self.assertEqual([], self.catcher.queue)

    def test_nearest_first_and_far_ones_are_left_for_later(self):
        self.begin()
        x, y, scale, went = self.world.state().x, self.world.state().y, self.world.data.scale, []
        self.world.signs = lambda: []
        marks = {name: dict(id=name, region="xysg", x=x + metres / scale, y=y, last=self.world.t, precise_hits=3, snap={}) for name, metres in (("远", 900.), ("中", 300.), ("近", 40.))}
        self.world.marks_ = marks
        self.catcher.queue = list(marks.values())
        self.catcher.go = lambda mark: went.append(mark["id"])
        self.catcher.clear(route_catch.AGAIN_M)
        self.assertEqual((["近", "中"], ["远"]), (went, [mark["id"] for mark in self.catcher.queue]))
        self.catcher.clear()
        self.assertEqual(["近", "中", "远"], went)

    def test_asked_again_right_before_going(self):
        """排着队的时候卡用完了：不去，照样说一声。标记被他自己删了的，不去也不说。"""
        self.begin()
        self.catcher.look(self.world.state())
        self.catcher.purse.left = lambda target, whole=False: (0, "到了每天 10 张的上限，今天不再投。")
        self.assertTrue(self.catcher.clear())
        self.assertEqual(["left"], [one.how for one in self.task.catches])
        self.begin()
        self.catcher.look(self.world.state())
        self.world.marks_, self.world.signs = {}, lambda: []
        self.assertTrue(self.catcher.clear())
        self.assertEqual(((), []), (self.task.catches, self.world.flown))

    def test_one_already_gone_today_is_left_alone(self):
        """早些时候抓到了的，小地图边上又闪过一个方向，时刻会跟着变新：不是它又来了，不断开、不排队，「抓到了」也不能盖掉。近处又看准两眼才算新来了一只。"""
        for how in ("caught", "gone", "away"):
            self.begin(at=None)
            clock, here = [NOON], self.world.state()
            self.catcher.marks = store = KiboMarks(self.folder / f"marks_{how}", clock=lambda: clock[0])
            self.catcher.free = True

            def see(seconds, edge=False):
                clock[0] += seconds
                store.observe("xysg", here.x, here.y - 30. / self.world.data.scale, edge)
                self.catcher.look(here)
            store.observe("xysg", here.x, here.y - 30. / self.world.data.scale, False)
            store.observe("xysg", here.x, here.y - 30. / self.world.data.scale, False)
            id = store.marks()[0]["id"]
            store.say(id, how) if how == "away" else store.note_catch(id, how, "那一句。")
            with self.subTest(how):
                for seconds in (3600., 1., 1.):
                    see(seconds, edge=True)
                self.assertEqual(clock[0], store.marks()[0]["last"])
                self.assertEqual((([], set(), ()), how), ((self.catcher.queue, self.catcher.met, self.task.catches), outcome(store.marks()[0])))
                see(20.)
                self.assertEqual([], self.catcher.queue, "只看准一眼还不算")
                with self.assertRaises(Spotted):
                    see(1.)
                self.assertEqual([id], [mark["id"] for mark in self.catcher.queue])

    def test_he_got_it_himself_while_it_was_waiting(self):
        """排着队的时候他点了「抓到了」：不去，也不说「没抓成，留给你」。以后近处又看准的是新的一只，照样去。"""
        for end in (lambda: self.assertTrue(self.catcher.clear()), lambda: self.catcher.close()):
            self.begin()
            self.catcher.look(self.world.state())
            self.world.signs = lambda: []
            mark, = self.world.marks_.values()
            mark["mine"] = {"how": "caught", "at": self.world.t}
            end()
            self.assertEqual(((), [], []), (self.task.catches, self.world.flown, self.world.notes))
            self.assertEqual([], self.catcher.queue)
        self.begin()
        self.catcher.look(self.world.state())
        self.world.signs = lambda: []
        mark, = self.world.marks_.values()
        mark["mine"] = {"how": "caught", "at": self.world.t}
        self.catcher.clear()
        self.catcher.look(self.world.state())
        self.assertEqual([], self.catcher.queue)
        del mark["mine"]
        self.catcher.look(self.world.state())
        self.assertEqual(1, len(self.catcher.queue))

    def test_the_run_ends_with_some_still_waiting(self):
        self.begin()
        self.catcher.look(self.world.state())
        self.catcher.close()
        one, = self.task.catches
        self.assertEqual("left", one.how)
        self.assertIn("还没来得及去", one.why)


def replace_state(fix, **change):
    return NS(**{**vars(fix), **change})


class StepTests(Bench):
    """每一步不成，都回到跑图。"""

    def fails(self, word, fine, *ends, tired=1):
        (one,), ok = self.run_one(*ends)
        self.assertEqual(("left", fine, tired), (one.how, ok, self.catcher.tired), one)
        self.assertIn(word, one.why)
        self.assertTrue(one.why.endswith("。"), one.why)
        self.assertNotRegex(one.why, "[A-Za-z]{2}")
        return one

    def test_nowhere_to_land(self):
        """原地接着飞：镜头没转过，也没离开过。"""
        self.begin()
        with patch.object(hunt_plan, "landing", return_value=(None, math.inf)) as landing:
            self.fails("没有能落脚的平地", True)
        self.assertEqual(route_catch.LAND, (landing.call_args.kwargs["near"], landing.call_args.kwargs["far"]))
        self.assertEqual(([], False), (self.world.flown, hasattr(self.task, "_look_px")))
        self.assertTrue(landing.call_args.kwargs["others"], "不落在别的奇波头上")

    def test_a_flat_place_it_can_only_throw_from_is_good_enough(self):
        """2026-12-27 实机：旁边有平地，走不到它跟前，卡投得到。以前两只特殊奇波都说「没有能落脚的平地」。"""
        self.begin()
        asked, real = [], hunt_plan.landing

        def landing(data, stands, **more):
            if "here" not in more:
                asked.append(more.get("walk", True))
                if more.get("walk", True):
                    return None, math.inf
            return real(data, stands, **more)
        with patch.object(hunt_plan, "landing", landing):
            (one,), _ = self.run_one(CAUGHT)
        self.assertEqual(("caught", [True, False]), (one.how, asked[:2]), "先找走得到的，没有再找投得到的")

    def test_it_lives_in_a_cave(self):
        self.begin()
        mark, = self.world.marks_.values()
        mark["snap"].update(stand=[mark["x"], mark["y"], -20.])
        self.world.signs = lambda: []
        self.fails("没有能落脚的平地", True)

    def test_cannot_get_there(self):
        """停在半路：高度不能信，叫跑图那边传送走。路上的缘故换成用户看得懂的。"""
        self.begin()
        self.world.fly_says = False, "补飞受阻"
        self.fails("绕不过去", False)
        self.assertEqual((None, False), (self.task._look_px, self.task._camera_leveled))
        self.assertFalse(self.catcher.adrift, "只说一次，下一趟断开重新算")

    def test_flying_takes_too_long(self):
        self.begin()

        def slow(region, point, label, direct):
            try:
                while True:
                    self.world.advance(1.)
                    self.world.nav.observe(None, True, 0)
            except RuntimeError as error:
                return False, str(error)
        self.world.fly = slow
        began = self.world.t
        self.fails("太久", False)
        self.assertLess(self.world.t - began, route_catch.FLY_S + 5.)

    def test_cannot_come_down(self):
        for says, word in (("挡住", "挡着"), ("下不来", "下不了坐骑")):
            self.begin()
            self.world.land_says, self.world.fly_near = says, 20.
            with self.subTest(says):
                self.fails(word, False)

    def test_comes_down_where_it_stopped(self):
        """停下来的地方也落得了脚的，就地落，不再一步步挪过去。可是要照抓它的远近：群落循环许落到二十五米外，那么远看不清它旁边挨没挨着别的。"""
        self.begin()
        fits, real = [], hunt_plan.landing

        def landing(data, stands, **more):
            got = real(data, stands, **more)
            fits.extend([(stands, more["near"], more["far"])] * ("here" in more))
            return got
        self.world.fly_near = 8.
        with patch.object(hunt_plan, "landing", landing):
            (one,), _ = self.run_one(CAUGHT)
        self.assertEqual("caught", one.how)
        self.assertTrue(fits)
        self.assertEqual({route_catch.LAND}, {(near, far) for _, near, far in fits})
        self.assertLess(dist(fits[0][0][0], self.special.at), 1., "量的是离它多远")

    def test_takes_off_in_one_go(self):
        """站在地上直接飞过去的，和群落循环一样一口气升起来；中间要拐弯的，照拐弯那一点算。"""
        self.begin()
        self.port._spring, self.port._direct = Mock(), lambda place: True
        self.port._way = lambda place: ([route_catch.Waypoint(*self.world.data.pixel(-70., -40.)), route_catch.Waypoint(*self.world.data.pixel(*place))], True)
        self.asides.append("出去")
        self.task.steps = []
        self.port._fly((-50., -8.), "特殊奇波旁边")
        (to,), _ = self.port._spring.call_args
        self.assertLess(dist(to, (-70., -40.)), 1.)
        self.assertIsNotNone(self.port.land.ground, "要爬多高、先传送划不划算，都照真实地形算")
        self.assertEqual((), self.port.land.usual)

    def test_our_own_kibo_will_not_come_back(self):
        """收不回来的会自己去打它，不抓。"""
        self.begin()
        self.task._hint_text.return_value = "唤回奇波Z"
        self.fails("自己的奇波", True)
        self.assertEqual([], self.given)

    def test_it_is_gone_when_we_get_there(self):
        self.begin()
        self.catcher.look(self.world.state())
        self.special.hp, began = 0., self.world.t
        self.fails("没再看到它", True)
        self.assertFalse(self.file.exists(), "没动手，不用封")

    def test_seen_on_the_way_is_there(self):
        """实机 20261225_090816：飞过去的路上一直看得到，落地站住以后小地图上不再标它，等了八秒就说没再看到、不抓了。两只都这样，画面上它们就在十几米外。"""
        self.begin()
        fly = self.port.fly

        def landed(*args):
            done = fly(*args)
            self.world.signs = lambda: []                   # 站住以后，定位线程不再标到它
            return done
        self.port.fly = landed
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual(("caught", 1), (one.how, len(self.given)))
        self.ends.clear(), self.given.clear()
        self.begin()                                        # 头一回没看到它的，第二回要再标到它才去
        fly, self.port.fly = self.port.fly, landed
        (one,), _ = self.run_one(NOT_SEEN, CAUGHT)
        self.assertEqual(("left", 1), (one.how, len(self.given)))

    def test_errors_of_every_kind(self):
        """什么错都不往外抛，也不投。"""
        for wrong in (RuntimeError("Infer Request was failed"), CaptureException("no frame"), OSError("disk"), KeyError("x"), ZeroDivisionError("x"), AttributeError("nope")):
            self.begin()
            self.port.seen = Mock(side_effect=wrong)
            with self.subTest(wrong):
                self.fails("出了点岔子", True)

    def test_the_hand_is_refused(self):
        """拿不起快手：一个键都没按过，把那里放开。"""
        self.begin()
        self.fails("输入助手还是旧的", True, Halted("输入助手还是旧的，没有动手。"))
        self.assertFalse(self.off())

    def test_something_breaks_after_it_was_caught(self):
        """抓到以后才出的错，不能把「抓到了」说没了。"""
        self.begin()
        self.port.run_off = Mock(side_effect=ValueError("x"))
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual("caught", one.how)

    def test_only_trouble_on_the_way_makes_it_tired(self):
        """点过名、没把握不投，不算没走成；走成过一只，从头数。"""
        self.begin()
        self.catcher.tired = 2
        self.fails("把握", True, Outcome("left", "许用的卡都没什么把握，没有投。"), tired=0)

    def test_running_off_does_not_work(self):
        """跑不开也照样上坐骑，照样接着跑。"""
        self.begin()
        self.hands.quick = Mock(side_effect=Halted("后台桌面的助手断了一下"))
        (one,), fine = self.run_one(CAUGHT)
        self.assertEqual(("caught", True), (one.how, fine))

    def test_the_map_still_says_riding(self):
        """站在地上、定位那边还说骑着：等它改口再走，不然上坐骑时不会从脚下重新定高度。"""
        self.begin()
        late, real = [], self.world.state

        def state():
            fix = real()
            if self.given and not fix.mounted:
                late.append(self.world.t)
                fix.mounted = self.world.t - late[0] < 4.
            return fix
        self.catcher.state = state
        _, fine = self.run_one(CAUGHT)
        self.assertEqual((True, False), (fine, state().mounted))


class OutTests(Bench):
    """要登录、付费画面、用户叫停才往外抛，抛之前这一只先记完。"""

    def stops(self, error, *ends):
        self.ends += ends
        self.catcher.look(self.world.state())
        with self.assertRaises(error) as raised:
            self.catcher.clear()
        one, = self.task.catches
        self.assertEqual("", self.task.catching)
        self.assertEqual("回来", self.asides[-1])
        self.assertEqual([(one.mark, one.how)], self.world.notes)
        return one, raised.exception

    def test_stopped_on_the_way(self):
        self.begin()
        self.world.fly = lambda *args: (setattr(self.task, "enabled", False), self.task.sleep(1.))
        one, _ = self.stops(LaunchPaused)
        self.assertEqual(("left", 0), (one.how, one.thrown))
        self.assertFalse(self.off())

    def test_stopped_while_a_card_is_in_the_air(self):
        """用掉几张、看没看清先记完，再停。人还在星结界面里的，说清按什么出来。"""
        self.begin()
        end = replace(UNCLEAR, why="你点了停止。刚投出去一张，还没看到结果，请你看一眼。", back=False, stuck=G)
        one, _ = self.stops(LaunchPaused, (lambda: setattr(self.task, "enabled", False), end))
        self.assertEqual(("unsure", 1), (one.how, one.thrown))
        self.assertTrue(one.text.endswith(G), "界面只弹这一条：按什么出来要写在里面")
        self.assertEqual([catch_skips.SAYS + one.text], self.said())
        self.assertNotIn("按一下 G", self.world.texts[one.mark], "发现页上一直留着，出来以后就不对了")
        self.assertTrue(self.off(), "它可能变成了敌人")
        self.assertEqual("", self.task.asks)

    def test_told_to_sign_in(self):
        for error in (SignedOut("游戏把号退出来了。"), TaskDisabledException()):
            self.begin()
            self.given, self.asides = [], []
            self.port.seen = Mock(side_effect=error)
            with self.subTest(error):
                self.stops(type(error))

    def test_a_paid_screen(self):
        """跑图那边喊「结束补飞」的付费画面，要当成整趟停下，不能当成补漏的时间到了。"""
        self.begin()
        self.port._fly = Mock(side_effect=BackfillEnd("发现付费相关画面，结束补飞"))
        _, error = self.stops(LaunchPaused)
        self.assertEqual("发现付费相关画面，跑图停下了", str(error))

    def test_the_mount_gets_hungry_on_the_way(self):
        """飞不了了：这一只留给他，后面的只提醒，跑图那边自己会停。"""
        self.begin()
        self.world.fly = Mock(side_effect=LaunchPaused("坐骑饱腹不足"))
        (one,), _ = self.run_one()
        self.assertIn("喂一下坐骑。", one.why)
        self.assertIsNotNone(self.catcher._not_going(self.world.marks()[0]))


class BackToWorldTests(Bench):
    """没退回大世界：先自己退，退不出来等他弄好。"""

    def looks(self, *scenes):
        """hands.look() 一眼一眼看到的是哪一屏。"""
        left = list(scenes)
        self.hands.look = Mock(side_effect=lambda: left.pop(0) if left else "world_walk")
        self.enterContext(patch.object(route_catch, "recognise", lambda look: NS(scene=look)))

    def test_it_gets_out_by_itself(self):
        self.begin()
        self.port._to_world = Mock(side_effect=lambda: setattr(self.world, "scene", "world"))
        (one,), fine = self.run_one(replace(CAUGHT, back=False, stuck=G))
        self.port._to_world.assert_called_once()
        self.assertEqual(("caught", True, []), (one.how, fine, [text for text in self.said() if "按一下 G" in text]))

    def test_waits_until_he_has_fixed_it(self):
        """写明请他按什么，一个键都不按；连着两眼在大世界才算弄好。"""
        self.begin()
        self.looks("popup", "world_walk", "popup", "world_walk", "world_walk")
        self.port._to_world, asks = Mock(side_effect=Halted("画面没认出来")), []
        self.world.on_tick = lambda: self.task.asks and asks.append((self.task.asks, len(self.world.hands_up)))
        (one,), fine = self.run_one(replace(SHOOK_OFF, how="left", back=False, stuck=G))
        self.assertEqual((5, True, {(SHOOK_OFF.why + G, 0)}), (self.hands.look.call_count, fine, set(asks)))
        self.assertIn(catch_skips.SAYS + SHOOK_OFF.why + G, self.said())
        self.assertTrue(self.off(), "他自己动手的时候可能也投过")

    def test_nobody_comes(self):
        self.begin()
        self.looks(*["popup"] * 700)
        self.port._to_world = Mock(side_effect=Halted("画面没认出来"))
        self.ends.append(replace(CAUGHT, back=False, stuck=G))
        self.catcher.look(self.world.state())
        began = self.world.t
        with self.assertRaises(LaunchPaused) as stop:
            self.catcher.clear()
        self.assertIn("按一下 G", str(stop.exception))
        self.assertTrue(route_catch.WAIT_S <= self.world.t - began <= route_catch.WAIT_S + 60.)
        self.assertEqual((["caught"], ""), ([one.how for one in self.task.catches], self.task.asks))

    def test_it_says_it_is_back_but_something_covers_the_screen(self):
        """说回来了的也再认一眼：接下来要按空格上坐骑，付费的窗口可能正盖着。"""
        self.begin()
        self.looks()
        self.port._to_world = Mock(side_effect=Halted("画面上有付费的字"))
        (one,), fine = self.run_one((lambda: setattr(self.world, "scene", "popup"), Outcome("left", "画面上出现了「购买」，已经停手，什么都没点。")))
        self.assertEqual(("left", True), (one.how, fine))
        self.assertIn(catch_skips.SAYS + "画面上出现了「购买」，已经停手，什么都没点。请回到大世界。", self.said(), "为什么停着等也要说")

    def test_it_says_what_is_in_the_way(self):
        """抓的时候好好的，退出来的时候才碰上：缘故是退的那一步说的。"""
        self.begin()
        self.looks()
        self.port._to_world = Mock(side_effect=Halted("画面停在付费画面。请自己关掉付费画面，回到大世界后再点继续。"))
        self.run_one((lambda: setattr(self.world, "scene", "popup"), CAUGHT))
        self.assertIn(catch_skips.SAYS + "抓到了。画面停在付费画面。请自己关掉付费画面，回到大世界。", self.said(), "弄好了什么都不用点")

    def test_the_helper_broke_while_aiming(self):
        """输入助手断了一下：先等它接上，再自己退出来，整趟接着跑。"""
        self.begin()
        self.looks(*["popup"] * 700)
        mended = []
        self.helpers.side_effect = lambda task, ask=False: mended.append(ask) or True if not mended else None

        def out():
            if not mended:
                raise Halted("后台桌面的助手断了一下")
            self.world.scene = "world"
        self.port._to_world = Mock(side_effect=out)
        (one,), fine = self.run_one(replace(SHOOK_OFF, how="left", back=False, stuck=G))
        self.assertEqual(("left", True, [True], 1), (one.how, fine, mended, self.port._to_world.call_count))

    def test_the_helper_breaks_while_waiting(self):
        """等他弄的时候助手断了又接上：再自己退一回。一直退不出来的，不会没完没了地按。"""
        for works in (True, False):
            self.given, self.asides = [], []
            self.begin()
            self.looks(*["popup"] * 700, *["world_walk"] * 5)
            polls = []
            self.helpers.side_effect = lambda task, ask=False: polls.append(ask) or (True if len(polls) == 5 or not works and len(polls) > 5 else None)

            def out():
                if not (works and len(polls) >= 5):
                    raise Halted("画面没认出来")
                self.world.scene = "world"
            self.port._to_world = Mock(side_effect=out)
            with self.subTest(works):
                if works:
                    (one,), fine = self.run_one(replace(SHOOK_OFF, how="left", back=False, stuck=G))
                    self.assertEqual((True, 2), (fine, self.port._to_world.call_count))
                else:
                    self.ends.append(replace(SHOOK_OFF, how="left", back=False, stuck=G))
                    self.catcher.look(self.world.state())
                    with self.assertRaises(LaunchPaused):
                        self.catcher.clear()
                    self.assertEqual(1 + route_catch.TRIES, self.port._to_world.call_count)

    def test_an_error_before_it_has_looked(self):
        """抓完正要认一眼的时候出了错：人可能还在星结界面里，没看清回到大世界之前，跑图那边一个键都不能按。"""
        for wrong in (CaptureException("no frame"), RuntimeError("x")):
            self.given, self.asides = [], []
            self.begin()
            self.looks("popup", "popup", "world_walk", "world_walk")
            self.port._outdoors, self.port._to_world = Mock(side_effect=wrong), Mock(side_effect=wrong)
            with self.subTest(wrong):
                (one,), fine = self.run_one(CAUGHT)
                self.assertEqual(("caught", True, 4), (one.how, fine, self.hands.look.call_count))
                self.assertIn(catch_skips.SAYS + "抓到了。请回到大世界。", self.said())

    def test_a_look_that_fails_is_not_the_world(self):
        self.begin()
        for wrong in (RuntimeError("Infer Request was failed"), CaptureException("no frame"), Halted("你按了暂停")):
            self.hands.look = Mock(side_effect=wrong)
            self.assertFalse(self.port.in_world())
        self.hands.look = Mock(side_effect=SignedOut("游戏把号退出来了。"))
        with self.assertRaises(LaunchPaused):
            self.port.in_world()


class PauseTests(Bench):
    def pause(self, seconds=30.):
        """按下暂停，过一阵点继续。"""
        self.task.paused, until = True, self.world.t + seconds

        def tick():
            if self.task.paused and self.world.t >= until:
                self.task.unpause()
        self.world.on_tick = tick

    def test_paused_while_aiming_starts_over_once(self):
        """人还在星结界面里：继续以后先退出来，再从飞过去重来，这一回不算。只重来一次，再暂停就留给他。"""
        self.begin()
        self.port._to_world = Mock(side_effect=lambda: setattr(self.world, "scene", "world"))
        (one,), fine = self.run_one((self.pause, CUT), NOT_SEEN, CAUGHT)
        self.assertEqual(("caught", 3, True), (one.how, len(self.given), fine))
        self.assertTrue(self.off(), "停着的时候他可能自己投过")
        self.given, self.asides = [], []
        self.begin()
        self.port._to_world = Mock(side_effect=lambda: setattr(self.world, "scene", "world"))
        (one,), _ = self.run_one((self.pause, CUT), (self.pause, CUT), CAUGHT)
        self.assertEqual(("left", 2), (one.how, len(self.given)))
        self.assertIn("暂停", one.why)

    def test_paused_again_while_getting_out(self):
        """正在自己退出来的时候又按了暂停：继续以后接着自己退，不能只叫他按 G。"""
        self.begin()
        self.hands.look = Mock(return_value="popup")
        self.enterContext(patch.object(route_catch, "recognise", lambda look: NS(scene=look)))
        tries = []

        def out():
            tries.append(self.world.t)
            if len(tries) == 1:
                self.pause()
                raise Halted("你按了暂停")
            self.world.scene = "world"
        self.port._to_world = Mock(side_effect=out)
        (one,), fine = self.run_one(replace(SHOOK_OFF, how="left", back=False, stuck=G))
        self.assertEqual(("left", True, 2, ""), (one.how, fine, len(tries), self.task.asks))

    def test_a_pause_is_not_a_failure(self):
        """飞着的时候按了两回暂停：留给他，不算没走成。"""
        self.begin()
        self.port.beside = Mock(return_value=hunt_hands.PAUSED)
        (one,), _ = self.run_one()
        self.assertEqual(("left", 2, 0), (one.how, self.port.beside.call_count, self.catcher.tired))

    def test_paused_and_resumed_before_anyone_looked(self):
        """暂停、马上又继续：手上那一下已经停了，照样算暂停过。"""
        self.begin()
        self.port._to_world = Mock(side_effect=lambda: setattr(self.world, "scene", "world"))
        (one,), _ = self.run_one(CUT, CAUGHT)
        self.assertEqual(("caught", 2), (one.how, len(self.given)))

    def test_paused_with_a_card_in_the_air(self):
        self.begin()
        (one,), _ = self.run_one((self.pause, replace(UNCLEAR, why="你按了暂停，已经停手。刚投出去一张，还没看到结果，请你看一眼。")), CAUGHT)
        self.assertEqual(("unsure", 1, 1), (one.how, one.thrown, len(self.given)))

    def test_paused_in_the_air(self):
        """飞着的时候暂停：停在原地。继续以后先传送：停着的时候他可能自己飞走了，也可能自己把奇波召出来过，所以先去清静的地方看一眼。"""
        self.begin()
        began, held = self.world.t, []

        def tick():
            if self.world.flown and not held and self.world.t - began > 3.:
                held.append(self.world.t)
                self.task.paused = True
            elif self.task.paused and self.world.t - held[0] > 30.:
                self.task.unpause()
        self.world.on_tick = tick
        real, far = self.world.fly, []
        self.world.fly = lambda *args: (far.append(getattr(self.task, "_backfill_relocate", False)), real(*args))[1]
        (one,), fine = self.run_one(CAUGHT)
        self.assertEqual(("caught", 3, True), (one.how, len(self.world.flown), fine))
        self.assertEqual([False, True], [bool(one) for one in far[:2]])
        self.assertGreater(dist(self.world.landed[0][0], self.special.at), 35.)


class AwayTests(Bench):
    """自己的桌面：他切走了，和按了暂停一样，等他回来重来一次，不用他点继续。"""

    def begin(self, **more):
        super().begin(**more)
        self.task._child, self.task._took_over, self.task._refresh_paused = None, True, 0.
        self.front = True
        self.task._game_front = lambda: self.front

        def back():
            self.world.advance(30.)
            self.task._refresh_paused += 30.
            self.front = True
        self.task._require_front = Mock(side_effect=back)
        self.port._to_world = Mock(side_effect=lambda: setattr(self.world, "scene", "world"))

    def test_while_aiming(self):
        self.begin()
        cut = replace(CUT, why="你切到别的窗口去了，已经停手。")
        (one,), fine = self.run_one((lambda: setattr(self, "front", False), cut), CAUGHT)
        self.assertEqual(("caught", 2, True, 1), (one.how, len(self.given), fine, self.task._require_front.call_count))
        self.assertTrue(self.off(), "切回来那一下可能投出去过一张")
        self.assertFalse(self.task.paused)

    def test_before_the_hand_was_up(self):
        """拿起快手以前就切走了，一个键都没按过：不当成没走成。"""
        from src.kibo.channel import work
        self.begin()
        real, tries = self.catcher._throw, []

        def throw(*args):
            tries.append(1)
            if len(tries) == 1:
                self.front = False
                raise work.Away(work.AWAY)
            return real(*args)
        self.catcher._throw = throw
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual(("caught", 2, 1), (one.how, len(tries), self.task._require_front.call_count))

    def test_waiting_for_him_is_not_flying_time(self):
        self.begin()
        with self.port._watching() as cut:
            self.world.advance(route_catch.FLY_S - 1.)
            self.world.advance(60.)
            self.task._refresh_paused += 60.
            self.port.nav.observe(None, True, 0)
            self.assertEqual([], cut)
            self.world.advance(5.)
            with self.assertRaisesRegex(RuntimeError, route_catch.LONG):
                self.port.nav.observe(None, True, 0)

    def test_away_in_the_air_is_not_away_again_on_the_ground(self):
        self.begin()
        self.hands.renew = Mock()
        (one,), _ = self.run_one(CAUGHT)
        self.assertEqual("caught", one.how)
        self.assertTrue(self.hands.renew.called)


class EarlyTests(Bench):
    """这一趟为什么抓不了：说一次，照样跑完，一张不用。"""

    def ask(self, ticket, **change):
        task = NS(**{"_child": object(), **change})
        return route_catch.why_not(task, NS(floor_follow=True, exact_source=lambda region: self.ground), "xysg", ticket)

    def test_every_reason(self):
        self.ground = object()
        good = capture_plan.agree(capture_plan.Offer("路上碰到的", (), (), 3, 6))
        old = capture_plan.agree(capture_plan.Offer("路上碰到的", (), (), 3, 6, minutes=-1.))
        with patch.object(capture_plan, "faces", return_value=object()):
            self.assertEqual(("", ""), (self.ask(good), self.ask(good)), "只看，不用掉")
            self.assertIn("清单", self.ask(""))
            self.assertEqual("", self.ask(good, _child=None), "两种桌面都行")
            self.assertIn("太久", self.ask(old))
            self.ground = None
            self.assertIn("地形", self.ask(good))
        self.ground = object()
        with patch.object(capture_plan, "faces", return_value=None):
            self.assertIn("幻彩卡", self.ask(good))

    def test_what_can_be_told_before_taking_off(self):
        """核对游戏设置的时候还没有导航：和地形不相干的几条已经问得出来。"""
        good = capture_plan.agree(capture_plan.Offer("路上碰到的", (), (), 3, 6))
        with patch.object(capture_plan, "faces", return_value=object()):
            self.assertEqual("", route_catch.not_agreed(NS(_child=object()), good))
            self.assertIn("清单", route_catch.not_agreed(NS(_child=object()), ""))
            self.assertEqual("", route_catch.not_agreed(NS(_child=None), good), "两种桌面都行")


class TaskTests(unittest.TestCase):
    """自动跑图任务那一头。软件里还不露（没在游戏里试过），这里照露出来的测。"""

    def setUp(self):
        self.enterContext(patch.object(module.catch_skips, "READY", True))

    def task(self, **config):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {"路线来源": module.FULL_MAP, "发现后": route_catch.GO, **config}
        task.log_info, task.logger = Mock(), Mock()
        return task

    def test_one_more_choice(self):
        import inspect
        source = inspect.getsource(KiboRouteTask.__init__)
        self.assertIn(f'"options": ["记录并继续", *(["{route_catch.GO}"] if catch_skips.READY else []), "记录并停止"]', source)
        self.assertIn('"发现后": "记录并继续"', source, "默认还是头一项")
        self.assertEqual(("", "", (), None), (KiboRouteTask.cards, KiboRouteTask.catching, KiboRouteTask.catches, KiboRouteTask._catcher))

    def test_the_nod_is_taken_away_as_soon_as_it_starts(self):
        """没跑成也不留给下一趟。"""
        task = self.task()
        task.cards, task.catches, task.catching = "凭证", ("上一趟的",), "正在飞过去"
        with patch("src.kibo.kicked.why", return_value="号被退出来了"):
            task.info_set = Mock()
            task._run_route()
        self.assertEqual(("", (), ""), (task.cards, task.catches, task.catching))

    def test_the_nod_is_gone_even_when_it_turns_back_at_the_door(self):
        """没勾风险、别的任务占着的时候当场就退了：一样不留给下一趟。"""
        for ok in (None, False):
            task = self.task(**{"我已了解键鼠模拟的封号风险": ok is not None})
            task.cards = "凭证"

            @contextmanager
            def turn(_task):
                yield False
            with patch("src.kibo.stall_watch.control_turn", turn):
                task.run()
            self.assertEqual("", task.cards)

    def make(self, task, whys, ticket="凭证", **more):
        with patch.object(route_catch, "why_not", lambda task, nav, region, ticket: whys[region]), patch.object(capture_plan, "Purse", **(more or {"return_value": "卡包"})) as purse, \
                patch.object(route_catch, "Catcher") as catcher:
            return task._catcher_for("导航", "定位", "飞", "包", list(whys), ticket), purse, catcher

    def test_only_whole_maps_and_only_when_chosen(self):
        for config in ({"路线来源": source} for source in (module.EGGS, module.HUNT, module.GOTO, module.MY_REPLAY, module.AUTO_PLAN, "路线文件")):
            task = self.task(**config)
            self.assertIsNone(self.make(task, {"xysg": ""})[0], config)
            task.log_info.assert_not_called()
        for found in ("记录并继续", "记录并停止"):
            task = self.task(**{"发现后": found})
            self.assertIsNone(self.make(task, {"xysg": ""})[0])
            task.log_info.assert_not_called()

    def test_ready_to_go(self):
        task = self.task()
        got, purse, catcher = self.make(task, {"xysg": "", "fls": "没有地形。"})
        self.assertIs(catcher.return_value, got)
        self.assertEqual((task, "导航", "定位", "飞", "包", "卡包", ["xysg"]), catcher.call_args.args, "去不了的那张图不算进来")
        self.assertEqual("凭证", purse.call_args.args[0])
        self.assertEqual(capture_plan.rules(task.config), purse.call_args.args[1]())
        task.log_info.assert_called_once_with("弗利斯城邦这一趟只记不抓：没有地形。", notify=True)

    def test_says_why_once_and_flies_on(self):
        task = self.task()
        got, purse, _ = self.make(task, {"xysg": "没点过头。", "fls": "没点过头。"})
        self.assertIsNone(got)
        purse.assert_not_called()
        task.log_info.assert_called_once_with("这一趟只记不抓：没点过头。", notify=True)
        for error, word in ((capture_plan.Refused("清单是另一个游戏号的。"), "另一个游戏号"), (KeyError("x"), "没准备好")):
            task = self.task()
            self.assertIsNone(self.make(task, {"xysg": ""}, side_effect=error)[0])
            self.assertIn(word, task.log_info.call_args.args[0])

    def test_who_catches_the_mimics(self):
        """只去捡的、路上不去抓的，照「每天刷新」那一张清单，只管宝箱怪；路上也去抓的共用一张。没点过头的不造，也不提。"""
        def make(chests, choice="catch", ticket="", cards="", regions=("xysg",), **config):
            task = self.task(**config)
            task._chest_cards = cards
            with patch.object(chest_hands, "mimic", lambda task: choice), patch.object(route_catch, "why_not", lambda task, nav, region, given: "" if given else "没点过头。"), \
                    patch.object(capture_plan, "Purse", return_value="卡包") as purse, patch.object(route_catch, "Catcher", return_value=NS(only_rare=False, busy="")) as catcher:
                got = task._catcher_for("导航", "定位", "飞", "包", regions, ticket, chests)
            return got and (list(catcher.call_args.args[-1]), purse.call_args.args[0], got.only_rare, got.busy), [call.args[0] for call in task.log_info.call_args_list]
        errand = {"路线来源": module.CHESTS, "发现后": "记录并继续"}
        self.assertEqual(((["fls"], "宝箱怪的", True, route_catch.ERRAND), []), make(("fls",), cards="宝箱怪的", regions=(), **errand))
        self.assertEqual(((["fls"], "宝箱怪的", True, route_catch.ERRAND), []), make(("fls",), cards="宝箱怪的", **{"发现后": "记录并继续"}))
        self.assertEqual(((["xysg", "fls"], "路上的", False, ""), []), make(("fls",), ticket="路上的"), "一张清单，两张图都先备好")
        self.assertEqual(((["xysg"], "路上的", False, ""), []), make(("fls",), "leave", ticket="路上的"))
        self.assertEqual((None, []), make(("fls",), regions=(), **errand), "这次只记不抓：开头不提")
        self.assertEqual((None, []), make(("fls",), "leave", cards="宝箱怪的", regions=(), **errand))
        self.assertEqual((None, []), make((), cards="宝箱怪的", regions=(), **errand), "这一趟不捡宝箱")

    def test_the_settings_for_catching_are_only_checked_when_it_will_catch(self):
        """星结键改过的人，只记不抓的话不碍事：不能为了它拦着不让跑。"""
        from src.kibo.day_plan import Day
        RUN, EGGS, CHEST, CATCH = game_settings.RUN, game_settings.EGGS, game_settings.CHEST, game_settings.CATCH

        def jobs(first=RUN, day=None, ticket="凭证", ready=True, ground=("xysg",), why="", choice="leave", cards="", **config):
            task = self.task(**{"整图地图": "两图都跑", **config})
            task._day, task._chest_cards = day, cards
            with patch.object(module.catch_skips, "READY", ready), patch.object(route_catch, "not_agreed", lambda task, given: why if given else "没点过头。"), \
                    patch.object(chest_hands, "mimic", lambda task: choice), patch.object(KiboRouteTask, "_will_fly_exact", lambda self, region: region in ground):
                return task._jobs(first, day, ticket)
        errand, only = {"路线来源": module.CHESTS, "发现后": "记录并继续"}, Day("两图都跑", ("chest",), chest=("fls",))
        for choice, cards, ground, doing in (("catch", "宝箱怪的", ("fls",), (CHEST, CATCH)), ("catch", "", ("fls",), (CHEST,)), ("leave", "宝箱怪的", ("fls",), (CHEST,)), ("catch", "宝箱怪的", ("xysg",), (CHEST,))):
            self.assertEqual(doing, jobs(CHEST, only, "", ground=ground, choice=choice, cards=cards, **errand), "开出来的特殊宝箱怪会去抓的才看")
        self.assertEqual((RUN, CATCH), jobs())
        self.assertEqual((RUN, EGGS, CATCH), jobs(**{module.EGGS_AFTER: True}))
        for name, more in {"没点头、选了这次只记不抓": dict(ticket=""), "只记下来": {"发现后": "记录并继续"}, "记下来就停": {"发现后": "记录并停止"}, "凭证过期了": dict(why="太久了。"),
                           "一张图都落不了地": dict(ground=()), "门还没打开": dict(ready=False), "跑的不是整张图": {"路线来源": "路线文件"}}.items():
            with self.subTest(name):
                self.assertEqual((RUN,), jobs(**more))
        self.assertEqual((EGGS,), jobs(EGGS, **{"路线来源": module.EGGS}))
        day = Day("两图都跑", ("run", "chest", "egg"), ("fls",), 1, ("fls",), ("xysg",))
        self.assertEqual((RUN, EGGS, CHEST), jobs(day=day), "今天只跑弗利斯，那张没有地形")
        self.assertEqual((RUN, EGGS, CHEST, CATCH), jobs(day=day, ground=("fls",)))
        import inspect
        body = inspect.getsource(KiboRouteTask._run_route)
        child, last, fit = body.index("self._start_child()"), body.rindex("KiboRouteTask._jobs(self, first, day, ticket)"), body.index("_settings_fit(self, doing)")
        self.assertTrue(child < last < fit, "助手接上以前问，会当成用自己的桌面、不去抓，星结键就漏查了")

    def test_the_rest_of_the_leg_still_flies_by_the_ground(self):
        """跑到一半去抓一只，飞过去那一程完了会把「按真实地形飞」「绕开首领」关掉：不摆回去，这一段后面又照老的障碍图选传送点，说附近没有。"""
        task = self.task()
        task._by_terrain = task._off_bosses = True
        with task._out_of_replay():
            self.assertEqual((False, False), (task._by_terrain, task._off_bosses), "去抓的那一程自己会绕开首领")
            task._by_terrain = True
            task._by_terrain = False                        # _backfill_point 收尾
        self.assertEqual((True, True), (task._by_terrain, task._off_bosses))

    def test_what_belongs_to_the_replay_comes_back(self):
        """回放、补漏用的状态收起来，办完原样摆回去：本来没有的，回来也没有。"""
        task = self.task()
        kept = dict(_owner_replay=True, _owner_region="xysg", _owner_horizon=.4, _backfill_blocked=[("xysg", (1., 2.))], _boss_looks={"甲"}, _backfill_again={"xysg"}, _transfer_failures=3)
        vars(task).update(kept)
        for broken in (False, True):
            try:
                with task._out_of_replay():
                    self.assertEqual((False, None, None, []), (task._owner_replay, task._owner_region, task._owner_horizon, task._backfill_blocked))
                    task._backfill_blocked.append(("xysg", (9., 9.)))
                    task._backfill_relocate, task._transfer_failures, task._exact_region = True, 5, "xysg"
                    if broken:
                        raise LaunchPaused("停")
            except LaunchPaused:
                pass
            self.assertEqual(kept, {name: vars(task)[name] for name in module.OUT_OF_REPLAY if name in vars(task)})

    def test_the_summary_still_reads_back(self):
        from src.kibo.run_summary import RunSummary
        summary = RunSummary()
        summary.maps["xysg"].segments["第 1 段"] = "到段尾"
        summary.maps["xysg"].sightings["甲"] = (1, 2, "画面")
        summary.catches = [NS(how=how) for how in ("caught", "gone", "spared", "left", "unsure")]
        line = summary.headline({"xysg": "新芽山谷"})
        self.assertIn("，抓到 1 只，留给你 3 只。", line)
        self.assertEqual((1, 1, 1, 0), run_index.head_numbers(line))


if __name__ == "__main__":
    unittest.main()
