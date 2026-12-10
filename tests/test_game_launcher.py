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

    def test_launch_once_while_waiting_for_window(self):
        manager = Mock()
        agent = manager.child_session_client.return_value
        missing = dict(exists=False, session=29)
        agent.call.side_effect = [missing, {"ok": True}, missing, dict(exists=True, session=29)]
        with patch("src.kibo.game_launcher.game_path", return_value=Path("X:/game/AzurPromilia.exe")):
            click = Mock()
            prepare(manager, 29, Mock(), lambda frame: ("就绪", None), click, sleep=lambda _: None)
        self.assertEqual(sum(call.args == ("launch",) for call in agent.call.call_args_list), 1)
        click.assert_not_called()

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
