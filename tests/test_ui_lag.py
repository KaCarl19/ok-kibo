"""开跑以后点页面、拖窗口不卡：平时不留管整个软件的过滤器，拖着不重画底子，截图不占锁，摆在旁边的地图少画几次。"""
import os
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QEventPoint, QInputDevice, QMouseEvent, QPointingDevice, QTouchEvent
from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea, QScroller, QVBoxLayout, QWidget

import src.config  # noqa: F401  和 main.py 一样，导入时给框架打上项目的补丁


class Lag(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def keep(self, widget):
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        self.addCleanup(widget.deleteLater)
        return widget


def wait(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(.005)


class TouchGuard(Lag):
    def setUp(self):
        from ok.ui.qt.util import touch_scroll
        self.seen = Mock(side_effect=touch_scroll._TouchScrollClickGuard._is_content_widget)
        self.enterContext(patch.object(touch_scroll._TouchScrollClickGuard, "_is_content_widget", lambda guard, obj: self.seen(guard, obj)))
        self.area = self.keep(QScrollArea())
        body = QWidget()
        body.setMinimumHeight(3000)
        self.button = QPushButton("开始", body)
        self.button.setGeometry(10, 60, 200, 80)
        self.area.setWidget(body)
        self.area.setWidgetResizable(True)
        self.area.resize(300, 400)
        self.clicked = Mock()
        self.button.clicked.connect(self.clicked)
        touch_scroll.enable_touch_scrolling(self.area)
        self.area.show()
        self.app.processEvents()

    def watching(self):
        """它现在是不是还在看整个软件的事件。"""
        self.seen.reset_mock()
        self.app.sendEvent(self.button, QEvent(QEvent.Type.User))
        return self.seen.called

    def tap(self):
        """手指点一下以后，Windows 补给软件的那一对鼠标事件。"""
        at = QPointF(self.button.rect().center())
        for kind, held in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
            self.app.sendEvent(self.button, QMouseEvent(kind, at, QPointF(self.button.mapToGlobal(at.toPoint())), Qt.MouseButton.LeftButton, held, Qt.KeyboardModifier.NoModifier))

    def test_it_only_watches_while_a_finger_is_scrolling(self):
        self.watching()
        self.assertFalse(self.watching(), "没人滑，不该留在整个软件上")
        self.tap()
        self.clicked.assert_called_once()
        screen, view = QPointingDevice("手指", 7, QInputDevice.DeviceType.TouchScreen, QPointingDevice.PointerType.Finger, QInputDevice.Capability.Position, 1, 0), self.area.viewport()

        def finger(kind, state, y):
            at = QPointF(100, y)
            event = QTouchEvent(kind, screen, Qt.KeyboardModifier.NoModifier, [QEventPoint(1, state, at, QPointF(view.mapToGlobal(at.toPoint())))])
            event.setTimestamp(int(time.monotonic() * 1000))
            self.app.sendEvent(view, event)
        self.button.setDown(True)
        finger(QEvent.Type.TouchBegin, QEventPoint.State.Pressed, 300)
        for step in range(1, 11):
            wait(.015)
            finger(QEvent.Type.TouchUpdate, QEventPoint.State.Updated, 300 - 20 * step)
        self.assertIn(QScroller.scroller(view).state(), (QScroller.State.Dragging, QScroller.State.Scrolling))
        self.assertTrue(self.watching(), "滑的时候要装回去")
        far = QPointF(-2_000_000, -2_000_000)                   # 框架开始滑时发的假松手，用来取消按着的那个按钮
        self.app.sendEvent(self.button, QMouseEvent(QEvent.Type.MouseButtonRelease, far, far, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        self.assertFalse(self.button.isDown())
        finger(QEvent.Type.TouchEnd, QEventPoint.State.Released, 100)
        at = QPointF(self.button.rect().center())
        self.app.sendEvent(self.button, QMouseEvent(QEvent.Type.MouseButtonRelease, at, at, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        self.clicked.assert_called_once()                       # 松手那一下不算点
        QScroller.scroller(view).stop()
        wait(.05)
        self.tap()
        self.assertEqual(2, self.clicked.call_count, "停下来以后点得到")
        self.watching()
        self.assertFalse(self.watching(), "滑完要卸下")


class Mica(Lag):
    def test_dragging_repaints_the_backdrop_once_it_stops(self):
        from ok.ui.qt.kit.window import KitWindow
        from src.ui.floating import FloatingWindow
        self.assertTrue(issubclass(FloatingWindow, KitWindow))
        window = self.keep(KitWindow())
        with patch.object(KitWindow, "_draws_mica", lambda _w: True), patch.object(KitWindow, "_mica_region", autospec=True, side_effect=KitWindow._mica_region) as region:
            window.resize(400, 300)
            window.show()
            wait(.3)
            region.reset_mock()
            for step in range(20):
                window.move(20 + step, 20 + step)
                self.app.processEvents()
            region.assert_not_called()
            wait(.3)
            region.assert_called_once()

    def test_plain_backdrop_needs_no_timer(self):
        from ok.ui.qt.kit.window import KitWindow
        window = self.keep(KitWindow())
        with patch.object(KitWindow, "_draws_mica", lambda _w: False):
            window.show()
            window.move(33, 44)
            self.app.processEvents()
        self.assertIsNone(getattr(window, "_mica_timer", None))


class BitBlt(unittest.TestCase):
    def test_the_picture_is_the_same_byte_for_byte(self):
        import win32gui
        from ok.device.capture_methods import bitblt, bitblt_utils as utils
        self.assertIs(bitblt.capture_by_bitblt, utils.capture_by_bitblt)
        context, desk = utils.BitBltCtxDummy(), win32gui.GetDesktopWindow()
        self.addCleanup(utils.clean_up_bitblt, context)
        for width, height in ((640, 360), (63, 37), (63, 38)):
            with self.subTest(width=width, height=height):
                image = bitblt.capture_by_bitblt(context, desk, width, height, 5, 7, False)
                old = np.frombuffer(context.bitmap.GetBitmapBits(True), np.uint8).reshape(height, width, 4)      # 框架原来那一句，读的是同一张
                np.testing.assert_array_equal(old, image)
                self.assertTrue(image.flags.writeable, "框架原来那张只能读；这里能写，才说明换成了我们的")
        again = bitblt.capture_by_bitblt(context, desk, 63, 38, 5, 7, False)
        self.assertFalse(np.shares_memory(image, again), "上一张可能还有人在看，不能盖掉")

    def test_a_bad_size_or_a_short_picture_is_no_picture(self):
        import win32gui
        from ok.device.capture_methods import bitblt_utils as utils
        context = utils.BitBltCtxDummy()
        self.addCleanup(utils.clean_up_bitblt, context)
        self.assertIsNone(utils.capture_by_bitblt(context, 0, 10, 10, 0, 0, False))
        with patch("win32ui.CreateBitmap", side_effect=OSError("没有内存")):
            self.assertIsNone(utils.capture_by_bitblt(context, win32gui.GetDesktopWindow(), 10, 10, 0, 0, False))
        self.assertEqual((0, None), (context.last_hwnd, context.window_dc), "出错以后要还干净，下一张从头来")
        self.assertIsNotNone(utils.capture_by_bitblt(context, win32gui.GetDesktopWindow(), 10, 10, 0, 0, False))


class SideMap(Lag):
    def setUp(self):
        from pathlib import Path
        from src.ui import MapTab
        self.ui = MapTab
        self.enterContext(patch.object(MapTab, "MAP_FILE", Path("no-such-map-test.json")))
        self.fix = NS(fix=True, region="xysg", x=100., y=200.)
        self.canvas = self.keep(MapTab.MapCanvas(NS(maps={}, loading="", status="", state=lambda: self.fix)))
        self.draw = self.enterContext(patch.object(self.canvas, "update"))

    def test_beside_another_page_it_draws_at_most_every_third_of_a_second(self):
        self.canvas._drawn = time.monotonic()
        for x in range(3):
            self.fix.x = 101. + x
            self.canvas.on_frame(True)
        self.draw.assert_not_called()
        wait(.45)
        self.draw.assert_called_once()                          # 最后那一次补上，不会停在旧位置
        self.assertEqual((103., 200.), self.canvas.center)
        self.canvas.on_frame(True)                              # 早过了 0.3 秒
        self.assertEqual(2, self.draw.call_count)

    def test_the_real_map_page_is_not_held_back(self):
        self.canvas._drawn = time.monotonic()
        self.canvas.on_frame()
        self.draw.assert_called_once()

    def test_nothing_is_drawn_after_the_page_is_gone(self):
        self.canvas._drawn = time.monotonic()
        self.canvas.on_frame(True)
        self.canvas.dispose()
        wait(.4)
        self.draw.assert_not_called()

    def test_a_new_place_is_drawn_the_way_the_page_asks(self):
        for beside in (True, False):
            page = Mock(_track=None, _daily=None, beside=beside)
            self.ui.MapTab._on_event(page, "frame", None)
            page.canvas.on_frame.assert_called_once_with(beside)

    def test_beside_is_told_by_whoever_places_the_map(self):
        """哪几页算「旁边」由摆页的那一处说（test_shell 的 BesideMap）；没人说过的（旧界面、离线浏览）不算，照常每张都画。"""
        self.assertIs(False, self.ui.MapTab.beside)


if __name__ == "__main__":
    unittest.main()
