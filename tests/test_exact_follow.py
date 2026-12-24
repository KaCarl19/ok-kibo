"""按真实地形飞（exact_follow）：用软件真正的导航代码在假地形里飞，手和眼睛接到 tools/sim_terrain_flight 的模拟坐骑。

模拟坐骑的脾气照 2026-12-22 标定飞行来：速度按游戏的算法变、松键后还有惯性，撞上陡壁会停住而读数不掉，
读数偶尔读不出，定位和箭头都有误差。
"""
import cmath
import math
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.altitude_ledger import AltitudeLedger
from src.kibo.apmap_client import MapState
from src.kibo.exact_follow import DeadTrack, ExactFollow
from src.kibo.flight_motion import BRAKE, DOUBLE_TAP_S, FIXED, HANG, SUMMON_S, FlightKeys, summon_rise
from src.kibo.flight_rates import FlightRates, Hold
from src.kibo.game_data import Place
from src.kibo.route import Route, Waypoint
from tests.test_exact_ground import make, px
from tools import sim_terrain_flight as sim


def route(*points, region="test"):
    return Route("测试", region, [Waypoint(*px(x, z), scan=True, mount=True) for x, z in points], replay=True)


class Flight:
    """用真正的导航飞一条线，记下每一刻的位置和日志。"""

    def __init__(self, ground, *points, seed=1, blind=None, **world):
        """blind：软件手里的地形数据和真实世界不一样时，给它这一份。"""
        self.ground, self.logs, self.path = ground, [], []
        line = route(*points)
        self.world = sim.World(ground, px(*points[0]), np.random.default_rng(seed), region="test", **world)
        step = self.world._step

        def spy(dt):
            step(dt)
            wx, wz = ground.data.world(self.world.x, self.world.y)
            self.path.append((self.world.t, wx, wz, self.world.z))
        self.world._step = spy
        self.result = sim.navigate(line, blind or ground, None, world=self.world, block_m=1e9, log=self.logs.append)

    def at(self, x, half=3.):
        """飞过 x 附近时的 (z 坐标, 高度)。"""
        return [(z, h) for _, wx, z, h in self.path if abs(wx - x) <= half]

    def count(self, text):
        return sum(text in line for line in self.logs)

    def when(self, text):
        """第一次说这句话是第几秒。"""
        return next(float(line.split("s")[0]) for line in self.logs if text in line)


class Legs:
    """在地上跑着的坐骑：按住空格只会一下一下地跳，每次一米来高；速度读数照样有数。"""

    def __init__(self):
        self.vh = self.vz = self.up = 0.
        self.hops = 0

    def stop(self):
        self.vh = self.vz = self.up = 0.

    def advance(self, seconds, forward, vertical, cap, pitch, kind=None):
        self.vh = .8 * cap if forward else 0.
        if vertical > 0 and self.up <= 0.:
            self.vz, self.hops = 5., self.hops + 1
        self.vz -= 12. * seconds
        rise = max(-self.up, self.vz * seconds)
        self.up += rise
        self.vz = self.vz if self.up > 0. else 0.
        return self.vh * seconds, rise


class Runner(sim.World):
    """能跑能飞的坐骑：按着下降碰到地面就自己落下来，在地上跑，双击空格才飞得起来（2026-12-09、10 实机 604 次点地都是这样）。
    fails：头几次双击没飞起来；late：飞起来了，右下的提示要到下一眼才变。"""
    fails, late = 0, False

    def __init__(self, *args, **more):
        self.legs, self.held, self.look_t = Legs(), None, 0.
        super().__init__(*args, **{"kind": FIXED} | more)
        self.wings = self.motion

    @property
    def running(self):
        return self.motion is self.legs

    def _step(self, dt):
        super()._step(dt)
        if not self.running and self.inputs[0][2] < 0 and self.z <= self.ground.surface(self.x, self.y) + .05:
            self.wings.stop()
            self.motion = self.legs

    def take_off(self):
        """双击空格。跃起多高和 KiboRouteTask._takeoff_if_landed 告诉高度账的一样。"""
        self.forward(False)
        self.sleep(1.4)
        if self.fails:
            self.fails -= 1
            return False
        self.legs.stop()
        self.motion, self.held = self.wings, DOUBLE_TAP_S
        self.z = self.ground.surface(self.x, self.y) + summon_rise(self.kind, DOUBLE_TAP_S)
        return True

    def summoned(self):
        held, self.held = self.held, None
        return held

    def tick(self, nav):
        """KiboRouteTask._takeoff_if_landed：每 1.5 秒看一眼右下，写着「双击起飞」就双击；认出飞起来了，才算落过一次地。"""
        if self.t < self.look_t:
            return
        self.look_t, flight = self.t + 1.5, nav.flight
        if self.running:
            flight.awaiting_takeoff = True
            if not self.take_off() or self.late:
                return
        if flight.awaiting_takeoff:
            flight.awaiting_takeoff, flight.grounded = False, flight.grounded + 1

    def leave_ground(self, nav):
        """KiboRouteTask._leave_ground：点完地马上看，在跑就双击。"""
        ran, self.look_t = self.running, 0.
        self.tick(nav)
        return ran


class FlyTest(unittest.TestCase):
    def test_flat_ground_is_followed_at_the_set_height(self):
        flight = Flight(make(), (-150, 0), (-90, 0), (-30, 0), (30, 0), (90, 0), (150, 0))
        self.assertTrue(flight.result["done"])
        self.assertEqual([], flight.result["hits"])
        cruising = [h - 100 for x in range(-90, 150, 20) for _, h in flight.at(x)]
        self.assertGreater(min(cruising), 11)
        self.assertLess(max(cruising), 24)

    def test_hill_is_crossed_without_touching_and_left_quickly(self):
        hill = lambda x, z: 100 + 45 * math.exp(-(x / 30) ** 2)
        flight = Flight(make(height=hill), (-170, 0), (-100, 0), (-40, 0), (40, 0), (100, 0), (170, 0))
        self.assertTrue(flight.result["done"])
        self.assertEqual([], flight.result["hits"])
        self.assertGreater(min(h for _, h in flight.at(0)), 145 + 5)
        self.assertLess(max(h for _, h in flight.at(150)), 100 + 30)   # 翻过山就降下来，不一路飞高

    def test_tall_pillar_is_passed_on_the_side_not_over_the_top(self):
        flight = Flight(make(items=[(-6, -6, 6, 6, 100, 190)]), (-170, 0), (-60, 0), (60, 0), (170, 0))
        self.assertTrue(flight.result["done"])
        self.assertEqual([], flight.result["hits"])
        self.assertGreater(min(abs(z) for z, _ in flight.at(0)), 6)
        self.assertLess(max(h for _, _, _, h in flight.path), 160)
        self.assertGreater(flight.count("低处绕过去"), 0)

    def test_does_not_loop_when_something_hangs_overhead(self):
        """起飞处头顶有大石板：原来会原地反复升，永远不往前走。"""
        flight = Flight(make(items=[(-190, -30, -120, 30, 118, 124)]), (-160, 0), (-60, 0), (60, 0), (160, 0))
        self.assertTrue(flight.result["done"])
        self.assertEqual([], flight.result["stuck"])
        self.assertLess(flight.result["seconds"], 120)

    def test_turns_are_followed_while_climbing(self):
        """一直在爬坡时也要跟着拐弯：原来连着按升降键就不转向，会冲出弯道几十米。"""
        slope = lambda x, z: 100 + .35 * (x + 200)
        flight = Flight(make(height=slope), (-170, -60), (-60, -60), (-60, 60), (60, 60), (60, -60), (170, -60))
        self.assertTrue(flight.result["done"])
        corners = [(-170, -60), (-60, -60), (-60, 60), (60, 60), (60, -60), (170, -60)]

        def off(x, z):
            best = math.inf
            for (ax, az), (bx, bz) in zip(corners, corners[1:]):
                dx, dz = bx - ax, bz - az
                t = min(1, max(0, ((x - ax) * dx + (z - az) * dz) / (dx * dx + dz * dz)))
                best = min(best, math.dist((x, z), (ax + t * dx, az + t * dz)))
            return best
        self.assertLess(max(off(x, z) for _, x, z, _ in flight.path), 30)

    def test_touches_flat_ground_when_unsure(self):
        """升降多了，推算慢慢没把握：找平地点一下重新定准。"""
        bumps = lambda x, z: 100 + 25 * (math.sin(x / 11) ** 2 if abs(x) < 120 else 0)
        flight = Flight(make(height=bumps), *[(x, 0) for x in range(-180, 181, 40)], *[(x, 60) for x in range(180, -181, -40)],
                        *[(x, 120) for x in range(-180, 181, 40)], *[(x, 180) for x in range(180, -181, -40)], tilt=17.)
        self.assertTrue(flight.result["done"])
        self.assertGreater(flight.count("已校准"), 0)
        self.assertEqual(0, flight.count("没碰到地面"))
        self.assertLess(max(h for _, _, _, h in flight.path), 100 + 25 + 45)

    def test_dragons_fly_it_too(self):
        hill = lambda x, z: 100 + 45 * math.exp(-(x / 30) ** 2)
        flight = Flight(make(height=hill), (-170, 0), (-100, 0), (-40, 0), (40, 0), (100, 0), (170, 0), kind=FIXED)
        self.assertTrue(flight.result["done"])
        self.assertEqual([], flight.result["hits"])
        self.assertEqual(FIXED, flight.world.rates.kind)

    def test_landing_halfway_and_taking_off_again_starts_from_the_ground(self):
        """能跑能飞的坐骑半路落了地、双击又飞起来：高度从脚下重新定，不接着用落地以前推算的那个。"""
        real, held, after = sim.navigator, [], []

        def navigator(world, ground, *args, **kwargs):
            nav = real(world, ground, *args, **kwargs)
            nav.summoned = lambda: held.pop() if held else None

            def tick(state):
                if not after and ground.data.world(world.x, world.y)[0] > -40 and state.mounted is True:
                    after.append(world.t)
                    world.forward(False)
                    world.z, held[:] = 100. + 6.6, [SUMMON_S + 1.2]          # 站在地上双击起飞，跃起 6.6 米
                    world.motion.stop()
                    nav._exact_book().anchor(150., sigma=3.)                 # 推算早就偏了
                    nav.flight.grounded += 1                                 # _takeoff_if_landed 认出落地、又飞了起来
            nav.on_tick = tick
            return nav
        with patch.object(sim, "navigator", navigator):
            flight = Flight(make(), (-150, 0), (-90, 0), (-30, 0), (30, 0), (90, 0), (150, 0), kind=FIXED)
        self.assertTrue(after and flight.result["done"])
        self.assertEqual([], held)
        late = [h - 100 for x in range(20, 150, 20) for _, h in flight.at(x)]
        self.assertGreater(min(late), 8)
        self.assertLess(max(late), 26)
        self.assertLess(abs(flight.result["gaps"][-1][0]), 6)

    def test_mounts_that_run_touch_down_and_go_on(self):
        """能跑能飞的坐骑一路点地校准：不能在地上跳着当自己在升，更不能当成卡住了。头两次双击没飞起来，以后每隔一次提示慢半拍。"""
        real, touches = sim.navigator, []

        def navigator(world, ground, *args, **kwargs):
            nav = real(world, ground, *args, **kwargs)
            nav.summoned, nav.on_tick, world.fails = world.summoned, lambda state: world.tick(nav), 2

            def leave_ground():
                touches.append(world.t)
                world.late = len(touches) % 2 == 0
                return world.leave_ground(nav)
            nav.exact_leave_ground = leave_ground
            return nav
        bumps = lambda x, z: 100 + 25 * (math.sin(x / 11) ** 2 if abs(x) < 120 else 0)
        with patch.object(sim, "navigator", navigator), patch.object(sim, "World", Runner), \
                patch("src.kibo.altitude_ledger.PRESS_ERROR_M", 3.5):     # 高度早点没把握，一路上才会多点几次
            flight = Flight(make(height=bumps), *[(x, 0) for x in range(-180, 181, 40)], *[(x, 60) for x in range(180, -181, -40)],
                            *[(x, 120) for x in range(-180, 181, 40)], *[(x, 180) for x in range(180, -181, -40)],
                            (-180, 120), (-180, 60), (-180, 0), tilt=1.5)  # 飞回起点，留够点地后继续观察的时间
        self.assertTrue(flight.result["done"])
        self.assertGreater(len(touches), 2)
        self.assertLess(touches[1], flight.result["seconds"] * .7)         # 点完还要飞好一段，才看得出高度接没接对
        self.assertEqual((0, 0), (flight.world.legs.hops, flight.count("人没动")))
        self.assertLess(np.percentile(flight.result["drift"], 90), 3)

    def test_running_into_an_unknown_wall_is_noticed(self):
        """数据里没有的墙：速度读数不会掉，靠位置和画面认出来，升过去。"""
        truth = make(items=[(0, -200, 6, 200, 100, 122)])
        flight = Flight(truth, (-170, 0), (-60, 0), (60, 0), (170, 0), blind=make())
        self.assertGreater(flight.count("顶住了"), 0)
        self.assertTrue(flight.result["done"])
        self.assertLess(flight.result["seconds"], 90)

    def test_height_error_stays_within_what_the_ledger_claims(self):
        hill = lambda x, z: 100 + 40 * math.exp(-((x + 60) / 25) ** 2) + 40 * math.exp(-((x - 70) / 25) ** 2)
        for seed in (1, 2, 3):
            flight = Flight(make(height=hill), (-180, 0), (-60, 0), (60, 0), (180, 0), (180, 80), (60, 80), (-60, 80), (-180, 80), seed=seed)
            gaps = flight.result["gaps"]
            self.assertLess(np.mean([abs(g) > 2 * max(s, 1.5) for g, s in gaps]), .1)


class ResetTest(unittest.TestCase):
    """换段、传送时高度怎么接。"""

    def nav(self, ground):
        world = sim.World(ground, px(0, 0), np.random.default_rng(1), region="test")
        return self.wire(sim.navigator(world, ground)), world

    @staticmethod
    def wire(nav):
        nav.owner_replay, nav.owner_route = True, route((0, 0), (100, 0))
        nav.exact_target, nav.remaining_index = px(100, 0), 0
        nav.owner_path = nav.owner_cum = None
        nav.owner_progress = 0.
        nav.last_route_position = ("test", *px(0, 0))
        return nav

    def test_next_segment_in_the_air_keeps_the_height(self):
        ground = make()
        nav, _ = self.nav(ground)
        nav._exact_book().anchor(150., sigma=2.)
        nav._owner_floor_reset()
        self.assertIsNone(nav.owner_alt)
        self.assertEqual(150., nav._exact_book().value)
        nav.flight.height = 50.
        self.assertAlmostEqual(nav.flight.cruise_height, nav._owner_takeoff_goal())   # 已经够高，不用再升

    def test_teleport_never_uses_the_height_left_from_before(self):
        """审查：先算起飞高度、后定落地高度时，会拿上一段的 250 米来算，结果一动不动就往山里飞。"""
        ground = make()
        nav, _ = self.nav(ground)
        nav._exact_book().anchor(250., sigma=2.)
        nav._owner_floor_reset()
        nav.flight.height, nav._owner_landed = 0., True
        goal = nav._owner_takeoff_goal()
        self.assertAlmostEqual(100., nav.owner_alt.value, delta=.1)
        self.assertGreaterEqual(goal, 14.9)
        self.assertFalse(nav._owner_landed)

    def test_gives_up_hovering_after_three_tries(self):
        ground = make()
        nav, _ = self.nav(ground)
        nav._owner_landed = True
        goals = [nav._owner_takeoff_goal() for _ in range(4)]
        self.assertTrue(all(g > 10 for g in goals[:3]))
        self.assertEqual(nav.flight.cruise_height, goals[3])

    def test_landing_on_a_platform_uses_the_known_landing_height(self):
        """传送点在 20 米高的台子上：脚下有台面和地面两层，用登记的落地高度认出是台面。"""
        ground = make(items=[(-4, -4, 4, 4, 100, 120)], places=[Place(2., 120., 2., "塔")])
        nav, _ = self.nav(ground)
        nav._exact_anchor(ground, *px(0, 0))
        self.assertAlmostEqual(120., nav.owner_alt.value, delta=.3)

    def test_setting_off_from_a_nest_on_top_of_a_rock(self):
        """刚在 20 米高的石头顶上捡过蛋：蛋巢多高是准的，从石头顶上算起，不能认成底下的地面。离开那里就不作数。"""
        ground = make(items=[(-4, -4, 4, 4, 104, 120)])
        nav, _ = self.nav(ground)
        nav._exact_anchor(ground, *px(0, 0))
        self.assertAlmostEqual(100., nav.owner_alt.value, delta=.3)              # 不说在哪捡的，就当在底下
        nav.exact_stood = (*px(1, 1), 120.)
        nav._exact_anchor(ground, *px(0, 0))
        self.assertAlmostEqual(120., nav.owner_alt.value, delta=.3)
        nav.exact_stood = (*px(40, 0), 120.)
        nav._exact_anchor(ground, *px(80, 0))
        self.assertAlmostEqual(100., nav.owner_alt.value, delta=.3)

    def test_summoning_the_mount_already_lifted_it(self):
        """长按空格召唤坐骑，坐骑出来以后空格还按着，人已经升了十米。原来从脚下地面算起，之后一路都飞高十米。"""
        ground = make()
        nav, _ = self.nav(ground)
        held = iter([1.5, None])
        nav.summoned = lambda: next(held)
        nav._exact_anchor(ground, *px(0, 0))
        self.assertAlmostEqual(110.2, nav.owner_alt.value, delta=.4)
        nav._exact_anchor(ground, *px(0, 0))                                     # 坐骑没下来过：还是从地面算
        self.assertAlmostEqual(100., nav.owner_alt.value, delta=.3)

    def test_a_long_summon_hold_is_still_known_well_enough_to_land_by(self):
        """群落循环按着空格一口气升三十来米：差的主要是坐骑几时出来，多按的那几秒只差速度的几厘。误差大过四米，落地就得一直按到碰着地。"""
        from src.kibo.flight_motion import summon_hold
        nav, _ = self.nav(make())
        nav.summoned = lambda: summon_hold(nav.flight_rates.model, 32.)
        nav._exact_anchor(make(), *px(0, 0))
        self.assertAlmostEqual(132., nav.owner_alt.value, delta=.5)
        self.assertTrue(1.5 < nav.owner_alt.sigma < 3.5, nav.owner_alt.sigma)

    def test_first_takeoff_of_a_run_is_long_enough_to_know_the_mount(self):
        """记着的是上一趟骑的那一类，这趟可能换了：没亲眼认过之前，第一次起飞按够能认出来的时间。"""
        from src.kibo.exact_follow import KIND_LEARN_S
        nav, _ = self.nav(make())
        rates = nav.flight_rates
        rates.kind, rates.sure = "吊挂", False
        self.assertAlmostEqual(KIND_LEARN_S, nav._exact_takeoff_seconds(3.))
        self.assertEqual(0., nav._exact_takeoff_seconds(0.))                     # 已经够高：不为了认坐骑硬升
        rates.learn_hover(980)
        self.assertTrue(rates.sure)
        self.assertLess(nav._exact_takeoff_seconds(3.), KIND_LEARN_S)

    def test_other_map_or_missing_data_leaves_the_old_flight_alone(self):
        nav, _ = self.nav(make())
        nav.exact_source = lambda region: None
        nav._exact_cache = None
        self.assertIsNone(nav._exact())
        nav.exact_source = lambda region: (_ for _ in ()).throw(OSError("坏了"))
        nav._exact_cache = None
        self.assertIsNone(nav._exact())
        nav.floor_follow = False
        self.assertIsNone(nav._exact())


class SettleTest(unittest.TestCase):
    def nav(self, kind=HANG):
        ground = make()
        world = sim.World(ground, px(0, 0), np.random.default_rng(1), kind=kind, blank=0.)
        return ResetTest.wire(sim.navigator(world, ground)), world

    def test_waits_for_the_climb_to_die_down_before_flying_on(self):
        for kind in (FIXED, HANG):
            with self.subTest(kind=kind):
                nav, world = self.nav(kind)
                nav._exact_press(1, 1.8, hover=True)
                gap = world.keys.pressed("forward") - world.keys.let_go("up")
                top = 5.5 if kind == FIXED else world.speed
                self.assertAlmostEqual(gap, top / BRAKE + .05, delta=.01)
                world.sleep(world.LAG)  # 模拟器里的按键延迟，到前进生效这一刻看竖直速度
                self.assertLess(abs(world.motion.vz), .3)

    def test_a_climb_in_the_middle_of_a_flight_does_not_wait(self):
        for late in (0., .05):                               # 松键以后还要取结果、记一笔，这一会儿不算停稳
            with self.subTest(late=late):
                nav, world = self.nav()
                take = nav.take_hold
                nav.take_hold = lambda: (world.sleep(late), take())[1] if late else take()
                world.forward(True)
                world.sleep(2.)
                nav._exact_press(1, 1., hover=True)
                self.assertAlmostEqual(late, world.keys.pressed("forward") - world.keys.let_go("up"), delta=.01)

    def test_a_press_that_did_nothing_is_not_waited_for(self):
        nav, world = self.nav()
        nav.take_hold = lambda: Hold(0., 0., False, False, idle=True)
        nav._climb(1., hover=True)
        self.assertEqual(world.keys.let_go("up"), world.clock())

    def test_a_ridden_mount_pauses_before_it_climbs(self):
        """2026-12-23 实飞：松开前进几毫秒后按空格，骑在背上的时快时慢，空 0.12 秒就每次都是慢的那种。吊挂的一毫秒不多等。"""
        for kind, gap in ((FIXED, .12), (HANG, 0.)):
            with self.subTest(kind=kind):
                nav, world = self.nav(kind)
                nav.flight_rates.kind = kind
                world.forward(True)
                world.sleep(2.)
                nav._exact_press(1, 1., hover=True)
                self.assertAlmostEqual(gap, world.keys.pressed("up") - world.keys.let_go("forward"), delta=.01)
                self.assertEqual(kind == FIXED, world.keys.rested(world.keys.let_go("up")))

    def test_the_pause_is_decided_after_letting_go(self):
        """游戏卡过一阵、助手自己松过前进，松开时又会补点一下 W：先问的话以为早停稳了，该空的那一下就漏了。"""
        nav, world = self.nav(FIXED)
        nav.flight_rates.kind = FIXED
        world.forward(True)
        world.sleep(1.)
        world.forward(False)
        world.sleep(1.)
        real = nav.forward
        nav.forward = lambda on: (world.forward(True), world.sleep(.05), real(on)) if not on else real(on)
        nav._exact_press(1, 1., hover=True)
        self.assertAlmostEqual(.12, world.keys.pressed("up") - world.keys.let_go("forward"), delta=.01)

    def test_a_takeoff_does_not_pause_again(self):
        nav, world = self.nav(FIXED)
        nav.flight_rates.kind = FIXED
        world.forward(True)
        world.sleep(1.)
        world.forward(False)
        world.sleep(1.)
        nav._exact_press(1, 1., hover=True)
        self.assertAlmostEqual(1., world.keys.pressed("up") - world.keys.let_go("forward"), delta=.01)

    def test_what_is_asked_for_is_what_is_climbed(self):
        """站着要升 10 米，升完往前飞三秒，一共就是 10 米；没认错类别的起飞也一样。"""
        for kind in (FIXED, HANG):
            with self.subTest(kind=kind):
                nav, world = self.nav(kind)
                rates = nav.flight_rates
                rates.kind, rates.level, rates.sure = kind, world.speed, True
                if kind == FIXED:
                    self.assertAlmostEqual(15 / 5.5, nav._exact_takeoff_seconds(15.), delta=.05)
                low = world.z
                nav._exact_press(1, rates.seconds(1, 10., False, rest=True), hover=True)
                world.sleep(3.)
                self.assertAlmostEqual(10., world.z - low, delta=.5)

    def test_height_stays_right_when_the_game_is_fickle(self):
        """骑在背上的，飞着停下来升八回，游戏时快时慢（空那一下就每回都慢）：每回升的都是要的那么多，推算也不越差越多。"""
        for seed in (1, 2, 3):
            ground = make()
            world = sim.World(ground, px(-190, 0), np.random.default_rng(seed), kind=FIXED, tilt=0., blank=0., fickle=.6)
            nav = ResetTest.wire(sim.navigator(world, ground))
            nav.flight_rates.kind, nav.flight_rates.level, nav.flight_rates.pitch = FIXED, world.speed, world.pitch
            world.z = world.eye[0] = 160.
            nav._exact_book().anchor(160., sigma=1.)
            for turn in range(8):
                world.forward(True)
                world.sleep(1.5)
                nav.flight_rates.level = world.speed
                low = world.z
                nav._exact_press(1, nav.flight_rates.seconds(1, 8., False, rest=nav._exact_slow()), hover=True)
                world.sleep(1.5)
                self.assertAlmostEqual(8., world.z - low, delta=1.2, msg=f"第 {turn + 1} 回")
                self.assertAlmostEqual(world.z, nav.owner_alt.value, delta=1.)
                nav._exact_press(-1, 1., hover=False)
                world.sleep(1.5)
                self.assertAlmostEqual(world.z, nav.owner_alt.value, delta=1.)

    def test_without_key_history_nothing_waits(self):
        nav, world = self.nav()
        nav.exact_settle()
        nav.flight_keys = None
        nav.exact_settle()
        self.assertEqual(world.clock(), 0.)

    def test_without_terrain_nothing_waits(self):
        nav, world = self.nav()
        nav.exact_source = lambda region: None
        nav._climb(1., hover=True)
        nav.exact_settle()
        self.assertEqual(world.keys.let_go("up"), world.clock())

    def test_first_level_flight_is_at_the_requested_clearance(self):
        for kind in (FIXED, HANG):
            with self.subTest(kind=kind):
                ground = make()
                flight = Flight(ground, (-60, 0), (0, 0), (60, 0), kind=kind, blank=0.)
                self.assertTrue(flight.result["done"])
                # 第一次向前移动，后面的升降还没机会修正起飞高度。
                start = flight.path[0][1]
                height = next(h for _, x, _, h in flight.path if x > start + .1)
                self.assertLess(abs(height - 100. - ground.clearance), 2.)


class ContactTest(ResetTest):
    """顶住、碰地时怎么改高度。"""

    def setUp(self):
        self.ground = make(items=[(10, -6, 20, 6, 100, 130)])
        self.navigator, self.world = self.nav(self.ground)
        self.book = self.navigator._exact_book()

    def contact(self, value, sigma=2.):
        self.book.anchor(value, sigma=sigma)
        self.navigator._exact_contact(self.ground, *px(5, 0))
        return self.book.value

    def test_plausible_height_is_kept(self):
        self.assertEqual(120., self.contact(120.))

    def test_slightly_above_the_top_comes_down_to_it(self):
        self.assertAlmostEqual(130., self.contact(134.), delta=.5)

    def test_far_above_everything_is_not_pulled_down(self):
        """撞上数据里没有的东西（空气墙）：原来会把高度改成地面，接着猛爬一百米。"""
        self.assertEqual(180., self.contact(180.))
        self.assertGreater(self.book.sigma, 5)

    def test_below_the_ground_is_lifted_to_it(self):
        self.assertAlmostEqual(100., self.contact(80.), delta=.5)

    def test_unknown_height_becomes_a_wide_guess(self):
        self.book.lose()
        self.navigator._exact_contact(self.ground, *px(5, 0))
        self.assertTrue(100 <= self.book.value <= 130)
        self.assertGreaterEqual(self.book.sigma, 8)

    def land(self, at, value, sigma=4.):
        """推算在 value 高，其实已经垂直落到地上。"""
        self.world.x, self.world.y = px(*at)
        self.world.past.clear(); self.world.past.append((0., self.world.x, self.world.y, self.world.z))
        self.world.noise = 0.
        self.book.anchor(value, sigma=sigma)
        self.navigator._exact_landed(self.ground, *px(*at))
        return self.book

    def fall(self, ground, start, real, seconds, at=(0, 0), blocked=True, last=1024):
        """推算在 start 高，按了 seconds 秒下降，其实落在 real 高的地方，画面停稳后才松键。"""
        self.navigator, self.world = self.nav(ground)
        self.ground, book = ground, self.navigator._exact_book()
        rates = self.navigator.flight_rates
        rates.kind, rates.level = HANG, 10.24
        self.world.x, self.world.y = px(*at)
        self.world.past.clear(); self.world.past.append((0., self.world.x, self.world.y, self.world.z))
        self.world.noise = self.world.work = 0.                  # 实飞：松开降到再按升只隔 0.12 秒
        self.navigator.exact_record = lambda **fields: self.noted.update(fields)
        self.noted = {}
        book.anchor(start, sigma=6.)
        self.world.keys.key("down", True)
        self.world.t += seconds
        self.world.keys.key("down", False)
        self.navigator._exact_hold = Hold(-10 * seconds, blocked, 1024, False, still_s=.12 if blocked else 0., last=last)
        self.world.t += .1
        self.navigator._exact_landed(ground, *px(*at))
        return book

    def test_height_error_is_measured_at_the_moment_of_contact(self):
        """按了 4 秒，画面停稳要大半秒：碰到地面时大约降了 30 米，不是 40 米。原来日志里的误差虚高十米。"""
        book = self.fall(make(), 131., 100., 4.)
        self.assertAlmostEqual(100., book.value, delta=.2)
        self.assertLess(abs(self.noted["exact_fix_gap"]), 2.5)
        self.assertEqual([round(v) for v in px(0, 0)], [round(v) for v in self.noted["exact_fix_at"]])

    def test_picks_the_layer_that_fits_the_fall(self):
        """落点旁边是十几米高的石台：按降了多少认出踩在台上，不是台下。原来会按多降了十米的推算去认，认成台下。"""
        book = self.fall(make(items=[(1, -20, 40, 20, 100, 111)]), 142., 111., 4.)
        self.assertAlmostEqual(111., book.value, delta=.5)

    def test_late_landing_is_on_whatever_comes_first_on_the_way_down(self):
        """落点的草在动，过了两三秒才认出停住（或者一直没认出）：推算早降到地底下了，不能照它去认成桥底下的地面。"""
        for blocked in (True, False):
            book = self.fall(make(items=[(-20, -20, 20, 20, 108, 111)]), 131., 111., 6., blocked=blocked)
            self.assertAlmostEqual(111., book.value, delta=.2)
            self.assertLess(book.sigma, 1.6)
        self.assertIsNone(self.noted["exact_fix_gap"])       # 没看出什么时候碰到的，说不出推算差多少

    def test_late_landing_beside_a_rock_stays_unsure(self):
        book = self.fall(make(items=[(2, -20, 40, 20, 100, 111)]), 131., 100., 6.)
        self.assertAlmostEqual(100., book.value, delta=.5)
        self.assertGreater(book.sigma, 2.)

    def test_next_climb_counts_from_a_stand_when_the_game_says_so(self):
        """落地时读数掉到 0：人站住了，马上再升不用掉头。读数还是全速：要先掉头，头半秒升不动。"""
        rises = []
        for last in (1024, 15, None):
            book = self.fall(make(), 131., 100., 4., last=last)
            self.world.keys.key("up", True); self.world.t += 1.; self.world.keys.key("up", False); self.world.t += 1.5
            rises.append(book.value - 100.)
        self.assertGreater(rises[1], rises[0] + 3.)
        self.assertAlmostEqual(rises[0], rises[2], delta=.1)

    def test_starting_under_the_bridge_lands_on_the_ground(self):
        book = self.fall(make(items=[(-20, -20, 20, 20, 125, 128)]), 115., 100., 5.)
        self.assertAlmostEqual(100., book.value, delta=.2)

    def test_flat_landing_settles_the_height(self):
        book = self.land((-60, 0), 105.)
        self.assertAlmostEqual(100., book.value, delta=.2)
        self.assertLess(book.sigma, 1.6)

    def test_landing_beside_a_rock_stays_unsure(self):
        """定位误差几米，说不清踩在石头上还是地上：高度挪过去，误差留着。"""
        rock = make(items=[(0, -20, 40, 20, 100, 107)])
        self.navigator, self.world = self.nav(rock)
        self.ground, self.book = rock, self.navigator._exact_book()
        self.assertGreater(self.land((0, 0), 104.).sigma, 1.6)


class Skyward(sim.World):
    """镜头朝着天：人上上下下，画面一点不动，重新放平才好。"""
    sky, levelled = True, 0

    def watcher(self, slowed):
        watch = super().watcher(slowed)
        real = watch._shift
        watch._shift = lambda a, b: .2 if self.sky else real(a, b)
        return watch

    def relevel(self):
        self.sky, self.levelled = False, self.levelled + 1


class TouchTest(unittest.TestCase):
    """轻点地面以后怎么再飞起来。"""

    def touch(self, kind, leave=None, known=True, above=12., mount=HANG, clearance=15., **land):
        """leave(world, nav)：点完地问的那一声。known：点地之前大概知道多高，不知道的也要降下来定准。above：点地之前真的离地几米。"""
        ground = make(**land)
        ground.clearance = clearance
        world = kind(ground, px(0, 0), np.random.default_rng(1), kind=mount, region="test")
        nav = ResetTest.wire(sim.navigator(world, ground))
        world.z = world.eye[0] = ground.surface(*px(0, 0)) + above
        nav.flight_rates.kind, nav.takeoff_pending = world.kind, False
        if known:
            nav._exact_book().anchor(world.z + 1., sigma=7.)
        if leave:
            nav.exact_leave_ground = lambda: leave(world, nav)
        if kind is Runner:
            nav.summoned = world.summoned
        nav.relevel = getattr(world, "relevel", None)
        self.assertTrue(nav._exact_touch(ground, *px(0, 0), ground.scale, unknown=not known))
        world.forward(False)
        world.sleep(1.5)
        return world, nav

    def test_a_mount_that_only_flies_just_climbs_again(self):
        for leave in (None, lambda world, nav: False):
            for known in (True, False):
                with self.subTest(asked=leave is not None, known=known):
                    world, nav = self.touch(sim.World, leave, known)
                    self.assertGreater(world.z, 112.)
                    self.assertAlmostEqual(world.z, nav.owner_alt.value, delta=2.)

    def test_nothing_seen_going_up_again_is_not_a_roof(self):
        """镜头朝天，回升按得久（骑在背上的，或者净空设得高）：画面一直没动，不能当成头顶有东西、把高度改低十几米。"""
        for mount in (FIXED, HANG):
            for clearance in (15., 20.):
                with self.subTest(mount=mount, clearance=clearance):
                    world, nav = self.touch(Skyward, above=45., mount=mount, clearance=clearance)
                    self.assertAlmostEqual(world.z, nav.owner_alt.value, delta=2.)

    def test_a_picture_that_never_moves_does_not_show_the_ground(self):
        """2026-12-23 实飞两次：镜头朝着天，降了两秒画面一动不动，被当成碰到地面，高度错了 28 米。
        接着升起来画面也不动，就知道是看不出来：高度照推算的接着算，镜头重新放平。"""
        for known in (True, False):
            with self.subTest(known=known):
                world, nav = self.touch(Skyward, known=known, above=45.)
                self.assertGreater(world.z, 125.)
                self.assertEqual(1, world.levelled)
                if known:
                    self.assertAlmostEqual(world.z, nav.owner_alt.value, delta=2.)
                    self.assertGreater(nav.owner_alt.sigma, 6.5)
                else:
                    self.assertIsNone(nav.owner_alt.value)
                nav.owner_progress += 45. / nav._exact().scale                    # 飞出一小段就再试，这回看得见了
                self.assertTrue(nav._exact_touch(nav._exact(), *px(0, 0), nav._exact().scale, unknown=not known))
                self.assertAlmostEqual(world.z, nav.owner_alt.value, delta=2.)
                self.assertEqual(1, world.levelled)

    def test_starting_right_above_the_ground_is_still_a_touch(self):
        """本来就贴着地：往下降画面当然不动，接着升起来动了，就是真碰到了。"""
        for known in (True, False):
            with self.subTest(known=known):
                world, nav = self.touch(sim.World, known=known, above=.1)
                self.assertAlmostEqual(world.z, nav.owner_alt.value, delta=2.)
                self.assertLess(nav.owner_alt.sigma, 2.)

    def test_a_mount_that_runs_is_not_held_up_from_the_ground(self):
        """点完地它已经在地上跑了，按住空格只是跳：原来照样按三秒多，高度账一路往上加，人还在地上。"""
        for known in (True, False):
            with self.subTest(known=known):
                world, nav = self.touch(Runner, known=known)
                self.assertGreater(nav.owner_alt.value - world.z, 8.)    # 没人管的话就是这样
                world, nav = self.touch(Runner, Runner.leave_ground, known)
                self.assertEqual((0, False), (world.legs.hops, world.running))
                for _ in range(2):                                       # 当场就从脚下定准了：等主循环要隔两拍，正好丢了定位就漏记一截
                    self.assertAlmostEqual(world.z, nav.owner_alt.value, delta=1.)
                    self.assertTrue(nav.takeoff_pending)
                    self.assertEqual(nav.flight.grounded, nav.ground_seen)
                    nav._owner_takeoff_goal()                            # 主循环接着往上升，不会再定一次

    def test_losing_the_position_right_after_the_takeoff(self):
        """在坡上，飞起来那一刻正好丢了定位：照落地时认出来的高度定，不能等找回来再定，那时刚升的一截就漏记了。"""
        def leave(world, nav):
            ran = world.leave_ground(nav)
            nav.state = lambda: SimpleNamespace(located=False, region=None, x=None, y=None)
            return ran
        world, nav = self.touch(Runner, leave, height=lambda x, z: 100 + .3 * (x + 200))
        self.assertAlmostEqual(world.z, nav.owner_alt.value, delta=1.5)
        self.assertTrue(nav.takeoff_pending)

    def test_every_touch_may_climb_as_often_as_a_first_takeoff(self):
        """原地升了几次还不够高就先往前飞：这个次数每次点完地重新数，不然第四次点地起就贴着地往前飞。"""
        def leave(world, nav):
            nav._exact_takeoffs = 3
            return world.leave_ground(nav)
        world, nav = self.touch(Runner, leave)
        nav.flight.height = nav.owner_alt.value - 100.
        self.assertGreater(nav._owner_takeoff_goal(), nav.flight.cruise_height + 3.)

    def test_unsure_where_it_landed_stays_unsure_in_the_air(self):
        """身边高低不平，说不准踩着哪个面：飞起来再定一遍，也不会更有把握。"""
        for unsure in (1., 5., 26.):
            with self.subTest(unsure), patch.object(
                    ExactFollow, "_exact_landed", lambda nav, ground, x, y: nav._exact_book().land(100., sigma=unsure)):
                world, nav = self.touch(Runner, Runner.leave_ground)
                self.assertAlmostEqual(min(unsure, 6.), nav.owner_alt.sigma, delta=.8)

    def test_a_takeoff_that_did_not_show_yet_is_left_to_the_main_loop(self):
        """双击没飞起来，或者提示还没变：不能当自己已经在天上了，也不许再按住空格。"""
        for state in ("fails", "late"):
            with self.subTest(state), patch.object(Runner, state, 1):
                world, nav = self.touch(Runner, Runner.leave_ground)
                self.assertEqual((0, True, 0), (world.legs.hops, nav.flight.awaiting_takeoff, nav.flight.grounded))
                self.assertAlmostEqual(100., nav.owner_alt.value, delta=1.)
                self.assertFalse(nav.takeoff_pending)


class RoofTest(ResetTest):
    """头顶有东西时的高度：账本不能照着按键一直往上加。"""

    def setUp(self):
        self.ground = make(items=[(-20, -20, 20, 20, 127, 142)])
        self.navigator, self.world = self.nav(self.ground)
        rates = self.navigator.flight_rates
        rates.kind, rates.level = HANG, 10.24
        self.book = self.navigator._exact_book()

    def test_height_stops_under_the_slab(self):
        self.book.anchor(110., rest=True)
        self.navigator._exact_lid(self.ground, *px(0, 0))
        self.world.keys.key("up", True)
        self.world.t += 5.
        self.assertAlmostEqual(125., self.book.value, delta=.6)          # 底面 127，人高 2 米

    def test_out_in_the_open_there_is_no_limit(self):
        self.book.anchor(110.)
        self.navigator._exact_lid(self.ground, *px(0, 0))
        self.navigator._exact_lid(self.ground, *px(60, 0))
        self.world.keys.key("up", True)
        self.world.t += 5.
        self.assertGreater(self.book.value, 145.)

    def test_above_the_slab_there_is_no_limit(self):
        self.book.anchor(150.)
        self.navigator._exact_lid(self.ground, *px(0, 0))
        self.world.keys.key("up", True)
        self.world.t += 3.
        self.assertGreater(self.book.value, 170.)

    def test_nobody_gets_above_the_flight_ceiling(self):
        """弗利斯山顶：限高 380 米，账本却推到 389 米，之后照着它往山里降。"""
        high = make(limit=140.)
        nav, world = self.nav(high)
        nav.flight_rates.kind, nav.flight_rates.level = HANG, 10.24
        book = nav._exact_book()
        book.anchor(120., rest=True)
        nav._exact_lid(high, *px(0, 0))
        world.keys.key("up", True); world.t += 5.
        self.assertAlmostEqual(139., book.value, delta=.2)
        under = make(limit=140., items=[(-20, -20, 20, 20, 127, 142)])
        nav, world = self.nav(under)
        nav.flight_rates.kind, nav.flight_rates.level = HANG, 10.24
        book = nav._exact_book()
        book.anchor(110., rest=True)
        nav._exact_lid(under, *px(0, 0))
        world.keys.key("up", True); world.t += 5.
        self.assertAlmostEqual(125., book.value, delta=.6)               # 先碰到的是石板

    def test_deck_under_the_feet_is_not_overhead(self):
        """站在桥面、木栈道上起飞：脚下那层板子不是头顶的东西。模拟里原来被压在板子底下，一路爬到一百四十米。"""
        deck = make(items=[(-20, -20, 20, 20, 110, 111.5)])
        nav, world = self.nav(deck)
        nav.flight_rates.kind, nav.flight_rates.level = HANG, 10.24
        for start in (111.5, 111.1, 112.4):
            nav._exact_book().anchor(start, rest=True)
            nav._exact_lid(deck, *px(0, 0))
            world.keys.key("up", True); world.t += 2.; world.keys.key("up", False); world.t += 1.
            self.assertGreater(nav._exact_book().value, start + 15.)

    def test_climbing_in_under_the_edge(self):
        """斜着升进石板底下：认出头顶有东西时，推算已经比底面高出一点，压回底面下。"""
        self.navigator._exact_course = 90.
        self.book.anchor(118.)
        self.world.keys.key("forward", True); self.world.keys.key("up", True)
        self.world.t += 1.5
        self.assertGreater(self.book.value, 125.2)
        self.assertLess(self.book.value, 129.)
        self.navigator._exact_lid(self.ground, *px(0, 0))
        self.world.t += 1.
        self.assertAlmostEqual(125., self.book.value, delta=.6)

    def test_takeoff_stays_below_the_slab(self):
        """弗利斯第 1 段第 16 点会传到这样的站：原来一口气升过去，账本偏高三四十米，之后往山里降。"""
        self.navigator._owner_landed = True
        goal = self.navigator._owner_takeoff_goal()
        self.assertGreater(goal, 10.)
        self.assertLess(goal, 22.)                                        # 100 米的地面，底面 127 再留 6 米

    def test_knows_whether_anything_can_be_overhead(self):
        """原地升之前问一次：数据里头顶空着，画面静下来也不是顶到了东西。说不准时当有。"""
        nav, book = self.navigator, self.book
        nav._owner_xy = px(0, 0)
        self.assertTrue(nav.exact_roof_near())               # 高度还不知道
        book.anchor(110.)
        self.assertTrue(nav.exact_roof_near())               # 石板底下
        book.anchor(160.)
        self.assertFalse(nav.exact_roof_near())              # 已经在石板上面
        nav._owner_xy = px(-200, 0)
        book.anchor(110.)
        self.assertFalse(nav.exact_roof_near())              # 旁边的空地
        self.ground.data.limit_y = 130.
        self.assertTrue(nav.exact_roof_near())               # 快到限高了

    def test_climbing_beside_the_slab_is_counted_in_full(self):
        """捡蛋实飞：飞过来时头顶有块伸出来的石头，停到它旁边再升，还照「最高只能到石头底下」算，升了 80 米只记了 39 米，接着一直按到限高。"""
        from src.tasks.KiboRouteTask import _EggHands
        nav, world, book = self.navigator, self.world, self.book
        nav.flight_rates.kind, nav.flight_rates.level = HANG, 10.24
        book.anchor(110.)
        nav._exact_lid(self.ground, *px(0, 0))                             # 飞过石板底下
        nav._climb = lambda seconds, hover: (world.keys.key("up", True), setattr(world, "t", world.t + seconds), world.keys.key("up", False))
        at = SimpleNamespace(located=True, region="test", x=px(-200, 0)[0], y=px(-200, 0)[1], heading=0.)
        hands = _EggHands(SimpleNamespace(sleep=None, log_info=None), nav, lambda: at, "test")
        self.assertFalse(hands.lift(1, 5.))
        world.t += 1.
        self.assertAlmostEqual(110. + 5. * 10.24, book.value, delta=1.5)
        self.assertFalse(nav.exact_roof_near())                            # 问的也是现在站的地方

    def test_bumping_into_something_unknown_overhead(self):
        """数据里没有的东西挡在头顶：按碰到那一刻算，画面停稳要大半秒，那一段不算升。"""
        nav, world = self.nav(make())
        book, rates = nav._exact_book(), nav.flight_rates
        rates.kind, rates.level = HANG, 10.24
        book.anchor(110., rest=True)
        world.keys.key("up", True)
        world.t += 4.
        world.keys.key("up", False)
        nav._exact_after_hold(Hold(40., True, 1024, False, still_s=2.), 1)
        self.assertAlmostEqual(110. + 10.24 * 1.0, book.value, delta=2.)
        world.t += 2.
        self.assertAlmostEqual(110. + 10.24 * 1.0, book.value, delta=2.)  # 松键后的惯性顶着东西，也不算
        self.assertGreaterEqual(book.sigma, 2.)

    def test_a_press_without_effect_is_not_counted(self):
        self.book.anchor(110.)
        self.world.keys.key("up", True)
        self.world.t += 1.6
        self.world.keys.key("up", False)
        self.navigator._exact_after_hold(Hold(0., False, None, False, idle=True), 1)
        self.assertAlmostEqual(110., self.book.value, delta=.6)

    def test_stuck_in_the_branches_is_handed_over(self):
        """连着两次按键都没起作用：人卡住了，别在这里耗着。"""
        for _ in range(2):
            self.assertFalse(self.navigator._exact_quit)
            self.world.keys.key("up", True); self.world.t += 1.6; self.world.keys.key("up", False)
            self.navigator._exact_after_hold(Hold(0., False, None, False, idle=True), 1)
        self.assertTrue(self.navigator._exact_quit)
        self.navigator._exact_reset()
        self.assertFalse(self.navigator._exact_quit)

    def test_working_press_clears_the_count(self):
        idle, fine = Hold(0., False, None, False, idle=True), Hold(9., False, 1024, False)
        for hold in (idle, fine, idle):
            self.world.keys.key("up", True); self.world.t += 1.6; self.world.keys.key("up", False)
            self.navigator._exact_after_hold(hold, 1)
        self.assertFalse(self.navigator._exact_quit)


class StalledTest(ResetTest):
    """按着前进却没往前走，才算顶住。"""

    def setUp(self):
        self.ground = make()
        self.navigator, self.world = self.nav(self.ground)
        rates = self.navigator.flight_rates
        rates.kind, rates.level = HANG, 10.24
        self.navigator.forward_held = lambda: True
        self.navigator.scene_still = lambda: 9.
        self.navigator._exact_book().anchor(140.)
        self.x = 0.

    def fly(self, seconds, moving=True):
        """往前飞这么久，返回途中有没有判成顶住。"""
        stalled = False
        for _ in range(round(seconds / .1)):
            self.world.t += .1
            self.x += .9 if moving else 0.
            stalled |= self.navigator._exact_stalled(self.world.t, *px(self.x, 0), self.ground.scale)
        return stalled

    def test_a_real_wall(self):
        self.world.keys.key("forward", True)
        self.assertFalse(self.fly(2.))
        self.assertTrue(self.fly(2., moving=False))

    def test_sliding_along_a_wall(self):
        """实飞 2215 秒起：贴着空气墙每秒倒退 0.9 米，画面还在动，十八秒都没认出来。"""
        self.navigator.scene_still = lambda: 0.
        self.world.keys.key("forward", True)
        self.fly(3.)
        found = False
        for _ in range(40):
            self.world.t += .1
            self.x -= .09
            found = found or self.navigator._exact_stalled(0., *px(self.x, 0), self.ground.scale)
        self.assertTrue(found)

    def test_frozen_position_with_a_moving_picture_is_not_a_wall(self):
        """只有位置不动、画面还在走：小地图定位卡住了，不算顶住。"""
        self.navigator.scene_still = lambda: 0.
        self.world.keys.key("forward", True)
        self.fly(3.)
        self.assertFalse(self.fly(6., moving=False))

    def test_turning_back_at_a_corner_is_not_a_wall(self):
        """掉头时三秒前后的位置很近，但一路都在走。"""
        self.navigator.scene_still = lambda: 0.
        self.world.keys.key("forward", True)
        stalled = False
        for k in range(60):
            self.world.t += .1
            a = min(math.pi, max(0., (k - 15) * .1))
            x, z = (.9 * k, 0.) if k < 15 else (13.5 + 9 * math.sin(a) - .9 * max(0, k - 46), 9 - 9 * math.cos(a))
            stalled |= self.navigator._exact_stalled(0., *px(x, z), self.ground.scale)
        self.assertFalse(stalled)

    def test_old_position_after_a_hiccup_is_not_a_wall(self):
        """实飞 20261222_115306 第 374 秒：软件三秒没转，醒来读到的还是三秒前的位置，以为没往前走。"""
        self.navigator.scene_still = lambda: None                      # 画面也看不出来
        self.world.keys.key("forward", True)
        self.fly(3.)
        self.world.t += 3.1
        self.navigator._exact_age = 3.
        self.assertFalse(self.navigator._exact_stalled(0., *px(self.x, 0), self.ground.scale))
        self.navigator._exact_age, self.x = .2, self.x + 30.
        self.assertFalse(self.fly(1.))

    def test_game_freeze_is_not_a_wall(self):
        """实飞 20261222_143632 第 368 秒：游戏卡了两秒半，人没动，醒来的位置标着是新的，按时间算却该飞出 25 米。离地 26 米，四周什么都没有。"""
        self.navigator.scene_still = lambda: None
        self.world.keys.key("forward", True)
        self.fly(3.)
        self.world.t += 2.6
        self.navigator._exact_age = .2
        self.assertFalse(self.navigator._exact_stalled(0., *px(self.x, 0), self.ground.scale))
        self.assertFalse(self.fly(4.))

    def test_a_wall_right_after_a_freeze_is_still_found(self):
        self.world.keys.key("forward", True)
        self.fly(3.)
        self.world.t += 2.6
        self.assertTrue(self.fly(3., moving=False))

    def test_pauses_do_not_delay_it(self):
        """导航的钟扣掉暂停过的时间，按键记录不扣：停过一次 20 秒以后，原来要 19 秒才认得出顶住。"""
        self.navigator.clock = lambda: self.world.t - 20.
        self.world.keys.key("forward", True)
        self.fly(2.)
        stalled = False
        for _ in range(20):
            self.world.t += .1
            stalled |= self.navigator._exact_stalled(self.navigator.clock(), *px(self.x, 0), self.ground.scale)
        self.assertTrue(stalled)

    def test_setting_off_again_after_climbing_on_the_spot(self):
        """实飞 20261222_103841 第 430 秒：离地 42 米、前面什么都没有，停下来升完刚往前飞就判成顶住。"""
        self.world.keys.key("forward", True)
        self.fly(2.)
        self.world.keys.key("forward", False)
        self.world.t += 2.1
        self.world.keys.key("forward", True)
        self.assertFalse(self.fly(.9, moving=False))         # 起步、定位慢半拍：看不出在走
        self.assertFalse(self.fly(2.))


class LiftTest(ResetTest):
    """顶住以后抬升，几次算一次机会。"""

    def setUp(self):
        self.ground = make()
        self.navigator, self.world = self.nav(self.ground)
        rates = self.navigator.flight_rates
        rates.kind, rates.level = HANG, 10.24
        self.book = self.navigator._exact_book()
        self.book.anchor(120., sigma=2.)

    def lift(self, x):
        self.book.anchor(120., sigma=2.)
        return self.navigator._exact_lift(*px(x, 0), self.ground.scale, self.ground)

    def test_three_times_at_one_place(self):
        self.assertEqual([True, True, True], [self.lift(0.) for _ in range(3)])

    def test_new_place_gets_new_tries(self):
        """补飞整段只有一个航点：换了地方还算同一次机会的话，飞到第二处障碍就没得抬了。"""
        for x in (0., 0., 0., 40., 40., 40.):
            self.assertTrue(self.lift(x))
            self.assertFalse(self.navigator._exact_quit)

    def test_not_for_ever(self):
        for x in range(0, 40 * 12, 40):
            if not self.lift(float(x % 160)) or self.navigator._exact_quit:
                break
        else:
            self.fail("一直在抬升")

    def test_wall_that_is_not_in_the_data_is_given_up(self):
        """空气墙：升到比身边什么都高还是过不去。原来接着侧绕、后退，又耗掉一分钟。"""
        for _ in range(3):
            self.lift(0.)
        self.assertTrue(self.lift(0.))
        self.assertTrue(self.navigator._exact_quit)

    def test_wall_in_the_data_goes_to_the_old_way_round(self):
        ground = make(items=[(4, -40, 30, 40, 100, 180)])
        for _ in range(3):
            self.book.anchor(120., sigma=2.)
            self.navigator._exact_lift(*px(0, 0), ground.scale, ground)
        self.book.anchor(120., sigma=2.)
        self.assertFalse(self.navigator._exact_lift(*px(0, 0), ground.scale, ground))
        self.assertFalse(self.navigator._exact_quit)


class RoofLiftTest(LiftTest):
    def test_the_lift_after_backing_off_is_long_enough(self):
        """头顶刚被挡过、又顶住：退开再原地升。这时早停稳了，骑在背上的要照慢的算，不然少升三成。"""
        for kind in (FIXED, HANG):
            with self.subTest(kind=kind):
                self.setUp()
                nav, world = self.navigator, self.world
                world.kind = nav.flight_rates.kind = kind
                nav.flight_rates.level = world.speed
                nav._exact_front = lambda *_: 121.
                nav._exact_roof_t = world.clock()
                world.z = world.eye[0] = 120.
                self.assertTrue(self.lift(0.))
                self.assertAlmostEqual(120. + 121. + 9. - 120., world.z, delta=1.)


    def test_the_shortest_lift_is_as_high_for_either_kind(self):
        """顶住数据里没有的墙，算出来只差一点点：两类坐骑头一下都升够七八米，不能骑在背上的只升四米、多顶一次。"""
        for kind in (FIXED, HANG):
            with self.subTest(kind=kind):
                self.setUp()
                nav, world = self.navigator, self.world
                world.kind = nav.flight_rates.kind = kind
                nav.flight_rates.level = world.speed
                nav._exact_front = lambda *_: 112.
                world.z = world.eye[0] = 120.
                self.lift(0.)
                self.assertGreater(world.z, 126.)


class OldGroundTest(ResetTest):
    """手上的地形是上一版的（ground_doubt）。"""

    def start(self, age="old"):
        self.low, self.high = make(20.), make(30.)
        self.navigator, self.world = self.nav(self.low)
        self.raised = []
        self.navigator.exact_source = lambda region: self.high if self.raised else self.low
        self.navigator.exact_rough = lambda region: age
        self.navigator.exact_raise = lambda: self.raised.append(True)
        self.navigator.owner_actions, self.navigator.owner_index = (), 0

    def measured(self, x, off):
        """在 x 处垂直降到地面，推算差 off 米；再飞一分钟。"""
        nav, spot = self.navigator, px(x, 0)
        self.world.x, self.world.y = spot
        self.world.z, book = 100., nav._exact_book()
        book.anchor(100. - off, sigma=2.)
        self.world.sleep(1.)
        nav.state = lambda: MapState("test", *spot, 0., 1., True, self.low.scale, None, self.world.t, True)
        nav._exact_hold = Hold(-10., True, 1024, False)
        with patch.object(nav.flight_keys, "let_go", return_value=self.world.t), patch.object(nav.flight_keys, "pressed", return_value=self.world.t - .5):
            nav._exact_landed(nav._exact(), *spot)

    def test_two_places_off_flies_higher_and_stays_low_flying(self):
        for off, age, high in ((12., "old", 30.), (12., "abroad", 30.), (12., "", 20.), (3., "old", 20.)):
            with self.subTest(off=off, age=age):
                self.start(age)
                self.measured(-100., off)
                self.measured(60., off)
                self.world.sleep(61.)
                self.navigator._exact_step(*px(60, 0), self.low.scale, self.low)
                self.assertEqual(high, self.navigator._exact().clearance)
                self.assertEqual(int(high == 30.), len(self.raised))

    def egg(self, x, off):
        """在 x 处照蛋图标量出高度，推算差 off 米。"""
        nav, spot = self.navigator, px(x, 0)
        nav._exact_book().anchor(120. - off, sigma=2.)
        nav.nest_height = lambda *_: (120., .5)
        nav._exact_nest(*spot, self.low.scale)

    def after_a_minute(self):
        self.navigator.nest_height = None
        self.world.sleep(61.)
        self.navigator._exact_step(*px(80, 0), self.low.scale, self.low)
        return self.navigator._exact().clearance

    def test_heights_from_eggs_count_too(self):
        self.start()
        self.egg(-80., 12.)
        self.egg(80., 12.)
        self.assertEqual(30., self.after_a_minute())

    def test_a_frozen_game_is_not_a_changed_map(self):
        """游戏卡过一下，推算的高度本来就会偏。"""
        self.start()
        self.egg(-80., 12.)
        self.egg(80., 12.)
        self.navigator.exact_froze(self.world.t - 2., self.world.t)
        self.assertEqual(20., self.after_a_minute())

    def test_no_higher_copy_goes_on_with_the_one_at_hand(self):
        """高一点的那份读不出来：照手上这份接着飞，这一趟不断。"""
        for broken in (Mock(side_effect=MemoryError), Mock(return_value=None)):
            with self.subTest(broken):
                self.start()
                self.egg(-80., 12.)
                self.egg(80., 12.)
                self.navigator._exact()
                self.navigator.exact_source = broken
                self.assertEqual(20., self.after_a_minute())
                broken.assert_called()


class BlindTest(ResetTest):
    """定位丢了，还要往前滑几秒：先看前面的地够不够低。"""

    def setUp(self):
        self.ground = make(height=lambda x, z: 100. + 25. * min(1., max(0., (x + 4) / 8.)))
        self.navigator, self.world = self.nav(self.ground)
        rates = self.navigator.flight_rates
        rates.kind, rates.level = HANG, 10.24
        self.book = self.navigator._exact_book()
        self.world.rates.kind = HANG

    def lose(self, x, z):
        self.world.x, self.world.y = px(x, 0)
        self.world.z = z
        self.book.anchor(z, sigma=1.)
        self.navigator._owner_xy = px(x, 0)
        self.navigator._exact_course = 90.
        self.world.forward(True)
        before = self.world.taps
        self.navigator._exact_blind()
        return self.world.taps - before

    def test_climbs_before_gliding_into_a_rise(self):
        """实飞 1138 秒：正要爬坡时丢了定位，盲飞三秒，净空吃光，擦到草地上。"""
        self.assertEqual(1, self.lose(-25., 118.))
        self.world.sleep(2.)
        self.assertGreater(self.book.value, 128.)

    def test_nothing_to_do_when_high_enough(self):
        self.assertEqual(0, self.lose(-25., 135.))

    def test_nothing_to_do_on_flat_ground(self):
        self.assertEqual(0, self.lose(-150., 115.))

    def test_unknown_height_or_course(self):
        self.assertEqual(1, self.lose(-25., 118.))
        self.book.lose()
        self.navigator._exact_blind()                      # 不知道多高：照原来的办法滑，不报错
        self.navigator._exact_course = None
        self.book.anchor(118.)
        self.navigator._exact_blind()


class CruiseTest(unittest.TestCase):
    """有一片小地图上什么也认不出来：照推算的位置接着沿线飞出去，不原地干等四十秒。"""

    def test_flies_through_a_patch_without_a_position(self):
        """2026-12-23 实飞 064739：画线飞，同一片墨绿的小地图里丢了三次，两次干等四十秒、传送回来，那个点跳过。"""
        flight = Flight(make(), *[(x, 0) for x in range(-170, 171, 68)], dark=[(*px(0, 0), 40.)])
        self.assertTrue(flight.result["done"])
        self.assertEqual(([], []), (flight.result["stuck"], flight.result["hits"]))
        self.assertLess(flight.result["seconds"], 60)
        self.assertEqual(1, flight.count("照推算的位置接着沿线飞"))
        self.assertEqual(1, flight.count("认出位置了"))
        self.assertLess(max(abs(z) for x in range(-40, 60, 10) for z, _ in flight.at(x)), 12)

    def test_wrong_positions_inside_the_patch_are_ignored(self):
        """没有纹理的地方偶尔会认到别处去：信了就会照着那里的地形拐弯、下降。"""
        for seed in (1, 4, 5):
            flight = Flight(make(), *[(x, 0) for x in range(-170, 171, 68)], seed=seed, dark=[(*px(0, 0), 36.)], fooled=.4)
            self.assertTrue(flight.result["done"])
            self.assertEqual(([], []), (flight.result["stuck"], flight.result["hits"]))
            self.assertGreater(flight.count("先不信"), 0)
            self.assertLess(max(abs(z) for _, _, z, _ in flight.path), 25)

    def test_the_arrow_is_not_needed(self):
        """真记录里四分之一的画面读不出小地图箭头：那几眼的位置照样要记，不然攒不够，丢的那一刻还不知道镜头朝哪。"""
        for seed in (1, 2, 3):
            flight = Flight(make(), *[(x, 0) for x in range(-170, 171, 68)], seed=seed, dark=[(*px(0, 0), 36.)], arrowless=.7)
            self.assertTrue(flight.result["done"])
            self.assertEqual(([], []), (flight.result["stuck"], flight.result["hits"]))
            self.assertEqual(1, flight.count("照推算的位置接着沿线飞"))

    def test_follows_the_bend_inside_the_patch(self):
        flight = Flight(make(), (-170, -60), (-60, -60), (0, -60), (0, 60), (0, 170), dark=[(*px(0, -55), 32.)])
        self.assertTrue(flight.result["done"])
        self.assertEqual(([], []), (flight.result["stuck"], flight.result["hits"]))
        self.assertLess(max(x for _, x, _, _ in flight.path), 25)

    def test_climbs_on_the_spot_before_a_hill_it_cannot_see(self):
        hill = lambda x, z: 100 + 22 * math.exp(-((x - 10) / 18) ** 2)
        for seed in (1, 2, 3):
            flight = Flight(make(height=hill), *[(x, 0) for x in range(-170, 171, 68)], seed=seed, dark=[(*px(-5, 0), 34.)])
            self.assertTrue(flight.result["done"])
            self.assertEqual(([], []), (flight.result["stuck"], flight.result["hits"]))

    def test_does_not_fly_blind_at_a_cliff(self):
        cliff = lambda x, z: 100. if x < 20 else 190.
        flight = Flight(make(height=cliff), *[(x, 0) for x in range(-170, 171, 68)], dark=[(*px(0, 0), 60.)])
        self.assertEqual([], flight.result["hits"])
        self.assertEqual(0, flight.count("认出位置了"))
        self.assertGreater(flight.count("按被困处理"), 0)
        self.assertGreater(flight.count("才够高，先原地升"), 0)
        self.assertEqual(0, flight.count("停了一阵"))          # 自己升了四五秒，画面一直在动，不是停住

    def test_a_patch_too_wide_ends_in_the_old_way(self):
        flight = Flight(make(), *[(x, 0) for x in range(-190, 191, 38)], dark=[(*px(30, 0), 130.)])
        self.assertEqual([], flight.result["hits"])
        self.assertGreater(flight.count("停下等"), 0)
        # 路上过了两三个航点，每过一个不能又从头等起
        lost = flight.when("照推算的位置接着沿线飞")
        self.assertLess(flight.when("重启定位") - lost, 13.5); self.assertLess(flight.when("按被困处理") - lost, 42.)

    def test_picture_gone_right_after_a_waypoint(self):
        """过了一个航点、正好拿不到画面，停下等：重启定位、按被困处理还是从丢的那一刻算起，不能从头等。"""
        real, passed = sim.navigator, []

        def wired(world, *args, **kwargs):
            nav = real(world, *args, **kwargs); point = nav._point
            nav._point = lambda *a, **k: (passed.append(world.t), point(*a, **k))[1]
            nav.was_blind = lambda: len(passed) > 5 and world.t < passed[5] + 6.
            return nav
        with patch.object(sim, "navigator", wired):
            flight = Flight(make(), *[(x, 0) for x in range(-190, 191, 38)], dark=[(*px(30, 0), 130.)])
        lost = flight.when("照推算的位置接着沿线飞")
        self.assertGreater(passed[5], lost + 1.)
        self.assertLess(flight.when("重启定位") - lost, 13.5); self.assertLess(flight.when("按被困处理") - lost, 42.)

    def test_stops_when_the_picture_stands_still(self):
        """画面定住了：游戏卡着，或者取不到新画面。看不见就不能再往前。"""
        real, still = sim.World.picture, np.zeros((90, 160, 3), np.uint8)
        with patch.object(sim.World, "picture", lambda world: still if world.fix is None else real(world)):
            flight = Flight(make(), *[(x, 0) for x in range(-170, 171, 68)], dark=[(*px(0, 0), 40.)])
        self.assertGreater(flight.count("停下等（拿不到新画面）"), 0)
        lost = flight.when("照推算的位置接着沿线飞")
        self.assertLess(flight.when("停下等（拿不到新画面）") - lost, 3.)

    def test_lost_while_still_swinging_after_takeoff(self):
        """2026-12-23 实飞 064739：传送下来镜头和人差 47 度，起飞后左右摆了五六秒，还没直飞过就进了认不出位置的地方。"""
        for seed in (1, 2, 3):
            flight = Flight(make(), *[(x, 0) for x in range(-170, 171, 68)], seed=seed, askew=150., dark=[(*px(-85, 0), 36.)])
            self.assertTrue(flight.result["done"])
            self.assertEqual(([], []), (flight.result["stuck"], flight.result["hits"]))
            self.assertEqual(1, flight.count("照推算的位置接着沿线飞"))

    def test_never_descends_without_a_position(self):
        """飞得正高的时候丢了：接着平飞，认出来再降。"""
        drop = lambda x, z: 160. if x < -30 else 100.
        flight = Flight(make(height=drop), *[(x, 0) for x in range(-170, 171, 68)], dark=[(*px(10, 0), 35.)])
        self.assertTrue(flight.result["done"])
        lost, back = flight.when("照推算的位置接着沿线飞"), flight.when("认出位置了")
        high = [h for t, _, _, h in flight.path if lost + 2. < t < back]       # 丢之前正往下降的，松键后还会滑一小截
        self.assertGreater(high[0], 140.); self.assertGreater(min(high), high[0] - .5)


class DeadTrackTest(unittest.TestCase):
    """丢了定位以后，照镜头转过的度数和飞过的路推算人在哪。"""

    def fly(self, metres, turns=(), slide=0.):
        """假的坐骑，朝东，全速每秒 9 米，照游戏的算法拐弯：每秒往镜头那边加 20 米/秒，再压到全速。一开始就在飞，方向和镜头差 slide 度。
        每飞 5 米镜头照 turns 转一次、看一眼位置（1 米 = 2 像素）。"""
        self.track, self.v = DeadTrack(0., 0., .5), cmath.rect(9., math.radians(slide))
        self.at, self.yaw, self.spun, self.far, self.t = 0j, 90., 0., 0., 0.
        self.go(metres, turns)
        return self.track

    def go(self, metres, turns=(), look=True):
        """metres：照全速算飞了多远，账本就是这么记的。"""
        turns = iter(turns)
        for step in range(round(metres * 10)):
            if step % 50 == 0:
                turn = next(turns, 0.)
                self.yaw, self.spun = self.yaw + turn, self.spun + turn
            self.v += cmath.rect(20. * .1 / 9., math.radians(self.yaw - 90.))
            self.v *= 9. / max(9., abs(self.v))
            self.at += self.v * .1 / 9. * 2
            self.far, self.t = self.far + .1, self.t + .1 / 9.
            if step % 50 == 49:
                self.track.to(self.far, self.spun, self.t, 9.)
                if look:
                    self.see()

    x = property(lambda self: self.at.real)
    y = property(lambda self: self.at.imag)
    heading = property(lambda self: math.degrees(cmath.phase(self.v)) + 90.)

    def see(self, back=0.):
        self.track.see(self.x, self.y, back)

    def miss(self):
        """推算的位置差几米、镜头朝向差几度。"""
        return math.dist((self.track.x, self.track.y), (self.x, self.y)) / 2, abs((self.track.yaw - self.yaw + 180.) % 360. - 180.)

    def test_straight_on(self):
        track = self.fly(50.)
        self.assertAlmostEqual(3., track.wide)
        self.go(20., look=False)
        self.assertLess(self.miss()[0], .1)
        self.assertAlmostEqual(20., track.flown)
        self.assertAlmostEqual(3. + 20. * math.tan(math.radians(10)), track.wide)

    def test_turning_takes_a_few_metres(self):
        """镜头一下就转过去了，人还带着原来的速度，要飞出十来米才转得过去。"""
        track = self.fly(50., [45., 0., 0., -45.] * 3)
        self.go(5., [90.], look=False)
        self.assertAlmostEqual(self.yaw % 360, track.yaw, delta=1.); self.assertAlmostEqual(self.heading % 360, track.course, delta=2.)
        self.assertGreater(self.yaw - self.heading, 25.)
        self.go(35., look=False)
        self.assertAlmostEqual(track.yaw, track.course, delta=.1)
        self.assertLess(self.miss()[0], .7)
        turned = track.wide
        self.fly(50.)
        self.go(40., look=False)
        self.assertGreater(turned, self.track.wide)

    def test_turning_back_costs_speed(self):
        """往回掉头时，原来的速度先被抵掉：账本照全速记，其实少走了好几米。"""
        self.fly(50.)
        self.go(30., [150.], look=False)
        self.assertLess(self.miss()[0], .7)

    def test_starts_off_towards_the_camera(self):
        """停下来（原地升）的时候镜头转了：再走就直接朝镜头那边，不会先往原来的方向滑。"""
        track = self.fly(50.)
        self.t += 2.; self.yaw, self.spun, self.v = 180., 90., 9j       # 起步慢的那一截账本已经算过了
        track.to(self.far, self.spun, self.t, 9.)
        self.go(20., look=False)
        self.assertLess(self.miss()[0], .7)

    def test_knows_the_heading_while_it_keeps_turning(self):
        """2026-12-23 实飞 064739：从起飞起一直在拐弯，一次也没直飞满一秒就丢了定位。"""
        for turns in ([45., -45.] * 5, [-45., 30., 30., -45., 45., 20., -45., -30.], [30.] * 9):
            with self.subTest(turns=turns):
                self.assertTrue(self.fly(45., turns).known)
                self.assertLess(self.miss()[1], 3.)

    def test_sliding_elsewhere_when_the_line_begins(self):
        """换段、刚接上的时候人可能正拐着弯，方向和镜头差着一截：头十来米的几眼不算，不然定出来的方向是歪的。"""
        for slide in (20., -45., 90.):
            with self.subTest(slide):
                self.fly(10., slide=slide)
                self.assertEqual([], self.track.looks)
                for _ in range(5):
                    self.go(5.)
                    if self.track.known:
                        self.assertLess(self.miss()[1], 3.)
                self.assertTrue(self.track.known)

    def test_three_close_looks_do_not_settle_the_heading(self):
        """刚认回来，三眼只隔十米：位置自己就有一两米误差，照它定朝哪会歪十来度，马上又丢就错得远了。原来知道的先留着。"""
        track = self.fly(60.)
        track.looks = []
        for off in (0., 1., 2.):
            self.go(5., look=False)
            track.see(self.x, self.y + off * 2)
        self.assertLess(self.miss()[1], 1.)

    def test_hovering_looks_count_once(self):
        """停着看了很多眼，再飞出去一眼：还是只有两处，定不出朝哪。"""
        track = self.fly(15.)
        track.looks = []
        for k in range(20):
            track.to(self.far, 0., self.t + k / 2., 9.); self.see()
        self.t += 10.
        self.go(5.); self.go(5.)
        self.assertEqual(3, len(track.looks))

    def test_a_look_that_is_late(self):
        """位置是几米以前的画面认出来的：按那时候在哪来摆。"""
        track = self.fly(40.)
        late = self.x, self.y
        self.go(15., [60.], look=False)
        track.see(*late, back=15.)
        self.assertLess(self.miss()[0], 1.)
        self.assertAlmostEqual(15., track.flown)

    def test_the_line_no_longer_fits(self):
        """镜头被别的东西转过了（不是我们转的）：原来认准的方向不能再用。"""
        self.fly(50.)
        self.yaw += 70.                          # 账上没有这一笔
        for _ in range(3):
            self.go(5.)
        self.assertFalse(self.track.known)
        self.go(25.)
        self.assertTrue(self.track.known); self.assertAlmostEqual(160., self.track.yaw, delta=6.)

    def test_a_long_gap_may_not_have_been_flown(self):
        """隔了三秒才又拿到画面：可能是软件自己在忙，人照样往前；也可能是游戏卡住了，那二十几米一米也没走（真记录里平飞一分钟有两三回，
        少走的九成在 23 米以内）。直着飞只是人可能落在后面；拐过弯就不一样了：没走到就先拐，会偏到旁边去。"""
        track = self.fly(50.)
        track.to(55., 0., 6.1, 9.)
        self.assertEqual(0., track.slip)
        track.to(82., 0., 9.1, 9.)
        self.assertAlmostEqual(24., track.slip); self.assertLess(track.wide, 9.)
        self.assertLess(track.off(self.x + 14., self.y, track.slip), 1.)         # 只走了七米：还在线上
        self.assertGreater(track.to(83., 90., 9.2, 9.).wide, 30.)
        track.see(self.x + 16., self.y, 1.)
        self.assertEqual(0., track.slip); self.assertTrue(track.known); self.assertAlmostEqual(3., track.wide, delta=.5)

    def test_a_late_look_does_not_settle_a_hang(self):
        """卡了两秒多，缓过来头一眼认的还是卡住以前的那张图：那以后多记的二十来米走没走过还说不准，要等看见卡完以后的图。"""
        track = self.fly(50.)
        there = self.x, self.y
        track.to(self.far + 25., 0., self.t + 2.6, 9.)
        track.see(*there, back=25.)
        self.assertGreater(track.slip, 20.); self.assertLess(track.off(*there, track.slip), 3.5)
        track.to(self.far + 30., 0., self.t + 3.1, 9.)
        track.see(there[0] + 6., there[1], back=2.)              # 其实只走了三米
        self.assertEqual(0., track.slip); self.assertLess(track.miss(there[0] + 6., there[1], 2.), .5)

    def test_game_hung(self):
        """游戏卡住过，账本退回来三米。"""
        track = self.fly(50.)
        x = track.x
        track.to(47., 0., 6., 9.)
        self.assertAlmostEqual(x - 6., track.x, delta=.1)
        self.assertEqual(0., track.flown); self.assertAlmostEqual(3., track.wide)
        self.assertLess(track.off(x, 0., 40.), 3.1)
        track = self.fly(50.)
        self.go(5., [90.], look=False)
        half = track.course
        track.to(self.far - 3., self.spun, self.t + 2., 9.)
        self.assertAlmostEqual(half, track.course)         # 正拐到一半卡住的：缓过来还是那个方向，不能当成停过


class Cruising:
    """人飞到一处，刚丢了定位。"""

    def build(self, at=(0, 0), z=120., sigma=1., **world):
        self.ground = make(**world)
        self.world = sim.World(self.ground, px(0, 0), np.random.default_rng(1), region="test")
        self.navigator = ResetTest.wire(sim.navigator(self.world, self.ground))
        nav, rates = self.navigator, self.navigator.flight_rates
        rates.kind, rates.level = HANG, 10.24
        self.world.x, self.world.y = px(*at); self.world.z = z
        self.world.heading = self.world.yaw = 90.
        nav.takeoff_pending, nav.denied, nav.direction.region = False, None, "test"
        self.book = nav._exact_book()
        self.book.anchor(z, sigma=sigma)
        self.point, self.after = Waypoint(*px(100, 0)), Waypoint(*px(160, 0))
        nav.owner_route = route((100, 0), (160, 0))
        self.world.forward(True)
        self.dead = nav._exact_dead = DeadTrack(self.book.far - 50., 0., self.ground.scale, self.world.t - 5.)   # 一路朝东飞过来的
        for back in range(50, -1, -5):
            self.dead.to(self.book.far - back, 0., self.world.t - back / 10., 10.24).see(*px(at[0] - back, at[1]))
        self.said = []
        nav.log, nav.fix_age = self.said.append, lambda fix: 0.

    def lose(self, mounted=True, frozen=False, following=True):
        state = SimpleNamespace(located=False, mounted=mounted)
        nav = self.navigator
        if nav._exact_cruise is None and not nav._exact_cruise_from(self.world.t, state, True):
            return "照旧"
        return nav._exact_cruise_on(self.world.t, state, self.point, self.after if following else None, frozen)

    def go(self, seconds, **how):
        """接着飞这么久，每 0.3 秒一拍，返回最后一拍说的。"""
        said = "飞"
        for _ in range(round(seconds / .3)):
            if said != "飞":
                break
            self.world.sleep(.3)
            said = self.lose(**how)
        return said


class CruiseRuleTest(Cruising, unittest.TestCase):
    """什么时候不许照推算的位置飞。"""

    def setUp(self):
        self.build()

    def test_goes_on_when_everything_is_known(self):
        self.assertEqual("飞", self.lose())
        self.assertTrue(self.world.holding)
        self.assertEqual("飞", self.go(3.))
        self.assertEqual(0, self.world.taps)

    def test_old_way_when_something_is_missing(self):
        for name, spoil in (("镜头没放平", lambda: setattr(self.navigator, "exact_level_sure", lambda: False)),
                            ("不知道多高", lambda: self.book.lose()),
                            ("高度没把握", lambda: self.book.anchor(120., sigma=10.5)),
                            ("刚才拿不到画面", lambda: setattr(self.navigator, "was_blind", lambda: True)),
                            ("没有认准过的位置", lambda: setattr(self.navigator, "_exact_dead", None)),
                            ("还不知道镜头朝哪", lambda: setattr(self.dead, "north", None)),
                            ("认准以后又飞了很远才丢", lambda: setattr(self.dead, "far", self.dead.far - 45.)),
                            ("这里不让骑", lambda: setattr(self.navigator, "denied", (0., 0.))),
                            ("正要起飞", lambda: setattr(self.navigator, "takeoff_pending", True)),
                            ("落在地上了", lambda: setattr(self.navigator.flight, "awaiting_takeoff", True)),
                            ("没有地形数据", lambda: setattr(self.navigator, "_exact_cache", ("test", None)))):
            with self.subTest(name):
                self.build()
                spoil()
                self.assertEqual("照旧", self.lose())
                self.assertIsNone(self.navigator._exact_cruise)
        self.build()
        self.assertEqual("照旧", self.lose(mounted=None))

    def test_stops_when_something_goes_wrong_on_the_way(self):
        for name, change in (("镜头", dict()), ("画面", dict(frozen=True)), ("坐骑", dict(mounted=False))):
            with self.subTest(name):
                self.build()
                self.assertEqual("飞", self.lose())
                if name == "镜头":
                    self.navigator.exact_level_sure = lambda: False
                self.assertEqual("停", self.lose(**change))
                self.assertFalse(self.world.holding)
                self.assertTrue(any("停下等" in line for line in self.said))

    def test_stops_when_something_is_in_the_way(self):
        """数据里没有的墙：前进按着，画面却停住了。刚起步画面还没动起来的不算。"""
        self.assertEqual("飞", self.lose())
        self.navigator.scene_still = lambda: .8
        self.assertEqual("飞", self.go(.9))
        self.assertEqual("停", self.go(1.2))
        self.assertTrue(any("顶住了" in line for line in self.said))

    def test_the_game_hangs_on_the_way(self):
        """照推算飞着，游戏卡了三秒：人没往前走，推算却照样往前算。直着的接着飞；前面马上要拐弯、弯里头有崖的，拐早了会撞上去。"""
        for cliff, said in ((False, "飞"), (True, "停")):
            with self.subTest(cliff):
                self.build(at=(-40, 0), height=lambda x, z: 190. if cliff and x < -9 and z > 24 else 100.)
                self.point, self.after = Waypoint(*px(20, 0)), Waypoint(*px(20, 120))
                self.assertEqual("飞", self.go(.9))
                self.world.hang = self.world.t + .3, self.world.t + 3.2
                self.world.shoot()
                self.assertIn(self.lose(), ("飞", "过点"))
                self.assertGreater(self.dead.slip, math.dist((self.dead.x, self.dead.y), (self.world.x, self.world.y)) * self.ground.scale - 3.)
                self.point, self.after = self.after, Waypoint(*px(20, 180))
                self.assertEqual(said, self.lose())

    def test_over_before_the_task_lets_go_of_the_keys(self):
        """丢满 12 秒，任务会恢复一次游戏、把按键全松开。前进按满三秒的，光松开不会停，游戏自己接着往前飞，
        这时没人看着（审查：模拟里这样撞了四趟）。所以怎么也要赶在它前面停下，停着升的时间也算。"""
        self.assertEqual("飞", self.go(1.))
        self.world.forward(False)
        self.world.sleep(9.6)
        self.assertEqual("停", self.lose())
        self.build(height=lambda x, z: 100. if x < 25 else 130.)
        self.assertTrue(self.navigator._exact_cruise_from(self.world.t - 9., SimpleNamespace(mounted=True), True))
        self.assertEqual("停", self.lose())                          # 快到时候了才开始升：升完就不走了
        self.assertEqual(1, self.world.taps); self.assertFalse(self.world.holding)

    def test_height_lost_while_climbing(self):
        """原地升的时候高度作废了（助手断过、按键没起作用）：停下，不能报错。"""
        self.build(height=lambda x, z: 100. if x < 25 else 130.)
        climb = self.navigator._climb
        self.navigator._climb = lambda *a, **k: (climb(*a, **k), self.book.lose())
        self.assertIn(self.lose(), ("停", "照旧"))
        self.assertEqual(1, self.world.taps); self.assertFalse(self.world.holding)

    def test_roof_left_behind(self):
        """最后一眼还在石拱底下，头顶的底面压着账本。飞出来以后再原地升，账本要跟着升，不能还当顶着。"""
        self.build(at=(-50, 0), z=118., height=lambda x, z: 100. if x < -5 else 126., items=[(-75, -45, -60, 45, 134, 146)])
        self.navigator._owner_xy, self.navigator._exact_course = px(-50, 0), 90.
        self.navigator._exact_lid(self.ground, *px(-61, 0))
        self.assertEqual("飞", self.go(1.5))
        self.assertEqual(1, self.world.taps)
        self.assertGreater(self.world.z, 134.); self.assertAlmostEqual(self.world.z, self.book.value, delta=2.5)

    def test_what_it_climbed_adds_up(self):
        """一道比一道高的坎：前后加起来最多升 60 米，不能每过一道又从头算。"""
        self.build(at=(-60, 0), height=lambda x, z: 100. if x < -25 else 122. if x < 25 else 176.)
        self.assertEqual("飞", self.lose())
        self.assertEqual("停", self.go(9.))
        self.assertTrue(any("前面太高" in line for line in self.said))
        self.assertLess(self.book.settled(), 140.)

    def test_nothing_to_climb_through(self):
        """头顶有数据里没有的东西，按着升升不动：别再往前。"""
        self.build(height=lambda x, z: 100. if x < 20 else 130.)
        self.navigator.take_hold = lambda: Hold(0., True, 0)
        self.assertIn(self.lose(), ("停", "照旧"))
        self.assertEqual(1, self.world.taps)

    def test_stops_after_a_while(self):
        self.point, self.after = Waypoint(*px(190, 0)), Waypoint(*px(195, 0))
        self.build(at=(-190, 0))
        self.point = Waypoint(*px(190, 0))
        self.assertEqual("停", self.go(20.))
        self.assertLess(self.navigator._exact_dead.flown, 105)
        self.assertGreater(self.navigator._exact_dead.flown, 80)

    def test_a_big_turn_shortens_it(self):
        self.build(at=(-150, -150))
        self.point = Waypoint(*px(-150, 150))              # 目标在左边：先拐一个直角
        self.assertEqual("停", self.go(20.))
        self.assertLess(self.navigator._exact_dead.flown, 80)

    def test_does_not_go_past_the_last_waypoint(self):
        for following, said in ((True, "过点"), (False, "停")):
            with self.subTest(following):
                self.build(at=(70, 0))
                self.assertEqual("飞", self.lose(following=following))
                self.assertEqual(said, self.go(3., following=following))

    def test_already_at_the_last_waypoint(self):
        """刚丢就已经到最后一个点了：停下等，不照原来的办法再往前滑三秒，那前面没有查过。"""
        self.build(at=(95, 0))
        self.assertEqual("停", self.lose(following=False))
        self.assertFalse(self.world.holding)

    def test_climbs_only_so_far(self):
        for top, taps, said in ((130., 1, "飞"), (160., 2, "飞"), (185., 0, "停")):
            with self.subTest(top):
                self.build(height=lambda x, z: 100. if x < 25 else top)
                self.assertEqual(said, self.lose())
                self.assertEqual(taps, self.world.taps)
        self.build(height=lambda x, z: 100. if x < 20 else 130., limit=136.)
        self.assertEqual("停", self.lose())

    def test_flies_up_to_what_it_cannot_cross(self):
        """飞不过去的崖还远，先飞着，说不定路上就认出来了；到跟前停下，不往上撞，也不照原来的办法往前滑。"""
        self.build(at=(-40, 0), height=lambda x, z: 100. if x < 40 else 190.)
        self.assertEqual("飞", self.lose())
        self.assertEqual("停", self.go(9.))
        self.world.sleep(2.)
        x, _ = self.ground.data.world(self.world.x, self.world.y)
        self.assertGreater(x, 5.); self.assertLess(x, 32.)
        self.assertEqual([], self.world.hits)

    def test_slow_climbers_keep_climbing_before_they_go_on(self):
        """龙升得慢，一次按不够：升够了才往前飞。"""
        self.build(height=lambda x, z: 100. if x < 25 else 141.)
        self.navigator.flight_rates.kind = self.world.kind = FIXED
        moved, forward = [], self.navigator.forward
        self.navigator.forward = lambda on: (moved.append((on, self.book.settled())), forward(on))
        self.assertEqual("飞", self.lose())
        self.assertEqual(2, self.world.taps)
        self.assertGreater(min(z for on, z in moved if on), 141. + 6.)

    def test_less_sure_of_the_height_means_flying_higher(self):
        for z, sigma, taps in ((112., 1., 0), (112., 5., 1), (120., 7., 0), (120., 9.5, 1)):
            with self.subTest(sigma):
                self.build(z=z, sigma=sigma)
                self.assertEqual("飞", self.lose())
                self.assertEqual(taps, self.world.taps)

    def test_looks_as_wide_as_the_error(self):
        """直着飞过去是够高的，旁边十来米有根柱子：刚丢时碰不到，飞远了就说不准会不会碰到。"""
        pillar = [(30, 14, 34, 18, 100, 190)]
        self.build(items=pillar)
        self.assertEqual("飞", self.lose())
        self.build(at=(-60, 0), items=pillar)
        self.lose()
        self.assertEqual("停", self.go(8.))
        self.assertLess(self.ground.data.world(self.world.x, self.world.y)[0], 25.)

    def test_not_under_something_hanging(self):
        self.build(items=[(-10, -10, 60, 10, 145, 160)])
        self.assertEqual("停", self.lose())
        self.assertFalse(self.world.holding)

    def test_far_below_a_floating_island(self):
        """浮空岛离头顶几十上百米：不算头顶有东西。中间还夹着一块低的、或者升上去就要碰到它的，就算。"""
        island = (-100, -100, 100, 100, 156, 230)
        self.build(items=[island])
        self.assertEqual("飞", self.lose()); self.assertEqual(0, self.world.taps)
        self.build(items=[island, (-10, -10, 60, 10, 140, 150)])
        self.assertEqual("停", self.lose())
        self.build(items=[island], height=lambda x, z: 100. if x < 25 else 140.)
        self.assertEqual("停", self.lose()); self.assertEqual(0, self.world.taps)

    def test_room_above_something_hanging(self):
        """从悬着的石板上面飞过去，留的余地和从地面上飞过去一样，不够先升；高度越没把握留得越多。"""
        for z, sigma, taps in ((163., 1., 1), (168., 1., 0), (168., 5., 1), (174., 5., 0)):
            with self.subTest(z=z, sigma=sigma):
                self.build(z=z, sigma=sigma, items=[(-10, -10, 60, 10, 150, 160)])
                self.assertEqual("飞", self.lose())
                self.assertEqual(taps, self.world.taps)
                self.assertGreater(self.book.settled(), 160. + 7.)

    def test_climbs_over_a_rock_that_does_not_touch_the_ground(self):
        """前面一块悬空的大石头，比人高几米：先原地升到它上面。上面还叠着一块，升上去就碰着了的，一起升过去。就在头顶上的升不得。"""
        rock, over = (20, -10, 30, 10, 134, 142), lambda lo, hi: (20, -10, 30, 10, lo, hi)
        for more, top in (([], 142.), ([over(151., 160.)], 160.), ([over(177., 190.)], None)):
            with self.subTest(top=top):
                self.build(z=135., items=[rock, *more])
                self.assertEqual("飞" if top else "停", self.lose())       # 第三种：翻过石头，头顶不远又有一块，等于往底下钻
                if top:
                    self.assertGreater(self.book.settled(), top + 7.)
        self.build(z=131., items=[(2, -10, 30, 10, 134, 142)])               # 升上去就碰头
        self.assertEqual("停", self.lose())
        self.assertEqual(0, self.world.taps); self.assertTrue(any("头顶有东西" in line for line in self.said))

    def test_something_hanging_beside_a_cliff(self):
        """崖边伸出来的石板比崖顶还高：不能因为它的底比崖顶低就漏掉。"""
        self.build(z=140., height=lambda x, z: 130. if z > 3 else 100., items=[(10, -4, 30, 2, 134, 145)])
        self.assertEqual("飞", self.lose())
        self.assertGreater(self.book.settled(), 145. + 7.)
        self.build(z=140., height=lambda x, z: 130. if z > 3 else 100.)
        self.assertEqual("飞", self.lose()); self.assertEqual(0, self.world.taps)

    def test_looks_behind_as_well(self):
        """人可能比推算的少飞了一截：刚飞过去的那根柱子，说不定还没过。"""
        pillar = [(-8, -2, -6, 2, 100, 190)]
        self.build(items=pillar)
        self.assertEqual("停", self.lose())
        self.build(at=(10, 0), items=pillar)
        self.assertEqual("飞", self.lose())
        self.build(at=(10, 0), items=pillar)
        self.dead.slip = 24.                               # 丢之前游戏卡过三秒：落在后面多远都可能
        self.assertEqual("停", self.lose())

    def test_not_where_flying_is_forbidden(self):
        """禁飞区、首领圈、边界：照平时那一套查。只要误差的边沾上就不去。"""
        for wall, said in ((-6., "停"), (-60., "飞")):
            with self.subTest(wall):
                self.build()
                self.navigator.exact_allowed = lambda a, b: self.ground.data.world(*b)[1] > wall
                self.assertEqual(said, self.lose())
        self.build()
        self.navigator.exact_allowed = lambda a, b: math.dist(self.ground.data.world(*b), (12, 0)) > 3    # 又小又近的一圈
        self.assertEqual("停", self.lose())

    def test_not_off_the_edge_of_the_data(self):
        self.build(at=(180, 0))
        self.point = self.after = Waypoint(*px(260, 0))
        self.assertEqual("停", self.lose())

    def test_never_presses_down(self):
        self.build(z=180.)
        pressed = []
        self.navigator.cruise_descend = self.navigator.descend = lambda s: pressed.append(s)
        self.lose()
        self.go(5.)
        self.assertEqual([], pressed)


class MarkTest(Cruising, unittest.TestCase):
    """丢了定位以后从哪里推起：最后一次认准的位置。"""

    def setUp(self):
        self.build(at=(-100, 0))

    def see(self, off=0.):
        """飞半秒，看一眼：位置比真的往旁边偏 off 米。返回推算在旁边几米。"""
        self.world.sleep(.5)
        x, z = self.ground.data.world(self.world.x, self.world.y)
        self.navigator._exact_mark(*px(x, z + off), self.ground.scale)
        return self.ground.data.world(self.dead.x, self.dead.y)[1] if self.dead.known else None

    def test_one_odd_look_is_not_a_starting_point(self):
        """进了没有纹理的地方，丢之前那一眼常常认到别处去。"""
        for off in (0., 1., 0.):
            self.assertAlmostEqual(off, self.see(off), delta=.1)
        self.assertAlmostEqual(0., self.see(40.), delta=1.)
        self.assertAlmostEqual(2., self.see(2.), delta=.1)

    def test_the_same_picture_read_twice_is_one_look(self):
        """定位还没认出新的，主循环又读了一遍上一次的结果：不能当成两眼都这么说。"""
        self.see()
        self.assertAlmostEqual(0., self.see(40.), delta=1.)
        x, y = self.world.x, self.world.y - 40. / self.ground.scale
        for late in (.3, .6):
            self.world.sleep(.3)
            self.navigator.fix_age, self.navigator._exact_fix = lambda fix: late, "上一眼"
            self.navigator._exact_mark(x, y, self.ground.scale)
        self.assertTrue(self.dead.known)
        self.assertAlmostEqual(0., self.ground.data.world(self.dead.x, self.dead.y)[1], delta=1.)

    def test_two_looks_that_agree_are_believed(self):
        """连着两眼都说在别处：信它。朝哪也要从头量过才算数。"""
        self.see()
        self.see(40.)
        self.assertIsNone(self.see(41.))
        for _ in range(3):
            there = self.see(40.)
        self.assertAlmostEqual(40., there, delta=.5)

    def test_turning_the_camera_is_counted(self):
        """任务自己推鼠标转镜头的（不经过导航的转向），只告诉 direction 一声：那些也要算。"""
        for turn in (30., -30.) * 4:
            self.navigator._turn(turn)
            self.see()
        self.world.turn(60.)
        self.navigator.direction.turn(60.)
        self.world.sleep(2.)
        self.dead.to(self.book.far, self.navigator.direction.spun, self.world.t, 10.24)
        self.assertAlmostEqual(self.world.yaw, self.dead.yaw, delta=6.)
        self.assertLess(math.dist((self.dead.x, self.dead.y), (self.world.x, self.world.y)) * self.ground.scale, self.dead.wide)


class BelieveTest(Cruising, unittest.TestCase):
    """照推算飞过一段以后，认出来的位置要和推算的对得上才收。"""

    def fix(self, x, z):
        return MapState("test", *px(x, z), 90., .5, True, self.ground.scale, None, self.world.t, True)

    def cruise(self, seconds=3.):
        self.build(at=(-100, 0))
        self.lose()
        self.go(seconds)
        self.notes = []
        self.navigator.exact_record = lambda **fields: self.notes.append(fields)

    def here(self):
        return self.ground.data.world(self.world.x, self.world.y)[0]

    def test_close_to_where_it_should_be(self):
        self.cruise()
        fix = self.fix(self.here(), 5)
        self.assertIs(fix, self.navigator._exact_believe(fix))
        self.assertIsNone(self.navigator._exact_cruise)
        self.assertAlmostEqual(5., self.notes[0]["exact_dead_gap"], delta=2.5)
        self.assertAlmostEqual(28., self.notes[0]["exact_dead_m"], delta=4.)

    def test_back_where_it_was_lost(self):
        """重认位置就是围着丢的那一点找的，常常错接回那里：还在往前飞，人不可能还在那儿。"""
        self.cruise(6.)
        self.assertFalse(self.navigator._exact_believe(self.fix(-98, 0)).located)
        self.assertTrue(self.navigator._exact_believe(self.fix(self.here(), 0)).located)

    def test_held_up_on_the_way(self):
        """画面停住了才停下的：人可能早就被挡在半路上，落在推算后面也对得上。"""
        self.cruise(8.)
        self.assertEqual("停", self.lose(frozen=True))
        self.assertFalse(self.navigator._exact_believe(self.fix(-98, 0)).located)       # 落后七十多米：多半是错接回丢的那一点
        fix = self.fix(self.here() - 30, 3)
        self.assertIs(fix, self.navigator._exact_believe(fix))

    def test_the_game_may_have_hung_on_the_way(self):
        """路上隔了三秒才拿到画面，也许游戏卡住了没走：认出来落在后面二十来米、还在飞过的线上的，也收。没隔过的不收。"""
        for slip, said in ((24., True), (0., False)):
            with self.subTest(slip):
                self.cruise(3.)
                self.dead.slip = slip
                self.assertEqual(said, self.navigator._exact_believe(self.fix(self.here() - 22, 1)).located)

    def test_stopped_for_another_reason(self):
        """因为别的停下的，人就在推算的那一头：半路上的位置照样先不信。"""
        self.cruise(6.)
        self.assertEqual("停", self.lose(mounted=False))
        self.assertFalse(self.navigator._exact_believe(self.fix(-90, 3)).located)

    def test_time_passing_with_pictures_is_not_a_hang(self):
        """定位结果好几拍没变，画面一直在来：每一拍都往前推，丢的那一刻不能当成一下子飞了二三十米、算作游戏卡住。原地升的那几秒也一样。"""
        self.build(at=(-100, 0))
        for _ in range(8):
            self.world.sleep(.4)
            self.navigator._exact_believe(SimpleNamespace(located=False))
        self.assertEqual("飞", self.lose())
        self.assertEqual(0., self.dead.slip); self.assertGreater(self.dead.flown, 25.)
        self.build(at=(-40, 0), height=lambda x, z: 100. if x < 25 else 130.)
        while not self.world.taps:
            self.assertEqual("飞", self.go(.3))
        self.assertAlmostEqual(self.book.far, self.dead.far, delta=1.)
        self.assertEqual("飞", self.go(.6))
        self.assertEqual(0., self.dead.slip)

    def test_lost_while_a_key_is_held(self):
        """正边飞边升的时候丢的：按着键的那一两秒也在往前推，不能当成一下子飞了一二十米、算作游戏卡住。"""
        self.build(at=(-100, 0))
        nav = self.navigator
        nav._exact_watch = self.ground, 1, self.world.t
        nav.state = lambda: SimpleNamespace(located=False, region=None, m_per_px=None, mounted=True)
        for k in range(6):
            self.world.sleep(.35)
            nav.exact_during(.35 * k)
        self.assertEqual("飞", self.lose())
        self.assertEqual(0., self.dead.slip); self.assertGreater(self.dead.flown, 15.)

    def test_picture_froze_right_after_a_waypoint(self):
        """刚过航点，正好拿不到画面：人已经停下等了，不能一直当自己还在飞、认出来也不信，干等到四十秒。"""
        self.cruise(6.)
        state = SimpleNamespace(located=False, mounted=True)
        self.assertTrue(self.navigator._exact_cruise_from(self.world.t, state, True))
        self.assertFalse(self.navigator._exact_cruise_from(self.world.t, state, False))
        self.assertTrue(self.navigator._exact_believe(self.fix(self.here() - 30, 0)).located)

    def test_lost_again_after_one_look(self):
        """认回来只看了一眼又丢了：从那一眼推起，不能还从头一次丢的地方算、误差还当只有几米。"""
        self.cruise()
        self.assertTrue(self.navigator._exact_believe(self.fix(self.here() - 6, 9)).located)
        self.assertEqual("飞", self.lose())
        self.assertLess(self.dead.flown, 1.)
        x, z = self.ground.data.world(self.dead.x, self.dead.y)
        self.assertAlmostEqual(self.here() - 6, x, delta=.5); self.assertAlmostEqual(9., z, delta=.5)

    def test_still_flying_means_still_doubting(self):
        self.cruise()
        for _ in range(3):
            self.assertFalse(self.navigator._exact_believe(self.fix(40, 80)).located)
            self.world.t += 2.

    def test_a_wrong_place_is_not_taken(self):
        self.cruise()
        seen = self.navigator._exact_believe(self.fix(40, 80))
        self.assertFalse(seen.located)
        self.assertIsNone(seen.x)
        self.assertIsNotNone(self.navigator._exact_cruise)
        fix = self.fix(-72, 0)
        self.assertIs(fix, self.navigator._exact_believe(fix))

    def test_two_looks_agree_on_somewhere_else(self):
        """连着两眼都说在另一处，两眼之间挪的和我们飞的也一样：不知道谁对，先停下，别闭着眼往前。
        只有一眼、两眼各说各的、同一张图看了两次的，接着飞。"""
        for name, looks, said in (("前后一致", ((0., 60.), (0., 60.)), "停"), ("各说各的", ((0., 60.), (0., -80.)), "飞"), ("只有一眼", ((0., 60.),), "飞")):
            with self.subTest(name):
                self.cruise(2.)
                for off in looks:
                    self.world.sleep(.5)
                    self.assertFalse(self.navigator._exact_believe(self.fix(self.here() + off[0], off[1])).located)
                    self.assertTrue(self.world.holding)
                self.assertEqual(said, self.lose())
                self.assertEqual(said == "飞", self.world.holding)
        self.cruise(2.)
        x = self.here()
        for age in (0., .5):
            self.navigator.fix_age = lambda fix: age
            self.assertFalse(self.navigator._exact_believe(self.fix(x, 60.)).located)
            self.world.sleep(.5)
        self.assertEqual("飞", self.lose())

    def test_believes_it_in_the_end(self):
        """停下来等着，认出来的一直是那里：最后还是信它，不能干等到四十秒。但要等到丢了 12 秒、定位重启过以后，
        不然围着丢的那一点错接上的，过几秒就当真了。"""
        self.cruise()
        lost = self.navigator._exact_cruise["since"]
        self.lose(frozen=True)

        def sees(after, x, z):
            self.world.t = lost + after
            return self.navigator._exact_believe(self.fix(x, z)).located
        self.assertFalse(sees(4., -20, 90)); self.assertFalse(sees(11.9, -20, 90)); self.assertFalse(sees(14.8, -20, 91))
        self.assertTrue(sees(15.1, -20, 90))
        self.cruise()
        lost = self.navigator._exact_cruise["since"]
        self.lose(frozen=True)
        self.assertFalse(sees(12.5, 40, 80)); self.assertFalse(sees(15., -20, 90))       # 又说在别处：从头数
        self.assertFalse(sees(17.9, -20, 90)); self.assertTrue(sees(18.1, -20, 91))

    def test_ordinary_losses_are_left_alone(self):
        self.build()
        fix = self.fix(150, 150)
        self.assertIs(fix, self.navigator._exact_believe(fix))


class DuringTest(ResetTest):
    """按着升降键往前飞的时候。"""

    def setUp(self):
        self.ground = make(height=lambda x, z: 100. if x < 40 else 160.)
        self.navigator, self.world = self.nav(self.ground)
        self.navigator.direction.reset("test")
        rates = self.navigator.flight_rates
        rates.kind, rates.level, rates.pitch = HANG, 10.24, 14.2
        self.book = self.navigator._exact_book()

    def watch(self, direction, z, at=(0, 0)):
        self.world.x, self.world.y = px(*at)
        self.world.past.clear(); self.world.past.append((0., self.world.x, self.world.y, self.world.z))
        self.book.anchor(z, sigma=1.)
        self.navigator._exact_watch = (self.ground, direction, self.world.clock())

    def test_keeps_climbing_while_the_wall_ahead_is_higher(self):
        self.watch(1, 133., at=(-20, 0))
        self.assertFalse(self.navigator.exact_during(.4))

    def test_lets_go_in_front_of_a_wall_it_cannot_climb_flying(self):
        self.watch(1, 120.)
        self.assertTrue(self.navigator.exact_during(.4))

    def test_stops_when_high_enough(self):
        self.watch(1, 176.)
        self.assertTrue(self.navigator.exact_during(.4))

    def test_counts_what_this_press_already_gained(self):
        """按了 4 秒，已经高了二十多米，松键还会再升一点：都要算进去。"""
        self.watch(1, 148.)
        self.world.keys.key("forward", True)
        self.world.keys.key("up", True)
        self.world.t += .4
        self.assertFalse(self.navigator.exact_during(.4))
        self.world.t += 3.6
        self.assertTrue(self.navigator.exact_during(4.))

    def test_stops_descending_before_the_wall(self):
        self.watch(-1, 158.)
        self.assertTrue(self.navigator.exact_during(.4))
        self.watch(-1, 158., at=(-190, 0))
        self.assertFalse(self.navigator.exact_during(.4))

    def test_reaching_the_waypoint_hands_back_to_the_main_loop(self):
        self.watch(1, 120., at=(97, 0))
        self.assertTrue(self.navigator.exact_during(.4))

    def test_lost_position_releases_after_a_moment(self):
        self.watch(1, 133., at=(-20, 0))
        lost = SimpleNamespace(located=False, region=None, m_per_px=None, mounted=None)
        self.navigator.state = lambda: lost
        self.assertFalse(self.navigator.exact_during(.4))
        self.world.t += 1.5
        self.assertTrue(self.navigator.exact_during(1.9))

    def test_hang_during_a_press_is_not_counted_as_height(self):
        self.watch(1, 120.)
        keys, start = self.world.keys, self.world.clock()
        keys.key("up", True)
        self.world.t += 3.
        self.assertGreater(self.book.value, 145.)
        self.assertAlmostEqual(1.6, self.navigator.exact_froze(start + 1., start + 3.), delta=.01)
        self.assertLess(self.book.value, 135.)
        keys.key("up", False)
        self.assertIsNone(self.navigator.exact_froze(start + 1., start + 3.))      # 键已经不在按着
        self.assertEqual(0., self.navigator.exact_froze(start + 1., start + 1.2))
        self.navigator.exact_source = None
        self.assertEqual(0., self.navigator.exact_froze(start + 1., start + 3.))

    def test_does_nothing_for_presses_made_by_other_code(self):
        self.navigator._exact_watch = None
        self.assertFalse(self.navigator.exact_during(.4))


class NestTest(ResetTest):
    """画面上的奇波蛋图标写着直线距离：不用停下就能量出真实高度。"""

    def setUp(self):
        self.ground = make()
        self.navigator, self.world = self.nav(self.ground)
        rates = self.navigator.flight_rates
        rates.kind, rates.level, rates.pitch = HANG, 10.24, 14.2
        self.book = self.navigator._exact_book()
        self.navigator.owner_actions, self.navigator.owner_index = (), 0
        self.asked, self.notes, self.logs = [], [], []
        self.navigator.exact_record = lambda **fields: self.notes.append(fields)
        self.navigator.log = self.logs.append

    def gauge(self, *answers):
        answers = list(answers)

        def ask(*args):
            self.asked.append(args)
            return answers.pop(0) if answers else None
        self.navigator.nest_height = ask

    def step(self, at=(0, 0)):
        return self.navigator._exact_step(*px(*at), self.ground.scale, self.ground)

    def test_an_unsure_height_follows_the_reading(self):
        self.book.anchor(135., sigma=12.)
        self.gauge((118., 1.))
        self.step()
        self.assertAlmostEqual(118., self.book.value, delta=.6)
        self.assertLess(self.book.sigma, 2.6)
        self.assertEqual([-17.], [n["exact_nest_gap"] for n in self.notes if "exact_nest" in n])
        self.assertEqual(1, sum("奇波蛋" in line for line in self.logs))

    def test_two_guesses_meet_where_their_errors_say(self):
        """模拟里直接换成量到的，撞的次数多一倍；按两边的把握加权，误差最小。"""
        self.book.anchor(120., sigma=3.)
        self.gauge((114., 3. / 1.6))                                      # 自报的误差放大 1.6 倍以后，两边一样准
        self.step()
        self.assertAlmostEqual(117., self.book.value, delta=.2)
        self.assertAlmostEqual(3. / math.sqrt(2), self.book.sigma, delta=.2)

    def test_a_much_worse_reading_changes_nothing(self):
        self.book.anchor(116., sigma=1.5)
        for answer in ((122., 5.), None):
            self.gauge(answer)
            self.step()
            self.assertAlmostEqual(116., self.book.value, delta=.1)
        self.assertEqual([], [n for n in self.notes if "exact_nest" in n])

    def test_it_never_claims_to_be_perfect(self):
        """位置要是一直偏半米，每次都往同一边错：反复加权也不能越算越自信。"""
        self.book.anchor(116., sigma=3.)
        for _ in range(12):
            self.gauge((116., .5))
            self.step()
        self.assertGreaterEqual(self.book.sigma, 1.)

    def test_small_corrections_stay_out_of_the_log(self):
        self.book.anchor(119., sigma=8.)
        self.gauge((117.5, 1.))
        self.step()
        self.assertEqual(0, sum("奇波蛋" in line for line in self.logs))
        self.assertAlmostEqual(117.5, self.book.value, delta=.3)

    def test_it_is_asked_with_the_raw_position_and_the_key_clock(self):
        """位置慢半拍这件事测高自己会补，不能给它推过的位置。"""
        self.book.anchor(116., sigma=4.)
        self.gauge()
        self.navigator.fix_age, self.navigator._exact_fix, self.navigator._exact_course = lambda fix: 2., "这一拍的位置", 90.
        self.world.keys.key("forward", True)
        self.step(at=(-30, 5))
        (x, y, scale, t, guess, sigma), = self.asked
        self.assertEqual((*px(-30, 5), self.ground.scale), (x, y, scale))
        self.assertAlmostEqual(self.world.clock(), t, delta=.5)
        self.assertAlmostEqual(116., guess, delta=.2)
        self.assertGreaterEqual(sigma, 4.)

    def test_without_a_known_height_it_is_not_asked(self):
        self.book.lose()
        self.gauge((118., 2.))
        self.step()
        self.assertEqual([], self.asked)

    def test_it_also_works_while_climbing_forward(self):
        self.navigator.direction.reset("test")
        self.book.anchor(150., sigma=20.)
        self.world.noise = 0.
        self.navigator._exact_watch = (self.ground, 1, self.world.clock())
        self.gauge((112., 1.))
        self.navigator.exact_during(.4)
        self.assertAlmostEqual(112., self.book.value, delta=1.)

    def test_a_climb_in_progress_goes_on(self):
        """按着升的时候定准：速度留着，后面接着往上推。"""
        self.book.anchor(130., sigma=20.)
        self.world.keys.key("up", True)
        self.world.t += 1.5
        self.gauge((118., 1.))
        self.navigator._exact_nest(*px(0, 0), self.ground.scale)
        self.world.t += 1.
        self.assertAlmostEqual(118. + 10.24, self.book.value, delta=.6)


class OldPositionTest(ResetTest):
    """看到的位置是半秒前的画面认出来的，主循环卡一下就是两三秒前的：按现在的速度往前推，再看前面够不够高。"""

    def setUp(self):
        self.ground = make(height=lambda x, z: 100. if x < 60 else 150.)
        self.navigator, self.world = self.nav(self.ground)
        rates = self.navigator.flight_rates
        rates.kind, rates.level = HANG, 10.
        self.navigator._exact_course, self.navigator._exact_fix = 90., "这一拍的位置"
        self.book = self.navigator._exact_book()
        self.book.anchor(130., sigma=1.)
        self.world.holding = True
        self.world.t += 2.

    def where(self, age):
        self.navigator.fix_age = lambda fix: age
        x, y = self.navigator._exact_now(*px(0, 0), self.ground.scale)
        return self.ground.data.world(x, y)

    def test_position_is_moved_along_by_its_age(self):
        """模拟里两张图 133 公里：不推撞 37 次，推了撞 22 次。"""
        for age, metres in ((None, 0.), (0., 0.), (.5, 5.), (3., 30.)):
            x, z = self.where(age)
            self.assertAlmostEqual(metres, x, delta=.1)
            self.assertAlmostEqual(0., z, delta=.01)
        self.assertLess(self.where(30.)[0], 41.)                       # 再久就说不准了，最多推四秒

    def test_age_is_taken_when_the_position_is_used(self):
        """取位置和用位置之间还要截图、记账：到用的时候才算有多旧。"""
        asked = []
        self.navigator.fix_age = lambda fix: asked.append(fix) or self.world.t - 1.8
        self.assertAlmostEqual(2., self.ground.data.world(*self.navigator._exact_now(*px(0, 0), self.ground.scale))[0], delta=.1)
        self.world.t += .3
        self.assertAlmostEqual(5., self.ground.data.world(*self.navigator._exact_now(*px(0, 0), self.ground.scale))[0], delta=.1)
        self.assertEqual(["这一拍的位置"] * 2, asked)

    def test_not_moving_or_no_course(self):
        self.world.holding = False
        self.assertAlmostEqual(0., self.where(3.)[0], delta=.01)
        self.world.holding, self.navigator._exact_course = True, None
        self.assertAlmostEqual(0., self.where(3.)[0], delta=.01)
        self.navigator._exact_course, self.navigator.fix_age = 90., None
        self.assertEqual(px(0, 0), self.navigator._exact_now(*px(0, 0), self.ground.scale))

    def test_climbing_forward_also_looks_from_where_it_is_now(self):
        """按着升的时候也要从现在的位置看：旧位置看着还来得及，其实已经到坡前了。"""
        self.navigator.direction.reset("test")
        self.world.noise = self.world.arrow = 0.
        self.world.heading = self.world.yaw = 90.
        self.world.x, self.world.y = px(20, 0)
        self.world.past.clear(); self.world.past.append((self.world.t, self.world.x, self.world.y, self.world.z))
        self.navigator._exact_watch = (self.ground, 1, self.world.clock())
        seen = []
        view = self.navigator._exact_view
        self.navigator._exact_view = lambda ground, x, y, z: seen.append(ground.data.world(x, y)[0]) or view(ground, x, y, z)
        self.navigator.fix_age = lambda fix: 1.
        self.navigator.exact_during(.4)
        self.assertAlmostEqual(30., seen[0], delta=1.5)

    def test_glide_does_not_count_the_lag_twice(self):
        self.navigator.exact_target = px(100, 0)
        x = self.ground.data.world(*self.navigator._exact_glide(*px(0, 0), self.ground.scale))[0]
        self.navigator.fix_age = None
        older = self.ground.data.world(*self.navigator._exact_glide(*px(0, 0), self.ground.scale))[0]
        self.navigator.fix_age = lambda fix: .5
        self.assertAlmostEqual(3., older - self.ground.data.world(*self.navigator._exact_glide(*px(0, 0), self.ground.scale))[0], delta=.1)


class TurningTest(ResetTest):
    """正在拐弯时，身前的东西多半已经绕开了。"""

    def setUp(self):
        self.ground = make(items=[(13, -40, 40, 40, 100, 160)])        # 东边 13 米外一堵 60 米高的墙
        self.navigator, _ = self.nav(self.ground)
        rates = self.navigator.flight_rates
        rates.kind, rates.level, rates.pitch = HANG, 10.24, 14.2
        self.navigator._exact_book().anchor(116., sigma=1.)
        self.navigator._exact_course = 90.

    def highest(self, target):
        self.navigator.exact_target = px(*target)
        self.navigator.owner_route = route((0, 0), target)
        self.navigator.exact_aim(*px(0, 0))
        return self.navigator._exact_view(self.ground, *px(0, 0), 116.).highest()

    def test_wall_straight_ahead_counts_when_flying_at_it(self):
        self.assertGreater(self.highest((12, 0)), 160.)

    def test_wall_is_left_out_when_already_turning_away(self):
        """要往北拐、眼下还朝东：照直看会撞墙，其实转得过去。原来会停下来升六十米。"""
        self.assertLess(self.highest((-20, 100)), 125.)


class SideTest(ResetTest):
    def test_forbidden_side_is_not_taken(self):
        ground = make(items=[(20, -6, 32, 6, 100, 190)])
        nav, _ = self.nav(ground)
        nav._exact_book().anchor(115., sigma=1.)
        nav.exact_allowed = lambda a, b: b[1] <= px(0, 0)[1] + 1e-6        # 只许往上（北）偏
        x, y = nav.exact_aim(*px(0, 0))
        self.assertLess(y, px(0, 0)[1])
        nav.exact_allowed = lambda a, b: False
        self.assertEqual(px(100, 0), nav.exact_aim(*px(0, 0)))

    def test_goes_straight_when_nothing_is_in_the_way(self):
        nav, _ = self.nav(make())
        nav._exact_book().anchor(116., sigma=1.)
        self.assertEqual(px(100, 0), nav.exact_aim(*px(0, 0)))

    def test_goes_straight_to_the_last_waypoint_when_close(self):
        ground = make(items=[(20, -6, 32, 6, 100, 190)])
        nav, _ = self.nav(ground)
        nav.exact_target, nav.remaining_index = px(8, 0), 1
        nav._exact_book().anchor(115., sigma=1.)
        self.assertEqual(px(8, 0), nav.exact_aim(*px(0, 0)))

    def test_keeps_stepping_aside_across_a_waypoint_on_the_way(self):
        """中间航点就在眼前、后面有石柱：不能因为快到航点了就不绕，改成停下来爬几十米。"""
        ground = make(items=[(40, -6, 52, 6, 100, 190)])
        nav, _ = self.nav(ground)
        nav.exact_target, nav.owner_route = px(8, 0), route((8, 0), (100, 0))
        nav._exact_book().anchor(116., sigma=1.)
        self.assertNotEqual(px(8, 0), nav.exact_aim(*px(0, 0)))
        self.assertGreaterEqual(max(abs(ground.data.world(*p)[1]) for p in nav._exact_way), 11)


# ResetTest 的用例只跑一遍，子类只借它的 nav()
for name in [n for n in vars(ResetTest) if n.startswith("test_")]:
    for child in (ContactTest, DuringTest, SideTest):
        setattr(child, name, None)


class HookTest(unittest.TestCase):
    def test_off_by_default(self):
        self.assertIsNone(ExactFollow.exact_source)
        self.assertFalse(ExactFollow.exact_holds)
        nav = SimpleNamespace(floor_follow=True, owner_replay=True, exact_source=None, flight_rates=None, flight_keys=None)
        self.assertIsNone(ExactFollow._exact(nav))

    def test_old_ledger_is_replaced_not_reused(self):
        """贴地开关打开、中途数据包才可用时，旧的 AltitudeTrack 不能当新账本用。"""
        from src.kibo.terrain_floor import AltitudeTrack
        nav = SimpleNamespace(owner_alt=AltitudeTrack(), flight_rates=FlightRates(), flight_keys=FlightKeys(clock=lambda: 0.),
                              owner_route=SimpleNamespace(region="test"))
        self.assertIsInstance(ExactFollow._exact_book(nav), AltitudeLedger)


if __name__ == "__main__":
    unittest.main()
