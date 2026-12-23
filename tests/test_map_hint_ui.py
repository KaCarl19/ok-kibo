"""大地图线索层只用临时标记和离屏窗口，不接触玩家数据。"""
import os
import unittest
from contextlib import chdir, ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from tests.qt_pixels import canvas_color


class MapHintTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        from PySide6.QtWidgets import QApplication
        from src.ui import MapTab as ui
        from src.kibo.kibo_marks import KiboMarks
        self.ui = ui
        tmp = stack.enter_context(TemporaryDirectory())
        stack.enter_context(chdir(tmp))
        self.now = 1800000000
        self.marks = KiboMarks(Path(tmp)/"test-marks.json", lambda: self.now)
        mock = stack.enter_context(patch.object(ui.MapService, "instance")).return_value
        stack.enter_context(patch.object(ui.MapService, "ui_start", None))
        stack.enter_context(patch.object(ui, "MAP_FILE", Path(tmp)/"none.json"))
        for cls in ("LiveWeb", "RecordBook"):
            stack.enter_context(patch.object(ui, cls))
        stack.enter_context(patch.object(ui.SweepStore, "shared")).return_value.tracker.enabled = True
        stack.enter_context(patch.object(ui.MapTab, "_ensure_running"))
        self.app = QApplication.instance() or QApplication([])
        mock.kibo_marks = self.marks
        mock.maps = {}
        mock.status, mock.loading = "已定位", ""
        self.tab = ui.MapTab()
        self.tab.timer.stop()
        from PySide6.QtCore import QEvent
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.tab.deleteLater)
        self.addCleanup(self.tab.dispose)
        self.addCleanup(self.tab.close)
        mock.set_region.reset_mock()

    def often(self, region, x, y):
        """在小地图边上看了很多眼、几个方向又交在一处的：没看清，但像真的。"""
        for _ in range(12):
            self.now += 1
            mark = self.marks.observe(region, x, y, True, source="小地图多方位交会", radius=8)
        return mark

    def test_the_likely_one_is_drawn_and_a_single_flash_is_not_mentioned(self):
        """用户 2026-12-22：看不懂「待核线索」是干嘛的。只闪过一下的不再提，像真的那只写成「可能还有」。"""
        tab = self.tab
        self.marks.observe("xysg", 900, 900, True)
        tab._refresh_marks()
        self.assertTrue(tab.hint_row.isHidden())
        self.often("xysg", 400, 400)
        tab._refresh_marks()
        self.assertFalse(tab.hint_row.isHidden())
        self.assertEqual("可能还有 1 只", tab.hint_toggle.text())
        self.assertIn("自己飞过去看", tab.hint_toggle.toolTip())
        self.assertTrue(tab.canvas.show_hints)
        self.assertEqual("今日特殊奇波 0 只", tab.summary.text())

    def test_the_simple_look_does_not_mention_them(self):
        """简易界面不提没看清的：软件收尾时自己会飞过去看。换到进阶马上就有。"""
        tab = self.tab
        self.often("xysg", 400, 400)
        tab._kibo_mode = SimpleNamespace(advanced=False)
        tab._refresh_marks()
        self.assertTrue(tab.hint_row.isHidden())
        self.assertFalse(tab.canvas.show_hints)
        tab.canvas.follow = True
        tab.focus_today("xysg")                                            # 「在地图上看」也不带他去看没看清的
        self.assertTrue(tab.canvas.follow)
        tab.service.marks_version, tab._map_disposed = 1, False
        tab._tick()
        tab._kibo_mode.advanced = True
        tab._tick()
        self.assertFalse(tab.hint_row.isHidden())
        self.assertTrue(tab.canvas.show_hints)

    def test_hiding_the_question_marks_is_kept_when_new_ones_arrive(self):
        tab = self.tab
        self.often("xysg", 400, 400)
        tab._refresh_marks()
        tab.hint_toggle.toggle()
        self.often("xysg", 900, 900)
        tab._refresh_marks()
        self.assertFalse(tab.canvas.show_hints)
        self.assertEqual("可能还有 2 只", tab.hint_toggle.text())

    def test_going_through_them_newest_first_changes_nothing_else(self):
        tab = self.tab
        for region, x in (("fls", 100), ("fls", 700), ("xysg", 1500)):
            self.often(region, x, 100)
        self.now += 1
        self.marks.observe("xysg", 300, 300, False, frame_key=(1, 7))
        before = self.marks.path.read_bytes()
        tab._refresh_marks()
        self.assertEqual("今日特殊奇波 1 只", tab.summary.text())
        self.assertEqual("可能还有 3 只", tab.hint_toggle.text())
        self.assertTrue(tab.canvas.follow)
        for region, x in (("xysg", 1500), ("fls", 700), ("fls", 100), ("xysg", 1500)):
            tab.hint_next.clicked.emit()
            self.assertEqual(region, tab.canvas.region)
            self.assertAlmostEqual(x, tab.canvas.center[0], delta=12)
        self.assertFalse(tab.canvas.follow)
        tab.service.set_region.assert_not_called()
        tab.book.add.assert_not_called()
        self.assertEqual(before, self.marks.path.read_bytes())

    def test_daily_focus_respects_requested_region_without_changing_locator(self):
        tab = self.tab
        tab._fill_regions()
        self.marks.observe("xysg", 100, 100, False)
        tab.canvas.region, tab.canvas.center = "xysg", (4010., 4070.)
        tab.focus_today("fls")
        self.assertEqual(tab.canvas.center, (4010., 4070.))
        hint = self.often("fls", 200, 200)
        self.often("xysg", 500, 500)
        tab.focus_today("fls")
        self.assertEqual(tab._hint_id, hint["id"])
        self.assertEqual((tab.canvas.region, tab.region_box.currentData()), ("fls", "fls"))
        tab.service.set_region.assert_not_called()
        tab.service.set_locator_region.assert_not_called()

    def test_seen_up_close_it_becomes_a_star(self):
        mark = self.often("fls", 100, 100)
        self.tab._refresh_marks()
        self.tab.hint_next.clicked.emit()
        self.now += 2
        actual = self.marks.observe("fls", 102, 100, False, frame_key=(1, 42))
        self.assertEqual(mark["id"], actual["id"])
        self.tab._refresh_marks()
        self.assertTrue(self.tab.hint_row.isHidden())
        self.assertIsNone(self.tab._hint_id)
        self.assertEqual("今日特殊奇波 1 只", self.tab.summary.text())
        self.assertEqual(1, len(self.marks.marks(include_suspect=True)))

    def test_missing_coordinate_and_day_change(self):
        tab = self.tab
        from src.kibo.map_service import MapService
        svc = MapService(self.marks)
        svc._apply("special_kibo", 0)
        tab._refresh_marks()
        self.assertTrue(tab.hint_row.isHidden())
        self.assertFalse(self.marks.path.exists())
        self.often("xysg", 100, 100)
        tab._refresh_marks()
        tab.hint_next.clicked.emit()
        self.now += 86400
        tab._refresh_marks()
        self.assertTrue(tab.hint_row.isHidden())
        self.assertIsNone(tab._hint_id)

    def test_question_mark_is_drawn_and_the_painter_is_left_as_it_was(self):
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtCore import QPointF
        canvas = self.tab.canvas
        canvas.region = "fls"
        self.often("fls", 100, 100)
        image = QImage(400, 200, QImage.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        try:
            original = painter.pen()
            with patch.object(canvas, "_screen", side_effect=lambda x, y: QPointF(100, 100)):
                canvas._draw_hints(painter, self.marks.likely("fls"))
            self.assertEqual(original, painter.pen())
        finally:
            painter.end()
        self.assertGreater(image.pixelColor(100,100).alpha(), 0)

    def test_small_width_does_not_overlap_controls(self):
        tab = self.tab
        self.often("xysg", 100, 100)
        tab._refresh_marks()
        tab.show()
        for w in (984,500,984):
            tab.resize(w,800)
            self.app.processEvents()
            buttons = [tab.hint_toggle, tab.hint_next]
            self.assertTrue(all(tab.hint_row.rect().contains(b.geometry()) for b in buttons))
            self.assertFalse(buttons[0].geometry().intersects(buttons[1].geometry()))
            self.assertLessEqual(tab.hint_row.width(),w)

    def test_edge_alert_through_service_tick_and_map_paint(self):
        from PySide6.QtGui import QPixmap, QColor
        from src.kibo.map_service import MapService
        svc = MapService(self.marks)
        tab = self.tab
        tab.service = tab.canvas.service = svc
        tab.web.server.http = None
        self.often("fls", 100, 100)
        svc._apply("special_kibo_seen", ("fls", 100, 100, True, .95, "小地图多方位交会", 8))
        svc._apply("special_kibo", 0)
        tab._on_event("special_kibo", 0)
        self.assertIn("只看到个方向", svc.mark_notice("fls"))
        with patch.object(svc, "poll"):
            tab._tick()
        self.assertFalse(tab.hint_row.isHidden())
        self.assertEqual(tab.hint_toggle.text(), "可能还有 1 只")
        self.assertEqual(tab.summary.text(), "今日特殊奇波 0 只")
        tab.book.add.assert_not_called()
        tab.hint_next.clicked.emit()
        canvas = tab.canvas
        canvas.setFixedSize(480, 360)
        backdrop = QPixmap(canvas.size())
        backdrop.fill(QColor("black"))
        with patch.object(canvas, "_base", return_value=(backdrop, 0, 0)):
            self.assertEqual(canvas_color(canvas.grab().toImage(), 245, 180).name(), "#392c21")
            tab.hint_toggle.toggle()
            self.assertEqual(canvas_color(canvas.grab().toImage(), 245, 180).name(), "#000000")
        self.now += 2
        svc._apply("special_kibo_seen", ("fls", 102, 100, False, .99))
        with patch.object(svc, "poll"):
            tab._tick()
        self.assertTrue(tab.hint_row.isHidden())
        self.assertEqual(tab.summary.text(), "今日特殊奇波 1 只")
