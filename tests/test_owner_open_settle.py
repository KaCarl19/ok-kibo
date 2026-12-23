"""GPT 119：主人回放补降，全部使用合成数据。"""
import unittest
from unittest.mock import Mock, patch

from src.kibo import route as r


class OpenSettleTest(unittest.TestCase):
    def nav(self):
        n = r.Navigator.__new__(r.Navigator)
        n.clock = Mock(return_value=100.)
        n.forward, n.log, n.sleep, n._climb = Mock(), Mock(), Mock(), Mock()
        n.owner_touch = Mock(side_effect=AssertionError("unexpected landing"))
        n.descend, n.cruise_descend, n.record_flight = Mock(return_value=1.), Mock(), Mock()
        n.flight = r.FlightHeight()
        n.flight.replay_samples = ((96, 44), (98, 46), (100, 48))
        n.owner_replay, n.takeoff_pending = True, False
        n.owner_route = r.Route("test", "fake", [r.Waypoint(0, 0), r.Waypoint(1000, 0)])
        n.owner_path, n.owner_cum = [(0, 0), (1000, 0)], [0., 1000.]
        n.owner_progress, n.remaining_index = 400., 1
        n.owner_heights = [(400, 20)]
        n.owner_actions, n.owner_index = [], 0
        n._owner_open_mask = (("test", id(n.owner_cum)), [(400, False, 0)])
        return n

    def test_148_steps_are_not_in_production(self):
        for values in ((37, 32, 35, 44, 35), (34, 40, 35, 36, 45, 40)):
            n = self.nav()
            n.last_route_position = ("fake", 400, 0)
            n.owner_heights = [(380., 16.), (455., 18.)]
            n.flight.replay_samples = tuple((101-len(values)+i, v) for i,v in enumerate(values))
            self.assertFalse(n._owner_open_settle(1))
            n.descend.assert_not_called()

    def test_recent_low_veto_until_new_measurement(self):
        samples = ((92.,53.), (97.,21.), (100.,54.))
        for now in (100.,102.9):
            self.assertEqual(r.owner_open_low(samples, now, 28), (None, "近期测高低于目标"))
        self.assertEqual(r.owner_open_low(samples+((101.,52.),),101.,28), (52., None))

    def test_no_ctrl_on_recent_conflict(self):
        n = self.nav()
        n.flight.replay_samples = ((96.,50.), (98.,17.), (100.,49.))
        self.assertFalse(n._owner_open_settle(1))
        n.descend.assert_not_called()
        n.forward.assert_not_called()

    def test_hover_and_feedback(self):
        n = self.nav()
        n.owner_lost_debt = 12
        n._descend = Mock(wraps=n._descend)
        self.assertTrue(n._owner_open_settle(1))
        n.forward.assert_called_once_with(True)
        n._descend.assert_called_once_with(1.5)
        n.descend.assert_called_once_with(1.5)
        n.cruise_descend.assert_not_called()
        n.owner_touch.assert_not_called()
        self.assertEqual((n.owner_open_count, n.owner_lost_debt, n.flight.replay_samples), (1, 4, ()))
        n.record_flight.assert_called_once_with(open_settle_held=1., open_settle_low=44, open_settle_target=28)

    def test_guards(self):
        for attr, value in [
            ("owner_replay", False), ("takeoff_pending", True), ("flight", None),
            ("owner_floor_back", (450, 8)), ("owner_open_count", r.OWNER_OPEN_LIMIT),
            ("owner_wall_t", 91), ("owner_lift_t", 91), ("owner_cal_unsafe_t", 91),
            ("last_climb_end", 91), ("owner_open_t", 96), ("owner_settle_t", 96),
            ("owner_ridge_drop_at", 310), ("_valley_ridge", Mock(return_value=1)),
            ("owner_heights", [(480, 31)]),  # 目标 37，只有 48 达标
        ]:
            with self.subTest(attr=attr):
                n = self.nav()
                setattr(n, attr, value)
                self.assertFalse(n._owner_open_settle(1))
                n.log.assert_not_called()
        with patch.object(r, "OWNER_OPEN_LIMIT", 0):
            self.assertFalse(self.nav()._owner_open_settle(1))

    def test_samples(self):
        for samples in [((94, 44), (95, 46), (96, 48)), ((87, 44), (99, 46), (100, 48)),
                        ((99, 44), (100, 46)), ((96, 44), (99, 46), (100, 71)),
                        ((96, 27), (99, 37), (100, 50)), ((96, 44), (99, 46), (100, 37)),
                        ((96, 39), (99, 55), (100, 70))]:
            with self.subTest(samples=samples):
                n = self.nav()
                n.flight.replay_samples = samples
                self.assertFalse(n._owner_open_settle(1))
                n.descend.assert_not_called()

    def test_robust_window(self):
        n = self.nav()
        n.owner_heights = [(480, 30)]  # 目标 36，46、48 恰好占三分之二
        self.assertTrue(n._owner_open_settle(1))
        self.assertEqual(n.record_flight.call_args.kwargs["open_settle_low"], 46)
        for samples, expected in [
            (((88, 11), (94, 38), (97, 42)), 38),
            (((87, 10), (91, 95), (95, 44), (100, 45)), 44),
            (((89, 45), (90, 44), (92, 22), (95, 21), (98, 41), (100, 43)), 41),
        ]:
            with self.subTest(samples=samples):
                n = self.nav()
                n.flight.replay_samples = samples
                self.assertTrue(n._owner_open_settle(1))
                self.assertEqual(n.record_flight.call_args.kwargs["open_settle_low"], expected)
        self.assertIsNone(r.owner_open_low(samples[1:], 100, 28)[0])  # 3/5

    def test_actions(self):
        for key, delta, dur in [("up", 120, 1), ("up", 40, .3), ("up", -60, 1.5), ("down", 40, 1)]:
            with self.subTest(delta=delta, key=key):
                n = self.nav()
                n.owner_actions = [dict(key=key, _s=400+delta, dur=dur)]
                n.owner_index = int(delta < 0)
                self.assertFalse(n._owner_open_settle(1))

    def test_high_clearance_far_short_up(self):
        for delta, dur, low, expected in [(41, 1.49, 53, True), (120, 1, 52, False),
                                          (40, .3, 53, False), (120, 1.5, 53, False)]:
            with self.subTest(delta=delta, dur=dur, low=low):
                n = self.nav()
                n.flight.replay_samples = ((96, low), (98, 57), (100, 55))
                n.owner_actions = [dict(key="up", _s=400+delta, dur=dur)]
                self.assertEqual(n._owner_open_settle(1), expected)
        n = self.nav()
        n.owner_rejoining = True
        self.assertFalse(n._owner_open_settle(1))

    def test_minute_report(self):
        n = self.nav()
        n.flight.replay_samples = ((100, 45),)
        n.owner_heights = [(400, 30)]  # 目标 36，45 不计
        self.assertFalse(n._owner_open_settle(1))
        n.owner_heights = []
        for t in (101, 102):
            n.clock.return_value = t
            n.flight.replay_samples = ((t, 45),)
            self.assertFalse(n._owner_open_settle(1))
        n.owner_actions = [dict(key="up", _s=430, dur=.4)]
        for t in (159, 160, 161, 220):
            n.clock.return_value = t
            n.flight.replay_samples = ((t-2, 45), (t-1, 45), (t, 45))
            self.assertFalse(n._owner_open_settle(1))
            self.assertEqual(n.log.call_count, int(t >= 160) + int(t >= 220))
        self.assertEqual(n.log.call_args_list[0].args[0],
                         "开阔地补降未触发原因（近 1 分钟）：样本不足 2，前方爬升 1")
        with patch.object(r, "OWNER_OPEN_LIMIT", 0):
            n.clock.return_value = 280
            self.assertFalse(n._owner_open_settle(1))
            self.assertEqual(n.log.call_count, 2)

    def test_mask(self):
        n = self.nav()
        points = n._owner_open_mask[1]
        points.append((480, True, None))
        self.assertFalse(n._owner_open_settle(1))
        points[-1] = (520, False, 2)
        self.assertFalse(n._owner_open_settle(1))
        self.assertFalse(n._owner_open_blocked(1, 25))
        self.assertTrue(n._owner_open_blocked(1))

    @patch("src.kibo.terrain.height_levels", return_value=None)
    @patch("src.kibo.obstacles.regional")
    def test_mask_build_cache_and_failure(self, regional, terrain):
        n = self.nav()
        n._owner_open_mask = None
        regional.return_value.contains.side_effect = lambda p: p == (440, 20)
        self.assertTrue(n._owner_open_blocked(2))
        n.owner_progress = 600
        self.assertFalse(n._owner_open_blocked(2))
        regional.assert_called_once()
        n.owner_cum = list(n.owner_cum)
        terrain.side_effect = ValueError
        self.assertTrue(n._owner_open_blocked(2))

    def test_wall_backoff(self):
        for now, here in [(120, 600), (130, 550)]:
            n = self.nav()
            samples = n.flight.replay_samples
            self.assertTrue(n._owner_open_settle(1))
            n.clock.return_value, n.owner_progress = now, here
            self.assertTrue(n._owner_wall_lift(1))
            self.assertEqual(n.owner_open_block_s, here + 300)
            n.clock.return_value = 150
            n.flight.replay_samples = tuple((t+50, v) for t, v in samples)
            n.owner_progress += 299
            self.assertFalse(n._owner_open_settle(1))
            n.owner_progress += 1
            self.assertTrue(n._owner_open_settle(1))

    def test_forest(self):
        n = self.nav()
        n.flight.visual_recent = (100, 12)
        self.assertTrue(n._owner_lift(2))
        self.assertEqual(n.owner_open_block_s, 550)

    def test_max(self):
        heights = [(79, 60), (80, 22), (140, 37), (141, 70)]
        self.assertEqual(r.owner_height_max(heights, 100, 2), 37)
        self.assertEqual(r.owner_height_max(heights, 161, 2), 70)
        self.assertIsNone(r.owner_height_max(heights, 162, 2))

    def test_calibration(self):
        n = self.nav()
        n.owner_cal_count = n.owner_cal_retry_s = n.owner_takeoff_s = n.owner_cal_s = 0
        n.owner_cal_unsafe_t = n.last_climb_end = 0
        n.owner_heights = [(400, 35)] * 3
        n.owner_actions = [dict(key="up", dur=2, _s=596)]
        self.assertFalse(n._owner_calibrate(1))
        n.owner_actions[0]["_s"] = 601
        self.assertFalse(n._owner_calibrate(1))
        self.assertIn("35", n.log.call_args.args[0])
        n.owner_actions, n.owner_heights = [], []
        n.owner_touch = Mock(return_value=False)
        n.log.reset_mock()
        self.assertFalse(n._owner_calibrate(1))
        n.log.assert_not_called()
        n.owner_progress = 600
        self.assertFalse(n._owner_calibrate(1))
        n.log.assert_called_once()
        n.owner_progress = 700
        n.owner_touch.side_effect = lambda: setattr(n, "takeoff_pending", True) or True
        self.assertTrue(n._owner_calibrate(1))
        self.assertEqual(n.owner_cal_goal, 18.)  # #128

    def test_trim_and_reset(self):
        for height, hover, blocked, frac, expected in [
            (39, False, False, .4, 2), (60, False, False, .4, 1.2),
            (40, False, False, .4, 1.375), (60, True, False, .4, 2),
            (60, False, True, .4, 2), (60, False, False, 0, 2),
        ]:
            with self.subTest(height=height, hover=hover, blocked=blocked, frac=frac):
                n = self.nav()
                n.owner_open_count = 8
                n.owner_heights *= 3
                n.flight.visual_recent = (99, height)
                n.owner_actions = [dict(key="up", dur=2, _s=400, hover=hover)]
                n._owner_open_mask[1].append((440, blocked, 0))
                with patch.object(r, "OWNER_TRIM_MAX_FRAC", frac):
                    self.assertTrue(n._owner_step(400, 0, 1))
                n._climb.assert_called_once_with(expected, hover=hover)
                self.assertEqual(n.owner_open_count, 0)
                self.assertEqual(getattr(n, "owner_trims", 0), int(expected < 2))
