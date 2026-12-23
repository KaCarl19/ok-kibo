import unittest

from src.kibo.absorb_runtime import AbsorbRuntime
from src.kibo.contracts import AbsorbObservation


class AbsorbRuntimeTests(unittest.TestCase):
    def test_default_is_off_and_drops_observation(self):
        runtime = AbsorbRuntime()
        self.assertFalse(runtime.enabled("badge_probe"))
        observation = AbsorbObservation("badge_probe", 1, "candidate", 0.5)
        self.assertIsNone(runtime.publish(observation))
        self.assertEqual(runtime.snapshot(), ())

    def test_shadow_mode_accepts_current_generation_only(self):
        runtime = AbsorbRuntime({"badge_probe": "shadow"})
        first = runtime.publish_fields("badge_probe", 2, "candidate", 0.8, frame_id="f2")
        stale = runtime.publish_fields("badge_probe", 1, "candidate", 0.9, frame_id="f1")
        same = runtime.publish_fields("badge_probe", 2, "confirmed", 0.95, frame_id="f2b")
        self.assertEqual(first.status, "candidate")
        self.assertIsNone(stale)
        self.assertEqual(same.status, "confirmed")
        self.assertEqual(runtime.latest("badge_probe").frame_id, "f2b")

    def test_history_is_bounded_and_clearable(self):
        runtime = AbsorbRuntime({"stall_progress": "diagnostic"}, max_observations=2)
        for generation in range(4):
            runtime.publish_fields("stall_progress", generation, "sample")
        self.assertEqual([item.generation for item in runtime.snapshot()], [2, 3])
        runtime.clear()
        self.assertEqual(runtime.snapshot(), ())
        self.assertIsNone(runtime.latest("stall_progress"))

    def test_unknown_and_bad_configuration_fail_closed(self):
        with self.assertRaises(KeyError):
            AbsorbRuntime({"unknown": "shadow"})
        runtime = AbsorbRuntime({"loading_shadow": "diagnostic"})
        with self.assertRaises(KeyError):
            runtime.latest("unknown")
        with self.assertRaises(ValueError):
            AbsorbRuntime(max_observations=0)


if __name__ == "__main__":
    unittest.main()
