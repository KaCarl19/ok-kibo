import json
import time
import unittest
from threading import Event
from unittest.mock import patch

from src.kibo.beta_upload import Sharing, post


class AutoTests(unittest.TestCase):
    def outcome(self, batch):
        for _ in range(150):
            response = batch.poll()
            if response:
                return response
            time.sleep(.01)
        self.fail("等待回执超时")

    def test_retry_once_then_drop_and_dont_replay(self):
        sent = []
        def fake(body, stopped):
            sent.append(body)
            return False
        batch = Sharing("v1.0.9-beta.4", "国服", "1080p", fake)
        self.assertFalse(batch.send())
        batch.stats.observe(1, "fls", True)
        self.assertTrue(batch.send())
        self.assertIn("重试", self.outcome(batch))
        self.assertTrue(batch.send())
        self.assertIn("放弃", self.outcome(batch))
        self.assertFalse(batch.send())
        self.assertEqual(sent[0], sent[1])
        self.assertEqual(set(json.loads(sent[0])), {"id","report"})
        batch.close()
        self.assertFalse(batch.send())
        self.assertIsNone(batch.stats)

    def test_disable_during_connect_and_do_not_redirect(self):
        with patch("src.kibo.beta_upload.HTTPSConnection") as factory:
            connection = factory.return_value
            stopped = Event()
            connection.connect.side_effect = stopped.set
            self.assertFalse(post(b"{}", stopped))
            connection.request.assert_not_called()
            connection.connect.side_effect = None
            connection.getresponse.return_value.__enter__.return_value.status = 307
            self.assertFalse(post(b"{}", Event()))
            connection.request.assert_called_once()
            self.assertEqual(connection.request.call_args.args, ("POST", "/v1/map"))

    def test_no_preconsent_events_or_duplicate_sending(self):
        import os
        from types import SimpleNamespace
        from PySide6.QtWidgets import QApplication
        from src.ui.FeedbackPanel import FeedbackPanel
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
        panel = FeedbackPanel("v1.0.9-beta.4", SimpleNamespace(listeners=[]))
        panel.toggle()
        panel.receive("frame",(1,SimpleNamespace(region="fls"),"已定位"))
        self.assertIsNone(panel.sharing)
        panel.auto.clicked.emit()
        self.assertTrue(panel.schedule.isActive())
        sent = []
        panel.sharing.transport = lambda body, stopped: sent.append(body) is None
        panel.upload()
        self.assertFalse(sent)
        panel.receive("frame",(1,SimpleNamespace(region="xysg"),"已定位"))
        panel.upload()
        panel.upload()
        self.assertIn("确认", self.outcome(panel.sharing))
        self.assertEqual(len(sent),1)
        self.assertEqual(list(json.loads(sent[0])["report"]["区域统计"]), ["新芽山谷"])
        panel.auto.clicked.emit()
        self.assertIsNone(panel.sharing)
        self.assertFalse(panel.schedule.isActive())
        panel.end()
        panel.deleteLater()
