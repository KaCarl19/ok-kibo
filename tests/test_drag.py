"""用鼠标拖：按住一块挪到别处、拖到外面变成小窗，拖左栏的页名拿出整页，拖小窗的标题放回来，拖两栏中间的缝。
锁着的时候拖不动，要说清楚为什么；半路按 Esc、切去别的程序，都当没拖过。事件走真窗口那条路，落在哪个控件由 Qt 自己找。"""
from dataclasses import replace
import random
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt, QVariantAnimation
from PySide6.QtGui import QCursor, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication
from ok.ui.qt.kit.feedback import toast_host

from tests import _floating_env as env
from tests.test_edit import FRONT, Edit

load_tests = env.own_process(__name__)
LOCKED = "锁着呢，拖不动。想拿出去就点「拿出去」；想用鼠标拖，先点右上角的「调整界面」。"
GRIP = QPoint(70, 19)                                             # 标题那一行上，按在字上


class Pull(Edit):
    def setUp(self):
        super().setUp()
        self.carry = self.shell.carry

    def pull(self, widget, start, *path, release=True):
        env.pull(widget, start, [widget.mapToGlobal(start) + QPoint(3, 1), *path], release=release)
        if release:
            env.pump(.02)

    def head(self, key, *path, release=True):
        """按住这一块的标题，依次拖到这几处（全局坐标）。"""
        shell = self.bench.shells[key]
        self.bench.show_me(shell.head)
        self.pull(shell.head, GRIP, *path, release=release)

    def at(self, x, y):
        """台面上的位置 → 全局坐标。"""
        return self.bench.mapToGlobal(QPoint(x, y))

    def on(self, key, x=120, y=10):
        """这一块左上角起多少。"""
        return self.bench.shells[key].mapToGlobal(QPoint(x, y))

    @property
    def outside(self):
        return self.window.frameGeometry().topRight() + QPoint(200, 260)

    def words(self):
        """跟着鼠标的牌子上写着什么。"""
        return self.carry.tag.words if self.carry.tag is not None and self.carry.tag.isVisible() else ""

    def drop(self, widget):
        """在刚才停住的地方松手。"""
        env.pointer(widget, QEvent.Type.MouseButtonRelease, glob=self.carry.at)
        env.pump(.02)

    def held(self, widget, kind, glob):
        """事件直接交给按住的那个控件。双击的第二下只能这样发：真窗口里 Qt 先记下按住的是谁，再只告诉控件「双击」，前一半假的发不出来。"""
        button, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        at = QPointF(widget.mapFromGlobal(glob))
        QApplication.sendEvent(widget, QMouseEvent(kind, at, at, QPointF(glob), none if kind == QEvent.Type.MouseMove else button,
                                                   none if kind == QEvent.Type.MouseButtonRelease else button, Qt.KeyboardModifier.NoModifier))

    def escape(self):
        QApplication.sendEvent(self.window, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))

    def calm(self):
        """没有牌子、没有蓝线留在外面。"""
        self.assertFalse(self.carry.line.isVisible() or self.words() or self.carry.on or self.carry.panel)


class Locked(Pull):
    def toasts(self, widget=None):
        return [toast for toast in toast_host(widget or self.window).toasts if toast.isVisible()]

    def test_says_why_and_unlocks_from_there(self):
        self.head("today", self.outside)
        self.assertEqual((FRONT, [], [LOCKED]), (self.shapes(), self.names(), self.says()))
        self.head("last", self.outside)
        self.assertEqual([LOCKED], self.says(), "连着拖几下只说一次")
        self.assertTrue(self.host.hint.flashing(), "「调整界面」那个按钮闪一下")
        self.assertTrue(self.host.hint.geometry().intersects(QRect(self.host.lock_button.mapTo(self.window, QPoint(0, 0)), self.host.lock_button.size())))
        toast, = self.toasts()
        self.assertEqual(["现在就解锁"], [button.text() for button in toast.action_buttons])
        toast.action_buttons[0].clicked.emit()
        env.pump()
        self.assertTrue(self.host.unlocked and self.strip.isVisible() and self.bench.shells["today"].veil.isVisible())
        self.head("today", self.outside)
        self.assertEqual(["panel:today"], self.names(), "再拖一次就行")

    def test_every_title_counts_as_a_handle(self):
        """「开始跑图」平时不画小标题，它的大标题那一行算。"""
        title = self.block("home/start").handle
        self.pull(title, QPoint(20, title.height() // 2), self.outside)
        self.assertEqual(([LOCKED], []), (self.says(), self.names()))

    def test_blank_inside_is_silent(self):
        """按住里面的空白处拖，不动，也不说话：他可能只是手滑。"""
        for key in ("last", "start"):
            shell = self.bench.shells[key]
            self.pull(shell, QPoint(40, shell.height() - 6), self.outside)
        self.assertEqual((FRONT, [], []), (self.shapes(), self.names(), self.says()))

    def test_name_in_the_left_column(self):
        item = self.shell.nav.item("found")
        self.pull(item, item.rect().center(), self.outside)
        self.assertEqual(("home", [], [LOCKED]), (self.bench.current, self.names(), self.says()), "不拿出去，也不翻页")
        middle = item.mapToGlobal(item.rect().center())
        self.pull(item, item.rect().center(), middle + QPoint(20, 3), middle + QPoint(4, 0))
        self.assertEqual("found", self.bench.current, "手抖了一下又在原处松开，照样算点它")

    def test_small_window_over_the_main_one(self):
        """不放回去，松手那一下说清楚怎么放，带一个「放回去」。"""
        frame = self.out(self.block("home/today"), user=True)
        env.system_move(frame, [self.outside, self.window.frameGeometry().center()], release=False)
        self.assertFalse(self.host.hint.isVisible(), "拖着的时候不出蓝框，免得以为能放")
        env.tell(frame, env.END)
        env.pump(.02)
        self.assertEqual(["panel:today"], self.names())
        self.assertEqual(["锁着的时候拖不回去。点「放回去」就行；想用鼠标拖回去，先点「调整界面」。"], self.says(frame))
        self.toasts(frame)[-1].action_buttons[0].clicked.emit()
        env.pump()
        self.assertEqual([], self.names())

    def test_small_window_moved_elsewhere_says_nothing(self):
        frame = self.out(self.block("home/today"), user=True)
        env.system_move(frame, [self.outside, self.outside + QPoint(100, 60)])
        self.assertEqual([], self.says(frame))
        self.host.on_top = lambda _frame, _pos: False             # 主窗口那一片被游戏盖着
        env.system_move(frame, [self.window.frameGeometry().center()])
        self.assertEqual([], self.says(frame))


class Outside(Pull):
    """拖到外面，变成小窗。"""

    def setUp(self):
        super().setUp()
        self.unlock()

    def test_each_block(self):
        for key in ("start", "today", "last", "watch"):
            with self.subTest(key):
                body = self.block(f"home/{key}")
                self.head(key, self.at(300, 300), self.outside, release=False)
                self.assertEqual("松手就变成小窗", self.words())
                self.assertFalse(self.carry.line.isVisible())
                self.drop(self.bench.shells[key].head)
                frame = self.host.frame_of(body)
                self.assertEqual((["panel:" + key], FRONT), (self.names(), self.shapes()))
                self.assertTrue(frame.title_bar.rect().contains(frame.title_bar.mapFromGlobal(self.outside)), "鼠标正好在它的标题上，接着就能挪")
                self.assertTrue(self.bench.shells[key].note.isVisible())
                self.calm()
                self.tap(self.strip.undo_button)
                self.assertEqual(([], FRONT), (self.names(), self.shapes()))

    def test_by_the_middle_of_it(self):
        """解锁以后整块都按得住，不只标题。"""
        veil = self.bench.shells["today"].veil
        self.pull(veil, veil.rect().center(), self.outside)
        self.assertEqual(["panel:today"], self.names())

    def test_buttons_are_still_buttons(self):
        """按在「挪动」「拿出去」上的不算拖。"""
        button = self.bench.shells["today"].move_button
        self.pull(button, button.rect().center(), self.outside)
        self.assertEqual(([], FRONT), (self.names(), self.shapes()))

    def test_given_up_on_the_way(self):
        for give_up in (self.escape, lambda: QApplication.sendEvent(self.window, QEvent(QEvent.Type.WindowDeactivate)),
                        lambda: self.shell.go("found"), self.shell._lock):
            self.shell.go("home")
            self.host.set_unlocked(True)
            head = self.bench.shells["last"].head
            self.head("last", self.on("today"), self.outside, release=False)
            self.assertTrue(self.words())
            give_up()
            self.calm()
            env.pointer(head, QEvent.Type.MouseMove, glob=self.outside + QPoint(30, 0))
            self.calm()
            env.pointer(head, QEvent.Type.MouseButtonRelease, glob=self.outside)
            env.pump(.02)
            self.shell.go("home")
            self.assertEqual(([], FRONT, 0), (self.names(), self.shapes(), len(self.steps)))

    def test_not_far_enough(self):
        """还在窗口里、又不在台面上：没到外面，松手什么都不变。"""
        for spot in (self.shell.strip, self.shell.nav, self.strip):
            self.head("today", spot.mapToGlobal(spot.rect().center()), release=False)
            self.assertEqual("拖到窗口外面再松手", self.words())
            self.drop(self.bench.shells["today"].head)
        self.assertEqual(([], FRONT, 0), (self.names(), self.shapes(), len(self.steps)))

    def test_no_outside_when_maximized(self):
        """最大化以后窗口外面没有地方：拖到标题栏、状态条、左栏上松手就算。台面里还是挪位置。"""
        self.window.showMaximized()
        env.pump(.02)
        for spot in (self.window.title_bar, self.shell.strip, self.shell.nav):
            self.head("today", spot.mapToGlobal(spot.rect().center()), release=False)
            self.assertEqual("松手就变成小窗", self.words())
            self.drop(self.bench.shells["today"].head)
            self.assertEqual(["panel:today"], self.names(), type(spot).__name__)
            self.host.dock_all()
            env.pump()
        self.head("today", self.at(300, 300), release=False)
        self.assertTrue(self.words().startswith("松手就放在蓝线这里"))
        self.escape()

    def test_running_start_panel_only_by_its_title(self):
        """正在跑的时候它没盖薄纱，停止随时能点。按在里面不能算拖。"""
        self.now(**self.RUN)
        self.host.set_unlocked(True)
        shell = self.bench.shells["start"]
        self.pull(shell, QPoint(40, shell.height() - 6), self.outside)
        self.assertEqual([], self.names())
        self.head("start", self.outside)
        self.assertEqual(["panel:start"], self.names())

    def test_a_connected_desktop_says_so_on_the_way(self):
        """连着的后台桌面拿不出去：拖到外面，牌子上就写着，不是松了手才说。"""
        body = self.block("home/last")
        with patch.object(self.host, "blocked", lambda page: "连着的时候先不能拿出去" if page is body else ""):
            self.head("last", self.outside, release=False)
            self.assertEqual(("连着的时候先不能拿出去", False), (self.words(), self.carry.tag.ready))
            self.drop(self.bench.shells["last"].head)
        self.assertEqual([], self.names())

    def test_the_only_block_has_nowhere_else_to_go(self):
        """一页只剩它一块：在台面上怎么拖都是原样，不能说「松手就在这边新开一栏」。拖到外面照样变成小窗。"""
        for key in ("today", "last", "watch"):
            self.bench.set_shown(key, False)
        count = len(self.steps)
        for x in (12, self.bench.width() // 2, self.bench.width() - 12):
            self.head("start", self.at(x, 300), release=False)
            self.assertEqual(("拖到窗口外面再松手", False), (self.words(), self.carry.line.isVisible()), x)
            self.drop(self.bench.shells["start"].head)
        self.assertEqual(([["start"]], count), (self.shapes(), len(self.steps)))
        self.head("start", self.outside)
        self.assertEqual(["panel:start"], self.names())

    def test_the_only_block_when_there_is_no_outside(self):
        """主窗口铺满了，又只剩它一块：「拖到窗口外面」做不到，写做得到的那句，照着做真的变成小窗。"""
        for key in ("today", "last", "watch"):
            self.bench.set_shown(key, False)
        self.window.showMaximized()
        env.pump(.05)
        self.head("start", self.at(300, 300), release=False)
        self.assertEqual(("拖到左边那一列上再松手，就变成小窗", False), (self.words(), self.carry.tag.ready))
        self.drop(self.bench.shells["start"].head)
        self.assertEqual([], self.names())
        self.head("start", self.at(300, 300), self.shell.nav.mapToGlobal(QPoint(60, 400)))
        self.assertEqual(["panel:start"], self.names())

    def test_a_click_then_a_pull(self):
        """先点了一下，半秒内又按住拖：第二下 Qt 报的是「双击」，照样要拖得动。"""
        head = self.bench.shells["last"].head
        env.press(head)
        self.held(head, QEvent.Type.MouseButtonDblClick, head.mapToGlobal(GRIP))
        for spot in (head.mapToGlobal(GRIP) + QPoint(20, 0), self.outside):
            self.held(head, QEvent.Type.MouseMove, spot)
        self.assertEqual("松手就变成小窗", self.words())
        self.held(head, QEvent.Type.MouseButtonRelease, self.outside)
        env.pump(.02)
        self.assertEqual(["panel:last"], self.names())

    def test_already_outside_moves_its_place_but_not_out_again(self):
        self.head("last", self.outside)
        note = self.bench.shells["last"].note
        self.pull(note, QPoint(4, 4), self.outside, release=False)
        self.assertEqual("拖到窗口外面再松手", self.words())
        self.drop(note)
        self.head("last", self.on("today"))
        self.assertEqual((["panel:last"], [["start"], ["last", "today", "watch"]]), (self.names(), self.shapes()))

    def test_one_that_cannot_leave_says_so(self):
        shell = self.bench.shells["last"]
        shell.spec = replace(shell.spec, stay=lambda: "连着的时候先不能拿出去")
        self.head("last", self.outside, release=False)
        self.assertEqual(("连着的时候先不能拿出去", False), (self.words(), self.carry.tag.ready))
        self.drop(shell.head)
        self.assertEqual([], self.names())


class Inside(Pull):
    """在台面里挪。"""

    def setUp(self):
        super().setUp()
        self.unlock()

    def test_upper_half_goes_in_front(self):
        self.head("watch", self.on("today", 120, 60), release=False)
        self.assertEqual("松手就放在蓝线这里", self.words())
        self.assertEqual("帮我盯着", self.carry.tag.title)
        line, top = self.carry.line, self.bench.shells["today"].mapTo(self.window, QPoint(0, 0))
        self.assertTrue(line.isVisible())
        self.assertLessEqual(abs(line.geometry().center().y() - (top.y() - 6)), 3)
        self.assertEqual((top.x(), self.bench.shells["today"].width()), (line.x(), line.width()))
        self.drop(self.bench.shells["watch"].head)
        self.assertEqual([["start"], ["watch", "today", "last"]], self.shapes())
        self.assertEqual(1, len(self.steps))
        self.calm()

    def test_lower_half_goes_behind(self):
        today = self.bench.shells["today"]
        self.head("start", self.on("today", 120, today.height() - 10))
        self.assertEqual([["today", "start", "last", "watch"]], self.shapes())

    def test_edge_opens_a_column_when_it_fits(self):
        self.head("last", self.at(self.bench.columns[0].rect.left() + 8, 100), release=False)
        self.assertEqual("松手就在这边新开一栏", self.words())
        self.assertLess(self.carry.line.width(), self.carry.line.height(), "竖着的蓝线")
        self.drop(self.bench.shells["last"].head)
        self.assertEqual([["last"], ["start"], ["today", "watch"]], self.shapes())

    def test_edge_when_it_does_not_fit(self):
        """放不下还说能新开一栏的话，松手看着像没反应，或者把别的块挤到下面去。"""
        self.size(1100, 800)
        self.head("last", self.at(self.bench.columns[0].rect.left() + 8, 30), release=False)
        self.assertEqual("松手就放在蓝线这里。窗口不够宽，放不下再多一栏", self.words())
        self.assertGreater(self.carry.line.width(), self.carry.line.height())
        tag, face = self.carry.tag, self.carry.tag._face(False)
        self.assertGreater(tag.height(), 64, "一行写不下，折成两行，都看得见")
        self.assertEqual(12, face.pixelSize())
        self.drop(self.bench.shells["last"].head)
        self.assertEqual([["last", "start"], ["today", "watch"]], self.shapes())

    def test_put_down_where_it_was(self):
        self.head("today", self.on("today", 100, 27))
        self.head("today", self.on("today", 30, 8), self.outside, self.on("today", 90, 25))
        self.assertEqual((FRONT, 0), (self.shapes(), len(self.steps)))
        self.assertFalse(self.strip.undo_button.isEnabled())

    def test_a_tremble_is_not_a_pull(self):
        self.head("today", self.on("today", 73, 21))
        self.assertIsNone(self.carry.tag)
        self.calm()

    def test_column_rolls_when_held_near_its_end(self):
        """要放的地方在看不见的下面：拖到这一栏的下边停住，它自己滚。"""
        self.size(640, 620)
        self.assertGreater(self.bench.columns[0].over, 0)
        rect = self.bench.columns[0].rect
        self.head("start", self.at(rect.left() + 100, rect.bottom() - 8), release=False)
        for _ in range(400):
            self.carry.pace.timeout.emit()
        self.assertEqual(self.bench.columns[0].over, self.bench.columns[0].offset)
        self.drop(self.bench.shells["start"].head)
        self.assertEqual([["today", "last", "watch", "start"]], self.shapes())

    def test_the_little_card_goes_away(self):
        self.tap(self.bench.shells["last"].move_button)
        self.head("today", self.on("last"), release=False)
        self.assertFalse(self.card.isVisible())
        self.escape()

    def test_tag_stays_on_the_screen(self):
        area = QApplication.primaryScreen().geometry()
        self.head("today", area.bottomRight() - QPoint(3, 3), release=False)
        self.assertTrue(area.contains(self.carry.tag.geometry()))
        flags = self.carry.tag.windowFlags()
        self.assertTrue(flags & Qt.WindowType.WindowTransparentForInput and flags & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.escape()


class NextDoor(Pull):
    def test_nothing_lands_where_it_does_not_fit(self):
        """拖到旁边那栏，那栏会跟着变宽。放不下的写明白，松手不动，不能把整页并成一长条。"""
        self.size(2200, 1300)
        self.unlock()
        self.nudge("today", "往下")                                    # 存下来的摆法里有大地图
        self.card.close_popover()
        self.size(1000, 800)
        self.nudge("today", "往右")
        self.card.close_popover()
        shape = self.shapes()
        self.assertEqual(2, len(shape))
        spot = lambda: self.at(self.bench.columns[1].rect.center().x(), 60)
        self.head("map", spot(), release=False)
        self.assertEqual("窗口不够宽，这一栏放不下它", self.words())
        self.assertFalse(self.carry.line.isVisible())
        self.drop(self.bench.shells["map"].head)
        self.assertEqual(shape, self.shapes())
        self.head("watch", spot())                                     # 窄的那几块照样拖得过去
        self.assertIn("watch", self.shapes()[1])


    def test_a_page_he_was_only_taken_to(self):
        """简易里被带到「自动跑图」：只能看。拖着的时候写明怎么才行，松手不动，中间的缝也不出来；拿出去照样行。"""
        self.shell._lead("routeset")
        env.pump()
        self.unlock()
        shape = self.shapes()
        self.assertGreater(len(shape), 1)
        self.assertFalse([gap for gap in self.bench.gaps if gap.isVisible()])
        self.head("start", self.at(self.bench.columns[-1].rect.center().x(), 60), release=False)
        self.assertEqual("换成「进阶」才能改这一页", self.words())
        self.assertFalse(self.carry.line.isVisible())
        self.drop(self.bench.shells["start"].head)
        self.assertEqual((shape, []), (self.shapes(), self.steps))
        self.head("start", self.outside)
        self.assertEqual(["panel:start"], self.names())


class Glide(Pull):
    """挪完滑过去，140 毫秒。只是好看，随时能打断，停的地方不能错。"""

    def setUp(self):
        super().setUp()
        from src.ui import native
        native.animated.return_value = True
        self.unlock()

    def spots(self):
        return {key: shell.geometry() for key, shell in self.bench.shells.items()}

    def settled(self):
        """不滑的时候应该在哪。"""
        self.bench.still()
        self.bench.place()
        return self.spots()

    def test_slides_there_and_stops_there(self):
        before = self.spots()
        self.nudge("last", "往上")
        self.assertNotEqual(FRONT, self.shapes())
        on_the_way = self.spots()
        env.pump(.4)
        after = self.spots()
        self.assertEqual(self.settled(), after)
        self.assertNotEqual(before["last"], after["last"])
        self.assertTrue(after["last"].y() <= on_the_way["last"].y() <= before["last"].y())

    def test_flash_is_where_it_stops(self):
        """框闪在它要去的地方，不是闪在原处。"""
        before = self.bench.shells["last"].geometry()
        self.nudge("last", "往左")
        spot, frame = self.settled()["last"], self.host.hint.geometry().adjusted(5, 5, -5, -5)
        at = self.bench.mapTo(self.window, spot.topLeft())
        self.assertEqual((at.x(), spot.width()), (frame.x(), frame.width()))
        self.assertLess(abs(at.y() - frame.y()), 20, "里面的字折了行会差几个像素")
        self.assertNotEqual(before.x(), spot.x())

    def test_the_frame_does_not_cut_the_slide_short(self):
        """框过一会儿要重量一次。那时还在滑的，不能因为量它就直接跳到位。"""
        self.nudge("last", "往上")
        self.assertEqual(QVariantAnimation.State.Running, self.bench.gliding.state())
        self.shell._keep_around(self.shell._lit)
        self.assertEqual(QVariantAnimation.State.Running, self.bench.gliding.state())

    def test_cut_short(self):
        """滑到一半又挪、翻页、改窗口大小、拖出去：都直接按最后的样子来，没有停在半路的。"""
        for act in (lambda: self.bench.nudge("last", "down"), lambda: (self.shell.go("found"), self.shell.go("home")), lambda: self.size(1300, 820),
                    lambda: self.tap(self.strip.undo_button), lambda: self.bench.shells["today"].out_button.clicked.emit()):
            self.card.close_popover()
            self.shell.reset()
            env.pump(.3)
            self.nudge("last", "往上")
            act()
            env.pump(.4)
            now = self.spots()
            self.assertEqual(self.settled(), now)
            self.host.dock_all()


class Gaps(Pull):
    """两栏中间的缝。"""

    def setUp(self):
        super().setUp()
        self.unlock()
        self.gap = self.bench.gaps[0]
        self.wide = lambda: [column.rect.width() for column in self.bench.columns]

    def pull_gap(self, *far, release=True):
        middle = self.gap.rect().center()
        env.pull(self.gap, middle, [self.gap.mapToGlobal(middle) + QPoint(one, 0) for one in far], release=release)
        env.pump()

    def test_only_while_adjusting(self):
        self.assertTrue(self.gap.isVisible())
        self.assertEqual(("改宽窄", "拖一下，改两栏的宽窄"), (self.gap.accessibleName(), self.gap.toolTip()))
        self.tap(self.host.lock_button)
        self.assertFalse(self.gap.isVisible())
        self.unlock()
        self.size(640, 760)
        self.assertFalse(any(gap.isVisible() for gap in self.bench.gaps), "只有一栏，没有缝")

    def test_follows_the_mouse_and_is_one_step(self):
        first = self.wide()
        self.pull_gap(-20, -50, -70, release=False)
        self.assertAlmostEqual(first[0] - 70, self.wide()[0], delta=2)
        self.assertEqual(sum(first), sum(self.wide()))
        self.assertEqual([], self.steps, "还没松手")
        env.pointer(self.gap, QEvent.Type.MouseButtonRelease, glob=self.gap.mapToGlobal(self.gap.rect().center()))
        env.pump()
        self.assertEqual(1, len(self.steps))
        narrowed = self.wide()
        self.host.save()
        self.bench.lay()
        self.assertEqual(narrowed, self.wide())
        self.tap(self.strip.undo_button)
        self.assertEqual(first, self.wide())

    def test_neither_side_gets_too_narrow(self):
        for far, side in ((-2000, 0), (2000, 1)):
            self.shell.reset()
            env.pump()
            self.pull_gap(far)
            least = max(self.bench.panels[key].min_w for key in self.shapes()[side])
            self.assertGreaterEqual(self.wide()[side], least)
            self.assertLessEqual(max(column[0] for column in self.bench.board().pages["home"]), 19)
            self.assertGreaterEqual(min(column[0] for column in self.bench.board().pages["home"]), .6)

    def test_given_up(self):
        first = self.wide()
        for give_up in (lambda: self.key(self.gap, Qt.Key.Key_Escape), lambda: QApplication.sendEvent(self.gap, QEvent(QEvent.Type.WindowDeactivate)),
                        lambda: self.host.set_unlocked(False)):
            self.host.set_unlocked(True)
            self.pull_gap(-40, -90, release=False)
            self.assertNotEqual(first, self.wide())
            give_up()
            env.pump()
            env.pointer(self.gap, QEvent.Type.MouseButtonRelease, glob=QPoint(5, 5))
            self.assertEqual((first, 0, {}), (self.wide(), len(self.steps), self.bench.board().pages), "没动过的页不能记成他动过")

    def test_back_to_where_it_started(self):
        first = self.wide()
        self.pull_gap(-60, 0)
        self.assertEqual((first, 0), (self.wide(), len(self.steps)))

    def test_by_keyboard(self):
        first = self.wide()
        self.window.activateWindow()
        self.gap.setFocus()
        self.key(self.gap, Qt.Key.Key_Left)
        self.assertLess(self.wide()[0], first[0])
        self.key(self.gap, Qt.Key.Key_Right)
        self.key(self.gap, Qt.Key.Key_Right)
        self.assertGreater(self.wide()[0], first[0])
        self.assertEqual(3, len(self.steps))

    def test_keyboard_goes_by_what_is_on_screen(self):
        """左边那栏被最窄的撑着，存着的比例比眼前的窄：旁边还有余地，按向右就得变宽，和鼠标拖一样。"""
        self.size(1000, 800)
        self.bench.board().pages["home"] = [[1, ["start"]], [9, ["today", "last", "watch"]]]
        self.bench.lay()
        first = self.wide()
        self.assertEqual(self.bench.panels["start"].min_w, first[0])
        self.gap.setFocus()
        self.key(self.gap, Qt.Key.Key_Right)
        self.assertAlmostEqual(first[0] * 1.15, self.wide()[0], delta=4)
        self.key(self.gap, Qt.Key.Key_Left)
        self.key(self.gap, Qt.Key.Key_Left)
        self.assertEqual((first[0], 2), (self.wide()[0], len(self.steps)), "到了最窄，再按不留一步空的撤销")

    def test_locking_takes_the_keyboard_off_the_gap(self):
        """拖过缝，焦点还在它上面。自己锁上以后停在「调整界面」：不管的话落到旁边那块的「拿出去」上，再按一下回车它就跑出去了。"""
        self.window.activateWindow()
        self.gap.setFocus()
        self.assertIs(self.gap, self.window.focusWidget())
        self.host.set_unlocked(False)
        env.pump()
        self.assertIs(self.host.lock_button, self.window.focusWidget())

    def test_tab_walks_from_a_column_to_its_gap(self):
        widget, seen = self.bench.shells["start"].move_button, []
        for _ in range(400):
            widget = widget.nextInFocusChain()
            if widget is self.gap or widget is self.bench.shells["today"].move_button:
                seen.append(widget)
        self.assertEqual([self.gap, self.bench.shells["today"].move_button], seen[:2])

    def test_narrow_window_keeps_the_columns_he_made(self):
        """他分了三栏，窗口窄的时候并成两栏，这时拖缝，放宽以后三栏还在。"""
        self.bench.nudge("last", "left")
        self.bench.nudge("last", "left")
        self.assertEqual(3, len(self.shapes()))
        self.size(1000, 800)
        self.assertEqual(2, len(self.shapes()))
        self.pull_gap(30)
        self.size(1280, 800)
        self.assertEqual([["last"], ["start"], ["today", "watch"]], self.shapes())


class Pages(Pull):
    """按住左栏的页名往外拖，整页拿出去；按住小窗的标题拖回来。"""

    def grab(self, page, *path, release=True):
        item = self.shell.nav.item(page)
        self.pull(item, QPoint(24, item.height() // 2), *path, release=release)

    def test_every_page_out_and_back(self):
        from src.ui.layout_store import visible                   # 写在最上面的话，还没换好临时目录就先导入了，整份会被跳过
        for mode in ("simple", "advanced"):
            self.window._kibo_mode.choose(mode)
            env.pump()
            for page in self.shown_nav():
                with self.subTest(page, mode=mode):
                    self.shell.go(page)
                    self.host.set_unlocked(True)
                    self.grab(page, self.outside)
                    frame, = self.host.windows()
                    self.assertTrue(visible(frame.geometry(), self.host.areas()))
                    self.assertTrue(self.note() or len(self.bench.shells) == 1 and next(iter(self.bench.shells.values())).note.isVisible())
                    env.system_move(frame, [self.outside, self.window.frameGeometry().topLeft() + QPoint(420, 330)])
                    self.assertEqual([], self.names())
                    self.assertTrue(all(shell.content is not None and shell.content.isVisible() for shell in self.bench.shells.values()))

    def test_blue_frame_says_what_and_where(self):
        self.unlock()
        for take, name in ((lambda: self.out(self.block("home/last"), user=True), "上一趟"), (self.whole, "首页")):
            frame = take()
            shape = self.shapes()
            env.system_move(frame, [self.outside, self.window.frameGeometry().center()], release=False)
            hint = self.host.hint
            self.assertEqual((f"松手，「{name}」就放回来", self.window.rect()), (hint.text, hint.geometry()))
            home = self.bench.shells["last"] if name == "上一趟" else self.bench
            self.assertEqual(QRect(home.mapTo(self.window, QPoint(0, 0)), home.size()), hint.spot)
            env.tell(frame, env.END)
            env.pump(.02)
            self.assertEqual([], self.names())
            self.assertFalse(hint.text and hint.isVisible())
            if name == "上一趟":
                self.assertEqual(shape, self.shapes())

    def test_only_the_left_button_lets_go(self):
        """拖着页名时点一下右键：左键还按着，不能当成松手。"""
        self.unlock()
        self.grab("found", self.outside, release=False)
        item, at = self.shell.nav.item("found"), QPointF(self.outside)
        local = QPointF(item.mapFromGlobal(self.outside))
        QApplication.sendEvent(item, QMouseEvent(QEvent.Type.MouseButtonRelease, local, local, at, Qt.MouseButton.RightButton, Qt.MouseButton.LeftButton,
                                                 Qt.KeyboardModifier.NoModifier))
        env.pump(.02)
        self.assertEqual(([], True), (self.names(), self.host._drag.ghost.isVisible()))
        env.pointer(item, QEvent.Type.MouseButtonRelease, glob=self.outside)
        env.pump(.02)
        self.assertEqual(["page:found"], self.names())

    def test_a_page_that_cannot_leave_says_so_on_the_way(self):
        self.unlock()
        with patch.object(self.host, "blocked", lambda _page: "连着的时候先不能拿出去"):
            self.grab("found", self.outside, release=False)
            ghost = self.host._drag.ghost
            self.assertEqual(("连着的时候先不能拿出去", False), (ghost.words, ghost.ready))
            env.pointer(self.shell.nav.item("found"), QEvent.Type.MouseButtonRelease, glob=self.outside)
            env.pump(.02)
        self.assertEqual([], self.names())

    def test_a_click_then_a_pull(self):
        """先点了一下页名，半秒内又按住往外拖：Qt 报的是「双击」，照样拖得动。"""
        self.unlock()
        item = self.shell.nav.item("found")
        self.held(item, QEvent.Type.MouseButtonDblClick, item.mapToGlobal(QPoint(24, 18)))
        for spot in (item.mapToGlobal(QPoint(60, 18)), self.outside):
            self.held(item, QEvent.Type.MouseMove, spot)
        self.held(item, QEvent.Type.MouseButtonRelease, self.outside)
        env.pump(.02)
        self.assertEqual(["page:found"], self.names())

    def test_nothing_is_framed_when_it_will_not_land_here(self):
        """整页在外面、主窗口正看着别的页：拖回来时写「松手就放回来」，可不框眼前这一页，它不会出现在这儿。"""
        self.unlock()
        frame = self.whole("found")
        self.shell.go("home")
        env.system_move(frame, [self.outside, self.window.frameGeometry().center()], release=False)
        self.assertEqual(("松手，「发现」就放回来", None), (self.host.hint.text, self.host.hint.spot))
        env.tell(frame, env.END)
        env.pump(.02)
        self.assertEqual(([], "home"), (self.names(), self.bench.current))

    def test_maximized_past_the_left_column(self):
        self.window.showMaximized()
        env.pump(.02)
        self.unlock()
        nav = self.shell.nav
        self.grab("found", nav.mapToGlobal(QPoint(90, 500)), release=False)
        ghost = self.host._drag.ghost
        self.assertEqual("拖到右边的页面上再松手", ghost.words)
        env.pointer(nav.item("found"), QEvent.Type.MouseMove, glob=self.at(400, 300))
        self.assertEqual("松手就变成小窗", ghost.words)
        env.pointer(nav.item("found"), QEvent.Type.MouseButtonRelease, glob=self.at(400, 300))
        env.pump(.02)
        self.assertEqual(["page:found"], self.names())
        frame, = self.host.windows()
        env.system_move(frame, [self.at(500, 500)])
        self.assertEqual(["page:found"], self.names(), "最大化时只有左栏能放")
        env.system_move(frame, [self.at(600, 500), nav.mapToGlobal(QPoint(60, 400))])
        self.assertEqual([], self.names())

    def test_escape_on_the_way_back(self):
        self.now()                                                # 喂过了才是它真正的高矮，不然半路上长高 4，不是 Esc 的事
        self.unlock()
        frame = self.out(self.block("home/last"), user=True)
        before = frame.geometry()
        env.system_move(frame, [self.outside, self.window.frameGeometry().center()], release=False)
        frame.setGeometry(before)
        env.tell(frame, env.END)
        env.pump(.02)
        self.assertEqual((["panel:last"], before), (self.names(), frame.geometry()))
        self.assertFalse(self.host.hint.isVisible())

    def test_escape_before_qt_hears_of_it(self):
        """真窗口上按 Esc：系统先把它放回原处，马上说「拖完了」。那一刻 Qt 还以为它停在半路，要晚一拍才知道。不能当成松手放回去。"""
        self.now()
        for unlocked in (True, False):
            self.host.set_unlocked(unlocked)
            frame = self.out(self.block("home/last"), user=True)
            before = frame.geometry()
            env.system_move(frame, [self.outside, self.window.frameGeometry().center()], release=False)
            halfway = frame.geometry()
            self.assertNotEqual(before, halfway)
            frame.windowHandle().setGeometry(before)
            with patch.object(type(frame), "geometry", lambda _self: halfway):
                env.tell(frame, env.END)
            env.pump(.02)
            self.assertEqual((["panel:last"], before, []), (self.names(), frame.geometry(), self.says(frame)))
            self.assertFalse(self.host.hint.isVisible() or frame.outline.isVisible())
            self.host.dock_all()


class Anyhow(Pull):
    """乱拖一气。"""

    def test_nothing_is_lost(self):
        """不报错，每一块都还在，没有空栏，小窗都找得回来。"""
        wrong = []
        self.window._kibo_mode.choose("advanced")
        chance = random.Random(20261222)
        with patch("sys.excepthook", lambda *error: wrong.append(error)):
            for turn in range(120):
                if turn % 30 == 0:
                    self.size(*chance.choice([(1280, 800), (1000, 700), (1700, 900), (760, 640)]))
                    self.shell.go(chance.choice(["home", "found", "auto"]))
                self.host.set_unlocked(True)
                shells = list(self.bench.shells.values())
                if not shells or chance.random() < .1:
                    self.host.dock_all()
                    self.shell.go(chance.choice(["home", "found", "auto"]))
                elif chance.random() < .15:
                    self.host.history.undo()
                elif self.bench.gaps and self.bench.gaps[0].isVisible() and chance.random() < .15:
                    gap = self.bench.gaps[0]
                    env.pull(gap, gap.rect().center(), [gap.mapToGlobal(QPoint(chance.randrange(-300, 300), 9))])
                else:
                    shell, room = chance.choice(shells), self.window.frameGeometry().adjusted(-150, -30, 250, 60)
                    if shell.head.isVisible():
                        spot = QPoint(chance.randrange(room.left(), room.right()), chance.randrange(room.top(), room.bottom()))
                        self.pull(shell.head, GRIP, spot, release=False)
                        if chance.random() < .15:
                            self.escape()
                        env.pointer(shell.head, QEvent.Type.MouseButtonRelease, glob=spot)
                env.pump()
                self.assertTrue(all(keys for keys in self.bench.shape or [[1]]), turn)
                for shell in self.bench.shells.values():
                    self.assertTrue((shell.content is not None) != shell.away, (turn, shell.slot))
                for frame in self.host.windows():
                    self.assertTrue(any(area.intersects(frame.geometry()) for area in self.host.areas()), turn)
        self.assertEqual([], wrong)
        self.host.dock_all()
        self.shell.reset()
        self.shell.go("home")
        env.pump()
        self.calm()
        self.assertTrue(all(shell.content is not None and shell.content.isVisible() for shell in self.bench.shells.values()))
        self.assertIsNotNone(QCursor.pos())


if __name__ == "__main__":
    unittest.main()
