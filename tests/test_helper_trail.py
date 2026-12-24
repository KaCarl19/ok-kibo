"""助手为什么没起来，日志里看得出来（src/kibo/helper_trail.py）。计划任务是假的，登记文件写在临时目录。"""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ok.child_session import launcher, protocol

from src.kibo import child_apps, helper_trail as trail

ROOT = Path(__file__).resolve().parents[1]


class Folder(unittest.TestCase):
    def setUp(self):
        self.project = Path(self.enterContext(tempfile.TemporaryDirectory())) / "软件"
        self.project.mkdir()
        self.file = self.project / "agent.json"
        self.enterContext(patch.object(protocol, "agent_file", lambda _project: str(self.file)))

    @property
    def written(self):
        return (self.project / "logs" / trail.FILE).read_text(encoding="utf-8")


class NoteTests(Folder):
    def test_names_and_folders_are_left_out(self):
        trail.note(self.project, f"start {self.project}\\python\\pythonw.exe project={self.project} C:\\Users\\某某人\\AppData\\x.txt c:/users/Someone/y D:\\\\Users\\\\abc\\\\z")
        trail.note(self.project, "agent start child_session=True (remote=True client='MY-PC') C:\\Users\\O'Brien\\x C:\\Users\\O'Neil")
        for never in ("某某人", "Someone", "abc", "MY-PC", "Brien", str(self.project)):
            self.assertNotIn(never, self.written)
        for kept in ("start", "pythonw.exe", "x.txt", "软件文件夹"):
            self.assertIn(kept, self.written)

    def test_no_folder_leaves_the_words_whole(self):
        self.assertEqual("agent start", trail.plain("agent start", ""))

    def test_cannot_write_is_not_an_error(self):
        (self.project / "logs").write_text("占着", encoding="utf-8")
        trail.note(self.project, "写不进去")

    def test_does_not_grow_for_ever(self):
        for _ in range(60):
            trail.note(self.project, "一" * 4000)
        self.assertLess((self.project / "logs" / trail.FILE).stat().st_size, 2 * trail.MOST)

    def test_every_step_of_the_scheduled_task_is_kept(self):
        """计划任务建没建成、叫没叫起来、它自己返回什么，以前只有失败的那一步留一句。"""
        asked = []

        def run(args, timeout=15.):
            asked.append(args[0])
            return (0, '"我的电脑名","\\\\OkScript_x","N/A","Ready","Interactive","2026/12/24 15:31:00","2147942405","某某人"') if args[0] == "/Query" else (0, "SUCCESS")
        with patch.object(launcher, "_run_schtasks", run):
            trail.follow(self.project, launcher)
            trail.follow(self.project, launcher)                    # 装两遍也只记一遍
            for step in ("/Create", "/Run", "/Delete"):
                self.assertEqual((0, "SUCCESS"), launcher._run_schtasks([step, "/TN", "OkScript_x"]))
        self.assertEqual(["/Create", "/Run", "/Query", "/Delete"], asked)
        for said in ("/Create 返回 0", "/Run 返回 0", "0x80070005"):
            self.assertIn(said, self.written)
        for never in ("我的电脑名", "某某人"):
            self.assertNotIn(never, self.written)

    def test_the_admin_try_that_failed_is_not_lost(self):
        """先用管理员那份起，没成（比如错误 50）再用普通的，成了框架就只留后一句。12-24 有人在里面开启动器弹「不支持该请求」，多半就是它。"""
        def start(_token, session, _line, _folder, elevated):
            return (False, 0, f"CreateProcessAsUserW failed for session {session} (error 50)") if elevated else (True, 9, "launched")
        agent = SimpleNamespace(_boot_log=lambda _message: None)
        with patch.object(launcher, "_create_process_as_user", start), patch.object(launcher, "_run_schtasks", lambda *_: (0, "")), \
                patch.object(launcher, "_try_get_linked_elevated_token", lambda _token: None):
            trail.watch_agent(self.project, agent, launcher)
            for _ in range(3):                                      # 那边每 0.4 秒试一次，一样的只记一遍
                self.assertFalse(launcher._create_process_as_user(1, 7, "x", "y", elevated=True)[0])
            self.assertEqual((True, 9, "launched"), launcher._create_process_as_user(1, 7, "x", "y", elevated=False))
        self.assertEqual(1, self.written.count("error 50"))
        self.assertIn("管理员", self.written)

    def test_whether_that_sign_in_has_an_admin_side(self):
        """没拿到管理员那一份，助手就只有普通身份。为什么开不了要管理员身份的程序，先看这一句。"""
        for has, said in ((None, "没拿到管理员那一份"), (5, "有管理员那一份")):
            with self.subTest(said), patch.object(launcher, "_create_process_as_user", lambda *_a, **_k: (True, 9, "")), patch.object(launcher, "_run_schtasks", lambda *_: (0, "")), \
                    patch.object(launcher, "_try_get_linked_elevated_token", lambda _token: has):
                trail.watch_agent(self.project, SimpleNamespace(_boot_log=lambda _message: None), launcher)
                for _ in range(3):
                    self.assertEqual(has, launcher._try_get_linked_elevated_token(None), "只看一眼，结果照旧交给框架")
                self.assertEqual(1, self.written.count("，" + said))

    def test_a_failed_step_keeps_what_windows_said(self):
        with patch.object(launcher, "_run_schtasks", lambda args, timeout=15.: (1, "ERROR: Access is denied.")):
            trail.follow(self.project, launcher)
            self.assertEqual(1, launcher._run_schtasks(["/Create"])[0])
        self.assertIn("/Create 返回 1：ERROR: Access is denied.", self.written)


class ClueTests(Folder):
    def test_what_kind_of_computer(self):
        """两位玩家在后台桌面里都开不了要管理员身份的程序，我们的电脑从不询问，复现不了：版本和怎么询问要写在线索里。"""
        said = trail.clues(self.project, 3)
        for part in ("Windows ", "EnableLUA=", "ConsentPromptBehaviorAdmin=", "PromptOnSecureDesktop=", "TypeOfAdminApprovalMode="):
            self.assertIn(part, said)
        with patch("winreg.OpenKey", side_effect=OSError):
            self.assertIn("读不到", trail.clues(self.project, 3))

    def test_nothing_at_all(self):
        said = trail.clues(self.project, 3)
        self.assertIn("没有登记", said)
        self.assertIn("没有留下起助手的记录", said)

    def test_puts_the_three_together(self):
        trail.note(self.project, "launch-in-session result ok=True msg=launched agent (admin, pid=41) in session 3")
        (self.project / "logs" / "child_session_agent.log").write_text("2026-12-24 15:31:00 agent start pid=41 session=3\n2026-12-24 15:31:01 listening on 5000\n", encoding="utf-8")
        self.file.write_text(json.dumps(dict(pid=2 ** 31 - 3, port=5000, session=3, token="口令abc", elevated=True, started=time.time())), encoding="utf-8")
        said = trail.clues(self.project, 3)
        for part in ("会话 3", "进程没了", "launched agent", "listening on 5000", "没有自己收尾"):
            self.assertIn(part, said)
        self.assertNotIn("口令abc", said)
        self.assertNotIn("\n", said, "日志里一行写完")
        with (self.project / "logs" / "child_session_agent.log").open("a", encoding="utf-8") as log:
            log.write("2026-12-24 15:32:00 agent stopped\n")
        self.assertNotIn("没有自己收尾", trail.clues(self.project, 3))

    def test_another_sign_in_is_called_that(self):
        self.file.write_text(json.dumps(dict(pid=1, port=5000, session=2, started=time.time())), encoding="utf-8")
        self.assertIn("是上一次登录留下的", trail.clues(self.project, 3))

    def test_a_broken_file_does_not_raise(self):
        self.file.write_text("[1, 2", encoding="utf-8")
        self.assertIn("没有登记", trail.clues(self.project, 3))
        self.file.write_text(json.dumps(dict(session="x")), encoding="utf-8")
        self.assertTrue(trail.clues(self.project, 3))


class AgentTests(unittest.TestCase):
    def test_our_agent_leaves_its_return_code(self):
        """真的起一次我们那一份 agent.py：在自己的桌面上，它说「不在后台桌面里」就退。起它的记录里要有头有尾。"""
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "src/kibo/child_session/agent.py"), "--project", folder, "--elevated"],
                                  env={**__import__("os").environ, "LOCALAPPDATA": folder}, capture_output=True, timeout=60, creationflags=0x08000000)
            self.assertEqual(0, done.returncode, done.stderr.decode("utf-8", "replace")[-800:])
            told = (Path(folder) / "logs" / trail.FILE).read_text(encoding="utf-8")
        self.assertIn("start", told)
        self.assertIn("返回 0", told)
        self.assertNotIn(folder, told)


class SignedInTests(unittest.TestCase):
    """人到底登录进去没有：先信 Windows，再听画面控件的，两边对不上就说不准。"""

    def test_who_is_believed(self):
        for user, told, want in ((True, True, True), (True, False, True), (False, False, False), (False, True, None), (None, True, True), (None, False, None)):
            with self.subTest(user=user, told=told):
                self.assertIs(want, child_apps.signed_in(user, told))

    def test_asks_windows(self):
        from ok.child_session import win_api
        for raw, want in (("某人\0".encode("utf-16-le"), True), (b"\0\0", False), (b"", False), (None, None)):
            with self.subTest(raw=raw), patch.object(win_api, "_session_info", lambda session, kind: raw if (session, kind) == (7, 5) else self.fail("问错了")):
                self.assertIs(want, child_apps.has_user(7))
        with patch.object(win_api, "_session_info", side_effect=OSError):
            self.assertIsNone(child_apps.has_user(7))
        self.assertIsNone(child_apps.has_user(None))
        self.assertIs(True, child_apps.has_user(win_api.current_session_id()), "真的问一次：跑测试的这个桌面上有人登录着")


if __name__ == "__main__":
    unittest.main()
