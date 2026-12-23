"""标准输入输出的 MCP 服务（channel/server_mcp）：和 HTTP 是同一张表；软件开着就转过去，没开就自己查。
用装着的 mcp 库当客户端来连，新老两代握手都试；文件都写在临时文件夹里。"""
import http.server
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

import anyio
from mcp.client.client import Client
from mcp.client.stdio import StdioServerParameters
from mcp_types import Implementation

from src.kibo.channel import audit, guard, server_http, server_mcp as m
from src.kibo.channel import tools as t
from src.kibo.channel.state import Observation
from tests.test_channel_guard import world

ROOT = Path(__file__).resolve().parents[1]
MODES = ("legacy", "auto", "2026-07-28")            # 先握手的老一代、自己探测、不握手的新一代


class Bridged(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.book = audit.Audit(self.folder)
        self.did = []
        empty = self.folder / "没有"
        self.desk = t.Desk(packs=empty, box=empty, roster=empty, runs=empty)
        self.bridge = m.Bridge(self.folder, t.Channel(self.desk, audit=self.book))

    def app(self, **more):
        """软件开着：能看到游戏，还接上了一个动作。"""
        live = t.Live(lambda: Observation(now=time.time(), page="world", mounted=True, combat=False))
        self.app_book = audit.Audit(self.folder / "软件的账本")
        channel = t.Channel(t.replace(self.desk, live=live), audit=self.app_book, **more)
        service = server_http.serve(channel, self.folder)
        self.addCleanup(service.close)
        return service

    def talk(self, work, mode="legacy", bridge=None):
        async def main():
            async with Client(m.build(bridge or self.bridge), mode=mode, client_info=Implementation(name="樱桃工作室", version="1")) as client:
                return await work(client)
        return anyio.run(main)

    def ask(self, name, args=None, **more):
        async def work(client):
            got = await client.call_tool(name, args or {})
            self.assertEqual(["text"], [part.type for part in got.content])
            return got.is_error, got.content[0].text
        return self.talk(work, **more)


class ProtocolTests(Bridged):
    def test_same_table_whatever_the_generation(self):
        async def work(client):
            return client.instructions, [tool.model_dump(by_alias=True, exclude_none=True) for tool in (await client.list_tools()).tools]
        for mode in MODES:
            with self.subTest(mode):
                intro, rows = self.talk(work, mode)
                self.assertEqual(t.mcp(self.bridge.local.tools()), rows)
                if mode != "2026-07-28":                       # 指定版本直连时客户端不问开场白
                    self.assertEqual(t.INTRO, intro)

    def test_answers_and_mistakes(self):
        for mode in MODES:
            self.assertEqual((False, True), (self.ask("lookup", {"name": "甲"}, mode=mode)[0], "没有资料库" in self.ask("lookup", {"name": "甲"}, mode=mode)[1]))
            wrong, text = self.ask("lookup", mode=mode)
            self.assertTrue(wrong)
            self.assertIn("还缺 name", text)
            self.assertTrue(self.ask("没有这个工具", mode=mode)[0])
            self.assertTrue(self.ask("go_to", {"place": "甲"}, mode=mode)[0])

    def test_loose_arguments_get_through(self):
        # 参数宽进是工具表的事，协议这一层不能先按严格的样子挡掉
        wrong, text = self.ask("lookup", {"name": 9002, "more": "是", "多余": 1})
        self.assertFalse(wrong, text)
        self.assertIn("没有资料库", text)                       # 真的走到了工具
        self.assertIn("没用上：多余", text)

    def test_who_is_written_down(self):
        self.ask("get_state")
        self.assertEqual("樱桃工作室", self.book.rows(1)[0]["who"])

    def test_slow_tools_do_not_block_the_line(self):
        gate = threading.Event()

        def slow(name, args, who):
            if name == "get_state":
                gate.wait(5)
            return NS(ok=True, text=name, status="found")
        bridge = NS(call=slow, listing=lambda: [])

        async def work(client):
            order = []

            async def one(name):
                await client.call_tool(name, {})
                order.append(name)
            async with anyio.create_task_group() as group:
                group.start_soon(one, "get_state")
                await anyio.sleep(.1)
                await one("lookup")
                gate.set()
            return order
        self.assertEqual(["lookup", "get_state"], self.talk(work, bridge=bridge))


class BridgeTests(Bridged):
    def test_app_closed(self):
        wrong, text = self.ask("get_state")
        self.assertFalse(wrong)
        self.assertIn("软件没有在看游戏", text)
        self.assertEqual(["no_live"], [row["status"] for row in self.book.rows(5)])

    def test_app_open_answers_instead(self):
        self.app()
        self.assertIn("骑着坐骑", self.ask("get_state")[1])
        self.assertEqual([], self.book.rows(5))                # 账只记一份，记在软件那边
        self.assertEqual(["樱桃工作室"], [row["who"] for row in self.app_book.rows(5)])

    def test_actions_show_up_only_when_the_app_has_them(self):
        async def names(client):
            return {tool.name for tool in (await client.list_tools()).tools}
        self.assertNotIn("stop", self.talk(names))
        service = self.app(actions={"stop": lambda: self.did.append("停"), "go_to": lambda **_: self.did.append("去")})
        self.assertLessEqual({"stop", "go_to"}, self.talk(names))
        self.assertEqual((False, "做了。"), self.ask("stop"))
        wrong, text = self.ask("go_to", {"place": "甲"})
        self.assertTrue(wrong)
        self.assertIn(guard.RISK, text)                        # 护栏在软件那边，绕不过去
        self.assertEqual(["停"], self.did)
        service.close()
        wrong, text = self.ask("go_to", {"place": "甲"})        # 列过表以后软件关了
        self.assertTrue(wrong)
        self.assertIn("软件没开", text)

    def test_app_restarted_between_calls(self):
        first = self.app()
        self.assertIn("骑着坐骑", self.ask("get_state")[1])
        first.close()
        self.assertIn("软件没有在看游戏", self.ask("get_state")[1])
        self.app()
        self.assertIn("骑着坐骑", self.ask("get_state")[1])

    def leftover(self, port, pid=None, token="0" * 64):
        note = self.folder / server_http.NOTE
        note.parent.mkdir(exist_ok=True)
        note.write_text(json.dumps({"url": f"http://127.0.0.1:{port}", "token": token, "pid": pid or os.getpid()}), encoding="utf-8")

    def test_leftovers_of_a_crash(self):
        with socket.create_server(("127.0.0.1", 0)) as busy:
            free = busy.getsockname()[1]
        self.leftover(free)
        self.assertIn("软件没有在看游戏", self.ask("get_state")[1])
        for text in ("", "{", "[]", "{}", '{"url": 5, "token": "x", "pid": 1}', '{"url": "http://127.0.0.1:x", "token": "x", "pid": 1}'):
            (self.folder / server_http.NOTE).write_text(text, encoding="utf-8")
            self.assertIn("软件没有在看游戏", self.ask("get_state")[1], text)

    def test_token_from_last_time(self):
        service = self.app()
        self.leftover(service.port)
        self.assertIn("软件没有在看游戏", self.ask("get_state")[1])

    def test_note_never_points_anywhere_else(self):
        with socket.create_server(("127.0.0.1", 0)) as other:
            port = other.getsockname()[1]
            (self.folder / "http").mkdir()
            (self.folder / server_http.NOTE).write_text(json.dumps({"url": f"http://example.invalid:{port}", "token": "x", "pid": os.getpid()}),
                                                        encoding="utf-8")
            other.settimeout(.2)
            self.bridge.answer_s = .2
            self.ask("get_state")
            self.assertEqual("127.0.0.1", other.accept()[1][0])        # 不管写的是哪台机器，只连本机

    def test_app_that_never_answers(self):
        with socket.create_server(("127.0.0.1", 0)) as silent:
            self.leftover(silent.getsockname()[1])
            self.bridge.answer_s = .3
            start = time.monotonic()
            wrong, text = self.ask("get_state")
            moved = self.ask("go_to", {"place": "甲"})[1]
            self.bridge.answer_s, self.bridge.stop_s = 60., .3         # 停下不能干等，没回话就赶紧再发一次
            stopped = self.ask("stop")[1]
        self.assertLess(time.monotonic() - start, 5)
        self.assertTrue(wrong)
        self.assertIn("没回话", text)
        self.assertIn("别再调一次", moved)                      # 可能正在做，再来一次就做两遍了
        self.assertNotIn("再试", moved)
        self.assertIn("再发一次", stopped)
        self.assertEqual([], self.book.rows(5))                # 可能已经做了，不能自己再做一遍

    def test_something_else_answers_on_that_port(self):
        class Other(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(200)
                self.send_header("Content-Length", "3")
                self.end_headers()
                self.wfile.write(b"[1]")
            do_GET = do_POST

            def log_message(self, *args):
                pass
        with http.server.HTTPServer(("127.0.0.1", 0), Other) as other:
            threading.Thread(target=other.serve_forever, daemon=True).start()
            self.leftover(other.server_port)
            self.assertEqual((True, True), (self.ask("get_state")[0], "没回话" in self.ask("get_state")[1]))
            other.shutdown()

    def test_cancelling_in_the_client_stops_the_app_too(self):
        """用户在 AI 客户端里点了停止：那头不说话了，人物不能自己接着飞。"""
        for mode in ("legacy", "2026-07-28"):
            with self.subTest(mode):
                started, go_on, self.did = threading.Event(), threading.Event(), []

                def fly(**_):
                    started.set()
                    go_on.wait(5)

                def halt():
                    self.did.append("停")
                    go_on.set()

                async def work(client):
                    async with anyio.create_task_group() as group:
                        group.start_soon(client.call_tool, "go_to", {"place": "甲"})
                        await anyio.to_thread.run_sync(started.wait, 5)
                        group.cancel_scope.cancel()
                    with anyio.move_on_after(5):
                        while not self.did:
                            await anyio.sleep(.02)
                service = self.app(actions={"stop": halt, "go_to": fly}, now=lambda: guard.Now(consent=True, playing=False, look=world()))
                self.talk(work, mode)
                self.assertIn("停", self.did)
                service.close()

    def test_app_too_busy(self):
        service = self.app()
        for _ in range(service.at_once):
            service.workers.acquire()
        wrong, text = self.ask("get_state")
        self.assertTrue(wrong)
        self.assertIn("正忙", text)


class RealPipeTests(Bridged):
    def test_started_by_a_client_as_a_program(self):
        """真的拉起一个进程，走标准输入输出。"""
        script = StdioServerParameters(command=sys.executable, args=[str(ROOT / "src/kibo/channel/server_mcp.py"), "--dir", str(self.folder)],
                                       cwd=self.folder)

        async def main():
            async with Client(script, mode="legacy", client_info=Implementation(name="命令行", version="1"), read_timeout_seconds=40) as client:
                names = [tool.name for tool in (await client.list_tools()).tools]
                return names, (await client.call_tool("get_state", {})).content[0].text
        names, text = anyio.run(main)
        self.assertEqual([tool.name for tool in t.Channel().tools()], names)
        self.assertIn("软件没有在看游戏", text)
        self.assertEqual(["命令行"], [row["who"] for row in self.book.rows(5)])


if __name__ == "__main__":
    unittest.main()
