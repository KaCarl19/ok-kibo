"""解开日志包：图后面接着的东西一样不少；名字想写到别处去的一律不要。"""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from tools import open_pack

PICTURE = b"\x89PNG\r\n\x1a\n" + bytes(200)


class OpenPackTests(unittest.TestCase):
    def setUp(self):
        self.box = Path(self.enterContext(TemporaryDirectory()))
        self.path, self.to = self.box / "收到的.png", self.box / "里面" / "解开"

    def make(self, **files):
        with zipfile.ZipFile(self.box / "x", "w") as pack:
            for name, data in files.items():
                pack.writestr(zipfile.ZipInfo(name), data)
        self.path.write_bytes(PICTURE + (self.box / "x").read_bytes())
        (self.box / "x").unlink()

    def files(self):
        return {path.relative_to(self.box).as_posix() for path in self.box.rglob("*") if path.is_file()}

    def test_everything_comes_out(self):
        self.make(**{"logs/a.log": "记录", "界面/kibo_layout.json": "{}"})
        self.assertEqual((2, [], []), open_pack.unpack(self.path, self.to))
        self.assertEqual({"收到的.png", "里面/解开/logs/a.log", "里面/解开/界面/kibo_layout.json"}, self.files())
        self.assertEqual("记录", (self.to / "logs/a.log").read_text("utf-8"))

    def test_names_that_point_elsewhere_are_refused(self):
        bad = ["../a", "logs/../../b", "/c", "//host/d", "C:/e", "C:f", "logs/.. /g", "logs/a.log:h", "..\\i", "\\j"]
        self.make(**{name: "坏" for name in bad}, **{"logs/a..b.log": "好"})
        done, refused, failed = open_pack.unpack(self.path, self.to)
        self.assertEqual((1, len(bad), []), (done, len(refused), failed))
        self.assertEqual({"收到的.png", "里面/解开/logs/a..b.log"}, self.files())

    def test_a_screenshot_of_it_says_what_is_wrong(self):
        """对方发的是截图、没勾原图的，后面什么都没有。"""
        self.path.write_bytes(PICTURE)
        self.assertIn("原图", self.run_it())

    def test_too_big_inside_is_not_unpacked(self):
        """有人故意塞一个极好压的，能把硬盘写满。先看一共多大，太大的一个都不解。"""
        with zipfile.ZipFile(self.box / "x", "w", zipfile.ZIP_DEFLATED) as pack:
            pack.writestr("logs/a.log", "记录")
            pack.writestr("logs/b.log", bytes(3_000_000))
        self.path.write_bytes(PICTURE + (self.box / "x").read_bytes())
        (self.box / "x").unlink()
        with patch.object(open_pack, "MOST", 2_000_000), self.assertRaises(open_pack.TooBig):
            open_pack.unpack(self.path, self.to)
        self.assertEqual({"收到的.png"}, self.files())
        self.assertEqual((2, [], []), open_pack.unpack(self.path, self.to))

    def test_one_that_fails_does_not_stop_the_rest(self):
        self.make(**{"link": "先占了名字", "link/z": "解不出来", "logs/a.log": "记录"})
        done, refused, failed = open_pack.unpack(self.path, self.to)
        self.assertEqual((2, [], ["link/z"]), (done, refused, [name for name, _why in failed]))
        self.assertEqual("记录", (self.to / "logs/a.log").read_text("utf-8"))
        self.assertIn("link/z", self.run_it())

    def test_a_wrong_path_is_said_plainly(self):
        self.path = self.box / "没有这张.png"
        self.assertIn("打不开这张图", self.run_it())

    def run_it(self) -> str:
        done = subprocess.run([sys.executable, "-X", "utf8", open_pack.__file__, str(self.path), str(self.to)], capture_output=True, text=True, encoding="utf-8",
                              creationflags=0x08000000)
        self.assertEqual(1, done.returncode)
        self.assertNotIn("Traceback", done.stderr)
        return done.stdout


if __name__ == "__main__":
    unittest.main()
