"""P0-1 合成对照。只用虚拟时钟、双像素网格和内存帧。"""
import math
import unittest
from types import SimpleNamespace
from dataclasses import replace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.route import (FlightHeight, MotionDirection, Navigator, Route, TouchProbe, Waypoint, angle_diff,
                            bearing, calibrate_turn, cruise_turn)
from src.kibo.route_sim import SimWorld
from src.tasks.KiboRouteTask import KiboRouteTask, SENSITIVITY


def fix(x, y, arrow=0., region="fls"):
    return SimpleNamespace(located=True, region=region, mounted=True, m_per_px=.305,
                           x=x, y=y, heading=arrow)


class DirectionTest(unittest.TestCase):
    def setUp(self):
        self.course = MotionDirection()
        for t, y in ((0, 24), (.5, 12), (1., 0)):
            self.course.observe(t, fix(0, y), True)
        self.assertEqual(self.course.yaw, 0.)

    def test_hover_and_repeated_short_presses_do_not_reanchor(self):
        d = self.course
        d.turn(1170 / 13)
        for i, dx in enumerate((0, 2, 4, 0, 2, 4)):
            t = 4. + i
            d.observe(t, fix(0, 0), True)
            d.observe(t+.28, fix(dx, 0, i*12.), True)
            self.assertFalse(d.straight)
            d.observe(t+.5, fix(dx, 0, i*12.), False)
            self.assertEqual(d.yaw, 90.)
        # 原来只看箭头，悬停时会再次要求右转。
        self.assertEqual(cruise_turn(angle_diff(90., 0.)), 45.)
        self.assertEqual(cruise_turn(angle_diff(90., d.yaw)), 0.)
        d.turn(-1300 / 13)
        self.assertEqual(d.yaw, 350.)

    def test_half_turn_arc_then_stable_displacement(self):
        d = self.course
        d.turn(180.)
        d.observe(2., fix(0, 0), True)
        d.observe(2.4, fix(10, 0, 72), True)
        d.observe(2.8, fix(16, 12, 172), True)
        chord = bearing(0, 0, 16, 12)
        self.assertAlmostEqual(angle_diff(180, chord), 53.13, places=2)
        self.assertGreater(math.hypot(16, 12)*.305, 4.)
        self.assertIsNone(d.track)
        self.assertEqual(d.yaw, 180.)
        d.observe(3.2, fix(16, 22, 177), True)
        self.assertFalse(d.straight)  # 时间已够，路径仍包含弯折
        d.observe(3.6, fix(16, 32, 179), True)
        d.observe(4., fix(16, 42, 180), True)
        self.assertTrue(d.straight)
        self.assertEqual(d.track, 180.)

    def test_two_pixel_fallback_and_arrow_outliers(self):
        for arrow in (None, 75., 89., 270.):
            d = MotionDirection()
            d.turn(90)
            for t, x in ((0, 0), (.28, 2), (.6, 12), (.99, 22)):
                d.observe(t, fix(x, 0, arrow), True)
                self.assertIsNone(d.yaw)
            self.assertGreater(2*.305, .6)  # 原无箭头回退会在一个网格步长后放行
            d.observe(1.2, fix(28, 0, arrow), True)
            self.assertEqual(d.yaw, 90.)

    def test_invalid_tick_jump_wrong_region_and_time_interrupt_only_track(self):
        for t, sample in ((.9, fix(0, -8)), (4., fix(0, -8)), (1.2, fix(300, 0)),
                          (1.2, fix(0, -8, region="xysg")), (1.2, SimpleNamespace(located=False))):
            d = MotionDirection()
            d.observe(0., fix(0, 24), True)
            d.observe(.5, fix(0, 12), True)
            d.observe(1., fix(0, 0), True)
            d.turn(45.)
            d.observe(1., fix(0, 0), True)
            d.observe(t, sample, True)
            self.assertEqual(d.yaw, 45.)
            self.assertEqual(d.correct(0.), 45.)
            self.assertIsNone(d.track)
            self.assertFalse(d.straight)

    def test_repeated_fix_retains_stale_track_and_speed(self):
        d = self.course
        for t in (1.2, 1.8, 2.1):
            d.observe(t, fix(0, 0), True)
            self.assertEqual(d.track, 0.)
            self.assertAlmostEqual(d.speed, 24*.305)
            self.assertTrue(d.stale)
            self.assertFalse(d.straight)

    def test_navigator_accumulates_rounded_pixels(self):
        world = SimWorld()
        turns = []
        nav = Navigator(world.state, turns.append, world.forward, self.fail, world.sleep,
                        lambda: world.time, self.fail, tick=.25)
        # 前一段已校准镜头，转向时累计真实整像素。
        nav.direction = self.course
        nav.direction.region = "模拟"
        nav.direction.interrupt()
        nav._turn(90.)
        nav.pixels_per_degree = 13.
        nav._turn(1.06)
        self.assertAlmostEqual(nav.direction.yaw, 90 + 14/13)
        self.assertEqual(turns, [90., 1.06])

    def test_navigator_uses_intent_while_body_catches_up(self):
        world = SimWorld()
        commands = []

        def turn(degrees):
            commands.append((world.time, degrees))
            # 模拟角色仍沿原方向移动，箭头尚未追上镜头。

        nav = Navigator(world.state, turn, world.forward, self.fail, world.sleep,
                        lambda: world.time, self.fail, tick=.25)
        nav.direction.reset(offset=0.)  # 上坐骑时已确认镜头与箭头一致
        nav.walk(Route("转身", "模拟", [Waypoint(45, 0)], arrive_m=2),
                 visit=lambda _: world.time >= 2.)
        self.assertGreaterEqual(len(commands), 2)
        first, second = commands[:2]
        self.assertAlmostEqual(first[0], .25)
        self.assertLess(second[0] - first[0], 1.)
        self.assertEqual(first[1], 45.)
        aim = bearing(0., -5*second[0], 45, 0)
        self.assertAlmostEqual(second[1], cruise_turn(angle_diff(aim, 45.)))
        self.assertLess(second[1], cruise_turn(angle_diff(aim, 0.)))

    def test_wall_prediction_survives_repeated_position_after_turn(self):
        w = SimWorld(obstacle=lambda world: True)
        w.mounted = True
        events, samples, reverse = [], [], []

        def wall(sample, continuous, now):
            samples.append(continuous)
            return samples[-2:] == [True, True]

        nav = Navigator(w.state, lambda d: None, w.forward, self.fail, w.sleep,
                        lambda: w.time, lambda msg: None, tick=.2, takeoff=0,
                        climb=w.sleep, reverse=reverse.append, wall_sample=wall,
                        route_event=lambda kind, *pos: events.append(kind))
        nav.direction.reset(offset=0.)
        def visit(sample):
            if not samples:
                nav._turn(10.)
            return "wall_ahead" in events
        nav.walk(Route("顶墙", "模拟", [Waypoint(0, -30)]), visit=visit)
        self.assertIn("wall_ahead", events)
        self.assertEqual(samples[-2:], [True, True])
        self.assertEqual(reverse, [1.25])

    def test_cruise_level_when_every_other_position_repeats(self):
        w = SimWorld()
        w.mounted = True
        def slow():
            return replace(w.state(), y=-int(w.time / .4 + 1e-6)*3.2)
        nav = Navigator(slow, self.fail, w.forward, self.fail, w.sleep,
                        lambda: w.time, self.fail, tick=.2, climb=lambda seconds: None)
        nav.cruise_camera = Mock()
        nav.walk(Route("回正", "模拟", [Waypoint(0, -55)], arrive_m=2))
        nav.cruise_camera.assert_called_once()

    def test_second_leg_and_teleport_use_arrow_before_track(self):
        w = SimWorld()
        turns = []
        nav = Navigator(w.state, turns.append, w.forward, self.fail, w.sleep,
                        lambda: w.time, self.fail, tick=.25)
        route = Route("分段", "模拟", [Waypoint(45, 0)], arrive_m=2)
        for teleported in (False, False, True):
            before = w.time
            nav.walk(route, visit=lambda s: w.time - before >= .45, teleported=teleported)
            self.assertTrue(nav.direction.turned)
            self.assertIsNone(nav.direction.yaw)
        self.assertEqual(turns, [45.]*3)
        nav.direction.reset()
        self.assertFalse(nav.direction.turned)

    def test_slip_uses_distance_since_last_progress(self):
        # 斜飞中途刷新最近距离，累计侧滑应中断。若误用一秒位移则第 1.5 秒触发 L1。
        w = SimWorld()
        w.mounted = True
        events = []
        def state():
            d = 4.7 * min(.5, w.time) + 1.65 * max(0., w.time - .5)
            return replace(w.state(), x=d/math.sqrt(2), y=-d/math.sqrt(2))
        nav = Navigator(state, Mock(), w.forward, self.fail, w.sleep, lambda: w.time, Mock(),
                        tick=.25, takeoff=0, climb=w.sleep, reverse=w.sleep,
                        route_event=lambda kind, *pos: events.append(kind))
        nav.walk(Route("斜飞", "模拟", [Waypoint(0, -50)]), visit=lambda s: w.time > 1.6)
        self.assertNotIn("L1", events)

    def test_no_arrow_or_motion_does_not_steer_by_old_yaw(self):
        d = self.course
        self.assertIsNone(d.correct(None))
        d.turn(40.)
        self.assertIsNone(d.correct(None))
        self.assertEqual(d.correct(0.), 40.)
        w = SimWorld(missing=1., obstacle=lambda world: True)
        nav = Navigator(w.state, self.fail, w.forward, self.fail, w.sleep, lambda: w.time, self.fail, tick=.2)
        d.region = "模拟"
        nav.direction = d
        nav.walk(Route("无箭头", "模拟", [Waypoint(45, 0)]), visit=lambda s: w.time > .6)

    def test_second_leg_no_heading_skips_terrain(self):
        w = SimWorld(missing=1.)
        w.mounted = True
        lookup = Mock(return_value=None)
        nav = Navigator(w.state, self.fail, w.forward, self.fail, w.sleep,
                        lambda: w.time, self.fail, tick=.2, terrain=lookup,
                        climb=lambda seconds: None, takeoff=0)
        nav.direction.turn(90)
        nav.walk(Route("第二段", "模拟", [Waypoint(0, -30)]), visit=lambda s: w.time > .1)
        lookup.assert_not_called()
        flight = FlightHeight(height=40.)
        flight.decay_floor = Mock()
        nav.flight = flight
        nav.terrain = Mock(return_value=None)  # 当前点取样与前瞻独立
        start = w.time
        nav.walk(Route("飞行", "模拟", [Waypoint(0, -30)]), visit=lambda s: w.time-start > .1)
        lookup.assert_not_called()
        self.assertIs(flight.decay_floor.call_args.args[-1], True)

    def test_second_leg_retreat_aims_by_arrow(self):
        w = SimWorld()
        turns = []
        nav = Navigator(w.state, turns.append, w.forward, self.fail, w.sleep,
                        lambda: w.time, lambda msg: None, reverse=self.fail)
        route = Route("退出", "模拟", [Waypoint(0, -20)])
        nav.direction.turn(45.)
        nav.walk(route, visit=lambda s: True)
        self.assertFalse(nav.direction.turned)
        nav.trail.append((20, 0))
        self.assertTrue(nav._retreat(route, w.state()))
        self.assertEqual(turns, [90.])

    def test_probe_veto_in_either_body_or_camera_projection(self):
        for axis in (0, 1):
            zone = SimpleNamespace(crosses=lambda a, b: abs(b[axis]) > 10)
            self.assertFalse(TouchProbe.safe_ahead(fix(0, 0), [zone], intent=90.))
        self.assertTrue(TouchProbe.safe_ahead(fix(0, 0), [], intent=None))

    def test_navigator_one_bad_fix_preserves_turn(self):
        for fault in ("lost", "region"):
            w = SimWorld()
            def state():
                if .4 < w.time < .6:
                    return replace(w.state(), fix=fault != "lost", region="other")
                return w.state()
            nav = Navigator(state, lambda d: None, w.forward, self.fail, w.sleep,
                            lambda: w.time, lambda msg: None, tick=.25)
            seen = []
            def visit(sample):
                seen.append((w.time, nav.direction.yaw))
                return w.time > .6
            nav.direction.reset(offset=3.)
            nav.walk(Route("断点", "模拟", [Waypoint(45, 0)]), visit=visit)
            self.assertEqual(seen[0][1], 3.)
            self.assertAlmostEqual(seen[-1][1], 48.)

    def test_map_service_snapshot_uses_installed_fields_only(self):
        from contextlib import nullcontext
        from src.kibo.map_service import MapService
        # 只提供安装版已有的定位字段，避免构造服务或读取用户存档。
        provider = SimpleNamespace(_lock=nullcontext(), _check_day=Mock(), status="已定位",
                                   fix=SimpleNamespace(region="fls", x=8, y=14, score=.9),
                                   heading=20., mounted=True, fix_at=100., special_kibo_at=0.)
        with patch("src.kibo.map_service.time.time", return_value=100.):
            state = MapService.state(provider)
        d = MotionDirection()
        d.reset(offset=5.)
        d.observe(0., state, False)
        self.assertEqual(d.correct(state.heading), 25.)

    def test_side_escape_accepts_aligned_arrow_or_camera_without_arrow_change(self):
        for arrow, yaw in ((310., 0.), (0., 300.), (0., 0.)):
            with self.subTest(arrow=arrow):
                w = SimWorld()
                w.mounted = True
                start = w.state()
                back = replace(start, y=10., heading=arrow)
                forward = Mock()
                nav = Navigator(lambda: back, Mock(), forward, self.fail, w.sleep, lambda: w.time,
                                Mock(), reverse=Mock(), flight=FlightHeight())
                nav.remaining_index = 0
                nav.direction.yaw, nav.direction.turned = yaw, True
                self.assertTrue(nav._owner_side_escape(start, Waypoint(0, -100), 1.))
                expected = [False, True, False] if arrow or yaw else [False, False]
                self.assertEqual([c.args[0] for c in forward.call_args_list], expected)

    def test_calibration_reads_only_settled_arrow_on_two_pixel_grid(self):
        w = SimWorld(px_per_deg=10)
        w.yaw = 90
        durations, samples = [], []
        def forward(on):
            if on:
                durations.append(w.time)
            else:
                durations[-1] = w.time - durations[-1]
            w.forward(on)
        def state():
            self.assertFalse(w.holding)
            samples.append(w.time)
            return replace(w.state(), x=round(w.x/.61)*2, y=round(w.y/.61)*2, m_per_px=.305)
        self.assertAlmostEqual(calibrate_turn(state, forward, w.move_mouse_relative, w.sleep), 10.)
        self.assertEqual(len(durations), 6)
        self.assertAlmostEqual(sum(durations), 3.6)
        for i, stamp in enumerate(samples):
            self.assertAlmostEqual(stamp, .9*i)

    def test_calibration_rejects_stationary_arrow(self):
        held = []
        with self.assertRaisesRegex(ValueError, "至少 20"):
            calibrate_turn(lambda: fix(0, 0), held.append, Mock(), lambda dt: None)
        self.assertEqual(held, [True, False]*2)


class TaskDirectionTest(unittest.TestCase):
    def setUp(self):
        self.world = w = SimWorld(obstacle=lambda world: world.heading < 25)
        self.task = t = SimpleNamespace(_route_direction=MotionDirection(), _refresh_paused=90.,
                                       config={SENSITIVITY: 8}, _state=w.state, _holding=False,
                                       log_info=Mock(), sleep=w.sleep)
        def forward(on):
            w.forward(on)
            t._holding = on
        t._hold_forward = forward
        def rotate(dx, **kw):
            w.yaw = (w.yaw + dx / w.px_per_deg) % 360
        t._pixels = Mock(side_effect=rotate)
        self.clock = patch("src.tasks.KiboRouteTask.time.monotonic", side_effect=lambda: 100.+w.time)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def test_city_turns_from_standstill_against_wall_after_pause(self):
        w, t = self.world, self.task
        area = SimpleNamespace(field_obstacle=False, contains=lambda p: p[0] < 6)
        d = t._route_direction
        with patch("src.kibo.no_go.zones", return_value=[area]), \
                patch("src.kibo.no_go.exit_target", return_value=(20, 0)), \
                patch.object(d, "observe", wraps=d.observe) as observe:
            self.assertTrue(KiboRouteTask._leave_city(t, w.state()))
        self.assertEqual(t._pixels.call_args_list[0].args, (240.,))
        self.assertEqual(observe.call_args_list[0].args[0], 10.)
        self.assertGreaterEqual(w.x, 6)
        self.assertLess(w.time, 5.)
        self.assertFalse(w.holding)

    def test_city_missing_arrow_does_not_turn_by_previous_yaw(self):
        w, t = self.world, self.task
        w.missing = 1.
        t._route_direction.yaw = 0.
        area = SimpleNamespace(field_obstacle=False, contains=lambda p: w.time < .5)
        with patch("src.kibo.no_go.zones", return_value=[area]), \
                patch("src.kibo.no_go.exit_target", return_value=(20, 0)):
            self.assertTrue(KiboRouteTask._leave_city(t, w.state()))
        t._pixels.assert_not_called()

    def test_combat_uses_navigation_time_and_arrow_after_pause(self):
        w, t = self.world, self.task
        t._combat_next, t._bosses = 0., {"模拟": [(-20., 0.)]}
        # 每秒的战斗检查改为一次读出战斗和领地提示（_combat_scan）；脱战循环里仍用 _in_combat。
        t._combat_scan = Mock(return_value=(True, None))
        t._in_combat = Mock(side_effect=[False])
        d = t._route_direction
        with patch.object(d, "observe", wraps=d.observe) as observe:
            KiboRouteTask._combat_tick(t, w.state, 8)
        self.assertEqual(observe.call_args.args[0], 10.)
        self.assertEqual(KiboRouteTask._nav_clock(t), 11.)
        t._pixels.assert_called_once_with(720., navigation=True)

    def test_ai_move_resets_but_scroll_keeps_direction(self):
        t = self.task
        t._ai_on = True
        t.ai_serve = Mock(side_effect=["scroll", "move"])
        t._vh_prev, t._vh_dir = (1,), 0.
        d = t._route_direction
        d.reset(offset=5.)
        d.observe(1., fix(0, 0), False)
        KiboRouteTask._serve_ai(t)
        self.assertEqual((d.yaw, t._vh_prev, t._vh_dir), (5., (1,), 0.))
        KiboRouteTask._serve_ai(t)
        self.assertEqual((d.yaw, t._vh_prev, t._vh_dir), (None, None, None))
        self.assertEqual(t._vh_turn, 100.)

    def test_consumed_mount_offset_survives_only_its_teleport(self):
        w = self.world
        nav = Navigator(w.state, self.fail, w.forward, self.fail, w.sleep, lambda: w.time, self.fail)
        route = Route("传送", "模拟", [Waypoint(0, -25)])
        d = nav.direction
        d.reset(offset=-7.)
        d.observe(0., w.state(), False)
        self.assertIsNone(d.offset)
        nav.walk(route, teleported=True, visit=lambda s: True)
        self.assertEqual(d.correct(0.), 353.)
        nav.walk(route, teleported=True, visit=lambda s: True)
        self.assertIsNone(d.yaw)

    def test_confirmed_mount_offset_survives_teleported_walk(self):
        w, t = self.world, self.task
        nav = Navigator(w.state, self.fail, w.forward, self.fail, w.sleep,
                        lambda: w.time, self.fail, tick=.25)
        t._route_direction = nav.direction
        nav.direction.reset(offset=-7.)
        nav.walk(Route("换区", "模拟", [Waypoint(0, -25)]), teleported=True, visit=lambda s: True)
        self.assertEqual(nav.direction.yaw, 353.)
        self.assertEqual(nav.direction.correct(0.), 353.)


class VisualDirectionTest(unittest.TestCase):
    def setUp(self):
        self.task = SimpleNamespace(frame=np.zeros((90, 160, 3), np.uint8), _pressed=set(),
                                    _camera_leveled=True, _holding=True, _forward_since=100.,
                                    _vh_dumps=200, _vh_turn=100.)

    def tick(self, t, x, y=0, arrow=0.):
        with patch("src.tasks.KiboRouteTask.time.monotonic", return_value=100.+t):
            KiboRouteTask._visual_height_tick(self.task, fix(x, y, arrow))

    @patch("src.kibo.visual_height.estimate", return_value=None)
    def test_arrow_stays_fixed_and_turn_occurs_inside_throttle(self, estimate):
        self.tick(0, 0)
        self.tick(.45, 10)
        self.tick(.9, 20)
        estimate.assert_not_called()  # 旧规则箭头差为零，两对都会放行
        self.task._vh_turn = 101.
        self.tick(1.1, 20)
        self.tick(1.6, 20, 12)
        estimate.assert_not_called()
        self.tick(2.1, 20, 24)
        estimate.assert_called_once()

    @patch("src.kibo.visual_height.estimate", return_value=None)
    def test_short_taps_and_catchup_are_not_straight(self, estimate):
        for i in range(6):
            self.task._forward_since = 100.+i
            self.task._holding = True
            self.tick(i, 0, arrow=None)
            self.task._holding = False
            self.tick(i+.5, 4, arrow=None)
        self.task._holding = True
        self.task._forward_since = 106.
        self.tick(6., 0)
        self.tick(6.5, 10, arrow=45)
        self.tick(7., 20, arrow=80)
        self.tick(7.5, 30, arrow=90)
        self.tick(8., 40, arrow=90)
        estimate.assert_not_called()
        self.tick(8.5, 50, arrow=90)
        estimate.assert_called_once()

    @patch("src.kibo.visual_height.estimate", return_value=None)
    def test_cruise_trim_keeps_baseline_and_settled_turn_stays_settled(self, estimate):
        t = self.task
        t.config, t._child, t._require_front, t.sleep = {SENSITIVITY: 10}, Mock(), Mock(), Mock()
        self.tick(0, 0)
        self.tick(.5, 10)
        self.tick(1., 20)
        estimate.assert_called_once()
        with patch("src.tasks.KiboRouteTask.time.monotonic", return_value=101.1):
            KiboRouteTask._pixels(t, 80, navigation=True)
        self.assertIsNotNone(t._vh_prev)
        self.tick(1.5, 30, arrow=8.)
        self.assertEqual(estimate.call_count, 2)
        with patch("src.tasks.KiboRouteTask.time.monotonic", return_value=101.6):
            KiboRouteTask._pixels(t, 450, navigation=True)
        self.assertIsNone(t._vh_prev)
        self.tick(1.7, 31)
        self.tick(2.2, 41)
        self.assertEqual(estimate.call_count, 2)

    @patch("src.kibo.visual_height.estimate", return_value=None)
    def test_known_yaw_settled_first_pair_then_original_arrow_gate(self, estimate):
        self.task._route_direction = SimpleNamespace(yaw=75.)
        self.tick(0, 0, arrow=355.)
        self.tick(.8, 12, arrow=3.)  # 差 15°，机体跨零变化 8°
        estimate.assert_called_once()
        self.tick(1.31, 12, -12, arrow=3.)  # 已确认，只看箭头
        self.assertEqual(estimate.call_count, 2)
        self.tick(1.81, 12, -24, arrow=12.)
        self.assertEqual(estimate.call_count, 2)

    @patch("src.kibo.visual_height.estimate", return_value=None)
    def test_known_yaw_arc_short_tap_and_rotating_arrow(self, estimate):
        self.task._route_direction = SimpleNamespace(yaw=37.)
        self.tick(0., 0)
        self.tick(.28, 0)
        self.tick(.8, 12)  # 机体未转，弦与意图差 53°
        self.task._holding = False
        self.task._route_direction.yaw = 90.
        self.tick(1.3, 24)
        self.task._holding = True
        self.task._forward_since = 101.4
        self.tick(1.5, 24)
        self.tick(2., 36, arrow=30.)
        estimate.assert_not_called()
        self.tick(2.5, 48, arrow=None)
        estimate.assert_not_called()
        self.tick(3., 60, arrow=None)
        estimate.assert_called_once()

    @patch("src.kibo.visual_height.estimate", return_value=None)
    def test_known_yaw_requires_forward_time_even_with_stable_arrows(self, estimate):
        self.task._route_direction = SimpleNamespace(yaw=90.)
        self.tick(0., 0)
        self.tick(.79, 10)
        estimate.assert_not_called()
        self.assertEqual(self.task._vh_why["转向未稳定"], 1)
        self.tick(1.2, 20)
        estimate.assert_called_once()

    @patch("src.kibo.visual_height.estimate", return_value=None)
    def test_known_yaw_missing_either_arrow_requires_two_pairs_settle_and_intent(self, estimate):
        self.task._route_direction = SimpleNamespace(yaw=90.)
        self.tick(0., 0, arrow=None)
        self.tick(1.2, 10)  # 时间够了，前帧缺箭头，单对弦仍不足
        self.tick(1.65, 10, -10, arrow=None)  # 换向，重计稳定期
        self.tick(2.1, 10, -20, arrow=None)
        self.tick(2.6, 10, -30, arrow=None)  # 两段一致，但与意图不符
        self.tick(3.05, 20, -30, arrow=None)
        self.tick(3.5, 30, -30, arrow=None)  # 两段一致，稳定仅 0.9 秒
        estimate.assert_not_called()
        self.tick(4., 40, -30)
        estimate.assert_called_once()

    @patch("src.kibo.visual_height.estimate", return_value=None)
    def test_forward_start_without_turn_uses_original_arrow_pair(self, estimate):
        del self.task._vh_turn
        self.tick(0., 0)
        self.tick(.5, 10)
        estimate.assert_called_once()

    @patch("src.kibo.visual_height.estimate", return_value=None)
    def test_auto_run_without_recent_turn_keeps_height_readings(self, estimate):
        self.task._holding = False
        del self.task._vh_turn
        for i in range(5):
            self.tick(i*.5, i*10)
        self.assertEqual(estimate.call_count, 4)
