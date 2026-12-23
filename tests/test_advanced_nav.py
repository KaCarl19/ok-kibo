"""简易模式只露首页、大地图这些，六个进阶页从左栏藏起来；进阶全部显示。用假窗口快速查，真窗口上的在 test_ui_mode。"""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget


class Mode(QObject):
    changed = Signal(str)

    def __init__(self, advanced=False):
        super().__init__()
        self.advanced = advanced

    def choose(self, advanced):
        self.advanced = advanced
        self.changed.emit("")


class AdvancedNavTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def build(self, names, advanced=False):
        from ok.ui.qt.kit.navigation import NavigationView
        from src.ui.advanced_nav import AdvancedPages

        self.said = []
        self.enterContext(patch("src.ui.advanced_nav.show_toast", lambda _window, text: self.said.append(text)))
        navigation, stack, pages = NavigationView(), QStackedWidget(), {}
        self.addCleanup(navigation.deleteLater)
        self.addCleanup(stack.deleteLater)
        for name in names:
            page = type(name, (QWidget,), {})()
            page.setObjectName("page_" + name)
            pages[page.objectName()] = page
            stack.addWidget(page)
            navigation.add_item(page.objectName(), name, "panel", "game")
        self.window = SimpleNamespace(navigation=navigation, stack=stack, _pages=pages, switch_to=stack.setCurrentWidget)
        self.mode = Mode(advanced)
        self.group = AdvancedPages(self.window, self.mode)

    def shown(self):
        return [key.removeprefix("page_") for key in self.window._pages if not self.window.navigation.item(key).isHidden()]

    def test_simple_hides_these_pages_and_advanced_shows_all(self) -> None:
        from src.ui.advanced_nav import ADVANCED

        names = ["HomeTab", "MapTab", *ADVANCED, "Notify"]
        self.build(names)
        self.assertEqual(7, len(ADVANCED))
        self.assertEqual(["HomeTab", "MapTab", "Notify"], self.shown())
        self.mode.choose(True)
        self.assertEqual(names, self.shown())
        self.mode.choose(False)
        self.assertEqual(["HomeTab", "MapTab", "Notify"], self.shown())
        self.assertEqual(2, len(self.said))

    def test_pages_keep_their_order(self) -> None:
        self.build(["HomeTab", "DailyPatrolTab", "MapTab", "EggsTab"], advanced=True)
        box = self.window.navigation.item("page_HomeTab").parentWidget().layout()
        order = [getattr(box.itemAt(i).widget(), "key", None) for i in range(box.count())]
        self.assertEqual(["page_HomeTab", "page_DailyPatrolTab", "page_MapTab", "page_EggsTab"], order[-4:])

    def test_page_opened_from_elsewhere_shows_up_while_you_are_there(self) -> None:
        self.build(["HomeTab", "MapTab", "RoutePlanTab", "EggsTab"])
        self.window.stack.setCurrentWidget(self.window._pages["page_RoutePlanTab"])
        self.assertEqual(["HomeTab", "MapTab", "RoutePlanTab"], self.shown())
        self.window.stack.setCurrentWidget(self.window._pages["page_MapTab"])
        self.assertEqual(["HomeTab", "MapTab"], self.shown())

    def test_leaves_a_page_that_is_about_to_be_hidden(self) -> None:
        self.build(["TasksPage", "HomeTab", "EggsTab"], advanced=True)
        self.window.stack.setCurrentWidget(self.window._pages["page_EggsTab"])
        self.mode.choose(False)
        self.assertEqual("page_HomeTab", self.window.stack.currentWidget().objectName())
        self.assertEqual(["TasksPage", "HomeTab"], self.shown())

    def test_no_advanced_pages_is_fine(self) -> None:
        self.build(["HomeTab", "MapTab"])
        self.mode.choose(True)
        self.assertEqual(["HomeTab", "MapTab"], self.shown())


if __name__ == "__main__":
    unittest.main()
