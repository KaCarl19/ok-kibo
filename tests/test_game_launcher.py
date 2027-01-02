import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from pathlib import Path

import numpy as np

from src.kibo.game_launcher import (LaunchPaused, UpdateRequired, block_sensitive, decision,
                                    home_confirm_box, home_text, launcher_decision, launcher_labels,
                                    prepare, review_launcher, _launcher_target_boxes, START_WORDS)
from src.kibo.servers import Proof


# 假的游戏路径上没有文件，认不出是哪个服；这几处只看认成国服以后怎么走。认服自己的用例在 AbroadTests
AS_CHINESE = patch("src.kibo.game_launcher.of_game", return_value=Proof("zh-CN", "", False))


def boxes(*texts):
    return [SimpleNamespace(name=text, x=40, y=30, width=20, height=20) for text in texts]


class ProgressTests(unittest.TestCase):
    def test_what_counts_as_progress(self):
        from src.kibo.game_launcher import progress_text
        for texts, want in ((("正在检查更新…(98.00%)",), "98.00%"), (("37 %", "正在下载"), "37%"), (("３７％",), "37%"), (("120MB/1.2GB", "3.4MB/s"), "120MB/1.2GB 3.4MB"),
                            (("120/1200MB",), "120/1200MB"), (("AppVer:1.0.0.30", "第3天", "1080"), ""), ((), "")):
            self.assertEqual(want, progress_text(boxes(*texts)), texts)
        self.assertEqual("", progress_text(None))

    def test_only_numbers_that_move_count(self):
        from src.kibo.game_launcher import Progress
        going = Progress(100.)
        going.see("", 101.)
        self.assertLess(going.until, 0)
        going.see("37%", 110.)
        self.assertEqual((230., False), (going.until, going.moving(111.)), "头一回看到，说不准在不在走")
        for at in range(120, 200, 10):                                      # 停在 37，偶尔读成 31
            going.see("31%" if at % 20 else "37%", at)
        self.assertEqual(250., going.until)
        going.see("38%", 200.)
        self.assertEqual((320., True, False), (going.until, going.moving(210.), going.moving(321.)))
        self.assertEqual([True, False, True], [going.due(at) for at in (210., 220., 241.)], "半分钟最多一句")
        going.see("99%", 2450.)
        self.assertEqual(2500., going.until, "一共不超过 40 分钟")


    def test_busy_only_while_the_number_is_there_and_moving(self):
        """这一屏算不算在准备资源：字上没有数字了就不算；头一回见的等 10 秒，变过的停了 90 秒才不算。"""
        from src.kibo.game_launcher import FIRST_S, PROGRESS_S, STILL_S, Progress
        self.assertLess(STILL_S, PROGRESS_S, "时限到以前，要轮得到去按 Esc")
        going = Progress(0.)
        self.assertFalse(going.busy("12%", 5.), "还没看过")
        going.see("12%", 10.)
        self.assertEqual((True, False, False), (going.busy("12%", 10. + FIRST_S - 1), going.busy("12%", 10. + FIRST_S), going.busy("", 11.)))
        going.see("13%", 30.)
        self.assertEqual((True, False, False), (going.busy("13%", 30. + STILL_S - 1), going.busy("13%", 30. + STILL_S), going.busy("", 31.)))
        going.see("14%", 2395.)
        self.assertEqual((True, False), (going.busy("14%", 2399.), going.busy("14%", 2401.)), "一共不超过 40 分钟")
        with patch("src.kibo.game_launcher.PROGRESS_MOST_S", 0.):
            off = Progress(0.)
        off.see("1%", 1.)
        self.assertFalse(off.busy("1%", 1.), "写 0 就是老样子")


class GameLauncherTests(unittest.TestCase):
    def test_saved_login_sequence(self):
        sequence = [(boxes("加载中"), False), (boxes("公告", "×"), False),
                    (boxes("点击进入"), False), ([], True)]
        actual = [decision(words, world) for words, world in sequence]
        self.assertEqual([(state, target and target.name) for state, target in actual],
                         [("等待", None), ("点击", "×"), ("点击", "点击进入"), ("就绪", None)])

    def test_boot_health_notice_waits_but_never_hides_real_prompts(self) -> None:
        notice = ("警告：游戏前详阅读", "有极少数的人在观看一些视觉影像时可能会突然癫痫发作，这些影像包括电子游戏中出现的闪光或图形",
                  "游戏，并且请您于再次进行本游戏之前咨询您的医生", "后，症状仍没有减退，请立即寻求医生的诊疗。")
        self.assertEqual(decision(boxes(*notice), False), ("等待", None))
        self.assertEqual(decision(boxes(*notice, "确定"), False)[0], "需要人工确认弹窗")
        self.assertEqual(decision(boxes("警告", "确定"), False)[0], "需要人工确认弹窗")
        # 12-31 实机：游戏里开着活跃页，「累计登录 5 天」被当成停在登录画面，白等 10 分钟
        for row in ("每日登录", "累计登录5天", "每曰登录", "每日登录1", "镜花洲登录", "七日登录", "首日登录", "初次登录"):
            self.assertEqual(decision(boxes("日常活跃", "周常活跃", row, "领取"), False), ("未知", None))
        self.assertEqual(decision(boxes("周常活跃", "累计登录5天"), False)[0], "需要手动登录", "两个页签都在才算活跃页")
        for ask in ("请输入验证码", "请输入密码", "实名认证", "游客登录", "点击登录", "登录"):       # 开着活跃页的时候弹出来的，是真要他自己填
            self.assertEqual(decision(boxes("日常活跃", "周常活跃", "累计登录5天", ask), False)[0], "需要手动登录")
        self.assertEqual(decision(boxes(*notice, "立即更新"), False)[0], "需要手动处理游戏更新")

    def test_studio_splash_advice_is_not_a_dialog(self) -> None:
        # 2026-12-21 实测：开场厂商画面的健康忠告含「拒绝盗版游戏」，被当成弹窗按钮而暂停。
        advice = ("MANJUU", "NETWORK TECHNOLOGY", "抵制不良游戏，拒绝盗版游戏。注意自我保护，谨防受骗上当。",
                  "适度游戏益脑，沉迷游戏伤身。合理安排时间，享受健康生活。")
        state, box = decision(boxes(*advice), False)
        self.assertIn(state, ("等待", "未知"))
        self.assertIsNone(box)
        self.assertEqual(decision(boxes(*advice, "拒绝"), False)[0], "需要人工确认弹窗")
        self.assertEqual(decision(boxes(*advice, "确定"), False)[0], "需要人工确认弹窗")
        self.assertEqual(decision(boxes("是否拒绝", "同意"), False)[0], "需要人工确认弹窗")

    def test_faint_resource_version_line_does_not_block_the_title(self) -> None:
        # 2026-12-21 实测：左上角第二行资源版本号很淡，OCR 丢了「ResVer」前缀，只剩数字、点和冒号，
        # 被当成未知文字，停在「需要人工确认标题画面」。
        page = ("AppVer:1.0.0.30", ":2868078.35614636.35614636.35614636:3561", "蓝色星原", "16+", "适龄提示",
                "游戏著作权人：上海积咪网络科技有限公司运营单位：上海积咪网络科技有限公司",
                "审批文号：国新出审〔2023〕1787号著作权登记号：2023SR0534580", "ICP备案:沪ICP备2025121680号-2A")
        state, box = decision(boxes(*page, "开始旅程"), False)
        self.assertEqual((state, box.name), ("点击", "开始旅程"))
        # 短数字、带货币或带文字的不算版本号。
        for other in ("648.00", "¥648.00", "30.5:1", "剩余12.30.45.60.70", "2868078.35614636确认"):
            self.assertEqual(decision(boxes(*page, "开始旅程", other), False)[0] == "点击", False, other)

    def test_welcome_back_banner_waits_and_is_never_clicked(self) -> None:
        # 2026-12-21 实测：自动登录成功后顶部闪过「138****0000 欢迎回来」和「切换账号」，
        # 「账号」被当成登录页，停在「需要手动登录」。横幅会自己消失，只等，不点。
        for banner in (("138****0000欢迎回来", "切换账号"), ("138****0000", "欢迎回来", "切换账号")):
            state, box = decision(boxes(*banner), False)
            self.assertIn(state, ("等待", "未知"), banner)
            self.assertIsNone(box)
        # 真正的登录页照旧停下。
        for page in (("切换账号",), ("欢迎回来", "切换账号", "请输入密码"), ("欢迎回来", "账号登录"),
                     ("欢迎回来", "切换账号", "登录"), ("手机号", "验证码", "登录")):
            self.assertEqual(decision(boxes(*page), False)[0], "需要手动登录", page)

    def test_update_status_without_a_button_only_waits(self) -> None:
        # 2026-12-21 实测：进标题页前依次出现「正在检查更新…(98.00%)」「更新完毕，即将进入游戏！」，
        # 都被当成更新提示而暂停。主人：「加载时间不是一直一模一样的，只要你识别到开始旅程就点击进入游戏」。
        # 没有按钮的进度和提示只等，不点、不暂停。
        for line in ("正在检查更新…(98.00%)", "正在检查更新…（0%）", "正在检查更新…", "正在校验资源(12.5%)",
                     "更新完毕，即将进入游戏！", "正在下载更新(98.00%)", "正在更新资源，请稍候", "资源更新中 3/120"):
            self.assertEqual(decision(boxes("蓝色星原", line), False), ("等待", None), line)
            self.assertEqual(decision(boxes(line), False), ("等待", None), line)
        self.assertEqual(decision(boxes("蓝色星原", "发现新版本", "正在检查更新…(98.00%)"), False), ("等待", None))
        # 有按钮要玩家点的更新照旧停下，不代点。
        for page in (("正在检查更新…(98.00%)", "确定"), ("正在检查更新…(98.00%)", "立即更新"),
                     ("发现新版本，是否更新", "确定", "取消"), ("本地资源需要更新", "确定"),
                     ("检查更新失败", "重试"), ("更新",), ("立即更新",), ("下载",), ("需要修复", "修复")):
            self.assertNotEqual(decision(boxes("蓝色星原", *page), False)[0], "等待", page)
        # 标题入口旁边出现更新字样时不点入口。
        self.assertNotIn(decision(boxes("AppVer:1.0.0.30", "开始旅程", "本地资源需要更新"), False)[0], ("点击", "等待"))

    def test_half_drawn_version_label_does_not_block_the_title(self) -> None:
        # 2026-12-21 实测：标题页淡入时左上角版本号只读出「App」，被当成未知文字而暂停。
        footer = "游戏著作权人：上海积咪网络科技有限公司运营单位：上海积咪网络科技有限公司"
        for part in ("App", "AppV", "AppVer", "Res", "ResVer:", "AppVer:1.0"):
            state, box = decision(boxes(part, "蓝色星原", "开始旅程", "16+", footer), False)
            self.assertEqual((state, getattr(box, "name", None)), ("点击", "开始旅程"), part)
        for other in ("Apple", "Pay", "VIP", "Buy", "Appx"):
            state, _ = decision(boxes(other, "蓝色星原", "开始旅程", "16+", footer), False)
            self.assertNotEqual(state, "点击", other)

    def test_title_start_journey_is_clicked(self):
        # 2026-12-10 1.0.4 实测：标题画面按钮是「开始旅程」，OCR 带装饰点
        for word in ("开始旅程", "·开始旅程", "开始旅程·"):
            state, box = decision(boxes("游戏著作权人：上海积咪网络科技有限公司", word), False)
            self.assertEqual((state, box.name), ("点击", word))

    def test_title_screen_without_button_text_clicks_button_spot(self):
        # 2026-12-10 实测：OCR 只读到版本号和版权行，读不到发光的「开始旅程」
        state, box = decision(boxes("AppVer:1.0.0.30", "游戏著作权人：上海积咪网络科技有限公司", "适龄提示"), False)
        self.assertEqual((state, box.name, box.base), ("点击", "开始旅程", (1920, 1080)))
        self.assertEqual(decision(boxes("AppVer:1.0.0.30"), False), ("未知", None))
        self.assertEqual(decision(boxes("AppVer:1.0.0.30", "适龄提示", "购买"), False), ("遇到氪金画面", None))

    def test_isolated_checks_only_wait_without_a_target(self) -> None:
        for word in ("检查中", "正在检查…", "正在校验", "校验中..."):
            with self.subTest(word=word):
                block_sensitive([word])
                block_sensitive([word], launcher=True)
                self.assertEqual(decision(boxes(word), False), ("等待", None))
                self.assertEqual(launcher_decision([word]), "等待")
                for other in ("开始旅程", "启动游戏", "确定", "下载", "重新连接", "支付", "未知内容"):
                    mixed = [word, other]
                    with self.assertRaises(LaunchPaused):
                        block_sensitive(mixed)
                    if other == "未知内容":
                        # 主人 2026-12-21：进标题页前没有按钮的文字只等。游戏画面里不再因此暂停，也不点击。
                        self.assertEqual(decision(boxes(*mixed), False), ("等待", None))
                    else:
                        self.assertNotIn(decision(boxes(*mixed), False)[0], ("等待", "点击", "就绪"))
                    self.assertNotIn(launcher_decision(mixed), ("启动", "等待"))

    def test_title_never_overrides_an_explicit_resource_prompt(self) -> None:
        # 下载和安装是明确的资源行为。版本号与入口不能证明是否有更新弹窗。
        for word in ("检查更新", "正在校验", "更新中", "安装中", "正在下载", "资源更新",
                     "正在安装", "立即修复", "暂停下载", "下载失败", "修复中", "资源合并中"):
            names = ["AppVer", "ResVer", "开始旅程", word]
            with self.subTest(word=word):
                with self.assertLogs("ok.kibo.game_launcher", "INFO") as logs, self.assertRaises(UpdateRequired):
                    block_sensitive(names)
                self.assertIn("下载" if word == "下载失败" else word, logs.output[-1])
                self.assertEqual(decision(boxes(*names), False), ("需要手动处理游戏更新", None))

    def test_title_and_launcher_cannot_override_unknown_dialog_or_split_controls(self) -> None:
        for extra in (("需", "要更", "新"), ("下", "载"), ("安", "装"), ("修", "复"),
                      ("付", "款"), ("6", "元"), ("登", "陆"), ("登", "录"), ("确认",),
                      ("未知内容",), ("继续",), ("我已阅读", "同意"), ("系统提示", "×")):
            with self.subTest(extra=extra):
                title = ["AppVer", "ResVer", "开始旅程", *extra]
                launcher = ["启动游戏", *extra]
                with self.assertRaises(LaunchPaused):
                    block_sensitive(title)
                with self.assertRaises(LaunchPaused):
                    block_sensitive(launcher, launcher=True)
                self.assertIsNone(decision(boxes(*title), False, True, True)[1])
                self.assertNotEqual(launcher_decision(launcher), "启动")

    def test_payment_conflict_wins_over_reward_close_and_notice(self) -> None:
        for overlay in (("月卡", "关闭"), ("月卡", "今日奖励"), ("获得", "空白处关闭"), ("公告", "×")):
            for prompt in (("购", "买"), ("充值",), ("验证码",), ("登", "录"), ("更", "新")):
                with self.subTest(overlay=overlay, prompt=prompt):
                    self.assertIsNone(decision(boxes(*overlay, *prompt), False, True, True)[1])

    def test_the_daily_claim_page_counts_down_by_itself_so_only_wait(self) -> None:
        """主人 2026-12-24 04:44 实机：每天头一次进游戏，月卡领取那一屏写着「订阅」，被当成要花钱的画面停下了。它自己会倒数过去。"""
        for page in (("累计订阅剩余：151天", "点击任意处领取今日订阅配送(5)"), ("累计订阅剩余：151天",), ("点击任意处领取今日订阅配送(4)",)):
            for switch in (False, True):
                with self.subTest(page=page, switch=switch):
                    self.assertEqual(("等待", None), decision(boxes(*page), False, False, switch))
        for extra in ("￥30", "购买", "续费", "前往", "充值", "确认支付"):
            with self.subTest(extra=extra):
                state, spot = decision(boxes("累计订阅剩余：151天", "点击任意处领取今日订阅配送(5)", extra), False, False, True)
                self.assertNotEqual("等待", state)
                self.assertIsNone(spot)
        self.assertEqual("遇到氪金画面", decision(boxes("订阅剩余天数：0日", "飞信订约"), False)[0])       # 商城里买月卡的那一页

    def test_version_labels_without_entry_never_guess_title_click(self):
        self.assertEqual(decision(boxes("AppVer:1.0.0.30", "ResVer:2868078"), False),
                         ("未知", None))

    def test_launcher_check_update_stays_manual(self):
        from src.kibo.game_launcher import launcher_decision
        self.assertEqual(launcher_decision(["启动游戏", "检查更新"]), "更新")

    def test_launcher_static_update_labels_do_not_block_start(self):
        self.assertEqual(launcher_decision(["启动游戏", "更新说明", "任务已更新"]), "启动")

    def test_launcher_promo_click_text_is_static_only_in_lower_left_banner(self):
        frame = SimpleNamespace(shape=(1080, 1920, 3))
        start = SimpleNamespace(name="启动游戏", x=1520, y=950, width=50, height=35,
                                confidence=.82)
        promo = SimpleNamespace(name="云·蓝色星原 点击就玩", x=70, y=880, width=260,
                                height=30, confidence=.74)
        notice = SimpleNamespace(name="公告", x=760, y=830, width=40, height=25,
                                 confidence=.9)
        self.assertEqual(launcher_labels([start, promo, notice], frame), ["启动游戏"])
        update = SimpleNamespace(name="检查更新", x=760, y=500, width=100, height=30,
                                 confidence=.9)
        self.assertEqual(launcher_labels([start, promo, update], frame),
                         ["启动游戏", "云·蓝色星原点击就玩", "检查更新"])

    def test_windowed_launcher_promo_allows_lower_right_start(self):
        frame = SimpleNamespace(shape=(1080, 1920, 3))
        start = SimpleNamespace(name="启动游戏", x=1320, y=760, width=80, height=35,
                                confidence=.88)
        promo = SimpleNamespace(name="云·蓝色星原 点击就玩", x=180, y=780, width=260,
                                height=30, confidence=.76)
        tab = SimpleNamespace(name="公告", x=690, y=470, width=45, height=26,
                              confidence=.9)
        self.assertEqual(launcher_labels([start, promo, tab], frame), ["启动游戏"])

    def test_windowed_launcher_allows_missing_promo_when_unblocked(self):
        frame = SimpleNamespace(shape=(1080, 1920, 3))
        start = SimpleNamespace(name="启动游戏", x=1320, y=760, width=80, height=35,
                                confidence=.88)
        desktop = SimpleNamespace(name="桌面", x=70, y=780, width=60, height=25,
                                  confidence=.9)
        self.assertEqual(launcher_labels([start, desktop], frame), ["启动游戏"])

    def test_windowed_launcher_still_blocks_confirmation_text(self):
        frame = SimpleNamespace(shape=(1080, 1920, 3))
        start = SimpleNamespace(name="启动游戏", x=1320, y=760, width=80, height=35,
                                confidence=.88)
        promo = SimpleNamespace(name="云·蓝色星原 点击就玩", x=180, y=780, width=260,
                                height=30, confidence=.76)
        modal = SimpleNamespace(name="确认", x=880, y=500, width=45, height=26,
                                confidence=.9)
        self.assertEqual(launcher_labels([start, promo, modal], frame),
                         ["启动游戏", "云·蓝色星原点击就玩", "确认"])

    def test_windowed_launcher_keeps_unknown_text_inside_local_region(self):
        frame = SimpleNamespace(shape=(1080, 1920, 3))
        start = SimpleNamespace(name="启动游戏", x=1320, y=760, width=80, height=35,
                                confidence=.88)
        unknown = SimpleNamespace(name="未知操作", x=880, y=500, width=80, height=26,
                                  confidence=.9)
        self.assertEqual(launcher_labels([start, unknown], frame), ["启动游戏", "未知操作"])

    def test_windowed_launcher_ignores_same_text_outside_local_region(self):
        frame = SimpleNamespace(shape=(1080, 1920, 3))
        start = SimpleNamespace(name="启动游戏", x=1320, y=760, width=80, height=35,
                                confidence=.88)
        desktop = SimpleNamespace(name="启动游戏", x=80, y=820, width=80, height=35,
                                  confidence=.9)
        self.assertEqual(launcher_labels([start, desktop], frame), ["启动游戏"])
        self.assertEqual(_launcher_target_boxes([start, desktop], frame), [start])

    def test_route_accepts_only_windowed_desktop_blocker_without_front(self):
        frame = SimpleNamespace(shape=(1080, 1920, 3))
        window = {"exists": True, "foreground": False, "session": 4, "hwnd": 7,
                  "width": 1920, "height": 1080,
                  "foreground_window": {"class": "Progman", "title": ""}}
        start = SimpleNamespace(name=START_WORDS[0], x=1320, y=760, width=80, height=35,
                                confidence=.88)
        agent = Mock()
        agent.call.side_effect = lambda cmd, **kw: window if cmd == "window_info" else None
        agent.frame.return_value = frame
        review_launcher(agent, 4, window, 1360, 777,
                              lambda _frame: [start], Mock())
        self.assertNotIn("front", [item.args[0] for item in agent.call.call_args_list])

    def test_route_review_with_a_moved_button_asks_to_look_again(self):
        # 2026-12-22 实测冷启动停在「启动游戏按钮已移动」：启动器页面还在动，两帧里按钮差了几个像素。
        # 没点就重新看，不停下
        from src.kibo.game_launcher import LauncherClickStale
        frame = SimpleNamespace(shape=(1080, 1920, 3))
        window = {"exists": True, "foreground": True, "session": 4, "hwnd": 7, "width": 1920, "height": 1080}
        moved = SimpleNamespace(name=START_WORDS[0], x=1340, y=760, width=80, height=35, confidence=.88)
        agent = Mock()
        agent.call.return_value = window
        agent.frame.return_value = frame
        with self.assertRaises(LauncherClickStale):
            review_launcher(agent, 4, window, 1360, 777, lambda _frame: [moved], Mock())

    def test_route_ignores_other_foreground_windows_without_front(self):
        # 主人 2026-12-21：「游戏启动器以外的窗口直接无视，直接去点击启动游戏」。
        frame = SimpleNamespace(shape=(1080, 1920, 3))
        window = {"exists": True, "foreground": False, "session": 4, "hwnd": 7,
                  "width": 1920, "height": 1080,
                  "foreground_window": {"class": "#32770", "title": "Dialog"}}
        start = SimpleNamespace(name=START_WORDS[0], x=1320, y=760, width=80, height=35,
                                confidence=.88)
        agent = Mock()
        agent.call.return_value = window
        agent.frame.return_value = frame
        review_launcher(agent, 4, window, 1360, 777,
                              lambda _frame: [start], Mock())
        self.assertNotIn("front", [item.args[0] for item in agent.call.call_args_list])

    def test_home_is_a_ready_state_but_requires_explicit_exit(self):
        self.assertTrue(home_text(["家园中枢"]))
        self.assertEqual(decision(boxes("家园中枢"), False), ("家园", None))
        self.assertIsNone(home_confirm_box(boxes("确认")))
        self.assertIsNone(home_confirm_box(boxes("退出家园", "确认", "确定")))
        self.assertEqual(home_confirm_box(boxes("是否退出家园", "确认")).name, "确认")
        self.assertEqual(home_confirm_box(boxes("离开家园", "是否要离开家园？", "确认", "取消")).name, "确认")
        # 家园画面上一直写着「离开家园」，别的框不能因为凑得出这几个字就被点掉
        self.assertIsNone(home_confirm_box(boxes("离开家园", "是否退出游戏？", "确认", "取消")))
        self.assertIsNone(home_confirm_box(boxes("是否退出游戏", "离开家园", "确认", "取消")))

    def test_title_check_update_with_confirmation_still_blocks(self):
        with self.assertRaises(UpdateRequired):
            block_sensitive(["AppVer", "ResVer", "开始旅程", "检查更新", "确定"])

    def test_title_explicit_resource_requirement_still_blocks(self):
        for word in ("本地资源需要更新", "立即更新", "下载资源", "版本过低", "需要修复"):
            with self.subTest(word=word), self.assertRaises(UpdateRequired):
                block_sensitive(["AppVer", "ResVer", "开始旅程", word])

    def test_title_explicit_resource_dialog_still_blocks(self):
        title = boxes("AppVer:1.0.0.30", "ResVer:2868078", "开始旅程", "本地资源需要更新", "确定")
        with self.assertRaisesRegex(UpdateRequired, "资源更新"):
            block_sensitive([box.name for box in title])

    def test_log_says_which_words_looked_like_an_update_but_not_the_screen_text(self):
        for names, launcher, said in ((["本地资源需要更新", "确定", "某某的家园"], False, ("本地资源需要", "确定", "界面=游戏")),
                                      (["加载中", "下载中", "某某的家园"], True, ("下载中", "界面=启动器"))):
            with self.subTest(names=names), self.assertLogs("ok.kibo.game_launcher", "INFO") as logs, self.assertRaises(UpdateRequired):
                block_sensitive(names, launcher=launcher)
            text = "".join(logs.output)
            for word in said:
                self.assertIn(word, text)
            self.assertNotIn("某某", text)

    def test_check_update_without_title_context_still_blocks(self):
        with self.assertRaises(UpdateRequired):
            block_sensitive(["开始旅程", "检查更新"])

    def test_esc_main_menu_is_closed_not_paid(self):
        # 2026-12-10 实测：Esc 主菜单右侧有「商城」入口，被当成氪金画面停了整轮
        menu = boxes("帮助", "心得", "家园中枢", "背包", "星临图志", "成就", "商城", "委托")
        state, box = decision(menu, False)
        self.assertEqual((state, box.name), ("点击", "关闭主菜单"))
        self.assertEqual(decision(menu + boxes("购买"), False), ("遇到氪金画面", None))
        self.assertEqual(decision(boxes("背包", "商城"), False), ("遇到氪金画面", None))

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
    session = 2

    def __init__(self, launcher_open=False):
        self.window, self.launcher, self.game, self.calls, self.pressed = None, launcher_open, False, [], []

    def call(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if cmd == "configure":
            self.window = kw["window"]["exe"][0]
        elif cmd == "window_info":
            return dict(exists=self.game if self.window.startswith("Azur") else self.launcher, session=self.session, hwnd=9, width=200, height=100)
        elif cmd == "launch":
            self.launcher = True
        return {"ok": True}

    try_call = call

    def press(self, x, y, *, window):
        self.pressed.append({"x": x, "y": y})
        self.game = True

    def frame(self):
        return SimpleNamespace(shape=(100, 200, 3))


class LauncherTests(unittest.TestCase):
    def test_launch_stops_on_missing_ack_and_restores_game_target(self):
        """不知道启动器开没开成，就不再开一次。"""
        for reply in (None, False, {}, {"ok": False}, {"ok": 1}):
            class Unclear(FakeAgent):
                def call(self, cmd, **kw):
                    value = super().call(cmd, **kw)
                    return reply if cmd == "launch" else value

            with self.subTest(reply=reply):
                agent = Unclear()
                with self.assertRaisesRegex(LaunchPaused, "启动器状态"):
                    self.run_launcher(agent, ["启动游戏"])
                self.assertEqual(sum(cmd == "launch" for cmd, _ in agent.calls), 1)
                self.assertEqual(agent.pressed, [])
                self.assertTrue(agent.window.startswith("Azur"))

    def run_launcher(self, agent, texts, **kw):
        from src.kibo.game_launcher import start_via_launcher
        with AS_CHINESE, patch("src.kibo.game_launcher.launcher_path", return_value=Path("X:/1.0/launcher.exe")), \
                patch("src.kibo.game_launcher.save_shot"):
            press = kw.pop("press", agent.press)
            return start_via_launcher(agent, Path("X:/g/AzurPromilia.exe"), lambda f: boxes(*texts), Mock(),
                                      press, session=agent.session, sleep=lambda _: None, **kw)

    def test_opens_launcher_and_clicks_recognised_start(self):
        agent = FakeAgent()
        self.assertTrue(self.run_launcher(agent, ["公告", "启动游戏"]))
        launched = [kw["path"] for c, kw in agent.calls if c == "launch"]
        self.assertEqual([Path(p).name for p in launched], ["launcher.exe"])
        self.assertEqual(agent.pressed, [{"x": 50, "y": 40}])
        self.assertEqual(agent.calls[-1], ("configure", {"window": __import__("src.kibo.game_launcher", fromlist=["x"]).GAME_WINDOW}))

    def test_stale_click_is_retried_after_looking_again(self):
        # 审查 2026-12-21：助手关遮挡窗口超过 2 秒，点击请求过期没点。重新看一遍画面再点，不停下
        from src.kibo.game_launcher import LauncherClickStale
        agent = FakeAgent()
        tries = []

        def press(x, y, *, window):
            tries.append((x, y))
            if len(tries) == 1:
                raise LauncherClickStale()
            agent.press(x, y, window=window)
        self.assertTrue(self.run_launcher(agent, ["公告", "启动游戏"], press=press))
        self.assertEqual(len(tries), 2)
        self.assertEqual(agent.pressed, [{"x": 50, "y": 40}])

    def test_stale_click_does_not_retry_forever(self):
        from src.kibo.game_launcher import LaunchPaused, LauncherClickStale
        agent = FakeAgent()

        def press(x, y, *, window):
            raise LauncherClickStale()
        with self.assertRaises(LaunchPaused):
            self.run_launcher(agent, ["公告", "启动游戏"], press=press)
        self.assertEqual(agent.pressed, [])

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

    def test_route_opt_out_stops_before_title_entry(self):
        manager = Mock()
        agent = manager.child_session_client.return_value
        agent.call.return_value = dict(exists=True, session=29, foreground=True,
                                       hwnd=5, width=1920, height=1080)
        agent.frame.return_value = SimpleNamespace(shape=(1080, 1920, 3))
        target = boxes("开始旅程")[0]
        click = Mock()
        with self.assertRaises(LaunchPaused):
            prepare(manager, 29, Mock(), lambda _: ("点击", target), click,
                    allow_entry=False, sleep=lambda _: None)
        click.assert_not_called()

    def test_switched_off_does_not_even_open_the_launcher(self):
        """主人 2026-12-25：「自动启动游戏」关掉，软件就不替他开。以前还会打开启动器，只是不点按钮。"""
        from src.kibo import game_launcher
        manager = Mock()
        agent = manager.child_session_client.return_value
        agent.call.return_value = dict(exists=False, session=29, foreground=False, hwnd=0)
        with patch.object(game_launcher, "start_via_launcher") as start, self.assertRaises(game_launcher.LaunchPaused) as got:
            prepare(manager, 29, Mock(), Mock(), Mock(), read_text=Mock(return_value=()), press_launcher=Mock(), allow_entry=False, sleep=lambda _: None)
        start.assert_not_called()
        self.assertEqual(game_launcher.BY_HIM, str(got.exception))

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

    def test_game_behind_launcher_is_brought_to_front_before_click(self):
        # 2026-12-10 实测：启动器拉起游戏后游戏不在子会话前台，标题画面一直不点
        manager = Mock()
        agent = manager.child_session_client.return_value
        infos = iter([dict(exists=True, session=29, foreground=False, hwnd=5)]
                     + [dict(exists=True, session=29, foreground=True, hwnd=5)] * 3)
        agent.call.side_effect = lambda cmd, **_: next(infos)
        agent.frame.return_value = SimpleNamespace(shape=(1080, 1920, 3))
        title = boxes("AppVer:1.0.0.30", "游戏著作权人：上海积咪网络科技有限公司")
        sequence = iter([(title, False), (title, False), ([], True)])
        click, notes = Mock(), []
        prepare(manager, 29, Mock(), lambda frame: decision(*next(sequence)), click,
                sleep=lambda _: None, notify=notes.append)
        agent.try_call.assert_any_call("front")
        click.assert_called_once()
        self.assertIn("在标题画面点「开始旅程」", " ".join(notes))

    def loading(self, frames, *, opened=True):
        """游戏从没开到加载：每看一眼过 6 秒。返回 [(过了几秒, 说的话)] 和点击。"""
        from src.kibo import game_launcher as g
        now, notes, click = [0.], [], Mock()
        manager = Mock()
        agent = manager.child_session_client.return_value
        there = dict(exists=True, session=29, foreground=True, hwnd=5)
        infos = iter([dict(exists=False, session=29)] if opened else [])
        agent.call.side_effect = lambda cmd, **_: next(infos, there)
        agent.frame.return_value = np.zeros((108, 192, 3), np.uint8)
        frames = iter(frames)

        def look(frame):
            now[0] += 6
            return next(frames, ("就绪", None))
        with patch.object(g.time, "monotonic", lambda: now[0]), patch.object(g, "save_shot"), patch.object(g, "game_path"), \
                patch("src.kibo.game_version.note"), patch.object(g, "start_via_launcher"):
            prepare(manager, 29, Mock(), look, click, read_text=Mock(), sleep=lambda _: None, notify=lambda text: notes.append((now[0], text)))
        return notes, click

    def test_nobody_is_told_to_close_menus_while_the_game_is_loading(self):
        """2026-12-22 实机：游戏窗口刚出来，就叫人「关掉菜单、地图、对话」。那时在加载，本来就什么都没有。"""
        notes, _ = self.loading([("未知", None)] * 16)
        asked = [at for at, text in notes if "请到后台桌面看一眼" in text]
        self.assertTrue(asked)
        self.assertGreaterEqual(min(asked), 60)
        self.assertIn("正在加载", notes[0][1])

    def test_slow_loading_after_a_title_read_with_dots(self):
        """标题按钮有时读成「·开始旅程·」。点过它的，一样多等两分钟。"""
        dotted = ("点击", boxes("·开始旅程·")[0])
        notes, click = self.loading([dotted, dotted] + [("未知", None)] * 35, opened=False)       # 三分半钟才进去
        click.assert_called_once()
        self.assertIn("继续观察", " ".join(text for _, text in notes))

    def test_loading_game_behind_launcher_keeps_waiting_without_input(self):
        # 2026-12-21 实测：游戏窗口出现后 15 秒停在「等待期间窗口不在前台」。
        # 加载期间前台还是启动器；等待不做任何点击，不该因此暂停。
        from src.kibo.game_launcher import LaunchPaused
        manager = Mock()
        agent = manager.child_session_client.return_value
        back = dict(exists=True, session=29, foreground=False, hwnd=5)
        front = dict(exists=True, session=29, foreground=True, hwnd=5)
        infos = iter([back, front, back, front, front, front])
        agent.call.side_effect = lambda cmd, **_: next(infos)
        agent.frame.return_value = SimpleNamespace(shape=(1080, 1920, 3))
        title = boxes("AppVer:1.0.0.30", "游戏著作权人：上海积咪网络科技有限公司")
        sequence = iter([("等待", None), ("等待", None), ("等待", None),
                         decision(title, False), decision([], True)])
        click = Mock()
        prepare(manager, 29, Mock(), lambda frame: next(sequence), click, sleep=lambda _: None)
        click.assert_called_once()
        agent.try_call.assert_not_called()

        # 等待期间换了一个窗口，照旧停下。
        agent.try_call.reset_mock()
        infos = iter([back, dict(back, hwnd=6)])
        with self.assertRaises(LaunchPaused):
            prepare(manager, 29, Mock(), lambda frame: ("等待", None), Mock(), sleep=lambda _: None)

    def test_dialog_class_window_over_the_title_is_not_a_reason_to_stop(self):
        # 2026-12-21 实测：标题页出现时子会话前台是一个对话框类窗口（#32770），原来直接暂停。
        # 主人：启动器以外的窗口无视。把游戏切到前台，确认在前台后才点一次。
        manager = Mock()
        agent = manager.child_session_client.return_value
        dialog = dict(exists=True, session=29, foreground=False, hwnd=5, foreground_window={"class": "#32770"})
        front = dict(exists=True, session=29, foreground=True, hwnd=5)
        agent.frame.return_value = SimpleNamespace(shape=(1080, 1920, 3))
        title = boxes("AppVer:1.0.0.30", "游戏著作权人：上海积咪网络科技有限公司")
        infos = iter([dialog] * 2 + [front] * 3)
        agent.call.side_effect = lambda cmd, **_: next(infos)
        sequence = iter([(title, False)] * 3 + [([], True)])
        click = Mock()
        prepare(manager, 29, Mock(), lambda frame: decision(*next(sequence)), click, sleep=lambda _: None)
        agent.try_call.assert_any_call("front")
        click.assert_called_once()

    def run_title(self, states, notify=None):
        manager, agent = Mock(), Mock()
        agent.call.side_effect = lambda cmd, **_: dict(exists=True, session=29, foreground=True, hwnd=5)
        agent.frame.return_value = SimpleNamespace(shape=(1080, 1920, 3))
        sequence, click = iter(states), Mock()
        with patch("src.kibo.game_launcher.save_shot"):
            prepare(manager, 29, Mock(), lambda frame: next(sequence), click, sleep=lambda _: None,
                    bound_agent=agent, notify=notify)
        return click

    def test_waits_for_the_user_to_log_in_and_then_goes_on(self):
        """2026-12-22 主人换了一个游戏号：登录页停了不到一分钟软件就放手了，他登好以后没人接着进大世界。"""
        login = ("需要手动登录", None)
        title = decision(boxes("AppVer:1.0.0.30", "游戏著作权人：上海积咪网络科技有限公司"), False)
        world, told = decision([], True), []
        self.run_title([login] * 60 + [("等待", None), title, title, world], told.append).assert_called_once()
        said = [text for text in told if "登录" in text]
        self.assertEqual(1, len(said))                                         # 说一次就够
        self.assertIn("后台桌面", said[0])

    def test_gives_up_on_the_login_page_after_ten_minutes(self):
        from src.kibo import game_launcher
        from src.kibo.game_launcher import LaunchPaused
        clock = [0.]
        manager, agent = Mock(), Mock()
        agent.call.side_effect = lambda cmd, **_: dict(exists=True, session=29, foreground=True, hwnd=5)
        agent.frame.return_value = SimpleNamespace(shape=(1080, 1920, 3))
        with patch.object(game_launcher.time, "monotonic", lambda: clock[0]), self.assertRaisesRegex(LaunchPaused, "需要手动登录"):
            prepare(manager, 29, Mock(), lambda frame: ("需要手动登录", None), Mock(), bound_agent=agent,
                    sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        self.assertAlmostEqual(600, clock[0], delta=20)

    def test_gives_up_on_an_unclear_title_page_after_twenty_seconds(self):
        from src.kibo import game_launcher
        from src.kibo.game_launcher import LaunchPaused
        clock = [0.]
        manager, agent, click = Mock(), Mock(), Mock()
        agent.call.side_effect = lambda cmd, **_: dict(exists=True, session=29, foreground=True, hwnd=5)
        agent.frame.return_value = SimpleNamespace(shape=(1080, 1920, 3))
        with patch.object(game_launcher.time, "monotonic", lambda: clock[0]), patch.object(game_launcher, "save_shot"), \
                self.assertRaisesRegex(LaunchPaused, "需要人工确认标题画面"):
            prepare(manager, 29, Mock(), lambda frame: ("需要人工确认标题画面", None), click, bound_agent=agent,
                    sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        self.assertAlmostEqual(20, clock[0], delta=3)
        click.assert_not_called()

    def test_title_still_fading_in_is_retried_instead_of_stopping(self):
        # 2026-12-21 实测：标题页淡入时文字一帧一个样。第一帧认出「开始旅程」，复核帧没认全，
        # 原来直接停在「标题入口未确认」。复核不一致只是这一轮不点，下一轮重新来。
        from src.kibo.game_launcher import LaunchPaused
        title = decision(boxes("AppVer:1.0.0.30", "游戏著作权人：上海积咪网络科技有限公司"), False)
        world = decision([], True)
        unclear = ("需要人工确认标题画面", None)
        for review in (("未知", None), ("等待", None), unclear):
            click = self.run_title([title, review, title, title, world])
            click.assert_called_once()
        # 加载提示里的「提示」「失败」、一闪而过的登录字样同理：两轮以内只等，不点。
        for passing in (("需要人工确认弹窗", None), ("需要手动登录", None), ("需要手动处理游戏更新", None)):
            self.run_title([passing, passing, title, title, world]).assert_called_once()
            if passing[0] == "需要手动登录":                                       # 登录页等用户登好，别的停下
                continue
            with self.assertRaisesRegex(LaunchPaused, passing[0]):
                self.run_title([passing, passing, passing, title, title, world])
        paid = ("遇到氪金画面", None)                                         # 画面切换的那一两眼会认错：头一眼起就不点，连着三眼都是才停
        with self.assertRaisesRegex(LaunchPaused, "氪金"):
            self.run_title([paid, paid, paid, title, title, world])
        self.run_title([paid, paid, title, title, world]).assert_called_once()
        # 标题页上有字说不准：背景在动，过一会儿多半就好（2026-12-26 连着三眼没认准就停了）。连着二十秒都这样才停下。
        self.run_title([unclear] * 6 + [title, title, world]).assert_called_once()
        popup = ("需要人工确认弹窗", None)                                     # 中间有一眼认成弹窗的，不算；连着三眼都是才停
        self.run_title([unclear, unclear, popup, unclear, popup, popup, title, title, world]).assert_called_once()
        with self.assertRaisesRegex(LaunchPaused, "弹窗"):
            self.run_title([unclear, unclear, popup, popup, popup, title, title, world])
        # 复核帧出现登录、弹窗、付费的都不点，回去连着看三眼都是才停（登录是等）；只有那一眼的，当是画面切换。
        for review in (("需要手动登录", None), ("需要人工确认弹窗", None)):
            self.run_title([title, review, title, title, world]).assert_called_once()
        with self.assertRaisesRegex(LaunchPaused, "弹窗"):
            self.run_title([title, *[("需要人工确认弹窗", None)] * 4, title, title, world])
        with self.assertRaisesRegex(LaunchPaused, "氪金"):
            self.run_title([title, paid, paid, paid, paid, title, title, world])
        self.run_title([title, paid, title, title, world]).assert_called_once()

    def test_title_button_that_moved_is_recognised_again_instead_of_stopping(self):
        # 2026-12-21 实测：游戏窗口刚切到前台，复核帧里「开始旅程」差了几个像素，
        # 原来直接停在「标题按钮位置已变化」。旧位置不点，下一轮按新位置重新认、重新复核再点。
        state, box = decision(boxes("AppVer:1.0.0.30", "游戏著作权人：上海积咪网络科技有限公司"), False)
        moved = (state, SimpleNamespace(name=box.name, x=box.x + 40, y=box.y, width=box.width,
                                        height=box.height, base=getattr(box, "base", (1920, 1080))))
        click = self.run_title([(state, box), moved, moved, moved, decision([], True)])
        click.assert_called_once()
        bw = moved[1].base[0]
        self.assertAlmostEqual(click.call_args.args[0], (moved[1].x + moved[1].width / 2) / bw)

    def test_unresolved_title_review_waits_between_rounds(self):
        # 审查 2026-12-21：复核不一致时直接进下一轮，不等也不计数，两个 OCR 连着空转到超时
        state, box = decision(boxes("AppVer:1.0.0.30", "游戏著作权人：上海积咪网络科技有限公司"), False)
        manager, agent = Mock(), Mock()
        agent.call.side_effect = lambda cmd, **_: dict(exists=True, session=29, foreground=True, hwnd=5)
        agent.frame.return_value = SimpleNamespace(shape=(1080, 1920, 3))
        sequence = iter([(state, box), ("未知", None), (state, box), ("未知", None), (state, box), (state, box),
                         decision([], True)])
        naps = []
        with patch("src.kibo.game_launcher.save_shot"):
            prepare(manager, 29, Mock(), lambda frame: next(sequence), Mock(), sleep=naps.append, bound_agent=agent)
        self.assertGreaterEqual(naps.count(1.5), 2)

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


class DailyLayersTests(unittest.TestCase):
    def setup_session(self):
        self.manager = Mock()
        self.agent = self.manager.child_session_client.return_value
        self.agent.call.return_value = dict(exists=True, session=29, foreground=True, hwnd=5)
        self.agent.frame.return_value = SimpleNamespace(shape=(1080, 1920, 3))
        self.click = Mock()

    def run_sequence(self, sequence):
        self.setup_session()
        states = iter(sequence)
        with patch("src.kibo.game_launcher.save_shot"):
            prepare(self.manager, 29, Mock(),
                    lambda _: decision(*next(states), close_monthly=True, lang="zh-CN"),
                    self.click, sleep=lambda _: None)

    def test_two_layers_visible_over_hud_are_separate_actions(self):
        card = (boxes("月卡", "今日奖励"), True)
        items = (boxes("获得", "点击下方空白处关闭"), True)
        self.run_sequence([card, card, items, items, ([], True), ([], True)])
        self.assertEqual(self.click.call_count, 2)
        self.assertLess(self.click.call_args_list[0].args[1], .5)
        self.assertGreater(self.click.call_args_list[1].args[1], .5)

    def test_one_layer_must_not_force_a_second_click(self):
        self.run_sequence([(boxes("月卡", "今日奖励"), False), ([], True), ([], True)])
        self.click.assert_called_once()

    def test_second_layer_does_not_use_previous_target(self):
        from src.kibo.game_launcher import LaunchPaused
        for text in ("续费", "购买", "充值", "30元", "前往", "输入账号"):
            with self.subTest(text=text), self.assertRaises(LaunchPaused):
                # 登录字样要连续三轮都在才停下（过场横幅一闪而过不算），付费字样当帧就停。
                self.run_sequence([(boxes("月卡", "今日奖励"), False)]
                                  + [(boxes("获得", "点击下方空白处关闭", text), True)] * 3)
            self.click.assert_called_once()

    def test_second_screen_with_unrelated_navigation_is_not_clicked(self):
        from src.kibo.game_launcher import LaunchPaused
        with self.assertRaises(LaunchPaused):
            self.run_sequence([(boxes("月卡", "今日奖励"), False),
                               (boxes("开始旅程"), False)])
        self.click.assert_called_once()

    def test_generic_overlay_is_not_enough_or_disable_is_respected(self):
        self.assertNotEqual(decision(boxes("月卡"), False, close_monthly=True)[0], "点击")
        for names in (("月卡", "今日奖励"), ("获得", "点击下方空白处关闭")):
            self.assertNotIn(decision(boxes(*names), True)[0], ("就绪", "点击"))
            self.assertNotIn(decision(boxes(*names), True, close_monthly=True, lang="ja")[0],
                             ("就绪", "点击"))


    def test_only_reward_then_world(self):
        self.run_sequence([(boxes("获得", "点击下方空白处关闭"), True), ([], True), ([], True)])
        self.click.assert_called_once()

    def test_reverse_order_stops(self):
        from src.kibo.game_launcher import LaunchPaused
        with self.assertRaises(LaunchPaused):
            self.run_sequence([(boxes("获得", "点击下方空白处关闭"), True),
                               (boxes("月卡", "每日奖励"), True)])
        self.click.assert_called_once()

    def test_window_changed_between_layers_stops(self):
        from src.kibo.game_launcher import LaunchPaused
        first = dict(exists=True, session=29, foreground=True, hwnd=5)
        for changed in (dict(hwnd=6), dict(session=1), dict(foreground=False), dict(exists=False)):
            self.setup_session()
            self.agent.call.side_effect = [first, first, dict(first, **changed)]
            with self.subTest(changed=changed), self.assertRaises(LaunchPaused):
                prepare(self.manager, 29, Mock(),
                        lambda _: decision(boxes("月卡", "每日奖励"), False, close_monthly=True),
                        self.click, sleep=lambda _: None)
            self.click.assert_called_once()

    def test_between_layers_transient_hud_does_not_end_preparation(self):
        self.run_sequence([(boxes("月卡", "今日奖励"), False), ([], True),
                           (boxes("获得", "点击下方空白处关闭"), True), ([], True), ([], True)])
        self.assertEqual(self.click.call_count, 2)

    def test_home_sends_h_once_then_clicks_contextual_confirmation(self):
        manager = Mock()
        agent = manager.child_session_client.return_value
        info = dict(exists=True, session=29, foreground=True, hwnd=5, width=1920, height=1080)
        agent.call.return_value = info
        home = SimpleNamespace(shape=(1080, 1920, 3), marker="home")
        confirm = SimpleNamespace(shape=(1080, 1920, 3), marker="confirm")
        world = SimpleNamespace(shape=(1080, 1920, 3), marker="world")
        agent.frame.side_effect = [home, confirm, world]
        inspect = Mock(side_effect=[("家园", None), ("就绪", None)])
        press_home = Mock()
        click = Mock()

        def confirm_box(frame):
            return boxes("确认")[0] if getattr(frame, "marker", "") == "confirm" else None

        prepare(manager, 29, Mock(), inspect, click, press_home=press_home,
                home_confirm=confirm_box, sleep=lambda _: None)
        press_home.assert_called_once_with()
        click.assert_called_once()
        self.assertEqual(inspect.call_count, 2)

    def test_home_without_input_callback_pauses(self):
        manager = Mock()
        agent = manager.child_session_client.return_value
        agent.call.return_value = dict(exists=True, session=29, foreground=True, hwnd=5)
        agent.frame.return_value = SimpleNamespace(shape=(1080, 1920, 3))
        with self.assertRaisesRegex(LaunchPaused, "家园"):
            prepare(manager, 29, Mock(), lambda _: ("家园", None), Mock(), sleep=lambda _: None)

    def test_home_wait_does_not_press_h_twice(self):
        manager = Mock()
        agent = manager.child_session_client.return_value
        agent.call.return_value = dict(exists=True, session=29, foreground=True, hwnd=5)
        home = SimpleNamespace(shape=(1080, 1920, 3), marker="home")
        agent.frame.side_effect = [home, home]
        inspect = Mock(side_effect=[("家园", None), ("家园", None)])
        press_home = Mock()
        sleeps = []
        def stop_after_second_home_wait(_):
            sleeps.append(True)
            if len(sleeps) >= 2:
                raise LaunchPaused("测试停止")
        with self.assertRaisesRegex(LaunchPaused, "测试停止"):
            prepare(manager, 29, Mock(), inspect, Mock(), press_home=press_home,
                    home_confirm=lambda _: None, sleep=stop_after_second_home_wait)
        press_home.assert_called_once_with()

    def test_home_and_its_question_are_only_pressed_in_front(self):
        """游戏被别的窗口挡在后面时先放到前台，看到它在前台了才按 H、才点「确认」。"""
        manager = Mock()
        agent = manager.child_session_client.return_value
        front = [False]
        agent.call.side_effect = lambda cmd: dict(exists=True, session=29, foreground=front[0], hwnd=5)
        agent.try_call.side_effect = lambda cmd: front.__setitem__(0, cmd == "front")
        page = ["home"]
        agent.frame.side_effect = lambda: SimpleNamespace(shape=(1080, 1920, 3), marker=page[0])

        def press_home():
            self.assertTrue(front[0])
            page[0], front[0] = "confirm", False                # 按完又被挡住一次

        def click(x, y):
            self.assertTrue(front[0])
            page[0] = "world"
        press_home, click = Mock(side_effect=press_home), Mock(side_effect=click)
        prepare(manager, 29, Mock(), lambda frame: {"home": ("家园", None), "world": ("就绪", None)}[frame.marker], click, press_home=press_home,
                home_confirm=lambda frame: boxes("确认")[0] if frame.marker == "confirm" else None, sleep=lambda _: None)
        press_home.assert_called_once_with()
        click.assert_called_once()
        self.assertEqual(2, agent.try_call.call_count)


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
            self.assertIsNone(launcher_for(str(game)))  # 认不出是哪个服
            with patch("src.kibo.servers.installs", return_value={"zh-CN": [game.parent]}):
                self.assertEqual(Path(launcher_for(str(game))), launcher)


class InstalledGameTests(unittest.TestCase):
    """新装的 ok 没有设备路径：从卸载信息找官方启动器版游戏（2026-12-10 实测）。"""

    def layout(self, tmp):
        from pathlib import Path
        root = Path(tmp)
        official = root / "AzurPromilia"
        (official / "1.0.2.2").mkdir(parents=True)
        (official / "1.0.2.2" / "launcher.exe").write_text("")
        (official / "AzurPromilia_Game").mkdir()
        (official / "AzurPromilia_Game" / "AzurPromilia.exe").write_text("")
        wegame = root / "rail_apps" / "蓝色星原：旅谣(2002738)"
        wegame.mkdir(parents=True)
        (wegame / "AzurPromilia.exe").write_text("")
        rows_official = ("蓝色星原：旅谣", str(official), str(official / "1.0.2.2" / "launcher.exe"),
                         f'"{official / "1.0.2.2" / "uninstall.exe"}" source=3')
        rows_wegame = ("蓝色星原：旅谣", "", "", str(wegame / "蓝色星原：旅谣卸载.exe"))
        return official, wegame, rows_official, rows_wegame

    def test_official_first_and_wegame_only_asks_player(self):
        import tempfile
        from types import SimpleNamespace
        from src.kibo import game_launcher as g
        with tempfile.TemporaryDirectory() as tmp:
            official, wegame, ro, rw = self.layout(tmp)
            self.enterContext(patch("src.kibo.servers.installs", return_value={"zh-CN": [official / "AzurPromilia_Game", wegame]}))
            found = g.games(lambda: [rw, ("别的软件", "", "", ""), ro])
            self.assertEqual((official / "AzurPromilia_Game" / "AzurPromilia.exe", official / "1.0.2.2" / "launcher.exe"), (found[0].exe, found[0].launcher))
            self.assertIsNone(found[1].launcher)
            manager = SimpleNamespace(device_dict={}, config={"pc_full_path": ""})
            for rows, want in ((found, None), (found[1:], "WeGame"), ([], "没找到游戏")):
                with patch.object(g, "games", return_value=rows):
                    if want is None:
                        self.assertEqual(g.game_path(manager), found[0].exe)
                    else:
                        with self.assertRaisesRegex(g.LaunchPaused, want):
                            g.game_path(manager)


class LookOnceTests(unittest.TestCase):
    """自己开游戏的人不走 prepare()：软件开着时替他看着，游戏一关就看一眼它是哪一版。进程名单和游戏文件夹都是编的。"""

    def setUp(self):
        import psutil
        import tempfile
        from src.kibo import game_version
        from src.kibo.game_locale import GAME_EXES
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.running = []
        self.enterContext(patch.object(game_version, "STORE", self.root / "game_version.json"))
        self.enterContext(patch.object(psutil, "process_iter", lambda attrs=None: [SimpleNamespace(info={"name": name}) for name in ("explorer.exe", None, *self.running)]))
        self.seen, self.exe = game_version.last_seen, self.install(GAME_EXES[0])
        self.manager = SimpleNamespace(device_dict={}, config={"pc_full_path": str(self.exe)})

    def install(self, name, version=35700000):
        exe = self.root / Path(name).stem / name
        files = exe.parent / f"{exe.stem}_Data/.res/raw_streaming_package/ManifestFiles"
        files.mkdir(parents=True)
        exe.write_bytes(b"")
        (files / f"00_raw_streaming_package_{version}.bytes").write_bytes(b"")
        return exe

    def test_only_when_the_game_is_closed(self):
        from src.kibo import game_launcher as g
        for name in ("AzurPromilia.exe", "AzurPromiliaJP.exe"):
            self.running = [name]
            self.assertEqual((None, None), (g.look_once(self.manager), self.seen()), "游戏开着，不看它的文件夹")
        self.running = ["AzurPromilia_Setup.exe"]
        self.assertEqual((35700000, 35700000), (g.look_once(self.manager), self.seen()))

    def test_not_found_is_like_never_seen(self):
        from src.kibo import game_launcher as g
        with patch.object(g, "game_path", side_effect=LaunchPaused("没找到游戏")):
            self.assertEqual((None, None), (g.look_once(self.manager), self.seen()))

    def test_other_servers_are_not_noted(self):
        """文件名的写法和那个服对不上的不记，也不替他开。"""
        from src.kibo import game_launcher as g
        for name in ("AzurPromiliaJP.exe", "AzurPromiliaTW.exe"):
            exe = self.install(name)
            self.manager.config["pc_full_path"] = str(exe)
            agent = Mock()
            agent.call.side_effect = [dict(exists=False, session=29), dict(exists=True, session=29)]
            with self.subTest(name), patch.object(g, "start_via_launcher") as start:
                self.assertIsNone(g.look_once(self.manager))
                with self.assertRaisesRegex(LaunchPaused, "不会替你开"):
                    prepare(self.manager, 29, Mock(), lambda frame: ("就绪", None), Mock(), read_text=lambda f: (), sleep=lambda _: None, bound_agent=agent)
                start.assert_not_called()
                self.assertIsNone(self.seen())

    def test_looks_when_the_software_opens_and_each_time_the_game_closes(self):
        from src.kibo import game_launcher as g
        game = ["AzurPromilia.exe"]
        for days, times in (([[], [], game, game, [], []], 2), ([game, game, [], [], game], 1), ([game, game], 0)):
            looked, rest = [], iter(days[1:])
            self.running = days[0]

            def wait(_seconds):
                self.running = next(rest, None)
                if self.running is None:
                    leaving.is_set = lambda: True
                    self.running = []
            leaving = SimpleNamespace(is_set=lambda: False, wait=wait)
            with self.subTest(days), patch.object(g, "look_once", looked.append):
                g.watch_version(lambda: self.manager, leaving)
            self.assertEqual([self.manager] * times, looked)

    def test_each_look_is_passed_on(self):
        """没有任务在跑时，用哪个服的数字样板跟着开着的游戏走（AIControlTask.rest_digits）。"""
        from src.kibo import game_launcher as g
        told, left = [], [True, False]
        self.running = ["AzurPromilia.exe"]
        with patch.object(g, "look_once"):
            g.watch_version(lambda: None, SimpleNamespace(is_set=lambda: not left, wait=lambda _s: (left.pop(), setattr(self, "running", []))), told.append)
        self.assertEqual([True, False], told)

    def test_a_failed_look_does_not_end_the_watch(self):
        from src.kibo import game_launcher as g
        left = [True, False, False]
        leaving = SimpleNamespace(is_set=lambda: not left, wait=lambda _s: left.pop())
        with patch.object(g, "look_once", side_effect=[RuntimeError("设备还没好"), 1]) as look, self.assertLogs(g.logger, "ERROR"):
            g.watch_version(lambda: None, leaving)
        self.assertEqual(2, look.call_count, "没看成的，下一次接着看")

class AbroadTests(unittest.TestCase):
    """外服的游戏不替人开，启动器、标题页一下都不点。台服、韩服的程序名和国服一样，靠文件和注册表分。文件夹、注册表都是编的。"""

    def setUp(self):
        from src.kibo import game_launcher, game_version
        self.g, self.root, self.book = game_launcher, Path(self.enterContext(tempfile.TemporaryDirectory())), {}
        self.enterContext(patch("src.kibo.servers.installs", side_effect=lambda: self.book))
        self.chosen = self.enterContext(patch.object(game_version, "chosen", return_value=""))
        self.manager = SimpleNamespace(device_dict={}, config={"pc_full_path": ""})

    def file(self, *parts):
        path = self.root.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        return path

    def game(self, folder, front="", name="AzurPromilia.exe", launcher=""):
        """装好的一份：(游戏程序, 卸载信息里的一行)。front 是资源清单的名字开头，launcher 是启动器相对那一份的位置。"""
        exe = self.file(*folder.split("/"), name)
        if front:
            self.file(*folder.split("/"), f"{exe.stem}_Data/.res/raw_streaming_package/ManifestFiles/{front}_raw_streaming_package_36013498.bytes")
        boss = self.file(*launcher.split("/")) if launcher else None
        return exe, ("蓝色星原：旅谣", str(boss.parent.parent if boss else ""), str(boss or ""), str((boss or exe).parent / "uninstall.exe"))

    def home(self):
        return self.game("CN/AzurPromilia_Game", "00", launcher="CN/1.0.2.2/launcher.exe")

    def taiwan(self):
        exe, row = self.game("AzurPromilia_TC/AzurPromilia_TC_game", "0release", launcher="AzurPromilia_TC/1.0.2.2/launcher.exe")
        self.book["zh-TW"] = [exe.parent]
        return exe, ("藍色星原：旅謠", *row[1:])

    def korea(self):
        exe, row = self.game("Nexon/AzurPromilia", "0release")
        self.file("Nexon/AzurPromilia/AzurPromilia_Data/Plugins/x86_64/NexonAnalytics64.dll")
        self.file("Nexon/Other/launcher.exe")                        # 别的 Nexon 游戏的
        return exe, ("아주르 프로밀리아", str(exe.parent), str(exe), "C:/ProgramData/Nexon/NGM/NGM.exe -mode:uninstall")

    def find(self, *rows, recorded=""):
        self.manager.config["pc_full_path"] = str(recorded)
        with patch.object(self.g, "_read_uninstall", return_value=list(rows)):
            return self.g.game_path(self.manager)

    def stopped(self, *words, **how):
        rows = how.pop("rows", ())
        with self.assertRaises(LaunchPaused) as said:
            self.find(*rows, **how)
        for word in words:
            self.assertIn(word, str(said.exception))
        from src.kibo.plain_words import classify, plain
        self.assertEqual(("other" if "韩服" in str(said.exception) else "manual", str(said.exception)), (classify(said.exception), plain(said.exception)), "首页照原话说")

    def test_only_a_foreign_game_is_never_opened(self):
        for made, *words in ((self.taiwan, "繁中服", "不会替你开", "进到大世界"), (self.korea, "这是韩服，软件没有做韩服")):
            exe, row = made()
            with self.subTest(words[0]):
                self.stopped(*words, rows=[row])
                self.stopped(*words, recorded=exe)
            self.book.clear()

    def test_korean_is_not_told_to_open_it_himself(self):
        """韩服软件没有做：不教他自己开了再来。他在设置里选了什么都一样。两个外服都装着的，先说做了的那个。"""
        exe, row = self.korea()
        for chosen in ("", "zh-CN", "zh-TW"):
            self.assertEqual("这是韩服，软件没有做韩服。请改开国服、日服或者繁中服的游戏，再点开始。", self.g.refusal(Proof("ko", "", True), chosen))
            self.assertEqual("这是韩服，软件没有做韩服。请改开国服、日服或者繁中服的游戏，再点开始。", self.g.refusal(Proof("ko", "", False), chosen, "ja", opened=True))
        self.assertEqual("这是韩服，软件没有做韩服。请改开国服、日服或者繁中服的游戏，再点开始。", self.g.refusal(screen="ko"))
        taiwan, theirs = self.taiwan()
        self.stopped("繁中服", rows=[row, theirs])

    def test_both_installed_opens_the_chinese_one_whichever_comes_first(self):
        (home, ours), (taiwan, theirs) = self.home(), self.taiwan()
        self.assertEqual(home, self.find(ours, theirs))
        self.assertEqual(home, self.find(theirs, ours))
        self.stopped("繁中服", "想玩国服的", "是哪个服", rows=[ours, theirs], recorded=taiwan)       # 上回连的是台服，玩的就是它。国服也装着，说一声怎么换
        with self.assertRaises(LaunchPaused) as said:
            self.find(theirs, recorded=taiwan)
        self.assertNotIn("想玩国服", str(said.exception), "没装国服的不提")
        self.chosen.return_value = "zh-CN"                                  # 他说了要玩国服
        self.assertEqual(home, self.find(ours, theirs, recorded=taiwan))

    def test_chosen_in_settings_counts_before_the_game_is_open(self):
        home, ours = self.home()
        for lang, name in (("ja", "日服"), ("zh-TW", "繁中服")):
            self.chosen.return_value = lang
            with self.subTest(lang):
                self.stopped(name, "设置", rows=[ours], recorded=home)
                self.assertIsNone(self.auto(home))
                self.assertIn(name, self.start(home))

    def auto(self, exe):
        from src.config import launcher_for
        return launcher_for(str(exe))

    def start(self, exe):
        """直接叫开启动器那一步：一样都不许叫助手做。返回停下来的话。"""
        agent, press = Mock(), Mock()
        with self.assertRaises(LaunchPaused) as said:
            self.g.start_via_launcher(agent, exe, Mock(return_value=()), Mock(), press, session=2, sleep=Mock())
        agent.call.assert_not_called()
        press.assert_not_called()
        return str(said.exception)

    def test_asked_again_right_before_the_launcher(self):
        bare, _ = self.game("X/Game", launcher="X/1.0/launcher.exe")
        japan, _ = self.game("AZUPRO_JP", "0release", name="AzurPromiliaJP.exe", launcher="AZUPRO_JP/1.0/launcher.exe")
        for exe, word in ((self.taiwan()[0], "繁中服"), (self.korea()[0], "韩服"), (japan, "日服"), (bare, "没认出"), (Path("AzurPromilia.exe"), "没认出")):
            with self.subTest(word):
                self.assertIn(word, self.start(exe))
                self.assertIsNone(self.auto(exe))

    def test_the_chinese_one_is_opened_as_before(self):
        home, row = self.home()
        self.assertEqual("launcher.exe", Path(self.auto(home)).name)
        agent = FakeAgent()
        self.assertTrue(self.g.start_via_launcher(agent, self.find(row), lambda f: boxes("启动游戏"), Mock(), agent.press, session=2, sleep=Mock()))
        self.assertEqual(1, sum(cmd == "launch" for cmd, _ in agent.calls))
        wegame, row = self.game("rail_apps/蓝色星原", "00")
        self.file("rail_apps/蓝色星原/WeGameLauncher/launcher.exe")
        with self.assertRaisesRegex(LaunchPaused, "WeGame"):
            self.find(row)
        self.assertEqual(wegame, self.find(recorded=wegame), "连过的照旧记得在哪")

    def page(self, *texts):
        """照真的过一遍：先记下原来的字，再换成国服的字。"""
        from src.kibo.game_locale import LocaleOCR

        class Base:
            def fix_texts(self, found):
                return found

        class Task(LocaleOCR, Base):
            pass
        found = boxes(*texts)
        Task().fix_texts(found)
        return found

    def test_the_title_page_of_another_server_is_not_clicked(self):
        for texts in (("開始旅程",), ("·開始旅程·", "AppVer:1.0.2", "ResVer:36053139"), ("·開始旅程·", "AppVer:1.0.2", "適齡提示"),
                      ("開始旅程", "公告", "AppVer:1.0.2"), ("開始旅程", "AppVer:1.0.2", "然"), ("AppVer:1.0.2", "適齡提示"), ("旅を始める", "AppVer:1.0.2")):
            for lang in (None, "zh-CN"):                    # 「公告」四个服都这么写，光凭它会先当成国服
                with self.subTest(texts=texts, lang=lang):
                    state, box = decision(self.page(*texts), False, lang=lang)
                    self.assertNotEqual("点击", state)
                    self.assertIsNone(box)

    def test_every_game_is_listed_with_its_server(self):
        (home, ours), (taiwan, theirs), (korea, korean) = self.home(), self.taiwan(), self.korea()
        bare, unknown = self.game("X/Game")
        wegame, tencent = self.game("rail_apps/蓝色星原", "00")
        self.file("rail_apps/蓝色星原/WeGameLauncher/launcher.exe")               # 本机的 WeGame 版就是这么摆的
        found = self.g.games(lambda: [("别的软件", "", "", ""), unknown, korean, theirs, tencent, ours], self.book)
        self.assertEqual([(home, "zh-CN", "launcher.exe"), (wegame, "zh-CN", None)], [(one.exe, one.proof.lang, one.launcher and one.launcher.name) for one in found[:2]],
                         "国服在前，官方启动器装的最前；WeGame 自己那个启动器不算")
        self.assertEqual({(korea, "ko", None), (taiwan, "zh-TW", self.root / "AzurPromilia_TC/1.0.2.2/launcher.exe"), (bare, None, None)},
                         {(one.exe, one.proof.lang, one.launcher) for one in found[2:]})
        self.assertIsNone(found[-1].proof.lang)
        self.assertEqual([taiwan], [one.exe for one in self.g.games(lambda: [], self.book)], "卸载信息里没有的，看注册表里写的安装文件夹")

    def test_which_one_to_open(self):
        found = lambda lang, sure=True, launcher="L": self.g.Found(Path(f"X:/{lang}/AzurPromilia.exe"), Proof(lang, "", sure), launcher and Path(launcher))
        home, wegame, taiwan, korea, unknown = found("zh-CN"), found("zh-CN", False, None), found("zh-TW"), found("ko", launcher=None), found(None)
        for rows in ([home, wegame], [taiwan, home], [unknown, home]):
            self.assertIs(home, self.g.pick(rows))
            self.assertIs(home, self.g.pick(rows, "zh-CN"))
        for rows, chosen, words, game in (([], "", "没找到游戏", None), ([wegame], "", "WeGame", None), ([taiwan], "zh-CN", "繁中服", taiwan), ([korea], "", "软件没有做韩服", korea),
                                          ([unknown], "", "没认出", unknown), ([home, taiwan], "zh-TW", "繁中服", taiwan), ([home], "ja", "Yostar公式ランチャー", None)):
            with self.subTest(words, chosen=chosen), self.assertRaises(LaunchPaused) as said:
                self.g.pick(rows, chosen)
            self.assertIn(words, str(said.exception))
            self.assertEqual(game and game.exe, getattr(said.exception, "game", None))

    def test_the_version_of_a_foreign_game_is_noted_too(self):
        """不替他开，可是地形核对过没有要看版本号。"""
        from src.kibo import game_version
        self.enterContext(patch.object(game_version, "STORE", self.root / "game_version.json"))
        self.enterContext(patch.object(game_version, "SERVER", self.root / "game_server.json"))
        japan, row = self.game("AZUPRO_JP", "0release", name="AzurPromiliaJP.exe")
        self.manager.config["pc_full_path"] = str(japan)
        with patch.object(self.g, "game_open", return_value=False):
            self.assertEqual(36013498, self.g.look_once(self.manager))
        self.assertEqual((None, 36013498), (game_version.last_seen(), game_version.last_seen(lang="ja")))

    TAIWAN_PAGE = (("啟動遊戲", .85, .895), ("新聞", .26, .795), ("活動", .335, .795), ("公告", .405, .795), ("11月26日正式公測", .30, .85), ("11.26", .425, .85))

    def launcher_page(self, *rows):
        """启动器的一眼，位置照真的摆。"""
        found = self.page(*(name for name, _x, _y in rows))
        for one, (_name, x, y) in zip(found, rows):
            vars(one).update(x=x * 1280 - 60, y=y * 720 - 15, width=120, height=30, confidence=.97)
        return found

    def test_the_launcher_of_another_server_is_not_clicked(self):
        """国服装着，后台却开着台服的启动器：要点的就是它。"""
        frame = np.zeros((720, 1280, 3), np.uint8)
        pages = (self.TAIWAN_PAGE, (("啟動遊戲", .85, .895), ("版本號 1.0.2", .8, .96)), (("開始遊戲", .85, .895), ("點擊就玩", .1, .8)), (("啟動遊戲", .85, .895),),
                 (("啟動遊戲", .85, .895), ("公告", .405, .795)))                        # 「公告」哪个服都这么写，不算国服的
        for rows in pages:
            with self.subTest(rows=rows):
                self.assertEqual("手动", launcher_decision(launcher_labels(self.launcher_page(*rows), frame)))
                agent, home = FakeAgent(launcher_open=True), self.home()[0]
                agent.frame = lambda: frame
                with self.assertRaisesRegex(LaunchPaused, "画面上看着是繁中服"):
                    self.g.start_via_launcher(agent, home, lambda _: self.launcher_page(*rows), Mock(), agent.press, session=2, sleep=Mock())
                self.assertEqual([], agent.pressed)
        ours = [("启动游戏", .85, .895), ("版本號 1.0.2", .8, .96), ("云·蓝色星原", .1, .8)]         # 国服读岔了一块的，照点
        self.assertEqual("启动", launcher_decision(launcher_labels(self.launcher_page(*ours), frame)))

    def test_a_glance_that_looks_foreign_is_looked_at_again(self):
        """启动器刚打开没画完，只读到一块、还读岔了：先不点，接着看。连着三眼都像才停，中间截不到新图的不算看过。"""
        class Wide(FakeAgent):
            def call(self, cmd, **kw):
                return {**super().call(cmd, **kw), **(dict(width=1280, height=720) if cmd == "window_info" else {})}
        frame, odd, fine = np.zeros((720, 1280, 3), np.uint8), (("藍色星原", .1, .1), ("公告", .405, .795)), (("启动游戏", .85, .895),)
        for views, pressed in (([odd, fine], 1), ([odd, None, odd, fine], 1), ([odd, odd, fine, odd, odd, fine], 1), ([odd, None, odd, None, odd, fine], 0)):
            with self.subTest(views=views):
                left, agent = list(views), Wide(launcher_open=True)
                agent.frame = lambda: None if left[0] is None and left.pop(0) is None else frame
                read = lambda _: self.launcher_page(*(left.pop(0) if len(left) > 1 else left[0]))
                run = lambda: self.g.start_via_launcher(agent, self.home()[0], read, Mock(), agent.press, session=2, sleep=Mock())
                if pressed:
                    self.assertTrue(run())
                else:
                    self.assertRaisesRegex(LaunchPaused, "画面上看着是繁中服", run)
                self.assertEqual(pressed, len(agent.pressed))

    def test_the_launcher_is_its_own(self):
        from src.kibo.game_launcher import launcher_path
        exe, _ = self.game("Games/AzurPromilia_Game", "00")
        for other in ("Games/别的游戏/launcher.exe", "Games/AzurPromilia_TC/launcher.exe"):
            self.file(*other.split("/"))
        self.assertIsNone(launcher_path(exe))
        mine = self.file("Games", "1.0.2.2", "launcher.exe")
        self.assertEqual(mine, launcher_path(exe))

    def test_two_servers_side_by_side(self):
        """国服和繁中服装在同一个大文件夹里：挑产品名是国服的，不挑最新的。认不出来就不开。只有国服的照旧。"""
        import os
        from src.kibo import game_launcher
        exe, _ = self.game("AP/game", "00")
        ours, theirs = (self.file("AP", version, "launcher.exe") for version in ("1.0.2.2", "1.0.3.0"))
        os.utime(ours, (1000, 1000))
        self.assertEqual(theirs, game_launcher.launcher_path(exe), "旁边没有别的服，照旧挑最新的")
        self.game("AP/tw", "0release")
        for names, want in (({ours: "蓝色星原：旅谣", theirs: "藍色星原：旅謠"}, ours), ({}, None)):
            with patch.object(game_launcher, "product", lambda path: names.get(path, "")):
                self.assertEqual(want, game_launcher.launcher_path(exe))
        self.assertEqual("", game_launcher.product(ours), "不是真的程序")

    def test_the_open_game_comes_before_the_last_one(self):
        """现在开着国服的，上回留下的外服不算；没开着、认不出的才照上回。几秒里只翻一遍进程。"""
        from src.kibo import game_launcher, game_version
        from src.kibo.servers import Proof
        for proof, last, want in ((Proof("zh-CN", "", False), "zh-TW", "zh-CN"), (Proof("ja", "", True), "zh-CN", "ja"), (Proof("ko", "", True), None, "ko"), (None, "zh-TW", "zh-TW"), (None, None, None)):
            with self.subTest(proof=proof, last=last), patch.object(game_version, "server", return_value=last), patch.object(game_launcher, "_heard", (float("-inf"), None)), \
                    patch.object(game_launcher, "here", return_value=proof) as here:
                self.assertEqual([want] * 3, [game_launcher.playing() for _ in range(3)])
                here.assert_called_once_with()
        with patch.object(game_launcher, "_heard", (float("-inf"), None)), patch.object(game_launcher, "here", side_effect=RuntimeError), patch.object(game_version, "server", return_value="ja"):
            self.assertEqual("ja", game_launcher.playing())

    def test_one_misread_block_does_not_stop_the_chinese_title(self):
        for texts in (("开始旅程",), ("开始旅程", "AppVer:1.0.2", "適龄提示"), ("開始旅程", "AppVer:1.0.2", "适龄提示")):
            with self.subTest(texts):
                self.assertEqual("点击", decision(self.page(*texts), False)[0])


class WorldTextTests(unittest.TestCase):
    """跟随的奇波挡住技能栏时，用大世界界面文字判断就绪（2026-12-10 测试安装卡 3 分钟）。"""

    def test_world_hud_words(self):
        from src.kibo.game_launcher import world_text
        # 测试安装实测的识别结果（Esc 被读成 Eso）
        self.assertTrue(world_text(["Eso", "箱", "编队", "敬请期待", "骑乘", "T", "开启骑乘轮盘长按", "星结奇波", "G"]))
        self.assertFalse(world_text(["Esc", "设置", "返回登录"]))        # Esc 菜单
        self.assertFalse(world_text(["冒险地图", "世界地图", "编队"]))   # 地图界面
        self.assertFalse(world_text(["点击进入"]))

    def test_prepare_tells_player_while_waiting(self):
        from unittest import mock
        from types import SimpleNamespace
        from src.kibo import game_launcher as g
        import numpy as np
        agent = mock.Mock()
        agent.call.return_value = {"session": 1, "exists": True, "foreground": True, "hwnd": 1}
        agent.frame.return_value = np.zeros((90, 160, 3), np.uint8)
        manager = SimpleNamespace(child_session_client=lambda: agent)
        notes = []
        clock = iter(range(0, 4000, 6))
        with mock.patch.object(g.time, "monotonic", lambda: next(clock)), mock.patch.object(g, "save_shot"):
            with self.assertRaises(g.LaunchPaused):
                g.prepare(manager, 1, lambda: None, lambda frame: ("未知", None), mock.Mock(),
                          sleep=lambda s: None, notify=notes.append)
        self.assertTrue(notes and "大世界" in notes[0])
