"""「每天刷新」这一页和首页那一小块：今天做到哪了说得对，点不了的写为什么；开始以前把该问的问完；半路停了从哪里按都接得上。
没开通以前，露出来的字里一个「宝箱」都没有。"""
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import shutil
import types
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QCheckBox, QLabel, QWidget

from tests import _floating_env as env
from tests.test_home_panels import Board, Home, clipped, inside, settle, space, words
from tests.test_hunt_panel import Prefs
from tests.test_shell import RISK, Shelled
from tests.test_ui_state import BOTH, Film, facts, last, over, running, tally, today, ui_state

load_tests = env.own_process(__name__)
ALL = "run", "chest", "egg"
DAY = BOTH, *ALL
SOME = dict(xysg=0, chests=(tally(0, 20, 8, 1), 29), eggs=((8, 0), (6, 0)), choice=BOTH)          # 新芽都做了，弗利斯一样没动
DONE = dict(xysg=0, fls=0, chests=(tally(0, 20, 8, 2), tally(0, 29, 18, reach=29)), eggs=((0, 16), (0, 18)), choice=BOTH)
CHESTING = running(flown="default", daily=DAY, chest=(13, 20), at="chest", did="run", seg=None, pct=None, left=None, next=None,
                   **today(xysg=0, fls=0, chests=(tally(8, 12, 5), 29), eggs=((8, 0), (6, 0)), choice=BOTH))


def states() -> dict:
    """这一页会遇到的每一种情形。"""
    from src.kibo.watch import Watching
    from src.ui.ui_state import Chore
    new = dict(ran_before=False, where=None, setup=frozenset(), risk=False)
    return {"没做": facts(**today(choice=BOTH)), "做了一些": facts(**today(**SOME)), "都做完了": facts(**today(**DONE)), "正在捡宝箱": CHESTING,
            "正在跑图": running(daily=DAY, at="run", **today(choice=BOTH)), "正在捡蛋": replace(CHESTING, chest=(), egg=(3, 14), at="egg", did="chest"),
            "停在第 8 段": over("stopped", daily=DAY, rest="跑弗利斯城邦（从第 8 段起）、捡宝箱（49 处没看）、捡蛋（14 处）", at="run", maps=("fls",), seg=8, total=11, carry=8, **today(**(SOME | dict(fls=8, chests=(20, 29))))),
            "两张都停着": facts(**today(xysg=3, fls=8, choice=BOTH)), "要帮忙": over("help:hungry", daily=DAY, rest="跑弗利斯城邦、捡宝箱（29 处没看）、捡蛋（14 处）", at="run", carry=None, seg=None, **today(**SOME)),
            "暂停": replace(CHESTING, phase="pause", keys_up=True), "正在停": replace(CHESTING, phase="stopping"), "数着秒": facts(phase="count", count=5, daily=DAY, **today(choice=BOTH)),
            "等他登录": replace(CHESTING, asks="游戏要登录。"), "在开游戏": facts(phase="boot", daily=DAY, **today(choice=BOTH)),
            "在跑第二张": running(daily=DAY, at="run", maps=("fls",), seg=3, total=11, next=None, **today(xysg=0, fls=3, choice=BOTH)),
            "再跑一遍": running(daily=(BOTH, "run"), again=(("xysg", 1), ("fls", 1)), at="run", **today(**DONE)), "没看到蛋": facts(**today(xysg=0, fls=0, chests=(0, 0), choice=BOTH)),
            "没看过风险": facts(risk=False, **today(choice=BOTH)), "用自己的桌面": facts(where="desk", **today(**SOME)), "开不了后台": facts(where="desk", can_back=False, **today(**SOME)),
            "没有地形": facts(bare=("xysg", "fls"), **today(**SOME)), "缺一张地形": facts(bare=("fls",), **today(**SOME)), "玩的外服": facts(server="日服", **today(**SOME)),
            "资料在展开": facts(unpacking=True, **today(**SOME)), "首页开始的": running(**today(**SOME)), "在打奇波": running(flown="hunt", **today(**SOME)),
            "在做作业": facts(chore=Chore(1, "看一遍家园", "翻到第 3 页"), **today(**SOME)), "别的程序占着": facts(owner="mcp:1", **today(**SOME)),
            "在盯着": facts(watch=Watching(True, datetime(2026, 12, 22, 14)), **today(**SOME)), "头一次": facts(**(new | today(choice="新芽山谷"))),
            "特殊的就抓": facts(mimic="catch", **today(**SOME)), "旁边有特殊奇波": facts(**today(**(SOME | dict(chests=(tally(0, 20, 8, 3, special=2), 29))))), "只有一张": facts(**today(fls=8, choice="弗利斯城邦")), "一张都没跑过": facts(spent=((BOTH, None, False),), **today(choice=BOTH))}


def spoken(widget) -> list:
    """看得见的字，加上读屏念的、鼠标停着冒出来的。"""
    seen = [one for one in (widget, *widget.findChildren(QWidget)) if one.isVisible()]
    return [*words(widget), *(text for one in seen for text in (one.accessibleName(), one.accessibleDescription(), one.toolTip(), getattr(one, "placeholderText", str)()) if text),
            *(one.text() for one in seen if isinstance(one, QAbstractButton) and one.text())]


class Ready:
    """当作捡宝箱已经在游戏里试过、开通了。"""
    ready = both = True

    def setUp(self):
        from src.kibo import catch_skips, chest_book
        self.enterContext(patch.object(chest_book, "READY", self.ready))
        self.enterContext(patch.object(chest_book, "CATCH_RARE", self.both))
        self.enterContext(patch.object(catch_skips, "READY", self.both))
        self.enterContext(patch("src.kibo.egg_sightings.next_day", return_value="1 月 3 日凌晨 4 点"))
        super().setUp()


class Block(Ready, Board):
    """这一块单独摆着。"""

    def setUp(self):
        super().setUp()
        from src.ui.panels import p_daily
        self.prefs = Prefs()
        self.enterContext(patch.object(p_daily.DailyPanel, "_prefs", lambda _panel: self.prefs))
        self.enterContext(patch.object(p_daily, "going", lambda _task: False))
        self.panel = self.put(p_daily.DailyPanel(), 500, 560)

    def show(self, f, **prefs):
        if prefs:
            self.prefs.data["daily"] = prefs
        return self.feed(self.panel, f)


class Says(Block):
    def test_no_chest_data_is_not_a_completed_round(self):
        for stock in ((), (("xysg", tally(0, reach=0, daily=0)),)):
            self.show(facts(stock=stock), want=["chest"])
            self.assertEqual(("今天暂无宝箱记录", "去捡宝箱", False, ""), self.card("chest"))
            self.assertNotIn("做完了", self.panel.ticks["chest"].note.text())
            self.assertIn("没有宝箱位置", self.panel.line.text())
            self.assertFalse(self.panel.go.isEnabled())
        # 去过了却没有开到，也算看完，不能都当成缺资料。
        self.show(facts(stock=(("xysg", tally(0, looked=20)),)), want=["chest"])
        self.assertEqual(("今天的宝箱捡完了，开了 0 个", "今天捡完了", False, ""), self.card("chest"))
        self.assertEqual("做完了", self.panel.ticks["chest"].note.text())

    def card(self, kind):
        one = self.panel.cards[kind]
        return one.say.text(), one.go.text(), one.go.isEnabled(), one.time.text()

    def test_each_kind_says_where_it_is_today(self):
        """每一样写今天怎样、大约几分钟，按钮写明会跑哪张图。"""
        for f, run, chest, egg in (
                (facts(**today(choice=BOTH)), ("今天还没跑", "两张都跑", True, "大约 1 小时 20 分钟"), ("今天还没去，有 49 处要看", "去捡宝箱", True, "大约 1 小时 18 分钟"),
                 ("还不知道哪里有蛋。先跑一趟图，路过时会认出来。", "去捡蛋", False, "")),
                (facts(**today(**SOME)), ("今天跑完了新芽山谷，还剩弗利斯城邦", "跑弗利斯城邦", True, "大约 35 分钟"),
                 ("今天开了 8 个，还有 29 处没看，有 1 处没看清", "接着捡宝箱", True, "大约 46 分钟"), ("知道 14 处有蛋：新芽山谷 8，弗利斯城邦 6", "去捡蛋", True, "大约 17 分钟")),
                (facts(**today(**DONE)), ("今天跑完了", "两张再跑一遍", True, "大约 1 小时 20 分钟"), ("今天的宝箱捡完了，开了 26 个，有 2 处没看清", "再去看看", True, ""),
                 ("知道有蛋的都捡了，这一批捡了 34 个", "去捡蛋", False, "")),
                (facts(**today(**(DONE | dict(chests=(tally(0, 20, 8), tally(0, 29, 18)))))), ("今天跑完了", "两张再跑一遍", True, "大约 1 小时 20 分钟"),
                 ("今天的宝箱捡完了，开了 26 个", "今天捡完了", False, ""), ("知道有蛋的都捡了，这一批捡了 34 个", "去捡蛋", False, "")),
                (facts(**today(xysg=0, fls=8, choice=BOTH)), ("今天跑完了新芽山谷，弗利斯城邦停在第 8 段", "接着跑弗利斯城邦", True, "从第 8 段起，大约 13 分钟"), ("今天还没去，有 49 处要看", "去捡宝箱", True, "大约 1 小时 18 分钟"),
                 ("还不知道哪里有蛋。先跑一趟图，路过时会认出来。", "去捡蛋", False, "")),
                (facts(**today(xysg=3, fls=8, choice=BOTH)), ("弗利斯城邦停在第 8 段，新芽山谷停在第 3 段", "两张接着跑", True, "大约 48 分钟"), ("今天还没去，有 49 处要看", "去捡宝箱", True, "大约 1 小时 18 分钟"),
                 ("还不知道哪里有蛋。先跑一趟图，路过时会认出来。", "去捡蛋", False, "")),
                (facts(**today(choice="新芽山谷")), ("今天还没跑", "跑新芽山谷", True, "大约 45 分钟"), ("今天还没去，有 20 处要看", "去捡宝箱", True, "大约 32 分钟"),
                 ("还不知道哪里有蛋。先跑一趟图，路过时会认出来。", "去捡蛋", False, "")),
                (facts(**today(xysg=0, choice="新芽山谷")), ("今天跑完了", "再跑一遍新芽山谷", True, "大约 45 分钟"), ("今天还没去，有 20 处要看", "去捡宝箱", True, "大约 32 分钟"),
                 ("跑图时没看到蛋。蛋巢 1 月 3 日凌晨 4 点换一批。", "去捡蛋", False, ""))):
            self.show(f)
            self.assertEqual((run, chest, egg), tuple(self.card(kind) for kind in ALL))
        self.show(facts(**today(choice=BOTH)))
        self.assertIn("每天飞得到的大约 17 个", self.panel.cards["chest"].what.text(), "两张图合起来说")
        self.assertEqual(["每天凌晨 4 点换", "每天凌晨 4 点换", "每 3 天凌晨 4 点换"], [self.panel.cards[kind].when.text() for kind in ALL])

    def test_a_special_kibo_beside_the_chest_is_told_apart(self):
        """旁边有特殊奇波没去开的，不混在「没看清」里。只剩它们的，「再去看看」照样点得了。"""
        for odd, special, words in ((3, 2, "，有 1 处没看清，有 2 处旁边有特殊奇波，没去开"), (2, 2, "，有 2 处旁边有特殊奇波，没去开"), (1, 0, "，有 1 处没看清")):
            self.show(facts(**today(**(DONE | dict(chests=(tally(0, 20, 8, odd, special=special), tally(0, 29, 18, reach=29)))))))
            self.assertEqual((f"今天的宝箱捡完了，开了 26 个{words}", "再去看看", True, ""), self.card("chest"))

    def test_eggs_are_never_daily(self):
        """蛋 3 天才换，写成每天，人会天天白跑。"""
        for name, f in states().items():
            self.show(f)
            self.assertFalse([text for text in spoken(self.panel.cards["egg"]) if "每天" in text], name)

    def test_the_big_button_follows_one_rule(self):
        """勾着的里头今天动过、还有剩的写接着做；一样没动过写一起做完；都做完了按不动。"""
        said = lambda: (self.panel.go.text(), self.panel.go.isEnabled(), self.panel.line.text(), self.panel.foot.text())
        self.show(facts(**today(choice=BOTH)))
        self.assertEqual(("一起做完", True, "先后：跑图、捡宝箱、捡蛋。跑图路上会认出哪里有蛋，所以排最前。", "大约 2 小时 38 分钟。哪里有蛋要跑完图才知道，捡蛋的时间没算进去。"), said())
        self.show(facts(**today(**SOME)))
        self.assertEqual(("接着做剩下的", True, "还剩：跑弗利斯城邦、捡宝箱（29 处没看）、捡蛋（14 处）。", "大约 1 小时 38 分钟。随时能停，没做完的下次从这里接着做。"), said())
        self.show(facts(**today(**DONE)))
        self.assertEqual((False, "勾着的都做完了。跑图和捡宝箱凌晨 4 点以后再来。蛋要等到 1 月 3 日凌晨 4 点。", ""), said()[1:])
        self.show(facts(**today(**DONE)), want=["egg"])
        self.assertEqual("勾着的都做完了。蛋要等到 1 月 3 日凌晨 4 点。", said()[2])
        self.show(facts(**today(**SOME)), want=["chest"], map="弗利斯城邦")
        self.assertEqual(("一起做完", "先后：捡宝箱。"), (said()[0], said()[2]))
        self.show(facts(**today(**SOME)), want=[])
        self.assertEqual((False, "先勾一样。"), said()[1:3])

    def test_done_is_said_only_when_it_was_really_done(self):
        """只勾捡蛋、还不知道哪里有蛋；跑过图没看到蛋；剩下的在缺地形的那张图上：都不许写「做完了」，写该做什么、为什么。"""
        def said(f, **prefs):
            self.show(f, **prefs)
            return self.panel.line.text(), self.panel.ticks["egg"].note.text(), self.panel.go.isEnabled()
        self.assertEqual(("还不知道哪里有蛋。先跑一趟图，路过时会认出来。", "", False), said(facts(**today(choice=BOTH)), want=["egg"]))
        self.assertEqual(("跑图时没看到蛋。蛋巢 1 月 3 日凌晨 4 点换一批。", "", False), said(facts(**today(xysg=0, fls=0, choice=BOTH)), want=["egg"]))
        self.assertEqual("跑图时没看到蛋。蛋巢 1 月 3 日凌晨 4 点换一批。", self.panel.cards["egg"].say.text(), "上下说的是同一件事")
        half = today(xysg=0, fls=0, chests=(tally(0, 20, 8), tally(0, 29, 18, reach=29)), eggs=((0, 8), (6, 0)), choice=BOTH)
        self.assertEqual(("这台电脑没有弗利斯城邦的地形资料，捡蛋先用不了。", "没有地形资料", False), said(facts(bare=("fls",), **half), want=["egg"]))
        self.assertEqual("跑图和捡宝箱凌晨 4 点以后再来。这台电脑没有弗利斯城邦的地形资料，捡蛋先用不了。", said(facts(bare=("fls",), **half), want=list(ALL))[0])
        self.assertEqual(["做完了", "做完了", "没有地形资料"], [self.panel.ticks[kind].note.text() for kind in ALL])

    def test_flying_again_does_not_promise_to_go_on_next_time(self):
        """「再跑一遍」的趟：账上早就跑完了，下次不会从这里接着做。"""
        self.show(running(daily=(BOTH, "run"), again=(("xysg", 1), ("fls", 1)), at="run", **today(xysg=0, fls=0, choice=BOTH)))
        self.assertEqual("正在跑新芽山谷，第 2/3 段", self.panel.cards["run"].say.text())
        self.assertEqual(("随时能停。", "正在做"), (self.panel.foot.text(), self.panel.ticks["run"].note.text()))
        self.show(facts(phase="count", count=5, daily=(BOTH, "run"), again=(("xysg", 1), ("fls", 1)), **today(xysg=0, fls=0, choice=BOTH)))
        self.assertEqual("等着", self.panel.ticks["run"].note.text())

    def test_no_button_is_called_the_same_as_on_the_home_page(self):
        """同一个名字在两页跑的是两张图，按错一次就是半个多小时。"""
        for name, f in states().items():
            self.show(f)
            self.assertNotIn("开始跑图", [one.accessibleName() for one in self.panel.findChildren(QAbstractButton)], name)

    def test_starts_with_the_map_chosen_on_the_home_page(self):
        self.show(facts(**today(choice="弗利斯城邦")))
        self.assertEqual("弗利斯城邦", self.panel.region.current_key())
        self.assertEqual({}, self.prefs.data, "只是照着摆，不是他选的")
        space(self.panel.region.item(BOTH))
        self.assertEqual(BOTH, self.prefs.data["daily"]["map"])
        self.show(facts(**today(choice="新芽山谷")))
        self.assertEqual(BOTH, self.panel.region.current_key(), "在这里改过以后各记各的")
        self.show(facts(**today(choice="新芽山谷")), map="坏了的", want="坏了")
        self.assertEqual(("新芽山谷", [True] * 3), (self.panel.region.current_key(), [self.panel.ticks[kind].box.isChecked() for kind in ALL]))

    def test_halted_map_is_said_even_when_the_home_page_is_on_another(self):
        for f in (over("stopped", maps=("fls",), daily=DAY, rest="跑弗利斯城邦", **today(xysg=0, fls=8, choice="新芽山谷")), facts(**today(xysg=0, fls=8, choice="新芽山谷"))):
            self.show(f, map=BOTH)
            self.assertEqual("今天跑完了新芽山谷，弗利斯城邦停在第 8 段", self.panel.cards["run"].say.text())

    def test_what_cannot_be_done_says_why(self):
        """灰掉的勾旁边写为什么；时间不算它，也不带进这一趟。"""
        for more, off, note, why, minutes in (
                (dict(bare=("xysg", "fls")), ("chest", "egg"), "没有地形资料", "这台电脑没有新芽山谷、弗利斯城邦的地形资料，捡蛋先用不了。", "大约 35 分钟"),
                (dict(server="日服"), ("chest", "egg"), "日服还不能", "日服现在只能跑图，别的还没做好。玩的不是日服、软件认错了的，才到「设置」里「是哪个服」改。", "大约 35 分钟")):
            from src.kibo import servers
            with self.subTest(more), patch.dict(servers.CAN["ja"], chest=servers.SHUT, egg=servers.SHUT, hunt=servers.SHUT):
                panel = self.show(facts(**today(**SOME), **more))
                self.assertEqual({kind: kind not in off for kind in ALL}, {kind: panel.ticks[kind].box.isEnabled() for kind in ALL})
                self.assertEqual([False] * len(off), [panel.ticks[kind].box.isChecked() for kind in off])
                self.assertEqual([note] * len(off), [panel.ticks[kind].note.text() for kind in off])
                self.assertEqual(why, panel.cards[off[-1]].what.text())
                self.assertIn(minutes, panel.foot.text())
                self.assertNotIn("宝箱", panel.line.text())
                if "egg" in off:
                    self.assertFalse(panel.cards["egg"].go.isEnabled())
        self.show(facts(bare=("fls",), **today(**SOME)))
        self.assertEqual((True, "这台电脑没有弗利斯城邦的地形资料，捡蛋先用不了。"), (self.panel.ticks["egg"].box.isEnabled(), self.panel.cards["egg"].what.text()))
        self.assertIn("捡蛋（8 处）", self.panel.line.text())

    def test_my_own_desktop_does_all_three(self):
        """主人 2026-12-25：每一样两种桌面都能用。用自己的桌面，三样都勾得上、点得了，底下写清别碰鼠标键盘、切走了等多久。"""
        for back in (True, False):
            panel = self.show(facts(where="desk", can_back=back, **today(**SOME)))
            self.assertEqual([True] * 3, [panel.ticks[kind].box.isEnabled() for kind in ALL])
            self.assertEqual(("接着捡宝箱", True), (panel.cards["chest"].go.text(), panel.cards["chest"].go.isEnabled()))
            for words in ("鼠标键盘", "3 分钟", "自己打开游戏"):
                self.assertIn(words, panel.foot.text())
            self.assertEqual([], clipped(panel))
        self.assertNotIn("鼠标键盘", self.show(facts(**today(**SOME))).foot.text(), "在后台跑的，照常用电脑")

    def test_not_picked_where_yet_goes_home_first(self):
        """还没选在哪里跑：这一页不拦哪一样，可点大按钮是先去选，什么都不会开始。"""
        f = facts(ran_before=False, where=None, setup=frozenset(), risk=False, **today(choice=BOTH))
        self.assertEqual("", ui_state.why_not(f, "chest"))
        with patch("src.ui.actions.FLIP_S", 0):
            panel = self.show(f)
            panel.go.clicked.emit()
        self.assertEqual([("go_home", None)], self.did())
        self.assertFalse([kind for kind in ALL if panel.cards[kind].go.isEnabled()])

    def test_busy_with_something_else(self):
        for name in ("首页开始的", "在打奇波", "在做作业", "别的程序占着"):
            panel = self.show(states()[name])
            self.assertEqual((False, "软件正忙着，停下来才能开始。"), (panel.go.isEnabled(), panel.line.text()), name)
            self.assertFalse([kind for kind in ALL if panel.cards[kind].go.isEnabled()], name)
        panel = self.show(states()["资料在展开"])
        self.assertEqual((False, "游戏资料正在准备，等十来秒再点。"), (panel.go.isEnabled(), panel.foot.text()))
        self.assertTrue(panel.cards["run"].go.isEnabled(), "跑图用不着等")
        self.show(states()["资料在展开"], want=["run"])
        self.assertTrue(self.panel.go.isEnabled())

    def test_while_it_goes_on(self):
        """正在做：每一样写做完了、正在做、等着，大按钮就是停止。"""
        panel = self.show(CHESTING)
        self.assertEqual(["做完了", "正在做", "等着"], [panel.ticks[kind].note.text() for kind in ALL])
        self.assertEqual(("停止", "F9", "stopNow", True), (panel.go.text(), panel.go.hint(), panel.go.objectName(), panel.go.isEnabled()))
        self.assertEqual("正在捡宝箱：第 13/20 处。新芽山谷，一处一处飞过去看，有宝箱就打开。", panel.line.text())
        self.assertFalse([kind for kind in ALL if panel.cards[kind].go.isEnabled() or panel.ticks[kind].box.isEnabled()])
        with patch("src.ui.actions.FLIP_S", 0):
            panel.go.clicked.emit()
        self.assertEqual("stop_all", self.did()[-1][0])
        self.show(replace(CHESTING, daily=(BOTH, "chest")))
        self.assertEqual([False, True, False], [panel.ticks[kind].box.isChecked() for kind in ALL], "照这一趟勾着的写，不是现在勾着的")
        for name in ("暂停", "等他登录", "数着秒", "在开游戏"):
            self.show(states()[name])
            self.assertIn(panel.go.press.do, ("stop_all", "cancel_count"), name)

    def test_a_word_that_just_changed_does_not_count(self):
        clock = [100.]
        with patch("src.ui.actions._now", lambda: clock[0]):
            self.show(facts(**today(**SOME)))
            self.show(CHESTING)
            self.panel.go.clicked.emit()
            self.assertEqual([], self.did())
            clock[0] += 1
            self.panel.go.clicked.emit()
            self.assertEqual("stop_all", self.did()[-1][0])

    def test_risk_not_ticked(self):
        panel = self.show(facts(risk=False, **today(choice=BOTH)))
        self.assertTrue(panel.danger.isVisible() and panel.agree.isVisible())
        self.assertEqual((False, "先看清上面的风险，打个勾。"), (panel.go.isEnabled(), panel.foot.text()))
        self.assertFalse([kind for kind in ALL if panel.cards[kind].go.isEnabled()])
        space(panel.agree)
        self.assertEqual([("set_risk", True)], self.did())
        self.show(facts(**today(choice=BOTH)))
        self.assertFalse(panel.danger.isVisible() or panel.agree.isVisible())

    def test_first_time_goes_through_the_steps_first(self):
        panel = self.show(states()["头一次"])
        self.assertEqual(("还差 3 步就能用", True), (panel.go.text(), panel.go.isEnabled()))
        with patch("src.ui.actions.FLIP_S", 0):
            panel.go.clicked.emit()
        self.assertEqual([("go_home", None)], self.did())
        self.assertFalse(panel.cards["run"].go.isEnabled())

    def test_where_they_are_can_always_be_looked_at(self):
        """「看在哪」只是看：忙着、没点过头、用自己的桌面、没看过风险，都点得了。选一张图开那张，两张一起开还没看完的头一张。"""
        for name, f in states().items():
            see = self.show(f).sees["chest"]
            self.assertTrue(see.isVisible() and see.isEnabled(), name)
        for chests, name, region in (((20, 29), BOTH, "xysg"), ((tally(0, 20, 8), 29), BOTH, "fls"), ((tally(0, 20, 8), tally(0, 29, 18)), BOTH, "xysg"),
                                     ((20, 29), "弗利斯城邦", "fls"), ((tally(0, 20, 8), 29), "新芽山谷", "xysg")):
            self.show(facts(**today(chests=chests, choice=name)))
            self.asked.clear()
            self.panel.sees["chest"].clicked.emit()
            self.assertEqual([("see_day_chests", region)], [(press.do, press.arg) for press in self.asked])

    def test_the_time_for_looking_at_mimics_is_counted(self):
        """每碰到一只宝箱怪，走远看一眼多花的那一阵也算进「大约几分钟」。挂机单子算的也是它。"""
        from src.ui import chain_kinds
        from src.ui.panels import p_daily
        plain = facts(**today(choice=BOTH, chests=(tally(20), tally(29))))
        slow = facts(**today(choice=BOTH, chests=(replace(tally(20), look=.2), replace(tally(29), look=.1))))
        self.assertEqual([78, 85], [p_daily.minutes_of(f, BOTH)["chest"] for f in (plain, slow)])
        item = types.SimpleNamespace(map=BOTH)
        self.assertEqual([78, 85], [chain_kinds._chest_minutes(item, f, False) for f in (plain, slow)])
        self.assertEqual([64, 70], [chain_kinds._chest_minutes(item, f, True) for f in (plain, slow)], "到点从头算，按去得了的一共几处")

    def test_mimics_fold_into_one_line(self):
        panel = self.show(facts(**today(**SOME)))
        self.assertEqual("碰到宝箱怪：不管它", panel.mimic_now.text())
        self.assertFalse(panel.mimics.isVisible())
        panel.edit.clicked.emit()
        settle()
        self.assertTrue(panel.mimics.isVisible())
        self.assertIs(panel.mimics.item("leave"), QApplication.focusWidget(), "摊开以后，键盘在选着的那一项上")
        self.assertEqual(["不管它", "特殊的就抓"], [panel.mimics.item(key).text() for key in ("leave", "catch")])
        self.assertEqual(["不管它：特殊的只标在地图上，叫你自己来抓。", "特殊的就抓：闪光、异色、星彩这些用星结卡抓，开始以前先给你看用卡的清单。", "普通的宝箱怪一律跑开，不打也不抓。"], panel.mimic_note.text().split("\n"))
        self.show(facts(mimic="catch", **today(**SOME)))
        self.assertIn("还没在游戏里试过。", panel.mimic_note.text())
        for mimic, listed, word in (("leave", None, "正在做：从下一个宝箱起算数。"), ("catch", None, "正在做的这一趟只记不抓，下一趟开始算。"), ("catch", False, "正在做的这一趟只记不抓，下一趟开始算。"),
                                    ("catch", True, "正在做：从下一个宝箱起算数。")):
            with self.subTest(mimic=mimic, listed=listed), patch("src.ui.panels.p_daily.find", return_value=types.SimpleNamespace(_catcher=None if listed is None else types.SimpleNamespace(mimics=listed))):
                self.show(replace(CHESTING, mimic=mimic))
                self.assertTrue(panel.mimic_note.text().endswith(word), "他点过头的清单上没写宝箱怪的，这一趟不抓")
        panel.fold.clicked.emit()
        settle()
        self.assertEqual(("碰到宝箱怪：特殊的就抓　还没在游戏里试过。", panel.edit), (panel.mimic_now.text(), QApplication.focusWidget()))


class NoChoice(Block):
    """「特殊的就抓」还没在游戏里试过、玩的是外服：不给选，照实说一律跑开。以前选过的也不算数。"""
    both = False

    def test_what_cannot_be_done_yet_is_not_offered(self):
        for f in (facts(**today(**SOME)), facts(mimic="catch", **today(**SOME)), replace(CHESTING, mimic="catch")):
            panel = self.show(f)
            self.assertEqual((False, False, True), (panel.edit.isVisible(), panel.mimic_all.isVisible(), panel.mimic_now.isVisible()))
            self.assertEqual("碰到宝箱怪就跑开，不打也不抓。走远了看一眼：是特殊的就标在地图上，提醒你。藏在山洞里头的看不了。", panel.mimic_now.text())

    def test_which_choice_counts(self):
        """两道门都开了、国服、点过头，又选的是「特殊的就抓」。以前存着的「打掉」「抓」当「不管它」。"""
        from src.kibo import catch_skips, chest_book
        from src.ui import actions
        for rare, ready, lang, agreed, picked, counts in ((True, True, None, True, "特殊的就抓", True), (True, True, "zh-CN", True, "特殊的就抓", True), (True, True, None, True, "打掉", False), (True, True, None, True, "抓", False),
                                                          (True, True, None, False, "特殊的就抓", False), (False, True, None, True, "特殊的就抓", False), (True, False, None, True, "特殊的就抓", False),
                                                          (True, True, "ja", True, "特殊的就抓", False), (True, True, "zh-TW", True, "特殊的就抓", False)):
            with self.subTest(rare=rare, ready=ready, lang=lang, agreed=agreed, picked=picked), patch.object(chest_book, "CATCH_RARE", rare), patch.object(catch_skips, "READY", ready), \
                    patch("src.kibo.game_launcher.playing", return_value=lang), patch("src.kibo.consent.given", return_value=agreed), \
                    patch.object(actions, "_task", return_value=types.SimpleNamespace(config={actions.ON_MIMIC: picked})):
                self.assertEqual(("catch" if counts else "leave", rare and ready and lang in (None, "zh-CN")), (actions.mimic(), actions.rare_on()))


class InTheAir(Film):
    """一趟真的走一遍（状态机快放），看这一页写什么。手填的账露不出来：每趟的索引要等整趟结束才记。"""
    PLAN = (50, 60, 40, 30, 30, 30, 30, 30)

    def setUp(self):
        from src.kibo import chest_book
        self.enterContext(patch.object(chest_book, "READY", True))
        super().setUp()
        self.next(choice=BOTH, stock=(("xysg", tally(20)), ("fls", tally(29, reach=29))))

    def said(self):
        from src.ui.panels import p_daily
        got = p_daily.bottom(self.facts, self.view, self.facts.daily[0], ALL)
        return p_daily.run_card(self.facts, self.facts.daily[0]).say, [got.ticks[kind][2] for kind in ALL]

    def test_all_three_from_start_to_end(self):
        self.start(daily=DAY)
        self.fly(1, 0, plan=self.PLAN)
        self.assertEqual(("正在跑新芽山谷，第 1/3 段", ["正在做", "等着", "等着"]), self.said())
        self.fly(3, 39, 600, plan=self.PLAN)
        self.assertEqual("正在跑新芽山谷，第 3/3 段", self.said()[0])
        self.fly(1, 0, 60, region="fls", offset=3, plan=self.PLAN)
        self.assertEqual("今天跑完了新芽山谷，正在跑弗利斯城邦，第 1/5 段", self.said()[0])
        self.fly(5, 29, 600, region="fls", offset=3, plan=self.PLAN)
        self.next(5, region="fls", progress="弗利斯城邦 第 1/29 处宝箱", nests=(("fls", 6, 0),))
        self.assertEqual(("今天跑完了", ["做完了", "正在做", "等着"]), self.said())
        self.next(5, progress="弗利斯城邦 第 1/6 个蛋", stock=(("xysg", tally(0, 20, 8)), ("fls", tally(0, 29, 18, reach=29))))
        self.assertEqual(("今天跑完了", ["做完了", "做完了", "正在做"]), self.said())

    def test_the_first_map_is_done_while_picking_on_it(self):
        """只做一张图的，跑完去捡蛋：跑图那一块马上写跑完了，状态条也说跑图做完了，两边不打架。"""
        self.start(daily=("新芽山谷", *ALL), choice="新芽山谷")
        self.fly(1, 0)
        self.fly(3, 39, 600)
        self.next(5, progress="新芽山谷 第 1/8 个蛋", nests=(("xysg", 8, 0),))
        self.assertEqual("跑图做完了，接着捡蛋。", self.view.recent)
        self.assertEqual("今天跑完了", self.said()[0])
        self.assertEqual("做完了", self.said()[1][0])


class Hidden(Block):
    """没开通以前。"""
    ready = False

    def test_not_a_word_about_chests(self):
        from src.ui.panels.p_daily import DailyHome
        home = self.put(DailyHome(), 420, 76)
        for name, f in states().items():
            f = replace(f, stock=(), chest=(), daily=tuple(one for one in f.daily if one != "chest"), rest="", at="run" if f.at == "chest" else f.at)
            for one in (self.show(f), self.feed(home, f)):
                self.assertFalse([text for text in spoken(one) if "宝箱" in text], name)
        self.assertFalse(self.panel.cards["chest"].isVisible() or self.panel.ticks["chest"].isVisible())
        self.show(facts(**today(xysg=0, chests=(0, 0), eggs=((8, 0), (6, 0)), choice=BOTH)))
        self.assertEqual("还剩：跑弗利斯城邦、捡蛋（14 处）。", self.panel.line.text())


class Fits(Block):
    """字一个都不切，大按钮一直在。1280×720 两栏时这一块约 500 宽；小窗最小 360×460，里面剩 360×420。"""

    def test_every_state_at_every_size(self):
        for size in ((492, 558), (492, 500), (640, 700), (408, 420), (360, 420)):
            self.panel.setGeometry(0, 0, *size)
            for name, f in states().items():
                with self.subTest(name, size=size):
                    panel = self.show(f)
                    self.assertEqual([], clipped(panel))
                    self.assertTrue(inside(panel, panel.go))
                    self.assertEqual(0, panel.area.horizontalScrollBar().maximum())
                    self.assertFalse([one.accessibleName() for one in panel.findChildren(QAbstractButton) if one.isVisible() and one.width() < one.minimumSizeHint().width()], "按钮上的字切了")

    def test_three_kinds_fit_at_1280(self):
        """没点「改」、没有提醒的时候，三块刚好放得下，不用滚。"""
        self.panel.setGeometry(0, 0, 492, 558)
        for name in ("没做", "做了一些", "正在捡宝箱"):
            self.assertLessEqual(self.show(states()[name]).area.verticalScrollBar().maximum(), 0, name)


class Asking(Ready, Shelled):
    """开始以前逐样看一遍。真的外壳、真的点头记录、真的按下去；只有任务是假的。"""
    tabs = [env.HOME, env.MAP]
    mode = "simple"

    def setUp(self):
        from src.kibo import capture_plan, consent, egg_sightings, tested
        from src.ui import actions
        from src.ui.panels import p_hunt
        shutil.rmtree("user_data/runs", ignore_errors=True)
        consent.PATH.unlink(missing_ok=True)
        consent.reload()
        self.addCleanup(consent.reload)
        self.addCleanup(lambda: consent.PATH.unlink(missing_ok=True))
        tested.notes().check("")                               # 游戏里的三样自己对过了
        self.nests, self.tallies, self.reads = {"xysg": 8, "fls": 6}, {"xysg": tally(20), "fls": tally(29, reach=29)}, []
        for one in (patch.object(actions, "_run", actions._Run()), patch.object(actions, "SOON_S", 0), patch.object(actions, "FLIP_S", 0), patch.object(p_hunt, "grounds", dict),
                    patch.object(egg_sightings, "todo", lambda region, when=None: self.reads.append(region) or [None] * self.nests.get(region, 0)),
                    patch("src.kibo.chest_book.tally", lambda region, when=None, leave=True, strict=False: self.tallies[region]), patch("src.kibo.game_version.server", return_value=None)):
            self.enterContext(one)
        self.addCleanup(actions._stop_timer)
        super().setUp()
        self.actions, self.consent = actions, consent
        self.task.config.update({RISK: True, "路线来源": "整图全覆盖", "整图地图": BOTH, "从第几段开始": 1, "发现后": "记录并继续", "碰到宝箱怪": "不管它"})
        self.task.default_config = {"整图地图": BOTH}
        self.shell._setup(where="back", game=True, risk=True)
        self.started = []
        self.starting = None
        self.enterContext(patch("ok.ui.qt.tasks.tasks_page.start_task", lambda task, parent: setattr(self, "starting", actions.daily()) or self.started.append((task.daily, dict(task.config), task.cards, task.chest_cards, task.chest_again, set(capture_plan._tickets)))))
        self.shell.go("daily")
        self.tick()
        self.panel = self.shell.widgets["daily"]

    def tick(self):
        self.shell.state.tick()
        self.shell.refresh()
        settle()

    def tap(self, button):
        self.assertTrue(button.isVisible() and button.isEnabled(), button.text())
        button.clicked.emit()
        self.tick()

    def agree_all(self):
        for who in (self.actions.CHESTING, self.actions.PICKING):
            self.assertTrue(self.consent.agree(*who))
        self.tick()

    @property
    def asked(self):
        """正问着的那一句，没在问是空的。"""
        return self.panel.question.text.text() if self.panel.question.isVisible() else ""

    def test_the_first_to_try_it_on_another_server_is_asked(self):
        """做好了、还没人试过的外服：两样都先说清楚，没点头什么都不开始；不肯的那一样去掉，别的照做。"""
        from src.kibo import game_version, servers
        self.agree_all()
        self.enterContext(patch.object(game_version, "server", return_value="ja"))
        self.enterContext(patch.dict(servers.CAN["ja"], chest=servers.TRY, egg=servers.TRY))
        self.tick()
        self.tap(self.panel.go)
        for word in ("一共 2 件，这是第 1 件", "日服捡每日宝箱还没有人试过", "只开 1 个箱子", "停止键"):
            self.assertIn(word, self.asked)
        self.assertIs(self.panel.question.no, QApplication.focusWidget())
        self.tap(self.panel.question.no)
        self.assertEqual(("", []), (self.asked, self.started))
        self.tap(self.panel.go)
        self.tap(self.panel.question.yes)
        self.assertIn("日服捡蛋还没有人试过", self.asked)
        self.assertEqual([], self.started)
        self.tap(self.panel.question.other)
        self.assertEqual([("run", "chest")], [day.want for day, *_ in self.started])
        self.assertEqual((True, False), (self.consent.given("new_server", "ja:chest"), self.consent.given("new_server", "ja:egg")))

    def test_after_the_first_one_it_asks_whether_it_was_right(self):
        """外服先试的那一个做完了：这一块自己把那句话摆出来，只摆一次；没答以前按开始先问它；没做对的那一样关掉，别的照做。"""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.kibo import game_version, server_trial, servers
        self.agree_all()
        self.enterContext(patch.object(game_version, "server", return_value="zh-TW"))
        self.enterContext(patch.object(server_trial, "STORE", Path(self.enterContext(TemporaryDirectory())) / "trial.json"))
        for job in ("chest", "egg"):
            self.consent.agree("new_server", f"zh-TW:{job}")
        server_trial._write("zh-TW:chest", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": None})
        self.tick()
        self.assertIn("繁中服先试的 1 个箱子做完了", self.asked)
        self.assertEqual(["先不说", "没做对", "做对了"], [button.text() for button in (self.panel.question.no, self.panel.question.other, self.panel.question.yes)])
        self.tap(self.panel.question.no)
        self.tick()
        self.assertEqual("", self.asked, "说过先不说的，不追着问")
        self.assertTrue(server_trial.pending(servers.TW, "chest"))
        self.tap(self.panel.go)
        self.assertIn("繁中服先试的 1 个箱子做完了", self.asked)
        self.assertEqual([], self.started)
        self.tap(self.panel.question.other)
        self.assertTrue(server_trial.wrong(servers.TW, "chest"))
        self.assertNotIn("chest", self.started[0][0].want)

    def abroad(self):
        """在繁中服，两样都点过头。返回的那个函数记一笔「这一样先试过一个了，还没说做对没有」。"""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.kibo import game_version, server_trial
        self.agree_all()
        self.enterContext(patch.object(game_version, "server", return_value="zh-TW"))
        self.enterContext(patch.object(server_trial, "STORE", Path(self.enterContext(TemporaryDirectory())) / "trial.json"))
        for job in ("chest", "egg"):
            self.consent.agree("new_server", f"zh-TW:{job}")
        return lambda job: server_trial._write(f"zh-TW:{job}", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": None})

    def listed(self, state):
        """挂机单子停在这一步。"""
        from src.ui import chain_run
        run = chain_run.runner()
        for one in (patch.object(run, "state", state), patch.object(run, "beat"), patch.object(run, "look", lambda f: chain_run.Now(state))):
            self.enterContext(one)

    def test_a_list_only_waiting_does_not_hold_the_question(self):
        """定了 4 点的单子还没到点、循环的歇着等下一遍、单子停下来等他：这会儿没在做什么，照问。正往下做着、正要关机的不问。"""
        from src.ui import chain_run
        self.abroad()("egg")
        self.assertEqual({*chain_run.ON} - {"armed", "rest", "stuck"}, {*chain_run.MOVING})
        for state in chain_run.MOVING:
            with self.subTest(state):
                self.listed(state)
                self.tick()
                self.assertEqual("", self.asked)
        for state in ("armed", "rest", "stuck"):
            with self.subTest(state):
                self.listed(state)
                self.panel.ask_again()
                self.tick()
                self.assertIn("先试的 1 个蛋做完了", self.asked)
                self.tap(self.panel.question.no)

    def test_the_button_that_leads_here_brings_the_question_back(self):
        """点过「先不说」的，自己翻回来不再问；单子上那个「去「每天刷新」」点过来的，再摆出来。没有要问的，点过来也没有。"""
        from src.kibo import server_trial, servers
        from src.ui.ui_state import Button
        self.abroad()("egg")
        self.tick()
        self.tap(self.panel.question.no)
        self.shell.go("home")
        self.tick()
        self.shell.go("daily")
        self.tick()
        self.assertEqual("", self.asked)
        self.shell.go("home")
        self.tick()
        self.shell.do(Button("", "say_right"))
        settle()
        self.assertIn("先试的 1 个蛋做完了", self.asked)
        self.tap(self.panel.question.yes)
        self.assertIsNone(server_trial.left(servers.TW, "egg"))
        self.shell.do(Button("", "say_right"))
        settle()
        self.assertEqual("", self.asked)

    def test_a_run_that_closes_the_question_does_not_answer_it(self):
        """正问着，别处开始了一趟，问话让开：做完了再摆一次。以前说过「先不说」的那一样不跟着再问。"""
        from src.ui.panels import p_daily
        tried = self.abroad()
        tried("chest")
        self.tick()
        self.tap(self.panel.question.no)
        tried("egg")
        self.tick()
        self.assertIn("先试的 1 个蛋做完了", self.asked)
        with patch.object(p_daily, "taken", return_value=True):
            self.tick()
            self.assertEqual("", self.asked)
        self.tick()
        self.assertIn("先试的 1 个蛋做完了", self.asked)
        self.tap(self.panel.question.no)
        self.tick()
        self.assertEqual("", self.asked)

    def test_both_trials_are_asked_when_everything_is_done(self):
        """一趟里两样都先试过：挂机单子还没做完的时候不问；全做完了一个接一个问，答完一个自己出下一个。先不说的不追着问，后来才试的只问那一样。"""
        from src.kibo import server_trial, servers
        from src.ui import chain_run
        tried, run = self.abroad(), chain_run.runner()
        with patch.object(run, "state", "gap"), patch.object(run, "beat"), patch.object(run, "look", lambda f: chain_run.Now("gap")):
            for job in ("egg", "chest"):
                tried(job)
                self.tick()
                self.assertEqual("", self.asked, "单子还没做完")
        self.tick()
        self.assertIn("先试的 1 个箱子做完了", self.asked)
        self.tap(self.panel.question.yes)
        self.assertIn("先试的 1 个蛋做完了", self.asked)
        self.tap(self.panel.question.other)
        self.assertEqual("", self.asked)
        self.assertEqual((None, True, []), (server_trial.left(servers.TW, "chest"), server_trial.wrong(servers.TW, "egg"), self.started))
        server_trial.STORE.unlink()
        self.tick()
        tried("chest")
        self.tick()
        self.tap(self.panel.question.no)
        self.tick()
        self.assertEqual("", self.asked)
        tried("egg")
        self.tick()
        self.assertIn("先试的 1 个蛋做完了", self.asked, "只问后来才试的，说过先不说的箱子不再提")
        self.tap(self.panel.question.no)
        self.tick()
        self.assertEqual("", self.asked)

    def test_the_answer_goes_to_the_server_it_was_asked_about(self):
        """「做对了没有」摊着的时候换了服：答的还是日服那一个，繁中服没试过的照旧先问。"""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.kibo import game_version, server_trial, servers
        self.agree_all()
        now = self.enterContext(patch.object(game_version, "server", return_value="ja"))
        self.enterContext(patch.object(server_trial, "STORE", Path(self.enterContext(TemporaryDirectory())) / "trial.json"))
        for lang in servers.MADE:
            self.consent.agree("new_server", f"{lang}:egg")
        server_trial._write("ja:egg", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": None})
        self.tick()
        self.assertIn("日服先试的 1 个蛋做完了", self.asked)
        now.return_value = "zh-TW"
        self.tap(self.panel.question.yes)
        self.assertEqual((None, 1), (server_trial.left("ja", "egg"), server_trial.left("zh-TW", "egg")))

    def test_what_it_says_on_another_server_agrees_with_itself(self):
        """什么都没点过头的人在外服：先试的、第一次用的一共四段，没有一段说会还手、全走一遍；还手那一条不能一起记成同意，这一趟也真的不还手。"""
        from src.kibo import game_version, servers
        self.task.config[self.actions.CLEAR] = True
        self.enterContext(patch.object(game_version, "server", return_value="ja"))
        self.enterContext(patch.dict(servers.CAN["ja"], chest=servers.TRY, egg=servers.TRY))
        self.tick()
        self.tap(self.panel.go)
        said = []
        while self.asked and len(said) < 9:
            said.append(self.asked)
            self.tap(self.panel.question.yes)
        self.assertEqual(4, len(said))
        for text in said:
            self.assertIn("不还手", text)
            self.assertNotRegex(text, "打掉|全走一遍|全捡一遍|鼠标左键|[0-9]+ 分钟")
        self.assertEqual((1, False), (len(self.started), self.started[0][1][self.actions.CLEAR]))
        self.assertFalse(self.consent.given(*self.actions.CLEARING))
        self.assertFalse(self.panel.clear_row.isVisible())

    def test_asks_both_before_anything_starts(self):
        self.tap(self.panel.go)
        self.assertTrue(self.asked.startswith("第一次用要你点头，一共 2 件，这是第 1 件。\n\n今天有 49 处要去看，全走一遍大约 78 分钟。"), self.asked)
        self.assertIn("现在选的是「不管它」", self.asked)
        self.assertIs(self.panel.question.no, QApplication.focusWidget(), "焦点先在「先不去」，按回车不会误点")
        self.assertEqual([], self.started)
        self.tap(self.panel.question.yes)
        self.assertTrue(self.asked.startswith("第一次用要你点头，一共 2 件，这是第 2 件。\n\n跑图路上会认出哪里有蛋") or "14 处蛋巢有蛋" in self.asked, self.asked)
        self.assertEqual([], self.started)
        self.tap(self.panel.question.yes)
        self.assertEqual([("xysg", "fls")], [day.runs for day, *_ in self.started])
        day, config = self.started[0][:2]
        self.assertEqual((ALL, {"xysg", "fls"}, {"xysg", "fls"}), (day.want, set(day.chest), set(day.egg)))
        self.assertEqual((True, True, "整图全覆盖", BOTH), (config["贴地 30 米（试验）"], config["地形提前爬升"], config["路线来源"], config["整图地图"]))
        self.assertTrue(self.consent.given(*self.actions.CHESTING) and self.consent.given(*self.actions.PICKING))

    def test_an_old_yes_starts_as_before_and_offers_to_fight_back(self):
        """以前点过头的：开始的时候一句都不问，照旧去捡。大按钮下面多一行「看说明」，说明在原地摊开，点了同意那一行就没了。"""
        self.assertFalse(self.panel.clear_row.isVisible(), "一样都没点过头的，第一次的说明里会写，不用另说")
        self.agree_all()
        self.assertTrue(self.panel.clear_row.isVisible())
        self.tap(self.panel.clear_see)
        self.assertIn("不同意也照样捡", self.asked)
        self.assertIs(self.panel.question.no, QApplication.focusWidget())
        self.tap(self.panel.question.no)
        self.assertEqual((False, True, []), (self.consent.given(*self.actions.CLEARING), self.panel.clear_row.isVisible(), self.started))
        self.tap(self.panel.clear_see)
        self.tap(self.panel.question.yes)
        self.assertEqual((True, False, []), (self.consent.given(*self.actions.CLEARING), self.panel.clear_row.isVisible(), self.started), "只是点头，不开始")

    def test_an_old_yes_is_never_asked_again_on_the_way_out(self):
        self.agree_all()
        self.tap(self.panel.cards["egg"].go)
        self.assertEqual((1, "", False), (len(self.started), self.asked, self.consent.given(*self.actions.CLEARING)))

    def test_the_first_yes_covers_fighting_back(self):
        self.tap(self.panel.cards["egg"].go)
        self.assertIn("先打掉它们再捡", self.asked)
        self.tap(self.panel.question.yes)
        self.assertTrue(self.consent.given(*self.actions.CLEARING))

    def test_saying_no_to_one_does_the_others(self):
        self.tap(self.panel.go)
        self.tap(self.panel.question.other)
        self.assertEqual(["run", "egg"], self.shell.prefs.data["daily"]["want"], "不肯的那样去掉勾")
        self.assertIn("第 2 件", self.asked)
        self.tap(self.panel.question.yes)
        day = self.started[0][0]
        self.assertEqual((("run", "egg"), ()), (day.want, day.chest))
        self.assertFalse(self.consent.given(*self.actions.CHESTING))

    def test_saying_no_to_both_starts_nothing_more(self):
        """两样都不肯：只剩跑图，照做；连跑图也没勾的，什么都不开始。"""
        self.shell.prefs.put(daily={"want": ["chest", "egg"]})
        self.tick()
        self.tap(self.panel.go)
        self.tap(self.panel.question.other)
        self.assertFalse(self.panel.question.other.isVisible(), "只剩这一样了，没有「别的照做」")
        self.tap(self.panel.question.no)
        self.assertEqual(([], ""), (self.started, self.asked))
        self.assertIs(self.panel.go, QApplication.focusWidget())

    def test_backing_out_starts_nothing(self):
        self.tap(self.panel.go)
        self.tap(self.panel.question.yes)
        self.tap(self.panel.question.no)
        self.assertEqual(([], ""), (self.started, self.asked))

    def test_could_not_be_written_down(self):
        self.tap(self.panel.go)
        with patch.object(self.consent, "agree", return_value=False):
            self.tap(self.panel.question.yes)
        self.assertEqual(([], ""), (self.started, self.asked))
        self.assertIn("没存下来，看看硬盘满没满，再点一次。", words(self.panel))

    def test_one_kind_asks_only_about_itself(self):
        self.tap(self.panel.cards["egg"].go)
        self.assertTrue(self.asked.startswith("新芽山谷和弗利斯城邦有 14 处蛋巢有蛋，全捡一遍大约 17 分钟。\n\n软件会操作游戏"), self.asked)
        self.assertFalse(self.panel.question.other.isVisible())
        self.tap(self.panel.question.yes)
        day, config = self.started[0][:2]
        self.assertEqual((("egg",), ()), (day.want, day.runs))
        self.assertEqual(("去捡蛋", BOTH, 0), (config["路线来源"], config["整图地图"], config["跑完后补飞(分钟)"]))

    def test_only_chests_borrows_its_own_route(self):
        self.agree_all()
        self.tap(self.panel.cards["chest"].go)
        day, config, *_ = self.started[0]
        self.assertEqual((("chest",), "去捡宝箱", BOTH, True, 0), (day.want, config["路线来源"], config["整图地图"], config["贴地 30 米（试验）"], config["跑完后补飞(分钟)"]))
        self.assertEqual((BOTH, "chest"), self.starting)
        self.assertEqual((), self.actions.daily(), "没跑起来就不算：以后从任务列表开始的那一趟，不能当成从这里开始的")

    def test_just_the_map_asks_nothing(self):
        self.tap(self.panel.cards["run"].go)
        self.assertEqual(1, len(self.started))
        self.assertNotIn("贴地 30 米（试验）", self.started[0][1], "只跑图，不动他飞多高")

    def test_finished_map_can_be_flown_again(self):
        from src.kibo.run_index import day_of
        from src.kibo.records import BEIJING
        now = datetime.now(BEIJING)
        self.shell.state.index.append(last(id="y", day=day_of(now), start=f"{now:%Y-%m-%d %H:%M:%S}", end=f"{now:%Y-%m-%d %H:%M:%S}", ended="done", regions=("xysg", "fls"), seg=5, total=5))
        self.tick()
        self.assertEqual("两张再跑一遍", self.panel.cards["run"].go.text())
        self.tap(self.panel.cards["run"].go)
        self.assertEqual((("xysg", "fls"), 1), (tuple(sorted(self.started[0][0].runs, reverse=True)), self.started[0][0].seg))

    def test_look_again_takes_the_unclear_ones(self):
        self.agree_all()
        self.tallies = {"xysg": tally(0, 20, 8, 2), "fls": tally(0, 29, 18, reach=29)}
        self.shell._chests = None, ()
        self.tick()
        self.tap(self.panel.cards["chest"].go)
        day, *_more, again, _tickets = self.started[0]
        self.assertEqual((("xysg",), True), (day.chest, again))

    def flown_today(self):
        from src.kibo.run_index import day_of
        from src.kibo.records import BEIJING
        now = datetime.now(BEIJING)
        self.shell.state.index.append(last(id="y", day=day_of(now), start=f"{now:%Y-%m-%d %H:%M:%S}", end=f"{now:%Y-%m-%d %H:%M:%S}", ended="done", regions=("xysg", "fls"), seg=5, total=5))
        self.tick()

    def test_flying_again_goes_on_from_the_halted_leg(self):
        """「再跑一遍」停在弗利斯第 4 段：接着时先弗利斯从第 4 段，再新芽从头。账上今天都跑完了，照账算会什么都不做、或者从头来。"""
        self.flown_today()
        rows = ("fls", 4), ("xysg", 1)
        self.enterContext(patch("ok.ui.qt.tasks.tasks_page.start_task", lambda task, parent: self.started.append((task.daily, dict(task.config), self.actions.again()))))
        self.shell.do(types.SimpleNamespace(do="look_again", arg=(BOTH, "run", *rows), text=""))
        self.shell.do(types.SimpleNamespace(do="reconnect", arg=("again", BOTH, "run", *rows), text=""))
        for day, config, again in self.started:
            self.assertEqual((("run",), ("fls", "xysg"), 4, rows), (day.want, day.runs, day.seg, again))
            self.assertEqual(("整图全覆盖", BOTH, 4), (config["路线来源"], config["整图地图"], config["从第几段开始"]))
        self.assertEqual(2, len(self.started))
        self.assertEqual((), self.actions.again(), "没跑起来就不算")
        self.tap(self.panel.cards["run"].go)
        self.assertEqual(1, self.started[-1][0].seg, "这一页点「再跑一遍」是从头")

    def test_flying_again_keeps_the_leg_while_he_reads_the_list(self):
        """要先看用卡清单的：看完了还是从停下的那一段接。"""
        self.catching()
        self.flown_today()
        self.task.config.update({"碰到宝箱怪": "不管它", "发现后": "记录并去抓", "贴地 30 米（试验）": True, "地形提前爬升": True})
        self.tick()
        self.shell.do(types.SimpleNamespace(do="look_again", arg=(BOTH, "run", ("fls", 4)), text=""))
        self.tick()
        self.assertEqual([], self.started)
        self.tap(self.panel.question.yes)
        self.assertEqual((("fls",), 4), (self.started[0][0].runs, self.started[0][0].seg))

    def test_says_why_when_there_is_nothing_to_start(self):
        """别处按的「去捡」、「接着做剩下的」，按下去才发现没有可做的：不许一律说「都做完了」。"""
        self.nests = {"xysg": 0, "fls": 0}
        self.shell._eggs = None, (), {}, ()
        self.tick()
        self.shell.do(types.SimpleNamespace(do="do_daily", arg=(BOTH, "egg"), text=""))
        self.assertIn("还不知道哪里有蛋。先跑一趟图，路过时会认出来。", self.says())
        self.assertNotIn("勾着的都做完了。", self.says())
        self.panel.begin(types.SimpleNamespace(do="do_daily", arg=(BOTH, "egg"), text=""))
        self.assertEqual("还不知道哪里有蛋。先跑一趟图，路过时会认出来。", self.panel.foot.text())

    def test_eggs_out_of_reach_are_not_left_to_do(self):
        """玩家 2026-12-26：剩下的 9 个都是软件去不了的，按钮还写着「接着做剩下的」，点一次进一次游戏，马上又结束。"""
        from src.kibo import egg_sightings
        self.nests, self.tallies = {"xysg": 0, "fls": 0}, {"xysg": tally(0, 20, 8), "fls": tally(0, 29, 18)}
        why = {"xysg": ["在首领的领地里"] * 3 + ["头顶有东西盖着，从旁边也飞不进去"], "fls": ["在首领的领地里"] * 2 + ["头顶有东西盖着，从旁边也飞不进去"] * 2 + ["在禁飞区里"]}
        shut = {region: [egg_sightings.Nest(i, "随机蛋巢", 0., 0., 0., egg_sightings.HAS, None, one) for i, one in enumerate(some)] for region, some in why.items()}
        self.shell._eggs = None, (), {}, ()
        with patch.object(egg_sightings, "there", lambda region, when=None: shut.get(region, [])):
            self.tick()
            f = self.shell.state.facts
            self.assertEqual((9, ()), (len(f.far), f.nests))
            self.assertIn("有 9 个软件去不了，要自己去捡：5 个在首领的领地里，3 个头顶有东西盖着，1 个在禁飞区里。「地图」上画着蛋。", " ".join(spoken(self.panel)))
            self.shell.do(types.SimpleNamespace(do="do_daily", arg=(BOTH, "egg"), text=""))
            self.assertEqual([], self.started)

    def test_what_is_said_when_only_his_eggs_are_left(self):
        from src.ui.panels import p_daily
        far = tuple(("fls", "在首领的领地里") for _ in range(2))
        done = dict(xysg=0, fls=0, chests=(tally(0, 20, 8), tally(0, 29, 18, reach=29)))
        for eggs, name, say, tick, all_said in (
                (((0, 0), (0, 0)), BOTH, "剩下 2 个蛋，软件去不了", "要自己去捡", "有 2 个软件去不了，要自己去捡：2 个在首领的领地里。「地图」上画着蛋。"),
                (((0, 8), (0, 6)), BOTH, "知道有蛋的都捡了，这一批捡了 14 个", "做完了", "勾着的都做完了。蛋要等到 1 月 3 日凌晨 4 点。有 2 个软件去不了，要自己去捡：2 个在首领的领地里。「地图」上画着蛋。"),
                (((0, 8), (0, 6)), "新芽山谷", "知道有蛋的都捡了，这一批捡了 8 个", "做完了", "勾着的都做完了。蛋要等到 1 月 3 日凌晨 4 点。")):
            f = facts(far=far, **today(**done, eggs=eggs, choice=name))
            card, low = p_daily.egg_card(f, name), p_daily.bottom(f, ui_state.view(f), name, ("egg",))
            self.assertEqual((say, False), (card.say, card.go.on))
            self.assertEqual((tick, all_said, False), (low.ticks["egg"][2], low.line, low.go.on))
        f = facts(far=far, bare=("fls",), **today(**done, choice=BOTH))
        self.assertNotIn("软件去不了", p_daily.egg_card(f, BOTH).what, "那张图没有地形，说的是缺地形")
        f = facts(far=far, **today(choice=BOTH))
        self.assertEqual("知道的 2 个蛋软件都去不了。再跑一趟图，看看别处还有没有。", p_daily.egg_card(f, BOTH).say, "图还没跑完，别处可能还有")

    def test_choosing_to_catch_is_asked_on_the_spot(self):
        panel = self.panel
        self.tap(panel.edit)
        space(panel.mimics.item("catch"))
        self.tick()
        self.assertIn("普通的，一跳出来软件就跑开，不打也不抓", self.asked)
        self.assertIn("幻彩卡不会用", self.asked)
        self.assertEqual("不管它", self.task.config["碰到宝箱怪"], "点头以前先不改")
        self.tap(panel.question.no)
        self.assertEqual(("不管它", "leave"), (self.task.config["碰到宝箱怪"], panel.mimics.current_key()))
        space(panel.mimics.item("catch"))
        self.tick()
        self.tap(panel.question.yes)
        self.assertEqual(("特殊的就抓", "catch"), (self.task.config["碰到宝箱怪"], panel.mimics.current_key()))
        space(panel.mimics.item("leave"))
        self.tick()
        self.assertEqual(("不管它", ""), (self.task.config["碰到宝箱怪"], self.asked))

    def catching(self):
        """选了「特殊的就抓」，点过头。"""
        from src.kibo import capture_plan
        self.enterContext(patch.object(self.actions.catch_skips, "READY", True))
        self.consent.agree(*self.actions.CATCHING)
        self.task.config["碰到宝箱怪"] = "特殊的就抓"
        self.agree_all()
        self.enterContext(patch.dict(capture_plan._tickets, clear=True))
        self.enterContext(patch.object(capture_plan, "_recognisable"))
        self.enterContext(patch.object(capture_plan, "Book", lambda *_a, **_k: types.SimpleNamespace(today=list)))
        return capture_plan

    def test_cards_are_shown_every_single_time(self):
        self.catching()
        for _ in range(2):
            self.tap(self.panel.cards["chest"].go)
            self.assertTrue(self.asked.startswith("打算抓：今天宝箱里开出来的特殊宝箱怪。\n用的卡："), self.asked)
            self.tap(self.panel.question.yes)
        self.assertEqual(2, len(self.started))
        self.assertEqual([("", True)] * 2, [(cards, chests in tickets) for _day, _config, cards, chests, _again, tickets in self.started], "路上抓特殊奇波的那一张没点过头")
        self.tap(self.panel.cards["chest"].go)
        self.tap(self.panel.question.other)
        self.assertEqual(("这次只记不抓", ""), (self.panel.question.other.text(), self.started[-1][3]))
        self.tap(self.panel.cards["chest"].go)
        self.tap(self.panel.question.no)
        self.assertEqual(3, len(self.started))

    def test_the_list_is_not_skipped_from_elsewhere(self):
        """首页「去捡」、「接着做剩下的」不经过这一页的按钮：一样先带到这里看清单，没看过的不开始。"""
        self.catching()
        self.shell.go("home")
        self.assertEqual("cards", self.actions.do_daily(BOTH, ("chest",)))
        self.shell.do(types.SimpleNamespace(do="do_daily", arg=(BOTH, "chest"), text=""))
        self.tick()
        self.assertEqual(([], "daily", True), (self.started, self.shell.bench.current, self.asked.startswith("打算抓：今天宝箱里开出来的特殊宝箱怪。")))

    def test_one_list_when_the_way_there_catches_too(self):
        """路上也去抓、又捡宝箱的：只看一张清单，上面两样都写着，捡宝箱的时候用同一张凭证、同样的张数。说了这次只记不抓，两样都不抓。"""
        cards = self.catching()
        self.task.config.update({"发现后": "记录并去抓", "贴地 30 米（试验）": True, "地形提前爬升": True})
        self.tick()
        self.assertEqual(("cards_run",), self.actions.day_ahead(BOTH, ALL)[1])
        self.tap(self.panel.go)
        self.assertTrue(self.asked.startswith("打算抓：这一趟路上碰到的特殊奇波，还有宝箱里开出来的特殊宝箱怪。"), self.asked)
        self.tap(self.panel.question.yes)
        _day, _config, run, chests, _again, tickets = self.started[-1]
        self.assertEqual((True, "", 1), (run in tickets, chests, len(tickets)))
        self.assertEqual((), cards._tickets[run][0].codes if run in cards._tickets else (), "哪种奇波都算在这一张里")
        self.tap(self.panel.go)
        self.tap(self.panel.question.other)
        self.assertEqual((2, "", ""), (len(self.started), *self.started[-1][2:4]))

    def test_the_timed_list_never_catches(self):
        """挂机单子：清单留不到半夜，选了「特殊的就抓」也只记不抓，不停下来问。"""
        from src.kibo import chain
        from src.ui import chain_kinds
        self.catching()
        self.assertEqual("", chain_kinds.KINDS[chain.CHEST].start(types.SimpleNamespace(map=BOTH), None, None, None))
        self.assertEqual([("", "")], [(cards, chests) for _day, _config, cards, chests, *_ in self.started])

    def test_the_list_changed_while_it_was_open(self):
        self.catching()
        self.tap(self.panel.cards["chest"].go)
        self.task.config["自动星结每天最多几张"] = 2
        self.tap(self.panel.question.yes)
        self.assertEqual([], self.started)
        self.assertIn("刚变过，重新看一眼", self.asked)
        self.assertIn("一共最多 2 张", self.asked)
        self.tap(self.panel.question.yes)
        self.assertEqual(1, len(self.started))

    def whose(self):
        """开着的是哪个游戏号，self.who 换了就是换号。"""
        from src.kibo import account
        from src.ui.texts import t
        self.who, self.t = "甲号", t
        self.enterContext(patch.object(account.Accounts, "tag", property(lambda _: self.who)))

    def test_another_account_while_it_was_open(self):
        """清单摊着的时候换了游戏号，两边的张数正好一样：点的头不能算到新号头上，说清楚是换了号，重新给他看。"""
        cards = self.catching()
        self.whose()
        self.tap(self.panel.cards["chest"].go)
        before = self.asked
        self.who = "乙号"
        self.tap(self.panel.question.yes)
        self.assertEqual([], self.started)
        self.assertEqual(f"{self.t('cards.account')}\n\n{before}", self.asked)
        with patch.object(cards, "agree", wraps=cards.agree) as agree:
            self.tap(self.panel.question.yes)
        self.assertEqual((1, "乙号"), (len(self.started), agree.call_args.args[0].account))

    def test_another_account_while_the_run_list_was_open(self):
        """「开始跑图」那一张也一样。已经换成凭证、还在数秒的，凭证自己记着号，到用的时候不认。"""
        cards = self.catching()
        self.whose()
        self.task.config.update({"碰到宝箱怪": "不管它", "发现后": "记录并去抓", "贴地 30 米（试验）": True, "地形提前爬升": True})
        self.tick()
        from src.ui.panels import p_auto
        self.enterContext(patch.object(p_auto, "no_ground", lambda: False))
        self.shell.go("home")
        self.shell.do(types.SimpleNamespace(do="start_run", arg=None, text=""))
        self.tick()
        start = self.shell._cards
        self.assertEqual("cards", start.opened)
        press = start._buttons()[0]
        self.assertEqual("cards_yes", press.do)
        self.who = "乙号"
        self.shell.do(press)
        self.tick()
        self.assertEqual(([], "cards", self.t("cards.account")), (self.started, start.opened, start.cards_why.text()))
        with patch.object(cards, "agree", wraps=cards.agree) as agree:
            self.shell.do(start._buttons()[0])
        offer = agree.call_args.args[0]
        self.assertEqual((1, "乙号"), (len(self.started), offer.account))
        ticket = cards.agree(offer)
        self.assertIs(offer, cards.peek(ticket))
        self.who = "甲号"
        with self.assertRaisesRegex(cards.Refused, "另一个游戏号"):
            cards.peek(ticket)

    def test_the_list_knows_whether_it_said_mimics(self):
        """清单上写没写开出来的特殊宝箱怪，跟着清单走，换成凭证也在：跑到一半才改的，任务照它认，不靠猜。改了那一项，先前看的那张就不算同一张了。"""
        from src.kibo import capture_plan
        from src.ui.panels.p_daily import cards_for
        self.catching()
        both, only = cards_for("run")[0], cards_for("chest")[0]
        self.assertEqual((True, True), (both.mimics, only.mimics))
        self.assertIn("特殊宝箱怪", both.text())
        self.task.config["碰到宝箱怪"] = "不管它"
        road = cards_for("run")[0]
        self.assertFalse(road.mimics)
        self.assertNotIn("宝箱怪", road.text())
        self.assertNotEqual(road, both)
        self.assertEqual([True, False], [capture_plan.peek(capture_plan.agree(one)).mimics for one in (both, road)])

    def test_cards_for_special_ones_on_the_way(self):
        """「发现以后」选了去抓的：从这一页开始跑图，也要先看路上用卡的清单。"""
        self.catching()
        self.task.config.update({"碰到宝箱怪": "不管它", "发现后": "记录并去抓", "贴地 30 米（试验）": True, "地形提前爬升": True})
        self.tick()
        self.tap(self.panel.cards["run"].go)
        self.assertIn("这一趟路上碰到的特殊奇波", self.asked)
        self.tap(self.panel.question.yes)
        self.assertEqual((True, ""), (self.started[0][2] in self.started[0][5], self.started[0][3]))

    def test_catching_on_the_way_is_not_mentioned_before_it_is_opened(self):
        """路上去抓还没打开的时候，设置里就算存着「去抓」，从这一页开始跑图也不提用卡。"""
        self.catching()
        self.task.config.update({"碰到宝箱怪": "不管它", "发现后": "记录并去抓", "贴地 30 米（试验）": True, "地形提前爬升": True})
        self.tick()
        with patch.object(self.actions.catch_skips, "READY", False):
            self.tap(self.panel.cards["run"].go)
        self.assertEqual((1, "", ""), (len(self.started), self.started[0][2], self.asked))

    def test_what_starts_is_counted_at_that_moment(self):
        """问着的时候账变了：按下去照当时的重算。都做完了就说一声，不开始。"""
        self.agree_all()
        self.nests, self.tallies = {"xysg": 0, "fls": 0}, {"xysg": tally(0, 20, 8), "fls": tally(0, 29, 18)}
        self.shell.do(types.SimpleNamespace(do="do_daily", arg=(BOTH, "chest", "egg"), text=""))
        self.assertEqual([], self.started)
        self.assertIn("勾着的都做完了。", self.says())

    def test_from_anywhere_else_it_brings_him_here_to_ask(self):
        """首页、状态条、小窗上按的，没点过头：翻到这一页问出来，什么都没开始。"""
        self.shell.go("home")
        self.shell.do(types.SimpleNamespace(do="do_daily", arg=DAY, text=""))
        self.tick()
        self.assertEqual("daily", self.shell.bench.current)
        self.assertIn("一共 2 件，这是第 1 件", self.asked)
        self.assertEqual([], self.started)

    def test_taking_the_yes_back_stops_it_at_once(self):
        """正在捡宝箱的时候在设置里收回：当场停。在跑图的不停：它每开一个箱子以前自己会再看。收回「抓宝箱怪」的，这一趟本来就不去抓的也不停。"""
        from src.ui.panels import p_set
        self.agree_all()
        self.consent.agree(*self.actions.CATCHING)
        self.shell.go("setting")
        block = self.shell.widgets["setting/consent"]
        for f, who, stops in ((CHESTING, self.actions.CATCHING, False), (running(**today()), self.actions.CHESTING, False), (CHESTING, self.actions.CHESTING, True)):
            self.consent.agree(*who)
            self.now(**{name: getattr(f, name) for name in ("phase", "chest", "at", "daily", "maps")})
            item = next(one for one in self.consent.standing() if (one.id, one.who) == who)
            with patch.object(self.actions, "press_stop") as stop, patch.object(p_set, "tell"):
                block._end(item, "")
            self.assertEqual((stops, False), (stop.called, self.consent.given(*who)))

    def test_taking_back_the_yes_for_mimics(self):
        """收回「抓宝箱怪」，说的和做的一样。捡宝箱这一趟会去抓的：停下。正瞄着、卡还在飞的，不从外面硬停：流程自己收手，看完那一张再停。跑图路上正抓着一只的：这只不抓了，图接着跑。"""
        from src.tasks import route_catch
        from src.ui.panels import p_set
        self.catching()
        self.shell.go("setting")
        block, chest = self.shell.widgets["setting/consent"], {name: getattr(CHESTING, name) for name in ("phase", "chest", "at", "daily", "maps")}
        road = {name: getattr(running(**today()), name) for name in ("phase", "chest", "at", "daily", "maps")}
        stopped, plain, only = "收回了，正在跑的先停下。", "收回了「让软件自己去抓宝箱怪」。", "收回了，这只宝箱怪不抓了，接着跑图。"
        for name, facts, mimics, choice, doing, hand, stops, says in (
                ("正去下一处", chest, True, "特殊的就抓", "", None, True, stopped), ("正飞过去", chest, True, "特殊的就抓", "正在飞过去", "它", True, stopped),
                ("正瞄着", chest, True, "特殊的就抓", route_catch.AIMING, "它", False, stopped), ("清单没写宝箱怪", chest, False, "特殊的就抓", "", None, False, plain),
                ("这一趟只记不抓", chest, None, "特殊的就抓", "", None, False, plain), ("改成了不管它", chest, True, "不管它", "", None, False, plain),
                ("在跑图", road, True, "特殊的就抓", "", None, False, plain), ("在跑图，正抓着宝箱怪", road, True, "特殊的就抓", route_catch.AIMING, "它", False, only),
                ("没在跑", {"phase": "idle"}, True, "特殊的就抓", "", None, False, plain)):
            with self.subTest(name):
                self.consent.agree(*self.actions.CATCHING)
                self.now(**facts)
                self.task.config["碰到宝箱怪"], self.task.catching = choice, doing
                self.task._catcher = None if mimics is None else types.SimpleNamespace(mimics=mimics, hand=hand and {"mimic": 102106})
                item = next(one for one in self.consent.standing() if (one.id, one.who) == self.actions.CATCHING)
                with patch.object(self.actions, "press_stop") as stop, patch.object(p_set, "tell") as tell:
                    block._end(item, "让软件自己去抓宝箱怪")
                self.assertEqual((stops, says, False), (stop.called, tell.call_args.args[1], self.consent.given(*self.actions.CATCHING)))

    def test_counting_down_can_be_called_off_here(self):
        """用自己的桌面先数 5 秒：这一页的大按钮写「先不开始」，不能写「软件正忙着」。"""
        self.agree_all()
        self.env.devices.capture = "WGC"
        self.window.run_bar.hotkey = lambda: "F9"
        self.tick()
        self.tap(self.panel.go)
        self.assertEqual(("先不开始", True, []), (self.panel.go.text(), self.panel.go.isEnabled(), self.started))
        self.panel.go.clicked.emit()
        self.tick()
        self.assertEqual((0, ()), (self.actions.counting(), self.actions.daily()))

    def test_my_own_desktop_takes_the_chests_along(self):
        """用自己的桌面，宝箱照样带着；以前点过头的，先打掉再捡那一行也照样露出来。"""
        self.agree_all()
        self.env.devices.capture = "WGC"
        self.window.run_bar.hotkey = lambda: "F9"
        self.tick()
        self.assertTrue(self.panel.clear_row.isVisible())
        with patch.object(self.actions, "when_ready", lambda launch: launch() or ""):
            self.tap(self.panel.go)
        self.assertEqual((ALL, {"xysg", "fls"}), (self.started[0][0].want, set(self.started[0][0].chest)))

    def test_barred_kinds_are_left_out_of_the_day(self):
        from src.ui.panels import p_hunt
        self.agree_all()
        with patch.object(p_hunt, "grounds", lambda: dict.fromkeys(("xysg", "fls"), "none")):
            day, needs = self.actions.day_ahead(BOTH, ALL)
        self.assertEqual((("run",), (), (), ()), (day.want, day.chest, day.egg, needs))

    def test_never_reads_the_ground_while_it_is_unpacked(self):
        """资料正在展开的时候翻到这一页：一次都不去问哪里有蛋，问了窗口要停十来秒。"""
        self.reads.clear()
        self.shell._eggs = None, (), {}, ()
        with patch("src.kibo.data_pack.busy", return_value=True):
            self.shell.go("home")
            self.shell.go("daily")
            self.tick()
            self.shell.do(types.SimpleNamespace(do="do_daily", arg=DAY, text=""))
        self.assertEqual([], self.reads)
        self.assertIn("游戏资料正在准备，等十来秒再点。", self.says())
        self.assertEqual([], self.started)


class Where(Asking):
    """「看在哪」真的带去大地图。没点过头、正在跑，一样去，什么都不开始。"""
    for _name in [name for name in dir(Asking) if name.startswith("test_")]:
        locals()[_name] = None
    del _name

    def test_there_and_back(self):
        self.tallies["xysg"], self.shell._chests = tally(0, 20, 8), (None, ())
        page = self.shell.widgets["map"]
        for narrow, running_now in ((False, False), (True, False), (True, True)):
            with self.subTest(narrow=narrow, running=running_now):
                self.window.resize(*((900, 720) if narrow else (1500, 900)))
                self.task.config[RISK] = running_now
                if running_now:
                    self.now(phase="run", daily=DAY, maps=("xysg",), at="run", **today(chests=(tally(0, 20, 8), 29)))
                else:
                    self.tick()
                self.panel.sees["chest"].clicked.emit()
                settle()
                self.assertTrue(page.isVisible() and page.day_chests.on)
                self.assertEqual(narrow, page.day_bar.isVisible(), "摆在旁边的只有一张地图，那一条说的在左边")
                self.assertEqual("fls", page.canvas.region)
                self.assertTrue(narrow or self.panel.isVisible(), "够宽的时候地图就在旁边，不翻页")
                self.assertEqual(narrow, page.day_bar.home.isVisible(), "就在旁边的，不用再摆一个回去的按钮")
                self.assertEqual(([], ""), (self.started, self.asked))
                self.assertEqual((not narrow, not narrow), (page.beside, self.panel.offs["chest"].isVisible()))
                page.day_bar.home.clicked.emit()
                settle()
                self.assertEqual("daily", self.shell.bench.current)
                self.assertTrue(self.panel.isVisible())
        self.window.resize(1500, 900)
        settle()
        for place, button in (("map", True), ("daily", False), ("map", True)):
            self.shell.go(place)
            settle()
            self.assertEqual(button, page.day_bar.home.isVisible(), place)


class Side(Asking):
    """旁边那张地图上的宝箱和蛋，在左边这一页就能换图、收起来；地图上别的都收着，回到「地图」页一样不少。"""
    for _name in [name for name in dir(Asking) if name.startswith("test_")]:
        locals()[_name] = None
    del _name

    def setUp(self):
        from src.kibo import egg_sightings
        nests = {region: [egg_sightings.Nest(1, "随机蛋巢", 3000., 3000., 0., egg_sightings.HAS, None, ""), egg_sightings.Nest(2, "随机蛋巢", 5000., 5000., 0., egg_sightings.HAS, None, "")] for region in ("xysg", "fls")}
        self.enterContext(patch.object(egg_sightings, "seen", lambda region, when=None: nests.get(region, [])))
        super().setUp()
        self.window.resize(1500, 900)
        self.service.state.return_value = env.NS(fix=True, region="xysg", x=4000., y=4000., heading=0., notice=None)
        self.map = self.shell.widgets["map"]
        self.map._fill_regions()
        self.map._on_event("frame", None)
        self.tick()

    def links(self, kind):
        return [link.text() for link in (self.panel.sees[kind], self.panel.offs[kind]) if link.isVisible()]

    def test_look_swap_and_put_away_from_the_left(self):
        canvas = self.map.canvas
        for kind, drawn in (("chest", lambda: self.map.day_chests.on), ("egg", lambda: canvas.eggs.on)):
            with self.subTest(kind):
                self.assertEqual(["看在哪"], self.links(kind))
                zoom = canvas.zoom
                self.tap(self.panel.sees[kind])
                self.assertEqual((True, "xysg", False, ["看另一张", "不画了"]), (drawn(), canvas.region, canvas.follow, self.links(kind)))
                self.tap(self.panel.sees[kind])
                self.assertEqual((True, "fls", ["看另一张", "不画了"]), (drawn(), canvas.region, self.links(kind)))
                self.tap(self.panel.sees[kind])
                self.assertEqual("xysg", canvas.region)
                self.tap(self.panel.sees[kind])
                self.tap(self.panel.offs[kind])
                self.assertEqual((False, "xysg", True, (4000., 4000.), zoom, None, ["看在哪"]),
                                 (drawn(), canvas.region, canvas.follow, canvas.center, canvas.zoom, self.map.region_box.currentData(), self.links(kind)), "收起来就回到他自己那里")
        self.assertEqual([], self.started)
        self.service.set_region.assert_not_called()

    def test_putting_one_away_leaves_the_other_where_it_is(self):
        self.tap(self.panel.sees["chest"])
        self.tap(self.panel.sees["egg"])
        center = self.map.canvas.center
        self.tap(self.panel.offs["chest"])
        self.assertEqual((center, True), (self.map.canvas.center, self.map.canvas.eggs.on))

    def test_eggs_show_even_when_the_swept_places_were_off(self):
        self.map.swept_switch.setChecked(False)
        self.map.egg_toggle.setChecked(False)
        self.tick()
        self.tap(self.panel.sees["egg"])
        self.assertIn("egg", self.map.shown()[2])

    def view(self):
        page, canvas = self.map, self.map.canvas
        return page.region_box.currentData(), canvas.region, canvas.center, canvas.zoom, canvas.follow

    def look_and_put_away(self, *kinds):
        for kind in kinds:
            self.tap(self.panel.sees[kind])
            self.tap(self.panel.sees[kind])                     # 看另一张
            self.assertNotEqual(self.was, self.view())
        self.tap(self.panel.offs[kinds[-1]])

    def test_putting_away_goes_back_to_what_he_was_looking_at(self):
        """不跟着人的、认不出人在哪的、图是他自己选的，都还回原来那张、那一处、那么大。"""
        canvas = self.map.canvas
        for name in ("lost", "dragged", "chosen"):
            for kinds in (("chest",), ("egg",), ("chest", "egg")):
                with self.subTest(name, kinds=kinds):
                    self.map.day_chests.draw(False)
                    self.map.region_box.setCurrentIndex(self.map.region_box.findData("fls" if name == "chosen" else None))
                    self.service.state.return_value.fix = name != "lost"
                    canvas.region, canvas.center, canvas.zoom, canvas.follow = "fls" if name == "chosen" else "xysg", (4300., 4050.), .8, name == "lost"
                    self.tick()
                    self.was = self.view()
                    self.look_and_put_away(*kinds)
                    self.assertEqual((self.was, None), (self.view(), self.map._turned))
                    self.service.state.return_value.fix = True

    def test_going_home_himself_forgets_the_old_size(self):
        canvas = self.map.canvas
        for kind in ("chest", "egg"):
            with self.subTest(kind):
                canvas.zoom = .5
                self.tap(self.panel.sees[kind])
                canvas.mouseDoubleClickEvent(None)
                canvas.zoom = 1.5
                self.tick()
                self.assertEqual("看在哪", self.links(kind)[0])
                self.tap(self.panel.sees[kind])
                self.tap(self.panel.offs[kind])
                self.assertEqual((1.5, (4000., 4000.)), (canvas.zoom, canvas.center))
        canvas.zoom = .5
        self.tap(self.panel.sees["chest"])
        self.map.day_bar.off.clicked.emit()                     # 「地图」页那一条上的「不画了」
        canvas.zoom, canvas.center = 1.2, (3500., 3500.)
        self.tick()
        self.tap(self.panel.sees["chest"])
        self.tap(self.panel.offs["chest"])
        self.assertEqual((1.2, (3500., 3500.), False), (canvas.zoom, canvas.center, canvas.follow))

    def test_only_the_one_he_asked_for_gets_the_two_lines(self):
        self.map.canvas.follow = False                          # 只是拖了一下
        self.tick()
        self.assertEqual((["看在哪"], ["看在哪"]), (self.links("chest"), self.links("egg")))
        self.tap(self.panel.sees["chest"])
        self.assertEqual((["看另一张", "不画了"], ["看在哪"]), (self.links("chest"), self.links("egg")))
        self.tap(self.panel.sees["egg"])
        self.assertEqual((["看在哪", "不画了"], ["看另一张", "不画了"]), (self.links("chest"), self.links("egg")))

    def test_layers_turned_on_for_the_eggs_are_turned_back_off(self):
        page = self.map
        for was in ((False, True), (True, False), (False, False)):
            for home in (False, True):
                with self.subTest(was, home=home):
                    page.swept_switch.setChecked(was[0])
                    page.egg_toggle.setChecked(was[1])
                    self.tick()
                    self.tap(self.panel.sees["egg"])
                    if home:                                    # 双击回去了，替他打开的还收得掉
                        page.canvas.mouseDoubleClickEvent(None)
                        self.tick()
                    self.tap(self.panel.offs["egg"])
                    self.assertEqual(was, (page.swept_switch.isChecked(), page.egg_toggle.isChecked()))
        page.swept_switch.setChecked(False)
        self.tick()
        self.tap(self.panel.sees["egg"])
        page.swept_switch.setChecked(False)
        page.swept_switch.setChecked(True)                      # 看的时候他自己又打开过：照他的
        self.tap(self.panel.offs["egg"])
        self.assertTrue(page.swept_switch.isChecked())
        page.swept_switch.setChecked(False)
        self.tick()
        self.tap(self.panel.sees["egg"])
        page.egg_toggle.setChecked(False)                       # 在「地图」页点「有蛋的几处」收起来，「看过的地方」留着看
        self.tick()
        self.tap(self.panel.sees["egg"])
        self.tap(self.panel.offs["egg"])
        self.assertTrue(page.swept_switch.isChecked())

    def test_no_eggs_no_link(self):
        self.nests = {"xysg": 0, "fls": 0}
        self.shell._eggs = None, (), {}, ()
        from src.kibo import egg_sightings
        with patch.object(egg_sightings, "there", lambda region, when=None: []):
            self.tick()
            self.assertEqual([], self.links("egg"))


class Unready(Asking):
    """没开通：账里有也不去，界面、提示、AI 页、「加面板」里都不提。"""
    ready = False
    for _name in [name for name in dir(Asking) if name.startswith("test_")]:
        locals()[_name] = None
    del _name

    def test_the_task_is_never_sent(self):
        self.agree_all()
        for want in (ALL, ("chest",)):
            self.shell.do(types.SimpleNamespace(do="do_daily", arg=(BOTH, *want), text=""))
        self.assertEqual([("run", "egg")], [day.want for day, *_ in self.started])
        self.assertEqual([()], [day.chest for day, *_ in self.started])

    def test_not_a_word_anywhere(self):
        from src.ui import newbie
        from src.ui.texts import t
        once = t("more.tools_note")                                             # 帮助页上「小工具」那一行，说的也是开过一次就没了的
        self.assertNotIn("宝箱", newbie.tip("daily", None).words)
        for mode in ("simple", "advanced"):
            self.window._kibo_mode.choose(mode)
            for page in [key for key in self.shell.bench.pages if key not in ("map", "tasks", "tools", "mods")]:         # 「小工具」「功能包」里的是开过一次就没了的那种，另一回事
                self.shell.go(page)
                self.tick()
                self.assertFalse([text for text in spoken(self.window) if "宝箱" in text and once not in text], (mode, page))
        self.shell.go("home")
        self.shell.host.set_unlocked(True)
        self.shell.drawer.toggle()
        settle()
        self.assertTrue(self.shell.drawer.isVisible())
        other = t("chest.find"), t("says.finder")                               # 「加面板」里「小工具」的那一块，说的是开过一次就没了的
        self.assertFalse([text for text in spoken(self.window) if "宝箱" in text and not any(one in text for one in other)])
        self.assertNotIn("宝箱", self.window.tray.toolTip())
        from src.ui.ui_state import Button as Press
        self.shell.do(Press("", "see_day_chests", "fls"))                       # 哪里绕过来都不画
        self.assertFalse(self.shell.widgets["map"].day_chests.on or self.shell.widgets["map"].day_bar.isVisible())
        self.assertFalse([text for text in self.says() if "宝箱" in text])


class Resumes(Asking):
    """跑图、宝箱、蛋三处各断一次，从五个地方按，后面的都接得上。"""
    for _name in [name for name in dir(Asking) if name.startswith("test_")]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        self.agree_all()

    CUTS = {"跑图": dict(maps=("fls",), seg=8, carry=8, at="run"), "宝箱": dict(leftover=BOTH, at="chest", chests=5, carry=None), "蛋": dict(leftover=BOTH, at="egg", eggs=3, carry=None)}

    def goes_on(self, press, where):
        with patch.object(self.actions, "do_daily", return_value="") as go, patch.object(self.actions, "resume_run") as run, patch.object(self.actions, "fetch_eggs") as eggs:
            press()
        self.assertEqual([DAY], [(call.args[0], *call.args[1]) for call in go.call_args_list], where)
        self.assertFalse(run.called or eggs.called, where)

    def test_from_every_place(self):
        books = today(xysg=0, fls=8, eggs=((8, 0), (6, 0)))
        self.window.child_session_tab = None
        for cut, more in self.CUTS.items():
            for ending in ("stopped", "help:hungry", "help:desk", "found"):
                self.now(ending=ending, daily=DAY, rest="捡蛋（14 处）", **more, **books)
                self.shell.go("home")
                settle()
                view = self.shell.state.view
                button = view.second if ending == "found" else view.main
                with self.subTest(cut, ending=ending):
                    self.goes_on(lambda: self.shell.do(button), "首页大块")
                    start = self.shell.start
                    self.goes_on(lambda: (start.second if ending == "found" else start.go).clicked.emit(), "首页大按钮")
            self.now(last=last(daily=DAY, ended="done", why="rest"), daily=DAY, rest="捡蛋（14 处）", **books)
            self.goes_on(lambda: self.shell.do(self.shell.state.view.main), "软件重开以后")
            self.goes_on(lambda: self.shell.do(types.SimpleNamespace(do="reconnect", arg=("daily", *DAY), text="")), "重连以后")

    def test_the_small_window_has_one_stop(self):
        """小窗里正在做的时候，只有下面那个大「停止」；要人帮忙、在忙别的，顶上那一条照旧出来。"""
        self.host.pop_out(self.panel) if hasattr(self.host, "pop_out") else self.out(self.panel)
        settle()
        frame = self.host.frame_of(self.panel)
        stops = lambda: [one for one in frame.findChildren(QAbstractButton) if one.isVisible() and "停止" in one.accessibleName()]
        self.now(**{name: getattr(CHESTING, name) for name in ("phase", "daily", "chest", "at", "did", "maps", "flights", "stock", "nests")})
        settle()
        self.assertEqual([self.panel.go], stops())
        self.assertTrue(frame.stop_strip.isHidden())
        self.now(**self.RUN)
        settle()
        self.assertFalse(frame.stop_strip.isHidden(), "在做的不是这一页的事")
        self.now(**self.HELP, daily=DAY, rest="捡蛋（14 处）")
        settle()
        self.assertFalse(frame.stop_strip.isHidden())


class Keyboard(Asking):
    for _name in [name for name in dir(Asking) if name.startswith("test_")]:
        locals()[_name] = None
    del _name

    def walk(self):
        """从最上面起按 Tab，走一圈，依次到了哪些。"""
        self.panel.region.item(self.panel.region.current_key()).setFocus()
        seen = [QApplication.focusWidget()]
        for _ in range(40):
            self.panel.focusNextChild() if hasattr(self.panel, "focusNextChild") else self.window.focusNextChild()
            now = QApplication.focusWidget()
            if now is None or not self.panel.isAncestorOf(now) or now in seen:
                break
            seen.append(now)
        return seen

    def test_tab_goes_from_top_to_bottom(self):
        self.task.config[RISK] = False
        self.tick()
        panel, seen = self.panel, self.walk()
        want = [panel.region.item(BOTH), panel.sees["chest"], panel.edit, panel.sees["egg"], *(panel.ticks[kind].box for kind in ALL), panel.agree]
        self.assertEqual([one.accessibleName() for one in want], [one.accessibleName() for one in seen])
        self.task.config[RISK] = True
        self.tick()
        cards = panel.cards
        want = [panel.region.item(BOTH), cards["run"].go, panel.sees["chest"], cards["chest"].go, panel.edit, panel.sees["egg"], cards["egg"].go, *(panel.ticks[kind].box for kind in ALL), panel.go]
        self.assertEqual([one.accessibleName() for one in want], [one.accessibleName() for one in self.walk()])

    def test_focus_stays_in_the_block(self):
        """按下去变灰的、收起来的，焦点交给大按钮，不跳到标题旁边的「拿出去」上。"""
        self.agree_all()
        self.panel.cards["run"].go.setFocus()
        self.now(phase="run", daily=(BOTH, "run"), maps=("xysg",), at="run", **today())
        settle()
        self.assertIs(self.panel.go, QApplication.focusWidget())


class OnHome(Home):
    """首页多出来的那一小块。"""

    def setUp(self):
        from src.kibo import chest_book
        self.enterContext(patch.object(chest_book, "READY", True))
        super().setUp()
        self.set_up()

    @property
    def block(self):
        return self.shell.widgets["home/daily_home"]

    def rows(self, **more):
        self.now(**more)
        settle()
        return [(row.words.full if hasattr(row.words, "full") else row.words.text(), row.go.isVisible()) for row in (self.block.chest, self.block.egg) if row.isVisible()]

    def test_two_lines_for_both_maps(self):
        self.assertEqual([("宝箱：今天还没去", True), ("蛋：先跑一趟图才知道在哪", False)], self.rows(**today(choice="新芽山谷")))
        self.assertEqual([("宝箱：今天开了 8 个，29 处没看", True), ("蛋：新芽山谷 8，弗利斯城邦 6", True)], self.rows(**today(**(SOME | dict(choice="新芽山谷")))))
        self.assertEqual([("宝箱：今天捡完了，26 个", False), ("蛋：知道有的都捡了", False)], self.rows(**today(**DONE)))
        self.rows(**today(**SOME))
        with patch.object(self.shell, "do") as did:
            self.block.pressed.disconnect()
            self.block.pressed.connect(did)
            for link in (self.block.chest.go, self.block.egg.go, self.block.all):
                link.clicked.emit()
        self.assertEqual([("do_daily", (BOTH, "chest")), ("do_daily", (BOTH, "egg")), ("see_block", "daily")], [(call.args[0].do, call.args[0].arg) for call in did.call_args_list])
        self.assertEqual([("宝箱：今天开了 8 个，29 处没看", True), ("蛋：新芽山谷 8，弗利斯城邦 6", True)], self.rows(where="desk", **today(**SOME)), "用自己的桌面也捡得了")
        self.assertEqual(("蛋：新芽山谷 8，弗利斯城邦 6", True), self.rows(server="日服", where="desk", **today(**SOME))[1], "日服先试一个，点得了")
        with patch.dict("src.kibo.servers.CAN", {"ja": {}}):
            self.assertEqual(("蛋：新芽山谷 8，弗利斯城邦 6（日服还不能）", False), self.rows(server="日服", **today(**SOME))[1])
        self.assertEqual(("蛋：弗利斯城邦 6（没有地形资料）", False), self.rows(server="", bare=("fls",), **today(xysg=0, eggs=((0, 8), (6, 0)), choice=BOTH))[1], "收起「去捡」，也说为什么")
        self.assertEqual("蛋：跑图时没看到", self.rows(bare=(), **today(xysg=0, fls=0, choice=BOTH))[1][0], "两张图今天都跑过了，不叫他再先跑一趟")
        self.assertEqual([], clipped(self.block))

    def test_the_old_line_steps_aside_only_when_this_one_is_there(self):
        """「今天的发现」里捡蛋那一行：这一块真摆着、或者拿成了小窗，就收起来；收掉它、换到别的页，那一行还在原处。"""
        shell, line = self.shell, lambda: self.shell.widgets["home/today"].eggs.isVisible()
        self.now()
        self.assertFalse(line())
        self.out(self.block)
        self.tick()
        self.now()
        self.assertFalse(line(), "在外面的小窗里也算摆着")
        self.host.dock(self.block)
        settle()
        shell.bench.set_shown("daily_home", False)
        self.now()
        settle()
        self.assertTrue(line())
        self.assertTrue(shell.widgets["home/today"].pick.isVisible())

    def test_same_height_either_way(self):
        """登记表里写的高是照两行算的，1280×720 有提醒也不用滚靠它。"""
        from src.ui.panels import registry
        for more in (today(**SOME), today(choice=BOTH), today(**DONE)):
            self.now(**more)
            settle()
            self.assertLessEqual(self.shell.bench.shells["daily_home"].height(), registry.PANELS["daily_home"].tall)

    def test_said_once_after_the_update(self):
        """升级上来的人说一声捡蛋搬到哪了，宝箱开通时再说一次；第一次装的人用不着。"""
        shell = self.shell
        shell.prefs.put(seen={"hello": True})
        with patch.object(shell.state.index, "ran_before", True), patch.object(shell, "toast") as said:
            shell._greet_daily()
            shell._greet_daily()
        self.assertEqual(["捡蛋也放进左边的「每天刷新」了，能挑几样一起做。", "试验：能捡每日宝箱了，在左边的「每天刷新」里。"], [call.args[0] for call in said.call_args_list])
        shell.prefs.put(seen={})
        with patch.object(shell.state.index, "ran_before", False), patch.object(shell, "toast") as said:
            shell._greet_daily()
        self.assertFalse(said.called)
        from src.ui.panels import shell as module
        with patch.object(module.game_version, "server", return_value=next(iter(module.servers.NAMES))), patch.object(shell.state.index, "ran_before", True), patch.object(shell, "toast") as said:
            shell.prefs.put(seen={"daily": True})
            shell._greet_daily()
        self.assertFalse(said.called, "外服还没人试过，不说能捡")
        shell.prefs.put(seen={"daily": True, "chest": True})
        self.assertEqual((True, True), (shell.prefs.data["seen"]["daily"], shell.prefs.data["seen"]["chest"]))


class OldLook(Home):
    """自己调过首页的人：打开不出错，也不替他加块；要的话在「加面板」里加。"""
    MINE = [[5, ["start"]], [4, ["today", "last"]]]
    record = {"version": 2, "simple": {"pages": {"home": MINE}}}

    def test_nothing_is_added_for_him(self):
        shell, line = self.shell, lambda: self.shell.widgets["home/today"].eggs.isVisible()
        self.window.resize(1280, 720)
        settle()
        self.assertEqual([["start"], ["today", "last"]], shell.bench.shape)
        self.assertTrue(line(), "捡蛋那一行还在老地方")
        self.assertIn("daily", self.shown_nav())
        shell.go("home")
        with shell.host.history.step():
            shell.bench.set_shown("daily_home", True)
        self.tick()
        self.assertIn("daily_home", shell.bench.keys("home"))
        self.assertFalse(line())
        shell.host.history.undo()
        self.tick()
        self.assertEqual(([["start"], ["today", "last"]], True), (shell.bench.shape, line()))
        shell.reset(page="home")
        self.tick()
        self.assertEqual([["start"], ["today", "daily_home", "last", "watch"]], shell.bench.shape)

    def test_his_list_of_today_is_not_squeezed(self):
        """没有那一小块的首页上，「今天的发现」里几句话都写满，清单也要露出一行多。"""
        from src.ui.panels.p_found import Find
        some = tuple(Find(id=f"k{n}", region="xysg", x=4100. + n, y=4090., at=datetime(2026, 12, 22, 5 + n), day="2026-12-22", place=f"唤雷遗迹传送点东边 {10 * n} 米",
                          guess="可能是 库库", mark=True) for n in range(6))
        panel = self.shell.widgets["home/today"]
        with patch.object(self.shell, "_today", lambda: (some, frozenset())), patch.object(self.shell, "_eggs_known", lambda: (("xysg", 24), ("fls", 13))), \
                patch.object(self.shell, "_places_words", lambda: "新芽山谷：会刷新奇波的 962 个地方，看过 956 个，还差 6 个。"):
            self.window.resize(700, 900)
            self.now()
            settle()
            self.assertTrue(panel.eggs.isVisible())
            self.assertGreater(panel.list.viewport().height(), 1.3 * panel.list.itemDelegate().TALL)

    def test_the_map_still_fits_beside_what_to_farm_today(self):
        """1707×830，有「今天该刷」、有一条提醒：大地图照样摆得出来，不用滚。"""
        from src.kibo import chest_book
        from src.ui.panels import registry
        self.shell.reset(page="home")
        self.window.resize(1707, 830)
        todo = replace(registry.PANELS["todo"], when=lambda: True)
        with patch.dict(self.shell.bench.panels, todo=todo), patch.object(chest_book, "READY", True):
            self.now(fresh=self.finds(1), last=last(ended="done", missed=0), **today(**SOME))
            self.host.relay()
            settle()
            self.assertEqual([["start", "last"], ["todo", "today", "daily_home", "watch"], ["map"]], self.shell.bench.shape)
            self.assertEqual([0, 0, 0], [column.over for column in self.shell.bench.columns])


class Kept(unittest.TestCase):
    def test_every_word_has_a_place(self):
        """写了没人用的话，改字的时候会以为改过了。"""
        from src.ui.texts import TEXTS
        root = Path(__file__).resolve().parents[1] / "src/ui"
        source = "".join(path.read_text("utf-8") for path in root.rglob("*.py") if path.name != "texts.py")
        made = {f"daily.{a}_{b}" for a, some in (("first", ("chest", "egg", "catch")), ("agree", ("chest", "egg", "catch")), ("skip", ("chest", "egg")), ("tick", ("ground", "abroad", "far")),
                                                 ("home_chest", ("none", "some", "all")), ("run", ("go", "on", "go_both", "on_both")), ("mimic", ("leave", "catch"))) for b in some}
        made |= {f"state.chest.{one}" for one in ("say", "title", "line", "line_first", "done", "none")} | {f"daily.{kind}" for kind in ALL} | {"last.chest"}
        mine = [key for key in TEXTS if key.startswith(("daily.", "state.chest.", "state.all.", "toast.daily"))]
        self.assertGreater(len(mine), 100)
        self.assertEqual([], [key for key in mine if key not in made and f'"{key}"' not in source])
        self.assertEqual([], [key for key in made if key not in TEXTS])

    def test_names_are_the_same_as_in_the_task(self):
        from src.ui import actions
        source = (Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py").read_text("utf-8")
        if "CHESTS, ON_MIMIC" not in source:
            self.skipTest("跑图任务那边还没合进来")
        for one in (actions.CHESTS, actions.ON_MIMIC, *actions.MIMICS.values(), *(who for _kind, who in (actions.CHESTING, actions.CATCHING, actions.CLEARING)), actions.CLEAR):
            self.assertIn(f'"{one}"', source)


if __name__ == "__main__":
    unittest.main()
