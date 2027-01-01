"""离屏检查大地图交互；定位、存档和局域网服务均用替身。"""
import os
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

from tests.qt_pixels import canvas_color


class MapTabTests(unittest.TestCase):
    def tearDown(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_sketch_interaction(self):
        from PySide6.QtCore import Qt,QPoint
        from PySide6.QtCore import QEvent,QPointF
        from PySide6.QtGui import QMouseEvent
        def send(widget,kind,button,pos):
            held=Qt.NoButton if kind==QEvent.MouseButtonRelease else button
            key=Qt.NoButton if kind==QEvent.MouseMove else button
            QApplication.sendEvent(widget,QMouseEvent(kind,QPointF(pos),QPointF(pos),key,held,Qt.NoModifier))
        from PySide6.QtWidgets import QApplication
        from src.ui import MapTab as ui
        from src.kibo.mesh_sketch import Drafts
        with patch.dict(os.environ,QT_QPA_PLATFORM="offscreen"),patch.object(ui,"drafts",Drafts()),patch.object(ui,"MAP_FILE",Path("not-present.json")):
            app=QApplication.instance() or QApplication([])
            service=MagicMock()
            service.maps={"xysg":True}
            canvas=ui.MapCanvas(service)
            canvas.resize(600,400)
            canvas.zoom=2.
            canvas.region="xysg"
            canvas.edit_sketch(True)
            send(canvas,QEvent.MouseButtonPress,Qt.LeftButton,QPoint(300,200))
            send(canvas,QEvent.MouseMove,Qt.LeftButton,QPoint(330,230))
            send(canvas,QEvent.MouseButtonRelease,Qt.LeftButton,QPoint(360,260))
            points=ui.drafts.snapshot("xysg").points
            self.assertEqual(points[0],(4096.,4096.))
            self.assertEqual(points[-1],(4126.,4126.))
            send(canvas,QEvent.MouseButtonPress,Qt.LeftButton,QPoint(390,260))
            send(canvas,QEvent.MouseButtonRelease,Qt.LeftButton,QPoint(390,260))
            self.assertEqual(len(ui.drafts.snapshot("xysg").points),len(points)+1)
            send(canvas,QEvent.MouseButtonPress,Qt.RightButton,QPoint(390,260))
            self.assertEqual(ui.drafts.snapshot("xysg").points,points)
            send(canvas,QEvent.MouseButtonPress,Qt.LeftButton,QPoint(300,200))
            canvas.region="fls"
            send(canvas,QEvent.MouseButtonRelease,Qt.LeftButton,QPoint(360,260))
            self.assertFalse(ui.drafts.snapshot("fls").points)
            canvas.edit_sketch(False)
            self.assertFalse(canvas.drawing)
            service.kibo_marks.marks.assert_not_called()
            from PySide6.QtGui import QPixmap
            canvas.region="xysg"
            background=QPixmap(600,400)
            background.fill(Qt.black)
            service.special_kibo_at=0.
            service.no_go.return_value=[]
            service.state.return_value.fix=False
            service.route_snapshot.return_value=dict(route=[],mountains=[],events=[],target_index=None)
            service.kibo_marks.marks.return_value=[]
            with patch.object(canvas,"_base",return_value=(background,0,0)),patch.object(canvas,"_draw_points",lambda painter: None):
                image=canvas.grab().toImage()
                self.assertEqual(canvas_color(image, 330, 230).name(), "#ffd167")
            canvas.close()
            canvas.deleteLater()
            QApplication.sendPostedEvents(None,QEvent.DeferredDelete)
            del canvas,image,background,service

    def test_toolbar_wraps_whole_groups_and_keeps_full_status(self):
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QApplication
        from src.ui import MapTab as ui

        with (patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"),
              TemporaryDirectory() as tmp, chdir(tmp),
              patch.object(ui.MapService, "instance") as service,
              patch.object(ui.MapService, "ui_start", None),
              patch.object(ui, "MAP_FILE", Path(tmp) / "map.json"),
              patch.object(ui, "RecordBook"), patch.object(ui, "LiveWeb"),
              patch.object(ui.SweepStore, "shared") as store,
              patch.object(ui.MapTab, "_ensure_running")):
            app = QApplication.instance() or QApplication([])
            service.return_value.maps = {}
            service.return_value.loading = ""
            service.return_value.status = "已定位"
            store.return_value.tracker.enabled = True
            tab = ui.MapTab()
            try:
                tab.region_box.addItem("弗利斯城邦", "fls")
                tab.summary.setText("今日特殊奇波 12 只（另有 3 处疑似未显示）")
                full = "已定位 · 第 25/37 段 · 本段 46% · 整图 64% · 离地约 50 米（估）" * 5
                tab.status_label.set_message(full)
                bar = tab.vBoxLayout.itemAt(0).widget()
                actions = {b.text(): b for b in bar.findChildren(ui.Button)}
                restore, clear = actions["找回今天删掉的标记"], actions["清空今天看过的"]
                sweep = next(s for s in bar.findChildren(ui.Switch) if s.accessibleName() == "跑图时记下看过的地方")

                def bounds(widget):
                    return QRect(widget.mapTo(bar, QPoint()), widget.size())

                tab.show()
                app.processEvents()
                self.assertTrue(clear.isVisible())            # 主人 12-22：清空要放在外面，不用先打开「地图选项」
                self.assertFalse(tab.options.isAncestorOf(clear))
                self.assertFalse(restore.isVisible())
                tab.options_button.setChecked(True)
                for width in (984, 500, 984):  # 默认窗口扣除侧栏，再缩窄和放宽。
                    tab.resize(width, 800)
                    app.processEvents()
                    self.assertTrue(sweep.isVisible() and clear.isVisible() and restore.isVisible())
                    rects = [bounds(w) for w in (tab.follow_button, tab.layers_button, tab.task_pill,
                             tab.relief_button, tab.draw_route, tab.options_button, tab.region_box,
                             tab.status_label, tab.summary, tab.terrain_switch, sweep, restore, clear)]
                    self.assertTrue(all(bar.rect().contains(rect) for rect in rects))
                    self.assertFalse(any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:]))
                    self.assertEqual(bounds(tab.swept_switch).center().y(), bounds(clear).center().y())
                    self.assertLess(bounds(clear).y(), bounds(restore).y())
                    if width == 984:
                        self.assertEqual(bounds(sweep).center().y(), bounds(restore).center().y())
                    else:
                        self.assertTrue(tab.status_label.text().endswith("…"))
                    self.assertEqual(tab.status_label.toolTip(), full)
                self.assertFalse(tab.web_button.isVisible())
                self.assertFalse(bar.isAncestorOf(tab.legend))
                tab.terrain_switch.setChecked(True)
                self.assertIn(ui.TERRAIN_LEGEND, tab.legend.toolTip())
                tab.options_button.setChecked(False)
                self.assertTrue(tab.terrain_switch.isChecked())
                self.assertFalse(restore.isVisible())
                self.assertTrue(clear.isVisible())
                tab.draw_route.setChecked(True)
                self.assertIn("右键撤销", tab.legend.toolTip())
                with patch.object(tab.canvas, "set_relief", create=True) as relief:
                    tab.relief_button.setChecked(True)
                    relief.assert_called_once_with(True)
                    self.assertFalse(tab.draw_route.isChecked() or tab.draw_route.isEnabled())
                    self.assertFalse(tab.terrain_switch.isEnabled() or tab.canvas.terrain_visible)
                    self.assertEqual(tab.relief_button.text(), "平面地图")
                    self.assertIn("旋转", tab.legend.toolTip())
                    tab.canvas.return_to_flat.emit()
                    relief.assert_called_with(False)
                    self.assertTrue(tab.draw_route.isEnabled())
                    self.assertTrue(tab.canvas.terrain_visible)
                    self.assertIn(ui.TERRAIN_LEGEND, tab.legend.toolTip())
                tab.region_box.addItem("夏露露村", "village")
                tab.region_box.setCurrentIndex(1)
                self.assertFalse(tab.draw_route.isEnabled())
            finally:
                tab.dispose()
                tab.close()
                tab.deleteLater()

    def test_search_nearest_and_region_guard_at_two_widths(self):
        from types import SimpleNamespace as NS
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from src.kibo.susu import SusuCategory, SusuData, SusuPoint
        from src.ui import MapTab as ui

        def point(i, region="xysg"):
            return SusuPoint(str(i), f"传送点{i}", "gate", None, None, region, 100+i*4, 100, None)

        rows = [point(i) for i in range(101)] + [point(102, "fls")]
        data = SusuData([SusuCategory("gate", "传送", None, [], False, 1.)], rows, {})
        with (patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"),
              TemporaryDirectory() as tmp, chdir(tmp),
              patch.object(ui.MapService, "instance") as service,
              patch.object(ui.MapService, "ui_start", None),
              patch.object(ui, "MAP_FILE", Path(__file__)), patch.object(ui, "load", return_value=data),
              patch.object(ui, "RecordBook"), patch.object(ui, "LiveWeb"),
              patch.object(ui.SweepStore, "shared") as store,
              patch.object(ui.MapTab, "_ensure_running")):
            app = QApplication.instance() or QApplication([])
            svc = service.return_value
            svc.maps, svc.loading, svc.status = {}, "", "已定位"
            fix = NS(fix=True, region="xysg", x=502, y=100, m_per_px=.5)
            svc.state.return_value = fix
            store.return_value.tracker.enabled = False
            tab = ui.MapTab()
            try:
                tab._fill_regions()
                tab.region_box.setCurrentIndex(1)
                tab.resize(984, 720)
                tab.show()
                tab._open_search()
                app.processEvents()
                self.assertTrue(tab.map_area.isVisible() and tab.layers.isVisible())
                self.assertEqual(tab.results.count(), 100)
                self.assertTrue(tab.more_results.isVisible())
                self.assertIn("约 1 米", tab.results.item(0).text())
                tab.more_results.clicked.emit()
                self.assertEqual(tab.results.count(), 101)
                self.assertFalse(tab.more_results.isVisible())
                tab.search.setText("传送点1")
                self.assertEqual(tab.results.currentItem().data(Qt.UserRole).sid, "1")
                tab.search.setText("找不到的点")
                self.assertTrue(tab.empty_results.isVisible())
                tab.search.returnPressed.emit()
                self.assertIsNone(tab.canvas.selected_point)
                tab.search.clear()
                tab.panel_tabs.button(1).setChecked(True)
                tab.panel_tabs.idClicked.emit(1)
                tab.resize(500, 720)
                app.processEvents()
                self.assertTrue(tab.filters.isVisible())
                self.assertFalse(tab.map_area.isVisible())
                tab._open_search()
                self.assertTrue(tab.results.isVisible())
                svc.set_region.reset_mock()
                tab.search.returnPressed.emit()
                self.assertEqual(tab.canvas.center, (500, 100))
                self.assertEqual(tab.canvas.selected_point.sid, "100")
                self.assertTrue(tab.map_area.isVisible())
                self.assertFalse(tab.canvas.follow or tab.layers.isVisible())
                svc.set_region.assert_not_called()
                tab._open_search()
                tab.canvas.region = "fls"
                tab.search.returnPressed.emit()
                self.assertTrue(tab.layers.isVisible())
                self.assertEqual(tab.results.count(), 1)
                self.assertNotIn("米", tab.results.item(0).text())
                tab.resize(984, 720)
                app.processEvents()
                self.assertTrue(tab.map_area.isVisible() and tab.layers.isVisible())
                self.assertEqual(tab.canvas.center, (500,100))
                tab.canvas.data = None
                tab.refresh_search.clicked.emit()
                self.assertIn("缺少点位", tab.empty_results.text())
                self.assertEqual(tab.results.count(), 0)
            finally:
                tab.dispose()
                tab.close()
                tab.deleteLater()

    def test_restore_and_open_qr_with_no_map_data(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QApplication
        from ok.ui.qt.kit.theme import Theme, theme
        from src.ui import MapTab as ui

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"), patch.object(ui, "PHONE_MAP_ENABLED", True), TemporaryDirectory() as tmp, chdir(tmp):
            app = QApplication.instance() or QApplication([])
            settings = Path("user_data/live_web_settings.json")
            settings.parent.mkdir()
            settings.write_text('{"port":8765,"enabled":true}', encoding="utf8")
            store = MagicMock(dirty=False, show_spawn=False)
            store.tracker.enabled = store.tracker.visible = True
            store.tracker.can_undo_clear.return_value = False
            with (patch.object(ui.MapService, "instance"),
                  patch.object(ui.MapService, "ui_start", None),
                  patch.object(ui.SweepStore, "shared", return_value=store),
                  patch.object(ui, "RecordBook"), patch.object(ui, "LiveWeb") as web):
                web.return_value.start.return_value = 8765
                lan = "http://192.0.2.1:8765/?k=test"
                web.return_value.server.urls.side_effect = lambda: [lan]
                web.return_value.server.token = "test"
                tab = ui.MapTab()
                tab.timer.stop()
                self.addCleanup(theme.set_theme, theme.mode)
                tab.service.loading = ""
                tab.service.status = "未定位"
                tab.service.maps = {}
                tab.resize(900, 620)
                with patch.object(tab, "_ensure_running"):
                    tab.show()
                for mode in (Theme.LIGHT, Theme.DARK):
                    theme.set_theme(mode)
                    app.processEvents()
                    self.assertFalse(tab.grab().isNull())
                self.assertFalse(tab.service.maps)
                self.assertEqual(store.tracker.foot_radius, 80)
                self.assertEqual(store.tracker.mount_radius, 80)
                self.assertEqual(tab.findChildren(ui.Dialog), [])
                tab.qr_button.click()
                dialog, = tab.findChildren(ui.Dialog)
                links = dialog.findChild(ui.ComboBox)
                qr = next(label for label in dialog.findChildren(ui.Label) if not label.pixmap().isNull())
                old_image = qr.pixmap().toImage()
                self.assertEqual(links.currentData(), lan)
                links.setCurrentIndex(1)
                self.assertNotEqual(old_image, qr.pixmap().toImage())
                copy = next(b for b in dialog.findChildren(ui.Button) if b.text() == "复制链接")
                with patch.object(QApplication, "clipboard") as clipboard:
                    copy.click()
                    clipboard.return_value.setText.assert_called_once_with(links.currentData())
                dialog.ok_button.click()
                QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
                self.assertEqual(tab.findChildren(ui.Dialog), [])
                tab.web_button.click()
                self.assertFalse(tab.qr_button.isEnabled())
                tab.web_button.click()
                self.assertEqual(len(tab.findChildren(ui.Dialog)), 1)
                tab.timer.stop()
                tab.dispose()
                tab.close()
                tab.deleteLater()

    def test_route_target_is_drawn_and_cleared(self):
        from PySide6.QtGui import QColor, QPixmap
        from PySide6.QtWidgets import QApplication
        from src.ui.MapTab import MapCanvas
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.map_service import MapService
        from src.kibo.route import Route, Waypoint

        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"), TemporaryDirectory() as tmp:
            app = QApplication.instance() or QApplication([])
            service = MapService(KiboMarks(Path(tmp)/"marks"))
            canvas = MapCanvas(service, auto_region=lambda: False)
            canvas.region = "xysg"
            canvas.resize(300,200)
            canvas.center = (100,100)
            canvas.zoom = 1
            backdrop = QPixmap(canvas.size())
            backdrop.fill(QColor("black"))
            route = Route("测试","xysg",[Waypoint(50,100),Waypoint(100,100),Waypoint(150,100)])
            with patch.object(canvas,"_base",return_value=(backdrop,0,0)):
                service.set_route(route)
                service.set_target(1)
                image = canvas.grab().toImage()
                self.assertEqual(canvas_color(image, 150, 100).name(), "#ffc650")
                service.set_route(None)
                self.assertEqual(canvas_color(canvas.grab().toImage(), 150, 100).name(), "#000000")
            canvas.close()
            canvas.deleteLater()


class SweptAndMarkTests(unittest.TestCase):
    """扫过的地方、特殊奇波的准位置和看错了找回来。假地形、假刷新点，存档都在临时目录。"""

    def setUp(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QColor, QPixmap
        from PySide6.QtWidgets import QApplication
        from src.kibo import swept
        from src.kibo.kibo_marks import KiboMarks
        from src.ui import MapTab as ui, swept_layer
        from tests.test_swept import DAY, land, px
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.folder = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(chdir(self.folder))
        self.ui, self.app, self.swept = ui, QApplication.instance() or QApplication([]), swept
        self.data, self.px = land(), px
        cells = swept.Cells.build("xysg", self.data)
        spots = swept.Spots.build(cells, [(sid, "某只", *px(self.data, e, n)) for sid, e, n in (("a", 0, 0), ("b", -170, 170), ("c", -170, 150))])
        for name, value in (("cells_for", lambda region: cells), ("spots_for", lambda region: spots), ("_areas", lambda: {})):
            self.enterContext(patch.object(swept, name, value))
        self.enterContext(patch.object(swept.place_text, "near", lambda region, x, y: "唤雷遗迹传送点东边 120 米"))
        self.enterContext(patch.object(swept_layer, "today", lambda: DAY))
        self.addCleanup(swept.set_live, None)
        self.now, self.snap = 1800000000., {}
        self.marks = KiboMarks(self.folder / "marks.json", lambda: self.now, lambda region, spots: dict(self.snap))
        service = self.enterContext(patch.object(ui.MapService, "instance")).return_value
        service.kibo_marks, service.maps, service.loading, service.status = self.marks, {}, "", "已定位"
        service.special_kibo_at = 0.
        service.no_go.return_value = []
        service.state.return_value.fix = False
        service.route_snapshot.return_value = dict(route=[], mountains=[], events=[], target_index=None, progress="")
        self.enterContext(patch.object(ui.MapService, "ui_start", None))
        self.enterContext(patch.object(ui, "MAP_FILE", self.folder / "没有"))
        for cls in ("RecordBook", "LiveWeb"):
            self.enterContext(patch.object(ui, cls))
        self.enterContext(patch.object(ui.SweepStore, "shared")).return_value.tracker.enabled = True
        with patch.object(ui.MapTab, "_ensure_running"):
            self.tab = ui.MapTab()
        self.addCleanup(QApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.tab.deleteLater)
        self.addCleanup(self.tab.close)
        self.addCleanup(self.tab.dispose)
        back = QPixmap(4, 4)
        back.fill(QColor("black"))
        self.enterContext(patch.object(self.tab.canvas, "_base", return_value=(back, 0, 0)))
        self.enterContext(patch.object(self.tab, "_ensure_running", lambda **_: self.tab.swept.wake()))
        self.tab._fill_regions()
        self.tab.region_box.setCurrentIndex(1)
        self.tab.resize(984, 720)
        self.tab.show()
        self.until(lambda: self.tab.swept.book is not None)

    def until(self, ready):
        import time
        end = time.monotonic() + 5
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(ready())

    def fly(self):
        """在图中间待两秒，扫到中间那个点。"""
        from tests.test_swept_layer import RUN, ticks
        tracker = self.swept.Tracker(RUN, root=self.folder / "live", resume=False)
        for row in ticks(self.data, [(0, 0)] * 5):
            tracker.feed(row)
        self.swept.set_live(tracker)
        self.tab.swept.refresh()
        self.app.processEvents()

    def see(self, x, y, times=1):
        """小地图上看准了一只。"""
        for _ in range(times):
            self.now += 1
            mark = self.marks.observe("xysg", x, y, False, frame_key=(1, self.now))
        self.tab._refresh_marks()
        return mark

    def mistake(self, x=6000., y=6000.):
        """只在边上看到过，后来又飞近没看到：收起来。"""
        mark = self.marks.observe("xysg", x, y, True)
        self.assertEqual(1, self.marks.recheck([[(self.now + 20 + i, "xysg", x, y, True) for i in range(5)]]))
        self.tab._refresh_marks()
        return mark

    # ---- 扫过的地方 ----
    def test_layer_is_on_by_default_and_the_switch_hides_it(self):
        tab = self.tab
        self.assertTrue(tab.swept_switch.isChecked() and tab.swept_bar.isVisible())
        self.assertIn("帮我盯着", tab.swept_switch.toolTip())         # 自己玩时看过的也涂，要说
        self.assertIn("今天还没跑过", tab.swept_bar.sum.text())
        tab.canvas.center, tab.canvas.zoom = self.px(self.data, 0, 0), .08
        self.fly()
        self.assertIn("看过 1 个，还差 2 个", tab.swept_bar.sum.text())
        middle = tab.canvas.width() // 2, tab.canvas.height() // 2
        look = lambda: tab.canvas.grab(self.ui.QRectF(middle[0] - 20, middle[1] - 20, 40, 40).toRect()).toImage()
        colours = lambda image: {image.pixelColor(x, y).name() for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)}
        self.assertGreater(len(colours(look())), 2)          # 绿底斜线
        tab.swept_switch.setChecked(False)
        self.assertFalse(tab.swept_bar.isVisible())
        self.assertEqual({self.ui.BACKGROUND.name()}, colours(look()))
        tab.swept_switch.setChecked(True)
        self.assertGreater(len(colours(look())), 2)

    def clear(self, answer):
        self.toast = self.enterContext(patch.object(self.ui, "show_toast"))
        with patch.object(self.ui.QMessageBox, "question", return_value=answer) as asked:
            self.tab.clear_swept.clicked.emit()
        asked.assert_called_once()

    def test_clearing_today_empties_the_map(self):
        """2026-12-22 主人：点「清空今日跑图覆盖」（现在叫「清空今天看过的」）没反应。原来只清了看不见的那一份，地图上涂的没动。"""
        tab, yes = self.tab, self.ui.QMessageBox.Yes
        tab.canvas.center, tab.canvas.zoom = self.px(self.data, 0, 0), .08
        self.fly()
        middle = tab.canvas.width() // 2, tab.canvas.height() // 2
        look = lambda: tab.canvas.grab(self.ui.QRectF(middle[0] - 20, middle[1] - 20, 40, 40).toRect()).toImage()
        colours = lambda image: {image.pixelColor(x, y).name() for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)}
        self.assertGreater(len(colours(look())), 2)
        self.clear(self.ui.QMessageBox.No)
        self.assertIn("看过 1 个", tab.swept_bar.sum.text())
        self.assertTrue(tab.clear_swept.isEnabled())
        self.clear(yes)
        self.assertFalse(tab.clear_swept.isEnabled())             # 正在清，点第二下不算
        self.assertEqual({"xysg", "fls"}, {call.args[0] for call in tab.store.tracker.clear.call_args_list} & {"xysg", "fls"})
        self.until(tab.clear_swept.isEnabled)
        self.assertIn("今天还没跑过", tab.swept_bar.sum.text())
        self.assertIn("清空了", self.toast.call_args.args[1])
        self.assertEqual({self.ui.BACKGROUND.name()}, colours(look()))
        tab.swept.wake()                                          # 翻走再翻回来，重读存档也还是空的
        self.until(lambda: tab.swept._busy is None)
        self.assertIn("今天还没跑过", tab.swept_bar.sum.text())
        self.fly()                                                # 之后再飞到的照样算
        self.assertIn("看过 1 个，还差 2 个", tab.swept_bar.sum.text())

    def test_archive_read_from_before_the_clearing_is_thrown_away(self):
        tab, layer = self.tab, self.tab.swept
        self.fly()
        old, turn = layer.book, layer._turn
        self.clear(self.ui.QMessageBox.Yes)
        self.until(tab.clear_swept.isEnabled)
        layer._take((layer._key, turn), old)
        self.assertIn("今天还没跑过", tab.swept_bar.sum.text())

    def test_failed_clearing_is_told(self):
        tab = self.tab
        self.fly()
        with patch.object(self.swept, "save", side_effect=OSError("盘满了")), self.assertLogs("src.ui.swept_layer", "ERROR"):
            self.clear(self.ui.QMessageBox.Yes)
            self.until(tab.clear_swept.isEnabled)
        self.assertIn("没清干净", self.toast.call_args.args[1])
        self.assertEqual("清空今天看过的", tab.clear_swept.text())

    def test_picking_a_place_takes_the_map_there(self):
        tab, canvas = self.tab, self.tab.canvas
        self.fly()
        tab.swept_bar.sum.clicked.emit()
        self.assertTrue(tab.swept_panel.isVisible())
        self.assertEqual(1, tab.swept_panel.list.count())
        canvas.follow = True
        tab.swept_panel.list.itemClicked.emit(tab.swept_panel.list.item(0))
        want = [(a + b) / 2 for a, b in zip(self.px(self.data, -170, 170), self.px(self.data, -170, 150))]
        self.assertAlmostEqual(want[0], canvas.center[0])
        self.assertAlmostEqual(want[1], canvas.center[1])
        self.assertFalse(canvas.follow)
        self.assertEqual({"b", "c"}, set(tab.swept.picked.spots))
        self.assertTrue(canvas.rect().contains(canvas._screen(*self.px(self.data, -170, 170)).toPoint()))
        self.assertTrue(tab.map_area.isVisible())
        tab.service.set_region.reset_mock()
        tab.resize(500, 720)                                 # 窄窗口里清单盖住地图：点一条，地图自己露出来
        self.app.processEvents()
        self.assertFalse(tab.map_area.isVisible())
        tab.swept_panel.list.itemActivated.emit(tab.swept_panel.list.item(0))
        self.assertTrue(tab.map_area.isVisible())
        tab.service.set_region.assert_not_called()

    def test_picking_leaves_the_relief_view_and_stale_rows_are_ignored(self):
        tab, canvas = self.tab, self.tab.canvas
        self.fly()
        tab._open_swept()
        with patch.object(canvas, "set_relief") as relief:
            tab.relief_button.setChecked(True)
            self.assertFalse(tab.swept_switch.isEnabled() or tab.swept_bar.isVisible())
            tab.swept_panel.list.itemClicked.emit(tab.swept_panel.list.item(0))
            relief.assert_called_with(False)
        self.assertTrue(tab.swept_switch.isEnabled() and tab.swept_bar.isVisible())
        before, tab.swept.picked = (10., 20.), None
        canvas.center = before
        canvas.region = "fls"                                # 清单还是新芽的，图已经换到弗利斯
        tab._show_patch(tab.swept.patches[0])
        self.assertEqual(before, canvas.center)
        self.assertIsNone(tab.swept.picked)

    def test_ending_a_preview_never_mixes_two_maps(self):
        """预览别的图时点清单，预览一结束图就换回去了：不能拿那张图的位置在这张图上跳。"""
        tab, canvas = self.tab, self.tab.canvas
        self.fly()
        patch_, before = tab.swept.patches[0], canvas.center
        tab.region_box.setCurrentIndex(2)
        self.until(lambda: tab.swept.book is not None and tab.swept.book.region == "fls")

        def back():                                          # 结束预览时图层正好也刷新完了
            canvas.region = "xysg"
            tab.swept.refresh()
        with patch.object(tab, "finish_preview", back):
            tab._show_patch(patch_)
        self.assertEqual("xysg", tab.swept.book.region)
        self.assertEqual(before, canvas.center)
        self.assertIsNone(tab.swept.picked)

    def test_changing_the_map_changes_the_numbers_at_once(self):
        tab = self.tab
        self.fly()
        tab.region_box.setCurrentIndex(2)
        self.assertEqual("fls", tab.canvas.region)
        self.app.processEvents()
        self.assertNotIn("看过 1 个", tab.swept_bar.sum.text())
        self.until(lambda: "还没跑过" in tab.swept_bar.sum.text())

    def test_offline_map_shows_none_of_it(self):
        tab = self.tab
        self.fly()
        tab._open_swept()
        tab._set_public(True)                                # 从「今日标记」进离线地图只叫这一句
        self.assertFalse(tab.swept_bar.isVisible() or tab.swept_group.isVisible() or tab.panel_tabs.button(2).isVisible())
        self.assertEqual(0, tab.panel_pages.currentIndex())
        tab._set_public(False)
        self.assertTrue(tab.swept_bar.isVisible() and tab.swept_group.isVisible() and tab.panel_tabs.button(2).isVisible())

    def test_positioning_timer_is_started_first(self):
        """跑图靠大地图的定时器取位置：先开它，还是 100 毫秒一次，扫过的地方排在后面。"""
        tab, seen = self.tab, []
        tab.timer.stop()
        with (patch.object(self.ui.SpecialAlerts, "attach"),
              patch.object(tab.swept, "wake", lambda: seen.append((tab.timer.isActive(), tab.timer.interval())))):
            self.ui.MapTab._ensure_running(tab)
        self.assertEqual([(True, 100)], seen)

    def test_tabs_fit_the_side_panel(self):
        tab = self.tab
        self.fly()
        tab.chests.choose(on=True)                                   # 画着宝箱的时候最多，五个
        tab._open_swept()
        self.app.processEvents()
        buttons = tab.panel_tabs.buttons()
        self.assertEqual(["找点位", "图层", "宝箱", "看过多少", "画线"], [b.text() for b in buttons])
        for button in buttons:
            self.assertGreaterEqual(button.width(), button.sizeHint().width())
        self.assertTrue(tab.layers.rect().contains(tab.swept_panel.mapTo(tab.layers, tab.swept_panel.rect().bottomRight())))
        self.assertEqual(0, tab.verticalScrollBar().maximum())       # 清单再长也在自己里面滚，不把整页撑出滚动条
        self.assertLess(tab.swept_panel.heightForWidth(322), 330)

    def test_a_broken_layer_never_holds_up_positioning(self):
        """换图时顺便刷新图层；它出错也不能连累后面的事：同一串里还要开取定位的定时器。"""
        tab = self.tab
        tab.timer.stop()
        with (patch.object(self.ui.SpecialAlerts, "attach"), patch.object(tab.swept, "wake"),
              patch.object(tab.swept, "refresh", side_effect=RuntimeError("图层坏了"))):
            tab.canvas.set_public(True)
            tab.canvas.region = "fls"
            self.assertTrue(tab.swept.timer.isActive())
            self.ui.MapTab._ensure_running(tab)
            self.assertFalse(tab.canvas.public)
            self.assertEqual((True, 100), (tab.timer.isActive(), tab.timer.interval()))

    # ---- 特殊奇波 ----
    def test_star_is_drawn_and_hit_at_the_exact_place(self):
        tab, canvas = self.tab, self.tab.canvas
        self.snap = dict(id=7, x=4200., y=4096., ground=1., sure=.97, kibo=[["铃兰兔", .62], ["团团", .31]])
        mark = self.see(4096., 4096.)
        tab.swept_switch.setChecked(False)
        canvas.center, canvas.zoom, canvas.follow = (4148., 4096.), 1., False
        image = canvas.grab().toImage()
        near = lambda dx: canvas_color(image, canvas.width() / 2 + dx, canvas.height() / 2 + 6)
        bare = self.ui.BACKGROUND.name()
        self.assertNotEqual(bare, near(52).name())           # 刷新点上有星
        self.assertEqual(bare, near(-52).name())             # 认出来的原始位置上没有
        with patch.object(self.ui, "QMenu") as menu:
            menu.return_value.exec.return_value = None
            self.press(-52)
            menu.assert_not_called()
            self.press(52)
        text = "\n".join(call.args[0] for call in menu.return_value.addAction.call_args_list)
        for words in ("新芽山谷，唤雷遗迹传送点东边 120 米", "最可能是铃兰兔（六成）", "看到的（北京时间）", "对准到刷新点", "4096, 4096", "4200, 4096", "删除这个特殊奇波标点"):
            self.assertIn(words, text)
        canvas.center = 0., 0.
        tab.summary.clicked.emit()
        self.assertEqual((4200., 4096.), canvas.center)
        kept = self.marks.marks()[0]
        self.assertEqual((mark["x"], mark["y"]), (kept["x"], kept["y"]))        # 原始位置一个没改

    def test_told_ones_fade_and_come_back(self):
        """图上点那只，也能说抓到了、去了没有；标过的变淡，还点得到，改得回来。"""
        tab, canvas = self.tab, self.tab.canvas
        self.snap = dict(id=7, x=4200., y=4096., ground=1., sure=.97, kibo=[["铃兰兔", .62]])
        mark = self.see(4096., 4096.)
        tab.swept_switch.setChecked(False)
        canvas.center, canvas.zoom, canvas.follow = (4148., 4096.), 1., False
        light = lambda: canvas.grab().toImage().pixelColor(round(canvas.width() / 2 + 52), round(canvas.height() / 2) + 11).lightness()
        bright = light()
        for words, how in (("抓到了", "caught"), ("改回还在", ""), ("去了没有", "away"), ("改回还在", "")):
            rows = {}
            with patch.object(self.ui, "QMenu") as menu:
                menu.return_value.addAction.side_effect = lambda text: rows.setdefault(text, Mock())
                menu.return_value.exec.side_effect = lambda _at: rows[words]
                self.press(52)
            self.assertEqual(how == "", "已经抓到了" in rows or "你标的去了没有" in rows, "要改回来的，菜单里写着怎么样了")
            tab._refresh_marks()
            self.assertEqual("今日特殊奇波 1 只" + ("，还在 0 只" if how else ""), tab.summary.text())
            (self.assertLess if how else self.assertEqual)(light(), bright)
        self.assertEqual([mark["id"]], [one["id"] for one in self.marks.marks()])
        self.snap = {}
        self.see(6000., 4096.)
        self.marks.say(mark["id"], "away")
        for _ in range(2):
            tab.summary.clicked.emit()
            self.assertGreater(canvas.center[0], 5900, "一只一只看过去的，只看还在的")

    def test_a_question_mark_can_be_cleared_too(self):
        """没看清的问号，点一下也有那几样。以前点不动，抓到了也去不掉（玩家 2026-12-30）。"""
        from src.kibo.kibo_marks import CROSSED, LIKELY
        canvas = self.tab.canvas
        mark = self.marks.observe("xysg", 4200., 4096., True)
        self.marks.data["marks"][0].update(source=CROSSED, radius=9., hits=LIKELY)
        canvas.center, canvas.zoom, canvas.follow = (4148., 4096.), 1., False

        def pick(words):
            rows = {}
            with patch.object(self.ui, "QMenu") as menu, patch.object(self.ui.QMessageBox, "question", return_value=self.ui.QMessageBox.Yes):
                menu.return_value.addAction.side_effect = lambda text: rows.setdefault(text, Mock())
                menu.return_value.exec.side_effect = lambda _at: rows.get(words)
                self.press(52)
            return set(rows)
        self.assertLessEqual({"抓到了", "去了没有", "看错了，去掉"}, pick("去了没有"))
        self.assertEqual(([], set()), (self.marks.likely(), pick("")), "说过去了没有，图上就不画了")
        self.marks.say(mark["id"], "")
        pick("抓到了")
        self.assertEqual(([], [mark["id"]]), (self.marks.likely(), [one["id"] for one in self.marks.marks()]))
        self.marks.say(mark["id"], "")
        pick("看错了，去掉")
        self.assertEqual([], self.marks.marks(include_suspect=True))
        self.marks.restore(mark["id"])
        canvas.show_hints = False
        self.marks.data["marks"][0].pop("restored", None)
        self.assertEqual(set(), pick(""), "问号藏起来的时候点不到")

    def press(self, dx):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        canvas = self.tab.canvas
        at = QPointF(canvas.width() / 2 + dx, canvas.height() / 2)
        for kind, held in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
            self.app.sendEvent(canvas, QMouseEvent(kind, at, at, Qt.LeftButton, held, Qt.NoModifier))

    def test_mistakes_are_explained_and_come_back_in_one_go(self):
        from ok.ui.qt.kit.theme import Theme, theme
        from PySide6.QtWidgets import QScrollArea
        self.addCleanup(theme.set_theme, theme.mode)
        theme.set_theme(Theme.DARK)
        tab = self.tab
        self.see(4096., 4096.)
        self.assertFalse(tab.doubt_button.isVisible())
        self.assertEqual("今日特殊奇波 1 只", tab.summary.text())
        self.mistake()
        self.assertTrue(tab.doubt_button.isVisible())
        self.assertEqual("可能看错的 1 只", tab.doubt_button.text())
        self.assertEqual("今日特殊奇波 1 只", tab.summary.text())
        self.assertFalse(tab.hint_row.isVisible())
        tab.doubt_button.clicked.emit()
        dialog, = tab.window().findChildren(self.ui.Dialog)
        said = "\n".join(label.text() for label in dialog.findChildren(self.ui.Label))
        for words in ("唤雷遗迹传送点东边 120 米", "只在小地图边上看到过", "没再看到"):
            self.assertIn(words, said)
        back = next(b for b in dialog.findChildren(self.ui.Button) if b.text() == "找回来")
        self.app.processEvents()
        reason = next(label for label in dialog.findChildren(self.ui.Label) if "没再看到" in label.text())
        self.assertGreaterEqual(reason.height(), reason.heightForWidth(reason.width()))      # 字没被切掉
        rows = dialog.findChild(QScrollArea)
        self.assertFalse(rows.verticalScrollBar().isVisible())
        image = dialog.grab().toImage()
        spots = [w.mapTo(dialog, w.rect().bottomLeft()) for w in (rows, dialog.message_label)]
        self.assertEqual(*[image.pixelColor(at).name() for at in spots])                     # 底色跟着主题，深色时不是一块白
        back.clicked.emit()
        self.assertEqual(("找回来了", False), (back.text(), back.isEnabled()))
        self.assertEqual([], self.marks.doubted())
        self.assertEqual("今日特殊奇波 2 只", tab.summary.text())
        self.assertFalse(tab.doubt_button.isVisible())
        dialog.ok_button.clicked.emit()

    def test_count_follows_the_store_not_a_second_tally(self):
        """同一个刷新点上的两条只算一只，看错的不算。"""
        self.snap = dict(id=7, x=4200., y=4096., sure=.97)
        self.see(4096., 4096.)
        self.see(5000., 4096.)                               # 隔得远，但对到的是同一个刷新点
        self.mistake()
        self.assertEqual(3, len(self.marks.data["marks"]))
        self.assertEqual(1, len(self.marks.marks()))
        self.assertEqual("今日特殊奇波 1 只", self.tab.summary.text())


class LineTests(unittest.TestCase):
    """画线、框一片接在大地图页上。假地图，算路线的那一层是真的；存档都在临时目录。"""

    def setUp(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QColor, QPixmap
        from PySide6.QtWidgets import QApplication
        from src.kibo import line_route
        from src.kibo.mesh_sketch import Drafts
        from src.ui import MapTab as ui, line_layer
        from tests.test_line_store import named
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.folder = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(chdir(self.folder))
        self.ui, self.app, self.drafts = ui, QApplication.instance() or QApplication([]), Drafts()
        self.options = dict(bosses=((400, 512, 40, "巨兽"),))
        self.enterContext(patch.object(line_route, "open_map", lambda region, *_: named(region, **self.options)))
        self.fly = self.enterContext(patch.object(line_layer.actions, "fly_line", return_value=""))
        self.enterContext(patch.object(line_layer.LineLayer, "_busy", staticmethod(lambda: "")))
        self.enterContext(patch.object(ui, "drafts", self.drafts))
        service = self.enterContext(patch.object(ui.MapService, "instance")).return_value
        service.maps, service.loading, service.status, service.special_kibo_at = {"xysg": 1, "fls": 1, "xll": 1}, "", "已定位", 0.
        service.no_go.return_value, service.state.return_value.fix = [], False
        service.kibo_marks.marks.return_value = service.kibo_marks.doubted.return_value = []
        service.route_snapshot.return_value = dict(route=[], mountains=[], events=[], target_index=None, progress="")
        self.enterContext(patch.object(ui.MapService, "ui_start", None))
        self.enterContext(patch.object(ui, "MAP_FILE", self.folder / "没有"))
        for cls in ("RecordBook", "LiveWeb"):
            self.enterContext(patch.object(ui, cls))
        self.enterContext(patch.object(ui.SweepStore, "shared")).return_value.tracker.enabled = True
        self.enterContext(patch.object(ui.MapTab, "_ensure_running"))
        back = QPixmap(4, 4)
        back.fill(QColor("black"))
        self.enterContext(patch.object(ui.MapCanvas, "_base", return_value=(back, 0, 0)))
        self.tab = tab = ui.MapTab()
        self.addCleanup(QApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(tab.deleteLater)
        self.addCleanup(tab.close)
        self.addCleanup(self.quit)
        tab._fill_regions()
        tab.region_box.setCurrentIndex(1)
        tab.resize(1000, 760)
        tab.show()
        self.app.processEvents()
        tab.canvas.zoom, tab.canvas.follow = .06, False

    def quit(self):
        import threading
        self.tab.dispose()
        for thread in threading.enumerate():                 # 收尾之前撤了替身，后台会真的去读本机地形
            if thread.name.startswith("draw-line"):
                thread.join(10)

    def until(self, ready):
        import time
        end = time.monotonic() + 20
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.003)
        self.assertTrue(ready())

    def trace(self, *points):
        """在画布上按住拖过这几点。单位是假地图上的米。"""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from tests.test_line_route import P
        canvas = self.tab.canvas
        for k, point in enumerate(points):
            at = QPointF(canvas._screen(*P(*point)))
            kind = QEvent.MouseButtonPress if not k else QEvent.MouseMove
            self.app.sendEvent(canvas, QMouseEvent(kind, at, at, Qt.NoButton if k else Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        self.app.sendEvent(canvas, QMouseEvent(QEvent.MouseButtonRelease, at, at, Qt.LeftButton, Qt.NoButton, Qt.NoModifier))

    def drawn(self, *points):
        self.tab.draw_route.setChecked(True)
        self.trace(*(points or ((150, 512), (300, 512), (450, 512), (650, 512))))
        self.until(lambda: self.tab.line.line is not None)

    def test_what_the_line_goes_round_can_be_seen_while_drawing(self):
        """审查 2026-12-27：清单写「绕开禁飞区」，图上那里什么都没有。画着、看着路线的时候淡淡地画上，平时不画。"""
        from src.kibo import no_go
        from tests.test_line_route import P
        x, y = P(850, 300)
        old = dict(name="岩壁", polygon=[(x - 9, y - 9), (x + 9, y - 9), (x + 9, y + 9), (x - 9, y + 9)], margin_m=25)
        gone = self.enterContext(patch.object(no_go, "left_out", side_effect=lambda region: [old] if region == "xysg" else []))
        tab, middle = self.tab, self.tab.canvas.center
        tab.canvas.center = x, y

        def red():
            return tab.canvas.grab().toImage().pixelColor(tab.canvas._screen(x, y).toPoint()).red()
        plain = red()
        self.assertNotIn("淡红", tab.legend.toolTip())
        tab.draw_route.setChecked(True)
        faint = red()
        self.assertGreater(faint, plain + 10)
        self.assertIn("淡红", tab.legend.toolTip())
        tab.draw_route.setChecked(False)
        self.assertEqual(plain, red())
        tab.canvas.center = middle
        self.drawn()
        tab.draw_route.setChecked(False)
        tab.canvas.center = x, y
        self.assertEqual(faint, red())                       # 不画了，路线还在图上，清单里还写着绕开了哪里
        self.assertIn("淡红", tab.legend.toolTip())
        gone.side_effect = lambda region: []
        tab.service.no_go.return_value = [old]
        self.assertGreater(red(), faint + 20)                # 真去不了的还是照旧那么红

    def test_drawing_opens_the_page_and_the_answer_shows_up(self):
        tab = self.tab
        self.assertFalse(tab.line_bar.isVisible())
        self.assertTrue(tab.panel_tabs.button(3).isVisibleTo(tab.layers))
        tab.draw_route.setChecked(True)
        tab.draw_route.clicked.emit()
        self.app.processEvents()
        self.assertTrue(tab.line_panel.isVisible() and tab.line_bar.isVisible())
        size = tab.canvas.size()
        self.drawn()
        self.app.processEvents()
        self.assertEqual(size, tab.canvas.size())            # 字换来换去，画布大小不能跟着变，不然画到一半图会跳
        self.assertIn("能飞", tab.line_panel.head.text())
        self.assertIn("能飞", tab.line_bar.sum.text())
        self.assertEqual(1, tab.line_panel.spots.count())
        self.assertIn("右键撤销", tab.legend.toolTip())
        tab.draw_route.setChecked(False)
        self.assertIn("蓝线", tab.legend.toolTip())           # 不画了，这一行改说几种颜色是什么
        self.assertIsNotNone(tab.line.line)
        self.assertFalse(self.app.focusWidget() is tab.search)

    def test_the_canvas_paints_the_route(self):
        from tests.test_line_route import P
        self.drawn()
        self.tab.draw_route.setChecked(False)
        at = self.tab.canvas._screen(*P(200, 512))
        self.assertEqual("#1668f0", canvas_color(self.tab.canvas.grab().toImage(), at.x(), at.y()).name())

    def test_a_narrow_window_keeps_the_map_until_asked(self):
        tab = self.tab
        tab.resize(520, 760)
        self.app.processEvents()
        self.drawn((420, 700), (500, 720), (620, 740))
        self.assertTrue(tab.map_area.isVisible() and tab.line_bar.isVisible())
        self.assertFalse(tab.layers.isVisible())
        tab.line_bar.sum.clicked.emit()
        self.assertTrue(tab.line_panel.isVisible())
        self.assertFalse(tab.map_area.isVisible())
        tab.line_panel.spots.itemClicked.emit(tab.line_panel.spots.item(0))
        self.assertTrue(tab.map_area.isVisible())            # 点一处要看图，图自己露出来
        tab.line_bar.sum.clicked.emit()
        tab.line_panel.tools["box"].clicked.emit()
        self.assertTrue(tab.map_area.isVisible() and tab.canvas.drawing)

    def test_the_two_ways_of_drawing_start_and_stop_from_the_page(self):
        tab = self.tab
        tab.line_panel.tools["box"].clicked.emit()
        self.assertEqual((True, "box", True), (tab.canvas.drawing, tab.line.tool, tab.line_panel.tools["box"].isChecked()))
        self.assertIn("拖出一块", tab.legend.toolTip())
        tab.line_panel.tools["line"].clicked.emit()
        self.assertEqual((True, "line"), (tab.canvas.drawing, tab.line.tool))
        tab.line_panel.tools["line"].clicked.emit()          # 正用着的再点一下就是不画了
        self.assertFalse(tab.canvas.drawing or tab.draw_route.isChecked() or tab.line_panel.tools["line"].isChecked())
        tab.line.use("box")
        tab.draw_route.setChecked(True)
        tab.draw_route.clicked.emit()                        # 工具条上写的是「画路线」，点它就是画线
        self.assertEqual("line", tab.line.tool)

    def test_picking_a_change_takes_the_map_there_and_drawing_goes_on(self):
        from tests.test_line_route import P
        tab, canvas = self.tab, self.tab.canvas
        self.drawn()
        spot = tab.line.shown.spots[0]
        tab.line_panel.spots.itemClicked.emit(tab.line_panel.spots.item(0))
        self.assertIs(spot, tab.line.picked)
        self.assertLess(abs(canvas.center[0] - P(400, 0)[0]), 200)
        self.assertGreater(canvas.zoom, .06)
        self.assertTrue(canvas.drawing)
        before, tab.line.picked = canvas.center, None
        canvas.region = "fls"                                # 清单还是新芽的，图已经换了
        tab._see_spot(spot)
        self.assertEqual((before, None), (canvas.center, tab.line.picked))

    def test_another_map_drops_the_route_at_once(self):
        tab = self.tab
        self.drawn()
        tab.region_box.setCurrentIndex(2)
        self.assertEqual("fls", tab.canvas.region)
        self.app.processEvents()
        self.assertIsNone(tab.line.shown)
        self.assertEqual("还没画线", tab.line_panel.head.text())
        self.assertFalse(tab.line_bar.isVisible())
        tab.region_box.setCurrentIndex(1)
        self.until(lambda: tab.line.line is not None)        # 换回来，草稿还在，路线自己再出来
        tab.region_box.setCurrentIndex(tab.region_box.findData("xll"))
        self.app.processEvents()
        self.assertIn("画不了线", tab.line_panel.head.text())
        self.assertFalse(tab.line_panel.tools["line"].isEnabled())

    def test_a_saved_line_is_shown_whole(self):
        tab, canvas = self.tab, self.tab.canvas
        self.drawn()
        kept = tab.line.save(tab.line.line, "去山顶")
        canvas.center, canvas.zoom = (100., 100.), 1.
        tab.line_panel.chosen.emit(kept)
        self.assertFalse(tab.draw_route.isChecked())
        self.assertIs(kept, tab.line.saved)
        for point in (kept.drawn[0], kept.drawn[-1], kept.route.blocks[0].station.spot):
            self.assertTrue(canvas.rect().contains(canvas._screen(*point).toPoint()))
        tab.draw_route.setChecked(True)                      # 又要画了：回到自己画的那条
        self.assertIsNone(tab.line.saved)
        canvas.region = "fls"
        tab._see_line(kept)
        self.assertIsNone(tab.line.saved)

    def test_lines_brought_to_the_other_map_are_one_click_away(self):
        """导进来的全在另一张图：点一下就换过去，头一条整个露出来。只换看的图，不去动定位。"""
        from src.kibo import line_route, line_store
        from tests.test_line_route import P
        from tests.test_line_store import named
        tab, canvas = self.tab, self.tab.canvas
        points = P(150, 512), P(650, 512)
        tab._open_page(3)
        kept = line_store.save_all(tab.line.folder, [line_store.Line(line_route.from_line(named("fls"), points), points, name="去城里")])
        tab.line_panel._brought(kept)
        tab.service.set_region.reset_mock()
        tab.line_panel.door.clicked.emit()
        self.app.processEvents()
        self.assertEqual(("fls", "fls", "去城里"), (canvas.region, tab.region_box.currentData(), tab.line.saved.name))
        for point in points:
            self.assertTrue(canvas.rect().contains(canvas._screen(*point).toPoint()))
        self.assertIn("点一条就能看", tab.line_panel.said.text())
        tab.service.set_region.assert_not_called()

    def test_a_saved_area_is_shown_with_its_frame(self):
        from src.kibo import line_route
        from src.kibo.line_store import Line
        from tests.test_line_route import P
        from tests.test_line_store import named
        tab, canvas = self.tab, self.tab.canvas
        w = named(targets=((600, 500),))                     # (500, 500) 正好落在真新芽的一块空气墙里，看不到
        kept = tab.line.save(Line(line_route.over_targets(w, w.targets), box=(*P(150, 200), *P(850, 900))), "一片")
        canvas.center, canvas.zoom = (100., 100.), 1.
        tab.line_panel.chosen.emit(kept)
        for corner in (kept.box[:2], kept.box[2:]):          # 路线只在中间一小块，框的四边也要看得见
            self.assertTrue(canvas.rect().contains(canvas._screen(*corner).toPoint()))

    def test_clearing_a_saved_drawing_needs_no_question(self):
        tab = self.tab
        self.drawn()
        with patch.object(self.ui.QMessageBox, "question", return_value=self.ui.QMessageBox.No) as ask:
            tab.line_panel.clear.clicked.emit()
            ask.assert_called_once()
            self.assertTrue(self.drafts.snapshot("xysg").points)
            tab.line.save(tab.line.line, "去山顶")
            tab.line_panel.clear.clicked.emit()
            ask.assert_called_once()                         # 已经存过了，清空丢不了东西
        self.assertFalse(self.drafts.snapshot("xysg").points)

    def test_undo_and_clear_are_not_shown_twice(self):
        tab = self.tab
        self.drawn()
        self.assertFalse(tab.undo_route.isVisible() or tab.clear_route.isVisible())
        tab.layers_button.setChecked(False)                  # 右边那页收起来了，工具条上要有
        self.assertTrue(tab.undo_route.isVisible() and tab.clear_route.isVisible())
        tab.undo_route.clicked.emit()
        self.assertFalse(self.drafts.snapshot("xysg").points)
        tab.draw_route.setChecked(False)
        self.assertFalse(tab.undo_route.isVisible() or tab.clear_route.isVisible())

    def test_taking_off_ends_the_drawing(self):
        tab = self.tab
        self.drawn()
        tab.line_panel.fly.clicked.emit()
        self.until(lambda: self.fly.called)
        self.assertFalse(tab.canvas.drawing or tab.draw_route.isChecked())
        self.assertIsNotNone(tab.line.line)

    def test_the_old_line_comes_back_and_waits(self):
        """下次打开：线画在图上，下面一句话告诉他还在；点了才去读地形、算路线。"""
        from src.kibo.mesh_sketch import Drafts
        self.drawn()
        self.tab.dispose()
        with patch.object(self.ui, "drafts", Drafts()):
            other = self.ui.MapTab()
        self.addCleanup(other.deleteLater)
        self.addCleanup(other.close)
        self.addCleanup(other.dispose)
        other._fill_regions()
        other.region_box.setCurrentIndex(1)
        other.resize(1000, 760)
        other.show()
        self.app.processEvents()
        self.assertEqual(len(self.drafts.snapshot("xysg").points), len(other.line.points()))
        self.assertTrue(other.line_bar.isVisible())
        self.assertIn("上次画的线还在", other.line_bar.sum.text())
        self.assertFalse(other.line.working)
        other.line_bar.sum.clicked.emit()
        self.until(lambda: other.line.line is not None)

    def test_offline_browsing_has_no_drawing_page(self):
        tab = self.tab
        tab._open_page(3)
        tab._set_public(True)
        tab._sync_view()
        self.assertFalse(tab.panel_tabs.button(3).isVisible() or tab.line_bar.isVisible())
        self.assertEqual(0, tab.panel_pages.currentIndex())
        tab._set_public(False)
        tab._sync_view()
        self.assertTrue(tab.panel_tabs.button(3).isVisible())


if __name__ == "__main__":
    unittest.main()
