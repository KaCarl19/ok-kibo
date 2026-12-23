"""通过预览页验证公开底图、时钟与已运行的定位服务，全部使用临时环境。"""
from contextlib import ExitStack, chdir
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from threading import RLock
from unittest.mock import MagicMock, patch
import os
import unittest

import numpy as np
from tests.test_preview_track import sample, frame


class PreviewTabTests(unittest.TestCase):
    def setUp(self):
        work = ExitStack()
        self.addCleanup(work.close)
        use = work.enter_context
        use(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget
        from PySide6.QtCore import QEvent
        from src.ui import MapTab as ui, ReliefView as relief
        from src.kibo.mesh_sketch import Drafts
        from tests.test_map_view_modes import _render_stub
        self.app = QApplication.instance() or QApplication([])
        use(chdir(use(TemporaryDirectory())))
        for mod in (ui, relief):
            use(patch.object(mod, "drafts", Drafts()))
        for cls in ("LiveWeb","RecordBook"):
            use(patch.object(ui, cls))
        self.mapmod = ui
        use(patch.object(ui, "MAP_FILE", Path("missing.json")))
        use(patch.object(ui, "time", self.clock()))
        use(patch.object(relief, "time", self.clock()))
        use(patch.object(relief, "ThreadPoolExecutor")).return_value.submit.side_effect = _render_stub
        from concurrent.futures import Future
        def public_tiles(_fn, region, _cancel):
            future = Future()
            future.set_result(relief.PublicAtlas(region, {2: object()}))
            return future
        self.pool = use(patch.object(ui, "ThreadPoolExecutor")).return_value
        self.pool.submit.side_effect = public_tiles
        use(patch.object(ui.MapCanvas, "_base", return_value=None))
        use(patch.object(ui.SweptLayer, "wake"))
        use(patch.object(ui.SweepStore, "shared")).return_value.tracker.enabled = False
        use(patch.object(ui.MapService, "ui_start", None))
        self.svc = svc = use(patch.object(ui.MapService,"instance")).return_value
        self.active = use(patch.object(ui.MapService,"running",return_value=None))
        svc.worker, svc.maps, svc.listeners, svc.status, svc.loading = None, {}, [], "", ""
        svc.special_alerts = None
        svc.special_kibo_at,svc.restart_requested,svc._pending_locator_reset = 0., False, None
        svc._lock = RLock()
        svc.generation = 5
        svc.state.return_value = NS(fix=False, notice=None)
        svc.route_snapshot.return_value = dict(route=(), target_index=None, progress="")
        svc.kibo_marks.marks.return_value = []
        svc.no_go.return_value = []
        self.host = host = QStackedWidget()
        host.switch_to = host.setCurrentWidget
        self.origin = QWidget()
        host.addWidget(self.origin)
        host.resize(930,700)
        self.tab = ui.MapTab()
        host.addWidget(self.tab)
        self.addCleanup(QApplication.sendPostedEvents,None,QEvent.DeferredDelete)
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        self.addCleanup(self.tab.dispose)
        host.show()
        self.app.processEvents()
        self.route, self.point = sample()
        self.assertTrue(self.tab.preview_plan(self.origin, self.route, self.point))
        self.app.processEvents()
        self.assertIs(self.host.currentWidget(), self.tab)
        self.tab.canvas._ready_atlas()
        self.fixed = use(patch("src.kibo.patrol_mesh.apc_entry.snapshot"))

    def clock(self):
        self.now = 10.1
        return NS(time=lambda:self.now, monotonic=lambda:self.now+100.)

    def fake_live(self, *, native_only=True):
        self.assertIs(native_only, True)
        self.svc.worker = MagicMock()
        self.active.return_value = self.svc

    def update(self,x,**kwargs):
        self.fixed.return_value=replace(frame(x,t=self.now-.1),**kwargs)
        self.tab._preview_location()
        self.now += .2

    def test_waiting_does_not_start_worker_or_change_region(self):
        self.assertTrue(self.tab.preview_live.isVisible())
        self.assertIn("公开地形",self.tab.legend.toolTip())
        self.assertFalse(self.tab.timer.isActive())
        self.assertEqual(self.tab.canvas.relief.pitch,68.)
        self.tab.canvas.relief.sync()
        self.assertIsNotNone(self.tab.canvas.relief._layer)
        with patch("src.kibo.map_service.uses_child_session",return_value=False):
            self.tab.preview_live.clicked.emit()
            self.assertIn("后台桌面还没开",self.tab.legend.toolTip())
        self.tab.back_to_patrol()
        self.assertIs(self.host.currentWidget(),self.origin)
        self.assertFalse(self.tab.canvas.public)
        self.assertIsNone(self.tab.canvas.region)
        self.assertEqual(self.tab.canvas.center,(4096.,4096.))
        self.assertIsNone(self.tab.region_box.currentData())
        self.assertTrue(self.tab.canvas.follow)
        self.svc.start.assert_not_called()
        self.svc.set_region.assert_not_called()
        self.assertIsNone(self.tab._track)

    def test_empty_preview_and_repeated_exit_are_safe(self: "PreviewTabTests") -> None:
        tab = self.tab
        self.assertFalse(tab.preview_plan(self.origin, None))
        tab.finish_preview()
        tab.finish_preview(returning=True)
        tab.back_to_patrol()
        self.assertIsNone(tab._preview)
        self.assertIsNone(tab._track)
        self.assertIsNone(tab._daily)

    def test_daily_marking_only_reuses_native_localization_and_does_not_change_map(self):
        from threading import Event
        ui, tab = self.mapmod,self.tab
        tab.back_to_patrol()
        svc = self.svc
        svc._child_session = True
        worker = NS(stop=Event(), failed=Event(), special_kibo_enabled=True,
                    special_kibo_failed=False, sweep_active=Event())
        def boot(*, native_only):
            self.assertIs(native_only, True)
            svc.worker = worker
        svc.start.side_effect = boot
        svc.kibo_marks.marks.return_value = [{"region":"xysg"},{"region":"fls"},{"region":"other"}]
        self.fixed.return_value = frame(0., t=self.now-.1)
        with patch("src.kibo.map_service.uses_child_session",return_value=False) as child, \
                patch.object(ui.SpecialAlerts,"attach"):
            self.assertFalse(tab.daily_marking(start=True)[0])
            self.assertFalse(tab.daily_marking()[0])
            svc.start.assert_not_called()
            child.return_value = True
            banner = MagicMock(spec=ui.SpecialAlerts)
            svc.special_alerts = banner
            banner.view.return_value = NS(review=None, stopped=False)
            on, text = tab.daily_marking(start=True)
            self.assertTrue(on and tab.timer.isActive())
            self.assertIn("已标记 2 处",text)
            self.assertIn("识别中",text)
            self.assertIs(self.host.currentWidget(),self.origin)
            self.assertTrue(tab.daily_marking(start=True)[0])
            svc.start.assert_called_once_with(native_only=True)
            svc.set_region.assert_not_called()
            svc.set_locator_region.assert_not_called()
            self.now += .7
            self.assertIn("等待",tab.daily_marking()[1])
            banner.view.return_value = NS(review=object(),stopped=False)
            self.assertIn("特殊提示",tab.daily_marking()[1])
            worker.special_kibo_failed = True
            self.assertFalse(tab.daily_marking()[0])
            worker.special_kibo_failed = False
            svc._child_session = False
            self.assertFalse(tab.daily_marking(start=True)[0])
            svc.start.assert_called_once()

    def test_explicit_live_button_only_in_child(self):
        with patch("src.kibo.map_service.uses_child_session",return_value=True):
            self.svc.start.side_effect=self.fake_live
            with patch.object(self.mapmod.SpecialAlerts,"attach"):
                self.tab.preview_live.clicked.emit()
                self.tab.preview_live.clicked.emit()
            self.svc.start.assert_called_once_with(native_only=True)
            self.assertTrue(self.tab.preview_live.isHidden())
            self.assertTrue(self.tab.timer.isActive())

    def test_sketch_in_main_window_does_not_permanently_block_daily_marking(self):
        from threading import Event
        tab, svc = self.tab, self.svc
        tab.back_to_patrol()
        self.assertTrue(tab.begin_sketch("fls"))
        self.assertTrue(tab.draw_route.isChecked() and tab.canvas.public)
        self.mapmod.drafts.commit("fls", [(4100., 4050.), (4120., 4070.)])
        draft = self.mapmod.drafts.snapshot("fls")
        self.host.switch_to(self.origin)
        self.assertFalse(tab.daily_marking()[0])
        svc.start.assert_not_called()
        svc._child_session = True

        def start(*, native_only):
            self.assertIs(native_only, True)
            svc.worker = NS(stop=Event(), failed=Event(), special_kibo_enabled=True,
                            special_kibo_failed=False, sweep_active=Event())

        svc.start.side_effect = start
        with patch("src.kibo.map_service.uses_child_session", return_value=True), \
                patch.object(self.mapmod.SpecialAlerts, "attach"):
            self.assertTrue(tab.daily_marking(start=True)[0])
        self.assertIs(self.host.currentWidget(), self.origin)
        self.assertFalse(tab.canvas.public)
        self.assertEqual(self.mapmod.drafts.snapshot("fls"), draft)
        svc.start.assert_called_once_with(native_only=True)
        svc.set_region.assert_not_called()
        svc.set_locator_region.assert_not_called()

    def test_unchecked_drawing_explains_line_and_stays_preview_only(self):
        tab = self.tab
        tab.back_to_patrol()
        route = replace(self.route, key=f"drawn-preview/{self.route.region}/1", name="新芽山谷 · 自画路线")
        self.assertTrue(tab.preview_plan(self.origin, route))
        self.assertIn("自画路线", tab.legend.toolTip())
        self.assertIn("青线", tab.legend.toolTip())
        self.assertIn("仅预览", tab.preview_name.toolTip())
        self.assertEqual(tab.preview_name.toolTip().count("新芽山谷"), 1)
        self.assertIsNone(tab._daily)
        self.assertTrue(tab.preview_live.isHidden())
        self.svc.start.assert_not_called()

    def test_active_distances_same_frame_and_notice(self):
        self.fake_live()
        for x in (0.,0.,0.,1.2,2.,3.2,4.,4.4,4.8):
            self.update(x)
        self.assertIn("折返附近",self.tab.track_note.toolTip())
        self.assertIs(self.tab.canvas.preview_fix,self.fixed.return_value)
        self.svc.state.return_value.notice = "附近有特殊奇波"
        self.update(4.4)
        self.assertIsNone(self.tab.canvas.preview_fix)
        self.assertIn("特殊奇波",self.tab.legend.toolTip())
        self.assertEqual(self.tab._track.stage,0)
        self.assertTrue(self.tab.track_note.isHidden())
        self.svc.start.assert_not_called()

    def open_checked_line(self):
        from tests import test_daily_shortlist as fixtures
        from src.kibo import daily_search as ds
        self.tab.back_to_patrol()
        survey = fixtures.DailyShortlist()
        survey.setUp()
        batch, point, route = survey.full_route()
        self.now = fixtures.RESET + 3.1
        self.origin.daily_guide = lambda line, target: ds.Guide.whole(
            survey.plan, batch, line, target, now=self.now)
        self.assertTrue(self.tab.preview_plan(self.origin, route, point))
        self.app.processEvents()
        self.assertIn("连续指路", self.tab.preview_name.toolTip())
        self.fake_live()
        self.svc.generation = 1
        return route, survey

    def test_whole_shortline_updates_orange_marker_without_real_scans(self):
        route, survey = self.open_checked_line()
        tab = self.tab
        for i, xy in enumerate(route.points):
            for j in range(2):
                fx = survey.fix(xy, i*.4+j*.2)
                self.fixed.return_value = fx
                self.now = fx.received+.04
                tab._preview_location()
                expected = i+j
                self.assertEqual(tab._daily.index, expected)
                # 重绘复用同一定位帧时不能再走一步。
                tab._preview_location()
                self.assertEqual(tab._daily.index, expected)
                if expected < len(route.points):
                    self.assertEqual(tab.canvas.preview_next, route.points[expected])
                    self.assertIn("橙圈",tab.legend.toolTip())
                    self.assertIs(tab.canvas.preview_fix, fx)
                    self.assertIn("第 1/2 站" if expected < 2 else "第 2/2 站",tab.track_note.toolTip())
        self.assertIn("未确认实扫",tab.track_note.toolTip())
        self.assertIsNone(tab.canvas.preview_next)
        self.assertIsNone(tab.canvas.preview_fix)
        tab.back_to_patrol()
        self.assertIsNone(tab._daily)
        self.svc.start.assert_not_called()
        self.svc.set_region.assert_not_called()

    def test_whole_shortline_clears_on_alert_and_cannot_silently_resume(self):
        route, survey = self.open_checked_line()
        tab = self.tab
        self.fixed.return_value = survey.fix(route.points[0])
        tab._preview_location()
        self.assertEqual(tab.canvas.preview_next, route.points[0])
        self.svc.state.return_value.notice = "附近有特殊奇波"
        tab._preview_location()
        self.assertIsNone(tab.canvas.preview_next)
        self.assertIsNone(tab.canvas.preview_fix)
        self.assertIn("特殊奇波",tab.legend.toolTip())
        self.svc.state.return_value.notice = None
        self.now += .2
        self.fixed.return_value = survey.fix(route.points[0],.2)
        tab._preview_location()
        self.assertIn("已结束",tab.track_note.toolTip())
        self.assertIsNone(tab.canvas.preview_next)
        self.assertIsNone(tab.canvas.preview_fix)

    def test_whole_shortline_hiding_map_clears_player_and_next_point(self):
        route, survey = self.open_checked_line()
        self.fixed.return_value = survey.fix(route.points[0])
        self.tab._preview_location()
        self.host.setCurrentWidget(self.origin)
        self.app.processEvents()
        self.assertTrue(self.tab._daily.closed)
        self.assertIsNone(self.tab.canvas.preview_next)
        self.assertIsNone(self.tab.canvas.preview_fix)

    def test_loss_reset_or_hiding_drops_progress(self):
        self.fake_live()
        for x in (0.,0.,0.):
            self.update(x)
        self.assertEqual(self.tab._track.stage,1)
        self.svc._pending_locator_reset = object()
        self.update(.5)
        self.assertEqual(self.tab._track.stage,0)
        self.assertIsNone(self.tab.canvas.preview_fix)
        self.svc._pending_locator_reset = None
        for x in (0.,0.,0.):
            self.update(x)
        self.assertEqual(self.tab._track.stage,1)
        self.host.setCurrentWidget(self.origin)
        self.app.processEvents()
        self.assertEqual(self.tab._track.stage,0)
        self.assertIsNone(self.tab.canvas.preview_fix)

    def test_stop_and_restore(self):
        self.fake_live()
        self.update(0.,mounted=True)
        self.assertIn("非骑乘",self.tab.track_note.toolTip())
        self.update(0.,valid=False)
        self.assertNotIn("米",self.tab.legend.toolTip())
        self.assertIsNone(self.tab.canvas.preview_fix)
        self.update(0.)
        self.tab.back_to_patrol()
        self.assertIsNone(self.tab._track)
        self.assertIsNone(self.tab.canvas.preview_fix)
        self.assertTrue(self.tab.track_note.isHidden())
        self.assertFalse(self.tab.preview_bar.isVisible())

    def test_distinct_display_modes(self):
        self.tab.back_to_patrol()
        with patch.object(self.tab,"_ensure_running") as normal:
            self.host.setCurrentWidget(self.tab)
            normal.assert_called_once()
        self.svc.set_region.assert_not_called()

    def test_offline_dismiss_and_change_region_without_tracking(self):
        tab = self.tab
        atlas = tab.canvas.map_data()
        self.assertEqual(atlas.region,"xysg")
        tab._end_and_show_map()
        self.assertTrue(tab.canvas.public)
        self.assertFalse(tab.relief_button.isChecked() or tab.draw_route.isEnabled())
        self.assertIs(tab.canvas.map_data(), atlas)
        self.assertTrue(tab.follow_button.isVisible())
        self.assertEqual(tab.follow_button.text(), "开启定位")
        self.assertFalse(tab.preview_bar.isVisible())
        self.assertIsNone(tab._track)
        self.assertIsNone(tab.canvas.preview_route)
        tab.region_box.setCurrentIndex(tab.region_box.findData("fls"))
        self.assertEqual(tab.canvas.region,"fls")
        self.assertIsNone(tab.canvas.map_data())
        tab.canvas._ready_atlas()
        self.assertEqual(tab.canvas.map_data().region,"fls")
        self.assertFalse(tab.canvas.follow)
        tab.relief_button.setChecked(True)
        tab.relief_button.setChecked(False)
        tab.region_box.setCurrentIndex(0)
        self.assertEqual(tab.region_box.currentData(),"fls")
        self.svc.start.assert_not_called()
        self.svc.set_region.assert_not_called()
        self.assertFalse(tab.timer.isActive())
        tab.store.tracker.break_segment.assert_not_called()

    def test_dismiss_to_flat_no_start_and_explicit_live(self):
        tab = self.tab
        tab.relief_button.setChecked(False)
        self.assertTrue(tab.canvas.public)
        self.assertIsNone(tab._track)
        self.svc.start.assert_not_called()
        with patch("src.kibo.map_service.uses_child_session",return_value=False):
            tab.follow_button.clicked.emit()
            self.svc.start.assert_not_called()
            self.assertIn("后台桌面还没开",tab.legend.toolTip())
        with patch("src.kibo.map_service.uses_child_session",return_value=True):
            self.svc.start.side_effect = self.fake_live
            with patch.object(self.mapmod.SpecialAlerts,"attach"):
                tab.follow_button.clicked.emit()
                self.svc.start.assert_called_once()
        self.assertFalse(tab.canvas.public)
        self.assertTrue(tab.canvas.follow)
        self.assertIsNone(tab.canvas._atlas)
        self.assertFalse(tab.canvas._atlas_timer.isActive())
        self.assertEqual(tab.follow_button.text(),"回到我的位置")
        self.svc.set_region.assert_not_called()

    def test_search_and_marks_discard_old_preview(self):
        tab = self.tab
        item=MagicMock()
        item.data.return_value=self.point
        tab._jump(item)
        self.assertFalse(tab.canvas.follow)
        self.assertIs(tab.canvas.selected_point,self.point)
        self.assertIsNone(tab._track)
        self.assertIsNone(tab.canvas.preview_route)
        self.assertTrue(tab.canvas.public)
        self.assertEqual(tab.canvas.center,(self.point.x,self.point.y))
        tab.back_to_patrol()
        self.assertTrue(tab.preview_plan(self.origin,self.route,self.point))
        self.svc.kibo_marks.marks.return_value=[dict(region="fls",x=17.,y=420.)]
        tab._next_mark()
        self.assertEqual(tab.canvas.region,"fls")
        self.assertFalse(tab.canvas.follow)
        self.assertIsNone(tab.canvas.preview_fix)
        self.assertIsNone(tab.canvas.preview_route)
        self.assertIsNone(tab._track)
        self.svc.start.assert_not_called()
        self.svc.set_region.assert_not_called()

    def test_stale_public_atlas_is_never_reused(self):
        from concurrent.futures import Future
        from src.ui.ReliefView import PublicAtlas
        tab=self.tab
        tab.relief_button.setChecked(False)
        old = Future()
        old.set_running_or_notify_cancel()
        self.pool.submit.side_effect = None
        self.pool.submit.return_value = old
        tab.region_box.setCurrentIndex(tab.region_box.findData("fls"))
        self.assertIsNone(tab.canvas.map_data())
        cancel = tab.canvas._atlas_job[1]
        newest = Future()
        self.pool.submit.return_value = newest
        tab.region_box.setCurrentIndex(tab.region_box.findData("xysg"))
        self.assertIsNone(tab.canvas.map_data())
        self.assertTrue(cancel.is_set())
        old.set_result(PublicAtlas("fls",{}))
        newest.set_exception(OSError("not found"))
        tab.canvas._ready_atlas()
        self.assertIsNone(tab.canvas.map_data())
        self.assertIn("不完整",tab.canvas.public_status)
        self.svc.start.assert_not_called()
        self.svc.set_region.assert_not_called()

    def test_public_texture_errors_and_cancellation(self):
        from src.ui.ReliefView import _public_texture
        from concurrent.futures import CancelledError
        tile=np.ones((256,256,3),np.uint8)
        with patch("bsm.mapdata.read_tile",return_value=None) as read:
            with self.assertRaises(ValueError):
                _public_texture("fake", lambda:False)
            with self.assertRaises(CancelledError):
                _public_texture("xysg", lambda:True)
            read.assert_not_called()
            with self.assertRaises(OSError):
                _public_texture("xysg", lambda:False)
            self.assertEqual(read.call_count,1)
            read.return_value=tile
            texture=_public_texture("fls",lambda:False)
            self.assertEqual(texture.shape,(4096,4096,3))
            self.assertEqual(read.call_count,1025)
            self.assertEqual(texture[-1,-1].tolist(),[1,1,1])
