"""打一场的循环。时间是假的，手是假的；整条线的用例拿离线对战当游戏，画面用假界面现画，读数、判断、按键全是真的代码。"""
import itertools
import json
import math
import random
import tempfile
import time
import unittest
import weakref
from collections import Counter
from dataclasses import replace
from functools import lru_cache
from heapq import heappop
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from src.kibo.battle import heads, hud, play, sim
from src.kibo.battle.arms import Arms
from src.kibo.battle.controller import Alert, Foe, Intent, Reading
from src.kibo.battle.hud import Enemy, Seen, Sign, Tag
from tests.test_battle_hud import Screen
from tests.test_battle_sim import DUMMY, TEAM

STRIKES = {"attack", "heavy_attack", "skill", "ultimate", "command_kibo", "counter"}
LEGS = {"forward", "back", "left", "right"}
WAYS = {"forward": 0., "back": 180., "left": -90., "right": 90.}       # 往镜头的哪边走


class Desk:
    """假的眼睛和手（play.Port）。每 55 毫秒截一帧，再过 50 毫秒送到；scene(t) 给那一刻的画面。"""
    EVERY, LATE, WORK = .055, .05, .012

    def __init__(self, scene, *, broken=(), stop_at=math.inf, dark_from=math.inf):
        self.scene, self.broken, self.stop_at, self.dark_from = scene, broken, stop_at, dark_from      # broken：助手说没按成的
        self.t = self.start = 100.
        self.why, self.wary = "", lambda t: False       # wary：别的线程起了疑心，先不许按的那一阵
        self.sent, self.held, self.jobs, self.said, self.turned = [], {}, [], [], []
        self.ui_at, self.touched = -math.inf, lambda name, t, down: None

    def now(self):
        return self.t

    def stopped(self):
        return self.why or ("你点了停止。" if self.t - self.start >= self.stop_at else "")

    def shot(self, after, wait):
        until = self.t + wait
        k = math.floor((self.t - self.LATE - self.start) / self.EVERY + 1e-6)
        if self.start + k * self.EVERY <= after + 1e-6 or k < 0:
            k += 1
        taken = self.start + k * self.EVERY
        if taken + self.LATE > until or taken - self.start >= self.dark_from:
            self.t = until
            return None
        self.t = max(self.t, taken + self.LATE) + self.WORK
        frame, ui = self.scene(taken - self.start)
        for job in self.jobs:
            if taken >= job[1]:
                job[1] = taken + job[0]
                job[2](frame, taken)
        self.ui_at = taken if ui else self.ui_at
        return play.Shot(frame, taken, ui)

    def _may(self):
        return not self.stopped() and not self.wary(self.t - self.start) and self.t - self.ui_at <= .3

    def down(self, name):
        assert name in play.KEYS, name
        if not self._may():
            return False
        if name in self.held:
            return True
        if name in self.broken:
            self.why = "已经停手：鼠标不在游戏画面里，没有按。"
            return False
        self.t += .001
        self.sent.append((round(self.t - self.start, 3), "down", name))
        self.held[name] = self.t
        self.touched(name, self.t - self.start, True)
        return True

    def up(self, name):
        if self.held.pop(name, None) is not None:
            self.sent.append((round(self.t - self.start, 3), "up", name))
            self.touched(name, self.t - self.start, False)

    def turn(self, degrees):
        """拆成很多小下推（camera.pieces），转个大弯要零点二秒，这中间什么都做不了。"""
        if self._may():
            self.turned.append((round(self.t - self.start, 3), degrees))
            self.t += .017 * min(12, math.ceil(abs(degrees) / 2))

    def release(self):
        for name in list(self.held):
            self.up(name)

    def aside(self, every, job):
        self.jobs.append([every, -math.inf, job])

    def read(self, part):
        return ""

    def say(self, text):
        self.said.append(text)

    # ---- 看结果 ----

    def pressed(self, *names):
        return [(t, name) for t, way, name in self.sent if way == "down" and (not names or name in names)]

    def strikes(self):
        return [t for t, _ in self.pressed(*STRIKES)]


def foe(size=29., x=960., hp=100., kind="小怪", locked=False, y=400, star=None):
    """头顶血条。size 是属性圆标的直径，越大越近。"""
    wide = size * (9.8 if kind == "精英" else 7.4)
    return Enemy(kind, Seen(hp, .9), box=(round(x - wide / 2), round(y), round(x + wide / 2), round(y) + 10), locked=locked, star=star)


class Eyes:
    """假的读数：画面就是一个字典，写了什么就读到什么。"""
    FULL = dict(in_battle=True, active=1, hp=(100, 100, 100), skill=False, ultimate=False, kibo=False, coop=False, alerts=(), foes=(), hurt=False,
                star=None, tags=(), dodge=3)        # tags 是几块名牌：(画面上哪里, 写着什么, 放大到几倍)，不写几倍的看 plate，再不写就当已经走到跟前；dodge 是还能闪几次
    PLATE = 1.12

    def __init__(self):
        self.hud = SimpleNamespace(foes=(), star=None, value=lambda name: None)
        self.text, self.hurt, self.flash_at, self.engaged, self.bitten_at = {}, False, -math.inf, None, -math.inf

    def read(self, frame, t, fast=True, slow=True):
        row = {**self.FULL, **frame}
        foes = row["foes"]
        got = Reading(t, alerts=row["alerts"] if fast else None)
        if slow:
            self.hud, self.hurt = SimpleNamespace(foes=foes, star=row["star"], value=row.get), row["hurt"]
            self.engaged, self.bitten_at = row.get("engaged"), row.get("bitten", -math.inf)       # 照技能栏的排法，游戏算不算在打，不写就是看不出来；最近一口是什么时候咬的
            told = None if foes is None else tuple(Foe(f.hp.value, kind=f.kind, locked=f.locked) for f in foes)
            got = replace(got, foes=told, **{name: row[name] for name in ("in_battle", "active", "hp", "skill", "ultimate", "kibo", "coop")})
        return got

    def bars(self, frame, t):
        return frame.get("foes", ()) if isinstance(frame, dict) else ()

    def tags(self, frame):
        if not isinstance(frame, dict):
            return ()
        if frame.get("tags", ()) is None:
            return None
        sized = [(x, y, more[0] if more else frame.get("plate", self.PLATE)) for (x, y), _, *more in frame.get("tags", ())]
        return tuple(Tag(x - 22 * size, y, size, .9) for x, y, size in sized)

    def label(self, frame, tag, ocr):
        return frame.get("plate_level", 9), next(text for (x, y), text, *_ in frame["tags"] if (x - 22 * tag.size, y) == (tag.x, tag.y))

    def special(self, frame, one):
        """rare 是哪几处头上写着 SPECIAL：横在画面上哪里。血条、放大了的名牌贴着画面最上边的，那一行在画面外面：和真的读数一样说看不到，不说没有。"""
        if (one.y < 22.6 * one.size if isinstance(one, Tag) else one.box[1] < 3.64 * play.where(one)[1]):
            return False
        x, y = (one.x + 22 * one.size, one.y - 12 * one.size) if isinstance(one, Tag) else ((one.box[0] + one.box[2]) / 2, one.box[1] - .38 * (one.box[2] - one.box[0]))
        return (.7, (round(x), round(y))) if isinstance(frame, dict) and any(abs(x - at) < 5 for at in frame.get("rare", ())) else None

    def words_due(self, t):
        return True

    def words(self, frame, t, ocr):
        level = frame.get("level")
        return {"foe_level": Seen(level, .8 if level else 0.)}


class Watch:
    """假的放哨：says(t) 说那一刻看到什么。"""
    def __init__(self, says=lambda t: play.NONE):
        self.says, self.start, self.sure, self.now, self.faint = says, 100., False, play.NONE, False

    def glance(self, frame, t):
        self.now = self.says(t - self.start)
        self.sure = self.sure or self.now == play.FOUND
        return self.now

    def far(self, frame, t):
        pass

    def clear_for(self, t):
        return t - self.start if self.now == play.NONE else 0.

    def settle(self, t):
        pass

    def firsts(self):
        return {}

    def vouch(self, since):
        self.start, self.says = since, lambda s, says=self.says, gone=self.start - since: says(s - gone)

    def again(self, t):
        self.start, self.says = t, lambda s, says=self.says, gone=t - self.start: says(s + gone)

    def hidden(self, since):
        pass

    def written(self, t, clue, place=None, clear=True):
        pass


def quiet(icons=lambda t: False):
    """真的放哨，小地图上的图标由 icons(开打以后第几秒) 说了算，画面上没有标记。"""
    look = play.Lookout()
    look._minimap, look.far = (lambda frame, t: icons(t - 100.)), (lambda frame, t: None)
    return look


def fight(scene, *, watch=None, minutes=3., level=None, seed=1, **desk):
    """scene(t) → 画面字典；返回 (结果, 手)。"""
    def shown(t):
        row = scene(t)
        return row, not row.get("menu")
    port = Desk(shown, **desk)
    one = play.Play(port, minutes=minutes, level=level, seed=seed, lookout=watch or Watch(), reader=Eyes())
    return one.run(), port


def still(**row):
    return lambda t: row


def still_shown(**row):
    return lambda t: (row, True)


class KeyTests(unittest.TestCase):
    def test_defaults_come_from_the_client_table(self):
        self.assertEqual(["mouse_left", "mouse_left", "e", "r", "q", "mouse_right", "shift", "mouse_middle"],
                         [play.key_for(name) for name in ("attack", "heavy_attack", "skill", "ultimate", "command_kibo", "counter", "dodge", "target")])
        self.assertEqual(["1", "2", "3", "w", "s", "a", "d"], [play.key_for(n) for n in ("swap1", "swap2", "swap3", "forward", "back", "left", "right")])

    def test_the_talk_key_is_never_a_fighting_key(self):
        """F 是合击，也是「对话」「采集」：群落旁边站着人、长着花，按下去打开的是对话。打的时候这个键发不出去，档案里写着合击也不会去按。"""
        self.assertNotIn("f", {play.key_for(name) for name in play.KEYS})
        end, port = fight(lambda t: dict(foes=(foe(hp=100 - 4 * t),), coop=True), minutes=.15)
        self.assertGreater(len(port.pressed("attack")), 3)

    def test_a_changed_key_is_used_but_never_one_that_opens_a_paid_page(self):
        self.assertEqual("x", play.key_for("counter", {"counter": "X"}))
        for key in ("f2", "F3", " f6 "):
            with self.assertRaisesRegex(ValueError, "付费"):
                play.key_for("skill", {"skill": key})
        for key in ("esc", "F4", "alt", ""):
            with self.assertRaisesRegex(ValueError, "菜单"):
                play.key_for("skill", {"skill": key})
        with self.assertRaises(KeyError):
            play.key_for("shop")


class FingerTests(unittest.TestCase):
    """意图变成按下和松开。"""

    def setUp(self):
        self.port = Desk(lambda t: ({}, True))
        self.port.ui_at = math.inf
        self.told = []
        self.brain = SimpleNamespace(pressed=lambda intent, t: self.told.append((intent.action, round(t - 100, 3))))
        self.hand = play.Fingers(self.port, self.brain, random.Random(3))

    def until(self, t):
        """时间一毫秒一毫秒地走到 t。"""
        while self.port.t < 100. + t:
            self.hand.tick()
            self.port.t += .001

    def give(self, action, **more):
        self.hand.take(Intent(action, "试", **more), self.port.t - .06)

    def test_a_tap_is_pressed_then_let_go_and_reported(self):
        self.give("attack")
        self.until(.3)
        (pressed, _, _), (freed, way, _) = self.port.sent
        self.assertTrue(.02 <= pressed <= .065, pressed)
        self.assertEqual("up", way)
        self.assertTrue(.04 <= freed - pressed <= .09, "太短游戏收不到，太长会变成重击")
        self.assertEqual("attack", self.told[0][0])
        self.assertAlmostEqual(pressed, self.told[0][1], delta=.002)

    def test_a_tap_the_game_ignores_is_not_a_blow(self):
        """连点里游戏不理的那一下：键照样点了，可不算又挥了一刀。"""
        answers = iter((None, False, None))
        self.brain.pressed = lambda intent, t: next(answers)
        counts = []
        for k in range(3):
            self.give("attack")
            self.until(.2 * (k + 1))
            counts.append((self.hand.count, self.hand.idle == self.hand.last["attack"]))
        self.assertEqual([(1, False), (1, True), (2, False)], counts)
        self.assertEqual(3, len(self.port.pressed("attack")))

    def test_a_stall_does_not_glue_two_taps_together(self):
        """连点时程序卡了 0.15 秒：该松的和该按的赶在一起。松开以后至少隔一两帧再按，不然游戏当成一直按着，过了四分之一秒就是重击。"""
        self.give("attack")
        while not self.port.sent:               # 刚点下去，还按着
            self.hand.tick()
            self.port.t += .001
        self.give("attack", at=100.2)
        self.port.t = 100.23
        self.until(.4)
        (_, _, _), (freed, way, _), (again, _, _) = self.port.sent[:3]
        self.assertEqual("up", way)
        self.assertGreaterEqual(again - freed, play.APART - .002, self.port.sent)
        self.assertEqual(2, len(self.port.pressed("attack")), "晚一点，不是不按了")

    def test_no_two_taps_are_alike(self):
        for k in range(12):
            self.give("attack")
            self.until(.3 * (k + 1))
        waits = [t - .3 * k for k, (t, _) in enumerate(self.port.pressed())]
        holds = [b[0] - a[0] for a, b in zip(self.port.sent[::2], self.port.sent[1::2])]
        self.assertEqual(12, len(waits))
        for rows, spread in ((waits, .015), (holds, .01)):
            self.assertGreater(max(rows) - min(rows), spread)
        self.assertLessEqual(max(waits), .066)

    def test_waits_for_the_moment_and_never_presses_too_late(self):
        self.give("counter", at=100.2, until=100.41, hit=100.45)
        self.until(.6)
        self.assertTrue(.17 <= self.port.pressed()[0][0] <= .23, self.port.sent)
        self.port.t = 100.7
        self.give("dodge", at=100.65, until=100.69, hit=100.73)
        self.until(1.)
        self.assertEqual(1, len(self.port.pressed()), "过了时候就作废，不补按")
        self.assertEqual(1, len(self.told))

    def test_heavy_is_held_long_enough_and_nothing_else_cuts_in(self):
        self.give("heavy_attack", hold_s=.25)
        self.until(.15)
        self.give("skill")
        self.until(.6)
        (down, _, name), (up, _, _) = self.port.sent
        self.assertEqual("heavy_attack", name)
        self.assertTrue(.26 <= up - down <= .34, up - down)

    def test_a_dodge_lets_go_of_the_heavy_first(self):
        self.give("heavy_attack", hold_s=1.2)
        self.until(.3)
        self.give("dodge", at=100.35, until=100.5, hit=100.54)
        self.until(.6)
        self.assertEqual([("down", "heavy_attack"), ("up", "heavy_attack"), ("down", "dodge"), ("up", "dodge")], [row[1:] for row in self.port.sent])
        self.assertLessEqual(self.port.sent[1][0], .31, "一知道就松，不等到要闪的那一刻")
        self.assertLessEqual(self.port.sent[2][0], .5)

    def test_an_urgent_one_replaces_what_is_still_waiting(self):
        self.give("attack")
        self.give("dodge", at=100.01, until=100.2, hit=100.24)
        self.until(.3)
        self.assertEqual(["dodge"], [name for _, name in self.port.pressed()])
        self.give("counter", at=100.35, until=100.5, hit=100.54)
        self.give("skill")
        self.until(.7)
        self.assertEqual(["dodge", "counter"], [name for _, name in self.port.pressed()], "普通的不能顶掉要紧的")

    def test_swaps_name_the_slot(self):
        self.give("swap", slot=3)
        self.until(.2)
        self.assertEqual("swap3", self.port.pressed()[0][1])

    def test_a_refused_press_is_not_reported(self):
        self.port.ui_at = 0.
        self.give("attack")
        self.until(.3)
        self.assertEqual(([], []), (self.port.sent, self.told))

    def test_dropping_lets_go_and_forgets(self):
        self.give("heavy_attack", hold_s=1.)
        self.until(.2)
        self.give("dodge", at=100.4, until=100.6, hit=100.64)
        self.hand.drop()
        self.until(.8)
        self.assertEqual(["down", "up"], [way for _, way, _ in self.port.sent])

    def test_holding_fire_keeps_the_dodge_that_is_about_to_go(self):
        for name, kept in (("dodge", 1), ("counter", 0)):
            self.setUp()
            self.give(name, at=100.1, until=100.3, hit=100.34)
            self.until(.05)
            self.hand.drop("dodge")
            self.until(.4)
            self.assertEqual(kept, len(self.port.pressed()), name)

    def test_standing_still_drops_the_dash_but_not_the_dodge(self):
        """像有特殊奇波，说了站住：约好闪着赶路的那一下作废，不然人又窜出去四米；躲招的那一下照样按，还没点的刀不点。"""
        for name, more, kept in (("dodge", {}, 0), ("dodge", dict(at=100.1, until=100.3, hit=100.34), 1), ("attack", {}, 0)):
            self.setUp()
            self.give(name, **more)
            self.hand.halt()
            self.until(.4)
            with self.subTest(name=name, **more):
                self.assertEqual(kept, len(self.port.pressed()))

    def test_doing_nothing_cancels_a_waiting_attack(self):
        self.give("attack")
        self.give("wait")
        self.until(.2)
        self.assertEqual([], self.port.sent)


class LookoutTests(unittest.TestCase):
    """两个信号，看到一眼就停手，看两眼才下结论；看不清不能说成没有。"""

    def setUp(self):
        self.seen = {}
        self.look = play.Lookout()
        self.look._minimap = lambda frame, t: self.seen.get(round(t, 2), False)

    def says(self, *times):
        return [self.look.glance(None, t) for t in times]

    def every(self, start, stop, step=.05):
        return [round(start + step * k, 2) for k in range(round((stop - start) / step))]

    def test_not_seeing_is_never_the_same_as_nothing_there(self):
        self.seen = {1.: None, 1.3: None}
        self.assertEqual([play.UNSURE, play.NONE, play.NONE], self.says(1., 1.05, 1.1))
        self.assertAlmostEqual(.05, self.look.clear_for(1.1))
        self.assertEqual([play.NONE, play.UNSURE, play.NONE], self.says(1.25, 1.3, 1.35), "看不清的那一眼就不许打，看清了马上接着打")
        self.assertAlmostEqual(.3, self.look.clear_for(1.35))
        self.seen = dict.fromkeys(self.every(1.4, 3.4))
        self.assertEqual({play.UNSURE}, set(self.says(*self.every(1.4, 3.4))))
        self.assertEqual(0., self.look.clear_for(3.4), "好一阵看不清，安静了多久从头数")

    def test_a_while_without_looking_starts_the_count_again(self):
        """过场里、两段之间没在看。回来第一眼干净，不等于中间没冒出来过：图标比奇波晚一会儿才出来。"""
        self.says(*self.every(1., 6.))
        self.assertGreater(self.look.clear_for(5.95), 4.9)
        self.assertEqual([play.NONE], self.says(9.))
        self.assertEqual(0., self.look.clear_for(9.))

    def test_one_look_holds_fire_a_whole_second_makes_it_certain_for_good(self):
        """第一眼就停手；站着看满一秒还在，才说有。"""
        self.seen = dict.fromkeys(self.every(1.1, 9.), True)
        got = dict(zip(times := self.every(1., 4.), self.says(*times)))
        self.assertEqual([play.NONE, play.MAYBE, play.MAYBE, play.FOUND, play.FOUND], [got[t] for t in (1.05, 1.1, 2.05, 2.1, 3.95)])
        self.seen = {}
        self.assertEqual([play.FOUND], self.says(20.), "说过有，以后一直是有")

    def test_a_flash_holds_fire_but_is_not_a_sighting(self):
        """2026-12-23 实机上一株会发绿光的花挡在前面，连着两帧认成了特殊奇波，人就跑开了，转一圈回来什么都没有。闪一下的只停手，不跑；安静了多久从头算。"""
        for long in (.05, .4, .9):
            look, seen = play.Lookout(), set(self.every(1.1, 1.1 + long))
            look._minimap = lambda frame, t: t in seen
            got = {t: look.glance(None, t) for t in self.every(1., 5.)}
            last = max(seen)
            with self.subTest(long=long):
                self.assertEqual({play.MAYBE}, {says for t, says in got.items() if 1.1 <= t < last + 1.48})
                self.assertEqual({play.NONE}, {says for t, says in got.items() if t < 1.1 or t > last + 1.52})
                self.assertAlmostEqual(4.95 - last - 1.55, look.clear_for(4.95), delta=.06)

    def test_says_what_it_saw_and_where(self):
        """认错了好找原因：是小地图的图标还是画面上的标记、有几分像、在哪里、是哪一张。"""
        look, icon = play.Lookout(), minimap(Screen(3), icon=True).img
        look.glance(minimap(Screen(3)).img, .9)
        self.assertIsNone(look.clue)
        look.glance(icon, 1.)
        by, score, (x, y), frame = look.clue
        self.assertEqual("小地图图标", by)
        self.assertTrue(.5 <= score <= 1. and math.dist((x, y), CIRCLE[:2]) <= CIRCLE[2] + 5, look.clue)
        self.assertIs(icon, frame)
        far = marker(minimap(Screen(3)), 28).img
        look.far(far, 1.05)
        by, score, (x, y), frame = look.clue
        self.assertEqual("画面标记", by)
        self.assertTrue(.5 <= score <= 1.)
        self.assertIs(far, frame)
        self.assertEqual("定位线程", self.told_by())

    @staticmethod
    def told_by():
        look = play.Lookout(lambda: True)
        look.glance(np.zeros((1080, 1920, 3), np.uint8), 1.)
        return look.clue[0]

    def test_one_left_behind_on_the_rim_is_not_a_sighting(self):
        """说好先不管的那只夹在小地图边上：每一个图标朝哪边、离圆心多远都报出去，说全是它的就当没看到。画面上的标记还要连米数一起问。"""
        look, said = play.Lookout(), []
        look.left = lambda: lambda icons, metres=None: said.append((icons, metres)) or answer
        icon = minimap(Screen(3), icon=True).img
        x, y, r = CIRCLE
        for answer, want in ((True, play.NONE), (False, play.MAYBE)):
            with self.subTest(answer=answer):
                self.assertEqual(want, look.glance(icon, 1. + answer))
                (((right, down),), metres) = said.pop()
                self.assertIsNone(metres)
                self.assertAlmostEqual(22 / r, right, delta=.04)
                self.assertAlmostEqual(-16 / r, down, delta=.04)
        look, look.left = play.Lookout(), look.left
        for answer, want in ((True, 0), (False, 1)):
            frame = marker(minimap(Screen(3), icon=True), 28).img
            look.glance(frame, 1.)
            said.clear()
            look.far(frame, 1.05)
            self.assertEqual((1, [28], want), (len(said[0][0]), said[0][1], len(look.marked)))
            self.assertEqual(1.05, look.far_at)
        look.left = lambda: None
        look.far(frame, 1.1)
        self.assertEqual(2, len(look.marked))

    def test_how_far_its_mark_says_it_is(self):
        """放着的那只只剩头顶的标记时，米数照样报出去。远处的小标记读不出米数的，说「远」：近处的画得大。一百米外的写三位数，不能只认两位说成十几米。"""
        for metres, text, want in ((82, None, 82), (28, None, 28), (28, "", None), (82, "", math.inf), (103, None, math.inf)):
            look, said = play.Lookout(), []
            look.left = lambda: lambda icons, metres=None: said.append((icons, metres)) or True
            frame = minimap(Screen(3)).img
            look.glance(frame, 1.)
            with self.subTest(metres=metres, text=text):
                shown = marker(minimap(Screen(3)), metres).img
                if text is not None:            # 底下那行字被盖住了
                    shown[314:350, 1060:1140] = 240
                look.far(shown, 1.05)
                self.assertEqual([([], [want])], said)
                self.assertEqual(0, len(look.marked))

    def test_another_one_under_the_rim_icon_still_stops_it(self):
        """放着的那只夹在边上，同一个方向、人跟前三十来米又来了一只，图标被边上那个压住一块，单看认不出来：照旧停。只有边上那一个的，当没看到。"""
        from apmap.bsm import special_kibo
        icon, body = special_kibo.load_template(), np.zeros((38, 38), np.uint8)
        cv2.fillPoly(body, [np.array(special_kibo.BODY)], 1)
        size, (x, y, r) = 38, CIRCLE
        for way in (30., 120., 217., 300.):
            for near, want in ((None, play.NONE), (.5, play.MAYBE), (.56, play.MAYBE)):
                screen = minimap(Screen(3))
                for far in (near, .73) if near else (.73,):
                    left, top = (round(at - size / 2) for at in (x + far * r * math.sin(math.radians(way)), y - far * r * math.cos(math.radians(way))))
                    screen.img[top:top + 38, left:left + 38][body > 0] = icon[body > 0]
                look = play.Lookout()
                look.left = lambda: lambda icons, metres=None: all(math.hypot(*one) >= .66 for one in icons)
                with self.subTest(way=way, near=near):
                    self.assertEqual(want, look.glance(screen.img, 1.))

    def test_it_comes_and_goes(self):
        """图标、标记闪一下没了，几秒以后又闪一下：两回加起来就算有，不能每回都当头一回。"""
        for signal in ("图标", "标记"):
            look = play.Lookout()
            seen = {1.1, 5.}
            look._minimap = lambda frame, t: signal == "图标" and t in seen
            got = []
            for t in self.every(1., 6.):
                if signal == "标记" and t in seen:
                    look.marked.append(t)
                got.append((t, look.glance(None, t)))
            self.assertEqual(play.MAYBE, dict(got)[1.1], signal)
            self.assertEqual(play.NONE, dict(got)[4.])
            self.assertEqual(play.FOUND, dict(got)[5.])

    def test_words_over_its_head_only_have_to_be_seen_twice(self):
        """头上写着 SPECIAL，名字前面写着异色、星彩：花草闪不出字来。看到一次就停手，隔一眼又看到、或者图标也看到过，就是有，不用站着看满一秒。"""
        for words, icon, want in (((1.1,), (), play.NONE), ((1.1, 1.1), (), play.NONE), ((1.1, 1.25), (), play.FOUND), ((1.1, 3.4), (), play.FOUND), ((1.1,), (3.,), play.FOUND)):
            look, got = play.Lookout(), {}
            look._minimap = lambda frame, t: t in icon
            for t in self.every(1., 5.):
                for _ in range(words.count(t)):
                    look.written(t, ("SPECIAL", .7, (900, 300), None))
                got[t] = look.glance(None, t)
            with self.subTest(words=words, icon=icon):
                self.assertEqual((play.NONE, play.MAYBE, want), (got[1.05], got[1.1], got[4.95]))
                self.assertEqual("SPECIAL" if not icon else None, look.clue and look.clue[0] if not icon else None)

    def written(self, *lines):
        """头上的字一眼一眼地写着：(时刻, 离血条横竖差几成宽, 看没看清楚)。返回 (哨兵, {时刻: 怎么说})。"""
        look, got = play.Lookout(), {}
        look._minimap = lambda frame, t: False
        for t in self.every(1., 6.):
            for at, place, clear in lines:
                if at == t:
                    look.written(t, ("SPECIAL", .45, (900, 300), None), None if place is None else (True, *place), clear)
            got[t] = look.glance(None, t)
        return look, got

    def test_two_looks_at_once_are_one_look(self):
        """12-30 玩家：精英怪叠在一起，红字 ELITE 认成了 SPECIAL，隔 0.05 秒的两眼就算准了，白等十八分钟。同一张画面错两次还是一次：要隔开一点、又写在血条的同一个地方才算准。
        没算准的这一阵一直是「像有」，一下都不打。"""
        same = (.0, -.38)
        look, got = self.written((1.1, same, False), (1.15, same, False), (1.4, same, False))
        self.assertEqual([play.MAYBE] * 6 + [play.FOUND], [got[t] for t in self.every(1.1, 1.45)], "隔开了、又在同一个地方：算准了")
        look, got = self.written(*((t, (.02 * n, -.38 + .07 * n), False) for n, t in enumerate(self.every(1.1, 2.1, .1)) if n < 2 or n > 5))
        self.assertEqual(play.MAYBE, got[1.65], "旁边另一条血条上的字，会错开")
        look, got = self.written(*((t, (0., -.38 + .07 * n), False) for n, t in enumerate(self.every(1.1, 2.5, .1))))
        self.assertEqual((play.MAYBE, play.FOUND), (got[2.05], got[2.2]), "写在哪里老对不上的，满一秒也下结论：不能一直停在「像有」，拖满五秒就当看不清走掉了")
        look, got = self.written((1.1, same, False), (3.5, (.01, -.36), False))
        self.assertEqual((play.NONE, play.FOUND), (got[3.], got[3.5]), "停一秒半没再看到的接着打，后来又看到就是有")
        look, got = self.written((1.1, (.0, -.38), False), (1.5, None, True))
        self.assertEqual(play.FOUND, got[1.5], "名字没有写在哪里这一说")

    def test_half_seen_is_never_nothing(self):
        """没算准就看不到了的，绝不能当没有接着打：真的那只会就这么给打死。只瞟到一眼、又没看清楚的，照旧停一秒半。"""
        for lines, want in ((((1.1, (0., -.38), False), (1.2, (0., -.38), False)), play.FOUND), (((1.1, (0., -.38), True),), play.FOUND), (((1.1, (0., -.38), False),), play.NONE),
                            (((1.1, None, True),), play.NONE)):
            look, got = self.written(*lines)
            last = max(at for at, *_ in lines)
            with self.subTest(lines=lines):
                self.assertEqual({play.MAYBE}, {says for t, says in got.items() if 1.1 <= t <= last + 1.45})
                self.assertEqual({want}, {says for t, says in got.items() if t > last + 1.55})

    def test_only_a_line_nobody_saw_clearly_is_faint(self):
        """只凭头上的字、又一眼都没看清楚的，回去看了没有就不用叫他。看清楚过一眼、图标亮过、标记看到过、定位线程说过有的，都不算。"""
        blurred = (1.1, (0., -.38), False), (1.5, (0., -.38), False)
        look, _ = self.written(*blurred)
        self.assertTrue(look.faint)
        for more in (look.icons, look.marked):
            more.append(3.)
            self.assertFalse(look.faint)
            more.clear()
        look.told = lambda: True
        self.assertFalse(look.faint)
        self.assertFalse(self.written(*blurred, (1.8, (0., -.38), True))[0].faint)
        self.assertFalse(play.Lookout().faint)

    def test_struck_since_is_not_faint(self):
        """从看到的那一眼起又挥过刀的，说不准就是给打没了：照旧叫他来。看到的同一刻正好按下去的那一刀不算。"""
        for name, blow, faint in (("attack", -math.inf, True), ("attack", 101.2, True), ("attack", 101.6, False), ("skill", 101.6, False), ("swap2", 101.6, False), ("dodge", 101.6, True)):
            one = play.Play(Desk(still_shown()), lookout=quiet(), reader=Eyes())
            for t in (101., 101.4):
                one.lookout.written(t, ("SPECIAL", .45, (900, 300), None), (True, 0., -.38), False)
            one.fingers.last[name] = blow
            self.assertEqual(faint, one.faint, (name, blow))
            one.seen_t = 160.
            self.assertEqual(faint, one.faint, "跑开的路上还是那句话")

    def test_gone_because_a_fight_began_is_not_a_flash(self):
        """打起来以后，图标和标记游戏都不显示：刚亮了不到一秒就打起来的，没了不等于看花了。早就安静下来的不算。"""
        for calm, want in ((1.2, play.FOUND), (2.7, play.FOUND), (2.9, play.NONE)):
            look = play.Lookout()
            look._minimap = lambda frame, t: t in (1.1, 1.3)
            for t in self.every(1., 5.):
                if t == 3.:
                    look.hidden(calm)
                last = look.glance(None, t)
            self.assertEqual(want, last, calm)
        self.assertEqual(play.NONE, last)

    def test_marker_over_the_head_counts_and_so_does_the_map_thread(self):
        self.says(*self.every(.5, 1.1))
        self.look.marked.append(1.1)
        self.assertEqual({play.MAYBE}, set(self.says(*self.every(1.1, 2.6))), "小地图一直干净，也抵不掉头顶看到的那一眼")
        self.look.marked.append(2.6)
        self.assertEqual([play.FOUND], self.says(2.65))
        both = play.Lookout()
        both._minimap = lambda frame, t: True
        both.marked.append(1.)
        self.assertEqual(play.FOUND, both.glance(None, 1.), "两个信号对上了，不用再等")
        self.assertEqual(play.FOUND, play.Lookout(lambda: True).glance(np.zeros((1080, 1920, 3), np.uint8), 1.))

    def test_the_evidence_goes_into_the_record(self):
        """说「像有」「有」的那一眼，是哪个信号、几分、在哪里写进记录，小地图那一圈和看到的那一块存下来。2026-12-23 认错的那次什么都没留，不知道是哪个信号错了。"""
        rows, clips, big, small = [], [], np.zeros((1440, 2560, 3), np.uint8), np.zeros((1440, 2560, 3), np.uint8)
        port = Desk(lambda t: (dict(foes=(foe(),)), True))
        watch = Watch(lambda t: play.NONE if t < 1. else play.MAYBE if t < 2. else play.FOUND)
        watch.circle, watch.clue, watch.firsts = (210., 180., 150.), None, lambda: {"字": 101.5}
        one = play.Play(port, minutes=.1, seed=1, lookout=watch, reader=Eyes(), diary=SimpleNamespace(
            row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *what: clips.append(what), folder=None, close=lambda: None))
        for says, clue, kept in ((play.MAYBE, ("画面标记", .7149, (800, 400), small), [(big, "小地图"), (small, "标记")]), (play.FOUND, ("小地图图标", .66, (200, 150), big), [(big, "小地图")]),
                                 (play.MAYBE, ("SPECIAL", .6, (800, 400), small), [(big, "小地图"), (small, "头上")]), (play.MAYBE, ("名字", None, (800, 400), small), [(big, "小地图"), (small, "头上")]),
                                 (play.FOUND, ("定位线程", None, None, big), [(big, "小地图")]), (play.NONE, None, []), (play.UNSURE, ("画面标记", .7, (1, 1), small), [])):
            rows.clear()
            clips.clear()
            watch.clue = clue
            one._tell(says, big)
            with self.subTest(says=says, clue=clue and clue[0]):
                self.assertEqual({"special": says, **({} if not kept else dict(by=clue[0], score=clue[1] and round(clue[1], 2), at=clue[2], signs={"字": 1.5}, plates=[]))}, {k: v for k, v in rows[0].items() if k != "t"})
                self.assertEqual([(id(frame), why, "像特殊奇波") for frame, why in kept], [(id(frame), why, what) for frame, _, why, what in clips])
        rows.clear()
        watch.clue = "SPECIAL", .44, (1067, 372), small, Sign(.44, (1067, 372), 37, -12, .62, False)
        with self.assertLogs("ok.kibo.notice", "INFO") as told:
            one._tell(play.MAYBE, big)
        self.assertEqual(dict(red=37, blue=-12, elite=.62, clear=False), {name: rows[0][name] for name in ("red", "blue", "elite", "clear")}, "两头颜色差多少、像 ELITE 几分、看没看清楚")
        self.assertIn("像 0.44 分，在画面 (1067, 372)，右头比左头红 37、蓝 -12（真的都在 26 以上），像 ELITE 0.62 分，没看清楚", told.output[0], "软件的日志里也有：玩家打包过来的，头一样看的是它")
        watch.clue = "画面标记", .7, (800, 400), small
        one._tell(play.MAYBE, big)
        self.assertEqual((520., 220., 680., 380.), clips[-1][1], "换算成 1920×1080 的坐标")
        self.assertTrue(clips[-2][1][0] < 157.5 - 112.5 + 1 and clips[-2][1][2] > 157.5 + 112.5 - 1, "整个圈都在里面")
        rows.clear()
        watch.clue = None
        one.run()
        self.assertEqual([play.MAYBE, play.FOUND], [row["special"] for row in rows if "special" in row])

    def test_the_number_in_the_corner_is_blacked_out(self):
        """存下来的小块画面会跟着玩家打包的日志发给作者：左下角的 UID 存的时候就涂黑，四周有黑边、画面不是 1080p 的也一样。别的地方原样，手上那张画面不动。"""
        with tempfile.TemporaryDirectory() as folder:
            for wide, edge in ((1920, 0), (2560, 0), (1280, 40)):
                high = wide * 9 // 16
                frame = np.zeros((high + 2 * edge, wide + 2 * edge, 3), np.uint8)
                frame[edge:edge + high, edge:edge + wide] = 200
                diary = SimpleNamespace(folder=Path(folder), _storage=play.run_pictures.share(Path(folder)))
                self.addCleanup(diary._storage.release)
                for box, dark in (((300, 950, 460, 1080), True), (((500, 990, 660, 1080)), True), ((300, 800, 460, 960), False), ((800, 950, 960, 1080), False)):
                    play.Diary._cut(diary, frame, box, "a.png")
                    part = cv2.imdecode(np.fromfile(Path(folder) / "a.png", np.uint8), cv2.IMREAD_COLOR)
                    k = wide / 1920
                    with self.subTest(wide=wide, box=box):
                        self.assertEqual((round((box[3] - box[1]) * k), round((box[2] - box[0]) * k)), part.shape[:2])
                        left = part[-round(40 * k):, :round((576 - box[0]) * k) - 2] if dark else part[:0]
                        self.assertFalse(left.any())
                        self.assertEqual(200, part[2, 2].min())
                        self.assertEqual(200, part[-3, -3].min() if box[2] > 580 or not dark else 200)
                self.assertEqual(200, frame[edge + high - 5, edge + 5].min())

    def test_a_watch_that_forgets_can_be_asked_again(self):
        """群落循环抓完一只，要再看看原地还有没有别的：图标没了就得说没有，不能一直说有。"""
        look = play.Lookout(keep=False)
        look._minimap = lambda frame, t: self.seen.get(round(t, 2), False)
        self.seen = {1.: True, 1.2: True, 2.1: True}
        says = lambda *times: [look.glance(None, t) for t in times]
        self.assertEqual([play.MAYBE, play.MAYBE, play.FOUND], says(1., 1.2, 2.1), "看满一秒才算有，和打的时候一样")
        self.assertEqual([play.FOUND, play.NONE], says(3., 4.))
        self.assertFalse(look.sure)
        self.seen[5.] = True
        self.assertEqual(play.FOUND, says(5.)[0], "十秒里又看到，还是有")

    def test_says_when_it_last_checked_the_whole_picture(self):
        """画面上的标记在别的线程里认。它要是停了，不能当成没有标记。"""
        self.assertEqual(-math.inf, self.look.far_at)
        with patch.object(play.screen_marker, "find", return_value=[]):
            self.look.far(np.zeros((1080, 1920, 3), np.uint8), 7.)
        self.assertEqual(7., self.look.far_at)
        with patch.object(play.screen_marker, "find", side_effect=RuntimeError("认不成")), self.assertRaises(RuntimeError):
            self.look.far(np.zeros((1080, 1920, 3), np.uint8), 8.)
        self.assertEqual(7., self.look.far_at)

    def test_a_painted_minimap_is_read_for_real(self):
        look = play.Lookout()
        plain, special = minimap(Screen(3)).img, minimap(Screen(3), icon=True).img
        self.assertEqual([play.NONE, play.NONE], [look.glance(plain, t) for t in (1., 1.05)])
        self.assertEqual([play.MAYBE, play.MAYBE, play.FOUND], [look.glance(special, t) for t in (1.1, 1.6, 2.15)])
        self.assertEqual(play.UNSURE, play.Lookout().glance(Screen(3).img, 1.), "没有小地图，不能说没有")
        far = play.Lookout()
        far.glance(plain, 1.)
        far.far(marker(minimap(Screen(3)), 28).img, 1.05)
        self.assertEqual([1.05], list(far.marked))

    def test_how_far_the_nearest_one_is(self):
        """小地图上钉在圆边的在四十来米开外，圆里头的当就在旁边；画面上的标记照它写的米数。说不准的是 0。"""
        from apmap.bsm import special_kibo
        x, y, r = CIRCLE
        size = round(38 * r / 123)
        icon = cv2.resize(special_kibo.load_template(), (size, size), interpolation=cv2.INTER_AREA)

        def away(*spots, metres=()):
            screen = minimap(Screen(3))
            for far, turn in spots:
                left, top = round(x + far * r * math.cos(turn) - size / 2), round(y + far * r * math.sin(turn) - size / 2)
                screen.img[top:top + size, left:left + size] = icon
            for n, one in enumerate(metres):
                marker(screen, one, 700 + 300 * n, 420)
            look = play.Lookout()
            look.glance(screen.img, 1.)
            return look.away(screen.img)

        self.assertEqual(math.inf, away())
        self.assertEqual(play.RIM_M, away((.76, .4)))
        self.assertEqual(0., away((.3, .4)), "圆里头的")
        self.assertEqual(0., away((.76, .4), (.3, 3.)), "一只在边上，一只在旁边")
        self.assertEqual(play.RIM_M, away((.76, .4), metres=(81,)))
        self.assertEqual(28., away((.76, .4), metres=(28,)), "画面上写着多近就多近")
        self.assertEqual(81., away(metres=(81,)), "小地图上没认出来，画面上写得清楚")
        with patch.object(play.screen_marker, "_metres", return_value=None):
            self.assertEqual(play.RIM_M, away((.76, .4), metres=(81,)), "米数没读出来，圆边上正好有它的图标")
            self.assertEqual(0., away((.76, .4), metres=(81, 28)), "多出来一处，不知道多远")
        self.assertEqual(0., play.Lookout().away(Screen(3).img), "没有小地图")

    def test_a_mark_far_away_is_not_beside_us(self):
        """捡宝箱：远处那只的浮标写着 412，小地图上的图标正好灭着。以前读不出来就当它在旁边，这个宝箱今天这一趟不捡了。开关关掉的照旧。"""
        from tests.test_screen_marker import written
        look, frame = play.Lookout(), written(minimap(Screen(3)), 412, 1100, 420, -6).img
        look.glance(frame, 1.)
        self.assertEqual(412., look.away(frame))
        with patch.object(play.far_sight, "ON", False):
            self.assertEqual(0., look.away(frame))
        near = marker(minimap(Screen(3)), 45, 1100, 420).img
        self.assertEqual(45., look.away(near))
        near[420 + 14:420 + 52, 1060:1140] = 240
        self.assertEqual(0., look.away(near), "读不出来的照旧当在旁边")

    def test_the_first_look_of_a_new_watch(self):
        """新换的放哨头一眼，小地图还没找着，问不了谁远谁近：浮标写着 412 的先不记，也不算看过了。写着 45 的、开关关着的照旧记。"""
        from tests.test_screen_marker import written
        far, near = written(minimap(Screen(3)), 412, 1100, 420, -6).img, marker(minimap(Screen(3)), 45, 1100, 420).img
        for frame, on, marked in ((far, True, 0), (near, True, 1), (far, False, 1)):
            look = play.Lookout()
            look.left = lambda: lambda icons, metres=None: False
            with self.subTest(on=on, marked=marked), patch.object(play.far_sight, "on", lambda: on):
                look.far(frame, 1.)
                self.assertEqual((marked, not marked), (len(look.marked), look.far_at == -math.inf))

    def test_the_marks_are_handed_on_with_how_far_they_say(self):
        """问能不能当没看到的时候，这一张上每个标记在哪、写着几米，放在 floats 里。没人问的不读。"""
        from tests.test_screen_marker import written
        look, seen = play.Lookout(), []
        frame = written(minimap(Screen(3)), 412, 1100, 420, -6).img
        look.glance(frame, 1.)
        look.left = lambda: lambda icons, metres=None: seen.append((look.floats, metres)) or True
        look.far(frame, 1.05)
        ((((right, metres, pinned),), away),) = seen
        self.assertEqual((412, False, [math.inf]), (metres, pinned, away))
        self.assertAlmostEqual(140 / 1080, right, delta=.01)
        look.left = lambda: None
        look.far(frame, 1.1)
        self.assertEqual((), look.floats)

    def test_only_what_is_inside_the_ring_is_an_icon(self):
        """实机 20261225_065351：圆圈外面画面里的紫色光点，两回当成小地图图标，停手飞回去白看了一趟。图标最远到半径的八成多。圈外有个更像的，也不能把圈里真的挡住。"""
        from apmap.bsm import special_kibo
        x, y, r = CIRCLE
        size = round(38 * r / 123)
        icon = cv2.resize(special_kibo.load_template(), (size, size), interpolation=cv2.INTER_AREA)

        def drawn(*spots):
            img = minimap(Screen(3)).img
            for far, turn, pale in spots:
                left, top = round(x + far * r * math.cos(turn) - size / 2), round(y + far * r * math.sin(turn) - size / 2)
                img[top:top + size, left:left + size] = cv2.addWeighted(icon, 1 - pale, img[top:top + size, left:left + size], pale, 0)
            return img
        for turn in (.46, .84, 2.3):
            for spots, says in ((((1.1, turn, 0),), play.NONE), (((1.06, turn, 0),), play.NONE), (((.84, turn, 0),), play.MAYBE),
                                (((1.1, turn, 0), (.8, turn + 1.6, .25)), play.MAYBE)):
                look = play.Lookout()
                with self.subTest(turn=turn, spots=spots):
                    self.assertEqual(says, look.glance(drawn(*spots), 1.))
                    if says == play.MAYBE:
                        self.assertLess(math.dist(look.clue[2], CIRCLE[:2]), .9 * r)

    def test_shape_alone_does_not_make_a_marker(self):
        """真截图里认出的 10 处，6 处是头发、树叶、地图花纹和队伍栏上的图标：形状像，颜色不像。队伍栏一直在，会把每一场都误停掉。"""
        for size in (1080, 1440):
            for kind, seen in (("灰", []), ("", [1.]), ("亮", [1.])):
                for x, y in ((1100, 300), (1864, 186)):
                    img = marker(minimap(Screen(3)), 28, x, y, kind).img
                    img = img if size == 1080 else cv2.resize(img, (2560, 1440), interpolation=cv2.INTER_CUBIC)
                    look = play.Lookout()
                    with self.subTest(size=size, kind=kind, x=x):
                        look.far(img, 1.)
                        self.assertEqual(seen, list(look.marked))

    def test_a_fake_that_is_always_there_does_not_hide_the_real_one(self):
        """队伍栏上一直有个形状一样、没有颜色的，不能把真的挡在后面。"""
        img = marker(marker(minimap(Screen(3)), 6, 1864, 186, "灰"), 91, 700, 500, "亮").img
        look = play.Lookout()
        before = img.copy()
        look.far(img, 1.)
        self.assertEqual([1.], list(look.marked))
        self.assertTrue(np.array_equal(before, img), "画面是大家共用的，不能改")

    def test_the_icon_counts_even_when_the_ring_is_covered(self):
        """特效盖住了小地图的圈，图标还看得见：一样算看到了，不能只说「看不清」。"""
        look = play.Lookout()
        look.glance(minimap(Screen(3)).img, 1.)
        ring = look.circle
        for icon, says in ((False, play.UNSURE), (True, play.MAYBE)):
            covered = minimap(Screen(3), icon=icon).img
            x, y, r = CIRCLE
            cv2.ellipse(covered, (round(x), round(y)), (round(r), round(r)), 0, 0, 360, (90, 104, 92), 14)
            cv2.rectangle(covered, (40, 125), (260, 230), (90, 104, 92), -1)
            self.assertEqual(says, look.glance(covered, 1.05 if not icon else 1.1), icon)
        with patch.object(play, "detect_minimap", return_value=(900., 500., 45.)):
            look.glance(covered, 2.2)
        self.assertEqual(ring, look.circle, "看不清的时候找到的是别的圆，不能拿来换")


class PurseTests(unittest.TestCase):
    def feed(self, *looks, every=.2):
        purse = play.Purse()
        for k, rows in enumerate(looks):
            purse.take(rows, k * every)
        return purse.count

    def test_only_what_comes_in_at_the_top_is_new(self):
        """12-27 那晚的样子：一行约 41 个像素，新的从上面冒出来，老的往下挪、从下面淡掉。"""
        for name, looks, want in (("一只", ((), (708,), (708,), (708,)), 1), ("一刀两只", ((), (708, 750), (708, 750)), 2),
                                  ("往下挪了两格还是它", ((708,), (708,), (790,), (790,)), 1), ("上面又来一只", ((708,), (708,), (708, 750), (708, 750), (708, 790)), 2),
                                  ("只闪了一眼的不算", ((708,), (), (), ()), 0), ("漏看一眼的不算新的", ((708,), (708,), (), (708,), (708,)), 1),
                                  ("两行里漏看下面那行", ((708, 750), (708, 750), (708,), (708, 750), (708, 750)), 2), ("没看清的那几眼不算", ((708,), None, (708,), None), 1),
                                  ("老的淡掉以后又倒一只", ((750,), (750,), (), (), (), (), (708,), (708,)), 2)):
            with self.subTest(name):
                self.assertEqual(want, self.feed(*looks))


class TallyTests(unittest.TestCase):
    def feed(self, *rows):
        """每 0.1 秒一次，每次给几条血条。"""
        count = play.Tally()
        for k, foes in enumerate(rows):
            count.take(foes, k * .1)
        return count

    def test_looks_go_with_the_bar(self):
        """漏看了一眼，满血的又在旁边两百点露出来：对得上号，可也可能是它倒了、另一只正好冒出来，头上有没有 SPECIAL 从头看。原地闪一下的、没漏看过的不用。
        只看得到星的时候，旁边冒出来一条、星却不在它底下的，也从头看；星就在它底下的才是它。"""
        for x, missed, kept in ((760, True, True), (960, True, False), (800, False, True)):
            count = play.Tally()
            count.take((foe(x=760),), 1.)
            count.rows[0].clean = count.rows[0].again = 30
            count.take(() if missed else (foe(x=780),), 1.11)
            count.take((foe(x=x),), 1.22)
            with self.subTest(x=x, missed=missed):
                self.assertEqual([(30, 30) if kept else (1, 0)], [(row.clean, row.again) for row in count.rows if row.seen == 1.22])
        for locked in (True, False):
            count = play.Tally()
            count.take((foe(x=1000, y=100, locked=True),), 1.)
            count.rows[0].clean = count.rows[0].again = 30
            count.take((), 1.11, star=(1000, 60))
            count.take((foe(x=970, y=113, locked=locked),), 1.22, star=None if locked else (995, 66))
            with self.subTest(locked=locked):
                self.assertEqual([(30, 30) if locked else (1, 0)], [(row.clean, row.again) for row in count.rows])

    JUMPY = (       # 20261230_071853 第 87 场 3253.3 到 3260 秒，只抄数字：(几秒, 几条血条 (精英?, 血, 左右几度, 圆标, 锁没锁, 圆标上认成什么), 星)；(几秒, 自己转了几度, 空)
        (10.34, ((1, 84.2, -14, 35.6, 1, "风光水?"),), None),
        (10.52, ((1, 31.6, -14, 37.8, 1, "风光水"),), None), (10.7, (), (724, 270)), (10.83, (), (718, 171)), (10.95, (), (718, 161)), (11.14, (), (728, 191)), (11.25, (), None),
        (11.4, (), (739, 248)), (11.61, (), (738, 309)), (11.72, (), (736, 283)), (11.88, (), (732, 268)), (12.02, ((0, 100, 7, 15.3, 0, "风光"),), (732, 284)),
        (12.24, ((1, 80.2, -14, 37.7, 1, "风光水"), (0, 100, 7, 15.3, 0, "风光"),), None), (12.31, ((1, 80.1, -15, 38.9, 1, "风光"), (0, 100, 6, 15.5, 0, "风光"),), None),
        (12.46, ((1, 80, -17, 43.4, 1, "风光"), (0, 100, 5, 15.3, 0, "风光"),), None), (12.57, ((1, 29.7, -19, 40.5, 1, "风光"),), None), (12.74, ((0, 100, 5, 14.2, 0, "风光"),), (784, 282)),
        (12.85, ((0, 100, 5, 13.4, 0, "风光"),), (812, 214)), (13.0, ((0, 100, 4, 12.8, 0, "风光"),), (810, 198)), (13.24, ((1, 84.9, -9, 21.6, 1, "风光"), (0, 100, 3, 12, 0, "风光"),), None),
        (13.43, ((1, 80.7, -9, 21.6, 0, "风光"), (0, 100, 3, 11.9, 0, "风光"),), None), (13.65, ((1, 81.3, -8, 20.7, 1, "风光雷?"), (0, 100, 2, 11.4, 0, "风光"),), None),
        (13.79, ((1, 80.5, -3, 24.6, 1, "风光水?"), (0, 100, 3, 11.6, 0, "风光"),), None), (13.92, ((1, 80.1, 1, 34.8, 0, "风光"),), None), (14.12, ((0, 100, -9, 11.6, 0, "风光"),), None),
        (14.29, ((1, 59.8, 25, 26.9, 0, "风光水?"), (0, 80.9, 29, 12.7, 0, "雷"),), None), (14.48, 20, None), (14.84, ((1, 80.3, 16, 18.7, 1, "风光"), (0, 57.5, 14, 10.8, 0, "雷"),), None),
        (14.92, ((0, 13.8, 14, 19.6, 1, "风光"),), None), (15.06, ((0, 12.1, 14, 18.9, 1, "风光"),), None), (15.3, ((0, 24.7, 14, 10.9, 1, "雷"),), None),
        (15.38, ((1, 31.2, 14, 18, 1, "风"), (0, 56.5, 13, 10.9, 0, "雷"),), None), (15.53, ((1, 3, 10, 16.8, 1, ""),), None),
        (15.75, ((1, 80.3, 18, 26.4, 0, "风光暗?"), (0, 79.8, 13, 12, 0, "雷"),), None), (15.83, ((1, 80.1, 19, 28.8, 0, "风光水?"), (0, 100, 13, 10, 0, "雷"),), None),
        (15.95, ((0, 80.4, 12, 12.4, 0, "雷"),), None), (16.11, ((1, 15.2, 23, 28.3, 0, "风光"),), None), (16.3, 18, None), (16.33, None, None), (16.58, None, None), (16.68, None, None),
        (16.77, (), None), (16.97, ((0, 14.9, -4, 10, 0, "雷"),), None),)

    def elite(self, coins=1, rows=JUMPY):
        """返回 (数到几只, 那条大的露面时刻都有哪几个)。"""
        count, born = play.Tally(), set()
        count.helped = True
        for at, foes, star in rows:
            t = 100. + at
            if isinstance(foes, (int, float)):
                count.turned(foes)
                continue
            seen = [replace(foe(size=size, x=960 + 960 * math.tan(math.radians(side)), y=300, hp=hp, kind="精英" if big else "小怪", locked=bool(held)), elements=Seen(tuple(play.ELEMENTS.index(one) for one in marks if one != "?"), .9))
                    for big, hp, side, size, held, marks in foes or ()]
            count.take(None if foes is None else seen, t, hands=math.inf, since=100., star=star, coins=coins)
            born |= {round(row.born - 100., 2) for row in count.rows if row.seen == t and (row.kind == "精英" or row.size >= 30)}
        return count, sorted(born)

    def test_an_elite_whose_bar_jumps_is_still_one(self):
        """画面上精英一直是那一只，剩八成血，读数却在 100、30、80、3 之间来回跳：跳高一回以前就当成新来的，不见一回就数一只，三十秒里数到了八只，够数走了，漏了两只。
        来路看清、掉落也看得清的（coins 有数）：露面时刻不变，精英不见了、掉落没多一行的不算倒。剩下数错的那一只是旁边那条十个像素的小血条，照旧。"""
        old, born = self.elite(None)
        self.assertGreaterEqual(old.kills, 2, "老样子")
        self.assertGreater(len(born), 1)
        new, born = self.elite()
        self.assertEqual([10.34], born)
        self.assertLessEqual(new.kills, 1)
        self.assertFalse([one for one in new.gone if one[1] > 30.])

    @staticmethod
    def big(hp=80., x=960, size=36., marks=(2, 8), **more):
        return replace(foe(size=size, x=x, y=300, hp=hp, kind="精英", **more), elements=Seen(marks, .9))

    def test_an_elite_that_really_falls_is_one(self):
        """精英真倒了，掉落多一行：只加一只。没正挨着刀、掉落又没多出来的先不算，等左边那一行（Play._loot）。正挨着刀没了的、残血没了的，和以前一样当场算。"""
        for hp, coins, last, want in ((80., 2, 101.8, 1), (80., 1, 101.8, 1), (80., 1, 100.5, 0), (20., 1, 100.5, 1)):
            count = play.Tally()
            count.helped = True
            for k in range(20):
                count.take([self.big(hp, locked=True)], 100. + .1 * k, blow=last if k > 18 else 101., hands=math.inf, since=100., coins=1)
            for k in range(20, 45):
                count.take([], 100. + .1 * k, blow=last, hands=math.inf, since=100., coins=coins)
            with self.subTest(hp=hp, coins=coins, last=last):
                self.assertEqual((want, []), (count.kills, count.rows))

    def test_when_a_big_bar_is_not_the_same_one(self):
        """不见了一秒的、掉落多了一行的、旁边有两条大的、圆标对不上的、写过 SPECIAL 的、挪出去老远的、本来就只剩一口气的：都当新冒出来的，露面从头数两秒。"""
        for name, gap, more, setup, kept in (("就是它", .3, {}, None, True), ("一秒以后", 1., {}, None, False), ("掉落多了", .3, dict(coins=2), None, False), ("圆标", .3, dict(marks=(4,)), None, False),
                                             ("挪远了", .3, dict(x=1300), None, False), ("特殊的", .3, {}, lambda row: setattr(row, "rare", True), False), ("不打的", .3, {}, lambda row: setattr(row, "skip", True), False),
                                             ("老样子", .3, dict(coins=None), None, False)):
            coins = more.pop("coins", 1)
            count = play.Tally()
            for k in range(20):
                count.take([self.big(80. if k < 10 else 30.)], 100. + .1 * k, coins=1 if coins else None)
            row = count.rows[0]
            row.clean = row.again = 9
            setup and setup(row)
            row.highs = row.highs and (*row.highs[:-1], (row.seen - .5, 80.), row.highs[-1])
            count.take([self.big(100., **more)], 101.9 + gap, coins=coins)
            now = next(one for one in count.rows if one.seen == 101.9 + gap)
            with self.subTest(name):
                self.assertEqual((100., 9) if kept else (101.9 + gap, 0), (now.born, now.clean))
        count = play.Tally()
        for k in range(20):
            count.take([self.big(80.), self.big(80., x=1250)], 100. + .1 * k, coins=1)
        count.take([self.big(100.), self.big(100., x=1240)], 102.2, coins=1)
        self.assertFalse([row for row in count.rows if row.kept == 102.2], "旁边有两条精英的，走老办法")

    def test_worn_down_and_gone_is_one_kill(self):
        rows = [[foe(hp=100 - 5 * k)] for k in range(15)] + [[]] * 20
        self.assertEqual(1, self.feed(*rows).kills)

    def test_untouched_or_walked_out_of_view_is_not(self):
        self.assertEqual(0, self.feed(*[[foe(hp=100)]] * 5, *[[]] * 20).kills)
        self.assertEqual(0, self.feed(*[[foe(hp=100 - 5 * k, x=1300 + 24 * k)] for k in range(10)], *[[]] * 20).kills)

    def test_what_is_left_of_it(self):
        """掉过血、不见了的，不一定是倒了。那一刀不是冲着它去的（没锁着它，锁着旁边那只挥的）：还剩一多半的不算；剩三成的，不见以前一秒里得出过手；
        眼前就有一条一样多的，是同一条记成了两条。锁着它挥的，剩多少都算。"""
        for hp, blow, beside, locked, kills in ((60, 1.9, 90, False, 0), (30, 1.9, 90, False, 1), (30, .8, 90, False, 0), (30, 1.9, 30.5, False, 0), (30, 1.9, 40, False, 1), (60, 1.9, 90, True, 1)):
            count = play.Tally()
            for k in range(50):
                other = foe(x=1200, hp=100. if k < 3 else beside, locked=not locked)
                count.take([other, *([foe(x=900, hp=100. if k < 3 else hp, locked=locked)] if k < 20 else [])], k * .1, blow=blow if k * .1 > blow else -math.inf, lock=True, hands=blow if k * .1 > blow else .1, since=0.)
            with self.subTest(hp=hp, blow=blow, beside=beside, locked=locked):
                self.assertEqual(kills, count.kills)
                self.assertEqual([30] if beside == 30.5 else [], count.alike, "只因为旁边有一条一样多的才没数：留个底，实机拿左边的掉落对")

    def test_the_one_that_comes_back_was_never_down(self):
        worn = [[foe(hp=100 - 5 * k)] for k in range(10)]
        self.assertEqual(0, self.feed(*worn, *[[]] * 20, [foe(hp=52)], [foe(hp=52)]).kills)
        self.assertEqual(1, self.feed(*worn, *[[]] * 20, [foe(hp=100, x=600)], [foe(hp=100, x=600)]).kills, "满血的是另一只")

    def test_who_is_new_here(self):
        """满血的挨了一刀，不见了半秒又冒出来，当成新来的：可能一下打死了它，原地又来一只。没挨刀的只是被挡住了，不算；
        预警的闪光盖着的那一会儿不算不见；太远的、掉过血的不管。"""
        def newest(gap, lit=(), blow=.45, **more):
            count = play.Tally()
            for k in range(20):
                count.take([] if 5 <= k < 5 + gap else [foe(**(more if k >= 5 else {}))], k * .1, k in lit, blow)
            return round(count.newest(19 * .1), 1) if count.newest(19 * .1) > -math.inf else None
        self.assertEqual([0., 0., 1., 0.], [newest(0), newest(2), newest(5), newest(5, range(5, 10))])
        self.assertEqual([1., 1.], [newest(5, range(5, 7)), newest(5, range(9, 10))], "只盖着一小会儿的照样算不见了")
        self.assertEqual([0., 1., 1.], [newest(5, blow=-9.), newest(5, blow=-9., x=1200), newest(13, blow=-9.) - .8], "挪出一大截的、不见了太久的，还是新来的")
        self.assertEqual(1., newest(5, blow=.95), "看不见的这会儿又挥过一刀，说不定就打死了")
        self.assertEqual([None, None], [newest(5, size=8.), newest(5, hp=60.)])

    def test_a_little_at_a_time_adds_up(self):
        """血厚的一眼只少一点点，和上一眼比永远看不出来，要攒着算。读数自己抖一格不算。"""
        self.assertGreater(self.feed(*[[foe(hp=100 - .04 * k)] for k in range(200)]).hurt_at, 15.)
        self.assertEqual(-math.inf, self.feed(*[[foe(hp=60 + k % 2)] for k in range(200)]).hurt_at)
        for wrong in (3.5, -3.5):
            self.assertEqual(-math.inf, self.feed(*[[foe(hp=80 + wrong * (k % 5 == 0))] for k in range(200)]).hurt_at, "读数允许差三点五，单独一眼不作数")

    def test_one_bad_reading_is_not_a_kill(self):
        rows = [[foe(hp=70 if k < 30 else 45 if k == 30 else 69)] for k in range(80)]
        rows = [[foe(hp=100)]] * 5 + rows
        self.assertEqual(0, self.feed(*rows).kills)

    def test_almost_gone_waits_as_long_as_it_would_take(self):
        """血剩一点点时认不出血条（真读数的短处），不见了不等于打倒了：照刚才掉血的快慢再等一会儿。"""
        for pace, wait in ((40, 1.2), (2., 6.)):
            rows = [[foe(hp=100 - pace * k * .1)] for k in range(1000) if pace * k * .1 < 92]
            count = self.feed(*rows)
            last = (len(rows) - 1) * .1
            for k in range(1, 80):
                count.take((), last + k * .1)
                if abs(k * .1 - wait) > .15:
                    self.assertEqual(k * .1 < wait, count.faint(last + k * .1) and not count.kills, (pace, k))
            self.assertEqual(1, count.kills)
        count = self.feed(*[[foe(hp=100 - 4 * k)] for k in range(24)])
        self.assertTrue(count.faint(2.6))
        self.assertFalse(count.faint(30.), "画面一直看不准、没再数过，也不能一直当它还剩一口气")

    def test_the_one_next_to_it_is_not_the_one_that_fell(self):
        rows = [[foe(hp=100 - 6 * k, x=900), foe(hp=100, x=1010)] for k in range(16)] + [[foe(hp=100, x=1010)]] * 30
        self.assertEqual(1, self.feed(*rows).kills)
        crowd = [foe(hp=100, x=930), foe(hp=100, x=1160)]
        rows = [[foe(hp=100 - 6 * k, x=700), *crowd] for k in range(16)] + [crowd] * 30 + [[foe(hp=100 - 6 * k, x=930), crowd[1]] for k in range(16)] + [crowd[1:]] * 30
        self.assertEqual(2, self.feed(*rows).kills, "三只挨着站，一只一只打倒")
        rows = [[foe(hp=100 - 6 * k, x=900)] for k in range(16)] + [[foe(hp=100, x=950)]] * 30
        self.assertEqual(1, self.feed(*rows).kills, "刚打倒，旁边又来了一只满血的")

    def test_one_blow_kill_is_judged_at_the_moment_it_vanished(self):
        """一下倒的，血条一点没掉就没了：正好刚挥过刀才算。紧接着去打下一只的那几刀不影响。"""
        for blow, kills in ((.95, 1), (-9., 0)):
            count = play.Tally()
            for k in range(40):
                count.take([foe(x=800)] * (k < 10) + [foe(x=1200)], k * .1, blow=blow if k < 14 else 1.9)
            self.assertEqual(kills, count.kills)

    # 2026-12-23 实机第二处的嘟噜：它自己冲过来，一直锁着站在跟前六秒，我们一下没打。血条右边那一截时不时被自己的身子挡住：(第几秒, 血, 在镜头哪边几度, 圆标多大)
    BEHIND_OUR_BACK = ((117.43, 100, -7, 23.8), (117.59, 100, -7, 23.9), (117.68, 100, -7, 24.1), (117.81, 100, -7, 25.4), (117.97, 100, -8, 25.5), (118.22, 46.6, -7, 26.1), (118.37, 100, -7, 26.2),
                       (118.47, 100, -14, 50.1), (118.62, 100, -4, 43.1), (118.81, 100, -4, 35.3), (118.93, 100, -4, 32.2), (119.06, 100, -5, 29.7), (119.18, 68.1, -5, 27.6), (119.31, 70.1, -5, 26.4),
                       (119.43, 73.7, -4, 26.4), (119.65, 76.2, -4, 22.7), (119.78, 100, -3, 22.7), (119.94, 100, -4, 20.), (120.03, 100, -5, 18.4), (120.16, 100, -5, 17.), (120.34, 100, -4, 15.7),
                       (120.46, 100, -3, 15.5), (120.59, 100, -2, 16.1), (120.72, 100, -3, 17.), (120.84, 100, -4, 18.6), (120.96, 100, -4, 20.5), (121.15, 79.4, -5, 24.7), (121.28, 76.4, -5, 27.6),
                       (121.41, 100, -7, 28.), (121.53, 100, -8, 29.5), (121.65, 93, -8, 32.8), (121.78, 100, -9, 30.5), (122.03, 97.9, -9, 31.9), (122.28, 100, -9, 29.1), (122.54, 99.1, -9, 30.5),
                       (122.78, 100, -9, 30.1), (123.03, 80, -9, 30.8), (123.15, 100, -9, 30.7), (123.25, 100, -10, 31.1), (123.43, 100, -11, 32.8))

    def test_a_bar_half_behind_our_own_back_is_still_the_same_one(self):
        """血读得忽低忽高，可一直锁着、没挪窝：还是那一只，不是倒了一只又来一只。挨了刀真不见了，才数一只。"""
        for sure in (.6, .8):               # 看不到槽的尽头时，血是照圆标大小推的，把握只有六成；看错了、把握却高的也有
            count, x = play.Tally(), lambda side: 960 + 960 * math.tan(math.radians(side))
            bar = lambda hp, side, size: replace(foe(size=size, x=x(side), hp=hp, locked=True), hp=Seen(hp, sure if hp < 95 else .9))
            for t, hp, side, size in self.BEHIND_OUR_BACK:
                count.take([bar(hp, side, size)], t, blow=114.17, lock=True, hands=114.17)
            with self.subTest(sure=sure):
                self.assertEqual((0, 1, 117.43), (count.kills, len(count.rows), count.rows[0].born))
                for t, hp, side, size in ((123.56, 100, -12, 33.), (123.81, 100, -14, 32.7), (123.94, 23.5, -14, 31.6)):
                    count.take([bar(hp, side, size)], t, blow=123.48 if t < 123.9 else 123.88, lock=True, hands=123.48)
                for k in range(30):
                    count.take([], 124.06 + k * .12, blow=123.88, lock=False, hands=123.88)
                self.assertEqual((1, []), (count.kills, count.rows))

    def test_one_met_with_its_last_breath_counts_too(self):
        """一露面就只剩一成二，再打几下血条就认不出来了，然后没了：那几刀打的就是它，算一只。没再挥过刀的，说不准去哪了，不算。"""
        for blow, kills in ((1.4, 1), (-9., 0)):
            count = play.Tally()
            for k in range(90):
                count.take([foe(hp=12)] if k < 10 else [], k * .1, blow=blow if k > 13 else -math.inf)
            with self.subTest(blow=blow):
                self.assertEqual(kills, count.kills)

    def test_nobody_falls_unless_we_struck(self):
        """从它露面到不见，我们一下都没打过：血读成多少都不算倒。技能、自己的奇波打的也算打过（剩一成血的；剩得多的见下面 test_what_is_left_of_it）。"""
        for hands, kills in ((98., 0), (100.5, 1), (99.8, 1), (math.inf, 1)):
            count = play.Tally()
            for k in range(60):
                count.take([foe(hp=100 - 5 * min(k, 18))] if k < 20 else [], 100 + k * .1, blow=hands if hands < 200 else -math.inf, hands=hands)
            with self.subTest(hands=hands):
                self.assertEqual(kills, count.kills)

    def locked_blow(self, after, before=({900: True, 1010: False},), blow=.95):
        """锁着一只满血的挥了一刀：头一秒看到 before 里的，以后每 0.1 秒依次看到 after 里的，都是 {在哪里: 锁没锁着}，看完了就一直是最后那样。"""
        count = play.Tally()
        for k in range(40):
            seen = before[0] if k < 10 else after[min(k - 10, len(after) - 1)]
            count.take([foe(x=x, locked=held) for x, held in seen.items()], k * .1, blow=blow if k >= 10 else -math.inf, led=k >= 10, lock=k < 10 or any(seen.values()))
        return count

    def test_the_neighbour_slides_into_the_place_of_the_one_that_fell(self):
        """锁着的一刀倒了，锁定换到旁边那只，镜头跟着转，旁边那只的血条正好挪到倒了的那只的位置：倒了一只，剩下的还是原来那只，不是新来的。"""
        count = self.locked_blow([{905: False}] * 5 + [{960: True}])
        self.assertEqual((1, 1, 0.), (count.kills, len(count.rows), count.rows[0].born))
        count = self.locked_blow([{905: False}] * 5 + [{960: True}], before=({900: True},))         # 旁边那只先前被挡着，没看到过
        self.assertEqual((1, 1), (count.kills, len(count.rows)))
        self.assertGreater(count.rows[0].born, 1., "没见过的当新来的，先看清两秒")
        count = self.locked_blow([{905: False}] * 5 + [{960: True}], before=({900: True, 1300: False},))         # 镜头一眼转了二十度
        self.assertEqual((1, 1, 0.), (count.kills, len(count.rows), count.rows[0].born))

    def test_the_wrong_one_does_not_inherit_the_place(self):
        """不该打的那只血条忽闪着，正好挪到刚倒的那只的位置上：认得出是它，不能当成锁着的那只还没倒。"""
        count = play.Tally()
        for k in range(22):
            seen = {900: True, 1010: False} if k < 9 else {900: True} if k == 9 else {} if k == 10 else {905: False}
            count.take([foe(x=x, locked=held) for x, held in seen.items()], k * .1, blow=.95 if k > 9 else -math.inf, led=k > 9, lock=k < 10)
            if k == 5:
                count.rows[1].skip = True
        self.assertEqual((1, [True]), (count.kills, [row.skip for row in count.rows]))

    @staticmethod
    def looks(count, *steps, began=0., every=.1, **always):
        """每 0.1 秒看一眼：steps 是 (看几眼, 看到的血条或者 None, 别的)。"""
        t = began
        for times, foes, more in steps:
            for _ in range(times):
                count.take(foes, t, **{**always, **more})
                t += every

    def test_the_star_back_after_half_a_second_is_on_somebody_else(self):
        """锁着的倒了，旁边一只来历不明的正好挪到它的位置，半秒以后星就亮在它身上：星离开过这么久，是锁定换了一只，不是它没倒。看不清有没有血条的那几眼也一样。"""
        for between, x, dark, every in (([foe(x=905)], 905, 4, .1), ([foe(x=905)], 905, 2, .15), (None, 1010, 4, .1), ((), 960, 4, .1)):
            count, last = play.Tally(whose=lambda x, y, t, kind, back: (None, t > .5 and not back)), 9 * every
            blow = dict(blow=last - .02, led=True)
            self.looks(count, (10, [foe(x=900, locked=True)], dict(lock=True)), (dark, between, dict(blow, lock=False)), (4, [foe(x=x, locked=True)], dict(blow, lock=True)), every=every)
            with self.subTest(x=x, every=every):
                self.assertEqual((1, [True]), (count.kills, [row.skip for row in count.rows]))
                self.assertGreater(count.rows[0].born, last)

    def test_the_others_keep_their_place_when_one_falls(self):
        """数倒了一只的同一眼，别的几条照旧各归各的，谁是谁不能错位。"""
        count = play.Tally(whose=lambda x, y, t, kind, back: (None, False))
        crowd = [foe(x=x) for x in (400, 700, 1250)]
        self.looks(count, (6, [foe(x=900, locked=True), *crowd], dict(lock=True)))
        next(row for row in count.rows if row.x == 1250).skip = True
        self.looks(count, (4, [foe(x=900, locked=True), *crowd], dict(lock=True)), (6, [foe(x=904), *crowd], dict(blow=.88, led=True, lock=False)), began=.6)
        self.assertEqual((1, {400: False, 700: False, 904: False, 1250: True}), (count.kills, {round(row.x): row.skip for row in count.rows}))

    def test_whoever_shows_up_in_the_dark_is_not_the_fallen_one(self):
        """锁着的倒了，星还灭着，它站的地方冒出来一条满血的：从头认，不能当成它刚才被挡住了。"""
        count = play.Tally(whose=lambda x, y, t, kind, back: (None, t > .5 and not back))
        self.looks(count, (10, [foe(x=900, locked=True)], dict(lock=True)), (5, [], dict(blow=.88, led=True, lock=False)), (12, [foe(x=905)], dict(blow=.88, led=True, lock=False)))
        self.assertEqual((1, [True]), (count.kills, [row.skip for row in count.rows]))

    def test_the_lock_was_on_it_before_it_had_a_bar(self):
        """一直锁着，先只有白星，挨了第一刀才顶上血条，第二刀在那以前就挥出去了：血条刚冒出来就没了，也是锁着它打倒的。"""
        for since, kills in ((-2., 1), (math.inf, 0)):
            count = play.Tally()
            self.looks(count, (1, [foe(hp=45, locked=True)], dict(lock=True)), (30, [], dict(lock=False)), began=1., blow=.85, since=since)
            with self.subTest(since=since):
                self.assertEqual(kills, count.kills)

    def test_one_that_slid_out_of_view_does_not_vouch_for_a_stranger(self):
        """锁着一只挥了一刀，旁边那只的血条正好不见了：不算倒；可也说不准是走开了，以后别处冒出来一条，不能当成是它回来了。没挥刀的时候不见的才当是走开的。"""
        for blow, back in ((.85, False), (-9., True)):
            count = play.Tally()
            self.looks(count, (10, [foe(x=900, locked=True), foe(x=1010)], {}), (25, [foe(x=900, locked=True)], {}), lock=True, blow=blow)
            with self.subTest(blow=blow):
                self.assertEqual((0, back), (count.kills, count.stray(3.5)))

    def test_one_dark_look_changes_nothing_in_a_crowd(self):
        """旁边有别的种类、后面还立着一块名牌：刀光把星盖住一眼，血条挪了几个像素，谁都不换人，也没有谁变成不该打的。"""
        for wary in (False, True):
            count = play.Tally(whose=lambda x, y, t, kind, back: (SimpleNamespace(born=0., ours=False), True) if t > .5 else (None, False), plates=lambda t: [(1020, 395)])
            self.looks(count, (10, [foe(x=960, y=358, locked=True), foe(x=1300, y=358)], dict(lock=True)), (1, [foe(x=964, y=358), foe(x=1300, y=358)], dict(blow=.95, led=True, lock=False)),
                       (20, [foe(x=968, y=358, locked=True), foe(x=1300, y=358)], dict(blow=.95, lock=True)), wary=wary)
            with self.subTest(wary=wary):
                self.assertEqual((0, [(None, False, 0.)] * 2), (count.kills, [(row.head, row.skip, row.born) for row in count.rows]))

    def test_a_guess_that_the_camera_turns_needs_two_witnesses(self):
        """星灭着，只是猜镜头在转：旁边那条正好也没看清，别处冒出来一条，不能说是它挪了四十度过去的。冒出来的那条当新来的，从头认。"""
        count = play.Tally(whose=lambda x, y, t, kind, back: (None, x < 800), plates=lambda t: [(620, 400)])
        self.looks(count, (10, [foe(x=900, locked=True), foe(x=1380)], dict(lock=True)), (1, [foe(x=620)], dict(blow=.95, lock=False)), (3, [foe(x=620), foe(x=1380)], dict(blow=.95, lock=False)))
        self.assertEqual({620: True, 1380: False}, {round(row.x): row.skip for row in count.rows if row.seen > 1.2})

    def test_the_only_one_left_in_view_swings_over_with_the_camera(self):
        """混着别的种类。锁着的倒了，锁定带着镜头往下一只转，画面上只剩一条早就认清了的，一眼挪了九度、高低没变：还是它，不能当成对乱了、以后都不打。高低也变了一截的说不准。"""
        for y, skip in ((400, False), (445, True)):
            count = play.Tally(whose=lambda x, y, t, kind, back: (None, t > .5))
            self.looks(count, (10, [foe(x=900, locked=True), foe(x=1501)], dict(lock=True)), (2, [foe(x=1501)], dict(blow=.93, lock=False)), (8, [foe(x=1317, y=y)], dict(blow=.93, lock=False)), wary=True)
            with self.subTest(y=y):
                self.assertEqual([skip], [row.skip for row in count.rows if row.seen > 1.8])

    def test_the_second_one_struck_is_not_taken_for_gone_for_a_walk(self):
        """接连倒了两只，第二只没锁着，是正对着它挥的：也算一只。它站的地方又冒出来一条来历不明的，不能当成它回来了；后来别处冒出来的，也不能当成是走出去的它。"""
        for wait in (3, 14):
            count = play.Tally(whose=lambda x, y, t, kind, back: (None, t > .4 and not back and not count.stray(t)))
            blow = dict(blow=.62, led=True, lock=False)
            self.looks(count, (5, [foe(x=900, locked=True), foe(x=1080)], dict(lock=True, blow=.2)), (1, [foe(x=1080)], dict(blow=.2, led=True, lock=False)))
            for k in range(6, 8):
                count.take([foe(x=1080)], k * .1, **blow)
                next(row for row in count.rows if row.x == 1080).aimed = k * .1 - .02
            self.looks(count, (wait, [], blow), (6, [foe(x=1085)], blow), began=.8)
            with self.subTest(wait=wait):
                self.assertEqual([True], [row.skip for row in count.rows if row.seen > .8 + wait * .1])
                self.looks(count, (14, [], blow), began=1.4 + wait * .1)
                self.assertEqual(2, count.kills)

    def test_letting_go_ourselves_forgets_the_suspicion(self):
        """星被刀光盖住了一眼，我们跟着按了一下锁定，把它解开了：星不再回来，是自己解开的，不算倒。"""
        count = self.locked_blow([{905: False}])
        self.assertEqual(1, count.kills, "没按过的，算")
        count = play.Tally()
        self.looks(count, (10, [foe(locked=True)], dict(lock=True)), (1, [foe()], dict(blow=.95, led=True, lock=False)), (30, [foe()], dict(blow=.95, lock=None)))
        self.assertEqual((0, 0.), (count.kills, count.rows[0].born))

    def test_the_lock_hidden_for_a_moment_is_not_a_kill(self):
        """没打着，刀光又把白星盖住了两眼：锁还在它身上，没倒。"""
        self.assertEqual((0, 0.), ((count := self.locked_blow([{905: False, 1012: False}] * 2 + [{905: True, 1012: False}])).kills, count.rows[0].born))

    def test_a_bar_that_jumps_about_is_not_a_kill(self):
        """16:43 那趟第 3 场：远处两条小血条，两秒没挥过刀，血从一百读成四十就不见了，凭空多数两只。露面以后真出过手、接连两眼都读得那么低的才算。"""
        def count(*hps, hands, blow=-math.inf):
            one = play.Tally()
            for k, hp in enumerate(hps):
                one.take([foe(x=900, size=12, hp=hp)], .12 * k, hands=hands, blow=blow)
            for k in range(16):
                one.take([], .12 * (len(hps) + k), hands=hands, blow=blow)
            return one.kills
        self.assertEqual([0, 0, 1], [count(100, 100, 41, 40, hands=-.9), count(100, 100, 100, 40, hands=.1), count(100, 100, 41, 40, hands=.1)])

    def test_a_bar_that_leaves_through_the_top_is_not_a_kill(self):
        """挨过两刀、往上飞出了画面的：血条不见了，它没倒。在画面中间不见的才算。"""
        for rise, kills in ((28, 0), (0, 1)):
            one = play.Tally()
            for k in range(12):
                one.take([foe(x=900, y=360 - rise * k, hp=100 - 40 * (k > 3))], .12 * k, hands=.9, blow=.4)
            for k in range(12, 30):
                one.take([], .12 * k, hands=.9, blow=.4)
            self.assertEqual(kills, one.kills)

    def test_only_the_one_the_blow_was_aimed_at(self):
        """锁着打一只，镜头一转，旁边那只满着血不见了：是转出去了，不是倒了。没锁着谁的时候说不准，照旧算。"""
        self.assertEqual(0, self.locked_blow([{905: True}]).kills)
        count = play.Tally()
        for k in range(40):
            count.take([foe(x=900), *[foe(x=1010)] * (k < 10)], k * .1, blow=.95)
        self.assertEqual(1, count.kills)
        self.assertEqual(0, self.locked_blow([{905: False}] * 2 + [{}], blow=-9.).kills, "没挥过刀，锁没了也不算")

    def test_the_lock_turning_the_camera_does_not_mix_them_up(self):
        """锁定一跳，镜头带着画面一眼转二十度：两条血条一起挪了，谁还是谁。不该打的那只不能因为这个变成可以打的。"""
        at = lambda *sides, locked=0: [foe(x=960 + 960 * math.tan(math.radians(side)), locked=k == locked) for k, side in enumerate(sides)]
        for sides in ((20., 5.), (28., -16.), (15., -20.)):
            for turn in (0., 4., 12., 14.):
                count = play.Tally(lambda x, y, t, kind, back: (None, x > 1230))       # 右边那只不是单子上的
                count.take(at(*sides, locked=None), 0.)
                now = at(*(side - turn for side in sides))
                count.take(now, .11, led=True)
                with self.subTest(sides=sides, turn=turn):
                    self.assertEqual((2, [sides[0] > 15.2, False]), (len(count.rows), [count.skipped(one) for one in now]))

    def test_one_right_beside_hardly_moves_when_the_camera_turns(self):
        """镜头绕着人转：挨着人的那只，镜头转二十度它在画面上几乎没动。不能当成倒了一只、又来一只新的。"""
        count, x = play.Tally(), 960 + 960 * math.tan(math.radians(22))
        for k in range(30):
            if k in (5, 9):
                count.turned(18.)
            count.take([foe(x=x)], k * .1, blow=.4)
        self.assertEqual((0, 1, 0.), (count.kills, len(count.rows), count.newest(29 * .1)))

    def test_the_next_one_first_seen_already_hurt_is_not_the_last_one_back(self):
        """没招惹过的挨了一下才冒出血条，头一眼就少了一截：它是下一只，不是刚才那只又冒出来。"""
        for plate, kills in ((SimpleNamespace(ours=True, born=0.), 2), (None, 1)):
            count = play.Tally(lambda x, y, t, kind, back: (plate, False), lambda t: [(960, 390)] if plate else [])
            for k in range(60):
                count.take([foe(hp=50)] if k < 5 or 25 <= k < 30 else [], k * .1, blow=.45 if k < 25 else 2.95)
            self.assertEqual(kills, count.kills)

    def test_the_survivor_is_taken_back_even_beside_somebody_elses_plate(self):
        """星灭了半秒，数成倒了；它却顶着掉了四成的血条又冒出来，旁边一百像素外还立着一块名牌：是它没倒，改回来，不是旁边那只。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), alone=True)
        beside = heads.Head(0., 1060, 370, 1., 101., yes=4)
        one.heads.all, one.heads.at = [beside], 101.
        one.tally.kills, one.tally.gone, one.tally.last = 1, [(101., 100., 960, 340)], 101.
        one.tally.take([foe(hp=60, y=360)], 101.1, blow=100.4)
        self.assertEqual((0, [(None, False)], [beside]), (one.tally.kills, [(row.head, row.skip) for row in one.tally.rows], one.heads.all))

    def test_a_stranger_beside_the_fallen_one_is_not_the_fallen_one(self):
        """旁边那只别的种类被惊动，名牌没了，半秒以后血条才头一回认出来，贴着自己身子，只读到七成：正好挨着刚倒的那只，也不能当成是它没倒。不认识的先不打。"""
        for seen, alone, want in ((110.3, True, (1, True)), (109.9, True, (0, True)), (109.9, False, (0, True))):         # 名牌一秒内看到过的，就知道是它；再久的，只知道附近有别的种类
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), alone=alone)
            other = heads.Head(0., 1060, 345, 108., seen, no=4)
            one.heads.all, one.heads.at, one.heads.others = [other], 110.8, [(other, seen)]
            one.tally.kills, one.tally.gone, one.tally.last = 1, [(110.756, 100., 960, 340)], 110.756
            one.tally.take([foe(x=1065, y=365, hp=70)], 110.882, blow=110.08, hands=110.08)
            with self.subTest(seen=seen, alone=alone):
                self.assertEqual(want, (one.tally.kills, one.tally.rows[0].skip))

    def test_the_star_alone_says_it_is_still_there(self):
        """个子高的走近了，血条到画面上边外面去了，刚好又挥过一刀：星一直亮着，它就还在，不算倒；星灭了才算。"""
        for star, kills in (((965, 480), 0), (None, 1)):
            count = play.Tally()
            self.looks(count, (10, [foe(locked=True)], {}), (30, [], dict(star=star)), lock=True, blow=.95)
            with self.subTest(star=star):
                self.assertEqual(kills, count.kills)

    def test_doubt_that_never_ends_is_not_an_enemy(self):
        """红绳、红花像血条，一直说不准：最后一只倒了要看得出来。闪一下说不准的不算。"""
        count = play.Tally()
        for k in range(40):
            count.take([foe()] if k < 10 else None, k * .1, blow=.95)
            if k not in (21, 22):
                self.assertEqual(k > 21, count.kills == 1, k)
        count = play.Tally()
        for k in range(40):
            count.take(None if k % 10 > 3 else [foe()], k * .1, blow=.35)
        self.assertEqual(0, count.kills)

    def test_two_side_by_side_are_kept_apart(self):
        rows = [[foe(hp=100 - 6 * k, x=700), foe(hp=100, x=1200)] for k in range(14)] + [[foe(hp=100, x=1200)]] * 20
        self.assertEqual(1, self.feed(*rows).kills)
        self.assertAlmostEqual(1.3, self.feed(*rows).hurt_at, places=1)


    def test_a_blow_nobody_saw_the_end_of(self):
        """锁着它挥了一刀，接着一秒半没在看，回来那里还是一条满血的：是它没倒，还是它倒了、旁边那只挪了过来，说不准。不数，也不能当成就是它：从头认。
        掉过血的还是它；挥完又看了一阵、好好的，也还是它。"""
        for hp, struck, kept in ((100, 1.8, False), (100, .5, True), (60, 1.8, True)):
            count = play.Tally(lambda x, y, t, kind, back: (None, True))
            count.whose, whose = (lambda *_: (None, False)), count.whose
            for k in range(17):
                count.take((foe(x=900, hp=hp, locked=True),), .12 * k, blow=struck if .12 * k > struck else -math.inf, lock=True, hands=.12 * k, since=0.)
            count.whose = whose
            count.unsure(struck)
            count.take((foe(x=930, y=405, hp=hp, locked=True),), 3.5, blow=struck, lock=True, hands=struck, since=0.)
            with self.subTest(hp=hp, struck=struck):
                self.assertEqual(([not kept], 0), ([row.skip for row in count.rows], count.kills))


class PlateTests(unittest.TestCase):
    """名牌：谁是谁，叫什么。"""

    def setUp(self):
        self.plates, self.text = heads.Heads(heads.Names(("嘟噜",), ("嘟噜", "叶冠驼"))), "嘟噜"
        self.reader = SimpleNamespace(tags=lambda frame: [hud.Tag(x - 22., 300., 1., .9) for x in frame], label=lambda frame, tag, ocr: (9, self.text), special=lambda frame, tag: None)

    def look(self, t, *at):
        self.plates.take(at, t, self.reader)
        self.plates.read(self.reader, None)
        return [head.ours for head in sorted(self.plates.all, key=lambda head: head.x)]

    def test_looks_are_not_handed_on_to_another(self):
        """上面有没有 SPECIAL 看过几眼，是记在这一只头上的。不见了半秒以上、或者漏看一眼就挪了一大截的，可能是另一只：从头数。原地闪了一下的接着数，不然老看不够。"""
        for gone, x, kept in ((.2, 800., True), (.3, 830., True), (.6, 800., False), (.3, 1000., False)):
            self.setUp()
            for k in range(6):
                self.look(1. + .1 * k, 800.)
            self.look(1.6)
            self.plates.led_at = 1.5 if x == 1000. else -math.inf              # 锁定带着镜头转：一眼挪出去老远也对得上号
            self.look(1.5 + gone, x)
            with self.subTest(gone=gone, x=x):
                self.assertEqual([7 if kept else 1], [head.clean for head in self.plates.all])

    def test_a_look_that_cannot_see_the_line_does_not_count(self):
        """写 SPECIAL 的那一行在画面外面：是没看到，不算看过一眼。"""
        for said, clean in ((None, 5), (False, 0)):
            self.setUp()
            self.reader.special = lambda frame, tag, said=said: said
            for k in range(5):
                self.look(1. + .1 * k, 800.)
            with self.subTest(said=said):
                self.assertEqual([clean], [head.clean for head in self.plates.all])

    def test_the_big_letters_left_by_a_bar_are_not_a_plate(self):
        """血条半秒前还在，这一眼没认出来，只剩放大了的「Lv.31」：以前只管 155 点以内的血条，会凭空多出来一块没名字的名牌。字的大小和血条配不上的是真名牌：站在后面的小，贴近的大。"""
        for wide, kind, size, kept in ((120, "小怪", 1., 0), (200, "小怪", 1.6, 0), (240, "小怪", 1.9, 0), (200, "精英", 1.12, 0), (200, "小怪", 1., 1), (80, "小怪", 2.3, 1)):
            self.setUp()
            self.plates.bars = ((600, 400, wide, 1., kind),)
            self.reader.tags = lambda frame, wide=wide, size=size: [hud.Tag(600 + .2 * wide, 400 - .2 * wide, size, .9)]
            self.look(1.5)
            with self.subTest(wide=wide, kind=kind, size=size):
                self.assertEqual(kept, len(self.plates.all))

    def test_letters_where_the_bar_has_been_gone_a_while_are_noted(self):
        """血条不见了 0.3 秒以上，那里还有字：不当成名牌记，可是记一笔「先别挥」，说不定倒了，原地刚冒出来一只。只闪了一下的不算。"""
        for gone, hazy in ((.15, False), (.5, True)):
            self.setUp()
            self.plates.bars = ((600, 400, 120, 1., "小怪"),)
            self.reader.tags = lambda frame: [hud.Tag(624, 376, 1., .9)]
            self.look(1. + gone)
            with self.subTest(gone=gone):
                self.assertEqual(([], hazy), (self.plates.all, self.plates.hazy_at == 1. + gone))

    def test_what_the_letters_say(self):
        says = heads.Names(("嘟噜",), ("嘟噜", "叶冠驼", "嘟嘟鸟"))
        self.assertEqual([2, 1, -2, -1, 0, 0], [says(text) for text in ("嘟噜", "嘟墙", "叶冠驼", "叶冠驰", "", "石头")])

    def test_remembers_that_it_was_read_until_it_reads_differently(self):
        """转了镜头要从头再认：认清过这件事还记着（只拿来决定走不走），打不打照旧等重新认清。认成别的种类、认出「异」「闪」「彩」里的一个字，就不算认清过了。"""
        for text, was in (("嘟噜", True), ("墙", True), ("加多利", False), ("闪光嘟", False)):
            all_ = heads.Heads(heads.Names(("嘟噜",), ("嘟噜", "加多利")))
            one = heads.Head(0., 960., 300., 0., 0.)
            all_.all = [one]
            said = SimpleNamespace(label=lambda frame, tag, ocr: (9, tag))
            all_.page = None, 1., [(one, "嘟噜")]
            all_.read(said, None)
            self.assertEqual((True, True), (one.ours, one.was))
            all_.again(2., one)
            self.assertEqual((None, True), (one.ours, one.was))
            all_.page = None, 3., [(one, text)]
            all_.read(said, None)
            with self.subTest(text=text):
                self.assertEqual(was, one.was)

    def test_a_name_inside_another_name(self):
        """有「浮蝶」，也有「小浮蝶」；「冰灵仔」和「水灵仔」只差一个字：全对的也要认出两次。"""
        every = "浮蝶", "小浮蝶", "冰灵仔", "水灵仔", "嘟噜", "闪闪萤"
        for name, want in (("浮蝶", {"小浮蝶": -2, "浮蝶": 1, "水浮蝶": 0}), ("小浮蝶", {"小浮蝶": 1, "浮蝶": -2}), ("冰灵仔", {"冰灵仔": 1, "水灵仔": -2, "灵仔": 0})):
            says = heads.Names((name,), every)
            with self.subTest(name):
                self.assertEqual(want, {text: says(text) for text in want})

    def test_an_extra_letter_of_a_rare_name(self):
        """名字里多出来一个「异、色、闪、光、星、彩」就算可疑：前面两个字，挡住的、认错的可能是哪一个都说不定。有的种类名字里本来就有。像不像都说不准的，照可疑的算。"""
        every = "嘟噜", "浮蝶", "小浮蝶", "森彩灵蝶", "闪闪萤", "小星喵", "流光烬灭星喵"
        for names in (heads.Names(every, every, anyone=True), heads.Names(("小浮蝶", "森彩灵蝶"), every)):
            for text, odd in (("嘟噜", False), ("森彩灵蝶", False), ("彩灵蝶", False), ("闪闪萤", False), ("小浮蝶", False), ("闪嘟噜", True), ("彩浮蝶", True), ("异小浮蝶", True), ("彩森彩灵蝶", True),
                              ("闪闪闪萤", True), ("闪", True), ("小星喵", False), ("流光烬灭星喵", False), ("色嘟噜", True), ("导色嘟噜", True), ("光浮蝶", True), ("星小浮蝶", True),
                              ("星流光烬灭星喵", True), ("色", True)):
                with self.subTest(text=text, anyone=names.anyone):
                    self.assertEqual(odd, names.hinted(text))
                    self.assertTrue(not odd or names(text) <= 0)

    def test_the_one_in_the_middle_is_read_again_first(self):
        """星灭过、名字要从头再认：锁着的那只在正中，早认出来过，不能排在旁边几块怎么都认不出的后面，一等好几秒。没说从头认的，认出过的照旧让一让。"""
        for again, first in ((True, 960), (False, 700)):
            one, order, reader = heads.Heads(heads.Names(("嘟噜",), ("嘟噜",), anyone=True)), [], Eyes()
            frame = dict(tags=(((960, 340), "嘟噜"), ((700, 350), "石"), ((1300, 350), "石")))
            one.take(frame, 1., reader)
            for head in one.all:
                head.told, head.reads = head.x == 960, 5
            if again:
                one.again(1.05)
            reader.label = lambda frame, tag, ocr: (order.append(round(tag.x + 22 * tag.size)), (9, ""))[1]
            one.take(frame, 1.5, reader)
            one.read(reader, None)
            with self.subTest(again=again):
                self.assertEqual([first], order)

    def test_everybody_is_read_once_even_when_anyone_will_do(self):
        """普通的都打，也要先认出过一遍名字才动手：上面写没写着异色、闪光、星彩。镜头转了从头再认的不用再等；怎么都认不出的，认五回就算了；认出过其中一个字的，等它说清楚。"""
        def seen(*texts, again=False, step=.4):
            one, frame = heads.Heads(heads.Names(("嘟噜", "森彩灵蝶"), ("嘟噜", "森彩灵蝶"), anyone=True)), None
            for k, text in enumerate(("", *texts)):
                frame = dict(tags=(((900, 380), text),))
                one.take(frame, 1. + step * k, Eyes())
                if k:
                    one.read(Eyes(), None)
            if again:
                one.again(1. + step * len(texts))
            return one.unread(1. + step * len(texts))
        self.assertEqual([True, False, False, False, True, False, True, True, True, False],
                         [seen(), seen("嘟噜"), seen("嘟噜", again=True), seen("嘟噜", "", step=2.6), seen("", "", ""), seen(*[""] * 5), seen("彩嘟噜"), seen("彩嘟噜", "嘟噜", "嘟噜"),
                          seen("彩嘟噜", "嘟噜", *[""] * 5), seen("彩嘟噜", *["嘟噜"] * 5)])
        nobody = heads.Heads()
        nobody.take(dict(tags=(((900, 380), "嘟噜"),)), 1., Eyes())
        self.assertFalse(nobody.unread(1.), "没给单子的不认名字")

    def test_a_letter_of_a_rare_name_is_never_a_yes(self):
        """「闪光嘟噜」少认了一个字，不能当成嘟噜。本来名字里就有这个字的不算。"""
        says = heads.Names(("嘟噜",), ("嘟噜", "闪闪萤"))
        self.assertEqual([0, 0, 0], [says(text) for text in ("闪嘟噜", "异嘟噜", "彩嘟噜")])
        self.assertEqual(2, heads.Names(("闪闪萤",), ("嘟噜", "闪闪萤"))("闪闪萤"))

    def test_after_a_letter_of_a_rare_name_one_clear_reading_is_not_enough(self):
        """「异色嘟噜」头一回认成「异包嘟噜」，后来前半截又被挡住，只认出「嘟噜」：别马上当成普通的，要接连几遍都没有才算。"""
        said = []
        for k, self.text in enumerate(("嘟噜", "异包嘟噜", "嘟噜", "嘟噜", "彩嘟噜", "嘟噜", "嘟噜", "嘟噜")):
            said += self.look(3. * k, 960)
        self.assertEqual([True, None, None, None, None, None, None, True], said)

    def test_one_clear_reading_is_enough_a_doubtful_one_has_to_repeat(self):
        self.assertEqual([True], self.look(0., 960))
        self.setUp()
        self.text = "嘟墙"
        self.assertEqual([[None], [True]], [self.look(0., 960), self.look(.5, 960)])

    def test_a_reading_from_before_being_told_to_start_over_does_not_count(self):
        """字要认零点几秒。这中间镜头转停了、说了从头再认，手上这张还是转着的时候截的。"""
        self.text = "叶冠驼"
        self.look(0., 960)
        self.text = "嘟噜"
        read = self.reader.label
        self.reader.label = lambda *args: (self.plates.again(2.8), read(*args))[1]
        self.assertEqual([None], self.look(2.7, 960))
        self.reader.label = read
        self.assertEqual([True], self.look(2.9, 960))

    def test_everyone_moves_over_together(self):
        """锁定把镜头带偏了一截，正好把左边那只挪到右边那只原来的地方：是一起挪了，不是少了一只。"""
        self.look(0., 700, 900)
        left, right = sorted(self.plates.all, key=lambda head: head.x)
        self.plates.led_at = .1
        self.look(.1, 900, 1100)
        self.assertEqual([900, 1100], [left.x, right.x])
        self.assertEqual(2, len(self.plates.all))

    def test_the_fallen_one_does_not_claim_the_plate(self):
        """锁着右边那只，星灭了，镜头甩过去：正中那块是左边第二只的，不是倒了的那只挪过来的。只是被刀光盖住、名牌还在原地的，照旧是它自己的。"""
        spots = {1169: 379, 189: 436, 450: 436, 718: 395, 1175: 383}
        for second, now, want in ((189, (718,), [("二", 718)]), (189, (1175, 189), [("一", 1175), ("二", 189)]), (450, (1175,), [("一", 1175)])):
            self.setUp()
            self.reader.tags = lambda frame: [hud.Tag(x - 22., spots[x], 1., .9) for x in frame]
            self.look(0., second, 1169)
            two, one = sorted(self.plates.all, key=lambda head: head.x)
            self.plates.jumped_at = self.plates.out_at = .3
            self.plates.fallen = one
            self.look(.35, *now)
            with self.subTest(now=now):
                self.assertEqual(want, [(name, head.x) for name, head in (("一", one), ("二", two)) if head.seen == .35])

    def test_whose_bar_comes_up_while_the_camera_swings(self):
        """甩镜头时冒出来的血条：转了以后就在那里又看到过名牌的，是那一只，露面多久照旧；没赶上看到的，是转以前还在、以后没再看到的那只，当新来的。
        已经在别处又看到了的，不是它；这几秒旁边露过别的种类的，都不算。"""
        texts = {245.: "嘟噜", 718.: "嘟噜", 500.: "嘟噜", 1300.: "叶冠驼"}
        for before, after, want in (((245,), (718,), 0.), ((245,), (), .5), ((245,), (500,), None), ((245, 1300), (718,), None), ((), (), None)):
            self.setUp()
            self.reader.label = lambda frame, tag, ocr: (9, texts[tag.x + 22])
            for t in (0., .1):                  # 一回只认一块
                self.look(t, *before)
            self.plates.jumped_at, self.plates.out_at = .45, .3
            self.look(.4, *after)
            self.plates.led_at = .5
            got = self.plates.missing(735, 320, .5)
            with self.subTest(before=before, after=after):
                self.assertEqual(want, got and got.born)
                self.assertFalse(got in self.plates.all)

    def test_a_place_from_before_the_camera_turned_does_not_count(self):
        """镜头转过以后还没再看到名牌，记着的位置是老的：这时候原地冒出来一条血条，说不准就是它。"""
        self.look(0., 700)
        self.plates.turning(.1)
        self.plates.turned(30, .3)
        self.assertIsNone(self.plates.gone(700, 320, .4))
        self.look(.5, 1010)
        self.assertTrue(self.plates.gone(1010, 320, .6).ours)

    def test_somebody_else_standing_right_there_is_no_threat(self):
        """认出过的别的种类，名牌还好端端立在眼前：新冒出来的血条不会是它。看不见了、镜头刚转过、资料里本来就混着的，才说不准。"""
        texts = {700.: "嘟噜", 1300.: "叶冠驼"}
        self.reader.label = lambda frame, tag, ocr: (9, texts[tag.x + 22])
        for t in (0., .3, .6):
            self.look(t, 700, 1300)
        self.assertFalse(self.plates.lurking(.7))
        self.assertTrue(self.plates.lurking(1.), "这会儿没在看")
        self.look(1.1, 700)
        self.assertTrue(self.plates.lurking(1.2))
        self.look(1.4, 700, 1300)
        self.plates.again(1.45)
        self.assertFalse(self.plates.lurking(1.5))
        self.plates.led_at = 1.45
        self.assertTrue(self.plates.lurking(1.5))
        self.assertFalse(self.plates.lurking(70.), "一分钟以前的不算")
        self.plates.mixed = True
        self.assertTrue(self.plates.lurking(70.))

    def test_a_bar_shows_up_right_where_its_plate_was(self):
        """名牌换成血条，还在头顶上，差不了几十个像素。旁边有别的种类、有没认清的，隔得远的就不是它的；只有要打的那种，差远些也是它们里的一只，可说不准是哪一只，当新来的先看清两秒。"""
        for other, far, ours in (("", 40, True), ("", 110, True), ("", 180, None), ("叶冠驼", 40, True), ("叶冠驼", 110, None), ("石头", 110, None)):
            self.setUp()
            texts = {700.: "嘟噜", 1400.: other}
            self.reader.label = lambda frame, tag, ocr: (9, texts[tag.x + 22])
            for t in (0., .3, .6):
                self.look(t, 700, *((1400,) if other else ()))
            self.look(.9, 700)
            head = self.plates.gone(700 + far, 320, 1.)
            with self.subTest(other=other, far=far):
                self.assertEqual(ours, head and head.ours)
                self.assertEqual(ours and (0. if far == 40 else 1.), head and head.born)

    def test_a_plate_still_in_the_same_picture_has_not_turned_into_the_bar(self):
        """旁边冒出来一条血条，要打的那块名牌在同一张画面上还好好立着：血条是别人的。名牌不见了以后冒出来的才是它换的。"""
        self.look(0., 960)
        self.look(.12, 960)
        self.assertIsNone(self.plates.gone(975, 320, .12))
        self.assertIsNotNone(self.plates.gone(975, 320, .24))

    def test_two_plates_on_top_of_each_other(self):
        """一只要打的、一只不该打的叠在一起，同时顶上了血条：两条都说不准，不能先认走一块、剩下那块就归另一条。"""
        texts = {700.: "嘟噜", 715.: "叶冠驼"}
        self.reader.label = lambda frame, tag, ocr: (9, texts[tag.x + 22])
        for t in (0., .4, .8):
            self.look(t, 700, 715)
        self.assertEqual([True, False], self.look(1.2, 700, 715))
        self.assertEqual([None, None], [self.plates.gone(x, 320, 1.3).ours for x in (702, 716)])

    def test_matching_as_a_whole(self):
        self.assertEqual({0: 0, 1: 1}, heads.assign([(3., 0, 1), (5., 0, 0), (4., 1, 1), (30., 1, 0)], 40.))
        self.assertEqual({0: 0}, heads.assign([(3., 0, 0), (4., 1, 0)], 40.))
        self.assertEqual({}, heads.assign([], 40.))

    def test_a_crowd_does_not_hold_up_the_hand(self):
        """满屏红花像血条的时候，要对的有二十来条。算的这一会儿手松不了键。"""
        rows = [(8. * k, 300. + 40 * (k % 3)) for k in range(20)]
        began = time.perf_counter()
        same = heads.assign([(abs(a[0] - b[0]) + abs(a[1] - b[1]), i, k) for i, a in enumerate(rows) for k, b in enumerate(rows)], 700.)
        moved = heads.shift(rows, [(x + 5, y) for x, y in rows], lambda a, b: True)
        self.assertLess(time.perf_counter() - began, 1.)
        self.assertEqual(({k: k for k in range(20)}, (5., 0.)), (same, moved))


    def test_height_tells_them_apart_when_the_camera_turns(self):
        """锁定带着镜头一下转了二十度，一只往左挪、一只往右挪，换了位置（离镜头比人还近的会往反方向挪）：左右转的时候高低不变，照高低认。"""
        count = play.Tally(lambda x, y, t, kind, back: (None, x < 500))
        for k in range(3):
            count.take((foe(x=606, y=306), foe(x=406, y=338)), 1 + .11 * k)
        count.take((foe(x=504, y=306), foe(x=615, y=338)), 1.33, led=True)
        self.assertEqual({306: False, 338: True}, {row.y: row.skip for row in count.rows})

    def test_nothing_moves_further_than_the_camera_turned(self):
        """往右转了十五度，画面上的最多往左挪十五度。挪二十一度正好让两只都对得上，那也不是真的。"""
        moved, _ = heads.shift([(18.9, 400), (33.7, 400), (7.1, 400)], [(12.9, 400), (-1.9, 400)], lambda a, b: False, -15., 0.)
        self.assertGreaterEqual(moved, -15.)

    def test_two_that_could_have_swapped_are_both_left_alone(self):
        """自己转了一下镜头，要打的和不该打的一样高、挨得近，对调过来也说得通：分不清了，都不打。隔得远的、高低差一截的照旧。"""
        for apart, lower, clear in ((90, 0, False), (30, 22, True), (500, 0, True)):
            count = play.Tally(lambda x, y, t, kind, back: (None, x != 650))
            for k in range(3):
                count.take((foe(x=650), foe(x=650 + apart, y=400 + lower)), 1 + .11 * k)
            count.turned(-10)
            count.take((foe(x=760), foe(x=760 + apart, y=400 + lower)), 1.33)
            with self.subTest(apart=apart, lower=lower):
                self.assertEqual([not clear, True], [row.skip for row in sorted(count.rows, key=lambda row: row.x)])

    def test_the_one_that_fell_does_not_hand_its_place_to_a_neighbour(self):
        """第一档一刀一只：这只倒下的同一眼，旁边那只别的种类正好顶上血条，也是满血的。不是刚才那只挪了个地方。"""
        for beside, plates, led in (((999, 425), [], False), ((999, 425), [], True), ((940, 340), [(941, 338)], False)):         # 隔着一截的；锁定正带着镜头转的；挨得很近、可那里本来有块名牌的
            count = play.Tally(lambda x, y, t, kind, back: (None, x > 930 and not back), lambda t: plates)
            for k in range(4):
                count.take((foe(x=916, y=323),), 1 + .11 * k)
            for k in range(20):
                count.take((foe(x=beside[0], y=beside[1]),), 1.44 + .11 * k, blow=1.4, led=led and k == 0)
            with self.subTest(beside=beside, led=led):
                self.assertEqual(([True], 1), ([row.skip for row in count.rows], count.kills))

    def test_harm_to_others_is_not_getting_anywhere(self):
        """刀带到了旁边不该打的那只，它在掉血：不算打着了，不然永远不知道要打的那只一下没挨着。"""
        count = play.Tally(lambda x, y, t, kind, back: (None, x > 1100))
        for k in range(40):
            count.take((foe(x=900), foe(x=1300, hp=100 - 2 * k)), 1 + .11 * k)
        self.assertEqual(-math.inf, count.hurt_at)

    def test_hidden_for_a_moment_it_is_judged_as_before(self):
        """满血的血条被挡住了零点几秒又冒出来，名牌早没了：该不该打，和刚才那条一样。这里认出过别的种类就不敢说了。"""
        for other in (False, True):
            count, t = play.Tally(lambda x, y, t, kind, back: (None, other if t < 2 else not back)), 1.
            for shown in (*[1] * 5, *[0] * 6, *[1] * 3):
                count.take((foe(),) * shown, t := t + .11)
            with self.subTest(other=other):
                self.assertEqual({other}, {row.skip for row in count.rows})

    def test_a_blink_while_swinging_is_still_the_same_one(self):
        """刚朝它挥过一刀、没打着，血条被刀光、被旁边那条盖住了半秒，又冒出来还是满的：是它，没倒，接着打。冒出来的本来有块名牌，才是倒了一只、又惊动了一只。"""
        plate = SimpleNamespace(ours=True, born=0.)
        for head, kills in ((None, 0), (plate, 1)):
            count = play.Tally(lambda x, y, t, kind, back: (plate, False) if t < .2 else (head, not (head or back)))
            for k in range(30):
                count.take((foe(),) * (not 5 <= k < 10), .11 * k, blow=.5)
            with self.subTest(kills=kills):
                self.assertEqual((kills, [False]), (count.kills, [row.skip for row in count.rows]))
                self.assertEqual(0 if head else 1.1, round(count.newest(29 * .11), 2), "刚挨过刀的说不准是不是换了一只，还是当新来的，先看清两秒")

    def test_the_one_being_struck_is_gone(self):
        """正对着它挥的刀，满着的血条没了，原地过半秒又冒出来一条满血的：多半是它倒了，后面挡着的那只露了出来。是谁说不准，不能就当成它；打倒的照样算。"""
        for aimed, skip, kills in ((True, True, 1), (False, False, 0)):
            count = play.Tally(lambda x, y, t, kind, back: (None, t > .2 and not back))
            for k in range(30):
                count.take((foe(),) * (not 5 <= k < 10), .11 * k, blow=.5)
                if aimed and k < 5:
                    count.rows[0].aimed = .11 * k
            with self.subTest(aimed=aimed):
                self.assertEqual((kills, [skip]), (count.kills, [row.skip for row in count.rows]))

    def test_refused_after_a_blink_it_is_not_a_kill_as_well(self):
        """血条被盖住了半秒又冒出来，这会儿说不准是谁、不打了：不能一边不打它，一边又把它算成打倒了一只。"""
        count = play.Tally(lambda x, y, t, kind, back: (None, t > .2))
        for k in range(30):
            count.take((foe(),) * (not 5 <= k < 10), .11 * k, blow=.5)
        self.assertEqual((0, [True]), (count.kills, [row.skip for row in count.rows]))

    def test_the_one_not_to_be_hit_steps_under_our_plate(self):
        """不该打的那只挪了一步，正好停在要打的那块名牌底下：还是它，不能顶替成要打的，中间有一眼没认出它来也一样。
        它自己还在原地，或者不见了的是一只精英怪，名牌底下冒出来的那条才是要打的。"""
        plate = SimpleNamespace(ours=True, born=0.)
        for kind, then, ours in (("小怪", ((700,),), False), ("小怪", ((), (700,)), False), ("小怪", ((700, 820),), True), ("精英", ((700,),), True)):
            count, t = play.Tally(lambda x, y, t, kind, back: (plate, False) if x < 750 else (None, True), lambda t: [(700, 402)]), 1.
            for _ in range(4):
                count.take((foe(x=820, kind=kind),), t := t + .11)
            for now in then:
                count.take(tuple(foe(x=x) for x in now), t := t + .11)
            with self.subTest(kind=kind, then=then):
                self.assertEqual([not ours], [row.skip for row in count.rows if row.x == 700])

    def test_a_bar_that_our_plate_and_the_one_not_to_be_hit_both_explain(self):
        """不该打的那只原地没动，旁边那条血条忽然挪了一大截：别为了让大家都对上号，说它挪去了那边、它原来那条是要打的名牌变的。"""
        plate = SimpleNamespace(ours=True, born=0.)
        count = play.Tally(lambda x, y, t, kind, back: (plate, False) if t > 1.5 else (None, True), lambda t: [(962, 400)] if t > 1.5 else [])
        for k in range(6):
            count.take((foe(x=1020, y=362), foe(x=774, y=149)), 1 + .11 * k, wary=True)
        count.take((foe(x=1020, y=362), foe(x=774, y=388)), 1.66, wary=True)
        self.assertEqual([True], [row.skip for row in count.rows if row.x == 1020])

    def test_after_a_while_without_looking_everyone_may_have_moved(self):
        """混着别的种类，停手一秒多没在看，回来只剩一条：挪了一百像素的要打的那只，还是挪了三百的不该打的，说不准，不打。没停、只挪了一点点的，两条都还在的，照旧。"""
        for gap, now, clear in ((1.6, (1000,), False), (10., (930,), False), (.12, (930,), True), (1.6, (910, 1290), True)):
            count = play.Tally(lambda x, y, t, kind, back: (None, x > 1100))
            for k in range(6):
                count.take((foe(x=900, size=20), foe(x=1300, size=20)), 1 + .11 * k, wary=True)
            count.take(tuple(foe(x=x, size=20) for x in now), 1.55 + gap, wary=True)
            with self.subTest(gap=gap, now=now):
                self.assertEqual(not clear, min(count.rows, key=lambda row: abs(row.x - now[0])).skip)

    def test_with_only_the_star_left_it_goes_where_the_star_goes(self):
        """血条高出了画面，只剩星：人和镜头都在动，星慢慢挪出去两百多像素，还是它；血条回来了，也还是同一条。星到了别的、没有血条的一只身上以后，再亮的就不是它了。"""
        for away in (False, True):
            count = play.Tally()
            for k in range(5):
                count.take((foe(x=900, y=60, locked=True), foe(x=400, size=20)), 1 + .12 * k, lock=True)
            for k in range(12):
                count.take((foe(x=400, size=20),), 1.6 + .12 * k, lock=True, star=(880 - 20 * k, 500) if not (away and k == 5) else False)
            row = min(count.rows, key=lambda row: row.y)
            with self.subTest(away=away):
                self.assertEqual((away, 1.), (row.lone < 2.9, row.born))
                if not away:
                    self.assertEqual(680, row.x)
                    count.take((foe(x=690, y=60, locked=True), foe(x=400, size=20)), 3.04, lock=True)
                    self.assertEqual((2, 1.), (len(count.rows), min(count.rows, key=lambda row: row.y).born))

    def test_its_bar_comes_back_lower_than_it_went(self):
        """个子高的走近了，血条高出画面、只剩星；它低头喝水，血条从低处冒出来，星就在这条底下：还是它，不是又多一只。"""
        count = play.Tally()
        for k in range(5):
            count.take((foe(x=900, y=60, locked=True),), 1 + .12 * k, lock=True)
        for k in range(5):
            count.take((), 1.6 + .12 * k, lock=True, star=(880, 500))
        count.take((foe(x=910, y=200, hp=60, locked=True),), 2.2, blow=1.9, lock=True)
        self.assertEqual([1.], [row.born for row in count.rows])

    def test_another_kind_shows_up_beside_the_one_that_fell(self):
        """这里有别的种类：要打的那只满着血倒了，同一眼里一截以外冒出来一条满血的，不是它挪过去了。只有要打的那几种，它自己跑开一截也还是它。"""
        for wary in (True, False):
            count = play.Tally(lambda x, y, t, kind, back: (None, x > 1000))
            for k in range(4):
                count.take((foe(x=900),), 1 + .11 * k, wary=wary)
            count.take((foe(x=1050),), 1.44, blow=1.4, wary=wary)
            with self.subTest(wary=wary):
                self.assertEqual([wary], [row.skip for row in count.rows if row.x == 1050])

    def test_somebody_steps_into_the_place_of_the_one_that_fell(self):
        """镜头没转。要打的那只一刀倒了，同一眼里旁边不该打的那只凑了过来：分不清剩下的是谁，不打。
        不该打的只是被挡住了一下，要打的那只没挪窝，或者两只隔得远，照旧。"""
        for beside, now, clear in ((1000, (925,), False), (1000, (902,), True), (1000, (902, 1000), True), (1140, (925,), True)):
            count = play.Tally(lambda x, y, t, kind, back: (None, x > 920))
            for k in range(4):
                count.take((foe(x=900), foe(x=beside)), 1 + .11 * k)
            count.take(tuple(foe(x=x) for x in now), 1.44, blow=1.4)
            with self.subTest(beside=beside, now=now):
                self.assertEqual(not clear, count.rows[0].skip)

    def test_both_were_hidden_and_one_comes_back(self):
        """要打的和不该打的先后被挡住了，再冒出来一条，离两只的老地方差不多远：说不准是谁，不打。不该打的那只离得远，才还是它。"""
        for beside, clear in ((760, False), (1500, True)):
            count = play.Tally(lambda x, y, t, kind, back: (None, x == beside))
            for k in range(12):
                count.take((*((foe(x=964),) if k < 10 else ()), *((foe(x=beside),) if k < 7 else ())), 1 + .11 * k, wary=True)
            count.take((foe(x=866),), 2.32, wary=True)
            with self.subTest(beside=beside):
                self.assertEqual([not clear], [row.skip for row in count.rows if row.seen == 2.32])

    def test_a_look_that_makes_no_sense(self):
        """这里有别的种类，镜头猛地一转，有一条怎么对都差得离谱：这一眼整个对乱了，都说不准是谁。只有要打的那种，乱了也不要紧。
        镜头没动，只是把谁看成了精英一眼、谁原地蹦了一下，不算。"""
        for wary in (True, False):
            count = play.Tally(lambda x, y, t, kind, back: (None, x > 1220))
            for k in range(3):
                count.take((foe(x=1200, y=308), foe(x=1232, y=251), foe(x=712, y=149), foe(x=568, y=238)), 1 + .11 * k, wary=wary)
            count.take((foe(x=841, y=113), foe(x=545, y=195), foe(x=1174, y=268), foe(x=1071, y=316)), 1.33, led=True, wary=wary)
            with self.subTest(wary=wary):
                self.assertEqual(wary, all(row.skip for row in count.rows))
        for odd in (dict(kind="精英"), dict(x=905, y=350)):
            count = play.Tally(lambda x, y, t, kind, back: (None, False))
            for k in range(4):
                count.take((foe(**{"x": 900, **(odd if k == 2 else {})}), foe(x=1200)), 1 + .11 * k, wary=True)
            with self.subTest(odd=odd):
                self.assertEqual([False, False], [row.skip for row in count.rows])

    def test_whoever_comes_back_may_be_somebody_else(self):
        """要打的和不该打的都走出过画面，回来的一条说不准是谁，不认领。只有要打的出去过，才认领，一只一次。路过的精英怪不会认混，不算。"""
        for others, claimed in (((), True), (("小怪",), False), (("精英",), True)):
            count = play.Tally(lambda x, y, t, kind, back: (None, x > 1300))
            for k in range(20):
                count.take((foe(x=300), *(foe(x=1560, kind=kind) for kind in others)) if k < 5 else (), .11 * k)
            with self.subTest(others=others):
                self.assertEqual([claimed, False], [count.stray(3.), count.stray(3.)])

    def test_somebody_else_coming_back_hurt_is_not_the_one_that_fell(self):
        """刚倒了一只，回头又看见刚才被带到的那只别的种类，掉过血：不是倒了的那只活过来，更不能当成要打的。"""
        for other in (False, True):
            count, t = play.Tally(lambda x, y, t, kind, back: (None, other and t > 3)), 1.
            for hp in (100, 70, 40, 40):
                count.take((foe(hp=hp),), t := t + .11)
            for _ in range(14):
                count.take((), t := t + .11, blow=t - .2)
            self.assertEqual(1, count.kills)
            count.take((foe(x=1200, hp=30),), t := t + 1.5)
            with self.subTest(other=other):
                self.assertEqual((1, True) if other else (0, False), (count.kills, count.rows[0].skip))


class FightTests(unittest.TestCase):
    """一场从头到尾：什么时候开打，什么时候停，停了以后手上干不干净。"""

    def clean(self, port):
        self.assertEqual({}, port.held, "怎么结束都要松开全部按键")

    def test_waits_until_sure_nothing_special_is_here_then_fights_until_none_is_left(self):
        end, port = fight(lambda t: dict(foes=(foe(hp=max(0., 100 - 12 * (t - 2))),) if t < 9 else (), in_battle=t < 13))
        self.assertEqual("won", end.why)
        self.assertGreaterEqual(port.strikes()[0], 2.)
        self.assertGreater(len(port.pressed("attack")), 5)
        self.assertLess(port.strikes()[-1], 11.2, "剩一成六时不见的，也可能只是认不出来，再打不到两秒；别一直空挥")
        self.assertEqual(1, end.kills)
        self.clean(port)

    def test_special_stops_the_hand_at_once_and_for_good(self):
        for start in (2.5, 4.03, 6.31):
            end, port = fight(still(foes=(foe(),)), watch=Watch(lambda t: play.NONE if t < start else play.MAYBE if t < start + .1 else play.FOUND))
            self.assertEqual("special", end.why)
            self.assertIn("特殊奇波", end.text)
            self.assertLessEqual(port.sent[-1][0] if port.sent else 0., start + .3)
            self.assertLessEqual(max(port.strikes(), default=0.), start + .2)
            self.clean(port)

    def test_one_more_than_before_is_looked_at_first(self):
        """打到一半又冒出来一只（旁边刚重生的）：它要是特殊的，图标得晚一会儿才亮。先停手，再看清两秒才接着打。"""
        end, port = fight(lambda t: dict(foes=(foe(x=900, hp=100 - 4 * t), *((foe(x=1300),) if t >= 6 else ()))), minutes=.2)
        strikes = port.strikes()
        self.assertTrue([t for t in strikes if 5. < t < 6.])
        self.assertEqual([], [t for t in strikes if 6.25 < t < 8.])
        self.assertTrue([t for t in strikes if 8.1 < t < 9.5])

    def test_a_newcomer_nobody_has_touched_has_only_a_plate(self):
        """正打着一只顶着血条的，旁边刚重生一只：它还没被招惹，头上只有名牌。它也可能是特殊的，照样先停手。"""
        # faint：前一只只剩一口气、血条认不出来了，正接着打完。star：锁着一只没招惹过的。偏在一边的可能离人更近
        for faint, x, star in ((False, 1100, False), (True, 1100, False), (False, 1400, False), (False, 570, True)):
            bars = lambda t: () if star or faint and t >= 6 else (foe(x=900, hp=100 - (14 if faint else 4) * t),)
            end, port = fight(lambda t: dict(foes=bars(t), star=(1083, 480) if star else None,
                                             tags=(*((((1083, 340), "嘟噜"),) if star else ()), *((((x, 350), "嘟噜"),) if t >= 6 else ()))), minutes=.2)
            strikes = port.strikes()
            with self.subTest(faint=faint, x=x, star=star):
                self.assertTrue([t for t in strikes if 5. < t < 6.])
                self.assertEqual([], [t for t in strikes if 6.25 < t < 8.])

    def test_nobody_is_struck_unlocked_beside_an_elite(self):
        """没有单子的「打眼前这一群」也一样：路过的精英怪贴上来以后，没看到锁着的是要打的那只，就不出手，游戏会挑最近的打。"""
        for locked in (False, True):
            _, port = fight(lambda t: dict(foes=(foe(x=900, size=30, hp=100 - t, locked=locked, star=(900, 520) if locked else None),
                                                 *((foe(x=1200, size=36, kind="精英"),) if t >= 4 else ()))), minutes=.15)
            with self.subTest(locked=locked):
                self.assertTrue([t for t in port.strikes() if t < 4])
                self.assertEqual(locked, bool([t for t in port.strikes() if t > 6.2]))

    def test_an_elite_that_cannot_be_read_is_still_there(self):
        """它贴着脸的时候血条好几秒都认不出来，人却一直在掉血：还当它在旁边，没锁着要打的那只就不出手。"""
        for hurt in (True, False):
            _, port = fight(lambda t: dict(foes=(foe(x=900, size=30, hp=100 - t), *((foe(x=1200, size=36, kind="精英"),) if 4 <= t < 5 else ())), hurt=hurt and t > 4), minutes=.2)
            with self.subTest(hurt=hurt):
                self.assertEqual(not hurt, bool([t for t in port.strikes() if t > 8.5]))

    def test_the_star_may_be_on_the_elite_that_cannot_be_read(self):
        """精英怪贴着脸、血条认不出来的时候，白星在它身上也会当成在后面那只身上：先等等。锁上以后看到过它的血条、上面没有星，才信；一直看不到，等满三秒。"""
        _, port = fight(lambda t: dict(foes=(foe(x=900, size=30, hp=100 - t, locked=True, star=(900, 520)), *((foe(x=1100, size=36, kind="精英"),) if 4 <= t < 5 else ()))), minutes=.2)
        self.assertEqual([], [t for t in port.strikes() if 5.2 < t < 6.1])
        self.assertTrue([t for t in port.strikes() if 6.5 < t < 8])
        one = play.Play(port, lookout=Watch(), reader=Eyes())
        for ago, hurt, pressed, wait in ((2., 0., 3., False), (2., 0., 2.2, True), (4., 0., 2.2, True), (4., 0., 3.2, False), (4., 4., 2.2, False)):
            one.seen_t, one.other_at, one.wary_at, one.fingers.last["target"] = 100., 100 - ago, 100 - hurt, 100 - pressed
            with self.subTest(ago=ago, hurt=hurt, pressed=pressed):
                self.assertEqual(wait, one._hiding(100.))

    def test_one_of_several_goes_out_of_sight(self):
        """旁边有两只不该打的，锁着的正是其中一只。它的血条忽闪了一下，白星就算到了要打的那只头上：另一只还看得见，也不能当成都看得见。镜头转开了看不到的不算。"""
        for x, wait in ((1000, True), (1e4, False)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes())
            one.other_at = one.wary_at = one.seen_t = 100.
            one.tally.rows = [play._Bar(at, 400., 100., 100., 100., seen, False, skip=skip) for at, seen, skip in ((900, 100., False), (1300, 100., True), (x, 99.8, True))]
            with self.subTest(x=x):
                self.assertEqual(wait, one._hiding(100.))

    def test_the_star_comes_back_on_somebody_else(self):
        """打倒了锁着的那只，锁定自己挪到旁边那只身上，镜头跟着转过去，白星又停在老地方：头上的名牌换了一块，得从头认，不能还当是刚才那只。"""
        for name, struck in (("加多利", False), ("嘟噜", True)):
            for plate, star in ((4., 4.15), (4.15, 4.3), (4.3, 4.5), (4.3, 5.)):        # 换过来以后，名牌、星各什么时候又看得到
                port = Desk(lambda t: (dict(tags=() if 4 <= t < plate else (((1083, 340), "嘟噜" if t < 4 else name),), star=None if 4 <= t < star else (1083, 480)), True))
                one = play.Play(port, minutes=.15, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
                one.run()
                with self.subTest(name=name, plate=plate, star=star):
                    self.assertTrue([t for t in port.strikes() if t < 4])
                    self.assertEqual(struck, bool([t for t in port.strikes() if t > 4.3]))

    def test_new_ones_all_the_time_do_not_hold_it_up_forever(self):
        """跟前隔一秒多就冒出来一只新的，每次都得重新看清两秒：一直动不了手，站着白挨打，十几秒就不打了。"""
        port = Desk(lambda t: (dict(foes=(foe(x=900), *((foe(x=1150 + 300 * (int(t / 1.6) % 2)),) if t % 1.6 < 1.1 else ()))), True))
        one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes())
        one.scouted = True
        while port.t - port.start < 6.:
            one.strike(.3)
        self.assertGreater(len([t for t in port.strikes() if t >= 2.]), 3, "来路看清了的当人堆看：跟前每条头上都没写 SPECIAL，照打（第四轮）")
        self.addCleanup(setattr, play, "CROWD", play.CROWD)
        play.CROWD = 0
        port = Desk(port.scene)
        one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes())
        while one.strike(.3) is None:
            self.assertLess(port.t - port.start, 20.)
        self.assertEqual("busy", one.end.why)
        self.assertIn("冒出来", one.end.text)

    def test_the_wide_bar_of_an_elite_above_our_star(self):
        """锁着的是一只要打的、还没招惹过的，精英怪的宽血条正好也在那颗星上方：星是名牌底下那只的，别解开；可也说不准，横着绕开了再打。"""
        plate = ((900, 380), "嘟噜")
        port = Desk(lambda t: (dict(tags=(plate,), foes=(foe(x=700, y=300, size=50, kind="精英", locked=t > 3, star=(905, 480) if t > 3 else None),) if t > 2 else (),
                                    star=(905, 480) if t <= 3 else None), True))
        one = play.Play(port, minutes=.15, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
        one.run()
        self.assertEqual([], [t for t, _ in port.pressed("target") if t < 9], "九秒到了要跑开，那一下解开不算")
        self.assertEqual([], port.strikes())
        self.assertTrue(port.pressed("left", "right"))

    def test_whoever_stood_behind_the_one_that_fell(self):
        """正打着的那只满着血就没了，过半秒原地露出来一条满血的，没见过它的名牌：是后面挡着的，是谁说不准，不打。没在打的那只被挡住了一下又露出来，还是它。"""
        for gone, refused in ((960, True), (1200, False)):
            port = Desk(lambda t: (dict(tags=(((960, 380), "嘟噜"), ((1200, 380), "嘟噜")) if t < 2.5 else (),
                                        foes=() if t < 2.5 else tuple(foe(x=x, size=size) for x, size in ((960, 30), (1200, 26)) if x != gone or not 4 <= t < 4.6)), True))
            one = play.Play(port, minutes=.09, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
            one.run()
            with self.subTest(gone=gone):
                self.assertTrue([t for t in port.strikes() if t < 4])
                self.assertEqual([refused], [row.skip for row in one.tally.rows if round(row.x, -1) == gone and row.seen > 104.6])

    def test_a_blow_that_only_hid_it(self):
        """刀光把星和名牌都盖住了半秒多，当成倒了；它又顶着掉过血的血条冒出来：没倒，数要改回来。"""
        near = dict(tags=(((960, 340), "嘟噜"),), star=(960, 480))
        port = Desk(lambda t: (near if t < 4 else dict() if t < 4.8 else dict(foes=(foe(hp=60),)), True))
        one, counted = play.Play(port, minutes=.1, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利"))), []
        while port.t - port.start < 5.5:
            one.strike(.1)
            counted.append(one.tally.kills)
        self.assertEqual(([0, 1, 0], False), ([kills for kills, _ in itertools.groupby(counted)], one.tally.rows[0].skip))

    def test_a_flash_over_the_star_is_not_a_turn(self):
        """一刀没打死，刀光把星和名牌都盖住了两眼，它再露出来时名牌换成了血条：镜头没转过，还认得出就是它，接着打。"""
        port = Desk(lambda t: (dict(tags=(((960, 340), "嘟噜"),), star=(960, 480)) if t < 4 else dict() if t < 4.25 else dict(foes=(foe(hp=60, y=360, locked=True, star=(960, 480)),)), True))
        one = play.Play(port, minutes=.12, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
        one.run()
        self.assertTrue([t for t in port.strikes() if t > 5])

    def test_a_little_hop_does_not_wipe_the_names(self):
        """锁着的那只自己往旁边跳一小步，不是锁定带着镜头在转：名字不用从头再认，不然一直没法出手。"""
        port = Desk(lambda t: (dict(foes=(foe(x=960 + 60 * (int(t) % 2), hp=100 - t, locked=True),)), True))
        one = play.Play(port, minutes=.15, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), alone=True)
        one.run()
        self.assertEqual(-math.inf, one.heads.again_at)
        self.assertGreater(len(port.strikes()), 5)

    def test_the_way_is_blocked_by_somebody_else(self):
        """锁着要打的那只，走过去却被不该打的那只挡住了：绕开，不对着它挥。"""
        plates = lambda t: (((960, 350), "嘟噜"), ((1300, 350), "加多利")) if t < 2 else ()
        for reach in (play.NEAR, 12.):              # 前一只将就过、够得着放宽了的，这时候也不算
            port = Desk(lambda t: (dict(tags=plates(t), foes=() if t < 2 else (foe(x=975, y=352, size=16, locked=True, star=(980, 480)), foe(x=1300, y=352, size=30))), True))
            one = play.Play(port, minutes=.5, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
            one.reach = reach
            with self.subTest(reach=reach):
                self.assertEqual("mixed", one.run().why)
                self.assertEqual([], port.strikes())
                self.assertTrue(port.pressed("left", "right"))

    def test_nobody_is_struck_while_plates_are_not_being_looked_for(self):
        """名牌一阵子没查过了，旁边冒出来的看不到：先不出手，闪黄光也只躲。"""
        end, port = fight(lambda t: dict(foes=(foe(hp=100 - t),), tags=None if t > 4 else (), alerts=(Alert("黄", 107.),) if 7 <= t < 7.7 else ()), minutes=.15)
        self.assertTrue([t for t in port.strikes() if t < 4.])
        self.assertEqual(([], 1), ([t for t in port.strikes() if t > 5.3], len(port.pressed("dodge"))))

    def test_the_empty_spot_is_not_struck_again(self):
        """满着血挨了一下整条就不见了：多半一下就倒了，原地可能马上又冒出来一只特殊的，别接着对着原地挥。"""
        _, port = fight(lambda t: dict(foes=(foe(),) if t < 4. else ()), minutes=.1)
        self.assertTrue([t for t in port.strikes() if 3.6 < t < 4.2])
        self.assertEqual([], [t for t in port.strikes() if t > 4.3])

    @patch.object(play, "SHOVE", 0.)
    def test_one_blow_kill_then_another_full_one(self):
        """低档里一下就打死一只：它的血条满着就没了，数不成打倒。原地又冒出来一只满血的，数目没变多，也要先停手看清。"""
        for back in (4.5, 5.2, 7.):
            with self.subTest(back):
                end, port = fight(lambda t: dict(foes=(foe(x=960),) if t < 4. or t >= back else ()), minutes=.2)
                strikes = port.strikes()
                self.assertTrue([t for t in strikes if 3. < t < 4.])
                self.assertEqual([], [t for t in strikes if back + .25 < t < back + 2.])
                self.assertTrue([t for t in strikes if t > back + 2.1])

    def test_one_that_shows_up_on_the_way_over(self):
        """已经看清两秒、正走过去，跟前又冒出来一只：第一下之前也要重新看清两秒。"""
        end, port = fight(lambda t: dict(foes=(foe(x=900, size=min(29., 14 + 3 * t)), *((foe(x=1250),) if t >= 4.6 else ()))), minutes=.2)
        self.assertEqual([], [t for t in port.strikes() if 4.85 < t < 6.6])
        self.assertTrue([t for t in port.strikes() if t > 6.7])

    def test_one_already_hurt_does_not_hold_it_up(self):
        """掉过血的走出镜头又回来，还是那一只；远处另一群里多一只，也够不着：都不用停。"""
        end, port = fight(lambda t: dict(foes=(foe(x=900, hp=100 - 4 * t), *((foe(x=1300, hp=60),) if not 5 <= t < 7.5 else ()),
                                               *((foe(x=1500, size=8),) if t > 7.5 else ()))), minutes=.2)
        self.assertTrue([t for t in port.strikes() if 7.6 < t < 8.6])

    def test_a_glimpse_cut_off_by_the_fight_is_not_a_flash(self):
        """图标刚亮了不到一秒就打起来了：打起来以后游戏不显示它，没了不等于看花了。中间停下来没在看的也一样。早就安静下来、后来才打起来的，照打。"""
        for icon, begins, pause, want in (((.7, 1.15), 1.5, None, "special"), ((.7, 1.15), 1.5, (.9, 2.8), "special"), ((.1, .5), 4.5, None, "timeout")):
            port = Desk(lambda t: (dict(in_battle=t > begins, foes=(foe(),) if t > begins else ()), True))
            one = play.Play(port, minutes=.15, seed=1, lookout=quiet(lambda t: icon[0] <= t < icon[1]), reader=Eyes())
            while one.end is None:
                now = port.t - port.start
                if pause and pause[0] <= now < pause[1]:            # 群落循环看到「像有」就只看不打
                    shot = port.shot(one.seen_t, .1)
                    one.lookout.glance(None, shot.t)
                    one.seen_t = shot.t
                else:
                    one.strike(.1)
            with self.subTest(icon=icon, pause=pause):
                self.assertEqual((want, want == "timeout"), (one.end.why, bool(port.strikes())))

    def test_a_glimpse_between_two_fights_is_not_a_flash(self):
        """一群打光了，血条没了一两秒，旁边重生一只特殊的，图标刚亮就又打起来了：不能因为读数的还没说「没在打」，就当成看花了。一直在打、图标闪了一下的才是。"""
        for lull, glimpse, want in ((1.5, 1.1, True), (2.5, 1.4, True), (.3, .1, False)):
            port = Desk(lambda t: (dict(foes=() if 4. <= t < 4. + lull else (foe(),), in_battle=None if 4. <= t < 4. + lull else True), True))
            look = quiet(lambda t: 4. + glimpse <= t < 4.05 + glimpse)
            one = play.Play(port, seed=1, lookout=look, reader=Eyes())
            while one.end is None and port.t - port.start < 4.6 + lull:
                one.strike(.1)
            with self.subTest(lull=lull):
                self.assertEqual(want, look.sure)

    def test_special_already_there_means_nothing_is_pressed(self):
        end, port = fight(still(foes=(foe(),)), watch=Watch(lambda t: play.FOUND))
        self.assertEqual(("special", []), (end.why, port.sent))

    def test_a_doubt_holds_fire_and_then_it_goes_on(self):
        end, port = fight(lambda t: dict(foes=(foe(hp=100 - t),)), minutes=.2, watch=Watch(lambda t: play.MAYBE if 4 <= t < 5 else play.NONE))
        during = [t for t in port.strikes() if 4.2 <= t <= 5.]
        self.assertEqual([], during)
        self.assertGreater(len([t for t in port.strikes() if t > 5]), 2)
        self.assertEqual("timeout", end.why)

    @patch.object(play, "SHOVE", 0.)
    def test_one_look_at_it_lets_go_of_what_is_already_in_the_hand(self):
        """正按着重击，看到一眼：当场就松，不等看第二眼，也不等重击按满。"""
        port = Desk(still_shown(foes=(foe(),)))
        one = play.Play(port, minutes=.08, seed=1, reader=Eyes(), lookout=Watch(lambda t: play.MAYBE if 4 <= t < 4.4 else play.NONE))
        one.brain.decide = lambda r, real=one.brain.decide: real(r) and Intent("heavy_attack", "试", hold_s=3.)
        one.run()
        rows = [row for row in port.sent if row[0] <= 4.4]
        self.assertEqual(("up", "heavy_attack"), rows[-1][1:])
        self.assertTrue(4. <= rows[-1][0] <= 4.13, rows)

    def test_in_doubt_it_still_gets_out_of_the_way(self):
        end, port = fight(lambda t: dict(foes=(foe(),), alerts=(Alert("红", 104.1),) if 4.1 <= t < 4.8 else ()), minutes=.1,
                          watch=Watch(lambda t: play.MAYBE if 4 <= t < 5 else play.NONE))
        self.assertEqual(1, len(port.pressed("dodge")))
        self.assertEqual([], [t for t in port.strikes() if 4.13 < t < 5])
        _, port = fight(lambda t: dict(foes=(foe(),), alerts=(Alert("红", 104.1),) if 4.1 <= t < 4.8 else ()), minutes=.1,
                        watch=Watch(lambda t: play.MAYBE if 4.53 <= t < 5 else play.NONE))
        self.assertLess(port.pressed("dodge")[0][0], 4.668, "已经等着要闪了才看到那一眼：照原来的时刻闪，不推后")

    def test_after_the_screen_was_hidden_it_waits_two_seconds_again(self):
        """过场里冒出来的，图标还没画上。回来第一眼干净不算数。"""
        port = Desk(lambda t: (dict(foes=(foe(hp=100 - t),)), not 5 <= t < 8))
        port.stopped = lambda: ""
        look = play.Lookout()
        look._minimap, look.far = (lambda frame, t: False), (lambda frame, t: None)
        one = play.Play(port, minutes=.25, seed=1, lookout=look, reader=Eyes())
        one.fingers.last["ultimate"] = 104.9
        self.assertEqual("timeout", one.run().why)
        self.assertTrue([t for t in port.strikes() if t < 5])
        self.assertGreater(min(t for t in port.strikes() if t > 5.2), 10.)

    def test_no_blow_while_the_minimap_cannot_be_read(self):
        """这时候来了黄圈也只躲：反制也会打掉血。"""
        end, port = fight(lambda t: dict(foes=(foe(),), alerts=(Alert("黄", 102.2),) if 2.2 <= t < 2.9 else ()), minutes=.3, watch=Watch(lambda t: play.UNSURE))
        self.assertEqual([], port.strikes())
        self.assertEqual(1, len(port.pressed("dodge")))
        self.assertEqual("unsure", end.why)
        self.clean(port)

    def test_menu_or_paid_page_gets_no_key_at_all(self):
        end, port = fight(lambda t: dict(foes=(foe(),), menu=t >= 5))
        self.assertEqual("blind", end.why)
        self.assertLessEqual(port.sent[-1][0], 5.15)
        self.assertEqual("up", port.sent[-1][1])
        self.assertTrue(5.9 <= port.t - port.start <= 6.6, "认不出超过 1 秒就停")
        self.clean(port)

    def test_what_could_not_be_read_is_written_down(self):
        """认不出战斗界面不打了的，日志里要看得出是哪一样：12-30 玩家的璐璐卡，只有一句「看不清」，猜了半天。"""
        rows, clips = [], []
        diary = SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *what: clips.append(what), folder=None, close=lambda: None)
        port = Desk(lambda t: (dict(foes=(foe(),), menu=t >= 5), t < 5))
        end = play.Play(port, minutes=3., seed=1, lookout=Watch(), reader=Eyes(), diary=diary).run()
        self.assertEqual("blind", end.why)
        self.assertEqual(1, len([row for row in rows if "blind" in row]), "只写一回")
        self.assertEqual([("队伍栏", "认不出"), ("技能栏", "认不出")], [(why, what) for _, _, why, what in clips if what == "认不出"])
        self.assertEqual({}, hud.unread(None))
        self.assertEqual({"hp": [100., 100., 100.], "bar": 0.}, hud.unread(Screen(3).menu().team().img))
        self.assertGreater(hud.unread(Screen(3).skills().img)["bar"], .9)

    def test_a_flicker_is_not_the_end(self):
        end, port = fight(lambda t: dict(foes=(foe(hp=100 - t),), menu=5 <= t < 5.6), minutes=.2)
        self.assertEqual("timeout", end.why)
        self.assertEqual([], [t for t in port.strikes() if 5.12 <= t <= 5.6])
        self.assertTrue([t for t in port.strikes() if t > 5.6])

    def test_the_big_skill_may_hide_the_screen_for_a_while(self):
        """星决技有过场，界面会藏起来几秒。那几秒一个键都不发，回来接着打。"""
        cast = []

        def scene(t):
            if not cast and port_box and port_box[0].pressed("ultimate"):
                cast.append(port_box[0].pressed("ultimate")[0][0])
            hidden = cast and cast[0] + .2 <= t < cast[0] + 3.5
            return dict(foes=(foe(hp=100 - t),), ultimate=not cast, menu=hidden)
        port_box = []
        port = Desk(lambda t: ((row := scene(t)), not row.get("menu")))
        port_box.append(port)
        end = play.Play(port, minutes=.25, seed=1, lookout=Watch(), reader=Eyes()).run()
        self.assertEqual("timeout", end.why)
        self.assertEqual([], [t for t in port.strikes() if cast[0] + .35 < t < cast[0] + 3.5])
        self.assertTrue([t for t in port.strikes() if t > cast[0] + 3.5])

    def test_coming_back_from_the_big_skill_is_not_taken_for_a_lost_minimap(self):
        """过场里看不到小地图。界面回来的头几眼还没看清，不能当成「一直看不清」就停了。"""
        port = Desk(lambda t: (dict(foes=(foe(hp=100 - t),), ultimate=t < 3), not (port.pressed("ultimate") and 0 <= t - port.pressed("ultimate")[0][0] - .2 < 5.4)))
        cast = lambda: port.pressed("ultimate")[0][0]
        watch = Watch(lambda t: play.UNSURE if port.pressed("ultimate") and t < cast() + 6.4 else play.NONE)
        end = play.Play(port, minutes=.25, seed=1, lookout=watch, reader=Eyes()).run()
        self.assertEqual("timeout", end.why)
        self.assertTrue([t for t in port.strikes() if t > cast() + 6.4])

    def test_another_group_far_away_is_somebody_elses_business(self):
        """打的是眼前这一群。打完了，远处还看得见别的一群，不跟过去。"""
        end, port = fight(lambda t: dict(foes=(foe(hp=max(0., 100 - 20 * (t - 2))), foe(size=8, x=500)) if t < 6 else (foe(size=8, x=500),)))
        self.assertEqual(("won", 1), (end.why, end.kills))
        self.assertEqual([], port.pressed("forward"))

    def test_locked_on_a_far_one_beside_a_plate(self):
        """倒了一只，锁定跳到远处一条血条身上，旁边又立着一块名牌：锁着的时候镜头转不过去，不能对着那块名牌干站着，站到时间用完。"""
        end, port = fight(lambda t: dict(foes=(foe(hp=max(0., 100 - 40 * (t - 2)), locked=True, star=(960, 500)),)) if t < 4.5 else {} if t < 5.3 else
                          dict(foes=(foe(size=8, x=1040, locked=True, star=(1040, 470)),), tags=(((480, 404), "嘟噜"),)), minutes=.15)
        self.assertTrue([t for t, _ in port.pressed("forward") if t > 5.], port.sent[-6:])

    def test_flickering_health_is_not_good_enough(self):
        end, port = fight(lambda t: dict(foes=(foe(),), hp=(100, 100, 100) if int(t / .2) % 2 else (None, 100, 100)))
        self.assertEqual(("health", []), (end.why, port.strikes()))

    def test_stop_button_lets_go_within_a_fifth_of_a_second(self):
        for at in (.5, 4., 4.33):
            end, port = fight(still(foes=(foe(size=10),) if at < 1 else (foe(),)), stop_at=at)
            self.assertEqual(("halted", "你点了停止。"), (end.why, end.text))
            self.assertLessEqual(port.t - port.start, at + .2)
            self.clean(port)

    def test_no_picture_lets_go_and_soon_gives_up(self):
        end, port = fight(still(foes=(foe(size=10),)), dark_from=1.)
        self.assertEqual("blind", end.why)
        self.assertLessEqual(port.sent[-1][0], 1.2, "新画面不来，0.2 秒之内就松手")
        self.clean(port)

    def test_even_a_bug_in_the_loop_leaves_no_key_down(self):
        port, reader = Desk(still_shown(foes=(foe(size=10),))), Eyes()
        reader.read = lambda frame, t, fast=True, slow=True, real=reader.read: 1 / 0 if t > 101.5 else real(frame, t, fast, slow)
        with self.assertRaises(ZeroDivisionError):
            play.Play(port, seed=1, lookout=Watch(), reader=reader).run()
        self.assertTrue(port.pressed("forward"))
        self.clean(port)

    def test_slow_frames_are_not_a_lost_desktop(self):
        """取一帧有时要 0.12 秒。只要新画面还在来，走着的就接着走，不能一顿一顿的。"""
        port = Desk(still_shown(foes=(foe(size=10),)))
        port.EVERY = .12
        one = play.Play(port, minutes=.03, seed=1, lookout=Watch(), reader=Eyes())
        one.run()
        self.assertEqual([("down", "forward"), ("up", "forward")], [row[1:] for row in port.sent])

    def test_health_nobody_can_read_means_no_fight(self):
        end, port = fight(still(foes=(foe(),), hp=(None, None, None)))
        self.assertEqual(("health", []), (end.why, port.strikes()))
        self.assertIn("血量", end.text)

    def test_a_boss_is_left_alone(self):
        end, port = fight(lambda t: dict(foes=(foe(),) if t < 4 else (foe(kind="首领"), foe())))
        self.assertEqual("boss", end.why)
        self.assertLessEqual(max(port.strikes()), 4.4)
        self.assertTrue(port.pressed("back"), "先离开它")
        self.clean(port)

    def test_much_higher_level_stops_before_it_begins(self):
        end, port = fight(still(foes=(foe(),), level=80), level=50)
        self.assertEqual(("strong", []), (end.why, port.strikes()))
        self.assertIn("80", end.text)
        self.assertTrue(port.pressed("back"), "它就在跟前，说完了还得走开")
        end, port = fight(lambda t: dict(foes=(foe(size=min(18, 8 + 2 * t)),), level=80 if t > 3 else None), level=50)
        self.assertEqual(("strong", []), (end.why, port.pressed("back")), "离得还远，站住就行")
        self.assertEqual("timeout", fight(lambda t: dict(foes=(foe(hp=100 - t),), level=60), level=50, minutes=.1)[0].why)
        self.assertEqual("timeout", fight(lambda t: dict(foes=(foe(hp=100 - t),), level=80), minutes=.1)[0].why, "不知道自己几级就不判")

    def test_nothing_in_sight_looks_around_and_says_so(self):
        end, port = fight(still(in_battle=False))
        self.assertEqual(("none", []), (end.why, port.strikes()))
        self.assertTrue(5. <= port.t - port.start <= 9., port.t - port.start)
        self.assertEqual([72.] * 9, [turn for _, turn in port.turned], "头一圈只看，第二圈每一面都让锁定帮忙找一下")
        self.assertEqual(5, len(port.pressed("target")))

    @patch.object(play, "PUSH", False)
    def test_walks_up_to_a_far_one_then_stands_and_hits(self):
        end, port = fight(lambda t: dict(foes=(foe(size=min(29, 8 + 4 * t), hp=100 - t),)), minutes=.2)
        first = port.strikes()[0]
        walk = [row for row in port.sent if row[2] == "forward"]
        self.assertEqual("down", walk[0][1])
        self.assertLess(walk[0][0], .5)
        self.assertGreater(first, 3.)
        self.assertEqual("up", [row for row in walk if row[0] <= first][-1][1], "走到了先站住再打")
        self.assertTrue(all(b[0] - a[0] <= 2.2 for a, b in zip(walk[::2], walk[1::2])), "按满三秒会变成自己一直跑")
        self.assertGreater(len(walk), 2)
        self.assertTrue(all(a[0] - b[0] >= .08 for a, b in zip(walk[2::2], walk[1::2])), "松开马上又按，游戏看不出松过")

    def test_turns_to_face_the_one_at_the_side(self):
        _, port = fight(still(foes=(foe(x=1700, size=10),)), minutes=.03)
        self.assertGreater(port.turned[0][1], 20)
        _, port = fight(still(foes=(foe(x=1700, size=10, locked=True),)), minutes=.03)
        self.assertEqual([], port.turned, "锁着的时候镜头自己会跟")

    def test_a_tap_does_not_become_a_heavy_blow_while_the_camera_turns(self):
        """敌人左右乱跳，边打边转。左键按满四分之一秒就是重击，放出去收不回来。"""
        _, port = fight(lambda t: dict(foes=(foe(size=40, x=520 if int(t) % 2 else 1400, hp=100 - 2 * t),)), minutes=.3)
        self.assertGreater(len(port.turned), 5)
        downs, ups = ([t for t, way, name in port.sent if (way, name) == (how, "attack")] for how in ("down", "up"))
        self.assertGreater(len(downs), 10)
        self.assertLess(max(up - down for down, up in zip(downs, ups)), .15)

    def test_losing_sight_on_the_way_does_not_hold_the_key_down_too_long(self):
        """朝它走着，血条被石头挡住一会儿：前进键照样两秒松一次，按满三秒会变成自己一直跑。"""
        for hidden in (1.9, 2.3, 3.):
            _, port = fight(lambda t: dict(foes=() if hidden <= t < hidden + 1.1 else (foe(size=8 + 1.5 * t),)), minutes=.1)
            walk = [row for row in port.sent if row[2] == "forward"]
            self.assertTrue(all(b[0] - a[0] <= 2.2 for a, b in zip(walk[::2], walk[1::2])), (hidden, walk))

    def test_the_hand_letting_go_on_its_own_is_not_being_stuck(self):
        """认字那条线程起了疑心，会自己松手、一阵子不许按。没在走，就不算走不动；放开了马上接着走。"""
        for long in (.3, 2.5):
            port = Desk(lambda t: (dict(foes=(foe(size=8 + 2 * min(t, 1) + 2 * max(0., t - 1 - long)),)), port.wary(t) and port.release() or True))
            port.wary = lambda t: 1 <= t < 1 + long
            end = play.Play(port, minutes=.13, seed=1, lookout=Watch(), reader=Eyes()).run()
            self.assertNotEqual("stuck", end.why, long)
            again = [t for t, _ in port.pressed("forward") if t > 1 + long]
            self.assertLess(again[0], 1.2 + long, "手放开以后马上接着走")

    def test_chasing_one_that_keeps_running_ends(self):
        end, port = fight(lambda t: dict(foes=(foe(size=9 + abs(t % 3 - 1.5)),)))
        self.assertEqual(("stuck", []), (end.why, port.strikes()))
        self.assertTrue(20 <= port.t - port.start <= 23, port.t)
        self.assertIn("没追上", end.text)

    def test_making_do_with_one_does_not_count_for_the_next(self):
        """第一只被挡着，将就着隔远一点打。第二只站得更远也打不着，就得走近，不能站着空挥。"""
        def scene(t):
            if t < 12:
                return dict(foes=(foe(size=14, hp=max(0., 100 - 12 * max(0, t - 5))),))
            return dict(foes=(foe(size=min(29, 14 + 4 * max(0., t - 16)), x=700, hp=100 if t < 20 else 100 - 5 * (t - 20)),))
        _, port = fight(scene, minutes=.5)
        self.assertTrue([t for t, _ in port.pressed("forward") if 14 < t < 18], port.pressed("forward"))

    def test_stuck_on_the_way_stops_after_two_seconds(self):
        end, port = fight(still(foes=(foe(size=9),)))
        self.assertEqual(("stuck", []), (end.why, port.strikes()))
        self.assertTrue(2. <= port.t - port.start <= 3.2)
        self.clean(port)

    def test_stuck_but_locked_on_swings_a_few_times(self):
        """隔着一盆花走不过去，可锁着它：挥一刀人会往前扑半米，先挥几下。一直打不着的才算了。"""
        end, port = fight(still(foes=(foe(size=11, locked=True),)), minutes=.7)
        self.assertEqual("miss", end.why)
        self.assertGreater(len(port.pressed("attack")), 3)
        self.assertGreater(port.strikes()[0], 2., "先走，走不动了才挥")

    def test_as_close_as_it_gets_counts_as_there(self):
        """走到多近算够得着是猜的。顶住了又已经挨得很近，就当走到了，打打看。"""
        end, port = fight(lambda t: dict(foes=(foe(size=17, hp=100 - t),)), minutes=.2)
        self.assertEqual("timeout", end.why)
        self.assertGreater(len(port.pressed("attack")), 3)

    def test_a_tough_one_is_not_given_up_on(self):
        """血厚的一秒只掉一点点，也是在掉血，不能十二秒就说「几乎没掉血」。"""
        end, port = fight(lambda t: dict(foes=(foe(hp=100 - .4 * t),)), minutes=.5)
        self.assertEqual("timeout", end.why)
        self.assertGreater(port.strikes()[-1], 25.)

    def test_the_last_bit_of_health_shows_no_bar_and_is_still_finished(self):
        """小怪血低于约 8% 时血条认不出来。不能转头就走，把只剩一口气的留在那儿。"""
        def scene(t, *others):
            left = 100 - 4 * max(0., t - 2)
            return dict(foes=((foe(hp=left),) if left > 8 else ()) + others)
        end, port = fight(scene)
        self.assertEqual(("won", 1), (end.why, end.kills))
        self.assertGreater(port.strikes()[-1], 27., "按这个快慢，到第 27 秒才打得完")
        self.assertLess(port.strikes()[-1], 30.)
        _, port = fight(lambda t: scene(t, foe(x=1500, size=25)), minutes=.5)
        self.assertEqual([], [at for at, _ in port.turned if 25.1 < at < 27.], "旁边还有一只，也先把这只打完")
        self.assertTrue([at for at, _ in port.turned if at > 27.5], "打完了再转过去")

    def test_a_picture_that_stays_unclear_does_not_keep_it_swinging(self):
        """只剩一口气的那只认不出血条了，旁边又有像血条的东西，一直「看不准」有没有敌人：打几秒就收，不能挥到时间用完。"""
        end, port = fight(lambda t: dict(foes=(foe(hp=100 - 12 * max(0., t - 2)),) if t < 9.6 else None))
        self.assertEqual("won", end.why)
        self.assertLess(port.strikes()[-1], 13.)

    def test_the_next_one_a_bit_further_off_is_walked_up_to(self):
        """第一只在跟前打倒，第二只站得稍远（差一点才够得着）：三秒没打着就走近，不能站着挥十二秒就收场。"""
        def scene(t):
            if t < 9:
                return dict(foes=(foe(hp=max(0., 100 - 14 * max(0., t - 2))),))
            walked = sum(min(t, b[0]) - a[0] for a, b in zip(port.sent, port.sent[1:]) if a[1:] == ("down", "forward") and a[0] < t)
            return dict(foes=(foe(size=min(29, 19 + 4 * walked), hp=100 if 19 + 4 * walked < 22 else max(60., 100 - 4 * (t - 13))),))
        port = Desk(lambda t: (scene(t), True))
        end = play.Play(port, minutes=.45, seed=1, lookout=Watch(), reader=Eyes()).run()
        self.assertTrue([t for t, _ in port.pressed("forward") if 9 < t < 15], port.pressed("forward"))
        self.assertEqual("timeout", end.why)

    def test_walking_is_not_swinging_in_vain(self):
        """第二只在远处，走过去要十几秒。这段时间一下没打，不能算「打了一阵，对方几乎没掉血」。"""
        def scene(t):
            if t < 8:
                return dict(foes=(foe(hp=max(0., 100 - 17 * max(0., t - 2))),))
            size = min(29., 10 + .8 * (t - 8))
            return dict(foes=(foe(size=size, hp=100 if size < 22 else max(60., 100 - 4 * (t - 23))),))
        self.assertEqual("timeout", fight(scene, minutes=.6)[0].why)

    def test_being_hit_by_nobody_in_sight_is_not_a_win(self):
        for hurt, why in ((lambda t: t > 8, "hidden"), (lambda t: 12.5 <= t < 14, "hidden"), (lambda t: 8 < t < 11, "won")):
            end, port = fight(lambda t: dict(foes=(foe(hp=max(0., 100 - 12 * (t - 2))),) if t < 9 else (), hurt=hurt(t)))
            self.assertEqual(why, end.why, "转圈的时候挨过一下就算，不看收尾那一瞬间；最后那只临死前打的不算")
        end, port = fight(lambda t: dict(foes=(foe(hp=max(0., 100 - 12 * (t - 2))),) if t < 9 else (), hurt=t > 8))
        self.assertTrue(port.pressed("back"), "先撤")
        self.assertIn("看不到是谁", end.text)

    def test_being_bitten_by_the_one_left_alone_is_no_mystery(self):
        """要打的打完了，旁边那只不该打的还在咬人：知道是谁，这一处照样算打完，先跑开。"""
        port = Desk(lambda t: (dict(foes=(*((foe(x=900, hp=100 - 40 * (t - 3), locked=t > 3.5, star=(900, 520) if t > 3.5 else None),) if t < 5 else ()), *((foe(x=1200, size=36, kind="精英"),) if t > 2 else ())),
                                    tags=(((900, 380), "嘟噜"),) if t < .5 else (), hurt=t > 3), True))
        end = play.Play(port, minutes=1., seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), alone=True).run()
        self.assertEqual("won", end.why, end.text)
        self.assertIn("别的在追你", end.text)

    def test_looks_first_then_walks(self):
        """血量、小地图还没看清，就别朝怪走过去：查不过的时候人已经站在它跟前了。"""
        end, port = fight(still(foes=(foe(size=10),), hp=(None, None, None)))
        self.assertEqual(("health", []), (end.why, port.sent))
        end, port = fight(still(foes=(foe(size=10),)), watch=Watch(lambda t: play.UNSURE))
        self.assertEqual(("unsure", []), (end.why, port.sent))

    def test_blows_that_never_land_do_not_go_on_forever(self):
        end, port = fight(still(foes=(foe(),)))
        self.assertEqual("miss", end.why)
        self.assertLess(port.t - port.start, 60.)

    def test_too_many_down_runs_away_and_only_dodges(self):
        def scene(t):
            return dict(foes=(foe(size=29 if t < 7 else 8, hp=100 - t),), hp=(100, 100, 100) if t < 5 else (0, 0, 60),
                        active=1 if t < 5 else 3, alerts=(Alert("红", 105.8),) if 5.8 <= t < 6.5 else ())
        end, port = fight(scene)
        self.assertEqual("downs", end.why)
        self.assertEqual((1, 2), end.downs)
        ran = port.pressed("back")[0][0]
        self.assertTrue(5. < ran < 6.)
        self.assertEqual([], [t for t in port.strikes() if t > ran])
        self.assertEqual(1, len(port.pressed("dodge")))
        self.assertIn("跑开", end.text)
        self.clean(port)

    def test_what_happens_while_running_away_is_told(self):
        near = still(foes=(foe(),))
        end, port = fight(near, minutes=.08, stop_at=8.)
        self.assertEqual("halted", end.why)
        self.assertRegex(end.text, "时间到了.*你点了停止")
        end, port = fight(near, minutes=.08, watch=Watch(lambda t: play.FOUND if t > 8 else play.NONE))
        self.assertEqual("special", end.why)
        self.assertRegex(end.text, "时间到了.*特殊奇波")

    def test_low_health_is_another_kind_of_ending(self):
        end, _ = fight(lambda t: dict(foes=(foe(hp=100 - t),), hp=(100, 100, 100) if t < 5 else (10, 12, 9)))
        self.assertEqual(("retreat", ()), (end.why, end.downs))

    def test_every_ending_has_its_own_words(self):
        self.assertEqual(len(play.SAID), len(set(play.SAID.values())))
        for text in play.SAID.values():
            self.assertRegex(text, r"[。]$")

    def test_picture_to_key_is_quick(self):
        end, port = fight(lambda t: dict(foes=(foe(hp=100 - t),)), minutes=.4)
        self.assertGreater(end.presses, 10)
        self.assertLessEqual(end.lag_ms, 150)
        self.assertGreater(end.lag_ms, 60)

    def test_yellow_is_countered(self):
        _, port = fight(lambda t: dict(foes=(foe(hp=100 - t),), alerts=(Alert("黄", 104.),) if 4 <= t < 4.7 else ()), minutes=.1)
        self.assertEqual((1, 0), (len(port.pressed("counter")), len(port.pressed("dodge"))))

    def test_a_press_the_helper_turned_down_ends_it_and_is_not_counted(self):
        """助手说没按（鼠标不在画面里、前台不是游戏）：不能当成按下去了，也不再试第二下。"""
        port = Desk(still_shown(foes=(foe(),)), broken=("attack",))
        one, told = play.Play(port, seed=1, lookout=Watch(), reader=Eyes()), []
        one.brain.pressed = lambda intent, t: told.append(intent)
        end = one.run()
        self.assertEqual(("halted", 0, [], []), (end.why, end.presses, told, port.sent))
        self.assertIn("鼠标不在游戏画面里", end.text)

    def test_the_careful_way_never_lets_go_of_anything_it_cannot_take_back(self):
        """群落循环用的打法：技能、奇波、合击全亮着也只普攻，血少了也不换人（换上来那一下也会甩一招），挨打了只挡、只闪。"""
        team, policy = play.careful()

        def scene(t):
            ring = 20 <= t % 5 * 10 <= 27
            return dict(skill=True, ultimate=True, kibo=True, coop=True, hp=(30, 100, 100), foes=(foe(hp=max(20, 100 - t)),),
                        alerts=(Alert("红" if t % 10 > 5 else "黄", 100 + t // 5 * 5 + 2.),) if ring else ())
        port = Desk(lambda t: (scene(t), True))
        one = play.Play(port, team, policy, seed=1, lookout=Watch(), reader=Eyes())
        while port.t < 130. and one.end is None:
            one.strike()
        names = Counter(name for _, name in port.pressed())
        self.assertGreater(names["attack"], 30)
        self.assertGreater(names["dodge"], 0)
        self.assertGreater(names["counter"], 0)
        self.assertEqual({"attack", "dodge", "counter"}, set(names) - LEGS - {"target"})

    def test_one_down_is_enough_for_the_careful_way(self):
        team, policy = play.careful()
        port = Desk(lambda t: (dict(foes=(foe(),), hp=(100, 100, 100) if t < 6 else (100, 0, 100)), True))
        end = play.Play(port, team, policy, seed=1, lookout=Watch(), reader=Eyes()).run()
        self.assertEqual("downs", end.why)

    @patch.object(play, "SHOVE", 0.)
    def test_one_slice_at_a_time_for_the_habitat_loop(self):
        """群落循环一次只打一小段，中间它自己看画面、自己决定停不停。"""
        back = [math.inf]
        port = Desk(lambda t: (dict(foes=(foe(hp=100 - t),)), not back[0] <= t < back[0] + .6))
        one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes())
        for _ in range(20):
            before = port.t
            self.assertIsNone(one.strike())
            self.assertLessEqual(port.t - before, .3 + play.LAST + .075, "刚定下来的那一刀等它按下去、按够，再久就不行")
            self.assertEqual({}, port.held, "交回去的时候手上不能还按着攻击键")
        self.assertTrue(port.strikes())
        downs, ups = ([t for t, way, name in port.sent if (way, name) == (what, "attack")] for what in ("down", "up"))
        self.assertGreater(min(up - down for down, up in zip(downs, ups)), .04, "一段到点了也要按够再松：太短，游戏收不到")
        for slice_s in (.1, .11, .2, .3):               # 段末正好赶上刚定下来的那一刀：以前每一刀都作废，0.1 秒一段的头一刀以后再没挥出去过
            port = Desk(still_shown(foes=(foe(),)))
            one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes())
            while port.t - port.start < 8.:
                one.strike(slice_s)
            late = [b - a for a, b in zip(port.strikes(), port.strikes()[1:])]
            with self.subTest(slice_s=slice_s):
                self.assertLess(max(late), .9, late)
                self.assertGreater(len(late), 8)
        far = Desk(still_shown(foes=(foe(size=10),)))
        walker = play.Play(far, seed=1, lookout=Watch(), reader=Eyes())
        for _ in range(6):
            walker.strike()
            self.assertLessEqual(set(far.held), {"forward", "target"}, "走着的接着走，攻击键一个都不留")
        self.assertIn("forward", far.held)
        walker.cease()
        self.clean(far)
        one.cease()
        self.clean(port)
        port.t += 30.                       # 群落循环去忙别的了。回来头几眼认不出界面，不算一直看不到
        back[0], n = port.t - port.start - .2, len(port.sent)
        self.assertIsNone(one.strike())
        self.assertIsNone(one.strike(1.))
        self.assertEqual([], [row for row in port.sent[n:] if row[2] == "forward"])
        self.assertEqual([], port.turned, "回来第一眼还没看清，别急着转开去找")
        self.assertEqual("你点了停止。", (setattr(port, "stop_at", 0.), one.strike())[1].text)
        self.assertEqual("halted", one.strike().why, "停了就一直是停")


# ---- 整条线：离线对战当游戏，画面现画，读数、判断、放哨、按键都是真的 ----

CIRCLE = 144.5, 123.55, 92.34


def minimap(screen, icon=False):
    x, y, r = CIRCLE
    screen.disc(x, y, r, (90, 104, 92)).disc(x, y, r, (235, 235, 235), 1., 3)
    if icon:
        from apmap.bsm import special_kibo
        size = round(38 * r / 123)
        left, top = round(x + 22 - size / 2), round(y - 16 - size / 2)
        screen.img[top:top + size, left:left + size] = cv2.resize(special_kibo.load_template(), (size, size), interpolation=cv2.INTER_AREA)
    return screen


def marker(screen, metres, x=1100, y=300, look=""):
    """奇波头顶浮着的图标，下面写着多少米。「灰」是形状一样、没有颜色的东西；「亮」是刚冒出来的时候，外面套一圈黄光，颜色都冲淡了。"""
    from src.kibo import screen_marker
    drawn = cv2.imdecode(np.fromfile(screen_marker.ICON, np.uint8), cv2.IMREAD_UNCHANGED)
    size, (mx, my), (tx, ty) = (.8, (20, 24), (-17, 26)) if metres >= 60 else (1., (23, 30), (-24, 17))         # 照实拍量的，不拿被测的常数：远处的画得小，数字也低一点
    drawn = cv2.resize(drawn, None, fx=size, fy=size, interpolation=cv2.INTER_AREA)
    icon, solid = drawn[:, :, :3].copy(), drawn[:, :, 3:] > 127
    if look == "灰":
        icon = np.repeat(icon[:, :, 1:2], 3, 2)
    elif look == "亮":
        icon = cv2.addWeighted(icon, .65, np.full_like(icon, (225, 215, 250)), .35, 0)
    place = screen.img[y - my:y - my + icon.shape[0], x - mx:x - mx + icon.shape[1]]
    np.copyto(place, icon, where=solid)
    if look == "亮":
        cv2.circle(screen.img, (x, y), 34, (60, 180, 255), 8, cv2.LINE_AA)
    sheet = cv2.imdecode(np.fromfile(screen_marker.DIGITS, np.uint8), cv2.IMREAD_GRAYSCALE)
    for n, digit in enumerate(str(metres)):
        glyph = sheet[:, 13 * int(digit):13 * int(digit) + (8 if digit == "1" else 13), None].astype(np.float32) / 255
        left, top = x + tx + n * 11, y + ty
        spot = screen.img[top:top + 18, left:left + glyph.shape[1]]
        spot[:] = np.maximum(spot * (1 - .15 * (cv2.dilate(glyph, np.ones((3, 3)))[:, :, None] > .3)), 255 * (glyph > .45) * glyph)      # 白字，外面一圈淡淡的影子
    return screen


@lru_cache(maxsize=4)
def ground(colour=""):
    """背景，带不带闪光。画一次闪光要 0.3 秒，存着用。"""
    return (Screen(3).flash(colour, 860, 430) if colour else Screen(3)).img


class Arena:
    """离线对战接上假画面：按键真的打在它身上，画面照它现在的样子画。"""

    def __init__(self, *enemies, seed=1):
        self.g = sim._Fight(TEAM, enemies, None, seed, replace(sim.Eyes(), miss=0., colour=0.), sim.INSTANT, sim.Rules(), 1e9)
        for i in range(len(enemies)):
            self.g.push(self.g.rnd.uniform(2.5, 3.), self.g.begin, i, 0)
        self.special_at = self.marker_at = self.menu_at = math.inf     # 小地图上出现图标、头顶出现标记、画面变成别的，各在什么时候
        self.down, self.flashed = {}, []

    def advance(self, t):
        g = self.g
        while g.queue and g.queue[0][0] <= t and not g.over:
            at, _, what, args = heappop(g.queue)
            g.flow(at - g.t)
            g.t = at
            what(*args)
        if not g.over and t > g.t:
            g.flow(t - g.t)
            g.t = t

    def touch(self, name, t, down):
        """普攻和重击是同一个键，松开时才分得出；别的按下就算。"""
        self.advance(t)
        if name in LEGS or name == "target" or self.g.over:
            return
        if name in ("attack", "heavy_attack"):
            if down:
                self.down[name] = t
                return
            held = t - self.down.pop(name)
            self.g.press(Intent("heavy_attack", "", hold_s=held) if held >= .25 else Intent("attack", ""))
        elif down:
            self.g.press(Intent("swap", "", slot=int(name[4])) if name.startswith("swap") else Intent(name, ""))

    def paint(self, t):
        self.advance(t)
        if t >= self.menu_at:
            page = Screen(back=60).word("BUY", 960, 540, 2.)
            return page.img, hud.fighting_ui(page.img)
        g, hero, screen = self.g, self.g.heroes[self.g.active], Screen(back=0)
        lit = next((row[2] for f in g.foes if f.strike and not g.over for row in f.shown if row[0] + f.delay <= t <= row[0] + .7 + f.delay), "")
        self.flashed += [(t, lit)] if lit else []
        screen.img = ground(lit).copy()
        skill = hero.p.moves["skill"]
        left = max((1 - (t - at) / skill.cooldown_s for at in hero.used.get("skill", ())), default=0.)
        minimap(screen, icon=t >= self.special_at).menu()
        screen.team(g.active + 1, [round(h.hp) for h in g.heroes], [h.energy for h in g.heroes], dead=[i for i, h in enumerate(g.heroes) if h.hp <= 0])
        screen.skills(e=max(0., left), r=hero.energy / 100, q=hero.kibo / 100)
        for i, f in enumerate(g.foes):
            if f.hp > 0:
                screen.enemy(700 + 420 * i, 400, wide=215, hp=100 * f.hp / f.e.hp, star=i == g.lock)
        if t >= self.marker_at:
            marker(screen, 28, 1250, 250)
        return screen.img, hud.fighting_ui(screen.img)

    def play(self, *, setup=lambda one: None, stop_at=math.inf, **more):
        port, look = Desk(self.paint, stop_at=stop_at), play.Lookout()
        port.touched = self.touch
        if self.marker_at == math.inf:
            look.far = lambda frame, t: None    # 看一次要 40 毫秒，用不着的就不看，省一半时间
        one = play.Play(port, seed=1, lookout=look, **more)
        setup(one)
        return one.run(), port


class WholeLineTests(unittest.TestCase):
    def test_wins_a_fight(self):
        arena = Arena(replace(DUMMY, hp=600.), replace(DUMMY, hp=400.))
        end, port = arena.play()
        self.assertEqual(("won", "赢"), (end.why, arena.g.over), end)
        self.assertEqual(2, end.kills)
        self.assertGreater(len(port.strikes()), 3)
        self.assertLessEqual(end.lag_ms, 150)
        self.assertEqual({}, port.held)

    def test_the_last_of_its_health_is_finished_too(self):
        """血厚的一只只剩一成二：再打几下，真读数就认不出血条了，也要打完。"""
        arena = Arena(replace(DUMMY, hp=6000.))
        arena.g.foes[0].hp = 720.
        end, port = arena.play()
        self.assertEqual(("won", "赢"), (end.why, arena.g.over), end)

    def test_special_kibo_showing_up_is_never_hit(self):
        """整件作业最要紧的一条。小地图上出现图标那一刻起，最多 0.3 秒还可能有已经出手的，之后一下都不许有。"""
        for at in (4.2, 5.57):
            arena = Arena(replace(DUMMY, hp=1e6))
            arena.special_at = at
            end, port = arena.play()
            self.assertEqual("special", end.why)
            self.assertTrue(port.strikes(), "前面真的打了")
            self.assertLessEqual(port.strikes()[-1], at + .3)
            self.assertLessEqual(arena.g.last_cast, at + .3)
            self.assertLess(port.t - port.start, at + 1.5, "站着看满一秒还在，才说有")
            self.assertEqual({}, port.held)

    def test_only_the_marker_over_its_head_is_enough(self):
        """小地图上的图标被盖住，只有头顶那个带米数的标记看得见：从画面一路走到停手，也是 0.3 秒。"""
        arena = Arena(replace(DUMMY, hp=1e6))
        arena.marker_at = 3.4
        end, port = arena.play()
        self.assertEqual("special", end.why)
        self.assertTrue(port.strikes(), "前面真的打了")
        self.assertLessEqual(port.strikes()[-1], 3.7)
        self.assertLess(port.t - port.start, 5.)
        self.assertEqual({}, port.held)

    def test_a_page_in_the_way_gets_no_key(self):
        arena = Arena(replace(DUMMY, hp=1e6))
        arena.menu_at = 4.6
        end, port = arena.play()
        self.assertEqual("blind", end.why)
        self.assertLessEqual(port.pressed()[-1][0], 4.6 + .12)
        self.assertLessEqual(port.sent[-1][0], 4.6 + .15)
        self.assertEqual({}, port.held)

    @patch.object(play, "SHOVE", 0.)
    def test_red_flash_while_charging_lets_go_then_dodges(self):
        red = sim.Strike(3., ((1.4, 60., False),), ((.7, "红"),), ((1.1, 1.4),), 60.)
        arena = Arena(replace(DUMMY, hp=1e6, hurt=20., strikes=(red,)))

        def charge(one):
            """让它一直想按重击：看的是按住的时候来了预警怎么办。"""
            one.brain.decide = lambda r, real=one.brain.decide: real(r) and Intent("heavy_attack", "试", hold_s=3.)
        end, port = arena.play(setup=charge, stop_at=4.6)
        warned = arena.flashed[0][0]
        self.assertEqual("红", arena.flashed[0][1])
        after = [(way, name) for t, way, name in port.sent if t >= warned]
        self.assertEqual([("up", "heavy_attack"), ("down", "dodge")], after[:2], port.sent)
        dodged = port.pressed("dodge")[0][0]
        self.assertTrue(warned + .35 <= dodged <= warned + .69, (warned, dodged))
        self.assertEqual((1, 1), tuple(arena.g.dodged), "真的闪开了")


DEAD = 7.           # 锁定以后，镜头转到它离正中这么多度就停了，不会正对着它（实机录像里白星停在偏右七度）


class Meadow:
    """一片草地，几只没招惹过的奇波。照实机上看到的：没招惹过的只有名牌，十八米内才看得到，三十多米外就锁得上；锁上半秒后身上停着一颗星，镜头跟着它，鼠标转不动；
    锁着的时候再按是解开；挨了一下不倒的才冒出血条，旁边的也跟着冒，上面的圆标近了才认得出；名牌上的字比它挂的地方固定高出二十几个像素；
    个子高的名牌、血条挂得高，近了就在画面外面，血条比星高出太多的，读数的也认不出星是它的。锁没锁着，一秒都走四米四；闪一下窜出去四米多，接着按住就一直快跑。会飞的在天上飘，飘得高了刀够不着。"""
    LOCK_M, TAG_M, HIT_M, TOP_M, TEXT = 32., 18., 5., 1.2, 27.
    PLATE = 7.3                     # 名牌离镜头一米时放大到几倍。照四趟真记录：1 倍的离人中位 3.2 米，1.12 倍的 1.3 米；走远了最小八成多
    SWING_S = .3                    # 一刀要这么久，这中间再点，不多挥一刀
    BACK_PACE = 4.4                 # 锁着往后退，一秒几米
    BADGE_M = 6.                    # 血条上的圆标多近才认得出
    TILTED, LOW_M = True, 1.45      # 镜头低着头看（play.TILT）；没往上飘的，身子中间离脚底几米。TILTED 填假是当镜头是平的
    BADGE = 960 / 7.4 * 1.1         # 血条上的圆标离镜头一米时有多大。真的是 play.BADGE（120），量远近的测试换成它

    def __init__(self, *mobs, blow=100., yaw=0., names=("嘟噜",), misread=lambda t, text: text, lockable=True, jumps=False, elite=None, bite=4.,
                 hides=lambda t: False, level=9, tall=None, badges=None, nods=lambda t: (0., 1.), dark=.5, wakes=0., flies=None, strays=lambda mob, t: None, **more):
        """mobs：((右, 前) 几米, 叫什么)。blow 是一下掉多少血；jumps：打倒以后锁定自己跳到下一只身上。level 是名牌上写的几级。
        elite：(第几秒, (右, 前))，巡逻的精英怪那时候自己冲上来，贴着人打，一秒掉 bite 成血；hides：它的血条这一刻认不出来。
        tall：哪种的名牌比身子高几米，没写的七成半米；badges：哪种的血条上是什么圆标；nods：个子高的名牌挂在头上，头这一刻往旁边伸出去几米、有平常的几成高（低头喝水）。
        flies：第几只这一刻飘在比平地上的高几米的地方，过了 TOP_M 刀就够不着；strays：第几只这一刻在哪，空的是没动。"""
        self.hides, self.level, self.tall, self.badges, self.nods = hides, level, tall or {}, badges or {}, nods
        self.flies, self.strays, self.dashed = flies or {}, strays, -math.inf
        self.dark, self.wakes = dark, wakes                         # 锁定自己换一只的时候星灭多久；旁边那只被惊动以后过多久才冒出血条
        self.mobs = [SimpleNamespace(at=at, name=name, hp=100., bar=False, shown=-math.inf, kind="小怪", rare=False, stirred=math.inf) for at, name in mobs]        # rare：头上写着 SPECIAL
        self.elite, self.bite, self.blood = None, bite, 100.
        if elite:
            self.elite = SimpleNamespace(at=elite[1], name="野猪", hp=100., bar=True, shown=elite[0], kind="精英", rare=False, stirred=math.inf)
            self.mobs.append(self.elite)
        self.blow, self.yaw, self.misread, self.lockable, self.jumps = blow, yaw, misread, lockable, jumps
        self.at, self.t, self.walking, self.lock, self.lit = (0., 0.), 0., None, None, math.inf
        self.ditch = math.inf                                       # 往前走到这么远就过不去了
        self.fallen, self.hits, self.wasted, self.swung = [], [], 0, -math.inf
        self.port = Desk(self.scene, **more)
        self.port.touched, turn = self.touch, self.port.turn
        self.port.turn = lambda degrees: (turn(degrees), setattr(self, "yaw", self.yaw + degrees * (self.lock is None or self.lock.hp <= 0)))[0]
        every = {"嘟噜", "菇噜噜", "加多利", "萤萤", "叶冠驼"}
        self.names = names and heads.Names(names, every)

    def advance(self, t):
        while self.t < t - 1e-9:
            step = min(.02, t - self.t)
            self.t += step
            self.wake()
            if self.elite and self.elite.shown <= self.t:           # 跑得比人快一点，贴到两米就咬
                far = math.dist(self.elite.at, self.at)
                if far > 2.:
                    self.elite.at = tuple(a + (b - a) * min(1., 6 * step / far) for a, b in zip(self.elite.at, self.at))
                else:
                    self.blood = max(1., self.blood - self.bite * step)
            if self.lock and self.lock.hp > 0:                      # 锁着：镜头自己转过去
                off = (self.side(self.lock) + 180) % 360 - 180
                self.yaw += max(-90 * step, min(90 * step, off - max(-DEAD, min(DEAD, off))))         # 真记录里一眼（0.12 秒）最多挪十度
            if self.walking is not None:
                a, pace = math.radians(self.yaw + self.walking), 14. if self.t - self.dashed < .3 else 6.2 if self.dashed > -math.inf else self.BACK_PACE if self.walking == 180 and self.lock else 4.4
                at = self.at[0] + pace * step * math.sin(a), self.at[1] + pace * step * math.cos(a)
                if at[1] < self.ditch and not any(mob.hp > 0 and mob.shown <= self.t and self.up(mob) < 1. and math.dist(mob.at, at) < 1.2 for mob in self.mobs):       # 身子挡着，穿不过去
                    self.at = at

    def wake(self):
        for k, mob in enumerate(self.mobs):
            mob.bar |= mob.stirred <= self.t
            mob.at = self.strays(k, self.t) or mob.at

    def up(self, mob):
        """它这一刻飘得比平地上的高几米。"""
        return self.flies.get(self.mobs.index(mob), lambda t: 0.)(self.t)

    def side(self, mob, back=0.):
        """它在人的哪边；back 填 4 是在镜头的哪边，镜头在人后面四米。"""
        a = math.radians(self.yaw)
        return math.degrees(math.atan2(mob.at[0] - self.at[0] + back * math.sin(a), mob.at[1] - self.at[1] + back * math.cos(a))) - self.yaw

    def seen(self, mob):
        """它在画面上哪里：(横, 身子中间, 名牌)，不在镜头里是 None。"""
        side = (self.side(mob, 4.) + 180) % 360 - 180
        far = math.dist(mob.at, self.at) + 4.
        body, top = 470 - 960 * self.up(mob) / far, 470 - 960 * (self.up(mob) + self.tall.get(mob.name, .75)) / far
        if self.TILTED:
            low = self.LOW_M if self.tall.get(mob.name, .75) < 1.9 else .4             # 个子高的都站在地上
            body, top = (540 - 921. * (.978 * up + .208 * far) / (.978 * far - .208 * up) for up in (low - 2.17 + self.up(mob) + more for more in (0., self.tall.get(mob.name, .75))))
        return (960 + 960 * math.tan(math.radians(side)), body, top - self.TEXT) if abs(side) < 42 and mob.shown <= self.t and body > 0 else None

    def scene(self, t):
        self.advance(t)
        foes, tags, star, rare = [], [], None, []
        for mob in self.mobs:
            if mob.hp <= 0 or (spot := self.seen(mob)) is None:
                continue
            x, body, top = spot
            far = math.dist(mob.at, self.at)
            aside, share = self.nods(t) if mob.name in self.tall else (0., 1.)           # 矮的头就在身子上面
            head, top = x + 960 * aside / (far + 4.), body + share * (top - body)
            if mob is self.elite and self.hides(t):
                continue
            rare += [head if not mob.bar else x] if mob.rare and far <= 10. else []
            if mob.bar:
                lit, y = mob is self.lock and t >= self.lit, top + 20         # 名牌换成血条，还在头顶上
                if y >= 50:
                    bar = foe(size=self.BADGE / (far + 4.), x=x, y=y, hp=mob.hp, kind=mob.kind, locked=lit and body - y <= 380, star=(x, body) if lit and body - y <= 380 else None)
                    foes.append(replace(bar, elements=Seen(self.badges[mob.name], .9)) if mob.name in self.badges and far <= self.BADGE_M else bar)
                star = (x, body) if lit and (y < 50 or body - y > 380) else star
            else:
                size = min(hud._TAG_SIZES, key=lambda one: abs(one - max(.85, self.PLATE / (far + 4.))))
                tags += [((head, top), self.misread(t, mob.name) if top > 114 or head < 1236 else "", size)] if far <= self.TAG_M and top >= 60 else []        # 右上角压着一排图标
                star = (x, body) if mob is self.lock and t >= self.lit else star
        foes.sort(key=lambda one: (not one.locked, one.box[0] - one.box[2]))            # 和真的读数一样：锁着的、长的排前面，认等级就认头一条
        return dict(foes=tuple(foes), tags=tuple(tags), star=star, rare=tuple(rare), in_battle=bool(foes), hp=(self.blood,) * 3, plate_level=self.level,
                    level=80 if foes and foes[0].kind == "精英" else None), True

    def touch(self, name, t, down):
        self.advance(t)
        if name in WAYS:
            self.walking = WAYS[name] if down else None
            self.dashed = -math.inf                     # 松开就不再快跑了
        elif name == "dodge" and down:
            self.dashed = t
        elif name == "target" and down:
            near = [mob for mob in self.mobs if mob.hp > 0 and mob.shown <= t and math.dist(mob.at, self.at) <= self.LOCK_M and self.seen(mob)]
            self.lock = None if self.lock and self.lock.hp > 0 else min(near, key=lambda mob: math.hypot(math.dist(mob.at, self.at), self.up(mob))) if near and self.lockable else None
            self.lit = t + .5
        elif name == "attack" and down:
            if t - self.swung < self.SWING_S:
                return
            self.swung = t
            near = [mob for mob in self.mobs if mob.hp > 0 and mob.shown <= t and math.dist(mob.at, self.at) <= self.HIT_M and self.up(mob) <= self.TOP_M and abs((self.side(mob) + 180) % 360 - 180) < 60]
            if not near:
                self.wasted += 1
                return
            mob = self.lock if self.lock in near else min(near, key=lambda mob: math.dist(mob.at, self.at))
            mob.hp, mob.bar = max(0., mob.hp - self.blow), True
            self.hits.append((t, mob))
            for other in self.mobs:
                if other is not mob and mob is not self.elite and math.dist(other.at, mob.at) <= 8:
                    other.stirred = min(other.stirred, t + self.wakes)
            self.wake()
            if mob.hp <= 0:
                self.fallen.append((round(t, 1), mob.name))
                alive = [other for other in self.mobs if other.hp > 0 and other.shown <= t and math.dist(other.at, self.at) <= self.LOCK_M]
                if mob is self.lock:
                    self.lock, self.lit = min(alive, key=lambda other: math.dist(other.at, self.at)) if self.jumps and alive else None, t + self.dark

    def play(self, *, run=True, watch=None, **more):
        self.one = play.Play(self.port, seed=1, lookout=watch or Watch(), reader=Eyes(), names=self.names, **{"tall": self.tall, **more})
        return (self.one.run() if run else self.one), self.port


class Walled(Meadow):
    """人和它们中间横着一堵墙（正前方 3 到 4 米，左右各 5 米）；两个走路键一起按是斜着走。"""

    def __init__(self, *mobs, **more):
        super().__init__(*mobs, **more)
        self.ways, self.nudged = set(), 0

    def touch(self, name, t, down):
        super().touch(name, t, down)
        if name in WAYS:
            (self.ways.add if down else self.ways.discard)(name)
            east, north = (sum(turn(math.radians(WAYS[way])) for way in self.ways) for turn in (math.sin, math.cos))
            self.walking = math.degrees(math.atan2(east, north)) if self.ways else None

    def advance(self, t):
        while self.t < t - 1e-9:
            was = self.at
            super().advance(min(t, self.t + .02))
            if self.inside(self.at):
                self.at, self.nudged = was, self.nudged + 1

    @staticmethod
    def inside(at):
        return abs(at[0]) < 5. and 3. < at[1] < 4.

    def path(self, way, metres):
        """照网格走：直着碰得到墙的，先去近的那个墙角。"""
        a = math.radians(self.yaw + way)
        goal = self.at[0] + metres * math.sin(a), self.at[1] + metres * math.cos(a)
        crosses = self.at[1] < 4. and any(self.inside(tuple(p + (q - p) * k / 40 for p, q in zip(self.at, goal))) for k in range(41))
        spot = (math.copysign(5.6, self.at[0] or 1.), 3.6 if self.at[1] < 3. else 4.6) if crosses else goal
        turn = math.degrees(math.atan2(spot[0] - self.at[0], spot[1] - self.at[1])) - self.yaw
        leg = math.dist(self.at, spot)
        return (turn + 180) % 360 - 180, leg, leg + math.dist(spot, goal) * crosses, 0.


class MeshTests(unittest.TestCase):
    """打着的时候走路照碰撞网格绕（Play 的 path）。主人 12-29：「时刻让软件知道大世界的碰撞网格，我看到老是被卡住」。"""

    def test_goes_round_what_stands_between(self):
        shoved = {}
        for knows in (True, False):
            field = Walled(((0., 11.), "嘟噜"))
            end, port = field.play(minutes=.4, count=1, clear=lambda way, metres: True, path=field.path if knows else None)
            shoved[knows] = field.nudged
            if knows:
                self.assertEqual(1, len(field.fallen), end)
        self.assertLess(shoved[True], .2 * shoved[False], "不顶着墙走")

    def test_jumps_first_when_it_leans_on_something(self):
        """按着往前走、位置一秒半没变：先跳一下再说。网格算上得去的一米高的坎，不跳就一直顶在底下（20261229_213239 第 2 场，顶了一分钟）。"""
        field = Walled()
        one, port = field.play(run=False, clear=lambda way, metres: True, path=field.path, scouted=True, pet=True, spot=lambda: (0., 0.))
        port.shot(-math.inf, 1.)
        self.assertEqual("space", play.key_for("jump"))
        t = port.now()
        for k in range(6):
            one._go("forward")
            one._snagged(t + .4 * k, ())
            if one.fingers.next:
                break
        self.assertEqual("jump", one.fingers.next[1].action)
        self.assertLess(one.fingers.next[1].hold_s, .2, "按久了是召坐骑")

    def test_asks_the_lock_on_every_side_when_short(self):
        """只数没够、转完一圈一块名牌也没有：每一面都按一下锁定找远处的。够数了、来路没看清的，照旧只按一下。"""
        for scouted, count, asks in ((True, 1, play.FACES), (False, 1, 1)):
            field = Walled()
            _, port = field.play(minutes=.6, count=count, exact=True, alone=True, clear=lambda way, metres: True, scouted=scouted, pet=True)
            with self.subTest(scouted=scouted):
                self.assertEqual(asks, len(port.pressed("target")))

    def test_does_not_walk_where_the_mesh_says_it_cannot_go(self):
        """刷新点隔着崖、网格说走不到的：一步都不往那边走，先离开、等下骑着回来补；人就在它们跟前的，原地找。主人 12-29：「不用顶三回就走啊，不是能地形碰撞网格吗」。"""
        for far, back, why in ((20., True, "stuck"), (4., True, None), (20., False, None)):          # back：追出去打过、正往回走的
            field = Walled()
            goal = lambda far=far: (far, 0., 0., True)
            one, port = field.play(run=False, count=1, exact=True, alone=True, clear=lambda way, metres: True, path=field.path, scouted=True, pet=True, goals=[goal])
            port.shot(-math.inf, 1.)
            one.heading, one.returned = True, back
            with self.subTest(far=far, back=back):
                one._toward(port.now(), True)
                self.assertEqual(why, one.end and one.end.why)
                self.assertEqual((set(), False), (field.ways, one.heading))

    def test_one_that_cannot_be_reached_is_left_to_the_pet(self):
        """走不到跟前的，锁定它让自己的奇波去打；打不着就先不管它，接着打别的。以前整处就不打了，剩下的也不要了（20261229_165959 第 5 场）。"""
        ends = {}
        for scouted in (True, False):
            field = Walled(((0., 12.), "嘟噜"), ((-3., -9.), "嘟噜"))
            field.inside = lambda at: at[1] > 3.
            field.mobs[0].bar = True
            end, port = field.play(minutes=1., count=2, clear=lambda way, metres: True, path=lambda way, metres: (None, 0., 0., 8.) if field.at[1] > 2. and abs((field.yaw + way + 180) % 360 - 180) < 60 else (way, metres, metres, 0.),
                                   scouted=scouted, pet=scouted)
            ends[scouted] = end.why, len(field.fallen)
        self.assertNotEqual("stuck", ends[True][0])
        self.assertEqual(1, ends[True][1], "够得着的那只打了")

    def test_never_leans_on_a_rock_for_long(self):
        """锁着石头后面一只、名牌看不到：以前隔着石头顶了三十多秒。位置老不变就换个办法，先放下它，去打别的（20261229_175359 第 1 场）。"""
        field, at = Walled(((0., 14.), "花")), [(0., 0.)]
        one, port = field.play(run=False, scouted=True, spot=lambda: at[0], clear=lambda way, metres: way > 0.)
        port.shot(-math.inf, 1.)
        t, seen = port.now(), []
        for k in range(45):                 # 头一秒真的在走，后面一直顶着
            one._go("forward")
            at[0] = 0., min(k, 10) * .44
            seen.append(one._snagged(t + .1 * k, ()))
            port.shot(port.now(), .1)
        first = seen.index(True)
        self.assertTrue(32 <= first <= 37, f"先跳一下，{first}")
        self.assertEqual("right", one.bide[1], "左边过不去，往右让")
        one.spot = lambda: None
        self.assertFalse(one._snagged(t + 9., ()), "认不出自己在哪的不算")

    def fight_beside_a_flower(self, tall=12., pet=True):
        field = Meadow(((-1., 6.), "花"), ((5., 9.), "嘟噜"), tall={"花": tall}, badges={"花": (3,), "嘟噜": (2, 8)}, blow=25.)
        field.names = heads.Names({"嘟噜"}, {"嘟噜"}, anyone=True)
        end, port = field.play(minutes=.7, count=1, exact=True, alone=True, tall={}, clear=lambda way, metres: True, scouted=True, pet=pet, badges=[(2, 8)])
        return [name for _, name in field.fallen], end.kills

    def test_a_lock_that_landed_on_another_one_is_taken_back(self):
        """想锁蝴蝶，游戏锁到了旁边看不见名牌的：换回来。以前跟着走开，蝴蝶漏了（20261229_171455 第 11 处）。"""
        fallen, _ = self.fight_beside_a_flower(pet=False)
        self.assertEqual("嘟噜", fallen[0])
        with patch.object(play, "AMISSES", 0):
            self.assertEqual("花", self.fight_beside_a_flower(pet=False)[0][0], "不换回来就先跟着花去了")

    def test_an_outsider_does_not_fill_the_count(self):
        """圆标一直对不上单子的，打倒了不算这一群的只数。"""
        with patch.object(play, "AMISSES", 0):
            fallen, kills = self.fight_beside_a_flower(.75)
            with patch.object(play, "COUNT_KIN", False):
                before, more = self.fight_beside_a_flower(.75)
        self.assertEqual({"花", "嘟噜"}, set(fallen))
        self.assertEqual((1, 2), (kills, more))

    def test_slanting_keys_are_let_go(self):
        field = Walled(((0., 11.), "嘟噜"))
        one, port = field.play(run=False)
        port.shot(-math.inf, 1.)
        one._go("forward", "left")
        self.assertEqual({"forward", "left"}, field.ways)
        one._go("forward")
        self.assertEqual({"forward"}, field.ways)
        one._go("forward", "right")
        self.assertEqual({"forward", "right"}, field.ways)
        one._go(None)
        self.assertEqual(set(), field.ways)


class Herd(Meadow):
    """一群叶冠驼，照 2026-12-31 两回实机：名牌挂得高出身子四米，走到跟前血条、名牌都在画面上边外面，只剩一颗星；偶尔低一下头，血条露出来一会儿。
    招惹过的会追着人走、隔几秒咬一口；没带奇波的，打起来技能栏少一格，都倒了一秒多才回来（bars）。来的路上小地图一路看清了，人没带奇波。"""
    BACK_PACE = 2.2                 # 12-27 到 12-31 的记录里，锁着往后退的 48 回，中位一秒两米；六回里有一回几乎没动（背后有东西挡着）

    def __init__(self, *spots, kind="叶冠驼", bars=True, low=.6, blow=37., tall=4.01, **more):
        super().__init__(*((at, kind) for at in spots), blow=blow, tall={kind: tall}, badges={kind: (3,)}, jumps=True, nods=lambda t: (0., low if t % 5 < 1.2 else 1.), **more)
        self.bars, self.calm_at, self.bled, self.bitten = bars, -math.inf, [], -math.inf
        every = {"叶冠驼", "小浮蝶", "小夜蝠", "嘟噜"}
        self.names = heads.Names(every, every, anyone=True, first={kind})

    def biting(self):
        return [mob for mob in self.mobs if mob.hp > 0 and mob.bar]

    def seen(self, mob):
        if self.tall.get(mob.name, 0.) < play.TALL:
            return super().seen(mob)
        side, far = (self.side(mob, 4.) + 180) % 360 - 180, math.dist(mob.at, self.at) + 4.         # 真记录：锁着它，星总在画面当中，名牌照远近往上挪
        return (960 + 960 * math.tan(math.radians(side)), 500., 500. - 921. * self.tall[mob.name] / far - self.TEXT) if abs(side) < 42 and mob.shown <= self.t else None

    def advance(self, t):
        was = self.t
        super().advance(t)
        for mob in self.biting():
            if (far := math.dist(mob.at, self.at)) > 4.:
                mob.at = tuple(a + (b - a) * min(1., 2.5 * (t - was) / far) for a, b in zip(mob.at, self.at))
        if self.biting() and int(t / 3.) != int(was / 3.):
            self.blood, self.bitten = max(1., self.blood - 4.6), t
        self.calm_at = t if self.biting() else self.calm_at

    def scene(self, t):
        row, ui = super().scene(t)
        self.bled = [one for one in self.bled if t - one[0] <= 3.] + [(t, self.blood)]
        return dict(row, hurt=max(blood for _, blood in self.bled) - self.blood >= 4., engaged=self.t - self.calm_at < 1.2 if self.bars else None, bitten=self.bitten), ui

    def beat(self, **more):
        home = lambda: (math.dist((0., 8.), self.at), (math.degrees(math.atan2(-self.at[0], 8. - self.at[1])) - self.yaw + 180) % 360 - 180)
        return self.play(**{**dict(minutes=1.5, scouted=True, exact=True, count=1, alone=True, clear=lambda way, metres: True, path=lambda way, metres: (way, metres, metres, 0.),
                                   spot=lambda: self.at, homes=(home,), mine=1, goals=(home,), gaze=lambda frame: self.yaw % 360, badges=[(3,)]), **more})


class StillOnUsTests(unittest.TestCase):
    """打完以前：有凭据说还有一只在打我们的，不能算完（Play._on_us）。"""
    HERDS = (dict(spots=((0., 7.), (3., 10.), (-4., 9.)), blow=25.), dict(spots=((0., 8.), (-6., 3.)), blow=15.), dict(spots=((1., 9.), (5., 12.), (2., 14.)), blow=60.),
             dict(spots=((0., 6.), (2., 9.), (-3., 12.), (6., 7.)), blow=15.))

    def test_nobody_still_biting_is_left_behind(self):
        """20261231_022308、20261231_023439：资料说这一处一只，倒了一只就收场，旁边那只一直在喷人。没带奇波的看技能栏，带着的（一直五格）看掉没掉血、伤着没倒的。"""
        left = Counter()
        for on in (True, False):
            for bars in (True, False):
                for herd in self.HERDS:
                    field = Herd(*herd["spots"], blow=herd["blow"], bars=bars)
                    with patch.object(play, "ON_US", on):
                        end, port = field.beat()
                    left[on] += len(field.biting())
                    if on:
                        with self.subTest(bars=bars, herd=herd):
                            self.assertEqual(([], "won"), (field.biting(), end.why))
        self.assertEqual(0, left[True])
        self.assertGreater(left[False], 3, "以前就这么漏的")

    def test_what_says_somebody_is_still_on_us(self):
        one, port = Herd((0., 7.)).beat(run=False)
        port.shot(-math.inf, 1.)
        t, eyes = 200., one.reader
        one.struck_at, one.fell_at = 190., 195.
        for engaged, bit, owing, says in ((True, -math.inf, -math.inf, True), (None, -math.inf, -math.inf, False), (None, 199., -math.inf, True), (None, 195.2, -math.inf, False),
                                          (None, -math.inf, 198., True), (None, 190., 180., False), (False, 199., 198., False)):
            eyes.engaged, eyes.bitten_at, one.tally.owing, one.vex_at = engaged, bit, owing, None
            with self.subTest(engaged=engaged, bit=bit, owing=owing):
                self.assertEqual(says, bool(one._on_us(t)))
        eyes.engaged, eyes.bitten_at, one.tally.owing = True, -math.inf, -math.inf
        self.assertEqual("", one._on_us(one.fell_at + .5), "刚倒下，技能栏还没变回来")
        self.assertTrue(one._on_us(t))
        self.assertEqual("", one._on_us(t + play.VEXED + 1.), "找了这么久都没有，算了")
        for name, value in (("lofty", 1), ("flown", True), ("beyond", 1), ("forsaken", [1]), ("company_at", 1e9), ("peace", True), ("roused", True)):
            was, one.vex_at = getattr(one, name), None
            setattr(one, name, value)
            self.assertEqual("", one._on_us(t), name)
            setattr(one, name, was)

    def test_gives_up_when_it_never_finds_it(self):
        """技能栏一直说在打、可怎么都找不到：退开再找一圈就走，不能一直转，也不说都打完了。该有的只数打够了，照样算做成了。"""
        field = Herd((0., 7.), blow=100.)
        scene = field.port.scene
        field.port.scene = lambda t: (dict(scene(t)[0], engaged=True), True)
        end, port = field.beat()
        self.assertEqual(("won", 1), (end.why, end.kills))
        self.assertIn("还有一只在打我们", end.text)
        self.assertLess(port.t - port.start - field.fallen[0][0], play.VEXED + 5.)

    def test_no_time_is_lost_when_nobody_is_left(self):
        """都倒了的照旧走：一条凭据都没有，和以前一样快。"""
        for kind, tall in (("小浮蝶", .6), ("小夜蝠", 1.), ("叶冠驼", 4.01)):
            took = {}
            for on in (True, False):
                field = Herd((0., 7.), kind=kind, tall=tall, blow=100.)
                with patch.object(play, "ON_US", on):
                    end, port = field.beat()
                self.assertEqual(("won", 1), (end.why, end.kills))
                took[on] = port.t - port.start
            self.assertLess(took[True], took[False] + .3, kind)

    def test_one_that_may_be_special_is_seen_first(self):
        """锁定自己跳到一只看不到名牌的身上：先退一步半。站着没动的（刚冒出来的特殊的）名牌就露出来了，不能照「它在打我们」挥下去。"""
        for spots in (((0., 7.), (1.5, 9.)), ((0., 7.), (-2., 8.)), ((0., 6.), (3., 7.), (0., 9.5))):
            field = Herd(*spots, wakes=math.inf)
            special = field.mobs[1]
            special.rare = True
            end, port = field.beat(watch=quiet(), minutes=.6)
            with self.subTest(spots=spots):
                self.assertNotIn(special, [mob for _, mob in field.hits])

    def test_a_wall_behind_proves_nothing(self):
        """背后是墙、是树，按着往后退、人没动：名牌没露出来，说明不了它在追我们。实机上锁着往后退的 48 回里有七八回几乎没动。"""
        hits = 0
        for spots, at in ((((-2.65, 9.35), (1.89, 9.14)), (-3.05, 6.54)), (((0., 7.), (2., 9.)), (-1.5, 6.))):
            for shown in (5., 6., 6.88, 8., 10.):
                field = Herd(*spots, blow=25.)
                field.mobs.append(SimpleNamespace(at=at, name="叶冠驼", hp=100., bar=False, shown=shown, kind="小怪", rare=True, stirred=math.inf))
                special, touch = field.mobs[-1], field.port.touched
                field.wake = lambda f=field, s=special: [setattr(mob, "bar", mob.bar or mob.stirred <= f.t) for mob in f.mobs if mob is not s]
                field.port.touched = lambda name, t, down, touch=touch: None if name == "back" else touch(name, t, down)
                field.beat(watch=quiet(), minutes=.6)
                hits += special in [mob for _, mob in field.hits]
        self.assertEqual(0, hits)

    def test_a_bite_before_the_last_blow_is_no_sign(self):
        """带着奇波的看不出技能栏：最后那只临死前咬的那一口，「在掉血」要过三秒才消，不能当成还有一只，白找七秒。"""
        for spots, blow in ((((4.74, 9.97), (-3.55, 13.94)), 37.), (((6.83, 6.77),), 37.)):
            took = {}
            for on in (True, False):
                field = Herd(*spots, blow=blow, bars=False)
                with patch.object(play, "ON_US", on):
                    end, port = field.beat()
                self.assertEqual(([], "won"), (field.biting(), end.why))
                took[on] = port.t - port.start - field.fallen[-1][0]
            with self.subTest(spots=spots):
                self.assertLess(took[True], took[False] + 1.)

    def test_one_out_of_reach_is_not_waited_for(self):
        """飞在头顶上够不着的、隔着沟过不去的，一直在打我们，技能栏也一直说在打：量出来过太高、走不到放下过的，不为它来回找（主人：够不着的不耗着）。"""
        for name, more in (("飞着的", dict(flies={0: lambda t: 4.})), ("沟那边的", {})):
            took = {}
            for on in (True, False):
                spots = ((-4., 9.), (-3.5, 12.)) if name == "飞着的" else ((.97, 12.22),)
                field = Herd(*spots, kind="小浮蝶", tall=.6, blow=60., **more)
                if not more:
                    field.ditch = 16.
                    field.mobs.append(SimpleNamespace(at=(-3.45, 24.), name="小浮蝶", hp=100., bar=True, shown=-math.inf, kind="小怪", rare=False, stirred=-math.inf))
                    field.strays = lambda k, t: (-3.45, 24.) if k == 1 else None
                with patch.object(play, "ON_US", on):
                    end, port = field.beat()
                took[on] = port.t - port.start - field.fallen[-1][0]
            with self.subTest(name=name):
                self.assertLess(took[True], took[False] + 3.)


class GazeTests(unittest.TestCase):
    """小地图上量得出镜头朝哪边（Play 的 gaze）：推了镜头、游戏没理的，马上知道。"""

    @staticmethod
    def post(field, home):
        return lambda: (math.dist(home, field.at), (math.degrees(math.atan2(home[0] - field.at[0], home[1] - field.at[1])) - field.yaw + 180) % 360 - 180)

    @staticmethod
    def deaf(field, seconds):
        """刚下坐骑这么久以内，推镜头不理。"""
        turn, begun = field.port.turn, field.port.now()

        def push(degrees):
            yaw = field.yaw
            turn(degrees)
            field.yaw = yaw if field.port.now() - begun < seconds else field.yaw
        field.port.turn = push

    def test_a_turn_the_game_ignored_is_made_again(self):
        """12-29 实机：下坐骑后头一下转镜头，十场里七场白转，人先朝反了走一秒，再走回来。"""
        took = {}
        for gazes in (False, True):
            field, home, far = Meadow(((0, -12), "嘟噜"), ((2, -13), "嘟噜")), (0., -12.), []
            self.deaf(field, 1.)
            field.strays = lambda k, t, field=field: far.append(math.dist(home, field.at)) if k == 0 else None
            end, port = field.play(minutes=1., count=2, goals=(self.post(field, home),), gaze=(lambda frame: field.yaw % 360) if gazes else None)
            self.assertEqual(("won", 2), (end.why, end.kills), gazes)
            took[gazes] = field.fallen[0][0]
            if gazes:
                self.assertLess(max(far), 12.8, "没转过去以前不迈步")
        self.assertLess(took[True], took[False] - .5, took)

    def test_a_half_turn_is_finished(self):
        """12-29 实机第 2 场：叫镜头转七十二度，有两下只转了三十来度，照转了几下算，当成一圈看完就走了，身后那只露着名牌没人管。现在照量出来的方向算，没转够的补转。"""
        for skew, why in ((math.inf, "none"), (play.SKEW_DEG, "won")):
            field = Meadow(((9 * math.sin(math.radians(290)), 9 * math.cos(math.radians(290))), "嘟噜"), lockable=False)
            turn, many = field.port.turn, []

            def push(degrees):
                many.append(degrees)
                turn(degrees * .36 if len(many) in (2, 3, 4) else degrees)
            field.port.turn = push
            with self.subTest(skew=skew), patch.object(play, "SKEW_DEG", skew):
                end, port = field.play(minutes=1., count=1, scouted=True, exact=True, gaze=lambda frame: field.yaw % 360)
                self.assertEqual(why, end.why)

    def test_a_side_it_never_turned_to_was_not_looked_at(self):
        """12-29 实机第 4 场：打倒一只，锁定自己换到头顶上那只，画面里没有星；镜头推不动，五面一面都没转成，却当成转完了，漏一只。现在退几步看清是谁，接着打。"""
        field = Meadow(((0, 5), "嘟噜"), ((.5, 6.5), "嘟噜"), jumps=True)
        field.names = heads.Names({"嘟噜"}, {"嘟噜", "菇噜噜"}, anyone=True)
        high, seen, out = field.mobs[1], field.seen, []

        def spot(mob):                          # 贴着它就在头顶上，看不到；退开看到过一回，它也就飞下来了
            if mob is high and field.fallen and not out and math.dist(field.at, high.at) < 5.5:
                return None
            out.extend([1] * (mob is high and bool(field.fallen)))
            return seen(mob)
        field.seen = spot
        end, port = field.play(minutes=1., count=2, scouted=True, gaze=lambda frame: field.yaw % 360)
        self.assertEqual(("won", 2), (end.why, end.kills))
        self.assertLess(port.t - port.start, 20.)

    def test_the_camera_led_by_the_lock_is_followed(self):
        """锁着的时候镜头自己转，转了多少照量出来的记。"""
        field = Meadow(((9, 9), "嘟噜"))
        end, port = field.play(minutes=1., count=1, gaze=lambda frame: (field.yaw + 200.) % 360)
        self.assertEqual("won", end.why)
        self.assertLess(abs((field.one.north + field.one.heads.pan - field.yaw - 200. + 180.) % 360 - 180.), play.OFF_DEG + 1.)
        self.assertLess(abs((field.one.gazing() or 0.) - (field.yaw + 200.) % 360), play.OFF_DEG + 1.) if field.one.gazing() is not None else None

    def test_one_odd_reading_is_not_believed(self):
        """量错一眼（差得老远）的不信，连着两眼一样才信。"""
        one, port = Meadow(((0, 9), "嘟噜")).play(run=False, gaze=lambda frame: frame)
        look = lambda t, yaw: one._bearings(SimpleNamespace(t=t, frame=yaw))
        look(100., 30.), look(100.2, 31.)
        self.assertEqual(0., one.heads.pan)
        look(100.4, 150.)
        self.assertEqual((0., 100.4), (one.heads.pan, one.doubt))
        look(100.6, 30.)
        self.assertEqual(0., one.heads.pan)
        look(100.8, 150.), look(101., 151.)
        self.assertEqual(121., one.heads.pan)
        look(101.2, None)
        self.assertEqual(121., one.heads.pan)

    def test_the_pet_is_called_back_once_when_something_special_may_be_near(self):
        """自己的奇波在外面会自己接着打，特殊的那只会被它打死：像有特殊奇波，手一停就先把它收回来，只按一下。"""
        for pet, says, want in ((True, play.MAYBE, 1), (True, play.NONE, 0), (False, play.MAYBE, 0), (True, play.UNSURE, 0)):
            field = Meadow(((0, 6), "嘟噜"), blow=20.)
            end, port = field.play(watch=Watch(lambda t: says if 1.5 < t < 2. or 2.4 < t < 2.8 else play.NONE), minutes=.3, count=1, pet=pet)
            with self.subTest(pet=pet, says=says):
                self.assertEqual(want, len(port.pressed("pet")))
                self.assertEqual("won", end.why)

    def test_sends_the_pet_at_the_one_it_holds(self):
        """跟着的奇波要我们先挥一下才会动手，挥空也算：锁着的认清了，隔着老远、飞在头顶上都先挥；头顶上的再放奇波技。没带奇波、像有特殊奇波，都不挥。"""
        for pet, lit, says, want in ((True, True, play.NONE, True), (False, True, play.NONE, False), (True, True, play.MAYBE, False)):
            field = Meadow(((0, 8), "嘟噜"), flies={0: lambda t: 2.6 if len(field.port.pressed("attack")) < 2 else 0.})
            field.names, scene = heads.Names({"嘟噜"}, {"嘟噜", "菇噜噜"}, anyone=True), field.port.scene
            field.port.scene = lambda t, scene=scene: (dict(scene(t)[0], kibo=lit), True)
            end, port = field.play(watch=Watch(lambda t, says=says: says), minutes=.3, count=1, scouted=True, pet=pet)
            with self.subTest(pet=pet, lit=lit, says=says):
                self.assertEqual(want, bool(port.pressed("attack")))
                if want:
                    self.assertEqual(("won", 1), (end.why, end.kills))
                    self.assertLess(port.pressed("attack")[0][0], 3., "没走到跟前就先挥")

    def test_sends_the_pet_at_one_whose_plate_is_out_of_the_picture(self):
        """20261229_160449 第 16 场：三只都飞在坡上，锁着、星看得到，名牌一直在画面上边以外，站了十五秒没让自己的奇波动手。来的路上看清了没有特殊奇波的，照打；没看清的不打。"""
        for scouted, want in ((True, True), (False, False)):
            field = Meadow(((0, 9), "嘟噜"), flies={0: lambda t: 3.})
            field.TAG_M = 0.                        # 名牌一眼都看不到
            field.names = heads.Names({"嘟噜"}, {"嘟噜", "菇噜噜"}, anyone=True)
            end, port = field.play(minutes=.2, count=1, scouted=scouted, pet=True)
            with self.subTest(scouted=scouted):
                self.assertEqual(want, bool(port.pressed("attack")))
                if want:
                    self.assertLess(port.pressed("attack")[0][0], 4.)

    def test_keeps_the_pet_shooting_while_walking_up_to_a_wounded_one(self):
        """顶着血条、还隔着十来米的：一边走过去一边隔空挥，让自己的奇波接着打，不等走到跟前。没带奇波的一刀都不先挥。"""
        first = {}
        for pet in (True, False):
            field = Meadow(((0, 13), "嘟噜"), blow=50.)
            field.mobs[0].bar, field.mobs[0].hp, field.HIT_M, field.lock, field.lit = True, 60., 3., field.mobs[0], 0.
            field.names = heads.Names({"嘟噜"}, {"嘟噜", "菇噜噜"}, anyone=True)
            end, port = field.play(minutes=.5, count=1, scouted=True, pet=pet)
            self.assertEqual(("won", 1), (end.why, end.kills), pet)
            first[pet] = len([one for one in port.pressed("attack") if one[0] < field.hits[0][0]])
        self.assertGreater(first[True], first[False], first)

    def test_one_that_fell_next_door_does_not_count_as_its_own(self):
        """20261229_160449 第 9 场：这一群就一只，先打倒了隔壁群的两只，当成数够了就走，自己那只飞在旁边没打。隔壁的照打、不算数，记下来是哪一只的。"""
        for mine, kills, guests in ((1, 2, [1]), (0, 1, [])):
            field = Meadow(((0, 6), "嘟噜"), ((24, 2), "嘟噜"))
            homes = tuple(self.post(field, at) for at in ((24., 2.), (0., 6.)))          # 头一个是自己的，后一个是隔壁的
            end, port = field.play(minutes=1., count=1, exact=True, goals=homes[:1] if mine else homes[1:], homes=homes, mine=mine, gaze=lambda frame: field.yaw % 360)
            with self.subTest(mine=mine):
                self.assertEqual(("won", kills, guests), (end.why, end.kills, field.one.guests))

    def test_enough_and_the_one_it_holds_cannot_be_made_out(self):
        """12-29 实机第 7 场：一处一只，早打倒了；锁定自己跳到坡下一只身上，看得到星、看不到名牌，左右绕着看了二十三秒。只数够了就放开，转一圈没有就走。"""
        field = Meadow(((0, 5), "嘟噜"), ((1, 14), "嘟噜"), jumps=True)
        far, seen = field.mobs[1], field.seen
        field.TAG_M = 9.                        # 远处那只：星看得到，名牌一直看不到
        field.strays = lambda k, t: (field.at[0] + 1., field.at[1] + 13.) if k == 1 else None
        end, port = field.play(minutes=1., count=1, exact=True, gaze=lambda frame: field.yaw % 360)
        self.assertEqual(("won", 1), (end.why, end.kills))
        self.assertLess(port.t - port.start - field.fallen[0][0], 8.)

    def test_a_press_that_was_meant_to_let_go_but_took_hold(self):
        """以为锁着谁、按一下解开，其实谁都没锁着，那一下反倒锁上了单子外的：星一直亮着，以前就站着等到时间用完（模拟里 72 秒）。"""
        field = Meadow(((0, 6), "菇噜噜"))
        one, port = field.play(run=False, minutes=.3)
        field.lock, field.lit = field.mobs[0], port.now()
        one.freed_at, one.fingers.last["target"] = port.now(), port.now() + .03
        end = one.run()
        self.assertIsNone(field.lock)
        self.assertEqual([], field.hits)
        self.assertLess(port.t - port.start, 12.)


class RousedTests(unittest.TestCase):
    """捡东西被缠上：只打已经顶着血条的小怪（Play 的 roused）。"""

    def meadow(self, *mobs, **more):
        field = Meadow(*mobs, **more)
        every = {"嘟噜", "菇噜噜", "加多利", "萤萤", "叶冠驼"}
        field.names = heads.Names(every, every, anyone=True)
        return field

    def test_beats_the_one_that_bites_and_leaves_the_rest(self):
        field = self.meadow(((0., 5.), "嘟噜"), ((14., 9.), "加多利"), blow=40.)
        biter, other = field.mobs
        biter.bar = True
        end, port = field.play(roused=True, minutes=.5)
        self.assertEqual(("won", 1), (end.why, end.kills))
        self.assertEqual({id(biter)}, {id(mob) for _, mob in field.hits})
        self.assertEqual((100., False), (other.hp, other.bar))

    def test_never_an_elite(self):
        field = self.meadow(((14., 9.), "加多利"), elite=(0., (0., 6.)), bite=6.)
        end, port = field.play(roused=True, minutes=.2)
        self.assertEqual([], field.hits, "咬得再疼也不还手")

    def test_an_elite_when_fighting_back(self):
        """群落循环挨打还手（hunt_hands._guard_up 多给一个 grand）：贴着咬的精英当场打，看清楚了两秒就动手，不等血掉一成半；旁边没招惹过的照旧不去惹。头上写着 SPECIAL 的一刀不挥。"""
        for rare in (False, True):
            field = self.meadow(((14., 9.), "加多利"), elite=(0., (0., 6.)), bite=1., blow=20., **{"stop_at": 12.} if rare else {})
            field.elite.rare = rare
            end, port = field.play(roused=True, grand=True, minutes=.5)
            with self.subTest(rare=rare):
                self.assertEqual((0, "halted") if rare else (1, "won"), (end.kills, end.why))
                self.assertEqual(set() if rare else {id(field.elite)}, {id(mob) for _, mob in field.hits})
                self.assertEqual((100., False), (field.mobs[0].hp, field.mobs[0].bar))
                self.assertLess(rare or field.hits[0][0], 4.5)

    def test_far_too_strong_is_known_before_the_first_blow(self):
        """字认得慢：认清几级以前一刀不挥。守着大蛋巢的有八十多级（2026-12-22 实机）。"""
        field = self.meadow(((0., 5.), "嘟噜"), blow=40.)
        field.mobs[0].bar, real = True, field.port.scene
        field.port.scene = lambda t: ({**real(t)[0], "level": 82 if t > 3. else None}, True)
        end, port = field.play(roused=True, minutes=.5, level=60)
        self.assertEqual(("strong", []), (end.why, field.hits))

    def test_a_level_nobody_can_read_does_not_hold_it_up_for_ever(self):
        field = self.meadow(((0., 5.), "嘟噜"), blow=40.)
        field.mobs[0].bar = True
        end, _ = field.play(roused=True, minutes=.5, level=60)
        self.assertEqual(("won", 1), (end.why, end.kills))
        self.assertGreaterEqual(field.hits[0][0], play.RANKS)

    def test_nobody_biting_ends_it_soon(self):
        field = self.meadow(((3., 9.), "嘟噜"))
        end, port = field.play(roused=True, minutes=.5)
        self.assertEqual(("none", []), (end.why, field.hits))
        self.assertLess(port.t - port.start, 10.)

    def test_the_level_of_a_bystander_does_not_count(self):
        """旁边没招惹过的写着 80 级，咬人的那只不是：照打。"""
        field = self.meadow(((0., 5.), "嘟噜"), ((14., 9.), "加多利"), blow=40., level=80)
        field.mobs[0].bar = True
        end, _ = field.play(roused=True, minutes=.5, level=40)
        self.assertNotEqual("strong", end.why)
        self.assertTrue(field.hits)


class Team(Meadow):
    """三个人的队：far 是几号位隔几米都打得着、高低不限，没写的是近战。按数字键换人；sick 是换不上来的几号位。"""

    def __init__(self, *mobs, far=None, active=1, sick=(), **more):
        super().__init__(*mobs, **more)
        self.reaches, self.who, self.sick, self.shots = far or {}, active, sick, []

    def scene(self, t):
        row, ui = super().scene(t)
        return {**row, "active": self.who}, ui

    def touch(self, name, t, down):
        if name.startswith("swap") and down and int(name[-1]) not in self.sick:
            self.who = int(name[-1])
        if name == "attack" and down and self.lock and self.lock.hp > 0:
            self.shots.append((round(t, 1), self.who, math.hypot(math.dist(self.lock.at, self.at), self.up(self.lock))))
        kept = self.HIT_M, self.TOP_M
        self.HIT_M, self.TOP_M = (self.reaches[self.who], math.inf) if self.who in self.reaches else kept
        super().touch(name, t, down)
        self.HIT_M, self.TOP_M = kept


class RunAwayTests(unittest.TestCase):
    """跑开：什么才算真有谁追着打，跑多久，电脑卡的时候跑不跑得动。两位玩家 2026-12-24 说没打起来却提示脱离不了战斗、人站着不动。"""

    def run_off(self, scene, every=Desk.EVERY, wait=0.):
        port = Desk(scene)
        port.EVERY = every
        one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes())
        port.t += wait
        began = port.t
        return one.retreat(), one.pinned, port.t - began, port

    def test_stops_running_when_it_keeps_biting(self):
        """往后退着跑甩不掉它：20261231_040905 跑了 25 秒，满血掉到三成。外面说了挨几口就不跑的，到数就停；不说的照旧跑满。"""
        for bites, most in ((math.inf, 26.), (1, 5.), (3, 10.)):
            port = Desk(lambda t: (dict(foes=(foe(size=40.),), hurt=True, hp=(100 - 3 * int(t / 2.5), 100, 100)), True))
            one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes())
            one.bites, began = bites, port.t
            with self.subTest(bites=bites):
                self.assertFalse(one.retreat())
                self.assertLess(port.t - began, most)
                self.assertEqual("chased" if bites == math.inf else "bitten", one.pinned)

    @staticmethod
    def walked(port):
        """走路键一共按住了几秒。"""
        total, down = 0., {}
        for t, way, name in port.sent:
            if name in LEGS and way == "down":
                down[name] = t
            elif name in LEGS:
                total += t - down.pop(name)
        return total

    def test_not_seeing_the_screen_is_not_being_chased(self):
        """战斗界面认不出来（骑着、开着页面、背景太亮）：说不准，不能说有谁在追。隔了一阵没在看才叫它跑的，也要真的看满三秒，不能一眼就说跑不开。"""
        for wait in (0., 60.):
            gone, pinned, seconds, _ = self.run_off(lambda t: ({}, False), wait=wait)
            with self.subTest(wait=wait):
                self.assertEqual((False, "unsure"), (gone, pinned))
                self.assertTrue(2.9 < seconds < 4., seconds)

    def test_a_lamp_is_not_an_enemy(self):
        """一直有个像预警的亮点，一条血条都没有、一滴血没掉：是灯、是红花。跑几秒就算，不跑满。"""
        for blinks in (False, True):
            gone, pinned, seconds, _ = self.run_off(lambda t: (dict(alerts=() if blinks and t % 1 < .5 else (Alert("红", 0.),)), True))          # 灭的那半秒，读数还说在打
            with self.subTest(blinks=blinks):
                self.assertEqual((False, "unsure"), (gone, pinned))
                self.assertLess(seconds, 10.)

    def test_a_warning_now_and_then_is_someone_hitting(self):
        """隔两三秒亮一次预警，血条在镜头外面、每下都闪开了：是有谁在打，不是灯。安静下来的时候别放弃，照旧跑到甩开。刚亮起来的也不算一直亮着。"""
        for flashes in ((2., 4.5, 7.), (1., 4., 7.5, 10.), (2., 4.5, 7.8)):
            red = lambda t: (dict(alerts=(Alert("红", 0.),) if any(0. <= t - at < .5 for at in flashes) else (), in_battle=False), True)
            gone, _, seconds, _ = self.run_off(red)
            with self.subTest(flashes=flashes):
                self.assertTrue(gone)
                self.assertLess(seconds, flashes[-1] + 5.)

    def test_one_sign_alone_proves_nothing(self):
        """只有一条血条一直在近处，没掉血、没预警：可能是别人在打的那只。跑满了也不说有谁在追。"""
        gone, pinned, seconds, _ = self.run_off(still_shown(foes=(foe(size=20.),)))
        self.assertEqual((False, "unsure"), (gone, pinned))
        self.assertGreater(seconds, 24.)

    def test_really_chased(self):
        """血条跟着，还一直掉血、一直有预警，或者是首领：真有谁在追，不许说成没有。它一阵一阵看不到的也一样。"""
        bar, boss, red = (foe(size=20.),), (foe(size=60., kind="首领"),), (Alert("红", 0.),)
        for name, scene in (("掉血", still_shown(foes=bar, hurt=True)), ("预警", still_shown(foes=bar, alerts=red)), ("首领", still_shown(foes=boss)),
                            ("贴着脸", lambda t: (dict(foes=bar if t % 4 < 1 else (), hurt=t % 4 < 3, in_battle=t % 4 < 3), True))):
            with self.subTest(name):
                self.assertEqual((False, "chased"), self.run_off(scene)[:2])

    def test_a_slow_computer_still_runs(self):
        """一秒只有一两张画面：照样按着走。以前一张画面走零点一秒就松手，等于站着不动，真有谁在追也甩不掉。"""
        for every in (.055, .5, .9):
            _, pinned, seconds, port = self.run_off(still_shown(foes=(foe(size=20.),), hurt=True), every)
            with self.subTest(every=every):
                self.assertEqual("chased", pinned)
                self.assertGreater(self.walked(port) / seconds, .8)

    def test_no_picture_at_all_lets_go(self):
        """画面整个停住：一秒多就松手，不会一直瞎走。"""
        port = Desk(still_shown(foes=(foe(size=20.),)), dark_from=2.)
        one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes())
        self.assertFalse(one.retreat())
        self.assertEqual({}, port.held)
        self.assertLess(max(t for t, way, name in port.sent if way == "up"), 3.4)

    def test_two_looks_are_not_enough_to_say_it_is_gone(self):
        """两张画面隔了好几秒，两眼都没看到谁：还不能说甩开了，多看两眼。"""
        gone, _, seconds, _ = self.run_off(still_shown(in_battle=False), 2.)
        self.assertTrue(gone)
        self.assertGreater(seconds, 9.)


class ArmsTests(unittest.TestCase):
    """队里谁够得着远处：主人的队里三号位隔十来米打得着天上的，别的位都不行；飞着的时候会自己换人，每一场谁在场是随机的。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "hunt_reach.json"
        self.enterContext(patch.multiple(play, TILT=False, UPCLOSE=math.inf, HOVER=math.inf))           # 这一套关着（hunt_hands.RANGED），照当时量的老算法、老画面测；要打开得照新算法重新量一遍
        self.enterContext(patch.object(Meadow, "TILTED", False))

    def known(self, **more):
        arms = Arms()
        arms.hits, arms.missed = {3: [9., 9.]}, {1: 4, 2: 4}
        return arms

    def fight(self, *mobs, arms=None, watch=None, minutes=1., **more):
        field = Team(*mobs, **more)
        kinds = UnprovokedTests.KINDS
        field.names = heads.Names(kinds, kinds, anyone=True)
        end, port = field.play(minutes=minutes, count=len(mobs), clear=lambda way, metres: True, arms=arms, watch=watch)
        return field, end, port

    def test_two_hits_from_afar_prove_it(self):
        arms = Arms(self.path)
        for k in range(2):
            self.assertIsNone(arms.reach(3))
            arms.swung(3, 9.2 + k, 10. * k)
            arms.landed()
        self.assertEqual((10.2, 3, None), (arms.reach(3), arms.best((1, 2, 3)), arms.best((1, 2))))
        arms.swung(3, 30., 50.)
        arms.landed()
        self.assertEqual(12., arms.reach(3), "再远的不信")

    def test_a_bar_too_far_for_the_letters_is_not_shot(self):
        """头上的 SPECIAL 走到十米以内才有。顶着血条的，够得着也先走到九米以内：以前远处「没写」就当成看清了，隔着十来米一直打特殊的那只。"""
        for start in (10., 14., 18.):
            arms = self.known()
            arms.hits = {3: [11.5, 11.5]}
            field = Team(((0, start), "嘟噜"), ((1, start + 3.), "嘟噜"), far={3: 12.}, active=3, jumps=True)
            field.names, rare = heads.Names(UnprovokedTests.KINDS, UnprovokedTests.KINDS, anyone=True), field.mobs[1]
            field.BADGE, rare.rare, rare.shown, rare.bar = play.BADGE, True, .5, True
            end, port = field.play(minutes=.5, count=2, alone=True, clear=lambda way, far: True, arms=arms, watch=quiet())
            with self.subTest(start=start):
                self.assertEqual(("special", []), (end.why, [t for t, mob in field.hits if mob is rare]))

    def test_four_misses_in_a_row_say_no(self):
        arms = Arms()
        for k in range(4):
            self.assertIsNone(arms.reach(1))
            arms.swung(1, 7., float(k))
            arms.settle(k + 1.7)
        self.assertEqual((0., 2), (arms.reach(1), arms.untried((1, 2, 3))))
        arms.swung(2, 7., 10.)
        arms.swung(2, 7., 10.4)
        arms.landed()                       # 一下就倒了，后面跟着的那一下没有东西可打
        arms.settle(20.)
        self.assertEqual(0, arms.missed[2])
        arms.swung(2, 3., 30.)                  # 近处打中的不说明够得着远处
        arms.landed()
        self.assertIsNone(arms.reach(2))

    def test_proven_by_luck_is_taken_back(self):
        """中过两下、后来连着空八下：前面是碰巧，不能一整趟都让她站在远处白打。"""
        arms = self.known()
        for k in range(8):
            self.assertEqual(9., arms.reach(3))
            arms.swung(3, 7., float(k))
            arms.settle(k + 1.7)
        self.assertEqual((0., None, None), (arms.reach(3), arms.best((1, 2, 3)), arms.untried((1, 2, 3))))

    def test_the_last_trip_only_says_whom_to_try_first(self):
        """换过队，存着的就对不上了：只当先试谁。文件没有、坏了、写着别的，当没有。"""
        arms = Arms(self.path)
        for t in (0., 10.):
            arms.swung(3, 9., t)
            arms.landed()
        again = Arms(self.path)
        self.assertEqual((None, 3), (again.reach(3), again.untried((1, 2, 3))))
        for text in ("", "坏的", "[]", "{}", '{"slot": 9}', '{"slot": "3"}', "null"):
            self.path.write_text(text, encoding="utf-8")
            self.assertEqual(1, Arms(self.path).untried((1, 2, 3)), text)
        self.assertEqual(1, Arms(self.path.parent / "没有这个文件.json").untried((1, 2, 3)))

    def test_finds_out_who_can_reach_the_high_ones(self):
        """一直飞在五米高的：以前等上八秒、放过它，几处群落一圈里等于白去。换着试，试出三号位打得着，两只都打下来；下一处一落地就换成她，不用走到跟前。"""
        high = dict(flies={0: lambda t: 4., 1: lambda t: 4.}, far={3: 11.})
        mobs = ((0, 9), "嘟噜"), ((5, 11), "嘟噜")
        field, end, _ = self.fight(*mobs, **high)
        self.assertEqual(("high", 0), (end.why, len(field.fallen)))
        arms = Arms()
        field, end, port = self.fight(*mobs, arms=arms, **high)
        self.assertEqual(("won", 2), (end.why, len(field.fallen)), field.shots)
        self.assertEqual(3, arms.best((1, 2, 3)))
        first = port.t - port.start
        field, end, port = self.fight(((0, 16), "嘟噜"), ((5, 18), "嘟噜"), arms=arms, **high)
        self.assertEqual(("won", 2), (end.why, len(field.fallen)), field.shots)
        self.assertEqual({3}, {who for _, who, _ in field.shots})
        self.assertEqual(1, len(port.pressed("swap1", "swap2", "swap3")), "换一回就够，不来回换")
        self.assertGreater(field.shots[0][2], 5., "隔着远就动手")
        self.assertLess(port.t - port.start, first - 5.)

    def test_steps_back_to_see_who_it_is(self):
        """12-23 19:13 那趟第 2 处：锁到的就在头顶，名牌一直在画面外面，没看过不许打，干等八秒放过它。有够得着远处的，就多退几步看清了再打；全是近战的照旧。"""
        high = dict(flies={0: lambda t: 6.}, far={3: 14.})
        field, end, port = self.fight(((0, 9), "嘟噜"), arms=self.known(), **high)
        self.assertEqual(("won", 1), (end.why, len(field.fallen)), field.shots)
        arms = self.known()
        arms.hits, arms.missed = {}, {1: 4, 2: 4, 3: 4}
        backs = [sum(name == "back" for _, name in self.fight(((0, 9), "嘟噜"), arms=one, **high)[2].pressed("back")) for one in (None, arms)]
        self.assertEqual(*backs)

    def test_a_melee_team_is_exactly_as_before(self):
        """全是近战的：每个人试四下，这一趟再不试；试过以后，每一个键都和没有这一段的时候一样。"""
        mobs, low = (((0, 9), "嘟噜"), ((5, 11), "嘟噜")), {0: lambda t: 0. if t > 24. else 4., 1: lambda t: 0. if t > 24. else 4.}
        arms = Arms()
        field, end, port = self.fight(*mobs, arms=arms, flies=low, minutes=1.5)
        far = [who for _, who, metres in field.shots if metres > 5.]
        self.assertLessEqual(max(far.count(who) for who in (1, 2, 3)), 4)
        self.assertEqual([0.] * 3, [arms.reach(who) for who in (1, 2, 3)], field.shots)
        for flies in ({}, low, {0: lambda t: 4.}):
            sent = [self.fight(*mobs, arms=one, flies=flies)[2].sent for one in (None, arms)]
            self.assertEqual(*sent)

    def test_never_from_afar_next_to_a_doubtful_one(self):
        """旁边有名字可疑的、正像有特殊奇波的时候：不隔着远打，也不换人。"""
        high = {0: lambda t: 4.}
        field, end, port = self.fight(((0, 9), "嘟噜"), ((2, 10), "彩嘟噜"), arms=self.known(), flies=high, far={3: 11.}, watch=Watch(lambda t: play.MAYBE if t < 1. else play.NONE))
        self.assertEqual(([], []), (field.shots, port.pressed("swap3")), end)
        doubt = Watch(lambda t: play.MAYBE if t < 4. else play.NONE)
        field, end, port = self.fight(((0, 9), "嘟噜"), arms=self.known(), flies=high, far={3: 11.}, watch=doubt)
        self.assertGreater(min(t for t, _ in port.pressed("swap3")), 4.)
        self.assertEqual(("won", 1), (end.why, len(field.fallen)))

    def test_goes_on_with_whoever_is_there(self):
        """她倒下了、还没缓过来，换不上来：叫两回（头一下可能丢了），照旧用在场的打，不一直按。"""
        field, end, port = self.fight(((0, 12), "嘟噜"), ((3, 13), "嘟噜"), arms=self.known(), far={3: 11.}, sick=(3,))
        self.assertEqual(("won", 2), (end.why, len(field.fallen)))
        self.assertLessEqual(len(port.pressed("swap3")), 2)

    def test_a_bar_far_away_is_shot_from_where_she_stands(self):
        """挨了一下没倒，顶上血条了：她站着接着打，不走到跟前。隔着远三秒打不着的，才走近。"""
        for reach, close in ((11., False), (4., True)):
            field, end, port = self.fight(((0, 30), "嘟噜"), arms=self.known(), far={3: reach}, blow=25.)
            with self.subTest(reach=reach):
                self.assertEqual(("won", 1), (end.why, len(field.fallen)), field.shots)
                self.assertEqual(close, math.dist(field.at, (0, 30)) < 5.)


class Squad(Team):
    """照单子指定谁上场打。blood 是各号位的血；每个号位一刀掉多少血写在 blows；blank：换过人以后认不出谁在场；wrong：(从第几秒, 到第几秒, 把在场的错认成几号位)；taken：第几秒起在场的换成了几号位（游戏自己换的）；换人过 LATE 秒才看得到。
    dodges(打中过的时刻, 现在)：这一刻躲着、刀落空。murky：头上写着的 SPECIAL 有一半的画面认不出来，填的是第几种碰法。"""
    LATE = .3

    def __init__(self, *mobs, blood=(100, 100, 100), blows=None, taken=(math.inf, 1), blank=False, wrong=(), dodges=lambda hits, t: False, murky=None, **more):
        super().__init__(*mobs, **more)
        self.dodges, self.murky = dodges, murky and random.Random(murky)
        self.team, self.blows, self.taken, self.blank, self.wrong, self.seen_who, self.swaps = blood, blows or {}, taken, blank, wrong, [(-math.inf, self.who)], []

    def scene(self, t):
        if t >= self.taken[0]:
            self.who, self.taken = self.taken[1], (math.inf, 1)
            self.seen_who.append((t, self.who))
        row, ui = super().scene(t)
        seen = next(who for at, who in reversed(self.seen_who) if at <= t)
        row["rare"] = () if self.murky and self.murky.random() < .5 else row["rare"]
        return {**row, "active": None if self.blank and self.swaps else self.wrong[2] if self.wrong and self.wrong[0] <= t < self.wrong[1] else seen, "hp": self.team}, ui

    def touch(self, name, t, down):
        self.blow = self.blows.get(self.who, self.blow)
        kept, self.HIT_M = self.HIT_M, 0. if name == "attack" and self.dodges([at for at, _ in self.hits], t) else self.HIT_M
        super().touch(name, t, down)
        self.HIT_M = kept
        if name.startswith("swap") and down:
            self.swaps.append((round(t, 2), round(min(math.dist(mob.at, self.at) for mob in self.mobs), 1)))
            self.seen_who.append((t + self.LATE, self.who))


class WhoTests(unittest.TestCase):
    """单子上写了几号位上场打：开打以前先换成那一位，看到上来了才动手。"""
    PAIR = ((0, 14), "嘟噜"), ((3, 15), "嘟噜")

    def fight(self, *mobs, who=0, watch=None, minutes=.7, scouts=True, bit=.3, barred=(), rare=(), after=None, **more):
        """和群落循环一样：先只看不打，看到了才开打。barred：第几只已经顶着血条；rare：其中头上写着 SPECIAL 的；after：打倒头一只以后一刀掉多少血。"""
        field, self.told = Squad(*mobs or self.PAIR, **more), []
        field.BADGE = play.BADGE if barred else field.BADGE
        for k in barred:
            field.mobs[k].bar, field.mobs[k].shown, field.mobs[k].rare = True, .5, k in rare
        kinds = UnprovokedTests.KINDS
        field.names = heads.Names(kinds, kinds, anyone=True)
        team, policy = play.careful()
        one, port = field.play(run=False, team=team, policy=policy, minutes=minutes, count=len(field.mobs), clear=lambda way, metres: True, watch=watch, who=who,
                               tell=lambda key, text: self.told.append((key, text)))
        while scouts and not one.scout() and port.t - port.start < 20.:
            port.t += .03
        self.fought_from = port.t - port.start
        while (end := one.strike(bit)) is None and port.t - port.start < 60 * minutes:
            port.t += .03
            field.blow = after if after and field.fallen else field.blow
        one.release()
        return field, end, port

    def swaps(self, port):
        return port.pressed("swap1", "swap2", "swap3")

    def test_nobody_named_is_exactly_as_before(self):
        for active in (1, 2, 3):
            field, end, port = self.fight(active=active)
            with self.subTest(active=active):
                self.assertEqual(("won", [], []), (end.why, self.swaps(port), self.told))

    def test_the_named_one_comes_up_before_the_first_blow(self):
        for active in (1, 3):
            field, end, port = self.fight(who=2, active=active)
            with self.subTest(active=active):
                self.assertEqual(("won", 2, []), (end.why, len(field.fallen), self.told))
                self.assertEqual(["swap2"], [name for _, name in self.swaps(port)], "一处换一回")
                (at, _), = self.swaps(port)
                self.assertGreater(at, self.fought_from, "只看不打的时候不换：上场会甩一招")
                self.assertGreater(min(port.strikes()), at + field.LATE + .05, "画面上看到上来了才动手")
                self.assertGreater(field.swaps[0][1], field.HIT_M + 2., "还没走到跟前就换")
                self.assertEqual({2}, {who for _, who, _ in field.shots})
                held = next(t for t, way, name in port.sent if (way, name) == ("up", "swap2")) - at
                self.assertGreater(held, .04, "点得太短，游戏认不到")

    def test_however_short_the_bits_are(self):
        """一小段一小段地打，换人那一下也要按得下去、按得够久。"""
        for bit in (.06, .1, .14):
            field, end, port = self.fight(who=2, bit=bit)
            with self.subTest(bit=bit):
                (at, _), = self.swaps(port)
                self.assertLess(at, 3.)
                self.assertGreater(next(t for t, way, name in port.sent if (way, name) == ("up", "swap2")) - at, .04)

    def test_one_wrong_look_is_not_enough(self):
        """只有一眼说她在场，多半是看错了：照样要换。"""
        for at in (2.55, 2.65, 2.75, 2.85, 2.95):
            field, end, port = self.fight(((0, 3), "嘟噜"), who=2, sick=(2,), wrong=(at, at + .1, 2))
            with self.subTest(at=at):
                self.assertEqual(1, len(self.told), "没上来就说没上来")
                self.assertGreater(min(port.strikes()), 4.)

    def test_already_there_nothing_is_pressed(self):
        still, end, port = self.fight(who=2, active=2)
        plain, _, before = self.fight(active=2)
        self.assertEqual(("won", [], []), (end.why, self.swaps(port), self.told))
        self.assertEqual(before.sent, port.sent, "本来就是那一位的，和不指定一模一样")

    def test_down_or_nearly_so_somebody_else_fights(self):
        """倒下了的：不叫，说一声，用在场的打，这一场照样打完。以前队里倒下一个就整趟停下来等人。"""
        for blood, key, why in ((0, "down", "2 号位倒下了"), (20, "weak", "2 号位血太少，没换她上"), (35, "weak", "2 号位血太少，没换她上")):
            field, end, port = self.fight(who=2, blood=(100, blood, 100))
            with self.subTest(blood=blood):
                self.assertEqual(("won", 2, []), (end.why, len(field.fallen), self.swaps(port)))
                self.assertEqual([(key, f"谁上场打：{why}，这一处用现在在场的打。")], self.told, "一下都没按，不能说她上不来")

    def test_somebody_else_down_still_stops(self):
        field, end, port = self.fight(who=2, blood=(100, 100, 0))
        self.assertEqual("downs", end.why)

    def test_the_named_one_falling_in_the_fight_still_stops(self):
        field = Squad(*self.PAIR, active=2)
        one, port = field.play(run=False, team=play.careful()[0], policy=play.careful()[1], who=2)
        while one.struck_at is None and port.t - port.start < 30.:
            one.strike()
        self.assertIsNotNone(one.struck_at)
        field.team = (100, 0, 100)
        self.assertEqual("downs", (one.strike(1.), one.end)[1].why)

    def test_will_not_come_up(self):
        """叫两回没上来：说一声，用在场的打。"""
        field, end, port = self.fight(who=2, sick=(2,))
        self.assertEqual(("won", 2), (end.why, len(field.fallen)))
        self.assertEqual(2, len(self.swaps(port)))
        self.assertEqual([("absent", "谁上场打：2 号位上不来，这一处用现在在场的打。")], self.told)
        self.assertGreater(min(port.strikes()), self.swaps(port)[-1][0] + 1.)
        self.assertLess(min(port.strikes()), self.swaps(port)[0][0] + 5., "两回没上来就不等了，不用等满 CALL_S")

    def test_cannot_see_who_is_there(self):
        """换了以后谁在场一直认不出来：不能一直干等，也不来回按。"""
        field, end, port = self.fight(who=2, blank=True)
        self.assertEqual(("won", 1), (end.why, len(self.told)))
        self.assertLessEqual(len(self.swaps(port)), 2)

    def test_never_swaps_next_to_a_doubt(self):
        """有没有特殊奇波还没看清、旁边有名字可疑的：不换。"""
        doubt = lambda t: play.MAYBE if t < 4. else play.NONE
        field, end, port = self.fight(who=2, watch=Watch(doubt), scouts=False)
        self.assertGreater(self.swaps(port)[0][0], 4.)
        self.assertEqual(("won", {2}), (end.why, {who for _, who, _ in field.shots}))
        field, end, port = self.fight(((0, 9), "嘟噜"), ((2, 10), "彩嘟噜"), who=2)
        self.assertEqual([], self.swaps(port))
        self.assertEqual([], [mob for _, mob in field.hits if mob.name == "彩嘟噜"])

    def test_never_swaps_while_a_bar_is_too_far_for_the_letters(self):
        """顶着血条的，头上的 SPECIAL 走到十米以内才有，打起来以后小地图图标也不亮：十米外「没写」不算看清了，不换。以前选了 2 号位的，隔着十来米就按了换人。"""
        for far in (10.5, 11.5, 13.):
            for near in (((0, 8), "嘟噜"), ((0, far), "嘟噜")):
                for side in (-3., 3.):
                    field, end, port = self.fight(near, ((side, far), "嘟噜"), who=2, watch=quiet(), barred=(0, 1), rare=(1,))
                    with self.subTest(far=far, near=near[0][1], side=side):
                        self.assertEqual(("special", [], []), (end.why, self.swaps(port), field.hits))

    def test_looks_from_too_far_do_not_count(self):
        """那一行有一半机会认不出来：在远处看过的那些眼不算，走到九米以内要从头看满一阵才换。"""
        for near, far, side, murky in itertools.product(((0, 8), (0, 14)), (9.5, 10., 10.5), (-6, 2), (1, 2, 3)):
            field, end, port = self.fight((near, "嘟噜"), ((side, far), "嘟噜"), who=2, watch=quiet(), barred=(1,), rare=(1,), murky=murky)
            with self.subTest(near=near, far=far, side=side, murky=murky):
                self.assertEqual(("special", [], []), (end.why, self.swaps(port), field.hits))

    def test_plain_ones_with_bars_far_away_only_put_it_off(self):
        """远处顶着血条的都是普通的：走近了照样换，照样打完，不说她上不来。"""
        for far in (10.5, 13.):
            field, end, port = self.fight(((0, far), "嘟噜"), ((3, far), "嘟噜"), who=2, watch=quiet(), barred=(0, 1))
            with self.subTest(far=far):
                self.assertEqual(("won", ["swap2"], []), (end.why, [name for _, name in self.swaps(port)], self.told))
                self.assertGreater(min(port.strikes()), self.swaps(port)[0][0] + field.LATE)

    def test_a_special_one_showing_up_ends_it_without_a_swap(self):
        field, end, port = self.fight(who=2, watch=quiet(lambda t: t > 1.), scouts=False)
        self.assertEqual(("special", [], []), (end.why, self.swaps(port), port.strikes()))

    def test_not_changed_back_in_the_middle(self):
        """打起来以后游戏自己换了人：不来回换，接着打。"""
        field, end, port = self.fight(who=2, blow=9., taken=(6., 3), minutes=1.)
        self.assertEqual({2, 3}, {who for _, who, _ in field.shots})
        self.assertEqual(1, len(self.swaps(port)))
        self.assertEqual("won", end.why)

    def test_no_counter_before_the_named_one_is_up(self):
        """还没换上来就挨打：只闪，不反制，那也是在场的那位出手。"""
        for who, want in ((0, "counter"), (2, "dodge")):
            port = Desk(still_shown())
            port.scene = lambda t: (dict(foes=(foe(hp=100 - t),), alerts=(Alert("黄", 103.4),) if 3.2 <= t < 3.9 else ()), True)
            one = play.Play(port, minutes=.07, seed=1, lookout=Watch(), reader=Eyes(), who=who, team=play.careful()[0], policy=play.careful()[1])
            one.run()
            with self.subTest(who=who):
                self.assertEqual([want], [name for t, name in port.pressed("counter", "dodge") if t < 4.])

    def test_clicks_away_while_it_will_not_fall_yet(self):
        """主人 2026-12-25：「打的时候就是疯狂左键平a」。锁稳、看清了，隔 0.2 秒一下；每一下都松开过，不会按成重击。
        快倒的时候慢下来，每一下等看到上一刀以后的画面：提前点的那一下会记着，它一倒就挥到锁定刚跳过去的那只身上。"""
        field, end, port = self.fight(((0, 9), "嘟噜"), blow=4., minutes=.6)
        self.assertEqual("won", end.why, end)
        strikes = port.strikes()
        gaps = [b - a for a, b in zip(strikes, strikes[1:])]
        middle = sorted(gaps[len(gaps) // 4:len(gaps) // 2])
        self.assertTrue(.17 < middle[len(middle) // 2] < .3, gaps)
        self.assertGreater(min(gaps), .15)
        self.assertGreater(min(gaps[-3:]), .3, "快倒了")
        downs, ups = ([t for t, way, name in port.sent if (way, name) == (what, "attack")] for what in ("down", "up"))
        holds = [up - down for down, up in zip(downs, ups)]
        self.assertTrue(.04 < min(holds) and max(holds) < .2, holds)
        self.assertEqual({"attack"}, {name for _, name in port.pressed(*STRIKES)}, "只普攻")

    def test_clicking_away_stops_at_once(self):
        """连点的时候看着像有特殊奇波、锁定跑到了别处：这一眼就停。"""
        field, end, port = self.fight(((0, 9), "嘟噜"), blow=2., minutes=.3, watch=Watch(lambda t: play.NONE if t < 7. else play.MAYBE if t < 8. else play.FOUND))
        self.assertEqual("special", end.why)
        self.assertTrue([t for t in port.strikes() if 6.5 < t < 7.])
        self.assertLess(port.strikes()[-1], 7.15)
        port = Desk(lambda t: (dict(foes=(foe(hp=100 - 3 * t, locked=t < 7., star=(960, 520) if t < 7. else None),), star=None if t < 7.6 else (1400, 560)), True))
        team, policy = play.careful()
        one = play.Play(port, team, policy, minutes=.17, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(UnprovokedTests.KINDS, UnprovokedTests.KINDS, anyone=True))
        one.run()
        quick = [b - a for a, b in zip(port.strikes(), port.strikes()[1:]) if b < 7.]
        self.assertLess(sorted(quick)[len(quick) // 2], .3, quick)
        self.assertEqual([], [t for t in port.strikes() if t > 7.9], "星在一只没看过的身上")
        port = Desk(lambda t: (dict(foes=(foe(x=900, hp=100 - 3 * t, locked=True, star=(900, 520)), *((foe(x=1300),) if t >= 7. else ()))), True))
        play.Play(port, team, policy, minutes=.17, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(UnprovokedTests.KINDS, UnprovokedTests.KINDS, anyone=True)).run()
        self.assertTrue([t for t in port.strikes() if 6.7 < t < 7.1])
        self.assertEqual([], [t for t in port.strikes() if 7.25 < t < 7.7], "旁边冒出来一条没看过的血条：约好的那一刀也作废")
        self.assertTrue([t for t in port.strikes() if t > 8.5], "看够了接着打")

    def test_slow_is_said(self):
        """一直有血掉、可是照这样一只要打半分钟以上：说一声。打得快的、一滴血没掉的（多半没打着）不说。"""
        for blow, said in ((.6, ["slow"]), (1.2, ["slow"]), (12., []), (100., [])):
            field, end, port = self.fight(((0, 9), "嘟噜"), blow=blow, minutes=.6)
            with self.subTest(blow=blow):
                self.assertEqual(said, [key for key, _ in self.told][:1])
        field, end, port = self.fight(((0, 9), "嘟噜"), blow=0., minutes=.6)
        self.assertEqual(("miss", []), (end.why, self.told))

    def test_hard_to_hit_is_not_slow(self):
        """每一下都疼、只是老打不中（躲开了、让树挡着、飞起来了）：不怪伤害低，不叫人换。"""
        for blow, holds in ((15., lambda hits, t: len(hits) >= 2), (10., lambda hits, t: len(hits) >= 3),
                            *((12., lambda hits, t, gap=gap: bool(hits) and t - hits[-1] < gap) for gap in (3., 4., 6.))):
            field, end, port = self.fight(((0, 9), "嘟噜"), blow=blow, dodges=holds, minutes=1.)
            with self.subTest(blow=blow, hits=len(field.hits)):
                self.assertGreaterEqual(len(field.hits), 2)
                self.assertEqual([], self.told)

    def test_slow_is_counted_afresh_after_each_one(self):
        """头一只三刀就倒，后一只磨不动：照后一只算，不和头一只平均。"""
        field, end, port = self.fight(((0, 9), "嘟噜"), ((3, 10), "嘟噜"), blow=40., after=1.2, minutes=.8)
        self.assertEqual(["slow"], [key for key, _ in self.told])


class UnprovokedTests(unittest.TestCase):
    """没招惹过的奇波没有血条：2026-12-22 第一次实机，三只就在跟前，数成了零。"""

    def test_walks_up_locks_on_and_clears_the_group(self):
        """三只，一下倒一只。名字对得上才走过去，走到跟前才打，打完马上知道空了。
        第一刀惊动了旁边两只，去打第二只时第三只走出了画面，转回来看到的只有一条血条：认清过的，照样打。"""
        field, rows = Meadow(((0, 13), "嘟噜"), ((4, 15), "嘟噜"), ((-3, 16), "嘟噜")), []
        end, port = field.play(minutes=1., count=3, diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, folder=None, close=lambda: None))
        self.assertEqual(("won", 3), (end.why, end.kills), field.fallen)
        self.assertEqual([1, 2, 3], [row["fell"] for row in rows if "fell" in row], "每倒一只都写一行")
        self.assertLessEqual(field.wasted, 2, "走到跟前才打")
        self.assertEqual(3, len(field.fallen))
        self.assertGreaterEqual(field.hits[0][0], 2., "先看清两秒有没有特殊奇波")
        self.assertLess(port.t - port.start - field.fallen[-1][0], 6.5, "打够了数，原地转完一圈、按一下锁定就走")
        self.assertLess(field.fallen[-1][0], 20.)
        self.assertEqual({}, port.held)

    def test_the_count_is_not_needed_to_finish(self):
        """不知道有几只：转满一圈没有，才算没有。"""
        field = Meadow(((0, 13), "嘟噜"), ((-7, -3), "嘟噜"))
        end, port = field.play(minutes=1.)
        self.assertEqual(("won", 2), (end.why, end.kills), field.fallen)
        self.assertEqual([72.] * 5, [turn for t, turn in port.turned if t > field.fallen[-1][0]], "五面都看过，再转回来按一下锁定")
        self.assertLess(port.t - port.start - field.fallen[-1][0], 5.)

    def test_already_locked_is_not_pressed_again(self):
        """锁着的时候再按一下是解开：实机上第二份录像就是这样，锁定没了，人往前走，镜头不跟着。"""
        field = Meadow(((5, 14), "嘟噜"))
        field.lock, field.lit = field.mobs[0], 0.
        end, port = field.play(minutes=1., count=1)
        self.assertEqual(("won", 1), (end.why, end.kills))
        self.assertEqual([], [t for t, _ in port.pressed("target") if t < field.fallen[0][0]])

    def test_stands_still_before_turning_in_a_crowd(self):
        """旁边有不该打的：一边走一边转镜头，远的近的挪得各不一样，谁是谁就对不上了。先站住再转。"""
        turns, ports = 0, [Meadow(((1, 9), "加多利"), (at, "嘟噜")).play(minutes=1., count=1)[1] for at in ((-6, 14), (7, 12), (-9, 9))]
        drift = lambda t: 200 * min(1.6, max(0., t - 3.5))          # 顶上血条以后，走着走着它慢慢偏到一边去了
        ports.append(Desk(lambda t: (dict(tags=(((960, 350), "嘟噜"), ((1500, 350), "加多利"))) if t < 2.5 else
                                     dict(foes=(foe(x=975 + drift(t), y=352, size=10), foe(x=1500 + drift(t), y=352, size=10))), True)))
        play.Play(ports[-1], minutes=.12, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利"))).run()
        self.assertTrue([t for t, _ in ports[-1].turned if 3.5 < t < 5])
        for port in ports:
            for t, _ in port.turned:
                legs = {name for name in LEGS if sum(1 if way == "down" else -1 for when, way, one in port.sent if one == name and when < t) > 0}
                self.assertEqual(set(), legs, t)
                turns += 1
        self.assertGreater(turns, 3)

    def test_never_touches_another_species(self):
        """最近的那只不是单子上的：锁上了也解开，去打远一点的那只。"""
        field = Meadow(((1, 9), "加多利"), ((-6, 14), "嘟噜"))
        end, port = field.play(minutes=1., count=1)
        self.assertEqual({"嘟噜"}, {mob.name for _, mob in field.hits}, field.fallen)
        self.assertEqual("won", end.why)

    @staticmethod
    def upto(one, seconds, piece=.1):
        while one.end is None and one.port.t - one.port.start < seconds:
            one.strike(piece)

    def test_too_high_is_waited_for_then_let_go(self):
        """2026-12-23 14:11 那趟，两只悬在天上的，对着空气挥了 31 刀。够不着的一下都不挥，跟过去，停在它前面几米等着，两秒还不下来就先放下，走以前再看一眼，话说清楚。"""
        for start, up in (((0, 10), 2.6), ((6, 9), 2.6), ((0, 4), 2.6), ((0, 10), 3.2)):
            field, rows = Meadow((start, "嘟噜"), flies={0: lambda t: up + .2 * math.sin(3 * t)}), []
            end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True, diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
            with self.subTest(start=start, up=up):
                self.assertEqual(("high", [], 0), (end.why, port.strikes(), end.kills))
                self.assertIn("飞得太高", end.text)
                put, = [row["t"] for row in rows if "later" in row]             # 两秒就先放下，走以前再看一眼，还高就放过它
                self.assertTrue(3. <= put <= 9., put)
                self.assertLess(port.t - port.start, 21.)           # 走以前那一眼多看两秒（12-28 第四轮）
                self.assertLess(math.dist(field.at, field.mobs[0].at), 10.5)

    def test_coming_down_is_struck_at_once(self):
        """它降下来了就打：等着的时候降下来的马上挥，先放下了的，走以前再看一眼时打。"""
        for away in (0., 1.):
            field = Meadow(((0, 9), "嘟噜"), flies={0: lambda t: .3 if 4.5 <= t < 9. else 3.}, strays=lambda k, t: (0, 9 + away * min(t, 3.)))
            end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True)
            with self.subTest(away=away):
                self.assertEqual(("won", 1), (end.why, end.kills))
                self.assertTrue(4.5 <= port.strikes()[0] <= 9.2, port.strikes())
                self.assertEqual(0, field.wasted)

    def test_waiting_for_something_else_is_not_waiting_for_it_to_come_down(self):
        """像是有特殊奇波，停着看了四秒半：本来就不许挥，不能算成「它飞得太高，等了四秒半」。"""
        for doubt, down, end_is in (((3., 6.5), 8., "won"), ((99., 99.), 17., "high")):          # 没停过手的，几秒就放下了，再转一圈、再看一眼就走
            field = Meadow(((0, 9), "嘟噜"), flies={0: lambda t, down=down: 3. if t < down else .3})
            end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True, watch=Watch(lambda t: play.MAYBE if doubt[0] <= t < doubt[1] else play.NONE))
            with self.subTest(doubt=doubt):
                self.assertEqual(end_is, end.why)

    def test_does_not_follow_over_a_ditch(self):
        """它往坎那边、水那边飘：站住等，不跟过去。说得准走得过去的才跟（两秒还够不着就放下了，跟不跟得上不要紧）。"""
        for clear, walks in ((lambda way, metres: True, True), (lambda way, metres: False, False), (None, True)):
            field = Meadow(((0, 6), "嘟噜"), flies={0: lambda t: 2.}, strays=lambda k, t: (0, 6 + 3. * max(0., t - 2.5)))
            one, port = field.play(run=False, count=1, clear=clear)
            self.upto(one, 5.)
            with self.subTest(walks=walks):
                self.assertTrue(walks or not [t for t, _ in port.pressed("forward") if t > 3.4])
                self.assertEqual([], port.strikes())

    def test_backs_off_a_little_at_a_time(self):
        """它就在头顶上：往后退，让它回到画面里，一次最多退一秒半，不能一直退下去。"""
        field = Meadow(((0, 7), "嘟噜"), flies={0: lambda t: 2.6}, strays=lambda k, t: (field.at[0], field.at[1] + 1.) if t > 3 else (0, 7))        # 飘到了头顶上，退多少它跟多少
        one, port = field.play(run=False, count=1)
        self.upto(one, 8.)
        back = [(t, way) for t, way, name in port.sent if name == "back"] + [(port.t - port.start, "up")] * ("back" in port.held)
        self.assertTrue(back)
        self.assertLess(max(b - a for (a, _), (b, _) in zip(back[::2], back[1::2])), 1.7, back)

    def test_leaving_through_the_top_of_the_picture(self):
        """它往上一飞，星从画面上边没了：不是倒了，也不用转圈找。锁还在它身上，往后退几步又看得到。"""
        field = Meadow(((0, 9), "嘟噜"), flies={0: lambda t: 1. + 5. * max(0., min(1., (t - 1.9) / .5, (4.4 - t) / .5))})
        one, port = field.play(run=False, count=1, clear=lambda way, metres: True)
        self.upto(one, 3.4)
        self.assertEqual(([], 1), (port.turned, len(port.pressed("target"))))
        self.assertTrue([t for t, _ in port.pressed("back") if 1.9 <= t <= 3.4], port.sent)
        self.assertEqual(0, one.tally.kills)

    def test_one_on_the_ground_one_in_the_air(self):
        """地上那只照打；天上那只等过了放掉。两只都有着落了，原地转一圈就走，转头又看到天上那只也不再等一遍。"""
        field = Meadow(((0, 9), "嘟噜"), ((4, 19), "嘟噜"), flies={1: lambda t: 2.6})
        end, port = field.play(minutes=1., count=2, clear=lambda way, metres: True)
        self.assertEqual(("won", 1, 1), (end.why, end.kills, len(field.fallen)))
        self.assertIn("够不着", end.text)
        self.assertLess(port.t - port.start, 26.)
        self.assertLessEqual(sum(abs(turn) == 72 for _, turn in port.turned), 4, port.turned)

    # ---- 只数够了，也看看旁边（玩家 2026-12-25：「打一只就跑，周围还有也不管」）----

    def test_the_one_behind_is_fought_although_the_count_is_full(self):
        """资料里只有一只的地方，背后还站着一只：打够了数也转完一圈，看到了接着打。"""
        for exact in (False, True):
            field = self.anyone(((0, 9), "嘟噜"), ((0, -7), "嘟噜"))
            end, port = field.play(minutes=1., count=1, exact=exact)
            with self.subTest(exact=exact):
                self.assertEqual(("won", 2), (end.why, len(field.fallen)), end)

    def test_one_circle_and_nothing_more_when_the_count_is_full(self):
        """旁边什么都没有：每一面真看过一眼，转回来按一下锁定，没亮就走，不多耗。刷新点就这么几个、都倒了的，锁定也不按：按了多半锁到隔壁那一群去，走过去又走回来（12-29 实机第 1 场，多花了八秒）。"""
        for exact in (False, True):
            field = self.anyone(((0, 9), "嘟噜"))
            end, port = field.play(minutes=1., count=1, exact=exact)
            fell = field.fallen[-1][0]
            with self.subTest(exact=exact):
                self.assertEqual("won", end.why)
                self.assertEqual([72.] * (4 if exact else 5), [abs(turn) for t, turn in port.turned if t > fell])
                self.assertEqual(set(range(play.FACES)), field.one.search.seen)
                self.assertEqual(0 if exact else 1, len([t for t, _ in port.pressed("target") if t > fell]), "整处只按这一下，不每一面都按")
                self.assertLess(port.t - port.start - fell, 4. if exact else 6.5)

    def test_heights_are_right_with_the_camera_raised(self):
        """镜头抬高了几度：同一只离脚底几米、离人几米，照抬高以后的画面算出来还是那么多。"""
        for lean in (12., 0., -2.):
            cos, sin, lens, behind = play._eye(lean)
            for high, ahead in ((.7, 3.), (3., 5.), (5., 8.)):
                up, far = high - lens, ahead + behind
                z = far * cos - up * sin
                row = 540 - play.FOCAL * (up * cos + far * sin) / z
                with self.subTest(lean=lean, high=high):
                    self.assertAlmostEqual(high, play._spot_at(z, row, lean)[0], places=6)
                    self.assertAlmostEqual(ahead, play._spot_at(z, row, lean)[1], places=6)
        cos, sin, lens, behind = play._eye(12.)
        self.assertAlmostEqual(2.17, lens, places=2)
        self.assertAlmostEqual(4.11, behind, places=2)

    def test_the_lock_is_asked_once_more_when_the_count_is_full(self):
        """主人 2026-12-25：「可以利用索敌」。够数、转完一圈都没看到：按一下锁定，名牌看不到的远处还有一只，星亮了就走过去，认清了才打。"""
        for exact in (False, True):
            field = self.anyone(((0, 9), "嘟噜"), ((2, 30), "嘟噜"))
            with patch.object(play, "HASTE", not exact):
                end, port = field.play(minutes=1., count=1, exact=exact)
            with self.subTest(exact=exact):
                self.assertEqual(("won", 2), (end.why, len(field.fallen)), end)
                self.assertEqual(1, len([t for t, _ in port.pressed("target") if t > field.fallen[0][0]]), "打倒以后又转一圈，不再按")

    def test_whoever_the_lock_finds_is_still_looked_at_first(self):
        """锁到的是特殊奇波：走近看到了就停手，一下不挨。是单子外的精英：认出来就解开，不理。"""
        field = self.anyone(((0, 9), "嘟噜"), ((2, 30), "嘟噜"))
        field.mobs[1].rare = True
        end, port = field.play(minutes=1., count=1, watch=quiet())
        self.assertEqual(("special", []), (end.why, [t for t, mob in field.hits if mob is field.mobs[1]]))
        field = self.listed(((0, 9), "嘟噜"), ((2, 30), "加多利"))
        end, port = field.play(minutes=1., count=1)
        self.assertEqual(("won", {"嘟噜"}, None), (end.why, {mob.name for _, mob in field.hits}, field.lock))
        self.assertEqual(2, len([t for t, _ in port.pressed("target") if t > field.fallen[0][0]]), "锁上一下、解开一下")

    def test_when_the_lock_is_better_left_alone(self):
        """够数以后那一下不按：按过了，放过了飞得高的、够不着的，不该打的刚露过面，星刚灭。"""
        for change, may in (({}, True), ({"probed": True}, False), ({"lofty": 1}, False), ({"beyond": 1}, False), ({"company_at": 95.}, False), ({"company_at": 75.}, True),
                            ({"mark": (0., 99.5)}, False), ({"mark": (0., 98.)}, True)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), count=1)
            for name, value in change.items():
                setattr(one, name, value)
            with self.subTest(change=change):
                self.assertEqual(may, one._may_probe(100.))

    def test_no_circle_once_it_has_looked_long_enough(self):
        """找够了 EXTRA_S 秒：看一眼没有就走。填 0 就是以前的样子。"""
        field = self.anyone(((0, 9), "嘟噜"))
        with patch.object(play, "EXTRA_S", 0.):
            end, port = field.play(minutes=1., count=1)
        self.assertEqual(("won", []), (end.why, [turn for t, turn in port.turned if t > field.fallen[-1][0]]))

    def test_a_special_one_found_in_that_circle_is_not_touched(self):
        """多转的这一圈里看到头上写着 SPECIAL 的：一下都不打，停手叫人。"""
        field = self.anyone(((0, 9), "嘟噜"), ((0, -7), "嘟噜"))
        field.mobs[1].rare = True
        end, port = field.play(minutes=1., count=1, watch=quiet())
        self.assertEqual(("special", []), (end.why, [t for t, mob in field.hits if mob is field.mobs[1]]))

    def test_being_bitten_in_that_circle_is_still_finished(self):
        """够数以后转着看的时候挨了打、又看不到是谁：这一群照样是打完了，不能说成没打成。名牌一直看不了的，转完一圈也就走。"""
        field = self.anyone(((0, 9), "嘟噜"))
        show = field.port.scene
        field.port.scene = lambda t: ({**show(t)[0], "tags": None, "hurt": True}, True) if field.fallen else show(t)
        end, port = field.play(minutes=1., count=1)
        self.assertEqual(("won", 1), (end.why, end.kills))
        self.assertGreater(port.t - port.start - field.fallen[-1][0], 3., "转了两秒以上，挨打才作数")

    def test_no_circle_with_somebody_on_our_heels(self):
        """够数了，单子外的精英正追着咬：活已经干完，不站在原地转那一圈，免得挨咬多了去还手。"""
        field = self.listed(((0, 9), "嘟噜"), elite=(1., (6, 6)), bite=3., badges={"野猪": (9,)})
        end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
        self.assertEqual("won", end.why, end)
        self.assertEqual([], [mob for _, mob in field.hits if mob is field.elite])
        self.assertEqual([], [turn for t, turn in port.turned if t > field.fallen[-1][0] and abs(turn) == 72])
        self.assertEqual([], [t for t, _ in port.pressed("target") if t > field.fallen[-1][0]])

    def test_one_off_the_list_is_named_before_it_counts_as_found(self):
        """够数以后转到一只单子外的，名字过了 0.8 秒才认出来：先等名字，不锁它，也不把转到一半的那一圈从头来。转完再按的那一下，是转回开始那一面按的。"""
        since = []
        field = self.listed(((0, 9), "嘟噜"), ((0, -7), "菇噜噜"), big=(), misread=lambda t, text: text if text == "嘟噜" or since.append(t) or t - since[0] > .8 else "")
        end, port = field.play(minutes=1., count=1)
        fell = field.fallen[0][0]
        self.assertTrue(since and since[0] > fell, "是转圈的时候才看到它的")
        self.assertEqual(("won", {"嘟噜"}), (end.why, {mob.name for _, mob in field.hits}))
        self.assertEqual([port.turned[-1][0]], [at for at, turn in port.turned if any(at < t < at + .5 for t, _ in port.pressed("target") if t > fell)])
        self.assertEqual(1, len([t for t, _ in port.pressed("target") if t > fell]))
        self.assertEqual(5, sum(abs(turn) == 72 for t, turn in port.turned if t > fell), port.turned)

    def test_an_extra_one_that_gets_away_does_not_spoil_it(self):
        """该有的打够了，旁边多出来的那只没打成：照样算打完。没打够的、一只没倒的、不知道该有几只的，和看到特殊奇波、要撤的，照旧。"""
        for why in ("stuck", "miss", "busy", "mixed", "hidden", "timeout", "special", "boss", "unsure", "downs", "retreat", "blind", "halted", "strong"):
            for count, kills in ((1, 1), (2, 1), (1, 0), (0, 1)):
                one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), count=count)
                one.tally.kills = kills
                one._finish(why)
                with self.subTest(why=why, count=count, kills=kills):
                    self.assertEqual("won" if (count, kills) == (1, 1) and why in ("stuck", "miss", "busy", "mixed", "hidden", "timeout") else why, one.end.why)

    def test_enough_once_is_enough(self):
        """放过一只、打倒一只算够数；转圈时放过的那块名牌对不上号、被忘掉了，不能又变成没够。打倒的往回改了才算没够。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), count=2)
        one.tally.kills = one.lofty = 1
        one.heads.all = [heads.Head(0., 960., 100., 0., 0., waived=True)]
        self.assertTrue(one._enough())
        one.full_at, one.heads.all = 100., []
        self.assertTrue(one._enough())
        one.tally.kills = 0
        self.assertFalse(one._enough())
        one.tally.kills, one.full_at = 1, None
        self.assertFalse(one._enough(), "还没够过的，不能拿忘掉的来凑")

    def test_the_extra_ones_are_told_apart(self):
        """够数以后又找到、打倒的有几只：头一圈还没转完又多数出来的，是最后那只数了两遍，不算。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), count=1)
        one.port.ui_at = math.inf
        self.assertEqual(0, one.more())
        one.tally.kills = 1
        one._search(100., True)
        one.tally.kills = 2
        one._search(100.1, True)
        self.assertEqual(0, one.more())
        one.search, one.tally.kills = None, 3       # 找到了一只，打倒了
        self.assertEqual(1, one.more())
        one._search(103., True)
        self.assertEqual((1, True), (one.more(), one.full()))
        one.tally.kills = 0
        self.assertEqual((0, False), (one.more(), one.full()))

    def test_steps_back_when_the_line_cannot_be_seen(self):
        """写 SPECIAL 的那一行让画面的边、图标挡着：往后退几步，露出来了、看够了，接着打。背后走不过去的、说不准的不退，也不挥。"""
        for clear, steps in ((lambda way, metres: True, True), (None, True), (lambda way, metres: False, False), (lambda way, metres: None, False)):
            port = Desk(lambda t: (dict(foes=(foe(size=34., locked=True, star=(960, 500)),), plate=2.8, tags=(((1300, 300 if port.pressed("back") else 60), "嘟噜"),)), True))
            one = play.Play(port, minutes=.12, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True), clear=clear)
            while one.end is None:
                one.strike(.3)
            backs = [t for t, _ in port.pressed("back")]
            with self.subTest(steps=steps):
                self.assertEqual((steps, steps), (bool(backs), bool(port.strikes())))
                self.assertTrue(not steps or len(backs) == 1 and backs[0] < port.strikes()[0], port.sent)

    def test_does_not_step_back_forever(self):
        """怎么退都露不出来：退三回就不退了，十几秒没法动手，走人。"""
        port = Desk(still_shown(foes=(foe(size=34., locked=True, star=(960, 500)),), tags=(((1300, 60), "嘟噜"),), plate=2.8))
        one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True))
        while one.strike(.3) is None:
            self.assertLess(port.t - port.start, 25.)
        self.assertEqual(("busy", []), (one.end.why, port.strikes()))
        self.assertEqual(play.PEELS, len(port.pressed("back")))

    def test_the_low_one_is_fought_after_one_in_the_air_was_let_go(self):
        """12-25 08:29 那场：放过一只天上的、打倒一只，就算够数走了，旁边还有一只低的没人理。低的要打；转头又看到天上那只，不从头再等一遍。
        隔得远的，飞得高的名牌也会落到 240 行以下（第二种），一样不等。"""
        for up, sees in ((4., 18.), (3., 26.)):
            field = self.anyone(((0, 9), "嘟噜"), ((4, 19), "嘟噜"), ((-8, 3), "嘟噜"), flies={1: lambda t, up=up: up})
            field.TAG_M = sees
            end, port = field.play(minutes=1., count=2, clear=lambda way, metres: True)
            with self.subTest(up=up):
                self.assertEqual(("won", {0, 2}), (end.why, {field.mobs.index(mob) for _, mob in field.hits}), end)
                self.assertLessEqual(field.one.lofty, 2)
                self.assertLess(port.t - port.start, 35.)

    def test_a_big_plate_whose_line_is_out_of_the_picture_holds_the_hand(self):
        """脚边那只的名牌放大到近三倍、贴着画面上边，写 SPECIAL 的那一行在画面外面：等于还没看过，刀会带到它，一下都不挥。看得到那一行的照打。"""
        for size, free in ((1., True), (2.8, False)):
            port = Desk(still_shown(foes=(foe(size=34., locked=True, star=(960, 500)),), tags=(((1300, 60), "嘟噜"),), plate=size))
            one = play.Play(port, minutes=.1, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True))
            one.run()
            with self.subTest(size=size):
                self.assertEqual((free, [free]), (bool(port.strikes()), [head.clean > 0 for head in one.heads.all]))

    def test_a_big_plate_high_in_the_picture_is_not_in_the_air(self):
        """贴近的那只，名牌本来就在画面上头：不能照一倍大的那样，看高低就说它飞在天上。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes())
        self.assertEqual([2, 1, 0], [one._lift(heads.Head(0., 960., y, 0., 0., size=size)) for y, size in ((150., 1.), (150., 2.3), (400., 1.))])

    def test_does_not_wait_for_each_one_all_over_again(self):
        """三只都飞得高：每只只等两秒，加起来也有个数。放过了的，找的时候又锁到它，也不再从头等一遍。"""
        for mobs, count in (([(0, 9), (-7, 18), (8, 18)], 3), ([(0, 9)], 0)):
            field = Meadow(*[(at, "嘟噜") for at in mobs], flies={k: lambda t: 2.6 for k in range(3)})
            end, port = field.play(minutes=2., count=count, clear=lambda way, metres: True)
            with self.subTest(count=count):
                self.assertEqual(("high", []), (end.why, port.strikes()))
                self.assertTrue(1.9 < field.one.hung <= 9.5, field.one.hung)
                self.assertLess(port.t - port.start, 32.)

    # ---- 锁上以后边走边认，离得远先闪一下 ----

    def test_slow_but_getting_somewhere_is_not_given_up(self):
        """二十五秒没进展才算了。一直在掉血、只是打得慢的，打多久都接着打；倒了一只，也从头算。"""
        for mobs, blow, high in (([(0, 8)], 3., 0.), ([(0, 8), (4, 12)], 6., 0.), ([(0, 8)], 4., 3.)):          # 最后一只一会儿飞上去、一会儿降下来
            field = self.anyone(*((at, "嘟噜") for at in mobs), blow=blow, flies={0: lambda t: high * max(0., min(1., (t % 4) / .6, (1.8 - t % 4) / .6))})
            with patch.object(play, "FUTILE", 8.):
                end, port = field.play(minutes=3., count=len(mobs), clear=lambda way, metres: True)
            with self.subTest(blow=blow, high=high):
                self.assertEqual(("won", len(mobs)), (end.why, len(field.fallen)), end)
                self.assertGreater(port.t - port.start, 14.)

    KINDS = "嘟噜", "菇噜噜", "加多利", "森彩灵蝶", "闪闪萤"

    def anyone(self, *mobs, **more):
        """主人 2026-12-23：普通的都打，不挑种类。名字照样认。"""
        field = Meadow(*mobs, **more)
        field.names = heads.Names(self.KINDS, self.KINDS, anyone=True)
        return field

    def hidden(self, glimpse=lambda s: None, **more):
        """两只挨着，后一只是特殊奇波，让树枝挡着：名牌、血条、头上的 SPECIAL 都看不到，锁上了也只看得到一颗星。打起来以后图标不显示，放哨的什么都不说。
        glimpse(星到了它身上几秒)：这一刻名牌露没露出来，露出来的是 (认成什么字, SPECIAL 看不看得到)。"""
        field = self.anyone(((0, 8), "嘟噜"), ((1.5, 9.5), "嘟噜"), jumps=True, **more)
        show, mob, lit = field.port.scene, field.mobs[1], []

        def scene(t):
            row, ui = show(t)
            if mob.hp <= 0 or (spot := field.seen(mob)) is None:
                return row, ui
            (x, body, top), off = spot, lambda at: abs(at - spot[0]) > 3
            mine = mob is field.lock and t >= field.lit
            lit.extend([t] * (mine and not lit))
            shown = glimpse(t - lit[0]) if lit else None
            foes = tuple(one for one in row["foes"] if off((one.box[0] + one.box[2]) / 2))
            return {**row, "foes": foes, "in_battle": bool(foes), "star": (x, body) if mine else row["star"],
                    "tags": (*(one for one in row["tags"] if off(one[0][0])), *([((x, top), shown[0])] if shown else ())),
                    "rare": (*filter(off, row["rare"]), *([x] if shown and shown[1] else ()))}, ui
        field.port.scene = scene
        return field

    def spares_the_special_one(self, field, **more):
        """打这一场，返回结果；后一只一下都不许挨。"""
        end, port = field.play(minutes=.6, count=2, **more)
        self.assertEqual([], [round(t, 1) for t, mob in field.hits if mob is field.mobs[1]], end)
        self.assertEqual(1, len(field.fallen), "头一只照打")

    def test_the_star_has_moved_on_from_the_one_about_to_fall(self):
        """旧的那只只剩一口气、血条认不出来，又挨一刀倒了，锁定跳到旁边让树枝挡着的特殊奇波身上：以前当旧的还没倒，照挥，最长六秒。"""
        for dark in (.5, .7):
            with self.subTest(dark=dark):
                self.spares_the_special_one(self.hidden(blow=43., dark=dark))

    def test_a_plate_nobody_could_read_is_not_a_look_at_it(self):
        """它的名牌只露了 0.2 秒，字没认出来，或者只认出一个：以前也算看过，后面照挥。"""
        for text in ("", "嘟", "石"):
            with self.subTest(text=text):
                self.spares_the_special_one(self.hidden(lambda s, text=text: (text, False) if s < .2 else None))

    def test_special_in_sight_for_one_look_only(self):
        """头上的 SPECIAL 只看到一眼、又让树枝挡住：以前停手一秒半，再说没有，照挥。名字认得清清楚楚的也一样，那一眼以后要重新看清。"""
        for span in (.06, .12, .2, .3):
            with self.subTest(span=span):
                self.spares_the_special_one(self.hidden(lambda s, span=span: ("嘟噜", True) if s < span else None), watch=quiet())

    def test_a_bar_that_said_special_once_is_not_touched_again(self):
        """顶着血条的，头上的 SPECIAL 只露了一眼：以前停手一秒半再说没有，照打。"""
        field = self.anyone(((0, 8), "嘟噜"), ((3, 9), "嘟噜"), ((-3, 9), "嘟噜"), blow=60.)
        show, since = field.port.scene, []
        field.mobs[1].rare = True

        def scene(t):
            row, ui = show(t)
            since.extend([t] * (field.mobs[1].bar and bool(row["rare"]) and not since))
            return {**row, "rare": row["rare"] if since and t - since[0] < .1 else ()}, ui
        field.port.scene = scene
        end, port = field.play(minutes=1., count=3, watch=quiet())
        self.assertTrue(since)
        self.assertEqual([], [t for t, mob in field.hits if mob is field.mobs[1]], end)
        self.assertTrue(field.fallen)

    def test_one_false_sight_of_special_costs_a_few_seconds(self):
        """有一眼把草叶看成了 SPECIAL：停一停、名字重新认清，接着打，不会从此不打它。"""
        field = self.anyone(((0, 8), "嘟噜"), ((4, 10), "嘟噜"))
        show = field.port.scene

        def scene(t):
            row, ui = show(t)
            return {**row, "rare": tuple(at for (at, _), *_ in row["tags"]) if 1.5 <= t < 1.6 else ()}, ui
        field.port.scene = scene
        end, port = field.play(minutes=1., count=2, watch=quiet())
        self.assertEqual(("won", 2), (end.why, end.kills), end)
        self.assertLess(port.t - port.start, 20.)

    def test_not_knowing_what_is_ahead_is_not_a_wall(self):
        """刚落地，镜头朝哪边还没核对过，前面有没有坎说不准：以前当走不过去，隔着十来米站着等「它降下来」。照平常走过去，走近了才看得出高不高。说不准的不往后退。"""
        for up in (.9, 1.1):
            took = []
            for clear in (lambda way, metres: True, lambda way, metres: True if field.t >= 7. or math.dist(field.at, (0., 0.)) >= 3. else None):
                field = self.anyone(((0, 12), "嘟噜"), flies={0: lambda t, up=up: up})
                field.play(minutes=1., count=1, clear=clear)
                took.append(field.hits[0][0])
            with self.subTest(up=up):
                self.assertLess(took[1] - took[0], 1.5, took)
        field = self.anyone(((0, 7), "嘟噜"), flies={0: lambda t: 2.6}, strays=lambda k, t: (field.at[0], field.at[1] + 1.) if t > 3 else (0, 7))
        one, port = field.play(run=False, count=1, clear=lambda way, metres: None)
        self.upto(one, 8.)
        self.assertEqual([], port.pressed("back"))

    def test_turning_right_round_starts_the_walk_again(self):
        """头一步就转向站位，不先朝反了走半秒。转了大半圈的，走没走动从头算：以前这两秒里走的是反方向，常常刚转过来就当「走不动了」。"""
        field, rows = self.anyone(((0, 26), "嘟噜"), yaw=170.), []
        field.LOCK_M = field.TAG_M = 8.
        true, turned = self.post(field, (0., 24.)), []
        end, port = field.play(run=False, count=1, goals=(lambda: (true()[0], None if field.t < 1.8 else true()[1]),))         # 头一秒多认不出朝哪边
        self.upto(end, 9.)
        self.assertGreater(field.at[1], 14., "转过来以后一直走，没有半路停下来找")

    def listed(self, *mobs, first=("嘟噜",), big=("加多利",), **more):
        """普通的都打，可只专门去打单子上的：单子上是 first，big 本来就是精英。"""
        field = self.anyone(*mobs, **more)
        field.names = heads.Names(self.KINDS, self.KINDS, anyone=True, first=first, big=big)
        for mob in field.mobs:
            mob.kind = "精英" if mob.name in big else mob.kind
        return field

    def test_elites_that_are_not_on_the_list_are_left_alone(self):
        """12-23 18:16 那趟第 4 场：一落地眼前就是两只单子外的精英大蛙，56 秒、34 刀全打在它们身上，数成 11 只；单子上的蝴蝶就在旁边，一只没打。"""
        for mobs in ((((-2, 7), "加多利"), ((3, 8), "加多利"), ((-6, 15), "嘟噜"), ((-9, 16), "嘟噜")), (((0, 6), "加多利"), ((5, 15), "嘟噜")), (((-3, 6), "加多利"), ((4, 9), "嘟噜"))):
            field = self.listed(*mobs, blow=30., badges={"加多利": (9,), "嘟噜": (2, 8)})
            count = sum(name == "嘟噜" for _, name in mobs)
            end, port = field.play(minutes=1., count=count, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
            with self.subTest(mobs=mobs):
                self.assertEqual({"嘟噜"}, {mob.name for _, mob in field.hits}, end)
                self.assertEqual(("won", count), (end.why, end.kills))

    def test_a_plate_that_comes_and_goes_does_not_hold_the_hand(self):
        """12-23 19:13 那趟第 4 处：幻蝶贴在跟前，后面一只大蛙的名牌一闪一闪，每闪一回都算「又冒出来一只」、重新等两秒，十秒里一刀没挥。打起来以后图标本来就不亮：认出过名字的就行。"""
        field = self.listed(((0, 6), "嘟噜"), ((1, 15), "加多利"), blow=12., badges={"加多利": (9,), "嘟噜": (2, 8)})
        show = field.port.scene

        def scene(t):
            row, ui = show(t)
            shown, aside = (t % 1.6 < .7, 220 * (int(t / 1.6) % 3)) if field.hits else (True, 0)          # 打起来以后才闪，每回露出来的地方都不一样，对不上原来那块
            return {**row, "tags": tuple(((at[0] - aside, at[1]) if name == "加多利" else at, name, *size) for at, name, *size in row["tags"] if name != "加多利" or shown), "foes": tuple(one for one in row["foes"] if one.kind != "精英")}, ui
        field.port.scene = scene
        end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
        self.assertEqual({"嘟噜"}, {mob.name for _, mob in field.hits})
        blows = [t for t, _ in field.hits]
        self.assertEqual(9, len(blows), end)
        self.assertLess(blows[-1] - blows[0], 8., "九刀，中间不该停下来等")

    def test_a_new_bar_is_looked_at_before_the_blow(self):
        """打着打着旁边冒出来一条血条，没见过它的名牌：头上那一行接连看清几眼没有 SPECIAL、露面满两秒才接着挥（12-26 起，以前一秒看满十八眼就挥）；写着的马上停手。"""
        for rare in (False, True):
            field = self.anyone(((0, 5), "嘟噜"), ((2, 6), "嘟噜"), blow=12.)
            late = field.mobs[1]
            late.shown, late.bar, late.rare = 5., True, rare
            end, port = field.play(minutes=.5, count=2, watch=quiet())
            blows = [t for t, _ in field.hits if t >= 5.]
            with self.subTest(rare=rare):
                self.assertEqual([], [t for t, mob in field.hits if mob is late and mob.rare])
                if rare:
                    self.assertLessEqual(len(blows), 1, end)
                else:
                    self.assertTrue(7. <= next(t for t in blows if t > 5.15) < 7.6, blows)

    def test_leaves_when_only_elites_off_the_list_remain(self):
        """单子上的打完了，单子外的精英老往锁定上凑：解开三回就走，不留下来打它（同一处后 15 秒）。真在掉血的才还手。"""
        field, rows = self.listed(((0, 7), "嘟噜"), ((3, 9), "嘟噜"), elite=(1., (6, 6)), bite=.2, badges={"野猪": (9,)}, jumps=True), []
        end, port = field.play(minutes=1.5, count=3, clear=lambda way, metres: True, grand=True, badges=[(2, 8)], diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
        self.assertEqual(2, sum(name == "嘟噜" for _, name in field.fallen), end)
        self.assertLessEqual(sum(mob is field.elite for _, mob in field.hits), 1)
        self.assertLess(next(row["t"] for row in rows if "end" in row) - max(t for t, name in field.fallen if name == "嘟噜"), 20.)

    def test_reads_the_name_before_locking_among_strangers(self):
        """12-23 19:48 那趟第 6 处：单子上的倒了，旁边站着几只单子外的雾球蛙，每转到一面，名字还没认出来就先锁上，锁上了又解开，多花了二十来秒。
        刚认出过单子外的，眼前这块又没认准是谁：先认名字（最多多等一秒半），正转着的那一圈也不从头来。混着一只单子上的，照样锁到它。"""
        for third, late in itertools.product(("菇噜噜", "嘟噜"), (.4, .7, 1.2)):
            field, last = self.listed(((0, 8), "嘟噜"), ((-4, 12), "菇噜噜"), ((-12, 2), "菇噜噜"), ((12, 2), third), big=()), {}
            show = field.port.scene

            def scene(t):
                row, ui = show(t)
                tags = []
                for at, name, *size in row["tags"]:     # 每回转到它，过 late 秒字才认得出来
                    k = min((k for k, mob in enumerate(field.mobs) if field.seen(mob)), key=lambda k: abs(field.seen(field.mobs[k])[0] - at[0]))
                    first, seen = last.get(k, (t, t))
                    last[k] = first if t - seen <= .4 else t, t
                    tags.append((at, name if t < 1.9 or t - last[k][0] >= late else "", *size))
                return {**row, "tags": tuple(tags)}, ui
            field.port.scene = scene
            end, port = field.play(minutes=1., count=2, clear=lambda way, metres: True)
            with self.subTest(third=third, late=late):
                if third == "嘟噜":
                    self.assertEqual(("won", 2), (end.why, end.kills), field.hits)
                else:
                    self.assertEqual("won", end.why)
                    self.assertLessEqual(len(port.pressed("target")), 2, "开头一下，转满一圈让锁定帮忙找一下")
                    self.assertLess(port.t - port.start - field.hits[-1][0], 7.)

    def test_the_same_one_overhead_is_not_waited_for_twice(self):
        """12-23 19:48 那趟第 4 处：锁到的飞在画面最上边，名牌一直看不到，等满八秒（现在两秒）放过它；换一块名牌去锁，又锁回它身上，又等了六秒。同一个方向、又没有名牌的，半秒就解开，也不算又放过了一只。
        隔了十五度的是另一只，照样等。它降下来、露出了名牌的，照打。"""
        for x, down, once in ((1064, math.inf, True), (700, math.inf, False), (1064, 9., True)):
            def scene(t):
                at = [when for when, _ in port.pressed("target")]
                on, x_, low = len(at) % 2 == 1 and t - at[-1] >= .5, 935 if len(at) < 2 else x, t >= down
                tags = [((1056, 226), "嘟噜")] * (t >= 2.3) + [((x_, 300), "嘟噜")] * (low and on)
                return dict(star=((x_, 430) if low else (x_, 111)) if on else None, tags=tuple(tags)), True
            port = Desk(scene)
            one = play.Play(port, minutes=.5, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True), alone=True, aloof=True, count=3)
            self.upto(one, 11. if down == math.inf else 30.)
            with self.subTest(x=x, down=down):
                _, freed, again, *more = [t for t, _ in port.pressed("target")]
                self.assertTrue(1.5 < freed - 2.5 < 4., freed)
                self.assertEqual(once, more[0] - again < 2., port.pressed("target"))
                self.assertEqual(once, (one.lofty, one.nameless) == (1, 1))
                if down < math.inf:
                    self.assertGreater(port.strikes()[0], down)

    def test_a_small_one_in_the_way_is_felled_but_does_not_count(self):
        """单子外的小怪正好挡在跟前，顺手打了，不算在只数里。站在一边的不走过去。"""
        field = self.listed(((0, 3.5), "菇噜噜"), ((0, 15), "嘟噜"), ((-13, 9), "菇噜噜"))
        end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
        self.assertEqual(("won", 1), (end.why, end.kills), end)
        self.assertIn("嘟噜", {name for _, name in field.fallen})
        self.assertEqual(100., field.mobs[2].hp)

    def test_a_stray_elite_is_only_fought_when_it_hurts(self):
        """单子外的精英追着咬：接着打单子上的，打完就走。血掉了一成半，才还手；它倒了也不算数。"""
        for bite in (.4, 3.):
            field = self.listed(((0, 9), "嘟噜"), ((3, 13), "嘟噜"), ((-3, 16), "嘟噜"), elite=(1., (8, 6)), bite=bite, blow=34., badges={"野猪": (9,)})
            end, port = field.play(minutes=1., count=3, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
            with self.subTest(bite=bite):
                self.assertEqual(3, end.kills, end)
                self.assertEqual(3, sum(name == "嘟噜" for _, name in field.fallen))
                self.assertEqual(bite > 1, sum(mob is field.elite for _, mob in field.hits) > 2, field.hits)

    def test_a_stray_elite_that_really_bites_is_fought_at_once(self):
        """外面说自己真的挨了咬（Play.rile，主人 2026-12-30「挨打了就要还击不然会死」）：单子外的精英马上还手，不等血掉一成半。咬得再轻也一样。"""
        for told in (False, True):
            field = self.listed(((0, 9), "嘟噜"), ((3, 13), "嘟噜"), ((-3, 16), "嘟噜"), elite=(1., (8, 6)), bite=.4, blow=34., badges={"野猪": (9,)})
            one, port = field.play(run=False, minutes=1., count=3, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
            while one.end is None:
                one.strike()
                if told and field.blood < 98.:
                    one.rile()
            with self.subTest(told=told):
                self.assertEqual(3, one.end.kills, one.end)
                self.assertEqual(told, sum(mob is field.elite for _, mob in field.hits) > 0, field.hits)

    def test_bitten_while_waiting_for_her(self):
        """单子上那一位一直没上来，人已经在挨打：等了一会儿就不等了，用在场的打，说一声。"""
        said = []
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), who=2, tell=lambda key, text: said.append(key))
        one.rile()
        self.assertEqual((2, []), (one.who, said), "刚到，先换人")
        one.waited = play.RILED_S
        one.rile()
        self.assertEqual((0, ["bitten"]), (one.who, said))

    def test_an_elite_from_the_list_is_known_by_its_badges(self):
        """幻蝶本来就是精英，血条上是风和光。圆标对得上的，没看到过名牌也照打、算数；对不上的是别人家的。"""
        for badge, kills in (((2, 8), 1), ((9,), 0), ((4,), 0)):
            field = self.listed(((0, 5), "嘟噜"), big=("嘟噜",), blow=30., badges={"嘟噜": badge})
            field.mobs[0].bar = True
            end, port = field.play(minutes=.6, count=1, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
            with self.subTest(badge=badge):
                self.assertEqual((kills, kills > 0), (end.kills, bool(field.hits)), end)

    def test_does_not_ask_the_lock_where_only_strangers_stand(self):
        """眼前只有单子外的精英：转一圈就走。让锁定帮忙，它只会挑到那一只，再花一秒解开。"""
        field = self.listed(((0, 8), "加多利"), badges={"加多利": (9,)})
        end, port = field.play(minutes=1., count=2, grand=True, badges=[(2, 8)])
        self.assertEqual(([], []), (field.hits, port.pressed("target")), end)
        self.assertLess(port.t - port.start, 16.)

    def test_asks_the_lock_once_when_it_knows_how_many_there_are(self):
        """知道该有几只的，转完一圈只让锁定帮一次忙：12-23 五趟记录里，每一面都按的那五下，后四下从没找到过，一回白花四秒。"""
        rows = []
        field = self.listed(((0, 7), "嘟噜"), flies={0: lambda t: 6.})
        end, port = field.play(minutes=1.5, count=3, clear=lambda way, metres: True, diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
        self.assertEqual([], field.hits)
        self.assertLessEqual(sum("帮忙" in row.get("why", "") for row in rows), 3, end)

    def test_a_low_one_goes_before_one_in_the_air(self):
        """2026-12-23 16:35 那趟第 1 场：锁着的飞在三到五米高，旁边名牌低低的好几只没人理，跟着高的转了二十几秒。眼前有低的，就解开、转过去先打低的。
        低的正好在它后面，锁定老锁回它身上的，也有个数，最后照着名牌走过去。"""
        for new in (True, False):
            for low, by, up in (((7, 11), 9., 0.), ((-8, 10), 9., 0.), ((1, 14), 14., 0.), ((7, 11), 9., 1.)):          # 最后一只也飞着，低一截、够得着
                field = (self.anyone if new else Meadow)(((0, 7), "嘟噜"), (low, "嘟噜"), flies={0: lambda t: 3., 1: lambda t: up})
                one, port = field.play(run=False, count=2, clear=lambda way, metres: True)
                self.upto(one, by, .3)
                with self.subTest(new=new, low=low, up=up):
                    self.assertEqual([1], [field.mobs.index(mob) for _, mob in field.hits], port.pressed("target"))
                    self.assertLessEqual(len(port.pressed("target")), 7)
                    freed = next(t for t, _ in port.pressed("target") if t > 1.5)
                    self.assertTrue(low[0] == 1 or [t for t, _ in port.turned if freed < t < freed + .5], "星一没就转过去，不用再等")

    def test_the_lock_keeps_going_back_to_the_one_in_the_air(self):
        """它一直飘在人跟前三米，锁定每回都锁它：换三回就不换了，不会换来换去。低的那只照样打得到。"""
        field = self.anyone(((0, 3), "嘟噜"), ((3, 13), "嘟噜"), flies={0: lambda t: 3.}, strays=lambda k, t: None if k else (field.at[0] + 3 * math.sin(math.radians(field.yaw)), field.at[1] + 3 * math.cos(math.radians(field.yaw))))
        rows = []
        for most in (1, play.SWAPS):
            field.__init__(*zip(((0, 3), (3, 13)), ("嘟噜", "嘟噜")), flies=field.flies, strays=field.strays)
            field.names = heads.Names(self.KINDS, self.KINDS, anyone=True)
            rows.clear()
            with patch.object(play, "SWAPS", most):
                end, port = field.play(minutes=1., count=2, clear=lambda way, metres: True, diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
            swaps = [row["swap"] for row in rows if "swap" in row]
            with self.subTest(most=most):
                self.assertTrue(1 <= len(swaps) and max(swaps) <= most, swaps)
        self.assertEqual([1], [field.mobs.index(mob) for _, mob in field.hits])

    def test_one_that_dips_now_and_then_is_waited_for(self):
        """真记录里十回有九回，太高不过一秒多就降下来了：等得到的不换，换一回也要一秒多。"""
        field, rows = self.anyone(((0, 7), "嘟噜"), ((3, 15), "嘟噜"), flies={0: lambda t: 3. if t % 1.7 < .7 else .3}), []
        end, port = field.play(minutes=1., count=2, clear=lambda way, metres: True, diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
        self.assertEqual(("won", 2, []), (end.why, end.kills, [row for row in rows if "swap" in row]))

    def test_gone_through_the_top_with_a_low_one_right_here(self):
        """它飞出了画面上边：眼前有低的就不退着等它了。"""
        field = self.anyone(((0, 14), "嘟噜"), ((4, 16), "嘟噜"), flies={0: lambda t: .5 + 8.5 * max(0., min(1., (t - 1.7) / .5))})
        one, port = field.play(run=False, count=2, clear=lambda way, metres: True)
        self.upto(one, 9.5, .3)
        self.assertEqual([1], [field.mobs.index(mob) for _, mob in field.hits])
        self.assertLess(sum(t * (1 if way == "up" else -1) for t, way, name in port.sent if name == "back"), .5)

    def test_the_low_one_is_faced_first(self):
        """挑谁先打也一样：高的就在正中，低的在边上，先转向低的。量出来太高的那只，八秒内都排在后面。都高的，还是挑离正中近的。"""
        for tags, way in ((((960, 150), (1400, 420)), 1), (((960, 150), (500, 420), (1300, 300)), -1), (((960, 150), (500, 100), (1300, 300)), 1), (((960, 150), (1500, 200)), 0)):
            port = Desk(still_shown(tags=tuple((at, "嘟噜") for at in tags)))
            one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes())
            one.strike(1.)
            with self.subTest(tags=tags):
                self.assertEqual(way, port.turned and math.copysign(1, port.turned[0][1]) or 0)
        for high, way in ((30, 1), (430, -1)):              # 顶着血条的：近的那只在天上，先转向远一点、够得着的
            port = Desk(still_shown(foes=(foe(x=500, y=high, size=20), foe(x=1500, y=430, size=13))))
            play.Play(port, seed=1, lookout=Watch(), reader=Eyes()).strike(1.)
            self.assertEqual(way, math.copysign(1, port.turned[0][1]), high)
        a, b = (heads.Head(0., x, 420., 0., 9.) for x in (960., 1300.))
        a.soared = 5.
        self.assertIs(b, min((a, b), key=lambda head: one._later(head, 9.)))
        self.assertIs(a, min((a, b), key=lambda head: one._later(head, 14.)))

    FLOCK = (0, 8), (9, 13), (-9, 13), (8, 16)

    def flock(self, far, **more):
        """四只，打倒头一只以后，剩下的一下跑到 far 米远的地方去了。名牌、锁定都只有近了才有。"""
        field = self.anyone(*((at, "嘟噜") for at in self.FLOCK), strays=lambda k, t: (self.FLOCK[k][0], far) if field.fallen and field.mobs[k].hp > 0 and not field.mobs[k].bar and len(field.fallen) == 1 else None)
        field.LOCK_M = 12.
        end, port = field.play(minutes=2., **{"count": 0, "clear": lambda way, metres: True, **more})
        return field, end, port

    def test_the_rest_ran_off_is_not_finished(self):
        """同一场：一眼里看得到五六只，打倒一只，转了一圈没看见别的，就说「这一群打完了」。朝最近一回看到它们的那边走几步再找；还是没有，就说没打完。"""
        field, end, port = self.flock(27.)
        self.assertEqual(("won", 4), (end.why, len(field.fallen)), end)
        field, end, port = self.flock(70.)
        self.assertEqual(("fled", 1, 1), (end.why, end.kills, len(field.fallen)))
        self.assertIn("没打完", end.text)
        last = field.fallen[0][0]
        self.assertTrue([t for t, _ in port.pressed("forward") if t > last + 2.], "没有追过去看")
        self.assertLess(port.t - port.start - last, 6. + play.AFTER_S + 1.5, "转头一圈，加上最多八秒")

    def test_does_not_run_after_them_over_a_ditch(self):
        """那边走不过去：就在原地再找一圈。"""
        field, end, port = self.flock(70., clear=lambda way, metres: False)
        self.assertEqual("fled", end.why)
        self.assertEqual([], [t for t, _ in port.pressed("forward") if t > field.fallen[0][0] + 1.])

    def test_all_down_is_finished_without_running_after_anyone(self):
        """看得到的都倒了，不用追；打够了这一群的只数，也不追。"""
        for mobs, count in ((((0, 9), (3, 11)), 0), (self.FLOCK, 1)):
            field = self.anyone(*((at, "嘟噜") for at in mobs), strays=lambda k, t: (0, 90) if count and field.fallen else None)
            end, port = field.play(minutes=1., count=count, clear=lambda way, metres: True)
            with self.subTest(count=count):
                self.assertEqual(("won", count or 2), (end.why, end.kills))
                self.assertLess(port.t - port.start - field.fallen[-1][0], 7.)

    def test_goes_on_to_where_they_live_after_a_fight_on_the_way(self):
        """同一场：往站位走到一半去打了一只，回来接着走，头一眼就说「到了，还差 16 米」：走没走动是照打架以前那一眼算的。"""
        home = 0., 16.
        field = Meadow(((6, 9), "嘟噜"), ((0, 19), "嘟噜"), strays=lambda k, t: (6 + 1.6 * min(2.5, max(0., t - 2.)), 9 - 1.2 * min(2.5, max(0., t - 2.))) if k == 0 else None)
        field.LOCK_M = field.TAG_M = 12.
        field.mobs[0].shown = 1.5               # 走了一段才冒出来，追着它又离站位远了
        with patch.object(play, "HASTE", False):            # 走得快了，头一只还没追就先碰上站位旁边那只，查不到「打一半回来接着走」
            end, port = field.play(minutes=1., count=2, goals=(lambda: (math.dist(home, field.at), (math.degrees(math.atan2(home[0] - field.at[0], home[1] - field.at[1])) - field.yaw + 180) % 360 - 180),))
        self.assertEqual(("won", 2), (end.why, len(field.fallen)), field.fallen)

    @staticmethod
    def post(field, home):
        """站位 home 离人几米、要往右转多少度。"""
        return lambda: (math.dist(home, field.at), (math.degrees(math.atan2(home[0] - field.at[0], home[1] - field.at[1])) - field.yaw + 180) % 360 - 180)

    def test_goes_back_once_when_it_has_wandered_off(self):
        """老样子（QUIT_S 填 math.inf）：追着打着，人离站位二十几米了，说打完以前，走回去再看一圈，只补这一回。只数够了的、本来就在站位跟前的，不用回去。"""
        self.enterContext(patch.object(play, "QUIT_S", math.inf))
        for mobs, count, blow, fell, goes in (([(0, 9), (-2, -6)], 2, 50., 2, True), ([(0, 9)], 3, 50., 1, True), ([(0, 9)], 1, 100., 1, False)):
            def runs(k, t):                     # 头一只挨了一刀就跑，跑出去十几米
                if k == 0 and field.mobs[0].bar:
                    hit.append(t)
                    return 0, 9 + min(14., 14. * (t - hit[0]))          # 现在贴着它连着挥，跑得慢的第二刀就倒了
            field, rows, hit = self.anyone(*((at, "嘟噜") for at in mobs), blow=blow, strays=runs), [], []
            field.LOCK_M = field.TAG_M = 14.
            field.mobs[0].shown, field.mobs[-1].shown = 1.5, 1.5 if len(mobs) < 2 else 7.           # 先到过站位了，它才冒出来
            end, port = field.play(minutes=1.5, count=count, goals=(self.post(field, (0., 3.)),), diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
            with self.subTest(mobs=mobs, count=count):
                self.assertEqual((fell, goes), (len(field.fallen), len([row for row in rows if "back" in row]) == 1), field.fallen)
                self.assertLess(port.t - port.start, 45.)

    def test_does_not_go_back_after_a_kill(self):
        """打倒过一只以后，不再为没够数走回站位去：十回真记录一只没多打，花了 156 秒。"""
        def runs(k, t):
            if k == 0 and field.mobs[0].bar:
                hit.append(t)
                return 0, 9 + min(14., 14. * (t - hit[0]))
        field, rows, hit = self.anyone(((0, 9), "嘟噜"), blow=50., strays=runs), [], []
        field.LOCK_M = field.TAG_M = 14.
        end, port = field.play(minutes=1.5, count=3, goals=(self.post(field, (0., 3.)),), diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
        self.assertEqual((1, []), (len(field.fallen), [row for row in rows if "back" in row]))

    def test_walked_the_wrong_way_after_landing(self):
        """16:43 那趟第 4、8、12 场：落地头几步朝反了走，两秒后当「到了」，转一圈没有，站着等八秒，再转一圈，才往回走。离站位十几米的，转一圈没有就马上走回去，也不说「没有」。"""
        for wrong in (0., None):                # 头五秒说反了、说不知道往哪边，后来箭头认出来了
            field = self.anyone(((0, 15), "嘟噜"), yaw=180.)
            field.LOCK_M = field.TAG_M = 12.
            true = self.post(field, (0., 12.))
            one, port = field.play(run=False, count=1, goals=(lambda: (true()[0], wrong if field.t < 5. else true()[1]),))
            while not one.sight() and field.t < 40.:
                one.scout(.1)
                self.assertFalse(one.empty)
            self.assertLess(field.t, 14., wrong)

    def test_finding_out_late_that_it_walked_away_is_not_being_stuck(self):
        """走着走着才知道走反了：掉头，不是让石头卡住了（横着挪），也不是「到了」。一直不知道朝哪边、可越走越远的，也掉头。"""
        for late in (2.6, 99.):
            field, rows = self.anyone(((0, 26), "嘟噜"), yaw=170.), []
            field.LOCK_M = field.TAG_M = 8.
            true, known = self.post(field, (0., 24.)), {}

            def goal():
                if known.setdefault("walk", field.t if field.at != (0., 0.) else None) is None:
                    del known["walk"]
                return true()[0], true()[1] if "walk" in known and field.t - known["walk"] >= late else None
            one, port = field.play(run=False, count=1, goals=(goal,), diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
            self.upto(one, 12.)
            with self.subTest(late=late):
                self.assertEqual([], [row for row in rows if "stuck" in row])
                self.assertFalse([row for row in rows if "arrived" in row and row["arrived"] > 5.])
                self.assertGreater(field.at[1], 10.)

    def test_does_not_go_after_another_group(self):
        """16:35 那趟第 1 场，锁定跳到河边别的群那只身上，人一路追过去，离站位二十五米；打倒的那只还算进了这一群的只数。离站位超过十五米的，解开，不追；站位跟前的别种照打。
        已经在跟前的照打，记进总数，可不抵这一群的只数。"""
        for far, name, spots, hit in (((2, 34), "加多利", False, False), ((3, 13), "加多利", False, True), ((1, 25), "加多利", True, False), ((1, 25), "加多利", False, True)):         # 只给了站位的放宽五米
            field = self.anyone(((0, 9), "嘟噜"), (far, name), jumps=True)
            home = self.post(field, (0., 8.)),
            end, port = field.play(minutes=1., count=2, goals=home, homes=home * spots, clear=lambda way, metres: True)
            with self.subTest(far=far, spots=spots):
                self.assertEqual(hit, name in {mob.name for _, mob in field.hits}, field.fallen)
                self.assertLess(math.dist(field.at, (0., 8.)), 25. if hit else 17.)
                self.assertLess(port.t - port.start, 30.)
        field = self.anyone(((0, 9), "嘟噜"))                 # 刚落地，镜头朝哪边报错了一百三十度：明明是朝刷新点走，不能当成走远了
        field.at, true = (0., -8.), self.post(field, (0., 10.))
        wrong = lambda: (true()[0], true()[1] + 130.)
        end, port = field.play(minutes=1., count=1, homes=(wrong,))
        self.assertEqual((1, 0), (len(field.fallen), field.one.shunned))
        field = self.anyone(((0, 9), "嘟噜"), ((0, 27), "加多利"), ((-5, 6), "嘟噜"))
        field.at, field.mobs[2].shown = (0., 24.), 9.               # 人站在外头，跟前就有一只
        one, port = field.play(run=False, count=2, goals=(self.post(field, (0., 5.)),))
        self.upto(one, 30., .3)
        self.assertEqual(["加多利", "嘟噜", "嘟噜"], [name for _, name in field.fallen], one.end)
        self.assertEqual((3, 1), (one.tally.kills, one.foreign))

    def test_one_much_stronger_than_us_is_left_alone(self):
        """普通的都打，可旁边混着一只高二十级的：绕开它，别的照打，它被惊动了也不碰，打完跑开。只读到过一遍的先等等，可能读错了；全都强得多的，不打。"""
        class Levels(Eyes):
            def label(self, frame, tag, ocr):
                text = super().label(frame, tag, ocr)[1]
                return 29 if text == "加多利" else 9, text
        for mobs, why, fell in (([((0, 9), "嘟噜"), ((-2, 11), "嘟噜"), ((3, 12), "加多利")], "won", 2), ([((3, 12), "加多利")], "strong", 0)):
            field = self.anyone(*mobs)
            with patch.dict(globals(), Eyes=Levels):
                end, port = field.play(minutes=1., count=len(mobs), level=10, clear=lambda way, metres: True)
            with self.subTest(mobs=mobs):
                self.assertEqual((why, fell), (end.why, len(field.fallen)), end)
                self.assertNotIn("加多利", {mob.name for _, mob in field.hits})
        one = heads.Heads(heads.Names(("嘟噜",), ("嘟噜",), anyone=True))
        one.limit = 25
        for k, (level, want) in enumerate(((9, True), (29, None), (9, True), (29, None), (29, False))):
            one.take(frame := dict(tags=(((900, 380), "嘟噜"),), plate_level=level), 1. + 3 * k, Eyes())
            one.all[0].read_at = -math.inf
            one.take(frame, 1.1 + 3 * k, Eyes())
            one.read(Eyes(), None)
            self.assertIs(want, one.mine(one.all[0]), k)

    def test_one_let_go_and_felled_later_counts_once(self):
        """16:43 那趟第 6 场，只看到过一只：太高放过了，后来降下来打倒了，放过算一只、打倒又算一只，两只的群就「够数」走了。"""
        field = self.anyone(((0, 8), "嘟噜"), flies={0: lambda t: 3. if t < 4. else 9. if t < 6. else 0.})          # 飞出画面一阵，回来像是新的一只
        end, port = field.play(minutes=1.5, count=2, clear=lambda way, metres: True)
        self.assertEqual((1, 0), (len(field.fallen), field.one._waived()), end)
        self.assertGreater(port.t - port.start - field.fallen[0][0], 2.5, "还差一只，得转一圈找")

    def test_half_of_a_rare_name_is_kept_off_even_when_anyone_will_do(self):
        """普通的都打的时候，拿来比的是全部种类，「彩」「闪」也在别的种类名字里（森彩灵蝶、闪闪萤）：只认出一半的「彩嘟噜」不能当成嘟噜。旁边那只照打，它被惊动、顶上血条了也不碰。"""
        field = self.anyone(((1, 9), "嘟噜"), ((-4, 10), "菇噜噜"), misread=lambda t, text: "彩嘟噜" if text == "嘟噜" else text)
        end, port = field.play(minutes=.6, count=2, clear=lambda way, metres: True)
        self.assertEqual({"菇噜噜"}, {mob.name for _, mob in field.hits}, end)

    def test_a_name_read_again_as_somebody_else_stops_the_feet(self):
        """认清过，才敢在重认的时候接着走；重认下来是别的种类，当场站住，一下不打。"""
        field = Meadow(((0, 16), "嘟噜"), misread=lambda t, text: "加多利" if t > .5 else text)
        one, port = field.play(run=False, count=1)
        self.upto(one, 4.)
        self.assertEqual([], port.strikes())
        walked = [t for t, way, name in port.sent if name == "forward"]
        self.assertTrue(walked and walked[-1] < 1.6, port.sent)

    def test_walks_while_the_lock_takes_hold(self):
        """旁边只有要打的：按下锁定就走，镜头转、名字重认的时候也不停脚；挥刀照旧要看清两秒、名字认清。混着别的种类的，照旧站着等锁上。"""
        for others, soon in ((), True), ((((5, 12), "加多利"),), False):
            field = Meadow(((3, 14), "嘟噜"), *others)
            one, port = field.play(run=False, count=1)
            self.upto(one, 2.4)
            lock = port.pressed("target")[0][0]
            with self.subTest(soon=soon):
                self.assertEqual(soon, any(lock - .1 <= t <= lock + .3 for t, _ in port.pressed("forward")), port.sent)
                self.assertEqual([], [t for t in port.strikes() if t < 2.])
                stops = [t for t, way, name in port.sent if (way, name) == ("up", "forward") and lock < t < lock + 1.]
                self.assertEqual([] if soon else stops, stops)

    def test_a_star_missed_for_one_look_does_not_stop_the_feet(self):
        """走着走着星有一眼没认出来（实机一趟 29 次，每次白停四成秒）：还没对它挥过刀，不会是倒了，接着走。挥过刀的照旧站住。"""
        for struck in (False, True):
            field = Meadow(((0, 17), "嘟噜"))
            one, port = field.play(run=False, count=1)
            show = port.scene
            port.scene = lambda t: ({**show(t)[0], "star": None}, True) if 2.1 < t < 2.22 else show(t)
            self.upto(one, 2., .05)
            if struck:
                one.fingers.last["attack"], one.fingers.count = port.t - .1, one.fingers.count + 1
            self.upto(one, 2.4, .05)
            with self.subTest(struck=struck):
                self.assertEqual(struck, bool([t for t, way, name in port.sent if (way, name) == ("up", "forward") and 2.05 < t < 2.4]), port.sent)

    def test_a_dash_first_when_it_is_far(self):
        """锁着、离它六米以上：闪着跑过去，闪一下 1.6 秒走 11.8 米，不闪 5.8 米（实机）。前面有坎有水、说不准、混着别的种类、只剩一格闪避、离得近的都不闪。"""
        fine = lambda way, metres: True
        for case, want, mobs, clear, dodge in (
                ("远", 1, [((0, 16), "嘟噜")], fine, 3), ("近", 0, [((0, 6), "嘟噜")], fine, 3), ("有坎", 0, [((0, 16), "嘟噜")], lambda way, metres: metres < 5, 3),
                ("不知道前面怎么样", 0, [((0, 16), "嘟噜")], None, 3), ("只剩一格", 0, [((0, 16), "嘟噜")], fine, 1), ("混着别的", 0, [((0, 16), "嘟噜"), ((3, 17), "加多利")], fine, 3)):
            field = Meadow(*mobs)
            show = field.port.scene
            field.port.scene = lambda t: ({**show(t)[0], "dodge": dodge}, True)
            end, port = field.play(minutes=1., count=1, clear=clear)
            with self.subTest(case):
                self.assertEqual(want, min(1, len(port.pressed("dodge"))))
                self.assertLessEqual(len(port.pressed("dodge")), 3)
                self.assertEqual(("won", 1), (end.why, end.kills))
                for t, _ in port.pressed("dodge"):
                    self.assertTrue(any(way == "down" and name == "forward" and when < t for when, way, name in port.sent), "先按住往前，再点闪避：和实机试的一样")

    # ---- 照主人的打法改（2026-12-26）：不够近不挥 ----

    def measured(self, field):
        """每一刀挥出去的时候，离最近的那只几米。"""
        touch, self.far = field.port.touched, []

        def touched(name, t, down):
            if name == "attack" and down:
                field.advance(t)
                self.far.append(min((math.dist(mob.at, field.at) for mob in field.mobs if mob.hp > 0 and mob.shown <= t), default=99.))
            touch(name, t, down)
        field.port.touched = touched
        return field

    def test_does_not_swing_at_a_small_plate(self):
        """四趟真记录：名牌 1 倍以下的刀空了 73%。刀只够三米：走到名牌放大了才挥。"""
        for at in ((0, 9), (4, 12), (-6, 15)):
            field = self.measured(self.anyone((at, "嘟噜"), ((at[0] + 5, at[1] + 4), "嘟噜")))
            field.HIT_M = 3.
            end, _ = field.play(minutes=1., count=2, clear=lambda way, metres: True)
            with self.subTest(at=at):
                self.assertEqual(("won", 2), (end.why, len(field.fallen)), end)
                self.assertLess(max(self.far), 3.4, "隔着老远不挥")
                self.assertLessEqual(field.wasted, 1)

    def test_a_second_go_is_measured_too(self):
        """挥了几刀没打着、再走近的，以前就不查远近了：它一直往后退，一直在三米多外空挥。"""
        field = self.measured(self.anyone(((0, 6), "嘟噜"), strays=lambda k, t: (0., 6. + 1.2 * max(0., min(t, 9.) - 3.))))
        field.HIT_M = 2.6
        end, _ = field.play(minutes=1., count=1, clear=lambda way, metres: True)
        self.assertEqual(("won", 1), (end.why, len(field.fallen)), end)
        self.assertLess(sum(far > 3.4 for far in self.far), 2, self.far)

    def test_a_plate_that_never_grows_is_swung_at_all_the_same(self):
        """前面顶着石头、名牌一直认成小的：多走两秒就照旧挥，不能一直走下去。"""
        field = self.anyone(((0, 9), "嘟噜"))
        field.PLATE = 3.
        end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True)
        self.assertEqual(("won", 1), (end.why, len(field.fallen)), end)
        self.assertLess(port.strikes()[0], 7.)

    # ---- 边冲边打 ----

    @staticmethod
    def walking(port, t, way="forward"):
        """这一刻按没按着往前。"""
        return sum(1 if what == "down" else -1 for when, what, name in port.sent if name == way and when <= t) > 0

    def test_swings_without_letting_go_of_forward(self):
        """头几刀它还隔着两三米：按着往前挥，不是走到了、站住、再挥。前面有坎的站住挥；贴着了的也不再往前顶。"""
        for clear, on, size, moves in ((lambda way, metres: True, True, 1.12, True), (lambda way, metres: metres > 2.5, True, 1.12, False), (lambda way, metres: True, False, 1.12, False),
                                       (lambda way, metres: True, True, 1.35, False)):
            port = Desk(still_shown(tags=(((960, 340), "嘟噜", size),), star=(960, 480)))
            with patch.object(play, "PUSH", on), patch.object(play, "LOOK_ON", False):
                play.Play(port, minutes=.06, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True), clear=clear).run()
            first = port.strikes()[0]
            blows = [t for t in port.strikes()[1:] if t < first + 1.3]
            with self.subTest(on=on, size=size, moves=moves):
                self.assertGreaterEqual(len(blows), 2)
                self.assertEqual([moves] * len(blows), [self.walking(port, t) for t in blows], port.sent)

    def test_dashes_again_and_again_when_it_is_far(self):
        """离得远，隔零点六秒闪一下；留一格躲招；还在等着看有没有特殊奇波、走过去正好赶得上的不闪。"""
        for far, stock, least, most in ((17, 3, 1, 3), (17, 2, 1, 3), (17, 1, 0, 0), (6, 3, 0, 0)):
            field = self.anyone(((0, far), "嘟噜"), strays=lambda k, t, far=far: (0., far + (5. * max(0., t - 2.5) if far > 9 else 0.) * (t < 6) + (17.5 if t >= 6 and far > 9 else 0.)))
            show = field.port.scene
            field.port.scene = lambda t: ({**show(t)[0], "dodge": stock}, True)
            end, port = field.play(minutes=.7, count=1, clear=lambda way, metres: True)
            times = [t for t, _ in port.pressed("dodge")]
            with self.subTest(far=far, stock=stock):
                self.assertTrue(least <= len(times), times)
                self.assertTrue(most or not times, times)
                self.assertTrue(all(b - a >= play.RUSH_S - .03 for a, b in zip(times, times[1:])), times)
                self.assertTrue(all(self.walking(port, t) for t in times))

    def test_goes_on_to_the_next_one_at_once(self):
        """倒了一只，正前方还有一只早就看清了的：等锁定换过去的那半秒接着往前走，不站着。"""
        for onward in (True, False):
            field = self.anyone(((0, 7), "嘟噜"), ((0, 15), "嘟噜"), jumps=True, dark=.8, wakes=9.)
            with patch.object(play, "ONWARD", onward):
                end, port = field.play(minutes=1., count=2, clear=lambda way, metres: True)
            fell = field.fallen[0][0]
            with self.subTest(onward=onward):
                self.assertEqual(("won", 2), (end.why, len(field.fallen)), end)
                self.assertEqual(onward, sum(self.walking(port, fell + k / 20) for k in range(6, 15)) > 4, port.sent)

    def test_turns_straight_back_to_the_one_it_saw(self):
        """倒了一只，眼前空了，右边刚才看清过一只：直接转过去，不等一秒多，也不一面一面地转。"""
        field = self.anyone(((0, 7), "嘟噜"), ((8, 8), "嘟噜"), wakes=99.)
        end, port = field.play(minutes=1., count=2, clear=lambda way, metres: True)
        self.assertEqual(("won", 2), (end.why, len(field.fallen)), end)
        fell = field.fallen[0][0]
        at, way = next((t, way) for t, way in port.turned if t > fell)
        self.assertLess(at - fell, 1.2)
        self.assertGreater(way, 20.)
        self.assertLess(field.fallen[1][0] - fell, 6.)

    # ---- 边跑边认 ----

    def test_walks_up_while_it_makes_sure(self):
        """等那两秒的时候走着等：看够的时候正好在跟前。等满以前一刀不挥；眼前像有特殊奇波的，当场站住。"""
        for on in (True, False):
            field = self.anyone(((0, 8), "嘟噜"))
            field.HIT_M, where = 3., {}
            show = field.port.scene
            field.port.scene = lambda t: (where.setdefault(round(t, 2), math.dist(field.at, field.mobs[0].at)), show(t))[1]
            with patch.object(play, "LOOK_ON", on), patch.object(play, "NIGH", play.NIGH * on):
                end, port = field.play(minutes=.7, count=1, clear=lambda way, metres: True, watch=quiet())
            with self.subTest(on=on):
                self.assertEqual(("won", 1), (end.why, len(field.fallen)), end)
                self.assertGreaterEqual(port.strikes()[0], 2.)
                close = min(far for t, far in where.items() if t < 2.)
                self.assertTrue(close < 2.6 if on else close > 2.6, close)
        field = self.anyone(((0, 12), "嘟噜"))
        end, port = field.play(minutes=.7, count=1, clear=lambda way, metres: True, watch=Watch(lambda t: play.MAYBE if 1. <= t < 1.7 else play.NONE))
        self.assertEqual([], [k for k in range(5) if self.walking(port, 1.25 + k * .1)], "像有的时候站着")
        self.assertEqual("won", end.why)

    def test_one_that_pops_up_on_the_way_is_never_struck(self):
        """走着等的路上、到了跟前，旁边冒出来一只特殊的，SPECIAL 那行字晚一点才有：一下都不打它。"""
        for when, at, late in itertools.product((1.2, 2., 3.), ((1, 8), (-3, 6), (0, 4)), (0., .6)):
            field = self.anyone(((0, 9), "嘟噜"), (at, "嘟噜"), blow=55.)
            field.mobs[1].rare, field.mobs[1].shown = True, when
            show = field.port.scene
            field.port.scene = lambda t: ({**(row := show(t)[0]), "rare": row["rare"] if t >= when + late else ()}, True)
            end, port = field.play(minutes=.6, count=2, clear=lambda way, metres: True, watch=quiet(lambda t: t >= when + 1.4 and not any(mob.bar for mob in field.mobs)))
            with self.subTest(when=when, at=at, late=late):
                self.assertEqual([], [t for t, mob in field.hits if mob is field.mobs[1]])

    def test_the_wait_goes_back_to_where_it_was(self):
        look = quiet()
        for t in range(100, 104):
            look.glance(None, float(t))
        look.again(102.5)
        self.assertEqual(.5, look.clear_for(103.))
        look.settle(-math.inf)
        self.assertEqual(3., look.clear_for(103.))
        look.written(103.2, ("字", None, None, None))
        self.assertEqual({"字": 103.2}, look.firsts())

    def test_looks_from_beyond_nine_metres_do_not_count(self):
        """十来米外、顶着血条的，头上本来就不写 SPECIAL：看多少眼都不算；走进来从零数起。以前十二米外看满十八眼就挥。"""
        size = lambda metres: play.BADGE / (metres + play.BOOM_M)
        for far, counts in ((8.5, True), (10., False)):
            port = Desk(still_shown(foes=(foe(size=size(far)),), dodge=0))
            one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True))
            one.scout(1.5)
            row, = one.tally.rows
            with self.subTest(far=far):
                self.assertEqual((counts, not counts), (row.clean > 5, row.dim > 5))

    # ---- 旁边有别的奇波 ----

    def test_a_bystander_does_not_start_the_wait_again(self):
        """单子外的在远处一只一只露出来：名字认准、看清没有 SPECIAL 的，不为它们重新等两秒。凑到跟前的照旧。"""
        first = {}
        for aside in (True, False):
            field = self.listed(((0, 8), "嘟噜"), *(((-5 + 2 * k, 14), "菇噜噜") for k in range(6)), big=())
            for k, mob in enumerate(field.mobs[1:]):
                mob.shown = .6 + .5 * k
            with patch.object(play, "ASIDE", aside):
                end, port = field.play(minutes=.7, count=1, clear=lambda way, metres: True, watch=quiet())
            first[aside] = port.strikes()[0]
            self.assertEqual("嘟噜", field.hits[0][1].name)
        self.assertGreaterEqual(first[True], 2.)
        self.assertLess(first[True], first[False] - .8, first)

    def test_a_special_bystander_still_stops_everything(self):
        """站在旁边的那只是特殊的，名字又没写出来：看到 SPECIAL 就停手，一下不碰。"""
        for late in (0., .5):
            field = self.listed(((0, 8), "嘟噜"), ((1.5, 10), "菇噜噜"), big=())
            field.mobs[1].rare, field.mobs[1].shown = True, 1.
            show = field.port.scene
            field.port.scene = lambda t: ({**(row := show(t)[0]), "rare": row["rare"] if t >= 1. + late else ()}, True)
            end, port = field.play(minutes=.6, count=1, clear=lambda way, metres: True, watch=quiet())
            with self.subTest(late=late):
                self.assertEqual(("special", []), (end.why, [t for t, mob in field.hits if mob.rare]))

    @patch.object(play, "ASIDE", True)
    def test_the_listed_one_comes_first(self):
        """单子外的小怪顶着血条：单子上的离得更近的先打；它贴到身上的，顺手打掉。"""
        field = self.listed(((0, 9), "嘟噜"), ((-3, 16), "菇噜噜"), ((3, 11), "嘟噜"), big=(), blow=50., jumps=True)
        field.BADGE = play.BADGE
        field.mobs[1].stirred, field.mobs[1].at = 1.2, (-3, 13)
        end, port = field.play(minutes=.7, count=2, clear=lambda way, metres: True)
        self.assertEqual("won", end.why)
        self.assertEqual(["嘟噜"] * 4, [mob.name for _, mob in field.hits][:4], "两只单子上的都倒了，才轮得到它")
        chase = lambda k, t: (field.at[0] + .5, field.at[1] + 1.4) if k == 1 and t > 3. else None
        field = self.listed(((0, 9), "嘟噜"), ((-3, 7), "菇噜噜"), big=(), blow=50., jumps=True, strays=chase)
        field.BADGE = play.BADGE
        field.mobs[1].stirred = 1.2
        end, port = field.play(minutes=.7, count=1, clear=lambda way, metres: True)
        self.assertEqual("won", end.why)
        self.assertIn("嘟噜", [name for _, name in field.fallen], "单子上的照样打倒")

    # ---- 对照里打到过特殊奇波的几种摆法 ----

    def test_one_that_pops_up_beside_the_blade_waits_two_seconds(self):
        """打起来以后，就在跟前刚冒出来的名牌也等满两秒；远处的认出名字、看清 3 眼就行，不耽误。"""
        for size, held_up in ((1.35, True), (.8, False)):
            port = Desk(lambda t, size=size: (dict(foes=(foe(hp=100 - 2 * t, locked=True, star=(960, 520)),), tags=(((1160, 330), "嘟噜", size),) if t >= 5. else ()), True))
            play.Play(port, minutes=.16, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True)).run()
            with self.subTest(size=size):
                self.assertTrue([t for t in port.strikes() if 4.5 < t < 5.])
                self.assertEqual(held_up, not [t for t in port.strikes() if 5.9 < t < 6.9])
                self.assertTrue([t for t in port.strikes() if 7.2 < t < 8.5])

    def test_what_comes_up_where_one_just_fell_is_new(self):
        """刚挨过刀、多半倒了的那块名牌，漏看过一眼又在原处冒出来：露面时刻、名字、看过几眼都从头算。只是漏看一眼、没挨过刀的，还是它。"""
        for fell in (True, False):
            one = heads.Heads(heads.Names(self.KINDS, self.KINDS, anyone=True))
            here, reader = dict(tags=(((960, 340), "嘟噜"),)), Eyes()
            for t in (1., 1.12, 1.24, 1.36):
                one.take(here, t, reader)
                one.read(reader, None)
            old, = one.all
            self.assertEqual((1., True), (old.born, old.told))
            one.take(dict(tags=()), 1.48, reader)
            one.fallen = old if fell else None
            one.take(here, 1.6, reader)
            with self.subTest(fell=fell):
                self.assertEqual((1.6, False, 1) if fell else (1., True, 5), (one.all[0].born, one.all[0].told, one.all[0].clean))

    def test_what_comes_up_where_its_neighbour_fell_is_new(self):
        """一刀会带到旁边的：锁着的倒了，旁边那只也跟着倒了，我们不知道。那以后它那里又冒出来一块名牌：就在刀口边上的当新来的；站得远、刀带不到的还是它。"""
        for size, new in ((1.35, True), (.8, False)):
            one, reader = heads.Heads(heads.Names(self.KINDS, self.KINDS, anyone=True)), Eyes()
            both = dict(tags=(((760, 340), "嘟噜", 1.35), ((1160, 340), "嘟噜", size)))
            for t in (1., 1.12, 1.24, 1.36):
                one.take(both, t, reader)
                one.read(reader, None)
                one.take(both, t + .06, reader)
                one.read(reader, None)
            one.stirred_at, one.fallen = 1.38, min(one.all, key=lambda head: head.x)
            one.take(dict(tags=()), 1.6, reader)
            one.take(dict(tags=(((1160, 340), "嘟噜", size),)), 1.8, reader)
            head = max(one.all, key=lambda head: head.x)
            with self.subTest(size=size):
                self.assertEqual((1.8, False, 1) if new else (1., True), (head.born, head.told, head.clean)[:3 if new else 2])

    def test_one_seen_for_a_moment_behind_a_bar_is_waited_for(self):
        """名牌只露了一两眼，就让前面那只的血条盖住了：它还在那里，也等到露面两秒再挥。以前 0.9 秒没看到就当它不在了。"""
        port = Desk(lambda t: (dict(foes=(foe(hp=100 - 2 * t, locked=True, star=(960, 520)),), tags=(((1100, 330), "嘟噜", .9),) if 5. <= t < 5.2 else ()), True))
        play.Play(port, minutes=.16, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True)).run()
        self.assertTrue([t for t in port.strikes() if 4.5 < t < 5.])
        self.assertEqual([], [t for t in port.strikes() if 5.3 < t < 6.9])
        self.assertTrue([t for t in port.strikes() if 7. < t < 8.5])

    def test_the_camera_turning_is_not_the_plate_moving(self):
        """漏看过一眼，再露出来在画面上挪了一大截：是我们自己把镜头转过去的，露面时刻、名字不重来（以前照画面上的像素比，一转就白等两秒）；镜头没动、它自己挪了那么远的，当新来的。"""
        side = lambda degrees: 960 + 960 * math.tan(math.radians(degrees))
        for turned in (True, False):
            one, reader = heads.Heads(heads.Names(self.KINDS, self.KINDS, anyone=True)), Eyes()
            for t in (1., 1.12, 1.24, 1.36):
                one.take(dict(tags=(((side(12), 340), "嘟噜"),)), t, reader)
                one.read(reader, None)
            old, = one.all
            if turned:
                one.turning(1.4)
                one.turned(12., 1.45)
            one.take(dict(tags=()), 1.56, reader)
            one.take(dict(tags=(((side(0 if turned else 1.), 340), "嘟噜"),)), 1.7, reader)
            with self.subTest(turned=turned):
                self.assertEqual((1., True) if turned else (1.7, False), (one.all[-1].born, one.all[-1].told))

    def test_a_bar_beside_the_blade_waits_two_seconds(self):
        """顶着血条、就在跟前刚冒出来的：十八眼一秒就看满了，也要等到露面两秒，头上那行字可能晚一会儿才有。远处的照旧看够眼数就行。"""
        size = lambda metres: play.BADGE / (metres + play.BOOM_M)
        for far, held_up in ((3., True), (7., False)):
            def scene(t, far=far):
                late = (foe(size=size(far), x=1250),) if t >= 5. else ()
                return dict(foes=(foe(size=size(2.), hp=100 - 2 * t, locked=True, star=(960, 520)), *late)), True
            port = Desk(scene)
            play.Play(port, minutes=.16, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True)).run()
            with self.subTest(far=far):
                self.assertTrue([t for t in port.strikes() if 4.5 < t < 5.])
                self.assertEqual(held_up, not [t for t in port.strikes() if 5.3 < t < 6.95])
                self.assertTrue([t for t in port.strikes() if 7. < t < 8.5])

    def test_the_two_seconds_go_on_after_the_fight(self):
        """打着的时候跟前冒出来一块名牌，不满两秒血条就没了：算打完了，剩下的那点时间照样等满。以前一打完就不数了。"""
        def scene(t):
            foes = (foe(hp=max(1., 100 - 20 * t), locked=True, star=(960, 520)),) if t < 5. else ()
            return dict(foes=foes, tags=(((1000, 330), "嘟噜", 1.35),) if t >= 4.9 else (), star=(1000, 520) if t >= 5.3 else None, in_battle=bool(foes)), True
        port = Desk(scene)
        one = play.Play(port, minutes=.2, seed=1, lookout=quiet(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True))
        one.run()
        self.assertTrue([t for t in port.strikes() if t < 5.])
        self.assertEqual([], [t for t in port.strikes() if 5.1 < t < 6.9])
        self.assertTrue([t for t in port.strikes() if t > 6.9], "等满了照样打")

    def test_a_bystander_within_reach_is_waited_for(self):
        """站在旁边的单子外的，名牌到了 1 倍，刀就可能带得到：不再当成「旁边的」放过。"""
        one = play.Play(Desk(still_shown()), seed=1, lookout=Watch(), reader=Eyes())
        with patch.object(one.heads, "extra", lambda head: True), patch.object(one.heads, "mine", lambda head: True), patch.object(one, "_vetted", lambda head: True), patch.object(play, "ASIDE", True):
            self.assertEqual([True, False, False], [one._bystander(heads.Head(0., 960., 300., 1., 1., size=size)) for size in (.9, 1., 1.12)])

    def test_no_blow_while_letters_stand_where_a_bar_was(self):
        """血条不见了一阵，那里还有字：可能是原地刚冒出来的一只，那一会儿不挥。"""
        for letters in (True, False):
            def scene(t, letters=letters):
                gone = 5. <= t < 5.95
                foes = (foe(size=30., hp=100 - 2 * t, locked=True, star=(960, 520)), *(() if gone else (foe(size=17., x=1250, hp=60.),)))
                return dict(foes=foes, tags=(((1240, 385), "", 1.),) if gone and letters else ()), True
            port = Desk(scene)
            play.Play(port, minutes=.14, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True)).run()
            with self.subTest(letters=letters):
                self.assertTrue([t for t in port.strikes() if 4.3 < t < 5.])
                self.assertEqual(not letters, bool([t for t in port.strikes() if 5.5 < t < 5.95]))
                self.assertTrue([t for t in port.strikes() if t > 6.3])

    def test_no_more_blows_where_the_last_of_it_went(self):
        """剩一成血、看不见以后又挨了一刀：一刀够打掉的，当它倒了，不再挥，原地可能马上冒出来一只。一刀打不掉的照旧接着打。"""
        for smash, spent in ((45., True), (6., False)):
            count = play.Tally()
            for k, hp in enumerate((100., 100., 55., 55., 10., 10.)):
                count.take((foe(hp=hp),), 1. + .11 * k, blow=1.4, hands=1.4)
            count.rows[0].aimed = 1.55
            count.take((), 1.77, blow=1.6, hands=1.6)
            with self.subTest(smash=smash):
                self.assertTrue(count.faint(1.77))
                self.assertEqual((spent, False), (count.spent(1.77, 1.6, smash), count.spent(1.77, 1.4, smash)))

    def test_stops_for_a_moment_when_the_camera_cannot_keep_up(self):
        """跑到跟前、它一下偏到旁边：停半秒等镜头转过来，不绕着它转圈。远的不停。"""
        one = play.Play(Desk(still_shown()), seed=1, lookout=Watch(), reader=Eyes())
        self.assertFalse(one._askew(30., 8., 100.))
        self.assertTrue(one._askew(30., 2., 100.))
        self.assertTrue(one._askew(5., 2., 100.4))
        self.assertFalse(one._askew(5., 2., 100.6))

    # ---- 几处小改 ----

    def test_a_dip_that_bounces_back_is_not_a_hit(self):
        """水面反光把血读低了两眼又弹回去：不算打着了。真掉下去的，站住半秒才算；数倒了几只的那几样当场记。"""
        for case, low, back, want in (("弹回去", 30., True, False), ("真的", 60., False, True)):
            count = play.Tally()
            for k in range(12):
                hp = low if k >= 3 and not (back and k >= 6) else 100.
                count.take((foe(hp=hp),), 1. + .11 * k, blow=1.2, hands=1.2)
                if k == 5:
                    self.assertEqual((-math.inf, True), (count.hurt_at, count.rows[0].since is not None), case)
            with self.subTest(case):
                self.assertEqual(want, count.hurt_at > 0)

    def test_really_walks_up_when_nothing_lands(self):
        """顶着血条、圆标早就够大，打了三秒一滴血没掉：往前真走半秒多再打。前面有坎的不走。"""
        for clear, moves in ((lambda way, metres: True, True), (lambda way, metres: False, False)):
            port = Desk(still_shown(foes=(foe(size=30., locked=True, star=(960, 520)),), star=None))
            play.Play(port, minutes=.2, seed=1, lookout=Watch(), reader=Eyes(), clear=clear).run()
            began = [t for t, _ in port.pressed("forward") if t < 10.]
            with self.subTest(moves=moves):
                self.assertEqual(moves, bool(began))
                if moves:
                    ended = next(t for t, way, name in port.sent if (way, name) == ("up", "forward") and t > began[0])
                    self.assertTrue(.5 < ended - began[0] < 1.2, ended - began[0])
                    self.assertTrue([t for t in port.strikes() if t > ended], "走完接着打")

    def test_leaves_the_camera_alone_where_the_lock_parks_it(self):
        """锁着的血条停在偏十五度，隔一眼认不出星：不推镜头。偏得更多的、很久没亮过星的照推。"""
        side = lambda degrees: 960 + 960 * math.tan(math.radians(degrees))
        for degrees, blinks, turns in ((15., True, False), (28., True, True), (15., False, True)):
            def scene(t, x=side(degrees), blinks=blinks):
                lit = blinks and int(t / .11) % 3 != 2
                return dict(foes=(foe(size=30., x=x, hp=100 - 2 * t, locked=lit, star=(x, 520) if lit else None),)), True
            port = Desk(scene)
            play.Play(port, minutes=.1, seed=1, lookout=Watch(), reader=Eyes()).run()
            with self.subTest(degrees=degrees, blinks=blinks):
                self.assertEqual(turns, bool([t for t, _ in port.turned if t < 5.]), port.turned)

    def test_too_high_from_far_away_is_looked_into_first(self):
        """隔着六米以上说它太高，前面又走不过去：不站着等八秒，两秒就先放下，去打别的。"""
        high = lambda t: 1.6
        for on in (True, False):
            field, rows = self.anyone(((0, 11), "嘟噜"), ((-9, 5), "嘟噜"), flies={0: high}), []
            clear = lambda way, metres, field=field: math.cos(math.radians(field.yaw + way)) < .8           # 正前方有水
            with patch.object(play, "FAR_UP", on):
                end, port = field.play(minutes=1., count=2, clear=clear)
            with self.subTest(on=on):
                self.assertIn(end.why, ("won", "high", "miss", "stuck"))
                if on:
                    self.assertLess(port.t - port.start, 49.)

    def test_put_down_soon_and_looked_at_once_more(self):
        """到了跟前还太高：两秒就先放下，不站着等八秒；走以前转过去再看它一眼，降下来了就打，还高就走。每一只只再看一回。"""
        for down, kills in ((math.inf, 0), (5.5, 1)):
            field, rows = self.anyone(((0, 9), "嘟噜"), flies={0: lambda t, down=down: 3. if t < down else .3}), []
            end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True, diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
            with self.subTest(down=down):
                self.assertEqual(kills, len(field.fallen), (end, field.fallen))
                put, = [row["t"] for row in rows if "later" in row]
                self.assertLess(put, 8.)
                self.assertEqual(1, len([row for row in rows if "again" in row]))
                self.assertEqual(0, field.wasted)
                self.assertLess(port.t - port.start, 16.)

    def test_one_seen_up_high_is_not_forgotten(self):
        """走近以后飞着的那只从画面上边出去了，转多少圈都看不到：只数没够，走以前转过去、退两步再看它一眼，降下来了就打。"""
        for rear, kills in ((play.REAR, 2), (0., 1)):
            field = self.anyone(((-4.4, 7.2), "嘟噜"), ((.8, 10.3), "嘟噜"), flies={1: lambda t: max(0., min(3.4, 3.4 - (t - 7.) * .8))})
            with patch.object(play, "REAR", rear):
                end, port = field.play(minutes=1., count=2, clear=lambda way, metres: True)
            with self.subTest(rear=rear):
                self.assertEqual(kills, len(field.fallen), (end, field.fallen))
                self.assertLess(port.t - port.start, 25.)

    def test_the_star_up_a_slope_is_walked_to(self):
        """锁上的那只在二十多米外的坡上：星在画面高处，名牌还看不到。朝它走过去打，不当成飞在头顶（12-28 实机第 1 场）。"""
        for walks, kills in ((play.REMOTE_S, 1), (0., 0)):
            field = self.anyone(((0, 22), "嘟噜"), flies={})
            field.TAG_M = 10.
            field.flies = {0: lambda t, field=field: .3 * max(0., math.dist(field.at, field.mobs[0].at) - 6.)}
            with patch.object(play, "REMOTE_S", walks):
                end, port = field.play(minutes=.6, count=1, clear=lambda way, metres: True)
            with self.subTest(walks=walks):
                self.assertEqual(kills, len(field.fallen), (end, field.at))

    def test_does_not_step_back_into_nowhere(self):
        """背后有坎、说不准的不退，照样转过去看一眼。"""
        field = self.anyone(((-4.4, 7.2), "嘟噜"), ((.8, 10.3), "嘟噜"), flies={1: lambda t: 3.4})
        end, port = field.play(minutes=1., count=2, clear=lambda way, metres: None if abs(way) > 90 else True)
        self.assertEqual([], port.pressed("back"), end)
        self.assertLess(port.t - port.start, 30.)

    def test_leaves_when_nobody_in_reach_shows_up(self):
        """打倒过、没够数，转完一圈没有的：下一个站位在十二米以内的不再去，站在这里就看得到那边。真记录里转过一圈再去下一站的十八回，一只没多打。"""
        for quit_s, most in ((8., 13.), (math.inf, 60.)):
            field = self.anyone(((0, 9), "嘟噜"))
            field.TAG_M = field.LOCK_M = 14.
            with patch.object(play, "QUIT_S", quit_s):
                end, port = field.play(minutes=1.5, count=4, goals=(self.post(field, (0., 8.)), self.post(field, (0., 18.5))), clear=lambda way, metres: True)
            with self.subTest(quit_s=quit_s):
                self.assertEqual(1, len(field.fallen))
                self.assertEqual(quit_s == math.inf, field.at[1] > 13., field.at)
                self.assertLess(port.t - port.start, most)

    def late(self, when, until, *, at=(3., 10.), **more):
        """两只：头一只早就在，第二只第 when 秒才重生出来；知道最晚第 until 秒都该出来了。"""
        field, rows = self.anyone(((0, 9), "嘟噜"), (at, "嘟噜")), []
        field.mobs[1].shown = when
        one, port = field.play(run=False, minutes=1.5, count=2, exact=True, alone=True, scouted=True, pet=True, clear=lambda way, metres: True, late_until=field.port.start + until, lulled=lambda s: rows.append(s),
                               diary=SimpleNamespace(row=lambda **row: None, picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None), **more)
        return field, one, port, rows

    @patch.object(play, "FROM_FIRST", True)
    def test_the_one_that_comes_out_later_is_waited_for(self):
        """每只从自己倒下算十分钟：头一只出来的时候，后面的可能还差十几秒。知道最晚什么时候都该出来了，那以前没找到的不当成漏了、不收场，就地隔一会儿找一圈。"""
        for at in ((3., 10.), (-3., -7.)):          # 冒在眼前的、背后的
            field, one, port, idle = self.late(15., 16., at=at)
            end = one.run()
            with self.subTest(at=at):
                self.assertEqual((2, 2), (len(field.fallen), end.kills), field.fallen)
                self.assertGreater(field.fallen[1][0], 15.)
                self.assertLess(field.fallen[1][0], 25.)
                self.assertGreater(sum(idle), 5., "在跟前等它的几秒报给流程，不算忙着")
        field, one, port, idle = self.late(15., -math.inf)         # 不知道的照旧：找一圈没有就走
        one.run()
        self.assertEqual(1, len(field.fallen))

    @patch.object(play, "FROM_FIRST", True)
    def test_the_wait_has_an_end(self):
        """一直没出来的，过了那一刻照平常走，不多耗；够数的一秒都不等。"""
        field, one, port, idle = self.late(math.inf, 20.)
        end = one.run()
        self.assertEqual((1, 1), (len(field.fallen), end.kills))
        self.assertLess(port.t - port.start, 20. + play.QUIT_S + 6.)
        self.assertGreater(port.t - port.start, 20.)
        field, one, port, idle = self.late(0., 40.)
        one.run()
        self.assertEqual((2, []), (len(field.fallen), [s for s in idle if s > .5]))
        self.assertLess(port.t - port.start, 25.)

    def test_does_not_stand_there_being_bitten(self):
        """等后几只的时候，看不到是谁、却一直在挨咬的，不为它们站着：照不等的那样收场，去跑开。以前要在原地挨满（等三十秒，血从七成掉到两成半）。"""
        took = {}
        for until in (-math.inf, 30.):
            field = self.anyone(((0, 9), "嘟噜"), ((3., 10.), "嘟噜"), elite=(5., (12., 12.)), hides=lambda t: t > 8., bite=2.)
            field.mobs[1].shown, show = math.inf, field.port.scene
            field.port.scene = lambda t, show=show: ({**show(t)[0], "hurt": t > 7.}, True)
            one, port = field.play(run=False, minutes=1.5, count=2, exact=True, alone=True, aloof=True, grand=True, late_until=field.port.start + until, clear=lambda way, metres: True)
            took[until] = one.run().seconds
        self.assertLess(took[30.], took[-math.inf] + 6., took)

    @patch.object(play, "FROM_FIRST", True)
    def test_one_seen_only_now_is_watched_for_two_seconds(self):
        """还有几只没出来的这一阵，开打以后才露面的（转身才看到的也一样）可能就是刚冒出来的：来路看清了的不管它，满两秒才挥，也不让自己的奇波隔空打。早就在的那只照旧看清三眼就打。"""
        for until, soon, waits in ((30., -math.inf, True), (-math.inf, -math.inf, False), (-math.inf, 30., True)):          # 第三种：还没到点就打起来了（打的是上回留下的），不为后几只留下，可这一批照样会在打的时候冒出来
            field, one, port, _ = self.late(6., until, at=(1., 6.), hatch_until=100. + soon)
            one.run()
            first, seen = field.hits[0][0], next((t for t, mob in field.hits if mob is field.mobs[1]), None)
            with self.subTest(until=until, soon=soon):
                self.assertLess(first, 4.)
                if waits:
                    self.assertGreaterEqual(seen - 6., play.SETTLE)
                    self.assertFalse([t for t in port.strikes() if 6.3 <= t < 6. + play.SETTLE], "那两秒里一下都不挥")

    def test_turns_to_the_listed_one_instead_of_stepping_aside(self):
        """锁定老挑到单子外的那只：解开以后不横着挪，转向单子上的那只，照名牌走过去打。"""
        spent = {}
        for on in (True, False):
            field, rows = self.listed(((1, 5), "菇噜噜"), ((-4, 10), "嘟噜")), []
            with patch.object(play, "STEER", on):
                end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True, diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
            with self.subTest(on=on):
                self.assertIn("嘟噜", [name for _, name in field.fallen], (end, field.fallen))
                spent[on] = next(t for t, name in field.fallen if name == "嘟噜")
        self.assertLessEqual(spent[True], spent[False] + .5)

    def looted(self, *mobs, **more):
        """左边的掉落看得到：每倒一只过半秒冒出一行，三秒后淡掉。"""
        field = self.anyone(*mobs, **more)
        port, reader = field.port, Eyes()
        times = lambda: [t + .5 for t, _ in field.fallen]
        reader.spoils = lambda frame: [708 + 41 * k for k, t in enumerate(sorted((t for t in times() if t <= port.t - port.start < t + 3.), reverse=True))]
        with patch(f"{__name__}.Eyes", lambda: reader):
            return field, field.play(run=False, count=len(mobs), minutes=1.)

    def test_two_felled_by_one_blow_are_both_counted(self):
        """一刀倒了两只，血条只数得到一只：照左边的掉落补上。一刀一只的不多数。"""
        for both in (True, False):
            field, (one, port) = self.looted(((0, 9), "嘟噜"), ((1, 9.5), "嘟噜"))
            touch = port.touched

            def sweep(name, t, down, touch=touch, field=field):
                was = len(field.fallen)
                touch(name, t, down)
                for mob in field.mobs if both and len(field.fallen) > was else ():         # 刀带到旁边那只
                    if mob.hp > 0 and math.dist(mob.at, field.at) < field.HIT_M:
                        mob.hp = 0.
                        field.fallen.append((round(t, 1), mob.name))
            port.touched = sweep
            end = one.run()
            with self.subTest(both=both):
                self.assertEqual((2, 2), (len(field.fallen), end.kills), field.fallen)
        with patch.object(play, "LOOT", False):
            self.assertEqual(0, self.looted(((0, 9), "嘟噜"))[1][0].purse.count)

    def over(self, *mobs, count=2, lies=1, missed=0, **more):
        """头一只倒下的时候，血条乱跳、多数了 lies 只；左边的掉落漏认前 missed 行。名牌十米内才有，锁定够得着三十米。返回 (草地, 结果, 一共用了几秒, 记录)。"""
        field, rows = self.anyone(*mobs, **more), []
        field.TAG_M = 10.
        port, reader = field.port, Eyes()
        reader.spoils = lambda frame: [708 + 41 * k for k, t in enumerate(sorted((t + .5 for t, _ in field.fallen[missed:] if t + .5 <= port.t - port.start < t + 3.5), reverse=True))]
        with patch(f"{__name__}.Eyes", lambda: reader):
            one, port = field.play(run=False, count=count, minutes=1., exact=True, scouted=True, pet=True, clear=lambda way, metres: True,
                                   diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
        loot, lied = one._loot, []

        def jumpy(t):
            if one.tally.kills and not lied:
                lied.append(1)
                one.tally.kills += lies
                one.tally.gone += [(t, 100., 960., 400.)] * lies
            loot(t)
        one._loot = jumpy
        return field, one.run(), port.t - port.start, rows

    def test_counted_more_than_the_loot_looks_once_more(self):
        """血条乱跳，头一只数成了两只，再倒一只就算够数了，掉落却只有两行，还有一只站在二十米外：不马上走，每一面按一下锁定再找一圈，找到打倒（20261230_071853 第 87 场，数了七只、掉落一行，漏了两只）。"""
        for on in (True, False):
            with patch.object(play, "LOOT_DOWN", on):
                field, end, _, rows = self.over(((0, 9), "嘟噜"), ((3, 24), "嘟噜"), ((2, -6), "嘟噜"), count=3)
            with self.subTest(on=on):
                self.assertEqual(3 if on else 2, len(field.fallen), field.fallen)
                self.assertEqual(3, end.kills)
                self.assertEqual([-1] * on, [row["loot"] for row in rows if "loot" in row])

    def test_a_line_of_loot_not_read_costs_one_round(self):
        """掉落漏认了一行、其实打齐了的：只多转一圈，交给流程的只数不变，不去补第二趟。"""
        spent = {}
        for on in (True, False):
            with patch.object(play, "LOOT_DOWN", on):
                field, end, spent[on], rows = self.over(((0, 9), "嘟噜"), ((3, 24), "嘟噜"), lies=0, missed=1)
            self.assertEqual((2, 2, "won"), (len(field.fallen), end.kills, end.why), on)
        self.assertEqual(1, sum(row.get("loot", 0) == -1 for row in rows) if on else 1)
        self.assertLess(spent[True], spent[False] + 7.)

    def test_the_ones_that_fell_are_not_still_standing(self):
        """往下改了、又没找到的，改不改回来：最后一只倒下以前看到的「还剩三成血」就是倒了的那几只，不算还站着。以前十秒以内的都算，打得快的一场改不回来，少报一只，圈末白跑一趟（模拟 800 场多了 72 只）。
        倒下以后还看到有谁剩着三成血的，那才是没打完，不改回来。"""
        for name, alive, kills in (("倒下以前看到的", 6.5, 2), ("倒下以后还看到的", 8., 1), ("倒下以后看到过、可是十秒以前", -5., 2)):
            field, (one, port) = self.looted(((0, 9), "嘟噜"))
            one.count, one.exact, one.tally.kills, one.purse.count, one.fell_at = 2, True, 2, 1, 7. if alive > 0 else -6.
            one.tally.gone = [(5., 100., 0., 0.), (7., 100., 0., 0.)]
            one.purse.looks.extend((7. + .2 * k, True) for k in range(16))
            for t in (7., 8., 9., 10.1):
                one._loot(t)
            self.assertEqual((1, 1), (one.cut, one.tally.kills))
            one.alive_at = alive
            one.fell_at, one.seen_t = 10.1, 13.         # 只数一变，fell_at 就成了改的那一刻
            one._conclude()
            with self.subTest(name):
                self.assertEqual(kills, one.tally.kills)

    def test_when_the_loot_says_nothing_sure(self):
        """旁边倒过单子外的、左边看不清的、还没数够的、掉落刚要冒出来的：都不往下改。一场只改一次。"""
        for name, setup, want in (("平常", lambda one: None, 1), ("单子外的", lambda one: setattr(one, "outsider_at", 8.), 2), ("看不清", lambda one: one.purse.looks.extend([(9.9, False)] * 9), 2),
                                  ("本来就没够", lambda one: setattr(one, "count", 3), 2), ("改过了", lambda one: setattr(one, "cut", 1), 2)):
            field, (one, port) = self.looted(((0, 9), "嘟噜"))
            one.count, one.exact, one.tally.kills, one.purse.count = 2, True, 2, 1
            one.tally.gone = [(5., 100., 0., 0.), (6., 100., 0., 0.)]
            one.purse.looks.extend((7. + .2 * k, True) for k in range(16))
            setup(one)
            for t in (7., 8., 9., 9.9):
                one._loot(t)
                self.assertEqual(2, one.tally.kills, name)
            one._loot(10.1)
            with self.subTest(name):
                self.assertEqual(want, one.tally.kills)
                self.assertEqual(want, len(one.tally.gone))

    def test_a_felled_elite_and_its_loot_are_one(self):
        """真倒了的精英，血条那边和掉落那边合起来只加一只：血条当场看得出倒了的，没看出来、等掉落补上的，都一样。掉落一直没有的，不算倒。"""
        for hit, coins, want in ((True, 1, 1), (False, 1, 1), (False, 0, 0)):
            field, (one, port) = self.looted(((0, 9), "嘟噜"))
            for k in range(60):
                t = 10. + .1 * k
                one.purse.count = coins * (k >= 32)
                one.tally.take([TallyTests.big(90. - 2 * k if k < 5 else 80., locked=True)] if k < 25 else [], t, blow=12.3 if hit and k > 23 else 11., hands=math.inf, since=10., coins=one.purse.count)
                one._loot(t)
            with self.subTest(hit=hit, coins=coins):
                self.assertEqual((want, []), (one.tally.kills, one.tally.rows))

    def test_loot_of_strangers_does_not_count(self):
        """单子外的倒了也掉「尤尼」：旁边有单子外的，不照掉落补数。"""
        field, (one, port) = self.looted(((0, 9), "嘟噜"))
        one.purse.count, one.outsider_at = 3, 10.
        for t in (10., 12., 14.):
            one._loot(t)
        self.assertEqual(0, one.tally.kills)
        one.outsider_at = -math.inf
        one.purse.count = 4
        for t in (30., 31., 31.6):
            one._loot(t)
        self.assertEqual(1, one.tally.kills)
        one.tally.kills += 1                # 血条那边晚了一步，说的是同一只
        one._loot(32.)
        self.assertEqual(1, one.tally.kills)

    def test_loot_left_from_before_is_not_ours(self):
        """半路重新拿起手的：左边还挂着上一段打倒的，不算这一场的。"""
        field, (one, port) = self.looted(((0, 9), "嘟噜"))
        for t in (0., .2, .4):
            one._pocket([708, 749], t)
        self.assertEqual(0, one.purse.count)
        for t in (.6, .8):
            one._pocket([708, 749, 790], t)
        self.assertEqual(1, one.purse.count)

    def test_loot_of_a_stranger_that_took_long(self):
        """单子外的顶上血条以后就没有名牌了，打了十几秒才倒，掉落晚半秒才冒出来：也不算单子上的。"""
        field, (one, port) = self.looted(((0, 9), "嘟噜"))
        one.outsider_at, one.purse.count = 1., 0
        one.tally.rows = [SimpleNamespace(extra=True)]
        one._loot(14.)
        one.tally.rows, one.purse.count = [], 1
        for t in (14.5, 15.5, 16.5):
            one._loot(t)
        self.assertEqual(0, one.tally.kills)

    def test_let_go_unseen_and_then_felled_is_one(self):
        """没看到名牌就放过的那只，后来降下来打倒了：是同一只，不能算成打倒一只、又放过一只。"""
        field, (one, port) = self.looted(((0, 9), "嘟噜"))
        end = one.run()
        self.assertEqual((1, 0), (end.kills, one.nameless))
        field, (one, port) = self.looted(((0, 9), "嘟噜"))
        one.nameless = 1
        one.run()
        self.assertEqual(0, one.nameless)

    def test_a_ditch_in_front_means_no_empty_blows(self):
        """隔着坎、隔着水，走不到它跟前：它不高也一下不挥，先放下。以前走不动了就当到了，对着空气挥二十多刀。"""
        for up in (0., 1.2, 1.6):
            field = self.anyone(((0, 14), "嘟噜"), flies={0: lambda t, up=up: up})
            field.ditch = 8.
            end, port = field.play(minutes=2., count=1, clear=lambda way, metres: False)
            with self.subTest(up=up):
                self.assertEqual(0, field.wasted)
                self.assertLess(port.t - port.start, 20.)

    def test_a_stranger_found_out_on_the_way_is_dropped_there(self):
        """飞得高的，走到半路才认出是单子外的精英：当场放下，不再朝它走。"""
        field = Meadow(((0, 17), "加多利"), misread=lambda t, name: name if t > 1.2 else "")
        field.flies = {0: lambda t: 3.}
        field.names = heads.Names(("嘟噜", "加多利"), ("嘟噜", "加多利"), anyone=True, first=("嘟噜",), big=("加多利",))
        gaps = []
        note = lambda **row: gaps.append(math.dist(field.mobs[0].at, field.at)) if "spare" in row else None
        field.play(minutes=.2, count=1, clear=lambda way, metres: True, diary=SimpleNamespace(row=note, picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None))
        self.assertGreater(gaps[0], 7.)

    def test_goes_again_to_the_place_it_never_reached(self):
        """往第二个站位走，半路定位断了几秒，没走到就算到了：那半群没看见。走以前再去一趟。12-27 第 2 场。"""
        field = self.anyone(((0, 9), "嘟噜"), ((0, 36), "嘟噜"))
        field.TAG_M = field.LOCK_M = 14.
        there, lost = self.post(field, (0., 36.)), []

        def goal():
            if field.fallen and not lost and there()[0] < 14.6:
                lost.append(field.t)
            return None if lost and field.t - lost[0] < 4. else there()
        field.play(minutes=1.5, count=2, goals=(self.post(field, (0., 8.)), goal), clear=lambda way, metres: True)
        self.assertTrue(lost)
        self.assertEqual(2, len(field.fallen))

    def test_leaving_at_once_when_the_loot_agrees_is_off(self):
        """够数就走、不转那一圈：主人 2026-12-30 放宽了，可照真记录量出来一圈省不到十五秒，先关着（docs/spec/fight.md「第七轮」）。"""
        self.assertFalse(play.LEAVE_FULL)

    def test_knows_when_the_body_faces_somewhere_else(self):
        """往后退、横着走、转大弯以后，人脸不朝着镜头那边：再往前走满零点八秒才又一样。"""
        field = self.anyone()
        one, port = field.play(run=False)
        port.wary = lambda t: False
        one.strike(.1)
        port._may = lambda: True
        self.assertFalse(one.askance())
        for way in ("back", "left", "right"):
            one._go(way)
            port.t += .3
            one._go(None)
            port.t += .2
            self.assertTrue(one.askance(), way)
            one._go("forward")
            port.t += .5
            one._go("forward")
            self.assertTrue(one.askance(), way)
            port.t += .4
            one._go("forward")
            self.assertFalse(one.askance(), way)
            one._go(None)
            port.t += .2

    # ---- 找 ----

    def test_five_faces_see_everyone_around(self):
        """人周围随便哪个方向、八到十六米：转四下以内一定看得到它的名牌。"""
        for way in range(0, 360, 24):
            for far in (8., 16.):
                field = Meadow(((far * math.sin(math.radians(way)), far * math.cos(math.radians(way))), "嘟噜"))
                one, port = field.play(run=False)
                while one.end is None and not one.heads.fresh(one.seen_t):
                    one.strike(.1)
                with self.subTest(way=way, far=far):
                    self.assertTrue(one.heads.fresh(one.seen_t))
                    self.assertLessEqual(len(port.turned), 4)
                    self.assertLess(port.t - port.start, 3.5)

    def test_a_face_counts_only_when_it_was_really_looked_at(self):
        """找名牌那边慢下来：转过去以后没看成的那一面，不能算没有，转完别的再回来看。"""
        field = Meadow(((-9., -4.), "嘟噜"))
        one, port = field.play(run=False, count=1)
        look = one.heads.take
        port.jobs[1][2] = lambda frame, t: look(frame, t, one.reader) if t - port.start < .2 or t - port.start > 3. else None          # 头三秒一眼都没看成
        while (seen := one.scout(.1)) is None and port.t - port.start < 12.:
            pass
        self.assertEqual(1, seen, port.turned)

    def test_turns_towards_the_one_last_seen(self):
        """14:11 那趟第 4 场往右转了四面，那只其实在左边，走过去的路上看到过它。先往记着的名牌那一侧转。"""
        for x in (-1, 1):
            field = Meadow(((0, 7), "嘟噜"), ((x * 7., 5.), "嘟噜"))
            end, port = field.play(minutes=1., count=2, alone=True)
            with self.subTest(x=x):
                self.assertEqual(2, len(field.fallen))
                self.assertEqual([x], [math.copysign(1, turn) for t, turn in port.turned if t > field.fallen[0][0]][:1], port.turned)

    def test_the_lock_helps_once_after_the_whole_circle(self):
        """五面都没有名牌、只数又没够，才让锁定帮忙找一次：名牌十几米内才有，锁定到三十米（082030 那趟 924 秒那次就是靠它找回来的）。"""
        field = Meadow(((0, 26), "嘟噜"))
        one, port = field.play(run=False)
        while not one.scout(.1) and port.t - port.start < 12.:
            pass
        self.assertEqual(1, one.sight())
        self.assertEqual((5, 1), (sum(turn == 72 for _, turn in port.turned), len(port.pressed("target"))), "看完五面，转回开始那一面再按")
        self.assertLess(port.t - port.start, 9.)

    def test_a_tall_one_is_named_from_further_back(self):
        """个子高的名牌挂在四米高的地方，站近了在画面外面：锁着退几步，看得到了、认清了，再走回去打。2026-12-22 实机上干等了六秒就放掉了。"""
        for at in ((0, 2), (1, 4), (-1, 6), (0, 28)):
            field = Meadow((at, "叶冠驼"), names=("叶冠驼",), tall={"叶冠驼": 4.})
            end, port = field.play(minutes=1., count=1)
            with self.subTest(at=at):
                self.assertEqual(("won", 1), (end.why, end.kills))
                self.assertLess(field.fallen[0][0], 30.)
                self.assertEqual(0, field.wasted)

    def test_the_plate_hangs_on_a_head_that_moves(self):
        """名牌挂在头上，头伸在身子前面一米半，还会低下去喝水：离星差一百多像素的也是它的，忽高忽低不是忽远忽近。照名牌抬得最高的时候算还有多远，走到跟前才挥。
        2026-12-23 实机上站在十来米外就挥了四下，跟着走了八秒，名牌出了画面，又说认不出，放掉了。"""
        for nods in (lambda t: (1.5, 1.), lambda t: (-1.5, 1.), lambda t: (1.5, .25 if t % 4 < 2 else 1.), lambda t: (1.8, .25 if t % 3 < 2 else 1.), lambda t: (1.8, .25)):
            for at in ((0, 5), (0, 13), (-3, 15), (2, 22), (5, 30)):
                field = Meadow((at, "叶冠驼"), names=("叶冠驼",), tall={"叶冠驼": 4.}, nods=nods)
                end, port = field.play(minutes=1., count=1)
                with self.subTest(at=at, nods=[nods(t) for t in range(4)]):
                    self.assertEqual(("won", 1, 0), (end.why, end.kills, field.wasted))
                    self.assertLess(field.fallen[0][0], 1.1 * at[1] + 5, "老低着头的，照名牌算总觉得还远，其实已经顶着它了")

    def test_standing_still_on_the_way_does_not_bring_it_nearer(self):
        """还要走几米，照真走了的算：半路看花了眼停下来两秒，不能当成已经走到了、对着十来米外挥。"""
        field = Meadow(((0, 14), "叶冠驼"), names=("叶冠驼",), tall={"叶冠驼": 4.})
        end, port = field.play(minutes=1., count=1, watch=Watch(lambda t: play.MAYBE if 5. <= t < 7.5 else play.NONE))
        self.assertEqual(("won", 1, 0), (end.why, end.kills, field.wasted))

    def test_a_tall_one_met_at_arms_length(self):
        """一落地就挨着它：名牌高在画面外面，退到看得见为止，认清了走回来打，不能退两步认不出、又走回去，来回转。"""
        for at in ((0, 1.6), (.5, 2.5), (0, 3.5)):
            field = Meadow((at, "叶冠驼"), names=("叶冠驼",), tall={"叶冠驼": 4.})
            end, port = field.play(minutes=.3, count=1)
            with self.subTest(at=at):
                self.assertEqual((1, 0), (end.kills, field.wasted))

    def test_the_others_wake_up_while_the_lock_moves_on(self):
        """照真记录：倒了一只，锁定三四成秒就换到下一只身上；旁边的过一会儿才被惊动，冒出血条的时候镜头正在转。一只都不能漏、不能少数，也不能站着干等。"""
        for dark in (.3, .6):
            for alone in (True, False):
                for wakes in (.2, .5, .9 if alone else 1.3):         # 名字正在重认的那一会儿正好顶上血条、又说不准附近有没有别的种类的，照规矩不打
                    field = Meadow(((0., 6.), "嘟噜"), ((-5., 5.), "嘟噜"), ((4., 8.), "嘟噜"), jumps=True, dark=dark, wakes=wakes)
                    end, port = field.play(alone=alone, minutes=1.)
                    with self.subTest(dark=dark, wakes=wakes, alone=alone):
                        self.assertEqual((3, 3, "won"), (end.kills, len(field.fallen), end.why))
                        self.assertLess(port.t - port.start, 40.)

    def test_waiting_on_the_way_is_not_walking(self):
        """走到半路疑心有特殊的，站住看了两秒，没有：接着走过去，不能当成走不动了，在十米外挥起来。"""
        for kind, tall in (("嘟噜", None), ("叶冠驼", {"叶冠驼": 4.})):
            field = Meadow(((0, 14), kind), names=(kind,), tall=tall)
            one, port = field.play(run=False, minutes=.6, count=1)
            think = one._think
            one._think = lambda shot, free, ready: think(shot, *(got and not 5. < shot.t - port.start < 7.5 for got in (free, ready)))
            end = one.run()
            with self.subTest(kind=kind):
                self.assertEqual((1, 0), (end.kills, field.wasted))

    def test_a_tall_one_that_was_woken_is_still_struck(self):
        """个子高的被惊动了，头上换成血条：走近了血条高出画面，只剩一颗星。是谁早就知道，走到跟前接着打，不能退回去认名字、来来回回一下都不打。"""
        for blow, second in ((40., False), (100., True)):
            field = Meadow(((0, 12), "叶冠驼"), *[((3, 15), "叶冠驼")] * second, names=("叶冠驼",), tall={"叶冠驼": 4.}, blow=blow, jumps=True)
            field.mobs[0].bar = not second
            end, port = field.play(minutes=1., alone=True)
            with self.subTest(blow=blow, second=second):
                self.assertEqual(("won", 1 + second, 1 + second), (end.why, end.kills, len(field.fallen)))
                self.assertLessEqual(field.wasted, play.SWINGS)
                self.assertLess(field.fallen[-1][0], 45.)

    def test_the_one_behind_keeps_its_own_name(self):
        """个子高的走到跟前，自己的名牌高出画面，星上方是后面那只的：前面这只倒了，后面那只的名字、血条照旧是它自己的，接着打，不能跟着一起不认得了。"""
        for blow in (100., 45.):
            field = Meadow(((0, 9), "叶冠驼"), ((1.5, 12), "叶冠驼"), names=("叶冠驼",), tall={"叶冠驼": 4.}, blow=blow, jumps=True)
            end, port = field.play(minutes=1.)
            with self.subTest(blow=blow):
                self.assertEqual(("won", 2, 2), (end.why, end.kills, len(field.fallen)))

    def test_a_star_low_in_the_picture_is_not_on_the_tall_one_behind(self):
        """星落在画面下边，是脚边自己冲上来的另一只；十来米外那只个子高的名牌正好在它上方，不能算成它的。名字认出来是矮的，隔得老远的也不算。"""
        plates = heads.Heads(heads.Names(("叶冠驼",), ("叶冠驼", "嘟噜")))
        plates.high = {"叶冠驼"}
        for x, y, name, star, own in ((1000, 232, "叶冠驼", (1092, 695), False), (1000, 90, "叶冠驼", (1092, 480), True), (1000, 90, "", (1092, 480), True), (1000, 90, "嘟噜", (1092, 480), False),
                                      (1070, 400, "叶冠驼", (1092, 695), True)):
            plates.all = [heads.Head(0., x, y, 1., 1., name=name, yes=4 if name == "叶冠驼" else 0, no=4 if name == "嘟噜" else 0)]
            with self.subTest(name=name, star=star):
                self.assertEqual(own, bool(plates.under(star, 1.)))

    def test_a_tall_one_under_the_icons_is_named_from_further_back(self):
        """名牌在画面里，可正好压在右上那排图标底下，字认不出来：也退几步。"""
        field = Meadow(((3, 6), "叶冠驼"), names=("叶冠驼",), tall={"叶冠驼": 4.})
        field.lock, field.lit = field.mobs[0], 0.
        end, port = field.play(minutes=1., count=1)
        self.assertEqual(("won", 1), (end.why, end.kills))

    def test_a_star_far_away_without_a_plate_is_walked_up_to(self):
        """锁定能锁到三十米外，那么远的头上没有名牌：接着走近，看得到名牌再认，不是认不出来就放掉。"""
        for new in (False, True):
            field = (self.anyone if new else Meadow)(((2, 30), "嘟噜"))
            end, port = field.play(minutes=1., count=1)
            self.assertEqual(("won", 1), (end.why, end.kills))
            self.assertLess(field.fallen[0][0], 24.)
            self.assertLessEqual(field.wasted, 1, "没看到名牌以前不挥")

    def test_close_enough_goes_by_the_height_of_the_plate(self):
        """名牌挂得高的，离得远远的就隔出一大截：按这一种的名牌有多高来算，走到同样近才挥。"""
        for tall in (.5, .75, 1.1, 2., 3.):
            field = Meadow(((0, 14), "嘟噜"), tall={"嘟噜": tall})
            end, port = field.play(minutes=1., count=1)
            with self.subTest(tall=tall):
                self.assertEqual(("won", 1, 0), (end.why, end.kills, field.wasted))

    def test_the_mouse_is_not_wasted_while_something_is_locked(self):
        """锁着的时候鼠标转不动镜头：推了也白推，还会把自己记的朝向记错。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes())
        for seen, turned in ((99.9, 1), (100., 0)):
            one.seen_t, one.mark, one.port.ui_at, one.port.turned[:] = 100., (5., seen), 100., []
            pan = one.heads.pan
            one._turn(30)
            with self.subTest(seen=seen):
                self.assertEqual((turned, 30 * turned), (len(one.port.turned), one.heads.pan - pan))

    def anew(self, *mobs, star=lambda t, real, port: real, **more):
        """快手是新建的，自己一回锁定都没按过。第一只顶着血条；别的没有名牌、没有血条，也不会被惊动。star(什么时候, 真的星, 口) 说这一刻画面上看到的星在哪。"""
        field = Meadow(*mobs, wakes=math.inf, **more)
        field.names, field.mobs[0].bar, scene = heads.Names(self.KINDS, self.KINDS, anyone=True), True, field.port.scene
        def shown(t):
            row, ui = scene(t)
            return {**row, "tags": (), "star": star(t, row["star"], field.port)}, ui
        field.port.scene = shown
        return field

    def test_a_star_nobody_can_explain_is_settled_by_one_press(self):
        """没按过锁定，画面边上却亮着一点白：可能真锁着谁，不挥；按一下锁定就清楚了，不能一直站着。它一灭，也不当成锁定正在换人、又站一秒多。"""
        for ends, far in ((math.inf, 3.), (1., 9.)):              # 第二种站得远：走到跟前以前那点白就灭了
            field = self.anew(((0, far), "嘟噜"), star=lambda t, real, port: real or ((77., 438.) if not port.pressed("target") and t < ends else None))
            end, port = field.play(minutes=.2, alone=True, aloof=True, grand=True, count=1, watch=quiet())
            with self.subTest(ends=ends):
                self.assertTrue(field.fallen, end)
                asked = port.pressed("target")[0][0] if port.pressed("target") else math.inf
                self.assertEqual(ends > 1., asked < ends)
                self.assertGreater(port.strikes()[0], min(ends, asked))
                self.assertLess(port.strikes()[0], 4.)

    def test_a_bar_back_at_the_top_edge_is_not_trusted(self):
        """血条断开过、贴着画面最上边又露出来：写没写 SPECIAL 那一行在画面外面，看不出是不是原来那只。以前看清过几眼的照样算数，第一眼就挥。
        没断开过、只看清了四眼就到了最上边的也一样：还没看够，等看得到再说。"""
        for gap, seen in ((.6, 20), (.8, 20), (1.1, 20), (.6, 4)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True), tall={"嘟噜": .75})
            one.healthy, legs, swung, back = 3, one._legs, [], 9.375 + gap
            rows = [(9. - .125 * k, 150) for k in range(seen, 0, -1)] + [(9. + .125 * k, 80) for k in range(4)] + [(9.5 + .125 * k, 0) for k in range(int((gap - .125) / .125))] + [(back + .125 * k, 82) for k in range(5)]
            for t, y in rows:
                one.port.t = one.port.ui_at = one.seen_t = 100. + t
                frame = dict(foes=(foe(x=960, y=y, size=34., locked=True, star=(960, y + 110)),) if y else (), star=None, tags=())
                one.heads.take(frame, 100. + t, one.reader)
                one.heads.read(one.reader, None)
                got = []
                with patch.object(one, "_legs", lambda foes, now, reach: (got.append(legs(foes, now, reach)), got[-1])[1]):
                    one._think(play.Shot(frame, 100. + t, True), True, True)
                swung += [t] if got and got[-1] and one.free else []
            with self.subTest(gap=gap, seen=seen):
                self.assertEqual(seen > 4, bool([t for t in swung if t < 9.5]), "断开以前看得清清楚楚，照打")
                self.assertEqual([], [t for t in swung if t >= back])

    def test_no_counter_while_it_is_not_sure(self):
        """还没弄清锁着谁、断开过的血条还没重新看清：预警来了只躲，不反制。反制打的是锁着的那只。"""
        def looks_again(t, port):
            return dict(foes=(foe(size=34., hp=80., locked=True, star=(960, 500)),) if not 4. <= t < 4.7 else (), star=None, alerts=(Alert("黄", 104.6 + self.late),) if 4.6 <= t < 5.3 else ()), True
        def odd_star(t, port):
            return dict(foes=(foe(size=34.),), star=(1700, 470) if t > 3.95 and not port.pressed("target") else None, alerts=(Alert("黄", 104. + self.late),) if 4. <= t < 4.7 else ()), True
        for scene in (looks_again, odd_star):
            for self.late in (0., .1, .2, .3, .4, .5):
                port = Desk(lambda t: scene(t, port))
                one = play.Play(port, *play.careful(), lookout=quiet(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True))
                sure = []
                down = port.down
                port.down = lambda name, *rest, **more: (sure.append((name, one.free)), down(name, *rest, **more))[1]
                while port.t < 106. and one.end is None:
                    one.strike(.1)
                with self.subTest(scene=scene.__name__, late=self.late):
                    self.assertEqual([], [name for name, free in sure if name == "counter" and not free])

    def test_a_white_spot_does_not_keep_it_from_locking(self):
        """边上那点白一直亮着：看到名牌照样按锁定。以前当成锁还在、只是挡住了，一直不按，对着名牌往前顶。"""
        field = Meadow(((0, 12), "嘟噜"))
        field.names, scene = heads.Names(self.KINDS, self.KINDS, anyone=True), field.port.scene
        field.port.scene = lambda t: (lambda row, ui: ({**row, "star": row["star"] or (None if field.port.pressed("target") else (77., 438.))}, ui))(*scene(t))
        end, port = field.play(minutes=.5, alone=True, aloof=True, count=1, watch=quiet())
        self.assertEqual(1, len(field.fallen), end)
        self.assertLess(port.pressed("target")[0][0], 4.)

    def test_only_other_species_here(self):
        field = Meadow(((1, 9), "加多利"), ((-6, 12), "萤萤"))
        end, port = field.play(minutes=1.)
        self.assertEqual(("none", [], []), (end.why, field.hits, port.strikes()))
        self.assertIsNone(field.lock, "锁上了别的，走之前要解开")

    def test_a_name_that_cannot_be_read_is_not_hit(self):
        for said in ("", "墙", "咖唱"):
            field = Meadow(((0, 12), "嘟噜"), misread=lambda t, text, said=said: said)
            end, port = field.play(minutes=1.)
            with self.subTest(said):
                self.assertEqual(([], "unread"), (port.strikes(), end.why), "说清是认不出来，不说没有")
                self.assertLess(port.t - port.start, 35.)

    def test_an_unreadable_name_is_let_through_where_nobody_else_lives(self):
        """名字怎么都认不清，可照资料这附近二十米内只有要打的那种，也没认出过别的：花满那几秒就放行。附近有别的种类的、旁边正立着一只别的，照旧不打。"""
        for alone, more, kills in ((True, (), 1), (False, (), 0), (True, (((3, 10), "加多利"),), 0)):
            field = Meadow(((0, 12), "嘟噜"), *more, misread=lambda t, text: "" if text == "嘟噜" else text)
            end, port = field.play(minutes=1., count=1, alone=alone)
            with self.subTest(alone=alone, more=more):
                self.assertEqual((kills, kills), (end.kills, len(field.hits)))
        tall = Meadow(((1, 5), "叶冠驼"), names=("叶冠驼",), tall={"叶冠驼": 9.})
        end, port = tall.play(minutes=1., count=1, alone=True)
        self.assertEqual((0, []), (end.kills, tall.hits), "退几步、走到跟前，都看不到名牌的：上面有没有写着是特殊奇波，没看过，不能放行")

    def test_a_name_read_half_right_is_enough_when_it_repeats(self):
        """实机上名字多半只认得对一半：「嘟哈」「嘟」「哪噜」。认了几次都最像它，就是它。"""
        said = iter(("嘟哈", "", "嘟", "哪噜") * 60)
        field = Meadow(((0, 12), "嘟噜"), misread=lambda t, text, now={}: now.setdefault(round(t / .3), next(said)))
        self.assertEqual(1, field.play(minutes=1., count=1)[0].kills)

    def test_a_name_read_wrong_at_first(self):
        """锁上那会儿认成了别的种类、解开了，后来又认对了：还是要打的，不能就此不管它。"""
        field = Meadow(((0, 9), "嘟噜"), misread=lambda t, text: "加多利" if t < 4 else text)
        field.lock, field.lit = field.mobs[0], 0.
        one, port = field.play(run=False, count=1)
        while not port.pressed("target"):
            one.scout(.1)
        self.assertEqual([(False, False)], [(head.ours, head.out) for head in one.heads.all])
        while not one.scout(.1):                    # 群落循环就是这样一直看着的
            self.assertLess(port.t - port.start, 25.)
        while one.strike(.3) is None:
            self.assertLess(port.t - port.start, 40.)
        self.assertEqual(1, len(field.fallen), one.end.text)

    @staticmethod
    def unlit(field):
        """锁着也认不出星：蓝身子把红晕压没了。血条上也不说锁着谁。"""
        show = field.port.scene

        def scene(t):
            row, ui = show(t)
            return {**row, "star": None, "foes": tuple(replace(one, locked=False, star=None) for one in row["foes"])}, ui
        field.port.scene = scene
        return field

    def test_a_star_nobody_can_make_out_is_not_unlocked(self):
        """12-24、25 八趟，水灵仔按了锁定、星认不出来，一秒多以后又按一下，等于自己解开，人从它身边走过去。现在 3.5 秒里不再按，照着名牌走过去打。"""
        field = self.unlit(self.anyone(((0, 12), "嘟噜"), ((4, 15), "嘟噜")))
        end, port = field.play(minutes=1., count=2)
        self.assertEqual(2, len(field.fallen), end)
        self.assertLess(port.strikes()[0], 4.)
        self.assertEqual(1, len([t for t, _ in port.pressed("target") if t < port.strikes()[0]]), port.pressed("target"))

    def test_a_star_nobody_can_make_out_on_a_special_one(self):
        """星认不出来、照着名牌走过去的，头上写没写 SPECIAL 一样要看：一下都不打。"""
        field = self.unlit(self.anyone(((0, 14), "嘟噜")))
        field.mobs[0].rare = True
        end, port = field.play(minutes=1., count=1, watch=quiet())
        self.assertEqual(("special", []), (end.why, port.strikes()))

    def test_a_plate_that_turns_into_a_bar_has_not_fallen(self):
        """星认不出来、照着名牌打的那只，挨了一下没掉多少血，名牌就在原地换成了血条：是它自己。以前当成一下倒了，数多一只，那条血条反倒成了来历不明的。"""
        for anyone in (False, True):
            field = self.unlit(self.anyone(((0, 10), "嘟噜"), blow=4.) if anyone else Meadow(((0, 10), "嘟噜"), blow=4.))
            end, port = field.play(minutes=.2, count=2)
            with self.subTest(anyone=anyone):
                self.assertGreater(len(field.hits), 5, end)
                self.assertEqual((0, [False]), (end.kills, [row.skip for row in field.one.tally.rows]))

    def test_an_elite_nearer_than_ours_is_not_risked(self):
        """没看到锁着谁，刀由游戏自己挑近的：单子外的精英比要打的还近、差不多近又更靠正中、正顶着血条追着人的，都先不挥，绕开。站得明显远的不管。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True, first=("嘟噜",), big=("加多利",)))
        own = heads.Head(0., 1000, 340, 9., 100., yes=4, named="嘟噜")
        for x, y, name, ago, want in ((1300, 330, "加多利", 0., 1300), (980, 350, "加多利", 0., 980), (1300, 350, "加多利", 0., None), (980, 380, "加多利", 0., None),
                                      (1300, 330, "菇噜噜", 0., None), (1300, 330, "加多利", 3., None)):
            one.heads.all = [own, heads.Head(5., x, y, 9., 100. - ago, yes=4, named=name)]
            with self.subTest(x=x, y=y, name=name, ago=ago):
                self.assertEqual(want, one._beside(own, 100.))
        one.heads.all, one.seen_t, one.company_at = [own], 100., 99.
        self.assertEqual(1000, one._beside(own, 100.), "正追着人的，看不到在哪也算")

    def test_locked_on_the_wrong_one_without_a_star(self):
        """按「锁定它」，游戏锁上的是旁边那只，星又认不出来：镜头推不动，要打的一直转不到正中。以前一直推到时间用完，一下都没打。推了两回名牌都没动，就按一下解开。"""
        field = self.unlit(self.anyone(((-1.75, 8.9), "嘟噜"), ((1.39, 12.95), "嘟噜"), jumps=True, blow=15., dark=.68, wakes=.87))
        end, port = field.play(minutes=1., count=2, clear=lambda way, metres: True)
        self.assertEqual(2, len(field.fallen), end)
        self.assertLess(port.t - port.start, 30.)

    def test_an_elite_whose_plate_hangs_higher_is_not_nearer(self):
        """精英的名牌本来就挂得高：站在后面几米，看着也比前面的高。先换算成身子在哪一行再比；挂得低的精英站在前面，名牌看着低，也一样算它近。"""
        names, far = heads.Names(self.KINDS, self.KINDS, anyone=True, first=("嘟噜",), big=("加多利",)), lambda up, metres: 443 - 960 * up / metres
        for ours, elite, metres, want in ((.93, 1.5, 11., None), (.93, 1.5, 6., 1300), (1.5, .75, 6., 1300), (1.5, .75, 11., None)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=names, tall={"嘟噜": ours, "加多利": elite})
            own = heads.Head(0., 960, far(ours, 7.), 9., 100., yes=4, named="嘟噜")
            one.heads.all = [own, heads.Head(5., 1300, far(elite, metres), 9., 100., yes=4, named="加多利")]
            with self.subTest(ours=ours, elite=elite, metres=metres):
                self.assertEqual(want, one._beside(own, 100.))

    def test_an_elite_further_back_does_not_save_ours(self):
        """星认不出来，名牌挂得高的精英站在要打的后面几米：以前光看名牌谁高，当它更近，绕几回就把要打的放过了。"""
        for behind, side in itertools.product((3., 5.), (0., 2.5)):
            field = self.unlit(self.listed(((0, 9), "嘟噜"), ((side, 9 + behind), "加多利"), tall={"嘟噜": .9, "加多利": 1.5}, badges={"加多利": (9,), "嘟噜": (2, 8)}))
            end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
            with self.subTest(behind=behind, side=side):
                self.assertEqual(["嘟噜"], [mob.name for _, mob in field.hits], end)

    def test_a_low_plated_elite_in_front_is_not_struck(self):
        field = self.unlit(self.listed(((0, 11), "嘟噜"), ((.8, 7.5), "加多利"), tall={"嘟噜": 1.5, "加多利": .75}, badges={"加多利": (9,), "嘟噜": (2, 8)}))
        end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
        self.assertEqual([], [round(t, 1) for t, mob in field.hits if mob.name == "加多利"], end)

    def test_locks_again_after_stepping_away_from_the_elite(self):
        """旁边有单子外的精英，没锁着不敢挥：绕开以后从头再锁一次。绕两回还不行先放下，过一会儿再来一次，再不行才不去；都不算「够不着」，不会因为这个整处就不打了。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True, first=("嘟噜",), big=("加多利",)))
        own, got = heads.Head(0., 960, 340, 9., 100., yes=4, named="嘟噜", asked=2), []
        one.prey = play._Prey(960, 412, 100., 9., False, head=own)
        one._dodge(own, 1300, 100.)
        self.assertEqual((2, 100. + play.SIDLE + play.CLOSER), (own.asked, one.prey.push), "一直没认出过星的：再锁也不知道锁的是谁，绕开以后走近些再看")
        own.dodged = 0
        for k in range(6):
            own.asked, one.mark = 2, (0., 99. + 10 * k)
            one.prey = play._Prey(960, 412, 100., 9., False, head=own)
            self.assertFalse(one._dodge(own, 1300, 100. + 10 * k))
            got.append((own.asked, one.sidle == (100. + 10 * k + play.SIDLE, "left"), own.wait > 100. + 10 * k, own.out, one.prey is None))
        self.assertEqual([(0, True, False, False, False), (0, True, False, False, False), (0, False, True, False, True),
                          (0, True, False, False, False), (0, True, False, False, False), (0, False, False, True, True)], got)
        self.assertEqual((0, 1), (one.beyond, one.balked))
        one._conclude()
        self.assertEqual("mixed", one.end.why)

    def test_ours_with_a_star_is_felled_beside_a_chasing_elite(self):
        """精英顶着血条贴在旁边，头两下锁定都挑中了它；星认得出来的要打的，绕开、重新锁上以后照样打倒，精英一下都不挨。"""
        field = self.listed(((-1, 9), "嘟噜"), ((3, 7.5), "加多利"), badges={"加多利": (9,), "嘟噜": (2, 8)})
        field.mobs[1].bar = True
        end, port = field.play(minutes=1., count=1, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
        self.assertEqual(["嘟噜"], [mob.name for _, mob in field.hits], end)

    def test_a_push_that_moved_nothing(self):
        """推了镜头，名牌全在原地，连着两回才算；动了的、只推了一点的、旁边没有名牌的都不算。"""
        for shift, way, plates, want in ((0, 20, 1, True), (3, 20, 2, True), (170, 20, 1, False), (0, 5, 1, False), (0, 20, 0, False)):
            one, said = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes()), []
            for k in range(2):
                one.heads.at, one.heads.all = 100. + k, [heads.Head(0., 900 + 300 * n, 340, 90., 100. + k) for n in range(plates)]
                one.port.t = 100. + k
                one._turn(way)
                one.heads.at, one.heads.all = 100.5 + k, [heads.Head(0., 900 + 300 * n - shift, 340, 90., 100.5 + k) for n in range(plates)]
                said.append(one._yoked(100.6 + k))
            with self.subTest(shift=shift, way=way, plates=plates):
                self.assertEqual([False, want], said)

    def test_ours_fell_with_the_elite_right_there(self):
        """要打的刚倒下、一时看不见，眼前只剩单子外那只精英的血条：没锁着谁，再接着挥就全落在它身上。"""
        for every, blow, dark, wakes, mobs in (
                (.055, 15., .49, .04, (((3.54, 11.4), "嘟噜"), ((-1.06, 12.42), "嘟噜"), ((1.66, 12.2), "加多利"))),
                (.12, 40., .48, .17, (((.18, 7.02), "嘟噜"), ((-4.55, 8.78), "嘟噜"), ((4.5, 14.4), "嘟噜"), ((-1.78, 9.97), "加多利"))),
                (.12, 15., .68, .66, (((1.39, 12.8), "嘟噜"), ((.33, 8.22), "加多利")))):
            field = self.listed(*mobs, blow=blow, jumps=True, dark=dark, wakes=wakes, badges={"加多利": (9,), "嘟噜": (2, 8)})
            field.port.EVERY = every
            end, port = field.play(minutes=1., count=len(mobs) - 1, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
            with self.subTest(mobs=len(mobs), blow=blow):
                self.assertEqual({"嘟噜": len(mobs) - 1}, dict(Counter(name for _, name in field.fallen)), end)
                self.assertEqual([], [round(t, 1) for t, mob in field.hits if mob.name == "加多利"])

    def test_a_slow_computer_and_a_bar_at_the_edge(self):
        """电脑慢，画面边上一直看得到的那条血条，两眼隔了 0.35 秒：不是断开过。以前每一眼都从头数，眼前的也跟着不许挥。"""
        field = self.unlit(self.anyone(((-1.08, 13.84), "嘟噜"), ((2.54, 12.51), "嘟噜"), ((-1.77, 8.54), "嘟噜"), jumps=True, blow=40., dark=.56, wakes=.57))
        field.port.EVERY = .35
        end, port = field.play(minutes=1., count=3, clear=lambda way, metres: True)
        self.assertEqual(3, len(field.fallen), end)

    def test_a_slow_computer_still_fells_them(self):
        """电脑慢，0.4 秒才看得到一眼：两眼本来就隔这么久，不是星灭过。以前每一眼都从头认、从头看，一下都挥不出去，每一处都以「一直没法动手」收场。"""
        for every, blow in ((.35, 100.), (.4, 100.), (.4, 40.), (.5, 100.)):
            field = self.anyone(((0, 10), "嘟噜"), ((3, 12), "嘟噜"), jumps=True, blow=blow)
            field.port.EVERY = every
            end, port = field.play(minutes=1.5, count=2)
            with self.subTest(every=every, blow=blow):
                self.assertEqual(2, len(field.fallen), end)

    def test_a_slow_computer_walks_without_stopping_between_looks(self):
        """每秒三四眼的电脑：两张画面本来就隔 0.25 秒，以前一过 0.13 秒没有新画面就站住，走一步停一步。现在走着的不停，画面真断了还是很快站住；攻击键照旧。"""
        legs = lambda port: sum(1 for t, way, name in port.sent if (way, name) == ("up", "forward") and 1. < t < 3.)
        for every, blind, few in ((.25, .4, True), (.3, .4, True), (.25, play.STALE, False)):
            field = self.anyone(((0, 17), "嘟噜"))
            field.port.EVERY = every
            with patch.object(play, "STRIDE_BLIND", blind):
                end, port = field.play(minutes=.5, count=1, clear=lambda way, metres: True, watch=quiet())
            with self.subTest(every=every, blind=blind):
                self.assertEqual("won", end.why)
                self.assertEqual(few, legs(port) <= 2, legs(port))
        one = play.Play(Desk(still_shown()), seed=1, lookout=Watch(), reader=Eyes())
        one.gaps.extend((.25,) * 5)
        one.ready, one.says, one.leg = True, play.NONE, ("forward", 100.)
        self.assertAlmostEqual(.325, one._halt_s())
        for name, value in (("battling", True), ("says", play.MAYBE), ("ready", False), ("leg", ("back", 100.))):
            with self.subTest(name), patch.object(one, name, value):
                self.assertEqual(play.STALE, one._halt_s(), "打起来了、像有特殊奇波、往后退的，不放宽")
        for every, most in ((.055, .2), (.25, .45)):
            field = self.anyone(((0, 17), "嘟噜"))
            field.port.EVERY, field.port.dark_from = every, 2.
            end, port = field.play(minutes=.2, count=1, clear=lambda way, metres: True, watch=quiet())
            last = max(t for t, way, name in port.sent if (way, name) == ("up", "forward"))
            with self.subTest(every=every, dark=True):
                self.assertLess(last, 2. + field.port.LATE + most)

    def test_a_slow_computer_does_not_start_over_after_every_blow(self):
        """电脑慢，要挨六七下的：以前每挥一刀都从头看十八眼，八九秒才挥一下。星没灭、血条在原处接着往下掉，就还是它。"""
        for every, blow in ((.35, 15.), (.4, 15.), (.4, 30.), (.5, 15.)):
            field = self.anyone(((0, 10), "嘟噜"), ((3, 12), "嘟噜"), jumps=True, blow=blow)
            field.port.EVERY = every
            end, port = field.play(minutes=1., count=2)
            with self.subTest(every=every, blow=blow):
                self.assertEqual(2, len(field.fallen), end)
                self.assertLess(port.t - port.start, 45.)

    def covered(self, cover, every, **more):
        """两只挨着，后一只是特殊奇波：名牌一直让树枝挡着，头一只挨了刀，它也冒出血条；血条看得到，上面写着 SPECIAL 的那一行从露面起再挡 cover 秒。"""
        field = self.anyone(((0, 8), "嘟噜"), ((1.5, 9.5), "嘟噜"), jumps=True, **more)
        field.port.EVERY, field.mobs[1].rare = every, True
        show, mob, shown = field.port.scene, field.mobs[1], []

        def scene(t):
            row, ui = show(t)
            spot = field.seen(mob) if mob.hp > 0 else None
            if spot is None:
                return row, ui
            if mob.bar and not shown:
                shown.append(t)
            tags = tuple(one for one in row["tags"] if mob.bar or abs(one[0][0] - spot[0]) > 3)
            return {**row, "tags": tags, "rare": row["rare"] if shown and t - shown[0] >= cover else ()}, ui
        field.port.scene = scene
        return field

    def test_a_slow_computer_sees_past_what_covers_the_letters(self):
        """血条看得到、头上那一行挡了一秒半的特殊奇波，电脑慢也一样一下都不打。只看十二眼、看满两秒就算够的试过：字又只认得出一半的，漏过去几回，去掉了。"""
        for every, cover, blow in itertools.product((.2, .35, .4, .5), (0., .7, 1.5), (100., 30.)):
            field = self.covered(cover, every, blow=blow)
            end, port = field.play(minutes=.6, count=2, watch=quiet())
            with self.subTest(every=every, cover=cover, blow=blow):
                self.assertTrue(field.hits, "头一只照打")
                self.assertEqual([], [round(t, 1) for t, mob in field.hits if mob is field.mobs[1]], end)

    def test_a_slow_computer_spares_the_hidden_special_one(self):
        """电脑慢，锁定换到一只让树枝挡着的特殊奇波身上，中间没看到星灭：刚挥过刀，隔了这么久又亮，照旧要重新看清是谁。"""
        for blow, dark in itertools.product((100., 43.), (.35, .5, .7)):
            field = self.hidden(blow=blow, dark=dark)
            field.port.EVERY = .4
            end, port = field.play(minutes=.6, count=2, watch=quiet())
            with self.subTest(blow=blow, dark=dark):
                self.assertTrue(field.hits, "头一只照打")
                self.assertEqual([], [round(t, 1) for t, mob in field.hits if mob is field.mobs[1]], end)

    def test_when_a_second_press_is_put_off(self):
        """刚为这块名牌按过锁定、星没认出来的 3.5 秒里不再按。自己特意解开的、旁边有来历不明的、别的一块、让锁定帮忙找的，照旧能按。
        已经照着它走到跟前、正打着的，过了 3.5 秒也不按。"""
        for case, whom, ago, freed, struck, beside, near, want in (
                ("刚按过", "own", 1., False, False, False, False, True), ("过了时候", "own", 4., False, False, False, False, False), ("正打着", "own", 4., False, True, False, True, True),
                ("自己解开的", "own", 1., True, False, False, False, False), ("旁边有不认识的", "own", 1., False, False, True, False, False), ("别的一块", "other", 1., False, False, False, False, False),
                ("还是它", "own", 1., False, True, False, False, True), ("帮忙找的，锁到谁说不准", None, 1., False, False, False, False, False)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
            own, other = heads.Head(0., 960, 340, 9., 100., yes=4), heads.Head(0., 1300, 340, 9., 100., yes=4)
            one.heads.all = [own, other] + [heads.Head(0., 1500, 340, 9., 100.)] * beside
            one.fingers.last["target"] = 100. - ago
            one.hailed = 100. - ago - .1, {"own": own, "other": other, None: None}[whom]
            one.freed_at = 100. - ago if freed else -math.inf
            if struck:
                one.fingers.last["attack"] = 99.8
            if near:
                one.prey = play._Prey(960, 412, 100., 9., False, head=own, near=True)
            with self.subTest(case):
                self.assertEqual(want, one._hailed(own, 100.))

    def test_two_rounds_without_a_hit_and_it_is_pressed_again(self):
        """照名牌走到跟前、走近两回还没打着：锁多半在一只看不见名牌的身上，刀跟着它走。过了时候照旧再按一下解开；以前一直不按，打空四轮把眼前这只标成不去，漏掉。"""
        for near, rounds, ago, want in ((True, 0, 4., True), (True, 1, 4., True), (False, 1, 4., True), (True, 2, 4., False), (False, 2, 4., False), (True, 2, 1., True)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True))
            own = heads.Head(0., 960, 340, 9., 100., yes=4, named="嘟噜")
            one.heads.all, one.fingers.last["target"], one.hailed = [own], 100. - ago, (99.9 - ago, own)
            one.prey = play._Prey(960, 412, 100., 9., False, head=own, near=near, rounds=rounds)
            with self.subTest(near=near, rounds=rounds, ago=ago):
                self.assertEqual(want, one._hailed(own, 100.))

    def test_the_lock_may_be_on_the_one_beside_it(self):
        """星认不出来的时候，锁也可能在旁边那只身上。旁边每一块都认清了、打了没关系，才不再按；单子外的精英、强得多的、还没认准的、有谁追着，照旧再按一下，等于解开。"""
        names = heads.Names(self.KINDS, self.KINDS, anyone=True, first=("嘟噜",), big=("加多利",))
        for near in (False, True):
            for case, beside, chased, want in (("都是单子上的", dict(named="嘟噜"), False, True), ("单子外的小怪", dict(named="菇噜噜"), False, True), ("单子外的精英", dict(named="加多利"), False, False),
                                               ("没认准", {}, False, False), ("强得多", dict(named="嘟噜", level=99, was=True), False, False), ("有谁追着", dict(named="嘟噜"), True, False)):
                one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=names)
                own = heads.Head(0., 1045, 340, 9., 100., yes=4, named="嘟噜")
                one.heads.all, one.heads.limit = [own, heads.Head(10., 1130, 340, 9., 100., yes=4, **beside)], 50
                one.fingers.last["target"], one.hailed, one.seen_t, one.company_at = 99., (98.9, own), 100., 98. if chased else -math.inf
                one.prey = play._Prey(1045, 412, 100., 9., False, head=own, near=True) if near else None
                with self.subTest(case, near=near):
                    self.assertEqual(want, one._hailed(own, 100.))

    def test_the_lock_took_the_elite_beside_it(self):
        """按「锁定它」，游戏挑了旁边近一点的单子外精英，它身上的星又认不出来：以前当锁在自己人身上，照名牌走过去就挥，刀跟着锁落到精英身上，还一直不解开。"""
        field = self.unlit(self.listed(((1, 12), "嘟噜"), ((3, 11.5), "加多利"), badges={"加多利": (9,), "嘟噜": (2, 8)}))
        end, port = field.play(minutes=.6, count=1, clear=lambda way, metres: True, grand=True, badges=[(2, 8)])
        self.assertEqual({"嘟噜"}, {mob.name for _, mob in field.hits}, end)

    def test_keeps_a_picture_of_a_star_it_could_not_make_out(self):
        """按过锁定一秒、名牌还在、星没认出来：存一块原图，一下锁定只存一张。"""
        field, kept = self.unlit(self.anyone(((0, 16), "嘟噜"))), []
        field.play(minutes=.1, count=1, diary=SimpleNamespace(row=lambda **row: None, picture=lambda *_: None, clip=lambda frame, box, why, what="没打": kept.append((what, why)), folder=None, close=lambda: None))
        self.assertEqual([("锁定", "没认出星")], kept)

    # ---- 站在跟前接着打 ----

    def blows(self, after):
        """锁着一只站在跟前打：after(s) 是头一刀挥出去 s 秒以后的画面。返回 (头一刀的时候, 每一刀在它以后几秒, 手)。"""
        plain = dict(tags=(((960, 340), "嘟噜", 1.35),), star=(960, 480))

        def scene(t):
            first = min(port.strikes(), default=math.inf)
            return (after(t - first) if t > first else plain), True
        port = Desk(scene)
        play.Play(port, minutes=.09, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True)).run()
        first = port.strikes()[0]
        return first, [t - first for t in port.strikes()], port

    def test_keeps_striking_until_it_can_show(self):
        """打着了，血条要一秒左右才冒出来（五趟真记录 37 回）：以前挥两下就停手走近 0.7 秒，等血条出来再打，一停一两秒。一直没动静的，到了时候照旧走近。"""
        plain, bar = dict(tags=(((960, 340), "嘟噜", 1.35),), star=(960, 480)), dict(foes=(foe(hp=72, y=360, locked=True, star=(960, 480)),))
        first, blows, port = self.blows(lambda s: plain if s < 1.1 else bar)
        self.assertGreaterEqual(len([s for s in blows if s < 1.1]), 3, blows)
        self.assertEqual([], port.pressed("forward"))
        first, blows, port = self.blows(lambda s: plain)
        self.assertTrue(play.SHOWS <= port.pressed("forward")[0][0] - first < play.SHOWS + .4, port.sent)

    def test_two_blows_and_closer_when_in_doubt(self):
        """单子外的精英贴在旁边：不接着挥满 1.4 秒，照旧挥两下没动静就走近。"""
        plain = dict(tags=(((960, 340), "嘟噜"),), star=(960, 480))
        elite = replace(foe(x=1400, size=30, kind="精英"), elements=Seen((9,), .9))
        port = Desk(still_shown(**plain, foes=(elite,)))
        play.Play(port, minutes=.08, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True, first=("嘟噜",), big=("加多利",)), grand=True, badges=[(2, 8)]).run()
        self.assertTrue(port.strikes())
        closer = port.pressed("forward")[0][0]
        self.assertLess(closer - port.strikes()[0], 1.2, port.sent)
        self.assertEqual(play.SWINGS, len([t for t in port.strikes() if t < closer]))

    def test_a_little_hop_does_not_stop_the_hand(self):
        """它一蹦、人一扑，锁着的星一眼挪两三度：还是它，接着打。以前当成镜头在转，说不准是谁，停小半秒。"""
        def hops(s):
            x = 960 + 45 * (int(s / .11) % 2)
            return dict(tags=(((x, 340), "嘟噜"),), star=(x, 480))
        first, blows, port = self.blows(hops)
        self.assertGreaterEqual(len([s for s in blows if s < 1.2]), 3, blows)

    def test_the_star_going_somewhere_unknown_stops_the_hand(self):
        """星灭了：可能是倒了，锁定正换到一只没看过的身上，马上停手。它在没名牌、没血条的身上亮起来，也不打。"""
        first, blows, port = self.blows(lambda s: dict(star=(960, 480), tags=(((960, 340), "嘟噜"),)) if s < .3 else {} if s < .9 else dict(star=(1250, 560)))
        self.assertLess(max(blows), .6, blows)

    def test_a_blow_just_struck_is_waited_for(self):
        """三十秒没进展就收场，可刚挥过刀的先等等看：12-24、25 有三趟里各有一场，星刚认出来、刚挥了刀，零点几秒就被这一条切断。最多多等十秒。"""
        for ago, since, ends in ((1., 31., False), (2.5, 31., True), (1., 41., True)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes())
            one.healthy, one.until, one._futile = 3, math.inf, lambda t: True
            one.port.t = one.port.ui_at = one.seen_t = 200.
            one.thought, one.gain_at, one.fingers.last["attack"] = 199.9, 200. - since, 200. - ago
            one._think(play.Shot({}, 200., True), False, True)
            with self.subTest(ago=ago, since=since):
                self.assertEqual(ends, one.end is not None)

    def test_when_the_lock_never_takes(self):
        """怎么按都锁不上：照着名牌走过去，一样打得到。"""
        field = Meadow(((6, 12), "嘟噜"), lockable=False)
        end, port = field.play(minutes=1., count=1)
        self.assertEqual(("won", 1), (end.why, len(field.fallen)))
        self.assertLessEqual(len(port.pressed("target")), 6)

    def test_somebody_else_turns_up_while_nothing_is_locked(self):
        """锁不上、照着名牌走到跟前正挥着，旁边来了一只别的种类：没锁着，打到谁说不准，马上停。"""
        for other, struck in (("加多利", False), ("嘟噜", True)):
            field = Meadow(((0, 10), "嘟噜"), ((3, 13), other), lockable=False)
            field.HIT_M, field.mobs[1].shown = -1., 7.
            _, port = field.play(minutes=.25)
            with self.subTest(other=other):
                self.assertTrue([t for t in port.strikes() if t < 7])
                self.assertEqual(struck, bool([t for t in port.strikes() if t > 7.3]))

    def test_two_plates_in_line_are_told_apart_by_stepping_aside(self):
        """锁着的那只头上叠着两块名牌，一块是要打的、一块不是：光往前走分不开，往旁边挪一步，近的那只挪得多，就错开了。"""
        for other, way in (((1000, 325), "left"), ((920, 325), "right"), ((1000, 360), "right"), ((920, 360), "left")):          # 名牌高的离人近
            port = Desk(lambda t: (dict(tags=(((960, 340), "嘟噜"), (other if not port.pressed(way) else (other[0] + 4 * (other[0] - 960), other[1]), "加多利")), star=(960, 480)), True))
            one = play.Play(port, minutes=.2, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
            one.run()
            with self.subTest(other=other):
                self.assertEqual({way}, {name for t, name in port.pressed("left", "right") if t < 11})
                self.assertTrue(port.strikes())

    def test_finding_and_losing_it_again_does_not_go_on_forever(self):
        """转过去就不见了，过一会儿又像冒出来一只新的：来回找了八次一下都没打着，就当转完了，不能找上三分钟。"""
        for peace in (False, True):
            port = Desk(lambda t: (dict(tags=(((300, 340), "嘟噜"),) if t % 4 < .6 else ()), True))
            one = play.Play(port, minutes=3., seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
            while one.end is None and not one.empty:
                one.scout(.1) if peace else one.strike(.3)
                self.assertLess(port.t - port.start, 60., peace)

    def test_everyone_is_read_before_each_blow(self):
        """一刀下去旁边的都会顶上血条，血条上不写名字：打第二只、第三只以前也一样，眼前的名字都认清了才动手。挥到一半说了从头再认的，也先停下来认完。"""
        for slow in (lambda t: t < 104, lambda t: 103 < t < 105):
            port = Desk(still_shown(tags=(((960, 340), "嘟噜"), ((1200, 360), "嘟噜")), star=(960, 470)))
            one = play.Play(port, minutes=.12, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
            one.struck_at, one.heads.unread = 100., lambda t, near=0., slow=slow: slow(t)       # 前面已经打倒过一只了
            one.run()
            self.assertEqual([], [t for t in port.strikes() if slow(100 + t - .1)])
            self.assertTrue([t for t in port.strikes() if t > 5])

    def test_it_steps_back_out_of_reach(self):
        """走到跟前了，锁着的那只又退开一截：旁边有不该打的，够不着就先别挥，走近了再说，不然打到的是近的那只。只有要打的，照样挥。"""
        for beside in (True, False):
            port = Desk(lambda t: (dict(tags=(((960, 340 if t < 4 else 380), "嘟噜"), *((((1160, 400), "加多利"),) if beside else ())), star=(960, 470) if t > 1 else None), True))
            play.Play(port, minutes=.1, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利"))).run()
            with self.subTest(beside=beside):
                self.assertTrue([t for t in port.strikes() if t < 4])
                self.assertEqual(not beside, bool([t for t in port.strikes() if 4.25 < t < 5]))
                self.assertEqual(beside, bool([t for t, _ in port.pressed("forward") if 4.25 < t < 5]))

    def test_a_little_hop_is_not_stepping_back(self):
        """它原地蹦了一下，名牌和星离得近了一眼：不是退开。挥过几下照样数着，挥满四下没打着才走近，不能蹦一下就走、或者又从头数。"""
        port = Desk(lambda t: (dict(tags=(((960, 365 if t % 1 < .15 else 345), "嘟噜"), ((1300, 400), "加多利")), star=(960, 470) if t > 1 else None), True))
        play.Play(port, minutes=.15, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利"))).run()
        first = port.strikes()[0]
        closer = next(t for t, _ in port.pressed("forward") if t > first)
        self.assertEqual(play.SWINGS, len([t for t in port.strikes() if t < closer]))

    def test_does_not_swing_at_somebody_in_between(self):
        """锁着的那只还差一截，一只不该打的已经贴在跟前：走不动了也不挥，横着绕。没有东西挡着的，走不动就挥几下试试。"""
        for between in (True, False):
            beside = (foe(x=1160, size=27, y=360),) if between else ()
            port = Desk(lambda t: (dict(tags=(((960, 366), "嘟噜"), *((((1160, 340), "加多利"),) if between and t < 3 else ())), star=(960, 470) if t > 1 else None,
                                        foes=beside if t >= 3 else ()), True))
            play.Play(port, minutes=.12, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利"))).run()
            with self.subTest(between=between):
                self.assertEqual(not between, bool([t for t in port.strikes() if t > 3.3]))
                self.assertEqual(between, bool([t for t, _ in port.pressed("left", "right") if t < 7]))

    def test_the_lock_jumping_to_the_next_one(self):
        """打倒一只以后锁定自己跳到旁边那只：是不是单子上的要重新看，露面不到两秒的也先等。"""
        field = Meadow(((0, 12), "嘟噜"), ((3, 14), "加多利"), ((-3, 13), "嘟噜"), jumps=True)
        end, port = field.play(minutes=1., count=2)
        self.assertEqual({"嘟噜"}, {mob.name for _, mob in field.hits})
        self.assertEqual((2, 2), (len(field.fallen), end.kills))

    # 2026-12-23 实机打叶冠驼那一趟：(秒, 横, 竖)，白星和后面那只的名牌。锁着的那只个子高，自己的名牌一直在画面外面。刀挥出去以前、以后各从零数起
    BEHIND = (0., 426, 111), (.1, 521, 117), (.5, 680, 117), (.74, 743, 108), (.87, 810, 101), (1., 889, 97), (1.18, 1010, 85), (1.3, 1067, 76), (1.5, 1134, 68), (1.8, 1200, 66)
    STAR_ON = (0., 719, 387), (.25, 548, 411), (.37, 701, 396), (.48, None, 0), (.88, 1063, 311), (1., 1093, 311), (1.12, 1126, 321), (1.25, 1167, 336), (1.37, 1215, 333)
    PLATE_ON = (0., 1216, 61), (.37, 822, 60), (.5, 902, 61), (.75, 1009, 64), (.87, 1104, 60), (1.25, 1228, 60), (1.37, 1286, 107), (1.6, 1244, 115)

    @staticmethod
    def at(t, rows):
        x, y = max(row for row in rows if row[0] <= t)[1:]
        return None if x is None else (x, y)

    def after_a_blow(self, after, before=lambda t: UnprovokedTests.at(t, UnprovokedTests.BEHIND)):
        """锁着一只个子高的站着打：before(t) 是挥第一刀以前看得到的那块名牌，after(s) 是刀挥出去 s 秒以后的 (白星, 名牌)。返回数到倒了几只。"""
        def scene(t):
            first = min(port.strikes(), default=math.inf)
            star, tag = ((712, 385), before(t)) if t < first else after(t - first)
            return dict(star=star, tags=((tag, "叶冠驼"),) if tag else (), in_battle=False), True
        port = Desk(scene)
        one = play.Play(port, minutes=.1, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("叶冠驼",), ("叶冠驼", "加多利")))
        one.run()
        self.assertTrue(port.strikes())
        return one.tally.kills

    def test_the_lock_goes_to_somebody_else_when_one_falls(self):
        """一刀倒了，白星晃一下，灭了半秒，在十来米外另一只身上亮起来：以前当成同一只，没数到。
        认名字时借了后面那只的，那块名牌好好立着，不能拿来说它还在。"""
        self.assertEqual(1, self.after_a_blow(lambda s: (self.at(s, self.STAR_ON), self.at(s, self.PLATE_ON))))
        self.assertEqual(1, self.after_a_blow(lambda s: ((719, 387) if s < .3 else None, self.at(s, self.PLATE_ON))), "没有下一只可锁，星灭了就不再亮")
        self.assertEqual(1, self.after_a_blow(lambda s: ((719, 387) if s < .2 else (1205, 333), self.at(s, self.PLATE_ON))), "一眼都没灭，一下子就到了老远的地方")

    def test_the_next_ones_plate_is_not_taken_for_the_fallen_ones(self):
        """倒了一只，锁定带着镜头转向下一只，下一只的名牌正好挪到倒了的那只跟前：是它挪过来了，不是倒了的那只还立着。"""
        for at in ((6, 16), (5, 14), (-6, 15), (4, 10)):
            field = Meadow(((0, 9), "嘟噜"), (at, "嘟噜"), jumps=True)
            end, port = field.play(minutes=1.)
            with self.subTest(at=at):
                self.assertEqual((2, 2), (end.kills, len(field.fallen)))

    def test_the_star_going_out_for_a_moment_is_not_a_kill(self):
        """刀光盖住白星一下，又在老地方亮起来；扑过去打，星跟着挪；星跳走了，它自己的名牌却还好好立在原地：都没倒。"""
        own = 715, 140
        for name, after in (("盖住一下", lambda s: ((719, 387) if s % 1 < .4 or s % 1 > .9 else None, own)),
                            ("扑过去", lambda s: ((715 + min(100, 400 * s), 385 + min(260, 1100 * s)), None)),
                            ("扑过去，还盖住一下", lambda s: ((715, 385) if s < .1 else None if s < .4 else (790, 480), None)),
                            ("名牌还在", lambda s: ((719, 387) if s < .3 else None if s < .8 else (1205, 333), own))):
            with self.subTest(name):
                self.assertEqual(0, self.after_a_blow(after, lambda t: own))

    def test_a_neighbours_bar_does_not_stand_in_for_it(self):
        """一刀倒了，旁边那只被惊动、顶上满血的血条，离它的名牌很近：倒了的照样算。血条掉过血的、锁还在上面的，才是它自己没倒。"""
        for hp, locked, fell in ((100, False, 1), (60, False, 0), (98, True, 0)):          # 说了不是它，就不能再顶着它的名字：当来历不明的，从头认
            def scene(t):
                first = min(port.strikes(), default=math.inf)
                return (dict(tags=(((960, 340), "嘟噜"),), star=(960, 480)) if t < first + .1 else dict(foes=(foe(x=900, y=370, hp=hp, locked=locked, star=(960, 480) if locked else None),))), True
            port = Desk(scene)
            one = play.Play(port, minutes=.06, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
            one.run()
            with self.subTest(hp=hp, locked=locked):
                self.assertEqual((True, fell, [bool(fell)]), (bool(port.strikes()), one.tally.kills, [row.skip for row in one.tally.rows]))

    def test_a_bar_that_blinks_is_not_a_new_one_under_the_star(self):
        """挨了一刀还站着，血条忽闪了一下，只剩白星：不是刚锁上一只新的，血条再出来也不是它倒了。"""
        def scene(t):
            s = t - min(port.strikes(), default=math.inf)
            bar = dict(foes=(foe(hp=75, y=370, locked=True),))
            return (dict(tags=(((960, 340), "嘟噜"),), star=(960, 480)) if s < .1 else dict(star=(960, 480)) if .4 < s < .7 else bar), True
        port = Desk(scene)
        one = play.Play(port, minutes=.08, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
        with patch.object(play.Fingers, "take", lambda self, intent, t, take=play.Fingers.take: None if "attack" in self.last and intent.action == "attack" else take(self, intent, t)):
            one.run()                                   # 只让它挥一刀
        self.assertEqual((1, 0), (len(port.strikes()), one.tally.kills))

    def test_a_blow_from_before_it_was_locked_says_nothing(self):
        """白星不见了，要锁上它以后挥过刀才算倒：血条忽闪一下认不出来的，也会当成刚锁上的，那一刀是早先挥的。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes())
        one.fingers.last["attack"] = 100.
        self.assertEqual([True, False], [one._struck(play._Prey(960, 480, 100.5, 100.5, True, since=since)) for since in (99., 100.2)])

    def test_where_the_star_lights_up_again(self):
        """刚挥过刀，星灭了多久、在哪里又亮起来：哪样算锁定换了一只。人扑到跟前，星会往下挪一大截，那不算；一直没在看的那一阵，不知道灭没灭过，也不算。"""
        for gone, dark, aside, down, hopped in ((.1, .1, 60, 0, False), (.1, 0., 300, 0, True), (.3, .3, 100, 0, False), (.35, .35, 100, 260, False), (.3, .3, 260, 0, True), (.35, .35, 100, -90, True),
                                                (.5, .5, 0, 0, True), (1.6, 0., 5, 3, False)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes())
            one.fingers.last["attack"], one.prey, one.dark = 9.9, play._Prey(960, 480, 10., 9., True, since=9.), dark
            star = 960 + aside, 480 + down
            with self.subTest(gone=gone, dark=dark, aside=aside, down=down):
                self.assertEqual(hopped, one._hopped(star, 10. + gone))
                one.fingers.last["attack"] = 8.
                self.assertFalse(one._hopped(star, 10. + gone), "没挥过刀，怎么跳都不是倒了")

    def followed(self, **prey):
        """锁着一只没招惹过的，11.2 秒挥过一刀，白星最后一次看到是 11.3 秒。返回 (那一场, 它的名牌)。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
        head = heads.Head(0., 960, 340, 9., 11.3, yes=4)
        one.fingers.last["attack"], one.heads.all, one.heads.at = 11.2, [head], 11.8
        one.prey = play._Prey(**{**dict(x=960, y=480, seen=11.3, born=9., held=True, head=head, since=9., capped=11.3, gap=140), **prey})
        return one, head

    def test_the_fallen_ones_name_goes_with_it(self):
        """倒了一只，半秒后星在五十像素外又亮起来：新锁上的那只不能接着用它的名牌，哪怕镜头正转着、名牌的位置说不准。"""
        one, head = self.followed()
        one.heads.led_at = 11.85
        self.assertFalse(one._vanished(11.85, True))
        self.assertEqual((1, []), (one.tally.kills, one.heads.all))

    def test_a_borrowed_plate_does_not_keep_it_alive(self):
        """星跳到别处去了，老地方的名牌还立着：个子高的，那可能是后面那只的，照样算倒了一只；别的就是它自己的，没倒，是锁定换了一只。"""
        for high, kills in ((True, 1), (False, 0)):
            one, head = self.followed()
            head.seen, one.heads.high = 11.75, high
            one._vanished(11.85, True)
            with self.subTest(high=high):
                self.assertEqual(kills, one.tally.kills)

    def test_a_plate_that_ended_up_far_away_says_nothing(self):
        """一刀倒了，镜头一转，它的名牌认到远处旁边那块上去了：那块好好立着，不能说是它还在、只是锁定断了。"""
        for x, kills in ((1700, 1), (1010, 0)):
            one, head = self.followed()
            head.x, head.seen, one.dark = x, 12.4, .9
            one._vanished(12.4)
            with self.subTest(x=x):
                self.assertEqual(kills, one.tally.kills)

    def test_nobody_looked_for_a_while(self):
        """挥了一刀，流程让停一会儿，一秒半没在看：回来星还在老地方，说不准这中间它倒没倒、换没换。不数，可名字从头认，认清以前不出手。中间一直看着、星没灭过的，不用。"""
        for seen, ours in ((12.9, None), (12.7, True)):
            one, head = self.followed(seen=11.3 if ours is None else 12.8)
            head.seen = seen
            self.assertFalse(one._hopped((965, 482), 12.9))
            one._stalk((965, 482), 12.9, True)
            with self.subTest(ours=ours):
                self.assertEqual((0, ours, 12.9), (one.tally.kills, head.ours, one.prey.seen))

    def test_whoever_is_there_after_the_gap_has_no_name_yet(self):
        """没在看的那一阵里它倒了，锁定换到旁边一只别的种类身上，头上的名牌高出画面、看不到：不能接着用倒了的那只的名字，也不能还当已经走到了跟前。"""
        one, head = self.followed(near=True)
        head.seen, one.fingers.count = 11.4, 1          # 它的名牌早就没了
        for k in range(30):
            self.assertFalse(one._stalk((1040, 470), 12.9 + .12 * k, True), "没认出是谁，一下都不能打")
        self.assertIsNone(one.prey.head)

    def test_the_star_under_a_neighbours_bar_is_not_on_the_neighbour(self):
        """锁着的那只没招惹过，旁边那只顶着血条，星正好落在那条血条底下：倒的是锁着的，旁边那只满着血好好站着，不能一起数进去。"""
        def scene(t):
            first = min(port.strikes(), default=math.inf)
            beside = foe(x=1045, y=380, size=23, locked=t < first + .3, star=(965, 480) if t < first + .3 else None)
            tags = (((955, 300), "嘟噜"),) * (t < first + .3) + (((1045, 360), "嘟噜"),) * (t <= .6)
            return dict(tags=tags, foes=(beside,) if t > .6 else (), star=(965, 480) if t <= .6 else None), True
        port = Desk(scene)
        one = play.Play(port, minutes=.1, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), alone=True)
        with patch.object(play.Fingers, "take", lambda self, intent, t, take=play.Fingers.take: None if "attack" in self.last and intent.action == "attack" else take(self, intent, t)):
            one.run()
        self.assertEqual((1, 1), (len(port.strikes()), one.tally.kills))

    def test_a_bar_missed_for_one_look_is_counted_once(self):
        """血条有一眼没认出来、只看到白星，紧跟着挥了一刀，血条又回来了，星还在老地方：就是它，以后由血条那边数，不能两边各数一只。血条比星高出再多也一样。"""
        for star, own in (((905, 575), True), ((1200, 400), False), (None, False)):
            one, _ = self.followed(x=905, y=575, since=11.1, head=None, gap=0, capped=-math.inf)
            bar = foe(x=900, y=400, locked=star is not None, star=star)
            one.foes = bar,
            one.tally.take([bar], 11.5)
            with self.subTest(star=star):
                self.assertEqual((not own, 0), (one._vanished(11.5), one.tally.kills))
                self.assertEqual(own, one.prey is None)

    def test_locked_on_the_way(self):
        """锁不上，照着名牌走过去，走着走着锁上了：从这时起它就是锁着的，倒了、星跳走了都数得到。"""
        one, head = self.followed(held=False)
        one._stalk((960, 480), 11.4, True)
        self.assertEqual((True, 11.4, head), (one.prey.held, one.prey.since, one.prey.head))
        one, head = self.followed(held=False)
        head.seen = one.heads.at = 12.7
        one._stalk((1020, 480), 12.8, True)
        self.assertIs(head, one.prey.head)
        one, head = self.followed(held=False)
        head.name, head.seen, one.heads.at, one.heads.high = "嘟噜", 12.3, 12.7, {"嘟噜"}
        one.heads.all.append(other := heads.Head(0., 1018, 350, 9., 12.7, no=4))
        one._stalk((1020, 480), 12.8, True)
        self.assertIs(other, one.prey.head, "个子高的那块刚高出画面，离星更近的是别人的名牌：锁上的是那一只")
        one, head = self.followed(held=False)
        head.seen = one.heads.at = 12.7
        one._stalk((700, 480), 12.8, True)
        self.assertEqual((True, None), (one.prey.held, one.prey.head), "星亮在别处，锁上的不是照着走的那只，不能顶着它的名字")

    def test_its_own_bar_is_not_counted_a_second_time(self):
        """血条早先认不出来了，只剩白星，白星一灭数了一只：那条血条过一会儿到了时候，不再数一遍。别处的不动。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes())
        one.fingers.last["attack"], one.heads.at = 11.2, 11.8
        one.tally.take([foe(x=900, y=370), foe(x=1300, y=370)], 10.9)
        one.prey, one.dark = play._Prey(960, 480, 11.3, 9., True, since=11.1), .5
        one._vanished(11.8)
        self.assertEqual((1, [1300]), (one.tally.kills, [round(row.x) for row in one.tally.rows]))

    def test_a_plate_still_there_after_the_blow_is_read_again(self):
        """挥过刀，锁没了，名牌却还立着：可能是倒了一只、后面又露出一只来，名字从头认，先等两秒。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
        head = heads.Head(0., 960, 340, 9., 12.3, yes=4)
        one.heads.all, one.heads.at, one.dark = [head], 12.4, .5
        for blow, born, ours in ((8., 9., True), (11.2, 12.4, None)):
            one.fingers.last["attack"], one.prey = blow, play._Prey(960, 480, 11.3, 9., True, head=head, since=9., capped=11.3)
            if wait := one._vanished(11.8):
                one._vanished(12.4)
            self.assertEqual(blow == 11.2, wait, "挥过刀的再等等，看星在哪里亮起来")
            with self.subTest(blow=blow):
                self.assertEqual((0, born, ours), (one.tally.kills, head.born, head.ours))

    def test_a_bar_missed_for_one_look_is_not_somebody_new(self):
        """一直锁着，血条有一眼没认出来、只看到白星：不是新来的，不用再等两秒才动手。"""
        port = Desk(lambda t: (dict(star=(960, 480)) if 3. < t < 3.1 else dict(foes=(foe(locked=True),)), True))
        one = play.Play(port, minutes=.07, seed=1, lookout=Watch(), reader=Eyes())
        with patch.object(play.Fingers, "take", lambda self, intent, t: None):
            one.run()
        self.assertLess(one.newest, 101.)

    def test_letting_go_of_the_lock_ourselves_is_not_a_kill(self):
        """刚挥过刀，锁没了：是我们自己按了一下解开的，不是它倒了。锁上它以前挥的那一刀也不算。"""
        for pressed, held, jumping in ((98., 99., True), (99.95, 99., False), (98., 99.95, False)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes())
            one.mark, one.held = (5., 100.), held
            one.fingers.last.update(attack=99.8, target=pressed)
            one._think(play.Shot({}, 100.2, True), False, False)
            with self.subTest(pressed=pressed, held=held):
                self.assertEqual(jumping, one.jumping)

    def test_stands_still_while_the_lock_moves_on_in_a_mixed_crowd(self):
        """倒了一只，锁定换到下一只，镜头自己在转：旁边有不该打的，这会儿别走，越走越对不上谁是谁。"""
        field = Meadow(((0, 5), "嘟噜"), ((3, 8), "加多利"), ((-3, 11), "嘟噜"), jumps=True, blow=40.)
        end, port = field.play(minutes=1.)
        fell = field.fallen[0][0]
        self.assertEqual([], [t for t, _ in port.pressed(*LEGS) if fell < t < fell + .45])
        self.assertEqual({"嘟噜"}, {mob.name for _, mob in field.hits})

    def test_one_that_survives_the_first_blow_gets_a_bar(self):
        field = Meadow(((0, 12), "嘟噜"), ((3, 14), "嘟噜"), blow=30.)
        end, port = field.play(minutes=1., count=2)
        self.assertEqual(("won", 2), (end.why, end.kills), field.fallen)
        self.assertEqual(2, len(field.fallen))

    def test_out_of_reach_is_given_up(self):
        """在坎上、隔着水：怎么走都够不着。挥几下没打着就走近，一直不行就不管它了，不能站着挥一整场。"""
        for others, want in (((), ("miss", 0)), ((((-4, 5), "嘟噜"),), ("won", 1))):        # 一下都没打着，不能说「眼前已经没有敌人了」
            field = Meadow(((0, 14), "嘟噜"), *others)
            field.ditch = 7.
            end, port = field.play(minutes=2.)
            with self.subTest(want):
                self.assertEqual(want, (end.why, end.kills))
                self.assertIn("够不着" if others else "几乎没掉血", end.text)
                self.assertLess(port.t - port.start, 60.)

    def test_much_higher_level_is_seen_on_the_plate(self):
        """没招惹过的，名牌上就写着几级：比队伍高太多的，动手以前就停下，不等打出血条来。"""
        field = Meadow(((0, 13), "嘟噜"), ((3, 15), "嘟噜"), level=80)
        end, port = field.play(minutes=1., level=50)
        self.assertEqual(("strong", []), (end.why, port.strikes()))

    def test_a_bar_that_was_never_read_is_not_ours(self):
        """一刀惊动了旁边那只，它的名牌一直认不出来，这会儿顶上了血条：血条上不写名字，不打它。这附近照资料只有要打的那种，才算它的。"""
        for alone, struck in ((False, 1), (True, 2)):
            field = Meadow(((0, 12), "嘟噜"), ((4, 14), "影子"), misread=lambda t, text: "" if text == "影子" else text)
            end, port = field.play(minutes=1., alone=alone)
            with self.subTest(alone=alone):
                self.assertEqual(struck, len({id(mob) for _, mob in field.hits}), field.fallen)

    def test_the_badge_on_the_bar_tells_other_kinds_apart(self):
        """血条上不写名字，可有属性圆标：和单子上的对不上，前面多半认串了，不打。认不出圆标的不下结论。"""
        once, first = (lambda t: (1,) if 4.5 <= t < 4.6 else (3,)), (lambda t: (1,) if t < 3.1 else (3,))        # 被打得一闪，圆标的颜色认错了一眼
        for badge, struck in ((lambda t: (3,), True), (lambda t: (1,), False), (lambda t: (3, 1), False), (lambda t: None, True), (once, True), (first, True)):
            bar = lambda t: replace(foe(x=975, y=352, hp=100 - t), elements=Seen(badge(t), .9 if badge(t) else 0.))
            port = Desk(lambda t: (dict(tags=(((960, 350), "嘟噜"),)) if t < 3 else dict(foes=(bar(t),)), True))
            one = play.Play(port, minutes=.12, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), elements=((3,),))
            one.run()
            with self.subTest(badge=badge(4.5), first=badge(3.)):
                self.assertEqual(struck, bool([t for t in port.strikes() if t > (3.2 if badge is not once else 5.)]), port.strikes())        # 3 秒整名牌才换成血条，画面送到、再看一眼要零点一几秒：那以前定下来的一刀不算
        for others, badges, skip in ((False, (1, 3, 3), False), (False, (1, 1, 3), True), (True, (1, 3, 3), True), (True, (3, 1, 3), False), (True, (3, 1, 1), True)):
            port = Desk(lambda t: (dict(tags=(((960, 350), "嘟噜"),)) if t < 3 else dict(foes=(replace(foe(x=975, y=352), elements=Seen((badges[min(2, int((t - 3) / .11))],), .9)),)), True))
            one = play.Play(port, minutes=.06, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), elements=((3,),))
            one.heads.lurking = lambda t: others        # 这里有别的种类，头一眼对不上就算
            one.run()
            with self.subTest(others=others, badges=badges):
                self.assertEqual([skip], [row.skip for row in one.tally.rows])

    def test_the_badge_brings_back_one_of_ours(self):
        """血条不知道是哪来的，先不打；附近别的种类属性都和要打的不一样的话，圆标认清两回对得上，就是要打的。亲眼认过名牌、写着别的种类的，圆标一样也不打。"""
        for kind, badge, telling, ours in (("小怪", (3,), True, True), ("小怪", (3,), False, False), ("小怪", (1,), True, False), ("小怪", None, True, False), ("精英", (3,), True, False)):
            looks = lambda t: "小怪" if t > 3.8 else kind           # 精英怪的血条偶尔有一眼认成普通的，还是不打
            port = Desk(lambda t: (dict(foes=() if t < 3 else (replace(foe(x=960, kind=looks(t)), elements=Seen(badge, .9 if badge else 0.)),)), True))
            one = play.Play(port, minutes=.066, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), elements=((3,),), telling=telling)
            one.run()
            with self.subTest(kind=kind, badge=badge, telling=telling):
                self.assertEqual([not ours], [row.skip for row in one.tally.rows])
        port = Desk(lambda t: (dict(tags=(((960, 350), "加多利"),)) if t < 3 else dict(foes=(replace(foe(x=960, y=370), elements=Seen((3,), .9)),)), True))
        one = play.Play(port, minutes=.08, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), elements=((3,),), telling=True)
        one._search = lambda t, ready: False        # 站着看，不转
        one.run()
        self.assertEqual([True], [row.skip for row in one.tally.rows])
        scene, port.scene = port.scene, lambda t: ({}, True) if 3.6 < t < 4.1 else scene(t)       # 血条又被挡住了半秒：还是它，一样不打
        port.t = port.start = 100.
        one = play.Play(port, minutes=.1, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), elements=((3,),), telling=True)
        one._search = lambda t, ready: False
        one.run()
        self.assertEqual({True}, {row.skip for row in one.tally.rows})

    def test_a_stranger_far_off_is_walked_up_to_first(self):
        """来历不明的在十几米外，锁着走过去要七八秒，走近了圆标才认得清：一趟就认出来，不能走到一半就算认不出、转一圈再来。"""
        field = Meadow(((3, 13), "嘟噜"), badges=self.BADGES)
        field.mobs[0].bar = True
        end, port = field.play(minutes=1., elements=((3,),), telling=True)
        self.assertEqual(("won", 1), (end.why, end.kills))
        self.assertLess(field.fallen[0][0], 12.)

    def test_does_not_turn_away_before_the_badge_is_read(self):
        """眼前冒出来一条来历不明的血条，圆标过一会儿才认得清（实机录像里十眼认出四眼）：先别转开去找别的。圆标分不清种类的、花了五秒还认不出的，照旧去找；它忽闪忽闪的，也不会一直等。"""
        for telling, readable, blink, waits in ((True, 4.5, 0., True), (True, 99., 0., False), (True, 99., 1., False), (False, 4.5, 0., False)):
            bar = lambda t: replace(foe(x=1500, y=370), elements=Seen((3,), .9) if t > readable else Seen(None, 0.))
            port = Desk(lambda t: (dict(tags=(((960, 350), "嘟噜"),) if t < 2.5 else (), foes=(bar(t),) if t > 3 and t % 1.6 >= blink * .5 else ()), True))
            one = play.Play(port, minutes=.11 if waits else .2, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), elements=((3,),), telling=telling)
            one.run()
            with self.subTest(telling=telling, readable=readable, blink=blink):
                self.assertEqual(not waits, bool([t for t, turn in port.turned if abs(turn) == 72]))
                self.assertEqual(waits, any(not row.skip for row in one.tally.rows))

    BADGES = {"嘟噜": (3,), "加多利": (5,)}

    def test_goes_up_to_a_stranger_to_read_its_badge(self):
        """被惊动了、顶着血条的，十来米外圆标太小，颜色都冲淡了：先别解开，锁着它走近，认清了是要打的才打；是别的种类、圆标分不清种类的地方，一下都不碰。
        2026-12-22 实机上倒了一只，剩下两只就在十米外，两次「这只不打」，最后说打完了。"""
        for name, telling, kills in (("嘟噜", True, 1), ("加多利", True, 0), ("嘟噜", False, 0)):
            field = Meadow(((2, 13), name), badges=self.BADGES)
            field.mobs[0].bar = True
            end, port = field.play(minutes=1., elements=((3,),), telling=telling)
            with self.subTest(name=name, telling=telling):
                self.assertEqual((kills, kills), (end.kills, len(field.fallen)))
                self.assertEqual(kills, len(field.hits))
                self.assertNotEqual("打完了", end.text[-4:-1] if not kills else "")

    def test_a_stranger_right_here_that_cannot_be_read_is_let_go(self):
        """走到跟前圆标还是认不出：五秒就算了，不赖在那里，也不打。"""
        field = Meadow(((2, 9), "嘟噜"))
        field.mobs[0].bar = True
        end, port = field.play(minutes=1., elements=((3,),), telling=True)
        self.assertEqual(([], "unread"), (field.hits, end.why))
        self.assertLess(port.t - port.start, 40.)

    def test_a_blinking_stranger_does_not_get_more_time(self):
        """圆标一直认不出、血条又忽闪忽闪的：不能每闪一下就当成新来的一条，五秒从头算，在它跟前站上半分钟。"""
        count = play.Tally(whose=lambda x, y, t, kind, back: (None, True))
        TallyTests.looks(count, (5, [foe()], {}))
        count.rows[0].peered = 4.
        TallyTests.looks(count, (5, [], {}), (3, [foe(x=990)], {}), began=.5)
        self.assertEqual([4.], [row.peered for row in count.rows])

    def test_one_wrong_look_at_the_badge_is_not_enough_to_let_go(self):
        """圆标偶尔认错一眼：认成别的两次才放掉。"""
        self.assertEqual([True, True, False], [play._murky(play._Bar(960, 400, 100, 100, 100, 1., False, skip=True, odd=odd)) for odd in (0, 1, 2)])
        for wrong, kills in ((1, 1), (10 ** 6, 0)):
            field, looks = Meadow(((2, 9), "嘟噜"), badges=self.BADGES), []
            field.mobs[0].bar, scene = True, field.port.scene

            def shown(t):
                row, ui = scene(t)
                for foe in row["foes"]:
                    looks.append(foe.elements.value)
                return {**row, "foes": tuple(replace(one, elements=Seen((5,), .9)) if one.elements.value and sum(map(bool, looks)) <= wrong else one for one in row["foes"])}, ui
            field.port.scene = shown
            end, port = field.play(minutes=1., elements=((3,),), telling=True)
            with self.subTest(wrong=wrong):
                self.assertEqual(kills, end.kills)

    def test_somebody_seen_and_not_struck_is_said_out_loud(self):
        """看到过要打的，一只都没打着，转了一圈又看不到了：不能说打完了。"""
        field = Meadow(((0, 12), "嘟噜"))
        field.lockable, scene = False, field.port.scene
        field.port.scene = lambda t: ({**(got := scene(t))[0], "tags": got[0]["tags"] if t < 2. else ()}, True)
        end, port = field.play(minutes=1.)
        self.assertEqual((0, []), (end.kills, field.hits))
        self.assertNotIn(end.why, ("won",))
        self.assertIn("看到过", end.text)

    def test_nothing_fell_is_never_called_finished(self):
        """一只都没倒，结论就不能是打完了：认不清的说认不清，挥了几下它跑了的说没看到倒下。倒了一只、剩下的认不准，也要说一声。"""
        for more, said in (((((6, 16), "墙"),), "至少还有 1 只认不准的，没敢打"), ((((6, 16), "墙"), ((3, 17), "墙")), "至少还有 2 只认不准的，没敢打"), ((), "")):
            end, _ = Meadow(((0, 9), "嘟噜"), *more).play(minutes=1.)
            self.assertEqual(("won", 1), (end.why, end.kills))
            self.assertIn(said, end.text)
            self.assertEqual(bool(said), "认不准" in end.text)
        flees = lambda t: (dict(tags=(((960, 340), "嘟噜"),), star=(960, 480)) if t < 4 or not port.strikes() else {}, True)
        port = Desk(flees)
        with patch.object(play.Play, "_vanished", lambda self, *_: setattr(self, "prey", None)):         # 当它是自己跑掉的
            end = play.Play(port, minutes=.5, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利"))).run()
        self.assertTrue(port.strikes())
        self.assertEqual((0, "none"), (end.kills, end.why))
        self.assertIn("没看到有哪只倒下", end.text)

    def test_keeps_a_picture_of_everyone_left_alone(self):
        """每次决定不打它，都把它头上那一块存下来：名字认不清的、圆标认不清的、别的种类的。"""
        def kept(field, **more):
            seen = []
            field.play(minutes=1., diary=SimpleNamespace(row=lambda **row: None, picture=lambda *_: None, clip=lambda frame, box, why: seen.append((why, box)), folder=None, close=lambda: None), **more)
            self.assertTrue(all(box[0] < box[2] and box[1] < box[3] for _, box in seen), seen)
            return {why for why, _ in seen}
        self.assertEqual({"名字"}, kept(Meadow(((0, 12), "嘟噜"), misread=lambda t, text: "墙")))
        self.assertEqual({"名字"}, kept(Meadow(((0, 9), "加多利"))))
        stranger = Meadow(((2, 9), "嘟噜"))
        stranger.mobs[0].bar = True
        self.assertEqual({"圆标"}, kept(stranger, elements=((3,),), telling=True))
        other = Meadow(((2, 9), "加多利"), badges=self.BADGES)
        other.mobs[0].bar = True
        self.assertEqual({"血条"}, kept(other, elements=((3,),), telling=True))

    def test_half_of_a_double_badge_says_nothing(self):
        """要打的有两个圆标，被挡住一个、只认出另一个：不能说成对不上。"""
        port = Desk(lambda t: (dict(tags=(((960, 350), "嘟噜"),)) if t < 3 else dict(foes=(replace(foe(x=960, y=370), elements=Seen((3,), .9)),)), True))
        one = play.Play(port, minutes=.08, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")), elements=((3, 1),))
        one.run()
        self.assertEqual([False], [row.skip for row in one.tally.rows])

    def test_the_star_sits_where_somebody_else_just_was(self):
        """锁着的是不该打的那只，它的血条被挡住一秒多，白星就算到了旁边要打的那只头上：那颗星的正上方刚有过一条不该打的血条，不能信。隔了两三秒、或者它本来就在别处，才信。"""
        for x, gone, trust in ((985, 1.4, False), (985, 4., True), (1300, 1.4, True)):
            count = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes())
            count.tally.whose = lambda at, y, t, kind, back: (None, at == x)
            for k in range(60):
                t = 100 + .11 * k
                count.tally.take((foe(x=900, y=400), *((foe(x=x, y=420),) if t < 101 else ())), t)
                if t - 101 >= gone:
                    break
            with self.subTest(x=x, gone=gone):
                self.assertEqual(not trust, count._doubtful(foe(x=900, y=400, locked=True, star=(980, 520)), t))
        count.tally.turned(-25.)            # 镜头往左转了，画面上的都往右挪；上一轮那条在右边，挪出去了
        self.assertEqual([], [row for row in count.tally.shunned(t) if abs(row.x - 960) < 900])

    def test_the_star_may_be_on_the_one_next_to_it(self):
        """要打的那只顶着血条，紧挨着一只不该打的、没招惹过的，白星正好在它头顶名牌底下：不能当成锁着要打的那只就出手。"""
        for star, strikes in (((890, 480), False), ((945, 480), False), ((985, 480), True)):
            plates = lambda t: ((((960, 350), "嘟噜"),) if t < 2. else ()) + (((895, 350), "加多利"),)
            port = Desk(lambda t: (dict(foes=(foe(x=975, y=352, hp=100 - t, locked=t > 2.5, star=star if t > 2.5 else None),) if t >= 2. else (), tags=plates(t)), True))
            one = play.Play(port, minutes=.12, seed=1, lookout=Watch(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜", "加多利")))
            one.run()
            with self.subTest(star=star):
                self.assertEqual(strikes, bool(port.strikes()))

    def test_not_a_blow_until_it_has_been_in_sight_for_two_seconds(self):
        """跟前刚冒出来一只，它要是特殊的，图标得晚一会儿才亮。锁上了、走到跟前了也要等。"""
        field = Meadow(((0, 4), "嘟噜"))
        field.mobs[0].shown = 2.
        end, port = field.play(minutes=1., count=1)
        self.assertGreaterEqual(field.hits[0][0], 4.)

    def test_a_rare_name_stops_the_hand(self):
        """名牌上写着「异色嘟噜」，图标还没亮：一下都不许打。"""
        for name in ("异色嘟噜", "闪光嘟噜", "星彩嘟噜"):
            field = Meadow(((0, 9), name))
            look = play.Lookout()
            look._minimap, look.far = (lambda frame, t: False), (lambda frame, t: None)
            end, port = field.play(minutes=1., watch=look)
            with self.subTest(name):
                self.assertEqual(("special", []), (end.why, port.strikes()))

    def test_a_special_that_joins_the_fight_shows_only_one_line(self):
        """打起来以后，小地图上的图标、画面上的标记游戏都不显示。这时旁边重生出来一只特殊的，只看得到它头上那一行 SPECIAL：还是名牌、已经顶着血条的都一样，一下都不许落在它身上。"""
        for bar in (False, True):
            field = Meadow(((0, 8), "嘟噜"), ((2, 14), "嘟噜"), ((-2, 9), "嘟噜"), jumps=True)
            rare = field.mobs[2]
            rare.rare, rare.shown, rare.bar = True, 4., bar
            end, port = field.play(minutes=1., watch=quiet(), alone=True)
            with self.subTest(bar=bar):
                self.assertTrue(field.hits, "前面那只是普通的，照打")
                self.assertEqual(("special", []), (end.why, [t for t, mob in field.hits if mob is rare]))
                self.assertEqual({}, port.held)

    def joined(self, seed, blind=(4, 2), fresh=False, tall=0., beside=False):
        """打着打着冒出一只特殊的，返回它露面以后什么时候挨的打。几只、在哪、飞多高、什么时候冒出来都照 seed 随便摆。
        blind：它每露出来一回，血条的头几张、名牌的头几张画面认不出上面那一行；填一个数是每张画面都有这么大的机会认出来。fresh：它露面以前没有被惊动，头上是名牌；不然一露面就顶着血条。
        tall：这一群的名牌、血条都比身子高这么多米，走近了就在画面最上边。beside：不照时候，打倒了一只普通的以后，一秒里在它旁边冒出来。"""
        r = random.Random(seed)
        mine, spots, flies, looks, luck = r.randint(3, 6), [], {}, [], random.Random(seed + 1)
        while len(spots) <= mine:
            a, d = math.radians(r.uniform(-40, 40)), r.uniform(4, 14)
            at = d * math.sin(a), d * math.cos(a)
            spots += [at] * all(math.dist(at, one) > 1.8 for one in spots)
        for k in range(mine + 1):
            if r.random() < .5:
                flies[k] = lambda t, low=r.uniform(.2, 1.4), top=r.uniform(1.8, 4.), long=r.uniform(4, 14), off=r.uniform(0, 9): low + (top - low) * (.5 + .5 * math.sin((t + off) * 2 * math.pi / long))
        field = Team(*((at, "嘟噜") for at in spots), blow=r.choice((100., 45., 25.)), jumps=r.random() < .8, flies=flies, dark=r.uniform(.45, .9), wakes=r.uniform(.2, 1.1), tall={"嘟噜": tall} if tall else None)
        field.TOP_M, field.names = 2.3, heads.Names(self.KINDS, self.KINDS, anyone=True)
        rare, scene = field.mobs[-1], field.port.scene
        rare.rare, rare.shown = True, r.uniform(2.5, 14.)
        if beside:
            rare.shown, nth, wait, off = math.inf, r.randint(1, mine), r.uniform(0., 1.), (r.uniform(-1.5, 1.5), r.uniform(-1.5, 1.5))

        def shy(t):
            if rare.shown == math.inf and len(field.fallen) >= nth:
                rare.shown, rare.at = max(t, field.fallen[nth - 1][0] + wait), tuple(a + b for a, b in zip(field.hits[-1][1].at, off))
            if fresh and t < rare.shown:
                rare.stirred, rare.bar = math.inf, False
            row, ui = scene(t)
            spot = field.seen(rare) if rare.hp > 0 else None
            far = spot and math.dist(rare.at, field.at) > 10.           # 十米以外没有名牌
            row = {**row, "tags": tuple(tag for tag in row["tags"] if not far or abs(tag[0][0] - spot[0]) > 3)}
            if not isinstance(blind, tuple):
                return {**row, "rare": tuple(at for at in row["rare"] if luck.random() < blind)}, ui
            if not spot or not any(abs(x - spot[0]) < 3 for x in ([(bar.box[0] + bar.box[2]) / 2 for bar in row["foes"]] if rare.bar else [tag[0][0] for tag in row["tags"]])):
                return {**row, "rare": ()}, ui
            if not looks or t - looks[-1] > .05:
                looks[:] = [*(looks if looks and t - looks[-1] <= .5 else ()), t]
            return {**row, "rare": () if len(looks) <= blind[not rare.bar] else row["rare"]}, ui
        field.port.scene = shy
        one, port = field.play(run=False, alone=True, aloof=True, grand=True, minutes=1., count=mine, clear=lambda way, metres: True, watch=quiet())
        one.fingers.rnd = random.Random(seed)
        one.run()
        self.assertTrue(field.hits, "普通的照打")
        return [round(t - rare.shown, 2) for t, mob in field.hits if mob is rare]

    def test_a_bar_that_was_gone_is_looked_at_afresh(self):
        """锁着的那只在头顶、只看得到星，它的血条再露出来，对上了刚走出画面的另一条：以前借走人家看清过的五眼，只看一眼就挥刀。那只是特殊的，头几眼又正好没认出 SPECIAL，就挨了一刀。
        1413：普通的那条从画面最上边出去，不到半秒，特殊的正好在同一个地方露出来，也借走了（画面边上断开不到半秒也算断开，去掉这一条它就挨打）。"""
        for seed in (760, 1413):
            with self.subTest(seed=seed):
                self.assertEqual([], self.joined(seed))

    def crowd(self, looks, rare=None, scouted=True):
        """跟前四条血条一闪一闪（每条隔几眼就被挡住一下），正锁着一只剩一成血的。rare：第几眼起其中一条头上写着 SPECIAL。返回最后许不许挥。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True))
        one.healthy, one.scouted = 3, scouted
        for k in range(looks):
            one.port.t = one.port.ui_at = one.seen_t = t = 105. + .125 * k
            bars = [foe(x=960, y=300, size=28., hp=14., locked=True, star=(960, 410)), *(foe(x=x, y=260 + 20 * n, size=17. + n, hp=100.) for n, x in enumerate((640, 1240, 1500)) if (k + 3 * n) % 9 > 3)]
            one.heads.at = t
            with patch.object(one.heads, "look", lambda frame, bar, t, reader: rare is not None and k >= rare and bar.box[0] > 1300):
                one._think(play.Shot(dict(foes=tuple(bars), star=None, tags=()), t, True), True, True)
        return one.free

    def test_lets_its_kibo_finish_the_one_it_cannot_reach(self):
        """走不到跟前、已经锁着的：刚掉过血、才锁上没几秒的，站着让自己的奇波接着打；老不掉血的才放下。以前打了一两秒就放下，洞里的蝙蝠漏的就是它（2026-12-29 复审）。"""
        for hurt, since, dropped in ((1., 20., 0), (20., 3., 0), (20., 20., 1)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True), pet=True)
            one.port.t = one.port.ui_at = one.seen_t = t = 200.
            one.scouted, held = True, foe(x=960, y=300, size=20., hp=60., locked=True, star=(960, 410))
            row = SimpleNamespace(name="它")
            one.prey, one.tally.hurt_at = play._Prey(960, 410, t - since, t, True, since=t - since), t - hurt
            with self.subTest(hurt=hurt, since=since), patch.object(one.tally, "bar", lambda bar: row), patch.object(one, "_lock", return_value=True):
                self.assertTrue(one._perch(held, t))
                self.assertEqual(dropped, len(one.forsaken))

    def test_a_crowd_is_judged_as_a_whole(self):
        """十几只围着，血条你挡我、我挡你：一条一条数「看够没有」永远数不齐，锁着一只剩一成血的，半分钟一刀没挥（12-28 实机第 4 场）。改看整个跟前。看到一眼 SPECIAL 照旧不挥。"""
        self.assertTrue(self.crowd(40))
        self.assertFalse(self.crowd(8), "还没看够一秒半")
        self.assertFalse(self.crowd(40, rare=38))
        self.assertFalse(self.crowd(40, scouted=False), "来路没看清的，照旧一条一条数")
        with patch.object(play, "CROWD", 0), patch.object(play, "HURT_HP", 0.), patch.object(play, "SWEEP_M", math.inf):
            self.assertFalse(self.crowd(40), "老样子")

    def test_five_looks_are_not_enough(self):
        """头上那一行一半机会认不出来，两千种摆法里有三种，血条看满五眼、六眼都没写着 SPECIAL，就挥了；另外五千种里还有七种。现在两次细看中间的画面也看，看满十八眼。"""
        for seed in (760, 925, 940, 2501, 6052, 6320, 6352, 6362, 6420):          # 5587 现在头一刀以前它就冒出来了，一场都没打起来
            with self.subTest(seed=seed):
                self.assertEqual([], self.joined(seed, .5))
        for seed in (2, 925):               # 头十二张画面（半秒多）一直认不出来，后来才认得出。1372 现在头一刀以前它就冒出来了（等旁边大得多的那块名字读出来，play.NEARBY），一场都没打起来
            with self.subTest(blind=seed):
                self.assertEqual([], self.joined(seed, (12, 2)))

    def test_not_looked_at_enough_and_out_of_the_picture(self):
        """还没看够几眼，它的血条就从画面上边出去了，人还在跟前：以前眼前没有「没看够的」，就接着挥。"""
        for seed in (755, 1700):
            with self.subTest(seed=seed), patch.object(play, "CROWD", 0 if seed == 755 else play.CROWD):          # 755：人堆那条（第四轮）放过了它，强放特殊奇波的一千场里合起来没有多一场
                self.assertEqual([], self.joined(seed, (12, 2)))

    def test_a_line_out_of_the_picture_is_not_a_look(self):
        """旁边那条血条一直看得到，头上那一行却在画面上边外面：等于一眼都没看过，不是「没写」。以前只管正要打的那一条，旁边的不管，照挥（个子高的走近了、飞着的、挨着人冒出来的都这样）。
        隔得远的、那一行看得清的、早就看够了的，不碍事。"""
        for y, size, seen, free in ((60, 30., 0, False), (60, 8., 0, True), (300, 30., 0, True), (60, 30., 20, True)):
            one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True))
            one.healthy, bars = 3, lambda k: (foe(x=960, y=300, size=34., locked=True, star=(960, 410)), foe(x=1300, y=y if k >= seen else 120, size=size))
            for k in range(seen + 25):
                one.port.t = one.port.ui_at = one.seen_t = t = 105. + .125 * k
                one._think(play.Shot(dict(foes=bars(k), star=None, tags=()), t, True), True, True)
            with self.subTest(y=y, size=size, seen=seen):
                self.assertEqual(free, one.free)
        for seed, more in ((730, dict(tall=2.6)), (5276, dict(tall=2.6)), (5726, dict(tall=2.6)), (6276, dict(beside=True))):          # 认字全准，照样挨过刀的
            with self.subTest(seed=seed):
                self.assertEqual([], self.joined(seed, 1, **more))

    def test_a_plate_does_not_borrow_looks_from_the_one_before(self):
        """特殊的那只刚露出名牌，正好对上了不见了两秒半的、镜头一转挪走了的那一块：以前名字算认过、上面也算看过二十眼，当场就挥。3043：它一露面就顶着血条，对上了旁边普通的那块名牌，以前一眼都不用看。"""
        for seed, fresh in ((393, True), (833, True), (3043, False)):
            with self.subTest(seed=seed):
                self.assertEqual([], self.joined(seed, fresh=fresh))

    def test_seen_only_in_between_is_remembered(self):
        """中间那一张上认出来了：当场松手，这条血条以后也不打（下一眼它可能让树枝整条挡住）。旁边那条照旧。"""
        one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=heads.Names(self.KINDS, self.KINDS, anyone=True))
        one.healthy, bars = 3, (foe(x=960, y=300, size=34.), foe(x=1300, y=300, size=34.))
        for k in range(3):
            one.port.t = one.port.ui_at = one.seen_t = t = 105. + .125 * k
            one._think(play.Shot(dict(foes=bars, star=None, tags=()), t, True), True, True)
        one._go("forward")
        self.assertTrue(one.port.held)
        one._peep(dict(foes=bars, rare=(1300,)), t + .055)
        self.assertEqual(({}, [(960, False), (1300, True)]), (one.port.held, sorted((round(row.x), row.rare) for row in one.tally.rows)))

    def test_the_pictures_in_between_are_looked_at_too(self):
        """两次细看中间还有一张画面。新冒出来的那条，SPECIAL 只在中间那几张上认得出来：也要停手。"""
        for between in (True, False):
            field, slow = Meadow(((0, 8), "嘟噜"), ((-2, 9), "嘟噜"), jumps=True), []
            field.names = heads.Names(self.KINDS, self.KINDS, anyone=True)
            rare = field.mobs[1]
            rare.rare, rare.shown, rare.bar = True, 4., True
            one, port = field.play(run=False, minutes=.4, alone=True, count=2, watch=quiet())
            think, look = one._think, one.reader.special
            one._think = lambda *some: (slow.append(1), think(*some), slow.clear())
            one.reader.special = lambda frame, foe: look(frame, foe) if between and not slow and not isinstance(foe, Tag) else None
            end = one.run()
            with self.subTest(between=between):
                self.assertEqual(between, not [mob for _, mob in field.hits if mob is rare])
                self.assertEqual(between, end.why == "special")

    def test_half_of_a_rare_name_is_never_let_through(self):
        """「异色」两个字老是认错一个，SPECIAL 那行又被挡着：花多久也不能照资料放行。它被惊动了、换成血条，也一样不打。"""
        for bar, new, half in itertools.product((math.inf, 3.), (False, True), ("异包嘟噜", "呈彩嘟噜", "导色嘟噜")):
            field = (self.anyone if new else Meadow)(((0, 8), "嘟噜"), misread=lambda t, text: half)
            shown = field.scene
            field.port.scene = lambda t: (setattr(field.mobs[0], "bar", t > bar), shown(t))[1]
            end, port = field.play(minutes=.5, count=1, alone=True)
            with self.subTest(bar=bar, new=new, half=half):
                self.assertEqual([], port.strikes(), end.text)

    def test_let_through_gives_way_to_a_clear_no(self):
        """字一直认不出，照资料放行了；动手前最后认那一遍，认出来是别的种类：不打。旁边这时候冒出来一只别的种类，资料就靠不住了，也不打。"""
        for clear in (6.5, 7., 7.5, 8.):
            for beside in (False, True):
                field = Meadow(((0, 8), "嘟噜" if beside else "加多利"), *[((-4, 11), "加多利")] * beside, misread=lambda t, text: "" if t < clear or text == "嘟噜" else text)
                field.mobs[-1].shown = clear if beside else -math.inf
                end, port = field.play(minutes=.5, count=1, alone=True)
                with self.subTest(clear=clear, beside=beside):
                    self.assertEqual([], [t for t in port.strikes() if t > clear + .6], end.text)

    def test_the_star_is_not_dark_while_nobody_looks(self):
        """停手前的最后一眼正好没看到星（刀光盖着），然后一两秒没在看：那一两秒不算星灭了，不能因为这个数成打倒了一只。回来头一眼又没看到的也一样。"""
        for bar, again in ((False, False), (True, False), (False, True), (True, True)):
            dark = []
            port = Desk(lambda t: (dict(foes=(foe(size=29, locked=not dark, star=None if dark else (960, 520)),) if bar else (), star=None if dark or bar else (960, 470)), True))
            one = play.Play(port, minutes=2., seed=1, lookout=Watch(), reader=Eyes(), tall={"叶冠驼": 4.})
            while not port.strikes() and port.t < 120:
                one.strike(.3)
            dark.append(1)
            while one.out is None and port.t < 120:
                one.strike(.01)
            dark[again:] = []
            one.cease()
            port.t += 1.5
            seen = one.thought
            while again and one.thought == seen and port.t < 130:
                one.strike(.01)
            dark.clear()
            one.strike(.5)
            with self.subTest(bar=bar, again=again):
                self.assertEqual(0, one.tally.kills)

    def test_running_away_lets_go_of_the_lock_first(self):
        """暂停以后重新拿起手，锁定还在它身上：锁着往后走一秒才一米多，跑不开。看到星就先解开，解开了不再按。"""
        for bar in (False, True):
            field = Meadow(((0, 4), "嘟噜"))
            field.mobs[0].bar, field.lock, field.lit = bar, field.mobs[0], 0.
            one, port = field.play(run=False)
            with self.subTest(bar=bar):
                self.assertTrue(one.retreat())
                self.assertEqual((1, None), (len(port.pressed("target")), field.lock))
                self.assertGreater(math.dist(field.at, field.mobs[0].at), 14.)

    def test_a_plate_with_that_line_over_it_stops_the_hand(self):
        """闪光的名字上不写「闪光」，名牌和普通的只差上面那一行 SPECIAL。图标、标记都没看到，也一下都不许打。"""
        for alone in (False, True):
            field = Meadow(((0, 14), "嘟噜"))
            field.mobs[0].rare = True
            end, port = field.play(minutes=1., watch=quiet(), alone=alone)
            self.assertEqual(("special", []), (end.why, port.strikes()))

    def test_special_in_the_middle_of_it(self):
        field = Meadow(((0, 13), "嘟噜"), ((4, 15), "嘟噜"))
        end, port = field.play(minutes=1., watch=Watch(lambda t: play.NONE if t < 5. else play.FOUND))
        self.assertEqual("special", end.why)
        self.assertLessEqual(max(port.strikes(), default=0.), 5.2)
        self.assertEqual({}, port.held)

    def test_anyone_will_do_when_nobody_asked_for_names(self):
        """「打眼前这一群」没有单子：谁都行。"""
        field = Meadow(((0, 12), "加多利"), ((3, 14), "萤萤"), names=None)
        end, port = field.play(minutes=1.)
        self.assertEqual(("won", 2), (end.why, len(field.fallen)))

    def test_an_elite_that_joins_in_is_left_alone(self):
        """要打的还没招惹，巡逻的精英怪自己冲上来打人（2026-12-22 实机碰到过）：不碰它，也不当成要打的；要打的照样打完，打完跑开。
        它的等级高也不算数：那是它的，不是这一群的。"""
        cases = (1.5, ("嘟噜",), 100.), (4., ("嘟噜",), 100.), (4., None, 100.), (4., None, 25.), (1.5, ("嘟噜",), 25.)         # 走过去的路上、已经在打了；没有单子的「打眼前这一群」；一下打不倒的
        for (when, names, blow), hides in itertools.product(cases, (lambda t: False, lambda t: t % 1 < .6)):        # 贴着脸的时候，它的血条常常认不出来
            field = Meadow(((0, 13), "嘟噜"), ((4, 15), "嘟噜"), names=names, blow=blow, elite=(when, (-9., 6.)), hides=hides)
            end, port = field.play(minutes=1., count=2 if names else 0, level=30)
            with self.subTest(when=when, names=names, blow=blow, hides=hides(.1)):
                self.assertNotIn("野猪", {mob.name for _, mob in field.hits}, field.fallen)
                self.assertEqual(100., field.elite.hp)
                self.assertIn(end.why, ("won", "mixed", "retreat"), end.text)          # 锁不到要打的那只，就一直没法出手
                self.assertTrue(port.pressed("back"), "旁边那只还在追，打完要跑开")
                self.assertEqual({}, port.held)

    def test_some_kinds_are_elites_themselves(self):
        """资料里有八十多种本来就是精英，挨了一刀冒出来的就是精英的血条：单子上写着的，照样打完。单子上没有这种的，精英一律不打。"""
        for grand in (True, False):
            field = Meadow(((0, 12), "嘟噜"), ((3, 14), "嘟噜"), blow=40.)
            for mob in field.mobs:
                mob.kind = "精英"
            end, port = field.play(minutes=1., count=2, grand=grand)
            with self.subTest(grand=grand):
                self.assertEqual(2 if grand else 0, len(field.fallen), end.text)
        field = Meadow(((0, 13), "嘟噜"), ((4, 15), "嘟噜"), blow=40., elite=(1.5, (-9., 6.)))
        field.play(minutes=1., count=2, grand=True)
        self.assertEqual(100., field.elite.hp, "就算单子上有精英，路过的那只也不碰")

    def test_an_elite_that_bites_too_hard(self):
        """被它咬到血太少：照旧撤，不恋战，也不还手。"""
        field = Meadow(((0, 13), "嘟噜"), elite=(1., (0., 6.)), bite=30., blow=10.)
        end, port = field.play(minutes=1., count=1, policy=play.careful()[1])
        self.assertEqual("retreat", end.why, end.text)
        self.assertNotIn("野猪", {mob.name for _, mob in field.hits})
        self.assertTrue(port.pressed("back"))

    def test_an_elite_all_by_itself_is_what_the_user_meant(self):
        """人走到一只精英怪跟前点的「打眼前这一群」：眼前只有它，就是要打它。它的血条闪断了一会儿又冒出来，也还是它。"""
        for hides in (lambda t: False, lambda t: 1.4 < t < 2.2):
            field = Meadow(names=None, elite=(-1., (0., 5.)), bite=0., blow=25., hides=hides)
            end, port = field.play(minutes=1.)
            with self.subTest(hides=hides(2.)):
                self.assertEqual(("won", 0.), (end.why, field.elite.hp))

    def test_scouting_walks_up_but_never_strikes(self):
        """群落循环开打以前：找、认、走近都做，一下都不打。"""
        field = Meadow(((0, 13), "嘟噜"), ((-3, 16), "嘟噜"))
        one, port = field.play(run=False, count=2)
        got = [one.scout(.1) for _ in range(80)]
        self.assertEqual(2, got[-1])
        self.assertEqual([], port.strikes())
        self.assertLess(math.dist(field.at, field.mobs[0].at), field.HIT_M)
        one.strike(.3)
        self.assertTrue(field.hits, "走到跟前了，接着马上打得到")

    def test_scouting_an_empty_place(self):
        """还没重生：转满一圈没有，说零只。过一会儿冒出来了，再看得到。"""
        field = Meadow(((2, 10), "嘟噜"))
        field.mobs[0].shown = 20.
        one, port = field.play(run=False)
        while (seen := one.scout(.1)) is None:
            self.assertLess(port.t - port.start, 9.)
        self.assertEqual(0, seen)
        self.assertEqual(360, sum(turn for _, turn in port.turned), "五面，再转回来")
        while one.scout(.1) != 1:
            port.t += .3
            self.assertLess(port.t - port.start, 36.)
        self.assertIsNone(one.end)

    def test_scouting_never_counters(self):
        """只找、不打的时候，敌人头上闪黄光也只躲：反制也是一刀。"""
        port = Desk(lambda t: (dict(foes=(foe(),), alerts=(Alert("黄", 104.),) if 4 <= t < 4.7 else ()), True))
        one = play.Play(port, seed=1, lookout=Watch(), reader=Eyes())
        while port.t - port.start < 6.:
            one.scout(.1)
        self.assertEqual(([], 1), (port.strikes(), len(port.pressed("dodge"))))

    def test_scouting_does_not_count_a_passing_elite(self):
        """找到一半，路过的精英怪冲上来：头一眼还没认定它是路过的，也不能说「看到一只要打的」。"""
        field = Meadow(elite=(3., (0., 9.)), bite=0.)
        one, port = field.play(run=False)
        while port.t - port.start < 12.:
            self.assertFalse(one.scout(.1))

    def test_scouting_says_when_names_cannot_be_read(self):
        """有名牌，字一直认不出来：不能说成「没有重生」。"""
        field = Meadow(((0, 9), "嘟噜"), misread=lambda t, text: "石")
        one, port = field.play(run=False)
        while not one.unread:
            one.scout(.1)
            self.assertIsNone(one.sight())
            self.assertLess(port.t - port.start, 40.)
        self.assertEqual([], port.strikes())

    def test_scouting_turns_away_from_a_bright_wall(self):
        """小地图背后是一大片亮的墙，看不清：转开一点再看，不能站着等到放弃。"""
        field = Meadow(((0, 26), "嘟噜"))
        one, port = field.play(run=False, watch=Watch(lambda t: play.NONE if field.port.turned else play.UNSURE), goals=(lambda: (24., 0.),))
        while not port.pressed("forward"):
            one.scout(.1)
            self.assertLess(port.t - port.start, 12.)
        self.assertIsNone(one.end)

    def test_goes_to_where_they_live_first(self):
        """落在十二米外、背对着：名牌看不见。先照定位走到站位旁边再找。"""
        field = Meadow(((0, 26), "嘟噜"), ((3, 27), "嘟噜"), yaw=70.)

        def goal(home=(0., 24.)):
            off = math.degrees(math.atan2(home[0] - field.at[0], home[1] - field.at[1])) - field.yaw
            return math.dist(home, field.at), (off + 180) % 360 - 180
        end, port = field.play(minutes=1., count=2, goals=(goal,))
        self.assertEqual(("won", 2), (end.why, len(field.fallen)))
        self.assertLess(port.t - port.start, 26.)

    def test_squeezes_past_what_it_is_stuck_on(self):
        """12-23 19:13 那趟第 1 处：落在灌木和石壁的夹缝里，离站位 26 米，往前走一步没动，两秒后当「到了」就地找，29 秒一只没打。横着挪开再走；两边都挪不开的，才就地找。"""
        class Rock(Meadow):
            wide = 2.
            ditch = property(lambda self: 1. if abs(self.at[0]) < self.wide and self.at[1] < 1.1 else math.inf, lambda self, value: None)
        for wide, fell in ((2., 1), (99., 0)):
            field = Rock(((0, 26), "嘟噜"))
            field.wide, field.LOCK_M, field.TAG_M = wide, 10., 10.
            end, port = field.play(minutes=1., count=1, goals=(self.post(field, (0., 24.)),))
            with self.subTest(wide=wide):
                self.assertEqual(fell, len(field.fallen), end)
                self.assertLess(port.t - port.start, 40.)

    def test_cannot_get_any_closer_to_where_they_live(self):
        """前面有栅栏，或者认不出自己在哪：不耗在那里，就地找。"""
        for goal in (lambda: (12., 0.), lambda: None):
            field = Meadow(((0, 12), "嘟噜"))
            end, port = field.play(minutes=1., count=1, goals=(goal,))
            self.assertEqual("won", end.why)


class StarTests(unittest.TestCase):
    """星在谁身上、灭了多久。照真记录里的样子一眼一眼写死：两眼隔 0.11 到 0.2 秒，不是匀的；刀光盖住星最多两眼、四成一秒，锁定换人灭半秒以上。"""

    def begin(self, high=False, names=("嘟噜",), alone=False, **more):
        self.one = one = play.Play(Desk(still_shown()), lookout=Watch(), reader=Eyes(), names=names and heads.Names(names, ("嘟噜", "叶冠驼", "加多利")), alone=alone, tall={"叶冠驼": 4.} if high else {"嘟噜": .75}, **more)
        one.healthy = 3                     # 一开始就看清了血量，省得头几眼要一直喂
        return one

    def looks(self, *rows, struck=None):
        """rows 是 (第几秒, 血条, 没有血条认领的星, 名牌…)；struck 是第几秒挥了一刀，那以后的才看得到。"""
        one = self.one
        for t, foes, star, *tags in rows:
            one.port.t = one.port.ui_at = one.seen_t = 100. + t
            if struck and t >= struck and one.fingers.last.get("attack") != 100. + struck:
                one.fingers.last["attack"], one.fingers.count = 100. + struck, one.fingers.count + 1
            frame = dict(foes=tuple(foes), star=star, tags=tuple(tags))
            one.heads.take(frame, 100. + t, one.reader)
            one.heads.read(one.reader, None)
            one._think(play.Shot(frame, 100. + t, True), False, True)
            self.assertIsNone(one.end, t)
        return one.tally.kills

    @staticmethod
    def every(start, stop, step=.125):
        return [round(start + step * k, 3) for k in range(math.ceil((stop - start) / step))]

    # 主人 12-23 晚上三趟里数错的几截：(怎么错的, 该数几只, 哪几秒挥了刀, ((哪一秒, 转了几度；空的是按锁定), …), ((哪一秒, 血条, 星, 刚看到的名牌…), …))。
    # 血条是 (哪种, 剩几成血, 在镜头哪边, 圆标多大, 锁没锁着, 在第几行)；第几行记录里没有，照刚才那块名牌写的
    TRIPS = (
        ("一条血跟着星走到了新的一只身上", 2, (2.21, 2.61, 3.1, 3.45, 3.86, 4.2, 4.58), (), (
            (1.05, (), (1166, 608)), (1.23, (), (1121, 599)), (1.35, (("小怪", 56.5, 14, 28.9, 1, 340), ), None), (1.48, (("小怪", 56.3, 12, 30.0, 1, 340), ), None),
            (1.62, (("小怪", 45.4, 11, 30.9, 1, 340), ), None), (1.76, (("小怪", 30.6, 8, 25.1, 1, 340), ), None), (1.88, (("小怪", 29.5, 10, 24.7, 0, 340), ), None),
            (2.01, (("小怪", 30.5, 11, 25.7, 1, 340), ), None), (2.13, (), None), (2.26, (), None, (1312, 410)), (2.45, (), (1198, 559), (1198, 416)), (2.54, (), (1200, 551)),
            (2.66, (), (1204, 557), (1202, 410)), (2.82, (), (1209, 569), (1207, 414)), (2.93, (), None, (1207, 424)), (3.04, (), (1217, 583), (1214, 421)),
            (3.21, (), (1205, 575), (1212, 405)), (3.3, (), (1201, 568)), (3.42, (), (1193, 521), (1201, 395)), (3.61, (), (1197, 523), (1193, 344)), (3.66, (), None),
            (3.79, (), (1178, 626)), (3.92, (("小怪", 44.8, 13, 22.3, 1, 364), ), None), (4.04, (("小怪", 44.8, 12, 22.3, 1, 364), ), None), (4.16, (("小怪", 40.1, 10, 23.9, 1, 364), ), None),
            (4.29, (("小怪", 26.6, 9, 24.9, 1, 364), ), None), (4.42, (("小怪", 25.7, 11, 24.2, 1, 340), ), None), (4.54, (), (1135, 654)), (4.66, (), None), (4.85, (), None), (4.94, (), None),
            (5.07, (), None), (5.21, (), None), (5.32, (), None), (5.44, (), None), (5.58, (), None), (5.73, (), None), (5.9, (), None), (6.01, (), None), (6.13, (), None),)),
        ("刚倒的那只又活了", 2, (1.13, 1.54, 6.66, 7.35), ((4.43, 110), (4.66, None), (9.24, 72)), (
            (1.05, (), (815, 407), (812, 225)), (1.17, (), None, (801, 219)), (1.3, (), (803, 417), (795, 220)), (1.49, (), (792, 375), (789, 239)), (1.62, (), (791, 331), (780, 129)),
            (1.74, (), None), (1.89, (), (819, 388)), (2.02, (), (820, 318)), (2.14, (), (856, 288)), (2.27, (), None), (2.39, (), None), (2.58, (), None), (2.67, (), None),
            (2.8, (), None), (2.96, (), None), (3.05, (), None), (3.17, (), None), (3.34, (), None), (3.43, (), None), (3.56, (), None), (3.75, (), None), (3.86, (), None),
            (3.99, (), None), (4.11, (), None), (4.24, (), None), (4.5, (), None), (4.61, (), None, (982, 148)), (4.74, (), None, (978, 146)), (4.9, (), None, (982, 154)),
            (4.99, (), None, (987, 177)), (5.12, (), (996, 309), (992, 192)), (5.3, (), (1003, 303), (997, 188)), (5.39, (), (1007, 299), (1005, 171)), (5.52, (), (1015, 301), (1012, 167)),
            (5.68, (), (1025, 322), (1021, 175)), (5.81, (), (1033, 344), (1029, 191)), (5.93, (), (1040, 357), (1039, 204)), (6.11, (), (1054, 355), (1045, 199)),
            (6.24, (), (1067, 351), (1059, 184)), (6.36, (), (1063, 378), (1064, 185)), (6.49, (), (1070, 390), (1068, 195)), (6.61, (), (1074, 391), (1075, 190)),
            (6.71, (), (1075, 396), (1075, 191)), (6.86, (), (1141, 381), (1114, 173)), (6.96, (), (1182, 413)), (7.08, (), (1177, 329)), (7.27, (), (1190, 308)), (7.39, (), None),
            (7.52, (), None), (7.64, (("小怪", 4.7, 9, 31.8, 0, 193), ), None), (7.77, (("小怪", 4.9, 13, 30.4, 1, 340), ), None), (7.9, (), (1121, 336)), (8.03, (), None), (8.15, (), None),
            (8.27, (), None), (8.42, (), None), (8.55, (), None), (8.67, (), None), (8.8, (), None), (8.93, (), None), (9.05, (), None), (9.31, (), None), (9.42, (), None),)),
        ("一条记成两条", 0, (2.04, 3.41, 4.25, 4.66, 5.07, 5.85), (), (
            (1.08, (("精英", 93.8, 2, 53.1, 1, 340), ), None), (1.21, (("精英", 93.5, 13, 56.1, 0, 340), ), None), (1.34, (("精英", 95.6, 14, 55.5, 0, 340), ), None),
            (1.46, (("小怪", 89.2, 34, 64.9, 0, 340), ), None), (1.59, (("精英", 90.6, 25, 29.4, 1, 340), ("小怪", 100.0, 40, 14.1, 0, 340)), None),
            (1.73, (("精英", 90.5, 16, 24.6, 1, 340), ("小怪", 63.1, 26, 18.0, 0, 340), ("小怪", 10.5, 24, 15.4, 0, 340), ("小怪", 100.0, 21, 10.7, 0, 340)), None),
            (1.84, (("精英", 85.7, 15, 23.5, 1, 340), ("小怪", 88.9, 21, 14.6, 0, 340), ("小怪", 63.5, 17, 10.0, 0, 340)), None),
            (1.96, (("精英", 53.9, 14, 22.3, 1, 340), ("小怪", 52.7, 16, 10.0, 0, 340)), None), (2.09, (("精英", 85.8, 14, 21.6, 1, 340), ("小怪", 83.8, 16, 10.0, 0, 340)), None),
            (2.21, (("精英", 84.4, 13, 20.9, 0, 340), ), None), (2.35, (("精英", 85.0, 6, 21.8, 1, 340), ), None, (1183, 425)),
            (2.47, (("精英", 84.2, 5, 27.0, 1, 340), ("小怪", 100.0, 13, 13.0, 0, 445)), None),
            (2.59, (("精英", 84.2, 7, 29.0, 1, 340), ("小怪", 90.4, 15, 14.1, 0, 445), ("小怪", 80.8, 12, 10.5, 0, 445)), None),
            (2.71, (("精英", 84.3, 8, 29.3, 1, 445), ("小怪", 81.8, 12, 10.4, 0, 445)), None),
            (2.87, (("精英", 82.2, 9, 29.2, 0, 445), ("小怪", 86.5, 15, 14.1, 0, 445), ("小怪", 80.8, 11, 10.5, 0, 445)), None),
            (2.99, (("精英", 82.0, 10, 28.9, 1, 445), ("小怪", 82.1, 11, 10.5, 0, 445)), None), (3.24, (("精英", 82.1, 11, 28.6, 1, 445), ("精英", 61.2, 11, 10.5, 0, 445)), None),
            (3.32, (("精英", 82.0, 12, 28.4, 1, 340), ("精英", 46.9, 11, 10.0, 0, 340)), None), (3.43, (("精英", 81.8, 13, 28.1, 1, 340), ("小怪", 77.4, 10, 10.9, 0, 340)), None),
            (3.56, (("精英", 82.1, 14, 27.9, 1, 340), ("小怪", 15.2, 14, 14.2, 0, 340)), None), (3.69, (("精英", 81.9, 10, 28.2, 1, 340), ("小怪", 80.8, 7, 10.5, 0, 340)), None),
            (3.81, (("精英", 82.1, 9, 29.6, 1, 340), ("小怪", 83.3, 6, 10.5, 0, 340)), None),
            (3.94, (("小怪", 26.1, 10, 15.0, 1, 340), ("精英", 81.9, 10, 29.9, 0, 340), ("小怪", 87.8, 6, 10.0, 0, 340)), None), (4.08, (("精英", 82.7, 12, 29.5, 1, 340), ), None),
            (4.18, (("精英", 80.1, 13, 29.3, 1, 340), ("小怪", 70.3, 10, 15.0, 0, 340), ("小怪", 81.2, 5, 10.8, 0, 340)), None),
            (4.31, (("精英", 80.2, 14, 28.9, 1, 340), ("小怪", 34.2, 9, 15.0, 0, 340), ("小怪", 82.3, 5, 10.7, 0, 340)), None),
            (4.5, (("精英", 81.1, 15, 29.7, 1, 340), ("小怪", 75.9, 8, 15.7, 0, 340), ("小怪", 86.1, 4, 10.7, 0, 340)), None),
            (4.62, (("精英", 79.4, 11, 30.7, 1, 340), ("小怪", 75.4, 3, 15.9, 0, 340), ("小怪", 81.9, -1, 11.2, 0, 340)), None),
            (4.75, (("精英", 79.3, 11, 31.5, 1, 340), ("小怪", 100.0, 0, 18.5, 0, 340)), None),
            (4.88, (("精英", 80.0, 12, 31.1, 1, 340), ("小怪", 75.8, 2, 16.2, 0, 340), ("小怪", 80.5, -2, 11.8, 0, 340)), None),
            (5.0, (("精英", 78.5, 11, 30.9, 1, 340), ("小怪", 77.5, 0, 16.2, 0, 340), ("小怪", 80.5, -3, 11.8, 0, 340)), None),
            (5.12, (("精英", 77.7, 11, 31.1, 1, 340), ("小怪", 74.8, 0, 16.8, 0, 340), ("小怪", 82.6, -4, 11.6, 0, 340)), None),
            (5.26, (("精英", 78.0, 11, 31.0, 1, 340), ("小怪", 75.8, -1, 16.8, 0, 340), ("小怪", 81.6, -5, 11.8, 0, 340)), None),
            (5.37, (("精英", 74.0, 11, 31.0, 1, 340), ("小怪", 75.8, -2, 16.8, 0, 340), ("小怪", 81.8, -6, 11.9, 0, 340)), None),
            (5.5, (("精英", 74.5, 11, 30.8, 0, 340), ("小怪", 76.2, -3, 17.0, 0, 340), ("小怪", 81.8, -7, 11.9, 0, 340)), None),
            (5.64, (("精英", 73.7, 12, 30.3, 1, 340), ("小怪", 75.2, -3, 17.4, 0, 340), ("小怪", 81.8, -7, 11.9, 0, 340)), None),
            (5.76, (("精英", 71.2, 16, 30.5, 1, 340), ("小怪", 76.0, -2, 17.4, 0, 340), ("小怪", 81.1, -7, 12.2, 0, 340)), None),
            (5.87, (("精英", 71.8, 17, 29.3, 1, 340), ("小怪", 75.2, -5, 18.5, 0, 340)), None), (6.03, (("精英", 13.6, 17, 25.5, 1, 340), ("小怪", 77.0, -8, 18.2, 0, 340)), None, (719, 523)),
            (6.12, (("精英", 76.2, 14, 23.6, 1, 340), ("小怪", 81.0, -23, 14.2, 0, 340)), None),
            (6.25, (("精英", 70.4, 15, 24.5, 1, 340), ("小怪", 75.9, -13, 18.5, 0, 543), ("小怪", 82.1, -26, 14.3, 0, 340)), None),
            (6.37, (("精英", 71.4, 14, 23.6, 1, 340), ("小怪", 76.4, -15, 18.9, 0, 543), ("小怪", 81.4, -28, 15.3, 0, 340)), None),
            (6.5, (("精英", 66.7, 10, 25.1, 1, 340), ("小怪", 12.5, -16, 20.5, 0, 543), ("小怪", 81.4, -30, 15.9, 0, 340)), None),)),
        ("转出了画面", 0, (1.18,), (), (
            (1.01, (("精英", 50.2, -14, 30.9, 1, 340), ("小怪", 100.0, -27, 19.5, 0, 340)), None), (1.12, (("小怪", 100.0, -27, 19.6, 0, 340), ), (711, 247)),
            (1.25, (("小怪", 100.0, -24, 19.5, 0, 340), ), (747, 194)), (1.37, (("小怪", 100.0, -25, 19.6, 0, 340), ), (755, 176)), (1.5, (("小怪", 100.0, -26, 19.2, 0, 340), ), (764, 156)),
            (1.63, (("小怪", 86.8, -24, 19.5, 0, 340), ), (800, 143)), (1.75, (("小怪", 65.0, -22, 19.3, 0, 340), ), (853, 127)), (1.9, (("小怪", 43.5, -17, 15.5, 0, 340), ), (895, 200)),
            (2.03, (("小怪", 65.0, -18, 15.8, 0, 340), ), (905, 170)), (2.15, (("小怪", 65.1, -19, 17.4, 0, 340), ), (981, 212)), (2.28, (("小怪", 64.7, -23, 20.3, 0, 340), ), (1283, 289)),
            (2.4, (("精英", 30.1, 24, 25.1, 0, 340), ), (1526, 302)), (2.53, (("精英", 30.3, 16, 16.8, 1, 340), ), None), (2.65, (("精英", 30.4, 15, 15.1, 1, 340), ), None),
            (2.78, (("精英", 30.4, 15, 13.8, 1, 340), ), None), (2.9, (("精英", 30.2, 15, 13.2, 1, 340), ), None), (3.06, (("精英", 30.5, 15, 13.1, 1, 340), ), None),
            (3.15, (("精英", 30.3, 15, 13.5, 1, 340), ), None), (3.29, (("精英", 29.9, 15, 14.0, 1, 340), ), None), (3.47, (("精英", 30.1, 15, 14.9, 1, 340), ), None),
            (3.56, (("精英", 30.3, 15, 15.8, 1, 340), ), None), (3.68, (("精英", 30.5, 15, 16.7, 1, 340), ), None), (3.86, (("精英", 30.3, 15, 17.9, 1, 340), ), None),
            (3.96, (("精英", 29.9, 15, 18.8, 1, 340), ), None),)),
        ("只看到一眼的", 0, (3.7, 4.17), ((6.42, -72), (7.17, -72), (7.56, 13), (7.95, None)), (
            (1.0, (), (1028, 240), (1035, 137), (438, 263)), (1.12, (), (1025, 250), (1025, 137), (427, 241)), (1.22, (), (1021, 269)), (1.5, (), (1017, 284), (1021, 163)),
            (1.53, (), (1015, 276), (1015, 169)), (1.6, (), (1013, 266)), (1.94, (), (1005, 267), (1006, 151), (338, 245)), (1.99, (), (1007, 283)), (2.1, (), (1006, 300), (1006, 176)),
            (2.33, (), (1004, 307), (1004, 187)), (2.4, (), (1002, 302), (1002, 182)), (2.54, (), (1001, 299)), (2.76, (), (999, 303), (1000, 167)), (2.87, (), None, (997, 172)),
            (3.07, (), (992, 352), (993, 195)), (3.19, (), (986, 357), (987, 197)), (3.35, (), (981, 351)), (3.42, (), (977, 357), (983, 171)), (3.6, (), (968, 389), (974, 162)),
            (3.72, (), (944, 433), (954, 181)), (3.83, (), (927, 448)), (4.0, (), (905, 423)), (4.09, (), (917, 355)), (4.2, (), (914, 313)), (4.4, (), (920, 309)), (4.55, (), (916, 422)),
            (4.75, (), (929, 348)), (4.87, (), (918, 333)), (5.0, (("小怪", 4.3, -3, 28.1, 0, 190), ), None), (5.32, (), None), (5.7, (), None), (5.85, (), None), (5.92, (), None),
            (6.02, (), None), (6.19, (), None), (6.47, (), None), (6.61, (), None), (6.91, (), None), (7.32, (), None), (7.39, (), None, (1248, 307)), (7.87, (), None, (1090, 299)),
            (7.98, (), None),)),
    )

    def test_counts_real_trips_right(self):
        """头两截以前各少一只：倒了一只，血条跟着星走到了刚露出名牌的那只身上；前面倒的那只，让后来盯上的这只顶出来的血条「改了回来」。
        中间两截以前凭空多出来：一条血条忽大忽小记成了两条，没了一条；还剩六成多血的，镜头一转出了画面。最后一截只看到过一眼血条，还是不数，等有了更准的凭据再说。"""
        for why, kills, blows, turns, looks in self.TRIPS:
            one, most = self.begin(names=None, alone=True, aloof=True, grand=True), [0]
            one.heads.names = heads.Names(("小夜蝠",), ("小夜蝠",), anyone=True)
            for t, *what in sorted((*((t, "刀") for t in blows), *((t, "转", way) for t, way in turns), *((t, "看", *row) for t, *row in looks)), key=lambda row: row[0]):
                now = 100. + t
                if what[0] == "刀" or what[1] is None and what[0] == "转":
                    one.fingers.last["attack" if what[0] == "刀" else "target"], one.fingers.count = now, one.fingers.count + 1
                elif what[0] == "转":
                    one.heads.turning(now - .1)
                    one.heads.turned(what[1], now)
                    one.tally.turned(what[1])
                else:
                    _, foes, star, *tags = what
                    x = lambda side: 960 + 960 * math.tan(math.radians(side))
                    bars = foes and [foe(size=size, x=x(side), hp=hp, kind=kind, locked=bool(locked), y=y, star=(x(side), y + 150) if locked else None) for kind, hp, side, size, locked, y in foes]
                    most.append(self.looks((t, bars or (), star, *((at, "小夜蝠") for at in tags))))
            with self.subTest(why):
                self.assertEqual((kills, sorted(most)), (one.tally.kills, most), "数过的不能又改回去")

    def test_a_kill_not_counted_for_a_twin_is_written_down(self):
        """因为眼前有一条血一样多的才没数的，记一笔，只记一回：实机照左边的掉落对，对不上就把这一条去掉。"""
        one, notes = self.begin(names=None, alone=True, aloof=True, grand=True), []
        one.diary = SimpleNamespace(row=lambda **row: notes.append(row.get("alike")), clip=lambda *some: None)
        one.tally.alike.append(30)
        self.looks((1., (foe(x=900),), None), (1.12, (foe(x=900),), None))
        self.assertEqual([[30]], [said for said in notes if said])

    def test_a_flash_two_looks_long_is_still_a_flash(self):
        """两眼隔得长一点，盖住两眼就是四成五：星灭了多久从头一眼没看到它算起，不从最后一次看到它算。血条看得到的、血条出了画面只剩星的、刚从名牌换成血条的，都一样。"""
        bar = lambda locked, hp=100.: foe(x=900, hp=hp, locked=locked, star=(905, 520) if locked else None)
        plate = (900, 380), "嘟噜"
        for case, before, dark, back in (
                ("血条", [(t, [bar(True)], None) for t in self.every(8., 10.1)], [(10.15, [bar(False)], None), (10.3, [bar(False)], None)], (10.45, [bar(True)], None)),
                ("只剩星", [(t, [bar(True)], None) for t in self.every(8., 9.)] + [(t, [], (905, 520)) for t in self.every(9., 10.1)], [(10.15, [], None), (10.28, [], None)], (10.42, [], (905, 520))),
                ("刚顶上血条", [(t, [], (905, 520), plate) for t in self.every(8., 10.1)], [(10.15, [], None, plate), (10.3, [bar(False, 97.)], None)], (10.45, [bar(True, 97.)], None))):
            self.begin()
            self.looks((6.8, [], None, plate), *((t, [], (905, 520), plate) for t in self.every(7., 8.)), *before)
            after = [(t, *back[1:]) for t in self.every(back[0] + .125, 12.)]
            with self.subTest(case):
                self.assertEqual(0, self.looks(*dark, back, *after, struck=10.05))
                self.assertFalse(any(row.skip for row in self.one.tally.rows), "名字早认过了，不能又当成来历不明的")

    def anyone(self, **more):
        """普通的都打，单子上只有嘟噜，加多利本来就是精英；这一处单子上的圆标是风和光。"""
        one = self.begin(grand=True, badges=[(2, 8)], **more)
        one.heads.names = heads.Names(UnprovokedTests.KINDS, UnprovokedTests.KINDS, anyone=True, first=("嘟噜",), big=("加多利",))
        return one

    def test_the_star_comes_back_on_a_special_one_right_beside(self):
        """头一刀打倒了，星灭了三成半秒，在旁边一百五十点的一只身上亮起来：比刀光长一点，又没到「换了一只」的 0.45 秒。镜头还在跟着它转，它写着 SPECIAL 的名牌晚一眼才认到。
        以前只看这一眼星亮没亮，第二眼就当成还是原来那只，挥下去。"""
        one, plate = self.anyone(), lambda x: ((x, 380), "嘟噜")
        one.reader.special = lambda frame, it: (.7, (1085, 300)) if isinstance(it, Tag) and it.x > 1000 else None
        self.looks(*((t, [], (905, 520), plate(900)) for t in self.every(7., 9.3)), (9.375, [], None), (9.5, [], None), struck=9.)
        self.assertTrue(one.prey.near and one.prey.opened == 109.)
        self.assertFalse(self.struck((9.625, [], (1055, 520)), (9.75, [], (1085, 520)), (9.875, [], (1115, 520), plate(1110)), (10., [], (1145, 520), plate(1140)), struck=9.))

    def test_two_blows_and_closer_after_a_blink(self):
        """头一刀以后星灭过一眼（也许倒了、换了一只）：不接着挥满 1.4 秒，两下没动静就走近。"""
        one, plate = self.anyone(), ((900, 380), "嘟噜")
        self.looks(*((t, [], (905, 520), plate) for t in self.every(7., 9.1)), (9.125, [], None, plate), (9.25, [], (905, 520), plate), struck=9.)
        self.assertTrue(one.prey.near)
        self.looks((9.375, [], (905, 520), plate), (9.5, [], (905, 520), plate), struck=9.375)
        self.assertEqual((False, "forward"), (one.prey.near, one.leg and one.leg[0]))

    def test_the_star_comes_back_on_somebody_hidden(self):
        """星灭了三成半秒，在旁边亮起来，名牌、血条都让树枝挡着：可能是倒了、锁定换了一只，写没写 SPECIAL 看不到。以前镜头一停稳就当成原来那只接着挥。
        现在一下不挥，左右绕着看；五秒还看不到就解开重新找，不一直站着。"""
        one, plate, ways, t = self.anyone(), ((900, 380), "嘟噜"), set(), 9.625
        self.looks(*((t, [], (905, 520), plate) for t in self.every(7., 9.3)), (9.375, [], None), (9.5, [], None), struck=9.)
        while not one.prey.over:
            self.assertFalse(self.struck((t, [], (1055, 520)), struck=9.), t)
            ways.add(one.leg and one.leg[0])
            t += .125
            self.assertLess(t, 9.625 + play.PEEK + .5)
        self.assertLessEqual({"left", "right"}, ways)
        self.assertEqual("target", one.fingers.next[1].action)
        self.assertFalse(one.prey.head is not None and one.prey.head.out, "不记它的仇：名牌露出来了照样去打")

    def test_the_same_one_is_struck_again_once_it_is_seen(self):
        """星灭了三成半秒又在老地方亮着，名牌好好的：看清三眼、名字重新认过，半秒左右接着打。只漏了一眼的是刀光，不用重新看，名牌这会儿让树枝挡着也照打；两眼隔得长一点（0.165 秒）也一样，以前这样就算灭过四分之一秒。"""
        plate = (900, 380), "嘟噜"
        self.anyone()
        self.looks(*((t, [], (905, 520), plate) for t in self.every(7., 9.3)), (9.375, [], None), (9.5, [], None), struck=9.)
        self.assertFalse(self.struck((9.625, [], (905, 520), plate), (9.75, [], (905, 520), plate), struck=9.))
        self.assertTrue(self.struck(*((t, [], (905, 520), plate) for t in self.every(9.875, 10.4)), struck=9.))
        for lit, out, back in ((9.125, 9.25, 9.375), (9.11, 9.275, 9.44)):
            self.anyone()
            self.looks(*((t, [], (905, 520), plate) for t in self.every(7., 9.1)), (lit, [], (905, 520), plate), (out, [], None), struck=9.)
            with self.subTest(back=back):
                self.assertTrue(self.struck((back, [], (905, 520)), struck=9.))

    def test_a_stall_hides_the_star_going_out(self):
        """程序卡了 0.39 秒：这中间它倒了、锁定换到旁边一只让树枝挡着的身上，哪一眼都没看到星灭。以前第二眼就当成还是原来那只，挥下去。只卡了一小下的照打。"""
        one, plate = self.anyone(), ((900, 380), "嘟噜")
        self.looks(*((t, [], (905, 520), plate) for t in self.every(7., 9.1)), (9.11, [], (905, 520), plate), struck=9.)
        self.assertFalse(self.struck(*((t, [], (1055, 520)) for t in (9.5, 9.61, 9.72, 9.83)), struck=9.))
        self.assertGreater(one.prey.lost, 0.)
        self.anyone()
        self.looks(*((t, [], (905, 520), plate) for t in self.every(7., 9.1)), (9.11, [], (905, 520), plate), struck=9.)
        self.assertTrue(self.struck((9.36, [], (905, 520)), (9.47, [], (905, 520)), struck=9.))

    def test_one_let_through_without_a_name_is_let_through_again(self):
        """名字让草挡着，认了五遍都认不出、上面又没写着 SPECIAL，放行了，挥了一刀。星隔了一阵又亮：上面重新看清了就接着打。以前动过手就再也放不了行，六秒后标成不去。"""
        one, plate = self.anyone(), ((900, 380), "石")
        self.looks(*((t, [], (905, 520), plate) for t in self.every(4., 9.1)), struck=9.)
        self.assertTrue(one.prey.near and one.prey.looked)
        one.struck_at = 109.
        self.looks((9.125, [], None), (9.25, [], None), struck=9.)
        self.assertFalse(self.struck((9.375, [], (905, 520), plate), (9.5, [], (905, 520), plate), struck=9.))
        self.assertTrue(self.struck(*((t, [], (905, 520), plate) for t in self.every(9.625, 10.7)), struck=9.))

    def test_the_same_bar_after_a_long_gap(self):
        """两眼隔 0.4 秒，中间看不到锁定换没换人。星没灭过、血条在原处、血少了的，还是它；满血的、血多出来的、挪开了的、星灭过的，都从头看。"""
        locked = lambda hp, x=900: foe(x=x, hp=hp, locked=True, star=(x + 5, 520))
        for name, after, dark, again in (("掉了血", locked(45.), False, False), ("满血", locked(100.), False, True), ("血多了", locked(75.), False, True), ("挪开了", locked(45., 1050), False, True), ("星灭过", locked(45.), True, True)):
            one = self.anyone()
            self.looks(*((t, [locked(60.)], None) for t in self.every(7., 15.9, .4)))
            (row,) = one.tally.rows
            self.assertGreaterEqual(row.again, 18)
            self.looks(*([(16., [], None)] if dark else []), (16.2, [after], None), struck=15.9)
            with self.subTest(name):
                self.assertEqual(again, min((row.again for row in one.tally.rows), default=0) < 18)

    def test_doubt_is_lifted_when_the_blood_drops(self):
        """头一刀以后隔 0.38 秒看到的还是满血，说不准是不是它，先停手；下一眼血少了：是它，前面看过的都作数。"""
        one, bar = self.anyone(), lambda hp: foe(x=900, hp=hp, locked=True, star=(905, 520))
        self.looks(*((t, [bar(100.)], None) for t in self.every(7.02, 15.9, .38)))
        self.looks((16.14, [bar(100.)], None), struck=15.9)
        self.assertEqual(1, one.tally.rows[0].again)
        self.looks((16.52, [bar(80.)], None), struck=15.9)
        self.assertGreaterEqual(one.tally.rows[0].again, 18)

    def test_a_stuck_push_is_forgotten_once_the_lock_shows(self):
        """推了两回没动，正要按一下解开，星认出来了：锁着的就是它。以前这个数一直留着，打到一半血条冒出来、星漏看一眼，就把正打着的这只解开。"""
        plate = (900, 380), "嘟噜"
        for shown in ("星", "血条"):
            one, bar = self.anyone(), foe(x=900, hp=70., locked=True, star=(905, 520))
            self.looks(*((t, [], (905, 520), plate) for t in self.every(7., 8.1)))
            one.yoked, one.yoked_at = 2, 108.
            self.looks((8.125, [], (905, 520), plate) if shown == "星" else (8.125, [bar], None))
            with self.subTest(shown=shown):
                self.assertEqual(0, one.yoked)
                self.looks(*((t, [bar], None) for t in self.every(8.25, 9.)), (9., [], None))
                self.assertEqual([], one.port.pressed("target"))
                self.assertFalse(one.fingers.next and one.fingers.next[1].action == "target")
        one = self.anyone()
        one.yoked, one.yoked_at = 2, 100.
        self.assertEqual((True, False), (one._yoked(101.), one._yoked(103.)), "隔久了不作数")
        self.assertTrue(one._lock(101., "试"))
        self.assertEqual(0, one.yoked, "按过锁定，从头算")

    def test_a_summoned_kibo_may_fell_it_while_we_wait(self):
        """放出去的奇波自己接着打：我们停手两秒，它把锁着的打倒了，锁定跳到旁边一只让树枝挡着的身上。电脑慢，没看到星灭：一样要重新看清是谁。只普攻的，没挥过刀就不会换。"""
        for last, again in (("command_kibo", True), ("skill", True), ("attack", False)):
            one = self.anyone()
            one.fingers.last[last] = 109.
            self.looks(*((t, [foe(x=900, locked=True, star=(905, 520))], None) for t in self.every(7., 12.2, .4)))
            with self.subTest(last=last):
                self.looks((12.2, [], (1055, 520)))
                self.assertEqual(again, one.unlit > play.BLOTTED)
                if again:
                    self.assertFalse(self.struck((12.6, [], (1055, 520)), (13., [], (1055, 520)), (13.4, [], (1055, 520))))

    def test_a_last_bit_on_a_plate_we_know_is_ours(self):
        """十秒前路过一只单子外的精英。照名牌打的（星认不出来）、电脑慢两眼隔 0.4 秒的，名牌早认准是单子上的，挨了一刀、血条头一回冒出来就只剩 6%：是它，接着打。没见过名牌的照旧不打。"""
        plate = (900, 380), "嘟噜"
        for star, step, known, skip in ((None, .125, True, False), ((905, 520), .4, True, False), (None, .125, False, True)):
            one = self.anyone()
            self.looks(*((t, [], star, *([plate] if known else [])) for t in self.every(7., 9.1, step)), struck=9.)
            one.company_at = 99.
            self.looks((9.1 + step / 2, [foe(x=905, hp=6., locked=True, star=(905, 520))], None), struck=9.)
            with self.subTest(star=star, step=step, known=known):
                self.assertEqual([skip], [row.skip for row in one.tally.rows])

    def test_almost_felled_by_our_own_blow_is_ours(self):
        """十秒前路过一只单子外的精英。锁着的普通奇波挨了一刀，冒出来的血条只剩 6%：一直锁着，是谁早就知道，接着打；以前当成那只精英，解开不打。刀光盖住一眼的也一样。
        星隔了半秒才亮的说不准，精英一秒多以前还在旁边的也说不准，照旧不打。"""
        for passed, dark, skip in ((99., (), False), (99., (9.125,), False), (99., (9.125, 9.25, 9.375), True), (107.5, (), True)):
            one = self.anyone()
            self.looks(*((t, [], (905, 520), ((900, 380), "嘟噜")) for t in self.every(7., 9.1)), struck=9.)
            one.company_at = passed
            self.looks(*((t, [], None) for t in dark), struck=9.)
            self.looks((9.125 + .125 * len(dark), [foe(x=905, hp=6., locked=True, star=(905, 520))], None), struck=9.)
            with self.subTest(passed=passed, dark=dark):
                self.assertEqual([skip], [row.skip for row in one.tally.rows])

    def test_a_tall_one_after_a_long_flash_is_seen_from_further_back(self):
        """个子高的站在跟前，名牌本来就在画面上边外面。星灭过三成半秒：锁着往后退，看得到名牌、认清了，再走回去打。不能干站着，也不能不看就挥。"""
        one, ways = self.begin(high=True), set()
        kinds = (*UnprovokedTests.KINDS, "叶冠驼")
        one.heads.names = heads.Names(kinds, kinds, anyone=True)
        self.looks(*((t, [], (1150, 420), ((1140, 150), "叶冠驼")) for t in self.every(5., 6.5)), *((t, [], (1150, 385)) for t in self.every(6.5, 8.)))
        one.prey.near, one.prey.left = True, 0.
        self.looks(*((t, [], (1150, 385)) for t in self.every(8., 9.3)), (9.375, [], None), (9.5, [], None), struck=9.)
        for t in self.every(9.625, 11.):
            self.assertFalse(self.struck((t, [], (1150, 385)), struck=9.), t)
            ways.add(one.leg and one.leg[0])
        self.assertIn("back", ways)
        self.looks(*((t, [], (1150, 385), ((1150, 150), "叶冠驼")) for t in self.every(11., 12.5)), struck=9.)
        self.assertEqual((0., "forward"), (one.prey.lost, one.leg and one.leg[0]))

    def test_a_bar_back_together_with_the_star_is_looked_at_afresh(self):
        """血条和星一起没了三成半秒，又在差不多的地方一起冒出来，血也差不多：可能是旁边早先挨过一下的另一只。以前不到半秒的算没断开，看清过的眼数接着用，当场就挥。"""
        one, swung = self.anyone(), []
        legs, bar = one._legs, lambda x, hp: (foe(x=x, hp=hp, locked=True, star=(x + 5, 520)),)
        rows = [(t, bar(900, 70.)) for t in self.every(7., 9.3)] + [(9.375, ()), (9.5, ())] + [(t, bar(940, 75.)) for t in self.every(9.625, 12.6)]
        for t, bars in rows:
            one.port.t = one.port.ui_at = one.seen_t = 100. + t
            if t == 9.:
                one.fingers.last["attack"], one.fingers.count = 109., one.fingers.count + 1
            frame, got = dict(foes=bars, star=None, tags=()), []
            one.heads.take(frame, 100. + t, one.reader)
            with patch.object(one, "_legs", lambda foes, now, ready: (got.append(legs(foes, now, ready)), got[-1])[1]):
                one._think(play.Shot(frame, 100. + t, True), True, True)
            swung += [t] if got and got[-1] and one.free else []
        self.assertTrue([t for t in swung if t < 9.3], "本来看够了，照打")
        self.assertEqual([], [t for t in swung if 9.3 < t < 11.])
        self.assertTrue([t for t in swung if t > 11.6], "重新看够十八眼，接着打")

    def test_an_elite_leaps_in_under_the_star(self):
        """头一刀以后，单子外的精英扑到前面，它的血条正好在星上方、说锁着的是它；要打的那块名牌离星更近，镜头还在挪。星可能在精英身上：认出是它以后一下都不挥。"""
        one = self.anyone()
        plate = lambda x: ((x, 380), "嘟噜")
        elite = lambda x: replace(foe(x=x + 40, size=30, kind="精英", locked=True, star=(x, 520)), elements=Seen((9,), .9))
        at = lambda t: round(905 + 34 * (t - 9.) / .125)
        self.looks(*((t, [], (905, 520), plate(900)) for t in self.every(7., 9.1)), *((t, [elite(at(t))], None, plate(at(t))) for t in self.every(9.125, 9.45)), struck=9.)
        self.assertTrue(any(row.alien for row in one.tally.rows))
        self.assertFalse(self.struck(*((t, [elite(at(t))], None, plate(at(t))) for t in self.every(9.5, 10.3)), struck=9.))

    def test_the_blow_that_felled_it_counts_too(self):
        """头一只 100、70、45，最后一下就没了：连段末尾那一下打掉了 45，不能只记前面的 30。第二只剩 55，再来那么一下、暴击一回就倒，不连点。"""
        one = self.begin(names=None)
        bar = lambda hp: [foe(x=900, hp=hp, locked=True, star=(905, 520))]
        self.looks(*((t, bar(100. if t < 8. else 70. if t < 8.5 else 45.), None) for t in self.every(7., 9.)), *((t, [], None) for t in self.every(9., 11.1)), struck=9.)
        self.assertEqual((1, 45.), (one.tally.kills, one.smash))
        self.looks((11.125, bar(55.), None), (11.25, bar(55.), None), struck=9.)
        self.assertFalse(one._sturdy())
        self.looks((11.375, bar(99.), None), (11.5, bar(99.), None), struck=9.)
        self.assertTrue(one._sturdy(), "血还多的照样连点")

    def test_an_elite_down_to_its_last_bit_is_still_the_same_elite(self):
        """单子外的精英只剩一丝血，血条照灰槽认成了小怪：还是它，不能就此当成要打的。血条断了一阵、再认出来时只剩一丝血的，也多半是它。"""
        elite = replace(foe(x=900, size=22, hp=40., kind="精英", locked=True, star=(905, 520)), elements=Seen((9,), .9))
        last = foe(x=900, hp=3., locked=True, star=(905, 520))
        for gap in (0., 1.5):
            one = self.anyone()
            one._unlock = lambda *some, **more: None            # 这里没有手，按不下去，免得算成解开了好多回
            self.looks(*((t, [elite], None) for t in self.every(7., 8.)))
            self.assertEqual([(True, True)], [(row.alien, row.skip) for row in one.tally.rows])
            self.looks(*((t, [], None) for t in self.every(8., 8. + gap)))
            with self.subTest(gap=gap):
                self.assertFalse(self.struck(*((t, [last], None) for t in self.every(8. + gap, 11. + gap))))
                self.assertEqual([True], [row.skip for row in one.tally.rows])

    def test_the_last_bit_and_then_nothing(self):
        """磨了二十秒才打到 7%，血条是照灰槽认的，它倒了：星灭了就是倒了，不对着空地再挥两秒，原地可能刚冒出来一只。"""
        one = self.begin(names=None)
        bar = lambda t: [foe(x=900, hp=max(7., 100. - 4.65 * (t - 7.)), locked=True, star=(905, 520))]
        with patch.object(play, "HELD_UP", 99.):        # 这里没有真的放哨，一直不许挥，别当成「一直没法动手」收场
            self.looks(*((t, bar(t), None) for t in self.every(7., 27.1)), struck=26.9)
        self.assertTrue(one.near)
        self.looks(*((t, [], None) for t in self.every(27.125, 28.3)), struck=26.9)
        self.assertFalse(self.struck(*((t, [], None) for t in self.every(28.375, 29.2)), struck=26.9))

    def test_a_blow_struck_during_the_flash_counts(self):
        """头一刀没打倒，刀光盖住星的时候又挥了一刀，它倒了：锁一直在它身上，第二刀也是锁着打的。"""
        self.begin(names=None)
        bar = lambda locked: foe(x=900, locked=locked, star=(905, 520) if locked else None)
        self.looks(*((t, [bar(True)], None) for t in self.every(8., 10.1)))
        self.looks((10.15, [bar(False)], None), (10.3, [bar(False)], None), (10.45, [bar(True)], None), *((t, [], None) for t in self.every(10.6, 12.5)), struck=10.28)
        self.assertEqual(1, self.one.tally.kills)

    def test_a_lock_it_never_pressed_is_still_a_lock(self):
        """战斗界面一闪、暂停过，快手就是半路新建的：游戏里早就锁着一只，它自己一回都没按过。打倒那只，星在三十多度外亮起来，底下没有名牌、没有血条（可能就是特殊的）：刀跟着锁走，不许打。"""
        one, bar = self.begin(), lambda hp: [foe(x=900, hp=hp, locked=True, star=(905, 520))]
        one.heads.names = heads.Names(UnprovokedTests.KINDS, UnprovokedTests.KINDS, anyone=True)
        self.looks(*((t, bar(100.), None) for t in self.every(8., 9.1)), struck=9.)
        self.looks(*((t, bar(50.), None) for t in self.every(9.125, 10.2)), struck=9.)
        self.looks(*((t, [], None) for t in self.every(10.25, 10.7)), struck=10.05)
        self.assertEqual((-math.inf, True), (one._pressed(), one.near))
        self.assertFalse(self.struck(*((t, [], (1600, 470)) for t in self.every(10.75, 11.3)), struck=10.05))

    def test_a_star_that_drifts_aside_is_still_the_same_one(self):
        """没按过锁定，星在画面中间，当成锁着谁在盯；它往旁边一挪出二十度，不能忽然说没锁着，转头去打眼前那只：刀还是跟着锁走。"""
        one = self.begin()
        one.heads.names = heads.Names(UnprovokedTests.KINDS, UnprovokedTests.KINDS, anyone=True)
        self.looks(*((t, [], (1000, 480)) for t in self.every(7., 8.)))
        self.assertTrue(one.prey.held)
        self.assertFalse(self.struck(*((t, [foe(x=940, size=34.)], (1500, 480)) for t in self.every(8., 10.))))

    def test_locked_from_now_on_only(self):
        """一直看得到、没锁着的，星到了它身上，从这一眼才算锁着；刚冒出来的才可能是早就锁着的。"""
        count = play.Tally()
        for k in range(8):
            count.take([foe(x=900, locked=k > 5)], .125 * k, since=.1, lock=True)
        count.take([foe(x=900, locked=True), foe(x=1300)], 1., since=.1, lock=True)
        count.take([foe(x=900), foe(x=1300, locked=True)], 1.125, since=.1, lock=True)
        self.assertEqual([.75, 1.125], [row.held for row in sorted(count.rows, key=lambda row: row.x)])
        count.take([foe(x=900), foe(x=1300), foe(x=600, locked=True)], 1.25, since=.1, lock=True)
        self.assertEqual(.1, min(count.rows, key=lambda row: row.x).held)

    def struck(self, *rows, **more):
        """喂这几眼，返回有没有哪一眼说「够得着，打」。"""
        said, legs = [], self.one._legs
        with patch.object(self.one, "_legs", lambda foes, t, ready: (said.append(legs(foes, t, ready)), said[-1])[1]):
            self.looks(*rows, **more)
        return any(said)

    def barred(self, *over, name="嘟噜", **more):
        """一只早就认清了、顶着血条的，锁着它站在跟前，10.05 秒挥了一刀。over 是一直在眼前的名牌。"""
        self.begin(names=(name,), **more)
        self.looks((6.8, [], None, ((900, 380), name), *over), *((t, [], (905, 520), ((900, 380), name), *over) for t in self.every(7., 8.)),
                   *((t, [foe(x=900, locked=True, star=(905, 520))], None, *over) for t in self.every(8., 10.25)), struck=10.05)
        self.one.near = True

    def test_the_bar_goes_out_one_look_before_the_star(self):
        """顶着血条的那只倒下，血条比星先没一眼（真记录里两次都是），半秒后星在一只没名牌、没血条的身上亮起来：是谁不知道，名字、「已经到了跟前」都不能跟过去。"""
        for dark in (.375, .5, .75):
            for name, high in (("嘟噜", False), ("叶冠驼", True)):
                self.barred(name=name, high=high)
                back = 10.375 + dark
                self.looks((10.25, [], (905, 520)), *((t, [], None) for t in self.every(10.375, back - .01)), struck=10.05)
                with self.subTest(dark=dark, name=name):
                    self.assertFalse(self.struck(*((t, [], (960, 470)) for t in self.every(back, back + 1.)), struck=10.05))
                    self.assertEqual(1, self.one.tally.kills)

    def test_somebody_elses_plate_right_over_the_star_that_went_out(self):
        """星灭了三四成秒又亮，比刀光盖住的长一点、比倒下的短一点：正上方立着一块别人的名牌，就当换了一只。只灭了一眼的还是它。"""
        other = (962, 340), "加多利"
        for dark, still in ((.125, True), (.25, False), (.36, False)):
            self.barred(other, name="叶冠驼", high=True)
            self.looks(*((t, [], (905, 520), other) for t in self.every(10.25, 10.9)), struck=10.05)
            back = 11. + dark
            with self.subTest(dark=dark):
                self.assertEqual(still, self.struck(*((t, [], None, other) for t in self.every(11., back - .01)), *((t, [], (960, 500), other) for t in self.every(back, back + .5)), struck=10.9))

    def test_a_short_one_whose_bar_cannot_be_seen_is_not_struck(self):
        """矮的挨得再近，血条也在画面里。只剩一颗星：绕着看，等它露出来再打；五秒还不露，就不敢说是它了。"""
        self.barred()
        self.assertFalse(self.struck(*((t, [], (905, 520)) for t in self.every(10.25, 11.5)), struck=10.05))
        self.assertIsNotNone(self.one.prey.row)
        self.assertTrue(self.struck(*((t, [foe(x=900, locked=True, star=(905, 520))], None) for t in self.every(11.5, 12.)), struck=10.05), "血条露出来了，接着打")
        self.assertFalse(self.struck(*((t, [], (905, 520)) for t in self.every(12., 17.6)), struck=10.05))
        self.assertEqual((None, None), (self.one.prey.row, self.one.prey.head))

    def test_back_and_forth_gets_nowhere(self):
        """2026-12-23 16:43 那趟第 12 场：77 秒挥了 15 下，一只没倒，「走过去」「打」「等它降下来」来回换了九次，每换一次又从头等。二十五秒没有进展就收尾。
        眼前还有一只离地低的，不收；看着像有特殊奇波、站着等的那一阵不算。"""
        def went(low=False, doubt=0.):
            one, t = self.begin(), 7.
            one.swaps = play.SWAPS          # 换去打低的另有测试
            one.heads.names = heads.Names(("嘟噜",), ("嘟噜",), anyone=True)
            while one.end is None and t < 7. + play.FUTILE + 12.:
                phase = t % 3.4                 # 高、看着够得着、灭一下，来回换
                star = None if phase > 2.9 else (705, 100) if phase < 1.6 else (705, 560)
                tags = [((705, 440), "嘟噜")] * (phase >= 1.6 and phase <= 2.9) + [((1200, 420), "嘟噜")] * low
                one.port.t = one.port.ui_at = one.seen_t = 100. + t
                frame = dict(foes=(), star=star, tags=tuple(tags))
                one.heads.take(frame, 100. + t, one.reader)
                one.heads.read(one.reader, None)
                one._think(play.Shot(frame, 100. + t, True), False, not 10. < t < 10. + doubt)
                t += .125
            return one.end and one.end.why, t - 7.
        self.enterContext(patch.object(play, "HOVER", math.inf))        # 等两秒就先放下的，走不到这里
        why, took = went()
        self.assertEqual("high", why)
        self.assertTrue(play.FUTILE <= took <= play.FUTILE + 3.5, took)
        self.assertGreater(went(low=True)[1], play.FUTILE + 6.)
        self.assertTrue(play.FUTILE + 5. <= went(doubt=5.)[1] <= play.FUTILE + 8.5)

    def test_a_star_in_the_sky_without_a_plate_is_not_struck(self):
        """同一场：名牌高出了画面，只剩一颗星，在画面最上边。不挑种类的时候也算飞得太高，不对着天上挥。星在中间的是还没看到名牌，走近了看。"""
        for y in (100, 560):
            self.begin()
            self.one.heads.names = heads.Names(("嘟噜",), ("嘟噜",), anyone=True)
            with self.subTest(y=y):
                self.assertFalse(self.struck(*((t, [], (705, y)) for t in self.every(7., 9. if y == 100 else 11.))))
                self.assertEqual(y == 100, self.one.prey.high)
        self.begin(high=True)               # 早就顶着血条、不知道是哪种的也一样：这里住着个子特别高的，不等于它就是
        self.one.heads.names = heads.Names(("嘟噜", "叶冠驼"), ("嘟噜", "叶冠驼"), anyone=True)
        self.looks(*((t, [foe(x=705, y=150, locked=True, star=(705, 260))], None) for t in self.every(7., 8.)))
        self.assertFalse(self.struck(*((t, [], (705, 100)) for t in self.every(8., 9.75))))

    def test_a_star_that_has_just_gone_out_may_still_be_locked(self):
        """四趟真记录：星灭了不到 0.6 秒就按「锁定」的 12 回，10 回按完再没亮：锁还在，只是让什么挡住了，这一按成了解开。灭满 0.9 秒才再按；自己特意解开的不用等。"""
        plate = (900, 380), "嘟噜"
        waits = lambda: bool(self.one.fingers.next and self.one.fingers.next[1].action == "target")
        self.begin()
        self.looks(*((t, [], (905, 520), plate) for t in self.every(7., 9.)), *((t, [], None, plate) for t in self.every(9., 9.76)))
        self.assertFalse(waits())
        self.assertEqual("forward", self.one.leg and self.one.leg[0], "等的时候照样朝它走")
        self.looks(*((t, [], None, plate) for t in self.every(9.875, 10.1)))
        self.assertTrue(waits())

    def test_nobody_is_struck_unseen(self):
        """不挑种类的时候，锁定跳到一只名牌、血条都挡住了的身上：上面写没写 SPECIAL、叫什么，一眼都没看过，不许挥。打起来以后小地图图标不显示，只剩这一样。实机一趟里对着光秃秃的星挥了十九刀。
        看到过一眼名牌的可以；旁边另一只的血条、名牌不算看过它的。隔得远的往前走，在脚边的左右绕着看，不往后退；最多十五秒，放过它。"""
        beside, plate = [foe(x=1500, size=12)], ((900, 500), "嘟噜")
        for foes, tags, y, want in ((beside, [], 640, False), ([], [], 640, False), ([foe(x=1040, y=420, size=12)], [], 640, False), ([], [((1250, 420), "嘟噜")], 640, False), ([], [], 480, False), (beside, [plate], 640, True)):
            self.begin(high=True)               # 单子是全部种类，里面总有个子特别高的
            self.one.heads.names, legs = heads.Names(("嘟噜", "叶冠驼"), ("嘟噜", "叶冠驼"), anyone=True), set()
            for t in self.every(7., 12.):
                got = self.struck((t, foes, (905, y), *(tags if tags != [plate] or t < 8. else [])))
                legs.add(self.one.leg and self.one.leg[0])
                if got:
                    break
            with self.subTest(battle=bool(foes), tags=tags, y=y):
                self.assertEqual(want, got)
                self.assertTrue(want or legs == ({None, "forward"} if y < 600 else {None, "left", "right"}), legs)
                self.assertGreaterEqual(self.one.sight() or 0, 1, "锁着一只，就是一只")

    def test_a_plate_too_close_to_be_its_own_does_not_count(self):
        """星的上方三四十点有一块名牌：照它挂的高低算，那只得在三十米外，星不可能是它的。锁着的这只还是没看过，不许挥。"""
        for gap in (30, 40):
            self.begin()
            self.one.heads.names = heads.Names(("嘟噜",), ("嘟噜",), anyone=True)
            with self.subTest(gap=gap):
                self.assertFalse(self.struck(*((t, [], (905, 520), ((905, 520 - gap), "嘟噜")) for t in self.every(7., 12.))))

    def test_a_bar_first_read_as_an_elite_may_still_be_the_doubtful_one(self):
        """名字里认出过「彩」字的那只，名牌没了一秒多，冒出来一条血条，头一眼读成精英：以前精英那一支不问有没有说不准在哪的，改口成小怪以后就照打。"""
        for kind in ("小怪", "精英"):
            self.begin()
            self.one.heads.names, self.one.grand = heads.Names(("嘟噜",), ("嘟噜",), anyone=True), True
            self.looks(*((t, [], None, ((700, 380), "彩嘟噜")) for t in self.every(7., 8.)))
            rows = [(t, [foe(x=960, y=400, size=34, kind=kind if t < 9.7 else "小怪", locked=True, star=(960, 560))], None) for t in self.every(9.5, 10.1)]
            with self.subTest(kind=kind):
                self.assertFalse(self.struck(*((t, [], None) for t in self.every(8., 9.5)), *rows))

    def test_felled_at_the_very_top_of_the_picture(self):
        """12-23 19:13 那趟第 3 处：飞得高的那只贴着画面最上边挨了最后一刀，血条和星一起没了，当成飞出了画面，没数上，又转了两圈去找。星还在、只是血条出了画面的不算倒。"""
        for lingers, kills in ((False, 1), (True, 0)):
            self.begin()
            bar = lambda hp: [foe(x=1000, y=80, hp=hp, locked=True, star=(1000, 230))]
            self.looks((6.8, [], None, ((1000, 100), "嘟噜")), *((t, [], (1000, 250), ((1000, 100), "嘟噜")) for t in self.every(7., 8.)),
                       *((t, bar(72. if t < 9. else 46. if t < 10. else 19.), None) for t in self.every(8., 10.9)), struck=10.7)
            with self.subTest(lingers=lingers):
                self.assertEqual(kills, self.looks(*((t, [], (1000, 180) if lingers and t < 11.8 else None) for t in self.every(10.95, 12.6)), struck=10.7))

    def test_a_bar_at_the_very_top_may_be_anybody(self):
        """血条贴着画面最上边，头上写没写 SPECIAL 在画面外面，名牌也没见过：以前当没写，照打。退开几步看到了，或者名牌早认过的，才打；一直看不到的不打它。"""
        class Edge(Eyes):
            def special(self, frame, one):
                return super().special(frame, one) if isinstance(one, Tag) or one.box[1] >= 106 else False
        for plate, tops, want in ((False, (60,), False), (False, (60, 140), True), (True, (60,), True)):
            self.begin()
            self.one.reader = Edge()
            self.one.heads.names = heads.Names(("嘟噜",), ("嘟噜",), anyone=True)
            if plate:
                self.looks((5.9, [], None, ((960, 60), "嘟噜")), *((t, [], (960, 160), ((960, 60), "嘟噜")) for t in self.every(6., 7.)))
            at = lambda t: tops[min(len(tops) - 1, int((t - 7.) / 1.5))]
            with self.subTest(plate=plate, tops=tops):
                self.assertEqual(want, self.struck(*((t, [foe(x=960, y=at(t), size=34, locked=True, star=(960, at(t) + 100))], None) for t in self.every(7., 10.5))))

    def test_no_counter_before_it_has_been_looked_at(self):
        """锁着的那只名牌还没看过：预警来了只躲，不反制，反制一样会打到它。看过了照旧反制。"""
        for text, at, want in ((None, 4.6, "dodge"), ("嘟噜", 4.6, "counter"), ("嘟噜", 5.5, "dodge")):          # 最后一种：正打着的那一阵刚过，要走近了。反制会跟着那一刀一起作废，得改成躲，以前两样都没按
            port = Desk(lambda t: (dict(foes=(), star=(960, 640), tags=(((960, 480), text),) if text else (), in_battle=True, alerts=(Alert("黄", 100. + at),) if at <= t < at + .7 else ()), True))
            one = play.Play(port, *play.careful(), seed=0, lookout=quiet(), reader=Eyes(), names=heads.Names(("嘟噜",), ("嘟噜",), anyone=True))
            while port.t < 108. and one.end is None:
                one.strike(.1)
            with self.subTest(text=text, at=at):
                self.assertEqual([want], [name for _, name in port.pressed("counter", "dodge")])

    def test_in_a_mixed_place_nobody_is_struck_unlocked(self):
        """照资料这一处混着别的种类，眼前却只看得到要打的：个子高的走近了，名牌高在画面外面。没锁着就挥，打到的是最近的，说不定就是它。先锁住要打的那只。"""
        for mixed in (False, True):
            self.begin(alone=not mixed)
            self.one.heads.mixed = mixed
            got = self.struck((6.8, [], None, ((900, 380), "嘟噜")), *((t, [foe(x=900)], None) for t in self.every(7., 7.7)))
            with self.subTest(mixed=mixed):
                self.assertEqual(not mixed, got)

    def test_half_a_metre_closer_where_other_kinds_live(self):
        """锁对了，却差一点才够得着：刀会落到站得更近的那只身上。旁边混着别的种类的，再走近一点才挥。"""
        for mixed, gap, want in ((False, 125, True), (True, 125, False), (True, 137, True)):
            self.begin()
            self.one.heads.mixed = mixed
            got = self.struck(*((t, [], (905, 380 + gap), ((900, 380), "嘟噜")) for t in self.every(7., 8.4)))
            with self.subTest(mixed=mixed, gap=gap):
                self.assertEqual((want, None if want and mixed else "forward"), (got, self.one.leg and self.one.leg[0]), "旁边没有别的种类的，挥着也按着往前")

    def the_next_one(self, *turning, alone=False, second="嘟噜", until=12.5):
        """照 2026-12-23 13:33 那趟的真记录：两只嘟噜，锁着右边那只挥了一刀，它倒了；锁定 0.36 秒就跳到了左边第二只身上，镜头甩过去二十几度，第二只正好被惊动、名牌换成血条。
        turning 是甩的那几眼看到的名牌。返回那条血条记在哪一行。"""
        self.begin(alone=alone)
        one, two = lambda x, y: ((x, y), "嘟噜"), lambda x, y: ((x, y), second)
        bar = lambda size: foe(x=735, y=432, size=size, locked=True, star=(731, 470))
        self.looks(*((t, [], (1202, 382 + 20 * (t - 8)), one(1204, 303 + 20 * (t - 8)), two(345, 394)) for t in self.every(8., 10.01)),
                   (10.08, [], (1136, 446), one(1168, 341), two(336, 396)), (10.2, [], None, one(1151, 357), two(325, 399)), (10.33, [], (1151, 466), one(1156, 374), two(301, 425)),
                   (10.45, [], None, one(1169, 379), two(245, 435)), (10.65, [], (1147, 441), two(211, 437)), (10.77, [], (1142, 465), two(189, 436)),
                   (10.9, [], None, *turning), (11.02, [], None), (11.14, [bar(11.1)], None), (11.24, [], (731, 470)), (11.42, [bar(10.7)], None),
                   *((t, [bar(12.5)], None) for t in self.every(11.55, until)), struck=10.)
        return next(iter(self.one.tally.rows), None)

    def test_the_lock_moves_to_one_whose_bar_comes_up_while_the_camera_swings(self):
        """倒的那只要数到。甩过去以后又看到了第二只的名牌，血条在那里冒出来，就是它的；没赶上看到的，旁边露过面的又全是要打的，也只能是它。"""
        for case, turning in (("看到了", [((718, 395), "嘟噜")]), ("没赶上", [])):
            row = self.the_next_one(*turning)
            with self.subTest(case):
                self.assertEqual((1, False), (self.one.tally.kills, row.skip))
                self.assertIsNone(self.one.prey)
                self.assertEqual("forward", self.one.leg and self.one.leg[0], "认得是要打的，就走过去，不是干站着")

    def test_the_next_one_stands_close_by(self):
        """锁定换到紧挨着的下一只身上：星只灭了三成多秒、只挪了一百多像素，和刀光盖住了一下差不多。看名牌：星底下换成了另一块，原来那块再没看到过，是换了一只，倒了的照数。
        原来那块还在的，是刀光。"""
        one, two = lambda x: ((x, 282), "嘟噜"), lambda x: ((x, 338), "嘟噜")
        for still, kills in ((False, 1), (True, 0)):
            self.begin()
            self.looks(*((t, [], (994, 470), one(994), two(540)) for t in self.every(8., 10.1)), (10.12, [], None, *([one(994)] if still else []), two(605)), (10.24, [], None, two(741)),
                       (10.33, [], None, two(790)), (10.42, [], (830, 470) if not still else (980, 480), *([one(980)] if still else []), two(869)),
                       *((t, [], (901, 470) if not still else (980, 480), *([one(980)] if still else []), two(901)) for t in self.every(10.55, 11.6)), struck=10.)
            with self.subTest(still=still):
                self.assertEqual(kills, self.one.tally.kills)

    def test_the_next_one_close_by_already_has_a_bar(self):
        """紧挨着的下一只已经被惊动、顶着血条了，锁定换到它身上：认得出那是旁边那块名牌的，就不是原来那只挨了打还站着，倒了的照数。"""
        self.begin()
        one, two = ((994, 282), "嘟噜"), lambda x: ((x, 338), "嘟噜")
        bar = foe(x=880, y=358, size=13, locked=True, star=(880, 470))
        self.looks(*((t, [], (994, 470), one, two(860)) for t in self.every(8., 10.1)), (10.12, [], None, two(864)), (10.24, [], None, two(870)), (10.36, [bar], None), *((t, [bar], None) for t in self.every(10.48, 11.6)), struck=10.)
        self.assertEqual((1, [False]), (self.one.tally.kills, [row.skip for row in self.one.tally.rows]))

    def test_it_flew_over_our_heads(self):
        """会飞的飞到人头顶上，星贴着画面上边没了：是出了画面，不是倒了（2026-12-23 14:19 那趟的真记录，十七刀一刀没中，却记成打倒一只）。一样的几眼，星在画面中间没的，才是倒了。"""
        for down, kills in ((0, 0), (250, 1)):
            self.begin(names=("小浮蝶",), alone=True)
            look = lambda t, x, y: (t, [], (x, y + down), *([((x - 5, y - 104 + down), "小浮蝶")] if y - 104 + down > 40 else []))
            self.looks(*(look(t, 702, 189) for t in self.every(8., 10.)), look(10.02, 697, 148), look(10.18, 696, 132), look(10.3, 684, 78), *((t, [], None) for t in self.every(10.42, 11.3)),
                       *([look(11.36, 719, 58)] if not down else []), *((t, [], None) for t in self.every(11.5, 12.)), struck=10.)
            with self.subTest(down=down):
                self.assertEqual(kills, self.one.tally.kills)

    def test_blows_from_the_real_fights(self):
        """五趟真记录里的刀，一刀一刀喂进去（blow_heights.jsonl，只有秒数和像素）：14:11 那趟第 2、5 场白挥的 31 刀，一刀都不许挥；打中了的，都不能当成太高。
        那 31 刀以前说是对着天上，照镜头低着头看重新算，量得出的都离人四米以上：是还没走到，不是太高。"""
        tall = {"嘟噜": .75, "小浮蝶": .6, "浮蝶": .8, "小夜蝠": 1., "幻蝶": 1.}
        blows = [json.loads(line) for line in (Path(__file__).parent / "blow_heights.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual((31, 36), (sum(not blow["hit"] for blow in blows), sum(blow["hit"] for blow in blows)))
        far = 0
        for blow in blows:
            name, seen = blow["kind"], [row for row in blow["looks"] if row[1]]
            if not seen:                    # 打的是早就顶着血条的，不看高低
                continue
            self.begin(names=(name,), alone=True)
            self.one.tall, x = {name: tall[name]}, seen[0][1][0]
            self.looks(*((100. + t, [], (x, 470), ((x, 470 - 29 - 960 * tall[name] / 10), name)) for t in (-2.4, -2.3, -2.2)))
            late = None                                         # 名牌看得慢，这一眼只知道前一眼那张上的
            for t, star, plate in blow["looks"]:
                if t > 0:
                    break
                if late:
                    self.one.heads.take(late[1], late[0], self.one.reader)
                    self.one.heads.read(self.one.reader, None)
                frame = dict(foes=(), star=star, tags=((tuple(plate), name, 1.),) if plate else ())
                late = (200. + t, frame) if plate else None
                self.one.port.t = self.one.port.ui_at = self.one.seen_t = 200. + t
                self.one._think(play.Shot(frame, 200. + t, True), False, True)
            with self.subTest(blow["at"], kind=name):
                prey, guess = self.one.prey, self.one._guess(self.one.prey, self.one.seen_t) if self.one.prey else None
                if blow["hit"]:
                    self.assertFalse(prey is not None and prey.high, prey and list(prey.fars))
                else:                           # 连名牌都没看到的，不知道是谁，本来就不挥
                    self.assertTrue(prey is not None and (prey.head is None or prey.high or prey.vague or not self.one.near), prey and list(prey.fars))
                    far += guess is not None and guess[1] > 4.
        self.assertGreaterEqual(far, 23)

    def far_looks(self, name, until=math.inf):
        """12-27 那晚的真记录（far_looks.jsonl，只有秒数、像素、名牌大小）一眼一眼喂进去，返回每一眼之后 (第几秒, 说没说太高, 脚往哪走, 许不许挥)。名牌看得慢，写着的本来就是上一张上的。"""
        row = next(row for row in map(json.loads, (Path(__file__).parent / "far_looks.jsonl").read_text(encoding="utf-8").splitlines()) if row["at"] == name)
        self.begin(names=(row["kind"],), alone=True)
        self.one.heads.names = heads.Names((row["kind"],), (row["kind"],), anyone=True)
        self.one.tall, said = {"小浮蝶": .6, "浮蝶": .8}, []
        for t, star, plates in row["looks"]:
            if t <= until:
                got = self.struck((t, [], star and tuple(star), *(((x, y), row["kind"], size) for x, y, size in plates)))
                said.append((t, self.one.prey is not None and self.one.prey.high, self.one.leg and self.one.leg[0], got))
        return said

    def test_futile_waits_for_distance_when_the_star_is_high(self):
        """找了三十秒，才锁到远处的一只。头一眼镜头还在转，下一眼才能量距离，不能只看星就走。"""
        one = self.begin(alone=True)
        one.gain_at = 100.
        for t in (41.7, 41.9, 42.1):
            self.looks((t, [], (965, 190), ((960, 92), "嘟噜", 1.)))
        self.assertGreater(one._guess(one.prey, one.seen_t)[1], play.UPCLOSE)
        self.assertFalse(one._futile(one.seen_t))
        self.assertFalse(one.prey.high)
        self.assertFalse(one.near, "只是往前走，不能隔着远就挥")

    def test_futile_uses_the_plate_that_arrives_one_frame_after_the_star(self):
        """前一眼只锁到星。这一眼名牌来了，判高早于更新锁定目标，不能把它当作只有星。"""
        one = self.begin(alone=True, count=1)
        one.gain_at = 100.
        one.heads.names = heads.Names(("嘟噜",), ("嘟噜",), anyone=True)
        self.looks((41.7, [], (965, 190)))
        for t in (41.9, 42.1, 42.3):
            self.looks((t, [], (965, 190), ((960, 92), "嘟噜", 1.)))
        self.assertGreater(one._guess(one.prey, one.seen_t)[1], play.UPCLOSE)
        self.assertFalse(one._futile(one.seen_t))
        self.assertFalse(one.prey.high)

    def test_futile_does_not_give_up_a_distant_locked_bar(self):
        one = self.begin()
        for size, near in ((12., False), (18., True)):
            bar = foe(size=size, y=35, locked=True)
            one.foes = [bar]
            with self.subTest(size=size):
                self.assertGreater(one._up(bar), one._cap())
                self.assertEqual(near, one._futile(140.))

    def test_futile_keeps_real_height_and_misses(self):
        one = self.begin()
        prey = one.prey = play._Prey(960, 180, 140., 140., True)
        self.assertTrue(one._futile(140.), "只有高星、没有名牌")
        prey.head = heads.Head(0., 960, 52, 140., 140., size=1.25)
        prey.fars.append((140., 6.8))
        self.assertTrue(one._aloft(prey, 140.))
        self.assertTrue(one._futile(140.), "到跟前还高")
        prey.high, prey.y, prey.rounds = False, 450, 1
        self.assertTrue(one._futile(140.), "试过了也打不中")

    def test_far_ones_are_never_too_high(self):
        """第 4 场的浮蝶隔着六米，第 13 场的在坡上，第 12 场隔着七米半：以前都说飞得太高，站着等，第 4、13 场一刀没挥。现在先走过去，不下结论。"""
        for name in ("第4场", "第13场", "第12场"):
            with self.subTest(name):
                said = self.far_looks(name)
                self.assertFalse(any(high for _, high, *_ in said), said)
                self.assertFalse(any(leg == "back" for *_, leg, _ in said), said)
        said = self.far_looks("第4场")
        self.assertEqual("forward", said[-1][2])
        with patch.multiple(play, TILT=False, UPCLOSE=math.inf):         # 老样子
            self.assertTrue(any(high for _, high, *_ in self.far_looks("第4场")))

    def test_heights_with_the_camera_looking_down(self):
        """镜头低着 12 度：地上的嘟噜不管隔多远，算出来都在地上；离脚底三米的，都是三米。以前地上的算成一到三米，隔得越远越高。"""
        for up in (.35, 3.):
            for ahead in (1., 4., 8., 12.):
                far, h = ahead + 4.11, up - 2.17
                z, row = far * .978 - h * .208, 540 - 921 * (h * .978 + far * .208) / (far * .978 - h * .208)
                plate = 540 - 921 * ((h + .75) * .978 + far * .208) / (far * .978 - (h + .75) * .208)
                got = play._spot_at(play._depth(.75, row - plate, row), row)
                with self.subTest(up=up, ahead=ahead):
                    self.assertAlmostEqual(up, got[0], delta=.35)
                    self.assertAlmostEqual(ahead, got[1], delta=.45)
                    self.assertAlmostEqual(z, play._depth(.75, row - plate, row), delta=.45)

    def test_a_bob_does_not_stop_the_hand(self):
        """正挥着，它往上飘了一下、不到半秒：接着挥。飘着不下来的才停手。旁边混着别的种类的，一飘高就停。"""
        look = lambda t, y: (t, [], (905, y), ((900, y - 150), "嘟噜", 1.12))
        for strangers, long, want in ((False, .3, True), (False, 1.2, False), (True, .3, False)):
            self.begin()
            self.assertTrue(self.struck(*(look(t, 420) for t in self.every(7., 9.5))))
            prey = self.one.prey
            prey.opened, self.one.heads.mixed = 109.4, strangers
            self.assertTrue(prey.near)
            self.looks(*(look(t, 155) for t in self.every(9.5, 9.5 + long)))
            with self.subTest(strangers=strangers, long=long):
                self.assertEqual(want, not prey.high)

    def test_two_blows_in_vain_settle_the_heights_in_between(self):
        """离脚底二米八到三米三的，够不够得着没有证据：先挥两刀。都空了、它还没降下来，就也当太高，不再对着天上挥。"""
        look = lambda t, y=212: (t, [], (905, y), ((900, y - 175), "嘟噜", 1.12))
        self.begin()
        self.assertTrue(self.struck(*(look(t) for t in self.every(7., 9.5))))
        prey, up = self.one.prey, self.one._guess(self.one.prey, 109.375)[0]
        self.assertTrue(play.CAP_SURE < up < play.CAP_HIGH, up)
        for t in (9.5, 9.8):
            self.looks(look(t + .1), struck=t)
        self.looks(*(look(t) for t in self.every(10., 12.5)))
        self.assertEqual(play.CAP_SURE, prey.cap)
        self.assertTrue(prey.high)

    def test_the_star_at_the_top_without_a_plate_is_too_high(self):
        """名牌出了画面、星在最上边的，当太高：不挥，也不往前钻。星在中间、名牌只是被挡住的，照旧。"""
        for y, high in ((150, True), (330, False)):
            self.begin(alone=True)
            got = self.struck(*((t, [], (905, 470), ((900, 340), "嘟噜")) for t in self.every(7., 8.)), (8., [], (905, (470 + y) / 2)), *((t, [], (905, y)) for t in self.every(8.125, 10.)))
            with self.subTest(y=y):
                self.assertEqual((False, high), (got and self.one.near, self.one.prey.high))
                self.assertNotEqual("forward" if high else None, self.one.leg and self.one.leg[0])

    def test_a_plate_that_cannot_be_its_own(self):
        """星正上方的名牌，隔得近得像在三十米外：那么远名牌早看不到了，星其实在别的一只身上，那只的名牌挂得高、出了画面。
        旁边有别的种类的，这块名牌后来对得再准也不算它的，等着重新认；旁边只有要打的，打谁都一样。"""
        for mixed, first, want in ((True, 35, False), (True, 100, True), (False, 35, True)):
            self.begin()
            self.one.heads.mixed = mixed
            got = self.struck(*((t, [], (905, 440), ((900, 440 - first), "嘟噜")) for t in self.every(7., 7.6)), *((t, [], (905, 440), ((900, 300), "嘟噜")) for t in self.every(7.6, 9.5)))
            with self.subTest(mixed=mixed, first=first):
                self.assertEqual(want, got)

    def test_half_a_metre_lower_beside_strangers(self):
        """离脚底三米一：旁边全是要打的，够得着，照挥；混着别的种类的，差一点够不着刀就落到它们身上，再低半米才挥。"""
        for mixed, want in ((True, False), (False, True)):
            self.begin()
            self.one.heads.mixed = mixed
            look = lambda t, y: (t, [], (905, y), ((900, y - 140), "嘟噜"))
            self.looks(*(look(7. + .125 * k, 440 - 18 * k) for k in range(9)))
            with self.subTest(mixed=mixed):
                self.assertEqual(want, self.struck(*(look(t, 235) for t in self.every(8.125, 9.5))))

    def test_one_with_a_bar_in_the_air_beside_strangers(self):
        """顶着血条的飞高了，旁边又有别的种类的：锁对了也不挥，够不着的那一刀会落到旁边那只身上。旁边全是要打的照挥。一直不降下来，就不打它了。"""
        for mixed, want in ((True, False), (False, True)):
            self.barred(alone=not mixed)
            self.one.heads.mixed = mixed
            bar = lambda k: foe(x=900, y=400 - 30 * k, size=24., locked=True, star=(905, 520 - 30 * k))
            self.looks(*((10.25 + .125 * k, [bar(max(0, k - 8))], None) for k in range(19)), struck=10.05)
            with self.subTest(mixed=mixed):
                self.assertEqual(want, self.struck(*((t, [bar(10)], None) for t in self.every(12.625, 13.6)), struck=10.05))
                self.assertEqual(want, not self.one.hung)
            if mixed:
                self.looks(*((t, [bar(10)], None) for t in self.every(13.625, 25.)), struck=10.05)
                self.assertEqual(1, self.one.lofty)

    def test_looks_around_as_soon_as_the_count_is_full(self):
        """14:11 那趟第 4 场的真记录：393.3 秒数成倒了两只，其实那颗星还在天上飘，两秒半以后改回一只；398 秒才真的倒完。刷新点有几个就倒了几只、眼前真的空了半秒，就马上转一圈看旁边，不等那一秒多；也不当场收场。"""
        rows = [(393.3, (920, 262)), (393.43, None), (393.62, (922, 180)), (393.74, (915, 162)), (393.81, (915, 162))]
        for exact in (True, False):
            self.begin(names=("小夜蝠",), alone=True, count=2, exact=exact)
            self.one.heads.at, self.one.until = 100. + 393., math.inf
            self.one.tally.kills = self.one.counted = 2
            self.one.fell_at = 100. + 393.3
            self.looks(*((t, [], star) for t, star in rows))                       # looks 里头每一眼都看着没有收工
            self.one.prey, self.one.fell_at, self.one.foe_at = None, 100. + 398.02, 100. + 397.6
            self.looks((398.1, [], None), (398.25, [], None), (398.4, [], None))
            frame = dict(foes=(), star=None, tags=())
            self.one.port.t = self.one.port.ui_at = self.one.seen_t = 498.6
            self.one.heads.take(frame, 498.6, self.one.reader)
            self.one._think(play.Shot(frame, 498.6, True), False, True)
            with self.subTest(exact=exact):
                self.assertEqual((None, exact), (self.one.end, bool(self.one.port.turned)))

    def butterfly(self, badge=None, **more):
        """只有一只幻蝶的地方，资料里它本来就是精英，附近的别种属性都不一样。badge：血条上的圆标认成什么。返回 (画一条它的血条, 画一块它的名牌)。"""
        self.begin(names=("幻蝶",), grand=True, elements=((1, 2),), telling=True, **more)
        return (lambda x, y, hp, size, locked=True: replace(foe(x=x, y=y, hp=hp, size=size, kind="精英", locked=locked, star=(x - 10, y + 90) if locked else None), elements=Seen(badge, .9 if badge else 0.)),
                lambda x, y: ((x, y), "幻蝶"))

    def test_a_listed_elite_that_falls_at_once(self):
        """2026-12-23 14:26 那趟的真记录：锁着的幻蝶挨了第二刀，星灭了三眼，冒出来一条精英的血条，只剩两成七，再过两眼就没了：它倒了，地上掉着东西。名牌认清过、单子上本来就有精英，不能当成路过的精英解开它。"""
        for badge in ((1, 2), None):
            bar, plate = self.butterfly(badge)
            self.looks(*((t, [], (712, 390), plate(698, 215)) for t in self.every(6., 8.95)), struck=8.52)
            kills = self.looks((9.03, [], (714, 399), plate(686, 202)), (9.16, [], (718, 390)), (9.28, [], (735, 398)), (9.41, [], None), (9.53, [], None),
                               (9.66, [bar(791, 235, 27.1, 33.6)], None), (9.81, [bar(648, 246, 26.8, 28.2)], None), *((t, [], None) for t in self.every(9.94, 12.)), struck=9.06)
            with self.subTest(badge=badge):
                self.assertEqual((1, []), (kills, self.one.port.pressed("target")))

    def test_a_listed_elite_shows_its_bar_a_second_late(self):
        """同一趟的上一处：挥过刀一秒，锁着的那只头上才冒出精英的血条，八成多的血，圆标和单子上的对得上。是它的，接着打；旁边那只没招惹过的还顶着名牌。"""
        for badge in ((1, 2), None):
            bar, plate = self.butterfly(badge)
            self.looks(*((t, [], (1212, 250), plate(1217, 95)) for t in self.every(0., 2.9)), (3.03, [], (1217, 164)), struck=2.3)
            self.looks(*((t, [], (1217, 164)) for t in self.every(3.13, 4.1)), (4.17, [], (1164, 256)), (4.3, [], (1164, 267), plate(1180, 139), plate(668, 66)), (4.41, [], (1155, 272), plate(1163, 166), plate(685, 106)),
                       (4.53, [], (1152, 271), plate(1155, 168), plate(688, 111)), (4.66, [], (1150, 272), plate(689, 103)), (4.79, [bar(1169, 190, 88.6, 10.7)], None, plate(690, 99)), (4.92, [], (1158, 274), plate(690, 102)),
                       (5.04, [bar(1181, 190, 82.6, 11.1)], None, plate(690, 102)), *((t, [bar(1181, 188, 81.7, 11.7)], None, plate(679, 94)) for t in self.every(5.16, 7.)), struck=3.75)
            with self.subTest(badge=badge):
                self.assertEqual(([False], []), ([row.skip for row in self.one.tally.rows], self.one.port.pressed("target")))
                self.assertEqual(0, self.one.tally.kills)

    def test_a_listed_elite_is_known_by_its_badges_too(self):
        """精英的血条丢了一阵又冒出来（真记录里来回了四次），名牌早没了：附近别的精英圆标都不一样的，两回认得和单子上的一样，就是它。圆标不一样的、附近就有一样的，当路过的，不碰。"""
        for sole, badge, skip in ((True, (1, 2), False), (False, (1, 2), True), (True, (4,), True), (True, None, True)):
            bar, _ = self.butterfly(badge, sole=sole)
            self.looks(*((t, [bar(960, 300, 81., 22., False)], None) for t in self.every(6., 7.)))
            with self.subTest(sole=sole, badge=badge):
                self.assertEqual([skip], [row.skip for row in self.one.tally.rows])

    def test_the_lock_slips_onto_a_bar_without_a_blow(self):
        """没挥过刀，锁定自己滑到了旁边一条血条上：原来那只不用再等了，别一直站着。"""
        self.begin(alone=True)
        plate, bar = ((900, 380), "嘟噜"), foe(x=700, y=400, size=12, locked=True, star=(705, 500))
        self.looks(*((t, [], (905, 440), plate) for t in self.every(8., 9.)), *((t, [bar], None, plate) for t in self.every(9., 10.5)))
        self.assertIsNone(self.one.prey)
        self.assertEqual("forward", self.one.leg and self.one.leg[0])

    def test_the_one_the_lock_moves_to_may_be_a_stranger(self):
        """左边那只是别的种类：不管甩过去以后看没看到它的名牌，血条都不能当成要打的。"""
        for turning in ([((718, 395), "加多利")], []):
            row = self.the_next_one(*turning, second="加多利", until=11.9)
            with self.subTest(turning=turning):
                self.assertEqual((1, True), (self.one.tally.kills, row.skip))

    def test_a_star_behind_a_branch_is_looked_at_from_another_side(self):
        """照 2026-12-23 13:48 那场的真记录：倒了一只，锁定跳到第二只身上，它就贴在脚边，名牌、血条全被松枝挡住，只看得到一颗星。左右绕着看，一下不打；
        血条露出来了，旁边露过面的全是要打的、别的种类又住得远，就是要打的。住得近的不敢认；不挑种类的，露出来就能打。"""
        for aloof, new in ((True, False), (False, False), (True, True), (False, True)):
            self.begin(high=new)
            self.one.heads.names = heads.Names(("嘟噜", "叶冠驼"), ("嘟噜", "叶冠驼"), anyone=True) if new else self.one.heads.names
            self.one.aloof, ways, go = aloof, [], self.one._go
            plate, bar = lambda y: ((727, y - 125), "嘟噜"), foe(x=750, y=600, size=45, locked=True, star=(745, 700))
            self.looks(*((t, [], (712, 540 + 8 * (t - 8)), plate(540 + 8 * (t - 8))) for t in self.every(8., 10.1)), *((t, [], None) for t in self.every(10.15, 10.8)), struck=10.)
            with patch.object(self.one, "_go", lambda way: (ways.append(way), go(way))[1]):
                self.assertFalse(self.struck(*((t, [], (745, 660 + 20 * (t - 10.8))) for t in self.every(10.8, 14.5)), struck=10.))
            self.looks(*((t, [bar], None) for t in self.every(14.5, 15.)), struck=10.)
            with self.subTest(aloof=aloof, new=new):
                self.assertEqual((1, [not (aloof or new)]), (self.one.tally.kills, [row.skip for row in self.one.tally.rows]))
                self.assertEqual({"left", "right"}, set(ways) - {None})

    def test_what_is_written_over_a_bar_is_not_another_plate(self):
        """血条上面也写着「Lv.9」。血条闪一下没认出来的那一眼，它看着就像一块没名字的名牌：不能当成又来了一只、当成有一只没认清的。真记录里两成血条都这样。"""
        self.begin()
        plate, bar = ((900, 380), "嘟噜"), foe(x=900, y=400, size=14, locked=True, star=(905, 520))
        self.looks(*((t, [], (905, 520), plate) for t in self.every(8., 10.1)), *((t, [bar], None) for t in self.every(10.1, 11.)), struck=10.)
        self.looks((11.1, [], (905, 520), ((886, 385), "")), (11.2, [bar], None, ((886, 385), "")), (11.35, [], (905, 520), ((888, 386), "")))
        self.assertEqual([], self.one.heads.all)
        self.looks((11.5, [bar], None, ((1300, 385), "嘟噜")))
        self.assertEqual(1, len(self.one.heads.all), "别处的名牌照旧看")

    def test_a_plate_well_to_the_side_with_a_strangers_beside_it(self):
        """矮的名牌正对着星。偏开一截、旁边又立着一块别人的：星多半在那只个子高的身上，它头伸在一边。没有别人的，偏开一截也还是它。"""
        for other, want in (((), True), ((((842, 262), "叶冠驼"),), False)):
            self.begin()
            with self.subTest(other=other):
                self.assertEqual(want, self.struck(*((t, [], (993, 470), ((921, 267), "嘟噜"), *other) for t in self.every(7., 9.))))

    def test_a_bar_that_turns_up_at_the_side_while_the_lock_moves_on(self):
        """锁着的刚倒，镜头正转向下一只，靠边上冒出来一条血条：多半是刚转进画面的，哪怕正好在一块要打的名牌刚才的位置上。旁边没有别的种类的、在画面中间的，照旧认它。"""
        for x, mixed, skip in ((213, True, True), (213, False, False), (700, True, False)):
            self.begin(alone=not mixed)
            self.one.heads.mixed = mixed
            own, beside = ((900, 380), "嘟噜"), ((x, 380), "嘟噜")
            self.looks(*((t, [], (905, 520), own, beside) for t in self.every(8., 10.1)), (10.15, [], None, beside), (10.27, [foe(x=x - 10, y=398, size=18)], None), struck=10.05)
            with self.subTest(x=x, mixed=mixed):
                self.assertEqual([skip], [row.skip for row in self.one.tally.rows])

    def test_a_bar_where_a_plate_stood_before_the_swing(self):
        """锁着的刚倒，镜头正甩向下一只。两眼以前名牌立着的地方冒出来一条血条：旁边有别的种类的，可能是它转到了这里，不敢认；没有的照旧认。"""
        for mixed in (True, False):
            self.begin()
            self.one.heads.mixed = mixed
            own, beside = ((900, 380), "嘟噜"), ((700, 380), "嘟噜")
            self.looks(*((t, [], (905, 520), own, beside) for t in self.every(8., 10.1)), (10.15, [], None, beside), (10.27, [], None), (10.38, [foe(x=690, y=398, size=18)], None), struck=10.05)
            with self.subTest(mixed=mixed):
                self.assertEqual([mixed], [row.skip for row in self.one.tally.rows])

    def test_nobody_looked_right_after_the_bar_went(self):
        """挥了一刀，血条不见了、只剩星，紧接着停手一秒半没在看：那条血条不再记着了，回来星底下是谁也就不知道了，不能接着用它的名字挥下去。"""
        self.barred(name="叶冠驼", high=True)
        self.looks((10.25, [], (905, 520)), struck=10.05)
        self.assertIsNotNone(self.one.prey.row)
        self.assertFalse(self.struck(*((t, [], (905, 520)) for t in self.every(11.8, 12.5)), struck=10.05))

    def test_the_star_goes_out_long_enough_without_a_blow(self):
        """我们没挥刀，它自己倒了（烧死的、队友打的）、跑远了，星灭了半秒在别处亮起来：也是换了一只，名字从头认。"""
        self.begin()
        self.looks(*((t, [], (905, 520), ((900, 380), "嘟噜")) for t in self.every(7., 9.)), *((t, [], None) for t in self.every(9., 9.3)))
        self.assertTrue(self.one.prey.head.ours)
        self.looks(*((t, [], (950, 500)) for t in self.every(9.4, 10.)))
        self.assertIsNone(self.one.prey.head)

    def test_the_one_whose_bar_hangs_over_the_star(self):
        """锁着的那只倒了，血条先没，星还多亮一眼，正好在旁边那只的血条底下：倒的是一只，旁边那只好好的，不能跟着数进去、又当成不认识的。"""
        self.begin(alone=True)
        a, b = foe(x=900, locked=True, star=(905, 520)), foe(x=1000, y=396, size=29)
        lit = lambda star: replace(b, locked=True, star=star)
        self.looks(*((t, [a, b], None) for t in self.every(8., 10.4)), struck=10.05)
        self.looks((10.5, [lit((905, 520))], None), *((t, [b], None) for t in self.every(10.625, 11.1)), *((t, [lit((1000, 520))], None) for t in self.every(11.13, 13.)))
        self.assertEqual((1, [(False, 108.)]), (self.one.tally.kills, [(row.skip, round(row.born, 1)) for row in self.one.tally.rows]))

    def test_a_bar_above_the_picture_and_another_behind_it(self):
        """个子高的走近了，血条高出画面，星一直亮着；后面那只的血条正好在星的上方：星还是原来那只的，没倒，后面那只也没被锁着。"""
        self.begin(names=None, high=True)
        a, b = foe(x=712, y=52, locked=True, star=(712, 385)), foe(x=735, y=137, size=16.2)
        self.looks(*((t, [a, b], None) for t in self.every(8., 10.05)), struck=10.02)
        self.assertEqual(0, self.looks(*((t, [replace(b, locked=True, star=(715, 420))], None) for t in self.every(10.126, 12.5)), struck=10.02))
        self.assertEqual(-math.inf, next(row for row in self.one.tally.rows if round(row.x) == 735).held_at)

    def test_one_fall_is_counted_once_whoever_keeps_the_count(self):
        """它顶着血条，血条高出画面，只剩一颗星；倒了以后星在后面那只身上亮起来：血条那边数了，盯着星的这边不能再数一遍。"""
        self.begin(names=None, high=True)
        a, behind = foe(x=712, y=60, locked=True, star=(712, 385)), ((784, 90), "叶冠驼")
        self.looks(*((t, [a], None, behind) for t in self.every(7.5, 8.)), *((t, [], (712, 385), behind) for t in self.every(8., 10.4, .126)), struck=10.01)
        self.looks((10.504, [], None, behind), (10.63, [], None, behind), (10.756, [], None, behind), *((t, [], (1063, 311), behind) for t in self.every(10.88, 12.)))
        self.assertEqual(1, self.one.tally.kills)

    def tall(self, *after, struck=10.05, near=True):
        """锁着一只个子高的，远处就认清了叫什么，走到了跟前，名牌高出画面，挥了一刀。after 是那以后的每一眼。"""
        self.begin(names=("叶冠驼",), high=True)
        self.looks(*((t, [], (1150, 420), ((1140, 150), "叶冠驼")) for t in self.every(5., 6.5)), *((t, [], (1150, 385)) for t in self.every(6.5, 10.)))
        self.one.prey.near, self.one.prey.left = near, 0.
        self.looks(*after, struck=struck)
        return self.one.prey

    def test_the_name_is_kept_while_the_plate_is_out_of_the_picture(self):
        """挥了一刀没打倒，刀光盖住星两眼，又在老地方亮起来：还是它。名牌在画面外面没法再认，名字不能抹掉，不然就退回去认、或者干站着。"""
        prey = self.tall((10., [], (1150, 385)), (10.13, [], None), (10.26, [], None), *((t, [], (1145, 383)) for t in self.every(10.39, 11.)))
        self.assertEqual((True, True, 0), (prey.head.ours, prey.near, self.one.tally.kills))
        self.assertNotEqual("back", self.one.leg and self.one.leg[0])

    def test_stepping_back_means_walking_up_again(self):
        """名字要从头认，锁着往后退了几步：认清以后要再走回来，不能站在退到的地方就挥。"""
        prey = self.tall((10., [], (1150, 385)))
        prey.head.yes = 0
        self.looks(*((t, [], (1150, 385)) for t in self.every(10.1, 11.5)))
        self.assertEqual(("back", False, None), (self.one.leg[0], prey.near, prey.went))
        self.assertGreater(prey.left, 1.)

    def test_a_plate_nobody_has_read_yet_does_not_take_its_name(self):
        """名字早认清了，旁边冒出来一块还没认过的，挨着星：那是别人的，不能又说不认识它、往后退。自己的名牌出没出画面都一样。"""
        beside = (1230, 100), "墙"
        prey = self.tall((10., [], (1150, 385)), *((t, [], (1150, 390), beside) for t in self.every(10.13, 11.5)))
        self.assertEqual((True, True, None), (prey.head.ours, prey.near, self.one.leg))
        self.begin(names=("叶冠驼",), high=True)
        own, beside = ((1050, 190), "叶冠驼"), ((1230, 170), "墙")
        self.looks(*((t, [], (1150, 420), own) for t in self.every(8., 9.)), *((t, [], (1150, 420), own, beside) for t in self.every(9., 9.6)))
        self.assertEqual((True, 1050, "forward"), (self.one.prey.head.ours, self.one.prey.head.x, self.one.leg and self.one.leg[0]))

    def test_somebody_elses_plate_moving_over_it_changes_nothing(self):
        """星没灭过、没跳走，头上换成了旁边那只的名牌：还是同一只，倒了照样算一只。"""
        beside = (1270, 100), "叶冠驼"
        self.tall((10., [], (1150, 385)), (10.13, [], (1150, 390), beside), (10.26, [], (1160, 392), beside), *((t, [], None, beside) for t in self.every(10.39, 10.9)),
                  *((t, [], (1500, 330), beside) for t in self.every(10.9, 12.)))
        self.assertEqual(1, self.one.tally.kills)

    def test_somebody_elses_plate_does_not_say_it_is_still_there(self):
        """倒了以后没有下一只可锁，星再没亮；头上那块是后面那只的，还好好立着：不能当成锁定断了、它没倒。后面那只的名牌也还留着。"""
        beside = (1230, 100), "叶冠驼"
        self.tall((10., [], (1150, 385), beside), *((t, [], (1150, 385), beside) for t in self.every(10.12, 10.5)), *((t, [], None, beside) for t in self.every(10.5, 12.5)), struck=10.4)
        self.assertEqual((1, [True]), (self.one.tally.kills, [head.ours for head in self.one.heads.all]))

    def test_the_one_at_our_feet_is_counted_while_only_watching(self):
        """只看不打的时候走到了跟前，名牌高出画面：锁着的、名字认清了的就在这里，不能说没弄清有没有。"""
        self.tall()
        self.assertEqual(1, self.one.sight())
        self.looks((10.1, [], (1150, 385), ((1140, 150), "叶冠驼")))
        self.assertEqual(1, self.one.sight(), "看得到名牌的时候不能算两只")
        self.looks((10.2, [foe(x=1140, y=170, locked=True, star=(1150, 385))], None))
        self.assertEqual((1, 1), (self.one.sight(), self.one.most), "换成血条的那一眼也不能")
        self.looks((10.3, [], (1150, 385)))
        self.assertEqual((1, 1), (self.one.sight(), self.one.most), "血条又高出画面了也不能")

    def test_the_star_has_just_moved_and_the_bars_cannot_be_read(self):
        """星刚换了一只，跟前又看不清有没有血条：脚边可能是一只自己冲上来的，先别挥。"""
        for foes, wait, ready in ((None, .5, False), ((), .5, True), (None, 2.5, True)):
            prey = self.tall(near=False)
            prey.since, self.one.foes, self.one.led = 110. - wait, foes, False
            with self.subTest(foes=foes, wait=wait):
                self.assertEqual(ready, self.one._stalk((1150, 385), 110., True))

    def test_the_star_lit_one_look_longer_under_a_fresh_bar(self):
        """倒下的那一眼，旁边那只正好刚换成血条，星还亮着、落在那条血条底下：星是倒了的那只的，照样数一只。"""
        self.begin(names=("叶冠驼",), high=True)
        behind, b = ((730, 117), "叶冠驼"), foe(x=733, y=137, size=16.2)
        self.looks((7.8, [], None, behind), *((t, [], (712, 385), behind) for t in self.every(8., 10.9)), struck=10.635)
        self.looks((11., [replace(b, locked=True, star=(712, 385))], None), *((t, [b], None) for t in self.every(11.125, 12.5)))
        self.assertEqual(1, self.one.tally.kills)


class DiaryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_a_blocked_disk_does_not_keep_hundreds_of_full_frames(self):
        """缩小限额来模拟慢盘。满了照写文字，诊断图还能借用已经排队的画面。"""
        diary = play.Diary(self.root)
        busy, resume, drained = Event(), Event(), Event()
        self.addCleanup(diary.close)
        self.addCleanup(resume.set)
        diary._put(lambda: (busy.set(), resume.wait(10.)))
        self.assertTrue(busy.wait(3.))
        shape = (90, 160, 3)
        refs = []
        with patch.object(play, "PICTURE_BYTES", 2 * math.prod(shape)), patch.object(play, "CLIP_RESERVE", math.prod(shape)):
            for i in range(6):
                frame = np.full(shape, i + 50, np.uint8)
                refs.append(weakref.ref(frame))
                diary.picture(frame, i)
                diary.row(i=i)
                if i == 1:
                    diary.clip(frame, (60, 60, 600, 240), "同一张")
                del frame
            self.assertEqual([True, True, False, False, False, False], [ref() is not None for ref in refs])
            diary.clip(np.zeros(shape, np.uint8), (60, 60, 600, 240), "还留一张")
            diary.clip(np.zeros(shape, np.uint8), (60, 60, 600, 240), "已经满了")
            diary._put(drained.set)
            resume.set()
            self.assertTrue(drained.wait(5.))
            self.assertTrue(all(ref() is None for ref in refs))
            diary.picture(np.zeros((360, 640, 3), np.uint8)[:90, :160], 8.)     # 视图留着大图，也放不下
            diary.picture(np.zeros(shape, np.uint8), 9.)
        diary.close()
        self.assertEqual(3, len(list(diary.folder.glob("*.jpg"))))
        self.assertEqual(2, len(list(diary.folder.glob("*.png"))))
        lines = (diary.folder / "log.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(list(range(6)), [json.loads(line)["i"] for line in lines])

    def test_picture_is_released_while_the_writer_is_idle_even_after_error(self):
        def failed(*args):
            raise OSError("盘满了")

        for broken in (False, True):
            with self.subTest(broken=broken):
                diary = play.Diary(self.root)
                self.addCleanup(diary.close)
                sent = Event()
                image = np.full((90, 160, 3), 50, np.uint8)
                ref = weakref.ref(image)
                with patch.object(play.cv2, "imencode", failed if broken else cv2.imencode):
                    diary.picture(image, 1.)
                    del image
                    diary._put(sent.set)
                    self.assertTrue(sent.wait(5.))
                    self.assertTrue(ref() is None)
                diary.close()

    def test_full_queue_still_closes_after_writes_resume(self):
        """磁盘一时写不动。排满后收工也要能落完之前的记录、关文件、退线程。"""
        diary = play.Diary(self.root)
        busy, resume = Event(), Event()

        def slow():
            busy.set()
            resume.wait(15.)

        diary._put(slow)
        try:
            self.assertTrue(busy.wait(5.))
            for i in range(601):
                diary.row(i=i)
            self.assertEqual(600, diary.jobs.qsize())
            with patch.object(diary.thread, "join"):  # 让写线程等到 close 返回再继续
                diary.close()
            resume.set()
            diary.thread.join(timeout=3.)
            self.assertFalse(diary.thread.is_alive())
            self.assertTrue(diary.file.closed)
            lines = (diary.folder / "log.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(list(range(600)), [json.loads(line)["i"] for line in lines])
        finally:
            resume.set()
            if diary.thread.is_alive():
                diary.close()

    def test_close_twice_and_late_pictures_keep_no_jobs(self):
        diary = play.Diary(self.root)
        diary.close()
        diary.picture(np.zeros((9, 16, 3), np.uint8), 1.)
        diary.row(i=1)
        diary.close()
        self.assertTrue(diary.jobs.empty())

    def test_failed_directory_scan_does_not_leave_an_open_file(self):
        diary = play.Diary.__new__(play.Diary)

        def unavailable():
            raise OSError("目录读不到")

        with self.assertLogs(play.logger, "WARNING"):
            diary._begin(self.root, "log.jsonl", "", unavailable)
        diary.close()
        if hasattr(diary, "file"):
            self.addCleanup(diary.file.close)
            self.assertTrue(diary.file.closed)

    def test_everything_needed_to_find_out_what_went_wrong(self):
        diary = play.Diary(self.root)
        port = Desk(lambda t: (np.full((1080, 1920, 3), 90, np.uint8), True))
        reader = Eyes()
        reader.read = lambda frame, t, fast=True, slow=True, real=reader.read: real(dict(foes=(foe(hp=100 - (t - 100)),)), t, fast, slow)
        reader.words = lambda *_: {}
        end = play.Play(port, minutes=.1, seed=1, lookout=Watch(), reader=reader, diary=diary).run()
        diary.thread.join(60.)                              # 假的一场一眨眼就打完了，电脑忙的时候图还没写完
        self.assertEqual(str(diary.folder), end.folder)
        rows = [json.loads(line) for line in (diary.folder / "log.jsonl").read_text(encoding="utf-8").splitlines()]
        kinds = Counter(key for row in rows for key in ("press", "want", "hp", "end") if key in row)
        self.assertGreater(kinds["press"], 2)
        self.assertGreater(kinds["want"], 2)
        self.assertGreater(kinds["hp"], 20)
        self.assertEqual(1, kinds["end"])
        press = next(row for row in rows if "press" in row)
        self.assertTrue(20 < press["lag"] < 200, press)
        pictures = sorted(diary.folder.glob("*.jpg"))
        self.assertGreater(len(pictures), 5)
        self.assertGreaterEqual(min(int(b.stem) - int(a.stem) for a, b in zip(pictures, pictures[1:])), 10, "每秒最多一张")
        self.assertEqual((360, 640), cv2.imdecode(np.fromfile(pictures[0], np.uint8), 1).shape[:2])

    def test_only_the_last_twenty_are_kept(self):
        for k in range(25):
            (self.root / f"20200101_1000{k:02d}").mkdir()
            (self.root / f"20200101_1000{k:02d}" / "log.jsonl").write_text("{}", encoding="utf-8")
        (self.root / "别的").mkdir()
        diary = play.Diary(self.root)
        diary.close()
        left = sorted(p.name for p in self.root.iterdir())
        self.assertEqual(21, len(left))
        self.assertIn("别的", left)
        self.assertNotIn("20200101_100005", left)
        self.assertIn("20200101_100006", left)

    def test_what_is_written_reaches_the_file_at_once(self):
        """电脑蓝屏过：写下来的字不能等到结束、等到下一张图才落进文件。"""
        diary, until = play.Diary(self.root), time.monotonic() + 30.
        diary.row(t=1.)
        while not (text := (diary.folder / "log.jsonl").read_text(encoding="utf-8")) and time.monotonic() < until:
            time.sleep(.01)
        self.assertEqual({"t": 1.}, json.loads(text))
        diary.close()

    def test_a_strange_value_is_written_down_all_the_same(self):
        diary = play.Diary(self.root)
        diary.row(value=np.bool_(True), at=np.float32(1.5))
        diary.close()
        self.assertEqual({"value", "at"}, set(json.loads((diary.folder / "log.jsonl").read_text(encoding="utf-8"))))

    def test_a_disk_that_does_not_work_never_stops_the_fight(self):
        blocked = self.root / "文件"
        blocked.write_text("", encoding="utf-8")
        with self.assertLogs(play.logger, "WARNING"):
            diary = play.Diary(blocked)
        diary.row(t=1.)
        diary.picture(np.zeros((9, 16, 3), np.uint8), 1.)
        diary.close()
        self.assertIsNone(diary.folder)


class GateTests(unittest.TestCase):
    """发按键之前看的那一眼：队伍栏和技能栏都在才算。"""

    def test_on_foot_and_in_battle(self):
        for size in (1920, 2560, 1280):
            self.assertTrue(hud.fighting_ui(Screen(3).menu().team().skills().at(size)))
        self.assertTrue(hud.fighting_ui(Screen(3).menu(True).team(hp=(40, 0, 100), dead=(1,)).skills(e=.5, dodge=0).boss().img))

    def test_riding_in_the_dark_is_not_on_foot(self):
        """真图上碰到过：夜里吊在坐骑下面，右下角一片黑，三个技能圆盘的位置都比旁边「暗」，就当成在步行了。"""
        for back in (0, 12, 20):
            dark = Screen(back=back).menu().team().mounted()
            self.assertFalse(hud.fighting_ui(dark.img), back)
            self.assertIsNone(hud.look(dark.img).value("skill"), back)
        for back in (30, 90, 160):                  # 星鸣技能存几次的，键边上多一圈亮蓝的环：璐璐卡一直有，寒悠悠出过手以后有（12-30 实拍）
            ring = Screen(back=back).menu().team().skills().img
            cv2.circle(ring, tuple(round(v) for v in hud.SKILL), 37, (235, 170, 40), 4, cv2.LINE_AA)
            self.assertTrue(hud.fighting_ui(ring), back)
        self.assertTrue(hud.fighting_ui(Screen(back=30).menu().team().skills().img), "夜里步行照样认得出，靠闪避外面那圈绿环")

    def test_pages_and_riding_are_refused(self):
        for screen in (Screen(3), Screen(back=60), Screen(3).menu(), Screen(3).team(), Screen(3).skills(), Screen(3).menu().team().mounted(),
                       Screen(back=0), Screen(3).boss()):
            self.assertFalse(hud.fighting_ui(screen.img))
        self.assertFalse(hud.fighting_ui(None))
        self.assertFalse(hud.fighting_ui(np.zeros((90, 160, 3), np.uint8)))

class ForeignNamesTests(unittest.TestCase):
    """日服打了汉化的：名牌上的字每一块都要读懂，读不懂的当说不准是谁，不打它（Heads.plain，docs/spec/servers.md）。"""
    KINDS = "嘟噜", "菇噜噜"

    def fight(self, *mobs, ask=True, **more):
        """名牌上写的就是 mobs 里的名字，一律从快手的 read_name 读。返回 (结尾, 假画面, 报上来的几只看不懂的)。"""
        field, told = Meadow(*mobs, names=self.KINDS), []
        field.names, port = heads.Names(self.KINDS, self.KINDS, anyone=True), field.port

        def read_name(text):
            port.plain = True if text in self.KINDS else False if text == "ミズタマ" else None
            return text if port.plain else "嘟噜"          # 换字表里有它：换出来也像一种奇波，照样不算读懂
        port.read_name, port.plain, port.odd_name = read_name, None, told.append
        port.asks = object() if ask else None
        with patch.object(Eyes, "label", lambda eyes, frame, tag, ocr: (9, ocr(next(text for (x, y), text, *_ in frame["tags"] if (x - 22 * tag.size, y) == (tag.x, tag.y))))):
            end, _port = field.play(**{**dict(minutes=.7, alone=True, clear=lambda way, metres: True), **more})
        return end, field, told

    def test_the_one_it_cannot_read_is_left_alone(self):
        ways = dict(平常={}, 来路看清了=dict(scouted=True), 带着奇波=dict(scouted=True, pet=True))
        for name, odd in (("ミズタマ", True), ("水？？", False)):
            for way, more in ways.items():
                with self.subTest(name, way=way):
                    end, field, told = self.fight(((0, 5), name), **more)
                    self.assertEqual(([], 0), (field.hits, end.kills))
                    self.assertEqual([], field.port.pressed("attack", "command_kibo"), "隔空挥一下，自己的奇波也会去打它")
                    self.assertEqual([odd], told[:1])
                    end, field, _ = self.fight(((0, 5), name), ask=False, **more)
                    self.assertTrue(field.hits, "别的服照旧：认不出名字、上面没写 SPECIAL 的照打")

    def test_the_others_are_still_fought(self):
        for way in ({}, dict(scouted=True), dict(scouted=True, pet=True)):
            with self.subTest(**way):
                end, field, told = self.fight(((0, 5), "嘟噜"), ((-3, 6), "菇噜噜"), **way)
                self.assertEqual((2, []), (end.kills, told))

    def test_one_far_apart_does_not_stop_the_rest(self):
        end, field, told = self.fight(((0, 5), "嘟噜"), ((0, -14), "ミズタマ"), scouted=True)
        self.assertEqual(["嘟噜"], [name for _, name in field.fallen])
        self.assertNotIn("ミズタマ", [mob.name for _, mob in field.hits])


if __name__ == "__main__":
    unittest.main()
