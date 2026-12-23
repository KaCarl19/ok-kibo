"""账本（channel/audit）：一次一行、自动换文件、不记密钥和图片、能说成人话。全写在临时文件夹里。"""
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

from src.kibo.channel import audit as a
from src.kibo.channel import knowledge
from src.kibo.records import BEIJING

NOW = datetime(2026, 12, 22, 10, 2, 31, tzinfo=BEIJING).timestamp()
ROW = dict(who="小助手", tool="lookup", title="查资料", args={"name": "团团兽"}, ok=True, status="found", text="团团兽｜奇波", seconds=.123)
# 都是现编的假密钥
SECRETS = ("sk-live-0123456789abcdef", "ghp_ABCDEFabcdef0123456789", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl",
           "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0", "AKIAABCDEFGHIJKLMNOP", "Bearer abcdefghijklmnop")


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "还没有的文件夹"
        self.now = NOW
        self.book = self.make()

    def make(self, **more):
        return a.Audit(self.folder, clock=lambda: self.now, **more)

    def raw(self):
        return "".join(p.read_text(encoding="utf-8") for p in sorted(self.folder.glob("calls*.jsonl")))


class AuditTests(Folder):
    def test_one_line_per_call_with_everything(self):
        self.assertTrue(self.book.write(**ROW))
        [line] = self.raw().splitlines()
        self.assertEqual({"at": "2026-12-22 10:02:31", "who": "小助手", "tool": "lookup", "title": "查资料", "args": {"name": "团团兽"},
                          "ok": True, "status": "found", "text": "团团兽｜奇波", "ms": 123}, json.loads(line))
        self.assertIn("团团兽", line)            # 存中文原字，打开就能看
        self.assertNotIn(b"\r", (self.folder / "calls.jsonl").read_bytes())

    def test_a_reply_with_newlines_is_still_one_line(self):
        self.book.write(**{**ROW, "text": "第一行\n第二行\r\n第三行", "who": "坏\n名字"})
        self.assertEqual(1, len(self.raw().splitlines()))

    def test_secrets_never_reach_the_file(self):
        for secret in SECRETS:
            for where in ({"args": {"name": secret}}, {"args": {"name": f"我的钥匙是{secret}，别说出去"}}, {"args": {secret: "值"}},
                          {"args": {"深": {"更深": [secret]}}}, {"text": f"收到 {secret}"}, {"who": secret}, {"tool": secret}):
                self.book.write(**{**ROW, **where})
        for field in ("token", "api_key", "apiKey", "password", "Authorization", "cookie", "密钥", "密码", "口令", "令牌"):
            self.book.write(**{**ROW, "args": {field: "短的也不记"}})
        text = self.raw()
        for secret in SECRETS:
            self.assertNotIn(secret, text)
            self.assertNotIn(secret[-12:], text)
        self.assertNotIn("短的也不记", text)
        self.assertIn(a.HIDDEN, text)

    def test_a_secret_cut_short_by_the_reply_is_still_hidden(self):
        """答复里会复述收到的参数，太长的先截短再加「…」：剩下那半截也不能记。"""
        for secret in SECRETS:
            self.book.write(**{**ROW, "text": f"level 要填数字（级），收到的是「{knowledge.say(secret + 'abcdef0123456789')}」。"})
            self.assertNotIn(secret[:12], self.raw())

    def test_pictures_never_reach_the_file(self):
        import base64
        picture = base64.b64encode(bytes(range(256)) * 20).decode()
        for value in (picture, "data:image/png;base64," + picture, bytes(500), bytearray(500), {"image": picture}, [picture]):
            self.book.write(**{**ROW, "args": {"name": value}})
        self.assertLess(len(self.raw()), 2500)
        self.assertNotIn(picture[:40], self.raw())

    def test_ordinary_words_are_kept(self):
        args = {"name": "群落12", "region": "新芽山谷", "level": 40, "more": True, "mine": "阿甲60、阿乙、阿丙", "at": "2026-12-22 10:02:31"}
        self.book.write(**{**ROW, "args": args, "text": "4 点整图刷新：0.405%，247 只出一只"})
        [row] = self.book.rows(1)
        self.assertEqual(args, row["args"])
        self.assertEqual("4 点整图刷新：0.405%，247 只出一只", row["text"])

    def test_long_things_are_cut(self):
        self.book.write(**{**ROW, "args": {"name": "长" * 5000, **{f"多余{i}": i for i in range(500)}}, "text": "话" * 5000, "who": "谁" * 500})
        self.assertLess(len(self.raw()), 1500)

    def test_strange_values_do_not_break_it(self):
        loop = {}
        loop["自己"] = loop
        for args in (None, [], "文字", {"x": float("nan")}, {"x": float("inf")}, {"x": object()}, {1: 2}, loop, {"x": "\ud800"}):
            self.assertTrue(self.book.write(**{**ROW, "args": args}), args)
        for line in self.raw().splitlines():
            json.loads(line, parse_constant=self.fail)

    def test_files_turn_over_and_old_ones_go(self):
        book = self.make(size=2000, keep=3)
        for n in range(200):
            book.write(**{**ROW, "args": {"name": f"第{n}次"}})
        files = sorted(p.name for p in self.folder.iterdir())
        self.assertRegex(" ".join(files), r"^calls\.\d+\.jsonl calls\.\d+\.jsonl calls\.jsonl$")
        self.assertLess(sum(p.stat().st_size for p in self.folder.iterdir()), 3 * 2600)
        names = [row["args"]["name"] for row in book.rows(1000)]
        self.assertEqual([f"第{n}次" for n in range(200 - len(names), 200)], names)     # 跨文件也按先后，一条不缺
        self.assertGreater(len(names), 10)

    @unittest.skipUnless(os.name == "nt", "只有 Windows 上开着的文件不能改名")
    def test_a_file_held_by_someone_else_does_not_stop_the_book(self):
        book, n = self.make(size=300, keep=4), 0
        while len(list(self.folder.glob("*"))) < 4:                 # 先写满四个文件
            n += book.write(**ROW)
        with (self.folder / "calls.jsonl").open("rb"):              # 比如用户正用编辑器看着
            for _ in range(9):
                n += book.write(**ROW)
        self.assertEqual(n, len(book.rows(100)))                    # 换不了文件就接着写，旧的一条都没丢

    def test_when_it_cannot_write_it_says_so_and_goes_on(self):
        self.folder.parent.mkdir(exist_ok=True)
        self.folder.write_text("这里是个文件，不是文件夹", encoding="utf-8")
        with self.assertLogs(a.logger, "WARNING"):
            self.assertFalse(self.book.write(**ROW))
        self.assertEqual([], self.book.rows(5))
        self.assertIn("还没有", self.book.tell())

    def test_half_written_lines_are_skipped(self):
        self.book.write(**ROW)
        with (self.folder / "calls.jsonl").open("a", encoding="utf-8") as file:
            file.write('{"at": "2026-12-22 10:0\n[1]\n{"tool": "别的程序写的"}\n')
        self.book.write(**ROW)
        self.assertEqual(2, len(self.book.rows(10)))

    def test_many_at_once(self):
        def work(who):
            for n in range(40):
                self.book.write(**{**ROW, "who": who, "args": {"name": n}})
        threads = [threading.Thread(target=work, args=(f"第{i}个",)) for i in range(5)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(200, len(self.book.rows(1000)))


class TellTests(Folder):
    def test_last_few_in_plain_words(self):
        self.book.write(**ROW)
        self.now += 60
        self.book.write(**{**ROW, "tool": "hunt_species", "title": "打群落", "args": {"name": "团团兽", "minutes": 30}, "ok": False,
                           "status": "refused", "text": "用户正在玩，先不动。等用户说可以了再来。"})
        self.now += 60
        self.book.write(**{**ROW, "who": "", "tool": "unswept", "title": "哪里没扫到", "args": {}, "seconds": 3.4})
        self.assertEqual(["12-22 10:02 小助手 用了「查资料」：团团兽。有结果。",
                          "12-22 10:03 小助手 想用「打群落」：团团兽、30。没让它做：用户正在玩，先不动。",
                          "12-22 10:04 有程序 用了「哪里没扫到」。有结果，花了 3 秒。"], self.book.tell(3).splitlines())
        self.assertEqual(1, len(self.book.tell(1).splitlines()))

    def test_every_way_it_can_end(self):
        for status, words in (("not_found", "没查到"), ("ambiguous", "要再说清楚一点"), ("no_data", "没有资料"), ("no_live", "软件没在看游戏"),
                              ("bad_params", "填错了"), ("no_tool", "没有这个工具"), ("not_ready", "还没接上"), ("refused", "没让它做"),
                              ("need_user", "在等你点确认"), ("busy", "太忙"), ("broken", "出错"), ("以后新加的", "没成")):
            self.book.write(**{**ROW, "ok": False, "status": status})
            self.assertIn(words, self.book.tell(1), status)

    def test_no_code_names_or_english_reach_the_user(self):
        self.book.write(**{**ROW, "args": {"name": "团团兽", "more": True, "kind": ""}})
        self.book.write(**{**ROW, "args": {}, "ok": False, "status": "bad_params", "text": '还缺 name（名字）。照这样写：lookup(name="甲")'})
        self.assertNotRegex(self.book.tell(), r"[A-Za-z]")

    def test_line_breaks_in_names_do_not_split_a_sentence(self):
        self.book.write(**{**ROW, "who": "坏\n名字", "args": {"name": "一\r\n二"}, "ok": False, "status": "refused", "text": "第一行\n第二行"})
        self.assertEqual(1, len(self.book.tell().splitlines()))

    def test_nothing_yet(self):
        self.assertEqual("还没有记录。", self.book.tell())


if __name__ == "__main__":
    unittest.main()
