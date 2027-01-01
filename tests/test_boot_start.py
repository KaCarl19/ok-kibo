"""登录 Windows 以后接着做：只登记一条、只动自己的，该接的才打开软件。注册表、计划任务是假的。"""
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.kibo import boot_start as b, chain_save as cs, guardian as g

ROOT = Path("D:/放 软件的地方/ok-kibo/working")


class Reg:
    """只有一个值的假注册表。"""
    def __init__(self, text=None, approved=None): self.text, self.approved, self.said = text, approved, []

    def get(self, path):
        return self.text if path == b.RUN else self.approved

    def put(self, text):
        self.said.append("put")
        self.text = text

    def drop(self):
        self.said.append("drop")
        self.text = None


class NoWay(Reg):
    def get(self, path): raise PermissionError("不让")


class Todo:
    """只有一个的假计划任务。"""
    def __init__(self, text=None, on=True, no=False): self.text, self.on, self.no, self.said, self.full = text, on, no, [], False

    def get(self):
        if self.no:
            raise OSError("不让")
        return None if self.text is None else (self.text, self.on)

    me = "S-1", True

    def who(self): return self.me

    def put(self, command, words, who):
        if self.full:
            raise OSError("不让登记")
        self.said.append("put")
        self.text, self.on = b._task(who, command, words), True

    def drop(self):
        self.said.append("drop")
        self.text = None


NO = Todo(no=True)                      # 电脑不让用计划任务
FREE = Todo()                           # 让用，里面什么都没有


class Case(unittest.TestCase):
    def setUp(self):
        one = patch.dict(os.environ)
        one.start()
        self.addCleanup(one.stop)
        os.environ.pop(g.NEVER, None)


class Task(Case):
    """登录时的计划任务。1-1 实机：登录 13 分钟 Windows 都没轮到我们的启动项。"""
    def test_there_and_gone(self):
        reg, todo = Reg(), Todo()
        for _ in range(2):
            self.assertEqual("", b.arm(ROOT, reg, todo))
        self.assertEqual((["put"], []), (todo.said, reg.said), "没变的不重写；启动项不用了")
        self.assertTrue(b.disarm(ROOT, reg, todo))
        self.assertEqual((None, ["put", "drop"]), (todo.text, todo.said))

    def test_the_old_entry_goes(self):
        """以前登记的启动项还在的话，登录以后会开两遍。"""
        reg = Reg(b.command(ROOT))
        b.arm(ROOT, reg, Todo())
        self.assertIsNone(reg.text)

    def test_he_turned_it_off(self):
        todo = Todo()
        b.arm(ROOT, Reg(), todo)
        todo.on = False
        self.assertEqual("blocked", b.arm(ROOT, Reg(), todo))
        self.assertTrue(b.blocked(Reg(), todo, ROOT))
        self.assertEqual(["put"], todo.said, "他关掉的不替他打开")
        self.assertFalse(b.blocked(Reg(), Todo(), ROOT))
        self.assertTrue(b.disarm(ROOT, Reg(), todo))
        self.assertEqual("blocked", b.arm(ROOT, Reg(), todo), "单子做完了，下一张也记得他关掉过")
        self.assertEqual("blocked", b.arm(Path("D:/另一份/working"), Reg(), todo))
        self.assertEqual(["put"], todo.said)
        todo = Todo()
        self.assertEqual("blocked", b.arm(ROOT, Reg(approved=b"\x03" + b"\0" * 11), todo), "在「启动应用」里关掉过的，也不换条路替他打开")
        self.assertEqual([], todo.said)

    def test_another_person_on_this_pc(self):
        """两个 Windows 账号用同一份软件：上一个人留下的那条，登录的是这个人就不会开。"""
        todo = Todo()
        b.arm(ROOT, Reg(), todo)
        todo.me = "S-2", True
        self.assertEqual("", b.arm(ROOT, Reg(), todo))
        self.assertIn(">S-2<", todo.text)

    def test_opened_as_another_admin(self):
        """用别的管理员账号开的软件：登记给坐在电脑前的这个人。登记不了的，启动项会写到那个账号名下，照样不开，要说没登记上。"""
        reg, todo = Reg(), Todo()
        todo.me = "S-9", False
        self.assertEqual("", b.arm(ROOT, reg, todo))
        self.assertIn(">S-9<", todo.text)
        todo.text, todo.full = None, True
        self.assertEqual("denied", b.arm(ROOT, reg, todo))
        self.assertEqual([], reg.said)
        todo.me = "S-1", True
        self.assertEqual("", b.arm(ROOT, reg, todo))
        self.assertEqual(["put"], reg.said, "就是他自己的，退回启动项")

    def test_anything_odd_falls_back(self):
        """少了哪个库、Windows 答得奇怪，都不许把单子的开始弄坏。"""
        reg, todo = Reg(), Todo()
        todo.who = lambda: 1 / 0
        self.assertEqual("denied", b.arm(ROOT, reg, todo))
        self.assertEqual([], reg.said, "说不准是谁的，不往启动项里写")

    def test_who_is_here(self):
        sid, same = b.Tasks().who()
        self.assertRegex(sid, r"^S-1-\d")
        self.assertIs(True, same)
        with patch("src.kibo.child_logon._owner", return_value=""), self.assertRaises(OSError):
            b.Tasks().who()

    def test_another_copy(self):
        todo = Todo()
        b.arm(Path("D:/另一份/working"), Reg(), todo)
        self.assertTrue(b.disarm(ROOT, Reg(), todo))
        self.assertEqual(["put"], todo.said)
        self.assertEqual("", b.arm(ROOT, Reg(), todo))
        self.assertTrue(b.ours(todo.text, ROOT))

    def test_moved_python(self):
        todo = Todo()
        b.arm(ROOT, Reg(), todo)
        with patch.object(b.guardian, "_quiet_python", return_value="D:/别处/pythonw.exe"):
            b.arm(ROOT, Reg(), todo)
        self.assertEqual(["put", "put"], todo.said)

    def test_left_behind(self):
        self.assertFalse(b.disarm(ROOT, Reg(), NO))

    def test_a_real_one(self):
        """真的登记一回，名字是测试自己的，用完就删。路径里有中文、空格、&。"""
        root = Path("D:/放 软件&的地方/working")
        with patch.object(b, "NAME", f"ok-kibo-test-{os.getpid()}"):
            todo = b.Tasks()
            try:
                self.assertIsNone(todo.get())
                self.assertEqual("", b.arm(root, Reg(), todo))
                text, on = todo.get()
                self.assertTrue(on and b.ours(text, root))
                self.assertIn("<LogonTrigger>", text)
                self.assertIn("InteractiveToken", text)
                self.assertNotIn("HighestAvailable", text)
                with patch.object(todo, "put", side_effect=AssertionError("没变的不重写")):
                    self.assertEqual("", b.arm(root, Reg(), todo))
                self.assertTrue(b.disarm(root, Reg(), todo))
                self.assertIsNone(todo.get())
                todo.drop()
            finally:
                b.Tasks().drop()


class Entry(Case):
    """电脑不让用计划任务的，退回启动项。"""
    def test_there_and_gone(self):
        reg = Reg()
        self.assertEqual("", b.arm(ROOT, reg, NO))
        self.assertEqual(["put"], reg.said)
        self.assertEqual("", b.arm(ROOT, reg, NO))
        self.assertEqual(["put"], reg.said, "没变的不重写")
        self.assertTrue(b.disarm(ROOT, reg, FREE))
        self.assertIsNone(reg.text)
        self.assertTrue(b.disarm(ROOT, reg, FREE))
        self.assertEqual(["put", "drop"], reg.said)

    def test_spaces_and_chinese(self):
        with patch.object(g.sys, "executable", r"D:\张 三\python.exe"):
            words = shlex.split(b.command(ROOT), posix=False)
        self.assertEqual([r'"D:\张 三\python.exe"', "-B", "-P", f'"{ROOT / "src/kibo/boot_start.py"}"'], words)

    def test_another_copy_is_left_alone(self):
        other = b.command(Path("D:/另一份/working"))
        reg = Reg(other)
        self.assertTrue(b.disarm(ROOT, reg, FREE))
        self.assertEqual((other, []), (reg.text, reg.said))
        self.assertEqual("", b.arm(ROOT, reg, NO), "只有一条：后开始的那张说了算")
        self.assertTrue(b.ours(reg.text, ROOT))

    def test_what_can_go_wrong(self):
        self.assertEqual("long", b.arm(Path("D:/" + "很长" * 150), Reg(), NO))
        self.assertEqual("denied", b.arm(ROOT, NoWay(), NO))
        self.assertFalse(b.disarm(ROOT, NoWay(), FREE))
        self.assertEqual("blocked", b.arm(ROOT, Reg(approved=b"\x03" + b"\0" * 11), NO))
        self.assertEqual("", b.arm(ROOT, Reg(approved=b"\x02" + b"\0" * 11), NO))
        os.environ[g.NEVER] = "1"
        reg = Reg()
        self.assertEqual("off", b.arm(ROOT, reg, NO))
        self.assertEqual([], reg.said)

    def test_a_real_registry(self):
        """真的写一回注册表，写在测试自己的一格里，不碰启动项。"""
        import winreg
        place = rf"Software\ok-kibo-test-{os.getpid()}"
        with patch.object(b, "RUN", place), patch.object(b, "APPROVED", place + r"\没有"):
            try:
                self.assertEqual("", b.arm(ROOT, tasks=NO))
                self.assertEqual(b.command(ROOT), b.Registry().get(place))
                self.assertTrue(b.disarm(ROOT, tasks=FREE))
                self.assertIsNone(b.Registry().get(place))
                self.assertTrue(b.disarm(ROOT, tasks=FREE))
            finally:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, place)

    def test_windows_can_run_it(self):
        """照启动项那句话真的跑一回：从别的文件夹、没有 PYTHONPATH 也装得起来。关着（KIBO_NO_GUARDIAN），所以什么都不会打开。"""
        env = {name: value for name, value in os.environ.items() if not name.startswith("PYTHON")} | {g.NEVER: "1"}
        done = subprocess.run([sys.executable, "-B", "-P", b._script(g.ROOT)], cwd=os.environ["SystemRoot"], env=env, capture_output=True, timeout=30, creationflags=0x08000000)
        self.assertEqual((0, b""), (done.returncode, done.stderr))

    def test_only_one_name(self):
        """整份源码里写注册表只认这一个名字、只在当前用户下面。"""
        text = Path(b.__file__).read_text("utf-8")
        self.assertNotIn("HKEY_LOCAL_MACHINE", text)
        self.assertEqual(1, text.count("SetValueEx("))
        self.assertEqual(1, text.count("DeleteValue(key, NAME)"))
        self.assertNotIn("DeleteKey", text)


class System:
    def __init__(self): self.child, self.open, self.started = False, set(), []
    def in_child(self): return self.child
    def open_app(self, mutex): return mutex in self.open
    def start(self, argv, cwd, env=None): self.started.append((argv, cwd, env))
    def stay_up(self, on): self.up = [*getattr(self, "up", []), on]


class Go(Case):
    NOW = 1_000_000.

    def setUp(self):
        super().setUp()
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        self.folder = Path(room.name) / "user_data" / "unattended"
        self.root = Path(room.name) / "软 件"
        self.root.mkdir()
        self.system, self.now = System(), self.NOW
        self.reg, self.todo = Reg(b.command(self.root)), Todo()
        b.arm(self.root, Reg(), self.todo)
        self.save()
        self.beat(g.ON)

    def save(self, at=NOW - 600, **more):
        cs.save({"id": "甲", "list": {}, **more}, folder=self.folder, now=lambda: at)

    def beat(self, state, **more):
        g._dump(self.folder / g.BEAT, {"state": state, "mutex": "锁", "boot": True, "id": "甲", **more})

    def go(self, during=lambda: None):
        def sleep(seconds):
            self.now += seconds
            during()
        return b.go(self.folder, self.root, self.system, self.reg, lambda: self.now, sleep, self.todo)

    def test_opens_it(self):
        for state in (g.ON, g.AGAIN, g.SHUTDOWN):
            self.system.started.clear()
            self.beat(state)
            self.assertEqual("", self.go())
            (argv, cwd, env), = self.system.started
            self.assertEqual(([str(self.root / "main.py"), g.FLAG], str(self.root)), (argv[-2:], cwd))
            self.assertIsNotNone(self.reg.text, "没做完以前留着")
            self.assertIsNotNone(self.todo.text, "没做完以前留着")
            self.assertEqual("1", env["PYTHONNOUSERSITE"])
            self.assertNotIn("PYTHONPATH", env)
            (self.folder / g.STARTS).unlink()

    def log(self):
        path = self.folder / g.LOG
        return path.read_text("utf-8") if path.exists() else ""

    def test_leaves_a_trail(self):
        """1-1 实机：重启以后没打开，日志里一个字都没有，分不出是 Windows 还没轮到它，还是它自己不肯开。"""
        self.go(during=lambda: self.assertIn("登录了", self.log()))
        self.assertIn("打开软件", self.log())

    def test_he_turned_it_off_himself(self):
        """软件是用别的管理员账号开的，登记时看不到他自己关过。登录以后是他本人，看到关着就不开。"""
        self.reg.approved = b"\x03" + b"\0" * 11
        self.assertEqual("blocked", self.go())
        self.assertEqual([], self.system.started)

    def test_this_list_was_not_allowed(self):
        """开关关着开的新单子，上一张登记的那条没删掉（Windows 不让删）：登录了也不许开。旧记录里没写许没许的，当没许。"""
        for said in ({"boot": False}, {"boot": None}, {"id": "乙"}, {"id": ""}, {"id": None}):
            self.beat(g.ON, **said)
            self.assertEqual("notasked", self.go())
        self.assertEqual([], self.system.started)

    def test_says_why_not(self):
        self.beat("stopped")
        self.assertEqual("stopped", self.go())
        self.assertIn("不打开：stopped", self.log())

    def test_an_error_is_written_down(self):
        def broken(*_): raise OSError("开不了")
        self.system.start = broken
        with self.assertRaises(OSError):
            self.go()
        self.assertIn("开不了", self.log())

    def test_not_in_the_background_desktop(self):
        """后台桌面登录的也是他，Windows 在那边也会开一遍：什么都不做，也不删。"""
        self.system.child = True
        self.assertEqual("child", self.go())
        self.assertEqual(([], []), (self.system.started, self.reg.said))

    def nothing(self, why, during=lambda: None, dropped=True):
        self.assertEqual(why, self.go(during))
        self.assertEqual([], self.system.started)
        self.assertEqual((dropped, dropped), (self.reg.text is None, self.todo.text is None))

    def test_he_quit_or_stopped(self):
        for state in (g.QUIT, g.STOPPED, g.OVER, g.KICKED):
            with self.subTest(state):
                self.reg.text = b.command(self.root)
                b.arm(self.root, Reg(), self.todo)
                self.beat(state)
                self.nothing(state)

    def test_nothing_left(self):
        cs.clear(self.folder)
        self.nothing("none")

    def test_done(self):
        self.save(ended="做完了")
        self.nothing("ended")

    def test_kicked(self):
        (self.folder.parent / cs.SIGNED_OUT).write_text("{}", "utf-8")
        self.nothing("kicked")

    def test_kicked_while_waiting(self):
        self.nothing("kicked", lambda: cs.mark_kicked(folder=self.folder))

    def test_too_long_ago(self):
        self.save(at=self.NOW - b.OLD_S - 1)
        self.nothing("late")

    def test_the_clock_went_back(self):
        """存的时候比现在还晚：时钟不对，不知道断了多久，不接。"""
        self.save(at=self.NOW + 3600)
        self.nothing("late")

    def test_deadline(self):
        self.save(deadline=self.NOW - 1)
        self.nothing("late")

    def test_he_opened_it_meanwhile(self):
        self.nothing("open", lambda: self.system.open.add(g.lock_name(str(self.root))), dropped=False)

    def test_updating(self):
        job = self.root.parent / "pyappify-update" / "update-job.json"
        job.parent.mkdir()
        job.write_text("{}", "utf-8")
        os.utime(job, (self.NOW, self.NOW))
        self.nothing(g.UPDATING, dropped=False)

    def test_too_many(self):
        """连着蓝屏：6 小时里开过三回的，等到许了再开，等的时候不让电脑睡；一张单子满六回以后两小时才一回。"""
        for i in range(3):
            g.add_start(self.folder, "甲", "boot", self.NOW - 3600)
        self.assertEqual("", self.go())
        self.assertGreaterEqual(self.now - self.NOW, 5 * 3600)
        self.assertEqual([True, False], self.system.up)
        for i in range(2):
            g.add_start(self.folder, "甲", "boot", self.NOW - 3600)
        last = self.now
        self.save(at=self.now)
        self.assertEqual("", self.go())
        self.assertGreaterEqual(self.now - last, g.SLOW_S)
        self.save(at=self.now, deadline=self.now + 600)
        self.system.started.clear()
        self.nothing("late")


if __name__ == "__main__":
    unittest.main()
