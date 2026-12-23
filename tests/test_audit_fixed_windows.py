import unittest

import numpy as np

from tools.spatial.audit_fixed_windows import compare


class FixedWindowTests(unittest.TestCase):
    def run_frames(self, values, times=None):
        rows = [dict(t=i/4 if times is None else times[i], located=True,
                     region="A", frame=str(i)) for i in range(len(values))]
        images = {str(i): np.array([[v, 100, v]], dtype=np.uint8)
                  for i, v in enumerate(values)}
        return compare(rows, images, read=lambda x:x)

    def test_greedy_misses_later_start(self):
        windows, counts = self.run_frames([0, 2, 3, 4])
        self.assertEqual(len(windows), 2)
        self.assertEqual(counts["双侧同时"], (1, 1))
        np.testing.assert_array_equal(windows[1][3], [[1, 1], [2, 2]])

    def test_preceding_step_can_fail_with_valid_anchor(self):
        windows, counts = self.run_frames([3, 1, 5])
        np.testing.assert_array_equal(windows[0][3], [[4, 4], [2, 2]])
        self.assertEqual(counts["左侧"], (0, 0))

    def test_gap_resets_pending(self):
        windows, counts = self.run_frames([1]*5, [0, .25, .601, .951, 1.101])
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0][:3], (3, 5, 500))
        self.assertEqual(counts["双侧同时"], (1, 0))

    def test_overlapping_windows_not_events(self):
        _, counts = self.run_frames([1]*6)
        self.assertEqual(counts["双侧同时"], (4, 0))
