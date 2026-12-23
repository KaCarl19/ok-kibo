import unittest

from tools.spatial.audit_cadence import Cadence, PhaseSweep, sample_counts


class CadenceTests(unittest.TestCase):
    def test_tail_is_not_a_periodic_sample(self):
        sweep = PhaseSweep()
        sweep(100, 600, set(), {"a"}, [(.600, "a", 1)])
        self.assertEqual(sweep.groups[0]["periodic_miss"], 0)
        for c in sweep.groups[1:]:
            self.assertEqual((c["periodic_miss"], c["tail_gain"]), (1, 1))

    def test_phase_relative_to_start(self):
        sweep = PhaseSweep()
        sweep(11, 511, set(), set(), [(.060, "a", 1), (.061, "a", 0)])
        self.assertEqual([i for i, c in enumerate(sweep.groups) if c["seen"]], [24])

    def test_same_ms_tap_by_key(self):
        sweep = PhaseSweep()
        sweep(0, 500, {"b"}, {"a"}, [(.05, "a", 1), (.05, "b", 0),
                                     (.0501, "a", 0), (.0502, "a", 1)])
        for c in sweep.groups:
            self.assertEqual((c["same_ms_tap"], c["periodic_miss"], c["press"]), (1, 1, 2))

    def test_invalid_phase(self):
        for phase in (-1, 25, 0.5):
            with self.assertRaises(ValueError):
                sample_counts(0, 500, set(), set(), [], 25, phase)

    def test_short_press_around_boundary(self):
        events = [(.10, "a", 1), (.101, "a", 0)]
        self.assertEqual(sample_counts(0, 500, set(), set(), events, 100)["seen"], 1)
        self.assertEqual(sample_counts(0, 500, set(), set(), events, 250)["released"], 1)

    def test_repress_and_release_are_exclusive(self):
        events = [(.01, "a", 0), (.02, "a", 1), (.03, "a", 0), (.04, "a", 1)]
        c = sample_counts(0, 500, {"a"}, {"a"}, events, 50)
        self.assertEqual((c["press"], c["released"], c["repress"], c["seen"]), (2, 1, 1, 0))

    def test_partial_miss_and_equal_timestamp(self):
        events = [(0, "a", 1), (0, "a", 0), (.05, "a", 1), (.5, "b", 1)]
        c = sample_counts(0, 500, set(), {"a", "b"}, events, 100)
        self.assertEqual((c["seen"], c["released"], c["miss_windows"]), (2, 1, 1))

    def test_disjoint_and_fixed_margin(self):
        c = Cadence()
        for start, offset in ((0, 29), (500, 30), (501, 30)):
            c(start, start+500, set(), {"a"}, [((start+offset)/1000, "a", 1)])
        for (margin, _), counts in c.groups.items():
            self.assertEqual(counts["windows"], 1 if margin else 2)
            self.assertEqual(counts["press"], counts["windows"])

    def test_reject_invalid(self):
        for events, step in (([], 33), ([(.51, "a", 1)], 50), ([(0, "a", 0)], 50),
                             ([(.2, "a", 1)], 50)):
            with self.assertRaises(ValueError):
                sample_counts(0, 500, set(), set(), events, step)
