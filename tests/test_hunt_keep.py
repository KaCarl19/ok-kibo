"""一处打多久、几时算认不出战斗画面（hunt_loop 的 WEARS_S、UNSEEN_LOOKS）。约定见 docs/spec/hunt.md「1231 实机以后补的」。"""
import unittest
from dataclasses import replace
from unittest.mock import patch

import tests.test_hunt_loop as loops                      # 只借里面的假世界；测试类直接引进来会再跑一遍
from src.kibo import hunt_loop


class LongFightTests(unittest.TestCase):
    def fight(self, wears, along=True, **more):
        """一只一直没倒的：wears(打了几秒) 说单子上的那只最近一次掉血是几秒以前。返回 (打了几秒才走, 说了什么)。"""
        plan = loops.make_plan(n=1)
        world = loops.World(plan, unsure=0., blink=0.)
        loop = loops.start(plan, world)
        world.along = along
        loops.drive(loop, world, until=lambda: loop.phase == "fight")
        began, look, world.strike = world.t, world.look, lambda: None
        world.look = lambda: replace(look(), targets=1, counted=(1, 0, 1), fighting=False, wears=wears(world.t - began), **more)
        loops.drive(loop, world, until=lambda: loop.phase != "fight")
        return world.t - began, str(loop._after)

    def test_goes_on_while_it_is_still_losing_blood(self):
        """20261231_102056 第 9 场：一只浮蝶从八成打到一成二，血一直在掉，到了时间就走了，说「打了太久还没打完」。"""
        most = hunt_loop.SPOT_S[0] + hunt_loop.SPOT_S[1] * 3
        still, _ = self.fight(lambda t: None)
        self.assertAlmostEqual(most, still, delta=2.)
        falling, said = self.fight(lambda t: 5.)
        self.assertAlmostEqual(most + hunt_loop.WEARS_MORE_S, falling, delta=2., msg="还有上限，不能一直耗着")
        self.assertIn("打了太久", said)
        stopped, _ = self.fight(lambda t: max(0., t - most - 4.))          # 到点以后四秒起再没掉过血
        self.assertAlmostEqual(most + 4. + hunt_loop.WEARS_S, stopped, delta=2.)
        with patch.object(hunt_loop, "WEARS_S", 0.):
            self.assertAlmostEqual(most, self.fight(lambda t: 5.)[0], delta=2.)

    def test_nothing_extra_once_there_are_enough(self):
        """该有的已经打够了、耗在旁边多出来的身上：血在掉也不多等，十分钟转完一圈要紧。"""
        most = hunt_loop.SPOT_S[0] + hunt_loop.SPOT_S[1] * 3
        self.assertAlmostEqual(most, self.fight(lambda t: 5., enough=True)[0], delta=2.)


class NoPictureTests(unittest.TestCase):
    def fight(self, rows, looks=3):
        """打着的时候照 rows 给几眼：(这一眼花几秒, 有没有新画面, 认不认得出)。返回最后在哪一步、说了什么。"""
        plan = loops.make_plan(n=1)
        world = loops.World(plan, unsure=0., blink=0.)
        loop = loops.start(plan, world)
        loops.drive(loop, world, until=lambda: loop.phase == "fight")
        look, world.strike = world.look, lambda: None
        with patch.object(hunt_loop, "UNSEEN_LOOKS", looks):
            for spent, new, clear in rows:
                world.t += spent
                one = replace(look(), targets=1, counted=(1, 0, 1))
                one = one if clear else replace(one, guide=hunt_loop.UNSURE, head=hunt_loop.UNSURE)
                world.look = lambda one=one if new else replace(one, frame=world.t - 2.): one
                loop.step()
                if loop.phase != "fight":
                    break
        return loop.phase, str(loop._after)

    def test_a_busy_computer_is_not_a_picture_nobody_can_read(self):
        """20261231_102056 第 3 场：电脑忙，4.8 秒没有一张新画面，回神那一眼标记还没查过，就说「认不出战斗画面」走了，那只还满着血。"""
        busy = [(.1, True, True), *[(1.2, False, True)] * 4, (1., True, False), (.1, True, True)]
        self.assertEqual("fight", self.fight(busy)[0])
        self.assertNotEqual("fight", self.fight(busy, looks=0)[0], "以前就这么走的")

    def test_really_cannot_tell(self):
        """真看过好几眼、五秒都认不出的，照旧走。"""
        phase, said = self.fight([(.1, True, True), *[(.5, True, False)] * 14])
        self.assertNotEqual("fight", phase)
        self.assertIn("认不出战斗画面", said)

    def test_no_picture_at_all_has_an_end(self):
        """一直没有新画面的，等二十来秒就走，不能一直站着。"""
        rows = [(.1, True, True), *[(1., False, True)] * 40]
        phase, said = self.fight(rows)
        self.assertNotEqual("fight", phase)
        self.assertIn("没有新画面", said)


if __name__ == "__main__":
    unittest.main()
