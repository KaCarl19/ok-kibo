import unittest

import numpy as np

from src.tasks.KiboRouteTask import KiboRouteTask


class BossBarTest(unittest.TestCase):
    def test_red_bar_detected(self):
        frame = np.full((360, 640, 3), 90, np.uint8)
        frame[32, 185:440] = (110, 120, 230)  # BGR：偏红的血条
        self.assertTrue(KiboRouteTask._boss_bar(frame))

    def test_plain_sky_not_combat(self):
        frame = np.full((360, 640, 3), 200, np.uint8)
        self.assertFalse(KiboRouteTask._boss_bar(frame))
        frame[32, 185:250] = (110, 120, 230)  # 零散红色（如落日）不够长
        self.assertFalse(KiboRouteTask._boss_bar(frame))
        self.assertFalse(KiboRouteTask._boss_bar(None))


if __name__ == "__main__":
    unittest.main()
