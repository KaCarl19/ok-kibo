"""真的起进程：一个假软件被结束，小程序把它重新打开；卡死的由小程序结束掉。用自己的桌面那一种，后台桌面一下都不碰，注册表也不碰。"""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from src.kibo import chain_save as cs, guardian as g
from src.kibo.guard_os import Os

# 假软件：报平安，直到看见 stop；看见 freeze 就卡死，谁叫都不听
APP = '''
import ctypes, os, sys, time
from pathlib import Path
root, folder, hire = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, root)
from src.kibo import guardian as g
class Boot:
    arm = disarm = staticmethod(lambda: "")
g._boot = Boot
g.BEAT_S = .5
link = g.Link(folder, argv=[sys.executable, "-B", "-X", "utf8", __file__, root, str(folder), hire, g.FLAG], leave=lambda: os._exit(0))
if hire == "no":
    link._hire = lambda: True
again = g.FLAG in sys.argv
if again and not link.hello():
    sys.exit(3)
lock = ctypes.windll.kernel32.CreateMutexW(None, False, g.lock_name(os.getcwd()))
link.begin("甲", back=False)
with (folder / "runs.txt").open("a", encoding="utf-8") as out:
    out.write(f"{os.getpid()} {int(again)}\\n")
until = time.monotonic() + 50
while time.monotonic() < until and not (folder / "stop").exists():
    if (folder / "freeze").exists() and not again:
        link.asked = lambda: False
        time.sleep(60)
    link.beat()
    time.sleep(.2)
link.over()
'''


class Real(unittest.TestCase):
    def setUp(self):
        room = tempfile.TemporaryDirectory(prefix="看着 软件")
        self.addCleanup(room.cleanup)
        self.folder = Path(room.name) / "user_data" / "unattended"
        self.folder.mkdir(parents=True)
        self.script, self.pids = Path(room.name) / "假 软件.py", []
        self.script.write_text(APP, "utf-8")
        self.addCleanup(self.stop)
        self.assertTrue(cs.save({"id": "甲", "list": {}}, folder=self.folder))

    def open(self, hire):
        env = {name: value for name, value in os.environ.items() if name != g.NEVER}
        self.app = subprocess.Popen([sys.executable, "-B", "-X", "utf8", str(self.script), str(g.ROOT), str(self.folder), hire], cwd=self.script.parent, env=env, creationflags=0x08000000)

    def stop(self):
        """假软件都收掉，等它们和小程序退干净，临时文件夹才删得掉。"""
        (self.folder / "stop").touch()
        system, until = Os(), time.monotonic() + 15
        while time.monotonic() < until:
            guard, beat = g._load(self.folder / g.GUARD), g._load(self.folder / g.BEAT)
            if not any(system.alive(row.get("pid"), row.get("born") or 0) for row in (guard, beat) if row.get("pid") != os.getpid()):
                break
            time.sleep(.2)
        if (app := getattr(self, "app", None)) is not None:
            app.wait(5)

    def runs(self):
        try:
            return [tuple(map(int, line.split())) for line in (self.folder / "runs.txt").read_text("utf-8").splitlines()]
        except OSError:
            return []

    def wait(self, test, seconds):
        until = time.monotonic() + seconds
        while not test():
            self.assertLess(time.monotonic(), until, (self.folder / g.LOG).read_text("utf-8") if (self.folder / g.LOG).exists() else "小程序没有写日志")
            time.sleep(.1)

    def test_ended_and_comes_back(self):
        self.open("yes")
        self.wait(lambda: g._load(self.folder / g.GUARD).get("doing") == "watch", 15)
        (pid, again), = self.runs()
        self.assertEqual(0, again)
        os.kill(pid, signal.SIGTERM)                            # 自己起的假软件
        self.wait(lambda: len(self.runs()) == 2, 25)
        second, again = self.runs()[1]
        self.assertEqual(1, again)
        self.assertNotEqual(pid, second)
        self.assertEqual(1, len(g._starts(self.folder)))
        (self.folder / "stop").touch()
        self.wait(lambda: g._load(self.folder / g.GUARD).get("doing") == "ended", 15)
        self.assertEqual(2, len(self.runs()))

    def test_frozen_is_ended(self):
        self.open("no")
        self.wait(self.runs, 15)
        pid, said = self.runs()[0][0], []
        born = Os().who(pid)[0]
        with patch.multiple(g, STALE_S=4., ASK_S=2., REST_S=1., POLL_S=.3):
            watching = threading.Thread(target=lambda: said.append(g.Guardian(self.folder, Os(), root=self.folder).run()))
            watching.start()
            (self.folder / "freeze").touch()
            self.wait(lambda: len(self.runs()) == 2, 25)
            self.assertFalse(Os().alive(pid, born))
            (self.folder / "stop").touch()
            watching.join(15)
        self.assertEqual([g.OVER], said)

    def test_only_the_very_same_process(self):
        self.open("no")
        self.wait(self.runs, 15)
        system, pid = Os(), self.runs()[0][0]
        born, name = system.who(pid)
        self.assertTrue(born and name.startswith("python"))
        self.assertTrue(system.alive(pid, born))
        self.assertTrue(system.open_app(g.lock_name(str(self.script.parent))))
        self.assertFalse(system.open_app(g.lock_name("没有这个地方")))
        for wrong in ((pid, born + 1, name), (pid, born, "azurpromilia.exe"), (pid, 0, name), (os.getpid(), *system.who(os.getpid())), (None, born, name), (4, born, name)):
            self.assertFalse(system.end(*wrong), wrong)
        self.assertTrue(system.alive(pid, born))
        self.assertTrue(system.end(pid, born, name))
        self.wait(lambda: not system.alive(pid, born), 5)

    def test_how_it_went_away(self):
        """拿着句柄的进程没了以后，问得出退出代码：正常退出 0，结束进程的那个函数给 1（任务管理器也是），被别的程序结束的照它给的。"""
        system, run = Os(), lambda code: subprocess.Popen([sys.executable, "-c", code], creationflags=0x08000000, stdin=subprocess.PIPE)
        for code, end, want in (("input()", None, 0), ("import time; time.sleep(30)", lambda app: app.kill(), 1), ("import time; time.sleep(30)", lambda app: os.kill(app.pid, signal.SIGTERM), 15)):
            with self.subTest(want):
                self.app = app = run(code)
                born = system.who(app.pid)[0]
                system.hold(app.pid, born)
                self.assertIsNone(system.code(app.pid, born), "还在")
                with app:
                    end(app) if end else app.communicate(b"\n")
                app.wait(10)
                self.assertEqual(want, system.code(app.pid, born))
                self.assertIsNone(system.code(app.pid, born + 1))
        system.hold(4, 1)
        system.hold(app.pid, born + 1)
        self.assertIn(system._held[1], (born, None), "几时开的对不上的不拿")
        self.assertFalse(system.end(app.pid, born, "notepad.exe"))

    def test_keeps_the_computer_up(self):
        system = Os()
        system.stay_up(True)
        system.stay_up(False)

    def test_looking_only(self):
        """问得到、不出错就行：在自己的桌面上跑，没有正在关机。"""
        system = Os()
        self.app = subprocess.Popen([sys.executable, "-c", ""], creationflags=0x08000000)
        self.assertFalse(system.going_down())
        self.assertIn(type(system.child()), (int, type(None)))
        self.assertIn(system.in_child(), (True, False))
        self.assertFalse(system.empty(system._own()))
        for session in (0, system._own(), None):
            self.assertFalse(system.sign_off(session), "自己的桌面、系统的，都不许注销")


if __name__ == "__main__":
    unittest.main()
