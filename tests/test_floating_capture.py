"""小窗不抢焦点、一直在最前面、透明度；盖在游戏上时会不会被截进画面、会不会挡住点击；子会话的远程桌面画面。"""
import ctypes
from ctypes import wintypes
import unittest
from unittest.mock import patch

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from tests._floating_env import NS
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget
from shiboken6 import isValid
from src.ui import native
from src.ui.capture_guard import SCREEN_GRABS, Guard, GuardTimer, decide

load_tests = env.own_process(__name__)
WS_POPUP, WS_CHILD, LWA_ALPHA = 0x80000000, 0x40000000, 0x2


def user32():
    user = native.user32()
    user.CreateWindowExW.restype = wintypes.HWND
    user.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, *([ctypes.c_int] * 4),
                                     wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user.SetParent.restype, user.SetParent.argtypes = wintypes.HWND, [wintypes.HWND, wintypes.HWND]
    user.GetParent.restype, user.GetParent.argtypes = wintypes.HWND, [wintypes.HWND]
    user.GetForegroundWindow.restype = user.GetShellWindow.restype = wintypes.HWND
    user.IsWindow.argtypes = user.DestroyWindow.argtypes = [wintypes.HWND]
    user.GetLayeredWindowAttributes.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.POINTER(wintypes.BYTE), ctypes.POINTER(wintypes.DWORD)]
    return user


class Hidden:
    """一个从不显示的窗口：不带 WS_VISIBLE，不出现在桌面和任务栏，用完就销毁。"""

    def __init__(self, ex=0, parent=None, owner=None):
        self.user = user32()
        self.hwnd = self.user.CreateWindowExW(ex, "STATIC", "kibo-test", WS_CHILD if parent else WS_POPUP, 0, 0, 200, 120,
                                              parent or owner, None, None, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())

    def __enter__(self):
        return self.hwnd

    def __exit__(self, *_error):
        if self.user.IsWindow(self.hwnd):
            self.user.DestroyWindow(self.hwnd)


class Windows(unittest.TestCase):
    """真的 Windows 接口，用从不显示的窗口试。native 里的函数离屏时是空操作，这里让它们真的执行。"""

    def setUp(self):
        self.user = user32()
        self.enterContext(patch.object(native, "live", lambda: True))

    def style(self, hwnd):
        return self.user.GetWindowLongW(hwnd, native.GWL_EXSTYLE)

    def affinity(self, hwnd):
        value = wintypes.DWORD()
        self.user.GetWindowDisplayAffinity(hwnd, ctypes.byref(value))
        return value.value

    def test_hiding_from_capture_works_on_every_kind_of_window_we_use(self):
        for ex in (0, native.WS_EX_LAYERED, native.WS_EX_LAYERED | native.WS_EX_TRANSPARENT):
            with self.subTest(ex=hex(ex)), Hidden(ex) as hwnd:
                if ex:
                    self.user.SetLayeredWindowAttributes(hwnd, 0, 200, LWA_ALPHA)
                self.assertTrue(native.hide_from_capture(hwnd, True))
                self.assertEqual(native.WDA_EXCLUDEFROMCAPTURE, self.affinity(hwnd))
                self.assertTrue(native.hide_from_capture(hwnd, False))
                self.assertEqual(0, self.affinity(hwnd))

    def test_only_our_own_windows_can_be_hidden(self):
        shell = self.user.GetShellWindow()
        if not shell:
            self.skipTest("这台电脑没开资源管理器，没有别的程序的窗口可以拿来试")
        ctypes.set_last_error(0)
        self.assertFalse(self.user.SetWindowDisplayAffinity(shell, self.affinity(shell)))     # 写回原值，就算成功也没有变化
        self.assertEqual(5, ctypes.get_last_error())                          # 5 = 拒绝访问

    def test_pin_on_top_does_not_activate_or_show(self):
        with Hidden() as hwnd:
            front = self.user.GetForegroundWindow()
            self.assertTrue(native.topmost(hwnd, True))
            self.assertTrue(self.style(hwnd) & native.WS_EX_TOPMOST)
            self.assertTrue(native.topmost(hwnd, False))
            self.assertFalse(self.style(hwnd) & native.WS_EX_TOPMOST)
            self.assertEqual(front, self.user.GetForegroundWindow())
            self.assertFalse(self.user.IsWindowVisible(hwnd))

    def test_pin_is_checked_and_tried_again(self):
        """前台是别的程序、输入法的隐藏窗口又正好挂在这个窗口名下时，Windows 说成了，其实没给。"""
        def says_yes(hwnd, after, *rest):
            return self.user.SetWindowPos(hwnd, after, *rest) if rest[-1] & native.SWP_NOOWNERZORDER else 1
        with Hidden() as hwnd, patch.object(native, "user32", return_value=NS(SetWindowPos=says_yes, GetWindowLongW=self.user.GetWindowLongW)):
            self.assertTrue(native.topmost(hwnd, True))
            self.assertTrue(self.style(hwnd) & native.WS_EX_TOPMOST)

    def test_pin_brings_an_open_message_box_along(self):
        """第二种办法会把开着的系统提示框压到小窗下面，所以不能一上来就用。最先建的那个窗口用来接住输入法窗口。"""
        with Hidden(), Hidden() as small, Hidden(owner=small) as box:
            self.assertTrue(native.topmost(small, True))
            self.assertTrue(self.style(box) & native.WS_EX_TOPMOST)

    def test_click_through_keeps_the_window_visible(self):
        """分层窗口没设过透明度就整个不画。穿透要靠分层属性，所以得顺手把透明度也设上。"""
        for opacity in (1.0, 0.6):
            with self.subTest(opacity=opacity), Hidden() as hwnd:
                self.assertTrue(native.click_through(hwnd, True, opacity))
                self.assertTrue(self.style(hwnd) & native.WS_EX_TRANSPARENT)
                alpha, flags = wintypes.BYTE(), wintypes.DWORD()
                self.assertTrue(self.user.GetLayeredWindowAttributes(hwnd, None, ctypes.byref(alpha), ctypes.byref(flags)))
                self.assertEqual((round(opacity * 255), LWA_ALPHA), (alpha.value & 0xFF, flags.value))
                self.assertTrue(native.click_through(hwnd, False, opacity))
                self.assertFalse(self.style(hwnd) & native.WS_EX_TRANSPARENT)

    def test_system_frame_is_added_without_activating(self):
        """框架补边框的那一步会激活窗口，小窗一弹出来就抢走游戏的焦点，所以小窗用自己的。"""
        with Hidden() as hwnd:
            front = self.user.GetForegroundWindow()
            with patch.object(native, "user32", return_value=NS(
                    GetWindowLongW=self.user.GetWindowLongW, SetWindowLongW=self.user.SetWindowLongW,
                    SetWindowPos=lambda *args: calls.append(args) or self.user.SetWindowPos(*args))):
                calls = []
                native.add_frame(hwnd)
            self.assertTrue(calls and all(args[-1] & native.SWP_NOACTIVATE for args in calls))
            self.assertEqual(front, self.user.GetForegroundWindow())
            wanted = 0x00C00000 | 0x00040000 | 0x00020000 | 0x00010000 | 0x00080000     # 标题、可改大小、最小化、最大化、系统菜单
            self.assertEqual(wanted, self.user.GetWindowLongW(hwnd, -16) & wanted)

    def test_destroying_the_shell_kills_the_remote_desktop_picture(self):
        """远程桌面画面是挂在顶层窗口上的原生子窗口。小窗只藏不销毁，就是为了它。"""
        for destroy in (False, True):
            with self.subTest(destroy=destroy), Hidden() as main, Hidden() as shell, Hidden(parent=main) as child:
                self.user.SetParent(child, shell)
                self.assertEqual(shell, self.user.GetParent(child))
                if destroy:
                    self.user.DestroyWindow(shell)
                self.assertEqual(not destroy, bool(self.user.IsWindow(child)))


class Rules(unittest.TestCase):
    def test_project_only_uses_captures_that_ignore_other_windows(self):
        from src.config import config
        methods = config["windows"]["capture_method"]
        self.assertEqual(methods, ["WGC", "BitBlt_RenderFull", "BitBlt"])
        self.assertFalse(set(methods) & set(SCREEN_GRABS))
        self.assertNotIn("top_hwnd_class", config["windows"])                 # 不会把别的窗口拼进画面

    def test_framework_capture_code_still_works_the_way_we_think(self):
        """框架升级后这几处要是变了，「小窗不会进识别画面」这句话就要重新核对。"""
        import inspect
        from ok.device.capture_methods import bitblt, bitblt_utils, desktop_duplication, windows_graphics
        self.assertIn("CreateForWindow", inspect.getsource(windows_graphics.WindowsGraphicsCaptureMethod))
        self.assertIn("GetWindowDC(hwnd)", inspect.getsource(bitblt_utils.capture_by_bitblt))
        self.assertIn("GetDC(0)", inspect.getsource(bitblt_utils.capture_desktop_by_bitblt))
        self.assertIn("capture_desktop_by_bitblt", inspect.getsource(bitblt.ForegroundBitBltCaptureMethod))
        self.assertIn("Overlapping windows will show up", desktop_duplication.DesktopDuplicationCaptureMethod.description)

    def test_decision_table(self):
        rows = [  # 子会话, 截图方式, 任务在跑, 盖住游戏 -> 鼠标穿过去, 截屏看不到
            (True, "ChildSession", True, True, False, False),
            (False, "WGC", True, True, True, False),
            (False, "WGC", False, True, False, False),
            (False, "WGC", True, False, False, False),
            (False, "BitBlt", True, True, True, False),
            (False, "DXGI", True, True, True, True),
            (False, "mss", False, True, False, True)]
        for child, capture, running, covers, through, hidden in rows:
            with self.subTest(capture=capture, running=running, covers=covers):
                self.assertEqual(decide(child_session=child, capture=capture, running=running, covers=covers), Guard(through, hidden))


class Desktop(env.Case):
    """玩家直接在自己桌面上玩，没用子会话。"""

    capture = "WGC"

    def setUp(self):
        super().setUp()
        self.env.devices.hwnd_window = NS(exists=True, x=0, y=0, width=1920, height=1080, hwnd=1)
        self.guard = self.host.guard = GuardTimer(self.host, self.env.devices, self.env.executor)
        self.frame = self.out(self.page("MapTab"))
        self.note = lambda: self.frame.warning

    def test_running_task_makes_a_covering_window_click_through(self):
        self.frame.setGeometry(400, 300, 700, 500)
        self.env.executor.current_task = self.task
        with patch.object(native, "click_through") as through, patch.object(native, "hide_from_capture") as hidden:
            self.guard.check()
            self.assertTrue(self.frame.through)
            self.assertEqual("跑图中，鼠标会穿过去。要停按 F9", self.note())
            self.guard.check()
            through.assert_called_once()                                      # 状态没变就不反复设
            self.frame.setGeometry(2700, 300, 700, 500)                       # 挪到副屏，不用等下一秒
            self.assertFalse(self.frame.through)
            self.assertEqual("", self.note())
            hidden.assert_not_called()

    def test_badge_names_the_key_the_user_really_has(self):
        """停止键能在设置里改成 F10 到 F12，也能关掉。写死 F9 的话，改过的人照着按没有用。"""
        self.frame.setGeometry(400, 300, 700, 500)
        self.env.executor.current_task = self.task
        options = self.window.run_bar.basic_options
        self.addCleanup(options.__setitem__, "Start/Stop", options["Start/Stop"])
        for key, expected in (("F9", "要停按 F9"), ("F11", "要停按 F11"), ("None", "要停到主窗口点「停止」")):
            options["Start/Stop"] = key
            self.guard.check()                                                # 一直在跑，中途改键也要跟着变
            self.assertTrue(self.note().endswith(expected), self.note())

    def test_pausing_gives_the_mouse_back(self):
        self.frame.setGeometry(400, 300, 700, 500)
        self.env.executor.current_task = self.task
        self.guard.check()
        self.env.executor.paused = True
        self.guard.check()
        self.assertFalse(self.frame.through)

    def test_put_back_and_taken_out_again_can_be_used(self):
        """盖着游戏时放回去，再拿出来不能还是点不到。"""
        self.frame.setGeometry(400, 300, 700, 500)
        self.env.executor.current_task = self.task
        self.guard.check()
        self.host.dock(self.page("MapTab"))
        self.assertFalse(self.frame.through)
        self.assertEqual("", self.note())

    def test_child_session_needs_no_protection_at_all(self):
        self.frame.setGeometry(400, 300, 700, 500)
        self.env.executor.current_task = self.task
        self.env.devices.capture = "ChildSession"
        self.guard.check()
        self.assertFalse(self.frame.through or self.frame.hidden_from_capture)


class Manners(env.Case):
    def test_windows_ask_the_system_not_to_activate_them(self):
        frame = self.out(self.page("MapTab"))
        self.assertTrue(frame.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        # Qt 的 Windows 部分读的就是窗口上的这个属性，读到就用「显示但不激活」的方式打开
        self.assertTrue(frame.windowHandle().property("_q_showWithoutActivating"))

    def test_buttons_have_names_for_screen_readers(self):
        frame = self.out(self.page("MapTab"))
        bar = frame.title_bar
        self.assertEqual(("放回去", "放回去"), (bar.close_button.accessibleName(), bar.close_button.toolTip()))
        for button in (frame.pin_button, frame.fade_button, bar.minimize_button, bar.maximize_button):
            self.assertTrue(button.accessibleName())

    def test_framework_frame_step_is_replaced(self):
        """框架改了这个名字的话，我们不激活的那一版就不会被调到，要重新接。"""
        from ok.ui.qt.kit.window import KitWindow
        self.assertTrue(callable(getattr(KitWindow, "_init_native_frame", None)))
        page = self.page("MapTab")
        with patch.object(native, "add_frame") as added:
            self.out(page)
        added.assert_called_once()

    def test_restoring_at_startup_never_raises_or_activates(self):
        page = self.page("MapTab")
        frame = self.out(page)
        self.host.dock(page)
        self.host.store.spot("panel:map").open = True
        with patch.object(frame, "raise_") as lifted, patch.object(frame, "activateWindow") as activated:
            self.assertEqual(self.host.restore(), [page])
        lifted.assert_not_called()
        activated.assert_not_called()

    def test_pin_does_not_hide_or_rebuild_the_window(self):
        """Qt 自带的 setWindowFlag 会先藏一下窗口，页面跟着停一下，还会丢掉 KitWindow 的边框。"""
        page = self.page("AgentPanel")
        frame = self.out(page)
        log, flags = env.seen_by(page), frame.windowFlags()
        with patch.object(native, "topmost") as pin:
            env.press(frame.pin_button)                                       # 第一次拿出去就在最前面，点一下取消
            pin.assert_called_once_with(int(frame.winId()), False)
            env.press(frame.pin_button)
            pin.assert_called_with(int(frame.winId()), True)
        self.assertTrue(frame.pinned and page.isVisible())
        self.assertEqual((log, frame.windowFlags()), ([], flags))
        frame.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)         # 对照
        self.assertEqual(log, ["hide"])
        self.assertFalse(frame.isVisible())


def fake_rdp_type():
    """框架真的 RdpView，只把最底层几个系统调用换成记录。不会建远程桌面控件，不会连接。"""
    from ok.ui.qt.child_session.rdp_view import RdpView

    class Recorded(RdpView):
        def __init__(self):
            super().__init__()
            self._hwnd, self._session_active, self.is_connected = 777, True, True

        def _win32_set_parent(self, _hwnd):
            pass

        def _win32_show(self, _visible):
            pass

        def _win32_move(self, *_rect):
            pass

        def _win32_clear_region(self):
            return True

        def _win32_set_region(self, _visible, _ratio):
            return True

        def dispose(self):
            self._set_app_filter(False)
            self._hwnd = None
    return Recorded


class ChildSession(env.Case):
    def setUp(self):
        super().setUp()
        self.child = QWidget()
        self.child.setObjectName("child_session_page")
        self.child.setProperty("skip_transition", True)
        self.child.view = fake_rdp_type()()
        QVBoxLayout(self.child).addWidget(self.child.view)
        self.window.add_page(self.child, "monitor", "子会话", "run")
        self.addCleanup(self.child.view.dispose)
        self.go(self.child)

    def test_connected_session_page_has_to_stay(self):
        """换窗口会不会把远程桌面弄断，离屏看不出来。断了正在跑的任务就停了，所以先不让拿。"""
        self.window.child_session_tab = self.child
        self.host.set_unlocked(True)
        self.assertFalse(self.host.strip.out_button.isEnabled())
        self.assertEqual("连着的时候先不能拿出去", self.host.strip.out_button.toolTip())
        self.assertIsNone(self.host.detach(self.child, user=True))
        self.assertIs(self.child.window(), self.window)
        self.assertEqual("连着的时候先不能拿出去", self.f.toast_host(self.window).toasts[0].message_label.text())

    def test_can_be_taken_out_once_disconnected(self):
        self.window.child_session_tab = self.child
        self.host.set_unlocked(True)
        self.child.view.is_connected = False
        env.pump(1.2)
        self.assertTrue(self.host.strip.out_button.isEnabled())
        self.out(self.child)

    def test_picture_follows_the_page_if_we_ever_allow_it(self):
        """放开限制后，框架自己会把远程桌面画面改挂到小窗上；放回后台时画面还挂在小窗上，小窗不能销毁。"""
        view, main = self.child.view, int(self.window.winId())
        self.assertEqual(view._parent_hwnd, main)
        frame = self.out(self.child)
        self.assertEqual(view._parent_hwnd, int(frame.winId()))
        self.go(self.page("HomeTab"))
        self.host.dock(self.child)
        env.pump(0.05)
        self.assertEqual(view._parent_hwnd, int(frame.winId()))               # 页面藏着，画面还挂在小窗上
        self.assertTrue(isValid(frame) and not frame.isVisible())
        self.go(self.child)
        self.assertEqual(view._parent_hwnd, main)


if __name__ == "__main__":
    unittest.main(verbosity=2)
