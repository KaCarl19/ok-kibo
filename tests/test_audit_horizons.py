import unittest

from tools.spatial.audit_horizons import PrefixComparison


class HorizonTests(unittest.TestCase):
    def test_same_early_group_not_same_endpoint(self):
        c = PrefixComparison()
        c(0, 500, set(), {"b"}, [(.100, "a", 1), (.250, "a", 0), (.5, "b", 1)])
        for h, hidden in ((100, 0), (250, 1), (500, 0)):
            counts = c.groups[30, h, True].counts
            self.assertEqual(counts["missed_press_windows"], 1)
            self.assertEqual(counts["hidden_press_windows"], hidden)

    def test_new_press_late_only(self):
        c = PrefixComparison()
        c(0, 500, set(), set(), [(.101, "a", 1), (.15, "a", 0)])
        for h in c.horizons:
            self.assertEqual(c.groups[30, h, True].counts["windows"], 0)
            self.assertEqual(c.groups[30, h, False].counts["windows"], 1)
        self.assertEqual(c.groups[30, 250, False].counts["hidden_press_windows"], 1)

    def test_shared_endpoint_skipped_even_when_first_filtered(self):
        c = PrefixComparison()
        for start in (0, 500, 501):
            c(start, start+500, set(), {"a"}, [((start+(29 if start==0 else 30))/1000, "a", 1)])
        for h in c.horizons:
            self.assertEqual(c.groups[0, h, False].counts["windows"], 2)
            self.assertEqual(c.groups[30, h, True].counts["windows"], 1)

    def test_carry_hold_and_equal_time_edges(self):
        c = PrefixComparison()
        c(0, 500, {"a"}, {"a"}, [(.1, "a", 0), (.1, "a", 1)])
        c(501, 1001, {"a"}, {"a"}, [])
        self.assertEqual(c.groups[0, 100, True].counts["hidden_repress_only"], 1)
        self.assertEqual(c.groups[0, 500, False].counts["missed_press_windows"], 1)

    def test_invalid_span_and_endpoint(self):
        for stop, events in ((499, []), (500, [(.501, "a", 1)]), (500, [(.1, "a", 1)])):
            with self.assertRaises(ValueError):
                PrefixComparison()(0, stop, set(), set(), events)
