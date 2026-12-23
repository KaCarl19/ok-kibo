"""大地图标出三维网格没有面的地方（主人 2026-12-22：「把没有网格的地方在大地图中标出来给我看，最好是带范围的」）。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from src.kibo import mesh_gaps


class Surface:
    """x 在 40–80 之间没有面（陡坡），其余平地。"""

    def world(self, px, py):
        return px, py

    def hits(self, x, z):
        return () if 40 <= x < 80 else ((100., 0),)


SQUARE = [np.array([[0, 0], [160, 0], [160, 160], [0, 160]], dtype=np.int32)]


class ComputeTest(unittest.TestCase):
    def test_marks_only_the_cells_without_faces_inside_the_boundary(self):
        gaps, origin = mesh_gaps.compute(Surface(), SQUARE, step=8)
        self.assertEqual(origin, (0, 0))
        xs = sorted({origin[0] + i * 8 for _, i in zip(*np.nonzero(gaps))})
        self.assertEqual(xs, [40, 48, 56, 64, 72])

    def test_outside_the_boundary_is_never_marked(self):
        small = [np.array([[96, 0], [160, 0], [160, 160], [96, 160]], dtype=np.int32)]
        gaps, _ = mesh_gaps.compute(Surface(), small, step=8)
        self.assertFalse(gaps.any())

    def test_broken_lookup_counts_as_no_face(self):
        class Broken(Surface):
            def hits(self, x, z):
                raise ValueError("坏数据")
        gaps, _ = mesh_gaps.compute(Broken(), SQUARE, step=8)
        self.assertTrue(gaps.any())


class OverlayTest(unittest.TestCase):
    def test_fill_and_outline(self):
        gaps = np.zeros((9, 9), bool)
        gaps[2:7, 2:7] = True
        image = np.asarray(mesh_gaps.overlay(gaps))
        self.assertEqual(tuple(image[4, 4]), mesh_gaps.FILL)     # 范围里面半透明
        self.assertEqual(tuple(image[2, 4]), mesh_gaps.EDGE)     # 范围边上描一圈
        self.assertEqual(image[0, 0, 3], 0)                     # 有面处透明

    def test_areas_list_each_patch_with_its_size(self):
        gaps = np.zeros((20, 20), bool)
        gaps[1:3, 1:3] = True       # 4 格
        gaps[10:15, 10:16] = True   # 30 格
        found = mesh_gaps.areas(gaps, (100, 200), 8, .25)
        self.assertEqual(len(found), 2)
        big = max(found, key=lambda a: a["m2"])
        self.assertAlmostEqual(big["m2"], 30 * (8 * .25) ** 2)
        self.assertEqual(big["box"], (100 + 10 * 8, 200 + 10 * 8, 100 + 16 * 8, 200 + 15 * 8))


class CacheTest(unittest.TestCase):
    def test_second_load_reads_the_cache(self):
        with tempfile.TemporaryDirectory() as root:
            calls = []

            def compute(surface, polygons, step):
                calls.append(step)
                return np.ones((2, 3), bool), (8, 16)

            with patch.object(mesh_gaps, "ROOT", Path(root)), \
                    patch.object(mesh_gaps, "_surface", lambda region: Surface()), \
                    patch.object(mesh_gaps, "_boundary", lambda region: SQUARE), \
                    patch.object(mesh_gaps, "compute", compute):
                first = mesh_gaps.load("xysg")
                second = mesh_gaps.load("xysg")
            self.assertEqual(calls, [mesh_gaps.STEP])
            self.assertEqual(second[1:], ((8, 16), mesh_gaps.STEP))
            self.assertTrue(np.array_equal(first[0], second[0]))

    def test_without_mesh_or_boundary_there_is_no_layer(self):
        with tempfile.TemporaryDirectory() as root, patch.object(mesh_gaps, "ROOT", Path(root)):
            with patch.object(mesh_gaps, "_surface", lambda region: None), \
                    patch.object(mesh_gaps, "_boundary", lambda region: SQUARE):
                self.assertIsNone(mesh_gaps.load("xysg"))
            with patch.object(mesh_gaps, "_surface", lambda region: Surface()), \
                    patch.object(mesh_gaps, "_boundary", lambda region: []):
                self.assertIsNone(mesh_gaps.load("xysg"))

    def test_damaged_cache_is_rebuilt(self):
        # 审查 2026-12-22：空的或截断的缓存会抛 EOFError / BadZipFile，原来只接 OSError 等，图层就一直出不来
        with tempfile.TemporaryDirectory() as root, \
                patch.object(mesh_gaps, "ROOT", Path(root)), \
                patch.object(mesh_gaps, "_surface", lambda region: Surface()), \
                patch.object(mesh_gaps, "_boundary", lambda region: SQUARE):
            path = mesh_gaps.cache_file("xysg")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
            gaps, origin, step = mesh_gaps.load("xysg")
        self.assertTrue(gaps.any())

    def test_cached_only_lookup_does_not_compute(self):
        with tempfile.TemporaryDirectory() as root, patch.object(mesh_gaps, "ROOT", Path(root)):
            self.assertIsNone(mesh_gaps.load("xysg", build=False))


if __name__ == "__main__":
    unittest.main()
