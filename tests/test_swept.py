"""扫过的地方（src/kibo/swept.py、tools/swept_report.py）。用小块假地形和假记录，不需要本机数据包；要真数据包的在没有时跳过。"""
import contextlib
import io
import json
import math
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.kibo import game_data, scan_range, swept
from src.kibo.coverage import Coverage
from src.kibo.game_data import NODATA, UNIT_M, WATER, Grid, RegionData
from src.kibo.run_recorder import RunRecorder
from src.kibo.swept import CELL_M, MAYBE, MISSED, NONE, SURE, Book, Cells, Rule, Spots, Tracker

DAY = "2026-12-22"


def land(height=lambda x, z: 100., side=400, water=None, hole=None):
    """side 米见方的假地形，中心在世界 (0, 0)，x 往东、z 往北。height 给地面高；water、hole 圈出水面和没有数据的地方。"""
    c = np.arange(side) - side / 2 + .5
    zz, xx = np.meshgrid(c, c, indexing="ij")
    values = np.round(np.broadcast_to(height(xx, zz), xx.shape) / UNIT_M).astype(np.int16)
    flags = np.zeros(xx.shape, np.uint8)
    if water is not None:
        flags[water(xx, zz)] = WATER
    if hole is not None:
        values[hole(xx, zz)] = NODATA
    grid = Grid(-side / 2, -side / 2, 1., values)
    return RegionData("xysg", "1", (0., 0.), float(side), grid, grid, flags, None, None)


def px(data, east, north):
    """世界坐标（米）→ 底图像素。"""
    return data.pixel(east, north)


def book_on(data, points=(), rule=None, outline=None):
    """points: [(编号, 东, 北)]，世界米。"""
    cells = Cells.build("xysg", data, outline)
    rows = [(name, "某只", *px(data, east, north)) for name, east, north in points]
    return Book("xysg", DAY, cells, Spots.build(cells, rows), rule)


def state_at(book, data, east, north):
    x, y = px(data, east, north)
    return int(book.state[int(y * data.scale // CELL_M), int(x * data.scale // CELL_M)])


def stay(book, data, east, north, seconds=2., z=130., sigma=1., start=0., step=.5):
    """在一个地方待着，每 step 秒喂一拍；返回下一拍的时刻。"""
    x, y = px(data, east, north)
    t = start
    while t <= start + seconds + 1e-9:
        book.observe(t, x, y, z=z, sigma=sigma)
        t += step
    return t


class RuleTests(unittest.TestCase):
    def test_ball_counts_height(self):
        rule = Rule()
        self.assertTrue(rule.holds(99., 0.))
        self.assertTrue(rule.holds(60., 79.))
        self.assertFalse(rule.holds(80., 70.))       # 水平、高差都不到 100，三维距离 106
        self.assertFalse(rule.holds(101., 0.))

    def test_slack_shrinks_every_way(self):
        self.assertFalse(Rule().holds(97., 0., 4.))
        self.assertTrue(Rule().holds(95., 0., 4.))

    def test_load_rule_from_the_plan(self):
        """PLAN.md 写的另一种判据：水平不超过 70 米、高差不超过 100 米。"""
        rule = Rule(ball=math.inf, flat=70., tall=100.)
        self.assertTrue(rule.holds(69., 99.))
        self.assertFalse(rule.holds(71., 0.))
        self.assertFalse(rule.holds(10., 101.))


class StateTests(unittest.TestCase):
    def test_real_height_confirms_only_well_inside(self):
        data = land()
        book = book_on(data)
        stay(book, data, 0, 0)                       # 离地 30 米
        self.assertEqual(SURE, state_at(book, data, 4, 4))
        self.assertEqual(SURE, state_at(book, data, 60, 4))
        self.assertEqual(MAYBE, state_at(book, data, 92, 4))   # 在球里，但留了余量不敢确认
        self.assertEqual(MISSED, state_at(book, data, 108, 4))

    def test_height_difference_is_real(self):
        """谷底比脚下低 100 米：水平只有 60 米也扫不到。按平地算会错当成扫到。"""
        data = land(lambda x, z: np.where(x < 40, 100., 0.))
        book = book_on(data)
        stay(book, data, 0, 0)
        self.assertEqual(SURE, state_at(book, data, 20, 4))
        self.assertEqual(MISSED, state_at(book, data, 60, 4))

    def test_one_moment_is_not_enough(self):
        data = land()
        book = book_on(data)
        x, y = px(data, 0, 0)
        for t in (0., .5, 1.):
            book.observe(t, x, y, z=130., sigma=1.)
        self.assertEqual(MISSED, state_at(book, data, 4, 4))
        book.observe(1.5, x, y, z=130., sigma=1.)
        self.assertEqual(SURE, state_at(book, data, 4, 4))

    def test_unknown_height_only_maybe(self):
        data = land()
        for given in (dict(agl=30.), dict(), dict(z=130., sigma=None), dict(z=130., sigma=math.inf)):
            with self.subTest(given=given):
                book = book_on(data)
                x, y = px(data, 0, 0)
                for t in np.arange(0, 3, .5):
                    book.observe(t, x, y, **given)
                self.assertEqual(MAYBE, state_at(book, data, 4, 4))
                self.assertFalse((book.state == SURE).any())

    def test_big_error_only_maybe(self):
        data = land()
        book = book_on(data)
        stay(book, data, 0, 0, sigma=40.)
        self.assertEqual(MAYBE, state_at(book, data, 4, 4))
        self.assertFalse((book.state == SURE).any())

    def test_ground_missing_is_its_own_state(self):
        data = land(hole=lambda x, z: x > 40)
        book = book_on(data)
        stay(book, data, 0, 0)
        self.assertEqual(NONE, state_at(book, data, 60, 4))
        self.assertEqual(SURE, state_at(book, data, 4, 4))

    def test_without_package_everything_is_maybe(self):
        cells = Cells.build("xysg", None)
        book = Book("xysg", DAY, cells, Spots.build(cells, [("a", "某只", 4096., 4096.)]))
        for t in np.arange(0, 3, .5):
            book.observe(t, 4096., 4096., z=130., sigma=1.)
        self.assertEqual({MISSED, MAYBE}, set(np.unique(book.state)))
        self.assertIn("算不出", "\n".join(swept.report(book)))
        self.assertEqual(MAYBE, book.seen[0])


class BreakTests(unittest.TestCase):
    def setUp(self):
        self.data = land()
        self.x, self.y = px(self.data, 0, 0)

    def run_ticks(self, ticks):
        book = book_on(self.data, [("a", 0, 0)])
        for t, x in ticks:
            if x is None:
                book.lose(t)
            else:
                book.observe(t, x, self.y, z=130., sigma=1.)
        return int(book.seen[0])

    def test_lost_fix_restarts_the_wait(self):
        x = self.x
        self.assertEqual(MAYBE, self.run_ticks([(0, x), (.5, x), (1, x), (1.2, None), (1.5, x), (2, x), (2.5, x)]))
        self.assertEqual(SURE, self.run_ticks([(0, x), (.5, None), (1, x), (1.5, x), (2, x), (2.5, x)]))

    def test_long_gap_restarts_the_wait(self):
        x = self.x
        self.assertEqual(MAYBE, self.run_ticks([(0, x), (1, x), (3, x), (4, x)]))
        self.assertEqual(SURE, self.run_ticks([(0, x), (1, x), (1.5, x)]))

    def test_teleport_never_bridges(self):
        """登记点在中间，断开前后都在范围里：慢慢飞过去的算「可能」，一下跳过去的不算。"""
        def across(half):
            west, east = (px(self.data, side * half, 0)[0] for side in (-1, 1))
            return self.run_ticks([(0, west), (.5, west), (3, east), (3.5, east)])
        self.assertEqual(MAYBE, across(20))          # 2.5 秒走 40 米
        self.assertEqual(MISSED, across(80))         # 2.5 秒走 160 米：是传送

    def test_too_long_to_bridge(self):
        self.assertEqual(MISSED, self.run_ticks([(0, self.x), (.5, self.x), (9, self.x), (9.5, self.x)]))


class SpotTests(unittest.TestCase):
    def test_same_answer_as_coverage(self):
        """登记点用和 coverage.observe_exact 一样的判据：同样的飞法，确认的点一个不差。"""
        rng = np.random.default_rng(3)
        data = land(lambda x, z: 60 + 40 * np.sin(x / 40) + 25 * np.cos(z / 55))
        points = [(str(i), *rng.uniform(-190, 190, 2)) for i in range(150)]
        book = book_on(data, points)
        ledger = Coverage([SimpleNamespace(id=n, x=px(data, e, m)[0], y=px(data, e, m)[1]) for n, e, m in points])
        x, y = px(data, -190, -150)
        for i in range(400):
            t = i * .6 + (3. if i > 200 else 0.)          # 中间断过一次
            x, y = x + rng.uniform(5, 45), y + rng.uniform(-60, 60)
            x, y = min(x, px(data, 195, 0)[0]), float(np.clip(y, 0, 8191))
            ground = data.surface.at(*data.world(x, y))
            z, sigma = (ground or 60) + rng.uniform(8, 80), rng.uniform(.5, 12)
            book.observe(t, x, y, z=z, sigma=sigma)
            ledger.observe_exact(t, (x, y), data.scale, z, sigma, max(0., z - (ground or z)),
                                 lambda a, b: data.surface.at(*data.world(a, b)))
        mine = {book.spots.ids[i] for i in np.nonzero(book.seen == SURE)[0]}
        self.assertGreater(len(mine), 20)
        self.assertEqual(ledger.scanned, mine)


    def test_a_kibo_in_a_cave_is_measured_from_where_it_stands(self):
        """官方资料写明每只奇波脚下多高：洞里那只在地面下 90 米，从正上方飞过也看不到；树上那只比地面高 60 米，离远一点也看得到。"""
        data = land()
        cells = Cells.build("xysg", data)
        rows = [("地面", 0, 0, None), ("洞里", 0, 0, 10.), ("树上", 90, 0, 160.), ("远处地面", 90, 0, 100.)]
        book = Book("xysg", DAY, cells, Spots.build(cells, [(name, "某只", *px(data, e, m), z) for name, e, m, z in rows]))
        stay(book, data, 0, 0, z=165., sigma=0.)
        self.assertEqual({"地面": SURE, "洞里": MISSED, "树上": SURE, "远处地面": MISSED}, dict(zip(book.spots.ids, book.seen.tolist())))

    def test_official_places_come_first(self):
        """记哪些地方和补漏、排路线是同一批（snap.places），高度用它给的。"""
        data = land()
        x, y = px(data, 0, 0)
        with (patch.object(swept, "cells_for", lambda region: Cells.build("xysg", data)),
              patch.object(swept.snap, "places", return_value=(swept.snap.Stand("kiboHabitat.7~0", "团团兽", x, y, 12.), swept.snap.Stand("kiboHabitat.8~0", "方方兽", x, y)))):
            spots = swept.spots_for.__wrapped__("xysg")
        self.assertEqual((("kiboHabitat.7~0", "kiboHabitat.8~0"), ("团团兽", "方方兽")), (spots.ids, spots.names))
        self.assertEqual([12., 100.], spots.base.tolist())


class LogTests(unittest.TestCase):
    """跑图记录：一行一行地喂，和事后整份重建，结果要一样。"""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = land(lambda x, z: 80 + 30 * np.sin(x / 50))
        cells = Cells.build("xysg", self.data)
        spots = Spots.build(cells, [(str(i), "某只", *px(self.data, e, m))
                                    for i, (e, m) in enumerate([(0, 0), (100, 20), (-100, -60), (180, 180)])])
        self.enterContext(patch.object(swept, "cells_for", lambda region: cells))
        self.enterContext(patch.object(swept, "spots_for", lambda region: spots))

    def test_rows_take_one_snapshot_without_splitting_it_all_up(self):
        class LongLog(bytes):
            def split(self, *args, **kwargs):
                raise AssertionError("整晚的记录不能一次拆成许多份")

        data = LongLog(b'{"located_fix":true}\r\n{"ground_bound":bad}\n{"t":3}\n'
                       b'{"extra":1}\n{"ground_bound":2}\n{"located_fix":false}')
        with patch.object(Path, "read_bytes", return_value=data) as read:
            rows = swept.rows(self.folder / "log.jsonl", more=b'"extra"')
            self.assertEqual({"located_fix": True}, next(rows))
            read.return_value = b'{"located_fix":false}\n'
            self.assertEqual([{"extra": 1}, {"ground_bound": 2}], list(rows))
            read.assert_called_once()

    def rows(self, seconds=60, begin=0.):
        out, x = [], -150.
        for i in range(int(seconds / .5)):
            t = round(begin + i * .5, 2)
            x += 5
            mx, my = px(self.data, x if x < 180 else 180, 20 * math.sin(i / 9))
            row = {"t": t, "type": "flight", "region": "xysg", "located_fix": i % 37 != 0, "x": mx, "y": my,
                   "exact_z": 130.5 if i % 11 else None, "exact_sigma": 2.5, "floor_agl_m": 25. if i % 3 else None,
                   "replay_visual_height": None, "height_integral": 5., "space": False, "ctrl": False}
            out.append(row)
            if i % 7 == 0:      # 按升降键时会把上一拍原样再写一行，不能当成又待了一会儿
                out.append(dict(row, t=t + .2, space=True))
            if i % 9 == 0:
                out.append({"t": t, "event": "别的日志"})
        return out

    def write(self, name, rows, tail=""):
        run = self.folder / "runs" / name
        run.mkdir(parents=True)
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        (run / "log.jsonl").write_text(text + tail, encoding="utf-8")
        return run

    def test_live_equals_rebuild(self):
        run = self.write("20261222_103841", self.rows(), tail='{"t": 99, "type": "fli')  # 最后一行还没写完
        tracker = Tracker("20261222_103841", root=self.folder / "swept")
        with (run / "log.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                if line.endswith("\n"):
                    tracker.feed(json.loads(line))
        live = tracker.books[DAY, "xysg"]
        again = swept.rebuild_run(run)[DAY, "xysg"]
        self.assertTrue((live.state == SURE).any())
        self.assertTrue((live.state == MAYBE).any())
        np.testing.assert_array_equal(live.state, again.state)
        np.testing.assert_array_equal(live.seen, again.seen)
        self.assertEqual(live.runs, again.runs)

    def test_live_numbers_may_be_numpy(self):
        """边飞边喂的坐标可能是 numpy 的小数，写进文件再读回来是普通小数：两边要当成一样的。"""
        row = {"t": np.float64(1.), "type": "flight", "region": "xysg", "located_fix": True, "x": np.float64(4000.), "y": np.float32(4000.),
               "exact_z": np.float64(120.), "exact_sigma": 1, "space": False, "ctrl": False}
        self.assertEqual((1., "xysg", (4000., 4000.), 120., 1., None), swept.reading(row))
        self.assertIsNone(swept.reading(dict(row, x=True))[2])

    def test_copied_rows_do_not_count_as_waiting(self):
        x, y = px(self.data, 0, 0)
        row = {"t": 0., "type": "flight", "region": "xysg", "located_fix": True, "x": x, "y": y, "exact_z": 110., "exact_sigma": 1.,
               "height_integral": 5., "space": False, "ctrl": False}
        run = self.write("20261222_110000", [row, dict(row, t=.1, ctrl=True), dict(row, t=1.6, ctrl=True), dict(row, t=1.7, space=True)])
        self.assertEqual({}, {k: b for k, b in swept.rebuild_run(run).items() if (b.state >= MAYBE).any()})

    def test_game_day_changes_at_four(self):
        run = self.write("20261222_035930", self.rows(seconds=60))       # 30 秒后到凌晨 4 点
        books = swept.rebuild_run(run)
        self.assertEqual({("2026-12-21", "xysg"), (DAY, "xysg")}, set(books))
        for book in books.values():
            self.assertTrue((book.state >= MAYBE).any())

    def test_day_joins_every_run(self):
        self.write("20261222_103841", self.rows(seconds=30))
        self.write("20261222_120000", [dict(r, x=px(self.data, 150, 150)[0], y=px(self.data, 150, 150)[1]) for r in self.rows(seconds=20)])
        self.write("20261221_120000", self.rows())                       # 前一天的不算
        book = swept.open_day(DAY, "xysg", root=self.folder / "swept", runs=self.folder / "runs")
        self.assertEqual({"20261222_103841", "20261222_120000"}, set(book.runs))
        self.assertGreater(state_at(book, self.data, 150, 150), MISSED)
        self.assertGreater(state_at(book, self.data, 0, 0), MISSED)

    def test_long_closing_log_still_counts(self):
        """收尾日志很长、最后几万字节里没有定位行，这趟也不能漏掉。"""
        self.write("20261222_103841", self.rows(seconds=30) + [{"t": 31., "event": "收尾" * 400}] * 100)
        book = swept.open_day(DAY, "xysg", root=self.folder / "swept", runs=self.folder / "runs")
        self.assertGreater(state_at(book, self.data, 0, 0), MISSED)

    def test_saved_day_is_reused_and_grows(self):
        root, runs = self.folder / "swept", self.folder / "runs"
        self.write("20261222_103841", self.rows(seconds=30))
        first = swept.open_day(DAY, "xysg", root=root, runs=runs)
        with patch.object(swept, "rebuild_run", side_effect=AssertionError("存档是好的，不该再读记录")):
            np.testing.assert_array_equal(first.state, swept.open_day(DAY, "xysg", root=root, runs=runs).state)
        self.write("20261222_120000", self.rows(seconds=60))
        later = swept.open_day(DAY, "xysg", root=root, runs=runs)
        self.assertGreater((later.state >= MAYBE).sum(), (first.state >= MAYBE).sum())

    def test_empty_day_leaves_no_file(self):
        """没跑过的一天不留空存档：每打开一次地图就多一个空文件没有意义。"""
        root, runs = self.folder / "swept", self.folder / "runs"
        book = swept.open_day(DAY, "xysg", root=root, runs=runs)
        self.assertEqual({}, book.runs)
        self.assertFalse(root.exists())
        self.write("20261222_103841", self.rows(seconds=30))
        swept.open_day(DAY, "xysg", root=root, runs=runs)
        self.assertIsNotNone(swept.load(DAY, "xysg", root))

    def test_result_survives_a_disk_that_cannot_be_written(self):
        """存不下来（盘满、文件被占着）不能连算好的结果也不要了，下次打开再补算。"""
        self.write("20261222_103841", self.rows(seconds=30))
        with patch.object(swept, "save", side_effect=PermissionError("被占用")), self.assertLogs(swept.logger, "WARNING"):
            book = swept.open_day(DAY, "xysg", root=self.folder / "swept", runs=self.folder / "runs")
        self.assertGreater(state_at(book, self.data, 0, 0), MISSED)

    def test_live_run_continues_after_restart(self):
        root, runs = self.folder / "swept", self.folder / "runs"
        rows = self.rows()
        run = self.write("20261222_103841", rows)
        tracker = Tracker("20261222_103841", root=root)
        for row in rows[:40]:
            tracker.feed(row)
        tracker.save()                                                      # 之后软件崩了
        whole = swept.rebuild_run(run)[DAY, "xysg"]
        np.testing.assert_array_equal(whole.state, swept.open_day(DAY, "xysg", root=root, runs=runs).state)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = land()
        self.book = book_on(self.data, [("a", 0, 0), ("b", 150, 0)])
        stay(self.book, self.data, 0, 0)
        self.book.runs["20261222_103841"] = 2.
        cells, spots = self.book.cells, self.book.spots
        self.enterContext(patch.object(swept, "cells_for", lambda region: cells))
        self.enterContext(patch.object(swept, "spots_for", lambda region: spots))

    def test_round_trip(self):
        path = swept.save(self.book, self.root)
        again = swept.load(DAY, "xysg", self.root)
        np.testing.assert_array_equal(self.book.state, again.state)
        np.testing.assert_array_equal(self.book.seen, again.seen)
        self.assertEqual({"20261222_103841": 2.}, again.runs)
        self.assertLess(path.stat().st_size, 20_000)

    def test_two_maps_do_not_mix(self):
        swept.save(self.book, self.root)
        self.assertIsNone(swept.load(DAY, "fls", self.root))
        self.assertIsNone(swept.load("2026-12-21", "xysg", self.root))

    def test_damaged_file_is_noticed(self):
        path = swept.save(self.book, self.root)
        good = path.read_bytes()
        for name, data in {"截断": good[:len(good) // 2], "空的": b"", "别的文件": b"PK" + good[2:200]}.items():
            with self.subTest(name=name):
                path.write_bytes(data)
                self.assertIsNone(swept.load(DAY, "xysg", self.root))
        noticed = 0
        for k in range(0, len(good), 9):                      # 改坏一个字节：要么认得出来，要么坏的是不要紧的地方（打包时间），读出来一个数都没变
            path.write_bytes(good[:k] + bytes([good[k] ^ 255]) + good[k + 1:])
            again = swept.load(DAY, "xysg", self.root)
            noticed += again is None
            if again is not None:
                self.assertEqual((self.book.state.tolist(), self.book.seen.tolist(), self.book.runs), (again.state.tolist(), again.seen.tolist(), again.runs), k)
        self.assertGreater(noticed, 20)

    def test_other_rule_is_not_reused(self):
        swept.save(self.book, self.root)
        with patch.object(swept, "rule_now", return_value=Rule(ball=math.inf, flat=70., tall=100.)):
            self.assertIsNone(swept.load(DAY, "xysg", self.root))

    def run_of(self, name, away, scan=None):
        """站在 (away, 0) 上空两秒半的一趟记录。scan：那一趟按多少米算，不写就是以前的记录。"""
        run = self.root / "runs" / name
        run.mkdir(parents=True)
        x, y = px(self.data, away, 0)
        rows = [{"t": 0., "scan_m": scan}] if scan else []
        rows += [{"t": t, "type": "flight", "region": "xysg", "located_fix": True, "x": x, "y": y, "exact_z": 130., "exact_sigma": 1.,
                  "height_integral": 1., "space": False, "ctrl": False} for t in np.arange(0, 3, .5).tolist()]
        (run / "log.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return run

    def test_a_wider_range_keeps_what_was_seen(self):
        """游戏把范围改大了：以前看过的照旧算看过，不用重算。"""
        swept.save(self.book, self.root)
        with scan_range.pretend(300):
            again = swept.load(DAY, "xysg", self.root)
            self.assertEqual((300., [SURE, MISSED], {"20261222_103841": 2.}), (again.rule.ball, list(again.seen), again.runs))
            swept.save(again, self.root)
            again.seen[:] = SURE                               # 照三百米又看到了更多
            swept.save(again, self.root)
        back = swept.load(DAY, "xysg", self.root)
        self.assertEqual([SURE, MISSED], list(back.seen), "改回来：还是照一百米记的那份，多算的不带过来")
        self.assertFalse(swept.alike(again, back))
        self.assertEqual({(DAY, "xysg")}, swept.kept(self.root), "一天一张图只算一份")
        with scan_range.pretend(300):
            self.assertEqual({SURE}, set(swept.load(DAY, "xysg", self.root).seen), "再改大：照三百米记的那份还在")
        with scan_range.pretend(200):
            self.assertEqual([SURE, MISSED], list(swept.load(DAY, "xysg", self.root).seen), "没记过的范围，用比它小的")

    def test_narrower_keeps_what_was_cleared_and_what_cannot_be_rebuilt(self):
        run, runs, root = self.run_of("20261222_103841", 0, 300), self.root / "runs", self.root / "swept"
        with scan_range.pretend(300):
            swept.open_day(DAY, "xysg", root=root, runs=runs)
            swept.wipe(DAY, "xysg", root=root, runs=runs)
        self.assertEqual({MISSED}, set(swept.open_day(DAY, "xysg", root=root, runs=runs).seen), "他清空过的，换个范围也不能又冒出来")
        with scan_range.pretend(300):
            swept.save(self.book_seen(), root)                 # 手动盯着记的，没有跑图记录
        (run / "log.jsonl").unlink()
        run.rmdir()
        self.assertEqual({MISSED}, set(swept.open_day(DAY, "xysg", root=root, runs=runs).seen))
        with scan_range.pretend(300):
            self.assertEqual({SURE}, set(swept.open_day(DAY, "xysg", root=root, runs=runs).seen), "手动记的没有记录可补：改来改去都不能盖掉")

    def test_back_and_forth_counts_each_run_in_full(self):
        """三百米飞过，改成一百米看了看，又改回三百米：还是照三百米算的那份。"""
        runs, root = self.root / "runs", self.root / "swept"
        self.run_of("20261222_103841", 0, 300)
        look = lambda: list(swept.open_day(DAY, "xysg", root=root, runs=runs).seen)
        for reach, want in ((300, [SURE, SURE]), (100, [SURE, MISSED]), (300, [SURE, SURE]), (100, [SURE, MISSED])):
            with self.subTest(reach), scan_range.pretend(reach):
                self.assertEqual(want, look())

    def test_between_the_two_it_is_counted_again(self):
        """照三百米飞的，回一百米看过一眼，再改成两百五：照两百五重算，不能停在一百米那一圈。"""
        runs, root = self.root / "runs", self.root / "swept"
        self.run_of("20261222_103841", 0, 300)
        look = lambda reach: list(self.at(reach, lambda: swept.open_day(DAY, "xysg", root=root, runs=runs)).seen)
        with scan_range.pretend(300):
            swept.save(swept.rebuild_run(runs / "20261222_103841")[DAY, "xysg"], root)
        self.assertEqual([[SURE, MISSED], [SURE, SURE]], [look(100), look(250)])

    @staticmethod
    def at(reach, act):
        with scan_range.pretend(reach):
            return act()

    def test_changed_in_the_middle_of_counting(self):
        """补算到一半范围改大了：手上这本还是照一百米算，多看到的不混进去。"""
        runs, root = self.root / "runs", self.root / "swept"
        self.run_of("20261222_103841", 0, 300)
        real = swept.load

        def load(*args, **more):
            book = real(*args, **more) or swept.Book("xysg", DAY)
            self.enterContext(scan_range.pretend(300))
            return book
        with patch.object(swept, "load", load):
            book = swept.open_day(DAY, "xysg", root=root, runs=runs)
        self.assertEqual((100., [SURE, MISSED]), (book.rule.ball, list(book.seen)))

    def test_a_hand_kept_book_is_saved_where_it_began(self):
        """开着「帮我盯着」时改了范围：手上这本照它开头的范围存，不把上午记的盖掉。"""
        swept.save(self.book, self.root)
        with scan_range.pretend(110):
            wide = swept.load(DAY, "xysg", self.root)
            wide.seen[:] = SURE
            keeper = Tracker("20261222_150000", root=self.root, hand=True)
            keeper.books[DAY, "xysg"] = wide
        keeper.keep()
        self.assertEqual([SURE, MISSED], list(swept.load(DAY, "xysg", self.root).seen))
        with scan_range.pretend(110):
            self.assertEqual({SURE}, set(swept.load(DAY, "xysg", self.root).seen))

    def book_seen(self):
        book = swept.Book("xysg", DAY)
        book.seen[:] = SURE
        return book

    def test_each_run_counts_by_its_own_range(self):
        """「乙」在 150 米外。更新那天的上半天按 100 米扫的，下半天按 300 米扫的；自己填大了又改回来的，不留多算的。"""
        old, new = self.run_of("20261222_103841", 0), self.run_of("20261222_120000", 0, 300)
        with scan_range.pretend(300):
            self.assertEqual([SURE, MISSED], list(swept.rebuild_run(old)[DAY, "xysg"].seen))
            self.assertEqual([SURE, SURE], list(swept.rebuild_run(new)[DAY, "xysg"].seen))
            self.assertEqual([SURE, SURE], list(swept.open_day(DAY, "xysg", root=self.root / "swept", runs=self.root / "runs").seen))
        self.assertEqual([SURE, MISSED], list(swept.rebuild_run(new)[DAY, "xysg"].seen))
        self.assertEqual([SURE, MISSED], list(swept.open_day(DAY, "xysg", root=self.root / "swept", runs=self.root / "runs").seen))

    def test_the_recorder_says_which_range(self):
        for reach, wrote in ((100, None), (300, 300)):
            with self.subTest(reach), scan_range.pretend(reach):
                recorder = RunRecorder(self.root / f"runs{reach}")
                recorder.flight(region="xysg", located_fix=False)
                recorder.close()
                first = json.loads((recorder.folder / "log.jsonl").read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual(wrote, first.get("scan_m"))

    def test_damaged_day_is_rebuilt_from_logs(self):
        run = self.root / "runs" / "20261222_103841"
        run.mkdir(parents=True)
        x, y = px(self.data, 0, 0)
        (run / "log.jsonl").write_text("".join(json.dumps(
            {"t": t, "type": "flight", "region": "xysg", "located_fix": True, "x": x, "y": y, "exact_z": 130., "exact_sigma": 1.,
             "height_integral": 1., "space": False, "ctrl": False}) + "\n" for t in np.arange(0, 3, .5)), encoding="utf-8")
        path = swept.save(self.book, self.root)
        path.write_bytes(path.read_bytes()[:100])
        with self.assertLogs(swept.logger, "WARNING"):
            book = swept.open_day(DAY, "xysg", root=self.root, runs=self.root / "runs")
        self.assertEqual(SURE, state_at(book, self.data, 4, 4))
        self.assertIsNotNone(swept.load(DAY, "xysg", self.root))           # 重建完存回去了

    def test_merge_keeps_the_better_state(self):
        other = book_on(self.data, [("a", 0, 0), ("b", 150, 0)])
        stay(other, self.data, 150, 0, sigma=None)
        other.runs["20261222_120000"] = 2.
        self.book.merge(other)
        self.assertEqual([SURE, MAYBE], list(self.book.seen))
        self.assertEqual(SURE, state_at(self.book, self.data, 4, 4))
        self.assertEqual(MAYBE, state_at(self.book, self.data, 150, 4))
        self.assertEqual({"20261222_103841", "20261222_120000"}, set(self.book.runs))


class CarryTests(unittest.TestCase):
    """登记点换了一批、地形数据换了版本：以前看过的不能又变成没看过。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = land()
        self.cells = Cells.build("xysg", self.data)
        self.enterContext(patch.object(swept, "cells_for", lambda region: self.cells))

    def spots(self, *rows):
        """rows: (编号, 东, 北[, 脚下多高])。"""
        spots = Spots.build(self.cells, [(sid, "某只", *px(self.data, east, north), *z) for sid, east, north, *z in rows])
        self.enterContext(patch.object(swept, "spots_for", lambda region: spots))

    def day(self, *rows, **more):
        """用这批登记点在 (0, 0) 待过两秒的一天，存好。"""
        self.spots(*rows)
        book = Book("xysg", DAY)
        stay(book, self.data, 0, 0)
        book.runs["20261222_103841"] = 2.
        swept.save(book, self.root)
        return book

    def loaded(self):
        book = swept.load(DAY, "xysg", self.root)
        return book, dict(zip(book.spots.ids, book.seen.tolist()))

    def test_the_first_archives_knew_only_the_community_map(self):
        """2026-12-22 以前的存档没记编号，只有指纹：和社区地图对得上，就按刷新点编号换算。"""
        rows = (("kiboHabitat.7~9001~0~0", 0, 0), ("kiboHabitat.7~9002~0~0", 0, 0), ("kiboHabitat.8~9001~150~0", 150, 0))
        with patch.object(swept.np, "savez_compressed", lambda pack, ids, _save=np.savez_compressed, **more: _save(pack, **more)):
            self.day(*rows)
        community = [SimpleNamespace(sid=sid, region="xysg", category="kiboHabitat", name="某只", x=0., y=0.) for sid, *_ in rows]
        self.spots(("kiboHabitat.7~0", 5, 0, 100.), ("kiboHabitat.7~1", 170, 0, 100.), ("kiboHabitat.8~0", 150, 0, 100.),
                   ("kiboHabitat.9~0", 20, 0, 100.), ("kiboHabitat.10~0", 20, 0, 30.))
        with patch.object(swept.susu, "load", return_value=SimpleNamespace(points=community)):
            book, seen = self.loaded()
        self.assertEqual({"kiboHabitat.7~0": SURE, "kiboHabitat.7~1": SURE,       # 同一个刷新点以前看过
                          "kiboHabitat.8~0": MISSED,
                          "kiboHabitat.9~0": SURE, "kiboHabitat.10~0": MISSED}, seen)   # 新来的看脚下那一格；在洞里的，那一格说了不算
        self.assertEqual({"20261222_103841": 2.}, book.runs)                       # 不用再翻记录
        np.testing.assert_array_equal(self.book_state(), book.state)

    def book_state(self):
        with np.load(io.BytesIO(next(self.root.glob("*.npz")).read_bytes())) as pack:
            return pack["state"]

    def test_an_official_table_that_moved_on_is_matched_place_by_place(self):
        self.day(("kiboHabitat.7~0", 0, 0, 100.), ("kiboHabitat.7~1", 150, 0, 100.), ("kiboHabitat.8~0", 10, 0, 100.))
        self.spots(("kiboHabitat.7~0", 160, 0, 101.), ("kiboHabitat.7~1", 170, 0, 101.), ("kiboHabitat.7~2", 180, 0, 100.), ("kiboHabitat.8~5", 190, 0, 100.))
        _, seen = self.loaded()
        self.assertEqual({"kiboHabitat.7~0": SURE, "kiboHabitat.7~1": MISSED,      # 同一处照搬
                          "kiboHabitat.7~2": MISSED, "kiboHabitat.8~5": SURE}, seen)     # 新的一处：这个刷新点以前每一处都看过才算

    def test_new_ground_keeps_what_was_seen_and_reads_the_logs_again(self):
        """换了地形数据：以前的照留，再从记录按新地形补算，两样取好的。"""
        book = self.day(("kiboHabitat.7~0", 0, 0, 100.), ("kiboHabitat.8~0", 150, 0, 100.))
        self.cells = Cells.build("xysg", land(hole=lambda x, z: x > 180))
        self.cells.version = "2"
        self.spots(("kiboHabitat.7~0", 0, 0, 100.), ("kiboHabitat.8~0", 150, 0, 100.), ("kiboHabitat.9~0", 190, 0))
        again, seen = self.loaded()
        self.assertEqual({"kiboHabitat.7~0": SURE, "kiboHabitat.8~0": MISSED, "kiboHabitat.9~0": NONE}, seen)
        self.assertEqual((SURE, NONE), (state_at(again, self.data, 4, 4), state_at(again, self.data, 190, 4)))
        self.assertGreater((book.state >= MAYBE).sum(), 0)
        self.assertEqual({}, again.runs)

    def test_a_table_nobody_knows_keeps_the_ground_and_reads_the_logs(self):
        with patch.object(swept.np, "savez_compressed", lambda pack, ids, _save=np.savez_compressed, **more: _save(pack, **more)):
            self.day(("a", 0, 0), ("b", 150, 0))
        self.spots(("kiboHabitat.7~0", 5, 0, 100.), ("kiboHabitat.8~0", 150, 0, 100.))
        with patch.object(swept.susu, "load", return_value=SimpleNamespace(points=[])):
            book, seen = self.loaded()
        self.assertEqual({"kiboHabitat.7~0": SURE, "kiboHabitat.8~0": MISSED}, seen)
        self.assertEqual({}, book.runs)

    def test_opening_a_day_saves_it_the_new_way_once(self):
        self.day(("kiboHabitat.7~0", 0, 0, 100.))
        self.spots(("kiboHabitat.7~0", 0, 0, 100.), ("kiboHabitat.7~1", 150, 0, 100.))
        first = swept.open_day(DAY, "xysg", root=self.root, runs=self.root / "没有")
        with patch.object(swept, "_carry", side_effect=AssertionError("换算过一次就存好了")):
            again = swept.open_day(DAY, "xysg", root=self.root, runs=self.root / "没有")
        self.assertEqual((first.seen.tolist(), first.runs), (again.seen.tolist(), again.runs))

    def test_a_run_goes_on_from_the_old_archive(self):
        self.day(("kiboHabitat.7~9001~0~0", 0, 0))
        self.spots(("kiboHabitat.7~0", 0, 0, 100.), ("kiboHabitat.8~0", 150, 0, 100.))
        tracker = Tracker("20261222_150000", root=self.root)
        x, y = px(self.data, 150, 0)
        for t in np.arange(0, 3, .5):
            tracker.feed({"t": float(t), "type": "flight", "region": "xysg", "located_fix": True, "x": x, "y": y, "exact_z": 130., "exact_sigma": 1.,
                          "height_integral": 1., "space": False, "ctrl": False})
        self.assertEqual([SURE, SURE], tracker.books[DAY, "xysg"].seen.tolist())


class LiveTests(unittest.TestCase):
    """跑图线程登记正在记的账，界面线程来取。"""

    def setUp(self):
        self.addCleanup(swept.set_live, None)

    def test_nothing_is_running_until_told(self):
        self.assertIsNone(swept.live())
        tracker = Tracker("20261222_103841")
        swept.set_live(tracker)
        self.assertIs(tracker, swept.live())
        swept.set_live(None)
        self.assertIsNone(swept.live())

    def test_yours_steps_aside_for_a_run(self):
        """手动的账只在没有别的账时登记，也只撤自己的；它在记，不算正在跑图。"""
        mine, run = Tracker("20261222_103841-hand", hand=True), Tracker("20261222_103841")
        self.assertTrue(swept.claim(mine))
        self.assertIs(mine, swept.live())
        self.assertIsNone(swept.flying())
        swept.set_live(run)
        self.assertIs(run, swept.flying())
        self.assertFalse(swept.claim(mine))
        swept.release(mine)
        self.assertIs(run, swept.live())
        swept.release(run)
        self.assertIsNone(swept.live())

    def test_other_threads_see_it(self):
        tracker, seen = Tracker("20261222_103841"), []
        worker = threading.Thread(target=swept.set_live, args=(tracker,))
        worker.start()
        worker.join()
        reader = threading.Thread(target=lambda: seen.append(swept.live()))
        reader.start()
        reader.join()
        self.assertEqual([tracker], seen)
        self.assertIs(tracker, swept.live())

    def test_joining_a_book_that_is_still_being_written(self):
        """界面并账的时候，跑图线程正好在记哪几趟：不能因为字典大小变了就报错。"""
        data = land(side=80)
        mine, theirs, done = book_on(data), book_on(data), threading.Event()

        def write():
            i = 0
            while not done.is_set():
                theirs.runs[str(i % 50)] = 1.
                theirs.runs.pop(str((i + 25) % 50), None)
                i += 1
        worker, usual = threading.Thread(target=write), sys.getswitchinterval()
        sys.setswitchinterval(1e-6)             # 让两个线程换得勤，平时难得碰上的也能碰上
        worker.start()
        try:
            for _ in range(3000):
                mine.merge(theirs)
        finally:
            done.set()
            worker.join()
            sys.setswitchinterval(usual)


class SummaryTests(unittest.TestCase):
    def test_counts_and_standing_ground(self):
        """能站人的面积：不算水面、陡坡、红线外面。"""
        data = land(lambda x, z: 100. + np.maximum(0., x - 150) * 3, water=lambda x, z: x < -150)
        outline = np.array([px(data, e, m) for e, m in ((-190, -100), (190, -100), (190, 100), (-190, 100))])
        book = book_on(data, [("a", 0, 0), ("b", 100, 0), ("c", 120, 60)], outline=[outline])
        stay(book, data, 0, 0)
        counts = swept.count(book)
        self.assertEqual({SURE: 1, MAYBE: 0, MISSED: 2, NONE: 0}, counts.points)
        total = sum(counts.area.values())
        self.assertAlmostEqual(300 * 200, total, delta=1500)        # 东边 150 米以外是陡坡，西边 150 米以外是水
        self.assertGreater(counts.area[SURE], 0)
        self.assertAlmostEqual(counts.area_share(SURE), counts.area[SURE] / total)

    def test_missing_places_are_named_and_grouped(self):
        data = land(side=2100)
        near = [("n%d" % i, 700 + 20 * i, 700) for i in range(5)]
        far = [("f%d" % i, -800, -600 + 15 * i) for i in range(3)]
        chain = [("c%d" % i, -900 + 60 * i, 900) for i in range(25)]     # 一溜 1440 米：要拆开
        book = book_on(data, near + far + chain)
        with patch.object(swept.place_text, "near", lambda region, x, y: "唤雷遗迹传送点东边 120 米"):
            patches = swept.missing(book)
        self.assertEqual(33, sum(p.count for p in patches))
        self.assertGreater(len(patches), 3)
        sizes = {p.count for p in patches}
        self.assertIn(5, sizes)
        self.assertIn(3, sizes)
        self.assertLessEqual(max(max(p.size) for p in patches), swept.SPLIT_M)
        five = next(p for p in patches if p.count == 5)
        self.assertEqual((80, 0), tuple(round(v) for v in five.size))
        self.assertIn("唤雷遗迹传送点东边 120 米", five.name)
        self.assertEqual(sorted((p.count for p in patches), reverse=True), [p.count for p in patches])
        closest = swept.missing(book, here=px(data, -800, -600))[0]
        self.assertEqual({"f0", "f1", "f2"}, set(closest.spots))

    def test_names_use_the_games_own_areas(self):
        """地区边界来自随包的点位表：狼嚎平原的中心要叫得出名字。"""
        x, y = 4096 + (-213 - 11) * 8192 / 2100, 4096 - (-543 + 44) * 8192 / 2100
        self.assertTrue(swept.place("xysg", x, y).startswith("狼嚎平原，"), swept.place("xysg", x, y))
        self.assertEqual({"xysg": 5, "fls": 4}, {r: len(v) for r, v in swept._areas().items() if r in ("xysg", "fls")})

    def test_every_area_counts_its_own_points(self):
        data = land(side=2100)
        book = book_on(data, [("a", 0, 0), ("b", 60, 0), ("c", 0, 60), ("d", 700, 0)])
        stay(book, data, 0, 0)
        fake = {"xysg": [("西边", np.float32([(0, 0), (4096 + 400 / data.scale, 0), (4096 + 400 / data.scale, 8192), (0, 8192)]))]}
        with patch.object(swept, "_areas", lambda: fake):
            self.assertEqual([("西边", {SURE: 3, MAYBE: 0, MISSED: 0, NONE: 0}), ("其他地方", {SURE: 0, MAYBE: 0, MISSED: 1, NONE: 0})],
                             swept.by_area(book))
            self.assertIn("西边 100%，其他地方 0%", "\n".join(swept.report(book)))

    def test_seen_points_are_not_missing(self):
        data = land()
        book = book_on(data, [("a", 0, 0), ("b", 150, 0), ("c", 90, 0)])
        stay(book, data, 0, 0)
        self.assertEqual(["b"], [i for p in swept.missing(book) for i in p.spots])
        self.assertEqual([("b", MISSED), ("c", MAYBE)], [(row.id, row.state) for row in swept.unseen(book)])

    def test_left_over_uses_only_checked_odds(self):
        data = land(side=2100)
        points = [("m%d" % i, 900, 900 - i) for i in range(30)] + [("p%d" % i, -900, 900 - i) for i in range(70)]
        book = book_on(data, points)
        book.seen[30:90] = SURE
        book.seen[90:] = MAYBE
        low, high = swept.left_over(book)
        self.assertAlmostEqual(2.7 * .30, low)
        self.assertAlmostEqual(2.7 * .40, high)
        text = swept.left_over_words(book)
        self.assertIn("0.8", text)
        self.assertIn("1.1", text)
        self.assertIn("没核实", text)
        self.assertIn("特殊奇波", text)
        book.seen[:30], book.seen[90:] = SURE, MAYBE
        self.assertIn("平均还有 0.3 只特殊奇波", swept.left_over_words(book))
        self.assertNotIn("最多还有", swept.left_over_words(book))         # 是平均数，不是上限
        book.region = "xll"
        self.assertIsNone(swept.left_over(book))
        self.assertIn("没核实", swept.left_over_words(book))


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.data = land(hole=lambda x, z: z < -150)
        outline = np.array([px(self.data, e, m) for e, m in ((-190, -190), (190, -190), (190, 190), (-190, 190))])
        self.book = book_on(self.data, outline=[outline])
        stay(self.book, self.data, 0, 0)
        self.zoom = 4 * self.data.scale          # 一米 4 个屏幕像素
        self.size = 1600

    def picture(self, zoom=None, centre=(4096., 4096.), size=None):
        size = size or (self.size, self.size)
        return swept.render(self.book, (*centre, zoom or self.zoom), *size)

    def block(self, image, east, north):
        """世界坐标那一格在图上的 32×32 像素。"""
        x, y = px(self.data, east, north)
        sx = self.size / 2 + (x - 4096) * self.zoom
        sy = self.size / 2 + (y - 4096) * self.zoom
        side = round(CELL_M * 4)
        cx, cy = int(sx // side * side), int(sy // side * side)
        return image[cy:cy + side, cx:cx + side]

    def test_seen_and_maybe_differ_and_the_rest_is_left_clear(self):
        """没扫到的地面不画东西：那里多半不出奇波，标出来用户以为漏了一大片（用户 2026-12-22）。"""
        image = self.picture()
        self.assertEqual((self.size, self.size, 4), image.shape)
        self.assertEqual(np.uint8, image.dtype)
        for east, north in ((150, 100), (4, -170)):         # 没扫到的、没有地面数据的
            self.assertEqual(0, self.block(image, east, north)[..., 3].max())
        blocks = {SURE: self.block(image, 4, 4), MAYBE: self.block(image, 92, 4)}
        colours, shapes = {}, {}
        for state, block in blocks.items():
            alpha = block[..., 3].astype(float)
            self.assertGreater(alpha.max(), 0, state)
            colours[state] = tuple((block[..., :3] * alpha[..., None]).sum((0, 1)) / alpha.sum())
            shapes[state] = tuple((alpha - alpha.mean()).round().ravel())
        for a in blocks:
            for b in blocks:
                if a < b:
                    with self.subTest(pair=(a, b)):
                        self.assertGreater(math.dist(colours[a], colours[b]), 40)
                        self.assertNotEqual(shapes[a], shapes[b])

    def test_nothing_drawn_outside_the_red_line(self):
        image = self.picture()
        self.assertEqual(0, self.block(image, 4, 195)[..., 3].max())
        self.assertEqual(0, image[0, 0, 3])

    def test_view_shifts_with_the_map(self):
        """换个中心和缩放，同一个地方还是同一种状态。"""
        x, y = px(self.data, 4, 4)
        for zoom in (self.zoom / 3, self.zoom, self.zoom * 2.5):
            image = self.picture(zoom, (x, y), (300, 200))
            self.assertEqual((200, 300, 4), image.shape)
            self.assertGreater(image[100, 150, 3], 0)
            r, g, b = image[90:110, 140:160, :3].reshape(-1, 3).max(0)
            self.assertGreater(g, r)                                      # 绿的是「确认扫到」

    def test_swatch_matches_the_layer(self):
        """图例用同一套图案。"""
        for state in (MAYBE, SURE):
            swatch = swept.swatch(state, 40, 20)
            self.assertEqual((20, 40, 4), swatch.shape)
            self.assertGreater(swatch[..., 3].max(), 0)

    def test_fast_enough(self):
        book = Book("xysg", DAY, Cells.build("xysg", land(side=2100)), Spots.build(Cells.build("xysg", None), []))
        book.state[::2] = SURE
        view = (4096., 4096., 1.)
        swept.render(book, view, 1280, 720)
        costs = []
        for _ in range(7):
            begin = time.perf_counter()
            swept.render(book, view, 1280, 720)
            costs.append(time.perf_counter() - begin)
        self.assertLess(min(costs), .030)


class SpeedTests(unittest.TestCase):
    def test_a_tick_costs_under_a_millisecond(self):
        data = land(lambda x, z: 80 + 30 * np.sin(x / 90), side=2100)
        rng = np.random.default_rng(1)
        book = book_on(data, [(str(i), *rng.uniform(-1000, 1000, 2)) for i in range(800)])
        costs = []
        for i in range(400):
            x, y = px(data, -1000 + 5 * i, 100 * math.sin(i / 30))
            begin = time.perf_counter()
            book.observe(i * .5, x, y, z=130., sigma=3.)
            costs.append(time.perf_counter() - begin)
        self.assertLess(sorted(costs)[len(costs) // 2], .001)


class ReportTests(unittest.TestCase):
    def test_plain_chinese_summary(self):
        data = land(side=2100)
        book = book_on(data, [("a", 0, 0), ("b", 700, 700), ("c", 720, 700)])
        stay(book, data, 0, 0)
        with patch.object(swept.place_text, "near", lambda region, x, y: "唤雷遗迹传送点东边 120 米"):
            text = "\n".join(swept.report(book))
        for words in ("新芽山谷", "3 个登记点", "确认扫到 1", "没扫到 2", "能站人的地方", "唤雷遗迹传送点东边 120 米", "2 个登记点", "没核实"):
            self.assertIn(words, text)

    def test_tool_prints_and_saves_a_picture(self):
        from tools import swept_report
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = land()
        cells = Cells.build("xysg", data)
        spots = Spots.build(cells, [("a", "某只", *px(data, 0, 0)), ("b", "某只", *px(data, 150, 150))])
        run = folder / "runs" / "20261222_103841"
        run.mkdir(parents=True)
        x, y = px(data, 0, 0)
        (run / "log.jsonl").write_text("".join(json.dumps(
            {"t": t, "type": "flight", "region": "xysg", "located_fix": True, "x": x, "y": y, "exact_z": 130., "exact_sigma": 1.,
             "height_integral": 1., "space": False, "ctrl": False}) + "\n" for t in np.arange(0, 3, .5)), encoding="utf-8")
        (run / "coverage.json").write_text(json.dumps({"xysg": {"targets": [
            {"id": "a", "x": x, "y": y, "status": "SCANNED"}, {"id": "b", "x": 0, "y": 0, "status": "ESTIMATED"}]}}), encoding="utf-8")
        with (patch.object(swept, "cells_for", lambda region: cells), patch.object(swept, "spots_for", lambda region: spots),
              contextlib.redirect_stdout(io.StringIO())):
            lines, pictures = swept_report.main(["20261222_103841", "--runs", str(folder / "runs"), "--out", str(folder / "out")])
            text = "\n".join(lines)
            self.assertIn("确认扫到 1", text)
            self.assertIn("coverage.py", text)
            self.assertEqual(1, len(pictures))
            self.assertGreater(pictures[0].stat().st_size, 1000)
            lines, _ = swept_report.main(["--day", DAY, "--runs", str(folder / "runs"), "--out", str(folder / "out"),
                                          "--store", str(folder / "swept")])
            self.assertIn("1 趟", "\n".join(lines))


@unittest.skipUnless(game_data.packages(game_data.ROOT), "本机没有游戏数据包")          # 只看展开好的。不写在哪找，会把随软件带的包展开到项目自己的 user_data 里
class RealDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch("src.kibo.data_pack.prepare", return_value=False))

    def test_every_spot_has_ground_and_red_line_area(self):
        for region, area in (("xysg", (1.2e6, 1.45e6)), ("fls", (1.55e6, 1.85e6))):
            with self.subTest(region=region):
                cells, spots = swept.cells_for(region), swept.spots_for(region)
                self.assertEqual(tuple(p.id for p in swept.snap.places(region)), spots.ids)
                self.assertEqual(len(spots.ids), len(set(spots.ids)))
                self.assertGreater(len(spots.ids), 700)
                self.assertTrue(np.isfinite(spots.base).all())
                self.assertTrue(area[0] < cells.stand.sum() < area[1], cells.stand.sum())


if __name__ == "__main__":
    unittest.main()
