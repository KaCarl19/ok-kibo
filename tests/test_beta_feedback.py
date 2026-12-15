"""只用合成事件、临时目录和离屏控件。"""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.kibo.beta_feedback import Session, is_beta

BETA = "v1.0.9-beta.3"


class ReportTests(unittest.TestCase):
    def test_public_fields_only(self):
        self.assertTrue(is_beta(BETA))
        for v in [None, "dev", "v1.0.8", "v1.0.9-alpha.1", "v1.0.9-beta.0", BETA + "-internal"]:
            self.assertFalse(is_beta(v))
        session = Session()
        with self.assertRaises(ValueError):
            session.report(BETA, "不提供", "不提供")
        session.observe(1, "private", True)
        for bad in [("dev", "国服", "720p"), (BETA, "private", "720p"), (BETA, "国服", "private")]:
            with self.assertRaises(ValueError):
                session.report(*bad)
        text = session.report(BETA, "国服", "720p")
        self.assertNotIn("private", text)
        self.assertEqual(set(json.loads(text)), {"格式", "版本", "区服", "分辨率档位", "观测中断次数", "区域统计"})

    def test_start_and_repeated_loss(self):
        session = Session(iter([0, 1, 2, 3, 3.5, 4, 5]).__next__)
        for fixed in (False, True, False, False, True, False, True):
            session.observe(1, "fls" if fixed else None, fixed)
        rows = json.loads(session.report(BETA, "日服", "1080p"))["区域统计"]
        self.assertEqual(rows["首次定位前"]["丢失次数"], 0)
        self.assertEqual(rows["弗利斯城邦"], {"事件数": 6, "已定位": 3, "丢失次数": 2,
                     "同区恢复次数": 2, "恢复总毫秒": 2500, "最长恢复毫秒": 1500})

    def test_no_recovery_across_gaps_switches_or_restart(self):
        for end, gen, region in ((5, 1, "fls"), (2, 2, "fls"), (2, 1, "xysg"), (-1, 1, "fls")):
            session = Session(iter([0, 1, end]).__next__)
            session.observe(1, "fls", True)
            session.observe(1, None, False)
            session.observe(gen, region, True)
            self.assertEqual(session.groups["弗利斯城邦"].同区恢复次数, 0)
            self.assertEqual(session.breaks, int(region == "fls"))


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def test_guide_gate(self):
        from src.ui import GuideTab
        from src import config
        with TemporaryDirectory() as folder, patch.object(GuideTab, "SEEN", Path(folder)), \
                patch("src.kibo.map_service.MapService.instance", return_value=SimpleNamespace(listeners=[])):
            for version in ("v1.0.8", BETA):
                with patch.object(config, "version", version):
                    tab = GuideTab.GuideTab()
                    self.assertEqual(hasattr(tab, "feedback"), version == BETA)
                    tab.deleteLater()

    def test_consent_preview_export_stop(self):
        from src.ui.FeedbackPanel import FeedbackPanel
        service = SimpleNamespace(listeners=[])
        panel = FeedbackPanel(BETA, service)
        self.addCleanup(panel.deleteLater)
        panel.decline.clicked.emit()
        panel.start.clicked.emit()
        self.assertEqual(service.listeners, [])
        self.assertFalse(panel.copy.isEnabled())
        panel.start.clicked.emit()
        listener, = service.listeners
        panel.preview.clicked.emit()
        self.assertFalse(panel.save.isEnabled())
        listener("status", "private")
        listener("frame", (1, SimpleNamespace(region="fls", x=987654), "已定位", 0, 8, 12))
        panel.preview.clicked.emit()
        text = panel.output.toPlainText()
        self.assertTrue(text)
        self.assertNotIn("987654", text)
        self.assertNotIn("private", text)
        listener("frame", (1, None, "private", 0, 8, 12))
        listener("sweep_break", 1)
        with TemporaryDirectory() as directory, patch("src.ui.FeedbackPanel.QApplication") as gui:
            file = Path(directory) / "test.json"
            with patch("src.ui.FeedbackPanel.QFileDialog.getSaveFileName", return_value=(str(file), "")):
                panel.save.clicked.emit()
                self.assertEqual(file.read_bytes(), text.encode())
                panel.copy.clicked.emit()
                gui.clipboard.return_value.setText.assert_called_once_with(text)
                panel.server.setCurrentIndex(1)
                self.assertFalse(panel.save.isEnabled())
                self.assertEqual(panel.snapshot, "")
                panel.preview.clicked.emit()
                self.assertNotEqual(panel.snapshot, text)
                panel.save.clicked.emit()
                self.assertEqual(file.read_bytes(), text.encode())
                panel.start.clicked.emit()
                listener("frame", (1, None, "private", 0, 8, 12))
                self.assertEqual(service.listeners, [])
                self.assertIsNone(panel.session)
                self.assertFalse(panel.output.toPlainText())
                self.assertFalse(panel.copy.isEnabled())
                self.assertEqual(panel.server.currentIndex(), 0)
