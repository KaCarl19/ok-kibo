"""签过的清单一直核到落盘。同一份代码不运行。"""
import json
import unittest
from unittest.mock import patch

from src.kibo import modules as m, module_sign as sign
from tests import test_modules as base
from tests.module_catalogue import INDEX, row, setup, signed


class Lists(unittest.TestCase):
    swap = base.Modules.swap

    def setUp(self):
        base.Modules.setUp(self)
        setup(self)
        self.blob = base.archive()
        self.one = row(self.blob)

    def test_envelope_and_signature_before_body(self):
        raw = signed(self, self.one)
        clean = json.loads(raw)
        sign.keep(raw)
        for field, value in (("key", "k2"), ("format", True), ("key", "k9"), ("body", "!!!"),
                             ("sig", "AA=="), ("sig", ("B" if clean["sig"][0] == "A" else "A") + clean["sig"][1:]),
                             ("body", clean["body"][:-4]+"QUJD")):
            with self.subTest(field=field), self.assertRaises(sign.Bad):
                sign.keep(m.encode(dict(clean, **{field: value})))
        for bad in (b"x"*262145, b"[]", b"{}", b'{"key":"a","key":"b"}', raw + b" " * 262144):
            with self.assertRaises(sign.Bad):
                sign.keep(bad)
        with patch.dict(sign.KEYS, k1="ab"*32), self.assertRaises(sign.Bad):
            sign.open_list(raw, 0, "")
        self.assertEqual((self.root/"list.json").read_bytes(), raw)

    def test_monotone_even_after_restart_and_same_number_other_bytes(self):
        raw = signed(self, self.one, serial=10)
        sign.keep(raw)
        sign.keep(raw)
        for bad in (signed(self, serial=9), signed(self, serial=10), raw+b" "):
            with self.assertRaises(sign.Old):
                sign.keep(bad)
        for bad in (True, -1, "11", 1.25):
            with self.assertRaises(sign.Bad):
                sign.keep(signed(self, serial=bad))
        with self.assertRaisesRegex(sign.Bad, "软件太旧"):
            sign.keep(signed(self, serial=20, schema=2))
        with patch.object(sign, "FLOOR", 11), self.assertRaises(sign.Old):
            sign.open_list(raw, 0, "")
        self.assertEqual(sign.kept()["serial"], 10)
        (self.root/"list.json").write_bytes(signed(self, serial=9))
        with self.assertRaises(sign.Bad):
            sign.kept()
        with self.assertRaises(sign.Old):
            sign.keep(signed(self, serial=8))

    def test_skip_unusable_rows_and_choose_highest_fit(self):
        future = dict(self.one, min_app="1.11.0", version="3.0.0")
        good = dict(self.one, version="2.0.0")
        raw = signed(self, self.one, future, good, {}, dict(good, name="other"), opens=["not-allowed"])
        self.assertEqual(m.look(lambda *_: raw)[0]["version"], "2.0.0")
        self.assertEqual(m.catalogue()["daily"]["later"]["min_app"], "1.11.0")
        m.look(lambda *_: signed(self, future))
        with self.assertRaises(m.Unfit):
            m.get(lambda *_: self.fail("不合用的不能下载"), "daily")
        self.assertFalse((self.root/"_downloads").exists())

    def test_no_url_or_no_keys_and_no_unsigned_installs(self):
        for url, key in (("", "ab"*32), (INDEX, ""), (INDEX, "bad")):
            with patch.object(m, "INDEX_URL", url), patch.dict(sign.KEYS, k1=key):
                with self.assertRaises(m.Trouble):
                    m.look(lambda *_: self.fail("没有地址或公钥不能请求"))
        path = self.tmp/m._identity("daily", "1.0.0")
        path.write_bytes(self.blob)
        with self.assertRaises(m.Trouble):
            m.install(path)
        self.assertFalse(self.root.exists())

    def test_package_must_match_the_row_in_full(self):
        for change in [dict(name="battle"), dict(version="2.0.0"), dict(min_app="1.1.0"),
                       dict(API=2), dict(needs={"test@1": "1.0.0"}), dict(sha256="a"*64),
                       dict(size=len(self.blob)+1)]:
            item = dict(self.one, **change)
            with self.subTest(change=change), self.assertRaises(m.Trouble):
                m.look(lambda *_: signed(self, item))
                m.get(lambda *_: self.blob, item["name"])
        for path in ("../bad", "models/../a.bin", "models/aux.bin", "C:/foo", "models/a.bin:other"):
            blob = base.archive(extra={path: b"no"})
            m.look(lambda *_: signed(self, row(blob)))
            with self.assertRaises(m.Trouble):
                m.get(lambda *_: blob, "daily")
        self.assertFalse((self.root/"state.json").exists())

    def test_revocation_between_download_and_install(self):
        m.look(lambda *_: signed(self, self.one))
        path = m.get(lambda *_: self.blob, "daily")
        sign.keep(signed(self, self.one, revoked=[dict(name="daily", version="1.0.0", why="坏了。")]))
        with self.assertRaises(m.Trouble):
            m.install(path)
        self.assertFalse(m.state("daily")["current"])

    def test_revoke_current_or_previous_and_refuse_when_none_left(self):
        m.install(self.get("1.0.0"))
        m.install(self.get("2.0.0"))
        first = dict(name="daily", version="1.0.0", why="有错。")
        second = dict(first, version="2.0.0")
        sign.keep(signed(self, revoked=[first]))
        with self.assertRaises(m.Trouble):
            m.rollback("daily")
        self.assertFalse(m.inspect("daily")["previous"])
        sign.keep(signed(self, revoked=[second]))
        self.assertEqual(m.inspect("daily")["failed"], "2.0.0")
        sign.keep(signed(self, revoked=[first, second]))
        self.assertEqual(m.inspect("daily")["disabled"], first["why"])
        with patch.object(m, "_Sources") as sources, self.assertRaisesRegex(m.Trouble, "撤回"):
            m.load("daily")
        sources.assert_not_called()

    def test_uninstall_removes_only_pack_files(self):
        m.install(self.get("1.0.0"))
        inside = self.root/"daily/1.0.0/notes.txt"
        beside = self.root/"daily/5.0.0/my.txt"
        beside.parent.mkdir()
        for path in (inside, beside):
            path.write_bytes(b"keep")
        m.uninstall("daily")
        self.assertFalse((inside.parent/"module.json").exists())
        for path in (inside, beside):
            self.assertEqual(path.read_bytes(), b"keep")

    def get(self, version):
        data = base.archive(version, base.CODE+"\nraise RuntimeError('不得运行')")
        m.look(lambda *_: signed(self, row(data, version)))
        return m.get(lambda *_: data, "daily")

    def test_static_recovery_previous_data_and_uninstall(self):
        with patch.object(m, "load", side_effect=AssertionError), patch.object(m, "_Sources", side_effect=AssertionError):
            for ver in ("1.0.0", "2.0.0", "3.0.0"):
                m.install(self.get(ver))
            notes = self.root/"daily"/"notes.txt"
            notes.write_bytes(b"keep")
            (self.root/"daily/3.0.0/models/test.bin").write_bytes(b"BAD")
            got = m.inspect("daily")
            self.assertEqual((got["version"], got["failed"]), ("2.0.0", "3.0.0"))
            self.assertTrue(got["installed_at"] and got["size"])
            self.assertEqual(m.state("daily")["current"], "2.0.0")
            m.install(self.get("4.0.0"))
            m.rollback("daily")
            self.assertEqual(m.inspect("daily")["version"], "2.0.0")
            m.uninstall("daily")
            self.assertFalse(m.state("daily")["current"])
            self.assertFalse((self.root/"daily/2.0.0").exists())
            self.assertEqual(notes.read_bytes(), b"keep")
            (self.root/"state.json").unlink()
            self.assertFalse(m.state("daily")["current"])

    def test_interrupt_download_and_switch(self):
        m.install(self.get("1.0.0"))
        data = base.archive("2.0.0")
        m.look(lambda *_: signed(self, row(data, "2.0.0")))
        with self.assertRaises(m.Trouble):
            m.get(lambda *_: data[:-2], "daily")
        path = m.get(lambda *_: data, "daily")
        for point in ("写完文件", "文件落盘", "整版就位", "切换state.bak"):
            def cut(label):
                if label == point:
                    raise base.Cut()
            with patch.object(m, "_checkpoint", cut), self.assertRaises(base.Cut):
                m.install(path)
            self.assertEqual(m.inspect("daily")["version"], "1.0.0")
        with self.assertRaises(m.Trouble):
            m.install(path, stop=lambda: True)
        self.assertEqual(m.inspect("daily")["version"], "1.0.0")

    def test_task_starts_during_extraction(self):
        m.install(self.get("1.0.0"))
        path = self.get("2.0.0")
        with patch.object(m, "_put", wraps=m._put) as writes, self.assertRaises(m.Trouble):
            m.install(path, stop=lambda: bool(writes.call_count))
        self.assertEqual(writes.call_count, 1)
        self.assertEqual(m.inspect("daily")["version"], "1.0.0")
