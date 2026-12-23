import unittest

from tools.spatial.replay_gate import Frame, ReplayGate


class ReplayGateTests(unittest.TestCase):
    def setUp(self):
        self.gate = ReplayGate(100)
        self.gate.reset(1)
        self.a = Frame(1, 1, 10)
        self.gate.submit(self.a)

    def test_queue_and_reuse(self):
        self.assertEqual(self.gate.complete(self.a, 12, reliable=True), "待校验")
        self.assertEqual(self.gate.check(109), "有效")
        self.assertEqual(self.gate.check(110), "过期")
        self.gate.complete(self.a, 111, reliable=True)
        self.assertEqual(self.gate.check(112), "过期")

    def test_timeout_late_success(self):
        self.assertEqual(self.gate.check(120), "过期")
        self.gate.complete(self.a, 125, reliable=True)
        self.assertEqual(self.gate.check(126), "过期")

    def test_scene_reuse(self):
        self.gate.reset(2)
        self.gate.submit(Frame(2, 1, 20))
        self.gate.complete(self.a, 30, reliable=True)
        self.assertEqual(self.gate.check(31), "等待结果")
        with self.assertRaises(ValueError):
            self.gate.reset(2)
        self.assertEqual(self.gate.check(32), "场景无效")

    def test_out_of_order(self):
        b = Frame(1, 2, 12)
        self.gate.submit(b)
        self.gate.complete(b, 14, reliable=True)
        self.gate.complete(self.a, 16, reliable=False)
        self.assertEqual(self.gate.check(18), "有效")
        self.assertEqual(self.gate.check(17), "时钟异常")
        self.assertNotEqual(self.gate.check(19), "有效")

    def test_old_or_duplicate_capture(self):
        for t in (9, 10):
            self.assertEqual(self.gate.submit(Frame(1, 2, t)), "采集顺序异常")
        self.gate.complete(self.a, 20, reliable=True)
        self.assertNotEqual(self.gate.check(21), "有效")

    def test_unreliable_and_future(self):
        self.gate.complete(self.a, 12, reliable=False)
        self.assertEqual(self.gate.check(15), "低可信")
        b = Frame(1, 2, 20)
        self.gate.submit(b)
        self.gate.complete(b, 50, reliable=True)
        self.assertEqual(self.gate.check(30), "时钟异常")
