"""主窗口最小化、收到右下角、退出、换语言、卸载插件时，外面的小窗怎么办。"""
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, QPoint, QTimer
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from tests import _floating_env as env

load_tests = env.own_process(__name__)


class Listener(QObject):
    def note(self, *_args):
        pass


class MainWindowLife(env.Case):
    def test_minimizing_main_leaves_the_others_on_screen(self):
        page = self.page("MapTab")
        frame = self.out(page)
        self.window.showMinimized()
        env.pump(0.02)
        self.assertTrue(frame.isVisible() and not frame.isMinimized() and page.isVisible())
        self.assertIsNone(frame.parent())                             # 自己是顶层窗口，不挂在主窗口名下，Windows 不会一起收走
        self.assertIsNone(frame.windowHandle().transientParent())

    def close_main(self, to_tray):
        key = "Minimize Window to System Tray when Closing"
        self.env.executor.basic_options[key] = self.window.basic_global_config[key] = to_tray
        with patch.object(QApplication, "exit") as leaving:
            self.window.close()
            env.pump(0.02)
        return leaving

    def test_close_to_tray_keeps_the_windows_and_restores_later(self):
        page = self.page("MapTab")
        frame = self.out(page)
        self.close_main(True).assert_not_called()
        self.assertFalse(self.window.isVisible())
        self.assertTrue(frame.isVisible() and page.isVisible())
        frame.close()                                                 # 主窗口收在右下角，照样能放回去
        self.assertFalse(self.host.is_out(page))
        self.assertIs(page.window(), self.window)
        self.window.showNormal()
        self.go(page)
        self.assertTrue(page.isVisible())

    def quits_after(self, call):
        """在真的事件循环里做一件事，返回 Qt 有没有自己要退出。Qt 只在 exec() 里才判断。"""
        quits, application = [], QApplication.instance()
        note = lambda: quits.append("要退出")
        application.lastWindowClosed.connect(note)
        QTimer.singleShot(20, call)
        QTimer.singleShot(120, lambda: quits.append("还在跑") or application.exit())
        application.exec()
        application.lastWindowClosed.disconnect(note)
        return quits

    def test_closing_the_last_visible_window_does_not_quit_the_app(self):
        """主窗口收在右下角时，小窗是唯一看得见的窗口。关掉它不能让 Qt 以为该退出了。"""
        frame = self.out(self.page("MapTab"))
        self.close_main(True)
        self.assertEqual(["还在跑"], self.quits_after(frame.close))

    def test_a_notice_closing_does_not_quit_the_app_either(self):
        """这时关掉一个没有父窗口的提示框，软件也不能跟着退出，小窗还开着呢。"""
        self.out(self.page("MapTab"))
        self.close_main(True)
        notice = QWidget()
        notice.show()
        self.assertEqual(["还在跑"], self.quits_after(notice.close))

    def test_exit_takes_every_window_down_and_remembers_them(self):
        pages = [self.page("MapTab"), self.page("AgentPanel")]
        frames = [self.out(page) for page in pages]
        self.out(self.page("HomeTab"))
        self.host.dock(self.page("HomeTab"))
        self.close_main(False).assert_called_once()
        self.assertFalse(any(frame.isVisible() for frame in frames))
        self.assertTrue(all(page.window() is self.window for page in pages))     # 后面的退出流程和没有小窗时一样
        self.assertEqual({key: row["open"] for key, row in self.saved().items()},
                         {"panel:map": True, "page:ai": True, "page:home": False})

    def test_exit_from_the_tray_really_exits(self):
        """右下角图标的「退出」：Qt 挨个关窗口，有一个不让关就整个不退了。主窗口收起来时，先轮到的就是小窗。"""
        frames = [self.out(self.page(name)) for name in ("MapTab", "AgentPanel")]
        application, stuck = QApplication.instance(), []
        self.close_main(True)
        QTimer.singleShot(20, lambda: self.env.exit_event.set() or application.quit())       # 和框架的 App.quit() 一样
        QTimer.singleShot(500, lambda: stuck.append("没退掉") or application.exit())
        application.exec()
        self.assertEqual([], stuck)
        self.assertFalse(any(frame.isVisible() for frame in frames))
        self.assertEqual([True, True], [row["open"] for row in self.saved().values()])       # 下次打开还在外面

    def test_exit_with_an_open_question_does_not_hang(self):
        from ok.ui.qt.kit import Dialog, confirm
        page, late = self.page("AgentPanel"), []
        frame = self.out(page)
        rescue = QTimer(singleShot=True, interval=3000)                # 真的卡住了，替它答完再报错，不让测试也挂在这
        rescue.timeout.connect(lambda: late.append("卡住了") or [d.reject() for d in frame.findChildren(Dialog)])
        rescue.start()
        self.addCleanup(rescue.stop)
        QTimer.singleShot(30, lambda: self.close_main(False))
        self.assertFalse(confirm(page, "停止后台桌面？"))                # 当作「取消」，exec() 能返回
        self.assertEqual([], late)

    def heard_by(self, listener):
        from ok.ui.qt.Communicate import communicate
        return [callback for name in communicate._event_names for callback in getattr(communicate, name)._subscribers
                if getattr(callback, "__self__", None) is listener]

    def test_language_change_rebuild_leaves_no_ghost_subscribers(self):
        """换语言时框架只清理主窗口控件树里的登记。页面在外面就会漏掉，旧页面继续收消息。"""
        from ok.ui.qt.Communicate import communicate
        page = self.page("AgentPanel")
        listener = Listener(page)
        communicate.log.connect(listener.note)
        frame = self.out(page)
        self.window.dispose()
        self.assertEqual([], self.heard_by(listener))
        self.assertFalse(frame.isVisible())
        env.pump(0.02)
        self.assertFalse(isValid(frame))
        self.assertTrue(self.saved()["page:ai"]["open"])          # 新窗口照着记录再放出去

    def test_without_taking_pages_back_the_rebuild_leaks(self):
        """对照：直接走框架原来的 dispose，外面那页的登记留了下来。"""
        from ok.ui.qt.Communicate import communicate
        page = self.page("AgentPanel")
        listener = Listener(page)
        communicate.log.connect(listener.note)
        self.addCleanup(communicate.log.disconnect, listener.note)
        self.out(page)
        self.host._originals["dispose"]()
        self.assertEqual(1, len(self.heard_by(listener)))

    def test_new_main_window_puts_them_out_again(self):
        """换语言：旧窗口清理，新窗口按记录摆出来。"""
        frame = self.out(self.page("MapTab"))
        frame.setGeometry(1500, 300, 700, 520)
        self.rebuild()
        first, self.host = self.host, self.f.install(self.window)
        self.assertIsNot(first, self.host)
        restored = self.host.restore()
        env.pump(0.02)
        self.assertEqual([type(page).__name__ for page in restored], ["MapTab"])
        self.assertEqual(self.host.frame_of(restored[0]).geometry().getRect(), (1500, 300, 700, 520))

    def test_plugin_removed_while_its_page_is_outside(self):
        page = type("Plugin", (QWidget,), {})()
        self.window.add_page(page, "grid", "插件页", "run")
        frame = self.out(page)
        count, key = self.window.stack.count(), page.objectName()
        self.window.remove_page(page)
        page.hide()
        page.deleteLater()
        env.pump(0.02)
        self.assertEqual(self.window.stack.count(), count - 1)        # 没留下那一页说明
        self.assertNotIn(key, self.window.navigation.keys())
        self.assertFalse(isValid(frame))
        self.assertEqual(self.host.outside(), [])

    def test_plugin_added_later_can_be_dragged_out(self):
        page = type("Late", (QWidget,), {})()
        self.window.add_page(page, "grid", "后装的插件", "run")
        self.host.set_unlocked(True)
        env.pump(0.02)
        item, edge = self.item(page), self.window.frameGeometry()
        env.pull(item, item.rect().center(), [QPoint(edge.center()), QPoint(edge.right() + 100, 400)])
        env.pump(0.02)
        self.assertTrue(self.host.is_out(page))


if __name__ == "__main__":
    unittest.main(verbosity=2)
