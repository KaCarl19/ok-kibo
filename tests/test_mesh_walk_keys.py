import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from src.kibo.patrol_mesh import apc_hud as hud, apc_observer as observer
from src.kibo.patrol_mesh.apc_flight import Hold


def make(height=1080, skip=None, noise=False, twin=False):
    width = round(height*16/9)
    frame = np.zeros((height, width, 3), np.uint8)
    y = round(height*.9685)
    def letter(dx, x1, x2, y1=-9, y2=2):
        x = round(width-height*dx)
        frame[y+round(y1*height/1080):y+round(y2*height/1080),
              x+round(x1*height/1080):x+round(x2*height/1080)] = 246
    if skip != "shift":
        for start in (-15, -7, 1, 9):
            letter(.342, start, start+6)
    if skip != "q":
        letter(.256, -5, 5)
    if skip != "e":
        letter(.165, -3, 4)
    if twin:
        letter(.256, 11, 18)
    if noise:
        letter(.256, -16, -11, -14, -9)
        letter(.256, 16, 20, 4, 9)
    return frame


class Walking(unittest.TestCase):
    def test_noisy_q_and_scale(self):
        for height in (720, 900, 1080, 1440, 2160):
            with self.subTest(height=height):
                self.assertTrue(hud.foot_keycaps(make(height, noise=True)))

    def test_reject_missing_or_duplicate_and_flight(self):
        for key in ("shift", "q", "e"):
            self.assertFalse(hud.foot_keycaps(make(skip=key)))
        self.assertFalse(hud.foot_keycaps(make(twin=True)))
        self.assertFalse(hud.foot_keycaps(make(540)))
        with patch.object(hud, "detect_flight_keycaps", return_value=True):
            self.assertFalse(hud.foot_keycaps(make()))
        frame = make()
        cv2.rectangle(frame, (1686, 1034), (1696, 1041), (255,)*3, -1)
        self.assertFalse(hud.foot_keycaps(frame))

    def test_evidence_requires_same_frame_text_and_no_conflict(self):
        frame = make(noise=True)
        with patch.object(observer, "detect_mount_state", return_value=None):
            self.assertEqual(observer.pose(frame, lambda _: ""), (None, None))
            self.assertEqual(observer.pose(frame, lambda _: "开启骑乘轮盘"), (False, "步行提示"))
            self.assertEqual(observer.pose(make(skip="q"), lambda _: "开启骑乘轮盘"), (None, None))
            for text in ("起飞", "退出骑乘", "开启骑乘轮盘降低高度", "设置开启骑乘"):
                with self.assertRaises(Hold):
                    observer.pose(frame, lambda _: text)
        with patch.object(observer, "detect_mount_state", return_value=SimpleNamespace(mounted=True)):
            with self.assertRaises(Hold):
                observer.pose(frame, lambda _: "骑乘轮盘")
