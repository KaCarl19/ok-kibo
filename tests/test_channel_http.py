"""本机 HTTP 服务（channel/server_http）：起停、令牌、跨站请求、超长和超慢的请求、并发、长轮询。
只连自己开在 127.0.0.1 随机端口上的服务，文件都写在临时文件夹里。"""
import http.client
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

import win32api
import win32security as w

from src.kibo.channel import audit, guard, server_http as h
from src.kibo.channel import tools as t
from src.kibo.channel.events import Event
from src.kibo.channel.state import Observation
from tests.test_channel_guard import world


class Quick(h.Service):
    """上限都收紧，测试才跑得快。不改全局的东西，几组测试可以同时跑。"""
    slow_s, tick_s, at_once, waiting, connections = .5, .1, 2, 2, 8


class Quiet(Quick):
    """不自己看游戏，由测试喂事件。"""
    tick_s = 3600.


class Served(unittest.TestCase):
    """开着一个服务。查资料一律查空的资料库，看状态用编的观测。"""
    KIND = Quiet

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "ai_control"
        self.now = {"mounted": True}
        self.live = t.Live(self.look)
        self.book = audit.Audit(self.folder)
        self.did = []
        self.channel = self.make()
        self.service = self.start()

    def start(self, channel=None, kind=None):
        service = (kind or self.KIND)(channel or self.channel, self.folder)
        self.addCleanup(service.close)
        return service

    def look(self):
        return Observation(now=time.time(), page="world", combat=False, **self.now)

    def make(self, **more):
        desk = t.Desk(live=self.live, packs=self.folder / "没有", box=self.folder / "没有", roster=self.folder / "没有", runs=self.folder / "没有")
        return t.Channel(desk, audit=self.book, **more)

    def send(self, method, path, body=None, headers=None, token=None, service=None):
        """→ (状态码, 正文字典, 响应头)。"""
        service = service or self.service
        head = {"Authorization": f"Bearer {service.token if token is None else token}", **(headers or {})}
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        line = http.client.HTTPConnection("127.0.0.1", service.port, timeout=10)
        try:
            line.request(method, path, body, {k: v for k, v in head.items() if v is not None})
            got = line.getresponse()
            return got.status, json.loads(got.read().decode("utf-8")), dict(got.getheaders())
        finally:
            line.close()

    def until(self, ready):
        """等到条件成立。不靠「睡一会儿应该好了」：电脑忙的时候会不准。"""
        end = time.monotonic() + 10
        while not ready():
            self.assertLess(time.monotonic(), end, "等太久了")
            time.sleep(.01)

    def call(self, tool, args=None, **more):
        return self.send("POST", "/call", {"tool": tool, "args": args or {}}, **more)

    def raw(self, data, wait=5):
        """直接往端口里塞字节，收回全部。"""
        with socket.create_connection(("127.0.0.1", self.service.port), wait) as line:
            line.sendall(data)
            got = b""
            try:
                while piece := line.recv(65536):
                    got += piece
            except ConnectionError:
                pass
            return got


class LifeTests(Served):
    def test_starts_answers_and_stops(self):
        self.assertEqual(("127.0.0.1", self.service.port), self.service.server_address)
        self.assertEqual(200, self.call("get_state")[0])
        note = self.folder / "http" / "session.json"
        self.assertEqual({"url": self.service.url, "token": self.service.token, "pid": os.getpid()},
                         {k: v for k, v in json.loads(note.read_text(encoding="utf-8")).items() if k != "started"})
        port = self.service.port
        start = time.monotonic()
        self.service.close()
        self.service.close()                                             # 关两次也没事
        self.assertLess(time.monotonic() - start, 5)
        self.assertFalse(note.exists())
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), 1)
        self.assertFalse([x for x in self.service.hands if x.is_alive()])

    def test_serve_uses_the_real_limits(self):
        service = h.serve(self.channel, self.folder)
        self.addCleanup(service.close)
        self.assertIs(h.Service, type(service))
        self.assertEqual((10., 25., 4, 8, 32), (service.slow_s, service.wait_most, service.at_once, service.waiting, service.connections))
        self.assertEqual(200, self.call("get_state", service=service)[0])

    def test_token_is_long_random_and_new_every_time(self):
        other = self.start()
        self.assertRegex(self.service.token, r"^[0-9a-f]{64}$")
        self.assertNotEqual(self.service.token, other.token)
        self.assertEqual(401, self.call("get_state", token=other.token)[0])

    def test_closing_an_old_service_keeps_the_new_ones_note(self):
        other = self.start()
        self.service.close()
        self.assertEqual(other.token, json.loads((self.folder / "http" / "session.json").read_text(encoding="utf-8"))["token"])

    def assert_private(self):
        me = w.GetTokenInformation(w.OpenProcessToken(win32api.GetCurrentProcess(), w.TOKEN_QUERY), w.TokenUser)[0]
        for path in (self.folder / "http", self.folder / "http" / "session.json"):
            rules = w.GetFileSecurity(str(path), w.DACL_SECURITY_INFORMATION).GetSecurityDescriptorDacl()
            who = {w.ConvertSidToStringSid(rules.GetAce(i)[-1]) for i in range(rules.GetAceCount())}
            # 系统、管理员、我自己。明写着我自己，是因为软件以管理员身份开着时，文件算管理员的
            self.assertEqual({"S-1-5-18", "S-1-5-32-544", w.ConvertSidToStringSid(me)}, who)

    def test_only_this_user_can_read_the_token(self):
        self.assert_private()

    def test_a_folder_that_was_already_there_is_closed_too(self):
        """软件整个拷到别处以后，文件夹跟着那边的权限走，谁都能读。上回没设成的，这回也要补上。"""
        self.service.close()
        rules = w.GetFileSecurity(str(self.folder / "http"), w.DACL_SECURITY_INFORMATION).GetSecurityDescriptorDacl()
        rules.AddAccessAllowedAceEx(w.ACL_REVISION, 3, 0x1200a9, w.ConvertStringSidToSid("S-1-1-0"))          # 所有人可读
        w.SetFileSecurity(str(self.folder / "http"), w.DACL_SECURITY_INFORMATION, self.descriptor(rules))
        self.service = self.start()
        self.assert_private()

    @staticmethod
    def descriptor(rules):
        made = w.SECURITY_DESCRIPTOR()
        made.SetSecurityDescriptorDacl(1, rules, 0)
        return made

    def test_still_starts_when_permissions_cannot_be_set(self):
        """有的磁盘不分权限。查资料不该因为这个用不了，但要留一条警告。"""
        self.service.close()
        with patch.object(w, "SetNamedSecurityInfo", side_effect=w.error(5, "", "拒绝访问")), self.assertLogs(h.logger, "WARNING"):
            self.service = self.start()
        self.assertEqual(200, self.call("get_state")[0])

    def test_token_is_nowhere_else(self):
        self.call("get_state")
        self.call("get_state", token="猜的".encode().hex())
        self.send("GET", f"/tools?format={self.service.token}")
        for path in self.folder.rglob("*"):
            if path.is_file() and path.name != "session.json":
                self.assertNotIn(self.service.token, path.read_text(encoding="utf-8"))
        self.assertNotIn(self.service.token, repr(self.service) + str(vars(self.channel)))

    def test_it_watches_by_itself(self):
        self.start(kind=Quick)
        time.sleep(.4)
        self.now = {"mounted": False}
        self.assertEqual("下了坐骑", self.live.events(0, wait=6)[0][2].text)

    def test_no_port_no_note(self):
        taken = self.folder / "别处"
        taken.mkdir()
        (taken / "http").write_text("这个名字被一个文件占了", encoding="utf-8")
        with self.assertRaises(OSError):
            Quiet(self.channel, taken)
        self.assertEqual(200, self.call("get_state")[0])                 # 原来那个不受影响


class DoorTests(Served):
    """谁能进来。"""

    def nobody_got_in(self, code, **more):
        with patch.object(self.channel, "call", side_effect=AssertionError("不该走到这里")):
            got = self.call("get_state", **more)
        self.assertEqual(code, got[0], got[1])
        self.assertIs(False, got[1]["ok"])
        self.assertNotIn(self.service.token, json.dumps(got[1]))
        return got

    def test_wrong_tokens(self):
        for token in ("", "x", self.service.token[:-1], self.service.token.upper(), self.service.token + " "):
            if token != self.service.token + " ":                        # 尾部空格会被协议去掉
                self.nobody_got_in(401, token=token)
        for value in (None, self.service.token, f"Basic {self.service.token}", f"bearer {self.service.token}", "Bearer"):
            self.nobody_got_in(401, headers={"Authorization": value})

    def test_every_door_needs_the_token(self):
        for method, path in (("GET", "/tools"), ("GET", "/state"), ("GET", "/events"), ("POST", "/call"), ("GET", "/没有".encode().hex())):
            self.assertEqual(401, self.send(method, path, token="x")[0], path)

    def test_token_in_the_address_does_not_count(self):
        self.assertEqual(401, self.send("GET", f"/tools?token={self.service.token}", token="")[0])

    def test_web_pages_are_turned_away_even_with_the_token(self):
        for origin in ("https://evil.example", "null", "", f"http://127.0.0.1:{self.service.port}"):
            got = self.nobody_got_in(403, headers={"Origin": origin})
            self.assertFalse([k for k in got[2] if k.lower().startswith("access-control")])
        self.nobody_got_in(403, headers={"Sec-Fetch-Site": "cross-site"})
        status, _, head = self.send("OPTIONS", "/call", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
        self.assertGreaterEqual(status, 400)
        self.assertFalse([k for k in head if k.lower().startswith("access-control")])

    def test_other_host_names_are_turned_away(self):
        # 域名改绑到 127.0.0.1 的网页，Host 还是它自己的域名
        for host in ("evil.example", f"evil.example:{self.service.port}", "127.0.0.1", f"127.0.0.1:{self.service.port + 1}", ""):
            self.nobody_got_in(403, headers={"Host": host})
        self.assertEqual(200, self.call("get_state", headers={"Host": f"localhost:{self.service.port}"})[0])

    def test_answers_are_plain_json(self):
        _, _, head = self.call("get_state")
        self.assertEqual("application/json; charset=utf-8", head["Content-Type"])
        self.assertEqual("no-store", head["Cache-Control"])
        self.assertEqual("nosniff", head["X-Content-Type-Options"])
        self.assertNotIn("Python", head["Server"])

    def test_only_these_doors(self):
        for path in ("/", "/approve", "/call/", "/../session.json", "/http/session.json", "/CALL"):
            self.assertEqual(404, self.send("POST", path, {})[0], path)
        for method, path in (("GET", "/call"), ("POST", "/tools"), ("POST", "/state"), ("POST", "/events")):
            self.assertEqual(405, self.send(method, path, {} if method == "POST" else None)[0], path)
        for method in ("PUT", "DELETE", "PATCH"):
            status, body, _ = self.send(method, "/call", {})
            self.assertEqual((501, False), (status, body["ok"]))


class ToolDoorTests(Served):
    def test_tools_in_both_formats(self):
        status, body, _ = self.send("GET", "/tools")
        self.assertEqual((200, t.INTRO, t.openai(self.channel.tools())), (status, body["intro"], body["tools"]))
        self.assertEqual(t.mcp(self.channel.tools()), self.send("GET", "/tools?format=mcp")[1]["tools"])
        self.assertEqual({"get_state", "lookup", "where_to_find", "suggest_team", "list_warehouse", "plan_home"},
                         {x["name"] for x in self.send("GET", f"/tools?format=mcp&group={quote('管家')}")[1]["tools"]})
        for query in ("format=xml", f"group={quote('没有')}"):
            status, body, _ = self.send("GET", f"/tools?{query}")
            self.assertEqual((400, False), (status, body["ok"]))

    def test_call(self):
        status, body, _ = self.call("get_state", {"detail": "简要"})
        self.assertEqual((200, {"ok", "text", "status"}, "found"), (status, set(body), body["status"]))
        self.assertIn("骑着坐骑", body["text"])

    def test_a_tool_that_finds_nothing_is_still_an_answer(self):
        for tool, args, status in (("lookup", {"name": "甲"}, "no_data"), ("lookup", {}, "bad_params"), ("没有", {}, "no_tool"),
                                   ("go_to", {"place": "甲"}, "not_ready")):
            code, body, _ = self.call(tool, args)
            self.assertEqual((200, False, status), (code, body["ok"], body["status"]))
            self.assertTrue(body["text"])

    def test_model_style_bodies_work_as_they_are(self):
        inner = {"name": "get_state", "arguments": json.dumps({"detail": "简要"}, ensure_ascii=False)}
        for body in (inner, {"id": "call_1", "type": "function", "function": inner}, {"tool": "看状态"}, {"tool": "get_state", "args": None}):
            self.assertEqual("found", self.send("POST", "/call", body)[1]["status"], body)

    def test_state(self):
        for detail, more in (("", False), ("简要", False), ("标准", False), ("完整", True)):
            status, body, _ = self.send("GET", "/state" + (f"?detail={quote(detail)}" if detail else ""))
            self.assertEqual((200, True, more), (status, body["ok"], "state" in body), detail)
        self.assertEqual("大世界", body["state"]["page"]["name"])
        self.assertEqual("未知", body["state"]["player"]["x"])
        self.assertEqual("bad_params", self.send("GET", f"/state?detail={quote('乱写')}")[1]["status"])

    def test_who_is_calling_goes_in_the_book(self):
        self.call("get_state", headers={"X-Client": quote("樱桃工作室")})
        self.call("get_state", headers={"User-Agent": "MyScript/1.0 (x)"})
        self.call("get_state", headers={"User-Agent": None})
        self.assertEqual(["樱桃工作室", "MyScript"], [row["who"] for row in self.book.rows(3)][:2])
        self.assertIn("樱桃工作室 用了「看状态」", self.book.tell(3))

    def test_nobody_can_say_yes_for_the_user(self):
        asks = guard.Asks()
        channel = self.make(actions={"capture": lambda: self.did.append(1), "stop": print}, asks=asks,
                            now=lambda: guard.Now(consent=True, playing=False, look=world()))
        service = self.start(channel)
        self.assertEqual("need_user", self.call("capture", service=service)[1]["status"])
        ask = asks.waiting()[0]
        for path in ("/approve", "/asks", f"/asks/{ask.id}/approve", "/confirm"):
            self.assertEqual(404, self.send("POST", path, {"id": ask.id}, service=service)[0])
        for args in ({"confirmed": True}, {"approve": ask.id}, {"force": True}):
            self.assertEqual("need_user", self.call("capture", args, service=service)[1]["status"])
        self.assertEqual([], self.did)
        asks.approve(ask.id)
        self.assertEqual("done", self.call("capture", service=service)[1]["status"])
        self.assertEqual([1], self.did)


class BodyTests(Served):
    def post(self, body, **headers):
        return self.send("POST", "/call", body, headers=headers)

    def test_too_long(self):
        big = json.dumps({"tool": "lookup", "args": {"name": "长" * h.BODY}}, ensure_ascii=False).encode()
        for _ in range(3):
            status, body, _ = self.post(big)                             # 说得清原因，不是「连接被重置」
            self.assertEqual((413, False), (status, body["ok"]))
        self.assertIn(b" 413 ", self.raw(self.head(length="9" * 5000)))
        self.assertEqual(200, self.call("get_state")[0])

    def head(self, length=None, *more):
        rows = [f"POST /call HTTP/1.1", f"Host: 127.0.0.1:{self.service.port}", f"Authorization: Bearer {self.service.token}", *more]
        return "\r\n".join(rows + ([f"Content-Length: {length}"] if length is not None else [])).encode() + b"\r\n\r\n"

    def test_length_must_be_plain(self):
        self.assertIn(b" 411 ", self.raw(self.head()))
        self.assertIn(b" 411 ", self.raw(self.head(None, "Transfer-Encoding: chunked") + b"5\r\nhello\r\n0\r\n\r\n"))
        self.assertIn(b" 411 ", self.raw(self.head(5, "Transfer-Encoding: chunked") + b"5\r\nhello\r\n0\r\n\r\n"))
        for length in ("-1", "+5", "5.0", "0x5", "五", "", " "):
            self.assertIn(b" 400 ", self.raw(self.head(length.encode("utf-8").decode("latin-1")) + b"{}   "), length)

    def test_not_json(self):
        for body in (b"", b"abc", b"[1]", b'"x"', b"null", b"\xff\xfe\x00", b'{"tool": ', b"[" * 60000, b'{"a":' * 10000):
            status, answer, _ = self.post(body)
            self.assertEqual((400, False), (status, answer["ok"]), body[:20])

    def test_strange_but_valid_json(self):
        for body in ({}, {"tool": None}, {"tool": 5}, {"tool": ["get_state"]}, {"tool": {"name": "get_state"}}):
            self.assertEqual("no_tool", self.post(body)[1]["status"], body)
        for args in ([1], "不是对象", 5, True):
            self.assertEqual("bad_params", self.post({"tool": "lookup", "args": args})[1]["status"], args)

    def test_slow_senders_are_cut_off(self):
        start = time.monotonic()
        self.assertIn(b" 408 ", self.raw(self.head(50) + b'{"tool"'))
        self.assertLess(time.monotonic() - start, 3)
        with socket.create_connection(("127.0.0.1", self.service.port), 5) as line:      # 一个字节一个字节地拖
            line.sendall(self.head(500))
            start = time.monotonic()
            try:
                while time.monotonic() - start < 5:
                    line.sendall(b" ")
                    time.sleep(.05)
            except OSError:
                pass
            self.assertLess(time.monotonic() - start, 4)

    def test_dribbling_the_head_does_not_hold_the_line(self):
        with socket.create_connection(("127.0.0.1", self.service.port), 5) as line:          # 连请求头都不肯写完
            line.sendall(b"GET /tools HTTP/1.1\r\n")
            start = time.monotonic()
            try:
                while time.monotonic() - start < 5:
                    line.sendall(b"X-A: b\r\n")
                    time.sleep(.05)
            except OSError:
                pass
            self.assertLess(time.monotonic() - start, 3)

    def test_half_a_body_then_gone(self):
        with socket.create_connection(("127.0.0.1", self.service.port), 5) as line:
            line.sendall(self.head(50) + b'{"tool"')
            line.shutdown(socket.SHUT_WR)
            self.assertIn(b" 400 ", line.recv(4096))

    def test_garbage_does_not_kill_it(self):
        for data in (b"\x00\xff\x16\x03\x01" * 20 + b"\r\n\r\n", b"GET\r\n\r\n", b"GET / HTTP/9.9\r\n\r\n", b"A" * 70000 + b"\r\n\r\n",
                     b"GET /tools HTTP/1.1\r\n" + b"X: y\r\n" * 300 + b"\r\n", b"\r\n\r\n", b""):
            with socket.create_connection(("127.0.0.1", self.service.port), 5) as line:
                line.sendall(data)
                line.shutdown(socket.SHUT_WR)
                try:
                    got = line.recv(65536)
                except ConnectionError:
                    got = b""
                self.assertNotIn(b"Traceback", got)
                self.assertNotIn(b"<html", got.lower())
        self.assertEqual(200, self.call("get_state")[0])


class CrowdTests(Served):
    def setUp(self):
        self.gate, self.inside = None, threading.Semaphore(0)
        super().setUp()

    def look(self):
        if self.gate:                                                    # 卡在半路的查询
            self.inside.release()
            self.gate.wait(10)
        return super().look()

    @contextmanager
    def busy(self):
        """能同时做几件，就让几件卡在半路。"""
        got, self.gate = [], threading.Event()
        crowd = [threading.Thread(target=lambda: got.append(self.call("get_state")[0])) for _ in range(Quick.at_once)]
        [x.start() for x in crowd]
        try:
            for _ in crowd:
                self.assertTrue(self.inside.acquire(timeout=5))
            yield got
        finally:
            gate, self.gate = self.gate, None
            gate.set()
            [x.join(10) for x in crowd]

    def test_extra_ones_are_told_to_wait(self):
        with self.busy() as got:
            status, body, head = self.call("lookup", {"name": "甲"})
            self.assertEqual((503, False), (status, body["ok"]))
            self.assertIn("Retry-After", head)
        self.assertEqual([200] * Quick.at_once, got)
        self.assertEqual(200, self.call("get_state")[0])

    def test_stop_gets_through_a_crowd(self):
        self.channel.actions["stop"] = lambda: self.did.append("停")
        with self.busy():
            for name in ("stop", "停下", "Stop"):
                status, body, _ = self.call(name)
                self.assertEqual((200, True), (status, body["ok"]), name)
        self.assertEqual(["停"] * 3, self.did)

    def test_stop_gets_through_silent_strangers(self):
        """连上来不用令牌。有程序光连着不说话、把位子占满了，停下也要送得到。"""
        self.service.slow_s = 8.
        self.channel.actions["stop"] = lambda: self.did.append("停")
        lines = [socket.create_connection(("127.0.0.1", self.service.port), 5) for _ in range(Quick.connections * 2)]
        self.assertEqual(200, self.call("stop")[0])
        self.assertEqual(["停"], self.did)
        [line.close() for line in lines]

    def test_many_at_once_all_get_an_answer(self):
        got = []

        def work():
            for _ in range(5):
                got.append(self.call("get_state")[0])
        crowd = [threading.Thread(target=work) for _ in range(6)]
        [x.start() for x in crowd]
        [x.join(30) for x in crowd]
        self.assertEqual(30, len(got))
        self.assertLessEqual(set(got), {200, 503})
        self.assertGreater(got.count(200), 5)
        self.assertEqual(200, self.call("get_state")[0])

    def test_idle_connections_are_limited_and_let_go(self):
        self.service.slow_s = 1.5
        lines = [socket.create_connection(("127.0.0.1", self.service.port), 5) for _ in range(Quick.connections + 5)]

        def shut():
            return sum(map(self.hung_up, lines))
        start = time.monotonic()
        self.until(lambda: shut() == 5)                                  # 多出来的当场挂断
        self.assertLess(time.monotonic() - start, 1.5)
        self.until(lambda: shut() == len(lines))                         # 光占着不说话的，到点也放掉了
        self.assertEqual(200, self.call("get_state")[0])
        [line.close() for line in lines]

    @staticmethod
    def hung_up(line):
        line.setblocking(False)
        try:
            return line.recv(1) == b""
        except BlockingIOError:
            return False                                                 # 还连着，在等我们说话
        except ConnectionError:
            return True


class EventDoorTests(Served):
    def feed(self, text):
        with patch.object(self.live, "_finder") as finder:
            finder.feed.return_value = [Event("2026-12-22 10:00:00", "warning", text)]
            self.live.tick()

    def test_what_happened_since_last_time(self):
        self.assertEqual((200, {"ok": True, "events": [], "next": 0}), self.send("GET", "/events")[:2])
        self.feed("第一件")
        self.feed("第二件")
        body = self.send("GET", "/events")[1]
        self.assertEqual(["第一件", "第二件"], [e["text"] for e in body["events"]])
        self.assertEqual({"id", "at", "kind", "text"}, set(body["events"][0]))
        one, two = (e["id"] for e in body["events"])
        self.assertEqual(two, body["next"])
        self.assertEqual(["第二件"], [e["text"] for e in self.send("GET", f"/events?after={one}")[1]["events"]])
        self.assertEqual({"ok": True, "events": [], "next": two}, self.send("GET", f"/events?after={two}")[1])

    def test_waits_until_something_happens(self):
        got = []
        waiter = threading.Thread(target=lambda: got.append(self.send("GET", "/events?after=0&wait=8")[1]))
        start = time.monotonic()
        waiter.start()
        self.until(lambda: self.waiting() == 1)
        self.assertEqual([], got)
        self.feed("来了")
        waiter.join(5)
        self.assertLess(time.monotonic() - start, 6)
        self.assertEqual("来了", got[0]["events"][0]["text"])
        start = time.monotonic()
        self.assertEqual([], self.send("GET", f"/events?after={got[0]['next']}&wait=0.3")[1]["events"])
        self.assertLess(.25, time.monotonic() - start)

    def waiting(self):
        """现在有几个在等事件。"""
        free = 0
        while self.service.waiters.acquire(blocking=False):
            free += 1
        [self.service.waiters.release() for _ in range(free)]
        return Quick.waiting - free

    def test_waiting_does_not_block_calls_and_is_limited(self):
        waiters = [threading.Thread(target=self.send, args=("GET", "/events?wait=5")) for _ in range(Quick.waiting)]
        [x.start() for x in waiters]
        self.until(lambda: self.waiting() == Quick.waiting)
        self.assertEqual(503, self.send("GET", "/events?wait=5")[0])
        self.assertEqual(200, self.call("get_state")[0])
        self.feed("放行")
        [x.join(5) for x in waiters]

    def test_wait_has_a_ceiling_and_numbers_must_be_numbers(self):
        self.service.wait_most = .2
        start = time.monotonic()
        self.assertEqual(200, self.send("GET", "/events?wait=99999")[0])
        self.assertLess(time.monotonic() - start, 3)
        for query in ("after=x", "wait=x", "after=-1", "wait=-1", "wait=nan", "wait=inf", "after=1.5", "after=" + "9" * 5000):
            self.assertEqual(400, self.send("GET", f"/events?{query}")[0], query[:20])

    def test_closing_lets_waiters_go(self):
        got = []

        def wait():
            try:
                got.append(self.send("GET", "/events?wait=20")[0])
            except (OSError, http.client.HTTPException):
                got.append("断了")
        waiter = threading.Thread(target=wait)
        waiter.start()
        self.until(lambda: self.waiting() == 1)
        start = time.monotonic()
        self.service.close()
        waiter.join(5)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(1, len(got))

    def test_nobody_is_looking(self):
        """没在看游戏和没事发生是两回事：等着「发现特殊奇波」的脚本得知道自己在白等。"""
        for live in (None, t.Live(lambda: None)):
            service = self.start(t.Channel(t.Desk(live=live)))
            body = self.send("GET", "/events?after=7", service=service)[1]
            self.assertEqual((False, "no_live", [], 7), (body["ok"], body["status"], body["events"], body["next"]))
            self.assertEqual("no_live", self.send("GET", f"/state?detail={quote('完整')}", service=service)[1]["status"])

    def test_only_polls_that_brought_something_are_written_down(self):
        self.send("GET", "/events")
        self.feed("一件")
        self.send("GET", "/events")
        self.assertEqual(["recent_events"], [row["tool"] for row in self.book.rows(10)])


if __name__ == "__main__":
    unittest.main()
