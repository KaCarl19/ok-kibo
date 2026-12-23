"""群落循环的流程（src/kibo/hunt_loop.py）。全部在模拟端口上跑，不碰游戏；概率、坐标、名字都是编的。

单独看模拟结果表：python -X utf8 -m tests.test_hunt_loop 表
"""
import json
import logging
import math
import random
import sys
import tempfile
import unittest
from collections import Counter
from dataclasses import replace
from datetime import datetime
from functools import lru_cache
from math import dist
from pathlib import Path

from src.kibo import hunt_plan as hp
from src.kibo.hunt_loop import JOBS, KINDS, SOME, TIERS, UNSURE, HuntLoop, Limits, Look, Result, Rules, Store, tier_number
from src.kibo.records import BEIJING

NOON = datetime(2030, 1, 1, 12, tzinfo=BEIJING).timestamp()
PACE = hp.Pace(fly_mps=10., hop_s=8., station_s=30., look_s=2., kill_s=6., rough_s=0.)
OK = dict(risk_ok=True, explained=True, swept=True, raise_first=True)      # 先调高再抓的步骤多，多数测试走这一路；默认不调高的在 StayTests


def setUpModule():
    logging.getLogger("src.kibo.hunt_loop").disabled = True      # 故意弄坏端口的测试会刷一屏堆栈


def tearDownModule():
    logging.getLogger("src.kibo.hunt_loop").disabled = False


def make_plan(n=4, members=3, rate=.01, gap=60., **more):
    return _plan(n, members, rate, gap, tuple(sorted(more.get("gates", {}).items())))


@lru_cache(None)
def _plan(n, members, rate, gap, gates):
    rates = hp.Rates({"900001": rate}, {"900001": min(1., 5 * rate)}, "测试")
    spots = [hp.Spot(f"xysg:{i}", "xysg", f"演示群{i}", gap * i, 0., (("900001", members),), 600.) for i in range(n)]
    return hp.build(spots, hp.Want(), rates, region="xysg", can_fight=lambda code: True, swept=True, pace=PACE, most=n,
                    gates=dict(gates))


class World:
    """模拟端口：刷怪、重生、信号延迟、看不清、掉线……都在自己的时钟里发生。

    信号的规矩：刷出来以后过一小会儿才显示；每个信号每一眼都可能看不清（给「?」）；偶尔有一个信号闪一下没了，另外两个还在。
    violations 记下「信号已经显示了还打」；hidden_hits 记下「信号还没显示时碰到了它」，后一种流程上躲不开，只统计。
    """

    def __init__(self, plan, *, seed=0, rate=0., delay=1.5, unsure=.1, blink=.03, keeps=True, tier=5,
                 options=(1, 2, 3, 4, 5, 6, 7), answers=None, catch=.5, morph=0., kill_s=None, arrows=False, jitter=0.):
        self.plan, self.rng = plan, random.Random(seed)
        self.rate, self.jitter = rate, jitter                # rate：重生时的概率，None 按计划里每种奇波自己的；流程测试默认不自己出，由 put() 放
        self.delay, self.unsure, self.blink, self.keeps, self.morph = delay, unsure, blink, keeps, morph
        self.tier, self.options, self.catch = tier, options, catch
        self.answers = {"switch": "我看着，你来切", "there": self._still_there, "yours": "抓到了", "vanished": "知道了，接着刷",
                        "sweep": "不扫了，直接刷", "explain": "知道了，开始", "leftover": "照样开始", "newday": "接着刷",
                        "keep": "调回去", "page": "弄好了", "off": "还在，或者不知道", **(answers or {})}
        self.places = {s.key: s.where for s in plan.spots}
        self.t, self.here = NOON, (plan.spots[0].x, -200.)
        self.kill_s = plan.pace.kill_s if kill_s is None else kill_s
        self.fair, self.arrows = True, arrows                # fair：调高以后把握够不够；arrows：大地图、小地图边上看不看得到别处的
        self.scene, self.fighting, self.hp = "world", False, 1.
        self.job, self.asked, self.told, self.saved, self.log = None, [], [], None, []
        self.switching, self.switched = False, None
        self.strikes, self.violations, self.hidden_hits, self.killed, self.rounds = [], [], 0, 0, []
        self.refuse, self.locked, self.cooldown, self.tier_at = set(), set(), 0., -1e9
        self.silent, self.busy = set(), 0                    # busy：还在挨打就去开大地图，开了几次
        self.new_kind, self.interrupt = False, []            # 抓到的是不是新种类；抓到一半时用户做什么
        self.hostile, self.unclear, self.touched_hits = 0., 0., 0                # 没抓住的变成敌人、头上没有标记的机会；没看清结果的机会；碰过的又被打了几下
        self.by_hand = None                                  # 用户说「我自己切好了」时，真的切到了第几档；None 是忘了切
        self.mute, self.careless = False, 0.                 # 真的端口只说得出「特殊」，说不出是哪一种；用户答「没抓到」「先不管它」之前，自己投过一张、没抓住的机会
        self.fresh = True                                    # False 时画面卡住不动
        self.groups = {s.key: self._spawn(s, 0.) for s in plan.spots}     # 开局这一批今天已经扫过，没有特殊的
        self.empty_at = {}
        self.extra = []                                      # 别处的特殊奇波：[x, z, 种类]

    # ---- 世界 ----
    def _spawn(self, spot, rate, daily=False):
        group = []
        for code, n in spot.members:                         # 平均 1.5 只就是有时 1 只、有时 2 只
            p = self.plan.rates.of(code, daily) or 0. if rate is None else rate
            group += [self._member(p) for _ in range(int(n) + (self.rng.random() < n - int(n)))]
        return group

    def _wobble(self):
        return self.rng.uniform(1. - self.jitter, 1. + self.jitter)

    def _member(self, rate, kind=None):
        kind = kind or (self.rng.choice(KINDS) if self.rng.random() < rate else "")
        return {"kind": kind, "shown": self.t + self.rng.uniform(0., self.delay) if kind else None,
                "left": self.kill_s * self._wobble(), "alive": True}

    def put(self, index, kind="闪光", shown=0., old=False):
        """在第几处放一只特殊奇波。old：今天开刷之前就标过它。"""
        self.groups[self.plan.spots[index].key].append({"kind": kind, "shown": self.t + shown, "left": self.kill_s, "alive": True, "old": old})

    def specials(self):
        return [(key, m) for key, group in self.groups.items() for m in group if m["alive"] and m["kind"]]

    def advance(self, seconds):
        before = self.t
        self.t += max(.001, seconds)
        if self.switching and self.job and self.t >= self.job[2] - 3.:      # 点下去就换了，后面几秒是放动画、退回大世界；这时候打断，游戏里已经是新的一档
            self.switching, self.switched = False, self._do_set_tier(**self.job[1])
        if (before + 4 * 3600) // 86400 != (self.t + 4 * 3600) // 86400:     # 北京时间凌晨 4 点整图刷新，用另一套概率
            daily = None if self.rate is None else min(1., 5 * self.rate)
            self.groups, self.empty_at = {s.key: self._spawn(s, daily, True) for s in self.plan.spots}, {}
        for spot in self.plan.spots:
            key = spot.key
            if key in self.empty_at and self.t >= self.empty_at[key] + spot.respawn_s:
                del self.empty_at[key]
                self.groups[key] = self._spawn(spot, self.rate)
        key = self._at()
        if key and self.morph and self.fighting and self.rng.random() < self.morph * seconds:
            ordinary = [m for m in self.groups[key] if m["alive"] and not m["kind"]]
            if ordinary and self.rng.random() < .5:          # 一半是原来那只变了样，一半是又冒出来一只
                self.rng.choice(ordinary).update(kind=self.rng.choice(KINDS), shown=self.t + self.rng.uniform(0., self.delay))
            else:
                self.groups[key].append(self._member(0., self.rng.choice(KINDS)))
        self._settle(key)

    def _settle(self, key):
        if key and key not in self.empty_at and not any(m["alive"] and not m["kind"] for m in self.groups[key]):
            self.fighting = False
            if not any(m["alive"] for m in self.groups[key]):
                self.empty_at[key] = self.t

    @property
    def here(self):
        return self._here

    @here.setter
    def here(self, at):
        self._here = at
        self.gaps = {k: dist(p, at) for k, p in self.places.items()}      # 人不动就不用反复算

    def _at(self):
        return next((k for k, gap in self.gaps.items() if gap <= 15.), None)

    def _still_there(self):
        near = [self.places[k] for k, _ in self.specials()] + [(x, z) for x, z, _ in self.extra]
        return "还在" if any(dist(at, self.here) <= 50. for at in near) else "不见了"

    def user_catches(self):
        """用户亲手把眼前这只抓走了。"""
        for key, m in self.specials():
            if dist(self.places[key], self.here) <= 50.:
                m["alive"] = False
                self._settle(key)
        self.extra = [e for e in self.extra if dist(e[:2], self.here) > 50.]

    def user_misses(self):
        """用户自己投了一张，没抓住：它变成敌人，头上没有标记。"""
        for key, m in self.specials():
            if dist(self.places[key], self.here) <= 50.:
                m["touched"], m["shown"], self.fighting = True, self.t + self.rng.choice((20., 60., math.inf)), True

    # ---- 端口 ----
    def now(self):
        return self.t

    def look(self):
        key, near, far = self._at(), [], 0
        for spot_key, m in self.specials():
            if m["shown"] <= self.t:
                if self.gaps[spot_key] <= 50.:
                    near.append((self.gaps[spot_key], m, self.places[spot_key]))
                else:
                    far += 1
        for x, z, kind in self.extra:
            if dist((x, z), self.here) <= 50.:
                near.append((dist((x, z), self.here), {"kind": kind}, (x, z)))
            else:
                far += 1
        signals = {"minimap": "", "guide": "", "head": ""}
        place, m = None, {}
        if near:
            gap, m, place = min(near, key=lambda r: r[0])
            signals = {"minimap": SOME, "guide": m["kind"] if gap <= 35. else "", "head": m["kind"] if gap <= 10. else ""}
            if self.rng.random() < self.blink:
                signals[self.rng.choice([k for k, v in signals.items() if v])] = ""
                if not any(signals.values()):                # 只有一个信号时不让它整个消失，给看不清
                    signals["minimap"] = UNSURE
        for name in signals:
            if self.mute and signals[name] in KINDS:
                signals[name] = SOME
            if self.rng.random() < self.unsure:
                signals[name] = UNSURE
        targets = sum(m["alive"] and not (m["kind"] and m["shown"] <= self.t) for m in self.groups.get(key, ())) if key else 0
        frame = self.t if self.fresh else self.t - 5.
        return Look(frame, **signals, edge=far if self.arrows else 0, place=place, scene=self.scene, fighting=self.fighting, hp=self.hp,
                    targets=targets, old=m.get("old", False))

    def weigh(self, high):
        return self.fair, f"就在第 {self.tier} 档抓，把握大约 90%；调到第 {high} 档抓，把握大约 85%。"

    def strike(self):
        key = self._at()
        self.strikes.append((self.t, key))
        group = self.groups.get(key, [])
        if any(m["alive"] and m["kind"] and m["shown"] <= self.t for m in group) or any(
                dist((x, z), self.here) <= 50. for x, z, _ in self.extra):
            self.violations.append((self.t, key))
        locked = next((m for m in group if m["alive"] and not (m["kind"] and m["shown"] <= self.t)), None)
        if locked:
            self.fighting = True
            self.hidden_hits += bool(locked["kind"])
            self.touched_hits += bool(locked.get("touched"))
            locked["left"] -= self.per_strike
            if locked["left"] <= 1e-9:
                locked["alive"] = False
                self.killed += 1
        self._settle(key)

    per_strike = .2                                          # 一下抵多少秒的伤害；和流程的节拍一致时，打一只正好 kill_s

    def cease(self):
        self.log.append("cease")
        self.job = None

    def release(self):
        self.log.append("release")

    def start(self, name, **args):
        self.log.append((name, *args.values()))
        if name == "go" and dist(args["place"], self.here) > 1.:
            self.fighting = False
            spot = next((s for s in self.plan.spots if s.key == args["spot"]), None)
            seconds = (hp.leg(self.here, spot, self.plan.pace) if spot else
                       dist(args["place"], self.here) / self.plan.pace.fly_mps + self.plan.pace.hop_s) * self._wobble()
        else:
            seconds = {"go": 0., "read_tier": 5., "set_tier": 6., "retreat": 3., "locate": 5., "throw": 2.5,
                       "revive": 10., "reconnect": 60., "dismiss": 2., "home": 3.}[name]
        self.job = (name, args, self.t + seconds)
        self.switching = name == "set_tier" and name not in self.refuse | self.silent

    def poll(self):
        if self.job is None or self.t < self.job[2]:
            return None
        name, args, _ = self.job
        if name in self.silent:
            return None                                      # 一直没有回音，等流程自己判超时
        self.job = None
        if name in self.refuse:
            return Result(False, note="不行")
        if name in ("read_tier", "set_tier") and self.fighting:
            self.busy += 1
            return Result(False, note="游戏停在「战斗」")
        if name == "set_tier" and not self.switching:
            return self.switched
        return getattr(self, "_do_" + name, lambda **a: Result(True))(**args)

    def _do_go(self, place, **_):
        self.here = tuple(place)
        return Result(True)

    def _do_read_tier(self):
        return Result(True, (self.tier, self.options))

    def _do_set_tier(self, tier):
        if tier in self.locked:
            return Result(False, note="locked")
        if self.t - self.tier_at < self.cooldown:
            return Result(False, self.cooldown - (self.t - self.tier_at), "cooling")
        if tier > self.tier and not self.keeps:
            for _, m in self.specials():
                m["alive"] = False
        self.tier, self.tier_at = tier, self.t
        return Result(True, tier)

    def _do_retreat(self):
        self.fighting = False
        return Result(True)

    def _do_locate(self):
        return Result(self.arrows, [(x, z) for x, z, _ in self.extra] + [self.places[k] for k, m in self.specials() if m["shown"] <= self.t])

    def _do_throw(self, kind, place):
        """一整只：进星结界面、投几张、看结果、退出来。没抓住的多半会打过来，有的头上不再有标记。value 是 capture_hands.Outcome 的每一样。"""
        self.rounds.append((kind, place))
        if self.interrupt:
            self.interrupt.pop()()
            return self.end("left", "你叫停了。", thrown=0)
        ok, seen = self.rng.random() < self.catch, self.rng.random() >= self.unclear
        near, others = [row for row in self.specials() if dist(self.places[row[0]], self.here) <= 50.], 0
        if near:                                             # 走近一看已经不见了的，投不着
            key, m = min(near, key=lambda r: dist(self.places[r[0]], self.here))
            m["touched"], others = True, sum(one is not m and one["shown"] <= self.t for _, one in near)          # 打起来的、走开几步的，十米以外看不到
            if ok:
                m["alive"] = False
                self._settle(key)
            elif self.rng.random() < self.hostile:
                m["shown"] = self.t + self.rng.choice((4., 60., math.inf))
        self.fighting = self.fighting or not ok
        page = ok and self.new_kind
        return self.end(("caught" if ok else "escaped") if seen else "left", "它是第一次抓到的，画面停在介绍那一页。" if page else "" if seen else "没看清抓没抓到。",
                        page=page, back=not page, stirred=True, others=others, unsure=not seen)

    @staticmethod
    def end(how, why="", *, thrown=1, page=False, back=True, others=0, stirred=False, unsure=False):
        """和 capture_hands.Outcome 一样。停在介绍页的没转过圈，不知道旁边还有没有别的。"""
        return Result(True, dict(how=how, why=why, thrown=thrown, page=page, back=back, others=others, alone=how in ("caught", "gone") and not page and not others, stirred=stirred,
                                 stuck="请点一下左边空白的地方。" if page else "", unsure=unsure), why)

    def over(self, target):
        self.log.append(("over", target))

    def _do_revive(self):
        self.scene, self.hp, self.here = "world", 1., (-500., -500.)
        return Result(True)

    def _do_reconnect(self):
        self.scene = "world"
        return Result(True)

    _do_dismiss = _do_home = _do_reconnect

    def notify(self, text):
        self.told.append(text)

    def ask(self, question):
        self.asked.append(question.key)

    def save(self, doc):
        self.saved = json.loads(json.dumps(doc))             # 真存盘也要过一遍 JSON


def start(plan, world, rules=None, **more):
    return HuntLoop(plan, world, Rules(**{**OK, **(rules or {})}), **more)


def answer(loop, world):
    if loop.question:
        choice = world.answers.get(loop.question.key)
        choice = choice() if callable(choice) else choice
        if choice == "抓到了":
            world.user_catches()
        if choice in ("没抓到", "先不管它") and world.rng.random() < world.careless:
            world.user_misses()
        if choice == "我自己切好了" and world.by_hand:
            world.tier = world.by_hand
        if choice is not None:
            loop.reply(choice)


def drive(loop, world, *, until=lambda: False, steps=60_000, errors=0):
    """推到结束或者 until 成立。返回走了几步。流程自己出了错也算不过（它会接住错误去收尾，这里要翻出来）。"""
    for n in range(steps):
        if until():
            return n
        wait = loop.step()
        if loop.errors > errors:
            raise AssertionError(f"流程出错：{loop.trouble}")
        if wait is None:
            return n
        world.advance(wait)
        answer(loop, world)
    raise AssertionError(f"走了 {steps} 步还没停：{loop.phase} {world.told[-3:]}")


def settled(world, original=5):
    """收尾的规矩：档位回到原来的，或者明确告诉了用户没调回来。"""
    return world.tier == original or any(TIERS[original - 1] in text and "没调回" in text for text in world.told)


class RestoreTests(unittest.TestCase):
    def test_the_enemies_are_gone_half_way_through_the_retreat(self):
        """调档以前正在脱战，血条刚好没了，就直接去调：照样要先记下原来是第几档，不然结束时调不回去，用户也不知道。"""
        world = World(make_plan(n=2), unsure=0., blink=0.)
        loop = start(world.plan, world)
        look = world.look
        world.look = lambda: replace(look(), fighting=loop.phase == "lower" and loop._doing is None)
        drive(loop, world, until=lambda: world.tier == 1)
        self.assertIn(("retreat",), world.log)
        self.assertEqual({"xysg": {"original": 5, "ours": [1]}}, world.saved["ledger"]["restore"])


class SmallRuleTests(unittest.TestCase):
    def test_tier_number(self):
        self.assertEqual([tier_number(name) for name in TIERS], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(tier_number("灵之星流 星脉紊乱"), 5)
        self.assertEqual(tier_number("恒之星洲"), 7)             # 识字错一个
        self.assertIsNone(tier_number("灵之星洄"))               # 头像第 5 档、尾像第 4 档，不猜
        self.assertIsNone(tier_number("大地图"))
        self.assertIsNone(tier_number(None))

    def test_look_rules(self):
        self.assertTrue(Look(1.).clear)
        for field in ("minimap", "guide", "head"):
            with self.subTest(field):
                self.assertEqual(Look(1., **{field: "星彩"}).found, "星彩")
                self.assertFalse(Look(1., **{field: UNSURE}).clear)
                self.assertEqual(Look(1., **{field: UNSURE}).found, "")
        self.assertEqual(Look(1., minimap=SOME, head="闪光异色").found, "闪光异色")
        self.assertFalse(Look(1., edge=None).clear)

    def test_game_day_matches_the_rest_of_the_project(self):
        from src.kibo.daily_search import game_day as official
        for hour in (0, 3.99, 4, 4.01, 12, 23.9):
            t = datetime(2030, 1, 5, tzinfo=BEIJING).timestamp() + hour * 3600
            self.assertEqual(HuntLoop.day_of(t), official(t), hour)

    def test_only_one_place_attacks(self):
        source = Path(sys.modules[HuntLoop.__module__].__file__).read_text(encoding="utf-8")
        self.assertEqual(source.count(".strike("), 1)


class StartTests(unittest.TestCase):
    def setUp(self):
        self.plan = make_plan()
        self.world = World(self.plan)

    def test_no_risk_confirmation_means_no_input(self):
        loop = start(self.plan, self.world, dict(risk_ok=False))
        drive(loop, self.world)
        self.assertEqual([x for x in self.world.log if x not in ("cease", "release")], [])
        self.assertIn("风险", self.world.told[-1])
        self.assertEqual(self.world.tier, 5)

    def test_first_time_explains_before_doing_anything(self):
        self.world.answers["explain"] = "先不了"
        loop = start(self.plan, self.world, dict(explained=False))
        drive(loop, self.world)
        self.assertEqual(self.world.asked, ["explain"])
        self.assertEqual([x for x in self.world.log if x not in ("cease", "release")], [])

    def test_sweep_first(self):
        self.world.answers["sweep"] = "先去扫图"
        for swept in (False, None):
            with self.subTest(swept):
                loop = start(self.plan, self.world, dict(swept=swept))
                drive(loop, self.world)
                self.assertEqual(self.world.asked[-1], "sweep")
                self.assertEqual(self.world.tier, 5)
                self.assertNotIn("set_tier", [x[0] for x in self.world.log if isinstance(x, tuple)])

    def test_the_tier_just_read_is_not_read_again(self):
        """读完等级问一句「照样开始吗」，马上答了：不用再开一次大地图（实机上白花十二秒）。隔了很久才答的，用户可能自己换过，重新读。"""
        for wait, times in ((0., 1), (600., 2)):
            world = World(self.plan, arrows=True, answers={"leftover": None})
            world.extra.append((900., 900., "闪光"))
            loop = start(self.plan, world)
            drive(loop, world, until=lambda: loop.question)
            world.advance(wait)
            loop.reply("照样开始")
            drive(loop, world, until=lambda: loop.phase == "lower")
            with self.subTest(wait):
                self.assertEqual(times, world.log.count(("read_tier",)))

    def test_leftover_specials_are_asked_about_before_changing_the_tier(self):
        self.world.answers["leftover"] = "先去抓"
        loop = start(self.plan, self.world, dict(leftover=2))
        drive(loop, self.world)
        self.assertEqual((self.world.asked, self.world.tier), (["leftover"], 5))
        world = World(self.plan, arrows=True, answers={"leftover": "先去抓"})    # 记录里没有，大地图上看到了，一样先问
        world.put(2)
        drive(start(self.plan, world), world)
        self.assertEqual((world.asked, world.tier, world.strikes), (["leftover"], 5, []))

    def test_original_tier_is_saved_before_it_is_touched(self):
        loop = start(self.plan, self.world)
        drive(loop, self.world, until=lambda: any(isinstance(x, tuple) and x[0] == "set_tier" for x in self.world.log))
        self.assertEqual(self.world.tier, 5)                     # 还没切成，但账已经记了
        self.assertEqual(self.world.saved["ledger"]["restore"]["xysg"]["original"], 5)

    def test_low_tier_choice(self):
        drive(start(self.plan, self.world), self.world, until=lambda: self.world.strikes)
        self.assertEqual(self.world.tier, 1)
        higher = make_plan(gates={"900001": 3})
        world = World(higher)
        drive(start(higher, world), world, until=lambda: world.strikes)
        self.assertEqual(world.tier, 3)
        world = World(higher, tier=2)                            # 是为了碰得上它才调上来的，不能说成「你本来就在」
        drive(start(higher, world), world, until=lambda: world.strikes)
        self.assertIn("。抓的时候也在「跃之星涌」，不会另外调高；", next(text for text in world.told if text.startswith("开始打。")))
        world = World(self.plan, options=(2, 3, 4, 5))
        drive(start(self.plan, world), world, until=lambda: world.strikes)
        self.assertEqual(world.tier, 2)

    def test_a_tier_read_only_by_half_is_read_again(self):
        """旁边有奇波在打的时候，等级那一页点不开：只看得到现在是第几档，能选哪几档没看到，该调到哪一档就定不下来。当没读到，先跑开，再读一次。"""
        world, half = self.world, []

        def read():
            half.append(("retreat",) not in world.log)
            return Result(True, (world.tier, None if half[-1] else world.options), "游戏提示战斗中不能换难度，能选哪几档没看到。" * half[-1])
        world._do_read_tier = read
        drive(start(self.plan, world), world, until=lambda: world.strikes)
        self.assertEqual(([True, False], 1), (half, world.tier))

    def test_the_list_that_never_shows_does_not_hold_it_up(self):
        """那一页一直看不清：试过几次就算了，照能知道的来，把用哪一档说出来。单子上自己选了档位的，照选的那一档。"""
        for low, tier in ((None, 5), (2, 2)):
            world = World(self.plan, options=None)
            with self.subTest(low=low):
                drive(start(self.plan, world, dict(low=low)), world, until=lambda: world.strikes)
                self.assertEqual((3, tier), (world.log.count(("read_tier",)), world.tier))
                self.assertTrue([text for text in world.told if "能选哪几档一直没看到" in text and TIERS[tier - 1] in text], world.told)

    def test_a_half_read_long_ago_does_not_make_it_run_from_a_special(self):
        """开头有一眼只读到一半，后来读成了。用户自己切好档位、要再读一次的时候，特殊奇波就在旁边：不能还当成有谁追着，又跑开。"""
        plan, looks = make_plan(n=2), []
        world = World(plan, answers={"switch": "我自己切好了"})

        def read():
            looks.append(world.log.count(("retreat",)))
            return Result(True, (world.tier, None if len(looks) == 1 else world.options), "")
        world._do_read_tier = read
        world.put(1)
        loop = start(plan, world, dict(high=5))
        drive(loop, world, until=lambda: "switch" in world.asked)
        self.assertEqual([0, 1], looks[:2])
        world.tier, seen, runs = 6, len(looks), world.log.count(("retreat",))
        drive(loop, world, until=lambda: world.asked[-1] == "there")
        self.assertEqual([runs], looks[seen:])

    def test_unreadable_tier_stops_before_changing_anything(self):
        self.world.refuse.add("read_tier")
        drive(start(self.plan, self.world), self.world)
        self.assertEqual((self.world.tier, self.world.strikes), (5, []))
        self.assertTrue(any("读不出" in t for t in self.world.told))

    def test_special_already_here_is_handled_at_the_original_tier(self):
        self.world.put(3)
        self.world.here = self.plan.spots[3].where
        drive(start(self.plan, self.world), self.world)
        self.assertEqual(self.world.strikes, [])
        self.assertNotIn("set_tier", [x[0] for x in self.world.log if isinstance(x, tuple)])


    def test_nothing_is_sent_before_the_user_agrees(self):
        """上次断在半路、档位还没调回去，也得先确认过风险、看过说明，才能动手去调。"""
        pending = dict(schema=1, run=None, ledger={"restore": {"xysg": {"original": 5, "ours": [1]}}})
        for rules in (dict(risk_ok=False), dict(explained=False)):
            with self.subTest(rules):
                world = World(self.plan, tier=1, answers={"explain": None})
                loop = start(self.plan, world, rules, saved=pending)
                loop.step()
                loop.stop()
                drive(loop, world)
                self.assertEqual([x for x in world.log if x not in ("cease", "release")], [])
                self.assertIn("没调回", world.told[-1])

    def test_questions_already_answered_are_not_asked_again_after_a_crash(self):
        loop = start(self.plan, self.world, dict(swept=False, leftover=1))
        drive(loop, self.world, until=lambda: loop.meter.visits == 1)
        self.assertEqual(self.world.asked, ["sweep", "leftover"])
        drive(start(self.plan, self.world, dict(swept=False, leftover=1), saved=self.world.saved), self.world,
              until=lambda: self.world.killed >= 6)
        self.assertEqual(self.world.asked, ["sweep", "leftover"])


    def test_forgetting_the_checkbox_does_not_lose_progress(self):
        loop = start(self.plan, self.world)
        drive(loop, self.world, until=lambda: loop.meter.visits == 2)
        drive(start(self.plan, self.world, dict(risk_ok=False), saved=self.world.saved), self.world)
        self.assertEqual(start(self.plan, self.world, saved=self.world.saved).meter.visits, 2)

    def test_already_at_the_lowest_tier(self):
        world = World(self.plan, tier=1)
        loop = start(self.plan, world)
        drive(loop, world, until=lambda: world.strikes)
        self.assertNotIn("set_tier", [x[0] for x in world.log if isinstance(x, tuple)])
        self.assertTrue(any("抓的时候也在「初之星溯」，不会另外调高" in t for t in world.told))


class RotationTests(unittest.TestCase):
    def test_sets_off_at_once(self):
        """真的端口要到下一拍才动身：交代下去以后马上来下一拍，不干等一秒。一圈十几处，白等的都算在十分钟里。"""
        plan = make_plan(n=3)
        world = World(plan)
        loop, waits, begun, real = start(plan, world), [], [], world.start
        world.start = lambda name, **args: (begun.append(name), real(name, **args))[1]
        for _ in range(4000):
            answer(loop, world)
            before = len(begun)
            wait = loop.step()
            if len(begun) > before and begun[-1] == "go":
                waits.append(wait)
            if len(waits) >= 3:
                break
            world.advance(wait)
        self.assertEqual([loop.limits.beat] * 3, waits)

    def test_goes_back_to_the_special_one_at_once(self):
        plan = make_plan(n=3)
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "fight")
        loop.run["special"] = {**loop._fresh_marks(), "kind": "闪光", "place": list(plan.spots[1].where), "back": False, "touched": False, "drawn": False}
        loop.phase, loop._doing = "return", None
        self.assertEqual(loop.limits.beat, loop._p_return(None, world.t))
        self.assertEqual(loop.limits.beat_go, loop._p_return(None, world.t))

    def test_visits_in_order_and_waits_for_respawn(self):
        plan = make_plan(n=3)
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.meter.visits >= 7)
        goes = [x[2] for x in world.log if isinstance(x, tuple) and x[0] == "go"]
        keys = [s.key for s in plan.spots]
        self.assertEqual(goes[:7], [keys[i % 3] for i in range(7)])
        self.assertEqual(world.killed, loop.meter.kills)
        self.assertEqual(loop.meter.kills, 21)
        for key in keys:
            times = [t for t, at in world.strikes if at == key]
            gaps = [b - a for a, b in zip(times, times[1:]) if b - a > 60]
            self.assertTrue(gaps and all(600 <= gap < 640 for gap in gaps), gaps)     # 等满重生时间才回来打

    def test_never_attacks_before_a_steady_clear_look(self):
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        arrived = []
        drive(loop, world, until=lambda: (loop.phase == "watch" and arrived.append(world.t)) or world.strikes)
        self.assertGreaterEqual(world.strikes[0][0] - arrived[0], Limits().settle - 1e-6)

    def test_unclear_or_frozen_picture_is_never_attacked(self):
        for name, setup in (("看不清", lambda w: setattr(w, "unsure", 1.)), ("画面卡住", lambda w: setattr(w, "fresh", False))):
            with self.subTest(name):
                plan = make_plan()
                world = World(plan)
                setup(world)
                loop = start(plan, world)
                drive(loop, world)
                self.assertEqual(world.strikes, [])
                self.assertEqual(world.tier, 5)
                self.assertIn("连续 3 处", world.told[-1])

    def test_low_health_leaves_and_waits_for_the_user(self):
        plan = make_plan()
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: world.strikes)
        world.hp = .2
        drive(loop, world, until=lambda: loop.phase == "paused")
        count = len(world.strikes)
        self.assertIn(("retreat",), world.log)
        world.hp = 1.
        loop.resume()
        drive(loop, world, until=lambda: len(world.strikes) > count)

    def test_unreachable_spots_are_skipped_then_it_stops(self):
        plan = make_plan(n=6)
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.meter.visits == 2)
        world.refuse.add("go")
        drive(loop, world)
        self.assertIn("连续 3 处", world.told[-1])
        self.assertEqual(world.tier, 5)

    def test_waiting_for_a_late_respawn_is_not_mistaken_for_a_blurry_picture(self):
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world, limits=Limits(beat_rest=30.))
        drive(loop, world, until=lambda: loop.phase == "rest")
        world.empty_at[plan.spots[0].key] += 45.                            # 比预计晚了 45 秒才重生
        drive(loop, world, until=lambda: loop.meter.visits == 2)
        self.assertFalse(any("跳过" in t for t in world.told))

    def test_empty_spot_is_tried_again_later(self):
        plan = make_plan(n=2)
        world = World(plan)
        for m in world.groups[plan.spots[0].key]:
            m["alive"] = False
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.meter.visits == 2)
        self.assertEqual(loop.meter.kills, 6)
        self.assertEqual(world.violations, [])

    def test_counting_is_left_to_the_eyes_when_they_count(self):
        """实机上到了先看见一只，走近了才看见别的，一下倒一只。照「面前少了几只」算会记成打了一只，所以端口自己数着的照它的数。"""
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world, dict(swept=False))
        rows = iter([(1, 0, 1), (3, 0, 3), (2, 1, 3), (2, 2, 4), (3, 1, 4), (2, 2, 4), (1, 3, 4), (1, 4, 4), (0, 4, 4)])       # (还剩, 打倒, 一共看到)。中间有一只以为倒了，又冒出来
        look, now = world.look, [(1, 0, 1)]

        def counting():
            if loop.phase == "fight":
                now.append(next(rows))
            return replace(look(), targets=now[-1][0], counted=(1, *now[-1][1:]))
        world.look, world.strike = counting, lambda: None
        drive(loop, world, until=lambda: loop.meter.visits == 1)
        self.assertEqual((4, 4), (loop.meter.kills, loop.meter.seen))
        self.assertAlmostEqual(plan.due(0, first=True), loop.meter.due, msg="这一处住三只，多出来的是旁边顺手打的，不多算机会")

    def test_kills_are_kept_when_the_hands_are_picked_up_again(self):
        """打倒两只以后画面断了一下：重新拿起手的从零数起，中间那一眼又没带着数。前面两只不能丢，也不能记两遍。"""
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        rows = iter([(3, (1, 0, 3)), (2, (1, 1, 3)), (1, (1, 2, 3)), (1, None), (1, (2, 0, 1)), (0, (2, 1, 1))])
        look, now = world.look, [(3, (1, 0, 3))]

        def counting():
            if loop.phase == "fight":
                now.append(next(rows))
            return replace(look(), targets=now[-1][0], counted=now[-1][1])
        world.look, world.strike = counting, lambda: None
        drive(loop, world, until=lambda: loop.meter.visits == 1)
        self.assertEqual((3, 3), (loop.meter.kills, loop.meter.seen))

    def test_badly_hurt_before_anything_is_found(self):
        """还在找，路过的精英怪已经把人咬得只剩一点血：先跑开、停下来请人补血，不接着找。"""
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "watch")
        look = world.look
        world.look = lambda: replace(look(), targets=None, hp=.1)
        drive(loop, world, until=lambda: loop.phase == "paused")
        self.assertEqual([], world.strikes)
        self.assertIn("血量低于", world.told[-1])

    def test_somebody_passing_by_does_not_use_up_the_chances(self):
        """等重生的时候来了一只路过的精英怪：不是要打的，甩开它接着等，不算「没打成」，也不改什么时候重生。"""
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "rest")
        due, came = dict(loop.run["due"]), world.t
        retreats = lambda: sum(isinstance(x, tuple) and x[0] == "retreat" for x in world.log)
        for _ in range(4):
            before, world.fighting = retreats(), True
            drive(loop, world, until=lambda: retreats() > before)
            drive(loop, world, until=lambda: loop.phase == "rest")
        self.assertLess(world.t - came, 200.)
        self.assertEqual((due, 0), (loop.run["due"], loop._skips))
        self.assertFalse(any("跳过" in text for text in world.told))

    def test_killing_a_passer_by_while_waiting_does_not_count_as_a_visit(self):
        """等重生的时候来了一只路过的，普通的都打，打倒了它。这一处的三只还没出来：重生的时间不改，也不算来过一回，接着等。"""
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "rest")
        due, look, there, bout = dict(loop.run["due"]), world.look, [1], [100]

        def passing():
            seen = look()
            return replace(seen, targets=there[0], counted=(bout[0], 1 - there[0], 1)) if there else seen
        world.look, strike, world.strike = passing, world.strike, lambda: there.__setitem__(0, 0)
        drive(loop, world, until=lambda: loop.phase == "fight")
        drive(loop, world, until=lambda: loop.phase == "rest")
        self.assertEqual((due, 1, 4), (loop.run["due"], loop.meter.visits, loop.meter.kills))
        there.clear()
        world.strike = strike
        drive(loop, world, until=lambda: loop.meter.visits == 2)
        self.assertEqual(7, loop.meter.kills, "到点重生了，照样是三只")

    def test_killing_the_ones_left_from_last_time_clears_the_spot(self):
        """上一圈打倒一只，另外两只飞得高就走了。下一圈回来还没到重生的时候，那两只落下来了，打掉：这一处已经清完，马上接着转。
        原来当成打了路过的，站在原地等到点，再等一分钟说「没有重生」，白等几百秒。"""
        for first, left in ((3, 2), (2, 1)):                 # 单子上写平均三只，这回只看到两只的，剩下的照真看到的算
            with self.subTest(first=first):
                self.leftovers(first, left)

    def leftovers(self, first, left):
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "fight")
        loop.run["trialed"] = 0
        real, stage = world.look, [("fight", 1, first)]          # 这一场倒一只，另外的够不着，当打完了

        def look():
            seen, (_, felled, most) = real(), stage[0]
            return replace(seen, targets=max(0, most - felled) if stage[0][0] == "back" else 0, counted=(len(stage), felled, most))
        world.look = look
        drive(loop, world, until=lambda: loop.phase == "rest")
        self.assertEqual((1, left), (loop.meter.visits, loop.run["stood"][plan.spots[0].key]))
        due = dict(loop.run["due"])
        stage[:] = [("back", 0, left), None]                 # 留下的落下来了
        world.strike = lambda: stage.__setitem__(0, ("back", left, left))
        began = world.t
        drive(loop, world, until=lambda: loop.meter.visits == 2)
        self.assertLess(world.t - began, 60.)
        self.assertGreater(loop.run["due"][plan.spots[0].key], due[plan.spots[0].key], "从现在起再等它们重生")
        self.assertEqual(0, loop.run["stood"][plan.spots[0].key])

    def test_a_frozen_machine_is_not_a_blurred_picture(self):
        """打到一半电脑卡住六秒（杀毒在扫、画面停了），一眼都没看成：回过神来接着打，不当成「看不清了」走掉。一直在看、一直看不清的，照旧五秒就走。"""
        for frozen in (True, False):
            plan = make_plan(n=1)
            world = World(plan, unsure=0., blink=0.)
            loop = start(plan, world)
            world.strike = lambda: None                      # 先别打倒，看它卡住以后走不走
            drive(loop, world, until=lambda: loop.phase == "fight" and loop._good_at)
            look, stuck = world.look, [world.t]

            def late():
                if frozen and stuck:
                    world.t += 6.
                    stuck.clear()
                    return replace(look(), frame=world.t - 1.)          # 卡完头一眼拿到的还是旧画面
                return look() if frozen else replace(look(), minimap=UNSURE)
            world.look = late
            with self.subTest(frozen=frozen):
                until = world.t + 14.
                drive(loop, world, until=lambda: world.t > until or any("看不清" in text for text in world.told))
                self.assertEqual((frozen, not frozen), (loop.phase == "fight", any("看不清" in text for text in world.told)))

    def test_a_spot_that_failed_is_not_walked_into_again_at_once(self):
        """刚说了「挤在一起，怕打错」，它们还站在眼前：隔够了时间再来试，不马上又走进去；再没打成照样算一次，不能没完没了。"""
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        look, tries = world.look, []

        def crowded():
            if loop.phase != "fight":
                return look()
            tries.append(world.t)
            return replace(look(), targets=None, why="和别的奇波挤在一起")
        world.look = crowded
        drive(loop, world)
        self.assertIn("连续 3 处", world.told[-1])
        self.assertEqual((3, []), (len(tries), world.strikes))
        self.assertTrue(all(b - a >= loop.limits.retry for a, b in zip(tries, tries[1:])), tries)

    def test_places_where_something_got_hurt_are_counted_apart(self):
        """2026-12-23 14:26 那趟：连着三处没打成就停，里面两处其实打着了。打着过、没打倒的，和没找到、去不了的不一起数：另外数，连着六处才停。"""
        for hurts, tries, said in (([True, True, False, False, True, False], 6, "连续 3 处都没打成"), ([True] * 9, 6, "连续 6 处都打着了、没打倒"), ([False] * 9, 3, "连续 3 处都没打成")):
            world = World(make_plan(n=9), unsure=0., blink=0.)
            loop = start(world.plan, world)
            look, went = world.look, []

            def beaten():
                if loop.phase != "fight":
                    return look()
                if not went or went[-1] != loop.spot.key:
                    went.append(loop.spot.key)
                return replace(look(), targets=None, why="走近了又不见了", hurt=hurts[len(went) - 1])
            world.look = beaten
            drive(loop, world)
            with self.subTest(hurts=hurts):
                self.assertEqual(tries, len(went))
                self.assertIn(said, world.told[-1])

    def test_a_place_that_gave_something_is_not_a_failure(self):
        """混着的地方，每处打倒一只、剩下的怕打错：没白来，不能连着六处就收工，还说「都没打倒」。最后一只和收场是同一眼看到的，也要记上账。"""
        world = World(make_plan(n=9), unsure=0., blink=0.)
        loop = start(world.plan, world)
        look, went = world.look, []

        def crowded():
            if loop.phase != "fight":
                return look()
            went.append(loop.spot.key)
            return replace(look(), targets=None, why="和别的奇波挤在一起，怕打错", hurt=True, counted=(len(went), 1, 2))
        world.look = crowded
        drive(loop, world, until=lambda: len(went) == 9)
        self.assertGreaterEqual(loop.meter.kills, 8)
        self.assertEqual((0, 0), (loop._weak, loop._skips))
        self.assertFalse(any("连续" in text for text in world.told), world.told)

    def test_six_in_a_row_starts_over_after_one_goes_well(self):
        """连着六处打着了、没打倒才停：中间有一处打完了，就从头数。"""
        world = World(make_plan(n=9), unsure=0., blink=0.)
        loop = start(world.plan, world)
        look, went = world.look, []

        def beaten():
            if loop.phase != "fight":
                return look()
            if not went or went[-1] != loop.spot.key:
                went.append(loop.spot.key)
            return look() if len(went) == 6 else replace(look(), targets=None, why="走近了又不见了", hurt=True)
        world.look = beaten
        drive(loop, world, until=lambda: len(went) == 9)
        self.assertFalse(any("连续" in text for text in world.told), world.told)

    def test_places_where_they_fly_too_high_are_counted_apart(self):
        """只有近战的人刷会飞的，连着三处够不着是常事：不算进「连着 3 处没打成」，也不算进「连着 6 处打着了没打倒」。转满一整圈全是这样才停，说清楚换什么。"""
        for highs, tries, said in (([True] * 20, 7, "近战够不着"), ([True, True, True, False, False, False], 6, "连续 3 处都没打成"), ([False, True, False, True, False], 5, "连续 3 处都没打成")):
            for hurt in (False, True):
                world = World(make_plan(n=7), unsure=0., blink=0.)
                loop = start(world.plan, world)
                look, went = world.look, []

                def beaten():
                    if loop.phase != "fight":
                        return look()
                    if not went or went[-1] != loop.spot.key:
                        went.append(loop.spot.key)
                    high = highs[len(went) - 1]
                    return replace(look(), targets=None, why="它们飞得太高，近战够不着" if high else "走近了又不见了", high=high, hurt=high and hurt)
                world.look = beaten
                drive(loop, world)
                with self.subTest(highs=highs, hurt=hurt):
                    self.assertEqual(tries, len(went))
                    self.assertIn(said, world.told[-1])

    def test_one_place_done_starts_the_count_of_high_ones_again(self):
        world = World(make_plan(n=4), unsure=0., blink=0.)
        loop = start(world.plan, world)
        look, seen = world.look, []

        def sometimes():                    # 每四处打成一处，别的都飞得太高
            if loop.phase == "fight" and loop.run["index"] % 4:
                seen.append(loop._high)
                return replace(look(), targets=None, why="它们飞得太高，近战够不着", high=True)
            return look()
        world.look = sometimes
        drive(loop, world, until=lambda: loop.run["rounds"] >= 3)
        self.assertGreaterEqual(loop.run["rounds"], 3, "没有停")
        self.assertEqual({0, 1, 2}, set(seen))

    def test_failing_before_the_respawn_time_is_a_failure_too(self):
        """清完以后还没到重生的时候它们就又出来了，去打却没打成：照样算一次、隔够了再试，不能一直进进出出到该重生的时候。"""
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "rest")
        look, tries = world.look, []

        def crowded():
            if loop.phase == "fight":
                tries.append(world.t)
                return replace(look(), targets=None, why="和别的奇波挤在一起")
            return replace(look(), targets=2)
        world.look = crowded
        drive(loop, world)
        self.assertIn("连续 3 处", world.told[-1])
        self.assertEqual(3, len(tries))
        self.assertTrue(all(b - a >= loop.limits.retry for a, b in zip(tries, tries[1:])), tries)

    def test_a_late_respawn_is_not_stood_beside(self):
        """到点了还没重生，先跳过；后来就在眼前重生了：上次不是没打成，不用等满再试的时间，马上去打。"""
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        look, empty = world.look, [True]
        world.look = lambda: replace(look(), targets=0) if empty[0] else look()
        drive(loop, world, until=lambda: any("跳过" in text for text in world.told))
        drive(loop, world, until=lambda: loop.phase == "rest")
        empty[0], back = False, world.t
        drive(loop, world, until=lambda: world.strikes)
        self.assertLess(world.t - back, 30.)

    def test_nobody_there_and_something_chasing(self):
        """这一处还没重生，却有别的在追：先跑开再走，不然上不了坐骑。"""
        plan = make_plan(n=2)
        world = World(plan, unsure=0., blink=0.)
        for m in world.groups[plan.spots[0].key]:
            m["alive"] = False
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "watch")
        world.fighting = True
        drive(loop, world, until=lambda: any("跳过" in text for text in world.told))
        self.assertIn("retreat", [x[0] for x in world.log if isinstance(x, tuple)])
        self.assertEqual(1, loop.run["index"])

    def test_pausing_while_shaking_it_off_goes_on_to_the_next_spot(self):
        """清完了，正在甩掉追着的，这时候按暂停再继续：直接去下一处，不在原地等它重生。"""
        plan = make_plan(n=2)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        strike = world.strike
        world.strike = lambda: (strike(), setattr(world, "fighting", True))
        drive(loop, world, until=lambda: loop.meter.visits == 1)
        self.assertEqual("leave", loop.phase)
        loop.pause()
        loop.step()
        self.assertEqual(("paused", 1), (loop.phase, loop.run["index"]))
        world.fighting, world.strike = False, strike
        loop.resume()
        drive(loop, world, until=lambda: loop.meter.visits == 2)
        self.assertEqual(plan.spots[1].key, loop.run["visited"][-1])

    def test_stands_still_whenever_it_is_not_striking(self):
        """端口走着的时候前进键一直按着。看不清、没有人要歇一会儿的时候，都得先松手。"""
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "fight")
        look = world.look
        world.look = lambda: replace(look(), minimap=UNSURE)
        world.log.clear()
        loop.step()
        self.assertEqual(["cease"], world.log)
        world.look, loop.phase = lambda: replace(look(), targets=0), "watch"
        loop.run["due"][loop.spot.key] = world.now() - 5.                   # 刚到点，还没出来
        for _ in range(60):
            world.log.clear()
            wait = loop.step()
            world.advance(wait)
            if wait > .5:
                break
        self.assertEqual((True, "cease"), (wait > .5, world.log[-1]))

    def test_does_not_hang_about_where_nothing_lives_right_now(self):
        """端口转满一圈说没有：头一回来的、早就该重生了的，马上去下一处。刚到点的才多等一分钟，也许晚几秒才出来（12-23 实机，一处白站二十七秒）。"""
        for ago, longest in ((None, 15.), (300., 15.), (5., 90.)):
            with self.subTest(ago=ago):
                plan = make_plan(n=2)
                world = World(plan, unsure=0., blink=0.)
                loop = start(plan, world)
                drive(loop, world, until=lambda: loop.phase == "watch")
                look, first, began = world.look, loop.spot.key, world.t
                if ago is not None:
                    loop.run["due"][first] = world.now() - ago
                world.look = lambda: replace(look(), targets=0)
                drive(loop, world, until=lambda: loop.spot.key != first)
                self.assertLess(world.t - began, longest)
                self.assertGreater(world.t - began, 0. if longest < 60. else 50.)

    def test_moves_on_the_moment_a_spot_is_empty(self):
        """第一档一下一只，一处几秒就清完：确认空了就走，手上不留按着的键。"""
        plan = make_plan(n=2)
        world = World(plan, kill_s=.2, unsure=0., blink=0.)
        loop = start(plan, world)
        drive(loop, world, until=lambda: world.killed == 3)
        emptied = world.t
        drive(loop, world, until=lambda: loop.phase == "travel")
        self.assertLess(world.t - emptied, 1.)
        self.assertEqual("cease", world.log[-1])

    def test_something_still_chasing_is_shaken_off_first(self):
        """要打的打完了，还有别的在追（巡逻的精英怪）：这一处照样算清完，先跑开再去下一处。"""
        plan = make_plan(n=2)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        strike = world.strike
        world.strike = lambda: (strike(), setattr(world, "fighting", True))
        drive(loop, world, until=lambda: loop.meter.visits == 1)
        self.assertEqual(("leave", 3), (loop.phase, loop.meter.kills))
        drive(loop, world, until=lambda: loop.phase == "travel")
        jobs = [x[0] for x in world.log if isinstance(x, tuple)]
        self.assertEqual("retreat", jobs[-1])
        self.assertEqual(1, loop.run["index"])
        self.assertFalse(any("跳过" in text for text in world.told))

    def test_early_respawn_is_not_waited_out(self):
        """重生规则没核实：人在那里看到已经出来了，就不再等满。"""
        plan = make_plan(n=1)
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "rest")
        world.empty_at.clear()
        world.groups[plan.spots[0].key] = world._spawn(plan.spots[0], 0.)
        began, strikes = world.t, len(world.strikes)
        drive(loop, world, until=lambda: len(world.strikes) > strikes)
        self.assertLess(world.t - began, 30.)

    def test_attacked_while_waiting_does_not_stand_there(self):
        """等重生的时候挨打了，镜头里却看不到是谁：不站着等满，去看一眼。不是要打的，再甩开它回来等。"""
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "rest")
        world.fighting = True
        loop.step()
        self.assertEqual("watch", loop.phase)

    def test_continue_after_a_pause_in_a_fight_gets_away_first(self):
        """打到一半暂停又继续：敌人还围着，大地图打不开。先脱战，再去读档位。"""
        plan = make_plan(n=2)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        drive(loop, world, until=lambda: world.fighting)
        loop.pause()
        drive(loop, world, until=lambda: loop.phase == "paused")
        loop.resume()
        drive(loop, world, until=lambda: loop.meter.visits >= 1)
        self.assertEqual((0, 1), (world.busy, world.tier))
        jobs = [x[0] for x in world.log if isinstance(x, tuple)]
        self.assertEqual("retreat", jobs[len(jobs) - 1 - jobs[::-1].index("read_tier") - 1])

    def test_an_account_without_tiers_never_opens_the_map(self):
        """新号还没有「大世界等级」：不读也不调，照样刷；出了特殊奇波也不提调高，停手叫人。"""
        plan = make_plan(n=2)
        world = World(plan)
        loop = start(plan, world, dict(tiers=False))
        drive(loop, world, until=lambda: loop.meter.visits == 3)
        world.extra.append((*loop.spot.where, "闪光"))
        drive(loop, world)
        self.assertEqual((["yours"], "done", []), (world.asked, loop.phase, world.violations))
        self.assertFalse([x for x in world.log if x[0] in ("read_tier", "set_tier")])

    def test_a_later_look_that_misses_the_list_keeps_the_low_tier(self):
        """暂停、掉线以后要重新读档位，那一眼可能看不出能选哪几档：照上次看到的算，不能把刷的档位调回高的。"""
        plan = make_plan(n=2)
        world = World(plan, unsure=0., blink=0.)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.meter.visits == 1)
        world.options = None
        loop.pause()
        drive(loop, world, until=lambda: loop.phase == "paused")
        loop.resume()
        drive(loop, world, until=lambda: loop.meter.visits == 3)
        self.assertEqual((1, 1), (world.tier, loop.low))
        self.assertNotIn(("set_tier", 5), world.log)
        self.assertEqual(2, world.log.count(("read_tier",)), "能选哪几档上次看清过，不用为这个再读一遍")

    def test_time_limit(self):
        plan = make_plan(n=2)
        world = World(plan)
        loop = start(plan, world, dict(hours=.5))
        drive(loop, world)
        self.assertEqual(world.tier, 5)
        self.assertIn("时长", world.told[-1])
        self.assertLess(loop.meter.seconds, .5 * 3600 + 700)

    def test_after_four_oclock_it_asks_about_sweeping(self):
        plan = make_plan(n=2)
        world = World(plan)
        world.t = datetime(2030, 1, 2, 3, 40, tzinfo=BEIJING).timestamp()
        loop = start(plan, world, dict(hours=9.))
        drive(loop, world, until=lambda: loop.meter.visits == 1)
        self.assertEqual(1, len(loop.run["bare"]))
        drive(loop, world, until=lambda: "newday" in world.asked or world.t > NOON + 86400)
        self.assertIn("newday", world.asked)
        self.assertEqual([], loop.run["bare"], "昨天看过没有的不算数了，今天这一批还没看过")
        visits, asked_at = loop.meter.visits, world.t
        drive(loop, world, until=lambda: loop.meter.visits > visits)
        self.assertLess(world.t - asked_at, 100.)                           # 4 点整图刷新了，不用等满之前的重生时间
        self.assertEqual(world.asked.count("newday"), 1)


class SpecialTests(unittest.TestCase):
    def test_every_signal_and_every_kind_stops_the_attack(self):
        plan = make_plan(n=1)
        for channel in ("minimap", "guide", "head"):
            for kind in (*KINDS, SOME):
                with self.subTest(f"{channel} {kind}"):
                    world = World(plan)
                    loop = start(plan, world)
                    drive(loop, world, until=lambda: len(world.strikes) >= 3)
                    clean, before = world.look, len(world.strikes)
                    world.look = lambda: Look(world.t, **{channel: kind}, targets=2, fighting=True)
                    drive(loop, world, until=lambda: loop.phase not in ("fight", "leave"))
                    self.assertEqual(len(world.strikes), before)
                    self.assertIn("cease", world.log)
                    world.look = clean

    def test_first_time_the_user_watches_the_switch(self):
        plan = make_plan(n=2)
        world = World(plan)
        world.put(1)
        loop = start(plan, world, dict(on_special="capture"))
        drive(loop, world)
        self.assertEqual(world.asked, ["switch", "there", "yours"])     # 问过才切；第一次只提醒，不替用户投卡
        self.assertEqual(world.rounds, [])
        self.assertEqual(world.violations, [])
        self.assertEqual(loop.ledger["raise"], "kept")
        jobs = [x for x in world.log if isinstance(x, tuple) and x[0] in ("set_tier", "go")]
        up = jobs.index(("set_tier", 5))
        self.assertIn(jobs[up + 1][0], ("go",))                          # 切完先回到原地，再确认
        self.assertEqual(world.tier, 5)

    def test_user_may_switch_by_hand_or_not_at_all(self):
        for choice, asked in (("我自己切好了", ["switch", "there", "yours"]), ("不切，就在这一档处理", ["switch", "yours"])):
            with self.subTest(choice):
                plan = make_plan(n=2)
                world = World(plan, answers={"switch": choice})
                world.put(1)
                loop = start(plan, world)
                if "自己" in choice:
                    drive(loop, world, until=lambda: "switch" in world.asked)
                    world.tier = 6                                         # 用户自己切到了更高一档
                drive(loop, world)
                self.assertEqual(world.asked, asked)
                self.assertEqual(world.tier, 5)                            # 收尾还是回到开刷之前的那一档

    def test_popup_right_after_the_user_switched_by_hand(self):
        """用户刚说切好了就弹出一个窗口：关掉以后先读档位，不能当成没切、自己又去切。"""
        plan = make_plan(n=2)
        world = World(plan, answers={"switch": "我自己切好了"})
        world.put(1)
        loop = start(plan, world, dict(high=5))
        drive(loop, world, until=lambda: loop.phase == "read" and world.asked)
        world.tier, world.scene = 6, "popup"
        drive(loop, world, until=lambda: world.asked[-1] == "there")
        self.assertEqual(world.tier, 6)
        self.assertNotIn(("set_tier", 5), world.log)

    def test_says_switched_but_it_was_not(self):
        plan = make_plan(n=2)
        world = World(plan, answers={"switch": iter(("我自己切好了", "不切，就在这一档处理")).__next__})
        world.put(1)
        drive(start(plan, world), world)
        self.assertEqual(world.asked, ["switch", "switch", "yours"])       # 看到档位没变，再问一次，不自作主张去切
        self.assertEqual(world.tier, 5)
        world = World(plan, answers={"switch": "我自己切好了"})             # 问两次都说切好了、其实都没切：不没完没了地问
        world.put(1)
        drive(start(plan, world), world)
        self.assertEqual((world.asked, world.tier), (["switch", "switch", "yours"], 5))

    def test_vanished_after_raising_is_remembered_forever(self):
        plan = make_plan(n=3)
        world = World(plan, keeps=False)
        world.put(1)
        loop = start(plan, world, dict(after="continue", hours=20.))
        drive(loop, world, until=lambda: "vanished" in world.asked)
        self.assertEqual(world.saved["ledger"]["raise"], "vanished")
        self.assertTrue(any("不见了" in t for t in world.told))
        strikes = len(world.strikes)
        drive(loop, world, until=lambda: len(world.strikes) > strikes + 10)
        self.assertEqual(world.tier, 1)
        world.put(2, "星彩")
        before = world.log.count(("set_tier", 5))
        drive(loop, world, until=lambda: world.asked[-1] == "yours")
        self.assertEqual(world.log.count(("set_tier", 5)), before)         # 以后不再先调高
        self.assertEqual(world.asked.count("switch"), 1)
        # 换一次运行也记得
        again = World(plan, keeps=False)
        again.put(1)
        drive(start(plan, again, saved=dict(schema=1, ledger=world.saved["ledger"], run=None)), again)
        jobs = [x for x in again.log if isinstance(x, tuple) and x[0] in ("go", "set_tier")]
        self.assertEqual((again.asked, again.tier), (["off", "yours"], 5))      # 上一趟停在「交给你」那一问，没下落的先问一句
        self.assertEqual(jobs[-1], ("set_tier", 5), "只有最后收尾才调回去")
        self.assertEqual(jobs.count(("set_tier", 5)), 1)

    def test_vanished_question_can_stop(self):
        plan = make_plan(n=3)
        world = World(plan, keeps=False, answers={"vanished": "先停下"})
        world.put(1)
        drive(start(plan, world, dict(after="continue")), world)
        self.assertEqual((world.tier, world.asked[-1]), (5, "vanished"))
        world = World(plan, keeps=False)                                    # 设置是抓完就停，但用户亲口说接着刷
        world.put(1)
        loop = start(plan, world)
        drive(loop, world, until=lambda: world.asked[-1:] == ["vanished"] and loop.phase == "fight")
        self.assertEqual(world.tier, 1)

    def kept(self, plan, world, **rules):
        ledger = {"raise": "kept", "restore": {}}
        return start(plan, world, dict(on_special="capture", **rules), saved=dict(schema=1, ledger=ledger, run=None))

    def test_auto_capture_after_the_first_time(self):
        plan = make_plan(n=2)
        world = World(plan, catch=1.)
        world.put(1, "闪光星彩")
        loop = self.kept(plan, world)
        drive(loop, world)
        self.assertEqual(world.asked, [])
        self.assertEqual(world.rounds, [("闪光星彩", plan.spots[1].where)])
        self.assertEqual((world.tier, world.violations), (5, []))
        self.assertIn(("set_tier", 1), world.log)
        self.assertTrue(any("抓到" in t for t in world.told))

    def test_two_specials_in_one_group(self):
        plan = make_plan(n=2)
        world = World(plan, catch=1.)
        world.put(1)
        world.put(1, "异色", shown=1.)
        drive(self.kept(plan, world), world)
        self.assertEqual((len(world.rounds), world.specials(), world.violations), (2, [], []))

    def test_continue_goes_back_to_the_low_tier(self):
        plan = make_plan(n=2)
        world = World(plan, catch=1.)
        world.put(1)
        loop = self.kept(plan, world, after="continue", hours=20.)
        drive(loop, world, until=lambda: world.rounds and loop.meter.visits >= 4)
        self.assertEqual(world.tier, 1)
        loop.stop()
        drive(loop, world)
        self.assertEqual(world.tier, 5)

    def test_gone_before_the_switch_does_not_blame_the_tier(self):
        """脱战的工夫它自己跑了：调档以前要再看一眼，不能切完找不到就怪到调档头上。"""
        plan = make_plan(n=2)
        for verdict in ("kept", "unknown"):
            with self.subTest(verdict):
                world = World(plan)
                world.put(1)
                loop = start(plan, world, saved=dict(schema=1, run=None, ledger={"raise": verdict, "restore": {}}))
                drive(loop, world, until=lambda: loop.phase == "leave")
                for _, m in world.specials():
                    m["alive"] = False
                visits = loop.meter.visits
                drive(loop, world, until=lambda: loop.meter.visits > visits)
                self.assertEqual((loop.ledger["raise"], world.asked), (verdict, []))
                self.assertTrue(any("不在了" in t for t in world.told))

    def test_false_alarm_does_not_end_the_night(self):
        """设置是处理完一只就停。看花了眼、或者它自己跑了，什么都没处理，接着刷。"""
        plan = make_plan(n=2)
        world = World(plan)
        world.put(1)
        loop = start(plan, world, dict(after="stop"))
        drive(loop, world, until=lambda: loop.phase == "leave")
        for _, m in world.specials():
            m["alive"] = False
        drive(loop, world, until=lambda: loop.meter.visits >= 4)
        self.assertEqual(world.tier, 1)
        world.put(loop.run["index"])                                       # 这回是真的：照设置停下
        drive(loop, world)
        self.assertEqual((world.asked[-1], world.tier, loop.phase), ("yours", 5, "done"))
        self.assertIn("特殊奇波处理完了", world.told[-1])

    def test_one_that_shows_up_before_the_tier_goes_down(self):
        """正读着档位、还没调低，身边冒出来一只：先管它。这时候调档，它会不会没了没人知道。"""
        plan = make_plan(n=2)
        for phase in ("read", "marks", "lower"):
            with self.subTest(phase):
                world = World(plan, unsure=0., blink=0., answers={"switch": None, "yours": None})
                loop = start(plan, world)
                drive(loop, world, until=lambda: loop.phase == phase)
                world.extra.append((world.here[0], world.here[1] + 20., "闪光"))
                drive(loop, world, until=lambda: loop.question is not None)
                self.assertEqual((5, "yours"), (world.tier, loop.question.key))
                self.assertFalse([x for x in world.log if x == ("set_tier", 1) and phase != "lower"])

    def test_seen_but_nobody_can_say_where(self):
        """明明看见了，可一直说不出它在哪（定位没跟上）：交给用户，不能停下、放过、再停下，一遍遍地喊。"""
        plan = make_plan(n=2)
        world = World(plan, unsure=0., blink=0., arrows=True, answers={"yours": None})
        loop, look = start(plan, world), world.look
        drive(loop, world, until=lambda: loop.phase == "travel")
        world.look = lambda: replace(look(), minimap=SOME, place=None)
        drive(loop, world, until=lambda: loop.question is not None or len(world.told) > 20)
        self.assertEqual("yours", loop.question and loop.question.key)
        self.assertEqual(1, sum("已经停手" in text for text in world.told))

    def test_another_one_somewhere_else_is_asked_about_before_going_low_again(self):
        """办完一只要调低接着刷，别处还有一只没抓：和刚开始一样先问一句。"""
        plan = make_plan(n=2)
        world = World(plan, catch=1., arrows=True)
        world.put(1)
        loop = start(plan, world, dict(on_special="capture", after="continue", hours=20.),
                     saved=dict(schema=1, run=None, ledger={"raise": "kept", "restore": {}}))
        drive(loop, world, until=lambda: loop.run["special"] and loop.run["special"]["raised"])
        world.extra.append((0., 900., "异色"))
        drive(loop, world, until=lambda: world.asked or loop.meter.visits > 4)
        self.assertEqual(["leftover"], world.asked)
        self.assertEqual(5, world.tier, "问完才调低")

    def test_place_is_put_right_once_it_is_seen_better(self):
        """刚发现时常常还说不出它在哪，先当在这一处；跑开的路上看清了，就回到它真正的位置。"""
        plan = make_plan(n=2)
        world = World(plan, unsure=0., blink=0.)
        world.put(0)
        loop, look = start(plan, world), world.look
        world.look = lambda: replace(look(), place=(30., 5.) if loop.phase == "leave" else None)
        drive(loop, world, until=lambda: loop.phase == "return")
        self.assertEqual([30., 5.], loop.run["special"]["place"])

    def test_arrow_on_the_rim_is_somewhere_else(self):
        """小地图圆边上的箭头指着别处的一只：停手、去找到它、看清它在，再谈调档；早就有的箭头不算新的。"""
        plan = make_plan(n=3)
        world = World(plan, arrows=True)
        world.extra.append((0., 900., "异色"))
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.meter.visits == 3)
        self.assertEqual(world.asked, ["leftover"])                        # 开局就有的，调档以前问一句，之后不再打断
        world.extra.append((0., -700., "闪光"))
        strikes = len(world.strikes)
        drive(loop, world)
        self.assertEqual(len(world.strikes), strikes)
        jobs = [x for x in world.log if isinstance(x, tuple)]
        find = max(i for i, x in enumerate(jobs) if x == ("locate",))
        self.assertLess(find, jobs.index(("set_tier", 5)))
        self.assertIn(("go", (0., -700.), ""), jobs[find:])
        self.assertIn("go", [x[0] for x in jobs[find:jobs.index(("set_tier", 5))]])

    def test_special_left_alone_by_the_user(self):
        plan = make_plan(n=3)
        world = World(plan, answers={"yours": "先不管它", "switch": "不切，就在这一档处理"})
        world.put(1)
        loop = start(plan, world, dict(after="continue", hours=20.))
        drive(loop, world, until=lambda: loop.meter.visits >= 7)
        self.assertEqual(world.asked.count("yours"), 1)                    # 不会反复提醒同一只
        self.assertEqual(world.violations, [])                             # 它那一处以后不再开打
        self.assertFalse(any(at == plan.spots[1].key for _, at in world.strikes[-30:]))
        self.assertEqual(len(world.specials()), 1)


    def test_one_that_turns_special_is_not_counted_as_killed(self):
        plan = make_plan(n=1)
        world = World(plan, unsure=0., blink=0., answers={"switch": "不切，就在这一档处理"})
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.meter.kills == 1)
        next(m for m in world.groups[plan.spots[0].key] if m["alive"]).update(kind="异色", shown=world.t)
        drive(loop, world)
        self.assertEqual((loop.meter.kills, world.killed, world.violations), (1, 1, []))


class InterruptTests(unittest.TestCase):
    def fighting(self, **more):
        plan = make_plan(**more)
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: len(world.strikes) >= 3)
        return plan, world, loop

    def test_knocked_out_once_goes_back_twice_stops(self):
        _, world, loop = self.fighting()
        world.scene = "down"
        drive(loop, world, until=lambda: loop.meter.visits >= 1)
        self.assertEqual(world.log.count(("revive",)), 1)
        drive(loop, world, until=lambda: loop.phase == "fight")
        world.scene = "down"
        drive(loop, world, until=lambda: loop.phase == "fight" and world.scene == "world")
        world.scene = "down"
        drive(loop, world)
        self.assertIn("连续倒下", world.told[-1])
        self.assertEqual(world.tier, 5)

    def test_lost_connection(self):
        _, world, loop = self.fighting()
        world.scene = "lost"
        strikes = len(world.strikes)
        drive(loop, world, until=lambda: loop.meter.visits >= 2)
        self.assertGreater(len(world.strikes), strikes)
        self.assertGreaterEqual(world.log.count(("read_tier",)), 2)        # 重新进来先看清档位
        world.scene = "lost"
        world.refuse.add("reconnect")
        drive(loop, world)
        self.assertEqual(world.tier, 1)
        self.assertEqual(world.saved["run"]["meter"]["visits"], loop.meter.visits)   # 进度留着，回来接着刷
        self.assertTrue(settled(world), world.told[-1])
        self.assertEqual(world.saved["ledger"]["restore"]["xysg"]["original"], 5)
        # 下次开始还记得原来是第 5 档
        world.scene, world.refuse = "world", set()
        world.put(1)
        drive(start(loop.plan, world, saved=world.saved), world)
        self.assertEqual(world.tier, 5)

    def test_popup(self):
        _, world, loop = self.fighting()
        world.scene = "popup"
        strikes = len(world.strikes)
        drive(loop, world, until=lambda: len(world.strikes) > strikes)
        world.scene = "popup"
        world.refuse.add("dismiss")
        drive(loop, world, until=lambda: loop.phase == "paused")
        self.assertIn("窗口", world.told[-1])

    def test_unknown_screen_goes_home(self):
        _, world, loop = self.fighting()
        world.scene = "other"
        strikes = len(world.strikes)
        drive(loop, world, until=lambda: len(world.strikes) > strikes)
        self.assertIn(("home",), world.log)

    def test_user_takes_over(self):
        _, world, loop = self.fighting()
        world.scene = "user"
        drive(loop, world, until=lambda: loop.phase == "paused")
        self.assertEqual(world.log[-1], "release")
        jobs, strikes = len(world.log), len(world.strikes)
        for _ in range(50):
            world.advance(loop.step())
        self.assertEqual((len(world.log), len(world.strikes)), (jobs, strikes))    # 用户在玩，什么都不发
        world.scene, world.tier = "world", 3                                       # 用户自己改成了第 3 档
        loop.resume()
        drive(loop, world, until=lambda: len(world.strikes) > strikes)
        self.assertEqual(world.tier, 1)
        loop.stop()
        drive(loop, world)
        self.assertEqual(world.tier, 3)                                            # 收尾按用户后来改的那一档

    def test_a_fight_that_cannot_go_on_says_why(self):
        """走不过去、等级太高：端口说得出缘故，就不用干等五秒再说看不清。"""
        _, world, loop = self.fighting(n=4)
        clean, strikes, began = world.look, len(world.strikes), world.t
        world.look = lambda: Look(world.t, targets=None, fighting=True, why="走不过去")
        drive(loop, world, until=lambda: loop.phase != "fight")
        self.assertLess(world.t - began, 2.)
        world.look = clean
        drive(loop, world, until=lambda: any("先跳过" in text for text in world.told))
        self.assertIn("走不过去", world.told[-1])
        self.assertEqual(len(world.strikes), strikes)

    def test_a_spot_that_cannot_be_fought_is_passed_over_at_once(self):
        plan = make_plan(n=4)
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.phase == "watch")
        clean, began = world.look, world.t
        world.look = lambda: Look(world.t, targets=None, why="离群落太远了")
        drive(loop, world, until=lambda: loop.phase == "travel")
        self.assertLess(world.t - began, 2.)
        self.assertIn("离群落太远了", world.told[-1])
        world.look = clean
        self.assertEqual(world.strikes, [])

    def test_given_up_on_while_being_hit_runs_away_first(self):
        """刚落地就挨打、又一直看不清：先跑开再去下一处。还在打的时候上不了坐骑，也开不了大地图。"""
        plan = make_plan(n=4)
        for look in (dict(targets=None, why="离群落太远了"), dict(minimap=UNSURE, targets=None)):
            with self.subTest(look):
                world = World(plan)
                loop = start(plan, world)
                drive(loop, world, until=lambda: loop.phase == "watch")
                clean, world.look = world.look, lambda look=look: Look(world.t, fighting=True, **look)
                drive(loop, world, until=lambda: loop.phase == "leave")
                self.assertTrue(loop.step() and world.job and world.job[0] == "retreat")
                world.look = clean

    def test_the_reason_for_stopping_reaches_the_user(self):
        _, world, loop = self.fighting()
        clean = world.look
        world.look = lambda: Look(world.t, UNSURE, UNSURE, UNSURE, None, scene="user", why="游戏不在最前面了，已经停手。")
        drive(loop, world, until=lambda: loop.phase == "paused")
        self.assertIn("不在最前面", world.told[-1])
        self.assertIn("点继续", world.told[-1])
        world.look, strikes = clean, len(world.strikes)
        loop.resume()
        drive(loop, world, until=lambda: len(world.strikes) > strikes)

    def test_hands_gone_for_good_ends_right_there(self):
        """任务被停了、风险勾取消了：再也发不了按键，不能去收尾，只能把档位说清楚。"""
        for phase in ("fight", "travel", "read"):
            with self.subTest(phase):
                plan = make_plan()
                world = World(plan)
                loop = start(plan, world)
                drive(loop, world, until=lambda: loop.phase == phase)
                jobs = [x for x in world.log if isinstance(x, tuple)]
                loop.let_go("风险勾取消了")
                loop.let_go("后来的不算")
                drive(loop, world)
                self.assertEqual(jobs, [x for x in world.log if isinstance(x, tuple)], "什么都不再做")
                self.assertIn("风险勾取消了", world.told[-1])
                self.assertEqual(world.log[-1], "release")
                self.assertTrue(world.tier == 5 or "没调回" in world.told[-1])
                self.assertEqual(world.saved["run"]["plan"], plan.signature, "不是用户要停的，进度留着")

    def test_a_long_flight_done_in_one_go_counts_in_full(self):
        """端口飞一趟好几分钟才回来：这段时间也是在刷，不能按一拍最多一分钟算；电脑睡过去的那种照旧不算。"""
        _, world, loop = self.fighting(n=2)
        drive(loop, world, until=lambda: loop.phase == "travel")
        real, before = world.poll, loop.meter.seconds
        def slow():
            world.t += 200.
            world.poll = real
            return Result(True)
        world.poll = slow
        drive(loop, world, until=lambda: loop.phase != "travel")
        self.assertAlmostEqual(loop.meter.seconds - before, 200., delta=5.)
        before = loop.meter.seconds
        world.t += 7200.
        loop.step()
        self.assertLessEqual(loop.meter.seconds - before, 61.)

    def test_what_went_wrong_is_passed_on(self):
        _, world, loop = self.fighting()
        real = world.poll
        world.scene, world.poll = "popup", lambda: Result(False, note="游戏里弹出了一个提示框，请自己点一下。")
        drive(loop, world, until=lambda: loop.phase == "paused")
        self.assertIn("请自己点一下", world.told[-1])
        world.poll = real

    def test_pause_button(self):
        _, world, loop = self.fighting()
        loop.pause()
        strikes = len(world.strikes)
        drive(loop, world, until=lambda: loop.phase == "paused")
        self.assertEqual(len(world.strikes), strikes)
        before = loop.meter.seconds
        world.advance(3600.)
        loop.resume()
        drive(loop, world, until=lambda: len(world.strikes) > strikes)
        self.assertLess(loop.meter.seconds - before, 30.)                  # 停着的时间不算在刷

    def test_cooling_is_waited_out(self):
        plan = make_plan(n=2)
        world = World(plan)
        world.cooldown = 300.
        world.put(1)
        loop = start(plan, world)
        drive(loop, world)
        self.assertEqual((world.tier, world.asked), (5, ["switch", "there", "yours"]))
        self.assertTrue(any("冷却" in t for t in world.told))

    def test_locked_high_tier_is_not_forced(self):
        plan = make_plan(n=2)
        for options in ((1, 2, 3), None):                                          # 看得出没解锁；看不出，点了才知道
            with self.subTest(options):
                world = World(plan, options=options)
                world.tier, world.locked = 2, {6}
                world.put(1)
                drive(start(plan, world, dict(high=6, low=1)), world)
                self.assertEqual((world.tier, world.violations, world.asked[-1]), (2, [], "yours"))

    def test_failed_restore_is_said_out_loud(self):
        _, world, loop = self.fighting()
        world.refuse.add("set_tier")
        loop.stop()
        drive(loop, world)
        self.assertEqual(world.tier, 1)
        self.assertIn("没调回", world.told[-1])
        self.assertIn(TIERS[4], world.told[-1])
        self.assertIn(TIERS[0], world.told[-1])
        self.assertEqual(world.saved["ledger"]["restore"]["xysg"]["original"], 5)
        self.assertEqual(world.log[-1], "release")

    def test_second_stop_lets_go_at_once(self):
        _, world, loop = self.fighting()
        loop.stop()
        world.advance(loop.step())
        loop.stop()
        self.assertIsNotNone(loop.step())
        self.assertIsNone(loop.step())
        self.assertEqual(world.log[-1], "release")
        self.assertIn("没调回", world.told[-1])

    def test_any_step_failing_for_good_still_ends_cleanly(self):
        """每一件事分别从头就做不成、做到一半开始做不成、一直没有回音：都要走得到结束，档位有交代，信号出来后不打。"""
        plan = make_plan(n=3)
        scenes = {"revive": "down", "reconnect": "lost", "dismiss": "popup", "home": "other"}
        for name in JOBS:
            for verdict in ("unknown", "kept"):
                for when in ("一开始", "打起来以后", "没有回音"):
                    with self.subTest(name=name, verdict=verdict, when=when):
                        world = World(plan, arrows=True, catch=0.)
                        world.put(1, shown=60.)
                        ledger = {"raise": verdict, "restore": {}}
                        loop = start(plan, world, dict(on_special="capture"), saved=dict(schema=1, ledger=ledger, run=None))
                        if when == "一开始":
                            world.refuse.add(name)
                        drive(loop, world, until=lambda: loop.phase == "fight")
                        world.refuse.add(name) if when != "没有回音" else setattr(world, "silent", {name})
                        world.scene = scenes.get(name, "world")
                        while loop.phase != "done":
                            drive(loop, world, until=lambda: loop.phase == "paused")
                            if loop.phase == "paused":                         # 停下来等人：人来处理好，点继续
                                world.scene = "world"
                                loop.resume()
                                world.advance(loop.step())
                        self.assertEqual((loop.phase, world.violations), ("done", []))
                        self.assertTrue(settled(world), world.told[-1:])
                        self.assertEqual(world.log[-1], "release")

    def test_port_errors_still_end_with_the_tier_accounted_for(self):
        """端口的哪一项抛异常都一样：不再打、松键、档位能调回就调回，调不回就说清楚。"""
        for name, times, restored in (("look", 1, True), ("look", 99, False), ("strike", 1, True), ("poll", 99, False),
                                      ("start", 2, True), ("cease", 99, True), ("ask", 99, True), ("notify", 99, True)):
            with self.subTest(name=name, times=times):
                _, world, loop = self.fighting()
                real, left = getattr(world, name), [times]

                def broken(*args, **kwargs):
                    if left[0] > 0:
                        left[0] -= 1
                        raise RuntimeError("端口坏了")
                    return real(*args, **kwargs)
                setattr(world, name, broken)
                if name not in ("look", "strike"):                         # 其余几项要到收尾才用得上
                    loop.stop()
                for _ in range(9):
                    loop.step()
                strikes = len(world.strikes)
                drive(loop, world, errors=9)
                self.assertEqual((loop.phase, len(world.strikes)), ("done", strikes))
                self.assertEqual(world.log[-1], "release")
                self.assertEqual(world.tier, 5 if restored else 1)
                if not restored:
                    self.assertEqual(world.saved["ledger"]["restore"]["xysg"]["original"], 5)
                    self.assertIn("没调回", loop.message)

    def test_unwritable_checkpoint(self):
        def full(doc):
            raise OSError("磁盘满了")
        plan = make_plan(n=2)
        world = World(plan)
        world.save = full
        drive(start(plan, world), world)
        self.assertEqual((world.tier, world.strikes), (5, []))             # 记不下原来是哪档，就不敢动档位
        _, world, loop = self.fighting()
        world.save = full
        loop.stop()
        drive(loop, world)
        self.assertEqual(world.tier, 5)                                    # 已经调低了的，存不进去也要调回来
        world = World(plan)
        world.put(1)
        ledger = {"raise": "vanished", "restore": {}}
        loop = start(plan, world, dict(on_special="capture"), saved=dict(schema=1, ledger=ledger, run=None))
        drive(loop, world, until=lambda: loop.phase == "confirm")
        world.save = full
        drive(loop, world)
        self.assertEqual((world.rounds, world.asked), ([], ["yours"]))      # 记不了账就不投卡

    def test_stop_while_a_special_waits_asks_first(self):
        plan = make_plan(n=2)
        for choice, tier in (("先不调，我自己处理", 1), ("调回去", 5)):
            with self.subTest(choice):
                world = World(plan, answers={"switch": None, "keep": choice})
                world.put(1)
                loop = start(plan, world)
                drive(loop, world, until=lambda: "switch" in world.asked)
                loop.stop()
                drive(loop, world)
                self.assertEqual((world.asked[-1], world.tier), ("keep", tier))
                self.assertTrue(settled(world))


LINES = hp.Line("甲", ("900001",)), hp.Line("乙", ("900002",))


@lru_cache(None)
def shared_plan(lines=LINES, homes=((("900001", 3),), (("900001", 3),), (("900001", 2), ("900002", 1)), (("900002", 2),))):
    """甲住头两处，第三处甲两只、乙一只住在一起，第四处只有乙。"""
    rates = hp.Rates({"900001": .01, "900002": .02}, {"900001": .05, "900002": .1}, "测试")
    spots = [hp.Spot(f"xysg:{i}", "xysg", f"演示群{i}", 60. * i, 0., members, 600.) for i, members in enumerate(homes)]
    return hp.build(spots, hp.Want(("900001", "900002"), lines=lines), rates, region="xysg", can_fight=lambda code: True, swept=True, pace=PACE, most=4)


class LinesTests(unittest.TestCase):
    """一张单子上好几系：先说总的，再一系一系地说。"""

    def begin(self, plan=None, rules=None, **more):
        self.plan = plan or shared_plan()
        self.world = World(self.plan, **{"unsure": 0., "blink": 0., **more})
        self.loop = start(self.plan, self.world, {"hours": 20., **(rules or {})})
        return self.loop

    def until(self, done):
        drive(self.loop, self.world, until=done)

    def test_every_line_has_its_own_account(self):
        loop = self.begin()
        self.until(lambda: loop.meter.visits == 8 and loop.phase == "travel")        # 两圈
        one, two = loop.lines()
        self.assertEqual(("甲", 3, 16, True, 0), one[:5])
        self.assertEqual(("乙", 2, 6, True, 0), two[:5])
        self.assertEqual((22, 22), (loop.meter.kills, self.world.killed))
        for name in ("kills", "seen", "due"):
            self.assertAlmostEqual(getattr(loop.meter, name), sum(getattr(part, name) for part in loop.parts), msg=name)
        self.assertEqual([6, 4], [part.visits for part in loop.parts], "住在一起的那一处，两边都算去过")
        self.assertEqual([.08, .06], [round(part.due, 9) for part in loop.parts], "今天扫过图，头一圈不算；第二圈甲 8 只、乙 3 只，各照各的概率")
        self.assertAlmostEqual(loop.forecast.kills_per_hour, one.per_hour + two.per_hour)
        self.assertAlmostEqual(loop.forecast.per_hour, 3600 / one.mean_s + 3600 / two.mean_s)

    def test_first_the_whole_then_line_by_line(self):
        loop = self.begin()
        self.until(lambda: loop.meter.visits == 8 and loop.phase == "travel")
        begun, fresh = next(text for text in self.world.told if text.startswith("开始打。")), start(self.plan, self.world)
        self.assertRegex(fresh.status(), "甲打了 0 只、出了 0 只.+；乙打了 0 只、出了 0 只", "一只都没打的，不说「约」")
        self.assertRegex(begun, r"出一只，九成把握要 [^。]+。分开看：甲 3 处，每小时约打 [\d.]+ 只、约 .+?出一只；乙 2 处，每小时约打 [\d.]+ 只、约 .+?出一只")
        each = r"。分开看：甲打了约 16 只、出了 0 只，每小时约打 [\d.]+ 只、约 .+?出一只；乙打了约 6 只、出了 0 只，每小时约打 [\d.]+ 只、约 .+?出一只"
        self.assertRegex(loop.status(), "已经打了 22 只.+" + each + "$")
        loop.stop()
        self.until(lambda: False)
        self.assertRegex(self.world.told[-1], "^你按了停止。这次用了 .+，打了 22 只，抓到 0 只特殊奇波" + each + "。$")

    def test_nothing_shared_nothing_estimated(self):
        loop = self.begin(shared_plan(homes=((("900001", 3),), (("900002", 2),))))
        self.until(lambda: loop.meter.visits == 2 and loop.phase == "travel")
        self.assertEqual([("甲", 1, 3, False, 0), ("乙", 1, 2, False, 0)], [row[:5] for row in loop.lines()])
        self.assertIn("甲打了 3 只、出了 0 只", loop.status())

    def test_one_line_is_said_once(self):
        """只有一系的，总的就是它的，话和以前一样。"""
        family = hp.Line("甲", ("900001", "900002"), True)
        for lines, rows in (((family,), [("甲一系", 4, 11, False, 0)]), ((), [])):
            loop = self.begin(shared_plan(lines))
            self.until(lambda: loop.meter.visits == 4 and loop.phase == "travel")
            self.assertEqual(rows, [row[:5] for row in loop.lines()])
            loop.run["found"].append(None)                   # 别处箭头指着的那只，用户自己抓到了：一共出过一只，不是在它那几处出的
            self.assertEqual(([0] * len(rows), 1), ([row.found for row in loop.lines()], loop.found))
            loop.stop()
            self.until(lambda: False)
            self.assertNotIn("分开看", loop.status() + "".join(self.world.told))

    def test_a_find_belongs_to_the_line_that_lives_there(self):
        loop = self.begin(rules=dict(after="continue"), answers={"switch": "不切，就在这一档处理"})
        at = {spot.key: i for i, spot in enumerate(self.plan.spots)}
        self.world.put(at["xysg:3"])
        self.until(lambda: self.world.asked[-1:] == ["yours"])
        self.assertEqual([0, 1], [row.found for row in loop.lines()], "还没处理完就算出过了")
        self.until(lambda: loop.run["special"] is None and loop.phase == "travel")
        self.assertEqual([0, 1], [row.found for row in loop.lines()])
        self.world.put(at["xysg:2"])                         # 两系住在一起的那一处：说不准是谁的，不乱算
        self.until(lambda: self.world.asked.count("yours") == 2 and loop.run["special"] is None and loop.phase == "travel")
        self.assertEqual([0, 1], [row.found for row in loop.lines()])
        self.assertRegex(loop.status(), "乙打了.+出了 1 只.+；还有 1 只说不准是哪一系的$")
        again = start(self.plan, self.world, dict(hours=20.), saved=self.world.saved)
        self.assertEqual(self.loop.lines(), again.lines(), "断了重来，账还在")
        told, self.loop = len(self.world.told), again
        self.until(lambda: any(text.startswith("开始打。") for text in self.world.told[told:]))
        self.assertNotIn("说不准", self.world.told[-1], "开头说的是要去哪，不翻旧账")

    def test_a_find_is_measured_from_where_they_live(self):
        """落点离它们十几二十米，两群又挨得近：照落点量，会记到隔壁那一系头上。只知道在这一处、说不准具体在哪的，就算这一处的。"""
        for wild, guess in (((20., 0.), False), (None, True)):
            spots = tuple(replace(s, stands=stands, land=land) for s, stands, land in zip(
                shared_plan(homes=((("900001", 2),), (("900002", 1),))).spots, (((0., 0., 0.), (20., 0., 0.)), ((50., 0., 0.),)), ((-11., -5.), (30., -5.))))
            plan = replace(shared_plan(homes=((("900001", 2),), (("900002", 1),))), spots=spots)
            loop = self.begin(plan, dict(after="continue"))
            self.until(lambda: loop.phase == "watch" and loop.spot is plan.spots[0])
            seen = replace(self.world.look(), minimap=SOME, place=wild)
            loop._spotted(seen, seen.place or loop.spot.where)
            self.assertEqual((guess, [1, 0]), (loop.run["special"]["guess"], [row.found for row in loop.lines()]), wild)

    def test_the_exact_place_counts_however_late_it_is_known(self):
        """定位要多看几眼才标得准：刚停手、跑开的时候都还说不出它在哪，回去看它还在不在才看准。站在隔壁那一系里的，就是隔壁那一系的。"""
        plan = shared_plan(homes=((("900001", 2),), (("900002", 1),)))
        plan = replace(plan, spots=tuple(replace(s, x=40. * i) for i, s in enumerate(plan.spots)))
        loop = self.begin(plan, dict(after="continue"), answers={"switch": "不切，就在这一档处理"})
        self.until(lambda: loop.phase == "fight" and loop.spot is plan.spots[0])
        look = self.world.look
        self.world.look = lambda: look() if loop.phase == "confirm" else replace(look(), place=None)
        self.world.put(1)
        self.until(lambda: self.world.asked[-1:] == ["yours"])
        self.assertEqual([0, 1], [row.found for row in loop.lines()])
        self.assertIn(f"它在「{plan.spots[1].name}」旁边", self.world.told[-1])

    def test_a_strangers_home_beside_ours(self):
        """隔十几米住着单子上没有的，不在这一处的名单里：站在它那里的多半是它，不能说成是这一系的。"""
        loop = self.begin(replace(shared_plan(homes=((("900001", 2),), (("900002", 1),))), others=((16., 0., {"别的"}),)), dict(swept=False))
        for at, want in ((0., 0), (3., 0), (16., None), (60., 1), (500., None)):
            self.assertEqual(want, loop._whose({"place": [at, 0.]}), at)

    def test_a_round_is_a_round_even_with_a_place_skipped(self):
        """有一处回回都等不到重生：转了几圈照样数得对，断了重来也接着数。"""
        loop = self.begin()
        self.world.groups["xysg:1"], self.world.empty_at["xysg:1"] = [], float("inf")
        self.until(lambda: loop.run["rounds"] == 2)
        self.assertEqual((0, 6), (loop.run["index"], loop.meter.visits))
        self.assertEqual(2, start(self.plan, self.world, dict(hours=20.), saved=self.world.saved).run["rounds"])

    def test_somewhere_nobody_knows_is_not_beside_the_first_place(self):
        """人刚站在别处，图标就亮着，说不出它在哪：不能说成在头一处旁边，也不算在那一系头上。"""
        loop = self.begin()
        self.world.here = (2000., 2000.)
        self.world.extra.append((2010., 2000., "闪光"))
        look = self.world.look
        self.world.look = lambda: replace(look(), place=None)
        self.until(lambda: loop.run["special"])
        self.assertEqual((1, [0, 0]), (loop.found, [row.found for row in loop.lines()]))
        self.assertEqual("的位置没看出来", loop._where(loop.run["special"]))

    def test_a_find_among_strangers_is_nobodys_for_sure(self):
        """那一处还住着单子上没有的：普通的都打，它们也会重生，出来的可能是它们，哪一回都不能说成是这一系的。"""
        for swept in (False, True):
            loop = self.begin(shared_plan(homes=((("900001", 1), ("900009", 5)), (("900002", 2),))), dict(after="continue", swept=swept), answers={"switch": "不切，就在这一档处理"})
            at = next(i for i, spot in enumerate(self.plan.spots) if spot.key == "xysg:0")
            for finds in (1, 2):
                self.world.put(at)
                self.until(lambda: loop.found == finds and not loop.run["special"] and "xysg:0" in loop.run["visited"] and loop.phase == "travel")
                self.assertEqual([0, 0], [row.found for row in loop.lines()])
            self.assertIn("还有 2 只说不准是哪一系的", loop.status())

    def test_the_ones_next_door_are_not_put_on_this_lines_account(self):
        """顺手打的别种算进总数，不记到这一系头上：蝴蝶那一处只住三只，打倒五只，这一系记三只。"""
        loop = self.begin(shared_plan(homes=((("900001", 3),), (("900002", 1),))))
        self.until(lambda: loop.phase == "fight" and loop.spot.key == "xysg:0")
        loop.run["trialed"], loop._got, loop.meter.kills = 0, 0, 0
        for part in loop.parts:
            part.kills = part.seen = 0.
        loop._trial(5)
        for n in (2, 3, -1):
            loop._killed(n)
        self.assertEqual((4, 3., 3.), (loop.meter.kills, loop.parts[0].kills, loop.parts[0].seen))
        self.assertRegex(loop.status(), "已经打了 4 只.+甲打了 3 只.+；乙打了 0 只.+；另外顺手打了 1 只别的$", "总数比各系加起来多，不说清楚像是算错了")
        loop.stop()
        self.until(lambda: False)
        self.assertIn("；另外顺手打了 1 只别的。", self.world.told[-1])

    def test_rounding_is_not_called_something_else(self):
        """住在一起的，各系照平均分，取整以后加起来可能差一只：那一只不是别的种类。"""
        loop = self.begin()
        loop.meter.kills, loop.parts[0].kills, loop.parts[1].kills = 1, .5, .5
        self.assertEqual([0, 0], [row.kills for row in loop.lines()])
        self.assertNotIn("顺手", loop.status())

    def test_one_left_alone_is_not_found_again_after_a_restart(self):
        """说好先不管的那只还在旁边，软件重开了：不再为它停一次、问一次，也不多记一只。"""
        loop = self.begin(rules=dict(after="continue"), answers={"yours": "先不管它", "switch": "不切，就在这一档处理"})
        self.world.put(next(i for i, spot in enumerate(self.plan.spots) if spot.key == "xysg:3"))
        self.until(lambda: loop.run["left"])
        self.loop = loop = start(self.plan, self.world, dict(after="continue", hours=20.), saved=self.world.saved)
        self.until(lambda: loop.meter.visits >= 4)
        self.assertEqual((1, 1), (loop.found, self.world.asked.count("yours")))
        look, self.loop = self.world.look, start(self.plan, self.world, dict(after="continue", hours=20.), saved=self.world.saved)
        self.world.here, loop = self.world.places["xysg:3"], self.loop           # 头几眼说不出它在哪：又为它停下来问一遍，也还是那一只
        self.world.look = lambda: look() if loop.phase == "leave" else replace(look(), place=None)
        self.until(lambda: self.world.asked.count("yours") == 2)
        self.assertEqual((True, 1), (bool(loop.run["special"]), loop.found))
        self.until(lambda: not loop.run["special"])
        self.assertEqual((1, [0, 1]), (loop.found, [row.found for row in loop.lines()]))
        for place, total in (([180., 5.], 1), ([120., 0.], 2), (None, 2)):      # 只有还站在原地的才是它；说不出在哪的，当是新的
            loop.run["special"] = dict(place=place, seen=True, spot="")
            self.assertEqual(total, loop.found, place)

    def test_once_one_came_out_the_chance_of_it_is_not_said(self):
        """已经出过了，再说「出过一只的机会大约百分之十几」就是笑话。"""
        loop = self.begin(rules=dict(after="continue"), answers={"yours": "没抓到", "switch": "不切，就在这一档处理"})
        self.until(lambda: loop.meter.visits == 1)
        self.assertIn("到现在出过一只的机会大约", loop.status())
        self.world.put(next(i for i, spot in enumerate(self.plan.spots) if spot.key == "xysg:3"))
        self.until(lambda: loop.run["found"] and loop.phase == "travel")
        self.assertIn("到现在出过 1 只特殊奇波；从现在起平均还要", loop.status())
        self.assertNotIn("机会大约", loop.status())
        loop.stop()
        self.until(lambda: False)
        self.assertRegex(self.world.told[-1], "，打了 \\d+ 只，出了 1 只、抓到 0 只特殊奇波。分开看：")

    def test_the_account_is_given_even_after_half_a_place(self):
        """头一处才打了两只就出了特殊奇波，处理完就停：也要说打了几只、出了几只。"""
        loop = self.begin(answers={"switch": "不切，就在这一档处理"})
        self.until(lambda: loop.meter.kills == 1)
        self.world.put(loop.run["index"])
        self.until(lambda: False)
        self.assertEqual(0, loop.meter.visits)
        self.assertRegex(self.world.told[-1], "^特殊奇波处理完了。这次用了 .+，打了 \\d 只，出了 1 只、抓到 1 只特殊奇波。分开看：")

    def test_never_special_is_said_plainly(self):
        rates = hp.Rates({"900001": 0., "900002": 0.}, {}, "测试")
        spots = [replace(s, key=f"xysg:{i}") for i, s in enumerate(shared_plan(homes=((("900001", 2),), (("900002", 1),))).spots)]
        plan = hp.build(spots, hp.Want(("900001", "900002"), lines=LINES), rates, region="xysg", can_fight=lambda code: True, swept=True, pace=PACE)
        loop = self.begin(plan)
        self.until(lambda: loop.meter.visits == 2)
        self.assertNotIn("inf", loop.status() + "".join(self.world.told))
        self.assertIn("按概率表，这几处出不了特殊奇波", loop.status())
        self.assertIn("照概率表出不了特殊奇波", loop.status())

    def test_the_opening_after_a_restart_uses_one_measure(self):
        """重开以后开头那句，总的和各系的都照实测更新过：各系加起来就是总的。"""
        loop = self.begin(rules=dict(hours=99.))
        self.until(lambda: loop.meter.visits == 8 and loop.phase == "travel")
        loop.meter.seconds *= 3                             # 比预计的慢得多
        loop._save()
        told, self.loop = len(self.world.told), start(self.plan, self.world, dict(hours=99.), saved=self.world.saved)
        self.until(lambda: any(text.startswith("开始打。") for text in self.world.told[told:]))
        self.assertIn(f"开始打。{self.loop.forecast.text()}。分开看：", next(text for text in self.world.told[told:] if text.startswith("开始打。")))
        self.assertNotEqual(self.plan.forecast.text(), self.loop.forecast.text())

    def test_one_that_goes_away_with_the_tier_was_still_a_find(self):
        loop = self.begin(rules=dict(after="continue"), keeps=False)
        self.world.put(next(i for i, spot in enumerate(self.plan.spots) if spot.key == "xysg:3"))
        self.until(lambda: "vanished" in self.world.asked and loop.run["special"] is None and loop.phase == "travel")
        self.assertEqual([0, 1], [row.found for row in loop.lines()])

    def test_a_false_alarm_is_not_a_find(self):
        """回去一看没有它：多半是看错了，不算出过一只。"""
        loop = self.begin(rules=dict(after="continue"))
        self.world.put(1)
        self.until(lambda: loop.run["special"])
        for _, one in self.world.specials():
            one["alive"] = False
        self.until(lambda: loop.run["special"] is None and loop.phase == "travel")
        self.assertEqual([], loop.run["found"])

    def old_one(self, rules=None, answers=None, key="xysg:3"):
        """放一只今天开刷之前就标过的在这一处，返回流程。"""
        loop = self.begin(rules={"after": "continue", "raise_first": False, **(rules or {})}, answers=answers)
        self.world.put(next(i for i, spot in enumerate(self.plan.spots) if spot.key == key), old=True)
        return loop

    def again(self, loop):
        """软件重开，照存下来的接着做。"""
        self.loop = start(self.plan, self.world, dict(hours=20., after="continue", raise_first=False), saved=self.world.saved)
        return self.loop

    def test_one_marked_earlier_today_is_not_a_find(self):
        """今天开刷之前就标过的那只，不是刷出来的：照样停手、过去、叫人，话里说清楚是它，可不算出过几只。断了重来也一样，抓到了也一样。"""
        loop = self.old_one()
        self.until(lambda: self.world.asked[-1:] == ["yours"])
        self.assertTrue(any("今天早先标过的那只闪光奇波，已经停手" in text for text in self.world.told), self.world.told)
        self.assertRegex(loop.question.text, "^碰到今天早先标过的那只闪光奇波，它在「.+」旁边。处理完告诉我：$")
        for one in (loop, self.again(loop)):
            self.assertEqual((0, [0, 0]), (one.found, [row.found for row in one.lines()]))
            self.assertIn("到现在出过一只的机会大约", one.status())
        loop = self.loop
        self.until(lambda: loop.run["special"] is None and loop.phase == "travel")
        self.assertEqual((0, 1, 1), (loop.found, loop.run["caught"], loop.run["met"]))
        loop = self.again(loop)
        self.assertEqual((0, 1, 1), (loop.found, loop.run["caught"], loop.run["met"]), "抓到的比出过的多，不能补成出过的")
        loop.stop()
        self.until(lambda: False)
        self.assertRegex(self.world.told[-1], "打了 \\d+ 只，抓到 1 只特殊奇波，碰到 1 只今天早先标过的。分开看：")

    def test_stopping_in_front_of_an_old_one_tells_it_apart(self):
        """还等着用户处理就按了停止：这一只也照实说，不说成出了一只。"""
        loop = self.old_one(answers={"yours": None})
        self.until(lambda: self.world.asked[-1:] == ["yours"])
        loop.stop()
        self.until(lambda: False)
        self.assertIn("抓到 0 只特殊奇波，碰到 1 只今天早先标过的。", self.world.told[-1])
        self.assertNotIn("出了 1 只", self.world.told[-1])

    def test_a_new_one_where_an_old_mark_still_stands(self):
        """标记只认地方：早上在这里标过的早就抓走了，标记还留着。这一趟来看过、明明没有，后来冒出来的是新刷的。断了重来也记得看过。"""
        for restart in (False, True):
            loop = self.begin(rules=dict(after="continue", raise_first=False))
            at = next(i for i, spot in enumerate(self.plan.spots) if spot.key == "xysg:3")
            self.until(lambda: loop.phase == "travel" and "xysg:3" in loop.run["visited"] if restart else loop.phase == "fight" and loop.spot.key == "xysg:3")
            loop = self.again(loop) if restart else loop
            self.world.put(at, old=True)
            self.until(lambda: loop.run["special"])
            with self.subTest(restart=restart):
                self.assertEqual((1, [0, 1]), (loop.found, [row.found for row in loop.lines()]))

    def test_whether_it_is_an_old_one_may_be_known_late(self):
        """刚停手时说不出它在哪，也就不知道是不是早先标过的：看准了再定。"""
        loop = self.old_one()
        look = self.world.look
        self.world.look = lambda: look() if loop.phase == "confirm" else replace(look(), place=None, old=False)
        self.until(lambda: self.world.asked[-1:] == ["yours"])
        self.assertEqual(0, loop.found)
        self.assertIn("今天早先标过的那只", loop.question.text)

    def test_ours_stays_ours_after_a_restart(self):
        """刷出来的那只还等着处理，软件重开了：它的标记在这一次开始之前就有，可还是这一趟刷出来的。"""
        loop = self.begin(rules=dict(after="continue", raise_first=False), answers={"yours": None})
        self.world.put(next(i for i, spot in enumerate(self.plan.spots) if spot.key == "xysg:3"))
        self.until(lambda: self.world.asked[-1:] == ["yours"])
        for _, one in self.world.specials():
            one["old"] = True
        loop = self.again(loop)
        self.until(lambda: self.world.asked.count("yours") == 2)
        self.assertEqual((1, [0, 1]), (loop.found, [row.found for row in loop.lines()]))
        self.assertNotIn("早先标过", loop.question.text)

    def test_miscounts_are_put_right_in_every_line(self):
        """以为倒了两只，其实是一只：总的往回改，各系也跟着改。"""
        loop = self.begin(shared_plan(homes=((("900001", 2), ("900002", 1)),)))
        rows = iter([(3, 0, 3), (1, 2, 3), (2, 1, 3), (1, 2, 3), (0, 3, 3)])
        look, now, parts = self.world.look, [(3, 0, 3)], []

        def counting():
            if loop.phase == "fight":
                parts.append([round(part.kills, 6) for part in loop.parts])
                now.append(next(rows))
            return replace(look(), targets=now[-1][0], counted=(1, *now[-1][1:]))
        self.world.look, self.world.strike = counting, lambda: None
        self.until(lambda: loop.meter.visits == 1)
        third = round(1 / 3, 6)
        self.assertEqual([[0, 0], [0, 0], [round(4 / 3, 6), round(2 / 3, 6)], [round(2 / 3, 6), third], [round(4 / 3, 6), round(2 / 3, 6)]], parts)
        self.assertEqual([2, 1], [row.kills for row in loop.lines()])

    def test_accounts_survive_a_restart(self):
        loop = self.begin()
        self.until(lambda: loop.meter.visits == 3 and loop.phase == "travel")
        saved = self.world.saved
        self.assertEqual(loop.lines(), start(self.plan, self.world, dict(hours=20.), saved=saved).lines())
        for bad in ([], [{}], [{"没有这一项": 1}] * 2, "x", [1, 2], None):
            again = start(self.plan, self.world, dict(hours=20.), saved={**saved, "run": {**saved["run"], "parts": bad}})
            self.assertEqual((0, [0, 0]), (again.meter.visits, [row.kills for row in again.lines()]), bad)
        family = shared_plan((hp.Line("甲", ("900001", "900002"), True),))
        self.assertEqual(0, start(family, self.world, dict(hours=20.), saved=saved).meter.visits, "单子改成合着算的，就从头来")

    def test_progress_from_before_lines_goes_on(self):
        """升级以前存的进度里没有分开的账：只有一系的接着用，总的就是它的。"""
        family = shared_plan((hp.Line("甲", ("900001", "900002"), True),))
        loop = self.begin(family)
        self.until(lambda: loop.meter.visits == 2 and loop.phase == "travel")
        run = {name: value for name, value in self.world.saved["run"].items() if name not in ("parts", "found", "rounds")}
        again = start(family, self.world, dict(hours=20.), saved={**self.world.saved, "run": {**run, "caught": 1}})
        self.assertEqual((2, loop.meter.kills), (again.meter.visits, again.lines()[0].kills))
        self.assertIn("到现在出过 1 只特殊奇波", again.status(), "以前只记抓到几只：抓到了的，当然出过")

    def test_the_parts_always_add_up(self):
        for seed in range(40):
            loop = self.begin(seed=seed, unsure=.1, blink=.03, rate=.03, morph=.01, jitter=.3, rules=dict(after="continue", hours=1.5))
            self.until(lambda: loop.meter.visits >= 6)
            for name in ("kills", "seen", "due"):
                self.assertAlmostEqual(getattr(loop.meter, name), sum(getattr(part, name) for part in loop.parts), places=6, msg=(seed, name))


class LapTests(unittest.TestCase):
    """一圈不超过十分钟，照实测的快慢算。"""

    def begin(self, plan, lap, **more):
        self.world = World(plan, unsure=0., blink=0., **more)
        self.loop = start(replace(plan, lap=lap), self.world, dict(hours=20., after="continue"))
        return self.loop

    def until(self, done):
        drive(self.loop, self.world, until=done)

    def rounds(self, n):
        self.until(lambda: self.loop.run["rounds"] == n)
        return self.loop.run["last"]

    def test_only_the_busy_time_counts(self):
        """路上、找、打、跑开都算；站着等重生的、头一程从哪来的不算。各处加起来就是这一圈。"""
        loop = self.begin(make_plan(n=4), 600.)
        first, second = self.rounds(1), self.rounds(2)
        self.assertAlmostEqual(first, second, delta=3., msg="头一圈少了从最后一处回到头一处的那一程，照估计补上")
        self.assertAlmostEqual(second, sum(seconds[0] for seconds in loop.run["took"].values()), delta=1.)
        self.assertLess(second, 400., "一圈忙不到七分钟，剩下的在等重生")
        self.assertGreater(loop.meter.seconds, 2 * second + 300., "用时照旧算上等的")
        self.assertRegex(loop.lap_text(), r"^一圈 4 处 12 只，上一圈实测 \d+ 分 \d+ 秒，在 10 分钟以内$")

    def test_a_trip_that_fails_counts_too(self):
        """去了没打成的也花时间（2026-12-23 14:13 那趟：一处两回都落不了地，白花 125 秒）：算在这一圈、这一处头上。头一处就没去成的，从第二回算起：头一回从哪来的说不准。"""
        for bad, trips in ((2, 2), (0, 1)):
            loop = self.begin(make_plan(n=4), 600.)
            spots, was = loop.plan.spots, self.world._do_go
            trip = hp.leg(spots[bad - 1].where if bad else self.world.here, spots[bad], loop.plan.pace)
            self.world._do_go = lambda place, **more: Result(False, note="下不了坐骑") if tuple(place) == tuple(spots[bad].where) else was(place, **more)
            last = self.rounds(1)
            with self.subTest(bad=bad):
                self.assertAlmostEqual(trips * trip, loop.run["took"][spots[bad].key][0], delta=6.)
                self.assertAlmostEqual(last, sum(seconds[0] for seconds in loop.run["took"].values()) + hp.leg(spots[-1].where, spots[0], loop.plan.pace), delta=1., msg="头一圈少了从最后一处回到头一处的那一程，照估计补上")

    def test_too_slow_leaves_out_the_poorest_place(self):
        """比估的慢，一圈超了：下一圈起先不去花的时间里最不划算的那处，说一句是谁、为什么。快了再加回来。断了重来也记得。"""
        plan = replace(make_plan(n=4), spots=tuple(replace(s, members=(("900001", 1 if s.key == "xysg:2" else 3),), site=f"群落{s.key[-1]}") for s in make_plan(n=4).spots))
        slow = 4 * plan.pace.kill_s
        self.begin(plan, 1e9, kill_s=slow)
        limit = .95 * self.rounds(1)
        loop = self.begin(plan, limit, kill_s=slow)
        self.assertGreater(self.rounds(1), limit)
        self.assertEqual((["xysg:2"], 3), (loop.run["out"], loop.at[1]))
        self.assertTrue(any(f"超过了 {hp.clock(limit)}，" in text and "先不去群落2「演示群2」" in text for text in self.world.told), self.world.told)
        gone = len(self.world.log)
        self.rounds(2)
        self.assertNotIn(plan.spots[2].where, [row[1] for row in self.world.log[gone:] if row[0] == "go"])
        again = start(replace(plan, lap=limit), self.world, dict(hours=20., after="continue"), saved=self.world.saved)
        self.assertEqual((loop.run["out"], loop.at[1]), (again.run["out"], again.at[1]))
        self.world.kill_s = .2                              # 忽然快了
        self.until(lambda: not loop.run["out"])
        self.assertEqual(4, loop.at[1])
        self.assertTrue(any("又排得进来了" in text for text in self.world.told), self.world.told)

    def test_started_again_from_another_place(self):
        """断了再开，这一圈改从离人最近的那处排起：转完的时候有几处还没去过，照样算得出，不出错。"""
        plan = make_plan(n=4)
        self.begin(plan, 20.)
        self.until(lambda: self.loop.meter.visits == 1 and self.loop.phase == "travel")
        again = replace(plan, lap=20., spots=(*plan.spots[2:], *plan.spots[:2]))
        self.loop = start(again, self.world, dict(hours=20., after="continue"), saved=self.world.saved)
        self.assertEqual(1, len(self.loop.run["took"]))
        self.rounds(1)
        self.assertLess(len(self.loop.run["took"]), 4)
        self.assertEqual("", self.loop.trouble)
        self.assertTrue(self.loop.run["out"])

    def test_broken_off_near_the_end_is_not_one_and_a_half_laps(self):
        """转到快完了断开，再开的时候从别处排起：不能把断之前的也算进这一圈，说它忙了一圈半、丢掉一大片。"""
        plan = make_plan(n=8)
        self.begin(plan, 1e9)
        usual = self.rounds(1)
        self.begin(plan, 1.1 * usual)
        self.until(lambda: self.loop.meter.visits == 6 and self.loop.phase == "travel")
        turned = replace(plan, lap=1.1 * usual, spots=(*plan.spots[6:], *plan.spots[:6]))
        self.loop = start(turned, self.world, dict(hours=20., after="continue"), saved=self.world.saved)
        self.until(lambda: self.loop.run["rounds"] >= 1)
        self.assertAlmostEqual(usual, self.loop.run["last"], delta=.1 * usual)
        self.assertEqual([], self.loop.run["out"])

    def test_getting_back_online_is_not_part_of_the_lap(self):
        """打到一半掉线，重新进游戏花的时间不算在这一圈、这一处头上，不然刚好在那里掉线的那处就被放下了。"""
        plan = make_plan(n=4)
        self.begin(plan, 1e9)
        usual = self.rounds(2)
        self.begin(plan, 1.2 * usual)
        self.until(lambda: self.loop.run["rounds"] == 1 and self.loop.phase == "fight")
        self.world.scene = "lost"
        self.rounds(2)
        self.assertEqual("world", self.world.scene)
        self.assertAlmostEqual(usual, self.loop.run["last"], delta=.15 * usual)
        self.assertEqual([], self.loop.run["out"])

    def test_quicker_than_guessed_takes_on_the_ones_left_out(self):
        """估慢了，没排进来的几处也排好了位置放着：真跑下来快，转完一圈加回来一处。以前估慢了的永远回不来。"""
        spots = [hp.Spot(f"xysg:{i}", "xysg", f"演示群{i}", 60. * i, 0., (("900001", 3),), 600.) for i in range(8)]
        rates = hp.Rates({"900001": .01}, {"900001": .05}, "测试")
        slow = replace(PACE, hop_s=60.)
        plan = hp.build(spots, hp.Want(), rates, region="xysg", can_fight=lambda code: True, swept=True, pace=slow, lap=400.)
        few = len(plan.spots)
        self.assertLess(few, 8)
        whole = plan.whole()
        self.assertGreater(len(whole.later), 0)
        self.assertEqual([s.key for s in plan.spots], [s.key for s in whole.without(whole.later).spots], "先去哪几处、照什么顺序，和说好的一样")
        self.assertEqual(plan.lap_text(), whole.without(whole.later).lap_text())
        self.world = World(whole, unsure=0., blink=0.)
        self.world.plan = replace(whole, pace=PACE)             # 真的比估的快：起落只要 8 秒
        self.loop = start(whole, self.world, dict(hours=20., after="continue"))
        self.assertEqual((few, plan.lap_text()), (self.loop.at[1], self.loop.lap_text()))
        self.assertLessEqual(self.rounds(4), 400.)
        self.assertGreater(self.loop.at[1], few)
        said = self.loop.lap_text()
        self.assertNotIn("超过了", said, "刚说又排得进来了，不能接着说超过了：照实测的快慢折算")
        self.assertRegex(said, rf"^上一圈 \d+ 处，实测 .+。这一圈起一圈 {self.loop.at[1]} 处|^一圈 {self.loop.at[1]} 处")

    # 12-23 两趟实机，小浮蝶加小夜蝠：群落几、平均几只、出发前估几秒。最后两处头一圈带不进去
    LIVE = ((93, 4, 70.3), (235, 2, 62.9), (220, 3, 85.6), (222, 4, 76.6), (324, 2, 53.1), (74, 2, 93.6), (226, 3, 87.5), (234, 2, 68.3), (60, 2, 56.6), (319, 2, 62.4))
    # 21:20 那趟头一圈：先去哪处、真花了几秒、打成没有
    SKIPPED = ((93, 32.5, False), (235, 58.1, True), (220, 62.6, True), (222, 63.5, True), (324, 30.5, True), (74, 92.2, False), (226, 58.6, False), (234, 57.3, False))
    # 19:48 那趟头一圈：处处都打成了
    FOUGHT = ((222, 28.1, True), (324, 16.1, True), (74, 84.4, True), (226, 105.6, True), (234, 57., True), (93, 67.9, True), (235, 63.5, True), (220, 69.7, True))

    def live(self, rows):
        """照实机那几处排好，从 rows 的头一处转起。处处都先传送，一处要几秒就和前一处是谁没关系，正好写成那时候估的。"""
        pace, order = hp.Pace(station_s=0.), [*(row[0] for row in rows), 60, 319]
        spots = {site: hp.Spot(f"xysg:{site}", "xysg", f"演示群{site}", 1e5 * i, 0., (("900001", n),), 600., station=0., site=f"群落{site}", port_climb=each - pace.hop_s - pace.look_s - n * pace.kill_s)
                 for i, (site, n, each) in enumerate(self.LIVE)}
        plan = hp.build(list(spots.values()), hp.Want(), hp.Rates({"900001": .00065}, {"900001": .003}, "测试"), region="xysg", can_fight=lambda code: True, swept=True, pace=pace, lap=math.inf)
        loop = self.begin(replace(plan, spots=tuple(spots[site] for site in order), later=("xysg:60", "xysg:319")), 600.)
        self.assertEqual("9 分 58 秒", hp.clock(loop.tour.busy_s), "和那两趟开头说的一样")
        return loop

    def walk(self, rows):
        """照记下来的转一圈。返回下一圈去几处。"""
        for site, seconds, fought in rows:
            self.assertEqual(f"xysg:{site}", self.loop.spot.key)
            self.loop.run["here"], self.loop.run["lap"] = seconds, 1.
            self.loop._onward() if fought else self.loop._skip("走近了又不见了" if site == 234 else "它们飞得太高，近战够不着", high=site != 234)
        return len(self.loop.tour.spots)

    def test_quick_only_because_places_were_skipped(self):
        """2026-12-23 21:20 那趟：8 处有 4 处没打成，7 分 55 秒就转完了，说又排得进来两处，下一圈忙了 12 分半。没打成的照平常要花的算，就排不进来。"""
        loop = self.live(self.SKIPPED)
        self.assertEqual(8, self.walk(self.SKIPPED))
        self.assertAlmostEqual(475., loop.run["last"], delta=3., msg="真忙了多久，照旧说真的")
        self.assertFalse(any("又排得进来了" in text for text in self.world.told), self.world.told)
        self.assertAlmostEqual(535., loop.run["pace"] * loop.tour.busy_s, delta=3., msg="下一圈照平常估，不照白捡的快估")

    def test_quick_with_every_place_fought_takes_on_one(self):
        """2026-12-23 19:48 那趟：8 处都打成了，8 分 38 秒，加一处，估 9 分 27 秒。再快也一次只加一处，下一圈真的还快才再加。"""
        for times, laps in ((1., [9]), (.5, [9, 10])):
            loop, going = self.live(self.FOUGHT), []
            for _ in laps:
                rows = [(int(s.site[2:]), 60. * times, True) for s in loop.tour.spots] if going else [(site, seconds * times, fought) for site, seconds, fought in self.FOUGHT]
                going.append(self.walk(rows))
            with self.subTest(times=times):
                self.assertEqual(laps, going)
                self.assertTrue(any("群落60「演示群60」又排得进来了" in text for text in self.world.told), self.world.told)
                if times == 1.:
                    self.assertIn("这一圈起一圈 9 处 24 只，大约 9 分 27 秒，在 10 分钟以内", loop.lap_text())

    def test_a_skipped_visit_does_not_make_a_place_look_cheap(self):
        """头一圈在那里没打成，十秒就走了；第二圈真打，花了四百秒，放下了。要不要加回来，照平常要花的看，不照那十秒看。断了重来也记得。"""
        for restart in (False, True):
            loop = self.live(self.FOUGHT)
            usual = lambda seconds, fought=True: [(site, seconds if site == 235 else 68., fought or site != 235) for site, _, _ in self.FOUGHT]
            self.assertEqual(8, self.walk(usual(10., False)))
            if restart:
                loop = self.loop = start(loop.plan, self.world, dict(hours=20., after="continue"), saved=json.loads(json.dumps(self.world.saved)))
            self.assertEqual(7, self.walk(usual(400.)))
            self.assertIn("xysg:235", loop.run["out"])
            self.assertEqual(7, self.walk([(site, 74., True) for site, _, _ in self.FOUGHT if site != 235]), "7 处已经忙了 8 分 38 秒，再加平常的一处就超了")

    def test_a_place_closed_all_day_costs_nothing(self):
        """今天都不去的那处，每一圈都是马上跳过，不是碰巧快：不照平常要花的算，省下来的时间能多去一处。"""
        loop = self.live(self.FOUGHT)
        for site, seconds, _ in self.FOUGHT:
            loop.run["here"], loop.run["lap"] = 0. if site == 226 else 68., 1.
            loop._skip("今天都不去", count=False) if site == 226 else loop._onward()
        self.assertEqual(9, len(loop.tour.spots))

    def test_a_place_closed_today_does_not_hold_the_line(self):
        """每一系至少留一处，说的是今天去得了的那处：两处里有一处被特殊奇波封着，减的时候不能把另一处减掉。"""
        plan = shared_plan(homes=((("900001", 3),), (("900001", 3),), (("900002", 2),), (("900002", 2),)))
        loop = self.begin(plan, 10.)
        until = self.world.t + 1e6
        loop.ledger["off"].append({"region": "xysg", "place": [plan.spots[[s.key for s in plan.spots].index("xysg:2")].x, 0.], "until": until})
        loop._barred = lambda at, within=0.: abs(at[0] - 120.) < 1.
        loop.run["took"] = {s.key: [1. if s.key == "xysg:2" else 100.] for s in plan.spots}
        loop.run["lap"], loop.run["last"] = 301., 1.
        loop._lap()
        self.assertIn("xysg:3", [s.key for s in loop.tour.spots])

    def test_far_too_slow_leaves_out_as_many_as_it_takes(self):
        """慢了一大截，只减一处还是超：照这一圈各处花的时间，一次减够，下一圈就在时限以内。"""
        plan = make_plan(n=6)
        loop = self.begin(plan, 1e9, kill_s=4 * plan.pace.kill_s)
        whole = self.rounds(1)
        self.begin(plan, .6 * whole, kill_s=4 * plan.pace.kill_s)
        self.rounds(1)
        self.assertGreater(len(self.loop.run["out"]), 1)
        self.assertLessEqual(self.rounds(2), .6 * whole)
        self.assertEqual(1, sum("先不去" in text for text in self.world.told), "一次说完，不分几句")

    def turn(self, times=1., pace=1.):
        """转完一圈：每处都花估计的 pace 倍那么久，第二处这回再是 times 倍。返回下一圈还去不去它。"""
        run, going, each = self.loop.run, [s.key for s in self.loop.tour.spots], pace * self.loop.plan.busy_s / 4
        run["took"].update({key: [each * (times if key == "xysg:1" else 1.), *run["took"].get(key, ())][:2] for key in going})
        run["lap"], run["last"] = sum(run["took"][key][0] for key in going), 1.
        self.loop._lap()
        return "xysg:1" not in run["out"]

    def test_one_bad_visit_does_not_put_a_place_away_for_good(self):
        """有一回在那里耽误得久：先放下，下一圈再试一回，好了就一直去；两回都慢，就不去了。"""
        plan = make_plan(n=4)
        for times, goes in ((1., [False, *[True] * 10]), (6., [False, True, *[False] * 9]), (1.5, [False, True, *[False] * 9])):
            with self.subTest(times=times):
                self.begin(plan, 1.1 * plan.busy_s)
                self.assertEqual(goes, [self.turn(6.), *(self.turn(times) for _ in range(10))])

    def test_all_back_once_everything_is_quicker(self):
        """每一处都比估的慢一倍，去过两回都是：放下两处，不来回折腾。后来都快了，放下的虽然没再去量过，也照着折算，一圈加回来一处。"""
        plan = make_plan(n=4)
        self.begin(plan, 1e9)
        going = lambda pace, laps: [(self.turn(pace=pace), len(self.loop.tour.spots))[1] for _ in range(laps)]
        self.assertEqual([4, 4], going(2., 2))
        self.loop.plan = replace(plan, lap=1.1 * plan.busy_s)
        self.assertEqual([2] * 6, going(2., 6))
        self.assertEqual([3, 4, 4, 4], going(1., 4))

    def test_every_line_keeps_a_place(self):
        """再慢，每一系也至少留一处；没得减了就这样转，不会减到一处不剩。"""
        loop = self.begin(shared_plan(), 10.)
        self.rounds(5)
        left = loop.tour.spots
        self.assertTrue(all(any(line.at(s) for s in left) for line in loop.plan.lines))
        self.assertLess(len(left), 4)
        self.assertIn("超过了 10 秒", loop.lap_text())
        self.assertEqual([row.spots for row in loop.lines()], [sum(line.at(s) > 0 for s in left) for line in loop.plan.lines])

    def test_a_special_does_not_make_the_lap_longer(self):
        """处理特殊奇波、甩掉追着的好去处理它、等用户答话，花的时间都不算在一圈里。"""
        loop = self.begin(make_plan(n=4), 600.)
        usual, spent = self.rounds(1), 0.
        self.until(lambda: loop.phase == "watch" and loop.spot.key == "xysg:2")
        self.world.put(2)
        while loop.run["rounds"] == 1:
            was, busy = self.world.t, loop.run["special"]
            drive(loop, self.world, until=lambda: self.world.t > was)
            spent += (self.world.t - was) * bool(busy)
        self.assertGreater(spent, 10.)
        self.assertAlmostEqual(usual, loop.run["last"], delta=2.)
        for special, counted in ((None, 5.), ({"kind": "闪光"}, 0.)):          # 打到一半冒出来的，先跑开：同样是跑开，为了它的不算
            before, loop.phase, loop.run["special"] = loop.run["lap"], "leave", special
            loop._spend(5.)
            self.assertAlmostEqual(counted, loop.run["lap"] - before)


class CheckpointTests(unittest.TestCase):
    def test_stop_at_any_moment_restores_the_tier(self):
        plan = make_plan(n=2)
        world = World(plan)
        world.put(1)
        total = drive(start(plan, world), world)
        for step in range(0, total, max(1, total // 160)):
            world = World(plan)
            world.put(1)
            loop = start(plan, world)
            seen = [0]
            drive(loop, world, until=lambda: seen.__setitem__(0, seen[0] + 1) or seen[0] > step)
            strikes = len(world.strikes)
            loop.stop()
            drive(loop, world)
            with self.subTest(step=step):
                self.assertTrue(settled(world), world.told[-2:])
                self.assertEqual(len(world.strikes), strikes)              # 按了停止以后一下都不再打
                self.assertEqual((loop.phase, world.log[-1]), ("done", "release"))

    def test_stop_or_trouble_halfway_through_a_switch(self):
        """已经切过去了，还没退回大世界就被打断：现在是第几档说不准了，要重新读，再调回去。"""
        for what in ("按停止", "弹出窗口", "掉线"):
            plan = make_plan(n=2)
            world = World(plan)
            loop = start(plan, world)
            drive(loop, world, until=lambda: world.tier == 1 and world.job is not None and world.job[0] == "set_tier")
            if what == "按停止":
                loop.stop()
            else:
                world.scene = "popup" if what == "弹出窗口" else "lost"
                drive(loop, world, until=lambda: world.killed > 0 or loop.phase in ("paused", "done"))
                self.assertEqual(1, world.tier)                             # 处理完接着在低档刷
                loop.stop()
            drive(loop, world)
            with self.subTest(what):
                self.assertEqual("done", loop.phase)
                self.assertEqual(5, world.tier, world.told[-3:])

    def test_hands_taken_away_halfway_through_a_switch(self):
        """点了「启用该难度」、画面还没退回来，任务就被停掉了：现在是哪一档说不准，不能照切之前的说。"""
        plan = make_plan(n=2)
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: world.tier == 1 and world.job is not None and world.job[0] == "set_tier")
        loop.let_go("你点了停止")
        drive(loop, world)
        self.assertIn("现在是哪一档没读出来", world.told[-1])
        self.assertNotIn(f"现在是「{TIERS[4]}」", world.told[-1])

    def test_waiting_for_the_user_even_after_a_stop(self):
        """按过停止、正在收尾，又按了暂停：照样等着人点继续。暂停以后再按停止，才不用等。"""
        plan = make_plan(n=2)
        loop = start(plan, World(plan))
        loop.stop()
        loop.pause()
        self.assertTrue(loop.waiting)
        loop.stop()
        self.assertFalse(loop.waiting)
        loop.resume()
        self.assertFalse(loop.waiting)

    def test_the_same_round_from_another_place_goes_on(self):
        """重开以后人站在别处，这一圈从离得最近的那处排起：还是同一份计划，从原来那一处、带着原来的账接着做。"""
        plan = make_plan(n=4)
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.meter.visits == 2 and loop.phase == "travel")
        loop.run["special"], here = dict(kind="闪光", place=[1., 2.]), loop.spot.key
        loop._save()
        turned = hp.HuntPlan(plan.region, plan.want, plan.spots[3:] + plan.spots[:3], plan.pace, plan.rates, plan.forecast, {})
        again = start(turned, world, saved=world.saved)
        self.assertEqual((here, 2, [1., 2.]), (again.spot.key, again.meter.visits, again.run["special"]["place"]))
        other = hp.HuntPlan(plan.region, plan.want, plan.spots[:3], plan.pace, plan.rates, plan.forecast, {})
        self.assertEqual(0, start(other, world, saved=world.saved).meter.visits, "去的不是同样几处，就从头来")

    def test_crash_at_any_moment_continues_without_repeating_or_missing(self):
        plan = make_plan(n=3)
        world = World(plan)
        total = drive(start(plan, world, dict(hours=1.)), world, until=lambda: world.killed >= 27)
        for step in range(1, total, max(1, total // 80)):
            world = World(plan)
            loop = start(plan, world)
            seen = [0]
            drive(loop, world, until=lambda: seen.__setitem__(0, seen[0] + 1) or seen[0] > step)
            lost = world.killed - loop.meter.kills                         # 刚打倒、还没来得及看见的那一只
            self.assertLessEqual(lost, 1)
            counted, index = loop.meter.kills, loop.run["index"]
            world.job, world.fighting = None, False                        # 软件没了：手上的事断掉，游戏还在
            loop = start(plan, world, saved=world.saved or None)
            with self.subTest(step=step):
                self.assertEqual((loop.meter.kills, loop.run["index"]), (counted, index))
                goal = world.killed + 9
                drive(loop, world, until=lambda: world.killed >= goal and loop.phase == "travel")
                self.assertEqual(loop.meter.kills, world.killed - lost)    # 不多记，也不少记
                loop.stop()
                drive(loop, world)
                self.assertEqual(world.tier, 5)                            # 中途断过也调得回原来的

    def test_crash_while_a_special_is_waiting(self):
        plan = make_plan(n=2)
        world = World(plan, answers={"yours": None})
        world.put(1)
        loop = start(plan, world)
        drive(loop, world, until=lambda: world.asked[-1:] == ["yours"])
        self.assertEqual(world.tier, 5)
        world.answers["yours"] = "抓到了"
        strikes, raises = len(world.strikes), world.log.count(("set_tier", 5))
        drive(start(plan, world, saved=world.saved), world)
        self.assertEqual(len(world.strikes), strikes)
        self.assertEqual(world.log.count(("set_tier", 5)), raises)         # 已经切过，不再切一遍
        self.assertEqual(world.asked.count("switch"), 1)

    def test_other_plan_or_other_day_starts_over_but_keeps_the_ledger(self):
        plan = make_plan(n=3)
        world = World(plan)
        loop = start(plan, world)
        drive(loop, world, until=lambda: loop.meter.visits == 4)
        self.assertEqual(start(plan, world, saved=world.saved).meter.visits, 4)
        self.assertEqual(start(make_plan(n=2), world, saved=world.saved).meter.visits, 0)
        self.assertEqual(start(make_plan(n=2), world, saved=world.saved).ledger["restore"]["xysg"]["original"], 5)
        world.t += 86400
        self.assertEqual(start(plan, world, saved=world.saved).meter.visits, 0)

    def test_another_length_of_time_is_another_run(self):
        """同一天、同一张单子，只把时长改了再开：是新的一趟，从零算起，不能一开始就说到时间了。时长没改的接着算；旧版本存的没写时长，也接着算。"""
        plan = make_plan(n=2)
        world = World(plan)
        loop = start(plan, world, dict(hours=3))
        drive(loop, world, until=lambda: loop.meter.seconds > 1900.)
        saved = json.loads(json.dumps(world.saved))
        old = json.loads(json.dumps(world.saved))
        del old["run"]["hours"]
        for doc, hours, begun in ((saved, 3, True), (saved, 3., True), (saved, .5, False), (saved, 4, False), (old, .5, True)):
            with self.subTest(hours=hours, old=doc is old):
                again = start(plan, World(plan), dict(hours=hours), saved=doc)
                self.assertEqual(begun, again.meter.seconds > 0)
        world = World(plan)
        again = start(plan, world, dict(hours=.5), saved=saved)
        drive(again, world, until=lambda: again.meter.visits >= 1 or again.phase == "done")
        self.assertNotEqual("done", again.phase)

    def test_broken_checkpoint_is_ignored(self):
        plan = make_plan(n=2)
        half = {"plan": plan.signature, "day": HuntLoop.day_of(NOON)}
        for bad in (None, {}, [], "x", {"schema": 9}, {"schema": 1, "ledger": None, "run": {"plan": 3}},
                    {"schema": 1, "run": half}, {"schema": 1, "run": {**half, "index": 99, "meter": {}}},
                    {"schema": 1, "run": {**half, "meter": {"没有这一项": 1}}},
                    {"schema": 1, "ledger": {"restore": {"xysg": {}, "fls": 3}, "cards": 7, "raise": 1}},
                    {"schema": 1, "ledger": {"restore": {"xysg": {"original": 99, "ours": [1]}}}}):
            with self.subTest(bad):
                world = World(plan)
                loop = start(plan, world, saved=bad)
                self.assertEqual(loop.meter.visits, 0)
                drive(loop, world, until=lambda: loop.meter.visits == 1)
                loop.stop()
                drive(loop, world)
                self.assertEqual(world.tier, 5)

    def test_reply_only_answers_the_question_on_screen(self):
        world = World(make_plan(n=2), answers={"explain": None, "sweep": None})
        loop = start(world.plan, world, dict(explained=False, swept=False))
        self.assertFalse(loop.reply("知道了，开始"))                        # 还没问
        drive(loop, world, until=lambda: loop.question)
        self.assertFalse(loop.reply("不扫了，直接刷"))                      # 不是这一题的选项
        self.assertFalse(loop.reply("知道了，开始", key="sweep"))           # 点的是别的窗口
        self.assertTrue(loop.reply("知道了，开始", key="explain"))
        drive(loop, world, until=lambda: loop.question and loop.question.key == "sweep")
        loop.stop()
        drive(loop, world)
        self.assertIsNone(loop.question)

    def test_store(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "有子目录" / "hunt.json")
            self.assertEqual(store.load(), {})
            store.save({"schema": 1, "ledger": {"raise": "kept"}})
            store.save({"schema": 1, "ledger": {"raise": "vanished"}})
            self.assertEqual(store.load()["ledger"]["raise"], "vanished")
            self.assertEqual([p.name for p in store.path.parent.iterdir()], ["hunt.json"])
            store.path.write_text("{半截", encoding="utf-8")
            self.assertEqual(store.load(), {})


def one_round(seed):
    """一轮随机情形：几只混在一起、信号有延迟、时不时看不清、打到一半变出来。
    一半的轮次里还会接二连三出岔子：弹窗、倒下、掉线、用户接管、暂停、停止、某件事做不成、软件崩了从检查点重来。"""
    rng = random.Random(seed)
    plan = make_plan(n=rng.randint(1, 4), members=rng.randint(1, 5))
    world = World(plan, seed=seed, rate=rng.choice((.0, .1, .5)), delay=rng.uniform(0., 4.), unsure=rng.uniform(0., .3),
                  blink=rng.uniform(0., .2), keeps=rng.random() < .5, morph=rng.choice((0., .02, .1)), catch=rng.random(),
                  arrows=rng.random() < .5, answers={
                      "yours": rng.choice(("抓到了", "没抓到", "先不管它")), "keep": rng.choice(("调回去", "先不调，我自己处理")),
                      "switch": rng.choice(("我看着，你来切", "我自己切好了", "不切，就在这一档处理")),
                      "vanished": rng.choice(("知道了，接着刷", "先停下"))})
    world.fair, world.hostile, world.unclear, world.new_kind = rng.random() < .8, rng.choice((0., .5, 1.)), rng.choice((0., .3)), rng.random() < .2
    world.cooldown, world.by_hand = rng.choice((0., 0., 90.)), rng.choice((None, 5, 6))
    world.mute, world.careless, world.t = rng.random() < .5, rng.choice((0., .5)), rng.choice((NOON, NOON, NOON + 15.8 * 3600.))        # 有的跨过凌晨 4 点
    for index in range(len(plan.spots)):
        for _ in range(rng.choice((0, 0, 1, 2))):
            world.put(index, rng.choice(KINDS), shown=rng.uniform(0., 3.))
    rules = dict(on_special=rng.choice(("remind", "capture")), after=rng.choice(("stop", "continue")), hours=.3, raise_first=rng.random() < .7)
    saved = dict(schema=1, run=None, ledger={"raise": rng.choice(("unknown", "kept", "vanished")), "restore": {}})
    limits = Limits(beat_go=3., beat_rest=20.)                             # 路上和干等时看得疏一点
    loop, chaos, stopped = start(plan, world, rules, saved=saved, limits=limits), rng.random() < .5, None
    for _ in range(20_000):
        dice = rng.random() if chaos else 1.
        if dice < .004:
            world.scene = rng.choice(("popup", "down", "lost", "other", "user"))
        elif dice < .006:
            loop.pause()
        elif dice < .0065 and stopped is None:
            loop.stop()
            stopped = len(world.strikes)
        elif dice < .008:
            world.refuse = set(rng.sample(sorted(JOBS), 2))
        elif dice < .02:
            world.refuse = set()
        elif dice < .021 and world.saved:
            world.job, world.fighting, stopped = None, False, None
            loop = start(plan, world, rules, saved=world.saved, limits=limits)
        if world.scene == "user" and rng.random() < .1:
            world.scene = "world"
        if loop.phase == "paused" and rng.random() < .2:
            world.scene = "world"
            loop.resume()
        wait = loop.step()
        if loop.errors:
            raise AssertionError(f"第 {seed} 轮流程自己出错：{loop.trouble}")
        if wait is None:
            break
        world.advance(wait)
        answer(loop, world)
    if stopped is not None and len(world.strikes) > stopped:
        world.violations.append(("停止以后又打", seed))
    if loop.meter.kills > world.killed:
        world.violations.append(("击杀多记了", seed))
    if world.touched_hits:
        world.violations.append(("投过卡的特殊奇波又被打了", seed))
    return loop, world


class StayTests(unittest.TestCase):
    """默认不调高：等级跟着档位涨，连结力不涨，调高以后多半更难抓。就在打的那一档抓。"""

    def capture(self, world, **rules):
        world.put(1)
        loop = start(world.plan, world, {"on_special": "capture", "raise_first": False, **rules})
        drive(loop, world)
        return loop

    def jobs(self, world):
        return [row[0] for row in world.log if isinstance(row, tuple)]

    def test_caught_in_the_tier_it_was_found_in(self):
        world = World(make_plan(n=2), catch=1.)
        loop = self.capture(world)
        self.assertEqual(([], 1, 5, 1), (world.asked, loop.run["caught"], world.tier, len(world.rounds)))
        self.assertLess(self.jobs(world).index("throw"), world.log.index(("set_tier", 5)), "只有最后收尾才调回去")
        self.assertEqual(1, sum("把握大约" in text for text in world.told), "两边的好处坏处说一次就够")

    def test_reminding_only_does_not_raise_either(self):
        world = World(make_plan(n=2))
        self.capture(world, on_special="remind")
        self.assertEqual((["yours"], []), (world.asked, world.rounds))
        self.assertEqual(1, sum("把握大约" in text for text in world.told))

    def test_raising_first_needs_good_odds_up_there(self):
        """选了先调高，可是高的那一档把握不够：照样不调，也不拿切档去问用户。"""
        world = World(make_plan(n=2), catch=1.)
        world.fair = False
        self.capture(world, raise_first=True)
        self.assertEqual(([], 1), (world.asked, len(world.rounds)))

    def test_one_that_shook_it_off(self):
        """没抓到、它还在：先脱战，走回去，看清它还在，再来一回。三回都不成就交给用户。"""
        world = World(make_plan(n=2), catch=0.)
        self.capture(world)
        self.assertEqual((["yours"], 3), (world.asked, len(world.rounds)))
        jobs = self.jobs(world)
        first = jobs.index("throw")
        self.assertEqual(["throw", "retreat", "go", "throw", "retreat", "go", "throw"], jobs[first:first + 7])
        self.assertEqual([], world.violations)

    def test_a_new_kind_waits_until_the_user_has_closed_its_page(self):
        """介绍页上有「一键放生」：软件不去关它，问过用户关好了，才接着往下走。"""
        for after, more in (("stop", 0), ("continue", 1)):
            world = World(make_plan(n=2), catch=1., answers={"page": None})             # 等测试自己来答
            world.new_kind = True
            loop = start(world.plan, world, {"on_special": "capture", "raise_first": False, "after": after})
            world.put(1)
            drive(loop, world, until=lambda: loop.question is not None and loop.question.key == "page")
            seen = len(world.log)
            self.assertIn("介绍那一页", loop.question.text)
            self.assertEqual(0, loop.run["caught"], "等他关好了再算")
            for _ in range(20):                     # 没回答之前什么都不做
                loop.step()
                world.advance(1.)
            self.assertEqual([], [row for row in world.log[seen:] if isinstance(row, tuple)])
            loop.reply("弄好了")
            drive(loop, world, until=lambda: loop.phase == "done" or len(world.asked) > 1 or loop.meter.visits > 3)
            self.assertEqual(1, loop.run["caught"])
            self.assertEqual(more, int(loop.phase != "done"), "说好抓完就停的，关好了就去收尾")

    def test_stopped_or_paused_in_the_middle_of_it(self):
        """抓到一半叫停：它还在，别当成抓完了，也别交给用户。停就去收尾；暂停的，点了继续再走回去看它还在不在。"""
        world = World(make_plan(n=2), catch=1.)
        world.put(1)
        loop = start(world.plan, world, {"on_special": "capture", "raise_first": False})
        world.interrupt = [loop.stop]
        drive(loop, world)
        self.assertEqual((["keep"], 1, 0), (world.asked, len(world.rounds), loop.run["caught"]))
        world = World(make_plan(n=2), catch=1.)
        world.put(1)
        loop = start(world.plan, world, {"on_special": "capture", "raise_first": False})
        world.interrupt = [loop.pause]
        drive(loop, world, until=lambda: loop.phase == "paused")
        self.assertEqual(0, loop.run["special"]["throws"], "这一回不算")
        loop.resume()
        drive(loop, world)
        self.assertEqual(([], 2, 1), (world.asked, len(world.rounds), loop.run["caught"]))

    def test_why_it_gave_up_reaches_the_user(self):
        world = World(make_plan(n=2))
        world.refuse.add("throw")
        self.capture(world)
        self.assertTrue(any("不行。这只" in text for text in world.told), world.told[-3:])


class SafetyTests(unittest.TestCase):
    def test_two_thousand_random_rounds(self):
        wrong, hidden, found = [], 0, 0
        for seed in range(2000):
            loop, world = one_round(seed)
            wrong += [(seed, v) for v in world.violations]
            if loop.phase != "done" or not settled(world):
                wrong.append((seed, loop.phase, world.told[-1]))
            hidden += world.hidden_hits > 0
            found += any("已经停手" in text for text in world.told)
        self.assertEqual(wrong, [])
        self.assertGreater(found, 1400)
        type(self).summary = (f"2000 轮，{found} 轮碰到特殊奇波：信号出来以后还打 0 次，档位没交代 0 次；"
                              f"信号还没出来时碰到过它的有 {hidden} 轮")


def long_run(plan, *, seed=1, visits=6000, kill_s=None, rate=None):
    """长跑很多圈：不调档，抓到就接着刷。返回 (流程, 出了几只)。"""
    world = World(plan, seed=seed, rate=rate, unsure=0., blink=0., kill_s=kill_s, catch=1., jitter=.2)
    world.per_strike = 1.
    ledger = {"raise": "vanished", "restore": {}}
    rules = dict(on_special="capture", after="continue", hours=1e9)
    loop = start(plan, world, rules, saved=dict(schema=1, ledger=ledger, run=None),
                 limits=Limits(beat=1., beat_go=5., beat_rest=30.))
    while loop.meter.visits < visits:
        world.advance(loop.step())
        answer(loop, world)
        if not loop.run["special"] and not loop.run["beside"]:       # 这里的概率放大了几十倍，一处同时出两只的特别多：留下的「今天不去」不能算进速度里
            loop.ledger["off"].clear()
    return loop, len(world.rounds)


class ForecastAgreesTests(unittest.TestCase):
    def test_expected_time_within_a_tenth(self):
        plan = make_plan(n=6, rate=.02)
        loop, caught = long_run(plan)
        self.assertGreater(caught, 250)
        luck = 3.5 / math.sqrt(caught)                          # 出几只全看运气：三四百只本来就会差出百分之五，差两倍也常有（换个随机数，没改过的也差一成一）
        self.assertAlmostEqual(plan.forecast.kills_per_hour / speed(loop), 1., delta=.03)          # 打得多快不看运气，要准
        self.assertAlmostEqual(3600 / plan.forecast.per_hour / (loop.meter.seconds / caught), 1., delta=luck)
        self.assertAlmostEqual(loop.meter.due / caught, 1., delta=luck)     # 账上「按概率该出几只」和真出的对得上

    def test_live_update_learns_the_real_speed(self):
        """实际打一只要的时间是估计的三倍：跑一段以后，预计时间跟着实测走。"""
        plan = make_plan(n=20, rate=.05)
        loop, caught = long_run(plan, visits=3000, kill_s=3 * PACE.kill_s)
        self.assertGreater(abs(plan.forecast.kills_per_hour / speed(loop) - 1.), .15)
        self.assertAlmostEqual(loop.forecast.kills_per_hour / speed(loop), 1., delta=.05)
        self.assertAlmostEqual(loop.forecast.mean_s / (loop.meter.seconds / caught), 1., delta=.1)


def speed(loop):
    return loop.meter.kills / loop.meter.seconds * 3600


def real_plan():
    """本机真数据里刷新点最多的那种奇波；没有数据返回 None。只打印数字，不写名字。"""
    from tests.test_hunt_plan import LEVEL_FILE, SPAWN_FILE, SPECIAL_FILE
    if not (SPAWN_FILE.is_file() and LEVEL_FILE.is_file()):
        return None
    rows = json.loads(SPAWN_FILE.read_text(encoding="utf-8"))
    spots = hp.spots_from(rows, json.loads(LEVEL_FILE.read_text(encoding="utf-8"))["rows"])
    rates, count = hp.load_rates(SPECIAL_FILE), Counter()
    for s in spots:
        if s.region == "xysg" and s.special and s.kind == "群落":
            count.update({code: n for code, n in s.members if rates.of(code)})
    return hp.build(spots, hp.Want((count.most_common(1)[0][0],), tier=1, daylight=True), rates, region="xysg",
                    keep_out=hp.boss_circles(rows, "xysg"), swept=True)


def table():
    """打印模拟结果表。"""
    print("每只的概率 | 几处×每处几只 | 预计平均 | 模拟平均 | 相差 | 预计每小时打 | 模拟每小时打 | 模拟里出了几只")
    for rate, n, members in ((.05, 3, 3), (.02, 6, 3), (.01, 10, 2)):
        plan = make_plan(n=n, members=members, rate=rate)
        loop, caught = long_run(plan, visits=9000)
        want, got = 3600 / plan.forecast.per_hour, loop.meter.seconds / caught
        print(f"{rate:.1%} | {len(plan.spots)}×{members} | {hp.span(want)} | {hp.span(got)} | {want / got - 1:+.1%} | "
              f"{plan.forecast.kills_per_hour:.0f} | {speed(loop):.0f} | {caught}")
    plan = real_plan()
    if plan:
        loop, caught = long_run(plan, visits=9000)
        want, got = 3600 / plan.forecast.per_hour, loop.meter.seconds / loop.meter.due
        print(f"本机真实概率（刷新点最多的一种，{len(plan.spots)} 处，模拟 {loop.meter.seconds / 3600:.0f} 小时）：预计 {hp.span(want)}一只，"
              f"按模拟里看过的只数折算 {hp.span(got)}一只，相差 {want / got - 1:+.1%}；每小时预计打 {plan.forecast.kills_per_hour:.0f} 只、"
              f"模拟 {speed(loop):.0f} 只；按概率该出 {loop.meter.due:.1f} 只，掷出来 {caught} 只；{plan.forecast.text()}")


if __name__ == "__main__":
    table() if "表" in sys.argv else unittest.main()
