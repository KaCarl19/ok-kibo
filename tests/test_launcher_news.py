"""虚构启动器布局，不连接助手或读取真实画面。"""
import unittest
from itertools import chain, repeat
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo import game_launcher as launch
from src.tasks.KiboRouteTask import KiboRouteTask


FRAME = SimpleNamespace(shape=(772, 1280, 3))
WINDOW = dict(exists=True, foreground=True, session=4, hwnd=7, width=1280, height=772)


def label(name, x=.5, y=.5):
    return SimpleNamespace(name=name, x=round(x*1280)-15, y=round(y*772)-8,
                           width=30, height=16, confidence=.99)


def page():
    return [label("蓝色星原", .09, .12), label("新闻", .26, .795), label("活动", .335, .795),
            label("公告", .405, .795), label("03月01日更新维护停机公告", .30, .85),
            label("03-01", .425, .85), label("版本1.2.3.4", .8, .96), label("启动游戏", .805, .895)]


class LauncherNewsTests(unittest.TestCase):
    def test_news_needs_position_and_complete_header(self):
        boxes = page()
        self.assertEqual(launch.launcher_decision([b.name for b in boxes]), "更新")
        self.assertEqual(launch.launcher_decision(launch.launcher_labels(boxes, FRAME)), "启动")
        for i in (1, 2, 3, 4, 5, 7):
            changed = page()
            changed[i].y = 320
            self.assertEqual(launch.launcher_decision(launch.launcher_labels(changed, FRAME)), "更新")

    def test_never_hide_other_controls(self):
        for words in (("更新",), ("需要", "更新"), ("下载中",), ("确认",), ("登录",),
                      ("购", "买"), ("检查更新",), ("启动游戏",), ("未知指令",)):
            with self.subTest(words=words):
                names = launch.launcher_labels(page() + [label(w) for w in words], FRAME)
                with self.assertRaises(launch.LaunchPaused):
                    launch.block_sensitive(names, launcher=True)

    def test_banner_never_masks_an_action_or_unrelated_dialog(self):
        poster = [label("专题页", .07, .685), label("春·蓝色星原", .085, .85)]
        for text, expected in (("春日物语", True), ("立即启动", False), ("确认购买", False),
                               ("切换账号", False), ("资源下载", False)):
            boxes = page() + poster + [label(text, .08, .885)]
            self.assertEqual(launch.launcher_decision(launch.launcher_labels(boxes, FRAME)) == "启动", expected)
        boxes = page() + poster + [label("春日物语", .08, .885), label("需要人工处理")]
        self.assertNotEqual(launch.launcher_decision(launch.launcher_labels(boxes, FRAME)), "启动")

    def test_route_only_presses_after_fresh_foreground_review(self):
        for issue in ("遮挡", "换窗", "更新", "丢帧", "正常"):  # 「移动」改为重新看，见 test_startup_gates 的 test_button_moved_in_the_review_frame_is_looked_at_again
            with self.subTest(issue=issue):
                agent = Mock()
                game = dict(exists=False, session=4)
                window = dict(WINDOW, foreground=issue != "遮挡")
                info = iter((game, window, window, dict(window, hwnd=8 if issue == "换窗" else 7),
                             dict(game, exists=True)))
                agent.frame.side_effect = [FRAME, FRAME]
                if issue == "丢帧":
                    # 页面静止时截图接口拿不到新帧。复核会重新核对窗口再等，一直等不到才放弃，不点击。
                    info = chain((game,), repeat(window))
                    agent.frame.side_effect = chain((FRAME,), repeat(None))
                agent.call.side_effect = lambda cmd, **kw: next(info) if cmd == "window_info" else None
                review = page()
                if issue == "更新":
                    review.append(label("立即更新"))
                if issue == "移动":
                    review[-1].x += 10
                read, press = Mock(side_effect=[page(), review]), Mock()
                if issue == "更新":
                    # 更新提示要连续三帧都在才停下（启动器刚打开时新闻栏没画完会短暂误判），期间不点击。
                    info = iter((game, window, window, game, window, game, window))
                    agent.frame.side_effect = [FRAME] * 4
                    read = Mock(side_effect=[page(), review, review, review])
                with patch.object(launch, "launcher_path", return_value=True):
                    def run():
                        return launch.start_via_launcher(agent, "AzurPromilia.exe", read, Mock(),
                                                         press, sleep=Mock(), session=4)
                    if issue in ("正常", "遮挡"):
                        # 主人 2026-12-21：启动器不在前台（「遮挡」）不再停下，照常交给命中测试点击。
                        self.assertTrue(run())
                        press.assert_called_once_with(1030, 691, window=window)
                    else:
                        with self.assertRaises(launch.LaunchPaused):
                            run()
                        press.assert_not_called()
                self.assertNotIn("front", [call.args[0] for call in agent.try_call.call_args_list])

    def test_route_waits_while_title_is_still_visible(self):
        agent, click = Mock(), Mock()
        agent.call.return_value = WINDOW
        agent.frame.return_value = FRAME
        entry = ("点击", label("开始旅程"))
        for last in (("就绪", None), ("遇到氪金画面", None)):
            click.reset_mock()
            inspect = Mock(side_effect=chain((entry, entry), repeat(last)))
            def run():
                launch.prepare(Mock(), 4, Mock(), inspect, click, sleep=Mock(), bound_agent=agent)
            if last[0] == "就绪":
                run()
            else:
                with patch.object(launch, "save_shot"), self.assertRaises(launch.LaunchPaused):
                    run()
            click.assert_called_once()

    def test_during_recovery_update_cannot_become_a_skipped_segment(self):
        task = SimpleNamespace(log_info=Mock(), info_set=Mock())
        with patch.object(KiboRouteTask, "_game_lost", return_value="离线"), \
                patch.object(KiboRouteTask, "_restore_game", side_effect=launch.UpdateRequired()), \
                self.assertRaises(launch.UpdateRequired):
            KiboRouteTask._recover_game(task, "第 1 段")

    def test_update_between_title_frames_is_reported(self):
        agent, action = Mock(), Mock()
        agent.call.return_value = WINDOW
        agent.frame.return_value = FRAME
        inspect = Mock(side_effect=[("点击", label("开始旅程")), ("需要手动处理游戏更新", None)])
        with self.assertRaises(launch.UpdateRequired):
            launch.prepare(Mock(), 4, Mock(), inspect, action, sleep=Mock(), bound_agent=agent)
        action.assert_not_called()

    def test_changed_title_or_sensitive_overlay_aborts(self):
        for second in (("需要人工确认弹窗", None), ("遇到氪金画面", None)):         # 登录是等，见 test_child_prepare
            agent, action = Mock(), Mock()
            agent.call.return_value = WINDOW
            agent.frame.return_value = FRAME
            inspect = Mock(side_effect=chain((("点击", label("开始旅程")),), repeat(second)))
            with self.subTest(second=second[0]), patch.object(launch, "save_shot"), self.assertRaises(launch.LaunchPaused):
                launch.prepare(Mock(), 4, Mock(), inspect, action, sleep=Mock(), bound_agent=agent)
            action.assert_not_called()

    def test_moved_title_button_is_never_clicked_at_the_old_spot(self):
        # 2026-12-21 实机修订：复核帧里按钮挪了位置不再停下，但旧位置不点，下一轮重新认。
        agent, action = Mock(), Mock()
        agent.call.return_value = WINDOW
        agent.frame.return_value = FRAME
        inspect = Mock(side_effect=[("点击", label("开始旅程")), ("点击", label("开始旅程", .6)), *[("遇到氪金画面", None)] * 3])
        with patch.object(launch, "save_shot"), self.assertRaises(launch.LaunchPaused):
            launch.prepare(Mock(), 4, Mock(), inspect, action, sleep=Mock(), bound_agent=agent)
        action.assert_not_called()
        self.assertEqual(inspect.call_count, 5)

    def test_launch_blocked_on_unknown_game_state_or_foreign_session(self):
        for info in (None, {}, dict(session=4, exists=0), dict(session=5, exists=False)):
            agent = Mock()
            agent.call.return_value = info
            with patch.object(launch, "launcher_path", return_value=True), self.assertRaises(launch.LaunchPaused):
                launch.start_via_launcher(agent, "AzurPromilia.exe", Mock(), Mock(), None, session=4)
            self.assertEqual([c.args[0] for c in agent.call.call_args_list], ["configure", "window_info"])

    def test_launcher_review_exceeding_deadline_never_acts(self):
        agent, action = Mock(), Mock()
        infos = iter((dict(session=4, exists=False), WINDOW, WINDOW, WINDOW))
        agent.call.side_effect = lambda cmd, **kw: next(infos) if cmd == "window_info" else None
        agent.frame.return_value = FRAME
        with patch.object(launch, "launcher_path", return_value=True), \
                patch.object(launch.time, "monotonic", side_effect=(0, 1, 151)), \
                self.assertRaisesRegex(launch.LaunchPaused, "超时"):
            launch.start_via_launcher(agent, "AzurPromilia.exe", lambda _: page(), Mock(),
                                      action, sleep=Mock(), session=4)
        action.assert_not_called()
