"""离屏检查主窗口和最小小窗。用假任务和临时设置，不接游戏。"""
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

from tests import _floating_env as env
from tests.test_home_panels import clipped, settle
from tests.test_shell import Shelled
from tests.test_ui_state import SPENT

load_tests = env.own_process(__name__)


class Navigation(Shelled):
    def test_folded_sidebar_keeps_current_name_next_to_status(self):
        self.window.resize(900, 640)
        self.now(**self.RUN)
        self.window._kibo_mode.choose("advanced")
        shell = self.shell
        shell.go("stats")
        settle()
        page = shell.strip.page
        self.assertTrue(page.isVisible())
        self.assertEqual(shell.page_name("stats"), page.text())
        shell.store.boards["advanced"].names["stats"] = "<我的记录>今天和以前的统计"
        shell.show_nav(again=True)
        settle()
        self.assertEqual(shell.page_name("stats"), page.toolTip())
        self.assertEqual(Qt.TextFormat.PlainText, page.textFormat())
        self.assertTrue(shell.strip.stop.isVisible() and shell.strip.text.text())
        shell.go("home")
        settle()
        self.assertEqual(shell.page_name("home"), page.text())
        self.window.resize(1280, 720)
        settle()
        self.assertFalse(page.isVisible())

    def check_page(self, key):
        settle()
        nav = self.shell.nav
        item, view = nav.item(key), nav._scroll.viewport()
        self.assertTrue(item.isVisible() and item.isChecked(), key)
        top = item.mapTo(view, QPoint()).y()
        self.assertGreaterEqual(top, 0, key)
        self.assertLessEqual(top + item.height(), view.height(), key)

    def test_reveal_current_even_if_tucked_or_opened_from_another_page(self):
        self.window.resize(900, 520)
        self.now()
        nav = self.shell.nav
        nav.item("setting").setFocus(Qt.FocusReason.TabFocusReason)
        for mode in ("advanced", "simple"):
            self.window._kibo_mode.choose(mode)
            for key in ("stats", "diagnosis", "home"):
                with self.subTest(mode=mode, page=key):
                    self.shell.go(key)
                    self.check_page(key)
                    self.assertIs(QApplication.focusWidget(), nav.item("setting"))

    def test_shrink_and_quick_jumps_follow_only_the_last_page(self):
        self.window.resize(1280, 1040)
        self.now()
        self.shell.go("stats")
        self.check_page("stats")
        self.window.resize(1280, 500)
        self.check_page("stats")
        self.shell.go("home")
        self.shell.go("stats")
        self.shell.go("setting")
        settle()
        self.assertTrue(self.shell.nav.item("setting").isChecked())
        self.shell.go("home")
        self.check_page("home")
        bar = self.shell.nav._scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum())
        self.shell.refresh()
        settle()
        self.assertEqual(bar.maximum(), bar.value(), "看别的页名时，状态刷新不抢滚轮")


class Home(Shelled):
    mode = "simple"

    def setUp(self):
        super().setUp()
        self.window.resize(900, 640)
        self.now(spent=SPENT)
        settle()

    def test_tab_visits_options_from_top_to_bottom(self):
        start = self.shell.start
        for step in ({}, self.RUN, {}):
            self.now(spent=SPENT, **step)
            settle()
            if step:
                continue
            # 中间这两张卡片在跑图时会搬家。停下来回到原位，焦点也要跟回来。
            order = []
            widget = start.maps[-1]
            while widget is not start.go:
                widget = widget.nextInFocusChain()
                self.assertIsNot(widget, start.maps[-1])
                if widget.isVisible() and widget.isEnabled() and widget.focusPolicy() & Qt.FocusPolicy.TabFocus:
                    order.append(widget)
            self.assertEqual(list(start.where.card.values()), order[:2])
            self.assertTrue(start.found.isAncestorOf(order[2]))

    def test_short_flight_numbers_fit_on_one_line(self):
        self.now(**self.RUN)
        settle()
        start = self.shell.start
        for value, note in start.numbers:
            self.assertGreaterEqual(value.width(), value.fontMetrics().horizontalAdvance(value.text()), value.text())
        note = start.numbers[0][1]
        self.assertGreaterEqual(note.width(), note.fontMetrics().horizontalAdvance(note.text()))
        self.assertTrue(start.go.isVisible())
        self.assertEqual(0, start.area.verticalScrollBar().maximum())

    def test_mode_notice_leaves_both_stop_choices_in_view(self):
        """小屏上刚从进阶换回简易，有一条设置还在用的提醒，也得完整看见两颗按钮。"""
        self.window._kibo_mode.choose("advanced")
        self.window._kibo_mode.choose("simple")
        self.now(**(self.RUN | dict(phase="pause", leave="stop", keys_up=True)))
        slide = self.shell.stack._slide
        slide.setCurrentTime(slide.duration())
        settle()
        start = self.shell.start
        self.assertTrue(self.shell.stack.isVisible())
        self.assertTrue(start.stay_card.isVisible())
        for button in (start.go, start.second):
            self.assertTrue(button.isVisible())
            self.assertEqual(button.height(), button.visibleRegion().boundingRect().height(), button.text())
        self.assertEqual([], clipped(start))

    def test_first_choices_keep_mouse_warning_and_fit_in_two_lines(self):
        from tests.test_home_panels import NEW
        self.now(**NEW)
        settle()
        first = self.shell.start.view.options
        self.assertIn("鼠标键盘", first[0].note)
        self.assertIn("3 分钟", first[0].note)
        self.assertIn("手柄要先断开", first[1].note)
        for card in self.shell.start.option_buttons:
            self.assertTrue(card.note.isVisible())
            self.assertLessEqual(card.note.heightForWidth(card.note.width()), 2 * card.note.fontMetrics().lineSpacing() + 2, card.note.text())
            self.assertLessEqual(card.note.heightForWidth(card.note.width()), card.note.height() + 1)


class LegacyWindows(Shelled):
    tabs = [env.HOME, env.MAP, env.APPS]

    def stub_pages(self):
        from src.ui import ChildAppsTab
        self.enterContext(patch.object(ChildAppsTab, "scan_processes", return_value=(None, [])))
        super().stub_pages()

    def test_old_window_against_right_edge_stays_inside_when_minimum_grows(self):
        self.now()
        self.shell.go("tasks")
        settle()
        page = self.host.current()[0]
        screens = self.host.areas()
        area = max(screens, key=lambda screen: screen.right())
        for width, outside in ((620, 0), (800, 40)):
            spot = self.host.store.spot(self.host.stable_key(page))
            spot.rect = [area.right() + 1 - width + outside, area.top() + 40, width, 400]
            spot.screens = self.host._signature(screens)
            frame = self.out(page)
            settle()
            self.assertEqual(area.right() + outside, frame.geometry().right())
            self.assertEqual(frame.geometry(), frame.own)
            self.assertTrue(self.host.dock(page))
            settle()

    def test_smallest_window_keeps_the_registered_width_and_task_name(self):
        self.now()
        for key in ("tasks", "childapps", "map", "diagnosis", "log"):
            with self.subTest(page=key):
                self.shell.go(key)
                settle()
                page = self.host.current()[0]
                frame = self.out(page)
                frame.resize(self.host.least(page))
                settle()
                self.assertGreaterEqual(frame.width(), self.shell.bench.panels[key].min_w)
                self.assertEqual([], clipped(page))
                self.assertTrue(self.host.dock(page))
                settle()
                self.assertIs(page.window(), self.window)


class PageSwitch(Shelled):
    def test_first_map_is_mounted_after_restore_without_ever_showing_it(self):
        """首页不带地图时，先安放已有的旧地图，不翻页、不开定位、不动他的排法。"""
        shell, window = self.shell, self.window
        window.resize(1280, 720)
        self.now()
        page = shell.widgets["map"]
        self.assertNotIn("map", shell.bench.made)
        before = shell.bench.board()
        with patch.object(page, "_ensure_running") as live, patch.object(page, "showEvent") as show, patch.object(page, "hideEvent") as hide:
            shell.arrange()
            self.assertNotIn("map", shell.bench.made, "和恢复小窗不在同一拍")
            settle()
            self.assertIn("map", shell.bench.made)
            self.assertEqual("home", shell.bench.current)
            self.assertEqual(before, shell.bench.board())
            self.assertFalse(page.isVisible())
            live.assert_not_called()
            show.assert_not_called()
            hide.assert_not_called()
        mounted = page.parentWidget()
        shell.go("hunt")
        settle()
        self.assertIs(mounted, page.parentWidget())
        self.assertTrue(page.isVisible())
        shell.unbuild()
        self.assertGreaterEqual(window.stack.indexOf(page), 0)

    def test_idle_map_step_leaves_a_detached_map_in_its_window(self):
        shell = self.shell
        shell.go("map")
        page = shell.widgets["map"]
        frame = self.out(page)
        shell.go("home")
        shell._mount_map()
        self.assertIs(frame, page.window())
        self.assertTrue(self.host.dock(page))

    def test_one_pass_for_all_detached_pages_and_none_without_windows(self):
        self.now()
        shell = self.shell
        with patch.object(shell, "alone", wraps=shell.alone) as count:
            self.assertEqual(set(), self.host.pages_out())
            count.assert_not_called()
        shell.go("stats")
        page = self.host.current()[0]
        self.out(page)
        shell.go("home")
        with patch.object(self.host, "pages_out", wraps=self.host.pages_out) as scan:
            self.assertIn("stats", shell._visible_pages())
            self.assertEqual(1, scan.call_count)
        self.assertIn("stats", self.host.pages_out())
        self.assertTrue(self.host.dock(page))
        self.assertNotIn("stats", self.host.pages_out())


class Attention(Shelled):
    def check_help(self, row, button):
        self.assertTrue(button.isVisible() and button.isEnabled())
        self.assertFalse(any(b.isVisible() for b in row.buttons), "同一个去处理按钮只摆一次")
        self.assertEqual(row.alert.line, row.title.text() + row.line.text(), "说明完整，不重复上一行的标题")
        self.assertIn(row.alert.title, row.accessibleName())

    def test_one_action_in_the_main_window_and_the_smallest_float(self):
        shell = self.shell
        self.now()
        page = shell.content("home/today")
        frame = self.out(page)
        frame.resize(self.host.least(page))
        shell.go("map")
        self.now(**self.HELP)
        settle()
        self.check_help(shell.stack.rows[0], shell.strip.help)
        self.check_help(frame.alerts.rows[0], frame.stop_strip.help_button)
        self.assertFalse(frame.alerts.rows[0].low)
        env.press(shell.strip.help)
        settle()
        self.assertEqual("home", shell.bench.current)
        self.assertTrue(shell.start.steps.isVisible())
        self.now(fresh=self.finds(1))
        settle()
        found = frame.alerts.rows[0]
        self.assertTrue(found.low)
        self.assertTrue(all(button.isVisible() for button in found.buttons), "切换到别的提醒，按钮要回来")

    def test_help_keeps_the_stop_button_while_the_task_is_waiting(self):
        self.shell.go("map")
        self.task.enabled = True
        self.now(**self.HELP)
        settle()
        self.assertTrue(self.shell.strip.stop.isVisible())
        self.check_help(self.shell.stack.rows[0], self.shell.strip.help)
