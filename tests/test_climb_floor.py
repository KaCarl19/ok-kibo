import unittest

from src.kibo.route import FlightHeight, TouchProbe


class ClimbFloorTests(unittest.TestCase):
    def test_floor_and_coverage(self):
        flight = FlightHeight(target=50, height=50, floor=120)
        self.assertGreater(flight.correction(), 0)
        flight.height = 110
        self.assertLess(flight.correction(coverage=True), 0)
        self.assertEqual((flight.desired, flight.floor), (50, 120))

    def test_rising_ground_blocks_descent(self):
        flight = FlightHeight(target=50, height=66)
        self.assertEqual(flight.correction(rise=1), 0)
        self.assertGreater(flight.correction(rise=3), 0)
        self.assertEqual(flight.desired, 85)

    def test_floor_decay_requires_distance_and_clear_path(self):
        flight = FlightHeight(floor=120, floor_xy=(0, 0))
        flight.decay_floor((599, 0), .5, True)
        self.assertEqual(flight.floor, 120)
        flight.decay_floor((600, 0), .5, False)
        self.assertEqual(flight.floor, 120)
        flight.decay_floor((600, 0), .5, True)
        self.assertEqual((flight.floor, flight.floor_xy), (0, None))

    def test_floor_suppresses_visual_probe(self):
        flight = FlightHeight(visual_high=True, same_plain=True, ground_time=0)
        self.assertTrue(TouchProbe().ready(30, flight))
        flight.floor = 110
        self.assertFalse(TouchProbe().ready(30, flight))

    def test_long_lookahead_blocks_descent_and_refund_with_target_nearby(self):
        import numpy as np
        from unittest.mock import Mock
        from src.kibo.route import Navigator, Route, Waypoint
        from src.kibo.route_sim import SimWorld
        from src.kibo.terrain import Terrain

        for hazard in (False, True):
            with self.subTest(hazard=hazard):
                world = SimWorld()
                world.y = 200
                world.mounted = True
                flight = FlightHeight(target=50, height=100, floor=95, terrain_credit=20)
                levels = np.zeros((52, 1), dtype=np.uint8)
                if hazard:
                    levels[22, 0] = 1  # 起点前 108 米，越过第一个航点。
                grid = Terrain(levels, np.zeros_like(levels, bool))
                downs = []
                nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep, lambda: world.time,
                                Mock(), flight=flight, terrain=lambda _: grid, descend=downs.append,
                                climb=world.sleep)
                nav.scan_near = lambda _: True
                nav._height_trusted = lambda: True
                flight.give_back = Mock(return_value=4.)
                nav.walk(Route("测试", "模拟", [Waypoint(0, 180), Waypoint(0, 20)]),
                         visit=lambda state: state.y < 195)
                self.assertEqual(bool(downs), not hazard)
                self.assertEqual(flight.give_back.called, not hazard)
