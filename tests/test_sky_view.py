"""镜头没看准、朝着天的时候不往前飞（sky_view，exact_follow「镜头朝哪」）。"""
import json
import math
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.flight_motion import FIXED, HANG
from src.kibo.flight_rates import FlightRates, HoldWatch
from src.kibo.game_launcher import LaunchPaused
from src.kibo.route import Route, Stuck, Waypoint
from src.kibo.sky_view import sees_sky
from src.kibo.still_watch import GAP_S, StillWatch
from src.kibo.terrain_follow import plan
from src.tasks.KiboRouteTask import KiboRouteTask, _EggHands
from tests import test_exact_follow as fly
from tests.test_exact_ground import make, px
from tests.test_terrain_follow import road
from tools import sim_terrain_flight as sim


def replay(one):
    """把记下来的一按从头喂给软件里同一套（StillWatch、HoldWatch.sample），返回松键后的结果。"""
    direction = 1 if one["key"] == "space" else -1
    watch, times, now = HoldWatch(FlightRates(), direction, False), [], [0., None]

    def shift(_old, _new):
        since = max(t for t in times[:-1] if now[0] - t >= GAP_S)
        return None if now[1] is None else now[1] * (now[0] - since) / GAP_S      # 记录里已经折成每 0.25 秒的了
    scene = StillWatch(shift, watch.slowed)
    for t, reading, moved in one["rows"]:
        times.append(t)
        now[:] = t, moved
        still = scene.feed(np.zeros((8, 8, 3), np.uint8), t)
        watch.log.append((t, reading, still, scene.shift))
        watch.sample(reading, t, still, scene.moved, scene.stopped)
    return watch.finish(one["held"])


class SeesSkyTest(unittest.TestCase):
    """真记录 2026-12-23：镜头没放平的三趟各三按，和别的趟里随便抽的二十按。"""
    records = json.loads((Path(__file__).parent / "hold_records.json").read_text(encoding="utf-8"))

    def test_real_presses_with_the_camera_up(self):
        self.assertEqual(9, len(self.records["sky"]))
        for one in self.records["sky"]:
            with self.subTest(one["run"], t=one["t"]):
                self.assertIs(True, replay(one).sky)

    def test_ordinary_presses(self):
        self.assertEqual(20, len(self.records["moving"]))
        for one in self.records["moving"]:
            with self.subTest(one["run"], t=one["t"]):
                self.assertIs(False, replay(one).sky)

    def test_what_says_nothing(self):
        still = [(k * .1, 900, None, .2) for k in range(4, 12)]
        self.assertIs(True, sees_sky(still, 1.2, False))
        for name, trace, held, forward in (
                ("边飞边按", still, 1.2, True),
                ("按得太短", still, .7, False),
                ("没看够几眼", still[:3], 1.2, False),
                ("读数没动，人没动", [(t, 0, s, m) for t, _, s, m in still], 1.2, False),
                ("读数读不出来", [(t, None, s, m) for t, _, s, m in still], 1.2, False),
                ("画面看不出来", [(t, r, None, None) for t, r, *_ in still], 1.2, False),
                ("一眼都没记", [], 1.2, False)):
            with self.subTest(name):
                self.assertIsNone(sees_sky(trace, held, forward))


class Camera(sim.World):
    """镜头真仰多少度由 up 定；仰着的时候两侧全是天，画面不动。吊挂的仰过 30 度，按着前进就照镜头方向升（flight_code_semantics.json，没实机试过）。
    good：第几次放平才真的放平，None 是怎么放都不行。proven：真放平了的那次，软件看没看准。"""

    def __init__(self, *args, good=1, proven=True, doubt=True, up=45., **more):
        self.up, self.good, self.proven, self.doubt = up, good, proven, doubt
        self.levels, self.levelled_t, self.pushed = 0, 0., 0.
        super().__init__(*args, **more)

    def watcher(self, slowed):
        watch = super().watcher(slowed)
        real = watch._shift
        watch._shift = lambda a, b: .2 if self.up else real(a, b)
        return watch

    def _drive(self, dt, forward, key):
        far, rise = super()._drive(dt, forward, key)
        if self.up:
            self.pushed += dt if forward else 0.
            if forward and not key:
                a = math.radians(self.up)
                return far * math.cos(a), rise + self.motion.vh * math.sin(a) * dt
        return far, rise

    def relevel(self):
        self.forward(False)
        self.sleep(2.5)
        self.levels, self.levelled_t = self.levels + 1, self.t
        if self.good is not None and self.levels >= self.good:
            self.up, self.doubt = 0., not self.proven


def wired(world, ground, nav=None):
    nav = nav or fly.ResetTest.wire(sim.navigator(world, ground))
    nav.relevel, nav.exact_level_sure = world.relevel, lambda: not world.doubt
    nav.exact_leveled = lambda: (world.levels, world.t - world.levelled_t)
    nav.owner_actions, nav.owner_index = (), 0
    return nav


class LookTest(unittest.TestCase):
    def start(self, height=130., ground=None, **more):
        self.ground = ground or make()
        self.world = Camera(self.ground, px(0, 0), np.random.default_rng(1), region="test", blank=0., **more)
        self.nav = wired(self.world, self.ground)
        self.nav.flight_rates.level, self.nav.flight_rates.kind = self.world.speed, self.world.kind
        self.world.z = self.world.eye[0] = height
        self.book = self.nav._exact_book()
        self.book.anchor(height, sigma=1.)
        self.nav._owner_xy = px(0, 0)
        self.world.sleep(20.)

    def hands(self):
        fix = SimpleNamespace(located=True, region="test", x=self.world.x, y=self.world.y)
        return _EggHands(SimpleNamespace(sleep=self.world.sleep, log_info=None), self.nav, lambda: fix, "test")

    def step(self):
        return self.nav._exact_step(self.world.x, self.world.y, self.ground.scale, self.ground)

    def test_looks_at_once_when_unsure_and_levels_before_going_on(self):
        for kind in (HANG, FIXED):
            with self.subTest(kind=kind):
                self.start(117., kind=kind)                             # 高度正好，本来什么键都不用按
                self.assertTrue(self.step())
                self.assertEqual((1, 0.), (self.world.levels, self.world.pushed))
                self.assertTrue(self.world.holding)                     # 放平了才接着往前飞
                self.assertFalse(self.nav._exact_quit)
                self.assertAlmostEqual(self.world.z, self.book.value, delta=2.)

    def test_a_picture_that_moves_needs_no_levelling_and_is_asked_once(self):
        self.start(up=0.)
        self.assertTrue(self.step())
        self.assertEqual(0, self.world.levels)
        taps = self.world.taps
        self.nav._exact_clear_sky()
        self.assertEqual(taps, self.world.taps)
        self.world.levels += 1                                          # 又放了一次平，还是没看准：再看一眼
        self.nav._exact_clear_sky()
        self.assertGreater(self.world.taps, taps)

    def test_never_flies_on_with_the_camera_up(self):
        """放三次不成就传送一次，再不成就停下这一趟；中间一次都没有按着前进。"""
        self.start(good=None)
        self.nav.exact_sky_stop = Mock(side_effect=LaunchPaused("镜头放不平"))
        self.assertTrue(self.step())
        self.assertEqual(3, self.world.levels)
        self.assertTrue(self.nav._exact_sky_out)
        self.assertTrue(self.nav.exact_gave_up())
        self.nav.exact_sky_stop.assert_not_called()
        self.assertEqual((0., False), (self.world.pushed, self.world.holding))
        self.nav._exact_reset()
        self.world.levels += 1                                          # 传送落地，又没放平
        with self.assertRaises(LaunchPaused):
            self.step()
        self.assertEqual((0., False), (self.world.pushed, self.world.holding))

    def test_waits_for_the_teleport_without_flying_on(self):
        """丢着定位往上升的时候才发现镜头放不平：认回位置以后也不往前飞，等着传送走。"""
        self.start(good=None)
        self.assertIs(False, self.nav._exact_clear_sky())
        self.nav.exact_gave_up()
        taps = self.world.taps
        self.assertTrue(self.step())
        self.assertTrue(self.nav.exact_gave_up())
        self.assertEqual((taps, 0., False), (self.world.taps, self.world.pushed, self.world.holding))

    def test_looks_before_gliding_without_a_position(self):
        """刚放过平、没看准，紧接着丢了定位：往前滑以前先看一眼，放不平就不滑。"""
        for good, may in ((1, True), (None, False)):
            with self.subTest(good=good):
                self.start(good=good)
                self.nav._exact_course = 90.
                self.assertIs(may, self.nav._exact_blind())
                self.assertEqual(0., self.world.pushed)

    def test_no_place_or_no_mount_means_no_looking(self):
        """这一段刚开头还没认出过人在哪，或者人不在坐骑上：不看这一眼，照原来的走。以前这样按升会报错，整趟停掉。"""
        for name, change, mounted in (("一眼都没认出来", dict(_owner_xy=None, last_route_position=None), True),
                                      ("换了段，还没飞过一拍", dict(_owner_xy=None), True),
                                      ("没有起点可记", dict(last_route_position=None), True), ("不在坐骑上", {}, False)):
            with self.subTest(name):
                self.start(good=None)
                self.nav._exact_course = 90.
                vars(self.nav).update(change)
                taps = self.world.taps
                self.assertIs(True, self.nav._exact_blind(mounted))
                self.assertEqual((taps, 0), (self.world.taps, self.world.levels))

    def test_a_press_that_sees_things_move_forgets_the_teleport(self):
        """传送走以后停着按过一次、画面在动，镜头就是好的：很久以后再碰上一次，照样先传送一次，不直接停掉整趟。"""
        self.start(doubt=False, up=0.)
        self.nav._exact_sky_ports = 1
        self.nav._exact_press(1, 1.5, True)
        self.assertEqual(0, self.nav._exact_sky_ports)

    def test_a_good_look_forgets_the_teleport(self):
        self.start(good=4)
        self.step()
        self.assertEqual(1, self.nav._exact_sky_ports)
        self.nav._exact_reset()
        self.world.levels -= 1
        self.assertTrue(self.step())
        self.assertEqual((0, False), (self.nav._exact_sky_ports, self.nav._exact_sky_out))

    def test_any_climb_on_the_spot_notices(self):
        """软件以为放平了，其实朝着天：停下来升的那一按就看得出来，先放平再往前飞。刚放平十二秒以内的不认。"""
        for waited, levels in ((20., 1), (5., 0)):
            with self.subTest(waited=waited):
                self.start(doubt=False)
                self.world.levelled_t = self.world.t - waited
                self.nav._exact_press(1, 1.5, True)
                self.assertEqual(levels, self.world.levels)

    def test_head_against_a_roof_is_not_the_sky(self):
        """顶着石板，画面当然不动。"""
        self.start(116., make(items=[(-30, -30, 30, 30, 118, 124)]), up=0., doubt=False)
        self.nav._exact_lid(self.ground, *px(0, 0))
        self.nav._exact_press(1, 2., True)
        self.assertEqual(0, self.world.levels)
        self.assertAlmostEqual(116., self.book.value, delta=1.5)

    def test_landing_keeps_the_camera_where_it_was_put(self):
        """捡蛋、打群落在落点上空挪的时候，镜头是特意压下去的，踩到地再按一下画面也不动：不许当成朝着天，把镜头抬平就看不见蛋了。"""
        for doubt in (True, False):
            with self.subTest(doubt=doubt):
                self.start(doubt=doubt)
                self.nav._exact_skyward = True                          # 飞过来最后那一按看出来的，还没来得及放平
                self.hands().lift(-1, 1.5)
                self.assertEqual(0, self.world.levels)
                self.nav._exact_press(-1, 1.5, True)                    # 接着飞的时候照样看
                self.assertEqual(1, self.world.levels)

    def test_landing_still_feels_the_ground_while_unsure(self):
        """没看准时画面停住不算碰到东西，是说飞着的时候。落地要认得出踩到地，它自己另外会看字、再按一次。"""
        self.start(108., up=0.)
        self.book.anchor(118., sigma=3.)                                # 推算偏高十米：往下按的那一下踩到了地
        self.assertTrue(self.hands().lift(-1, 2.5))
        self.assertAlmostEqual(self.world.z, self.book.value, delta=1.5)

    def test_a_still_picture_while_unsure_does_not_move_the_book(self):
        """2026-12-23 041245 趟第 111 秒：镜头朝着天，降了两秒画面一动不动，被当成碰到地面，高度改低 28 米。"""
        self.start(140., up=0.)
        self.nav._exact_clear_sky()                                     # 看过一眼，那时画面在动
        self.world.up, taps = 45., self.world.taps
        self.assertTrue(self.step())                                    # 多出二十来米，停下来降
        self.assertGreater(self.world.taps, taps)
        self.assertLess(self.nav._exact_hold.metres, 0.)
        self.assertFalse(self.nav._exact_hold.blocked)
        self.assertGreater(self.world.z, 110.)
        self.world.up = 0.                                              # 停稳了再比，别让仰着的镜头带着往上升
        self.world.sleep(1.)
        self.assertAlmostEqual(self.world.z, self.book.value, delta=2.)

    def test_no_touching_down_while_unsure(self):
        self.start(up=0.)
        self.assertFalse(self.nav._exact_touch(self.ground, *px(0, 0), self.ground.scale))
        self.world.doubt, self.nav._exact_touch_s = False, -math.inf
        self.assertTrue(self.nav._exact_touch(self.ground, *px(0, 0), self.ground.scale))


class WholeFlightTest(unittest.TestCase):
    """从传送落地开始飞一整段。"""
    line = (-170, 0), (-60, 0), (60, 0), (170, 0)

    def flight(self, ground=None, lost=0., new=False, **more):
        """lost：开头这么多秒认不出人在哪。new：这个号还没量过镜头转速。"""
        ground = ground or make()
        made, worlds = sim.navigator, []

        def navigator(world, ground, log):
            worlds.append(world)
            world.lost_until = lost
            nav = wired(world, ground, made(world, ground, log))
            nav.exact_rates_new = lambda: new
            return nav
        with patch.object(sim, "World", Camera), patch.object(sim, "navigator", navigator):
            return fly.Flight(ground, *self.line, **more)

    def test_noticed_on_takeoff_before_going_forward(self):
        """一起飞镜头就朝着天：起飞那一升认出来，放平以前一步都不往前。"""
        flight = self.flight(good=2)
        self.assertTrue(flight.result["done"])
        self.assertEqual(2, flight.world.levels)
        self.assertEqual(0., flight.world.pushed)
        self.assertLess(max(h for _, _, _, h in flight.path), 100 + 45)

    def test_no_place_at_the_very_start(self):
        """第一眼就认不出人在哪，镜头又没看准，或者还没量过镜头转速：等认出来再飞，不报错。"""
        for name, more in (("没看准", dict(proven=False)), ("还没量过", dict(up=0., doubt=False, new=True))):
            with self.subTest(name):
                flight = self.flight(lost=12., **more)
                self.assertTrue(flight.result["done"])
                self.assertEqual([], flight.result["hits"])

    def test_teleports_once_and_goes_on(self):
        flight = self.flight(good=4)
        self.assertEqual((1, 0.), (len(flight.result["stuck"]), flight.world.pushed))
        self.assertTrue(flight.result["done"])

    def test_unsure_all_along_climbs_and_dives_on_the_spot_only(self):
        """一直没看准、画面却看得见在动：照飞，升降都停下来做，高度照样准。看准了马上换回来。"""
        hill = make(height=lambda x, z: 100 + 45 * math.exp(-(x / 30) ** 2))
        for doubt in (True, False):
            with self.subTest(doubt=doubt):
                slanted, real = [], sim.World.tap

                def tap(world, key, seconds):
                    slanted.append(world.holding)
                    return real(world, key, seconds)
                with patch.object(sim.World, "tap", tap):
                    flight = self.flight(hill, up=0., doubt=doubt)
                self.assertTrue(flight.result["done"])
                self.assertEqual([], flight.result["hits"])
                self.assertEqual(not doubt, any(slanted))
                self.assertLess(max(h for _, h in flight.at(150)), 100 + 40)


class StillPlanTest(unittest.TestCase):
    """terrain_follow.plan(still=True)。"""

    def rates(self, kind=HANG):
        rates = FlightRates()
        rates.level, rates.kind, rates.pitch = 10., kind, 10.
        return rates

    def ahead(self, *need):
        return road(lambda s: need[min(len(need) - 1, int(s // 10))])

    def test_only_on_the_spot(self):
        for kind in (HANG, FIXED):
            rates = self.rates(kind)
            for name, ahead, z in (("要升", road(lambda s: 115. + .3 * s), 113.), ("要降", self.ahead(*[115] * 10), 140.)):
                with self.subTest(name, kind=kind):
                    usual, still = plan(ahead, z, rates), plan(ahead, z, rates, still=True)
                    self.assertFalse(usual.hover)
                    self.assertTrue(still.hover)
                    self.assertEqual(usual.direction, still.direction)

    def test_how_far(self):
        rates = self.rates()
        up = plan(self.ahead(*[130] * 10), 118., rates, still=True)
        self.assertAlmostEqual(12 + 4, rates.gain(1, up.seconds, False), delta=.5)
        up = plan(self.ahead(*[190] * 10), 118., rates, still=True)
        self.assertAlmostEqual(25., rates.gain(1, up.seconds, False), delta=.5)
        self.assertIsNone(plan(self.ahead(*[115] * 10), 124., rates, still=True), "多出不到 8 米，不值得停下来")
        self.assertIsNone(plan(self.ahead(115, 115, 128, 128, *[115] * 6), 134., rates, still=True), "三十米内又要升回来")


class TaskTest(unittest.TestCase):
    def task(self, rates=None, **more):
        task = object.__new__(KiboRouteTask)
        vars(task).update(_rates_who="甲", _camera_rates=rates, _rates_misses=0, _rates_here=False, _rates_flown=False, _ground_lens=0.,
                          log_info=Mock(), info_set=Mock(), **more)
        return task

    def test_not_measured_in_two_places_flies_by_the_settings_a_bit_higher(self):
        task, again = self.task(), Mock()
        task._ground_again = again
        with patch.object(KiboRouteTask, "_pitch_watch", return_value=Mock()):
            self.assertTrue(task._rates_new())
            task._rates_missed()
            task._rates_missed()                                        # 同一处又试了一次，不算第二处
            self.assertTrue(task._rates_new())
            task._camera_reset()
            self.assertEqual(-math.inf, task._rates_next, "落地马上再量一次")
            self.assertTrue(task._rates_new())
            task._camera_reset()                                        # 第二处连试都没试成，也算
        self.assertFalse(task._rates_new())
        again.assert_called_once()
        self.assertEqual(5., task._ground_lens)
        self.assertEqual(1, sum("没量成" in str(call) for call in task.log_info.call_args_list))
        task.info_set.assert_called_once()
        ground = SimpleNamespace(data=SimpleNamespace(version="1"))
        with patch("src.kibo.exact_ground.ground_for", return_value=ground) as asked, patch("src.kibo.game_version.outdated", return_value=None):
            task._ground_by_age("xysg", 15.)
        self.assertEqual(20., asked.call_args.args[1])

    def test_measured_accounts_are_left_alone(self):
        task = self.task(rates=object())
        self.assertFalse(task._rates_new())
        with patch.object(KiboRouteTask, "_pitch_watch", return_value=Mock()):
            task._camera_reset()
        self.assertEqual(0, task._rates_misses)

    def test_leaving_because_of_the_camera_is_not_a_bad_spot(self):
        """镜头放不平才传送走的，那里没有过不去，不许记成卡点。"""
        for lens, learned in ((True, 0), (False, 1)):
            with self.subTest(lens=lens):
                task = self.task(_hold_forward=Mock(), _state=lambda: SimpleNamespace(mounted=True), _teleport_to_start=Mock(return_value=True),
                                 _mount=Mock(return_value=True), _learn_replay_stuck=Mock())
                tries = []

                class Nav:
                    def walk(self, route, *_, **__):
                        self._exact_sky_out = lens
                        tries.append(len(route.waypoints))
                        if len(tries) == 1:
                            raise Stuck(1, ("fls", 1., 1.))
                with patch("src.kibo.map_service.MapService"):
                    task._walk(Nav(), Route("线", "fls", [Waypoint(k, k) for k in range(5)]), 1, None, lambda lap, index: None, False)
                self.assertEqual(2, len(tries))
                self.assertEqual(learned, task._learn_replay_stuck.call_count)

    def test_stops_and_says_why(self):
        task = self.task()
        with self.assertRaises(LaunchPaused):
            task._lens_stuck()
        self.assertTrue(task.log_info.call_args.kwargs["notify"])
        self.assertIn("镜头", task.log_info.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
