"""桌面模式定位优先用 ok 的窗口截图（玩家 2560×1440 定位不到，2026-12-10）。"""
import types
import unittest

import numpy as np

from src.kibo import map_service
from src.kibo.map_service import desktop_capture, load_apmap


class FakeMethod:
    def __init__(self, frame):
        self.frame, self.calls = frame, 0

    def get_frame(self, busy_wait=0):
        self.calls += 1
        return self.frame


class DesktopCaptureTests(unittest.TestCase):
    def setUp(self):
        load_apmap()  # 把 apmap 加入搜索路径

    def test_uses_ok_frames_when_connected(self):
        from bsm.capture import ExternalFrameCapture
        method = FakeMethod(np.zeros((1440, 2560, 3), np.uint8))
        app = types.SimpleNamespace(Capture=lambda: self.fail("不应退回桌面截图"))
        capture = desktop_capture(app, source=lambda: method)
        self.assertIsInstance(capture, ExternalFrameCapture)
        self.assertIs(capture.read_frame(), method.frame)
        self.assertEqual(method.calls, 1)

    def test_falls_back_to_desktop_grab(self):
        marker = object()
        app = types.SimpleNamespace(Capture=lambda: marker)
        self.assertIs(desktop_capture(app, source=lambda: None), marker)

    def test_capture_error_is_no_frame(self):
        class Broken:
            def get_frame(self, busy_wait=0):
                raise RuntimeError("断开")
        capture = desktop_capture(types.SimpleNamespace(Capture=object), source=lambda: Broken())
        self.assertIsNone(capture.read_frame())


if __name__ == "__main__":
    unittest.main()
