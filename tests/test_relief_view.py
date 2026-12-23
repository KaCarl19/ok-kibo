"""离屏校验立体地图和寻踪页，只使用合成数组、虚构群落和空白任务。"""
from concurrent.futures import CancelledError
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

import numpy as np

from src.kibo.mesh_sketch import Drafts
from src.kibo.patrol import Route


class FakeSurface:
    def __init__(self, code):
        self.code = code
        self.requests = []

    def render(self, texture, center, zoom, yaw, pitch, size, *, quality, stopped):
        if stopped():
            raise CancelledError()
        self.requests.append((center, zoom, yaw, pitch, size, quality))
        width, height = size
        image = np.zeros((height, width, 3), np.uint8)
        image[:, :, 1] = self.code

        def project(east, south):
            if east < 0 or east == 84:
                return None
            return width/2 + (east-center[0]) * zoom, height/2 + (south-center[1]) * zoom

        return NS(image=image, project=project, pick=lambda east, south: (east, south),
                  levels=lambda east, south: (6., 11.) if east > 90 else ())


class Offscreen(TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def cleanup_widget(self, widget):
        from PySide6.QtCore import QEvent
        widget.dispose()
        widget.close()
        widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def wait_for(self, check):
        deadline = time.monotonic() + 4.
        while not check() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(check())


class ReliefViewTests(Offscreen):
    def setUp(self):
        from src.ui import MapTab, ReliefView
        self.ui = ReliefView
        self.data = Drafts()
        self.enterContext(patch.object(MapTab, "drafts", self.data))
        self.enterContext(patch.object(ReliefView, "drafts", self.data))
        self.enterContext(patch.object(MapTab, "MAP_FILE", Path("not-present")))
        self.loader = self.enterContext(patch.object(ReliefView, "_load", side_effect=self.load))
        self.service = MagicMock()
        self.service.maps = {key: NS(display={2: object()}) for key in ("xysg", "fls", "xll")}
        self.service.no_go.return_value = []
        self.service.kibo_marks.marks.return_value = []
        self.service.route_snapshot.return_value = dict(route=[], target_index=None, events=[], mountains=[])
        self.service.state.return_value = NS(fix=False)
        self.service.special_kibo_at = 0.
        self.canvas = MapTab.MapCanvas(self.service, lambda: False)
        self.addCleanup(self.cleanup_widget, self.canvas)
        self.canvas.resize(550, 327)
        self.canvas.region = "xysg"

    @staticmethod
    def load(region, stopped):
        return FakeSurface(40 if region == "xysg" else 202)

    def show(self):
        self.canvas.set_relief(True)
        self.canvas.show()
        self.app.processEvents()
        self.view = self.canvas.relief

    def ready(self):
        self.wait_for(lambda: self.view._snapshot is not None and
                      self.view._snapshot[1] == self.view._camera() and self.view._snapshot[2] == 1.)

    def test_reload_on_change_and_hidden_deletion_are_impossible(self):
        from PySide6.QtCore import Qt, QPointF
        self.data.commit("xysg", [(4010., 4090.), (4100., 4030.)])
        original = self.data.snapshot("xysg")
        self.canvas.edit_sketch(True)
        self.show()
        self.ready()
        self.assertFalse(self.canvas.drawing)
        self.assertEqual(self.canvas.grab().toImage().pixelColor(65, 86).green(), 40)
        for button, delta in ((Qt.LeftButton, QPointF(40, 30)), (Qt.RightButton, QPointF(90, 500))):
            start = QPointF(200, 110)
            event = NS(button=lambda: button, buttons=lambda: button, position=lambda: start, accept=Mock())
            self.view.mousePressEvent(event)
            event.position = lambda: start + delta
            self.view.mouseMoveEvent(event)
            self.view.mouseReleaseEvent(event)
        self.assertFalse(self.canvas.follow)
        self.assertNotEqual(self.canvas.center, (4096., 4096.))
        self.assertEqual(self.view.pitch, 80.)
        self.assertAlmostEqual(self.view.yaw, 32.4)
        self.view.wheelEvent(NS(accept=Mock(), angleDelta=lambda: QPointF(0, 120)))
        self.assertAlmostEqual(self.canvas.zoom, .625)
        self.assertEqual(self.data.snapshot("xysg"), original)
        self.service.kibo_marks.delete.assert_not_called()
        self.canvas.region = "fls"
        self.canvas.update()
        self.assertIsNone(self.view._snapshot)
        self.ready()
        self.assertEqual(self.canvas.grab().toImage().pixelColor(65, 86).green(), 202)
        self.assertEqual(self.loader.call_count, 2)
        self.canvas.resize(480, 350)
        self.ready()
        self.assertEqual(self.view._snapshot[1].size, (480, 350))
        self.view.mouseDoubleClickEvent(NS(accept=Mock(), button=lambda: Qt.LeftButton))
        self.assertTrue(self.canvas.follow)
        self.assertEqual((self.view.yaw, self.view.pitch), (0., self.ui.PITCH))

    def test_hover_distinguishes_layers_and_interpolation(self):
        from PySide6.QtCore import QPointF
        self.show()
        self.ready()
        self.view.mouseMoveEvent(NS(accept=Mock(), position=lambda: QPointF(20, 80)))
        self.assertIn("未知", self.view._hover_text)
        self.view.mouseMoveEvent(NS(accept=Mock(), position=lambda: QPointF(121, 90)))
        self.assertIn("2 层", self.view._hover_text)
        self.assertIn("11.0", self.view._hover_text)

    def test_unsupported_and_missing_mesh_offer_flat_view(self):
        self.canvas.region = "xll"
        returned = Mock()
        self.canvas.return_to_flat.connect(returned)
        self.show()
        self.assertTrue(self.view.back_button.isVisible())
        self.loader.assert_not_called()
        self.view.back_button.clicked.emit()
        returned.assert_called_once()
        self.loader.side_effect = FileNotFoundError
        self.canvas.region = "fls"
        self.canvas.update()
        self.wait_for(lambda: self.view._failed)
        self.assertIsNone(self.view._snapshot)
        self.assertIn("网格", self.view._message)
        self.view.sync()
        self.loader.assert_called_once()

    def test_switch_during_construction_cancels_previous_region(self):
        started, ended = threading.Event(), threading.Event()
        def wait_for_change(region, stopped):
            if region == "xysg":
                deadline = time.monotonic()+2.
                started.set()
                while not stopped() and time.monotonic() < deadline:
                    time.sleep(.002)
                if stopped():
                    ended.set()
                    raise CancelledError()
            return self.load(region, stopped)
        self.loader.side_effect = wait_for_change
        self.show()
        self.wait_for(started.is_set)
        self.canvas.region = "fls"
        self.canvas.center = (790., 830.)
        self.canvas.update()
        self.wait_for(ended.is_set)
        self.ready()
        self.assertEqual(self.view._snapshot[1].center, (790., 830.))
        self.assertEqual(self.view._snapshot[0].image[0, 0, 1], 202)
        self.canvas.set_relief(False)
        self.assertFalse(self.view._timer.isActive())
        self.assertIsNone(self.view._snapshot)

    def test_repeated_pan_during_build_uses_latest_camera(self):
        started, release = threading.Event(), threading.Event()
        surface = FakeSurface(44)
        def wait_for_release(region, stopped):
            started.set()
            release.wait(2.)
            return surface
        self.loader.side_effect = wait_for_release
        self.show()
        self.wait_for(started.is_set)
        self.canvas.follow = False
        for index in range(10):
            self.canvas.center = (2100.+index, 3040.)
            self.canvas.update()
        release.set()
        self.ready()
        self.assertEqual(self.loader.call_count, 1)
        self.assertTrue(all(row[0] == (2109., 3040.) for row in surface.requests))
        self.assertEqual(surface.requests[-1][-1], 1.)

    def test_follow_presents_nearby_intermediate_frames_but_rejects_jumps(self):
        from concurrent.futures import Future
        from dataclasses import replace
        self.show()
        self.ready()
        self.view._timer.stop()
        self.canvas.follow = True
        frame, current, _ = self.view._snapshot
        for pixels, accepted in ((6., True), (32., True), (33., False), (60., False)):
            self.view._snapshot = (frame, current, 1.)
            old = replace(current, center=(current.center[0]-pixels/current.zoom, current.center[1]))
            future = Future()
            future.set_result(frame)
            self.view._pending = (future, old, .5, threading.Event())
            with patch.object(self.view, "_camera", return_value=current):
                self.view.sync()
                self.assertEqual(self.view._snapshot[1] == old, accepted)
                if self.view._pending:
                    self.view._pending[0].result(timeout=2.)
                    self.view._pending = None

    def test_overlay_and_selection_do_not_write_to_the_map(self):
        self.canvas.selected_point = NS(region="xysg", x=4105., y=4080., name="示例群落")
        self.canvas.preview_route = Route("pilot", "示例", "xysg", ((4080., 4080.), (4250., 4260.)))
        self.service.state.return_value = NS(fix=True, region="xysg", x=3990., y=4100., heading=90)
        self.service.kibo_marks.marks.return_value = [dict(x=4080., y=4010., precise_hits=2)]
        self.service.route_snapshot.return_value.update(route=[(4024., 4100.), (4030., 4100.)], target_index=0)
        self.show()
        self.ready()
        self.assertFalse(self.canvas.grab().isNull())
        self.assertTrue(self.view._hits)
        self.assertEqual(self.data.version, 0)
        self.service.set_region.assert_not_called()
        self.service.kibo_marks.delete.assert_not_called()

    def test_rotated_pan_and_edges(self):
        from PySide6.QtCore import QPointF
        self.assertEqual(self.ui._pan((100., 100.), QPointF(4, 0), .5, 90., 30.), (100., 92.))
        result = self.ui._pan((100., 100.), QPointF(0, 4), .5, 90., 30.)
        self.assertAlmostEqual(result[0], 116.)
        self.assertAlmostEqual(result[1], 100.)
        left, lower = self.ui._clamp((-500., 10000.))
        self.assertEqual(left, 0.)
        self.assertLess(lower, 8192.)

    def test_occlusion_breaks_the_path(self):
        frame = NS(project=lambda east, south: None if 40 <= east <= 60 else (east, south))
        path = self.ui._projected_path(frame, ((0., 4.), (90., 4.)), 1.)
        self.assertEqual(sum(path.elementAt(index).isMoveTo() for index in range(path.elementCount())), 2)


class EmbeddedPatrolTests(Offscreen):
    def setUp(self):
        from src.ui import PatrolTab as module
        from src.kibo.habitat_patrol import Assignment
        from src.kibo import habitat_patrol, susu
        from src.kibo.lineage import SPECIES, attackable
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tab = module.PatrolTab(root)
        self.addCleanup(self.cleanup_widget, self.tab)
        species = next(key for key in SPECIES if attackable(key))
        point = NS(sid="test-only", category="kiboHabitat", region="xysg", name=SPECIES[species][0],
                   sub=species, x=4096., y=4096.)
        self.plan = NS(folder=root, assignments=[Assignment(point)], lines={}, inputs={}, catalog=NS(points=[point]))
        self.enterContext(patch.object(habitat_patrol, "Survey", return_value=self.plan))
        self.enterContext(patch.object(susu, "load", return_value=object()))
        self.enterContext(patch.object(module, "tile", return_value=module.QPixmap()))
        self.jump = self.enterContext(patch.object(self.tab, "show_map"))
        self.tab.resize(480, 650)
        self.tab.show()
        self.tab.open_survey()
        self.dialog = self.tab.habitats
        for _ in range(9):
            self.app.processEvents()

    def test_same_window_compact_filter_and_preview_callback(self):
        dialog = self.dialog
        self.assertFalse(dialog.isWindow())
        self.assertTrue(dialog.isVisible())
        self.assertLessEqual(self.tab.view.width(), self.tab.viewport().width())
        self.assertFalse(dialog.site.isVisible() or dialog.species.isVisible())
        self.tab.open_mode(True)
        self.app.processEvents()
        self.assertTrue(dialog.site.isVisible() and dialog.species.isVisible())
        self.assertGreaterEqual(dialog.site.y(), dialog.species.geometry().bottom())
        self.assertIn("不会使用彩色星结卡", dialog.card_notice.text())
        self.tab.open_mode(False)
        self.assertEqual(dialog.groups.count(), 1)
        dialog.locate.clicked.emit()
        self.jump.assert_called_once_with(None, self.plan.assignments[0].point)
        dialog.search.setText("虚构不存在")
        self.assertFalse(dialog.locate.isEnabled())
        dialog.reject()
        self.assertTrue(dialog.isVisible())
        self.tab.open_routes()
        self.assertTrue(self.tab.editor.isVisible())
        self.tab.open_survey()
        self.assertIs(self.tab.habitats, dialog)
        self.assertEqual(dialog.search.text(), "虚构不存在")

    def test_foot_preview_with_four_digit_result_total_resizes_without_clipping(self):
        from PySide6.QtCore import QPoint, QRect
        d = self.dialog
        d.foot_button.show()
        d.count.setText("显示 1582 处")
        for width in (420, 500, 740, 990, 420):
            self.tab.resize(width, 708)
            for _ in range(8):
                self.app.processEvents()
            self.assertLessEqual(self.tab.view.width(), self.tab.viewport().width(), width)
            widgets = (d.filter, d.search, d.count, d.foot_button)
            rects = [QRect(w.mapTo(d, QPoint()), w.size()) for w in widgets]
            self.assertTrue(all(d.rect().contains(r) for r in rects), (width, rects))
            self.assertFalse(any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i+1:]))
            self.assertGreaterEqual(d.search.width(), d.search.fontMetrics().horizontalAdvance("查找名称或群落编号")+8)
            for w in (d.count, d.foot_button):
                self.assertGreaterEqual(w.width(), w.sizeHint().width())

    def test_mutual_exclusion_and_cancel_discard_results(self):
        def plan_check(regions, stopped, notify):
            deadline = time.monotonic()+2.
            while not stopped() and time.monotonic() < deadline:
                time.sleep(.003)
            return []
        self.plan.check = plan_check
        dialog = self.dialog
        dialog.run_check()
        self.assertFalse(dialog.live_button.isEnabled())
        self.assertFalse(dialog.cards_button.isEnabled())
        self.tab.open_routes()
        self.assertFalse(self.tab.editor.isVisible())
        dialog.reject()
        self.wait_for(lambda: dialog.worker is None)
        self.assertIn("停止", dialog.status.text())
        self.assertFalse(dialog.trials)
        self.assertTrue(dialog.live_button.isEnabled())
        self.tab.open_routes()
        self.assertTrue(self.tab.editor.isVisible())

    def test_on_foot_preview_stays_in_dialog_and_resets_on_scope_change(self):
        from src.kibo.patrol import Route
        from src.kibo.patrol_mesh import apc_session
        dialog = self.dialog
        point = self.plan.assignments[0].point
        route = Route("field-preview", "步行首段", point.region, ((4060.,4096.), (4079.,4096.), (4060.,4096.)))
        result = dict(region=point.region, continuous_frames=14, duration=3.5, latency_ms=23, votes=14,
                      label="步行提示", signals=0)
        report = apc_session.FieldReport("步行首段", None, route, point)
        with patch.object(apc_session, "check", return_value=(result, report)) as check:
            dialog.run_check("field")
            self.wait_for(lambda: dialog.worker is None)
            self.assertEqual(check.call_args.kwargs["targets"], dialog.policy)
            self.assertEqual(check.call_args.kwargs["regions"], dialog.regions)
            self.assertTrue(dialog.foot_button.isVisible())
            self.assertIn("步行首段", dialog.status.text())
            dialog.foot_button.clicked.emit()
            self.jump.assert_called_once_with(route, point)
            dialog.species.setCurrentIndex(1)
            self.assertIsNone(dialog.field)
            self.assertFalse(dialog.foot_button.isVisible())
            dialog.preview_foot()
            self.jump.assert_called_once()
            dialog.run_check("field")
            self.wait_for(lambda: dialog.worker is None)
            self.assertTrue(dialog.foot_button.isVisible())
            dialog.region.setCurrentIndex(2)
            self.assertFalse(dialog.foot_button.isVisible())

    def test_mismatched_catalogue_never_gives_field_preview(self):
        from src.kibo.patrol import Route
        from src.kibo.patrol_mesh.apc_session import FieldReport
        dialog = self.dialog
        point = self.plan.assignments[0].point
        orphan = NS(**{**vars(point), "sid": "old"})
        route = Route("field-preview", "步行首段", point.region, ((4060.,4096.), (4079.,4096.), (4060.,4096.)))
        dialog.worker = NS(mode="field", targets=dialog.policy, regions=dialog.regions,
                           cancel=NS(is_set=lambda: False))
        try:
            dialog.apply_results(("测试", FieldReport("试算", None, route, orphan)))
            self.assertIn("目录已变化", dialog.status.text())
            self.assertFalse(dialog.foot_button.isVisible())
            self.assertIsNone(dialog.field)
        finally:
            dialog.worker = None
