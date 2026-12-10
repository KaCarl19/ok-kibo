import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from src.kibo.camera_check import Horizon
from src.kibo.route import Navigator, PitchDriftWatchdog, Route, Waypoint
from src.kibo.route_sim import SimWorld
from src.tasks.KiboRouteTask import (
    KiboRouteTask, LEVEL_INTERVAL, LEVEL_PULSE, _level_repeat_metrics, _level_sides,
)


class LevelCameraTests(unittest.TestCase):
    def level(self, frames, pulse, up=101):
        task = Mock()
        task.config = {LEVEL_PULSE: pulse, LEVEL_INTERVAL: 8, "视角放平(像素)": up}
        task._holding = True
        task.next_frame.side_effect = frames
        with patch("src.kibo.camera_check.horizon", return_value=Horizon(.05, 1.)), \
                patch("src.kibo.camera_check.yaw_offset", return_value=None):
            KiboRouteTask._level_camera(task)
        deltas = [c.kwargs["dy"] for c in task._child.call.call_args_list]
        self.assertTrue(all(c.args == ("move_relative",) and c.kwargs["dx"] == 0
                            for c in task._child.call.call_args_list))
        self.assertEqual(task._hold_forward.call_args_list, [call(False), call(True)])
        self.assertEqual(task.sleep.call_args_list, [call(.008)] * len(deltas) + [call(.18)])
        self.assertTrue(task._camera_leveled)
        telemetry = task._recorder.flight.call_args.kwargs
        self.assertGreaterEqual(telemetry["level_elapsed_s"], 0.)
        return deltas, telemetry

    def test_two_consecutive_quiet_pairs_ignore_center_and_hud(self):
        frames = []
        # 两侧静止、中间和 HUD 在变：至少压满 2000 像素后才提前停（Claude 2026-12-10）
        for i, value in enumerate([0, 1, 2, 3, 255]):
            frame = np.full((100, 200, 3), value, np.uint8)
            frame[:, 70:130] = i*40
            frame[:15] = frame[75:] = i*40
            frames.append(frame)
        deltas, row = self.level(frames, 100)
        self.assertEqual(deltas, [100]*20 + [-100, -1])
        self.assertEqual(row["level_down_px"], 2000)
        self.assertTrue(row["level_limit_detected"])

    def test_moving_or_missing_frames_stop_at_exact_cap(self):
        for missing in (False, True):
            with self.subTest(missing=missing):
                frames = [None if missing else np.full((20, 40, 3), i*15, np.uint8)
                          for i in range(13)]
                deltas, row = self.level(frames, 31)
                self.assertEqual(deltas, [31]*100 + [20] + [-31]*3 + [-8])
                self.assertEqual(row["level_down_px"], 3120)
                self.assertFalse(row["level_limit_detected"])

    def test_zero_up_sends_no_inputs(self):
        task = Mock()
        task.config = {"视角放平(像素)": 0, LEVEL_PULSE: 24}
        KiboRouteTask._level_camera(task)
        task._child.call.assert_not_called()
        task._hold_forward.assert_not_called()
        self.assertFalse(task._camera_leveled)

    def test_repeatability_records_only_sides_and_alternates(self):
        task = Mock()
        task.config = {"视角放平(像素)": 1100}
        sample = replace(SimWorld().state(), mounted=True)
        frame = np.zeros((100, 200, 3), np.uint8)
        frame[40:] = 128
        task._level_camera.return_value = frame
        with TemporaryDirectory() as tmp, patch("src.tasks.KiboRouteTask.Path", return_value=Path(tmp)):
            KiboRouteTask._level_repeat_test(task, lambda: sample)
            files = list(Path(tmp).glob("*/*.png"))
            self.assertEqual(len(files), 12)
            for path in files:
                saved = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
                np.testing.assert_array_equal(saved, _level_sides(frame))
                self.assertEqual(saved.shape, (60, 100))
        task._hold_forward.assert_called_once_with(False)
        self.assertEqual(task._level_camera.call_args_list, [call(legacy=True), call(legacy=False)]*6)
        self.assertTrue(all("15 对" in c.args[0] for c in task.log_info.call_args_list[:2]))
        shifted = np.roll(frame, 5, axis=0)
        difference, shift = _level_repeat_metrics([_level_sides(frame), _level_sides(shifted)])
        self.assertAlmostEqual(difference, 128*5/60)
        self.assertEqual(shift, 5)


class PitchWatchTests(unittest.TestCase):
    def test_threshold_interrupt_pending_and_cooldown(self):
        watch = PitchDriftWatchdog()
        for t in range(6):
            self.assertIsNone(watch.update(t, 9.4, 10., True))
        for t in range(6, 10):
            self.assertIsNone(watch.update(t, 9., 10., True))
        self.assertEqual(watch.update(10, 9., 10., True), "pending")
        self.assertIsNone(watch.update(11, 9., 10., False))
        for t in range(12, 16):
            self.assertIsNone(watch.update(t, 9., 10., True))
        self.assertEqual(watch.update(16, 9., 10., True), "pending")
        self.assertEqual(watch.update(17, 9., 10., True), "level")
        for t in range(18, 47):
            self.assertIsNone(watch.update(t, 9., 10., True))

    def test_navigation_triggers_next_tick_only_on_clean_unobstructed_flight(self):
        for mode in ("直飞", "关闭", "未按前进", "转向", "爬升", "定位中断", "定位低分", "有墙", "正常速度"):
            with self.subTest(mode=mode):
                world = SimWorld()
                world.mounted = True
                levels, alerts = [], []
                def sleep(dt):
                    if world.holding:
                        speed = 8 if world.time < 8 or mode == "正常速度" else 7
                        world.y -= dt * speed
                    world.time += dt

                def state():
                    sample = world.state()
                    if mode == "定位低分":
                        return replace(sample, score=.4)
                    return replace(sample, fix=False) if mode == "定位中断" and int(world.time) % 3 == 2 else sample

                def tick(_):
                    if mode == "爬升":
                        nav.climb_grace = world.time + 1

                nav = Navigator(state, lambda _: None, world.forward, self.fail, sleep,
                                lambda: world.time, lambda m: alerts.append((world.time, m)),
                                tick=.25, takeoff=0., climb=sleep, on_tick=tick, avoidance=False,
                                straight_controls=lambda: mode != "转向",
                                wall_sample=lambda *args: mode == "有墙",
                                pitch_relevel=None if mode == "关闭" else lambda: levels.append(world.time))
                nav.forward_held = lambda: world.holding and mode != "未按前进"
                nav.walk(Route("直飞", "模拟", [Waypoint(0, -300)]), teleported=True,
                         visit=lambda _: world.time >= 20)
                suspects = [t for t, msg in alerts if msg == "怀疑视角漂移，重新放平"]
                if mode == "直飞":
                    self.assertEqual(len(levels), 1)
                    self.assertEqual(levels, [suspects[0] + nav.tick])
                    self.assertGreaterEqual(suspects[0], 12.)
                else:
                    self.assertEqual((levels, suspects), ([], []))
                if mode == "关闭":
                    self.assertIsNone(nav.vmg)
