"""跑图记录的编号是北京时间，日志写的是这台电脑自己的时间：在哪个时区都要对得上。"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.kibo.route import transfer_timing
from src.kibo.run_stats import Attempt

BEIJING = timezone(timedelta(hours=8))


class TransferTimingTests(unittest.TestCase):
    def timing(self, zone, off=0.):
        """北京 12-23 00:30 开跑，第 5 秒进第一段，第 36 秒骑上。日志按 zone 那个时区写。"""
        run = Attempt("20261223_003000", 1, 9, "xysg", 12, 5., 60., samples=[{"t": 36., "mounted": True}])
        start = datetime(2026, 12, 23, 0, 30, tzinfo=BEIJING)

        def line(seconds, text):
            return f"{(start + timedelta(seconds=seconds + off)).astimezone(zone):%Y-%m-%d %H:%M:%S},000 INFO {text}\n"
        with TemporaryDirectory() as folder:
            log = Path(folder, "ok-script.log")
            log.write_text(line(5, "第 1/9 段：full-xysg-01.json，12 个点") + line(10, "传送加载中")
                           + line(40, "进度 第 1/9 段 · 点 1/12"), encoding="utf-8")
            return transfer_timing(log, [run], zone)

    def test_any_time_zone(self):
        for hours in (8, -10, 0, 9, 5.5, -5):
            with self.subTest(hours):
                self.assertEqual((31., 1), self.timing(timezone(timedelta(hours=hours))))
        self.assertEqual((31., 1), self.timing(None), "不说时区，就是这台电脑自己的")

    def test_another_run_is_not_mistaken_for_this_one(self):
        self.assertEqual((28., 0), self.timing(timezone.utc, off=3600))


if __name__ == "__main__":
    unittest.main()
