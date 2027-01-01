"""挨打就还手：会不会死、会不会乱动手（docs/spec/hunt.md「挨打就还手」，主人 2026-12-30）。真的端口、真的打法，假世界；不碰游戏。"""
import unittest
from dataclasses import replace
from unittest.mock import patch

from src.kibo import camera_agent, pads
from src.kibo.battle.blows import BITE, Blows
from tests import test_hunt_hands as bench
from tests.test_hunt_hit import Bitten, Field, PortTests as Hit
from tests.test_hunt_loop import drive, make_plan, start


class NotABiteTests(unittest.TestCase):
    LEVEL_UP = (.52, 75.9), (.69, 51.7), (.81, 46.), (.93, 42.5), (1.05, 41.4), (1.3, 40.2), (1.6, 40.2), (1.9, 40.2), (2.1, 41.)

    def test_a_level_up_is_not_a_bite(self):
        """打完一群正好升级：右边那条小血条滑到四成、一秒半以后又是满的，下面的大血条一直是满的（20261230_071853 第 22 场，几趟里七回）。"""
        for every in (0., .3, 1.):
            blows, said, last = Blows(), [], -9.
            for t, hp in ((0., 100.), (.2, 100.), (.4, 100.), *self.LEVEL_UP, (2.15, 100.), (2.4, 100.), (2.7, 100.), (3.5, 100.)):
                if t - last >= every or blows.wary and t - last >= .2:
                    last = t
                    said.append(blows.take(t, 1, (hp, 100., 100.)))
            with self.subTest(every=every):
                self.assertEqual({""}, set(said))

    def test_a_huge_bite_is_still_a_bite(self):
        """真的一口咬掉三成：少了就不回来，两秒多也认得出。"""
        blows, t, hot = Blows(), 0., None
        while t < 6. and hot is None:
            if blows.take(t, 1, (100. if t < 1. else 70., 100., 100.)) == BITE:
                hot = t
            t += .25
        self.assertIsNotNone(hot)
        self.assertLess(hot, 3.4)

    def test_it_comes_back_up(self):
        """记成一口以后，血马上又回到原来那么多：刚才是看错了，不接着当在挨打。"""
        blows = Blows()
        said = [blows.take(t, 1, (hp, 100., 100.)) for t, hp in ((0., 100.), (.3, 95.), (.6, 95.), (.9, 100.), (1.2, 100.))]
        self.assertEqual(["", "", BITE, "", ""], said)


class NobodyTests(Hit):
    """像是挨了一口，可旁边谁都没有。"""

    def dip(self, much=8, seconds=2.6):
        world, at = self.world, self.world.t
        world.on_tick = lambda: setattr(world, "hp", (100 - much if at + .5 < world.t < at + .5 + seconds else 100, 100, 100))

    def test_nobody_is_there(self):
        """转一圈谁都没有，也没再掉血：接着站在这里等，不传送走，不算这一处没打成。"""
        port, loop = self.resting()
        seen, at, here, due, flown = [], self.world.t, self.world.at, dict(loop.run["due"]), len(self.world.flown)
        self.dip()
        self.go(lambda: seen.append(loop.phase) or self.world.t > at + 20., 40.)
        self.assertIn("guard", seen)
        self.assertNotIn("leave", seen)
        self.assertEqual(("rest", 0, due), (loop.phase, loop._skips, loop.run["due"]))
        self.assertEqual(flown, len(self.world.flown))
        self.assertLess(bench.dist(here, self.world.at), 20.)


for name in [name for name in dir(Hit) if name.startswith("test_")]:          # 只借它的场子，用例在那边跑
    setattr(NobodyTests, name, None)


class Draining(Bitten):
    """和真的端口一样，说得出最近十秒掉了几成、这一只已经打掉了几成。"""
    wears = 0.                                               # 一刀打掉它几成

    def start(self, name, **args):
        super().start(name, **args)
        self.fled = self.t if name == "escape" else 1e18

    def advance(self, seconds):
        super().advance(seconds)
        self.biter = None if self.t - getattr(self, "fled", 1e18) > 8. else self.biter        # 开大地图、点传送那几秒还在挨打，读条就没有了

    def look(self):
        self.past = [row for row in getattr(self, "past", []) if self.t - row[0] <= 10.] + [(self.t, self.hp)]
        look = super().look()
        return replace(look, drain=max(0., max(hp for _, hp in self.past) - self.hp), worn=self.wears * len(self.fended))


class HeavyTests(unittest.TestCase):
    def begin(self, harm, wears=0.):
        world = Draining(make_plan(n=3))
        world.wears = wears
        loop = world.loop = start(world.plan, world)
        drive(loop, world, until=lambda: loop.phase == "read")
        world.harm, world.tough = harm, False
        world.bite(1e9)
        drive(loop, world, until=lambda: any(row[0] == "escape" for row in world.log if isinstance(row, tuple)) or loop.phase == "paused")
        return world, loop

    def test_leave_while_there_is_enough_blood_to_get_away(self):
        """一口九个点、两秒一口：打不掉，等掉到三成半才走，开大地图那七八秒里就倒了。照这十秒掉得多快，早一点走。"""
        world, loop = self.begin(.09)
        self.assertGreater(world.hp - .09 * 4., .02)
        drive(loop, world, until=lambda: loop.phase == "paused")
        self.assertIn("血量低于", loop.message)

    def test_one_we_cannot_win_against_is_left_early(self):
        """打得动，可是照这样我先倒：打了八秒就看得出，趁血还多传送走，接着刷。以前耗到三成半，整趟停下来叫人补血。"""
        world, loop = self.begin(.08, wears=.004)
        self.assertGreater(world.hp, .5)
        drive(loop, world, until=lambda: loop.meter.visits or loop.phase == "paused")
        self.assertEqual((1, ""), (loop.meter.visits, loop.message if loop.phase == "paused" else ""), (world.hp, loop.message))

    def test_one_that_is_nearly_down_is_finished(self):
        world, loop = self.begin(.05, wears=.012)
        self.assertLess(world.hp, .5)

    def test_whoever_is_on_the_field_fights_back(self):
        """单子上写的那一位叫不上来：还手的时候也不干等，用在场的打。"""
        world, loop = self.begin(.02)
        self.assertGreater(world.riled, 0)

    def test_a_slow_one_is_fought_to_the_same_line_as_before(self):
        world, loop = self.begin(.02)
        self.assertLess(world.hp, .62)


class HisTests(unittest.TestCase):
    def test_playing_with_a_pad(self):
        """他拿着手柄自己玩：鼠标键盘一直没动，也算他在操作。摇杆放着不动、没接手柄的不算。"""
        still, moving = pads.Stick(7, False, 1200), pads.Stick(8, False, 30000)
        with patch.object(camera_agent, "_touched_s", lambda: 600.), patch.object(camera_agent, "_front", lambda own: True):
            for sticks, his in (({}, False), ({0: still}, False), ({0: still, 1: moving}, True)):
                with self.subTest(sticks=sticks), patch.object(pads, "sticks", lambda: sticks):
                    self.assertEqual(his, camera_agent.his_turn(True))
            with patch.object(pads, "sticks", side_effect=OSError):
                self.assertFalse(camera_agent.his_turn(True))
        with patch.object(camera_agent, "_touched_s", lambda: 600.), patch.object(camera_agent, "_front", lambda own: False), patch.object(pads, "sticks", lambda: {0: moving}):
            self.assertFalse(camera_agent.his_turn(False), "在玩别的游戏")

    def test_his_pause_while_a_question_is_open(self):
        """问着他的时候他按了暂停：一样不动手，一样说一声角色在挨打。"""
        world = Bitten(make_plan(n=2), answers={"sweep": None})
        loop = world.loop = start(world.plan, world, dict(swept=None))
        drive(loop, world, until=lambda: loop.question is not None)
        loop.pause()
        world.bite(1e9)
        for _ in range(30):
            self.assertFalse(loop.mind())
            loop.step()
            world.advance(.3)
        self.assertEqual(("ask", []), (loop.phase, world.fended))
        self.assertIn("角色在挨打", loop.alarm)
        world.biter = None
        for _ in range(20):
            loop.mind()
            world.advance(.3)
        self.assertEqual("", loop.alarm)

    def test_lost_while_running(self):
        """路上刚说挨打就掉线了：重新进来以后，那一下不作数，不对着空地摆架势。"""
        world = Bitten(make_plan(n=3))
        loop = world.loop = start(world.plan, world)
        drive(loop, world, until=lambda: loop.phase == "travel" and loop.meter.visits == 1 and loop._doing is not None)
        loop._doing, loop._struck, world.scene = None, True, "lost"
        seen = []
        drive(loop, world, until=lambda: seen.append(loop.phase) or loop.meter.visits == 2)
        self.assertNotIn("guard", seen)


if __name__ == "__main__":
    unittest.main()
