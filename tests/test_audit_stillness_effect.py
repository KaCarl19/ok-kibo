import unittest

import numpy as np

from tools.spatial.audit_stillness_effect import Contrast, coverage, merge
from tools.spatial.audit_windows import classify


class EffectTests(unittest.TestCase):
    def test_overlap_not_adjacency(self):
        self.assertEqual(merge([(5, 7), (1, 3), (3, 4), (2, 2)]), [(1, 4), (5, 7)])
        self.assertEqual(merge([]), [])

    def test_new_frames_and_gap(self):
        values = [0, 2, 3, 4, 4, 4, 4]
        rows = [dict(t=t, region="A", located=True, frame=str(i))
                for i, t in enumerate([0, .25, .5, .75, 1.2, 1.45, 1.7])]
        images = {str(i): np.array([[v, 0, v]], np.uint8) for i, v in enumerate(values)}
        old, new, count = coverage(rows, images, read=lambda x:x)
        self.assertEqual(count, 2)
        self.assertEqual(new-old, {"1", "2", "3"})
        self.assertEqual(old, {"4", "5", "6"})

    def test_no_phase_shift(self):
        c = Contrast({"a"})
        for name, start in zip("abcd", [0, 250, 251, 300]):
            c(name, start, start+250, set(), set(), [])
        self.assertEqual(c.groups["全部"].groups[30].counts["windows"], 2)
        self.assertEqual(c.groups["保留"].groups[30].counts["windows"], 1)
        self.assertEqual(c.last, 501)

    def test_start_only_and_incomplete_tail(self):
        samples = [dict(t=t, located=True, region="A", frame=name)
                   for name, t in zip("abcd", [0, .12, .25, .34])]
        keys = dict(mouse=[[0], [.5]], events=[[.1, "x", 1], [.2, "x", 0]])
        c = Contrast({"b"})
        classify(samples, keys, set("abcd"), margin=0, named_score=c)
        self.assertEqual(c.groups["保留"].groups[30].counts["hidden_press_windows"], 1)
        self.assertEqual(c.groups["全部"].groups[0].counts["windows"], 1)
