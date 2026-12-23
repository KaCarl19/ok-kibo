import unittest
from unittest.mock import Mock, call, patch

from src.kibo.route import FlightHeight, Navigator, Route, Stuck, Waypoint
from src.kibo.route_sim import SimWorld


class Replay118Test(unittest.TestCase):
    def setUp(self):
        w = self.world = SimWorld()
        w.mounted = True
        self.nav = Navigator(w.state, Mock(), w.forward, w.recover, w.sleep,
                             lambda: w.time, Mock(), tick=.25, flight=FlightHeight(),
                             climb=w.sleep, descend=w.sleep)
        self.route = Route("回放", "模拟", [Waypoint(0, -176), Waypoint(0, -280)], replay=True)

    def test_far_segment_transfer(self):
        n = self.nav
        n.flight.teleport_pending = True
        seen = []
        n._owner_settle = lambda scale: seen.append(self.world.y) or False
        n.walk(self.route, teleported=True)
        self.assertFalse(n.owner_retry_start)
        self.assertAlmostEqual(n.flight.height, 60)
        self.assertLessEqual(seen[0], -116)

    def test_stall_resets_three_seconds(self):
        n = self.nav
        n.owner_motion = None
        for t, x in enumerate([0, 4, 8, 8, 12, 16, 20]):
            self.assertEqual(n._owner_rejoined(t, x, 0, 1, 60), t == 6)

    def test_repress_before_each_lift(self):
        n = self.nav
        events = Mock()
        n.forward, n.sleep, n._climb = events.forward, events.sleep, events.climb
        n.remaining_index = 0
        for rejoin, duration in [(True, 4.), (False, 2.)]:
            n.owner_rejoining = rejoin
            events.reset_mock()
            self.assertTrue(n._owner_wall_lift(1))
            self.assertEqual(events.mock_calls[:4], [call.forward(False), call.sleep(.3),
                                                   call.forward(True), call.climb(duration)])

    def test_boss_before_or_after_coast(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = Mock(_bosses={"模拟": [(0, 0)]}, _transfer_pending=False)
        task._in_combat.return_value = False
        n = self.nav
        for calibrating in (False, True):
            n.owner_calibrating = calibrating
            for x in (13, 62):
                self.world.x = x
                task.sleep.side_effect = lambda _: setattr(self.world, "x", 59)
                with patch("src.tasks.KiboRouteTask.probe_avoided", return_value=False), patch(
                        "src.tasks.KiboRouteTask.over_water", return_value=False):
                    self.assertFalse(KiboRouteTask._owner_touch(task, n))
        task._descend_probe.assert_not_called()
        task.log_info.assert_any_call("回放：附近有地区首领，跳过落地校准")

    def test_combat_denial_skips_retreat(self):
        self.world.mounted = False
        n = self.nav
        n.owner_in_combat = lambda: True
        n.initial_denial = True
        n._retreat = Mock(return_value=False)
        with self.assertRaises(Stuck):
            n.walk(self.route, teleported=True)
        n._retreat.assert_not_called()

