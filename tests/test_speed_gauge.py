"""坐骑速度读数：只数叶子图标右边的数字位数（Claude 2026-12-10）。

用画出来的假画面测试（不提交游戏截图）；真实截图在 user_data/mounts/ 里时额外核对一遍。"""
import glob
import unittest

import cv2
import numpy as np

from src.kibo.speed_gauge import SpeedStop, speed_digits, stopped

GREEN = (170, 225, 150)  # BGR，接近游戏里的浅绿色


def frame(text, w=1920, h=1080):
    img = np.full((h, w, 3), (90, 70, 60), np.uint8)
    s = h / 1080
    cx, cy = round(w / 2 + 135 * s), round(795 * s)
    cv2.circle(img, (cx, cy), round(12 * s), GREEN, -1)  # 叶子图标
    if text is not None:
        cv2.putText(img, text, (cx + round(22 * s), cy + round(9 * s)), cv2.FONT_HERSHEY_SIMPLEX,
                    .72 * s, GREEN, max(1, round(2 * s)), cv2.LINE_AA)
    return img


class SpeedDigitsTests(unittest.TestCase):
    def test_counts_digits(self):
        for size in ((1920, 1080), (1280, 720), (2560, 1440)):
            for text, n in (("0", 1), ("7", 1), ("42", 2), ("935", 3), ("1117", 4)):
                self.assertEqual(speed_digits(frame(text, *size)), n, (text, size))

    def test_missing_icon_is_unknown(self):
        img = np.full((1080, 1920, 3), (90, 70, 60), np.uint8)
        self.assertIsNone(speed_digits(img))
        self.assertIsNone(stopped(img))
        self.assertIsNone(speed_digits(None))

    def test_stopped(self):
        self.assertTrue(stopped(frame("0")))
        self.assertFalse(stopped(frame("935")))
        self.assertIsNone(stopped(frame(None)))


class SpeedStopTests(unittest.TestCase):
    def test_needs_motion_then_two_stills(self):
        stop = SpeedStop()
        seq = [("0", 0), ("110", .2), ("935", .5), ("935", .9), ("3", 1.2), ("0", 1.4), ("0", 1.6)]
        hits = [stop.update(frame(t), now) for t, now in seq]
        self.assertEqual(hits, [False, False, False, False, False, False, True])

    def test_hover_zero_without_motion_is_not_landing(self):
        stop = SpeedStop()
        self.assertFalse(any(stop.update(frame("0"), t / 5) for t in range(20)))

    def test_static_start_counts_after_delay(self):
        stop = SpeedStop(static_ok=True)
        hits = [stop.update(frame("0"), t / 5) for t in range(10)]
        self.assertFalse(any(hits[:7]))
        self.assertTrue(hits[-1])

    def test_unreadable_frames_do_not_reset(self):
        stop = SpeedStop()
        for t, text in ((0, "935"), (.3, "0"), (.5, None), (.7, "0")):
            hit = stop.update(frame(text), t)
        self.assertTrue(hit)


class RealScreenshotTests(unittest.TestCase):
    """本地有标定截图时核对：九成以上能读出速度。没有就跳过。"""

    def test_local_screenshots(self):
        files = sorted(glob.glob("user_data/mounts/*/*_起飞后.png")) + sorted(glob.glob("user_data/mounts/*/*_放平后.png"))
        if not files:
            self.skipTest("没有本地标定截图")
        read = 0
        for path in files:
            img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
            read += bool(speed_digits(img))
        self.assertGreaterEqual(read, .9 * len(files))
