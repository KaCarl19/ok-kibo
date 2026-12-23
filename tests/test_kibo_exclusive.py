"""单次子会话核验。仅操作临时通道，回执由测试生成，不加载游戏或窗口后端。"""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo import ai_control as protocol
from tools import kibo_ctl


class ExclusiveClientTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.client = kibo_ctl.Client(self.root, timeout=1.)
        self.session = dict(token="synthetic", pid=101, started="initial", hwnd=0,
                            allow_paid=False, supports_ttl=True, child_guard_v1=True)
        self.proof = dict(session=7, source=[72, 3.5], window=[51, 1280, 720], intent="open_map",
                          name="", view=[123, 456], stamp=100.)
        self.cmd = self.root / "cmd.json"
        self.result = self.root / "result.json"
        self.enterContext(protocol.lock(self.root / "server.lock"))
        self.publish(self.session)
        self.front = self.enterContext(patch.object(kibo_ctl, "_front", side_effect=AssertionError))
        self.now = 100.
        self.received = []
        self.clock = SimpleNamespace(monotonic=lambda: self.now, sleep=Mock(side_effect=self.tick))
        self.enterContext(patch.object(kibo_ctl, "time", self.clock))

    def publish(self, session):
        protocol.write_json(self.root / "session.json", session)

    def tick(self, seconds):
        self.now += seconds
        if self.cmd.exists():
            command = json.loads(self.cmd.read_bytes())
            self.cmd.unlink()
            self.received.append(command)
            receipt = dict(id=command["id"], ok=True)
            if "child_guard" in command:
                receipt.update(child_guard_v1=True, helper_version=kibo_ctl.INPUT_HELPER_VERSION, idle=True)
            protocol.write_json(self.result, receipt)

    def guarded_request(self):
        return self.client.send("key", key="m", duration=.065, front=False, child_guard=self.proof)

    def assert_locked(self):
        with self.assertRaises(BlockingIOError), protocol.lock(self.root / "client.lock"):
            self.fail("独占期间文件锁不应释放")

    def assert_stopped(self):
        with self.assertRaises(kibo_ctl.Offline):
            self.client.send("state", front=False)

    def test_holds_original_file_lock_between_calls_and_releases_on_exit(self):
        with self.client.exclusive() as session:
            self.assertEqual(session, self.session)
            self.assert_locked()
            self.assertIs(self.client.send("state", front=False)["ok"], True)
            self.assert_locked()
            with self.assertRaises(BlockingIOError), kibo_ctl.Client(self.root).exclusive():
                self.fail("另一客户端进入了独占段")
            with self.assertRaises(BlockingIOError), self.client.exclusive():
                self.fail("不允许嵌套独占")
            with ThreadPoolExecutor(max_workers=1) as pool:
                with self.assertRaises(BlockingIOError):
                    pool.submit(self.guarded_request).result(timeout=2.)
            self.assertIs(self.guarded_request()["ok"], True)
            self.assert_locked()
        with protocol.lock(self.root / "client.lock"):
            self.assertEqual([cmd["op"] for cmd in self.received], ["state", "key"])

    def test_exception_releases_lock_and_restores_regular_client(self):
        with self.assertRaisesRegex(RuntimeError, "中止"), self.client.exclusive():
            raise RuntimeError("中止")
        with self.assertRaises(ValueError):
            self.guarded_request()
        self.assertIs(self.client.send("state")["ok"], True)

    def test_rejects_incomplete_legacy_desktop_and_paid_sessions(self):
        for key in ("hwnd", "supports_ttl", "child_guard_v1", "allow_paid"):
            missing = self.session.copy()
            del missing[key]
            self.publish(missing)
            with self.subTest(missing=key), self.assertRaises(kibo_ctl.Offline), self.client.exclusive():
                self.fail("缺少必要声明")
        for key, value in (("hwnd", 23), ("hwnd", False), ("hwnd", 0.), ("token", 45),
                           ("allow_paid", True), ("allow_paid", 0), ("child_guard_v1", False),
                           ("child_guard_v1", 1), ("supports_ttl", False), ("supports_ttl", 1)):
            self.publish(dict(self.session, **{key: value}))
            with self.subTest(key=key, value=value), self.assertRaises(kibo_ctl.Offline), self.client.exclusive():
                self.fail("独占核验接受了不安全会话")
        self.assertFalse(self.cmd.exists())
        self.front.assert_not_called()

    def test_existing_claim_or_command_not_touched_on_entry_or_before_send(self):
        for name in ("cmd.json", "cmd.claim"):
            path = self.root / name
            path.write_bytes(b"pending")
            with self.subTest(name=name), self.assertRaises(BlockingIOError), self.client.exclusive():
                self.fail("未拒绝已有命令")
            self.assertEqual(path.read_bytes(), b"pending")
            path.unlink()
            with self.client.exclusive():
                path.write_bytes(b"pending")
                with self.assertRaises(BlockingIOError):
                    self.guarded_request()
                self.assertEqual(path.read_bytes(), b"pending")
                path.unlink()
                self.assert_stopped()
        self.clock.sleep.assert_not_called()

    def test_proof_is_envelope_only_and_read_operations_do_not_raise_focus(self):
        validate_args = protocol.validate

        def validate_plain(cmd, token):
            self.assertNotIn("child_guard", cmd)
            self.assertNotIn("ttl_s", cmd)
            return validate_args(cmd, token)

        with self.client.exclusive(), patch.object(protocol, "validate", side_effect=validate_plain) as validate:
            self.guarded_request()
            self.client.send("drag", x1=.1, y1=.2, x2=.4, y2=.5, duration=.48,
                             front=False, child_guard=dict(self.proof, intent="pan"))
            self.client.send("click", x=.6, y=.7, front=False, child_guard=dict(self.proof, intent="select"))
            self.client.send("ocr", region=[0, 0, .5, 1], front=False)
            self.client.send("state", front=False)
            self.assertEqual(validate.call_count, 5)
        self.assertEqual([cmd["op"] for cmd in self.received], ["key", "drag", "click", "ocr", "state"])
        intents = {"key": "open_map", "drag": "pan", "click": "select"}
        for cmd in self.received:
            self.assertEqual(cmd["token"], self.session["token"])
            self.assertAlmostEqual(cmd["ttl_s"], .9)
            self.assertNotIn("front", cmd)
            if cmd["op"] in intents:
                self.assertEqual(cmd["child_guard"], dict(self.proof, intent=intents[cmd["op"]]))
            else:
                self.assertNotIn("child_guard", cmd)
        self.assertEqual(self.received[0]["duration"], .065)
        self.front.assert_not_called()

    def test_new_request_id_cannot_repeat_transfer_in_same_scope(self):
        with self.client.exclusive():
            proof = dict(self.proof, intent="transfer", name="模拟站点", stamp=100.)
            self.client.send("click", x=.87, y=.92, front=False, child_guard=proof)
            with self.assertRaises(kibo_ctl.Offline):
                self.client.send("click", x=.87, y=.92, front=False, child_guard=dict(proof, stamp=100.1))
            self.assert_stopped()
        self.assertEqual(len(self.received), 1)

    def test_reopening_scope_cannot_replay_an_uncertain_transfer_sample(self):
        proof = dict(self.proof, intent="transfer", name="模拟站点")

        def request(evidence):
            return self.client.send("click", x=.87, y=.92, front=False, child_guard=evidence)

        def lose_reply(seconds):
            self.tick(seconds)
            self.result.unlink()
            raise PermissionError("模拟回执丢失")

        self.clock.sleep.side_effect = lose_reply
        with self.client.exclusive(), self.assertRaises(PermissionError):
            request(proof)
        self.clock.sleep.side_effect = self.tick
        for stamp in (100., 99.):
            with self.subTest(stamp=stamp), self.client.exclusive(), self.assertRaises(kibo_ctl.Offline):
                request(dict(proof, stamp=stamp))
        self.assertEqual(len(self.received), 1)

    def test_future_timestamp_does_not_consume_a_new_valid_sample(self):
        proof = dict(self.proof, intent="transfer", name="模拟站点")
        with self.client.exclusive(), self.assertRaises(ValueError):
            self.client.send("click", x=.87, y=.92, front=False, child_guard=dict(proof, stamp=999.))
        self.assertFalse(self.cmd.exists())
        with self.client.exclusive():
            result = self.client.send("click", x=.87, y=.92, front=False, child_guard=proof)
            self.assertIs(result["ok"], True)
        self.assertEqual(len(self.received), 1)

    def test_session_agent_and_window_are_bound_across_guarded_requests(self):
        for field, value in (("session", 8), ("source", [72, 6.]), ("window", [52, 1280, 720])):
            with self.subTest(field=field), self.client.exclusive():
                self.received.clear()
                self.guarded_request()
                proof = dict(self.proof, intent="select")
                proof[field] = value
                with self.assertRaises(kibo_ctl.Offline):
                    self.client.send("click", x=.4, y=.5, front=False, child_guard=proof)
                self.assert_stopped()
                self.assertEqual(len(self.received), 1)

    def test_plain_or_wrong_version_success_does_not_confirm_guarded_action(self):
        for change in (dict(child_guard_v1=1), dict(idle=False), dict(helper_version=5),
                       dict(helper_version=float(kibo_ctl.INPUT_HELPER_VERSION)), None):
            def partial_reply(seconds):
                self.tick(seconds)
                result = json.loads(self.result.read_bytes())
                if change is None:
                    result = dict(id=result["id"], ok=True)
                else:
                    result.update(change)
                protocol.write_json(self.result, result)

            self.clock.sleep.side_effect = partial_reply
            with self.subTest(change=change), self.client.exclusive():
                self.received.clear()
                with self.assertRaises(kibo_ctl.Offline):
                    self.guarded_request()
                self.assert_stopped()
                self.assertEqual(len(self.received), 1)

    def test_denied_calls_cannot_reach_either_transport_or_host_focus(self):
        with self.assertRaises(ValueError):
            self.guarded_request()
        for op, args in (("ocr", {}), ("state", dict(front=True)), ("key", dict(key="m", front=False)),
                         ("key", dict(key="m", child_guard=self.proof, front=0)),
                         ("key", dict(key="m", child_guard=self.proof)),
                         ("click", dict(x=.3, y=.4, front=False, child_guard=[])),
                         ("drag", dict(x1=.1, y1=.2, x2=.4, y2=.5, front=False, child_guard=None)),
                         ("state", dict(front=False, child_guard=self.proof)),
                         ("ocr", dict(front=False, ttl_s=123))):
            with self.subTest(op=op, args=args), self.client.exclusive(), self.assertRaises(ValueError):
                self.client.send(op, **args)
        for op in protocol.FIELDS.keys() - {"state", "ocr", "key", "drag", "click"}:
            with self.subTest(op=op), self.client.exclusive(), self.assertRaises(ValueError):
                self.client.send(op, front=False, child_guard=self.proof)
        self.front.assert_not_called()
        self.assertFalse(self.cmd.exists())
        self.clock.sleep.assert_not_called()

    def test_session_snapshot_not_aliased_and_whole_identity_checked_before_write(self):
        for key, replacement in (("token", "other"), ("pid", 102), ("started", "later"),
                                 ("allow_paid", True), ("hwnd", 99), ("child_guard_v1", 1)):
            self.publish(self.session)
            with self.subTest(key=key), self.client.exclusive() as visible:
                visible[key] = replacement
                self.publish(visible)
                with self.assertRaises(kibo_ctl.Offline):
                    self.guarded_request()
                self.publish(self.session)
                self.assert_stopped()
        self.assertFalse(self.cmd.exists())
        self.clock.sleep.assert_not_called()

    def test_session_change_during_result_read_discards_matching_success(self):
        read = Path.read_text

        def changed(path, *args, **kwargs):
            result = read(path, *args, **kwargs)
            if path == self.result:
                self.publish(dict(self.session, started="new"))
            return result

        with self.client.exclusive(), patch.object(Path, "read_text", changed):
            with self.assertRaises(kibo_ctl.Offline):
                self.guarded_request()
            self.assert_stopped()
        self.assertEqual(len(self.received), 1)

    def test_expiry_before_write_and_late_success_both_stop(self):
        with self.client.exclusive():
            def slow_read(directory):
                self.now += 1.
                return self.session
            with patch.object(kibo_ctl, "session_info", side_effect=slow_read), self.assertRaises(TimeoutError):
                self.guarded_request()
            self.assert_stopped()
        self.assertFalse(self.cmd.exists())
        with self.client.exclusive():
            self.clock.sleep.side_effect = lambda seconds: self.tick(1.)
            with self.assertRaises(TimeoutError):
                self.guarded_request()
            self.assert_stopped()
        self.assertEqual(len(self.received), 1)

    def test_stale_result_times_out_without_a_second_delivery(self):
        protocol.write_json(self.result, dict(id=100, ok=True))
        self.clock.sleep.side_effect = lambda seconds: setattr(self, "now", self.now + seconds)
        with self.client.exclusive(), patch.object(protocol, "write_json", wraps=protocol.write_json) as write:
            with self.assertRaises(TimeoutError):
                self.guarded_request()
            self.assert_stopped()
            write.assert_called_once()
        self.assertTrue(self.cmd.is_file())

    def test_stale_result_is_ignored_until_matching_reply_without_reposting(self):
        protocol.write_json(self.result, dict(id=99, ok=False))
        with self.client.exclusive(), patch.object(kibo_ctl.secrets, "randbits", return_value=100):
            result = self.guarded_request()
        self.assertIs(result["ok"], True)
        self.assertEqual(result["id"], 100)
        self.assertEqual(len(self.received), 1)

    def test_session_recheck_consumes_deadline_after_result_read(self):
        original = kibo_ctl.session_info

        def delayed(directory):
            if self.result.exists():
                self.now += 1.
            return original(directory)

        with self.client.exclusive(), patch.object(kibo_ctl, "session_info", side_effect=delayed):
            with self.assertRaises(TimeoutError):
                self.guarded_request()
            self.assert_stopped()
        self.assertEqual(len(self.received), 1)

    def test_write_failure_after_delivery_never_retries_or_cleans_pending_command(self):
        write = protocol.write_json

        def uncertain(path, cmd):
            write(path, cmd)
            raise BlockingIOError("模拟投递后报错")

        with self.client.exclusive(), patch.object(protocol, "write_json", side_effect=uncertain) as publish:
            with self.assertRaises(BlockingIOError):
                self.guarded_request()
            self.assert_stopped()
            publish.assert_called_once()
        self.assertTrue(self.cmd.is_file())
        self.clock.sleep.assert_not_called()

    def test_unreadable_or_ambiguous_result_stops_without_resend(self):
        for error in (PermissionError(), BlockingIOError(), OSError(), "bad json", "[]", "null",
                      '{"id":true,"ok":true}', '{"id":1,"ok":1}', '{"id":1}', '{"id":1,"ok":true,"error":""}'):
            with self.subTest(error=repr(error)), self.client.exclusive(), \
                    patch.object(kibo_ctl.secrets, "randbits", return_value=1), \
                    patch.object(Path, "read_text", side_effect=[error]) as read, \
                    patch.object(protocol, "write_json", wraps=protocol.write_json) as write:
                with self.assertRaises((kibo_ctl.Offline, ValueError, OSError)):
                    self.guarded_request()
                self.assert_stopped()
                write.assert_called_once()
                read.assert_called_once()
                self.cmd.unlink()

    def test_explicit_failure_is_returned_and_no_new_command_can_follow(self):
        def reject(seconds):
            self.tick(seconds)
            protocol.write_json(self.result, dict(id=self.received[-1]["id"], ok=False, msg="已取消"))

        self.clock.sleep.side_effect = reject
        with self.client.exclusive():
            self.assertIs(self.guarded_request()["ok"], False)
            self.assert_stopped()
        self.assertEqual(len(self.received), 1)

    def test_regular_legacy_command_keeps_old_envelope(self):
        self.publish(dict(token="legacy"))
        result = self.client.send("key", key="m", front=False)
        self.assertIs(result["ok"], True)
        self.assertEqual(self.received, [dict(token="legacy", op="key", key="m", id=result["id"])])
