"""界面测试用的那份源码副本：留着反复用，只拷变了的；上一个测试写的东西带不过来；正在实飞的时候不新拷、不收。"""
import _winapi
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests import _sandbox

REPO = Path(__file__).resolve().parents[1]
HIDDEN = 0x08000000
PARTS = {"src": shutil.ignore_patterns("*.pyc"), "apmap": shutil.ignore_patterns("data", "config.json")}


class Trial(unittest.TestCase):
    """拿几个小文件当源码。"""

    def setUp(self):
        self.enterContext(patch.object(_sandbox, "_held", []))            # 和别的界面测试一起跑时，这个进程自己那一份也锁在里面，不能一起放掉
        spare = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(spare.cleanup)
        self.addCleanup(self.leave)
        self.root, self.repo = Path(spare.name) / "临时", Path(spare.name) / "源码"
        self.root.mkdir()
        for name in ("src/a.py", "src/ui/b.py", "apmap/c.py", "apmap/data/私人.json", "apmap/config.json", "tests/d.py"):
            self.write(self.repo / name, "x = 1\n")

    @staticmethod
    def write(path, words):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(words, "utf-8")

    def take(self):
        """用一份，返回 (在哪, 拷了哪几个文件)。"""
        copied, real = [], shutil.copy2

        def copy(one, other):
            copied.append(Path(one).name)
            return real(one, other)
        with patch.object(shutil, "copy2", copy):
            box = _sandbox.take(self.repo, PARTS, self.root)
        return box, sorted(copied)

    def leave(self):
        """当作用着它的那个进程没了。"""
        while _sandbox._held:
            _sandbox._held.pop().close()

    def inside(self, box):
        return sorted(one.relative_to(box).as_posix() for one in box.rglob("*") if one.is_file() and one.name not in (_sandbox.LOCK, _sandbox.FROM))


class KeptTests(Trial):
    def test_only_what_changed_is_copied(self):
        box, copied = self.take()
        self.assertEqual(["a.py", "b.py", "c.py"], copied)
        self.assertEqual(["apmap/c.py", "src/a.py", "src/ui/b.py"], self.inside(box), "个人数据、用不着的一样都不拷")
        self.leave()
        self.assertEqual((box, []), self.take(), "什么都没变就一个文件也不动")
        self.leave()
        self.write(self.repo / "src/a.py", "x = 2\n")
        os.utime(self.repo / "src/a.py", (1, 1))
        self.write(self.repo / "src/new.py", "x = 3\n")
        (self.repo / "src/ui/b.py").unlink()
        self.assertEqual((box, ["a.py", "new.py"]), self.take())
        self.assertEqual(["apmap/c.py", "src/a.py", "src/new.py"], self.inside(box), "源码里删掉的，这边也没了")
        self.assertEqual("x = 2\n", (box / "src/a.py").read_text("utf-8"))

    def test_nothing_is_left_from_the_last_run(self):
        """设置、记录、日志，还有写进源码文件夹里的，都不能带给下一个测试。"""
        box, _copied = self.take()
        clean = self.inside(box)
        for name in ("configs/kibo_ui.json", "user_data/一趟/run.json", "logs/ok.log", "screens-1.json", "apmap/data/进度.json", "apmap/config.json", "src/生成的.txt"):
            self.write(box / name, "上一个测试写的")
        self.write(box / "src/a.py", "被改过的，长短也不一样\n")
        self.leave()
        again, copied = self.take()
        self.assertEqual((box, ["a.py"], clean), (again, copied, self.inside(again)))
        self.assertFalse((box / "apmap/data").exists() or (box / "configs").exists(), "空文件夹也不留")

    def test_what_a_link_points_at_is_not_ours(self):
        """上一个测试在里面留了联接点：去掉的是它自己，它指着的真东西一样都不能动。"""
        real = self.repo.with_name("真的")
        for name, want in (("src/link", []), ("src/ui", ["b.py"]), ("src", ["a.py", "b.py"]), ("configs/link", []), ("link", [])):       # 第二、三个：源码里本来就有的文件夹被换成了联接点
            with self.subTest(name):
                box, _copied = self.take()
                self.write(real / "存档.json", "主人的")
                if (box / name).exists():
                    shutil.rmtree(box / name)
                (box / name).parent.mkdir(exist_ok=True)
                _winapi.CreateJunction(str(real), str(box / name))
                self.leave()
                again, copied = self.take()
                self.assertEqual([("存档.json", "主人的")], [(one.name, one.read_text("utf-8")) for one in real.iterdir()])
                self.assertEqual((box, want, ["apmap/c.py", "src/a.py", "src/ui/b.py"]), (again, copied, self.inside(again)))
                self.leave()

    def test_nowhere_to_put_it(self):
        """临时文件夹写不进去：说清楚就停，不能一份接一份试下去。"""
        self.write(self.root.with_name("不是文件夹"), "")
        self.root = self.root.with_name("不是文件夹")
        with self.assertRaises(SystemExit) as caught:
            self.take()
        self.assertIn("建不了测试用的副本", str(caught.exception))

    def test_two_at_once_each_have_their_own(self):
        one, _copied = self.take()
        self.write(one / "configs/kibo_ui.json", "正用着")
        two, _copied = self.take()
        self.assertNotEqual(one, two)
        self.assertEqual("正用着", (one / "configs/kibo_ui.json").read_text("utf-8"))
        self.leave()
        self.assertEqual(one, self.take()[0], "前一份空出来了，先用它，不越留越多")

    def test_another_copy_of_the_source_has_its_own(self):
        one, _copied = self.take()
        self.leave()
        self.repo = self.repo.rename(self.repo.with_name("另一份源码"))
        self.assertNotEqual(one, self.take()[0])

    def test_killed_half_way_it_can_be_used_again(self):
        words = f"from pathlib import Path; from tests import _sandbox, test_sandbox as t; print(_sandbox.take(Path({str(self.repo)!r}), t.PARTS, Path({str(self.root)!r})), flush=True); input()"
        python = getattr(sys, "_base_executable", None) or sys.executable              # 虚拟环境里那个只是个壳，关了它，里头真的那个还要一会儿才没
        with subprocess.Popen([python, "-X", "utf8", "-c", words], cwd=REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=HIDDEN) as other:
            box = Path(other.stdout.readline().decode("utf-8").strip())
            self.assertNotEqual(box, self.take()[0], "别的进程正用着")
            self.leave()
            other.kill()
        self.assertEqual(box, self.take()[0])


    def test_something_still_open_in_there(self):
        """上一个测试开的程序还没退，占着里面的文件：换一份用，不报错。"""
        box, _copied = self.take()
        self.write(box / "user_data/run.json", "")
        self.leave()
        with open(box / "user_data/run.json", "ab"), patch.object(_sandbox, "WAITS", ()):
            other, copied = self.take()
        self.assertEqual((True, ["a.py", "b.py", "c.py"]), (other != box, copied))

    def test_open_only_for_a_moment(self):
        """杀毒软件正看着刚写的文件、源码正存到一半：等一等就好，别为它新拷一份。"""
        box, _copied = self.take()
        self.write(box / "user_data/run.json", "")
        self.leave()
        held, waited = open(box / "user_data/run.json", "ab"), []
        with patch.object(_sandbox.time, "sleep", lambda seconds: (waited.append(seconds), held.close())):
            self.assertEqual((box, []), self.take())
        self.assertEqual(1, len(waited))

    def test_borrowed_by_a_child(self):
        """测试自己开的子进程借用同一份，手里没有锁。它的父进程被单独关掉以后，它还在写：别人来了要换一份，它的东西一样都不动。"""
        box, _copied = self.take()
        self.write(box / "configs/kibo_ui.json", "子进程的")
        python = getattr(sys, "_base_executable", None) or sys.executable
        with subprocess.Popen([python, "-X", "utf8", "-c", "from tests import _floating_env as env; print(env.BOX, flush=True); input()"], cwd=REPO, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=HIDDEN, env={**os.environ, "KIBO_SANDBOX": str(box)}) as child:
            self.assertEqual(str(box), child.stdout.readline().decode("utf-8").strip())
            self.leave()
            with patch.object(_sandbox, "WAITS", ()):
                self.assertNotEqual(box, self.take()[0])
            self.assertEqual("子进程的", (box / "configs/kibo_ui.json").read_text("utf-8"))
            child.kill()

    def test_folders_that_changed_their_case_or_kind(self):
        """文件夹只改了大小写、换成了同名的文件、文件换成了同名的文件夹：副本都得跟上，不然导入时说没有这个模块。"""
        self.write(self.repo / "src/one/x.py", "")
        self.write(self.repo / "src/two", "")
        box, _copied = self.take()
        self.leave()
        (self.repo / "src/ui").rename(self.repo / "src/UI")
        (self.repo / "src/one/x.py").unlink()
        (self.repo / "src/one").rmdir()
        self.write(self.repo / "src/one", "")
        (self.repo / "src/two").unlink()
        self.write(self.repo / "src/two/y.py", "")
        self.assertEqual(box, self.take()[0])
        self.assertEqual(["UI", "a.py", "one", "two"], sorted(os.listdir(box / "src")))
        self.assertEqual(["apmap/c.py", "src/UI/b.py", "src/a.py", "src/one", "src/two/y.py"], self.inside(box))
        self.leave()
        self.assertEqual((box, []), self.take(), "改过一次就对了，不会每次都重来")


class SweepTests(Trial):
    def test_goes_when_its_source_is_gone(self):
        """临时的项目副本用完删掉了，它那份也收掉。源码还在的、正有人用的不碰。"""
        box, _copied = self.take()
        half = self.root / f"{_sandbox.NAME}没建完的"
        self.write(half / "src/a.py", "")
        shutil.rmtree(self.repo)
        _sandbox.sweep(self.root)
        self.assertEqual([True, False], [box.exists(), half.exists()], "还锁着，不收")
        self.leave()
        self.write(self.root / "别的东西/a.py", "")
        _sandbox.sweep(self.root)
        self.assertEqual(["别的东西"], [one.name for one in self.root.iterdir()])


class FlyingTests(Trial):
    """正在实飞：同一块硬盘上成批地拷、成批地删，游戏画面会断。"""

    def test_what_is_there_is_used_and_nothing_is_swept(self):
        box, _copied = self.take()
        gone = self.root / f"{_sandbox.NAME}没建完的"
        self.write(gone / "src/a.py", "")
        self.leave()
        self.write(self.root / _sandbox.FLYING, "")
        self.assertEqual(box, self.take()[0])
        self.assertTrue(gone.exists())

    def test_a_few_files_are_fine_but_not_a_whole_copy(self):
        """有一份，可是差得太多（上次拷到一半被关了、源码整个重新导出过）：和新拷一样会卡，不能动手。只差几个的照常。"""
        box, _copied = self.take()
        self.leave()
        self.write(self.root / _sandbox.FLYING, "")
        with patch.object(_sandbox, "MOST", 2):
            for n, fine in ((2, True), (3, False)):
                for name in ("src/a.py", "src/ui/b.py", "apmap/c.py")[:n]:
                    self.write(self.repo / name, f"x = {n}{n}\n")
                with self.subTest(n=n):
                    if fine:
                        self.assertEqual((box, ["a.py", "b.py"]), self.take())
                        self.leave()
                    else:
                        self.assertRaises(SystemExit, self.take)
                        self.assertEqual("x = 22\n", (box / "src/a.py").read_text("utf-8"), "一个都没动")

    def test_no_new_one_is_made(self):
        self.write(self.root / _sandbox.FLYING, "")
        with self.assertRaises(SystemExit) as caught:
            self.take()
        self.assertIn("正在实飞", str(caught.exception))
        self.assertEqual([_sandbox.FLYING], [one.name for one in self.root.iterdir()])


class RealTests(unittest.TestCase):
    """真的开一个进程、导入那份公用部分：两次用的是同一份，跑着的源码是副本里的。"""

    def test_same_one_twice(self):
        if (Path(tempfile.gettempdir()) / _sandbox.FLYING).exists():
            self.skipTest("正在实飞，先不真的拷")
        words = "from tests import _floating_env as env; import src; print(env.BOX); print(src.__path__[0] if hasattr(src, '__path__') else src.__file__)"
        seen = [subprocess.run([sys.executable, "-X", "utf8", "-c", words], cwd=REPO, capture_output=True, text=True, encoding="utf-8", creationflags=HIDDEN,
                               env={name: value for name, value in os.environ.items() if name != "KIBO_SANDBOX"}) for _ in range(2)]
        self.assertEqual([0, 0], [one.returncode for one in seen], seen[0].stderr[-800:])
        box, where = seen[0].stdout.split("\n")[:2]
        self.assertTrue(Path(box).name.startswith(_sandbox.NAME) and Path(where).is_relative_to(box))
        one, two = (Path(made.stdout.split("\n")[0]).name.rpartition("-")[0] for made in seen)
        self.assertEqual(one, two, "是同一份源码的副本。第几份不一定：别的界面测试可能正好也在跑")


if __name__ == "__main__":
    unittest.main()
