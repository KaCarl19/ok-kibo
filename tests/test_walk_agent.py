"""仅用模拟连接、输入后端和时钟核对 v6 试走守卫。"""
import math
import socket
import threading
import unittest
from unittest.mock import Mock, call, patch

from src.kibo import camera_agent as ca


def request(cmd: str = "tap", **changes: object) -> dict:
    data = dict(cmd=cmd, walk_v1=True, expected_window=[42, 1280, 720], expires=10.65)
    if cmd == "tap":
        data.update(key="w", seconds=.08)
    else:
        data.update(dx=-900, dy=0)
    return {**data, **changes}


class OfflineClient(ca.ChildInputClient):
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.sock = Mock(spec=socket.socket)
        self._connect = Mock(side_effect=AssertionError("禁止重连"))
        self._roundtrip = Mock()


class WalkAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 10.
        clock = patch.object(ca.time, "monotonic", side_effect=lambda: self.now)
        self.addCleanup(clock.stop)
        clock.start()
        self.backend = Mock()
        self.server = ca.InputServer(self.backend, "fake", clock=lambda: self.now)
        self.server.sleep = self.advance
        self.conn = object()

    def advance(self, seconds: float) -> None:
        self.assertFalse(self.server.lock.locked())
        self.now += seconds

    def test_ping_and_legacy(self) -> None:
        with patch.object(ca, "_session_id", return_value=1), patch.object(ca, "_is_admin"):
            state = self.server.handle({"cmd": "ping"})
        self.assertEqual(state["version"], ca.VERSION)
        self.assertIs(state["walk_guard_v1"], True)
        old = dict(cmd="move_relative", dx=901, dy=2)
        self.assertIn("error", self.server.handle(dict(old, expected_window=[42, 1280, 720])))
        self.assertEqual(self.server.handle(old), {"ok": True})
        self.backend.move_relative.assert_called_once_with(901, 2)
        reply = self.server.handle(dict(cmd="tap", key="g", seconds=.065))
        self.assertNotIn("walk_guard_v1", reply)
        self.assertAlmostEqual(ca.tap_seconds(reply, .065), .065)

    def test_tap_limits_and_release(self) -> None:
        for key in ("w", "s"):
            for seconds in (.03, .08, .12, .24):
                self.now = 10.
                msg = request(key=key, seconds=seconds)
                result = self.server.handle(msg, connection=self.conn)
                self.assertIs(result["walk_guard_v1"], True)
                self.assertAlmostEqual(ca.tap_seconds(result, seconds), seconds)
                self.assertEqual(self.backend.key.call_args_list[-2:],
                                 [call(ord(key.upper()), down) for down in (True, False)])
                self.assertFalse(self.server.held or self.server.taps)

    def test_turn_limits(self) -> None:
        for dx in (-900, -1, 1, 900):
            result = self.server.handle(request("move_relative", dx=dx), connection=self.conn)
            self.assertEqual(result, {"ok": True, "walk_guard_v1": True})
            self.backend.move_relative.assert_called_with(dx, 0)
        self.assertEqual(self.backend.guard_window.call_count, 4)

    def test_strict_request_and_no_fallback(self) -> None:
        invalid = [request(seconds=x) for x in (True, ".08", 0, .0299, .031, .0799, .2401, math.nan, math.inf)]
        invalid += [request(key=k) for k in ("W", " s", "g", "a", None, [])]
        invalid += [request("move_relative", dx=x) for x in (0, True, 1., -901, 901, math.inf, math.nan)]
        invalid += [request("move_relative", dy=y) for y in (False, 0., 1, -1)]
        invalid += [dict(request(), cmd=c) for c in ("click", "drag", "key_down", "quit", "ping", "release_all")]
        for cmd in ("tap", "move_relative"):
            msg = request(cmd)
            self.assertIn("error", self.server.handle(msg))
            invalid += [{k: v for k, v in msg.items() if k != missing}
                        for missing in msg if missing != "walk_v1"]
            invalid += [dict(msg, walk_v1=x) for x in (False, None, 1, "true")]
            invalid += [dict(msg, expires=x) for x in (True, None, "10.1", 10., 9., 10.65001, math.nan, math.inf)]
            invalid += [dict(msg, expected_window=w) for w in ([], [1, 2], [True, 2, 3], [1, 2, 0], (1, 2, 3))]
            invalid.append(dict(msg, extra=True))
        for msg in invalid:
            with self.subTest(msg=msg):
                self.assertIn("error", self.server.handle(msg, connection=self.conn))
        self.assertEqual(self.backend.mock_calls, [])

    def test_busy_window_failure_and_expiry_during_guard(self) -> None:
        for cmd in ("tap", "move_relative"):
            self.now = 10.
            self.server.held.add(65)
            self.assertIn("error", self.server.handle(request(cmd), connection=self.conn))
            self.server.held.clear()
            self.backend.guard_window.side_effect = ValueError("失焦")
            self.assertIn("error", self.server.handle(request(cmd), connection=self.conn))
            self.backend.guard_window.side_effect = lambda window: setattr(self, "now", 10.65)
            self.assertIn("error", self.server.handle(request(cmd), connection=self.conn))
        self.backend.key.assert_not_called()
        self.backend.move_relative.assert_not_called()
        self.assertFalse(self.server.held or self.server.taps)

    def test_interrupted_tap_has_no_success_flag(self) -> None:
        self.server.sleep = lambda seconds: self.server.release_all()
        reply = self.server.handle(request(), connection=self.conn)
        self.assertIn("error", reply)
        self.assertNotIn("walk_guard_v1", reply)
        self.assertFalse(self.server.held)

    def test_bound_roundtrip_under_lock(self) -> None:
        client = OfflineClient()

        def exchange(msg: dict) -> dict:
            self.assertTrue(client.lock.locked())
            return self.server.handle(msg, connection=self.conn)

        client._roundtrip.side_effect = exchange
        with patch.object(ca, "_session_id", return_value=1), patch.object(ca, "_is_admin"):
            for msg in ({"cmd": "ping"}, request(), request("move_relative"), {"cmd": "release_all"}):
                self.assertIs(client.call_bound(client.sock, **msg)["ok"], True)
        self.assertEqual(client._roundtrip.call_count, 4)
        client._connect.assert_not_called()

    def test_bound_rejects_unbound_and_unknown(self) -> None:
        client = OfflineClient()
        original = client.sock
        for msg in (request(key="g"), request("move_relative", dx=0), request(walk_v1=1),
                    request(expires=10.), {"cmd": "tap"}, {"cmd": "click"}, {"cmd": "quit"},
                    {"cmd": "ping", "extra": 1}, {"cmd": "release_all", "walk_v1": True}):
            with self.assertRaises(ca.ChildInputError):
                client.call_bound(original, **msg)
        with self.assertRaises(ca.ChildInputError):
            client.call(**request())
        with self.assertRaises(ca.ChildInputError):
            client.call_bound(Mock(spec=socket.socket), "ping")
        original.close.assert_not_called()
        client.sock = None
        with self.assertRaises(ca.ChildInputError):
            client.call_bound(original, "ping")
        client._roundtrip.assert_not_called()
        client._connect.assert_not_called()

    def test_bound_never_replays_even_query_or_release(self) -> None:
        for msg in ({"cmd": "ping"}, {"cmd": "release_all"}, request(), request("move_relative")):
            client = OfflineClient()
            original = client.sock
            client._roundtrip.side_effect = [ConnectionError(), {"ok": True}]
            with self.assertRaises(ca.ChildInputError):
                client.call_bound(original, **msg)
            client._roundtrip.assert_called_once()
            client._connect.assert_not_called()
            original.close.assert_called_once()
            self.assertIsNone(client.sock)

    def test_bound_invalid_reply_closes_and_preserves_elapsed(self) -> None:
        for reply in (None, {}, {"ok": 1}, {"ok": True, "held_seconds": .08},
                      {"ok": True, "walk_guard_v1": 1, "held_seconds": .08},
                      {"ok": True, "walk_guard_v1": True, "held_seconds": math.nan},
                      {"ok": True, "walk_guard_v1": True, "held_seconds": .231},
                      {"error": "提前松开", "held_seconds": .02}):
            client = OfflineClient()
            client._roundtrip.return_value = reply
            with self.assertRaises(ca.ChildInputError) as error:
                client.call_bound(client.sock, **request())
            if reply and "error" in reply:
                self.assertEqual(error.exception.held_seconds, .02)
            client._roundtrip.assert_called_once()
            self.assertIsNone(client.sock)
