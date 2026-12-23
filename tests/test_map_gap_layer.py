"""大地图「无网格区域」图层（主人 2026-12-22：「你把没有网格的地方在大地图中标出来给我看，最好是带范围的」）。"""
import os
import threading
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np


def wait_for(condition, seconds=5.):
    done = threading.Event()
    for _ in range(int(seconds / .02)):
        if condition():
            return True
        done.wait(.02)
    return condition()


class GapLayerTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        from src.ui import MapTab as ui
        self.ui = ui
        ui._gap_layers.clear()
        ui._gap_results.clear()
        ui._gap_jobs.clear()

    def test_first_call_computes_in_the_background_then_returns_the_layer(self):
        gate = threading.Event()

        def load(region):
            gate.wait(5)
            gaps = np.zeros((4, 5), bool)
            gaps[1:3, 1:4] = True
            return gaps, (16, 24), 8

        with patch.object(self.ui.mesh_gaps, "load", load):
            self.assertIsNone(self.ui.gap_layer("xysg"))
            self.assertTrue(self.ui.gap_pending("xysg"))
            gate.set()
            self.assertTrue(wait_for(lambda: not self.ui.gap_pending("xysg")))
            pixmap, origin, step = self.ui.gap_layer("xysg")
        self.assertEqual((pixmap.width(), pixmap.height(), origin, step), (5, 4, (16, 24), 8))

    def test_region_without_mesh_stays_empty_without_retrying(self):
        calls = []

        def load(region):
            calls.append(region)
            return None

        with patch.object(self.ui.mesh_gaps, "load", load):
            self.ui.gap_layer("xll")
            self.assertTrue(wait_for(lambda: not self.ui.gap_pending("xll")))
            self.assertIsNone(self.ui.gap_layer("xll"))
            self.assertIsNone(self.ui.gap_layer("xll"))
        self.assertEqual(calls, ["xll"])

    def test_pending_layer_queues_only_one_wake_up(self):
        # 审查 2026-12-22：算的时候每次重画都再排一个 1 秒后的重画，越叠越多，地图满速重画几十秒
        from PySide6.QtCore import QTimer
        canvas = self.ui.MapCanvas.__new__(self.ui.MapCanvas)
        canvas._gap_wake = False
        with patch.object(QTimer, "singleShot") as shot:
            for _ in range(5):
                self.ui.MapCanvas._wake_for_gaps(canvas)
        shot.assert_called_once()
        self.assertTrue(canvas._gap_wake)

    def test_switch_shows_the_layer_and_explains_it(self):
        ui = self.ui
        from PySide6.QtGui import QPixmap
        with (TemporaryDirectory() as tmp, chdir(tmp),
              patch.object(ui.MapService, "instance") as service,
              patch.object(ui.MapService, "ui_start", None),
              patch.object(ui, "MAP_FILE", Path(tmp) / "map.json"),
              patch.object(ui, "RecordBook"), patch.object(ui, "LiveWeb"),
              patch.object(ui.SweepStore, "shared") as store,
              patch.object(ui.MapTab, "_ensure_running"),
              patch.object(ui, "gap_layer", lambda region: (QPixmap(2, 2), (0, 0), 8)),
              patch.object(ui, "gap_pending", lambda region: False)):
            service.return_value.maps = {}
            service.return_value.loading = ""
            service.return_value.status = "已定位"
            store.return_value.tracker.enabled = True
            tab = ui.MapTab()
            try:
                tab.region_box.addItem("弗利斯城邦", "fls")
                self.assertFalse(tab.gaps_switch.isChecked())
                tab.gaps_switch.setChecked(True)
                self.assertTrue(tab.canvas.gaps_visible)
                self.assertIn(ui.GAPS_LEGEND, tab.legend.toolTip())
                self.assertIn("查不到高度的地方", tab.options_button.toolTip())
                with patch.object(tab.canvas, "set_relief", create=True):
                    tab.relief_button.setChecked(True)
                    self.assertFalse(tab.gaps_switch.isEnabled() or tab.canvas.gaps_visible)
                    tab.canvas.return_to_flat.emit()
                    self.assertTrue(tab.canvas.gaps_visible)
                tab.gaps_switch.setChecked(False)
                self.assertFalse(tab.canvas.gaps_visible)
            finally:
                tab.dispose()
                tab.close()
                tab.deleteLater()


if __name__ == "__main__":
    unittest.main()
