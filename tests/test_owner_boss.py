"""回放路过地区首领：先爬高一次，近处不照做录制的下降（纯逻辑，不接游戏）。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from src.kibo import route
from src.kibo.route import Navigator, Route, Waypoint


class OwnerBossTest(unittest.TestCase):
    def nav(self, actions, boss):
        r = Route("t", "xysg", [Waypoint(0, 0), Waypoint(600, 0)], actions=actions)
        n = Navigator.__new__(Navigator)
        n.owner_actions, n.owner_index = route.owner_actions_for(r), 0
        n.owner_route, n.owner_path, n.owner_cum, n.owner_progress = r, None, None, 0.
        n.remaining_index = 1
        n.forward, n.log = Mock(), Mock()
        n._climb, n._descend = Mock(return_value=True), Mock()
        n._owner_forget_height = Mock()
        n.owner_boss = boss
        n.flight = SimpleNamespace(replay_samples=(), down=8.)
        n.clock = lambda: 100.
        return n

    def test_lifts_once_per_boss_then_replays_normally(self):
        spot = (400., 0.)
        n = self.nav([], lambda region, x, y, scale: (abs(spot[0] - x) * scale, spot))
        self.assertFalse(n._owner_step(100, 0, 1.))
        n._climb.assert_not_called()
        self.assertTrue(n._owner_step(400 - route.OWNER_BOSS_LIFT_M + 1, 0, 1.))
        n._climb.assert_called_once_with(route.OWNER_BOSS_LIFT_S)
        n.forward.assert_called_with(True)
        self.assertFalse(n._owner_step(400 - route.OWNER_BOSS_LIFT_M + 5, 0, 1.))
        n._climb.assert_called_once()

    def test_recorded_descent_near_boss_is_skipped_but_far_one_runs(self):
        spot = (200., 0.)
        actions = [{"x": 150, "y": 0, "key": "down", "dur": 1.0}, {"x": 500, "y": 0, "key": "down", "dur": .5}]
        n = self.nav(actions, lambda region, x, y, scale: (abs(spot[0] - x) * scale, spot))
        n._boss_lifted = {spot}
        self.assertFalse(n._owner_step(150, 0, 1.))
        n._descend.assert_not_called()
        self.assertEqual(n.owner_index, 1)
        self.assertEqual(n._boss_debt, 1.0)
        # 没有新鲜高度读数：放弃补回，照常执行后面的录制下降。
        self.assertTrue(n._owner_step(500, 0, 1.))
        n._descend.assert_called_once_with(.5, cruise=True)
        self.assertEqual(n._boss_debt, 0.)

    def test_payback_after_leaving_boss_is_half_and_capped(self):
        spot = (200., 0.)
        n = self.nav([], lambda region, x, y, scale: (abs(spot[0] - x) * scale, spot))
        n._boss_lifted = {spot}
        n._boss_debt = 5.0
        n.flight.replay_samples = ((99.5, 60.),)
        self.assertFalse(n._owner_step(250, 0, 1.))          # 还在首领范围内，不补
        n._descend.assert_not_called()
        self.assertTrue(n._owner_step(400, 0, 1.))
        n._descend.assert_called_once_with(route.OWNER_BOSS_PAYBACK_S, cruise=True)
        self.assertFalse(n._owner_step(420, 0, 1.))
        n._descend.assert_called_once()

    def test_payback_refuses_when_too_low(self):
        spot = (200., 0.)
        n = self.nav([], lambda region, x, y, scale: (abs(spot[0] - x) * scale, spot))
        n._boss_lifted = {spot}
        n._boss_debt = 2.0
        n.flight.replay_samples = ((99.5, route.OWNER_FLOOR_M + 4.),)
        self.assertFalse(n._owner_step(400, 0, 1.))
        n._descend.assert_not_called()
        self.assertEqual(n._boss_debt, 0.)

    def test_payback_waits_for_known_exit_even_after_probe_loss(self):
        n = self.nav([], None)
        n._boss_debt = 2.
        n.flight.replay_samples = ((99.5, 45.),)
        for boss, protected in ((None, False), ((120., "a"), False), ((121., "a"), True)):
            self.assertFalse(n._owner_boss_payback(boss, protected))
            self.assertEqual(n._boss_debt, 2.)
            n._descend.assert_not_called()
        self.assertTrue(n._owner_boss_payback((121., "a"), False))
        n._descend.assert_called_once_with(1., cruise=True)

    def test_payback_must_finish_strictly_above_floor_with_fresh_height_and_valid_speed(self):
        for height, stamp, speed in ((route.OWNER_FLOOR_M + 8., 99.5, 8.),
                                     (60., 0., 8.), (60., 101., 8.),
                                     (60., 99.5, float("nan")), (60., 99.5, 0.)):
            with self.subTest(height=height, stamp=stamp, speed=speed):
                n = self.nav([], None)
                n._boss_debt = 2.
                n.flight.down = speed
                n.flight.replay_samples = ((stamp, height),)
                self.assertFalse(n._owner_boss_payback((121., "a"), False))
                n._descend.assert_not_called()
                self.assertEqual(n._boss_debt, 0.)

    def test_recorded_climb_near_boss_still_runs(self):
        spot = (200., 0.)
        n = self.nav([{"x": 150, "y": 0, "key": "up", "dur": 1.0}],
                     lambda region, x, y, scale: (abs(spot[0] - x) * scale, spot))
        n._boss_lifted = {spot}
        self.assertTrue(n._owner_step(150, 0, 1.))
        n._climb.assert_called_once()

    def test_missing_or_broken_probe_changes_nothing(self):
        def broken(*_args):
            raise RuntimeError("没有点位")

        for probe in (None, broken, lambda *_a: None, lambda *_a: ("近", (0, 0)), lambda *_a: (float("nan"), (0, 0))):
            with self.subTest(probe=probe):
                n = self.nav([{"x": 150, "y": 0, "key": "down", "dur": 1.0}], probe)
                self.assertTrue(n._owner_step(150, 0, 1.))
                n._descend.assert_called_once()
                n._climb.assert_not_called()


if __name__ == "__main__":
    unittest.main()
