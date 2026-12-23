"""后台桌面里的截图助手由我们的 src/kibo/child_session/agent.py 起：占住 COM 公寓、照样走框架那一套、起别的助手时还是起这一份。"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ok.child_session import host, launcher
from src.kibo.child_apps import ProcessRow, allow_desktop, child_sessions
from src.ui import ok_patches

ROOT = Path(__file__).resolve().parents[1]
OURS = ROOT / "src" / "kibo" / "child_session" / "agent.py"
# 第一条线程载入截图那一套、要一次工厂，结束；等系统来得及卸组件；第二条线程用框架缓存着的同一个工厂。没有占住时这里必崩
TWO_THREADS = """
import ctypes, runpy, sys, threading, time
ctypes.windll.kernel32.SetErrorMode(0x8003)          # 真崩了也别弹窗
if {keep}: runpy.run_path({ours!r}, run_name="ours")["keep_com"]()
def use():
    from ok.rotypes.roapi import GetActivationFactory
    from ok.rotypes.Windows.Graphics.Capture import IGraphicsCaptureItemInterop
    GetActivationFactory("Windows.Graphics.Capture.GraphicsCaptureItem").astype(IGraphicsCaptureItemInterop)
def run():
    thread = threading.Thread(target=use); thread.start(); thread.join()
run(); time.sleep(2.5); run()
import os; os._exit(7)
"""


def python(*args, **more):
    return subprocess.run([sys.executable, "-X", "utf8", *args], cwd=ROOT, capture_output=True, timeout=120, creationflags=0x08000000, **more)


class KeepTests(unittest.TestCase):
    def test_second_connection_does_not_step_on_an_unloaded_dll(self):
        done = python("-c", TWO_THREADS.format(keep=True, ours=str(OURS)))
        self.assertEqual(7, done.returncode, done.stderr.decode("utf-8", "replace")[-1500:])


class InstalledTests(unittest.TestCase):
    def test_it_starts_where_the_framework_sits_beside_the_app(self):
        """装好的软件里没有公共库里的 ok，它在软件自己的文件夹里（working/ok）。-S 让 Python 看不见公共库，当前文件夹也不在软件里。"""
        with tempfile.TemporaryDirectory() as folder:
            home, inner = Path(folder, "working"), Path(folder, "working", "ok", "child_session")
            script = home / "src" / "kibo" / "child_session" / "agent.py"
            for path in (inner, script.parent):
                path.mkdir(parents=True)
            script.write_bytes(OURS.read_bytes())
            for path, text in ((home / "ok" / "__init__.py", ""), (inner / "__init__.py", ""), (inner / "host.py", ""), (inner / "agent_server.py", ""),
                               (inner / "agent.py", "def main():\n    print('started', __file__)\n    return 0\n")):
                path.write_text(text, encoding="utf-8")
            done = subprocess.run([sys.executable, "-S", "-E", "-X", "utf8", str(script), "--project", str(home)], cwd=folder, capture_output=True, timeout=60, creationflags=0x08000000)
            self.assertEqual(0, done.returncode, done.stderr.decode("utf-8", "replace")[-800:])
            self.assertIn("started", done.stdout.decode("utf-8", "replace"))


class RealPixelsTests(unittest.TestCase):
    """Windows 显示缩放不是 100% 的电脑：不说一声自己要真实像素，系统就把 1920×1080 的窗口报成 1536×864（125%），
    截图照着裁，四边都没了。12-24 一位玩家的日志：小地图一直认不出，说成「像在放剧情」。"""
    ASK = "import ctypes; how = ctypes.c_int(-1); ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(how)); print('看到的是', how.value)"

    def test_what_goes_wrong_without_it(self):
        from ok.device.capture_methods.bitblt_utils import get_crop_point
        self.assertEqual((0, 0), get_crop_point(1920, 1080, 1920, 1080))
        self.assertEqual((192, 24), get_crop_point(1920, 1080, 1536, 864), "左右各裁掉 192，小地图没了一大半")

    def test_the_picture_helper_asks_for_them_first(self):
        with tempfile.TemporaryDirectory() as folder:
            home, inner = Path(folder, "working"), Path(folder, "working", "ok", "child_session")
            script = home / "src" / "kibo" / "child_session" / "agent.py"
            for path in (inner, script.parent):
                path.mkdir(parents=True)
            script.write_bytes(OURS.read_bytes())
            for path, text in ((home / "ok" / "__init__.py", ""), (inner / "__init__.py", self.ASK), (inner / "host.py", ""), (inner / "agent_server.py", ""),
                               (inner / "agent.py", "def main():\n    return 0\n")):
                path.write_text(text, encoding="utf-8")
            done = subprocess.run([sys.executable, "-S", "-E", "-X", "utf8", str(script)], cwd=folder, capture_output=True, timeout=60, creationflags=0x08000000)
            self.assertIn("看到的是 2", done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")[-800:])

    def test_so_does_the_one_that_clicks(self):
        with tempfile.TemporaryDirectory() as folder:
            done = python("-c", "import src.kibo.camera_agent as a; a._is_admin = lambda: False; a.main(['--elevated']); " + self.ASK, env={**os.environ, "LOCALAPPDATA": folder})
            self.assertIn("看到的是 2", done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")[-800:])


class CrashBoxTests(unittest.TestCase):
    """后台桌面里别的程序崩了，「停止工作」的框盖在游戏中间，挥刀那一下按不到游戏上（12-23 验收时真的碰到）。"""
    ALL = {1: ("#32770", True, "WerFault.exe", "QuickLook.exe"),           # 就是这一种
           2: ("#32770", False, "WerFault.exe", "QuickLook.exe"),          # 看不见的
           3: ("#32770", True, "notepad.exe", None),                      # 别的程序自己的对话框
           4: ("UnityWndClass", True, "AzurPromilia.exe", None),
           5: ("#32770", True, "WerFault.exe", "AzurPromilia.exe"),        # 游戏崩了，由开游戏的那边管
           6: ("#32770", True, "WerFault.exe", "pythonw.exe")}             # 我们的助手崩了，由 helpers_alive 管

    def close(self, session, console):
        import ctypes
        import psutil
        import win32gui
        import win32process
        from src.kibo import camera_agent
        sent = []
        def process(pid):
            _cls, _shown, name, fell = self.ALL[pid]
            return SimpleNamespace(name=lambda: name, parent=lambda: fell and SimpleNamespace(name=lambda: fell))
        with patch.object(camera_agent, "_session_id", lambda: session), patch.object(ctypes, "windll", SimpleNamespace(kernel32=SimpleNamespace(WTSGetActiveConsoleSessionId=lambda: console))), \
                patch.multiple(win32gui, EnumWindows=lambda look, extra: [look(one, extra) for one in self.ALL], GetClassName=lambda one: self.ALL[one][0], IsWindowVisible=lambda one: self.ALL[one][1],
                               PostMessage=lambda *what: sent.append(what)), \
                patch.object(win32process, "GetWindowThreadProcessId", lambda one: (0, one)), patch.object(psutil, "Process", process):
            return camera_agent.close_crash_boxes(), sent

    def test_only_the_box_of_another_program(self):
        self.assertEqual((["QuickLook.exe"], [(1, 0x0010, 0, 0)]), self.close(session=33, console=1))

    def test_never_on_his_own_desktop(self):
        self.assertEqual(([], []), self.close(session=1, console=1))
        self.assertEqual(([], []), self.close(session=None, console=1))


class AllowTests(unittest.TestCase):
    """新电脑上 Windows 的「子会话」默认是关的。主人这台早就开过，12-23 照着代码才查出来：选了推荐的「在后台跑」，点开始要白等两分钟。"""
    def windows(self, on, admin=True, lets=True):
        from ok.child_session import win_api
        now, asked = [on], []
        def enable(want=True):
            asked.append(want)
            now[0] = now[0] or lets
            return lets
        self.enterContext(patch.multiple(win_api, is_enabled=lambda: now[0], is_elevated=lambda: admin, enable=enable))
        return asked

    def test_only_switched_on_when_it_is_off(self):
        for on, admin, lets, want, asked in ((True, True, True, "", []), (True, False, True, "", []), (False, True, True, "", [True]), (False, False, True, "admin", []), (False, True, False, "no", [True])):
            with self.subTest(on=on, admin=admin, lets=lets):
                calls = self.windows(on, admin, lets)
                self.assertEqual((want, asked), (allow_desktop(), calls))

    def test_a_windows_without_it(self):
        from ok.child_session import win_api
        with patch.object(win_api, "is_enabled", side_effect=AttributeError("WTSIsChildSessionsEnabled")):
            self.assertEqual("no", allow_desktop())

    def test_every_way_of_starting_the_desktop_goes_through_it(self):
        """点「启动」、点开始跑图、软件自己连，最后都是 ChildSessionTab.start_session。"""
        from ok.ui.qt.child_session import child_session_tab as tab
        before = {name: getattr(tab.ChildSessionTab, name) for name in vars(tab.ChildSessionTab)}
        self.addCleanup(lambda: [setattr(tab.ChildSessionTab, name, was) for name, was in before.items() if getattr(tab.ChildSessionTab, name) is not was])
        for on, admin in ((False, True), (False, False)):
            begun = []
            with self.subTest(admin=admin), patch.object(tab.ChildSessionTab, "start_session", lambda _tab, ask_password=False: begun.append(ask_password)), \
                    patch.object(tab.ChildSessionTab, "_apply_status", lambda _tab, _status: None):
                calls = self.windows(on, admin)
                ok_patches.install_child_login_items()
                tab.ChildSessionTab.start_session(None, ask_password=True)
                self.assertEqual(([True], [True] if admin else []), (begun, calls), "开不了的也往下走，框架自己会说缘故")


class StartTests(unittest.TestCase):
    def test_runs_the_frameworks_own_agent(self):
        """当脚本起：走到框架的 run()，认出不在后台桌面里，写一行日志就退。"""
        with tempfile.TemporaryDirectory() as folder:
            done = python(str(OURS), "--project", folder, "--elevated")
            self.assertEqual(0, done.returncode, done.stderr.decode("utf-8", "replace")[-1500:])
            told = (Path(folder) / "logs" / "child_session_agent.log").read_text(encoding="utf-8")
            self.assertIn("agent start", told)
            self.assertIn("not in a child session", told)
            self.assertTrue((Path(folder) / "logs" / "child_session_crash.txt").is_file())      # 真崩了，每条线程停在哪一行会写在这里

    def test_helpers_it_starts_are_ours_too(self):
        """要管理员的那条路会先起一个小助手，再由它去起真的那个；它「重开自己」时也在自己的文件夹里找。"""
        code = ("import runpy, sys; from ok.child_session import agent, agent_server, host, launcher\n"
                "agent.main = lambda: print(host.agent_script(), launcher._agent_launch_args('P'), agent_server.__file__, sep='\\n') or 0\n"
                f"sys.argv = ['x', '--project', '.']; runpy.run_path({str(OURS)!r}, run_name='__main__')")
        done = python("-c", code)
        script, args, server = done.stdout.decode("utf-8").splitlines()[-3:]
        self.assertTrue(os.path.samefile(OURS, script))
        self.assertIn(script, args)
        self.assertEqual(os.path.dirname(script), os.path.dirname(server))

    def test_still_starts_when_com_cannot_be_kept(self):
        code = ("import ctypes, runpy, sys; from ok.child_session import agent\n"
                "agent.main = lambda: print('起来了') or 0\n"
                "ctypes.windll.ole32.CoIncrementMTAUsage = None\n"
                f"sys.argv = ['x', '--project', '.']; runpy.run_path({str(OURS)!r}, run_name='__main__')")
        self.assertIn("起来了", python("-c", code).stdout.decode("utf-8"))


class WiredTests(unittest.TestCase):
    def test_the_app_starts_our_copy(self):
        with patch.object(host, "agent_script", host.agent_script):
            ok_patches.use_our_agent()
            self.assertTrue(os.path.samefile(OURS, host.agent_script()))
            self.assertIn(host.agent_script(), launcher._agent_launch_args(str(ROOT)))
            row = ProcessRow(5, "pythonw.exe", argv=("pythonw", host.agent_script()))
            self.assertEqual({5}, child_sessions([row], 1))                    # 按命令行认助手的地方照样认得


if __name__ == "__main__":
    unittest.main()
