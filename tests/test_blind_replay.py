"""失锁保留原 3 秒直推。只用合成画面和虚拟钟。"""
from dataclasses import replace
import unittest
from unittest.mock import Mock

import numpy as np

from src.kibo import route as r
from src.kibo.route_sim import SimWorld


class BlindReplayTest(unittest.TestCase):
    def test_lost_glide_and_recovery_deadlines(self):
        world = SimWorld()
        world.mounted = True
        lost, stops, restarts = [], [], []

        def state():
            if world.time < 6:
                return world.state()
            lost.append(world.time)
            return replace(world.state(), fix=False, x=None, y=None, heading=None, region=None)

        def forward(on):
            if lost and world.holding and not on:
                stops.append(world.time)
            world.forward(on)

        nav = r.Navigator(state, Mock(), forward, world.recover, world.sleep,
                          lambda: world.time, Mock(), tick=.25,
                          flight=r.FlightHeight(height=35), climb=Mock(return_value=None),
                          descend=Mock(return_value=None), on_frozen=lambda: restarts.append(world.time))
        nav.forward_held = lambda: world.holding
        nav.frame = lambda: np.full((90, 160), int(world.time*100) % 200, np.uint8)
        nav.on_owner_obstacle = Mock()
        route = r.Route("录制", "模拟", [r.Waypoint(0, 0), r.Waypoint(0, -300)], replay=True)
        with self.assertRaises(r.Stuck):
            nav.walk(route)
        self.assertAlmostEqual(stops[0] - lost[0], 3, delta=.31)
        self.assertAlmostEqual(restarts[0] - lost[0], 12, delta=.31)
        self.assertAlmostEqual(world.time - lost[0], 40, delta=.31)
        nav.on_owner_obstacle.assert_not_called()
        self.assertFalse(world.holding)
