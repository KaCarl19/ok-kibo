import unittest
import numpy as np

from src.kibo.terrain import Terrain, UNKNOWN
from src.kibo.route import Navigator, Route, Waypoint
from src.kibo.route_sim import SimWorld


class TerrainTests(unittest.TestCase):
    def test_direction_obstacles_unknown_and_bounds(self):
        grid = Terrain(np.array([[0,1,2,2,UNKNOWN,5]], np.uint8),
                       np.array([[False,False,False,True,True,False]]))
        self.assertEqual(grid.segment((0,0),(20,0)), (2,1,2))
        self.assertEqual(grid.segment((20,0),(0,0)), (2,1,0))
        self.assertEqual(grid.point(-1,0), (UNKNOWN,False))
        self.assertEqual(grid.point(12,0), (2,True))

    def test_unknown_and_polyline_max_rise(self):
        levels = np.array([[0, 1, 1], [0, 255, 4]], np.uint8)
        grid = Terrain(levels, np.zeros_like(levels, bool))
        self.assertEqual(grid.ahead((5, 1), (5, 5)), (True, 0))
        points = [(1, 1), (9, 1), (9, 5)]
        self.assertEqual(grid.max_rise(points, 16, .5), (False, 4))
        self.assertEqual(grid.max_rise(points, 4, .5), (False, 1))

    def test_colour_layers(self):
        image = np.zeros((12,32,3),np.uint8)
        for i, colour in enumerate([(60,100,65),(85,145,100),(150,185,190),(120,120,120)]):
            image[:,i*8:(i+1)*8] = colour
        grid = Terrain.extract(image,np.ones(image.shape[:2],bool))
        self.assertLess(grid.levels[5,4], grid.levels[5,12])
        self.assertLess(grid.levels[5,12], grid.levels[5,20])
        self.assertTrue(grid.rock[5,28])

    def test_short_climb_once_before_edge(self):
        world = SimWorld()
        world.y = 52
        world.press("space",1.2)
        levels = np.zeros((16,2),np.uint8)
        levels[:6] = 2
        grid = Terrain(levels,np.zeros_like(levels,bool))
        pulses = []
        events = []
        nav = Navigator(world.state, lambda d: world.move_mouse_relative(d*8),
                        world.forward, self.fail, world.sleep, lambda: world.time, lambda m: None,
                        tick=.2, climb=lambda s: pulses.append((world.y,s)), takeoff=0,
                        terrain=lambda region:grid, route_event=lambda *args: events.append(args))
        nav.walk(Route("模拟","模拟",[Waypoint(0,5)],arrive_m=2))
        self.assertEqual([e[0] for e in events], ["terrain", "climb_start", "climb_end"])
        self.assertEqual(len(pulses),1)
        self.assertGreaterEqual(pulses[0][0],24)
        self.assertLessEqual(pulses[0][1],.8)

    def test_overlay_and_route_only_cover_known_terrain(self):
        from unittest.mock import patch
        from src.kibo.terrain import mountain_spans, overlay
        levels = np.array([[UNKNOWN, 0, 1, 1, UNKNOWN]], np.uint8)
        grid = Terrain(levels, np.array([[False, False, False, True, False]]))
        with patch("src.kibo.terrain.display_grid", return_value=grid):
            layer = overlay("synthetic")
            self.assertEqual(layer.getpixel((0,0))[-1], 0)
            self.assertGreater(layer.getpixel((3,0))[-1], 0)
            self.assertEqual(mountain_spans("synthetic", [(0,0),(16,0)]),
                             [((4,0),(16,0))])

    def test_event_lifetime_and_region(self):
        from unittest.mock import Mock
        from src.kibo.map_service import MapService
        clock = Mock(return_value=1800000000)
        service = MapService(marks=Mock(), clock=clock)
        route = Route("测试", "模拟", [Waypoint(0,0)])
        service.set_route(route)
        service.add_route_event("L1", "模拟", 1, 2)
        service.add_route_event("climb_start", "模拟", 1, 2)
        self.assertIn("翻山中", service.route_snapshot("模拟")["progress"])
        service.add_route_event("climb_end", "模拟", 1, 2)
        self.assertNotIn("翻山中", service.route_snapshot("模拟")["progress"])
        service.set_route(route)
        self.assertEqual(service.route_snapshot("模拟")["events"], [("L1",1,2)])
        self.assertEqual(service.route_snapshot("其它")["events"], [])
        service.set_route(None)
        self.assertTrue(service.route_snapshot("模拟")["events"])
        service.set_route(route)
        self.assertFalse(service.route_snapshot("模拟")["events"])
        service.add_route_event("escape", "模拟", 3, 4)
        clock.return_value += 86400
        self.assertFalse(service.route_snapshot("模拟")["events"])
