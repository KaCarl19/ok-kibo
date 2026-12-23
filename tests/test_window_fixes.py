"""主窗口几处小修正的离屏回归：停止键、顶栏、左栏顺序、测试开关。"""
import os
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QApplication, QFrame, QPushButton, QWidget


class Button(QPushButton):
    hint = None

    def set_hint(self, text):
        self.hint = text


class Bar(QFrame):
    """框架运行栏里用得到的部分。"""
    toggle_requested = Signal()

    def __init__(self):
        super().__init__()
        self.executor_button, self.cancel_task_button = Button(), Button()
        self.timer = QTimer(self)
        self.popover = SimpleNamespace(changed=Popover(self).changed)
        self.toggled, self.refreshed, self._state = 0, 0, SimpleNamespace(button="pause")
        self.timer.timeout.connect(self.refresh)
        self.popover.changed.connect(self.refresh)
        self.toggle_requested.connect(self.toggle_executor)

    def toggle_executor(self):
        self.toggled += 1

    def refresh(self):
        self.refreshed += 1
        self.executor_button.setVisible(True)
        self.executor_button.setText("启动 ok-kibo")
        self.executor_button.set_hint("F9")

    def hotkey(self):
        return "F9"


class Popover(QWidget):
    changed = Signal()


class WindowFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)
        self.bar = self.window.run_bar = Bar()
        self.bar.setParent(self.window)
        self.task = SimpleNamespace(enabled=False, config={})
        self.executor = SimpleNamespace(onetime_tasks=[self.task], get_task_by_class_name=lambda name: self.task)
        self.window.executor = self.executor

    def test_stop_key_stops_instead_of_pausing(self):
        from src.ui import window_fixes
        window_fixes.stop_key(self.window)
        seen = []
        with patch("src.ui.actions.stop_all", lambda: seen.append(threading.current_thread()) or []):
            thread = threading.Thread(target=self.bar.toggle_requested.emit)    # 框架在自己的线程里发这个信号
            thread.start()
            thread.join()
            self.app.processEvents()
        self.assertEqual([threading.main_thread()], seen)
        self.assertEqual(0, self.bar.toggled)

    def test_top_bar_has_no_second_start_button(self):
        """顶栏的「启动」和首页的「开始跑图」长得像、结果不一样。"""
        from src.ui import window_fixes
        window_fixes.calm_run_bar(self.window)
        for button, enabled, shown in (("start", False, False), ("pause", False, False), ("pause", True, False),
                                       ("disabled", False, False), ("cancel", False, True), ("start", True, True)):
            with self.subTest(button=button, enabled=enabled):
                self.bar._state, self.task.enabled = SimpleNamespace(button=button), enabled
                self.bar.refresh()
                self.assertEqual(shown, not self.bar.executor_button.isHidden())
        self.assertEqual("继续", self.bar.executor_button.text())
        self.assertEqual("", self.bar.executor_button.hint)
        self.assertEqual("停止（F9）", self.bar.cancel_task_button.toolTip())

    def test_top_bar_stays_calm_on_its_own_refreshes(self):
        from src.ui import window_fixes
        window_fixes.calm_run_bar(self.window)
        before = self.bar.refreshed
        for signal in (self.bar.timer.timeout, self.bar.popover.changed):
            self.bar.executor_button.setVisible(True)
            signal.emit()
            self.assertTrue(self.bar.executor_button.isHidden())
        self.assertEqual(before + 2, self.bar.refreshed)          # 每次只刷一遍

    def test_test_switches_are_off_after_every_start(self):
        """这几个开关开着就不跑图了，上次测完忘了关的话，下次点「开始跑图」什么都不会发生。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        from src.ui import window_fixes
        self.task.config = {key: True for key in window_fixes.TEST_ONLY} | {"画面预判撞墙": True}
        self.assertEqual(set(window_fixes.TEST_ONLY), set(window_fixes.reset_test_switches(self.window)))
        self.assertTrue(self.task.config.pop("画面预判撞墙"))
        self.assertEqual({False}, set(self.task.config.values()))
        self.assertEqual([], window_fixes.reset_test_switches(self.window))
        source = (KiboRouteTask.__module__.replace(".", "/") + ".py", "src/kibo/mounts.py")
        text = "".join(Path(path).read_text(encoding="utf-8") for path in source)
        for key in window_fixes.TEST_ONLY:
            self.assertIn(f'"{key}"', text)

    def test_game_pages_come_before_the_task_page(self):
        from ok.ui.qt.kit.navigation import NavigationView
        from src.ui import window_fixes
        from ok.ui.qt.MainWindow import SECTION_GAME, SECTION_RUN
        nav = self.window.navigation = NavigationView(self.window)
        nav.add_section(SECTION_RUN, "运行")
        nav.add_section(SECTION_GAME, "游戏")
        nav.add_item("tasks", "任务", section=SECTION_RUN)
        nav.add_item("home", "首页", section=SECTION_GAME)
        window_fixes.game_pages_first(self.window)
        layout = nav._sections_layout
        boxes = [layout.itemAt(i).widget() for i in range(layout.count())]
        self.assertLess(boxes.index(nav._sections[SECTION_GAME][0]), boxes.index(nav._sections[SECTION_RUN][0]))

    def test_resetting_a_task_asks_first(self):
        from src.ui import window_fixes
        detail = SimpleNamespace(task=SimpleNamespace(name="自动跑图"), reset_config=Mock(), reset_button=QPushButton())
        detail.reset_button.clicked.connect(detail.reset_config)
        self.window.tasks_page = SimpleNamespace(detail=detail)
        window_fixes.ask_before_reset(self.window)
        for answer, times in ((False, 0), (True, 1)):
            with patch("ok.ui.qt.kit.dialogs.Dialog") as dialog:
                dialog.return_value.exec.return_value = answer
                detail.reset_button.clicked.emit()
            self.assertIn("自动跑图", dialog.call_args.args[2])
            self.assertEqual(times, detail.reset_config.call_count)

    def test_every_fix_is_applied_once_and_one_failure_does_not_stop_the_rest(self):
        from src.ui import window_fixes
        names = ("stop_key", "calm_run_bar", "game_pages_first", "ask_before_reset", "reset_test_switches")
        mocks = {name: Mock(side_effect=RuntimeError("坏了") if name == "stop_key" else None) for name in names}
        with patch.multiple(window_fixes, **mocks), self.assertLogs("ok", "ERROR"):
            window_fixes.install(self.window)
            window_fixes.install(self.window)
        for mock in mocks.values():
            mock.assert_called_once_with(self.window)


class HotkeyTakenTests(unittest.TestCase):
    """停止键被别的软件占着，状态条要知道。真的全局热键一个都不登记，全走假的 user32。"""

    def setUp(self):
        from ok.ui.qt.shell import run_bar
        from src.ui.ok_patches import remember_if_the_hotkey_works
        self.user = SimpleNamespace(UnregisterHotKey=Mock(), RegisterHotKey=Mock(return_value=0), PeekMessageW=Mock(return_value=0))
        self.enterContext(patch.object(run_bar, "windll", SimpleNamespace(user32=self.user)))
        self.enterContext(patch.object(run_bar.RunBar, "_rebind_hotkey", run_bar.RunBar._rebind_hotkey))
        self.enterContext(patch.object(run_bar.RunBar, "_kibo_hotkey", False, create=True))
        remember_if_the_hotkey_works(run_bar)
        self.options, posted = {"Start/Stop": "F9"}, []
        self.posted = posted
        self.bar = type("Bar", (), {"_rebind_hotkey": run_bar.RunBar._rebind_hotkey, "_check_hotkey": run_bar.RunBar._check_hotkey})()
        self.bar.basic_options, self.bar.current_hotkey = self.options, "UNINIT"
        self.bar.handler = SimpleNamespace(post=lambda call, delay=0: posted.append((call, delay)))

    def look(self):
        """框架每 0.1 秒看一次换没换键，走的是它自己的代码。"""
        self.bar._check_hotkey()
        return [call for call, delay in self.posted if delay > 1]

    def test_taken_then_free(self):
        with self.assertLogs("ok.kibo.ok_patches", "WARNING"):
            retry, = self.look()
        self.assertIs(False, self.bar._kibo_hotkey_ok)
        self.posted.clear()
        self.assertEqual([], self.look(), "没换键，框架自己不会再试")
        self.assertEqual(0x4000, self.user.RegisterHotKey.call_args.args[2], "按住不放只算一下，不然松开以后好几秒里再按都不算新的")
        self.user.RegisterHotKey.return_value = 1                # 占它的软件关了
        retry()
        self.assertIs(True, self.bar._kibo_hotkey_ok)

    def test_another_key_makes_the_old_retry_pointless(self):
        with self.assertLogs("ok.kibo.ok_patches", "WARNING"):
            retry, = self.look()
        self.options["Start/Stop"], self.user.RegisterHotKey.return_value = "F10", 1
        self.look()
        count = self.user.RegisterHotKey.call_count
        retry()
        self.assertEqual((True, count), (self.bar._kibo_hotkey_ok, self.user.RegisterHotKey.call_count))

    def test_no_key_chosen_is_not_a_failure(self):
        self.options["Start/Stop"] = "None"
        self.assertEqual([], self.look())
        self.assertIs(True, self.bar._kibo_hotkey_ok)
        self.user.RegisterHotKey.assert_not_called()


class SweepTests(unittest.TestCase):
    """收垃圾只在界面线程：窗口部件在别的线程里销毁，Qt 会直接崩溃。"""

    def setUp(self):
        import gc
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        self.app = QApplication.instance() or QApplication([])
        self.addCleanup(gc.enable)
        self.addCleanup(gc.set_threshold, *gc.get_threshold())
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)
        self.task = SimpleNamespace(enabled=False)
        self.window.executor = SimpleNamespace(onetime_tasks=[self.task])

    def test_garbage_is_collected_in_the_window_thread_only(self):
        import gc
        from src.ui import window_fixes
        where = []

        class Knot:
            def __init__(self):
                self.me = self

            def __del__(self):
                where.append(threading.current_thread())

        def litter():
            Knot()
            for _ in range(20):                                            # 早就够 Python 自己收好几回的了
                [[] for _ in range(5000)]
                keep.extend([] for _ in range(2000))
        keep = []
        window_fixes.sweep_here(self.window)
        worker = threading.Thread(target=litter)
        worker.start()
        worker.join()
        self.assertEqual([], where)
        self.window._kibo_sweeper.timeout.emit()
        self.assertEqual([threading.main_thread()], where)
        self.assertTrue(self.window._kibo_sweeper.isActive())

    def test_the_big_sweep_waits_while_something_runs(self):
        """全收一遍要停顿一下，正在飞的时候不做；一直在飞，隔半小时也得做一回。"""
        import gc
        from src.ui import window_fixes
        with patch.object(gc, "get_count", return_value=(0, 11, 11)), patch.object(gc, "collect") as collect, \
                patch.object(window_fixes, "monotonic", return_value=100.) as clock:
            window_fixes.sweep_here(self.window)
            sweep = self.window._kibo_sweeper.timeout.emit
            self.task.enabled = True
            sweep()
            collect.assert_called_once_with(1)
            self.task.enabled = False
            sweep()
            self.assertEqual((), collect.call_args.args)
            self.task.enabled = True
            clock.return_value += window_fixes.FULL_S + 1
            sweep()
            self.assertEqual((), collect.call_args.args)
            sweep()
            self.assertEqual((1,), collect.call_args.args)


if __name__ == "__main__":
    unittest.main()
