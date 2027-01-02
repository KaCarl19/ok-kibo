"""「挂机单子」一页和首页那一小块：排得动、差什么当场说、点一下就去补、不替人点头；字不切；外壳接得上。
钟、开始、关机都不是真的。"""
import os

os.environ["KIBO_NEVER_SHUT_DOWN"] = "1"

from dataclasses import replace
from datetime import datetime
from itertools import count
import types
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QAbstractButton, QApplication

from tests import _floating_env as env
from tests.test_home_panels import Board, clipped, inside, settle, space, words
from tests.test_hunt_panel import Prefs
from tests.test_shell import RISK, Shelled
from tests.test_ui_state import BOTH, facts
from tests.test_ui_texts import JARGON

load_tests = env.own_process(__name__)
WANTS = {"region": "xysg", "wants": [["500002", True]], "hours": 2}


class Page(Board):
    """那一页单独摆着。条件都齐：点过头、单子去得了、游戏设置对过了。"""

    def setUp(self):
        super().setUp()
        from src.kibo import chain, consent
        from src.ui import actions, chain_kinds, chain_run
        from src.ui.panels import p_chain, p_hunt
        self.chain, self.kinds, self.ui, self.consent, self.actions = chain, chain_kinds, p_chain, consent, actions
        self.prefs = Prefs(hunt=dict(WANTS))
        self.given, self.why, self.fit, self.asks = {actions.PICKING, actions.CHESTING, actions.HUNTING}, "", "", ((), "")
        self.task = types.SimpleNamespace(config={RISK: True}, first_run_alert=None)
        self.enterContext(patch.object(consent, "given", lambda *who: who in self.given))
        self.enterContext(patch.object(actions, "nod", self.nod))
        self.enterContext(patch.object(actions, "_task", lambda *_a: self.task))
        self.enterContext(patch.object(actions, "refusal", lambda: self.why))
        self.enterContext(patch.object(actions, "to_ask", lambda own=True: self.asks))
        self.enterContext(patch.object(actions, "newcomer", lambda job: ()))
        self.enterContext(patch.object(actions, "doubt", lambda job: ()))
        self.enterContext(patch.object(actions, "fights", lambda: True))
        self.enterContext(patch.object(chain_kinds.FITS, "ask", lambda item: self.fit))
        self.enterContext(patch.object(chain_kinds, "files", lambda: {"stamp": (), "grounds": {}}))
        self.enterContext(patch.object(p_hunt, "unfit", lambda _catches: ("", False)))
        self.enterContext(patch.object(p_hunt, "_fair", lambda code: True))
        self.enterContext(patch.object(p_chain.ChainPanel, "mode", lambda _self: types.SimpleNamespace(prefs=self.prefs, advanced=False)))
        self.panel = self.put(p_chain.ChainPanel(), 640, 640)
        self.now, self.f = chain_run.Now(), facts(choice=BOTH)
        self.look()

    def nod(self, kind, who=""):
        self.given.add((kind, who))
        return True

    def look(self, **more):
        self.f = replace(self.f, **more)
        self.panel._drawn = None
        self.feed(self.panel, self.f, chain=self.now)

    def kept(self):
        return self.chain.Plan.of(self.prefs.data.get("chain"), self.kinds.known())

    def items(self):
        return [(one.kind, one.map) for one in self.kept().items]

    def lacks(self):
        return [one.words.text() for one in self.panel.lacks if one.isVisible()]


class Making(Page):
    def test_starts_empty_and_says_so(self):
        self.assertTrue(self.panel.empty.isVisible())
        self.assertFalse(self.panel.go.isEnabled())
        self.assertEqual(["先加一样要做的。"], self.lacks())
        self.assertEqual("04:05", self.panel.plan.at, "默认北京 4:05")
        self.assertFalse(self.panel.off.isChecked())

    def test_puts_in_what_he_likes(self):
        for kind in ("run", "egg", "run"):
            self.panel.adds[kind].clicked.emit()
        self.assertEqual([("run", BOTH), ("egg", BOTH), ("run", BOTH)], self.items(), "同一样能加两次")
        self.panel.change(0, map="弗利斯城邦")
        self.panel.shift(2, 0)
        self.assertEqual([("run", BOTH), ("run", "弗利斯城邦"), ("egg", BOTH)], self.items())
        self.panel.rows[1].drop.clicked.emit()
        self.assertEqual([("run", BOTH), ("egg", BOTH)], self.items())
        self.look()
        self.assertEqual(2, sum(row.isVisible() for row in self.panel.rows))

    def test_only_what_works_can_be_added(self):
        from src.kibo import chest_book
        with patch.object(chest_book, "READY", False):
            self.look()
            self.assertFalse(self.panel.adds["chest"].isVisible())
        self.look()
        self.assertEqual({"run", "egg", "chest", "hunt"}, set(self.panel.adds))

    def test_drags_to_another_place(self):
        for kind in ("run", "egg", "chest"):
            self.panel.add(kind)
        self.look()
        first, last = self.panel.rows[0], self.panel.rows[2]
        grip = first.grip

        def held(kind, spot, buttons=Qt.MouseButton.LeftButton):
            at = QPointF(spot)
            QApplication.sendEvent(grip, QMouseEvent(kind, QPointF(grip.mapFromGlobal(spot)), at, Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))
            settle()
        held(QEvent.Type.MouseButtonPress, grip.mapToGlobal(QPoint(5, 5)))
        self.assertTrue(first.property("held"))
        held(QEvent.Type.MouseMove, self.panel.rows[1].mapToGlobal(QPoint(5, 5)))
        held(QEvent.Type.MouseMove, last.mapToGlobal(QPoint(5, 10)))
        self.assertTrue(last.property("held"), "按住的是哪一样，亮的就是哪一行")
        held(QEvent.Type.MouseButtonRelease, last.mapToGlobal(QPoint(5, 10)), Qt.MouseButton.NoButton)
        self.assertEqual(["egg", "chest", "run"], [kind for kind, _map in self.items()])
        self.assertFalse(any(row.property("held") for row in self.panel.rows))
        held(QEvent.Type.MouseMove, first.mapToGlobal(QPoint(5, 5)), Qt.MouseButton.NoButton)
        self.assertEqual("egg", self.items()[0][0], "松开以后就不跟着走了")

    def test_ready_made_ones(self):
        self.panel.presets["night"].clicked.emit()
        plan = self.kept()
        self.assertEqual(("04:05", ["run", "egg", "chest", "hunt"], True, False), (plan.at, [one.kind for one in plan.items], plan.off, plan.off_anyway))
        self.assertEqual([["500002", True]], plan.items[-1].order["wants"], "抄的是「反复打奇波」那一页现在的单子")
        self.look()
        self.assertTrue(self.panel.off.isChecked())
        self.assertTrue(self.panel.go.isEnabled(), self.lacks())
        self.panel.presets["today"].clicked.emit()
        self.assertEqual(("", False), (self.kept().at, self.kept().off))

    def test_the_hunt_keeps_its_own_order(self):
        """那一页后来改了，单子上的照旧，点一下才换。"""
        self.panel.add("hunt")
        self.look()
        self.assertFalse(self.panel.rows[0].copy.isVisible())
        self.prefs.data["hunt"] = {**WANTS, "region": "fls"}
        self.look()
        self.assertEqual("xysg", self.kept().items[0].order["region"])
        self.assertTrue(self.panel.rows[0].copy.isVisible())
        self.panel.rows[0].copy.clicked.emit()
        self.assertEqual("fls", self.kept().items[0].order["region"])

    def test_time(self):
        self.panel.hour.setCurrentIndex(23)
        self.panel.minute.setCurrentIndex(6)
        self.panel._set_time()
        self.look()
        self.assertEqual("23:30", self.kept().at)
        self.assertIn("23:30", self.panel.when_note.text())
        self.panel.four.clicked.emit()
        self.assertEqual("04:05", self.kept().at)
        space(self.panel.when.item("now"))
        self.look()
        self.assertEqual(("", False), (self.kept().at, self.panel.hour.isVisible()))
        self.assertEqual("现在就开始", self.panel.go.press.text)

    def test_off_anyway_needs_off(self):
        self.panel.add("run")
        self.look()
        self.assertFalse(self.panel.off_any.isVisible())
        space(self.panel.off)
        self.look()
        self.assertTrue(self.panel.off_any.isVisible())
        space(self.panel.off_any)
        self.assertEqual((True, True), (self.kept().off, self.kept().off_anyway))
        space(self.panel.off)
        self.assertEqual((False, False), (self.kept().off, self.kept().off_anyway))

    def test_the_switch_hides_both(self):
        with patch.object(self.chain, "OFF", False):
            self.look()
            self.assertFalse(self.panel.offs.isVisible())

    def test_hands_the_whole_plan_over(self):
        self.panel.add("run")
        self.look()
        self.panel.go.clicked.emit()
        self.assertEqual([], self.did(), "字刚换过的那一会儿点了不算")
        with patch.object(self.actions, "_now", lambda: float("inf")):
            self.panel.go.clicked.emit()
        self.assertEqual([("chain_set", self.kept())], self.did())


    def test_a_wide_window_does_not_stretch_it(self):
        from src.ui.panels.p_chain import WIDE
        self.panel.use("night")
        for wide, most in ((1500, WIDE), (440, 440)):
            self.panel.setGeometry(0, 0, wide, 900)
            self.look()
            for one in (self.panel.go, *(row for row in self.panel.rows if row.isVisible())):
                right = one.mapTo(self.panel, one.rect().topRight()).x()
                self.assertTrue(most - 60 < right < most, (wide, right))


class Around(Page):
    """一直循环到几号几点。"""

    def test_only_once_unless_he_picks(self):
        self.panel.add("run")
        self.look()
        self.assertEqual(("once", "", False), (self.panel.laps.current_key(), self.kept().until, self.panel.day.isVisible()))
        self.assertIn("只做这一次", self.panel.foot.text())
        space(self.panel.laps.item("until"))
        self.look()
        days = (self.kept().ends.date() - datetime.now(self.kept().ends.tzinfo).date()).days
        self.assertEqual((3, 4, True), (days, self.kept().ends.hour, self.panel.day.isVisible()))
        self.assertNotIn("只做这一次", self.panel.foot.text())
        self.assertIn("一天只做一回", self.panel.until_note.text())
        self.assertRegex(self.panel.day.currentText(), r"^\d+ 月 \d+ 日 周.$")
        self.assertGreater(self.panel.day.width(), self.panel.day.fontMetrics().horizontalAdvance(self.panel.day.currentText()), "写得下")
        self.panel.day.setCurrentIndex(1)
        self.panel.until_hour.setCurrentIndex(9)
        self.panel.until_minute.setCurrentIndex(6)
        self.panel._set_until()
        self.look()
        self.assertTrue(self.kept().until.endswith("09:30"))
        self.assertIn("到了你定的时间，收好尾才关", self.panel.off_note.text())
        self.assertTrue(self.panel.go.isEnabled(), self.lacks())
        self.panel.use("today")
        self.assertEqual("", self.kept().until, "现成的几张都只做一遍")

    def test_a_time_that_does_not_fit(self):
        self.panel.add("run")
        for until, words in (("2026-01-01 04:00", "已经过了"), ("2099-01-01 04:00", "最多选到 7 天")):
            self.panel.keep(until=until)
            self.look()
            self.assertTrue(any(words in one for one in self.lacks()), self.lacks())
            self.assertFalse(self.panel.go.isEnabled())


class Cards(Page):
    """自动抓：默认不抓；选了的，定下来以前摊开清单，点了同意才算。"""

    def setUp(self):
        super().setUp()
        from src.kibo import capture_plan
        self.enterContext(patch.object(capture_plan, "faces", return_value={}))
        self.enterContext(patch.object(self.actions, "_now", count(0., 10.).__next__))          # 点一下隔一阵，不等字定下来
        for kind in ("run", "egg", "hunt"):
            self.panel.add(kind)
        self.look()

    def pick(self):
        space(self.panel.catch.item("catch"))
        self.look()

    def test_not_unless_he_picks_it(self):
        self.assertEqual(("mark", self.chain.ON, False), (self.panel.catch.current_key(), self.kept().special, self.panel.cards.isVisible()))
        self.panel.go.clicked.emit()
        self.assertEqual([("chain_set", self.kept())], self.did(), "不抓的不多问一句")

    def test_what_is_on_the_page(self):
        self.pick()
        self.assertEqual((self.chain.CATCH, True, False), (self.kept().special, self.panel.cards.isVisible(), self.panel.special_row.isVisible()))
        names = [self.panel.cap.itemText(i) for i in range(self.panel.cap.count())]
        self.assertEqual(["白卡", "绿卡", "蓝卡", "紫卡", "金卡"], names, "没有幻彩卡")
        self.assertIn("捡蛋的时候碰到的只记下位置", self.panel.cards_note.text())
        self.assertNotIn("地形", self.panel.cards_note.text())
        with patch.object(self.kinds, "files", lambda: {"stamp": (), "grounds": {"fls": "none"}}):
            self.look()
            self.assertIn("弗利斯城邦没有地形数据，那张图只记不抓", self.panel.cards_note.text())
        self.panel.keep(cap=4, each=2, total=9)
        self.look()
        self.assertEqual((4, 2, 9), (self.panel.cap.currentIndex(), self.panel.each.value(), self.panel.total.value()))

    def test_he_has_to_say_yes(self):
        self.pick()
        self.panel.keep(each=2, total=9)
        self.look()
        self.panel.go.clicked.emit()
        self.assertEqual([], self.did())
        text = self.panel.question.text.text()
        for words in ("跑图、反复打奇波", "捡蛋的时候碰到的，只记下位置", "每只最多 2 张，整张单子一共最多 9 张", "幻彩卡不会用", "普通的一张都不投"):
            self.assertIn(words, text)
        with patch("src.kibo.list_cards.give", side_effect=AssertionError("页面自己不许点头")):
            self.panel.question.yes.clicked.emit()
        (do, (plan, listed)), = self.did()
        self.assertEqual(("chain_set", self.kept(), 9, ""), (do, plan, listed.total, listed.id))

    def test_he_says_no_or_only_remember(self):
        self.pick()
        self.panel.go.clicked.emit()
        self.panel.question.no.clicked.emit()
        self.assertEqual([], self.did())
        self.panel.go.clicked.emit()
        self.panel.question.other.clicked.emit()
        self.assertEqual([("chain_set", replace(self.kept(), special=self.chain.ON))], self.did())

    def test_no_list_no_start(self):
        """列不出清单（没有卡面图样）：写明为什么，什么都没定。"""
        from src.kibo import capture_plan
        self.pick()
        with patch.object(capture_plan, "faces", return_value=None):
            self.panel.go.clicked.emit()
        self.assertEqual([], self.did())
        self.assertIn("分不清哪张是幻彩卡", self.panel.foot.text())
        self.assertTrue(self.panel.question.isHidden())

    def test_nothing_on_the_list_catches(self):
        self.panel.keep(items=self.kept().items[1:2])
        self.pick()
        self.assertTrue(any("没有会去抓的" in one for one in self.lacks()))
        self.assertFalse(self.panel.go.isEnabled())

    def test_abroad_or_switched_off_it_is_gone(self):
        from src.kibo import list_cards
        self.pick()
        for how in (patch.object(list_cards, "READY", False), patch("src.kibo.game_launcher.playing", return_value="ja")):
            with how:
                self.look()
                self.assertEqual((False, False, self.chain.ON), (self.panel.catch_row.isVisible(), self.panel.cards.isVisible(), self.panel.plan.special))
                self.panel.go.clicked.emit()
                (_do, plan), = self.did()
                self.assertEqual(self.chain.ON, plan.special, "存着选过的也不算")
                self.asked.clear()


class Past(Page):
    def test_the_last_one_can_be_read_again(self):
        from src.kibo.chain import Done, Report
        rows = Done("run", "跑图：两张都跑", "done", "", 47, 2, 1, "2026-12-30 04:05", (("caught", "多半是加多利", "甲", "a"), ("left", "", "新芽山谷，唤雷遗迹传送点东边 120 米", "b")), 2), Done("hunt", "反复打奇波", "done", "打了 9 只", 60, 0, 2, "2026-12-30 05:00")
        self.assertFalse(self.panel.past_link.isVisible())
        self.prefs.data["chain_past"] = Report("done", "2026-12-30 04:05", "2026-12-31 08:40", rows).row()
        self.look()
        self.assertEqual((True, False), (self.panel.past_link.isVisible(), self.panel.past.isVisible()))
        self.panel.past_link.clicked.emit()
        self.look()
        said = "\n".join(words(self.panel.past))
        for one in ("第 2 遍 反复打奇波", "抓到 1 只", "用了 2 张卡", "还留在新芽山谷，唤雷遗迹传送点东边 120 米", "12 月 30 日"):
            self.assertIn(one, said)
        self.assertFalse(self.panel.past.foot.isVisible(), "看完的没有按钮")


class Lacks(Page):
    def setUp(self):
        super().setUp()
        self.panel.use("night")
        self.look()

    def test_nothing_is_missing(self):
        self.assertEqual(([], True), (self.lacks(), self.panel.go.isEnabled()))

    def test_every_one_says_what_and_where_to_go(self):
        from src.kibo import kicked
        from src.ui.desk import Desk
        for name, more, do in (("没勾风险", dict(risk=False), "show_risk"), ("停止键", dict(where="desk", hotkey_ok=False), "pick_hotkey"), ("游戏没开", dict(where="desk", link="none"), "look_game"),
                               ("后台没登录", dict(desk=Desk(on=True)), "see_desk"), ("没选在哪跑", dict(where=None), "go_home"), ("头一次", dict(ran_before=False, setup=frozenset()), "go_home"),
                               ("被顶下线", dict(out=kicked.Out(kicked.KICKED, "您的账号在其他地方登录")), "go_home")):
            with self.subTest(name):
                before = self.f
                self.look(**more)
                self.assertFalse(self.panel.go.isEnabled())
                shown = [one for one in self.panel.lacks if one.isVisible()]
                self.assertIn(do, [one.trouble.press.do for one in shown if one.trouble.press is not None])
                self.asked.clear()
                next(one for one in shown if one.trouble.press.do == do).go.clicked.emit()
                self.assertEqual([do], [press.do for press in self.asked])
                self.f = before

    def test_the_ones_on_trial_abroad(self):
        """外服：没人试过的请他先自己点一次；先试过一个、还没说做对没有的，请他先去说一声。两句不能混。"""
        self.panel.add("egg")
        for name, words, go in (("newcomer", "头一回要你在旁边看着", "see_block"), ("doubt", "做对了没有，你还没说", "say_right")):
            with self.subTest(name), patch.object(self.actions, name, lambda job: ("new_server", "ja:egg")):
                self.look()
                self.assertTrue(any(words in line for line in self.lacks()), self.lacks())
                self.assertEqual({go}, {one.trouble.press.do for one in self.panel.lacks if one.isVisible() and words in one.trouble.words})
                self.assertFalse(self.panel.go.isEnabled())
        self.look()
        self.assertEqual([], self.lacks())

    def test_login_only_matters_later(self):
        from src.ui.desk import Desk
        self.panel.keep(at="")
        self.look(desk=Desk(on=True))
        self.assertEqual([], self.lacks())

    def test_the_first_time_is_asked_right_here_and_never_for_him(self):
        self.given.clear()
        self.look()
        self.assertEqual(3, len(self.lacks()), self.lacks())
        self.assertTrue(self.lacks()[0].startswith("第 2 样"))
        self.assertTrue(self.panel.rows[1].property("bad"))
        self.panel.lacks[0].go.clicked.emit()
        settle()
        self.assertTrue(self.panel.question.isVisible())
        self.assertIn("蛋", self.panel.question.text.text())
        self.assertEqual(set(), self.given)
        self.panel.question.no.clicked.emit()
        self.assertEqual(set(), self.given)
        self.look()
        self.panel.lacks[0].go.clicked.emit()
        with patch.object(self.actions, "_now", lambda: float("inf")):
            self.panel.question.yes.clicked.emit()
        self.look()
        self.assertIn(self.actions.PICKING, self.given)
        self.assertEqual(2, len(self.lacks()))
        self.assertEqual([], self.did(), "点头不等于开始")

    def test_words_are_the_same_as_on_their_own_pages(self):
        from src.tasks.hunt_hands import FIRST
        self.assertTrue(self.ui.first_words("hunt", self.f).startswith(FIRST))
        self.assertIn("宝箱怪", self.ui.first_words("chest", self.f))

    def test_hunting_what_cannot_be_reached(self):
        self.fit = "没有能去打的地方。甲：新芽山谷没有"
        self.look()
        self.assertTrue(any("没有能去打的地方" in one for one in self.lacks()))
        self.fit = None
        self.look()
        self.assertTrue(self.panel.go.isEnabled(), "只差还没看完：点得动，外壳记着，看完自己定下来（2027-01-01，以前点不动）")
        self.assertTrue(any("等一两秒" in one for one in self.lacks()))
        self.given.clear()
        self.look()
        self.assertFalse(self.panel.go.isEnabled(), "还差别的，照旧点不动")

    def test_no_order_yet(self):
        self.prefs.data["hunt"] = {}
        self.panel.use("night")
        self.look()
        self.assertTrue(any("还没选打哪种奇波" in one for one in self.lacks()))

    def test_on_his_own_desktop_it_works_too(self):
        self.look(where="desk")
        self.assertEqual(([], True), (self.lacks(), self.panel.go.isEnabled()))
        self.assertIn("别锁屏", self.panel.foot.text())

    def test_busy_now_can_still_be_set_for_later(self):
        self.why = "busy"
        self.look()
        self.assertTrue(self.panel.go.isEnabled())
        self.panel.keep(at="")
        self.look()
        self.assertFalse(self.panel.go.isEnabled())

    def test_things_to_check_with_him_first(self):
        self.asks = (), "zh-CN"
        self.look()
        self.panel.lacks[0].go.clicked.emit()
        self.assertEqual(["chain_tested"], [press.do for press in self.asked])


class Shown(Page):
    """正在做、停着、刚做完。"""

    def every(self) -> dict:
        from src.kibo.chain import Done, Item, Plan
        from src.ui import chain_run
        from src.ui.texts import t
        clock = [1000.]
        host = types.SimpleNamespace(window=None, chain_tell=lambda *_a: None, chain_keep=lambda **_v: None, chain_once=lambda: None, chain_save=lambda: None, chain_settled=lambda: True, chain_leave=lambda: None)
        made = {}

        def runner(state, **more):
            one = chain_run.Runner(lambda: clock[0], lambda: datetime(2026, 12, 29, 22, 53, tzinfo=self.chain.BEIJING))
            order = dict(WANTS)
            one.plan, one.host = Plan("04:05", (Item("run"), Item("egg"), Item("chest"), Item("hunt", order=order)), off=True), host
            one.alarm = self.chain.set_alarm("04:05", one.now(), clock[0])
            one.rows, one.i, one.state = [Done("run", "跑图：两张都跑", "done", "漏了 2 个点", 47, 2)], 1, state
            for key, value in more.items():
                setattr(one, key, value)
            return one.look(self.f)
        made["等着"] = runner("armed", rows=[], i=0)
        made["正在做"] = runner("doing")
        made["马上做"] = runner("gap")
        made["停着"] = runner("stuck", why="这个号在别的设备上登录了")
        made["停着，写着为什么没关机"] = runner("stuck", why="自己试了 27 次都没弄好，单子的时间用完了：游戏掉线了", stay=t("chain.stay_owes"))
        report = self.chain.Report("done", "2026-12-30 04:05", "2026-12-30 08:40", (Done("run", "跑图：两张都跑", "done", "漏了 2 个点", 47, 2), Done("egg", "捡蛋：两张都跑", "failed", "传送一直没成功", 3), Done("chest", "捡宝箱：两张都跑", "skipped", "", 0), Done("hunt", "反复打奇波 3 小时：甲", "halted", "", 9)))
        why = "提前收工了：连续 3 处都没打成（到不了，飞过去的路上绕了几回都没绕过去）"
        made["等着再试"] = runner("retry", why=why, ready=1600., limit=1000. + 12 * 3600, parts=[chain_run.Part() for _ in range(4)])
        made["整个重开"] = runner("retry", why=why, ready=1120., limit=1000. + 12 * 3600, clean=True, parts=[chain_run.Part() for _ in range(4)])
        made["重新打开了倒数着"] = runner("retry", why=why, ready=1060., back=True, parts=[chain_run.Part() for _ in range(4)])
        made["回去调等级"] = runner("doing", parts=[chain_run.Part(), chain_run.Part(kept={})] + [chain_run.Part()] * 2)
        made["小结 自己想过办法"] = runner("over", report=replace(report, rescues=tuple(f"0{n}:10 第 4 样，{why}，10 分后再试（第 {n} 次试）" for n in range(1, 10))), rows=list(report.rows))
        made["小结 没关机"] = runner("over", report=replace(report, why=t("chain.stay_undone", names="跑图、捡蛋、捡宝箱、反复打奇波")), rows=list(report.rows))
        made["数着"] = runner("count", until=1090., end="done")
        made["停着也关"] = runner("count", until=1090., end="stuck", why="游戏里有个窗口要你点")
        made["收尾"] = runner("settle")
        made["关了"] = runner("off")
        for how in self.chain.ENDS:
            made[f"小结 {how}"] = runner("over", report=replace(report, how=how, why="定的是 12 月 30 日凌晨 4:05，那时候电脑睡着了，软件没赶上。不会自己补做。" if how in ("missed", "closed") else ""), rows=list(report.rows) if how not in ("missed", "closed") else [])
        with patch.object(self.actions, "doubt", lambda job: ("问他", "zh-TW")):
            made["小结 外服先试过"] = runner("over", report=report, rows=list(report.rows))
        self.assertIn("先试过的做对了没有", made["小结 外服先试过"].line)
        return made

    def test_nothing_is_cut_off(self):
        self.panel.use("night")
        for size in ((640, 640), (440, 460), (900, 700)):
            self.panel.setGeometry(0, 0, *size)
            for name, now in self.every().items():
                with self.subTest(name, size=size):
                    self.now = now
                    self.look()
                    self.assertEqual([], clipped(self.panel))

    def test_the_form_steps_aside_while_it_works(self):
        for name, now in self.every().items():
            with self.subTest(name):
                self.now = now
                self.look()
                self.assertEqual(not now.on, self.panel.form.isVisible())
                self.assertEqual(not now.on, self.panel.go.isVisible())
                self.assertTrue(self.panel.now_card.isVisible())

    def test_home_shows_the_same(self):
        home = self.put(self.ui.ChainHome(), 380, 260)
        for name, now in self.every().items():
            with self.subTest(name):
                self.now = now
                self.look()
                self.feed(home, self.f, chain=now)
                self.assertEqual([], clipped(home))
                self.assertTrue(all(inside(home, one) for one in (home.board.title, *home.board.buttons) if one.isVisible()), "再长的单子，标题和按钮也看得见")
                self.assertEqual(self.panel.board.title.text(), home.board.title.text())
                self.assertEqual([button.text() for button in self.panel.board.buttons if button.isVisible()], [button.text() for button in home.board.buttons if button.isVisible()])

    def test_what_was_done_and_what_is_left(self):
        self.now = self.every()["正在做"]
        self.look()
        self.assertEqual(["done", "doing", "next", "next"], [row.state for row in self.now.rows])
        said = words(self.panel.now_card)
        self.assertTrue(any("正在做第 2 样，一共 4 样" in one for one in said), said)
        self.assertTrue(any("全部做完" in one for one in said), said)
        self.assertIn("做完就关机", self.panel.board.line.text())

    def test_presses_need_a_moment(self):
        """「跳过」换成别的字的那一会儿，点了不算。"""
        self.now = self.every()["数着"]
        self.look()
        self.asked.clear()
        self.panel.board.buttons[0].clicked.emit()
        self.assertEqual([], self.did())
        with patch.object(self.actions, "_now", lambda: float("inf")):
            self.panel.board.buttons[0].clicked.emit()
        self.assertEqual([("chain_stay", None)], self.did())

    def test_no_shop_talk_and_everything_has_a_name(self):
        self.panel.use("night")
        for name, now in self.every().items():
            self.now = now
            self.look()
            for said in words(self.panel):
                self.assertFalse([word for word in JARGON if word in said], said)
            for button in self.panel.findChildren(QAbstractButton):
                if button.isVisible():
                    self.assertTrue(button.accessibleName() or button.text(), name)


class Wired(Shelled):
    """接在真的外壳上。"""

    def setUp(self):
        from src.ui import chain_run
        self.enterContext(patch.object(chain_run, "_runner", chain_run.Runner()))
        self.enterContext(patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)))
        super().setUp()
        self.runner = chain_run.runner()
        from src.kibo import power
        self.off = self.enterContext(patch.object(power, "shut_down", return_value=""))
        self.enterContext(patch.object(power, "stay_up"))

    def arm(self, **more):
        from src.kibo.chain import Item, Plan
        from src.ui import chain_kinds
        self.enterContext(patch.object(chain_kinds, "troubles", lambda plan, f, timed=False: ()))
        self.now()
        self.shell._do_chain_set(Plan("04:05", (Item("run"), Item("egg")), **more))
        env.pump()

    def waits(self, *answers):
        """每问一次差什么，照 answers 答一个；最后一个一直答下去。"""
        from src.kibo.chain import Item, Plan
        from src.ui import chain_kinds
        left = list(answers)
        self.enterContext(patch.object(chain_kinds, "troubles", lambda plan, f, timed=False: left.pop(0) if len(left) > 1 else left[0]))
        self.now()
        plan = Plan("04:05", (Item("run"), Item("egg")))
        self.shell.prefs.put(chain=plan.row())
        self.shell.toast = self.said = Mock()
        return plan

    def test_still_reading_the_data_is_not_lost(self):
        """资料还没看完就点了「定下来」：记着，看完自己定，不用再点。看出来去不了的说为什么；等着的时候改了单子的不算；等不到头的说一声。"""
        from src.ui import chain_kinds
        wait, never = (chain_kinds.Trouble("wait", "正在看它们住在哪，等一两秒。"),), (chain_kinds.Trouble("order", "没有能去打的地方"),)
        for answers, how, words in (((wait, wait, wait, ()), "armed", "不用再点"), ((wait, wait, never), "idle", "没有能去打的地方")):
            with self.subTest(how):
                plan = self.waits(*answers)
                self.shell._do_chain_set(plan)
                self.assertEqual("idle", self.runner.state)
                for _ in range(4):
                    self.shell._mind_chain()
                self.assertEqual(how, self.runner.state)
                self.assertIn(words, self.said.call_args.args[0])
                self.runner.cancel()
        plan = self.waits(wait, wait, ())
        self.shell._do_chain_set(plan)
        self.shell.prefs.put(chain=replace(plan, at="05:00").row())
        for _ in range(4):
            self.shell._mind_chain()
        self.assertEqual(("idle", None), (self.runner.state, self.shell._chain_due), "等着的时候他又改了单子")
        plan = self.waits(wait)
        self.shell._do_chain_set(plan)
        self.shell._chain_due = (*self.shell._chain_due[:2], float("-inf"), *self.shell._chain_due[3:])
        self.shell._mind_chain()
        self.assertIsNone(self.shell._chain_due)
        self.assertIn("正在看它们", self.said.call_args.args[0])

    def test_a_list_that_changed_since_he_saw_it(self):
        """他看完清单到点同意的这一会儿，设置变了：不算，请他重看。没变的才给头。"""
        from src.kibo import capture_plan, list_cards
        from src.ui import chain_kinds
        self.enterContext(patch.object(capture_plan, "faces", return_value={}))
        self.enterContext(patch("src.ui.panels.p_hunt.unfit", lambda _catches: ("", False)))
        rules = [capture_plan.Rules()]
        self.enterContext(patch.object(chain_kinds, "card_rules", lambda: rules[0]))
        plan = replace(self.waits(()), special="catch")
        listed = chain_kinds.cards_list(plan, "单子甲")
        gave = Mock(side_effect=lambda draft, **_more: replace(draft, id="头", who="甲号"))
        with patch.object(list_cards, "give", gave), patch.object(list_cards, "end") as ended:
            rules[0] = capture_plan.Rules(cap=0)
            self.shell._do_chain_set((plan, listed))
            self.assertEqual(("idle", 0), (self.runner.state, gave.call_count))
            self.assertIn("重新看一眼", self.said.call_args.args[0])
            rules[0] = capture_plan.Rules()
            with patch("src.kibo.list_cards.Nod.gone", return_value=""), patch("src.kibo.list_cards.Nod.look", return_value=(10, "", [])):
                self.shell._do_chain_set((plan, listed))
                self.assertEqual(("armed", 1, "单子甲"), (self.runner.state, gave.call_count, self.runner.id))
                self.shell._do_chain_no_cards(None)
                self.assertIsNone(self.runner.nod)
                self.assertEqual(("armed", list_cards.BACK), (self.runner.state, ended.call_args.args[1]))

    def test_he_changed_his_mind_about_catching_while_it_was_reading(self):
        """点了同意、资料还没看完的那一会儿，他改成只记位置、停下来等他：不给头，也不定下来。没改的照旧自己定。"""
        from src.kibo import capture_plan, list_cards
        from src.ui import chain_kinds
        self.enterContext(patch.object(capture_plan, "faces", return_value={}))
        self.enterContext(patch("src.ui.panels.p_hunt.unfit", lambda _catches: ("", False)))
        self.enterContext(patch.object(chain_kinds, "card_rules", lambda: capture_plan.Rules()))
        wait = chain_kinds.Trouble("wait", "正在看它们住在哪，等一两秒。"),
        for saved, given, state in (("catch", 1, "armed"), ("on", 0, "idle"), ("wait", 0, "idle")):
            with self.subTest(saved):
                plan = replace(self.waits(wait, wait, ()), special="catch")
                self.shell.prefs.put(chain=plan.row())
                listed = chain_kinds.cards_list(plan, "单子甲")
                gave = Mock(side_effect=lambda draft, **_more: replace(draft, id="头", who="甲号"))
                with patch.object(list_cards, "give", gave), patch.object(list_cards, "end"), patch("src.kibo.list_cards.Nod.gone", return_value=""), patch("src.kibo.list_cards.Nod.look", return_value=(10, "", [])):
                    self.shell._do_chain_set((plan, listed))
                    self.shell.prefs.put(chain=replace(plan, special=saved).row())
                    for _ in range(4):
                        self.shell._mind_chain()
                    self.assertEqual((given, state, None), (gave.call_count, self.runner.state, self.shell._chain_due))
                    self.runner.cancel()

    def test_this_time_only_marks_is_still_waited_for(self):
        """清单底下点了「这次只记位置」：存着的那张还写着自动抓，交过来的是只记位置。等资料的时候他没再改，照样自己定。"""
        from src.ui import chain_kinds
        wait = chain_kinds.Trouble("wait", "正在看它们住在哪，等一两秒。"),
        plan = self.waits(wait, wait, ())
        self.shell.prefs.put(chain=replace(plan, special="catch").row())
        self.shell._do_chain_set(plan)
        for _ in range(4):
            self.shell._mind_chain()
        self.assertEqual(("armed", "on", None), (self.runner.state, self.runner.plan.special, self.runner.nod))

    def test_another_account_since_he_saw_the_list(self):
        """清单摊着的时候换了游戏号：不算，话里说的是换了号，不是名单变了。"""
        from src.kibo import capture_plan
        from src.ui import chain_kinds
        who = Mock(tag="甲号")
        self.enterContext(patch.object(capture_plan, "faces", return_value={}))
        self.enterContext(patch("src.ui.panels.p_hunt.unfit", lambda _catches: ("", False)))
        self.enterContext(patch.object(chain_kinds, "card_rules", lambda: capture_plan.Rules()))
        plan = replace(self.waits(()), special="catch")
        with patch.object(capture_plan.account, "at", return_value=who):
            listed = chain_kinds.cards_list(plan, "单子甲")
            who.tag = "乙号"
            self.shell._do_chain_set((plan, listed))
        self.assertEqual(("idle", None), (self.runner.state, self.runner.nod))
        self.assertIn("另一个游戏号", self.said.call_args.args[0])

    def test_going_round_is_only_for_this_list(self):
        self.arm(until="2026-12-31 04:00", off=True)
        self.shell.prefs.put(chain={"until": "2026-12-31 04:00", "off": True, "items": []})
        self.shell.chain_once()
        self.assertEqual(("", False), tuple(self.shell.prefs.data["chain"][key] for key in ("until", "off")))

    def test_the_small_door_on_the_home_page(self):
        self.now()
        self.shell.go("home")
        env.pump()
        start = self.shell.start
        self.assertTrue(start.timed.isVisible())
        start.timed.clicked.emit()
        env.pump()
        self.assertEqual("chain", self.shell.bench.current)
        self.now(**self.RUN)
        self.shell.go("home")
        env.pump()
        self.assertFalse(self.shell.start.timed.isVisible(), "正跑着的时候不摆")

    def test_home_shows_it_only_while_there_is_one(self):
        self.now()
        self.shell.go("home")
        env.pump()
        self.assertNotIn("chain_home", self.shell.bench.shells)
        self.arm()
        self.shell.go("found")
        self.shell.go("home")
        env.pump()
        self.assertIn("chain_home", self.shell.bench.shells)
        block = self.shell.bench.shells["chain_home"].content
        self.assertIn("凌晨 4:05", block.board.title.text())
        self.assertIn("还有", block.board.line.text())
        with patch("src.ui.actions._now", lambda: float("inf")):
            block.board.buttons[0].clicked.emit()
        self.assertEqual("idle", self.runner.state)

    def test_closing_the_window_asks_first(self):
        self.arm()
        with patch.object(type(self.window), "tray_quit") as quit:
            self.shell.ask_quit()
            env.pump()
            self.assertIn("还没做完", self.shell._ask.title_label.text() if hasattr(self.shell._ask, "title_label") else "".join(words(self.shell._ask)))
            quit.assert_not_called()
            self.shell._ask.accept()
            env.pump()
            self.assertEqual("armed", self.runner.state)
            self.shell.ask_quit()
            env.pump()
            next(button for button in self.shell._ask.findChildren(QAbstractButton) if button.text() == "关掉").clicked.emit()
            env.pump()
            quit.assert_called_once()
            self.assertEqual("idle", self.runner.state)

    def test_going_to_the_corner_does_not_ask(self):
        """点叉只是缩到右下角的，软件还开着，单子照样等。"""
        self.arm()
        self.window.basic_global_config["Minimize Window to System Tray when Closing"] = True
        self.window.close()
        env.pump()
        self.assertIsNone(self.shell._ask)
        self.assertEqual("armed", self.runner.state)

    def test_the_warning_before_it_shuts_down(self):
        from src.ui import chain_run
        self.arm(off=True)
        self.runner.rows, self.runner.i = [chain_run.Done("run", "跑图", "done", "", 3)], 2
        self.runner._finish()
        self.assertEqual("count", self.runner.state)
        self.assertEqual("2 分钟后关机，点这里取消", self.told[-1])
        self.shell._mind_chain()
        self.shell.refresh()
        env.pump()
        self.assertIn("off", [alert.kind for alert in self.shell.alerts])
        self.shell.open_notice()                               # 点了右下角那一条
        self.assertEqual("over", self.runner.state)
        self.shell._mind_chain()
        self.shell.refresh()
        self.assertNotIn("off", [alert.kind for alert in self.shell.alerts])
        self.off.assert_not_called()

    def test_leaves_right_after_windows_took_it(self):
        with patch.object(type(self.window), "tray_quit") as quit:
            self.shell.chain_leave()
            quit.assert_called_once_with()

    def test_saves_what_is_only_in_memory(self):
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.sweep_store import SweepStore
        with patch.object(KiboMarks, "save") as marks, patch.object(SweepStore.shared(), "flush", side_effect=OSError("满了")) as sweep, patch.object(self.shell.host, "save") as places:
            self.shell.chain_save()
        for one in (marks, sweep, places):
            one.assert_called_once_with()

    # ---- 软件重新打开、存盘、看着软件的小程序 ----
    def reopened(self, **more):
        """带着「接着做」打开的那一回：接线换成假的小程序，断在第二样。"""
        import tempfile
        from pathlib import Path
        from src.kibo import chain_save
        from src.ui import chain_guard, chain_run
        from tests.test_chain_guard import Link
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "user_data" / "unattended"
        self.arm(**more)
        self.runner.state, self.runner.i, self.runner.rows = "gap", 1, [chain_run.Done("run", "跑图", "done", "", 3)]
        self.runner.limit = self.runner.clock() + 3600
        self.assertTrue(chain_save.save(self.runner.snapshot(), "", folder))
        link = Link()
        link.folder, link.resume, link.watching = folder, True, True
        keep = chain_guard.Keep(folder, link, who=lambda: "")
        self.enterContext(patch.object(chain_guard, "_keep", keep))
        chain_run.put(chain_run.Runner())
        self.shell._begin_chain()
        self.runner = self.shell._chain
        self.shell._mind_chain()
        return link

    def test_opens_again_and_counts_down(self):
        """重新打开以后：首页摆着倒数，一颗「算了」。点了就整张不做，小程序也不看了。"""
        link = self.reopened()
        self.assertEqual(("retry", 1), (self.runner.state, self.runner.i))
        self.assertEqual([("begin", True, False)], link.did)
        self.now()
        self.shell.go("found")
        self.shell.go("home")
        env.pump()
        block = self.shell.bench.shells["chain_home"].content
        self.assertRegex(block.board.title.text(), r"软件重新打开了，\d+ 秒以后接着做")
        never = next(one for one in block.board.buttons if one.text() == "算了")
        with patch("src.ui.actions._now", lambda: float("inf")):
            never.clicked.emit()
        self.assertEqual("over", self.runner.state)
        self.assertEqual(("stopped",), link.did[-1])

    def test_waiting_for_him_reaches_the_half_hour_rule(self):
        """单子正等他来抓：界面那条「暂停半小时没动静就自己停」要问得到单子，重新打开、换了外壳以后也是。"""
        from src.ui import chain_run
        self.reopened()
        self.assertFalse(self.shell.state.for_him())
        with patch.object(self.runner, "halted", return_value=chain_run.SPECIAL):
            self.assertTrue(self.shell.state.for_him())

    def test_the_switch_reaches_it(self):
        """设置里那个开关默认关，打开了单子做着的时候才登记。"""
        from src.ui import chain_guard
        link = self.reopened()
        self.shell.prefs.put(**{chain_guard.BOOT: True})
        self.shell._mind_chain()
        self.assertEqual(("begin", True, True), link.did[-1])

    def test_windows_is_restarting(self):
        """半夜 Windows 自己重启：不问「还没做完，要关吗」，没有人答；单子留着。他自己点叉的照样问。"""
        from src.kibo import guard_os
        self.arm()
        with patch.object(type(self.window), "tray_quit") as quit, patch.object(guard_os.Os, "going_down", lambda _os: True):
            self.assertFalse(self.shell._hold_close())
            quit.assert_called_once_with()
            self.assertIsNone(self.shell._ask)
        self.assertEqual("armed", self.runner.state)
        self.window.basic_global_config["Minimize Window to System Tray when Closing"] = False
        with patch.object(type(self.window), "tray_quit"):
            self.assertTrue(self.shell._hold_close())
            env.pump()
            self.assertIsNotNone(self.shell._ask)
            self.shell._ask.accept()
            env.pump()

    def test_he_closes_it_and_says_so_first(self):
        """单子还没做完就要关：他一点「关掉」，当场告诉看着软件的小程序，再去退。退的时候卡住，不会被当成崩了。"""
        link, said = self.reopened(), []
        with patch.object(type(self.window), "tray_quit", lambda _window: said.append(link.did[-1])):
            self.shell.ask_quit()
            env.pump()
            next(button for button in self.shell._ask.findChildren(QAbstractButton) if button.text() == "关掉").clicked.emit()
            env.pump()
        self.assertEqual([("stopped",)], said)

    def test_he_stops_and_quits(self):
        """正做着的，那一问写的是「停下并退出」：停下的那一刻就说，不等它停好。"""
        import time
        from src.ui import actions
        link = self.reopened()
        self.runner.state = "doing"
        self.now(**self.RUN)
        self.assertTrue(self.shell.now.stop)
        with patch.object(actions, "stop_all", lambda *_a, **_k: setattr(actions._run, "stopped_at", time.monotonic())), patch.object(type(self.window), "tray_quit"):
            self.shell.quit()
            self.assertEqual(("stopped",), link.did[-1])

    def test_notice_action_never_prompts_for_a_game_version(self):
        from src.ui import guard11_ui
        self.shell._from_notice = object()
        with patch.object(self.shell, "open_main"), patch.object(self.shell, "do", side_effect=lambda _: guard11_ui.permit(self.window, "farm")), \
                patch("src.kibo.guard11.current", return_value=("zh-CN", None)), patch("src.kibo.game_launcher.look_once") as look, \
                patch.object(guard11_ui, "_ask", return_value=False) as ask:
            self.shell.open_notice()
            ask.assert_not_called()
            look.assert_not_called()

    def test_stop_and_guardian_and_list_still_work_during_local_question(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from src.ui import guard11_ui
        link = self.reopened()
        before, seen = link.beats, []

        def tick():
            dialog = QApplication.activeModalWidget()
            try:
                self.shell._mind_chain()
                seen.append(link.beats)
                self.window.run_bar.toggle_requested.emit()
            finally:
                dialog.reject()

        with patch.object(self.window, "isActiveWindow", return_value=True), patch.object(self.runner, "beat", wraps=self.runner.beat) as beat:
            QTimer.singleShot(10, tick)
            self.assertFalse(guard11_ui._ask(self.window, "请确认。", "继续使用"))
            beat.assert_called()
        self.assertGreater(seen[0], before)
        self.assertEqual(("stopped",), link.did[-1])

    def test_the_stop_key_is_heard_off_the_window(self):
        """听键的那条线程里按的停止，界面还没轮到就已经告诉小程序了。"""
        from threading import Thread
        link = self.reopened()
        worker = Thread(target=self.window.run_bar.toggle_requested.emit)
        worker.start()
        worker.join()                                            # 这中间界面一下都没转
        self.assertEqual(("stopped",), link.did[-1])
        env.pump()
        self.shell._mind_chain()
        self.assertEqual("over", self.runner.state)

    def test_a_broken_beat_does_not_stop_the_rest(self):
        self.arm()
        with patch.object(self.runner, "beat", side_effect=RuntimeError("坏了")):
            for _ in range(3):
                self.shell._mind_chain()
        self.shell.refresh()


if __name__ == "__main__":
    unittest.main()
