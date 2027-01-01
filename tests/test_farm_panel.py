"""隔离目录、离屏窗口、假发送口。"""
import json
import time
from unittest.mock import patch

from tests import _floating_env as env
from tests.test_home_panels import space
from tests.test_stats_panel import Page

load_tests = env.own_process(__name__)


class FarmPanelTests(Page):
    def test_farm_does_not_join_maps(self):
        body = self.open("share", 540, 460)
        self.tap(body.farm_see)
        self.says("间隔", "网络地址", "留半年", "单独参加")
        self.assertFalse(body.farm_agree.isChecked())
        self.assertFalse(body.join.isEnabled())
        space(body.farm_agree)
        self.tap(body.join)
        self.assertFalse(self.consent.given("upload_found"))
        self.assertTrue(self.consent.given("upload_farm"))
        self.tap(body.farm_quit)
        self.assertFalse(self.consent.given("upload_farm"))
        self.assertEqual([], self.told)

    def test_ledger_no_consent(self):
        from src.kibo import farm_tally as farm
        pos = farm.Entry(farm.PATH, "2026-01-01", "fake", "1", "test")
        farm.note_kills(pos, "500043", 1240, "again")
        self.addCleanup(farm.PATH.unlink, missing_ok=True)
        self.open("farm", 440, 300)
        self.until(lambda: self.desk().farm is not None)
        self.quiet()
        self.says("每一只的机会都一样", "小浮蝶一系", "1,240", "出过 0 只")
        self.silent("凌晨四点那一批另打了")
        self.assertIn("1,240", self.s.farm_line("500044"))
        self.assertEqual([], self.told)

    def test_first_batch_is_told_apart(self):
        """凌晨那一批出过一只的人，看到「出过 0 只」「还没出」会以为没记上：两批分开写明白。"""
        from src.kibo import farm_tally as farm
        self.addCleanup(farm.PATH.unlink, missing_ok=True)
        for bout, n, when in (("1", 12, "first"), ("2", 800, "again")):
            farm.note_kills(farm.Entry(farm.PATH, "2026-01-01", "fake", bout, "test"), "500043", n, when)
        farm.note_special(farm.Entry(farm.PATH, "2026-01-01", "fake", "3", "test"), "500043", "闪光", "first", "caught")
        self.open("farm", 440, 300)
        self.until(lambda: self.desk().farm is not None)
        self.quiet()
        self.says("打了 800 只，出过 0 只", "凌晨四点那一批另打了 12 只，出过 1 只")
        self.assertIn("重新出现的", self.s.farm_line("500043"))

    def test_the_text_shown_is_the_text_sent(self):
        """「看看会传什么」写的就是那天真会传的，只有编号换成零。参加了，第二天传的也是同一个写法。"""
        from src.kibo import farm_tally as farm
        self.addCleanup(farm.PATH.unlink, missing_ok=True)
        self.enterContext(patch.object(self.cloud, "farm_version", lambda: "12"))
        day = farm._date(time.time() - 86400 - 3 * 3600)
        old = farm._date(time.time() - 3 * 86400)
        farm.note_kills(farm.Entry(farm.PATH, old, "a", "1", "test"), "500043", 500, "again")
        farm.note_kills(farm.Entry(farm.PATH, day, "b", "1", "test"), "500043", 31, "again")
        farm.note_special(farm.Entry(farm.PATH, day, "b", "2", "test"), "500043", "闪光", "again", "caught")
        both = self.open("share", 540, 460)
        self.tap(both.farm_see)
        self.until(lambda: self.desk().sample is not None)
        self.quiet()
        text = both.farm_raw.toPlainText()
        self.assertEqual({"schema": 1, "day": day, "farm": [["500043", 31, 0, [[31, "闪光", 1, "again"]]]], "version": "12", "install": "0" * 32}, json.loads(text))
        self.assertEqual(self.cloud.wire(json.loads(text)), text)
        self.assertEqual([], self.told)

    def test_two_blocks_do_not_keep_each_other_counting(self):
        """「打了多少只」和「看看会传什么」同时露着：数一遍就停，不来回重数。"""
        from src.kibo import farm_tally as farm
        self.addCleanup(farm.PATH.unlink, missing_ok=True)
        farm.note_kills(farm.Entry(farm.PATH, "2026-01-01", "a", "1", "test"), "500043", 5, "again")
        desk = self.desk()
        done = []
        with patch.object(self.s, "count_farm", side_effect=lambda *_: done.append(1) or (farm.Report(), None)):
            for _ in range(4):
                for sample in (False, True):
                    desk.count_farm(sample)
                    self.until(lambda: not desk.farming.busy)
        self.assertLessEqual(len(done), 2)

    def test_consent_words_and_version(self):
        # 改了传的东西、给谁看、留多久，得先换版，原来的点头不再算。
        self.assertEqual((1, 1), (self.consent.KINDS["upload_farm"], self.cloud.FARM_SCHEMA))
        self.assertEqual(
            "单独参加打奇波的统计。只从点头的那天算。\n\n"
            "会传哪一天、哪一版资料、奇波这一系的编号、凌晨四点和重新出现的各打了多少只。"
            "还会传特殊奇波的类型、是哪一批、两次之间隔了多少只、开头有没有数全。间隔只算重新出现的。\n\n"
            "和扫图共用一串随机编号。不传名字、账号、位置、几点、等级或截图。"
            "发给软件作者自己的服务器，留半年，到期自动删。那边的网站免不了看得到你的网络地址，收的程序不看也不记。"
            "至少五人打满三百只才把这一系的合计放在网页上，谁都能看。\n\n随时能停。删掉时两份一起删。",
            self.s.TEXTS["farm.terms"])

    def test_switch_during_count(self):
        from src.kibo import account, farm_tally as farm
        d = self.desk()
        d.farm_stamp = (account.at().version - 1, 1, 1, "2026-01-01")
        d._farm_done((farm.Report(), {"day": "2026-01-01"}))
        self.assertIsNone(d.farm)
        self.assertIsNone(d.sample)

    def test_link(self):
        body = self.open("share", 480, 420)
        self.tap(body.farm_chart)
        self.assertEqual("see_farm", self.shell.do.call_args.args[0].do)
        self.assertEqual([], self.told)
