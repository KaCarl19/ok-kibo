"""Qt 自带的词是中文；别的字不动。"""
import os
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QLocale, QPoint, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QMenu, QMessageBox, QSpinBox

from src.ui import actions, qt_words


class WordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        qt_words.install(cls.app)
        qt_words.install(cls.app)                           # 换一次语言会再装一回

    def test_the_buttons_are_chinese(self):
        box = QMessageBox(QMessageBox.Question, "去捡蛋", "去吗？", QMessageBox.Yes | QMessageBox.No | QMessageBox.Close | QMessageBox.Cancel | QMessageBox.Ok)
        self.addCleanup(box.deleteLater)
        self.assertEqual(["是", "否", "关闭", "取消", "好"], [box.button(kind).text() for kind in (QMessageBox.Yes, QMessageBox.No, QMessageBox.Close, QMessageBox.Cancel, QMessageBox.Ok)])

    def test_an_english_windows_still_starts_in_chinese(self):
        """12-23 验收安装包查出来的：英文系统的新用户，后台桌面整页是英文，首页却叫他去关「仅查看」。没选过的先用中文，选过的不动。"""
        from ok.ui.qt.common import config
        from src.ui import ok_patches
        system = QLocale()
        self.addCleanup(QLocale.setDefault, system)
        chinese, english = config.Language.CHINESE_SIMPLIFIED, config.Language.ENGLISH
        for name, saved, want in (("en_US", {}, chinese), ("de_DE", {"theme": "dark"}, chinese), ("en_US", {"language": "Auto"}, english), ("en_US", {"language": "en_US"}, english),
                                  ("en_US", {"MainWindow": {"Language": "Auto"}}, english), ("zh_CN", {}, english), ("zh_TW", {}, english)):
            QLocale.setDefault(QLocale(name))
            with self.subTest(name=name, saved=saved), patch.object(config.cfg, "language", english), patch.object(config.cfg, "_read", lambda saved=saved: saved):
                ok_patches.chinese_by_default()
                self.assertEqual(want, config.cfg.language)

    def test_the_page_of_the_other_desktop_reads_the_same_as_our_words(self):
        """首页、说明里写的「启动」「仅查看」「启用」，在后台桌面那一页上真是这几个字。"""
        from ok.ui.qt.child_session import child_session_tab as tab
        from ok.ui.qt.common import config
        from ok.ui.qt.util import app as framework
        with patch.object(config.cfg, "language", config.Language.CHINESE_SIMPLIFIED):
            framework.install_translator(self.app)
            self.addCleanup(framework.install_translator, self.app)
            self.assertEqual(["启动", "仅查看", "启用"], [tab._tr(word) for word in ("Start", "View only", "Enable")])

    def test_what_to_do_when_the_sign_in_fails_is_chinese(self):
        """后台画面自动登录没成，要用户填密码。ok-script 自己没翻这两句，一字不差才对得上，所以从它的源码里读。"""
        from ok.ui.qt.child_session import child_session_tab as tab
        asked = {node.args[0].value for node in ast.walk(ast.parse(Path(tab.__file__).read_text(encoding="utf-8")))
                 if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_tr" and isinstance(node.args[0], ast.Constant)}
        for text in (one for one in qt_words.WORDS if "assword" in one):
            with self.subTest(text):
                self.assertIn(text, asked)
                self.assertNotIn("assword", tab._tr(text))
        self.assertIn("（代码 7）", tab._tr("Automatic sign-in failed (code {code}). Enter your Windows account password to sign in.").format(code=7))

    def test_the_menu_of_a_number_box_is_chinese(self):
        """12-23 查出来的：数字框右键，下面三行还是英文。真的点一下右键来看。"""
        for kind in (QSpinBox, QDoubleSpinBox):
            box, rows = kind(), []

            def read():
                menu = QApplication.activePopupWidget()
                if isinstance(menu, QMenu):
                    rows.extend(action.text().partition("\t")[0] for action in menu.actions() if not action.isSeparator())
                    menu.close()
            box.show()
            QTimer.singleShot(0, read)
            box.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5), box.mapToGlobal(QPoint(5, 5)), Qt.KeyboardModifier.NoModifier))
            box.close()
            box.deleteLater()
            with self.subTest(kind.__name__):
                for word in ("全选", "加一点", "减一点"):
                    self.assertIn(word, rows)
                self.assertEqual([], [row for row in rows if any("a" <= letter.lower() <= "z" for letter in row)])

    def test_everything_else_is_left_alone(self):
        self.assertEqual("Hello", QCoreApplication.translate("MainWindow", "Hello"))
        self.assertEqual("Close", QCoreApplication.translate("MainWindow", "Close"), "框架自己的词归它自己的那一份管")
        self.assertEqual("Something new", QCoreApplication.translate("QPlatformTheme", "Something new"), "没写到的照原样，不能变成空的")

    def test_the_framework_brings_ours_along(self):
        from ok.ui.qt.util import app as framework
        from src.ui import ok_patches
        ok_patches.chinese_buttons()
        ok_patches.chinese_buttons()
        self.assertTrue(framework.install_translator._kibo_patched)


class GameOpenTests(unittest.TestCase):
    def test_a_number_is_a_yes(self):
        """自己桌面上的窗口，框架直接拿系统回的 1 和 0 当「在不在」；后台桌面的是真和假。12-22 用自己的桌面跑，一直写着「没连上游戏」。"""
        for exists, want in ((1, True), (True, True), (0, False), (False, False), (None, False)):
            with self.subTest(exists):
                self.assertIs(want, actions.game_open(NS(hwnd_window=NS(exists=exists))))
        self.assertIs(False, actions.game_open(NS(hwnd_window=None)))
        self.assertIs(False, actions.game_open(None))


if __name__ == "__main__":
    unittest.main()
