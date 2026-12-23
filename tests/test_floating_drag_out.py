"""把一页拿出去：平时锁着拖不动；解锁后从左栏或页面上方那一条拖到窗口外面；不会拖的点按钮、点右键。原位置留一页说明。"""
import unittest

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QContextMenuEvent, QKeyEvent
from PySide6.QtWidgets import QApplication

from tests import _floating_env as env

load_tests = env.own_process(__name__)


class DragOut(env.Case):
    def way_out(self):
        """从主窗口里一路拖到右边外面，经过的几个全局坐标。"""
        area = self.window.frameGeometry()
        y = area.top() + 300
        return [QPoint(area.left() + 150, y), QPoint(area.center().x(), y), QPoint(area.right() - 5, y), QPoint(area.right() + 160, y)]

    def pull_item(self, page, path, **kwargs):
        item = self.item(page)
        env.pull(item, item.rect().center(), path, **kwargs)
        env.pump(0.02)

    def test_locked_by_default_and_dragging_does_nothing(self):
        self.assertFalse(self.host.unlocked)
        self.assertFalse(self.host.strip.isVisible())
        page = self.page("MapTab")
        self.pull_item(page, self.way_out())
        self.assertFalse(self.host.is_out(page))
        self.assertIs(page.window(), self.window)

    def test_unlocked_drag_from_navigation_makes_a_window_under_the_mouse(self):
        self.host.set_unlocked(True)
        page = self.page("MapTab")
        before, index = self.window.current_page(), self.window.stack.indexOf(page)
        path = self.way_out()
        self.pull_item(page, path)
        self.assertTrue(self.host.is_out(page))
        frame = self.host.frame_of(page)
        self.assertIs(page.window(), frame)
        self.assertTrue(frame.isVisible() and page.isVisible())
        # 鼠标正好落在小窗的标题上，接着拖就能挪
        self.assertTrue(frame.title_bar.rect().contains(frame.title_bar.mapFromGlobal(path[-1])))
        # 主窗口还停在原来那页，被拿走的位置换成说明
        self.assertIs(self.window.current_page(), before)
        slot = self.window.stack.widget(index)
        self.assertIsInstance(slot, self.f.Placeholder)
        self.assertEqual(("「大地图」在外面的小窗里", "放回这里", "找到那个小窗"),
                         (slot.head.text(), slot.back_button.text(), slot.find_button.text()))
        self.assertIn("↗", self.item(page).text())

    def test_dragging_the_strip_takes_the_current_page(self):
        page = self.page("HomeTab")
        self.go(page)
        self.host.set_unlocked(True)
        env.pump(0.02)
        strip = self.host.strip
        self.assertTrue(strip.isVisible())
        self.assertIn("首页", strip.text.text())
        env.pull(strip, QPoint(120, 20), self.way_out())
        env.pump(0.02)
        self.assertTrue(self.host.is_out(page))
        self.assertIsInstance(self.window.current_page(), self.f.Placeholder)
        self.assertIn("在外面", strip.text.text())

    def test_releasing_inside_the_window_changes_nothing(self):
        self.host.set_unlocked(True)
        page, before = self.page("MapTab"), self.window.current_page()
        self.pull_item(page, self.way_out()[:3])
        self.assertFalse(self.host.is_out(page))
        self.assertIs(self.window.current_page(), before)             # 也没有被当成点击
        self.assertFalse(self.host._drag.ghost.isVisible())

    def test_plain_click_still_navigates_while_unlocked(self):
        self.host.set_unlocked(True)
        page = self.page("MapTab")
        env.press(self.item(page))
        env.pump(0.02)
        self.assertIs(self.window.current_page(), page)
        self.assertFalse(self.host.is_out(page))

    def test_shaky_click_still_counts_as_a_click(self):
        """按下后手抖挪了二十像素，又在同一项上松开：照样切页，不能没反应。"""
        self.host.set_unlocked(True)
        page = self.page("MapTab")
        at = self.item(page).mapToGlobal(self.item(page).rect().center())
        self.pull_item(page, [at + QPoint(24, 0), at + QPoint(8, 2)])
        self.assertIs(self.window.current_page(), page)
        self.assertFalse(self.host.is_out(page))

    def test_escape_cancels_and_leaves_no_ghost(self):
        self.host.set_unlocked(True)
        page, path = self.page("MapTab"), self.way_out()
        self.pull_item(page, path, release=False)
        self.assertTrue(self.host._drag.ghost.isVisible())
        self.assertTrue(self.host._drag.ghost.ready)
        QApplication.sendEvent(self.window, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.assertFalse(self.host._drag.ghost.isVisible())
        env.pointer(self.item(page), QEvent.Type.MouseButtonRelease, glob=path[-1])
        env.pump(0.02)
        self.assertFalse(self.host.is_out(page))

    def test_ghost_never_takes_mouse_or_focus(self):
        self.host.set_unlocked(True)
        self.pull_item(self.page("MapTab"), self.way_out(), release=False)
        flags = self.host._drag.ghost.windowFlags()
        self.assertTrue(flags & Qt.WindowType.WindowTransparentForInput)
        self.assertTrue(flags & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertTrue(self.host._drag.ghost.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        self.host._drag.stop()

    def test_maximized_main_window_has_no_outside_so_distance_counts(self):
        self.window.showMaximized()
        env.pump(0.02)
        self.host.set_unlocked(True)
        page = self.page("MapTab")
        item = self.item(page)
        near = item.mapToGlobal(item.rect().center()) + QPoint(0, 40)
        self.pull_item(page, [near])
        self.assertFalse(self.host.is_out(page))
        self.pull_item(page, [near, QPoint(1400, 700)])
        self.assertTrue(self.host.is_out(page))

    def test_button_works_without_dragging(self):
        """不会拖的人点「拿出去」，再点「放回去」。"""
        page = self.page("HomeTab")
        self.go(page)
        self.assertEqual("调整界面", self.host.lock_button.text())
        env.press(self.host.lock_button)
        env.pump(0.02)
        self.assertTrue(self.host.unlocked)
        self.assertEqual("调好了", self.host.lock_button.text())
        self.assertEqual("拿出去", self.host.strip.out_button.text())
        env.press(self.host.strip.out_button)
        env.pump(0.02)
        self.assertTrue(self.host.is_out(page))
        self.assertEqual("放回去", self.host.strip.out_button.text())
        env.press(self.host.strip.out_button)
        env.pump(0.02)
        self.assertFalse(self.host.is_out(page))
        self.assertIs(self.window.current_page(), page)

    def test_page_never_opened_before_is_built_first(self):
        page = self.window.setting_tab
        self.assertFalse(page.is_built())
        frame = self.out(page)
        self.assertTrue(page.is_built())
        self.assertGreater(len(frame.findChildren(self.f.Label)), 3)

    def test_mid_transition_page_leaves_without_half_faded_effect(self):
        page = self.page("MapTab")
        self.window.switch_to(page)                                   # 切页动画刚开始
        self.assertIsNotNone(page.graphicsEffect())
        self.assertTrue(self.window.stack.is_animating())
        self.host.detach(page)
        self.assertIsNone(page.graphicsEffect())
        self.assertFalse(self.window.stack.is_animating())

    def test_window_that_is_already_out_is_not_duplicated(self):
        page = self.page("MapTab")
        first = self.out(page)
        self.assertIs(self.host.detach(page), first)
        self.assertEqual(len(self.host.outside()), 1)
        self.assertTrue(first.outline.flashing())                     # 亮出来给他看，不是没反应


class Menu(env.Case):
    """左栏的页名点右键。锁着也能用，锁只管拖。"""

    def menu(self, page):
        item = self.item(page)
        at = item.rect().center()
        QApplication.sendEvent(item, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at, item.mapToGlobal(at)))
        menu = self.host.menu
        self.addCleanup(menu.close)
        return menu.actions()

    def test_takes_a_page_out_and_puts_it_back_while_locked(self):
        page = self.page("MapTab")
        action, = self.menu(page)
        self.assertEqual("整页拿出去", action.text())
        action.trigger()
        env.pump(0.02)
        self.assertTrue(self.host.is_out(page))
        self.assertFalse(self.host.unlocked)
        action, = self.menu(page)
        self.assertEqual("放回去", action.text())
        action.trigger()
        env.pump(0.02)
        self.assertFalse(self.host.is_out(page))

    def test_says_why_a_page_has_to_stay(self):
        page = self.page("MapTab")
        self.host.blocked = lambda _page: "连着的时候先不能拿出去"
        action, = self.menu(page)
        self.assertEqual("连着的时候先不能拿出去", action.text())
        self.assertFalse(action.isEnabled())


class FirstPlace(env.Case):
    """第一次点「拿出去」放哪、多大。"""

    def test_beside_the_main_window_and_not_on_top_of_it(self):
        first, second = self.out(self.page("MapTab")), self.out(self.page("AgentPanel"))
        main = self.window.frameGeometry()
        for frame in (first, second):
            self.assertFalse(frame.geometry().intersects(main))
            self.assertTrue(any(area.contains(frame.geometry()) for area in self.host.areas()))
        self.assertEqual(QPoint(32, 32), second.pos() - first.pos())  # 错开一点，看得出是两个

    def test_page_keeps_the_size_it_had(self):
        size = self.window.stack.size()
        frame = self.out(self.page("MapTab"))
        self.assertEqual(size.width(), frame.width())
        self.assertEqual(size.height() + self.f.TITLE_BAR_HEIGHT, frame.height())

    def test_maximized_main_window_leaves_room_to_see_both(self):
        self.window.showMaximized()
        env.pump(0.02)
        frame = self.out(self.page("MapTab"))
        area = self.window.screen().availableGeometry()
        self.assertLessEqual(frame.width(), area.width() * 0.8)
        self.assertLessEqual(frame.height(), area.height() * 0.8)
        self.assertTrue(area.contains(frame.geometry()))

    def test_stays_in_front_from_the_first_time(self):
        """只有一块屏幕的人，不在最前面的话一点游戏就看不见它了。"""
        page = self.page("MapTab")
        frame = self.out(page)
        self.assertTrue(frame.pinned)
        frame.set_pinned(False)
        self.host.dock(page)
        self.assertFalse(self.out(page).pinned)                       # 取消过就记住

    def test_dragging_still_puts_it_under_the_mouse(self):
        frame = self.out(self.page("MapTab"), at=QPoint(1700, 300))
        self.assertTrue(QRect(frame.pos(), frame.title_bar.size()).contains(QPoint(1700, 300)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
