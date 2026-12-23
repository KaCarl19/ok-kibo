"""后台桌面页上的那一行：正在把游戏带进大世界、没做成是为什么、「再试一次」。只用合成的页面容器。"""
import os
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget
from src.ui import ok_patches as ui

WHY = "启动游戏后未看到游戏窗口，未重复点击，请检查后台桌面。"


class NoticeTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.app = QApplication.instance() or QApplication([])
        self.tab = tab = QWidget()
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(tab.deleteLater)
        self.addCleanup(tab.close)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(24, 20, 24, 16)
        tab.info_label = QLabel("子会话运行中")
        layout.addWidget(tab.info_label)
        self.next = QPushButton("设置")
        layout.addWidget(self.next)
        layout.addStretch(1)
        tab.view = NS(is_connected=True)
        tab.resize(660, 390)
        tab.show()
        self.next.setFocus()
        self.app.processEvents()

    def test_reason_and_button_fit_at_any_width_without_taking_the_focus(self):
        ui._child_notice(self.tab)
        self.assertFalse(hasattr(self.tab, "_kibo_notice"))                     # 没话说就不占地方
        for width in (1180, 820, 660, 470):
            self.tab.resize(width, 390)
            ui._child_notice(self.tab, WHY, True)
            self.app.processEvents()
            row = self.tab._kibo_notice
            with self.subTest(width=width):
                self.assertEqual(1, self.tab.layout().indexOf(row))
                self.assertTrue(row.isVisible() and row.retry.isVisible() and row.retry.isEnabled())
                self.assertEqual((WHY, "再试一次"), (row.note.text(), row.retry.text()))
                self.assertTrue(self.next.hasFocus())
                self.assertLess(row.note.geometry().right(), row.retry.x())
                self.assertLess(row.geometry().bottom(), self.next.y())
                self.assertGreaterEqual(row.note.height(), row.note.heightForWidth(row.note.width()))
                self.assertLessEqual(self.tab.width(), width)

    def test_progress_has_no_button_and_the_row_goes_away_when_done(self):
        ui._child_notice(self.tab, "正在把游戏带进大世界。正在打开游戏")
        self.app.processEvents()
        row = self.tab._kibo_notice
        self.assertTrue(row.isVisible())
        self.assertFalse(row.retry.isVisible() or row.retry.isEnabled())
        ui._child_notice(self.tab)
        self.assertFalse(row.isVisible())

    def test_button_asks_again_only_when_it_is_pressed(self):
        with patch.object(ui, "_try_again") as again:
            ui._child_notice(self.tab, WHY, True)
            again.assert_not_called()
            self.tab._kibo_notice.retry.clicked.emit()
            again.assert_called_once_with(self.tab)
