"""拿出去和放回去的时候，定时器、正在算的东西、主题、提示条、确认框、没打开过的页面都照常。"""
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from tests import _floating_env as env
from tests._floating_env import NS

load_tests = env.own_process(__name__)


class HalfBuilt(env.Case):
    """小窗还没造完，系统的消息就到了。真机上造系统窗口的那一刻 Windows 就来报「挪动了、变大了」，离屏时没有，只能自己补上。"""

    tabs = [env.HOME]

    def test_moved_and_resized_before_it_is_connected(self):
        """2026-12-22 真机：系统窗口刚建好就报一次「挪动了」，小窗还没接上，主人点「拆成独立窗口」两次都没出来。"""
        from PySide6.QtCore import QPoint, QSize
        from PySide6.QtGui import QMoveEvent, QResizeEvent
        from ok.ui.qt.kit.window import KitWindow
        real, told = KitWindow.winId, []

        def early(window):
            if not hasattr(window, "stop_strip"):                     # 框架还在造窗口
                told.append(window)
                window.moveEvent(QMoveEvent(QPoint(30, 40), QPoint(0, 0)))
                window.resizeEvent(QResizeEvent(QSize(700, 500), QSize(640, 480)))
            return real(window)
        home = self.page("HomeTab")
        self.go(home)
        with patch.object(KitWindow, "winId", early, create=True):
            frame = self.host.detach(home)
        self.assertTrue(told)
        self.assertIs(frame, home.window())
        self.assertTrue(home.isVisible())

    def poke(self, window):
        """这一刻把会来的都来一遍。"""
        import ctypes
        from ctypes import wintypes
        from PySide6.QtCore import QEvent, QPoint, QSize, Qt
        from PySide6.QtGui import QMoveEvent, QResizeEvent, QShowEvent, QWindowStateChangeEvent
        from shiboken6 import VoidPtr
        window.moveEvent(QMoveEvent(QPoint(30, 40), QPoint(0, 0)))
        window.resizeEvent(QResizeEvent(QSize(700, 500), QSize(640, 480)))
        window.changeEvent(QEvent(QEvent.Type.ActivationChange))
        window.changeEvent(QWindowStateChangeEvent(Qt.WindowState.WindowNoState))
        window.showEvent(QShowEvent())
        for code in (self.f.WM_NCMOUSEMOVE, self.f.WM_ENTERSIZEMOVE, self.f.WM_MOVING, self.f.WM_EXITSIZEMOVE):
            message = wintypes.MSG()
            message.message = code
            window.nativeEvent(b"windows_generic_MSG", VoidPtr(ctypes.addressof(message), ctypes.sizeof(message)))

    def test_at_every_step(self):
        """2026-12-22 真机：系统窗口刚建好就报一次「挪动了」，小窗还没接上，主人点「拆成独立窗口」两次都没出来。
        从系统窗口建好起，每多一样东西就把几种消息都来一遍，哪一步都不能出错，造好以后照常能用。"""
        from ok.ui.qt.kit.window import KitWindow
        real, steps, busy, test, original = KitWindow.winId, [], [], self, self.f.FloatingWindow

        class Early(original):
            def __setattr__(window, name, value):
                super().__setattr__(name, value)
                if steps and not busy and window.page is None:          # 处理消息时自己也会记东西，不能套着再来
                    steps.append(name)
                    busy.append(name)
                    test.poke(window)
                    busy.clear()

        def born(window):
            if isinstance(window, Early) and not steps:
                steps.append("winId")
                test.poke(window)
            return real(window)
        home = self.page("HomeTab")
        self.go(home)
        with patch.object(self.f, "FloatingWindow", Early), patch.object(KitWindow, "winId", born, create=True):
            frame = self.host.detach(home)
        self.assertEqual("winId", steps[0])
        self.assertTrue({"host", "outline", "stop_strip", "slider"} <= set(steps), steps)
        self.assertIs(frame, home.window())
        self.assertTrue(home.isVisible())
        env.pump(.02)
        self.assertEqual("首页", frame.title_bar.title_label.text())

    def test_it_is_the_only_one(self):
        """别的浮层、抽屉都是窗口里的控件，造的时候不建系统窗口，不会这么早就被叫到。以后多了一种，也要照上面那样试。"""
        import sys
        from ok.ui.qt.kit.window import KitWindow
        ours = {kind.__name__ for name, module in list(sys.modules.items()) if name.startswith("src.ui") for kind in vars(module).values()
                if isinstance(kind, type) and issubclass(kind, KitWindow) and kind.__module__.startswith("src.")}
        self.assertEqual({"FloatingWindow"}, ours)


class TenTimes(env.Case):
    """每一页来回十次：内容不丢，信号不重复收。"""

    tabs = env.ALL

    def listeners(self):
        """事件总线上每个回调各登记了几次，加上主题信号有多少人在听。"""
        from PySide6.QtCore import SIGNAL
        from ok.ui.qt.Communicate import communicate
        from ok.ui.qt.kit.theme import theme
        rows = [(name, len(getattr(communicate, name)._subscribers)) for name in communicate._event_names]
        return rows + [("theme", theme.receivers(SIGNAL("changed()")))]

    def test_every_page(self):
        from ok.ui.qt.shell.lazy_page import LazyPage
        for page in list(self.window._pages.values()):
            if isinstance(page, LazyPage):
                page.page()                                           # 先建好，不然第一次拿出去会多出一整页的控件
            self.go(page)
            self.host.detach(page)                                    # 小窗第一次用到才建，之后一直用它，不算进下面的比较
            self.host.dock(page, show=True)
            env.pump(0.02)
            with self.subTest(page=self.host.stable_key(page)):
                before, listening = page.findChildren(QWidget), self.listeners()
                for _ in range(10):
                    frame = self.host.detach(page)
                    self.assertIs(frame, page.window())
                    self.assertTrue(page.isVisible())
                    env.pump()
                    self.assertTrue(self.host.dock(page, show=True))
                    self.assertIs(self.window, page.window())
                    self.assertTrue(page.isVisible())
                    env.pump()
                self.assertEqual(before, page.findChildren(QWidget))
                self.assertEqual(listening, self.listeners())

    def test_one_press_still_starts_only_once(self):
        home = self.page("HomeTab")
        self.go(home)
        for _ in range(10):
            self.host.detach(home)
            self.host.dock(home, show=True)
        self.task.config["我已了解键鼠模拟的封号风险"] = True
        with patch("ok.ui.qt.tasks.tasks_page.start_task") as started:
            home.go.clicked.emit()
        started.assert_called_once()


class Timers(env.Case):
    tabs = env.ALL

    def back_and_forth(self, page, times=3):
        """正看着这一页的时候，拿出去、放回来几次。"""
        self.go(page)
        for _ in range(times):
            self.host.detach(page)
            env.pump(0.01)
            self.host.dock(page, show=True)
            env.pump(0.01)

    def test_every_page_timer_runs_when_seen_and_stops_when_not(self):
        """首页、AI 接入、日志、诊断都靠显示和隐藏开关定时器。"""
        home, agent, log, check = self.page("HomeTab"), self.page("AgentPanel"), self.window.log_page, self.window.diagnosis_page
        for page, timer in ((home, home.timer), (agent, agent._timer), (log, log.timer), (check, check.timer)):
            with self.subTest(page=type(page).__name__):
                self.go(self.page("ChildAppsTab"))
                self.assertFalse(timer.isActive())
                self.out(page)
                self.assertTrue(timer.isActive())                     # 主窗口看着别的页，它在外面照常刷新
                self.go(self.window.tasks_page)
                self.assertTrue(timer.isActive())
                self.host.dock(page)                                  # 放回去，但主窗口没看着它
                env.pump(0.01)
                self.assertFalse(timer.isActive())
                self.go(page)
                self.assertTrue(timer.isActive())

    def test_moving_a_visible_page_sends_no_show_or_hide_to_project_pages(self):
        page = self.page("HomeTab")
        self.go(page)
        log = env.seen_by(page)
        self.back_and_forth(page)
        self.assertEqual(log, [])
        self.go(self.page("AgentPanel"))
        self.assertEqual(log, ["hide"])                               # 真的切走时照常通知

    def test_docking_into_the_background_sends_exactly_one_hide(self):
        page = self.page("HomeTab")
        self.go(self.page("AgentPanel"))
        log = env.seen_by(page)
        self.out(page)
        self.assertEqual(log, ["show"])
        self.host.dock(page)
        self.assertEqual(log, ["show", "hide"])

    def test_page_that_really_ends_up_hidden_is_told_once(self):
        """兜底：万一搬完后页面真的不见了，要补发一次隐藏，不然它的定时器会一直空转。"""
        page = self.page("HomeTab")
        self.go(page)
        log = env.seen_by(page)
        with self.f._Quiet(page, True):
            page.hide()
            self.assertEqual(log, [])
        self.assertEqual(log, ["hide"])
        self.assertFalse(page.timer.isActive())

    def slow_egg_worker(self, panel):
        """占位的计算线程：一直算，直到有人取消。"""
        class Slow(QThread):
            progress = Signal(str)

            def __init__(self):
                super().__init__(QApplication.instance())
                self.cancel, self.practice = threading.Event(), False

            def run(self):
                self.cancel.wait(20)
        worker = panel.worker = Slow()
        worker.start()

        def stop():
            panel.worker = None
            worker.cancel.set()
            worker.wait()
        self.addCleanup(stop)
        return worker

    def test_egg_calculation_survives_the_move(self):
        """捡蛋点页一收到隐藏就取消计算。拿出去、放回来不能算离开。"""
        page = self.page("EggsTab")
        self.go(page)
        worker = self.slow_egg_worker(page.panel)
        self.back_and_forth(page)
        self.assertFalse(worker.cancel.is_set())
        self.go(self.page("HomeTab"))
        self.assertTrue(worker.cancel.is_set())                       # 真的切走：原来的规则不变

    def test_without_protection_the_calculation_is_cancelled(self):
        """对照：不挡住这一对信号，拿出去一下就把计算取消了。"""
        page = self.page("EggsTab")
        self.go(page)
        worker = self.slow_egg_worker(page.panel)

        class Off:
            def __init__(self, *_a):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                pass
        with patch.object(self.f, "_Quiet", Off):
            self.host.detach(page)
        self.assertTrue(worker.cancel.is_set())

    def test_minimizing_the_window_does_not_cancel_either(self):
        page = self.page("EggsTab")
        frame = self.out(page)
        worker = self.slow_egg_worker(page.panel)
        frame.showMinimized()
        env.pump(0.02)
        self.assertFalse(worker.cancel.is_set())

    def test_field_check_in_habitat_page_survives_the_move(self):
        """现场核对、试走同样靠隐藏停下，它嵌在页面里面一层。"""
        page = self.page("DailyPatrolTab")
        self.go(page)
        fake = page.dialog.worker = NS(mode="selected", cancel=threading.Event(), invalidated=False, check_day=None)
        self.back_and_forth(page)
        self.assertFalse(fake.cancel.is_set() or fake.invalidated)
        self.go(self.page("HomeTab"))
        self.assertTrue(fake.cancel.is_set() and fake.invalidated)
        page.dialog.worker = None

    def test_live_guidance_on_the_map_survives_the_move(self):
        """大地图隐藏时会停掉连续指路并写「已离开地图」。"""
        page = self.page("MapTab")
        self.go(page)
        stopped = []
        page._daily = NS(last=(1, 2), stop=stopped.append, closed="", stations=None)
        page._offline_example = lambda: True
        self.back_and_forth(page)
        self.assertEqual(stopped, [])
        self.go(self.page("HomeTab"))
        self.assertEqual(stopped, ["已离开地图"])
        page._daily = None

    def test_map_event_timer_never_pauses(self):
        """大地图每 100 毫秒取一次事件，跑图记录靠它，页面在哪都不能停。"""
        page, ticks = self.page("MapTab"), []
        page.timer.timeout.disconnect()
        page.timer.timeout.connect(lambda: ticks.append(time.monotonic()))
        page.timer.start(20)
        self.go(page)
        for _ in range(8):
            self.host.detach(page)
            env.pump(0.06)
            self.host.dock(page, show=True)
            env.pump(0.06)
        page.timer.stop()
        self.assertGreater(len(ticks), 25)
        self.assertLess(max(b - a for a, b in zip(ticks, ticks[1:])), 0.5)


class Looks(env.Case):
    def tearDown(self):
        from ok.ui.qt.kit.theme import Theme, theme
        theme.set_theme(Theme.DARK)

    def test_theme_change_reaches_pages_outside_and_after_docking(self):
        """同一页、同一尺寸，在外面换主题和一直留在主窗口换主题，画面逐像素相同。"""
        from ok.ui.qt.kit.theme import Theme, theme
        for name in ("HomeTab", "AgentPanel"):
            page = self.page(name)
            with self.subTest(page=name):
                self.go(page)
                env.pump(0.5)
                theme.set_theme(Theme.LIGHT)
                env.pump(0.05)
                expected, size = page.grab().toImage(), page.size()
                theme.set_theme(Theme.DARK)
                frame = self.host.detach(page)
                frame.resize(size.width(), size.height() + self.f.TITLE_BAR_HEIGHT)
                env.pump(0.05)
                self.assertEqual(page.size(), size)
                theme.set_theme(Theme.LIGHT)                          # 人在外面时换主题
                env.pump(0.05)
                self.assertEqual(page.grab().toImage(), expected)
                self.host.dock(page, show=True)
                env.pump(0.05)
                self.assertEqual(page.grab().toImage(), expected)
                theme.set_theme(Theme.DARK)

    def test_window_shell_follows_the_theme(self):
        from ok.ui.qt.kit.theme import Theme, theme
        frame = self.out(self.page("AgentPanel"))
        dark = frame.grab().toImage().pixelColor(200, 8)
        theme.set_theme(Theme.LIGHT)
        env.pump(0.05)
        light = frame.grab().toImage().pixelColor(200, 8)
        self.assertLess(dark.lightness(), 60)
        self.assertGreater(light.lightness(), 200)

    def test_toast_appears_in_the_window_that_holds_the_page(self):
        from ok.ui.qt.kit import show_toast
        page = self.page("AgentPanel")
        frame = self.out(page)
        toast = show_toast(page, "测试提示", duration=0)
        env.pump(0.02)
        self.assertIs(toast.window(), frame)
        self.assertGreaterEqual(toast.y(), self.f.TITLE_BAR_HEIGHT)    # 在标题栏下面，不挡「放回去」
        self.assertTrue(frame.rect().contains(toast.geometry()))

    def test_unread_toast_moves_back_with_the_page_and_still_works(self):
        from ok.ui.qt.kit import show_toast
        page, pressed = self.page("AgentPanel"), []
        self.out(page)
        toast = show_toast(page, "密码不对", duration=0, action=("重新输入", lambda: pressed.append(1)))
        self.host.dock(page)
        env.pump(0.02)
        self.assertIs(toast.window(), self.window)
        self.assertTrue(toast.isVisible())
        toast.action_button.clicked.emit()
        self.assertEqual(pressed, [1])

    def test_global_notice_stays_in_the_main_window(self):
        for page in ("AgentPanel", "MapTab"):
            self.out(self.page(page))
        self.window.show_notification("跑完了", "自动跑图")
        toasts = self.f.toast_host(self.window).toasts
        self.assertEqual([t.message_label.text() for t in toasts], ["跑完了"])

    def test_confirm_dialog_covers_only_its_own_window(self):
        from ok.ui.qt.kit import Dialog
        page = self.page("AgentPanel")
        frame = self.out(page)
        dialog = Dialog(page, "确定要这样做吗", "测试")
        dialog.open()
        env.pump(0.02)
        self.assertIs(dialog.window(), frame)
        self.assertTrue(frame.rect().contains(dialog.panel.geometry()))
        dialog.reject()

    def test_window_with_an_open_question_refuses_to_go_back(self):
        """确认框是小窗的子控件。小窗先收起来，等在 exec() 里的代码就永远等不到回答。"""
        from ok.ui.qt.kit import confirm
        page, steps = self.page("AgentPanel"), []
        frame = self.out(page)

        def meddle():
            dialog = frame.dialogs()[0]
            QTimer.singleShot(0, dialog.accept)                       # 不管下面怎样都会答完，不让测试挂在 exec() 里
            steps.append(("放回", self.host.dock(page)))
            steps.append(("没放回的", self.host.dock_all()))
            frame.close()                                             # 点叉也一样
            steps.append(("还开着", frame.isVisible()))
            steps.append(self.f.toast_host(frame).toasts[0].message_label.text())
        QTimer.singleShot(30, meddle)
        self.assertTrue(confirm(page, "停止后台桌面？"))
        self.assertEqual(steps, [("放回", False), ("没放回的", 1), ("还开着", True), "里面有问题还没回答，先答完再放回去。"])
        self.assertTrue(self.host.dock(page))

    def test_qt_message_box_belongs_to_the_page_wherever_it_is(self):
        page, seen = self.page("MapTab"), []
        frame = self.out(page)

        def answer():
            box = QApplication.activeModalWidget()
            seen.append((box.parentWidget() is page, box.parentWidget().window() is frame))
            box.reject()
        QTimer.singleShot(30, answer)
        QMessageBox.question(page, "清空覆盖", "测试")
        self.assertEqual(seen, [(True, True)])

    def test_popover_opens_in_the_window(self):
        frame = self.out(self.page("MapTab"))
        env.press(frame.fade_button)
        env.pump(0.02)
        self.assertTrue(frame.fade_card.isVisible())
        frame.slider.setValue(60)
        self.assertAlmostEqual(frame.windowOpacity(), 0.6, places=2)
        self.host.dock(self.page("MapTab"))
        self.assertFalse(frame.fade_card.isVisible())

    def test_opacity_never_goes_invisible(self):
        frame = self.out(self.page("MapTab"))
        frame.set_opacity(0.0)
        self.assertGreater(frame.windowOpacity(), 0.34)               # Qt 按 1/255 取整


class Lazy(env.Case):
    def test_lazy_page_built_outside_and_used_inside(self):
        lazy = self.window.setting_tab
        frame = self.out(lazy)
        real = lazy.page()
        self.assertTrue(real.isVisible())
        self.assertIs(real.window(), frame)
        self.host.dock(lazy, show=True)
        env.pump(0.02)
        self.assertIs(lazy.page(), real)                              # 没有重建，填到一半的内容还在
        self.assertTrue(real.isVisible())

    def test_dragging_while_the_page_is_about_to_build(self):
        """点了设置、动画还没播完就拿走：框架排队的那次建页应当自己作罢。"""
        lazy = self.window.setting_tab
        self.window.switch_to(lazy)
        self.assertFalse(lazy.is_built())
        self.out(lazy)
        real = lazy.page()
        env.pump(0.35)
        self.assertIs(lazy.page(), real)

    def test_text_typed_and_scroll_position_are_kept(self):
        """页面是同一个控件搬来搬去，填的字、选的项都不丢。"""
        page = self.page("MapTab")
        self.go(page)
        page.layers_button.setChecked(True)
        page.search.setText("库库")
        self.out(page)
        self.assertEqual(page.search.text(), "库库")
        self.assertTrue(page.layers.isVisible())
        self.host.dock(page, show=True)
        self.assertEqual(page.search.text(), "库库")
        agent = self.page("AgentPanel")
        self.window.resize(700, 460)
        self.go(agent)
        env.pump(0.3)
        bar = agent.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        place = bar.value()
        self.assertGreater(place, 0)
        for _ in range(10):
            self.host.detach(agent)
            self.host.dock(agent, show=True)
        env.pump(0.02)
        self.assertEqual(place, bar.value())

    def test_shortcut_works_only_where_the_page_is(self):
        """Ctrl+F 是「本控件和子控件内有效」，跟着页面走，两个窗口不会抢。"""
        from PySide6.QtCore import Qt
        page = self.page("MapTab")
        self.out(page)
        self.assertEqual(page.find_key.context(), Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.assertIs(page.find_key.parent(), page)

    def test_no_leftover_event_filters(self):
        """搬完以后，页面自己的隐藏和显示要照常收到。"""
        page = self.page("MapTab")
        self.go(page)
        log = env.seen_by(page)
        self.out(page)
        self.assertEqual(log, [])
        page.hide()
        page.show()
        self.assertEqual(log, ["hide", "show"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
