from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.kibo.no_go import zones
from src.kibo.route import FlightHeight, Route, Waypoint, avoid_field_obstacles
from src.kibo.teleport import METERS_PER_PIXEL
from src.tasks.KiboRouteTask import KiboRouteTask


class RouteV5Tests(unittest.TestCase):
    def test_fresh_visual_quorum_after_ground_window(self):
        flight = FlightHeight(height=40, ground_time=0)
        flight.visual_samples = tuple(zip(range(96, 101), [11, 38, 40, 42, 80]))
        self.assertEqual(flight.observed_height(100, True, 255), 40)
        self.assertIsNone(flight.observed_height(105, True, 255))
        self.assertIsNone(flight.observed_height(100, False, 255))
        for height, visual in [(40, 52), (80, 95)]:
            flight.height = height
            flight.visual_samples = tuple((t, visual) for t in range(96, 101))
            self.assertIsNone(flight.observed_height(100, True, 255))

    def test_field_zones_and_saved_fls_routes(self):
        scale = METERS_PER_PIXEL["fls"]
        areas = [z for z in zones("fls", scale) if z.field_obstacle]
        for xy in [(788, 6654), (4068, 6436), (4850, 2004), (5040, 2004), (5218, 2004)]:
            self.assertTrue(any(z.contains(xy) for z in areas), xy)
        for path in sorted(Path("user_data/routes").glob("full-fls-*.json")):
            route = Route.load(path)
            avoid_field_obstacles(route, scale)
            for a, b in zip(route.waypoints, route.waypoints[1:]):
                self.assertFalse(any(z.crosses((a.x, a.y), (b.x, b.y)) for z in areas), path)

    def test_transfer_mode_checks_reachability_before_travel(self):
        route = Route("恢复", "fls", [Waypoint(i, 0) for i in range(5)])
        task = Mock()
        with patch("src.kibo.susu.load"), patch("src.kibo.planner.flight_edge_check"), patch(
                "src.tasks.KiboRouteTask.route_transfer", side_effect=[None, object(), object()]):
            KiboRouteTask._transfer_remainder(task, Mock(), route, 2, Mock(), Mock(),
                                             lambda: SimpleNamespace(mounted=True), lambda: False)
        task._record_gap.assert_called_once_with(2, "附近没有可达传送点")
        self.assertEqual([c.args[0].waypoints for c in task._transfer.call_args_list],
                         [[route.waypoints[3]], [route.waypoints[4]]])
        self.assertEqual([c.kwargs["start_index"] for c in task._walk.call_args_list], [3, 4])

    def test_displaced_landing_uses_detour_from_reacquired_fix(self):
        route = Route("进场", "fls", [Waypoint(50, 0)])
        state = Mock(side_effect=[SimpleNamespace(located=False),
                                  SimpleNamespace(located=True, region="fls", x=-50, y=0, m_per_px=1)])
        task, detour = Mock(), Mock()
        allowed = lambda a, b: a == b
        with patch("src.kibo.planner.flight_edge_check", return_value=allowed), patch(
                "src.kibo.planner.grid_detour", return_value=[(0, 30)]) as plan:
            KiboRouteTask._check_approach(task, route, 0, state, detour)
        task.sleep.assert_called_once()
        plan.assert_called_once_with((-50, 0), (50, 0), allowed, 14)
        detour.assert_called_once_with([(0, 30)])
