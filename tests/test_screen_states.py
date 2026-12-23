import unittest

import numpy as np

from src.kibo.screen_states import observe_screen_states


def _frame():
    height, width = 90, 160
    y, x = np.indices((height, width))
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    pattern = ((x * 7 + y * 13) % 256).astype(np.uint8)
    frame[:] = pattern[..., None]
    return frame


def _paint(frame, box, value=255):
    height, width = frame.shape[:2]
    x0, y0, x1, y1 = (round(v * (width if i % 2 == 0 else height)) for i, v in enumerate(box))
    frame[y0:y1, x0:x1] = value
    frame[y0:y1, x0:x1:2] = 0


class ScreenStatesTests(unittest.TestCase):
    def test_off_mode_does_not_classify(self):
        result = observe_screen_states(_frame(), generation=3, frame_id="f3")
        self.assertEqual([item.status for item in result], ["disabled"] * 3)
        self.assertEqual([item.generation for item in result], [3] * 3)

    def test_visible_regions_are_deterministic(self):
        frame = _frame()
        _paint(frame, (0.0, 0.0, 0.29, 0.34))
        _paint(frame, (0.80, 0.12, 0.995, 0.62))
        frame[18:72, 48:112] = 0
        result = observe_screen_states(frame, mode="shadow", frame_id="f1")
        self.assertEqual(result[0].status, "visible")
        self.assertEqual(result[1].status, "visible")
        self.assertEqual(result[2].status, "occluded")
        self.assertTrue(all(item.confidence is not None for item in result))

    def test_loading_conflict_rejects_map_and_party_claims(self):
        frame = _frame()
        _paint(frame, (0.0, 0.0, 0.29, 0.34))
        _paint(frame, (0.80, 0.12, 0.995, 0.62))
        _paint(frame, (0.30, 0.20, 0.70, 0.80))
        result = observe_screen_states(frame, mode="diagnostic")
        self.assertEqual(result[2].status, "visible")
        self.assertEqual(result[0].status, "conflict")
        self.assertEqual(result[1].status, "conflict")

    def test_empty_low_quality_and_wrong_ratio_reject(self):
        empty = observe_screen_states(np.zeros((90, 160, 3), dtype=np.uint8), mode="shadow")
        self.assertTrue(all(item.status == "rejected" for item in empty))
        wrong = observe_screen_states(np.zeros((100, 100, 3), dtype=np.uint8), mode="shadow")
        self.assertTrue(all(item.detail.endswith("unsupported_aspect_ratio") for item in wrong))
        self.assertTrue(all(item.status == "rejected" for item in observe_screen_states(None, mode="shadow")))

    def test_invalid_box_is_rejected(self):
        result = observe_screen_states(_frame(), mode="shadow", minimap_box=(0.9, 0.1, 0.2, 0.4))
        self.assertEqual(result[0].status, "rejected")
        self.assertIn("invalid_box", result[0].detail)


if __name__ == "__main__":
    unittest.main()
