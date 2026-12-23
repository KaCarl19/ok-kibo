import unittest
from unittest.mock import patch

import numpy as np

from src.kibo.absorb_diagnostics import AbsorbDiagnostics


class AbsorbDiagnosticsTests(unittest.TestCase):
    def test_off_mode_does_no_probe_or_publish(self):
        diagnostics = AbsorbDiagnostics(mode="off")
        with patch("src.kibo.absorb_diagnostics.probe_badges") as probe:
            self.assertEqual(diagnostics.observe_frame(np.zeros((108, 192, 3), dtype=np.uint8)), ())
        probe.assert_not_called()
        self.assertEqual(diagnostics.snapshot(), ())

    def test_shadow_mode_collects_screen_and_progress_only_as_observations(self):
        diagnostics = AbsorbDiagnostics(mode="shadow", clock=lambda: 0.0)
        frame = np.zeros((108, 192, 3), dtype=np.uint8)
        frame[10:40, 10:60] = 180
        observations = diagnostics.observe_frame(frame, generation=2, frame_id="f2")
        progress = diagnostics.observe_progress((1.0, 2.0), generation=2, frame_id="f2")
        self.assertTrue(observations)
        self.assertIsNotNone(progress)
        self.assertTrue(all(item.generation == 2 for item in diagnostics.snapshot()))
        self.assertTrue(all(item.feature_id != "badge_probe" for item in observations))

    def test_invalid_config_is_fail_closed(self):
        diagnostics = AbsorbDiagnostics.from_config({"旁路诊断模式": "unexpected"})
        self.assertFalse(diagnostics.enabled)
        self.assertEqual(diagnostics.snapshot(), ())

    def test_progress_cancellation_remains_diagnostic(self):
        diagnostics = AbsorbDiagnostics(mode="diagnostic", clock=lambda: 0.0)
        diagnostics.reset_progress(generation=3)
        first = diagnostics.observe_progress(1.0, generation=3)
        self.assertEqual(first.status, "initial")
        cancelled = diagnostics.cancel_progress(now=0.0, frame_id="cancel")
        self.assertEqual(cancelled.status, "cancelled")
        after = diagnostics.observe_progress(1.0, generation=3, frame_id="after")
        self.assertEqual(after.status, "cancelled")
        self.assertFalse(any(item.status == "recovery" for item in diagnostics.snapshot()))


if __name__ == "__main__":
    unittest.main()
