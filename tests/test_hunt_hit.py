"""挨打就还手（docs/spec/hunt.md「挨打就还手」，主人 2026-12-30）。流程在模拟端口上跑，端口在假世界里跑，不碰游戏。

主人原话：「群落循环的时候还需要注意的事情，等待刷新或者别的，挨打了就要还击不然会死，除了特殊奇波（必须标出然后跑走或者捕捉）」。
"""
import logging
import unittest
import unittest.mock
from dataclasses import replace
from math import dist
from unittest.mock import patch

from src.kibo import hunt_loop
from src.kibo.channel import tier as tiers
from src.kibo.hunt_loop import HIT, UNSURE, Result
from src.tasks import hunt_hands
from tests import test_hunt_hands as bench
from tests.test_hunt_loop import World, drive, make_plan, start

BITTEN = "自己在掉血"


def setUpModule():
    logging.getLogger("src.kibo.hunt_loop").disabled = True


def tearDownModule():
    logging.getLogger("src.kibo.hunt_loop").disabled = False


class Bitten(World):
    """多一只追着人咬的：bite() 放出来，每两秒咬掉 3%。打够 left 秒就倒；传送走了它追不上；跑开（retreat）甩不掉。"""
    guards = True

    def __init__(self, plan, **more):
        super().__init__(plan, **{"unsure": 0., "blink": 0., **more})
        self.biter, self.fended, self.riled, self.his, self.parked, self.bites = None, [], 0, False, False, 0.
        self.tough = self.road = self.refuses = False        # tough：怎么打都不掉血；road：路上就挨打，做到一半说回来；refuses：打着的时候换不了等级
        self.harm = .03                                      # 一口咬掉几成血
        self.vague = False                                   # 挨着打，又看不清有没有特殊奇波

    def bite(self, left=2., kind=""):
        self.biter = dict(left=left, kind=kind, since=self.t)

    def advance(self, seconds):
        super().advance(seconds)
        if self.biter:
            self.bites += seconds
            while self.bites >= 2.:
                self.bites -= 2.
                self.hp = max(.02, self.hp - self.harm)

    def look(self):
        look = super().look()
        if not self.biter:
            return look
        more = dict(hit=BITTEN, fighting=True)
        if self.phase() == "guard":
            more.update(targets=None if self.tough and self.t - self.guarded > 8. else 1, why="打了一阵没掉血" if self.tough and self.t - self.guarded > 8. else "")
        if self.biter["kind"]:
            more.update(head=self.biter["kind"], place=self.here)
        if self.vague:
            more.update(minimap=UNSURE)
        return replace(look, **more)

    def phase(self):
        phase = self.loop.phase
        if phase == "guard" and getattr(self, "was", "") != "guard":
            self.guarded = self.t
        self.was = phase
        return phase

    def strike(self):
        if self.loop.phase != "guard":
            return super().strike()
        self.fended.append(self.t)
        if self.biter and self.biter["kind"]:
            self.violations.append((self.t, "咬人的那只"))
        if self.biter and not self.tough:
            self.biter["left"] -= .2
            if self.biter["left"] <= 0.:
                self.biter, self.fighting = None, False

    def poll(self):
        if self.job and self.biter and self.job[0] == "go" and self.road:
            self.job = None
            return Result(False, HIT, "挨打了")
        if self.job and self.biter and self.job[0] == "set_tier" and self.refuses and self.t >= self.job[2]:
            self.busy, self.job = self.busy + 1, None
            return Result(False, note=tiers.CHASED)
        return super().poll()

    def _do_retreat(self):
        if self.biter:
            return Result(False, "chased" if self.loop.run["special"] else HIT)
        return super()._do_retreat()

    def _do_escape(self, place):
        self.biter, self.parked = None, True
        return super()._do_escape(place)

    def _do_go(self, place, **more):
        self.parked = False
        return super()._do_go(place, **more)

    # ---- 挨打就还手要的几样 ----
    def whereabouts(self):
        return self.here

    def safe(self):
        return self.parked

    def his_turn(self):
        return self.his

    def rile(self):
        self.riled += 1

    def peek(self):
        return self.look()


class HitTests(unittest.TestCase):
    def begin(self, phase, n=3, rules=None, extra=lambda loop: True, **more):
        """推到 phase 那一步，再放一只追着咬的。"""
        world = Bitten(make_plan(n=n), **more)
        loop = world.loop = start(world.plan, world, rules)
        drive(loop, world, until=lambda: loop.phase == phase and extra(loop))
        self.assertEqual(phase, loop.phase)
        return world, loop

    def jobs(self, world, since=0):
        return [row[0] for row in world.log[since:] if isinstance(row, tuple)]

    def test_while_waiting_for_them_to_come_back(self):
        """站着等重生：当场还手，打掉了接着等，几时重生一秒都不变，也不算来过一回。"""
        world, loop = self.begin("rest", n=2)
        due, visits, at, kills = dict(loop.run["due"]), loop.meter.visits, world.t, loop.meter.kills
        world.bite()
        drive(loop, world, until=lambda: world.biter is None)
        self.assertLess(world.t - at, 6.)
        self.assertGreater(world.hp, .85)
        drive(loop, world, until=lambda: loop.phase != "guard")
        self.assertEqual(("rest", due, visits), (loop.phase, loop.run["due"], loop.meter.visits))
        self.assertNotIn("escape", self.jobs(world))
        self.assertNotIn("retreat", self.jobs(world))

    def test_in_every_step_that_stands_on_the_ground(self):
        """看等级、看标记、调等级、收拾完再看一眼：先还手，再接着做那一步。以前是干站着、先跑二十几秒，血还在掉（20261230_163218）。"""
        for phase in ("read", "marks", "lower"):
            world, loop = self.begin(phase)
            at = world.t
            world.bite()
            drive(loop, world, until=lambda: world.biter is None)
            with self.subTest(phase=phase):
                self.assertTrue(world.fended)
                self.assertLess(world.t - at, 6.)
                self.assertNotIn("retreat", self.jobs(world))
                drive(loop, world, until=lambda: loop.phase != "guard")
                self.assertEqual("read" if loop.tier is None else phase, loop.phase)
                drive(loop, world, until=lambda: loop.meter.visits)

    def test_on_the_way(self):
        """走去下一处，半路挨打：端口说一声，还了手再从头走这一程，不算没去成。"""
        world, loop = self.begin("travel", extra=lambda loop: loop.meter.visits == 1 and loop._doing is not None)
        spot, world.road = loop.spot.key, True
        world.bite()
        drive(loop, world, until=lambda: world.biter is None)
        self.assertTrue(world.fended)
        drive(loop, world, until=lambda: loop.meter.visits == 2)
        self.assertEqual((spot, 0), (loop.run["visited"][-1], loop._skips))

    def test_while_looking_for_them(self):
        """正转着找的时候挨打：不等看满两秒，当场打。"""
        world, loop = self.begin("watch")
        at = world.t
        world.bite()
        loop.step()
        self.assertEqual("fight", loop.phase)
        self.assertLess(world.t - at, 1.)
        loop.step()
        self.assertEqual(1, world.riled, "单子外的咬了人也还手")

    def test_the_last_ones_still_chasing(self):
        """这一处打完了正要走，还有一只追着：打掉再走，不先跑二十五秒（20261231_040905：跑了 25 秒，满血跑到三成）。"""
        world, loop = self.begin("fight")
        real = world.look
        world.look = lambda: replace(real(), fighting=True) if world.biter else real()
        drive(loop, world, until=lambda: loop.meter.kills == 2)
        drive(loop, world, until=lambda: loop.phase != "fight" or bool(world.bite(4.)) or loop.phase == "leave")
        drive(loop, world, until=lambda: loop.phase == "travel")
        self.assertTrue(world.fended)
        self.assertNotIn("escape", self.jobs(world))
        self.assertEqual(1, loop.meter.visits)

    def test_cannot_see_clearly_while_looking_for_them(self):
        """正转着找，挨着打又看不清是不是特殊的：一下不打，几秒就走开，不站满四十五秒。"""
        world, loop = self.begin("watch")
        world.vague, at = True, world.t
        world.bite()
        drive(loop, world, until=lambda: "escape" in self.jobs(world))
        self.assertEqual(([], []), (world.fended, world.strikes))
        self.assertLess(world.t - at, 10.)

    def test_too_tough_or_too_little_blood(self):
        """打不动的、血低于下限的：传送走，不硬拼，也不先跑一回。"""
        for tough, hp in ((True, 1.), (False, .3)):
            world, loop = self.begin("travel", extra=lambda loop: loop.meter.visits == 1 and loop._doing is None)
            world.tough, world.hp, at, before = tough, hp, world.t, len(world.log)
            world.bite(30.)
            drive(loop, world, until=lambda: "escape" in self.jobs(world, before))
            with self.subTest(tough=tough):
                self.assertLess(world.t - at, 15. if tough else 3.)
                self.assertNotIn("retreat", self.jobs(world, before))
                self.assertEqual(tough, bool(world.fended))
                drive(loop, world, until=lambda: loop.phase == ("travel" if tough else "paused"))
                self.assertIsNone(world.biter)
                self.assertTrue(world.parked, "停下叫人以前，人已经在安全的地方")

    def test_the_game_says_we_are_fighting(self):
        """游戏说正在打、换不了等级：先还手再换，不接着试两回（20261230_163218，两回 49 秒）。"""
        world, loop = self.begin("lower")
        world.refuses, real = True, world.look
        world.look = lambda: replace(real(), hit="", fighting=False) if world.biter and loop.phase != "guard" else real()         # 画面上看不出来，只有游戏说
        world.bite()
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual((1, 1), (world.busy, loop.tier))
        self.assertTrue(world.fended)
        self.assertNotIn("escape", self.jobs(world))

    def test_the_game_keeps_saying_so(self):
        """找不到是谁在打，游戏一直这么说：还手只一回，照旧传送走再调。"""
        world, loop = self.begin("lower")
        world.refuses, real = True, world.look
        world.look, world.harm = lambda: replace(real(), hit="", fighting=False, targets=0) if world.biter else real(), .001
        world.bite(1e9)
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual((1, 2), (self.jobs(world).count("escape"), world.busy))

    def test_nobody_else_is_fought(self):
        """画面说在打、旁边有血条，自己没挨打：照老样子，一步都不插。"""
        for phase in ("rest", "travel", "read", "lower", "marks"):
            world, loop = self.begin(phase, n=2)
            real = world.look
            world.look = lambda: replace(real(), fighting=True)
            seen = set()
            for _ in range(60):
                wait = loop.step()
                seen.add(loop.phase)
                world.advance(wait)
            with self.subTest(phase=phase):
                self.assertNotIn("guard", seen)
                self.assertFalse(world.fended)

    def test_nothing_changes_without_a_hit(self):
        """一下都没挨的一整趟，和关掉这一套的每一步、每一刻都一样，只有结束以前多停到安全的地方那一下。"""
        logs = []
        for on in (True, False):
            with patch.object(hunt_loop, "FIGHT_BACK", on):
                world = Bitten(make_plan(n=3), seed=3, unsure=.1, blink=.03)
                loop = world.loop = start(world.plan, world, dict(hours=.6))
                steps = []
                drive(loop, world, until=lambda: steps.append((round(world.t, 3), loop.phase)) or loop.phase == "clean")
                logs.append((steps, world.log))
        self.assertEqual(*logs)

    def test_switched_off(self):
        with patch.object(hunt_loop, "FIGHT_BACK", False):
            world, loop = self.begin("rest", n=2)
            world.bite()
            loop.step()
            self.assertEqual("watch", loop.phase, "老样子：当成重生了，去看一眼")

    # ---- 特殊奇波 ----

    def test_a_special_one_is_never_hit_back(self):
        """咬人的就是特殊奇波：一下都不打，记下位置、种类，走开，再叫人。"""
        for phase in ("rest", "travel", "read", "lower"):
            world, loop = self.begin(phase, n=2)
            world.bite(kind="闪光")
            here = world.here
            drive(loop, world, until=lambda: loop.question is not None)
            with self.subTest(phase=phase):
                self.assertEqual(([], []), (world.fended, world.violations))
                self.assertEqual("yours", loop.question.key)
                special = loop.run["special"]
                self.assertEqual("闪光", special["kind"])
                self.assertLess(dist(special["place"], here), 5.)
                self.assertTrue(world.parked, "跑不开就传送走，不停在它跟前叫人")
                self.assertIn("闪光", loop.question.text)

    def test_it_turns_up_while_we_fight_back(self):
        """还着手，头上写出了 SPECIAL：这一眼就停手。"""
        world, loop = self.begin("rest", n=2)
        world.bite(30.)
        drive(loop, world, until=lambda: len(world.fended) > 3)
        world.biter["kind"], n = "异色", len(world.fended)
        drive(loop, world, until=lambda: loop.question is not None)
        self.assertEqual((n, []), (len(world.fended), world.violations))

    def test_not_sure_means_no_hitting(self):
        """看不清是不是特殊的：一下都不打，几秒还看不清就走开。"""
        world, loop = self.begin("travel", extra=lambda loop: loop.meter.visits == 1 and loop._doing is None)
        world.vague, at = True, world.t
        world.bite()
        drive(loop, world, until=lambda: world.biter is None)
        self.assertEqual([], world.fended)
        self.assertLess(world.t - at, 60.)
        self.assertIn("escape", self.jobs(world))

    def test_beside_one_he_said_to_leave_alone(self):
        """答过「先不管它」的就在旁边，挨着打去调等级：不打，传送走再调（20261230_163218：满血耗到七成，等级还是没调成）。"""
        world, loop = self.begin("lower")
        loop.run["left"].append(list(world.here))
        world.bite()
        at = world.t
        drive(loop, world, until=lambda: "escape" in self.jobs(world))
        self.assertLess(world.t - at, 3.)
        self.assertEqual([], world.fended)
        drive(loop, world, until=lambda: loop.tier == 1)

    def test_beside_the_one_waiting_to_be_caught(self):
        """正等着处理的那只旁边挨打：先跑开一回，还挨打就传送走。只提醒的在安全的地方叫他；要抓的回去再试一回。"""
        for mode, back in (("remind", 0), ("capture", 1)):
            world = Bitten(make_plan(n=2), catch=1.)
            world.answers["yours"] = None
            loop = world.loop = start(world.plan, world, dict(on_special=mode, tiers=False))
            drive(loop, world, until=lambda: loop.phase == "rest")
            world.put(loop.run["index"], "星彩")
            drive(loop, world, until=lambda: loop.phase == "return")
            before = len(world.log)
            world.bite(1e9)
            drive(loop, world, until=lambda: loop.question is not None or loop.run["caught"])
            with self.subTest(mode=mode):
                self.assertEqual(([], 1), (world.fended, self.jobs(world, before).count("escape")))
                self.assertEqual(back, loop.run["caught"])
                if mode == "remind":
                    self.assertTrue(world.parked)
                    self.assertIn("人先传送走了", loop.question.text)

    # ---- 停着的时候 ----

    def asking(self, **more):
        world = Bitten(make_plan(n=2), answers={"sweep": None})
        loop = world.loop = start(world.plan, world, dict(swept=None, **more))
        drive(loop, world, until=lambda: loop.question is not None)
        return world, loop

    def test_while_a_question_is_open(self):
        """问着他的时候挨打：打掉，那一问原样挂着，答案照收。"""
        world, loop = self.asking()
        question, at = loop.question, world.t
        world.bite()
        drive(loop, world, until=lambda: world.biter is None)
        self.assertLess(world.t - at, 10.)
        self.assertTrue(world.fended)
        self.assertIs(question, loop.question)
        self.assertEqual(1, world.asked.count("sweep"), "不重新弹一回")
        self.assertTrue(loop.reply("不扫了，直接刷"))
        drive(loop, world, until=lambda: loop.meter.visits)

    def test_he_is_playing_himself(self):
        """问着他，他自己正操作着：不和他抢，只说一声。"""
        world, loop = self.asking()
        world.his = True
        world.bite(1e9)
        for _ in range(30):
            world.advance(loop.step())
        self.assertEqual(("ask", []), (loop.phase, world.fended))
        self.assertIn("角色在挨打", loop.alarm)
        world.biter = None
        for _ in range(10):
            world.advance(loop.step())
        self.assertEqual("", loop.alarm)

    def hold(self, own):
        world, loop = self.begin("travel", extra=lambda loop: loop.meter.visits == 1 and loop._doing is None)
        if own:
            loop.pause()
            loop.step()
        else:
            loop._pause("血量低于 35%，先停下。补好血再点继续")
        self.assertEqual("paused", loop.phase)
        return world, loop

    def test_his_own_pause_is_left_alone(self):
        """他自己按的暂停：一下都不动，只在状态里说一句。"""
        world, loop = self.hold(True)
        world.bite(1e9)
        for _ in range(40):
            self.assertFalse(loop.mind())
            self.assertEqual(1., loop.step())
            world.advance(.3)
        self.assertEqual([], world.fended)
        self.assertIn("角色在挨打", loop.message)
        self.assertTrue(loop.waiting)
        world.biter = None
        for _ in range(20):
            loop.mind()
            world.advance(.3)
        self.assertNotIn("角色在挨打", loop.message)

    def test_a_pause_of_our_own_fights_back(self):
        """软件自己停下来等人的：停着又挨打，还手，打完照样停着等，说的话不变。"""
        world, loop = self.hold(False)
        said = loop.message
        world.bite()
        for _ in range(40):
            if loop.mind():
                break
            world.advance(.3)
        loop.step()
        drive(loop, world, until=lambda: loop.phase == "paused")
        self.assertTrue(world.fended)
        self.assertIsNone(world.biter)
        self.assertEqual((said, True), (loop.message, loop.waiting))

    def test_a_page_in_the_way(self):
        """有个页面关不掉，人还在挨打：传送走，不停在那里等人。"""
        world, loop = self.begin("travel", extra=lambda loop: loop.meter.visits == 1 and loop._doing is None)
        world.bite(1e9)
        loop.step()
        world.scene = "popup"
        world.refuse.add("dismiss")
        escape = world._do_escape
        world._do_escape = lambda place: (setattr(world, "scene", "world"), setattr(world, "hp", 1.), escape(place))[2]
        drive(loop, world, until=lambda: "escape" in self.jobs(world))
        drive(loop, world, until=lambda: loop.meter.visits == 2)

    # ---- 停止、结束 ----

    def test_stop_works_any_time(self):
        """还着手的时候点停止：马上不挥了，传送走，等级调回去，停在安全的地方。"""
        world, loop = self.begin("rest", n=2)
        world.bite(1e9)
        drive(loop, world, until=lambda: len(world.fended) > 2)
        loop.stop()
        n, at = len(world.fended), world.t
        drive(loop, world)
        self.assertEqual((n, 5, None, True), (len(world.fended), world.tier, world.biter, world.parked))
        self.assertLess(world.t - at, 100.)
        self.assertIn("已经传送到别处", world.told[-1])

    def test_let_go_works_any_time(self):
        world, loop = self.begin("rest", n=2)
        world.bite(1e9)
        drive(loop, world, until=lambda: len(world.fended) > 2)
        loop.stop()
        loop.stop()
        n, log = len(world.fended), len(world.log)
        loop.step()
        self.assertEqual(("done", n), (loop.phase, len(world.fended)))
        self.assertEqual([], self.jobs(world, log))

    def test_a_pause_while_fighting_back(self):
        """还着手的时候他按了暂停：马上停手，之后挨打也不动。"""
        world, loop = self.begin("rest", n=2)
        world.bite(1e9)
        drive(loop, world, until=lambda: len(world.fended) > 2)
        loop.pause()
        n = len(world.fended)
        for _ in range(20):
            self.assertFalse(loop.mind())
            loop.step()
            world.advance(.5)
        self.assertEqual(("paused", n), (loop.phase, len(world.fended)))
        world.biter = None
        loop.resume()
        drive(loop, world, until=lambda: loop.meter.visits == 3)

    def test_the_end_is_somewhere_safe(self):
        """到时间了，好好结束：站在它们会重生的地方不算完，停到安全的地方再结束。已经安全的、还没开打的不动他。"""
        world, loop = self.begin("travel", rules=dict(hours=.05), extra=lambda loop: loop.meter.seconds >= .05 * 3600.)
        self.assertFalse(world.parked)
        drive(loop, world)
        self.assertEqual((True, 5), (world.parked, world.tier))
        world, loop = self.begin("travel", rules=dict(hours=.05), extra=lambda loop: loop.meter.seconds >= .05 * 3600.)
        world.parked = True
        drive(loop, world)
        self.assertNotIn("escape", self.jobs(world))
        world, loop = self.begin("read")
        loop.stop()
        drive(loop, world)
        self.assertNotIn("escape", self.jobs(world))

    def test_could_not_get_away_at_the_end(self):
        world, loop = self.begin("rest", n=2)
        world.refuse.add("escape")
        world.bite(1e9)
        loop.stop()
        at = world.t
        drive(loop, world)
        self.assertLess(world.t - at, 300.)
        self.assertIn("没能走开", world.told[-1])

    def test_it_never_goes_round_in_circles(self):
        """打不掉、走不开、怎么都甩不掉的：几分钟内一定停下来，照实说。"""
        world, loop = self.begin("travel", extra=lambda loop: loop.meter.visits == 1 and loop._doing is None)
        world.refuse.add("escape")
        world.tough, at = True, world.t
        world.bite(1e9)
        drive(loop, world)
        self.assertLess(world.t - at, 400.)


class Field(bench.World):
    """精英会咬人：贴着人，每 every 秒掉 harm 个百分点。别的怪不还手。"""

    def __init__(self, **more):
        super().__init__(**{"respawn": 200., **more})
        self.harm, self.every, self.since, self.bitten = 3, 2., 0., []

    def advance(self, seconds):
        for _ in range(max(1, round(seconds / .1))):
            super().advance(seconds / max(1, round(seconds / .1)))
            near = [m for m in self.living() if m.elite and dist(m.at, self.at) <= 3.] if not self.mounted else []
            self.since = self.since + seconds / max(1, round(seconds / .1)) if near else 0.
            if self.since >= self.every:
                self.since = 0.
                self.hp = tuple(max(1, hp - self.harm) if k == self.who - 1 else hp for k, hp in enumerate(self.hp))
                self.bitten.append(self.t)

    def elite(self, away=6., kind="", name=bench.OTHER):
        mob = bench.Mob(self.ahead(away), kind, name, elite=True)
        self.mobs[self.key_here()].append(mob)
        return mob

    def observe(self, region, x, y, edge, **more):
        self.told_marks.append((region, self.data.world(x, y), more))


class PortTests(bench.Bench):
    """真的端口、真的打法，假世界里有一只精英贴着人咬。"""

    def begin(self, world=None, **more):
        self.enterContext(patch.object(hunt_hands, "his_turn", lambda own, within: self.playing))
        self.playing = False
        return super().begin(world or Field(), **more)

    def resting(self, **more):
        port, loop = self.begin(**more)
        self.go(lambda: loop.phase == "rest")
        self.world.advance(3.)
        return port, loop

    def test_an_elite_bites_while_we_wait(self):
        """等重生的时候一只单子外的精英贴上来咬：打掉它，接着等，几时重生不变，人还在原来那一带。"""
        port, loop = self.resting()
        due, at, mob, seen = dict(loop.run["due"]), self.world.at, self.world.elite(), set()
        self.go(lambda: seen.add(loop.phase) or mob.hp <= 0., 40.)
        self.assertNotIn("leave", seen)
        self.assertGreater(self.world.hp[0], 60)
        self.go(lambda: loop.phase == "rest", 15.)
        self.assertEqual(due, loop.run["due"])
        self.assertLess(dist(at, self.world.at), 20.)
        self.assertEqual([], self.world.violations)

    def test_it_stands_beside_us_and_does_nothing(self):
        """旁边有一只顶着血条的精英（别人在打、只是路过），没咬我：不为它插一步还手。"""
        port, loop = self.resting()
        self.world.harm, seen = 0, set()
        self.world.elite()
        ends = self.world.t + 40.
        self.go(lambda: seen.add(loop.phase) or self.world.t > ends, 60.)
        self.assertNotIn("guard", seen)

    def test_the_one_biting_is_special(self):
        """咬人的头上写着 SPECIAL：一刀不挥，标到地图上（和跑图标点同一份），走开再叫人。"""
        port, loop = self.resting()
        self.world.answers["yours"], here, special = None, self.world.at, bench.Eyes.special
        self.enterContext(patch.object(bench.Eyes, "special", lambda eyes, frame, one: (got := special(eyes, frame, one)) and bench.hud.Sign(.7, got[1], 40, 40, .1, True)))          # 看清楚了的
        self.world.lag = 1e9                                # 打起来以后图标不亮
        self.world.elite(kind="闪光", name=bench.NAME).shown = self.world.t
        before = len(self.world.fought)
        self.go(lambda: loop.question is not None, 200.)
        self.assertEqual((before, []), (len(self.world.fought), self.world.violations))
        self.assertEqual("yours", loop.question.key)
        region, place, more = self.world.told_marks[0]
        self.assertEqual("xysg", region)
        self.assertLess(dist(place, here), 40.)
        self.assertEqual("特殊", loop.run["special"]["kind"])
        ends = self.world.t + 90.
        self.go(lambda: self.world.t > ends, 120.)          # 回到它旁边叫人，等着的时候它又咬上来：传送走，那一问原样挂着
        self.assertEqual(("ask", "yours", before), (loop.phase, loop.question.key, len(self.world.fought)))
        self.assertTrue(port.safe() or not self.world.bitten or self.world.bitten[-1] < self.world.t - 20.)
        self.assertGreater(self.world.hp[0], 50)

    def test_the_mark_goes_into_the_same_book_as_a_map_run(self):
        """真的标记簿收得下：地图上看得到，位置就是人站的地方。写过一条的不再写第二条；没看清楚的不写。位置是照人推的，不算近处看准过：不拿它去对刷新点。"""
        from src.kibo.kibo_marks import KiboMarks, is_confirmed
        port, loop = self.resting()
        book = port.marks = KiboMarks(self.folder / "marks.json", snapper=lambda *a, **k: {})
        port.sentry.words.append(self.world.t)
        for faint, count in ((True, 0), (False, 1), (False, 1)):
            got = port._mark_here(hunt_hands.Look(port.now(), head="特殊", faint=faint))
            with self.subTest(faint=faint):
                self.assertEqual(count, len(book.marks("xysg")))
        self.assertTrue(is_confirmed(book.marks("xysg")[0]))
        self.assertTrue(got.rough)
        for at in (got.place, [(one["x"], one["z"]) for one in port._today(include_suspect=True)][0]):
            self.assertLess(dist(at, self.world.at), 1.)

    def test_bitten_on_the_run(self):
        """跑去下一处的半路上挨咬：停下来打掉，再接着跑，不算没去成。"""
        port, loop, world = self.running()
        world.harm, world.every, seen = 4, .8, []
        mob = world.elite(3.)
        spot = world.plan.spots[1]
        self.assertEqual(hunt_hands.STRUCK, port._beside(spot.where, spot.key))
        self.assertIsNone(world.walking)
        self.assertGreater(min(dist(world.at, at[:2]) for at in spot.stands), 15., "还没跑到就停下来了")
        got = port._go(spot.where, spot.key)
        self.assertEqual((False, HIT), (got.ok, got.value))
        loop.phase, loop.run["index"], loop._checked = "travel", 1, True
        loop.tier = loop.low = loop.high = 1
        self.go(lambda: seen.append(loop.phase) or mob.hp <= 0., 60.)
        self.assertIn("guard", seen)
        self.go(lambda: loop.meter.visits == 1, 120.)
        self.assertEqual((0, []), (loop._skips, world.flown))

    def test_the_mount_does_not_come_while_it_bites(self):
        """打着的时候坐骑召不出来：以前召了几回都没成就整趟停了。先还手，再从头走这一程；真没有谁在打的照旧停下来说。"""
        for bitten in (True, False):
            port, loop = self.resting()
            world, loop.phase = self.world, "travel"
            if bitten:
                world.harm, world.every = 4, .8
                world.elite(1.)
            port.fly, began = unittest.mock.Mock(side_effect=hunt_hands.LaunchPaused("召唤坐骑都没成功。")), world.t
            spot = world.plan.spots[1 - loop.run["index"]]
            got = port._go(spot.where, spot.key)
            with self.subTest(bitten=bitten):
                self.assertEqual((False, HIT if bitten else None), (got.ok, got.value))
                self.assertEqual(0 if bitten else 1, loop._quit)
                self.assertLess(world.t - began, 12.)

    def test_bitten_while_a_question_is_open(self):
        """真的端口：问着他的时候一只精英来咬，打掉它，那一问还挂着，「等你回答」那一条也还在；他答了照走。"""
        port, loop = self.begin(anyway=False)
        self.world.answers["sweep"], self.world.mounted, self.world.z = None, False, 10.
        self.go(lambda: loop.question is not None)
        mob, question = self.world.elite(1.), loop.question
        self.go(lambda: mob.hp <= 0. and loop.phase == "ask", 60.)
        self.assertIs(question, loop.question)
        self.assertTrue(self.task.info["等你回答"])
        self.world.answers["sweep"] = "不扫了，直接刷"
        self.go(lambda: loop.meter.visits, 600.)
        self.assertEqual("", self.task.info["等你回答"])

    def running(self):
        """两群隔着五十米，前一群刚打完，正要跑去后一群。"""
        self.enterContext(patch.object(hunt_hands, "ON_FOOT", True))
        port, loop = self.begin(Field(gap=50.))
        world = self.world
        world.mounted, world.z, world.yaw, world.face, world.at = False, 10., 0., 0., (-50., 0.)
        self.task._hold_forward = lambda on: setattr(world, "walking", 0. if on else None)
        self.wings.turn = lambda degrees: setattr(world, "yaw", (world.yaw + degrees) % 360)
        for mob in world.mobs[world.plan.spots[0].key]:
            mob.hp = 0.
        return port, loop, world

    def test_looking_at_the_blood_costs_no_time(self):
        """跑着的时候顺手看一眼血，花的工夫算在本来就要歇的那一下里：看不看，跑完用的时间一样。"""
        took = []
        for on in (True, False):
            port, loop, world = self.running()
            spot, began = world.plan.spots[1], world.t
            with patch.object(hunt_loop, "FIGHT_BACK", on):
                self.assertEqual("", port._beside(spot.where, spot.key))
            took.append(world.t - began)
        self.assertAlmostEqual(*took, delta=.11)

    def test_landing_hard_is_not_a_bite(self):
        port, loop = self.resting()
        port.off_at = self.world.t
        self.world.hp = (80, 100, 100)
        seen = set()
        self.go(lambda: seen.add(loop.phase) or self.world.t > port.off_at + 8., 30.)
        self.assertEqual({"rest"}, seen)

    def test_his_own_pause(self):
        """他自己按的暂停：借定位那条线的画面看着，只说一声，一个键都不按。"""
        port, loop = self.resting()
        mob = self.world.elite(1.)
        self.task.pause()
        keys, alarms = len(self.task.taps), []
        ends = self.world.t + 30.

        def tick():
            alarms.append(loop.alarm)
            if self.world.t > ends:
                self.task.unpause()
        self.world.on_tick = tick
        with patch("src.kibo.map_service.latest", lambda within: self.world.frame()):
            hunt_hands._wait(self.task, loop)
        self.assertIn("角色在挨打，快去看一眼", alarms)
        self.assertEqual((100., keys), (mob.hp, len(self.task.taps)))
        self.assertFalse(any(hand.held for hand in self.world.hands_up))

    def test_a_pause_of_our_own(self):
        """软件自己停下来等人的，停着又挨咬：放开暂停，打掉，再停下来等。他正自己操作着的不动。"""
        for playing in (False, True):
            port, loop = self.resting()
            loop._pause("血量低于 35%，先停下。补好血再点继续")
            self.task.pause()
            self.playing, mob, ends = playing, self.world.elite(1.), self.world.t + 60.
            self.world.on_tick = lambda: self.world.t > ends and self.task.paused and self.task.unpause()
            with patch("src.kibo.map_service.latest", lambda within: self.world.frame()), self.subTest(playing=playing):
                hunt_hands._wait(self.task, loop)
                if playing:
                    self.assertEqual(100., mob.hp)
                    continue
                self.assertLess(self.world.t, ends - 30.)
                self.world.on_tick = lambda: None
                loop.step()
                self.go(lambda: loop.phase == "paused", 40.)
                self.assertLessEqual(mob.hp, 0.)
                self.assertTrue(loop.waiting)
                self.assertIn("血量低于", loop.message)

    def test_running_away_stops_when_bitten(self):
        """跑开的时候还在挨咬：不跑满二十五秒。普通的由流程回头打（HIT），旁边有特殊奇波的照旧说有谁追着。"""
        for special, value, most in ((None, HIT, 8.), (dict(place=[0., 0.]), hunt_hands.CHASED, 14.)):
            port, loop = self.resting()
            loop.phase, mob, began = "leave", self.world.elite(1.), self.world.t
            loop.run["special"] = special
            self.world.on_tick = lambda: setattr(mob, "at", self.world.at)          # 甩不掉
            got = port._retreat()
            with self.subTest(special=bool(special)):
                self.assertEqual((False, value), (got.ok, got.value))
                self.assertLess(self.world.t - began, most)
            loop.run["special"] = None

    def test_what_counts_as_safe(self):
        port, loop = self.resting()
        self.assertFalse(port.safe(), "站在它们会重生的地方")
        port.land = replace(port.land, ports=((0., 300.),))
        self.world.at = 5., 300.
        self.assertTrue(port.safe())
        self.world.at = 5., 340.
        self.assertFalse(port.safe())
        self.world.mounted, port.off_at = True, -1e9
        self.assertTrue(port.safe())

    def test_the_end(self):
        """到时间了：停在天上、传送点旁边，不停在它们会重生的地方。"""
        port, loop = self.begin(hours=.02)
        self.go()
        self.assertEqual("done", loop.phase)
        self.assertTrue(port.safe())
        self.assertIn("没有奇波追的地方", loop.message)


if __name__ == "__main__":
    unittest.main()
