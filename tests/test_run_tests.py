"""tools/run_tests.py：一份测试一个进程、几份同时跑。拿几份编的测试跑真的。"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "run_tests.py"
GOOD = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): pass\n"
BAD = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): self.fail('就是这里不对')\n"
SHAKY = ("import unittest\nfrom pathlib import Path\nclass T(unittest.TestCase):\n    def test_a(self):\n        first = not Path('来过').exists(); Path('来过').touch()\n"
         "        self.assertFalse(first, '头一次总不过')\n")
STUCK = "import time, unittest\nclass T(unittest.TestCase):\n    def test_a(self): time.sleep(60)\n"
ALONE = "import os, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertNotIn('TAKEN', os.environ); os.environ['TAKEN'] = '1'\n"


class RunTests(unittest.TestCase):
    def run_all(self, *options, **files):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / "tests").mkdir()
        for name, text in files.items():
            (Path(folder.name) / "tests" / f"test_{name}.py").write_text(text, encoding="utf-8")
        done = subprocess.run([sys.executable, "-X", "utf8", str(TOOL), "--root", folder.name, *options], capture_output=True, timeout=120, creationflags=0x08000000)
        return done.returncode, done.stdout.decode("utf-8", "replace")

    def test_all_good(self):
        code, said = self.run_all(one=GOOD, two=GOOD, helper="X = 1\n")
        self.assertEqual(0, code, said)
        self.assertIn("一共 3 份 4 条，都过了", said)

    def test_a_failure_is_shown_and_fails_the_whole(self):
        code, said = self.run_all(one=GOOD, two=BAD)
        self.assertEqual(1, code)
        self.assertIn("没过的 1 份：test_two", said)
        self.assertIn("就是这里不对", said)

    def test_only_passing_the_second_time_is_told_apart(self):
        """电脑忙的时候有几条计时的会偶尔不过。--retry 单独再跑一次，过了算过，可要说出来。"""
        code, said = self.run_all("--retry", one=SHAKY, two=GOOD)
        self.assertEqual(0, code, said)
        self.assertIn("第二次才过的 1 份：test_one", said)
        self.assertEqual(1, self.run_all(one=SHAKY)[0])
        self.assertEqual(1, self.run_all("--retry", one=BAD)[0])

    def test_one_that_never_ends_is_stopped(self):
        code, said = self.run_all("--seconds", "3", one=STUCK, two=GOOD)
        self.assertEqual(1, code)
        self.assertIn("没跑完", said)

    def test_every_file_has_its_own_process(self):
        self.assertEqual(0, self.run_all("--many", "1", one=ALONE, two=ALONE)[0])

    def test_nothing_to_run_is_not_a_pass(self):
        self.assertEqual(1, self.run_all()[0])

    def test_only_the_named_files(self):
        code, said = self.run_all("--only", "test_o*.py", one=GOOD, two=BAD)
        self.assertEqual(0, code, said)
        self.assertIn("一共 1 份 2 条", said)


if __name__ == "__main__":
    unittest.main()
