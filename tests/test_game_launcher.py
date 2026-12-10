import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from pathlib import Path

from src.kibo.game_launcher import decision, prepare


def boxes(*texts):
    return [SimpleNamespace(name=text, x=40, y=30, width=20, height=20) for text in texts]


class GameLauncherTests(unittest.TestCase):
    def test_saved_login_sequence(self):
        sequence = [(boxes("加载中"), False), (boxes("公告", "×"), False),
                    (boxes("点击进入"), False), ([], True)]
        actual = [decision(words, world) for words, world in sequence]
        self.assertEqual([(state, target and target.name) for state, target in actual],
                         [("等待", None), ("点击", "×"), ("点击", "点击进入"), ("就绪", None)])

    def test_paid_overrides_world_and_entry(self):
        for word in ("充值", "购买", "月卡", "商城", "抽取", "祈愿", "礼包", "¥6", "6元"):
            self.assertEqual(decision(boxes(word, "点击进入"), True), ("遇到氪金画面", None))

    def test_world_quest_text_is_not_paid(self):
        # 2026-12-08 实机：任务栏「元素微粒转化」曾被当成氪金画面
        self.assertEqual(decision(boxes("元素微粒转化", "在元素石炉中进行1次元素微粒转化(0/1)"), True), ("就绪", None))

    def test_password_overrides_all(self):
        self.assertEqual(decision(boxes("请输入密码", "进入游戏"), True, True), ("需要手动登录", None))

    def test_never_launches_game_exe_directly(self):
        """游戏只能从启动器启动（主人 2026-12-10）：窗口不在时走启动器，不直接运行游戏 exe。"""
        manager = Mock()
        agent = manager.child_session_client.return_value
        agent.call.side_effect = [dict(exists=False, session=29), dict(exists=True, session=29)]
        with patch("src.kibo.game_launcher.game_path", return_value=Path("X:/game/AzurPromilia.exe")), \
                patch("src.kibo.game_launcher.start_via_launcher") as start:
            prepare(manager, 29, Mock(), lambda frame: ("就绪", None), Mock(),
                    read_text=lambda f: (), sleep=lambda _: None)
        start.assert_called_once()
        self.assertFalse(any(c.args and c.args[0] == "launch" for c in agent.call.call_args_list))

    def test_without_reader_asks_player_to_use_launcher(self):
        from src.kibo.game_launcher import LaunchPaused
        manager = Mock()
        manager.child_session_client.return_value.call.return_value = dict(exists=False, session=29)
        with self.assertRaises(LaunchPaused):
            prepare(manager, 29, Mock(), lambda frame: ("就绪", None), Mock(), sleep=lambda _: None)


class FakeAgent:
    """子会话代理：按配置的窗口返回启动器或游戏窗口。"""
    def __init__(self, launcher_open=False):
        self.window, self.launcher, self.game, self.calls, self.pressed = None, launcher_open, False, [], []

    def call(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if cmd == "configure":
            self.window = kw["window"]["exe"][0]
        elif cmd == "window_info":
            return {"exists": self.game if self.window.startswith("Azur") else self.launcher}
        elif cmd == "launch":
            self.launcher = True
        return {"ok": True}

    try_call = call

    def press(self, x, y):
        self.pressed.append({"x": x, "y": y})
        self.game = True

    def frame(self):
        return object()


class LauncherTests(unittest.TestCase):
    def run_launcher(self, agent, texts, **kw):
        from src.kibo.game_launcher import start_via_launcher
        with patch("src.kibo.game_launcher.launcher_path", return_value=Path("X:/1.0/launcher.exe")), \
                patch("src.kibo.game_launcher.save_shot"):
            press = kw.pop("press", agent.press)
            return start_via_launcher(agent, Path("X:/g/AzurPromilia.exe"), lambda f: boxes(*texts), Mock(),
                                      press, sleep=lambda _: None, **kw)

    def test_opens_launcher_and_clicks_recognised_start(self):
        agent = FakeAgent()
        self.assertTrue(self.run_launcher(agent, ["公告", "启动游戏"]))
        launched = [kw["path"] for c, kw in agent.calls if c == "launch"]
        self.assertEqual([Path(p).name for p in launched], ["launcher.exe"])
        self.assertEqual(agent.pressed, [{"x": 50, "y": 40}])
        self.assertEqual(agent.calls[-1], ("configure", {"window": __import__("src.kibo.game_launcher", fromlist=["x"]).GAME_WINDOW}))

    def test_update_screen_is_never_clicked(self):
        from src.kibo.game_launcher import LaunchPaused
        agent = FakeAgent(launcher_open=True)
        clock = iter(range(0, 1000, 5))
        with patch("src.kibo.game_launcher.time.monotonic", side_effect=lambda: next(clock)), \
                self.assertRaises(LaunchPaused):
            self.run_launcher(agent, ["更新游戏", "下载中"])
        self.assertEqual(agent.pressed, [])

    def test_without_risk_consent_does_not_click(self):
        from src.kibo.game_launcher import LaunchPaused
        agent = FakeAgent(launcher_open=True)
        with self.assertRaises(LaunchPaused):
            self.run_launcher(agent, ["启动游戏"], press=None)
        self.assertEqual(agent.pressed, [])

    def test_finds_newest_launcher_next_to_game(self):
        import tempfile, os
        from src.kibo.game_launcher import launcher_path
        with tempfile.TemporaryDirectory() as root:
            game = Path(root, "AzurPromilia_Game", "AzurPromilia.exe")
            game.parent.mkdir()
            game.write_text("")
            for i, version in enumerate(("1.0.2.1", "1.0.2.2")):
                exe = Path(root, version, "launcher.exe")
                exe.parent.mkdir()
                exe.write_text("")
                os.utime(exe, (1000 + i, 1000 + i))
            self.assertEqual(launcher_path(game).parent.name, "1.0.2.2")
            self.assertIsNone(launcher_path(Path(root, "x", "y", "AzurPromilia.exe")))


    def test_full_loop_uses_only_recognized_centres(self):
        manager = Mock()
        agent = manager.child_session_client.return_value
        agent.call.return_value = dict(exists=True, session=29, foreground=True, hwnd=5)
        agent.frame.return_value = SimpleNamespace(shape=(100, 200, 3))
        sequence = iter([(boxes("加载中"), False), (boxes("公告", "×"), False),
                         (boxes("点击进入"), False), ([], True)])
        click = Mock()
        prepare(manager, 29, Mock(), lambda frame: decision(*next(sequence)), click, sleep=lambda _: None)
        self.assertEqual([call.args for call in click.call_args_list], [(.25, .4), (.25, .4)])

    def test_protected_screen_saves_once_and_stops(self):
        from src.kibo.game_launcher import LaunchPaused
        manager = Mock()
        agent = manager.child_session_client.return_value
        agent.call.return_value = dict(exists=True, session=29, foreground=True)
        click = Mock()
        with patch("src.kibo.game_launcher.save_shot") as shot, self.assertRaises(LaunchPaused):
            prepare(manager, 29, Mock(), lambda _: decision(boxes("月卡", "点击进入"), True), click)
        shot.assert_called_once_with(agent.frame.return_value)
        click.assert_not_called()


class OkAutoStartTests(unittest.TestCase):
    def test_ok_auto_start_opens_launcher_not_game(self):
        import tempfile
        from src.config import config, launcher_for
        self.assertIs(config["windows"]["calculate_pc_exe_path"], launcher_for)
        with tempfile.TemporaryDirectory() as root:
            game = Path(root, "AzurPromilia_Game", "AzurPromilia.exe")
            game.parent.mkdir()
            game.write_text("")
            self.assertIsNone(launcher_for(str(game)))  # 没有启动器：不自动启动
            launcher = Path(root, "1.0.2.2", "launcher.exe")
            launcher.parent.mkdir()
            launcher.write_text("")
            self.assertEqual(Path(launcher_for(str(game))), launcher)
