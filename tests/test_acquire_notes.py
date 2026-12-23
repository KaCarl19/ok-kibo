"""原生试算的诊断不参与定位。只使用合成帧和可控时钟。"""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.patrol_mesh import apc_observer as observer
from src.kibo.patrol_mesh.apc_flight import Hold


class AcquireNotesTest(TestCase):
    def setUp(self):
        self.elapsed = 0.
        self.fix = observer.locator.Fix("xysg", 402., 551., 1.74, .55, .09)
        self.frame = np.zeros((54, 60, 3), np.uint8)
        self.frames = Mock()
        self.frames.clock.side_effect = lambda: self.elapsed
        self.frames.read.side_effect = lambda: (self.frame, 1., self.elapsed, .02)
        self.tracker = Mock(matchable=True, provisional=False, loss_reason=None)
        self.tracker.step.return_value = (None, None, None)
        self.tracker.search_due.return_value = True
        self.tracker.matcher.global_search.return_value = self.fix
        self.tracker.verify_search.return_value = None
        with patch.object(observer, "load_template"), patch.object(
                observer.locator, "Tracker", return_value=self.tracker):
            self.reader = observer.FrameLocator(self.frames, None, None, stationary_menu=True)
        self.reader.bounds = (0, 0, 60, 54)
        self.notes = []
        self.sleep = self.enterContext(patch.object(observer.time, "sleep", self.advance))

    def advance(self, delay):
        self.assertEqual(delay, .12)
        self.elapsed += delay

    def reason(self, *, timeout=.34, progress=True):
        self.elapsed = 0.
        self.notes.clear()
        with self.assertRaises(Hold) as stopped:
            self.reader.acquire(timeout, progress=self.notes.append if progress else None)
        self.assertIsNone(self.reader._notes)
        return str(stopped.exception)

    def test_visibility_requires_current_tracker_evidence(self):
        self.tracker.matchable = False
        for loss, word in (("圆环不可见", "圆环"), ("雾区过大", "雾区"),
                           ("可用面积不足", "遮挡"), ("无画面", "游戏画面"),
                           ("未知原因", "待重复确认")):
            with self.subTest(loss=loss):
                self.tracker.loss_reason = loss
                self.assertIn(word, self.reason())
                self.assertEqual(len(self.notes), 1)
                self.assertIn(word, self.notes[0])
        self.tracker.matcher.global_search.assert_not_called()

    def test_fresh_vote_only_and_threshold_boundaries(self):
        for score, gap, hint in ((.51999, .12, "偏低"), (.52, .05499, "相似"),
                                 (.52, .055, "待重复确认"), (.57, .15, "待重复确认")):
            with self.subTest(score=score, gap=gap):
                self.tracker.matcher.global_search.return_value = replace(self.fix, score=score, margin=gap)
                self.assertIn(hint, self.reason())
                self.assertEqual(len(self.notes), 1)
                self.assertNotIn("xysg", self.notes[0])
                self.assertNotIn("402", self.notes[0])
        self.assertEqual(self.tracker.matcher.global_search.call_count, 12)
        self.assertEqual(self.tracker.verify_search.call_count, 12)

    def test_invalid_or_nonfinal_vote_has_no_invented_reason(self):
        fix = replace(self.fix, score=.2)
        for candidate in (None, object(), replace(fix, score=float("nan")),
                          replace(fix, provisional=True), replace(fix, pair_only=True),
                          replace(fix, margin=None), replace(fix, margin=-1.), replace(fix, score=True)):
            self.tracker.matcher.global_search.return_value = candidate
            self.assertIn("待重复确认", self.reason())

    def test_recovery_removes_old_obstruction_and_does_not_reuse_votes(self):
        self.tracker.matchable = False
        self.tracker.loss_reason = "圆环不可见"
        self.tracker.search_due.return_value = False
        def wake(delay):
            self.advance(delay)
            self.tracker.matchable = True
        with patch.object(observer.time, "sleep", wake):
            self.assertIn("待重复确认", self.reason())
        self.assertEqual(len(self.notes), 2)
        self.assertIn("圆环", self.notes[0])
        self.assertNotIn("圆环", self.notes[1])
        self.assertIn("待重复确认", self.reason())
        self.tracker.matcher.global_search.assert_not_called()

    def test_timing_and_calls_match_without_diagnostics(self):
        self.tracker.matcher.global_search.return_value = replace(self.fix, score=.5)
        results = []
        for progress in (False, True):
            self.tracker.reset_mock()
            self.frames.reset_mock()
            result = self.reason(timeout=24., progress=progress)
            self.assertGreaterEqual(self.elapsed, 24.)
            results.append((self.elapsed, self.frames.read.call_count, self.frames.clock.call_count,
                            self.tracker.verify_search.call_count))
            if progress:
                self.assertIn("偏低", result)
            else:
                self.assertEqual(result, "未能独立定位")
                self.assertFalse(self.notes)
        self.assertEqual(results[0], results[1])

    def test_incomplete_visibility_and_broken_vote_diagnostic_cannot_stop_the_search(self):
        self.tracker.matchable = False
        del self.tracker.loss_reason
        self.assertIn("待重复确认", self.reason())
        self.assertNotIn("候选", self.notes[0])
        self.tracker.matchable = True
        with patch.object(observer._SearchNotes, "searched", side_effect=RuntimeError("仅模拟")):
            self.assertIn("待重复确认", self.reason())
        self.assertEqual(self.tracker.verify_search.call_count, 3)
        self.assertNotIn("仅模拟", self.notes[0])

    def test_observer_failure_never_changes_a_confirmed_read(self):
        def verify(vote, crop, current, captured, region):
            if current == 0:
                return None
            self.tracker.confirmed_fix = self.fix
            self.tracker.confirmed_fix_time = current
            return self.fix
        self.tracker.verify_search.side_effect = verify
        broken = Mock(side_effect=RuntimeError("窗口已关"))
        self.assertEqual(self.reader.acquire(progress=broken), "xysg")
        broken.assert_called_once()
        self.assertEqual(self.frames.read.call_count, 2)
        self.frames.guard.assert_called_once()
        self.assertIsNone(self.reader._notes)

    def test_original_failures_pass_through(self):
        self.frames.read.side_effect = Hold("原生取帧连接已变化")
        self.assertEqual(self.reason(), "原生取帧连接已变化")
        self.assertFalse(self.notes)
        self.frames.read.assert_called_once()
