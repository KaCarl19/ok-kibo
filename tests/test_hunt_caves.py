"""群落循环照主人的走法：山洞里的也去，近的跑过去，往下的坎可以跳。不碰游戏。"""
import contextlib
import math
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import caves, hunt_plan
from src.kibo.caves import Cave
from src.tasks import cave_hands


class HuntTests(unittest.TestCase):
    """群落循环：洞里的能去，路上照走廊算；近的跑过去；往下的坎可以跳。"""

    def setUp(self):
        from tests.test_hunt_plan import GroundTests, spot
        self.land, self.spot = GroundTests.land, lambda key, x, z, **more: spot(key, x, z, stands=((x, z, 0.),), respawn_s=600., site=key, **more)
        self.data = self.land(lambda x, z: x * 0., solids=lambda x, z: [(20., 30.)] if abs(x) < 45 and 0 < z < 80 else [])
        px = lambda x, z, feet: (*self.data.pixel(x, z), feet)
        ring = tuple(self.data.pixel(*at) for at in ((-45, 0), (45, 0), (45, 80), (-45, 80)))
        kind = type("Cave", (Cave,), {"scale": self.data.scale})             # 假地图一个像素几米和真的不一样
        self.cave = kind("xysg", "假洞", ring, 15., True, True, "", (), 0., (px(0, -20, 5.), px(0, 15, 5.), px(0, 60, 5.), px(0, 100, 5.)), (0, 3),
                         ((0, 1, 5.), (1, 2, 5.), (2, 3, 5.)), "1")
        self.caves = (self.cave,)
        self.enterContext(patch.object(caves, "on", lambda region: self.caves))
        self.ground = NS(need_near=lambda x, z: np.full(np.shape(x), 5.), data=self.data)

    def test_groups_inside_get_a_place_to_land(self):
        spots = [self.spot("里", 5., 40.), self.spot("外", 0., -90.)]
        inner, outer = hunt_plan.with_ground(spots, self.data)
        self.assertEqual(("假洞", False, ""), (inner.den, inner.cave, outer.den))
        self.assertTrue(12. <= math.dist(inner.land, (5., 40.)) <= 25.)
        self.assertEqual("", hunt_plan._unfit(inner, hunt_plan.Want(), hunt_plan.Rates({"900001": .1}, {}), [(5., 40., 60.)], None, lambda code: True))
        self.caves = ()
        self.assertEqual((None, True), (hunt_plan.with_ground(spots, self.data)[0].land, hunt_plan.with_ground(spots, self.data)[0].cave))

    def test_the_way_there_goes_by_the_mouth(self):
        inner, deep, side = hunt_plan.with_ground([self.spot("里", 5., 25.), self.spot("深", -5., 60.), self.spot("旁", 75., 40.)], self.data, ground=self.ground)
        pace = hunt_plan.Pace()
        straight = math.dist(inner.where, side.where) / pace.fly_mps + pace.hop_s
        self.assertGreater(hunt_plan.leg(side, inner, pace), straight + 5.)
        self.assertGreaterEqual(hunt_plan.leg(inner, side, pace), min(pace.station_s, straight), "从洞里出来的传送走，不照直着飞算")
        between = hunt_plan.leg(inner, deep, pace)
        self.assertGreaterEqual(between, self.cave.seconds((1, 2)) + pace.hop_s)
        self.assertLess(between, hunt_plan.leg(side, inner, pace))

    def test_near_ones_are_run_to(self):
        spots = [self.spot("甲", -60., -60.), self.spot("乙", -10., -60.), self.spot("丙", 60., -60.)]
        pace, legs = hunt_plan.Pace(), {}
        for name, strangers in (("空", ()), ("有人", ((-35., -55., {"1"}),))):
            a, b, c = hunt_plan.with_ground(spots, self.data, ground=self.ground, strangers=strangers)
            legs[name] = hunt_plan.leg(a, b, pace), hunt_plan.leg(b, c, pace)
        self.assertTrue(50. / hunt_plan.DASH_MPS + hunt_plan.TURN_S <= legs["空"][0] <= 50. / hunt_plan.RUN_MPS + hunt_plan.TURN_S, "闪着跑过去，绕几步")
        for metres, seconds in ((70., legs["空"][1]), (50., legs["有人"][0])):          # 七十米的、路上站着单子外的，也不升高飞：绕几步跑过去，或者贴着地骑过去，哪样快算哪样
            self.assertLess(seconds, metres / pace.fly_mps + pace.hop_s)

    def test_down_a_cliff_but_not_up_again(self):
        cliff = self.land(lambda x, z: np.where(x < 20., 30., 0.) if hasattr(x, "shape") else 30. if x < 20. else 0.)
        top, foot = (0., 0., 30.), (45., 0., 0.)
        self.assertTrue(hunt_plan.stroll(cliff, top[:2], (foot,), None, ()))
        self.assertFalse(hunt_plan.stroll(cliff, foot[:2], (top,), None, ()))
        self.assertFalse(hunt_plan.posts(cliff, top[:2], (foot,), edge=False), "没说可以跳的照旧不走")

    def test_the_port_flies_in_and_out(self):
        """从外面进洞、在洞里换一处、从洞里出来，各走哪条路。"""
        from src.tasks import hunt_hands
        from src.tasks.hunt_hands import HuntPort
        done, at, here = [], {}, [None]
        port = HuntPort.__new__(HuntPort)
        port.task, port.nav, port.data, port.land = NS(info_set=Mock()), NS(observe=None), self.data, NS(ports=((0., -300.),), ground=None)
        port.plan = NS(region="xysg", pace=hunt_plan.Pace(), spots=())
        port.state, port.record, port.clock, port.blow_at = Mock(), Mock(), lambda: 0., 0.
        port._at, port._direct = lambda: here[0], lambda place: True
        port._feet_first = port._ground_here = lambda: None
        port._soar = lambda place, label: done.append("外面") or ""
        with patch.object(HuntPort, "_watching", lambda port: contextlib.nullcontext([])), \
                patch.object(cave_hands, "go_in", side_effect=lambda *a, **k: done.append("进") or ""), patch.object(cave_hands, "go_out", side_effect=lambda *a: done.append("出") or ""):
            for foot, start, goal, want in ((True, (0., -90.), (5., 40.), ["进"]), (True, (0., 20.), (5., 60.), ["进"]), (False, (0., 20.), (0., -60.), ["出", "外面"]), (True, (0., -90.), (80., -90.), ["外面"]),
                                            (True, None, (80., -90.), ["外面"]), (False, (0., 20.), (0., -290.), ["外面"]), (True, (0., 20.), (0., -60.), ["外面"])):
                done.clear()
                here[0] = start
                vars(port.task).pop("_backfill_relocate", None)
                with patch.object(hunt_hands, "ON_FOOT", foot):
                    self.assertEqual("", port._fly(goal, "去"))
                self.assertEqual(want, done, (start, goal))
            self.assertTrue(port.task._backfill_relocate, "洞里召不出坐骑：站在洞里直接传送走")


class PortTests(unittest.TestCase):
    def test_does_not_run_at_the_boss_of_the_cave(self):
        """洞里打完往镜头那边跑，三秒十七米：离首领 31 米的地方不能跑，由流程传送走。认不出在哪的也不跑。"""
        from src.tasks.hunt_hands import RUN_S, HuntPort
        cave = next(cave for cave in caves.on("xysg") if cave.open)
        port = HuntPort.__new__(HuntPort)
        port.clock = lambda: 100.
        port.data, port.quick, port.loop = NS(pixel=lambda x, y: (x, y)), NS(stopped=lambda: ""), NS(spot=NS(den=cave.name))
        port.task, port.state, port._afoot = NS(_recall_kibo=Mock()), lambda: NS(mounted=False), lambda: True
        at = [None]
        port._at, port._den = lambda: at[0], lambda here: cave if here and here[0] < 5000. else None
        for here, most in (((cave.boss[0] + 31. / cave.scale, cave.boss[1]), 0.), (None, 0.), ((cave.boss[0] + 58. / cave.scale, cave.boss[1]), 5.), ((9000., 9000.), RUN_S)):
            at[0], port.fight = here, NS(retreat=Mock(return_value=True), lookout=NS(sure=False), pinned="")
            got = port._retreat()
            self.assertEqual(most > 0., got.ok, here)
            if most:
                self.assertAlmostEqual(most, port.fight.retreat.call_args.args[0], delta=.01)
            else:
                port.fight.retreat.assert_not_called()
                self.assertEqual("unsure", got.value)

    def test_a_cave_given_up_is_said_so(self):
        from src.kibo.hunt_loop import DEN
        from src.tasks.hunt_hands import HuntPort
        port, cave = HuntPort.__new__(HuntPort), next(cave for cave in caves.on("xysg") if cave.open)
        port.task, port.apart, port.clock, port.stop_key, port.undressed = NS(_cave_stuck={}), False, lambda: 100., None, 0
        port._pick = port._renew = lambda: None
        port._kibo_in, port._beside, port._den = lambda: True, lambda place, spot: "洞里有东西挡着，过不去", lambda place: cave if place[0] < 100. else None
        self.assertIsNone(port._go((0., 0.)).value)
        port.task._cave_stuck[cave.name] = 2, "洞里有东西挡着，过不去"
        self.assertEqual((DEN, None), (port._go((0., 0.)).value, port._go((200., 0.)).value))

    def test_the_icon_of_a_boss_is_a_station_when_it_is_the_nearest(self):
        """主人点森彩灵蝶的图标传送：落点在它领地外面。交代给跑图那边点哪个图标；不是最近的、别的首领的不点。"""
        from src.kibo.boss_territory import DEFAULT_M
        from src.kibo.teleport import BOSS_PORTS
        from src.tasks import hunt_hands
        lady = next(port for port in BOSS_PORTS["xysg"] if port.name in hunt_hands.PORTS)
        self.assertGreater(math.dist((lady.x, lady.y), lady.land) * caves.METERS_PER_PIXEL["xysg"], DEFAULT_M)
        world = lambda x, y: (x * .25, -y * .25)
        ports = hunt_hands._ports("xysg", world)
        port = hunt_hands.HuntPort.__new__(hunt_hands.HuntPort)
        port.plan, port.land, port.data = NS(region="xysg"), NS(ports=ports), NS(world=world)
        self.assertIs(lady, port._boss_port(world(*lady.land)).point)
        for far in ports[:-1]:
            self.assertIsNone(port._boss_port(far))
        self.assertEqual(len(ports) - 1, sum(at != world(*lady.land) for at in ports), "只多了这一个")


if __name__ == "__main__":
    unittest.main()
