"""自动抓特殊奇波：跑图前先看用卡的清单、点了头才有凭证；用哪种卡、几张；哪几种不抓只叫他来。名单和账都在临时目录里，不碰真的。"""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from src.kibo import catch_cards, catch_skips
catch_skips.READY = True                    # 还没在游戏里试过，软件里先不露；这里照露出来的样子量
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QScrollArea
from tests.test_auto_panel import AutoPanels
from tests.test_home_panels import FOUND, Board, Home, SOURCE, cases, chores, clipped, inside, settle, space, words
from tests.test_set_panel import EveryPanel as SettingPanels, texts_in
from tests.test_ui_state import facts, last, running
from tests.test_ui_texts import JARGON

load_tests = env.own_process(__name__)
GO, FOLLOW, CLIMB = "记录并去抓", "贴地 30 米（试验）", "地形提前爬升"
DORI, PIG = "500133", "500057"
SPENT = "到了每天 10 张的上限，今天不再投。"


def click(widget, spot) -> None:
    """鼠标真的点在这一处，不是直接改它的样子。"""
    for kind, held in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(spot), QPointF(widget.mapToGlobal(spot)), Qt.MouseButton.LeftButton, held, Qt.KeyboardModifier.NoModifier))


def enter(widget) -> None:
    for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QApplication.sendEvent(widget, QKeyEvent(kind, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))


def pick(mark="", card="1000004", code=DORI, name="加多利"):
    """一条「指定用哪种卡」。1000004 是闪耀的星结卡（紫卡）。"""
    return catch_cards.Pick(code, name, mark, card)


def listed(**more):
    """一份清单。"""
    from src.kibo import capture_plan
    from src.kibo.catch_skips import Row, Skips
    skips = Skips(frozenset({"闪光星彩"}), (Row(DORI, "加多利", frozenset({"闪光", "闪光异色"})),))
    return capture_plan.Offer(**{**dict(who="这一趟路上碰到的特殊奇波", codes=(), cards=("1000001", "1000002", "1000007", "1000003", "1000008"), each=3, most=10,
                                        odds=(None,) * 5, skips=skips), **more})


class CardTests(Board):
    """清单摊在「开始跑图」那一块里是什么样子。"""

    def setUp(self):
        from src.ui import actions
        from src.ui.panels import p_home
        from src.ui.ui_state import Button
        self.clock = [100.]
        self.enterContext(patch.object(actions, "_now", lambda: self.clock[0]))
        self.enterContext(patch.object(p_home, "catch_note", lambda _task: "start.note_catch"))
        self.panel, self.go = self.put(p_home.StartPanel(), 604, 536), Button("开始跑图", "start_run")

    def open(self, f=None, **more):
        self.feed(self.panel, f or facts(on_found="catch"))
        self.panel.show_cards(self.go, **(more or dict(offer=listed())))
        settle()

    def test_everything_on_the_list_can_be_read(self):
        self.open()
        said = "\n".join(words(self.panel))
        for word in ("这一趟路上碰到的特殊奇波", "普通的星结卡", "每只最多 3 张", "一共最多 10 张", "加多利的闪光、闪光异色；所有奇波的闪光星彩", "不能撤回", "一成把握", "停了再开要重新看"):
            self.assertIn(word, said)
        self.assertIn("另一种也不抓", said, "只点了闪光异色的，要让他知道普通的异色也不会抓")
        self.assertEqual(["同意，开始跑", "这次只记不抓"], [self.panel.go.text(), self.panel.second.text()])
        self.assertFalse(self.panel.basics.isVisible(), "别的都先让开")
        self.assertEqual({}, {text: word for text in said.split("\n") for word in JARGON if word in text})

    def test_the_pair_is_only_mentioned_when_half_named(self):
        from src.kibo.catch_skips import KINDS, Row, Skips
        for skips, want in ((Skips(), False), (Skips(frozenset({"闪光"})), False), (Skips(frozenset(KINDS)), False), (Skips(frozenset({"异色"})), True),
                            (Skips(frozenset({"异色"}), (Row(DORI, "加多利", frozenset({"闪光异色"})),)), True), (Skips(rows=(Row(DORI, "加多利", frozenset(KINDS)),)), False)):
            self.open(offer=listed(skips=skips))
            self.assertEqual(want, "另一种也不抓" in "".join(words(self.panel)), skips)

    def test_fits_everywhere(self):
        picks = catch_cards.Picks((pick("异色"), pick(card="1000009"), pick("星彩", code="", name=""), pick(code="500356", name="乌尔·狼神降临")))
        for size in ((604, 536), (571, 536), (408, 452), (420, 452), (480, 560)):
            for name, more in (("清单", dict(offer=listed())), ("重列", dict(offer=listed(most=7))), ("指定了卡", dict(offer=listed(picks=picks))), ("列不出", dict(refused=SPENT))):
                self.panel.setGeometry(0, 0, *size)
                self.open(**more)
                with self.subTest(name, size=size):
                    self.assertEqual([], clipped(self.panel))
                    for button in (self.panel.go, self.panel.cards_no, self.panel.cards_change):
                        self.assertTrue(inside(self.panel, button), button.text())

    def test_a_double_press_does_not_say_yes(self):
        """双击「开始」，第二下落在「同意」上：没看过的清单不能就这么同意了。"""
        self.open()
        self.panel.go.clicked.emit()
        self.panel.second.clicked.emit()
        self.clock[0] += .7
        self.panel.go.clicked.emit()
        self.assertEqual([], self.did())
        self.clock[0] += .2
        self.panel.go.clicked.emit()
        self.assertEqual([("cards_yes", (self.go, listed()))], self.did())
        self.panel.show_cards(self.go, listed(most=7))                       # 刚重列过的也要先看一会儿
        self.panel.go.clicked.emit()
        self.assertEqual(1, len(self.did()))

    def test_just_record_and_not_now(self):
        self.open()
        self.assertIs(self.panel.cards_no, self.panel.window().focusWidget(), "按回车不会误点同意")
        self.clock[0] += 1
        self.panel.second.clicked.emit()
        self.assertEqual([("cards_only", self.go)], self.did())
        self.panel.cards_change.clicked.emit()
        self.assertEqual("cards_change", self.did()[-1][0])
        self.panel.cards_no.clicked.emit()
        settle()
        self.assertEqual(2, len(self.did()), "先不跑：什么都不发")
        self.assertTrue(self.panel.basics.isVisible() and not self.panel.cards.isVisible())
        self.assertEqual("开始跑图", self.panel.go.text())
        self.assertIs(self.panel.go, self.panel.window().focusWidget())

    def test_cannot_list_only_offers_to_record(self):
        self.open(refused=SPENT)
        self.assertIn(SPENT, words(self.panel))
        self.assertEqual(("只记不抓，开始跑", False), (self.panel.go.text(), self.panel.second.isVisible()))
        self.clock[0] += 1
        self.panel.go.clicked.emit()
        self.assertEqual([("cards_only", self.go)], self.did())

    def test_stays_open_until_something_starts(self):
        """看着清单的时候，「刚停好」变回「准备好了」、认出了位置，都不能把它收掉；别处开始了才收。"""
        self.open(cases()["stopped"])
        self.feed(self.panel, facts(on_found="catch", located=False))
        self.assertTrue(self.panel.cards.isVisible())
        for f in (running(), chores()["chore"], facts(on_found="catch", owner="mcp:1"), facts(phase="count", count=5, where="desk")):
            self.open()
            self.feed(self.panel, f)
            self.assertFalse(self.panel.cards.isVisible())
            self.assertIn(self.panel.go.press.do, ("stop_all", "cancel_count"), "在做别的事，停止要露着")

    def test_every_way_back_looks_like_before(self):
        for name, f in cases().items():
            before = words(self.feed(self.panel, f))
            self.panel.show_cards(self.go, listed())
            self.panel.drop_cards()
            settle()
            with self.subTest(name):
                self.assertEqual(before, words(self.panel))

    def test_three_choices_and_what_the_picked_one_means(self):
        self.feed(self.panel, facts())
        self.assertEqual("go", self.panel.found.current_key(), "默认还是只记下来")
        self.assertFalse(self.panel.catch_note.isVisible())
        self.enterContext(patch("src.ui.panels.p_auto.terrain_missing", lambda: ("弗利斯城邦",)))
        space(self.panel.found.item("catch"))
        self.assertEqual([("set_found", "catch")], self.did())
        for size in ((604, 536), (571, 536), (420, 536), (408, 452)):
            self.panel.setGeometry(0, 0, *size)
            for key in ("start.note_catch", "start.note_route", "start.note_low", "start.note_ground", "start.note_some"):
                with patch("src.ui.panels.p_home.catch_note", lambda _task, key=key: key):
                    self.feed(self.panel, facts(on_found="catch"))
                    settle()
                with self.subTest(size=size, key=key):
                    self.assertTrue(self.panel.catch_note.isVisible())
                    self.assertEqual([], clipped(self.panel))
                    row, strip = self.panel.found_row, self.panel.found
                    self.assertLessEqual(strip.mapTo(row, strip.rect().bottomRight()).x(), row.width(), "三项都露全")
                    self.assertGreaterEqual(strip.width(), strip.sizeHint().width())


class NoteTests(AutoPanels):
    """选了「去抓」，下面那一行写哪一句。"""

    def test_each_reason(self):
        from src.ui.panels import p_auto, p_home
        note = lambda: p_home.catch_note(self.task)
        self.task.config.update({FOUND: GO, FOLLOW: True, CLIMB: True})
        self.assertEqual("start.note_catch", note())
        self.task.config["整图地图"] = "两图都跑"
        with patch.object(p_auto, "terrain_missing", lambda: ("新芽山谷", "弗利斯城邦")):
            self.assertEqual("start.note_ground", note(), "他开着贴地飞，不能说「没有贴着地面飞」")
        with patch.object(p_auto, "terrain_missing", lambda: ("弗利斯城邦",)):
            self.assertEqual("start.note_some", note())
        self.task.config[FOLLOW] = False
        self.assertEqual("start.note_low", note())
        self.task.config[SOURCE] = "路线文件"
        self.assertEqual("start.note_route", note())
        self.task.config.update({SOURCE: "整图全覆盖", FOLLOW: True})
        self.env.devices.capture = "WGC"
        self.assertEqual("start.note_catch", note(), "用自己的桌面也会去抓")


class PanelTests(AutoPanels):
    """张数和名单那一块。"""

    def setUp(self):
        super().setUp()
        from src.kibo import capture_plan, catch_skips
        self.plan, self.skips = capture_plan, catch_skips
        self.enterContext(patch.object(capture_plan, "load", return_value=None))

    def body_(self, **more):
        self.addCleanup(lambda: catch_cards.PATH.unlink(missing_ok=True))
        return self.show("catchset", **more)

    def write(self, every=(), rows=()):
        self.skips.PATH.write_text(json.dumps({"schema": 1, "every": list(every), "rows": [{"code": code, "name": name, "kinds": list(kinds)} for code, name, kinds in rows]},
                                              ensure_ascii=False), "utf-8")

    def tap(self, box):
        """点在那一格的边上，不对准小方框也算。"""
        click(box, box.rect().center() + type(box.rect().center())(box.width() // 2 - 3, 0))
        env.pump()

    def ticked(self, row):
        return [kind for kind, tick in row.ticks.items() if tick.isChecked()]

    def test_the_three_limits(self):
        body, get = self.body_(), lambda: tuple(self.task.config[key] for key in (self.plan.CAP, self.plan.PER_DAY, self.plan.EACH))
        self.assertEqual(("蓝卡", 10, 3), (body.cap.currentText(), body.day.value(), body.each.value()))
        self.assertEqual(["白卡", "绿卡", "蓝卡", "紫卡", "金卡"], [body.cap.itemText(i) for i in range(body.cap.count())], "幻彩卡不在里面")
        self.task.enabled = True                                             # 跑着也马上写：任务每投一张都现读
        self.beat()
        self.pick(body.cap, "白卡")
        body.day.plus_button.clicked.emit()
        body.each.minus_button.clicked.emit()
        env.pump()
        self.assertEqual(("白卡", 11, 2), get())
        self.assertEqual([int, int], [type(value) for value in get()[1:]], "类型和默认不一样的，下次打开软件会被换回去")
        self.assertEqual((self.plan.MOST_DAY, self.plan.MOST_EACH), (body.day.spin_box.maximum(), body.each.spin_box.maximum()))
        self.assertIn("马上生效", texts_in(body))
        self.assertFalse(body.none.isVisible())
        self.task.config[self.plan.PER_DAY] = 0
        self.beat()
        self.assertTrue(body.none.isVisible(), "填了 0 等于不用，写明白")
        self.task.enabled = False
        self.after_restart()

    def test_empty_until_somebody_says_so(self):
        body = self.body_()
        self.assertEqual(([], {}), (self.ticked(body.every), body.rows))
        self.assertFalse(body.every.drop.isVisible(), "「所有奇波」那一行去不掉")
        self.assertFalse(self.skips.PATH.exists(), "看一眼不能写出一份来")

    def test_a_tick_is_kept_at_once(self):
        body = self.body_()
        self.tap(body.every.ticks["闪光星彩"])
        self.assertEqual({"schema": 1, "every": ["闪光星彩"], "rows": []}, json.loads(self.skips.PATH.read_text("utf-8")))
        self.tap(body.every.ticks["闪光星彩"])
        self.assertEqual(frozenset(), self.skips.load().every)
        self.assertEqual("所有奇波，闪光异色，不抓", body.every.ticks["闪光异色"].accessibleName())

    def test_not_kept_springs_back(self):
        body = self.body_()
        with patch.object(self.skips, "save", return_value=False):
            self.tap(body.every.ticks["闪光"])
        self.assertEqual([], self.ticked(body.every))
        self.assertIn("没存下来，看看硬盘满没满，再点一次。", texts_in(body))
        self.tap(body.every.ticks["闪光"])
        self.assertEqual(["闪光"], self.ticked(body.every))
        self.assertNotIn("没存下来，看看硬盘满没满，再点一次。", texts_in(body))

    def test_add_one_and_take_it_off_with_the_keyboard(self):
        body = self.body_()
        self.window.activateWindow()
        body.add.setFocus()
        body.add.clicked.emit()
        env.pump()
        self.assertIs(body.word, self.window.focusWidget())
        self.assertEqual(1, [one.name for one in body.list.rows.rows].count("苗鸡"), "同名两个编号只列一次")
        body.word.insert("加多")
        self.assertEqual(["加多利"], [one.name for one in body.list.rows.rows])
        enter(body.word)
        env.pump()
        row = body.rows[DORI]
        self.assertEqual(list(self.skips.KINDS), self.ticked(row), "新加的五样全勾")
        self.assertIs(body.add, self.window.focusWidget())
        self.assertEqual("加多利，闪光异色，不抓", row.ticks["闪光异色"].accessibleName())
        row.ticks["异色"].setFocus()
        space(row.ticks["异色"])
        env.pump()
        self.assertEqual(frozenset({"闪光", "闪光异色", "星彩", "闪光星彩"}), self.skips.load().rows[0].kinds)
        self.assertIs(row, body.rows[DORI], "勾一下不能把这一行重造，键盘还在上面")
        row.drop.setFocus()
        space(row.drop)
        env.pump()
        self.assertEqual(((), {}), (self.skips.load().rows, body.rows))
        self.assertTrue(body.isAncestorOf(self.window.focusWidget()), "去掉一行，键盘还留在这一块里")

    def test_already_there_and_not_found(self):
        self.write(rows=[("500297", "苗鸡", ["闪光"])])
        body = self.body_()
        body.add.clicked.emit()
        body.word.setText("苗鸡")
        env.pump()
        one, = body.list.rows.rows
        self.assertTrue(one.have, "另一个编号也算加过了")
        body.list.pressed_row.emit(one)
        body.word.returnPressed.emit()
        self.assertEqual(1, len(self.skips.load().rows))
        body.word.setText("没有这种")
        env.pump()
        self.assertTrue(body.nothing.isVisible() and not body.list.isVisible())

    def test_only_ones_that_can_be_caught(self):
        from src.kibo.species_index import SPECIES
        from src.ui.panels.p_catch import known
        names = {one.name for one in known(self.skips.Skips())}
        self.assertIn("加多利", names)
        self.assertNotIn("星棱塔", names, "抓不了的不列")
        with patch.object(self.plan, "load", return_value=Mock(species={DORI: (1, 1), "资料里才有": (1, 1)})):
            self.assertEqual(["加多利"], [one.name for one in known(self.skips.Skips())])
        self.assertTrue(names <= {row[0] for row in SPECIES.values()})

    def test_special_mimics_follow_this_page(self):
        """「特殊的就抓」开通了才有那一行字。两处「加一种」都找得到宝箱怪，加上以后，开出来的那只飞过去以前就照它查。"""
        from src.kibo import chest_book, mimics
        from src.kibo.species_index import SPECIES
        body = self.body_()
        self.assertFalse(body.rare.isVisible())
        self.enterContext(patch.object(chest_book, "CATCH_RARE", True))
        body.sync()
        self.assertTrue(body.rare.isVisible())
        self.assertIn("每日宝箱里开出来的特殊宝箱怪也照这一页", body.rare.text())
        for finder in (body.finder, body.picks_finder):
            finder.add.clicked.emit()
            finder.word.insert("宝箱")
            self.assertEqual([(mimics.CODE, "宝箱怪")], [(one.id, one.name) for one in finder.list.rows.rows])
            enter(finder.word)
            env.pump()
        self.assertEqual((SPECIES[mimics.CODE][0], True), ("宝箱怪", SPECIES[mimics.CODE][6]))
        self.assertTrue(self.skips.load().surely(["宝箱怪"]))
        self.assertEqual("它是闪光宝箱怪，你点过名不抓。", self.skips.load().why(mimics.CODE, ("闪光",)))
        row, = catch_cards.load().rows_for(mimics.CODE, ("闪光",))
        self.assertEqual("宝箱怪", row.name)

    def test_a_row_with_nothing_ticked_stays(self):
        self.write(rows=[(DORI, "加多利", ["闪光"])])
        body = self.body_()
        self.tap(body.rows[DORI].ticks["闪光"])
        self.assertIn(DORI, body.rows)
        self.assertTrue(body.rows[DORI].note.isVisible())
        self.assertEqual("一样都没点，碰到了照抓。", body.rows[DORI].note.text())

    def test_says_what_cannot_be_told_apart(self):
        body = self.body_()
        said = " ".join(texts_in(body))
        self.assertIn("另一种也不抓", said)
        self.assertIn("换了游戏号也照这张", said)
        self.assertNotIn("下一趟才算", said)
        self.running()
        self.assertIn("去掉一种下一趟才算", " ".join(texts_in(body)))

    def test_a_broken_list_is_said_and_started_over_only_when_told(self):
        self.skips.PATH.write_text("坏的", "utf-8")
        body = self.body_()
        self.assertEqual((True, False), (body.broken.isVisible(), body.table.isVisible()))
        body.over.clicked.emit()
        env.pump()
        self.assertTrue(body.question.isVisible())
        body.question.no.clicked.emit()
        env.pump()
        self.assertEqual("坏的", self.skips.PATH.read_text("utf-8"), "没答应就不动")
        body.over.clicked.emit()
        body.question.yes.clicked.emit()
        env.pump()
        self.assertEqual(self.skips.Skips(), self.skips.load())
        self.assertTrue(body.table.isVisible() and not body.broken.isVisible())
        self.assertEqual(1, len(list(self.skips.PATH.parent.glob("kibo_skips.bad_*.json"))))

    def test_changed_somewhere_else_shows_up(self):
        body = self.body_()
        self.write(every=["异色"], rows=[(PIG, "猪古力", ["星彩"])])
        self.beat()
        self.assertEqual((["异色"], ["星彩"]), (self.ticked(body.every), self.ticked(body.rows[PIG])))

    def test_fits_narrow_and_wide(self):
        rows = [(DORI, "加多利", ["闪光"]), (PIG, "猪古力", []), ("500035", "叶冠驼", self.skips.KINDS), ("500356", "乌尔·狼神降临", ["异色"])]
        self.write(every=["闪光星彩"], rows=rows)
        for width in (380, 420, 470, 640):
            for finding in (False, True):
                body = self.body_(width=width, height=1100)
                body.finder.search(finding)
                env.pump()
                with self.subTest(width=width, finding=finding):
                    self.assertEqual([], clipped(self.frame))
                    SettingPanels.assert_fits(self, self.frame)
                    self.assertEqual(0, body.findChildren(type(body.list))[0].horizontalScrollBar().maximum())
                    for row in (body.every, *body.rows.values()):            # 表头和下面的勾要对得齐
                        for label, tick in zip(body.head, row.ticks.values()):
                            middle = [one.mapTo(body, one.rect().center()).x() for one in (label, tick)]
                            self.assertAlmostEqual(*middle, delta=1)

    # ---- 指定用哪种卡 ----
    def shown(self, body):
        """露着的那几条：(名字, 哪种特殊, 用哪种卡, 小字)。"""
        return [(row.name.text(), row.mark.currentText(), row.card.currentText(), row.note.text() if row.note.isVisible() else "") for row in body.pick_rows if row.isVisible()]

    def test_nothing_picked_says_what_it_is_for(self):
        body = self.body_()
        self.assertIn("想让哪种奇波只用哪种卡，就在这里加一条。", " ".join(texts_in(body)))
        self.assertFalse(body.picks_note.isVisible())
        self.assertFalse(catch_cards.PATH.exists(), "看一眼不能写出一份来")

    def test_pick_a_card_for_one(self):
        """加一条、改哪种特殊、改用哪种卡、去掉：都是改一下存一次，键盘走得通。"""
        body = self.body_()
        self.window.activateWindow()
        find = body.picks_finder
        find.add.clicked.emit()
        env.pump()
        self.assertIs(find.word, self.window.focusWidget())
        self.assertEqual("所有奇波", find.list.rows.rows[0].name)
        self.assertFalse(body.finder.finding, "上面那张名单的搜索框不跟着打开")
        find.word.insert("加多")
        enter(find.word)
        env.pump()
        self.assertEqual([("加多利", "哪种特殊都算", "出众的星结卡（蓝卡）", "")], self.shown(body), "先用平常许用的里面最好的，不替他挑更贵的")
        self.assertIs(find.add, self.window.focusWidget())
        row, = body.pick_rows
        self.assertEqual(["哪种特殊都算", "异色（含闪光异色）", "闪光", "星彩（含闪光星彩）"], [row.mark.itemText(i) for i in range(row.mark.count())])
        cards = [row.card.itemText(i) for i in range(row.card.count())]
        self.assertEqual((9, "普通的星结卡（白卡）", "闪耀的星结卡（紫卡）", "无瑕的星结卡（金卡）"), (len(cards), cards[0], cards[5], cards[-1]))
        self.assertFalse([name for name in cards if "幻彩" in name])
        self.pick(row.mark, "异色（含闪光异色）")
        self.pick(row.card, "闪耀的星结卡（紫卡）")
        self.assertEqual(catch_cards.Picks((pick("异色"),)), catch_cards.load())
        self.assertEqual(("加多利，哪种特殊", "加多利，用哪种卡", "去掉加多利"), (row.mark.accessibleName(), row.card.accessibleName(), row.drop.accessibleName()))
        row.drop.setFocus()
        space(row.drop)
        env.pump()
        self.assertEqual((catch_cards.Picks(), []), (catch_cards.load(), self.shown(body)))
        self.assertTrue(body.isAncestorOf(self.window.focusWidget()))
        self.assertFalse(self.skips.PATH.exists(), "两张单子各存各的")

    def test_enter_with_nothing_typed_adds_nothing(self):
        """框里还空着就按了回车：排头一个的是「所有奇波」，加上去就变成每一只都只用一种卡。上面那张名单也一样。"""
        body = self.body_()
        for find, module in ((body.picks_finder, catch_cards), (body.finder, self.skips)):
            find.add.clicked.emit()
            for typed in ("", "  "):
                find.word.setText(typed)
                enter(find.word)
                env.pump()
            self.assertEqual(((), True), (module.load().rows, find.finding))
        body.picks_finder.word.setText("所有")
        enter(body.picks_finder.word)
        env.pump()
        self.assertEqual([""], [row.code for row in catch_cards.load().rows], "打出字来的照加")

    def test_never_two_for_the_same(self):
        """同一种奇波同一种特殊只有一条：加的挑还空着的那样，改成撞上的弹回去、说一声；四样都有了的不能再加。"""
        catch_cards.save(catch_cards.Picks((pick("异色"),)))
        body, kept = self.body_(), lambda: [row.mark for row in catch_cards.load().rows]
        for _ in range(3):
            body.picks_finder.add.clicked.emit()
            body.picks_finder.word.setText("加多利")
            body.picks_finder.word.returnPressed.emit()
            env.pump()
        self.assertEqual(["异色", "", "闪光", "星彩"], kept())
        self.pick(body.pick_rows[1].mark, "异色（含闪光异色）")
        self.assertEqual(["异色", "", "闪光", "星彩"], kept())
        self.assertEqual("哪种特殊都算", body.pick_rows[1].mark.currentText())
        self.assertIn("加多利的「异色（含闪光异色）」已经有一条了，改那一条就行。", texts_in(body))
        body.picks_finder.add.clicked.emit()
        body.picks_finder.word.setText("加多利")
        env.pump()
        self.assertTrue(body.picks_finder.list.rows.rows[0].have)
        body.picks_finder.word.returnPressed.emit()
        self.assertEqual(4, len(kept()))
        self.pick(body.pick_rows[1].card, "无瑕的星结卡（金卡）")
        self.assertNotIn("已经有一条了", " ".join(texts_in(body)), "改成了别的，那句话就收掉")

    def test_a_pick_that_was_not_kept_springs_back(self):
        catch_cards.save(catch_cards.Picks((pick("异色"),)))
        body = self.body_()
        with patch.object(catch_cards, "save", return_value=False):
            self.pick(body.pick_rows[0].card, "无瑕的星结卡（金卡）")
        self.assertEqual("闪耀的星结卡（紫卡）", body.pick_rows[0].card.currentText())
        self.assertIn("没存下来，看看硬盘满没满，再点一次。", texts_in(body))

    def test_picked_and_skipped_is_written_on_the_row(self):
        catch_cards.save(catch_cards.Picks((pick("异色"), pick(), pick("闪光"), pick("异色", code=PIG, name="猪古力"))))
        self.write(rows=[(DORI, "加多利", ["闪光异色"])])
        body = self.body_()
        self.assertEqual(["在不抓的名单里，不会抓。", "异色在不抓的名单里，不会抓。", "", ""], [note for *_, note in self.shown(body)])
        self.tap(body.every.ticks["闪光"])
        self.assertEqual("在不抓的名单里，不会抓。", self.shown(body)[2][-1], "在上面点一下，下面马上跟着变")

    def test_a_broken_list_of_picks(self):
        catch_cards.PATH.write_text("坏的", "utf-8")
        body = self.body_()
        self.assertTrue(body.picks_torn.isVisible() and body.table.isVisible() and not body.picks_box.isVisible())
        self.assertIn("指定用哪种卡的单子读不出来了，先一张都不投。", texts_in(body))
        body.picks_torn.over.clicked.emit()
        env.pump()
        body.picks_torn.question.no.clicked.emit()
        env.pump()
        self.assertEqual("坏的", catch_cards.PATH.read_text("utf-8"), "没答应就不动")
        body.picks_torn.over.clicked.emit()
        body.picks_torn.question.yes.clicked.emit()
        env.pump()
        self.assertEqual(catch_cards.Picks(), catch_cards.load())
        self.assertTrue(body.picks_box.isVisible() and not body.picks_torn.isVisible())

    def test_says_when_a_change_counts(self):
        body = self.body_()
        self.assertFalse(body.picks_running.isVisible())
        self.running()
        self.assertIn("加的、换上的下一趟才算", " ".join(texts_in(body)))

    def test_picks_fit_narrow_and_wide(self):
        catch_cards.save(catch_cards.Picks((pick("异色"), pick("星彩", "1000009"), pick(code="", name=""), pick("星彩", code="500356", name="乌尔·狼神降临"))))
        self.write(every=["闪光星彩"], rows=[(DORI, "加多利", ["闪光", "闪光异色"])])
        for width in (380, 420, 470, 640):
            for finding in (False, True):
                body = self.body_(width=width, height=1500)
                body.picks_finder.search(finding)
                env.pump()
                with self.subTest(width=width, finding=finding):
                    self.assertEqual([], clipped(self.frame))
                    SettingPanels.assert_fits(self, self.frame)
                    for row in body.pick_rows:
                        for combo in (row.mark, row.card):
                            self.assertTrue(inside(row, combo), combo.currentText())
                            self.assertEqual(combo.currentText(), combo._elided_text(combo._label_option()), "字要露全：截掉的正好是哪一档的卡")

    def test_registered(self):
        from src.ui.panels import registry
        spec = registry.PANELS["catchset"]
        self.assertEqual(("move", True, registry.ADVANCED), (spec.label, spec.grow, spec.modes))
        page = registry.PAGES["auto"]
        for way in (page.wide, *page.mid, page.narrow):
            self.assertIn("catchset", [key for _w, keys in way for key in keys])


    def test_lowest_and_narrowest_scrolls_inside(self):
        """最矮的时候里面自己滚，左右不许切。"""
        self.write(rows=[(DORI, "加多利", ["闪光"]), (PIG, "猪古力", [])])
        body = self.body_()
        area = body.findChild(QScrollArea)
        self.assertEqual((True, 0), (area.verticalScrollBar().maximum() > 0, area.horizontalScrollBar().maximum()))
        self.assertGreaterEqual(area.viewport().width(), area.widget().minimumSizeHint().width(), "滚动条占掉的那一条，里面也让得出来")
        body.table.window().activateWindow()
        area.ensureWidgetVisible(body.running if body.running.isVisible() else body.add)
        env.pump()
        self.assertEqual([], clipped(self.frame))


class EveryPanel(AutoPanels):
    MINE = ("catchset",)
    test_every_control_has_a_name_for_the_screen_reader = SettingPanels.test_every_control_has_a_name_for_the_screen_reader


class Asking(Home):
    """从点「开始」到真的开跑，真的外壳、真的清单，任务和卡面图样是假的。"""

    def setUp(self):
        super().setUp()
        from src.kibo import account, capture_plan, catch_skips
        from src.ui.panels import p_auto
        self.plan, self.skips, self.who = capture_plan, catch_skips, Mock(tag="甲号", now="甲号")
        self.enterContext(patch.object(capture_plan, "faces", return_value={}))
        self.enterContext(patch.object(account, "at", lambda: self.who))
        self.enterContext(patch.object(p_auto, "terrain_missing", lambda: ()))
        self.enterContext(patch.dict(capture_plan._tickets, clear=True))
        for path in (capture_plan.PATH, catch_skips.PATH, catch_cards.PATH):
            path.unlink(missing_ok=True)
        self.set_up()
        self.task.config.update({FOUND: GO, FOLLOW: True, CLIMB: True})
        controller = self.env.app.start_controller            # 真的点了开始，任务先排着队等游戏
        self.enterContext(patch.object(controller, "start", lambda task=None, *_a, **_k: (self.started.append(task), controller.pending.append(task))))
        self.addCleanup(controller.pending.clear)
        self.tick()

    def tickets(self):
        return [offer for offer, *_ in self.plan._tickets.values()]

    def again(self):
        """过了一秒，任务也停了，能再点一次开始。"""
        self.actions._run.started_at = 0
        self.started.clear()
        self.env.app.start_controller.pending.clear()
        self.task.enabled = False
        self.shell.state.tracker.trip = None                  # 刚才那一趟翻篇，按钮马上变回「开始跑图」
        self.tick()

    def test_the_game_does_not_open(self):
        """点过头、游戏没打开成：下一拍就把凭证收回，从旧任务列表、计划任务开的那一趟拿不到。"""
        self.tap(self.start.go)
        self.tap(self.start.go)
        self.assertEqual(1, len(self.tickets()))
        self.tick()
        self.assertEqual(1, len(self.tickets()), "还在等游戏，先留着")
        self.env.app.start_controller.pending.clear()
        self.tick()
        self.assertEqual(("", []), (self.task.cards, self.tickets()))

    def test_yes_starts_with_a_ticket(self):
        self.tap(self.start.go)
        self.assertEqual([], self.started, "还没点头，什么都不开始")
        self.assertEqual([], self.tickets())
        self.assertTrue(self.start.cards.isVisible())
        self.tap(self.start.go)
        self.assertEqual([self.task], self.started)
        offer = self.plan.peek(self.task.cards)
        self.assertEqual(("这一趟路上碰到的特殊奇波", 3, 10), (offer.who, offer.each, offer.most))
        self.assertFalse(self.start.cards.isVisible())

    def test_just_record_starts_without_one(self):
        self.tap(self.start.go)
        self.tap(self.start.second)
        self.assertEqual(([self.task], "", []), (self.started, self.task.cards, self.tickets()))

    def test_not_now_starts_nothing(self):
        self.tap(self.start.go)
        self.tap(self.start.cards_no)
        self.assertEqual(([], []), (self.started, self.tickets()))
        self.assertEqual("开始跑图", self.start.go.text())

    def test_nobody_is_asked_when_only_recording(self):
        for value in ("记录并继续", "记录并停止"):
            self.task.config[FOUND] = value
            self.tick()
            self.tap(self.start.go)
            self.assertEqual(([self.task], ""), (self.started, self.task.cards))
            self.again()

    def test_without_terrain_it_just_records(self):
        from src.ui.panels import p_auto
        self.task.config["整图地图"] = "两图都跑"
        with patch.object(p_auto, "terrain_missing", lambda: ("新芽山谷", "弗利斯城邦")):
            self.tap(self.start.go)
        self.assertEqual(([self.task], ""), (self.started, self.task.cards), "落不了地，不拿清单烦他")

    def test_one_map_without_terrain_still_asks(self):
        """两张都跑、只缺一张的地形：有地形的那张照样去抓，清单上写明缺的那张只记不抓。"""
        from src.ui.panels import p_auto
        self.task.config["整图地图"] = "两图都跑"
        with patch.object(p_auto, "terrain_missing", lambda: ("弗利斯城邦",)):
            self.tap(self.start.go)
            self.assertEqual([], self.started)
            self.assertIn("弗利斯城邦没有地形数据，那张图只记不抓。", self.start.cards_more.text())
            self.tap(self.start.go)
        self.assertEqual([self.task], self.started)
        self.assertTrue(self.task.cards)

    def test_every_way_of_starting_shows_the_list_first(self):
        from src.ui.ui_state import Button
        self.flown()
        ways = {"首页大按钮": lambda: self.tap(self.start.go), "从头跑": lambda: self.tap(self.start.second), "接着跑": lambda: self.shell.do(Button("", "resume_run", 3)),
                "别处的开始": lambda: self.shell.do(Button("", "start_run")), "重连以后": lambda: self.shell._do_reconnect(3), "重连以后从头": lambda: self.shell._do_reconnect(None)}
        for name, way in ways.items():
            for page in ("home", "map"):
                self.shell.go("home" if name in ("首页大按钮", "从头跑") else page)
                self.tick()
                way()
                self.tick()
                with self.subTest(name, page=page):
                    self.assertEqual(([], []), (self.started, self.tickets()))
                    self.assertTrue(self.start.cards.isVisible(), "清单摊在看得见的地方")
                self.tap(self.start.cards_no)

    def test_the_part_he_pressed_is_the_part_it_starts_from(self):
        self.flown()
        self.tap(self.start.go)
        self.tap(self.start.go)
        self.assertEqual(([self.task], 3), (self.started, self.task.config["从第几段开始"]))
        self.assertTrue(self.task.cards)

    def test_changed_while_it_was_open(self):
        """摊着的时候名单、张数变了：照新的重列，照旧的那一下同意不算。"""
        self.tap(self.start.go)
        old = self.start.go.press
        self.skips.save(self.skips.Skips(frozenset({"闪光"})))
        self.shell.do(old)                                                   # 正好在变的那一刻点下去
        self.assertEqual(([], []), (self.started, self.tickets()))
        self.assertIn("所有奇波的闪光", self.start.cards_told.text())
        self.assertIn("名单、张数或者指定的卡刚变过，重新看一眼。", words(self.start))
        self.task.config[self.plan.PER_DAY] = 4
        self.shell.beat()
        self.assertIn("最多 4 张", self.start.cards_told.text())
        self.tap(self.start.go)
        offer, = self.tickets()
        self.assertEqual((4, frozenset({"闪光"})), (offer.most, offer.skips.every))

    def test_picked_cards_are_on_the_list(self):
        """指定了卡的，清单上写出来，点头的那一份带着；摊着的时候改了要重新看。"""
        self.assertTrue(catch_cards.save(catch_cards.Picks((pick("异色"),))))
        self.tap(self.start.go)
        self.assertIn("指定了卡的：加多利的异色用「闪耀的星结卡」。", self.start.cards_told.text())
        old = self.start.go.press
        catch_cards.save(catch_cards.Picks((pick("异色", "1000009"),)))
        self.shell.do(old)
        self.assertEqual(([], []), (self.started, self.tickets()))
        self.assertIn("加多利的异色用「无瑕的星结卡」", self.start.cards_told.text())
        self.tap(self.start.go)
        offer, = self.tickets()
        self.assertEqual((catch_cards.Picks((pick("异色", "1000009"),)), False), (offer.picks, "1000009" in offer.cards))

    def test_picked_cards_that_cannot_be_read(self):
        catch_cards.PATH.write_text("坏的", "utf-8")
        self.tap(self.start.go)
        self.assertIn(catch_cards.UNREAD, words(self.start))
        self.tap(self.start.go)
        self.assertEqual(([self.task], "", []), (self.started, self.task.cards, self.tickets()))

    def test_no_longer_catching_closes_it(self):
        self.tap(self.start.go)
        self.task.config[FOUND] = "记录并继续"
        self.shell.beat()
        settle()
        self.assertFalse(self.start.cards.isVisible())
        self.assertEqual("开始跑图", self.start.go.text())

    def test_says_why_there_is_no_list(self):
        self.skips.PATH.write_text("坏的", "utf-8")
        self.tap(self.start.go)
        self.assertIn("不抓的名单读不出来，先一只都不抓。", words(self.start))
        self.assertFalse(self.start.second.isVisible())
        self.tap(self.start.go)
        self.assertEqual(([self.task], "", []), (self.started, self.task.cards, self.tickets()))

    def test_did_not_start_no_ticket_is_left(self):
        self.tap(self.start.go)
        with patch.object(self.actions, "_refusal", lambda _task: "busy"):
            self.tap(self.start.go)
        self.assertEqual(([], []), (self.started, self.tickets()))
        self.assertIn("已经在跑了" if "已经在跑了" in self.says() else self.says()[-1], self.says())

    def test_a_small_strip_grows_first(self):
        frame = self.out(self.start)
        frame.resize(320, 200)
        settle()
        self.assertTrue(self.start.tiny)
        self.tap(self.start.mini_go)
        self.assertFalse(self.start.tiny)
        self.assertTrue(self.start.cards.isVisible() and inside(self.start, self.start.cards_no))

    def test_leads_to_the_list_even_in_simple(self):
        self.tap(self.start.go)
        self.tap(self.start.cards_change)
        self.assertEqual("auto", self.shell.bench.current)
        self.assertTrue(self.shell.widgets["auto/catchset"].isVisible())
        self.assertEqual("simple", self.window._kibo_mode.current, "不替人换模式")
        self.assertEqual([], self.started)

    def test_paused_goes_on_without_asking(self):
        self.task.enabled = self.task.running = self.task.paused = True
        self.task.unpause = Mock()
        self.assertEqual("", self.actions.resume_run())
        self.task.unpause.assert_called_once_with()

    def test_an_agent_starts_without_a_ticket(self):
        """AI 开的那一趟不问，也不带凭证：没有人看过清单。"""
        self.task.cards = "上一回剩下的"
        self.assertEqual("", self.actions.fly_map("新芽山谷", window=self.window))
        self.assertEqual(([self.task], "", []), (self.started, self.task.cards, self.tickets()))
        self.assertFalse(self.start.cards.isVisible())

    def test_listing_is_quick(self):
        """摊着的时候每一拍都重列一遍，不能卡界面。"""
        import time
        self.tap(self.start.go)
        begun = time.perf_counter()
        for _ in range(10):
            self.shell._keep_cards()
        self.assertLess((time.perf_counter() - begun) / 10, .02)


class FoundTests(Home):
    """「今天的发现」里，去抓过的那几只写着怎么样了。"""
    tabs = [env.HOME, env.MAP]

    def test_tags_and_the_whole_sentence(self):
        from src.kibo.kibo_marks import KiboMarks
        from src.ui.panels import p_found
        store = KiboMarks(Path("user_data/marks_test.json"))
        self.addCleanup(lambda: Path("user_data/marks_test.json").unlink(missing_ok=True))
        ids = [store.observe("xysg", 1000 + 400 * i, 1000, False)["id"] for i in range(4)]
        for id, how in zip(ids, ("caught", "gone", "spared")):
            store.note_catch(id, how, f"{how} 那一句。")
        finds = {one.id: one for one in p_found.today_of(store)}
        said = p_found.find_list("今天的发现").rows.said
        self.assertEqual(["，已经抓到了", "，它跑了", "，留给你的"], [said(finds[id]).removeprefix(finds[id].said) for id in ids[:3]])
        self.assertEqual(("", "", finds[ids[3]].said), (finds[ids[3]].caught, finds[ids[3]].told, said(finds[ids[3]])), "没去抓过的照旧")
        page = Mock(today=finds[ids[0]].day)
        page.maps.currentData.return_value = page.days.currentData.return_value = None
        page.still.isChecked.return_value = True
        self.assertEqual([ids[2], ids[3]], [id for id in ids if p_found.HistoryPanel._keeps(page, finds[id])], "抓到了的、跑了的不在了")
        page.still.isChecked.return_value = False
        self.assertEqual(ids, [id for id in ids if p_found.HistoryPanel._keeps(page, finds[id])])
        from src.ui.panels import Feed
        from src.ui.ui_state import view
        one, f = p_found.OnePanel(), facts()
        one.resize(420, 500)
        one.show()
        self.addCleanup(one.deleteLater)
        for id in ids:
            one.feed(Feed(view(f), f, find=finds[id]))
            self.assertEqual(finds[id].told, one.told.text())
            self.assertEqual(bool(finds[id].told), one.told.isVisible())


if __name__ == "__main__":
    unittest.main()
