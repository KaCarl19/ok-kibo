import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from src.kibo.coverage import Coverage
from src.kibo.route import FlightHeight, Navigator, Route, Waypoint
from src.kibo.route_sim import SimWorld


class ReplayNavigation(unittest.TestCase):
    def make_nav(self, world):
        self.messages = []
        self.restart = Mock()
        self.route = Route("回放", "模拟", [Waypoint(0, 0), Waypoint(0, -300)],
                           actions=[dict(x=1000, y=1000, key="up", dur=1)])
        nav = Navigator(world.state, Mock(), world.forward, world.recover, world.sleep,
                        lambda: world.time, self.messages.append, tick=.25, on_frozen=self.restart)
        nav.forward_held = lambda: world.holding
        return nav

    def test_still_map_then_move(self):
        world = SimWorld(obstacle=lambda w: w.time < 3)
        nav = self.make_nav(world)
        nav.frame = lambda: np.zeros((180, 320), dtype=np.uint8)
        nav.walk(self.route)
        self.restart.assert_not_called()
        self.assertEqual(sum("补按前 W=" in m for m in self.messages), 1)
        self.assertTrue(nav.owner_replay)
        self.assertEqual(nav.owner_actions, [])

    def test_moving_map_stale_coordinates(self):
        world = SimWorld(obstacle=lambda w: w.time < 3)
        nav = self.make_nav(world)
        frames = iter(range(10000))
        nav.frame = lambda: np.full((180, 320), 255*(next(frames)%2), dtype=np.uint8)
        nav.walk(self.route)
        self.restart.assert_not_called()

    def test_sustained_freeze_restarts(self):
        world = SimWorld(obstacle=lambda w: w.time < 8)
        nav = self.make_nav(world)
        frames = iter(range(10000))
        nav.frame = lambda: np.full((180, 320), 255*(next(frames)%2), dtype=np.uint8)
        times = []
        self.restart.side_effect = lambda: times.append(world.time)
        nav.walk(self.route)
        self.assertEqual(len(times), 1)
        self.assertGreaterEqual(times[0], 5)
        self.assertTrue(any("重启定位" in m for m in self.messages))

    def test_cold_loss_blocks_flat_and_lift(self):
        world = SimWorld()
        nav = self.make_nav(world)
        def state():
            if 3 < world.time < 23:
                nav.last_restart = 3
                return replace(world.state(), fix=False)
            return world.state()
        nav.state = state
        nav.camera_flat = Mock()
        nav._owner_wall_lift = Mock(return_value=False)
        nav.walk(self.route)
        nav.camera_flat.assert_not_called()
        nav._owner_wall_lift.assert_not_called()

    def test_frozen_loss_retries_after_cooldown(self):
        world = SimWorld(obstacle=lambda w: w.time < 8)
        nav = self.make_nav(world)
        frames = iter(range(10000))
        nav.frame = lambda: np.full((180, 320), 255*(next(frames)%2), dtype=np.uint8)
        times = []
        nav.state = lambda: replace(world.state(), fix=not (times and world.time < times[0] + 23))
        self.restart.side_effect = lambda: times.append(world.time)
        nav.walk(self.route)
        self.assertEqual(len(times), 2, (times, self.messages))
        self.assertGreaterEqual(times[1]-times[0], 20)
        self.assertTrue(any("定位冻结后丢失" in m for m in self.messages))

    def test_loss_flat_and_relevel(self):
        for duration, restart, count in [(2, False, 0), (5, False, 1), (5, True, 0)]:
            world = SimWorld()
            nav = self.make_nav(world)
            events = []
            def state():
                lost = 3 < world.time < 3 + duration
                if lost and restart:
                    nav.last_restart = 3
                return replace(world.state(), fix=not lost)
            nav.state = state
            nav.camera_flat = lambda: events.append(("平", world.time))
            nav.relevel = lambda: events.append(("低", world.time))
            nav.walk(self.route)
            self.assertEqual([e[0] for e in events], ["平", "低"] * count)
            if count:
                self.assertGreaterEqual(events[0][1], 6)
                self.assertAlmostEqual(events[1][1], 8, delta=.31)

    def test_cancelled_climb_cannot_reuse_meters(self):
        nav = self.make_nav(SimWorld())
        self.assertEqual(nav.last_climb_m, 0)
        nav.last_climb_m = 16
        nav.last_route_position = ("模拟", 0, 0)
        nav.climb = Mock(side_effect=RuntimeError("取消"))
        with self.assertRaisesRegex(RuntimeError, "取消"):
            nav._climb(2)
        self.assertEqual(nav.last_climb_m, 0)

    def test_debt_tracks_model_gain_and_failed_climb(self):
        nav = self.make_nav(SimWorld())
        nav.flight = FlightHeight(up=10, down=6, climb_gain=1.2)
        nav.last_route_position = ("模拟", 0, 0)
        nav.owner_lost_debt = 0
        nav.climb = Mock(return_value=2)
        self.assertTrue(nav._climb(2))
        nav._book_owner_debt()
        self.assertAlmostEqual(nav.owner_lost_debt, 36)
        nav._pay_owner_debt(1)
        self.assertAlmostEqual(nav.owner_lost_debt, 30)
        nav.climb.return_value = .5
        self.assertFalse(nav._climb(2))
        self.assertEqual(nav.last_climb_m, 0)

    def test_debt_settle_and_expiry(self):
        world = SimWorld()
        nav = self.make_nav(world)
        nav.flight = FlightHeight()
        nav.owner_index = nav.owner_progress = nav.owner_lost_debt = 0
        nav.owner_actions = []
        nav.last_climb_m = 16
        nav._book_owner_debt()
        self.assertEqual(nav.owner_lost_debt, 16)
        nav.flight.visual_median = 70
        nav._descend = Mock(return_value=1)
        self.assertTrue(nav._owner_settle(1))
        self.assertEqual(nav.owner_lost_debt, 8)
        nav._pay_owner_debt(2)
        self.assertEqual(nav.owner_lost_debt, 0)
        nav._book_owner_debt()
        self.assertEqual(nav.owner_lost_debt, 0)
        nav.last_climb_m = 16
        nav._book_owner_debt()
        world.sleep(61)
        nav.owner_repay_at = 0
        nav.flight.visual_recent = world.time, 55
        self.assertFalse(nav._owner_lift_back(1))
        self.assertEqual(nav.owner_lost_debt, 0)

    def test_carry_requires_new_measurement(self):
        for interrupt in (True, False):
            book = Coverage([])
            book.replay_height(5, True, (2, 50))
            if interrupt:
                book.interrupt()
            else:
                book.invalidate_carry(6)
            book.replay_height(20, True, (2, 50))
            self.assertIsNone(book.carried_height)
            book.replay_height(24, True, (7, 50))
            self.assertEqual(book.carried_height, 60)

    def test_carried_height_window_and_priority(self):
        book = Coverage([SimpleNamespace(id=1, x=0, y=0)])
        def sample(t, stamp):
            height = book.replay_height(t, True, (stamp, 50))
            book.observe_bound(t, (0, 0), 1, None, height, "fls", None, None)
        sample(28.5, 0)
        self.assertEqual(book.carried_height, 60)
        sample(30, 0)
        self.assertEqual(book.rows()[0]["status"], "CARRIED")
        self.assertIn("估计覆盖 0 个", book.replay_report())
        self.assertIn("沿用读数估计 1", book.replay_report())
        sample(31, 0)
        self.assertIsNone(book.carried_height)
        sample(32, 32)
        sample(33.5, 32)
        self.assertEqual(book.rows()[0]["status"], "ESTIMATED")
        self.assertFalse(book.carried_only())

    def test_canopy_and_blind_lifts(self):
        for blind, pressed in ((True, False), (True, True), (False, False)):
            with self.subTest(blind=blind, pressed=pressed):
                world = SimWorld(obstacle=lambda w: not blind and w.time < 12)
                world.mounted = True
                nav = self.make_nav(world)
                nav.flight = FlightHeight()
                ticks = iter(range(100000))
                # 画面冻结不能证明撞墙；随机画面刷新也不能证明已经升高。
                if not blind:
                    # 定位有效时，树冠受阻仍有画面刷新；完全相同的帧由冻结用例覆盖。
                    nav.frame = lambda: np.full((180, 320), next(ticks) % 2, dtype=np.uint8)
                elif pressed:
                    nav.frame = lambda: np.zeros((180, 320), dtype=np.uint8)
                else:
                    nav.frame = lambda: np.random.default_rng(next(ticks)).integers(0, 255, (180, 320), dtype=np.uint8)
                nav.state = lambda: replace(world.state(), fix=not (blind and nav.remaining_index == 1 and 3 < world.time < 31))
                lifts = []
                restarts = []
                self.restart.side_effect = lambda: restarts.append(world.time)
                flat_end = []
                nav.camera_flat = lambda: (world.forward(False), world.sleep(4), flat_end.append(world.time))
                nav.climb = lambda seconds: (lifts.append((world.time, world.holding)), world.sleep(seconds))[-1]
                nav.descend = world.sleep
                nav.walk(self.route)
                if blind:
                    lifts = [(t, held) for t, held in lifts if 3 < t < 31]
                    self.assertEqual(len(lifts), 0 if pressed else 1)
                    if not pressed:
                        self.assertGreaterEqual(lifts[0][0], flat_end[0] + 7)
                        self.assertFalse(lifts[0][1])
                        self.assertTrue(any("悬停抬升未确认" in m for m in self.messages))
                    self.assertEqual(len(restarts), 1)
                    self.assertFalse(any(0 <= t - restarts[0] < 6 for t, _ in lifts))
                    self.assertEqual(nav.owner_lost_debt, 0)
                else:
                    self.assertTrue(any("顶住不动" in m for m in self.messages))

    def test_side_escape_after_lifts_fail(self):
        # 确认实际短退后左右各试一次，不额外抬升。
        from types import SimpleNamespace
        world = SimWorld()
        nav = self.make_nav(world)
        nav.flight = FlightHeight()
        nav.remaining_index = 3
        nav.owner_progress = 100.
        nav.owner_lost_debt = 0.
        calls = []
        nav.reverse = lambda seconds: calls.append(("back", seconds))
        nav._climb = lambda seconds, hover=False: (calls.append(("up", seconds, hover)), setattr(nav, "last_climb_m", seconds * 8))
        direction = [0.]
        def turn(angle):
            calls.append(("turn", round(angle)))
            direction[0] = angle
        nav.turn = turn
        nav.forward = lambda on: calls.append(("w", on))
        nav.sleep = lambda seconds: calls.append(("sleep", seconds))
        state = SimpleNamespace(located=True, heading=0., x=0., y=0., mounted=True, region="模拟")
        nav.state = lambda: SimpleNamespace(**(vars(state) | dict(y=10., heading=direction[0])))
        point = SimpleNamespace(x=0., y=-100.)  # 正前方
        self.assertTrue(nav._owner_side_escape(state, point, 1.))
        self.assertEqual(calls, [("w", False), ("back", 1.25), ("sleep", .25), ("sleep", .3),
                                 ("turn", -60), ("sleep", .25), ("w", True)]
                                + [("sleep", .5)] * 4 + [("w", False)])
        self.assertEqual(nav.owner_lost_debt, 0.)
        calls.clear()
        direction[0] = 0.
        self.assertTrue(nav._owner_side_escape(state, point, 1.))
        self.assertIn(("turn", 60), calls)  # 第二次换另一侧
        self.assertFalse(nav._owner_side_escape(state, point, 1.))  # 同一航点最多两次
        nav.remaining_index = 4
        self.assertTrue(nav._owner_side_escape(state, point, 1.))  # 换了航点重新计数
        self.assertFalse(nav._owner_side_escape(SimpleNamespace(located=True, heading=None, x=0., y=0.), point, 1.))

    def test_side_escape_requires_actual_turn_and_releases_on_lost_fix(self):
        state = SimpleNamespace(located=True, heading=0., region="模拟", x=0., y=0., mounted=True)
        back = SimpleNamespace(**(vars(state) | dict(y=10.)))
        turned = SimpleNamespace(**(vars(back) | dict(heading=300.)))
        for ok in (False, True):
            nav = self.make_nav(SimWorld())
            nav.flight, nav.remaining_index = FlightHeight(), 1
            nav.reverse, nav.turn, nav.sleep, nav.forward = Mock(), Mock(), Mock(), Mock()
            reads = [back, back, turned, SimpleNamespace(located=False)] if ok else [back]*6
            nav.state = Mock(side_effect=reads)
            self.assertTrue(nav._owner_side_escape(state, SimpleNamespace(x=0., y=-100.), 1))
            self.assertEqual([c.args[0] for c in nav.forward.call_args_list],
                             [False, True, False] if ok else [False, False])

    def test_high_wall_prefers_side_and_blind_rise_never_represses_forward(self):
        world = SimWorld()
        nav = self.make_nav(world)
        nav.flight = FlightHeight()
        nav.flight.replay_samples = ((-1., 65.), (-.5, 63.), (0., 62.))
        nav.remaining_index = 1
        nav._climb = Mock(return_value=True)
        nav.forward = Mock()
        self.assertFalse(nav._owner_wall_lift(1))
        nav._climb.assert_not_called()
        nav.forward.assert_called_once_with(False)
        world.sleep(2)
        nav.last_climb_m = 10.
        nav.owner_lost_debt = 0.
        self.assertTrue(nav._owner_wall_lift(1, blind=True))
        nav._climb.assert_called_once_with(2., hover=True, check_rise=True)
        self.assertEqual(nav.owner_lost_debt, 10.)
        self.assertFalse(any(c.args[0] for c in nav.forward.call_args_list))

    def test_static_arrow_requires_both_background_and_motion(self):
        from unittest.mock import patch
        start = SimpleNamespace(located=True, heading=0., region="模拟", x=0., y=0., mounted=True)
        back = SimpleNamespace(**(vars(start) | dict(y=10.)))
        point = SimpleNamespace(x=0., y=-100.)
        for mode, expected in (("valid", 3), ("wrong_way", 2), ("no_update", 1),
                               ("opposite", 0), ("partial", 0), ("lost", 0)):
            with self.subTest(mode=mode):
                nav = self.make_nav(SimWorld())
                nav.flight, nav.remaining_index = FlightHeight(), 3
                nav.frame, nav.forward, nav.turn, nav.sleep, nav.reverse = [Mock() for _ in range(5)]
                moved = SimpleNamespace(**(vars(back) | dict(heading=300., x=2. if mode=="wrong_way" else -2., y=9.)))
                if mode == "no_update":
                    moved = back
                turned = SimpleNamespace(**(vars(back) | dict(heading=moved.heading)))
                states = [back]*14 + [turned] + [moved]*6
                texture = np.random.default_rng(157).integers(0, 255, (45, 80), dtype=np.uint8)
                nav.frame = lambda: np.roll(texture, nav.forward.call_count, axis=1)
                if mode == "lost":
                    states[5] = SimpleNamespace(located=False)
                nav.state = Mock(side_effect=states)
                shifts = [52.]*8
                if mode == "partial":
                    shifts[3] = None
                if mode == "opposite":
                    shifts[1] = -52.
                with patch("src.kibo.route.turn_background"), patch("src.kibo.route.turn_response", side_effect=shifts):
                    self.assertTrue(nav._owner_side_escape(start, point, 1.))
                commands = [c.args[0] for c in nav.forward.call_args_list]
                self.assertFalse(commands[-1])
                self.assertEqual(commands.count(True), expected)
                if expected == 3:
                    self.assertEqual(sum(c.args[0] for c in nav.turn.call_args_list), -60)
                    self.assertEqual(sum(c.args[0] == .275 for c in nav.sleep.call_args_list), 4)

    def test_background_shift_needs_two_consistent_sides(self):
        import cv2
        from src.kibo.route import turn_background, turn_response
        im = np.random.default_rng(9).integers(0, 256, size=(360, 640), dtype=np.uint8)
        base = turn_background(im)
        # 用针孔模型的水平转动做正例，单纯平移两块前景不能给出转向确认。
        for yaw in (-8., 8.):
            for focal in (270., 320., 380.):
                k = np.array([[focal, 0., 320.], [0., focal, 180.], [0., 0., 1.]])
                rot = cv2.Rodrigues(np.array([0., np.deg2rad(-yaw), 0.]))[0]
                view = cv2.warpPerspective(im, k @ rot @ np.linalg.inv(k), (640, 360))
                shift = turn_response(base, turn_background(view))
                self.assertIsNotNone(shift)
                self.assertTrue(5 <= -shift / yaw <= 9)
        for dx in (-52, 52):
            shifted = np.roll(im, dx, axis=1)
            self.assertIsNone(turn_response(base, turn_background(shifted)))
            shifted[:, 258:382] = im[:, 258:382]
            self.assertIsNone(turn_response(base, turn_background(shifted)))
        self.assertIsNone(turn_response(base, base))
        one = im.copy()
        one[:, :300] = np.roll(im[:, :300], 52, axis=1)
        self.assertIsNone(turn_response(base, turn_background(one)))
        one[:, 340:] = np.roll(im[:, 340:], -52, axis=1)
        self.assertIsNone(turn_response(base, turn_background(one)))
        self.assertIsNone(turn_response(None, base))

    def test_side_escape_rechecks_position_before_advancing(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        state = SimpleNamespace(located=True, heading=0., region="A", x=0., y=0., mounted=True)
        for change in (dict(located=False), dict(heading=None), dict(region="B")):
            with self.subTest(change=change):
                nav = self.make_nav(SimWorld())
                nav.flight = FlightHeight()
                nav.remaining_index = 1
                nav.owner_progress = nav.owner_lost_debt = 0.
                nav.last_climb_m = 16.
                nav.state = lambda: SimpleNamespace(**(vars(state) | change))
                nav._climb, nav.reverse = Mock(), Mock()
                nav.turn, nav.forward, nav.sleep = Mock(), Mock(), Mock()
                self.assertTrue(nav._owner_side_escape(state, state, 1.))
                nav.forward.assert_called_once_with(False)
                nav.turn.assert_not_called()
                nav._climb.assert_not_called()
                self.assertEqual(nav.owner_lost_debt, 0.)

    def test_repayment_and_recorded_climb(self):
        world = SimWorld()
        nav = self.make_nav(world)
        nav.flight = FlightHeight()
        nav.owner_repay_at = nav.owner_progress = 50
        nav.owner_lost_debt = 24
        nav.owner_index = 0
        nav.owner_actions = [dict(_s=80, key="down")]
        nav._descend = Mock(side_effect=lambda seconds: seconds)
        for expected in (8, 0):
            nav.flight.visual_recent = world.time, 45
            self.assertTrue(nav._owner_lift_back(1))
            self.assertEqual(nav.owner_lost_debt, expected)
            self.assertFalse(nav._owner_lift_back(1))
        nav.flight.visual_median = 100
        self.assertTrue(nav._owner_settle(1))
        nav.owner_actions.append(dict(_s=100, key="up"))
        nav.owner_lost_debt = 24
        nav.flight.visual_recent = world.time, 50
        self.assertFalse(nav._owner_lift_back(1))
        self.assertEqual(nav.owner_lost_debt, 24)  # 主人要爬升：先不还，但不再清零
        world.sleep(20)
        nav.flight.visual_median = 70
        self.assertFalse(nav._owner_settle(1))  # 略偏高且前方有主人爬升：不降

    def test_visual_availability_expires_mid_interval(self):
        book = Coverage([])
        self.assertEqual(book.replay_height(10, True, (10, 50)), 50)
        self.assertIsNone(book.replay_height(30, True, (10, 50)))
        self.assertEqual((book.visual_seconds, book.air_seconds), (15, 20))

    def test_short_key_preserves_visual_history_and_forward_gain(self):
        world = SimWorld()
        nav = self.make_nav(world)
        nav.owner_route = self.route
        nav.owner_path = None
        nav.owner_index = nav.owner_progress = 0
        nav.owner_actions = [dict(_s=0, key="down", dur=.3)]
        nav.flight = FlightHeight()
        nav.flight.visual_recent = (0, 14)
        nav._descend = Mock()
        nav._climb = Mock()
        self.assertTrue(nav._owner_step(0, 0, 1))
        self.assertEqual(nav.flight.visual_epoch, 0)
        self.assertTrue(nav._owner_lift(1))
        nav._climb.assert_called_once_with(11 / 8)  # 补升秒数按 1.0.7 公式（实跑 2026-12-12 ×1.5 后森林里太低）

    def test_settle_gate_yields_to_climbs_and_long_descents(self):
        # Claude：2026-12-12 弗利斯第 3 段「偏高」降 2 秒后紧接主人降 4.5 秒落地被困；短下降照旧不拦。
        nav = self.make_nav(SimWorld())
        nav.owner_index = nav.owner_progress = 0
        for actions, expected in (([dict(_s=30, key="down", dur=.7)], False),
                                  ([dict(_s=30, key="down", dur=4.5)], True),
                                  ([dict(_s=30, key="up", dur=.4)], True),
                                  ([dict(_s=90, key="down", dur=4.5)], False)):
            with self.subTest(actions=actions):
                nav.owner_actions = actions
                gate = (nav._owner_key_ahead(1, key="up")
                        or nav._owner_key_ahead(1, key="down", min_dur=1.5))
                self.assertEqual(gate, expected)

    def test_refused_scan_is_discarded(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        sample = SimpleNamespace(region="模拟", x=10, y=20)
        service = Mock()
        task = SimpleNamespace(_notice_due=0, _owner_replay=True, _switch_count=0,
                               _switch_refused=False, _fed_notice=False, _pressed={"w"},
                               _holding=True, _last_digit=("2", 0), _pending_scan=(service, sample),
                               ocr=Mock(return_value=[SimpleNamespace(name="当前无法切换角色")]),
                               log_info=Mock())
        KiboRouteTask._route_notice(task, sample)
        service.record_scan.assert_not_called()
        self.assertIsNone(task._pending_scan)
        self.assertIn("上次数字键 2", task.log_info.call_args.args[0])
        task._notice_due = 0
        task._pending_scan = service, sample
        task.ocr.return_value = []
        KiboRouteTask._route_notice(task, sample)
        service.record_scan.assert_called_once_with(sample)
