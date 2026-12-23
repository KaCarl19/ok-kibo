"""小提示放在哪：不压住看得见的按钮，画面变了跟着让，点它一下就收。"""
import unittest

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QPushButton, QWidget

from tests import _floating_env as env
from tests.test_shell import Shelled

load_tests = env.own_process(__name__)


class Places(unittest.TestCase):
    """只摆几个按钮的空窗口。"""

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")

    def setUp(self):
        from src.ui.panels.toasts import Toasts
        env.app()
        self.window, self.buttons = QWidget(), []
        self.window.resize(1000, 700)
        top = QWidget(self.window)
        top.setGeometry(0, 0, 1000, 96)
        self.toasts = Toasts(self.window, top)
        self.window.show()
        self.addCleanup(lambda: (self.window.hide(), self.window.deleteLater(), env.pump()))

    def button(self, *rect):
        button = QPushButton(self.window)
        button.setGeometry(*rect)
        button.show()
        self.buttons.append(button)
        return button

    def say(self, words="收起来了"):
        from ok.ui.qt.kit.feedback import show_toast
        toast = show_toast(self.window, words, duration=0)
        env.pump()
        return toast

    def test_the_order(self):
        """底下正中 → 右下 → 左下 → 状态条下面 → 从下往上找。"""
        toast = self.say()
        self.assertLess(toast.width(), 300, "几个字的话不占 560 宽")
        low = 700 - 16 - toast.height()
        middle = (1000 - toast.width()) // 2
        self.assertEqual(QPoint(middle, low), toast.pos())
        for block, want in (((490, 650, 20, 20), QPoint(1000 - 16 - toast.width(), low)), ((960, 650, 20, 20), QPoint(16, low)),
                            ((20, 650, 20, 20), QPoint(middle, 104)), ((490, 110, 20, 20), None)):
            self.button(*block)
            self.toasts.layout()
            if want is not None:
                self.assertEqual(want, toast.pos(), block)
        self.assertEqual(middle, toast.x())
        self.assertFalse(any(toast.geometry().intersects(button.geometry()) for button in self.buttons))

    def test_long_words_wrap_and_are_all_there(self):
        words = "这句话很长。" * 20
        for width in (1000, 340):
            self.window.resize(width, 700)
            toast = self.say(words)
            label = toast.message_label
            self.assertEqual(min(560, width - 32), toast.width())
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
            self.assertTrue(self.window.rect().contains(toast.geometry()))
            toast.close()

    def test_only_what_can_be_pressed_counts(self):
        toast = self.say()
        home = toast.pos()
        gray, hidden = self.button(490, 650, 20, 20), self.button(520, 650, 20, 20)
        gray.setEnabled(False)
        hidden.hide()
        self.toasts.layout()
        self.assertEqual(home, toast.pos())
        gray.setEnabled(True)
        self.toasts.layout()
        self.assertNotEqual(home, toast.pos())

    def test_stays_put_once_it_is_out_of_the_way(self):
        """底下那颗按钮变灰了，小提示不跳回去：手正要去点它上面的「撤销」。窗口变大小才重新找。"""
        below = self.button(490, 650, 20, 20)
        toast = self.say()
        spot = toast.pos()
        below.setEnabled(False)
        self.toasts.layout()
        self.assertEqual(spot, toast.pos())
        self.window.resize(900, 640)
        env.pump()
        self.assertEqual(640 - 16 - toast.height(), toast.y())
        self.assertEqual((900 - toast.width()) // 2, toast.x())
        self.assertLess(toast.width(), 300, "窗口一变大小框架又会撑回 560")

    def test_full_of_buttons_covers_as_little_as_it_can(self):
        for y in range(100, 700, 20):
            for x in range(0, 1000, 100):
                if y != 400:
                    self.button(x, y, 100, 20)
        toast = self.say()
        self.assertTrue(toast.isVisible() and self.window.rect().contains(toast.geometry()))
        self.assertTrue(toast.geometry().intersects(QRect(0, 400, 1000, 20)), "挑有空的那一段")

    def test_two_at_once_do_not_overlap(self):
        one, two = self.say("一"), self.say("二")
        self.assertFalse(one.geometry().intersects(two.geometry()))

    def test_said_while_the_window_was_away(self):
        """主窗口收在右下角的时候弹的：露面以后照样在底下，不盖在左上角。"""
        self.window.hide()
        toast = self.say()
        self.window.show()
        env.pump()
        self.toasts.layout()
        self.assertEqual([toast], self.toasts.host.toasts)
        self.assertEqual(700 - 16 - toast.height(), toast.y())

    def test_one_press_puts_it_away(self):
        toast = self.say()
        env.press(toast.message_label)
        env.pump()
        self.assertEqual([], self.toasts.host.toasts)

    def test_given_back(self):
        """新外壳没装上时要还给框架自己摆。"""
        toast = self.say()
        self.toasts.release()
        self.toasts.host.layout()
        self.assertLess(toast.y(), 100)


class Real(Shelled):
    """真的外壳：每一页、几种大小，收起来的提示都不压住按钮。"""
    tabs = [env.HOME, env.MAP]

    def covered(self, window):
        """被小提示压住的按钮。"""
        from PySide6.QtWidgets import QAbstractButton
        from ok.ui.qt.kit.feedback import toast_host
        bad = []
        for toast in toast_host(window).toasts:
            for button in window.findChildren(QAbstractButton):
                if button.isVisible() and button.isEnabled() and not toast.isAncestorOf(button) and not button.visibleRegion().isEmpty():
                    part = toast.geometry() & QRect(button.mapTo(window, QPoint(0, 0)), button.size())
                    if part.width() > 4 and part.height() > 4:
                        bad.append(button.accessibleName() or button.text())
        return bad

    def test_no_button_is_covered(self):
        self.now()
        for mode, page, size in (("simple", "home", (1280, 800)), ("simple", "setting", (1280, 800)), ("advanced", "auto", (1500, 900)),
                                 ("advanced", "found", (1280, 760)), ("simple", "home", (1000, 660))):
            self.window._kibo_mode.choose(mode)
            self.window.setGeometry(40, 40, *size)
            self.shell.go(page)
            self.shell.toast(f"{page} 上说一句", undo=True)
            env.pump()
            with self.subTest(page=page, size=size, mode=mode):
                self.assertEqual([], self.covered(self.window))

    def test_stays_out_of_the_way_after_turning_the_page(self):
        self.now()
        self.window.setGeometry(40, 40, 1280, 800)
        self.shell.toast("说一句", undo=True)
        for page in ("setting", "home", "found"):
            self.shell.go(page)
            self.shell.beat()
            env.pump()
            self.assertEqual([], self.covered(self.window), page)

    def test_said_from_the_corner_while_the_window_was_away(self):
        """主窗口收在右下角，从图标上点了「小窗全部放回去」，马上打开主窗口：那句话已经在底下正中，不先贴在左上角压着标题栏。"""
        from ok.ui.qt.kit.feedback import toast_host
        self.now()
        self.window.setGeometry(40, 40, 1280, 800)
        self.out(self.shell.content("home/today"), user=True)
        self.window.hide()
        self.shell.refresh()
        self.shell.tray.dock.trigger()
        self.window.show()
        toast = toast_host(self.window).toasts[-1]
        self.assertGreater(toast.y(), 400)
        env.pump()
        env.press(toast.message_label)
        env.pump()
        self.assertEqual([], self.says(), "点一下就收")

    def test_small_window(self):
        self.now(**self.RUN)
        frame = self.out(self.shell.content("home/today"), user=True)
        frame.setGeometry(100, 100, 420, 420)
        from ok.ui.qt.kit.feedback import show_toast
        show_toast(frame, "里面有问题还没回答，先答完再放回去。", tone="warning")
        env.pump()
        stop = frame.stop_strip.stop_button
        toast = frame.toasts.host.toasts[0]
        self.assertFalse(toast.geometry().intersects(QRect(stop.mapTo(frame, QPoint(0, 0)), stop.size())), "停止随时点得到")
        self.assertEqual([], self.covered(frame))


if __name__ == "__main__":
    unittest.main()
