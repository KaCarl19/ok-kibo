import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.kibo.patrol_route_bridge import to_execution_route, write_execution_route


def patrol(*points, key="0123456789abcdef0123456789abcdef", region="xysg"):
    return SimpleNamespace(key=key, name="我的路线", region=region, points=tuple(points))


class PatrolRouteBridgeTests(unittest.TestCase):
    def test_converts_without_granting_any_input_side_effect(self):
        result = to_execution_route(patrol((1, 2), (4, 6)))
        self.assertEqual(result.source, "drawn")
        self.assertEqual([(point.x, point.y) for point in result.waypoints], [(1.0, 2.0), (4.0, 6.0)])
        self.assertFalse(any(point.scan for point in result.waypoints))

    def test_writes_route_file_in_stable_location(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write_execution_route(patrol((1, 2), (4, 6)), folder)
            self.assertEqual(path, Path(folder, "drawn-0123456789abcdef0123456789abcdef.json").absolute())
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["source"], "drawn")
            self.assertEqual(len(data["waypoints"]), 2)

    def test_rejects_invalid_route_before_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            for item in (patrol((1, 2), (1, 2)), patrol((-1, 2), (4, 6)),
                         patrol((1, 2), (4, 6), key="bad")):
                with self.subTest(item=item), self.assertRaises(ValueError):
                    write_execution_route(item, folder)
            self.assertEqual(list(Path(folder).glob("*.json")), [])


if __name__ == "__main__":
    unittest.main()
