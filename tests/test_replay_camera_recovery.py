import unittest

import cv2
import numpy as np
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo.camera_pitch import HALF_TAN, RATE
from src.kibo.route import Navigator, Route, Waypoint, FlightHeight
from src.kibo.route_sim import SimWorld
from src.tasks.KiboRouteTask import KiboRouteTask, _pitch_matches


class ReplayCameraRecovery(unittest.TestCase):
    def test_corner_aim_stays_inside_arrival_circle(self):
        corner, following = Waypoint(0, 0), Waypoint(-44, 0)
        route = Route("full-xysg-03", "xysg", [corner]*56, actions=[dict(key="up")])
        def aim(distance, radius=10, next_point=following):
            return Navigator._valley_corner_aim(route, corner, next_point, 0, distance, 1., radius, 0.)
        self.assertAlmostEqual(aim(15)%360, 360-np.degrees(np.arctan(5/15)))
        self.assertEqual(aim(19), 0.)
        self.assertEqual(aim(9), 0.)
        self.assertEqual(aim(8, 4), 0.)
        self.assertEqual(aim(15, next_point=Waypoint(44, 0)), 0.)
        route.waypoints.pop()
        self.assertEqual(aim(15), 0.)

    def test_referenced_pair_and_late_outlier(self):
        for readings, offset, expected in [([74, 88], 32, True), ([74, 83], 32, False),
                                           ([103, 70, 75, 124, 54, 110], 84, False)]:
            nav = self.ridge(43, readings)
            nav.owner_progress += offset
            nav.owner_actions[1].update(_s=nav.owner_progress+75)
            nav.owner_heights = [(nav.owner_progress+i, 47.) for i in range(3)]
            self.assertEqual(nav._owner_settle(1.), expected)
            if expected:
                nav.descend.assert_called_once_with(1.)
            else:
                nav.descend.assert_not_called()

    def test_late_high_median_yields_until_recorded_descent(self):
        nav = self.ridge(43, [85, 73, 125, 72, 86, 121, 62])
        nav.owner_progress += 112
        nav.owner_actions[1].update(_s=nav.owner_progress+21, dur=.9)
        self.assertEqual(nav._valley_ridge(1.), 43)
        self.assertFalse(nav._owner_settle(1.))
        nav.descend.assert_not_called()
        nav.owner_index += 1
        self.assertIsNone(nav._valley_ridge(1.))

    def ridge(self, point, readings):
        nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), lambda: 30., Mock())
        nav.owner_cum = [i*40 for i in range(56)]
        pos = nav.owner_progress = nav.owner_cum[point-1]
        nav.owner_actions = [dict(key="up", _s=pos-85, dur=6.3),
                             dict(key="down", _s=pos+110, dur=.2)]
        nav.owner_index = 1
        nav.owner_route = Route("full-xysg-03", "xysg", actions=nav.owner_actions)
        nav.last_climb_end = 25
        nav.flight = FlightHeight(height=112, down=8)
        nav.descend = Mock(side_effect=lambda seconds: seconds)
        for i, v in enumerate(readings):
            nav.flight.record_replay_height(30-(len(readings)-1-i)*.4, v, None)
        return nav

    def test_ridge_uses_fresh_pair_and_limits_followup(self):
        for point, readings, expected in [(33, [84, 114], 1.), (43, [78, 96], 1.),
                                          (33, [109, 122], 1.5)]:
            nav = self.ridge(point, readings)
            self.assertTrue(nav._owner_settle(1.))
            nav.owner_progress += 82
            nav.clock = lambda: 44.
            for i in range(7):
                nav.flight.record_replay_height(41+i*.5, 120, None)
            self.assertFalse(nav._owner_settle(1.))
            nav.descend.assert_called_once_with(expected)

    def test_ridge_resume_maps_to_original_points_and_skips_short_runup(self):
        for point, start, valid in [(33, 22, True), (43, 22, True), (33, 30, False), (43, 41, False)]:
            nav = self.ridge(point, [90, 105])
            nav.owner_segment_offset = start
            nav.owner_retry_start = True
            shift = nav.owner_cum[start]
            nav.owner_cum = [x-shift for x in nav.owner_cum[start:]]
            nav.owner_progress -= shift
            for a in nav.owner_actions:
                a["_s"] -= shift
            self.assertEqual(nav._valley_ridge(1.), point if valid else None)
            nav.owner_segment_offset += 1
            self.assertIsNone(nav._valley_ridge(1.))

    def test_ridge_never_uses_old_high_median_to_override_safety(self):
        for samples in ([110]*5+[54, 125], [110]*5+[99, 77], [124]*5+[63, 39]):
            nav = self.ridge(43, samples)
            self.assertFalse(nav._owner_settle(1.))
            nav.descend.assert_not_called()

    def test_ridge_pair_must_clear_hand_flown_reference(self):
        for owner, expected in [(47., True), (55., False)]:
            nav = self.ridge(43, [78, 96])
            nav.owner_heights = [(nav.owner_progress + i, owner) for i in range(3)]
            self.assertEqual(nav._owner_settle(1.), expected)
            self.assertEqual(nav.descend.called, expected)

    def test_ridge_requires_route_and_clearance(self):
        for case in ("elsewhere", "climb", "cut", "retry", "recent", "upcoming", "restart", "low"):
            nav = self.ridge(43 if case != "elsewhere" else 30, [78, 96])
            if case == "climb":
                nav.owner_actions[0]["dur"] = .3
            elif case == "cut":
                nav.owner_cum.pop()
            elif case == "retry":
                nav.owner_retry_start = True
            elif case == "recent":
                nav.last_climb_end = 27
            elif case == "upcoming":
                nav.owner_actions[1].update(key="up", _s=nav.owner_progress+45)
            elif case == "restart":
                nav.last_restart = 27
            elif case == "low":
                nav.flight.height = 45
            self.assertFalse(nav._owner_settle(1.), case)
            nav.descend.assert_not_called()

    def test_valley_pair_requires_height_and_clearance(self):
        for mode in ("short", "low", "climb", "long_down", "near", "model_low", "stale",
                     "wall", "restart", "other", "scatter", "falling", "repeated", "one"):
            with self.subTest(mode=mode):
                nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), lambda: 30, Mock())
                key = "up" if mode == "climb" else "down"
                nav.owner_actions = [dict(key=key, _s=15 if mode == "near" else 39,
                                          dur=.6 if mode == "long_down" else .2)]
                nav.owner_route = Route("full-xysg-02" if mode == "other" else "full-xysg-03",
                                        "xysg", actions=nav.owner_actions)
                nav.owner_progress = nav.owner_index = 0
                nav.flight = FlightHeight(height=60 if mode == "model_low" else 103, down=8)
                nav.descend = Mock(return_value=1.5)
                nav.owner_wall_t = 27 if mode == "wall" else 0
                nav.last_restart = 27 if mode == "restart" else 0
                if mode == "repeated":
                    nav.owner_short_drop_at = -90
                nav.flight.record_replay_height(28.9, 137 if mode == "falling" else 99, None)
                b = {"low": 75, "scatter": 170, "falling": 99}.get(mode, 137)
                if mode != "one":
                    nav.flight.record_replay_height(29.1 if mode == "stale" else 30, b, None)
                self.assertEqual(nav._owner_settle(1.), mode == "short")
                if mode == "short":
                    nav.descend.assert_called_once_with(1.5)
                    self.assertEqual(nav.flight.replay_samples, ())
                else:
                    nav.descend.assert_not_called()

    @staticmethod
    def images(px=199):
        rng = np.random.default_rng(23)
        image = rng.integers(0,256,(360,640),dtype=np.uint8)
        image = cv2.GaussianBlur(image,(3,3),.7)
        f = 180/HALF_TAN
        pitch = np.deg2rad(px/RATE)
        c, s = np.cos(pitch), np.sin(pitch)
        k = np.array([[f,0,320],[0,f,180],[0,0,1.]])
        h = k @ np.array([[1,0,0],[0,c,-s],[0,s,c]]) @ np.linalg.inv(k)
        return image, cv2.warpPerspective(image,h,(640,360))

    def test_pitch_match_rejects_partial_duplicate_and_blank(self):
        flat, pitched = self.images()
        self.assertTrue(_pitch_matches(flat,pitched,199))
        for image in [None, np.zeros_like(flat), flat, self.images(100)[1], self.images(398)[1]]:
            self.assertFalse(_pitch_matches(flat,image,199))

    def task(self):
        task = SimpleNamespace(_owner_replay=True, _camera_leveled=True, _owner_pitch_px=199,
                               _pressed={"w"}, _pitch=Mock(), log_info=Mock())
        flat, pitched = self.images()
        task._holding = True
        task._hold_forward = Mock()
        task.sleep = Mock()
        task.next_frame = Mock(side_effect=[flat,pitched])
        def level(owner):
            task._owner_pitch_px = 0
            return flat
        task._level_camera = Mock(side_effect=level)
        with patch("time.monotonic", return_value=100):
            self.assertTrue(KiboRouteTask._flatten_for_loss(task))
        return task

    def test_reuse_once_only(self):
        task = self.task()
        with patch("time.monotonic", return_value=104.9):
            self.assertTrue(KiboRouteTask._restore_pitch(task))
            self.assertFalse(KiboRouteTask._restore_pitch(task))
        task._pitch.assert_called_once_with(199)
        task._level_camera.assert_called_once_with(owner=False)
        self.assertEqual((task._last_full_level, task._owner_pitch_px), (100, 199))
        self.assertIsNone(task._vh_prev)

    def test_fallback_to_full_level(self):
        for change in [dict(_pressed={"space"}), dict(_owner_pitch_px=5), dict(_camera_leveled=False),
                       dict(_owner_replay=False),dict(_flat_restore=(98,199,None)),dict(_flat_restore=(105,199,None)),dict(_last_route_turn=103)]:
            task = self.task()
            vars(task).update(change)
            with patch("time.monotonic",return_value=104):
                self.assertFalse(KiboRouteTask._restore_pitch(task))
            task._pitch.assert_not_called()

    def test_unchanged_or_shifted_scene_falls_back(self):
        flat, pitched = self.images()
        for frames, count in [([pitched],0),([flat,flat],1)]:
            task = self.task()
            task.next_frame = Mock(side_effect=frames)
            with patch("time.monotonic",return_value=104):
                self.assertFalse(KiboRouteTask._restore_pitch(task))
                self.assertFalse(KiboRouteTask._restore_pitch(task))
            self.assertEqual(task._pitch.call_count,count)
            task._hold_forward.assert_called_with(True)

    def test_short_loss_only_reuses_for_confirmed_mount(self):
        for mounted, restored, interrupted in [(True,True,False), (True,False,False), (False,True,False),
                                              (True,True,True)]:
            world = SimWorld()
            world.mounted = mounted
            route = Route("回放", "模拟", [Waypoint(0, 0), Waypoint(0, -300)],
                          actions=[dict(x=1000, y=1000, key="up", dur=1)])
            def state():
                riding = None if interrupted and 7 < world.time < 7.6 else mounted
                return replace(world.state(), fix=not 3 < world.time < 8, mounted=riding)
            nav = Navigator(state, Mock(),
                            world.forward, world.recover, world.sleep, lambda: world.time,
                            Mock(), tick=.25, on_frozen=Mock())
            nav.camera_flat = Mock(return_value=True)
            nav.restore_pitch = Mock(return_value=restored)
            nav.relevel = Mock()
            nav.walk(route)
            nav.camera_flat.assert_called_once()
            self.assertEqual(nav.restore_pitch.call_count, int(mounted and not interrupted))
            self.assertEqual(nav.relevel.call_count, int(not (mounted and restored and not interrupted)))

    def test_stale_height_does_not_descend(self):
        nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), lambda: 30, Mock())
        nav.flight = FlightHeight(visual_median=120, visual_recent=(10,120))
        nav.owner_progress = 0
        nav.descend = Mock()
        self.assertFalse(nav._owner_settle(1.))
        nav.descend.assert_not_called()

    def test_gated_or_old_samples_cannot_refresh_height(self):
        f = FlightHeight()
        for t in range(6):
            f.record_replay_height(t, 95, None)
        self.assertEqual(f.visual_median, 95)
        f.record_replay_height(9, 300, "置信度低")
        self.assertEqual(f.visual_recent, (5,95))
        f.record_replay_height(12, 300, "近期定位异常")
        self.assertIsNone(f.visual_recent)
        self.assertIsNone(f.visual_median)
        for t in range(25,28):
            f.record_replay_height(t, 20, None)
        self.assertEqual(f.visual_recent,(27,20))
        self.assertIsNone(f.visual_median)
        nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), lambda: 30, Mock())
        nav.flight = f
        nav._owner_forget_height()
        self.assertEqual(f.replay_samples, ())

    def test_recent_low_overrides_old_high(self):
        nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), lambda: 30, Mock())
        nav.flight = FlightHeight(visual_median=120, visual_recent=(29,28))
        nav.owner_progress = 0
        self.assertFalse(nav._owner_settle(1.))

    def test_heading_only_change_is_not_progress_after_nudge(self):
        world = SimWorld(obstacle=lambda w: w.time < 4.)
        messages = []
        route = Route("回放", "模拟", [Waypoint(0, 0), Waypoint(0, -300)],
                      actions=[dict(x=1000, y=1000, key="up", dur=1)])
        def state():
            sample = world.state()
            if 1.8 < world.time < 4:
                return replace(sample, heading=5., x=.25)
            return sample
        nav = Navigator(state, Mock(), world.forward, world.recover, world.sleep, lambda: world.time,
                        lambda m: messages.append((world.time,m)), tick=.25, on_frozen=Mock())
        nav.frame = lambda: np.zeros((180, 320), dtype=np.uint8)
        nav.forward_held = lambda: world.holding
        nav.walk(route)
        changes = [t for t,m in messages if "补按前 W=" in m]
        self.assertEqual(len(changes), 1)
        self.assertGreaterEqual(changes[0],4.)

    def test_early_descent_needs_stable_high_clear_path(self):
        values = [99,138,141,132]
        for mode in ("clear", "low", "scatter", "gap", "wall", "up", "down", "old"):
            nav = Navigator(Mock(), Mock(), Mock(), Mock(), Mock(), lambda: 30, Mock())
            nav.flight = FlightHeight(down=8)
            nav.owner_progress = nav.owner_index = 0
            nav.owner_actions = [dict(key=mode,_s=35,dur=.25)] if mode in ("up","down") else []
            nav.owner_wall_t = 27 if mode == "wall" else 0
            nav._descend = Mock(return_value=2.)
            for i,v in enumerate(values):
                if mode=="low" and i==1:
                    v = 45
                if mode=="scatter" and i==1:
                    v = 220
                t = 28.5 + .5*i - (2 if mode=="old" or (mode=="gap" and i==0) else 0)
                nav.flight.record_replay_height(t,v,None)
            self.assertEqual(nav._owner_settle(1.), mode=="clear", mode)
            if mode=="clear":
                nav._descend.assert_called_once_with(2.)
            else:
                nav._descend.assert_not_called()
