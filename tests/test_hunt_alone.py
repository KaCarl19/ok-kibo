"""没人看着也接着打（docs/spec/hunt.md「没人看着也接着打」）：血少了自己传送回满，全队倒下自己复苏，问了没人答照最稳的办。

流程在模拟端口上跑，不碰游戏。端口那几样在 tests.test_hunt_alone_hands，那一屏怎么认、怎么点在 tests.test_stand_up。
"""
import logging
import unittest
from dataclasses import replace
from math import dist
from unittest.mock import patch

from src.kibo import hunt_loop
from src.kibo.hunt_loop import HEAL_S, IDLE_S, LEVEL_SAYS, NOBODY, TIERS, Result
from tests.test_hunt_hit import Bitten
from tests.test_hunt_loop import drive, make_plan, start

PORT = -900., -900.


def setUpModule():
    logging.getLogger("src.kibo.hunt_loop").disabled = True


def tearDownModule():
    logging.getLogger("src.kibo.hunt_loop").disabled = False


class Nurse(Bitten):
    """会传送到传送点回血、会自己复苏的端口。near：他是不是在看着；dry：传送了血也不回；deaf：「复苏」点不动。"""
    heals = True

    def __init__(self, plan, **more):
        super().__init__(plan, **more)
        self.near, self.dry, self.deaf, self.asked_him, self.healed_at = False, False, False, 0, []
        self.stumbles, self.riding = [], False               # stumbles：复苏半路断了几回，各写什么；riding：骑着，看不到血

    def attended(self, within):
        self.asked_him += 1
        self.within = within
        return self.near

    def start(self, name, **args):
        if name != "heal":
            return super().start(name, **args)
        self.log.append((name, *args.values()))
        self.job, self.switching = (name, args, self.t + 20.), False

    def _do_heal(self, place):
        self.riding = False
        self.here, self.fighting, self.biter = PORT, False, None
        self.healed_at.append(self.t)
        self.hp = self.hp if self.dry else 1.
        return Result(True)

    def _do_revive(self):
        if self.stumbles:
            return self.stumbles.pop(0)()
        return Result(False, hunt_loop.FIRM, "点了 2 次「复苏」都没有反应") if self.deaf else super()._do_revive()

    def _do_escape(self, place):
        self.riding = True                                   # 骑着坐骑停在天上
        return super()._do_escape(place)

    def look(self):
        look = super().look()
        return replace(look, hp=None) if self.riding and self.loop.phase == "heal" else look


class Case(unittest.TestCase):
    def begin(self, phase="fight", n=6, rules=None, extra=lambda loop: True, **more):
        world = Nurse(make_plan(n=n), **more)
        loop = world.loop = start(world.plan, world, {"low": 3, "high": None, "after": "continue", **(rules or {})})
        if phase:
            drive(loop, world, until=lambda: loop.phase == phase and extra(loop))
        return world, loop

    def jobs(self, world, since=0):
        return [row[0] for row in world.log[since:] if isinstance(row, tuple)]

    def bleed(self, loop, world, hp=.2):
        """打着打着血少了，一直到又接着做。返回是在哪一处。"""
        drive(loop, world, until=lambda: loop.phase == "fight")
        key, world.hp = loop.spot.key, hp
        drive(loop, world, until=lambda: loop.phase == "heal")
        drive(loop, world, until=lambda: loop.phase != "heal")
        return key

    def fall(self, loop, world):
        """打着打着三位都倒下了。返回是在哪一处。"""
        drive(loop, world, until=lambda: loop.phase == "fight")
        key, world.hp, world.scene = loop.spot.key, 0., "down"
        drive(loop, world, until=lambda: world.scene == "world" or loop.phase == "done")
        if loop.phase != "done":
            loop.step()
        return key


class BloodTests(Case):
    def test_it_goes_to_a_teleport_point_and_on_to_the_next_place(self):
        """血少了：传送到传送点，看着血回满，去下一处。不停下来等人，也不算没打成。"""
        world, loop = self.begin()
        spot, blows = loop.spot.key, len(world.strikes)
        world.hp, at = .2, world.t
        drive(loop, world, until=lambda: loop.phase in ("travel", "paused"))
        self.assertEqual("travel", loop.phase)
        self.assertEqual((1, 0), (self.jobs(world).count("heal"), self.jobs(world).count("escape")))
        self.assertEqual(blows, len(world.strikes), "血少了一刀都不再挥")
        self.assertLess(world.t - at, 60.)
        self.assertNotEqual(spot, loop.spot.key)
        self.assertTrue(any("血不多了" in text for text in world.told))
        self.assertTrue(any("血回满了" in text for text in world.told))
        drive(loop, world, until=lambda: loop.meter.visits >= 2)
        self.assertEqual((0, 0, 3), (loop._skips, loop._weak, world.tier))
        loop.stop()
        drive(loop, world)
        self.assertIn("血不多了 1 回，都先传送回血再接着打", loop.message)
        self.assertEqual(5, world.tier)

    def test_in_every_step(self):
        """站着等、正在找、正要走、去的路上、看等级的时候：一样自己回血，回来接着做那一步。"""
        for phase in ("rest", "watch", "travel", "read", "lower"):
            world, loop = self.begin(phase, n=2, extra=(lambda loop: loop._doing is None) if phase == "travel" else lambda loop: True)
            world.hp = .2
            world.bite(1e9)
            drive(loop, world, until=lambda: "heal" in self.jobs(world) and loop.phase not in ("heal", "leave"))
            with self.subTest(phase=phase):
                self.assertEqual((1., []), (world.hp, world.fended))
                self.assertNotIn("paused", (loop.phase,))
                self.assertEqual(1, loop.run["healed"])
                drive(loop, world, until=lambda: loop.meter.visits >= 2)

    def test_full_means_read_twice(self):
        """八成以上连着读到两眼才算；中间又低下去的从头数。"""
        world, loop = self.begin()
        world.dry, world.hp = True, .2
        drive(loop, world, until=lambda: loop.phase == "heal")
        reads = iter((.9, .5, .79, .85, None, .95))
        got, real = [], world.look

        def look():
            hp = next(reads, "end")
            got.append(hp)
            return replace(real(), hp=1. if hp == "end" else hp)
        world.look = look
        drive(loop, world, until=lambda: loop.phase != "heal")
        self.assertEqual([.9, .5, .79, .85, None, .95], got)

    def test_one_wrong_look_is_not_low_blood(self):
        world, loop = self.begin()
        world.hp = .2
        loop.step()
        world.hp = 1.
        drive(loop, world, until=lambda: loop.meter.visits)
        self.assertNotIn("heal", self.jobs(world))

    def test_it_does_not_come_back(self):
        """传送了血也不回：等满一分钟，世界等级调低一级，接着打；结束的时候调回原来的。"""
        world, loop = self.begin()
        world.dry, world.hp = True, .2
        drive(loop, world, until=lambda: loop.phase == "heal")
        at = world.t
        drive(loop, world, until=lambda: loop.phase != "heal")
        self.assertAlmostEqual(HEAL_S, world.t - at, delta=6.)
        world.dry, world.hp = False, 1.
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual((2, 2), (world.tier, loop.low))
        self.assertIn(f"{LEVEL_SAYS}血一直没有回满，打着太吃力，世界等级调低到「{TIERS[1]}」接着打", world.told)
        drive(loop, world, until=lambda: loop.meter.kills)
        loop.stop()
        drive(loop, world)
        self.assertEqual(5, world.tier)
        self.assertIn(f"世界等级调低到「{TIERS[1]}」", loop.message)

    def test_three_times_in_twenty_minutes(self):
        world, loop = self.begin()
        for _ in range(2):
            self.bleed(loop, world)
        self.assertEqual(3, loop.low)
        self.bleed(loop, world)
        self.assertEqual((2, []), (loop.low, loop.run["lows"]), "调低一级，从头数")
        self.assertFalse(loop.run["spent"])

    def test_far_apart_they_do_not_add_up(self):
        world, loop = self.begin()
        for _ in range(4):
            self.bleed(loop, world)
            loop.run["lows"] = [at - 700. for at in loop.run["lows"]]
        self.assertEqual(3, loop.low)

    def test_at_the_lowest_level_that_place_is_left_out(self):
        """已经最低的：那一处今天不去。放下三处就收尾，说清楚，世界等级调回去。"""
        for rules in (dict(low=1), dict(low=None, tiers=False)):
            world, loop = self.begin(rules=rules)
            world.dry, spent = True, []
            for _ in range(3):
                drive(loop, world, until=lambda: loop.phase in ("fight", "clean"))
                world.dry = True
                spent.append(self.bleed(loop, world))
                world.hp = 1.
            drive(loop, world)
            with self.subTest(rules=rules):
                self.assertEqual((3, 3), (len(set(spent)), len(spent)), "放下的那几处没有再去")
                self.assertIn("都打不过，今天先不去了", loop.message)
                self.assertEqual("done", loop.phase)
                self.assertEqual(5, world.tier)

    def test_the_lowest_step_that_still_has_what_he_wants(self):
        """不调到单子上有的奇波不出现的那一级以下；只调到看得见、能选的那几级。"""
        world, loop = self.begin()
        loop.plan = replace(loop.plan, min_tier=3)
        self.assertEqual("", loop._soften(loop.spot.key, "试试"))
        self.assertEqual((3, [loop.spot.key]), (loop.low, loop.run["spent"]))
        world, loop = self.begin(options=(1, 3, 4, 5))
        loop._soften(loop.spot.key, "试试")
        self.assertEqual(1, loop.low)

    def test_all_places_left_out(self):
        """一共就两处，两处都打不过：说清楚，不说成都在山洞里。"""
        world, loop = self.begin(n=2, rules=dict(low=1))
        world.dry = True
        for _ in range(2):
            self.bleed(loop, world)
            world.hp = 1.
        drive(loop, world)
        self.assertIn("都打不过，今天先不去了", loop.message)
        self.assertNotIn("山洞", loop.message)

    def test_bitten_while_waiting_for_the_blood(self):
        """站在传送点等血，又有谁来咬：再传送一回；不会没完没了。"""
        world, loop = self.begin()
        world.dry, world.hp = True, .2
        drive(loop, world, until=lambda: loop.phase == "heal" and "heal" in self.jobs(world))
        at, real = world.t, world._do_heal
        world.bite(1e9)

        def again(place):
            got = real(place)
            world.bite(1e9)                                  # 传到哪里都有谁跟着咬
            return got
        world._do_heal = again
        drive(loop, world, until=lambda: loop.low == 2)
        self.assertLess(world.t - at, 4 * HEAL_S)
        self.assertEqual([], world.fended)

    def test_he_pauses_or_stops_it(self):
        """回着血的时候他按暂停、停止：下一步就照办。"""
        world, loop = self.begin()
        world.hp = .2
        drive(loop, world, until=lambda: loop.phase == "heal")
        loop.pause()
        loop.step()
        self.assertEqual(("paused", True), (loop.phase, loop.waiting))
        count = len(world.log)
        for _ in range(20):
            loop.step()
            world.advance(1.)
        self.assertEqual(count, len(world.log))
        loop.resume()
        drive(loop, world, until=lambda: loop.meter.visits)
        world.hp = .2
        drive(loop, world, until=lambda: loop.phase == "heal")
        loop.stop()
        loop.step()
        self.assertEqual("clean", loop.phase)
        drive(loop, world)
        self.assertEqual(5, world.tier)

    def test_his_pause_does_not_lose_the_blood(self):
        """正要回血、正要走开的时候他按了一下暂停，马上又继续：回血这件事还记着，先看一眼血，低的先回满。同一次受伤只数一回，下一处不会白白跳过。"""
        for phase in ("heal", "leave"):
            world, loop = self.begin()
            world.hp, world.dry = .2, True                   # 传送过了，血还没读到回满
            drive(loop, world, until=lambda: loop.phase == phase)
            goal, count = loop.spot.key, self.jobs(world).count("heal")
            loop.pause()
            loop.step()
            self.assertEqual("paused", loop.phase)
            world.dry = False
            loop.resume()
            drive(loop, world, until=lambda: loop.phase == "fight")
            with self.subTest(phase=phase):
                self.assertEqual((1, 1, 1.), (loop.run["healed"], len(loop.run["lows"]), world.hp))
                self.assertEqual((goal, count + 1), (loop.spot.key, self.jobs(world).count("heal")))
        world, loop = self.begin()                           # 停着的时候他自己吃药补满了：不用再传送
        world.hp, world.dry = .2, True
        drive(loop, world, until=lambda: loop.phase == "heal")
        loop.pause()
        loop.step()
        world.hp = 1.
        loop.resume()
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual(1, self.jobs(world).count("heal"), "暂停以前传送过一回，那以后没有")

    def test_the_blood_could_not_be_read(self):
        """一分钟里一眼血都没读到，不等于没回满：不调低，不放下那一处，说没看清，接着打。"""
        world, loop = self.begin()
        world.hp, real = .2, world.look
        world.look = lambda: replace(real(), hp=None) if loop.phase == "heal" else real()
        drive(loop, world, until=lambda: loop.phase == "heal")
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual((3, 0, []), (loop.low, loop.run["cap"], loop.run["spent"]))
        self.assertTrue(any("没看清血满没满" in text for text in world.told))
        self.assertFalse(any("没有回满" in text for text in world.told))

    def test_bitten_again_and_the_last_fight_failed(self):
        """站在传送点又挨咬，半分钟内刚有过没打成的：换一个传送点站着，不是骑到天上去——骑着看不到血，只能干等一分钟，白白调低一级。"""
        world, loop = self.begin()
        world.hp = .2
        drive(loop, world, until=lambda: loop.phase == "heal")
        world.hp, loop._fed_at, at = 1., world.t, world.t
        world.bite(1e9)
        drive(loop, world, until=lambda: loop.phase not in ("heal", "leave", "guard"))
        self.assertEqual((3, 0), (loop.low, self.jobs(world).count("escape")))
        self.assertLess(world.t - at, HEAL_S)

    def test_the_lower_level_is_refused(self):
        """自己决定调低，游戏却不让换：退回原来那一级，放下那一处，接着打。一夜不能停在这里。"""
        for how in ("refuse", "locked"):
            world, loop = self.begin()
            world.refuse |= {"set_tier"} if how == "refuse" else set()
            world.locked |= {2} if how == "locked" else set()
            world.dry = True
            key = self.bleed(loop, world)
            world.hp, world.dry = 1., False
            drive(loop, world, until=lambda: loop.phase in ("fight", "clean", "done"))
            with self.subTest(how):
                self.assertEqual(("fight", 3, 3, 0, [key]), (loop.phase, loop.low, world.tier, loop.run["cap"], loop.run["spent"]))
                self.assertNotIn("调低到", loop._as_is)
            world.refuse.clear()
            loop.stop()
            drive(loop, world)
            self.assertEqual(5, world.tier)

    def test_still_refused_three_places_later(self):
        """一直换不了的：放下三处就收尾，不没完没了。"""
        world, loop = self.begin()
        world.locked |= {1, 2}
        for _ in range(3):
            world.dry = True
            self.bleed(loop, world)
            world.hp, world.dry = 1., False
        drive(loop, world)
        self.assertIn("都打不过，今天先不去了", loop.message)
        self.assertEqual((5, 3), (world.tier, len(loop.run["spent"])))

    def test_the_last_words_are_true(self):
        """回满的和没回满的分开说；「都打不过」只说一遍。"""
        world, loop = self.begin(rules=dict(low=1))
        world.dry = True
        for _ in range(3):
            self.bleed(loop, world)
            world.hp = 1.
        drive(loop, world)
        self.assertEqual(1, loop.message.count("都打不过，今天先不去了"), loop.message)
        self.assertNotIn("都先传送回血再接着打", loop.message)
        self.assertIn("血不多了 3 回，传送以后都没看到回满", loop.message)
        world, loop = self.begin()
        self.bleed(loop, world)
        world.dry = True
        self.bleed(loop, world)
        loop.stop()
        drive(loop, world)
        self.assertIn("血不多了 2 回，传送回血以后看到回满的有 1 回", loop.message)

    def test_a_far_special_one_is_not_forgotten(self):
        """手上正有一只特殊的、人离它还远，路上挨咬、血少，去传送点回血：那里又看到一只、边上多了箭头，手上那一只的账一样不少，回满接着去找它。"""
        for other in ("seen", "arrow"):
            world, loop = self.begin(answers={"yours": None}, rules=dict(on_special="capture"))
            spot = loop.run["index"]
            world.put(spot, "异色")
            drive(loop, world, until=lambda: loop.phase == "return")
            kept = loop.run["special"]
            kept.update(throws=2, used=3, touched=True, own=True)
            was = dict(kept)
            world.here, world.hp, world.near = (-500., -500.), .2, True
            world.bite(1e9)
            drive(loop, world, until=lambda: loop.phase in ("heal", "ask", "done"))
            self.assertEqual("heal", loop.phase)
            real = world.look
            if other == "seen":
                world.extra.append([PORT[0] + 5., PORT[1], "星彩"])
            else:
                loop._arrows, loop._no_marks = 0, False
                world.look = lambda real=real: replace(real(), edge=3)
            drive(loop, world, until=lambda: loop.phase != "heal")
            world.look = real
            with self.subTest(other):
                self.assertIs(kept, loop.run["special"])
                self.assertEqual({k: was[k] for k in ("kind", "place", "used", "touched", "own", "seen")}, {k: kept[k] for k in ("kind", "place", "used", "touched", "own", "seen")})
                self.assertEqual("return", loop.phase)
                self.assertEqual([], world.violations)

    def test_a_special_one_comes_first(self):
        """血少的时候旁边正好有一只特殊的：照特殊奇波那一套，一刀不挥，叫他来。"""
        world, loop = self.begin()
        blows = len(world.strikes)
        world.put(loop.run["index"], "闪光")
        world.hp, world.near = .2, True
        world.answers["yours"] = None
        drive(loop, world, until=lambda: loop.question is not None)
        self.assertEqual(("yours", blows, []), (loop.question.key, len(world.strikes), world.violations))

    def test_one_turns_up_at_the_teleport_point(self):
        world, loop = self.begin()
        world.dry, world.hp = True, .2
        world.answers["yours"], world.near = None, True
        drive(loop, world, until=lambda: loop.phase == "heal" and world.healed_at)
        world.extra.append([PORT[0] + 5., PORT[1], "异色"])
        drive(loop, world, until=lambda: loop.question is not None)
        self.assertEqual("yours", loop.question.key)
        self.assertEqual([], world.violations)

    def test_picked_up_again_later(self):
        """软件关掉重开、掉线重进：调低过的还在那一级，放下的几处还不去。"""
        world, loop = self.begin()
        world.dry = True
        self.bleed(loop, world)
        self.assertEqual(2, loop.low)
        loop.run["spent"].append(world.plan.spots[4].key)
        loop._save()
        again = Nurse(world.plan, tier=world.tier)
        later = again.loop = start(world.plan, again, dict(low=3, high=None), saved=world.saved)
        drive(later, again, until=lambda: later.phase == "fight")
        self.assertEqual((2, True), (later.low, later._shut(world.plan.spots[4])))
        world.hp, world.dry, world.scene = 1., False, "lost"
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual((2, 2), (loop.low, world.tier))

    def test_a_new_run_starts_from_what_he_chose(self):
        """停下来以后他自己再开：他多半换了队伍，照他选的那一级打，放下的几处也重新去。软件半路给关掉的才接着在低的那一级，开头说清楚。"""
        world, loop = self.begin()
        world.dry = True
        self.bleed(loop, world)
        loop.run["spent"].append(world.plan.spots[4].key)
        loop._save()
        cut = world.saved                                    # 半路断电
        world.dry, world.hp, world.deaf = False, 1., True
        self.fall(loop, world)
        self.assertEqual("done", loop.phase)
        for saved, low, shut in ((world.saved, 3, False), (cut, 2, True)):
            again = Nurse(world.plan, tier=2)
            later = again.loop = start(world.plan, again, dict(low=3, high=None), saved=saved)
            drive(later, again, until=lambda: later.phase == "fight")
            with self.subTest(low=low):
                self.assertEqual((low, shut), (later.low, later._shut(world.plan.spots[4])))
                self.assertEqual(shut, any("上回打着太吃力" in text and TIERS[1] in text for text in again.told))

    def test_the_way_back(self):
        """开关关掉、端口不会的：老样子，停下来等人。"""
        for on, able in ((False, True), (True, False)):
            with patch.object(hunt_loop, "ALONE", on), patch.object(Nurse, "heals", able):
                world, loop = self.begin()
                world.hp = .2
                drive(loop, world, until=lambda: loop.phase == "paused")
                self.assertIn("血量低于", loop.message)
                self.assertNotIn("heal", self.jobs(world))


class WipedTests(Case):
    def test_it_gets_up_and_goes_on(self):
        world, loop = self.begin()
        key = self.fall(loop, world)
        self.assertEqual(1, self.jobs(world).count("revive"))
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertNotEqual(key, loop.spot.key)
        self.assertEqual((3, 0), (loop.low, loop._skips))
        loop.stop()
        drive(loop, world)
        self.assertIn("全队倒下过 1 回", loop.message)

    def test_twice_in_an_hour_is_a_lower_level_and_three_times_is_the_end(self):
        world, loop = self.begin()
        self.fall(loop, world)
        self.fall(loop, world)
        self.assertEqual(2, loop.low)
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual(2, world.tier)
        self.fall(loop, world)
        drive(loop, world)
        self.assertIn("一小时里全队倒下了 3 回", loop.message)
        self.assertEqual((5, 3), (world.tier, self.jobs(world).count("revive")))

    def test_hours_apart_it_goes_on(self):
        world, loop = self.begin()
        for _ in range(5):
            self.fall(loop, world)
            loop.run["wipes"] = [at - 4000. for at in loop.run["wipes"]]
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual(3, loop.low)

    def test_twice_at_the_lowest_level(self):
        world, loop = self.begin(rules=dict(low=1))
        self.fall(loop, world)
        key = self.fall(loop, world)
        self.assertEqual([key], loop.run["spent"])

    def test_the_button_does_nothing(self):
        """「复苏」点不动：放手结束，说清楚，不一遍遍地按。"""
        world, loop = self.begin()
        world.deaf = True
        self.fall(loop, world)
        self.assertEqual("done", loop.phase)
        self.assertEqual(1, self.jobs(world).count("revive"))
        self.assertIn("点了 2 次「复苏」都没有反应", loop.message)
        self.assertIn("没调回", loop.message)

    def test_getting_up_was_cut_short(self):
        """复苏的半路上助手断了一下、他按了一下暂停：再看一眼。还躺着的再来一回，已经站起来了的当站起来了接着走。不整趟结束，等级照样调得回去，也只算倒下一回。"""
        for stood in (False, True):
            world, loop = self.begin()

            def cut(world=world, stood=stood):
                if stood:
                    world.scene, world.hp = "world", 1.
                return Result(False, note="后台桌面的助手断了一下，这件事停在半路了")
            world.stumbles.append(cut)
            key = loop.spot.key
            world.scene, world.hp = "down", 0.
            drive(loop, world, until=lambda: world.scene == "world" and loop.phase == "fight" or loop.phase == "done")
            with self.subTest(stood=stood):
                self.assertEqual(("fight", 1, 1), (loop.phase, loop.run["fell"], len(loop.run["wipes"])))
                self.assertNotEqual(key, loop.spot.key)
                self.assertEqual(1 if stood else 2, self.jobs(world).count("revive"))
            loop.stop()
            drive(loop, world)
            self.assertEqual(5, world.tier)

    def test_a_pause_while_getting_up(self):
        world, loop = self.begin()

        def pause():
            loop.pause()
            return Result(False, note="你按了暂停")
        world.stumbles.append(pause)
        world.scene, world.hp = "down", 0.
        drive(loop, world, until=lambda: loop.phase == "paused")
        for _ in range(30):
            loop.step()
            world.advance(1.)
        self.assertEqual(1, self.jobs(world).count("revive"), "停着的时候不按")
        loop.resume()
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual((1, 3), (loop.run["fell"], world.tier))

    def test_it_keeps_being_cut_short(self):
        """助手一直没接上：试够了就收尾，不没完没了。"""
        world, loop = self.begin()
        world.stumbles += [lambda: Result(False, note="助手断了")] * 50
        world.scene, world.hp = "down", 0.
        drive(loop, world)
        self.assertEqual(("done", 1), (loop.phase, loop.run["fell"]))
        self.assertLessEqual(self.jobs(world).count("revive"), 6)
        self.assertIn("没调回", loop.message)

    def test_cut_short_beside_a_special_one(self):
        """手上有一只特殊的，复苏断在半路，再一看已经站起来了：照样先不管它，不打。"""
        world, loop = self.begin(answers={"yours": None})
        world.put(loop.run["index"], "星彩")
        drive(loop, world, until=lambda: loop.phase == "return")

        def cut():
            world.scene, world.hp = "world", 1.
            return Result(False, note="助手断了")
        world.stumbles.append(cut)
        world.scene, world.hp = "down", 0.
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertEqual((None, 1, []), (loop.run["special"], len(loop.run["unmet"]), world.violations))

    def test_beside_a_special_one(self):
        """正要去处理一只特殊的，全队倒下了：照「先不管它」，记下在哪，今天不再走到它旁边，一刀都不挥。"""
        world, loop = self.begin(answers={"yours": None})
        spot = loop.run["index"]
        world.put(spot, "星彩")
        drive(loop, world, until=lambda: loop.phase == "return")
        where, blows = world.plan.spots[spot].where, len(world.strikes)
        world.scene, world.hp = "down", 0.
        drive(loop, world, until=lambda: loop.phase == "fight")
        self.assertIsNone(loop.run["special"])
        self.assertTrue(any(dist(where, at) < 20. for at in loop.run["left"]))
        self.assertTrue(loop._shut(world.plan.spots[spot]))
        drive(loop, world, until=lambda: loop.run["rounds"] >= 2)
        self.assertFalse([at for at, key in world.strikes[blows:] if key == world.plan.spots[spot].key])
        self.assertEqual([], world.violations)
        loop.stop()
        drive(loop, world)
        self.assertIn("先放着没管的特殊奇波有 1 只：星彩奇波在「", loop.message)

    def test_while_reading_the_level_and_while_cleaning_up(self):
        for phase in ("read", "marks", "lower"):
            world, loop = self.begin(phase)
            world.scene, world.hp = "down", 0.
            drive(loop, world, until=lambda: loop.phase == "fight")
            with self.subTest(phase=phase):
                self.assertEqual((3, 1), (world.tier, loop.run["fell"]))
        world, loop = self.begin()
        loop.stop()
        loop.step()
        world.scene, world.hp = "down", 0.
        drive(loop, world)
        self.assertEqual(5, world.tier)

    def test_the_last_one_was_already_down(self):
        """三位都倒下以后，那一屏要十几秒才出来：这中间先当血少了去传送，大地图打不开也不收工，等它出来。"""
        world, loop = self.begin()
        real, began = world.look, world.t
        world.hp = 0.
        world.refuse.add("heal")

        def look():
            if world.t - began > 45. and world.hp == 0.:
                world.scene = "down"
            return real()
        world.look = look
        drive(loop, world, until=lambda: "revive" in self.jobs(world) or loop.phase in ("clean", "done"))
        self.assertIn("revive", self.jobs(world))
        world.refuse.clear()
        drive(loop, world, until=lambda: loop.phase == "fight")

    def test_the_way_back(self):
        """老样子：连着两回就收尾。"""
        with patch.object(hunt_loop, "ALONE", False):
            world, loop = self.begin()
            self.fall(loop, world)
            self.fall(loop, world)
            drive(loop, world)
            self.assertIn("连续倒下 2 次", loop.message)


class NobodyTests(Case):
    def asking(self, key, choice=None, **more):
        world, loop = self.begin("fight", answers={key: choice}, **more)
        return world, loop

    def special(self, **more):
        """碰到一只特殊的，停下来问他。返回它在第几处。"""
        world, loop = self.asking("yours", **more)
        spot = loop.run["index"]
        world.put(spot, "异色")
        drive(loop, world, until=lambda: loop.question is not None)
        self.assertEqual("yours", loop.question.key)
        return world, loop, spot

    def test_nobody_answers_about_the_special_one(self):
        """满十分钟没人答：和答了「先不管它」一样，去别处接着打，绝不打它；首页、结尾都说一声。"""
        world, loop, spot = self.special()
        self.assertIn("10 分钟没人理，就先不管它、去打别处", loop.question.text)
        at, blows = world.t, len(world.strikes)
        drive(loop, world, until=lambda: loop.question is None)
        self.assertAlmostEqual(IDLE_S, world.t - at, delta=5.)
        self.assertTrue(loop.message.startswith(NOBODY), loop.message)
        self.assertIn("异色", loop.message)
        self.assertTrue(any(text.startswith(NOBODY) for text in world.told))
        drive(loop, world, until=lambda: loop.run["rounds"] >= 2)
        self.assertGreater(len(world.strikes), blows)
        self.assertFalse([key for _, key in world.strikes[blows:] if key == world.plan.spots[spot].key])
        self.assertEqual(([], 0), (world.violations, world.hidden_hits))
        self.assertEqual(1, world.asked.count("yours"), "同一只不再问")
        loop.stop()
        drive(loop, world)
        self.assertIn("先放着没管的特殊奇波有 1 只：异色奇波在「", loop.message)
        self.assertIn(world.plan.spots[spot].name, loop.message)

    def test_the_same_as_when_he_says_leave_it(self):
        """替他答的，和他自己点「先不管它」，留下的账一样。"""
        books = []
        for choice in (None, "先不管它"):
            world, loop = self.asking("yours", choice)
            world.put(loop.run["index"], "异色")
            drive(loop, world, until=lambda: "yours" in world.asked)
            drive(loop, world, until=lambda: loop.question is None and loop.phase == "travel")
            books.append((loop.run["left"], loop.run["placed"], [row["place"] for row in loop.ledger["off"]], loop.run["found"], loop.run["caught"], loop.run["special"]))
        self.assertEqual(*books)

    def test_he_is_there(self):
        """他在看着、在操作：一直等，他走了以后再数。"""
        world, loop, _ = self.special()
        world.near, at = True, world.t
        drive(loop, world, until=lambda: world.t - at > 3 * IDLE_S)
        self.assertEqual("ask", loop.phase)
        self.assertEqual(IDLE_S, world.within)
        self.assertLess(world.asked_him, 2 * IDLE_S / 10., "别每一秒都去问一遍 Windows")
        world.near = False
        drive(loop, world, until=lambda: loop.question is None)

    def test_not_a_second_too_early(self):
        world, loop, _ = self.special()
        at = world.t
        drive(loop, world, until=lambda: world.t - at > IDLE_S - 30.)
        self.assertEqual(("ask", 0), (loop.phase, world.asked_him))
        self.assertTrue(loop.reply("抓到了"))
        world.user_catches()
        drive(loop, world, until=lambda: loop.run["caught"])
        self.assertEqual([], loop.run["unmet"])

    def test_he_answers_at_that_very_moment(self):
        """正要替他答，他正好点了：照他的。"""
        world, loop, _ = self.special()

        def attended(within):
            self.assertTrue(loop.reply("看过了，没有"))
            return False
        world.attended = attended
        drive(loop, world, until=lambda: loop.question is None)
        self.assertEqual(([], []), (loop.run["unmet"], loop.run["left"]))

    def test_cannot_tell_whether_he_is_there(self):
        world, loop, _ = self.special()
        world.attended = lambda within: 1 / 0
        at = world.t
        drive(loop, world, until=lambda: loop.question is None)
        self.assertLess(world.t - at, IDLE_S + 10.)

    def test_his_pause_stops_the_clock(self):
        world, loop, _ = self.special()
        loop.pause()
        for _ in range(int(IDLE_S) + 60):
            loop.step()
            world.advance(1.)
        self.assertEqual("ask", loop.phase)

    def test_his_order_says_stop_after_one(self):
        """单子上写着处理完一只就停：照样收尾，不自己改主意。"""
        world, loop, _ = self.special(rules=dict(after="stop"))
        self.assertIn("就先不管它、收尾", loop.question.text)
        drive(loop, world)
        self.assertEqual(5, world.tier)
        self.assertIn("先放着没管的特殊奇波", loop.message)
        self.assertTrue(loop.message.startswith("有一只特殊奇波没人管，先收尾"), loop.message)
        self.assertNotIn("处理完了", loop.message)

    def test_four_in_the_morning_takes_it_away(self):
        """4 点以前没人管的那只，过了 4 点早换掉了：结尾不叫他白跑一趟。4 点以后出的照样叫他去看。"""
        world, loop, _ = self.special()
        world.answers["newday"] = None
        drive(loop, world, until=lambda: loop.phase == "fight")
        day = loop.run["day"]
        world.t += 86400. - (world.t + 4 * 3600.) % 86400. + 5.
        world.groups = {s.key: world._spawn(s, 0., True) for s in world.plan.spots}
        world.empty_at = {}
        drive(loop, world, until=lambda: loop.run["day"] != day and loop.phase == "fight")
        early = loop.message
        world.put(loop.run["index"], "闪光")
        drive(loop, world, until=lambda: len(loop.run["unmet"]) == 2)
        loop.stop()
        drive(loop, world)
        self.assertIn("先放着没管的特殊奇波有 1 只：闪光奇波在「", loop.message, early)
        self.assertNotIn("异色", loop.message)
        self.assertIn("凌晨 4 点以前还有 1 只没人管，已经换掉了", loop.message)

    def test_found_before_four_answered_for_after(self):
        """3 点 58 分碰到、4 点过后才替他答的：那只也已经换掉了。"""
        world, loop, _ = self.special()
        world.answers["newday"] = None
        world.t += 86400. - (world.t + 4 * 3600.) % 86400. + 5.
        loop._alone_at = world.t
        drive(loop, world, until=lambda: loop.run["unmet"])
        loop.stop()
        drive(loop, world)
        self.assertNotIn("请你去看一眼", loop.message)
        self.assertIn("凌晨 4 点以前还有 1 只没人管", loop.message)

    def test_the_throw_ended_on_a_page(self):
        """抓完停在介绍页：抓到了的照抓到记；没看清的照「先不管它」。都不说「弄好了」。"""
        for unclear, caught in ((0., 1), (1., 0)):
            world, loop = self.asking("page", rules=dict(on_special="capture", raise_first=False), catch=1.)
            world.new_kind, world.unclear, world.answers["yours"] = True, unclear, None
            real = world._do_throw

            def throw(kind, place, real=real):
                end = real(kind, place).value
                return Result(True, {**end, "back": False, "stuck": "请关掉它。"})
            world._do_throw = throw
            world.put(loop.run["index"], "异色")
            drive(loop, world, until=lambda: loop.question is not None)
            self.assertEqual("page", loop.question.key)
            at = world.t
            drive(loop, world, until=lambda: loop.phase == "travel")
            with self.subTest(caught=caught):
                self.assertEqual((caught, 1 - caught), (loop.run["caught"], len(loop.run["unmet"])))
                self.assertLess(world.t - at, IDLE_S + 60., "不再问第二遍")

    def test_still_there_after_the_level_went_up(self):
        """「它还在吗」没人答：哪一句都不替他记进账里，照「先不管它」。"""
        world, loop = self.asking("there", rules=dict(raise_first=True, high=5))
        world.answers["switch"] = "我看着，你来切"
        with patch.object(hunt_loop, "KEPT_PROVEN", False):
            world.put(loop.run["index"], "异色")
            drive(loop, world, until=lambda: loop.question is not None and loop.question.key == "there")
            drive(loop, world, until=lambda: loop.phase == "travel")
        self.assertEqual(("unknown", 1), (loop.ledger["raise"], len(loop.run["unmet"])))

    def test_the_other_questions(self):
        for key, rules, starts in (("sweep", dict(swept=None), True), ("leftover", dict(leftover=2), True), ("explain", dict(explained=False), False),
                                   ("level", dict(wary=True, tiers=False), False)):
            world, loop = self.begin(None, answers={key: None}, rules=rules)
            drive(loop, world, until=lambda: loop.question is not None)
            self.assertEqual(key, loop.question.key)
            at = world.t
            drive(loop, world, until=lambda: loop.phase in ("fight", "done"))
            with self.subTest(key):
                self.assertGreater(world.t - at, IDLE_S - 5.)
                self.assertEqual("fight" if starts else "done", loop.phase)
                self.assertTrue(any(text.startswith(NOBODY) for text in world.told))
                self.assertEqual(starts, bool(loop._begun))

    def test_at_four_in_the_morning(self):
        world, loop = self.asking("newday")
        loop.run["day"] = "2000-01-01"
        drive(loop, world, until=lambda: loop.question is not None)
        self.assertEqual("newday", loop.question.key)
        drive(loop, world, until=lambda: loop.phase == "fight")

    def test_every_question_has_an_answer(self):
        """流程里问得出的每一问，没人答的时候都有办法；替他答的都是那一问里真有的选项。"""
        import inspect
        import re
        source = inspect.getsource(hunt_loop.HuntLoop)
        asked = set(re.findall(r'self\._ask\("(\w+)"', source))
        self.assertEqual(asked, {*hunt_loop.UNANSWERED, "yours", "there", "page", "keep"})
        for choice in hunt_loop.UNANSWERED.values():
            self.assertIn(f'"{choice}"', source)

    def test_the_way_back(self):
        with patch.object(hunt_loop, "ALONE", False):
            world, loop, _ = self.special()
            self.assertNotIn("10 分钟", loop.question.text)
            at = world.t
            drive(loop, world, until=lambda: world.t - at > 5 * IDLE_S)
            self.assertEqual("ask", loop.phase)

    def test_a_whole_night(self):
        """八个钟头没人碰：血少、倒下、特殊奇波都碰上，一直打到时长；特殊奇波一刀没挨；世界等级调回去。"""
        for seed in range(3):
            world, loop = self.begin(None, seed=seed, unsure=.05, rate=.004, answers={key: None for key in ("yours", "sweep", "newday", "leftover", "page", "there", "vanished", "keep")},
                                     rules=dict(hours=8., swept=None))
            nth = [0]
            real = world.advance

            def advance(seconds):
                nth[0] += 1
                if loop.phase == "fight" and world.rng.random() < .0004:
                    world.hp = .2
                if loop.phase == "fight" and world.rng.random() < .00004:
                    world.hp, world.scene = 0., "down"
                real(seconds)
            world.advance = advance
            drive(loop, world, steps=600_000)
            with self.subTest(seed=seed):
                self.assertEqual([], world.violations)
                self.assertIn("到了你设的时长", loop.message)
                self.assertEqual(5, world.tier)
                self.assertTrue(loop.run["healed"])


if __name__ == "__main__":
    unittest.main()
