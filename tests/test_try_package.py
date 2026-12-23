"""「像新用户那样打开」那一步：该拦的拦得住，环境够干净。真的打开一遍在发布流程里做，这里只测判断。"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools import try_package

GOOD = {"modules": 237, "failed": {}, "outside": {}, "data": "fits", "data_why": "", "version": "v1.1.0", "title": "ok-kibo v1.1.0 China",
        "app_json": "v1.1.0", "pages": {"simple": ["home"], "advanced": ["home", "hunt"]}, "errors": []}


class TryPackageTests(unittest.TestCase):
    def test_a_good_package_has_no_problems(self):
        self.assertEqual([], try_package.problems(GOOD, "v1.1.0"))

    def test_each_fault_is_caught(self):
        faults = [dict(failed={"src.kibo.goto": "ModuleNotFoundError: x"}), dict(modules=3), dict(outside={"cv2": r"C:\Python\cv2.pyd"}), dict(data="none"),
                  dict(version="dev"), dict(title="ok-kibo dev"), dict(app_json="v1.0.8"), dict(pages={"simple": ["home"]}), dict(errors=["Traceback …"])]
        for fault in faults:
            with self.subTest(fault=fault):
                self.assertEqual(1, len(try_package.problems({**GOOD, **fault}, "v1.1.0")))
        self.assertIn("半路停了", try_package.problems({"crash": "Traceback …"}, "v1.1.0")[0])

    def test_the_packaged_python_sees_nothing_of_this_machine(self):
        env = try_package.clean({"PATH": r"C:\Python312;C:\tools", "PYTHONPATH": "src", "PYTHONHOME": "x", "pythonLocation": "y", "VIRTUAL_ENV": "z",
                                 "PYAPPIFY_APP_VERSION": "v9", "SystemRoot": r"C:\Windows", "APPDATA": "real"}, "scratch")
        self.assertEqual(r"C:\Windows\System32;C:\Windows", env["PATH"])
        self.assertFalse([k for k in env if k.upper().startswith(("PYTHON", "VIRTUAL", "PYAPPIFY"))])
        self.assertEqual(str(Path("scratch", "APPDATA")), env["APPDATA"])

    def test_exactly_one_app(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertRaises(SystemExit, try_package.app_folder, folder)
            for name in ("ok-kibo", "ok-kibo-beta"):
                Path(folder, "data/apps", name, "python").mkdir(parents=True)
                Path(folder, "data/apps", name, "python/python.exe").touch()
                if name == "ok-kibo":
                    self.assertEqual(Path(folder, "data/apps/ok-kibo"), try_package.app_folder(folder))
            self.assertRaises(SystemExit, try_package.app_folder, folder)

    @unittest.skipUnless(os.name == "nt", "拦的是 Windows 上的事")
    def test_the_fence_holds(self):
        code = """if 1:
            import os, socket, subprocess, sys, winreg
            from tools.try_package import NOT_NOW, fence
            fence(sys.argv[1], sys.argv[1])
            open(os.path.join(sys.argv[1], "ok.txt"), "w").close()
            tries = [lambda: subprocess.run(["cmd", "/c", "ver"]), lambda: socket.create_connection(("127.0.0.1", 9), 1), lambda: os.startfile("x"),
                     lambda: winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Software\\\\ok-kibo-try"), lambda: open(sys.argv[1] + "-out.txt", "w")]
            for one in tries:
                try:
                    one()
                except PermissionError as error:
                    assert NOT_NOW in str(error), error
                else:
                    raise SystemExit("没拦住")
            """
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, "-X", "utf8", "-B", "-c", code, folder], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
                                  encoding="utf-8", creationflags=0x08000000)
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            self.assertTrue(Path(folder, "ok.txt").is_file())


if __name__ == "__main__":
    unittest.main()
