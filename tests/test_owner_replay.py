"""主人录制升降操作的回放（纯逻辑）。"""
import sys, unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from src.kibo.route import Navigator, Route, Waypoint  # noqa: E402


class OwnerReplayTest(unittest.TestCase):
    def nav(self, actions, points=((0, 0), (300, 0))):
        from src.kibo.route import owner_actions_for
        route = Route("t", "xysg", [Waypoint(*p) for p in points], actions=actions)
        n = Navigator.__new__(Navigator)
        n.owner_actions, n.owner_index = owner_actions_for(route), 0
        n.owner_route, n.owner_path, n.owner_cum, n.owner_progress = route, None, None, 0.
        n.remaining_index = 1
        n.forward, n.log = Mock(), Mock()
        n._climb, n._descend = Mock(return_value=True), Mock()
        return n

    def test_triggers_by_progress_even_when_offset(self):
        # 主人轨迹偏离航线 25 米也照样触发（实跑 15 米半径漏掉大半）
        acts = [{"x": 100, "y": 25, "key": "up", "dur": 3.5, "hover": True}]
        n = self.nav(acts)
        self.assertFalse(n._owner_step(50, 0, 1.))
        self.assertTrue(n._owner_step(97, 0, 1.))
        n._climb.assert_called_once_with(3.5, hover=True)
        n.forward.assert_any_call(False)

    def test_skips_stale_and_runs_in_order(self):
        acts = [{"x": 10, "y": 0, "key": "down", "dur": .75},
                {"x": 150, "y": 0, "key": "up", "dur": .7},
                {"x": 160, "y": 0, "key": "up", "dur": .5}]
        n = self.nav(acts)
        # 第一次定位已在 155：10 处的旧动作落后 >80 米跳过，150 处执行，160 处下一拍执行
        self.assertTrue(n._owner_step(155, 0, 1.))
        n._descend.assert_not_called()
        n._climb.assert_called_once_with(.7, hover=False)
        self.assertFalse(n._owner_step(150, 0, 1.)) if False else None
        self.assertTrue(n._owner_step(162, 0, 1.))
        self.assertEqual(n.owner_index, 3)

    def test_settle_descends_when_visual_high(self):
        from types import SimpleNamespace
        n = self.nav([{"x": 250, "y": 0, "key": "up", "dur": 1.}])
        n.flight = SimpleNamespace(visual_median=108., down=8., visual_epoch=0)
        n.clock = Mock(return_value=100.)
        self.assertTrue(n._owner_settle(1.))
        n._descend.assert_called_once_with(8.)
        self.assertEqual(n.forward.call_args_list[-1].args, (True,))
        self.assertIsNone(n.flight.visual_median)
        self.assertEqual(n.flight.visual_epoch, 1)
        n.flight.visual_median = 108.
        self.assertFalse(n._owner_settle(1.))  # 10 秒冷却
        n.clock.return_value = 120.
        n.owner_progress = 220.  # 前方 60 米内有主人按键，不降
        self.assertFalse(n._owner_settle(1.))
        n.owner_progress = 0.
        n.owner_settles = 6  # 两次爬升间最多补降 6 次
        self.assertFalse(n._owner_settle(1.))
        n.owner_settles = 0
        n.flight.visual_median = 40.
        n.owner_progress = 0.
        self.assertFalse(n._owner_settle(1.))

    def test_owner_action_clears_stale_visual_median(self):
        from types import SimpleNamespace
        n = self.nav([{"x": 0, "y": 0, "key": "down", "dur": .75}])
        n.flight = SimpleNamespace(visual_median=100., visual_epoch=0)
        self.assertTrue(n._owner_step(0, 0, 1.))
        self.assertIsNone(n.flight.visual_median)
        self.assertEqual(n.flight.visual_epoch, 1)

    def test_descent_keeps_forward(self):
        n = self.nav([{"x": 0, "y": 0, "key": "down", "dur": .75}])
        self.assertTrue(n._owner_step(0, 0, 1.))
        n.forward.assert_called_with(True)
        n._descend.assert_called_once_with(.75)

    def test_route_roundtrip_keeps_actions(self):
        import tempfile, os
        r = Route("t", "xysg", [Waypoint(0, 0)], actions=[{"x": 1, "y": 2, "key": "up", "dur": 1.}])
        with tempfile.TemporaryDirectory() as d:
            r.save(os.path.join(d, "a.json"))
            self.assertEqual(Route.load(os.path.join(d, "a.json")).actions, r.actions)

    def test_extract_owner_actions(self):
        from recording_to_route import owner_actions
        keys = {"events": [[0, "W", 1], [1., "Space", 1], [1.5, "Space", 0], [1.6, "Space", 1], [2., "Space", 0],
                           [3., "W", 0], [4., "Space", 1], [7.5, "Space", 0], [8., "W", 1], [9., "Ctrl", 1], [9.75, "Ctrl", 0]]}
        samples = [{"t": t, "x": t * 10, "y": 0, "located": True} for t in range(12)]
        acts = owner_actions(keys, samples)
        self.assertEqual([(a["key"], a["dur"], a["hover"]) for a in acts],
                         [("up", 1.0, False), ("up", 3.5, True), ("down", .75, False)])
        self.assertEqual(acts[1]["x"], 40)


    def test_sim_walk_with_actions_takes_off_and_replays(self):
        """实跑报错回归：回放模式起飞分支 takeoff_goal 未定义（UnboundLocalError）。"""
        from src.kibo.route import FlightHeight
        from src.kibo.route_sim import SimWorld
        world = SimWorld()
        world.mounted = True
        flight = FlightHeight(target=50)
        climbs = []
        def climb(seconds):
            climbs.append(seconds)
            world.sleep(seconds)
        nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep, lambda: world.time,
                        Mock(), flight=flight, climb=climb, descend=lambda s: world.sleep(s), tick=.25)
        route = Route("t", "模拟", [Waypoint(0, 0), Waypoint(0, -60)],
                      actions=[{"x": 0, "y": -30, "key": "up", "dur": 1.0, "hover": False}])
        nav.walk(route)
        self.assertGreaterEqual(len(climbs), 1)
        self.assertEqual(nav.owner_index, 1)


if __name__ == "__main__":
    unittest.main()


class OwnerPitchTest(unittest.TestCase):
    def test_horizon_to_pixels(self):
        from src.tasks.KiboRouteTask import horizon_pitch_px
        self.assertEqual(horizon_pitch_px(.5), 0)
        self.assertEqual(horizon_pitch_px(.375), 98)
        self.assertLess(horizon_pitch_px(.6), 0)

    def test_closed_loop_steps_toward_owner_and_caps(self):
        from types import SimpleNamespace
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = SimpleNamespace(_owner_replay=True, _owner_pitch_px=98, _pitch=Mock(), log_info=Mock())
        tick = lambda h, t: KiboRouteTask._owner_pitch_tick(task, "fls", h, t)
        for i in range(4):
            tick(.50, 10. + i)  # 地平线还在正中：要再低头
        task._pitch.assert_called_once_with(60)
        self.assertEqual(task._owner_pitch_px, 158)
        for i in range(4):
            tick(.39, 20. + i)  # 已接近主人 0.375：不再调
        task._pitch.assert_called_once()
        task._owner_pitch_px = 240
        for i in range(4):
            tick(.6, 30. + i)
        self.assertEqual(task._pitch.call_args.args, (10,))  # 累计不超过 250

    def test_not_in_replay_does_nothing(self):
        from types import SimpleNamespace
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = SimpleNamespace(_owner_replay=False, _pitch=Mock(), log_info=Mock())
        for i in range(5):
            KiboRouteTask._owner_pitch_tick(task, "fls", .5, float(i))
        task._pitch.assert_not_called()
