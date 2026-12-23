"""有哪几家 AI、怎么连：网址认不认、口令漏不漏、各种出错说成哪一句、卡住和断开能不能按时收场。

全部对着自己开在 127.0.0.1 上的假服务，不联网。口令是一串好认的假话，跑完到处搜一遍。
"""
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import logging
import os
from pathlib import Path
import socket
import ssl
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from src.kibo.ai import providers as p
from src.kibo.ai.ledger import Price

KEY = "sk-FAKEKEY-do-not-leak-0123456789abcdef"


def say(text=None, calls=(), finish=None, use=(100, 20), **more):
    """对方回的一句。calls 是 [(工具名, 参数)]，参数写成文字就原样放进去。"""
    message = {"role": "assistant", "content": text, **more}
    if calls:
        message["tool_calls"] = [{"id": f"c{n}", "type": "function", "function": {
            "name": name, "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)}} for n, (name, args) in enumerate(calls)]
    got = {"id": "x", "object": "chat.completion", "choices": [{"index": 0, "finish_reason": finish or ("tool_calls" if calls else "stop"), "message": message}]}
    return got | ({"usage": {"prompt_tokens": use[0], "completion_tokens": use[1], "total_tokens": sum(use)}} if use else {})


def fail(code, message, **more):
    return code, {"error": {"message": message, **more}}


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(size)
        self.server.seen.append(NS(method=self.command, path=self.path, headers=dict(self.headers), raw=raw, body=json.loads(raw) if raw else None))
        step = self.server.script.pop(0) if self.server.script else fail(500, "剧本用完了")
        if callable(step):
            step(self)
            return
        code, body = step if isinstance(step, tuple) else (200, step)
        self.send(code, body if isinstance(body, str) else json.dumps(body, ensure_ascii=False))

    do_GET = do_POST

    def send(self, code, text, size=None, kind="application/json"):
        data = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(size or len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


class FakeAI(ThreadingHTTPServer):
    """假的 AI 服务：照剧本一句一句回，记下收到了什么。剧本里的一句可以是字典、(状态码, 正文)，或者一个自己动手的函数。"""
    daemon_threads, block_on_close, closed = True, False, False

    def __init__(self, *script, tls=None):
        self.script, self.seen = list(script), []
        super().__init__(("127.0.0.1", 0), _Handler)
        if tls:
            self.socket = tls.wrap_socket(self.socket, server_side=True)
        self.url = f"{'https' if tls else 'http'}://127.0.0.1:{self.server_address[1]}"
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()

    def handle_error(self, request, client_address):
        pass

    def close(self):
        if not self.closed:
            self.closed = True
            self.shutdown()
            self.server_close()


def hang(seconds=30):
    """收下请求，不说话。"""
    return lambda handler: handler.server.over.wait(seconds) if hasattr(handler.server, "over") else time.sleep(seconds)


def half(handler):
    """说到一半断开。"""
    handler.send(200, json.dumps(say("说到一半"))[:40], size=5000)


def chunks(*pieces, whole=True):
    """一截一截地回（HTTP/1.1 的 chunked），说完也不挂断。真的服务大多这样回。"""
    def reply(handler):
        handler.protocol_version = "HTTP/1.1"
        handler.send_response(200)
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        for piece in pieces:
            data = piece.encode("utf-8")
            handler.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
        if whole:
            handler.wfile.write(b"0\r\n\r\n")
            handler.wfile.flush()
            handler.server.over.wait(5)
    return reply


def drip(handler):
    """一个字节一个字节地拖。"""
    handler.send_response(200)
    handler.send_header("Content-Length", "100000")
    handler.end_headers()
    try:
        while not handler.server.over.wait(.02):
            handler.wfile.write(b" ")
            handler.wfile.flush()
    except OSError:
        pass


class Case(unittest.TestCase):
    """开着假服务的测试。每一条完了都看看有没有留下线程、口令有没有漏进日志。"""

    def setUp(self):
        super().setUp()
        self.before = set(threading.enumerate())
        self.logs = self.enterContext(self.assertLogs(level=logging.DEBUG))
        logging.getLogger("占位").debug("至少有一行")
        self.addCleanup(self.look_for_the_key)
        self.agreed = True

    def look_for_the_key(self):
        self.assertNotIn(KEY, "\n".join(self.logs.output), "口令进了日志")
        self.assertNotIn(KEY, "".join(str(vars(r)) for r in self.logs.records))

    def serve(self, *script, **more):
        ai = FakeAI(*script, **more)
        ai.over = threading.Event()
        self.addCleanup(ai.close)
        self.addCleanup(ai.over.set)
        return ai

    def own(self, ai, **more):
        return p.pick({"who": "own", "url": ai.url, "model": "假型号", **more})

    def fetch(self, who, body="{}", key="", stop=None, seconds=5., path="/chat/completions", **more):
        return p.fetch(who, path, body, key, agreed=lambda: self.agreed, stop=p.Stop() if stop is None else stop, seconds=seconds, **more)

    def trouble(self, kind, call, *args, **more):
        with self.assertRaises(p.Trouble) as caught:
            call(*args, **more)
        self.assertEqual(kind, caught.exception.kind, str(caught.exception))
        self.assertNotIn(KEY, repr(caught.exception) + str(caught.exception.args))
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__ or caught.exception.__context__ is None, "连带的那个错也可能写着口令")
        return caught.exception

    def no_threads_left(self):
        left = [t for t in set(threading.enumerate()) - self.before if "process_request" not in t.name and "serve_forever" not in t.name]
        self.assertEqual([], left)


class PickTests(unittest.TestCase):
    def test_deepseek_is_not_checked_yet_and_says_so(self):
        """没对着官网核过的单价不许有，核过的日子空着。"""
        who = p.pick({"who": "deepseek"})
        self.assertEqual(("deepseek", "DeepSeek", False, False), (who.id, who.name, who.local, who.free))
        self.assertTrue(who.url.startswith("https://") and who.site.startswith("https://") and who.model)
        self.assertEqual("", who.checked)
        self.assertFalse(who.price)
        self.assertEqual("ai/deepseek", p.secret_name(who))

    def test_user_can_change_model_and_price_but_not_the_address(self):
        """网址是别家的，口令就会发给别家。"""
        who = p.pick({"who": "deepseek", "model": " 新型号 ", "url": "https://evil.example/v1", "price": {"sent": 1, "got": 2, "day": "2026-12-22"},
                      "tested": {"kind": ""}, "allow": "只给建议"})
        self.assertEqual("新型号", who.model)
        self.assertNotIn("evil", who.url)
        self.assertEqual(Price(1, 2, "2026-12-22"), who.price)

    def test_local_one_costs_nothing_and_needs_no_key(self):
        who = p.pick({"who": "local"})
        self.assertTrue(who.local and who.free)
        self.assertEqual("http://127.0.0.1:8000/v1", p.pick({"who": "local", "url": "127.0.0.1:8000"}).url)
        with self.assertRaises(ValueError):                     # 写着「这台电脑」，发到别处去就是骗人
            p.pick({"who": "local", "url": "https://api.example.com/v1"})
        with self.assertRaises(ValueError):
            p.pick({"who": "local", "url": "http://192.168.1.5:8000"})

    def test_own_address_is_tidied(self):
        for text, want in (("https://api.example.com/v1", "https://api.example.com/v1"), ("api.example.com", "https://api.example.com/v1"),
                           (" https://api.example.com/ ", "https://api.example.com/v1"), ("https://API.Example.com:8443/v1/", "https://api.example.com:8443/v1"),
                           ("https://api.example.com/v1/chat/completions", "https://api.example.com/v1"), ("https://api.example.com/chat/completions", "https://api.example.com"),
                           ("https://a.example/api/paas/v4", "https://a.example/api/paas/v4"),
                           ("localhost:11434", "http://localhost:11434/v1"), ("http://192.168.1.5:1234/v1", "http://192.168.1.5:1234/v1"), ("http://[::1]:9/v1", "http://[::1]:9/v1")):
            with self.subTest(text):
                self.assertEqual(want, p.pick({"who": "own", "url": text, "model": "甲"}).url)

    def test_addresses_that_would_leak_or_cannot_work(self):
        for text in ("", "http://api.example.com/v1", "ftp://api.example.com", "https://me:secret@api.example.com/v1", "https://api.example.com/v1?key=abc",
                     "https://api.example.com/v1#x", "https://", "https://api.example.com:99999/v1", "https://api.exa mple.com", "https://api.example.com/v1\nHost: x",
                     "https://例子.example/v1", "https://[::1", "http://0.0.0.0:80/v1", "http://8.8.8.8/v1", "file:///c:/x",
                     "https://api..example.com", "https://.example.com", f"https://{'a' * 64}.example", "https://deepseek"):
            with self.subTest(text), self.assertRaises(ValueError) as caught:
                p.pick({"who": "own", "url": text, "model": "甲"})
            self.assertNotIn("secret", str(caught.exception))

    def test_own_needs_a_model_name(self):
        with self.assertRaises(ValueError):
            p.pick({"who": "own", "url": "https://api.example.com"})

    def test_another_address_is_another_one(self):
        """换了网址就是换了一家：口令和同意都要重新来，不能把这家的口令发给那家。"""
        a, b = (p.pick({"who": "own", "url": f"https://{host}/v1", "model": "甲"}) for host in ("a.example", "b.example:8443"))
        self.assertEqual(("ai/a.example", "ai/b.example:8443"), (p.secret_name(a), p.secret_name(b)))
        self.assertNotEqual(a.name, b.name)
        safe, plain = (p.pick({"who": "own", "url": f"{how}://192.168.1.5", "model": "甲"}) for how in ("https", "http"))
        self.assertNotEqual((safe.id, safe.name), (plain.id, plain.name), "一个加密一个不加密，口令不能共用")

    def test_home_addresses_need_no_key_but_may_cost_money(self):
        """家里的中转站背后可能是收费的。用户填了单价，就得算钱、管上限。"""
        settings = {"who": "own", "url": "http://192.168.1.10:3000", "model": "甲"}
        self.assertTrue(p.pick(settings).free)
        self.assertFalse(p.pick(settings | {"price": {"sent": 18, "got": 72, "day": "2026-12-22"}}).free)

    def test_a_price_that_is_not_one(self):
        """写坏的单价不能悄悄当成不知道：用户会以为上限在管着。"""
        for price in ({"sent": "2", "got": "8", "day": "2026-12-22"}, {"sent": -1, "got": 8, "day": "2026-12-22"}, {"sent": 2, "got": 8}, {"sent": 2}, {"每次": 1}, {"sent": float("nan"), "got": 1, "day": "x"}, [1, 2]):
            with self.subTest(price), self.assertRaises(ValueError) as caught:
                p.pick({"who": "deepseek", "price": price})
            self.assertIn("单价", str(caught.exception))

    def test_a_cloud_model_is_not_on_this_computer(self):
        """Ollama 也列出在网上跑的型号。写着「这台电脑」，资料就不能出这台电脑。"""
        for model in ("gpt-oss:120b-cloud", "kimi-k2:cloud"):
            with self.assertRaises(ValueError):
                p.pick({"who": "local", "model": model})
        self.assertEqual("cloudy:7b", p.pick({"who": "local", "model": "cloudy:7b"}).model)

    def test_unknown_one(self):
        for settings in ({}, {"who": "别家"}, {"who": None}):
            with self.assertRaises(ValueError):
                p.pick(settings)

    def test_every_trouble_has_plain_words(self):
        for kind in (p.KEY, p.MONEY, p.OFFLINE, p.MODEL, p.BUSY, p.FORMAT, p.SLOW, p.LOCAL, p.REFUSED):
            self.assertRegex(p.SAYS[kind], r"。$")
            self.assertNotRegex(p.SAYS[kind], r"[A-Za-z]|\d{3}")
        self.assertEqual("对方说口令不对。多半是少复制了几个字，前后别带空格。", str(p.Trouble(p.KEY)))


class FetchTests(Case):
    def test_sends_and_reads_back(self):
        ai = self.serve(say("好"))
        who = self.own(ai)
        self.assertEqual((200, say("好")), (lambda got: (got[0], json.loads(got[1])))(self.fetch(who, '{"问": "好吗"}', KEY)))
        seen, = ai.seen
        self.assertEqual(("POST", "/v1/chat/completions", {"问": "好吗"}, f"Bearer {KEY}"), (seen.method, seen.path, seen.body, seen.headers["Authorization"]))
        self.no_threads_left()

    def test_no_key_no_header(self):
        ai = self.serve(say("好"))
        self.fetch(self.own(ai))
        self.assertNotIn("Authorization", ai.seen[0].headers)

    def test_not_agreed_means_not_one_byte(self):
        ai = self.serve(say("好"))
        who = self.own(ai)
        for answer in (False, None, "yes", 1):
            self.agreed = answer
            with patch.object(p.socket, "getaddrinfo", side_effect=AssertionError("不该去查地址")), patch.object(p, "_Line", side_effect=AssertionError("不该连")):
                self.trouble(p.AGREE, self.fetch, who)
        self.assertEqual([], ai.seen)

    def test_taken_back_while_still_connecting(self):
        """连上要好几秒。这几秒里收回了同意，就不能再发。"""
        ai, real = self.serve(say("好")), p._Line.connect

        def slow(line):
            real(line)
            self.agreed = False
        with patch.object(p._Line, "connect", slow):
            self.assertFalse(self.trouble(p.AGREE, self.fetch, self.own(ai), key=KEY).sent)
        self.assertEqual([], ai.seen)
        self.no_threads_left()

    def test_told_right_before_it_goes_out(self):
        """真要发了才叫 ready：没连上的不叫；它说记不下来，就一个字都不发。"""
        class Full(Exception):
            pass
        ai, told = self.serve(say("好"), say("好")), []
        self.fetch(self.own(ai), ready=lambda: told.append(len(ai.seen)))
        self.assertEqual([0], told)

        def full():
            raise Full
        with self.assertRaises(Full):
            self.fetch(self.own(ai), ready=full)
        self.assertEqual(1, len(ai.seen))
        ai.close()
        self.trouble(p.OFFLINE, self.fetch, self.own(ai), ready=lambda: self.fail("没连上，不该叫"))
        self.no_threads_left()

    def test_home_needs_no_key_even_with_a_price(self):
        ai = self.serve(say("好"))
        self.assertEqual(200, self.fetch(p.replace(self.own(ai), free=False))[0])

    def test_bad_key_never_reaches_a_header(self):
        """标准库遇到带换行的请求头，会把整个口令写进报错里。"""
        ai = self.serve()
        for bad in (KEY + "\r\nX: 1", KEY + "　全角", KEY + " 中间有空格"):
            self.trouble(p.KEY, self.fetch, self.own(ai), key=bad)
        self.assertEqual([], ai.seen)

    def test_the_paid_ones_need_a_key(self):
        with patch.object(p, "_Line", side_effect=AssertionError("不该连")):
            self.trouble(p.KEY, self.fetch, p.pick({"who": "deepseek"}))

    def test_never_plain_http_to_the_outside(self):
        """设置绕过了检查也不行。"""
        who = p.replace(p.pick({"who": "deepseek"}), url="http://api.example.com/v1")
        with patch.object(p, "_Line", side_effect=AssertionError("不该连")):
            self.trouble(p.OFFLINE, self.fetch, who, key=KEY)

    def test_redirects_are_not_followed(self):
        """跟着走，口令就发到别处去了。"""
        other = self.serve(say("不该来"))

        def away(handler):
            handler.send_response(307)
            handler.send_header("Location", other.url + "/v1/chat/completions")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
        self.assertEqual(307, self.fetch(self.own(self.serve(away)), key=KEY)[0])
        self.assertEqual([], other.seen)

    def test_nobody_listens(self):
        with socket.create_server(("127.0.0.1", 0)) as taken:
            port = taken.getsockname()[1]
        for settings, kind in (({"who": "own", "url": f"http://127.0.0.1:{port}", "model": "甲"}, p.OFFLINE), ({"who": "local", "url": f"http://127.0.0.1:{port}"}, p.LOCAL)):
            self.assertFalse(self.trouble(kind, self.fetch, p.pick(settings)).sent)
        self.no_threads_left()

    def test_an_address_the_library_chokes_on(self):
        """绕过了检查的怪网址，配上系统代理，标准库会抛出别的错。也得是一句话，不能让后台线程死掉。"""
        who = p.replace(p.pick({"who": "deepseek"}), url="https://api..example.com/v1")
        for proxy in (("127.0.0.1", 9), None):
            with patch.object(p, "_proxy", return_value=proxy):
                self.assertFalse(self.trouble(p.OFFLINE, self.fetch, who, key=KEY).sent)
        self.no_threads_left()

    def test_no_network_at_all(self):
        with patch.object(p.socket, "getaddrinfo", side_effect=socket.gaierror(11001, "getaddrinfo failed")), patch.object(p, "_proxy", return_value=None):
            error = self.trouble(p.OFFLINE, self.fetch, p.pick({"who": "deepseek"}), key=KEY)
        self.assertFalse(error.sent, "一个字都没发出去")

    def stuck(self, script, kind=p.SLOW, seconds=.4, stop=None, **more):
        start = time.monotonic()
        error = self.trouble(kind, self.fetch, self.own(self.serve(script, **more)), seconds=seconds, stop=stop)
        self.assertLess(time.monotonic() - start, seconds + 4, "到点就要从外面掐断，不能等到套接字自己的兜底（再过 5 秒）")
        self.no_threads_left()
        return error

    def test_silent_dripping_and_half(self):
        self.assertTrue(self.stuck(hang()).sent)
        self.stuck(drip)
        self.stuck(half, p.OFFLINE, 5.)
        self.stuck(chunks('{"choices": [', whole=False), p.OFFLINE, 5.)

    def test_the_local_one_dies_halfway(self):
        """自己电脑上的模型说到一半崩了：该去看模型，不是去看网线。"""
        self.assertTrue(self.trouble(p.LOCAL, self.fetch, p.replace(self.own(self.serve(half)), local=True)).sent)

    def test_replies_in_chunks_and_never_hanging_up(self):
        text = json.dumps(say("石一，中文也要对"), ensure_ascii=False)
        start = time.monotonic()
        self.assertEqual((200, text), self.fetch(self.own(self.serve(chunks(text[:20], text[20:41], text[41:])))))
        self.assertLess(time.monotonic() - start, 4.5, "说完了就该走，不等对方挂断（5 秒）")
        self.no_threads_left()

    def test_too_long(self):
        self.stuck((200, "长" * (p.MOST // 3 + 10)), p.OFFLINE, 5.)

    def test_never_finishes_the_handshake(self):
        """连上了，可是对方不肯把加密谈完：闹钟一响就要掐断，不能等到套接字自己的兜底（再过 5 秒）。
        电脑忙的时候，载入系统证书、建连接都可能比闹钟还慢：闹钟等到真谈起来了再掐，时间从掐的那一刻量起。"""
        rung, begun, cut, handshake = [], threading.Event(), p._Line.cut, ssl.SSLSocket.do_handshake

        def talk(wire):
            begun.set()
            handshake(wire)

        def ring(line):
            begun.wait(20)
            rung.append(time.monotonic())
            cut(line)
        with socket.create_server(("127.0.0.1", 0)) as quiet, patch.object(p._Line, "cut", ring), patch.object(ssl.SSLSocket, "do_handshake", talk):
            who = p.pick({"who": "own", "url": f"https://127.0.0.1:{quiet.getsockname()[1]}", "model": "甲"})
            self.assertFalse(self.trouble(p.OFFLINE, self.fetch, who, key=KEY, seconds=.4).sent, "还没轮到模型说话，不能怪它慢")
            self.assertLess(time.monotonic() - rung[0], 4)
        self.assertTrue(begun.is_set(), "还没谈起来就停了，什么都没测到")
        self.no_threads_left()

    def test_stopped_from_outside(self):
        for script in (hang(), drip):
            stop = p.Stop()
            bell = threading.Timer(.3, stop.cancel)
            bell.start()
            start = time.monotonic()
            self.trouble(p.STOPPED, self.fetch, self.own(self.serve(script)), seconds=30., stop=stop)
            self.assertLess(time.monotonic() - start, 15)
            bell.join()
        self.no_threads_left()

    def test_quitting_the_program_does_not_wait_for_it(self):
        """软件退出时不等还没回完的话：闹钟要是普通线程，会把退出拖住一分钟。"""
        seen = []

        def look(handler):
            seen.extend(t.daemon for t in threading.enumerate() if isinstance(t, threading.Timer))
            handler.send(200, json.dumps(say("好")))
        self.fetch(self.own(self.serve(look)))
        self.assertEqual([True], seen)

    def test_stopped_before_it_starts(self):
        ai, stop = self.serve(say("好")), p.Stop()
        stop.cancel()
        self.trouble(p.STOPPED, self.fetch, self.own(ai), stop=stop)
        self.assertEqual([], ai.seen)
        stop.cancel()                                   # 多点几次没关系

    def test_an_unused_stop_is_not_swapped_for_a_new_one(self):
        """stop or Stop() 这种写法很常见。没叫停的 Stop 要是算「假」，就会悄悄换成新的，停止键再按也没用。"""
        stop = p.Stop()
        self.assertIs(stop, stop or p.Stop())

    def test_stopped_while_looking_up_the_address(self):
        """查地址掐不断，查完要马上发现已经叫停了，不能接着连。"""
        ai, stop = self.serve(say("好")), p.Stop()
        real = socket.getaddrinfo

        def slow(*args, **more):
            stop.cancel()
            return real(*args, **more)
        with patch.object(p.socket, "getaddrinfo", slow):
            self.trouble(p.STOPPED, self.fetch, self.own(ai), stop=stop)
        self.assertEqual([], ai.seen)


class SafeLineTests(Case):
    """加密的连接：证书不对就不连，口令一个字都不给。证书是现做的。"""

    @classmethod
    def setUpClass(cls):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        key, now = ec.generate_private_key(ec.SECP256R1()), datetime.now(timezone.utc)
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "ai.example")])
        names = x509.SubjectAlternativeName([x509.DNSName("ai.example"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))])
        made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1).add_extension(names, False)
                .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1)).sign(key, hashes.SHA256()))
        cls.cert = Path(folder.name) / "cert.pem"
        cls.cert.write_bytes(made.public_bytes(serialization.Encoding.PEM))
        secret = Path(folder.name) / "key.pem"
        secret.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        cls.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.tls.load_cert_chain(cls.cert, secret)

    def test_unknown_certificate_is_refused(self):
        ai = self.serve(say("好"), tls=self.tls)
        self.assertFalse(self.trouble(p.OFFLINE, self.fetch, self.own(ai), key=KEY).sent)
        self.assertEqual([], ai.seen)
        self.no_threads_left()

    def test_known_certificate_works(self):
        ai = self.serve(say("好"), hang(), tls=self.tls)
        with patch.object(p, "_tls", lambda: ssl.create_default_context(cafile=self.cert)):
            self.assertEqual(200, self.fetch(self.own(ai), key=KEY)[0])
            self.trouble(p.SLOW, self.fetch, self.own(ai), key=KEY, seconds=.5)
        self.no_threads_left()

    def test_cutting_never_strips_the_encryption(self):
        """掐断分两步。标准库的 SSLSocket.shutdown 会先把加密那层摘掉，另一个线程要是正好在发，口令就明着出去了。"""
        ai, held, real = self.serve(say("好"), tls=self.tls), [], ssl.SSLSocket.detach
        line = p._Line(urlsplit(self.own(ai).url), 5)
        with patch.object(p, "_tls", lambda: ssl.create_default_context(cafile=self.cert)):
            line.connect()
        with patch.object(ssl.SSLSocket, "detach", lambda wire: held.append(wire._sslobj is not None) or real(wire)):
            line.cut()
        self.assertEqual([True], held)
        with self.assertRaises((OSError, ValueError)):
            line.wire.sendall(b"secret")
        line.hang_up()

    def test_real_context_checks_names_and_certificates(self):
        made = p._tls()
        self.assertTrue(made.check_hostname)
        self.assertEqual(ssl.CERT_REQUIRED, made.verify_mode)

    def test_goes_through_the_system_proxy(self):
        """用代理上网的人，浏览器能开，这里也要能连。口令只在加密的那一段里。"""
        ai, heard = self.serve(say("好"), tls=self.tls), []

        def proxy(door):
            line, _ = door.accept()
            with line, socket.create_connection(ai.server_address) as far:
                head = b""
                while b"\r\n\r\n" not in head:
                    head += line.recv(4096)
                heard.append(head)
                line.sendall(b"HTTP/1.1 200 OK\r\n\r\n")

                def pump(a, b):
                    try:
                        while piece := a.recv(4096):
                            heard.append(piece)
                            b.sendall(piece)
                    except OSError:
                        pass
                back = threading.Thread(target=pump, args=(far, line), daemon=True)
                back.start()
                pump(line, far)
                back.join(3)
        with socket.create_server(("127.0.0.1", 0)) as door:
            worker = threading.Thread(target=proxy, args=(door,), daemon=True)
            worker.start()
            who = p.replace(p.pick({"who": "own", "url": "https://ai.example/v1", "model": "甲"}))
            with patch.object(p, "_tls", lambda: ssl.create_default_context(cafile=self.cert)), patch.object(p, "proxy_bypass", return_value=False), \
                    patch.object(p.urllib.request, "getproxies_registry", return_value={"https": f"http://127.0.0.1:{door.getsockname()[1]}"}), \
                    patch.dict(os.environ, {"NO_PROXY": "localhost"}):
                self.assertEqual(200, self.fetch(who, key=KEY)[0])
            worker.join(5)
        self.assertTrue(heard[0].startswith(b"CONNECT ai.example:443 HTTP/1.1\r\n"), heard[0])
        self.assertNotIn(KEY.encode(), b"".join(heard))
        self.assertEqual("ai.example", ai.seen[0].headers["Host"])

    def test_home_addresses_never_use_the_proxy(self):
        ai = self.serve(say("好"))
        with patch.object(p, "_proxy", side_effect=AssertionError("自己电脑上的不走代理")):
            self.assertEqual(200, self.fetch(self.own(ai))[0])

    def test_which_proxy(self):
        """环境变量里只写了 NO_PROXY 的（跑本机模型的人常这么设），标准库就不看系统设置了，要自己再看一眼。"""
        for env, system, want in (({"NO_PROXY": "localhost"}, {"https": "http://127.0.0.1:7890"}, ("127.0.0.1", 7890)), ({"HTTPS_PROXY": "127.0.0.1:7891"}, {}, ("127.0.0.1", 7891)),
                                  ({}, {"https": "http://127.0.0.1:7890"}, ("127.0.0.1", 7890)), ({}, {}, None), ({"NO_PROXY": "api.example.com"}, {"https": "http://127.0.0.1:7890"}, None),
                                  ({}, {"https": "socks4://127.0.0.1:7890"}, None), ({"HTTPS_PROXY": "http://me:pw@127.0.0.1:1"}, {}, None), ({"HTTPS_PROXY": "http://[坏的"}, {}, None)):
            with self.subTest(env=env, system=system), patch.dict(os.environ, env), patch.object(p.urllib.request, "getproxies_registry", return_value=system), \
                    patch.object(p.urllib.request, "proxy_bypass_registry", return_value=False):
                for name in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY"):
                    if name not in env:
                        os.environ.pop(name, None)
                self.assertEqual(want, p._proxy("api.example.com"))


class WordsTests(Case):
    """对方回的错 → 用户看的那一句。原文是各家大概的样子，凭印象写的，没有连上去核过。"""

    def test_which_sentence(self):
        for code, text, kind in (
                (401, "Authentication Fails (no such user)", p.KEY), (401, "Incorrect API key provided: sk-ab***yz.", p.KEY), (401, "", p.KEY),
                (400, "Invalid API-key provided.", p.KEY), (403, "Invalid token", p.KEY), (401, "令牌已过期或验证不正确", p.KEY),
                (402, "Insufficient Balance", p.MONEY), (402, "", p.MONEY), (429, "You exceeded your current quota, please check your plan and billing details.", p.MONEY),
                (429, "余额不足或无可用资源包，请充值。", p.MONEY), (403, "Sorry, your account balance is insufficient", p.MONEY), (400, "Arrearage: Access denied", p.MONEY),
                (404, "The model `abc` does not exist or you do not have access to it.", p.MODEL), (400, "Model Not Exist", p.MODEL), (404, "model 'abc' not found, try pulling it first", p.MODEL),
                (400, "模型不存在，请检查模型代码。", p.MODEL), (400, "model_not_found", p.MODEL), (400, "Invalid model name passed in model=abc", p.MODEL),
                (404, "Not found the model kimi-x or Permission denied", p.MODEL), (404, "models/gemini-x is not found for API version v1main", p.MODEL),
                (403, "insufficient_user_quota: user quota is not enough", p.MONEY), (403, "用户额度不足", p.MONEY),
                (429, "Rate limit reached for model `x`. Please try again in 4.8s. Upgrade at https://console.example.com/settings/billing", p.BUSY),
                (429, "每分钟令牌数超过限制", p.BUSY), (408, "", p.BUSY),
                (429, "Rate limit reached", p.BUSY), (503, "Service overloaded", p.BUSY), (500, "", p.BUSY), (502, "<html>Bad gateway</html>", p.BUSY), (529, "", p.BUSY), (504, "", p.BUSY),
                (404, "", p.OFFLINE), (404, "<html>404 page not found</html>", p.OFFLINE), (307, "", p.OFFLINE), (405, "Method Not Allowed", p.OFFLINE),
                (400, "messages: unexpected field", p.REFUSED), (422, "Unprocessable", p.REFUSED), (403, "forbidden", p.REFUSED), (413, "", p.REFUSED),
                (400, "Content Exists Risk", p.REFUSED), (403, "Country, region, or territory not supported", p.REFUSED)):
            with self.subTest(code=code, text=text):
                error = p.trouble(code, json.dumps({"error": {"message": text}}, ensure_ascii=False))
                self.assertEqual(kind, error.kind)
                self.assertEqual(p.SAYS[kind], str(error), "对方的原话和状态码不给用户看")
                self.assertTrue(error.sent)

    def test_the_other_sides_words_go_to_the_log_without_the_key(self):
        p.trouble(401, p.hide(f"Incorrect API key provided: {KEY}", KEY))
        p.trouble(401, "Incorrect API key provided: sk-ANOTHERKEY0123456789abcdefghijk")
        logs = "\n".join(self.logs.output)
        self.assertIn("401", logs)
        self.assertIn("Incorrect API key", logs)
        self.assertNotIn("ANOTHERKEY", logs)

    def test_hide(self):
        self.assertEqual("a（口令）b（口令）", p.hide(f"a{KEY}b{KEY}", KEY))
        self.assertEqual("abc", p.hide("abc", ""))
        self.assertEqual("abc", p.hide("abc", None))


class ReplyTests(Case):
    def test_reads_message_and_use(self):
        message, finish, use = p.read_reply(json.dumps(say("好", use=(12, 3))))
        self.assertEqual(("好", "stop", (12, 3)), (message["content"], finish, use))

    def test_use_that_is_missing_or_strange_is_unknown(self):
        for usage in (None, {}, {"prompt_tokens": "很多", "completion_tokens": 1}, {"prompt_tokens": -1, "completion_tokens": 1}, {"prompt_tokens": True, "completion_tokens": 1}, {"prompt_tokens": 0, "completion_tokens": 0}, []):
            self.assertIsNone(p.read_reply(json.dumps(say("好", use=None) | {"usage": usage}))[2])

    def test_not_an_answer(self):
        """多半是网址填错了，或者连的是要登录的无线网。"""
        for text in ("", "<!doctype html><title>请登录</title>", "[]", "{}", '{"choices": []}', '{"choices": [{}]}', '{"choices": [{"message": null}]}', '{"choices": 1}', "null"):
            with self.subTest(text):
                self.trouble(p.OFFLINE, p.read_reply, text)

    def test_which_part_of_the_request_they_refuse(self):
        for status, words, want in ((400, "System role not supported", "system"), (400, "Conversation roles must alternate user/assistant/user", "system"), (400, "Unsupported parameter: 'max_tokens'", "max_tokens"),
                                    (400, "maximum context length is 8192, reduce max_tokens", "context"), (404, "No endpoints found that support tool use", "tools"), (500, "insufficient_system_resource", ""),
                                    (500, "The system is busy", ""), (401, "temperature", ""), (200, "tools", ""), (400, "", "")):
            self.assertEqual(want, p.refused(status, words), words)

    def test_error_dressed_as_success(self):
        self.trouble(p.MONEY, p.read_reply, json.dumps({"error": {"message": "Insufficient Balance", "code": 402}}))

    def test_keep_alive_blanks_before_the_answer(self):
        """有的家一边想一边发空行，免得断线。"""
        self.assertEqual("好", p.read_reply("\n\n\n" + json.dumps(say("好")))[0]["content"])


class LocalTests(Case):
    def find(self, *urls, **settings):
        with patch.object(p, "LOCAL_URLS", urls):
            return p.find_local(p.pick({"who": "local", **settings}), agreed=lambda: self.agreed, stop=p.Stop())

    def test_takes_the_first_one_that_talks(self):
        """收词向量的模型不会聊天，不能挑中它。"""
        ai = self.serve({"data": [{"id": "text-embedding-甲"}, {"id": "会说话的"}, {"id": "另一个"}]})
        who = self.find("http://127.0.0.1:9/v1", ai.url + "/v1")
        self.assertEqual((ai.url + "/v1", "会说话的"), (who.url, who.model))
        self.assertEqual(("GET", "/v1/models"), (ai.seen[0].method, ai.seen[0].path))

    def test_skips_what_cannot_chat_and_what_is_not_here(self):
        ai = self.serve({"data": [{"id": name} for name in ("gpt-oss:120b-cloud", "kimi-k2:cloud", "bge-m3:latest", "nomic-embed-text", "all-minilm:l6", "qwen3:8b")]})
        self.assertEqual("qwen3:8b", self.find(ai.url + "/v1").model)

    def test_keeps_the_model_the_user_chose(self):
        ai = self.serve({"data": [{"id": "甲"}]})
        self.assertEqual("乙", self.find(ai.url + "/v1", model="乙").model)

    def test_goes_where_the_chosen_model_is(self):
        """两个软件都开着，型号在后一个里：不能停在先答话的那个。"""
        for want, names in (("乙", ["乙"]), ("qwen3", ["qwen3:latest"])):
            a, b = self.serve({"data": [{"id": "甲"}]}), self.serve({"data": [{"id": name} for name in names]})
            self.assertEqual((b.url + "/v1", want), (lambda who: (who.url, who.model))(self.find(a.url + "/v1", b.url + "/v1", model=want)))

    def test_own_port(self):
        ai = self.serve({"data": [{"id": "甲"}]})
        self.assertEqual("甲", self.find("http://127.0.0.1:9/v1", url=ai.url).model)

    def test_nothing_is_running(self):
        self.trouble(p.LOCAL, self.find, "http://127.0.0.1:9/v1")
        for strange in ({"data": []}, {"data": [{"id": "embed-only"}]}, {}, (200, "你好"), (404, "")):
            self.trouble(p.LOCAL, self.find, self.serve(strange).url + "/v1")

    def test_not_agreed_does_not_even_look(self):
        ai, self.agreed = self.serve({"data": [{"id": "甲"}]}), False
        self.trouble(p.AGREE, self.find, ai.url + "/v1")
        self.assertEqual([], ai.seen)

    def test_the_two_usual_places_are_on_this_computer(self):
        for url in p.LOCAL_URLS:
            self.assertTrue(url.startswith("http://127.0.0.1:"), url)


if __name__ == "__main__":
    unittest.main()
