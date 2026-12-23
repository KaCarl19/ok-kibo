import unittest

from tools.spatial.audit_delayed import audit, tail_outcome


class DelayTests(unittest.TestCase):
    def test_recording_clock_preserves_absolute_ticks(self):
        samples = [dict(t=t, located=True, region="a", frame=str(t))
                   for t in (0, .5, .511, 1.011, 1.05)]
        keys = dict(events=[(.05, "a", 1), (.051, "a", 0),
                            (.561, "a", 1), (.562, "a", 0)], mouse=[(0,), (1.1,)])
        images = {"0", "0.511"}
        local = list(audit(samples, keys, images))
        fixed = list(audit(samples, keys, images, recording_clock=True))
        self.assertEqual(local[0]["on_time"], 2)
        for phase, row in enumerate(fixed):
            self.assertEqual((row["windows"], row["press"]), (2, 2))
            self.assertEqual(row["on_time"], int(phase in (0, 11)))
        self.assertEqual(sum(r["missed"] for r in fixed), sum(r["missed"] for r in local))

    def test_recording_clock_wraps_and_checks_next_tick(self):
        samples = [dict(t=t, located=True, region="a", frame=str(t))
                   for t in (.024, .524, .55)]
        keys = dict(events=[(.524, "b", 1), (.526, "b", 0)], mouse=[(0,), (.6,)])
        fixed = list(audit(samples, keys, {"0.024"}, recording_clock=True))
        self.assertEqual(fixed[24]["on_time"], 1)
        self.assertEqual(fixed[0]["late"], 1)
        self.assertEqual(fixed[1]["missed"], 1)

    def test_original_press_does_not_survive_repress(self):
        row = tail_outcome(0, 500, set(), {"a", "b"}, [(.499, "a", 1), (.5, "b", 1)],
                           12, [(.512, "a", 0), (.512, "a", 1)])
        self.assertEqual((row["late"], row["missed"]), (1, 1))

    def test_prior_hold_is_not_late(self):
        row = tail_outcome(0, 500, {"a"}, {"a"}, [(.49, "a", 0), (.5, "a", 1)], 1, [])
        self.assertEqual((row["late"], row["missed"]), (0, 1))

    def rows(self, region):
        samples = [dict(t=t, located=True, region=r, frame=str(t))
                   for t, r in [(0, "x"), (.5, "x"), (.53, region)]]
        keys = dict(events=[(.5, "a", 1), (.512, "a", 0)], mouse=[(0,), (.6,)])
        return list(audit(samples, keys, {"0"}))

    def test_phase_specific_next_sample(self):
        rows = self.rows("x")
        self.assertEqual(rows[0]["on_time"], 1)
        self.assertEqual(rows[11]["late"], 1)
        self.assertEqual(rows[12]["missed"], 1)

    def test_region_break_censors_only_pending(self):
        rows = self.rows("y")
        self.assertEqual(rows[0]["unknown"], 0)
        self.assertEqual(rows[1]["unknown"], 1)
        self.assertEqual(rows[24]["missed"], 0)
