"""大地图跨视图回归。只使用内存点位、合成投影和临时目录。"""
import os
from concurrent.futures import Future
from contextlib import ExitStack, chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

import numpy as np


def _render_stub(_render, view, _quality, _cancel):
    """只代替后台网格工作，让真实窗口处理结果、换区及清理。"""
    def project(x, y):
        return (view.size[0]/2 + (x-view.center[0])*view.zoom,
                view.size[1]/2 + (y-view.center[1])*view.zoom)

    done = Future()
    done.set_result(NS(image=np.zeros((8, 8, 3), np.uint8), project=project,
                       pick=lambda x, y: None))
    return done


class MapViewModes(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        use(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        from src.ui import MapTab as ui, ReliefView as relief
        from src.kibo.mesh_sketch import Drafts
        from src.kibo.susu import SusuCategory, SusuData, SusuPoint

        use(chdir(use(TemporaryDirectory())))
        self.app = QApplication.instance() or QApplication([])
        self.drafts = Drafts()
        for module in (ui, relief):
            use(patch.object(module, "drafts", self.drafts))
        points = [SusuPoint(r, "试验点", "gate", None, None, r, x, 4096, None)
                  for r, x in (("xysg", 4100), ("fls", 3900))]
        data = SusuData([SusuCategory("gate", "传送", None, [], False, 1.)], points, {})
        use(patch.object(ui, "MAP_FILE", Path(__file__).resolve()))
        use(patch.object(ui, "load", return_value=data))
        use(patch.object(ui.MapCanvas, "_base", return_value=None))
        use(patch.object(relief, "ThreadPoolExecutor")).return_value.submit.side_effect = _render_stub
        use(patch.object(ui, "LiveWeb"))
        use(patch.object(ui, "RecordBook"))
        use(patch.object(ui.SweepStore, "shared")).return_value.tracker.enabled = False
        use(patch.object(ui.MapTab, "_ensure_running"))
        use(patch.object(ui.MapService, "ui_start", None))
        service = use(patch.object(ui.MapService, "instance")).return_value
        service.maps = {r: NS(display={2: object()}) for r in ("xysg", "fls", "xll")}
        service.loading, service.status, service.special_kibo_at = "", "未定位", 0.
        service.kibo_marks.marks.return_value = []
        service.no_go.return_value = []
        service.route_snapshot.return_value = dict(route=[], target_index=None, progress="")
        service.state.return_value = NS(fix=False)
        self.tab = tab = ui.MapTab()
        # 先销毁临时窗口和子控件，再退出替身与临时目录，避免跨用例遗留 Qt 回调。
        self.addCleanup(QApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(tab.deleteLater)
        self.addCleanup(tab.close)
        self.addCleanup(tab.dispose)
        tab._fill_regions()
        self.select("xysg")
        tab.resize(984, 720)
        tab.show()
        self.app.processEvents()

    def select(self, region):
        box = self.tab.region_box
        index = box.findData(region)
        self.assertGreaterEqual(index, 0)
        box.setCurrentIndex(index)
        self.assertEqual(self.tab.canvas.region, region)

    def relief_view(self):
        from src.ui.ReliefView import ReliefView
        canvas = self.tab.canvas
        self.app.processEvents()
        view = canvas.relief
        self.assertIsInstance(view, ReliefView)
        self.assertTrue(view.isVisible())
        self.assertEqual(view.geometry(), canvas.rect())
        # 尺寸变化时，先丢弃旧视角，再接收同步替身生成的新帧。
        view.sync()
        view.sync()
        return view

    def test_stroke_survives_switch_and_regional_projection(self):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        tab = self.tab
        tab.draw_route.setChecked(True)
        self.app.processEvents()
        for event, x, held in ((QEvent.MouseButtonPress, 110, Qt.LeftButton),
                               (QEvent.MouseButtonRelease, 200, Qt.NoButton)):
            pos = QPointF(x, 132)
            self.app.sendEvent(tab.canvas, QMouseEvent(event, pos, pos, Qt.LeftButton, held, Qt.NoModifier))
        original = self.drafts.snapshot("xysg")
        self.assertEqual(len(original.points), 2)
        tab.relief_button.setChecked(True)
        view = self.relief_view()
        self.assertFalse(tab.canvas.drawing or tab.draw_route.isChecked() or tab.draw_route.isEnabled())
        self.assertFalse(view.grab().isNull())
        self.assertIn(original.points, view._path_key)
        previous = view._layer
        self.select("fls")
        self.relief_view().grab()
        self.assertTrue(previous.cancel.is_set())
        self.assertEqual(view._layer.region, "fls")
        self.assertNotIn(original.points, view._path_key)
        self.assertFalse(self.drafts.snapshot("fls").points)
        self.select("xysg")
        tab.relief_button.setChecked(False)
        self.assertTrue(view.isHidden())
        self.assertTrue(tab.draw_route.isEnabled())
        self.assertEqual(self.drafts.snapshot("xysg"), original)

    def test_clearing_the_drawn_line_asks_first(self):
        from src.ui import MapTab as ui
        tab = self.tab
        with patch.object(ui.QMessageBox, "question", return_value=ui.QMessageBox.No) as ask:
            tab.clear_route.clicked.emit()
            ask.assert_not_called()                          # 没画过线，没什么可问的
            self.drafts.commit("xysg", [(1., 1.), (9., 9.)])
            tab.clear_route.clicked.emit()
            ask.assert_called_once()
            self.assertEqual(2, len(self.drafts.snapshot("xysg").points))
            ask.return_value = ui.QMessageBox.Yes
            tab.clear_route.clicked.emit()
        self.assertFalse(self.drafts.snapshot("xysg").points)

    def test_village_has_safe_return_to_flat(self):
        tab = self.tab
        tab.relief_button.setChecked(True)
        view = self.relief_view()
        self.select("xll")
        self.assertTrue(self.relief_view().back_button.isVisible())
        self.assertIsNone(view._layer)
        tab.service.set_region.reset_mock()
        view.back_button.clicked.emit()
        self.assertFalse(tab.relief_button.isChecked())
        self.assertTrue(view.isHidden())
        self.assertEqual(tab.canvas.region, "xll")
        self.assertFalse(tab.draw_route.isEnabled())
        self.assertTrue(tab.terrain_switch.isEnabled())
        tab.service.set_region.assert_not_called()

    def patrol_window(self):
        from PySide6.QtWidgets import QStackedWidget, QWidget
        from src.kibo.patrol import Route

        # 只模拟主窗口换页接口，使用真实的 Qt 页面显示和隐藏事件。
        self.host = host = QStackedWidget()
        host.switch_to = host.setCurrentWidget
        host.resize(self.tab.size())
        host.addWidget(self.tab)
        origin = QWidget()
        host.addWidget(origin)
        host.setCurrentWidget(origin)
        host.show()
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        self.app.processEvents()
        self.tab.service.set_region.reset_mock()
        self.tab.store.tracker.break_segment.reset_mock()
        return origin, Route("test", "溪谷试验线", "fls", ((3800, 4000), (4000, 4200)))

    def test_route_preview_dismiss_restores_flat_view_and_drafts(self):
        from src.ui.MapTab import Button
        tab, canvas = self.tab, self.tab.canvas
        for region in ("xysg", "fls"):
            self.drafts.commit(region, ((4010, 4100), (4080, 4100)))
        saved = [self.drafts.snapshot(r) for r in ("xysg", "fls")]
        tab.terrain_switch.setChecked(True)
        tab.layers_button.setChecked(True)
        canvas.center, canvas.zoom = (4040, 4090), 1.25
        origin, route = self.patrol_window()
        self.assertTrue(tab.preview_plan(origin, route=route))
        view = self.relief_view()
        self.assertIs(self.host.currentWidget(), tab)
        self.assertFalse(tab.region_box.isEnabled() or tab.layers.isVisible() or canvas.follow)
        self.assertEqual((tab.region_box.currentData(), canvas.region, canvas.center), ("fls", "fls", (3900, 4100)))
        self.assertTrue(tab.preview_bar.isVisible())
        self.assertIn(route.name, tab.preview_name.toolTip())
        view.grab()
        self.assertIn(route.points, view._path_key)
        dismiss = next(b for b in tab.preview_bar.findChildren(Button) if b.text() == "结束预览")
        dismiss.clicked.emit()
        self.app.processEvents()
        self.assertIs(self.host.currentWidget(), tab)
        self.assertFalse(tab.preview_bar.isVisible() or tab.relief_button.isChecked())
        self.assertTrue(canvas.follow and canvas.terrain_visible and tab.layers.isVisible())
        self.assertIsNone(canvas.preview_route)
        self.assertTrue(tab.region_box.isEnabled())
        self.assertEqual((tab.region_box.currentData(), canvas.region), ("xysg", "xysg"))
        self.assertEqual((canvas.center, canvas.zoom), ((4040, 4090), 1.25))
        self.assertEqual([self.drafts.snapshot(r) for r in ("xysg", "fls")], saved)
        tab.service.set_region.assert_not_called()
        tab.store.tracker.break_segment.assert_not_called()

    def test_egg_preview_uses_original_point_and_returns_to_retained_search(self):
        from src.kibo import susu
        from src.ui import PatrolTab
        from PySide6.QtGui import QPixmap
        self.patrol_window()
        panel = PatrolTab.PatrolTab(Path.cwd())
        self.addCleanup(panel.dispose)
        p = susu.SusuPoint("eggNest.1", "柔风鹰蛋", "eggNest", "柔风鹰蛋", None, "fls", 3890., 4045., None)
        self.host.addWidget(panel)
        self.host._pages = {"map": self.tab, "patrol": panel}
        self.host.setCurrentWidget(panel)
        with patch.object(susu, "load", return_value=NS(points=[p])), patch.object(PatrolTab,"tile",return_value=QPixmap()):
            panel.open_eggs()
            panel.eggs.search.setText("柔风")
            self.app.processEvents()
            before = self.tab.canvas.center
            panel.eggs.locate.clicked.emit()
            self.relief_view().grab()
            self.assertIs(self.host.currentWidget(), self.tab)
            self.assertIs(self.tab.canvas.selected_point, p)
            self.assertIsNone(self.tab.canvas.preview_route)
            self.assertEqual(self.tab.canvas.center, (p.x, p.y))
            self.tab.back_to_patrol()
            self.app.processEvents()
            self.assertIs(self.host.currentWidget(), panel)
            self.assertTrue(panel.eggs.isVisible())
            self.assertEqual(panel.eggs.search.text(), "柔风")
            self.assertIs(panel.eggs.current(),p)
            self.assertEqual(self.tab.canvas.center,before)
            self.assertEqual(self.tab.canvas.region, "xysg")
            self.tab.service.set_region.assert_not_called()
            self.tab.store.tracker.break_segment.assert_not_called()

    def test_field_preview_frames_start_and_target_without_changing_live_region(self):
        from src.kibo.patrol import Route
        tab, canvas = self.tab, self.tab.canvas
        origin, _ = self.patrol_window()
        target = canvas.data.points[1]
        start = (target.x-360., target.y)
        route = Route("field-preview", "步行首段", target.region, (start, (start[0]+19., start[1]), start))
        before = canvas.center, canvas.zoom
        self.assertTrue(tab.preview_plan(origin, route, target))
        self.relief_view().grab()
        self.assertEqual(canvas.center, (target.x-180., target.y))
        self.assertIn("核对时", tab.preview_name.toolTip())
        self.assertIs(canvas.preview_route, route)
        tab.finish_preview()
        self.assertEqual((canvas.center, canvas.zoom), before)
        self.assertIsNone(canvas.preview_route)
        tab.service.set_region.assert_not_called()

    def test_point_preview_returns_to_patrol_and_restores_relief(self):
        from src.ui.MapTab import Button
        tab, canvas = self.tab, self.tab.canvas
        tab.resize(500, 720)
        tab.relief_button.setChecked(True)
        view = self.relief_view()
        view.yaw, view.pitch = 27., 48.
        prior, target = canvas.data.points
        canvas.selected_point, canvas.follow = prior, False
        origin, route = self.patrol_window()
        self.assertTrue(tab.preview_plan(origin, route, target))
        self.relief_view().grab()
        self.assertEqual(canvas.center, (target.x, target.y))
        self.assertIs(canvas.selected_point, target)
        self.assertIn(target.name, tab.preview_name.toolTip())
        self.assertTrue(any(p == target for _, p in view._hits))
        back = next(b for b in tab.preview_bar.findChildren(Button) if b.text() == "返回")
        self.assertTrue(back.isVisible() and tab.preview_bar.rect().contains(back.geometry()))
        back.clicked.emit()
        self.assertIs(self.host.currentWidget(), origin)
        self.assertIsNone(canvas.preview_route)
        self.assertEqual((canvas.region, canvas.selected_point, canvas.follow), ("xysg", prior, False))
        self.assertTrue(tab.relief_button.isChecked())
        self.assertEqual((view.yaw, view.pitch), (27., 48.))
        tab.service.set_region.assert_not_called()
        tab.store.tracker.break_segment.assert_not_called()

    def test_standalone_map_declines_preview(self):
        tab, canvas = self.tab, self.tab.canvas
        self.assertFalse(tab.preview_plan(tab, point=canvas.data.points[1]))
        self.assertTrue(tab.region_box.isEnabled() and canvas.follow)
        self.assertFalse(tab.relief_button.isChecked())

    def test_invalid_preview_does_not_displace_valid_view(self):
        tab, canvas = self.tab, self.tab.canvas
        origin, route = self.patrol_window()
        self.assertTrue(tab.preview_plan(origin, route))
        center = canvas.center
        for kwargs in ({}, dict(point=NS(region="xll")),
                       dict(route=route, point=canvas.data.points[0]),
                       dict(point=NS(region="fls", name="无效", x=float("nan"), y=1.)),
                       dict(route=NS(region="fls", name="无效", points=()))):
            with self.subTest(kwargs=kwargs):
                self.assertFalse(tab.preview_plan(origin, **kwargs))
                self.assertIs(canvas.preview_route, route)
                self.assertEqual((canvas.region, canvas.center), ("fls", center))
        tab.finish_preview()
        self.assertTrue(tab.region_box.isEnabled() and canvas.follow)
        tab.service.set_region.assert_not_called()

    def test_search_reopens_current_view_and_centers_target(self):
        tab = self.tab
        for width, region, x in ((984, "xysg", 4100), (500, "fls", 3900)):
            with self.subTest(width=width):
                self.select(region)
                tab.resize(width, 720)
                tab.relief_button.setChecked(True)
                view = self.relief_view()
                tab.service.set_region.reset_mock()
                tab.layers_button.setChecked(True)
                tab.search.setText("试验点")
                self.app.processEvents()
                self.assertTrue(tab.layers.isVisible())
                self.assertEqual(view.isVisible(), width == 984)
                self.assertEqual(tab.results.count(), 1)
                tab.search.returnPressed.emit()
                self.assertTrue(tab.relief_button.isChecked())
                self.assertEqual(self.relief_view()._view.center, (x, 4096))
                self.assertFalse(tab.canvas.follow)
                self.assertEqual(tab.canvas.selected_point.sid, region)
                self.assertEqual(tab.layers.isVisible(), width == 984)
                tab.relief_button.setChecked(False)
                self.assertEqual(tab.canvas.center, (x, 4096))
                self.assertTrue(view.isHidden())
                tab.service.set_region.assert_not_called()
                tab.layers_button.setChecked(False)
