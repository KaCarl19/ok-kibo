import json
import tempfile
import unittest
from pathlib import Path

from src.kibo.route import Route, Waypoint


def _metadata(**overrides):
    result = {
        "plan_schema": 1,
        "mesh_version": "2868078",
        "mesh_digest": "abc123",
        "executable": True,
    }
    result.update(overrides)
    return result


class MeshRouteModelTests(unittest.TestCase):
    def test_planned_and_drawn_routes_keep_historical_behavior(self):
        planned = Route("planned", "xysg", [Waypoint(1, 2)])
        drawn = Route("drawn", "xysg", [Waypoint(1, 2, stroke_start=False)], source="drawn")
        self.assertEqual(planned.source, "planned")
        self.assertEqual(drawn.source, "drawn")
        self.assertEqual(planned.mesh_metadata, {})
        self.assertEqual(drawn.mesh_metadata, {})

    def test_mesh_route_round_trips_metadata(self):
        original = Route(
            "mesh plan",
            "xysg",
            [Waypoint(1, 2), Waypoint(3, 4, scan=False)],
            source="mesh",
            mesh_metadata=_metadata(visits=["a", "b"]),
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "route.json"
            original.save(path)
            loaded = Route.load(path)
        self.assertEqual(loaded.source, "mesh")
        self.assertEqual(loaded.mesh_metadata, original.mesh_metadata)
        self.assertEqual([(p.x, p.y, p.scan) for p in loaded.waypoints], [(1, 2, True), (3, 4, False)])

    def test_mesh_route_requires_complete_metadata(self):
        for metadata in ({}, _metadata(mesh_digest=""), _metadata(executable=False), _metadata(plan_schema=True)):
            with self.subTest(metadata=metadata):
                with self.assertRaises(ValueError):
                    Route("mesh", "xysg", [Waypoint(1, 2)], source="mesh", mesh_metadata=metadata)

    def test_mesh_route_rejects_non_serializable_metadata(self):
        with self.assertRaises(ValueError):
            Route("mesh", "xysg", [Waypoint(1, 2)], source="mesh", mesh_metadata=_metadata(bad=object()))

    def test_load_rejects_malformed_mesh_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.json"
            path.write_text(json.dumps({
                "name": "mesh",
                "region": "xysg",
                "source": "mesh",
                "waypoints": [{"x": 1, "y": 2}],
                "mesh_metadata": {"plan_schema": 1},
            }), encoding="utf-8")
            with self.assertRaises(ValueError):
                Route.load(path)

    def test_old_route_without_mesh_metadata_still_loads(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.json"
            path.write_text(json.dumps({
                "name": "old",
                "region": "xysg",
                "waypoints": [{"x": 1, "y": 2}],
            }), encoding="utf-8")
            loaded = Route.load(path)
        self.assertEqual(loaded.source, "planned")
        self.assertEqual(loaded.mesh_metadata, {})


if __name__ == "__main__":
    unittest.main()
