"""AI 接入页的离屏契约测试，不连接服务、不读取配置或系统剪贴板。"""
from __future__ import annotations

import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QStackedWidget, QVBoxLayout, QWidget

from src.ui.AgentPanel import AgentPanel, connection_instructions, inspect_agent_status


class Runtime:
    def __init__(self, *, enabled: bool, online: bool, child: bool) -> None:
        self.device_manager = SimpleNamespace(uses_child_session=lambda: child)
        self.ok = SimpleNamespace(
            config={"mcp": {"enabled": enabled}},
            _mcp_server=object() if online else None,
        )


class Host(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.child_session_tab = QWidget()
        self.stack = QStackedWidget(self)
        self.stack.addWidget(self.child_session_tab)
        self.task_seen: object | None = None
        self.page_seen: object | None = None
        layout = QVBoxLayout(self)
        layout.addWidget(self.stack)

    def show_task(self, task: object) -> bool:
        self.task_seen = task
        return True

    def switch_to(self, page: object) -> None:
        self.page_seen = page


class AgentPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.task = SimpleNamespace(
            config={"我已了解键鼠模拟的封号风险": True, "允许操作氪金内容": False},
            running=True,
            enabled=True,
            paused=False,
            allow_paid=False,
        )
        self.executor = SimpleNamespace(
            get_task_by_class_name=Mock(return_value=self.task),
            current_task=None,
            exclusive_owner=None,
            basic_options={"Enable MCP Server": False},
        )

    def test_running_state_is_credential_free_and_paid_state_is_effective(self) -> None:
        connected = SimpleNamespace(view=SimpleNamespace(is_connected=True))
        status = inspect_agent_status(self.executor, Runtime(enabled=True, online=True, child=True), connected)
        self.assertEqual(status.ai, "任务运行中")
        self.assertEqual(status.authorization, "已确认")
        self.assertEqual(status.child_session, "已连接")
        self.assertEqual(status.paid, "本次已禁止")
        self.assertEqual(status.mcp, "已启用")
        for text in (status.ai, status.authorization, status.child_session, status.paid,
                     status.mcp, status.guidance, connection_instructions()):
            self.assertNotIn("token", text.lower())
            self.assertNotIn("127.0.0.1", text)
            self.assertNotIn("user_data", text)

    def test_running_task_cannot_be_misreported_as_paid_safe(self) -> None:
        self.task.config["允许操作氪金内容"] = True
        self.task.allow_paid = False
        status = inspect_agent_status(self.executor, Runtime(enabled=False, online=False, child=False))
        self.assertEqual(status.paid, "本次禁用，设置允许")
        self.assertIn("停止任务", status.guidance)

    def test_mcp_waiting_disabled_and_unknown_are_distinct(self) -> None:
        waiting = inspect_agent_status(self.executor, Runtime(enabled=True, online=False, child=False))
        disabled = inspect_agent_status(self.executor, Runtime(enabled=False, online=False, child=False))
        unknown = inspect_agent_status(self.executor, object())
        self.assertEqual(waiting.mcp, "已配置，等待运行时启动")
        self.assertEqual(disabled.mcp, "未启用")
        self.assertEqual(unknown.mcp, "状态未知")
        self.assertEqual(waiting.child_session, "未选用")

    def test_missing_and_broken_runtime_values_are_safe(self) -> None:
        broken = SimpleNamespace(
            get_task_by_class_name=Mock(side_effect=RuntimeError("reload")),
            current_task=None,
            exclusive_owner=None,
        )
        status = inspect_agent_status(broken, Runtime(enabled=False, online=False, child=False))
        self.assertEqual(status.ai, "未找到任务")
        self.assertIn("任务列表", status.guidance)

    def test_panel_signals_navigate_and_copy_through_injected_writer(self) -> None:
        host = Host()
        panel = AgentPanel()
        panel.setParent(host)
        panel.executor = self.executor
        panel._runtime = Runtime(enabled=True, online=True, child=True)
        copied: list[str] = []
        panel._clipboard_writer = copied.append
        panel.refresh()

        panel.task_button.clicked.emit()
        self.assertIs(host.task_seen, self.task)
        panel.child_button.clicked.emit()
        self.assertIs(host.page_seen, host.child_session_tab)
        panel.copy_button.clicked.emit()
        self.assertEqual(copied, [connection_instructions()])
        self.assertIn("已复制", panel.status.text())

        panel.deleteLater()
        host.deleteLater()
        self.app.processEvents()

    def test_names_match_the_window_it_is_in(self) -> None:
        """新外壳里旧任务页叫「任务列表」，也没有「设置 → 开发者」。照旧名字说，人找不到。旧界面里还是原来的说法。"""
        for shell, tasks, switch in ((None, "「任务 → AI 操控通道」", "「设置 → 开发者」"),
                                     (object(), "「任务列表 → AI 操控通道」", "旧界面的「设置 → 开发者」")):
            with self.subTest(shell=bool(shell)):
                host, panel, copied = Host(), AgentPanel(), []
                host._kibo_shell, host.show_task = shell, Mock(return_value=False)
                panel.setParent(host)
                panel.executor, panel._clipboard_writer = self.executor, copied.append
                said = []
                for runtime in (Runtime(enabled=False, online=False, child=False), object()):
                    panel._runtime = runtime
                    panel.refresh()
                    said += [panel.mcp_help.text(), panel.stop_help.text()]
                panel.copy_button.clicked.emit()
                for text in (panel.stop_help.text(), *copied):
                    self.assertIn(tasks, text)
                for text in (*said, *copied):
                    self.assertIn(switch, text)
                for button in (panel.task_button, panel.route_button):
                    button.clicked.emit()
                    said.append(panel.status.text())
                if shell is None:
                    self.assertFalse([text for text in said + copied if "旧界面" in text or "「任务列表" in text])
                else:
                    self.assertFalse([text for text in said + copied if "「任务」" in text or "「任务 →" in text])
                    self.assertIn("左栏", said[-1])
                panel.deleteLater()
                host.deleteLater()
        self.app.processEvents()

    def test_route_button_opens_route_task_without_running_it(self) -> None:
        host = Host()
        panel = AgentPanel()
        panel.setParent(host)
        panel.executor = self.executor
        panel.route_button.clicked.emit()
        self.assertIs(host.task_seen, self.task)
        self.assertIn("核对风险", panel.status.text())
        self.assertTrue(self.task.running)
        panel.deleteLater()
        host.deleteLater()
        self.app.processEvents()

    def test_route_button_reports_missing_task_or_failed_show_task(self) -> None:
        host = Host()
        panel = AgentPanel()
        panel.setParent(host)
        panel.executor = SimpleNamespace(get_task_by_class_name=Mock(return_value=None))
        panel.route_button.clicked.emit()
        self.assertIn("未能打开自动跑图", panel.status.text())
        self.assertIn("打开失败", panel.route_status.text())

        panel.executor = SimpleNamespace(get_task_by_class_name=Mock(return_value=self.task))
        host.show_task = Mock(return_value=False)
        panel.route_button.clicked.emit()
        self.assertIn("不要重复运行", panel.status.text())
        self.assertEqual(panel.route_status.text(), "打开失败")
        host.show_task.assert_called_once_with(self.task)

        panel.executor = SimpleNamespace(get_task_by_class_name=Mock(side_effect=RuntimeError("reloaded")))
        panel.route_button.clicked.emit()
        self.assertIn("未能打开自动跑图", panel.status.text())
        self.assertEqual(panel.route_status.text(), "打开失败")
        panel.deleteLater()
        host.deleteLater()
        self.app.processEvents()

    def test_route_entry_does_not_change_task_configuration(self) -> None:
        host = Host()
        panel = AgentPanel()
        panel.setParent(host)
        panel.executor = self.executor
        before = dict(self.task.config)
        running = self.task.running
        panel.route_button.clicked.emit()
        self.assertEqual(self.task.config, before)
        self.assertEqual(self.task.running, running)
        panel.deleteLater()
        host.deleteLater()
        self.app.processEvents()

    def test_panel_renders_at_narrow_and_wide_sizes_without_files(self) -> None:
        panel = AgentPanel()
        panel.resize(620, 560)
        panel.show()
        self.app.processEvents()
        narrow = panel.grab()
        self.assertGreater(narrow.width(), 0)
        self.assertGreater(narrow.height(), 0)
        panel.resize(1180, 700)
        self.app.processEvents()
        wide = panel.grab()
        self.assertGreater(wide.width(), narrow.width())
        self.assertGreater(panel.task_button.width(), 0)
        panel.close()
        panel.deleteLater()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
