"""路线里挨着的两个点一模一样：2026-12-22 实飞时后面的检查把它当坏路线，整趟停了。读进来、挪完点都要并成一个。"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch

from src.kibo.route import Route, Waypoint
from src.tasks.KiboRouteTask import KiboRouteTask, _avoid_hills


class RepeatedPointTests(unittest.TestCase):
    def test_failed_route_save_keeps_the_old_file(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "路线.json"
            path.write_bytes(b"old")
            route = Route("一趟", "xysg", [Waypoint(1., 2.), Waypoint(2., 3.)])
            with patch("os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
                route.save(path)
            self.assertEqual(b"old", path.read_bytes())
            self.assertEqual([path], list(path.parent.iterdir()))

    def test_loading_keeps_one_of_them(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "线.json"
        rows = [dict(x=1, y=1), dict(x=1, y=1), dict(x=2, y=2, scan=False), dict(x=2, y=2, scan=True, stroke_start=True), dict(x=1, y=1)]
        path.write_text(json.dumps(dict(name="线", region="xysg", source="drawn", waypoints=rows)), encoding="utf-8")
        got = Route.load(path).waypoints
        self.assertEqual([(1, 1), (2, 2), (1, 1)], [(p.x, p.y) for p in got])        # 绕一圈又回来的不算重复
        self.assertTrue(got[1].scan)                                                # 有一个要停下看，留下的就要停下看

    def test_two_points_pushed_to_the_same_spot_become_one(self):
        route = Route("线", "xysg", [Waypoint(0, 0), Waypoint(10, 0), Waypoint(20, 0), Waypoint(30, 0)])
        with patch("src.kibo.terrain_floor.reroute", return_value=[(0, 0), (15, 9), (15, 9), (30, 0)]), patch("src.kibo.exact_ground.Skyline"):
            moved, far = _avoid_hills(route, None, ground=NS(scale=1.))
        self.assertEqual((2, 3), (moved, len(route.waypoints)))
        self.assertEqual([(0, 0), (15, 9), (30, 0)], [(p.x, p.y) for p in route.waypoints])


class DesignedRouteTests(unittest.TestCase):
    """route_design 排好的整图路线：绕山、从哪个传送点起飞都算过了，开飞前不再改。"""
    ON = {"地形提前爬升": True, "贴地 30 米（试验）": True, "贴地时绕开山体": True, "中途传送最少省时(秒)": 20, "传送点距航点(米)": 150}

    def route(self, **meta):
        return Route("线", "xysg", [Waypoint(i * 100, 0) for i in range(60)], replay=True, mesh_metadata=meta)

    def test_points_stay_where_they_were_put(self):
        task = NS(config=self.ON)
        self.assertTrue(KiboRouteTask._should_avoid_hills(task, True))
        self.assertTrue(KiboRouteTask._should_avoid_hills(task, True, self.route()))
        self.assertFalse(KiboRouteTask._should_avoid_hills(task, True, self.route(planner="route_design")))

    def test_no_teleport_in_the_middle(self):
        with patch("src.kibo.susu.load", side_effect=AssertionError("不该去找传送点")):
            self.assertEqual([], KiboRouteTask._transfer_cuts(NS(config=self.ON), self.route(planner="route_design"), 0, True, True))


if __name__ == "__main__":
    unittest.main()
