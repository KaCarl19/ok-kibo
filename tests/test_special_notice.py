"""共享提醒只使用临时目录、合成标点、内存中的定位服务和离屏 Qt 控件。"""
from contextlib import ExitStack, chdir
import gc
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch


def setUpModule():
    global app, ui, service, alerts, patrol, guide, relief, KiboMarks, QWidget, QStackedWidget, HERE
    global QVBoxLayout, QHBoxLayout, QApplication, QEvent, Qt, QPoint, QRect, QMouseEvent, QPointF
    stack = ExitStack()
    unittest.addModuleCleanup(stack.close)
    use = stack.enter_context
    use(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
    HERE = Path(use(TemporaryDirectory()))
    use(chdir(HERE))
    from src.kibo import map_service as service, special_alerts as alerts
    use(patch.object(service, "notice_log"))
    use(patch.object(service, "logger"))
    KiboMarks = service.KiboMarks
    from src.ui import MapTab as ui, PatrolTab as patrol, GuideTab as guide, ReliefView as relief
    from PySide6.QtWidgets import QApplication, QWidget, QStackedWidget, QVBoxLayout, QHBoxLayout
    from PySide6.QtCore import QEvent, Qt, QPoint, QPointF, QRect
    from PySide6.QtGui import QMouseEvent
    app = QApplication.instance() or QApplication([])
    if app.platformName() != "offscreen":
        raise unittest.SkipTest("仅在离屏环境构造测试窗口")


class NoticeTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        for key in ("shared", "__init__", "_save"):
            use(patch.object(KiboMarks, key, side_effect=AssertionError("禁止使用默认存档")))
        self.t = 100.
        self.queue = []
        store = object.__new__(KiboMarks)
        store.clock, store.lock = lambda: 1700000000. + self.t, RLock()
        store.data = dict(day=store._day(store.clock()), marks=[], deleted=[])
        store._frame, store._claimed, store._recent_precise = None, set(), {}
        store.version, store.saved, store._save = 0, {}, lambda: None
        store._held = None                                     # 已经认准是哪个游戏号
        self.s = service.MapService(marks=store)
        self.s.maps = {"xysg": NS(display={}), "fls": NS(display={})}
        self.s.region = "xysg"
        self.connect()
        use(patch.object(ui.MapService, "instance", return_value=self.s))
        use(patch.object(ui.MapService, "start", side_effect=AssertionError("禁止启动定位")))
        use(patch.object(ui.MapService, "ui_start", None))
        use(patch.object(ui, "MAP_FILE", HERE / "absent.map"))
        use(patch.object(ui, "RecordBook"))
        use(patch.object(ui, "LiveWeb", lambda *_: NS(server=NS(http=None), stop=lambda: None)))
        sweep = use(patch.object(ui.SweepStore, "shared")).return_value
        sweep.tracker.enabled = sweep.dirty = False
        use(patch.object(ui.MapCanvas, "_base", return_value=None))
        use(patch.object(ui.SweptLayer, "wake"))
        use(patch.object(ui.LineLayer, "_warm", lambda *_: None))         # 提前读地形的那条线，会去展开随软件带的数据包
        use(patch("src.kibo.egg_sightings.FILE", HERE / "absent-eggs.json"))        # 画蛋巢也会读地形，读的还是用户真的记录
        use(patch("src.kibo.data_pack.prepare", return_value=False))
        use(patch.object(relief.ReliefView, "sync", lambda *_: None))
        use(patch.object(patrol, "tile", side_effect=AssertionError("禁止读取瓦片")))
        use(patch.object(guide.GuideTip, "status", return_value=[]))
        self.host = host = QWidget()
        host.run_bar = QWidget()
        QHBoxLayout(host.run_bar)
        stack = self.stack = QStackedWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(host.run_bar)
        layout.addWidget(stack, 1)
        self.map = ui.MapTab()
        self.pat = patrol.PatrolTab(data=HERE)
        host._pages = {"map": self.map, "patrol": self.pat}
        host.switch_to = Mock(side_effect=stack.setCurrentWidget)
        for tab in host._pages.values():
            stack.addWidget(tab)
        self.addCleanup(self.release)
        self.map.canvas.region = "xysg"
        host.resize(960, 690)
        host.show()
        self.pump()
        self.bar = self.map.special_notice
        self.other = self.pat.special_notice

    def connect(self):
        self.s._next_generation()
        self.s.worker = NS(stop=Event(), failed=Event(), sweep_active=Event(), drain=self.drain)
        self.a = alerts.SpecialAlerts.attach(self.s, clock=lambda: self.t)

    def drain(self):
        events, self.queue = self.queue, []
        return events

    def release(self):
        self.map.timer.stop()
        self.s.stop()
        self.s.listeners.clear()
        self.host._pages.clear()
        self.host.switch_to = None
        self.host._kibo_guide = None
        for notice in (self.bar, self.other):
            notice.present(self.map, None)
        ui.MapService.ui_start = None
        self.pat.dispose()
        self.map.dispose()
        self.host.close()
        self.host.deleteLater()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.stack = self.host = self.map = self.pat = self.bar = self.other = None
        self.a = self.s = None
        app.processEvents()

    def activate(self, button):
        # 只走当前离屏控件的信号，不请求窗口焦点或调用输入后端。
        self.assertIs(button.window(), self.host)
        if button.isEnabled():
            button.pressed.emit()
            button.released.emit()
            button.clicked.emit()

    def pump(self):
        self.map.timer.stop()
        for _ in range(3):
            app.processEvents()

    def switch(self, tab):
        self.stack.setCurrentWidget(tab)
        self.pump()

    def emit(self, *east, edge=False, alert=True):
        self.t += .25
        def obs(x, is_edge):
            return ("xysg", float(x), 520., is_edge, .95, "合成", 8, None)
        precise = tuple(obs(x, False) for x in east)
        rim = obs(500, True) if edge else None
        self.queue.append(("special_kibo_batch", (self.s.generation, self.t, rim, precise, alert)))
        self.map._tick()
        self.pump()

    def test_shared_weak_notice_and_no_borrowing(self):
        self.s.kibo_marks.observe("xysg", 500., 520., False, frame_key=self.t - 1)
        self.map._tick()
        self.assertTrue(self.bar.isHidden() and self.other.isHidden())
        canvas = self.map.canvas
        before = canvas.center, canvas.follow
        self.emit()
        self.assertIs(self.bar.banner, self.other.banner)
        self.assertEqual(self.bar.title.text(), "疑似特殊奇波")
        self.activate(self.bar.inspect)
        self.assertIn("尚无可信位置", self.bar.detail.text())
        self.assertEqual((canvas.center, canvas.follow), before)
        self.switch(self.pat)
        self.activate(self.other.inspect)
        self.assertIn("尚无可信位置", self.other.detail.text())
        self.activate(self.other.done)
        self.assertTrue(self.bar.isHidden() and self.other.isHidden())
        self.emit()
        self.assertTrue(self.other.isHidden())
        self.emit(edge=True)
        self.activate(self.other.inspect)
        self.assertIn("仅边缘方向", self.other.detail.text())
        self.assertFalse(self.other.banner.places)
        self.assertEqual((canvas.center, canvas.follow), before)
        self.host.switch_to.assert_not_called()
        self.map.book.add.assert_not_called()

    def test_current_only_multi_click_and_deletion(self):
        self.switch(self.pat)
        before = self.map.canvas.center
        self.emit(500, 580, alert=False)
        self.activate(self.other.inspect)
        self.assertEqual(self.map.canvas.center, before)
        self.host.switch_to.assert_not_called()
        self.switch(self.map)
        version = self.s.marks_version
        seen = set()
        for _ in range(2):
            self.activate(self.bar.inspect)
            seen.add(self.map.canvas.center)
        self.assertEqual(seen, {(500., 520.), (580., 520.)})
        self.assertEqual(version, self.s.marks_version)
        self.assertFalse(self.map.canvas.follow or self.s.scans)
        self.assertEqual(self.map.book.add.call_count, 2)
        self.s.kibo_marks.delete(self.bar.banner.places[0][1])
        before = self.map.canvas.center
        self.activate(self.bar.inspect)
        self.assertEqual(self.map.canvas.center, before)
        self.assertFalse(self.bar.banner.places)
        self.assertIn("变化", self.bar.detail.text())

    def test_mouse_down_then_new_id_cannot_consume_new_event(self):
        self.emit(500)
        old = self.bar.banner
        button = self.bar.done
        pos = QPointF(button.rect().center())
        def dispatch_button_event(kind, held):
            app.sendEvent(button, QMouseEvent(kind, pos, pos, Qt.LeftButton, held, Qt.NoModifier))
        dispatch_button_event(QEvent.MouseButtonPress, Qt.LeftButton)
        self.assertTrue(button.isDown())
        self.emit(500, 580, alert=False)
        dispatch_button_event(QEvent.MouseButtonRelease, Qt.NoButton)
        self.assertTrue(self.bar.isVisible())
        self.assertIsNot(self.bar.banner.review, old.review)
        self.assertTrue(self.a.view().review)
        self.activate(self.bar.done)
        self.assertTrue(self.bar.isHidden() and self.other.isHidden())

    def test_no_action_in_draw_search_or_different_map(self):
        c = self.map.canvas
        self.map.draw_route.setChecked(True)
        before = c.center, c.follow
        self.emit(500)
        self.activate(self.bar.inspect)
        self.assertTrue(c.drawing)
        self.assertEqual((c.center, c.follow), before)
        self.map.draw_route.setChecked(False)
        c.follow = True
        before = c.center, c.follow
        self.host.resize(500, 685)
        self.map.layers_button.setChecked(True)
        self.pump()
        self.activate(self.bar.inspect)
        self.assertTrue(self.map.layers_button.isChecked() and self.map.map_area.isHidden())
        self.assertEqual((c.center, c.follow), before)
        self.map.layers_button.setChecked(False)
        c.region = "fls"
        self.activate(self.bar.inspect)
        self.assertEqual((c.center, c.follow), before)
        self.assertEqual(c.region, "fls")

    def test_stop_reconnect_expiry(self):
        self.emit(500)
        old = self.bar.banner
        self.s.stop()
        self.map._tick()
        self.assertTrue(self.bar.isHidden() and self.other.isHidden())
        self.connect()
        self.emit(500, alert=False)
        self.assertFalse(self.a.acknowledge(old))
        self.t += service.NOTICE_SECONDS
        before = self.map.canvas.center
        self.activate(self.bar.inspect)
        self.assertIn("过时", self.bar.detail.text())
        self.assertIn("已过时", self.bar.title.toolTip())
        self.assertEqual(self.map.canvas.center, before)
        self.assertFalse(self.bar.banner.places)
        self.assertFalse(self.s.scans)

    def test_flat_canvas_keeps_book_and_omits_duplicate_bubble(self):
        base = ui.QPixmap(32, 32)
        base.fill(Qt.black)
        c = self.map.canvas
        with (patch.object(c, "_base", return_value=(base, 0, 0)),
              patch.object(c, "_draw_points", lambda painter: None), patch.object(self.s, "no_go", return_value=[]),
              patch.object(self.s, "mark_notice", return_value="旧提示") as legacy):
            self.emit(500)
            c.repaint()
            self.activate(self.bar.done)
            self.pump()
            c.repaint()
            legacy.assert_not_called()
            self.assertFalse(self.bar.isVisible())
            self.assertEqual(self.map.book.add.call_count, 1)
            self.assertTrue(self.s.special_kibo_at)
            with patch.object(self.s, "special_alerts", None):
                c.repaint()
                self.assertGreater(legacy.call_count, 0)

    def test_same_id_moved_and_mutated_while_view_button_held(self):
        self.emit(500)
        c = self.map.canvas
        before = c.center, c.follow
        self.bar.inspect.pressed.emit()
        self.emit(501, alert=False)
        self.bar.inspect.clicked.emit()
        self.assertEqual((c.center, c.follow), before)
        self.activate(self.bar.inspect)
        self.assertEqual(c.center, (500.5, 520.))
        self.activate(self.bar.done)
        self.emit(500 + 12 / alerts.METERS_PER_PIXEL["xysg"], alert=False)
        self.activate(self.bar.inspect)
        self.assertTrue(self.bar.isVisible())
        self.assertIn("变化", self.bar.detail.text())
        self.assertFalse(self.bar.banner.places)
        self.assertEqual(c.center, (500.5, 520.))

    def test_normal_relief_and_guide_do_not_consume_pending(self):
        self.map.relief_button.setChecked(True)
        self.pump()
        self.emit(500)
        self.assertTrue(self.bar.isHidden() and self.map.canvas.relief.isVisible())
        self.assertTrue(self.a.view().review)
        self.map.relief_button.setChecked(False)
        self.pump()
        self.assertTrue(self.bar.isVisible())
        tip = guide.install_guide(self.host, HERE / "absent.seen")
        tip.start()
        try:
            self.activate(self.bar.done)
            self.assertTrue(self.a.view().review)
            self.assertTrue(self.bar.isHidden() and self.other.isHidden())
        finally:
            tip._dismiss()
        self.map._tick()
        self.assertTrue(self.bar.isVisible())

    def test_first_poll_and_reconnect_attach_without_waking_worker(self):
        self.s.stop()
        self.map._tick()
        self.assertIsNone(self.s.special_alerts)
        self.s._next_generation()
        self.s.worker = NS(stop=Event(), failed=Event(), sweep_active=Event(), drain=self.drain)
        attach = alerts.SpecialAlerts.attach
        with patch.object(ui.SpecialAlerts, "attach", side_effect=lambda s: attach(s, clock=lambda: self.t)):
            self.map._tick()
            self.assertFalse(self.bar.isVisible())
            self.emit(500, alert=False)
        self.assertTrue(self.bar.isVisible())
        self.s.start.assert_not_called()

    def test_in_flight_stroke_and_drag_do_not_reflow_canvas(self):
        c = self.map.canvas
        geometry = c.geometry()
        c._stroke = [(520., 510.)]
        self.emit(500)
        self.assertTrue(self.bar.isHidden())
        self.assertEqual(c.geometry(), geometry)
        c._stroke.clear()
        c._drag = (QPointF(10, 20), c.center)
        self.map._tick()
        self.pump()
        self.assertTrue(self.bar.isHidden())
        self.assertEqual(c.geometry(), geometry)
        c._drag = None
        self.map._tick()
        self.pump()
        self.assertTrue(self.bar.isVisible())

    def test_pending_notice_cannot_reflow_or_be_consumed_during_drag(self):
        self.emit(500)
        c = self.map.canvas
        geometry = c.geometry()
        c._drag = (QPointF(10, 20), c.center)
        self.activate(self.bar.done)
        self.assertTrue(self.a.view().review)
        self.s.stop()
        self.map._tick()
        self.pump()
        self.assertTrue(self.bar.isVisible())
        self.assertEqual(c.geometry(), geometry)
        c._drag = None
        self.map._tick()
        self.pump()
        self.assertTrue(self.bar.isHidden())
        self.assertIsNone(self.bar._owner)

    def test_replacing_main_window_releases_only_old_ui(self):
        self.emit(500)
        replacement = Mock()
        ui.MapService.ui_start = replacement
        self.s.listeners.append(replacement)
        self.map.dispose()
        self.map.dispose()
        self.map._ensure_running()
        self.map._tick()
        self.assertIs(ui.MapService.ui_start, replacement)
        self.assertTrue(self.s.worker and self.a.view().review)
        self.assertIn(replacement, self.s.listeners)
        self.assertNotIn(self.map._on_event, self.s.listeners)
        self.assertFalse(self.map.timer.isActive())
        self.assertIsNone(self.bar._owner)
        self.assertIsNone(self.other._owner)
        self.assertIsNone(alerts.SpecialAlerts.attach(NS()))

    def test_embedded_survey_keeps_search_and_status(self):
        self.switch(self.pat)
        self.host.resize(500, 690)
        with (patch("src.kibo.habitat_patrol.Survey", return_value=NS(assignments=[])),
              patch("src.kibo.susu.load", return_value=None)):
            self.pat.open_survey()
        self.pump()
        dialog = self.pat.habitats
        dialog.search.setText("合成查询")
        dialog.search.setFocus()
        self.assertIs(self.host.focusWidget(), dialog.search)
        status = dialog.status.text()
        self.emit(500)
        self.assertIs(self.host.focusWidget(), dialog.search)
        self.activate(self.other.inspect)
        self.pump()
        self.assertTrue(dialog.isVisible() and self.other.detail.isVisible())
        rect = QRect(self.other.done.mapTo(self.pat.viewport(), QPoint()), self.other.done.size())
        self.assertTrue(self.pat.viewport().rect().contains(rect))
        self.assertIn("同区平面图", self.other.detail.text())
        self.assertEqual((dialog.search.text(), dialog.status.text()), ("合成查询", status))
        self.assertIsNone(dialog.worker)
        self.host.switch_to.assert_not_called()
        self.activate(self.other.done)
        self.assertTrue(self.bar.isHidden() and self.other.isHidden())

    def test_narrow_layout_and_no_idle_space(self):
        before = self.map.canvas.geometry()
        self.emit(500)
        for tab in (self.map, self.pat):
            self.switch(tab)
            b = tab.special_notice
            for width in (990, 500, 420, 990):
                self.host.resize(width, 690)
                self.pump()
                self.assertEqual(self.host.width(), width)
                self.assertTrue(b.isVisible())
                self.assertEqual(b.title.text(), "疑似特殊奇波")
                widgets = (b.title, b.inspect, b.done)
                rects = [QRect(w.mapTo(tab.viewport(), QPoint()), w.size()) for w in widgets]
                self.assertTrue(all(tab.viewport().rect().contains(r) for r in rects), (width, rects))
                self.assertFalse(any(a.intersects(c) for i, a in enumerate(rects) for c in rects[i+1:]))
        self.activate(self.other.done)
        self.pump()
        self.assertTrue(self.bar.isHidden() and self.other.isHidden())
        self.host.resize(960, 690)
        self.switch(self.map)
        self.assertEqual(self.map.canvas.geometry(), before)

    def test_preview_remains_owned_by_patrol(self):
        route = NS(region="fls", points=((410., 510.), (540., 660.)), name="合成预览")
        self.switch(self.pat)
        self.assertTrue(self.map.preview_plan(self.pat, route))
        self.pump()
        c = self.map.canvas
        def state():
            return (c.center, c.region, c.follow, c.zoom, c.relief.pitch, c.relief.yaw, c.preview_route, c.geometry())
        before = state()
        self.emit(500)
        self.activate(self.bar.inspect)
        self.activate(self.bar.done)
        self.pump()
        self.assertTrue(self.bar.isHidden())
        self.assertEqual(state(), before)
        self.assertTrue(self.map.preview_bar.isVisible() and self.map.relief_button.isChecked())
        self.assertIs(self.stack.currentWidget(), self.map)
        self.host.switch_to.assert_called_once_with(self.map)
        self.map.back_to_patrol()
        self.pump()
        self.assertIs(self.stack.currentWidget(), self.pat)
        self.assertTrue(self.other.isVisible())
        self.activate(self.other.done)
        self.assertTrue(self.bar.isHidden() and self.other.isHidden())

    def test_guide_defers_buttons_without_acknowledging(self):
        tip = guide.install_guide(self.host, HERE / "absent.seen")
        tip.start()
        try:
            for index in (1, 2, 3):
                tip.go(index)
                self.emit(500)
                self.assertTrue(tip.isVisible())
                self.assertTrue(self.bar.isHidden() and self.other.isHidden())
                self.assertIsNotNone(self.a.view().review)
        finally:
            tip._dismiss()
        self.map._tick()
        self.pump()
        self.assertTrue(self.bar.isVisible())                       # 引导最后一步停在大地图上
        self.assertNotIn("暂停", self.bar.banner.text)
        self.assertEqual(self.bar.banner.scanned, 0)
        self.assertFalse(self.bar.banner.executable)
