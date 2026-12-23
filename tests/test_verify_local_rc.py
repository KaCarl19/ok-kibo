import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from tools.verify_local_rc import verify


class CandidateTests(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.files = {}
        for name in ("main.py", "runtime/pythonw.exe", "ok/__init__.py",
                     "pyappify/__init__.py", "src/config.py"):
            path = self.root/name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'version = "1.2.3"' if name == "src/config.py" else b"abc")
            self.files[name] = path
        self.items = {k:v.read_bytes() for k,v in self.files.items()}
        self.items["候选版说明.txt"] = b"1.2.3"
        self.items["ok-kibo.cmd"] = br'''@echo off
setlocal
set "PYAPPIFY_APP_VERSION=1.2.3"
cd /d "%~dp0"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
start "" "%~dp0runtime\pythonw.exe" "%~dp0main.py"

'''

    def check(self):
        archive = self.root/"rc.zip"
        with ZipFile(archive, "w") as z:
            for k,v in self.items.items():
                z.writestr("ok-kibo-1.2.3/"+k, v)
        return verify(archive, self.files, "1.2.3", hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_exact(self):
        self.assertEqual(self.check(), 7)

    def test_extra_or_collision(self):
        for extra in ("MAIN.py", "user_data/frame.jpg", "../outside", "src/config.py:stream"):
            with self.subTest(extra=extra):
                self.items[extra] = b"abc"
                self.assertRaises(ValueError, self.check)
                del self.items[extra]

    def test_missing(self):
        del self.items["main.py"]
        self.assertRaises(ValueError, self.check)

    def test_equal_length_different_content(self):
        self.items["main.py"] = b"xyz"
        self.assertRaises(ValueError, self.check)

    def test_wrong_launcher_version(self):
        self.items["ok-kibo.cmd"] = self.items["ok-kibo.cmd"].replace(b"1.2.3", b"1.2.2")
        self.assertRaises(ValueError, self.check)
