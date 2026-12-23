"""口令存进 Windows 凭据管理器：存、读、删，读不到就当没有，绝不改存到文件里，也不进日志和报错的话。

除了最后一条，都用假的凭据管理器。最后一条真的存一个假口令，名字每次不同，读完就删。
"""
import logging
import os
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch
from uuid import uuid4

from src.kibo import secret_store as s

KEY = "sk-FAKEFAKE-secret-store-0123456789"


class Refused(Exception):
    """像 pywintypes.error：编号、函数名、说明。"""


def fake_cred(readable=True, writable=True):
    """假的 win32cred。真的那个把文字按 UTF-16 存，读出来是字节。"""
    made = ModuleType("win32cred")
    made.rows, made.CRED_TYPE_GENERIC, made.CRED_PERSIST_LOCAL_MACHINE = {}, 1, 2

    def write(row, flags):
        if not writable:
            raise Refused(5, "CredWrite", "拒绝访问")
        made.rows[row["TargetName"]] = row | {"CredentialBlob": row["CredentialBlob"].encode("utf-16-le")}

    def read(target, kind, flags=0):
        if not readable or target not in made.rows:
            raise Refused(1168, "CredRead", "找不到元素")
        return made.rows[target]

    def delete(target, kind, flags=0):
        if made.rows.pop(target, None) is None:
            raise Refused(1168, "CredDelete", "找不到元素")
    made.CredWrite, made.CredRead, made.CredDelete = write, read, delete
    return made


class FakeStoreTests(unittest.TestCase):
    def setUp(self):
        self.cred = fake_cred()
        self.enterContext(patch.dict(sys.modules, win32cred=self.cred))
        self.enterContext(patch.object(s, "PREFIX", "ok-kibo/"))        # 同一个进程里先跑过界面测试的，那边换过

    def test_save_load_last4_delete(self):
        self.assertIsNone(s.load("ai/deepseek"))
        self.assertEqual("", s.last4("ai/deepseek"))
        self.assertTrue(s.save("ai/deepseek", KEY))
        self.assertEqual(KEY, s.load("ai/deepseek"))
        self.assertEqual(KEY[-4:], s.last4("ai/deepseek"))
        self.assertIsNone(s.load("ai/别家"))
        self.assertTrue(s.delete("ai/deepseek"))
        self.assertIsNone(s.load("ai/deepseek"))
        self.assertTrue(s.delete("ai/deepseek"), "本来就没有，也算删好了")

    def test_the_target_name_is_the_agreed_one(self):
        s.save("ai/deepseek", KEY)
        self.assertEqual(["ok-kibo/ai/deepseek"], list(self.cred.rows))

    def test_new_one_replaces_the_old_one(self):
        s.save("ai/a", KEY)
        s.save("ai/a", KEY + "x")
        self.assertEqual(KEY + "x", s.load("ai/a"))

    def test_spaces_around_are_dropped(self):
        """复制网页上的口令，前后常带空格和换行。"""
        s.save("ai/a", f"  {KEY}\r\n")
        self.assertEqual(KEY, s.load("ai/a"))

    def test_not_a_key(self):
        """多抄了几个字的，存的时候就要说，别等到对方说不对。"""
        for bad in ("", "   ", "a\nb", "a\x00b", "长" * 3000, "a" * 3000, "Bearer " + KEY, "密钥：" + KEY, KEY + "　"[:0] + "，" + KEY):
            with self.subTest(repr(bad[:5])), self.assertRaises(ValueError) as caught:
                s.save("ai/a", bad)
            self.assertNotIn(KEY, str(caught.exception))
        self.assertEqual({}, self.cred.rows)

    def test_short_ones_show_nothing(self):
        """只有几位的口令，露出 4 位就等于全露了。"""
        s.save("ai/a", "123456")
        self.assertEqual("", s.last4("ai/a"))

    def test_words_of_a_mistake_never_carry_the_key(self):
        with self.assertRaises(ValueError) as caught:
            s.save("ai/a", KEY + "\n" + KEY)
        self.assertNotIn(KEY, str(caught.exception) + repr(caught.exception.args))


class BrokenStoreTests(unittest.TestCase):
    """凭据管理器用不了：当没有口令，不写任何文件。"""

    def broken(self, cred):
        with TemporaryDirectory() as folder, patch.dict(sys.modules, win32cred=cred), self.assertLogs(s.logger, logging.DEBUG) as logs:
            here = os.getcwd()
            os.chdir(folder)
            try:
                s.logger.debug("至少有一行")
                self.assertFalse(s.save("ai/a", KEY))
                self.assertIsNone(s.load("ai/a"))
                self.assertEqual("", s.last4("ai/a"))
                self.assertEqual([], os.listdir(folder))
            finally:
                os.chdir(here)
        self.assertNotIn(KEY, "\n".join(logs.output))

    def test_windows_refuses(self):
        self.broken(fake_cred(readable=False, writable=False))

    def test_saved_but_cannot_be_read_back(self):
        """存完读回来对一遍，对不上就算没存好，免得用户以为好了。"""
        self.broken(fake_cred(readable=False))

    def test_not_on_windows(self):
        self.broken(None)                           # import 会抛 ImportError


class RealStoreTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "只有 Windows 有凭据管理器")
    def test_real_round_trip(self):
        name = f"测试/{uuid4().hex}"
        self.addCleanup(s.delete, name)
        self.assertTrue(s.save(name, KEY))
        self.assertEqual(KEY, s.load(name))
        self.assertTrue(s.delete(name))
        self.assertIsNone(s.load(name))


if __name__ == "__main__":
    unittest.main()
