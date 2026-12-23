import unittest
from src.kibo.route import FlightHeight, VISUAL_SCALE


class RouteV6Tests(unittest.TestCase):
    def test_visual_gate_boundaries(self):
        f = FlightHeight(last_bad_fix=1)
        for t, confidence, row in [(2.5, .8, .4), (3, .49, .4), (3, .5, .521), (3, .5, None)]:
            self.assertTrue(f.record_visual(t, 80, confidence, row))
        self.assertEqual(f.visual_samples, ())
        self.assertIsNone(f.record_visual(3, 80, .5, .52))
        self.assertEqual(f.visual_samples, ((3, 80*VISUAL_SCALE),))

    def test_veto_quorum_window(self):
        f = FlightHeight(height=40, ground_time=0, ground_level=2)
        for t in (0, 1, 2):
            f.record_visual(t, 160, 1, .4)
        self.assertEqual(f.observed_height(3, True, 4), 40)
        f.record_visual(3, 160, 1, .4)
        self.assertIsNone(f.observed_height(6, True, 4))
        self.assertEqual(f.observed_height(6.01, True, 4), 40)

    def test_levels_and_speed_latch(self):
        f = FlightHeight(height=40, ground_time=0, ground_level=3)
        for level in (1, 255):
            self.assertIsNone(f.observed_height(1, True, level))
        for level in (2, 5):
            self.assertEqual(f.observed_height(120, True, level), 40)
        for t in (0, 1):
            f.track_speed(t, (0, 0), 1, 10, False)
        self.assertTrue(f.ground_continuous)
        for t in (2, 3):
            f.track_speed(t, (t, 0), 1, 10, True)
        self.assertIsNone(f.observed_height(4, True, 5))
        f.record_ground_level(True, 5)
        self.assertTrue(f.ground_continuous)

    def test_visual_upper(self):
        f = FlightHeight(height=40, ground_time=0)
        for values, expected in [([20, 40, 50], 40), ([20, 40, 51], None), ([20, 40], None)]:
            f.visual_samples = tuple((30+i,v) for i,v in enumerate(values))
            self.assertEqual(f.observed_height(33, True, 255), expected)
