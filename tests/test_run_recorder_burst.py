import json
import unittest
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from src.kibo.run_recorder import RunRecorder


class BurstTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 100.
        self.rec = RunRecorder(tmp.name, interval=100, clock=lambda: self.now)
        self.addCleanup(self.rec.close)
        self.frame = np.zeros((36, 64, 3), np.uint8)
        self.sample = SimpleNamespace(located=True, x=1.25, y=2, region="test")

    def feed(self, t):
        self.now = 100 + t
        self.rec.tick(self.sample, self.frame)
        self.rec._jobs.join()

    def indices(self):
        lines = (self.rec.folder / "log.jsonl").read_text(encoding="utf8").splitlines()
        return [json.loads(line) for line in lines if "probe_burst" in line]

    def test_capacity_and_expiry(self):
        for i in range(32):
            self.feed(i * .10001)
        self.assertEqual(len(self.rec._burst), 30)
        self.now += 2.95
        self.rec.save_probe_burst(1)
        self.now += .1
        self.rec.save_probe_burst(2)
        self.rec.close()
        self.assertEqual([len(r["frames"]) for r in self.indices()], [1, 0])

    def test_close_wakes_the_idle_consumer(self):
        """故意让下一次轮询来得很晚，空闲收工不用等这一拍。"""
        from src.kibo import run_recorder
        waiting, queue = Event(), self.rec._jobs
        get = queue.get

        def slow(**kwargs):
            if self.rec._burst:
                waiting.set()
                return get(timeout=2)
            return get(**kwargs)

        with patch.object(queue, "get", slow), patch.object(run_recorder, "_CLOSE_SECONDS", .5):
            self.feed(0)
            self.assertTrue(waiting.wait(2))
            self.rec.close()
            self.assertFalse(self.rec._worker.is_alive())
            self.assertEqual(0, queue.unfinished_tasks)
            self.assertTrue(self.rec._log.closed)

    def test_index_and_images(self):
        self.frame = np.full((1080, 1920, 3), 80, np.uint8)
        self.feed(0)
        self.feed(.05)
        self.sample.x = 7
        self.feed(.125)
        self.rec.save_probe_burst(7)
        self.rec.close()
        row, = self.indices()
        self.assertEqual(row["probe_burst"], "probe_0007_burst")
        a, b = row["frames"]
        self.assertEqual(a, dict(file="0000.jpg", t=0., x=1.25, y=2, located=True, region="test"))
        self.assertEqual((b["t"], b["x"]), (.125, 7))
        for item in (a, b):
            path = self.rec.folder / row["probe_burst"] / item["file"]
            self.assertEqual(cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), 1).shape, (720,1280,3))

    def test_disabled_and_closed(self):
        self.rec.save_probe_burst(1)
        self.rec.close()
        self.assertFalse(self.rec.tick(self.sample, self.frame))
        self.rec.save_probe_burst(2)
        self.assertIsNone(self.rec._worker)
        self.assertFalse(self.indices())

    def test_failure_isolated(self):
        self.feed(0)
        with self.assertLogs("src.kibo.run_recorder", level="WARNING"):
            with patch("pathlib.Path.write_bytes", side_effect=OSError):
                self.rec.save_probe_burst(1)
                self.rec._jobs.join()
            with patch("src.kibo.run_recorder._burst_jpeg", side_effect=ValueError):
                self.feed(.2)
        self.rec.save_probe_burst(2)
        self.rec.close()
        self.assertEqual([r["probe_burst"] for r in self.indices()], ["probe_0002_burst"])
    def test_existing_capture_only_and_restore(self):
        import time
        from threading import RLock

        class Source:
            calls = 0

            def get_frame(source, busy_wait=0):
                source.calls += 1
                return self.frame

        source = Source()
        service = SimpleNamespace(_lock=RLock(), fix=self.sample, fix_at=time.time(),
                                  status="已定位")
        self.rec.attach_capture(service, source)
        for i in range(60):
            self.now = 100 + i / 20
            self.assertIs(source.get_frame(busy_wait=.25), self.frame)
            self.rec._jobs.join()
        service.fix_at -= 10
        self.now = 103
        source.get_frame()
        self.rec.save_probe_burst(3)
        self.rec.close()
        self.assertNotIn("get_frame", vars(source))
        self.assertEqual(source.calls, 61)
        frames = self.indices()[0]["frames"]
        self.assertEqual(len(frames), 30)
        self.assertEqual(frames[0]["x"], self.sample.x)
        self.assertFalse(frames[-1]["located"])
