"""侧绕短退。只用合成地形、模拟状态和虚拟钟。"""
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import route as r
from src.kibo.route_sim import SimWorld


class SideBackTest(unittest.TestCase):
    def setUp(self):
        self.world = w = SimWorld()
        w.mounted = True
        self.origin = replace(w.state(), m_per_px=.256)
        self.back = replace(self.origin, y=26., heading=180.)
        self.point = r.Waypoint(0, -100)
        self.before = np.random.default_rng(146).integers(0, 255, (360, 640), dtype=np.uint8)
        self.after = np.roll(self.before, -4, axis=0)
        self.logs = []
        self.nav = n = r.Navigator(Mock(), Mock(), Mock(), self.fail, w.sleep, lambda: w.time,
                                   self.logs.append, on_frozen=Mock(), reverse=Mock(side_effect=w.sleep),
                                   flight=r.FlightHeight(), record_flight=Mock())
        n.frame = lambda: self.after if w.time else self.before
        n.on_owner_obstacle = Mock()
        n._obstacle_attempts = 1

    def escape(self):
        n = self.nav
        self.assertTrue(n._owner_side_escape(self.origin, self.point, self.origin.m_per_px))
        n.reverse.assert_called_once_with(1.25)
        n.on_frozen.assert_not_called()
        n.on_owner_obstacle.assert_not_called()
        self.assertFalse(n.forward.call_args.args[0])

    def test_reverse_arrow_is_not_camera_and_late_grid_updates_settle(self):
        n = self.nav
        # 两个旧读数、首个非零网格、惯性滑行，最后两拍相差一格。
        delayed = [self.origin]*2 + [replace(self.back, y=y) for y in (2., 24., 26.)]
        self.assertFalse(r._back_confirmed(self.origin, *delayed[-2:], .256))
        n.frame = None
        n.state.side_effect = delayed + [replace(self.back, heading=300.)]*5
        self.escape()
        n.turn.assert_called_once_with(-60)
        self.assertEqual(n.record_flight.call_count, 5)
        self.assertEqual([c.args[0] for c in n.forward.call_args_list], [False, True, False])
        self.assertIsNone(n.direction.yaw)

    def test_missing_arrow_and_loss_rejoin_only_with_motion_and_verified_turn(self):
        n = self.nav
        lost = replace(self.origin, fix=False, heading=None, mounted=None)
        back = replace(self.back, heading=None)
        moved = replace(back, x=-8, y=22, heading=300.)
        # 前两拍丢失，冻结跨过常规等待窗，有地形证据后才继续等。
        n.state.side_effect = [lost]*12 + [back]*14 + [replace(back, heading=300.)] + [moved]*6
        n.frame = lambda: np.roll(self.after, n.forward.call_count-1, axis=1) if self.world.time else self.before
        with patch.object(r, "turn_background"), patch.object(r, "turn_response", return_value=52):
            self.escape()
        self.assertEqual(sum(c.args[0] for c in n.turn.call_args_list), -60)
        self.assertEqual(sum(c.args[0] for c in n.forward.call_args_list), 3)
        self.assertEqual(n._obstacle_attempts, 0)
        self.assertTrue(any("地形平移" in msg for msg in self.logs))

    def test_two_synthetic_walls_both_sides_reject_old_and_reach_turn(self):
        for heading, dx, dy, arrow in ((0., -12, 24, None), (35., -22, 20, 220.),
                                       (10., -10, 22, 190.), (20., -12, 20, 170.)):
            with self.subTest(heading=heading):
                self.setUp()
                self.origin = replace(self.origin, heading=heading)
                back = replace(self.origin, x=dx, y=dy, heading=arrow)
                self.assertFalse(r._back_confirmed(self.origin, back, back, .256))
                self.after = np.roll(self.before, (-round(dy/7), -round(dx/7)), axis=(0, 1))
                n = self.nav
                if heading in (35., 20.):
                    n.owner_side_escapes = (0, 1)
                    n.last_restart = -12
                self.point = (r.Waypoint(dx+100, dy-100) if heading in (35., 20.)
                              else r.Waypoint(dx, -100))
                n.state.side_effect = [replace(self.origin, fix=False)]*2 + [back, back, replace(back, fix=False)]
                with patch.object(r, "turn_background", return_value=None):
                    self.escape()
                self.assertTrue(n.turn.called)
                self.assertEqual(n.turn.call_args.args[0] > 0, heading in (35., 20.))
                self.assertFalse(any(c.args[0] for c in n.forward.call_args_list))
                self.assertEqual(n._obstacle_attempts, 0)

    def test_right_candidate_too_close_to_wall_stops_before_any_turn(self):
        for heading, dx, dy, arrow in ((35., -22, 20, 220.), (20., -12, 20, 170.)):
            with self.subTest(heading=heading):
                self.setUp()
                self.origin = replace(self.origin, heading=heading)
                back = replace(self.origin, x=dx, y=dy, heading=arrow)
                self.after = np.roll(self.before, (-round(dy/7), -round(dx/7)), axis=(0, 1))
                self.nav.owner_side_escapes = (0, 1)
                self.point = r.Waypoint(dx, -100)
                self.nav.state.side_effect = [replace(self.origin, fix=False)]*2 + [back, back]
                self.escape()
                self.nav.turn.assert_not_called()
                self.assertIn("原接触点", self.logs[-1])
                self.assertFalse(any(c.args[0] for c in self.nav.forward.call_args_list))

    def test_grid_angle_tolerance_requires_consistent_terrain(self):
        # 两像素网格使约 1.8 米短弦偏出 50°。独立地形角度仍须在 50° 内。
        back = replace(self.back, x=6, y=4)
        self.assertFalse(r._back_confirmed(self.origin, back, back, .256, side=True))
        for shift, ok in (((3, 3), True), ((4, 2), False), ((-3, 3), False), ((3, 12), False)):
            self.assertEqual(r._back_confirmed(self.origin, back, back, .256, side=True, shift=shift), ok)

    def test_right_attempt_during_cooldown_keeps_camera_reference(self):
        n = self.nav
        n.owner_side_escapes = (0, 1)
        n.last_restart = -12.
        n.direction.yaw, n.direction.turned = 8., True
        n.frame = None
        n.state.side_effect = [replace(self.back, heading=151.)]*2 + [replace(self.back, heading=60.)]*5
        self.escape()
        n.turn.assert_called_once_with(52.)
        self.assertEqual(n.last_restart, -12.)
        self.assertFalse(n._owner_side_escape(self.origin, self.point, .256))

    def test_no_blind_turn_on_persistent_loss_despite_motion(self):
        n = self.nav
        n.state.return_value = replace(self.back, fix=False, heading=None, mounted=None)
        self.escape()
        n.turn.assert_not_called()
        n.forward.assert_called_once_with(False)
        self.assertLessEqual(self.world.time, 1.25 + 5.)
        self.assertEqual(n._obstacle_attempts, 0)

    def test_no_advance_if_turn_not_confirmed_after_terrain_match(self):
        n = self.nav
        n.state.return_value = replace(self.back, heading=None)
        with patch.object(r, "turn_background", return_value=None):
            self.escape()
        self.assertTrue(n.turn.called)
        self.assertFalse(any(c.args[0] for c in n.forward.call_args_list))

    def test_settled_reverse_still_rejects_conflicting_origin_heading(self):
        # 模拟退后约 11 米，回看接触点向东，退后机体已转向西。
        # 仅退前箭头相差 120°，稳定双定位和地形匹配都不能替它放行。
        n = self.nav
        self.origin = replace(self.origin, heading=210.)
        back = replace(self.back, x=-42., y=0., heading=270.)
        n.state.return_value = back
        scale = self.origin.m_per_px
        self.assertTrue(r._back_confirmed(replace(self.origin, heading=90.), back, back, scale, side=True))
        with patch.object(r, "_back_shift", return_value=(-24., 0.)):
            self.escape()
        self.assertEqual(n.state.call_count, 5)
        n.turn.assert_not_called()
        n.forward.assert_called_once_with(False)
        self.assertTrue(any("侧绕短退未确认" in msg for msg in self.logs))

    def test_motion_cannot_override_wrong_side_grid_noise_or_invalid_position(self):
        for change in (dict(y=-26.), dict(x=26., y=0.), dict(y=2.), dict(y=100.),
                       dict(mounted=False), dict(region="其他"), dict(y=10., heading=None)):
            with self.subTest(change=change):
                self.setUp()
                self.nav.state.return_value = replace(self.back, **change)
                self.escape()
                self.nav.turn.assert_not_called()
                self.nav.forward.assert_called_once_with(False)

    def test_center_flash_static_and_opposite_motion_cannot_supply_heading(self):
        for mode in ("flash", "constant", "opposite", "static"):
            with self.subTest(mode=mode):
                self.setUp()
                self.after = self.before.copy()
                if mode == "flash":
                    self.after[36:46, 42:54] ^= 255
                elif mode == "constant":
                    self.after[:] = 0
                elif mode == "opposite":
                    self.after = np.roll(self.before, 4, axis=0)
                self.nav.state.return_value = replace(self.back, heading=None)
                self.escape()
                self.nav.turn.assert_not_called()

    def intent_case(self, *, sign=-1, mode="valid", probe="valid", arc=(0, 0), step=(8, -4), stamped=None):
        n = self.nav
        n.direction.reset(self.origin.region)
        n.direction.yaw = {"unanchored": None, "track": 7., "stale": 20.}.get(mode, 0.)
        n.direction.turned = mode not in ("track", "stale")
        n.pixels_per_degree = 13.
        if sign > 0:
            n.owner_side_escapes = (0, 1)
        back = self.back
        if mode == "near":
            back = replace(back, y=14.)
        if mode == "wall":
            # 航点偏向右侧，左转 60° 后仍正对原墙。
            self.point = r.Waypoint(173., back.y - 100.)
            n.direction.yaw = 60.
        turned = replace(back, x=arc[0], y=back.y+arc[1], heading=(sign*60) % 360)
        moved = replace(turned, x=turned.x+step[0]*sign, y=turned.y+step[1])
        if probe == "lost_turn":
            turned = replace(turned, heading=back.heading)
        if probe == "wall_turn":
            turned = replace(turned, x=10.)
        if probe == "wall_move":
            moved = replace(moved, y=12.)
        if probe == "lost_move":
            moved = replace(moved, heading=None)
        if probe == "wrong":
            moved = replace(moved, x=-moved.x)
        if probe == "turn_only":
            moved = replace(moved, x=back.x, y=back.y)
        settled = replace(moved, fix=False) if probe == "lost" else moved
        if probe == "wall_settle":
            settled = replace(moved, y=16.)
        hover = replace(back, heading=moved.heading if mode == "arrow" else back.heading)
        states = [back]*10 + [hover]*4 + [turned, moved] + [settled]*5
        if stamped is None:
            n.state.side_effect = states
        else:
            states = iter(stamped(states))

            def read():
                value = next(states)
                now = 100. + self.world.time
                return replace(value, t=now, fix_at=now-.01 if value.fix_at is None else value.fix_at)
            n.state.side_effect = read
        # 粗纹理场景，转镜前后背景确实不同。模拟逐步特征全缺、单步矛盾等。
        rng = np.random.default_rng(156)
        first, last = [rng.integers(20, 180, (45, 80), dtype=np.uint8) for _ in range(2)]
        if mode == "frozen":
            last = first.copy()
        if mode == "flash":
            last = first + 20
        if mode == "one_side":
            last[:, 40:] = first[:, 40:]
        if mode == "center":
            last = first.copy()
            last[:, 33:47] ^= 255
        def frame():
            if not n.turn.call_count:
                return first
            presses = sum(c.args[0] for c in n.forward.call_args_list)
            if probe == "freeze_turn":
                presses = 0
            if probe == "freeze_move":
                presses = min(presses, 1)
            return np.roll(last, presses, axis=1)
        n.frame = frame
        shifts = [None]*8
        if mode == "overshoot":
            shifts = [46., 71.74, 46., 45., 49., 55., 45., 41.]
        if mode in ("far", "far_opposite"):
            far = [31.8, None, 32.2, 34.3, 33.8, 36.5, 36.0, 35.6]
            shifts = [None if v is None else v * (-1 if mode == "far_opposite" else 1) for v in far]
        if mode in ("opposite", "small", "partial"):
            shifts[3] = {"opposite": 52., "small": -1., "partial": -52.}[mode] * sign
        with patch.object(r, "turn_background", return_value=None), patch.object(r, "turn_response", side_effect=shifts):
            self.escape()
        return sum(call.args[0] for call in n.forward.call_args_list)

    def test_two_new_fixes_resolve_late_heading_without_repeating_input(self):
        for index, late in ((14, 250.), (14, None), (15, None)):
            with self.subTest(index=index, late=late):
                self.setUp()

                def stamped(states):
                    fixed = states[index]
                    states[index:index+1] = [replace(fixed, heading=late), fixed, fixed]
                    return states

                self.assertEqual(self.intent_case(stamped=stamped), 3)
                self.assertEqual(self.nav.turn.call_count, 8)
                self.assertEqual(self.nav.state.call_count, 23)
                self.assertAlmostEqual(self.world.time, 1.25 + .55 + 3 + 2 + 1.25 + .4)
                key = "side_turn_align_check" if index == 14 else "side_turn_probe_check"
                check, = [c.kwargs[key] for c in self.nav.record_flight.call_args_list if key in c.kwargs]
                self.assertEqual(check["veto"], [])
                self.assertEqual(check["initial_veto"], ["缺朝向" if late is None else "机体未对准"])
                self.assertEqual(len(check["recheck"]), 2)
                self.assertAlmostEqual(check["age_s"], .01)

    def test_recheck_does_not_count_duplicate_frames_as_fresh(self):
        def stamped(states):
            # 首次短按后读到的帧时间为 105.59，后续查询仍返回同一帧。
            fixed = replace(states[14], fix_at=105.59)
            return states[:14] + [replace(fixed, heading=None)] + [fixed] * 4

        self.assertEqual(self.intent_case(stamped=stamped), 1)
        check = self.nav.record_flight.call_args.kwargs["side_turn_align_check"]
        self.assertEqual(check["veto"], ["缺朝向"])
        self.assertEqual([read["veto"] for read in check["recheck"]], [["重复定位帧"]]*4)
        self.assertEqual(self.nav.state.call_count, 19)
        self.assertLessEqual(self.world.time, 5.6 + r.OWNER_SIDE_RECHECK_S)

    def test_recheck_drops_partial_evidence_after_loss_or_jump(self):
        for fields in (dict(region="其他"), dict(fix=False), dict(mounted=False), dict(score=.01),
                       dict(x=12.), dict(heading=120.), dict(fix_at=105.), dict(fix_at=110.)):
            with self.subTest(fields=fields):
                self.setUp()

                def stamped(states):
                    fixed = states[14]
                    states[14:15] = [replace(fixed, heading=None), fixed, replace(fixed, **fields), fixed, fixed]
                    return states

                self.assertEqual(self.intent_case(stamped=stamped), 1)
                self.assertEqual(self.nav.state.call_count, 17)
                check = self.nav.record_flight.call_args.kwargs["side_turn_align_check"]
                self.assertTrue(check["recheck"][-1]["veto"])
                self.assertEqual(self.nav._obstacle_attempts, 0)

    def test_recheck_cannot_override_unsafe_motion_or_contradiction(self):
        for index, fields in ((14, dict(heading=350.)), (14, dict(heading=180.)),
                              (14, dict(heading=float("nan"))), (14, dict(heading=300., x=90.)),
                              (15, dict(heading=None, x=8.)), (15, dict(heading=None, x=-32.))):
            with self.subTest(index=index, fields=fields):
                self.setUp()

                def stamped(states):
                    states[index] = replace(states[index], **fields)
                    return states

                self.assertEqual(self.intent_case(stamped=stamped), index - 13)
                self.assertEqual(self.nav.state.call_count, index + 1)
                key = "side_turn_align_check" if index == 14 else "side_turn_probe_check"
                self.assertNotIn("recheck", self.nav.record_flight.call_args.kwargs[key])

    def test_reverse_confirmation_requires_two_distinct_stamped_fixes(self):
        self.nav.state.side_effect = [replace(self.back, t=100.+i*.25, fix_at=100.) for i in range(5)]
        self.nav.frame = None
        self.escape()
        self.nav.turn.assert_not_called()
        self.nav.forward.assert_called_once_with(False)

    def test_slow_selection_expiring_the_fix_never_turns(self):
        def selector(*args):
            self.world.sleep(2.)
            return None

        self.nav.owner_side_selector = selector
        self.assertEqual(self.intent_case(stamped=iter), 0)
        self.nav.turn.assert_not_called()
        self.assertEqual(self.nav.state.call_count, 2)
        self.assertIn("定位已过期", self.logs[-1])

    def test_timeout_or_cancel_during_recheck_cannot_issue_a_probe(self):
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                self.setUp()

                def sleep(seconds):
                    if seconds == .2:
                        if cancel:
                            raise InterruptedError("测试中断")
                        self.world.sleep(2.)
                    self.world.sleep(seconds)

                def stamped(states):
                    states[14] = replace(states[14], heading=None)
                    return states

                self.nav.sleep = sleep
                if cancel:
                    with self.assertRaises(InterruptedError):
                        self.intent_case(stamped=stamped)
                else:
                    self.assertEqual(self.intent_case(stamped=stamped), 1)
                    check = self.nav.record_flight.call_args.kwargs["side_turn_align_check"]
                    self.assertEqual(check["recheck"], [{"veto": ["复核超时"]}])
                self.assertEqual(self.nav.state.call_count, 15)
                self.assertFalse(self.nav.forward.call_args.args[0])
                self.assertEqual(self.nav._obstacle_attempts, 0)

    def test_final_motion_jump_stops_at_first_sample(self):
        def stamped(states):
            states[17] = replace(states[17], x=-300.)
            return states

        self.assertEqual(self.intent_case(stamped=stamped), 3)
        self.assertEqual(self.nav.state.call_count, 18)
        self.assertIn("位移", self.logs[-1])
        self.assertEqual(self.nav._obstacle_attempts, 0)

    def test_live_far_view_rates_are_not_vetoed(self):
        """12-20 实测：方向对、幅度每度 4.2–5.3 像素，不应再被当成转镜失败；反方向照样拦。"""
        self.intent_case(mode="far")
        diag = self.nav.record_flight.call_args_list
        vetoes = [call.kwargs["side_turn_veto"] for call in diag if "side_turn_shifts" in call.kwargs]
        self.assertTrue(vetoes)
        self.assertFalse(any("方向或幅度不符" in v for v in vetoes))
        self.setUp()
        self.intent_case(mode="far_opposite")
        diag = self.nav.record_flight.call_args_list
        vetoes = [call.kwargs["side_turn_veto"] for call in diag if "side_turn_shifts" in call.kwargs]
        self.assertTrue(any("方向或幅度不符" in v for v in vetoes))

    def test_one_overshoot_is_identified_without_authorizing_motion(self):
        self.assertEqual(self.intent_case(mode="overshoot"), 0)
        diag = self.nav.record_flight.call_args.kwargs
        samples = diag["side_turn_samples"]
        self.assertEqual(len(samples), 8)
        self.assertEqual([i for i, sample in enumerate(samples) if sample["veto"]], [1])
        self.assertAlmostEqual(samples[1]["px_per_deg"], 71.74 / 7.5)
        self.assertEqual(samples[1]["veto"], diag["side_turn_veto"])

    def test_align_record_distinguishes_heading_clearance_and_frame_loss(self):
        for probe, why in (("lost_turn", "机体未对准"), ("wall_turn", "退距或偏离不足"),
                           ("freeze_turn", "单侧或双侧冻结")):
            with self.subTest(probe=probe):
                self.setUp()
                self.assertEqual(self.intent_case(probe=probe), 1)
                check = self.nav.record_flight.call_args.kwargs["side_turn_align_check"]
                self.assertIn(why, check["veto"])

    def test_intent_allows_only_checked_probe_on_both_sides(self):
        for sign in (-1, 1):
            with self.subTest(sign=sign):
                self.setUp()
                self.assertEqual(self.intent_case(sign=sign), 3)
                n = self.nav
                rows = [c.kwargs for c in n.record_flight.call_args_list]
                turn, = [d for d in rows if "side_turn_step_px" in d]
                self.assertEqual(turn["side_turn_evidence"], "镜头意图")
                self.assertEqual(turn["side_turn_step_px"], sign*98)
                self.assertAlmostEqual(turn["side_turn_yaw"], sign*784/13 % 360)
                self.assertEqual(turn["side_turn_shifts"], [None]*8)
                self.assertEqual(rows[-3]["side_turn_wait_s"], 3.)
                self.assertAlmostEqual(rows[-1]["side_turn_probe_m"], .256 * 80**.5)
                self.assertEqual(n.owner_side_escapes, (0, 1 if sign < 0 else 2))
                self.assertAlmostEqual(self.world.time, 1.25 + .55 + 3 + 2 + 1.25)
                self.assertFalse(n.direction.samples)

    def test_partial_landmarks_can_use_intent_but_not_contradictions(self):
        self.assertEqual(self.intent_case(mode="partial"), 3)
        self.setUp()
        self.assertEqual(self.intent_case(mode="track"), 3)
        for mode in ("opposite", "small", "frozen", "flash", "one_side", "center", "stale",
                     "near", "wall", "unanchored"):
            with self.subTest(mode=mode):
                self.setUp()
                self.assertEqual(self.intent_case(mode=mode), 0)
                self.assertEqual(self.nav._obstacle_attempts, 0)

    def test_probe_rejects_arc_backwards_or_lost_settle_even_if_arrow_aligned(self):
        for probe in ("turn_only", "wrong", "lost"):
            with self.subTest(probe=probe):
                self.setUp()
                self.assertEqual(self.intent_case(mode="arrow", probe=probe), 2)
                self.assertEqual(self.nav._obstacle_attempts, 0)
                self.assertFalse(self.nav.direction.samples)

    def test_grid_arc_fails_single_probe_but_accepts_post_turn_motion(self):
        # 旧悬停箭头与目标相差 150°，转身从旧方向起步。每格 2 像素。
        for arc in ((0, 2), (2, 4), (4, 2)):
            with self.subTest(arc=arc):
                self.setUp()
                self.back = replace(self.back, heading=150.)
                scale = self.origin.m_per_px
                dist = r.distance_m(0, 0, *arc, scale)
                track = r.bearing(0, 0, *arc)
                self.assertTrue(.5 <= dist <= 1.4)
                self.assertFalse(1 <= dist <= 7 and abs(r.angle_diff(300., track)) <= 30)
                holds = []
                def record(on):
                    if on:
                        holds.append(self.world.time)
                    elif holds:
                        holds[-1] = round(self.world.time - holds[-1], 3)
                self.nav.forward.side_effect = record
                self.assertEqual(self.intent_case(arc=arc, step=(18, -10)), 3)
                self.assertEqual(holds, [.3, .6, 1.1])
                diag = self.nav.record_flight.call_args.kwargs
                self.assertAlmostEqual(diag["side_turn_probe_m"], scale * 424**.5)
                self.assertAlmostEqual(diag["side_turn_probe_bearing"], r.bearing(0, 0, -18, -10))

    def test_frozen_view_or_bad_turn_stops_before_next_press(self):
        for probe, expected in (("freeze_turn", 1), ("freeze_move", 2), ("lost_turn", 1),
                                ("lost_move", 2), ("wall_turn", 1), ("wall_move", 2), ("wall_settle", 2)):
            with self.subTest(probe=probe):
                self.setUp()
                self.assertEqual(self.intent_case(probe=probe), expected)
                self.assertEqual(self.nav._obstacle_attempts, 0)
                self.assertEqual(self.nav.owner_side_escapes, (0, 1))

    def test_probe_distance_bounds_and_turn_only_start(self):
        for step, expected in (((6, -4), 2), ((8, -4), 3), ((24, -12), 3), ((24, -14), 2)):
            with self.subTest(step=step):
                self.setUp()
                self.assertEqual(self.intent_case(step=step), expected)

    def test_missing_landmarks_report_reason_without_inventing_veto(self):
        diag, veto = {}, []
        self.assertIsNone(r.turn_response(None, None, veto=veto, diagnostic=diag))
        self.assertEqual(diag["missing"], "缺背景特征")
        self.assertEqual(veto, [])

    def test_rigid_translation_is_a_veto_not_missing_evidence(self):
        first = r.turn_background(self.before)
        second = r.turn_background(np.roll(self.before, 52, axis=1))
        veto = []
        self.assertIsNone(r.turn_response(first, second, veto=veto))
        self.assertEqual(veto, ["刚性平移"])

    def test_background_animation_cannot_override_retained_landmarks(self):
        # 两边都有大块变化，剩余纹理仍能证明镜头没转。
        rng = np.random.default_rng(42)
        scene = rng.integers(0, 255, (90, 160), dtype=np.uint8).repeat(4, 0).repeat(4, 1)
        animated = scene.copy()
        animated[:, 96:208] ^= 255
        animated[:, 432:544] ^= 255
        self.assertTrue(r._side_view_changed(r._side_bands(scene), r._side_bands(animated)))
        self.assertTrue(r._same_side_landmarks(r.turn_background(scene), r.turn_background(animated)))

    def test_low_frame_rate_recheck_rejects_stale_fixes_without_relaxing_safety(self):
        def stamped(states):
            fixed = states[14]
            return states[:14] + [replace(fixed, heading=None, fix_at=100.0),
                                  replace(fixed, fix_at=101.6), replace(fixed, fix_at=103.2)]

        self.assertEqual(self.intent_case(stamped=stamped), 1)
        check = self.nav.record_flight.call_args.kwargs["side_turn_align_check"]
        evidence = check.get("recheck", []) or [check]
        self.assertTrue(evidence[-1].get("veto"))
