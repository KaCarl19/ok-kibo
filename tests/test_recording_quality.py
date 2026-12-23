import unittest

import numpy as np

from tools.spatial.recording_quality import inspect


class QualityTests(unittest.TestCase):
    def run_pair(self, reader):
        frames = [dict(t=t, region="A", located=True, flags={"frame":n})
                  for t, n in ((.1, "a"), (.3, "b"))]
        events = [(.15, "one", 1), (.16, "two", 1), (.35, "three", 1)]
        return inspect(frames, events, {"a":1, "b":2}, read=reader)

    def test_shared_file_and_repeat_pixels_are_independent(self):
        calls = []
        def read(i):
            calls.append(i)
            return np.arange(12, dtype=np.uint8).reshape(2, 2, 3)
        stats, actions, hashes = self.run_pair(read)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(stats["shared_files"], 1)
        self.assertEqual(stats["duplicate_pixels"], 1)
        self.assertEqual(len(hashes), 1)
        self.assertEqual(len(actions), 3)

    def test_bad_and_solid_not_usable(self):
        stats, actions, hashes = self.run_pair(
            lambda i: None if i == 1 else np.full((2, 2, 3), [20, 40, 55], dtype=np.uint8))
        self.assertEqual(stats["matches"], 3)
        self.assertEqual(stats["bad_file"], 1)
        self.assertEqual(stats["solid"], 1)
        self.assertFalse(actions)
        self.assertFalse(hashes)
