"""只在离屏 Qt 实例上模拟慢任务和过期回调。"""
import os
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QThread
from PySide6.QtWidgets import QApplication

from src.ui import worker_exit


class ExitTests(TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def test_late_completion_cannot_release_new_worker(self):
        from src.ui.PatrolTab import PatrolTab
        from src.ui.GatherPanel import GatherPanel
        page = Mock()
        worker = page.worker
        PatrolTab.progress(page, 1, "旧", "已完成")
        PatrolTab.finish(page, "预检完成")
        PatrolTab.release(page)
        GatherPanel.finished(page)
        page.status.setText.assert_not_called()
        self.assertIs(page.worker, worker)
        worker.deleteLater.assert_not_called()

    def test_stuck_job_outlives_window_and_is_released_once(self):
        started, finish = Event(), Event()

        class Slow(QThread):
            def run(self):
                started.set()
                finish.wait(3)

        worker = Slow(self.app)
        worker.cancel = Event()
        key = id(worker)
        worker.start()
        try:
            self.assertTrue(started.wait(1))
            with self.assertLogs(worker_exit.logger, level="WARNING"):
                self.assertFalse(worker_exit.stop_worker(worker, timeout_ms=1))
            self.assertTrue(worker.cancel.is_set())
            self.assertIsNone(worker.parent())
            self.assertIs(worker_exit._retired.get(key), worker)
            self.assertFalse(worker_exit.stop_worker(worker, timeout_ms=1))
        finally:
            finish.set()
            self.assertTrue(worker.wait(2000))
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(worker, QEvent.DeferredDelete)
        self.assertNotIn(key, worker_exit._retired)

    def test_detach_is_idempotent(self):
        worker = Mock()
        worker.isRunning.return_value = False
        page = SimpleNamespace(worker=worker)
        worker_exit.detach(page)
        worker_exit.detach(page)
        self.assertIsNone(page.worker)
        worker.cancel.set.assert_called_once()
        worker.deleteLater.assert_called_once()
        worker.wait.assert_not_called()
