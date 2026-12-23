import unittest

from src.kibo.progress_shadow import TargetProgress


class TargetProgressTests(unittest.TestCase):
    def test_distance_progress_then_stall(self):
        tracker = TargetProgress(stall_after_s=10, improvement_epsilon_m=1)
        self.assertEqual(tracker.observe(100, now=0).status, "initial")
        self.assertEqual(tracker.observe(98, now=2).status, "progress")
        self.assertEqual(tracker.observe(98.5, now=5).status, "holding")
        self.assertEqual(tracker.observe(99, now=12).status, "stalled")

    def test_zero_timestamp_stall_uses_zero_as_anchor(self):
        tracker = TargetProgress(stall_after_s=2)
        tracker.observe(10, now=0)
        self.assertEqual(tracker.observe(10, now=2).status, "stalled")

    def test_point_movement_counts_as_progress(self):
        tracker = TargetProgress(stall_after_s=4, movement_epsilon_m=1)
        self.assertEqual(tracker.observe((0, 0), now=1).status, "initial")
        self.assertEqual(tracker.observe((0.5, 0.5), now=3).status, "holding")
        self.assertEqual(tracker.observe((2, 0), now=4).status, "progress")
        self.assertEqual(tracker.observe((2, 0), now=9).status, "stalled")

    def test_generation_change_resets_previous_target(self):
        tracker = TargetProgress(stall_after_s=5)
        tracker.observe(100, now=0, generation=1)
        result = tracker.observe(100, now=1, generation=2)
        self.assertEqual(result.status, "initial")
        self.assertEqual(result.generation, 2)
        self.assertEqual(tracker.state.samples, 1)

    def test_reset_clears_cancel_and_state(self):
        tracker = TargetProgress()
        tracker.observe(10, now=0)
        tracker.cancel(now=1)
        self.assertEqual(tracker.observe(10, now=2).status, "cancelled")
        result = tracker.reset(generation=3, now=3)
        self.assertEqual(result.status, "reset")
        self.assertEqual(tracker.observe(10, now=4, generation=3).status, "initial")

    def test_invalid_inputs_fail_closed(self):
        tracker = TargetProgress()
        for sample in (-1, float("nan"), (1, 2, 3), (1, float("inf")), "12"):
            with self.assertRaises((ValueError, TypeError)):
                tracker.observe(sample, now=0)
        tracker.observe(10, now=5)
        with self.assertRaises(ValueError):
            tracker.observe(9, now=4)
        with self.assertRaises(ValueError):
            tracker.observe(9, now=6, generation=-1)

    def test_clock_is_injected(self):
        clock = iter((2.0, 4.0))
        tracker = TargetProgress(stall_after_s=5, clock=lambda: next(clock))
        self.assertEqual(tracker.observe(4).status, "initial")
        self.assertEqual(tracker.observe(4).status, "holding")


if __name__ == "__main__":
    unittest.main()
