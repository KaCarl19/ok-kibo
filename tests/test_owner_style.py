import math
import unittest
from unittest.mock import Mock

import numpy as np

from src.kibo.route import FlightHeight, Navigator, Route, Waypoint
from src.kibo.route_sim import SimWorld
from src.kibo.terrain import Terrain


class OwnerStyleTests(unittest.TestCase):
    def test_green_levels_and_first_rock_entry(self):
        levels = np.array([[0, 5, 255, 4, 3], [0, 2, 2, 1, 0]])
        rocks = np.zeros_like(levels, bool)
        grid = Terrain(levels, rocks)
        path = [(0, 0), (16, 0), (16, 5)]
        self.assertEqual(grid.green_rise(path, 31, 2), (math.inf, 0))
        self.assertEqual(grid.green_rise(path, 32, 2), (math.inf, 3))
        rocks[0, 2] = True
        self.assertEqual(grid.green_rise(path, 32, 2), (16, 3))
        self.assertEqual(grid.green_profile(list(reversed(path[:2])), 100, 2)[2], 3)

    def test_wall_sequence_and_forward_gain(self):
        world = SimWorld()
        world.mounted, world.y = True, 200
        levels = np.zeros((60, 1), int)
        levels[41, 0] = 3
        grid = Terrain(levels, np.zeros_like(levels, bool))
        flight = FlightHeight(height=50, target=50)
        presses = []

        def climb(seconds):
            presses.append((world.holding, seconds))
            world.sleep(seconds)

        nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep,
                        lambda: world.time, Mock(), flight=flight, climb=climb)
        nav.lookahead = lambda _: grid
        nav.walk(Route("测试", "模拟", [Waypoint(0, 20)]), teleported=True, visit=lambda _: bool(presses))
        self.assertEqual(presses, [(False, 3.5), (True, 1.5)])
        self.assertAlmostEqual(flight.height, 50 + (3.5 + 1.5*1.5)*flight.up)

    def test_arrival_settles_and_splits_space(self):
        world = SimWorld()
        world.mounted = True
        flight = FlightHeight(target=50, teleport_pending=True)
        presses = []

        def climb(seconds):
            presses.append((world.time, world.holding, seconds))
            world.sleep(seconds)

        def arrival(*args):
            flight.arrival_hover = 1.4
            return 50

        nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep,
                        lambda: world.time, Mock(), flight=flight, climb=climb)
        nav.arrival_floor = arrival
        nav.walk(Route("测试", "模拟", [Waypoint(0, -100)]), teleported=True, visit=lambda _: len(presses) == 2)
        self.assertAlmostEqual(presses[0][0], 2.5)
        self.assertEqual(presses[0][1:], (False, 1.4))
        self.assertTrue(presses[1][1])
        self.assertAlmostEqual(flight.height, 50)

    def test_forward_descent_delay_cadence_and_single_long_hold(self):
        world = SimWorld()
        world.mounted, world.y = True, 600
        flight = FlightHeight(target=50, height=150)
        presses = []

        def descend(seconds):
            presses.append((world.time, world.holding, seconds))
            world.sleep(seconds)

        grid = Mock()
        grid.green_profile.return_value = (math.inf, 0, 2)
        grid.green_rise.return_value = (math.inf, 0)
        grid.point.return_value = (3, False)
        nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep,
                        lambda: world.time, Mock(), flight=flight, climb=self.fail, descend=descend)
        nav.lookahead = lambda _: grid
        nav.last_climb_end = 0.
        nav._height_trusted = lambda: True
        nav.walk(Route("测试", "模拟", [Waypoint(0, 20)]), teleported=True,
                 visit=lambda _: len(presses) >= 3)
        self.assertEqual([p[2] for p in presses], [5., .75, .75])
        self.assertTrue(all(p[1] for p in presses))
        self.assertGreaterEqual(presses[0][0], 10)
        for a, b in zip(presses, presses[1:]):
            self.assertGreaterEqual(b[0]-a[0]-a[2], 2.5-1e-8)

    def test_missing_and_unapproved_arrival_grid(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from src.tasks.KiboRouteTask import _arrival_floor

        state = SimpleNamespace(x=0, y=0, region="模拟", m_per_px=1)
        flight = FlightHeight(target=50)
        with patch("src.tasks.KiboRouteTask.approved_terrain", return_value=None), \
             patch("src.tasks.KiboRouteTask.height_levels") as fallback, \
             patch("src.tasks.KiboRouteTask.load_avoid", return_value=[]):
            fallback.return_value = None
            self.assertEqual(_arrival_floor(flight, state, [], Mock()), 50)
            self.assertEqual(flight.arrival_hover, 1.4)
            grid = Mock()
            grid.green_rise.return_value = (30., 0)
            fallback.return_value = grid
            self.assertEqual(_arrival_floor(flight, state, [], Mock()), 80)
            self.assertEqual(flight.arrival_hover, 3.5)
