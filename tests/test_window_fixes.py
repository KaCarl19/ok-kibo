"""主窗口几处小修正的离屏回归：停止键、顶栏、左栏顺序、测试开关。"""
import os
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QTimer, Signal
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


class PauseKeyTests(unittest.TestCase):
    """暂停键的信号也从顶栏自己的线程里来，在界面线程里办。占键、哪些键能选在 test_hotkeys.py，该做什么在 test_ui_actions.py。"""

    def setUp(self):
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            self.app = QApplication.instance() or QApplication([])
        from src.ui import hotkeys, window_fixes
        self.keys, self.window = hotkeys, QWidget()
        self.addCleanup(self.window.deleteLater)
        self.window.run_bar = Bar()
        self.window.run_bar.setParent(self.window)
        window_fixes.stop_key(self.window)
        self.enterContext(patch.object(hotkeys, "key", lambda which: {"stop": "F9", "pause": "F10"}[which]))
        self.enterContext(patch.object(hotkeys, "waiting", None))

    def press(self, said=""):
        """返回在哪个线程里办的。"""
        seen = []
        with patch("src.ui.actions.press_pause", lambda: seen.append(threading.current_thread()) or said):
            thread = threading.Thread(target=self.window.run_bar._kibo_pause)
            thread.start()
            thread.join()
            self.app.processEvents()
        return seen

    def test_heard_in_the_interface_thread(self):
        self.window._kibo_shell = SimpleNamespace(pause_heard=Mock())
        self.assertEqual([threading.main_thread()], self.press("停不下来"))
        self.window._kibo_shell.pause_heard.assert_called_once_with("停不下来")

    def test_the_old_interface_says_it_too(self):
        with patch("ok.ui.qt.kit.feedback.show_toast") as toast:
            self.press()
            toast.assert_not_called()
            self.press("停不下来")
        self.assertEqual("停不下来", toast.call_args.args[1])

    def test_a_box_that_waits_for_a_key_gets_it(self):
        """正在选键的时候按到了现在用着的键：是在选，不是要暂停。"""
        self.keys.waiting = box = SimpleNamespace(take=Mock())
        self.assertEqual([], self.press())
        box.take.assert_called_once_with("F10")

    def test_the_stop_key_stops_first(self):
        """有事在做，按了就是真的要停，哪怕正开着选键的框。"""
        self.keys.waiting = box = SimpleNamespace(take=Mock())
        with patch("src.ui.actions.stop_all", lambda: [SimpleNamespace(name="自动跑图")]):
            self.window.run_bar.toggle_requested.emit()
        box.take.assert_not_called()
        with patch("src.ui.actions.stop_all", lambda: []):
            self.window.run_bar.toggle_requested.emit()
        box.take.assert_called_once_with("F9")


class KeysStayOutTests(unittest.TestCase):
    """点进后台桌面那个小窗以后，组合键留在外面，停止键、暂停键才收得到。没有真的去连。"""

    def view(self, **more):
        from src.ui import ok_patches
        calls = []

        class View:
            def _sync_native_window(self):
                calls.append(self._rdp and self._rdp.SecuredSettings3.KeyboardHookMode)
        ok_patches.keys_stay_out_here(View)
        ok_patches.keys_stay_out_here(View)                    # 装两遍不能套两层
        view = View()
        vars(view).update(dict(_rdp=SimpleNamespace(SecuredSettings3=SimpleNamespace(KeyboardHookMode=1)), _session_active=True, is_connected=False) | more)
        view._sync_native_window()
        return calls

    def test_written_just_before_connecting(self):
        self.assertEqual([0], self.view())

    def test_left_alone_otherwise(self):
        self.assertEqual([1], self.view(is_connected=True), "连上以后不许再改")
        self.assertEqual([1], self.view(_session_active=False))
        self.assertEqual([None], self.view(_rdp=None))
        with patch("src.ui.ok_patches.KEYS_OUT_HERE", False):
            self.assertEqual([1], self.view())

    def test_refused(self):
        class Shut:
            @property
            def SecuredSettings3(self):
                raise OSError("不让写")
        from src.ui import ok_patches
        done = []
        View = type("View", (), {"_sync_native_window": lambda self: done.append(1)})
        ok_patches.keys_stay_out_here(View)
        view = View()
        view._rdp, view._session_active, view.is_connected = Shut(), True, False
        with self.assertLogs("ok.kibo.ok_patches", "WARNING"):
            view._sync_native_window()
        self.assertEqual([1], done, "照旧去连")

    def test_the_framework_still_works_that_way(self):
        """框架在写 KeyboardHookMode 以后、去连以前叫一次 _sync_native_window。换了版本先看这里。"""
        import inspect
        from ok.ui.qt.child_session.rdp_view import RdpView
        source = inspect.getsource(RdpView.connect_session)
        write, sync, go = source.index("KeyboardHookMode = 1"), source.rindex("self._sync_native_window()", 0, source.index("rdp.Connect()")), source.index("rdp.Connect()")
        self.assertTrue(write < sync < go)
        self.assertIn("self._session_active = True", source[write:sync])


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


class LagTests(unittest.TestCase):
    """界面停住要留下是谁占着；后台忙的时候界面轮得到。"""

    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        self.app = QApplication.instance() or QApplication([])
        self.window = QWidget()
        self.window.exit_event = threading.Event()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.exit_event.set)
        self.task = SimpleNamespace(enabled=False)
        self.window.executor = SimpleNamespace(onetime_tasks=[self.task], device_manager=SimpleNamespace(capture_method=None))

    def pump(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.01)

    def test_a_frozen_window_leaves_one_line_and_a_much_longer_freeze_another(self):
        from src.ui import window_fixes
        self.window._kibo_shell = SimpleNamespace(bench=SimpleNamespace(current="home"))
        busy = threading.Event()
        self.addCleanup(busy.set)

        def grinding():
            while not busy.is_set():
                time.sleep(.001)

        def freeze_here():
            self.window._kibo_shell.bench.current = "hunt"
            time.sleep(.7)
        threading.Thread(target=grinding, name="后台那条", daemon=True).start()
        with self.assertLogs("ok", "INFO") as logs:
            window_fixes.note_stalls(self.window)
            self.pump(.3)
            freeze_here()
            self.pump(.4)
            freeze_here()                                   # 一分钟里差不多长的只记一条
            self.pump(.4)
            time.sleep(2.)                                  # 长出一倍的还要记，不能让前面的小顿挡掉
            self.pump(.4)
        line, longer = [text for text in logs.output if "界面停了" in text]
        self.assertRegex(longer, r"界面停了 [12]\.\d 秒，在 hunt：")
        self.assertRegex(line, r"界面停了 0\.[6-9] 秒，在 home → hunt：界面 test_window_fixes\.py:\d+ freeze_here < ")
        self.assertRegex(line, r"后台那条 test_window_fixes\.py:\d+ grinding")
        self.assertNotRegex(line, r"[\\/]|kibo-ui-stalls")          # 不留目录，里面有用户名

    def test_opening_the_software_is_not_a_stall(self):
        from src.ui import window_fixes
        with patch.object(window_fixes, "SETTLE_MS", 150), patch.object(window_fixes, "note_stalls") as watch, \
                patch.object(window_fixes, "fair_turns"), patch.object(window_fixes, "sweep_here"), self.assertLogs("ok", "ERROR"):
            window_fixes.install(self.window)               # 别的几样在这个空窗口上装不上，不碍事
            watch.assert_not_called()
            self.pump(.4)
        watch.assert_called_once_with(self.window)

    def test_an_idle_pool_is_not_at_work(self):
        from concurrent.futures import ThreadPoolExecutor
        from tempfile import TemporaryFile
        from src.ui import window_fixes
        with ThreadPoolExecutor(1, thread_name_prefix="闲着的") as pool, TemporaryFile() as file:
            pool.submit(int).result()
            time.sleep(.05)
            window_fixes.faulthandler.dump_traceback(file, all_threads=True)
            file.seek(0)
            text = file.read().decode("ascii", "replace")
            self.assertRegex(text, r"thread\.py\", line \d+ in _worker")
            self.assertNotIn("闲着的", window_fixes.stacks(text))

    def test_only_names_survive(self):
        from src.ui import window_fixes
        here = threading.main_thread().ident
        text = (f"Thread 0x{here + 1:08x} (most recent call first):\n"
                '  File "C:\\home\\\\u4e3b\\u4eba\\a b\\x.py", line 5 in run\n  File "<frozen runpy>", line ??? in <lambda>\n\n'
                f"Thread 0x{here + 2:08x} (most recent call first):\n  File \"C:\\Python\\threading.py\", line 355 in wait\n\n"
                f"Thread 0x{here + 3:08x} (most recent call first):\n  File \"C:\\Users\\someone...\", line 1 in f\n\n"
                "Current thread 0x00000001 (most recent call first):\n  File \"C:\\me.py\", line 1 in watch\n\n"
                f"Thread 0x{here:08x} (most recent call first):\n  File \"D:/k/a.py\", line 1 in one\n  File \"D:/k/a.py\", line 2 in two\n"
                '  File "D:/k/a.py", line 3 in three\n  File "D:/k/a.py", line 4 in four\n')
        self.assertEqual("界面 a.py:1 one < a.py:2 two < a.py:3 three；? x.py:5 run < <frozen runpy>:??? <lambda>；? ?:1 f", window_fixes.stacks(text))

    def test_sleep_is_not_a_stall_and_the_watcher_leaves_with_the_window(self):
        from src.ui import window_fixes
        window = QWidget()
        with self.assertNoLogs("ok", "INFO"), patch.object(window_fixes, "HUNG_S", .2):      # 头一眼就晚过了头，当电脑睡过一觉
            window_fixes.note_stalls(window)
            thread, = [one for one in threading.enumerate() if one.name == "kibo-ui-stalls" and one.is_alive()][-1:]
            self.pump(.2)
            time.sleep(.6)
            self.pump(.2)
        window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        thread.join(2)
        self.assertFalse(thread.is_alive())

    def test_the_fine_clock_is_asked_for_and_given_back_in_pairs(self):
        import sys
        from src.ui import window_fixes
        self.addCleanup(sys.setswitchinterval, sys.getswitchinterval())
        clock = SimpleNamespace(timeBeginPeriod=Mock(return_value=0), timeEndPeriod=Mock(return_value=0), SetProcessInformation=Mock(return_value=0))
        way = SimpleNamespace(_size=(0, 0), get_name=lambda: "BitBlt_True")
        self.window.executor.device_manager.capture_method = way
        with patch.object(window_fixes, "_fine_clock", False), patch.object(window_fixes.ctypes, "WinDLL", return_value=clock), self.assertLogs("ok", "INFO") as logs:
            window_fixes.fair_turns(self.window)
            self.assertAlmostEqual(.001, sys.getswitchinterval(), 4)
            _me, what, said, size = clock.SetProcessInformation.call_args.args
            self.assertEqual((4, [1, 4, 0], 12), (what, list(said), size))       # 窗口被挡住也别不理要过的时钟
            look = self.window._kibo_turns.timeout.emit
            look()
            clock.timeBeginPeriod.assert_not_called()
            self.task.enabled = True
            look()
            self.assertEqual([], [text for text in logs.output if "开跑" in text])       # 还没截到画面，等一等再写
            way._size = 1920, 1080
            look()
            look()
            clock.timeBeginPeriod.assert_called_once_with(1)
            window_fixes.fair_turns(self.window)                # 换语言重建了窗口，不能再要一次
            self.window._kibo_turns.timeout.emit()
            clock.timeBeginPeriod.assert_called_once()
            self.task.enabled = False
            self.window._kibo_turns.timeout.emit()
            look()
            clock.timeEndPeriod.assert_called_once_with(1)
        self.assertRegex(logs.output[0], r"开跑：\d+ 个逻辑核心，内存 \d+ GB，画面 1920×1080，截图方法 BitBlt_True")


if __name__ == "__main__":
    unittest.main()
