import unittest

from tools.spatial.audit_recordings import audit, fingerprint, timeline


def frame(t, name="a", region="A"):
    return dict(t=t, located=True, region=region, flags={"frame":name})


class RecordingTests(unittest.TestCase):
    def test_no_future_or_too_close(self):
        events = [(1, "x", 1)]
        for t in (.971, 1, 1.001):
            self.assertEqual(audit([frame(t)], events, {"a"})["no_prior"], 1)
        rows = [frame(.75), frame(.98, "b")]
        counts = audit(rows, events, {"a", "b"})
        self.assertEqual(counts["within_250"], 1)
        self.assertEqual(counts["within_100"], 0)

    def test_boundaries_in_margin(self):
        for change in (dict(loading=True), dict(located=False), frame(.99, "b", "B")):
            rows = [frame(.9), dict(change, t=.99)]
            self.assertEqual(audit(rows, [(1, "x", 1)], {"a", "b"})["no_prior"], 1)

    def test_ambiguous_and_invalid(self):
        events = [(1, "x", 1), (1.1, "x", 1), (1.2, "x", 0)]
        counts = audit([frame(.8), frame(.9)], events, {"a"})
        self.assertEqual(counts["invalid_edge"], 1)
        self.assertEqual(counts["missing_or_ambiguous"], 2)
        self.assertEqual(counts["unclosed"], 0)
        self.assertEqual(counts["press"], 1)

    def test_reject_clock_errors(self):
        for times in ([.2,.1], [float("nan")], [-1]):
            with self.assertRaises(ValueError):
                timeline(times)

    def test_deduplicate(self):
        self.assertEqual(fingerprint([dict(a=1,b=2)], []), fingerprint([dict(b=2,a=1)], []))
        self.assertNotEqual(fingerprint([], []), fingerprint([], [(1,"x",1)]))
