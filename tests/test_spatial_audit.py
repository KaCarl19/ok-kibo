import unittest

import numpy as np

from tools.spatial.audit_probes import ranks, rho, score, timing, video_support
from tools.spatial.bench_dav2_gpu import deviation, resized_shape
from tools.spatial.turn_candidates import select


class AuditTests(unittest.TestCase):
    def test_turn_rejects_jitter_and_edges(self):
        for rates in ([2.]*60, [3., -3.]*30, [3.]*3 + [0.]*57):
            self.assertEqual(select(rates), [])
        self.assertEqual(select([0.] + [-3.]*3 + [0.]*56), [(0, 4)])

    def test_turn_spacing_and_limit(self):
        sparse = [0., 3., 0., 3., 0., 3.] + [0.]*54
        self.assertFalse(select(sparse))
        self.assertEqual(select(sparse, sparse=True), [(0, 4)])
        clips = select([3.]*300, limit=2)
        self.assertEqual(len(clips), 2)
        self.assertGreaterEqual(clips[1][0] - clips[0][0], 6)

    def test_video_support(self):
        self.assertEqual(video_support([dict(frames=180, turning_frames=t) for t in (1, 0, 2)]), (534, 3))
        with self.assertRaises(ValueError):
            video_support([dict(frames=3, turning_frames=2)])

    def test_gpu_shape(self):
        self.assertEqual(resized_shape(1080, 1920), (518, 924))
        self.assertEqual(resized_shape(1920, 1080), (924, 518))
        with self.assertRaises(ValueError):
            resized_shape(0, 1)

    def test_deviation(self):
        ref = np.array([[1., 3.]])
        mask = np.array([[True, False]])
        self.assertEqual(deviation(ref, ref+1, mask), (.5, .5))
        for bad in (ref * np.nan, ref[:, :1]):
            with self.assertRaises(ValueError):
                deviation(ref, bad, mask)

    def test_ties(self):
        self.assertEqual(ranks([2, 1, 2]), [2.5, 1, 2.5])
        self.assertIsNone(rho([(1, 2), (1, 3)]))

    def test_group_reversal(self):
        index = {i: dict(run=i//5, held_s=i, ref_m=i) for i in range(10)}
        rows = [dict(file=i, ref_m=i, kind="depth", v=10*(i//5)-i%5) for i in index]
        n, pooled, runs, within = score(index, rows, "v")
        self.assertGreater(pooled, 0)
        self.assertEqual((n, runs, within), (10, 2, -1))
        for bad in (rows[:-1], rows + rows[:1], [dict(rows[0], ref_m=99)] + rows[1:]):
            with self.assertRaises(ValueError):
                score(index, bad, "v")

    def test_pairing(self):
        frame = '{"probe_frame":"a","t":1}'
        result = '{"probe_result":"下探已触地","held_seconds":2,"t":3.5}'
        self.assertEqual(list(timing([frame, result, result])), [("a", 2, .5)])
        self.assertFalse(list(timing([frame, "{", result])))
