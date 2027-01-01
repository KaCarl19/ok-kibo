"""每趟的索引：一趟一行，坏一行只丢一行；从旧日志补得出以前的趟；还要多久按最近三趟算。"""
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.kibo import run_index
from src.kibo.records import BEIJING
from src.kibo.run_index import Flown, Run, RunIndex, read_run


def run(name="20261222_015718", **more):
    return Run(**{**dict(id=name, day="2026-12-21", start="2026-12-22 01:57:18", end="2026-12-22 02:40:40", choice="新芽山谷",
                         regions=("xysg",), seg=3, total=3, ended="done", found=2, missed=0, blocked=7, reopened=0, height=(13, 21),
                         frames=True, minutes={"xysg": 31.9}, tail=11.5), **more})


class Folder(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def log(self, name, *events, flight=(), frames=0, tail="", old=False):
        """写一趟假的日志。events 是 (第几秒, 那句话)。old：1.0.8 跑的，开头没写是哪个游戏号。"""
        folder = self.root / name
        (folder / "frames").mkdir(parents=True)
        rows = [dict(t=t, event=text) for t, text in events] + [dict(t=t, type="flight", **row) for t, row in flight]
        rows += [] if old else [dict(t=0, type="flight", account="")]
        (folder / "log.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in sorted(rows, key=lambda r: r["t"])) + "\n" + tail,
                                          encoding="utf-8")
        for i in range(frames):
            (folder / "frames" / f"{i:06d}.jpg").write_bytes(b"x")
        return folder


def segments(name, code, total, start, each, first=1):
    """从第 first 段飞到最后一段，每段 each 秒，都到了终点。"""
    for i, k in enumerate(range(first, total + 1)):
        yield start + i * each, f"{name} 第 {k}/{total} 段：full-{code}-{k:02d}.json，50 个点"
        yield start + (i + 1) * each - 1, f"{name} 第 {k}/{total} 段结束，检测到「当前无法切换角色」0 次"


def summary(t, head, *lines):
    yield t, head
    yield t, "# 跑图总结"
    for line in lines:
        yield t, line


class PlannedTests(Folder):
    def test_a_planned_trip_that_was_never_written_down(self):
        """「让软件规划」飞到一半软件没了，那一行是从日志里补的：写的是看没看过的地方，不是「一条自己的线」。"""
        folder = self.log("20261230_060000", (5, "弗利斯城邦 第 1/6 段：left-fls-19b-01.json，12 个点"), (300, "弗利斯城邦 第 2/6 段：left-fls-19b-02.json，9 个点"))
        got = read_run(folder)
        self.assertEqual(("auto", False, ("fls",)), (got.route, got.whole, got.regions))
        self.assertEqual("", read_run(self.log("20261230_070000", *segments("弗利斯城邦", "fls", 2, 5, 300))).route)


class IndexTests(Folder):
    def test_one_line_a_run(self):
        index = RunIndex(self.root)
        self.assertIsNone(index.last())
        index.append(run())
        line, = (self.root / "index.jsonl").read_text(encoding="utf-8").splitlines()
        row = json.loads(line)
        want = {"id": "20261222_015718", "day": "2026-12-21", "choice": "新芽山谷", "regions": ["xysg"], "from": 1, "seg": 3, "total": 3,
                "ended": "done", "why": "", "found": 2, "missed": 0, "blocked": 7, "reopened": 0, "height": [13, 21], "frames": True}
        self.assertEqual(want, {key: row[key] for key in want})
        self.assertEqual(run(), RunIndex(self.root).last())

    def test_newest_first_however_they_were_written(self):
        index = RunIndex(self.root)
        for name, start in (("b", "2026-12-22 05:00:00"), ("a", "2026-12-21 05:00:00"), ("c", "2026-12-23 05:00:00")):
            index.append(run(name, start=start))
        for one in (index, RunIndex(self.root)):
            self.assertEqual(["c", "b"], [r.id for r in one.recent(2)])
            self.assertEqual("c", one.last().id)

    def test_written_again_replaces_the_old_line(self):
        index = RunIndex(self.root)
        index.append(run(found=1))
        index.append(run(found=5))
        self.assertEqual([5], [r.found for r in index.recent(9)])
        self.assertEqual([5], [r.found for r in RunIndex(self.root).recent(9)])

    def test_a_bad_line_only_loses_itself(self):
        good = json.dumps(run().row(), ensure_ascii=False)
        other = json.dumps(run("20261222_030000", start="2026-12-22 03:00:00").row(), ensure_ascii=False)
        lines = [good, "{半行", "[]", '{"id": ""}', '{"id": "x", "seg": "三"}', "", other, '{"id": "20261222_0']
        (self.root / "index.jsonl").write_text("\n".join(lines), encoding="utf-8")
        with self.assertLogs("src.kibo.run_index", "WARNING") as logs:
            index = RunIndex(self.root)
            self.assertEqual(["20261222_030000", "20261222_015718"], [r.id for r in index.recent(9)])
            index.append(run("20261222_040000", start="2026-12-22 04:00:00"))        # 上次断电留下半行，下一行不能接在它后面
            self.assertEqual(3, len(RunIndex(self.root).recent(9)))
        self.assertIn("有 5 行", logs.output[0])

    def test_disk_trouble_keeps_the_run_in_memory(self):
        index = RunIndex(self.root / "没有这个文件夹")
        with patch.object(Path, "mkdir", side_effect=OSError), self.assertLogs("src.kibo.run_index", "WARNING"):
            index.append(run())
        self.assertEqual(run(), index.last())

    def test_game_day_turns_at_four(self):
        self.assertEqual("2026-12-21", run_index.day_of(datetime(2026, 12, 22, 3, 59, tzinfo=BEIJING)))
        self.assertEqual("2026-12-22", run_index.day_of(datetime(2026, 12, 22, 4, 0, tzinfo=BEIJING)))


class TypicalTests(Folder):
    """两种飞法分开算：照录制的高度飞，飞完就结束；贴着地面飞，飞完还要回头补漏十几分钟。"""

    def index(self, *minutes, region="xysg", tail=0.):
        index = RunIndex(self.root)
        for i, value in enumerate(minutes):
            index.append(run(f"r{i}", start=f"2026-12-{i + 1:02d} 08:00:00", minutes={region: value} if value else {}, tail=tail))
        return index

    def test_never_flown_uses_the_bundled_guess(self):
        index = RunIndex(self.root)
        self.assertEqual([(20, False), (30, False), (50, False)], [index.typical(maps) for maps in (("xysg",), ("fls",), ("xysg", "fls"))])
        self.assertEqual([(25, False), (35, False), (55, False)], [index.typical(maps, fill=20) for maps in (("xysg",), ("fls",), ("xysg", "fls"))])
        self.assertEqual((None, False), index.typical(("xll",)))
        self.assertEqual((None, False), index.typical(()))

    def test_middle_of_the_last_three(self):
        self.assertEqual((24, True), self.index(60, 27, 21, 24).typical(("xysg",)))

    def test_a_planned_run_says_nothing_about_a_whole_map(self):
        """「让软件规划」飞完剩下的几处只要两三分钟，算进来就成了整张图只要十二分钟。它花在补漏上的也不算。"""
        index = self.index()
        index.append(run("p", start="2026-12-29 08:00:00", minutes={"xysg": 2.5}, tail=10., whole=False))
        self.assertEqual((25, False), index.typical(("xysg",), fill=20))
        index.append(run("w", start="2026-12-28 08:00:00", minutes={"xysg": 21.}, tail=8.))
        self.assertEqual((29, True), index.typical(("xysg",), fill=20))

    def test_one_or_two_runs_are_enough(self):
        self.assertEqual((27, True), self.index(27.2).typical(("xysg",)))

    def test_unfinished_runs_do_not_count(self):
        self.assertEqual((27, True), self.index(27, None, None, None, None).typical(("xysg",)))

    def test_each_map_has_its_own(self):
        self.assertEqual((30, False), self.index(27).typical(("fls",)))
        self.assertEqual((27 + 30, False), self.index(27).typical(("xysg", "fls")))           # 有一张是先估的，整句就是先估的

    def test_another_scan_range_is_another_kind_of_run(self):
        """看得远了，路短好几倍：那几趟的时间不能拿来估 100 米的，反过来也一样。"""
        from src.kibo import scan_range, sweep_plan
        index = self.index(27, 28, 26)
        kept = sweep_plan.Kept("xysg", "r300abcdef", 300., 4.2, 1100., (), ())
        with scan_range.pretend(300), patch.object(sweep_plan, "current", return_value=kept):
            self.assertEqual((5, False), index.typical(("xysg",)), "还没飞过，照排路线时估的")
            index.append(run("r8", start="2026-12-20 08:00:00", minutes={"xysg": 7.}, tail=0., scan=300))
            self.assertEqual((7, True), index.typical(("xysg",)))
            with patch.object(sweep_plan, "current", return_value=None):
                self.assertEqual((30, False), index.typical(("fls",)), "没排成的飞随包那套")
        self.assertEqual((27, True), index.typical(("xysg",)), "改回来以后不受那趟影响")

    def test_filling_the_gaps_is_counted_once_at_the_end(self):
        index = self.index(30, 32, 28, tail=14)
        self.assertEqual((30 + 14, True), index.typical(("xysg",), fill=20))
        self.assertEqual((30 + 5, True), index.typical(("xysg",), fill=5))                     # 最长只给 5 分钟
        self.assertEqual((20, False), index.typical(("xysg",)))                                # 换了飞法，以前那几趟不算数

    def test_filling_the_gaps_goes_by_the_last_three_too(self):
        index = RunIndex(self.root)
        for i, tail in enumerate((19., 18., 17., 8., 6., 7.)):
            index.append(run(f"r{i}", start=f"2026-12-{i + 1:02d} 08:00:00", minutes={"xysg": 30}, tail=tail))
        self.assertEqual((30 + 7, True), index.typical(("xysg",), fill=20))


class LeftTests(Folder):
    """T 是以前飞一张图要多久，p 是飞了多少。p 小于四分之一只看 T，之后和这趟的快慢各占一半。"""

    def setUp(self):
        super().setUp()
        self.index = RunIndex(self.root)
        self.index.append(run("a", minutes={"xysg": 40}, tail=0.), run("b", minutes={"xysg": 40}, tail=15.))

    def test_early_on_only_habit_counts(self):
        self.assertEqual((40, True), self.index.left("xysg", 0, 0))
        self.assertEqual((32, True), self.index.left("xysg", .2, 30))            # 这趟慢得多，但还早，不跟着跳

    def test_later_both_count(self):
        self.assertEqual((20, True), self.index.left("xysg", .5, 20))
        self.assertEqual((25, True), self.index.left("xysg", .5, 30))            # (20 + 30) / 2
        self.assertEqual((35, True), self.index.left("xysg", .25, 40 / 3))       # 正好四分之一：(30 + 40) / 2

    def test_second_map_is_added(self):
        self.assertEqual((20 + 30, False), self.index.left("xysg", .5, 20, later=("fls",)))

    def test_filling_the_gaps_comes_after_the_last_map(self):
        """2026-12-22 四趟真实的跑图，飞完以后又补了 11 到 20 分钟。不加上它，后半程一直说快好了。"""
        self.assertEqual((20 + 15, True), self.index.left("xysg", .5, 20, fill=20))
        self.assertEqual((15, True), self.index.left("xysg", 1, 40, fill=20))
        self.assertEqual((9, True), self.index.left("xysg", 1, 40, fill=20, filling=6))
        self.assertEqual((0, True), self.index.left("xysg", 1, 40, fill=20, filling=18))
        self.assertEqual((None, False), self.index.left("xysg", 1, 40, fill=0, filling=3), "补漏关着，是去看没看清的特殊奇波")
        self.assertEqual((2, 0, 0), tuple(map(run_index.unsure, ("跑完了：新芽山谷，用时 9 分钟，这趟没发现特殊奇波，可能还有 2 只没看清。", "跑完了", None))))

    def test_carrying_on_from_the_middle(self):
        """从第 3 段接着跑：前面的不是这趟飞的，不能拿来算这趟有多快。"""
        self.assertEqual((16, True), self.index.left("xysg", .6, 1, begun=.6))
        minutes, _ = self.index.left("xysg", .8, 8, begun=.5)                    # 这趟飞了三成用了 8 分钟，剩两成
        self.assertAlmostEqual((8 + 8 * .2 / .3) / 2, minutes)

    def test_finished_and_unknown(self):
        self.assertEqual((0, True), self.index.left("xysg", 1, 44))
        self.assertEqual((None, False), self.index.left("xll", .5, 20))
        self.assertEqual((None, False), self.index.left("xysg", .5, 20, later=("xll",)))


class ReadTests(Folder):
    def read(self, *events, name="20261222_015718", **more):
        return read_run(self.log(name, *events, **more))

    def test_a_finished_run(self):
        got = self.read((0, "跑图记录：x"), *segments("新芽山谷", "xysg", 3, 5, 800),
                        (500, "被地形困住：传送脱困，从第 3 个点接着跑"), (900, "发现特殊奇波 @ (100, 200)，已记录"), (2400, "整图全部跑完"),
                        *summary(2402, "跑完了：新芽山谷，用时 40 分钟，3/3 段到了终点，发现特殊奇波 2 只，有 4 个点没飞到。去「大地图」看位置。",
                                 "已完成一轮补飞", "## 新芽山谷", "分段记录：新芽山谷 第 1/3 段（到段尾）；新芽山谷 第 2/3 段（到段尾）；新芽山谷 第 3/3 段（到段尾）"),
                        flight=[(i, dict(floor_agl_m=float(i % 40))) for i in range(100, 500)], frames=2)
        self.assertEqual(("20261222_015718", "2026-12-21", "2026-12-22 01:57:18", "2026-12-22 02:37:22"), (got.id, got.day, got.start, got.end))
        self.assertEqual(("新芽山谷", ("xysg",), 1, 3, 3, "done", ""), (got.choice, got.regions, got.first, got.seg, got.total, got.ended, got.why))
        self.assertEqual((2, 4, 1, 0, True), (got.found, got.missed, got.blocked, got.reopened, got.frames))
        self.assertEqual((10, 20), got.height)
        self.assertAlmostEqual(2400 / 60, got.minutes["xysg"], 1)
        self.assertEqual(0, got.tail)

    def test_nothing_new_is_written_at_a_hundred_metres(self):
        self.assertNotIn("scan", run().row())
        self.assertEqual(300, run(scan=300).row()["scan"])

    def test_the_scan_range_it_was_flown_with(self):
        got = self.read(*segments("新芽山谷", "xysg", 3, 5, 60), (200, "整图全部跑完"), flight=[(-1, {"scan_m": 300})])
        self.assertEqual(300, got.scan)
        self.assertEqual(got, Run.of(json.loads(json.dumps(got.row()))))
        self.assertIsNone(self.read(*segments("新芽山谷", "xysg", 3, 5, 60), (200, "整图全部跑完"), name="20261222_020000").scan)

    def test_both_maps_have_their_own_minutes(self):
        got = self.read(*segments("弗利斯城邦", "fls", 5, 10, 400), *segments("新芽山谷", "xysg", 3, 2010, 500), (3520, "整图全部跑完"))
        self.assertEqual(("两图都跑", ("fls", "xysg"), 3, "done"), (got.choice, got.regions, got.seg, got.ended))
        self.assertAlmostEqual(2000 / 60, got.minutes["fls"], 1)
        self.assertAlmostEqual(1500 / 60, got.minutes["xysg"], 1)

    def test_filling_the_gaps_is_kept_apart(self):
        got = self.read(*segments("新芽山谷", "xysg", 3, 5, 600), (1805, "贴地绕山：没扫到的群落传送过去补飞，最多 20 分钟"), (2705, "整图全部跑完"))
        self.assertAlmostEqual(30, got.minutes["xysg"], 1)
        self.assertAlmostEqual(15, got.tail, 1)

    def test_a_trip_for_eggs(self):
        """只去捡蛋的那种：写明是去捡蛋的、哪张图，不能说成「飞了一条自己的线」。"""
        got = self.read((5, "弗利斯城邦：21 个蛋巢有蛋，去捡 2 个，大约 2 分钟，19 个去不了"), (6, "弗利斯城邦 第 1/2 个蛋"),
                        (60, "捡蛋：第 1/2 个，捡到「天使的蛋」"), (61, "弗利斯城邦 第 2/2 个蛋"), (99, "弗利斯城邦 第 2/2 个蛋，再试一次"),
                        *summary(1080, "捡蛋结束：弗利斯城邦，用时 18 分钟，捡到 1 个（天使的蛋 1），1 个没捡成。"))
        self.assertEqual(("eggs", ("fls",), "done", False, "", None), (got.route, got.regions, got.ended, got.whole, got.choice, got.seg))

    def test_eggs_after_the_whole_map_are_not_filling(self):
        """跑完整图又顺便捡蛋：图算跑完了，哪怕捡蛋时坐骑饿了；补漏只算补漏的那几分钟，不然以后估的时间会多出一大截。"""
        flown = *segments("新芽山谷", "xysg", 3, 5, 600), (1805, "贴地绕山：没扫到的群落传送过去补飞，最多 20 分钟"), (2105, "整图全部跑完，接着去捡蛋")
        eggs = (2110, "新芽山谷：19 个蛋巢有蛋，去捡 19 个，大约 15 分钟"), (2112, "新芽山谷 第 1/19 个蛋")
        head = "跑完了：新芽山谷，用时 55 分钟，3/3 段到了终点，这趟没发现特殊奇波，顺便捡到 7 个蛋"
        for i, last in enumerate((((3300, "整图全部跑完"), *summary(3302, head + "。")),
                                  ((3300, "坐骑食物或饱腹不足，已暂停跑图"), *summary(3302, head + "，捡蛋半路停下了（坐骑饱腹不足）。")))):
            with self.subTest(last[0][1]):
                got = self.read(*flown, *eggs, *last, name=f"20261222_01571{i}")
                self.assertEqual(("done", "", "", True, ("xysg",), "新芽山谷"), (got.ended, got.why, got.route, got.whole, got.regions, got.choice))
                self.assertAlmostEqual(30, got.minutes["xysg"], 1)
                self.assertAlmostEqual(5, got.tail, 1)

    def test_a_trip_for_chests(self):
        """只去捡宝箱的那种。没捡完的那句和捡蛋的开头一样，不能认成捡蛋。"""
        trip = (5, "弗利斯城邦：今天还有 29 处要看，大约 28 分钟"), (6, "弗利斯城邦 第 1/29 处宝箱"), (60, "捡宝箱：第 1/29 处，开了")
        whole = "捡宝箱结束：弗利斯城邦，用时 17 分钟，开了 7 个，10 处今天没有，2 处没看清，碰到 1 只宝箱怪（没理它）。"
        part = "没捡完（中途停止了）：弗利斯城邦，用时 9 分钟，开了 5 个，还有 17 处没看。"
        for i, (head, ended) in enumerate(((whole, "done"), (part, "stopped"), (part.replace("开了 5 个", "开了 0 个"), "stopped"))):
            got = self.read(*trip, *summary(1080, head), name=f"20261222_01580{i}")
            self.assertEqual(("chest", ("fls",), ended, False, "", None), (got.route, got.regions, got.ended, got.whole, got.choice, got.seg), head)
        eggs = self.read(*summary(60, "没捡完（中途停止了）：弗利斯城邦，用时 9 分钟，捡到 1 个（天使的蛋 1），1 个没捡成。"), name="20261222_015900")
        self.assertEqual("eggs", eggs.route)

    def test_a_picking_trip_that_broke_off_without_a_summary(self):
        """只去捡的一趟，软件半路崩了，没写总结：补不出来的话，重开以后就不知道还勾着什么。"""
        daily = [(1, {"daily": ["两图都跑", "run", "chest", "egg"]})]
        for i, (place, route) in enumerate((("处宝箱", "chest"), ("个蛋", "eggs"))):
            got = self.read((6, f"新芽山谷 第 1/20 {place}"), (60, f"新芽山谷 第 2/20 {place}"), flight=daily, name=f"20261222_01580{i}")
            self.assertEqual((route, ("xysg",), "error", False, None, ("两图都跑", "run", "chest", "egg")),
                             (got.route, got.regions, got.ended, got.whole, got.seg, got.daily))
            self.assertIsNone(self.read((6, f"新芽山谷 第 1/20 {place}"), name=f"20261222_01590{i}"), "旧日志照旧")
        got = self.read((6, "弗利斯城邦 第 1/2 处宝箱"), (60, "弗利斯城邦 第 1/2 个蛋"), flight=daily, name="20261222_020000")
        self.assertEqual("eggs", got.route)
        self.assertIsNone(self.read((6, "跑图记录：x"), flight=daily, name="20261222_020100"), "还没开始捡就断了")

    def test_chests_that_cost_something_are_its_own_normal_end(self):
        """宝箱要花东西就不再开，蛋照样捡完，自己收的尾：不是断了。"""
        got = self.read((6, "弗利斯城邦 第 1/29 处宝箱"), *summary(900, "没捡完（有宝箱要花东西才能开）：弗利斯城邦，用时 15 分钟，开了 3 个，1 处没开成，还有 9 处没看，顺便捡到 8 个蛋。"))
        self.assertEqual(("chest", "done", ""), (got.route, got.ended, got.why))

    def test_chests_after_the_whole_map(self):
        """跑完整图接着捡宝箱：图算跑完了，补漏只算补漏的那几分钟。"""
        head = "跑完了：新芽山谷，用时 71 分钟，3/3 段到了终点，这趟没发现特殊奇波，顺便开了 7 个宝箱，顺便捡到 8 个蛋"
        got = self.read(*segments("新芽山谷", "xysg", 3, 5, 600), (2105, "整图全部跑完，接着去捡宝箱"), (2112, "新芽山谷 第 1/20 处宝箱"),
                        (3300, "坐骑食物或饱腹不足，已暂停跑图"), *summary(3302, head + "，捡宝箱半路停下了（坐骑饱腹不足）。"))
        self.assertEqual(("done", "", "", True, ("xysg",)), (got.ended, got.why, got.route, got.whole, got.regions))
        self.assertAlmostEqual(5, got.tail, 1)

    def test_a_trip_for_chests_is_not_the_last_map(self):
        index = RunIndex(self.root)
        index.append(run("20261222_100000", ended="stopped", seg=2, total=3), run("20261222_110000", start="2026-12-22 11:00:00", ended="done", route="chest", whole=False))
        self.assertEqual("20261222_100000", index.last_map().id)

    def test_the_last_run_over_the_map(self):
        """接着跑看的是最近一趟跑图，中间去捡过蛋、去过一个地方的跳过。"""
        index = RunIndex(self.root)
        self.assertIsNone(index.last_map())
        run = lambda id, **more: Run(id=id, day="2026-12-22", start=f"2026-12-22 {id[9:11]}:00:00", end=f"2026-12-22 {id[9:11]}:30:00", **more)
        index.append(run("20261222_100000", ended="stopped", seg=2, total=3), run("20261222_110000", ended="done", route="eggs", whole=False),
                     run("20261222_120000", ended="done", route="goto", whole=False))
        self.assertEqual(("20261222_120000", "20261222_100000"), (index.last().id, index.last_map().id))
        for i, head in enumerate(("跑完了：到了唤雷遗迹传送点（新芽山谷），停在那里。", "没跑完（没能传送过去）：没到唤雷遗迹传送点（新芽山谷）。")):
            self.assertEqual("goto", self.read(*summary(60, head), name=f"20261222_13000{i}").route, "软件关着的时候跑的，从日志里补出来也一样")

    def test_carried_on_from_the_middle_is_no_measure(self):
        got = self.read(*segments("弗利斯城邦", "fls", 5, 3, 300, first=4), (610, "整图全部跑完"))
        self.assertEqual((4, "done", {}), (got.first, got.ended, got.minutes))

    def test_stopped_by_hand(self):
        got = self.read(*segments("新芽山谷", "xysg", 3, 5, 800, first=2),
                        *summary(1300, "没跑完（中途停止了）：新芽山谷，用时 22 分钟，1/2 段到了终点，这趟没发现特殊奇波。"))
        self.assertEqual(("stopped", "", 0, 0, 3, 3, {}), (got.ended, got.why, got.found, got.missed, got.seg, got.total, got.minutes))

    def test_the_real_reason_is_not_the_summary(self):
        """坐骑饿了停下来，总结写的是「跑完了，但有路段没到终点」。"""
        got = self.read((5, "新芽山谷 第 1/3 段：full-xysg-01.json，50 个点"), (700, "坐骑食物或饱腹不足，已暂停跑图"),
                        *summary(702, "跑完了，但有路段没到终点：新芽山谷，用时 12 分钟，0/1 段到了终点，这趟没发现特殊奇波。"))
        self.assertEqual(("help", "hungry", 1), (got.ended, got.why, got.seg))

    def test_everyday_lines_are_not_reasons(self):
        """「被地形困住：传送脱困」「掉线后已重开」天天有，不是停下来的原因。"""
        got = self.read((5, "新芽山谷 第 1/3 段：full-xysg-01.json，50 个点"), (690, "被地形困住：传送脱困，从第 9 个点接着跑"),
                        (695, "游戏掉线了，自动重开游戏，之后从新芽山谷第 1/3 段重新开始（第 1 次）"),
                        *summary(702, "没跑完（中途停止了）：新芽山谷，用时 12 分钟，0/1 段到了终点，这趟没发现特殊奇波。"))
        self.assertEqual(("stopped", "", 1, 1), (got.ended, got.why, got.blocked, got.reopened))

    def test_every_segment_skipped_is_not_finished(self):
        """2026-12-22 09:01 那趟：后台桌面的助手断了，三段一段没飞，5 分钟「跑完」。"""
        got = self.read(*self.skipped(1, 2, 3), (270, "整图已跑到末段，部分点段已跳过"),
                        *summary(276, "跑完了，但有路段没到终点：新芽山谷，用时 5 分钟，0/3 段到了终点，这趟没发现特殊奇波，有 178 个点没飞到。"))
        self.assertEqual(("help", "desk", 178, {}), (got.ended, got.why, got.missed, got.minutes))
        self.assertEqual(1, got.seg)                                     # 接着跑要从头，不能从第 3 段

    @staticmethod
    def skipped(*parts, why="和子会话输入助手的连接断开了"):
        for k in parts:
            yield 5 + 60 * k, f"新芽山谷 第 {k}/3 段：full-xysg-0{k}.json，50 个点"
            yield 60 + 60 * k, f"跳过新芽山谷 第 {k}/3 段：{why}"

    def test_where_to_carry_on_after_several_skipped_parts(self):
        """后面几段没起飞就跳过了，从头一个没飞成的接着。"""
        flown = list(segments("新芽山谷", "xysg", 3, 5, 55))[:2]
        got = self.read(*flown, *self.skipped(2, 3), (270, "整图已跑到末段，部分点段已跳过"),
                        *summary(276, "跑完了，但有路段没到终点：新芽山谷，用时 5 分钟，1/3 段到了终点，这趟没发现特殊奇波，有 120 个点没飞到。"))
        self.assertEqual(("help", 2), (got.ended, got.seg))
        got = self.read(*self.skipped(1, why="未确认传送点面板"), (130, "新芽山谷 第 2/3 段：full-xysg-02.json，50 个点"),
                        *summary(161, "没跑完（中途停止了）：新芽山谷，用时 2 分钟，0/2 段到了终点，这趟没发现特殊奇波，有 51 个点没飞到。"),
                        name="20261222_093600")
        self.assertEqual(("stopped", 2), (got.ended, got.seg))           # 停的时候正飞着第 2 段

    def left_over(self, name, said, *skipped):
        """两张都跑、走到了末段，可有几段一段都没起飞。弗利斯的几段是一个点一个点跳完的，日志里没有「跳过第几段」。"""
        rows = [*segments("新芽山谷", "xysg", 3, 10, 100), *segments("弗利斯城邦", "fls", 3, 400, 100)]
        marks = lambda place: "；".join(f"{place} 第 {k}/3 段（{'未' * ((place, k) in skipped)}到段尾）" for k in (1, 2, 3))
        return read_run(self.log(name, *rows, (710, "整图已跑到末段，部分点段已跳过"), *summary(
            720, said, f"分段记录：{marks('新芽山谷')}", f"分段记录：{marks('弗利斯城邦')}"), tail='{"t": 730}\n'))

    def test_the_end_of_the_second_map_was_never_flown(self):
        got = self.left_over("20261224_010101", "没跑完（弗利斯城邦第 2 段起没跑成，无法确认当前位置）：新芽山谷、弗利斯城邦，用时 12 分钟，4/6 段到了终点，这趟没发现特殊奇波。",
                             ("弗利斯城邦", 2), ("弗利斯城邦", 3))
        self.assertEqual((("xysg", "fls"), 2, 3), (got.regions, got.seg, got.total))
        self.assertNotEqual("done", got.ended)

    def test_the_first_map_was_never_flown(self):
        """倒过来：停在的是新芽山谷第 1 段，弗利斯是飞齐了的。"""
        got = self.left_over("20261224_010101", "没跑完（新芽山谷没跑成）：新芽山谷、弗利斯城邦，用时 12 分钟，3/6 段到了终点，这趟没发现特殊奇波。", *(("新芽山谷", k) for k in (1, 2, 3)))
        self.assertEqual((("fls", "xysg"), 1, 1, 3), (got.regions, got.first, got.seg, got.total))
        self.assertNotEqual("done", got.ended)

    def test_one_segment_skipped_is_finished_but_no_measure(self):
        got = self.read(*segments("新芽山谷", "xysg", 3, 5, 800), (2404, "整图已跑到末段，部分点段已跳过"),
                        *summary(2406, "跑完了，但有路段没到终点：新芽山谷，用时 40 分钟，2/3 段到了终点，发现特殊奇波 4 只，有 40 个点没飞到。",
                                 "分段记录：新芽山谷 第 1/3 段（到段尾）；新芽山谷 第 2/3 段（未到段尾）；新芽山谷 第 3/3 段（到段尾）"))
        self.assertEqual(("done", 4, 40, {}), (got.ended, got.found, got.missed, got.minutes))

    def test_killed_half_way(self):
        """软件被关掉：没有总结，最后半行没写完。"""
        got = self.read((5, "新芽山谷 第 1/3 段：full-xysg-01.json，50 个点"), (300, "发现特殊奇波 @ (1, 2)，已记录"), (400, "视觉测高 80，估算 90 米"),
                        tail='{"t": 401.2, "eve')
        self.assertEqual(("error", "", 1, 3, None, 1), (got.ended, got.why, got.seg, got.total, got.missed, got.found))
        self.assertEqual("2026-12-22 02:03:58", got.end)

    def test_never_got_going_is_not_a_run(self):
        self.assertIsNone(self.read((0, "跑图记录：x"), (3, "跑图停止：未确认骑乘轮盘，请检查界面和分辨率")))
        self.assertIsNone(read_run(self.root / "没有"))

    def test_my_own_route_has_no_segments(self):
        got = self.read((8, "我的路线 第 1 圈：起飞"), (300, "x"), *summary(301, "跑完了：弗利斯城邦，用时 5 分钟，1/1 段到了终点，发现特殊奇波 1 只。", "## 弗利斯城邦"))
        self.assertEqual(("done", "", ("fls",), None, None, {}), (got.ended, got.choice, got.regions, got.seg, got.total, got.minutes))


    def test_a_line_of_my_own_cannot_be_carried_on(self):
        """画的线、录的路线也有段号，可那不是整图的第几段，不能当成「上次停在第几段」。"""
        self.assertTrue(self.read((5, "新芽山谷 第 2/3 段：full-xysg-02.json，50 个点"), (60, "x")).whole)
        self.assertFalse(self.read((5, "新芽山谷 第 2/3 段：02.json，50 个点"), (60, "x"), name="20261222_020000").whole)

    def test_a_run_of_the_old_version_is_not_carried_on(self):
        """1.0.8 停在第 2 段，共 3 段；升级以后一张图分成 9 段。照着段号接，前面那几段就没人飞了。"""
        events = [row for row in segments("新芽山谷", "xysg", 3, 10, 60) if "第 3" not in row[1]]
        for name, old, seg in (("20261220_100000", True, None), ("20261221_100000", False, 2)):
            one = read_run(self.log(name, *events, old=old))
            self.assertEqual((seg, 3, ("xysg",)), (one.seg, one.total, one.regions))


class FillTests(Folder):
    def setUp(self):
        super().setUp()
        self.log("20261220_010101", *segments("新芽山谷", "xysg", 3, 5, 700), (2110, "整图全部跑完"))
        self.log("20261221_020202", (0, "跑图停止：自动定位失败：请重试"))
        self.log("20261221_030303", (5, "弗利斯城邦 第 1/5 段：full-fls-01.json，40 个点"), (60, "x"))
        (self.root / "别的文件夹").mkdir()

    def fill(self, index, now=None):
        with patch.object(run_index.time, "time", lambda: now or 4e9):
            return index.fill()

    def test_old_runs_come_back_once(self):
        index = RunIndex(self.root)
        self.assertEqual(2, self.fill(index))
        self.assertEqual(["20261221_030303", "20261220_010101"], [r.id for r in index.recent(9)])
        self.assertEqual((35, True), index.typical(("xysg",)))
        again = RunIndex(self.root)
        self.assertEqual(index.recent(9), again.recent(9))
        self.assertEqual(0, self.fill(again))

    def test_minutes_left_out_are_put_back(self):
        """以前飞齐了、却没记下用了多久的那几趟，从日志补。补不出来的、记着的、从半路开始的都不动，别的栏目一样不改。"""
        index = RunIndex(self.root)
        gap = run("20261220_010101", start="2026-12-20 01:01:01", minutes={}, tail=0., found=7, who="me")
        index.append(gap, run("20261221_020202", start="2026-12-21 02:02:02", minutes={}), run("20261221_030303", start="2026-12-21 03:03:03", first=3, minutes={}),
                     run("20261222_040404", start="2026-12-22 04:04:04"))
        with patch.object(run_index, "read_run", wraps=read_run) as read:
            self.assertEqual(1, self.fill(index))
        self.assertEqual({"20261220_010101", "20261221_020202"}, {c.args[0].name for c in read.call_args_list})
        self.assertEqual(replace(gap, minutes={"xysg": 35.0}), next(one for one in RunIndex(self.root)._newest if one.id == gap.id))
        self.assertEqual(0, self.fill(index))

    def test_only_the_last_few_are_put_back(self):
        index = RunIndex(self.root)
        index.append(*(run(f"202612{day:02d}_050505", start=f"2026-12-{day:02d} 05:05:05", minutes={}) for day in range(1, 29)))
        with patch.object(run_index, "read_run", return_value=None) as read:
            self.fill(index)
        self.assertEqual([f"202612{day:02d}_050505" for day in range(28, 28 - run_index.PUT_BACK, -1)], [c.args[0].name for c in read.call_args_list])

    def test_ran_before_is_known_at_once(self):
        """老用户第一次打开新界面，旧趟还在后台补，不能先当他是第一次用。"""
        self.assertTrue(RunIndex(self.root).ran_before)
        with TemporaryDirectory() as empty:
            index = RunIndex(empty)
            self.assertFalse(index.ran_before)
            index.append(run())
            self.assertTrue(index.ran_before)

    def test_only_newer_folders_are_read_again(self):
        """软件上次没走到收尾（崩了、断电），下次打开补上那一趟；老的不再翻。"""
        index = RunIndex(self.root)
        index.append(run("20261221_020000", start="2026-12-21 02:00:00"))
        with patch.object(run_index, "read_run", wraps=read_run) as read:
            self.assertEqual(1, self.fill(index))
        self.assertEqual(["20261221_020202", "20261221_030303"], [c.args[0].name for c in read.call_args_list])

    def test_the_run_still_flying_is_left_alone(self):
        written = (self.root / "20261221_030303" / "log.jsonl").stat().st_mtime
        index = RunIndex(self.root)
        self.assertEqual(1, self.fill(index, written + 30))
        self.assertEqual("20261220_010101", index.last().id)

    def test_folder_of_a_run(self):
        index = RunIndex(self.root)
        self.assertEqual("20261221_030303", index.folder_since(datetime(2026, 12, 21, 2, 59, 59, tzinfo=BEIJING)))
        self.assertEqual("", index.folder_since(datetime(2026, 12, 21, 4, 0, tzinfo=BEIJING)))


class HeadTests(unittest.TestCase):
    def test_numbers_in_the_summary(self):
        self.assertEqual((2, 3, 4, 40), run_index.head_numbers("跑完了，但有路段没到终点：新芽山谷，用时 45 分钟，2/3 段到了终点，发现特殊奇波 4 只，有 40 个点没飞到。"))
        self.assertEqual((0, 1, 0, 0), run_index.head_numbers("没跑完（中途停止了）：新芽山谷、弗利斯城邦，用时 1 分钟，0/1 段到了终点，这趟没发现特殊奇波。"))
        self.assertIsNone(run_index.head_numbers("整图全部跑完"))

    def test_the_real_writer_still_writes_it_this_way(self):
        """总结那句是 run_summary.py 写的，它改了写法这里要跟着改。"""
        from src.kibo.run_summary import RunSummary
        clock = [0.]
        summary = RunSummary(lambda: clock[0])
        result = summary.maps["xysg"]
        result.segments.update({"新芽山谷 第 1/3 段": "到段尾", "新芽山谷 第 2/3 段": "未到段尾"})
        result.sightings["a"] = (1, 2, "x")
        summary.gap("xysg", "新芽山谷 第 2/3 段", 7, None, "跳过")
        clock[0] = 600.
        names = {"xysg": "新芽山谷"}
        self.assertEqual((1, 2, 1, 1), run_index.head_numbers(summary.headline(names)))
        self.assertEqual(("stopped", ""), run_index.ending([summary.headline(names, "中途停止了")]))
        result.segments["新芽山谷 第 2/3 段"] = "到段尾"
        self.assertEqual(("done", ""), run_index.ending([summary.headline(names)]))

    def test_the_real_writer_when_one_of_two_maps_never_took_off(self):
        """任务也走到了末段，前一张飞齐了。总结里写着后一张没跑成：不能归到「跑完了」。"""
        from src.kibo.run_summary import RunSummary
        summary = RunSummary(lambda: 0.)
        summary.planned = "xysg", "fls"
        summary.maps["xysg"].segments["新芽山谷 第 1/1 段"] = "到段尾"
        summary.maps["fls"].segments["弗利斯城邦 第 1/2 段"] = "未到段尾"
        summary.maps["fls"].why = "取不到游戏画面"
        line = summary.headline({"xysg": "新芽山谷", "fls": "弗利斯城邦"})
        self.assertEqual((1, 2, 0, 0), run_index.head_numbers(line))
        for last in (True, False):
            self.assertEqual(("help", "other"), run_index.ending([line, "整图已跑到末段，部分点段已跳过"], reached=1, last_reached=last))

    def test_the_real_writer_says_from_which_part_on(self):
        """总结里写着哪张图从第几段起没飞成，记账、接着跑都照它。"""
        from src.kibo.run_summary import RunSummary
        summary, names = RunSummary(lambda: 0.), {"xysg": "新芽山谷", "fls": "弗利斯城邦"}
        summary.planned = "xysg", "fls"
        for region in names:
            for k in (1, 2, 3):
                summary.maps[region].segments[f"{names[region]} 第 {k}/3 段"] = "到段尾"
        self.assertEqual({}, run_index.left_behind(summary.headline(names)))
        summary.maps["fls"].segments["弗利斯城邦 第 3/3 段"] = summary.maps["fls"].segments["弗利斯城邦 第 2/3 段"] = "未到段尾"
        line = summary.headline(names)
        self.assertEqual({"fls": 2}, run_index.left_behind(line))
        self.assertEqual(("help", "other"), run_index.ending([line, "整图已跑到末段，部分点段已跳过"], reached=4, last_reached=True))
        summary.maps["xysg"].segments = {"新芽山谷 第 1/3 段": "未到段尾"}
        summary.maps["xysg"].why = "认不出位置"
        self.assertEqual({"xysg": 1, "fls": 2}, run_index.left_behind(summary.headline(names)))
        for text in ("没跑完（连续五次传送失败）：新芽山谷，弗利斯城邦没跑", "没跑完（中途停止了）：", "整图全部跑完", ""):
            self.assertEqual({}, run_index.left_behind(text))

    def test_the_real_writer_on_an_egg_run(self):
        from types import SimpleNamespace
        from src.kibo.run_summary import RunSummary
        summary, nest = RunSummary(lambda: 0.), SimpleNamespace(id="a", x=1, y=2)
        summary.eggs.extend([("fls", nest, "天使的蛋", ""), ("fls", nest, "", "上面有东西挡着")])
        names = {"fls": "弗利斯城邦"}
        done, halted, hungry = (summary.headline(names, why) for why in ("", "中途停止了", "坐骑饿了"))
        self.assertTrue(all(text.startswith(run_index.EGG_SUMMARY) for text in (done, halted, hungry)), (done, halted))
        self.assertEqual(("done", ""), run_index.ending([done]))
        self.assertEqual(("stopped", ""), run_index.ending([halted]))
        self.assertEqual(("help", "hungry"), run_index.ending([hungry, "坐骑食物或饱腹不足，已暂停跑图"]))


class EndingTests(unittest.TestCase):
    """停下来以前说过的话，从新到旧。"""

    def ending(self, *lines, **more):
        return run_index.ending(lines, **more)

    def test_reason_beats_the_summary(self):
        self.assertEqual(("help", "hungry"), self.ending("跑完了，但有路段没到终点：新芽山谷，用时 9 分钟，0/1 段到了终点，这趟没发现特殊奇波。",
                                                         "坐骑食物或饱腹不足，已暂停跑图", "坐骑食物或饱腹不足，已暂停"))

    def test_eggs_that_could_not_be_fetched_are_not_trouble(self):
        """捡完一遍，路上说过的「被挡住」「饿了」都是过去的事，不能当成现在要人帮忙。"""
        self.assertEqual(("done", ""), self.ending("捡蛋结束：弗利斯城邦，用时 18 分钟，捡到 19 个（天使的蛋 19），2 个没捡成。", "坐骑食物或饱腹不足，已暂停"))

    def test_newest_reason_wins(self):
        for why in ("后台桌面的输入助手断了一下", "游戏不在后台桌面的最前面了，已经停手", "坐骑饱腹不足，请先喂一下坐骑"):
            self.assertEqual(("done", ""), self.ending("跑完了，但有路段没到终点：新芽山谷，用时 9 分钟，2/3 段到了终点，这趟没发现特殊奇波。", f"抓奇波：有一只特殊奇波没抓成，留给你：{why}。",
                                                       "整图已跑到末段，部分点段已跳过", reached=2, last_reached=False), "没抓成那一只的缘故，不是停下来的缘故")
        self.assertEqual(("help", "keys"), self.ending("持续前进但未确认位移，已停止继续输入。松键未确认（OSError），请检查游戏。", "整图全部跑完"))
        self.assertEqual(("done", ""), self.ending("整图全部跑完", "游戏掉线了，自动重开游戏，之后从新芽山谷第 2/3 段重新开始（第 1 次）"))

    def test_a_reopened_game_is_no_longer_the_reason(self):
        lines = "游戏已重开，从新芽山谷第 2/3 段接着跑", "游戏掉线了，正在重开游戏"
        self.assertEqual(("help", "other"), self.ending(*lines))
        self.assertEqual(("help", "dropped"), self.ending("自动重开游戏没成功：超时。请手动把游戏开到大世界后再开始", *lines))

    def test_reached_the_end_but_the_last_part_failed(self):
        lines = "整图已跑到末段，部分点段已跳过", "游戏掉线了。本趟已自动重开 2 次，不再重试，请检查网络或游戏后再开始"
        self.assertEqual(("done", ""), self.ending(*lines, reached=2, last_reached=True))
        self.assertEqual(("help", "dropped"), self.ending(*lines, reached=2, last_reached=False))
        self.assertEqual(("done", ""), self.ending(lines[0], reached=2, last_reached=False))
        self.assertEqual(("help", "other"), self.ending(lines[0], reached=0, last_reached=False))

    def test_nothing_to_go_by(self):
        self.assertEqual(("help", "other"), self.ending())

    def test_waiting_for_the_user_at_the_start_is_not_the_reason(self):
        """开头等他看完剧情那句，后来都过去了；真是因为剧情停的，停下时会再说一遍。"""
        from src.kibo.game_launcher import ASKS
        for note in ASKS:
            self.assertEqual(("done", ""), self.ending("整图全部跑完", note))
            self.assertEqual(("help", "other"), self.ending(note))
            self.assertEqual(("help", "popup"), self.ending("游戏准备暂停：游戏像是还在放剧情。请看完这段剧情，再点继续。", note))


class RowTests(unittest.TestCase):
    @staticmethod
    def row(one=None):
        """写进文件再读出来的样子。"""
        return json.loads(json.dumps((one or run()).row()))

    def test_there_and_back(self):
        for one in (run(), run(seg=None, total=None, missed=None, found=None, height=(), minutes={}, tail=None, choice="")):
            self.assertEqual(one, Run.of(self.row(one)))

    def test_wrong_kinds_are_refused(self):
        for bad in (dict(id=3), dict(seg="2"), dict(regions="xysg"), dict(ended=1), dict(height=[1, "x"]), dict(minutes=[3]), dict(start="昨天")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Run.of({**self.row(), **bad})

    def test_runs_written_before_lines_could_be_flown(self):
        row = self.row()
        del row["whole"]
        self.assertTrue(Run.of(row).whole)

    def test_words_from_a_newer_version_are_ignored(self):
        self.assertEqual(run(), Run.of({**self.row(), "天气": "晴"}))

    def test_replace_keeps_working(self):
        self.assertEqual(9, replace(run(), found=9).found)


class FlownTests(Folder):
    """今天这张图飞齐了没有，没齐的下一次从第几段起。几趟拼起来看。"""
    DAY = "2026-12-22"

    def flown(self, *runs, region="xysg", day=DAY):
        index = RunIndex(self.enterContext(TemporaryDirectory()))
        index.append(*(run(f"{n:02d}", **{**dict(day=self.DAY, start=f"2026-12-22 {n + 5:02d}:00:00", minutes={}, total=9), **more}) for n, more in enumerate(runs)))
        return index.flown(region, day)

    def test_nothing_flown(self):
        self.assertEqual(Flown(False, 1), self.flown())

    def test_one_go(self):
        self.assertEqual(Flown(True, 1), self.flown(dict(first=1, seg=9)))

    def test_stopped_then_carried_on(self):
        stopped = dict(first=1, seg=5, ended="stopped")
        self.assertEqual(Flown(False, 5), self.flown(stopped))
        self.assertTrue(self.flown(stopped, dict(first=5, seg=9)).done)
        self.assertTrue(self.flown(stopped, dict(first=3, seg=9)).done)
        self.assertEqual(Flown(False, 5), self.flown(stopped, dict(first=6, seg=9)), "第 5 段没飞过")

    def test_the_later_one_may_stop_sooner(self):
        self.assertEqual(Flown(False, 5), self.flown(dict(first=1, seg=5, ended="stopped"), dict(first=1, seg=2, ended="help", why="hungry")))
        self.assertEqual(Flown(False, 7), self.flown(dict(first=1, seg=5, ended="error"), dict(first=5, seg=7, ended="stopped")))

    def test_two_maps_in_one_go(self):
        both = dict(regions=("xysg", "fls"), choice="两图都跑", first=5, seg=11, total=11)
        self.assertTrue(self.flown(both, region="fls").done)
        self.assertEqual(Flown(False, 1), self.flown(both), "新芽前四段没飞")
        self.assertTrue(self.flown(dict(first=1, seg=5, ended="stopped"), both).done)
        halfway = {**both, "first": 1, "seg": 3, "ended": "stopped"}
        self.assertTrue(self.flown(halfway).done)
        self.assertEqual(Flown(False, 3), self.flown(halfway, region="fls"))

    def test_before_four_does_not_count(self):
        self.assertEqual(Flown(False, 1), self.flown(dict(day="2026-12-21", start="2026-12-22 03:50:00", end="2026-12-22 04:10:00", seg=5, ended="stopped")))

    def test_other_accounts_and_other_trips_do_not_count(self):
        for more in (dict(route="eggs"), dict(route="goto"), dict(whole=False), dict(seg=None, ended="stopped")):
            with self.subTest(more):
                self.assertEqual(Flown(False, 1), self.flown(more))
        index = RunIndex(self.root)
        with patch.object(index._account, "owns", lambda who, start: who == "我"):
            index.append(run("别人的", day=self.DAY, who="别人"))
            self.assertFalse(index.flown("xysg", self.DAY).done)
            index.append(run("我的", day=self.DAY, who="我"))
            self.assertTrue(index.flown("xysg", self.DAY).done)

    def test_another_set_of_routes_is_not_pieced_together(self):
        """早上旧版分 3 段，更新以后分 9 段：第 2 段不是同一个地方。"""
        self.assertEqual(Flown(False, 1), self.flown(dict(first=1, seg=3, total=3, ended="stopped"), dict(first=3, seg=5, ended="stopped")))
        self.assertEqual(Flown(False, 4), self.flown(dict(first=1, seg=3, total=3, ended="stopped"), dict(first=1, seg=4, ended="stopped")))
        self.assertTrue(self.flown(dict(first=1, seg=3, total=3), dict(first=1, seg=4, ended="stopped")).done, "旧版一口气飞完的，也是飞完了")


class DailyTests(Folder):
    WANT = ("两图都跑", "run", "chest", "egg")

    def test_sparse_fields_and_the_last_valid_time_do_not_require_all_lines(self):
        class LongLog(bytes):
            def splitlines(self, *args, **kwargs):
                raise AssertionError("不能一次拆出整趟的每一行")

        for ending in (b"\r\n", b"\n", b"\r"):
            data = LongLog(ending.join((
                b'{"t":1,"event":"first","other":"event"}',
                b'{"daily":false}', b'{"event":', b'{"daily":["run","egg"]}',
                *(b'{"t":2,"located_fix":true}' for _ in range(1000)),
                b'{"event":"last","t":3}', b'{"t":4.75}', b'', b'{}', b'{"t":5',
            )))
            self.assertEqual(([(1., "first"), (3., "last")], 4.75), run_index._events(data))
            self.assertEqual(("run", "egg"), run_index._daily(data))
        self.assertEqual(([], 0.), run_index._events(b""))
        self.assertEqual(([(3., "ok")], 3.), run_index._events(b'{"t":3,"event":"ok"}'))

    def test_kept_in_the_index(self):
        index = RunIndex(self.root)
        index.append(run(daily=self.WANT), run("20261222_020000"))
        again = RunIndex(self.root)
        self.assertEqual([(), self.WANT], [one.daily for one in again.recent(2)])

    def test_old_lines_have_none(self):
        row = {key: value for key, value in json.loads(json.dumps(run().row())).items() if key != "daily"}
        self.assertEqual((), Run.of(row).daily)
        with self.assertRaises(ValueError):
            Run.of({**row, "daily": [1]})

    def test_from_the_log(self):
        folder = self.log("20261222_060000", *segments("新芽山谷", "xysg", 3, 10, 100), *summary(320, "跑完了：新芽山谷，用时 5 分钟，3/3 段到了终点，这趟没发现特殊奇波"),
                          flight=[(1, dict(daily=list(self.WANT)))])
        self.assertEqual(self.WANT, read_run(folder).daily)
        plain = self.log("20261222_070000", *segments("新芽山谷", "xysg", 3, 10, 100))
        self.assertEqual((), read_run(plain).daily)
        odd = self.log("20261222_080000", *segments("新芽山谷", "xysg", 3, 10, 100), flight=[(1, dict(daily="坏的"))])
        self.assertEqual((), read_run(odd).daily)


if __name__ == "__main__":
    unittest.main()
