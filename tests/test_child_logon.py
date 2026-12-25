"""后台桌面里要管理员身份的程序怎么开（src/kibo/child_logon.py）。计划任务、助手、登录全是假的，不建任务、不起程序。"""
import ctypes
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, Mock, patch

from ok.child_session import agent_server, client, host, launcher, protocol, win_api

from src.kibo import child_logon as logon, game_launcher, helper_trail

ME, SYSTEM = "S-1-5-21-1-2-3-1001", "S-1-5-90-0-7"
SESSION = 7


class BarredTests(unittest.TestCase):
    def ask(self, *rows):
        with patch.object(logon, "_logons", lambda: list(rows)):
            return logon.barred(SESSION)

    def test_the_layout_windows_uses(self):
        """读错一格，说出来的就是别的东西。64 位的 SECURITY_LOGON_SESSION_DATA。"""
        self.assertEqual((0x40, 0x44, 0x48, 0x88), tuple(getattr(logon._Logon, name).offset for name in ("LogonType", "Session", "Sid", "UserFlags")))
        self.assertEqual(16, ctypes.sizeof(logon._Text))

    def test_yes_no_and_cannot_tell(self):
        self.assertIs(True, self.ask((SESSION, ME, logon.NO_ELEVATION | 0x120)))
        self.assertIs(True, self.ask((SESSION, ME, 0), (SESSION, ME, logon.NO_ELEVATION)), "有一份标着就是不许")
        self.assertIs(False, self.ask((SESSION, ME, 0x120)))
        self.assertIsNone(self.ask(), "看不到不能当成许")
        self.assertIsNone(self.ask((1, ME, logon.NO_ELEVATION)), "别的会话的不算")
        self.assertIsNone(self.ask((SESSION, SYSTEM, 0)), "画桌面用的系统账号不算")
        self.assertIsNone(logon.barred(None))

    def test_an_error_is_cannot_tell(self):
        with patch.object(logon, "_logons", side_effect=OSError):
            self.assertIsNone(logon.barred(SESSION))

    def test_the_log_says_which(self):
        self.assertEqual(3, len({logon.told(answer) for answer in (True, False, None)}))
        self.assertIn("错误 50", logon.told(True))


class DirectTests(unittest.TestCase):
    """助手是管理员身份的，启动器直接开，不经过会报错误 50 的那一套。"""

    def setUp(self):
        self.old = Mock(return_value=({"ok": True, "old": True}, None))
        old = self.old

        class Agent:
            session, elevated = SESSION, True

            def __init__(self):
                self.log = Mock()

            def handle(self, cmd, req):
                return old(cmd, req)

            def window_info(self):
                return {"exists": False}
        self.kind = Agent
        self.note = self.enterContext(patch.object(helper_trail, "note"))
        self.barred = self.enterContext(patch.object(logon, "barred", return_value=True))
        self.open = self.enterContext(patch.object(logon, "open_exe"))
        logon.open_directly("项目", Agent)

    def test_an_exe_is_opened_by_the_helper_itself(self):
        got = self.kind().handle("launch", dict(path=r"D:\游戏\Launcher.EXE", cwd=r"D:\游戏"))
        self.assertEqual(({"ok": True}, None), got)
        self.open.assert_called_once_with(r"D:\游戏\Launcher.EXE", "", r"D:\游戏")
        self.old.assert_not_called()

    def test_everything_else_goes_the_old_way(self):
        plain = self.kind()
        plain.elevated = False
        for agent, cmd, req in ((plain, "launch", dict(path="a.exe")), (self.kind(), "launch", dict(path="a.lnk")), (self.kind(), "ping", {})):
            with self.subTest(cmd=cmd, req=req):
                self.old.reset_mock()
                agent.handle(cmd, req)
                self.old.assert_called_once_with(cmd, req)
        self.open.assert_not_called()

    def test_not_opened_tries_the_old_way_once(self):
        self.open.side_effect = OSError(22, "不支持该请求。", "a.exe", 50)
        agent = self.kind()
        self.assertTrue(agent.handle("launch", dict(path="a.exe"))[0]["old"])
        self.old.assert_called_once()
        self.assertIn("50", agent.log.call_args.args[0])

    def test_the_page_is_told_and_windows_is_asked_once(self):
        agent = self.kind()
        for _ in range(3):
            self.assertEqual(dict(exists=False, barred=True), agent.window_info())
        self.barred.assert_called_once_with(SESSION)
        self.note.assert_called_once()

    def test_put_on_twice_is_once(self):
        now = self.kind.handle
        logon.open_directly("项目", self.kind)
        self.assertIs(now, self.kind.handle)

    def test_the_real_helper_still_has_both(self):
        """框架换了版本、改了名字，这里先知道。"""
        for name in ("handle", "window_info", "restart"):
            self.assertTrue(callable(getattr(agent_server.Agent, name)))


class OpenTests(unittest.TestCase):
    def test_not_through_the_shell(self):
        with patch.object(logon.subprocess, "Popen") as run, patch.object(logon.os, "startfile", create=True) as shell:
            logon.open_exe(r"D:\a b\launcher.exe")
            logon.open_exe(r"D:\a b\pythonw.exe", '"x.py" --raise', "D:\\")
        self.assertEqual([((r'"D:\a b\launcher.exe"',), dict(cwd=r"D:\a b")), ((r'"D:\a b\pythonw.exe" "x.py" --raise',), dict(cwd="D:\\"))], [tuple(call) for call in run.call_args_list])
        shell.assert_not_called()


class Scheduler:
    """假的任务计划程序。"""

    def __init__(self, old=()):
        self.names, self.did, self.plan = list(old), [], MagicMock()
        self.task = NS(RunEx=self.run, LastTaskResult=0x41301)
        self.fail = None

    def GetFolder(self, _path):
        return self

    def NewTask(self, _flags):
        return self.plan

    def GetTasks(self, hidden):
        assert hidden == 1, "我们建的是藏起来的，不带这个看不到"
        return [NS(Name=name) for name in self.names]

    def DeleteTask(self, name, _flags):
        self.did.append("delete")
        self.names.remove(name)

    def RegisterTaskDefinition(self, name, plan, flags, user, password, kind):
        assert (plan, flags, user, password, kind) == (self.plan, 2, None, None, 3), "不存密码，用他登录着的身份"
        self.did.append("create")
        self.names.append(name)
        return self.task

    def run(self, *args):
        self.did.append(("run", *args))
        if self.fail:
            raise self.fail


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(logon, "_owner", lambda _session: "PC\\我"))
        self.scheduler = Scheduler()

    def go(self, wait=lambda: "admin"):
        return logon.run_task(SESSION, "pythonw.exe", "agent.py", "D:\\软件", wait, scheduler=lambda: self.scheduler)

    def test_runs_in_that_session_as_the_person_there(self):
        came, _said = self.go(lambda: self.scheduler.did.append("wait") or "admin")
        self.assertEqual("admin", came)
        self.assertEqual(["create", ("run", None, 4, SESSION, ""), "wait", "delete"], self.scheduler.did, "看到它起来了才删")
        plan = self.scheduler.plan
        self.assertEqual(("PC\\我", 3, 1), (plan.Principal.UserId, plan.Principal.LogonType, plan.Principal.RunLevel))
        self.assertEqual(("PT0S", 5, True), (plan.Settings.ExecutionTimeLimit, plan.Settings.Priority, plan.Settings.Hidden))
        self.assertIs(False, plan.Settings.DisallowStartIfOnBatteries)
        self.assertIs(False, plan.Settings.StopIfGoingOnBatteries)
        action = plan.Actions.Create.return_value
        self.assertEqual(("pythonw.exe", "agent.py", "D:\\软件"), (action.Path, action.Arguments, action.WorkingDirectory))

    def test_nothing_is_left_behind(self):
        """留着一个用最高权限跑的任务，别的程序也能拿去叫。"""
        self.scheduler.names = [logon.TASK + "上次剩的", "别人的任务"]
        self.scheduler.fail = OSError("0x8007052e")
        came, said = self.go()
        self.assertEqual("", came)
        self.assertIn("0x8007052e", said)
        self.assertEqual(["别人的任务"], self.scheduler.names)

    def test_cannot_delete_does_not_lose_the_helper(self):
        with patch.object(self.scheduler, "DeleteTask", side_effect=OSError("拒绝")):
            came, said = self.go()
        self.assertEqual("admin", came)
        self.assertIn("没删掉", said)

    def test_nobody_there(self):
        with patch.object(logon, "_owner", lambda _session: ""):
            self.assertEqual("", self.go()[0])
        self.assertEqual([], self.scheduler.did)


class FollowTests(unittest.TestCase):
    """第一条路是框架自己的，成了什么都不多做。"""

    def setUp(self):
        self.now, self.here, self.log = 0., "", []
        self.first = Mock(return_value=(True, "scheduled"))
        self.first._kibo_second = False                                 # Mock 什么属性都答应，不写明就当成已经包过了
        self.fake = NS(launch_via_system_task=self.first, _agent_launch_args=lambda _folder: "agent.py")
        self.second = self.enterContext(patch.object(logon, "run_task", side_effect=self.ran))
        self.after = "admin"
        self.enterContext(patch.object(logon, "_here", lambda *_: self.here))
        self.enterContext(patch.object(logon, "barred", return_value=None))
        self.enterContext(patch.object(helper_trail, "note", lambda _project, text: self.log.append(text)))
        self.quit = self.enterContext(patch.object(client.AgentClient, "try_call", side_effect=lambda cmd: setattr(self, "here", "")))
        logon.follow("项目", self.fake, sleep=self.pause, clock=lambda: self.now)

    def pause(self, seconds):
        self.now += seconds

    def ran(self, _session, _command, _args, _project, wait):
        self.here = self.after
        return wait(), "0x0"

    def launch(self, **more):
        return self.fake.launch_via_system_task(SESSION, "D:\\软件", **more)

    def test_came_up_as_admin_is_left_alone(self):
        self.here = "admin"
        self.assertEqual((True, "scheduled"), self.launch())
        self.second.assert_not_called()
        self.assertEqual((0., []), (self.now, self.log))

    def test_never_came_up_goes_the_second_way(self):
        done, _said = self.launch()
        self.assertTrue(done)
        self.second.assert_called_once()
        self.quit.assert_not_called()
        self.assertLess(self.now, 25, "外面最多等 30 秒，Python 自己起来还要一两秒")

    def test_an_ordinary_one_makes_room_first(self):
        self.here = "plain"
        self.assertTrue(self.launch()[0])
        self.quit.assert_called_once_with("quit")
        self.assertIn("没有管理员身份", self.log[0])

    def test_the_ordinary_one_comes_back_when_the_second_way_fails(self):
        self.here, self.after = "plain", ""
        self.assertEqual((True, "scheduled"), self.launch())
        self.assertEqual(2, self.first.call_count)

    def test_still_ordinary_is_kept_and_not_started_over_and_over(self):
        self.here = self.after = "plain"
        self.assertTrue(self.launch()[0])
        self.assertEqual(1, self.first.call_count)

    def test_both_failed_says_what_the_first_said(self):
        self.first.return_value, self.after = (False, "schtasks /Create failed"), ""
        self.assertEqual((False, "schtasks /Create failed"), self.launch())
        self.assertLess(self.now, 10, "任务都没建成的，不用等它")

    def test_an_error_in_the_second_way_does_not_get_out(self):
        self.second.side_effect = RuntimeError("COM")
        self.assertEqual((True, "scheduled"), self.launch())
        self.assertIn("COM", self.log[-1])

    def test_he_turned_admin_off(self):
        self.assertEqual((True, "scheduled"), self.launch(elevate=False))
        self.second.assert_not_called()

    def test_put_on_twice_is_once(self):
        now = self.fake.launch_via_system_task
        logon.follow("项目", self.fake)
        self.assertIs(now, self.fake.launch_via_system_task)

    def test_the_framework_still_calls_it_by_that_name(self):
        """框架里两处都是用到的时候才按名字找它，换掉才管用。"""
        for step in (launcher.launch_agent_in_session, launcher._launch_via_host_uac):
            self.assertTrue(callable(step))
        self.assertIn("launch_via_system_task", launcher.launch_agent_in_session.__code__.co_names)


class HereTests(unittest.TestCase):
    def test_only_this_sign_in_and_only_alive(self):
        for info, alive, want in ((dict(session=SESSION, elevated=True), 1, "admin"), (dict(session=SESSION, elevated=False), 1, "plain"),
                                  (dict(session=3, elevated=True), 1, ""), (dict(session=SESSION, elevated=True), None, ""), (None, 1, ""), (dict(session=SESSION), 1, "")):
            with self.subTest(info=info, alive=alive), tempfile.TemporaryDirectory() as folder, patch.object(protocol, "agent_file", lambda _p: str(Path(folder) / "a.json")), \
                    patch.object(protocol, "read_json", lambda _p: info), patch("src.kibo.helpers_alive.process", lambda _info: alive):
                self.assertEqual(want, logon._here("项目", SESSION))


class LauncherTests(unittest.TestCase):
    """点「我来打开」：请助手去开，不要人在里面点。"""

    def setUp(self):
        self.enterContext(patch.object(win_api, "child_session_id", lambda: SESSION))
        self.rows = self.enterContext(patch.object(game_launcher, "_processes", return_value=[]))
        self.game = self.enterContext(patch.object(game_launcher, "game_path", return_value=Path("D:/游戏/game.exe")))
        self.path = self.enterContext(patch.object(game_launcher, "launcher_path", return_value=Path("D:/游戏/launcher.exe")))
        self.call = Mock()
        self.manager = NS(child_session_client=lambda: NS(call=self.call))

    def test_asks_the_helper(self):
        self.assertEqual("opened", logon.open_launcher(self.manager))
        self.call.assert_called_once_with("launch", path=str(Path("D:/游戏/launcher.exe")), cwd=str(Path("D:/游戏")))

    def test_the_game_is_already_in_there(self):
        name = next(iter(game_launcher.GAME_EXES)).lower()
        self.rows.return_value = [(SESSION, 5, name)]
        self.assertEqual("already", logon.open_launcher(self.manager))
        self.call.assert_not_called()

    def test_not_knowing_where_it_is(self):
        self.path.return_value = None
        self.assertEqual("unknown", logon.open_launcher(self.manager))
        self.game.side_effect = game_launcher.LaunchPaused("只找到日服")
        self.assertEqual("unknown", logon.open_launcher(self.manager))
        self.call.assert_not_called()

    def test_the_number_stays_in_the_log(self):
        self.call.side_effect = protocol.AgentError(r"launch failed: OSError(22, '不支持该请求。', 'C:\Users\某人\launcher.exe', 50)")
        with self.assertLogs(logon.logger, "WARNING") as log:
            self.assertEqual("failed", logon.open_launcher(self.manager))
        self.assertIn("50)", log.output[0])
        self.assertNotIn("某人", log.output[0])


class WordsTests(unittest.TestCase):
    def test_each_kind_of_computer_gets_a_way_out(self):
        from src.ui import desk
        for kind, said in (("", "多半"), ("protected", "「管理员保护」"), ("builtin", "自带的 Administrator")):
            with self.subTest(kind), patch.object(logon, "account", lambda kind=kind: kind):
                words = desk.halfway("late", "tried", here=True)
                for part in (said, "不用在里面再开一个", "不支持该请求", "用我现在的桌面", "打包"):
                    self.assertIn(part, words)
                self.assertNotIn(said, desk.halfway("late", "", here=True), "还没试完，先不说")


if __name__ == "__main__":
    unittest.main()
