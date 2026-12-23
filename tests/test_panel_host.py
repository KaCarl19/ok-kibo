"""新外壳里的小窗：一块、一整页，拿出去再放回来，内容不丢、页面感觉不到；摆放、最小多大、标题栏窄了怎么让；
换模式、换语言、屏幕变了、重开软件以后都还在老地方。"""
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QContextMenuEvent, QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget

from tests import _floating_env as env
from tests.test_floating_dock_back import BEGIN, END, tell as env_tell
from tests.test_shell import ChildPage, Shelled

load_tests = env.own_process(__name__)


class Small(Shelled):
    mode = "simple"

    def setUp(self):
        super().setUp()
        self.bench = self.shell.bench
        self.size(1280, 800)

    def size(self, width, height):
        self.window.setGeometry(40, 40, width, height)
        env.pump()

    def block(self, slot):
        """台面上的这一份内容。"""
        return self.shell.content(slot)

    def whole(self, page="home"):
        """拿出去一整页，返回那个小窗。"""
        self.shell.go(page)
        return self.out(self.host.current()[0], user=True)

    def names(self):
        """外面有哪几个小窗，存盘用的名字。"""
        return sorted(self.host.stable_key(page) for page in self.host.outside())

    def note(self):
        """原处那张大的说明上写着什么，没有是空的。"""
        return "" if self.bench.note is None or not self.bench.note.isVisible() else self.bench.note.head.text() + self.bench.note.note.text()

    def tap(self, button):
        """真的点得到才算点：在窗口里、没被别的盖住、按得动。"""
        window = button.window()
        at = button.mapTo(window, button.rect().center())
        top = window.childAt(at)
        self.assertTrue(button.isEnabled(), f"{button.accessibleName() or button.text()} 是灰的")
        self.assertTrue(window.rect().contains(at) and top is not None and (top is button or button.isAncestorOf(top)),
                        (button.accessibleName(), at, top))
        env.press(button)
        env.pump()


class Whole(Small):
    """一整页拿出去：小窗里照同一份摆法自己分栏，主窗口那一页整个写着它在哪。"""

    def test_out_and_back(self):
        shape, today, start = self.bench.shape, self.block("home/today"), self.block("home/start")
        frame = self.whole()
        self.assertEqual(["page:home"], self.names())
        self.assertEqual("「首页」在外面的小窗里它照常工作，没有关掉。", self.note())
        self.assertIn("↗", self.shell.nav.item("home").text())
        for body in (today, start, self.block("home/last"), self.block("home/watch")):
            self.assertIs(frame, body.window())
            self.assertTrue(body.isVisible())
        self.assertEqual("首页", frame.name)
        self.tap(self.bench.note.back_button)
        self.assertEqual(([], "", shape), (self.names(), self.note(), self.bench.shape))
        self.assertEqual([self.window] * 2, [today.window(), start.window()])
        self.assertTrue(today.isVisible() and start.isVisible())
        self.assertEqual("首页", self.shell.nav.item("home").text())

    def test_nothing_covers_the_page_before_that(self):
        """小窗里用的那个台面早早就造好挂着，没拿出去之前不能露面，不然盖住半页，点什么都没反应。"""
        for page in ("home", "found", "setting"):
            self.shell.go(page)
            self.host.current()
            env.pump()
        self.assertEqual([], [page for page, whole in self.host.wholes.items() if whole.isVisible()])
        self.assertTrue(self.host.wholes)

    def test_the_map_inside_feels_nothing(self):
        """大地图听见自己被藏起来会停下现场核对、写「已离开地图」。整页搬来搬去，它一次都不该听见。"""
        self.size(2200, 1300)
        page = self.page("MapTab")
        log = env.seen_by(page)
        for _ in range(3):
            frame = self.whole()
            self.assertIs(frame, page.window())
            self.assertTrue(page.isVisible())
            self.tap(self.bench.note.back_button)
            self.assertTrue(page.isVisible() and page.window() is self.window)
        self.assertEqual([], log)

    def test_four_ways_back(self):
        shape = self.bench.shape
        for way in (lambda frame: self.tap(frame.back_button), lambda frame: frame.close(), lambda _frame: self.tap(self.bench.note.back_button),
                    lambda _frame: self.shell.edit.dock_all()):
            frame = self.whole()
            way(frame)
            env.pump()
            self.assertEqual(([], shape, False), (self.names(), self.bench.shape, frame.isVisible()))
            self.assertTrue(all(shell.content is not None for shell in self.bench.shells.values()))

    def test_asked_for_again_it_only_lights_up(self):
        frame = self.whole()
        self.shell.nav.current_changed.emit("home")
        self.assertTrue(frame.outline.flashing())
        self.assertEqual(1, len(self.host.outside()))
        self.assertIs(frame, self.host.detach(frame.page))

    def test_right_click_on_its_name(self):
        """锁着也能用。不会拖的人靠它，已经在外面的写「放回去」。"""
        for words in ("整页拿出去", "放回去"):
            item = self.shell.nav.item("found")
            with patch.object(type(self.host.menu), "popup", create=True):
                at = item.rect().center()
                QApplication.sendEvent(item, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at, item.mapToGlobal(at)))
            self.assertEqual([words], [action.text() for action in self.host.menu.actions()])
            self.host.menu.actions()[0].trigger()
            env.pump()
        self.assertEqual([], self.names())

    def test_dragged_out_by_its_name(self):
        item = self.shell.nav.item("home")
        outside = self.window.frameGeometry().bottomRight()
        path = [outside + d for d in (item.rect().center(), item.rect().bottomRight())]
        self.host.lock_button.clicked.emit()
        env.pull(item, item.rect().center(), path)
        env.pump(.02)
        self.assertEqual(["page:home"], self.names())
        self.assertTrue(self.host.outside()[0].window().geometry().contains(path[-1]))

    def test_a_page_with_one_thing_on_it_is_that_thing(self):
        frame = self.whole("map")
        self.assertIs(self.page("MapTab"), frame.page)
        self.assertEqual(["panel:map"], self.names())
        self.host.dock(frame.page, show=True)
        self.shell.go("home")
        for key in ("today", "last", "watch"):
            self.bench.set_shown(key, False)
        frame = self.whole("home")                                # 别的都收起来了，也只剩一块
        self.assertEqual(["panel:start"], self.names())
        self.assertEqual("首页  ↗", self.shell.nav.item("home").text(), "左栏写的是页名，不是里面那一块")
        frame.close()
        self.assertEqual("首页", self.shell.nav.item("home").text())

    def test_arrow_in_the_left_column_is_always_right(self):
        """大地图首页上也摆着：在地图页拿出去、在首页放回来，左栏的小箭头要跟着没。"""
        self.size(2200, 1300)
        name = lambda page: self.shell.nav.item(page).text()
        self.shell.go("map")
        frame = self.out(self.page("MapTab"), user=True)
        self.assertEqual("地图  ↗", name("map"))
        self.shell.go("home")
        self.assertEqual(("地图  ↗", "首页"), (name("map"), name("home")))
        self.tap(self.bench.shells["map"].note.back_button)
        self.assertEqual(("地图", False), (name("map"), frame.isVisible()))
        self.shell.go("home")
        self.out(self.page("MapTab"), user=True)
        self.assertEqual("地图  ↗", name("map"), "正看着首页也一样")
        self.host.dock_all()
        self.size(1280, 800)
        for key in ("today", "last", "watch"):
            self.bench.set_shown(key, False)
        frame = self.whole("home")
        self.assertEqual("首页  ↗", name("home"))
        self.bench.set_shown("last", True)
        self.assertEqual("首页", name("home"), "又多了一块，在外面的不再是整页")
        frame.close()
        self.assertEqual("首页", name("home"))

    def test_the_small_window_lays_out_by_its_own_size(self):
        frame = self.whole()
        page, seen = frame.page, []
        for size in (QSize(460, 420), QSize(800, 700), QSize(1500, 1000)):
            frame.setGeometry(QRect(frame.pos(), size))
            env.pump()
            seen.append(len(page.columns))
            for shell in page.shells.values():
                self.assertTrue(shell.isVisible() and shell.content is not None)
        self.assertEqual([1, 2, 3], seen)
        before = page.shape
        frame.stop_strip.show_state("在跑", "F9")                 # 顶上多出一条，不能因此换了摆法
        env.pump()
        self.assertEqual(before, page.shape)

    def test_first_time_out_the_main_window_is_still_there(self):
        """主窗口两边都放不下，叠在它上面的时候：左栏、状态条要露着，不能盖得一点不剩。里面还是主窗口里那种摆法，块不会少。"""
        area = QRect(0, 0, 1920, 1040)
        with patch.object(self.host, "areas", lambda: [area]):
            for wide, high in ((1200, 800), (1280, 860), (1600, 900)):
                with self.subTest(size=(wide, high)):
                    self.window.setGeometry((1920 - wide) // 2, (1040 - high) // 2, wide, high)
                    env.pump()
                    self.host.store.spots.pop("page:home", None)
                    self.shell.go("home")
                    shape = self.bench.shape
                    frame = self.whole()
                    self.assertTrue(area.contains(frame.geometry()))
                    for bar in (self.shell.nav, self.shell.strip):
                        self.assertFalse(frame.geometry().intersects(QRect(bar.mapToGlobal(QPoint(0, 0)), bar.size())), type(bar).__name__)
                    self.assertEqual(sorted(sum(shape, [])), sorted(sum(frame.page.shape, [])))
                    self.host.dock_all()

    def test_a_picture_of_the_main_window_does_not_blank_it(self):
        """点了「调整界面」，小窗里的台面就先造好、藏着。这时候主窗口被截了一张图，再整页拿出去：里面照样画得出来。
        Qt 截图时给藏着的补发一次「大小变了」，那一瞬间关着重画，这时候造出来的东西以后一直不重画。"""
        self.host.set_unlocked(True)
        self.window.grab()
        page = self.whole().page
        self.assertEqual([], [key for key, shell in page.shells.items() if not (shell.updatesEnabled() and shell.content.updatesEnabled())])
        image = page.grab().toImage()
        self.assertGreater(len({image.pixel(x, y) for x in range(0, image.width(), 9) for y in range(0, image.height(), 9)}), 40, "一片空白")

    def test_the_only_map_goes_where_it_is_seen(self):
        """大地图全软件一份：首页的小窗够宽，看得见它，它就在那里；窄了看不见，它回到地图页。"""
        page = self.page("MapTab")
        self.shell.go("map")
        frame = self.whole("home")
        frame.setGeometry(100, 100, 520, 700)
        env.pump()
        self.shell.go("map")
        self.assertTrue(page.isVisible() and page.window() is self.window)
        log = env.seen_by(page)
        frame.setGeometry(100, 100, 1500, 1000)
        env.pump()
        self.assertIs(frame, page.window())
        self.assertTrue(self.bench.shells["map"].note.isVisible(), "地图页写着它在外面")
        self.assertTrue(self.shell.showing(page) and self.host.is_out(page))
        frame.setGeometry(100, 100, 520, 700)
        env.pump()
        self.assertTrue(page.isVisible() and page.window() is self.window)
        self.assertEqual([], log)
        frame.setGeometry(100, 100, 1500, 1000)
        env.pump()
        self.tap(self.bench.shells["map"].note.back_button)       # 在地图页点「放回这里」：装着它的整页放回来
        self.assertEqual([], self.names())
        self.assertTrue(page.isVisible() and page.window() is self.window)

    def test_nothing_floats_over_the_note(self):
        """主窗口收在右下角的时候，大地图从变窄的小窗里退了回来：打开主窗口，看到的还是那张说明，上面不能多浮着一块地图。"""
        frame = self.whole()
        frame.setGeometry(100, 60, 520, 700)
        env.pump()
        self.window.hide()
        frame.setGeometry(100, 60, 1500, 1000)
        env.pump()
        self.assertIn("map", frame.page.shells)
        frame.setGeometry(100, 60, 520, 700)
        env.pump()
        self.assertNotIn("map", frame.page.shells)
        self.window.show()
        env.pump()
        self.assertFalse(self.bench.made["map"].isVisible())
        self.assertTrue(self.bench.note.isVisible())

    def test_one_block_out_of_a_page_that_is_out(self):
        whole = self.whole()
        today = self.block("home/today")
        whole.page.shells["today"].out_button.clicked.emit()
        env.pump()
        self.assertEqual(["page:home", "panel:today"], self.names())
        self.assertTrue(whole.page.shells["today"].note.isVisible())
        whole.close()
        env.pump()
        self.assertEqual(["panel:today"], self.names())
        self.assertTrue(self.bench.shells["today"].note.isVisible() and self.block("home/last").isVisible())
        whole = self.whole()
        self.host.dock(today)
        env.pump()
        self.assertIs(whole, today.window(), "它那一页还在外面，回到那里面去")
        self.assertTrue(today.isVisible())

    def test_other_pages_have_their_own(self):
        """首页拿出去了，自动跑图页上自己那份「开始跑图」照常。"""
        self.window._kibo_mode.choose("advanced")
        self.whole()
        self.shell.go("auto")
        env.pump()
        self.assertTrue(self.block("auto/start").isVisible())
        self.assertIsNone(self.bench.shells["start"].note)

    def test_words_and_stop_on_top(self):
        """整页的小窗顶上也有「停止」。里面就摆着「开始跑图」，也要有：它可能滚到看不见的地方。"""
        frame = self.whole()
        self.now(**self.RUN)
        self.assertTrue(frame.stop_strip.isVisible() and frame.stop_strip.stop_button.isVisible())
        self.now(**self.HELP)
        self.assertEqual([], [row.alert.kind for row in frame.alerts.rows], "里面的「开始跑图」写着三步了，提醒条不再说一遍")
        self.assertEqual(["help"], [row.alert.kind for row in self.shell.stack.rows], "主窗口上看不到那一块，要说")

    def test_an_open_question_keeps_it_out(self):
        from ok.ui.qt.kit.dialogs import Dialog
        frame = self.whole()
        dialog = Dialog(frame, "真的吗", "想好再答")
        dialog.open()
        self.assertFalse(self.host.dock(frame.page))
        self.assertEqual(["page:home"], self.names())
        self.assertIn("里面有问题还没回答，先答完再放回去。", self.says(frame))
        self.assertEqual(1, self.host.dock_all())
        dialog.reject()
        self.assertTrue(self.host.dock(frame.page))

    def test_ten_rounds_leave_nothing_behind(self):
        self.whole().close()
        env.pump()
        count = lambda: (len(QApplication.topLevelWidgets()), len(self.window.findChildren(QWidget)))
        before = count()
        for _ in range(10):
            self.whole().close()
            env.pump()
        self.assertEqual(before, count())

    def test_minimized_right_after_pressing(self):
        """点了「放回这里」马上把主窗口收进任务栏：晚一拍才闪的那一下不能出错，点回来东西还在。"""
        wrong = []
        self.whole()
        with patch("sys.excepthook", lambda *error: wrong.append(error)):
            self.bench.note.back_button.clicked.emit()
            self.window.showMinimized()
            env.pump(.1)
            self.window.setWindowState(Qt.WindowState.WindowNoState)
            env.pump()
        self.assertEqual([], wrong)
        self.assertTrue(self.block("home/start").isVisible())


class Blocks(Small):
    """一块。同一块最多一个小窗，不管从哪一页上拿的。"""

    def test_the_same_block_on_another_page_lights_up_the_one_outside(self):
        self.window._kibo_mode.choose("advanced")
        first, other = self.block("home/start"), self.block("auto/start")
        frame = self.out(first, user=True)
        self.shell.go("auto")
        env.pump()
        self.assertIs(frame, self.host.detach(other, user=True))
        self.assertTrue(frame.outline.flashing())
        self.assertEqual([first], self.host.outside())
        self.assertTrue(other.isVisible() and other.window() is self.window, "这一页自己那份还在")

    def test_put_away_while_outside_it_comes_back_at_the_end(self):
        frame = self.out(self.block("home/last"), user=True)
        self.assertTrue(self.bench.set_shown("last", False))
        frame.close()
        env.pump()
        self.assertEqual([["start"], ["today", "watch", "last"]], self.bench.shape)
        self.assertTrue(self.block("home/last").isVisible())

    def test_put_away_while_outside_and_then_the_whole_page_goes_out(self):
        """它在外面的时候原处收起来了，整页又拿了出去：放回去要出现在那一整页的小窗里，不能哪儿都看不见。"""
        today = self.block("home/today")
        frame = self.out(today, user=True)
        self.assertTrue(self.bench.set_shown("today", False))
        page = self.whole()
        frame.close()
        env.pump()
        self.assertTrue(today.isVisible() and today.window() is page)
        self.assertEqual("today", page.page.shape[-1][-1])

    def test_one_copy_in_the_small_window(self):
        """上次从「自动跑图」页拿出去的「开始跑图」，这次没去过那一页就放回去，再从首页拿：小窗里不能两份叠着画。"""
        from src.ui.panels.p_home import StartPanel
        self.window._kibo_mode.choose("advanced")
        self.host.store.spots["panel:start"] = type(self.host.store.spot("panel:today"))(open=True, rect=[900, 300, 500, 600], page="auto")
        self.host.restore()
        frame = self.host.frame_of(self.block("auto/start"))
        frame.close()
        env.pump()
        self.assertFalse(frame.isAncestorOf(self.block("auto/start")))
        self.assertIs(frame, self.out(self.block("home/start"), user=True))
        self.assertEqual([self.block("home/start")], frame.findChildren(StartPanel))

    def test_imported_pages_are_never_taken_for_each_other(self):
        """导入了两个脚本，把第二页拿出去，再重新导入第一个：右键第一页「整页拿出去」，出来的是它自己。放回去以后左栏的 ↗ 都没了。"""
        class ScriptPage(QWidget):
            pass

        def add(name, at):
            page = ScriptPage()
            page.setObjectName(f"imported-{at}")
            self.window.add_page(page, "file", name, "run")
            return page
        self.window._kibo_mode.choose("advanced")
        for names in (("甲", "乙"), ("同名", "同名")):
            first, second = add(names[0], 1), add(names[1], 2)
            frame = self.out(second, user=True)
            key = self.host.stable_key(second)
            self.window.remove_page(first)
            again = add(names[0], 3)
            self.assertEqual(key, self.host.stable_key(second), "名字不能跟着变")
            self.assertIsNot(frame, self.out(again, user=True))
            self.assertEqual(2, len(self.host.outside()))
            for page in (again, second):
                self.assertTrue(self.host.dock(page))
            env.pump()
            self.assertEqual([], [key for key in self.shell.nav.keys() if "↗" in self.shell.nav.item(key).text()])
            for page in (again, second):
                self.window.remove_page(page)

    def test_goes_back_where_it_was_moved_to(self):
        """在外面的时候，原处那张说明也挪得动，挪到哪放回来就在哪。"""
        frame = self.out(self.block("home/watch"), user=True)
        self.bench.nudge("watch", "up")
        self.bench.nudge("watch", "up")
        frame.close()
        env.pump()
        self.assertEqual([["start"], ["watch", "today", "last"]], self.bench.shape)

    def test_the_desktop_page_while_connected(self):
        """连着的时候换窗口会不会断，没在真机上试过：不让拿出去，拿出去以后才连上的也不让放回来，都写明白。"""
        child = self.child_page()
        self.window.add_page(child, "monitor", "子会话", "run")
        self.window._kibo_mode.choose("advanced")
        child.view.is_connected = True
        self.assertIsNone(self.host.detach(child, user=True))
        self.assertIn("连着的时候先不能拿出去", self.says())
        child.view.is_connected = False
        frame = self.out(child, user=True)
        child.view.is_connected = True
        self.assertFalse(self.host.dock(child))
        self.assertIn("连着的时候先不能放回去", self.says(frame))
        self.assertTrue(self.host.is_out(child))
        child.view.is_connected = False
        self.assertTrue(self.host.dock(child))

    def test_flash_shows_where_it_went(self):
        frame = self.out(self.block("home/today"), user=True)
        self.host.hint.hide()
        frame.close()
        env.pump(.08)
        self.assertTrue(self.host.hint.flashing())


class FirstTenSeconds(Small):
    """刚拿出来的十秒，小窗顶上写着「拿出去了　撤销」。"""

    def test_undo_puts_it_back_and_forgets_the_step(self):
        steps = self.host.history.steps
        for take in (lambda: self.out(self.block("home/today"), user=True), self.whole):
            frame = take()
            strip = frame.stop_strip
            self.assertEqual(("拿出去了", True, False), (strip.text.full, strip.undo_button.isVisible(), strip.stop_button.isVisible()))
            self.assertEqual(1, len(steps))
            self.tap(strip.undo_button)
            self.assertEqual(([], 0), (self.names(), len(steps)))

    def test_only_its_own_step(self):
        """十秒里又挪了别的：点小窗上的「撤销」只把这一个放回去，挪过的留着。"""
        frame = self.out(self.block("home/today"), user=True)
        self.bench.nudge("watch", "up")
        shape = self.bench.shape
        self.tap(frame.stop_strip.undo_button)
        self.assertEqual(([], shape), (self.names(), self.bench.shape))

    def test_makes_way_for_stop_and_goes_by_itself(self):
        frame = self.out(self.block("home/today"), user=True)
        strip = frame.stop_strip
        self.now(**self.RUN)
        self.assertEqual((True, False), (strip.stop_button.isVisible(), strip.undo_button.isVisible()))
        self.now()
        self.assertTrue(strip.undo_button.isVisible())
        strip.fresh.timeout.emit()
        env.pump()
        self.assertFalse(strip.isVisible())
        self.shell.refresh()
        self.assertFalse(strip.isVisible())

    def test_not_when_it_would_hide_the_stop_button(self):
        """「开始跑图」上次缩成了小条：再多一条，它自己的停止就露不出来了。"""
        frame = self.out(self.block("home/start"), user=True)
        self.assertTrue(frame.stop_strip.isVisible())
        frame.stop_strip.fresh.timeout.emit()
        env.pump()
        frame.setGeometry(100, 100, 320, 176)
        env.pump()
        frame.close()
        frame = self.out(self.block("home/start"), user=True)
        self.assertEqual((QSize(320, 176), False), (frame.size(), frame.stop_strip.isVisible()))

    def test_software_putting_it_out_says_nothing(self):
        frame = self.out(self.block("home/today"))
        self.assertFalse(frame.stop_strip.isVisible())
        self.assertEqual([], self.host.history.steps)


class Focus(Small):
    """只用键盘拿出去、放回来：焦点跟着走，不会掉到不相干的按钮上，接着按回车就按错了。"""

    def enter(self, widget):
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(widget, QKeyEvent(kind, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
        env.pump()

    def test_there_and_back_with_a_block(self):
        self.window.activateWindow()
        out = self.bench.shells["today"].out_button
        out.setFocus()
        self.enter(out)
        frame = self.host.frame_of(self.block("home/today"))
        self.assertTrue(frame.isActiveWindow(), "接着按 Tab，是在小窗里走")
        frame.back_button.setFocus()
        self.enter(frame.back_button)
        self.assertIs(out, self.window.focusWidget())
        self.enter(out)
        note = self.bench.shells["today"].note                    # 从主窗口那一头点「放回这里」
        self.window.activateWindow()
        note.back_button.setFocus()
        self.enter(note.back_button)
        self.assertEqual([], self.names())
        self.assertIs(out, self.window.focusWidget())

    def test_there_and_back_with_a_whole_page(self):
        self.window.activateWindow()
        frame = self.whole()
        frame.back_button.setFocus()
        self.enter(frame.back_button)
        self.assertIs(self.shell.nav.item("home"), self.window.focusWidget())

    def test_put_back_inside_a_page_that_is_out(self):
        """整页在外面，里面的一块又单独拿了出去。在那个小窗里按「放回这里」：焦点停在它自己的「拿出去」上，不落到图钉、落到下一块上。"""
        self.window.activateWindow()
        frame = self.whole()
        for _ in range(2):                                        # 拿出去过、放回来过的，和头一回的，走的不是一条路
            self.out(self.block("home/today"), user=True)
            frame.activateWindow()
            shell = frame.page.shells["today"]
            shell.note.back_button.setFocus()
            self.enter(shell.note.back_button)
            self.assertEqual(["page:home"], self.names())
            self.assertIs(shell.out_button, frame.focusWidget())

    def test_typing_elsewhere_is_left_alone(self):
        """从右下角图标收回来的，不动他正在打字的地方。"""
        self.window.activateWindow()
        self.out(self.block("home/today"), user=True)
        self.window.activateWindow()
        self.shell.nav.item("found").setFocus()
        self.shell.tray.dock.trigger()
        env.pump()
        self.assertIs(self.shell.nav.item("found"), self.window.focusWidget())

    def test_the_left_column_shows_where_the_keyboard_is(self):
        """「只用键盘也能整页拿出去」要先走到页名上，看不出走到哪了就没法用。"""
        item = self.shell.nav.item("found")
        self.window.activateWindow()
        before = item.grab().toImage()
        item.setFocus(Qt.FocusReason.TabFocusReason)
        env.pump()
        self.assertNotEqual(before, item.grab().toImage())


class Places(Small):
    """「摆放」，和小窗能缩到多小。"""

    def setUp(self):
        super().setUp()
        self.now()                                                # 先喂过一拍：没喂过的，列表还占着地方，量出来的最矮多高不对

    def pick(self, frame, *words):
        menu = frame.places()
        for word in words:
            next(action for action in menu.actions() if action.text() == word).trigger()
        env.pump()

    def inside(self, frame, area):
        """「放回去」和叉都在屏幕里。"""
        return area.contains(frame.geometry())

    def test_corners(self):
        frame, area = self.out(self.block("home/today"), user=True), self.host.areas()[0]
        self.pick(frame, "小")
        for word, right, low in (("左上", 0, 0), ("右上", 1, 0), ("左下", 0, 1), ("右下", 1, 1)):
            self.pick(frame, word)
            rect = frame.geometry()
            want = (area.right() - rect.right() if right else rect.left() - area.left(), area.bottom() - rect.bottom() if low else rect.top() - area.top())
            self.assertEqual((12, 12), want, word)

    def test_corner_while_an_alert_is_showing(self):
        """正为提醒条撑高着的时候点「右下」：整个露在屏幕里，收了以后还是在那个角上，不会停在高出一截的地方。"""
        area = self.host.areas()[0]
        frame, before = self.small(where="左上")
        self.now(fresh=self.finds(1))
        self.pick(frame, "右下")
        self.assertTrue(self.inside(frame, area))
        self.now()
        self.assertEqual(before.size(), frame.size())
        self.assertEqual((12, 12), (area.right() - frame.geometry().right(), area.bottom() - frame.geometry().bottom()))

    def test_put_back_while_an_alert_is_showing(self):
        """为提醒条撑高着的时候放了回去，提醒收了再拿出来：还是他摆的那么大，在老地方。"""
        frame, before = self.small()
        self.now(fresh=self.finds(1))
        self.assertGreater(frame.height(), before.height())
        frame.close()
        env.pump()
        self.now()
        self.out(self.block("home/start"), user=True)
        self.assertEqual((before, before), (frame.geometry(), self.written()))

    def test_sizes(self):
        """一次比一次大。先贴着右下角再点「大」，整个还在屏幕里。"""
        area = self.host.areas()[0]
        for slot in ("home/today", "home/start"):
            frame, seen = self.out(self.block(slot), user=True), []
            least = frame.minimumSize()
            for word, times in (("小", 1), ("中", 1.4), ("大", 2)):
                self.pick(frame, "右下", word)
                seen.append(frame.size())
                self.assertAlmostEqual(least.width() * times, frame.width(), delta=1)
                self.assertTrue(self.inside(frame, area), word)
            self.assertTrue(seen[0].width() < seen[1].width() < seen[2].width() and seen[0].height() < seen[1].height() < seen[2].height())
            frame.close()

    def test_another_screen(self):
        frame = self.out(self.block("home/today"), user=True)
        first, second = self.host.areas()
        self.pick(frame, "左上", "另一块屏幕")
        self.assertTrue(self.inside(frame, second))
        self.pick(frame, "另一块屏幕")
        self.assertTrue(self.inside(frame, first))
        with patch.object(self.host, "areas", lambda: [first]):
            self.assertNotIn("另一块屏幕", [action.text() for action in frame.places().actions()])

    def test_maximized_first_comes_back(self):
        frame = self.out(self.block("home/today"), user=True)
        size = frame.size()
        frame.showMaximized()
        env.pump()
        self.pick(frame, "左上")
        self.assertEqual((False, size), (frame.isMaximized(), frame.size()))

    def small(self, slot="home/start", where="右下"):
        """缩到最小、摆在角上的小窗，顶上那几条都已经收了。返回小窗和它现在的位置。"""
        frame = self.out(self.block(slot), user=True)
        frame.stop_strip.offer()
        self.now()
        self.pick(frame, "小", where)
        return frame, frame.geometry()

    def written(self, key="panel:start"):
        """这时软件要是崩了，下次打开照哪里摆。"""
        self.host.save()
        return QRect(*self.saved()[key]["rect"])

    def test_an_alert_while_it_is_minimized_or_maximized(self):
        """收在任务栏里、铺满屏幕的时候来了提醒：点回来整个还在屏幕里，底下的「停止」看得见。提醒收了，还是他摆的那么大、在那个位置。"""
        area = self.host.areas()[0]
        frame, before = self.small()
        for away in (frame.showMinimized, frame.showMaximized):
            with self.subTest(away.__name__):
                away()
                env.pump()
                self.now(fresh=self.finds(1))
                self.assertEqual(before, self.written())
                frame.showNormal()
                env.pump()
                self.assertTrue(self.inside(frame, area))
                self.assertGreater(frame.height(), before.height())
                self.assertEqual(before, self.written())
                self.now()
                self.assertEqual((before, before), (frame.geometry(), self.written()))

    def test_a_beat_comes_before_the_system_says_it_is_back(self):
        """收着的时候来了提醒，点回来：系统的消息还在排队，每拍那一眼先到。眼前的和它自己记的一样大，提醒收了还是他摆的样子。"""
        frame, before = self.small()
        for away in (frame.showMinimized, frame.showMaximized):
            with self.subTest(away.__name__):
                away()
                env.pump()
                self.now(fresh=self.finds(1))
                frame.showNormal()
                frame.fit_minimum()
                self.assertEqual(frame.geometry(), frame.windowHandle().geometry())
                env.pump()
                frame.fit_minimum()
                self.assertGreater(frame.height(), before.height())
                self.assertEqual(before, self.written())
                self.now()
                self.assertEqual((before, before), (frame.geometry(), self.written()))

    def test_taken_out_while_an_alert_is_showing(self):
        """正写着「又发现一只」的时候拿出来：在老地方，为它撑高的那一截也整个在屏幕里；收了提醒缩回去。"""
        area = self.host.areas()[0]
        frame, before = self.small()
        frame.close()
        env.pump()
        self.now(fresh=self.finds(1))
        frame = self.out(self.block("home/start"), user=True)
        self.assertTrue(self.inside(frame, area))
        self.assertGreater(frame.height(), before.height())
        self.assertEqual(before, self.written())
        self.now()
        self.assertEqual((before, before), (frame.geometry(), self.written()))

    def test_sizes_do_not_count_what_is_written_on_top(self):
        """顶上正挂着提醒条的时候点「小」「大」：收了以后，和没有它时点的一样大。"""
        for slot in ("home/start", "home/today"):
            frame, _rect = self.small(slot, "左上")
            for word in ("小", "大"):
                self.pick(frame, word)
                plain = frame.size()
                self.now(fresh=self.finds(1))
                self.pick(frame, word)
                self.now()
                self.assertEqual(plain, frame.size(), (slot, word))
            frame.close()
            env.pump()

    def test_another_screen_while_an_alert_is_showing(self):
        """两块一样大的屏幕，角上的小窗正为提醒条撑高着：搬过去以后也要整个露在那一块里。"""
        areas = [QRect(0, 0, 1900, 1000), QRect(2560, 100, 1900, 1000)]
        with patch.object(self.host, "areas", lambda: areas):
            frame, before = self.small()
            self.now(fresh=self.finds(1))
            self.pick(frame, "另一块屏幕")
            self.assertTrue(self.inside(frame, areas[1]))
            self.now()
            self.assertEqual(before.translated(areas[1].topLeft()), frame.geometry())

    def test_two_alerts_at_any_height_it_stays_put(self):
        """来了两条提醒：不管「开始跑图」这个小窗多高，露几条、是不是小条都定下来，不会一拍换一个样子，「停止」跟着换地方。"""
        frame, _rect = self.small()
        self.shell.note("two", "说一声")
        for high in range(330, 520, 14):
            frame.put(QRect(300, 200, 500, high))
            seen = []
            for _ in range(4):
                self.now(fresh=self.finds(1))
                seen.append((len(frame.alerts.rows), frame.page.tiny, frame.page.geometry().getRect()))
            self.assertEqual(1, len(set(seen[1:])), (high, seen))

    def test_a_picture_inside_does_not_make_it_grow(self):
        """「这一只」里的截图是剩多少地方画多大。算最矮多高时不能算它，不然小窗自己一拍一拍长高，还拖不矮。"""
        from PySide6.QtGui import QColor, QImage
        from src.ui.panels import Feed
        from tests.test_found_panels import find
        shot, body = QImage(960, 540, QImage.Format.Format_RGB32), self.block("found/one")
        shot.fill(QColor("green"))
        frame = self.out(body, user=True)
        frame.stop_strip.offer()
        with patch.object(self.shell, "_feed"):
            body.feed(Feed(self.shell.state.view, self.shell.state.facts, find=find("1"), shot=shot))
            for high in (700, 420, 360):
                frame.put(QRect(300, 200, 480, high))
                env.pump()
                for _ in range(3):
                    self.host.tick()
                    env.pump()
                self.assertEqual(QRect(300, 200, 480, high), frame.geometry())
                self.assertTrue(body.image.isVisible() or high == 360)

    def test_a_short_block_first_time_out(self):
        """「上一趟」「帮我盯着」比小窗最矮还矮，第一次拿出来就垫高了。这不是临时撑高：推到屏幕边上只露一截，来一次提醒、放回去再拿，都还在他推的那里。"""
        area = self.host.areas()[0]
        with patch.object(self.host, "areas", lambda: [area]):
            for slot, key in (("home/watch", "panel:watch"), ("home/last", "panel:last")):
                with self.subTest(slot):
                    frame = self.out(self.block(slot), user=True)
                    frame.stop_strip.offer()
                    self.now()
                    self.assertEqual(frame.geometry(), self.written(key))
                    frame.setGeometry(QRect(QPoint(area.right() - 200, 300), frame.size()))
                    before = frame.geometry()
                    self.now(fresh=self.finds(1))
                    self.now()
                    self.assertEqual((before, before), (frame.geometry(), self.written(key)))
                    frame.close()
                    env.pump()
                    self.assertEqual(before, self.out(self.block(slot), user=True).geometry())
                    frame.close()
                    env.pump()

    def test_restored_to_where_windows_put_it(self):
        """按住标题拖到屏幕最上边，Windows 把它铺满；双击标题还原，Windows 把它放回拖之前的地方。照这个记，来提醒时不能跳回最上边。"""
        area = self.host.areas()[0]
        frame, before = self.small("home/today", "左下")
        frame.setGeometry(QRect(QPoint(700, area.top()), frame.size()))       # 拖到最上边
        frame.showMaximized()
        env.pump()
        with patch.object(frame, "large", return_value=True):                 # 位置先回来，后说「不铺满了」
            frame.showNormal()
            frame.setGeometry(before)
        env.pump()
        self.assertEqual((before, before), (frame.geometry(), self.written("panel:today")))
        self.now(fresh=self.finds(1))
        self.now()
        self.assertEqual((before, before), (frame.geometry(), self.written("panel:today")))

    def test_only_one_side_changed_while_it_is_stretched(self):
        """正为提醒条撑高、往上顶着的时候只拉宽：宽的留下，撑高的那一截、顶上去的那一截收了照样还回去。拉高的，就照拉完的样子。"""
        frame, before = self.small(where="右下")
        self.now(fresh=self.finds(1))
        tall = frame.geometry()
        self.assertTrue(tall.height() > before.height() and tall.top() < before.top())
        frame.setGeometry(tall.adjusted(-100, 0, 0, 0))                       # 拖左边
        self.now()
        self.assertEqual(before.adjusted(-100, 0, 0, 0), frame.geometry())
        self.now(fresh=self.finds(1))
        rect = frame.geometry().adjusted(0, -60, 0, 0)                        # 拖上边
        frame.setGeometry(rect)
        self.now()
        self.assertEqual((rect, rect), (frame.geometry(), self.written()))

    def test_maximized_and_back_while_it_is_stretched(self):
        """撑高着的时候点最大化、再点还原：Windows 先还大小、后还位置，中间那一下不能当成他摆的。收了提醒还在原来那个角上。"""
        frame, before = self.small(where="右下")
        self.now(fresh=self.finds(1))
        self.assertLess(frame.geometry().top(), before.top())
        frame.showMaximized()
        env.pump()
        frame.showNormal()
        env.pump()
        self.now()
        self.assertEqual((before, before), (frame.geometry(), self.written()))

    def test_screen_shrinks_while_it_is_maximized(self):
        """铺满着的时候屏幕变小了，点还原：整个露在屏幕里。Windows 还原出来的是旧位置，不能照它记。"""
        frame, _rect = self.small("home/today", "右上")
        frame.setGeometry(QRect(1700, 300, 500, 500))
        frame.showMaximized()
        env.pump()
        area = QRect(0, 0, 1920, 1040)
        with patch.object(self.host, "areas", lambda: [area]):
            self.host.refit()
            frame.showNormal()
            env.pump()
            self.now()
            self.assertEqual((True, QSize(500, 500)), (self.inside(frame, area), frame.size()))
            self.assertEqual(frame.geometry(), self.written("panel:today"))

    def test_pulled_wider_by_hand_while_an_alert_is_showing(self):
        """挂着提醒、按住右边拉宽：拉过了 400，提醒条上的按钮换回一行，要的高变了。拖着的时候不动它，松手再量；最后只有宽是他改的。"""
        frame, before = self.small(where="左上")
        self.now(fresh=self.finds(1))
        tall = frame.height()
        env_tell(frame, BEGIN)
        for wide in range(before.width(), 520, 40):
            frame.setGeometry(QRect(frame.pos(), QSize(wide, tall)))
            self.host.tick()
            self.assertEqual(tall, frame.height(), "正拖着，不跟他抢")
        env_tell(frame, END)
        env.pump()
        self.assertEqual(before.height(), self.written().height())
        self.now()
        self.assertEqual((QSize(wide, before.height()), before.topLeft()), (frame.size(), frame.pos()))
        self.assertEqual(frame.geometry(), self.written())

    def test_pushed_over_the_edge_on_purpose(self):
        """故意推到屏幕外面、只露一截的：来提醒时整个露出来，收了还回到他推的那个地方。他趁这时候挪了，就留在挪到的地方。"""
        area = self.host.areas()[0]
        frame, _rect = self.small("home/today", "右上")
        frame.setGeometry(QRect(area.right() - 180, 300, frame.width(), frame.height()))
        before = frame.geometry()
        with patch.object(self.host, "areas", lambda: [area]):
            self.now(fresh=self.finds(1))
            self.assertTrue(self.inside(frame, area))
            self.now()
            self.assertEqual((before, before), (frame.geometry(), self.written("panel:today")))
            self.now(fresh=self.finds(1))
            frame.setGeometry(QRect(400, 500, frame.width(), frame.height()))
            self.now()
            self.assertEqual(QRect(400, 500, before.width(), before.height()), frame.geometry())

    def test_windows_makes_it_big_by_itself(self):
        """双击标题、贴到屏幕上边：Windows 先来改大小，后说「最大化了」。半路上不能把铺满的样子当成他摆的。"""
        from src.ui import native
        frame, before = self.small()
        with patch.object(native, "zoomed", return_value=True):
            frame.setGeometry(self.host.areas()[0])
        self.assertEqual(before, self.written())

    def test_not_a_step(self):
        frame = self.out(self.block("home/today"), user=True)
        count = len(self.host.history.steps)
        self.pick(frame, "左上", "大", "另一块屏幕")
        frame.set_pinned(False)
        self.assertEqual(count, len(self.host.history.steps))
        self.host.save()
        self.assertEqual([list(frame.geometry().getRect()), False], [self.saved()["panel:today"][name] for name in ("rect", "pinned")])

    def test_the_menu_is_thrown_away(self):
        frame = self.out(self.block("home/today"), user=True)
        count = len(QApplication.topLevelWidgets())
        for _ in range(3):
            menu = frame.places()
            menu.popup(frame.pos())
            menu.hide()
            env.pump()
        self.assertEqual(count, len(QApplication.topLevelWidgets()))

    def test_grows_with_what_is_inside_and_stays_on_screen(self):
        """里面的字多了，最小就跟着高。贴着屏幕右下角的，撑大以后要挪回来。"""
        frame, area = self.out(self.block("home/last"), user=True), self.host.areas()[0]
        self.pick(frame, "小", "右下")
        with patch.object(self.host, "least", return_value=frame.size() + QSize(80, 160)):
            frame.fit_minimum()
        self.assertTrue(self.inside(frame, area))

    def test_makes_room_for_an_alert_and_gives_it_back(self):
        """小窗缩得很小时来了一条发现：临时撑高，话和两个按钮都看得见，里面的东西没被压没；收了以后缩回原来的样子，存盘里一直是原来的。"""
        from tests.test_home_panels import clipped
        area = self.host.areas()[0]
        for slot in ("home/last", "home/start", "home/today"):
            frame, body = self.out(self.block(slot), user=True), self.block(slot)
            frame.stop_strip.offer()
            self.now()
            self.pick(frame, "小", "右下")
            before = frame.geometry()
            self.shell.note("two", "说一声")
            self.now(fresh=self.finds(3))
            row = frame.alerts.rows[0]
            with self.subTest(slot):
                self.assertEqual(1 if slot == "home/start" else 2, len(frame.alerts.rows))
                self.assertEqual([], clipped(body))
                self.assertTrue(self.inside(frame, area))
                self.assertGreaterEqual(row.title.width(), row.title.fontMetrics().horizontalAdvance("又发现一只"), "标题露不出几个字")
                for button in row.buttons:
                    self.assertTrue(frame.rect().contains(QRect(button.mapTo(frame, button.rect().topLeft()), button.size())))
                    self.assertGreaterEqual(button.width(), button.sizeHint().width())
                self.host.save()
                self.assertEqual(list(before.getRect()), self.saved()[self.host.stable_key(body)]["rect"])
                self.shell.notes.pop("two")
                self.now()
                self.assertEqual(before, frame.geometry())
                self.now(fresh=self.finds(1))
                frame.setGeometry(QRect(300, 200, 700, 620))         # 这时候他自己改了大小，就按他改的
                self.now()
                self.assertEqual(QRect(300, 200, 700, 620), frame.geometry())
            frame.close()
            env.pump()

    def test_taken_out_narrow_while_something_is_being_said(self):
        """提醒条正写着「又发现一只」的时候拿出来的窄小窗：按钮照样换到第二行，地点和时间露得出来。"""
        self.now(fresh=self.finds(1))
        spot = self.host.store.spot("panel:today")
        spot.rect = [1500, 200, 320, 400]
        frame = self.out(self.block("home/today"), user=True)
        env.pump()
        row = frame.alerts.rows[0]
        self.assertTrue(row.low)
        self.assertGreater(row.line.width(), 200)
        frame.setGeometry(1500, 200, 640, 400)
        env.pump()
        self.assertFalse(row.low)

    def test_every_block_at_its_smallest(self):
        """每一块都缩到最小：标题栏上的按钮都点得到，名字露得出五个字，里面的字没被切掉。"""
        from tests.test_home_panels import clipped
        self.window._kibo_mode.choose("advanced")
        self.now()
        for key, spec in self.bench.panels.items():
            if spec.old:
                continue
            page = self.shell.page_with(key)
            body = self.block(self.bench.slot(key, page))
            for mode in ("advanced", "simple"):
                self.window._kibo_mode.choose(mode)
                if not self.shell.allowed(key):
                    continue
                with self.subTest(key, mode=mode):
                    frame = self.out(body)
                    self.shell.refresh()
                    env.pump()
                    for turn in range(40):                         # 有的一露面才去后台读资料，字晚一会儿才换，每秒会再量一次
                        self.host.tick()
                        frame.setGeometry(QRect(frame.pos(), frame.minimumSize()))
                        env.pump(.02)
                        if turn > 1 and not clipped(body):
                            break
                    self.assertLessEqual(frame.width(), max(320, spec.min_w))
                    bar = frame.title_bar
                    for button in (frame.pin_button, frame.place_button, frame.back_button, bar.close_button):
                        self.assertTrue(button.isVisible())
                        self.assertTrue(bar.rect().contains(QRect(button.mapTo(bar, button.rect().topLeft()), button.size())), button.accessibleName())
                    shown = bar.title_label.text()
                    self.assertTrue(shown == frame.name or len(shown.rstrip("…")) >= 5, shown)
                    self.assertGreaterEqual(bar.title_label.width(), bar.title_label.fontMetrics().horizontalAdvance(shown))
                    self.assertEqual([], clipped(body))
                    self.host.dock(body)


class TitleBar(Small):
    """窄了怎么让：标签、最小化和最大化、小箭头、图标，最后是透明度。"""

    def seen(self, frame, width):
        frame.setGeometry(100, 100, width, 400)
        env.pump()
        bar = frame.title_bar
        parts = dict(label=frame.label, small=bar.minimize_button, big=bar.maximize_button, icon=bar.icon_label, fade=frame.fade_button)
        self.assertTrue(all(button.isVisible() for button in (frame.pin_button, frame.place_button, frame.back_button, bar.close_button)))
        return {name for name, part in parts.items() if part is not None and part.isVisible()}

    def test_gives_way_in_order(self):
        for mode, extra in (("simple", set()), ("advanced", {"fade"})):
            self.window._kibo_mode.choose(mode)
            frame = self.out(self.block("home/start"), user=True)
            before, orders = None, []
            for width in range(700, 319, -5):
                seen = self.seen(frame, width)
                if before is not None and seen != before:
                    self.assertLess(seen, before, "只会越来越少")
                    orders.append(before - seen)
                before = seen
            self.assertEqual([{"label"}, {"small", "big"}], orders[:2])
            self.assertEqual({"label", "small", "big", "icon"} | extra, self.seen(frame, 700))
            self.assertIn("开始跑图", frame.title_bar.title_label.text())
            frame.close()

    def test_opacity_moves_into_the_menu(self):
        self.window._kibo_mode.choose("advanced")
        frame = self.out(self.block("home/today"), user=True)
        self.seen(frame, 700)
        self.assertNotIn("调透明度…", [action.text() for action in frame.places().actions()])
        self.assertNotIn("fade", self.seen(frame, frame.minimumWidth()))
        menu = frame.places()
        next(action for action in menu.actions() if action.text() == "调透明度…").trigger()
        self.assertTrue(frame.fade_card.isVisible())
        frame.slider.setValue(60)
        self.assertAlmostEqual(.6, frame.windowOpacity(), delta=.01)

    def test_opacity_card_does_not_cover_stop(self):
        self.window._kibo_mode.choose("advanced")
        frame = self.out(self.block("home/today"), user=True)
        self.now(**self.RUN)
        frame.fade_button.clicked.emit()
        env.pump()
        stop = frame.stop_strip
        self.assertTrue(stop.isVisible())
        self.assertGreaterEqual(frame.fade_card.y(), stop.mapTo(frame, stop.rect().bottomLeft()).y())

    def test_only_says_how_to_stop_while_the_mouse_goes_through(self):
        frame = self.out(self.block("home/today"), user=True)
        frame.setGeometry(100, 100, frame.minimumWidth(), 400)
        env.pump()
        before = self.seen(frame, frame.minimumWidth())
        self.window.run_bar.hotkey = lambda: "F9"
        frame.set_guard(True, False)
        env.pump()
        label, bar = frame.title_bar.title_label, frame.title_bar
        self.assertEqual("跑图中，鼠标会穿过去。要停按 F9", label.text(), "一个字都不能省")
        self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
        self.assertFalse(any(button.isVisible() for button in (frame.pin_button, frame.place_button, frame.back_button, bar.close_button, bar.minimize_button)))
        self.window.run_bar.hotkey = lambda: ""
        frame.set_guard(True, False)
        self.assertEqual("跑图中，鼠标会穿过去。要停到主窗口点「停止」", label.toolTip() or label.text())
        frame.set_guard(False, False)
        self.assertEqual(before, self.seen(frame, frame.minimumWidth()))
        self.assertEqual("今天的发现", label.text())

    def test_long_name_is_told_in_full(self):
        self.window._kibo_mode.choose("advanced")
        frame = self.out(self.shell.widgets["diagnosis"], user=True)
        frame.name = "截图和认字检查和别的什么" * 9
        self.seen(frame, frame.minimumWidth())
        label = frame.title_bar.title_label
        self.assertTrue(label.text().endswith("…"))
        self.assertEqual(frame.name, label.toolTip())


class Changes(Small):
    """换模式、屏幕变了。"""

    def test_a_page_both_modes_have_stays(self):
        self.window._kibo_mode.choose("advanced")
        found, auto = self.whole("found"), self.whole("auto")
        found.setGeometry(300, 200, 900, 640)
        auto.setGeometry(500, 300, 1000, 700)
        env.pump()
        self.assertIn("runs", found.page.shells)
        self.window._kibo_mode.choose("simple")
        env.pump()
        self.assertEqual(["page:found"], self.names())
        self.assertEqual({"history", "one"}, set(found.page.shells))
        self.assertEqual(QRect(300, 200, 900, 640), found.geometry())
        self.window._kibo_mode.choose("advanced")
        env.pump()
        self.assertEqual(["page:auto", "page:found"], self.names())
        self.assertIn("runs", found.page.shells)
        self.assertEqual(QRect(500, 300, 1000, 700), self.host.frame_of(self.block("auto/start")).geometry())

    def test_a_page_only_the_other_mode_has(self):
        """进阶里拿出去过整页「自动跑图」。换成简易以后撤销、重开，都不能冒出一个没拿过的「开始跑图」；换回进阶它还在。"""
        mode = self.window._kibo_mode
        mode.choose("advanced")
        self.whole("auto")
        mode.choose("simple")
        self.shell.go("home")
        self.assertEqual([], self.names())
        self.bench.nudge("last", "up")
        self.host.history.undo()
        self.assertEqual([], self.names())
        self.assertEqual([], self.host.restore())
        mode.choose("advanced")
        env.pump()
        self.assertEqual(["page:auto"], self.names())

    def test_a_page_that_is_down_to_one_block(self):
        """记着整页在外面，可这一页现在只剩一块了：摆出来的是那一块，记在它名下。放回去就是放回去了，下次不再冒出来。"""
        for key in ("today", "last", "watch"):
            self.bench.set_shown(key, False)
        spots = self.host.store.spots
        spots["page:home"] = type(self.host.store.spot("panel:today"))(open=True, rect=[500, 300, 700, 600], page="home")
        self.assertEqual(1, len(self.host.restore()))
        self.assertEqual(["panel:start"], self.names())
        self.assertEqual(QRect(500, 300, 700, 600), self.host.frame_of(self.block("home/start")).geometry())
        self.host.dock_all()
        self.assertEqual([], self.host.restore())

    def test_screen_unplugged_while_it_is_minimized(self):
        """收在任务栏里的时候那块屏幕拔了：点回来要在剩下的这块上。"""
        frame = self.out(self.block("home/today"), user=True)
        frame.setGeometry(2700, 200, 500, 500)
        env.pump()
        frame.showMinimized()
        env.pump()
        first = self.host.areas()[0]
        with patch.object(self.host, "areas", lambda: [first]):
            self.host.refit()
            frame.showNormal()
            env.pump()
        self.assertTrue(first.contains(frame.geometry()))

    def test_screen_unplugged(self):
        frame = self.whole()
        frame.setGeometry(2700, 200, 900, 700)
        env.pump()
        first = self.host.areas()[0]
        with patch.object(self.host, "areas", lambda: [first]):
            self.host.refit()
        self.assertTrue(first.contains(frame.geometry()))
        self.assertEqual(900, frame.width())


class Remembered(Small):
    """重开软件：整页的、单块的都回到老地方；第 1 版的记录也接得上。"""
    auto_start = 20
    record = {"version": 1, "screens": [], "pages": {
        "home/today": {"open": True, "rect": [500, 300, 420, 360], "pinned": False, "opacity": .8, "maximized": False},
        "auto/start": {"open": True, "rect": [900, 300, 500, 600]}}}

    def reopen(self):
        self.host.save()
        self.window._kibo_mode.prefs.opened()
        env.reopened()
        self.task.config, self.task.default_config = {}, {}      # 框架的任务页造表单时不认普通字典里的设置
        self.rebuild()
        self.shell = self.window._kibo_shell
        self.host, self.bench = self.shell.host, self.shell.bench
        self.shell.arrange()
        env.pump(.05)

    def test_from_the_first_format(self):
        env.pump(.1)
        self.assertEqual(["panel:start", "panel:today"], self.names(), "「开始跑图」是从进阶的页上拿的，简易里也有它，照样摆出来")
        frame = self.host.frame_of(self.block("home/today"))
        self.assertEqual((QRect(500, 300, 420, 360), False), (frame.geometry(), frame.pinned))
        self.assertAlmostEqual(.8, frame.windowOpacity(), delta=.01)

    def test_whole_page_comes_back(self):
        env.pump(.1)
        self.host.dock_all()
        frame = self.whole()
        frame.setGeometry(620, 240, 800, 660)
        frame.set_pinned(False)
        today = self.out(self.block("home/today"), user=True)
        today.setGeometry(1500, 200, 400, 400)
        env.pump()
        self.reopen()
        self.assertEqual(["page:home", "panel:today"], self.names())
        frame = self.host.frame_of(self.block("home/last"))
        self.assertEqual((QRect(620, 240, 800, 660), False), (frame.geometry(), frame.pinned))
        self.assertEqual(QRect(1500, 200, 400, 400), self.host.frame_of(self.block("home/today")).geometry())
        self.assertIn("「首页」在外面的小窗里", self.note())
        self.assertEqual([], self.host.history.steps, "软件自己摆出来的不算一步")

    def test_old_interface_and_back(self):
        """新外壳里摆的，用回旧界面还在老地方；旧界面里挪过，用户在新外壳里的摆法和别的小窗都不能冲掉。"""
        from src.ui.layout_store import LayoutStore
        env.pump(.1)
        self.host.dock_all()
        self.bench.nudge("watch", "up")
        self.shell.go("map")
        self.out(self.page("MapTab"), user=True).setGeometry(700, 200, 800, 600)
        env.pump()
        self.host.save()
        before = json.loads(env.LAYOUT.read_text("utf-8"))
        store = LayoutStore(env.LAYOUT)
        self.assertEqual([700, 200, 800, 600], store.spot("panel:map").rect)
        store.spot("panel:map").rect = [10, 20, 800, 600]
        store.save()
        after = json.loads(env.LAYOUT.read_text("utf-8"))
        self.assertEqual((before["simple"], before["advanced"]), (after["simple"], after["advanced"]))
        self.assertEqual({**before["windows"], "panel:map": {**before["windows"]["panel:map"], "rect": [10, 20, 800, 600]}}, after["windows"])


class Desktop(Shelled):
    """软件在后台的时候，恢复上次最大化的小窗不能抢走游戏的焦点：先照平时大小摆，等用户点到它再最大化。"""

    def test_maximized_later(self):
        body = self.shell.content("home/today")
        self.host.store.spots["panel:today"] = spot = type(self.host.store.spot("panel:today"))(open=True, rect=[300, 200, 500, 400], maximized=True)
        with patch.object(QApplication, "applicationState", return_value=Qt.ApplicationState.ApplicationInactive):
            frame = self.host.detach(body)
        self.assertEqual((False, True), (frame.isMaximized(), frame.wide_later))
        self.host.save()
        self.assertTrue(self.saved()["panel:today"]["maximized"], "还没轮到最大化就关了软件，下次照样记得")
        with patch.object(type(frame), "isActiveWindow", return_value=True):
            QApplication.sendEvent(frame, env_event())
        self.assertTrue(frame.isMaximized() and not frame.wide_later)
        self.assertIsNotNone(spot)


def env_event():
    from PySide6.QtCore import QEvent
    return QEvent(QEvent.Type.ActivationChange)


class Question(Small):
    """主窗口在问问题：先盖到按着图钉的小窗上面，答完放回去。"""

    def test_above_pinned_windows_until_answered(self):
        from src.ui import native
        frame = self.out(self.block("home/today"), user=True)
        with patch.object(native, "topmost") as top:
            self.now(**self.RUN)
            for _ in range(2):                                    # 连着点两下叉，只问一次
                self.window.close()
                env.pump()
            main = int(self.window.winId())
            self.assertEqual([(main, True)], [call.args for call in top.call_args_list])
            self.shell._ask.reject()
            env.pump()
            self.assertEqual((main, False), top.call_args.args)
            top.reset_mock()
            frame.set_pinned(False)
            top.reset_mock()
            self.window.close()
            env.pump()
            self.shell._ask.reject()
            top.assert_not_called()

    def test_questions_asked_by_others_too(self):
        """给线起名字、找回看错的那种问题，不是外壳问的，也不能被小窗挡住。"""
        from ok.ui.qt.kit.dialogs import Dialog
        from src.ui import native
        self.out(self.block("home/today"), user=True)
        self.now()
        main = int(self.window.winId())
        with patch.object(native, "topmost") as top:
            dialog = Dialog(self.page("MapTab"), "给这条线起个名字")
            dialog.open()
            self.shell.beat()
            self.shell.beat()
            self.assertEqual([(main, True)], [call.args for call in top.call_args_list])
            dialog.reject()
            self.shell.beat()
            self.assertEqual((main, False), top.call_args.args)

    def test_lets_go_as_soon_as_he_turns_to_the_game(self):
        """开着小卡切去游戏：当场放下来，让到游戏后面，不等下一拍。"""
        from src.ui import native
        self.out(self.block("home/today"), user=True)
        self.now()
        main = int(self.window.winId())
        with patch.object(native, "topmost") as top, patch.object(native, "step_back") as back:
            self.host.set_unlocked(True)
            self.shell.edit.nudge("home/last")
            self.assertEqual([(main, True)], [call.args for call in top.call_args_list])
            with patch.object(QApplication, "activeWindow", return_value=None):
                self.shell._app_state(Qt.ApplicationState.ApplicationInactive)
                env.pump(.2)
            back.assert_called_once_with(main)
            self.shell.edit.card.close_popover()

    def test_never_stays_above_the_game(self):
        """问题没答就切去游戏了：主窗口放下来，不能一直压在游戏上面。切回来再抬上去。"""
        from src.ui import native
        self.out(self.block("home/today"), user=True)
        self.now(**self.RUN)
        with patch.object(native, "topmost") as top:
            self.window.close()
            env.pump()
            for here, want in ((None, False), (self.window, True)):
                with patch.object(QApplication, "activeWindow", return_value=here):
                    self.shell.beat()
                self.assertEqual((int(self.window.winId()), want), top.call_args.args)
        self.shell._ask.reject()


if __name__ == "__main__":
    unittest.main()
