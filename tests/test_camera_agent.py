import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from src.kibo import camera_agent as ca


class FakeBackend:
    def __init__(self):
        self.events = []

    def key(self, vk, down):
        self.events.append(("key", vk, down))

    def move_relative(self, dx, dy):
        self.events.append(("move", dx, dy))

    def click(self, nx, ny):
        self.events.append(("click", nx, ny))

    def drag(self, x1, y1, x2, y2, seconds):
        self.events.append(("drag", x1, y1, x2, y2, seconds))


class KeyMapTests(unittest.TestCase):
    def test_names(self):
        self.assertEqual(ca.vk_code("w"), ord("W"))
        self.assertEqual(ca.vk_code("3"), ord("3"))
        self.assertEqual(ca.vk_code("space"), 0x20)
        self.assertEqual(ca.vk_code("ESC"), 0x1B)
        self.assertEqual(ca.vk_code("f5"), 0x74)
        with self.assertRaises(ValueError):
            ca.vk_code("win")


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.t = [0.0]
        self.backend = FakeBackend()
        self.server = ca.InputServer(self.backend, "tok", clock=lambda: self.t[0])

    def test_commands(self):
        self.assertTrue(self.server.handle({"cmd": "key_down", "key": "w"})["ok"])
        self.assertEqual(self.server.held, {ord("W")})
        self.server.handle({"cmd": "key_up", "key": "w"})
        self.assertEqual(self.server.held, set())
        self.server.handle({"cmd": "move_relative", "dx": 30})
        self.assertIn(("move", 30, 0), self.backend.events)
        self.assertIn("error", self.server.handle({"cmd": "move_relative", "dx": 99999}))
        self.assertIn("error", self.server.handle({"cmd": "type", "text": "hi"}))
        self.assertIn("error", self.server.handle({"cmd": "key_down", "key": "win"}))

    def test_click_only_inside_window(self):
        self.assertTrue(self.server.handle({"cmd": "click", "x": .5, "y": .5})["ok"])
        self.assertIn("error", self.server.handle({"cmd": "click", "x": 1.2, "y": .5}))
        self.assertIn("error", self.server.handle({"cmd": "click", "x": "a", "y": .5}))
        self.assertEqual([e for e in self.backend.events if e[0] == "click"], [("click", .5, .5)])

    def test_drag_only_inside_window(self):
        self.assertTrue(self.server.handle({"cmd": "drag", "x1": .3, "y1": .5, "x2": .5, "y2": .5, "seconds": 9})["ok"])
        self.assertIn("error", self.server.handle({"cmd": "drag", "x1": .3, "y1": .5, "x2": 1.5, "y2": .5}))
        self.assertIn("error", self.server.handle({"cmd": "drag", "x1": .3}))
        self.assertEqual([e for e in self.backend.events if e[0] == "drag"], [("drag", .3, .5, .5, .5, 2)])

    def test_old_helper_is_told_to_quit(self):
        listener = socket.create_server(("127.0.0.1", 0))
        got = []

        def old_helper():
            c, _ = listener.accept()
            f = c.makefile("rwb")
            for line in f:
                msg = json.loads(line)
                got.append(msg["cmd"])
                f.write(b'{"ok": true, "admin": true, "version": 1}' + b"\n"); f.flush()
            c.close()

        threading.Thread(target=old_helper, daemon=True).start()
        with tempfile.TemporaryDirectory() as d:
            conn = Path(d) / "c.json"
            conn.write_text(json.dumps({"port": listener.getsockname()[1], "token": "tok"}), encoding="utf-8")
            client = ca.ChildInputClient(project_dir=d, conn_file=conn)
            with self.assertRaises(ConnectionError):
                client._connect(sleep=lambda s: None)
        listener.close()
        self.assertEqual(got, ["hello", "quit"])

    def test_watchdog_releases_held_keys(self):
        self.server.handle({"cmd": "key_down", "key": "w"})
        self.t[0] = 1.0
        self.assertFalse(self.server.watchdog_tick())
        self.t[0] = 3.5
        self.assertTrue(self.server.watchdog_tick())
        self.assertEqual(self.server.held, set())
        self.assertEqual(self.backend.events[-1], ("key", ord("W"), False))

    def test_connection_auth_and_release_on_disconnect(self):
        a, b = socket.socketpair()
        th = threading.Thread(target=ca.serve_connection, args=(self.server, b))
        th.start()
        f = a.makefile("rwb")

        def send(msg):
            f.write((json.dumps(msg) + "\n").encode()); f.flush()
            return json.loads(f.readline())

        self.assertTrue(send({"cmd": "hello", "token": "tok"})["ok"])
        self.assertTrue(send({"cmd": "key_down", "key": "d"})["ok"])
        f.close(); a.close()
        th.join(3)
        self.assertEqual(self.server.held, set())
        self.assertEqual(self.backend.events[-1], ("key", ord("D"), False))

    def test_bad_token_rejected(self):
        a, b = socket.socketpair()
        th = threading.Thread(target=ca.serve_connection, args=(self.server, b))
        th.start()
        f = a.makefile("rwb")
        f.write(b'{"cmd": "hello", "token": "nope"}\n'); f.flush()
        self.assertEqual(json.loads(f.readline()), {"error": "unauthorized"})
        th.join(3)
        self.assertEqual(self.backend.events, [])
        f.close(); a.close()


class ClientTests(unittest.TestCase):
    def test_ensure_launches_then_connects(self):
        with tempfile.TemporaryDirectory() as d:
            conn = Path(d) / "c.json"
            backend = FakeBackend()
            server = ca.InputServer(backend, "tok")
            listener = socket.create_server(("127.0.0.1", 0))
            port = listener.getsockname()[1]

            def accept():
                c, _ = listener.accept()
                ca.serve_connection(server, c)

            launched = []

            class Agent:
                def call(self, cmd, **kw):
                    launched.append((cmd, kw))
                    conn.write_text(json.dumps({"port": port, "token": "tok"}), encoding="utf-8")
                    threading.Thread(target=accept, daemon=True).start()

            client = ca.ChildInputClient(project_dir=d, agent_factory=Agent, conn_file=conn)
            orig = ca._is_admin
            ca._is_admin = lambda: True
            try:
                client.ensure(timeout=3, sleep=lambda s: None)
                self.assertEqual(launched[0][0], "launch")
                self.assertTrue(client.call("tap", key="1", seconds=0)["ok"])
            finally:
                ca._is_admin = orig
                client.close()
                listener.close()
            self.assertIn(("key", ord("1"), True), backend.events)


if __name__ == "__main__":
    unittest.main()
