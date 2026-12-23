"""体素地面格量化修法的纯逻辑回归。"""
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

import numpy as np
import shapely as sh

from src.kibo import foot_kernel as kernel, foot_strip
from src.kibo.patrol_mesh import corridor
from src.kibo.patrol_mesh.apc_flight import Hold


class VoxelQuantization(unittest.TestCase):
    area = sh.box(-4., -4., 10., 4.)
    start, end = (0., 0.), (6., 0.)

    def setUp(self):
        self.mesh = Obj(
            vertices=np.array([
                (-4., 178.47, -4.), (10., 178.78, -4.),
                (10., 178.78, 4.), (-4., 178.47, 4.),
            ]),
            triangles=np.array([[0, 1, 2], [0, 2, 3]]),
            first=np.array([0, 2]),
            origin=np.array((-4., 0., -4.)),
            rot=np.eye(3),
            grid=np.array((1, 1, 14., 8.)),
        )
        self.patch = kernel.Patch(self.area, 178.47, 178.78, .023)
        self.volume = Obj(scale=1, ny=400, base=0.)

    def _columns(self, blocked=(), missing=None):
        blocked = set(blocked)

        def column(volume, x, z):
            if missing == (x, z):
                return None
            flags = np.ones(volume.ny, dtype=bool)
            if (x, z) in blocked:
                flags[179] = False
            else:
                flags[178] = False
            return flags

        return patch.object(corridor, "column", column)

    def _clear(self, *, blocked=(), missing=None, height=400):
        self.volume.ny = height
        with self._columns(blocked=blocked, missing=missing):
            return kernel.clearance(
                self.mesh, (self.volume,), self.start, self.end,
                3.3, self.patch, lambda: None,
            )

    def test_ground_cell_quantization_is_accepted_with_positive_margin(self):
        margin = self._clear()
        self.assertGreaterEqual(margin, kernel.EPS)

    def test_next_cell_obstacle_is_still_rejected(self):
        with self.assertRaisesRegex(Hold, "1米净空"):
            self._clear(blocked={(0, 0)})

    def test_missing_voxel_is_still_rejected(self):
        with self.assertRaisesRegex(Hold, "1米体素缺失"):
            self._clear(missing=(0, 0))

    def test_insufficient_headroom_is_still_rejected(self):
        with self.assertRaises(Hold):
            self._clear(height=181)

    def test_exact_mesh_obstacle_is_still_removed_after_coarse_pass(self):
        with patch.object(kernel, "intervals", return_value=[(178.47, 178.78), (179.2, 181.5)]):
            with self.assertRaisesRegex(kernel.ClearanceHold, "外扩净空复核"):
                self._clear()

    def test_two_meter_volume_keeps_strict_quantized_ground_rejection(self):
        volume = Obj(scale=2, ny=200, base=0.)

        def column(current, x, z):
            flags = np.ones(current.ny, dtype=bool)
            flags[89] = False
            return flags

        with patch.object(corridor, "column", column):
            with self.assertRaisesRegex(Hold, "2米净空"):
                kernel.clearance(self.mesh, (volume,), self.start, self.end,
                                 3.3, self.patch, lambda: None)

    def test_one_side_column_obstacle_cannot_be_hidden_by_ground_quantization(self):
        with self.assertRaisesRegex(Hold, "1米净空"):
            self._clear(blocked={(0, 0)})

    def test_walk_strip_reuses_ground_quantization(self):
        scene = Obj(scale=1, mesh=self.mesh, allowed=lambda a, b: True)
        with self._columns(), patch.object(foot_strip, "crosses_caution", return_value=False), \
                patch.object(foot_strip, "projected", side_effect=lambda mesh, p: p), \
                patch.object(foot_strip, "dry", return_value=178.6), \
                patch.object(foot_strip, "voxel_bands", return_value=[(179., 400.)]), \
                patch.object(foot_strip, "intervals", return_value=[(178.47, 178.78)]):
            foot_strip.walk_strip(scene, (self.volume,), set(), self.start, self.end)

    def test_walk_strip_keeps_an_existing_raw_clearance(self):
        scene = Obj(scale=1, mesh=self.mesh, allowed=lambda a, b: True)
        with self._columns(), patch.object(foot_strip, "crosses_caution", return_value=False), \
                patch.object(foot_strip, "projected", side_effect=lambda mesh, p: p), \
                patch.object(foot_strip, "dry", return_value=178.6), \
                patch.object(foot_strip, "voxel_bands", return_value=[(178., 400.)]), \
                patch.object(foot_strip, "intervals", return_value=[(178.47, 178.78)]), \
                patch.object(kernel, "quantized_spans",
                             side_effect=AssertionError("raw clearance must not be expanded")):
            foot_strip.walk_strip(scene, (self.volume,), set(), self.start, self.end)

    def test_walk_strip_uses_strict_clearance_boundaries(self):
        scene = Obj(scale=1, mesh=self.mesh, allowed=lambda a, b: True)
        with self._columns(), patch.object(foot_strip, "crosses_caution", return_value=False), \
                patch.object(foot_strip, "projected", side_effect=lambda mesh, p: p), \
                patch.object(foot_strip, "dry", return_value=178.6), \
                patch.object(foot_strip, "voxel_bands", return_value=[(178.5, 181.1)]), \
                patch.object(foot_strip, "intervals", return_value=[]):
            with self.assertRaisesRegex(Hold, "近地净空不足"):
                foot_strip.walk_strip(scene, (self.volume,), set(), self.start, self.end)


if __name__ == "__main__":
    unittest.main()
