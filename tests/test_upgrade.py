"""1.0.8 用过的数据，换上新版还能接着用：设置坏了不盖掉、打得开，记录里坏了一行不耽误记新的。"""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.kibo import mounts
from src.kibo.records import RecordBook
from src.ui import ok_patches


class SettingsTests(unittest.TestCase):
    """configs 里的设置。框架自己读的话，别的编码当场打不开，写到一半的悄悄换成默认、把原来那份盖掉。"""
    MINE = {"风险": True, "整图地图": "新芽山谷"}
    DEFAULT = {"风险": False, "整图地图": "两图都跑", "贴地": True}

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory(prefix="带 空格 ")))
        self.path = self.folder / "KiboRouteTask.json"
        ok_patches.apply()
        self.addCleanup(ok_patches.bad_settings.clear)

    def open(self, raw):
        from ok.util.config import Config
        self.path.write_bytes(raw)
        return Config("KiboRouteTask", dict(self.DEFAULT), folder=str(self.folder))

    def test_saved_from_notepad_is_still_read(self):
        text = json.dumps(self.MINE, ensure_ascii=False)
        for coding in ("utf-8", "utf-8-sig", "utf-16"):
            with self.subTest(coding):
                self.assertEqual({**self.MINE, "贴地": True}, dict(self.open(text.encode(coding))))
        self.assertEqual(([self.path], []), (list(self.folder.iterdir()), ok_patches.bad_settings))

    def test_a_broken_one_is_kept_and_told(self):
        whole = json.dumps(self.MINE, ensure_ascii=False).encode()
        for raw in (whole[:-9], b"", b"\0" * 40, b"[]", b"5", b"\xff\xfe\xfd", whole.decode().encode("gbk")):
            with self.subTest(raw):
                ok_patches.bad_settings.clear()
                self.assertEqual(self.DEFAULT, dict(self.open(raw)))
                kept = [path for path in self.folder.iterdir() if path != self.path]
                self.assertEqual([raw], [path.read_bytes() for path in kept], "坏的那份原样留着")
                self.assertEqual(["KiboRouteTask"], ok_patches.bad_settings)
                self.assertEqual(self.DEFAULT, json.loads(self.path.read_text("utf-8")))
                kept[0].unlink()

    def test_no_file_yet_is_not_a_broken_one(self):
        from ok.util.config import Config
        self.assertEqual(self.DEFAULT, dict(Config("KiboRouteTask", dict(self.DEFAULT), folder=str(self.folder))))
        self.assertEqual([], ok_patches.bad_settings)


class DataTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def test_one_bad_line_does_not_stop_new_finds(self):
        """1.0.8 是接在文件后面写的，写到一半断电会留下半行。以后每发现一只都记不上，跑图也跟着断。"""
        path = self.folder / "kibo_records.jsonl"
        half = b'{"time_bj": "2026-12-20 10:00:00", "region": "xy'
        path.write_bytes(b'{"time_bj": "2026-12-19 10:00:00", "region": "xysg", "x": 1.0, "y": 2.0, "route": null, "source": "map_minimap"}\n' + half)
        with self.assertLogs("src.kibo.records", "WARNING"):
            self.assertIsNotNone(RecordBook(path).add("fls", 5, 10, None, "test", now=1800000000))
            self.assertEqual(["xysg", "fls"], [one.region for one in RecordBook(path).all()])
        self.assertIn(half, path.read_bytes().split(b"\n"))

    def test_a_read_only_book_still_takes_new_finds(self):
        """从备份、光盘里拷回来的文件常带着「只读」。以前发现了记不上，那一段路也跟着跳过。"""
        path = self.folder / "kibo_records.jsonl"
        self.assertIsNotNone(RecordBook(path).add("xysg", 5, 10, None, "test", now=1800000000))
        path.chmod(0o444)
        self.assertIsNotNone(RecordBook(path).add("fls", 5, 10, None, "test", now=1800000000))
        self.assertEqual(["xysg", "fls"], [one.region for one in RecordBook(path).all()])

    def test_broken_mount_numbers_are_measured_again(self):
        """坐骑量过的数坏了，不能每次开跑都断在这里：收到一边，重新量。"""
        path = self.folder / "params.json"
        for raw in (b'{"\xe4\xb8\x8a": {"', b"", b"\0" * 30, b"[]", '{"上": {}}'.encode("gbk")):
            with self.subTest(raw):
                path.write_bytes(raw)
                with self.assertLogs("src.kibo.mounts", "WARNING"):
                    self.assertEqual({}, mounts.read_params(self.folder))
                kept = list(self.folder.iterdir())
                self.assertEqual([raw], [one.read_bytes() for one in kept])
                kept[0].unlink()


if __name__ == "__main__":
    unittest.main()
