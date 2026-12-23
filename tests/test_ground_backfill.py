import unittest

from src.kibo.route import FlightHeight
from src.tasks.KiboRouteTask import backfill_ground_level


def flight():
    f = FlightHeight.__new__(FlightHeight)
    f.__dict__.update(height=8., ground_time=100., ground_level=None, ground_continuous=False,
                      level=None, terrain_xy=None, motion_samples=(), visual_samples=())
    return f


class GroundBackfillTest(unittest.TestCase):
    def test_backfills_after_landing_with_lost_fix(self):
        f = flight()
        self.assertTrue(backfill_ground_level(f, 113., True, 0))
        self.assertEqual(f.ground_level, 0)
        self.assertTrue(f.ground_continuous)

    def test_rejects(self):
        for kwargs in ({"valid": False}, {"level": 255}, {"now": 121.}, {"height": 31.}, {"ground_time": None}):
            with self.subTest(**kwargs):
                f = flight()
                if "height" in kwargs:
                    f.height = kwargs["height"]
                if "ground_time" in kwargs:
                    f.ground_time = None
                self.assertFalse(backfill_ground_level(f, kwargs.get("now", 110.), kwargs.get("valid", True),
                                                       kwargs.get("level", 0)))
                self.assertIsNone(f.ground_level)


if __name__ == "__main__":
    unittest.main()


class OverWaterTest(unittest.TestCase):
    def test_unknown_region(self):
        from src.tasks.KiboRouteTask import over_water
        self.assertFalse(over_water("nowhere", 100, 100))

    def test_known_lake_and_land(self):
        from pathlib import Path
        from src.tasks.KiboRouteTask import over_water
        if not (Path(__file__).resolve().parents[1] / "apmap/maps/cache/fls_z7_d2.png").exists():
            self.skipTest("无地图缓存")
        self.assertTrue(over_water("fls", 3716, 2352))   # 2026-12-08 20:18 水面下探 22 秒未触地
        self.assertFalse(over_water("fls", 4214, 3912))  # 同日 20:01 下探 4.2 秒触地


class UnknownCellTrustTest(unittest.TestCase):
    def make(self, last_level):
        f = FlightHeight()
        f.record_ground_level(True, 1)
        f.ground_time = 100.
        f.height = 45.
        f.level = last_level
        return f

    def test_unknown_cell_uses_last_known_level(self):
        self.assertEqual(self.make(1).observed_height(150., True, 255), 45.)

    def test_unknown_cell_after_big_drop_stays_untrusted(self):
        self.assertIsNone(self.make(-1).observed_height(150., True, 255))


class MoveTrustTest(unittest.TestCase):
    def make(self):
        f = FlightHeight()
        f.ground_time = 100.
        f.height = 50.
        f.note_position((0., 0.), 1.)
        return f

    def test_climb_time_not_counted(self):
        f = self.make()
        f.note_position((300., 0.), 1.)       # 原地爬升 10 秒后再飞 300 米：第 30 秒仍可信
        self.assertEqual(f.observed_height(130., True, 255), 50.)

    def test_distance_or_time_limit(self):
        f = self.make()
        f.note_position((380., 0.), 1.)
        self.assertIsNone(f.observed_height(130., True, 255))
        f = self.make()
        f.note_position((100., 0.), 1.)
        self.assertIsNone(f.observed_height(139., True, 255))

    def test_new_ground_resets_origin(self):
        f = self.make()
        f.note_position((1000., 0.), 1.)
        f.ground_time = 200.
        f.note_position((1000., 0.), 1.)
        self.assertEqual(f.moved_m, 0.)


class ProbeAvoidTest(unittest.TestCase):
    def test_avoid_roundtrip(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import src.tasks.KiboRouteTask as K
        with tempfile.TemporaryDirectory() as d, patch.object(K, "PROBE_AVOID_FILE", Path(d) / "a.json"):
            self.assertFalse(K.probe_avoided("xysg", 100, 100, .25))
            K.add_probe_avoid("xysg", 100, 100)
            self.assertTrue(K.probe_avoided("xysg", 180, 100, .25))    # 20 米内
            self.assertFalse(K.probe_avoided("xysg", 300, 100, .25))   # 50 米外
            self.assertFalse(K.probe_avoided("fls", 100, 100, .25))
