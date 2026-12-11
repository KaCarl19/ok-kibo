"""网络卡顿暂停（主人 2026-12-11：左下角延迟）。纯逻辑。"""
import sys, unittest
from pathlib import Path
from unittest import mock
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.kibo.route import parse_latency  # noqa: E402


class LatencyParseTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_latency("206ms UID:10000000000"), 206)
        self.assertEqual(parse_latency("965 ms"), 965)
        self.assertEqual(parse_latency("ıl --ms UID"), float("inf"))
        self.assertIsNone(parse_latency("UID:10000000000"))


class LagGuardTest(unittest.TestCase):
    def setUp(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        patcher = mock.patch.object(KiboRouteTask, "executor", new_callable=mock.PropertyMock, return_value=Mock())
        patcher.start()
        self.addCleanup(patcher.stop)

    def task(self, readings):
        from src.tasks.KiboRouteTask import KiboRouteTask
        t = KiboRouteTask.__new__(KiboRouteTask)
        t._lag_read = Mock(side_effect=list(readings))
        t._child = Mock()
        t.log_info = Mock()
        t._refresh_paused = 0.
        return t

    def test_pauses_after_two_bad_readings_and_resumes(self):
        t = self.task([965, float("inf"), 900, 300, 250])
        clock = [100.]
        with mock.patch("src.tasks.KiboRouteTask.time") as tm:
            tm.monotonic.side_effect = lambda: clock[0]
            tm.sleep.side_effect = lambda s: clock.__setitem__(0, clock[0] + s)
            self.assertFalse(t._lag_guard())          # 第一次高延迟只记一次
            clock[0] += 2.1
            self.assertTrue(t._lag_guard())           # 第二次：暂停，等到连续两次 <500ms
        t._child.call.assert_called_with("release_all")
        self.assertAlmostEqual(t._refresh_paused, 3.)
        self.assertFalse(t._holding)

    def test_normal_latency_does_nothing(self):
        t = self.task([206, 210])
        with mock.patch("src.tasks.KiboRouteTask.time") as tm:
            tm.monotonic.return_value = 100.
            self.assertFalse(t._lag_guard())
        t._child.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
