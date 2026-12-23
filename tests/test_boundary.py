import unittest

from src.kibo.boundary import clip_route, signed_distance
from src.kibo.route import Route, Waypoint


class BoundaryTests(unittest.TestCase):
    def test_drops_points_outside_red_border(self):
        if signed_distance("xysg", 3556, 7504) is None:
            self.skipTest("没有边界素材")
        route = Route("村口", "xysg", [Waypoint(3556, 7960), Waypoint(3556, 7820), Waypoint(3556, 7679)])
        self.assertEqual(clip_route(route, .2563), 2)
        self.assertEqual([(p.x, p.y) for p in route.waypoints], [(3556, 7679)])

    def test_unknown_region_keeps_points(self):
        route = Route("x", "不存在", [Waypoint(1, 1)])
        self.assertEqual(clip_route(route, 1), 0)


if __name__ == "__main__":
    unittest.main()
