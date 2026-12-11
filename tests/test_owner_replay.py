"""主人录制升降操作的回放（纯逻辑）。"""
import sys, unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from src.kibo.route import Navigator, Route, Waypoint  # noqa: E402


class OwnerReplayTest(unittest.TestCase):
    def nav(self, actions):
        n = Navigator.__new__(Navigator)
        n.owner_actions, n.owner_index = actions, 0
        n.forward, n.log = Mock(), Mock()
        n._climb, n._descend = Mock(return_value=True), Mock()
        return n

    def test_runs_action_at_position_and_skips_passed(self):
        acts = [{"x": 0, "y": 0, "key": "up", "dur": 3.5, "hover": True},
                {"x": 100, "y": 0, "key": "down", "dur": .75, "hover": False},
                {"x": 200, "y": 0, "key": "up", "dur": .7, "hover": False}]
        n = self.nav(acts)
        self.assertFalse(n._owner_step(50, 0, 1.))
        self.assertTrue(n._owner_step(2, 0, 1.))
        n._climb.assert_called_once_with(3.5, hover=True)
        n.forward.assert_any_call(False)
        # 第二个动作的位置已经飞过，直接执行第三个
        self.assertTrue(n._owner_step(201, 0, 1.))
        self.assertEqual(n.owner_index, 3)
        n._descend.assert_not_called()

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
