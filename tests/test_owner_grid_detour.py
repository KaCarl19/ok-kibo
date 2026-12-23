"""Navigator 侧绕网格回调的纯逻辑专项，不接窗口、游戏或输入后端。"""
from __future__ import annotations

import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from src.kibo import route
from src.kibo.apmap_client import MapState


class OwnerGridDetourTests(unittest.TestCase):
    def make_navigator(self, selector=None):
        state = MapState("xysg", 10.0, 20.0, 0.0, .8, True, .25, None, 0.0, True)
        navigator = route.Navigator(
            Mock(), Mock(), Mock(), Mock(), lambda _seconds: None, lambda: 1.0,
            lambda _message: None, reverse=Mock(), flight=route.FlightHeight(),
            owner_side_selector=selector,
        )
        navigator.remaining_index = 0
        navigator.frame = None
        navigator._back_clearance = Mock(return_value=True)
        # 模拟向南退到 5 米边界，左右候选均偏离原接触点 60°。
        navigator._side_back_sample = Mock(return_value=replace(state, y=40.0))
        navigator._owner_forget_height = Mock()
        navigator._interrupt_obstacle_learning = Mock()
        return navigator, state

    def test_default_callback_is_unwired(self) -> None:
        navigator, state = self.make_navigator()
        with patch.object(navigator, "_verify_side_turn", return_value=None) as verify:
            self.assertTrue(navigator._owner_side_escape(state, route.Waypoint(10, 0), .25))
        verify.assert_called_once()
        self.assertIsNone(navigator.owner_side_selector)

    def test_selector_runs_after_back_sample(self) -> None:
        calls = []

        def selector(region, origin, scale, directions, distance):
            calls.append((region, origin, scale, directions, distance))
            return directions[1]

        navigator, state = self.make_navigator(selector)
        with patch.object(navigator, "_verify_side_turn", return_value=None):
            self.assertTrue(navigator._owner_side_escape(state, route.Waypoint(10, 0), .25))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0:3], ("xysg", (10.0, 40.0), .25))
        self.assertEqual(calls[0][4], route.CRUISE_SPEED_MPS * route.OWNER_SIDE_FORWARD_S)

    def test_selector_without_answer_falls_back_to_default_side(self) -> None:
        """网格两边都不给时按原顺序侧绕，不再原地停下等传送。"""
        logs = []
        navigator, state = self.make_navigator(lambda *_args: None)
        navigator.log = logs.append
        with patch.object(navigator, "_verify_side_turn", return_value=None) as verify:
            self.assertTrue(navigator._owner_side_escape(state, route.Waypoint(10, 0), .25))
        verify.assert_called_once()
        self.assertEqual(verify.call_args.args[1], route.bearing(10.0, 40.0, 10, 0) - route.OWNER_SIDE_ANGLE)
        self.assertTrue(any("按原顺序侧绕" in line for line in logs))

    def test_unsafe_candidate_never_reaches_turn(self):
        for x, y, reason in ((12., 20., "原接触点"), (32., 20., "原接触点"), (10., 39.9, "退距不足")):
            with self.subTest(x=x, y=y):
                nav, state = self.make_navigator()
                nav._side_back_sample.return_value = replace(state, x=x, y=y)
                nav.log = Mock()
                nav.direction.yaw, nav.direction.turned = 6., True
                self.assertTrue(nav._owner_side_escape(state, route.Waypoint(10, 0), .25))
                nav.turn.assert_not_called()
                self.assertEqual(nav.direction.yaw, 6.)
                self.assertIn(reason, nav.log.call_args.args[0])
                self.assertFalse(any(c.args[0] for c in nav.forward.call_args_list))
                nav._interrupt_obstacle_learning.assert_called_once()
                nav._owner_forget_height.assert_called_once()

    def test_selector_error_still_stops_before_turn_verification(self) -> None:
        def broken(*_args):
            raise RuntimeError("网格坏了")

        navigator, state = self.make_navigator(broken)
        with patch.object(navigator, "_verify_side_turn", return_value="镜头意图") as verify:
            self.assertTrue(navigator._owner_side_escape(state, route.Waypoint(10, 0), .25))
        verify.assert_not_called()
        navigator._interrupt_obstacle_learning.assert_called_once()

    def test_selector_cannot_invent_direction(self) -> None:
        navigator, state = self.make_navigator(lambda *_args: 123.456)
        with patch.object(navigator, "_verify_side_turn", return_value="镜头意图") as verify:
            self.assertTrue(navigator._owner_side_escape(state, route.Waypoint(10, 0), .25))
        verify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
