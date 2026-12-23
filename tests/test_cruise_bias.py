import unittest
from unittest.mock import Mock, patch

from src.kibo.apmap_client import MapState
from src.kibo.route import DESCENT_LAG, FlightHeight, Navigator, Route, Waypoint
from tools.eval_cruise_bias import replay


class CruiseBiasTests(unittest.TestCase):
    def test_clamped_ema_uses_raw_integral_and_isolates_surface_and_map(self):
        flight = FlightHeight(height=50)
        key = flight.bias_context = ("fls", True)
        flight.learn_cruise_bias(key, 50., 100.)
        self.assertEqual(flight.cruise_height, 60.)
        flight.learn_cruise_bias(key, 50., 100.)
        self.assertEqual(flight.cruise_height, 68.)
        for raw, truth, expected in [(50., 500., 80.), (500., 0., 20.)]:
            flight.learn_cruise_bias(key, raw, truth)
            self.assertEqual(flight.cruise_height, expected)
        flight.learn_cruise_bias(key, 50., float("nan"))
        self.assertEqual(flight.cruise_height, 20.)
        for other in (("fls", False), ("xysg", True), None):
            flight.bias_context = other
            self.assertEqual(flight.cruise_height, 50.)

    def test_zero_anchor_and_target_at_both_limits(self):
        flight = FlightHeight()
        key = flight.bias_context = ("xysg", True)
        for bias in (-30., 30.):
            flight.cruise_bias[key] = bias
            for target in (0., 10., 40., 50., 55., 80.):
                flight.height = flight.raw_goal(target)
                self.assertAlmostEqual(flight.cruise_height, target)
            flight.height = 0.
            self.assertEqual(flight.cruise_height, 0.)
            flight.height = 50.
            pulse = flight.correction()
            self.assertLess(pulse * bias, 0.)

    def test_replay_predicts_before_contact_and_ignores_water_timeouts(self):
        rows = []
        for result in ("下探已触地", "下探到水面", "下探已触地"):
            t = len(rows)
            rows.extend([dict(t=t, region="fls", terrain_level=0, height=50.),
                         dict(t=t+1, event="开始按需点地下探（水面）"),
                         dict(t=t+2, probe_result=result, held_seconds=13.8)])
            if result == "下探已触地":
                rows.append(dict(t=t+3, event="触地实测约 100 米（估算 50 米）"))
        pairs = list(replay(rows, "合成"))
        self.assertEqual([p.predicted for p in pairs], [50., 60.])

    def test_lagged_descent_records_only_time_after_lag(self):
        flight = FlightHeight(height=50.)
        record = Mock()
        descend = Mock(side_effect=[.4, DESCENT_LAG + 1.])
        nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), Mock(), Mock(),
                        flight=flight, descend=descend, record_flight=record)
        nav._descend(1., lagged=True)
        self.assertEqual(flight.height, 50.)
        record.assert_called_with(cruise_descent_held=.4, cruise_descent_booked=0.)
        nav._descend(1., lagged=True)
        self.assertAlmostEqual(flight.height, 42.)
        self.assertAlmostEqual(record.call_args.kwargs["cruise_descent_booked"], 1.)

    def test_suspicious_cliff_timing_uses_only_recent_same_flight_readings(self):
        flight = FlightHeight(ground_time=1.)
        for t in range(8):
            flight.note_visual_height(10. + t, 45.)
        visual = flight.recent_median(30., 8, 30)
        self.assertTrue(flight.suspect_touch(156., visual))
        self.assertFalse(flight.suspect_touch(80., visual))
        self.assertFalse(flight.suspect_touch(88., 183.))
        self.assertIsNone(flight.recent_median(55., 8, 30))
        flight.ground_time = 25.
        self.assertIsNone(flight.recent_median(30., 8, 30))

    def test_terrain_repayment_requires_visual_clearance_and_unspent_climb(self):
        flight = FlightHeight(target=50., terrain_credit=20.)
        for t in range(5):
            flight.note_visual_height(t, 140.)
        self.assertEqual(flight.give_back(5.), 8.)
        flight.terrain_credit = 3.
        self.assertEqual(flight.give_back(5.), 3.)
        flight.canopy = 1.
        self.assertEqual(flight.give_back(5.), 0.)
        flight.canopy = 0.
        self.assertEqual(flight.give_back(20.), 0.)

    def test_static_takeoff_image_never_books_height_or_repeats_blindly(self):
        import src.kibo.route as route_mod
        patcher = patch.object(route_mod, "TAKEOFF_VERIFY", True)  # 1.0 默认关，单测仍覆盖开启时的行为
        patcher.start(); self.addCleanup(patcher.stop)
        import numpy as np
        from src.kibo.route import Stuck
        flight = FlightHeight(target=50.)
        state = MapState("fls", 0, 0, 0, 1, True, 1, None, 0., True)
        climb = Mock(return_value=2.)
        nav = Navigator(lambda: state, Mock(), Mock(), self.fail, Mock(), lambda: 0., Mock(),
                        flight=flight, climb=climb)
        nav.frame = lambda: np.zeros((135, 240), dtype=np.uint8)
        with self.assertRaises(Stuck):
            nav.walk(Route("合成", "fls", [Waypoint(0, 0)]))
        self.assertEqual(climb.call_count, 3)  # Claude：连续 3 次未确认才转入脱困
        self.assertEqual(flight.height, 0.)

    def test_takeoff_at_known_surface_stops_at_corrected_target(self):
        flight = FlightHeight(target=50.)
        flight.bias_context = ("xysg", True)
        flight.cruise_bias[flight.bias_context] = 20.
        now = 0.

        def sleep(seconds):
            nonlocal now
            now += seconds
            self.assertLess(now, 10.)

        def state():
            return MapState("xysg", 0, 0, 0, 1, True, 1, None, now, True)

        nav = Navigator(state, Mock(), Mock(), self.fail, sleep, lambda: now, Mock(),
                        flight=flight, climb=sleep)
        nav.walk(Route("合成", "xysg", [Waypoint(0, 0)]))
        self.assertFalse(nav.takeoff_pending)
        self.assertAlmostEqual(flight.cruise_height, 50.)
        self.assertAlmostEqual(flight.height, 50. / 1.5)
