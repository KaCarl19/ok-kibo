from collections import Counter
import unittest

from tools.spatial.audit_obstacles import angle, clusters, pairs, window


class ObstacleAuditTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(t=t, frame=t, located=True, region="A", heading=359, mounted=True)
                     for t in range(180)]

    def match(self, times):
        return list(pairs(self.rows, times, Counter()))

    def test_cluster_and_prior_recovery(self):
        self.assertEqual(clusters([21, 11, 1, 32]), [[1, 11, 21], [32]])
        self.assertEqual(len(self.match([80, 95])), 1)
        self.assertFalse(self.match([5]))
        self.assertFalse(self.match([]))

    def test_rejections_count_once_per_event(self):
        self.rows[74]["heading"] = 90
        self.rows[75]["heading"] = 80
        self.rows[64]["heading"] = None
        counts = Counter()
        self.assertFalse(list(pairs(self.rows, [80], counts)))
        self.assertEqual(counts, Counter({"window": 1, "both": 1, "any:turn": 1,
                                          "any:heading": 1, "set:heading+turn": 1}))

    def test_gap_relaxation_still_requires_control(self):
        rows = [r for r in self.rows if 62 <= r["t"] < 78 and r["t"] not in (73, 74, 75)]
        counts = Counter()
        self.assertFalse(list(pairs(rows, [80], counts)))
        self.assertEqual(counts["set:gap"], 1)
        relaxed = Counter()
        self.assertFalse(list(pairs(rows, [80], relaxed, max_gap=4)))
        self.assertEqual(relaxed["no_control"], 1)

    def test_no_reuse_or_overlap(self):
        triples = self.match([60, 120])
        self.assertEqual(len(triples), 2)
        ids = [row["frame"] for triple in triples for part in triple for row in part]
        self.assertEqual(len(ids), len(set(ids)))
        for _, _, control in triples:
            self.assertTrue(all(abs(row["t"] - t) >= 30 for row in control for t in (60, 120)))

    def test_missing_location_and_turn(self):
        self.assertEqual(angle(359, 1), 2)
        for change in (dict(located=False), dict(region="B"), dict(heading=70), dict(frame=None)):
            rows = [dict(r) for r in self.rows]
            rows[44].update(change)
            self.assertIsNone(window(rows, list(range(180)), 42))
