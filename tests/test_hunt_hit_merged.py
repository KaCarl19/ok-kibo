"""挨打就还手和「一圈十分钟」两份合起来以后查出来的（审查 2026-12-31，docs/spec/hunt.md「挨打就还手」）。真的端口、真的打法，假世界；不碰游戏。"""
import math
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from dataclasses import replace

from src.kibo import camera_agent, pads
from src.kibo.battle.blows import Blows
from src.tasks import hunt_hands
from tests import test_hunt_hit as hit
from tests.test_hunt_hit import Bitten, Field, PortTests as Hit
from tests.test_hunt_loop import drive, make_plan, start


def setUpModule():
    getattr(hit, "setUpModule", lambda: None)()


class Fierce(Field):
    """单子上的都是精英，看到人就过来咬。bars：血条一直顶着。隔八秒没挨咬，血就满了。"""
    bars = False

    def rouse(self):
        for mob in (mob for group in self.mobs.values() for mob in group):
            mob.elite, mob.bar = True, self.bars or mob.bar

    def advance(self, seconds):
        self.rouse()
        super().advance(seconds)
        self.rouse()
        if not self.bitten or self.t - self.bitten[-1] > 8:
            self.hp = 100, 100, 100


class GroupTests(Hit):
    def test_killed_on_the_way_in_is_not_a_miss(self):
        """还没走到，这一处的就迎上来咬，还手打光了：到了那里是空的，不算没打成，不会连着三处就收工；几时重生照刚打倒的算。"""
        self.enterContext(patch.object(hunt_hands, "ON_FOOT", True))
        self.enterContext(patch.object(hunt_hands.HuntPort, "_port_in", lambda *a, **k: None))
        world = Fierce(gap=50., n=4, each=1, respawn=600.)
        world.bars, world.harm, world.every, world.blow = True, 3., .8, 25.
        port, loop = self.begin(world, hours=3.)
        self.task._hold_forward = lambda on: setattr(world, "walking", 0. if on else None)
        self.wings.turn = lambda degrees: setattr(world, "yaw", (world.yaw + degrees) % 360)
        began, skips = world.t, []
        self.go(lambda: skips.append(loop._skips) or world.t - began > 400. or loop.phase in ("paused", "done"), 3000.)
        self.assertNotIn(loop.phase, ("paused", "done"), loop.message)
        self.assertEqual((0, 4), (max(skips), loop.meter.kills))
        self.assertGreater(min(loop.run["due"].values()) - began, 560., "不是三百秒以后就白跑一趟")

    def test_a_group_that_comes_back_in_two_halves(self):
        """先倒的那几只早十几秒重生，打掉以后还差两只：后两只打掉就算清完，不站着等一批已经打完的。"""
        world = Fierce(n=1, each=4, respawn=600., spread=3.)
        world.harm, world.every, world.blow = 2., 2., 8.
        port, loop = self.begin(world, hours=3.)
        began, skips, visits = world.t, [], []

        def until():
            left = loop.run["due"].get(loop.spot.key, 0) - port.now()
            if loop.phase == "rest" and 28 < left < 32:          # 背对着等，前两只露面才看得到
                home = world.mobs[loop.spot.key][0].home
                world.yaw = math.degrees(math.atan2(home[0] - world.at[0], home[1] - world.at[1])) + 180
            skips.append(loop._skips)
            visits.append(loop.meter.visits)
            return world.t - began > 3300. or loop.phase in ("paused", "done")
        self.go(until, 3400.)
        self.assertEqual((0, 24, 6), (max(skips), loop.meter.kills, visits[-1]))

    def test_bitten_while_standing_to_look(self):
        """站着看小地图的时候让一只贴着脸的咬了，血条看不到：马上不站了，去还手。"""
        class Close(Field):
            def frame(world):
                seen = super().frame()
                if world.loop.phase != "fight":
                    seen.update(foes=(), tags=(), in_battle=False)
                return seen
        self.enterContext(patch.object(hunt_hands, "ALONG", True))
        world = Close(n=1, respawn=60.)
        world.loop = NS(phase="")
        port, loop = self.begin(world)
        world.loop, world.harm, world.every = loop, 4., .8
        self.go(lambda: loop.phase == "watch" and loop.meter.visits == 1)
        world.elite(2.5)
        began, struck = world.t, len(world.fought)
        self.go(lambda: len(world.fought) > struck, 60.)
        self.assertLess(world.t - began, 4.5)
        self.assertGreater(world.hp[0], 80)

    def test_the_clock_starts_again_when_one_falls(self):
        """三只精英一起咬：倒一只的时候又打着了下一只，还要多久从倒下那一刻重新算，不把打得赢的丢下走掉。"""
        port, loop = self.begin(Field(blow=3.))
        self.go(lambda: loop.phase == "rest")
        self.world.advance(3.)
        self.world.harm = 3.
        mobs = [self.world.elite(4. + k) for k in range(3)]
        loop._guard(port.now())
        self.go(lambda: all(mob.hp <= 0 for mob in mobs) or loop.phase == "leave", 150.)
        self.assertEqual([True] * 3, [mob.hp <= 0 for mob in mobs])


for name in [name for name in dir(Hit) if name.startswith("test_")]:
    setattr(GroupTests, name, None)          # 只借它的台子，它自己那些不再跑一遍
del Hit


class OwnerTests(unittest.TestCase):
    """停着手等他的时候，是不是他正自己操作着。"""

    def pad(self, sticks, idle=600., within=10.):
        clock = [0.]
        with (patch.object(camera_agent, "_touched_s", lambda: idle), patch.object(camera_agent, "_front", lambda own: True), patch.object(pads, "sticks", lambda: sticks(clock[0])),
              patch.object(time, "monotonic", lambda: clock[0]), patch.object(time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))):
            return camera_agent.his_turn(True, within), clock[0]

    def test_between_two_taps_of_the_pad(self):
        """一下一下点着攻击，正好落在两下之间：还是他在玩。没接手柄的不多等。"""
        self.assertTrue(self.pad(lambda t: {0: pads.Stick(1, .2 < t % .35 < .3, 900)})[0])
        self.assertEqual((False, 0.), self.pad(lambda t: {}))

    def test_a_stick_that_does_not_come_back_to_the_middle(self):
        """摇杆歪一点、回不到正中：不当成一直有人在操作，不然永远不还手。推过一半才算。"""
        self.assertFalse(self.pad(lambda t: {0: pads.Stick(1, False, 8400)})[0])
        self.assertTrue(self.pad(lambda t: {0: pads.Stick(1, False, 20000)})[0])

    def test_our_own_last_key_is_not_his(self):
        """自己的桌面上，软件刚按过键就问他：那一下不算他碰的。后台桌面我们的键不进这边，照旧十秒。"""
        port = object.__new__(hunt_hands.HuntPort)
        port.clock, port.idle_at = lambda: 103., 100.
        for child, within in ((None, 2.7), (object(), 10.)):
            port.task = NS(_child=child)
            with patch.object(hunt_hands, "his_turn") as asked:
                port.his_turn()
            self.assertEqual(child is None, asked.call_args.args[0])
            self.assertAlmostEqual(within, asked.call_args.args[1])

    def test_bitten_slowly_while_he_has_it_paused(self):
        """问着他的时候他按了暂停，六秒咬一口：一分钟最多提醒一回。"""
        class Slow(Bitten):
            since = None

            def look(self):
                biter, self.biter = self.biter, None
                look, self.biter = super().look(), biter
                self.blows = getattr(self, "blows", None) or Blows()
                hp = 100 if self.since is None else 100 - 3 * int((self.t - self.since) / 6)
                return replace(look, hit=self.blows.take(self.t, 1, (hp, 100, 100)), wary=self.blows.wary)
        world = Slow(make_plan(n=2), answers={"sweep": None})
        loop = world.loop = start(world.plan, world, dict(swept=None))
        drive(loop, world, until=lambda: loop.question is not None)
        loop.pause()
        world.since, said = world.t, []
        world.bite(1e9)
        world.notify = said.append
        for _ in range(200):
            loop.mind()
            world.advance(.3)
        self.assertEqual(1, len(said), said)


if __name__ == "__main__":
    unittest.main()
