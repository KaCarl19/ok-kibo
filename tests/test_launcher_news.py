"""虚构启动器布局，不连接助手或读取真实画面。"""
import unittest
from itertools import chain, repeat
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import game_launcher as launch
from src.kibo.servers import Proof
from src.tasks.KiboRouteTask import KiboRouteTask


FRAME = SimpleNamespace(shape=(772, 1280, 3))
WINDOW = dict(exists=True, foreground=True, session=4, hwnd=7, width=1280, height=772)


def setUpModule():
    """假的游戏路径上没有文件，认不出是哪个服。这里只看认成国服以后怎么走，认服的用例在 test_game_launcher.AbroadTests。"""
    known = patch.object(launch, "of_game", return_value=Proof("zh-CN", "", False))
    known.start()
    unittest.addModuleCleanup(known.stop)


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
        for i in (4, 5, 7):                                 # 标题、日期、按钮
            changed = page()
            changed[i].y = 320
            self.assertEqual(launch.launcher_decision(launch.launcher_labels(changed, FRAME)), "更新")

    def test_the_stop_notice_is_known_without_the_tabs(self):
        """2026-12-24 真的画面（本机时间，字和位置照日志抄）：页签只读出一两个，停机公告被当成要更新。"""
        foot, head = label("当前版本：1.0.0", .8094, .9579), [label("蓝色星原", .09, .12), label("X", .96, .1), label("专题页", .07, .685)]
        tab, second = label("新闻", .26, .794), label("活动", .3324, .794)
        for name, more, seen in (("04:07", [tab], [(.298, .8977), (.4211, .897)]), ("04:54", [tab, second, label("", .5, .2)], [(.2977, .8977), (.4211, .8957)]),
                                 ("22:41", [tab], [(.2977, .8977), (.4207, .897)]), ("一个页签都没有", [], [(.2977, .8977), (.4207, .897)])):
            with self.subTest(name):
                notice, date = label("12月17日更新维护停机公告", *seen[0]), label("12.14", *seen[1])
                boxes = [*head, *more, notice, date, foot, label("启动游戏", .805, .895)]
                self.assertEqual("启动", launch.launcher_decision(launch.launcher_labels(boxes, FRAME)))
                for word, x, y in (("更新", .805, .8), ("立即更新", .5, .5), ("下载中", .6, .93), ("需要更新", .3, .85), ("更新", .3, .85), ("确认", .5, .6)):
                    names = launch.launcher_labels([*boxes, label(word, x, y)], FRAME)
                    with self.assertRaises(launch.LaunchPaused, msg=word):
                        launch.block_sensitive(names, launcher=True)

    def test_any_dated_notice_in_the_list_is_only_news(self):
        """2026-12-31 真的画面：「活动」「公告」两个页签颜色太淡没读出来，新换的两条标题不是老样子，「启动游戏」就没敢点。"""
        head = [label("新闻", .26, .794), label("专题页", .07, .685), label("当前版本：1.0.0", .8094, .9579)]
        for rows in ([("12月31日外挂违规行为处理公告", .31, .897)], [("1月5日版本更新停机维护公告", .304, .8535), ("12月31日外挂违规行为处理公告", .31, .897)]):
            boxes = [*head, *(box for text, x, y in rows for box in (label(text, x, y), label("12.31", .4215, y))), label("启动游戏", .805, .895)]
            with self.subTest(rows=len(rows)):
                self.assertEqual("启动", launch.launcher_decision(launch.launcher_labels(boxes, FRAME)))
                for word, x, y in (("立即更新", .5, .5), ("请先登录", .5, .6), ("支付6元", .6, .6), ("确认", .5, .6), ("没见过的一句话", .5, .6)):
                    with self.assertRaises(launch.LaunchPaused, msg=word):
                        launch.block_sensitive(launch.launcher_labels([*boxes, label(word, x, y)], FRAME), launcher=True)

    def test_other_headlines_under_the_news_tab_are_news_too(self):
        """1 月 5 日前后多半会有的几种写法，和只读出半截的。「新闻」页签没读出来的，照旧要整句「几月几日……公告」。"""
        for text in ("1月3日版本预下载公告", "12月31日外挂违规行为处理情况", "1.1版本「镜花洲」前瞻", "挂违规行为处理公告", "关于账号安全的说明", "新角色「丁香」登场"):
            row = [label(text, .31, .897), label("12.31", .4215, .897), label("启动游戏", .805, .895)]
            with self.subTest(text):
                self.assertEqual("启动", launch.launcher_decision(launch.launcher_labels([label("新闻", .26, .794), *row], FRAME)))
                if text != "1月3日版本预下载公告":
                    with self.assertRaises(launch.LaunchPaused):
                        launch.block_sensitive(launch.launcher_labels(row, FRAME), launcher=True)
                for away in ([label("新闻", .26, .3)], [label("新闻", .6, .794)], [label("新闻", .26, .794), label("新闻", .3, .7)]):
                    if text != "1月3日版本预下载公告":
                        with self.assertRaises(launch.LaunchPaused):
                            launch.block_sensitive(launch.launcher_labels([*away, *row], FRAME), launcher=True)

    def test_an_unclear_page_is_looked_at_again_but_a_login_is_not(self):
        """只读出半截、又没读到页签的一眼：多看几眼，自己过去了就照点。登录、付费、弹窗一眼就停。"""
        start = label("启动游戏", .805, .895)
        half = [label("挂违规行为处理公告", .33, .897), label("12.31", .4215, .897), start]
        self.assertRaises(launch.PageUnclear, launch.block_sensitive, launch.launcher_labels(half, FRAME), launcher=True)
        for text in ("请先登录", "支付6元", "确认"):
            with self.assertRaises(launch.LaunchPaused) as stop:
                launch.block_sensitive(launch.launcher_labels([start, label(text)], FRAME), launcher=True)
            self.assertNotIsInstance(stop.exception, launch.PageUnclear)
        for why, reads, looked in (("自己过去", [half, half, []], 3), ("一直在", [half] * 5, 3), ("登录", [[start, label("请先登录")]] * 5, 1)):
            info = iter((*(dict(exists=False, session=4), WINDOW) * looked, dict(exists=True, session=4)))
            agent, press, read = Mock(), Mock(), Mock(side_effect=reads)
            agent.frame.return_value = np.zeros((772, 1280, 3), np.uint8)
            agent.call.side_effect = lambda cmd, **kw: next(info) if cmd == "window_info" else None
            with self.subTest(why), patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"):
                go = lambda: launch.start_via_launcher(agent, "AzurPromilia.exe", read, Mock(), press, sleep=Mock(), session=4)
                if why == "自己过去":
                    self.assertTrue(go())
                else:
                    self.assertRaises(launch.LaunchPaused, go)
                self.assertEqual(looked, read.call_count)
                press.assert_not_called()

    def test_a_dated_line_that_asks_for_something_is_not_news(self):
        for text in ("1月5日请立即更新客户端公告", "1月5日点击下载公告", "1月5日需要更新公告", "1月5日登录公告", "1月5日充值公告", "1月5日外挂处理公告确定"):
            boxes = [label("新闻", .26, .794), label(text, .31, .897), label("12.31", .4215, .897), label("启动游戏", .805, .895)]
            with self.subTest(text), self.assertRaises(launch.LaunchPaused):
                launch.block_sensitive(launch.launcher_labels(boxes, FRAME), launcher=True)

    def test_half_a_headline_beside_it_is_looked_at_again(self):
        """13:15 那次多一条只读出后半截的标题，「新闻」页签也没读出来：照旧当成「要更新」再看一眼，不能变成当场停下。"""
        boxes = [label("活动", .3324, .794), label("挂违规行为处理情况", .3348, .8523), label("12.24", .4215, .8523),
                 label("12月17日更新维护停机公告", .2973, .897), label("12.14", .4211, .8957), label("启动游戏", .805, .895)]
        with self.assertRaises(launch.UpdateRequired):
            launch.block_sensitive(launch.launcher_labels(boxes, FRAME), launcher=True)

    def test_the_same_words_elsewhere_still_stop(self):
        notice = "12月17日更新维护停机公告"
        for why, rows in (("正中的弹窗", [label(notice, .45, .5), label("12.14", .55, .5)]), ("没有日期", [label(notice, .298, .8977)]),
                          ("日期不在同一行", [label(notice, .298, .8977), label("12.14", .4211, .85)]), ("日期在左边", [label(notice, .298, .8977), label("12.14", .2, .8977)]),
                          ("在按钮那一边", [label(notice, .7, .86), label("12.14", .82, .86)]), ("左上角", [label(notice, .298, .3), label("12.14", .4211, .3)]),
                          ("多了字", [label(notice + "请更新", .298, .8977), label("12.14", .4211, .8977)]), ("少了字", [label("更新维护停机公告", .298, .8977), label("12.14", .4211, .8977)])):
            with self.subTest(why), self.assertRaises(launch.UpdateRequired):
                launch.block_sensitive(launch.launcher_labels([*rows, label("启动游戏", .805, .895)], FRAME), launcher=True)

    def test_the_log_never_says_what_was_on_the_screen(self):
        private = ["小明的秘密基地", "UID88664422", "mingming@example.com", "5月5日小明生日"]
        boxes = [label("新闻", .26, .794), label("启动游戏", .805, .895), label("请先登录", .5, .6), label("支付6元", .6, .6), label("05.05", .425, .85), label("新闻", .1, .1),
                 *(label(text, .3, y) for text, y in zip(private, (.6, .65, .7, .85)))]
        with patch.object(launch, "_told", None), self.assertLogs(launch.logger, "INFO") as said:
            for _ in range(3):
                launch.launcher_labels(boxes, FRAME)
            boxes[0].name = "活动"
            launch.launcher_labels(boxes, FRAME)
        told = "\n".join(said.output)
        self.assertEqual(2, len(said.output), "同一个画面连着看三眼只写一次")
        for text in (*private, "小明", "88664422", "mingming", "请先", "05.05", "6元"):
            self.assertNotIn(text, told)
        for part in ("登录", "支付", "价格", "新闻有 活动无 公告无", "中文 7 字，在 0.30,0.60，把握 0.99", "带日期的标题 8 字", "字母 11 字"):
            self.assertIn(part, told)

    def test_a_page_that_went_away_by_itself_leaves_a_picture(self):
        """日志里不写原文，那就得有图：看一两眼就自己过去的，以前一张都没留。登录画面照旧不留。"""
        frame, half = np.zeros((772, 1280, 3), np.uint8), [label("挂违规行为处理情况", .3348, .8523), label("12.24", .4215, .8523)]
        half.append(label("新闻", .1, .1))                   # 页签有两块，说不准哪块是真的：标题不当新闻
        for why, more, eyes, kept in (("要更新", [label("需要更新")], 2, 1), ("半截标题", half, 2, 1), ("换了一样", None, 2, 2), ("登录", [label("请先登录")], 1, 0)):
            pages = [[b for b in page() if b.name != "公告"] + (more or [label("需要更新" if k else "下载中", .5, .5)]) for k in range(eyes)]
            info = iter((*(dict(exists=False, session=4), WINDOW) * eyes, dict(exists=True, session=4)))
            agent, press = Mock(), Mock()
            agent.frame.return_value = frame
            agent.call.side_effect = lambda cmd, **kw: next(info) if cmd == "window_info" else None
            with self.subTest(why), patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot") as shot:
                try:
                    self.assertTrue(launch.start_via_launcher(agent, "AzurPromilia.exe", Mock(side_effect=pages), Mock(), press, sleep=Mock(), session=4))
                except launch.UpdateRequired:
                    raise
                except launch.LaunchPaused:
                    self.assertEqual("登录", why)
                self.assertEqual(kept, shot.call_count)
                press.assert_not_called()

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
