import unittest

from tools.spatial.replay_gate import Frame, PublishedGate


class PublishedGateTests(unittest.TestCase):
    def setUp(self):
        self.gate = PublishedGate(100)
        self.gate.reset(1)
        self.a = Frame(1, 1, 10)
        self.b = Frame(1, 2, 30)
        self.gate.submit(self.a)
        self.gate.complete(self.a, 20, reliable=True)
        self.gate.submit(self.b)
        self.assertEqual(self.gate.check(31), "有效")

    def test_low_confidence_cannot_be_undone_by_duplicate(self):
        self.gate.complete(self.b, 32, reliable=False)
        self.gate.complete(self.b, 33, reliable=True)
        self.assertEqual(self.gate.check(34), "低可信")
        self.gate.submit(Frame(1, 3, 35))
        self.assertEqual(self.gate.check(36), "等待结果")

    def test_late_callback_neither_revokes_nor_refreshes(self):
        self.gate.complete(self.a, 39, reliable=False)
        self.assertEqual(self.gate.check(40), "有效")
        self.gate.complete(self.a, 90, reliable=True)
        self.assertEqual(self.gate.check(110), "过期")
        self.gate.complete(self.b, 111, reliable=True)
        self.assertEqual(self.gate.check(112), "有效")

    def test_reset_and_delayed_old_scene(self):
        self.gate.reset(2)
        self.gate.submit(Frame(2, 2, 40))
        self.gate.complete(self.b, 42, reliable=True)
        self.assertEqual(self.gate.check(43), "等待结果")

    def test_bad_clock_invalidates_both(self):
        self.assertEqual(self.gate.check(29), "时钟异常")
        self.gate.complete(self.b, 40, reliable=True)
        self.assertNotEqual(self.gate.check(41), "有效")

    def test_future_completion_before_poll(self):
        self.gate.complete(self.b, 80, reliable=True)
        self.gate.submit(Frame(1, 3, 50))
        self.assertEqual(self.gate.check(55), "时钟异常")
        self.assertNotEqual(self.gate.check(81), "有效")
