import unittest

from tools.spatial.audit_jitter import aggregate, compare


class JitterTests(unittest.TestCase):
    def evaluate(self, events, region="a"):
        samples = [dict(t=t, located=True, region=r, frame=str(t))
                   for t, r in [(0, "a"), (.5, "a"), (.53, region)]]
        return compare(samples, dict(events=events, mouse=[(0,), (.6,)]), {"0"})

    def test_exactly_sixteen_ms_hold(self):
        rows = self.evaluate([(.1, "a", 1), (.116, "a", 0)])
        for d, c in aggregate(rows):
            self.assertEqual(c["missed"], d)
            self.assertEqual(c["affected"], int(d > 0))

    def test_exactly_sixteen_ms_release(self):
        rows = self.evaluate([(.05, "a", 1), (.1, "a", 0), (.116, "a", 1), (.3, "a", 0)])
        for d, group in rows.items():
            self.assertEqual(group[2].count("repress"), d)

    def test_same_denominator_for_censored_event(self):
        rows = self.evaluate([(.48, "a", 1), (.6, "a", 0)], "b")
        self.assertNotIn("unknown", rows[0][0])
        self.assertIn("unknown", rows[14][0])
        self.assertTrue(all(c["paired"] == 0 for _, c in aggregate(rows)))

    def test_guard(self):
        with self.assertRaises(ValueError):
            compare([], {}, set(), (15,))
