import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from src.kibo.run_recorder import RunRecorder


class RunRecorderTest(unittest.TestCase):
    def test_frames_and_events(self):
        t = [0.0]
        with tempfile.TemporaryDirectory() as d:
            rec = RunRecorder(d, interval=1.0, width=320, clock=lambda: t[0])
            s = SimpleNamespace(located=True, region="xysg", x=10.04, y=20, heading=None, mounted=True)
            frame = np.zeros((720, 1280, 3), np.uint8)
            self.assertTrue(rec.tick(s, frame, target=3))
            t[0] = .5
            self.assertFalse(rec.tick(s, frame))
            rec.event("受阻")
            t[0] = 1.2
            self.assertTrue(rec.tick(s, frame))
            rec.close()
            rows = [json.loads(l) for l in (rec.folder / "log.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r.get("frame") for r in rows], [0, None, 1])
            self.assertEqual(rows[0]["target"], 3)
            self.assertEqual(rows[1]["event"], "受阻")
            self.assertEqual(len(list((rec.folder / "frames").glob("*.jpg"))), 2)

    def test_listener_gets_every_saved_row_with_its_time(self):
        with tempfile.TemporaryDirectory() as d:
            rec, heard = RunRecorder(d, clock=lambda: 2.), []
            rec.start, rec.listen = 0., heard.append
            rec.flight(x=1.)
            rec.event("受阻")
            rec.close()
            rec.flight(x=2.)                                # 关了以后没写进去的，也不说给别人听
            rows = [json.loads(line) for line in (rec.folder / "log.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows, heard)
        self.assertEqual([2., 2.], [row["t"] for row in heard])

    def test_broken_listener_is_dropped_and_the_log_goes_on(self):
        with tempfile.TemporaryDirectory() as d:
            rec, calls = RunRecorder(d), []

            def broken(row):
                calls.append(row)
                raise ValueError("坏了")
            rec.listen = broken
            with self.assertLogs("src.kibo.run_recorder", "WARNING"):
                rec.event("甲")
            rec.event("乙")
            rec.close()
            self.assertEqual(2, len((rec.folder / "log.jsonl").read_text(encoding="utf-8").splitlines()))
        self.assertEqual(1, len(calls))


if __name__ == "__main__":
    unittest.main()
