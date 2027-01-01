"""简易里的发现入口和备用下载。只在临时设置里测。"""
from unittest.mock import patch

from tests import _floating_env as env
from tests.test_home_panels import Board, inside, settle
from tests.test_shell import Shelled
from tests.test_ui_state import facts

load_tests = env.own_process(__name__)


class History(Board):
    def test_empty_history_goes_home_without_starting(self):
        from src.ui.panels.p_found import HistoryPanel
        panel = self.put(HistoryPanel(), 480, 300)
        self.feed(panel, facts(), finds=None)
        self.assertFalse(panel.home.isVisible())
        self.feed(panel, facts(), finds=())
        self.assertTrue(inside(panel, panel.home))
        self.assertTrue(panel.chart.isVisible() and panel.farm_chart.isVisible())
        self.assertLess(panel.home.mapTo(panel, panel.home.rect().center()).y(), panel.chart.mapTo(panel, panel.chart.rect().center()).y())
        env.push(panel.home)
        self.assertEqual([("go_home", None)], self.did())


class Settings(Shelled):
    mode = "simple"

    def test_saved_alternative_still_shows_remove(self):
        from src.kibo import mirror, secret_store
        with (patch.object(mirror, "way", return_value=mirror.SETUP),
              patch.object(secret_store, "load", return_value="演示"),
              patch.object(secret_store, "last4", return_value="0000")):
            self.window.resize(1280, 720)
            self.now()
            self.shell.go("setting")
            settle()
            about = self.shell.widgets["setting/about"]
            self.assertFalse(about.downloads.isVisible())
            self.assertTrue(inside(self.window, about.mirror.drop))
            self.assertTrue(about.mirror.sent.isVisible())

    def test_alternative_download_is_optional_and_stays_open_while_editing(self):
        from src.kibo import mirror, secret_store
        with patch.object(mirror, "way", return_value=mirror.SETUP), patch.object(secret_store, "load", return_value=None):
            self.window.resize(1280, 720)
            self.now()
            self.shell.go("setting")
            settle()
            about = self.shell.widgets["setting/about"]
            self.assertFalse(about.mirror.entry.isVisible())
            self.assertTrue(inside(self.window, about.downloads))
            self.assertTrue(about.check.isVisible() and about.data.isVisible())
            env.push(about.downloads)
            about.sync()
            settle()
            self.assertTrue(about.mirror.entry.isVisible())
            self.assertTrue(about.mirror.sent.isVisible())
            self.assertFalse(about.mirror.busy)
            env.push(about.downloads)
            settle()
            self.assertFalse(about.mirror.entry.isVisible())
