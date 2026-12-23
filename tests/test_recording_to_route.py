import unittest

from src.kibo.planner import safe_edge
from tools.recording_to_route import add_spurs, nearest


class RecordingSpurTests(unittest.TestCase):
    def test_projects_to_edge_and_returns(self):
        lines = [[(0, 0), (200, 0)]]
        habitats = [(100, 120), (0, 82), (0, -151)]
        self.assertEqual(add_spurs(lines, habitats, 1, lambda a,b: True), (1, 2))
        self.assertEqual(lines[0][1:-1], [(100, 0), (100, 60), (100, 0)])

    def test_detours_around_obstacle(self):
        allowed = lambda a,b: safe_edge(a, b, lambda x,y: True, 1, [(100, 30, 12)])
        lines = [[(0, 0), (200, 0)]]
        self.assertEqual(add_spurs(lines, [(100, 120)], 1, allowed), (0, 1))
        self.assertLessEqual(nearest(lines, (100, 120))[0], 60)
        self.assertTrue(all(allowed(a,b) for a,b in zip(lines[0], lines[0][1:])))

    def test_unsafe_tip_is_skipped(self):
        lines = [[(0, 0), (200, 0)]]
        self.assertEqual(add_spurs(lines, [(100, 150)], 1, lambda a,b: b[1] < 1), (0, 0))
        self.assertEqual(len(lines[0]), 2)

    def test_convert_splits_and_drops_short_strokes(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from src.kibo.route import Route, Waypoint
        from tools.recording_to_route import convert

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            recorded = root / "sample.json"
            track = root / "sample.track.json"
            output = root / "out"
            points = [Waypoint(x, 0, stroke_start=start) for x, start in
                      [(0, True), (10, False), (20, False), (200, True),
                       (300, True), (310, False), (320, False)]]
            Route("合成", "xysg", points, source="drawn").save(recorded)
            track.write_text(json.dumps(dict(region="xysg", m_per_px=1)), encoding="utf8")
            with patch("tools.recording_to_route.flight_edge_check", return_value=lambda a,b: True), \
                 patch("tools.recording_to_route.avoid_field_obstacles"), \
                 patch("tools.recording_to_route.susu.load", return_value=SimpleNamespace(points=[])):
                convert(recorded, track, output)
            routes = [Route.load(path) for path in sorted(output.glob("*.json"))]
            self.assertEqual([r.name for r in routes], ["full-xysg-01", "full-xysg-02"])
            self.assertEqual([[p.x for p in r.waypoints] for r in routes],
                             [[0, 10, 20], [300, 310, 320]])
