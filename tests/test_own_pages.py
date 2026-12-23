"""进阶里的「加面板」和自己建页：右边那一列点一下、拖进来就加上；新建、改名、排先后、藏起来、删掉，都能撤销，关了再开还在。
简易里一样都没有。"""
import json
import unittest

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid
from unittest.mock import patch

from tests import _floating_env as env
from tests.test_drag import Pull

load_tests = env.own_process(__name__)


class Advanced(Pull):
    mode = "advanced"

    def setUp(self):
        super().setUp()
        self.drawer, self.pages, self.nav = self.shell.drawer, self.shell.pages, self.shell.nav

    def names_shown(self):
        """左栏上看得见的页名，从上到下，和眼前的位置一致。"""
        env.pump(.02)                                             # 重新排过的要转两圈才摆到位
        items = [self.nav.item(key) for key in self.shown_nav()]
        self.assertEqual(items, sorted(items, key=lambda item: item.mapTo(self.nav, QPoint(0, 0)).y()), "先后和位置对不上")
        return [item.text() for item in items]

    def menu(self, page):
        """在页名上点右键出来的几项：{字: 那一项}。"""
        item = self.nav.item(page)
        with patch.object(type(self.host.menu), "popup", create=True):
            at = item.rect().center()
            QApplication.sendEvent(item, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at, item.mapToGlobal(at)))
        return {action.text(): action for action in self.host.menu.actions()}

    def pick(self, page, words):
        action = self.menu(page)[words]
        self.assertTrue(action.isEnabled(), words)
        action.trigger()
        env.pump()

    def answer(self, name=None, ok=True):
        """答那个问名字的框。"""
        dialog = self.pages.asking
        if name is not None:
            dialog.edit.setText(name)
        (dialog.ok_button if ok else dialog.cancel_button).clicked.emit()
        env.pump()

    def make(self, name="盯跑图"):
        self.nav.new.clicked.emit()
        self.answer(name)
        return self.bench.current

    def desktop(self):
        """假的后台桌面，已经登记成一页。"""
        class Desktop(QWidget):
            pass
        child = Desktop()
        child.setObjectName("child_session_page")
        child.view = env.NS(is_connected=False)
        self.window.child_session_tab = child
        self.window.add_page(child, "monitor", "子会话", "run")
        return child

    def reopen(self):
        self.host.save()
        self.window._kibo_mode.prefs.opened()
        env.reopened()
        self.task.config, self.task.default_config = {}, {}
        self.rebuild()
        self.shell = self.window._kibo_shell
        self.host, self.bench, self.carry, self.card, self.strip = self.shell.host, self.shell.bench, self.shell.carry, self.shell.edit.card, self.shell.host.strip
        self.drawer, self.pages, self.nav, self.steps = self.shell.drawer, self.shell.pages, self.shell.nav, self.host.history.steps
        self.size(1280, 800)
        self.shell.arrange()
        env.pump(.05)


class Adding(Advanced):
    """「加面板」那一列。"""

    def open_drawer(self):
        self.unlock()
        self.tap(self.strip.add_button)
        self.assertTrue(self.drawer.isVisible())

    def test_the_frame_fits_what_was_just_added(self):
        """刚加进来的那块，字转过一圈才量得准有多高，旁边的跟着挪。闪的框要跟过去，不能圈住半块别的。"""
        self.open_drawer()
        self.drawer.put("calib")
        env.pump(.1)
        shell, hint = self.bench.shells["calib"], self.host.hint
        self.assertTrue(hint.flashing())
        around = QRect(shell.mapTo(self.window, QPoint(0, 0)), shell.size()).adjusted(-5, -5, 5, 5)
        self.assertEqual(around & QRect(self.bench.mapTo(self.window, QPoint(0, 0)), self.bench.size()).adjusted(-5, -5, 5, 5), hint.geometry())

    def test_the_frame_goes_around_the_whole_block(self):
        """带人去看一块：框圈住整块，连标题那一行，不从中间穿过去。"""
        self.shell.flash(self.block("home/last"))
        shell = self.bench.shells["last"]
        self.assertEqual(QRect(shell.mapTo(self.window, QPoint(0, 0)), shell.size()).adjusted(-5, -5, 5, 5), self.host.hint.geometry())

    def test_no_stub_of_a_sentence_in_a_narrow_window(self):
        """窗口窄得那句话只剩一两个字，就不写了，也不挤掉按钮。"""
        self.size(640, 760)
        self.unlock()
        self.bench.set_shown("watch", False)
        env.pump(.02)
        text = self.strip.text
        self.assertTrue(text.text() == "" or text.width() >= 80, (text.text(), text.width()))
        for button in (self.strip.add_button, self.strip.hidden_button, self.strip.out_button, self.strip.undo_button, self.strip.all_button, self.strip.reset_button):
            self.assertTrue(button.isVisible() and self.strip.rect().contains(button.geometry()), button.accessibleName())

    def test_only_in_advanced_and_only_while_adjusting(self):
        self.assertFalse(self.drawer.isVisible())
        self.open_drawer()
        self.assertEqual(320, self.drawer.width())
        self.assertEqual(self.window.width(), self.nav.width() + self.bench.width() + 320)
        self.tap(self.drawer.shut_button)
        self.assertFalse(self.drawer.isVisible())
        self.tap(self.strip.add_button)
        self.tap(self.strip.add_button)
        self.assertFalse(self.drawer.isVisible(), "再点一次就收")
        self.tap(self.strip.add_button)
        self.tap(self.host.lock_button)
        self.assertFalse(self.drawer.isVisible(), "锁上就收")
        self.window._kibo_mode.choose("simple")
        self.unlock()
        self.assertFalse(self.strip.add_button.isVisible() or self.nav.new.isVisible())

    def test_every_block_is_listed_once_under_its_page(self):
        self.open_drawer()
        rows = {key for key, row in self.drawer.rows.items() if not row.isHidden()}
        self.assertEqual({key for key in self.bench.panels if self.shell.allowed(key)}, rows)
        self.assertEqual("home", self.drawer.rows["start"].home, "两页上都有的，归前面那一页")
        for key, row in self.drawer.rows.items():
            self.assertEqual(key in self.bench.shells, row.have.isVisibleTo(row), key)
            self.assertNotEqual(row.add.isVisibleTo(row), row.have.isVisibleTo(row))
            if not self.bench.panels[key].id.startswith("Child"):
                self.assertTrue(row.note, key)
        self.assertTrue(all(row.add.accessibleName() == f"加到这页：{row.name}" for row in self.drawer.rows.values()))
        self.assertEqual("还在做，现在用不了：看过多少、还没扫到的。做好以后自己会出现。", self.drawer.later.text())
        self.assertFalse(self.drawer.later.isHidden())
        self.drawer.find.setText("发现")
        self.assertTrue(self.drawer.later.isHidden())

    def test_one_press_adds_it_at_the_end(self):
        self.open_drawer()
        before = self.shapes()
        self.drawer.rows["calib"].add.clicked.emit()
        env.pump()
        self.assertEqual([*before[:-1], [*before[-1], "calib"]], self.shapes())
        self.assertTrue(self.bench.shells["calib"].isVisible() and self.host.hint.flashing())
        self.assertTrue(self.drawer.rows["calib"].here and self.drawer.isVisible(), "加了不收，能接着加")
        self.assertEqual(1, len(self.steps))
        self.tap(self.strip.undo_button)
        self.assertEqual(before, self.shapes())
        self.assertFalse(self.drawer.rows["calib"].here)
        self.shell.go("auto")
        env.pump()
        self.assertTrue(self.drawer.rows["calib"].here and not self.drawer.rows["today"].here, "翻了页，照新的一页写")

    def test_the_page_that_was_there_keeps_most_of_the_room(self):
        """整页搬来的旁边新开一栏：原来那块还占大头，不会被挤成窄窄一条。自己建的页，两栏一样宽。"""
        from src.ui.panels.bench import Spot
        self.size(2200, 1200)
        for page, least in (("log", .6), ("map", .6)):
            self.shell.go(page)
            self.bench.add("today", Spot(1, 0, True))
            wide = [column.rect.width() for column in self.bench.columns]
            self.assertGreater(wide[0] / sum(wide), least, (page, wide))
        self.make()
        self.bench.add("last", Spot(1, 0, True))
        wide = [column.rect.width() for column in self.bench.columns]
        self.assertAlmostEqual(wide[0], wide[1], delta=2)

    def test_opening_it_does_not_flatten_the_page(self):
        """右边拉出来以后台面窄了，会临时并栏。这时候加一块，收回去以后他原来的几栏还在。"""
        self.size(1500, 900)
        before = self.shapes()
        self.open_drawer()
        self.assertLess(len(self.shapes()), len(before) + 1)
        self.drawer.rows["bag"].add.clicked.emit()
        env.pump()
        self.tap(self.drawer.shut_button)
        self.assertEqual([*before[:-1], [*before[-1], "bag"]], self.shapes())

    def test_first_move_with_it_open(self):
        """开着这一列，头一回动首页：眼前是几栏，记下的就是几栏。拖缝跟着手走，挪一块落在看到的地方。"""
        for size in ((1920, 1032), (1600, 900), (1366, 768), (1280, 800)):
            with self.subTest(size):
                self.shell.reset()
                self.drawer.shut()
                self.size(*size)
                self.host.set_unlocked(True)
                self.drawer.open()
                env.pump()
                before, gap = self.shapes(), self.bench.gaps[0]
                wide = [column.rect.width() for column in self.bench.columns]
                spare = [wide[c] - max(self.bench.panels[key].min_w for key in before[c]) for c in (0, 1)]       # 两边各还能让出多少
                far = -min(30, spare[0]) if spare[0] >= spare[1] else min(30, spare[1])
                self.assertGreater(abs(far), 8, "窄得拖不动的不算")
                middle = gap.mapToGlobal(gap.rect().center())
                env.pull(gap, gap.rect().center(), [middle + QPoint(far // 2, 0), middle + QPoint(far, 0)])
                env.pump()
                self.assertEqual(before, self.shapes())
                self.assertAlmostEqual(wide[0] + far, self.bench.columns[0].rect.width(), delta=3, msg="缝跟着手走")
                self.shell.reset()
                env.pump()
                c = next(c for c, keys in reversed(list(enumerate(before))) if len(keys) > 1)
                self.bench.nudge(before[c][-1], "up")
                env.pump()
                want = [list(keys) for keys in before]
                want[c][-2:] = reversed(want[c][-2:])
                self.assertEqual(want, self.shapes())

    def test_in_this_page_means_you_can_see_it(self):
        """窗口不大，没动过的首页上没有大地图：不能说它「已经在这页」，点了真加得上。"""
        self.open_drawer()
        self.assertNotIn("map", self.bench.shells)
        row = self.drawer.rows["map"]
        self.assertFalse(row.here)
        row.add.clicked.emit()
        env.pump()
        self.assertTrue(row.here and self.bench.shells["map"].isVisible())

    def test_enter_twice_adds_one(self):
        """只用键盘：加完那个按钮藏起来了，焦点不能落到下一行的「加到这页」上，不然再按一下回车又多一块。锁上了就回到「调整界面」。"""
        self.open_drawer()
        self.window.activateWindow()
        before = self.shapes()
        self.drawer.rows["calib"].add.setFocus()
        self.key(self.window.focusWidget(), Qt.Key.Key_Return)
        added = self.shapes()
        self.assertNotEqual(before, added)
        self.assertIs(self.drawer.rows["calib"], self.window.focusWidget())
        self.key(self.window.focusWidget(), Qt.Key.Key_Return)
        self.assertEqual((added, 1), (self.shapes(), len(self.steps)))
        self.host.set_unlocked(False)
        env.pump()
        self.assertIs(self.host.lock_button, self.window.focusWidget())
        self.assertFalse(self.drawer.isVisible())

    def test_where_it_lands_can_be_seen(self):
        """往一整块的页上拖：没分栏也画蓝线，看得出落在它上面还是下面。整页在外面的，走到说明上就写明先放回来。"""
        self.size(1160, 800)
        self.shell.go("map")
        self.open_drawer()
        self.assertFalse(self.bench._fits("today"), "要窄到放不下再多一栏")
        row = self.drawer.rows["today"]
        self.pull(row, QPoint(20, 10), self.at(self.bench.width() // 2, 60), release=False)
        line = self.carry.line
        seen = lambda: self.bench.rect().contains(QRect(self.bench.mapFrom(self.window, line.pos()), line.size()))
        above = line.y()
        self.assertTrue(line.isVisible() and seen(), "拖到上半边")
        env.pointer(row, QEvent.Type.MouseMove, glob=self.at(self.bench.width() // 2, self.bench.height() - 60))
        self.assertTrue(line.isVisible() and seen() and line.y() > above, "拖到下半边")
        self.drop(row)
        self.assertEqual([["map", "today"]], self.shapes())
        self.shell.go("home")
        self.whole()
        self.pull(self.drawer.rows["bag"], QPoint(20, 10), self.at(300, 300), release=False)
        self.assertEqual("这一页在外面的小窗里，先放回来再加。", self.words())
        self.assertFalse(line.isVisible())
        self.drop(self.drawer.rows["bag"])

    def test_looking_for_one(self):
        self.open_drawer()
        shown = lambda: [key for key, row in self.drawer.rows.items() if not row.isHidden()]
        self.drawer.find.setText("  灵敏度 ")
        self.assertEqual(["calib"], shown())
        self.assertEqual(["auto"], [key for key, head in self.drawer.heads.items() if not head.isHidden()])
        self.drawer.find.setText("ai")
        self.assertIn("myai", shown(), "名字里写的是大写的 AI，打小写也要搜得到")
        self.drawer.find.setText("没有这种东西")
        self.assertEqual([], shown())
        self.assertTrue(self.drawer.none.isVisible())
        self.drawer.find.setText("发现")
        self.assertIn("today", shown())
        self.assertIn("history", shown())

    def test_pulled_onto_the_page(self):
        self.open_drawer()
        row = self.drawer.rows["bag"]
        self.drawer.area.ensureWidgetVisible(row)
        env.pump()
        self.pull(row, QPoint(20, 10), self.on("today", 60, 20), release=False)
        self.assertEqual(("松手就放在蓝线这里", "读背包", True), (self.words(), self.carry.tag.title, self.carry.line.isVisible()))
        env.pointer(row, QEvent.Type.MouseMove, glob=self.outside)
        self.assertEqual(("拖到左边那一片再松手", False), (self.words(), self.carry.line.isVisible()), "从这里不能直接拖成小窗")
        env.pointer(row, QEvent.Type.MouseMove, glob=self.on("today", 60, 20))
        self.drop(row)
        c, i = self.bench.where("today")
        self.assertEqual((c, i - 1), self.bench.where("bag"))
        self.assertEqual((1, []), (len(self.steps), self.names()))
        self.calm()
        before = self.shapes()
        self.pull(self.drawer.rows["bag"], QPoint(20, 10), self.on("today", 60, 20))
        self.assertEqual(before, self.shapes(), "已经在这页的拖不动")
        row = self.drawer.rows["team"]
        for give_up in (self.outside, None):
            self.pull(row, QPoint(20, 10), give_up or self.on("today", 60, 20), release=False)
            if give_up is None:
                self.escape()
            self.drop(row)
            self.assertEqual(before, self.shapes())
        self.assertEqual(1, len(self.steps))

    def test_onto_a_page_that_is_one_big_block(self):
        """往「地图」这种一整块的页上加：旁边新开一栏，大地图也有了标题，能挪。"""
        self.size(1500, 900)
        self.shell.go("map")
        self.open_drawer()
        self.pull(self.drawer.rows["today"], QPoint(20, 10), self.at(self.bench.width() - 60, 300))
        self.assertEqual([["map"], ["today"]], self.shapes())
        self.assertTrue(self.bench.shells["map"].head.isVisible())
        self.tap(self.strip.undo_button)
        self.assertEqual([["map"]], self.shapes())
        self.assertFalse(self.bench.shells["map"].head.isVisible())

    def test_moved_over_pages_get_enough_room(self):
        """整页搬来的旧页面挤进一栏，至少有它自己要的那么宽，不然右边一截被切掉、点不到。"""
        for key, spec in list(self.bench.panels.items()):
            if spec.old:
                self.shell.go(self.shell.page_with(key))
                env.pump()
                self.assertGreaterEqual(spec.min_w, self.block(key).minimumSizeHint().width(), key)

    def test_page_outside_has_no_place_for_it(self):
        self.whole()
        self.open_drawer()
        before = len(self.steps)
        self.drawer.rows["bag"].add.clicked.emit()
        self.assertIn("这一页在外面的小窗里，先放回来再加。", [self.strip.text.full, *self.says()])
        self.assertEqual(before, len(self.steps))


class Own(Advanced):
    """自己建的页。"""

    def test_made_filled_and_kept(self):
        self.nav.new.clicked.emit()
        self.nav.new.clicked.emit()                               # 连点两下只开一个
        dialog = self.pages.asking
        self.assertEqual(("我的页", 8, True), (dialog.edit.text(), dialog.edit.maxLength(), dialog.edit.hasSelectedText()))
        dialog.edit.setText("   ")
        self.assertFalse(dialog.ok_button.isEnabled(), "空的不收")
        dialog.edit.setText(" 盯跑图 ")
        self.key(dialog.edit, Qt.Key.Key_Return)                  # 在格子里按回车就是「就叫这个」
        self.assertIsNone(self.pages.asking)
        self.assertEqual(("my-1", [["today"]]), (self.bench.current, self.shapes()))
        self.assertTrue(self.host.unlocked and self.drawer.isVisible())
        self.assertIn("盯跑图", self.names_shown())
        self.assertGreater(self.names_shown().index("盯跑图"), self.names_shown().index("首页"))
        self.assertEqual(1, len(self.steps))
        self.drawer.rows["start"].add.clicked.emit()
        self.drawer.rows["log"].add.clicked.emit()
        env.pump()
        shape = self.shapes()
        self.assertEqual({"today", "start", "log"}, {key for keys in shape for key in keys})
        self.assertTrue(self.block("my-1/start").isVisible(), "这一页有自己的一份「开始跑图」")
        self.reopen()
        self.assertIn("盯跑图", self.names_shown())
        self.shell.go("my-1")
        self.assertEqual(shape, self.shapes())

    def test_said_no(self):
        before = self.names_shown()
        self.nav.new.clicked.emit()
        self.key(self.pages.asking, Qt.Key.Key_Escape)
        env.pump()
        self.assertIsNone(self.pages.asking)
        self.assertEqual((before, []), (self.names_shown(), self.steps))

    def test_undo_takes_the_page_away(self):
        before = self.names_shown()
        self.make()
        self.host.history.undo()
        env.pump()
        self.assertEqual((before, "home"), (self.names_shown(), self.bench.current))
        self.assertNotIn("my-1", self.bench.pages)
        self.assertEqual([], [slot for slot in (*self.bench.made, *self.shell.widgets) if slot.startswith("my-")])
        self.assertEqual("my-1", self.make("再来"))

    def test_deleted_with_what_is_outside_and_brought_back(self):
        self.make()
        self.bench.add("start")
        env.pump()
        shape = self.shapes()
        frame = self.out(self.block("my-1/today"), user=True)
        frame.setGeometry(1400, 300, 420, 360)
        env.pump()
        self.pick("my-1", "删掉这一页")
        self.assertEqual(([], "home"), (self.names(), self.bench.current))
        self.assertNotIn("盯跑图", self.names_shown())
        self.assertTrue(any("删掉了。" in one for one in [self.strip.text.full, *self.says()]))
        self.assertTrue(self.block("home/today").isVisible())
        self.host.history.undo()
        env.pump()
        self.assertIn("盯跑图", self.names_shown())
        self.shell.go("my-1")
        self.assertEqual((shape, ["panel:today"]), (self.shapes(), self.names()))
        self.assertEqual((1400, 300), (self.host.windows()[0].x(), self.host.windows()[0].y()))

    def test_not_deleted_while_a_question_is_open(self):
        from ok.ui.qt.kit.dialogs import Dialog
        self.make()
        frame = self.out(self.block("my-1/today"), user=True)
        dialog = Dialog(frame, "真的吗")
        dialog.open()
        self.pick("my-1", "删掉这一页")
        self.assertIn("my-1", self.bench.pages)
        self.assertEqual(["panel:today"], self.names())
        dialog.reject()

    def test_undone_while_a_question_is_open(self):
        """整页在外面、上面有个问题没回答，回主窗口一路撤销到新建那一步：先收掉问题再去掉这一页。不能留下一个关不掉的空壳，别的块也得照常动。"""
        from ok.ui.qt.kit.dialogs import Dialog
        self.make()
        self.bench.add("start")
        env.pump()
        frame = self.whole("my-1")
        dialog = Dialog(frame, "真的吗")
        dialog.open()
        wrong = []
        with patch("sys.excepthook", lambda *error: wrong.append(error)):       # 信号里出的错 Qt 只打印，收着看
            while self.host.history.undo():
                pass
            env.pump(.05)
            self.shell.beat()
        self.assertEqual([], wrong)
        self.assertEqual(([], False, False), (self.names(), "my-1" in self.bench.pages, frame.isVisible()))
        self.shell.go("home")
        self.assertTrue(self.block("home/today").isVisible())

    def test_reset_keeps_it(self):
        """「全部恢复」不删他自己建的页，里面摆的也留着；「只恢复这一页」回到刚建好时。"""
        self.make()
        self.bench.add("start")
        self.bench.add("last")
        env.pump()
        shape = self.shapes()
        self.shell.reset()
        env.pump()
        self.assertIn("盯跑图", self.names_shown())
        self.shell.go("my-1")
        self.assertEqual(shape, self.shapes())
        self.shell.reset(page="my-1")
        self.assertEqual([["today"]], self.shapes())

    def test_out_as_a_whole(self):
        self.make()
        self.bench.add("start")
        env.pump()
        frame = self.whole("my-1")
        self.assertEqual((["page:my-1"], "盯跑图"), (self.names(), frame.name))
        self.pages.rename("my-1")
        self.answer("看着跑")
        self.assertEqual(("看着跑", "看着跑  ↗", "「看着跑」在外面的小窗里"), (frame.name, self.nav.item("my-1").text(), self.bench.note.head.text()))
        self.host.history.undo()
        env.pump()
        self.assertEqual("盯跑图", frame.name)

    def test_arrow_on_a_page_of_one_block(self):
        """刚建好、只有一块的页，整页拿出去：左栏标的是它，不是首页。放回来时闪的也是它。"""
        self.make()
        self.whole("my-1")
        marked = lambda: [key for key in self.nav.keys() if "↗" in self.nav.item(key).text()]
        self.assertEqual((["my-1"], {"my-1"}), (marked(), self.host.pages_out()))
        page = self.block("my-1/today")
        self.assertIs(self.nav.item("my-1"), self.host._item(self.host._key(page)))
        self.host.dock(page)
        env.pump()
        self.assertEqual([], marked())
        self.pages.board.pages["my-1"] = [[4, ["log"]]]
        self.bench.lay()
        self.out(self.block("log"), user=True)
        self.assertEqual(["log", "my-1"], sorted(marked()), "全软件只有一份的，两页上都没了")

    def test_the_desktop_never_moves_while_connected(self):
        """整页在外面、里面的后台桌面连着：换成简易、撤销、全部恢复，都不能把它搬回主窗口。断开以后照样放得回来。"""
        child = self.desktop()
        slot = self.host.slot(child)
        for page, act in (("my-1", "简易"), ("my-1", "撤销"), ("home", "简易"), ("home", "全部恢复")):
            with self.subTest(page, act=act):
                if page == "my-1":
                    self.make()
                else:
                    self.shell.go("home")
                self.assertTrue(self.bench.add(slot))
                env.pump()
                frame = self.whole(page)
                self.assertTrue(frame.isAncestorOf(child))
                child.view.is_connected = True
                count = len(self.steps)
                if act == "简易":
                    self.window._kibo_mode.choose("simple")
                elif act == "撤销":
                    self.assertFalse(self.host.history.undo())
                    self.assertEqual((count, True), (len(self.steps), any(slot in keys for _w, keys in self.pages.board.pages["my-1"])), "更早的那一步不能悄悄退掉")
                    self.assertIn("连着的时候先不能放回去", self.says(frame))
                else:
                    self.shell.reset()
                env.pump()
                self.assertEqual((True, [f"page:{page}"]), (frame.isAncestorOf(child), self.names()))
                self.assertFalse(self.host.dock(self.host.wholes[page]), "摆法里没有它了，它还在这个小窗里，一样放不回来")
                child.view.is_connected = False
                self.window._kibo_mode.choose("advanced")
                self.host.dock_all()
                env.pump()
                self.assertEqual((False, []), (frame.isAncestorOf(child), self.names()))
                self.shell.reset()
                if "my-1" in self.bench.pages:
                    self.pages.delete("my-1")
                env.pump()

    def test_the_desktop_stays_put_while_connected(self):
        """后台桌面加进了自己的页：连着的时候，这一整页也不能拿出去；拿出去以后才连上的，放不回来，也删不掉这一页。"""
        child = self.desktop()
        self.make()
        self.bench.add(self.host.slot(child))
        env.pump()
        child.view.is_connected = True
        self.host.strip.refresh()
        self.assertFalse(self.strip.out_button.isEnabled())
        self.assertEqual(["连着的时候先不能拿出去"], [words for words in self.menu("my-1") if "连着" in words])
        self.assertIsNone(self.host.detach(self.host._on_page("my-1"), user=True))
        self.assertEqual([], self.names())
        child.view.is_connected = False
        self.whole("my-1")
        child.view.is_connected = True
        self.assertFalse(self.host.dock(self.host._on_page("my-1")))
        self.pick("my-1", "删掉这一页")
        self.assertEqual((["page:my-1"], True), (self.names(), "my-1" in self.bench.pages))
        child.view.is_connected = False
        self.assertTrue(self.host.dock(self.host._on_page("my-1")))

    def test_simple_mode_does_not_show_it_for_one_block(self):
        """从自己建的页拿出去的「今天的发现」，换成简易还在外面，因为简易里也有它。那一页不能因此在左栏里冒出来。"""
        self.make()
        self.out(self.block("my-1/today"), user=True)
        self.assertIn("my-1", self.host.pages_out())
        self.window._kibo_mode.choose("simple")
        env.pump()
        self.assertEqual((["panel:today"], False), (self.names(), "my-1" in self.shown_nav()))
        self.window._kibo_mode.choose("advanced")
        env.pump()
        self.assertTrue("my-1" in self.shown_nav() and "my-1" in self.host.pages_out())

    def test_simple_mode_does_not_see_it(self):
        self.make()
        self.window._kibo_mode.choose("simple")
        env.pump()
        self.assertNotIn("盯跑图", self.names_shown())
        self.assertEqual("home", self.bench.current)
        self.assertEqual(["整页拿出去"], list(self.menu("home")))
        self.window._kibo_mode.choose("advanced")
        env.pump()
        self.assertIn("盯跑图", self.names_shown())

    def test_names_are_never_read_as_anything_else(self):
        """名字原样写：尖括号不当成格式，碰巧和哪句话的编号一样也不翻译。"""
        for name in ("<b>粗", "nav.home", "{name}"):
            self.pages.rename("found")
            self.answer(name)
            self.assertEqual(name, self.nav.item("found").text())
            self.assertEqual(Qt.TextFormat.PlainText, self.nav.item("found").text_label.textFormat())
            self.shell.go("found")
            self.host.set_unlocked(True)
            self.assertEqual(f"整页拿出去：{name}", self.strip.out_button.accessibleName())


class LeftColumn(Advanced):
    """改名、排先后、藏起来。"""

    def test_what_each_page_offers(self):
        usual = ["整页拿出去", "改名", "往上移", "往下移"]
        self.assertEqual([*usual, "从左边藏起来"], list(self.menu("found")))
        self.assertEqual(usual, list(self.menu("home")), "首页不能藏")
        self.assertEqual(["整页拿出去"], list(self.menu("setting")))
        self.make()
        self.assertEqual([*usual, "从左边藏起来", "删掉这一页"], list(self.menu("my-1")))
        self.assertFalse(self.menu("home")["往上移"].isEnabled())
        self.assertFalse(self.menu("my-1")["往下移"].isEnabled(), "自己建的排在最后")

    def test_up_and_down(self):
        before = self.names_shown()
        self.pick("found", "往上移")
        after = self.names_shown()
        i = before.index("发现")
        self.assertEqual([*before[:i - 1], before[i], before[i - 1], *before[i + 1:]], after)
        self.assertEqual(1, len(self.steps))
        self.reopen()
        self.assertEqual(after, self.names_shown())
        self.pick("found", "往下移")
        self.assertEqual(before, self.names_shown())
        self.shell.reset()
        env.pump()
        self.assertEqual((before, []), (self.names_shown(), self.pages.board.order))

    def test_one_step_is_one_place(self):
        """左栏下面还有没登记的页（框架自带的、导入的脚本）：自己建的往上移一下就是一位，往下也移得动。"""
        for name in ("脚本", "模板"):
            self.window.add_page(QWidget(), "file", name, "run")
        self.make()
        names = self.names_shown()
        at = names.index("盯跑图")
        self.assertEqual(["脚本", "模板"], names[at + 1:at + 3])
        self.pick("my-1", "往上移")
        moved = [*names[:at - 1], names[at], names[at - 1], *names[at + 1:]]
        self.assertEqual(moved, self.names_shown())
        self.pick("my-1", "往下移")
        self.assertEqual(names, self.names_shown())
        self.pick("my-1", "往下移")
        self.assertEqual([*names[:at], names[at + 1], names[at], *names[at + 2:]], self.names_shown())
        self.window.add_page(QWidget(), "file", "后来导入的", "run")
        late = next(key for key in self.nav.keys() if self.nav.item(key).text() == "后来导入的")
        before = self.names_shown()
        self.pick(late, "往上移")
        i = before.index("后来导入的")
        self.assertEqual([*before[:i - 1], before[i], before[i - 1], *before[i + 1:]], self.names_shown())

    def test_pages_without_a_name_are_remembered(self):
        """框架自带的「模板」、导入的插件没有自己的编号，框架给的带着内存地址，每次打开都不一样。照那个记，关了再开全忘了。"""
        class Plugin(QWidget):
            pass
        kept = []
        def bring():
            page, other = QWidget(), Plugin()
            self.window.template_tab = page
            kept.extend((page, other))                                     # 都留着，下一回的内存地址一定不一样
            for one, name in ((page, "模板"), (other, "我的/插件")):
                self.window.add_page(one, "file", name, "run")
            env.pump()
            return self.host.slot(page), self.host.slot(other)
        first = bring()
        self.make()
        self.bench.add(first[1])
        shape = self.shapes()
        self.pick(first[0], "从左边藏起来")
        self.pages.rename(first[1])
        self.answer("常用的")
        self.pick(first[1], "往上移")
        order = self.names_shown()
        self.reopen()
        self.assertEqual(first, bring())
        self.assertEqual(order, self.names_shown())
        self.assertNotIn("模板", self.names_shown())
        self.shell.go("my-1")
        self.assertEqual(shape, self.shapes())
        self.assertFalse(any(str(id(one)) in env.LAYOUT.read_text("utf-8") for one in kept))

    def test_a_script_leaves_only_its_own_page(self):
        """导入脚本的那一块加进了首页、自己的页，再把脚本删掉：没了的只是它自己那一页。新导入的，「加面板」里也有。"""
        self.unlock()
        self.tap(self.strip.add_button)
        self.tap(self.drawer.shut_button)
        script = QWidget()
        self.window.add_page(script, "file", "我导入的脚本", "run")
        key = self.host.slot(script)
        self.tap(self.strip.add_button)
        self.assertFalse(self.drawer.rows[key].isHidden(), "后来才导入的也列着")
        home = self.shapes()
        self.drawer.put(key)
        self.make()
        self.drawer.put(key)
        env.pump()
        self.assertIn(key, self.bench.shells)
        names = self.names_shown()
        self.window.remove_page(script)
        env.pump()
        self.assertEqual([name for name in names if name != "我导入的脚本"], self.names_shown())
        self.assertEqual(("my-1", [["today"]]), (self.bench.current, self.shapes()))
        self.shell.go("home")
        self.assertEqual(home, self.shapes())
        self.assertTrue(self.drawer.rows[key].isHidden() if key in self.drawer.rows else True)

    def test_a_script_on_a_page_that_has_been_out(self):
        """加着脚本那一块的页整页拿出去过（放回来的、还在外面的），再更新脚本：翻页、拿出去、放回去都照常，那一块当场回来。
        那个小窗里的台面留着旧外壳的话，这以后翻哪一页都出错。"""
        for back in (True, False):
            with self.subTest(back=back):
                script = self.bring()
                self.shell.go("home")
                self.bench.add("script_page")
                env.pump()
                shape = self.shapes()
                self.whole("home")
                if back:
                    self.host.dock_all()
                wrong = []
                with patch("sys.excepthook", lambda *error: wrong.append(error)):
                    self.window.remove_page(script)
                    self.assertNotIn(script, self.window._pages.values(), "框架那边也得拆干净，不然加不回来")
                    env.pump()
                    self.shell.go("found")
                    self.shell.go("home")
                    script = self.bring()
                    env.pump()
                self.assertEqual([], wrong)
                bench = self.bench if back else self.host.wholes["home"]
                self.assertEqual(shape, [list(keys) for keys in bench.shape], "正看着的那一页当场补上，不用翻走再翻回来")
                self.assertIs(script, bench.shells["script_page"].content)
                self.assertTrue(script.isVisible())
                self.host.dock_all()
                self.shell.reset()
                self.window.remove_page(script)
                env.pump()

    def bring(self):
        """导入一个脚本，它的那一页叫 script_page。更新脚本是先拿走再这样放回来。"""
        page = QWidget()
        page.setObjectName("script_page")
        self.window.add_page(page, "file", "我导入的脚本", "run")
        return page

    def test_blocks_on_a_script_page_are_alive_after_an_update(self):
        """更新脚本以后，他加在那一页上的块不能停在更新前的样子，「拿出去」也得点得动。"""
        script = self.bring()
        self.shell.go("script_page")
        self.bench.add("start")
        self.bench.add("today")
        env.pump()
        self.window.remove_page(script)
        env.pump()
        self.bring()
        self.shell.go("script_page")
        self.assertEqual({key: self.bench.shells[key].body for key in ("start", "today")},
                         {key: self.shell.widgets.get(f"script_page/{key}") for key in ("start", "today")}, "外壳里的就是外壳在喂的那一份")
        self.bench.shells["today"].out_button.clicked.emit()
        env.pump()
        self.assertEqual(["panel:today"], self.names())

    def test_a_connected_desktop_outlives_a_script_page(self):
        """连着的后台桌面加在脚本那一页上、整页在外面，这时更新脚本：那一页没了，只好把它搬回主窗口，不能跟着那个台面一起删掉。"""
        child = self.desktop()
        script = self.bring()
        self.shell.go("script_page")
        self.assertTrue(self.bench.add(self.host.slot(child)))
        env.pump()
        self.assertTrue(self.whole("script_page").isAncestorOf(child))
        child.view.is_connected = True
        self.window.remove_page(script)
        env.pump(.05)
        self.assertTrue(isValid(child))
        self.assertTrue(self.window.isAncestorOf(child))

    def test_pulled_up_and_down(self):
        self.unlock()
        before = self.names_shown()
        item, target = self.nav.item("found"), self.nav.item("home")
        spot = target.mapToGlobal(QPoint(30, 4))
        self.pull(item, QPoint(24, 18), spot, release=False)
        self.assertEqual("松手就放在蓝线这里", self.host._drag.ghost.words)
        line = self.nav.line
        self.assertTrue(line.isVisible())
        self.assertLessEqual(abs(line.y() - target.mapTo(self.nav, QPoint(0, 0)).y()), 5)
        env.pointer(item, QEvent.Type.MouseButtonRelease, glob=spot)
        env.pump(.02)
        self.assertEqual(["发现", "首页"], self.names_shown()[:2])
        self.assertFalse(line.isVisible())
        self.assertEqual("home", self.bench.current, "拖着排先后不算点它")
        self.host.history.undo()
        env.pump()
        self.assertEqual(before, self.names_shown())
        count = len(self.steps)
        self.pull(item, QPoint(24, 18), spot, item.mapToGlobal(QPoint(26, 20)))
        self.assertEqual((before, count), (self.names_shown(), len(self.steps)), "落回原处不算一步")

    def test_hidden_and_found_again(self):
        self.shell.go("found")
        self.pick("found", "从左边藏起来")
        self.assertEqual("home", self.bench.current)
        self.assertNotIn("发现", self.names_shown())
        self.assertTrue(any("「发现」从左边藏起来了。" in one for one in self.says()))
        self.shell.go("found")                                    # 从别处跳过去：人在那儿时露着，走开再藏
        self.assertIn("发现", self.names_shown())
        self.shell.go("home")
        self.assertNotIn("发现", self.names_shown())
        self.reopen()
        self.assertNotIn("发现", self.names_shown())
        self.unlock()
        self.assertEqual("收起来的 1", self.strip.hidden_button.text())
        self.tap(self.strip.hidden_button)
        self.tap(self.rows()["整页：发现"])
        self.assertIn("发现", self.names_shown())
        self.assertEqual("found", self.bench.current)
        self.assertFalse(self.strip.hidden_button.isVisible())

    def test_hidden_only_once(self):
        """藏着的页，从别处带过去看时又露出来。这时再点一次「从左边藏起来」：翻回首页就行，不多一行，也不占一步撤销。自己建的也能藏。"""
        self.pick("found", "从左边藏起来")
        self.shell.go("found")
        count = len(self.steps)
        self.pick("found", "从左边藏起来")
        self.assertEqual((["found"], count, "home"), (self.pages.hidden(), len(self.steps), self.bench.current))
        self.pages.board.away.append("found")                      # 记录里手工写重了的
        self.assertEqual(["found"], self.pages.hidden())
        self.make()
        self.pick("my-1", "从左边藏起来")
        self.assertNotIn("盯跑图", self.names_shown())
        self.pages.bring("my-1")
        self.assertIn("盯跑图", self.names_shown())

    def test_a_page_that_is_out_can_still_be_sorted(self):
        """整页在外面，左栏里它的名字照样能拖着排先后；拖到外面写明它已经在外面，松手什么都不发生。"""
        self.unlock()
        self.whole("found")
        item, target = self.nav.item("found"), self.nav.item("home")
        self.pull(item, QPoint(24, 18), self.outside, release=False)
        ghost = self.host._drag.ghost
        self.assertEqual(("「发现」在外面的小窗里", False), (ghost.words, ghost.ready))
        env.pointer(item, QEvent.Type.MouseButtonRelease, glob=self.outside)
        env.pump(.02)
        self.pull(item, QPoint(24, 18), target.mapToGlobal(QPoint(30, 4)), release=False)
        self.assertEqual("松手就放在蓝线这里", ghost.words)
        env.pointer(item, QEvent.Type.MouseButtonRelease, glob=target.mapToGlobal(QPoint(30, 4)))
        env.pump(.02)
        self.assertEqual("首页", self.names_shown()[1])
        self.assertTrue(self.names_shown()[0].startswith("发现"))
        self.assertEqual(["page:found"], self.names())

    def test_what_he_put_on_a_script_page_survives(self):
        """往导入脚本那一页加的块：更新脚本（先拿走再放回来）、软件退出时框架先拆页，都不能把他摆的清掉。"""
        script = self.bring()
        self.shell.go("script_page")
        self.bench.add("today")
        env.pump()
        shape = self.shapes()
        self.assertEqual({"script_page", "today"}, {key for keys in shape for key in keys})
        self.whole("script_page")
        self.window.remove_page(script)
        env.pump()
        self.assertEqual([], self.names())
        script = self.bring()
        self.shell.go("script_page")
        self.assertEqual(shape, self.shapes())
        self.out(self.block("script_page/today"), user=True)
        self.window.exit_event.set()
        self.window.remove_page(script)
        saved = json.loads(env.LAYOUT.read_text("utf-8"))
        self.assertIn("script_page", saved["advanced"]["sets"][saved["advanced"]["current"]]["pages"])
        self.assertTrue(saved["windows"]["panel:today"]["open"], "退出时开着的小窗，下次照样摆出来")

    def test_order_survives_pages_that_come_and_go(self):
        """藏着的、新版本多出来的，不会打乱他排好的先后。"""
        self.pick("found", "往上移")
        self.pick("map", "从左边藏起来")
        order = self.names_shown()
        self.pick("found", "往下移")
        self.pick("found", "往上移")
        self.assertEqual(order, self.names_shown())
        self.pages.board.order = [key for key in self.pages.board.order if key not in ("raise", "box")]
        self.pages.sync()
        env.pump()
        self.assertEqual(sorted(order), sorted(self.names_shown()), "没记过的补在后面，一页都不少")

    def test_built_in_name_comes_back_with_reset(self):
        self.pages.rename("found")
        self.answer("发现过的")
        self.assertIn("发现过的", self.names_shown())
        self.pages.rename("found")
        self.assertEqual("发现过的", self.pages.asking.edit.text())
        self.answer(ok=False)
        self.window._kibo_mode.choose("simple")
        self.assertIn("发现", self.names_shown(), "简易里还是原来的名字")
        self.window._kibo_mode.choose("advanced")
        self.shell.reset()
        env.pump()
        self.assertIn("发现", self.names_shown())

    def test_tab_walks_down_the_column(self):
        self.pick("found", "往上移")
        widget, seen = self.shell.strip.link, []
        items = [self.nav.item(key) for key in self.shown_nav()]
        for _ in range(600):
            widget = widget.nextInFocusChain()
            if widget in items and widget not in seen:
                seen.append(widget)
        self.assertEqual([item.text() for item in items], [item.text() for item in seen])


class Torn(Advanced):
    """记的东西坏了，左栏照样是全的。"""
    record = {"version": 2, "advanced": {"current": "默认", "sets": {"默认": {
        "order": ["没有的页", "found", "found", 7, "home"], "away": ["没有的页", "setting"], "names": {"my-1": "半截", "my-2": 5, "found": " ", "没有的": "字"},
        "pages": {"my-3": [[1, ["没有的块"]]], "my-x": [[1, ["today"]]]}}}}}

    def test_still_opens(self):
        env.pump(.05)
        self.assertIsNotNone(self.shell)
        names = self.names_shown()
        self.assertEqual(["发现", "首页"], names[:2])
        self.assertIn("半截", names)
        self.assertIn("设置", names, "设置藏不掉")
        for key in ("my-1", "my-3"):
            self.shell.go(key)
            self.assertEqual([["today"]], self.shapes(), "一块能用的都没有，就从「今天的发现」摆起")
        self.host.save()
        self.assertIn("没有的块", json.dumps(json.loads(env.LAYOUT.read_text("utf-8")), ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
