import unittest
from types import SimpleNamespace

import numpy as np
from src.kibo.route import FlightHeight, TouchProbe, Waypoint, mountain_ahead


class TerrainFlightTests(unittest.TestCase):
    def test_descent_is_latched_until_new_calibration(self):
        f = FlightHeight(ground_time=0)
        f.note_zone("fls", -1)
        for z in (1, 1, 0, 1, 1):
            self.assertFalse(f.note_zone("fls", z))
        self.assertTrue(f.note_zone("fls", 1))
        self.assertFalse(f.note_zone("fls", 1))
        self.assertIsNone(f.observed_height(5, True, 255))
        self.assertTrue(TouchProbe().ready(5, f))
        f.ground_time = 6
        f.note_zone("fls", 1)
        self.assertEqual(f.observed_height(6, True, 255), 0)

    def test_plain_limits_and_component(self):
        f = FlightHeight(ground_time=0)
        f.note_zone("xysg", 1)
        f.note_position((0, 0), 1)
        f.note_position((600, 0), 1)
        self.assertEqual(f.observed_height(60, True, 255), 0)
        self.assertIsNone(f.observed_height(60.1, True, 255))
        for zone in (2, 0, -1, 1):
            f.note_zone("xysg", zone)
            self.assertIsNone(f.observed_height(50, True, 255))

    def test_bent_route_climb_and_cap(self):
        labels = np.ones((64, 64), dtype=int)
        labels[20, 10] = -1
        sample = SimpleNamespace(x=0, y=0, m_per_px=1)
        points = [Waypoint(40, 0), Waypoint(40, 200)]
        self.assertTrue(mountain_ahead(labels, sample, points))
        labels[20, 10], labels[40, 10] = 1, -1
        self.assertFalse(mountain_ahead(labels, sample, points))
        f = FlightHeight(height=54, adjusting=1)
        f.note_zone("fls", 1, True)
        self.assertEqual(f.correction(), 2.)  # 提前爬升 +30 米不受 55 米上限
        f.note_zone("fls", 0)
        self.assertLess(f.correction(), 0)
