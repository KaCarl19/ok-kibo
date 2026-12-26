"""从「ok-kibo」图标打开的，也查得到新版：启动器没告诉软件自己是几版，就去看它那个 exe。"""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pyappify
from pyappify import launcher

from src.kibo import launcher_version

ROOT = Path(__file__).resolve().parents[1]


def says(ms, ls):
    return patch.object(launcher_version, "GetFileVersionInfo", lambda path, what: {"FileVersionMS": ms, "FileVersionLS": ls})


class LauncherVersionTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("pyappify_version", None), ("pyappify_executable", sys.executable), ("pyappify_upgradeable", False),
                            ("update_to_version", pyappify.update_to_version)):
            self.enterContext(patch.object(pyappify, name, value))
        self.enterContext(patch.object(launcher_version, "by_icon", False))

    def test_a_real_exe_is_read(self):
        """这台电脑上跑着的 python.exe，版本号和它自己说的一样。"""
        launcher_version.fill()
        self.assertEqual("%d.%d" % sys.version_info[:2], ".".join(pyappify.pyappify_version.split(".")[:2]))

    def test_the_icon_can_look_for_a_new_version(self):
        """真的 pyappify：没补以前当场报错，补了就去问启动器。"""
        asked = []
        with patch.object(launcher, "_run_launcher_api", lambda what, **more: asked.append(what) or [{"version": "v9.9.9"}]):
            with self.assertRaisesRegex(RuntimeError, "pyappify_version: None"):
                pyappify.get_version_list()
            with says(1 << 16 | 2, 9 << 16):
                launcher_version.fill()
            self.assertEqual("1.2.9", pyappify.pyappify_version)
            self.assertEqual([{"version": "v9.9.9"}], pyappify.get_version_list())
        self.assertEqual("--get-version-list", asked[0][0])
        self.assertFalse(pyappify.pyappify_upgradeable, "不许因此去换启动器自己")

    def test_the_launcher_already_open_is_left_alone(self):
        """2026-12-10 启动器自己开着，收到「换成这一版」先把软件结束掉，又说还在运行，没换成。开着的、看不出来的，都只告诉他怎么换。"""
        exe = sys.executable
        open_ = lambda name, path, parent=1: SimpleNamespace(info={"name": name, "exe": path, "ppid": parent})
        for running, want in (([], False), ([open_(os.path.basename(exe), exe.upper())], True), ([open_(os.path.basename(exe), r"D:\别处\python.exe")], False),
                              ([open_(os.path.basename(exe), None)], True), ([open_("别的.exe", exe)], False),
                              ([open_(os.path.basename(exe), exe, os.getpid())], False)):             # 查新版自己起的那个还没退，不是他开着的
            with self.subTest(running=[one.info for one in running]), patch.object(launcher_version, "by_icon", True), \
                    patch.object(launcher_version.psutil, "process_iter", lambda what: iter(running)):
                self.assertEqual(want, launcher_version.reopen_first())
        with patch.object(launcher_version, "by_icon", True), patch.object(launcher_version.psutil, "process_iter", side_effect=OSError), \
                self.assertLogs(launcher_version.logger, "WARNING"):
            self.assertTrue(launcher_version.reopen_first())

    def test_the_icon_asks_only_when_it_may(self):
        asked = []
        self.enterContext(patch.object(launcher_version, "_launcher_open", lambda: False))
        self.enterContext(patch.object(launcher_version, "SWITCH", False))
        with patch.object(launcher, "_run_launcher_api", lambda what, **more: asked.append(what) or {"updated": True}):
            pyappify.pyappify_version = "1.2.9"
            launcher_version.fill()
            self.assertFalse(launcher_version.reopen_first(), "从启动器打开的照旧")
            pyappify.update_to_version("v9.9.9")
            self.assertEqual(1, len(asked))
            pyappify.pyappify_version = None
            with says(1 << 16 | 2, 9 << 16):
                launcher_version.fill()
            self.assertTrue(launcher_version.reopen_first())
            with self.assertRaisesRegex(RuntimeError, "ok-kibo 启动器"):
                pyappify.update_to_version("v9.9.9", exit_event=None, language="zh_CN")
            self.assertEqual(1, len(asked))
            with patch.object(launcher_version, "SWITCH", True):
                self.assertFalse(launcher_version.reopen_first())
                pyappify.update_to_version("v9.9.9")
            self.assertEqual(2, len(asked))

    def test_what_the_launcher_said_stands(self):
        pyappify.pyappify_version = "1.2.5"
        with says(1 << 16 | 2, 9 << 16):
            launcher_version.fill()
        self.assertEqual("1.2.5", pyappify.pyappify_version)

    def test_too_old_to_ask_is_left_alone(self):
        for ms, ls, want in ((1 << 16 | 2, 1 << 16, None), (0, 0, None), (1 << 16 | 2, 2 << 16, "1.2.2")):
            with self.subTest(want=want, ls=ls), says(ms, ls):
                pyappify.pyappify_version = None
                launcher_version.fill()
                self.assertEqual(want, pyappify.pyappify_version)

    def test_no_launcher_changes_nothing(self):
        """便携版、开发环境没有启动器。"""
        pyappify.pyappify_executable = None
        with patch.object(launcher_version, "GetFileVersionInfo", side_effect=AssertionError("不该去读")):
            launcher_version.fill()
        self.assertIsNone(pyappify.pyappify_version)

    def test_unreadable_never_stops_the_app(self):
        with TemporaryDirectory() as folder:
            plain = Path(folder, "ok-kibo.exe")
            plain.write_bytes(b"MZ")
            for exe in (str(plain), os.path.join(folder, "没有.exe")):
                pyappify.pyappify_executable = exe
                with self.subTest(exe=Path(exe).name), self.assertLogs(launcher_version.logger, "WARNING") as said:
                    launcher_version.fill()
                self.assertEqual(1, len(said.output))
                self.assertIsNone(pyappify.pyappify_version)

    def test_main_fills_it_before_the_window_looks(self):
        text = (ROOT / "main.py").read_text("utf-8")
        self.assertLess(text.index("import ok\n"), text.index("launcher_version.fill()"))
        self.assertLess(text.index("launcher_version.fill()"), text.index("mirror.arm()"))


if __name__ == "__main__":
    unittest.main()
