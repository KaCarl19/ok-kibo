"""关机只有一个出口，测试里一次都不许真的关。不让电脑睡用完要放开。关游戏只请它自己关，不结束进程。"""
import os
from pathlib import Path
import re
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

os.environ["KIBO_NEVER_SHUT_DOWN"] = "1"

from src.kibo import power

ROOT = Path(__file__).resolve().parents[1]
WAYS = re.compile(r"ExitWindows|InitiateSystemShutdown|InitiateShutdown|NtShutdownSystem|Stop-Computer|SetSuspendState|shutdown\.exe|[\"']shutdown[\"' ]|shutdown\s+[/-][sprhg]\b", re.I)


class OnlyDoor(unittest.TestCase):
    def test_nowhere_else_can_shut_down(self):
        """搜全部源码。除了 power.py，哪里都不许出现关机的写法。"""
        found = []
        for folder in ("src", "apmap", "tools", "cloud"):
            for path in (ROOT / folder).rglob("*"):
                if path.suffix in (".py", ".ps1", ".cmd", ".bat", ".sh", ".js") and not {"data", "logs", "samples", "node_modules", "__pycache__"} & set(path.relative_to(ROOT).parts):
                    found += [str(path.relative_to(ROOT)).replace("\\", "/") for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if WAYS.search(line)]
        found += [path.name for path in ROOT.glob("*.py") if WAYS.search(path.read_text(encoding="utf-8"))]
        self.assertEqual({"src/kibo/power.py"}, set(found))

    def test_only_one_line_of_it(self):
        text = (ROOT / "src/kibo/power.py").read_text(encoding="utf-8")
        self.assertEqual(1, len(re.findall(r"subprocess\.\w+\(", text)))
        self.assertEqual(1, text.count("def shut_down"))

    def test_the_switch_in_tests_holds(self):
        with patch.object(power.subprocess, "run") as run:
            self.assertTrue(power.shut_down())
            run.assert_not_called()

    def test_gently(self):
        """不带 /f，秒数只能是 0：大于 0 的话 Windows 会当成强制。"""
        run = Mock(return_value=NS(returncode=0, stdout=b"", stderr=b""))
        with patch.dict(os.environ), patch.object(power.subprocess, "run", run):
            del os.environ["KIBO_NEVER_SHUT_DOWN"]
            self.assertEqual("", power.shut_down())
        command = run.call_args.args[0]
        self.assertEqual(["/s", "/t", "0"], command[1:])
        self.assertTrue(command[0].lower().endswith("system32\\shutdown.exe"))
        self.assertEqual(0x08000000, run.call_args.kwargs["creationflags"])
        self.assertFalse(run.call_args.kwargs.get("shell"))

    def test_says_why_it_would_not(self):
        for answer, words in ((Mock(return_value=NS(returncode=5, stdout=b"", stderr=b"")), "5"), (Mock(side_effect=OSError("没有这个文件")), "没有这个文件")):
            with patch.dict(os.environ), patch.object(power.subprocess, "run", answer):
                del os.environ["KIBO_NEVER_SHUT_DOWN"]
                self.assertIn(words, power.shut_down())


class Awake(unittest.TestCase):
    def test_only_the_system_and_let_go_again(self):
        with patch.object(power, "_state") as state:
            power.stay_up(True)
            power.stay_up(False)
        self.assertEqual([0x80000001, 0x80000000], [call.args[0] for call in state.call_args_list])


class Game(unittest.TestCase):
    def test_in_the_back_the_desktop_is_signed_out(self):
        """和退出软件时框架做的是同一下，不另写一套。"""
        manager = NS(uses_child_session=lambda: True, end_child_session=Mock(), hwnd_window=NS(hwnd=7, exists=True))
        with patch.object(power, "_ask_to_close") as ask:
            power.close_game(manager)
            ask.assert_not_called()
        manager.end_child_session.assert_called_once_with()
        self.assertFalse(manager._child_session_ended, "取消关机以后又开起来的，退出软件时还要再注销一回")
        for session, gone in ((3, False), (None, True)):
            with patch.object(power, "_session", return_value=session):
                self.assertEqual(gone, power.game_gone(manager))

    def test_on_his_own_desktop_only_that_window_is_asked(self):
        manager = NS(uses_child_session=lambda: False, end_child_session=Mock(), hwnd_window=NS(hwnd=7, exists=True))
        with patch.object(power, "_ask_to_close") as ask, patch.object(power, "_there", side_effect=lambda hwnd: hwnd == 7):
            power.close_game(manager)
            ask.assert_called_once_with(7)
            self.assertFalse(power.game_gone(manager))
        manager.end_child_session.assert_not_called()
        with patch.object(power, "_there", return_value=False):
            self.assertTrue(power.game_gone(manager))

    def test_no_game_no_harm(self):
        for window in (None, NS(hwnd=0, exists=False), NS(hwnd=7, exists=False)):
            manager = NS(uses_child_session=lambda: False, hwnd_window=window)
            with patch.object(power, "_ask_to_close") as ask:
                power.close_game(manager)
                ask.assert_not_called()
        self.assertTrue(power.game_gone(None))
        power.close_game(None)


if __name__ == "__main__":
    unittest.main()
