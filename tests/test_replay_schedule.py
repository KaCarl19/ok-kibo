import unittest

from tools.spatial.replay_schedule import replay


class ReplayScheduleTests(unittest.TestCase):
    def test_busy_worker_starvation(self):
        current, published = replay([120]*4, 100, 50, 300)
        self.assertEqual(sum(current.values()), 10)
        self.assertEqual(sum(published.values()), 10)
        self.assertEqual(current["有效"], 0)
        self.assertEqual(published["有效"], 7)

    def test_capture_age_includes_queue(self):
        # 第二帧采于 100，120 开始，150 完成。年龄等于 50 时拒绝。
        for counts in replay([120, 30], 100, 50, 50):
            self.assertEqual(counts["有效"], 0)
        for counts in replay([120, 30], 100, 50, 51):
            self.assertEqual(counts["有效"], 1)

    def test_idle_and_phase(self):
        for counts in replay([10, 10], 100, 20, 50, 10):
            self.assertEqual(sum(counts.values()), 6)
            self.assertEqual(counts["有效"], 3)

    def test_invalid_inputs(self):
        for args in (([], 1, 1, 1), ([1], 0, 1, 1), ([1], 1, 2, 1, 2)):
            with self.assertRaises(ValueError):
                replay(*args)
