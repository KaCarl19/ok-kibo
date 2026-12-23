import unittest
from unittest.mock import Mock
from src.kibo.child_startup import eligible, cleanup_pass


class DelayedChildStartupTests(unittest.TestCase):
    def setUp(self):
        self.config = {"quicklook.exe", "pythonw3.12.exe", "powershell.exe", "explorer.exe"}
        self.info = dict(session=4, pid=345, started=1000)

    def test_reject_broad_names_and_unknown(self):
        for name in ("explorer.exe", "powershell.exe", "pythonw.exe", "pythonw3.12.exe",
                     "AzurPromilia.exe", "WerFault.exe", "foo.exe"):
            self.assertFalse(eligible(name, [], self.config, {}, set()))
        self.assertFalse(eligible("quicklook.exe", [], set(), {}, set()))
        self.assertTrue(eligible("quicklook.exe", [], self.config, {}, set()))

    def test_script_must_match_exactly(self):
        cfg = {"pet": r"C:\demo\pet.py", "watch": r"C:\demo\watch.ps1"}
        self.assertTrue(eligible("pythonw3.12.exe", ["pythonw3.12.exe",cfg["pet"]],
                                 self.config, cfg, set()))
        self.assertFalse(eligible("pythonw3.12.exe", ["pythonw3.12.exe",r"C:\other\pet.py"],
                                  self.config, cfg, set()))
        args = ["powershell.exe","-File",cfg["watch"]]
        self.assertFalse(eligible("powershell.exe",args,self.config,cfg,set()))
        self.assertTrue(eligible("powershell.exe",args,self.config,cfg,{cfg["watch"]}))
        self.assertFalse(eligible("powershell.exe",["powershell.exe","-Command",cfg["watch"]],
                                  self.config,cfg,{cfg["watch"]}))

    def test_only_recent_child_once_and_recheck(self):
        p = Mock(pid=872)
        p.name.return_value = "QuickLook.exe"
        p.create_time.return_value = 1480
        p.is_running.return_value = True
        sessions = Mock(return_value=4)
        verify = Mock(return_value=True)
        done = set()
        def run(t=1482):
            cleanup_pass(self.info,1,t,self.config,{},done,[p],sessions,verify)
        for session in (0,1,None,5):
            sessions.return_value = session
            run()
        sessions.return_value = 4
        run(1540)
        run(1601)
        verify.return_value = False
        run()
        verify.return_value = True
        sessions.side_effect = [4,1]
        run()
        sessions.side_effect = None
        p.kill.assert_not_called()
        run()
        run()
        p.kill.assert_called_once()

    def test_never_run_in_main_or_session_zero(self):
        for dest in (None,0,1):
            calls = Mock()
            cleanup_pass(dict(self.info,session=dest),1,1400,self.config,{},set(),
                         [Mock()],calls,lambda:True)
            calls.assert_not_called()
