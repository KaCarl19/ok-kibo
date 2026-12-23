"""页面在外面时，别处代码切到它就是把那个小窗亮出来，主窗口不动。"""
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from tests import _floating_env as env

load_tests = env.own_process(__name__)


class SwitchWhileOut(env.Case):
    def setUp(self):
        super().setUp()
        self.map, self.home = self.page("MapTab"), self.page("HomeTab")
        self.go(self.home)

    def test_code_switching_reveals_the_window_and_leaves_main_alone(self):
        frame = self.out(self.map)
        other = self.out(self.page("AgentPanel"))
        with patch.object(frame, "raise_", wraps=frame.raise_) as lifted:
            self.window.switch_to(self.map)
        lifted.assert_called_once()
        self.assertTrue(frame.outline.flashing())
        self.assertFalse(other.outline.flashing())
        self.assertIs(self.window.current_page(), self.home)
        self.assertEqual(self.window.navigation.current_key(), self.home.objectName())

    def test_original_framework_would_have_ignored_the_request(self):
        """对照：不接管的话，框架发现页面不在自己那里就直接返回，用户点了没反应。"""
        self.out(self.map)
        self.host._originals["switch_to"](self.map)
        self.assertIs(self.window.current_page(), self.home)
        self.assertFalse(self.host.frame_of(self.map).outline.flashing())

    def test_minimized_window_comes_back(self):
        frame = self.out(self.map)
        frame.showMinimized()
        env.pump(0.02)
        self.window.switch_to(self.map)
        env.pump(0.02)
        self.assertFalse(frame.isMinimized())

    def test_app_in_background_only_blinks_the_taskbar(self):
        """软件不在前台（主人在玩游戏）时，不抬窗口、不激活，只闪任务栏。"""
        frame = self.out(self.map)
        frame.showMinimized()
        with (patch.object(QApplication, "applicationState", return_value=Qt.ApplicationState.ApplicationInactive),
              patch.object(QApplication, "alert") as blink, patch.object(frame, "raise_") as lifted,
              patch.object(frame, "activateWindow") as activated):
            self.window.switch_to(self.map)
        blink.assert_called_once_with(frame)
        lifted.assert_not_called()
        activated.assert_not_called()
        self.assertTrue(frame.isMinimized())

    def test_clicking_the_sidebar_item_shows_placeholder_and_window(self):
        frame = self.out(self.map)
        env.press(self.item(self.map))
        env.pump(0.02)
        self.assertIsInstance(self.window.current_page(), self.f.Placeholder)
        self.assertEqual(self.window.navigation.current_key(), self.map.objectName())
        self.assertTrue(frame.outline.flashing())

    def test_framework_shortcuts_find_pages_that_are_out(self):
        """通知、日志按钮、设置跳转、打开任务，走的都是 switch_to。"""
        from ok.ui.qt.Communicate import communicate
        log, tasks, settings = self.window.log_page, self.window.tasks_page, self.window.setting_tab
        for page in (log, tasks, settings):
            self.out(page)
        communicate.tab.emit("log")
        self.assertTrue(self.host.frame_of(log).outline.flashing())
        self.assertTrue(self.window.show_task(self.task))
        self.assertTrue(self.host.frame_of(tasks).outline.flashing())
        self.assertIs(tasks.selected_task, self.task)
        self.window.goto_global_config("Trigger Interval")
        self.assertTrue(self.host.frame_of(settings).outline.flashing())
        self.assertIs(self.window.current_page(), self.home)


if __name__ == "__main__":
    unittest.main(verbosity=2)
