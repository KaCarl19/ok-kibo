import math
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.no_go import Zone
from src.kibo.route import FlightHeight, ForwardEfficiency, Navigator, Route, TabooZones, Waypoint, detour_edge
from src.kibo.route_sim import SimWorld


class EfficiencyTests(unittest.TestCase):
    def test_cruise_slide_and_stop(self):
        for east, north, eta, low in ((0, 8, 1., False), (6, 2, .25, True), (0, 0, 0., True)):
            with self.subTest(eta=eta):
                meter = ForwardEfficiency()
                for step in range(9):
                    t = step / 4
                    fix = SimpleNamespace(x=east*t*2, y=-north*t*2, heading=0, m_per_px=.5)
                    self.assertEqual(meter.observe(t, fix, True), low and t >= 2)
                self.assertAlmostEqual(meter.eta, eta)
                self.assertEqual(meter.nominal, 8.)

    def test_speed_adapts_expires_and_breaks_do_not_bridge(self):
        meter = ForwardEfficiency()
        fix = SimpleNamespace(x=0., y=0., heading=90., m_per_px=2.)
        for t in (0, .33, .91, 1.31, 1.85, 2.1):
            fix.x = 6*t
            meter.observe(t, fix, True)
        self.assertAlmostEqual(meter.nominal, 12.)
        self.assertAlmostEqual(meter.eta, 1.)
        for t in (3., 3.5, 4.):
            self.assertEqual(meter.observe(t, fix, True), t == 4.)
        self.assertIsNotNone(meter.low_since)
        self.assertFalse(meter.observe(4.1, fix, False))
        self.assertIsNone(meter.eta)
        self.assertFalse(meter.observe(5., fix, True))
        self.assertFalse(meter.observe(30., fix, True))
        self.assertEqual(meter.nominal, 8.)
        self.assertIsNone(meter.eta)

    def test_only_enabled_detector_triggers_on_diagonal_slide(self):
        for enabled, interruption in ((False, None), (True, None), (True, "转向"), (True, "爬升保护")):
            world = SimWorld()
            world.mounted = True
            logs = []
            def slide(seconds):
                if world.holding:
                    world.x += (6 if world.time >= 3 else 0)*seconds
                    world.y -= (2 if world.time >= 3 else 8)*seconds
                world.time += seconds
            def tick(_):
                if interruption == "爬升保护":
                    nav.climb_grace = world.time + 2
            nav = Navigator(world.state, lambda _: None, world.forward, self.fail, slide,
                            lambda: world.time, logs.append, tick=.25, takeoff=0.,
                            climb=slide, vmg_enabled=enabled, on_tick=tick,
                            straight_controls=lambda: interruption != "转向")
            nav.walk(Route("贴壁", "模拟", [Waypoint(0, -500)]), teleported=True,
                     visit=lambda _: world.time >= 7 or any("沿来路退出" in s for s in logs))
            self.assertEqual(any("前进效率" in s for s in logs), enabled and not interruption)
            self.assertEqual(any("沿来路退出" in s for s in logs), enabled and not interruption)


class TabooTests(unittest.TestCase):
    def test_repeat_radius_cap_and_expiry(self):
        zones = TabooZones()
        for t, radius in enumerate((35, 56, 89.6, 120, 120)):
            self.assertAlmostEqual(zones.mark(t, (t*10, 0), .5), radius)
        self.assertEqual(zones.mark(5, (150, 0), .5), 35)
        self.assertEqual(len(zones.active(60)), 5)
        self.assertFalse(zones.active(65))
        self.assertEqual(zones.mark(65, (0, 0), .5), 35)

    def test_both_legs_avoid_taboo_no_go_and_boundary_before_water(self):
        zones = TabooZones()
        zones.mark(0, (0, 0), .5)
        def choose(allowed=lambda a, b: True, water=lambda x, y: False):
            return zones.choose(1, (0, 0), (-24, 0), (200, 0), .5, 35, allowed, water)
        self.assertEqual(choose(), ((0., -70.), "左"))
        self.assertEqual(choose(water=lambda x, y: y < 0)[1], "右")
        self.assertEqual(choose(water=lambda x, y: True)[1], "左")
        # 禁飞区只挡住左侧回原目标的连线，两个候选点本身均合法。
        area = Zone(dict(polygon=[(96,-40),(104,-40),(104,-30),(96,-30)], margin_m=0), .5)
        self.assertEqual(choose(lambda a, b: not area.crosses(a, b), lambda x,y: y > 0)[1], "右")
        self.assertEqual(choose(lambda a, b: min(a[1], b[1]) >= 0)[1], "右")
        zones.mark(1, (100, 35), .5)
        self.assertEqual(choose()[1], "左")
        self.assertIsNone(choose(lambda a, b: not area.crosses(a, b)))

    def test_detour_edge_checks_boundary_between_endpoints(self):
        def inside(region, x, y, scale):
            return not (4 <= x <= 6 and y < 0)
        with patch("src.kibo.no_go.zones", return_value=[]), patch("src.kibo.boundary.inside", inside):
            allowed = detour_edge("模拟", 1)
            self.assertFalse(allowed((0,-2), (10,-2)))
            self.assertTrue(allowed((0,2), (10,2)))

    def run_route(self, options, *, frozen=False, timeout=False, stop=False):
        """stop：绕行刚开始就认不出位置，接着画面停 100 秒，回来马上又认得出。"""
        world = SimWorld(obstacles=[(0,-35,3,200)], obstacle=lambda _: frozen)
        world.mounted = True
        rows, events, logs, visited = [], [], [], []
        def record(**row):
            rows.append((world.time, row))
            if timeout and row["detour"] == "选点":
                nav.avoidance = False
        def visit(state):
            visited.append((state.x, state.y))
            return timeout and any(row["detour"] == "超时" for _, row in rows)
        beats = []
        def state():
            if stop and len(beats) < 3 and any(row["detour"] == "退出加高" for _, row in rows):
                beats.append(world.time)
                if len(beats) == 3:
                    world.time += 100.
                if len(beats) > 1:
                    return replace(world.state(), fix=False, x=None, y=None, heading=None, region=None)
            return world.state()
        nav = Navigator(state, lambda deg: world.move_mouse_relative(deg*8), world.forward,
                        self.fail, world.sleep, lambda: world.time, logs.append, tick=.25,
                        climb=lambda sec: world.press("space", sec), reverse=lambda sec: world.press("s", sec),
                        route_event=lambda kind, *args: events.append(kind), record_flight=record, **options)
        route = Route("绕行", "模拟", [Waypoint(0,-110)], arrive_m=3.)
        with patch("src.kibo.route.detour_edge", return_value=lambda a,b: True) as edges:
            nav.walk(route, teleported=True, visit=visit)
        self.assertFalse(world.holding)
        self.assertEqual(len(route.waypoints), 1)
        self.assertEqual(edges.called, options.get("taboo_enabled", False))
        return rows, events, logs, visited

    def test_reaches_temporary_point_then_original(self):
        rows, events, _, positions = self.run_route(dict(taboo_enabled=True))
        picked = next(row["detour_xy"] for _, row in rows if row["detour"] == "选点")
        self.assertIn("到达", [r["detour"] for _, r in rows])
        self.assertLessEqual(min(math.dist(p, picked) for p in positions), 15)
        self.assertLessEqual(math.dist(positions[-1], (0,-110)), 3.)
        self.assertEqual(events.count("L1"), 1)

    def test_two_detours_then_original_skip(self):
        rows, events, logs, _ = self.run_route(dict(taboo_enabled=True), frozen=True)
        self.assertEqual([row["detour_m"] for _, row in rows if row["detour"] == "选点"], [35, 56])
        self.assertEqual([kind for kind in events if kind in ("L1","L2")], ["L1","L2"])
        self.assertTrue(any("跳过" in msg for msg in logs))

    def test_timeout_discards_temporary_point(self):
        rows, _, _, _ = self.run_route(dict(taboo_enabled=True), frozen=True, timeout=True)
        start = next(t for t, r in rows if r["detour"] == "退出加高")
        end = next(t for t, r in rows if r["detour"] == "超时")
        self.assertAlmostEqual(end-start, 40., delta=.26)

    def test_a_stopped_picture_does_not_use_up_the_detour(self):
        """绕着的时候画面停了 100 秒：接着绕，不能一回来就算超时、直奔原来那点再顶一次。"""
        rows, _, _, _ = self.run_route(dict(taboo_enabled=True), stop=True)
        self.assertEqual((True, False), tuple(any(r["detour"] == how for _, r in rows) for how in ("到达", "超时")))
        self.assertGreater(rows[-1][0], 100.)

    def test_switches_off_preserve_original_recovery(self):
        baseline = self.run_route({}, frozen=True)
        self.assertEqual(self.run_route(dict(vmg_enabled=False, taboo_enabled=False), frozen=True), baseline)
        rows, events, logs, _ = baseline
        self.assertEqual(rows, [])
        self.assertIn("L2", events)
        self.assertTrue(any("跳过" in msg for msg in logs))

    def test_extra_height_requires_visible_ascent_and_stops_at_ceiling(self):
        import src.kibo.route as route_mod
        from unittest.mock import patch
        patcher = patch.object(route_mod, "FORWARD_CLIMB_GAIN", 1.)  # 本用例的物理模型按原地速率
        patcher.start()
        self.addCleanup(patcher.stop)
        texture = np.random.default_rng(57).integers(0, 255, (135, 240), dtype=np.uint8)
        for ceiling, expected in ((0., 0), (17., 5), (100., 15)):
            physical_height = [0.]
            calls = []
            def climb(seconds):
                calls.append(seconds)
                physical_height[0] = min(ceiling, physical_height[0] + seconds*8)
                return seconds
            flight = FlightHeight()
            nav = Navigator(lambda: SimpleNamespace(located=True, mounted=True, region="模拟"),
                            self.fail, self.fail, self.fail, self.fail, lambda: 0., self.fail,
                            climb=climb, flight=flight, record_flight=Mock())
            nav.frame = lambda: np.roll(texture, round(physical_height[0]), axis=0)
            nav.remaining_index, nav.last_route_position = 0, ("模拟", 0, 0)
            nav._recovery_climb("模拟")
            self.assertEqual(flight.height, 12+expected)
            self.assertEqual(nav.record_flight.call_args.kwargs["extra_climb_m"], expected)
            if not ceiling:
                self.assertEqual(calls, [1.5])
