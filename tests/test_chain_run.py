"""挂机单子怎么往下走：到点开始、错过了不补、一样接一样、停下来等他、替没人在的时候答话、做完倒数关机。
钟、外壳、开始、关机都是假的，一次都不会真的关这台电脑。"""
import os

os.environ["KIBO_NEVER_SHUT_DOWN"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo import chain, power
from src.kibo.chain import CHEST, EGG, HUNT, NEXT, ON, RUN, WAIT, Item, Plan
from src.kibo.records import BEIJING
from src.ui import actions, chain_kinds as kinds, chain_run, hunting
from src.ui.chain_run import Runner
from src.ui.texts import t
from src.ui.ui_state import Facts
from src.ui.hunting import Hunting

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 29, 22, 53, tzinfo=BEIJING)
BOTH = "两图都跑"


def facts(**more) -> Facts:
    base = dict(where="back", setup=frozenset({"where", "game", "risk"}), ran_before=True, risk=True, hotkey="F9", link="on", located=True, region="xysg", choice=BOTH,
                spent=((BOTH, 50, True), ("新芽山谷", 20, True), ("弗利斯城邦", 30, True)))
    return Facts(NOW, **(base | more))


class Host:
    """假外壳：说过什么、存过什么、退没退。"""

    def __init__(self):
        self.window, self.told, self.kept, self.saves, self.settled, self.left = object(), [], {}, 0, True, 0

    def chain_tell(self, text, go):
        self.told.append((text, go.do))

    def chain_keep(self, **values):
        self.kept.update(values)

    def chain_once(self):
        self.once = getattr(self, "once", 0) + 1

    def chain_save(self):
        self.saves += 1

    def chain_settled(self):
        return self.settled

    def chain_leave(self):
        self.left += 1


OLD = patch.object(chain_run, "TRIES", False)         # 「没人在的时候自己想办法」关掉，照老规矩停下来等他。新规矩在 test_chain_rescue.py
TRIED = kinds.Trouble("tried", "先试的那一个做对了没有，你还没说。", None, 0),


class Walk(unittest.TestCase):
    """一样要做的事只有两步：叫开始（starts 里记着），过一会儿停好（end）。"""

    def setUp(self):
        self.enterContext(patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)))    # 假游戏用核对过的版本
        self.clock, self.lacks, self.starts, self.why = 1000., (), [], ""
        self.host = Host()
        self.enterContext(patch.object(actions, "_run", actions._Run()))
        self.enterContext(patch.object(actions, "_now", lambda: self.clock))
        self.enterContext(patch.object(kinds, "troubles", lambda plan, f, timed=False: self.lacks))
        self.enterContext(patch.object(kinds, "called", lambda item: f"{item.kind}·{item.map}"))
        self.enterContext(patch.object(kinds, "met", lambda since: {}))          # 不去翻真的标记
        self.stop = self.enterContext(patch.object(actions, "stop_all", side_effect=self._stop_all))
        self.off = self.enterContext(patch.object(power, "shut_down", return_value=""))
        self.awake = self.enterContext(patch.object(power, "stay_up"))
        self.close = self.enterContext(patch.object(power, "close_game"))
        self.gone = self.enterContext(patch.object(power, "game_gone", return_value=True))
        self.enterContext(patch("ok.og.device_manager", object(), create=True))
        self.enterContext(patch.dict(kinds.KINDS, {id: replace(kind, start=self._begin(id), told=lambda f: f.told or "做完了") for id, kind in kinds.KINDS.items()}))
        self.addCleanup(hunting.answers.clear)
        self.run = Runner(clock=lambda: self.clock, now=lambda: NOW + timedelta(seconds=self.clock - 1000))
        self.f = facts()

    def _begin(self, id):
        def start(item, plan, rest, window):
            self.starts.append((id, item.map, rest, dict(actions._run.also), actions._run.auto))
            if isinstance(self.why, Exception):
                raise self.why
            return self.why
        return start

    def _stop_all(self, at_once=False, why=""):
        actions._run.stopped_at, actions._run.nobody = self.clock, False
        return []

    def beat(self, seconds=1., **more):
        self.clock += seconds
        if more:
            self.f = facts(**more)
        self.run.beat(self.f)
        return self.run.state

    def plan(self, *ids, at="", **more):
        return Plan(at, tuple(one if isinstance(one, Item) else Item(one) for one in ids), **more)

    def begin(self, *ids, **more):
        self.assertEqual((), self.run.begin(self.plan(*ids, **more), self.f, self.host))
        return self

    def go(self, minutes=1., **more):
        """等到开始，做这么多分钟。"""
        for _ in range(5):
            if self.beat() == "doing":
                break
        self.assertEqual("doing", self.run.state)
        self.beat(1, phase="run", **more)
        self.spend(minutes, **more)

    def spend(self, minutes, **more):
        """做这么多分钟，半分钟一拍：真的界面一秒看好几眼，一下跳过几十分钟的是电脑睡着了。这一段当它一直有进展。"""
        left = minutes * 60
        while left > 0:
            self.beat(min(30., left), phase="run", **more)
            self.run.moved, left = self.clock, left - 30.

    def end(self, ending="done", **more):
        return self.beat(1, ending=ending, **more)

    def did(self):
        return [(row.kind, row.how) for row in self.run.rows]


class OnTime(Walk):
    def test_waits_until_then(self):
        self.begin(RUN, at="04:05")
        self.assertEqual("armed", self.beat(5 * 3600))
        self.assertEqual([], self.starts)
        self.assertEqual("armed", self.beat(12 * 60 - 2))
        self.assertEqual("gap", self.beat(2))
        self.assertEqual("doing", self.beat(1))
        self.assertEqual([(RUN, BOTH)], [one[:2] for one in self.starts])

    def test_says_when_and_how_long(self):
        self.begin(RUN, at="04:05")
        now = self.run.look(self.f)
        self.assertIn("明天凌晨 4:05", now.title)
        self.assertIn("还有 5 小时 12 分", now.line)
        self.assertIn("软件别关，电脑别睡", now.line)
        self.assertIn("大约 4:55 全部做完", now.line)
        self.assertEqual(["chain_cancel"], [press.do for press in now.presses])

    def test_changing_the_clock_changes_nothing(self):
        """电脑时钟往后拨、往前拨：不会马上开跑，也不会跑两回。"""
        self.begin(RUN, at="04:05")
        for moved in (timedelta(hours=10), timedelta(days=-2)):
            self.run.now = lambda moved=moved: NOW + moved
            self.assertEqual("armed", self.beat(60))
        self.run.now = lambda: NOW
        self.beat(5 * 3600 + 10 * 60)
        self.beat(1)
        self.assertEqual(1, len(self.starts))
        self.run.now = lambda: NOW - timedelta(hours=1)
        for _ in range(30):
            self.beat(600, phase="run")
        self.end()
        for _ in range(200):
            self.beat(3600)
        self.assertEqual((1, "over"), (len(self.starts), self.run.state))

    def test_slept_through_it(self):
        """醒来不补做，写一句错过了。"""
        self.begin(RUN, at="04:05", off=True)
        self.beat(3600)
        self.assertEqual("over", self.beat(8 * 3600))
        self.assertEqual([], self.starts)
        now = self.run.look(self.f)
        self.assertIn("错过了", now.title)
        self.assertIn("定的是 12 月 30 日凌晨 4:05", now.line, "隔天才醒、存着以后再看的，说今天明天就不对了")
        self.assertIn("电脑睡着了", now.line)
        self.assertTrue(any("错过了" in text for text, _do in self.host.told))
        self.off.assert_not_called()
        self.assertEqual("missed", self.host.kept["chain_last"]["how"])

    def test_a_little_late_is_fine(self):
        self.begin(RUN, at="04:05")
        self.beat(5 * 3600 + 12 * 60 + chain.LATE_S - 5)
        self.beat(1)
        self.assertEqual(1, len(self.starts))

    def test_something_is_missing_by_then(self):
        """到点那一刻条件没了：不硬来，写清楚为什么，停着等他。"""
        self.begin(RUN, at="04:05")
        self.lacks = kinds.Trouble("risk", "先看清风险，打个勾"),
        self.beat(5 * 3600 + 12 * 60 + 5)
        self.assertEqual("armed", self.run.state)
        self.assertIn("先看清风险", self.run.look(self.f).line)
        self.beat(chain.LATE_S)
        self.assertEqual(("stuck", []), (self.run.state, self.starts))
        self.assertIn("先看清风险", self.run.look(self.f).line)
        self.assertEqual(1, len(self.host.told))
        self.lacks = ()
        self.run.go_on()
        self.beat(1)
        self.assertEqual(1, len(self.starts), "补好了点一下就接着做")

    def test_the_first_one_not_judged_yet_does_not_hold_the_night(self):
        """定好以后他自己先试了一个蛋、没说做对没有：到点照样开始，蛋跳过，后面的照做。只有这一样的，做完了请他去说。"""
        for items, done in (((EGG, RUN), [(EGG, "skipped"), (RUN, "done")]), ((EGG,), [(EGG, "skipped")])):
            with self.subTest(items), patch.object(kinds, "troubles", lambda plan, f, timed=False: self.lacks or (TRIED if self.tried and plan.items[0].kind == EGG else ())), \
                    patch.object(actions, "doubt", lambda job: ("问他", "zh-TW") if job == EGG else ()):
                self.run, self.clock, self.tried, self.starts = Runner(clock=lambda: self.clock, now=lambda: NOW + timedelta(seconds=self.clock - 1000)), 1000., False, []
                self.begin(*items, at="04:05")
                self.tried = True
                self.beat(5 * 3600 + 12 * 60 + 1)
                if RUN in items:
                    self.go()
                    self.end()
                else:
                    self.beat(1)
                self.assertEqual((done, "over"), (self.did(), self.run.state))
                self.assertEqual(len(items) - 1, len(self.starts))
                self.assertIn("做对了没有", self.host.told[-1][0])

    def test_more_than_that_missing_still_waits(self):
        """头一样等他说，整张单子也差着别的：照旧停下来等，不能因为头一样会跳过就硬开始。"""
        self.begin(EGG, RUN, at="04:05")
        self.lacks = kinds.Trouble("risk", "先看清风险，打个勾"), *TRIED
        self.beat(5 * 3600 + 12 * 60 + 5)
        self.assertEqual("armed", self.run.state)
        self.beat(chain.LATE_S)
        self.assertEqual(("stuck", []), (self.run.state, self.starts))

    def test_he_was_still_busy_then(self):
        self.begin(RUN, at="04:05")
        self.lacks = kinds.Trouble("busy", "软件正忙着"),
        self.beat(5 * 3600 + 12 * 60 + 5)
        self.lacks = ()
        self.beat(30)
        self.beat(1)
        self.assertEqual(1, len(self.starts), "三分钟以内忙完的，照样开始")

    def test_the_first_look_happens_when_he_sets_it(self):
        self.lacks = kinds.Trouble("risk", "先看清风险，打个勾"),
        self.assertEqual(self.lacks, self.run.begin(self.plan(RUN, at="04:05"), self.f, self.host))
        self.assertEqual("idle", self.run.state)
        self.awake.assert_not_called()

    def test_stop_key_while_waiting_is_not_for_it(self):
        """他等的时候自己玩，停止键那个键可能是游戏里要按的。要取消有按钮。"""
        self.begin(RUN, at="04:05")
        actions.stop_all()
        self.assertEqual("armed", self.beat())
        self.run.cancel()
        self.assertEqual("idle", self.run.state)
        self.assertIsNone(self.host.kept["chain_on"])
        self.awake.assert_called_with(False)

    def test_starting_by_itself_is_not_his_press(self):
        """号被顶下线以后，只有他亲手点的开始才放行。"""
        self.begin(RUN, EGG)
        self.go()
        self.end()
        self.go()
        self.assertEqual([False, True], [one[4] for one in self.starts], "当面点的只有第一样")
        self.end()
        self.run.ok()
        self.begin(RUN, at="04:05")
        self.beat(5 * 3600 + 13 * 60)
        self.beat(1)
        self.assertTrue(self.starts[-1][4])


class Accounts(Walk):
    """两个游戏号：proven 是这会儿在画面上认准的，last 是名单上写着的那个。"""

    def setUp(self):
        super().setUp()
        from src.kibo import account
        self.proven = self.last = "aaaaaaaa"
        self.again = Mock(return_value=True)
        known = self.known = [dict(id="aaaaaaaa11112222", name="大号", first=""), dict(id="bbbbbbbb11112222", name="", first="")]
        book = NS(known=known, title=lambda one: {"a": "大号", "b": "第 2 个号", "c": "小号"}[one[0]])
        for name, fake in (("_keeper", NS(again=self.again)), ("_meant", lambda: ""), ("_waived", lambda: False), ("proven", lambda: self.proven), ("at", lambda: NS(tag=self.last, known=known, title=book.title))):
            self.enterContext(patch.object(account, name, fake))
        self.account = account

    def now_is(self, proven, last=None):
        self.proven, self.last = proven, last or proven or self.last


class Whose(Accounts):
    """单子记着是给哪个号定的。到点时认准了是另一个号、认不出来，都不开始。"""

    def test_says_whose_it_is(self):
        self.begin(RUN, at="04:05")
        self.assertIn("大号", self.run.look(self.f).line)

    def test_switched_while_it_waited(self):
        self.begin(RUN, at="04:05")
        self.now_is("bbbbbbbb")
        self.beat(5 * 3600 + 12 * 60)
        self.assertEqual("stuck", self.beat(1))
        self.assertEqual([], self.starts)
        self.assertRegex(self.run.look(self.f).line, "大号.*第 2 个号.*改成给「第 2 个号」做")
        self.assertEqual(1, len(self.host.told))
        self.now_is("aaaaaaaa")
        self.run.go_on()
        self.assertEqual("doing", self.beat(1))
        self.assertEqual("aaaaaaaa", self.run.who)

    def test_he_says_to_use_the_one_open_now(self):
        """那句话写明了点「接着做」就改成给现在这个号做：他看过、没换回去就点，才改。"""
        self.begin(RUN, RUN, at="04:05")
        self.now_is("bbbbbbbb")
        self.beat(5 * 3600 + 12 * 60)
        self.assertEqual("stuck", self.beat(1))
        self.run.go_on()
        self.assertEqual("doing", self.beat(1))
        self.assertEqual(("bbbbbbbb", "bbbbbbbb"), (self.run.who, self.account._meant()))
        self.beat(1, phase="run")
        self.now_is("aaaaaaaa")                                 # 改过以后，原来那个反倒成了别的号
        self.end()
        self.assertEqual("stuck", self.beat(5))
        self.assertEqual(1, len(self.starts))

    def test_only_the_account_he_was_told_about(self):
        """那句话写的是第 2 个号，他点的时候开着的已经是第三个：没跟他说过，不改，重新说。"""
        self.known.append(dict(id="cccccccc11112222", name="小号", first=""))
        self.begin(RUN, at="04:05")
        self.now_is("bbbbbbbb")
        self.beat(5 * 3600 + 12 * 60)
        self.beat(1)
        self.now_is("cccccccc")
        self.run.go_on()
        self.assertEqual("stuck", self.beat(1))
        self.assertEqual(([], "aaaaaaaa"), (self.starts, self.run.who))
        self.assertIn("改成给「小号」做", self.run.look(self.f).line)

    def test_last_seen_as_another_account_with_the_game_closed(self):
        """游戏没开，认不准；可是上次认准的已经是另一个号了：打开来多半也是它，不开。"""
        self.begin(RUN, at="04:05")
        self.now_is("", "bbbbbbbb")
        self.beat(5 * 3600 + 12 * 60, link="off", located=False)
        self.assertEqual("stuck", self.beat(1))
        self.assertEqual([], self.starts)
        self.assertNotIn("改成", self.run.look(self.f).line)
        self.run.go_on()                                        # 没认准现在开着哪个，就不改
        self.assertEqual("stuck", self.beat(1))
        self.assertEqual(([], "aaaaaaaa"), (self.starts, self.run.who))

    def test_set_while_nobody_can_tell(self):
        """定的时候认不准，先认准的是谁就是谁的，不拿上次那个顶数；没认准以前写明白。"""
        self.now_is("", "aaaaaaaa")
        self.begin(RUN, at="04:05")
        self.assertIn(t("chain.armed_who_none"), self.run.look(self.f).line)
        self.now_is("bbbbbbbb")
        self.beat(1)
        self.assertIn("只给「第 2 个号」做", self.run.look(self.f).line)

    def test_his_own_start_is_not_checked(self):
        """单子隔着时间等的时候，他自己点的开始不归单子管。"""
        self.begin(RUN)
        self.assertEqual("", self.account._meant())
        seen = []
        with patch.dict(kinds.KINDS, {RUN: replace(kinds.KINDS[RUN], start=lambda *_: seen.append(self.account._meant()) or "")}):
            self.beat(1)
        self.assertEqual((["aaaaaaaa"], "aaaaaaaa"), (seen, self.account._meant()), "任务那条线程可能比界面快")
        self.beat(1, phase="run")
        self.end("help:dropped")
        self.run.state = "retry"
        self.assertEqual("", self.account._meant())

    def test_game_closed_is_checked_by_the_task(self):
        """游戏还没开，没有画面可认：照样开始，进了游戏由任务认（account.meet）。认出是别的号，停在这一样。"""
        self.begin(RUN, RUN, at="04:05")
        self.now_is("", "aaaaaaaa")
        self.beat(5 * 3600 + 12 * 60, link="off", located=False)
        self.assertEqual("doing", self.beat(1))
        self.assertEqual("aaaaaaaa", self.account._meant())
        self.beat(1, phase="run")
        self.now_is("", "bbbbbbbb")
        self.assertEqual("stuck", self.end("help:other"))
        self.assertEqual((1, 0), (len(self.starts), self.run.i))
        self.assertEqual("", self.account._meant(), "单子没在做，别的开始不归它管")

    @OLD
    def test_cannot_tell_waits_then_stops(self):
        self.begin(RUN, at="04:05")
        self.now_is("")
        self.beat(5 * 3600 + 12 * 60)
        self.assertEqual("gap", self.beat(1))
        self.assertEqual("gap", self.beat(60))
        self.assertEqual("stuck", self.beat(130))
        self.assertEqual([], self.starts)
        self.again.assert_called_once()
        self.run.go_on()                                        # 他看过那句话、当面点的：认不出来就照他说的
        self.assertEqual("doing", self.beat(1))
        self.assertTrue(self.account._waived())
        self.beat(1, phase="run")
        self.now_is("bbbbbbbb")                                 # 他看错了，后来认准是别的号：照认准的来
        self.beat(1, phase="run")
        self.assertEqual(("account", "aaaaaaaa"), (self.run.halted(), self.run.who))

    @OLD
    def test_his_word_is_only_for_an_account_nobody_can_tell(self):
        """停在「认不出来」以后，他过了好久才点「接着做」，这时已经认准是另一个号：照认准的来，不开始。"""
        self.begin(RUN, at="04:05")
        self.now_is("")
        self.beat(5 * 3600 + 12 * 60)
        self.beat(1)
        self.assertEqual("stuck", self.beat(190))
        self.now_is("bbbbbbbb")
        self.run.go_on()
        self.assertEqual("stuck", self.beat(1))
        self.assertEqual([], self.starts)
        self.assertRegex(self.run.look(self.f).line, "大号.*第 2 个号")
        self.now_is("aaaaaaaa")
        self.run.go_on()
        self.assertEqual("doing", self.beat(1))

    def test_set_before_any_account_was_ever_known(self):
        """刚装好，一个号都还没认出过就定了单子：等着的时候先认出来的是谁，就是谁的。后来换了号，到点不开始。"""
        self.now_is("", "")
        self.last = ""
        self.begin(RUN, at="04:05")
        self.beat(1)
        self.now_is("aaaaaaaa")
        self.beat(1)
        self.assertIn("大号", self.run.look(self.f).line)
        self.now_is("bbbbbbbb")
        self.beat(5 * 3600 + 12 * 60)
        self.assertEqual("stuck", self.beat(1))
        self.assertEqual([], self.starts)

    def test_started_by_hand_before_it_is_known(self):
        """当面点「现在就开始」，号还没认准：认准了是谁，就是谁的。下一样以前换了号照样停。"""
        self.now_is("", "aaaaaaaa")
        self.begin(RUN, RUN)
        self.beat(1, located=False)
        self.now_is("bbbbbbbb")
        self.go()
        self.now_is("aaaaaaaa")
        self.end()
        self.beat(5)
        self.assertEqual("stuck", self.run.state)
        self.assertEqual(1, len(self.starts))
        self.assertEqual(["done"], [row.how for row in self.run.rows], "做完了的照样算做完")

    def test_another_account_does_not_switch_the_computer_off(self):
        self.begin(RUN, at="04:05", off=True, off_anyway=True)
        self.now_is("bbbbbbbb")
        self.beat(5 * 3600 + 12 * 60)
        self.assertEqual("stuck", self.beat(1))

    def test_nobody_watching_accounts(self):
        """认号那一行去掉了的：照旧。"""
        with patch.object(self.account, "_keeper", None):
            self.begin(RUN, at="04:05")
            self.now_is("bbbbbbbb")
            self.beat(5 * 3600 + 12 * 60)
            self.assertEqual("doing", self.beat(1))


class OneByOne(Walk):
    def test_in_the_order_he_put_them(self):
        self.begin(HUNT, Item(RUN, "弗利斯城邦"), RUN, EGG)
        for _ in range(4):
            self.go(10, found=1, hunt=Hunting(kills=0))
            self.end(found=1, hunt=Hunting(kills=9), told=chain_run.FULL_TIME)          # 没打满的不算做完，见 test_chain_rescue.py
        self.assertEqual([(HUNT, BOTH), (RUN, "弗利斯城邦"), (RUN, BOTH), (EGG, BOTH)], [one[:2] for one in self.starts])
        self.assertEqual("over", self.run.state)
        report = self.run.report
        self.assertEqual(("done", 4, 4), (report.how, report.good, report.found))
        self.assertTrue(all(row.minutes == 10 for row in report.rows), report.rows)
        now = self.run.look(self.f)
        self.assertIn("4 样做成 4 样", now.title)
        self.assertIn("特殊奇波 4 只", now.line)

    def test_settings_it_borrows(self):
        for special, found in ((NEXT, "记录并继续"), (ON, "记录并继续"), (WAIT, "记录并停止")):
            self.assertEqual({actions.ON_FOUND: found, actions.EGGS_AFTER: False}, kinds.also(Plan(special=special)))
        source = (ROOT / "src/tasks/KiboRouteTask.py").read_text(encoding="utf-8")
        for value in (kinds.FOUND_GO, kinds.FOUND_STOP):
            self.assertIn(f'"{value}"', source)
        self.begin(RUN)
        self.go()
        self.assertEqual(kinds.also(Plan()), self.starts[0][3])

    @OLD
    def test_one_that_failed_does_not_hold_the_rest(self):
        self.begin(RUN, EGG, CHEST)
        self.go()
        self.end("help:portal")
        self.go()
        self.end()
        self.go()
        self.end("help:stuck")
        self.assertEqual([(RUN, "failed"), (EGG, "done"), (CHEST, "failed")], self.did())
        self.assertEqual("over", self.run.state)
        self.assertIn("传送一直没成功", self.run.look(self.f).rows[0].note)

    @OLD
    def test_twice_in_a_row_is_not_about_that_one(self):
        self.begin(RUN, EGG, CHEST)
        self.go()
        self.end("help:portal")
        self.go()
        self.end("help:lost")
        self.assertEqual("stuck", self.run.state)
        self.assertIn("连着两样", self.run.look(self.f).line)
        self.assertEqual(2, len(self.starts))

    @OLD
    def test_what_stops_everything_waits_for_him(self):
        for case in sorted(chain_run.WHOLE):
            with self.subTest(case):
                self.setUp()
                self.begin(RUN, EGG, off=True)
                self.go()
                self.end(f"help:{case}")
                for _ in range(20):
                    self.beat(600)
                self.assertEqual(("stuck", 1), (self.run.state, len(self.starts)))
                self.off.assert_not_called()
                self.awake.assert_called_with(False)
                self.doCleanups()

    def test_every_kind_of_help_is_known(self):
        from src.kibo.plain_words import HELP
        self.assertLessEqual(chain_run.WHOLE, set(HELP))
        self.assertEqual({"portal", "stuck", "lost", "other"}, set(HELP) - chain_run.WHOLE)
        kinds_of = chain_run.HALT, chain_run.SKIP, chain_run.RETRY
        self.assertEqual(sorted(HELP), sorted(one for some in kinds_of for one in some), "每一种正好归到一类里，不多不少")
        self.assertEqual({"kicked", "barred"}, chain_run.HALT)

    @OLD
    def test_other_ways_it_ended(self):
        for ending in ("left", "taken", "unopened", "found"):
            with self.subTest(ending):
                self.setUp()
                self.begin(RUN, EGG)
                self.go()
                self.end(ending)
                self.assertEqual("stuck", self.run.state)
                self.assertTrue(self.run.why)
                self.doCleanups()

    @OLD
    def test_goes_on_from_where_it_stood(self):
        """跑图从停下的那一段接着，还剩的图也带上。"""
        self.begin(RUN, EGG)
        self.go(12, maps=("xysg",), seg=3, found=1)
        self.end("help:hungry", maps=("xysg",), seg=3, found=1)
        self.beat(3600)
        self.run.go_on()
        self.go(20)
        self.assertEqual(kinds.Rest(("xysg", "fls"), 3), self.starts[1][2])
        self.assertFalse(self.starts[1][4], "他亲手点的")
        self.end(found=2)
        self.assertEqual([(RUN, "done")], self.did())
        self.assertEqual((32, 3), (self.run.rows[0].minutes, self.run.rows[0].found), "停着等他的那一小时不算")

    @OLD
    def test_stopped_twice_in_the_same_flight(self):
        """接着做以后又停了：早先飞完的那张不能再飞一遍；一段都没飞就又停的，还从原来那一段接。"""
        self.begin(RUN)
        self.go(12, maps=("xysg", "fls"), seg=4)
        self.end("help:hungry", maps=("xysg", "fls"), seg=4)
        self.run.go_on()
        self.go()
        self.end("help:hungry")
        self.run.go_on()
        self.go(5, maps=("fls",), seg=6)
        self.end("help:hungry", maps=("fls",), seg=6)
        self.run.go_on()
        self.go()
        self.assertEqual([kinds.Rest(), kinds.Rest(("fls",), 4), kinds.Rest(("fls",), 4), kinds.Rest(("fls",), 6)], [one[2] for one in self.starts])

    def test_four_o_clock_passed_while_it_waited(self):
        """停着等他的时候过了凌晨 4 点：昨天飞过的今天不算数，从头跑。"""
        rest = kinds.rest_of(Item(RUN), facts(maps=("xysg", "fls"), seg=4))
        with patch.object(actions, "fly_maps", return_value="") as fly:
            kinds._run(Item(RUN), Plan(), rest, None)
            kinds._run(Item(RUN), Plan(), replace(rest, day="2026-01-01"), None)
        self.assertEqual([((BOTH, ("fls",), 4, None),), ((BOTH, (), 1, None),)], [tuple(call[:1]) for call in fly.call_args_list])
        self.assertEqual(kinds.Rest(), kinds.rest_of(Item(RUN), facts(), old=replace(rest, day="2026-01-01")))

    def test_signed_in_elsewhere_and_he_says_go_on(self):
        """号在别处登录了，他弄好以后点「接着做」：和首页亲手点开始一样放行。软件自己开始下一样的照旧拦着。"""
        self.begin(RUN, EGG)
        self.go()
        self.end("help:kicked")
        self.lacks = kinds.Trouble("out", "先在首页亲手点一次开始。"),
        self.run.go_on()
        self.assertEqual("doing", self.beat())
        self.beat(1, phase="run")
        self.end()
        self.beat(5)
        self.assertEqual(("stuck", 2), (self.run.state, len(self.starts)))
        self.setUp()                                                           # 接着做的那一样没有要做的了，放行不能落到下一样头上
        self.begin(CHEST, EGG)
        self.go()
        self.end("help:kicked")
        self.lacks, self.why = (kinds.Trouble("out", "先在首页亲手点一次开始。"),), "nothing"
        self.run.go_on()
        self.beat()
        self.beat(5)
        self.assertEqual(("stuck", [(CHEST, "done")], 2), (self.run.state, self.did(), len(self.starts)))

    def test_skips_the_one_it_is_doing(self):
        self.begin(RUN, EGG)
        self.go()
        self.run.skip()
        self.assertEqual("doing", self.beat(1, phase="stopping"))
        self.assertFalse(self.run.look(self.f).presses[0].on, "正在收尾，不能再跳一次")
        self.end("stopped")
        self.assertEqual([(RUN, "skipped")], self.did())
        self.go()
        self.assertEqual(EGG, self.starts[-1][0])

    @OLD
    def test_skips_the_one_it_is_stuck_on(self):
        self.begin(RUN, EGG)
        self.go()
        self.end("help:hungry")
        self.run.skip()
        self.go()
        self.assertEqual(([(RUN, "skipped")], EGG), (self.did(), self.starts[-1][0]))

    def test_his_stop_ends_all_of_it(self):
        self.begin(RUN, EGG, off=True, off_anyway=True)
        self.go(5, found=1)
        self.clock += 1
        actions.stop_all()
        self.assertEqual("doing", self.beat(1, phase="stopping", found=1))
        self.end("stopped")
        self.assertEqual(("over", [(RUN, "halted")]), (self.run.state, self.did()))
        for _ in range(10):
            self.beat(600)
        self.off.assert_not_called()
        self.assertEqual("stopped", self.run.report.how)
        self.assertEqual(1, self.run.report.found)

    def test_his_stop_between_two(self):
        self.begin(RUN, EGG)
        self.go()
        self.end()
        self.clock += 1
        actions.stop_all()
        self.beat()
        self.assertEqual(("over", 1), (self.run.state, len(self.starts)))

    def test_giving_up_with_the_button(self):
        self.begin(RUN, EGG)
        self.go()
        with patch.object(actions, "press_stop", side_effect=lambda: None) as stop:            # 反复打奇波正在收尾的，再叫一次什么都不做
            self.run.cancel()
            stop.assert_called_once_with()
        self.end("stopped")
        self.assertEqual("over", self.run.state)

    def test_backed_out_while_it_counted(self):
        """用自己的桌面，数 5 秒的时候点了「算了」：是他叫停的，不能接着做下一样。"""
        self.begin(RUN, EGG)
        self.beat()
        self.beat(1, phase="count")
        actions._run.backed_out = self.clock
        self.beat(1, phase="idle")
        self.assertEqual("over", self.run.state)

    def test_what_the_last_one_said_is_not_about_this_one(self):
        """用自己的桌面，每一样开始以前数 5 秒：那时候状态机手里还是上一样的「跑完了」，不能当成这一样也做完了。"""
        self.begin(RUN, EGG, CHEST)
        self.go()
        self.end()
        self.beat(5)
        self.assertEqual(2, len(self.starts))
        self.beat(1, phase="count", ending="done")
        self.beat(1, phase="idle", ending="done")
        self.assertEqual(("doing", [(RUN, "done")]), (self.run.state, self.did()))
        self.beat(1, phase="boot")
        self.end("help:portal")
        self.assertEqual([(RUN, "done"), (EGG, "failed")], self.did())

    @OLD
    def test_nobody_for_half_an_hour(self):
        """暂停太久没人理，软件自己停的：不是他按的停止，停下来等他。"""
        self.begin(RUN, EGG)
        self.go()
        self.clock += 1800
        actions.stop_all()
        actions.nobody_came()
        self.end("stopped")
        self.assertEqual("stuck", self.run.state)

    @OLD
    def test_never_began(self):
        self.begin(RUN, EGG)
        self.beat()
        self.beat(chain_run.BEGIN_S + 1)
        self.assertEqual([(RUN, "failed")], self.did())

    def test_nothing_left_to_do_is_not_a_failure(self):
        self.why = "nothing"
        self.begin(CHEST, EGG)
        for _ in range(10):
            self.beat(2)
        self.assertEqual([(CHEST, "done"), (EGG, "done")], self.did())

    def test_not_ready_yet_tries_again(self):
        self.why = "wait"
        self.begin(EGG)
        self.beat(1)
        self.beat(3)
        self.assertEqual(("gap", 2), (self.run.state, len(self.starts)))
        self.why = ""
        self.go()
        self.end()
        self.assertEqual([(EGG, "done")], self.did())

    @OLD
    def test_not_ready_for_too_long(self):
        self.why = "busy"
        self.begin(EGG)
        for _ in range(100):
            self.beat(3)
        self.assertEqual("stuck", self.run.state)

    def test_a_bad_order_says_so_and_goes_on(self):
        self.why = ValueError("没有能去打的地方。嘟噜：新芽山谷没有")
        self.begin(HUNT, RUN)
        self.beat()
        self.why = ""
        self.go()
        self.assertEqual("没有能去打的地方。嘟噜：新芽山谷没有", self.run.rows[0].why)

    @OLD
    def test_only_this_one_lacks_something(self):
        """差的只是这一样自己的：写清楚，做下一样。整张都要的：停着等他。"""
        self.begin(EGG, RUN)
        self.lacks = kinds.Trouble("nod", "第一次让软件做这个，要你先点头。", None, 0),
        self.beat()
        self.assertEqual([(EGG, "failed")], self.did())
        self.lacks = kinds.Trouble("open", "先自己打开游戏。"),
        self.beat(5)
        self.assertEqual("stuck", self.run.state)

    @OLD
    def test_the_one_he_has_not_judged_yet_is_passed_over(self):
        """外服先试过一个、他还没说做对没有的：跳过，写清楚，不算没做成。后面的照做，不会凑成「连着两样」停下来等。"""
        self.begin(Item(EGG, "新芽山谷"), Item(EGG, "弗利斯城邦"), CHEST, RUN)
        self.go()
        self.end()
        self.lacks = TRIED
        self.beat(5)
        self.lacks = ()
        self.go()
        self.end("help:portal")
        self.go()
        self.end()
        self.assertEqual([(EGG, "done"), (EGG, "skipped"), (CHEST, "failed"), (RUN, "done")], self.did())
        self.assertEqual("over", self.run.state)
        self.assertEqual("先试的那一个做对了没有，你还没说", self.run.rows[1].why)

    @OLD
    def test_passing_one_over_proves_nothing(self):
        """跳过先试过的那一样，碰都没碰，看不出游戏跑不跑得了：前后两样都没做成，照样算连着两样，停下来等他。"""
        self.begin(Item(RUN, "新芽山谷"), EGG, Item(RUN, "弗利斯城邦"), CHEST)
        self.go()
        self.end("help:portal")
        self.lacks = TRIED
        self.beat(5)
        self.lacks = ()
        self.go()
        self.end("help:portal")
        self.assertEqual([(RUN, "failed"), (EGG, "skipped"), (RUN, "failed")], self.did())
        self.assertEqual("stuck", self.run.state)
        self.assertIn("连着两样", self.run.look(self.f).line)

    def test_asks_about_the_trials_when_all_is_done(self):
        """先试过的，做着的时候不问；全做完了在小结里请他去说，点一下就到。没试过的一个字都不提。"""
        for tried in ((), (EGG,), (EGG, CHEST)):
            with self.subTest(tried=tried), patch.object(actions, "doubt", lambda job: ("问他", "zh-TW") if job in tried else ()):
                self.run = Runner(clock=lambda: self.clock, now=lambda: NOW + timedelta(seconds=self.clock - 1000))
                self.begin(EGG, CHEST, RUN)
                for _ in range(3):
                    self.go()
                    self.assertNotIn("做对了没有", self.run.look(self.f).line)
                    self.end()
                now = self.run.look(self.f)
                self.assertEqual("over", now.state)
                self.assertEqual(bool(tried), "做对了没有" in now.line)
                self.assertEqual(["say_right"] * bool(tried) + ["chain_ok"], [one.do for one in now.presses])
                self.assertEqual(("做对了没有" in self.host.told[-1][0], self.host.told[-1][1]), (bool(tried), "say_right" if tried else "see_chain"))

    def test_awake_only_while_it_matters(self):
        self.begin(RUN)
        self.awake.assert_called_once_with(True)
        self.go()
        self.end()
        self.assertEqual([True, False], [call.args[0] for call in self.awake.call_args_list])

    def test_a_new_kind_is_one_row(self):
        """登记表里加一条，别处一行都不用动。"""
        new = kinds.Kind("run", self._begin("新的"), lambda item, f: (), lambda item, f, fresh: 7, lambda f: "新的做好了")
        with patch.dict(kinds.KINDS, {"new": replace(new, id="new")}), patch.dict("src.ui.texts.TEXTS", {"chain.kind_new": "新的一样"}):
            self.assertIn("new", kinds.known())
            self.assertEqual(Plan("", (Item("new"),)), Plan.of(Plan("", (Item("new"),)).row(), kinds.known()))
            self.begin(Item("new"))
            self.go()
            self.end()
            self.assertEqual("新的做好了", self.run.rows[0].why)


class Special(Walk):
    """没人在的时候碰到特殊奇波。绝不打它是流程自己管的，这里只看怎么答。"""

    def setUp(self):
        super().setUp()
        self.replies = []
        self.loop = NS(question=None, _answer=None, run={"special": None}, port=NS(order=NS(anyway=True)))
        self.enterContext(patch.object(actions, "hunting", lambda: self.loop))
        self.enterContext(patch.object(actions, "answer_hunt", side_effect=self.reply))

    def reply(self, key, pick):
        self.replies.append((key, pick))
        self.loop.question = None
        return True

    def ask(self, key, *options, text="问一句。后面还有", old=None):
        self.loop.question = NS(key=key, text=text, options=options)
        self.loop.run["special"] = {"old": old} if old is not None else self.loop.run["special"]

    YOURS = "yours", "抓到了", "没抓到", "先不管它"

    def test_marks_it_and_goes_to_the_next(self):
        self.begin(HUNT, RUN, special=NEXT)
        self.go()
        self.ask(*self.YOURS, old=False)
        self.beat()
        self.assertEqual([("yours", "先不管它")], self.replies)
        self.stop.assert_not_called()
        self.beat()
        self.stop.assert_not_called()                          # 流程还没放手，等它
        self.loop.run["special"] = None
        self.beat()
        self.stop.assert_called_once()
        self.end("stopped", hunt=Hunting(kills=30), told="碰到一只")
        self.assertEqual([(HUNT, "done")], self.did())
        self.assertIn("记下位置了", self.run.rows[0].why)
        self.go()
        self.assertEqual(RUN, self.starts[-1][0])

    def test_marks_it_and_keeps_hunting(self):
        self.begin(HUNT, special=ON)
        self.go()
        for _ in range(3):
            self.ask(*self.YOURS, old=False)
            self.beat()
            self.loop.run["special"] = None
            self.beat()
        self.assertEqual(3, len(self.replies))
        self.stop.assert_not_called()

    def test_one_marked_earlier_does_not_end_it(self):
        """前面跑图刚标下来的那只，不算碰到新的。"""
        self.begin(HUNT)
        self.go()
        self.ask(*self.YOURS, old=True)
        self.beat()
        self.loop.run["special"] = None
        self.beat()
        self.assertEqual([("yours", "先不管它")], self.replies)
        self.stop.assert_not_called()

    def test_waits_for_him_if_he_said_so(self):
        self.begin(HUNT, special=WAIT)
        self.go()
        self.ask(*self.YOURS, old=False)
        for _ in range(30):
            self.beat(600)
        self.assertEqual([], self.replies)
        self.assertFalse(hunting.answers)

    @OLD
    def test_never_guesses_a_question_it_does_not_know(self):
        self.begin(HUNT, RUN)
        self.go()
        self.ask("there", "还在", "不见了", text="它还在吗？")
        self.beat()
        self.assertEqual([], self.replies)
        self.stop.assert_called_once()
        self.end("stopped")
        self.assertEqual([(HUNT, "failed")], self.did())

    def test_the_ones_the_loop_answers_itself(self):
        self.begin(HUNT)
        self.go()
        self.ask("sweep", "先去扫图", "不扫了，直接刷")
        self.beat()
        self.stop.assert_not_called()
        self.assertEqual([], self.replies)

    def test_puts_the_level_back_afterwards(self):
        self.begin(HUNT)
        self.go()
        self.ask("keep", "先不调，我自己处理", "调回去")
        self.beat()
        self.assertEqual([("keep", "调回去")], self.replies)

    def test_when_he_stopped_it_he_answers(self):
        self.begin(HUNT)
        self.go()
        self.clock += 1
        actions.stop_all()
        self.ask("keep", "先不调，我自己处理", "调回去")
        self.beat(1, phase="run")
        self.assertEqual(([], set()), (self.replies, hunting.answers))

    def test_answers_are_word_for_word(self):
        """流程那边改了选项的字，这里要跟着改：对不上就一句都答不了。"""
        source = (ROOT / "src/kibo/hunt_loop.py").read_text(encoding="utf-8")
        for key, pick in chain_run.ANSWERS.items():
            with self.subTest(key):
                self.assertRegex(source, rf'(?s)_ask\("{key}",.{{0,700}}?"{re.escape(pick)}"')

    def test_answered_ones_do_not_count_as_waiting(self):
        """替他答着的不弹「停下来了，等你选一个」。"""
        self.begin(HUNT)
        self.go()
        self.ask(*self.YOURS)
        self.assertEqual((), hunting.asks(self.loop))
        hunting.answers.clear()
        self.assertEqual("yours", hunting.asks(self.loop)[0])

    @OLD
    def test_it_stopped_to_wait_and_nobody_came(self):
        self.begin(HUNT, RUN)
        self.go()
        held = dict(phase="pause", hunt=Hunting(held="血量低于 35%，先停下。补好血再点继续"))
        self.beat(1, **held)
        self.beat(chain_run.HELD_S - 5, **held)
        self.stop.assert_not_called()
        self.beat(10, **held)
        self.stop.assert_called_once()
        self.end("stopped")
        self.assertEqual("血量低于 35%，先停下", self.run.rows[0].why)

    def test_the_order_for_when_nobody_is_there(self):
        item = Item(HUNT, hours=3, order={"region": "xysg", "wants": [["500002", True]], "then": "stop", "raise_first": True})
        with patch("src.ui.panels.p_hunt._fair", return_value=True):
            for special, after, first in ((NEXT, "continue", False), (ON, "continue", False), (WAIT, "stop", True)):
                order = kinds.order_of(item, special)
                self.assertEqual((after, first, True, 3.), (order["after"], order["raise_first"], order["anyway"], order["hours"]))
                self.assertNotIn("special", order, "绝不替他用卡")
                self.assertIs(special == WAIT, order.get("waits", False), "说好等他来的才一直等")
            self.assertEqual(2.5, kinds.order_of(item, NEXT, kinds.Rest(minutes=30))["hours"])

    def test_the_level_he_picked_goes_along(self):
        """他在群落页选了打第几级，排进单子也照那一级：不写的话流程自己挑，选 4 的跑去打最低那级，选 1 的又可能替他往上调。"""
        from src.ui.panels import p_hunt
        made = lambda **more: p_hunt.Draft.of({"region": "xysg", "wants": [["500002", True]], **more})
        with patch("src.ui.panels.p_hunt._fair", return_value=True):
            ours = kinds.order_of(Item(HUNT, hours=3, order=made(low=4).row()), NEXT)
            self.assertEqual((4, False), (ours["low"], ours["past"]), "他没勾的就写没做完：不写的话流程自己猜，会飞到主线后面的空地方去")
            self.assertIsNone(kinds.order_of(Item(HUNT, hours=3, order=made(low=4, tiers=False).row()), NEXT)["low"])
            for item, live in (({"done": ["xysg"]}, {}), ({}, {"done": ["xysg"]})):
                self.assertTrue(kinds.order_of(Item(HUNT, hours=3, order=made(**item).row()), NEXT, live=made(**live))["past"])
            theirs = p_hunt.order_of(made(low=4), NS(of=lambda want: {"xysg": (1, {})}))
        self.assertEqual(set(theirs), set(ours), "群落页点开始时写的每一样，单子也要写")

    def test_the_team_switches_are_read_when_it_starts(self):
        """排进单子以后，他在群落页上把换编队关掉了：到点没人在旁边，不能还照排的时候换。只听关，不听开。"""
        from src.ui.panels.p_hunt import Draft
        made = lambda **more: Draft.of({"region": "xysg", "wants": [["500002", True]], **more})
        with patch("src.ui.panels.p_hunt._fair", return_value=True):
            for item, live, want in (({}, None, (True, True)), ({}, dict(dress=False), (False, False)), ({}, dict(squads=False), (True, False)),
                                     (dict(dress=False), {}, (False, False)), (dict(squads=False), {}, (True, False))):
                with self.subTest(item=item, live=live):
                    order = kinds.order_of(Item(HUNT, hours=3, order=made(**item).row()), NEXT, live=None if live is None else made(**live))
                    self.assertEqual(want, (order["dress"], order["squads"]))

    def test_a_team_left_changed_is_in_the_report(self):
        """换过的编队没还原：没人在旁边，弹出来的那句没人看见，单子的结果里得有。"""
        f = NS(hunt=NS(kills=41, tier=""), told="你按了停止。打了 41 只。编队没换回去（断线了），开跑前是：用的是「平时的」。下次开跑先替你换回去，等不及就自己换一下。")
        self.assertIn("编队没换回去（断线了），开跑前是：用的是「平时的」", kinds._hunt_told(f))
        self.assertIn("你按了停止", kinds._hunt_told(f))


class Off(Walk):
    def done(self, **more):
        self.begin(RUN, off=True, **more)
        self.go()
        self.end()
        return self

    def test_counts_two_minutes_then_leaves_in_order(self):
        self.done()
        self.assertEqual("count", self.run.state)
        self.assertEqual("done", self.host.kept["chain_last"]["how"], "先存好小结")
        self.assertTrue(self.host.saves)
        self.assertEqual([("2 分钟后关机，点这里取消", "chain_stay")], self.host.told)
        self.beat(119)
        self.assertEqual(("count", 2), (self.run.state, len(self.host.told)), "快到了再说一次")
        self.close.assert_not_called()
        self.beat(1)
        self.assertEqual("settle", self.run.state)
        self.beat(1)
        self.assertEqual("closing", self.run.state)
        self.close.assert_called_once()
        self.off.assert_not_called()
        self.beat(1)
        self.off.assert_called_once_with()
        self.assertEqual(("off", 1), (self.run.state, self.host.left))
        for _ in range(5):
            self.beat(60)
        self.off.assert_called_once_with()

    def test_not_ticked_not_off(self):
        self.begin(RUN)
        self.go()
        self.end()
        for _ in range(50):
            self.beat(60)
        self.off.assert_not_called()

    def test_waits_for_what_is_being_sent_but_not_for_ever(self):
        self.host.settled = False
        self.done()
        self.beat(120)
        self.beat(chain_run.SETTLE_S - 1)
        self.assertEqual("settle", self.run.state)
        self.beat(2)
        self.assertEqual("closing", self.run.state)

    def test_waits_for_the_game_but_not_for_ever(self):
        self.gone.return_value = False
        self.done()
        self.beat(120)
        self.beat(1)
        self.beat(chain_run.CLOSE_S - 2)
        self.off.assert_not_called()
        self.beat(3)
        self.off.assert_called_once_with()

    def test_a_press_keeps_it_on(self):
        for seconds in (0, 119, 121, 122):
            with self.subTest(seconds):
                self.setUp()
                self.gone.return_value = self.host.settled = False
                self.done()
                for _ in range(seconds):
                    self.beat(1)
                self.assertIn(self.run.state, chain_run.LEAVING)
                self.run.keep_on()
                for _ in range(300):
                    self.beat(1)
                self.assertEqual("over", self.run.state)
                self.off.assert_not_called()
                self.doCleanups()

    def test_the_stop_key_and_starting_something_keep_it_on(self):
        self.done()
        self.clock += 1
        actions.stop_all()
        self.assertEqual("over", self.beat())
        self.run.ok()
        self.done()
        self.assertEqual("over", self.beat(1, phase="run"))
        self.off.assert_not_called()

    def test_anything_he_starts_keeps_it_on(self):
        """倒数到哪一步都算：去看家园仓库、别的程序占着，都是人就在电脑前。软件自己交代的那几件不算。"""
        from src.ui.ui_state import Chore
        for state, seconds in (("count", 5), ("settle", 121), ("closing", 122)):
            for more, stays in ((dict(phase="run"), True), (dict(chore=Chore(1, "看一遍家园")), True), (dict(owner="别的程序"), True),
                                (dict(chore=Chore(1, "回到大世界", quiet=True)), False), (dict(chore=Chore(1, "看一遍家园", ok=True)), False)):
                with self.subTest(state, more=more):
                    self.setUp()
                    self.gone.return_value, self.host.settled = False, state == "closing"
                    self.done()
                    for _ in range(seconds):
                        self.beat(1)
                    self.assertEqual(state, self.run.state)
                    self.beat(1, **more)
                    self.assertEqual(stays, self.run.state == "over")
                    self.doCleanups()

    def test_the_two_ticks_are_for_once(self):
        """做完、停下、取消、错过了，存着的单子上关机的勾都去掉：不然几天以后随手点一次开始，人不在电脑就关了。"""
        from src.ui.panels.shell_chain import Chained
        self.done()
        self.assertEqual(1, self.host.once)
        self.run.keep_on()
        self.run.ok()
        self.begin(RUN, at="04:05", off=True)
        self.run.cancel()
        self.assertEqual(3, self.host.once)
        kept = {"chain": Plan("", (Item(RUN),), off=True, off_anyway=True).row(), "别的": 1}
        shell = NS(prefs=NS(data=kept, put=lambda **more: kept.update(more)))
        Chained.chain_once(shell)
        self.assertEqual(Plan("", (Item(RUN),)).row(), kept["chain"])
        Chained.chain_once(NS(prefs=NS(data={}, put=None)))

    @OLD
    def test_a_hunt_that_did_nothing_is_not_done(self):
        """反复打奇波自己停的，流程一律说做完了。没打满时长的，不能照「做成了」去关机。打倒过几只的也一样（主人 2027-01-01：都做完就是都做完）。"""
        from src.kibo import hunt_loop
        import inspect
        self.assertIn(chain_run.FULL_TIME, inspect.getsource(hunt_loop.HuntLoop._p_travel))
        for before, after, told, how, state in ((0, 0, "读不出现在是哪一档", "failed", "over"), (30, 30, "连续 3 处都没打成", "failed", "over"), (0, 5, "连续 3 处都没打成", "failed", "over"),
                                                (0, 0, "到了你设的时长，打了 3 小时", "done", "count")):
            with self.subTest(told, before=before, after=after):
                self.setUp()
                hunt = lambda kills: Hunting(kills=kills)
                self.begin(HUNT, off=True)
                self.go(3, hunt=hunt(before))
                self.beat(1, phase="run", hunt=hunt(after))
                self.end(hunt=hunt(after), told=told)
                self.assertEqual(([(HUNT, how)], state), (self.did(), self.run.state))
                self.doCleanups()

    def test_stuck_half_way_stays_on(self):
        self.begin(RUN, EGG, off=True)
        self.go()
        self.end("help:kicked")
        now = self.run.look(self.f)
        self.assertEqual(("stuck", ["stuck", "next"]), (now.state, [row.state for row in now.rows]))
        for _ in range(100):
            self.beat(60)
        self.assertEqual(("stuck", now, []), (self.run.state, self.run.look(self.f), self.host.told), "首页和状态机自己说过了，单子不再弹")
        self.off.assert_not_called()

    def test_signed_in_elsewhere_stays_on_even_then(self):
        """勾了「没做完也关」也不关：那边有人在玩（以前勾了「出错了也关机」马上就关，2027-01-01 改的）。"""
        self.begin(RUN, EGG, off=True, off_anyway=True)
        self.go()
        self.end("help:kicked")
        for _ in range(100):
            self.assertEqual("stuck", self.beat(60))
        line = self.run.look(self.f).line
        self.assertIn("这个号在别的设备上登录了", line)
        self.assertIn("没有关机", line)
        self.off.assert_not_called()

    @OLD
    def test_nothing_worked_stays_on(self):
        self.begin(RUN, off=True)
        self.go()
        self.end("help:portal")
        self.assertEqual("over", self.run.state)
        self.assertIn("没有关机", self.run.look(self.f).line)

    @OLD
    def test_nothing_worked_and_off_anyway(self):
        self.begin(RUN, off=True, off_anyway=True)
        self.go()
        self.end("help:portal")
        self.assertEqual(("count", "stuck"), (self.run.state, self.host.kept["chain_last"]["how"]))
        self.assertIn(self.run.rows[0].why, self.run.look(self.f).line)
        self.begin_again()
        self.begin(RUN, off=True, off_anyway=True)
        self.go()
        self.run.skip()
        self.end("stopped")
        self.assertEqual("over", self.run.state, "他自己跳过的不是出错")

    def begin_again(self):
        self.run.keep_on()
        self.run.ok()
        self.host.told.clear()

    @OLD
    def test_these_are_not_errors(self):
        """勾了「没做完也关」，这几种也不关：照他选的停下来等他的，和有人正用着软件的。"""
        for ending in ("found", "taken"):
            with self.subTest(ending):
                self.begin(RUN, special=WAIT, off=True, off_anyway=True)
                self.go()
                self.end(ending)
                self.waits()
                self.run.cancel()
                self.begin_again()
        for key in ("busy", "owner"):
            with self.subTest("到点的时候", key=key):
                self.begin(RUN, at="04:05", off=True, off_anyway=True)
                self.lacks = kinds.Trouble(key, "正忙着"),
                self.beat(self.run.alarm.due - self.clock + 1)
                self.beat(chain.LATE_S + 1)
                self.lacks = ()
                self.waits()
                self.run.cancel()
                self.begin_again()
        self.begin(RUN, off=True, off_anyway=True)
        for _ in range(100):
            self.beat(2, phase="run")
        self.waits()                                           # 他趁这会儿自己开了别的
        self.off.assert_not_called()

    def waits(self):
        """停着，过多久都是那样：不关机，写的缘故不变，只弹过一次。"""
        self.assertEqual("stuck", self.run.state)
        before = self.run.look(self.f)
        for _ in range(30):
            self.assertEqual("stuck", self.beat(60))
        self.assertEqual(before, self.run.look(self.f))
        self.assertEqual(["see_chain"], [do for _text, do in self.host.told])

    def test_windows_would_not(self):
        self.off.return_value = "Windows 给的代码是 5"
        self.done()
        self.beat(120)
        self.beat(1)
        self.beat(1)
        self.assertEqual(("over", 0), (self.run.state, self.host.left))
        self.assertIn("代码是 5", self.run.look(self.f).line)

    def test_the_switch(self):
        with patch.object(chain, "OFF", False):
            self.begin(RUN, off=True, off_anyway=True)
        self.go()
        self.end()
        self.assertEqual("over", self.run.state)


class Reopened(Walk):
    def test_the_report_is_still_there(self):
        self.begin(RUN)
        self.go()
        self.end()
        again = Runner(clock=lambda: 5.)
        again.bring_back(self.host.kept["chain_last"], self.host.kept["chain_on"], self.host)
        self.assertEqual(("over", self.run.look(None)), (again.state, again.look(None)))
        again.ok()
        self.assertEqual(("idle", None), (again.state, self.host.kept["chain_last"]))

    def test_it_was_closed_in_the_middle(self):
        """软件关掉就作废，下次打开写一句，不接着做。"""
        self.begin(RUN, EGG, at="04:05")
        again = Runner(clock=lambda: 5.)
        again.bring_back(self.host.kept["chain_last"], self.host.kept["chain_on"], self.host)
        now = again.look(None)
        self.assertEqual("over", now.state)
        self.assertIn("没做完", now.title)
        self.assertIn(f"run·{BOTH}", now.line)
        again.beat(self.f)
        self.assertEqual([], self.starts)

    def test_a_new_window_does_not_break_it(self):
        """换语言会重建主窗口：正做着的接着做。"""
        self.begin(RUN)
        self.go()
        self.run.bring_back(None, self.host.kept["chain_on"], self.host)
        self.assertEqual("doing", self.run.state)

    def test_nothing_to_bring_back(self):
        for saved, left in ((None, None), ({"how": "坏的"}, None), (None, "坏的")):
            again = Runner()
            again.bring_back(saved, left, self.host)
            self.assertEqual("idle", again.state)


class Words(unittest.TestCase):
    def test_both_clocks_when_they_differ(self):
        when = datetime(2026, 12, 30, 4, 5, tzinfo=BEIJING)

        class There(datetime):
            def astimezone(self, tz=None):
                return datetime.astimezone(self, tz or timezone(timedelta(hours=-10)))
        there = There(2026, 12, 30, 4, 5, tzinfo=BEIJING)
        self.assertEqual("明天凌晨 4:05（你电脑上的 10:05）", chain_run.when_words(there, NOW))

        class Here(datetime):
            def astimezone(self, tz=None):
                return datetime.astimezone(self, tz or BEIJING)
        self.assertEqual("明天凌晨 4:05", chain_run.when_words(Here(2026, 12, 30, 4, 5, tzinfo=BEIJING), NOW))
        self.assertEqual("今天晚上 23:00", chain_run.when_words(Here(2026, 12, 29, 23, 0, tzinfo=BEIJING), NOW))
        self.assertTrue(chain_run.when_words(when, NOW).startswith("明天凌晨 4:05"))

    def test_how_long(self):
        self.assertEqual(["3 小时 12 分", "1 分", "2 小时", "1 分", "1 小时"], [chain_run.left_words(s) for s in (3 * 3600 + 12 * 60, 1, 7200, 60, 3599)])


if __name__ == "__main__":
    unittest.main()
