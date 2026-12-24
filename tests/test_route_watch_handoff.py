"""任务交接、迟到回执和恢复。所有连接与输入均为替身。"""
import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

from ok.task.exceptions import TaskDisabledException
from src.kibo import ai_control as protocol
from src.kibo.game_launcher import LaunchPaused, RISK
from src.kibo.stall_watch import StallWatch, control_turn
from src.tasks.KiboRouteTask import KiboRouteTask, MAX_GAME_RECOVERY

try:
    from . import test_ai_control as control
except ImportError:
    import test_ai_control as control


def route():
    task = SimpleNamespace(config={RISK: True}, enabled=True, _child=None, _holding=False,
                           _pressed=set(), info_set=Mock(), log_info=Mock(), logger=Mock(),
                           notification=Mock(), disable=Mock(), _transfer_pending=True)
    task._stop_child = MethodType(KiboRouteTask._stop_child, task)
    return task


class RouteRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.task = route()
        self.task._stall = StallWatch(Mock())

    def test_cancel_during_lost_detection_never_launches(self):
        task = self.task

        def disconnect(current):
            current.enabled = False
            return "断开"

        with patch.object(KiboRouteTask, "_game_lost", disconnect), \
                patch.object(KiboRouteTask, "_restore_game") as restore, self.assertRaises(LaunchPaused):
            KiboRouteTask._recover_game(task, "本段")
        restore.assert_not_called()
        self.assertTrue(task._transfer_pending)

    def test_disable_exception_and_late_success_cannot_commit_recovery(self):
        task = self.task
        for effect in (TaskDisabledException(), lambda *args, **kwargs: task._stall.stop()):
            with patch.object(KiboRouteTask, "_game_lost", return_value="掉线"), \
                    patch.object(KiboRouteTask, "_restore_game", side_effect=effect), \
                    self.assertRaises((LaunchPaused, TaskDisabledException)):
                KiboRouteTask._recover_game(task, "本段")
        self.assertTrue(task._transfer_pending)

    def test_reopenings_used_up_does_not_mean_the_game_is_broken(self):
        """重开的次数用完了，可是人还在大世界，只是十几秒没定上位：看一眼，好好的就接着跑。真要重开时才停。"""
        task, steps = self.task, []
        task.config, task._entered = {"我已了解键鼠模拟的封号风险": True}, False
        task._prepare_game = lambda *args, **more: KiboRouteTask._prepare_game(task, *args, **more)

        def enter(*args, opening, **_):
            for step in steps:
                opening()                                       # 真要点「启动游戏」「开始旅程」之前问的那一句
        with patch("ok.og"), patch("ok.child_session.win_api.child_session_id"), patch("src.kibo.camera.enter_world", enter):
            task._child, task._game_recoveries = Mock(), MAX_GAME_RECOVERY
            KiboRouteTask._restore_game(task)
            self.assertEqual(MAX_GAME_RECOVERY, task._game_recoveries)
            steps.append("开始旅程")
            with self.assertRaisesRegex(LaunchPaused, "已达到游戏重开上限"):
                KiboRouteTask._restore_game(task)

    def test_restore_stops_flying_the_proper_way(self):
        """前进按满三秒，光松开游戏会自己接着往前飞：恢复游戏之前先照规矩停下。"""
        task = self.task
        task._child, task._prepare_game, task._holding = Mock(), Mock(), True
        task._hold_forward = Mock(side_effect=lambda on: task._child.call.assert_not_called())
        with patch("ok.og"):
            KiboRouteTask._restore_game(task)
        task._hold_forward.assert_called_once_with(False)
        task._child.call.assert_called_once_with("release_all")

    def test_restore_discards_old_position_and_heading(self):
        task = self.task
        task._child = Mock()
        task._prepare_game = Mock()
        task._flight = Mock()
        task._route_direction = Mock()
        task._last_landing = ("fls", 8, 5)
        task._pressed.add("w")
        with patch("ok.og"):
            KiboRouteTask._restore_game(task)
        task._flight.bound.invalidate.assert_called_once()
        task._route_direction.reset.assert_called_once()
        self.assertFalse(task._pressed)
        self.assertIsNone(task._last_landing)

    def test_malformed_window_status_is_not_a_missing_window(self):
        with patch("src.kibo.map_service.uses_child_session", return_value=True), patch("ok.og") as og:
            for status in (None, {}, {"exists": 0}, {"exists": "False"}):
                og.device_manager.child_session_client.return_value.call.return_value = status
                self.assertIsNone(KiboRouteTask._game_lost(self.task))

    def test_timeout_disables_before_release_and_reports_unconfirmed_release(self):
        task = self.task
        task._child = Mock()
        task._holding = True
        order = []
        task.disable.side_effect = lambda: order.append("禁用")
        task._recorder = Mock()
        task._recorder.event.side_effect = OSError()

        def fail(op):
            order.append(op)
            raise ConnectionError()

        task._child.call.side_effect = fail
        KiboRouteTask._on_stall(task, 180)
        self.assertEqual(order, ["禁用", "release_all"])
        self.assertFalse(task._holding)
        self.assertIn("未确认", task.notification.call_args.args[0])

    def test_preflight_early_return_closes_child_even_if_release_fails(self):
        task = route()
        child = Mock()
        child.call.side_effect = OSError()

        def preflight(current):
            current._child = child

        with patch.object(KiboRouteTask, "_run_route", preflight):
            KiboRouteTask.run(task)
        child.close.assert_called_once()
        self.assertIsNone(task._child)
        self.assertNotIn("_stall", vars(task))


class ChannelHandoffTests(unittest.TestCase):
    def setUp(self):
        control.ControlTest.setUp(self)

    def test_contender_cannot_enter_during_other_task_cleanup(self):
        task = route()
        with control_turn(route()) as acquired, ThreadPoolExecutor(max_workers=2) as pool, \
                patch.object(KiboRouteTask, "_run_route") as start, \
                patch.object(self.task, "_serve_channel") as serve:
            self.assertTrue(acquired)
            pool.submit(KiboRouteTask.run, task).result(timeout=2)
            pool.submit(self.task.run).result(timeout=2)
        start.assert_not_called()
        serve.assert_not_called()
        with control_turn(task) as acquired:
            self.assertTrue(acquired)

    def test_no_leak_and_no_release_of_another_owner_on_failed_open(self):
        t = self.task
        for failure in (True, False):
            with patch("src.kibo.map_service.uses_child_session", return_value=True), \
                    patch("src.kibo.camera_agent.ChildInputClient") as client, \
                    patch.object(t, "ai_open", side_effect=BlockingIOError()), self.assertRaises(OSError):
                if failure:
                    client.return_value.ensure.side_effect = OSError()
                t.run()
            client.return_value.close.assert_called_once()
            client.return_value.call.assert_not_called()
            self.assertIsNone(t._ai_child)

    def test_route_enabled_during_ocr_prevents_input(self):
        t = self.task
        rival = route()
        rival.enabled = False
        t.executor = SimpleNamespace(onetime_tasks=[t, rival])
        t._game_lang = "zh-CN"

        def slow(**kwargs):
            rival.enabled = True
            return [control.box("地图")]

        t.ocr.side_effect = slow
        with self.assertRaisesRegex(ValueError, "让出"):
            t._execute("down", {"key": "w"}, 1)
        t.send_key_down.assert_not_called()

    def test_expired_reply_is_rejected_and_held_key_released_once(self):
        t = self.task
        t.ai_open(str(self.directory))
        self.addCleanup(t.ai_close)
        envelope = dict(id=1, op="down", key="w", token=t._ai_token, ttl_s=5.)
        now = 0.

        def complete(*args):
            nonlocal now
            now = 7.
            t.held.add("w")
            return "完成", {"success_sample": 1}

        t._execute = Mock(side_effect=complete)
        protocol.write_json(self.directory / "cmd.json", envelope)
        with patch.object(time, "monotonic", side_effect=lambda: now):
            t.ai_serve()
        result = json.loads((self.directory / "result.json").read_bytes())
        self.assertFalse(result["ok"])
        self.assertIn("过期", result["msg"])
        self.assertNotIn("success_sample", result)
        protocol.write_json(self.directory / "cmd.json", envelope)
        t.ai_serve()
        t.send_key_up.assert_called_once_with("w")
        t._execute.assert_called_once()

    def test_old_completion_cannot_overwrite_reopened_channel(self):
        t = self.task
        t.ai_open(str(self.directory))
        self.addCleanup(t.ai_close)

        def reopen(*args):
            t.ai_close()
            t.ai_open(str(self.directory))
            protocol.write_json(self.directory / "result.json", {"id": 2})
            return "完成", {}

        protocol.write_json(self.directory / "cmd.json", dict(id=1, op="state", token=t._ai_token))
        with patch.object(t, "_execute", side_effect=reopen):
            self.assertEqual(t.ai_serve(), "invalid")
        self.assertEqual(json.loads((self.directory / "result.json").read_bytes()), {"id": 2})
