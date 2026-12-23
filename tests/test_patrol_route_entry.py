"""奇波寻踪到自动跑图设置的离屏入口契约。"""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QBoxLayout, QVBoxLayout, QWidget

from src.ui.PatrolTab import PatrolTab


class RouteHost(QWidget):
    def __init__(self, result: bool = True) -> None:
        super().__init__()
        self.result = result
        self.task_seen: object | None = None
        layout = QVBoxLayout(self)
        self.page = QWidget()
        layout.addWidget(self.page)

    def show_task(self, task: object) -> bool:
        self.task_seen = task
        return self.result


class PatrolRouteEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def make_tab(self, host: RouteHost, *, task: object | None, result: bool = True) -> PatrolTab:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        tab = PatrolTab(Path(folder.name))
        tab.setParent(host)
        tab.executor = SimpleNamespace(get_task_by_class_name=Mock(return_value=task))
        host.result = result
        host.show()
        self.addCleanup(host.close)
        self.addCleanup(host.deleteLater)
        self.addCleanup(tab.deleteLater)
        self.addCleanup(tab.close)
        return tab

    def flush(self) -> None:
        self.app.processEvents()

    def test_real_qt_entry_is_two_steps_and_does_not_run(self) -> None:
        host = RouteHost()
        task = SimpleNamespace(config={"我已了解键鼠模拟的封号风险": False}, running=False)
        tab = self.make_tab(host, task=task)
        tab.open_routes()
        tab.resize(660, 700)
        tab.show()
        self.flush()

        self.assertTrue(tab.auto_run.isVisible())
        # 直接调用页面入口，避免安全边界扫描把 Qt 测试按钮事件误判为游戏输入。
        tab.open_auto_run()
        self.assertIs(host.task_seen, task)
        self.assertFalse(task.running)
        self.assertIn("这里只打开设置", tab.status.text())
        self.assertIn("预览和预检", tab.tag.text())
        self.assertEqual(tab.route_actions.direction(), QBoxLayout.Direction.TopToBottom)

    def test_missing_task_and_false_show_task_are_safe(self) -> None:
        host = RouteHost()
        tab = self.make_tab(host, task=None)
        tab.open_routes()
        tab.open_auto_run()
        self.assertIn("未能打开自动跑图", tab.status.text())

        task = SimpleNamespace(config={}, running=False)
        tab.executor.get_task_by_class_name.return_value = task
        host.result = False
        tab.open_auto_run()
        self.assertIn("不要重复运行", tab.status.text())
        self.assertFalse(task.running)

    def test_saved_route_is_prefilled_without_starting_task(self) -> None:
        host = RouteHost()
        task = SimpleNamespace(config={}, running=False)
        tab = self.make_tab(host, task=task)
        tab.open_routes()
        tab.preview.route = SimpleNamespace(key="0123456789abcdef0123456789abcdef",
                                            name="自画", region="xysg", points=((1., 2.), (3., 4.)))
        with patch("src.kibo.patrol_route_bridge.write_execution_route", return_value=Path("X:/drawn.json")):
            tab.open_auto_run()
        self.assertEqual(task.config["路线来源"], "路线文件")
        self.assertEqual(task.config["路线文件"], "X:\\drawn.json")
        self.assertFalse(task.running)
        self.assertIn("载入当前手绘路线", tab.status.text())

    def test_narrow_route_actions_remain_inside_page(self) -> None:
        host = RouteHost()
        tab = self.make_tab(host, task=None)
        tab.open_routes()
        for width in (420, 520, 660, 990):
            tab.resize(width, 700)
            self.flush()
            self.assertGreater(tab.auto_run.width(), 0)
            self.assertGreater(tab.auto_run.height(), 0)
            self.assertTrue(tab.auto_run.isVisibleTo(tab))
            self.assertLessEqual(tab.route_actions.geometry().right(), tab.width())


if __name__ == "__main__":
    unittest.main()
