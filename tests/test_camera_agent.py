import contextlib
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from pathlib import Path

from src.kibo import camera_agent as ca, helpers_alive


class FakeBackend:
    def __init__(self):
        self.events = []

    def key(self, vk, down):
        self.events.append(("key", vk, down))

    def move_relative(self, dx, dy):
        self.events.append(("move", dx, dy))

    def click(self, nx, ny, expires=None):
        self.events.append(("click", nx, ny, *(() if expires is None else (expires,))))

    def hover(self, nx, ny):
        self.events.append(("hover", nx, ny))

    def drag(self, x1, y1, x2, y2, seconds):
        self.events.append(("drag", x1, y1, x2, y2, seconds))

    def launcher_click(self, nx, ny, expected_window, expires):
        self.events.append(("launcher_click", nx, ny, tuple(expected_window), expires))


class KeyMapTests(unittest.TestCase):
    def test_guarded_wheel_checks_for_user_input_even_if_cursor_returned(self):
        fake = Mock()
        wheel_event = Mock()
        fake.user32 = Mock(mouse_event=wheel_event)
        fake._game_point.return_value = (215,375)
        fake.user32.WindowFromPoint.return_value = 17
        fake.user32.GetAsyncKeyState.return_value = 0
        saved = [17]
        def last(pointer):
            pointer._obj.dwTime = saved[0]
            return True
        fake.user32.GetLastInputInfo.side_effect = last
        def run(action, previous=None):
            return ca.SendInputBackend.card_page(fake,action,[17,1280,720],previous,ca.time.monotonic()+1)
        remembered = run("card_hover")
        self.assertEqual(remembered,((215,375),17))
        saved[0] = 18
        with self.assertRaises(ValueError):
            run("card_down",remembered)
        saved[0] = 17
        fake.user32.WindowFromPoint.return_value = 21
        with self.assertRaises(ValueError):
            run("card_down",remembered)
        fake.user32.WindowFromPoint.return_value = 17
        fake._game_point.return_value = (225,375)
        with self.assertRaises(ValueError):
            run("card_down",remembered)
        wheel_event.assert_not_called()
        fake._game_point.return_value = (215,375)
        run("card_back",run("card_down",remembered))
        self.assertEqual([x.args for x in wheel_event.call_args_list],
                         [(0x0800,0,0,-120,0),(0x0800,0,0,120,0)])
        fake._move_abs.assert_called_once()

    def test_names(self):
        self.assertEqual(ca.vk_code("w"), ord("W"))
        self.assertEqual(ca.vk_code("3"), ord("3"))
        self.assertEqual(ca.vk_code("space"), 0x20)
        self.assertEqual(ca.vk_code("ESC"), 0x1B)
        self.assertEqual(ca.vk_code("f5"), 0x74)
        self.assertEqual(ca.vk_code("`"), 0xC0)             # 星结界面翻一页卡的「~」，数字 1 左边那个
        with self.assertRaises(ValueError):
            ca.vk_code("win")


class ProjectIdentityTests(unittest.TestCase):
    def test_root_preserves_checkout_path_alias_for_child_session_identity(self):
        launch_path = Path(ca.__file__).absolute().parents[2]
        self.assertEqual(ca.ROOT, launch_path)


class PriorityTests(unittest.TestCase):
    """后台桌面的程序由系统计划任务带起来，天生低一档，电脑一忙就分不到处理器。"""

    class Proc:
        def __init__(self, name, error=None):
            self._name, self.error, self.level = name, error, None

        def name(self):
            return self._name

        def nice(self, level):
            if self.error:
                raise self.error
            self.level = level

    def raised(self, *chain):
        me = chain[0]
        me.parents = lambda: list(chain[1:])
        with patch("psutil.Process", return_value=me):
            return ca.raise_priority()

    def test_helper_and_the_frameworks_agent_are_raised(self):
        import psutil
        names = "pythonw.exe", "pythonw.exe", "pythonw.exe", "explorer.exe", "pythonw.exe"
        chain = [self.Proc(name) for name in names]          # 自己、它的外壳、框架的代理；再往上不是我们的
        self.assertEqual(3, self.raised(*chain))
        self.assertEqual([psutil.ABOVE_NORMAL_PRIORITY_CLASS] * 3 + [None] * 2, [proc.level for proc in chain])

    def test_refusal_never_stops_the_helper(self):
        chain = [self.Proc("pythonw.exe"), self.Proc("pythonw.exe", PermissionError("不让调"))]
        with patch.object(ca, "_log") as log:
            self.assertEqual(1, self.raised(*chain))
        self.assertIn("PermissionError", log.call_args.args[0])


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.t = [0.0]
        self.backend = FakeBackend()
        self.server = ca.InputServer(self.backend, "tok", clock=lambda: self.t[0])

    def tap(self, seconds):
        return self.server.handle({"cmd": "tap", "key": "w", "seconds": seconds})

    def test_default_tap_uses_high_resolution_elapsed(self):
        # Windows Python 3.12 的 GetTickCount64 常把 65 ms 量成 62 或 63 ms。
        now = [40.]
        with patch.object(ca.time, "perf_counter", side_effect=lambda: now[0]), \
                patch.object(ca.time, "monotonic", side_effect=lambda: int(now[0]*64)/64):
            server = ca.InputServer(self.backend, "tok")
            server.sleep = lambda seconds: now.__setitem__(0, now[0]+seconds+.0002)
            result = server.handle({"cmd": "tap", "key": "m", "seconds": .065})
            self.assertAlmostEqual(ca.tap_seconds(result, .065), .0652, places=7)
            self.assertEqual(self.backend.events, [("key", ord("M"), True), ("key", ord("M"), False)])
            self.assertFalse(server.held)

    def test_strict_timer_capability_requires_fine_monotonic_clock(self):
        default = ca.InputServer(self.backend, "tok")
        self.assertIs(default.handle({"cmd": "ping"})["precise_timer_v1"], True)
        self.assertIs(self.server.handle({"cmd": "ping"})["precise_timer_v1"], False)
        for steady, resolution in ((False, 1.e-7), (True, .015625)):
            with patch.object(ca.time, "get_clock_info", return_value=Mock(
                    monotonic=steady, resolution=resolution)):
                self.assertIs(default.handle({"cmd": "ping"})["precise_timer_v1"], False)

    def test_actual_early_and_late_release_still_fail(self):
        for duration in (.0625, .063, .2151):
            with self.subTest(duration=duration):
                self.t[0] = 0.
                self.server.sleep = lambda seconds: self.t.__setitem__(0, duration)
                reply = self.tap(.065)
                self.assertIn("error", reply)
                self.assertAlmostEqual(reply["held_seconds"], duration, places=7)
                self.assertFalse(self.server.held)
                with self.assertRaises(ca.ChildInputError):
                    ca.tap_seconds({"ok": True, "held_seconds": duration}, .065)

    def test_ping_advertises_restricted_launcher_click(self):
        reply = self.server.handle({"cmd": "ping"})
        self.assertIs(reply["launcher_click_v1"], True)
        self.assertEqual(reply["version"], ca.VERSION)

    def test_popup_refusal_names_the_window_kind_without_its_title(self):
        note = ca._popup_note("Qt5QWindowToolTipSaveBits" + "x" * 80, 0, 220, 36)
        self.assertIn("可见=否", note)
        self.assertIn("220x36", note)
        self.assertIn("Qt5QWindowToolTipSaveBits", note)
        self.assertLess(len(note), 90)
        self.assertIn("可见=是", ca._popup_note("#32770", 1, 400, 200))

    def test_launcher_without_owned_window_is_not_a_popup(self):
        # 实机 2026-12-21：启动器没有弹窗时系统返回空句柄，不是启动器自己。
        self.assertFalse(ca._owned_popup(7, 0))
        self.assertFalse(ca._owned_popup(7, None))
        self.assertFalse(ca._owned_popup(7, 7))
        self.assertTrue(ca._owned_popup(7, 9))

    def test_only_foreign_windows_in_this_session_are_closed(self):
        # 主人 2026-12-21：「游戏启动器以外的窗口直接无视…如果挡住了直接关闭」。
        for cls, exe in (("Notepad", "notepad.exe"), ("#32770", "someapp.exe"), ("Chrome_WidgetWin_1", "chrome.exe")):
            self.assertEqual(ca._blocker_action(cls, exe, True), "close", (cls, exe))
        # 启动器自己的窗口、游戏本体、桌面壳层、别的会话里的窗口都不关，照旧停下。
        for cls, exe, same in (("#32770", "launcher.exe", True), ("Qt5Window", "LAUNCHER.EXE", True),
                               ("UnityWndClass", "AzurPromilia.exe", True), ("UnityWndClass", "azurpromiliajp.exe", True),
                               ("Progman", "explorer.exe", True), ("Shell_TrayWnd", "explorer.exe", True),
                               ("WorkerW", "explorer.exe", True), ("Notepad", "notepad.exe", False),
                               ("Notepad", "", True), ("", "notepad.exe", True)):
            self.assertNotEqual(ca._blocker_action(cls, exe, same), "close", (cls, exe, same))

    def test_launcher_click_requires_exact_short_lived_request(self):
        window = [7, 1920, 1080]
        self.t[0] = 10.0
        reply = self.server.handle({"cmd": "launcher_click", "x": .7, "y": .75,
                                    "expected_window": window, "expires": ca.time.monotonic() + 1.0})
        self.assertEqual(reply, {"ok": True, "launcher_click_v1": True})
        self.assertEqual(self.backend.events[0][:4], ("launcher_click", .7, .75, (7, 1920, 1080)))

        self.backend.events.clear()
        for message in (
            {"cmd": "launcher_click", "x": .7, "y": .75,
             "expected_window": window, "expires": ca.time.monotonic() + 3.0},
            {"cmd": "launcher_click", "x": .7, "y": .75,
             "expected_window": window, "expires": ca.time.monotonic() - 1.0},
            {"cmd": "launcher_click", "x": .7, "y": .75,
             "expected_window": window, "expires": ca.time.monotonic() + 1.0, "extra": True},
        ):
            self.assertIn("error", self.server.handle(message))
        self.assertEqual(self.backend.events, [])

    def click_after_closing(self, closing_seconds):
        import ctypes
        backend = ca.SendInputBackend.__new__(ca.SendInputBackend)
        now = [100.]
        backend.user32 = Mock()
        backend.user32.GetAsyncKeyState.return_value = 0

        def cursor(ref):
            ref.x, ref.y = 100, 100
            return True
        backend.user32.GetCursorPos.side_effect = cursor
        backend._launcher_snapshot = lambda expected: (7, 1920, 1080)

        def hit_test(hwnd, width, height, nx, ny, clear=False):
            if clear:
                now[0] += closing_seconds  # 关遮挡窗口花掉的时间
            return (100, 100)
        backend._launcher_hit_test = hit_test
        backend._move_abs = lambda x, y: None
        with patch.object(ca.time, "monotonic", lambda: now[0]), patch.object(ca.time, "sleep"), \
                patch.object(ctypes, "byref", lambda v: v):
            failure = None
            try:
                backend.launcher_click(.5, .5, [7, 1920, 1080], now[0] + 1.5)
            except ValueError as error:
                failure = error
        # 只按名字查调用记录，不直接碰系统输入接口（安全边界检查不允许测试里出现）。
        presses = [c[1] for c in backend.user32.method_calls if c[0] == "mouse_event"]
        return presses, failure

    def test_launcher_click_rechecks_expiry_after_closing_blockers(self):
        # 审查 2026-12-21：关遮挡窗口最多等 3×0.8 秒，原来只在进门时查一次 2 秒有效期，过期了还会点
        presses, error = self.click_after_closing(2.4)
        self.assertIsNotNone(error)
        self.assertEqual(presses, [])

    def test_launcher_click_within_its_window_still_clicks(self):
        presses, error = self.click_after_closing(.5)
        self.assertIsNone(error)
        self.assertIn((0x0002, 0, 0, 0, 0), presses)

    def test_invalid_tap_never_presses(self):
        for seconds in (True, "1", -1, 1.81, 2, 3, 4, float("nan"), float("inf")):
            self.assertIn("error", self.tap(seconds))
        self.assertFalse(self.backend.events)

    def test_tap_measured_and_overrun(self):
        self.server.sleep = lambda dt: self.t.__setitem__(0, dt + .03)
        result = self.tap(1.8)
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["held_seconds"], 1.83)
        self.server.sleep = lambda dt: self.t.__setitem__(0, 3.)
        self.assertIn("error", self.tap(.1))
        self.assertFalse(self.server.held)

    def test_watchdog_and_repress(self):
        def race(dt):
            self.assertIn("error", self.tap(.2))
            self.assertIn("error", self.server.handle({"cmd": "key_down", "key": "w"}))
            self.t[0] = 2.1
            self.assertTrue(self.server.watchdog_tick())
            self.server.handle({"cmd": "key_down", "key": "w"})
        self.server.sleep = race
        result = self.tap(1.8)
        self.assertIn("error", result)
        self.assertEqual(result["held_seconds"], 2.1)
        self.assertEqual(self.server.held, {ord("W")})
        self.assertEqual(self.backend.events[-1], ("key", ord("W"), True))

    def test_early_release_measured(self):
        def release(dt):
            self.t[0] = .42
            self.server.release_all()
            self.t[0] = dt
        self.server.sleep = release
        result = self.tap(1.6)
        self.assertIn("error", result)
        self.assertEqual(result["held_seconds"], .42)
        self.assertFalse(self.server.held)

    def test_release_failure_no_false_receipt(self):
        self.server.sleep = lambda dt: self.t.__setitem__(0, dt)
        with patch.object(self.backend, "key", side_effect=[None, OSError()]):
            result = self.tap(.4)
        self.assertIn("error", result)
        self.assertIsNone(result["held_seconds"])
        self.assertTrue(self.server.held)
        self.assertIn("error", self.server.handle({"cmd": "key_down", "key": "d"}))
        self.server.handle({"cmd": "ping"})
        self.assertTrue(self.server.watchdog_tick())
        self.assertFalse(self.server.held)
        self.assertFalse(self.server.pending_up)

    def test_clock_faults_always_release(self):
        for value in (float("nan"), float("inf"), -1, None, False):
            with self.subTest(value=value):
                self.t[0] = 0
                self.server.sleep = lambda dt: self.t.__setitem__(0, value)
                self.assertIn("error", self.tap(.1))
                self.assertFalse(self.server.held)
                self.assertFalse(self.server.taps)
        self.server.clock = Mock(side_effect=OSError())
        self.backend.events.clear()
        self.assertIn("error", self.tap(.1))
        self.assertFalse(self.backend.events)

    def test_tap_failure_cleans_up(self):
        with patch.object(self.backend, "key", side_effect=[OSError(), None]) as key:
            self.assertIn("error", self.tap(.2))
            self.assertEqual(key.call_count, 2)
            key.assert_called_with(ord("W"), False)
        self.server.sleep = Mock(side_effect=InterruptedError())
        with self.assertRaises(InterruptedError):
            self.tap(.2)
        self.assertFalse(self.server.taps or self.server.held)

    def test_client_checks_request_before_connect_and_receipt_tolerance(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        client = ca.ChildInputClient(project_dir=temp.name, conn_file=Path(temp.name) / "mock.json")
        client._connect = Mock()
        client._roundtrip = Mock()
        for seconds in (True, 1.81, float("nan")):
            with self.assertRaises(ca.ChildInputError):
                client.call("tap", key="w", seconds=seconds)
        client._connect.assert_not_called()
        client._roundtrip.assert_not_called()
        client.sock, client.on_fail = Mock(), Mock()
        for value in (True, "0.5", .498, .651, float("inf"), float("nan"), None):
            with self.subTest(value=value), self.assertRaises(ca.ChildInputError):
                client._roundtrip.return_value = {"ok": True, "held_seconds": value}
                client.call("tap", key="w", seconds=.5)
        self.assertEqual(7, client.on_fail.call_count, "没做成的也要记一笔，日志里才看得出最后一下是错的")
        self.assertEqual(("tap", {"key": "w", "seconds": .5}), client.on_fail.call_args.args[:2])
        for value in (.499, .5, .65):
            client._roundtrip.return_value = {"ok": True, "held_seconds": value}
            self.assertEqual(client.call("tap", key="w", seconds=.5)["held_seconds"], value)

    def test_tap_unknown_never_replays(self):
        for outcome in (OSError(), [], None, {"ok": True}, {"error": "中断", "held_seconds": .1}):
            temp = tempfile.TemporaryDirectory()
            self.addCleanup(temp.cleanup)
            client = ca.ChildInputClient(project_dir=temp.name, conn_file=Path(temp.name) / "mock.json")
            client.sock = Mock()
            client._connect = Mock()
            client._roundtrip = Mock(side_effect=[outcome])
            with self.assertRaises(ca.ChildInputError) as exc:
                client.call("tap", key="w", seconds=.5)
            if isinstance(outcome, dict) and "error" in outcome:
                self.assertEqual(exc.exception.held_seconds, .1)
            client._roundtrip.assert_called_once()

    def test_commands(self):
        self.assertTrue(self.server.handle({"cmd": "key_down", "key": "w"})["ok"])
        self.assertEqual(self.server.held, {ord("W")})
        self.server.handle({"cmd": "key_up", "key": "w"})
        self.assertEqual(self.server.held, set())
        self.server.handle({"cmd": "move_relative", "dx": 30})
        self.assertIn(("move", 30, 0), self.backend.events)
        self.assertIn("error", self.server.handle({"cmd": "move_relative", "dx": 99999}))
        self.assertIn("error", self.server.handle({"cmd": "type", "text": "hi"}))
        self.assertIn("error", self.server.handle({"cmd": "key_down", "key": "win"}))

    def test_mouse_buttons_are_held_like_keys_and_always_let_go(self):
        """战斗要按住左键、按右键和中键（主人 2026-12-22 选的 D06：战斗也可以动手）。断开、超时一样会松。"""
        backend = FakeBackend()
        server = ca.InputServer(backend, "t")
        self.assertIs(True, server.handle({"cmd": "ping"})["mouse_buttons_v1"])
        for name, code in (("mouse_left", 1), ("mouse_right", 2), ("mouse_middle", 4)):
            self.assertEqual({"ok": True}, server.handle({"cmd": "key_down", "key": name}))
            self.assertEqual({code}, server.held)
            self.assertEqual({"ok": True}, server.handle({"cmd": "key_up", "key": name}))
            self.assertEqual([("key", code, True), ("key", code, False)], backend.events[-2:])
        server.handle({"cmd": "key_down", "key": "mouse_left"})
        server.handle({"cmd": "release_all"})
        self.assertEqual(("key", 1, False), backend.events[-1])
        self.assertIn("error", server.handle({"cmd": "tap", "key": "mouse_left"}))      # 点一下有 click，不从这里走

    def test_a_press_can_carry_a_deadline(self):
        """投星结卡那一下晚了就不能按：画面可能已经变了，在星结界面外面左键是打它。不算出错，照实说晚了。"""
        now = ca.time.monotonic()
        for expires, pressed in ((now + .5, True), (now - .01, False), (now + 60., False), ("一会儿", False), (None, False), (True, False)):
            backend = FakeBackend()
            server = ca.InputServer(backend, "t")
            with self.subTest(expires=expires):
                self.assertEqual({"ok": True} if pressed else {"ok": True, "late": True}, server.handle({"cmd": "key_down", "key": "mouse_left", "expires": expires}))
                self.assertEqual(([("key", 1, True)], {1}) if pressed else ([], set()), (backend.events, server.held))

    def test_a_click_can_carry_a_deadline(self):
        """关介绍页那一下也是左键：页面可能刚好关了，露出来的是星结界面。晚了就不点，照实说晚了，不算出错。"""
        now = ca.time.monotonic()
        for expires, sent in ((now + .5, True), (now - .01, False), (now + 60., False), ("一会儿", False), (None, False), (True, False)):
            backend = FakeBackend()
            with self.subTest(expires=expires):
                self.assertEqual({"ok": True} if sent else {"ok": True, "late": True}, ca.InputServer(backend, "t").handle({"cmd": "click", "x": .12, "y": .6, "expires": expires}))
                self.assertEqual([("click", .12, .6, expires)] if sent else [], backend.events)

    def test_a_click_with_alt_is_one_piece(self):
        """大世界里露出鼠标点一下：按住 Alt、点、松开是一条命令。分成三条的，中间识字慢了，看守先把 Alt 松了，那一下就成了挥一刀。"""
        alt, now = ca.vk_code("alt"), [0.]
        for broken in (None, ValueError("被挡住了"), RuntimeError("Windows 不收"), ca.TooLate("晚了")):
            backend = FakeBackend()
            server = ca.InputServer(backend, "t", clock=lambda: now[0])
            server.sleep = lambda s: (backend.events.append(("sleep", s)), now.__setitem__(0, now[0] + s))
            if broken:
                backend.click = Mock(side_effect=broken)
            reply = server.handle({"cmd": "click", "x": .15, "y": .04, "alt": True})
            keys = [e for e in backend.events if e[0] in ("key", "click")]
            self.assertEqual([("key", alt, True), *([] if broken else [("click", .15, .04)]), ("key", alt, False)], keys)
            self.assertEqual((set(), None if not broken or isinstance(broken, ca.TooLate) else str(broken)), (server.held, reply.get("error")))
            self.assertEqual(isinstance(broken, ca.TooLate), reply.get("late", False))
        server = ca.InputServer(FakeBackend(), "t")
        server.handle({"cmd": "key_down", "key": "w"})
        self.assertIn("error", server.handle({"cmd": "click", "x": .15, "y": .04, "alt": True}), "别的键还按着，不凑")
        self.assertEqual([("key", ca.vk_code("w"), True)], server.backend.events)

    def test_alt_that_would_not_come_up_is_kept_for_the_watchdog(self):
        backend, alt = FakeBackend(), ca.vk_code("alt")
        server, real = ca.InputServer(backend, "t"), backend.key
        server.sleep = lambda s: None
        backend.key = lambda vk, down: real(vk, down) if down else (_ for _ in ()).throw(OSError("松不开"))
        self.assertEqual({"error": "松键失败"}, server.handle({"cmd": "click", "x": .15, "y": .04, "alt": True}))
        self.assertEqual({alt}, server.held)
        backend.key = real
        self.assertTrue(server.watchdog_tick())
        self.assertEqual(("key", alt, False), backend.events[-1])

    def test_a_click_that_became_late_on_the_way(self):
        """鼠标挪过去要停一下，这中间过了时限，也不按。"""
        for left, pressed in ((1., True), (.02, False), (None, True)):
            backend, clock = ca.SendInputBackend.__new__(ca.SendInputBackend), [100.]
            backend.user32, backend._game_point, backend._move_abs = Mock(), lambda *args: (10, 20), Mock()
            with self.subTest(left=left), patch.object(ca.time, "monotonic", lambda: clock[0]), patch.object(ca.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
                reply = ca.InputServer(backend, "t").handle({"cmd": "click", "x": .12, "y": .6, **({} if left is None else {"expires": 100. + left})})
            self.assertEqual({"ok": True} if pressed else {"ok": True, "late": True}, reply)
            self.assertEqual([2, 4] if pressed else [], [call.args[0] for call in backend.user32.mock_calls if len(call.args) == 5])

    def test_a_button_is_never_pressed_outside_the_game(self):
        backend = ca.SendInputBackend.__new__(ca.SendInputBackend)
        backend._game_point = lambda nx, ny, window=None: (100 + round(1919 * nx), 50 + round(1079 * ny))
        backend.user32 = user32 = Mock()
        user32.FindWindowW.return_value = user32.GetForegroundWindow.return_value = user32.WindowFromPoint.return_value = 7
        spot = [1000, 500]

        def cursor(ref):
            ref._obj.x, ref._obj.y = spot
            return 1
        user32.GetCursorPos.side_effect = cursor

        def sent():
            """发出去的鼠标动作：系统接口里只有它是五个参数，键盘那个是四个。"""
            return [call.args[0] for call in user32.mock_calls if len(call.args) in (4, 5)]
        backend.key(2, True)
        backend.key(2, False)
        self.assertEqual([0x0008, 0x0010], sent())
        for wrong in (dict(spot=(20, 20)), dict(front=9), dict(top=9)):
            spot[:] = wrong.get("spot", (1000, 500))
            user32.GetForegroundWindow.return_value, user32.WindowFromPoint.return_value = wrong.get("front", 7), wrong.get("top", 7)
            with self.subTest(wrong), self.assertRaisesRegex(ValueError, "不在游戏画面里"):
                backend.key(1, True)
        self.assertEqual(2, len(sent()))
        backend.key(1, False)                                   # 松开不看这些，永远放行
        self.assertEqual(0x0004, sent()[-1])
        server = ca.InputServer(backend, "t")
        self.assertIn("不在游戏画面里", server.handle({"cmd": "key_down", "key": "mouse_left"})["error"])
        self.assertEqual(set(), server.held)

    def test_click_only_inside_window(self):
        self.assertTrue(self.server.handle({"cmd": "click", "x": .5, "y": .5})["ok"])
        self.assertIn("error", self.server.handle({"cmd": "click", "x": 1.2, "y": .5}))
        self.assertTrue(self.server.handle({"cmd": "hover", "x": .4, "y": .6})["ok"])
        for bad in ({"x": 1.2, "y": .5}, {"x": "a", "y": .5}, {"x": .5}):
            self.assertIn("error", self.server.handle({"cmd": "hover", **bad}))
        self.assertEqual([("hover", .4, .6)], [e for e in self.backend.events if e[0] == "hover"], "停过去，不点")
        self.assertIn("error", self.server.handle({"cmd": "click", "x": "a", "y": .5}))
        self.assertEqual([e for e in self.backend.events if e[0] == "click"], [("click", .5, .5)])

    def test_drag_only_inside_window(self):
        self.assertTrue(self.server.handle({"cmd": "drag", "x1": .3, "y1": .5, "x2": .5, "y2": .5, "seconds": 9})["ok"])
        self.assertIn("error", self.server.handle({"cmd": "drag", "x1": .3, "y1": .5, "x2": 1.5, "y2": .5}))
        self.assertIn("error", self.server.handle({"cmd": "drag", "x1": .3}))
        self.assertEqual([e for e in self.backend.events if e[0] == "drag"], [("drag", .3, .5, .5, .5, 2)])

    def test_old_helper_is_told_to_quit(self):
        listener = socket.create_server(("127.0.0.1", 0))
        got = []

        def old_helper():
            c, _ = listener.accept()
            f = c.makefile("rwb")
            for line in f:
                msg = json.loads(line)
                got.append(msg["cmd"])
                f.write(b'{"ok": true, "admin": true, "version": 1}' + b"\n"); f.flush()
            c.close()

        threading.Thread(target=old_helper, daemon=True).start()
        with tempfile.TemporaryDirectory() as d:
            conn = Path(d) / "c.json"
            conn.write_text(json.dumps({"port": listener.getsockname()[1], "token": "tok"}), encoding="utf-8")
            client = ca.ChildInputClient(project_dir=d, conn_file=conn)
            with self.assertRaises(ConnectionError):
                client._connect(sleep=lambda s: None)
        listener.close()
        self.assertEqual(got, ["hello", "quit"])

    def test_watchdog_releases_held_keys(self):
        self.server.handle({"cmd": "key_down", "key": "w"})
        self.t[0] = 1.0
        self.assertFalse(self.server.watchdog_tick())
        self.t[0] = 3.5
        self.assertTrue(self.server.watchdog_tick())
        self.assertEqual(self.server.held, set())
        self.assertEqual(self.backend.events[-1], ("key", ord("W"), False))

    def test_someone_who_never_pressed_a_key_leaves_the_others_alone(self):
        """2026-12-26 审查复现：跑图按着 W 飞，另开一条连接请助手关启动器，它一断开，W 也跟着松了，人停在半空。"""
        def talk(*lines):
            a, b = socket.socketpair()
            th = threading.Thread(target=ca.serve_connection, args=(self.server, b), daemon=True)
            th.start()
            f = a.makefile("rwb")
            for line in ({"cmd": "hello", "token": self.server.token}, *lines):
                f.write((json.dumps(line) + "\n").encode())
                f.flush()
                f.readline()
            def leave():
                f.close()
                a.close()
                th.join(3)
            return leave
        flying = talk({"cmd": "key_down", "key": "w"})
        self.assertIn(87, self.server.held)
        with patch("src.kibo.launcher_off.lend_hand") as hand:
            for lines in ((), ({"cmd": "ping"},), ({"cmd": "launcher_off"},)):
                talk(*lines)()
                self.assertIn(87, self.server.held, lines)
        hand.assert_called_once()
        flying()
        self.assertNotIn(87, self.server.held)                                    # 按着键的那条自己断了，照旧全松

    def test_connection_auth_and_release_on_disconnect(self):
        a, b = socket.socketpair()
        th = threading.Thread(target=ca.serve_connection, args=(self.server, b))
        th.start()
        f = a.makefile("rwb")

        def send(msg):
            f.write((json.dumps(msg) + "\n").encode()); f.flush()
            return json.loads(f.readline())

        self.assertTrue(send({"cmd": "hello", "token": "tok"})["ok"])
        self.assertTrue(send({"cmd": "key_down", "key": "d"})["ok"])
        f.close(); a.close()
        th.join(3)
        self.assertEqual(self.server.held, set())
        self.assertEqual(self.backend.events[-1], ("key", ord("D"), False))

    def test_bad_token_rejected(self):
        a, b = socket.socketpair()
        th = threading.Thread(target=ca.serve_connection, args=(self.server, b))
        th.start()
        f = a.makefile("rwb")
        f.write(b'{"cmd": "hello", "token": "nope"}\n'); f.flush()
        self.assertEqual(json.loads(f.readline()), {"error": "unauthorized"})
        th.join(3)
        self.assertEqual(self.backend.events, [])
        f.close(); a.close()


class ClientTests(unittest.TestCase):
    def test_strict_window_and_preexisting_hold_block_tap(self):
        backend = Mock()
        server = ca.InputServer(backend, "mock")
        proof = [42, 1280, 720]
        strict = dict(cmd="tap", key="g", seconds=0., expected_window=proof)
        self.assertTrue(server.handle(dict(cmd="ping"))["window_guard_v1"])
        backend.guard_window.side_effect = ValueError()
        self.assertIn("error", server.handle(strict))
        backend.guard_window.side_effect = None
        server.held.add(9)
        for request in (strict, dict(cmd="click", x=.35, y=.55, expected_window=proof)):
            self.assertIn("error", server.handle(request))
        server.held.clear()
        for bad in ([42, -1, 720], [True, 1280, 720], None, (), [42, 1280]):
            self.assertIn("error", server.handle(dict(strict, expected_window=bad)))
        backend.key.assert_not_called()
        backend.click.assert_not_called()
        self.assertTrue(server.handle(strict)["ok"])
        backend.guard_window.assert_called_with(proof)
        self.assertEqual(backend.key.call_count, 2)

    def test_strict_mouse_always_releases_if_focus_lost(self):
        for sequence, expected in (([ValueError()], []), ([None, ValueError()], [True, False]),
                                   ([None, None, ValueError()], [True, False])):
            events = []
            check = Mock(side_effect=sequence)
            with self.assertRaises(ValueError):
                with ca._pressed_button(check, events.append):
                    check()
                    check()
            self.assertEqual(events, expected)
        change = Mock(side_effect=[OSError(), None])
        with self.assertRaises(OSError):
            with ca._pressed_button(lambda: None, change):
                self.fail("按下失败后仍执行了动作")
        self.assertEqual([row.args[0] for row in change.call_args_list], [True, False])

    def test_sent_inputs_never_replay_on_disconnect_or_bad_json(self):
        for cmd in ("tap", "click", "drag", "move_relative", "key_down", "quit"):
            for error in (OSError(), ValueError(), ConnectionError(), KeyError()):
                with self.subTest(cmd=cmd, error=type(error).__name__), tempfile.TemporaryDirectory() as d:
                    client = ca.ChildInputClient(project_dir=d, conn_file=Path(d) / "mock.json")
                    client.sock = Mock()
                    client._connect = Mock()
                    client._roundtrip = Mock(side_effect=[error, {"ok": True}])
                    with self.assertRaisesRegex(ca.ChildInputLost, "禁止重放") as lost:
                        client.call(cmd)
                    self.assertTrue(lost.exception.sent, "已经发出去了，做没做成不知道")
                    client._roundtrip.assert_called_once()
                    client._connect.assert_not_called()
                    self.assertIsNone(client.sock)

    def test_only_read_or_release_can_retry_an_uncertain_response(self):
        for cmd in ("ping", "key_up", "release_all"):
            with self.subTest(cmd=cmd), tempfile.TemporaryDirectory() as d:
                client = ca.ChildInputClient(project_dir=d, conn_file=Path(d) / "mock.json")
                client.sock = Mock()
                client._connect = Mock()
                client._roundtrip = Mock(side_effect=[OSError(), {"ok": True}])
                self.assertIs(client.call(cmd)["ok"], True)
                self.assertEqual(client._roundtrip.call_count, 2)
                client._connect.assert_called_once()

    def test_actions_require_an_explicit_unambiguous_success(self):
        for reply in (None, {}, {"ok": False}, {"ok": 1}, {"ok": True, "error": ""}):
            with self.subTest(reply=reply), tempfile.TemporaryDirectory() as d:
                client = ca.ChildInputClient(project_dir=d, conn_file=Path(d) / "mock.json")
                client.sock = Mock()
                client._roundtrip = Mock(return_value=reply)
                with self.assertRaises(ca.ChildInputError):
                    client.call("click", x=.5, y=.5)
                client._roundtrip.assert_called_once()

    def test_ensure_launches_then_connects(self):
        with tempfile.TemporaryDirectory() as d:
            conn = Path(d) / "c.json"
            backend = FakeBackend()
            server = ca.InputServer(backend, "tok")
            listener = socket.create_server(("127.0.0.1", 0))
            port = listener.getsockname()[1]

            def accept():
                c, _ = listener.accept()
                ca.serve_connection(server, c)

            launched = []

            class Agent:
                def call(self, cmd, **kw):
                    launched.append((cmd, kw))
                    conn.write_text(json.dumps({"port": port, "token": "tok"}), encoding="utf-8")
                    threading.Thread(target=accept, daemon=True).start()

            client = ca.ChildInputClient(project_dir=d, agent_factory=Agent, conn_file=conn)
            orig = ca._is_admin
            ca._is_admin = lambda: True
            try:
                client.ensure(timeout=3, sleep=lambda s: None)
                self.assertEqual(launched[0][0], "launch")
                self.assertTrue(client.call("tap", key="1", seconds=0)["ok"])
            finally:
                ca._is_admin = orig
                client.close()
                listener.close()
            self.assertIn(("key", ord("1"), True), backend.events)

    def test_ensure_retries_transient_framework_refusal_with_fresh_launch(self):
        from ok.child_session.protocol import AgentError

        client = ca.ChildInputClient(project_dir=tempfile.gettempdir(),
                                    conn_file=Path(tempfile.gettempdir()) / "ok-kibo-test-child-input.json")
        clock_value = [0.0]
        clock = lambda: clock_value[0]
        sleep = lambda seconds: clock_value.__setitem__(0, clock_value[0] + seconds)
        client._connect = Mock(side_effect=[OSError("10061"), OSError("still starting"),
                                      OSError("still starting"), OSError("still starting"),
                                      {"ok": True}])
        client._launch = Mock(side_effect=[AgentError("cannot reach"), None])

        try:
            self.assertEqual(client.ensure(timeout=2, sleep=sleep, clock=clock), {"ok": True})
        finally:
            client.close()
        self.assertEqual(client._launch.call_count, 2)
        self.assertEqual(client._connect.call_count, 5)

    def test_ensure_stays_bounded_when_framework_agent_never_reachable(self):
        from ok.child_session.protocol import AgentError

        client = ca.ChildInputClient(project_dir=tempfile.gettempdir(),
                                    conn_file=Path(tempfile.gettempdir()) / "ok-kibo-test-child-input.json")
        clock_value = [0.0]
        clock = lambda: clock_value[0]
        sleep = lambda seconds: clock_value.__setitem__(0, clock_value[0] + seconds)
        client._connect = Mock(side_effect=OSError("10061"))
        client._launch = Mock(side_effect=AgentError("cannot reach"))

        with self.assertRaises(ca.ChildInputError):
            client.ensure(timeout=1, sleep=sleep, clock=clock)
        self.assertLessEqual(clock_value[0], 1.0)
        self.assertIsNone(client.sock)
        client.close()

    def test_ensure_does_not_relaunch_after_lost_launch_receipt(self):
        client = ca.ChildInputClient(project_dir=tempfile.gettempdir(),
                                    conn_file=Path(tempfile.gettempdir()) / "ok-kibo-test-child-input.json")
        clock_value = [0.0]
        clock = lambda: clock_value[0]
        sleep = lambda seconds: clock_value.__setitem__(0, clock_value[0] + seconds)
        client._connect = Mock(side_effect=OSError("not registered"))
        client._launch = Mock(side_effect=ca.ChildInputLaunchPending("late receipt"))

        with self.assertRaises(ca.ChildInputError):
            client.ensure(timeout=1, sleep=sleep, clock=clock)
        self.assertEqual(client._launch.call_count, 1)
        client.close()


class LostHelperTests(unittest.TestCase):
    """输入助手断了：手上的那一下作废，键先松掉，接上以后再说（docs/spec/start.md「助手断了」）。
    助手是真的 InputServer，听真的本机端口，只是不真的按键；用例自己当截图助手（call）。"""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(ca, "_is_admin", return_value=True))
        self.enterContext(patch.object(ca, "_log"))
        self.enterContext(patch.object(helpers_alive, "KEEPER", helpers_alive.Keeper()))
        self.enterContext(patch.object(helpers_alive, "process", lambda info: None))
        self.asked, self.told, self.launches, self.away, self.wont_start = [], [], [], False, False
        client = self.client = ca.ChildInputClient(project_dir=self.folder, conn_file=self.folder / "c.json", agent_factory=lambda: self)
        client.on_call = lambda cmd, kwargs: self.told.append((cmd, kwargs.get("key")))
        self.start()
        self.addCleanup(lambda: self.die())
        self.addCleanup(client.close)
        client.ensure()

    def call(self, cmd, **kwargs):
        if self.away:
            raise ConnectionError("截图助手也不在")
        if cmd != "launch":
            self.asked.append((cmd, kwargs["key"]))
            return
        self.launches.append(kwargs["args"])
        if not self.wont_start:
            self.start()

    def start(self):
        self.backend, self.conns = FakeBackend(), []
        server, listener, conns = ca.InputServer(self.backend, "tok"), socket.create_server(("127.0.0.1", 0)), self.conns
        self.server, self.listener = server, listener

        def talk(conn):
            try:
                ca.serve_connection(server, conn)
            except OSError:                 # die() 从旁边掐断的
                pass

        def accept():
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                conns.append(conn)
                threading.Thread(target=talk, args=(conn,), daemon=True).start()
        threading.Thread(target=accept, daemon=True).start()
        info = dict(port=listener.getsockname()[1], token="tok", pid=os.getpid(), started=time.time())
        (self.folder / "c.json").write_text(json.dumps(info), encoding="utf-8")

    def die(self, quick=True):
        """整个进程没了：连接断开，也没有谁替它松键。没人听的端口要 1 秒多才回「拒绝」，quick 换一个马上报错的。"""
        self.server.backend = FakeBackend()
        self.listener.close()
        if quick:
            file = self.folder / "c.json"
            file.write_text(json.dumps(dict(json.loads(file.read_text(encoding="utf-8")), port=0)), encoding="utf-8")
        for conn in self.conns:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def test_a_press_that_came_too_late_is_not_held(self):
        client = self.client
        self.assertTrue(client.call("key_down", key="w", expires=time.monotonic() - 1.)["late"])
        self.assertEqual(({}, []), (client._down, self.backend.events))
        client.call("key_down", key="w", expires=time.monotonic() + 1.)
        self.assertEqual(["w"], list(client._down))

    def lose(self, quick=True):
        """按着 W 往前飞，助手没了，下一条命令发现的。"""
        client = self.client
        client.call("key_down", key="w")
        self.die(quick)
        with self.assertRaisesRegex(ca.ChildInputLost, "断开了") as lost:          # 还没发出去，不算「不知道做没做成」
            client.call("move_relative", dx=5)
        self.assertFalse(lost.exception.sent)

    def test_the_other_side_lets_go_when_only_the_line_breaks(self):
        client = self.client
        client.call("key_down", key="w")
        client.close()
        until = time.monotonic() + 5
        while ("key", ord("W"), False) not in self.backend.events and time.monotonic() < until:
            time.sleep(.01)
        self.assertEqual(self.backend.events, [("key", ord("W"), True), ("key", ord("W"), False)])

    def test_when_the_process_is_gone_the_other_helper_lets_go_of_the_keys(self):
        """按下去的键不会跟着进程一起松：没人松的话，游戏会一直当它按着，人就一直往前飞。"""
        client = self.client
        client.call("key_down", key="ctrl")
        client.call("key_down", key="mouse_left")
        self.lose()
        self.assertCountEqual(self.asked, [("key_up", "w"), ("key_up", "ctrl"), ("mouse_up", "left")])
        self.assertEqual(self.told[-1], ("release_all", None))            # 按键记录也要知道松了，高度是照它推的
        self.assertTrue(client.lost)

    def test_running_by_itself_is_stopped_with_one_more_press(self):
        """前进键按满几秒，游戏就自己往前走，松开不停。"""
        for held, more in ((99., []), (0., [("send_key", "w")])):
            with self.subTest(held=held):
                self.asked.clear()
                self.client.auto_run = "w", held
                self.lose()
                self.assertEqual(self.asked, [("key_up", "w"), *more])
                self.client.regain(sleep=lambda s: None)

    def test_a_key_caught_in_the_middle_of_a_press_is_let_go_too(self):
        client = self.client
        threading.Timer(.15, self.die).start()
        with self.assertRaisesRegex(ca.ChildInputLost, "禁止重放"):
            client.call("tap", key="space", seconds=1.)
        self.assertEqual(self.asked, [("key_up", "space")])
        self.assertEqual(client.cut, {"space"})

    def test_alt_held_for_a_click_is_let_go_too(self):
        """按着 Alt 点左上角的时候助手没了：Alt 一直按着，后面的键全成了组合键。"""
        client = self.client
        threading.Timer(.15, self.die).start()
        with self.assertRaisesRegex(ca.ChildInputLost, "禁止重放"):
            client.call("click", x=.15, y=.04, alt=True)
        self.assertEqual({"alt", "mouse_left"}, client.cut)
        self.assertIn(("key_up", "alt"), self.asked)
        self.start()
        client.regain(sleep=lambda s: None)
        client.call("click", x=.15, y=.04, alt=True)
        self.assertEqual({}, client._down, "做完了的不留着")

    def test_nothing_is_pressed_after_a_break_until_it_was_taken_up_again(self):
        """断的时候键都松了，人可能也不在原地：照断之前的样子接着按，会飞错地方。"""
        client = self.client
        self.lose()
        self.start()
        self.assertTrue(client.call("ping")["ok"])                        # 看门狗那条线问好，会自己连上
        for cmd, more in (("key_down", dict(key="w")), ("tap", dict(key="t")), ("move_relative", dict(dx=3)), ("click", dict(x=.5, y=.5))):
            with self.subTest(cmd=cmd), self.assertRaises(ca.ChildInputLost):
                client.call(cmd, **more)
        self.assertEqual(self.backend.events, [])
        client.regain(sleep=lambda s: None)
        client.call("key_down", key="w")
        self.assertEqual(self.backend.events, [("key", ord("W"), True)])

    def test_taking_it_up_again_starts_a_new_one_and_lets_go_of_what_was_left(self):
        """两个一起断：那会儿没人能松键，等接上了由新的助手松。"""
        client, self.away = self.client, True
        self.lose(quick=False)
        self.assertEqual(self.asked, [])
        with self.assertRaises(ca.ChildInputLost):
            client.call("release_all")
        self.away = False
        client.regain(sleep=lambda s: None)
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.backend.events, [("key", ord("W"), False)])
        self.assertFalse(client.lost)

    def test_a_new_one_told_to_let_go_of_everything_only_knows_its_own_keys(self):
        """新起的助手没按过 W，叫它「全部松开」，W 还是按着的。这一声不算数，接上时照样单独松。"""
        client, self.away = self.client, True
        self.lose()
        self.start()
        client.call("release_all")
        self.assertEqual(self.backend.events, [])
        client.ensure()
        self.assertEqual(self.backend.events, [("key", ord("W"), False)])

    def test_two_starts_that_fail_end_with_what_to_do(self):
        self.lose()
        self.wont_start = True
        with patch.object(ca, "ENSURE_S", .2), self.assertRaisesRegex(helpers_alive.HelperGone, "「后台桌面」页"):
            self.client.regain(sleep=lambda s: None)
        self.assertEqual(len(self.launches), 2)
        self.assertTrue(self.client.lost)

    def test_one_that_keeps_breaking_is_not_started_forever(self):
        for _ in range(3):
            self.lose()
            self.client.regain(sleep=lambda s: None)
        self.lose()
        with self.assertRaisesRegex(helpers_alive.HelperGone, "接上又断"):
            self.client.regain(sleep=lambda s: None)

    def test_one_that_only_stood_still_for_a_few_seconds_may_do_so_often(self):
        """电脑卡住几秒，回话等过了头：连上的还是原来那个，不算接上又断。"""
        client = self.client
        for _ in range(5):
            for conn in self.conns:
                conn.shutdown(socket.SHUT_RDWR)
            with self.assertRaises(ca.ChildInputLost):
                client.call("move_relative", dx=5)
            client.regain(sleep=lambda s: None)
            self.conns[:] = self.conns[-1:]
        self.assertEqual(self.launches, [])
        self.assertTrue(client.call("move_relative", dx=5)["ok"])

    def test_the_body_of_a_crashed_one_is_cleared_away_first(self):
        """崩了还没退干净的，占着「只许一个」的名字，新起的见了就退。它是管理员身份，请截图助手去结束。"""
        self.lose()
        self.wont_start = True
        body = SimpleNamespace(pid=41, create_time=lambda: 5.25)
        first = self.call

        def cleared(cmd, **kwargs):
            if "--bury" in kwargs.get("args", ""):
                self.wont_start, seen[:] = False, []
            return first(cmd, **kwargs)
        seen, self.call = [body], cleared
        with patch.object(ca, "ENSURE_S", .2), patch.object(helpers_alive, "process", lambda info: seen[0] if seen else None):
            self.client.regain(sleep=lambda s: None)
        self.assertIn("--bury 41 5.25", self.launches[1])
        self.assertFalse(self.client.lost)

    def test_the_first_connection_failing_is_not_a_break(self):
        client = ca.ChildInputClient(project_dir=self.folder, conn_file=self.folder / "没有.json")
        with self.assertRaises(ca.ChildInputError):
            client.call("ping")
        self.assertFalse(client.lost)


class Windows:
    """假的 Windows：谁在最前面、指针停在哪、按着哪些键。发出来的每一下，都记着那一刻谁在最前面。"""
    GAME, OTHER = 7, 9

    def __init__(self):
        self.front, self.exists, self.small, self.hands, self.cursor, self.over = self.GAME, True, False, set(), [1000, 500], None
        self.sent, self.down, self.moved, self.asked = [], set(), 0, []

    def IsWindow(self, hwnd):
        return self.exists and hwnd == self.GAME

    def IsIconic(self, hwnd):
        return self.small

    def GetForegroundWindow(self):
        return self.front

    def GetAsyncKeyState(self, key):
        return -0x8000 if key in self.hands | self.down else 0

    def FindWindowW(self, kind, title):
        self.asked.append(kind)
        return 33                                       # 头一个找到的，是另一个程序的窗口

    def MapVirtualKeyW(self, vk, how):
        return 0

    def keybd_event(self, vk, scan, flags, extra):
        self.press(vk, not flags & 2)

    def mouse_event(self, flags, x, y, data, extra):
        for vk, (down, up) in ca.BUTTON_EVENTS.items():
            if flags in (down, up):
                self.press(vk, flags == down)
        self.moved += bool(flags & 0x8000)

    def press(self, vk, down):
        self.sent.append((vk, down, self.front))
        if self.front:                                  # 锁屏、管理员弹窗的时候，一下都送不到
            (self.down.add if down else self.down.discard)(vk)

    def GetClientRect(self, hwnd, ref):
        ref._obj.right, ref._obj.bottom = 1920, 1080
        return 1

    def ClientToScreen(self, hwnd, ref):
        ref._obj.x, ref._obj.y = ref._obj.x + 100, ref._obj.y + 50
        return 1

    def GetCursorPos(self, ref):
        ref._obj.x, ref._obj.y = self.cursor
        return 1

    def SetCursorPos(self, x, y):
        self.cursor = [x, y]

    def GetSystemMetrics(self, n):
        return {76: 0, 77: 0, 78: 2560, 79: 1440}[n]

    def WindowFromPoint(self, point):
        return self.over or (self.GAME if 100 <= point.x < 2020 and 50 <= point.y < 1130 else self.OTHER)


class OnFake(ca.OwnBackend):
    """系统接口换成假的，一下都发不出去。"""

    def __init__(self, system):
        self._system = lambda: system
        super().__init__(Windows.GAME)


def own_door(system, may=lambda: True):
    """真的输入口，后面接着假的 Windows。别的测试也用它。"""
    return ca.OwnInput(Windows.GAME, may, backend=OnFake(system))


def tell(client, cmd, **more):
    return client.call(cmd, **more)


class OwnInputTests(unittest.TestCase):
    """自己桌面的输入口。两样最要紧：一下都不许按进别的程序；切走、暂停、停用、出错以后，没有键留着。系统接口全是假的。"""

    def setUp(self):
        self.os, self.t, self.live = Windows(), [0.], [True]
        self.view = self.enterContext(patch("src.kibo.camera.move_mouse_relative", Mock(side_effect=lambda dx, dy: self.os.sent.append(("view", dx, self.os.front)))))
        self.own = self.make()

    def make(self, **more):
        own = ca.OwnInput(Windows.GAME, lambda: self.live[0], clock=lambda: self.t[0], backend=OnFake(self.os), **more)
        with patch.object(ca.threading, "Thread"):          # 看守的那条线由测试自己一拍一拍地叫
            own.open()
        self.addCleanup(own.close)
        return own

    def leaked(self):
        """按进别的程序里的：按下、转镜头的那一刻，最前面不是游戏。"""
        return [row for row in self.os.sent if (row[0] == "view" or row[1]) and row[2] != Windows.GAME]

    def test_presses_turns_and_lets_go(self):
        self.assertEqual(True, tell(self.own, "ping")["mouse_buttons_v1"])
        for key in ("w", "mouse_left"):
            tell(self.own, "key_down", key=key)
        tell(self.own, "move_relative", dx=5, dy=0)
        self.assertEqual({0x57, 1}, self.os.down)
        tell(self.own, "key_up", key="w")
        self.assertEqual({1}, self.os.down)
        tell(self.own, "release_all")
        self.assertEqual((set(), []), (self.os.down, self.leaked()))
        self.assertIn(("view", 5, Windows.GAME), self.os.sent)
        self.assertFalse(self.own.away or self.own.lost)

    def test_not_a_single_press_goes_to_another_program(self):
        """不在最前面、最小化、窗口没了、最前面是空的，他正按着 Alt、Ctrl、Win：按下和转镜头都不发，松键照发。"""
        def front(value):
            self.os.front = value
        for name, leave in dict(other=lambda: front(9), locked=lambda: front(0), small=lambda: setattr(self.os, "small", True), gone=lambda: setattr(self.os, "exists", False),
                                alt=lambda: self.os.hands.add(0x12), ctrl=lambda: self.os.hands.add(0x11), win=lambda: self.os.hands.add(0x5B), win_right=lambda: self.os.hands.add(0x5C)).items():
            for cmd, more in (("key_down", dict(key="e")), ("key_down", dict(key="mouse_left")), ("move_relative", dict(dx=9, dy=0))):
                self.os.__init__()
                own = self.make()
                leave()
                with self.subTest(name=name, cmd=cmd, **more), self.assertRaises(ca.ChildInputAway) as caught:
                    tell(own, cmd, **more)
                self.assertIs(caught.exception.sent, False, "一定没有发")
                self.assertIn("请", str(caught.exception), "不带请字，后面会接上一句请到后台桌面里弄好")
                self.assertEqual([], [row for row in self.os.sent if row[0] == "view" or row[1]])
                self.assertTrue(own.away)
                tell(own, "key_up", key="e")
                tell(own, "release_all")
                tell(own, "ping")
                self.assertIn((0x45, False, self.os.front), self.os.sent, "松键永远放行")

    def test_letting_go_in_one_beat_after_he_switched(self):
        """按着的时候切走。一直打着招呼的，两秒那道看门狗永远到不了点，也照样一拍就松。"""
        for ping in (False, True):
            self.os.__init__()
            own = self.make()
            tell(own, "key_down", key="w")
            tell(own, "key_down", key="mouse_left")
            own.tick()
            self.assertEqual({0x57, 1}, self.os.down)
            self.os.front = Windows.OTHER
            if ping:
                tell(own, "ping")
            own.tick()
            with self.subTest(ping=ping):
                self.assertEqual((set(), []), (self.os.down, self.leaked()))
                self.assertTrue(own.away)
            self.os.front = Windows.GAME
            own.tick()
            self.assertTrue(own.away, "切走过一次就作废，回来也不活过来")
            with self.assertRaises(ca.ChildInputAway):
                tell(own, "key_down", key="w")
            self.assertEqual(set(), self.os.down)

    def test_he_holds_alt_while_a_key_is_down(self):
        """Alt+Tab 先按下的是 Alt：这时候就松，不等换到别的窗口。"""
        tell(self.own, "key_down", key="w")
        self.os.hands.add(0x12)
        self.own.tick()
        self.assertEqual((set(), True), (self.os.down, self.own.away))

    def test_a_key_of_ours_is_not_his(self):
        """他把闪避改成了 Ctrl：我们自己按着的，不能当成他按的。"""
        tell(self.own, "key_down", key="ctrl")
        self.own.tick()
        tell(self.own, "key_down", key="w")
        self.assertEqual({0x11, 0x57}, self.os.down)
        tell(self.own, "key_up", key="ctrl")
        self.os.hands.add(0x11)
        with self.assertRaises(ca.ChildInputAway):
            tell(self.own, "key_down", key="e")

    def test_paused_or_stopped_lets_go_in_one_beat(self):
        for ping in (False, True):
            self.live[0] = True
            tell(self.own, "key_down", key="w")
            self.live[0] = False
            if ping:
                tell(self.own, "ping")
            self.own.tick()
            self.assertEqual((set(), False), (self.os.down, self.own.away), "停下不是切走")

    def test_not_knowing_whether_it_may_counts_as_no(self):
        own = self.make()
        tell(own, "key_down", key="w")
        own.may = Mock(side_effect=RuntimeError("问不出来"))
        own.tick()
        self.assertEqual(set(), self.os.down)

    def test_nobody_calls_for_two_seconds(self):
        """主循环卡住了：最后一道，和后台桌面的助手一样。"""
        tell(self.own, "key_down", key="w")
        self.t[0] = 1.9
        self.own.tick()
        self.assertEqual({0x57}, self.os.down)
        self.t[0] = 2.1
        self.own.tick()
        self.assertEqual(set(), self.os.down)

    def test_locked_screen_lets_go_again_when_it_comes_back(self):
        """锁屏、管理员弹窗：最前面是空的，松键送不到。记着，回来补松一遍，只补一遍。"""
        tell(self.own, "key_down", key="w")
        self.os.front = 0
        self.own.tick()
        self.assertEqual({0x57}, self.os.down, "这一下没送到")
        self.own.close()
        for _ in range(3):
            self.own.tick()
        self.assertEqual({0x57}, self.os.down)
        self.os.front, before = Windows.OTHER, len(self.os.sent)
        for _ in range(3):
            self.own.tick()
        self.assertEqual((set(), [(0x57, False, Windows.OTHER)]), (self.os.down, self.os.sent[before:]))

    def test_an_error_while_turning_lets_go_first(self):
        """Windows 不收这一下会抛 RuntimeError：先全松，再说成输入出错。"""
        tell(self.own, "key_down", key="w")
        self.view.side_effect = RuntimeError("Windows 未接收鼠标输入")
        with self.assertRaisesRegex(ca.ChildInputError, "请") as caught:
            tell(self.own, "move_relative", dx=5, dy=0)
        self.assertNotIsInstance(caught.exception, ca.ChildInputAway)
        self.assertEqual((set(), False), (self.os.down, self.own.away))

    def test_any_error_in_a_press_leaves_nothing_down(self):
        tell(self.own, "key_down", key="w")
        real = self.os.press

        def broken(vk, down):
            real(vk, down)
            if down:
                raise OSError("半路断了")
        self.os.press = broken
        with self.assertRaises(ca.ChildInputError):
            tell(self.own, "key_down", key="e")
        self.assertEqual(set(), self.os.down, "说不准按没按下去的，也补松")

    def test_only_five_commands(self):
        for cmd, more in (("tap", dict(key="w")), ("click", dict(x=.5, y=.5)), ("drag", dict(x1=0, y1=0, x2=1, y2=1)), ("launcher_click", {}), ("card_page", {}), ("quit", {}), ("text", {})):
            with self.subTest(cmd), self.assertRaises(ca.ChildInputError):
                tell(self.own, cmd, **more)
        self.assertEqual([], self.os.sent)

    def test_nothing_is_pressed_before_it_opens_or_after_it_closes(self):
        """没人看着的时候一下都不许按。"""
        for own in (ca.OwnInput(Windows.GAME, backend=OnFake(self.os)), self.own):
            own.close()
            for cmd, more in (("key_down", dict(key="w")), ("move_relative", dict(dx=1))):
                with self.assertRaises(ca.ChildInputError):
                    tell(own, cmd, **more)
            tell(own, "release_all")
            tell(own, "ping")
        self.assertEqual([], self.os.sent)

    def test_closing_lets_go_and_the_watching_thread_ends(self):
        own = ca.OwnInput(Windows.GAME, lambda: self.live[0], backend=OnFake(self.os))
        own.open()
        thread = own.thread
        tell(own, "key_down", key="w")
        self.assertTrue(thread.is_alive())
        own.close()
        thread.join(1.)
        self.assertEqual((False, set()), (thread.is_alive(), self.os.down))

    def test_the_watching_thread_really_lets_go(self):
        own = ca.OwnInput(Windows.GAME, lambda: self.live[0], backend=OnFake(self.os))
        self.addCleanup(own.close)
        own.open()
        tell(own, "key_down", key="w")
        self.os.front = Windows.OTHER
        until = time.monotonic() + 1.
        while self.os.down and time.monotonic() < until:
            time.sleep(.005)
        self.assertEqual((set(), True), (self.os.down, own.away))

    def test_switching_right_before_the_press(self):
        """看过一眼、真按下去以前切走了：谁先谁后都不能有键留着。"""
        real = self.os.MapVirtualKeyW

        def slow(vk, how):
            self.os.front = Windows.OTHER               # 不到一毫秒的那条缝
            return real(vk, how)
        self.os.MapVirtualKeyW = slow
        with contextlib.suppress(ca.ChildInputError):
            tell(self.own, "key_down", key="w")
        self.own.tick()
        self.assertEqual((set(), True), (self.os.down, self.own.away))

    def test_it_only_knows_its_own_window(self):
        """电脑上另有一个同一种引擎的窗口：只认任务自己的那一个，不去找头一个。"""
        tell(self.own, "key_down", key="mouse_left")
        self.assertEqual([], self.os.asked)
        self.os.front = 33
        with self.assertRaises(ca.ChildInputAway):
            tell(self.own, "key_down", key="e")

    def test_a_pointer_outside_is_moved_to_the_middle_once(self):
        self.os.cursor = [20, 20]
        tell(self.own, "key_down", key="mouse_left")
        self.assertEqual(([1060, 590], 1, {1}), (self.os.cursor, self.os.moved, self.os.down))
        tell(self.own, "release_all")
        self.os.over = Windows.OTHER                    # 正中间也盖着别的窗口
        with patch.object(OnFake, "_whose_window", lambda *_: "。挡在上面的是「QQ.exe」的窗口"), self.assertRaisesRegex(ca.ChildInputError, "QQ.exe.*请"):
            tell(self.own, "key_down", key="mouse_left")
        self.assertEqual((2, set(), []), (self.os.moved, self.os.down, self.leaked()))

    def test_the_pointer_is_left_alone_when_he_is_somewhere_else(self):
        self.os.cursor, self.os.front = [20, 20], Windows.OTHER
        with self.assertRaises(ca.ChildInputAway):
            tell(self.own, "key_down", key="mouse_left")
        self.assertEqual(([20, 20], 0), (self.os.cursor, self.os.moved))

    def test_our_own_little_window_is_called_by_its_name(self):
        with patch("win32gui.WindowFromPoint", return_value=5), patch("win32gui.GetAncestor", return_value=5), \
                patch("win32process.GetWindowThreadProcessId", return_value=(1, os.getpid())):
            said = self.own.backend._whose_window(SimpleNamespace(x=1, y=1), Windows.GAME)
        self.assertIn("ok-kibo 的小窗", said)
        self.assertNotIn("python", said)

    def test_a_late_press_is_not_a_press(self):
        self.assertEqual({"ok": True, "late": True}, tell(self.own, "key_down", key="mouse_left", expires=time.monotonic() - 1.))
        self.assertEqual([], self.os.sent)

    def test_the_helper_still_finds_the_window_itself(self):
        """自己桌面上的改动没带到后台桌面的助手里。版本号跟着命令走，加了命令才动。"""
        self.assertEqual((17, "子会话里没找到游戏窗口"), (ca.VERSION, ca.SendInputBackend.MISSING))
        self.assertLessEqual({"hover", "launcher_off", "wake"}, ca.COMMANDS)


class Desk(Windows):
    """后台桌面里的 Windows，会换前台。free：几回以后才肯换（平常只让刚有过输入的程序换，点过一下 Alt 才肯）。"""
    MINE = 55

    def __init__(self, stiff=False):
        super().__init__()
        self.stiff, self.alt, self.fronts, self.hung, self.focus, self.on, self.open = stiff, False, [], False, True, True, False

    def SetForegroundWindow(self, hwnd):
        if self.stiff and not self.alt:
            return 0
        self.front = hwnd
        self.fronts.append(hwnd)
        return 1

    def press(self, vk, down):
        super().press(vk, down)
        self.alt |= vk == 0x12 and down

    def IsHungAppWindow(self, hwnd):
        return self.hung

    def IsWindowEnabled(self, hwnd):
        return self.on

    def GetWindowThreadProcessId(self, hwnd, ref):
        if ref is not None:
            ref._obj.value = hwnd
        return 700 + hwnd

    def GetGUIThreadInfo(self, thread, ref):
        ref._obj.hwndFocus = self.GAME if self.focus else None
        return 1

    def FindWindowW(self, kind, title):
        return self.GAME


class WakeTests(unittest.TestCase):
    """wake：画面还在动、按键却不理的游戏，松一遍键，让前台离开它一下再回来。只在后台桌面里，绝不点鼠标。"""

    def setUp(self):
        self.os, self.now = Desk(), [100.]
        self.enterContext(patch.multiple(ca.time, monotonic=lambda: self.now[0], sleep=lambda s: self.now.__setitem__(0, self.now[0] + s)))
        self.session, self.console = 3, 1
        self.enterContext(patch.object(ca, "_session_id", lambda: self.session))
        self.enterContext(patch("ctypes.windll", SimpleNamespace(kernel32=SimpleNamespace(WTSGetActiveConsoleSessionId=lambda: self.console))))
        names = {Windows.GAME: "AzurPromilia.exe", Windows.OTHER: "SearchHost.exe"}
        self.enterContext(patch("psutil.Process", lambda pid: SimpleNamespace(name=lambda: names[pid])))
        self.enterContext(patch.multiple("win32gui", CreateWindowEx=self.made, DestroyWindow=self.gone, ShowWindow=Mock(), PumpWaitingMessages=Mock(),
                                         GetClassName=lambda hwnd: {Windows.GAME: "UnityWndClass"}.get(hwnd, "SearchWindow"), create=True))
        backend = ca.SendInputBackend.__new__(ca.SendInputBackend)
        backend.user32, backend.closed = self.os, []
        self.server = ca.InputServer(backend, "tok", clock=lambda: self.now[0])

    def made(self, *what):
        self.os.open = True
        return Desk.MINE

    def gone(self, hwnd):
        self.os.open = False

    def wake(self, **more):
        return self.server.handle({"cmd": "wake", "session": 3, **more})

    def test_the_focus_leaves_and_comes_back(self):
        got = self.wake()
        self.assertEqual((True, True, True, "game", False), (got["ok"], got["left"], got["back"], got["front"], got["hung"]))
        self.assertEqual(([Desk.MINE, Windows.GAME], Windows.GAME, False), (self.os.fronts, self.os.front, self.os.open), "自己开的小窗要收掉")
        self.assertLess(self.now[0] - 100., 2.5, "主程序最多等 3 秒，超过就当助手断了")

    def test_every_key_we_use_is_let_go_even_when_none_is_held(self):
        """卡住的时候松键丢了：Windows 这边早就松了，游戏还当它按着。"""
        self.wake()
        ups = {vk for vk, down, _ in self.os.sent if not down}
        self.assertLessEqual({ord("W"), ord("M"), 0x20, 0x11, 0x12, 0x10}, ups)
        self.assertEqual([], [row for row in self.os.sent if row[1]], "一个键都不按下去")

    def test_never_a_click(self):
        """连松鼠标键也只松真按着的：没按着却来一个松开，说不准游戏当成什么。"""
        for hands in (set(), {1}):
            self.os.sent.clear()
            self.os.hands = hands
            self.wake()
            self.assertEqual([(1, False)] * bool(hands), sorted({row[:2] for row in self.os.sent if row[0] in ca.BUTTON_EVENTS}))
        self.assertEqual(0, self.os.moved)

    def test_what_it_saw_before_touching_anything(self):
        self.os.hands, self.os.front, self.os.focus, self.os.on = {0x12, 0x5B}, Windows.OTHER, False, False
        got = self.wake()
        self.assertEqual(("other", "SearchWindow", "SearchHost.exe", ["alt", "win"], False, False),
                         (got["front"], got["front_class"], got["front_exe"], got["keys"], got["focus"], got["enabled"]))
        self.os.front = 0
        self.assertEqual("none", self.wake()["front"], "最前面一个窗口都没有，和游戏在最前面不是一回事")

    def test_the_window_in_front_is_gone_when_asked(self):
        self.os.front = Windows.OTHER
        with patch("win32gui.GetClassName", side_effect=Exception("没有这个窗口")):
            got = self.wake()
        self.assertEqual((True, "other", "", ""), (got["ok"], got["front"], got["front_class"], got["front_exe"]))

    def test_windows_wants_an_alt_first(self):
        self.os.stiff = True
        got = self.wake()
        self.assertEqual((True, True, Windows.GAME), (got["left"], got["back"], self.os.front))
        self.assertEqual({0x12}, {vk for vk, down, _ in self.os.sent if down})
        self.assertNotIn(0x12, self.os.down)

    def test_windows_never_lets_it(self):
        """怎么都换不走：说没离开过，不赖着等，主程序三秒等不到回话就当助手断了。"""
        self.os.SetForegroundWindow = lambda hwnd: 0
        got = self.wake()
        self.assertEqual((False, True, False), (got["left"], got["back"], self.os.open))
        self.assertLess(self.now[0] - 100., 2.5)

    def test_a_game_windows_calls_hung_is_left_alone(self):
        self.os.hung = True
        got = self.wake()
        self.assertEqual((True, False, []), (got["hung"], got["left"], self.os.fronts))

    def test_only_in_the_background_desktop(self):
        for session, console, said in ((1, 1, 1), (None, 1, None), (3, 1, 4), (3, 1, None)):
            with self.subTest(session=session, said=said):
                self.session, self.console = session, console
                self.assertIn("error", self.wake(session=said))
        self.session, self.console = 3, 1
        self.assertIn("error", self.wake(x=.5), "多一个字段都不收")
        self.assertIn("error", self.server.handle({"cmd": "wake"}))
        self.assertEqual(([], []), (self.os.fronts, self.os.sent))

    def test_no_such_door_on_his_own_desktop(self):
        self.assertNotIn("wake", ca.OwnInput.COMMANDS)
        with self.assertRaises(ValueError):
            OnFake(self.os).wake()
        self.assertEqual([], self.os.fronts)

    def test_the_game_is_back_in_front_even_when_something_breaks(self):
        """换到一半出了错：游戏照样请回最前面，看到的照样交回去，日志里要写。"""
        for broken in ("PumpWaitingMessages", "CreateWindowEx"):
            with self.subTest(broken), patch(f"win32gui.{broken}", side_effect=OSError("坏了")):
                got = self.wake()
                self.assertEqual((False, True, "OSError", "game"), (got["left"], got["back"], got["why"], got["front"]))
                self.assertEqual((Windows.GAME, False), (self.os.front, self.os.open))


if __name__ == "__main__":
    unittest.main()
