import unittest

import numpy as np

from src.kibo.badge_probe import probe_badges


def frame_with_badges(*boxes, value=(230, 50, 220)):
    frame = np.zeros((90, 160, 3), dtype=np.uint8)
    for x, y, width, height in boxes:
        frame[y:y + height, x:x + width] = value
    return frame


class BadgeProbeTests(unittest.TestCase):
    def test_detects_chromatic_candidate_and_returns_observation(self):
        hits = probe_badges(frame_with_badges((30, 20, 8, 8)), generation=3, frame_id="f3")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].observation.generation, 3)
        self.assertEqual(hits[0].observation.frame_id, "f3")
        self.assertEqual(hits[0].observation.status, "candidate")
        self.assertFalse(hits[0].observation.feature_id == "")

    def test_rejects_empty_non_16_9_and_low_contrast(self):
        self.assertEqual(probe_badges(None), ())
        self.assertEqual(probe_badges(np.zeros((100, 100, 3), dtype=np.uint8)), ())
        self.assertEqual(probe_badges(np.full((90, 160, 3), 220, dtype=np.uint8)), ())

    def test_rejects_bad_parameters(self):
        frame = frame_with_badges((30, 20, 8, 8))
        self.assertEqual(probe_badges(frame, generation=-1), ())
        self.assertEqual(probe_badges(frame, threshold=1.2), ())
        self.assertEqual(probe_badges(frame, threshold=float("nan")), ())

    def test_overlapping_components_are_deduplicated(self):
        frame = frame_with_badges((30, 20, 8, 8), (31, 21, 8, 8))
        hits = probe_badges(frame)
        self.assertEqual(len(hits), 1)

    def test_bright_white_background_has_no_chromatic_candidate(self):
        frame = np.full((90, 160, 3), 240, dtype=np.uint8)
        frame[20:28, 30:38] = (240, 240, 240)
        self.assertEqual(probe_badges(frame), ())


if __name__ == "__main__":
    unittest.main()
