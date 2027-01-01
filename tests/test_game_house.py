"""后台桌面里开游戏以前换成全屏；进了大世界把启动器关掉。都不碰这台电脑真的注册表、真的程序。"""
import json
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import psutil

from src.kibo import game_launcher, game_screen, launcher_off, servers

MODE, NATIVE = "Screenmanager Fullscreen mode_h3630240806", "Screenmanager Resolution Use Native_h1405027254"
WIDTH = "Screenmanager Resolution Width_h182942802"


class Registry:
    """假的注册表：rows 是 [名字, 值, 哪一种]。"""
    HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_DWORD, REG_BINARY = "HKCU", 1, 2, 4, 3

    def __init__(self, rows, error=None):
        self.rows, self.error, self.wrote = rows, error, []

    def OpenKey(self, hive, path, _zero, _how):
        if self.error:
            raise self.error
        assert (hive, path) == ("HKCU", game_screen.KEY)
        return nullcontext(self)

    def QueryInfoKey(self, _key):
        return 0, len(self.rows), 0

    def EnumValue(self, _key, i):
        return tuple(self.rows[i])

    def SetValueEx(self, _key, name, _zero, kind, value):
        self.wrote.append((name, value))
        next(row for row in self.rows if row[0] == name and row[2] == kind)[1] = value


class ScreenTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(game_screen, "ON", True))
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "user_data" / "game_screen.json"
        self.enterContext(patch.object(game_screen, "FILE", self.file))
        self.open = self.enterContext(patch.object(game_launcher, "game_open", return_value=False))

    def fill(self, mode, native=0, error=None):
        rows = [["Screenmanager Fullscreen mode Default_h401710285", 0, 4], ["别的_h1", b"x", 3], [MODE, mode, 4], [NATIVE, native, 4], [WIDTH, 1280, 4]]
        self.registry = Registry(rows, error)
        with patch.dict(sys.modules, winreg=self.registry):
            return game_screen.fill()

    def test_a_window_becomes_full_screen(self):
        for mode in (2, 3):
            self.assertTrue(self.fill(mode))
            self.assertEqual([(NATIVE, 1), (MODE, 1)], self.registry.wrote, "只动这两个数，显示模式最后写")
            self.assertEqual({MODE: mode, NATIVE: 0, WIDTH: 1280}, json.loads(self.file.read_text("utf-8")))
        with patch.dict(sys.modules, winreg=self.registry):
            self.assertFalse(game_screen.fill(), "换过了，不再说一遍")

    def test_it_is_given_back_when_the_game_closes(self):
        """自己的桌面和后台共用这一份，屏幕不是 16:9 的人在自己的桌面上只能用窗口。"""
        self.fill(3)
        rows = {row[0]: row for row in self.registry.rows}
        rows[WIDTH][1] = 1920                                       # 在后台桌面里待过，退出时写成了那么大
        with patch.dict(sys.modules, winreg=self.registry):
            self.open.return_value = True
            self.assertFalse(game_screen.back(), "还开着")
            self.open.return_value = False
            self.registry.wrote.clear()
            self.assertTrue(game_screen.back())
            self.assertEqual((MODE, 3), self.registry.wrote[-1])
            self.assertEqual((3, 0, 1280), tuple(rows[name][1] for name in (MODE, NATIVE, WIDTH)))
            self.assertFalse(self.file.exists())
            self.assertFalse(game_screen.back())

    def test_quitting_waits_for_the_game_to_go(self):
        """退出软件，后台桌面里的游戏跟着关，比软件晚走一两秒（2026-12-26 实机：没还就走了）。"""
        self.fill(3)
        states = iter([True, True, False])
        self.open.side_effect = lambda: next(states)
        with patch.dict(sys.modules, winreg=self.registry), patch.object(game_screen, "time", Mock(monotonic=lambda: 0.)) as clock:
            game_screen._leave()
            self.assertEqual(2, clock.sleep.call_count)
            self.assertEqual((MODE, 3), self.registry.wrote[-1])
            game_screen._leave()
            self.assertEqual(2, clock.sleep.call_count, "没换过的，退出一点都不拖")
        self.open.side_effect = None
        self.assertTrue(self.fill(3))
        self.open.return_value, ticks = True, iter(range(99))
        with patch.dict(sys.modules, winreg=self.registry), patch.object(game_screen, "time", Mock(monotonic=lambda: next(ticks))) as clock:
            game_screen._leave()
        self.assertLess(clock.sleep.call_count, 10, "游戏开在他自己的桌面上，不一直等，下次打开软件再还")

    def test_his_own_change_is_kept(self):
        self.fill(3)
        next(row for row in self.registry.rows if row[0] == MODE)[1] = 3          # 他自己在游戏里换回了窗口
        self.registry.wrote.clear()
        with patch.dict(sys.modules, winreg=self.registry):
            self.assertFalse(game_screen.back())
        self.assertEqual(([], False), (self.registry.wrote, self.file.exists()))

    def test_an_account_that_keeps_a_window(self):
        """每个号还各存一份：存着窗口的，登录以后游戏自己换回去。他接着在游戏里换成全屏的，关了照他的（2026-12-30 实机：又给改回了 1280×720 的窗口）。"""
        self.fill(3)
        mode = next(row for row in self.registry.rows if row[0] == MODE)
        self.open.return_value = True
        with patch.dict(sys.modules, winreg=self.registry):
            self.assertFalse(game_screen.mind(), "还是软件换的那样：关了照旧还他")
            self.assertTrue(self.file.exists())
            mode[1] = 3
            self.registry.wrote.clear()
            self.assertTrue(game_screen.mind())
            self.assertFalse(game_screen.mind())
            mode[1], self.open.return_value = 1, False
            self.assertFalse(game_screen.back())
        self.assertEqual([], self.registry.wrote)

    def test_the_watcher_minds_it(self):
        seen, leaving = [], Mock(is_set=Mock(side_effect=[False, False, True]))
        self.open.side_effect = [True, True]
        with patch.object(game_screen, "mind", lambda: seen.append(1)), patch.object(game_screen, "back"), patch.object(game_launcher, "look_once"):
            game_launcher.watch_version(lambda: None, leaving)
        self.assertEqual([1, 1], seen)

    def test_what_cannot_be_noted_down_is_not_changed(self):
        with patch.object(Path, "write_text", side_effect=OSError("满了")), self.assertLogs(game_screen.logger, "WARNING"):
            self.assertFalse(self.fill(3))
        self.assertEqual([], self.registry.wrote)

    def test_full_screen_is_left_alone(self):
        for mode in (0, 1):
            self.assertFalse(self.fill(mode))
            self.assertEqual([], self.registry.wrote)

    def test_nothing_is_touched_while_the_game_is_open(self):
        """开着的时候改了没用，它退出时还会写回去。"""
        self.open.return_value = True
        self.assertFalse(self.fill(3))
        self.assertEqual([], self.registry.wrote)

    def test_trouble_never_stops_the_start(self):
        self.assertFalse(self.fill(3, error=FileNotFoundError()))
        with self.assertLogs(game_screen.logger, "WARNING"):
            self.assertFalse(self.fill(3, error=PermissionError()))

    def test_only_the_real_app_touches_it(self):
        with patch.object(game_screen, "ON", False):
            self.assertFalse(self.fill(3))
        self.assertEqual([], self.registry.wrote)

    def test_the_background_start_does_it_before_the_launcher(self):
        order, agent, manager = [], Mock(), Mock()
        infos = iter([dict(exists=False, session=29)])
        agent.call.side_effect = lambda cmd, **_: next(infos, dict(exists=True, session=29, foreground=True, hwnd=5))
        with patch.object(game_launcher, "game_path"), patch("src.kibo.game_version.note"), patch.object(game_screen, "fill", side_effect=lambda: order.append("全屏") or True), \
                patch.object(game_launcher, "start_via_launcher", side_effect=lambda *a, **k: order.append("启动器")):
            game_launcher.prepare(manager, 29, Mock(), lambda frame: ("就绪", None), Mock(), read_text=Mock(), bound_agent=agent, sleep=lambda _: None)
        self.assertEqual(["全屏", "启动器"], order)


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(launcher_off, ON=True, _next=0., _done=None))
        self.wrote, self.server = iter(()), servers.CN
        self.enterContext(patch.object(servers, "of_game", lambda _exe: servers.Proof(self.server, "试的", False)))
        self.enterContext(patch.object(launcher_off, "_is_ours", side_effect=lambda path: "星原" in path))
        self.enterContext(patch.object(launcher_off, "BUSY_S", 0))
        self.game = NS(pid=7, info={"name": "AzurPromilia.exe", "create_time": 1.}, exe=lambda: "D:/星原/AzurPromilia_Game/AzurPromilia.exe")
        self.rows = [self.game, self.launcher("D:/星原/1.0.2.2/launcher.exe"), self.launcher("D:/星原/1.0.2.2/launcher.exe"), self.launcher("D:/星原/别的游戏/launcher.exe".replace("星原", "别处")),
                     self.launcher("E:/繁中星原/1.0/launcher.exe"), NS(pid=1, info={"name": None, "create_time": 0.})]
        self.enterContext(patch.object(psutil, "process_iter", lambda _names: iter(self.rows)))

    def launcher(self, path):
        return NS(pid=9, info={"name": "Launcher.exe", "create_time": 2.}, exe=lambda: path, terminate=Mock(), io_counters=lambda: NS(write_bytes=next(self.wrote, 0)))

    def shut(self):
        return [one.terminate.call_count for one in self.rows if hasattr(one, "terminate")]

    def test_only_this_games_launcher_is_closed_and_only_once(self):
        with self.assertLogs(launcher_off.logger, "INFO"):
            self.assertEqual(2, launcher_off.shut())
        self.assertEqual([1, 1, 0, 0], self.shut(), "别的游戏的、另一个服正在更新的，都不关")
        self.assertEqual(0, launcher_off.shut(), "他后来自己又打开的，不再动")
        self.game.info["create_time"] = 5.                         # 重开了一次游戏
        self.assertEqual(2, launcher_off.shut())

    def test_another_server_is_left_alone(self):
        """只看过国服启动器的写法：外服的、认不出是哪个服的，不关。"""
        for self.server in (*servers.NAMES, None):
            launcher_off._done = None
            self.assertEqual((0, [0, 0, 0, 0]), (launcher_off.shut(Mock(side_effect=AssertionError("也不去请助手"))), self.shut()))

    def test_a_launcher_without_the_game_is_left_alone(self):
        """可能正在更新。"""
        self.rows.remove(self.game)
        self.assertEqual(0, launcher_off.shut())
        self.assertEqual([0, 0, 0, 0], self.shut())

    def test_one_that_just_left_or_is_out_of_reach(self):
        self.rows[1].terminate.side_effect = psutil.NoSuchProcess(9)
        self.assertEqual(1, launcher_off.shut())
        self.rows[1].terminate.side_effect = psutil.AccessDenied(9)
        launcher_off._done = None
        self.assertEqual(1, launcher_off.shut(), "一个关不掉，后面的照关")
        launcher_off._done, self.game.exe = None, Mock(side_effect=psutil.AccessDenied(7))
        self.assertEqual((0, None), (launcher_off.shut(), launcher_off._done), "看不到游戏装在哪，过一会儿再看")

    def test_one_opened_as_administrator_is_left_to_the_helper(self):
        """后台桌面里的启动器是管理员身份开的，软件不是（2026-12-26 实机）。"""
        for row in self.rows[1:3]:
            row.terminate.side_effect = psutil.AccessDenied(9)
        ask = Mock(side_effect=[False, True])
        self.assertEqual((0, None), (launcher_off.shut(ask), launcher_off._done), "助手还没起来，等下再请")
        self.assertEqual((0, (7, 1.)), (launcher_off.shut(ask), launcher_off._done))
        launcher_off.shut(ask)
        self.assertEqual(2, ask.call_count, "一趟只请一次，不是一个进程请一次")
        launcher_off._done = None
        launcher_off.shut(lambda: None)
        self.assertEqual((7, 1.), launcher_off._done, "自己的桌面上没有助手可请，不再来")

    def test_asking_the_helper(self):
        from src.kibo import camera_agent
        here = Mock()
        with patch.object(camera_agent, "CONN_FILE", here), patch.object(camera_agent, "ChildInputClient") as client:
            self.assertTrue(launcher_off._ask())
            client.return_value.call.assert_called_once_with("launcher_off")
            client.return_value.call.side_effect = camera_agent.ChildInputError("断了")
            self.assertIs(False, launcher_off._ask())
            here.exists.return_value = False
            self.assertIsNone(launcher_off._ask())
        self.assertEqual(2, client.return_value.close.call_count)

    def test_the_helper_answers_at_once_and_touches_no_key(self):
        from src.kibo import camera_agent
        backend = Mock()
        server = camera_agent.InputServer(backend, "t")
        with patch.object(launcher_off, "Thread") as thread:
            self.assertEqual({"ok": True}, server.handle({"cmd": "launcher_off"}))
            self.assertIn("error", server.handle({"cmd": "launcher_off", "pid": 7}), "关谁不听吩咐")
        thread.assert_called_once()
        self.assertEqual((None,), thread.call_args.kwargs["args"], "助手自己关不掉，不许再请自己")
        self.assertEqual([], backend.method_calls)

    def test_one_that_is_downloading_waits(self):
        self.wrote = iter([0, 0, 9 << 20, 0])
        self.assertEqual((0, None), (launcher_off.shut(), launcher_off._done))
        self.assertEqual([0, 0, 0, 0], self.shut())
        self.assertEqual(2, launcher_off.shut(), "下完了")

    def test_telling_it_every_beat_costs_nothing(self):
        with patch.object(launcher_off, "Thread") as thread:
            for _ in range(20):
                launcher_off.in_world()
            self.assertEqual(1, thread.call_count)
            launcher_off._next = 0.
            with patch.object(launcher_off, "ON", False):
                launcher_off.in_world()
            self.assertEqual(1, thread.call_count, "跑测试的时候不许关这台电脑上开着的")
            thread.side_effect = RuntimeError("正在退")
            launcher_off.in_world()                                # 叫它的地方拿着定位的锁，不能抛

    def test_the_name_on_the_file_decides(self):
        import win32api
        self.doCleanups()
        for product, ours in (("蓝色星原：旅谣", True), ("AzurPromilia", True), ("别的游戏", False), (None, False)):
            with patch.object(win32api, "GetFileVersionInfo", side_effect=lambda path, what, _p=product: [(2052, 1200)] if "Translation" in what else _p):
                self.assertEqual(ours, launcher_off._is_ours("x"))
        with patch.object(win32api, "GetFileVersionInfo", side_effect=win32api.error(2, "", "")):
            self.assertFalse(launcher_off._is_ours("x"))


if __name__ == "__main__":
    unittest.main()
