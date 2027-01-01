"""没人看着也接着打（docs/spec/hunt.md）：真的端口、真的打法，假世界。传送到传送点回血、点「复苏」、他在不在看着。不碰游戏。"""
import unittest
from dataclasses import replace
from math import dist
from unittest.mock import Mock, patch

from src.kibo import teleport
from src.kibo.channel.work import Halted
from src.kibo.hunt_loop import LEVEL_SAYS, NOBODY
from src.tasks import hunt_hands
from tests import test_hunt_hands as bench

PORT = 0., 300.


class PortTests(bench.Bench):
    def begin(self, world=None, dry=False, **more):
        self.near, self.moved = False, []
        self.enterContext(patch.object(hunt_hands, "his_turn", lambda own, within: self.asked.append((own, within)) or self.near))
        self.asked = []
        port, loop = super().begin(world or bench.World(n=2), **{"after": "continue", **more})
        port.land = replace(port.land, ports=(PORT,))
        self.dry = dry

        def transfer(route, state, force):
            world, at = self.world, self.world.data.world(route.waypoints[0].x, route.waypoints[0].y)
            world.advance(20.)
            self.moved.append(at)
            world.at, world.z, world.mounted = at, 10., False
            world.hp = world.hp if self.dry else (100, 100, 100)
        self.task._transfer, self.task._finish_transfer_timing = transfer, lambda state: None
        return port, loop

    def test_low_blood_all_the_way(self):
        """打着打着血少了：停手，传送到传送点，血满了接着打下一处。任务没有跟着暂停，按键都松开了。"""
        port, loop = self.begin(bench.World(n=2, each=3))
        self.go(lambda: self.world.fought)
        spot, self.world.hp = loop.spot.key, (20, 100, 100)
        self.go(lambda: loop.phase == "heal", 60.)
        blows = len(self.world.fought)
        self.assertFalse(self.world.keys_held())
        self.assertLess(dist(self.world.at, PORT), 2.)
        self.go(lambda: loop.phase != "heal", 30.)
        self.assertEqual(("travel", blows), (loop.phase, len(self.world.fought)))
        self.assertNotEqual(spot, loop.spot.key)
        self.go(lambda: len(self.world.fought) > blows)
        self.assertEqual(([], False, 1), (self.world.violations, self.task.paused, len(self.moved)))

    def test_the_blood_does_not_come_back(self):
        port, loop = self.begin(bench.World(n=3, each=3), dry=True)
        self.go(lambda: self.world.fought)
        self.world.hp = (20, 100, 100)
        self.go(lambda: loop.run["spent"], 300.)
        self.assertEqual("travel", loop.phase)

    def test_only_real_teleport_points(self):
        """首领图标回不回血没量过：不拿来回血。"""
        port, loop = self.begin()
        boss = type("Boss", (), {"name": hunt_hands.PORTS[0], "land": port.data.pixel(-60., 0.)})()
        port.land = replace(port.land, ports=((-60., 0.), PORT))
        with patch.dict(teleport.BOSS_PORTS, {"xysg": (boss,)}):
            self.assertTrue(port._heal((-60., 0.)).ok)
        self.assertLess(dist(self.moved[0], PORT), 2.)

    def test_a_teleport_that_fails(self):
        port, loop = self.begin()
        self.task._transfer = Mock(side_effect=RuntimeError("没打开地图"))
        got = port._heal((0., 0.))
        self.assertEqual((False, "没打开地图"), (got.ok, got.note))

    def test_getting_up(self):
        """倒下了：走回大世界的那一套去点。不先去关换编队的页面：那会按 Esc。"""
        port, loop = self.begin(bench.World(n=2, each=3))
        self.go(lambda: self.world.fought)
        port.order = replace(port.order, dress=True)
        self.world.scene, self.world.hp = "down", (0, 0, 0)
        port._wardrobe, went = Mock(side_effect=AssertionError("那一屏上不许按 Esc")), []

        def go(hands, need):
            went.append(need)
            self.world.scene, self.world.hp, self.world.at, self.world.mounted = "world", (100, 100, 100), PORT, False
        with patch.object(hunt_hands.work, "go", go):
            self.go(lambda: loop.run["fell"] and loop.phase == "travel", 120.)
        self.assertEqual(1, len(went))
        self.assertIn("world_walk", went[0])
        self.assertEqual([], self.world.violations)

    def test_not_getting_up(self):
        port, loop = self.begin(bench.World(n=2, each=3))
        self.go(lambda: self.world.fought)
        self.world.scene, self.world.hp = "down", (0, 0, 0)
        halt = Halted("角色倒下了，「复苏」旁边还写着「x1」，怕是要花东西，软件没有点。请自己点「复苏」，回到大世界后再点继续。")
        halt.scene = "defeated"                                # 走路那一套停在这一屏上，是它自己说的
        with patch.object(hunt_hands.work, "go", side_effect=halt) as go:
            self.go()
        self.assertEqual(("done", 1), (loop.phase, go.call_count))
        self.assertIn("旁边还写着「x1」", loop.message)
        self.assertNotIn("点继续", loop.message)

    def test_the_helper_was_gone_for_a_moment(self):
        """复苏的半路上助手断了一下：再来一回，不整趟结束。"""
        port, loop = self.begin(bench.World(n=2, each=3))
        self.go(lambda: self.world.fought)
        self.world.scene, self.world.hp, went = "down", (0, 0, 0), []

        def go(hands, need):
            went.append(need)
            if len(went) == 1:
                raise Halted("后台桌面的助手断了一下，这件事停在半路了。它会自己接上，等一会儿再点一次。")
            self.world.scene, self.world.hp, self.world.at, self.world.mounted = "world", (100, 100, 100), PORT, False
        with patch.object(hunt_hands.work, "go", go):
            self.go(lambda: loop.run["fell"] and loop.phase == "travel", 120.)
        self.assertEqual((2, 1), (len(went), loop.run["fell"]))

    def test_the_still_picture(self):
        """倒下那一屏一动不动，不给新的画面：拿手里最后那张认，不当成大世界、没看清。同一张只认一次。"""
        port, loop = self.begin(bench.World(n=2, each=3))
        self.go(lambda: self.world.fought)
        loop._go("leave")
        port._put_down()
        last, read, real = {"最后": "那张"}, [], port.senses.scene
        port.senses.scene = lambda hands, frame: read.append(frame) or ("down" if frame is last else real(hands, frame))
        port.senses.mounted = lambda frame: None
        self.task._new_frame = lambda seconds: self.world.advance(seconds)
        with patch("src.kibo.map_service.newest", lambda executor: last):
            self.assertEqual(["down"] * 3, [port.look().scene for _ in range(3)])
        self.assertEqual([last], read)
        with patch("src.kibo.map_service.newest", lambda executor: None):
            self.assertEqual("world", port.look().scene)
        port.senses.mounted = lambda frame: False              # 手里那张是大世界：还是大世界，没看清
        with patch("src.kibo.map_service.newest", lambda executor: last):
            self.assertEqual("world", port.look().scene)

    def test_is_he_there(self):
        """后台桌面：我们的窗口在最前面、十分钟里动过。自己的桌面：只算软件松手以后的，刚松手的那一会儿不拿来当他在。"""
        port, loop = self.begin()
        port.attended(600.)
        self.assertEqual((False, 600.), self.asked[-1])
        self.task._child, port.idle_at = None, port.clock() - 100.
        port.attended(600.)
        self.assertEqual(True, self.asked[-1][0])
        self.assertAlmostEqual(99.7, self.asked[-1][1], delta=.01)

    def test_nobody_answers(self):
        """真的端口：一只特殊的，十分钟没人答，走开接着打，弹一条，「等你回答」那一条收掉。"""
        port, loop = self.begin(bench.World(n=3))
        self.world.answers["yours"] = None
        self.go(lambda: loop.phase == "rest" or loop.meter.visits >= 1)
        spot = loop.spot
        self.world.mobs[spot.key].append(bench.Mob(spot.where[:2], "闪光"))
        self.world.mobs[spot.key][-1].shown = self.world.t
        self.go(lambda: loop.question is not None, 900.)
        self.assertTrue(self.task.info["等你回答"])
        place, blows = loop.run["special"]["place"], len(self.world.fought)
        self.go(lambda: loop.question is None, 700.)
        self.assertTrue(any(NOBODY in text and notify for text, notify in self.task.said))
        self.go(lambda: len(self.world.fought) > blows, 900.)
        self.assertEqual("", self.task.info["等你回答"])
        self.assertEqual([], self.world.violations)
        self.assertTrue(any(dist(place, at) < 20. for at in loop.run["left"]))

    def test_the_words_that_pop_up(self):
        """替他答了、调低了等级：端口照弹，界面也另弹一条。"""
        from src.ui.ui_state import HUNT_ALONE
        port, loop = self.begin()
        for text in (f"{NOBODY}等了 10 分钟", f"{LEVEL_SAYS}调低了"):
            port.notify(text)
            self.assertTrue(self.task.said[-1][1])
            self.assertTrue(text.startswith(HUNT_ALONE))




if __name__ == "__main__":
    unittest.main()
