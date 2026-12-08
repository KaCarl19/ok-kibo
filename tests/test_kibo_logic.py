import tempfile
import unittest
from pathlib import Path

from src.kibo.apmap_client import parse_state
from src.kibo.camera import turn_steps
from src.kibo.records import RecordBook
from src.kibo.route import Route, Waypoint, angle_diff, bearing, steer


class RouteMathTest(unittest.TestCase):
    def test_bearing(self):
        self.assertAlmostEqual(bearing(0, 0, 0, -10), 0)  # 上
        self.assertAlmostEqual(bearing(0, 0, 10, 0), 90)  # 右
        self.assertAlmostEqual(bearing(0, 0, 0, 10), 180)
        self.assertAlmostEqual(bearing(0, 0, -10, 0), 270)

    def test_angle_diff(self):
        self.assertAlmostEqual(angle_diff(10, 350), 20)
        self.assertAlmostEqual(angle_diff(350, 10), -20)
        self.assertAlmostEqual(angle_diff(180, 0), 180)

    def test_steer(self):
        wp = Waypoint(100, 0)
        s = steer(0, 0, 0, wp, m_per_px=1, arrive_m=5)
        self.assertAlmostEqual(s.turn_deg, 90)
        self.assertFalse(s.forward)
        s = steer(0, 0, 85, wp, 1, 5)
        self.assertTrue(s.forward)
        self.assertTrue(steer(98, 0, 0, wp, 1, 5).arrived)

    def test_route_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "r.json"
            Route("测试", "region_a", [Waypoint(1, 2), Waypoint(3, 4, mount=True)]).save(path)
            route = Route.load(path)
            self.assertEqual(route.name, "测试")
            self.assertTrue(route.waypoints[1].mount)


class StateTest(unittest.TestCase):
    def test_parse(self):
        s = parse_state({"region": "r", "x": 1, "y": 2.5, "heading": 30, "fix": True,
                         "m_per_px": 0.5, "notice": "附近发现特殊奇波"})
        self.assertTrue(s.located)
        self.assertTrue(s.special_kibo)
        self.assertFalse(parse_state({"fix": False}).located)


class RecordTest(unittest.TestCase):
    def test_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            book = RecordBook(Path(d) / "k.jsonl")
            self.assertIsNotNone(book.add("r", 100, 100, "route", "test", now=1000))
            self.assertIsNone(book.add("r", 110, 105, "route", "test", now=1010))
            self.assertIsNotNone(book.add("r", 500, 500, "route", "test", now=1020))
            self.assertIsNotNone(book.add("r", 100, 100, "route", "test", now=1100))
            self.assertEqual(len(book.all()), 3)


class CameraTest(unittest.TestCase):
    def test_turn_steps(self):
        self.assertEqual(sum(turn_steps(90, 8)), 720)
        self.assertTrue(all(abs(s) <= 120 for s in turn_steps(-90, 8)))
        self.assertEqual(turn_steps(0, 8), [])


if __name__ == "__main__":
    unittest.main()
