import unittest
from tools.spatial.audit_press_ids import press_risks, summarize, compare_periods, paired_counts


class PressIdTests(unittest.TestCase):
    def test_periods_share_one_press(self):
        samples = [dict(t=t, located=True, region="x", frame=str(t)) for t in (0, .5, .55)]
        keys = dict(events=[(.03, "a", 1), (.046, "a", 0)], mouse=[(0,), (.6,)])
        for p, c in paired_counts(compare_periods(samples, keys, {"0"})):
            self.assertEqual((c["paired"], c["misses"]), (1, max(0, p - 16)))

    def test_unknown_excluded_across_all_periods(self):
        groups = {1: {0: ["seen"], 1: ["released"]},
                  2: {0: ["seen", "unknown"], 1: ["released", "seen"]}}
        a, b = dict(paired_counts(groups)).values()
        self.assertEqual((a["paired"], b["paired"], b["lower"], b["upper"]), (1, 1, 1, 2))

    def test_reject_incomparable(self):
        with self.assertRaises(ValueError):
            compare_periods([], {}, set(), (31,))
        with self.assertRaises(ValueError):
            list(paired_counts({1: {}, 2: {0: ["seen", "seen"]}}))

    def risks(self, events, region="x"):
        samples = [dict(t=t, located=True, region=r, frame=str(t))
                   for t, r in [(0, "x"), (.5, "x"), (.53, region)]]
        return press_risks(samples, dict(events=events, mouse=[(0,), (.6,)]), {"0"})

    def test_one_identity_for_many_phases(self):
        rows = self.risks([(.05, "a", 1), (.051, "a", 0)])
        self.assertEqual(rows[0].count("released"), 24)
        self.assertEqual(summarize(rows)["affected"], 1)

    def test_same_ms_different_ids(self):
        rows = self.risks([(.05, "a", 1), (.05, "a", 0), (.05, "a", 1), (.2, "a", 0)])
        self.assertEqual(set(rows), {0, 2})
        self.assertEqual(summarize(rows)["always"], 1)
        self.assertEqual(rows[2].count("seen"), 25)

    def test_multiple_causes_for_one_press(self):
        rows = self.risks([(.05, "a", 1), (.099, "a", 0), (.1, "a", 1), (.104, "a", 0)])
        summary = summarize(rows)
        self.assertEqual((summary["affected"], summary["both"]), (1, 1))
        self.assertEqual(rows[2].count("repress"), 4)

    def test_censored_is_not_missed(self):
        rows = self.risks([(.5, "a", 1), (.51, "a", 0)], "y")
        self.assertEqual(rows[0].count("unknown"), 24)
        self.assertEqual(summarize(rows)["affected"], 0)
