import itertools
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from src.kibo.route import DESCENT_LAG, SCAN_REACH_M, FlightHeight, Navigator, Route, Stuck, TouchProbe, Waypoint
from src.kibo.route_sim import SimWorld


class FlightFloorRegressionTests(unittest.TestCase):
    def setUp(self):
        self.world = SimWorld()
        self.world.mounted = True
        self.flight = FlightHeight(target=50, height=50)
        self.route = Route("测试", "模拟", [Waypoint(0, -500)])
        self.climb = Mock(wraps=self.world.sleep)
        self.down = Mock(wraps=self.world.sleep)
        self.events = Mock()
        self.nav = Navigator(self.world.state, Mock(), self.world.forward, self.fail,
                             self.world.sleep, lambda: self.world.time, Mock(), flight=self.flight,
                             climb=self.climb, descend=self.down, reverse=self.world.sleep, route_event=self.events)

    def test_fresh_hit_does_not_apply_repeat_margin(self):
        self.nav._hit_spots[("模拟", 0, 0)] = False
        self.flight.recovery_floor((0, 0))
        self.nav._hold_hit_floor("模拟", (1, 0), 1)
        self.assertEqual((self.flight.hit_floor, self.flight.floor), (0, 70))

    def test_recovery_floor_uses_bias_preserves_higher_floor_and_caps(self):
        self.flight.bias_context = ("模拟", False)
        self.flight.cruise_bias[self.flight.bias_context] = 15
        for height, expected in [(50, 85), (42, 85), (149, 150)]:
            self.flight.height = height
            self.flight.recovery_floor((1, 2))
            self.assertEqual(self.flight.floor, expected)

    def test_intermittent_cloud_bails_and_clears_floors(self):
        ticks = itertools.cycle([2, 0])
        self.flight.floor = self.flight.hit_floor = self.flight.floor_pending = 120
        self.nav.cloud = lambda _: next(ticks)
        with self.assertRaises(Stuck):
            self.nav.walk(self.route, teleported=True, visit=lambda _: self.world.time > 60)
        self.assertGreaterEqual(self.nav.cloud_seconds, 5)
        self.assertEqual((self.flight.floor, self.flight.hit_floor, self.flight.floor_pending), (0, 0, 0))

    def test_takeoff_escape_does_not_record_narrow(self):
        self.flight.awaiting_takeoff = self.flight.takeoff_escape = True
        self.nav.walk(self.route, teleported=True, visit=lambda _: not self.flight.takeoff_escape)
        self.assertNotIn("narrow", [call.args[0] for call in self.events.call_args_list])

    def test_teleported_retry_arms_hit_and_keeps_first_anchor(self):
        self.nav._hit_spots[("模拟", 0, 0)] = False
        self.nav.walk(self.route, teleported=True, visit=lambda _: True)
        self.assertEqual(self.flight.floor, 90)
        self.nav._hold_hit_floor("模拟", (5, 0), 1)
        self.assertEqual(self.flight.floor_xy, (0, 0))

    def test_floor_decays_without_grid(self):
        self.flight.floor = self.flight.height = 100
        self.flight.floor_xy = (400, 0)
        self.nav.walk(self.route, teleported=True, visit=lambda _: self.world.time > 1)
        self.assertEqual(self.flight.floor, 0)

    def test_high_floor_releases_before_target_enters_scan_radius(self):
        self.nav.lookahead = lambda _: Mock(green_profile=lambda *a: (float("inf"), 0, 0),
                                            green_rise=lambda *a: (float("inf"), 0), point=lambda *a: (0, False))
        self.flight.floor = self.flight.height = 145
        book = SimpleNamespace(targets={1: (0, -190)}, scanned=set())
        self.nav.scan_ahead = lambda state, points, lead: TouchProbe.target_ahead(
            state, points, book, lead, SCAN_REACH_M)
        self.nav._height_trusted = lambda: True
        self.nav.walk(self.route, teleported=True, visit=lambda _: self.down.called or self.world.time > 10)
        self.assertTrue(self.down.called)
        self.assertGreater(190 + self.world.y, SCAN_REACH_M)

    def test_warning_books_lag_and_holds_climbs_after_clear(self):
        self.nav.forward_held = lambda: True
        def warning(_):
            if 0 < self.world.time < 1:
                self.flight.floor = 100
                return 1
            return 0

        self.nav.cloud = warning
        self.nav.walk(self.route, teleported=True, visit=lambda _: self.world.time >= 5)
        self.down.assert_called_once_with(.5 + DESCENT_LAG)
        self.assertAlmostEqual(self.flight.height, 50 - .5 * self.flight.down)
        self.climb.assert_not_called()
