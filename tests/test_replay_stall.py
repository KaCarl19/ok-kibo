"""回放阻塞识别。只用合成帧与虚拟时钟。"""
import itertools
import unittest
from dataclasses import replace
from unittest.mock import Mock

import numpy as np

from src.kibo.route import FlightHeight, HeadingStall, Navigator, ReplayStall, Route, Stuck, Waypoint
from src.kibo.route_sim import SimWorld


class ReplayStallTests(unittest.TestCase):
    def test_high_double_skip_does_not_add_thirty_metres(self):
        world = self.setup_replay(1, 0)
        nav = self.nav
        nav._climb = Mock()
        def skip(*args):
            nav.flight.replay_samples = ((-1., 66.), (-.5, 63.), (0., 61.))
            return "skip"
        nav._point = skip
        with self.assertRaises(Stuck):
            nav.walk(self.route)
        nav._climb.assert_not_called()
        self.assertFalse(world.holding)

    def test_exhausted_current_point_goes_to_bounded_checkpoint(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        from src.kibo.route import OWNER_SIDE_ESCAPES
        world = self.setup_replay(1, 0)
        nav = self.nav
        nav._climb = Mock()
        task = Mock(_flight=None)
        task._transfer.return_value = True
        task._state = world.state
        self.route.waypoints = [Waypoint(0, -i*30) for i in range(5)]
        # 第 3 点在断点恢复后仍失败，须跳过它并保留后两个点。
        results = iter([False, "skip", "skip", "stuck", False, False])
        def step(*args, **kwargs):
            nav.owner_side_escapes = (nav.remaining_index, OWNER_SIDE_ESCAPES)
            return next(results)
        nav._point = Mock(side_effect=step)
        progress = Mock()
        KiboRouteTask._walk(task, nav, self.route, 1, Mock(), progress, False, segment="模拟", start_index=10)
        nav._climb.assert_not_called()
        self.assertEqual([c.args[1] for c in progress.call_args_list], [10, 11, 12, 12, 13, 14])
        self.assertEqual(task._transfer.call_count, 2)
        task._record_gap.assert_any_call(12, "断点重试后仍被困")
        self.assertFalse(world.holding)

    def test_other_skip_paths_keep_climb_retry(self):
        from src.kibo.route import OWNER_SIDE_ESCAPES
        for replay, laps, point, attempts in ((True, 1, 0, OWNER_SIDE_ESCAPES),
                                               (True, 1, 1, OWNER_SIDE_ESCAPES-1),
                                               (True, 2, 1, OWNER_SIDE_ESCAPES),
                                               (False, 1, 1, OWNER_SIDE_ESCAPES)):
            with self.subTest(replay=replay, laps=laps, point=point, attempts=attempts):
                world = self.setup_replay(1, 0)
                nav = self.nav
                nav._climb = Mock()
                if not replay:
                    self.route.actions = []
                outcomes = iter(["skip", "skip", True])
                def step(*args, **kwargs):
                    nav.owner_side_escapes = (point, attempts)
                    return next(outcomes)
                nav._point = Mock(side_effect=step)
                nav.walk(self.route, laps=laps)
                nav._climb.assert_called_once()
                self.assertFalse(world.holding)

    def test_single_skip_and_stuck_take_different_paths(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        for outcome, expected in (("skip", [15, 16, 17]), ("stuck", [15, 16, 16, 17])):
            with self.subTest(outcome=outcome):
                world = self.setup_replay(1, 0)
                task = Mock(_flight=None, _state=world.state)
                task._transfer.return_value = True
                self.route.waypoints = [Waypoint(0, -i*30) for i in range(3)]
                self.nav._point = Mock(side_effect=[False, outcome, False, False])
                self.nav.on_skip = Mock()
                progress = Mock()
                KiboRouteTask._walk(task, self.nav, self.route, 1, Mock(), progress, False,
                                    segment="模拟", start_index=15)
                self.assertEqual([c.args[1] for c in progress.call_args_list], expected)
                self.assertEqual(self.nav.on_skip.call_count, int(outcome == "skip"))
                self.assertEqual(task._transfer.call_count, int(outcome == "stuck"))
                self.assertFalse(world.holding)

    def test_two_obstructions_keep_the_recorded_tail(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        world = self.setup_replay(1, 0)
        nav = self.nav
        task = Mock(_flight=None)
        task._transfer.return_value = True
        task._state = world.state
        route = self.route
        route.waypoints = [Waypoint(0, -i*30) for i in range(5)]
        nav.on_skip = Mock()
        nav._climb = Mock()
        offsets = []
        results = iter([False, "skip", "skip", "stuck", False, False, False])
        def walk_point(*args, **kwargs):
            offsets.append(nav.owner_segment_offset)
            return next(results)
        nav._point = Mock(side_effect=walk_point)
        progress = Mock()
        KiboRouteTask._walk(task, nav, route, 1, Mock(), progress, False, segment="模拟", start_index=10)
        task._transfer.assert_called_once()
        self.assertEqual(set(offsets), {10, 12})
        self.assertEqual(nav.owner_segment_offset, 0)
        nav._climb.assert_called_once()
        remainder = task._transfer.call_args.args[0]
        self.assertEqual(remainder.waypoints, route.waypoints[2:])
        self.assertEqual(remainder.actions, route.actions)
        self.assertEqual([c.args[1] for c in progress.call_args_list], [10, 11, 12, 12, 13, 14])
        nav.on_skip.assert_called_once()
        self.assertFalse(world.holding)

    def test_intermittent_heading_requires_stationary_and_contradictory_readings(self):
        for mode in ("stuck", "moving", "paused", "north", "all_missing", "turn", "gap"):
            with self.subTest(mode=mode):
                detector = HeadingStall()
                hits = []
                for i in range(12):
                    direction = [None, 353, None, 180][i % 4]
                    if mode == "north" and direction == 180:
                        direction = 5
                    if mode == "turn":
                        direction = i * 23
                    if mode == "all_missing":
                        direction = None
                    t = i*.5 + (2 if mode == "gap" and i >= 6 else 0)
                    if detector.observe(t, i if mode == "moving" else 0, 0, 1,
                                        mode != "paused" or i != 6, direction):
                        hits.append(t)
                self.assertEqual(hits, [5., 5.5] if mode == "stuck" else [])

    def test_heading_restart_without_collision(self):
        world = self.setup_replay(1, 0)
        world.obstacle = lambda w: not self.restart.called
        samples = itertools.cycle([None, 10, None, 173])
        self.nav.state = lambda: (world.state() if self.restart.called else
                                  replace(world.state(), heading=next(samples)))
        self.nav.walk(self.route)
        self.restart.assert_called_once()
        self.assertTrue(any("朝向反复缺失" in m for m in self.messages))
        self.assertEqual(self.lifts, [])
        self.nav.reverse.assert_not_called()
        self.assertLess(world.y, -250)

    def test_drift_pause_gap(self):
        contact = ReplayStall()
        for t in range(10):
            self.assertLessEqual(contact.observe(t, .5*t, 0, 1, True), 1)
        self.assertEqual(contact.observe(10, 4.5, 0, 1, False), 0)
        self.assertEqual(contact.observe(11, 4.5, 0, 1, True), 0)
        self.assertEqual(contact.observe(12, 4.5, 0, 1, True), 1)
        self.assertEqual(contact.observe(14, 4.5, 0, 1, True), 0)

    def setup_replay(self, amplitude, seconds=10):
        world = SimWorld(obstacle=lambda w: w.time < seconds and not w.backwards)
        world.mounted = True
        self.messages = []
        self.restart = Mock()
        self.lifts = []
        self.nav = nav = Navigator(world.state, Mock(), world.forward, world.recover, world.sleep,
                                   lambda: world.time, self.messages.append, tick=.25, on_frozen=self.restart)
        nav.reverse = Mock(side_effect=lambda sec: world.press("s", sec))
        nav.forward_held = lambda: world.holding
        nav.flight = FlightHeight()
        ticks = itertools.count()
        nav.frame = lambda: np.full((180, 320), 50+(amplitude if world.time < seconds else 1)*(next(ticks) % 2), dtype=np.uint8)
        nav.climb = lambda sec: (self.lifts.append(world.time) if world.time > 0 else None, world.sleep(sec))[-1]
        nav.descend = world.sleep
        self.route = Route("回放", "模拟", [Waypoint(0, 0), Waypoint(0, -300)],
                           actions=[dict(x=1000, y=1000, key="up", dur=1)])
        return world

    def test_no_restart_from_unsampled_takeoff_time(self):
        for blocked_until in (8.8, 11., 16.):
            with self.subTest(blocked_until=blocked_until):
                world = self.setup_replay(180, blocked_until)
                self.route.waypoints[0] = Waypoint(0, -25)
                nav = self.nav
                nav.flight.arrival_hover = 1.5
                nav._owner_takeoff_goal = lambda: 10.5 * nav.flight.up
                ends, restarts = [], []
                nav.route_event = lambda kind, *args: ends.append(world.time) if kind == "takeoff_end" else None
                self.restart.side_effect = lambda: restarts.append(world.time)
                nav.walk(self.route)
                self.assertAlmostEqual(ends[0], 7.5)
                if blocked_until < 12:
                    self.assertEqual(restarts, [])
                else:
                    self.assertEqual(len(restarts), 1)
                    self.assertTrue(5 <= restarts[0] - ends[0] < 6)
                self.assertFalse(world.holding)

    def test_frozen_capture_and_animated_map_are_distinct(self):
        for delta in (0, 180):
            with self.subTest(delta=delta):
                self.setup_replay(delta)
                self.nav.walk(self.route)
                self.restart.assert_called_once()
                if delta == 0:
                    self.assertEqual(self.lifts, [])
                    self.nav.reverse.assert_not_called()
                    continue
                self.assertEqual(len(self.lifts), 1)
                self.assertGreaterEqual(self.lifts[0], 6)
                self.assertLess(self.lifts[0], 10)
                self.nav.reverse.assert_not_called()

    def test_only_a_live_stationary_map_can_cut_a_turnback(self):
        for delta in (0, 1, 180):
            with self.subTest(delta=delta):
                world = self.setup_replay(delta)
                self.nav.turn = lambda degrees: world.move_mouse_relative(degrees * world.px_per_deg)
                self.route.waypoints[1:] = [Waypoint(0, -55), Waypoint(0, 0)]
                self.nav.walk(self.route)
                self.assertEqual(any("提前转向" in m for m in self.messages), delta == 1)

    def test_one_lift_then_horizontal_escape(self):
        self.setup_replay(1, 17)
        self.nav.walk(self.route)
        self.assertEqual(len(self.lifts), 1)
        self.assertGreaterEqual(self.lifts[0], 6)
        self.nav.reverse.assert_called_once()
        self.assertTrue(any("开始水平侧绕" in m for m in self.messages))
        self.restart.assert_not_called()

    def test_exhausted_sides_return_to_checkpoint_without_long_idle(self):
        world = self.setup_replay(1, 100)
        world.obstacle = lambda w: True
        ends = []
        self.nav.reverse.side_effect = lambda sec: (world.press("s", sec), ends.append(world.time))
        with self.assertRaises(Stuck):
            self.nav.walk(self.route)
        self.assertEqual(len(self.lifts), 1)
        self.assertEqual(len(ends), 2)
        self.assertLess(world.time - ends[-1], 10)
        self.assertTrue(any("交给断点恢复" in m for m in self.messages))
        self.assertFalse(world.holding)

    def test_no_side_turn_on_unconfirmed_reverse(self):
        for mode in ("stale", "unmounted", "jump", "missing"):
            with self.subTest(mode=mode):
                world = self.setup_replay(1)
                nav = self.nav
                start = world.state()
                changed = {"stale": {}, "unmounted": dict(mounted=False, y=10),
                           "jump": dict(y=60), "missing": dict(heading=None, y=10)}
                nav.state = Mock(side_effect=[replace(start, y=10)] + [replace(start, **changed[mode])]*4)
                nav.turn = Mock()
                self.assertTrue(nav._owner_side_escape(start, Waypoint(0, -10), 1))
                nav.turn.assert_not_called()
                self.restart.assert_not_called()
                self.assertEqual(nav.last_restart, -float("inf"))
                self.assertTrue(nav._restart_locator(world.time))  # 不占用真正失锁的冷却
                self.restart.assert_called_once()
                self.assertFalse(world.holding)
                self.assertEqual(self.lifts, [])

    def test_same_obstacle_switches_map_motion_after_lift(self):
        for initial, after in ((1, 180), (180, 1)):
            with self.subTest(initial=initial):
                world = self.setup_replay(initial, 100)
                world.obstacle = lambda w: True
                ticks = itertools.count()
                self.nav.frame = lambda: np.full((180, 320), 50+(after if self.lifts else initial)
                                                * (next(ticks) % 2), dtype=np.uint8)
                with self.assertRaises(Stuck):
                    self.nav.walk(self.route)
                self.assertEqual(len(self.lifts), 1)
                self.assertEqual(self.nav.reverse.call_count, 2)
                self.assertFalse(any("开始水平侧绕" in m for m in self.messages))
                self.assertFalse(world.holding)

    def test_no_reverse_at_edge_or_when_unavailable(self):
        for mode in ("edge", "no_reverse"):
            with self.subTest(mode=mode):
                world = self.setup_replay(1, 100)
                if mode == "edge":
                    self.nav._back_clearance = Mock(return_value=False)
                else:
                    self.nav.reverse = None
                with self.assertRaises(Stuck):
                    self.nav.walk(self.route)
                self.assertEqual(len(self.lifts), 1)
                if mode == "edge":
                    self.nav.reverse.assert_not_called()
                self.assertFalse(world.holding)

    def test_reverse_requires_valid_mount_and_heading(self):
        world = self.setup_replay(1)
        for invalid in (dict(mounted=False), dict(mounted=None), dict(heading=float("nan"))):
            state = replace(world.state(), **invalid)
            self.assertFalse(self.nav._owner_side_escape(state, Waypoint(0, -10), 1))
        self.nav.reverse.assert_not_called()

    def test_loss_immediately_after_lift_does_not_restart_blind_climbs(self):
        world = self.setup_replay(1, 12)
        nav = self.nav
        holds = []
        def sample():
            station = world.state()
            if self.lifts and world.time < self.lifts[0] + 25:
                holds.append(world.holding)
                return replace(station, fix=False)
            return station
        nav.state = sample
        nav.camera_flat = Mock(return_value=True)
        nav.walk(self.route)
        self.assertTrue(nav.camera_flat.called)
        self.assertGreater(len(holds), 5)
        self.assertFalse(any(holds[1:]))
        self.assertEqual(len(self.lifts), 1)
        nav.reverse.assert_not_called()
        self.assertFalse(world.holding)
