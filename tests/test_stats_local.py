"""本机统计（src/kibo/stats_local.py）。扫过的地方、记录、刷新点全是这里现编的。"""
import ast
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.kibo import snap, stats_local as stats, swept
from src.kibo.records import KiboRecord
from src.kibo.stats_local import Day
from src.kibo.swept import MAYBE, MISSED, NONE, SURE
from tests.test_snap import spawn, table

ROOT = Path(__file__).resolve().parents[1]
ROWS = [spawn(1, 0, site="群落1", expect=.01), spawn(2, 9, site="群落1", expect=.02), spawn(3, 90, site="群落2", expect=.03)]


def record(point, day="2026-12-22", region="xysg", kind=None, mark="A", hour="12:00:00"):
    return KiboRecord(f"{day} {hour}", region, 1., 2., None, "test", mark_id=mark, kind=kind,
                      snap={"id": point, "version": "1"} if point else {"why": "太远", "version": "1"})


def book(**states):
    """p1=SURE 这样写每个刷新点扫到的程度；同一个点写几处用 p1_2。"""
    ids = tuple(f"kiboHabitat.{name[1:].split('_')[0]}~9001~{i}~0" for i, name in enumerate(states))
    return SimpleNamespace(spots=SimpleNamespace(ids=ids), seen=np.array(list(states.values()), np.uint8))


class IntervalTests(unittest.TestCase):
    def test_textbook_values(self):
        """95% 精确泊松区间，和统计手册的表对。"""
        for count, low, high in ((0, 0, 3.689), (1, .025, 5.572), (5, 1.623, 11.668), (20, 12.217, 30.888), (100, 81.364, 121.627)):
            got = stats.interval(count)
            self.assertAlmostEqual(low, got[0], 2)
            self.assertAlmostEqual(high, got[1], 2)


class ReadTests(unittest.TestCase):
    def read(self, records=(), **states):
        with patch.object(swept, "open_day", return_value=book(**states)) as opened:
            got = stats.read("2026-12-22", "xysg", records, "存档", "记录")
        opened.assert_called_once_with("2026-12-22", "xysg", "存档", "记录")
        return got

    def test_places_of_one_point_must_all_be_seen(self):
        got = self.read(p1=SURE, p1_2=SURE, p2=SURE, p2_2=MISSED, p3=MAYBE, p4=NONE)
        self.assertEqual({1: SURE, 2: MISSED, 3: MAYBE, 4: NONE}, got.seen)

    def test_one_kibo_a_day_on_one_point(self):
        rows = [record(1), record(1, mark="B"), record(1, mark="C", kind="闪光"), record(2, kind="异色"), record(2, kind="星彩", mark="B"),
                record(3, day="2026-12-21"), record(3, region="fls"), record(None), record(None, mark="B")]
        got = self.read(rows, p1=SURE)
        self.assertEqual({1: ["闪光"], 2: ["异色", "星彩"]}, got.found)     # 没认出类型的和认出来的是同一只
        self.assertEqual(2, got.loose)

    def test_day_changes_at_four(self):
        rows = [record(1, day="2026-12-23", hour="03:59:59"), record(2, day="2026-12-23", hour="04:00:00")]
        self.assertEqual({1: [stats.UNNAMED]}, self.read(rows, p1=SURE).found)

    def test_what_the_hunt_drove_out_is_not_a_daily_spawn(self):
        """反复打群落打出来的特殊奇波，不是每天刷出来的那批，算每天的机会时不能算进去。"""
        rows = [replace(record(1), source="hunt"), replace(record(2), source="map_minimap")]
        self.assertEqual({2}, set(self.read(rows, p1=SURE, p2=SURE).found))

    def test_said_to_be_wrong_is_not_counted(self):
        """记录里标成看错了的不算出过。那天只有这一只、又没跑图的，整天都不进来。"""
        rows = [record(1), replace(record(2, mark="B"), wrong=True), replace(record(1, day="2026-12-20", region="fls"), wrong=True)]
        with patch.object(swept, "open_day", return_value=book(p1=SURE)):
            got = stats.history(rows, "没有这个文件夹", "没有这个文件夹")
        self.assertEqual([("2026-12-22", "xysg", [1])], [(d.day, d.region, list(d.found)) for d in got])

    def test_history_can_be_stopped_between_days(self):
        """正数着就开始跑图了：下一天之前停下，不拖慢它。"""
        asked = []

        def rest():
            asked.append(1)
            if len(asked) == 3:
                raise InterruptedError
        with patch.object(swept, "open_day", return_value=book(p1=SURE)) as opened, self.assertRaises(InterruptedError):
            stats.history([record(1, day=f"2026-12-{n}") for n in range(10, 20)], "没有这个文件夹", "没有这个文件夹", rest=rest)
        self.assertEqual(2, opened.call_count)

    def test_history_is_every_day_with_runs(self):
        with TemporaryDirectory() as folder:
            tick = '{"t": 60, "type": "flight", "region": "xysg", "located_fix": true, "x": 5, "y": 6, "floor_agl_m": 20}\n'
            for name, log in (("20261221_200000", tick), ("20261222_050000", tick), ("20261223_120000", ""), ("不是记录", tick)):
                (Path(folder) / name).mkdir()
                (Path(folder) / name / "log.jsonl").write_text(log, encoding="utf-8")
            seen = {("2026-12-21", "xysg"): book(p1=SURE), ("2026-12-22", "fls"): book(p1=MISSED)}
            with patch.object(swept, "open_day", side_effect=lambda day, region, *_: seen.get((day, region), book())) as opened:
                got = stats.history([record(2, day="2026-12-20"), record(1, region="fls")], "没有这个文件夹", folder)
        # 12-20 那天没有跑图记录，可是看到过一只；12-22 弗利斯没扫到，也看到过一只
        self.assertEqual([("2026-12-20", "xysg"), ("2026-12-21", "xysg"), ("2026-12-22", "fls")], [(d.day, d.region) for d in got])
        self.assertNotIn("2026-12-23", {call.args[0] for call in opened.call_args_list})      # 空记录的那天不去建存档

    def test_days_seen_by_hand_count_whether_or_not_something_was_there(self):
        """十天都是开着「帮我盯着」自己玩，看过同一处，只有 15 号出过一只。只数 15 号的话，机会就成了次次都有。"""
        with TemporaryDirectory() as folder:
            for name in (*(f"2026-12-{n}-xysg.npz" for n in range(10, 20)), "2026-12-12-xll.npz", "别的.npz", "2026-12-13-xysg.npz.tmp"):
                (Path(folder) / name).touch()
            with patch.object(swept, "open_day", return_value=book(p1=MAYBE)):
                days = stats.history([record(1, day="2026-12-15")], folder, "没有这个文件夹")
                some = stats.history([], folder, "没有这个文件夹", since="2026-12-18")
        self.assertEqual([(f"2026-12-{n}", "xysg") for n in range(10, 20)], [(d.day, d.region) for d in days])
        self.assertEqual(2, len(some))
        with patch.object(snap, "table_for", return_value=table(*ROWS)):
            got = stats.tally(days)["xysg"]
            self.assertEqual([1] * 10, [row[5] for row in stats.observations(days)])
        self.assertEqual((10, 1, 0), (got.looks, got.found, got.extra))


class TallyTests(unittest.TestCase):
    def tally(self, days, by="图"):
        with patch.object(snap, "table_for", return_value=table(*ROWS)):
            return stats.tally(days, by)

    def test_counts(self):
        days = [Day("2026-12-21", "xysg", {1: SURE, 2: MAYBE, 3: MISSED}, {1: ["异色"]}),
                Day("2026-12-22", "xysg", {1: SURE, 2: SURE, 3: SURE}, {3: [stats.UNNAMED]}, 1)]
        got = self.tally(days)["xysg"]
        self.assertEqual((5, 1, 2, 1), (got.looks, got.maybe, got.found, got.extra))
        self.assertEqual({"异色": 1, stats.UNNAMED: 1}, dict(got.kinds))
        self.assertAlmostEqual(.01 * 2 + .02 * 2 + .03, got.expect)
        by_site = self.tally(days, "群落")
        self.assertEqual({("xysg", "群落1"): (4, 1), ("xysg", "群落2"): (1, 1)}, {k: (t.looks, t.found) for k, t in by_site.items()})
        self.assertEqual({1: 2, 2: 2, 3: 1}, {k[1]: t.looks for k, t in self.tally(days, "刷新点").items()})
        self.assertEqual({"2026-12-21": 1, "2026-12-22": 1}, {k: t.found for k, t in self.tally(days, "游戏日").items()})

    def test_seen_without_a_sweep_is_not_used_for_the_odds(self):
        """没有跑图记录、碰巧看到的那只：那天没看到的点我们不知道，算进去概率会偏高。"""
        got = self.tally([Day("2026-12-22", "xysg", {1: SURE, 2: MISSED}, {2: ["闪光"]})])["xysg"]
        self.assertEqual((1, 0, 1), (got.looks, got.found, got.extra))
        self.assertIn("另有 1 只", got.words())
        only = self.tally([Day("2026-12-22", "xysg", {}, {2: ["闪光"]})])["xysg"]
        self.assertIn("碰巧看到过 1 只", only.words())

    def test_points_that_can_never_be_special_are_left_out(self):
        self.assertEqual(1, self.tally([Day("2026-12-22", "xysg", {1: SURE, 99: SURE}, {})])["xysg"].looks)

    def test_one_or_two_are_no_conclusion(self):
        for found in ({}, {1: ["异色"]}, {1: ["异色"], 2: ["闪光"]}):
            words = self.tally([Day("2026-12-22", "xysg", {1: SURE, 2: SURE, 3: SURE}, found)])["xysg"].words()
            self.assertIn(f"出过 {len(found)} 只", words)
            self.assertIn("太少", words)
            self.assertNotRegex(words, "%|机会|平均")

    def many(self, hits, days=400):
        """三个点扫 days 天，按表该出 0.06 × days 只。"""
        return self.tally([Day(f"天{i}", "xysg", {1: SURE, 2: SURE, 3: SURE}, {1: ["异色"]} if i < hits else {}) for i in range(days)])["xysg"]

    def test_enough_gives_a_range_and_compares_with_the_table(self):
        got = self.many(24)
        low, high, usual = got.per_day()
        self.assertLess(low, 24 / 400)
        self.assertGreater(high, 24 / 400)
        self.assertAlmostEqual(.06, usual)
        self.assertIn("对得上", got.words())
        self.assertRegex(got.words(), r"机会 3\.8% 到 8\.9%.*6\.0%")
        self.assertIn("少", self.many(8).words())
        self.assertIn("多", self.many(60).words())

    def test_nothing_found_can_also_be_enough(self):
        self.assertNotIn("太少", self.many(0).words())

    def test_no_local_data_gives_nothing(self):
        with patch.object(snap, "table_for", return_value=None):
            days = [Day("2026-12-22", "xysg", {1: SURE}, {})]
            self.assertEqual({}, stats.tally(days, "图"))
            self.assertEqual([], stats.observations(days))


class ObservationTests(unittest.TestCase):
    def test_rows_for_the_cloud(self):
        days = [Day("2026-12-22", "xysg", {1: SURE, 2: MAYBE, 3: MISSED}, {2: ["异色", "闪光"], 3: [stats.UNNAMED]}, 4)]
        with patch.object(snap, "table_for", return_value=table(*ROWS)):
            rows = stats.observations(days)
        self.assertEqual([("1", "2026-12-22", "xysg", 1, "", 1), ("1", "2026-12-22", "xysg", 2, "异色", 1),
                          ("1", "2026-12-22", "xysg", 2, "闪光", 1), ("1", "2026-12-22", "xysg", 3, stats.UNNAMED, 0)], rows)
        self.assertEqual(len(stats.FIELDS), len(rows[0]))

    def test_no_network_in_the_code(self):
        banned = {"socket", "ssl", "http", "urllib", "requests", "httpx", "aiohttp", "websockets", "ftplib", "smtplib", "subprocess"}
        for name in ("src/kibo/stats_local.py", "src/kibo/snap.py", "tools/export_obs.py"):
            tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
            used = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
            used |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
            self.assertFalse(used & banned, name)


if __name__ == "__main__":
    unittest.main()
