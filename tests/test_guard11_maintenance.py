"""北京时间起止与排单，时区不借电脑的。"""
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from src.kibo import chain, maintenance
from src.kibo.records import BEIJING
from src.ui.panels.p_chain import ChainPanel


class MaintenanceTests(TestCase):
    def setUp(self):
        self.server = self.enterContext(patch("src.kibo.game_version.server", return_value="zh-CN"))

    def test_only_mainland_and_days_on_beijing_clock(self):
        start, stop = maintenance.JAN_UPDATE
        for day in (3, 4, 5):
            now = start.replace(day=day, hour=7)
            with patch.object(maintenance, "datetime") as clock:
                clock.now.return_value = now
                for lang in ("ja", "zh-TW", "zh-CN", None):
                    self.server.return_value = lang
                    relevant = lang in ("zh-CN", None)
                    self.assertEqual(relevant, bool(maintenance.home()))
                    self.assertEqual(relevant, bool(maintenance.warn(now, stop)))
                self.assertIn("开服后", maintenance.home())

    def test_boundary(self):
        early = datetime(2027, 1, 3, tzinfo=BEIJING)
        stop = datetime(2027, 1, 5, 14, tzinfo=BEIJING)
        self.assertFalse(maintenance.home(early - timedelta(seconds=1)))
        for at in (early, early.astimezone(timezone(timedelta(hours=-10))), stop - timedelta(seconds=1)):
            line = maintenance.home(at)
            for word in ("1 月 5 日", "08:00", "14:00", "北京", "启动器", "新地图要自己走"):
                self.assertIn(word, line)
        self.assertFalse(maintenance.home(stop))

    def test_a_single_run_and_a_loop(self):
        start = datetime(2027, 1, 5, 7, 30, tzinfo=BEIJING)
        for minutes, expected in ((29, False), (30, True), (50, True)):
            self.assertEqual(expected, bool(maintenance.warn(start, start + timedelta(minutes=minutes))))
        self.assertFalse(maintenance.warn(start.replace(hour=14), start.replace(hour=15)))
        self.assertTrue(maintenance.warn(start.replace(hour=8), start.replace(hour=9)))
        plan = chain.Plan("", (chain.Item(chain.HUNT, hours=1),))
        self.assertIn("08:00", ChainPanel._warning(plan, None, None, start))
        with patch("src.ui.chain_kinds.total", return_value=(1, ())):
            self.assertFalse(ChainPanel._warning(plan, None, None, start))
            loop = chain.Plan("", plan.items, until="2027-01-05 08:05")
            self.assertIn("维护", ChainPanel._warning(loop, None, None, start - timedelta(days=1)))

    def test_tomorrow_and_unknown_length(self):
        now = datetime(2027, 1, 4, 23, tzinfo=BEIJING)
        alarm = chain.set_alarm("07:55", now, 0.)
        plan = chain.Plan("07:55", (chain.Item(chain.RUN),))
        with patch("src.ui.chain_kinds.total", return_value=(0, ("跑图",))):
            self.assertIn("维护", ChainPanel._warning(plan, None, alarm, now))
        self.assertFalse(ChainPanel._warning(chain.Plan(), None, alarm, now))
