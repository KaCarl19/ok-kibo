"""登录后台桌面时拦着别的自启软件，怎么断都要改得回来（玩家 12-30 报的：从此电脑上别的软件开机都不开了）。注册表是假的；只有最后直接开小程序那一条会看一眼真的，不改。"""
import json
import unittest
from unittest import mock

from src.kibo import startup_apps as sa


class Fake:
    """假的注册表。deny：写不进、删不掉的名字。log：先后做了什么。"""

    def __init__(self, **values):
        self.values, self.deny, self.log = dict(values), set(), []

    def get(self, name):
        return self.values.get(name)

    def put(self, name, value):
        if name in self.deny:
            raise PermissionError(5, "拒绝访问")
        self.values[name] = value
        self.log.append(("put", name))

    def can(self, name):
        return name not in self.deny

    def drop(self, name):
        if name in self.deny:
            raise PermissionError(5, "拒绝访问")
        self.values.pop(name, None)
        self.log.append(("drop", name))


def guard(reg, hire=lambda token: None, timeout=0):
    return sa.Guard(timeout, reg, hire)


class Login(unittest.TestCase):
    def test_puts_back_what_was_there(self):
        for before in ({}, {sa.MINE: 0}, {sa.EVERYONE: 0}, {sa.MINE: 0, sa.EVERYONE: 0}):
            reg = Fake(**before)
            one = guard(reg)
            self.assertEqual((1, 1), (reg.values[sa.MINE], reg.values[sa.EVERYONE]))
            one.restore()
            self.assertEqual(reg.values, before)
            one.restore()                                   # 多叫一次没事
            self.assertEqual(reg.values, before)

    def test_writes_it_down_and_hires_before_changing_anything(self):
        reg = Fake()
        guard(reg, hire=lambda token: reg.log.append(("hire", token)))
        self.assertEqual([("put", sa.NOTE), "hire", ("put", sa.MINE), ("put", sa.EVERYONE)], [one if one[0] != "hire" else "hire" for one in reg.log])

    def test_killed_then_opened_again(self):
        """15 秒里软件被结束：内存里的都没了，下一次打开照注册表里记的改回来。"""
        reg = Fake(**{sa.EVERYONE: 0})
        guard(reg)
        self.assertTrue(sa.restore(reg=reg))
        self.assertEqual(reg.values, {sa.EVERYONE: 0})

    def test_killed_then_logs_in_again_without_restore(self):
        """断了以后又登录：不能把我们自己写的 1 当成「原来就是 1」。老办法就是这样永远改不回来的。"""
        reg = Fake(**{sa.MINE: 0})
        guard(reg)
        guard(reg).restore()
        self.assertEqual(reg.values, {sa.MINE: 0})

    def test_the_helper_only_clears_its_own(self):
        reg, tokens = Fake(), []
        guard(reg, tokens.append)
        guard(reg, tokens.append)
        self.assertTrue(sa.restore(tokens[0], reg))         # 头一次登录的小程序来晚了，第二次正拦着
        self.assertEqual(reg.values[sa.MINE], 1)
        self.assertTrue(sa.restore(tokens[1], reg))
        self.assertEqual(reg.values, {})

    def test_without_admin_nothing_is_touched(self):
        """两条策略都只有管理员写得进，自己账号那一条也是（1-2 在真电脑上看过权限）。写不进就不记账、不起小程序。"""
        reg, hired = Fake(), []
        reg.deny |= set(sa.BOTH)
        guard(reg, hired.append).restore()
        self.assertEqual((reg.values, reg.log, hired), ({}, [], []))

    def test_only_one_of_them_can_be_written(self):
        reg = Fake()
        reg.deny.add(sa.EVERYONE)
        one = guard(reg)
        self.assertEqual(1, reg.values[sa.MINE])
        self.assertNotIn(sa.EVERYONE, reg.values)
        one.restore()
        self.assertEqual(reg.values, {})

    def test_nothing_is_changed_when_it_cannot_be_undone(self):
        reg = Fake()
        reg.deny.add(sa.NOTE)
        guard(reg)
        self.assertEqual(reg.values, {})

        def no(token):
            raise OSError("起不来")
        reg = Fake()
        guard(reg, no)
        self.assertEqual(reg.values, {})

    def test_another_copy_opens_right_in_the_gap(self):
        """记了账、正在起小程序的那一会儿，另一份软件刚好打开，把账销了：不能留下一个没人管的 1。"""
        reg = Fake(**{sa.MINE: 0})
        guard(reg, lambda token: sa.restore(reg=reg)).restore()
        self.assertEqual(reg.values, {sa.MINE: 0})

    def test_already_off_is_left_alone(self):
        reg = Fake(**{sa.MINE: 1, sa.EVERYONE: 1})
        guard(reg).restore()
        self.assertEqual((reg.values, reg.log), ({sa.MINE: 1, sa.EVERYONE: 1}, []))

    def test_a_failed_restore_is_tried_again_next_time(self):
        reg = Fake()
        one = guard(reg)
        reg.deny.add(sa.MINE)
        with self.assertLogs(sa.logger, "ERROR"):
            one.restore()
        self.assertIn(sa.NOTE, reg.values)                  # 账还在
        self.assertNotIn(sa.EVERYONE, reg.values)           # 写得进的那条先改好
        reg.deny.clear()
        self.assertTrue(sa.restore(reg=reg))
        self.assertEqual(reg.values, {})

    def test_what_is_already_right_needs_no_admin(self):
        """断在写 1 以前：什么都没改过，普通身份也销得掉那笔账。"""
        reg = Fake()
        guard(reg)
        for name in sa.BOTH:
            del reg.values[name]
        reg.deny |= set(sa.BOTH)
        self.assertTrue(sa.restore(reg=reg))
        self.assertEqual(reg.values, {})

    def test_a_broken_note_means_windows_as_usual(self):
        for text in ("", "{", "[]", "null", '{"id": 3, "at": 1, "was": {}}', '{"id": "a", "at": 1, "was": {"x": 1}}', '{"id": "a", "was": {}}',
                     '{"id": "a", "at": 1, "was": {"DisableCurrentUserRun": true}}'):
            reg = Fake(**{sa.NOTE: text, sa.MINE: 1, sa.EVERYONE: 1})
            self.assertTrue(sa.restore(reg=reg), text)
            self.assertEqual(reg.values, {}, text)

    def test_time_is_up_without_anyone_calling(self):
        import time
        reg = Fake()
        guard(reg, timeout=.05)
        for _ in range(100):
            if not reg.values:
                break
            time.sleep(.02)
        self.assertEqual(reg.values, {})


class Leftover(unittest.TestCase):
    """留下来没人管的。"""

    def test_found_only_when_nobody_is_holding_it(self):
        self.assertEqual(sa.leaked(Fake()), ())
        self.assertEqual(sa.leaked(Fake(**{sa.MINE: 0, sa.EVERYONE: 0})), ())
        self.assertEqual(sa.leaked(Fake(**{sa.MINE: 1, sa.EVERYONE: 1})), sa.BOTH)
        reg = Fake()
        guard(reg)
        self.assertEqual(sa.leaked(reg), ())                # 正在登录

    def test_a_crash_that_could_not_be_put_right_is_still_told(self):
        """管理员身份登录到一半断电，重启以后普通身份打开：改不回来，也不能因为记着账就瞒着他。"""
        reg = Fake()
        guard(reg)
        reg.deny |= set(sa.BOTH)
        with self.assertLogs(sa.logger, "ERROR"):
            self.assertFalse(sa.restore(reg=reg))
        self.assertEqual(sa.leaked(reg), ())                # 一分钟里可能是另一份正在登录
        with mock.patch.object(sa.time, "time", return_value=sa.time.time() + sa.OTHER_S + 1):
            self.assertEqual(sa.leaked(reg), sa.BOTH)

            def admin(names):
                for name in names:
                    reg.values.pop(name)
            self.assertTrue(sa.repair(reg, admin))
        self.assertEqual(reg.values, {})                    # 账也销了

    def test_it_was_zero_before_and_he_is_not_admin(self):
        """原来明写着 0：删掉就好了，没有权限把 0 写回去也算好了，不能还说没恢复。"""
        reg = Fake(**{sa.MINE: 0})
        guard(reg)
        reg.deny |= set(sa.BOTH)
        with mock.patch.object(sa.time, "time", return_value=sa.time.time() + sa.OTHER_S + 1):
            self.assertTrue(sa.repair(reg, lambda names: [reg.values.pop(name) for name in names]))
        self.assertEqual(reg.values, {})

    def test_repair_without_admin_asks_windows_once_for_both(self):
        reg = Fake(**{sa.MINE: 1, sa.EVERYONE: 1})
        reg.deny |= set(sa.BOTH)
        asked = []

        def admin(names):
            asked.append(tuple(names))
            for name in names:
                reg.values.pop(name)
        self.assertTrue(sa.repair(reg, admin))
        self.assertEqual((reg.values, asked), ({}, [sa.BOTH]))

    def test_repair_as_admin_does_not_ask(self):
        reg = Fake(**{sa.MINE: 1, sa.EVERYONE: 1})
        with self.assertLogs(sa.logger, "INFO") as told:
            self.assertTrue(sa.repair(reg, self.fail))
        self.assertEqual(reg.values, {})
        self.assertIn(sa.EVERYONE, told.output[0])          # 删了哪几个写进日志，要写回去查得到

    def test_he_said_no(self):
        reg = Fake(**{sa.MINE: 1, sa.EVERYONE: 1})
        reg.deny.add(sa.EVERYONE)

        def no(names):
            raise OSError("用户取消了")
        with self.assertLogs(sa.logger, "WARNING"):
            self.assertFalse(sa.repair(reg, no))
        self.assertEqual(reg.values, {sa.EVERYONE: 1})

    def test_windows_said_yes_but_it_is_still_there(self):
        reg = Fake(**{sa.MINE: 1})
        reg.deny.add(sa.MINE)
        with self.assertLogs(sa.logger, "WARNING"):
            self.assertFalse(sa.repair(reg, lambda names: None))

    def test_the_command_names_him_and_only_these_values(self):
        """提权的框里他可能填别的管理员账号，所以自己账号那一条要指名道姓，不能写「当前用户」。"""
        from win32com.shell import shell
        seen = {}
        with mock.patch.object(shell, "ShellExecuteEx", side_effect=lambda **more: seen.update(more) or {"hProcess": mock.Mock()}), \
                mock.patch("win32event.WaitForSingleObject"), mock.patch.object(sa, "_sid", return_value="S-1-5-21-9"):
            sa._as_admin(sa.BOTH)
        self.assertEqual("runas", seen["lpVerb"])
        line = seen["lpParameters"]
        self.assertIn('delete "HKU\\S-1-5-21-9\\' + sa.POLICY + '" /v DisableCurrentUserRun /f', line)
        self.assertIn('delete "HKLM\\' + sa.POLICY + '" /v DisableLocalMachineRun /f', line)
        self.assertEqual(2, line.count("delete"))

    def test_sid_is_a_sid(self):
        self.assertRegex(sa._sid(), r"^S-1-5-[\d-]+$")

    def test_tests_never_look_at_the_real_one(self):
        with mock.patch.dict("os.environ", {"KIBO_NO_GUARDIAN": "1"}), mock.patch.object(sa, "Registry", side_effect=AssertionError("碰了真的")):
            self.assertEqual((), sa.leaked())
            self.assertTrue(sa.restore())


class Wired(unittest.TestCase):
    def test_takes_the_place_of_the_framework_one(self):
        """框架登录前叫的是 host.StartupAppsLogonGuard()，不带参数，之后只叫 restore()。它改了名字这里就红。"""
        import inspect
        from ok.child_session import host
        from ok.ui.qt.child_session import child_session_tab as tab
        text = inspect.getsource(tab)                       # 看整个文件：那几个方法可能已经被我们包过一层
        self.assertIn("host.StartupAppsLogonGuard()", text)
        self.assertIn("guard.restore()", text)
        from src.ui import ok_patches
        with mock.patch.object(host, "StartupAppsLogonGuard"):
            ok_patches.install_child_login_items()          # 真打开软件走的就是这一处
            self.assertIs(host.StartupAppsLogonGuard, sa.Guard)
        source = inspect.getsource(host)                    # 我们清的就是它写的那两个值
        for word in (sa.MINE, sa.EVERYONE, sa.POLICY):
            self.assertIn(word, source)

    def test_the_helper_file_runs_by_itself(self):
        """小程序是直接开这个文件的：从别的文件夹、没有 PYTHONPATH 也要装得起来。给一个不存在的编号，什么都不会改。"""
        import subprocess
        import sys
        from pathlib import Path
        code = ("import runpy, sys, time; time.sleep = lambda s: None; sys.argv = ['x', 'no-such-token']; "
                f"runpy.run_path({str(Path(sa.__file__).resolve())!r}, run_name='__main__')")
        done = subprocess.run([sys.executable, "-B", "-P", "-c", code], cwd="C:/", capture_output=True, text=True, timeout=50, creationflags=0x08000000)
        self.assertEqual((done.returncode, done.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()
