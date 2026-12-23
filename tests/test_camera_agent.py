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
        client.sock = Mock()
        for value in (True, "0.5", .498, .651, float("inf"), float("nan"), None):
            with self.subTest(value=value), self.assertRaises(ca.ChildInputError):
                client._roundtrip.return_value = {"ok": True, "held_seconds": value}
                client.call("tap", key="w", seconds=.5)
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


if __name__ == "__main__":
    unittest.main()
