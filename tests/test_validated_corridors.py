from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.kibo.validated_corridors import load_validated_corridors, profile_joint


class _Mesh:
    map_params = (0.0, 0.0, 8192.0)


class _Profile:
    bands = ((20.0, 50.0),)
    vertical = ((0.0, 100.0),)


class _Terrain:
    mesh = _Mesh()
    scale = 1.0

    def profile(self, start, end):
        return _Profile()


class ValidatedCorridorTests(unittest.TestCase):
    def setUp(self):
        self.terrain = _Terrain()
        self.cells = {(0, 0): (10.0, 40.0), (1, 0): (15.0, 45.0)}

    def _write(self, directory: Path, **changes):
        report = {
            "schema": 1,
            "mesh_version": "2868078",
            "regions": {
                "xysg": {
                    "region": "xysg",
                    "mesh_version": "2868078",
                    "mesh_digest": "d" * 64,
                    "edges": [{"a": [0, 0], "b": [1, 0], "joint": [20.0, 40.0]}],
                }
            },
        }
        report.update(changes)
        path = directory / "validated-corridors.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        return path

    def test_profile_joint_uses_current_terrain_and_cell_windows(self):
        self.assertEqual(profile_joint(self.terrain, self.cells, (0, 0), (1, 0)),
                         (20.0, 40.0))

    def test_matching_report_loads_and_revalidates_edge(self):
        with TemporaryDirectory() as root:
            path = self._write(Path(root))
            result = load_validated_corridors(
                path, region="xysg", mesh_version="2868078",
                mesh_digest="d" * 64, terrain=self.terrain, cells=self.cells,
            )
        self.assertEqual(result, (((0, 0), (1, 0), (20.0, 40.0)),))

    def test_stale_digest_fails_closed(self):
        with TemporaryDirectory() as root:
            path = self._write(Path(root))
            result = load_validated_corridors(
                path, region="xysg", mesh_version="2868078",
                mesh_digest="e" * 64, terrain=self.terrain, cells=self.cells,
            )
        self.assertEqual(result, ())

    def test_bad_edge_is_ignored_without_widening_window(self):
        with TemporaryDirectory() as root:
            path = self._write(Path(root))
            data = json.loads(path.read_text(encoding="utf-8"))
            data["regions"]["xysg"]["edges"].append(
                {"a": [0, 0], "b": [99, 99], "joint": [0.0, 999.0]}
            )
            path.write_text(json.dumps(data), encoding="utf-8")
            result = load_validated_corridors(
                path, region="xysg", mesh_version="2868078",
                mesh_digest="d" * 64, terrain=self.terrain, cells=self.cells,
            )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][2], (20.0, 40.0))


if __name__ == "__main__":
    unittest.main()
