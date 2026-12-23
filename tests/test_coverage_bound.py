import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.coverage import Coverage, HeightBound, target_bound
from src.kibo.route import FlightHeight, Waypoint
from src.kibo.terrain import Terrain
from src.tasks.KiboRouteTask import KiboRouteTask


def terrain(levels):
    a = np.asarray([levels], dtype=np.uint8)
    return Terrain(a, np.zeros_like(a))


def book(xs):
    return Coverage(SimpleNamespace(id=x, x=x, y=0) for x in xs)


class CoverageBoundTests(unittest.TestCase):
    def test_motion_and_integral(self):
        for zone, increase in [(1, 3.2), (-1, 15.3), (0, 15.3)]:
            bound = HeightBound()
            bound.land(10, "fls", (0, 0), zone)
            bound.integrate(5, 8, 10, forward=True)
            bound.integrate(-4, 8, 10, forward=True)
            self.assertEqual(bound.height, 40)
            bound.integrate(-1, 8, 10)
            self.assertAlmostEqual(bound.advance(12, "fls", (50, 0), 2, zone), 30+increase)
            self.assertAlmostEqual(bound.advance(14, "fls", (0, 0), 2, zone), 30+2*increase)

    def test_loss_region_zone_water_no_recovery_without_contact(self):
        for region, xy, zone in [("fls", None, 1), ("xysg", (0, 0), 1), ("fls", (0, 0), -1)]:
            b = HeightBound()
            b.land(0, "fls", (0, 0), 1)
            self.assertIsNone(b.advance(1, region, xy, 1, zone))
            b.integrate(2, 8, 8)
            self.assertIsNone(b.advance(2, "fls", (0, 0), 1, 1))
        b.land(3, "fls", (0, 0), 1)
        self.assertEqual(b.height, 0)
        b.invalidate()
        self.assertIsNone(b.height)

    def test_target_terrain(self):
        grid = terrain([3, 2, 255, 5])
        self.assertEqual(target_bound(10, "fls", (0, 0), (12, 0), grid, None), 50)
        self.assertIsNone(target_bound(10, "fls", (8, 0), (0, 0), grid, None))
        self.assertIsNone(target_bound(10, "fls", (0, 0), (8, 0), grid, None))
        zones = np.array([[1, 0, -1, 1]])
        self.assertIsNone(target_bound(10, "xysg", (0, 0), (12, 0), None, zones))
        self.assertEqual(target_bound(10, "xysg", (0, 0), (7, 0), None, zones), 10)
        self.assertIsNone(target_bound(0, "xysg", (0, 0), (0, 0), None, None))

    def test_water_timeout_only_resets_control_height(self):
        f = FlightHeight(height=20)
        f.bound.land(1, "xysg", (0, 0), 1)
        f.bound.integrate(5, 8, 8)
        nav = SimpleNamespace(flight=f, takeoff_pending=False)
        s = SimpleNamespace(x=0, y=0, m_per_px=1)
        route = SimpleNamespace(region="xysg", waypoints=[Waypoint(10, 0)])
        probe = Mock(attempts=0)
        task = Mock(_transfer_pending=False)
        task._loading_screen.return_value = task._in_combat.return_value = False
        with patch("src.tasks.KiboRouteTask.probe_avoided", return_value=False), patch(
                "src.kibo.no_go.zones", return_value=[]), patch(
                "src.tasks.KiboRouteTask.approved_terrain", return_value=None), patch.object(
                KiboRouteTask, "_descend_probe", return_value=("下探到水面", 22., s)):
            self.assertTrue(KiboRouteTask._touch_probe(task, probe, nav, s, route, 0, book([2])))
        self.assertEqual(f.height, 0.)
        self.assertIsNone(f.bound.height)
        self.assertTrue(nav.takeoff_pending)

    def test_boundary_dwell_and_estimated(self):
        ledger = book([91, 92])
        grid = terrain([1]*24)
        def tick(t, xy=(0, 0), height=0):
            ledger.observe_bound(t, xy, 1, height, 0, "fls", grid, None)
        tick(0)
        tick(.6, height=None)
        tick(1)
        tick(2.4)
        self.assertFalse(ledger.scanned)
        tick(2.5)
        self.assertEqual(ledger.scanned, {91})
        self.assertEqual(ledger.rows()[1]["status"], "ESTIMATED")

    def test_landing_uses_fresh_fixes_and_layer_difference(self):
        sample = SimpleNamespace(x=0, y=0, region="fls", located=True, m_per_px=1, mounted=True)
        grid = terrain([1]*22 + [3])
        for lose in (True, False):
            clock = [0.]
            ledger, flight = book([84, 88]), FlightHeight()
            task = Mock(_holding=False, _recorder=None)
            task.sleep.side_effect = lambda dt: clock.__setitem__(0, clock[0]+dt)
            task._landed.side_effect = lambda: not (lose and clock[0] == 1.)
            with patch("src.tasks.KiboRouteTask.time.monotonic", side_effect=lambda: clock[0]), patch(
                    "src.tasks.KiboRouteTask.approved_terrain", return_value=grid), patch(
                    "src.tasks.KiboRouteTask.flight_zones", return_value=None):
                KiboRouteTask._observe_landing(task, ledger, flight, "fls", lambda: sample)
            self.assertEqual(ledger.scanned, set() if lose else {84})
            self.assertEqual(flight.bound.height, None if lose else 0.)
