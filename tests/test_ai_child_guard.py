"""仅在临时目录合成 AI 通道，模拟窗口重建、用户切换及错误回执。"""
from contextlib import ExitStack
from functools import partial
from importlib import import_module
import json
import os
import sys
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo import ai_control, mesh_station as station
from src.kibo.camera_agent import VERSION
from tools.kibo_ctl import Client

if __package__:
    from . import test_ai_control as control, test_mesh_station as data
else:
    import test_ai_control as control, test_mesh_station as data


class GuardTest(unittest.TestCase):
    def setUp(self):
        control.ControlTest.setUp(self)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        t = self.task
        self.config = t.config
        t._ai_child = Mock()
        self.agent = Mock()
        self.agent.call.return_value = dict(session=2, exists=True, foreground=True, hwnd=17, width=800, height=450)
        self.agent.agent_info.return_value = dict(pid=72, started=3.5, session=2)
        def read_frame():
            # Windows 上两个瞬时桩调用可能处于同一时钟刻度。
            time.sleep(.018)
            image = self.image.copy()
            image[0, 0, 0] = self.agent.frame.call_count % 255
            return image
        self.agent.frame.side_effect = read_frame
        self.ping = dict(ok=True, session=2, version=VERSION, admin=True, held=[], window_guard_v1=True,
                         precise_timer_v1=True)
        self.commands = []
        self.image = data.screen()
        self.ocr = [data.box("冒险地图")]
        t.ocr.side_effect = lambda frame: self.ocr
        def helper(op, **args):
            if op == "ping":
                return self.ping
            self.commands.append((op, args))
            return dict(ok=True, held_seconds=.066)
        self.helper = helper
        t._ai_child.call.side_effect = helper
        self.manager = Mock()
        self.manager.uses_child_session.return_value = True
        self.manager.child_session_client.return_value = Mock()
        t._new_reader = Mock(return_value=self.agent)
        self.world = self.stack.enter_context(patch.object(station, "world"))
        self.win = Mock()
        self.win.current_session_id.return_value = 1
        self.win.child_session_id.return_value = 2
        child = NS(win_api=self.win)
        self.stack.enter_context(patch.dict(sys.modules, {"ok": NS(og=NS(device_manager=self.manager)),
                                                       "ok.child_session": child}))
        t.ai_open(str(self.directory))
        self.stack.callback(t.ai_close)
        self.inbox = self.directory / "cmd.json"
        self.receipt = self.directory / "result.json"
        self.n = 0

    def request(self, **changes):
        self.n += 1
        evidence = dict(data.proof("exit_map", self.image), stamp=time.monotonic())
        cmd = dict(id=self.n, token=self.task._ai_token, op="key", child_guard=evidence, ttl_s=4.)
        if changes.get("op") != "card_page":
            cmd.update(key="esc", duration=.065)
        cmd.update(changes)
        ai_control.write_json(self.inbox, cmd)
        self.task.ai_serve()
        result = json.loads(self.receipt.read_bytes())
        self.assertNotIn("_child_proof", vars(self.task))
        self.assertNotIn("_guard_connection", vars(self.task))
        self.assertNotIn("_guard_phase", vars(self.task))
        self.assertNotIn("_guard_frames", vars(self.task))
        self.assertNotIn("_guard_first_ms", vars(self.task))
        self.assertNotIn("_guard_map_ms", vars(self.task))
        self.assertNotIn("_guard_reader", vars(self.task))
        self.manager.child_session_client.return_value.frame.assert_not_called()
        self.assertEqual(self.agent.close.call_count, self.task._new_reader.call_count)
        return result

    def opening(self, intent, *, frame_delay=.018, repeat=False, ttl=4., labels=None):
        menu = self.image.copy()
        if not repeat:
            menu[0, 0] = 42
        if labels is None:
            labels = [data.box("冒险地图" if intent == "open_map" else "切换星结卡")]
        def capture():
            time.sleep(frame_delay if self.commands else .018)
            if self.commands and not repeat:
                menu[0, 0] = self.agent.frame.call_count
            return menu if self.commands else self.image
        self.agent.frame.side_effect = capture
        self.task.ocr.side_effect = lambda frame: labels if self.commands else [data.box("星结")]
        proof = dict(data.proof(intent, self.image), stamp=time.monotonic())
        with patch.object(station, "world") as world:
            answer = self.request(key=station.WORLD[intent], child_guard=proof, ttl_s=ttl)
        world.assert_called_once()
        return answer, proof

    def test_open_waits_for_new_menu_without_extra_input(self):
        for intent in station.WORLD:
            self.commands.clear()
            self.agent.frame.reset_mock()
            calls = []
            guard = self.task._guard_child
            def monitor(*args, **kw):
                if self.commands:
                    calls.append(time.perf_counter())
                return guard(*args, **kw)
            with patch.object(self.task, "_guard_child", side_effect=monitor):
                result, _ = self.opening(intent)
            self.assertTrue(result["ok"], result["msg"])
            self.assertNotIn("guard_phase", result)
            if intent == "open_map":
                self.assertMapTiming(result)
            else:
                self.assertNotIn("map_frame_v1", result)
            self.assertGreaterEqual(len(calls), 5)
            self.assertGreater(calls[-1]-calls[0], .55)
            self.assertEqual(self.agent.frame.call_count, 3)
            self.assertEqual([args["key"] for _, args in self.commands], [station.WORLD[intent]])

    def assertMapTiming(self, result):
        times = result["map_frame_v1"]
        self.assertEqual(len(times), 4)
        self.assertTrue(all(type(n) is int and 0 <= n <= 60_000 for n in times))
        wait, total, fetch, guard = times
        self.assertGreaterEqual(wait, 1120)
        self.assertLessEqual(fetch+guard, total+2)

    def test_map_diagnostics_are_optional_for_success_and_failure(self):
        for fields in ({}, {"frame_delay": .18}, {"labels": [data.box("购买")]}):
            with self.subTest(case=tuple(fields)):
                outcomes = []
                for broken in (False, True):
                    self.commands.clear()
                    self.agent.frame.reset_mock()
                    with ExitStack() as stack:
                        if broken:
                            stack.enter_context(patch.dict(self.task._post_frame.__globals__,
                                                          _map_frame_ms=Mock(side_effect=RuntimeError("忽略"))))
                        result, _ = self.opening("open_map", **fields)
                    self.assertEqual(len(self.commands), 1)
                    if broken:
                        self.assertNotIn("map_frame_v1", result)
                    else:
                        self.assertMapTiming(result)
                    self.assertEqual(result["ok"], not fields)
                    outcomes.append((result["ok"], result["msg"], result.get("guard_phase"),
                                     self.agent.frame.call_count, self.commands[0][1]["key"]))
                self.assertEqual(outcomes[0], outcomes[1])

    def test_map_frame_diagnostics_reject_invalid_samples(self):
        measure = self.task._post_frame.__globals__["_map_frame_ms"]
        with patch.dict(measure.__globals__, time=NS(perf_counter=lambda: 10.98)):
            self.assertEqual(measure(10., 10.9, NS(timing_ms=(56, 3))), (900, 80, 56, 3))
            for stamp, timing in ((11., (40, 2)), (9., (5, 3)), (10.9, (-1, 0)), (10.9, (90, 1)),
                                  (10.9, (True, 0)), (10.9, None), (10.9, (1, 1, 2))):
                self.assertIsNone(measure(10., stamp, NS(timing_ms=timing)))

    def test_changed_consent_or_focus_during_settling_stops_without_capture(self):
        for reason in ("focus", "consent", "link", "busy"):
            self.commands.clear()
            self.agent.frame.reset_mock()
            self.ping["held"] = []
            self.config["我已了解键鼠模拟的封号风险"] = True
            self.agent.call.return_value["foreground"] = True
            def change(op, **kw):
                if self.commands:
                    if reason == "focus":
                        self.agent.call.return_value["foreground"] = False
                    elif reason == "consent":
                        self.config["我已了解键鼠模拟的封号风险"] = False
                    elif reason == "link":
                        self.task._ai_child.sock = Mock()
                    else:
                        self.ping["held"] = ["m"]
                return self.helper(op, **kw)
            self.task._ai_child.call.side_effect = change
            result, _ = self.opening("open_map")
            self.assertFalse(result["ok"], reason)
            self.assertEqual(result["guard_phase"], "settle")
            self.assertEqual(self.agent.frame.call_count, 1)
            self.assertEqual(len(self.commands), 1)

    def test_stale_slow_wrong_or_paid_opening_never_replays(self):
        for fields, phase in ((dict(repeat=True), "post_frame"), (dict(frame_delay=.20), "post_frame"),
                              (dict(labels=[data.box("购买")]), "post_review"),
                              (dict(labels=[data.box("切换星结卡")]), "post_review"),
                              (dict(ttl=.35), "settle")):
            self.commands.clear()
            self.agent.frame.reset_mock()
            with self.subTest(problem=fields):
                result, proof = self.opening("open_map", **fields)
                self.assertFalse(result["ok"])
                self.assertEqual(result["guard_phase"], phase)
                self.assertNotIn("child_guard_v1", result)
                self.assertEqual(self.agent.frame.call_count, 1 if phase == "settle" else 2)
                self.assertEqual(self.task._guard_stamp, proof["stamp"])
                with self.assertRaises(ValueError):
                    self.task._consume_proof(proof)
                self.assertEqual(len(self.commands), 1)

    def test_home_rejection_frame_is_anonymous_and_not_replaced(self):
        for late in (1, 2):
            with self.subTest(frame=late):
                self.commands.clear()
                self.agent.frame.reset_mock()
                def labels(frame):
                    if not self.commands:
                        return [data.box("星结")]
                    if self.agent.frame.call_count == late+1:
                        return [data.box("过渡中的合成假字")]
                    return [data.box("冒险地图")]
                self.task.ocr.side_effect = labels
                proof = dict(data.proof("open_map", self.image), stamp=time.monotonic())
                answer = self.request(key="m", child_guard=proof)
                self.assertFalse(answer["ok"])
                self.assertEqual(answer["msg"], "开图后未确认冒险地图首页")
                self.assertEqual(answer["guard_phase"], "post_review")
                self.assertMapTiming(answer)
                self.assertEqual(answer["map_page_v1"], dict(
                    frame=late, left=False, title=False, switch=False, cards=False, panel=False, transfer=False))
                self.assertNotIn("过渡中的合成假字", str(answer))
                self.assertNotIn("map_row_v1", answer)
                self.assertEqual(self.agent.frame.call_count, late+1)
                denied = self.request(key="m", child_guard=proof)
                self.assertFalse(denied["ok"])
                self.assertNotIn("map_page_v1", denied)
                self.assertEqual(len(self.commands), 1)

    def test_matching_crops_cannot_override_first_full_screen_rejection(self):
        engine = Mock()
        engine.ocr.side_effect = ([[([], ("冒险地图", .96))]], [[([], ("世界地图", .99))]])
        self.task.executor = NS(ocr_lib=Mock(return_value=engine))
        with patch("apmap.bsm.calibrate.detect_minimap", return_value=None):
            result, _ = self.opening("open_map", labels=[data.box("模拟过渡")])
        self.assertFalse(result["ok"])
        self.assertEqual(result["msg"], "开图后未确认冒险地图首页")
        self.assertEqual(result["map_context_v1"], dict(
            corner_title=True, corner_switch=True, minimap=False, hud=False))
        self.assertEqual(engine.ocr.call_count,2)
        self.assertEqual(self.agent.frame.call_count,2)
        self.assertEqual(len(self.commands),1)
        self.assertNotIn("模拟过渡",str(result))

    def test_diagnostic_error_does_not_change_original_rejection(self):
        self.task.executor = NS(ocr_lib=Mock(side_effect=RuntimeError("模拟机密文字")))
        result, _ = self.opening("open_map",labels=[data.box("模拟过渡")])
        self.assertFalse(result["ok"])
        self.assertEqual(result["msg"], "开图后未确认冒险地图首页")
        self.assertNotIn("map_context_v1",result)
        self.assertNotIn("模拟机密文字",str(result))
        self.assertEqual(self.agent.frame.call_count,2)
        self.assertEqual(len(self.commands),1)

    def test_home_rejection_malformed_fields_cannot_escape(self):
        error = station.Hold("开图后未确认冒险地图首页")
        error.map_page_v1 = dict(frame=1, left=False, title="任意文字", switch=False,
                                 cards=False, panel=False, transfer=False)
        with patch.object(station, "_home_rejection", return_value=error):
            result, _ = self.opening("open_map", labels=[data.box("模拟过渡")])
        self.assertFalse(result["ok"])
        self.assertEqual(result["msg"], str(error))
        self.assertNotIn("map_page_v1", result)
        self.assertNotIn("任意文字", str(result))
        self.assertEqual(self.agent.frame.call_count, 2)

    def test_map_row_conflict_is_bounded_and_never_replayed(self):
        for late in (1, 2):
            with self.subTest(late=late):
                self.commands.clear()
                self.agent.frame.reset_mock()

                def capture():
                    time.sleep(.018)
                    frame = self.image.copy()
                    if self.commands:
                        frame[0, 0] = 10+self.agent.frame.call_count
                    return frame

                def labels(frame):
                    if not self.commands:
                        return [data.box("星结")]
                    boxes = [data.box("冒险地图")]
                    if self.agent.frame.call_count == late + 1:
                        boxes.append(data.box("相邻模拟文字", 99))
                    return boxes

                self.agent.frame.side_effect = capture
                self.task.ocr.side_effect = labels
                proof = dict(data.proof("open_map", self.image), stamp=time.monotonic())
                with patch.object(station, "world"):
                    result = self.request(key="m", child_guard=proof)
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["msg"], "地图标题位置冲突")
                    self.assertMapTiming(result)
                    self.assertEqual(result["guard_phase"], "post_review")
                    self.assertNotIn("相邻模拟文字", str(result))
                    self.assertEqual(result["map_row_v1"], dict(
                        frame=late, count=2, pair=1, step=100, side=1, bands=[0, 2], complete=[True, False]))
                    self.assertEqual(self.agent.frame.call_count, late+1)
                    self.assertEqual(len(self.commands), 1)
                    denied = self.request(key="m", child_guard=proof)
                    self.assertFalse(denied["ok"])
                    self.assertNotIn("map_row_v1", denied)
                    self.assertEqual(len(self.commands), 1)

    def test_menu_fetch_failure_identifies_frame_and_rejects_reused_proof(self):
        for late in (1, 2):
            with self.subTest(late=late):
                self.commands.clear()
                self.agent.frame.reset_mock()

                def frame():
                    time.sleep(.18 if self.agent.frame.call_count == late+1 else .018)
                    value = self.image.copy()
                    if self.commands:
                        value[0, 0] = 50+self.agent.frame.call_count
                    return value

                self.agent.frame.side_effect = frame
                self.task.ocr.side_effect = lambda frame: [data.box("冒险地图" if self.commands else "星结")]
                proof = dict(data.proof("open_map", self.image), stamp=time.monotonic())
                result = self.request(key="m", child_guard=proof, ttl_s=4.)
                self.assertIs(result["ok"], False)
                self.assertEqual(result["guard_phase"], "post_frame", result)
                self.assertEqual(result["review_index"], late)
                self.assertMapTiming(result)
                original_first = result["first_frame_ms"] if late == 2 else result["frame_ms"]
                self.assertEqual(result["map_frame_v1"][2:], original_first)
                if late == 2:
                    self.assertLessEqual(sum(result["first_frame_ms"]), 151)
                else:
                    self.assertNotIn("first_frame_ms", result)
                self.assertGreaterEqual(result["frame_ms"][0], 150)
                self.assertEqual(self.agent.frame.call_count, late+1)
                self.assertEqual(len(self.commands), 1)
                failed = self.request(key="m", child_guard=proof, ttl_s=4.)
                self.assertFalse(failed["ok"])
                self.assertNotIn("review_index", failed)
                self.assertNotIn("first_frame_ms", failed)
                self.assertNotIn("map_frame_v1", failed)
                self.assertEqual(len(self.commands), 1)

    def test_clear_menu_timing_before_success(self):
        def check(*args):
            self.assertNotIn("_guard_first_ms", vars(self.task))

        with patch.object(self.task, "_after_card", side_effect=check) as report:
            result, _ = self.opening("open_map")
        self.assertTrue(result["ok"], result.get("msg"))
        self.assertNotIn("first_frame_ms", result)
        self.assertNotIn("review_index", result)
        report.assert_called_once()

    def test_first_read_time_is_bounded_and_guards_do_not_poll_frames(self):
        for intent, delay, expected in (("open_map", 0., 1.12), ("open_map", .03, 1.15),
                                        ("exit_map", 0., 1.12), ("exit_cards", 0., .60),
                                        ("open_cards", 0., .60), ("open_map", .11, "过期"),
                                        ("exit_map", .11, "过期"),
                                        ("open_map", 1.11, "过期"), ("open_map", -.06, "停滞")):
            with self.subTest(intent=intent, delay=delay):
                now = [0.]
                def wait(seconds):
                    self.assertTrue(0 < seconds <= .10)
                    now[0] = round(now[0]+seconds+delay, 6)
                clock = Mock()
                clock.time.side_effect = clock.monotonic.side_effect = clock.perf_counter.side_effect = lambda: now[0]
                clock.sleep.side_effect = wait
                binding = Mock()
                binding.read.return_value = (self.image, None, .1, None)
                self.task._ai_deadline = 5.
                with patch.dict(self.task._post_frame.__globals__, time=clock), patch.object(
                        self.task, "_guard_child") as guard:
                    if isinstance(expected, str):
                        with self.assertRaisesRegex(ValueError, expected):
                            self.task._post_frame(dict(intent=intent), binding)
                        binding.read.assert_not_called()
                        if expected == "停滞":
                            self.assertEqual(guard.call_count, 14)
                    else:
                        self.task._post_frame(dict(intent=intent), binding)
                        binding.read.assert_called_once_with()
                        self.assertAlmostEqual(now[0], expected)
                        if expected == 1.12:
                            self.assertEqual(guard.call_count, 13)
                            self.assertAlmostEqual(clock.sleep.call_args.args[0], .02)
        self.assertFalse(self.commands)

    def test_clock_reversal_and_freeze_end_the_wait(self):
        fake = Mock()
        fake.monotonic.return_value = 10.
        fake.time.return_value = 30.
        self.task._ai_deadline = 20.
        with patch.dict(self.task._post_frame.__globals__, time=fake), patch.object(self.task, "_guard_child"):
            for scenario in ((2., 1.9), (8., 8.1), [2.]*9):
                fake.perf_counter.side_effect = scenario
                binding = Mock()
                with self.assertRaisesRegex(ValueError, "时钟"):
                    self.task._post_frame(dict(intent="open_map"), binding)
                binding.read.assert_not_called()
        self.assertFalse(self.commands)

    def test_failed_request_distinguishes_before_and_input(self):
        result = self.request(key="g")
        self.assertEqual(result["guard_phase"], "before")
        self.assertFalse(self.commands)
        def interrupted(op, **kw):
            if op == "tap":
                raise RuntimeError("丢失回执")
            return self.helper(op, **kw)
        self.task._ai_child.call.side_effect = interrupted
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertEqual(result["guard_phase"], "input")
        self.assertNotIn("held_seconds", result)

    def test_bound_success_no_data_in_log(self):
        result = self.request()
        self.assertIs(result["ok"], True, result["msg"])
        self.assertTrue(result["child_guard_v1"] and result["idle"])
        self.assertEqual(result["helper_version"], VERSION)
        self.assertEqual(result["held_seconds"], .066)
        self.assertEqual(self.commands, [("tap", {"key": "esc", "seconds": .065, "expected_window": [17, 800, 450]})])
        self.assertEqual(self.agent.frame.call_count, 3)
        self.assertEqual(self.world.call_count, 2)
        self.task.next_frame.assert_not_called()
        self.task.hwnd.bring_to_front.assert_not_called()
        log = json.loads((self.directory / "log.jsonl").read_bytes())
        self.assertEqual(log["params"], {})
        self.assertNotIn("proof", str(log))

    def _use_guard_clock(self) -> None:
        # setUp 临时替换 sys.modules，不能沿用包上可能残留的上一轮模块。
        apc_observer = import_module("src.kibo.patrol_mesh.apc_observer")
        ticks = 1000

        def now() -> float:
            return ticks / 1000

        def sleep(seconds: float) -> None:
            nonlocal ticks
            # 固定晚 1 ms 唤醒，避免恰好 1.12 s 的浮点舍入多出一次轮询。
            ticks += round(seconds * 1000) + 1

        def monotonic_ns() -> int:
            return ticks * 1_000_000

        clock = NS(time=now, monotonic=now, perf_counter=now, monotonic_ns=monotonic_ns, sleep=sleep)
        self.enterContext(patch.object(sys.modules[__name__], "time", clock))
        self.enterContext(patch.dict(self.task._post_frame.__globals__, time=clock))
        self.enterContext(patch.object(apc_observer, "time", clock))
        # BoundFrames 的默认时钟在定义时已绑定，保留实际的取帧与守卫逻辑。
        reader = partial(apc_observer.BoundFrames, wall=now, clock=now, interval_clock=now)
        self.enterContext(patch.object(apc_observer, "BoundFrames", reader))
        serve = self.task.ai_serve

        def serve_immediately() -> None:
            # 临时命令的写入时间与服务端墙钟一致，原 TTL 从零排队时间算起。
            os.utime(self.inbox, (now(), now()))
            serve()

        self.enterContext(patch.object(self.task, "ai_serve", serve_immediately))

    def test_reject_changed_session_and_window_at_each_boundary(self) -> None:
        self._use_guard_clock()
        self.assertIs(self.request()["ok"], True)
        self.assertEqual(self.agent.frame.call_count, 3)
        self.assertEqual(len(self.commands), 1)
        count = self.agent.call.call_count
        self.assertGreaterEqual(count, 5)
        # 每帧取前、取后各一次，随后复核和下一帧前（或最终回执前）各一次。
        review = ("post_frame", "post_frame", "post_review", "post_review")
        phases = ("before",) * 5 + ("settle",) * 13 + review * 2
        self.assertEqual(count, len(phases))
        good = self.agent.call.return_value
        for i, phase in enumerate(phases):
            for change in (dict(foreground=False), dict(session=3), dict(hwnd=18)):
                with self.subTest(i=i, phase=phase, change=change):
                    self.commands.clear()
                    self.agent.call.reset_mock()
                    self.agent.call.side_effect = [good]*i + [dict(good, **change)] + [good]*count
                    result = self.request()
                    self.assertEqual(self.agent.call.call_count, i + 1)
                    self.assertEqual(self.agent.call.call_args.args, ("window_info",))
                    self.assertFalse(result["ok"], (i, result))
                    self.assertEqual(result["guard_phase"], phase)
                    reason = "子会话游戏窗口不可用"
                    if "hwnd" in change:
                        reason = "窗口或尺寸变化" if i else "原生游戏窗口或会话已变化"
                    self.assertEqual(result["msg"], reason)
                    self.assertNotIn("child_guard_v1", result)
                    self.assertLessEqual(len(self.commands), 1)
                    if phase == "before":
                        self.assertFalse(self.commands)
                    else:
                        self.assertEqual(len(self.commands), 1)
        self.agent.call.side_effect = None

    def test_guard_lookup_error_and_timeout_during_settle(self) -> None:
        self._use_guard_clock()
        good = self.agent.call.return_value
        for failure, ttl, message in (([good]*5 + [RuntimeError("窗口查询中断")], 4., "窗口查询中断"),
                                      (None, .35, "菜单等待已过期")):
            with self.subTest(message=message):
                self.commands.clear()
                self.agent.frame.reset_mock()
                self.agent.call.side_effect = failure
                result = self.request(ttl_s=ttl)
                self.assertIs(result["ok"], False)
                self.assertEqual(result["msg"], message)
                self.assertEqual(result["guard_phase"], "settle")
                self.assertNotIn("child_guard_v1", result)
                self.assertEqual(self.agent.frame.call_count, 1)
                self.assertEqual(len(self.commands), 1)

    def test_independent_reader_rejects_manager_switch_after_input(self):
        def change(op, **kwargs):
            if op == "tap":
                self.manager.child_session_client.return_value = Mock()
            return self.helper(op, **kwargs)
        self.task._ai_child.call.side_effect = change
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertEqual(len(self.commands), 1)
        self.assertEqual(self.agent.frame.call_count, 1)

    def test_second_review_cannot_hide_a_paid_or_repeated_frame(self):
        expected = [data.box("冒险地图")]
        self.task.ocr.side_effect = [expected, expected, [data.box("购买")]]
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertEqual(result["guard_phase"], "post_review")
        self.assertEqual(len(self.commands), 1)
        self.task.ocr.side_effect = lambda frame: expected
        second = self.image.copy()
        second[0, 0] = 77
        def repeated():
            time.sleep(.018)
            return second if len(self.commands) == 2 else self.image
        self.agent.frame.side_effect = repeated
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertEqual(result["guard_phase"], "post_frame")
        self.assertEqual(len(self.commands), 2)

    def test_reject_malformed_stale_and_ambiguous(self):
        for bad in (None, {}, False, data.proof("exit_map"), dict(data.proof("exit_map"), stamp=time.monotonic()+2)):
            self.assertFalse(self.request(child_guard=bad)["ok"])
        self.assertFalse(self.request(ttl_s=0.)["ok"])
        self.assertFalse(self.request(key="m")["ok"])
        self.assertFalse(self.request(op="stop")["ok"])
        self.assertFalse(self.commands)

    def test_refuse_stale_helper_busy_authorization_and_other_task(self):
        for bad in (dict(admin=False), dict(session=3), dict(version=5), dict(held=[2]), dict(ok=False),
                    dict(window_guard_v1=False), dict(precise_timer_v1=False), dict(precise_timer_v1=1)):
            with patch.dict(self.ping, bad):
                self.assertFalse(self.request()["ok"])
        for k, v in (("我已了解键鼠模拟的封号风险", False), ("允许操作氪金内容", True)):
            with patch.dict(self.config, {k: v}):
                self.assertFalse(self.request()["ok"])
        self.manager.uses_child_session.return_value = False
        self.assertFalse(self.request()["ok"])
        self.manager.uses_child_session.return_value = True
        self.task.executor = NS(onetime_tasks=[self.task, NS(enabled=True)])
        self.assertFalse(self.request()["ok"])
        self.task.executor = NS(onetime_tasks=[self.task], exclusive_owner="other")
        self.assertFalse(self.request()["ok"])
        self.task.executor = NS(onetime_tasks=[self.task], current_task=object())
        self.assertFalse(self.request()["ok"])
        self.assertFalse(self.commands)

    def test_reconnect_during_ping_blocks_action(self):
        def change(op, **args):
            self.task._ai_child.sock = Mock()
            return self.helper(op, **args)
        self.task._ai_child.call.side_effect = change
        self.assertFalse(self.request()["ok"])
        self.assertFalse(self.commands)

    def test_consent_revoked_during_ocr(self):
        def revoke(frame):
            self.config["我已了解键鼠模拟的封号风险"] = False
            return self.ocr
        self.task.ocr.side_effect = revoke
        self.assertFalse(self.request()["ok"])
        self.assertFalse(self.commands)

    def test_protected_post_screen_does_not_trigger_second_command(self):
        self.task.ocr.side_effect = [self.ocr, [data.box("购买")]]
        result = self.request()
        self.assertFalse(result["ok"])
        self.assertNotIn("held_seconds", result)
        self.assertEqual(len(self.commands), 1)

    def test_approved_single_station_and_duplicate(self):
        client = Client(self.directory, timeout=4)
        write = ai_control.write_json
        def process(path, packet):
            write(path, packet)
            if path == self.inbox:
                self.task.ai_serve()
        with client.exclusive(), patch.object(ai_control, "write_json", side_effect=process):
            point = dict(data.proof("select", self.image), stamp=time.monotonic())
            result = client.send("click", x=.45, y=.55, front=False, child_guard=point)
            self.assertTrue(result["ok"], result["msg"])
            self.image = data.screen(True)
            self.ocr += [data.box("花园模拟节点", 685, 24), data.box("传送", 690, 412)]
            evidence = dict(data.proof("transfer", self.image), stamp=time.monotonic())
            result = client.send("click", x=.87, y=.92, front=False, child_guard=evidence)
        self.assertIs(result["ok"], True, result["msg"])
        self.assertIs(result["idle"], True)
        self.assertFalse(self.request(id=result["id"])["ok"])
        # 换一个编号、客户端，甚至重新取一帧，也不能沿用已经消费的选择。
        for stamp in (evidence["stamp"], time.monotonic()):
            with Client(self.directory, timeout=4).exclusive() as session:
                retry = self.request(op="click", x=.87, y=.92, child_guard=dict(evidence, stamp=stamp))
                self.assertFalse(retry["ok"])
        self.assertEqual(len(self.commands), 2)
        self.assertEqual(self.commands[0][0], "click")
