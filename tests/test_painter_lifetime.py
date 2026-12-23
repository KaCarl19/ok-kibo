"""即使调用者保留画笔，每次绘制也必须在返回时结束，不能等到垃圾回收。"""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch


class PaintLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = patch.dict(os.environ, QT_QPA_PLATFORM="offscreen")
        env.start()
        cls.addClassCleanup(env.stop)
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QImage, QPainter
        from src.ui import MapTab, PatrolTab
        self.map, self.patrol = MapTab, PatrolTab
        self.held = []

        def capture(device):
            # 测试使用独立设备。即使将来出现回归，也能在销毁设备前安全地结束画笔。
            if not isinstance(device, MapTab.QPixmap):
                device = QImage(640, 360, QImage.Format_ARGB32_Premultiplied)
            painter = QPainter(device)
            self.assertTrue(painter.isActive())
            self.held.append((device, painter))
            return painter

        capture.Antialiasing = QPainter.Antialiasing
        capture.SmoothPixmapTransform = QPainter.SmoothPixmapTransform
        self.enterContext(patch.object(MapTab, "QPainter", capture))
        self.enterContext(patch.object(PatrolTab, "QPainter", capture))
        self.enterContext(patch.object(MapTab, "MAP_FILE", Path("no-such-map-test.json")))
        self.canvas = MapTab.MapCanvas(SimpleNamespace(maps={}, loading="等待地图", status=""))
        self.preview = PatrolTab.Preview()
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.canvas.deleteLater)
        self.addCleanup(self.preview.deleteLater)
        self.addCleanup(self.finish)

    def finish(self):
        for _, painter in self.held:
            if painter.isActive():
                painter.end()
        self.held.clear()

    def test_early_returns(self):
        with patch.object(self.canvas, "_base", return_value=None):
            self.canvas.paintEvent(None)
        self.preview.paintEvent(None)
        self.assertEqual(len(self.held), 2)
        self.assertFalse(any(p.isActive() for _, p in self.held))

    def test_callback_keeps_reference(self):
        for page, method in ((self.canvas, "_paint_map"), (self.preview, "_paint_preview")):
            with patch.object(page, method) as draw:
                page.paintEvent(None)
                self.assertIs(draw.call_args.args[0], self.held[-1][1])
                self.assertFalse(draw.call_args.args[0].isActive())

    def test_raising_callback_releases_before_exception_propagates(self):
        for page, method in ((self.canvas, "_paint_map"), (self.preview, "_paint_preview")):
            with patch.object(page, method, side_effect=LookupError("synthetic")):
                with self.assertRaises(LookupError):
                    page.paintEvent(None)
            self.assertFalse(self.held[-1][1].isActive())

    def test_incomplete_marker_never_enters_cache(self):
        point = SimpleNamespace(plate_path="a", icon_path="b", plate_rect=None, icon_rect=None)
        with patch.object(self.canvas, "_layer", side_effect=LookupError("synthetic")):
            with self.assertRaises(LookupError):
                self.canvas._marker(point, SimpleNamespace(icon_path="c"), 24)
        self.assertFalse(self.held[-1][1].isActive())
        self.assertFalse(self.canvas._markers)
