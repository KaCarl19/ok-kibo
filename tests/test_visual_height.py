import unittest

import cv2
import numpy as np

from src.kibo.visual_height import estimate


class VisualHeightTests(unittest.TestCase):
    def test_flat_ground(self):
        # 在水平平面上按地面坐标采样同一张纹理，两次相机位置相差 v*dt。
        rng = np.random.default_rng(2026)
        texture = rng.integers(0, 256, (1024, 1024), dtype=np.uint8)
        texture = cv2.GaussianBlur(texture, (0, 0), 1.5)
        y, x = np.indices((90, 160), dtype=np.float32)
        for height in (10, 20, 35):
            depth = 120*height/np.maximum(y-44.5, 1)
            gx = (x-79.5)*depth/120
            def render(position):
                return cv2.remap(texture, gx*1.2, (depth+position)*1.2,
                                 cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
            distance = 12*.3
            reading = estimate(render(0), render(distance), distance)
            self.assertIsNotNone(reading, height)
            self.assertLess(abs(reading.meters/height-1), .15)

    def test_textureless(self):
        blank = np.zeros((90, 160), np.uint8)
        self.assertIsNone(estimate(blank, blank, 4))

