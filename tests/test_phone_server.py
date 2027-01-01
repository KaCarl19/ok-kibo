"""手机网页的服务（phone/server）：真的开一个，只听 127.0.0.1，用请求脚本试。谁进得来、收哪几个命令、等新样子、删掉和关掉。"""
import http.client
import json
import logging
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import threading
import time
import unittest

from src.kibo.phone import net
from src.kibo.phone import server as s
from src.kibo.phone.book import Book, Pairing

FILES = {"/": (b"<!doctype html>", "text/html; charset=utf-8"), "/app.js": (b"1", "text/javascript; charset=utf-8")}


class Quick(s.Service):
    slow_s, wait_most, at_once, waiting, connections = .5, .6, 2, 4, 12


class Served(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.book = Book(Path(folder.name) / "phones.json")
        self.pairing, self.board = Pairing(self.book.add), s.Board()
        self.key = self.book.add("iPhone")
        self.did, self.poked, self.says = [], [], (True, "")
        self.service = self.start()

    def start(self, kind=Quick, port=0):
        service = kind("127.0.0.1", port, book=self.book, pairing=self.pairing, board=self.board, files=FILES, regions=("xysg", "fls"), act=self.act,
                       picture=lambda region: b"\xff\xd8jpeg" if region == "xysg" else None, poke=lambda: self.poked.append(1))
        self.addCleanup(service.close)
        return service

    def act(self, order):
        self.did.append(order)
        return self.says

    def send(self, method, path, body=None, key=None, headers=None, origin=True, raw=False):
        """→ (状态码, 正文, 响应头)。headers 里写 None 的那一样不带。"""
        head = {"Host": self.service.host, "User-Agent": "Mozilla/5.0 (iPhone; x)"}
        if method == "POST" and origin:
            head["Origin"] = f"http://{self.service.host}"
        if key:
            head["Authorization"] = f"Bearer {key}"
        head |= headers or {}
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        line = http.client.HTTPConnection("127.0.0.1", self.service.port, timeout=10)
        try:
            line.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in head.items():
                if value is not None:
                    line.putheader(name, value)
            if body is not None and "Content-Length" not in head:
                line.putheader("Content-Length", str(len(body)))
            line.endheaders(body)
            got = line.getresponse()
            data = got.read()
            return got.status, data if raw else json.loads(data.decode("utf-8")), dict(got.getheaders())
        finally:
            line.close()

    def talk(self, text):
        """一个字一个字照写的请求。"""
        with socket.create_connection(("127.0.0.1", self.service.port), timeout=5) as line:
            line.sendall(text)
            data = b""
            while piece := line.recv(65536):
                data += piece
        return data


class Doors(Served):
    def test_page_needs_no_key(self):
        code, data, head = self.send("GET", "/", raw=True)
        self.assertEqual((200, b"<!doctype html>"), (code, data))
        self.assertIn("default-src 'none'", head["Content-Security-Policy"])
        self.assertNotIn("unsafe", head["Content-Security-Policy"])
        self.assertEqual(("no-store", "DENY", "nosniff", "no-referrer"), tuple(head[name] for name in ("Cache-Control", "X-Frame-Options", "X-Content-Type-Options", "Referrer-Policy")))

    def test_no_answer_ever_lets_other_sites_in(self):
        for method, path in (("GET", "/"), ("GET", "/api/now"), ("OPTIONS", "/api/do"), ("GET", "/none"), ("POST", "/api/do")):
            _code, _body, head = self.send(method, path, raw=True)
            self.assertFalse([name for name in head if name.lower().startswith("access-control")], path)
        self.assertEqual(501, self.send("OPTIONS", "/api/do")[0])

    def test_without_a_key_nothing_is_told(self):
        self.board.put({"say": "正在跑"})
        for method, path, body in (("GET", "/api/now", None), ("POST", "/api/do", {"do": "stop"}), ("GET", "/api/map/xysg", None)):
            for key in (None, "x" * 43, self.key[:-1], self.book.phones[0].hash):
                with self.subTest(path=path, key=key and key[:4]):
                    code, got, _head = self.send(method, path, body, key)
                    self.assertEqual((401, "unpaired"), (code, got["why"]))
        self.assertEqual([], self.did)

    def test_key_in_the_address_does_not_count(self):
        for path in (f"/api/now?key={self.key}", f"/api/now?k={self.key}&after=1"):
            self.assertEqual(401, self.send("GET", path)[0])

    def test_host_must_be_ours(self):
        """别人把自己的域名改绑到这个地址：网页是他的，请求却到了我们这里。"""
        for host in ("evil.example", f"evil.example:{self.service.port}", "127.0.0.1", f"localhost:{self.service.port}", f"127.0.0.1:{self.service.port + 1}", "", None):
            with self.subTest(host=host):
                for path in ("/", "/api/now"):
                    self.assertEqual(403, self.send("GET", path, key=self.key, headers={"Host": host}, raw=True)[0])
        twice = self.talk(f"GET /api/now HTTP/1.0\r\nHost: {self.service.host}\r\nHost: evil\r\nAuthorization: Bearer {self.key}\r\n\r\n".encode())
        self.assertIn(b" 403 ", twice.split(b"\r\n")[0])

    def test_other_pages_cannot_use_the_phone(self):
        for origin in ("http://evil.example", "null", f"https://{self.service.host}", f"http://{self.service.host}/", ""):
            with self.subTest(origin=origin):
                self.assertEqual(403, self.send("POST", "/api/do", {"do": "stop"}, self.key, {"Origin": origin})[0])
                self.assertEqual(403, self.send("GET", "/api/now", None, self.key, {"Origin": origin})[0])
        self.assertEqual(403, self.send("POST", "/api/do", {"do": "stop"}, self.key, origin=False)[0], "浏览器发命令一定带着，不带的不收")
        self.assertEqual(403, self.send("POST", "/api/pair", {"hello": 1}, origin=False)[0])
        self.assertEqual(403, self.send("POST", "/api/do", {"do": "stop"}, self.key, {"Sec-Fetch-Site": "cross-site"})[0])
        self.assertEqual([], self.did)

    def test_only_home_addresses(self):
        """听在家里地址上的时候，来的不是家里的一律不收。"""
        for home, ip, ok in (("192.168.1.5", "192.168.1.9", True), ("192.168.1.5", "10.1.1.1", True), ("192.168.1.5", "8.8.8.8", False), ("192.168.1.5", "127.0.0.1", False),
                             ("192.168.1.5", "100.64.1.1", False), ("127.0.0.1", "127.0.0.1", True), ("127.0.0.1", "192.168.1.9", False)):
            self.service.address = home
            self.assertIs(ok, self.service.friend(ip), (home, ip))
        self.service.address = "192.168.1.5"
        code, got, _head = self.send("GET", "/")
        self.assertEqual((403, "far"), (code, got["why"]))

    def test_unknown_places(self):
        for path in ("/config.json", "/api/", "/api/keys", "/..%2f..%2fconfigs", "/../src/config.py", "/app.js/", "/index.html"):
            with self.subTest(path=path):
                self.assertIn(self.send("GET", path, key=self.key)[0], (400, 404))
        self.assertEqual(404, self.send("GET", "/api/map/..%2f..%2fx", key=self.key)[0])
        self.assertEqual(405, self.send("GET", "/api/do", key=self.key)[0])
        self.assertEqual(405, self.send("POST", "/api/now", {}, self.key)[0])
        self.assertIn(self.send("GET", f"http://{self.service.host}/api/now", key=self.key)[0], (400,))

    def test_the_key_is_never_logged(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("占位").debug("一定要有一条")
            self.send("POST", "/api/do", {"do": "stop"}, self.key)
            self.send("GET", f"/api/now?k={self.key}", None, self.key + "x")
        self.assertNotIn(self.key, "".join(logs.output))
        self.assertTrue(any("stop" in one for one in logs.output))


class Commands(Served):
    def test_five_and_nothing_else(self):
        for body in ({"do": "start", "mark": "a1"}, {"do": "pause", "mark": "a1"}, {"do": "resume", "mark": "a1"}, {"do": "stop"}, {"do": "stop", "mark": "now"}, {"do": "answer", "mark": "a1", "pick": 2}):
            with self.subTest(body=body):
                self.did.clear()
                self.assertEqual((200, {"ok": True, "text": ""}), self.send("POST", "/api/do", body, self.key)[:2])
                self.assertEqual([s.Order(body["do"], body.get("mark", ""), body.get("pick"))], self.did)
                self.assertEqual(self.service.book.phones[0].id, self.did[0].who, "服务自己写上是哪一台点的")

    def test_everything_else_is_refused(self):
        bad = ({"do": "key", "mark": ""}, {"do": "start", "key": "w"}, {"do": "start", "path": "C:/x"}, {"do": "start", "x": 1, "y": 2}, {"do": ["stop"]}, {"do": None}, {}, [], "stop", 5, None,
               {"do": "start", "mark": "A" * 5}, {"do": "start", "mark": "a" * 17}, {"do": "start", "mark": 5}, {"do": "start", "mark": "a1", "pick": 1}, {"do": "answer", "mark": "a1"},
               {"do": "answer", "mark": "a1", "pick": -1}, {"do": "answer", "mark": "a1", "pick": 10}, {"do": "answer", "mark": "a1", "pick": True}, {"do": "answer", "mark": "a1", "pick": 1.0},
               {"do": "answer", "mark": "a1", "pick": "1"}, {"do": "stop_all"}, {"do": "STOP"})
        for body in bad:
            with self.subTest(body=body):
                code, got, _head = self.send("POST", "/api/do", json.dumps(body).encode(), self.key)
                self.assertEqual((400, "bad"), (code, got["why"]))
        for raw in (b"", b"{", b"\xff\xfe", b"[" * 3000):
            self.assertEqual(400, self.send("POST", "/api/do", raw, self.key)[0], raw[:5])
        self.assertEqual(413, self.send("POST", "/api/do", b" " * 5000, self.key)[0])
        self.assertEqual([], self.did)

    def test_says_why_it_did_not(self):
        self.says = False, "到电脑上点：风险那个勾还没打"
        self.assertEqual((200, {"ok": False, "text": self.says[1]}), self.send("POST", "/api/do", {"do": "start", "mark": "a1"}, self.key)[:2])

    def test_stop_never_queues(self):
        """别的几样都卡在界面那头，停止照样过得去。"""
        go, begun = threading.Event(), threading.Semaphore(0)

        def act(order):
            if order.do != "stop":
                begun.release()
                go.wait(5)
            return True, order.do
        self.service.act = act
        busy = [threading.Thread(target=self.send, args=("POST", "/api/do", {"do": "pause", "mark": "a"}, self.key)) for _ in range(2)]
        for one in busy:
            one.start()
        try:
            for _ in busy:
                self.assertTrue(begun.acquire(timeout=3))
            self.assertEqual((503, "bad"), (lambda got: (got[0], got[1]["why"]))(self.send("POST", "/api/do", {"do": "start", "mark": "a"}, self.key)))
            self.assertEqual({"ok": True, "text": "stop"}, self.send("POST", "/api/do", {"do": "stop"}, self.key)[1])
        finally:
            go.set()
            for one in busy:
                one.join(5)

    def test_broken_inside_says_nothing_private(self):
        def act(order):
            raise RuntimeError("C:\\Users\\someone\\secret")
        self.service.act = act
        with self.assertLogs("src.kibo.phone.server", logging.ERROR):
            code, got, _head = self.send("POST", "/api/do", {"do": "stop"}, self.key)
        self.assertEqual(500, code)
        self.assertNotIn("someone", json.dumps(got, ensure_ascii=False))


class Watching(Served):
    def now(self, after=-1, key=None):
        return self.send("GET", f"/api/now?after={after}", key=key or self.key)

    def test_first_look_is_at_once(self):
        self.board.put({"say": "正在跑"})
        code, got, _head = self.now()
        self.assertEqual((200, {"say": "正在跑"}), (code, got["state"]))
        self.assertTrue(self.book.watching(self.book.phones[0].id))

    def test_waits_for_something_new(self):
        self.board.put({"say": "一"})
        number = self.now()[1]["n"]
        threading.Timer(.2, lambda: self.board.put({"say": "二"})).start()
        begun = time.monotonic()
        got = self.now(number)[1]
        self.assertEqual({"say": "二"}, got["state"])
        self.assertLess(time.monotonic() - begun, .55)
        self.assertNotEqual(number, got["n"])

    def test_nothing_new(self):
        self.board.put({"say": "一"})
        number = self.now()[1]["n"]
        self.board.put({"say": "一"})
        got = self.now(number)[1]
        self.assertEqual((number, False), (got["n"], "state" in got))

    def test_an_old_number_after_a_restart(self):
        self.board.put({"say": "一"})
        self.assertIn("state", self.now(5)[1])
        self.assertNotEqual(s.Board().number, s.Board().number)

    def test_says_how_long_the_window_has_been_still(self):
        clock = [100.]
        self.service.board = board = s.Board(lambda: clock[0])
        board.put({"say": "一"})
        clock[0] += 42
        self.assertEqual(42, self.now()[1]["age"])

    def test_bad_numbers(self):
        self.board.put({"say": "一"})
        for query in ("after=x", "after=1&a=1&b=2&c=3", "after=1e5"):
            self.assertEqual(400, self.send("GET", f"/api/now?{query}", key=self.key)[0], query)
        self.assertEqual(200, self.send("GET", "/api/now?after=" + "9" * 500, key=self.key)[0])

    def test_dropped_while_watching(self):
        self.board.put({"say": "一"})
        number = self.now()[1]["n"]

        def drop():
            self.book.drop(self.book.phones[0].id)
            self.board.wake()
        threading.Timer(.15, drop).start()
        begun = time.monotonic()
        self.assertEqual(401, self.now(number)[0])
        self.assertLess(time.monotonic() - begun, .55)
        self.assertEqual(401, self.now()[0])

    def test_turned_off_while_watching(self):
        self.board.put({"say": "一"})
        number, got = self.now()[1]["n"], []
        waits = threading.Thread(target=lambda: got.append(self.now(number)))
        waits.start()
        time.sleep(.15)
        begun = time.monotonic()
        self.service.close()
        self.assertLess(time.monotonic() - begun, 1.)
        waits.join(3)
        self.assertEqual((503, "off"), (got[0][0], got[0][1]["why"]))
        with self.assertRaises(OSError):
            self.now()

    def test_same_port_right_after_closing(self):
        """端口变了，手机存着的钥匙就对不上了。关掉马上再开，要能回到原来的端口。"""
        for _ in range(3):
            port = self.service.port
            self.now()
            self.service.close()
            for _ in range(20):
                try:
                    self.service = self.start(port=port)
                    break
                except OSError:
                    time.sleep(.25)
            self.assertEqual(port, self.service.port)

    def test_nobody_else_can_take_the_port(self):
        with self.assertRaises(OSError):
            self.start(port=self.service.port)

    def test_maps(self):
        code, data, head = self.send("GET", "/api/map/xysg", key=self.key, raw=True)
        self.assertEqual((200, b"\xff\xd8jpeg", "image/jpeg"), (code, data, head["Content-Type"]))
        self.assertEqual(404, self.send("GET", "/api/map/fls", key=self.key)[0], "还没读好")
        self.assertEqual(404, self.send("GET", "/api/map/xll", key=self.key)[0])

    def test_slow_ones_are_cut(self):
        with socket.create_connection(("127.0.0.1", self.service.port), timeout=5) as line:
            line.sendall(b"GET /api/now HTTP/1.0\r\nHost:")
            begun = time.monotonic()
            try:
                self.assertEqual(b"", line.recv(100))
            except OSError:
                pass
            self.assertLess(time.monotonic() - begun, 3)


class Joining(Served):
    def test_whole_way(self):
        code, got, _head = self.send("POST", "/api/pair", {"hello": 1})
        self.assertEqual((200, 60), (code, got["left"]))
        self.assertRegex(got["code"], r"^\d{6}$")
        self.assertEqual([1], self.poked, "电脑上马上写出来")
        self.assertEqual({"ok": True, "state": "wait"}, self.send("POST", "/api/pair/wait", {"ticket": got["ticket"]})[1])
        row, = self.pairing.waiting()
        self.assertEqual((got["code"], "iPhone"), (row.code, row.name))
        self.pairing.approve(row.id)
        with self.assertLogs(level=logging.DEBUG) as logs:
            key = self.send("POST", "/api/pair/wait", {"ticket": got["ticket"]})[1]["key"]
        self.assertNotIn(key, "".join(logs.output))
        self.board.put({"say": "正在跑"})
        self.assertEqual(200, self.send("GET", "/api/now", key=key)[0])
        self.assertEqual("old", self.send("POST", "/api/pair/wait", {"ticket": got["ticket"]})[1]["state"])
        self.assertEqual(["iPhone", "iPhone 2"], [one.name for one in self.book.phones])

    def test_the_number_alone_is_worth_nothing(self):
        got = self.send("POST", "/api/pair", {"hello": 1})[1]
        self.pairing.approve(self.pairing.waiting()[0].id)
        for guess in (got["code"], "", "x", None, 5):
            self.assertEqual("old", self.send("POST", "/api/pair/wait", {"ticket": guess})[1]["state"])
        self.assertEqual(1, len(self.book.phones))

    def test_rest_after_five(self):
        for _ in range(5):
            self.send("POST", "/api/pair", {"hello": 1})
            self.pairing.refuse(self.pairing.waiting()[0].id)
        code, got, _head = self.send("POST", "/api/pair", {"hello": 1})
        self.assertEqual((429, "rest"), (code, got["why"]))
        self.assertTrue(0 < got["left"] <= 300)
        self.board.put({"say": "一"})
        self.assertEqual(200, self.send("GET", "/api/now", key=self.key)[0], "配过的照常用")

    def test_odd_bodies(self):
        for path, body in (("/api/pair", {}), ("/api/pair", {"hello": 1, "name": "x"}), ("/api/pair/wait", {}), ("/api/pair/wait", {"ticket": "a", "code": "1"})):
            self.assertEqual(400, self.send("POST", path, body)[0], (path, body))


class Listens(unittest.TestCase):
    def test_never_everywhere(self):
        """源码里不许出现听所有网卡的写法。"""
        for name in ("net", "book", "server"):
            text = (Path(s.__file__).with_name(f"{name}.py")).read_text("utf-8")
            self.assertNotIn('"0.0.0.0"', text)
        self.assertFalse(net.is_home("0.0.0.0"))


if __name__ == "__main__":
    unittest.main()
