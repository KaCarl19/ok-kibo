import unittest
from threading import Event
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo.route import FlightHeight, Navigator, TouchProbe, Waypoint
from src.tasks.KiboRouteTask import KiboRouteTask


class TouchProbeTest(unittest.TestCase):
    def setUp(self):
        self.flight = FlightHeight(height=40)
        self.probe = TouchProbe()
        self.sample = NS(x=0, y=0, heading=90, m_per_px=1, located=True, region="xysg", mounted=True)
        self.book = NS(targets={1: (40, 0)}, scanned=set(), estimate=NS(scanned={1}))
        self.route = NS(region="xysg", waypoints=[Waypoint(150, 0)])
        self.task = Mock(_transfer_pending=False)
        self.task._tap.side_effect = lambda key, duration: duration
        self.task._in_combat.return_value = False
        self.task._loading_screen.return_value = False
        self.task._landed.return_value = False
        self.clock = 100.
        self.task.sleep.side_effect = self.advance
        self.task._visual_height_tick.return_value = None
        self.nav = NS(turn=Mock(), flight=self.flight, state=lambda: self.sample, takeoff_pending=False, wall_sample=None)
        self.nav._climb = Navigator._climb.__get__(self.nav)
        self.nav.climb = lambda seconds: self.task._tap("space", seconds)
        self.nav.route_event = Mock()
        self.nav.last_route_position = ("xysg", 0, 0)
        self.nav.clock = lambda: self.clock

    def advance(self, seconds):
        self.clock += seconds

    def run_probe(self):
        with patch("src.kibo.no_go.zones", return_value=[]), patch("src.tasks.KiboRouteTask.time.monotonic", side_effect=lambda: self.clock):
            return KiboRouteTask._touch_probe(self.task, self.probe, self.nav, self.sample,
                                             self.route, 0, self.book)

    def test_gate(self):
        f, p = self.flight, self.probe
        self.assertTrue(p.ready(100, f))
        f.ground_level = 2
        p.observe(92, True, None)
        self.assertFalse(p.ready(99.99, f))
        self.assertTrue(p.ready(100, f))
        p.observe(100, True, 20)
        self.assertFalse(p.ready(110, f))
        f.ground_level = None
        for ground, last, attempts, misses, ready in [
            (75, 60, 5, 1, True), (75.01, 60, 0, 0, False), (75, 60.01, 0, 0, False),
            (75, 60, 6, 0, False), (75, 60, 0, 2, False)
        ]:
            f.ground_time, p.last, p.attempts, p.misses = ground, last, attempts, misses
            self.assertEqual(p.ready(100, f), ready)

    def test_target_bounds(self):
        from src.kibo.route import PROBE_LOOKAHEAD_M as L
        for xy, expected in [((-1, 0), False), ((L + 1, 0), False), ((L, 100), True),
                             ((L - 1, 101), False)]:
            self.book.targets[1] = xy
            self.assertEqual(self.probe.target_ahead(self.sample, self.route.waypoints, self.book), expected)
        self.book.targets[1] = (40, 0)
        self.book.scanned.add(1)
        self.assertFalse(self.run_probe())

    def test_zone(self):
        area = Mock()
        area.crosses.return_value = True
        self.assertFalse(self.probe.safe_ahead(self.sample, [area]))
        a, b = area.crosses.call_args.args
        self.assertEqual(a, (0, 0))
        self.assertAlmostEqual(b[0], 40)
        self.assertAlmostEqual(b[1], 0)

    def test_zone_after_bend(self):
        area = Mock()
        area.crosses.side_effect = lambda a, b: b[1] >= 14
        self.assertFalse(self.probe.safe_ahead(self.sample, [area], [Waypoint(25, 0), Waypoint(25, 80)]))
        self.assertEqual(area.crosses.call_args.args, ((25, 0), (25, 15)))

    def test_water_surface(self):
        self.flight.down = 8
        with patch("src.tasks.KiboRouteTask.over_water", return_value=True),                 patch("src.tasks.KiboRouteTask.approved_terrain", return_value=None):
            self.assertTrue(self.run_probe())
        rows = [c.kwargs for c in self.task._recorder.flight.call_args_list]
        self.assertEqual(rows[-1]["probe_result"], "下探到水面")
        self.assertEqual(self.flight.height, 0.)
        self.assertEqual(self.flight.ground_time, self.clock)
        self.assertEqual(self.probe.misses, 0)
        self.assertEqual(self.flight.cruise_bias, {})
        self.task._tap.assert_not_called()
        self.assertTrue(self.nav.takeoff_pending)

    def test_timeout(self):
        self.flight.down = 5
        self.sample.heading = 0
        self.task._visual_height_tick.return_value = 18
        def moving():
            self.sample.x += 1
            self.advance(.08)
            return self.sample
        self.nav.state = moving
        self.assertTrue(self.run_probe())
        self.task.send_key_down.assert_called_once_with("ctrl")
        self.task.send_key_up.assert_called_once_with("ctrl")
        from src.tasks.KiboRouteTask import PROBE_DEPTH_M, PROBE_MAX_SECONDS
        held = min(PROBE_MAX_SECONDS, PROBE_DEPTH_M / self.flight.down)
        self.assertAlmostEqual(self.clock, 100 + held)
        # 没触地只补 10 米，不再爬回原高度（实跑 2026-12-10）
        self.task._tap.assert_called_once_with("space", 10. / self.flight.up)
        self.assertAlmostEqual(self.flight.height, 10.)
        self.assertEqual(self.flight.cruise_bias, {})
        rows = [c.kwargs for c in self.task._recorder.flight.call_args_list]
        self.assertEqual(rows[-1]["probe_result"], "下探未触地")
        self.assertAlmostEqual(rows[-1]["held_seconds"], held)
        from src.tasks.KiboRouteTask import PROBE_HOVER
        self.assertEqual(self.nav.turn.call_count, 0 if PROBE_HOVER else len(rows)-1)  # 悬停下探不转向
        for i, row in enumerate(rows[:-1], 1):
            self.assertEqual((row["probe"], row["x"], row["y"], row["ctrl"], row["landed"],
                              row["visual_height"]), (True, i, 0, True, False, 18))
            self.assertAlmostEqual(row["height"], max(0, 40 - (i*.2 + .08)*5))
        self.assertTrue(self.nav.takeoff_pending)
        self.assertEqual(self.probe.misses, 1)
        self.assertEqual(self.flight.grounded, 0)
        self.assertIsNone(self.flight.ground_time)

    def test_ground(self):
        self.task._landed.return_value = True
        self.probe.misses = 1
        with patch("src.tasks.KiboRouteTask.approved_terrain", return_value=None):
            self.assertTrue(self.run_probe())
        self.assertEqual((self.flight.height, self.flight.grounded, self.probe.misses), (0, 1, 0))
        self.assertEqual(self.flight.cruise_bias, {("xysg", False): -8.})
        self.assertEqual(self.flight.cruise_height, 0.)
        self.assertIsNotNone(self.flight.ground_time)
        self.task._takeoff_if_landed.assert_called_once_with(self.sample, confirmed=True)

    def test_takeoff_retry_preserves_touch_timestamp(self):
        task = self.task
        task._flight = self.flight
        task._holding = False
        task._landed_tries = 0
        task._landed_check = 0
        task._probe_ground_recorded = True
        self.flight.grounded = 1
        self.flight.ground_time = 10
        task._landed.side_effect = [None, False]
        self.assertFalse(KiboRouteTask._takeoff_if_landed(task, self.sample, now=20, confirmed=True))
        self.assertTrue(self.flight.awaiting_takeoff)
        task._landed_check = 0
        self.assertTrue(KiboRouteTask._takeoff_if_landed(task, self.sample, now=22))
        self.assertEqual((self.flight.grounded, self.flight.ground_time), (1, 10))
        self.assertFalse(self.flight.awaiting_takeoff)

    def test_abort(self):
        from src.tasks.KiboRouteTask import PROBE_HOVER
        for reason in ("loading", "lost", "boss") + (() if PROBE_HOVER else ("wall",)):  # 悬停下探不做撞墙判断
            with self.subTest(reason=reason):
                self.setUp()
                if reason == "loading":
                    self.task._loading_screen.side_effect = [False, True]
                elif reason == "boss":
                    self.task._in_combat.side_effect = [False, True]
                elif reason == "lost":
                    self.nav.state = lambda: NS(located=False)
                else:
                    self.nav.wall_sample = True
                with patch("src.tasks.KiboRouteTask.WallSense") as wall, patch("src.tasks.KiboRouteTask.thumbnail"):
                    wall.return_value.update.return_value = True
                    self.assertTrue(self.run_probe())
                self.task._tap.assert_not_called()
                self.task.send_key_up.assert_called_once_with("ctrl")
                self.assertFalse(self.nav.takeoff_pending)
                self.assertIsNone(self.flight.ground_time)
                self.task._takeoff_if_landed.assert_not_called()

    def test_leaves_segment(self):
        from src.tasks.KiboRouteTask import PROBE_HOVER
        for xy in [(20, 41)] + ([] if PROBE_HOVER else [(151, 0)]):  # 悬停下探过点不中止
            with self.subTest(xy=xy):
                self.nav.state = lambda: NS(**(vars(self.sample) | dict(x=xy[0], y=xy[1])))
                self.assertTrue(self.run_probe())
                self.assertEqual(self.task._recorder.flight.call_args.kwargs["probe_result"], "下探中止")
                self.assertFalse(self.nav.takeoff_pending)
                self.setUp()

    def test_deadline_releases_during_blocked_ocr(self):
        released = Event()
        self.task._pressed = {"ctrl"}
        self.task._force_release.side_effect = lambda key: released.set()
        self.task._landed.side_effect = lambda: released.wait(2)
        with patch("src.kibo.no_go.zones", return_value=[]), patch(
                "src.tasks.KiboRouteTask.PROBE_MAX_SECONDS", .1):
            self.assertTrue(KiboRouteTask._touch_probe(self.task, self.probe, self.nav, self.sample,
                                                     self.route, 0, self.book))
        self.task._force_release.assert_called_once_with("ctrl")
        self.assertEqual(self.task._recorder.flight.call_args.kwargs["probe_result"], "下探未触地")
        self.assertIsNone(self.flight.ground_time)

    def test_exception_releases_ctrl(self):
        self.nav.state = Mock(side_effect=RuntimeError("定位失败"))
        with self.assertRaises(RuntimeError):
            self.run_probe()
        self.task.send_key_up.assert_called_once_with("ctrl")
        self.assertAlmostEqual(self.flight.height, 40 - .2*self.flight.down)

    def test_transfer_guard(self):
        self.task._transfer_pending = True
        self.assertFalse(self.run_probe())
        self.task._tap.assert_not_called()
