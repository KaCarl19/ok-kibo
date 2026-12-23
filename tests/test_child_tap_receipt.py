"""用临时文件通道验证子会话短按回执，所有画面和键鼠均由桩提供。"""
import json
import unittest
from dataclasses import replace
from itertools import chain, repeat
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from src.kibo import ai_control as protocol
from src.kibo.camera_agent import InputServer, tap_seconds
from src.kibo.patrol_mesh.apc_flight import Calibration, Fix, Flight, Profile, Rate

if __package__:
    from . import test_ai_control as control
else:
    import test_ai_control as control


def interrupted(seconds):
    # 桩在隔离模块表中加载任务，重新导入会拿到不同的异常类。
    error = control.Task.ai_serve.__globals__["ChildInputError"]("提前松开")
    error.held_seconds = seconds
    return error


class ChildTapReceiptTest(unittest.TestCase):
    def setUp(self):
        control.ControlTest.setUp(self)
        self.task._ai_child = Mock()
        self.tap = self.task._ai_child.call
        self.tap.return_value = {"ok": True, "held_seconds": .53}
        self.task.ai_open(str(self.directory))
        self.addCleanup(self.task.ai_close)
        quick = patch.dict(control.Task._execute.__globals__, SETTLE=.3)
        quick.start()
        self.addCleanup(quick.stop)

    def round_trip(self, key="w", duration=.5):
        protocol.write_json(self.directory / "cmd.json", dict(
            id=17, token=self.task._ai_token, op="key", key=key, duration=duration))
        self.assertEqual(self.task.ai_serve(), "key")
        result = json.loads((self.directory / "result.json").read_bytes())
        self.assertEqual(result["id"], 17)
        return result

    def test_measured_time_survives_post_input_ocr(self):
        result = self.round_trip()
        self.assertIs(result["ok"], True)
        self.assertEqual(result["held_seconds"], .53)
        self.tap.assert_called_once_with("tap", key="w", seconds=.5)
        self.task.send_key.assert_not_called()
        self.assertGreaterEqual(self.task.ocr.call_count, 2)

    def test_flight_uses_measured_tap_excluding_ocr_and_frame_delay(self):
        # 纯合成的地面及速度。用虚拟时钟贯通命令、回执和高度积分。
        rate = Rate(10., .1, .1, .02)
        calibration = Calibration("模拟", rate, rate, 12., verified=True)
        start = Fix("xysg", (300., 400.), 30., .5, epoch=1)
        terrain = SimpleNamespace(
            region=start.region, scale=start.scale, ground=lambda xy: 50.,
            profile=lambda s, e: Profile(50., 50., 50., 50., ((50., 110.),), ((50., 110.),), e, 20.))
        flight = Flight(terrain, calibration)
        flight.land(start, calibration.mount, grounded=True)
        order = flight.decide((340., 400.), planned_y=66.)
        self.assertEqual(order.action, "rise")
        self.assertAlmostEqual(order.seconds, 1.7)

        now = 0.
        def advance(seconds):
            nonlocal now
            now += seconds + .03

        backend = Mock()
        server = InputServer(backend, "local", clock=lambda: now)
        server.sleep = advance
        self.tap.side_effect = lambda cmd, **kw: server.handle(dict(cmd=cmd, **kw))
        result = self.round_trip("space", order.seconds)
        self.assertFalse(server.held)
        self.assertEqual(backend.key.call_count, 2)
        actual = tap_seconds(result, order.seconds)
        self.assertAlmostEqual(actual, 1.73)
        flight.observe(replace(start, time=32.), calibration.mount, order.action, actual)
        self.assertAlmostEqual(flight.agl(), 16.3)

    def test_interruption_keeps_diagnostic_only(self):
        self.tap.side_effect = interrupted(.14)
        result = self.round_trip()
        self.assertIs(result["ok"], False)
        self.assertIn("提前松开", result["msg"])
        self.assertEqual(result["held_seconds"], .14)
        self.tap.assert_called_once_with("tap", key="w", seconds=.5)

    def test_empty_post_input_ocr_invalidates_receipt(self):
        self.task.ocr.side_effect = [[control.box("地图")], []]
        result = self.round_trip()
        self.tap.assert_called_once_with("tap", key="w", seconds=.5)
        self.assertIs(result["ok"], False)
        self.assertNotIn("held_seconds", result)

    def test_paid_screen_blocks_before_input(self):
        self.task.ocr.return_value = [control.box("确认购买")]
        result = self.round_trip()
        self.tap.assert_not_called()
        self.assertIs(result["ok"], False)
        self.assertNotIn("held_seconds", result)

    def pay_after_the_tap(self):
        """按完那一下之后一直是付费画面：刚看到时可能还没展开完，会再看几眼才退出。"""
        self.task.ocr.side_effect = chain([[control.box("地图")]], repeat([control.box("确认购买")]))

    def test_escape_cannot_confirm_original_key(self):
        self.pay_after_the_tap()
        self.tap.side_effect = [self.tap.return_value, {"ok": True, "held_seconds": .06}]
        result = self.round_trip()
        self.assertEqual(self.tap.call_args_list, [
            call("tap", key="w", seconds=.5), call("tap", key="esc", seconds=.05)])
        self.assertIs(result["ok"], False)
        self.assertNotIn("held_seconds", result)

    def test_desktop_does_not_claim_requested_duration(self):
        self.task._ai_child = None
        result = self.round_trip()
        self.assertIs(result["ok"], True)
        self.assertNotIn("held_seconds", result)
        self.task.send_key.assert_called_once_with("w", down_time=.5)
        self.tap.assert_not_called()

    def test_interrupted_escape_does_not_leak_its_duration(self):
        self.pay_after_the_tap()
        self.tap.side_effect = [self.tap.return_value, interrupted(.02)]
        result = self.round_trip()
        self.assertEqual(self.tap.call_args_list, [
            call("tap", key="w", seconds=.5), call("tap", key="esc", seconds=.05)])
        self.assertIs(result["ok"], False)
        self.assertIn("退出失败", result["msg"])
        self.assertNotIn("held_seconds", result)
