"""在离屏 Qt 窗口走通引导，不读取真实存档或启动任何服务。"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from src.ui import GuideTab as guide
from src.ui.ok_patches import install_start_page


class MapTab(QWidget):
    def __init__(self):
        super().__init__()
        body = QVBoxLayout(self)
        body.setContentsMargins(175, 14, 12, 12)
        layout = QHBoxLayout()
        body.addLayout(layout)
        self.canvas = QWidget()
        body.addWidget(self.canvas, 1)
        self.follow_button = QPushButton("回到我的位置")
        self.draw_route = QPushButton("画路线")
        self.relief_button = QPushButton("平面地图")
        for widget in (self.follow_button, self.draw_route, self.relief_button):
            layout.addWidget(widget)
        layout.addStretch()


class PatrolTab(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        self.routes_page = QPushButton("路线方案")
        self.single = QPushButton("只检查这条")
        layout.addWidget(self.routes_page, 0, Qt.AlignRight)
        layout.addWidget(self.single, 0, Qt.AlignRight)
        self.single.hide()
        layout.addStretch()
        self.worker = None
        self.habitats = NS(worker=None)


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.config = {"kibo_start_page": True}
        self.executor = NS(current_task=None, exclusive_owner=None, onetime_tasks=[],
                           get_task_by_class_name=lambda name: None)
        self.run_bar = QFrame()
        self.run_bar.setFixedHeight(52)
        top = QHBoxLayout(self.run_bar)
        top.addWidget(QLabel("连接"))
        top.addStretch()
        self.stack = QStackedWidget()
        self.patrol, self.map = PatrolTab(), MapTab()
        self._pages = {"first": self.patrol, "second": self.map}
        for widget in self._pages.values():
            self.stack.addWidget(widget)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.run_bar)
        layout.addWidget(self.stack, 1)
        self.resize(1000, 700)
        self.switches = []

    def startup_task_tab(self):
        return self.map

    def switch_to(self, page):
        self.switches.append(page)
        self.stack.setCurrentWidget(page)


class GuideTipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.seen = Path(tmp.name) / "guide_seen"
        self.window = Window()
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def tip(self):
        return guide.install_guide(self.window, self.seen)

    def settle(self, tip):
        self.app.processEvents()
        tip.reposition()
        self.app.processEvents()

    def test_real_config_and_deferred_unique_mount(self):
        from src.config import config
        tabs = [name for _, name in config["custom_tabs"]]
        self.assertNotIn("GuideTab", tabs)
        self.assertIn("MapTab", tabs)
        self.assertIsNone(guide.install_guide(NS()))
        with patch.object(guide, "SEEN", self.seen), patch("src.ui.PatrolTab.PatrolTab", PatrolTab):
            install_start_page(Window)
            install_start_page(Window)
            self.assertIs(self.window.startup_task_tab(), self.window.patrol)
            self.assertIs(self.window.startup_task_tab(), self.window.map)
            self.assertFalse(hasattr(self.window, "_kibo_guide"))
            self.app.processEvents()
            self.assertIs(self.window._kibo_guide, self.tip())
        self.assertEqual(len(self.window.run_bar.findChildren(QPushButton)), 1)
        self.assertEqual(self.tip().entry.accessibleName(), "新手引导")
        self.assertIs(self.tip().parentWidget(), self.window)
        self.assertFalse(self.tip().isWindow())

    def test_auto_only_foreground_idle_once_reopen_skip_and_escape(self):
        tip = self.tip()
        with patch.object(self.window, "isActiveWindow", return_value=False):
            tip.offer()
            self.assertFalse(tip.isVisible())
        with patch.object(self.window, "isActiveWindow", return_value=True):
            with patch.object(QApplication, "activeModalWidget", return_value=self.window):
                tip.offer()
                self.assertFalse(tip.isVisible())
            self.window.patrol.habitats.worker = object()
            tip.offer()
            self.assertFalse(tip.isVisible())
            self.window.patrol.habitats.worker = None
            focus = self.app.focusWidget()
            tip.offer()
            self.assertTrue(tip.isVisible())
            self.assertIs(self.app.focusWidget(), focus)
            self.assertEqual(self.window.switches, [])
            tip.skip.clicked.emit()
            tip.offer()
            self.assertFalse(tip.isVisible())
        self.assertEqual(self.seen.read_text(), guide.EDITION)
        self.assertFalse(tip.ring.isVisible())
        self.assertFalse(tip.timer.isActive())
        tip.entry.clicked.emit()
        self.assertEqual(tip.index, 0)
        self.assertTrue(tip.isVisible())
        self.app.sendEvent(self.window.patrol.routes_page, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertFalse(tip.isVisible())
        self.assertEqual(self.window.switches, [])

    def test_existing_seen_marker_respected_on_restart(self):
        self.seen.write_text("ok")
        tip = self.tip()
        tip.offer()
        self.assertFalse(tip.isVisible())
        self.assertIn("更新", tip.entry.toolTip())
        tip.entry.clicked.emit()
        self.assertEqual(self.seen.read_text(), "ok")
        tip.skip.clicked.emit()
        self.assertNotIn("更新", tip.entry.toolTip())
        other = Window()
        try:
            new = guide.install_guide(other, self.seen)
            other.show()
            new.offer()
            self.assertFalse(new.isVisible())
            self.assertFalse(new.timer.isActive())
        finally:
            other.close()
            other.deleteLater()

    def test_reference_settings_and_step_links_no_actions(self):
        tip = self.tip()
        invoked = []
        for button in (self.window.map.follow_button, self.window.map.draw_route, self.window.patrol.routes_page,
                       self.window.patrol.single):
            button.clicked.connect(lambda: invoked.append(True))
        tip.start()
        self.settle(tip)
        self.assertEqual([(key.text(), val.text()) for key, val in tip.rows], [
            ("小地图", "锁定方向"), ("移动方向视角辅助", "关闭"), ("星结吸附", "开启"), ("星结吸附强度", "低")])
        self.assertIn("1920", tip.note.text())
        self.assertIn("在后台跑", tip.note.text())
        self.assertEqual(tip.scroll.verticalScrollBar().maximum(), 0)
        tip.extra.clicked.emit()
        self.assertIn("长按空格", tip.rows[0][1].text())
        self.assertIn("Ctrl", tip.rows[1][1].text())
        self.assertIn("建议", tip.note.text())
        self.assertIn("软件自己会量", tip.note.text())
        self.assertIn("野外 BOSS", tip.note.text())
        tip.extra.clicked.emit()
        self.assertFalse(tip.reference_open)
        with patch.object(guide, "checks", return_value=[(False, "未连接")]) as check:
            tip.next_button.clicked.emit()
            self.settle(tip)
            self.assertIs(tip.anchor(), self.window.map.follow_button)
            self.assertIn("待确认", tip.rows[0][1].text())
            check.return_value = [(True, "已连接")]
            tip.extra.clicked.emit()
            self.assertEqual(check.call_count, 2)
            self.assertEqual(tip.rows[0][0].text(), "已连接")
        tip.next_button.clicked.emit()
        self.settle(tip)
        self.assertIs(tip.anchor(), self.window.map.draw_route)
        self.window.map.draw_route.setEnabled(False)
        self.assertIs(tip.anchor(), self.window.map.relief_button)
        tip.next_button.clicked.emit()
        self.settle(tip)
        self.assertIs(tip.anchor(), self.window.map.relief_button, "存和飞都在大地图上，不再翻去别的页")
        self.window.map.draw_route.setEnabled(True)
        self.assertIs(tip.anchor(), self.window.map.draw_route)
        self.assertIn("飞这条", tip.note.text())
        self.assertEqual(self.window.switches, [self.window.map])
        tip.back.clicked.emit()
        self.assertEqual(tip.index, 2)
        self.assertIs(self.window.stack.currentWidget(), self.window.map)
        tip.next_button.clicked.emit()
        self.assertEqual(tip.next_button.text(), "完成")
        tip.next_button.clicked.emit()
        self.assertEqual(self.seen.read_text(), guide.EDITION)
        self.assertFalse(tip.isVisible())
        self.assertEqual(invoked, [])

    def test_idle_channel_allows_manual_route_but_operation_prevents_switch(self):
        class AIControlTask:
            held = set()
            enabled = True

        channel = AIControlTask()
        self.window.executor.current_task = channel
        self.window.executor.onetime_tasks = [channel]
        tip = self.tip()
        with patch.object(self.window, "isActiveWindow", return_value=True):
            tip.offer()
            self.assertFalse(tip.isVisible())
        tip.entry.clicked.emit()
        self.assertEqual(tip.next_button.text(), "去大地图")
        tip.next_button.clicked.emit()
        self.assertEqual(self.window.switches, [self.window.map])
        channel.held.add("w")
        tip._tick()
        self.assertFalse(tip.isVisible())
        self.assertFalse(self.seen.exists())
        self.window.executor.current_task = object()
        tip.start()
        for _ in range(3):
            tip.next_button.clicked.emit()
        self.assertEqual(tip.index, 3)
        self.assertEqual(self.window.switches, [self.window.map])
        self.assertTrue(tip.isVisible())
        self.window.hide()
        self.assertFalse(tip.timer.isActive())
        self.assertTrue(tip.isHidden())
        self.assertTrue(tip.ring.isHidden())
        self.assertFalse(self.seen.exists())

    def test_position_and_draw_tips_keep_map_centre_clear(self):
        tip = self.tip()
        tip.start()
        tip.advance()
        canvas = self.window.map.canvas
        for index in (1, 2):
            tip.go(index)
            for width in (1180, 1000, 900, 820, 720, 660):
                self.window.resize(width, 725)
                self.settle(tip)
                centre = canvas.mapTo(self.window, canvas.rect().center())
                self.assertFalse(tip.geometry().adjusted(-36, -36, 36, 36).contains(centre))
                self.assertTrue(self.window.rect().contains(tip.geometry()))
                self.assertTrue(tip.ring.isVisible())

    def test_missing_pages_read_error_and_unwritable_marker(self):
        self.window._pages.clear()
        self.seen.mkdir()
        tip = self.tip()
        tip.start()
        with patch.object(guide, "checks", side_effect=OSError("private")):
            tip.advance()
        self.assertIs(tip.anchor(), tip.entry)
        self.assertIn("暂不可用", tip.rows[0][0].text())
        self.assertNotIn("private", tip.rows[0][0].text())
        self.assertTrue(tip.rows[1][1].isHidden())
        tip.finish()
        self.assertIn("无法保存", tip.entry.toolTip())
        self.assertFalse(tip.isVisible())

    def test_small_window_scrolls_only_body_and_theme_changes(self):
        tip = self.tip()
        self.window.resize(660, 285)
        tip.start()
        tip.details()
        for dark in (False, True):
            with patch.object(guide.theme, "is_dark", return_value=dark):
                tip.apply_theme()
                self.settle(tip)
                self.assertTrue(self.window.rect().contains(tip.geometry()))
                self.assertGreater(tip.scroll.verticalScrollBar().maximum(), 0)
                for widget in (tip.skip, tip.extra, tip.next_button):
                    self.assertTrue(widget.isVisible())
                    self.assertTrue(tip.rect().contains(widget.geometry()))
        self.window.resize(1000, 700)
        self.settle(tip)
        self.assertEqual(tip.scroll.verticalScrollBar().maximum(), 0)
        self.assertFalse(tip.ring.geometry().intersects(tip.geometry()))
        self.assertEqual(tip.entry.text(), "新手引导")


if __name__ == "__main__":
    unittest.main()
