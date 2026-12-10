"""离屏检查大地图交互；定位、存档和局域网服务均用替身。"""
import os
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch


class MapTabTests(unittest.TestCase):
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
                tab.region_box.addItem("弗利斯城邦")
                tab.summary.setText("今日特殊奇波 12 只（另有 3 处疑似未显示）")
                full = "已定位 · 第 25/37 段 · 本段 46% · 整图 64% · 离地约 50 米（估）" * 5
                tab.status_label.set_message(full)
                bar = tab.vBoxLayout.itemAt(0).widget()
                actions = {b.text(): b for b in bar.findChildren(ui.Button)}
                restore, clear = actions["恢复今日已删标点"], actions["清空今日跑图覆盖"]
                sweep = next(s for s in bar.findChildren(ui.Switch) if s.accessibleName() == "记录跑图覆盖")

                def bounds(widget):
                    return QRect(widget.mapTo(bar, QPoint()), widget.size())

                tab.show()
                for width in (984, 500, 984):  # 默认窗口扣除侧栏，再缩窄和放宽。
                    tab.resize(width, 800)
                    app.processEvents()
                    rects = [bounds(w) for w in (tab.follow_button, tab.layers_button, tab.task_pill,
                             tab.status_label, tab.summary, sweep, restore, clear)]
                    self.assertTrue(all(bar.rect().contains(rect) for rect in rects))
                    self.assertFalse(any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:]))
                    self.assertEqual(bounds(restore).y(), bounds(clear).y())
                    if width == 984:
                        self.assertEqual(bounds(tab.summary).center().y(), bounds(sweep).center().y())
                        self.assertEqual(bounds(tab.summary).y(), bounds(clear).y())
                    else:
                        self.assertLess(bounds(tab.summary).y(), bounds(restore).y())
                        self.assertTrue(tab.status_label.text().endswith("…"))
                    self.assertEqual(tab.status_label.toolTip(), full)
                self.assertFalse(tab.web_button.isVisible())
                self.assertFalse(bar.isAncestorOf(tab.legend))
                tab.terrain_switch.setChecked(True)
                self.assertIn(ui.TERRAIN_LEGEND, tab.legend.toolTip())
            finally:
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
                self.assertEqual(image.pixelColor(150,100).name(), "#ffc650")
                service.set_route(None)
                self.assertEqual(canvas.grab().toImage().pixelColor(150,100).name(), "#000000")
            canvas.close()
