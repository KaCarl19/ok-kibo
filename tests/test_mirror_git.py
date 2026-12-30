"""装安装版的从 Mirror酱 换新版：真的 git 库、真的打包工具、真的 standalone_updater，只有上网那几下是假的。不碰这台电脑上装着的。"""
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch
import zipfile

from pyappify import package_apply, standalone, standalone_updater

from src.kibo import mirror, mirror_git, mirror_swap
from tools.flat_update_zip import flatten

OLD, MID, NEW = "v1.3.0", "v1.3.1", "v1.3.2"
YML = 'name: "ok-kibo"\nprofiles:\n  - name: "China"\n    main_script: "main.py"\n    requirements: "requirements.txt"\n'
FILES = {OLD: {"main.py": "老的", "src/a/one.py": "1", "src/gone.py": "x", "src/same.py": "一直一样", "requirements.txt": "six==1.0", "pyappify.yml": YML, "README.md": "\r\n换行照旧\r\n"},
         MID: {"main.py": "中间的", "src/a/one.py": "2", "src/same.py": "一直一样", "requirements.txt": "six==1.0", "pyappify.yml": YML, "README.md": "\r\n换行照旧\r\n"},
         NEW: {"main.py": "新的", "src/a/one.py": "3", "src/a/b/新.py": "多的", "src/same.py": "一直一样", "requirements.txt": "six==1.0", "pyappify.yml": YML, "README.md": "\r\n换行照旧\r\n"}}
WHO = {"GIT_AUTHOR_NAME": "bot", "GIT_AUTHOR_EMAIL": "bot@x", "GIT_COMMITTER_NAME": "bot", "GIT_COMMITTER_EMAIL": "bot@x", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
APP = "data/apps/ok-kibo"


def git(folder, *what):
    return subprocess.run(["git", "-C", str(folder), "-c", "core.autocrlf=false", "-c", "protocol.file.allow=always", *what], env={**os.environ, **WHO}, check=True, capture_output=True).stdout.decode().strip()


def write(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text.encode())


class Rig(unittest.TestCase):
    """hub 是更新库；top 里是一份装好的 1.3.0，旁边有他自己的设置。"""
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.object(logging.getLogger("dulwich"), "disabled", True))
        cls.room = Path(cls.enterClassContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        source, cls.hub = cls.room / "source", cls.room / "hub.git"
        source.mkdir()
        git(source, "init", "-q", "-b", "main")
        for version, files in FILES.items():
            for old in [*source.rglob("*")]:
                if old.is_file() and ".git" not in old.relative_to(source).parts:
                    old.unlink()
            write(source, files)
            git(source, "add", "-A")
            git(source, "commit", "-q", "-m", f"{version} 改了什么")
            git(source, "tag", "-a", version, "-m", version)
        git(cls.room, "clone", "-q", "--bare", str(source), str(cls.hub))
        cls.packs = {(version, since): cls.pack(version, since) for version, since in ((NEW, None), (NEW, OLD), (MID, None))}

    @classmethod
    def pack(cls, version, since):
        """打包工具给的整包，过一遍 flatten；since 是增量包，只有改过的。"""
        made, index = cls.room / f"{version}-{since}.zip", cls.room / "index.json"
        listed = {"version": version, "files": {f"working/{name}": {"size": len(text.encode()), "sha256": hashlib.sha256(text.encode()).hexdigest()} for name, text in FILES[version].items()}}
        with zipfile.ZipFile(made, "w") as out:
            for name, text in FILES[version].items():
                out.writestr(f"ok-kibo/{APP}/working/{name}", text.encode())
            out.writestr(f"ok-kibo/{APP}/pyappify-package.json", json.dumps(listed))
        index.write_text(json.dumps({"version": version, "full": {"file": made.name}}), "utf-8")
        flatten(index, repo=cls.hub)
        if since:
            part = made.with_suffix(".part")
            with zipfile.ZipFile(made) as whole, zipfile.ZipFile(part, "w") as out:
                out.writestr("changes.json", "{}")
                for name in whole.namelist():
                    if FILES[since].get(name.removeprefix("working/")) != FILES[version].get(name.removeprefix("working/"), 0):
                        out.writestr(name, whole.read(name))
            part.replace(made)
        return made

    def setUp(self):
        top = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.app = top / APP
        self.repo, self.work = self.app / "repo", self.app / "working"
        self.work.mkdir(parents=True)
        git(top, "init", "-q", "--bare", str(self.repo))
        git(self.repo, "remote", "add", "origin", str(self.hub))
        git(self.repo, "fetch", "-q", "--no-tags", "origin", f"+refs/tags/{OLD}:refs/tags/{OLD}")
        git(self.repo, f"--work-tree={self.work}", "checkout", "-q", "-f", "--detach", OLD)
        write(self.work, {"configs/mine.json": "我的设置", "src/我放的.txt": "留着"})
        (self.app / "app.json").write_text(json.dumps({"name": "ok-kibo", "current_version": OLD, "current_profile": "China", "update_state": "idle", "auto_start": True, "profiles": [1]}), "utf-8")
        self.place = str(self.repo)
        self.enterContext(patch.object(mirror_git, "home", lambda: self.place))
        self.busy = []                                                      # 软件手上有没有事，问一回拿走一个
        for name, put in (("going", lambda: bool(self.busy) and self.busy.pop(0)), ("doing", "")):
            self.enterContext(patch.object(mirror_git, name, put))
        self.enterContext(patch.dict("os.environ"))

    def tags(self):
        return git(self.repo, "tag").split()


class PutTests(Rig):
    def test_full_and_changed_only(self):
        """整包、只有改过的那种，放进去都和从更新库取回来的一模一样。跳过了中间那一版的，git 也不当成坏库。"""
        for since in (None, OLD):
            with self.subTest(since=since):
                self.setUp()
                self.assertFalse(mirror_git.have(self.place, NEW))
                mirror_git.put(str(self.packs[NEW, since]), self.place, NEW)
                self.assertTrue(mirror_git.have(self.place, NEW))
                self.assertEqual(git(self.hub, "rev-parse", NEW, f"{NEW}^{{commit}}"), git(self.repo, "rev-parse", NEW, f"{NEW}^{{commit}}"))
                self.assertEqual("老的", (self.work / "main.py").read_text("utf-8"), "还没到换文件的时候")
                git(self.repo, "fsck", "--strict")
                self.assertEqual(f"{NEW} 改了什么", git(self.repo, "log", "--format=%s", NEW), "更早的不在这里，不能报坏了")
                git(self.repo, "fetch", "-q", "origin", "+refs/tags/*:refs/tags/*")        # 启动器以后照旧从 GitHub 取，取得回来
                self.assertEqual([OLD, MID, NEW], self.tags())
                git(self.repo, "fsck", "--strict")
                git(self.repo, f"--work-tree={self.work}", "checkout", "-q", "-f", "--detach", MID)
                self.assertEqual("中间的", (self.work / "main.py").read_text("utf-8"))

    def test_the_next_one_is_not_cut(self):
        mirror_git.put(str(self.packs[MID, None]), self.place, MID)
        self.assertFalse((self.repo / "shallow").exists())
        self.assertEqual([f"{MID} 改了什么", f"{OLD} 改了什么"], git(self.repo, "log", "--format=%s", MID).splitlines())

    def test_anything_off_is_refused_and_leaves_no_trace(self):
        def spoil(name, make):
            bad = self.app / "bad.zip"
            with zipfile.ZipFile(self.packs[NEW, OLD]) as good, zipfile.ZipFile(bad, "w") as out:
                for one in good.namelist():
                    if (data := make(good.read(one)) if one == name else good.read(one)) is not None:
                        out.writestr(one, data)
            return str(bad)

        def record(change):
            def make(data):
                listed = json.loads(data)
                change(listed)
                return json.dumps(listed)
            return "pyappify-package.json", make
        for what in (("working/main.py", lambda data: data + b" "), ("working/main.py", lambda data: None), record(lambda listed: listed.pop("git")), record(lambda listed: listed.update(version=MID)),
                     record(lambda listed: listed["git"]["objects"].pop()), record(lambda listed: listed["git"].update(tag=listed["git"]["commit"], commit=listed["git"]["tag"]))):
            with self.subTest(str(what)[:60]):
                self.assertRaises((mirror_git.Failed, KeyError), mirror_git.put, spoil(*what), self.place, NEW)
                self.assertEqual([OLD], self.tags())
                self.assertFalse((self.repo / "shallow").exists())

    def test_the_portable_updater_does_not_mind_the_record(self):
        """清单里多了一项，便携版自己的更新程序照样认。"""
        with zipfile.ZipFile(self.packs[NEW, None]) as pack:
            writes, _gone, _dirs, listed, partial = package_apply.plan_changes(pack, {"files": {}})
        self.assertEqual((NEW, False, len(FILES[NEW]) + 1), (listed["version"], partial, len(writes)))

    def test_the_release_stops_when_the_package_and_the_repository_differ(self):
        FILES[MID]["main.py"], was = "打包时变了", FILES[MID]["main.py"]
        self.addCleanup(FILES[MID].update, {"main.py": was})
        with self.assertRaisesRegex(ValueError, "main.py"):
            self.pack(MID, None)


class HandOverTests(Rig):
    def setUp(self):
        super().setUp()
        self.jobs, self.shut = [], []
        self.enterContext(patch.object(mirror_swap, "start", self.start))
        self.room, self.pips = self.app / "pyappify-update", []
        self.enterContext(patch.object(mirror_swap, "TRIES", 2))
        self.enterContext(patch.object(mirror_swap.time, "sleep", lambda _s: None))
        self.enterContext(patch.object(mirror_git, "_close_launcher", lambda: self.shut.append(1)))
        os.environ.update(PYAPPIFY_PID="4", PYAPPIFY_VERSION="1.2.9")

    def start(self, job):
        self.jobs.append(job)
        self.assertFalse(self.shut, "更新程序准备好了才关启动器")
        Path(job).with_name(mirror_swap.READY).touch()
        return NS(poll=lambda: None)

    def change(self, works=True):
        """它写好的活，真的叫更新程序做一遍，只是不重开。"""
        mirror_git.put(str(self.packs[NEW, OLD]), self.place, NEW)
        notes = mirror_git.hand_over(self.place, NEW)
        path, = self.jobs
        job = json.loads(Path(path).read_text("utf-8"))
        self.assertEqual((OLD, NEW, os.getpid(), "China", False), tuple(job[name] for name in ("previous_version", "version", "pid", "profile", "refresh_shortcuts")))
        self.assertTrue(job["relaunch"]["argv"] and self.shut)
        self.assertGreaterEqual(job["exit_timeout"], 30)
        self.assertFalse({"PYAPPIFY_PID", "PYAPPIFY_VERSION"} & os.environ.keys(), "重开的那一个会照旧进程号去结束别人")
        job.update(pid=None, relaunch=None)
        self.assertEqual(works, self.run_job(job))
        os.remove(path)                                                     # 更新程序做完会删
        return notes

    def run_job(self, job, pip=None):
        """更新程序那边：真的 standalone_updater，换掉那三下。装依赖是假的。"""
        log = logging.getLogger("test_mirror_git")
        log.disabled = True
        with patch.multiple(standalone_updater, _checkout=None, run_job=standalone_updater.run_job, relaunch=standalone_updater.relaunch,
                            pip_install=pip or (lambda *_a, **_k: self.pips.append((self.work / "requirements.txt").read_text("utf-8")))):
            mirror_swap.arm(job, self.room)
            return standalone_updater.run_job(job, log)

    def is_all(self, version):
        """软件整个是这一版的样子，版本库也这么说，条子、换下来的都收拾了。"""
        for name, text in FILES[version].items():
            self.assertEqual(text.encode(), (self.work / name).read_bytes(), name)
        self.assertEqual(version, mirror_git.now(self.place))
        self.assertEqual("", git(self.repo, f"--work-tree={self.work}", "status", "--porcelain", "-uno"))
        self.assertEqual([], [one.name for one in self.room.glob("swap*") if one.name != mirror_swap.LOCK])

    def job(self):
        """下好了、写好了活，还没开始换。"""
        mirror_git.put(str(self.packs[NEW, OLD]), self.place, NEW)
        mirror_git.hand_over(self.place, NEW)
        job = json.loads(Path(self.jobs[-1]).read_text("utf-8"))
        return {**job, "pid": None, "relaunch": None}

    def cut(self, job, **where):
        """换到一半进程没了：断电、蓝屏、被结束。"""
        with patch.object(mirror_swap, "replace", side_effect=self.dies(**where)), self.assertRaises(KeyboardInterrupt):
            self.run_job(job)
        os.remove(self.jobs[-1])

    def dies(self, at):
        usual, left = os.replace, [at]

        def replace(a, b):
            if Path(a).parent.name == mirror_swap.ROOM:
                left[0] -= 1
                if left[0] < 0:
                    raise KeyboardInterrupt
            return usual(a, b)
        return replace

    def test_the_old_name_in_another_case(self):
        """只改了大小写的：内容一样也要把名字改过来。Windows 找得到，Python 导入时认大小写，软件会打不开。"""
        a, b = {"src/Foo.py": "1", "UI/bar.py": "2", "UI/baz.py": "3"}, {"src/foo.py": "1", "ui/bar.py": "2", "ui/baz.py": "变了"}
        with standalone.open_repo(self.place) as repo:
            from dulwich.objects import Blob, Commit, Tree
            made = []
            for files in (a, b):
                folders = {}
                for name, text in files.items():
                    blob = Blob.from_string(text.encode())
                    repo.object_store.add_object(blob)
                    folders.setdefault(name.split("/")[0], Tree()).add(name.split("/")[1].encode(), 0o100644, blob.id)
                top = Tree()
                for name, tree in folders.items():
                    repo.object_store.add_object(tree)
                    top.add(name.encode(), 0o040000, tree.id)
                one = Commit()
                one.tree, one.author, one.committer, one.message = top.id, b"a <a>", b"a <a>", b"x"
                one.author_time = one.commit_time = one.author_timezone = one.commit_timezone = 0
                repo.object_store.add_object(top)
                repo.object_store.add_object(one)
                made.append(one.id)
            names = lambda: {str(one.relative_to(self.work)).replace(os.sep, "/") for one in self.work.rglob("*") if one.is_file() and one.suffix == ".py"}
            base = repo.head()
            mirror_swap.lay(repo, made[0], {base})
            self.assertEqual(set(a), names())
            mirror_swap.lay(repo, made[1], {made[0]})
            self.assertEqual(set(b), names())
            self.assertEqual((0, 0), mirror_swap.lay(repo, made[1], {made[0]}))
            mirror_swap.lay(repo, made[0], {made[1]}, back=True)
            self.assertEqual(set(a), names())

    def test_going_back_does_not_stop_at_one(self):
        """装依赖没装成，退回时有一个一直被占着：别的照样退干净，条子留着，下次打开软件接着弄。"""
        job, usual, stuck = self.job(), os.replace, self.work / "main.py"

        def fail(*_a, **_k):
            raise standalone.StandaloneUpdateError("没装成")

        def replace(a, b):
            if stuck in (Path(a), Path(b)) and stuck.read_text("utf-8") == "新的":
                raise PermissionError(13, "被占着")
            return usual(a, b)
        with patch.object(standalone, "requirements_at", side_effect=[("requirements.txt", "", "旧"), ("requirements.txt", "", "新")]), patch.object(mirror_swap, "replace", replace):
            self.assertFalse(self.run_job(job, fail))
        self.assertEqual(("新的", "1", False, True), (stuck.read_text("utf-8"), (self.work / "src/a/one.py").read_text("utf-8"), (self.work / "src/a/b/新.py").exists(), (self.room / mirror_swap.LEFT).exists()))

    def test_one_that_cannot_even_be_read(self):
        """两版一样的一个文件，让别的程序占得连读都不许：换不成，可是哪个都没动过，要退得回去、把软件重新打开。"""
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype, kernel.CreateFileW.argtypes = ctypes.c_void_p, [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        job, opened = self.job(), []
        handle = kernel.CreateFileW(str(self.work / "src/same.py"), 0x80000000, 0, None, 3, 0, None)
        self.assertNotIn(handle, (None, ctypes.c_void_p(-1).value))
        try:
            with patch.object(standalone_updater, "relaunch", lambda *_a: opened.append(1)):
                self.assertFalse(self.run_job(job))
        finally:
            kernel.CloseHandle(handle)
        self.assertEqual([1], opened)
        self.is_all(OLD)

    def test_a_broken_list_or_an_old_lock_in_the_repository(self):
        """蓝屏以后清单全是零、上回断在半路留下一把锁：每次换都会撞上，不能就此换不了。"""
        job = self.job()
        (self.repo / "index").write_bytes(b"\0" * 100)
        lock = self.repo / "index.lock"
        lock.touch()
        os.utime(lock, (0, 0))
        self.assertTrue(self.run_job(job))
        self.is_all(NEW)
        lock.touch()                                    # 刚放上去的，真有人在用
        with standalone.open_repo(self.place) as repo:
            old, new = standalone.tag_commit(repo, OLD), standalone.tag_commit(repo, NEW)
            from dulwich.file import FileLocked
            self.assertRaises(FileLocked, mirror_swap.lay, repo, old, {new})
            mirror_swap.lay(repo, new, {old}, back=True)            # 退回时不因为它不把软件打开
        lock.unlink()

    def test_the_repository_never_loses_its_head(self):
        """改口那一下碰上杀毒，再试就是；断在那里，旧的还在。"""
        usual, seen = os.replace, []

        def replace(a, b):
            if Path(b).name == "HEAD" and not seen:
                seen.append((self.repo / "HEAD").read_bytes().strip())
                raise PermissionError(13, "被占着")
            return usual(a, b)
        job = self.job()
        with patch.object(mirror_swap, "replace", replace):
            self.assertTrue(self.run_job(job))
        self.assertEqual([job["previous_commit"].encode()], seen)
        self.is_all(NEW)

    def test_cut_half_way_goes_on_next_time(self):
        """换到一半没了：下次打开软件，先接着换完，再由它打开。连着接了两回还不成，照常打开。"""
        self.assertFalse(mirror_swap.resume(self.room), "平常没有条子")
        job = self.job()
        self.cut(job, at=1)
        self.assertNotEqual(FILES[OLD]["main.py"] == (self.work / "main.py").read_text("utf-8"), FILES[OLD]["src/a/one.py"] == (self.work / "src/a/one.py").read_text("utf-8"), "真的一半新一半旧")
        os.environ.update(PYAPPIFY_PID="4", PYAPPIFY_VERSION="1.2.9")
        self.shut.clear()
        self.assertTrue(mirror_swap.resume(self.room))
        self.assertFalse({"PYAPPIFY_PID", "PYAPPIFY_VERSION"} & os.environ.keys())
        again = json.loads(Path(self.jobs[-1]).read_text("utf-8"))
        self.assertEqual((1, os.getpid(), NEW), (again["tries"], again["pid"], again["version"]))
        self.assertTrue(self.run_job({**again, "pid": None}))
        self.is_all(NEW)
        os.remove(self.jobs[-1])
        mirror_git.settle()
        self.assertEqual(NEW, json.loads((self.app / "app.json").read_text("utf-8"))["current_version"])
        self.assertFalse(mirror_swap.resume(self.room))
        left = self.room / mirror_swap.LEFT
        (self.app / "app.json").write_text(json.dumps({"current_version": OLD}), "utf-8")
        left.write_text(json.dumps({**job, "tries": mirror_swap.AGAIN}), "utf-8")
        self.assertEqual((False, True), (mirror_swap.resume(self.room), left.exists()), "这一次照常打开，条子留着")
        self.shut.clear()
        self.assertTrue(mirror_swap.resume(self.room), "下次再试")
        (self.room / mirror_git.MARK).write_text(json.dumps({"from": OLD, "to": NEW}), "utf-8")
        with patch.object(mirror_git, "now", lambda _repo: NEW):
            mirror_git.settle()                                 # 照常打开了的那一次：还没换完，那张表不动，记号也留着
        self.assertTrue((self.room / mirror_git.MARK).exists())
        for what in ("replace", "start"):                       # 刚开机，杀毒正看着条子；更新程序起不来
            with self.subTest(what), patch.object(mirror_swap, what, side_effect=PermissionError(13, "被占着")):
                self.assertEqual((False, True), (mirror_swap.resume(self.room), left.exists()))
        (self.room / mirror_swap.LEFT).write_bytes(b"\0" * 50)
        self.assertEqual((False, False), (mirror_swap.resume(self.room), (self.room / mirror_swap.LEFT).exists()))

    def test_the_launcher_got_there_first(self):
        """断了以后他用启动器装好了更新的一版：不能照条子再换回去。"""
        left, job = self.room / mirror_swap.LEFT, self.job()
        self.shut.clear()
        for version, on in ((OLD, True), ("看不懂", True), (NEW, False), ("v1.10.0", False)):
            with self.subTest(version):
                (self.app / "app.json").write_text(json.dumps({"current_version": version}), "utf-8")
                left.write_text(json.dumps(job), "utf-8")
                self.assertEqual((on, on), (mirror_swap.resume(self.room), left.exists()))

    def test_cut_while_the_parts_were_going_in(self):
        """断在装依赖那里：文件、版本库都已经是新的，接着换时还是要装依赖。"""
        job = self.job()
        self.shut.clear()

        def dies(*_a, **_k):
            raise KeyboardInterrupt
        sheets = lambda _repo, commit, _profile: ("requirements.txt", "", "旧" if commit == job["previous_commit"].encode() else "新")
        with patch.object(standalone, "requirements_at", sheets):
            self.assertRaises(KeyboardInterrupt, self.run_job, job, dies)
            self.assertEqual(NEW, mirror_git.now(self.place))
            self.assertTrue(mirror_swap.resume(self.room))
            self.assertTrue(self.run_job({**json.loads(Path(self.jobs[-1]).read_text("utf-8")), "pid": None}))
        self.assertEqual(1, len(self.pips))
        self.assertFalse((self.room / mirror_swap.LEFT).exists())

    def test_only_one_at_a_time(self):
        """正在换的时候他又点了图标：这一次不打开，也不再叫一个来换。打开了的，也不去改启动器那张表。"""
        job = self.job()
        (self.room / mirror_swap.LEFT).write_text(json.dumps(job), "utf-8")
        self.assertFalse(mirror_swap.busy(self.room))
        held, jobs = mirror_swap.hold(self.room), len(self.jobs)
        try:
            self.assertEqual((True, True, None), (mirror_swap.busy(self.room), mirror_swap.resume(self.room), mirror_swap.hold(self.room)))
            self.assertEqual(jobs, len(self.jobs))
            with patch.object(mirror_git, "now", lambda _repo: NEW):
                mirror_git.settle()
            self.assertEqual(OLD, json.loads((self.app / "app.json").read_text("utf-8"))["current_version"])
            with patch.object(mirror_swap.os, "_exit", side_effect=SystemExit) as gone:
                self.assertRaises(SystemExit, self.run_job, job)
                gone.assert_called_once_with(0)
        finally:
            held.close()
        self.assertFalse(mirror_swap.busy(self.room))
        self.assertEqual("老的", (self.work / "main.py").read_text("utf-8"))

    def test_the_software_opens_again_with_the_note_torn_up(self):
        """重开的那一个一来就看条子：条子要在它起来以前撕掉。"""
        seen = []
        with patch.object(standalone_updater, "relaunch", lambda *_a: seen.append((self.room / mirror_swap.LEFT).exists())):
            self.assertTrue(self.run_job(self.job()))
        self.assertEqual([False], seen)

    def test_a_read_only_file_can_go(self):
        """从备份拷回来的带着只读：换得掉，也删得掉。"""
        for name in ("src/gone.py", "main.py"):
            os.chmod(self.work / name, 0o444)
        self.assertTrue(self.run_job(self.job()))
        self.assertFalse((self.work / "src/gone.py").exists())
        self.is_all(NEW)

    def test_it_really_changes_and_the_launcher_is_told(self):
        notes = self.change()
        self.assertEqual([f"{NEW} 改了什么"], notes)
        for name, text in FILES[NEW].items():
            self.assertEqual(text.encode(), (self.work / name).read_bytes(), name)
        self.assertFalse((self.work / "src/gone.py").exists())
        self.assertEqual(["我的设置", "留着"], [(self.work / name).read_text("utf-8") for name in ("configs/mine.json", "src/我放的.txt")])
        self.assertEqual("", git(self.repo, f"--work-tree={self.work}", "status", "--porcelain", "-uno"))
        mirror_git.settle()
        app = json.loads((self.app / "app.json").read_text("utf-8"))
        self.assertEqual((NEW, OLD, "idle", True, [1], notes), tuple(app[name] for name in ("current_version", "app_starting_version", "update_state", "auto_start", "profiles", "update_note")))
        self.assertEqual([], [one.name for one in (self.app / "pyappify-update").glob("mirror*")])
        (self.app / "app.json").write_text("{}", "utf-8")
        mirror_git.settle()
        self.assertEqual("{}", (self.app / "app.json").read_text("utf-8"), "只在刚换过的那一回改")

    def test_stuck_half_way_everything_goes_back(self):
        """换到一半有个文件一直被占着：换过的、删掉的都要回到旧版，差一个软件就打不开了。框架自己那一套退不回去。"""
        usual, stuck = os.replace, self.work / "src/a/one.py"

        def replace(a, b):
            if Path(b) == stuck and Path(a).parent.name == mirror_swap.ROOM or Path(a) == stuck:
                raise PermissionError(13, "被占着")
            return usual(a, b)
        with patch.object(mirror_swap, "replace", replace):
            self.change(works=False)
        for name, text in FILES[OLD].items():
            self.assertEqual(text.encode(), (self.work / name).read_bytes(), name)
        self.assertFalse((self.work / "src/a/b").exists())
        self.assertEqual(OLD, mirror_git.now(self.place))
        self.assertEqual("", git(self.repo, f"--work-tree={self.work}", "status", "--porcelain", "-uno"))
        with self.assertLogs("src.kibo.mirror_git", "WARNING"):
            mirror_git.settle()
        self.assertEqual(OLD, json.loads((self.app / "app.json").read_text("utf-8"))["current_version"])
        self.assertFalse((self.app / "pyappify-update" / mirror_git.MARK).exists())

    def test_a_full_disk_never_touches_the_software(self):
        """新的先全写到旁边：写不下就停，软件的文件一个都没动过。"""
        usual = Path.write_bytes

        def write(path, data):
            if path.parent.name == mirror_swap.ROOM and path.name == "2":
                raise OSError(28, "满了")
            return usual(path, data)
        before = {name: (self.work / name).stat().st_mtime_ns for name in FILES[OLD]}
        with patch.object(Path, "write_bytes", write):
            self.change(works=False)
        self.assertEqual(before, {name: (self.work / name).stat().st_mtime_ns for name in FILES[OLD]})

    def test_one_in_use_is_moved_aside(self):
        """正被装着用的盖不掉、挪得开。别人改坏的文件，换的时候一起补好。"""
        usual, used, tries = os.replace, self.work / "src/a/one.py", []

        def replace(a, b):
            if Path(b) == used and used.exists():
                tries.append(1)
                raise PermissionError(5, "正用着")
            return usual(a, b)
        (self.work / "src/same.py").write_text("让人改坏了", "utf-8")
        (self.work / "src/a/__pycache__").mkdir()
        with patch.object(mirror_swap, "replace", replace):
            self.change()
        self.assertEqual(("3", "一直一样", [1]), ((self.work / "src/a/one.py").read_text("utf-8"), (self.work / "src/same.py").read_text("utf-8"), tries))
        self.is_all(NEW)

    def test_opened_again_while_it_is_still_changing(self):
        """软件刚关、文件还没换，他又双击了图标：记号留着，换完以后头一次打开再改启动器那张表。"""
        mirror_git.put(str(self.packs[NEW, OLD]), self.place, NEW)
        mirror_git.hand_over(self.place, NEW)
        mirror_git.settle()
        self.assertTrue((self.app / "pyappify-update" / mirror_git.MARK).exists())
        self.assertEqual(OLD, json.loads((self.app / "app.json").read_text("utf-8"))["current_version"])

    def test_the_updater_did_not_start(self):
        """它没起来，软件就不能退：退了再也没有人把它打开。启动器不关，那两样环境变量放回去，照旧能请启动器换。"""
        mirror_git.put(str(self.packs[NEW, OLD]), self.place, NEW)
        killed = []
        for poll, wait in ((lambda: 1, 30.), (lambda: None, 0.)):
            with self.subTest(wait=wait), patch.object(mirror_swap, "start", lambda job: NS(poll=poll, kill=lambda: killed.append(1))), patch.object(mirror_git, "START_S", wait), \
                    self.assertRaisesRegex(mirror_git.Failed, "没起来"):
                mirror_git.hand_over(self.place, NEW)
            self.assertEqual(([], "4", "1.2.9"), (self.shut, os.environ["PYAPPIFY_PID"], os.environ["PYAPPIFY_VERSION"]))
            self.assertEqual([], [one.name for one in (self.app / "pyappify-update").iterdir()])
        self.assertEqual(2, len(killed))

    def test_a_file_that_cannot_be_deleted_yet_is_not_a_failure(self):
        """杀毒正看着记号：删不掉也要能打开，下次再删。"""
        self.change()
        with patch.object(Path, "unlink", side_effect=PermissionError(32, "被占着")):
            mirror_git.settle()
        self.assertEqual(NEW, json.loads((self.app / "app.json").read_text("utf-8"))["current_version"])
        mirror_git.settle()
        self.assertFalse((self.app / "pyappify-update" / mirror_git.MARK).exists())

    def test_the_process_really_starts(self):
        """真起那个进程（黑窗口那种，马上就完）：找得到自己、换得了、删得掉活儿。"""
        mirror_git.put(str(self.packs[NEW, OLD]), self.place, NEW)
        mirror_git.hand_over(self.place, NEW)
        path, = self.jobs
        job = json.loads(Path(path).read_text("utf-8"))
        Path(path).write_text(json.dumps({**job, "pid": None, "relaunch": None}), "utf-8")
        done = subprocess.run([sys.executable, "-m", "src.kibo.mirror_swap", path], cwd=os.path.dirname(path), stdin=subprocess.DEVNULL, capture_output=True, timeout=60, creationflags=0x08000000,
                              env={**os.environ, "PYTHONPATH": str(Path(mirror_git.__file__).parents[2]), "PYAPPIFY_UPDATER_UI": "console", "PYTHONIOENCODING": "utf-8"})
        self.assertEqual(0, done.returncode, done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace"))
        self.assertEqual("新的", (self.work / "main.py").read_text("utf-8"))
        self.assertFalse(Path(path).exists())


class UpdateTests(Rig):
    def setUp(self):
        super().setUp()
        self.asked, self.handed = [], []
        self.enterContext(patch.object(mirror_git, "hand_over", lambda repo, version: self.handed.append(version) or ["改了"]))
        self.enterContext(patch.object(mirror_git, "download", self.fetch))
        self.answer = mirror.Answer(True, version=NEW, newer=True, url="https://cdn/x?cdk=1", sha256="ab")

    def fetch(self, url, target, sha256, stop, tell):
        self.asked.append((url, sha256))
        tell(.5)
        self.assertIn("1.3.2：50%", mirror_git.doing)
        target.write_bytes(self.packs[NEW, OLD].read_bytes())

    def go(self, answer=None, stop=None):
        def ask(now):
            self.assertEqual(OLD, now)
            return answer or self.answer
        return mirror_git.update(NEW, ask, stop)

    def test_downloads_puts_and_hands_over(self):
        got = self.go()
        self.assertEqual((True, NEW, True, ["改了"]), tuple(got[name] for name in ("updated", "version", "restart_required", "update_note")))
        self.assertEqual(([("https://cdn/x?cdk=1", "ab")], [NEW], ""), (self.asked, self.handed, mirror_git.doing))
        self.assertFalse((self.app / "pyappify-update" / mirror_git.PACK).exists(), "几百兆，用完就删")
        self.go()                                           # 已经在本地了：不再下，也不算他当天的一次
        self.assertEqual((1, [NEW, NEW]), (len(self.asked), self.handed))

    def test_says_why_not(self):
        for answer, words in ((mirror.Answer(False, "这个 CDK 过期了。", False), "过期"), (mirror.Answer(True, version=MID, newer=True, url="https://x"), "还没有 1.3.2"),
                              (mirror.Answer(True, version=NEW, newer=True), "还没有 1.3.2")):
            with self.subTest(words), self.assertRaisesRegex(mirror_git.Failed, words):
                self.go(answer)
        self.assertEqual(([], ""), (self.handed, mirror_git.doing))
        with patch.object(mirror_git, "put", side_effect=KeyError("https://cdn/x?cdk=1")), self.assertLogs("src.kibo.mirror_git", "WARNING"), self.assertRaisesRegex(mirror_git.Failed, "装不上"):
            self.go()
        self.assertFalse((self.app / "pyappify-update" / mirror_git.PACK).exists())

    def test_waits_while_something_is_going_on(self):
        class Later(threading.Event):
            turns = 0

            def wait(later, _s):
                later.turns += 1
                self.assertIn("停下来就换", mirror_git.doing)
                self.assertEqual([], self.handed)
                return False
        self.busy[:], later = [True] * 3, Later()
        self.go(stop=later)
        self.assertEqual(([NEW], 3), (self.handed, later.turns))
        self.busy[:], stop = [True], threading.Event()
        stop.set()
        self.assertRaises(InterruptedError, self.go, None, stop)
        self.assertEqual([NEW], self.handed)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        import io
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target, self.data, self.told = folder / "a.zip", b"x" * 700_000, []

        class Reply(io.BytesIO):
            headers = {"Content-Length": "700000"}
        self.reply = Reply
        self.good = hashlib.sha256(self.data).hexdigest()

    def fetch(self, data=None, sha=None, stop=None, error=None):
        with patch.object(mirror_git.urllib.request, "urlopen", side_effect=error or (lambda *_a, **_k: self.reply(self.data if data is None else data))):
            mirror_git.download("https://cdn/x?cdk=SECRET", self.target, self.good if sha is None else sha, stop, self.told.append)

    def test_whole_or_nothing(self):
        self.fetch(sha=self.good.upper())
        self.assertEqual((self.data, 1.), (self.target.read_bytes(), self.told[-1]))
        self.target.unlink()
        for bad in ({"data": self.data[:-1]}, {"sha": "0" * 64}):
            self.assertRaisesRegex(mirror_git.Failed, "不完整", self.fetch, **bad)
        stop = threading.Event()
        stop.set()
        self.assertRaises(InterruptedError, self.fetch, stop=stop)
        self.assertEqual([], [*self.target.parent.iterdir()])

    def test_a_full_disk_is_not_called_a_bad_line(self):
        with patch.object(mirror_git.shutil, "disk_usage", return_value=NS(free=500_000)), self.assertRaisesRegex(mirror_git.Failed, "磁盘满了"):
            self.fetch()
        with self.assertLogs("src.kibo.mirror_git", "WARNING"), self.assertRaisesRegex(mirror_git.Failed, "磁盘满了"):
            self.fetch(error=OSError(28, "满了"))

    def test_the_address_never_gets_out(self):
        with self.assertLogs("src.kibo.mirror_git", "WARNING") as log, self.assertRaises(mirror_git.Failed) as said:
            self.fetch(error=OSError("https://cdn/x?cdk=SECRET"))
        self.assertNotIn("SECRET", "".join(log.output) + str(said.exception) + repr(said.exception.__context__ if not said.exception.__suppress_context__ else ""))


class PathTests(Rig):
    """pyappify 那两下换掉以后，谁先谁后。"""
    def setUp(self):
        super().setUp()
        import pyappify
        self.pyappify, self.asked, self.github, self.mirrored = pyappify, [], [{"version": NEW, "relation": "newer"}], NEW
        self.box = {mirror.NAME: "abcd-1234"}
        self.enterContext(patch.object(mirror.secret_store, "load", self.box.get))
        self.enterContext(patch.object(mirror.secret_store, "delete", lambda name: self.box.pop(name, None) is not None))
        self.enterContext(patch.object(mirror, "way", lambda: mirror.GIT))
        self.enterContext(patch.object(pyappify, "get_version_list", self.by_launcher))
        self.enterContext(patch.object(pyappify, "update_to_version", lambda version, **more: self.asked.append(("启动器换", version, mirror_git.doing)) or {"updated": True}))
        self.enterContext(patch("pyappify.package_update._mirrorchyan_query", self.at_mirror))
        self.assertTrue(mirror.arm())
        self.assertTrue(mirror.arm(), "存 CDK 时又叫一次，不能套两层")

    def by_launcher(self, *args, **more):
        self.asked.append(("启动器查", more.get("timeout")))
        if self.github is None:
            raise TimeoutError("连不上")
        return self.github

    def at_mirror(self, source, package, current, cdk, timeout):
        self.asked.append(("Mirror酱", current, cdk))
        if self.mirrored is None:
            raise OSError("连不上")
        return {"version_name": self.mirrored, "release_note": "- 改了一\n- 改了二"}

    def look(self):
        self.asked.clear()
        return [(one["version"], one["relation"]) for one in self.pyappify.get_version_list(release_only=True, exit_event=None)]

    def test_looking_for_a_new_one(self):
        self.assertEqual([(NEW, "newer"), (OLD, "current")], self.look())
        self.assertEqual([("Mirror酱", OLD, "")], self.asked, "不带 CDK：带着问就算用掉当天的一次；有了就不再等 GitHub")
        self.mirrored = OLD                                 # 还没传到新版
        self.assertEqual([(NEW, "newer")], self.look())
        self.assertEqual([("Mirror酱", OLD, ""), ("启动器查", mirror.LAUNCHER_S)], self.asked)
        self.github = None
        with self.assertLogs("src.kibo.mirror", "WARNING"):
            self.assertEqual([(OLD, "current")], self.look())
        self.mirrored = None
        with self.assertLogs("src.kibo.mirror", "WARNING"), self.assertRaises(TimeoutError):
            self.look()
        self.box.clear()                                    # 删了 CDK：和从前一样
        self.github = []
        self.assertEqual([], self.look())
        self.assertEqual([("启动器查", None)], self.asked)

    def test_changing(self):
        with patch.object(mirror_git, "update", return_value={"updated": 1}) as ours:
            self.assertEqual({"updated": 1}, self.pyappify.update_to_version(NEW, exit_event="停"))
            self.assertEqual((NEW, "停"), (ours.call_args.args[0], ours.call_args.args[2]))
        self.assertEqual([], self.asked)
        for keep in (True, False):                          # CDK 明说不能用的才删
            self.busy[:] = [True]
            with self.subTest(keep=keep), patch.object(mirror_git.time, "sleep", lambda _s: None), patch.object(mirror, "ask", return_value=mirror.Answer(False, "缘故。", keep)), self.assertLogs("src.kibo.mirror", "WARNING"):
                self.assertEqual({"updated": True}, self.pyappify.update_to_version(NEW))
                (_what, version, said), = self.asked
                self.assertEqual((NEW, True, keep, ""), (version, said.startswith("缘故。改从 GitHub 换"), bool(self.box), mirror_git.doing))
                self.assertEqual([], self.busy, "启动器是直接结束软件的，也要等手上的事停下来")
                self.asked.clear()

    def test_a_full_disk_stops_there(self):
        """磁盘满了：请启动器换也要地方，它还会先把软件关掉。说清楚就停，软件照常开着。"""
        with patch.object(mirror_git, "update", side_effect=mirror_git.NoRoom), self.assertRaisesRegex(RuntimeError, "磁盘满了"):
            self.pyappify.update_to_version(NEW)
        self.assertEqual([], self.asked)

    def test_opened_from_the_icon(self):
        """填了 CDK 的在软件里自己换、自己重开，不用先退出，也不说「再在启动器里点」。"""
        from src.kibo import launcher_version
        with patch.object(launcher_version, "by_icon", True), patch.object(launcher_version, "_launcher_open", lambda: True):
            self.assertEqual((False, "alert.update_line"), (launcher_version.reopen_first(), launcher_version.words()))
            usual = launcher_version._guarded(lambda version: self.fail("启动器开着，不该请它换"))
            self.assertRaisesRegex(RuntimeError, "先退出软件", usual, NEW)      # 从 Mirror酱 没换成，回头去请启动器的
            self.box.clear()
            self.assertEqual((True, "alert.update_icon"), (launcher_version.reopen_first(), launcher_version.words()))


class HomeTests(unittest.TestCase):
    def test_the_note_is_read_before_anything_else(self):
        """软件可能一半新一半旧：看条子要排在装别的以前，它自己开头也只用 Python 自带的。"""
        import ast
        root = Path(mirror_git.__file__).parents[2]
        text = (root / "main.py").read_text("utf-8")
        self.assertLess(text.index("mirror_swap.resume("), text.index("    import ok\n"))
        tree = ast.parse((root / "src/kibo/mirror_swap.py").read_text("utf-8"))
        names = {(one.module if isinstance(one, ast.ImportFrom) else one.names[0].name).split(".")[0] for one in tree.body if isinstance(one, (ast.Import, ast.ImportFrom))}
        self.assertLessEqual(names, sys.stdlib_module_names)

    def test_not_for_a_plain_checkout(self):
        mirror_git.home.cache_clear()
        self.addCleanup(mirror_git.home.cache_clear)
        self.assertIsNone(mirror_git.home(), "开发环境没有这个版本库")
        mirror_git.settle()
        mirror_git.home.cache_clear()
        with patch.object(standalone, "find_launcher_layout", lambda start: "x:/repo"):
            self.assertEqual("x:/repo", mirror_git.home())
            mirror_git.home.cache_clear()
            with patch.object(mirror_git, "ON", False):
                self.assertIsNone(mirror_git.home())


if __name__ == "__main__":
    unittest.main()
