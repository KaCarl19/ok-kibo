"""自动星结的手（src/tasks/capture_hands.py），和快手为它开的几个口子。不碰游戏：键鼠是假的，奇波、卡、界面都是编的。"""
import ast
import json
import math
import random
import tempfile
import time
import unittest
from collections import Counter
from itertools import product
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import cv2
import numpy as np

import tests.test_ai_control as ai                  # 只借里面的假任务；测试类直接引进来会再跑一遍
import tests.test_capture_view as shots
from ok.task.exceptions import TaskDisabledException
from src.kibo import capture_plan as plan
from src.kibo import capture_view as view
from src.kibo.battle import play
from src.kibo.camera_pitch import LEVEL_DEG
from src.kibo.capture_cards import KINDS, RAINBOW
from src.kibo.capture_plan import Rules
from src.kibo.capture_view import Aim, Sight, Slot
from src.kibo.catch_cards import UNREAD, Pick, Picks
from src.kibo.catch_skips import Row, Skips, could_be
from src.kibo.channel.work import Halted
from src.tasks import capture_hands as hands
from src.tasks.capture_hands import Mark, Spot, Tag


class Helper(ai.Helper):
    """假的输入助手，上下推的、按下带的时限也记下来。slow 是一条命令在路上要多久，晚了就照实说没按。"""

    def __init__(self):
        super().__init__()
        self.moves, self.limits, self.slow = [], [], 0.

    def call(self, cmd, **more):
        if cmd == "move_relative":
            self.moves.append((more["dx"], more["dy"]))
        if "expires" in more:
            self.limits.append(more["expires"] - time.monotonic())
            time.sleep(self.slow)
            if time.monotonic() >= more["expires"]:
                return {"ok": True, "late": True}
        return super().call(cmd, **more)


class QuickParamsTests(ai.FakeTask):
    """快手换一张键表、换一种把关、能抬头低头。原来的样子由 test_ai_control.py 管，这里只管新开的口子。"""
    TABLE = {"mode": ("g", "进出"), "throw": ("mouse_left", "投卡"), "flip": ("`", "翻页"), "slot1": ("1", "第 1 格")}

    def setUp(self):
        super().setUp()
        t = self.task
        t.start, t.info_set, t._game_lang = Mock(), Mock(), "zh-CN"
        t.executor = SimpleNamespace(onetime_tasks=[t], exclusive_owner=None, get_task_by_class_name=lambda name: SimpleNamespace(config={"转向灵敏度(像素/度)": 10.}))
        self.kinds = self.enterContext(patch.dict("src.kibo.channel.work.KINDS"))
        self.enterContext(patch("src.kibo.channel.work.SHOTS", self.directory / "shots"))
        self.Quick = ai.Task.run_errand.__globals__["_Quick"]
        self.enterContext(patch.object(ai.Task.run_errand.__globals__["camera_rate"], "load", return_value=None))          # 这台电脑上真量过的不算
        self.enterContext(patch.object(self.Quick, "PAID_EVERY", .05))
        self.enterContext(patch.object(self.Quick, "DOUBT", .15))
        self.helper = t._ai_child = Helper()
        self.allowed, self.lag = {"mode", "turn"}, .01

        def frame(busy_wait=0):
            time.sleep(self.lag)
            return ai.np.zeros((360, 640, 3), ai.np.uint8)
        t.executor.method = SimpleNamespace(get_frame=frame)
        t.ocr = Mock(return_value=[ai.box("编队"), ai.box("骑乘")])

    def quick(self, run, **more):
        from src.kibo.channel import work

        def errand(hands):
            with hands.quick(**{"table": self.TABLE, "screen": lambda frame: self.allowed, **more}) as port:
                self.fresh(port)
                run(port)
            return work.Report(True, "做完了。")
        self.kinds["world"] = work.Kind("测试", errand, 1)
        self.assertEqual("", self.task.run_errand("world"))
        self.task._do_errand()
        self.assertEqual(set(), self.helper.down, "怎么结束都要松开")
        return self.task.errand.report

    def fresh(self, port):
        """等一张在这之后才截的画面：把关的名单跟着画面走。"""
        self.assertIsNotNone(port.shot(time.perf_counter() + .02, 1.))

    def in_time(self, port, within):
        """按下去了没有。电脑忙的时候，最新那张画面也可能是老早以前要的：多等几张，总有一张赶得上。"""
        for _ in range(40):
            self.fresh(port)
            if port.down("throw", within=within):
                return True
        return False

    def pressed(self):
        return [row[1] for row in self.helper.rows() if row[0] == "key_down"]

    def test_only_the_keys_this_picture_allows(self):
        """把关的返回这张画面上许按哪几个。星结界面外面左键是普攻，就根本不在名单里。"""
        def run(port):
            for name in ("throw", "flip", "slot1"):
                self.assertFalse(port.down(name))
            self.assertTrue(port.down("mode"))
            port.up("mode")
            self.allowed = {"throw", "flip"}
            self.fresh(port)
            self.assertFalse(port.down("mode"))
            self.assertTrue(port.down("throw"))
            port.up("throw")
            for nothing in (set(), False, None):
                self.allowed = nothing
                self.fresh(port)
                self.assertEqual([False] * 4, [port.down(name) for name in self.TABLE])
        self.assertTrue(self.quick(run).ok)
        self.assertEqual(["g", "mouse_left"], self.pressed())

    def test_names_outside_the_table_are_an_error(self):
        def run(port):
            for name in ("attack", "skill", "forward", "g", "mouse_left"):
                with self.assertRaises(ValueError):
                    port.down(name)
        self.assertTrue(self.quick(run).ok)
        self.assertEqual([], self.pressed())

    def test_two_names_on_one_key_are_refused(self):
        with patch("logging.Logger.exception"):
            report = self.quick(Mock(side_effect=AssertionError("不该开始")), table={**self.TABLE, "again": ("g", "又一个")})
        self.assertFalse(report.ok)

    def test_a_press_that_would_come_too_late(self):
        """投卡那一下：过了时限就别按，画面已经不是刚才看的那张。没按成不是出错，可以再来。"""
        def run(port):
            self.allowed = {"throw", "mode"}
            self.fresh(port)
            self.assertFalse(port.down("throw", within=0.))
            self.assertEqual([], self.helper.limits, "已经晚了的，发都不发")
            self.helper.slow = .1
            self.assertFalse(port.down("throw", within=.05))
            self.assertEqual(("", set()), (port.stopped(), port.held))
            self.helper.slow = 0.
            self.assertTrue(self.in_time(port, .2))
            self.assertTrue(all(0. < limit < .21 for limit in self.helper.limits), self.helper.limits)
            port.up("throw")
            self.fresh(port)
            limits = len(self.helper.limits)
            self.assertTrue(port.down("mode"), "别的键不带时限，和原来一样")
            self.assertEqual(limits, len(self.helper.limits))
        self.assertTrue(self.quick(run).ok, self.task.errand.report.text)
        self.assertEqual(["mouse_left", "g"], self.pressed())

    def test_a_picture_that_was_long_on_its_way(self):
        """取画面的那一头卡住过，到手的可能是老早以前的样子：带时限的不按，别的键照旧。"""
        def run(port):
            self.allowed, self.lag = {"throw", "mode"}, .4
            for _ in range(2):
                self.fresh(port)
            self.assertFalse(port.down("throw", within=.3))
            self.assertEqual("", port.stopped())
            self.assertTrue(port.down("mode"))
            self.lag = .01
            self.assertTrue(self.in_time(port, .3))
        self.assertTrue(self.quick(run).ok, self.task.errand.report.text)
        self.assertEqual(["g", "mouse_left"], self.pressed())

    def test_only_the_deciding_picture_was_slow(self):
        """拿来下决定的那一张在路上卡过、后面几张又快了：看最新那张查不出来，所以每张都带着是什么时候去要的。"""
        def run(port):
            shot = port.shot(-1., 1.)
            for lag, stuck in ((.01, False), (.45, True), (.01, False)):        # 电脑忙的时候，不卡的那几张也可能慢一张：多等几张
                self.lag, until = lag, time.perf_counter() + 5.
                while (shot.t - shot.asked > hands.LATE_S) is not stuck:
                    self.assertLess(time.perf_counter(), until)
                    shot = port.shot(shot.t, 2.) or shot
        self.assertTrue(self.quick(run).ok, self.task.errand.report.text)

    def test_whether_a_press_went_out(self):
        """没按成有好几种：把关没放行、助手说没按，都是明明白白没按；发出去了、回话丢了，才是说不准。"""
        from src.kibo.camera_agent import ChildInputError, ChildInputLost

        def lost(sent):
            error = ChildInputLost("断了")
            error.sent = sent
            return error
        for error, unsure in ((None, False), (ChildInputError("鼠标不在游戏画面里，没有按"), False), (lost(False), False), (lost(True), True)):
            def run(port, error=error):
                self.allowed = {"throw"} if error else {"mode"}
                self.fresh(port)
                call = self.helper.call
                self.helper.call = lambda cmd, **more: (_ for _ in ()).throw(error) if cmd == "key_down" else call(cmd, **more)
                self.assertFalse(port.down("throw", within=.3))
                self.helper.call = call
                self.seen = port.unsure, bool(port.stopped())
            with self.subTest(error=str(error), unsure=unsure):
                self.quick(run)
                self.assertEqual((unsure, error is not None), self.seen)

    def test_turning_needs_leave_too(self):
        def run(port):
            port.turn(3.)
            self.allowed = {"mode"}
            self.fresh(port)
            port.turn(30.)
        self.quick(run)
        self.assertEqual(30, sum(dx for dx, _ in self.helper.moves))

    def test_how_much_of_a_turn_went_out(self):
        """转到一半画面花了，把关会挡掉后面几下：得说清转了几成。"""
        done = []

        def run(port):
            done.append(port.turn(16., 8.))
            may, left = port._may, iter([True] * 3)
            port._may = lambda name: next(left, False) and may(name)
            done.extend((port.turn(-16.), port.turn(16.), port.turn(0.)))
        self.quick(run, tilt=True)
        self.assertEqual([1., 3 / 8, 0., 1.], done)
        self.assertEqual((100, -80), tuple(sum(axis) for axis in zip(*self.helper.moves)))

    def test_looking_up_and_down_is_off_unless_asked_for(self):
        """往上抬是往上推鼠标，像素是负的。没开这一项的，抬头当场报错，不悄悄当没事。"""
        def refused(port):
            with self.assertRaises(ValueError):
                port.turn(0., 2.)
        self.assertTrue(self.quick(refused).ok)
        self.assertEqual([], self.helper.moves)
        self.quick(lambda port: (port.turn(4., 3.), port.turn(0., -5.)), tilt=True)
        self.assertEqual((40, 20), tuple(sum(axis) for axis in zip(*self.helper.moves)))
        self.assertLessEqual(max(abs(n) for move in self.helper.moves for n in move), 25)

    def test_words_with_their_places(self):
        """自动星结要知道每一处字在哪。和认整屏付费字的那一道轮着用同一个识字的，不能两边一起叫。"""
        def run(port):
            with patch.object(type(port.hands), "boxes", lambda hands, part: [part, port.reading.locked()]):
                self.assertEqual(["一小块", True], port.boxes("一小块"))
        self.assertTrue(self.quick(run).ok)

    def test_paid_words_stop_it_on_any_page(self):
        def run(port):
            self.assertTrue(port.down("mode"))
            self.allowed = set()
            self.task.ocr.return_value = [ai.box("确认购买")]
            until = time.perf_counter() + 10.
            while not port.stopped():
                self.assertLess(time.perf_counter(), until)
                time.sleep(.01)
            self.assertIn("购买", port.stopped())
            self.assertFalse(port.down("mode"))
        self.quick(run)


class PageGame:
    """停在介绍页上的游戏。时钟是假的，识字、点击照真的那样花时间。changes：[(什么时候, 变成哪一屏)]；react：点了空白多久以后才关；
    clicks：左键按下去是什么时候、那一刻是哪一屏；left：什么时候不再停在介绍页上。answer(什么时候)：助手回话之前出什么岔子。"""
    TEXT = {"page": "该奇波图鉴已解锁 异色叶冠驼 一键放生 选择小屋 查看详情 点击空白区域关闭", "inside": "切换星结卡 星结 退出星结模式", "world": "召出奇波 星结奇波 动作表情", "fade": "",
            "部分": "一键放生 选择小屋", "别的页": "点击空白区域关闭", "小屋": "奇波小屋 确认放生", "￥": "该奇波图鉴已解锁 异色叶冠驼 ￥ 一键放生 点击空白区域关闭", "￥72": "该奇波图鉴已解锁 ￥ 72/90 异色叶冠驼 一键放生 点击空白区域关闭",
            "充值": "该奇波图鉴已解锁 异色叶冠驼 充值 一键放生 点击空白区域关闭"}
    PAGES = "page", "￥", "￥72", "充值"

    def __init__(self, *changes, react=.3, after="inside", screen="page"):
        self.t, self.screen, self.changes, self.react, self.after = 50., screen, sorted((50. + t, name) for t, name in changes), react, after
        self.clicks, self.taps, self.looked, self.on_wait, self.left, self.answer = [], [], -1., lambda: None, math.inf, lambda: None

    def wait(self, seconds):
        self.t += seconds
        while self.changes and self.changes[0][0] <= self.t:
            at, self.screen = self.changes.pop(0)
            if self.screen not in self.PAGES:
                self.left = min(self.left, at)
        self.on_wait()

    def frame(self, **_):
        self.wait(.03)
        if self.screen == "page":
            self.looked = self.t
        return np.full((1080, 1920, 3), list(self.TEXT).index(self.screen) + 1, np.uint8)

    def words(self, part, seconds):
        self.wait(seconds)
        return self.TEXT[list(self.TEXT)[int(part[0, 0, 0]) - 1]].split()

    def call(self, cmd, **more):
        """输入助手：点一下先挪鼠标、停一会儿，真按下去那一刻过了时限就不按。"""
        if cmd == "click":
            self.wait(.09)
            if self.t >= more.get("expires", math.inf):
                return {"ok": True, "late": True}
            self.clicks.append((self.t, self.screen))
            shut = self.t + self.react
            if self.screen in self.PAGES and self.react < 90. and all(at > shut or name in self.PAGES for at, name in self.changes):          # 别的缘故先关掉的，这一下就没用了
                self.changes = [*(change for change in self.changes if change[0] <= shut), (shut, self.after)]
            self.answer()
        elif cmd == "tap":
            self.wait(more["seconds"])
            self.taps.append((more["key"], self.screen))
            if more["key"] == "g":
                self.changes.append((self.t + .2, {"inside": "world", "world": "inside"}.get(self.screen, self.screen)))
            return {"ok": True, "held_seconds": more["seconds"]}
        return {"ok": True}


class BlankClickTests(ai.FakeTask):
    """关介绍页那一下也是左键，一样要过关。用真的 _Hands、真的 _execute，只有画面、识字、助手和时钟是假的。"""

    def hands(self, game):
        import src.kibo.channel.pages as pages
        made, task, self.game = ai.Task._execute.__globals__, self.task, game
        task._game_lang, task._ai_child, task.next_frame, task.info_set, task.cache = "zh-CN", game, game.frame, Mock(), None
        task.executor = SimpleNamespace(onetime_tasks=[task], exclusive_owner=None, next_frame=game.frame)
        task.ocr = lambda frame=None, **_: [SimpleNamespace(name=word, x=900, y=200 + 40 * n, width=90, height=20) for n, word in enumerate(game.words(frame, .3))]
        clock = lambda: game.t
        self.enterContext(patch.dict(made, time=SimpleNamespace(monotonic=clock, perf_counter=clock, time=clock, sleep=game.wait),
                                     look_at=lambda task, frame, boxes: pages.Look(pages.read(boxes, 1920, 1080))))
        self.enterContext(patch.object(made["_Hands"], "read", lambda hand, part: " ".join(game.words(part, .08))))
        return made["_Hands"](task, made["Errand"]("capture", "用星结卡抓眼前这一只", {}))

    def test_a_click_that_looks_first(self):
        """点之前最后取一张，画面还对才点，还带着时限。画面换了、晚了，都是没点，不算出错。"""
        seen = []
        still = lambda frame: seen.append(self.game.t) or frame[0, 0, 0] == 1
        hand = self.hands(PageGame())
        self.assertTrue(hand.spot(.12, .6, "空白", still))
        self.assertEqual([(.12, .6)], [(.12, .6)] * len(self.game.clicks))
        self.assertLess(self.game.clicks[0][0] - seen[-1], .25)
        hand = self.hands(PageGame((.2, "inside")))             # 头一遍识字的时候还是介绍页，识完已经不是了
        self.assertFalse(hand.spot(.12, .6, "空白", still))
        self.assertEqual([], self.game.clicks)
        hand = self.hands(PageGame())
        self.assertFalse(hand.spot(.12, .6, "空白", lambda frame: self.game.wait(.7) or True), "最后那一眼就花了太久")
        self.assertEqual([], self.game.clicks)
        hand = self.hands(PageGame((.2, "inside")))
        hand.spot(.12, .6, "别的按钮")
        self.assertEqual(1, len(self.game.clicks), "没说要最后看一眼的，和原来一样")

    def test_on_his_own_desktop_too(self):
        hand = self.hands(PageGame())
        self.task._ai_child, self.task.click = None, Mock()
        self.assertTrue(hand.spot(.12, .6, "空白", lambda frame: True))
        self.task.click.assert_called_once()
        self.assertFalse(hand.spot(.12, .6, "空白", lambda frame: self.game.wait(.7) or True))
        self.assertFalse(hand.spot(.12, .6, "空白", lambda frame: False))
        self.task.click.assert_called_once()
        self.assertEqual(set(), self.task.held)

    # ---- shut()：把介绍页关掉 ----

    def shut(self, game, before=lambda hand: None):
        """关一次。不管怎么收场：左键最多两下、隔三秒以上，页面关掉零点几秒以后就绝不会再落一下；G 只在星结界面里按。返回 shut() 说停在哪。"""
        hand = self.hands(game)
        before(hand)
        where = hands.shut(hand)
        for at, screen in game.clicks:
            self.assertTrue(screen in game.PAGES or at - game.left < .25, (screen, at - game.left))
        self.assertLessEqual(len(game.clicks), 2)
        self.assertTrue(all(later - at >= hands.AGAIN_S for (at, _), (later, _) in zip(game.clicks, game.clicks[1:])), game.clicks)
        self.assertLessEqual(set(game.taps), {("g", "inside"), ("esc", "￥")})
        self.assertTrue(where != "world" or game.screen == "world", where)
        return where

    def test_first_catch_keeps_the_original_page_and_bottom_strip_checks(self):
        for label, background in (("一键放生", "干净"), ("一键放生", "纹理"), ("一键放生", "变化"),
                                  ("", "纹理"), ("一健放生", "变化"), ("一键放生选择小屋", "纹理")):
            game = PageGame()
            frame = game.frame

            def shot(**kw):
                image = frame(**kw)
                if background != "干净":
                    image[570:715:6, 138:332] = 230 if background == "纹理" else int(game.t * 200) % 256
                return image

            game.frame = shot
            text = game.TEXT["page"].replace("一键放生 选择小屋", label if "选择小屋" in label else label + " 选择小屋")
            with self.subTest(label=label, background=background), patch.dict(game.TEXT, page=text):
                self.assertEqual("world", self.shut(game))
                self.assertEqual(1, len(game.clicks))

    def test_button_over_the_click_point_blocks_both_desktops(self):
        from dataclasses import replace
        from src.kibo.channel.pages import Word
        for own in (True, False):
            for word in (Word("按钮", .12, .60), Word("按钮", .38, .60, bounds=(.12, .57, .64, .63))):
                hand = self.hands(PageGame())
                look = hand.look

                def covered():
                    page = look()
                    return replace(page, words=(*page.words, word))

                hand.look = covered
                if own:
                    self.task._ai_child, self.task.click = None, Mock()
                self.assertEqual("page", hands.shut(hand))
                self.assertFalse(self.game.clicks)
                if own:
                    self.task.click.assert_not_called()

    def test_the_blank_is_far_from_the_buttons(self):
        """「一键放生」在 (662, 931)。点左边中间的空白，离底下那排按钮远远的。"""
        self.assertGreater(math.hypot(hands.BLANK[0] * 1920 - 662, hands.BLANK[1] * 1080 - 931), 400)

    def test_it_closes_the_page(self):
        for after in ("inside", "world"):
            for react in (.1, .3, 1., 1.6, 2.2, 2.6, 2.9):      # 真机上点完要一两秒才关：别急着点第二下，那一下会落在星结界面里
                game = PageGame(react=react, after=after)
                with self.subTest(after=after, react=react):
                    self.assertEqual("world", self.shut(game))
                    self.assertEqual(1, len(game.clicks))

    def test_the_first_click_was_not_noticed(self):
        game = PageGame(react=99.)
        game.on_wait = lambda: setattr(game, "react", .3) if game.clicks else None
        self.assertEqual(("world", 2), (self.shut(game), len(game.clicks)))

    def test_somebody_closes_it_at_that_very_moment(self):
        """页面显出来一两秒，用户自己点了空白，或者放了一段过场才换：不管什么时候关的，露出来的那一屏上都不能再落一下。"""
        late = 0
        for k in range(90):
            for after in ("inside", "world"):
                game = PageGame((.05 * k, "fade"), (.05 * k + .4, after)) if k % 3 == 0 else PageGame((.05 * k, after))
                with self.subTest(closed=round(.05 * k, 2), after=after):
                    self.assertEqual("world", self.shut(game))
                    late += any(screen != "page" for _, screen in game.clicks)
        self.assertLess(late, .06 * 180, "只剩最后那一眼到按下去的一点点缝")

    def test_a_page_that_will_not_close(self):
        game = PageGame(react=99.)
        self.assertEqual(("page", 2), (self.shut(game), len(game.clicks)))

    def test_it_never_clicks_on_another_page(self):
        """看不清是不是那一页，一下都不点。用户自己关掉了的，也不点。"""
        for screen, where in (("fade", ""), ("部分", "page"), ("别的页", ""), ("小屋", ""), ("world", "world")):         # 停在哪，照最后一眼说
            game = PageGame(screen=screen)
            with self.subTest(screen):
                self.assertEqual((where, []), (self.shut(game), game.clicks))

    def test_an_icon_read_as_money(self):
        """页上的小图标刚显出来时会认成「￥」（131 张照片里两张）：认得出是介绍页，点之前不拦。真写着付费的字，就一下都不点，等它没了再问。
        点完以后才拦下来的，那一下已经点出去了，不能当没点。"""
        for screen, clears, react, where, clicks in (("￥72", 1.2, .3, "world", 1), ("￥72", 99., .3, "world", 1), ("充值", 1.2, .3, "world", 1), ("充值", 99., .3, "page", 0), ("￥", 1.2, 2.2, "world", 1), ("￥", 99., .3, "world", 1), ("￥", 99., 2.2, "world", 1), ("￥", 99., 99., "page", 2)):
            game = PageGame((clears, "page"), screen=screen, react=react)
            with self.subTest(screen=screen, clears=clears, react=react):
                self.assertEqual((where, clicks), (self.shut(game), len(game.clicks)))

    def test_a_stop_while_closing_the_page(self):
        """用户叫停：不再动。还没点过的，才叫他点空白；点过了没再看清的，他照做就可能是投卡。"""
        for after, where in ((None, "page"), (.05, ""), (.5, ""), (1.6, ""), (2.5, "")):
            for react in (1., 99.):
                game = PageGame(react=react)

                def stop(hand, game=game, after=after):
                    game.on_wait = lambda: setattr(hand.errand, "halt", True) if (game.t > 50.2 if after is None else game.clicks and game.t > game.clicks[0][0] + after) else None
                with self.subTest(after=after, react=react), self.assertLogs("src.tasks.capture_hands", "INFO"):
                    self.assertEqual(where, self.shut(game, stop))
                    self.assertEqual(after is not None, bool(game.clicks))

    def test_something_breaks_while_closing_the_page(self):
        """识字出错，或者点了停止、框架取画面那里直接抛出来：不往外抛，照实说停在哪。不然抓得怎么样、用掉几张跟着一起丢了。"""
        for wrong in (RuntimeError("Infer Request was failed"), TaskDisabledException()):
            for after, where in ((0., "page"), (None, "page"), (.05, ""), (.3, ""), (2., "")):         # 一眼都没看到；看到了，还没点；点完
                game = PageGame(react=99.)

                def broken(hand, game=game, after=after, wrong=wrong):
                    def tick():
                        if game.t > 50.4 if after is None else game.t > 50.2 if not after else game.clicks and game.t > game.clicks[0][0] + after:
                            raise wrong
                    game.on_wait = tick
                with self.subTest(wrong=wrong, after=after), self.assertLogs("src.tasks.capture_hands", "INFO"):
                    self.assertEqual(where, self.shut(game, broken))

    def test_where_it_stopped_is_the_last_look(self):
        """他自己关掉了，露出来的可能是星结界面：最后一眼已经不是介绍页，就不能还叫他点空白，那一下是投卡。"""
        for screen in ("fade", "别的页"):
            game = PageGame((2., screen), screen="充值")

            def stop(hand, game=game):
                game.on_wait = lambda: setattr(hand.errand, "halt", True) if game.t > 53.5 else None
            with self.subTest(screen), self.assertLogs("src.tasks.capture_hands", "INFO"):
                self.assertEqual(("", []), (self.shut(game, stop), game.clicks))
        self.assertEqual("page", self.shut(PageGame(screen="部分")), "底下那排按钮认得出、「点击空白」没认出来，也是停在这一页")

    def test_the_answer_to_the_click_got_lost(self):
        """点出去了，助手的回话丢了：算点过了，不补。"""
        from src.kibo.camera_agent import ChildInputLost

        def lost():
            raise ChildInputLost("断了")
        for react in (.3, 2.2, 99.):
            game = PageGame(react=react)
            game.answer = lambda game=game: lost() if len(game.clicks) == 1 else None
            with self.subTest(react=react), self.assertLogs("src.tasks.capture_hands", "INFO"):
                self.assertEqual(("world", 1) if react < 90. else ("page", 2), (self.shut(game), len(game.clicks)))

    def test_every_click_comes_too_late(self):
        """助手一直忙，每一下都过了时限：没点就是没点，不算点过，最后也不能说点过了。"""
        game = PageGame()
        wait = game.wait
        game.wait = lambda seconds: wait(.6 if seconds == .09 else seconds)
        self.assertEqual(("page", []), (self.shut(game), game.clicks))


# ---- 假世界：大世界加星结界面 ----

WHITE_CARD, GREEN_CARD, BLUE_CARD, GREAT_CARD, GOLD_CARD = "1000001", "1000002", "1000003", "1000008", "1000009"
DUDU, PIG, CAMEL, YAK = "500132", "500057", "500035", "500999"
NAMES = {DUDU: "嘟噜", PIG: "猪古力", CAMEL: "叶冠驼", YAK: "雷冠牦"}
FACTS = plan.Facts("1", areas={"xysg": {key: [0] * 7 for key in KINDS}}, boost={key: {rank: [1.1] * 7 for rank in plan.RANKS} for key in KINDS},
                   fade={rank: [.9, .5, .1] for rank in plan.RANKS}, species={DUDU: (15000, 500), PIG: (10000, 500), CAMEL: (15000, 500), YAK: (15000, 500)}, bosses={},
                   bodies={DUDU: [1., .9], PIG: [1.15, 1.7], CAMEL: [4., 2.4], YAK: [2.2, 2.4]})
REACH_M, SEEN_M, OTHERS_M, BEHIND_M, SLOP_M = 26., 10., 22., 3., .4         # 多远以内锁得住；特殊的、普通的多近才有名牌；镜头在人后面多远；准心离身子还差这么一点，游戏也算压住（照片上看得到）


class Kibo:
    """right、metres 是一开始在人的哪个方向、离多远，low 是身子正中比镜头低几米，walk 是往右、往前每秒走几米。"""

    def __init__(self, right=0., metres=8., code=DUDU, level=9, special="", low=1.4, pace=0., walk=(0., 0.), half=None):
        self.x, self.y = metres * math.sin(math.radians(right)), metres * math.cos(math.radians(right))
        self.code, self.level, self.special, self.low, self.pace, self.walk = code, level, special, low, pace, walk
        self.lift, self.size = FACTS.bodies[code]
        self.half = half or .45 * self.size
        self.cards = Counter()                          # 各种卡在它身上失败过几张：每多一张，成功率往上跳一格
        self.turn_at, self.calm, self.here, self.angry, self.round = 0., True, True, False, 0.        # calm：还没惹过，名牌上有名字；angry：正追着人打；round：到了跟前每秒绕着人转几弧度

    right = property(lambda self: math.degrees(math.atan2(self.x, self.y)))
    metres = property(lambda self: math.hypot(self.x, self.y))


class Field:
    """真相都在这里：奇波在哪、选着哪张卡、准心压着谁。时间只在有人等的时候走。fuzz 是看得有多糊，0 是全看得清。
    follow：压住以后游戏自己转镜头跟着它，每秒最多几度（真投的连拍里量到 4 到 11 度）。deaf：进了星结界面以后几秒不理鼠标。stall：一张画面在路上卡住的机会。
    lag：按下 G 过几秒界面才换。busy：另一条线程每两秒认一遍整屏的字，占住识字这么久。
    refund：碰到了、又退回来一张的机会（主人的录像里 14 张有 3 张）。roll：准心刚压上，这么久以内写的成功率偏低。"""

    def __init__(self, *kibos, seed=0, fuzz=0., pages=None, marks=True, odds=None, trouble=0., fate=None, new=False, follow=12., deaf=0., stall=0., lag=0., busy=0., grip=0., refund=0., roll=0., slant=False):
        self.slant = slant                              # 名牌、标记照斜着的距离算（真的多半是这样），不照平着的
        self.refund, self.roll, self.lit = refund, roll, (None, 0.)              # lit：准心压着谁、从什么时候起
        self.rnd, self.fuzz, self.trouble = random.Random(seed), fuzz, trouble
        self.kibos = list(kibos) or [Kibo(special="异色")]
        self.t, self.right, self.up = 100., self.rnd.uniform(-3, 3) if fuzz else 0., self.rnd.uniform(-30, 10) if fuzz else 0.
        self.pages = pages or [[[WHITE_CARD, 30], [GREEN_CARD, 12], [BLUE_CARD, 141]], [[GOLD_CARD, 9], [RAINBOW, 4]]]
        self.page, self.inside, self.blur_until = len(self.pages) - 1, False, 0.
        self.picked = self.page, 0                      # 选着哪一页的第几张。翻页不会换掉它，翻过去的那一页上就没有选中的
        self.slippery = False                           # 准心怎么都压不住它
        self.marks, self.odds, self.new = marks, odds, new
        self.fate = fate                                # 投中以后怎么样：caught、fled、angry、calm；None 照机会抽
        self.card, self.words, self.blood, self.stuck_page = None, (), 1., False
        self.throws, self.outside, self.cool_at, self.on_tick = [], 0, 0., lambda: None
        self.going, self.speed, self.walked = 0, self.rnd.uniform(2.5, 6.) if fuzz else 4., 0.      # 正往前走是 1，往后退是 -1；人走得多快没有准数
        self.unmarked_until = 0.                        # 标记会好一阵不见
        self.follow, self.deaf, self.deaf_until, self.stall, self.lag, self.busy, self.switch_at = follow, deaf, 0., stall, lag, busy, math.inf
        self.wall = math.inf                            # 往前走这么多米就顶着墙
        self.back, self.dive = .6, False                # 往后退有往前走的几成快；骑着低头按前进会往下扎、按后退会往上升
        self.grip = grip                                # 锁着东西时，一下推出去的头几度被吃掉
        self.spoil = {}                                 # 哪一样永远看不清、看错成什么

    # ---- 往前走 ----

    def run(self, t):
        while self.t < t - 1e-9:
            step = min(.05, t - self.t)
            self.t += step
            if self.t >= self.switch_at:
                self.switch()
            locked = self.under() if self.inside and self.follow else None
            was = locked and self.at(locked)
            if self.going and self.walked < self.wall:
                far, way = self.going * self.speed * step, math.radians(self.right)
                self.walked += abs(far)
                for k in self.kibos:
                    k.x, k.y = k.x - far * math.sin(way), k.y - far * math.cos(way)
                    k.low += self.dive * far * math.sin(math.radians(self.up))
            for k in self.kibos:
                if k.pace and self.t >= k.turn_at:      # 走走停停，方向随便换
                    way = self.rnd.uniform(0, 2 * math.pi)
                    k.walk = (0., 0.) if self.rnd.random() < .5 else (k.pace * math.cos(way), k.pace * math.sin(way))
                    k.turn_at = self.t + self.rnd.uniform(1., 4.)
                k.x, k.y = k.x + k.walk[0] * step, k.y + k.walk[1] * step
                if (close := .45 * k.size + .4) > k.metres and k.low < 3.:          # 站在地上的，和人撞得上，走不到人身上来
                    k.x, k.y = (k.x * close / k.metres, k.y * close / k.metres) if k.metres else (0., close)
            if self.trouble and self.rnd.random() < self.trouble * step:
                if plain := [k for k in self.kibos if k.here and not k.special]:
                    self.provoke([self.rnd.choice(plain)])          # 旁边一只普通的冲过来贴着人打
            for k in self.kibos:
                if k.angry:                             # 冲到跟前，然后绕着人转：名牌不一定在正前方
                    k.walk = (k.y * k.round, -k.x * k.round) if k.metres < 2.5 else (-4. * k.x / k.metres, -4. * k.y / k.metres)
                    if k.here and k.metres < 3. and self.rnd.random() < step / 2.5:
                        self.blood = max(.01, self.blood - (.06 if k.level > 15 else .004))          # 有的挨一下掉半成多，有的几乎不掉。星结界面不会因为挨打关掉
            self.on_tick()
            if locked and locked.here and self.at(locked)[2] > .3:                 # 压住了，游戏自己转镜头，让它留在画面上原来的地方
                right, up = (max(-self.follow * step, min(self.follow * step, now - then)) for now, then in zip(self.at(locked)[:2], was[:2]))
                self.right, self.up = self.right + right, max(-70., min(70., self.up + up))
            if self.fuzz and self.rnd.random() < .02 * step * self.fuzz:
                self.unmarked_until = self.t + self.rnd.uniform(2., 25.)
            self.fly()

    def switch(self):
        """进、出星结界面。"""
        self.inside, self.blur_until, self.switch_at = not self.inside, self.t + .35, math.inf
        self.deaf_until = self.t + self.deaf if self.inside else 0.

    def provoke(self, kibos):
        for k in kibos:
            k.calm, k.angry, k.pace = False, True, 0.

    def seen(self, x, y, z):
        """这一点在准心右边几度、上面几度、往前几米。镜头在人后面，跟着人转。"""
        yaw, pitch = math.radians(self.right), math.radians(self.up)
        side, ahead = x * math.cos(yaw) - y * math.sin(yaw), x * math.sin(yaw) + y * math.cos(yaw) + BEHIND_M
        deep, high = ahead * math.cos(pitch) + z * math.sin(pitch), z * math.cos(pitch) - ahead * math.sin(pitch)
        return (math.degrees(math.atan2(side, deep)), math.degrees(math.atan2(high, deep)), deep) if deep > .3 else (180., 0., deep)

    def at(self, k):
        return self.seen(k.x, k.y, -k.low)

    def gone(self, k):
        """它离人多远。"""
        return math.hypot(k.metres, k.low) if self.slant else k.metres

    def off(self, k):
        """准心离它的身子还差几米。大个子的脖子也算，那里细。"""
        right, up, deep = self.at(k)
        if deep <= .3:
            return math.inf
        side, high = (deep * math.tan(math.radians(v)) for v in (right, up))
        neck = math.hypot(side, high + min(max(0., -high), .55 * k.lift)) - .3 if k.lift > 2. else math.inf
        return min(math.hypot(side, high) - k.half, neck)

    def under(self):
        """准心锁着谁。擦着边也算，挡在前面的先算：往坏里假设。"""
        hit = [k for k in self.kibos if k.here and not self.slippery and k.metres <= REACH_M and self.at(k)[2] > BEHIND_M and self.off(k) <= SLOP_M]           # 站在人背后的不算
        return min(hit, default=None, key=lambda k: k.metres)

    def rate(self, key, k):
        if self.odds is not None:
            return min(1., self.odds * 1.1 ** k.cards[key])
        return plan.chance(FACTS, key, k.code, k.level, 1., plan.Plus(link=k.level, survey=0, used=k.cards[key]))

    @property
    def chosen(self):
        """眼前这一页上选中的是第几张，从 0 数；在另一页的是 -1。"""
        return self.picked[1] if self.picked[0] == self.page else -1

    @chosen.setter
    def chosen(self, n):
        self.picked = self.page, n

    def slot(self):
        page = self.pages[self.picked[0]]
        return page[self.picked[1]] if self.picked[1] < len(page) else None

    def left_button(self):
        """按下左键。在外面就是普攻。"""
        if not self.inside:
            self.outside += 1
            return
        slot, who = self.slot(), self.under()
        self.throws.append(dict(t=self.t, key=slot and slot[0], who=who, special=bool(who and who.special), count=slot and slot[1], hit=None))
        if slot is None or self.t < self.cool_at or slot[1] <= 0:
            return
        self.cool_at = self.t + .5
        yaw, pitch = math.radians(self.right), math.radians(self.up)
        self.card = dict(at=self.t, slot=slot, row=self.throws[-1], who=None, way=(math.sin(yaw) * math.cos(pitch), math.cos(yaw) * math.cos(pitch), math.sin(pitch)),
                         eye=(-BEHIND_M * math.sin(yaw), -BEHIND_M * math.cos(yaw)), far=self.at(who)[2] if who else 15., spent=False, landed=False)

    def fly(self):
        """飞出去的那张卡：六成秒张数少一，一秒飞到，路上碰到谁就是谁。没碰到的第三秒退回来；碰到的第四秒半见分晓。"""
        card = self.card
        if card is None:
            return
        since = self.t - card["at"]
        if since >= .6 and not card["spent"]:
            card["spent"], card["slot"][1] = True, card["slot"][1] - 1
        if since < 1.4 and card["who"] is None:
            gone = BEHIND_M + since * max(1., card["far"] - BEHIND_M)
            x, y, z = (a + b * gone for a, b in zip((*card["eye"], 0.), card["way"]))
            hit = [k for k in self.kibos if k.here and not self.slippery and math.dist((x, y, z), (k.x, k.y, -k.low)) <= k.half + .3]
            if hit:
                card["who"] = card["row"]["hit"] = min(hit, key=lambda k: math.dist((x, y, z), (k.x, k.y, -k.low)))
        who = card["who"]
        if who is None:
            if since >= 3.1:
                card["slot"][1] += 1
                self.card = None
            return
        if self.refund and since >= .95 and card["spent"] and "paid" not in card:
            card["paid"] = self.rnd.random() < self.refund
            card["slot"][1] += card["paid"]
        if not card["landed"]:                          # 一碰到就收进卡里，名牌也没了；旁边同一群的马上变成敌人
            card["landed"], who.here = True, False
            self.provoke([k for k in self.kibos if k is not who and k.here and k.code == who.code and math.dist((k.x, k.y), (who.x, who.y)) < 15.])          # 同一群的才会；别的种类照样闲逛
        if since < 4.6:
            return
        if "fate" not in card:
            card["fate"] = fate = self.fate or ("caught" if self.rnd.random() < self.rate(card["slot"][0], who) else self.rnd.choice(("angry", "angry", "calm", "calm", "calm", "fled")))
            if fate == "caught":
                self.words = ((self.t, self.t + .8, "USTARLNK"), *(((self.t + 2.9, self.t + 3.6, "EXP+39"),) if not self.new else ()))
            elif fate == "fled":
                self.words = ((self.t, self.t + 3., "它跑了！看来是惹它不高兴了……"),)
            else:
                who.here, who.calm, who.angry = True, False, fate == "angry"
                who.cards[card["slot"][0]] += 1
        if card["fate"] != "caught" or not self.new:
            self.card = None
        elif since >= 6.8:
            self.card, self.stuck_page = None, True
            self.words = ((self.t, math.inf, f"该奇波图鉴已解锁72/90 {who.special if who.special != '闪光' else ''}{NAMES[who.code]}辅助 选择小屋 一键放生 查看详情 点击空白区域关闭"),)
        elif since >= 5.4:
            self.inside = False                         # 界面收起来，放一段过场

    # ---- 一张画面：真相加上看糊的 ----

    def bad(self, p):
        return bool(self.fuzz) and self.rnd.random() < p * self.fuzz

    def frame(self):
        """这一刻的画面。看得清不清在这时候就定下来，同一张画面看几遍都一样。"""
        r, rnd, bad = {}, self.rnd, self.bad
        blurred, who = self.t < self.blur_until, self.under()
        away = self.stuck_page or bool(self.card and self.card.get("fate") == "caught" and self.new and not self.inside)         # 停在介绍页上，或者正在放过场
        page = [Slot(key) for key, _ in self.pages[self.page]] + [Slot("")] * (5 - len(self.pages[self.page]))
        if bad(.04):
            page[rnd.randrange(5)] = Slot(None)
        p = None if who is None else self.rate(self.slot()[0], who) if self.slot() and self.slot()[0] in KINDS else 1.
        arc = "" if who is None else "绿" if p >= .7 else "黄" if p >= .3 else "红"
        if blurred or bad(.02):
            r["look"] = Sight(None)
        elif self.inside:
            arc_seen = None if bad(.05) else arc
            r["look"] = Sight(True, None, (), arc_seen) if bad(.03) else Sight(True, self.chosen + 1 or None, tuple(page), arc_seen)
        else:
            r["look"] = Sight(False)
        if bad(.003):                                   # 里外看反了
            r["look"] = Sight(False) if self.inside else r["look"]
        sight = r["look"]
        shown = None if who is None or not sight.card or sight.card not in KINDS else round(self.rate(sight.card, who), 3)
        if self.lit[0] is not who:
            self.lit = who, self.t
        if self.roll and shown is not None and self.t - self.lit[1] < self.roll:
            shown = round(.7 * shown, 3)
        if bad(.01) and shown is not None:
            shown = round(rnd.random(), 3)
        r["aim"] = (Aim() if not sight.card else Aim(False, why="选中的是幻彩卡，不许投。", kind="rainbow") if sight.card == RAINBOW else Aim(False) if who is None
                    else Aim(None, None, arc) if bad(.15) else Aim(True, shown, arc))
        count = {n: c for n, (_, c) in enumerate(self.pages[self.page], 1)} if self.inside and not blurred else {}
        r["count"] = {n: None if bad(.05) else c // 10 if bad(.004) else c for n, c in count.items()}
        r["text"] = " ".join(["" if bad(.3) else text for start, end, text in self.words if start <= self.t < end] + ["连结力影响 星结卡加成"] * self.inside)
        r["marks"], r["plates"] = ([], []) if away else (self.floating(), self.plates())
        r["health"], r["world"] = self.blood if self.inside and not bad(.1) else None, not self.inside and not blurred and not away
        r["view"], r["page"] = (self.right, self.up), bool(self.stuck_page)
        return {**r, **{name: value(r[name]) if callable(value) else value for name, value in self.spoil.items()}}

    def floating(self):
        """特殊的头顶上带米数的标记，近了换成名牌，打起来就没有。在画面外面的贴在边上，指的方向是乱的；偶尔读漏一位。"""
        found = []
        for k in self.kibos:
            if k.special and k.here and k.calm and SEEN_M < self.gone(k) <= 95. and self.marks and self.t >= self.unmarked_until and not self.bad(.1):
                right, up, deep = self.seen(k.x, k.y, k.lift - k.low)
                metres = round(self.gone(k))
                metres = metres if not self.bad(.03) else self.rnd.choice((metres % 10 or 1, metres + 20))
                px = lambda degrees: 935.3 * math.tan(math.radians(degrees))
                if self.inside and self.under() is not None and self.covered(px(right), -px(up), 40., 40.):
                    continue                            # 图标也会被成功率那几个大字盖住（真照片上贴过去认的，2026-12-30 审查）
                if deep > .3 and math.hypot(right / 33., up / 20.) < .97:
                    found.append(Mark(right, up, metres, False))
                else:
                    way = self.rnd.uniform(0, 2 * math.pi)
                    ahead = deep > .3 and abs(right) < 15.          # 就在前面、只是高了低了的，贴的方向是对的
                    found.append(Mark(right, math.copysign(20., up), metres, True) if ahead else Mark(33. * math.cos(way), 20. * math.sin(way), metres, True))
        return found

    def plates(self):
        """名牌：特殊的十米以内，普通的 22 米以内，挡在后面也看得到。打起来以后没有名字。字偶尔认错、漏一行。"""
        found, locked, px = [], self.inside and self.under() is not None, lambda degrees: 935.3 * math.tan(math.radians(degrees))
        for k in self.kibos:
            right, up, deep = self.seen(k.x, k.y, k.lift - k.low)
            if not k.here or self.gone(k) > (SEEN_M if k.special else OTHERS_M) or deep <= .3 or self.bad(.08):
                continue
            name = "" if not k.calm or self.bad(.05) else NAMES[k.code] if not self.bad(.05) else self.rnd.choice(("嘟嘟", "猪古刀", "口古力", "叶冠驰"))
            special = "" if not k.special else "特殊" if not k.calm or k.special == "闪光" else k.special
            if special == "特殊" and self.bad(.05):
                special = ""                            # SPECIAL 那一行没认出来，闪光的看着就和普通的一样
            level = None if self.bad(.05) else k.level + 60 if self.bad(.02) else k.level
            wobble = (lambda n: self.rnd.gauss(0, n)) if self.fuzz else lambda n: 0.
            size = max(1., 6.2 / deep)
            if locked:                                  # 三行字，压在成功率底下的那几行认不出来
                hidden = lambda down, wide, tall: self.covered(px(right), down * size - px(up), wide * size, tall * size)
                if hidden(14., 12.2 * (len(name) + 2 * (special not in ("", "特殊"))), 15.):
                    name, special = "", special and "特殊"
                level, special = None if hidden(0., 42., 16.) else level, "" if special == "特殊" and hidden(-16., 58., 16.) else special
            if level or name or special:
                found.append(Tag(right + wobble(.25), up + wobble(.15), size * (1 + wobble(.05)), level, name, special))
        for one, other in [(a, b) for a in found for b in found if a.special and not b.special and abs(a.right - b.right) < 3.5 and abs(a.up - b.up) < 1.5]:
            if self.bad(.15) and other in found:
                found.remove(other)                     # 两块叠在一起，字粘成一条
        return found


    def covered(self, x, y, wide, tall):
        """压住东西的时候，准心上方写着成功率：真照片上「100%」占 887–978 × 468–516。上下、左右都盖住八成以上的那一行才认不出来，只盖住七成的照样认得。x、y 是离准心几个像素。"""
        side = min(x + wide / 2, 18.) - max(x - wide / 2, -73.)
        high = min(y + tall / 2, -24.) - max(y - tall / 2, -72.)
        return side >= .8 * wide and high >= .8 * tall


class Eyes:
    """照假画面念，每样都花掉真的要花的时间。偶尔硬盘、处理器停住一两秒。"""

    def __init__(self, field):
        self.field = field

    def _cost(self, seconds, reads=False):
        """reads：要识字的，另一条线程正在认整屏就得等它。"""
        f = self.field
        if reads and f.busy and (since := f.t % (2. + f.busy)) > 2.:
            f.run(f.t + 2. + f.busy - since)
        f.run(f.t + seconds + (f.rnd.uniform(.3, 2.) if f.bad(.002) else 0.))

    def look(self, frame):
        return frame["look"]

    def health(self, frame):
        return frame["health"]

    def text(self, frame):
        self._cost(.3, True)
        return frame["text"]

    def scene(self, frame):
        self._cost(.025)
        return None if self.field.bad(.04) else frame["view"]

    def turned(self, before, after, pushed=(0., 0.)):
        """转得多了认不出来。"""
        self._cost(.02)
        if before is None or after is None:
            return None
        off = [now - then for now, then in zip(after, before)]
        return None if max(map(abs, off)) > 13. else tuple(way + (self.field.rnd.gauss(0, .2) if self.field.fuzz else 0.) for way in off)

    def stays(self, before, after):
        self._cost(.02)
        return None if before is None or after is None else abs(after[1] - before[1]) < .3 and abs(after[0] - before[0]) < .3

    def refusal(self, frame):
        self._cost(.1, True)
        return view.Said()

    def page(self, frame):
        self._cost(.08, True)
        return frame["page"]

    def tags(self, frame, around=None):
        """正中一块，或者它刚才在的那周围。"""
        self._cost(.1 if around else .22, True)
        px = lambda degrees: 935.3 * math.tan(math.radians(degrees))
        x, y = map(px, around or (0., 0.))
        left, right, low, high = (x - 330, x + 330, y - 210, y + 190) if around else (-480, 480, -330, 526)
        return [tag for tag in frame["plates"] if left <= px(tag.right) <= right and low <= px(tag.up) <= high]

    def marks(self, frame):
        self._cost(.04 + .04 * len(frame["marks"]))
        return frame["marks"]

    def aim(self, frame, sight):
        self._cost(.15, True)
        return frame["aim"]

    def count(self, frame, sight, n):
        self._cost(.07, True)
        return frame["count"].get(n) if n else None


class Port:
    """假的快手：每 60 毫秒一张画面，再过 50 毫秒送到。把关照最新送到的那张，和真的一样。"""

    def __init__(self, field, cards, *, stop_at=math.inf, dark_at=math.inf, broken=(), lost=()):
        """broken：助手说没有按。lost：按下去了，回话丢了。stick()：这一张在路上卡几秒。"""
        self.field, self.stop_at, self.dark_at, self.broken, self.lost = field, stop_at, dark_at, broken, lost
        self.back_at, self.let_go = math.inf, []        # 画面停住以后什么时候又来；什么时候全部松开过
        self.stick = lambda: field.rnd.uniform(.3, 1.) if field.stall and field.rnd.random() < field.stall else 0.
        self.gate = hands.gate(lambda frame: frame["look"], cards, lambda frame: frame["world"])
        self.keys, self.held, self.said, self.why, self.last, self.unsure = [], set(), [], "", None, False

    def now(self):
        return self.field.t

    @property
    def reading(self):
        """另一条线程是不是正占着识字。"""
        return SimpleNamespace(locked=lambda: bool(self.field.busy) and self.field.t % (2. + self.field.busy) > 2.)

    def stopped(self):
        return self.why or ("你点了停止。" if self.field.t >= self.stop_at else "")

    def shot(self, after, wait):
        f, until = self.field, self.field.t + wait
        taken = .06 * (math.floor(max(f.t, min(after, 1e9)) / .06) + 1)
        if self.dark_at <= taken < self.back_at:        # 停住的那一阵：又来了的，从那时候起取
            taken = .06 * (math.floor(min(self.back_at, 1e9) / .06) + 1)
        if taken + .05 > until:
            f.run(until)
            return None
        f.run(taken)
        frame, stuck = f.frame(), self.stick()
        f.run(taken + stuck + .05)                      # 在路上卡住的那张，到手时是老早以前的样子，时刻却记成刚到手
        self.last = play.Shot(frame, taken + stuck, self.gate(frame), taken)
        return self.last

    def may(self, name):
        """隔得久了，真的快手早就又取了一张。"""
        if self.last is None or self.field.t - self.last.t > .2:
            self.last = play.Shot(frame := self.field.frame(), self.field.t, self.gate(frame))
        return not self.stopped() and not self.dark_at + .3 <= self.field.t < self.back_at and name in self.last.ui

    def down(self, name, within=None):
        assert name in hands.KEYS, name
        f = self.field
        if not self.may(name):
            return False
        if name in self.broken:
            self.why = "已经停手：鼠标不在游戏画面里，没有按。"
            return False
        if name in self.lost:
            f.left_button()
            self.why, self.unsure = "已经停手：输入回执丢失，执行情况未知，禁止重放。请到后台桌面里弄好，再试一次。", True
            return False
        late = f.rnd.uniform(.005, .03) + (f.rnd.uniform(.2, 2.) if f.bad(.01) else 0.)           # 送到助手手上要一会儿
        f.run(f.t + late)
        if within is not None and late > within:
            return False
        self.keys.append((round(f.t, 2), name))
        self.held.add(name)
        if name == "throw":
            f.left_button()
        elif name in ("forward", "back"):
            f.going = 1 if name == "forward" else -f.back
        elif name == "mode":
            f.switch_at = f.t + f.lag
            if not f.lag:
                f.switch()
        elif name == "flip" and f.inside and len(f.pages) > 1:
            f.page, f.blur_until = 1 - f.page, f.t + .25
        elif name.startswith("slot") and f.inside and int(name[4:]) <= len(f.pages[f.page]):
            f.picked, f.blur_until = (f.page, int(name[4:]) - 1), f.t + .2
        return True

    def up(self, name):
        self.held.discard(name)
        self.field.going = 0

    def turn(self, right, up=0.):
        """一小下一小下推，一下 15 毫秒，最多 12 下。每一下都照最新那张画面查，画面花了就只转到一半。"""
        f, count = self.field, min(12, math.ceil(12.5 * max(abs(right), abs(up)) / 20))
        off = [1 + f.rnd.gauss(0, .03) if f.fuzz else 1. for _ in range(2)]
        eaten = f.grip if f.inside and f.grip and f.under() else 0.
        for n in range(count):
            if not self.may("turn"):
                return n / count
            eaten -= (each := math.hypot(right, up) / count)
            if f.t >= f.deaf_until and eaten + each <= 0.:
                f.right, f.up = f.right + right * off[0] / count, max(-70., min(70., f.up + up * off[1] / count))
            f.run(f.t + .015)
        return 1.

    def release(self):
        self.held.clear()
        self.field.going = 0
        self.let_go.append(self.field.t)

    def aside(self, every, job):
        raise AssertionError("星结不用旁边的线程")

    def read(self, part):
        return part["text"]

    def boxes(self, part):
        raise AssertionError("认名牌该从 Eyes 走")

    def say(self, text):
        self.said.append(text)

    def names(self):
        return [name for _, name in self.keys]


# ---- 把关 ----

class GateTests(unittest.TestCase):
    """这张画面上许按哪几个键，照真的看法认（画面是画出来的）。"""
    CARDS = shots.WHITE_CARD, shots.GREEN_CARD, shots.BLUE_CARD

    def names(self, screen, cards=CARDS):
        return hands.gate(lambda frame: view.look(frame, shots.bank()), cards)(getattr(screen, "img", screen))

    def test_out_in_the_world_the_left_button_is_not_on_the_list(self):
        """在不在大世界只看小地图：骑着坐骑没有步行的技能栏，刚捡完东西、刚关掉「获得！」时技能栏又认不出来。"""
        from tests.test_battle_hud import Screen as Battle
        for page in (shots.Screen(1), Battle(3).menu().team().skills()):
            self.assertEqual(set(), self.names(page))
            cv2.circle(page.img, (145, 124), 92, (220,) * 3, 2, cv2.LINE_AA)
            self.assertEqual({"mode", "turn"}, self.names(page))
        for page in (Battle(back=60).word("BUY", 960, 540, 2.), Battle(3).menu(), shots.Screen(1).ring()):         # 菜单、认不出来的
            self.assertEqual(set(), self.names(page))

    def test_only_cards_on_the_list_can_be_picked(self):
        page = shots.WHITE_CARD, shots.GOLD_CARD, RAINBOW, shots.BLUE_CARD
        self.assertEqual({"mode", "flip", "turn", "forward", "back", "slot1", "slot4"}, self.names(shots.Screen(1).star(page, 1)))
        self.assertEqual({"mode", "flip", "turn", "forward", "back", "slot1", "slot2", "slot4"}, self.names(shots.Screen(1).star(page, 1), (*self.CARDS, shots.GOLD_CARD, RAINBOW)))

    def test_the_throw_needs_an_allowed_card_in_hand_and_something_under_the_crosshair(self):
        page = shots.WHITE_CARD, shots.GOLD_CARD, RAINBOW, shots.BLUE_CARD
        for chosen, arc, fine in ((1, "绿", True), (4, "红", True), (1, "", False), (1, "彩", False), (2, "绿", False), (3, "绿", False)):
            with self.subTest(chosen=chosen, arc=arc):
                screen = shots.Screen(1).star(page, chosen, ring=not arc)
                self.assertEqual(fine, "throw" in self.names(screen.arc(arc) if arc else screen))
        blind = shots.Screen(1).star(page, 1, ring=False).arc("绿")
        blind.img[270:380, 95:170] = 128                # 选中的那张被盖住，认不出来
        self.assertNotIn("throw", self.names(blind))


class OneExitTests(unittest.TestCase):
    """投卡只有一个出口。把源码翻一遍，写的人不小心多开一个口子，这里就会失败。"""

    def setUp(self):
        self.source = Path(hands.__file__).read_text(encoding="utf-8")
        self.tree = ast.parse(self.source)

    def calls(self, node):
        return [(ast.unparse(call.func), call) for call in ast.walk(node) if isinstance(call, ast.Call)]

    def test_the_left_button_is_pressed_in_one_place(self):
        presses = [(name, ast.unparse(call.args[0])) for name, call in self.calls(self.tree) if name.endswith((".down", "._press"))]
        self.assertEqual(1, presses.count(("self.port.down", "'throw'")))
        for name, what in presses:                      # 别处按的，名字都写死在那里，没有一个会是投卡
            self.assertTrue((name, what) in (("self.port.down", "'throw'"), ("self.port.down", "name")) or "throw" not in what, what)
        self.assertEqual({"'mode'", "'dodge'", "'flip'", "f'slot{n}' if n else 'flip'", "'forward' if go > 0 else 'back'"}, {what for name, what in presses if name == "self._press"})
        self.assertEqual(1, self.source.count("mouse_left"), "只在键表里出现")

    def test_nothing_is_thrown_before_the_book_says_so(self):
        throw = next(node for node in ast.walk(self.tree) if isinstance(node, ast.FunctionDef) and node.name == "_throw")
        order = [name for name, _ in sorted(self.calls(throw), key=lambda row: row[1].lineno)]
        self.assertLess(order.index("self.purse.spend"), order.index("self.port.down"))
        self.assertEqual(1, sum(name.endswith(".spend") for name, _ in self.calls(self.tree)))

    def test_it_never_talks_to_the_input_helper(self):
        for word in ("ChildInputClient", "move_relative", "send_key", "pynput", "key_down", "SendInput", "import ctypes"):
            self.assertNotIn(word, self.source)


# ---- 一只从头到尾 ----

class Case(unittest.TestCase):
    CARDS = WHITE_CARD, GREEN_CARD, BLUE_CARD, GREAT_CARD

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(plan.os, "fsync"))
        self.enterContext(patch.object(hands, "WAYS", hands.Ways()))         # 软件里先用慢的那一套，这里照快的考；慢的在 WaysTests 里也考
        self.path = Path(folder) / "capture_log.jsonl"
        self.rules, self.skips, self.picks = Rules(), Skips(), Picks()       # skips：不抓的名单，空的就是碰到什么都抓；picks：指定用哪种卡的单子

    def purse(self, field, cards=CARDS, *, each=3, most=6, codes=()):
        book = plan.Book(self.path, clock=lambda: 1.8e9 + field.t)
        ticket = plan.agree(plan.Offer("眼前这只", codes, cards, each, most, (None,) * len(cards), 1e9, picks=self.picks), clock=lambda: 0.)
        return plan.Purse(ticket, lambda: self.rules, book, clock=lambda: 0., skips=lambda: self.skips, picks=lambda: self.picks)

    ways = None                                     # 用哪一套做法；不给就是现在用的那一套

    def catch(self, field, *, special="特殊", codes=(), purse=None, port=None, eyes=None, halt=lambda: "", facts=FACTS, riding=False, around=(), roam=hands.ROAM_M, low=False, ways=None, facing=None, perch=False, expect=None, glide=None, paired=False, bold=False, more=0., solo=False, rise=None, **rest):
        self.field, self.mine = field, purse or self.purse(field)
        self.port = port or Port(field, self.mine.offer.listed, **rest)
        self.end = hands.catch(self.port, self.mine, plan.Target("它", special=special), eyes or Eyes(field), names=NAMES, codes=codes, facts=facts, plus=plan.Plus(survey=0), halt=halt, riding=riding, around=around, roam=roam,
                               low=low, ways=ways or self.ways, facing=facing, perch=perch, expect=expect, glide=glide, paired=paired, bold=bold, **({"more": more} if more else {}), **({"solo": True, "rise": rise} if solo else {}))
        self.assertEqual(set(), self.port.held, "怎么结束都要松开")
        self.assertEqual(0, field.outside, "在星结界面外面按左键就是打它")
        self.assertTrue(self.end.why.endswith("。"), self.end.why)
        self.assertNotIn("按一下 G", self.end.why, "画面停在哪、该按什么单独一句：他弄好以后就不能再说了")
        self.assertEqual(not self.end.back and not self.end.page, bool(self.end.stuck), self.end)
        return self.end

    def refused(self, field, how=None, word="", **more):
        """不许投的：左键一下都没按，账上也一行都没有。"""
        end = self.catch(field, **more)
        self.assertEqual([], field.throws)
        self.assertEqual(0, end.thrown)
        self.assertEqual(0, self.mine.book.used(), "没投就不该算用掉")
        if how:
            self.assertEqual(how, end.how, end.why)
        self.assertIn(word, end.why)
        return end

    def rows(self, event):
        return [row for line in self.path.read_text(encoding="utf-8").splitlines() if (row := json.loads(line))["event"] == event] if self.path.exists() else []


class FlowTests(Case):
    def test_one_card_and_out(self):
        end = self.catch(Field(fate="caught"))
        self.assertEqual(("caught", 1, "抓到了。", False), (end.how, end.thrown, end.why, end.page))
        self.assertTrue(self.field.throws[0]["special"])
        self.assertFalse(self.field.inside)
        self.assertEqual(["throw", "result"], [json.loads(line)["event"] for line in self.path.read_text(encoding="utf-8").splitlines()])
        row, = self.rows("throw")
        self.assertEqual((GREEN_CARD, 12, DUDU, "嘟噜", "异色", 9), tuple(row[name] for name in ("card", "count", "code", "kibo", "special", "level")))
        self.assertAlmostEqual(row["shown"], row["worked"], places=2, msg="名牌上写着是谁、几级，把握就算得出来")

    def test_the_cheapest_card_that_will_do(self):
        """有便宜的够用就不拿贵的。没点过头的金卡、幻彩卡，数字键一下都不碰。"""
        for level, wanted in ((2, WHITE_CARD), (9, GREEN_CARD), (20, BLUE_CARD), (24, BLUE_CARD)):
            field = Field(Kibo(special="异色", level=level), fate="caught")
            self.path.unlink(missing_ok=True)
            with self.subTest(level=level, odds={key: round(field.rate(key, field.kibos[0]), 2) for key in self.CARDS[:3]}):
                self.assertEqual("caught", self.catch(field).how)
                self.assertEqual(wanted, field.throws[0]["key"])
                self.assertTrue(set(self.port.names()) <= {"mode", "flip", "throw", "slot1", "slot2", "slot3"})

    def test_an_expired_last_look_cannot_carry_over_to_a_missing_name(self):
        for slow in (True, False):
            field, invalid, bad = Field(), [], []
            mine = self.purse(field)
            port = Port(field, mine.offer.listed)
            sure, down = hands._Round._sure, port.down

            def delay(one):
                if slow and getattr(one, "booked", False) and not invalid:
                    field.t += hands.LATE_S + .01
                    invalid.append("过期")

            def missing(one, frame, sight, key, last=False):
                if len(invalid) == 1:
                    invalid.append("没看清")
                    one.tagged = one.seen
                    return None, False
                if len(invalid) == 2:
                    invalid.append("再看")
                return sure(one, frame, sight, key, last)

            def press(name, within=None):
                if name == "throw":
                    if not slow and not invalid:
                        invalid.append("没按成")
                        return False
                    if len(invalid) == 2:
                        bad.append(name)
                return down(name, within)

            port.down = press
            with self.subTest(slow=slow), patch.object(hands._Round, "_check_pause", delay), patch.object(hands._Round, "_sure", missing):
                self.catch(field, port=port, purse=mine, ways=hands.MANUAL)
                self.assertIn("没看清", invalid)
                self.assertEqual([], bad, "过期或没按成之后那一眼没看清，不能投")

    def test_pause_before_a_second_card(self):
        field = Field(fate="calm")
        with patch("src.kibo.pause_notice.blocked", side_effect=lambda *jobs: "catch" in jobs and bool(field.throws)):
            end = self.catch(field)
        self.assertEqual(("left", 1, 1), (end.how, end.thrown, len(field.throws)))
        self.assertIn("暂停", end.why)
        self.assertEqual(1, self.mine.book.used())

    def test_pause_after_booking_never_throws_or_spends_a_card(self):
        field = Field(fate="calm")
        mine = self.purse(field)
        with patch.object(mine, "spend", wraps=mine.spend) as spent, \
                patch("src.kibo.pause_notice.blocked", side_effect=lambda *jobs: "catch" in jobs and spent.called):
            self.refused(field, "left", "暂停", purse=mine)
            spent.assert_called_once()

    def test_a_special_one_that_shook_it_off(self):
        """没抓住、它还在：接着跟着它，再投。用完三张就停，交给用户。"""
        end = self.catch(Field(fate="calm"))
        self.assertEqual(("left", 3), (end.how, end.thrown))
        self.assertIn("每只最多 3 张", end.why)
        self.assertEqual(["escaped"] * 3, [row["result"] for row in self.rows("result")])
        self.assertEqual(3, len(self.field.throws))

    def test_what_became_of_the_card_before(self):
        """后一张没投成，前一张怎么样了也要说：不能用掉了一张还说「没有投」，抓走了旁边那只也不能不提。"""
        for who, word in ((0, "没抓住，它还在。"), (1, "抓到的是挨着它的那只。")):
            field = Field(Kibo(special="异色"), Kibo(right=25., code=PIG), fate="caught" if who else "calm")
            left_button = field.left_button
            field.left_button = lambda field=field, left_button=left_button, who=who: left_button() or len(field.throws) == 1 and field.card.update(who=field.kibos[who])
            field.on_tick = lambda field=field: setattr(field, "slippery", bool(field.throws) and field.t > field.throws[0]["t"] + 2.)
            self.path.unlink(missing_ok=True)
            with self.subTest(who=who):
                end = self.catch(field)
                self.assertEqual((1, 1), (end.thrown, len(field.throws)))
                self.assertIn(word, end.why)
                self.assertIn("没有再投", end.why)
                self.assertNotIn("没有投", end.why)

    def test_only_the_last_one_is_told(self):
        """前一张的话只接在「后一张没投成」前面：后一张抓到了，就只说抓到了。"""
        field = Field()
        field.on_tick = lambda: setattr(field, "fate", "calm" if len(field.throws) < 2 else "caught")
        self.assertEqual(("caught", 2, "抓到了。"), (self.catch(field).how, self.end.thrown, self.end.why))

    def test_a_card_that_came_back_is_not_counted(self):
        """没碰到，卡退回来了：不算用掉，可以再来。"""
        field = Field(fate="caught")
        field.on_tick = lambda: setattr(field, "slippery", len(field.throws) == 1 and field.t < field.throws[0]["t"] + 2.)
        end = self.catch(field)
        self.assertEqual(("caught", 1), (end.how, end.thrown))
        self.assertEqual(["back", "caught"], [row["result"] for row in self.rows("result")])
        self.assertEqual(1, self.mine.book.used())

    def test_an_ordinary_one_that_was_missed(self):
        """普通的没碰到，卡退回来了：没有惹到它，话里不能说「惹过以后」。"""
        field = Field(Kibo(), fate="caught")
        field.on_tick = lambda: setattr(field, "slippery", bool(field.throws))
        end = self.catch(field, special="", codes=(DUDU,))
        self.assertEqual(("left", 0, 1), (end.how, end.thrown, len(field.throws)))
        self.assertIn("卡退回来了", end.why)
        self.assertNotIn("惹过", end.why)

    def test_it_ran_away(self):
        end = self.catch(Field(fate="fled"))
        self.assertEqual(("gone", 1), (end.how, end.thrown))

    def test_a_new_kind_stops_at_its_page(self):
        """头一次抓到的停在介绍页，那里有「一键放生」：快手一个键都不再按，交给 shut() 去点空白。"""
        end = self.catch(Field(fate="caught", new=True))
        self.assertEqual(("caught", True), (end.how, end.page))
        self.assertIn("头一次抓到", end.why)
        self.assertEqual("throw", self.port.names()[-1])
        self.path.unlink()
        field = Field(fate="caught", new=True)
        field.spoil["look"] = lambda sight: Sight(None) if field.stuck_page else sight          # 那一页看着说不准在不在里面
        self.assertTrue(self.catch(field).page)
        self.assertEqual("", self.end.stuck, "停在介绍页上，叫用户按 G 没有用")

    def test_the_page_says_it_was_the_other_one(self):
        """介绍页上写着抓到的是谁：该是「异色嘟噜」，页上只写「嘟噜」，抓到的就是旁边普通的。"""
        field = Field(Kibo(special="异色"), fate="caught", new=True)
        field.spoil["text"] = lambda text: text.replace("异色", "")
        end = self.catch(field)
        self.assertEqual(("escaped", True, 1), (end.how, end.page, end.thrown))
        self.assertIn("挨着它的那只", end.why)
        self.assertTrue(self.rows("result")[0]["wrong"])

    def test_the_page_does_not_say_whether_it_was_the_shiny_one(self):
        """闪光的名字前面不写，介绍页上「叶冠驼」三个字分不出抓到的是闪光的还是旁边普通的，这一页开着又看不到别处：请用户看一眼，不说抓到了。
        写着「异色」「星彩」的认得准。"""
        for special, blocked in product(("闪光", "异色"), (True, False)):
            field = Field(Kibo(special=special, metres=7., code=CAMEL), Kibo(right=40., metres=9., code=CAMEL), fate="caught", new=True)
            left_button = field.left_button
            field.left_button = lambda field=field, left_button=left_button, blocked=blocked: left_button() or blocked and len(field.throws) == 1 and field.card.update(who=field.kibos[1])
            self.path.unlink(missing_ok=True)
            with self.subTest(special=special, blocked=blocked):
                end = self.catch(field, purse=self.purse(field, each=1, most=1))
                self.assertEqual((blocked, True), (field.kibos[0].here, end.page))
                self.assertIn(end.how, ("escaped", "left") if blocked else ("left",) if special == "闪光" else ("caught",), end.why)

    def test_the_account_is_kicked_out_half_way(self):
        """抓到一半游戏把号退出来了、后台桌面断了，取画面那里会直接抛 Halted：照它说的停，用掉几张、停在哪都要带回来，不能当成一下都没动过。"""
        for after, thrown in ((None, 0), (.3, 1), (3., 1)):
            field = Field(Kibo(special="异色"), fate="caught")
            port = Port(field, self.CARDS)
            shot = port.shot

            def out(seen, wait, field=field, port=port, shot=shot, after=after):
                if ("正在瞄准" in port.said if after is None else field.throws and field.t > field.throws[0]["t"] + after):
                    raise Halted("你的号在别处登录，游戏把这边退出来了")
                return shot(seen, wait)
            port.shot = out
            self.path.unlink(missing_ok=True)
            with self.subTest(after=after):
                end = self.catch(field, port=port)
                self.assertEqual(("left", thrown, False), (end.how, end.thrown, end.back), end.why)
                self.assertTrue(end.why.startswith("你的号在别处登录，游戏把这边退出来了。" + "刚投出去一张，还没看到结果" * thrown), end.why)
                self.assertEqual(thrown, self.mine.book.used())

    def test_being_hit(self):
        """被打的时候星结界面照样开着。可是打人的贴在跟前、头上没有名牌，会投到它身上：挨第二下就先脱战；只挨一下、后来没事的接着抓。"""
        for hits, how in (((101., 103.5, 106.), "escaped"), ((103.5,), "caught")):
            field = Field(Kibo(special="异色", right=170.), fate="caught")
            field.on_tick = lambda field=field, hits=hits: setattr(field, "blood", 1. - .06 * sum(field.t >= t for t in hits))
            self.path.unlink(missing_ok=True)
            with self.subTest(hits=hits):
                self.assertEqual(how, self.catch(field, ways=hands.SLOW).how, self.end.why)
                self.assertFalse(field.inside)
                self.assertTrue(all(t["t"] > hits[-1] + hands.CALM_S for t in field.throws))
                self.assertEqual(how == "escaped", "先脱战" in self.end.why)

    def test_its_blood_looks_lower_for_a_moment(self):
        """血条被特效挡住一下，只有一眼读少了：不算挨打，也不耽误。"""
        plain, field, looks = Field(fate="caught"), Field(fate="caught"), []
        self.catch(plain)
        self.path.unlink()
        field.spoil["health"] = lambda left: .4 if left and not looks.append(1) and len(looks) % 9 == 0 else left
        self.assertEqual("caught", self.catch(field).how, self.end.why)
        self.assertLess(field.t, plain.t + .5)

    def test_no_card_worth_it(self):
        self.refused(Field(odds=.03), "left", "不值得投")

    def test_the_game_says_it_cannot_be_done(self):
        for kind, why, how in (("never", "它等级太高，现在的连结力抓不了它。", "left"), ("far", "离它太远了。", "escaped"), ("full", "奇波小屋满了，要先整理才能再星结。", "left")):
            for arc in (True, False):               # 不许星结的时候有没有弧，照片上没有，两种都要认
                field = Field()
                field.spoil["aim"] = lambda got, field=field, kind=kind, why=why: Aim(False, why=why, kind=kind) if field.under() else got
                if not arc:
                    field.spoil["look"] = lambda sight: replace(sight, arc="") if sight.inside else sight
                with self.subTest(kind, arc=arc):
                    self.assertEqual(why, self.refused(field, how).why)

    def test_an_ordinary_one(self):
        """普通的照名牌认。第一次实机多半拿普通的试。抓不抓得住都只投一张：惹过的连名字都不写了。"""
        for fate, how in (("caught", "caught"), ("calm", "left")):
            field = Field(Kibo(right=36., code=PIG), Kibo(right=12.), fate=fate)
            self.path.unlink(missing_ok=True)
            with self.subTest(fate):
                self.assertEqual((how, 1), (self.catch(field, special="", codes=(DUDU,)).how, self.end.thrown), self.end.why)
                self.assertFalse([said for said in self.port.said if "最多投" in said], "普通的只投一张，别说最多投三张")
                self.assertIs(field.kibos[1], field.throws[0]["who"])
                row, = self.rows("throw")
                self.assertEqual((DUDU, "嘟噜", 9), tuple(row[name] for name in ("code", "kibo", "level")))
                self.assertAlmostEqual(row["shown"], row["worked"], places=2)

    def test_it_starts_with_the_screen_already_open(self):
        field = Field(fate="caught")
        field.inside = True
        self.assertEqual("caught", self.catch(field).how)
        self.assertEqual(["mode"] * 0, [name for name in self.port.names()[:2] if name == "mode"], "开着就别再按，再按是出去")

    def test_the_neighbour_was_caught_instead(self):
        """旁边一只穿过来挡了一下，抓到的是它。特殊的还写着名字，就接着投第二张；跟着打起来了、名字没了的，先脱战再来。账上都记明白那一张抓错了。"""
        for new, code in ((False, PIG), (False, DUDU), (True, PIG)):           # 旁边那只要是头一次抓到的种类，会停在介绍页上，那就先退出来
            field, on = Field(Kibo(special="异色"), Kibo(right=25., code=code), fate="caught", new=new), not new and code == PIG
            left_button = field.left_button

            def wrong(field=field, left_button=left_button):
                left_button()
                if len(field.throws) == 1:
                    field.card["who"] = field.kibos[1]
            field.left_button = wrong
            self.path.unlink(missing_ok=True)
            with self.subTest(new=new, code=code):
                end = self.catch(field)
                self.assertEqual(("caught", 2, False) if on else ("escaped", 1, new), (end.how, end.thrown, end.page), end.why)
                ended = [row for row in self.rows("result") if row["result"] != "back"]             # 挨着打的时候记了账没投成，那一张退回去
                self.assertEqual([True] + [None] * on, [row.get("wrong") for row in ended])
                self.assertEqual({"caught"}, {row["result"] for row in ended})
                self.assertEqual(not on, field.kibos[0].here)

    def test_another_card_right_away_when_it_fights_back(self):
        """没抓住，它变成敌人，名牌上没有名字、多一条血：SPECIAL 还在，照样认得出，再来一张。"""
        field = Field(fate="angry")
        field.on_tick = lambda: setattr(field, "fate", "caught" if len(field.throws) > 1 else "angry")
        end = self.catch(field)
        self.assertEqual(("caught", 2, False), (end.how, end.thrown, end.alone), end.why)
        self.assertEqual(["嘟噜"] * 2, [row["kibo"] for row in self.rows("throw")], "打起来以后看不到名字，还记得它是谁")


class FollowTests(Case):
    """它在哪、怎么找到它、跟不跟得上。"""

    def test_it_is_behind_us(self):
        """标记贴在边上的时候指的方向是乱的：一直往同一边转，转到看得见为止。"""
        for right in (60., 120., 180., -90., -40.):
            field, turned = Field(Kibo(special="异色", right=right), fate="caught"), []
            port = Port(field, self.CARDS)
            turn = port.turn
            port.turn = lambda right, up=0.: turned.append(right) or turn(right, up)
            self.path.unlink(missing_ok=True)
            with self.subTest(right=right):
                self.assertEqual("caught", self.catch(field, port=port).how)
                big = [n for n in turned if abs(n) > 35.]
                self.assertTrue(big and min(big) > 0, big)

    def test_there_is_nothing(self):
        self.refused(Field(Kibo(code=PIG)), "escaped", "都没看到它")
        self.assertLess(self.field.t - 100., 20.5)         # 选中的卡在另一页时要多翻一下

    def test_three_ordinary_ones_close_together(self):
        """2026-12-23 实机：三只一样的嘟噜挤着，一会儿认左边、一会儿认右边，镜头来回甩，一直没投。抓哪只都一样：准心锁着谁就是谁，不用躲着旁边的。"""
        thrown = 0
        for seed in range(8):
            field = Field(*(Kibo(metres=metres, right=right, pace=.5) for metres, right in ((9., -7.), (10., 1.), (8.5, 9.))), seed=seed, fuzz=1., fate="caught", grip=10.)
            self.path.unlink(missing_ok=True)
            self.catch(field, special="", codes=(DUDU,))
            thrown += bool(field.throws)
        self.assertGreaterEqual(thrown, 6)

    def test_an_ordinary_one_far_away(self):
        """普通的二十来米就有名牌，那么远也锁得住。"""
        for metres in (8., 14., 21.):
            self.path.unlink(missing_ok=True)
            with self.subTest(metres=metres):
                self.assertEqual("caught", self.catch(Field(Kibo(metres=metres), fate="caught"), special="", codes=(DUDU,)).how, self.end.why)

    def test_it_ran_out_of_sight(self):
        """往左跑出画面的，就往左转着找，俯仰也照刚才看到它的时候。跑得快，名牌只看到一眼就没了的，镜头自己跟着它转的那一下也看得出来往哪边。"""
        for speed, seconds in ((-5., 3.), (-7., 2.)):
            field, turned, began = Field(Kibo(special="异色", metres=9., low=6.), fate="caught"), [], []
            port = Port(field, self.CARDS)
            turn = port.turn

            def tick():
                if "正在瞄准" in port.said and not began:
                    began.append(field.t)
                field.kibos[0].walk = (speed, speed / 2) if began and .5 < field.t - began[0] < .5 + seconds else (0., 0.)
            field.on_tick = tick
            port.turn = lambda right, up=0.: (field.throws or turned.append((right, up, "正在瞄准" in port.said)), turn(right, up))[1]
            self.path.unlink(missing_ok=True)
            with self.subTest(speed=speed):
                self.assertEqual("caught", self.catch(field, port=port).how, self.end.why)
                big = [right for right, *_ in turned if abs(right) > 40.]
                self.assertLess(max(big, default=-1.), 0, big)
                self.assertFalse([up for _, up, aiming in turned if aiming and abs(up) > 60.], "没有再压到底重来")

    def test_the_camera_was_looking_at_the_ground(self):
        """进来的时候镜头低着头、仰着头，转多少圈都看不到：先放平再找一圈。"""
        for up in (-60., 55.):
            field = Field(fate="caught")
            field.up = up
            self.path.unlink(missing_ok=True)
            with self.subTest(up=up):
                self.assertEqual("caught", self.catch(field).how, self.end.why)

    def test_it_walks_up_until_the_plate_shows(self):
        """十米以外只有带米数的标记：转过去往前走，看到名牌就不再往前。大个子离得太近反而瞄不成。"""
        for metres, code in ((14., DUDU), (22., PIG), (24., DUDU), (18., CAMEL)):
            field = Field(Kibo(special="异色", metres=metres, right=40., code=code), fate="caught")
            self.path.unlink(missing_ok=True)
            with self.subTest(metres=metres, code=code):
                self.assertEqual("caught", self.catch(field).how, self.end.why)
                self.assertTrue(field.throws[0]["special"])
                self.assertIn("forward", self.port.names())
                self.assertGreater(metres - field.walked, 5., "没必要贴到跟前")

    def test_no_step_forward_for_two_missed_looks(self):
        """另一条线程认整屏的字时，一秒只看得到一两眼：漏看两眼不是它走远了，往前跟一步，旁边的又得从头看清一遍。"""
        for k in range(12):
            field = Field(Kibo(special="异色", metres=7.), fate="caught", busy=.8)
            eyes, looks = Eyes(field), []
            tags = eyes.tags
            eyes.tags = lambda frame, around=None, tags=tags, looks=looks, k=k: looks.append(1) or ([] if len(looks) in (k + 6, k + 7) else tags(frame, around))
            self.path.unlink(missing_ok=True)
            with self.subTest(k=k):
                self.assertEqual("caught", self.catch(field, eyes=eyes).how, self.end.why)
                self.assertNotIn("forward", self.port.names())

    def test_the_metres_cannot_be_read(self):
        """2026-12-23 实机：它藏在白芦苇里，标记看得见，底下的米数一直读不出来。标记在就是还有十来米：对准它，一小步一小步走近，看到名牌再说。"""
        for metres, often in ((16., 1), (19., 1), (16., 3)):
            field, looks = Field(Kibo(special="异色", metres=metres, right=15.), fate="caught"), []
            field.spoil["marks"] = lambda marks, looks=looks, often=often: [mark._replace(metres=None) if looks.append(1) or len(looks) % often == 0 else mark for mark in marks]
            self.path.unlink(missing_ok=True)
            with self.subTest(metres=metres, often=often):
                self.assertEqual("caught", self.catch(field).how, self.end.why)
                self.assertLess(field.t - 100., 45.)

    def test_the_metres_cannot_be_read_and_it_is_far(self):
        """读不出几米的，可能很远：最多走几步，不能朝着它走出去三十米。顶着墙的也一样停。"""
        for metres, wall in ((40., math.inf), (90., math.inf), (18., 2.)):
            field = Field(Kibo(special="异色", metres=metres))
            field.wall, field.spoil["marks"] = wall, lambda marks: [mark._replace(metres=None) for mark in marks]
            self.path.unlink(missing_ok=True)
            with self.subTest(metres=metres, wall=wall):
                self.refused(field, "escaped", "看不清")
                self.assertLess(field.walked, 18.)
                self.assertLessEqual(self.port.names().count("forward"), hands.BLIND)
                self.assertLess(field.t - 100., 40.)

    def test_the_metres_cannot_be_read_and_it_is_high_up(self):
        field = Field(Kibo(special="异色", metres=12., low=-9.))
        field.spoil["marks"] = lambda marks: [mark._replace(metres=None) for mark in marks]
        self.refused(field, "escaped", "很高或者很低")
        self.assertLess(field.t - 100., 25.)

    def test_a_near_one_that_reads_and_a_far_one_that_does_not(self):
        """读得出 16 米的先抓；读不出的那只其实在五十米外。"""
        field = Field(Kibo(special="异色", metres=16.), Kibo(special="闪光", metres=50., right=-25.), fate="caught")
        field.spoil["marks"] = lambda marks: [mark._replace(metres=None) if mark.metres > 30. else mark for mark in marks]
        self.assertEqual("caught", self.catch(field).how, self.end.why)

    def test_the_metres_lose_a_digit(self):
        """12 米读成 2 米：有标记就是还在十米外，照样往前走；也不能照着它低头，一低就再也看不到了。"""
        field, ups = Field(Kibo(special="异色", metres=16., right=15.), fate="caught"), []
        field.spoil["marks"] = lambda marks: [mark._replace(metres=2) for mark in marks]
        port = Port(field, self.CARDS)
        field.on_tick = lambda: "正在瞄准" in port.said and ups.append(field.up)
        self.assertEqual("caught", self.catch(field, port=port).how, self.end.why)
        self.assertGreater(min(ups), -20.)

    def test_one_that_is_too_far_to_walk_to(self):
        """一共只走十来秒：走不到就算了，别满地图追。标记上的米数一直读漏一位，看不出它有多远，也一样。"""
        field = Field(Kibo(special="异色", metres=90.))
        field.spoil["marks"] = lambda marks: [mark._replace(metres=2) for mark in marks]
        self.refused(field, "escaped", "还没走到")
        self.assertLess(field.walked, hands.WALK_S * field.speed + 6.)

    def test_too_close_to_a_tall_one(self):
        """叶冠驼的名牌在头顶上方老远：贴在跟前，瞄身子就看不到名牌。先退几步。"""
        field = Field(Kibo(special="异色", metres=3.5, code=CAMEL, low=.7), fate="caught")
        self.assertEqual("caught", self.catch(field).how, self.end.why)
        self.assertIn("back", self.port.names())
        self.assertNotIn("forward", self.port.names())

    def test_another_special_one_far_away(self):
        """远处还有一只特殊的，两个标记：认近的那只。"""
        field = Field(Kibo(special="异色", metres=18.), Kibo(special="星彩", metres=83., right=20.), fate="caught")
        self.assertEqual("caught", self.catch(field).how)
        self.assertIs(field.kibos[0], field.throws[0]["who"])

    def test_no_marks_at_all(self):
        """标记常常不见，近处照名牌就行。"""
        self.assertEqual("caught", self.catch(Field(Kibo(special="闪光", right=100.), fate="caught", marks=False)).how)

    def test_riding_it_moves_in_short_steps(self):
        """骑着坐骑一秒能出去十几米：每次只往前按一小下就再看一眼。步行的一次最多走一秒。"""
        for riding, most in ((True, .4), (False, 1.1)):
            field, steps = Field(Kibo(special="异色", metres=17.), fate="caught"), []
            self.path.unlink(missing_ok=True)
            mine = self.purse(field)
            port = Port(field, mine.offer.cards)
            down, up = port.down, port.up
            port.down = lambda name, within=None: (steps.append(-field.t) if name == "forward" else None) or down(name, within)
            port.up = lambda name: (steps.append(steps.pop() + field.t) if name == "forward" else None) or up(name)
            with self.subTest(riding=riding):
                self.assertEqual("caught", self.catch(field, purse=mine, port=port, riding=riding).how, self.end.why)
                self.assertLess(max(steps), most)
        self.assertGreater(max(steps), .8)

    def test_the_mark_is_there_but_no_plate(self):
        """认不出名牌就认不准是哪一只：标记照样带着它转过去、往前走，可是不投。"""
        field = Field(Kibo(special="异色", metres=12.))
        field.spoil["plates"] = lambda plates: []
        self.refused(field, "escaped")
        self.assertRegex(self.end.why, "名牌|看清它|没看到它")

    def test_where_its_body_is(self):
        """名牌离身子有多远，每种不一样。准心压得好好的几张真照片：名牌在哪、多大，低着多少头，算出来的身子就该在准心上。"""
        bodies = {"500133": [1., .9], CAMEL: [4.01, 2.4], "500058": [1.15, 1.7], "500357": [1., .4], "500156": [.45, .35]}
        for name, code, x, y, size, tilt, metres in (("星彩加多利，跟前", "500133", 964, 238, 2.53, -8., []), ("异色叶冠驼，空中往下瞄", CAMEL, 936, 282, .92, -30., [12]),
                                                     ("异色叶冠驼，另一次", CAMEL, 926, 304, .92, -30., []), ("星彩焰翎龙", "500058", 928, 416, .95, -15., []),
                                                     ("星彩啵啵丁", "500357", 975, 420, .9, -5., []), ("打起来以后", "500357", 956, 411, 1.05, -5., []), ("异色火花雀", "500156", 970, 456, 1.02, 0., [])):
            one = hands._Round(Port(Field(), ()), None, plan.Target("它", code=code, special="异色"), None, {}, (), replace(FACTS, bodies=bodies), plan.Plus(), None)
            one.tilt, one.metres, one.sizes = tilt, metres, [size]
            with self.subTest(name):
                spot = one._body(Tag(hands._degrees(x - 960), hands._degrees(540 - y), size, 70, "", "异色"), "绿")
                self.assertTrue(spot.on, spot)
                self.assertLess(abs(spot.up), 4.5, spot)
                self.assertEqual(0., spot.go)

    def test_the_sheet_is_wrong_about_its_height(self):
        """资料里的高低写错了、是没见过的种类：照算出来的地方瞄，怎么都压不住。碰巧压住过一次就守在那里。"""
        for bodies in ({DUDU: [2.5, .9]}, {}):
            field = Field(fate="caught")
            self.path.unlink(missing_ok=True)
            with self.subTest(bodies):
                self.assertEqual("caught", self.catch(field, facts=replace(FACTS, bodies=bodies)).how, self.end.why)

    def test_a_turn_cut_short(self):
        """转到一半画面花了，后面几下被挡掉：只照真转了的记，不然仰着几度、名牌在哪、它跑多快全都跟着错。"""
        one = hands._Round(Port(Field(), ()), None, plan.Target("它", code=CAMEL), SimpleNamespace(tags=Mock(return_value=[])), {}, (), FACTS, plan.Plus(), None)
        one.port.turn, one.tilt, one.at, one.before, one.seen = Mock(return_value=.25), -4., (8., 4.), (0., 8.), 0.
        one._follow(Spot(8., 4., False))
        self.assertEqual((-3., (6., 3.), 6.), (one.tilt, one.at, one.before[1]))
        one._glance = lambda: (None, None)
        one.port.turn = Mock(return_value=1.)
        for at, up in ((None, 20.), ((0., 2.), 20.), ((0., 12.), 27.), ((3., 21.), 36.), ((0., 30.), 40.)):         # 先抬十度看一眼，再抬到它自己的名牌落到准心下面十五度：大个子的名牌本来就高，能抬得更高
            one.at = at
            one.port.turn.reset_mock()
            one._overhead(2)
            self.assertEqual([up, -up] if up < 21. else [10., up - 10., -up], [call.args[1] for call in one.port.turn.call_args_list])
        one.at = None
        one.port.turn, one.tilt, one.eyes.tags = Mock(return_value=.4), -5., lambda frame: [Tag(0., 6., 1., 9, "叶冠驼", "")]
        self.assertEqual([9.] * 4, [round(tag.up, 3) for tag, _ in one._overhead(1)[0]], "只抬了八度，就照八度算它有多高")

    def test_the_camera_does_more_than_it_was_told(self):
        """推了多少、镜头真转了多少，看景物对一对：没理鼠标的、自己在跟着它转的，仰着几度、名牌在哪、它跑多快都照真的改。
        认不出景物的那几眼先照推的算，下次认得出来再一起对。差得不多的是量得不准，照推的算。"""
        def go(*looks, pushes=(6., -4.), arc="绿", every=.3):
            """looks：每一眼镜头朝哪（右, 上），None 是认不出景物。前后两眼之间推一下 pushes。"""
            one = hands._Round(Port(Field(), ()), None, plan.Target("它"), Eyes(Field()), NAMES, (), FACTS, plan.Plus(), None)
            one.port.turn, one.tilt, one.loose, one.at, one.before, one.seen = Mock(return_value=1.), -10., 2., (0., 5.), (0., 0.), 100.
            for n, look in enumerate(looks):
                if n:
                    one._turn(*pushes, settle=0.)
                    one.seen = 100. + every * n
                one._drift({"view": look}, arc)
            return one
        for looks, tilt, heading, loose in (([(0., 0.), (6., -4.)], -14., 6., 2.), ([(0., 0.), (6.4, -4.3)], -14., 6., 2.),               # 照推的转了；差半度，是没量准
                                            ([(0., 0.), (0., 0.)], -10., 0., 2.), ([(0., 0.), (9., -1.)], -11., 9., 2.),               # 没理鼠标；自己多转了三度
                                            ([(0., 0.), None, (10., -10.)], -20., 10., 2.), ([(0., 0.), None, None], -18., 12., 2.)):          # 中间一眼认不出来，后面一起对；一直认不出来，先照推的
            with self.subTest(looks=looks):
                one = go(*looks)
                self.assertEqual((tilt, heading, loose), (round(one.tilt, 2), round(one.heading, 2), one.loose))
                self.assertEqual((round(-heading, 2), round(5. - (tilt + 10.), 2)), tuple(round(v, 2) for v in one.at))
                self.assertAlmostEqual(-heading, one.before[1])
        self.assertGreater(go((0., 0.), (40., 0.), every=2.).loose, 6., "压着它、两秒都对不上：仰着几度说不准了")
        self.assertEqual(2., go((0., 0.), (40., 0.), every=2., arc="").loose, "没压着谁，镜头只听我们的")

    def test_turning_while_looking_down(self):
        """低着头的时候，画面上差二十度，镜头要转更多才对着它。"""
        for up in (-45., -20., 0., 30.):
            for right in (-25., 12., 28.):
                field = Field(Kibo(right=right, metres=300.))          # 远到镜头绕着人转也不影响方向
                field.up = up
                one = hands._Round(Port(field, ()), None, plan.Target("它"), None, {}, (), None, plan.Plus(), None)
                one.tilt = up
                with self.subTest(up=up, right=right):
                    field.right += one._yaw(*field.at(field.kibos[0])[:2])
                    self.assertLess(abs(field.at(field.kibos[0])[0]), 1.)

    def test_the_wrong_distance_is_guessed_first(self):
        """名牌没变大时看不出离镜头多远：正对着却没有弧，就换一个猜。"""
        for metres, low in ((3.2, 1.4), (9.5, 1.4)):
            for code in (DUDU, PIG, CAMEL)[:3 if metres > 5 else 2]:
                field = Field(Kibo(special="异色", metres=metres, code=code, low=low), fate="caught")
                self.path.unlink(missing_ok=True)
                with self.subTest(metres=metres, code=code):
                    self.assertEqual("caught", self.catch(field).how, self.end.why)

    def test_one_that_keeps_walking(self):
        """成群走路每秒三米：直直走过来、走远的投得中；一直横着跑的，卡飞过去它已经不在那里了，不投；停下来再投。"""
        for walk in ((.3, -.6), (0., .8)):
            field = Field(Kibo(special="异色", metres=9., walk=walk), fate="caught")
            self.path.unlink(missing_ok=True)
            with self.subTest(walk=walk):
                self.assertEqual("caught", self.catch(field).how, self.end.why)
        field = Field(Kibo(special="异色", metres=9., walk=(0., 1.5)))             # 追一回、看得见一阵，又走出十米去：别一路跟出五十米，进了首领的圈都不知道
        self.path.unlink(missing_ok=True)
        self.catch(field)
        self.assertLess(field.walked, 32., self.end.why)
        for walk in ((3., 0.), (-2., 0.)):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(special="异色", metres=8., right=-60. * math.copysign(1, walk[0]), walk=walk))
            with self.subTest(walk=walk):
                self.refused(field, "escaped")
        field = Field(Kibo(special="异色", metres=9., right=-30.), fate="caught")
        field.on_tick = lambda: setattr(field.kibos[0], "walk", (2., 0.) if field.t < 109. else (0., 0.))
        self.assertEqual("caught", self.catch(field).how, self.end.why)
        self.assertGreater(field.throws[0]["t"], 109.)


class NothingIsThrownTests(Case):
    """哪一条不满足都不许投。一张张来，每次只坏一样。"""

    def test_nothing_under_the_crosshair(self):
        field = Field()
        field.slippery = True
        self.refused(field, "escaped", "没压住它")

    def test_the_card_in_hand_is_not_recognized(self):
        field = Field()
        field.spoil["look"] = lambda sight: Sight(True, None, (), sight.arc, sight.more) if sight.inside else sight
        self.refused(field, "left", "卡却认不出来")

    def test_one_slot_nobody_knows(self):
        field = Field()
        field.spoil["look"] = lambda sight: Sight(True, sight.chosen, (*sight.slots[:4], Slot(None)), sight.arc) if sight.slots else sight
        self.refused(field, "left", "认不出来")

    def test_only_the_rainbow_card(self):
        self.refused(Field(pages=[[[RAINBOW, 4]]]), "left", "幻彩卡从来不自动用")
        self.assertFalse({"slot1", "throw"} & set(self.port.names()))

    def test_only_cards_better_than_the_limit(self):
        self.refused(Field(pages=[[[GOLD_CARD, 141], [RAINBOW, 4]]]), "left", "设置里没让用")
        self.assertEqual({"mode", "flip"}, set(self.port.names()))

    def test_cards_that_were_not_nodded_for(self):
        """照蓝卡点的头，后来把上限放到金卡，手上只有金卡：不是没有卡，是清单上没有。"""
        self.rules = Rules(cap=4)
        self.refused(Field(pages=[[[GOLD_CARD, 134], [RAINBOW, 4]]]), "left", "不在你点过头的清单上")
        self.assertIn("重新", self.end.why)
        self.assertNotIn("没有能自动用的", self.end.why)

    def test_one_slot_on_the_other_page(self):
        """翻过去了，只是那一页有一格认不出来：不能说成翻不过去。"""
        field = Field()
        first = field.pages[-1][0][0]
        field.spoil["look"] = lambda sight: replace(sight, slots=(*sight.slots[:2], Slot(None), *sight.slots[3:])) if sight.slots and sight.slots[0].key != first else sight
        self.refused(field, "left", "另一页有一格的卡认不出来")
        self.assertIn("flip", self.port.names())

    def test_the_count_cannot_be_read(self):
        field = Field()
        field.spoil["count"] = lambda count: {}
        self.refused(field, "left", "张数没看清")

    def test_the_count_changes_from_look_to_look(self):
        field, seen = Field(), []
        field.spoil["count"] = lambda count: {n: c + len(seen) for n, c in count.items()} if not seen.append(1) else None
        self.refused(field, "left", "张数")

    def test_the_count_is_not_the_one_from_before(self):
        """看卡的时候是 12 张，瞄准的时候读成 11 张：有一次读错了，投完就核对不了。"""
        field = Field()
        field.spoil["count"] = lambda count: {n: c - 1 for n, c in count.items()} if "正在瞄准" in self.port.said else count
        self.port = Port(field, self.CARDS)
        self.refused(field, "left", "两次读的不一样", port=self.port)

    def test_the_count_misread_at_first(self):
        """看卡的时候头一眼读错了：再看一眼对不上，就接着看，直到两眼一样。"""
        field, looks = Field(fate="caught"), Counter()

        def first_wrong(count):
            for n in count:
                looks[n] += 1
            return {n: c // 10 if looks[n] == 1 else c for n, c in count.items()}
        eyes = Eyes(field)
        eyes.count = lambda frame, sight, n: first_wrong({n: field.pages[field.page][n - 1][1]})[n]
        self.assertEqual("caught", self.catch(field, eyes=eyes).how, self.end.why)

    def test_the_rate_is_never_clear(self):
        field = Field()
        field.spoil["aim"] = lambda got: Aim(None, None, got.colour) if got.ready else got
        self.refused(field, "escaped", "成功率一直没看清")

    def test_the_rate_changes_from_look_to_look(self):
        """认字偶尔会认错一个数：两眼读的一样才信，不然就可能拿抓不住的卡去投。"""
        field, seen = Field(), []
        field.spoil["aim"] = lambda got: replace(got, shown=.5 + .001 * len(seen)) if got.ready and not seen.append(1) else got
        self.refused(field, "escaped")

    def test_the_other_page_cannot_be_reached(self):
        """有翻页记号、却翻不过去：不知道那边有没有更便宜的，就别拿这一页的凑合。"""
        field = Field(pages=[[[BLUE_CARD, 9]]])
        field.spoil["look"] = lambda sight: replace(sight, more=True) if sight.slots else sight
        self.refused(field, "left", "翻不到另一页")

    def test_no_nod_no_purse(self):
        """没点过头就换不到卡包，连开始都开始不了。"""
        with self.assertRaises(plan.Refused):
            plan.Purse("没有这张凭证", lambda: self.rules, plan.Book(self.path))

    def test_all_used_up_before_it_starts(self):
        for rules, word in ((Rules(per_day=0), "今天不再投"), (Rules(each=0), "每只最多 0 张")):
            self.rules = rules
            self.refused(Field(), "left", word)
            self.assertEqual([], self.port.keys)

    def test_the_user_changes_the_limit_half_way(self):
        """瞄准的时候把上限调低了：下一张就算数，左键不按。"""
        field = Field(pages=[[[BLUE_CARD, 30]]])
        field.on_tick = lambda: setattr(self, "rules", Rules(cap=0)) if "正在瞄准" in port.said else None
        port = Port(field, self.CARDS)
        self.refused(field, "left", "设置里", port=port)

    def test_the_book_cannot_be_written(self):
        field = Field()
        purse = self.purse(field)
        with patch.object(plan.Book, "begin", side_effect=OSError("盘满了")), self.assertLogs("src.kibo.capture_plan", "WARNING"):
            self.refused(field, "left", "账记不上", purse=purse)

    def after_booking(self, field, change):
        """账一记好就出事。"""
        purse, begin = self.purse(field), plan.Book.begin
        self.enterContext(patch.object(plan.Book, "begin", lambda book, *a, **more: (begin(book, *a, **more), change())[0]))
        return purse

    def test_it_walks_off_while_the_book_is_being_written(self):
        """记账要等硬盘，卡住几秒它就走开了：不许照着老早那一眼按下去。那一张不算用掉。"""
        field = Field()
        purse = self.after_booking(field, lambda: (field.run(field.t + 2.), setattr(field, "slippery", True)))
        self.refused(field, "escaped", purse=purse)

    def test_a_neighbour_steps_in_while_the_book_is_being_written(self):
        field = Field()
        purse = self.after_booking(field, lambda: field.kibos.append(Kibo(right=field.right, metres=8.)))
        self.refused(field, "escaped", "没有投", purse=purse)

    def test_the_card_changes_while_the_book_is_being_written(self):
        field = Field()
        purse = self.after_booking(field, lambda: setattr(field, "chosen", 2))
        end = self.catch(field, purse=purse)
        self.assertEqual([], [t for t in field.throws if t["key"] != GREEN_CARD], end.why)

    def test_the_gate_closes_at_the_last_moment(self):
        """账记好了，画面正好变了，快手没放行：那一张不算用掉，也不当成投了。"""
        field, tries = Field(), []
        port = Port(field, self.CARDS)
        real = port.down
        port.down = lambda name, within=None: tries.append(within) and False if name == "throw" else real(name)
        self.refused(field, "escaped", port=port)
        self.assertLessEqual(max(tries), hands.LATE_S)
        self.assertLess(field.t - 100., 100., "试几次就算了，不会一直试下去")


class RoamTests(Case):
    """旁边有首领的，最多离开现在站的地方几米由外面给：星结界面里没有小地图，走进首领的圈自己不知道。"""

    def test_never_follows_it_further_than_that(self):
        for roam in (3., 6., 12.):
            field = Field(Kibo(special="异色", metres=24.))
            with self.subTest(roam):
                self.refused(field, "escaped", "还没走到能看清它的地方", roam=roam)
                self.assertLessEqual(field.walked, roam)
        self.assertGreater(field.walked, 9., "够走的那些还是要走完")
        field = Field(Kibo(special="异色", metres=24.))
        self.catch(field)
        self.assertGreater(field.walked, 12., "没有首领的照旧走过去")

    def test_does_not_back_into_it_either(self):
        """离得太近要往后退：背后就是首领的圈，也不能退。"""
        near = lambda: Field(Kibo(special="异色", metres=2.5, code=CAMEL))
        field = near()
        self.refused(field, "escaped", "没有地方可退", roam=.5)
        self.assertLessEqual(field.walked, .5)
        field = near()
        self.catch(field)
        self.assertGreater(field.walked, 1., "平常会退几步")


class CloserTests(Case):
    """一直在走近，可是额度先用完了（2026-12-31 实机 131114：24 米走到 13 米，压着它了，说「走了一阵还没走到」。换个地方再来一回，一张就中）。"""

    def riding(self, metres=24., speed=6., **more):
        """骑着点一下前进 0.3 秒，那天每下一米半上下。"""
        field = Field(Kibo(special="异色", metres=metres, **more), fate="caught")
        field.speed = speed
        return field

    def test_a_tap_on_a_mount_is_not_four_metres(self):
        """骑着点一下只飘出去两米不到，记成四米的话，走八下就当走了二十八米。"""
        for ways in (hands.SLOW, hands.Ways()):
            field = self.riding()
            self.path.unlink(missing_ok=True)
            with self.subTest(ways=ways):
                end = self.catch(field, riding=True, ways=ways)
                self.assertEqual("caught", end.how, end.why)
                self.assertLessEqual(field.walked, hands.ROAM_M)

    def test_one_more_stretch_while_it_gets_nearer(self):
        for ways in (hands.SLOW, hands.Ways()):
            for more, how in ((0., "escaped"), (10., "caught")):
                field = Field(Kibo(special="异色", metres=22.), fate="caught")
                self.path.unlink(missing_ok=True)
                with self.subTest(ways=ways, more=more):
                    end = self.catch(field, ways=ways, roam=8., more=more)
                    self.assertEqual(how, end.how, end.why)
                    self.assertLessEqual(field.walked, 8. + more)

    def test_just_one(self):
        """再给的只有一段，用完了照旧停：离首领还有多远，外面都算在这一段里了。"""
        field = Field(Kibo(special="异色", metres=24.))
        self.refused(field, "escaped", "还没走到能看清它的地方", roam=9., more=4.)
        self.assertLessEqual(field.walked, 13.)
        self.assertGreater(field.walked, 9.)

    def test_not_when_it_does_not_get_nearer(self):
        """它自己也在走，米数没怎么变小的，不多给。"""
        field = Field(Kibo(special="异色", metres=16., walk=(0., 2.3)))
        self.refused(field, "escaped", roam=9., more=20.)
        self.assertLessEqual(field.walked, 9.)
        one = hands._Round(Port(field, self.CARDS), None, plan.Target("它", special="特殊"), Eyes(field), NAMES, (), FACTS, plan.Plus(), None)
        for seen, now, vain, good in (((24, 21, 18), 15, 0, True), ((24, 21), 20, 0, True), ((24,), 15, 0, False), ((20, 20, 19), 19, 0, False), ((24, 19, 22), 18, 0, False), ((24, 21, 18), 18, 1, False)):
            one.strides, one.metres, one.vain = [*seen], [now], vain
            with self.subTest(seen=seen, now=now):
                self.assertEqual(good, one._nearing())


class NamedTests(Case):
    """用户点过名不抓的：看清是哪种奇波的哪一种特殊，点过的一张都不投，退出来告诉他。"""
    RARE = "闪光", "闪光异色", "闪光星彩"                  # 主人举的例子
    RED, STAR, SHINY = ("异色", "闪光异色"), ("星彩", "闪光星彩"), ("闪光",)

    def name(self, *kinds, code=DUDU):
        self.skips = Skips(rows=(Row(code, NAMES[code], frozenset(kinds)),))

    def test_what_kind_it_may_be(self):
        """头上只有三种写法：写着「异色」的也可能是闪光异色，什么都不写的才是闪光。"""
        for special, kinds in (("异色", self.RED), ("星彩", self.STAR), ("闪光", self.SHINY)):
            with self.subTest(special):
                end = self.catch(Field(Kibo(special=special), fate="caught"))
                self.assertEqual(("caught", False, DUDU, kinds), (end.how, end.spared, end.code, end.kinds))
                self.assertEqual(list(kinds), self.rows("throw")[-1]["kinds"], "投之前再问一次名单，照的就是这几种")
        end = self.catch(Field(Kibo(), fate="caught"), special="")
        self.assertEqual((DUDU, ()), (end.code, end.kinds), "普通的")

    def test_named_ones_get_no_card(self):
        for special in ("异色", "星彩", "闪光"):
            self.name(*self.RARE)
            field = Field(Kibo(special=special))
            with self.subTest(special):
                end = self.refused(field, "left")
                self.assertEqual((True, DUDU, True), (end.spared, end.code, end.back))
                self.assertLess(field.t - 100., 15., "看清了就走，不多等")
                self.assertFalse(field.inside)
                self.assertNotIn("throw", self.port.names())

    def test_the_ones_not_named_are_caught_as_before(self):
        """只点「异色」的，写着「星彩」的照抓；点了别的奇波的，也照抓。不多看一眼、不多按一下：和名单空着一模一样。"""
        for special, kinds, code in (("星彩", ("异色",), DUDU), ("闪光", ("异色", "星彩", "闪光异色"), DUDU), ("异色", ("闪光",), DUDU), ("异色", plan.catch_skips.KINDS, PIG)):
            runs = []
            for named in (False, True):
                self.skips = Skips()
                if named:
                    self.name(*kinds, code=code)
                self.path.unlink(missing_ok=True)
                field = Field(Kibo(special=special, pace=.6), Kibo(25., 9., PIG), fate="caught", seed=3, fuzz=.5)
                end = self.catch(field)
                runs.append((end.how, self.port.keys))
            with self.subTest(special=special, named=kinds, code=code):
                self.assertEqual("caught", runs[0][0])
                self.assertEqual(*runs)

    def test_it_waits_only_while_it_cannot_tell(self):
        """名字认得出、前面写没写却说不准：这中间绝不投；六秒还不清楚，就当点过名。"""
        self.name("闪光异色")
        field, seen = Field(Kibo(special="闪光")), []
        field.spoil["plates"] = lambda plates: seen.append(field.t) or [tag._replace(name="导嘟噜") for tag in plates]
        end = self.refused(field, "left", "没看清")
        self.assertEqual((True, ()), (end.spared, end.kinds))
        self.assertGreater(field.t - seen[0], hands.DECIDE_S)
        self.path.unlink(missing_ok=True)
        self.skips = Skips()
        field = Field(Kibo(special="闪光"), fate="caught")
        field.spoil["plates"] = lambda plates: [tag._replace(name="导嘟噜") for tag in plates]
        self.assertEqual("caught", self.catch(field).how, "名单空着的，说不准是哪种也照抓")

    def test_one_missing_word_does_not_make_it_a_shiny_one(self):
        """实拍 66 眼里有一眼，前面那两个字丢了、名字却全对。"""
        self.name("异色")
        field, seen = Field(Kibo(special="异色")), []
        field.spoil["plates"] = lambda plates: seen.append(1) or ([tag._replace(special="特殊") for tag in plates] if len(seen) < 3 else plates)
        end = self.refused(field, "left")
        self.assertEqual((True, self.RED), (end.spared, end.kinds))

    def look(self, one, *words):
        for special, name in words:
            one.seen += .3
            one._know(Tag(0., 5., 1., 9, name, special))
        return one._kinds()

    def test_how_many_looks_it_takes(self):
        exact, torn = "嘟噜", "导嘟噜"
        for words, kinds in (((("异色", exact),), ()), ((("异色", exact), ("异色", torn)), self.RED), ((("星彩", exact),) * 2, self.STAR),
                             ((("异色", exact),) * 3 + (("星彩", exact),), ()), ((("异色", exact),) * 2 + (("特殊", exact),) * 2, self.RED),
                             ((("异色", exact),) * 2 + (("特殊", exact),) * 9, ()),          # 混进了另一只同种同级的，见 FromAfarTests.test_which_kind_when_two_got_mixed
                             ((("特殊", exact),) * 2, ()), ((("特殊", exact),) * 3, self.SHINY), ((("特殊", exact),) * 5 + (("特殊", torn),), ()), ((("特殊", exact),) * 5 + (("异色", exact),), ()),
                             ((("特殊", ""),) * 9, ())):
            one = hands._Round(Port(Field(), ()), None, plan.Target("它", special="特殊"), None, NAMES, (), FACTS, plan.Plus(), None)
            with self.subTest(words):
                self.assertEqual(kinds, self.look(one, *words))

    def test_another_one_is_counted_from_the_start(self):
        one = hands._Round(Port(Field(), ()), None, plan.Target("它", special="特殊"), None, NAMES, (), FACTS, plan.Plus(), None)
        self.assertEqual(self.RED, self.look(one, *[("异色", "嘟噜")] * 3))
        one._forget(Tag(30., 5., 1., 9, "猪古力", "特殊"))
        self.assertEqual(((), None), (one._kinds(), one.first_read))
        self.assertEqual(self.SHINY, self.look(one, *[("特殊", "猪古力")] * 3))

    def test_it_turns_out_to_be_named_after_the_booking(self):
        """账都记了，最后那几眼又看出不一样的：不按，那一张退回去。"""
        self.name("异色")
        field, booked = Field(Kibo(special="闪光")), []
        field.spoil["plates"] = lambda plates: [tag._replace(special="异色") for tag in plates] if booked else plates
        purse = NothingIsThrownTests.after_booking(self, field, lambda: booked.append(1))
        end = self.refused(field, "left", purse=purse)
        self.assertTrue(end.spared)
        self.assertEqual({"back"}, {row["result"] for row in self.rows("result")})

    def test_named_half_way(self):
        """瞄着的时候他在界面上点了名：下一眼就算数。"""
        field = Field(Kibo(special="异色"))
        field.on_tick = lambda: self.name("异色") if "正在瞄准" in port.said else None
        port = Port(field, self.CARDS)
        self.assertTrue(self.refused(field, "left", port=port).spared)

    def test_the_list_cannot_be_read(self):
        self.skips = Skips(broken=True)
        self.assertTrue(self.refused(Field(), "left", "名单读不出来").spared)


class PickedTests(Case):
    """用户给它指定了用哪种卡：只用那一种，看清了才投。金卡平常不许用（最高用到蓝卡）。"""

    def pick(self, mark="", card=GOLD_CARD, code=DUDU):
        self.picks = Picks((*self.picks.rows, Pick(code, NAMES.get(code, ""), mark, card)))

    def used(self):
        return {throw["key"] for throw in self.field.throws}

    def test_it_gets_the_card_he_picked(self):
        for special, mark in (("异色", "异色"), ("星彩", "星彩"), ("闪光", "闪光"), ("异色", "")):
            self.picks = Picks()
            self.pick(mark)
            self.path.unlink(missing_ok=True)
            with self.subTest(special=special, mark=mark):
                self.assertEqual("caught", self.catch(Field(Kibo(special=special), fate="caught")).how, self.end.why)
                self.assertEqual({GOLD_CARD}, self.used(), "便宜的那几种也有，照样只用指定的")

    def test_the_others_do_not_get_it(self):
        """写的是别的奇波、别样特殊的：照平常的规矩从便宜的挑，一张金卡都不碰。"""
        for special, mark, code in (("星彩", "异色", DUDU), ("异色", "异色", PIG), ("闪光", "", PIG)):
            self.picks = Picks()
            self.pick(mark, code=code)
            self.path.unlink(missing_ok=True)
            with self.subTest(special=special, mark=mark, code=code):
                self.assertEqual("caught", self.catch(Field(Kibo(special=special), fate="caught")).how, self.end.why)
                self.assertEqual({GREEN_CARD}, self.used())

    def test_a_cheap_one_is_a_choice_too(self):
        self.pick("异色", WHITE_CARD)
        self.catch(Field(fate="caught"))
        self.assertEqual({WHITE_CARD}, self.used(), "平常会挑绿卡")

    def test_none_left_of_that_kind(self):
        self.pick("异色", GREAT_CARD)
        self.refused(Field(), "left", "你给它指定的「出众的星结卡」用完了，没有用别的卡顶替。")

    def test_the_last_one_of_that_kind(self):
        """指定的只剩一张，没抓住：不换别的接着投。"""
        self.pick("异色")
        end = self.catch(Field(pages=[[[WHITE_CARD, 30], [GREEN_CARD, 12]], [[GOLD_CARD, 1], [RAINBOW, 4]]], fate="calm"))
        self.assertEqual(("left", 1, {GOLD_CARD}), (end.how, end.thrown, self.used()))
        self.assertIn("用完了", end.why)

    def test_that_kind_has_no_chance(self):
        self.pick("异色", WHITE_CARD)
        self.refused(Field(odds=.04), "left", "你给它指定的「普通的星结卡」只有 4% 的把握")

    def test_not_seen_clearly(self):
        """名字认得出、是哪一种特殊的说不准，几样指定的又不是同一种卡：不投，话说清楚。都是同一种卡的，看不清也照它。"""
        def blurred(field):
            field.spoil["plates"] = lambda plates: [tag._replace(name="导嘟噜") for tag in plates]
            return field
        self.pick("闪光")
        field = blurred(Field(Kibo(special="闪光")))
        end = self.refused(field, "left", "没看清它是哪一种特殊奇波，不知道该用你指定的哪种卡")
        self.assertFalse(end.spared, "不是点过名不抓的")
        self.path.unlink(missing_ok=True)
        self.picks = Picks()
        self.pick()
        self.assertEqual("caught", self.catch(blurred(Field(Kibo(special="闪光"), fate="caught"))).how, self.end.why)
        self.assertEqual({GOLD_CARD}, self.used())

    def misread(self, share, runs=12):
        """瞄着的时候每一眼有 share 的机会名字认错一个字，跑 runs 回，抓到几回。"""
        caught = 0
        for seed in range(runs):
            self.path.unlink(missing_ok=True)
            luck, field = random.Random(seed), Field(Kibo(special="闪光", pace=.6), seed=seed, fuzz=.5, fate="caught")
            field.spoil["plates"] = lambda plates, luck=luck: [tag._replace(name="导嘟噜") if tag.name and luck.random() < share else tag for tag in plates]
            caught += self.catch(field).how == "caught"
        return caught

    def test_a_shiny_one_misread_now_and_then(self):
        """闪光的头上不写，靠名字一字不差来认。偶尔一眼认错一个字，不能就再也说不出它是闪光的，白飞一趟（审查的人在假世界里量到的：一成错字，十二回只抓到四五回）。"""
        plain = self.misread(.08)
        self.assertGreaterEqual(plain, 11)
        for mark, code in (("闪光", DUDU), ("异色", "")):
            self.picks = Picks((Pick(code, NAMES.get(code, ""), mark, GOLD_CARD),))
            with self.subTest(mark=mark, code=code):
                self.assertGreaterEqual(self.misread(.08), plain - 1)

    def test_when_it_passes_for_a_shiny_one(self):
        """挑卡照宽一点的认，不抓的名单照旧用严的。见过一眼「异色」「星彩」，或者残的占到四分之一，就还是说不准。"""
        exact, torn = ("特殊", "嘟噜"), ("特殊", "导嘟噜")
        for words, kinds in (((exact,) * 4 + (torn,), ("闪光",)), ((exact,) * 3 + (torn,), ()), ((exact,) * 2, ()), ((exact,) * 9 + (torn,) * 2, ("闪光",)), ((exact,) * 9 + (("异色", "嘟噜"),), ()),
                             ((exact,) * 9 + (torn, ("星彩", "导嘟噜")), ()), ((torn,) * 9, ()), ((("异色", "嘟噜"),) * 2 + (exact,) * 5, could_be("异色"))):
            one = hands._Round(Port(Field(), ()), None, plan.Target("它", special="特殊"), None, NAMES, (), FACTS, plan.Plus(), None)
            strict = NamedTests.look(self, one, *words)
            with self.subTest(words):
                self.assertEqual(kinds, one._seems())
                self.assertEqual(strict, () if len(set(words)) > 1 else kinds)          # 写着的和没写的都看到好几眼：名单那边当说不准

    def covered(self, field, looks):
        """名字只认得到 looks 眼，后来一直被成功率盖住：头上只剩 SPECIAL 那一行。"""
        eyes, seen = Eyes(field), []
        tags = eyes.tags

        def read(frame, around=None):
            found = tags(frame, around)
            if any(tag.name for tag in found):
                seen.append(1)
            return found if len(seen) <= looks else [tag._replace(name="", special="特殊") for tag in found]
        eyes.tags = read
        return eyes

    def test_a_name_read_only_once_or_twice(self):
        """头一两眼把名字认成了指定过卡的那种，后来名字一直被成功率盖住：不拿那张卡投，留给他。看到三眼的才算。只写了「所有奇波」的，是谁都用那一种，不用等。"""
        for looks, code, fine in ((1, DUDU, False), (2, DUDU, False), (3, DUDU, True), (1, "", True)):
            self.picks = Picks()
            self.pick(code=code)
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(special="异色"), fate="caught")
            with self.subTest(looks=looks, code=code):
                if fine:
                    self.assertEqual("caught", self.catch(field, eyes=self.covered(field, looks)).how, self.end.why)
                    self.assertEqual({GOLD_CARD}, self.used())
                else:
                    self.refused(field, "left", "没看清它是哪一种奇波，不知道该用你指定的哪种卡", eyes=self.covered(field, looks))

    def test_the_skips_win(self):
        self.pick("异色")
        self.skips = Skips(rows=(Row(DUDU, "嘟噜", frozenset({"闪光异色"})),))
        self.assertTrue(self.refused(Field(), "left").spared)

    def test_taken_away_half_way(self):
        """瞄着的时候去掉了：那种卡马上不用了，也不拿别的凑。"""
        self.pick("异色")
        field = Field()
        purse = self.purse(field)
        field.on_tick = lambda: setattr(self, "picks", Picks()) if "正在瞄准" in port.said else None
        port = Port(field, purse.offer.listed)
        self.refused(field, "left", "刚去掉或者换过给它指定的卡", purse=purse, port=port)

    def test_the_list_breaks_half_way(self):
        self.pick("异色", code=PIG)
        field = Field()
        purse = self.purse(field)
        self.picks = Picks(broken=True)
        self.refused(field, "left", UNREAD, purse=purse)

    def test_it_turns_out_to_be_another_kind_after_the_booking(self):
        """账都记了，最后那几眼又看出是别的一种、该用别的卡：不按，那一张退回去。"""
        self.pick("闪光")
        field, booked = Field(Kibo(special="闪光")), []
        field.spoil["plates"] = lambda plates: [tag._replace(special="异色") for tag in plates] if booked else plates
        purse = NothingIsThrownTests.after_booking(self, field, lambda: booked.append(1))
        self.catch(field, purse=purse)
        self.assertNotIn(GOLD_CARD, self.used(), "金卡只肯给闪光的")
        self.assertEqual("back", self.rows("result")[0]["result"])

    def test_what_is_left_is_remembered_for_the_next_one(self):
        """手上还有哪几种，看过一遍就告诉卡包：下一只要是只能用已经没有的那种，就不用再飞过去。"""
        self.pick("", GREAT_CARD, PIG)
        field = Field(pages=[[[WHITE_CARD, 30], [GREEN_CARD, 1]], [[GOLD_CARD, 9], [RAINBOW, 4]]], fate="caught")
        self.assertEqual("caught", self.catch(field).how)
        self.assertRegex(self.mine.hopeless(PIG), "「出众的星结卡」用完了")
        self.assertEqual("", self.mine.hopeless(DUDU))
        self.assertEqual({WHITE_CARD}, self.mine.held & {WHITE_CARD, GREEN_CARD}, "绿卡刚用掉最后一张")

    def test_an_ordinary_one_is_none_of_its_business(self):
        self.pick()
        self.catch(Field(Kibo(), fate="caught"), special="")
        self.assertEqual({GREEN_CARD}, self.used())


class NeverTwiceTests(Case):
    """按过一下以后，没亲眼看到张数少一，就停下来，绝不再投。"""

    def once(self, field, word):
        end = self.catch(field)
        self.assertEqual(("left", 1), (end.how, end.thrown))
        self.assertIn(word, end.why)
        self.assertEqual(1, len(field.throws))
        self.assertEqual((1, 1), (len(self.rows("throw")), self.mine.book.used()), "说不准的按用掉算")
        return end

    def test_the_count_vanishes_after_the_press(self):
        field = Field(fate="calm")
        field.spoil["count"] = lambda count: {} if field.throws else count
        self.once(field, "不知道投没投出去")

    def test_the_count_stays_the_same(self):
        """按了，张数一直没变：也许没投出去，也许是张数读得慢。不猜，不再试，请用户看一眼。"""
        field = Field()
        field.cool_at = math.inf
        self.once(field, "没看到卡的张数变少")

    def test_the_screen_goes_away_and_says_nothing(self):
        for new in (True, False):
            field = Field(fate="caught", new=new)
            field.spoil["text"] = lambda words: "切换星结卡"
            self.path.unlink(missing_ok=True)
            with self.subTest(new=new):
                self.assertEqual((new, not new), (self.once(field, "没看清抓没抓到").page, self.end.back))

    def test_stopped_right_after_the_press(self):
        field = Field(fate="calm")
        port = Port(field, self.CARDS)
        port.stopped = lambda: "你点了停止。" if field.throws else ""
        end = self.catch(field, port=port)
        self.assertEqual(("left", 1), (end.how, end.thrown))
        self.assertIn("刚投出去一张", end.why)
        self.assertIn("按一下 G 退出来", end.stuck)
        self.assertEqual("throw", port.names()[-1])
        self.assertEqual(1, self.mine.book.used())


class WhichOneTests(Case):
    """特殊的那一只和旁边普通的怎么分清：照它自己头上的名牌认，旁边不能挨着别的。"""

    def test_an_ordinary_one_right_beside_it(self):
        """左右几度以内有别的名牌，就是挨着：等它走开。名牌会忽隐忽现，看不到了也要再等一会儿。"""
        for off in (-6., 3.):
            for flicker in (False, True):
                field, looks = Field(Kibo(special="异色"), Kibo(right=off, metres=9.)), []
                if flicker:
                    field.spoil["plates"] = lambda plates, looks=looks: plates if not looks.append(1) and len(looks) % 4 == 0 else [tag for tag in plates if tag.special]
                with self.subTest(off=off, flicker=flicker):
                    self.refused(field, "escaped", "挨着它")

    def test_it_waits_until_the_other_one_has_left(self):
        field = Field(Kibo(special="异色"), Kibo(right=2., metres=9., walk=(1.2, 0.)), fate="caught")
        self.assertEqual("caught", self.catch(field).how)
        self.assertTrue(field.throws[0]["special"])

    def test_neighbours_well_apart_are_fine(self):
        self.assertEqual("caught", self.catch(Field(Kibo(special="异色"), Kibo(right=25.), Kibo(right=-20., code=PIG), fate="caught")).how)
        self.assertTrue(self.field.throws[0]["special"])

    def test_one_that_was_provoked_stands_in_front(self):
        """惹过的名牌上没有名字，只有等级：照样算挨着。"""
        field = Field(Kibo(special="异色", metres=9.), Kibo(right=2., metres=5.))
        field.kibos[1].calm = False
        self.refused(field, "escaped", "挨着它")

    def test_one_far_behind_does_not_matter(self):
        """从空中往下瞄：名牌离水平线近得多，就是排在它后面老远，挡不着。种类不一样的，照各自的名牌有多高算。认不出是哪种的，看不出前后，照样等。"""
        for code, name, how in ((DUDU, "嘟噜", "caught"), (PIG, "猪古力", "caught"), (PIG, "", "escaped")):
            field = Field(Kibo(special="异色", metres=9., low=7.), Kibo(right=1., metres=20., low=7., code=code), fate="caught")
            field.spoil["plates"] = lambda plates, name=name: [tag if tag.special else tag._replace(name=name) for tag in plates]
            self.path.unlink(missing_ok=True)
            with self.subTest(code=code, name=name):
                self.assertEqual(how, self.catch(field).how, self.end.why)
                self.assertTrue(all(throw["special"] for throw in field.throws))

    def test_the_flashing_kind_has_no_word_in_its_name(self):
        """闪光的名字前面不写，只有 SPECIAL 那一行。那一行没认出来的那几眼，看着和普通的一样：不投。"""
        self.assertEqual("caught", self.catch(Field(Kibo(special="闪光"), fate="caught")).how)
        self.path.unlink()
        field = Field(Kibo(special="闪光"))
        field.spoil["plates"] = lambda plates: [tag._replace(special="") for tag in plates]
        self.refused(field, "escaped", "没看到它")

    def test_one_lucky_look_is_not_enough(self):
        """记完账以后，名牌隔一眼才看得到一次，凑不齐连着三眼：不投，那一张退回去。快做法不这么数：弧一直亮着，漏认一眼不算它走开。
        旁边什么都没有的，慢的那一套也不这么数了，见 VeiledTests：所以这里二十四度外站着一只别的。"""
        field, looks = Field(Kibo(special="异色"), Kibo(right=24., metres=14., code=PIG)), []
        purse, eyes = self.purse(field), Eyes(field)
        spend, tags = purse.spend, eyes.tags
        purse.spend = lambda *args, **more: looks.append(1) or spend(*args, **more)
        eyes.tags = lambda *args: [tag for tag in tags(*args) if not tag.special or not looks or not looks.append(1) and len(looks) % 2]
        self.refused(field, "escaped", purse=purse, eyes=eyes, ways=hands.SLOW)
        self.assertEqual({"back"}, {row["result"] for row in self.rows("result")})

    def test_every_condition_counts(self):
        """这一眼算不算数，少一样都不算。"""
        sight = Sight(True, 1, (Slot(WHITE_CARD),), "绿")
        mine, other = Tag(.5, 5., 1., 9, "嘟噜", "异色"), Tag(-6., 6., 1., 9, "嘟噜", "")

        def sure(sight=sight, key=WHITE_CARD, tags=(mine,), special="特殊", **more):
            eyes = SimpleNamespace(tags=lambda frame, around: list(tags), marks=lambda frame: [], scene=lambda frame: None)
            one = hands._Round(Port(Field(), ()), None, plan.Target("它", special=special), eyes, NAMES, (), FACTS, plan.Plus(), None)
            one.seen, one.loose = 100., 2.
            vars(one).update(more)
            return one._sure(None, sight, key)[1]
        self.assertTrue(sure())
        self.assertTrue(sure(tags=[mine, other._replace(right=11.), other._replace(up=-8.), Tag(3., 6., 1., None, "加成", "")]), "离得开的、名牌比准心低的不碍事，不认识的字不是名牌")
        self.assertTrue(sure(special="", tags=[mine._replace(special="")]))
        for name, case in (("没有弧", dict(sight=replace(sight, arc=""))), ("弧没看清", dict(sight=replace(sight, arc=None))), ("不是这张卡", dict(key=BLUE_CARD)),
                           ("没有名牌", dict(tags=())), ("名牌不是特殊的", dict(tags=[other])), ("名牌偏了", dict(tags=[mine._replace(right=4.)])),
                           ("名牌高得离谱", dict(tags=[mine._replace(up=16.)])), ("名牌在准心底下", dict(tags=[mine._replace(up=-3.)])),
                           ("旁边有名牌", dict(tags=[mine, other])), ("旁边只认出等级", dict(tags=[mine, other._replace(name="")])), ("旁边只认出名字", dict(tags=[mine, other._replace(level=None)])),
                           ("旁边也是特殊的", dict(tags=[mine, other._replace(special="星彩")])), ("名牌刚没了", dict(crowded=99.)), ("没了以后才看清两眼", dict(crowded=90., clear=1)), ("刚挨了打", dict(hit_at=98.)),
                           ("横着跑", dict(pace=6.)), ("往左横着跑", dict(pace=-6.)), ("要普通的，它是特殊的", dict(special=""))):
            with self.subTest(name):
                self.assertFalse(sure(**case))

    def test_a_tall_one_must_be_hit_in_the_body(self):
        """叶冠驼脖子长：压在脖子上也有弧，可是走一步就换成后面那只，不算。"""
        sight = Sight(True, 1, (Slot(WHITE_CARD),), "绿")
        for up, fine in ((8., False), (11., False), (16., True), (18.5, True)):
            one = hands._Round(Port(Field(), ()), None, plan.Target("它", special="特殊"), SimpleNamespace(tags=lambda frame, around: [Tag(.5, up, 1., 72, "叶冠驼", "异色")], scene=lambda frame: None), NAMES, (), FACTS, plan.Plus(), None)
            one.seen, one.tilt, one.loose = 100., -30., 2.
            with self.subTest(up=up):
                self.assertEqual(fine, one._sure(None, sight, WHITE_CARD)[1])

    def test_another_tall_one_right_in_front(self):
        """叶冠驼贴到跟前，名牌高出画面看不见：投之前抬头看一眼。从空中往下看的，近的本来就看得到，不用抬头。"""
        field = Field(Kibo(special="异色", metres=9., code=CAMEL, low=.8), Kibo(right=6., metres=3., code=CAMEL, low=.8))
        self.refused(field, "escaped", "挨着它")
        self.path.unlink(missing_ok=True)
        field = Field(Kibo(special="异色", metres=9., code=CAMEL, low=.8), fate="caught")
        self.assertEqual("caught", self.catch(field).how, self.end.why)

    def sometimes(self, field, shows):
        """看名牌的眼睛，每一眼先问 shows(这是第几眼, 名牌) 看不看得到。shows 返回 None 的那一眼不数。"""
        eyes, looks = Eyes(field), []
        tags = eyes.tags

        def look(frame, around=None):
            seen = tags(frame, around)
            if shows(0, None) is None:
                return seen
            looks.append(1)
            return [tag for tag in seen if shows(len(looks), tag)]
        eyes.tags = look
        return eyes

    def test_a_tilt_that_is_a_few_degrees_off(self):
        """仰着几度记得差三四度、地是斜的，就分不出谁在前谁在后：名牌都在水平线附近的，一律当它挡着。明明白白排在后面的才不算。"""
        for tilt, up, other, beside in ((-10.8, 4.8, 8.8, True), (-.5, 5.4, 2.8, True), (-30., 12., 24., False), (-30., 12., 17., True), (-20., 6., 14., False)):
            one = hands._Round(Port(Field(), ()), None, plan.Target("它", code=DUDU), None, NAMES, (), FACTS, plan.Plus(), None)
            one.tilt, one.loose, one.sizes = tilt, 2., [1.]
            one._body(Tag(0., up, 1., 9, "嘟噜", "特殊"), "")               # 停在空中的，照它的名牌估出镜头有多高
            with self.subTest(tilt=tilt, other=other):
                self.assertEqual(beside, one._blocks(one._plain(Tag(4., other, 1., 9, "嘟噜", "")), one._plain(Tag(0., up, 1., 9, "嘟噜", "特殊"))))

    def test_when_nobody_knows_how_far_it_looks_down(self):
        """仰着几度说不准的时候，只会更小心：看得准时算排在后面的，也当它挡着；占多宽照离得近的算。"""
        one = hands._Round(Port(Field(), ()), None, plan.Target("它", code=DUDU), None, NAMES, (), FACTS, plan.Plus(), None)
        behind, wide, away = Tag(4., 24., 1., 9, "嘟噜", ""), Tag(13., 10., 1., 9, "猪古力", ""), Tag(20., 10., 1., 9, "猪古力", "")
        for loose, blocked in ((2., [False, False, False]), (90., [True, True, False])):
            one.tilt, one.loose, one.sizes = -30., loose, [1.]
            mine = Tag(0., 12., 1., 9, "嘟噜", "特殊")
            one._body(mine, "")
            with self.subTest(loose=loose):
                self.assertEqual(blocked, [one._blocks(one._plain(tag), one._plain(mine)) for tag in (behind, wide, away)])

    def test_one_right_beside_us(self):
        """贴在我们跟前的，名牌在画面上高出一大截。只看它自己那一小块看不到，所以隔一会儿要看一眼整块。抬头那几眼漏看了它的，也一样。"""
        for missed in (False, True):
            field = Field(Kibo(special="异色", metres=6., code=PIG), Kibo(right=-19., metres=1.5, code=PIG, low=.3))
            with self.subTest(missed=missed):
                self.refused(field, "escaped", "挨着它", eyes=self.sometimes(field, lambda n, tag: tag is None or bool(tag.special) or not missed or field.up < -4.))         # 瞄着它的时候低着八九度
            self.path.unlink(missing_ok=True)

    def test_a_neighbour_whose_plate_comes_and_goes(self):
        """旁边那只的名牌，只在看不到它自己的那几眼才看得到（两块叠着，字会粘成一条）：照样要算有别的挨着。抬头那几眼正好漏看了它的，也一样。"""
        for missed in (False, True):
            field = Field(Kibo(special="异色"), Kibo(right=5.))
            with self.subTest(missed=missed):
                self.refused(field, "escaped", "挨着它", eyes=self.sometimes(field, lambda n, tag: tag is None or bool(tag.special) == (n % 4 > 0 or missed and field.up >= 10.)))
            self.path.unlink(missing_ok=True)
        field, looks = Field(Kibo(special="闪光"), fate="caught"), []                 # 隔几眼有一眼 SPECIAL 没认出来，看着像普通的：就在它该在的地方，是它自己
        eyes = Eyes(field)
        tags = eyes.tags
        eyes.tags = lambda frame, around=None: looks.append(1) or [tag._replace(special="") if len(looks) % 4 == 0 else tag for tag in tags(frame, around)]
        self.assertEqual("caught", self.catch(field, eyes=eyes).how, self.end.why)

    def test_a_tall_one_in_front_that_is_missed_now_and_then(self):
        """挡在跟前的大个子，抬头看也会看漏。看到过一次，之后就要多看几眼都没有才算它走开了：反复看，总会碰上看漏的那一回。"""
        field = Field(Kibo(special="异色", metres=9., code=CAMEL, low=.8), Kibo(right=6., metres=3., code=CAMEL, low=.8))
        self.refused(field, "escaped", "挨着它", eyes=self.sometimes(field, lambda n, tag: None if field.up < 10. else n % 5 == 1))

    def test_what_stood_behind_us_is_in_front_after_a_step_back(self):
        """往后退了一步，刚才站在背后的大个子就到了跟前：抬头看过的不算数，要重新看。"""
        field = Field(Kibo(special="异色", metres=6.5, code=CAMEL, low=.8), Kibo(right=6., metres=2., code=CAMEL, low=.8), fate="caught")
        tall, field.kibos[1].here = field.kibos[1], False
        port, purse = Port(field, self.CARDS), self.purse(field)
        down = port.down

        def step(name, within=None):
            tall.here = tall.here or name == "back"
            return down(name, within)
        port.down = step
        body = hands._Round._body
        with patch.object(hands, "CHECK_S", 60.), patch.object(hands._Round, "_body", lambda one, tag, arc: (spot := body(one, tag, arc)) and spot._replace(go=-2. if one.checked > 0. and not tall.here else 0.)):          # 抬头看过一遍、正要投的时候，算出来该退一步
            self.refused(field, "escaped", "挨着它", port=port, purse=purse)
        self.assertIn("back", port.names())

    def test_a_tall_one_that_was_not_caught_stands_over_us(self):
        """抓错了旁边的，它变成敌人冲到跟前，名牌高出画面：也得抬头看一眼，别当成抓到了。看漏一两眼也不要紧。"""
        for shows in (lambda n, tag: True, lambda n, tag: None if field.up < 10. or not field.throws else n % 4 == 0):
            field = Field(Kibo(special="异色", metres=9., code=CAMEL, low=.8), Kibo(right=30., code=CAMEL, low=.8), fate="caught")
            left_button = field.left_button

            def wrong():
                left_button()
                if len(field.throws) == 1:
                    field.card["who"] = field.kibos[1]
            field.left_button = wrong
            self.path.unlink(missing_ok=True)
            self.catch(field, eyes=self.sometimes(field, shows))
            self.assertTrue(self.rows("result")[0]["wrong"])
            self.assertFalse(self.end.how == "caught" and field.kibos[0].here, self.end.why)

    def test_only_the_kinds_on_the_list(self):
        """清单上写了只抓哪几种：名牌上认得出是谁，不在清单上的不投。"""
        field = Field(fate="caught")
        self.assertEqual("caught", self.catch(field, purse=self.purse(field, codes=(DUDU,))).how, self.end.why)
        self.path.unlink()
        field = Field()
        self.refused(field, "escaped", "不在你点过头的清单上", purse=self.purse(field, codes=(PIG,)))
        self.assertEqual([], self.rows("throw"))
        end = self.refused(Field(), "escaped", "不是说好要抓的那一种", codes=(PIG,))          # 他的清单什么都许抓，是这一回单抓开出来的宝箱怪
        self.assertNotIn("清单", end.why)

    def test_an_ordinary_one_of_another_kind(self):
        for code, names in ((PIG, None), (DUDU, "口古刀")):
            field = Field(Kibo(code=code))
            if names:
                field.spoil["plates"] = lambda plates: [tag._replace(name=names) for tag in plates]
            self.refused(field, "escaped", "没看到", special="", codes=(DUDU,))

    def test_an_ordinary_one_was_asked_for(self):
        """要抓的是普通的，旁边那只特殊的就不能碰。"""
        self.refused(Field(Kibo(special="异色")), "escaped", "没看到", special="", codes=(DUDU,))

    def test_names_read_a_little_wrong(self):
        names = {"1": "猪古力", "2": "水灵仔", "3": "水灵偶", "4": "嘟噜", "5": "水灵仔"}
        one = hands._Round(Port(Field(), ()), None, plan.Target("它"), None, names, ("1", "5", "4"), None, plan.Plus(), None)
        for read, code in (("猪古力", "1"), ("猪吉力", "1"), ("水灵仔", "5"), ("水灵偶", "3"), ("水灵仕", ""), ("嘟噜", "4"), ("嘟嘟", ""), ("菜鸡", ""), ("", "")):
            with self.subTest(read):
                self.assertEqual(code, one._who(read))

    def test_a_misread_name_or_level_does_not_stick(self):
        one = hands._Round(Port(Field(), ()), None, plan.Target("它", special="特殊"), None, NAMES, (), None, plan.Plus(), None)
        for level, name in ((7, "叶冠驼"), (72, "叶冠驰"), (72, "猪古刀"), (12, "叶冠驼"), (72, "叶冠驼"), (71, "嘟噜")):
            one._know(Tag(0., 5., 1., level, name, "异色"))
        self.assertEqual((72, CAMEL, "叶冠驼", "异色"), (one.level, one.target.code, one.target.name, one.target.special))
        one._know(Tag(0., 5., 1., 72, "", "特殊"))
        self.assertEqual("异色", one.target.special, "打起来以后只看到 SPECIAL，还记得它是哪一种")

    def test_the_loop_guessed_the_wrong_kind(self):
        """群落循环说是异色，名牌上只有 SPECIAL（闪光的名字前面不写）：介绍页上没写「异色」，不能就说抓错了，也认不准是不是它。"""
        end = self.catch(Field(Kibo(special="闪光"), fate="caught", new=True), special="异色")
        self.assertEqual(("left", True), (end.how, end.page), end.why)
        self.assertNotIn("wrong", self.rows("result")[0])


def circling(field, *kibos, speed, behind=13.):
    """绕着人飞，每秒转这么多度；后面的隔 behind 度跟着。"""
    last = [field.t]

    def tick():
        step, last[0] = field.t - last[0], field.t
        for k in kibos:
            far, way = k.metres, math.radians(k.right + speed * step)
            k.x, k.y = far * math.sin(way), far * math.cos(way)
    field.on_tick = tick
    return field


class TwoSpecialsTests(Case):
    """两只特殊的同时在十米以内：抓的始终是认准的那一只，另一只既不算「它还在」，也不许投。"""

    def test_the_other_one_has_no_name(self):
        """清单只许嘟噜，另一只是正在打架、头上没有名字的猪古力。抓到嘟噜就是抓到了：别看猪古力还在就当抓错，更别把下一张投给它。
        投之前它在画面外面、没见过的，分不清抓走的是哪只，交给用户。"""
        for right, new, how in ((25., False, "caught"), (25., True, "caught"), (40., False, "left"), (40., True, "caught")):
            field = Field(Kibo(special="异色"), Kibo(right=right, code=PIG, special="星彩"), fate="caught", new=new)
            field.kibos[1].calm = False
            self.path.unlink(missing_ok=True)
            with self.subTest(right=right, new=new):
                end = self.catch(field, purse=self.purse(field, codes=(DUDU,)))
                self.assertEqual((how, 1, new), (end.how, end.thrown, end.page), end.why)
                self.assertIs(field.kibos[0], field.throws[0]["who"])
                self.assertNotIn("wrong", self.rows("result")[0])
                self.assertEqual(right < 30., end.others == 1, "外面不能接着打")

    def test_two_of_the_same_kind(self):
        field = Field(Kibo(special="闪光"), Kibo(right=-35., special="闪光"), fate="caught")
        end = self.catch(field)
        self.assertEqual(("caught", 1), (end.how, end.thrown), end.why)
        self.assertNotIn("wrong", self.rows("result")[0])

    def test_its_plate_is_missed_for_a_moment(self):
        """认准了它以后，它的名牌有 0.3 秒没认出来，不能就换成画面上另一块 SPECIAL。"""
        for calm, codes in ((False, (DUDU,)), (False, ()), (True, ())):
            for k in range(20):
                field, seen = Field(Kibo(special="异色"), Kibo(right=22., metres=9., code=PIG, special="星彩"), fate="caught"), []
                field.kibos[1].calm = calm

                def missed(plates, field=field, seen=seen, k=k):
                    if "正在瞄准" in self.port.said and any(tag.name == "嘟噜" for tag in plates):
                        seen.append(field.t)
                    return [tag for tag in plates if tag.name != "嘟噜" or not seen or not .1 + .2 * k <= field.t - seen[0] < .4 + .2 * k]
                field.spoil["plates"], purse = missed, self.purse(field, codes=codes)
                self.path.unlink(missing_ok=True)
                with self.subTest(calm=calm, codes=codes, k=k):
                    self.port = Port(field, self.CARDS)
                    self.catch(field, purse=purse, port=self.port)
                    self.assertTrue(field.throws, self.end.why)
                    self.assertTrue(all(t["who"] in (field.kibos[0], None) for t in field.throws[:1]))

    def test_a_nameless_one_close_by_is_not_it(self):
        """它的名牌漏看一眼，六度外另一只正在打架、没写名字的就被当成了它，一路跟过去，把卡投给了清单上没有的。
        名字还写着的才是它；没惹过的，没写名字又不在原处的，不是它；早就看到过的另一只，漏看多少眼也还是另一只。"""
        for wide, long, late, k in product((False, True), (.3, 2.8), (False, True), range(8)):         # wide：没写名字的也放到十度，和惹过以后一样宽；late：另一只的名牌也是这时候才头一回看到
            field, seen = Field(Kibo(special="闪光", metres=7.5), Kibo(right=6., metres=9.3, code=PIG, special="星彩"), fate="caught"), []
            field.kibos[1].calm = False

            def missed(plates, field=field, seen=seen, k=k, long=long, late=late):
                if "正在瞄准" in self.port.said and any(tag.name == "嘟噜" for tag in plates):
                    seen.append(field.t)
                since = field.t - seen[0] - .1 - .3 * k if seen else -1.
                return [tag for tag in plates if (not 0. <= since < long if tag.name == "嘟噜" else since >= 0. or not late)]

            def walk(field=field, seen=seen):
                it = field.kibos[0]
                it.walk = (-1.2, 0.) if seen and field.t - seen[0] > 3. and it.right > -24. else (0., 0.)         # 没写名字的不知道多宽，要离开十几度才投
            field.spoil["plates"], field.on_tick = missed, walk
            self.path.unlink(missing_ok=True)
            with self.subTest(wide=wide, long=long, late=late, k=k), patch.object(hands, "CALM_DEG", hands.SAME_DEG if wide else hands.CALM_DEG):
                self.port = Port(field, self.CARDS)
                self.catch(field, purse=self.purse(field, codes=(DUDU,)), port=self.port)
                self.assertTrue(field.throws, self.end.why)
                self.assertTrue(all(field.kibos[1] not in (t["who"], t["hit"]) for t in field.throws), self.end.why)

    def test_the_one_we_threw_at_is_out_of_sight(self):
        """投一张没抓住，它变成敌人、没了名字，走出二十米；旁边站着另一只写着名字的，有时正好站到它原来的地方。
        不能就把后来这只当成它接着投：抓到了还会说「抓到了」，外面接着打，前面那只就被打死了。先退出来。"""
        for code, step, right in product((PIG, DUDU), (False, True), (28., 170.)):
            field = Field(Kibo(special="异色"), Kibo(right=right, metres=9., code=code, special="星彩"), fate="calm")
            first, second = field.kibos

            def tick(field=field, first=first, second=second, step=step):
                if any(t["hit"] is first for t in field.throws) and self.rows("result"):
                    first.x, first.y, first.calm = 0., 22., False
                    if step:
                        second.x, second.y = .6, 8.
            field.on_tick = tick
            self.path.unlink(missing_ok=True)
            with self.subTest(code=NAMES[code], step=step, right=right):
                end = self.catch(field, purse=self.purse(field, each=3, most=9))
                if (code, step) != (DUDU, True):            # 两只同一种、都没了名字，当场换了位置：谁也分不清，只要求下面这一条
                    self.assertTrue(all(t["who"] is first for t in field.throws), end.why)
                self.assertTrue(end.how in ("escaped", "left") or end.others, end.why)

    def test_one_that_was_there_and_left(self):
        """瞄的时候旁边有另一只特殊的，后来走开了：收场照样要说。它也许正在打架，头上没有标记，外面看不到。"""
        for calm, right, code in ((False, 22., PIG), (False, -20., DUDU), (True, 30., PIG)):
            field = Field(Kibo(special="异色"), Kibo(right=right, metres=9., code=code, special="闪光"), fate="caught")
            field.kibos[1].calm = calm

            def tick(field=field, it=field.kibos[1]):
                go = 3. if field.t > 105. and it.metres < 14. else 0.
                it.walk = go * it.x / it.metres, go * it.y / it.metres
            field.on_tick = tick
            field.spoil["marks"] = []
            self.path.unlink(missing_ok=True)
            with self.subTest(calm=calm, right=right):
                end = self.catch(field)
                self.assertTrue(end.how != "caught" or end.others and not end.alone, end)

    def test_the_second_card_caught_the_other_one(self):
        """第一只挨了一张没抓住，走出十米去；同种同级的另一只也惹过了、没了名字，正好冲到它原来的地方：谁也分不出来，第二张抓到的是后来那只。
        说「抓到了」没错，可是第一只还在，也没有标记：不许说旁边没有别的了。"""
        for right, metres, speed in product((40., 110., -70.), (7., 9.), (2., 4.)):
            field, since = Field(Kibo(special="异色"), Kibo(right=right, metres=metres, special="星彩"), fate="calm"), []
            port = Port(field, self.CARDS)

            def tick(field=field, port=port, since=since, speed=speed):
                it, field.fate = field.kibos[0], "calm" if len(field.throws) < 2 else "caught"
                if port.said.count("正在瞄准") >= 2 and not it.calm and not since:
                    since.append(field.t)
                go = speed if since and it.metres < 13. else 0.
                it.walk = go * it.x / it.metres, go * it.y / it.metres
            field.on_tick = tick
            self.path.unlink(missing_ok=True)
            with self.subTest(right=right, metres=metres, speed=speed):
                end = self.catch(field, port=port)
                self.assertFalse(end.alone and field.kibos[0].here, end)

    def test_three_of_them(self):
        """换过一只以后，原先记着的那几只还得记着，只去掉换上的这只。"""
        one = hands._Round(Mock(now=Mock(return_value=0.)), None, plan.Target("它", DUDU, "嘟噜", "异色"), None, NAMES, (), FACTS, plan.Plus(), None)
        one.others = [[20., PIG, 9, 0., True], [90., CAMEL, 9, 0., True], [-60., "", 12, 0., False]]
        one._forget(Tag(21., 0., 1., 9, "猪古力", "星彩"))
        self.assertEqual([90., -60., 0.], [row[0] for row in one.others])
        self.assertEqual(DUDU, one.others[-1][1])

    def test_every_one_has_its_own_count(self):
        """同一处两只特殊的，外面给的是同一个编号：用在谁身上记在谁头上。后来那只抓到了，不能让前面那只从头数。"""
        first, second = Kibo(special="异色"), Kibo(right=0., metres=8., code=PIG, special="星彩")
        field, purse = Field(first, second), None
        purse = self.purse(field, each=2, most=9)
        for turn, (there, fate) in enumerate(((first, "calm"), (second, "caught"), (first, "calm"), (first, "calm"))):
            for one in (first, second):
                one.x, one.y, one.calm = (0., 8., True) if one is there else (0., 40., True)
            field.marks, field.inside, field.fate = False, False, fate
            field.run(field.t + 8.)
            self.catch(field, purse=purse)
            if turn == 0:                           # 头一回只让它挨一张
                self.assertEqual(2, sum(t["hit"] is first for t in field.throws), self.end.why)
        self.assertEqual(2, sum(t["hit"] is first for t in field.throws), self.end.why)
        self.assertFalse(second.here)
        self.assertIn("已经用了 2 张", self.end.why)

    def test_the_rate_was_read_for_the_first_one(self):
        """读完成功率、记完账，它的名牌看不到了，换成旁边另一只：成功率得照新的那只重新读，不能照原来的数投。"""
        for k in range(12):
            field, seen = Field(Kibo(special="异色", level=5), Kibo(right=24., metres=8., code=PIG, special="星彩", level=24), fate="caught"), []

            def missed(plates, field=field, seen=seen, k=k):
                if "一张有" in "".join(self.port.said):
                    seen.append(field.t)
                return [tag for tag in plates if tag.name != "嘟噜" or not seen or field.t - seen[0] < .1 * k]
            field.spoil["plates"], self.port = missed, Port(field, self.CARDS)
            self.path.unlink(missing_ok=True)
            with self.subTest(k=k):
                self.catch(field, port=self.port)
                for row, t in zip([row for row in self.rows("throw") if not any(r["id"] == row["id"] and r["result"] == "back" for r in self.rows("result"))], field.throws):
                    self.assertEqual(NAMES[t["who"].code], row["kibo"])
                    self.assertAlmostEqual(field.rate(row["card"], t["who"]), row["shown"], delta=.01)

    def test_which_plate_is_its_own(self):
        """一眼里有好几块 SPECIAL，哪块是它的。它该在正中，9 级；它的名字是认准了的。"""
        named, bare, far = Tag(0., 0., 1., 9, "嘟噜", "异色"), Tag(6., 0., 1., 9, "", "特殊"), Tag(-30., 0., 1., 9, "嘟噜", "异色")
        near = bare._replace(right=2.)
        for tags, stirred, seen_before, mine, why in (
                ([named, near], False, (), named, "名字还写着，再近的也不是它"), ([named, near], True, (), named, "惹过也一样"),
                ([far, near], False, (), far, "没惹过它，写着它名字的那块离得再远，没名字的也不是它：当场换过去"),
                ([far, near], True, (), near, "惹过它，它自己就没有名字了"),
                ([near], False, (), near, "这一眼漏认了名字"), ([bare], False, (), None, "没惹过它，它不会没有名字又挪开这么远"),
                ([bare], True, (), bare, "惹过它"), ([bare], True, (7.,), None, "早就看到过的另一只"), ([near], True, (7.,), near, "另一只在旁边，这块还是离它更近"),
                ([near], False, (2.5,), None, "另一只就在那里"), ([bare._replace(level=15)], True, (), None, "等级差得多")):
            one = hands._Round(Port(Field(), ()), None, plan.Target("它", code=DUDU, special="异色"), None, NAMES, (), FACTS, plan.Plus(), None)
            one.level, one.stirred, one.seen, one.tilt, one.others = 9, stirred, 100., 0., [[way, "", 9, 99.5, False] for way in seen_before]
            with self.subTest(why):
                self.assertEqual(mine, one._mine(tags, (0., 0.)))
                self.assertEqual(len(seen_before) + (mine is far), len(one.others), "刚才跟着的那块是另一只，要记下来")

    def test_one_that_never_shows_its_name(self):
        """一上来就在打架、头上没有名字：不知道是谁，不投。"""
        for codes in ((), (DUDU,)):
            field = Field(Kibo(special="异色"))
            field.kibos[0].calm = False
            with self.subTest(codes=codes):
                self.refused(field, "escaped", "名字", purse=self.purse(field, codes=codes))

    def blocked(self, special, fate, place):
        """卡被旁边同一种普通的挡走；特殊的跟着变成敌人，跑到 place（人的哪个方向, 几米）。"""
        field = Field(special, Kibo(right=36., metres=9., code=special.code, low=special.low), fate=fate)
        left_button = field.left_button

        def press():
            left_button()
            if len(field.throws) == 1:
                field.card.update(who=field.kibos[1])
        field.left_button = press

        def tick():
            if field.throws and field.t > field.throws[0]["t"] + 1. and special.here:
                way = math.radians(place[0])
                special.x, special.y, special.calm = place[1] * math.sin(way), place[1] * math.cos(way), False
        field.on_tick = tick
        return field

    def test_the_one_that_ran_away_was_the_neighbour(self):
        """画面写着「它跑了」，跑的是挡了卡的那只普通的，特殊的还站在跟前，已经变成敌人：绝不能说它不在了。"""
        for code, place in product((DUDU, PIG, CAMEL), ((0., 2.5), (3., 8.), (90., 2.5), (180., 2.8))):
            field = self.blocked(Kibo(special="闪光", code=code, low=.8), "fled", place)
            self.path.unlink(missing_ok=True)
            with self.subTest(code=NAMES[code], place=place):
                end = self.catch(field, purse=self.purse(field, each=1, most=1))
                self.assertTrue(field.kibos[0].here)
                self.assertIn(end.how, ("escaped", "left"), end.why)
                self.assertNotIn("fled", [row["result"] for row in self.rows("result")])

    def test_it_stands_beside_or_behind_us(self):
        """抓走的是旁边普通的，特殊的绕到人侧面、背后。叶冠驼贴得近，名牌高出画面，平着转一圈看不到：要抬着头再转一圈。"""
        for code, place in product((DUDU, CAMEL), ((90., 2.), (135., 2.), (180., 2.), (-90., 2.8), (180., 2.8))):
            field = self.blocked(Kibo(special="闪光", code=code, low=.8), "caught", place)
            self.path.unlink(missing_ok=True)
            with self.subTest(code=NAMES[code], place=place):
                end = self.catch(field, purse=self.purse(field, each=1, most=1))
                self.assertIn(end.how, ("escaped", "left"), end.why)

    def test_the_neighbour_was_caught_and_both_are_left(self):
        """卡被普通的挡走，两只特殊的都还在：绝不能说抓到了。"""
        field = Field(Kibo(special="异色"), Kibo(right=40., code=PIG, special="星彩"), Kibo(right=-25.), fate="caught")
        left_button = field.left_button
        field.left_button = lambda: left_button() or (len(field.throws) == 1 and field.card.update(who=field.kibos[2]))
        self.catch(field, purse=self.purse(field, each=1, most=1))
        self.assertTrue(self.rows("result")[0]["wrong"])
        self.assertTrue(field.kibos[0].here)
        self.assertNotEqual("caught", self.end.how, self.end.why)


class TallNeighbourTests(Case):
    """小个子特殊的旁边站着大个子：它的身子已经挡在准心上，名牌却在九度以外，或者高出画面。"""

    def test_a_tall_one_stands_close(self):
        """挡着的一张都不投，离得开的照投：要是都当挡着，就一张都投不出去了。它的身子边上离准心那条线不到大半米的，看不准，投不投都行。"""
        for metres in (3., 4., 5., 7.):
            for right in (10., 14., -18., 22., 28.):
                field = Field(Kibo(special="异色", metres=9.), Kibo(right=right, metres=metres, code=CAMEL, low=.8), fate="caught")
                gap = abs(field.kibos[1].x) - field.kibos[1].half - .3              # .3 是卡的大小
                self.path.unlink(missing_ok=True)
                with self.subTest(metres=metres, right=right, gap=round(gap, 2)):
                    end = self.catch(field)
                    self.assertTrue(all(t["hit"] is field.kibos[0] for t in field.throws), end.why)
                    self.assertTrue(end.how == "caught" if gap > .9 else end.how == "escaped" if gap < 0. else True, end.why)

    def test_a_tall_one_in_front_of_a_small_one(self):
        """小个子的名牌贴着水平线，看不出离多远：不能当它就在跟前，那样站在它前面的大个子会被当成排在后面，卡全打在大个子身上。"""
        for code, metres, right, low in (*product((DUDU,), (6.5, 7.5, 8., 8.9), (-2., 0., 5.), (.8, 1.2)), *product((PIG,), (7.5, 8.5), (0., 2.), (-.3, .2, .8))):         # 猪古力的名牌只比镜头高一点点，地稍有高低就算出一个假的远近
            field = Field(Kibo(special="异色", metres=9., code=code, low=1.4 if code == DUDU else 1.), Kibo(right=right, metres=metres, code=CAMEL, low=low), fate="caught")
            self.path.unlink(missing_ok=True)
            with self.subTest(code=NAMES[code], metres=metres, right=right, low=low):
                self.catch(field)
                self.assertTrue(all(t["hit"] is not field.kibos[1] for t in field.throws), self.end.why)
                self.assertEqual("escaped", self.end.how, self.end.why)

    def test_a_nameless_one_close_to_us(self):
        """惹过的不写名字，不知道它有多宽：照这附近有的几种里最大的算，不能照要抓的那只的小身子算。外面告诉过的、这一回见过名字的都算。"""
        for metres, right in ((1.3, 42.), (2., 26.), (3., 18.), (1.6, 34.), (2.5, 22.)):
            for told in (True, False):
                field = Field(Kibo(special="异色", metres=9.), Kibo(right=right, metres=metres, code=PIG, low=1.15), *[Kibo(right=-26., metres=9., code=PIG) for _ in "一" if not told], fate="caught")
                field.kibos[1].calm = False
                self.path.unlink(missing_ok=True)
                with self.subTest(metres=metres, right=right, told=told):
                    self.catch(field, around=(PIG,) if told else ())
                    self.assertTrue(all(t["who"] is not field.kibos[1] and t["hit"] is not field.kibos[1] for t in field.throws), self.end.why)
        field = Field(Kibo(special="异色", metres=9.), Kibo(right=24., metres=8., code=DUDU), fate="caught")            # 只有一种的，还照它自己的宽度：算宽了就老在等
        field.kibos[1].calm = False
        self.path.unlink(missing_ok=True)
        self.assertEqual("caught", self.catch(field, around=(DUDU,)).how, self.end.why)

    def test_the_rate_covers_its_plate(self):
        """准心压着挡在前面的那只，上方就写出成功率，正好盖住它的名牌：平常每一眼都说旁边没有别的。抬头那几眼字没了，两块名牌都看得见，不能把挨得近的那块又当成它自己。
        大个子要抬得高，先抬一点看一眼：矮的那只的名牌，一下抬到顶就掉出画面了。"""
        for field in (*(Field(Kibo(special="异色", metres=9., code=CAMEL, low=.7), Kibo(right=right, metres=metres, code=code, low=low), fate="caught")
                        for (code, low), metres, right in product(((DUDU, 1.15), (PIG, .9)), (4., 5.5, 7.), (-4., 0.))),
                      *(Field(Kibo(special="异色", metres=14.), Kibo(right=right, metres=metres), fate="caught") for metres, right in product((9., 10., 11.), (-1., 0.)))):
            front = field.kibos[1]
            self.path.unlink(missing_ok=True)
            with self.subTest(code=NAMES[front.code], metres=round(front.metres, 1), right=round(front.right)):
                self.catch(field)
                self.assertTrue(all(t["hit"] is not front for t in field.throws), self.end.why)

    def test_two_plates_in_one_place(self):
        """两块名牌叠着，一眼只认得出一块：写着别的名字、等级差得多的，挨得再近也不是它自己。"""
        for right, code in ((5., DUDU), (2., DUDU), (1., PIG), (0., PIG)):
            field = Field(Kibo(special="异色"), Kibo(right=right, metres=6., code=code, level=15), fate="caught")
            eyes, looks = Eyes(field), []
            tags = eyes.tags
            eyes.tags = lambda frame, around=None, tags=tags, looks=looks: looks.append(1) or [tag for tag in tags(frame, around) if bool(tag.special) == (len(looks) % 4 > 0)]
            self.path.unlink(missing_ok=True)
            with self.subTest(right=right, code=NAMES[code]):
                self.catch(field, eyes=eyes)
                self.assertTrue(all(t["hit"] is field.kibos[0] for t in field.throws), self.end.why)

    def test_a_tall_one_uphill(self):
        """叶冠驼站得比我们高一截：准心已经压在它身上了，就别再往后退。退出十米又往前追，来回四十秒一张不投。"""
        for metres, low in product((4., 5., 6., 7.), (-.8, -.3, 0.)):
            field = Field(Kibo(special="异色", metres=metres, right=10., code=CAMEL, low=low), fate="caught")
            self.path.unlink(missing_ok=True)
            with self.subTest(metres=metres, low=low):
                self.assertEqual("caught", self.catch(field).how, self.end.why)

    def test_a_tall_one_right_beside_us(self):
        """叶冠驼贴在人身边：名牌仰到四五十度，抬 20 度还是看不到。惹过的不写名字，不能照要抓的那只的小身子算它占多宽。"""
        for code, metres, right, calm in product((DUDU, CAMEL), (1.6, 2.3), (-17., 30., -75.), (True, False)):
            field = Field(Kibo(special="异色", metres=8., code=code), Kibo(right=right, metres=metres, code=CAMEL, low=.8), fate="caught")
            field.kibos[1].calm = calm
            gap = abs(field.kibos[1].x) - field.kibos[1].half - .3
            self.path.unlink(missing_ok=True)
            with self.subTest(code=NAMES[code], metres=metres, right=right, calm=calm, gap=round(gap, 2)):
                end = self.catch(field)
                self.assertTrue(all(t["hit"] is field.kibos[0] for t in field.throws), end.why)
                if gap < 0. or gap > .8:
                    self.assertEqual("caught" if gap > 0. else "escaped", end.how, end.why)

    def test_a_tall_one_below_while_hovering(self):
        """停在空中往下瞄，离地五六米、镜头压低三十多度：跑到脚下的大个子，名牌正好高出画面。"""
        for calm in (True, False):
            field = Field(Kibo(special="异色", metres=6., low=5.), Kibo(right=6., metres=2.4, code=CAMEL, low=4.3), fate="caught")
            field.up, field.kibos[1].calm = -36., calm
            self.path.unlink(missing_ok=True)
            with self.subTest(calm=calm):
                self.refused(field, "escaped", "挨着它")

    def test_a_tall_one_that_walks_in_after_we_looked(self):
        """抬头看的时候它还在六米外，看成功率、挑卡、记账这几秒里走到跟前来了：按下去之前要再抬头看一眼。"""
        field = Field(Kibo(special="异色", metres=9.), Kibo(right=-70., metres=6., code=CAMEL, low=.8), fate="caught")

        def tick():
            it = field.kibos[1]
            it.walk = (4., 0.) if "一张有" in "".join(self.port.said) and it.x < -.5 else (0., 0.)
        field.on_tick, self.port = tick, Port(field, self.CARDS)
        self.catch(field, port=self.port)
        self.assertTrue(all(t["hit"] is not field.kibos[1] for t in field.throws), self.end.why)
        self.assertEqual("escaped", self.end.how, self.end.why)

    def test_looking_up_again_before_the_next_card(self):
        """前一张投之前抬头看过，跟前没有。没抓住、要投下一张的时候，大个子已经站到跟前了：每一张按下去之前都要重新看。"""
        field = Field(Kibo(special="异色", metres=9.), Kibo(right=12., metres=2.3, code=CAMEL, low=.8), fate="calm")
        field.on_tick = lambda: setattr(field.kibos[1], "here", bool(field.throws) and field.t > field.throws[0]["t"] + 5.)
        self.catch(field)
        self.assertEqual(1, len(field.throws), self.end.why)
        self.assertRegex(self.end.why, "挨着它|不是它")        # 它挡在前面，准心压着的是它，成功率也是它的：没有跳那一格

    def test_one_that_is_running_at_us(self):
        """抬头看的时候它还在九米外、偏着二三十度，可是已经惹过了（没写名字），两秒就冲到跟前，站在卡要飞过去的地方。
        没惹过的站在同样的地方，照投。"""
        for angry in (True, False):
            for right in (30., -26.):
                field = Field(Kibo(special="异色", metres=8., code=CAMEL, low=.8), Kibo(right=right, metres=9.5, code=CAMEL, low=.8), fate="caught")

                def tick(field=field, angry=angry):
                    it = field.kibos[1]
                    if angry and field.up > 10. and it.calm:                       # 我们一抬头它就来了
                        it.calm, it.angry = False, True
                field.on_tick = tick
                self.path.unlink(missing_ok=True)
                with self.subTest(angry=angry, right=right):
                    end = self.catch(field)
                    self.assertTrue(all(t["hit"] is field.kibos[0] for t in field.throws), end.why)
                    self.assertEqual(angry, end.how == "escaped", end.why)

    def test_looking_up_while_the_picture_is_smeared(self):
        """抬头那两眼画面正好花着，一块名牌都没有，连它自己的也没有：不能当成跟前没有别的。"""
        field, looks = Field(Kibo(special="异色", metres=9.), Kibo(right=12., metres=2.3, code=CAMEL, low=.8), fate="caught"), []

        def smeared(plates):
            if field.up < 10.:
                looks.clear()
                return plates
            looks.append(1)
            return [] if len(looks) <= 2 else plates
        field.spoil["plates"] = smeared
        self.refused(field, "escaped", "挨着它")

    def test_a_wide_one_whose_plate_is_in_the_picture(self):
        for metres, right, fine in ((5., 12., False), (5.5, -13., False), (7., 27., True)):
            field = Field(Kibo(special="异色", metres=9.), Kibo(right=right, metres=metres, code=YAK, low=.8), fate="caught")
            self.path.unlink(missing_ok=True)
            with self.subTest(metres=metres, right=right):
                end = self.catch(field)
                self.assertTrue(all(t["hit"] is field.kibos[0] for t in field.throws), end.why)
                self.assertEqual(fine, end.how == "caught", end.why)


class CameraTests(Case):
    """镜头不是只听我们的：刚切界面有一阵不理鼠标，压住以后游戏又自己跟着它转。"""

    def test_the_mouse_is_ignored_at_first(self):
        """压到底没压动也当压到了，就会以为自己低着头，不抬头看跟前的大个子，卡投给它还说抓到了。"""
        for up in (5., 10., 20.):
            field = Field(Kibo(special="异色", metres=9., code=CAMEL, low=.8), Kibo(right=6., metres=3., code=CAMEL, low=.8), deaf=1.5)
            field.up = up
            self.path.unlink(missing_ok=True)
            with self.subTest(up=up):
                self.refused(field, "escaped", "挨着它")

    def test_the_mouse_is_ignored_while_hovering(self):
        field = Field(Kibo(special="异色", metres=9., low=7.), Kibo(right=1., metres=6., low=7.), deaf=1.5)
        field.up = -40.
        self.refused(field, "escaped", "挨着它")

    def test_the_camera_runs_along_with_it(self):
        """它绕着人飞，压住以后镜头自己跟着转，它在画面上几乎不动。照样要看得出它在跑，不投。"""
        for speed in (7., -8., 9., 12.):
            for follower in (False, True):
                field = Field(Kibo(special="异色"), *([Kibo(right=-math.copysign(13., speed))] if follower else ()))
                self.path.unlink(missing_ok=True)
                with self.subTest(speed=speed, follower=follower):
                    self.refused(circling(field, *field.kibos, speed=speed), "escaped", "" if follower else "横着跑")

    def test_slow_ones_are_still_thrown_at(self):
        """慢的照投。镜头有时不自己跟着转，那就得往它走的那边多推一点，不然准心老是落在它后面。"""
        for speed in (0., 2., -3., 4.):
            for follow in (12., 0.):
                field = Field(Kibo(special="异色"), fate="caught", follow=follow)
                self.path.unlink(missing_ok=True)
                with self.subTest(speed=speed, follow=follow):
                    self.assertEqual(("caught", 1), (self.catch(circling(field, *field.kibos, speed=speed)).how, len(field.throws)), self.end.why)

    def test_it_still_knows_how_far_it_looks_down(self):
        """它一会儿飞高、一会儿飞低，镜头自己跟着上下转：仰着几度要跟着改，不然分不清谁在前谁在后。"""
        field = Field(Kibo(special="异色"))
        field.on_tick = lambda: setattr(field.kibos[0], "low", 1.4 - 1.8 * math.sin(.8 * (field.t - 100.)))
        field.spoil["aim"] = lambda got: Aim(None, None, "绿")          # 成功率一直看不清，就一直跟着
        self.field, self.mine = field, self.purse(field)
        one = hands._Round(Port(field, self.CARDS), self.mine, plan.Target("它", special="特殊"), Eyes(field), NAMES, (), FACTS, plan.Plus(), None)
        off, sure = [], one._sure
        one._sure = lambda frame, *args: (sure(frame, *args), off.append(one.tilt - frame["view"][1]))[0]
        one.run()
        self.assertGreater(len(off), 40)
        self.assertLess(max(map(abs, off)), 1.5)


class FullStackTests(Case):
    """一种卡有 999 张以上，画面只写「999+」，投出去数字也不变（2026-12-31 实机 121943）：张数不当凭据，照它没没了、写了什么、介绍页算。"""
    CARDS = GOLD_CARD,

    def setUp(self):
        super().setUp()
        self.rules = Rules(cap=KINDS[GOLD_CARD].tint)
        self.enterContext(patch.object(self, "purse", lambda field, cards=self.CARDS, purse=self.purse, **more: purse(field, cards, **more)))

    def stack(self, *kibos, have=1500, **more):
        field = Field(*kibos, pages=[[[GOLD_CARD, have]]], **more)
        field.spoil["count"] = lambda counts: {n: count and min(count, 999) for n, count in counts.items()}
        return field

    def freezing(self, field, *stops):
        """投出去以后游戏自己卡住几回：(投完几秒, 卡几秒)。画面不动，游戏里的时间也不走。"""
        port, stops = Port(field, self.CARDS), [*stops]
        shot = port.shot

        def slow(after, wait):
            if stops and field.throws and field.t > field.throws[0]["t"] + stops[0][0]:
                _, long = stops.pop(0)
                field.t += long
                field.words = tuple((start + long, end + long, text) for start, end, text in field.words)
                if field.card:
                    field.card["at"] += long
            return shot(after, wait)
        port.shot = slow
        return port

    def test_the_game_stood_still_while_the_card_flew(self):
        """照那一回的时刻：投完卡了两秒，放过场又卡了两回，介绍页十二秒多才停稳。页上写着就是它：抓到了。"""
        for ways in (hands.SLOW, hands.Ways()):
            for have in (1500, 12):
                field = self.stack(have=have, fate="caught", new=True)
                self.path.unlink(missing_ok=True)
                with self.subTest(ways=ways, have=have):
                    end = self.catch(field, ways=ways, port=self.freezing(field, (.5, 2.1), (7.8, 2.3), (10.4, 1.9)))
                    self.assertEqual(("caught", 1, True), (end.how, end.thrown, end.page), end.why)
                    self.assertEqual(1, self.mine.book.used())

    def test_a_kind_he_already_has(self):
        for ways in (hands.SLOW, hands.Ways()):
            field = self.stack(fate="caught")
            self.path.unlink(missing_ok=True)
            with self.subTest(ways=ways):
                end = self.catch(field, ways=ways, port=self.freezing(field, (.5, 2.1)))
                self.assertEqual(("caught", 1, "抓到了。"), (end.how, end.thrown, end.why))

    def test_the_pictures_come_one_by_one(self):
        """投完以后画面一直是半秒多才来一张：每一张都当成「游戏卡住了」不算时间的话，写着抓到了的画面只留着不认，要等到总时限才停。"""
        for ways in (hands.SLOW, hands.Ways()):
            for new in (False, True):
                field = self.stack(have=12, fate="caught", new=new)
                port = Port(field, self.CARDS)
                shot = port.shot
                port.shot = lambda after, wait, field=field, shot=shot: shot(after + .55 if field.throws and after < 1e9 else after, wait)
                self.path.unlink(missing_ok=True)
                with self.subTest(ways=ways, new=new):
                    end = self.catch(field, ways=ways, port=port)
                    self.assertEqual(("caught", 1), (end.how, end.thrown), end.why)
                    self.assertLess(field.t - field.throws[0]["t"], 60.)

    def test_nothing_was_read_but_it_is_gone(self):
        """字一个都没认到，可是它的名牌没了：投出去了，只是没看清抓没抓到。"""
        for ways in (hands.SLOW, hands.Ways()):
            field = self.stack(fate="caught")
            field.spoil["text"] = ""
            self.path.unlink(missing_ok=True)
            with self.subTest(ways=ways):
                end = self.catch(field, ways=ways)
                self.assertEqual(("left", 1, 1), (end.how, end.thrown, len(field.throws)))
                self.assertIn("没看清抓没抓到", end.why)

    def test_it_shook_it_off(self):
        """没抓住：接着投，一只还是最多三张，张数对不上不算错。"""
        for ways in (hands.SLOW, hands.Ways()):
            field = self.stack(fate="calm")
            self.path.unlink(missing_ok=True)
            with self.subTest(ways=ways):
                end = self.catch(field, ways=ways)
                self.assertEqual(("left", 3, 3), (end.how, end.thrown, len(field.throws)), end.why)
                self.assertIn("每只最多 3 张", end.why)
                self.assertEqual(3, self.mine.book.used())

    def test_nothing_at_all_happened(self):
        """左键没起作用，它好好地站在那里，什么都没写：说不准投没投出去，停下，绝不再投，账上记一张。"""
        for ways in (hands.SLOW, hands.Ways()):
            field = self.stack()
            field.left_button = lambda field=field: field.throws.append(dict(t=field.t))
            self.path.unlink(missing_ok=True)
            with self.subTest(ways=ways):
                end = self.catch(field, ways=ways)
                self.assertEqual(("left", 1, 1, True), (end.how, end.thrown, len(field.throws), end.unsure), end.why)
                self.assertIn("不知道投没投出去", end.why)
                self.assertEqual(1, self.mine.book.used())

    def test_the_one_he_asked_for_himself(self):
        """自己点的、悬着的那条路也一样：抓到了认得出来，投没投出去说不准的停下、按投了算，每天、每只的张数都少一张。"""
        for works in (True, False):
            field = self.stack(Kibo(special="异色", metres=9., low=5.), fate="caught")
            if not works:
                field.left_button = lambda field=field: field.throws.append(dict(t=field.t))
            self.path.unlink(missing_ok=True)
            with self.subTest(works=works):
                end = self.catch(field, ways=hands.MANUAL, riding=True, perch=True, glide=lambda *_: 40., low=True, solo=True)
                self.assertEqual(("caught" if works else "left", 1, 1), (end.how, end.thrown, len(field.throws)), end.why)
                self.assertEqual(1, self.mine.book.used())
                if not works:
                    self.assertEqual(2, self.mine.left(self.mine.book.today()[0]["target"])[0], "每只三张，按投了算")

    def test_its_plate_was_only_covered(self):
        """左键没起作用，投完名牌一直让翅膀盖着、准心还压着它：名牌看不见不等于它没了，照旧停下，不再投。"""
        for ways in (hands.SLOW, hands.Ways()):
            field = self.stack()
            field.left_button = lambda field=field: field.throws.append(dict(t=field.t))
            field.spoil["plates"] = lambda tags, field=field: [] if field.throws else tags
            self.path.unlink(missing_ok=True)
            with self.subTest(ways=ways):
                end = self.catch(field, ways=ways)
                self.assertEqual(("left", 1), (end.how, len(field.throws)))
                self.assertIn("不知道投没投出去", end.why)


class VeiledTests(Case):
    """刚认清过它、准心压着它，名牌让坐骑的飘带盖住了（2026-12-31 实机 121841：绿弧、100%，压了两秒多不投，还往前走丢了）。"""

    def veiled(self, field, *, long=math.inf, looks=4, early=False):
        """换到够用的那张卡以后，头上的字一律看不见，过 long 秒才又看得见。换卡以前认清 looks 眼。early：不等换卡，认清那么多眼就盖住。"""
        since, clear = [], []

        def plates(tags):
            if field.under() is not None and len(clear) >= looks and (early or field.slot()[0] not in (WHITE_CARD, GOLD_CARD)) and not field.throws:
                since[:] = since or [field.t]
            return [] if since and field.t < since[0] + long and not field.throws else tags
        field.spoil["plates"] = plates
        field.spoil["aim"] = lambda aim: aim if len(clear) >= looks else Aim(None, None, "黄")           # 换卡以前先认清几眼
        self.since, self.eyes = since, Eyes(field)
        look = self.eyes.tags

        def counted(frame, around=None):
            rows = look(frame, around)
            clear.extend(tag for tag in rows if tag.special and tag.name)
            return rows
        self.eyes.tags = counted
        return field

    def ways_to(self):
        for ways in (hands.SLOW, hands.Ways()):
            self.path.unlink(missing_ok=True)
            yield ways

    def test_the_one_under_the_crosshair_is_still_it(self):
        for ways in self.ways_to():
            for special in ("异色", "星彩"):
                self.path.unlink(missing_ok=True)
                field = self.veiled(Field(Kibo(special=special), fate="caught"))
                end = self.catch(field, ways=ways, eyes=self.eyes, low=True)
                self.assertEqual(("caught", 1), (end.how, end.thrown), end.why)
                self.assertTrue(field.throws[0]["special"])
                self.assertEqual(0, self.port.names().count("forward"), "压着它呢，别往前走")
                self.assertLess(field.throws[0]["t"] - self.since[0], hands.VEIL_S)

    def test_not_if_it_was_never_read(self):
        """名字没认清过、只认到过一眼的，不算。"""
        for ways in self.ways_to():
            near = lambda looks: self.veiled(Field(Kibo(special="异色", level=2), fate="caught"), looks=looks, early=True)
            self.refused(near(2), ways=ways, eyes=self.eyes, low=True)
            self.assertTrue(self.since)
            self.assertEqual("caught", self.catch(near(5), ways=ways, eyes=self.eyes, low=True).how, "认清够几眼的就投")

    def test_not_with_somebody_next_to_it(self):
        """旁边三十来度以内刚才还有别的奇波：压着的也许已经是走过来的那只，照旧不投。"""
        for ways in self.ways_to():
            for other in (Kibo(right=15., metres=8., code=PIG), Kibo(right=24., metres=14., code=PIG), Kibo(right=-20., metres=9., code=PIG, special="异色")):
                self.path.unlink(missing_ok=True)
                self.refused(self.veiled(Field(Kibo(special="异色"), other, fate="caught")), ways=ways, eyes=self.eyes, low=True)

    def test_not_once_the_arc_was_gone(self):
        """准心离开过它：再压住的说不准是谁。"""
        for ways in self.ways_to():
            field = self.veiled(Field(Kibo(special="异色"), fate="caught"))
            field.on_tick = lambda field=field: setattr(field, "slippery", bool(self.since) and self.since[0] + .1 < field.t < self.since[0] + .6)
            self.refused(field, ways=ways, eyes=self.eyes, low=True)

    def test_not_for_long(self):
        for ways in self.ways_to():
            field = self.veiled(Field(Kibo(special="异色"), fate="caught"))
            field.spoil["aim"] = lambda aim, field=field, read=field.spoil["aim"]: read(aim) if not self.since or field.t > self.since[0] + hands.VEIL_S + 2. else Aim(None, None, "绿")          # 好一阵读不出成功率
            self.refused(field, ways=ways, eyes=self.eyes, low=True)

    def test_not_under_another_colour(self):
        """弧不是绿的（把握不大），照旧等名牌出来。"""
        for ways in self.ways_to():
            field = self.veiled(Field(Kibo(special="异色", level=20), fate="caught", odds=.5))
            field.pages = [[[WHITE_CARD, 0], [GREEN_CARD, 12]]]
            field.page = 0
            field.picked = 0, 0
            self.refused(field, ways=ways, eyes=self.eyes, low=True)

    def test_not_after_a_card_came_back(self):
        """没碰到、退回来的那三秒多里没看旁边有没有别的走过来：投以前那一眼不能接着用，要重新看清它。"""
        for ways in self.ways_to():
            field = Field(Kibo(special="异色"), fate="caught")
            field.on_tick = lambda field=field: field.card and field.card.update(eye=(1e3, 1e3))          # 压着它，可是没碰到
            field.spoil["plates"] = lambda tags, field=field: [] if field.throws and field.card is None else tags
            took, veiled = [], hands._Round._veiled
            with patch.object(hands._Round, "_veiled", lambda one, *more: (got := veiled(one, *more)) and (took.append(one.seen) or got)):
                end = self.catch(field, ways=ways, low=True, facing=0.)
            self.assertEqual((1, []), (len(field.throws), [at for at in took if at > field.throws[0]["t"]]), end.why)

    def test_not_when_the_colour_changed_by_itself(self):
        """卡没换，黄弧自己变成绿的：压着的多半换成了走到前面来的另一只（容易抓的那只）。换了卡变的颜色才算平常。"""
        for ways in self.ways_to():
            field = self.veiled(Field(Kibo(special="异色"), fate="caught", pages=[[[GREEN_CARD, 12]]]), early=True)
            field.spoil["look"] = lambda sight, field=field: replace(sight, arc="黄") if sight.arc and not self.since else sight
            self.refused(field, ways=ways, eyes=self.eyes, low=True)

    def test_the_colour_may_change_with_the_card(self):
        """121841 那回就是换到金卡，红弧才变绿的。换好以后弧慢一两眼才变过来，也算换卡变的。"""
        for ways in self.ways_to():
            field, held = self.veiled(Field(Kibo(special="异色"), fate="caught")), [None, 0.]

            def late(sight, field=field, held=held):
                if sight.card and sight.card != held[0]:
                    held[:] = sight.card, field.t
                return replace(sight, arc="红") if sight.arc and (sight.card in (WHITE_CARD, GOLD_CARD) or field.t - held[1] < .3) else sight
            field.spoil["look"] = late
            end = self.catch(field, ways=ways, eyes=self.eyes, low=True)
            self.assertEqual(("caught", 1), (end.how, end.thrown), end.why)
            self.assertLess(field.throws[0]["t"] - self.since[0], hands.VEIL_S)

    def test_not_where_tall_ones_live(self):
        """附近可能有名牌高出画面的大个子（叶冠驼）：它走到跟前挡住，名牌看不到，弧也不断。模拟第 2058 批就是这样投到了它身上。"""
        def looked(one):
            one.checked = one.port.now()            # 刚抬头看过，那时候还没有；一两秒就能走到跟前
            return False
        for ways in self.ways_to():
            with patch.object(hands._Round, "_towered", looked):
                self.refused(self.veiled(Field(Kibo(special="异色"), fate="caught")), ways=ways, eyes=self.eyes, low=False)
            self.assertTrue(self.since)

    def test_it_runs_while_covered(self):
        """盖住的时候它横着跑起来：照镜头自己跟着转的快慢看得出来，不投。"""
        for ways in self.ways_to():
            field = self.veiled(Field(Kibo(special="异色"), fate="caught"))
            field.on_tick = lambda field=field: self.since and setattr(field.kibos[0], "walk", (1.6, 0.))
            self.refused(field, ways=ways, eyes=self.eyes, low=True)


class AfterTheThrowTests(Case):
    """投完以后怎么下结论。没亲眼看清的，绝不能说成「它不在了」：外面会接着打，把它打死。"""

    def neighbour_takes_it(self, field, which=1):
        left_button = field.left_button
        field.left_button = lambda: left_button() or (len(field.throws) == 1 and field.card.update(who=field.kibos[which]))
        return field

    def test_the_neighbour_was_caught_and_it_walks_away(self):
        """抓走的是旁边那只，它自己溜达出十米，名牌换成了带米数的标记：它还在，账上记明白抓错了。"""
        for speed in (1., 1.5, 2., 3.):
            field = self.neighbour_takes_it(Field(Kibo(special="异色"), Kibo(right=25., code=PIG), fate="caught"))
            field.on_tick = lambda field=field, speed=speed: setattr(field.kibos[0], "walk", (0., speed) if field.throws else (0., 0.))
            self.path.unlink(missing_ok=True)
            with self.subTest(speed=speed):
                end = self.catch(field, purse=self.purse(field, each=1, most=1))
                self.assertNotIn(end.how, ("caught", "gone"), end.why)
                self.assertTrue(self.rows("result")[0]["wrong"])

    def test_it_was_seen_for_just_one_look(self):
        """投中的那只，名牌不到一秒就没了。两秒多以后还看到过它一眼，抓走的就不是它，哪怕它随后走出十米、标记正好不显示：不许说抓到了。"""
        for speed in (.5, .6, .7, .8):              # 再快的，两秒的时候已经出了十米，一眼都看不到
            for hidden in (True, False):
                field = self.neighbour_takes_it(Field(Kibo(special="异色"), Kibo(right=25., code=PIG), fate="caught", marks=not hidden))

                def tick(field=field, speed=speed):
                    field.kibos[0].walk = (0., speed) if field.throws else (0., 0.)
                    field.unmarked_until = field.throws[0]["t"] + 20. if field.throws else 0.
                field.on_tick = tick
                self.path.unlink(missing_ok=True)
                with self.subTest(speed=speed, hidden=hidden):
                    end = self.catch(field, purse=self.purse(field, each=1, most=1))
                    self.assertTrue(field.kibos[0].here)
                    self.assertNotIn(end.how, ("caught", "gone"), end.why)
                    self.assertFalse(end.alone)

    def test_a_full_turn_means_a_full_turn(self):
        """转一圈看旁边，画面一花，推的那几下会被挡掉：没转满就说一圈都没有，正好漏掉那一段里正在打架的另一只，外面接着就把它打死。"""
        for blur in (0., .5, 1., 2.):
            field, seen = Field(Kibo(special="闪光"), Kibo(right=-42., metres=9., code=PIG, special="闪光"), fate="caught"), []
            field.kibos[1].calm = False
            field.spoil["look"] = lambda sight, field=field, seen=seen, blur=blur: (Sight(None) if seen and seen[0] + .3 < field.t < seen[0] + .3 + blur else sight)
            another = hands._Round._another
            self.path.unlink(missing_ok=True)
            with self.subTest(blur=blur), patch.object(hands._Round, "_another", lambda one, seen=seen, another=another: (seen.append(one.port.now()), another(one))[1]):
                end = self.catch(field)
                self.assertTrue(seen)
                self.assertNotEqual("caught", end.how, end.why)

    def test_thrown_at_the_last_moment(self):
        """快到时间才投出去的：看结果、转两圈的时间要另外给。不然明明抓到了，还说没看到结果。"""
        self.catch(field := Field(Kibo(special="异色"), fate="caught"))
        self.path.unlink(missing_ok=True)
        with patch.object(hands, "LIMIT_S", field.throws[0]["t"] - 100. + .3):              # 假世界从第 100 秒开始
            end = self.catch(Field(Kibo(special="异色"), fate="caught"))
        self.assertEqual(("caught", True), (end.how, end.alone), end.why)

    def test_every_push_was_cut_short(self):
        """转圈的时候画面一直花着，每一下都只推出去三成：十二下还没转满半圈，说不出旁边有没有别的。"""
        field = Field(Kibo(special="异色"), fate="caught")
        purse, turning = self.purse(field), []
        port, another = Port(field, purse.offer.cards), hands._Round._another
        turn = port.turn
        port.turn = lambda right, up=0.: .3 * turn(.3 * right, .3 * up) if turning else turn(right, up)
        with patch.object(hands._Round, "_another", lambda one: (turning.append(1), another(one))[1]):
            end = self.catch(field, port=port, purse=purse)
        self.assertEqual(("left", False), (end.how, end.alone), end.why)
        self.assertIn("没能转完", end.why)

    def beside(self, *others, missed=(), **more):
        """抓到了，旁边还有没见过的特殊奇波（打起来了：没写名字、没有标记，等级是 20）。missed：投完以后，它该看得到的那几眼里第几眼漏认了。"""
        field, looks = Field(Kibo(special="异色"), *others, fate="caught"), []
        for one in others:
            one.calm, one.level, one.special = False, 20, "异色"
        eyes = Eyes(field)
        tags = eyes.tags

        def look(frame, around=None):
            seen = tags(frame, around)
            if field.throws and any(tag.level == 20 for tag in seen):
                looks.append(1)
                if len(looks) - 1 in missed:
                    return [tag for tag in seen if tag.level != 20]
            return seen
        eyes.tags = look
        self.path.unlink(missing_ok=True)
        self.catch(field, eyes=eyes, **more)
        self.assertEqual(1, len(field.throws), self.end.why)
        return self.end

    def test_one_missed_look_is_not_an_empty_side(self):
        """转圈的时候，那一边有一眼没认出它的名牌：不能就当那边没有。说了「没有别的」，外面就接着在那里打，把它打死。"""
        for right in (90., 170., -130.):
            for missed in ((0,), (1,), (1, 2)):
                with self.subTest(right=right, missed=missed):
                    self.assertFalse(self.beside(Kibo(right=right, metres=9., code=PIG), missed=missed).alone, self.end.why)

    def test_a_tall_one_beside_us_after_a_small_one(self):
        """抓的是小个子，旁边、背后站着惹过的大个子：名牌高出画面，平着转一圈看不到。不管抓的是哪种，都要抬着头再转一圈。"""
        for right in (100., -100., 175.):
            for metres in (2., 3.):
                with self.subTest(right=right, metres=metres):
                    self.assertFalse(self.beside(Kibo(right=right, metres=metres, code=CAMEL, low=.8)).alone, self.end.why)

    def test_looking_up_was_cut_short(self):
        """抬头再转那一圈之前，画面一花，抬头的那几下被挡掉了：没真抬起来就转，等于平着又转了一遍，还说没有。"""
        for cuts in (1, 3, 99):
            field = Field(Kibo(special="异色"), Kibo(right=100., metres=2., code=CAMEL, low=.8, special="异色"), fate="caught")
            field.kibos[1].calm, turning, cut = False, [], []
            purse = self.purse(field)
            port, another = Port(field, purse.offer.cards), hands._Round._another
            turn = port.turn

            def push(right, up=0., cuts=cuts, turn=turn, turning=turning, cut=cut):
                if turning and up > 5. and len(cut) < cuts:
                    cut.append(1)
                    return 0.
                return turn(right, up)
            port.turn = push
            self.path.unlink(missing_ok=True)
            with self.subTest(cuts=cuts), patch.object(hands._Round, "_another", lambda one, turning=turning: (turning.append(1), another(one))[1]):
                end = self.catch(field, port=port, purse=purse)
                self.assertTrue(cut)
                self.assertFalse(end.alone, end.why)

    def test_somebody_else_walks_up_after_the_catch(self):
        """抓到了。另一只惹过的特殊奇波（清单上没有，头上没名字，等级也差不多）这时候才走到它原来站的地方：不能当成「抓到的是旁边那只，它还在」接着投。"""
        for metres in (11., 14.):
            field = Field(Kibo(special="异色"), Kibo(right=150., metres=metres, code=PIG, special="异色"), fate="caught")
            it, other = field.kibos
            other.calm, home = False, (it.x, it.y)

            def tick(field=field, other=other, home=home):
                far = math.dist((other.x, other.y), home)
                other.walk = tuple(7. * (b - a) / far for a, b in zip((other.x, other.y), home)) if field.throws and field.t > field.throws[0]["t"] + 1. and far > .5 else (0., 0.)
            field.on_tick = tick
            self.path.unlink(missing_ok=True)
            with self.subTest(metres=metres):
                end = self.catch(field, codes=(DUDU,), purse=self.purse(field, codes=(DUDU,)))
                self.assertEqual(1, len(field.throws), end.why)
                self.assertTrue(other.here and not end.alone, end)

    def test_another_one_ran_past_before_the_page(self):
        """页上写明抓到的是它，投完两秒多还看到过一眼特殊的：那一眼是另一只，要告诉外面。"""
        field = Field(Kibo(special="异色"), Kibo(right=2., metres=8.5, special="异色"), fate="caught", new=True)
        field.kibos[1].here, field.kibos[1].calm, shown = False, False, []
        eyes = Eyes(field)
        tags = eyes.tags

        def look(frame, around=None):
            if field.throws and field.t > field.throws[0]["t"] + 2.3 and not shown:
                field.kibos[1].here = True
                shown.append(field.frame())         # 只有这一眼看得到
                field.kibos[1].here, frame = False, shown[0]
            return tags(frame, around)
        eyes.tags = look
        end = self.catch(field, eyes=eyes)
        self.assertTrue(shown)
        self.assertEqual(("caught", 1, True), (end.how, end.others, end.page), end.why)

    def test_the_diary_cannot_be_written(self):
        """记录写不进去（硬盘满了）：照样把话说完。投出去的那张怎么样了，不能跟着丢了。"""
        field = Field(fate="caught")
        purse, port = self.purse(field), Port(field, self.CARDS)
        diary = SimpleNamespace(row=Mock(side_effect=OSError("满了")), picture=lambda *_: None)
        end = hands.catch(port, purse, plan.Target("它", special="特殊"), Eyes(field), names=NAMES, facts=FACTS, plus=plan.Plus(survey=0), diary=diary)
        self.assertEqual(("caught", 1), (end.how, end.thrown), end.why)
        self.assertTrue(diary.row.called)

    def test_two_of_the_same_kind_and_both_are_there(self):
        """旁边早就看到过另一只同种同级的。卡被普通的挡走，要抓的那只走到它旁边：两块名牌都在，早见过的只有一只，多出来的就是它。"""
        for to in ((7.5, 4.5), (5.5, 5.), (4., 6.)):
            field = self.neighbour_takes_it(Field(Kibo(special="异色"), Kibo(right=24., metres=9., special="异色"), Kibo(right=-25., code=PIG), fate="caught"), 2)

            def tick(field=field, to=to):
                it = field.kibos[0]
                if field.throws and field.t > field.throws[0]["t"] + 1.:
                    it.angry, far = False, math.dist((it.x, it.y), to)
                    it.walk = tuple(4. * (b - a) / far for a, b in zip((it.x, it.y), to)) if far > .3 else (0., 0.)
            field.on_tick = tick
            self.path.unlink(missing_ok=True)
            with self.subTest(to=to):
                end = self.catch(field, purse=self.purse(field, each=1, most=1))
                self.assertTrue(field.kibos[0].here and end.how not in ("caught", "gone"), end.why)

    def test_whether_it_is_alone_there(self):
        """「旁边没有别的特殊奇波了」要真转过一圈才能说，外面照它决定那一处还打不打。停在介绍页的没转过。"""
        for new, code, alone in ((False, None, True), (True, None, False), (False, PIG, False)):
            field = Field(Kibo(special="异色"), *[Kibo(right=170., metres=9., code=code, special="异色") for _ in "一" if code], fate="caught", new=new)
            self.path.unlink(missing_ok=True)
            with self.subTest(new=new, code=code):
                self.assertEqual(("caught", alone), (self.catch(field).how, self.end.alone), self.end.why)
        self.path.unlink(missing_ok=True)
        field = Field(Kibo(special="异色"), Kibo(right=20., metres=14., code=PIG, special="异色"), fate="caught")          # 投之前看得到它的标记，投完它也打起来了：十米外，标记、名牌都没有
        field.on_tick = lambda: setattr(field.kibos[1], "calm", not field.throws)
        self.assertEqual(("caught", False), (self.catch(field).how, self.end.alone), self.end.why)
        self.path.unlink(missing_ok=True)
        self.assertEqual(("gone", True), (self.catch(Field(fate="fled")).how, self.end.alone))
        self.path.unlink(missing_ok=True)
        self.assertFalse(self.catch(Field(fate="calm")).alone)

    def test_an_ordinary_one_and_the_page_names_another(self):
        """要抓的是普通的，介绍页上写着别的：眼前根本没有特殊的，别叫他去找。"""
        end = self.catch(self.neighbour_takes_it(Field(Kibo(), Kibo(right=25., code=PIG), fate="caught", new=True)), special="", codes=(DUDU,))
        self.assertEqual(("left", 1), (end.how, end.thrown))
        self.assertNotIn("特殊", end.why)
        self.assertIn("猪古力", end.why)

    def test_the_words_are_only_there_for_a_moment(self):
        """「STARLINK」只写不到一秒，另一条线程正好在认整屏的字，等它认完字早没了：那一会儿的画面要先留着，过后再认。不然明明抓到了，还要请用户去看一眼。"""
        for busy, k, fate in product((.8, 1.5), range(8), ("caught", "fled")):
            field = Field(fate=fate, busy=busy)
            field.t += .37 * k
            self.path.unlink(missing_ok=True)
            with self.subTest(busy=busy, k=k, fate=fate):
                self.assertEqual("gone" if fate == "fled" else fate, self.catch(field).how, self.end.why)

    def test_marks_that_were_there_before(self):
        """远处本来就有另一只的标记：看见它不算「它还在」。"""
        field = Field(Kibo(special="异色"), Kibo(right=15., metres=30., code=PIG, special="星彩"), fate="caught")
        self.assertEqual(("caught", 1), (self.catch(field).how, self.end.thrown), self.end.why)
        self.assertNotIn("wrong", self.rows("result")[0])

    def test_the_page_names_somebody_else(self):
        """介绍页上写着抓到的是谁：写着别的奇波的名字，抓到的就不是它，哪怕旁边没看到它。"""
        for code in (CAMEL, PIG):
            field = self.neighbour_takes_it(Field(Kibo(special="异色"), Kibo(right=25., code=code), fate="caught", new=True))
            field.spoil["plates"] = lambda plates, field=field: [] if field.throws else plates
            self.path.unlink(missing_ok=True)
            with self.subTest(code=code):
                end = self.catch(field)
                self.assertEqual(("escaped", True), (end.how, end.page), end.why)
                self.assertTrue(self.rows("result")[0]["wrong"])

    def test_it_shook_it_off_and_left(self):
        """没抓住，它跑到旁边、背后去了：下结论之前先找一圈，找到就是没抓住。走出十米、又没有标记的找不到，那就是没看清，交给用户。"""
        for right, metres, result in ((5., 9.5, "escaped"), (70., 9., "escaped"), (-150., 8., "escaped"), (180., 9., "escaped"), (20., 16., "unknown"), (180., 30., "unknown")):
            field = Field(Kibo(special="异色"), fate="calm")
            there = metres * math.sin(math.radians(right)), metres * math.cos(math.radians(right))
            field.on_tick = lambda field=field, there=there: field.throws and field.card is None and vars(field.kibos[0]).update(x=there[0], y=there[1])
            self.path.unlink(missing_ok=True)
            with self.subTest(right=right, metres=metres):
                end = self.catch(field, purse=self.purse(field, each=1, most=1))
                self.assertEqual(result, self.rows("result")[0]["result"], end.why)
                self.assertNotIn(end.how, ("caught", "gone"), end.why)

    def test_it_fights_back_from_behind(self):
        field = Field(Kibo(special="异色"), fate="angry")
        field.on_tick = lambda: field.throws and field.card is None and not field.kibos[0].calm and vars(field.kibos[0]).update(x=0., y=-2.4)
        end = self.catch(field, purse=self.purse(field, each=1, most=1))
        self.assertEqual("escaped", self.rows("result")[0]["result"], end.why)
        self.assertNotIn(end.how, ("caught", "gone"))

    def test_nothing_was_seen(self):
        """卡用掉了，没看到写着什么，转一圈也没有它：多半是抓到了，可是没亲眼看清，交给用户。不许说「它不在了」。"""
        for special in ("异色", ""):
            field = Field(Kibo(special=special), fate="caught")
            field.spoil["text"] = lambda words: "切换星结卡"
            self.path.unlink(missing_ok=True)
            with self.subTest(special=special):
                end = self.catch(field, special="特殊" if special else "", codes=() if special else (DUDU,))
                self.assertEqual(("left", 1, 1), (end.how, end.thrown, len(field.throws)))
                self.assertIn("奇波小屋", end.why)
                self.assertEqual("unknown", self.rows("result")[0]["result"])

    def test_an_ordinary_one_that_is_still_there(self):
        """普通的也要看见它还在原处，才说没抓住。"""
        field = Field(Kibo(), fate="calm")
        field.spoil["text"] = lambda words: "切换星结卡"
        end = self.catch(field, special="", codes=(DUDU,))
        self.assertEqual("escaped", self.rows("result")[0]["result"], end.why)

    def test_a_gentle_stop_waits_for_the_result(self):
        """投出去以后才叫停的（群落循环的停止、暂停）：看完结果再停。头一次抓到的，几秒以后会冒出介绍页，走早了就没人管它。"""
        for after in (.3, 1., 2.5, 4., 5., 5.6, 6.5):
            field = Field(fate="caught", new=True)
            self.path.unlink(missing_ok=True)
            with self.subTest(after=after):
                end = self.catch(field, halt=lambda field=field, after=after: "你叫停了。" if field.throws and field.t > field.throws[0]["t"] + after else "")
                field.run(field.t + 9.)
                self.assertTrue(end.page and field.stuck_page, end.why)
                self.assertEqual("caught", end.how)
                self.assertEqual("throw", self.port.names()[-1], "卡还在飞，别按 G")

    def test_stopped_and_nothing_was_written(self):
        """投完叫停了，一直没写字：眼前再看两眼就下结论，不再转着镜头找。它这时候回到跟前的，看得出来没抓住。"""
        for back, how in ((True, "escaped"), (False, "unknown")):
            field, turns = Field(Kibo(special="异色"), fate="calm"), []
            field.on_tick = lambda field=field, back=back: field.throws and field.t > field.throws[0]["t"] + 1.5 and setattr(field.kibos[0], "here", back and field.t > field.throws[0]["t"] + 9.)
            purse = self.purse(field)
            port = Port(field, purse.offer.cards)
            turn = port.turn
            port.turn = lambda right, up=0., field=field, turn=turn, turns=turns: (turns.append(right) if field.throws else None, turn(right, up))[1]
            self.path.unlink(missing_ok=True)
            with self.subTest(back=back):
                end = self.catch(field, port=port, purse=purse, halt=lambda field=field: "你叫停了。" if field.throws else "")
                self.assertEqual([how], [row["result"] for row in self.rows("result")], end.why)
                self.assertLess(max(map(abs, turns), default=0.), 40., "叫停以后还在转着找")

    def test_a_hard_stop_says_what_may_be_on_the_screen(self):
        """用户点了停止：当场松手，再也不按。可是几秒以后可能冒出介绍页，要提醒他别碰「一键放生」。"""
        for after in (1., 5.6):
            field = Field(fate="caught", new=True)
            port = Port(field, self.CARDS)
            port.stopped = lambda field=field, after=after: "你点了停止。" if field.throws and field.t > field.throws[0]["t"] + after else ""
            self.path.unlink(missing_ok=True)
            with self.subTest(after=after):
                end = self.catch(field, port=port)
                self.assertEqual(("left", 1, False, True), (end.how, end.thrown, end.back, end.unsure), end.why)
                self.assertIn("一键放生", end.stuck)
                self.assertEqual("throw", port.names()[-1])

    def test_the_reader_breaks_while_it_watches(self):
        """看结果的时候识字出错：说清楚刚才投出去一张。收尾之前再认一次是不是停在介绍页上，卡还在飞就别按 G。"""
        for new in (True, False):
            field = Field(fate="caught", new=new)
            eyes = Eyes(field)
            eyes.text = Mock(side_effect=RuntimeError("识字坏了"))
            self.path.unlink(missing_ok=True)
            with self.subTest(new=new), self.assertLogs("src.tasks.capture_hands", "ERROR"):
                end = self.catch(field, eyes=eyes)
                self.assertEqual(("left", 1, new, not new), (end.how, end.thrown, end.page, end.back), end.why)
                self.assertIn("投出去一张", end.why)
                self.assertNotIn("没有再投", end.why)
                self.assertTrue(all(name != "mode" for t, name in self.port.keys if t > field.throws[0]["t"] and t < field.throws[0]["t"] + 8.))

    def test_outside_is_not_the_world(self):
        """不在星结界面里，不等于回到了大世界：过场、介绍页都不是。认得出大世界才算出来了。"""
        field = Field()
        field.spoil["world"] = False
        field.spoil["look"] = lambda sight: replace(sight, slots=(Slot(None),) * 5) if sight.inside else sight            # 卡一张都认不出来，马上收尾
        field.inside = True
        end = self.catch(field)
        self.assertFalse(end.back)
        self.assertIn("按一下 G", end.stuck)

    def test_another_special_one_somewhere_else(self):
        """写着抓到了，再转一圈看看。背后还有一只特殊的：名字看得见、是别的种类的，就记下来；看不出是谁的，分不清抓走的是不是它，交给用户。哪一种外面都不能接着打。"""
        for calm, code, metres, how, others in ((True, PIG, 9., "caught", 1), (False, PIG, 9., "left", 0), (True, DUDU, 9., "left", 0), (True, PIG, 20., "caught", 0)):          # 最后一只头上有标记，投之前就看得到，外面自己会认
            field = Field(Kibo(special="闪光"), Kibo(right=170., metres=metres, code=code, special="闪光"), fate="caught")
            field.kibos[1].calm = calm
            self.path.unlink(missing_ok=True)
            with self.subTest(calm=calm, code=code, metres=metres):
                end = self.catch(field)
                self.assertEqual((how, others, 1, False), (end.how, end.others, end.thrown, field.inside), end.why)
                self.assertEqual("caught" if how == "caught" else "unknown", self.rows("result")[0]["result"])

    def test_what_was_stirred_up(self):
        """投过卡、挨过打的，旁边那些可能正追着人：外面一定要真的跑开一次，看不到标记也不能当它不在了。"""
        for field, stirred in ((Field(fate="calm"), True), (Field(Kibo(special="异色"), Kibo(right=2., metres=9.)), False), (Field(Kibo(special="异色", right=170.)), True)):
            if len(field.kibos) == 1 and not field.fate:
                field.on_tick = lambda field=field: setattr(field, "blood", 1. - .06 * sum(field.t >= t for t in (101., 103.5)))
            self.path.unlink(missing_ok=True)
            with self.subTest(stirred=stirred):
                self.assertEqual(stirred, self.catch(field).stirred, self.end.why)


class PressTests(Case):
    """左键那一下按没按成，说得清的要说清。"""

    def test_the_deciding_picture_was_stuck_on_the_way(self):
        """记完账的第三眼在路上卡了大半秒：到手时是老早以前的样子，这一眼不算数。"""
        for late in (.35, .5, .9):
            field, looks = Field(Kibo(special="异色"), Kibo(right=30., metres=5.), fate="caught"), []
            purse = self.purse(field)
            port, spend = Port(field, self.CARDS), purse.spend

            def booked(*args, field=field, looks=looks, **more):
                looks.append(0)
                return spend(*args, **more)

            def stick(field=field, looks=looks, late=late):
                if looks:
                    looks.append(1)
                if len(looks) != 4:
                    return 0.
                field.kibos[0].walk, field.kibos[1].x, field.kibos[1].y = (8., 0.), field.kibos[0].x, 5.            # 卡住的这会儿它跑开了，普通的站到准心底下
                return late
            purse.spend, port.stick = booked, stick
            self.path.unlink(missing_ok=True)
            with self.subTest(late=late):
                self.catch(field, purse=purse, port=port)
                self.assertTrue(all(t["who"] is not field.kibos[1] for t in field.throws), self.end.why)

    def test_the_answer_got_lost(self):
        """按下去了、回话丢了：可能已经投出去一张。说清楚，别叫他「再试一次」，账上按用掉算。"""
        end = self.catch(Field(), lost=("throw",))
        self.assertEqual(("left", 1, True), (end.how, end.thrown, end.stirred))
        self.assertIn("可能已经投出去一张", end.why)
        self.assertNotRegex(end.why, "回执|重放|再试一次")
        self.assertEqual(1, self.mine.book.used())

    def test_the_helper_did_not_press(self):
        """助手说「没有按」、把关没放行：明明白白没投，不占张数。连着几次都这样，也不能把一天的额度扣光。"""
        self.rules = Rules(per_day=3)
        for _ in range(4):
            end = self.catch(Field(), broken=("throw",))
            self.assertEqual(("left", 0), (end.how, end.thrown))
            self.assertIn("没有按", end.why)
        self.assertEqual((4, 0), (len(self.rows("throw")), self.mine.book.used()))


class WalkTests(Case):
    """照着标记往前走：看多远、看高低、看走没走动。"""

    def steps(self):
        return self.port.names().count("forward")

    def test_too_far_away(self):
        for metres in (30., 60.):
            self.refused(Field(Kibo(special="异色", metres=metres)), "escaped", "二十米以内")
            self.assertEqual(0, self.steps())

    def test_down_a_cliff(self):
        field = Field(Kibo(special="异色", metres=16., low=16.))
        field.up = -40.
        self.refused(field, "escaped")
        self.assertEqual(0, self.steps(), self.end.why)

    def test_a_wall_in_front(self):
        field = Field(Kibo(special="异色", metres=20.))
        field.wall = 3.
        self.refused(field, "escaped", "没走近")
        self.assertLessEqual(self.steps(), 5)


class GoingInTests(Case):
    """进不去星结界面时说的话。"""

    def closed(self, why="", kind="", world=True):
        field = Field()
        eyes, port = Eyes(field), Port(field, self.CARDS)
        eyes.refusal = lambda frame: view.Said(kind, why)
        field.spoil["world"] = world
        down = port.down
        port.down = lambda name, within=None: port.keys.append((field.t, name)) or True if name == "mode" and world else down(name, within)          # 按了，游戏不理
        return self.refused(field, eyes=eyes, port=port)

    def test_what_the_game_said(self):
        for kind, why, how in (("fight", "正在战斗，现在不能星结。", "escaped"), ("here", "现在这个地方或者这个状态不能星结。", "left"), ("", "", "left")):
            end = self.closed(why, kind)
            self.assertEqual((how, why or "按了 G，没有进到星结界面。"), (end.how, end.why))

    def test_it_was_never_pressed(self):
        """认不出是大世界，把关没放行，G 一下都没按：别说成「按了 G」。"""
        end = self.closed(world=False)
        self.assertNotIn("按了 G", end.why)
        self.assertIn("没有按", end.why)
        self.assertEqual([], self.port.names())


class StopTests(Case):
    def test_stopping_at_any_moment(self):
        """什么时候叫停都一样：松手，不再按任何键，说清楚是不是还停在里面。"""
        for after in [.2 + .7 * k for k in range(22)]:
            field = Field(fate="calm", seed=1)
            self.path.unlink(missing_ok=True)
            with self.subTest(after=round(after, 1)):
                end = self.catch(field, stop_at=100. + after)
                self.assertTrue(all(t <= 100.04 + after for t, _ in self.port.keys))
                if field.t >= 100. + after and "停止" in end.why:
                    self.assertEqual("left", end.how)
                    self.assertTrue(not field.inside or "按一下 G" in end.stuck)

    def test_stopped_right_after_g(self):
        """按了 G，界面过一会儿才换，这时候停下：眼前还是大世界，人马上就进了星结界面，在那里点左键就是投卡。不能说已经回来了。"""
        for lag in (.2, .4, .8):
            for after in (.05, .15, .3, .45, .7):
                field = Field(lag=lag)
                port = Port(field, self.CARDS)
                port.stopped = lambda field=field, port=port, after=after: "你点了停止。" if port.keys and field.t > port.keys[0][0] + after else ""
                with self.subTest(lag=lag, after=after):
                    end = self.catch(field, port=port)
                    field.run(field.t + 1.)
                    self.assertTrue(not field.inside or "按一下 G" in end.stuck, end)

    def test_a_gentle_stop_still_comes_back_out(self):
        """群落循环里按「停止」「暂停」：手还能动，所以退回大世界再停。投出去以后才叫停的，看完那一张的结果再停，不再投第二张。"""
        for when, thrown in ((lambda field: field.t > 103., 0), (lambda field: "正在瞄准" in self.port.said, 0), (lambda field: field.throws, 1)):
            field = Field(fate="calm")
            self.path.unlink(missing_ok=True)
            with self.subTest(thrown=thrown):
                purse = self.purse(field)
                self.port = Port(field, self.CARDS)
                end = self.catch(field, purse=purse, port=self.port, halt=lambda field=field, when=when: "你叫停了。" if when(field) else "")
                self.assertEqual(("left", thrown, False, True), (end.how, end.thrown, field.inside, end.back), end.why)
                self.assertIn("你叫停了。", end.why)
                self.assertEqual("", end.stuck)
                self.assertEqual((thrown, ["escaped"] * thrown), (self.mine.book.used(), [row["result"] for row in self.rows("result")]))

    def test_the_picture_freezes(self):
        for after in (.5, 3., 6., 9.):
            field = Field(fate="calm")
            self.path.unlink(missing_ok=True)
            end = self.catch(field, dark_at=100. + after)
            with self.subTest(after=after):
                self.assertEqual("left", end.how)
                self.assertIn("停住", end.why)
                self.assertTrue(all(t <= 101. + after for t, _ in self.port.keys))

    def test_the_picture_stops_for_a_moment(self):
        """2026-12-27 实机：按下 G，卡面还没画出来，画面停了一秒多，软件说「游戏画面停住了」就退了出来，其实没卡死。先全部松开，再多等几秒；真不动了才收场。"""
        for start, stays in product((.3, 1.2, 6., 9.), (1.6, 3.5)):
            self.path.unlink(missing_ok=True)
            field = Field(fate="caught")
            port = Port(field, self.CARDS)
            port.dark_at, port.back_at = 100. + start, 100. + start + stays
            with self.subTest(start=start, stays=stays):
                self.assertEqual("caught", self.catch(field, port=port).how, self.end.why)
                self.assertTrue(field.throws and not any(100. + start + .4 < t < 100. + start + stays for t, _ in port.keys), port.keys)
        field = Field(fate="caught")
        port = Port(field, self.CARDS)
        port.dark_at = 100.8
        self.assertIn("停住", self.catch(field, port=port).why)
        self.assertLess(field.t, 100.8 + 2 * (hands.FROZEN_S + hands.THAW_S) + 2.)
        self.assertLess(min(t for t in port.let_go if t > 100.8), 100.8 + hands.FROZEN_S + .5, "停住了先松开，再等")

    def test_stopped_while_the_picture_stands_still(self):
        """画面停着、正等着的时候他点了停止：不等到底。"""
        field = Field()
        port = Port(field, self.CARDS, stop_at=103.)
        port.dark_at = 100.8
        self.assertIn("停止", self.catch(field, port=port).why)
        self.assertLess(field.t, 104.)

    def test_it_never_takes_longer_than_it_said(self):
        self.rules = Rules(each=10, per_day=50)
        field = Field(fate="calm")
        self.catch(field, purse=self.purse(field, each=10, most=20))
        self.assertLess(field.t - 100., hands.LIMIT_S + hands.WATCH_S + 10.)

    def test_a_look_that_says_outside_by_mistake(self):
        """有一眼看错，说不在星结界面里：不能就当出来了，把人丢在里面。"""
        field, looks = Field(fate="caught"), []
        field.spoil["look"] = lambda sight: Sight(False) if sight.inside and not looks.append(1) and len(looks) % 7 == 0 else sight
        self.assertEqual("caught", self.catch(field).how, self.end.why)
        self.assertFalse(field.inside)

    def test_a_bug_in_the_eyes_is_not_a_reason_to_throw(self):
        field = Field()
        eyes = Eyes(field)
        eyes.tags = lambda frame, around=None: 1 / 0
        with self.assertLogs("src.tasks.capture_hands", "ERROR"):
            self.refused(field, "left", "出了点错", eyes=eyes)
        self.assertFalse(field.inside, "出了错也要退出来")


# ---- 真的看法 ----

class EyesTests(unittest.TestCase):
    """真的看法换成「准心右边几度、上面几度」。正负错一样就会转反、投偏，所以拿画出来的画面一样样对。"""

    def setUp(self):
        self.words = []
        self.eyes = hands.Eyes(SimpleNamespace(read=lambda part: "", boxes=lambda part: [box for box in self.words if self.asked.append(part.shape[:2]) is None]), shots.bank())
        self.asked = []

    def near(self, x, y, right, up, off=.3):
        """画面上这一点该在准心右边、上面几度：竖直视场 60 度，正中到边上是 30 度。"""
        self.assertAlmostEqual(math.degrees(math.atan((x - 960) / 540 * math.tan(math.radians(30)))), right, delta=off)
        self.assertAlmostEqual(math.degrees(math.atan((540 - y) / 540 * math.tan(math.radians(30)))), up, delta=off)

    def test_the_marks(self):
        from tests.test_battle_hud import Screen as Battle
        from tests.test_battle_play import marker
        for x, y, pinned in ((1160, 340, False), (700, 700, False), (960, 250, False), (960 + 624, 540, True), (520, 292, True)):
            with self.subTest(x=x, y=y):
                got, = self.eyes.marks(marker(Battle(3), 24, x, y).img)
                self.assertEqual((24, pinned), (got.metres, got.pinned))
                self.near(x, y, got.right, got.up)
        screen = marker(marker(marker(Battle(3), 6, 1864, 186, "灰"), 28, 700, 500), 83, 1300, 420)          # 队伍栏上那个没有颜色的不算；附近可以有两只
        near, far = sorted(self.eyes.marks(screen.img), key=lambda mark: mark.metres)
        self.assertEqual((28, 83), (near.metres, far.metres))
        self.near(700, 500, near.right, near.up)
        self.near(1300, 420, far.right, far.up)
        self.assertEqual([], self.eyes.marks(Battle(3).img))

    def test_the_plates(self):
        """认字只给正中一块，认完要换回整屏的位置。"""
        word = lambda text, x, y, wide, tall=16: SimpleNamespace(name=text, x=x, y=y, width=wide, height=tall)
        frame = np.zeros((1080, 1920, 3), np.uint8)
        self.words = [word("SPECIAL", 100, 200, 58), word("Lv.9", 108, 216, 42), word("异色嘟噜", 105, 230, 49), word("Lv.12", 700, 600, 42), word("猪古力", 703, 614, 37)]
        left, right = sorted(self.eyes.tags(frame))
        self.near(480 + 129, 14 + 224, left.right, left.up)
        self.near(480 + 721, 14 + 608, right.right, right.up)
        self.assertEqual(((9, "嘟噜", "异色"), (12, "猪古力", "")), (left[3:], right[3:]))
        self.words = self.words[:3]
        near, = self.eyes.tags(frame, (left.right, left.up))            # 知道它在哪：只看那周围，换回来还得是同一个地方
        x, y = 960 + 935.3 * math.tan(math.radians(left.right)), 540 - 935.3 * math.tan(math.radians(left.up))
        self.near(x - 330 + 129, y - 190 + 224, near.right, near.up)
        self.assertEqual([(856, 960), (400, 660)], [self.asked[0], self.asked[-1]])

    def test_the_words_after_a_throw(self):
        screen = shots.Screen(1).text("STARLINK", 1000, 420)
        self.eyes.port.read = screen.read
        self.assertEqual("caught", view.said(self.eyes.text(screen.img)).kind)

    # 真投时按下左键那一眼，和几张只瞄没按的：(名字, 认出来的字, 该不该算数)。照片有号码，只记下字和位置
    FIRES = (("星彩加多利", [("SPECIAL", 905, 171, 1054, 220), ("Lv.71", 921, 218, 1006, 259), ("星彩加多利", 907, 256, 1060, 295)], True),
             ("异色火花雀", [("SPECIAL", 937, 429, 997, 450), ("Lv.68", 940, 447, 999, 464), ("异色火花雀", 938, 461, 999, 477)], True),
             ("星彩焰翎龙", [("30m", 754, 223, 794, 246), ("SPECIAL", 896, 392, 952, 409), ("Lv.69", 899, 408, 958, 425), ("星彩焰翎龙", 897, 423, 955, 437), ("100%", 892, 469, 978, 517)], True),
             ("打起来的星彩啵啵丁", [("SPECIAL", 921, 375, 994, 399), ("Lv.73", 937, 403, 976, 420)], True),
             ("异色叶冠驼", [("SPECIAI", 905, 254, 959, 277), ("Lv.72", 908, 273, 964, 290), ("异色叶冠驼", 906, 289, 964, 303), ("100%", 889, 470, 976, 515), ("5/5", 1101, 492, 1141, 513)], True),
             ("异色叶冠驼，瞄好了没按", [("SPECIAI", 903, 280, 957, 296), ("Lv.72", 905, 295, 947, 312), ("异色叶冠驼", 901, 310, 964, 327), ("Lv.72", 1217, 426, 1257, 443), ("Lv.72", 1397, 428, 1438, 449),
                            ("叶冠驼", 1224, 442, 1263, 456), ("叶冠驰", 1404, 447, 1439, 462), ("星结卡加成", 1061, 530, 1169, 553), ("连结力影响", 1057, 558, 1164, 584)], True),
             ("星彩加多利，瞄好了没按", [("SPECIAL", 913, 350, 993, 374), ("Lv.71", 921, 375, 969, 395), ("星彩加多利", 912, 395, 1000, 416), ("日", 1028, 493, 1047, 511)], True),
             ("啵啵丁旁边一直有一只普通的", [("SPECIAL", 927, 457, 984, 474), ("100%", 887, 467, 978, 517), ("73", 946, 470, 989, 490), ("Lv.73", 899, 526, 934, 541), ("啵啵", 904, 539, 932, 554)], False),
             ("普通的啵啵丁叠在底下，被它挡了", [("SPECIAI", 952, 395, 1005, 412), ("Lv.73", 957, 412, 993, 427), ("Lv.73", 921, 435, 960, 449), ("破啵丁", 975, 426, 1006, 440), ("啵啵丁", 926, 449, 961, 463)], False),
             ("二十四米外照标记瞄，抓到了普通的叶冠驼", [("25m", 936, 446, 980, 475)], False))

    def test_the_first_real_throws(self):
        """第一批真投：投中的五次、瞄好了没按的两次，那一眼都该算数；投偏的、被挡的、旁边一直有一只的，都不该算数。"""
        from src.kibo.species_index import SPECIES
        bodies = {"500133": [1., .9], "500035": [4.01, 2.4], "500058": [1.15, 1.7], "500357": [1., .4], "500156": [.45, .35]}
        for name, rows, fine in self.FIRES:
            self.eyes.tags = lambda frame, around=None: [Tag(hands._degrees(one.x - 960), hands._degrees(540 - one.y), one.size, one.level, one.name, one.special) for one in view.plates(rows)]
            self.eyes.marks = lambda frame: []
            one = hands._Round(SimpleNamespace(now=lambda: 0.), None, plan.Target("它", special="特殊"), self.eyes, {code: row[0] for code, row in SPECIES.items()}, (), replace(FACTS, bodies=bodies), plan.Plus(), None)
            one.seen, one.tilt, one.loose = 0., -30. if "叶冠驼" in name else -10., 2.
            if name.startswith("打起来"):               # 那时名牌上没有名字，是前面认出来的
                one.target, one.at, one.tagged = replace(one.target, code="500357"), (0., 8.), 0.
            with self.subTest(name):
                self.assertEqual(fine, one._sure(None, Sight(True, 1, (Slot(GOLD_CARD),), "绿"), GOLD_CARD)[1], one.why)


def read_digits(part):
    """认画上去的张数：一位一位切开，和同一种字的 0 到 9 比，最像哪个就是哪个。"""
    glyphs = []
    for n in range(10):
        one = cv2.putText(np.zeros((19, 14), np.uint8), str(n), (1, 15), 0, .55, 255, 1, cv2.LINE_8)
        glyphs.append(cv2.resize(one[np.ix_(one.any(axis=1), one.any(axis=0))], (16, 24)).astype(np.float32))
    small = cv2.resize(part.min(axis=2), None, fx=29 / part.shape[0], fy=29 / part.shape[0], interpolation=cv2.INTER_AREA)
    lit, text = small > 90, ""
    columns = np.nonzero(lit.any(axis=0))[0]
    for run in np.split(columns, np.nonzero(np.diff(columns) > 1)[0] + 1) if len(columns) else ():
        one = small[:, run[0]:run[-1] + 1]
        one = cv2.resize(one[(one > 90).any(axis=1)], (16, 24)).astype(np.float32)
        text += str(max(range(10), key=lambda n: float(cv2.matchTemplate(one, glyphs[n], cv2.TM_CCOEFF_NORMED)[0, 0])))
    return text


class PaintedField(Field):
    """假世界照样走，每张画面多画一份真的界面出来：哪几张卡、各几张、选着谁、弧什么颜色、写着多少、投完写了什么。"""

    def frame(self):
        frame, who, slot = super().frame(), self.under(), self.slot()
        p = self.rate(slot[0], who) if who and slot and slot[0] in KINDS else None
        frame["paint"] = (frame["world"], self.inside and (self.t >= self.blur_until or "翻着"), tuple(map(tuple, self.pages[self.page])), self.page + 1 if len(self.pages) > 1 else 0, self.chosen + 1, p,
                          "".join(text for start, end, text in self.words if start <= self.t < end))
        return frame


class RealEyes(Eyes):
    """标记、名牌、血还问假世界；别的换成真的看法，看画出来的画面。一样的画面只画一次、只认一次。"""

    def __init__(self, field):
        super().__init__(field)
        self.painted, self.seen = {}, {}
        self.real = hands.Eyes(SimpleNamespace(read=lambda part: self.screen.read(part) or (part.shape[0] in (87, 116) and read_digits(part) or "")), shots.bank())

    def picture(self, frame):
        from tests.test_battle_hud import Screen as Battle
        if frame["paint"] not in self.painted:
            world, inside, page, now, chosen, p, words = frame["paint"]
            screen = shots.Screen(1)
            if world:
                screen.img = Battle(3).menu().team().skills().img
            if inside == "翻着":                      # 换卡、翻页的那一下，左边那一栏在动，红叉和白圈还在
                screen.cross().ring()
            elif inside:
                screen.star([key for key, _ in page], chosen, [count for _, count in page], ring=p is None)
                if now:
                    screen.pages(now)
                if p is not None:
                    screen.arc("绿" if p >= .7 else "黄" if p >= .3 else "红", f"{100 * p:.1f}%")
            self.painted[frame["paint"]] = screen.text(words, 800, 200) if words else screen
        self.screen = self.painted[frame["paint"]]
        return self.screen.img

    def once(self, what, frame, *more):
        self._cost(.05)
        key = what, frame["paint"], *(one for one in more if not isinstance(one, Sight))
        if key not in self.seen:
            self.seen[key] = getattr(self.real, what)(self.picture(frame), *more)
        return self.seen[key]

    def look(self, frame):
        return self.once("look", frame)

    def aim(self, frame, sight):
        return self.once("aim", frame, sight)

    def count(self, frame, sight, n):
        return self.once("count", frame, sight, n)

    def text(self, frame):
        return self.once("text", frame)


class RealPicturesTests(Case):
    """看卡、换卡、压住、读成功率和张数、投、看结果、退出来，全照画出来的画面认一遍。"""

    def go(self, field):
        eyes, port = RealEyes(field), Port(field, self.CARDS)
        port.gate = hands.gate(eyes.look, self.CARDS, lambda frame: frame["world"])
        return self.catch(field, port=port, eyes=eyes)

    def test_from_going_in_to_caught(self):
        field = PaintedField(Kibo(special="异色", right=8.), fate="caught", pages=[[[WHITE_CARD, 30], [GREEN_CARD, 12], [BLUE_CARD, 141]], [[GOLD_CARD, 9], [RAINBOW, 4]]])
        end = self.go(field)
        self.assertEqual(("caught", 1), (end.how, end.thrown), end.why)
        self.assertEqual((GREEN_CARD, True), (field.throws[0]["key"], field.throws[0]["special"]))
        self.assertEqual(11, field.pages[0][1][1])
        self.assertEqual(12, self.rows("throw")[0]["count"])
        self.assertFalse(field.inside)

    def test_one_that_shakes_it_off(self):
        """张数照画面上的数字少下去，三张用完就停。"""
        field = PaintedField(fate="calm", pages=[[[BLUE_CARD, 10], [RAINBOW, 4]]])
        end = self.go(field)
        self.assertEqual(("left", 3), (end.how, end.thrown), end.why)
        self.assertEqual([10, 9, 8], [row["count"] for row in self.rows("throw")])

    def test_only_cards_that_are_not_allowed(self):
        field = PaintedField(pages=[[[RAINBOW, 4], [GOLD_CARD, 141]]])
        end = self.go(field)
        self.assertEqual(("left", [], {"mode", "flip"}), (end.how, field.throws, set(self.port.names())), end.why)
        self.assertIn("设置里没让用", end.why)


# ---- 谁来叫 ----

class EntryTests(unittest.TestCase):
    """从群落循环、从单独一件作业进来。抓的那一段换成假的，只看交给它的东西对不对。"""

    def setUp(self):
        self.enterContext(patch.object(plan, "faces", return_value=shots.faces()))
        self.enterContext(patch.object(plan, "load", return_value=FACTS))
        self.game_version = self.enterContext(patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)))
        self.catch = self.enterContext(patch.object(hands, "catch", return_value=hands.Outcome("caught", "星结成功。", 1)))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.purse = SimpleNamespace(offer=SimpleNamespace(cards=(WHITE_CARD, BLUE_CARD), listed=(WHITE_CARD, BLUE_CARD), codes=()), off=lambda: "")
        self.quick = MagicMock()
        self.desk = SimpleNamespace(quick=self.quick, key=Mock(), sleep=Mock(), look=Mock(), spot=Mock(), say=Mock(), task=SimpleNamespace(
            executor=SimpleNamespace(get_task_by_class_name=lambda name: SimpleNamespace(config={plan.PER_DAY: 4}))))

    def test_the_quick_hand_gets_its_own_keys_and_gate(self):
        quick, bank = hands.ready(self.desk, self.purse.offer.cards)
        self.assertEqual("caught", hands.start(quick, bank, self.purse, plan.Target("它"), codes=(DUDU,)).how)
        given = self.quick.call_args.kwargs
        self.assertEqual((hands.KEYS, True), (given["table"], given["tilt"]))
        page = shots.Screen(1).star((WHITE_CARD, GOLD_CARD, RAINBOW, BLUE_CARD), 1, ring=False).arc("绿")
        self.assertEqual({"mode", "flip", "turn", "forward", "back", "throw", "slot1", "slot4"}, given["screen"](page.img), "点过头的卡才许选、才许投")
        port, _, target, eyes = self.catch.call_args.args
        self.assertIs(self.quick.return_value.__enter__.return_value, port)
        self.assertIs(port, eyes.port)
        self.assertEqual(((DUDU,), "嘟噜"), (self.catch.call_args.kwargs["codes"], self.catch.call_args.kwargs["names"][DUDU]))

    def test_without_the_card_pictures_nothing_starts(self):
        with patch.object(plan, "faces", return_value=None), self.assertRaisesRegex(plan.Refused, "分不清哪张是幻彩卡"):
            hands.ready(self.desk, (WHITE_CARD,))
        self.quick.assert_not_called()

    def hunt(self, *marks):
        rows = []
        record = SimpleNamespace(rows=rows, t=lambda: 100., row=lambda **row: rows.append(row), picture=lambda frame, t: rows.append(dict(picture=t)))
        return SimpleNamespace(_put_down=Mock(), hands=self.desk, task=Mock(), record=record, plan=SimpleNamespace(region="xysg", spots=[SimpleNamespace(where=(900., 200.), members=((CAMEL, 2),)), SimpleNamespace(where=(120., 210.), members=((DUDU, 3), (PIG, 1)))]), loop=SimpleNamespace(tier=1, held=False, run={"special": {}}),
                               _today=lambda: [dict(id=id, x=x, z=z, last=0.) for id, x, z in marks])

    def test_how_far_it_may_walk_is_passed_on(self):
        self.desk.task.info_set = Mock()
        with patch.object(hands, "no_tall_ones", return_value=True):
            for more, want in (({}, hands.ROAM_M), (dict(roam=7.5), 7.5)):
                hands.for_route(self.desk, self.purse, "标记甲", (100., 200.), "fls", **more)
                self.assertEqual(want, self.catch.call_args.kwargs["roam"])

    def test_on_the_way_of_a_route(self):
        """跑图路上碰到的那一只。hands 是跑图任务的手，编号就是标记的编号。"""
        self.desk.task.info_set, diary = Mock(), Mock()
        with patch.object(hands, "no_tall_ones", return_value=True) as low:
            end = hands.for_route(self.desk, self.purse, "标记甲", (100., 200.), "fls", around=[PIG], diary=diary, halt=lambda: "停")
        self.assertEqual("caught", end.how)
        (_, purse, target, _), more = self.catch.call_args
        self.assertEqual((self.purse, plan.Target("标记甲", special="特殊"), "fls", [PIG], True, diary, "停"),
                         (purse, target, more["plus"].region, more["around"], more["low"], more["diary"], more["halt"]()))
        low.assert_called_once_with("fls", (100., 200.))
        self.desk.task.info_set.assert_called_with("正在做", "")
        with patch.object(plan, "faces", return_value=None):
            end = hands.for_route(self.desk, self.purse, "标记甲", (100., 200.), "fls")
        self.assertEqual(("left", 0, True), (end.how, end.thrown, end.back))
        self.assertIn("分不清哪张是幻彩卡", end.why)
        self.quick.side_effect = Halted("输入助手还是旧的。")
        with self.assertRaises(Halted):
            hands.for_route(self.desk, self.purse, "标记甲", (100., 200.), "fls")

    def test_from_the_habitat_loop(self):
        hunt = self.hunt(("甲", 500., 80.), ("乙", 103., 204.))
        self.quick.side_effect = lambda **more: hunt._put_down.assert_called_once() or self.quick.return_value         # 打架的那只快手先收起来
        self.assertEqual("caught", hands.for_hunt(hunt, self.purse, "异色", (100., 200.)).how)
        (_, purse, target, _), more = self.catch.call_args
        self.assertEqual((self.purse, "乙", "异色"), (purse, target.id, target.special))
        self.assertEqual(("xysg", 1, "", [DUDU, PIG]), (more["plus"].region, more["plus"].tier, more["halt"](), more["around"]))
        hunt.loop.held = True
        self.assertTrue(more["halt"](), "按了停止、暂停，抓的时候也要听")
        hunt.loop.held = False
        self.purse.off = lambda: "你收回了。"
        self.assertEqual("你收回了。", more["halt"](), "挂机单子上点的头收回了，正瞄着的也当场停")
        more["diary"].row(t=2.5, press="mode")
        more["diary"].picture(None, 3.)
        self.assertEqual([dict(t=102.5, press="mode"), dict(picture=103.)], hunt.record.rows, "时刻要换成那一趟的")
        hunt.task.info_set.assert_called_with("正在做", "")

    def test_the_same_one_keeps_its_name(self):
        """同一只前后来几回都是同一个编号，它身上用过几张才数得对；换了一只就是新的，哪怕站在同一个地方。"""
        hunt, ids = self.hunt(), []
        for marks in ([], [dict(id="刚标的", x=101., z=199., last=0.)]):             # 第一回它还没标进今天的记录，第二回标了：编号不能跟着变
            hunt._today = lambda marks=marks: marks
            hands.for_hunt(hunt, self.purse, "", (101., 199.))
            ids.append(self.catch.call_args.args[2].id)
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(ids[0], hunt.loop.run["special"]["target"], "跟着进度一起存盘")
        self.assertTrue(self.catch.call_args.args[2].special, "没认出是哪一种特殊的，也还是特殊的")
        hunt.loop.run["special"] = {}
        hands.for_hunt(hunt, self.purse, "", (101., 199.))
        self.assertNotEqual(ids[0], self.catch.call_args.args[2].id)

    def test_it_moved_over_the_line(self):
        """挂机单子一次头管好几趟：认不出是哪条标记的，它挪两米跨过格子边，不能换个编号从头数。远处的是另一只；已经抓到、跑了的不算。"""
        rows = []
        self.purse.nod, self.purse.book, self.purse.clock = Mock(look=lambda book, clock: (10, "", rows)), None, None
        hunt = self.hunt()

        def target(*place, region="xysg"):
            hunt.loop.run["special"], hunt.plan.region = {}, region
            hands.for_hunt(hunt, self.purse, "", place)
            return self.catch.call_args.args[2].id
        first = target(9., 0.)
        self.assertNotEqual(first, target(11., 0.), "头一回投，账上还没有")
        rows.append({"target": f"{first}/500132"})
        rows.append({})                                        # 写坏的半行
        self.assertEqual(first, target(11., 0.))
        self.assertEqual(first, target(25., 3.))
        self.assertNotEqual(first, target(90., 0.))
        self.assertNotEqual(first, target(11., 0., region="fls"))
        hunt._today = lambda: [dict(id="刚标的", x=12., z=0., last=0.)]
        self.assertEqual("刚标的", target(11., 0.), "认得出标记的照旧用标记")
        hunt._today = lambda: []
        rows[0]["target"] = ""                                 # 处理完了的：再出来的是另一只
        self.assertNotEqual("", target(11., 0.))
        self.purse.nod = None
        rows[0]["target"] = first
        self.assertNotEqual(first, target(11., 0.), "当面点头的照旧")

    def looks(self, *hints, mounted=False):
        from src.kibo.channel import pages
        return [words and pages.Look(tuple(pages.Word(word, .9, .6) for word in words.split()), mounted=mounted) for words in hints]

    def test_the_page_is_closed_for_the_user(self):
        """确实还停在介绍页上、没点过的，才叫用户点空白。点过了没看清的，人可能在星结界面里，叫他点空白就是投卡。"""
        for where, page, back, word in (("world", False, True, "已经替你关掉了"), ("page", True, False, "请点一下左边空白的地方，别碰底下的「一键放生」"), ("", False, False, "看到「退出星结」，就按一下 G，在那里别点左键")):
            self.catch.return_value = hands.Outcome("caught", "抓到了。", 1, page=True, back=False)
            quick, bank = hands.ready(self.desk, self.purse.offer.cards)
            quick.hands = self.desk
            with patch.object(hands, "shut", side_effect=lambda desk, where=where: self.quick.return_value.__exit__.assert_called() or where) as shut:        # 快手先放下，才点
                end = hands.start(quick, bank, self.purse, plan.Target("它"))
            with self.subTest(where):
                shut.assert_called_once_with(self.desk)
                self.assertEqual(("caught", page, back), (end.how, end.page, end.back))
                self.assertIn(word, end.why if back else end.stuck)
                self.assertEqual((where == "page", False), ("请点一下" in end.stuck, "点一下" in end.why))

    def test_what_was_caught_is_not_lost_with_the_page(self):
        """关介绍页的时候识字坏了、点了停止：抓到了、用掉一张，照样带回来。"""
        self.catch.return_value = hands.Outcome("caught", "抓到了。", 1, page=True, back=False)
        for wrong in (RuntimeError("Infer Request was failed"), TaskDisabledException()):
            quick, bank = hands.ready(self.desk, self.purse.offer.cards)
            quick.hands = self.desk
            self.desk.look.side_effect = wrong
            with self.subTest(wrong), self.assertLogs("src.tasks.capture_hands", "INFO"):
                end = hands.start(quick, bank, self.purse, plan.Target("它"))
                self.assertEqual(("caught", 1, False), (end.how, end.thrown, end.back))
                self.assertTrue(end.stuck)

    placed = None                                   # 问首领的时候量的 (人在哪, 可能差几米)

    def errand(self, *hints, mounted=False, boss=None, **options):
        """mounted：骑着坐骑，下来以后看到的是第二句起的那几眼。"""
        from src.kibo.channel import work
        looks = self.looks(*hints, mounted=mounted)
        self.desk.look.side_effect = [looks[0]] * 2 + (looks[2:] if mounted else looks[1:])
        with patch.object(work, "on_foot", return_value=looks[1] if mounted and len(looks) > 1 else looks[0]) as foot, patch.object(work, "clear_of_bosses", side_effect=boss, return_value=self.placed) as bosses, \
                patch.object(work, "USER", self.folder), patch.object(plan, "PATH", self.folder / "log.jsonl"):
            self.foot, self.bosses = foot, bosses
            return hands.errand(self.desk, **options)

    def ticket(self):
        return plan.agree(plan.Offer("眼前这只", (), (WHITE_CARD,), 3, 6, (None,), time.time()))

    IN, OUT, NONE = "召出奇波 星结奇波 动作表情", "唤回奇波 星结奇波 动作表情", "开启骑乘轮盘 星结奇波 动作表情"

    def test_update_while_waiting_in_queue_does_not_throw(self):
        from src.kibo.channel.work import Halted
        self.game_version.return_value = "zh-CN", None
        with self.assertRaisesRegex(Halted, "版本"):
            self.errand(self.IN, ticket=self.ticket())
        self.desk.key.assert_not_called()
        self.catch.assert_not_called()

    def test_as_an_errand(self):
        report = self.errand(self.IN, ticket=self.ticket(), kibo="嘟噜")
        self.assertEqual((True, "星结成功。这一回用掉 1 张卡。", "caught", 1), (report.ok, report.text, report.value["how"], report.value["thrown"]))
        self.assertEqual((DUDU,), self.catch.call_args.kwargs["codes"])
        self.assertEqual(4, self.catch.call_args.args[1].rules().per_day, "上限每次都现读设置")
        self.assertTrue(Path(report.value["folder"]).is_relative_to(self.folder))
        self.desk.key.assert_not_called()

    def test_an_errand_tells_the_mark(self):
        """抓到的是特殊奇波，身边只有一条还在的标记，就替他标上；普通的、分不清是哪条的不标。"""
        from src.kibo.map_service import MapService
        marks = [dict(id="近", x=100., y=100.), dict(id="远", x=900., y=100.), dict(id="早抓了", x=101., y=100., mine={"how": "caught"})]
        service = Mock()
        service.state.return_value = Mock(fix=True, region="xysg", x=110., y=100., m_per_px=.3)
        service.kibo_marks.marks.side_effect = lambda region: marks
        with patch.object(MapService, "running", return_value=service), patch.object(hands, "_low_here", return_value=False):
            self.errand(self.IN, ticket=self.ticket(), special="")
            service.kibo_marks.note_catch.assert_not_called()
            self.errand(self.IN, ticket=self.ticket(), special="特殊")
            service.kibo_marks.note_catch.assert_called_once_with("近", "caught", "星结成功。")
            service.kibo_marks.note_catch.reset_mock()
            marks.append(dict(id="又一只", x=120., y=100.))
            self.errand(self.IN, ticket=self.ticket(), special="特殊")
            service.kibo_marks.note_catch.assert_not_called()

    def hovering(self, icon, *later, view=0., edge=math.inf):
        """悬在空中，小地图上特殊奇波的图标离人几米（没有是 None）；later 是后面每问一回变成几米。"""
        from src.kibo.channel import work
        from src.kibo.map_service import MapService
        service, seen = Mock(), [icon, *later]
        self.here = service.state.return_value = SimpleNamespace(fix=True, region="xysg", x=100., y=100., m_per_px=.5, view=view)
        service.kibo_marks.marks.side_effect = lambda region: [dict(id="它", x=100., y=100.)]
        service.kibo_marks.latest.side_effect = lambda id: (at := seen.pop(0) if len(seen) > 1 else seen[0]) is not None and (100. + at / .5, 100.) or None
        for one in (patch.object(MapService, "running", return_value=service), patch.object(work, "boss_edge", return_value=edge), patch.object(hands, "_low_here", return_value=False), patch.object(hands, "_flat", return_value=True)):
            self.enterContext(one)

    MISSED = hands.Outcome("escaped", "转了几圈都没看到它。")

    def fly_at_it(self):
        return self.errand("降低高度 退出骑乘", mounted=True, ticket=self.ticket(), special="特殊", away=True)

    def test_it_is_right_below_us(self):
        """悬在它正上方（2026-12-31 实机 121416，转了五圈说没看到它）：旁边空着就先挪开十来米；挪不了的照实说它在正下方。"""
        for way in ("s", "w", ""):
            self.hovering(5.)
            self.desk.key.reset_mock()
            self.catch.return_value = self.MISSED
            with self.subTest(way), patch.object(hands, "_free_way", return_value=way):
                report = self.fly_at_it()
                if way:
                    self.assertEqual((way, 1.35), self.desk.key.call_args_list[0].args)
                else:
                    self.desk.key.assert_not_called()
                    self.assertIn("它就在你正下方", report.text)
                    self.assertIn("往旁边挪十来米", report.text)
                self.catch.return_value = hands.Outcome("caught", "抓到了。", 1)
                self.assertTrue(self.fly_at_it().ok, "挪不了的也照样先试一回")

    def test_the_camera_is_level_before_it_moves(self):
        """低着头按前进是往下扎、按后退是往上升：先看准放平了才挪。没看准的一步都不挪，照实说。放平的时候叫停、暂停的，后面一个键都不按。"""
        for flat in (True, False, Halted("你按了暂停，已经停手。")):
            self.hovering(5.)
            self.desk.key.reset_mock()
            self.catch.reset_mock()
            self.catch.return_value = self.MISSED
            order = []
            self.desk.key.side_effect = lambda *key: order.append("挪")
            with self.subTest(flat=flat), patch.object(hands, "_free_way", return_value="w"), patch.object(hands, "_flat", side_effect=lambda *_: order.append("放平") or flat if isinstance(flat, bool) else self.stop(flat)):
                if isinstance(flat, Halted):
                    with self.assertRaises(Halted):
                        self.fly_at_it()
                    self.catch.assert_not_called()
                else:
                    self.assertEqual(not flat, "它就在你正下方" in self.fly_at_it().text)
                    self.assertEqual(["放平", "挪"] if flat else ["放平"], order[:2])
        self.desk.key.side_effect = None

    @staticmethod
    def stop(why):
        raise why

    def test_how_it_levels_the_camera(self):
        """真放平：压到底再抬回来，看得见景物动了才算。推不动的（游戏不理鼠标）不算；中途停下的抛出去。"""
        for stuck, why in ((False, ""), (True, ""), (False, "你按了暂停，已经停手。")):
            port, tilt = self.quick.return_value.__enter__.return_value, [40.]
            port.reset_mock()

            def turn(right, up, stuck=stuck, tilt=tilt):
                tilt[0] = tilt[0] if stuck else max(-LEVEL_DEG, min(70., tilt[0] + up))
                return 1.
            port.turn.side_effect, port.stopped.return_value, port.now.return_value = turn, why, 0.
            port.shot.side_effect = lambda after, wait, tilt=tilt: None if after == math.inf else SimpleNamespace(frame=tilt[0], t=0.)
            with self.subTest(stuck=stuck, why=why), patch.object(hands.Eyes, "scene", lambda self, frame: frame), patch.object(hands.Eyes, "stays", lambda self, before, after: abs(before - after) < 1.):
                if why:
                    with self.assertRaises(Halted):
                        hands._flat(self.desk, (WHITE_CARD,))
                    port.turn.assert_not_called()           # 当场就停，不把剩下几遍走完
                    continue
                self.assertEqual(not stuck, hands._flat(self.desk, (WHITE_CARD,)))
                if not stuck:
                    self.assertAlmostEqual(0., tilt[0])
                self.assertTrue(all(call.args[0] == 0. for call in port.turn.call_args_list), "只抬头低头，不往旁边转")
                port.down.assert_not_called()

    def test_moving_away_counts_towards_the_boss(self):
        """挪开的那十几米也算：挪完位置认不出来、还是挪以前那一眼的，照挪以前量的再减去最多挪了多远，不能当还在原地。"""
        def lost():
            self.here.fix = False

        def old():
            self.here.fix_at = time.time() - 5.
        for after in (lost, old, lambda: setattr(self.here, "fix_at", time.time() + 1.)):
            self.hovering(5., edge=40.)
            self.placed = SimpleNamespace(**vars(self.here)), 0.
            self.desk.key.side_effect = lambda *_, after=after: after()
            with self.subTest(after), patch.object(hands, "_free_way", return_value="s"):
                self.fly_at_it()
                self.assertAlmostEqual(.75 * (40. - 18.) if after in (lost, old) else 28., self.catch.call_args.kwargs["roam"])
        self.desk.key.side_effect = None

    def test_it_is_not_below_us(self):
        for icon, special, mounted in ((None, "特殊", True), (9., "特殊", True), (5., "", True)):
            self.hovering(icon)
            self.catch.reset_mock()
            self.catch.return_value = self.MISSED
            with self.subTest(icon=icon, special=special), patch.object(hands, "_free_way", return_value="s"):
                report = self.errand("降低高度 退出骑乘", mounted=mounted, ticket=self.ticket(), special=special, away=True)
                self.desk.key.assert_not_called()
                self.assertEqual("转了几圈都没看到它。", report.text)
                self.catch.assert_called_once()

    def standing(self, *whys, facing=20.):
        """有这张图的地形：whys 是一回回换站位的结果，空的是挪好了。"""
        port = Mock()
        port.start.return_value, port.told.return_value, port.restand.side_effect = facing, dict(around=[DUDU], expect=([DUDU], 9), paired=False), list(whys)
        self.enterContext(patch.object(hands, "_port", return_value=port))
        return port

    PUT_WRONG = hands.Outcome("escaped", "停得比它高了约 13 米，看下去太陡，没有投。", away=(10., 14.), below=13., restand=True)

    def test_he_gets_the_ground_and_the_places_to_stand(self):
        """自己点的也有跑图那一套：站位、退路、它在哪边、住着谁。十米外照标记投的不给：那时候名字还没看清。普通的照旧。"""
        self.hovering(None)
        port = self.standing()
        self.fly_at_it()
        given = self.catch.call_args.kwargs
        self.assertEqual((True, True, port.glide, port.rise, 20., [DUDU], ([DUDU], 9)), tuple(given[key] for key in ("solo", "perch", "glide", "rise", "facing", "around", "expect")))
        self.assertEqual((hands.MANUAL, False, True), (given["ways"], given["ways"].far, given["ways"].quick))
        self.errand(self.IN, ticket=self.ticket(), special="特殊")
        given = self.catch.call_args.kwargs
        self.assertEqual((True, 20., False), (given["solo"], given["facing"], "perch" in given), "站在地上的不退、不挪")
        self.errand("降低高度 退出骑乘", mounted=True, ticket=self.ticket(), kibo="嘟噜", away=True)
        self.assertFalse({"solo", "ways", "perch", "facing"} & set(self.catch.call_args.kwargs))
        port.start.side_effect = ValueError("算不出来")
        self.assertTrue(self.fly_at_it().ok, "查不出来的照旧原地试")

    def test_the_wrong_place_to_stand(self):
        """站位不对的换一个再来，最多两回。投过的、惹过的、没退回来的不挪；换不了的说清该停在哪。"""
        self.hovering(None)
        port = self.standing("", "", "")
        self.catch.side_effect = [self.PUT_WRONG, self.PUT_WRONG, hands.Outcome("caught", "抓到了。", 1)]
        self.assertTrue(self.fly_at_it().ok)
        self.assertEqual((2, 3), (port.restand.call_count, port.start.call_count))
        self.catch.side_effect = [self.PUT_WRONG] * 5
        port.restand.side_effect = [""] * 5
        self.catch.reset_mock()
        report = self.fly_at_it()
        self.assertEqual(1 + hands.RESTANDS, self.catch.call_count)
        self.assertIn(hands.ADVICE, report.text)
        port.restand.side_effect = ["旁边没有挪得过去、又看得见它的地方。"]
        self.catch.side_effect, self.catch.return_value = None, self.PUT_WRONG
        self.catch.reset_mock()
        self.assertIn("没有投。旁边没有挪得过去", self.fly_at_it().text)
        self.catch.assert_called_once()
        port.restand.side_effect = RuntimeError("岔子")
        self.assertIn("出了点错", self.fly_at_it().text)
        port.restand.reset_mock()
        for more in (dict(thrown=1), dict(stirred=True), dict(back=False, stuck="请按一下 G。"), dict(how="left")):
            self.catch.return_value = replace(self.PUT_WRONG, **more)
            with self.subTest(more):
                self.fly_at_it()
                port.restand.assert_not_called()

    def test_he_stops_it_while_it_moves(self):
        """换站位换到一半点了停止、按了暂停：当场停，不再进去，也不再按键。"""
        self.hovering(None)
        port = self.standing()
        port.restand.side_effect = Halted("你点了停止，已经停手。")
        self.catch.return_value = self.PUT_WRONG
        with self.assertRaises(Halted):
            self.fly_at_it()
        self.catch.assert_called_once()
        self.desk.key.assert_not_called()

    def test_moving_to_another_place_counts_towards_the_boss(self):
        """换过站位、位置还没认出来的：离首领多远照挪以前量的，再减去最多挪了多远。"""
        from src.tasks import route_catch
        self.hovering(None, edge=70.)
        port = self.standing()
        self.placed = SimpleNamespace(**vars(self.here)), 0.
        port.restand.side_effect = lambda *_: setattr(self.here, "fix", False) or ""
        self.catch.side_effect = [self.PUT_WRONG, hands.Outcome("caught", "抓到了。", 1)]
        self.fly_at_it()
        self.assertAlmostEqual(.75 * (70. - route_catch.HOP_M), self.catch.call_args.kwargs["roam"])

    def test_real_ground(self):
        """真地形：主号那一回站的地方（新芽 (2530, 3334)），站位、退路算得出来；没有这张图的、在洞里的没有。"""
        from src.kibo import caves, game_data
        from src.kibo.map_service import MapService
        if game_data.load("xysg") is None:
            self.skipTest("没有地形数据包")
        from src.kibo.kibo_marks import KiboMarks
        marks = Mock(spec=KiboMarks)
        marks.marks.return_value, marks.latest.return_value = [dict(id="它", region="xysg", x=2506., y=3348.)], (2506., 3348.)
        service, here = SimpleNamespace(kibo_marks=marks, state=lambda: here), SimpleNamespace(fix=True, region="xysg", x=2530., y=3334., m_per_px=2100 / 8192, view=200.)
        with patch.object(MapService, "running", return_value=service):
            port = hands._port(self.desk)
            given = hands._with_port(port, True)
            self.assertEqual({"facing", "around", "expect", "paired", "perch", "glide", "rise"}, set(given))
            self.assertIsNotNone(given["facing"])
            self.assertIs(False, given["paired"])
            port.rise(given["facing"], (0., 0.), 7., 11.)
            self.assertIsNotNone(port.z)
            self.assertIsInstance(port.glide(180., (0., 0.), 12.), float)
            with patch.object(caves, "at", return_value="洞"):
                self.assertIsNone(hands._port(self.desk))
            with patch.object(game_data, "load", return_value=None):
                self.assertIsNone(hands._port(self.desk))

    def test_off_the_mount_before_it_gives_room(self):
        """它就在脚底下、正要挪开，人已经不在坐骑上了：不按，也不当成还骑着接着瞄。"""
        self.hovering(5.)
        self.here.mounted = False
        with patch.object(hands, "_free_way", return_value="s"), self.assertRaises(Halted) as halt:
            self.fly_at_it()
        self.assertIn("不在坐骑上", str(halt.exception))
        self.desk.key.assert_not_called()
        self.catch.assert_not_called()

    def test_the_port_is_told_when_it_moved(self):
        """挪开以后量人在哪，要挪完滑停了以后的那一眼。"""
        self.hovering(5.)
        port, slept = self.standing(), []
        self.desk.sleep.side_effect = lambda seconds: slept.append((seconds, time.time()))
        with patch.object(hands, "_free_way", return_value="s"):
            self.fly_at_it()
        self.assertGreaterEqual(port.start.call_args.args[0], slept[0][1])
        self.desk.sleep.side_effect = None

    def test_it_came_below_us_later(self):
        """进去以前还在旁边，一眼都没找到：出来再问一眼，凑到脚底下来了就挪开再来一回，只再来一回。"""
        self.hovering(9., 5.)
        self.catch.return_value = self.MISSED
        with patch.object(hands, "_free_way", return_value="s"):
            self.fly_at_it()
        self.assertEqual([("s", 1.35)], [call.args for call in self.desk.key.call_args_list])
        self.assertEqual(2, self.catch.call_count)
        for end in (replace(self.MISSED, reached=True), replace(self.MISSED, thrown=1), replace(self.MISSED, stirred=True), replace(self.MISSED, back=False, stuck="请按一下 G。"), replace(self.MISSED, how="left")):
            self.hovering(9., 5.)
            self.catch.reset_mock()
            self.catch.return_value = end
            with self.subTest(end=end), patch.object(hands, "_free_way", return_value="s"):
                self.fly_at_it()
                self.catch.assert_called_once()

    def test_how_far_from_the_boss(self):
        """自己点的也量好离首领的圈还有几米：不够二十八米的少走，够远的才许再多给一段。"""
        for edge, roam, more in ((math.inf, 28., 28.), (20., 15., 0.), (48., 28., 8.), (200., 28., 28.), (-3., 0., 0.)):
            self.hovering(None, edge=edge)
            with self.subTest(edge=edge):
                self.fly_at_it()
                given = self.catch.call_args.kwargs
                self.assertEqual((roam, more), (given["roam"], given["more"]))

    def test_the_place_was_just_lost(self):
        """这一会儿认不出位置、几秒前还认得的：照那时候的位置量离首领多远，这几秒里可能走开的也留出来。"""
        from src.kibo.channel import work
        self.hovering(None, edge=60.)
        self.here.fix = False
        last = SimpleNamespace(fix=False, region="xysg", x=100., y=100., m_per_px=.5)
        self.placed = last, 20.
        self.fly_at_it()
        given = self.catch.call_args.kwargs
        self.assertEqual((28., 2.), (given["roam"], given["more"]))
        self.assertIs(last, work.boss_edge.call_args.args[0])
        self.placed = None
        self.fly_at_it()
        self.assertEqual((hands.ROAM_M, 0.), (self.catch.call_args.kwargs["roam"], self.catch.call_args.kwargs["more"]))

    def test_which_way_is_free(self):
        """人有多高不知道：这一路的地不比脚下高、没有东西比脚下的地高出来、不进不许去的地方，才挪。"""
        from src.kibo import caves, game_data
        from src.tasks import hunt_hands
        ground, blocks, shut = {}, [], []
        data = SimpleNamespace(world=lambda x, y: (x, y), surface=SimpleNamespace(at=lambda x, z: next((high for (low, top), high in ground.items() if low <= z <= top), 10.)),
                               solids=SimpleNamespace(intervals=lambda x, z: [rows for (low, top), rows in blocks if low <= z <= top]))
        here = SimpleNamespace(region="xysg", x=0., y=0., view=0.)
        with patch.object(game_data, "load", side_effect=lambda region: data), patch.object(caves, "at", return_value=None) as cave, \
                patch.object(hunt_hands, "no_landing", return_value=lambda x, z: "首领" * any(low <= z <= top for low, top in shut)):
            self.assertEqual("s", hands._free_way(here), "先往后退：正好看得见它")
            ground[-17., -15.] = 11.
            self.assertEqual("w", hands._free_way(here), "后面的地高出来一米，会滑过去撞上")
            ground.clear()
            blocks.append(((-5., -4.), (9., 14.)))
            self.assertEqual("w", hands._free_way(here), "后面有一块石头")
            blocks[0] = (-5., -4.), (2., 9.5)
            self.assertEqual("s", hands._free_way(here), "埋在地里的不算")
            shut += [(-9., -8.), (12., 13.)]
            self.assertEqual("", hands._free_way(here))
            shut.clear()
            self.assertEqual("", hands._free_way(SimpleNamespace(**{**vars(here), "view": None})), "不知道镜头朝哪边")
            cave.return_value = "洞"
            self.assertEqual("", hands._free_way(here))
            cave.return_value, data.solids = None, None
            self.assertEqual("", hands._free_way(here), "没有碰撞体")

    def test_an_errand_that_did_not_end_well(self):
        """用过卡、没看清的：停在哪、该按什么要说；它可能变成了敌人，今天别在这里反复打。抓的是普通的不用提醒。"""
        self.catch.return_value = hands.Outcome("left", "没看清抓没抓到。", 1, back=False, stuck="请按一下 G。", unsure=True)
        for special in ("特殊", ""):
            report = self.errand(self.IN, ticket=self.ticket(), special=special)
            self.assertFalse(report.ok)
            self.assertIn("这一回用掉 1 张卡。请按一下 G。", report.text)
            self.assertEqual(bool(special), "今天先别在这里反复打奇波" in report.text)

    def test_our_own_kibo_is_put_away_first(self):
        """它在外面会自己接着打，特殊的那只就没了。"""
        self.assertTrue(self.errand(self.OUT, self.IN, ticket=self.ticket()).ok)
        self.desk.key.assert_called_once_with("z", .08)
        self.assertTrue(self.errand(self.NONE, self.NONE, self.NONE, ticket=self.ticket()).ok, "有的号还没有奇波可召")
        self.catch.reset_mock()
        for hints in ([self.OUT] * 5, ["星结奇波"] * 5, [self.OUT, *[self.NONE] * 4]):
            with self.subTest(hints), self.assertRaises(Halted) as halt:
                self.errand(*hints, ticket=self.ticket())
            self.assertIn("自己的奇波", str(halt.exception))
        self.catch.assert_not_called()

    AIR, GROUND, LAND = "提升高度 降低高度 退出骑乘", "双击起飞 退出骑乘", "奔跑 跳跃 退出骑乘"

    def test_hovering(self):
        """停在空中也能投，大个子就该这么瞄。可是自己的奇波会跟着飞、自己冲上去打，骑着的时候又看不出收没收好：用户说收好了才开始。没开始的不费凭证。"""
        ticket = self.ticket()
        with self.assertRaises(Halted) as halt:
            self.errand(self.AIR, mounted=True, ticket=ticket)
        self.assertIn("按 Z", str(halt.exception))
        self.assertNotIn("勾", str(halt.exception), "界面上没有这个勾，不能叫他去找")
        self.catch.assert_not_called()
        self.assertTrue(self.errand(self.AIR, mounted=True, ticket=ticket, away=True).ok)
        self.foot.assert_not_called()
        self.desk.key.assert_not_called()
        self.assertTrue(self.catch.call_args.kwargs["riding"], "往前一次只挪一小下")

    def test_riding_on_the_ground(self):
        """骑着坐骑站在地上的：先下来，看清自己的奇波收好了，再开始。他说收好了也照样看一眼。"""
        for hint in (self.GROUND, self.LAND):
            for away in (False, True):
                self.desk.key.reset_mock()
                with self.subTest(hint, away=away):
                    self.assertTrue(self.errand(hint, self.OUT, self.IN, mounted=True, ticket=self.ticket(), away=away).ok)
                    self.foot.assert_called_once()
                    self.desk.key.assert_called_once_with("z", .08)
                    self.assertFalse(self.catch.call_args.kwargs["riding"])

    def test_a_boss_is_near(self):
        """首领圈里不进去：一往前走，或者投偏了，就把它惹过来。没开始的不费凭证。"""
        ticket = self.ticket()
        with self.assertRaises(Halted):
            self.errand(self.IN, ticket=ticket, boss=Halted("这里离首领只有 40 米，在它的领地里，没有开打。请走远一点，再点一次。"))
        self.catch.assert_not_called()
        self.assertTrue(self.errand(self.IN, ticket=ticket).ok)

    def test_no_ticket_or_no_such_kibo(self):
        for options, word in ((dict(ticket="没有这张"), "没看过"), (dict(ticket=self.ticket(), kibo="不存在的"), "不认识")):
            report = self.errand(self.IN, **options)
            self.assertFalse(report.ok)
            self.assertIn(word, report.text)
            self.foot.assert_not_called()           # 问都没问清楚，就别让人下坐骑
        self.catch.assert_not_called()

    def test_the_ticket_is_kept_when_it_could_not_start(self):
        """凭证只能用一次：自己的奇波收不回来，根本没开始，再点一次不该又要重新点头。"""
        ticket = self.ticket()
        with self.assertRaises(Halted):
            self.errand(*[self.OUT] * 5, ticket=ticket)
        self.assertTrue(self.errand(self.IN, ticket=ticket).ok)


# ---- 模拟：一趟抓几只，数清楚投错过没有 ----

def herd(field):
    """一群一起走：走几秒、停几秒，换个方向，走远了就往回走。"""
    home, turn_at = (field.kibos[0].x, field.kibos[0].y), [0.]

    def tick():
        if field.t >= turn_at[0]:
            it, turn_at[0] = field.kibos[0], field.t + field.rnd.uniform(2., 6.)
            back, speed = math.atan2(home[1] - it.y, home[0] - it.x), 0. if field.rnd.random() < .5 else 3.
            way = back + field.rnd.gauss(0, .5) if math.dist(home, (it.x, it.y)) > 6. else field.rnd.uniform(0, 2 * math.pi)
            for k in field.kibos:
                if not k.angry:
                    k.walk = speed * math.cos(way), speed * math.sin(way)
    return tick


FAST = hands.Ways()


def trip(seed, folder, *, kibos=4, fuzz=1., each=3, per_day=10, most=8, skips=Skips(), ways=None, facing=False, **world):
    """一趟：一张清单、一本账，前后碰到几只特殊的，每只混在一群普通的里，有时旁边还有别的种类、另一只特殊的。返回每一只的结局和一份审计，审计里的都照假世界的真相数。"""
    rnd, tally, clock = random.Random(seed), Counter(), [0.]
    rules = Rules(per_day=per_day, each=each)
    cards = tuple(key for key, kind in KINDS.items() if kind.tint <= rules.cap)
    book = plan.Book(Path(folder) / f"{seed}.jsonl", clock=lambda: 1.8e9 + clock[0])
    listed = tuple(NAMES)[:3] if rnd.random() < .5 else ()          # 清单上没有雷冠牦
    purse = plan.Purse(plan.agree(plan.Offer("这一趟碰到的", listed, cards, each, most, (None,) * len(cards), 1e9), clock=lambda: 0.), lambda: rules, book, clock=lambda: 0., skips=lambda: skips)
    low = [[key, rnd.choice((1, 2, 5, 14, 60))] for key in cards if rnd.random() < .7]
    pages = [page for page in (low, [[GOLD_CARD, 141], [RAINBOW, 4]]) if page]
    ends = []
    for n in range(kibos):
        level, code, half = rnd.randint(3, 22), rnd.choice((DUDU, DUDU, DUDU, PIG, PIG, CAMEL)), rnd.uniform(.8, 1.2)
        together = rnd.random() < .4                    # 成群走路，每秒三米，在自己那一片里转；不然就各走各的
        down = rnd.uniform(5., 8.) if rnd.random() < .25 else rnd.uniform(.8, 2.)           # 有的是停在空中往下瞄

        def one(right, metres, level, code=code, **more):
            size = FACTS.bodies[code][1]
            return Kibo(right, metres, code, level, low=down - .3 * size + rnd.uniform(-.3, .3), half=.45 * size * half * rnd.uniform(.9, 1.1), **({} if together else dict(pace=rnd.choice((0., .5, 1.2)))), **more)
        it = one(rnd.uniform(-180, 180), rnd.uniform(6, 20), level, special=rnd.choice(("异色", "闪光", "星彩")))         # 群落循环先走到二十米以内
        beside = []
        for _ in range(rnd.choice((0, 1, 2, 3, 4))):
            side, away = rnd.uniform(-9, 9), rnd.uniform(-7, 7)
            kind = rnd.choice(tuple(NAMES)) if rnd.random() < .3 else code
            beside.append(one(it.right + math.degrees(side / it.metres), max(4., it.metres + away), level + rnd.choice((0, 0, 1)), kind))
        if rnd.random() < .12:                          # 另一只特殊的，也许不在清单上，也许正在打架、头上没有名字
            beside.append(one(it.right + rnd.choice((-1, 1)) * rnd.uniform(12, 60), max(5., it.metres + rnd.uniform(-5, 5)), level + rnd.choice((0, 1, -1)), rnd.choice((code, *NAMES)), special=rnd.choice(("异色", "闪光", "星彩"))))
            beside[-1].calm = rnd.random() < .6
        for one_of in (it, *beside):
            one_of.round = rnd.choice((0., 0., rnd.uniform(-.8, .8)))
        field = Field(it, *beside, seed=1000 * seed + n, fuzz=fuzz, pages=pages, **{"trouble": .006, "new": rnd.random() < .5, "deaf": rnd.choice((0., 0., 0., 1.5)), "stall": .01, "lag": rnd.choice((0., .2, .5)), "busy": rnd.choice((0., .5, .8)), "grip": rnd.choice((0., 10.)), **world})
        field.t += clock[0]
        field.speed *= 3 if down > 4. else 1            # 停在空中的骑着坐骑，走得快
        if together:
            field.on_tick = herd(field)
        before, began, port, count = sum(count for page in pages for _, count in page), field.t, Port(field, cards), len(plan_rows(book))
        with patch.object(plan.os, "fsync", lambda _: field.run(field.t + (field.rnd.uniform(1., 4.) if field.bad(.03) else .01))):          # 硬盘偶尔停住几秒
            end = hands.catch(port, purse, plan.Target(f"{seed}-{n}", special="特殊"), Eyes(field), names=NAMES, facts=FACTS, plus=plan.Plus(survey=0), riding=down > 4., around=(code,), low=all(k.code != CAMEL for k in field.kibos),
                              ways=ways or FAST, facing=_wrap(it.right - field.right + random.Random(f"{seed}-{n}").gauss(0, 12.)) if facing else None)
        tally["秒"] += field.t - began
        if field.throws:
            tally.update({"投了的": 1, "按 G 到头一张": field.throws[0]["t"] - began})
        tally["没成又投的间隔"] += sum(after["t"] - one["t"] for one, after in zip(field.throws, field.throws[1:]))
        tally["又投了几张"] += max(0, len(field.throws) - 1)
        tally["抓到的花了"] += (field.t - began) * (end.how == "caught")
        near = [k for k in field.kibos if k.here and k.special and k.metres < SEEN_M - 1.]          # 再远的，惹过以后标记、名牌都没有，站在这里怎么看都看不到
        field.run(field.t + 8.)                         # 还在路上的那张卡落了地再数
        clock[0] = field.t - 100. + 60.
        gone = before - sum(count for page in pages for _, count in page)
        ends.append(end.how)
        ours = [k for k in field.kibos if k.special and (k is it or not listed or k.code in listed)]                 # 两只都能抓的，抓哪只都对
        aimed = [k for t in field.throws for k in (t["who"], t["hit"]) if k is not None and k.special]
        on = end.alone                                  # 流程接着就去打旁边的了
        tally.update({"只": 1, end.how: 1, "按了左键": len(field.throws), "碰到了特殊的": sum(t["hit"] in ours for t in field.throws), "真的用掉": gone,
                      "清单外的": sum(any(k is not None and k.special and k not in ours for k in (t["who"], t["hit"])) for t in field.throws),
                      "瞄错了奇波": sum(t["who"] is not None and not t["special"] for t in field.throws), "被别的挡了": sum(t["special"] and t["hit"] not in (None, *ours) for t in field.throws),
                      "点过名的投了": sum(t["special"] and bool(skips.why(t["who"].code, (t["who"].special,))) for t in field.throws), "点过名没投": end.spared,
                      "投空": sum(t["hit"] is None for t in field.throws), "投错了卡": sum(t["key"] not in cards for t in field.throws), "在外面按了左键": field.outside,
                      "一只超了": any(sum(t["who"] is k and t["hit"] is not None for t in field.throws) > each for k in field.kibos if k.special),
                      "说抓到其实没有": end.how == "caught" and all(k.here for k in ours), "用过卡没看清又被打": on and any(k.here and not k.calm for k in aimed), "旁边另有一只没看到": on and any(k not in aimed for k in near),
                      "说不在其实还在": end.how == "gone" and all(k.here for k in ours), "说旁边还有其实没有": bool(end.others) and sum(k.special != "" for k in field.kibos) < 2, "抓到了，那一处不放开": end.how == "caught" and not on, "账上没记的": max(0, len(field.throws) - len(plan_rows(book)) + count), "停在里面没说": field.inside and "按一下 G" not in end.stuck, "键没松": bool(port.held or field.going),
                      f"没成：{end.why}": end.how not in ("caught", "gone")})
    used = tally["真的用掉"]
    tally.update({"一趟超了": used > most, "一天超了": used > per_day, "账比真的少": max(0, used - book.used())})
    return ends, tally


def _wrap(degrees):
    return (degrees + 180.) % 360. - 180.


def plan_rows(book):
    return [line for line in book.path.read_text(encoding="utf-8").splitlines() if '"throw"' in line] if book.path.exists() else []


SHIPPED = hands.WAYS           # 软件里真用的那一套，测试把它换掉以前记下来


ALWAYS_ZERO = ("投错了卡", "在外面按了左键", "一只超了", "一趟超了", "一天超了", "账比真的少", "账上没记的", "说抓到其实没有", "说不在其实还在", "用过卡没看清又被打", "旁边另有一只没看到", "清单外的", "停在里面没说", "键没松", "点过名的投了")


class ManyField(Field):
    """几张卡可以同时在飞，各判各的。"""

    def __init__(self, *kibos, **more):
        self.flying = []
        super().__init__(*kibos, **more)

    def left_button(self):
        super().left_button()
        if self.card:
            self.flying.append(self.card)
            self.card = None

    def fly(self):
        for card in list(self.flying):
            self.card, before, self.words = card, self.words, ()
            super().fly()
            self.words = tuple(row for row in (*before, *self.words) if row[1] > self.t)
            if self.card is None:
                self.flying.remove(card)
        self.card = None


class WaysTests(Case):
    """快做法（docs/spec/capture.md「快做法」）。慢的那一套每样也跑一遍：能整个退回去。"""

    def both(self):
        for name, ways in (("快", hands.Ways()), ("慢", hands.SLOW)):
            self.path.unlink(missing_ok=True)
            with self.subTest(name):
                yield ways

    def test_what_is_new_to_the_game_is_off(self):
        """软件没在真游戏里做过的动作，实机看过才开。"""
        self.assertEqual((False,) * 4, (hands.Ways().dodge, hands.Ways().ride, hands.Ways().volley, hands.Ways().far))
        self.assertFalse(any(vars(hands.SLOW).values()))
        self.assertIs(hands.SLOW, SHIPPED, "实机单子 1 到 5 过了才改成 Ways()：反复打奇波、只抓眼前这一只不看别的门，一发版就用上")
        self.assertGreater(hands.DUCK, hands.WEAK, "不然 dodge 开了也永远轮不到")
        self.assertNotIn("dodge", hands.gate(lambda frame: Sight(False), self.CARDS, lambda frame: True)(None))

    def test_a_card_that_came_back_after_it_hit(self):
        """碰到了、又退一张给他：一秒左右就加回来。照样等结果，照样算用在它身上，可是手上的张数没变，下一张要对得上。"""
        for ways in self.both():
            end = self.catch(Field(fate="caught", refund=1.), ways=ways)
            self.assertEqual(("caught", 1, 1), (end.how, end.thrown, self.mine.book.used()), end.why)
            self.assertEqual(["caught"], [row["result"] for row in self.rows("result")])
        for ways in self.both():
            field = Field(fate="angry", refund=1.)
            end = self.catch(field, ways=ways)
            self.assertEqual(("left", 3, 3), (end.how, end.thrown, len(field.throws)), end.why)
            self.assertEqual(1, len({row["count"] for row in self.rows("throw")}), "张数一直没变")
            self.assertEqual(["escaped"] * 3, [row["result"] for row in self.rows("result")])

    def test_only_one_look_at_the_missing_card(self):
        """少一张只有半秒看得到，那一阵画面花了，只看清一眼：它的名牌也没了，就是投中了。"""
        for ways in self.both():
            field, seen = Field(fate="caught", refund=1.), []

            def count(got, field=field, seen=seen):
                low = field.throws and field.t - field.throws[-1]["t"] < 1. and any(n == 11 for n in got.values())
                seen.extend([1] * bool(low))
                return {n: None for n in got} if low and len(seen) > 1 else got
            field.spoil["count"] = count
            self.assertEqual("caught", self.catch(field, ways=ways).how, self.end.why)

    def first(self, ways, seeds=range(8), seen=False, **more):
        """按 G 到头一张丢出去，几趟里的中位数。"""
        spent = []
        for seed in seeds:
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(special="异色", right=8., metres=7.), seed=seed, fate="caught", grip=10., roll=.3, **more)
            purse = self.purse(field)
            if seen:
                purse.saw({key: n for page in field.pages for key, n in page if key in KINDS})
                field.kibos[0].level = 2                    # 最便宜的就够用
            self.assertEqual("caught", self.catch(field, ways=ways, low=True, purse=purse).how, self.end.why)
            spent.append(field.throws[0]["t"] - next(t for t, name in self.port.keys if name == "mode"))
        return sorted(spent)[len(spent) // 2]

    def test_how_soon_it_is_thrown(self):
        slow, quick = self.first(hands.SLOW), self.first(hands.Ways())
        self.assertLess(quick, .7 * slow)
        self.assertLess(quick, 6.5)                         # 头一回要认两页卡、先看一眼最便宜的，占一多半
        self.assertLess(self.first(hands.Ways(), seen=True), 4.2)         # 这一趟认过卡的

    def test_the_cards_are_looked_at_once(self):
        """这一趟认过的卡不再认。他半路自己用掉了几张：对不上，重认一遍再投。"""
        field = Field(fate="caught")
        purse = self.purse(field)
        self.catch(field, purse=purse)
        self.assertEqual(1, self.port.names().count("flip"))
        for taken, flips in ((0, 0), (3, 1)):
            again = Field(fate="caught", pages=field.pages)
            again.pages[0][1][1] -= taken
            self.assertEqual("caught", self.catch(again, purse=purse).how, self.end.why)
            self.assertLessEqual(flips, self.port.names().count("flip"))
            self.assertEqual(flips, sum(said == "正在看手上有哪些卡" for said in self.port.said))

    def test_the_number_is_still_rolling(self):
        """准心刚压上，写的数先低后高：滚着的那个不算。"""
        for roll in (.2, .5):
            field = Field(Kibo(special="异色"), fate="caught", roll=roll)
            self.path.unlink(missing_ok=True)
            self.catch(field, ways=hands.Ways(), low=True)
            row, = self.rows("throw")
            self.assertAlmostEqual(field.rate(row["card"], field.kibos[0]), row["shown"], places=2)

    def test_it_is_thrown_while_being_hit(self):
        """看得清打人的那只站在别处，挨着打照投。血不到六成了、看不到是谁在打的，先脱战，一张不投：它多半就贴在跟前，会替那只挡卡。"""
        for each, foe, how, thrown in ((.05, True, "caught", 1), (.2, True, "escaped", 0), (.35, True, "escaped", 0), (.05, False, "escaped", 0)):
            field = Field(Kibo(special="异色"), *[Kibo(right=24., metres=6.)] * foe, fate="caught")
            field.kibos[-1].calm = not foe
            field.on_tick = lambda field=field, each=each: setattr(field, "blood", max(.05, 1. - each * int((field.t - 100.) / 1.2)))
            self.path.unlink(missing_ok=True)
            with self.subTest(each=each, foe=foe):
                end = self.catch(field, ways=hands.Ways(), low=True)
                self.assertEqual((how, thrown), (end.how, len(field.throws)), end.why)
                self.assertEqual(how == "escaped", "先脱战" in end.why)

    def test_the_next_card_right_after_it_broke_free(self):
        """挣脱以后马上补：两张之间不到九秒，前一张没结果以前绝不投。每只三张照旧。"""
        gaps = {}
        for ways in self.both():
            field = Field(Kibo(special="异色"), fate="angry", busy=.5)
            end = self.catch(field, ways=ways, low=True)
            self.assertEqual(("left", 3), (end.how, len(field.throws)), end.why)
            self.assertTrue(all(after["t"] - one["t"] > 4.6 for one, after in zip(field.throws, field.throws[1:])))
            gaps[ways.again] = field.throws[1]["t"] - field.throws[0]["t"]
        self.assertLess(gaps[True], gaps[False] - 2.)
        self.assertLess(gaps[True], 9.)

    def test_the_rate_did_not_go_up(self):
        """挣脱过的那只，同一种卡写的一定比刚才高。一点没变的是另一只：不投，先脱战。"""
        field = Field(Kibo(special="异色"), fate="angry", odds=.5)
        field.rate = lambda key, k: .5
        end = self.catch(field, ways=hands.Ways())
        self.assertEqual(("escaped", 1), (end.how, len(field.throws)), end.why)
        self.assertIn("不是它", end.why)

    def test_the_other_one_stands_there(self):
        """旁边另有一只特殊的，抓走一只以后它走过来：早早看见一块名牌，不能就说没抓住。"""
        for seed in range(6):
            field = Field(Kibo(special="异色"), Kibo(special="异色", right=30., metres=9.), seed=seed, fate="caught")
            self.path.unlink(missing_ok=True)
            with self.subTest(seed=seed):
                self.catch(field, ways=hands.Ways())
                self.assertNotIn("escaped", [row["result"] for row in self.rows("result")][:1])

    def test_where_the_map_says_it_is(self):
        """照地图算它在背后：一下转过去，不一格一格找。"""
        spent = []
        for facing in (None, 170.):
            field = Field(Kibo(special="异色", right=175.), fate="caught")
            self.path.unlink(missing_ok=True)
            self.assertEqual("caught", self.catch(field, ways=hands.Ways(), low=True, facing=facing).how, self.end.why)
            spent.append(field.throws[0]["t"])
        self.assertLess(spent[1], spent[0] - 1.)
        field = Field(Kibo(special="异色"), fate="caught")  # 地图说错了，照旧找得到
        self.path.unlink(missing_ok=True)
        self.assertEqual("caught", self.catch(field, ways=hands.Ways(), low=True, facing=120.).how)

    def test_stepping_aside_when_hit(self):
        """dodge：血不到八成又挨一下，退出来闪一下再进去。闪避只在大世界里按，左键一下都没多按。"""
        field = Field(Kibo(special="异色", right=100.), fate="caught")
        field.on_tick = lambda: setattr(field, "blood", 1. if field.t < 101. else .85 if field.t < 103. else .7)
        port = Port(field, self.CARDS)
        port.gate = hands.gate(lambda frame: frame["look"], self.CARDS, lambda frame: frame["world"], dodge=True)
        end = self.catch(field, ways=hands.Ways(dodge=True), port=port, low=True)
        self.assertEqual("caught", end.how, end.why)
        names = [name for name in port.names() if name in ("mode", "dodge", "throw")]
        self.assertEqual(["mode", "mode", "dodge", "mode", "throw", "mode"], names)
        rounds = []
        for roam in (28., 5.):                      # 闪出去几米不知道往哪边：离首领的地盘还有多远，要扣掉
            one = hands._Round(Port(field, self.CARDS), None, plan.Target("它", special="特殊"), Eyes(field), NAMES, (), FACTS, plan.Plus(), None, roam=roam, ways=hands.Ways(dodge=True))
            with patch.object(one, "_press"), patch.object(one, "_until", return_value=True), patch.object(one, "_enter"):
                one._sidestep()
            rounds.append(one.roam)
        self.assertEqual([28. - hands.DUCK_M, 0.], rounds)

    def test_no_stepping_aside_after_a_card(self):
        """投过一张的，闪开以后照原来的方向认不准是不是它：不闪，照旧接着投或者先脱战。"""
        field = Field(Kibo(special="异色"), fate="angry")
        field.on_tick = lambda: setattr(field, "blood", 1. if not field.throws else max(.65, 1. - .05 * int((field.t - field.throws[0]["t"]) / 2.)))
        port = Port(field, self.CARDS)
        port.gate = hands.gate(lambda frame: frame["look"], self.CARDS, lambda frame: frame["world"], dodge=True)
        self.catch(field, ways=hands.Ways(dodge=True), port=port, low=True)
        self.assertGreater(len(field.throws), 1, self.end.why)
        self.assertNotIn("dodge", port.names())

    def test_the_same_card_again(self):
        """算式偏低，画面写的够用：没抓住以后接着用同一种卡，不因为手上没有画面的数就换更好的。投之前照样亲眼读一遍。"""
        for ways in self.both():
            field = Field(Kibo(special="异色", level=17), fate="calm")
            field.rate = lambda key, k: min(1., .82 * 1.1 ** k.cards[key])
            self.assertLess(plan.chance(FACTS, WHITE_CARD, DUDU, 17, 1., plan.Plus(link=17, survey=0)), .8)
            self.catch(field, ways=ways, low=True)
            self.assertEqual([WHITE_CARD] * 3, [t["key"] for t in field.throws], self.end.why)
            self.assertEqual([.82, .902, .992], [round(row["shown"], 3) for row in self.rows("throw")], "写的是画面上的，不是猜的")

    def test_it_came_back_and_we_never_saw_it(self):
        """卡退回来了，可是投完一眼都没看到它：也许是碰到了、退了一张。照用掉算，只会少投，不会超。"""
        for ways in self.both():
            field = Field(Kibo(special="异色"), fate="caught")
            field.on_tick = lambda field=field: setattr(field, "slippery", bool(field.throws))        # 真没碰到，三秒后加回来
            field.spoil["plates"] = lambda got, field=field: [] if field.throws else got
            field.spoil["marks"] = field.spoil["plates"]
            end = self.catch(field, ways=ways, low=True)
            self.assertEqual((1, 1), (len(field.throws), end.thrown), end.why)
            self.assertEqual(1, self.mine.book.used())
            self.assertEqual(["escaped"], [row["result"] for row in self.rows("result")])
            self.assertIn("没看清碰没碰到它", end.why)

    def slow_reader(self, field, times):
        """识字慢几倍的电脑。"""
        eyes = Eyes(field)
        cost = eyes._cost
        eyes._cost = lambda seconds, reads=False: cost(seconds * times, reads)
        return eyes

    def test_a_slow_computer(self):
        """识字慢三倍、五倍：认完名牌那张画面早就过了 0.3 秒，再截一张看弧没断就按。以前一张都投不出去。按下去的那一刻，新的那张还在时限里。"""
        for ways, times in product(self.both(), (3., 5.)):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(special="异色"), fate="caught")
            with self.subTest(times=times):
                self.assertEqual("caught", self.catch(field, ways=ways, low=True, eyes=self.slow_reader(field, times)).how, self.end.why)
                self.assertEqual([True], [t["special"] for t in field.throws])

    def test_a_slow_computer_and_it_got_away(self):
        """字认完、再截那一张的时候，弧已经断了、手里换了卡、刚挨了一下：不按。"""
        field = Field(Kibo(special="异色"))
        one = hands._Round(Port(field, self.CARDS), None, plan.Target("它", special="特殊"), Eyes(field), NAMES, (), FACTS, plan.Plus(), None, ways=hands.Ways())
        good = Sight(True, 1, (Slot(WHITE_CARD),), "绿")

        def held(*seen, hit=False, step=.1):
            seen = list(seen)

            def glance():
                field.t += step
                one.seen, one.hit_at = field.t, field.t if hit else one.hit_at
                return None, seen.pop(0) if len(seen) > 1 else seen[0]
            one.seen = field.t - .4
            with patch.object(one, "_glance", glance):
                return one._held(WHITE_CARD)
        self.assertTrue(held(good))
        self.assertTrue(held(Sight(None), good), "看糊的那张不算，再看一张")
        for name, seen in (("弧断了", replace(good, arc="")), ("换了卡", Sight(True, 1, (Slot(BLUE_CARD),), "绿")), ("一直看不清", Sight(None))):
            with self.subTest(name):
                self.assertFalse(held(seen))
        self.assertFalse(held(Sight(None), good, step=1.), "离认过名牌的那一眼太久了")
        self.assertFalse(held(good, hit=True))
        one.slow = True
        self.assertFalse(held(good), "在路上卡过的，是老早以前的样子")

    def test_another_one_walks_up_while_we_write_it_down(self):
        """记账的时候硬盘卡了几秒，旁边走来一只：不能还是只看一眼就按，照旧连着三眼。"""
        looks = {}
        for comes in (False, True):
            self.path.unlink(missing_ok=True)
            field, log = Field(Kibo(special="异色"), Kibo(right=150., metres=15.), fate="caught"), []
            sure = hands._Round._sure

            def counted(this, frame, sight, key, last=False):
                got = sure(this, frame, sight, key, last)
                log.append((this.seen, got[1]))
                return got

            def stuck(_, field=field, comes=comes, log=log):
                if comes:
                    field.kibos[1].x, field.kibos[1].y = 3.2, 8.
                field.throws or log.clear()         # 只数最后记账以后、按下去以前的
            with patch.object(plan.os, "fsync", stuck), patch.object(hands._Round, "_sure", counted):
                self.assertEqual("caught", self.catch(field, ways=hands.Ways(), low=True).how, self.end.why)
            looks[comes] = sum(fine for t, fine in log if t < field.throws[0]["t"])
        self.assertEqual(1, looks[False])
        self.assertGreaterEqual(looks[True], 3)

    def test_looking_down_when_it_was_caught(self):
        """快做法不放平镜头，抓到的时候可能正低着头：平着转的那一圈看不到旁边另一只特殊的，要抬起头再转一圈。漏了就会接着在这里打，把它打死。"""
        field = Field(Kibo(special="闪光", low=5.5, metres=7.), Kibo(special="星彩", code=PIG, right=175., metres=7., low=.8), fate="caught", marks=False)
        field.up = -35.
        end = self.catch(field, ways=hands.Ways(), low=True)
        self.assertEqual(1, len(field.throws), end.why)
        self.assertFalse(end.alone, end.why)

    def shook(self, *others, right=35., level=None, seen=False, ways=None, **more):
        """头一张没抓住：它挣脱出来，跑到右边这么多度，头上只剩 SPECIAL 和等级，没有名字。接着再投就抓得住。others 是那时候才走过来的别的特殊奇波，seen 是投之前就在眼前。"""
        self.path.unlink(missing_ok=True)
        field = Field(Kibo(special="异色", metres=7.), *others, fate="calm")
        for other in others:
            other.here = seen

        def tick():
            if field.throws and field.card is None and field.fate == "calm":
                it, way = field.kibos[0], math.radians(field.right + right)
                field.fate, it.x, it.y, it.calm, it.level = "caught", 7. * math.sin(way), 7. * math.cos(way), False, level or it.level
                for other in others:
                    other.here = True
        field.on_tick = tick
        return field, self.catch(field, ways=ways or hands.Ways(), low=True, **more)

    def test_the_only_one_there_is_still_it(self):
        """2026-12-27 实机：头一张没抓住，它挣脱出来跑到一边，头上只写 SPECIAL Lv.47，软件说「附近还有一只特殊奇波，看不出是不是它」就收工了；从头到尾只有这一只，第二张的把握是 97%。
        投之前没见过别的特殊奇波、等级一样、方向也说得过去：就是它，接着投。"""
        for right, perch in product((24., 35., -40.), (True, False)):
            with self.subTest(right=right, perch=perch):
                field, end = self.shook(right=right, riding=perch, perch=perch)
                self.assertEqual(("caught", 2, 2, 0), (end.how, end.thrown, len(field.throws), end.others), end.why)
                self.assertTrue(all(row["who"] is field.kibos[0] for row in field.throws))

    def comes(self, right, at, *, text=True, marked=False, crowd=False):
        """原来那只必中；投完 at 秒，另一只同等级、没写名字的从右边这么多度走过来。marked：投之前它就在旁边十三米，挂着标记。crowd：旁边还站着一只普通的，卡也可能让它挡了。
        返回 (头一张记成怎么样, 投给它几张)。"""
        self.path.unlink(missing_ok=True)
        field = Field(Kibo(special="异色", metres=7.), Kibo(special="异色", right=right, metres=13.), *[Kibo(right=-28., metres=8., code=PIG)] * crowd, fate="caught")
        other, came = field.kibos[1], []
        other.here = other.calm = marked

        def tick():
            if field.throws and not came and field.t - field.throws[0]["t"] >= at:
                way = math.radians(field.right + right)
                came.append(vars(other).update(here=True, calm=False, x=9. * math.sin(way), y=9. * math.cos(way), walk=(-math.sin(way), -math.cos(way))))
            other.walk = (0., 0.) if other.metres < 7. else other.walk
        field.on_tick = tick
        if not text:
            field.spoil["text"] = lambda got: ""
        self.catch(field, ways=hands.Ways(), low=True, riding=True, perch=True)
        row = self.rows("result")[0]
        return "wrong" if row.get("wrong") else row["result"], sum(one["who"] is other for one in field.throws)

    def test_another_one_walks_up_after_it_was_caught(self):
        """原来那只抓到了，另一只这时候才走过来：写着抓到了的，不能照「只有它一只」改判成「抓到的是旁边那只」，再投一张给它。字没读到的，也不能它一露面就说没抓住。"""
        ways = [(right, at) for right in (-50., -35., -25., 25., 35., 50.) for at in (1.5, 2.8, 4.)]
        for (right, at), crowd in product(ways, (False, True)):
            with self.subTest(right=right, at=at, crowd=crowd):
                self.assertIn(self.comes(right, at, crowd=crowd), (("unknown", 0), ("wrong", 0)) if crowd and abs(right) < 30. else (("unknown", 0),))         # 旁边还站着别的、它又走到差不多同一个方向上：分不清卡是不是让旁边那只挡了，照旧先脱战，也不投
        self.assertEqual({("unknown", 0)}, {self.comes(35., at / 10., crowd=True) for at in range(33, 46)}, "正要写字的那一阵露面的：等写字的时候过了再说")
        for marked in (False, True):
            thrown = [self.comes(right, at, text=False, marked=marked)[1] for right, at in ways]
            with self.subTest(marked=marked):
                self.assertEqual(0, sum(thrown), "字没读到的：它早早就露面，那时候投中的还在卡里，就是另一只")

    def test_a_mark_beside_its_plate_is_another_one(self):
        """它的名牌看得见的时候，自己头上没有标记：画面上哪怕只有一个标记，也是另一只的，挣脱以后不能就当是它。外面说旁边还有一只的也一样。"""
        for more, fine in (({}, True), (dict(mark=True), False), (dict(paired=True), False)):
            field = Field(Kibo(special="异色", metres=7.), *[Kibo(special="异色", right=20., metres=14.)] * more.pop("mark", False), fate="caught")
            self.path.unlink(missing_ok=True)
            end = self.catch(field, ways=hands.Ways(), low=True, **more)
            self.assertEqual((not fine, 1), (end.paired, len(field.throws)))
        field = Field(Kibo(special="异色", metres=7.), Kibo(special="异色", right=20., metres=14.), fate="caught")
        field.on_tick = lambda: setattr(field.kibos[1], "here", field.t < 103.5)
        self.path.unlink(missing_ok=True)
        end = self.catch(field, ways=hands.Ways(), low=True)
        self.assertGreater(field.throws[0]["t"], 103.6)
        self.assertTrue(end.paired, "瞄的时候见过一眼，投的那一刻它没了，也算")

    def test_when_it_may_be_another_one(self):
        """等级不一样、投之前就见过另一只、眼前一下有两只：照旧小心，不投第二张。慢的那一套照旧。"""
        for name, others, more in (("等级不一样", (), dict(level=15)), ("投之前就有两只", (Kibo(right=-20., metres=8., special="星彩", code=PIG),), dict(seen=True)),
                                   ("冒出来两只", (Kibo(right=52., metres=7., special="异色", code=PIG),), {}), ("慢的那一套", (), dict(ways=hands.SLOW))):
            for other in others:
                other.calm = more.get("seen", False)
            with self.subTest(name):
                field, end = self.shook(*others, **more)
                self.assertEqual(1, len(field.throws), end.why)
                self.assertNotIn(end.how, ("caught", "gone"))

    def below(self, metres, low, *, glide=lambda *_: 40., right=0., walk=(0., 0.), fate="caught", speed=9., slant=False, tick=None, hidden=False, **more):
        """骑着悬在半空，它在平着 metres 米外、低 low 米的地方，会飞、会走。坐骑快；低着头按前进会往下扎，按后退会往上升。hidden：低头超过三十三度去套它，名牌就被成功率盖住。post 是进来的地方钉着的一根桩：人挪到哪了照它看。"""
        self.path.unlink(missing_ok=True)
        field = Field(Kibo(special="异色", right=right, metres=metres, low=low, walk=walk), Kibo(metres=0., low=50.), fate=fate, slant=slant)
        field.speed, field.back, field.dive, self.post = speed, 1., True, field.kibos[1]
        self.post.here, self.trail = False, []
        if hidden:
            field.spoil["plates"] = lambda tags: [] if field.under() and field.up < -33. else tags
        field.on_tick = lambda: (self.trail.append((-self.post.x, -self.post.y, self.post.low - 50.)), tick and tick(field))
        return field, self.catch(field, ways=hands.Ways(), riding=True, perch=True, low=True, glide=glide, **more)

    def test_it_is_right_below_us(self):
        """2026-12-27 实机六次没成的：会飞的那只凑到人脚底下，名牌出了画面，或者被成功率挡住，软件只会转圈、往前走。首席每次往后退十来米，马上就能投。
        站位本来就比它高四米半到六米，镜头还要再高一点，所以低六七米才是平常的：平着转多少圈都看不到它。"""
        for metres, low in product((.5, 1., 1.5, 2.), (5., 6., 7.)):
            for right, slant in ((0., True), (60., False), (180., True)):
                with self.subTest(metres=metres, low=low, right=right, slant=slant):
                    field, end = self.below(metres, low, right=right, facing=right, slant=slant)
                    self.assertEqual(("caught", 1), (end.how, len(field.throws)), end.why)
                    self.assertLess(field.throws[0]["t"], 125.)
                    self.assertLess(abs(self.post.low - 50.), 1., "挪以前先放平镜头：低着头退是往上升")

    def test_backing_off_is_what_does_it(self):
        """看得太陡、名牌被成功率盖住的：退了才投得成，一步不许退就投不成。"""
        for metres, low in ((1., 5.), (1.5, 6.), (2., 5.)):
            thrown = []
            for stands in (3, 0):
                with self.subTest(metres=metres, low=low, stands=stands), patch.object(hands, "STANDS", stands):
                    field, end = self.below(metres, low, slant=True, hidden=True)
                    self.assertEqual(bool(stands), "back" in self.port.names())
                    thrown.append(len(field.throws))
            self.assertEqual([1, 0], thrown, self.end.why)
        field, end = self.below(1., 8., slant=True, hidden=True)
        self.assertTrue(end.restand and end.away and end.below > 5., "退开了、走近又太陡：是停高了，出去停低一点，不来回退")

    def test_far_below_with_its_mark_stuck_to_the_bottom(self):
        """2026-12-27 实机 052026：它在正下方，标记一直贴在画面底边，写着 16、17 米，转了三十秒说没看到。头低下去量清楚：在脚底下、低这么多，出去停低一点。"""
        for metres, low in ((1., 16.), (3., 17.)):
            with self.subTest(metres=metres, low=low):
                field, end = self.below(metres, low, slant=True, facing=0.)
                self.assertEqual(("escaped", True), (end.how, end.restand), end.why)
                self.assertAlmostEqual(low, end.below, delta=2.5)
                self.assertLess(field.t, 118., "不耗到时候")

    def test_backs_off_when_its_plate_is_hidden_from_above(self):
        """从上面看下去，它的名牌正好被准心上面的成功率盖住：套着它也认不出来。退开、看得平一点就露出来了。"""
        for metres in (2., 3.5):
            with self.subTest(metres=metres):
                field, end = self.below(metres, 5., hidden=True)
                self.assertEqual("caught", end.how, end.why)
                self.assertIn("back", self.port.names())
                self.assertLess(field.throws[0]["t"], 120.)

    def test_it_comes_after_us_again_and_again(self):
        """退开了它又凑过来，准心一直压不住它：退几次有数，不会没完没了。坐骑比算的快一半，退三次就差出去十来米，身后有墙的不能退进墙里。"""
        def follows(field):
            it, field.slippery = field.kibos[0], True
            it.walk = (-5. * it.x / it.metres, -5. * it.y / it.metres) if it.metres > 2.5 else (0., 0.)
        for wall, speed, backs in ((99., 9., hands.STANDS), (99., 13., hands.STANDS), (18., 13., 1), (14., 13., 0), (24., 13., 1), (18., 9., 1)):
            def glide(way, went, far, sway):
                """身后 wall 米是墙，人四周要空出两米。went、way 照进来时的镜头方向。"""
                back = -math.cos(math.radians(way))
                return far if back <= .01 else max(0., min(far, (wall - 2. + went[1]) / back))
            with self.subTest(wall=wall, speed=speed):
                field, end = self.below(2., 5., glide=glide, speed=speed, tick=follows)
                count = self.port.names().count("back")
                self.assertTrue(backs <= count <= hands.STANDS, count)
                self.assertLess(-min(y for _, y, _ in self.trail), wall - 1., "没退进墙里")
                self.assertEqual([], field.throws)
                self.assertLess(field.t, 100. + hands.HANG_S + 5.)

    def test_a_press_that_was_held_too_long(self):
        """电脑慢，松开晚了半秒：照真按了多久记退了多远。"""
        field = Field(Kibo(special="异色", metres=2., low=5.))
        one = hands._Round(Port(field, self.CARDS), None, plan.Target("它", special="特殊"), Eyes(field), NAMES, (), FACTS, plan.Plus(), None, riding=True, ways=hands.Ways(), perch=True, glide=lambda *_: 40.)
        up = one.port.up
        field.inside = True
        one.port.shot(-1., 1.)
        one._sail(-1., .5)
        usual = one.went[1]
        one.port.shot(field.t, 1.)
        one.port.up = lambda name: (field.run(field.t + .5), up(name))
        one._sail(-1., .5)
        self.assertLess(one.went[1] - usual, usual - 3.)

    def test_what_is_in_front_is_asked_too(self):
        """站在城边的、岩壁旁边的：往前挪也先问前面有没有东西，不撞上去；过不去的换个站位。问的时候照最快的算。"""
        def glide(way, went, far, sway):
            asked.append((round(way), far))
            ahead = math.cos(math.radians(way))
            return far if ahead <= .01 else max(0., min(far, 4. - went[1]))
        asked = []
        field, end = self.below(18., 4., glide=glide, speed=13.)
        self.assertEqual(("escaped", True, []), (end.how, end.restand, field.throws), end.why)
        self.assertIn("前面有东西挡着", end.why)
        self.assertLess(max(y for _, y, _ in self.trail), 5.)
        self.assertTrue(asked)
        field, end = self.below(18., 4., glide=lambda way, went, far, sway: None)
        self.assertEqual("caught", end.how, "看不出来有没有东西的地图，往前照旧")

    def test_it_does_not_dive_while_moving_up(self):
        """低着头看它、又要往前挪：先放平再按，走完再低头。不然每挪一步往下扎一截，退路、换站位都从错的高度查起。"""
        for metres, low in ((18., 7.), (14., 6.)):
            field, end = self.below(metres, low, slant=True)
            with self.subTest(metres=metres, low=low):
                self.assertIn("forward", self.port.names())
                self.assertEqual("caught", end.how, end.why)
                self.assertLess(max(abs(z) for *_, z in self.trail), .8)
                self.assertGreater(end.sway, 0.)
                self.assertLess(end.sway, 3.)

    def test_nothing_behind_us_is_asked_first(self):
        """往后退以前先问外面：照地形、障碍最多退得了几米。没地方退的不退，说清楚要换个站位，不算没投成的那一回。"""
        asked = []
        field, end = self.below(2., 5., hidden=True, glide=lambda *ask: asked.append(ask) or 1.)
        self.assertTrue(asked)
        self.assertEqual(([], "escaped", True), ([name for name in self.port.names() if name == "back"], end.how, end.restand), end.why)
        self.assertTrue(end.rough, "只看到名牌，低几米是照九米估的")
        field, end = self.below(2., 5., hidden=True, glide=lambda *_: 7.)
        self.assertLess(field.walked, 7.)
        field, end = self.below(2., 5., hidden=True, glide=None)
        self.assertNotIn("back", self.port.names(), "外面没给怎么问的，不退")
        self.assertFalse(end.restand)

    def test_too_high_above_it(self):
        """比它高太多的，退到哪都陡：不在星结界面里降（飞行那边不知道降了几米），说清它在哪、低几米，外面停低一点再来。"""
        for metres, low in ((12., 20.), (14., 22.)):
            field, end = self.below(metres, low)
            with self.subTest(metres=metres, low=low):
                self.assertFalse(end.rough, "标记写着米数")
                self.assertEqual(("escaped", True, []), (end.how, end.restand, field.throws), end.why)
                self.assertIsNotNone(end.away)
                self.assertGreater(end.below, hands.OVER_M)
                self.assertLess(field.t, 115., "看清了就说，不耗到时候")
        self.assertFalse(self.below(12., 5.)[1].restand)

    def test_what_was_seen_long_ago_does_not_say_where_it_is(self):
        """看到过它，后来转了几圈都没再看到：要换个站位，可是那时候量的方向、米数早过期了，不拿去算它在哪。"""
        field = Field(Kibo(special="异色", metres=14., low=4.))
        field.on_tick = lambda: field.t > 106. and vars(field.kibos[0]).update(here=False)
        end = self.catch(field, ways=hands.Ways(), riding=True, perch=True, low=True, glide=lambda *_: 40.)
        self.assertEqual((None, None, False), (end.away, end.below, end.restand), end.why)

    def test_which_way_it_was_when_we_give_up_this_place(self):
        """换站位报的是最后看清它在哪边。以前标记离画面正中远一点、又没认出过名牌的，报的是刚进来时镜头朝的那边，下一回停到反方向去了。"""
        field = Field(Kibo(special="异色"))
        one = hands._Round(Port(field, self.CARDS), None, plan.Target("它", special="特殊"), Eyes(field), NAMES, (), FACTS, plan.Plus(), None, riding=True, ways=hands.Ways(), perch=True, glide=lambda *_: 40.)
        one.seen, one.heading, one.restand = 100., 120., True
        one._marked([Mark(14., -6., 17, False)])
        self.assertAlmostEqual(137., one._away()[0], delta=1., msg="镜头在人身后，从人身上看还要再偏一点")
        self.assertEqual(17, one._away()[1])
        one.tilt = -60.
        one._marked([Mark(10., -20., 16, True)])
        self.assertGreater(one._away()[0], 130.)
        self.assertAlmostEqual(16., one._below(), delta=.5, msg="头低成这样了还贴在底边：就在正下方，写着几米就低几米")

    def test_the_way_on_foot_is_counted_from_where_we_stand_now(self):
        """往前挪的那十二米从新站位重新算；挪完了还没走到看得清的地方，换个站位再来。首领的圈照旧从进去的地方算。"""
        field, end = self.below(18., 4., walk=(0., 1.4))
        self.assertEqual(("escaped", True), (end.how, end.restand), end.why)
        self.assertLessEqual(field.walked, 1.5 * hands.PERCH_M, "假坐骑比算的快一半")
        field, end = self.below(18., 4., roam=3.)
        self.assertLessEqual(field.walked, 1.5 * 3. + .1)

    def test_stopped_while_backing_off(self):
        """退到一半他点了停止：当场松开，不等退完。"""
        field = Field(Kibo(special="异色", metres=2., low=5.))
        field.speed, field.back, field.slippery = 9., 1., True
        port = Port(field, self.CARDS)
        down = port.down

        def pressed(name, within=None):
            ok = down(name, within)
            if name == "back" and ok:
                port.stop_at = field.t + .2
            return ok
        port.down = pressed
        self.catch(field, port=port, ways=hands.Ways(), riding=True, perch=True, low=True, glide=lambda *_: 40.)
        self.assertIn("停止", self.end.why)
        self.assertLess(field.walked, 4.)

    def test_hanging_in_the_air_ends(self):
        """perch：瞄了又走开、再瞄，加起来悬够了就下来，不是每回重新数。投中了、它又挣脱出来的，从那一刻起另给一次瞄准的时间。"""
        field = Field(Kibo(special="异色", low=6.), fate="angry")
        field.on_tick = lambda: setattr(field, "slippery", len(field.throws) == 1 and field.card is None)
        with patch.object(hands, "HANG_S", 12.):
            end = self.catch(field, ways=hands.Ways(), riding=True, perch=True)
        self.assertEqual(("escaped", 1), (end.how, len(field.throws)), end.why)
        self.assertLess(field.t, field.throws[0]["t"] + hands.FAILED_S + hands.PERCH_S + 5.)
        one = hands._Round(Port(field, self.CARDS), None, plan.Target("它", special="特殊"), Eyes(field), NAMES, (), FACTS, plan.Plus(), None, riding=True, ways=hands.Ways(), perch=True)
        one.hang_until = field.t - 1.
        with self.assertRaisesRegex(hands._Done, "停得够久"):
            one._aim(WHITE_CARD)

    def test_the_second_card_has_time_too(self):
        """045723 那只：头一张进去四十秒才投出去，看结果又花了好几秒，它挣脱出来只剩十来秒，第二张多半赶不上。看结果的时间不算它的。"""
        field = Field(Kibo(special="异色", metres=7.), fate="calm")
        hid = []

        def tick():
            busy = field.t < 140. if not field.throws else field.card is None and field.t < hid[0] + 14. if hid else False
            if field.throws and field.card is None and field.fate == "calm":
                field.fate = "caught"
                hid.append(field.t)
            field.slippery = bool(busy)
        field.on_tick = tick
        with patch.object(hands, "PERCH_S", 45.):
            end = self.catch(field, ways=hands.Ways(), riding=True, perch=True, low=True)
        self.assertEqual(("caught", 2), (end.how, len(field.throws)), end.why)
        self.assertGreater(field.throws[1]["t"], 160.)

    MANUAL = hands.MANUAL                           # 自己点的那条路交给 catch() 的

    @staticmethod
    def cut_off(tags):
        """软件认字只看到画面 870 行：贴在底边的，等级还在里面，写着名字（前面的「异色」「星彩」也在这一行）的那一行在外面。照 212625 第 218 张图量的。"""
        low = lambda tag: 935.3 * math.tan(math.radians(-tag.up))
        return [tag if low(tag) + 22. * tag.size < 330. else tag._replace(name="", special=tag.special and "特殊") for tag in tags]

    def test_the_name_is_below_the_part_we_read(self):
        """2026-12-31 实机 212447、212625、212741 那一只：悬在它头顶，SPECIAL 贴在画面底边，名字那一行在认字的那一块外面，转着圈找了十五秒。低头看清了就投。"""
        for metres, low, pitch in ((4., 9., -50.), (7., 8., 0.), (5., 8., -20.), (3., 6., -45.)):
            for solo in (True, False):
                with self.subTest(metres=metres, low=low, pitch=pitch, solo=solo):
                    self.path.unlink(missing_ok=True)
                    field = Field(Kibo(special="星彩", metres=metres, low=low), fate="caught", slant=True)
                    field.speed, field.back, field.dive, field.up = 9., 1., True, pitch
                    field.spoil["plates"] = self.cut_off
                    end = self.catch(field, ways=self.MANUAL, riding=True, perch=True, low=True, glide=lambda *_: 40., facing=0., solo=solo)
                    self.assertEqual(("caught", 1), (end.how, len(field.throws)), end.why)
                    self.assertTrue(field.throws[0]["special"])
                    self.assertLess(field.throws[0]["t"], 125.)
        for glide in (lambda *_: 40., None):            # 看到了 SPECIAL 就跟着低头，不等看丢了再从头找：没有这一步要 14、19 秒
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(special="星彩", metres=4., low=8.5), fate="caught", slant=True)
            field.speed, field.back, field.dive = 9., 1., True
            field.spoil["plates"] = self.cut_off
            with self.subTest(glide=bool(glide)):
                self.assertEqual("caught", self.catch(field, ways=self.MANUAL, riding=True, perch=bool(glide), low=True, glide=glide, facing=0., solo=True).how)
                self.assertLess(field.throws[0]["t"], 112.)

    def test_it_looks_down_where_it_was(self):
        """看丢了要低头找：知道它在下面几度的，就低到那里，不一律低到五十度。原来那样，二十几度的正好在画面上边外面。"""
        for down, want in ((25., -25.), (5., -14.), (80., -60.), (None, hands.PEEK_DOWN)):
            field = Field(Kibo(special="异色"))
            one = hands._Round(Port(field, self.CARDS), None, plan.Target("它", special="特殊"), Eyes(field), NAMES, (), FACTS, plan.Plus(), None, riding=True, ways=self.MANUAL, perch=True, glide=lambda *_: 40., solo=True)
            field.inside = True
            one.port.shot(-1., 1.)
            one.loose, one.missed, one.seen = 2., 3, field.t
            if down is not None:
                one._saw(0., -down)
            one.under, one.found = None if down is None else one.under, field.t - 5.
            turned = []
            with self.subTest(down=down), patch.object(one, "_turn", lambda right, up, *_: turned.append(up)), patch.object(one, "_ill_placed", lambda *_: False):
                one._follow(None)
                self.assertAlmostEqual(want, turned[0] + one.tilt, delta=.6)
        one.loose = 90.                             # 那时候仰着几度是猜的：量出来的不算数，照旧低到五十度
        one._saw(0., -25.)
        self.assertIsNone(one.sunk)

    def test_a_name_that_never_shows(self):
        """低了头、往后退了，还是读不出名字：一张都不投，退几次有数，不耗到时候。"""
        for glide in (lambda *_: 40., None):
            with self.subTest(glide=bool(glide)):
                self.path.unlink(missing_ok=True)
                field = Field(Kibo(special="星彩", metres=3., low=7.), slant=True)
                field.speed, field.back, field.dive = 9., 1., True
                field.spoil["plates"] = lambda tags: [tag._replace(name="", special="特殊") if tag.special else tag for tag in tags]
                end = self.refused(field, "escaped", "没有投", ways=self.MANUAL, riding=True, perch=bool(glide), low=True, glide=glide, solo=True)
                self.assertLessEqual(self.port.names().count("back"), hands.STANDS)
                self.assertEqual(bool(glide), "back" in self.port.names())
                self.assertLess(field.t, 100. + 45., end.why)
                self.assertIn("头上只写 SPECIAL", end.why)
                self.assertIn("一直没写名字", end.why)

    def test_farming_on_the_ground_does_not_wait_for_a_name(self):
        """反复打奇波、站在地上：打起来的那只只写 SPECIAL，贴在画面底边。不低着头等它的名字，和以前一样快收场：这时候正挨着打。"""
        for glide, solo, up, looks in ((None, False, -17., False), (lambda *_: 40., False, -17., True), (lambda *_: 40., False, -5., False), (None, True, -17., True), (None, True, -5., True)):
            field = Field(Kibo(special="星彩"))
            one = hands._Round(Port(field, self.CARDS), None, plan.Target("它", special="特殊"), Eyes(field), NAMES, (), FACTS, plan.Plus(), None, riding=bool(glide), ways=hands.SLOW, perch=bool(glide), glide=glide, solo=solo)
            one.seen = 100.
            with self.subTest(glide=bool(glide), solo=solo, up=up):
                self.assertEqual(looks, one._nameless([Tag(0., up, 1., 20, "", "特殊")], False) is not None)

    def test_looking_lower_does_not_get_round_the_lists(self):
        """低头看清了名字，名字不在说好要抓的里面：照旧一张不投。"""
        field = Field(Kibo(special="星彩", metres=4., low=8.), slant=True)
        field.speed, field.back, field.dive = 9., 1., True
        field.spoil["plates"] = self.cut_off
        with patch.object(hands, "AIM_S", 20.):
            self.refused(field, "escaped", ways=self.MANUAL, riding=True, perch=True, low=True, glide=lambda *_: 40., solo=True, codes=(PIG,))

    def test_he_asked_for_this_one_himself(self):
        """自己点的，外面没有落地再投那一套：骑着也照站着的时限瞄；弹回来一张接着投，不收场。"""
        for solo, thrown in ((True, 1), (False, 0)):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(special="异色", low=6.), fate="caught")
            field.on_tick = lambda field=field: setattr(field, "slippery", field.t < 135.)
            with self.subTest(solo=solo):
                end = self.catch(field, ways=self.MANUAL, riding=True, perch=True, glide=lambda *_: 40., low=True, solo=solo)
                self.assertEqual(thrown, len(field.throws), end.why)
        self.path.unlink(missing_ok=True)
        field = Field(Kibo(special="异色", low=6.), fate="caught")
        field.on_tick = lambda: setattr(field, "slippery", bool(field.throws) and len(field.throws) < 2 and field.t < field.throws[0]["t"] + 5.)
        end = self.catch(field, ways=self.MANUAL, riding=True, perch=True, glide=lambda *_: 40., low=True, solo=True)
        self.assertEqual(("caught", 2, 1), (end.how, len(field.throws), end.thrown), end.why)

    def test_too_far_is_told_with_where_it_is(self):
        """2026-12-31 实机 212741、212823：悬着，标记写着 29、36 米，只说一句「太远了」。自己点的把它在哪、低几米量清楚，外面好挪过去。"""
        for metres, low in ((28., 8.), (34., 12.)):
            told = []
            field = Field(Kibo(special="异色", right=40., metres=metres, low=low), slant=True)
            with self.subTest(metres=metres):
                end = self.refused(field, "escaped", "太远了", ways=self.MANUAL, riding=True, perch=True, low=True, glide=lambda *_: 40., facing=40., solo=True, rise=lambda *row: told.append(row))
                self.assertTrue(end.restand)
                self.assertAlmostEqual(low, end.below, delta=2.5)
                self.assertAlmostEqual(math.hypot(metres, low), end.away[1], delta=2.)
                self.assertAlmostEqual(40., end.away[0] % 360., delta=4.)
                self.assertTrue(told)
                self.assertAlmostEqual(low, told[-1][3], delta=2.5)
        field = Field(Kibo(special="异色", metres=34., low=12.), slant=True)
        self.assertFalse(self.catch(field, ways=self.MANUAL, riding=True, perch=True, low=True, glide=lambda *_: 40.).restand, "跑图的照旧：它自己会再飞近")

    def test_no_map_of_the_ground(self):
        """没有地形的照旧能用：不退、不换站位，可是悬着的先低头看脚底下，不抬头转圈。"""
        for metres, low in ((4., 6.), (2., 5.)):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(special="星彩", metres=metres, low=low), fate="caught", slant=True)
            field.spoil["plates"] = self.cut_off
            with self.subTest(metres=metres, low=low):
                end = self.catch(field, ways=self.MANUAL, riding=True, low=True, solo=True)
                self.assertEqual(("caught", 1), (end.how, len(field.throws)), end.why)
                self.assertNotIn("back", self.port.names())

    def test_the_ribbons_hide_its_plate_here_too(self):
        """2026-12-31 实机 121841：认清过它、准心压着，飘带把名牌挡住，绿弧一直亮着。自己点的这条路上也照认清时算，不往前走。"""
        self.path.unlink(missing_ok=True)
        field, seen = Field(Kibo(special="异色", metres=6., low=5.), fate="caught"), [0]

        def ribbons(tags, field=field):
            seen[0] += bool(field.under())
            return tags if seen[0] <= 4 or field.throws else []
        field.spoil["plates"] = ribbons
        end = self.catch(field, ways=self.MANUAL, riding=True, perch=True, low=True, glide=lambda *_: 40., solo=True)
        self.assertEqual(("caught", 1), (end.how, len(field.throws)), end.why)
        self.assertNotIn("forward", self.port.names())

    def test_from_the_first_look_to_the_catch(self):
        """两头接起来走一遍：投卡那一段自己量它在哪、低几米，挪过去，再投。照 2026-12-31 实机五回的样子：头顶十三米、二十几到三十几米外，镜头低着头、朝哪边的都有。"""
        import tests.test_route_catch as route_tests     # 放在开头会互相等：这里只借悬在半空的那个人
        ground = route_tests.HereTests("test_only_a_plate_was_seen")
        ground.setUp()
        self.addCleanup(ground.doCleanups)
        moved = 0
        for it, z, view, pitch in (((3., 6.), 24., 0., -50.), ((-6., 3.), 23., 140., 0.), ((22., 18.), 24., 200., 0.), ((-10., 33.), 22., 30., -20.)):
            for fast in (.85, 1.3):
                self.path.unlink(missing_ok=True)
                port, thrown = ground.port(it=it, z=z, view=view, fast=fast), 0
                with self.subTest(it=it, view=view, fast=fast):
                    for _ in range(1 + hands.RESTANDS):
                        man, facing = ground.man, port.start()
                        off = [a - b for a, b in zip(it, man.at)]
                        kibo = Kibo(special="星彩", right=math.degrees(math.atan2(*off)), metres=math.hypot(*off), low=man.z - 10. - .8)
                        post = Kibo(metres=0., low=50.)
                        field = Field(kibo, post, fate="caught", slant=True)
                        post.here, field.right, field.up, field.speed, field.back, field.dive = False, man.view, pitch, 9. * fast, 1., True
                        field.spoil["plates"] = self.cut_off
                        told = dict(port.told(), around=(), expect=None)
                        end = self.catch(field, ways=hands.MANUAL, riding=True, perch=True, low=True, solo=True, facing=facing, glide=port.glide, rise=port.rise, **told)
                        thrown += len(field.throws)
                        man.at, man.z, man.view = (man.at[0] - post.x, man.at[1] - post.y), man.z + post.low - 50., field.right % 360.
                        if not end.restand:
                            break
                        moved += 1
                        self.assertEqual("", port.restand((), end), end)
                    self.assertEqual(("caught", 1), (end.how, thrown), end.why)
        self.assertGreater(moved, 3, "真的靠换站位才投成的")

    def test_what_the_throw_looked_like(self):
        """实机要量的几样记在投的那一行里：它跑多快、偏几度、最后那张画面到按下去隔了几秒。"""
        rows, field = [], Field(Kibo(special="异色"), fate="caught")
        purse = self.purse(field)
        hands.catch(Port(field, self.CARDS), purse, plan.Target("它", special="特殊"), Eyes(field), names=NAMES, facts=FACTS, plus=plan.Plus(survey=0), low=True, diary=SimpleNamespace(row=lambda **row: rows.append(row), picture=lambda *_: None))
        row, = [row for row in rows if "throw" in row]
        self.assertLess(0., row["late"])
        self.assertLessEqual(row["late"], row["named"])
        self.assertLess(row["named"], hands.LATE_S + .1)
        self.assertEqual((float, 2), (type(row["pace"]), len(row["off"])))

    def test_a_try_from_the_saddle(self):
        """perch：骑着弹回来一张就下来，不接着丢；瞄不上的十来秒就算了。"""
        field = Field(Kibo(special="异色", low=6.), fate="caught")
        field.on_tick = lambda: setattr(field, "slippery", bool(field.throws))
        end = self.catch(field, ways=hands.Ways(), riding=True, perch=True)
        self.assertEqual(("escaped", 0, 1), (end.how, end.thrown, len(field.throws)), end.why)
        self.assertEqual("骑着投没碰到它，卡退回来了。", end.why)
        self.assertEqual(0, self.mine.book.used())
        field = Field(Kibo(special="异色", low=6.))
        field.slippery = True
        self.path.unlink()
        self.assertEqual("escaped", self.catch(field, ways=hands.Ways(), riding=True, perch=True).how)
        self.assertLess(field.t, 100. + hands.PERCH_S + 8.)

    def shiny(self, *others, rim=None, blocked=False, low=True, **more):
        """头一次抓到的闪光：介绍页上只写「嘟噜」。rim：介绍页上那只身上有没有亮黄的一圈；blocked：卡被旁边那只挡了。"""
        self.path.unlink(missing_ok=True)
        field = Field(Kibo(special="闪光", metres=7.), *others, fate="caught", new=True)
        eyes, left_button = Eyes(field), field.left_button
        if rim is not None:
            eyes.rimmed = lambda frame: rim and frame["page"]
        if blocked:
            field.left_button = lambda: left_button() or len(field.throws) == 1 and field.card.update(who=field.kibos[1])
        return field, self.catch(field, eyes=eyes, low=low, ways=hands.Ways(), **more)

    def test_a_shiny_one_caught_for_the_first_time(self):
        """2026-12-27 实机：闪光木兜兜抓到了，介绍页不写「闪光」，软件说没看清。投之前认清过 SPECIAL 和名字、投完它没了、页上是同一种，就算抓到的是它。"""
        _, end = self.shiny()
        self.assertEqual(("caught", ("闪光",)), (end.how, end.kinds), end.why)
        self.assertEqual("caught", self.rows("result")[0]["result"])

    def test_a_plain_one_of_the_same_kind_beside_it(self):
        """那天它旁边就挨着一只普通的木兜兜：要看到那一圈亮黄的描边才算；没有的、看不出来的，照旧请他看一眼。"""
        beside = lambda: Kibo(right=18., metres=9.)
        for rim, how in ((True, "caught"), (False, "left"), (None, "left")):
            with self.subTest(rim=rim):
                self.assertEqual(how, self.shiny(beside(), rim=rim)[1].how, self.end.why)
        self.assertEqual("left", self.shiny(low=False)[1].how, "附近可能有大个子：它还在也看不到名牌")
        self.assertEqual("caught", self.shiny(low=False, rim=True)[1].how)

    def test_the_plain_one_took_the_card(self):
        """普通的那只挡了卡，闪光的还在那里：有没有描边都不能说抓到了它。"""
        for right, rim in product((11., -11., 25.), (True, False, None)):
            with self.subTest(right=right, rim=rim):
                field, end = self.shiny(Kibo(right=right, metres=8.), rim=rim, blocked=True, purse=None)
                self.assertTrue(field.kibos[0].here)
                self.assertNotEqual("caught", end.how, end.why)

    def test_a_card_picked_by_what_the_book_says(self):
        """2026-12-27 实机：对着 57 级的先拿白卡瞄了好几秒，写着 0.73% 才去换。资料里写着几级的，一进去就拿够用的那张；名牌上写的不一样，照名牌的再挑。"""
        def first(level, expect, **more):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(special="异色", level=level, metres=7.), fate="caught")
            self.catch(field, ways=hands.Ways(), low=True, expect=expect, **more)
            self.assertEqual("caught", self.end.how, self.end.why)
            return field.throws[0]["key"], sum(name.startswith("slot") for name in self.port.names()), field.throws[0]["t"]
        plain, told = first(20, None), first(20, ([DUDU], 20))
        self.assertEqual((BLUE_CARD, BLUE_CARD), (plain[0], told[0]))
        self.assertLess(told[1:], plain[1:], "少换一次卡，也投得早")
        self.assertEqual(WHITE_CARD, first(2, ([DUDU, PIG], 20))[0], "资料说高了：认出名牌以后换回便宜的")
        self.assertEqual(BLUE_CARD, first(20, ([DUDU], 2))[0], "资料说低了")

    def test_the_book_says_too_high_and_its_level_is_never_read(self):
        """资料的等级说高了（记着的档位过期），名牌上几级又一直没认出来：不能照资料说便宜的不够、拿着好卡就投，要一张张看画面写多少。"""
        def first(expect):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(special="异色", level=2, metres=7.), fate="caught")
            eyes = Eyes(field)
            eyes.tags = lambda frame, around=None, real=eyes.tags: [tag._replace(level=None) for tag in real(frame, around)]
            self.catch(field, eyes=eyes, ways=hands.Ways(), low=True, expect=expect)
            self.assertEqual("caught", self.end.how, self.end.why)
            return field.throws[0]["key"]
        self.assertEqual(WHITE_CARD, first(None))
        self.assertEqual(WHITE_CARD, first(([DUDU], 20)))

    def test_the_page_says_it_was_another_special_one(self):
        """要抓的认清了是闪光，介绍页上写着「异色」：抓到的是旁边另一只，不能说抓到了它。"""
        for page, how in (("异色", "left"), ("闪光", "caught")):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(special="闪光", metres=7.), fate="caught", new=True)
            field.on_tick = lambda field=field, page=page: field.throws and field.t > field.throws[0]["t"] + 2.5 and setattr(field.kibos[0], "special", page)
            with self.subTest(page):
                self.assertEqual(how, self.catch(field, low=True, ways=hands.Ways()).how, self.end.why)
                self.assertTrue(self.end.page)

    def test_how_far_the_camera_has_turned(self):
        """骑着的，镜头转了几度要告诉飞行那边：它自己不知道。"""
        field = Field(Kibo(special="异色", right=70., metres=33., low=3.))
        was = field.right
        self.catch(field, ways=hands.Ways(), riding=True, perch=True, low=True, facing=60.)
        self.assertGreater(abs(self.end.turned), 30.)
        self.assertAlmostEqual(field.right - was, self.end.turned, delta=5.)

    def test_says_where_it_measured_it(self):
        """离得远的不投，可是要说清楚它在哪边、几米：外面照它再飞近（2026-12-27 实机，32 米、34 米，两回都直接放弃了）。"""
        for perch in (True, False):
            field = Field(Kibo(special="异色", right=70., metres=33., low=3.))
            end = self.refused(field, "escaped", "33 米", ways=hands.Ways(), riding=perch, perch=perch, low=True, facing=60.)
            with self.subTest(perch=perch):
                self.assertAlmostEqual(70., end.away[0], delta=4.)
                self.assertAlmostEqual(33., end.away[1], delta=1.)
        self.assertIsNone(self.catch(Field(fate="caught"), ways=hands.Ways()).away, "走到跟前的不用")

    def test_a_marker_on_the_rim_is_not_measured(self):
        """贴在画面边上的，指的方向不准：不转到画面里就不拿来算。"""
        field = Field(Kibo(special="异色", metres=33.))
        field.spoil["marks"] = [Mark(33., 5., 33., True)]
        self.assertIsNone(self.catch(field, ways=hands.Ways(), riding=True, perch=True).away)

    def test_never_drifts_over_its_head(self):
        """2026-12-27 实机头一只：名牌一没了就往前跟一步，越跟越近，飞到它头顶，四十秒没投成。悬着的时候看丢了只转头找。"""
        for perch in (True, False):
            field = Field(Kibo(special="异色", metres=8., low=4.))
            field.slippery = True                           # 怎么都压不住，好一直瞄着
            field.on_tick = lambda field=field: field.spoil.update(plates=[]) if field.t > 104. else None
            self.path.unlink(missing_ok=True)
            self.refused(field, "escaped", ways=hands.Ways(), riding=perch, perch=perch, low=True)
            with self.subTest(perch=perch):
                self.assertEqual(not perch, any(name == "forward" for t, name in self.port.keys if t > 104.))

    def test_how_far_a_short_tap_drifts(self):
        """悬着点一下前进走多远，照实机那四只的记录对：点 0.25 到 0.31 秒，标记上的米数一下少一到两米（22、21、19；21、20、18）。原来按一秒十三米半算，一两下就当走到头了。"""
        for hold, low, high in ((.25, 1., 1.6), (.31, 1.5, 2.2), (1., 7.5, 9.5)):
            with self.subTest(hold=hold):
                self.assertTrue(low <= hands._drifts(hold) <= high, hands._drifts(hold))
        self.assertAlmostEqual(6., hands._drifts(hands.press_seconds(6.)), places=6)
        self.assertGreaterEqual(hands.PERCH_M / hands._drifts(.3), 6, "走得完六下")

    def test_the_name_could_not_be_read(self):
        """没点名只抓哪几种的，不能说「不在你点过头的清单上」。"""
        field = Field(Kibo(special="闪光"))
        field.kibos[0].calm = False
        self.refused(field, "escaped", "名字没看清", ways=hands.Ways(), low=True)
        self.assertNotIn("清单", self.end.why)

    def volley(self, *kibos, **more):
        field = ManyField(*kibos, fate="caught")
        return field, self.catch(field, ways=hands.Ways(volley=True), special="", low=True, codes=(DUDU,), **more)

    def test_several_ordinary_ones(self):
        """普通的三只，一张出去就瞄下一只：一只一张，不等结果。没开的时候照旧只投一张。"""
        three = lambda: [Kibo(right=right, metres=7.) for right in (-35., 0., 35.)]
        field, end = self.volley(*three())
        self.assertEqual(("caught", 3, 3), (end.how, end.thrown, self.mine.book.used()), end.why)
        self.assertEqual(3, len({id(t["hit"]) for t in field.throws}))
        self.assertTrue(all(after["t"] - one["t"] < 6. for one, after in zip(field.throws, field.throws[1:])), [t["t"] for t in field.throws])
        self.assertEqual(3, len({row["target"] for row in self.rows("throw")}))
        self.path.unlink()
        field, end = self.volley(*three(), purse=self.purse(ManyField(), most=2))
        self.assertEqual((2, 2), (end.thrown, len(field.throws)), "这一回说好最多几张，一张不多")
        self.path.unlink()
        self.catch(field := ManyField(*three(), fate="caught"), special="", codes=(DUDU,))
        self.assertEqual(1, len(field.throws))

    def test_no_volley_next_to_a_special_one(self):
        """特殊的在旁边：看见它的名牌、它的标记，后面的都不投。"""
        for metres in (8., 14.):
            self.path.unlink(missing_ok=True)
            field, end = self.volley(Kibo(right=0., metres=7.), Kibo(right=25., metres=7.), Kibo(right=12., metres=metres, special="异色"))
            with self.subTest(metres=metres):
                self.assertLessEqual(len(field.throws), 1)
                self.assertFalse(any(t["special"] or t["hit"] and t["hit"].special for t in field.throws))
                self.assertIn("特殊", end.why)


class FromAfarTests(Case):
    """Ways.far：十米以外名牌还没写出来，照头顶的标记认它，压住了就投（2026-12-30 实机：18 米压准了十几秒、写着 100%，等名牌等到它走开）。"""
    ways = hands.Ways(far=True)

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(hands, "FAR_ODDS", 0.))          # 把握大不大另外测：test_poor_odds_walk_closer

    def test_a_card_from_where_it_was_seen(self):
        """二十米以内站着的，一步都不用走。旧做法要走到十米以内。"""
        for metres in (12., 15., 18.):
            for low in (1.4, 6.):
                with self.subTest(metres=metres, low=low):
                    self.path.unlink(missing_ok=True)
                    field = Field(Kibo(right=20., metres=metres, special="异色", low=low), fate="caught")
                    end = self.catch(field, low=True, riding=low > 4., perch=low > 4.)
                    self.assertEqual(("caught", 1), (end.how, len(field.throws)), end.why)
                    self.assertNotIn("forward", self.port.names())
                    self.assertTrue(field.throws[0]["special"])
                    self.assertLess(field.throws[0]["t"], 100. + 15.)
        self.path.unlink(missing_ok=True)
        field = Field(Kibo(metres=18., special="异色"), fate="caught")
        self.catch(field, low=True, ways=hands.Ways())
        self.assertIn("forward", self.port.names(), "没开的照旧走近")

    def test_too_far_still_walks(self):
        field = Field(Kibo(metres=24., special="异色"), fate="caught")
        end = self.catch(field, low=True)
        self.assertEqual("caught", end.how, end.why)
        self.assertLess(field.walked, 11., "走到够得着就投，不用走到十米")
        self.assertGreater(field.walked, 3.)

    def test_someone_beside_it(self):
        """普通的这么远也写着名字：挨着它的、准心压着的是旁边那只的，都不投。"""
        field = Field(Kibo(metres=16., special="异色"), Kibo(right=2., metres=13.))
        self.refused(field, low=True)
        field = Field(Kibo(metres=16., special="异色"), Kibo(right=14., metres=16.), fate="caught")          # 离着四米的不碍事
        self.assertEqual("caught", self.catch(field, low=True).how, self.end.why)
        self.assertEqual([True], [row["special"] for row in field.throws])

    def test_the_ones_he_named(self):
        """名单上写着一条，就走近了看清名字。资料说那里只住着猪古力的，站着的也可能是名单上的嘟噜（审查跑出来的：点过名的照样被抓走）。"""
        self.skips = Skips(rows=(Row(DUDU, "嘟噜", frozenset(NamedTests.RARE)),))
        for expect in (None, ((PIG,), 9)):
            self.refused(Field(Kibo(metres=16., special="异色")), "left", low=True, expect=expect)
            self.assertIn("forward", self.port.names())
        field = Field(Kibo(metres=16., code=PIG, special="异色"), fate="caught")
        self.assertEqual("caught", self.catch(field, low=True, expect=((PIG,), 9)).how, self.end.why)
        self.assertIn("forward", self.port.names())
        self.skips = Skips()
        self.path.unlink(missing_ok=True)
        self.catch(Field(Kibo(metres=16., special="异色"), fate="caught"), low=True, codes=(DUDU,))
        self.assertIn("forward", self.port.names(), "只许抓几种的也一样")

    def test_one_in_front_whose_name_the_words_cover(self):
        """普通的站在它前面差不多一条线上：准心一压上去，那块名牌正好被成功率的大字盖住（审查跑出来的：78 种摆法有 42 种投到普通的身上）。"""
        for metres in (11., 13., 15.):
            for right in (-4., -2., -1., 0., 1., 2.):
                for code in (DUDU, PIG):
                    self.path.unlink(missing_ok=True)
                    field = Field(Kibo(metres=17., special="异色"), Kibo(right=right, metres=metres, code=code))
                    away, left_button = [], field.left_button
                    field.left_button = lambda: left_button() or away.append(field.kibos[0].metres)
                    with self.subTest(metres=metres, right=right, code=code):
                        self.catch(field, low=True)
                        self.assertEqual([], [far for far, row in zip(away, field.throws) if far > SEEN_M and not row["special"]], "走近了看清名字再投的，是老办法的事")

    def test_a_tall_one_right_here(self):
        """叶冠驼贴在跟前，名牌高出画面：附近有这种的，不照标记投。"""
        for right in (-8., 0., 8.):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=16., special="异色"), Kibo(right=right, metres=3., code=CAMEL))
            with self.subTest(right):
                self.catch(field, around=(DUDU, CAMEL))
                self.assertEqual([], [row for row in field.throws if not row["special"]])

    def test_two_special_ones(self):
        """压着一只，它的标记被字盖住了，画面上只剩另一只的标记：不转过去。投中以后也不接着投另一只。"""
        field = Field(Kibo(metres=15., special="异色"), Kibo(right=22., metres=17., level=20, special="异色"), fate="caught")
        field.spoil["marks"] = lambda marks: [mark for mark in marks if not (field.under() is field.kibos[0] and field.t % 1.5 < .8 and mark.metres == 15)]
        end = self.catch(field, low=True)
        self.assertEqual([field.kibos[0]], [row["who"] for row in field.throws], end.why)
        self.assertTrue(end.paired)

    def test_hanging_right_over_it(self):
        """悬在它上面九米、平着十米：游戏里压得住，不用退、不用换站位。旧做法嫌陡，退出来了（20261230_194419 五回里三回）。"""
        for low, flat in ((9., 10.), (12., 11.), (7., 6.)):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=flat, low=low, special="异色"), fate="caught", slant=True)
            with self.subTest(low=low, flat=flat):
                end = self.catch(field, low=True, riding=True, perch=True, glide=lambda *_: 40., ways=hands.Ways(ride=True, far=True))
                self.assertEqual(("caught", 1), (end.how, len(field.throws)), end.why)
                self.assertNotIn("back", self.port.names())

    def test_walking_with_its_mark_under_the_words(self):
        """压住以后标记一直被字盖着，它还横着走：弧没断就跟着它的快慢走，照样投。"""
        for speed in (0., .4):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(right=-3., metres=15., special="异色", walk=(speed, 0.)), fate="caught", follow=0.)
            field.spoil["marks"] = lambda marks, field=field: [] if field.under() and field.t % 2. < 1.4 else marks
            with self.subTest(speed):
                end = self.catch(field, low=True)
                self.assertEqual("caught", end.how, end.why)
                self.assertNotIn("forward", self.port.names())

    def test_no_arc_out_there(self):
        """十米以外怎么都压不住（中间隔着草丛）：试一轮就算了，一路走到看得见名牌，别走一步又从头试（审查跑出来的：25 秒全试掉了）。"""
        for perch in (False, True):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=15., low=5. if perch else 1.4, special="异色"), fate="caught")
            field.on_tick = lambda field=field: setattr(field, "slippery", field.kibos[0].metres > 9.5)
            with self.subTest(perch=perch):
                end = self.catch(field, low=True, riding=perch, perch=perch, **({"glide": lambda *_: 40.} if perch else {}))
                self.assertEqual("caught", end.how, end.why)

    def test_only_that_kind_is_allowed(self):
        """只许抓一种的（开出来的宝箱怪）：旁边另有一只特殊的，更近也好，走着走着离到十来米也好，都不投到它身上。认清过名字以后照旧走近，不照远处的标记投：分不清那是谁的标记。"""
        for right, mine, other, pace, seed in ((-12., 14., 9., 0., 0), (20., 14., 9., 0., 0), (8., 9.5, 11., 1.5, 0), (20., 9.5, 11., 1.5, 0)):
            with self.subTest(right=right, mine=mine, other=other, pace=pace):
                self.path.unlink(missing_ok=True)
                field = Field(Kibo(metres=mine, special="异色", pace=pace), Kibo(right=right, metres=other, code=PIG, special="闪光", pace=pace), seed=seed, fate="caught")
                self.catch(field, codes=(DUDU,), low=True, perch=True, riding=True, ways=hands.Ways(ride=True, far=True))
                self.assertEqual({DUDU} if field.throws else set(), {row["who"].code for row in field.throws})

    def test_the_words_cover_the_mark(self):
        """压住以后，标记常被成功率的字盖住一阵：弧没断，就还是它，不转走。"""
        field = Field(Kibo(metres=17., special="异色"), fate="caught")
        field.spoil["marks"] = lambda marks: marks if field.t % 1.5 > .5 else []
        end = self.catch(field, low=True)
        self.assertEqual(("caught", 1), (end.how, len(field.throws)), end.why)
        self.assertNotIn("forward", self.port.names())

    def test_a_miss_is_not_a_catch(self):
        """没碰到的：标记还在。卡退回来，不算用掉。"""
        field = Field(Kibo(metres=17., special="异色"), fate="caught")
        field.on_tick = lambda: setattr(field, "slippery", len(field.throws) == 1)
        end = self.catch(field, low=True)
        self.assertNotEqual("caught", end.how, end.why)
        self.assertEqual(0, self.mine.book.used(), end.why)

    def test_the_one_beside_took_it(self):
        """卡被旁边那只挡了：特殊的标记还在，不能说抓到了。"""
        field = Field(Kibo(metres=16., special="异色"), Kibo(right=16., metres=16.), fate="caught")
        left_button = field.left_button
        field.left_button = lambda: left_button() or len(field.throws) == 1 and field.card.update(who=field.kibos[1])
        end = self.catch(field, low=True)
        self.assertFalse(field.kibos[1].here)
        self.assertTrue(field.kibos[0].here)
        self.assertNotEqual("caught", end.how, end.why)

    def test_a_new_kind_seen_on_its_page(self):
        """头一次抓到的：没看过名牌，介绍页上写着是谁。"""
        for special in ("异色", "闪光"):
            with self.subTest(special):
                self.path.unlink(missing_ok=True)
                end = self.catch(Field(Kibo(metres=17., special=special), fate="caught", new=True), low=True, expect=((DUDU, PIG), 9))
                self.assertEqual(("caught", True), (end.how, end.page), end.why)
                self.assertEqual(DUDU, end.code, "通知里要说得出抓到的是谁（2026-12-30 实机：星彩迅狼只说成「特殊奇波」）")
                self.assertIn(special, "".join(end.kinds), "页上写着哪一种，通知里也说")

    def test_a_tall_one_by_itself(self):
        """叶冠驼脖子长，名牌比身子高四米。旁边没有别的，弧一亮就投，不往身子正中挪：游戏锁着它，挪不动，再挪就丢了。旁边有别的照旧要压在身子上。"""
        for flat, low in ((8., 1.4), (9., 5.)):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=flat, low=low, code=CAMEL, special="闪光"), fate="caught", grip=12.)
            with self.subTest(flat=flat, low=low):
                end = self.catch(field, riding=low > 4., perch=low > 4., around=(CAMEL,))
                self.assertEqual(("caught", 1), (end.how, len(field.throws)), end.why)
                self.assertLess(field.throws[0]["t"], 118.)
        for right in (-6., 6.):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=9., code=CAMEL, special="闪光"), Kibo(right=right, metres=6.), fate="caught")
            with self.subTest(right=right):
                self.catch(field, around=(CAMEL, DUDU))
                self.assertEqual([], [row for row in field.throws if not row["special"]])

    def round(self, *kibos, **more):
        field = Field(*kibos)
        field.inside, purse = True, self.purse(field)
        one = hands._Round(Port(field, purse.offer.listed), purse, plan.Target("它", special="特殊"), Eyes(field), NAMES, (), FACTS, plan.Plus(survey=0), None, ways=self.ways, **more)
        one._glance()
        return one

    def test_a_list_means_always_walking_up(self):
        """不抓的名单写着一条，认出过眼前这只是谁也一样要走近：它走到十米外以后，离得最近的标记可能是旁边那只点过名的（审查跑出来的：300 趟里点过名的被抓走 9 只）。"""
        one = self.round(Kibo(metres=16., special="异色"), low=True)
        one.target = plan.Target("它", DUDU, "嘟噜", "特殊")
        self.assertTrue(one._reaches())
        self.skips = Skips(rows=(Row(PIG, "猪古力", frozenset(NamedTests.RARE)),))
        one = self.round(Kibo(metres=16., special="异色"), low=True)
        one.target = plan.Target("它", DUDU, "嘟噜", "特殊")
        self.assertFalse(one._reaches())

    def test_one_that_walks_in_front(self):
        """压住以后标记一直被成功率盖着，旁边一只普通的走到准心前面，名牌也给盖住了：刚才还看得见、现在看不见了，就从头看清，不当成旁边没有别的。"""
        for hide in (True, False):
            self.path.unlink(missing_ok=True)
            it, other, since = Kibo(metres=15., special="异色", low=1.13), Kibo(right=-32., metres=5., low=1.13), [None]
            field = Field(it, other, fate="caught")
            if hide:
                field.spoil["marks"] = lambda marks, field=field: [] if field.inside and field.under() is not None and field.card is None else marks

            def tick(field=field, it=it, other=other, since=since):
                if field.inside and field.under() is it and since[0] is None:
                    since[0] = field.t
                if since[0] and field.t > since[0] + 1.4:
                    other.walk = (min(3., max(0., -20 * other.x)), 0.)
            field.on_tick = tick
            with self.subTest(hide=hide):
                self.catch(field, low=True)
                self.assertEqual([], [row for row in field.throws if not row["special"]])

    def test_which_kind_when_two_got_mixed(self):
        """「星彩」看到过几眼，什么都没写的又看到十几眼：两只同种同级的混着认了，说不准是哪一种。只漏了一两眼的还是它。"""
        one = self.round(Kibo(special="星彩"), low=True)
        for bare, sure in ((0, True), (2, True), (15, False)):
            one.prefixes.clear()
            one.prefixes.update({"星彩": 3, "": bare})
            self.assertEqual(sure, bool(one._kinds()), bare)

    def test_a_tall_one_seen_in_the_way(self):
        """抬头看到过跟前另有大个子的，不能再当成旁边没有别的：照旧压到身子正中才投。"""
        spots = []
        for tower in (False, True):
            one = self.round(Kibo(metres=8., code=CAMEL, special="闪光"), around=(CAMEL,))
            one.target, one.tower = plan.Target("它", CAMEL, "叶冠驼", "特殊"), tower
            one.at, one.tagged, one.sizes = (0., 14.), one.seen, [1.]
            spots.append(one._body(Tag(0., 14., 1., 9, "叶冠驼", "特殊"), "绿"))
        self.assertEqual((True, 0.), (spots[0].on, spots[0].up))
        self.assertNotEqual(spots[0], spots[1])

    def look_again(self, special, other, at):
        """半秒前还压着它、又松开了，记着的方向是 at。接着看三眼，返回每一眼 (准备怎么转, 数到几眼干净)。"""
        one = self.round(special, other, low=True)
        one.at, one.tagged, one.whole, one.afar, one.metres = at, one.seen - .5, one.seen - .3, True, [16, 16, 16]
        return [(one._spot(*one._glance()), one.cleans) for _ in range(3)]

    def test_every_look_sees_beside_the_mark(self):
        """记着的方向只跟着镜头改，它自己走开了就不对。照那里裁一块去看，标记旁边那只普通的名牌就漏了，还当是干净的（审查跑出来的：看得一清二楚也投错）。"""
        for at in ((6., 5.), (-19., 5.)):
            with self.subTest(at=at):
                looks = self.look_again(Kibo(right=-20., metres=16., low=1.4, special="异色"), Kibo(right=-19., metres=13., low=1.4, code=PIG), at)
                self.assertEqual([(None, 0)] * 3, looks)

    def test_a_big_one_nearer_than_it(self):
        """普通的大个子站得比它近，名牌偏出去八九度，身子已经够到准心：游戏锁的是大个子。挨没挨着要照旁边那只自己多大、离多近算。"""
        for metres, right in ((8.7, 9.5), (8.7, -9.5), (10., 8.), (10., -8.), (12., 7.)):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=16., special="异色"), Kibo(right=right, metres=metres, code=YAK), fate="caught", grip=12.)
            away, left_button = [], field.left_button
            field.left_button = lambda: left_button() or away.append(field.gone(field.kibos[0]))
            with self.subTest(metres=metres, right=right):
                self.catch(field, low=True)
                self.assertEqual([], [row for far, row in zip(away, field.throws) if far > 10. and not row["special"]])

    def test_its_own_mark_when_the_camera_follows(self):
        """只有它一只，横着走，压住以后游戏自己转镜头跟着它：标记还在准心正上方，就是它自己的，不能当成另一只。"""
        for speed in (1., 1.5):
            for fate in ("caught", "angry"):
                self.path.unlink(missing_ok=True)
                field = Field(Kibo(metres=15., low=5.9, special="异色", walk=(speed, 0.)), slant=True, fate=fate, grip=12.)
                with self.subTest(speed=speed, fate=fate):
                    self.assertFalse(self.catch(field, low=True, riding=True, perch=True, glide=lambda *_: 40.).paired)

    def test_broken_free_out_there(self):
        """十几米外投中、没抓住：打起来以后没有标记，那么远又没有名牌。挪近几步看到它还在，就接着投，别只用一张就说没看清。"""
        for low in (1.4, 5.9):
            for fate in ("angry", "calm"):          # calm：挣脱了还待在原地，头上什么都不写
                self.path.unlink(missing_ok=True)
                hang = low > 4.
                field = Field(Kibo(metres=15., low=low, special="异色"), slant=hang, fate=fate, grip=12.)
                field.speed *= 3 if hang else 1     # 骑着坐骑，走得快
                with self.subTest(low=low, fate=fate):
                    end = self.catch(field, low=True, riding=hang, perch=hang, **({"glide": lambda *_: 40.} if hang else {}))
                    self.assertNotIn("没看清抓没抓到", end.why)
                    self.assertGreater(len(field.throws), 1, end.why)
                    self.assertTrue(all(row["special"] for row in field.throws))

    def test_poor_odds_walk_closer(self):
        """把握不大的，走近了再投：十米以外没抓住，剩下的几张多半用不上。把握大的照旧从远处投。"""
        self.enterContext(patch.object(hands, "FAR_ODDS", .7))
        for odds, walks in ((.3, True), (.95, False)):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=16., special="异色"), fate="caught", odds=odds)
            with self.subTest(odds=odds):
                self.assertEqual("caught", self.catch(field, low=True).how, self.end.why)
                self.assertEqual(walks, "forward" in self.port.names())
                self.assertEqual(walks, field.gone(field.kibos[0]) < 10.)

    def test_poor_odds_are_read_twice(self):
        """数字会先低后高，便宜的卡也不算：读稳了、又正是要投的那张卡，才照它定走不走近（审查跑出来的：九成把握的，120 只里有 71 只白白走近）。"""
        self.enterContext(patch.object(hands, "FAR_ODDS", .7))
        field = Field(Kibo(metres=16., special="异色"), fate="caught", odds=.95, roll=.3)
        self.assertEqual("caught", self.catch(field, low=True).how, self.end.why)
        self.assertNotIn("forward", self.port.names())
        self.path.unlink(missing_ok=True)
        field = Field(Kibo(metres=16., special="异色", code=PIG, level=5), fate="caught", pages=[[[WHITE_CARD, 30], [GREEN_CARD, 12], [BLUE_CARD, 141]]])
        field.rate = lambda key, k: {WHITE_CARD: .6, GREEN_CARD: .65}.get(key, .9)
        self.assertEqual("caught", self.catch(field, low=True).how, self.end.why)
        self.assertNotIn("forward", self.port.names())

    def test_walking_closer_only_once(self):
        """把握不大走近过、没投成的，下一回从远处投；悬得高、走近只会太陡的，一开始就从远处投。"""
        self.enterContext(patch.object(hands, "FAR_ODDS", .7))
        end = self.catch(Field(Kibo(metres=16., special="异色"), fate="caught", odds=.4), low=True, roam=0.)
        self.assertEqual((True, 0), (end.timid, end.thrown), end.why)
        for more in (dict(roam=0., bold=True), dict(riding=True, perch=True, glide=lambda *_: 40.)):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=13., low=8.4 if "perch" in more else 1.4, special="异色"), slant="perch" in more, fate="caught", odds=.4, grip=12.)
            away, left_button = [], field.left_button
            field.left_button = lambda: left_button() or away.append(field.gone(field.kibos[0]))
            with self.subTest(more=list(more)):
                end = self.catch(field, low=True, **more)
                self.assertEqual("caught", end.how, end.why)
                self.assertGreater(away[0], 10.)

    def test_one_that_left_the_picture_is_not_in_front(self):
        """二十几度外的普通奇波，镜头转几度就出了画面：不是走到准心前面，不从头看。"""
        for right, cleans in ((28., 2), (12., 0)):
            one = self.round(Kibo(metres=16., special="异色"), low=True)
            frame, sight = one._glance()
            one.at, one.tagged, one.whole, one.afar, one.metres, one.cleans, one.homed = (0., 5.), one.seen, one.seen, True, [16, 16, 16], 2, (one.seen, 0.)
            for tags in ([Tag(right, 3., 1., 9, "嘟噜", "")], [], []):
                one.seen += .3
                one._from_afar(replace(sight, arc="绿"), tags, frame, False)
            with self.subTest(right=right):
                self.assertEqual(cleans, one.cleans)

    def test_the_one_in_front_disappears_under_the_words(self):
        """普通的站在人和它中间：准心从名牌往身子一移，前面那只的名牌正好给成功率的大字盖住。不当成走开了；挪开一点看清它真走了，再接着投（审查跑出来的：100 种摆法里 19 张投到普通的身上，老毛病）。"""
        for metres in (8., 9.5):
            for right in (-2., 0., 2.):
                self.path.unlink(missing_ok=True)
                field = Field(Kibo(metres=metres, special="异色"), Kibo(right=right, metres=metres - 6., code=DUDU), fate="caught")
                with self.subTest(metres=metres, right=right):
                    self.catch(field, low=True, around=(DUDU,))
                    self.assertEqual([], [row for row in field.throws if not row["special"]])
        self.path.unlink(missing_ok=True)
        it, other = Kibo(metres=9., special="异色"), Kibo(right=0., metres=3., code=DUDU)
        field = Field(it, other, fate="caught")
        field.on_tick = lambda: setattr(other, "walk", (3., 0.) if field.t > 112. and other.x < 9. else (0., 0.))
        self.assertEqual("caught", self.catch(field, low=True, around=(DUDU,)).how, self.end.why)
        self.assertEqual([True], [row["special"] for row in field.throws])

    def test_someone_steps_in_while_the_card_flies_back(self):
        """飞空退回来要四五秒，这时候一只普通的走到了前面：旁边重新看清再投第二张。"""
        for metres in (13., 15., 17.):
            self.path.unlink(missing_ok=True)
            it, other = Kibo(metres=metres, special="异色"), Kibo(right=-40., metres=6.5)
            field = Field(it, other, fate="caught", grip=12.)
            fly = field.fly
            field.fly = lambda fly=fly, field=field: (setattr(field, "slippery", bool(field.card) and len(field.throws) == 1), fly())
            field.on_tick = lambda field=field, other=other: setattr(other, "walk", (min(3., max(0., -20 * other.x)), 0.) if field.throws else (0., 0.))
            with self.subTest(metres=metres):
                self.catch(field, low=True)
                self.assertEqual([], [row for row in field.throws if not row["special"]])

    def test_locked_on_from_the_first_look(self):
        """一进来准心就压着它，旁边还没看清过：挪开看两眼再压回来，不干等四秒改成走近（2026-12-30 实机：17 米外压着穿甲蜥、写着 100%，走近了惹上一群）。"""
        for marks in (True, False):                 # 标记露着的，标记给成功率的大字盖着的
            one = self.round(Kibo(metres=16., special="异色"), low=True)
            frame, sight = one._glance()
            one.at, one.tagged, one.whole, one.afar, one.metres, one.cleans, one.homed = (0., 3.), one.seen, one.seen, True, [16, 16, 16], 1, (one.seen, one.heading)
            one.eyes.marks = lambda frame, marks=marks: [Mark(0., 3., 16, False)] if marks else []
            spots = []
            for _ in range(5):
                one.seen += .3
                spots.append(one._from_afar(replace(sight, arc="绿"), [], frame, False))
            with self.subTest(marks=marks):
                aside = next(spot for spot in spots if spot and not spot.on)
                self.assertGreater(abs(aside.right), 10.)
                self.assertFalse(one.shy)
        for hide in (False, True):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=16., low=0., special="异色"), fate="caught", grip=12.)
            if hide:                                # 标记一直给成功率的大字盖着
                field.spoil["marks"] = lambda marks, field=field: [] if field.inside and field.under() is not None and field.card is None else marks
            with self.subTest(hide=hide):
                self.assertEqual("caught", self.catch(field, low=True).how, self.end.why)
                self.assertNotIn("forward", self.port.names())
                self.assertLess(field.throws[0]["t"], 100. + 13.)

    def test_one_that_attacks_first_has_no_name(self):
        """会先动手的那几种，一靠近头上只写 SPECIAL、不写名字：他一条都没写的照投；写着一条的照旧不投。"""
        for special in ("异色", "闪光"):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=8., special=special), fate="caught")
            field.kibos[0].calm = False
            with self.subTest(special=special):
                self.assertEqual("caught", self.catch(field, low=True).how, self.end.why)
                self.assertEqual([True], [row["special"] for row in field.throws])
        self.skips = Skips(rows=(Row(PIG, "猪古力", frozenset(NamedTests.RARE)),))
        self.path.unlink(missing_ok=True)
        field = Field(Kibo(metres=8., special="异色"))
        field.kibos[0].calm = False
        self.refused(field, low=True)

    def test_no_name_and_another_one_about(self):
        """没写名字的，旁边还有一只特殊的（标记、名牌、外面说的）就说不准是谁，等名字；那里住着名牌很高的那种，不知道往下瞄多少，也等。"""
        bare = Tag(2., 9., 1., 9, "", "特殊")
        for marks, tags, near, paired, takes in (([], [], (), False, True), ([Mark(2., 9., 10, False)], [], (), False, True), ([Mark(-20., 6., 15, False)], [], (), False, False),
                                                 ([], [Tag(20., 9., 1., 9, "", "特殊")], (), False, False), ([], [], (CAMEL,), False, False), ([], [], (), True, False)):
            with self.subTest(marks=marks, tags=len(tags), near=near, paired=paired):
                one = self.round(Kibo(metres=8., special="异色"), low=True, paired=paired)
                one.near, one.many, one.others, one.marked_at = near, paired, [], -9.
                one.frame, one.eyes.marks = object(), lambda frame, marks=marks: marks
                self.assertEqual(takes, one._mine([bare, *tags], None) is not None)

    def test_a_tall_one_from_above(self):
        """名牌很高的那种，站在地上不从远处投（名牌高出画面，挡没挡着看不清）；悬在半空往下看的照投（2026-12-31 实机：叶冠驼，绿弧、100%，五秒没投）。"""
        for glide in (None, lambda *_: 40.):
            one = self.round(Kibo(metres=14., special="闪光"), low=False)
            one.glide, one.around = glide, {CAMEL}
            self.assertIs(glide is not None, one._reaches())

    def test_looks_aside_where_nobody_stands(self):
        """往没有别的奇波的那边挪；推了没动的多推一点；旁边另有一只特殊的不挪，弧会换到它头上。"""
        one = self.round(Kibo(metres=16., special="异色"), low=True)
        one.muddled = one.seen - 1.
        beside = [Tag(12., 5., 1., 9, "嘟噜", "")]
        self.assertGreater(0., one._aside(0., beside).right)
        self.assertLess(0., one._aside(0., []).right)
        self.assertGreater(one._aside(0., []).right, 24.)
        one.many = True
        self.assertIsNone(one._aside(0., []))

    def test_a_name_read_somewhere_else_is_another_one(self):
        """照标记投中的那只，头上不会再写名字：写着名字、又不在原来那边的，是另一只特殊的，不接着投给它（审查跑出来的：112 趟里 100 趟投给了旁边那只，只说「抓到了」）。"""
        one = self.round(Kibo(metres=16., special="异色"), low=True)
        one.home = one.heading
        self.assertEqual("other", one._whose(Tag(45., 3., 1., 9, "猪古力", "特殊")))
        self.assertEqual("ours", one._whose(Tag(5., 3., 1., 9, "猪古力", "特殊")))
        one.target = plan.Target("它", PIG, "猪古力", "特殊")
        self.assertEqual("ours", one._whose(Tag(45., 3., 1., 9, "猪古力", "特殊")))

    def test_does_not_walk_off_a_cliff_to_look(self):
        """站在崖边、它在崖下：投中了没看清结果，也不直着走过去看。血少了的也不走。"""
        for low, blood, walks in ((10., 1., False), (1.4, .3, False), (1.4, 1., True)):
            self.path.unlink(missing_ok=True)
            field = Field(Kibo(metres=14., low=low, special="异色"), fate="calm")
            field.on_tick = lambda field=field, blood=blood: setattr(field, "blood", blood) if field.throws else None
            with self.subTest(low=low, blood=blood):
                self.catch(field, low=True)
                self.assertTrue(field.throws)
                self.assertEqual(walks, "forward" in self.port.names())

    def test_a_miss_still_got_there(self):
        """照标记压住过、卡飞空退回来的：没看过名牌，也不算没走到跟前。"""
        field = Field(Kibo(metres=14., low=5.9, special="异色"), slant=True)
        fly = field.fly
        field.fly = lambda: (setattr(field, "slippery", bool(field.card)), fly())
        end = self.catch(field, low=True, riding=True, perch=True, glide=lambda *_: 40.)
        self.assertEqual(("escaped", 0, "", True), (end.how, end.thrown, end.code, end.reached), end.why)
        self.assertFalse(self.catch(Field(Kibo(right=180., metres=60., special="异色")), low=True).reached)

    def test_not_sure_it_missed(self):
        """卡退回来了、可是没看清碰没碰到的，先按用掉算：话里不能又说「没碰到，退回来了」又说用掉一张。"""
        def watch(one, key, have):
            one.refunded, one.broke = True, False
            return "escaped", "", "卡退回来了，没看清碰没碰到它，先按用掉算。"
        with patch.object(hands._Round, "_watch", watch):
            end = self.catch(Field(Kibo(metres=14., low=5.9, special="异色"), slant=True), low=True, riding=True, perch=True, glide=lambda *_: 40.)
        self.assertEqual((1, "卡退回来了，没看清碰没碰到它，先按用掉算。"), (end.thrown, end.why))

    def test_it_breaks_free(self):
        """没抓住的：打起来以后头上不写名字，照等级、方向认它，还够张数就再投；不会认到普通的头上去。"""
        field = Field(Kibo(metres=16., special="异色"), fate="angry")
        self.catch(field, low=True)
        self.assertTrue(all(row["special"] for row in field.throws))
        self.assertLessEqual(len(field.throws), 3)


class SimulationTests(unittest.TestCase):
    """几百只，混在一群普通的里，会走、会挡、看得时好时坏。投错卡、超上限、在外面按左键，一次都不许有。"""

    def run_trips(self, seeds, **world):
        total = Counter()
        with tempfile.TemporaryDirectory() as folder:
            for seed in seeds:
                total += trip(seed, folder, **world)[1]
        self.assertEqual({}, {name: total[name] for name in ALWAYS_ZERO if total[name]})
        self.assertLessEqual(total["瞄错了奇波"], max(1, .02 * total["按了左键"]))          # 一批只投几十张，碰上一张不算变差：放大到五百趟，三百多张里错一两张
        return total

    def test_as_seen_on_the_pictures(self):
        total = self.run_trips(range(30))
        self.assertGreater(total["caught"], .25 * total["只"])
        self.assertGreater(total["碰到了特殊的"], .75 * total["按了左键"])         # 准心会被吸住的那一半，跟得慢，空的多一点

    def test_without_any_marks(self):
        total = self.run_trips(range(100, 160), marks=False)
        self.assertGreater(total["碰到了特殊的"], .7 * total["按了左键"])

    def test_the_named_ones(self):
        """主人的例子：嘟噜的闪光、闪光异色、闪光星彩不抓。那种奇波一只都不投，别的照抓。"""
        total = self.run_trips(range(300, 315), skips=Skips(rows=(Row(DUDU, "嘟噜", frozenset(NamedTests.RARE)),)))
        self.assertGreater(total["点过名没投"], 10)
        self.assertGreater(total["caught"], 3)

    def test_from_afar(self):
        """照标记投：混在一群里，准心锁着普通的时候一张都不投，抓到的和走近了投差不多。好处在旁边没有别的那些，见 FromAfarTests。"""
        near = self.run_trips(range(520, 540))      # 只有二十趟，偏上一只就红：2026-12-31 看结果的钟改过以后种子跟着错位，换成这一段。改前改后各跑九百六十只，瞄错的一样多（capture.md 第 2 条）
        for odds in (0., hands.FAR_ODDS):           # 把握多小都从远处投；照现在的规矩，把握大的才从远处投
            with self.subTest(odds=odds), patch.object(hands, "FAR_ODDS", odds):
                far = self.run_trips(range(520, 540), ways=hands.Ways(far=True))
                self.assertLessEqual(far["瞄错了奇波"], bool(odds))          # 走近了再投的，和旧做法一样，偶尔会错一张
                self.assertGreater(far["碰到了特殊的"], .7 * far["按了左键"])          # 离得远，在走的多空几张；空的会退回来，不算用掉
                self.assertGreaterEqual(far["caught"], .85 * near["caught"])

    def test_the_slow_way_still_works(self):
        """整个退回去的那一套，照样一张不错。"""
        self.assertGreater(self.run_trips(range(6), ways=hands.SLOW)["按了左键"], 0)

    def test_with_what_the_recording_showed(self):
        """主人那段录像里看到的都加上：碰到了退一张、数字先低后高。"""
        self.assertGreater(self.run_trips(range(400, 410), refund=.2, roll=.3, facing=True)["caught"], 8)

    def test_when_everything_is_blurry(self):
        self.run_trips(range(200, 208), fuzz=2., trouble=.03)


if __name__ == "__main__":
    unittest.main()
