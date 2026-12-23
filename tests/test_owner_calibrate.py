import unittest
from unittest.mock import Mock, patch

from src.kibo.route import Navigator, OWNER_CAL_FALLBACK_M


class CalibrationTest(unittest.TestCase):
    def test_valley_approach_reserves_room_to_relaunch(self):
        from src.kibo.route import Route
        for name, gap, duration, allowed in [
                ("full-xysg-03", 74, 1.9, False), ("full-xysg-03", 100, 1.5, False),
                # #121：普通长爬升（<3.5 秒）前 100 米、崖壁级（≥3.5 秒）前 200 米内暂停校准。
                ("full-xysg-03", 101, 1.9, True), ("full-xysg-03", 74, .7, True),
                ("full-xysg-02", 74, 1.9, False), ("full-xysg-02", 200, 1.9, True),
                ("full-xysg-02", 400, 4.0, False), ("full-xysg-02", 401, 4.0, True)]:
            self.setUp()
            n = self.n
            n.owner_route = Route(name, "xysg")
            n.owner_actions = [dict(key="up", dur=duration, _s=n.owner_progress+gap/2)]
            self.assertEqual(n._owner_calibrate(2.), allowed)
            self.assertEqual(n.owner_touch.called, allowed)

    def test_valley_calibration_needs_distance_after_climb(self):
        from src.kibo.route import Route
        for name, gap, duration, allowed in [
                ("full-xysg-03", 37, 1.9, False), ("full-xysg-03", 60, 1.9, True),
                # #116 起，所有回放路线在长爬升后走满 60 米才恢复校准。
                ("full-xysg-03", 37, .7, True), ("full-xysg-02", 37, 1.9, False)]:
            self.setUp()
            n = self.n
            n.owner_route = Route(name, "xysg")
            n.owner_actions = [dict(key="up", dur=duration, _s=n.owner_progress-gap/2)]
            n.owner_index = 1
            self.assertEqual(n._owner_calibrate(2.), allowed)

    def test_retry_transfer_keeps_mid_route_takeoff(self):
        from src.kibo.route import FlightHeight, Route, Waypoint
        from src.kibo.route_sim import SimWorld
        for retry, expected in [(True, 22), (False, 8)]:
            world = SimWorld()
            world.mounted = True
            flight = FlightHeight(teleport_pending=True, retry_transfer=retry)
            nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep, lambda: world.time,
                            Mock(), flight=flight, climb=world.sleep, descend=world.sleep, tick=.25)
            nav.walk(Route("续跑", "模拟", [Waypoint(0, 0), Waypoint(0, -90)], replay=True), teleported=True)
            self.assertAlmostEqual(flight.height, expected)
            self.assertFalse(flight.retry_transfer)

    def test_valley_start_height_is_specific_to_second_recorded_route(self):
        from src.kibo.route import Route
        n = self.n
        n.owner_progress = 0.
        for name, region, actions, goal in [
                ("full-xysg-02", "xysg", [{}], 22), ("full-xysg-03", "xysg", [{}], 8),
                ("full-xysg-02", "fls", [{}], 8), ("full-xysg-02", "xysg", [], 8),
                ("自录", "xysg", [{}], 8)]:
            n.owner_route = Route(name, region, actions=actions)
            n.owner_cal_goal = None
            self.assertEqual(n._owner_takeoff_goal(), goal)
            n.owner_cal_goal = 12
            self.assertEqual(n._owner_takeoff_goal(), 12)

    def setUp(self):
        n = self.n = Navigator.__new__(Navigator)
        n.owner_replay = True
        n.owner_touch = Mock(return_value=True)
        n.owner_actions, n.owner_index = [], 0
        n.owner_heights = []
        n.owner_progress, n.owner_cum = 200., [0., 500.]
        n.owner_takeoff_s = 25.
        n.owner_cal_count = n.owner_cal_retry_s = n.owner_cal_s = 0
        n.clock = lambda: 100.
        n.owner_cal_unsafe_t = n.last_climb_end = 0.
        n.takeoff_pending = False

    def test_distance_and_end(self):
        for s in (199, 471):
            self.n.owner_progress = s
            self.assertFalse(self.n._owner_calibrate(2))
        self.n.owner_touch.assert_not_called()

    def test_key(self):
        for key in ("up", "down"):
            self.n.owner_actions = [{"_s": 230, "key": key, "dur": 1.5}]
            self.assertFalse(self.n._owner_calibrate(2))

    def test_high(self):
        self.n.owner_heights = [(200, 31)] * 3
        self.assertFalse(self.n._owner_calibrate(2))

    def test_retry(self):
        n = self.n
        n.owner_touch.side_effect = [False, True]
        self.assertFalse(n._owner_calibrate(2))
        n.owner_progress = 239
        self.assertFalse(n._owner_calibrate(2))
        self.assertEqual(n.owner_cal_count, 0)
        n.owner_progress = 240
        self.assertTrue(n._owner_calibrate(2))
        self.assertFalse(n._owner_calibrate(2))
        self.assertEqual(n.owner_cal_count, 1)

    def test_limit(self):
        self.n.owner_cal_count = 14
        self.assertFalse(self.n._owner_calibrate(2))

    def test_cooldown(self):
        for field in ("owner_wall_t", "owner_lift_t", "owner_cal_unsafe_t", "last_climb_end"):
            with patch.object(self.n, field, 93., create=True):
                self.assertFalse(self.n._owner_calibrate(2))

    def test_takeoff(self):
        n = self.n
        self.assertEqual(n._owner_takeoff_goal(), 22)
        n.owner_progress = 0
        self.assertEqual(n._owner_takeoff_goal(), 8)
        def touch():
            n.takeoff_pending = True
            return True
        n.owner_touch = touch
        n.owner_cum = [0, 1200]
        for s, height, goal in [(200, 15, 15), (400, None, OWNER_CAL_FALLBACK_M), (600, 3, 8), (800, 30, 30)]:
            n.owner_progress = s
            n.owner_heights = [] if height is None else [(s, height)] * 3
            self.assertTrue(n._owner_calibrate(2))
            self.assertEqual(n._owner_takeoff_goal(), goal)

    def test_walk_consumes_goal_once(self):
        from src.kibo.route import FlightHeight, Route, Waypoint
        from src.kibo.route_sim import SimWorld
        world = SimWorld()
        world.mounted = True
        flight = FlightHeight(target=50)
        nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep, lambda: world.time,
                        Mock(), flight=flight, climb=world.sleep, descend=world.sleep, tick=.25)

        def touch():
            world.forward(False)
            flight.height = 0.
            nav.takeoff_pending = True
            return True

        nav.owner_touch = touch
        nav.walk(Route("t", "模拟", [Waypoint(0, 0), Waypoint(0, -550)], replay=True))
        self.assertEqual(nav.owner_cal_count, 1)
        self.assertGreaterEqual(nav.owner_takeoff_s, 350)
        self.assertAlmostEqual(flight.height, OWNER_CAL_FALLBACK_M)
        self.assertIsNone(nav.owner_cal_goal)
        self.assertEqual(nav._owner_takeoff_goal(), 22)

    def test_short_down_only(self):
        self.n.owner_actions = [{"_s": 210, "key": "down", "dur": 1.49}]
        self.assertTrue(self.n._owner_calibrate(2))

    def test_abort_recovery(self):
        from src.kibo.route import FlightHeight
        from src.tasks.KiboRouteTask import KiboRouteTask
        # #121 起，下探中止按校准目标回升 min(目标, 已降距离)；无主人读数目标 10 米，不足一秒也补回。
        for seconds, expected in [(.99, 7.92), (1., 8), (7.8, 18)]:
            self.setUp()
            n = self.n
            n.flight = FlightHeight(height=3., climb_gain=1.25)
            n.climb = Mock(return_value=None)
            n.route_event, n.last_route_position = Mock(), ("fls", 1, 2)
            n.record_flight = None
            sample = Mock(located=True, mounted=True, region="fls", x=1, y=2, m_per_px=2.)
            n.state = lambda: sample
            task = Mock(_transfer_pending=False)
            task._in_combat.return_value = False
            task._descend_probe.return_value = ("下探中止", seconds, sample)
            n.owner_touch = lambda: KiboRouteTask._owner_touch(task, n)
            with patch("src.tasks.KiboRouteTask.probe_avoided", return_value=False), patch(
                    "src.tasks.KiboRouteTask.over_water", return_value=False):
                self.assertTrue(n._owner_calibrate(2))
            self.assertAlmostEqual(n.flight.height, 3 + expected)
            self.assertEqual(n.climb.call_count, int(expected > 0))
            task._hold_forward.assert_called_with(True)
            self.assertIsNone(n.owner_cal_goal)

    def probe(self, calibration, static, *, drift=0., combat=False, recorder=None):
        from src.kibo.route import FlightHeight
        from src.tasks.KiboRouteTask import KiboRouteTask
        from contextlib import nullcontext
        from test_descent_stall import scene
        task = Mock(_fly_only=False, _child=None, _recorder=recorder, _debug=None)
        task._loading_screen.return_value = task._landed.return_value = False
        task._in_combat.return_value = combat
        task.next_frame.return_value = scene(0)
        n = self.n
        n.wall_sample = None
        n.owner_calibrating = calibration
        n.flight = FlightHeight(height=100.)
        start = Mock(located=True, mounted=True, region="fls", x=1, y=2, m_per_px=2.)
        n.state = Mock(return_value=Mock(located=True, mounted=True, region="fls", x=1+drift/2, y=2, m_per_px=2.))
        now = [0.]
        def sleep(dt):
            now[0] += dt
        task.sleep = sleep
        with patch("src.tasks.KiboRouteTask.time") as clock, patch("src.tasks.KiboRouteTask.Timer"), patch(
                "src.tasks.KiboRouteTask.over_water", return_value=False), patch(
                "src.kibo.descent_stall.DescentStall.update", return_value=False) if not static else nullcontext():
            clock.monotonic.side_effect = lambda: now[0]
            return KiboRouteTask._descend_probe(task, n, start, "fls")[:2]

    def test_probe_records_drift_and_combat_separately(self):
        for drift, combat, reason in [(5.21, True, "偏离标定点 5.21 米"), (1., True, "战斗"), (5., False, None)]:
            with self.subTest(drift=drift):
                rec = Mock(probe_count=0)
                result, _ = self.probe(True, True, drift=drift, combat=combat, recorder=rec)
                self.assertEqual(result, "下探中止" if reason else "下探已触地")
                fields = [c.kwargs for c in rec.flight.call_args_list if c.kwargs.get("ctrl")][-1]
                self.assertAlmostEqual(fields["probe_drift_m"], drift)
                self.assertEqual(fields["probe_reject"], reason)

    def test_static_landing(self):
        result, held = self.probe(True, True)
        self.assertEqual(result, "下探已触地")
        self.assertLess(held, 12)

    def test_calibration_timeout_only(self):
        self.assertEqual(self.probe(True, False), ("下探未触地", 12.))
        self.assertEqual(self.probe(False, True), ("下探未触地", 22.))
