"""把小窗放回去：拖标题回到主窗口上方有提示，松手放回原位；点叉等于放回去；小窗全部放回去。"""
from types import SimpleNamespace
import unittest

from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication

from tests import _floating_env as env
from tests._floating_env import BEGIN, END, SIZING, system_move, tell

load_tests = env.own_process(__name__)


class DockBack(env.Case):
    def setUp(self):
        super().setUp()
        self.map = self.page("MapTab")
        self.order = [self.window.stack.widget(i) for i in range(self.window.stack.count())]
        self.nav = self.window.navigation.keys()

    def inside(self):
        return self.window.frameGeometry().center()

    def assert_restored(self, page):
        self.assertFalse(self.host.is_out(page))
        self.assertIs(page.window(), self.window)
        self.assertEqual([self.window.stack.widget(i) for i in range(self.window.stack.count())], self.order)
        self.assertEqual(self.window.navigation.keys(), self.nav)
        self.assertNotIn("↗", self.item(page).text())

    def test_hint_while_hovering_then_drop_puts_it_back(self):
        self.host.set_unlocked(True)
        frame = self.out(self.map, at=QPoint(1700, 300))
        system_move(frame, [QPoint(1650, 320), self.inside()], release=False)
        self.assertTrue(self.host.hint.isVisible())
        self.assertEqual("松手，「大地图」就放回来", self.host.hint.text)
        self.assertTrue(frame.outline.isVisible())                    # 拖着的小窗自己身上也有提示，主窗口的字可能被它挡住
        self.assertEqual("松手，「大地图」就放回来", frame.outline.text)
        tell(frame, END)
        env.pump(0.02)
        self.assertFalse(self.host.hint.isVisible())
        self.assert_restored(self.map)
        self.assertIs(self.window.current_page(), self.map)           # 放回后直接看到它
        self.assertFalse(frame.isVisible())

    def test_dropping_elsewhere_only_moves_the_window(self):
        self.host.set_unlocked(True)
        frame = self.out(self.map, at=QPoint(1700, 300))
        system_move(frame, [self.inside(), QPoint(1900, 500)])
        self.assertTrue(self.host.is_out(self.map))
        self.assertFalse(self.host.hint.isVisible() or frame.outline.isVisible())

    def test_locked_interface_never_docks_by_accident(self):
        frame = self.out(self.map, at=QPoint(1700, 300))
        system_move(frame, [self.inside()])
        self.assertTrue(self.host.is_out(self.map))

    def test_escape_on_the_way_puts_it_where_it_was(self):
        """拖到主窗口上又按了 Esc：系统把小窗放回原处，也会说「拖完了」。鼠标还停在主窗口上，不能当成松手。"""
        self.host.set_unlocked(True)
        frame = self.out(self.map, at=QPoint(1700, 300))
        before = frame.geometry()
        system_move(frame, [QPoint(1650, 320), self.inside()], release=False)
        frame.setGeometry(before)
        tell(frame, END)
        env.pump(0.02)
        self.assertTrue(self.host.is_out(self.map))
        self.assertFalse(self.host.hint.isVisible() or frame.outline.isVisible())
        self.assertEqual(before, frame.geometry())

    def test_resizing_is_not_mistaken_for_moving(self):
        self.host.set_unlocked(True)
        frame = self.out(self.map, at=QPoint(1700, 300))
        QCursor.setPos(self.inside())
        for code in (BEGIN, SIZING, END):
            tell(frame, code)
        env.pump(0.02)
        self.assertTrue(self.host.is_out(self.map))

    def test_main_window_filling_the_screen_only_accepts_the_sidebar(self):
        """主窗口最大化时如果整块都算放回去的地方，小窗在这块屏幕上就没地方放了。"""
        self.window.showMaximized()
        env.pump(0.02)
        self.host.set_unlocked(True)
        frame = self.out(self.map, at=QPoint(1700, 300))
        system_move(frame, [QPoint(1500, 700)])
        self.assertTrue(self.host.is_out(self.map))
        system_move(frame, [QPoint(100, 600)])
        self.assertFalse(self.host.is_out(self.map))

    def test_moving_to_a_smaller_screen_keeps_the_buttons_in_sight(self):
        frame = self.out(self.map)
        frame.setGeometry(QRect(100, 60, 2300, 1300))                 # 比副屏大
        system_move(frame, [QPoint(2800, 300)])
        self.assertTrue(QRect(2560, 100, 1920, 1080).contains(frame.geometry()), frame.geometry())
        frame.setGeometry(QRect(300, 200, 700, 500))
        system_move(frame, [QPoint(300, 1200)])                       # 还在同一块屏幕上：他自己要半露在外面，不管他
        self.assertEqual(QPoint(180, 1180), frame.pos())

    def test_main_window_covered_by_the_game_does_not_dock(self):
        self.host.set_unlocked(True)
        frame = self.out(self.map, at=QPoint(1700, 300))
        self.host.on_top = lambda _frame, _pos: False
        system_move(frame, [self.inside()])
        self.assertTrue(self.host.is_out(self.map))

    def test_first_window_under_the_mouse(self):
        from src.ui import native
        rows = [(5, 0, 0, 100, 100), (7, 50, 50, 400, 400), (9, 0, 0, 2000, 2000)]
        self.assertEqual(native.first_at(rows, 60, 60), 5)
        self.assertEqual(native.first_at(rows, 60, 60, skip={5}), 7)
        self.assertEqual(native.first_at(rows, 100, 100), 7)
        self.assertEqual(native.first_at(rows, 3000, 10), 0)

    def test_close_button_means_put_back(self):
        frame = self.out(self.map)
        env.press(frame.title_bar.close_button)
        env.pump(0.02)
        self.assert_restored(self.map)
        self.assertFalse(frame.isVisible())
        self.assertIsNot(self.window.current_page(), self.map)        # 关小窗不把主窗口切走

    def test_title_bar_buttons_can_be_pressed_and_the_title_moves_the_window(self):
        frame = self.out(self.map)
        for button in (frame.pin_button, frame.fade_button, frame.back_button, frame.title_bar.close_button):
            self.assertFalse(env.moves_window(button), button.toolTip())
        self.assertTrue(env.moves_window(frame.title_bar.title_label))
        self.assertTrue(env.moves_window(frame.title_bar))                    # 正中间的空白处

    def test_put_back_button_and_placeholder_button(self):
        frame = self.out(self.map)
        self.assertEqual("放回去", frame.back_button.text())
        env.press(frame.back_button)
        env.pump(0.02)
        self.assert_restored(self.map)
        self.out(self.map)
        env.press(self.item(self.map))                                # 主窗口点开那一页的说明
        env.pump(0.3)
        slot = self.window.current_page()
        self.assertIsInstance(slot, self.f.Placeholder)
        env.press(slot.back_button)
        env.pump(0.02)
        self.assert_restored(self.map)
        self.assertIs(self.window.current_page(), self.map)

    def test_all_of_them_at_once(self):
        self.host.set_unlocked(True)
        pages = [self.page(name) for name in ("HomeTab", "MapTab", "AgentPanel")]
        for page in pages:
            self.out(page)
        self.assertEqual("小窗全部放回去（3）", self.host.strip.all_button.text())
        env.press(self.host.strip.all_button)
        env.pump(0.02)
        self.assertEqual(self.host.outside(), [])
        for page in pages:
            self.assert_restored(page)

    def test_many_round_trips_keep_order_and_do_not_pile_up_windows(self):
        tops = len(QApplication.topLevelWidgets())
        for _ in range(12):
            for name in ("HomeTab", "MapTab", "AgentPanel"):
                self.host.detach(self.page(name))
            self.host.dock_all()
        env.pump(0.05)
        self.assert_restored(self.map)
        self.assertEqual(len(QApplication.topLevelWidgets()), tops + 3)     # 每页一直用同一个小窗

    def test_minimized_then_taken_back_opens_normally_next_time(self):
        frame = self.out(self.map)
        frame.setGeometry(QRect(1500, 420, 640, 500))
        frame.showMinimized()
        env.pump(0.02)
        self.host.dock_all()
        again = self.out(self.map)
        self.assertFalse(again.isMinimized())
        self.assertEqual(again.geometry(), QRect(1500, 420, 640, 500))

    def test_buttons_are_never_squeezed_out(self):
        """每一页缩到最小，「放回去」和叉都还完整露着，页面内容也不被切。顶上多出「停止」那一条时也一样。"""
        self.task.enabled = True
        for page in list(self.window._pages.values()):
            frame = self.out(page)
            self.host.tick()                                          # 日志页打开以后才写上文件路径，会变宽
            frame.resize(100, 100)
            env.pump(0.02)
            with self.subTest(page=self.host.stable_key(page)):
                bar = frame.title_bar
                self.assertTrue(frame.fade_button.isVisible() or "调透明度…" in [action.text() for action in frame.places().actions()])
                for button in (frame.pin_button, frame.place_button, frame.back_button, bar.close_button):
                    self.assertTrue(button.isVisible())
                    spot = QRect(button.mapTo(bar, QPoint(0, 0)), button.size())
                    self.assertTrue(bar.rect().contains(spot), spot)
                    self.assertGreaterEqual(button.width(), button.minimumSizeHint().width())
                stop = frame.stop_strip.stop_button
                self.assertTrue(frame.stop_strip.isVisible())
                self.assertTrue(frame.stop_strip.rect().contains(QRect(stop.mapTo(frame.stop_strip, QPoint(0, 0)), stop.size())))
                self.assertGreaterEqual(page.width(), page.minimumSizeHint().width())
                self.assertGreaterEqual(page.height(), page.minimumSizeHint().height())
            self.host.dock(page)

    def test_windows_without_the_parts_are_skipped(self):
        self.assertIsNone(self.f.install(SimpleNamespace(_pages={})))
        self.f.start(SimpleNamespace(_pages={}))                      # 离线试用窗口：不报错，什么都不做

    def test_size_and_place_are_kept_for_the_next_time(self):
        frame = self.out(self.map)
        frame.setGeometry(QRect(1500, 420, 640, 500))
        frame.close()
        again = self.out(self.map)
        self.assertEqual(again.geometry(), QRect(1500, 420, 640, 500))


if __name__ == "__main__":
    unittest.main(verbosity=2)
