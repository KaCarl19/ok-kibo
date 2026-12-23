from dataclasses import replace
from math import nextafter
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.patrol_mesh import apc_observer as observer
from src.kibo.patrol_mesh.apc_entry import Capture
from src.kibo.patrol_mesh.apc_flight import Hold


def sample(stamp):
    fix = Capture(2, stamp+.06, stamp, "xysg", (12., 12.), 1., True, False)
    return observer.Observation(fix, 90., "步行提示", False, .04)


class BoundFramesTests(TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.agent_info.return_value = dict(pid=20, session=3, started=100.)
        self.client.call.return_value = dict(session=3, exists=True, foreground=True, hwnd=10, width=40, height=30)
        self.client.frame.return_value = np.zeros((30, 40, 3), np.uint8)

    def make(self, times=(10., 10.1, 10.2, 10.3)):
        return observer.BoundFrames(self.client, 3, lambda: 3, wall=Mock(side_effect=times),
                                    clock=Mock(side_effect=times))

    def timed_frames(self, fetch: float, postcheck: float = 0.) -> observer.BoundFrames:
        """只模拟一次取帧和取后核验，不能从客户端耗时推断 WGC 初始化耗时。"""
        now = 0.

        def clock() -> float:
            return now

        def capture() -> np.ndarray:
            nonlocal now
            now += fetch
            return self.client.frame.return_value.copy()

        def window(command: str) -> dict[str, int | bool]:
            nonlocal now
            self.assertEqual(command, "window_info")
            if self.client.frame.called:
                now += postcheck
            return self.client.call.return_value

        self.client.frame.side_effect = capture
        self.client.call.side_effect = window
        self.enterContext(patch.object(observer.time, "perf_counter", clock))
        frames = observer.BoundFrames(self.client, 3, lambda: 3, wall=clock, clock=clock)
        return frames

    def test_first_frame_at_limit_is_returned_and_duplicate_copy_is_rejected(self) -> None:
        frames = self.timed_frames(.15)
        self.client.frame.assert_not_called()
        image, stamp, started, latency = frames.read()
        self.client.frame.assert_called_once_with()
        np.testing.assert_array_equal(image, self.client.frame.return_value)
        self.assertEqual((stamp, started, latency), (0., 0., .15))
        self.assertEqual(frames.timing_ms, (150, 0))
        with self.assertRaisesRegex(Hold, "重复"):
            frames.read()
        self.assertEqual(self.client.frame.call_count, 2)
        self.assertEqual(len(frames.fingerprints), 1)

    def test_first_slow_fetch_is_not_discarded_as_warmup(self) -> None:
        # 代理没有独立的初始化命令。丢弃慢帧再读会改变单次请求的语义。
        for delay, millis in ((.982, 982), (1.776, 1776), (nextafter(.15, 1.), 150)):
            with self.subTest(delay=delay):
                self.client.reset_mock()
                frames = self.timed_frames(delay)
                with self.assertRaisesRegex(Hold, "150 毫秒"):
                    frames.read()
                self.client.frame.assert_called_once_with()
                self.assertEqual(frames.timing_ms, (millis, 0))
                self.assertFalse(frames.fingerprints)

    def test_postcheck_counts_towards_same_frame_deadline(self) -> None:
        frames = self.timed_frames(.149, .002)
        with self.assertRaisesRegex(Hold, "150 毫秒"):
            frames.read()
        self.client.frame.assert_called_once_with()
        self.assertEqual(frames.timing_ms, (149, 2))
        self.assertFalse(frames.fingerprints)

    def test_unique_frames_and_clock(self):
        frames = self.make()
        self.assertAlmostEqual(frames.read()[3], .1)
        with self.assertRaisesRegex(Hold, "重复"):
            frames.read()
        for times in ((10., 10.2), (10., 9.9)):
            with self.assertRaisesRegex(Hold, "超时"):
                self.make(times).read()

    def test_window_changes_on_return(self):
        for field, value in (("foreground", False), ("width", 30), ("hwnd", 11), ("session", 5)):
            with self.subTest(field=field):
                frames = self.make()
                with patch.dict(self.client.call.return_value, {}):
                    def read():
                        self.client.call.return_value[field] = value
                        return np.zeros((30, 40, 3), np.uint8)
                    self.client.frame.side_effect = read
                    with self.assertRaises(Hold):
                        frames.read()
        self.client.call.assert_called_with("window_info")

    def test_quantized_stamp_keeps_its_epoch_and_uses_real_duration(self):
        def capture(wall, interval, coarse):
            frames = observer.BoundFrames(self.client, 3, lambda: 3,
                wall=Mock(side_effect=(10., 10.+wall)), clock=Mock(side_effect=(5., 5.+coarse)),
                interval_clock=Mock(side_effect=(300., 300.+interval)))
            return frames.read()
        _, stamp, monotonic_stamp, latency = capture(.0114, .0115, 0.)
        self.assertEqual((stamp, monotonic_stamp), (10., 5.))
        self.assertAlmostEqual(latency, .0115)
        self.assertAlmostEqual(capture(.148, .149, .15625)[3], .149)
        for elapsed in ((0., .01, 0.), (.01, 0., 0.), (.01, .01, -.001),
                        (.149, .151, .14), (.151, .149, .14), (.01, .011, .04),
                        (.01, .04, .02), (.1, float("nan"), .1)):
            with self.subTest(elapsed=elapsed), self.assertRaisesRegex(Hold, "时钟"):
                capture(*elapsed)

    def test_restart_or_resize(self):
        frames = self.make()
        with patch.dict(self.client.agent_info.return_value, started=102.), self.assertRaises(Hold):
            frames.read()
        self.client.frame.return_value = np.zeros((20, 40, 3), np.uint8)
        with self.assertRaisesRegex(Hold, "尺寸"):
            frames.read()


class MenuFrameTests(TestCase):
    def setUp(self):
        self.frame = np.zeros((64, 64, 3), np.uint8)
        self.frames = Mock(generation=7)
        self.frames.read.return_value = (self.frame, 10., 8., .04)
        self.frames.wall.return_value = 10.064
        self.position = SimpleNamespace(region="xysg", provisional=False, x=10., y=12., score=.77)
        self.tracker = Mock(confirmed_fix=self.position, confirmed_fix_time=8., provisional=False)
        self.tracker.step.return_value = (self.position, None, None)
        with patch.object(observer, "load_template"), patch.object(observer.locator, "Tracker",
                                                                   return_value=self.tracker):
            self.locator = observer.FrameLocator(self.frames, None, Mock())
        self.locator.bounds = (0, 0, 62, 62)

    def test_temporary_local_peak_still_searches_all_maps(self):
        self.tracker.provisional = True
        self.tracker.search_region = "fls"
        self.tracker.matchable = True
        self.tracker.search_due.return_value = True
        self.tracker.verify_search.return_value = self.position
        self.assertIsNone(self.locator.read(warming=True))
        args = self.tracker.matcher.global_search.call_args
        self.assertIsNone(args.args[2])
        self.assertEqual(args.args[1], observer.locator.SCALES)
        self.assertIs(args.kwargs["clean"], self.tracker.prepared_clean)
        self.assertIsNone(self.tracker.verify_search.call_args.args[-1])
        self.tracker.provisional = False
        self.tracker.confirmed_fix_time = 7.99
        self.assertIsNone(self.locator.read(warming=True))
        self.tracker.confirmed_fix_time = 8.
        self.assertEqual(self.locator.read(warming=True), "xysg")
        self.tracker.matcher.global_search.assert_called_once()

    def test_cold_start_late_result_and_window_change_stop(self):
        self.frames.clock.side_effect = (8., 8., 32.01)
        with self.assertRaises(Hold):
            self.locator.acquire()
        self.frames.clock.side_effect = (8., 8., 8.5)
        self.frames.guard.side_effect = Hold("窗口变化")
        with self.assertRaisesRegex(Hold, "窗口"):
            self.locator.acquire()

    def test_frame_locator_keeps_unsigned_marker_out_of_navigation(self):
        frame = np.zeros((290, 310, 3), np.uint8)
        frame[138:153,150:157] = (0, 200, 255)
        self.frames.read.return_value = (frame, 10., 8., .04)
        self.locator.bounds = (0, 0, 310, 290)
        with self.assertRaisesRegex(Hold,"朝向"):
            self.locator.menu_frame()
        with patch.object(observer, "load_template"), patch.object(observer.locator,"Tracker",
                                                                   return_value=self.tracker):
            reader = observer.FrameLocator(self.frames, None, Mock(), stationary_menu=True)
            reader.bounds = self.locator.bounds
        with patch.object(observer,"pose",return_value=(False,"步行提示")), \
             patch.object(observer,"detect_location",return_value=(False,None)):
            item = reader.read()
        self.assertIsNone(item.heading)
        self.assertIsNotNone(item.stationary_marker)
        self.assertEqual(reader.menu_frame()[2].xy, item.fix.xy)
        self.frames.read.return_value = (np.roll(frame,1,axis=0),10.,8.,.04)
        with self.assertRaisesRegex(Hold,"变化"):
            reader.menu_frame()

    @patch.object(observer, "estimate_heading", return_value=12.)
    def test_one_frame_preserves_wall_and_monotonic_clocks_without_pose(self, _):
        frame, stamp, fix = self.locator.menu_frame()
        self.assertIs(frame, self.frame)
        self.assertEqual((stamp, fix.frame, fix.received, fix.generation), (8., 10., 10.064, 7))
        self.assertTrue(fix.valid)
        self.assertIsNone(fix.mounted)
        self.frames.read.assert_called_once_with()
        self.locator.recognize.assert_not_called()
        with patch.object(observer, "pose", return_value=(False, "步行提示")), \
                patch.object(observer, "detect_location", return_value=(False, None)):
            result = self.locator.read()
        self.assertEqual(result.fix, replace(fix, mounted=False))
        self.assertEqual(result.label, "步行提示")
        self.assertEqual(result.heading, 12.)

    @patch.object(observer, "estimate_heading", return_value=12.)
    def test_fresh_observation_rejects_provisional_late_or_previous_position(self, _):
        for key, bad in (("confirmed_fix_time", 7.99), ("provisional", True), ("confirmed_fix", None)):
            with patch.object(self.tracker, key, bad), self.assertRaises(Hold):
                self.locator.menu_frame()
        self.frames.wall.return_value = 10.151
        with self.assertRaises(Hold):
            self.locator.menu_frame()


class EvidenceTests(TestCase):
    def setUp(self):
        mesh = SimpleNamespace(world=lambda *args: args, hits=lambda *args: [(10., 0)])
        self.terrain = SimpleNamespace(region="xysg", scale=1., mesh=mesh)
        self.evidence = observer.Evidence(self.terrain, lambda: False)

    def test_ambiguous_hud_does_not_vote(self):
        for index in range(13):
            stamp = 10.+index*.25
            observation = sample(stamp)
            if index < 5:
                observation = replace(observation, label=None, fix=replace(observation.fix, mounted=None))
            ready = self.evidence.add(observation, stamp+.08, stamp)
            self.assertEqual(ready, index == 12)
        result = self.evidence.finish(13.1)
        self.assertEqual((result["votes"], result["continuous_frames"]), (8, 13))
        self.assertFalse(result["executable"] or result["grounded"] or result["scanned"])

    def test_duplicate_time_mount_switch_and_heading_loss(self):
        self.evidence.add(sample(10.), 10.1, 10.)
        for observation in (sample(10.), replace(sample(10.2), heading=None), replace(sample(10.2), label="起飞提示"),
                            replace(sample(10.2), fix=replace(sample(10.2).fix, mounted=True))):
            with self.assertRaises(Hold):
                self.evidence.add(observation, 10.3, 10.2)
        self.assertEqual(self.evidence.votes, 1)

    def test_unsigned_marker_only_confirms_stationary_on_foot(self):
        mini = np.zeros((290, 310, 3), np.uint8)
        mini[138:153,150:157] = (0, 200, 255)
        self.assertIsNone(observer.estimate_heading(mini))
        witness = observer.StationaryMarker()
        witness.check(mini, None)
        witness.check(mini.copy(), None)
        first = replace(sample(10.), heading=None, stationary_marker=witness.digest)
        with self.assertRaises(Hold):
            self.evidence.add(first, 10.1, 10.)
        evidence = observer.Evidence(self.terrain, lambda: False, marker=witness)
        for bad in (replace(first, stationary_marker=None), replace(first, special=True),
                    replace(first, label=None), replace(first, fix=replace(first.fix, mounted=True)),
                    replace(first, heading=120.), sample(10.)):
            with self.assertRaises(Hold):
                evidence.add(bad, 10.1, 10.)
        for index in range(13):
            stamp = 10.+index*.25
            item = replace(sample(stamp), heading=None, stationary_marker=witness.digest)
            self.assertEqual(evidence.add(item, stamp+.1, stamp), index==12)
        result = evidence.finish(13.1)
        self.assertFalse(result["grounded"] or result["executable"] or result["scanned"])
        with self.assertRaises(Hold):
            witness.check(mini, 0.)
        with self.assertRaises(Hold):
            witness.check(np.roll(mini, 1, axis=1), None)

    def test_reject_absence_round_clipped_split_or_changed_direction(self):
        for box in ((), ((0,0,9,9),), ((149,141,158,150),), ((151,131,156,146),),
                    ((149,138,152,152), (154,138,157,152)), ((147,145,159,146),)):
            frame = np.zeros((290, 310, 3), np.uint8)
            for x1,y1,x2,y2 in box:
                frame[y1:y2,x1:x2] = (0, 200, 255)
            with self.subTest(box=box), self.assertRaises(Hold):
                observer.StationaryMarker().check(frame, None)
        marker = observer.StationaryMarker()
        marker.check(None, 358.)
        marker.check(None, 2.)
        for heading in (2.01, 178., True, -1., float("nan")):
            with self.assertRaises(Hold):
                marker.check(None, heading)
        frame[138:153,150:157] = (0, 200, 255)
        with self.assertRaises(Hold):
            marker.check(frame, None)

    def test_planner_cannot_swallow_observation_error(self):
        now = [10.]
        frames = SimpleNamespace(wall=lambda: now[0]+.1, clock=lambda: now[0], changed=lambda: False)
        reader = SimpleNamespace(frames=frames, read=Mock(side_effect=[sample(10.+index*.25) for index in range(13)]
                                                         + [Hold("窗口丢失")]))

        def simulate(terrain, prepared, catalog, origin, check):
            now[0] += .3
            with self.assertRaises(Hold):
                check()
            return Mock()

        with patch.object(observer.nearby_patrol, "diagnose", simulate), self.assertRaisesRegex(Hold, "窗口丢失"):
            observer.observe(reader, self.terrain, None, None, sleep=lambda _: now.__setitem__(0, now[0]+.25))
