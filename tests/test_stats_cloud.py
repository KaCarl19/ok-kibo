"""匿名传给「大家的统计」（src/kibo/stats_cloud.py）：包里有什么、什么时候才发、没传上怎么办、怎么停、怎么删，和汇总怎么算。

刷新点、记录、回话全是编的。往外发的函数是假的，只有 WebTests 真的走一遍网络，连的是自己开在 127.0.0.1 上的假服务。
"""
import ast
from collections import Counter
from datetime import datetime, timedelta
import json
import logging
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from src.kibo import consent, scan_range, snap, stats_cloud as cloud, stats_local as stats, swept
from src.kibo.records import BEIJING, KiboRecord
from src.kibo.stats_local import Day
from src.kibo.swept import MAYBE, MISSED, SURE
from tests.test_ai_providers import FakeAI, drip
from tests.test_snap import spawn, table

ROOT = Path(__file__).resolve().parents[1]
ID = "0123456789abcdef" * 2
ROWS = [spawn(101, 0, expect=.01), spawn(102, 9, expect=.02, kibo=(("团团兽", .75), ("墩墩兽", .25))), spawn(103, 90, expect=.03, kibo=(("墩墩兽", 1.),))]


def at(day, hour=12, minute=0):
    """2026 年 12 月几号几点，北京时间 → 时间戳。"""
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING).timestamp()


def day(number, seen=None, found=None, region="xysg"):
    return Day(f"2026-12-{number:02}", region, {101: SURE, 102: MAYBE, 103: MISSED} if seen is None else seen, found or {})


def packet(**change):
    """一份好好的包。"""
    return {"schema": 1, "install": ID, "version": "1", "day": "2026-12-21",
            "maps": {"xysg": {"looked": [101, 102], "found": [[102, "异色", 1], [103, stats.UNNAMED, 0]]}}} | change


def one_map(looked=(101, 102), found=(), **more):
    return packet(maps={"xysg": {"looked": list(looked), "found": [list(row) for row in found], **more}})


class Case(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(snap, "table_for", side_effect=lambda region, *_: table(*ROWS) if region == "xysg" else None))
        self.enterContext(patch.object(cloud.logger, "disabled", True))


class PackTests(Case):
    def rows(self, *days):
        return stats.observations(days)

    def test_holds_exactly_the_agreed_columns(self):
        rows = self.rows(day(21, found={102: ["异色", "闪光"], 103: [stats.UNNAMED]}))
        got = cloud.pack(rows, ID)
        self.assertEqual({"schema": 1, "install": ID, "version": "1", "day": "2026-12-21", "maps": {"xysg": {
            "looked": [101, 102], "found": [[102, "异色", 1], [102, "闪光", 1], [103, stats.UNNAMED, 0]]}}}, got)
        self.assertEqual(rows, cloud.rows_of(got), "拆开来要和原来那几列一字不差")

    def test_two_maps_make_one_packet(self):
        with patch.object(snap, "table_for", return_value=table(*ROWS)):
            rows = self.rows(day(21), day(21, region="fls"))
            got = cloud.pack(rows, ID)
        self.assertEqual({"xysg", "fls"}, got["maps"].keys())
        self.assertEqual(rows, cloud.rows_of(got))

    def test_nothing_to_send(self):
        self.assertIsNone(cloud.pack([], ID))

    def test_never_two_days_in_one(self):
        with self.assertRaises(cloud.Leak):
            cloud.pack(self.rows(day(20), day(21)), ID)

    def test_text_shown_is_the_text_sent(self):
        text = cloud.wire(packet())
        self.assertEqual(packet(), json.loads(text))
        self.assertIn("没认出类型", text, "给人看的，不写成一串反斜杠")
        self.assertNotIn(" ", text)

    def test_a_full_day_is_small(self):
        """两张图一千两百个刷新点都看过，也就十来 KB。"""
        many = {region: {"looked": list(range(1_000_000, 1_004_200, 7)), "found": []} for region in ("xysg", "fls")}
        text = cloud.wire(packet(maps=many))
        self.assertLess(len(text.encode()), 12_000)
        self.assertLess(len(text.encode()), cloud.BODY)


class CheckTests(Case):
    """上传之前必过的那一关：多一样、少一样、有一格不对，整包不发。"""

    def test_good_ones_pass(self):
        for good in (packet(), one_map(), one_map(looked=(), found=[(103, "星彩闪光", 0)]), packet(maps={r: {"looked": [5], "found": []} for r in ("xysg", "fls")})):
            cloud.check(good)

    def test_nothing_personal_fits_in(self):
        """名字、UID、时刻、坐标、路径、电脑名，塞到哪一格都过不去。"""
        bad = {
            "多带了昵称": packet(name="小明"), "多带了 UID": packet(uid="123456789"), "多带了时刻": packet(at="12:34"), "一张图里多带了路线": one_map(route="路线甲"),
            "一张图里多带了坐标": one_map(xy=[4096, 4096]), "编号是账号": packet(install="xiaoming@example.com"), "编号是 UID": packet(install="123456789"),
            "编号太短": packet(install=ID[:-1]), "编号是大写": packet(install=ID.upper()), "编号带换行": packet(install=ID + "\n"), "编号不是字": packet(install=[ID]),
            "版本是 UID": packet(version="123456789"), "版本是全角": packet(version="１２"), "版本是数": packet(version=1), "版本带了软件的": packet(version="1.0.8"),
            "日子带了时刻": packet(day="2026-12-21 12:34"), "日子带了换行": packet(day="2026-12-21\n"), "没有这一天": packet(day="2026-02-30"), "日子是电脑名": packet(day="SOME-PC"),
            "图是路径": packet(maps={r"C:\Users\小明": {"looked": [1], "found": []}}), "图是家园名": packet(maps={"小明的家": {"looked": [1], "found": []}}),
            "类型是昵称": one_map(found=[(102, "团团", 1)]), "类型是截图": one_map(found=[(102, "kibo_shots/1.jpg", 1)]), "类型空着": one_map(found=[(102, "", 1)]),
            "刷新点是 UID": one_map(looked=(101, 123456789)), "刷新点是坐标": one_map(looked=(4096.5, 4097.2)), "刷新点是字": one_map(looked=("101",)),
            "刷新点是真假": one_map(looked=(True,)), "刷新点是负的": one_map(looked=(-5, 101)), "刷新点是零": one_map(looked=(0,)), "多一格": one_map(found=[(102, "异色", 1, "小明")]),
        }
        for what, wrong in bad.items():
            with self.subTest(what), self.assertRaises(cloud.Leak):
                cloud.check(wrong)

    def test_must_make_sense(self):
        bad = {
            "格式版本不对": packet(schema=2), "格式版本是真假": packet(schema=True), "少一样": {k: v for k, v in packet().items() if k != "day"}, "不是字典": [packet()],
            "一张图都没有": packet(maps={}), "图是列表": packet(maps=[]), "一张图是空的": one_map(looked=()), "少了出过的": packet(maps={"xysg": {"looked": [1]}}),
            "没排好": one_map(looked=(102, 101)), "重了": one_map(looked=(101, 101)), "同一只写两遍": one_map(found=[(102, "异色", 1), (102, "异色", 1)]),
            "看过又说没看过": one_map(found=[(102, "异色", 0)]), "没看过又说看过": one_map(found=[(103, "异色", 1)]), "看过两次": one_map(found=[(102, "异色", 2)]),
            "看没看过是真假": one_map(found=[(102, "异色", True)]), "太多了": one_map(looked=range(1, cloud.POINTS + 2)),
            "出得太多": one_map(looked=range(1, 400), found=[(n, "异色", 1) for n in range(1, cloud.FOUND + 2)]),
        }
        for what, wrong in bad.items():
            with self.subTest(what), self.assertRaises(cloud.Leak):
                cloud.check(wrong)

    def test_the_reason_never_repeats_the_secret(self):
        """拦下来的原因会进日志，里面不许带着那个不该有的值。"""
        for wrong in (packet(name="小明"), packet(day="2026-12-21 12:34"), one_map(found=[(102, "小明", 1)]), one_map(looked=(123456789,))):
            with self.assertRaises(cloud.Leak) as caught:
                cloud.check(wrong)
            self.assertNotRegex(str(caught.exception), "小明|name|12:34|123456789")


class Server:
    """假的那一头：照剧本回话，记下收到了什么。剧本用完以后都说收到了。"""

    def __init__(self, *script):
        self.script, self.seen, self.before = list(script), [], lambda: None

    def __call__(self, path, body, still):
        self.before()
        if not still():
            raise cloud.Stopped
        self.seen.append((path, json.loads(body) if body else None))
        reply = self.script.pop(0) if self.script else (200, '{"ok":true}')
        if isinstance(reply, Exception):
            raise reply
        return reply

    @property
    def days(self):
        return [body["day"] for path, body in self.seen if path == "/v1/packet"]

    @property
    def ids(self):
        return [body["install"] for _path, body in self.seen]


def no(why, status=400):
    return status, json.dumps({"ok": False, "why": why})


class Queue(Case):
    """时间从 12 月 20 日中午开始，自己往前拨。每天都跑过图。"""

    def setUp(self):
        super().setUp()
        self.path, self.now, self.yes, self.server = self.folder / "user_data" / "stats_queue.json", at(20), False, Server()
        self.abroad, self.met = False, ""
        self.flown, self.wrong = {n: day(n) for n in range(1, 32)}, None

    def share(self):
        """软件打开一次。"""
        return cloud.Share(self.server, self.path, agreed=lambda: self.yes, clock=lambda: self.now, abroad=lambda: self.abroad, met=lambda: self.met)

    def gather(self, first, last, wrong=frozenset()):
        self.wrong = wrong
        return [one for one in self.flown.values() if first <= one.day <= last]

    def joined(self, now=None):
        """点了头的。"""
        self.now, self.yes = now or self.now, True
        share = self.share()
        share.tidy()
        return share

    def saved(self):
        return json.loads(self.path.read_text("utf-8"))


class ConsentTests(Queue):
    def test_nothing_happens_without_a_yes(self):
        """没点头：不造编号、不攒、不发、不写文件，连汇总也不去要。"""
        share = self.share()
        for _ in range(3):
            self.now += 86400
            share.tidy()
            self.assertFalse(share.due())
            share.work(self.gather)
        self.assertIsNone(share.everyone("1"))
        self.assertEqual([], self.server.seen)
        self.assertFalse(self.path.parent.exists())
        self.assertEqual((False, (), 0), (share.state().on, share.state().queued, share.state().sent))

    def test_uses_the_real_consent_record(self):
        self.enterContext(patch.object(consent, "PATH", self.folder / "consent.json"))
        consent.reload()
        self.addCleanup(consent.reload)
        share = cloud.Share(self.server, self.path)
        self.assertFalse(share.agreed())
        consent.agree("upload_found")
        self.assertTrue(share.agreed())
        with patch.dict(consent.KINDS, upload_found=consent.KINDS["upload_found"] + 1):
            self.assertFalse(share.agreed(), "说明改过，要重新问")
        consent.withdraw("upload_found")
        self.assertFalse(share.agreed())

    def test_the_number_is_random_and_made_only_on_yes(self):
        ids = set()
        for n in range(5):
            self.path = self.folder / str(n) / "stats_queue.json"
            share = self.joined()
            ids.add(share.state().install)
        self.assertEqual(5, len(ids))
        self.assertTrue(all(re.fullmatch("[0-9a-f]{32}", one) for one in ids))
        source = (ROOT / "src/kibo/stats_cloud.py").read_text("utf-8")
        self.assertIn("token_hex(16)", source, "要用真随机数，不能拿电脑上的什么算出来")
        self.assertNotRegex(source, r"uuid1|getnode|platform\.|getpass|gethostname|environ")

    def test_asked_again_right_before_every_send(self):
        """连上的那几秒里收回了，也不发。"""
        share = self.joined()
        self.now = at(21, 7)

        def change_of_mind():
            self.yes = False
        self.server.before = change_of_mind
        share.work(self.gather)
        self.assertEqual([], self.server.seen)
        share.tidy()
        self.assertEqual((), share.state().queued)

    def test_turning_off_empties_the_queue(self):
        share = self.joined()
        self.server.script = [OSError()] * 9
        self.now = at(23, 7)
        share.work(self.gather)
        self.assertEqual(3, len(share.state().queued))
        self.yes = False
        share.tidy()
        self.assertEqual(((), False, ""), (share.state().queued, share.state().on, share.state().why))
        self.assertEqual([], self.saved()["queue"])
        self.server.script, self.now = [], at(24, 7)
        share.work(self.gather)
        self.assertEqual(1, len(self.server.seen), "只有关掉以前试的那一次")

    def test_turned_off_in_the_settings_while_closed(self):
        """在「我同意过的事」里收回的，或者软件关着的时候同意不算数了：打开软件第一拍就清空。"""
        share = self.joined()
        self.server.script = [OSError()]
        self.now = at(21, 7)
        share.work(self.gather)
        self.yes = False
        again = self.share()
        again.tidy()
        self.assertEqual(((), False), (again.state().queued, again.state().on))

    def test_back_on_starts_from_that_day(self):
        """关着的那几天不补传。"""
        share = self.joined()
        self.now = at(21, 7)
        share.work(self.gather)
        self.yes = False
        share.tidy()
        self.now, self.yes = at(24), True
        share.tidy()
        self.now = at(25, 7)
        share.work(self.gather)
        self.assertEqual(["2026-12-20", "2026-12-24"], self.server.days)
        self.assertEqual(1, len(set(self.server.ids)))


class AbroadTests(Queue):
    """外服的不传：包里没有哪个服这一格，混进去就分不开了。"""

    def test_a_day_abroad_is_never_packed(self):
        share = self.joined()
        self.abroad, self.met, self.now = True, "2026-12-21", at(21)
        share.tidy()
        share.work(self.gather)
        self.assertEqual("2026-12-21", self.saved()["abroad"])
        self.abroad, self.now = False, at(23, 7)            # 换回国服了，在外服的那天照样不传
        share = self.share()
        share.tidy()
        share.work(self.gather)
        self.assertEqual(["2026-12-22"], self.server.days)

    def test_only_written_down_as_abroad_keeps_the_day(self):
        """上回留下的还写着外服，今天只玩了国服：先停着不发，认回国服以后这一天照样装包。"""
        share = self.joined()
        self.abroad, self.met, self.now = True, "2026-12-19", at(20, 12)
        share.tidy()
        self.assertEqual("2026-12-19", self.saved()["abroad"])
        self.abroad, self.now = False, at(21, 7)
        share.tidy()
        share.work(self.gather)
        self.assertEqual(["2026-12-20"], self.server.days)

    def test_the_day_he_was_really_abroad(self):
        from datetime import datetime
        from src.kibo import game_version, servers
        from src.kibo.records import BEIJING
        with patch.object(game_version, "SERVER", self.path.with_name("server.json")):
            self.assertEqual("", cloud.last_abroad())
            game_version.met("zh-CN")
            self.assertEqual("", cloud.last_abroad())
            with patch.object(game_version.time, "time", return_value=at(19)):
                game_version.met("ja")
            game_version.met("zh-CN")
            self.assertEqual(("2026-12-19", "zh-CN"), (cloud.last_abroad(), game_version.server()), "换回国服也还记得")
            with patch.object(cloud, "heard", return_value=servers.Proof("zh-TW", "", False)):
                self.assertEqual(cloud.swept.game_day(datetime.now(BEIJING)), cloud.last_abroad(), "开着的就是外服")
            with patch.object(cloud, "heard", return_value=servers.Proof("zh-CN", "", False)):
                self.assertEqual("2026-12-19", cloud.last_abroad())

    def test_nothing_is_sent_while_abroad(self):
        share = self.joined()
        self.server.script, self.now = [OSError()], at(21, 7)
        share.work(self.gather)
        self.assertEqual(1, len(share.state().queued))
        self.server.seen.clear()
        self.abroad, self.met, self.now = True, "2026-12-21", at(21, 9)
        share.tidy()
        share.work(self.gather)
        self.assertEqual(([], 1), (self.server.seen, len(share.state().queued)), "国服那天的留着，换回来再传")
        self.abroad, self.now = False, at(22, 9)

        def abroad_now():
            self.abroad = True
        self.server.before = abroad_now
        share.work(self.gather)
        self.assertEqual([], self.server.seen, "连上的那几秒里认出是外服，也不发")
        self.abroad, self.server.before, self.now = False, lambda: None, at(22, 15)
        share.work(self.gather)
        self.assertEqual(["2026-12-20"], self.server.days)

    def test_forgetting_works_abroad(self):
        share = self.joined()
        self.now = at(21, 7)
        share.work(self.gather)
        self.abroad = True
        share.forget()
        share.work(self.gather)
        self.assertEqual("/v1/forget", self.server.seen[-1][0])

    def test_asks_the_real_record(self):
        share = cloud.Share(self.server, self.path)
        for lang, abroad in ((None, False), ("zh-CN", False), ("ja", True), ("zh-TW", True)):
            with patch.object(cloud.game_version, "server", return_value=lang):
                self.assertEqual(abroad, share.abroad())


class DailyTests(Queue):
    def test_one_packet_a_day_after_the_day_is_over(self):
        share = self.joined()
        self.now = at(20, 23)
        share.work(self.gather)
        self.now = at(21, 5, 59)                                # 换天是 4 点，再等两小时：跨 4 点的那趟要先跑完
        self.assertFalse(share.due())
        share.work(self.gather)
        self.assertEqual([], self.server.seen)
        self.now = at(21, 6, 1)
        self.assertTrue(share.due())
        share.work(self.gather)
        self.assertEqual(["2026-12-20"], self.server.days, "点头那天算在里面，以前的不传")
        self.assertFalse(share.due())
        for _ in range(3):
            share.work(self.gather)
        self.assertEqual(1, len(self.server.seen), "一天只有一份")
        self.now = at(22, 9)
        share.work(self.gather)
        self.assertEqual(["2026-12-20", "2026-12-21"], self.server.days)

    def test_sent_is_what_the_check_passed(self):
        share = self.joined()
        self.now = at(21, 7)
        share.work(self.gather)
        body = self.server.seen[0][1]
        cloud.check(body)
        self.assertEqual({"xysg": {"looked": [101, 102], "found": []}}, body["maps"])

    def test_days_without_a_flight_send_nothing(self):
        share = self.joined()
        del self.flown[20], self.flown[21]
        self.now = at(23, 7)
        self.assertTrue(share.due())
        share.work(self.gather)
        self.assertEqual(["2026-12-22"], self.server.days)
        self.now = at(23, 9)
        self.assertFalse(share.due(), "没跑图的那两天不用一直回头看")

    def test_said_to_be_wrong_is_left_out(self):
        """说过看错了的那几只，过了凌晨 4 点标记就没了，所以当天先记下来。"""
        share = self.joined()
        share.wrong("2026-12-20", {"a", "b"})
        share.wrong("2026-12-20", {"a"})                        # b 又找回来了
        self.now = at(21, 5)
        share.wrong("2026-12-21", {"c"})
        share = self.share()
        share.tidy()
        self.now = at(21, 7)
        share.work(self.gather)
        self.assertEqual({"a", "c"}, set(self.wrong))
        self.assertEqual({"2026-12-21": ["c"]}, self.saved()["wrong"], "装过包的那天不用再记着")

    def test_gather_reads_the_records_without_the_wrong_ones(self):
        rows = [KiboRecord("2026-12-20 12:00:00", "xysg", 1., 2., None, "test", mark_id=id) for id in ("a", "b")]
        with patch("src.kibo.records.RecordBook.all", return_value=rows), patch.object(stats, "history", return_value=["天"]) as history:
            self.assertEqual(["天"], cloud.gather("2026-12-20", "2026-12-21", {"a"}))
        (records,), more = history.call_args
        self.assertEqual((["b"], "2026-12-20", "2026-12-21"), ([r.mark_id for r in records], more["since"], more["until"]))

    def test_waits_for_the_spawn_table(self):
        """资料包正好在重建：那几天先不装，不能当成没跑图丢掉。"""
        share = self.joined()
        self.now = at(21, 7)
        with patch.object(snap, "table_for", return_value=None):
            share.work(self.gather)
            self.assertFalse(share.due(), "也不能每一拍都去试")
        self.now += 3600
        share.work(self.gather)
        self.assertEqual(["2026-12-20"], self.server.days)

    def test_waits_while_the_scan_range_is_set_too_wide(self):
        """他把扫描范围填得比游戏的大，没看到的都算成了看过：不装，改回来再装，不弄脏大家的数。"""
        share = self.joined()
        self.now = at(21, 7)
        with scan_range.pretend(300):
            share.work(self.gather)
            self.assertFalse(share.due())
            with patch.object(scan_range, "GAME_M", 300):
                self.now += 3600
                self.assertTrue(share.due())
        self.assertEqual([], self.server.days)
        self.now += 3600

        def slow(*args):
            self.enterContext(scan_range.pretend(300))          # 数到一半改大了
            return self.gather(*args)
        share.work(slow)
        self.assertEqual([], self.server.days)
        self.enterContext(scan_range.pretend(100))
        self.now += 3600
        share.work(self.gather)
        self.assertEqual(["2026-12-20"], self.server.days)

    def test_a_crash_while_counting_is_not_repeated_every_second(self):
        share = self.joined()
        self.now = at(21, 7)
        with self.assertRaises(ZeroDivisionError):
            share.work(lambda *_: 1 / 0)
        self.assertFalse(share.due())
        self.now += 3600
        self.assertTrue(share.due())
        share.work(self.gather)
        self.assertEqual(["2026-12-20"], self.server.days)

    def test_leaking_packet_is_never_sent(self):
        """排队的文件被人改过：发之前再查一遍，不对的扔掉。"""
        share = self.joined()
        self.server.script = [OSError()]
        self.now = at(22, 7)
        share.work(self.gather)
        saved = self.saved()
        saved["queue"][0]["name"] = "小明"
        self.path.write_text(json.dumps(saved), "utf-8")
        share, self.now = self.share(), at(22, 9)
        share.work(self.gather)
        self.assertEqual(["2026-12-20", "2026-12-21"], self.server.days)
        self.assertTrue(all("name" not in body for _path, body in self.server.seen))


class TroubleTests(Queue):
    def test_waits_longer_each_time(self):
        share, waits = self.joined(), []
        self.server.script = [OSError()] * 9
        self.now = at(21, 7)
        for tries in range(1, 10):
            share.work(self.gather)
            self.assertEqual(tries, len(self.server.seen), "一次只试一份：头一份都不通，后面的不用试")
            wait = share.state().next - self.now
            waits.append(round(wait / 60))
            self.now += wait - 1
            share.work(self.gather)
            self.assertEqual(tries, len(self.server.seen), "没到时候不去撞")
            self.now += 2
        self.assertEqual([15, 30, 60, 120, 240, 480, 960, 1440, 1440], waits)
        self.assertEqual("offline", share.state().why)
        share.work(self.gather)
        self.assertEqual(("", 0), (share.state().why, len(share.state().queued)), "通了就都补上")
        self.assertEqual(9, self.server.days.count("2026-12-20") - 1)

    def test_waiting_survives_a_restart(self):
        """关了再开不能马上又去撞。"""
        share = self.joined()
        self.server.script = [OSError()]
        self.now = at(21, 7)
        share.work(self.gather)
        again = self.share()
        again.tidy()
        self.assertFalse(again.due())
        self.assertEqual(("offline", ("2026-12-20",)), (again.state().why, again.state().queued))
        self.now += 901
        again.work(self.gather)
        self.assertEqual((), again.state().queued)

    def test_clock_set_back(self):
        """电脑的钟快了一年，后来拨正了：不能等上一年再试，也不能等上一年再装包。"""
        share = self.joined()
        self.server.script = [OSError()]
        self.now = at(21, 7) + 365 * 86400
        self.flown[99] = Day("2027-12-20", "xysg", {101: SURE}, {})
        share.work(self.gather)
        self.assertEqual(["2027-12-20"], self.server.days)
        self.now = at(21, 7)
        self.assertTrue(share.due())
        share.tidy()
        share.work(self.gather)
        self.now = at(22, 7)
        share.work(self.gather)
        self.assertEqual("2026-12-21", self.server.days[-1])

    def test_lost_reply_does_not_count_twice(self):
        """发到了，回话丢了：重发的是一模一样的包，编号和日子都没变，那边照着换掉原来的。换过编号也一样。"""
        share = self.joined()
        self.server.script = [TimeoutError()]
        self.now = at(21, 7)
        share.work(self.gather)
        share.renew()
        self.now += 901
        share.work(self.gather)
        self.assertEqual(self.server.seen[0], self.server.seen[1])

    def test_what_the_other_side_can_say(self):
        for reply, sent, kept, wait, why in (
                (no("bad"), 1, 0, 0, "bad"), (no("old"), 1, 0, 0, "old"), (no("big", 413), 1, 0, 0, "big"),        # 再发多少遍也不收，不留着
                (no("enough", 429), 0, 2, 1440, "enough"), (no("full", 503), 0, 2, 1440, "full"), (no("closed", 503), 0, 2, 1440, "closed"),
                (no("early"), 0, 2, 15, "early"), (no("broken", 500), 0, 2, 15, "broken"), ((502, "<html>坏了</html>"), 0, 2, 15, "odd"),
                ((200, "<html>请先登录这个网络</html>"), 0, 2, 15, "odd"), ((200, "[]"), 0, 2, 15, "odd"), ((302, ""), 0, 2, 15, "odd"), ((404, "没有"), 0, 2, 15, "odd")):
            with self.subTest(reply=reply):
                self.path.unlink(missing_ok=True)
                self.server = Server(reply)
                share = self.joined(at(20))
                self.now = at(22, 7)
                share.work(self.gather)
                state = share.state()
                self.assertEqual((sent, kept, wait), (state.sent, len(state.queued), round(max(0, state.next - self.now) / 60)))
                self.assertEqual(why if kept else "", state.why)
                if not kept:
                    self.assertEqual([("2026-12-21", ""), ("2026-12-20", why)], [(one.day, one.why) for one in share.sent()], "没收的那一天要能说出来")

    def test_nothing_is_taken_any_more(self):
        """那边改了规矩，天天都不收：要说一声，多半是软件旧了。"""
        share = self.joined()
        self.server.script = [no("bad")] * 2
        self.now = at(22, 7)
        share.work(self.gather)
        self.assertEqual(("bad", 0, ()), (share.state().refused, share.state().sent, share.state().queued))
        self.now = at(23, 7)
        share.work(self.gather)
        self.assertEqual(("", 1), (share.state().refused, share.state().sent))

    def test_number_wiped_on_the_other_side(self):
        """那边说这个编号已经删掉了：排着队的作废，换一个新的接着来。"""
        share = self.joined()
        old = share.state().install
        self.server.script = [no("gone", 410)]
        self.now = at(22, 7)
        share.work(self.gather)
        self.assertEqual((1, ()), (len(self.server.seen), share.state().queued))
        self.assertNotEqual(old, share.state().install)
        self.now = at(23, 7)
        share.work(self.gather)
        self.assertEqual(share.state().install, self.server.ids[-1])

    def test_too_old_to_be_taken(self):
        """断网一个多月：那边只收最近三十天的，更早的不留着。"""
        share = self.joined()
        self.server.script = [OSError()] * 99
        for n in range(21, 32):
            self.now = at(n, 7)
            share.work(self.gather)
        self.assertEqual(11, len(share.state().queued))
        self.server.script, self.now = [], at(20, 7) + 35 * 86400
        self.server.seen.clear()
        share.work(self.gather)
        self.assertEqual([f"2026-12-{n}" for n in range(25, 32)], self.server.days)
        self.assertEqual((), share.state().queued)

    def test_disk_full_sends_nothing(self):
        """记不下编号就不发：发出去了却不记得是哪个编号，用户就删不掉了。"""
        with patch.object(cloud, "write_json", side_effect=OSError("满了")):
            share = self.joined()
            self.now = at(21, 7)
            share.work(self.gather)
        self.assertEqual([], self.server.seen)

    def test_damaged_file_is_set_aside(self):
        share = self.joined()
        for wrong in (b"{", b"[]", b'{"schema": 1, "queue": 5}', "不是".encode("gbk"), b'{"schema": 9}'):
            with self.subTest(wrong):
                self.path.write_bytes(wrong)
                share = self.share()
                share.tidy()
                self.assertTrue(share.state().on, "点过的头不在这个文件里，还算数")
                kept = sorted(self.path.parent.glob("stats_queue.broken-*.json"))
                self.assertEqual(wrong, kept[-1].read_bytes(), "坏的留着，里面的编号还能翻出来")
                for one in kept:
                    one.unlink()

    def test_file_that_cannot_be_opened_now_is_left_alone(self):
        self.joined()
        before = self.path.read_bytes()
        with patch.object(Path, "read_text", side_effect=PermissionError):
            share = self.share()
        share.tidy()
        self.now = at(21, 7)
        share.work(self.gather)
        self.assertEqual((before, []), (self.path.read_bytes(), self.server.seen))


class MineTests(Queue):
    """传过什么、换编号、删掉。"""

    def sent_two(self):
        share = self.joined()
        self.flown[21] = day(21, found={102: ["异色"], 103: ["闪光"]})
        self.now = at(22, 7)
        share.work(self.gather)
        return share

    def test_what_was_sent_can_be_read_back(self):
        share = self.sent_two()
        rows = self.share().sent()
        self.assertEqual([("2026-12-21", 2, 2), ("2026-12-20", 2, 0)], [(one.day, one.points, one.found) for one in rows], "新的在前")
        self.assertEqual([body for _path, body in self.server.seen][::-1], [json.loads(one.text) for one in rows], "看到的就是发出去的")
        self.assertEqual((2, "2026-12-21"), (share.state().sent, share.state().last))

    def test_old_ones_keep_only_a_line(self):
        share = self.joined()
        self.flown = {n: Day(f"{datetime(2026, 12, 20) + timedelta(days=n):%Y-%m-%d}", "xysg", {101: SURE}, {}) for n in range(40)}
        for n in range(1, 40):
            self.now = at(20, 7) + n * 86400
            share.work(self.gather)
        rows = share.sent()
        self.assertEqual((39, cloud.KEEP_DAYS), (len(rows), sum(bool(one.text) for one in rows)))
        self.assertTrue(rows[0].text and not rows[-1].text)

    def test_delete_reaches_the_other_side_and_clears_here(self):
        share = self.sent_two()
        old = share.state().install
        self.server.seen.clear()
        share.forget()
        self.assertTrue(share.state().erasing and share.due())
        share.work(self.gather)
        self.assertEqual([("/v1/forget", {"schema": 1, "install": old})], self.server.seen)
        state = share.state()
        self.assertEqual((0, False, True), (state.sent, state.erasing, state.on), "还在参加，只是以前的没了")
        self.assertNotEqual(old, state.install, "那边不再认这个编号了")
        self.now = at(23, 7)
        share.work(self.gather)
        self.assertEqual("2026-12-22", self.server.days[-1], "从删的那天接着来，以前的不重传")

    def test_delete_still_works_after_turning_off(self):
        share = self.sent_two()
        self.yes = False
        share.tidy()
        self.server.seen.clear()
        share.forget()
        self.assertTrue(share.due())
        share.work(self.gather)
        self.assertEqual(["/v1/forget"], [path for path, _body in self.server.seen])
        self.assertEqual((0, False, ""), (share.state().sent, share.state().on, share.state().install))

    def test_delete_keeps_trying(self):
        """点一次就算数：连不上就记着，关了再开也接着试，没删成之前不说删好了。"""
        share = self.sent_two()
        self.server.script = [OSError(), no("broken", 500)]
        share.forget()
        for _ in range(3):
            share.work(self.gather)
            self.now = max(self.now, share.state().next) + 1
            share = self.share()
            share.tidy()
        self.assertEqual((0, False), (share.state().sent, share.state().erasing))
        self.assertEqual(3, [path for path, _body in self.server.seen].count("/v1/forget"))

    def test_delete_is_not_held_up_by_a_broken_count(self):
        """数本机记录那一步天天出错，也不能连累「删掉」。"""
        share = self.sent_two()
        share.forget()
        self.now = at(23, 7)
        with self.assertRaises(ZeroDivisionError):
            share.work(lambda *_: 1 / 0)
        self.assertEqual((0, False), (share.state().sent, share.state().erasing))

    def test_new_number_and_the_old_can_still_be_deleted(self):
        share = self.sent_two()
        old = share.state().install
        share.renew()
        self.now = at(23, 7)
        share.work(self.gather)
        self.assertEqual([old, old, share.state().install], self.server.ids)
        self.assertNotEqual(old, share.state().install)
        self.server.seen.clear()
        share.forget()
        share.work(self.gather)
        self.assertEqual(2, len(set(self.server.ids)), "两个编号传过的都要删")

    def test_may_have_arrived_is_deleted_too(self):
        """没等到回话的那一份可能已经到了，一起请那边删。"""
        share = self.joined()
        old = share.state().install
        self.server.script = [TimeoutError()]
        self.now = at(21, 7)
        share.work(self.gather)
        share.forget()
        share.work(self.gather)
        self.assertEqual(("/v1/forget", old), (self.server.seen[-1][0], self.server.seen[-1][1]["install"]))
        self.assertEqual((), share.state().queued)

    def test_nothing_sent_nothing_to_delete(self):
        share = self.joined()
        share.forget()
        self.assertFalse(share.state().erasing)
        share.work(self.gather)
        self.assertEqual([], self.server.seen)

    def test_turned_off_while_one_is_on_its_way(self):
        """发到一半关掉：那一份可能已经到了，要记在传过的里，不然用户以为什么都没传。"""
        share = self.joined()
        self.now = at(21, 7)

        def send(path, body, still):
            self.assertTrue(still())
            self.yes = False
            share.tidy()
            return 200, '{"ok":true}'
        self.server = share.send = send
        share.work(self.gather)
        self.assertEqual((1, (), False), (share.state().sent, share.state().queued, share.state().on))

    def test_sample_before_saying_yes(self):
        """点头之前给人看的：真的是最近一天的，编号先用 0 顶着，什么都不存。"""
        days = [day(19), day(20, found={102: ["异色"]})]
        got = cloud.sample(days)
        self.assertEqual(("2026-12-20", "0" * 32), (got["day"], got["install"]))
        cloud.check(got)
        self.assertIsNone(cloud.sample([]))
        self.assertFalse(self.path.exists())


class OffTests(Case):
    def test_only_the_owners_address_in_the_code(self):
        """只有主人自己的那一个网址，加密的。1.1.2 起公开版也开着：打包时把它清空了，这里会红（主人 2026-12-24）。"""
        self.assertEqual("https://stats.kacarl.com", cloud.ADDRESS)
        text = (ROOT / "src/kibo/stats_cloud.py").read_text("utf-8")
        self.assertNotRegex(text.replace(cloud.ADDRESS, "", 1), r"https?://(?!127\.0\.0\.1)[\w-]+\.\w")
        self.assertNotRegex(text, "workers.dev")

    def test_where_to_look_at_the_chart(self):
        """给所有人看的网页，就是那个网址的首页。网址空着就没有。"""
        self.assertEqual("https://stats.kacarl.com/", cloud.chart())
        with patch.object(cloud, "ADDRESS", ""):
            self.assertEqual("", cloud.chart())

    def test_only_one_way_out(self):
        """会往外发的只有 web 一个函数，本机统计和装包那一半碰不到网络。"""
        banned = {"socket", "ssl", "http", "urllib", "requests", "httpx", "aiohttp", "websockets", "ftplib", "smtplib", "subprocess"}
        tree = ast.parse((ROOT / "src/kibo/stats_cloud.py").read_text("utf-8"))
        holder = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                holder[child] = node

        def inside(node):
            while node in holder:
                node = holder[node]
                if isinstance(node, ast.FunctionDef) and node.name == "web":
                    return True
            return False
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            if any(name.split(".")[0] in banned or name.endswith("providers") for name in names):
                self.assertTrue(inside(node), ast.unparse(node))


class WebTests(Case):
    """真的走一遍网络，对着自己开在 127.0.0.1 上的假服务。"""

    def serve(self, *script):
        server = FakeAI(*script)
        server.over = threading.Event()
        self.addCleanup(server.close)
        self.addCleanup(server.over.set)
        return server

    def test_sends_and_reads_back(self):
        server = self.serve((200, '{"ok":true}'), (200, '{"hello":"你好"}'))
        send = cloud.web(server.url + "/stats/")
        self.assertEqual((200, '{"ok":true}'), send("/v1/packet", cloud.wire(packet()), lambda: True))
        self.assertEqual((200, '{"hello":"你好"}'), send("/v1/summary?version=1", "", lambda: True))
        first, second = server.seen
        self.assertEqual(("/stats/v1/packet", packet()), (first.path, json.loads(first.raw)))
        self.assertEqual("/stats/v1/summary?version=1", second.path)
        self.assertEqual(len(cloud.wire(packet()).encode()), int(first.headers["Content-Length"]))
        told = {name.lower(): value for name, value in first.headers.items()} if hasattr(first.headers, "items") else dict(first.headers)
        self.assertLessEqual(set(told), {"host", "content-length", "content-type", "accept", "accept-encoding", "user-agent", "connection"})
        self.assertEqual("ok-kibo", told["user-agent"], "不带系统、版本这些")

    def test_asks_once_more_when_connected(self):
        server = self.serve()
        with self.assertRaises(cloud.Stopped):
            cloud.web(server.url)("/v1/packet", cloud.wire(packet()), lambda: False)
        time.sleep(.1)
        self.assertEqual([], server.seen)

    def test_never_follows_to_another_place(self):
        other = self.serve()

        def away(handler):
            handler.send_response(302)
            handler.send_header("Location", other.url + "/v1/packet")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
        status, _text = cloud.web(self.serve(away).url)("/v1/packet", cloud.wire(packet()), lambda: True)
        self.assertEqual((302, []), (status, other.seen))

    def test_slow_or_endless_is_cut(self):
        for script, seconds in ((drip, .4), ((200, "x" * (cloud.MOST_BYTES + 10)), 5.)):
            began = time.monotonic()
            with self.assertRaises(OSError):
                cloud.web(self.serve(script).url, seconds)("/v1/packet", "{}", lambda: True)
            self.assertLess(time.monotonic() - began, 4)

    def test_nobody_there(self):
        server = self.serve()
        server.close()
        with self.assertRaises(OSError):
            cloud.web(server.url, 2.)("/v1/packet", "{}", lambda: True)

    def test_only_encrypted(self):
        for wrong in ("http://stats.example.invalid", "", "stats.example.invalid", "ftp://127.0.0.1/", "https://user:pass@stats.example.invalid"):
            with self.subTest(wrong), self.assertRaises(ValueError):
                cloud.web(wrong)
        cloud.web("https://stats.example.invalid/kibo")


class NumberTests(unittest.TestCase):
    def test_close_to_the_exact_interval(self):
        """近似式和精确泊松区间比：5 只以上两头都差不到 1%，2 只以上差不到一成。"""
        for count in (*range(1, 60), 200, 1000):
            low, high = stats.interval(count)
            off = max(abs(cloud.edge(count, -1.96) / low - 1), abs(cloud.edge(count + 1, 1.96) / high - 1))
            if count >= 2:
                self.assertLess(off, .01 if count >= 5 else .1, count)
        self.assertEqual(0, cloud.edge(0, -1.96))

    def test_table_counts_as_having_seen_a_few(self):
        low, mean, high = cloud.weigh(0, 0)
        self.assertAlmostEqual(1, mean, msg="一次都没看过，就照表里的")
        self.assertTrue(low < 1 < high)
        self.assertLess(cloud.weigh(0, 5)[1], 1)
        few, many = cloud.weigh(6, 3), cloud.weigh(600, 300)
        self.assertLess(few[1], many[1], "看得少的时候往表里靠，看得多了就照看到的")
        self.assertAlmostEqual(2, many[1], 1)
        self.assertTrue(many[0] > 1.8 and many[2] < 2.2)

    def test_right_about_as_often_as_it_says(self):
        """编一万次：真正的倍数落在给的两头之间，大约九成半。"""
        import numpy as np
        rng = np.random.default_rng(7)
        for truth in (.7, 1., 1.6):
            expect = rng.uniform(5, 60, 10_000)
            found = rng.poisson(expect * truth)
            hits = sum(low <= truth <= high for low, _mean, high in (cloud.weigh(int(k), float(e)) for k, e in zip(found, expect)))
            self.assertGreater(hits / 10_000, .92, truth)


def summary(*rows, version="1", **more):
    """服务器给的那种汇总：每个刷新点 [编号, 看过几次, 出过几只, 各类型几只, 少的一头, 多的一头]。"""
    return {"schema": 1, "version": version, "made": "2026-12-22", "people": 9, "packets": 80, "maps": {"xysg": [list(row) for row in rows]}, **more}


SPLIT = {"团团兽": {"异色": .5, "闪光": .5}, "墩墩兽": {"异色": .2, "闪光": .8}}


class SummaryTests(Case):
    """服务器只数次数，不放刷新表；该出几只、几倍、够不够，在本机照刷新表算。"""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(cloud, "_split", return_value=SPLIT))

    def test_by_point(self):
        got = cloud.estimate(summary((101, 1000, 12, {"异色": 2}, 0, 0), (102, 100, 0, {}, 0, 0)))
        point = got["xysg", 101]
        self.assertEqual((1000, 12), (point.looks, point.found))
        self.assertAlmostEqual(10., point.expect)
        self.assertAlmostEqual(17 / 15, point.times()[1])
        self.assertEqual("same", point.verdict())
        self.assertEqual((None, ""), (got["xysg", 102].times(), got["xysg", 102].verdict()), "按表才该出 2 只，数据不足")

    def test_by_map(self):
        got = cloud.estimate(summary((101, 1000, 12, {}, 0, 0), (103, 1000, 28, {}, 0, 0)), "图")
        self.assertEqual(["xysg"], list(got))
        self.assertEqual((2000, 40), (got["xysg"].looks, got["xysg"].found))
        self.assertAlmostEqual(40., got["xysg"].expect)

    def test_by_kibo_shares_out_what_is_not_told(self):
        """只知道那个点出过一只，不知道是哪种：按表里各占多少分。只有一种的点就全算它的。"""
        got = cloud.estimate(summary((101, 1000, 10, {}, 0, 0), (102, 1000, 20, {}, 0, 0), (103, 1000, 30, {}, 0, 0)), "奇波")
        self.assertEqual({"团团兽", "墩墩兽"}, got.keys())
        self.assertAlmostEqual(10 + 15, got["团团兽"].found)
        self.assertAlmostEqual(10 + 15, got["团团兽"].expect)
        self.assertAlmostEqual(5 + 30, got["墩墩兽"].found)
        self.assertEqual((2000, 2000), (got["团团兽"].looks, got["墩墩兽"].looks))

    def test_by_kind_only_counts_the_ones_told_apart(self):
        """没认出类型的不拿来比：只在认出来的那些里，看每种各占多少。"""
        got = cloud.estimate(summary((101, 5000, 50, {"异色": 36, "闪光": 4, stats.UNNAMED: 10}, 0, 0)))["xysg", 101]
        self.assertEqual({"异色": 36, "闪光": 4}, dict(got.kinds))
        self.assertAlmostEqual(20, got.usual["异色"])
        self.assertAlmostEqual(20, got.usual["闪光"])
        self.assertEqual(("many", "few"), (got.verdict("异色"), got.verdict("闪光")))
        self.assertIsNone(got.times("星彩"), "表里没有、也没见过")
        with patch.object(cloud, "_split", return_value={}):
            self.assertIsNone(cloud.estimate(summary((101, 5000, 50, {"异色": 30}, 0, 0)))["xysg", 101].times("异色"), "本机没有资料库，不瞎猜")

    def test_far_off_is_said_not_believed(self):
        """大家报的是表里的好几倍：可能有活动，也可能有人乱报，不能当成「这里出得多」推荐出去。"""
        for found, verdict in ((400, "odd"), (150, "many"), (100, "same"), (60, "few"), (3, "odd")):
            self.assertEqual(verdict, cloud.estimate(summary((101, 10000, found, {}, 0, 0)))["xysg", 101].verdict(), found)

    def test_unknown_points_and_other_versions_are_dropped(self):
        got = cloud.estimate(summary((101, 100, 0, {}, 0, 0), (999, 100, 90, {}, 0, 0)))
        self.assertEqual({("xysg", 101)}, got.keys())
        self.assertEqual({}, cloud.estimate(summary((101, 100, 0, {}, 0, 0), version="2")), "编号要按同一版资料解释")
        self.assertEqual({}, cloud.estimate(summary(maps={"fls": [[101, 1, 0, {}, 0, 0]]})), "本机没有那张图的资料")

    def test_mine_looks_like_everyones(self):
        """本机的几天和服务器的汇总是一个样子，同一套算法算两边。"""
        days = [day(20, found={102: ["异色", "闪光"]}), day(21, found={102: [stats.UNNAMED], 103: ["闪光"]})]
        got = cloud.mine(days)
        self.assertEqual("1", got["version"])
        self.assertEqual({"xysg": [[101, 2, 0, {}], [102, 2, 3, {"异色": 1, "闪光": 1, stats.UNNAMED: 1}]]}, got["maps"], "没扫过、碰巧看到的不算")
        whole = stats.tally(days, "图")["xysg"]
        here = cloud.estimate(got, "图")["xysg"]
        self.assertEqual((whole.looks, whole.found), (here.looks, here.found))
        self.assertAlmostEqual(whole.expect, here.expect)
        self.assertIsNone(cloud.mine([]))

    def test_reads_only_what_was_agreed(self):
        good = summary((101, 40, 2, {"异色": 2}, .01, .1))
        got = cloud.read_summary(json.dumps(good), "1")
        self.assertEqual({"xysg": [[101, 40, 2, {"异色": 2}]]}, got["maps"])
        self.assertEqual((9, "2026-12-22"), (got["people"], got["made"]))
        for wrong in ("", "[]", "null", "{", json.dumps(summary(version="2")), json.dumps(summary((101, 40, 2, {"异色": "2"}, 0, 0))),
                      json.dumps(summary((101, 40.5, 2, {}, 0, 0))), json.dumps(summary((101, 0, 2, {}, 0, 0))), json.dumps(summary((101, 40, -1, {}, 0, 0))),
                      json.dumps(summary((101, 40, 2, {"<b>": 2}, 0, 0))), json.dumps(summary(("101", 40, 2, {}, 0, 0))), json.dumps(summary((101, 40))),
                      json.dumps(summary(maps=[])), json.dumps(summary(people="很多")), json.dumps(summary(made="<img>")), json.dumps(summary(maps={"xysg": {}}))):
            with self.subTest(wrong[:80]):
                self.assertIsNone(cloud.read_summary(wrong, "1"))


    def test_whole_is_what_the_page_says(self):
        """网页最上面的总数是一片一片加起来的。软件说的也得是那两个数，不能只加单独给出来的几处。"""
        rows, tiles = ((101, 40, 2, {"异色": 2}, .01, .1), (102, 30, 0, {}, 0, .1)), {"xysg": [[34, 90, 3, {"异色": 3}, .01, .1], [54, 25, 0, {}, 0, .1]], "fls": [[11, 20, 1, {}, 0, .2]]}
        self.assertEqual((135, 4), cloud.read_summary(json.dumps(summary(*rows, areas=tiles)), "1")["whole"])
        for older in ({}, {"areas": {}}):
            self.assertEqual((70, 2), cloud.read_summary(json.dumps(summary(*rows, **older)), "1")["whole"], "没有一片一片的，网页也是把几处加起来")
        for wrong in ([], {"xysg": [[34, "90", 3, {}, 0, 0]]}, {"xysg": [[34, 90, -3, {}, 0, 0]]}, {"xysg": [[34, 90]]}, {"xysg": [[34, 90, 3, {"<b>": 1}, 0, 0]]}):
            with self.subTest(wrong):
                self.assertIsNone(cloud.read_summary(json.dumps(summary(*rows, areas=wrong)), "1"))

    def test_the_chance_of_one_look(self):
        low, high = cloud.odds(900, 20)
        self.assertAlmostEqual(cloud.edge(20, -1.96) / 900, low)
        self.assertAlmostEqual(cloud.edge(21, 1.96) / 900, high)
        self.assertTrue(low < 20 / 900 < high)
        self.assertEqual(1, cloud.odds(1, 1)[1], "不会超过每次都出")
        self.assertEqual(0, cloud.odds(40, 0)[0])
        self.assertEqual(["不到 0.01%", "0.012%", "0.5%", "1.3%", "10%", "57%"], [cloud.percent(one) for one in (.00001, .000123, .005, .0125001, .0996, .567)])


class AskTests(Queue):
    def test_everyone_only_after_a_yes(self):
        text = json.dumps(summary((101, 40, 2, {}, 0, 0)))
        self.server.script = [(200, text), (404, '{"ok":false,"why":"none"}'), (200, "<html>")]
        self.assertIsNone(self.share().everyone("1"))
        self.assertEqual([], self.server.seen)
        share = self.joined()
        self.assertEqual(9, share.everyone("1")["people"])
        self.assertEqual("/v1/summary?version=1", self.server.seen[0][0])
        self.assertIsNone(share.everyone("1"), "那边还没有汇总")
        self.assertIsNone(share.everyone("1"))
        self.server.script = [OSError()]
        with self.assertRaises(OSError):
            share.everyone("1")


@unittest.skipUnless((ROOT / "user_data/game_data").is_dir(), "这台电脑上没有刷新点资料")
class RealTableTests(unittest.TestCase):
    """本机有资料时核对一遍大小和范围，不把里面的数写出来。"""

    def test_a_real_day_passes_and_fits(self):
        regions = [region for region in snap.REGIONS.values() if snap.table_for(region)]
        if not regions:
            self.skipTest("这台电脑上没有刷新点资料")
        days = [Day("2026-12-21", region, dict.fromkeys(snap.table_for(region).ids.tolist(), SURE), {}) for region in regions]
        got = cloud.pack(stats.observations(days), ID)
        self.assertLess(len(cloud.wire(got).encode()), cloud.BODY / 3)
        self.assertLess(max(len(one["looked"]) for one in got["maps"].values()), cloud.POINTS * .8, "快到上限了：超过的话整包都不发，两边的 POINTS、BODY 要一起放宽")
        names = {name for region in regions for row in snap.table_for(region).rows for name, _share in row["kibo"]}
        self.assertLessEqual(names, cloud._split().keys() or names, "每种奇波都要查得到类型各占多少")
        full = cloud.estimate(cloud.mine(days), "奇波")
        self.assertAlmostEqual(sum(math.exp(c) for region in regions for c in snap.table_for(region).chance), sum(one.expect for one in full.values()), 6)


class ColumnTests(Case):
    def test_the_rules_are_shared_with_the_export(self):
        """导出和上传查的是同一份规矩。"""
        good = ("1", "2026-12-22", "xysg", 1, "", 1)
        stats.check([good])
        for i, wrong in ((0, "１"), (0, "123456789"), (1, "2026-12-22 12:34"), (2, "小明"), (3, 123456789), (3, "1\n"), (4, "UID 123"), (5, 2)):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                stats.check([(*good[:i], wrong, *good[i + 1:])])
        with self.assertRaises(ValueError):
            stats.check([(*good, "多一列")])
        self.assertEqual(set(stats.FIELDS), set(stats.RULES))


if __name__ == "__main__":
    unittest.main()
