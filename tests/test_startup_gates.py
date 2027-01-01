"""冷启动两道门的回归测试：标题页「开始旅程」和官方启动器「启动游戏」。

数据来自 2026-12-20 实机（北京 22:04–22:21）：标题页是当时存下的两帧用软件同款 OCR 离线识别的结果，
启动器页是应用日志里的 OCR 诊断行。这里只保留文字、位置和置信度，不含截图。全程不连接助手，不读真实画面。
"""
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from unittest.mock import Mock, patch

from src.kibo import game_launcher as launch
from src.kibo.servers import Proof

TITLE_SIZE = (1920, 1080)
# 名字、中心 x、中心 y（占画面比例）、宽、高、置信度。
TITLE_FRAME_A = (
    ("AppVer:1.0.0.30", .0625, .0537, 140, 20, .9999),
    ("蓝色星原", .9203, .0819, 194, 61, .9781),
    ("ResVer: 2868078.35614636.35614636.35614636.35614636", .1526, .0815, 494, 26, .9935),
    ("然", .9599, .5167, 26, 32, .8014),  # 右侧齿轮图标被读成一个汉字
    ("G", .9604, .662, 36, 36, .9547),
    ("MJ", .9594, .7361, 28, 26, .9995),
    ("开始旅程", .4984, .8181, 142, 39, .9998),
    ("16+", .049, .888, 72, 48, .9995),
    ("CADPA", .049, .9176, 52, 20, .9998),
    ("游戏著作权人：上海积咪网络科技有限公司运营单位：上海积咪网络科技有限公司出版服务单位：上海科学技术文献出版社有限公司",
     .499, .9185, 1036, 26, .9977),
    ("适龄提示", .05, .9375, 84, 23, .9998),
    ("审批文号：国新出审〔2023〕1787号著作权登记号：2023SR0534580出版物号：ISBN978-7-498-12746-4",
     .4995, .9403, 866, 25, .9963),
    ("ICP备案：沪ICP备2025121680号-2A", .4995, .9602, 310, 26, .9829),
)
TITLE_FRAME_B = (
    ("AppVer: 1.0.0.30", .062, .0532, 146, 23, .9976),
    ("蓝色星原", .9203, .0819, 194, 61, .9755),
    ("ResVer:2868078.35614636.35614636.35614636.35614636", .1536, .0824, 490, 20, 1.0),
    ("开始旅程", .499, .819, 140, 41, .9999),
    ("16+", .049, .888, 72, 44, .9996),
    ("游戏著作权人：上海积咪网络科技有限公司运营单位：上海积咪网络科技有限公司出版服务单位：上海科学技术文献出版社有限公司",
     .499, .9185, 1036, 26, .999),
    ("适龄提示", .049, .9375, 84, 27, .9999),
    ("审批文号：国新出审〔2023〕1787号著作权登记号：2023SR0534580出版物号：ISBN978-7-498-12746-4",
     .499, .9394, 868, 23, .9972),
    ("ICP备案：沪ICP备2025121680号-2A", .4995, .9583, 310, 26, .9964),
)

LAUNCHER_SIZE = (1280, 772)
LAUNCHER_FRAME = SimpleNamespace(shape=(772, 1280, 3))
LAUNCHER_WINDOW = dict(exists=True, foreground=True, session=4, hwnd=7, width=1280, height=772)
# 12-20 22:17（北京）诊断行里按钮附近的全部文字，外加诊断区域之外的固定元素。
LAUNCHER_PAGE = (
    ("蓝色星原", .09, .12, 120, 40, .98),
    ("新闻", .26, .795, 40, 20, .99),
    ("活动", .3324, .7934, 40, 20, .9999),
    ("公告", .4059, .7934, 40, 20, .9999),
    ("12月17日更新维护停机公告", .298, .8517, 230, 20, .9999),
    ("12.14", .4219, .851, 44, 18, .9999),
    ("当前版本：1.0.0", .8031, .9579, 110, 18, .9976),
    ("启动游戏", .805, .895, 120, 34, .9998),
)


def setUpModule():
    """假的游戏路径上没有文件，认不出是哪个服。这里只看认成国服以后怎么走，认服的用例在 test_game_launcher.AbroadTests。"""
    known = patch.object(launch, "of_game", return_value=Proof("zh-CN", "", False))
    known.start()
    unittest.addModuleCleanup(known.stop)


def box(name, x, y, width, height, confidence, size):
    w, h = size
    return SimpleNamespace(name=name, x=round(x * w - width / 2), y=round(y * h - height / 2),
                           width=width, height=height, confidence=confidence)


def title(rows=TITLE_FRAME_A, *extra):
    return [box(*row, TITLE_SIZE) for row in (*rows, *extra)]


def launcher(*extra, rows=LAUNCHER_PAGE):
    return [box(*row, LAUNCHER_SIZE) for row in (*rows, *extra)]


def launcher_state(boxes):
    return launch.launcher_decision(launch.launcher_labels(boxes, LAUNCHER_FRAME))


class RealTitleScreenTests(unittest.TestCase):
    def test_real_title_frames_offer_the_entry_button(self):
        for rows in (TITLE_FRAME_A, TITLE_FRAME_B):
            with self.subTest(frame=len(rows)):
                state, target = launch.decision(title(rows), False)
                self.assertEqual((state, getattr(target, "name", None)), ("点击", "开始旅程"))

    def test_footer_fields_split_by_ocr_are_static(self):
        footer = (("出版服务单位：上海科学技术文献出版社有限公司", .72, .9185, 400, 26, .99),
                  ("审批文号：国新出审〔2023〕1787号", .36, .94, 300, 25, .99),
                  ("著作权登记号：2023SR0534580", .52, .94, 260, 25, .99),
                  ("出版物号：ISBN978-7-498-12746-4", .66, .94, 300, 25, .99))
        state, target = launch.decision(title(TITLE_FRAME_B, *footer), False)
        self.assertEqual((state, getattr(target, "name", None)), ("点击", "开始旅程"))

    def test_logo_subtitle_is_static(self):
        for name in ("旅谣", "AZUR PROMILIA", "AZURPROMILIA"):
            with self.subTest(name=name):
                state, _ = launch.decision(title(TITLE_FRAME_B, (name, .92, .13, 120, 16, .9)), False)
                self.assertEqual(state, "点击")

    def test_title_still_stops_on_dialog_like_text(self):
        for name, expected in (("未知内容", "需要人工确认标题画面"), ("服务器维护中", "需要人工确认标题画面"),
                               ("确定", "需要人工确认弹窗"), ("立即更新", "需要手动处理游戏更新"),
                               ("账号登录", "需要手动登录"), ("购买", "遇到氪金画面"),
                               ("同意", "需要人工确认弹窗")):
            with self.subTest(name=name):
                state, target = launch.decision(title(TITLE_FRAME_A, (name, .5, .5, 160, 40, .99)), False)
                self.assertEqual((state, target), (expected, None))

    def test_control_glyphs_are_never_treated_as_icon_noise(self):
        for name in ("×", "✕", "X", "是", "否", "OK", "ok", "NO"):
            with self.subTest(name=name):
                state, target = launch.decision(title(TITLE_FRAME_B, (name, .6, .55, 30, 30, .95)), False)
                self.assertNotEqual(state, "点击")
                self.assertIsNone(target)

    def test_split_halves_of_a_button_are_never_icon_noise(self):
        # OCR 把两个字的按钮拆成两个框，中间又隔着别的框时，合并读法查不到。单个字只要可能是按钮的一半就不放过。
        for first, second in (("确", "定"), ("取", "消"), ("退", "出"), ("同", "意"), ("购", "买"), ("充", "值"),
                              ("登", "录"), ("更", "新"), ("下", "载"), ("6", "元"), ("关", "闭"), ("跳", "过")):
            boxes = ([box(first, .45, .6, 30, 30, .95, TITLE_SIZE)] + title(TITLE_FRAME_B)
                     + [box(second, .55, .6, 30, 30, .95, TITLE_SIZE)])
            with self.subTest(pair=first + second):
                state, target = launch.decision(boxes, False)
                self.assertNotEqual(state, "点击")
                self.assertIsNone(target)
        for name in ("确", "购", "录", "新", "载", "元", "闭", "！", "?", "+", "→"):
            with self.subTest(single=name):
                state, target = launch.decision(title(TITLE_FRAME_B, (name, .6, .55, 30, 30, .95)), False)
                self.assertNotEqual(state, "点击")
                self.assertIsNone(target)

    def test_decoration_dots_and_plain_fragments_do_not_block(self):
        for name in ("·", "—", "然", "G", "MJ", "7", "a1"):
            with self.subTest(name=name):
                state, target = launch.decision(title(TITLE_FRAME_B, (name, .96, .6, 30, 30, .9)), False)
                self.assertEqual((state, getattr(target, "name", None)), ("点击", "开始旅程"))

    # 2026-12-26 18:05（北京）标题页连着三眼没认准，停在「需要人工确认标题画面」；随后盯着同一页看了 39 眼，5 眼是这样。(字, 横, 竖, 宽, 高)
    MISREAD = ((("中", .9596, .4431, 46, 39), ("3498.3601349835950337", .2260, .0815, 216, 14)),
               (("国新出审〔2023〕1787号著作权登记号：2023SR0534580出版物号：ISBN978-7-498-12746-4", .5208, .9394, 784, 27),),
               (("ResVer:2868078.36013498.36013498,36013498.35950337", .1547, .0806, 494, 20),),
               (("中", .9604, .4431, 36, 31), ("G", .9604, .6620, 36, 36)))

    def test_the_fixed_things_on_the_title_page_may_be_misread(self):
        for scale in (1., 4 / 3, 2 / 3):
            for rows in self.MISREAD:
                size = tuple(round(n * scale) for n in TITLE_SIZE)
                seen = [box(name, x, y, wide * scale, high * scale, .9, size) for name, x, y, wide, high, *_ in (*TITLE_FRAME_B, *rows)]
                with self.subTest(scale=scale, rows=[row[0][:6] for row in rows]):
                    state, target = launch.decision(seen, False, size=size[::-1])
                    self.assertEqual((state, getattr(target, "name", None)), ("点击", "开始旅程"))

    def test_the_entry_button_cut_in_two_is_still_the_entry_button(self):
        rows = [row for row in TITLE_FRAME_B if row[0].strip("·") != "开始旅程"]
        state, target = launch.decision(title(rows, ("开始", .4807, .8181, 70, 27, 1.)), False)
        self.assertEqual((state, getattr(target, "name", None)), ("点击", "开始旅程"))

    def test_the_same_words_elsewhere_still_stop(self):
        """只有那几个固定的地方放过，画面中间冒出来的照旧不点。"""
        for name, x, y, wide, high in (("中", .6, .55, 46, 39), ("3498.3601349835950337", .5, .5, 216, 14), ("开始", .5, .5, 70, 27),
                                       ("新活动ISBN", .5, .5, 200, 30), ("中", .9596, .4431, 200, 90), ("新角色", .9596, .4431, 46, 39)):
            with self.subTest(name=name, at=(x, y)):
                state, target = launch.decision(title(TITLE_FRAME_B, (name, x, y, wide, high, .99)), False)
                self.assertEqual((state, target), ("需要人工确认标题画面", None))

    def test_a_panel_over_the_entry_button_is_never_clicked_through(self):
        """弹框盖住了「开始旅程」，只剩版本号和版权行：不许照页脚猜的位置去点。"""
        rows = [row for row in TITLE_FRAME_B if row[0].startswith(("AppVer", "游戏著作权人"))]
        self.assertEqual(2, len(rows))
        state, target = launch.decision(title(rows, ("选择服务器", .5, .5, 160, 40, .99)), False)
        self.assertEqual((state, target), ("需要人工确认标题画面", None))
        self.assertEqual("点击", launch.decision(title(rows), False)[0])                 # 没有弹框的，照旧点猜的位置

    def test_dialog_words_by_the_icons_still_stop(self):
        for name in ("确定", "登录", "购买", "更新", "×", "是", "OK", "关闭", "跳过"):
            state, target = launch.decision(title(TITLE_FRAME_B, (name, .9596, .5, 40, 30, .99)), False)
            self.assertNotEqual("点击", state, name)
            self.assertIsNone(target)

    def test_too_many_fragments_stop(self):
        extra = tuple((name, .6, .3 + i * .05, 30, 30, .9) for i, name in enumerate("甲乙丙丁戊己庚"))
        state, target = launch.decision(title(TITLE_FRAME_B, *extra), False)
        self.assertEqual((state, target), ("需要人工确认标题画面", None))

    def test_two_entry_buttons_stay_ambiguous(self):
        state, target = launch.decision(title(TITLE_FRAME_B, ("开始旅程", .5, .6, 140, 40, .99)), False)
        self.assertEqual((state, target), ("需要人工确认标题画面", None))

    def test_long_unknown_sentence_without_legal_markers_still_stops(self):
        state, target = launch.decision(
            title(TITLE_FRAME_B, ("新角色登场预告将于今晚在官方频道播出敬请期待", .5, .5, 600, 30, .99)), False)
        self.assertEqual((state, target), ("需要人工确认标题画面", None))


class RealLauncherPageTests(unittest.TestCase):
    def test_real_news_headline_with_update_wording_does_not_block_start(self):
        self.assertEqual(launcher_state(launcher()), "启动")

    def test_start_survives_unknown_art_far_from_button(self):
        # 12-20 四次停在「按钮或页面不明确」：敏感词检查全页通过，只是按钮远处有一段没见过的普通文字。
        extra = (("星旅启程版本开启", .45, .22, 420, 60, .93), ("专题页", .07, .685, 60, 20, .9),
                 ("春日物语", .08, .885, 80, 18, .9))
        self.assertEqual(launcher_state(launcher(*extra)), "启动")

    def test_sensitive_words_anywhere_on_the_launcher_page_still_block(self):
        # 整窗帧里敏感词查全页，不只查按钮附近。位置都在按钮的局部区域之外。
        for name in ("立即更新", "发现新版本", "确认", "账号登录", "购买", "立即启动", "切换账号", "资源下载"):
            for x, y in ((.10, .30), (.08, .885), (.60, .10)):
                with self.subTest(name=name, x=x, y=y):
                    boxes = launcher((name, x, y, 120, 30, .99))
                    self.assertNotEqual(launcher_state(boxes), "启动")
                    with self.assertRaises(launch.LaunchPaused):
                        launch.block_sensitive(launch.launcher_labels(boxes, LAUNCHER_FRAME), launcher=True)

    def test_desktop_frame_keeps_ignoring_text_outside_the_button_region(self):
        # 桌面帧（启动器只是画面里的一个窗口）沿用原规则：按钮局部区域之外的桌面文字不参与判断。
        frame = SimpleNamespace(shape=(1080, 1920, 3))
        start = SimpleNamespace(name="启动游戏", x=1320, y=760, width=80, height=35, confidence=.88)
        icon = SimpleNamespace(name="下载", x=40, y=300, width=60, height=25, confidence=.9)
        self.assertEqual(launch.launcher_labels([start, icon], frame), ["启动游戏"])

    def test_other_headlines_in_dated_news_rows_are_static(self):
        for headline in ("1.1版本更新公告", "停服维护通知", "充值返利活动说明", "账号安全提示", "下载奖励领取说明"):
            rows = tuple((headline, *row[1:]) if row[0].startswith("12月17日") else row for row in LAUNCHER_PAGE)
            with self.subTest(headline=headline):
                self.assertEqual(launcher_state(launcher(rows=rows)), "启动")

    def test_second_dated_news_row_is_static(self):
        extra = (("新版本预下载开启说明", .30, .893, 220, 20, .99), ("12.10", .4219, .893, 44, 18, .99))
        self.assertEqual(launcher_state(launcher(*extra)), "启动")

    def test_headline_needs_a_date_on_the_same_row(self):
        rows = tuple(row for row in LAUNCHER_PAGE if row[0] != "12.14")
        self.assertNotEqual(launcher_state(launcher(rows=rows)), "启动")
        moved = tuple(("12.14", .4219, .60, 44, 18, .99) if row[0] == "12.14" else row for row in LAUNCHER_PAGE)
        self.assertNotEqual(launcher_state(launcher(rows=moved)), "启动")

    def test_headline_needs_the_news_tab_above_it(self):
        """旧约定是三个页签都要读出来。12-31 换了浅色的背景图，后两个常读不出，「启动游戏」就没点：现在有「新闻」、标题就在它下头就行。"""
        page = tuple(("1.1版本更新公告", *row[1:]) if row[0].startswith("12月17日") else row for row in LAUNCHER_PAGE)
        self.assertEqual(launcher_state(launcher(rows=page)), "启动")
        for missing in (("新闻",), ("活动",), ("公告",), ("活动", "公告"), ("新闻", "活动", "公告")):
            rows = tuple(row for row in page if row[0] not in missing)
            with self.subTest(missing=missing):
                self.assertEqual("新闻" not in missing, launcher_state(launcher(rows=rows)) == "启动")
        for name in ("新闻",):
            moved = tuple((name, row[1], .425, *row[3:]) if row[0] == name else row for row in page)
            twice = (*page, (name, .55, .795, 40, 20, .99))
            with self.subTest(moved=name):
                self.assertNotEqual(launcher_state(launcher(rows=moved)), "启动")
            with self.subTest(twice=name):
                self.assertNotEqual(launcher_state(launcher(rows=twice)), "启动")
        swapped = tuple(("活动", *row[1:]) if row[0] == "新闻" else ("新闻", *row[1:]) if row[0] == "活动" else row
                        for row in page)
        self.assertNotEqual(launcher_state(launcher(rows=swapped)), "启动")

    def test_short_action_text_is_never_a_headline(self):
        for name in ("更新", "立即更新", "下载", "确定", "登录", "购买"):
            rows = tuple((name, *row[1:]) if row[0].startswith("12月17日") else row for row in LAUNCHER_PAGE)
            with self.subTest(name=name):
                self.assertNotEqual(launcher_state(launcher(rows=rows)), "启动")

    def test_prompts_outside_the_news_rows_still_block(self):
        for name in ("发现新版本", "立即更新", "下载中", "确认", "登录", "购买", "未知指令", "同意"):
            with self.subTest(name=name):
                boxes = launcher((name, .55, .55, 120, 30, .99))
                self.assertNotEqual(launcher_state(boxes), "启动")
                with self.assertRaises(launch.LaunchPaused):
                    launch.block_sensitive(launch.launcher_labels(boxes, LAUNCHER_FRAME), launcher=True)

    def test_page_without_the_button_waits_instead_of_reporting_an_update(self):
        # 按钮还没显示出来的一帧：新闻标题里的「更新」不是资源更新，等下一帧，不点，也不报「请处理资源更新」。
        rows = tuple(row for row in LAUNCHER_PAGE if row[0] != "启动游戏")
        names = launch.launcher_labels(launcher(rows=rows), LAUNCHER_FRAME)
        launch.block_sensitive(names, launcher=True)
        self.assertEqual(launch.launcher_decision(names), "等待")

    def test_page_without_the_button_still_reports_real_prompts(self):
        rows = tuple(row for row in LAUNCHER_PAGE if row[0] != "启动游戏")
        for name, expected in (("检查更新", "更新"), ("更新游戏", "更新"), ("下载中", "更新"), ("账号登录", "手动"),
                               ("确认", "手动"), ("购买", "手动")):
            with self.subTest(name=name):
                boxes = launcher((name, .805, .895, 120, 34, .99), rows=rows)
                self.assertEqual(launcher_state(boxes), expected)
                with self.assertRaises(launch.LaunchPaused):
                    launch.block_sensitive(launch.launcher_labels(boxes, LAUNCHER_FRAME), launcher=True)

    def test_update_button_in_place_of_start_is_not_clicked(self):
        for name in ("更新游戏", "下载游戏", "预下载"):
            rows = tuple((name, *row[1:]) if row[0] == "启动游戏" else row for row in LAUNCHER_PAGE)
            with self.subTest(name=name):
                self.assertNotEqual(launcher_state(launcher(rows=rows)), "启动")


class FakeLauncherAgent:
    """只模拟窗口状态和取帧。点过「启动游戏」之后游戏窗口才出现。"""

    def __init__(self, frames, window=None):
        self.frames, self.target, self.pressed, self.calls = iter(frames), None, False, []
        self.window = dict(window or LAUNCHER_WINDOW)

    def call(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd == "configure":
            self.target = kw["window"]
        elif cmd == "window_info":
            if self.target is launch.GAME_WINDOW:
                return dict(exists=self.pressed, session=4)
            return dict(self.window)
        return None

    def try_call(self, cmd, **kw):
        self.calls.append(cmd)

    def frame(self):
        return next(self.frames)


class StaticLauncherReviewTests(unittest.TestCase):
    """启动器页面静止时截图接口拿不到新帧（返回 None）。复核要等到下一帧，不能当成画面变了。"""

    def run_launcher(self, frames, *, review=None):
        agent = FakeLauncherAgent(frames)
        pages = [launcher(), review if review is not None else launcher()]
        press = Mock(side_effect=lambda *a, **kw: setattr(agent, "pressed", True))
        with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"):
            result = launch.start_via_launcher(agent, "AzurPromilia.exe",
                                               lambda frame: pages.pop(0) if pages else launcher(),
                                               Mock(), press, sleep=Mock(), session=4)
        return result, press, agent

    def test_review_waits_through_missing_frames_then_presses_once(self):
        result, press, agent = self.run_launcher([LAUNCHER_FRAME, None, None, None, LAUNCHER_FRAME])
        self.assertTrue(result)
        press.assert_called_once_with(1030, 691, window=LAUNCHER_WINDOW)
        self.assertNotIn("front", agent.calls)
        self.assertNotIn("click", agent.calls)

    def test_review_gives_up_without_pressing_when_no_frame_ever_comes(self):
        agent = FakeLauncherAgent([LAUNCHER_FRAME] + [None] * 60)
        press = Mock()
        with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"), \
                self.assertRaises(launch.LaunchPaused) as caught:
            launch.start_via_launcher(agent, "AzurPromilia.exe", lambda frame: launcher(), Mock(), press,
                                      sleep=Mock(), session=4)
        press.assert_not_called()
        self.assertNotIn("?", str(caught.exception))
        waited = 61 - sum(1 for _ in agent.frames) - 1  # 第一帧用于首次识别，其余是复核时等的帧
        self.assertGreaterEqual(waited, 4)  # 静止页面要等截图通道重建（约 10 秒）才有新帧
        self.assertLessEqual(waited, 12)  # 但等帧有上限

    def test_review_frame_showing_a_prompt_still_aborts(self):
        agent = FakeLauncherAgent([LAUNCHER_FRAME, None] + [LAUNCHER_FRAME] * 4)
        pages = [launcher()] + [launcher(("立即更新", .55, .55, 120, 30, .99))] * 4  # 提示一直在，三帧后停下
        press = Mock()
        with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"), \
                self.assertRaises(launch.LaunchPaused):
            launch.start_via_launcher(agent, "AzurPromilia.exe", lambda frame: pages.pop(0), Mock(), press,
                                      sleep=Mock(), session=4)
        press.assert_not_called()


class LauncherReviewGuardTests(unittest.TestCase):
    """复核阶段的每一道否决都必须在点击之前生效。"""

    def run_launcher(self, agent, read_text):
        press = Mock()
        with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"), \
                self.assertRaises(launch.LaunchPaused) as caught:
            launch.start_via_launcher(agent, "AzurPromilia.exe", read_text, Mock(), press,
                                      sleep=Mock(), session=4)
        press.assert_not_called()
        self.assertNotIn("?", str(caught.exception))
        return str(caught.exception)

    def test_review_frame_of_another_size_stops(self):
        agent = FakeLauncherAgent([LAUNCHER_FRAME, SimpleNamespace(shape=(720, 1280, 3))])
        self.assertIn("画面已变化", self.run_launcher(agent, lambda frame: launcher()))

    def test_button_gone_in_the_review_frame_stops(self):
        pages = [launcher(), launcher(rows=tuple(row for row in LAUNCHER_PAGE if row[0] != "启动游戏"))]
        agent = FakeLauncherAgent([LAUNCHER_FRAME, LAUNCHER_FRAME])
        self.assertIn("未确认", self.run_launcher(agent, lambda frame: pages.pop(0)))

    def test_button_moved_in_the_review_frame_is_looked_at_again(self):
        # 2026-12-22 实测冷启动停在「启动游戏按钮已移动」：页面还在动。改为不点、重新看，稳定后只点一次。
        moved = tuple(("启动游戏", .805, .905, *row[3:]) if row[0] == "启动游戏" else row for row in LAUNCHER_PAGE)
        pages = [launcher(), launcher(rows=moved)]
        agent = FakeLauncherAgent([LAUNCHER_FRAME] * 6)
        press = Mock(side_effect=lambda *a, **kw: setattr(agent, "pressed", True))
        with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"):
            self.assertTrue(launch.start_via_launcher(agent, "AzurPromilia.exe",
                                                      lambda frame: pages.pop(0) if pages else launcher(),
                                                      Mock(), press, sleep=Mock(), session=4))
        press.assert_called_once()

    def test_a_click_that_did_nothing_is_tried_once_more(self):
        """12-23 实机：点击说是点到了，启动器却没反应，按钮还在、游戏没开，干等两分钟就停。隔一阵补点一次；游戏已经在开的、补过一次的，都不再点。"""
        for running, works, clicks in ((False, 2, 2), (False, 9, 2), (True, 9, 1)):
            with self.subTest(running=running, works=works):
                clock, agent = [0.], FakeLauncherAgent([LAUNCHER_FRAME] * 200)
                press = Mock(side_effect=lambda *a, **kw: press.call_count >= works and setattr(agent, "pressed", True))
                go = lambda: launch.start_via_launcher(agent, "AzurPromilia.exe", lambda frame: launcher(), Mock(), press,
                                                       sleep=lambda s: clock.__setitem__(0, clock[0] + s), session=4)
                with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"), \
                        patch.object(launch, "game_open", return_value=running), patch.object(launch.time, "monotonic", lambda: clock[0]):
                    if works == 2:
                        self.assertTrue(go())
                    else:
                        with self.assertRaisesRegex(launch.LaunchPaused, "游戏也没有出来" if running else "没有反应"):
                            go()
                self.assertEqual(clicks, press.call_count)

    def test_button_that_keeps_moving_stops_after_a_few_looks(self):
        moved = tuple(("启动游戏", .805, .905, *row[3:]) if row[0] == "启动游戏" else row for row in LAUNCHER_PAGE)
        flip = [0]

        def read(frame):
            flip[0] += 1
            return launcher(rows=moved) if flip[0] % 2 == 0 else launcher()
        agent = FakeLauncherAgent([LAUNCHER_FRAME] * 20)
        self.assertIn("不稳定", self.run_launcher(agent, read))

    def test_another_window_taking_focus_after_the_review_frame_is_ignored(self):
        # 主人 2026-12-21：启动器以外的窗口无视。前台换成别的窗口不再是停下的理由，
        # 按钮有没有被盖住由输入助手的命中测试判断。
        agent = FakeLauncherAgent([LAUNCHER_FRAME, LAUNCHER_FRAME])
        pages = [launcher(), launcher()]

        def read_text(frame):
            if len(pages) == 1:  # 第二次识别发生在取到复核帧之后、最后一次窗口核对之前
                agent.window.update(foreground=False, foreground_window={"class": "Notepad", "title": ""})
            return pages.pop(0)

        press = Mock(side_effect=lambda *a, **kw: setattr(agent, "pressed", True))
        with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"):
            self.assertTrue(launch.start_via_launcher(agent, "AzurPromilia.exe", read_text, Mock(), press,
                                                      sleep=Mock(), session=4))
        press.assert_called_once()

    def test_window_replaced_while_waiting_for_a_frame_stops_at_once(self):
        for change, message in ((dict(hwnd=8), "已变化"), (dict(width=1000), "已变化"),
                                (dict(exists=False), "不存在"), (dict(session=5), "子会话已切换")):
            agent = FakeLauncherAgent([])

            def frames(agent=agent, change=change):
                yield LAUNCHER_FRAME      # 首次识别
                yield None                # 复核时页面静止，没有新画面
                agent.window.update(change)  # 第二次空等期间窗口变了
                yield None
                yield LAUNCHER_FRAME      # 这一帧不应该再被取走：下一次核对窗口时立刻停下

            agent.frames = frames()
            with self.subTest(change=change):
                self.assertIn(message, self.run_launcher(agent, lambda frame: launcher()))
                self.assertEqual(len(list(agent.frames)), 1)

    def test_stop_request_is_honoured_between_frame_retries(self):
        agent = FakeLauncherAgent([LAUNCHER_FRAME] + [None] * 60)
        calls = []

        def check():
            calls.append(1)
            if agent.frames.__length_hint__() <= 58:  # 复核已经空等过两帧
                raise launch.LaunchPaused("子会话准备已停止")

        press = Mock()
        with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"), \
                self.assertRaisesRegex(launch.LaunchPaused, "已停止"):
            launch.start_via_launcher(agent, "AzurPromilia.exe", lambda frame: launcher(), check, press,
                                      sleep=Mock(), session=4)
        press.assert_not_called()
        self.assertGreaterEqual(agent.frames.__length_hint__(), 57)  # 没有把 8 次都等完


class LauncherPageStillLoadingTests(unittest.TestCase):
    """启动器刚打开时新闻栏还没画完（2026-12-21 实测：「公告」页签和日期还没出来，
    新闻标题里的「更新」被当成更新提示而暂停）。更新提示要连续几帧都在才算，期间不点击。"""

    HALF = tuple(row for row in LAUNCHER_PAGE if row[0] not in ("公告", "12.14"))

    def run_launcher(self, pages):
        agent = FakeLauncherAgent([LAUNCHER_FRAME] * (len(pages) + 2))
        pages = list(pages)
        press = Mock(side_effect=lambda *a, **kw: setattr(agent, "pressed", True))
        with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"):
            result = launch.start_via_launcher(agent, "AzurPromilia.exe", lambda frame: pages.pop(0), Mock(), press,
                                               sleep=Mock(), session=4)
        return result, press

    def test_half_drawn_news_column_is_waited_out(self):
        half = launcher(rows=self.HALF)
        for pages in ([half, launcher(), launcher()], [half, half, launcher(), launcher()],
                      [launcher(), half, launcher(), launcher()]):  # 最后一种：复核帧没画完
            result, press = self.run_launcher(pages)
            self.assertTrue(result)
            press.assert_called_once()

    def test_update_prompt_that_stays_still_stops_without_a_click(self):
        for page in (launcher(rows=self.HALF), launcher(("立即更新", .805, .84, 100, 30, .99))):
            press = Mock()
            agent = FakeLauncherAgent([LAUNCHER_FRAME] * 8)
            with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"), \
                    self.assertRaises(launch.UpdateRequired):
                launch.start_via_launcher(agent, "AzurPromilia.exe", lambda frame: page, Mock(), press,
                                          sleep=Mock(), session=4)
            press.assert_not_called()
            self.assertGreaterEqual(agent.frames.__length_hint__(), 4)  # 三帧以内就停下


class LauncherNotForegroundTests(unittest.TestCase):
    """子会话里刚打开的启动器常常不是前台窗口（2026-12-19 三次停在「启动器被其他窗口挡住了」）。
    前台是什么都不管，交给输入助手的命中测试点击：按钮真被盖住时由它关掉挡着的窗口。"""

    def run_launcher(self, blocker):
        window = dict(LAUNCHER_WINDOW, foreground=False)
        if blocker is not None:
            window["foreground_window"] = blocker
        agent = FakeLauncherAgent([LAUNCHER_FRAME, LAUNCHER_FRAME], window)
        press = Mock(side_effect=lambda *a, **kw: setattr(agent, "pressed", True))
        with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"):
            result = launch.start_via_launcher(agent, "AzurPromilia.exe", lambda frame: launcher(), Mock(), press,
                                               sleep=Mock(), session=4)
        return result, press, agent, window

    def test_desktop_shell_or_no_foreground_window_goes_to_hit_test_click(self):
        for cls in ("Progman", "WorkerW", "Shell_TrayWnd", ""):
            with self.subTest(cls=cls):
                result, press, agent, window = self.run_launcher({"class": cls, "title": ""})
                self.assertTrue(result)
                press.assert_called_once_with(1030, 691, window=window)
                self.assertNotIn("front", agent.calls)
                self.assertNotIn("click", agent.calls)

    def run_losing_focus(self, blocker):
        """前几次核对启动器都在前台，点击前最后一次核对时前台换成了别的窗口。"""
        agent = FakeLauncherAgent([LAUNCHER_FRAME, LAUNCHER_FRAME])
        base, seen = agent.call, []

        def call(cmd, **kw):
            reply = base(cmd, **kw)
            if cmd == "window_info" and agent.target is not launch.GAME_WINDOW:
                seen.append(1)
                if len(seen) >= 3:  # 首次读取、复核读取之后的那一次
                    reply = dict(reply, foreground=False, foreground_window=blocker)
            return reply

        agent.call = call
        press = Mock(side_effect=lambda *a, **kw: setattr(agent, "pressed", True))
        with patch.object(launch, "launcher_path", return_value=True), patch.object(launch, "save_shot"):
            return launch.start_via_launcher(agent, "AzurPromilia.exe", lambda frame: launcher(), Mock(), press,
                                             sleep=Mock(), session=4), press

    def test_focus_lost_to_the_desktop_just_before_the_click_still_clicks(self):
        # 2026-12-21 实测：前两次核对在前台，最后一次核对时不在前台，没有记下原因就停了。
        result, press = self.run_losing_focus({"class": "Progman", "title": ""})
        self.assertTrue(result)
        press.assert_called_once()

    def test_focus_lost_to_another_window_just_before_the_click_still_clicks_and_logs(self):
        # 主人 2026-12-21：「游戏启动器以外的窗口直接无视，直接去点击启动游戏」。
        with self.assertLogs("ok.kibo.game_launcher", "INFO") as logs:
            result, press = self.run_losing_focus({"class": "Notepad", "title": "不应写进日志"})
        self.assertTrue(result)
        press.assert_called_once()
        self.assertIn("Notepad", "".join(logs.output))
        self.assertNotIn("不应写进日志", "".join(logs.output))

    def test_any_other_foreground_window_is_ignored_and_left_to_the_hit_test(self):
        for blocker in ({"class": "#32770", "title": ""}, {"class": "Notepad", "title": ""},
                        {"class": "Chrome_WidgetWin_1", "title": ""}, {"title": ""}, {}, None, "Progman"):
            with self.subTest(blocker=blocker):
                result, press, agent, window = self.run_launcher(blocker)
                self.assertTrue(result)
                press.assert_called_once_with(1030, 691, window=window)
                self.assertNotIn("front", agent.calls)
                self.assertNotIn("click", agent.calls)


class LauncherBlockShotTests(unittest.TestCase):
    """启动器被门禁拦下时在本机留一张截图，下次不用再猜是哪段文字。登录画面不留。"""

    def blocked(self, name):
        frame = np.zeros((772, 1280, 3), np.uint8)
        agent = FakeLauncherAgent([frame] * 3)  # 更新提示要连续三帧都在才停下
        press = Mock()
        with patch.object(launch, "launcher_path", return_value=True), \
                patch.object(launch, "save_shot") as shot, self.assertRaises(launch.LaunchPaused):
            launch.start_via_launcher(agent, "AzurPromilia.exe",
                                      lambda _: launcher((name, .55, .55, 120, 30, .99)), Mock(), press,
                                      sleep=Mock(), session=4)
        press.assert_not_called()
        return shot, frame

    def test_route_block_keeps_one_shot(self):
        for name in ("未知指令", "立即更新", "确认"):
            with self.subTest(name=name):
                shot, frame = self.blocked(name)
                shot.assert_called_once()
                self.assertIs(shot.call_args.args[0], frame)

    def test_login_page_is_never_saved(self):
        shot, _ = self.blocked("账号登录")
        shot.assert_not_called()

    def test_shot_failure_does_not_change_the_pause(self):
        frame = np.zeros((772, 1280, 3), np.uint8)
        agent = FakeLauncherAgent([frame] * 3)              # 没见过的字要连看三眼都在才停
        with patch.object(launch, "launcher_path", return_value=True), \
                patch.object(launch, "save_shot", side_effect=OSError("disk")), \
                self.assertRaisesRegex(launch.LaunchPaused, "需要人工确认"):
            launch.start_via_launcher(agent, "AzurPromilia.exe",
                                      lambda _: launcher(("未知指令", .55, .55, 120, 30, .99)), Mock(), Mock(),
                                      sleep=Mock(), session=4)


class WhyItDidNotOpenTests(unittest.TestCase):
    """等启动器没等到时，看到的是什么就说什么，日志里只记一个代号。"""

    def wait(self, pages, *, exists=True, press=None, frames=True, own=""):
        """时间自己拨。pages(第几秒) 是那时启动器上的字；游戏一直没出来。own 是等满以后再看一眼自己的桌面，看到了什么。"""
        clock, opened = [0.], []

        def sleep(seconds):
            clock[0] += seconds

        def call(cmd, **args):
            if cmd == "configure":
                call.window = args["window"]
            elif cmd == "launch":
                opened.append(args["path"])
                return {"ok": True}
            elif cmd == "window_info":
                there = call.window is launch.LAUNCHER_WINDOW and exists
                return dict(LAUNCHER_WINDOW, exists=there)
        agent = SimpleNamespace(call=call, try_call=call, frame=lambda: LAUNCHER_FRAME if frames else None)
        with patch.object(launch, "launcher_path", return_value=Path("X:/app/launcher.exe")), patch.object(launch, "save_shot"), \
                patch.object(launch, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)), patch.object(launch, "game_open", return_value=False), \
                patch.object(launch, "on_own_desktop", return_value=own) as self.looked, \
                self.assertLogs("ok.kibo.game_launcher", "INFO") as log, self.assertRaises(launch.LaunchPaused) as stop:
            launch.start_via_launcher(agent, "AzurPromilia.exe", lambda _: pages, Mock(), press or Mock(), sleep=sleep, session=4)
        self.assertLessEqual(len(opened), 1)
        return stop.exception, "\n".join(log.output)

    def test_each_one_says_what_was_seen(self):
        only = lambda name: [box for box in launcher(rows=((name, .80, .895, 120, 30, .99),))]
        for code, pages, more in (("no_window", [], dict(exists=False)), ("no_picture", [], dict(frames=False)), ("no_button", [], {}),
                                  ("checking", only("检查中"), {}), ("running", only("运行中"), {}), ("no_reaction", launcher(), {})):
            with self.subTest(code):
                stop, log = self.wait(pages, **more)
                self.assertEqual(launch.NOT_OPENED[code], str(stop))
                self.assertIn(f"原因={code}", log)

    def test_no_window_looks_at_the_own_desktop_again_before_blaming_it(self):
        """开启动器以前看过、没有，才走到这里：再看一眼，真有才叫他去右下角找，没有就叫他去后台桌面看。"""
        for own, code in (("", "no_window"), ("maybe_here", "window_here"), ("launcher_here", "window_here"), ("game_here", "window_here")):
            with self.subTest(own):
                stop, log = self.wait([], exists=False, own=own)
                self.assertEqual(launch.NOT_OPENED[code], str(stop))
                self.assertIn(f"原因={code}", log)
                self.looked.assert_called_once_with("AzurPromilia.exe")
        self.wait([], own="maybe_here")
        self.looked.assert_not_called()                          # 启动器出来过的，缘故已经看到了

    def test_update_is_sent_to_the_launcher_not_into_the_game(self):
        stop, log = self.wait(launcher(("立即更新", .55, .55, 120, 30, .99)))
        self.assertIsInstance(stop, launch.UpdateRequired)
        self.assertEqual(launch.UPDATE_FIRST, str(stop))
        self.assertIn("原因=updating", log)

    def test_the_launcher_updating_itself_is_not_called_a_game_update(self):
        """2026-12-31 实机：框上只有「退出启动器」「立即更新」，软件却说启动器要先更新游戏。"""
        for quit_row in (("退出启动器", .45, .6, 120, 30, .99), ("退出 启动器", .45, .6, 120, 30, .99)):
            stop, _log = self.wait(launcher(("更新提示", .5, .4, 120, 30, .99), quit_row, ("立即更新", .55, .6, 120, 30, .99)))
            self.assertIsInstance(stop, launch.UpdateRequired)
            self.assertEqual(launch.UPDATE_LAUNCHER, str(stop))

    def test_words_on_the_page_stay_out_of_the_reason(self):
        _stop, log = self.wait(launcher(rows=(("随便什么字", .3, .3, 120, 30, .99),)))
        self.assertNotIn("随便什么字", log)


class OwnDesktopTests(unittest.TestCase):
    """自己的桌面上开没开着游戏、启动器：只看进程名、会话号，启动器再看一眼在哪个文件夹。"""
    GAME, RIGHT = Path("X:/AP/Game/AzurPromilia.exe"), Path("X:/AP/1.0/launcher.exe")

    def look(self, *rows, paths=None, game=GAME, right=RIGHT, child=7):
        with patch.object(launch, "_processes", return_value=[(session, i, name.lower()) for i, (session, name) in enumerate(rows)]), \
                patch.object(launch, "_path_of", side_effect=lambda pid: (paths or {}).get(pid, "" if launch.game_exe(rows[pid][1]) else None)), patch.object(launch, "launcher_path", return_value=right), \
                patch("ok.child_session.win_api.current_session_id", return_value=1), patch("ok.child_session.win_api.child_session_id", return_value=child):
            return launch.on_own_desktop(game)

    def test_only_the_sure_ones_stop_it(self):
        ours, other, japan = str(self.RIGHT), "X:/别的游戏/launcher.exe", "Y:/AzurPromiliaJP/1.0/launcher.exe"
        for want, rows, more in (
                ("", (), {}), ("game_here", [(1, "AzurPromilia.exe")], {}), ("game_here", [(1, "AzurPromilia.exe")], dict(child=None)),
                ("", [(1, "AzurPromilia.exe"), (7, "AzurPromilia.exe")], {}),                    # 后台那个已经开着
                ("", [(3, "AzurPromilia.exe")], {}),                                             # 别人登录着的桌面，不归这里说
                ("maybe_here", [(1, "AzurPromiliaJP.exe")], {}),                                 # 别的服的，能不能一起开没见过
                ("maybe_here", [(1, "AzurPromilia.exe")], dict(right=None)),                     # WeGame 版没有官方启动器，说不准
                ("maybe_here", [(1, "AzurPromilia.exe")], dict(game=None)),
                ("launcher_here", [(1, "Launcher.exe")], dict(paths={0: ours})),
                ("launcher_here", [(1, "launcher.exe")], dict(paths={0: "x:/ap/0.9/Launcher.exe"})),              # 同一处装的旧版
                ("maybe_here", [(1, "launcher.exe")], dict(paths={0: japan})),                   # 别的服、别的渠道的，占的不是同一个名额
                ("maybe_here", [(1, "AzurPromiliaJP.exe"), (1, "launcher.exe")], dict(paths={1: japan})),
                ("launcher_here", [(1, "launcher.exe"), (1, "launcher.exe")], dict(paths={0: ours, 1: japan})),
                ("maybe_here", [(1, "launcher.exe")], dict(paths={0: japan}, right=None)),
                ("maybe_here", [(1, "launcher.exe")], dict(paths={0: japan}, game=None)),
                ("launcher_here", [(1, "launcher.exe")], dict(paths={0: "X:/AP/launcher.exe"}, right=Path("X:/AP/launcher.exe"))),
                ("", [(1, "launcher.exe")], dict(paths={0: other}, right=Path("X:/AP/launcher.exe"))),            # 启动器直接放在安装的那一层，旁边别的游戏不算
                ("game_here", [(1, "AzurPromilia.exe")], dict(paths={0: "x:/ap/game/azurpromilia.exe"})),
                ("game_here", [(1, "AzurPromilia.exe")], dict(paths={0: ""})),                   # 看不到在哪，照名字算
                ("maybe_here", [(1, "AzurPromilia.exe")], dict(paths={0: "Y:/另一处/AzurPromilia.exe"})),         # 名字一样，不是要开的那一个
                ("", [(1, "launcher.exe")], dict(paths={0: other})),                             # 好多游戏的启动器都叫这个名字
                ("maybe_here", [(1, "launcher.exe")], dict(paths={0: ""})),                      # 看不到在哪个文件夹
                ("", [(1, "launcher.exe")], {}),                                                 # 刚看到就退了
                ("", [(1, "AzurPromilia.exe")], dict(paths={0: None})),
                ("", [(1, "launcher.exe"), (7, "launcher.exe")], dict(paths={0: ours}))):        # 后台那个开着，说明没被挡住
            with self.subTest(want=want, rows=rows, **more):
                self.assertEqual(want, self.look(*rows, **more))

    def test_cannot_look_is_not_a_reason_to_stop(self):
        with patch.object(launch, "_processes", side_effect=OSError):
            self.assertEqual("", launch.on_own_desktop(self.GAME))

    def test_the_real_list_has_this_program_in_it(self):
        import os
        from ok.child_session import win_api
        rows = {pid: (session, name) for session, pid, name in launch._processes()}
        self.assertEqual(win_api.current_session_id(), rows[os.getpid()][0])
        self.assertTrue(rows[os.getpid()][1].startswith("python"))
        self.assertIn("python", launch._path_of(os.getpid()).lower())


class LauncherMessagesTests(unittest.TestCase):
    def test_window_messages_are_readable_chinese(self):
        for info in (dict(exists=False), dict(exists=True, hwnd=0)):
            with self.subTest(info=info), self.assertRaises(launch.LaunchPaused) as caught:
                launch._window_geometry(info)
            message = str(caught.exception)
            self.assertNotIn("?", message)
            self.assertRegex(message, "[\u4e00-\u9fff]{4,}")


if __name__ == "__main__":
    unittest.main()
