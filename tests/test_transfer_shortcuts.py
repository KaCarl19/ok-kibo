import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.kibo.no_go import Zone
from src.kibo.route import Route, Waypoint, transfer_splits
from src.kibo.teleport import METERS_PER_PIXEL


class ShortcutTests(unittest.TestCase):
    def setUp(self):
        self.scale = METERS_PER_PIXEL["xysg"]
        self.route = Route("长笔画", "xysg", [
            Waypoint(m/self.scale, 0) for m in range(0, 2001, 10)])
        self.station = SimpleNamespace(x=2000/self.scale, y=0, region="xysg",
                                       category="transfer", sub="transfer")
        self.data = SimpleNamespace(points=[self.station])

    def cuts(self, **options):
        options.setdefault('allowed', lambda a, b: True)
        return transfer_splits(self.route, self.data, self.scale, **options)

    def test_dense_two_kilometer_planned_route(self):
        (start, end), = self.cuts()
        self.assertEqual(start, 0)
        self.assertGreaterEqual(end, 185)

    def test_drawn_stroke_never_cuts_unflown_line(self):
        self.route.source = "drawn"
        self.assertEqual(self.cuts(), [])

    def test_drawn_gap_uses_faster_legal_entry(self):
        self.route.source = "drawn"
        self.route.waypoints = [self.route.waypoints[0], self.route.waypoints[-1]]
        self.route.waypoints[-1].stroke_start = True
        self.assertEqual(self.cuts(), [(0, 1)])
        self.route.waypoints[0].x = self.station.x - 5
        self.assertEqual(self.cuts(), [])
        self.assertEqual(self.cuts(allowed=lambda a,b: a == b), [(0, 1)])
        self.assertEqual(self.cuts(allowed=lambda a,b: False), [])

    def test_drawn_return_skips_only_after_observed_flight(self):
        from unittest.mock import Mock
        from src.kibo.route import Navigator
        route = Route("回头", "xysg", [Waypoint(x,0) for x in (0,200,400,200,0)], source="drawn")
        for observed in (True, False):
            nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), lambda: 0, Mock())
            visited = []
            def arrive(route, point, following, first, visit):
                if observed and visited:
                    start = visited[-1]
                    delta = 10 if point.x > start else -10
                    for x in range(start, point.x+delta, delta):
                        nav.drawn_track.observe((x,0), 1)
                visited.append(point.x)
                return False
            nav._point = arrive
            nav.walk(route)
            self.assertEqual(visited, [0,200,400] if observed else [0,200,400,200,0])

    def test_source_and_strokes_round_trip(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import json
        self.route.source = "drawn"
        self.route.waypoints[4].stroke_start = True
        with TemporaryDirectory() as temp:
            path = Path(temp)/"route.json"
            self.route.save(path)
            loaded = Route.load(path)
            self.assertEqual(loaded, self.route)
            self.assertEqual([i for i,_ in loaded.strokes()], [0,4])
            data = json.loads(path.read_text(encoding="utf8"))
            del data["source"]
            path.write_text(json.dumps(data), encoding="utf8")
            self.assertEqual(Route.load(path).source, "planned")

    def test_drawn_gap_execution_uses_actual_departure(self):
        import runpy
        from pathlib import Path
        from unittest.mock import Mock
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            task_type = runpy.run_path(str(Path("src/tasks/KiboRouteTask.py")))["KiboRouteTask"]
        route = Route("两笔", "xysg", [Waypoint(0,0), Waypoint(10,0),
                      Waypoint(self.station.x,0,stroke_start=True), Waypoint(self.station.x+10,0)],
                      source="drawn")
        task = Mock()
        task._flight = None
        task._transfer.return_value = True
        task._transfer_cuts.side_effect = lambda gap: transfer_splits(
            gap, self.data, self.scale, allowed=lambda a,b: True)
        actual = SimpleNamespace(located=True, region="xysg", x=5, y=0, mounted=True)
        task_type._walk_with_transfers(task, Mock(), route, 1, Mock(), Mock(), False,
                                       lambda: actual, lambda: False)
        self.assertEqual(task._transfer_cuts.call_args.args[0].waypoints[0].x, 5)
        self.assertEqual(task._transfer.call_args.args[0].waypoints, route.waypoints[2:])
        self.assertEqual([call.args[1].waypoints for call in task._walk.call_args_list],
                         [route.waypoints[:2], route.waypoints[2:]])

    def test_preset_exports_all_strokes_and_corners(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from tools import preset_to_route
        strokes = [{"points": [(0,0),(3,0),(3,4)]}, {"points": [(100,0),(102,0)]}]
        with TemporaryDirectory() as temp, patch.object(preset_to_route, "ROOT", Path(temp)), \
                patch.object(preset_to_route, "read_route_file", return_value={"xysg":strokes}), \
                patch("sys.argv", ["convert","demo.apbroute.json"]), patch("builtins.print"):
            preset_to_route.main()
            route = Route.load(Path(temp)/"user_data/routes/demo-all.json")
            self.assertEqual(route.source, "drawn")
            self.assertEqual([[(p.x,p.y) for p in points] for _,points in route.strokes()],
                             [s["points"] for s in strokes])

    def test_detour_and_resume(self):
        self.route.waypoints = [Waypoint(x/self.scale, 0) for x in (0,200,400,600,400,200,0)]
        self.station.x = 0
        self.assertEqual(self.cuts(begin=1, near_m=1), [(1,6)])

    def test_disabled(self):
        self.assertEqual(self.cuts(min_save_s=0), [])
        self.assertEqual(self.cuts(near_m=0), [])

    def test_unsafe_approach(self):
        self.station.y = 60/self.scale
        z = Zone({"polygon":[(0,10),(self.station.x+1,10),(self.station.x+1,20),(0,20)],
                  "margin_m":0}, self.scale)
        with patch("src.kibo.no_go.zones", return_value=[z]):
            self.assertEqual(self.cuts(), [])

    def test_station_behind_obstacle(self):
        self.station.y = 100/self.scale
        self.assertEqual(self.cuts(allowed=lambda a,b: min(a[1],b[1]) > 1 or max(a[1],b[1]) < 1), [])

    def test_drawing_detours_without_reordering(self):
        from src.kibo.planner import safe_drawing, safe_edge
        original = [Waypoint(0,0), Waypoint(100,0, mount=True)]
        def allowed(a,b):
            return safe_edge(a,b,lambda x,y: True,1,[(50,0,18)])
        path = safe_drawing([original[0], Waypoint(50,0), original[1]], 1, allowed)
        self.assertGreater(len(path), 2)
        self.assertIs(path[0], original[0])
        self.assertIs(path[-1], original[-1])
        self.assertTrue(all(not p.scan and p.mount for p in path[1:-1]))
        self.assertTrue(all(allowed((a.x,a.y),(b.x,b.y)) for a,b in zip(path,path[1:])))

    def test_full_route_keeps_unique_habitats(self):
        self.data.points.extend(SimpleNamespace(x=p.x, y=p.y, region="xysg",
                                category="kiboHabitat") for p in self.route.waypoints)
        self.assertEqual(self.cuts(keep_stops=True), [])

    def test_execution_keeps_original_indices_on_failure_and_laps(self):
        import runpy
        from pathlib import Path
        from unittest.mock import Mock
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            task_type = runpy.run_path(str(Path("src/tasks/KiboRouteTask.py")))["KiboRouteTask"]
        task = Mock()
        task._transfer_cuts.return_value = [(0, 3)]
        task._transfer.side_effect = [RuntimeError("定位失败"), True]
        task._transfer_failures = 1
        task._flight.grounded = 0
        seen = []
        def walk(nav, part, count, visit, progress, teleported, segment, start_index):
            for i in range(len(part.waypoints)):
                progress(0, start_index+i)
        task._walk.side_effect = walk
        route = Route("测试", "xysg", self.route.waypoints[:5])
        task_type._walk_with_transfers(task, Mock(), route, 2, Mock(),
            lambda lap,i: seen.append((lap,i)), False, lambda: SimpleNamespace(mounted=True),
            lambda: False)
        self.assertEqual(seen, [(0,i) for i in range(5)] + [(1,i) for i in (0,3,4)])
        # 触地由传送落点确认回调记录，路线分段本身不会生成触地证据。
        self.assertEqual(task._flight.grounded, 0)
        task._await_world_after_transfer.assert_called_once()
        task._reset_wall.assert_called_once()
        task._level_camera.assert_called_once()
