import tempfile
import unittest
from pathlib import Path

import numpy as np

from tools.game_mesh_source_audit import compare_npz


class GameMeshSourceAuditTests(unittest.TestCase):
    def _write(self, folder: Path, name: str, *, region: str = "xysg", version: str = "2868078", value: int = 1) -> Path:
        path = folder / name
        np.savez_compressed(
            path,
            vertices=np.asarray([[value, 2.0, 3.0]], dtype=np.float32),
            triangles=np.asarray([[0, 0, 0]], dtype=np.int32),
            region=region,
            version=version,
        )
        return path

    def test_equal_meshes_report_all_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            left = self._write(folder, "left.npz")
            right = self._write(folder, "right.npz")
            report = compare_npz(left, right)
            self.assertTrue(report["same"])
            self.assertTrue(all(report["field_equal"].values()))
            self.assertEqual(report["version"], "2868078")

    def test_different_mesh_field_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            left = self._write(folder, "left.npz", value=1)
            right = self._write(folder, "right.npz", value=2)
            report = compare_npz(left, right)
            self.assertFalse(report["same"])
            self.assertFalse(report["field_equal"]["vertices"])
            self.assertTrue(report["field_equal"]["triangles"])

    def test_missing_field_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            left = self._write(folder, "left.npz")
            right = folder / "right.npz"
            np.savez_compressed(right, vertices=np.asarray([[1, 2, 3]], dtype=np.float32))
            report = compare_npz(left, right)
            self.assertFalse(report["same"])
            self.assertNotEqual(report["reference_keys"], report["candidate_keys"])


if __name__ == "__main__":
    unittest.main()
