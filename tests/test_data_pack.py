"""随软件带的数据包：压了再展开和原来一样，用户自己的东西一样都不丢，断了能接着下；两套整图路线怎么选。全用小块假地形和本机的假服务器。"""
import _winapi
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from contextlib import closing
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.kibo import data_pack, exact_ground, game_data, hunt_plan, route_optimizer, swept
from src.kibo.battle import data as battle_data
from src.kibo.channel import knowledge
from src.kibo.colliders import Table
from src.kibo.exact_ground import ExactGround, gap_for, low_grid, need_grid, obstacle_grid, roof_grid
from src.kibo.game_data import MAP_PX, NODATA, NO_TERRAIN, SOLID, UNIT_M, WATER
from src.kibo.growth import fights
from src.kibo.route_optimizer import RouteOptimizer, pick
from src.tasks.KiboRouteTask import FOLLOW_CLEARANCE, FOLLOW_SWITCH, KiboRouteTask
from tools import build_data_pack as builder

N, REACH = 150, 12                        # 假地图 150 米见方；红线外留 12 米
EDGE = 30                                 # 红线离图边这么远


def solids(rng, ground):
    """地里埋着的、半埋的石头、贴地的薄片、树冠、桥，再加一根高柱子。"""
    cells = [[] for _ in range(N * N)]

    def put(x0, x1, z0, z1, low, high):
        for i in range(max(0, x0), min(N, x1)):
            for j in range(max(0, z0), min(N, z1)):
                base = 100. if math.isnan(ground[j, i]) else ground[j, i]
                cells[i * N + j].append([low(base), high(base)])
    for _ in range(60):
        x, z, r = *rng.integers(0, N, 2), int(rng.integers(1, 6))
        deep, tall = rng.uniform(1, 9), rng.uniform(-6, 7)
        put(x - r, x + r, z - r, z + r, lambda b: b - deep - 7, lambda b: b + tall)
    for _ in range(25):
        x, z, r = *rng.integers(0, N, 2), int(rng.integers(2, 5))
        low, high = rng.uniform(1, 20), rng.uniform(21, 30)
        put(x - r, x + r, z - r, z + r, lambda b: b + low + rng.uniform(0, .5), lambda b: b + high)
    put(20, 130, 70, 74, lambda b: 118., lambda b: 119.5)
    put(75, 77, 75, 77, lambda b: b - 30, lambda b: b + 60)
    # 高低都贴着 2 厘米的格子放：取整差多少在真数据上量（tools/build_data_pack.py --check），这里只看去掉的那些是不是真的没人问
    snapped = lambda v, more: round(v / UNIT_M) * UNIT_M + more
    starts, lo, hi = [0], [], []
    for rows in cells:
        merged = []
        for a, b in sorted((snapped(a, -.005), snapped(b, .005)) for a, b in rows):
            if merged and a <= merged[-1][1] + .5:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        lo += [a for a, _ in merged]; hi += [b for _, b in merged]
        starts.append(len(lo))
    return Table(0., 0., N, N, 1., np.array(starts, np.int32), np.array(lo, np.float32), np.array(hi, np.float32))


def native(root, version="35614636", seed=3):
    """写一份本机自己做的数据，和 tools/build_game_data.py 的产物同一种格式。"""
    from tools import build_game_data as maker
    rng = np.random.default_rng(seed)
    z, x = np.mgrid[:N, :N]
    ground = 100 + 8 * np.sin(x / 17) + 6 * np.cos(z / 11) + 25 * (x > 95) + rng.normal(0, .05, (N, N))
    ground[40:52, 60:75] = np.nan
    wet = ground < 92
    ground = np.where(wet, 92., ground).astype(np.float32)
    table = solids(rng, ground)
    surface = maker.wide_surface(ground, maker.stacked_top(ground, table, (0, 0, N, N)))
    flags = np.where(wet, WATER, 0) | np.where(np.isnan(ground), NO_TERRAIN, 0) | np.where(np.nan_to_num(surface - ground, nan=0.) > .5, SOLID, 0)
    folder = Path(root) / version
    folder.mkdir(parents=True)
    np.save(folder / "xysg-ground.npy", maker.pack(ground))
    np.save(folder / "xysg-surface.npy", maker.pack(surface))
    np.save(folder / "xysg-flags.npy", flags.astype(np.uint8))
    table.save(folder / "xysg-solids.npz")
    (folder / "places.json").write_text(json.dumps({"xysg": [{"id": 1, "name": "甲", "x": 75., "y": 101., "z": 60.}]}), encoding="utf-8")
    files = {p.name: {"bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in sorted(folder.iterdir())}
    (folder / "manifest.json").write_text(json.dumps({
        "schema": game_data.SCHEMA, "version": version, "built_beijing": "2026-01-01 00:00", "source": "本机", "files": files,
        "regions": {"xysg": {"scene": 100, "cx": N / 2, "cz": N / 2, "side": float(N), "x0": 0, "z0": 0, "cell": 1., "limit_y": 300.}}}), encoding="utf-8")
    return folder


GOODS = {"3:1": ["红石", 1, 32], "3:2": ["一大袋礼包", 1, 31], "3:3": ["旅伴邀约·某某", 4, 31], "3:4": ["蓝石", 1, 32], "3:5": ["和蓝石共用一张图的礼包", 2, 31], "3:6": ["白石", 1, 32]}


def pictures(folder, seed=1):
    """四样读画面的小图，和几个 tools/build_*_icons.py 写的同一种格式，图是乱画的。"""
    from src.kibo import capture_plan
    from tests import test_home_read, test_petbox_read
    rng = np.random.default_rng(seed)
    art = lambda *shape: rng.integers(0, 255, shape, np.uint8)
    note = {"schema": 1, "keys": [["3:1"], ["3:2"], ["3:3"], ["3:4", "3:5"], ["3:6"]], "info": GOODS, "gear_ids": ["9001"]}
    np.savez_compressed(folder / "capture_icons.npz", **{key: art(6, 4, 3) for key in capture_plan.PICTURES})
    np.savez_compressed(folder / "growth_icons.npz", note=json.dumps(note, ensure_ascii=False), items=art(5, 48, 48, 4), gears=art(1, 91, 52, 4), coin=art(20, 20, 4))
    np.savez_compressed(folder / "home_icons.npz", about=np.array(json.dumps(test_home_read.ABOUT)), **test_home_read.ART)
    np.savez_compressed(folder / "petbox_icons.npz", schema=1, **test_petbox_read.ICONS.sheets)
    return {f"{name}_icons.npz" for name in ("capture", "growth", "home", "petbox")}


def edges(margin=EDGE):
    a, b = margin * MAP_PX / N, (N - margin) * MAP_PX / N
    return {"xysg": [np.array([[a, a], [b, a], [b, b], [a, b]], float)]}


_shelf = []                               # 放假包的临时文件夹，第一次用到才建。两个测试文件共用，前一个收掉以后，后一个要能重新做


@lru_cache(maxsize=None)
def made(version, seed, tables):
    """做一份本机数据和它的包，只读，全部测试共用：(本机那份, 包)。"""
    if not _shelf:
        _shelf.append(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
    home = Path(tempfile.mkdtemp(dir=_shelf[0].name))
    source = native(home, version, seed)
    for name, text in tables:
        (source / f"{name}.json").write_text(text, encoding="utf-8")
    path = builder.build(source, home / "out", edges(), REACH, log=lambda *_: None)
    game_data._load.cache_clear()
    return source, path


def tearDownModule():
    game_data._load.cache_clear()
    made.cache_clear()
    while _shelf:
        _shelf.pop().cleanup()


def inside(folder):
    """文件夹里每个文件的指纹。不直接比内容：不一样的时候，几兆的内容光是排出哪里不同就要几分钟。"""
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(folder).iterdir()}


class Folder(unittest.TestCase):
    """每个测试一个临时文件夹：home 是假的 user_data/game_data，shipped 是软件带着包的地方。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.addCleanup(game_data._load.cache_clear)
        self.dir = Path(temp.name)
        self.home, self.shipped, self.fetched = (self.dir / name for name in ("home", "shipped", "fetched"))
        for folder in (self.home, self.shipped, self.fetched):
            folder.mkdir()
        for target, name, value in ((game_data, "ROOT", self.home), (data_pack.game_version, "SERVER", self.dir / "game_server.json"), (data_pack, "SHIPPED", self.shipped), (data_pack, "FETCHED", self.fetched),
                                    (data_pack, "_tried", set()), (data_pack, "_failed", {}),
                                    (os, "fsync", lambda _: None)):         # 真的落盘，忙的硬盘上一个文件要一两秒
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def pack(self, version="35614636", seed=3, out=None, **extra):
        """软件带上一个包，返回 (原来那份, 包)。"""
        source, path = made(version, seed, tuple(sorted(extra.items())))
        return source, Path(shutil.copy2(path, out or self.shipped))

    def open(self, root):
        game_data._load.cache_clear()
        return game_data.load("xysg", root)


class SameTest(Folder):
    """展开以后和原来的一样。"""

    def setUp(self):
        super().setUp()
        source, path = self.pack()
        self.old = self.open(source.parent)
        self.new = self.open(data_pack.install(path, self.home).parent)
        z, x = (np.maximum(0, np.abs(v + .5 - N / 2) - (N / 2 - EDGE)) for v in np.mgrid[:N, :N])
        self.near = lambda more: np.hypot(x, z) <= more                 # 红线里面，和外面几米以内

    def test_heights_are_the_very_same_numbers(self):
        for name in ("ground", "surface"):
            old, new = getattr(self.old, name).values, getattr(self.new, name).values
            self.assertEqual(old.dtype, new.dtype)
            self.assertEqual(old.shape, new.shape)
            np.testing.assert_array_equal(old[self.near(REACH - 1)], new[self.near(REACH - 1)])
            self.assertTrue((new[~self.near(REACH + 2)] == NODATA).all(), "红线外面太远的不放")
        inside = self.near(REACH - 1)
        np.testing.assert_array_equal(self.old.flags[inside], self.new.flags[inside])
        self.assertTrue((self.new.flags[~self.near(REACH + 2)] == NO_TERRAIN).all())

    def test_the_rest_of_the_map_card_is_kept(self):
        for name in ("region", "version", "centre", "side", "limit_y", "places"):
            self.assertEqual(getattr(self.old, name), getattr(self.new, name), name)

    def test_every_question_the_flight_asks_gets_the_same_answer(self):
        old, new = (ExactGround(d, 15., obstacle_grid(d, gap_for(15.)), roof_grid(d)) for d in (self.old, self.new))
        inside = self.near(0)
        for name, make in (("要翻的", lambda d: obstacle_grid(d, gap_for(15.))), ("多高", lambda d: need_grid(d, 15., obstacle_grid(d, gap_for(15.)))),
                           ("最低", lambda d: low_grid(d, obstacle_grid(d, gap_for(15.))))):
            np.testing.assert_array_equal(make(self.old)[inside], make(self.new)[inside], name)
        rng, scale = np.random.default_rng(0), MAP_PX / N
        looked = 0
        for x, y in rng.uniform(EDGE * scale, (N - EDGE) * scale, (400, 2)):
            for near in (None, 104., 118.):
                np.testing.assert_allclose(old.footing(x, y, near, 3.) or (), new.footing(x, y, near, 3.) or (), atol=.011, rtol=.005)
            above = old.overhead(x, y), new.overhead(x, y)
            looked += len(above[0])
            np.testing.assert_allclose(*(np.array(rows).reshape(-1, 2) for rows in above), atol=.011)
            course = float(rng.uniform(0, 360))
            path = [(x, y), (x + 20 * scale * math.sin(course), y + 20 * scale * math.cos(course))]
            if all(EDGE * scale < v < (N - EDGE) * scale for v in path[1]):
                for z in (110., 125.):
                    a, b = (g.ahead(path, 90., z=z) for g in (old, new))
                    for row in ("need", "cap", "surface", "floor"):
                        np.testing.assert_allclose(getattr(a, row), getattr(b, row), atol=.011, err_msg=row)
        self.assertGreater(looked, 20, "没查到头顶有东西的地方，这个测试就白做了")

    def test_landing_beside_a_pack_of_kibo_sees_the_same_blocks(self):
        def blocked(data, x, z):
            ground = data.surface.at(x, z)
            return ground is None or any(high > ground + hunt_plan.STEP_M and low < ground + hunt_plan.TALL_M for low, high in data.solids.intervals(x, z))
        spots = np.random.default_rng(1).uniform(EDGE, N - EDGE, (3000, 2))
        told = [[blocked(data, *spot) for spot in spots] for data in (self.old, self.new)]
        self.assertEqual(*told)
        self.assertTrue(0 < sum(told[0]) < len(spots))

    def test_what_nothing_can_reach_is_left_out(self):
        self.assertLess(len(self.new.solids.lo), .7 * len(self.old.solids.lo))
        rows = self.new.solids.intervals(76, 76)
        self.assertTrue(any(hi > 150 for _, hi in rows), "高柱子要在")

    def test_the_limits_still_match_the_code_that_reads_them(self):
        """去掉哪些碰撞体，是照读的人的门槛定的。谁把门槛改小了，这里先响，包要跟着重做。"""
        self.assertLessEqual(builder.LOW * UNIT_M, min(exact_ground.FOOT_STEP_M, hunt_plan.STEP_M, exact_ground.OBSTACLE_MIN_M) - UNIT_M)
        self.assertGreaterEqual(builder.AROUND, exact_ground.BODY_M + 2)
        self.assertGreaterEqual(builder.AROUND, exact_ground.SIDE_M)
        from src.kibo import route_cost
        self.assertGreaterEqual(builder.REACH_M, route_cost.AHEAD_M + route_cost.SIDE_M + exact_ground.SIDE_M + route_cost.CELL_M)


class InstallTest(Folder):
    def test_a_computer_without_data_gets_it_from_the_software(self):
        self.pack()
        self.assertEqual(["35614636"], [str(v) for v, *_ in game_data.packages()])
        folder = self.home / "35614636"
        self.assertEqual([], game_data.verify(folder))
        self.assertTrue(any(self.home.glob("*/xysg-ground.npy")), "界面靠这个文件名看有没有地形")
        self.assertEqual([folder], list(self.home.iterdir()), "展开用的临时文件夹要收掉")

    def test_made_on_this_computer_is_never_touched(self):
        mine = native(self.home)
        before = inside(mine), {p.name: p.stat().st_mtime_ns for p in mine.iterdir()}
        self.pack(seed=4)
        self.assertEqual([mine], [folder for _, folder, _ in game_data.packages()])
        self.assertFalse(data_pack.prepare())
        self.assertEqual(before, (inside(mine), {p.name: p.stat().st_mtime_ns for p in mine.iterdir()}))

    def test_newer_pack_moves_in_and_the_old_one_moves_out(self):
        self.pack("100")
        game_data.packages()
        (self.home / "100" / "petbox_icons.npz").write_bytes(b"x")          # 不是包里的，不许删
        data_pack._tried.clear()
        self.pack("200")
        self.assertEqual([200], [v for v, *_ in game_data.packages()])
        self.assertEqual(["petbox_icons.npz"], [p.name for p in (self.home / "100").iterdir()])

    def test_same_game_version_but_a_better_pack(self):
        self.pack(petbox='{"kind": "旧"}')
        game_data.packages()
        (self.home / "35614636" / "home_icons.npz").write_bytes(b"x")
        data_pack._tried.clear()
        self.pack(petbox='{"kind": "新"}')
        game_data.packages()
        self.assertIn("新", (self.home / "35614636" / "petbox.json").read_text(encoding="utf-8"))
        self.assertEqual(b"x", (self.home / "35614636" / "home_icons.npz").read_bytes())
        self.assertFalse(data_pack.prepare(), "一样的包不重装")

    def test_a_surprise_while_looking_does_not_stop_the_app(self):
        with patch.object(data_pack, "_prepare", side_effect=RuntimeError("想不到的")), self.assertLogs(data_pack.logger, "ERROR"):
            self.assertEqual([], game_data.packages())

    def test_damaged_files_are_put_back(self):
        self.pack(petbox="{}")
        folder = self.home / "35614636"
        for name in ("xysg-flags.npy", "petbox.json", "manifest.json", "pack.json"):       # 后两个是蓝屏以后常见的样子：大小还在，里面全是零
            data_pack._tried.clear()
            game_data.packages()
            (folder / name).write_bytes(b"\0" * 5)
            data_pack._tried.clear()
            with self.subTest(name):
                self.assertEqual(1, len(game_data.packages()))
                self.assertEqual([], game_data.verify(folder))
                self.assertEqual("{}", (folder / "petbox.json").read_text(encoding="utf-8"))

    def test_my_own_even_if_broken_is_left_for_me_to_fix(self):
        mine = native(self.home)
        (mine / "xysg-flags.npy").write_bytes(b"short")
        before = inside(mine)
        self.pack()
        self.assertEqual([], game_data.packages())
        self.assertEqual(before, inside(mine))

    def test_tables_made_here_win_over_the_pack(self):
        """只有几份自己做的数值表、没有地形的文件夹：地形补上，自己那几份留着。"""
        folder = self.home / "35614636"
        folder.mkdir()
        (folder / "petbox.json").write_text('{"谁做的": "我"}', encoding="utf-8")
        self.pack(petbox='{"谁做的": "包"}', home="{}")
        self.assertEqual(1, len(game_data.packages()))
        self.assertIn("我", (folder / "petbox.json").read_text(encoding="utf-8"))
        self.assertTrue((folder / "home.json").exists())
        data_pack._tried.clear()
        self.assertFalse(data_pack.prepare(), "不会每次打开都重装一遍")

    def test_other_programs_glancing_at_new_files_are_waited_for(self):
        """杀毒、网盘、索引会把刚写好的文件打开看一眼。这时 Windows 不让改它所在文件夹的名字；有的还不让别人写它。"""
        for kind, sharing in (("只是看着", 7), ("不许别人写", 1)):
            shutil.rmtree(self.home / "35614636", ignore_errors=True)
            data_pack._tried.clear()
            self.pack()
            write, held = data_pack._write, []

            def seen(path, card):
                write(path, card)
                if path.name == "pack.json" and not held:
                    held.append(_winapi.CreateFile(str(path), 0x80000000, sharing, 0, 3, 0, 0))
                    threading.Timer(.25, _winapi.CloseHandle, held).start()
            with self.subTest(kind), patch.object(data_pack, "_write", seen):
                self.assertEqual(1, len(game_data.packages()))
                self.assertEqual(1, len(held))
                self.assertEqual(["35614636"], [p.name for p in self.home.iterdir()])

    def test_half_done_work_is_cleared_before_measuring_the_disk(self):
        """半截自己就占着几十兆：先收掉，地方才够。今天才有的先留着，可能是另一个窗口正在展开。"""
        old, fresh = (self.home / f"_unpacking-35614636-{n}" for n in (1, 2))
        for folder in (old, fresh):
            folder.mkdir()
            (folder / "xysg-ground.npy").write_bytes(b"half")
        week_ago = time.time() - 7 * 86400
        os.utime(old, (week_ago, week_ago))
        self.pack()
        full = lambda _root: (0, 0, 0 if old.exists() else 1 << 40)
        with patch.object(data_pack.shutil, "disk_usage", full):
            self.assertEqual(1, len(game_data.packages()))
        self.assertEqual({"35614636", fresh.name}, {p.name for p in self.home.iterdir()})

    def test_a_pack_in_use_is_not_called_broken(self):
        _, path = self.pack()
        with patch.object(data_pack, "_card", side_effect=PermissionError(13, "占着")), self.assertLogs(data_pack.logger, "WARNING"):
            self.assertEqual([], game_data.packages())
        self.assertIn("占着", data_pack.why())
        self.assertNotIn("坏了", data_pack.why())
        self.assertTrue(data_pack.again(), "对方放手以后，再找一次就行")
        self.assertEqual((1, ""), (len(game_data.packages()), data_pack.why()))

    def test_a_pack_for_a_later_version_of_the_software_is_logged(self):
        self.pack()
        with patch.object(data_pack, "FORMAT", 0), self.assertLogs(data_pack.logger, "WARNING") as logged:
            self.assertEqual([], game_data.packages())
        self.assertIn("把软件更新到最新", data_pack.why())
        self.assertIn("把软件更新到最新", logged.output[0])

    def test_looking_again_works_without_reopening(self):
        self.assertEqual("", data_pack.why())
        self.pack()
        with patch.object(data_pack.shutil, "disk_usage", return_value=(0, 0, 1000)), self.assertLogs(data_pack.logger, "WARNING"):
            self.assertEqual([], game_data.packages())
            self.assertIn("硬盘满了", data_pack.why())
            self.assertFalse(data_pack.again(), "地方还没腾出来")
            self.assertIn("硬盘满了", data_pack.why())
        self.assertIn(data_pack.why(), data_pack.state().words)
        self.assertRegex(data_pack.why(), "再找一次.*重开软件", "按钮在哪都说得通")
        self.assertTrue(data_pack.again())
        self.assertEqual((1, ""), (len(game_data.packages()), data_pack.why()))

    def test_looking_again_is_enough_for_flying_too(self):
        """跑图那边整个会话只问一次有没有真实地面。头一次没装成，再找一次装上了，不能还记着「没有」。"""
        exact_ground.ground_for.cache_clear()
        self.addCleanup(exact_ground.ground_for.cache_clear)
        self.addCleanup(swept.cells_for.cache_clear)
        self.pack()
        with patch.object(data_pack.shutil, "disk_usage", return_value=(0, 0, 1000)), self.assertLogs(data_pack.logger, "WARNING"):
            self.assertIsNone(exact_ground.ground_for("xysg", 15.))
        with patch.object(swept.Cells, "build", side_effect=lambda region, data, edge: data):
            swept.cells_for.cache_clear()
            self.assertIsNone(swept.cells_for("xysg"))
            self.assertTrue(data_pack.again())
            self.assertIsNotNone(swept.cells_for("xysg"))
        self.assertIsNotNone(exact_ground.ground_for("xysg", 15.))

    def test_found_while_he_plays_with_the_watch_on(self):
        """正有一本「看过的地方」在记：等它放手再照新的算，不能一直当没有地形，到重开软件才好。"""
        self.addCleanup(swept.cells_for.cache_clear)
        self.addCleanup(swept.set_live, None)
        self.pack()
        with patch.object(data_pack.shutil, "disk_usage", return_value=(0, 0, 1000)), self.assertLogs(data_pack.logger, "WARNING"):
            data_pack.prepare()
        hand = swept.Tracker("20261222_142800", hand=True)
        with patch.object(swept.Cells, "build", side_effect=lambda region, data, edge: data):
            swept.cells_for.cache_clear()
            self.assertIsNone(swept.cells_for("xysg"))
            swept.set_live(hand)
            self.assertTrue(data_pack.again())
            self.assertTrue(swept.due())
            swept.release(hand)
            self.assertIsNotNone(swept.cells_for("xysg"))

    def test_others_can_tell_it_is_unpacking(self):
        """界面线程看到正在展开就先不问，不然要陪着等十来秒。"""
        self.pack()
        told = []
        with patch.object(data_pack, "install", side_effect=lambda *_: told.append(data_pack.busy())):
            data_pack.prepare()
        self.assertEqual(([True], False), (told, data_pack.busy()))

    def test_old_downloads_are_cleared_away(self):
        self.pack("100", out=self.fetched)
        self.pack("200", out=self.fetched)
        (self.fetched / "别的.zip").write_bytes(b"")
        game_data.packages()
        self.assertEqual({"ok-kibo-data-200.zip", "别的.zip"}, {p.name for p in self.fetched.iterdir()})

    def test_a_broken_pack_leaves_nothing_behind(self):
        _, path = self.pack()
        whole = path.read_bytes()
        for hurt in (whole[:len(whole) // 2], b"not a zip", self._swapped(path)):
            path.write_bytes(hurt)
            with self.subTest(len(hurt)), self.assertRaises(data_pack.Trouble) as caught:
                data_pack.install(path, self.home)
            self.assertRegex(str(caught.exception), "[。]$")
            self.assertNotRegex(str(caught.exception), "[A-Za-z]{4,}")
            self.assertEqual([], list(self.home.iterdir()))
        with self.assertLogs(data_pack.logger, "WARNING"):
            self.assertEqual([], game_data.packages(), "坏了就当没有，不能让软件打不开")
        self.assertIn("数据包坏了", data_pack.state().words, "为什么没有，要告诉用户")

    def _swapped(self, path):
        """里面一个文件被换过：压缩没坏，只是和清单对不上。"""
        fake = self.dir / "fake.zip"
        with zipfile.ZipFile(path) as old, zipfile.ZipFile(fake, "w") as new:
            for name in old.namelist():
                raw = bytearray(old.read(name))
                if name == "xysg/ground":
                    raw[5] ^= 1
                new.writestr(name, bytes(raw))
        return fake.read_bytes()

    def test_from_a_later_format_is_not_guessed_at(self):
        _, path = self.pack()
        with patch.object(data_pack, "FORMAT", 0), self.assertRaisesRegex(data_pack.Trouble, "软件"):
            data_pack.install(path, self.home)

    def test_full_disk_says_so(self):
        _, path = self.pack()
        with patch.object(data_pack.shutil, "disk_usage", return_value=(0, 0, 1000)), self.assertRaisesRegex(data_pack.Trouble, "硬盘.*MB"):
            data_pack.install(path, self.home)
        self.assertEqual([], list(self.home.iterdir()))

    def test_asks_only_once_a_session(self):
        self.pack()
        with patch.object(data_pack, "install", side_effect=data_pack.Trouble("坏了。")) as install, self.assertLogs(data_pack.logger, "WARNING"):
            for _ in range(5):
                self.assertEqual([], game_data.packages())
        self.assertEqual(1, install.call_count)

    def test_two_threads_unpack_it_once(self):
        self.pack()
        found = []
        threads = [threading.Thread(target=lambda: found.append(len(game_data.packages()))) for _ in range(4)]
        with patch.object(data_pack, "install", side_effect=data_pack.install) as install:
            for t in threads: t.start()
            for t in threads: t.join()
        self.assertEqual([1] * 4, found)
        self.assertEqual(1, install.call_count)

    def test_other_places_are_not_filled(self):
        """指定了别的文件夹的（测试、工具）照旧只看那里。"""
        self.pack()
        elsewhere = self.dir / "别处"
        self.assertEqual([], game_data.packages(elsewhere))
        self.assertFalse(elsewhere.exists())

    def test_downloaded_pack_wins_when_it_is_newer(self):
        self.pack("100")
        self.pack("200", out=self.fetched)
        self.assertEqual([200], [v for v, *_ in game_data.packages()])


class KeepTest(Folder):
    """展开来的文件夹里，用户自己放的、自己重做的，换包、出错、断电都不能丢。"""

    def setUp(self):
        super().setUp()
        self.folder = self.home / "35614636"
        waits = patch.object(data_pack, "WAITS", (.01,) * 3)
        waits.start()
        self.addCleanup(waits.stop)

    def reopen(self):
        """关掉软件再打开。"""
        data_pack._tried.clear()
        game_data._load.cache_clear()
        return len(game_data.packages())

    def mine(self):
        """用户的四样：小图、重做过的表、子文件夹里的、只读的。返回 {在哪: 内容}。"""
        files = {"home_icons.npz": b"icons", "petbox.json": '{"谁做的": "我"}'.encode(), "备份/battle.json": b"{}", "我的说明.txt": "别动".encode()}
        for name, raw in files.items():
            path = self.folder / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(raw)
        (self.folder / "我的说明.txt").chmod(stat.S_IREAD)
        self.addCleanup(lambda: [p.chmod(stat.S_IWRITE) for p in self.dir.rglob("我的说明.txt")])
        return files

    def kept(self, files, folder=None):
        for name, raw in files.items():
            path = (folder or self.folder) / name
            self.assertEqual(raw, path.read_bytes() if path.exists() else None, name)

    def test_tables_remade_here_stay(self):
        """重做的、手改的都算用户的。手改时写错了一个逗号、用记事本存成带文件头标记的，也留着让他自己改。"""
        for raw in ('{"谁做的": "我", "kind": "包"}'.encode(), '{"谁做的": "我"'.encode(), b"\xef\xbb\xbf{}"):
            shutil.rmtree(self.folder, ignore_errors=True)          # 每一种都从刚展开来的改起：改过一次的，单子上已经划掉了
            self.pack(petbox='{"kind": "包"}')
            self.reopen()
            (self.folder / "petbox.json").write_bytes(raw)
            with self.subTest(raw):
                self.assertEqual((1, 1), (self.reopen(), self.reopen()))
                self.assertEqual(raw, (self.folder / "petbox.json").read_bytes())
                self.pack(petbox='{"kind": "包的新版"}')
                self.assertEqual(1, self.reopen())
                self.assertEqual(raw, (self.folder / "petbox.json").read_bytes(), "包出了更好的，也以用户的为准")

    def test_my_own_map_made_over_the_pack_is_mine(self):
        """先由包展开过，后来自己做了整套地形装进同一个文件夹：旁边还留着包的单子，也不能再当成包的。有一个坏了也一样，留着让他自己修。"""
        self.pack()
        self.reopen()
        for p in native(self.dir / "own", seed=5).iterdir():
            shutil.copy2(p, self.folder / p.name)
        for hurt in (False, True):
            if hurt:
                (self.folder / "xysg-flags.npy").write_bytes(b"short")
            before = inside(self.folder)
            with self.subTest(hurt=hurt):
                self.assertEqual(0 if hurt else 1, self.reopen())
                self.assertEqual(before, inside(self.folder))

    def test_a_better_pack_moves_in_around_my_things(self):
        self.pack(petbox="{}")
        self.reopen()
        files = self.mine()
        self.pack(petbox="{}", home='{"新": 1}')
        self.assertEqual((1, 1), (self.reopen(), self.reopen()))
        self.assertTrue((self.folder / "home.json").exists(), "换上了")
        self.kept(files)
        self.assertEqual([self.folder], list(self.home.iterdir()))

    def test_a_newer_game_leaves_my_things_in_the_old_folder(self):
        self.pack("100", petbox="{}", home="{}")
        self.folder = self.home / "100"
        self.reopen()
        files = self.mine()
        self.pack("200", petbox="{}")
        self.assertEqual(1, self.reopen())
        self.kept(files)
        self.assertEqual(set(files), {p.relative_to(self.folder).as_posix() for p in self.folder.rglob("*") if p.is_file()}, "包展开来的收走了")

    def test_a_newer_game_leaves_a_map_i_made_over_the_pack_whole(self):
        """自己做的整套地形装在包展开过的文件夹里，还有几个文件和包的一样。游戏更新、来了新包，也不能照着那张旧单子把它拆掉。"""
        self.pack("100", petbox="{}")
        self.folder = self.home / "100"
        self.reopen()
        for p in native(self.dir / "own", "100", seed=5).iterdir():
            shutil.copy2(p, self.folder / p.name)
        before = inside(self.folder)
        self.pack("200")
        self.assertEqual(2, self.reopen())
        self.assertEqual(before, inside(self.folder))

    def test_when_the_new_one_cannot_move_in_the_old_one_goes_back(self):
        """头一次改名成了，紧接着第二次被挡住：以前用户的东西只剩在临时文件夹里，过一天就被当垃圾收掉。"""
        self.pack(petbox="{}")
        self.reopen()
        files, move = self.mine(), os.replace
        old = time.time() - 7 * 86400
        os.utime(self.folder, (old, old))
        self.pack(petbox="{}", home="{}")

        def held(path, to):
            if Path(path).name.startswith("_unpacking-35614636"):
                raise PermissionError(5, "占着")
            move(path, to)
        with patch.object(os, "replace", held), self.assertLogs(data_pack.logger, "WARNING"):
            self.assertEqual(1, self.reopen(), "原来那份照样能用")
        self.assertIn("占着", data_pack.why())
        self.kept(files)
        self.assertEqual([self.folder], list(self.home.iterdir()))
        self.assertEqual((1, 1), (self.reopen(), self.reopen()))
        self.assertTrue((self.folder / "home.json").exists())
        self.kept(files)

    def test_a_power_cut_between_the_two_moves_loses_nothing(self):
        class PowerCut(BaseException):
            pass
        for gone in (False, True):
            for p in self.home.rglob("我的说明.txt"):
                p.chmod(stat.S_IWRITE)
            shutil.rmtree(self.home, ignore_errors=True)
            self.pack(petbox="{}")
            self.reopen()
            files, move = self.mine(), os.replace
            old = time.time() - 7 * 86400
            os.utime(self.folder, (old, old))
            _, path = self.pack(petbox="{}", home="{}")

            def cut(path, to):
                if Path(path).name.startswith("_unpacking-35614636"):
                    raise PowerCut
                move(path, to)
            with self.subTest(pack_gone=gone):
                with patch.object(os, "replace", cut), self.assertRaises(PowerCut):
                    self.reopen()
                self.assertFalse(self.folder.exists())
                if gone:
                    path.unlink()
                self.assertEqual((1, 1), (self.reopen(), self.reopen()))
                self.kept(files)

    def test_my_files_are_really_on_the_disk_before_the_old_ones_go(self):
        """刚拷过去就蓝屏的话，会留下大小对、里面全是零的文件，这时原来的那份已经删了。"""
        self.pack(petbox="{}")
        self.reopen()
        files = self.mine()
        self.pack(petbox="{}", home="{}")
        flushed, left, move = set(), [], os.replace

        def replace(path, to):
            if Path(to) == self.folder:
                left.append({p.relative_to(path).as_posix() for p in Path(path).rglob("*") if p.is_file() and p.stat().st_ino not in flushed})
            move(path, to)
        with patch.object(os, "fsync", lambda handle: flushed.add(os.fstat(handle).st_ino)), patch.object(os, "replace", replace):
            self.assertEqual(1, self.reopen())
        self.assertEqual([set()], left, "换名字以前每个文件都要落盘")
        self.kept(files)

    def test_my_own_list_of_places_does_not_hide_the_pack(self):
        """只留了一份自己的传送点表：以前清单对不上，包展开了也等于没装，每次打开都白展开一遍。"""
        self.folder.mkdir()
        (self.folder / "places.json").write_text('{"xysg": []}', encoding="utf-8")
        self.pack()
        self.assertEqual(1, self.reopen())
        self.assertEqual('{"xysg": []}', (self.folder / "places.json").read_text(encoding="utf-8"))
        with patch.object(data_pack, "install", side_effect=AssertionError("不该再展开一遍")):
            self.assertEqual(1, self.reopen())

    def test_a_list_broken_once_does_not_freeze_the_tables(self):
        """单子蓝屏坏过一次，分不清哪些是包的。和包里一模一样的还算包的，以后跟着包换新。"""
        self.pack(petbox='{"kind": "旧"}')
        self.reopen()
        (self.folder / "pack.json").write_bytes(b"\0" * 9)
        self.assertEqual(1, self.reopen())
        self.pack(petbox='{"kind": "新"}')
        self.assertEqual(1, self.reopen())
        self.assertIn("新", (self.folder / "petbox.json").read_text(encoding="utf-8"))


class WordsTest(Folder):
    """有没有数据、和游戏对不对得上，说成人话。"""

    def told(self, seen):
        with patch.object(data_pack.game_version, "last_seen", return_value=seen):
            return data_pack.state()

    def test_other_servers(self):
        """外服的地形核对过的不提；没核对过的说会飞高一点，不说谁新谁旧。"""
        self.pack("200")
        self.assertEqual(1, len(game_data.packages()))
        for lang, name in (("ja", "日服"), ("zh-TW", "繁中服")):
            with patch.object(data_pack.game_version, "server", return_value=lang), patch.object(data_pack.game_version, "ground", return_value="same") as ground:
                self.assertEqual(("fits", "", 300), (self.told(300).kind, self.told(300).words, self.told(300).game), "看过版本的，设置里不能还说「打开过一次才知道」")
                ground.assert_called_with(lang)
                ground.return_value = "unknown"
                away = self.told(300)
                self.assertEqual("abroad", away.kind)
                for word in (name, "没核对过", "照样", "飞高一点", "在旁边看着"):
                    self.assertIn(word, away.words)
                self.assertNotRegex(away.words, r"\d{3,}|[A-Za-z]|更新")
                self.assertNotEqual(away, self.told(301), "又换了一版的，点过「知道了」也要再说")

    def test_four_cases(self):
        nothing = self.told(None)
        self.assertEqual("none", nothing.kind)
        self.assertIn("没有游戏数据", nothing.words)
        self.pack("200")
        self.assertEqual("none", self.told(200).kind, "这次打开软件已经看过一遍了，下次打开才装")
        data_pack._tried.clear()
        self.assertEqual(("fits", ""), (self.told(200).kind, self.told(200).words))
        self.assertEqual("fits", self.told(None).kind, "没见过游戏版本就不吓唬人")
        old, ahead = self.told(300), self.told(100)
        self.assertEqual(("old", "ahead"), (old.kind, ahead.kind))
        self.assertRegex(old.words, "游戏更新.*照样能用.*可能会撞上")
        self.assertRegex(ahead.words, "照样能用")
        for one in (nothing, old, ahead):
            self.assertNotRegex(one.words, r"\d{6,}|[A-Za-z]", "版本号和英文不给用户看")
        self.assertIn("软件更新以后会自己换上新资料", old.words)
        with patch.object(data_pack, "why", return_value="硬盘满了，腾出地方以后再找一次，或者重开软件。"):
            stuck = self.told(300)                            # 新的一份已经带来了，只是没装上：说真正的缘故，别叫他干等
        self.assertEqual("old", stuck.kind)
        self.assertIn("没装上：硬盘满了", stuck.words)
        self.assertNotIn("软件更新以后会自己", stuck.words)


# ---- 数值表 ----
TEXTS = [["【普攻】至多五段攻击，造成至多380%攻击力的火属性伤害。\n【重击】第二段造成6次15%攻击力的木属性伤害，可获得1枚火印记。\n【闪击】造成48%攻击力的火属性伤害。",
          "【星鸣技】抛出烟花，造成105%攻击力的火属性伤害。获得1枚火印记。下次施放第二段重击可获得1枚火印记。",
          "【星决技】造成七段390%攻击力的火属性伤害，可消耗2枚地印记或2枚木印记。\n施放后，全队超限强度提高24%，持续15秒。",
          "【星携技】离场时触发。\n造成130%攻击力的木属性伤害。拥有2枚火印记及以上时再次获得1枚上次获得的印记。\n【极限反击】造成90%攻击力的火属性伤害。",
          "全队火属性伤害与木属性伤害提高10%，可叠加2层。敌方防御力降低8%。"],
         ["【普攻】造成60%攻击力的水属性伤害。", "【星鸣技】造成60%攻击力的水属性伤害。", "【星决技】没有伤害。", "【星携技】入场时触发。", "", ""]]


def battle_book():
    person = lambda i, texts, job: {"id": i, "name": f"某{i}", "element": "火", "sub_element": "木", "profession": job, "swap": "留场", "tags": ["印记添加"],
                                    "skills": texts, "kibo": [["火印记辅助", 7]], "own_kibo": None}
    return {"schema": 1, "version": "1", "restraint": {"火": {"木": 2500}}, "hero_attack": [1] * 100, "spirit_attack": [1] * 100, "rank_attack": 3,
            "enemy_hp": {rank: [1.] * 100 for rank in battle_data.RANKS}, "pressure": [.9] * 9,
            "characters": [person(1, TEXTS[0], "爆发"), person(2, TEXTS[1], "辅助")],
            "kibo": [{"id": 7, "name": "甲", "elements": ["火"], "role": "辅助", "catchable": True, "how": "可前往新芽山谷-某某林寻找",
                      "skills": ["恢复友方全体生命值。使水属性友方获得的治疗效果提高。使友方全体获得1枚水印记。"]},
                     {"id": 8, "name": "乙", "elements": ["风"], "role": "输出", "catchable": False, "how": "由甲进化",
                      "skills": ["使敌方受到的风属性伤害提高5%，全队攻击力提高3%。"]}],
            "enemies": [{"id": 5, "name": "丙", "rank": "首领", "elements": ["木"], "stance": True}],
            "stages": [{"id": 9, "name": "某关", "kind": "周常", "level": 60, "advice": ["火"], "enemies": [[5, 1]]}], "trial_teams": [[1, 2, 1]]}


class TablesTest(Folder):
    def test_battle_keeps_the_facts_and_drops_the_sentences(self):
        raw = battle_book()
        made = builder.battle(json.loads(json.dumps(raw)))
        old, new = battle_data.BattleData(raw), battle_data.BattleData(made)
        self.assertEqual(old.characters, new.characters)
        self.assertEqual({k: v.gives for k, v in old.kibo.items()}, {k: v.gives for k, v in new.kibo.items()})
        self.assertEqual({s.id: (s.name, s.level, s.enemies) for s in old.stages.values()}, {s.id: (s.name, s.level, s.enemies) for s in new.stages.values()})
        text = json.dumps(made, ensure_ascii=False)
        for line in ("至多五段", "抛出烟花", "恢复友方全体", "可前往", "trial_teams"):
            self.assertNotIn(line, text)
        self.assertIn("新芽山谷·某某林", new.kibo[7].how)
        self.assertIn("甲", new.kibo[8].how)
        for root, book in ((self.dir / "a", raw), (self.dir / "b", made)):
            (root / "1").mkdir(parents=True)
            (root / "1" / "battle.json").write_text(json.dumps(book, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(fights.mains(self.dir / "a"), fights.mains(self.dir / "b"))

    def test_a_fact_that_would_be_lost_stops_the_build(self):
        with patch.object(builder, "facts", side_effect=lambda who: {**who, "skills": [""] * 6}), self.assertRaisesRegex(ValueError, "某1"):
            builder.battle(battle_book())

    def test_growth_and_the_rest_lose_only_notes_for_developers(self):
        raw = {"meta": {"schema": 1, "version": "1", "source": "H:/本机/某处", "built_beijing": "x"}, "items": {"3:1": {"name": "红石"}},
               "factors": {"1": {"name": "机敏·普通", "text": "自身暴击率提高6.7%，造成的暴击伤害提高2%。该因子效果在奇波对决中不生效。", "fruit": "3:1"},
                           "2": {"name": "怪", "text": "一段看不懂的话。", "fruit": ""}}}
        made = builder.growth(json.loads(json.dumps(raw)))
        self.assertEqual({"schema": 1, "version": "1"}, made["meta"])
        self.assertEqual(raw["items"], made["items"])
        self.assertEqual("暴击率提高 6.7%、暴击伤害提高 2%", made["factors"]["1"]["text"])
        self.assertEqual("", made["factors"]["2"]["text"])
        home = builder.plain({"kind": "home", "schema": 1, "version": "1", "tables": {"a": "f" * 32}, "built_beijing": "x", "source": "y", "levels": [1]})
        self.assertEqual({"kind": "home", "schema": 1, "version": "1", "levels": [1]}, home)

    def library(self, path):
        entry = [("技能", "11", "快打", "阿木的普攻", ["【普攻】一大段说明文字。", "升到 9 级：普攻 1%→2%"], {"role": "普攻"}),
                 ("角色", "1", "阿木", "火属性，猛攻", ["普攻「快打」", "官方推荐带：甲", "被动：一大段说明文字。", "普攻：【普攻】一大段说明文字。"], {"moves": [{"role": "普攻"}]}),
                 ("奇波", "7", "甲", "火属性", ["进化：甲", "野外没有它的刷新点。暂未发现该奇波，去探索一下吧", "专属技「冲」：一大段说明文字。（冷却 24 秒，要 100 能量）",
                                             "特性「勇」：一大段说明文字。", "官方推荐因子：好胜"], {"hint": "暂未发现该奇波，可通过奇波蛋孵化获得", "line": [{"code": "7", "name": "甲"}]}),
                 ("材料", "3:1", "红石", "道具", ["一大段说明文字。", "游戏里写的途径：家园-铺子"], {"official": ["家园-铺子"]}),
                 ("机制", "topic1", "印记", "游戏里的教程", ["一大段说明文字"], {}), ("效果", "buff1", "灼烧", "战斗里的状态", ["一大段说明文字"], {}),
                 ("机制", "属性克制", "属性克制", "哪种属性打哪种更疼", ["火克木。克制时伤害 +25%", "一大段说明文字"], {"beats": {}}),
                 ("关卡", "9", "某关", "周常", ["敌人：丙"], {})]
        with closing(sqlite3.connect(path)) as con:
            from tools import build_knowledge
            con.executescript(build_knowledge.TABLES)
            con.executemany("INSERT INTO meta VALUES(?, ?)", {"schema": "1", "version": "1", "built_beijing": "x", "missing": "[]"}.items())
            for i, (kind, code, name, brief, lines, data) in enumerate(entry, 1):
                con.execute("INSERT INTO entry VALUES(?,?,?,?,?,?,?,?,?)", (i, kind, code, name, brief, json.dumps(lines, ensure_ascii=False),
                                                                           json.dumps(data, ensure_ascii=False), f"{kind}:{code}", knowledge.norm(name + brief + "".join(lines))))
                con.execute("INSERT INTO alias VALUES(?, ?)", (knowledge.norm(name), i))
            con.execute("INSERT INTO odds VALUES('pet:7', '甲', '{\"普通\": 99, \"闪光\": 1}', '{\"普通\": 99, \"闪光\": 1}')")
            con.commit()

    def test_library_answers_without_the_game_texts(self):
        folder = self.home / "1"
        folder.mkdir()
        self.library(self.dir / "old.sqlite")
        (folder / "knowledge.sqlite").write_bytes(builder.library(self.dir / "old.sqlite"))
        self.assertNotIn("一大段说明文字".encode(), (folder / "knowledge.sqlite").read_bytes())
        ask = lambda name, kind="": knowledge.lookup(name, kind, True, root=self.home)
        self.assertIn("升到 9 级", ask("快打")["summary"])
        self.assertIn("没有随软件带", ask("快打")["summary"])
        self.assertIn("官方推荐带：甲", ask("阿木")["summary"])
        kibo = ask("甲", "奇波")["summary"]
        self.assertIn("专属技「冲」（冷却 24 秒，要 100 能量）", kibo)
        self.assertIn("特性「勇」", kibo)
        self.assertNotIn("去探索一下", kibo)
        self.assertIn("家园-铺子", ask("红石")["summary"])
        self.assertIn("火克木", ask("属性克制")["summary"])
        for name, kind in (("印记", "机制"), ("灼烧", "效果")):
            self.assertRegex(ask(name)["summary"], f"^{name}｜{kind}(.|\n)*没有随软件带", "名字要留着，不然会把别的东西当成它")
        self.assertFalse(knowledge.search("没有随软件带", root=self.home)["ok"], "这句话不算正文，搜不出一大堆")
        self.assertIn("没有随软件带", knowledge.explain("没有的东西", root=self.home)["summary"])
        self.assertEqual("游戏里没写从哪弄", builder.way("暂未发现该奇波，去探索一下吧"))
        self.assertTrue(knowledge.base(self.home).rows("SELECT * FROM odds"))
        self.assertTrue(knowledge.search("敌人 丙", root=self.home)["ok"], "搜索用的那一列也要在")

    def test_paid_things_stop_the_build(self):
        source = native(self.dir / "src")
        (source / "petbox.json").write_text(json.dumps({"species": [{"name": "商城里的某某"}]}, ensure_ascii=False), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "商城"):
            builder.build(source, self.shipped, edges(), REACH, log=lambda *_: None)
        self.assertEqual([], list(self.shipped.iterdir()))

    def test_developer_files_stay_home(self):
        source = native(self.dir / "src")
        for name in ("knowledge.json", "strange.json", "strange_icons.npz"):
            (source / name).write_text("{}", encoding="utf-8")
        (source / "petbox.json").write_text("{}", encoding="utf-8")
        path = builder.build(source, self.shipped, edges(), REACH, log=lambda *_: None)
        with zipfile.ZipFile(path) as pack:
            names = set(pack.namelist())
            told = json.loads(pack.read("manifest.json"))
        self.assertIn("petbox.json", names)
        self.assertFalse(names & {"knowledge.json", "strange.json", "strange_icons.npz"})
        self.assertEqual(names - {"manifest.json"}, set(told["files"]))
        for name, row in told["files"].items():
            self.assertRegex(row["sha256"], r"^[0-9a-f]{64}$", name)
        self.assertNotRegex(json.dumps(told, ensure_ascii=False), r"[A-Z]:[/\\]", "本机路径不能带出去")

    def test_the_same_data_makes_the_same_file(self):
        source = native(self.dir / "src")
        made = [builder.build(source, self.dir / name, edges(), REACH, log=lambda *_: None, when="2026-01-01 00:00").read_bytes() for name in "ab"]
        self.assertEqual(*made)


class PicturesTest(Folder):
    """读画面的小图跟着包走。用户自己重做过的，以用户的为准。"""

    def setUp(self):
        super().setUp()
        self.folder = self.home / "35614636"

    def ship(self, *names, seed=1, when="2026-01-01 00:00", version="35614636"):
        """软件带上一个包，里面有这几样小图，不写就四样都有。返回本机那份。"""
        source = native(self.dir / f"src{len(list(self.dir.glob('src*')))}", version)
        for name in pictures(source, seed) - set(names or pictures(source, seed)):
            (source / name).unlink()
        builder.build(source, self.shipped, edges(), REACH, log=lambda *_: None, when=when)
        return source

    def bare(self):
        """以前那种没有小图的包。"""
        source = native(self.dir / "bare")
        builder.build(source, self.shipped, edges(), REACH, log=lambda *_: None, when="2025-01-01 00:00")

    def reopen(self):
        data_pack._tried.clear()
        game_data._load.cache_clear()
        return len(game_data.packages())

    def mine(self, name, number):
        """用户自己做的一份。"""
        np.savez_compressed(self.folder / name, mine=number)

    def readable(self):
        """四个读画面的模块都读得进来。"""
        from src.kibo import capture_plan
        from src.kibo.growth import read as growth
        from src.kibo.home import read as home
        from src.kibo.petbox import read as petbox
        self.addCleanup(home.load_icons.cache_clear)
        home.load_icons.cache_clear()
        return [capture_plan.faces(self.home), growth.load(self.home).icons, home.load_icons(self.home), petbox.load_icons(self.home)]

    def test_a_new_computer_can_read_the_screen(self):
        source = self.ship()
        self.assertEqual(1, self.reopen())
        faces, goods, homes, pets = self.readable()
        for one in (faces, goods, homes, pets):
            self.assertIsNotNone(one)
        for name in ("capture", "home", "petbox"):
            self.assertEqual((source / f"{name}_icons.npz").read_bytes(), (self.folder / f"{name}_icons.npz").read_bytes(), name)

    def test_paid_goods_are_left_out_and_the_rest_still_match_their_pictures(self):
        """名字带付费的词的、自己挑角色的那种都不带；和它共用一张图的也不带，不然会把它认成蓝石。"""
        source = self.ship()
        self.reopen()
        with np.load(source / "growth_icons.npz") as old:
            first, last, gears = old["items"][0], old["items"][4], old["gears"]
        icons = self.readable()[1]
        self.assertEqual((("3:1",), ("3:6",)), icons.keys)
        self.assertEqual({"3:1": ("红石", 1, 32), "3:6": ("白石", 1, 32)}, icons.info)
        np.testing.assert_array_equal([first, last], icons.items)
        np.testing.assert_array_equal(gears, icons.gears)
        self.assertEqual(("9001",), icons.gear_ids)

    def test_who_had_the_old_pack_gets_the_pictures_too(self):
        self.bare()
        self.reopen()
        self.assertEqual([], list(self.folder.glob("*_icons.npz")))
        self.ship()
        self.assertEqual((1, 1), (self.reopen(), self.reopen()))
        self.assertEqual(4, len(list(self.folder.glob("*_icons.npz"))))
        self.assertFalse(data_pack._mine(self.folder))

    def test_pictures_i_made_stay_and_the_others_follow_the_pack(self):
        """以前自己做了一份放在旧包旁边的、包装好以后又重做的，都留着；没动过的跟着包换新。"""
        self.bare()
        self.reopen()
        self.mine("home_icons.npz", 7)
        self.ship()
        self.reopen()
        self.mine("petbox_icons.npz", 8)
        self.reopen()
        old = (self.folder / "capture_icons.npz").read_bytes()
        source = self.ship(seed=2, when="2026-02-02 00:00")
        self.assertEqual((1, 1), (self.reopen(), self.reopen()))
        self.assertEqual([7, 8], [int(np.load(self.folder / name)["mine"]) for name in ("home_icons.npz", "petbox_icons.npz")])
        self.assertNotEqual(old, (self.folder / "capture_icons.npz").read_bytes())
        self.assertEqual((source / "capture_icons.npz").read_bytes(), (self.folder / "capture_icons.npz").read_bytes())
        self.assertLessEqual({"capture_icons.npz", "growth_icons.npz"}, set(data_pack._unpacked(self.folder)))
        self.assertFalse({"home_icons.npz", "petbox_icons.npz"} & set(data_pack._unpacked(self.folder)), "用户的不在包的单子上")

    def test_the_same_pictures_made_here_count_as_the_packs(self):
        """自己先做过一份、和包里一字不差的，以后跟着包换新，不会一直停在旧的。"""
        self.bare()
        self.reopen()
        source = self.ship()
        shutil.copy2(source / "home_icons.npz", self.folder / "home_icons.npz")
        self.reopen()
        self.assertIn("home_icons.npz", data_pack._unpacked(self.folder))

    def test_broken_pictures_are_replaced(self):
        """蓝屏以后全是零、后半截没了、中间坏了一块的：谁也不会想留。单子上没有的（以前自己做的）也一样。"""
        self.ship()
        self.reopen()
        path = self.folder / "home_icons.npz"
        whole = path.read_bytes()
        middle = bytearray(whole)
        middle[len(whole) // 2] ^= 255
        for listed in (True, False):
            for hurt in (b"\0" * len(whole), whole[:len(whole) // 2], bytes(middle)):
                with self.subTest(size=len(hurt), listed=listed):
                    path.write_bytes(hurt)
                    if not listed:
                        card = json.loads((self.folder / "pack.json").read_text(encoding="utf-8"))
                        card["files"].pop("home_icons.npz", None)
                        (self.folder / "pack.json").write_text(json.dumps(card), encoding="utf-8")
                    (self.folder / "xysg-flags.npy").write_bytes(b"short")          # 有别的坏了，要重装
                    self.assertEqual(1, self.reopen())
                    self.assertEqual(whole, path.read_bytes())

    def test_a_newer_game_takes_the_old_pictures_away(self):
        self.folder = self.home / "100"
        self.ship(version="100")
        self.reopen()
        self.mine("petbox_icons.npz", 9)
        self.ship(version="200")
        self.reopen()
        self.assertEqual(["petbox_icons.npz"], [p.name for p in self.folder.iterdir()])

    def test_missing_pictures_are_said_out_loud(self):
        """本机缺一样，包照出，可是要说：装了它的人那几页读不了。坏的不许装进去。"""
        source, said = native(self.dir / "src"), []
        pictures(source)
        (source / "home_icons.npz").unlink()
        builder.build(source, self.dir / "out", edges(), REACH, log=said.append)
        self.assertRegex("\n".join(said), "没有 home_icons.npz")
        self.assertRegex("\n".join(said), "去掉.*一大袋礼包、旅伴邀约·某某、蓝石、和蓝石共用一张图的礼包")
        (source / "petbox_icons.npz").write_bytes((source / "petbox_icons.npz").read_bytes()[:-500])
        with self.assertRaises((ValueError, OSError, zipfile.BadZipFile)):
            builder.build(source, self.dir / "out2", edges(), REACH, log=said.append)
        self.assertFalse((self.dir / "out2").exists())


# ---- 下载 ----
class Shop(ThreadingHTTPServer):
    """假的下载站：会断、会不认「从中间接着下」、会找不到。"""
    daemon_threads = True

    def __init__(self, body):
        super().__init__(("127.0.0.1", 0), _Counter)
        self.body, self.asked, self.cut, self.ranges, self.status, self.lie = body, [], 0, True, 200, None
        threading.Thread(target=self.serve_forever, args=(.01,), daemon=True).start()

    def close(self):
        self.shutdown()
        self.server_close()

    def url(self, name="a"):
        return f"http://127.0.0.1:{self.server_address[1]}/{name}"


class _Counter(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        shop, wanted = self.server, self.headers.get("Range")
        shop.asked.append((self.path, wanted, self.headers.get("User-Agent")))
        if shop.status != 200 or self.path == "/404":
            self.send_error(shop.status if shop.status != 200 else 404)
            return
        body, begin = shop.lie or shop.body, 0
        if wanted and shop.ranges:
            begin = int(re.fullmatch(r"bytes=(\d+)-", wanted)[1])
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {begin}-{len(body) - 1}/{len(body)}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(body) - begin))
        self.end_headers()
        piece = body[begin:begin + shop.cut] if shop.cut else body[begin:]
        shop.cut = 0
        self.wfile.write(piece)


class FetchTest(Folder):
    def setUp(self):
        super().setUp()
        self.body = bytes(range(256)) * 2000
        self.shop = Shop(self.body)
        self.addCleanup(self.shop.close)
        patcher = patch.object(data_pack, "WAIT_S", 0.)
        patcher.start()
        self.addCleanup(patcher.stop)

    def source(self, *names, **changes):
        row = dict(version="35614636", bytes=len(self.body), sha256=hashlib.sha256(self.body).hexdigest(), urls=tuple(map(self.shop.url, names or ("a",))))
        return data_pack.Source(**{**row, **changes})

    def test_no_address_means_no_download(self):
        """放哪里主人还没定：没有地址就一个请求都不发，界面也不该有按钮。"""
        self.assertEqual((), data_pack.SOURCE.urls)
        self.assertFalse(data_pack.can_fetch())
        with patch.object(data_pack.urllib.request, "build_opener") as opener, self.assertRaisesRegex(data_pack.Trouble, "还没有"):
            data_pack.fetch()
        opener.assert_not_called()

    def test_real_addresses_must_be_encrypted(self):
        self.assertTrue(all(url.startswith("https://") for url in data_pack.SOURCE.urls))
        with self.assertRaisesRegex(data_pack.Trouble, "网址"):
            data_pack.fetch(self.source(urls=("http://example.com/a",)))
        self.assertEqual([], self.shop.asked)

    def test_downloads_and_reports_progress(self):
        seen = []
        path = data_pack.fetch(self.source(), progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(self.body, path.read_bytes())
        self.assertEqual("ok-kibo-data-35614636.zip", path.name)
        self.assertEqual((len(self.body), len(self.body)), seen[-1])
        self.assertEqual(sorted(seen), seen)
        self.assertEqual([path], list(self.fetched.iterdir()), "半截的要收掉")
        data_pack.fetch(self.source())
        self.assertEqual(1, len(self.shop.asked), "已经下好的不再下")

    def test_goes_on_from_where_it_broke(self):
        self.shop.cut = 100_000
        path = data_pack.fetch(self.source())
        self.assertEqual(self.body, path.read_bytes())
        self.assertEqual([None, "bytes=100000-"], [r for _, r, _ in self.shop.asked])

    def test_picks_up_after_the_software_was_closed(self):
        (self.fetched / "ok-kibo-data-35614636.zip.part").write_bytes(self.body[:5000])
        data_pack.fetch(self.source())
        self.assertEqual(["bytes=5000-"], [r for _, r, _ in self.shop.asked])

    def test_a_site_that_cannot_resume_starts_over(self):
        self.shop.ranges = False
        (self.fetched / "ok-kibo-data-35614636.zip.part").write_bytes(b"other" * 1000)
        self.assertEqual(self.body, data_pack.fetch(self.source()).read_bytes())

    def test_next_address_when_one_is_gone(self):
        self.assertEqual(self.body, data_pack.fetch(self.source("404", "b")).read_bytes())
        self.assertEqual(["/404", "/b"], [p for p, *_ in self.shop.asked])

    def test_wrong_file_is_thrown_away(self):
        for lie in (self.body[:-1] + b"x", self.body + b"more", self.body[:-9]):
            with self.subTest(len(lie)):
                self.shop.lie = lie
                with self.assertRaisesRegex(data_pack.Trouble, "对不上|没下完|不是这个文件"):
                    data_pack.fetch(self.source())
                self.assertFalse((self.fetched / "ok-kibo-data-35614636.zip").exists())
        self.shop.lie = None
        self.assertEqual(self.body, data_pack.fetch(self.source()).read_bytes(), "上次留下的错东西不能碍事")

    def test_failures_are_said_plainly(self):
        gone = Shop(b"")
        gone.close()
        with patch.object(data_pack, "TRIES", 1), self.assertRaises(data_pack.Trouble) as caught:
            data_pack.fetch(self.source(urls=(gone.url(),)))
        self.assertRegex(str(caught.exception), "网.*。$")
        self.assertNotRegex(str(caught.exception), "[A-Za-z]")

    def test_site_troubles_are_said_plainly(self):
        for status, words in ((404, "找不到"), (503, "忙"), (403, "不让下")):
            self.shop.status = status
            with self.subTest(status), self.assertRaisesRegex(data_pack.Trouble, words):
                data_pack.fetch(self.source())

    def test_can_be_stopped_and_keeps_what_it_has(self):
        beat = iter([False, True])
        with patch.object(data_pack, "PIECE", 1000), self.assertRaises(data_pack.Stopped):
            data_pack.fetch(self.source(), stop=lambda: next(beat, True))
        part = self.fetched / "ok-kibo-data-35614636.zip.part"
        self.assertTrue(0 < part.stat().st_size < len(self.body))
        self.assertEqual(self.body, data_pack.fetch(self.source()).read_bytes())


# ---- 两套整图路线 ----
class RoutesTest(unittest.TestCase):
    """录制的那套不用地形也能飞；自动排好的那套没有真实地形就飞不准。换来换去，用户自己的不能丢。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now, self.said = self.root / "user_data" / "routes", []
        self.recorded = self.ship("full", 2, lambda i: {"name": f"录{i}", "actions": [i]})
        self.designed = self.ship("designed", 4, lambda i: {"name": f"排{i}", "replay": True, "mesh_metadata": {"planner": "route_design"}})

    def ship(self, kind, count, make):
        folder = self.root / "assets" / "routes" / kind
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(1, count + 1):
            (folder / f"full-fls-{i:02d}.json").write_bytes(json.dumps(make(i), ensure_ascii=False, indent=2).encode())
        return folder

    def put(self, make, count, newline="\n"):
        self.now.mkdir(parents=True, exist_ok=True)
        for i in range(1, count + 1):
            (self.now / f"full-fls-{i:02d}.json").write_bytes(json.dumps(make(i), ensure_ascii=False, indent=2).replace("\n", newline).encode())

    def go(self, exact):
        """选一次，返回现在用的每段叫什么。"""
        files = pick(self.root, "fls", exact, self.said.append)
        self.assertEqual(sorted(self.now.glob("full-fls-*.json")), files, "只能剩这一套")
        return [json.loads(f.read_text(encoding="utf-8"))["name"] for f in files]

    OLD, NEW = ["录1", "录2"], ["排1", "排2", "排3", "排4"]

    def test_new_computer(self):
        self.assertEqual(self.OLD, self.go(False))
        self.assertEqual(self.NEW, self.go(True), "数据后来才装好，下一趟就换上")
        self.assertEqual(self.OLD, self.go(False), "游戏更新、数据对不上了，换回录制的")
        self.assertEqual(self.NEW, self.go(True))
        self.assertEqual(4, len(self.said), self.said)

    def test_segments_left_over_from_the_last_version_are_not_flown(self):
        """盖着装的，旧版多出来的几段还留在随包那个文件夹里（1.2.5 新芽 9 段、弗利斯 11 段，1.2.6 是 5 段、8 段）：不能接在新的后面飞。"""
        self.assertEqual(self.NEW, self.go(True))
        few = self.ship("designed", 2, lambda i: {"name": f"新{i}", "replay": True})
        for text, names in (('{"fls": 2}', ["新1", "新2"]), ('{"xysg": 2}', ["新1", "新2", "排3", "排4"]), ("坏了", ["新1", "新2", "排3", "排4"]), ("[]", ["新1", "新2", "排3", "排4"]),
                            ('{"fls": 2}', ["新1", "新2"])):
            (few / "segments.json").write_text(text, "utf-8")
            with self.subTest(text):
                self.assertEqual(names, self.go(True))
        self.assertEqual(self.OLD, self.go(False))

    def test_same_choice_says_and_moves_nothing(self):
        self.go(True)
        before, self.said[:] = {p: p.stat().st_mtime_ns for p in self.now.rglob("*")}, []
        self.go(True)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.now.rglob("*")})
        self.assertEqual([], self.said)

    def test_owner_already_flies_the_designed_ones(self):
        """主人的电脑：手动放进去的就是这一套，换行是 CRLF，标记还是录制那套的。"""
        self.go(False)
        for f in self.now.glob("full-fls-*.json"):
            f.unlink()
        self.put(lambda i: json.loads((self.designed / f"full-fls-{i:02d}.json").read_text(encoding="utf-8")), 4, "\r\n")
        before, self.said[:] = {p.name: p.read_bytes() for p in self.now.glob("*.json")}, []
        self.assertEqual(self.NEW, self.go(True))
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.now.glob("*.json")})
        self.assertEqual([], self.said)
        self.assertEqual(self.OLD, self.go(False))
        self.assertEqual(self.NEW, self.go(True))

    def test_upgrade_from_an_older_release(self):
        self.go(False)
        self.ship("full", 3, lambda i: {"name": f"新录{i}", "actions": [i]})
        self.assertEqual(["新录1", "新录2", "新录3"], self.go(False))
        self.assertEqual(self.NEW, self.go(True))
        self.ship("designed", 4, lambda i: {"name": f"再排{i}", "replay": True})
        self.assertEqual([f"再排{i}" for i in range(1, 5)], self.go(True))

    def test_before_there_were_marks(self):
        self.put(lambda i: {"name": f"很老{i}"}, 5)
        self.assertEqual(self.NEW, self.go(True))
        self.assertEqual("很老5", json.loads((self.now / "old" / "full-fls-05.json").read_text(encoding="utf-8"))["name"])

    def test_edited_by_the_user_stays(self):
        self.go(False)
        self.put(lambda i: {"name": f"我改{i}", "actions": [i]}, 2)
        self.assertEqual(["我改1", "我改2"], self.go(False))
        self.assertEqual(["我改1", "我改2"], self.go(True), "录制那种，有没有地形都能飞，不抢")
        self.assertIn("照你的飞", self.said[-1])

    def test_own_designed_routes_step_aside_and_come_back(self):
        """自己放的也是要真实地形的那种：这一趟没有地形，先收起来，有了再放回来。"""
        self.go(True)
        mine = lambda i: {"name": f"我排{i}", "replay": True, "mesh_metadata": {"planner": "route_design"}}
        self.put(mine, 4)
        self.assertEqual([f"我排{i}" for i in range(1, 5)], self.go(True))
        self.assertEqual(self.OLD, self.go(False))
        self.assertIn("收", self.said[-1])
        self.assertEqual(self.OLD, self.go(False))
        self.assertEqual([f"我排{i}" for i in range(1, 5)], self.go(True))
        self.assertEqual([], [p for p in (self.now / "old").rglob("*.json") if "我排" in p.read_text(encoding="utf-8")], "放回来了就不留第二份")

    def test_nothing_put_away_is_ever_overwritten(self):
        for turn in range(3):
            self.put(lambda i: {"name": f"第{turn}次{i}"}, 2)
            (self.now / "full-fls.bundled").unlink(missing_ok=True)
            self.go(False)
        kept = {json.loads(p.read_text(encoding="utf-8"))["name"] for p in (self.now / "old").rglob("*.json")}
        self.assertLessEqual({f"第{turn}次{i}" for turn in range(3) for i in (1, 2)}, kept)

    def test_stopped_halfway_is_finished_next_time(self):
        self.go(False)
        with patch("src.kibo.route_optimizer.shutil.copy2", side_effect=OSError("断电")), self.assertRaises(OSError):
            self.go(True)
        self.assertEqual(self.NEW, self.go(True))

    @staticmethod
    def mine(tag="我排", **more):
        """用户自己放的，也是要真实地形才飞得准的那种。"""
        return lambda i: {"name": f"{tag}{i}", "replay": True, **more}

    def names(self, tag="我排", count=4):
        return [f"{tag}{i}" for i in range(1, count + 1)]

    def old_names(self):
        return [json.loads(p.read_text(encoding="utf-8"))["name"] for p in (self.now / "old").rglob("*.json")]

    def breaks(self, name, turn, error=PermissionError(13, "占着")):
        """第 turn 次叫到它时出错。"""
        real, calls = getattr(route_optimizer, name.partition(".")[0]), []
        real = getattr(real, name.partition(".")[2])

        def run(*args, **kwargs):
            calls.append(args)
            if len(calls) == turn:
                raise error
            return real(*args, **kwargs)
        return patch(f"src.kibo.route_optimizer.{name}", run)

    def test_put_away_halfway_is_not_split_in_two(self):
        """收到一半，有一段正被别的程序占着：以前两边各剩几段，之后飞的是半套，软件还说放回来了。"""
        for turn in range(2, 7):
            with self.subTest(turn=turn):
                shutil.rmtree(self.now, ignore_errors=True)
                self.go(True)
                self.put(self.mine(), 4)
                self.go(True)
                with self.breaks("os.replace", turn, OSError("断电")), self.assertRaises(OSError):
                    self.go(False)
                self.assertEqual(self.OLD, self.go(False))
                self.assertEqual(self.names(), self.go(True))
                self.assertEqual(self.names(), self.go(True))

    def test_put_back_halfway_is_tried_again(self):
        for name, turn in (("shutil.copy2", 3), ("os.replace", 2), ("os.replace", 5)):
            with self.subTest(name, turn=turn):
                shutil.rmtree(self.now, ignore_errors=True)
                self.go(True)
                self.put(self.mine(), 4)
                self.go(True)
                self.go(False)
                with self.breaks(name, turn, OSError("断电")), self.assertRaises(OSError):
                    self.go(True)
                self.assertEqual([self.names(), self.names(), self.OLD, self.names()], [self.go(exact) for exact in (True, True, False, True)])

    def test_a_file_in_use_for_a_moment_is_waited_for(self):
        self.go(True)
        self.put(self.mine(), 4)
        self.go(True)
        with self.breaks("os.replace", 3):
            self.assertEqual(self.OLD, self.go(False))
        with self.breaks("os.replace", 3):
            self.assertEqual(self.names(), self.go(True))

    def test_a_second_set_put_in_after_a_broken_put_away_is_kept_too(self):
        """收到一半断了，用户又把另一套整个放了一遍：接着收的时候，先收着的那几段不能被盖掉。"""
        self.go(True)
        self.put(self.mine("甲"), 4)
        self.go(True)
        with self.breaks("os.replace", 4, OSError("断电")), self.assertRaises(OSError):
            self.go(False)
        self.put(self.mine("乙"), 4)
        self.assertEqual(self.OLD, self.go(False))
        self.assertLessEqual({*self.names("乙")} | {p for p in self.names("甲")[:2]}, set(self.old_names()))
        self.assertEqual(self.names("乙"), self.go(True))

    def test_a_mark_that_cannot_be_read_is_not_a_missing_one(self):
        """标记正被占着读不出来，不能当成从来没放过：那样会把用户的那套当旧的收走。"""
        self.go(True)
        self.put(self.mine(), 4)
        self.go(True)
        real = Path.read_text

        def read(path, *args, **kwargs):
            if path.suffix == ".bundled":
                raise PermissionError(13, "占着")
            return real(path, *args, **kwargs)
        with patch.object(Path, "read_text", read), self.assertRaises(PermissionError):
            self.go(True)
        self.assertEqual(self.names(), self.go(True))

    def test_what_the_owner_put_in_by_hand_leaves_a_copy(self):
        """和随包一字不差的那套，换掉以前在 old 里留一份。留过了就不再留，来回换不会越堆越多。"""
        self.go(False)
        for f in self.now.glob("full-fls-*.json"):
            f.unlink()
        self.put(lambda i: json.loads((self.designed / f"full-fls-{i:02d}.json").read_text(encoding="utf-8")), 4, "\r\n")
        self.assertEqual(self.OLD, self.go(False))
        self.assertEqual(self.NEW, sorted(self.old_names()))
        for exact in (True, False) * 3:
            self.go(exact)
        self.assertEqual(sorted(self.NEW + self.OLD), sorted(self.old_names()))

    def test_going_back_to_the_recorded_ones_stays(self):
        """能贴地飞，却照说明自己换回录制那套：是用户的意思，不能下一趟又换成新排的。中间没有地形的几趟也不算数。"""
        self.go(True)
        for f in self.now.glob("full-fls-*.json"):
            f.unlink()
        self.put(lambda i: {"name": f"录{i}", "actions": [i]}, 2, "\r\n")
        self.assertEqual([self.OLD] * 6, [self.go(exact) for exact in (True, True, False, False, True, True)])
        self.assertIn("照你的飞", self.said[-1])
        self.ship("designed", 4, lambda i: {"name": f"再排{i}", "replay": True})
        self.assertEqual(self.names("再排"), self.go(True), "随包的出了新版照旧换上")

    def newlines(self, style):
        for f in [*self.recorded.iterdir(), *self.designed.iterdir()]:
            f.write_bytes(f.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", style))

    def test_the_same_release_with_other_newlines_is_not_a_new_one(self):
        """同一个提交检出两份，换行可以不一样。以前会当成出了新版，把用户改过的那套收走。"""
        for first, then in ((b"\n", b"\r\n"), (b"\r\n", b"\n")):
            with self.subTest(first):
                shutil.rmtree(self.now, ignore_errors=True)
                self.newlines(first)
                self.go(True)
                self.put(self.mine(), 4)
                self.assertEqual(self.names(), self.go(True))
                self.newlines(then)
                self.assertEqual(self.names(), self.go(True))
                self.assertEqual(self.OLD, self.go(False))
                self.assertEqual(self.names(), self.go(True))

    def test_marks_written_by_the_last_version_still_count(self):
        """以前的标记是照原样的换行算的。主人电脑上的就是用 CRLF 的录制那套算的。"""
        self.newlines(b"\r\n")
        self.go(False)
        digest = hashlib.sha1()
        for f in sorted(self.recorded.iterdir()):
            digest.update(f.name.encode() + f.read_bytes())
        (self.now / "full-fls.bundled").write_text(digest.hexdigest(), encoding="utf-8")
        self.put(lambda i: {"name": f"我改{i}", "actions": [i]}, 2)
        self.assertEqual(["我改1", "我改2"], self.go(False))
        self.assertEqual(["我改1", "我改2"], self.go(True))

    def test_my_recording_with_a_level_stretch_flies_without_terrain(self):
        """玩家自己录的整套，有一小段没按过升降：带着离地高度、低头角度，没有地形也照飞。"""
        self.go(False)
        self.put(lambda i: {"name": f"我录{i}", "replay": True, "horizon": .3, "heights": [{"m": 25.}], "actions": [1] if i != 2 else []}, 4)
        for f in self.now.glob("full-fls-*.json"):           # 软件存的时候，空的那栏不写
            data = json.loads(f.read_text(encoding="utf-8"))
            f.write_text(json.dumps({k: v for k, v in data.items() if v != []}, ensure_ascii=False), encoding="utf-8")
        self.assertEqual([self.names("我录")] * 4, [self.go(exact) for exact in (False, True, False, True)])

    def test_put_away_comes_back_even_without_a_designed_set(self):
        self.go(True)
        self.put(self.mine(), 4)
        self.go(True)
        self.go(False)
        shutil.rmtree(self.designed)
        self.said.clear()
        self.assertEqual([self.names()] * 2, [self.go(True), self.go(True)])
        self.assertIn("放回来", self.said[0])
        self.assertEqual([self.OLD, self.names()], [self.go(False), self.go(True)])

    def test_a_new_release_says_what_happens_to_the_ones_put_away(self):
        """替他收着的那套：录制那套出了新版就挪进 old，要说一声；只是新排的出了新版，有地形了照样放回来飞。"""
        self.go(True)
        self.put(self.mine(), 4)
        self.go(True)
        self.go(False)
        self.ship("designed", 4, lambda i: {"name": f"再排{i}", "replay": True})
        self.assertEqual(self.names(), self.go(True))
        self.go(False)
        self.ship("full", 2, lambda i: {"name": f"新录{i}", "actions": [i]})
        self.assertEqual(["新录1", "新录2"], self.go(False))
        self.assertRegex(self.said[-1], "替你收着的.*4 段.*不会再自己放回来")
        self.assertEqual(self.names("再排"), self.go(True))
        self.assertLessEqual(set(self.names()), set(self.old_names()))

    def test_other_map_is_left_alone(self):
        self.now.mkdir(parents=True)
        (self.now / "full-xysg-01.json").write_text("别动", encoding="utf-8")
        self.go(True)
        self.go(False)
        self.assertEqual("别动", (self.now / "full-xysg-01.json").read_text(encoding="utf-8"))

    def test_without_the_designed_set_nothing_changes(self):
        for f in self.designed.iterdir():
            f.unlink()
        self.assertEqual(self.OLD, self.go(True))
        self.assertEqual(self.OLD, self.go(False))

    def test_background_planner_leaves_both_sets_alone(self):
        (self.root / "tools").mkdir()
        (self.root / "tools" / "plan_full.py").write_text("")
        made = RouteOptimizer(self.root, popen=lambda *a, **k: self.fail("不该重新规划"))
        self.assertTrue(made.replay("fls"))
        for f in self.recorded.iterdir():
            f.unlink()
        self.assertTrue(made.replay("fls"), "只剩自动排好的那套也算")
        self.assertFalse(made.start("fls"))
        self.assertFalse(made.replay("xysg"))

    def test_shipped_files_are_whole_and_need_the_same_data(self):
        """两张图都带着自动排好的整套，和录制的那套名字对得上，写法是软件认得的。"""
        from src.kibo.route import Route
        home = Path(__file__).resolve().parents[1] / "assets" / "routes" / "designed"
        for region, count in (("xysg", 5), ("fls", 8)):
            files = sorted(home.glob(f"full-{region}-*.json"))
            self.assertEqual([f"full-{region}-{i:02d}.json" for i in range(1, count + 1)], [f.name for f in files])
            for f in files:
                self.assertNotIn(b"\r", f.read_bytes(), "随包的文件用 LF")
                route = Route.load(f)
                self.assertEqual((region, f.stem, True, True, []), (route.region, route.name, route.replay, route.designed, route.actions))
                self.assertGreaterEqual(len(route.waypoints), 2)
        self.assertEqual({"xysg": 5, "fls": 8}, json.loads((home / "segments.json").read_text("utf-8")), "换了路线，一共几段也要跟着改")


class TaskTest(unittest.TestCase):
    """跑图任务里接的那两处。"""

    def setUp(self):
        self.task = KiboRouteTask.__new__(KiboRouteTask)
        self.task.log_info = lambda *a, **k: None
        self.task.config = {FOLLOW_SWITCH: True, FOLLOW_CLEARANCE: 15., "地形提前爬升": True}
        self.asked, self.ground = [], type("Ground", (), {"data": type("Data", (), {"version": "100"})})
        for target, value in (("src.kibo.exact_ground.ground_for", lambda region, clearance: self.asked.append((region, clearance)) or self.ground),
                              ("src.kibo.game_version.outdated", lambda version: self.newer),
                              ("src.kibo.route_optimizer.pick", lambda root, region, exact, log: [Path("排好的" if exact else "录制的")])):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.newer = None

    def chosen(self):
        return self.task._full_segments("fls")[0].name

    def test_designed_only_when_the_flight_will_really_use_the_terrain(self):
        self.assertEqual("排好的", self.chosen())
        self.assertEqual([("fls", 15.)], self.asked, "和真飞的时候问的是同一份，净空也一样")
        self.newer = 200
        self.assertEqual("排好的", self.chosen(), "游戏更新过：上一版的地形照用，飞高一点")
        self.assertEqual(("fls", 20.), self.asked[-1])
        self.newer = None
        self.ground, kept = None, self.ground
        self.assertEqual("录制的", self.chosen(), "没有数据")
        self.ground = kept
        for key in (FOLLOW_SWITCH, "地形提前爬升"):
            self.task.config[key] = False
            self.assertEqual("录制的", self.chosen(), key)
            self.task.config[key] = True

    def test_one_run_keeps_one_set(self):
        """数据包在一趟当中装好：这一趟已经按原来那套数好了段数，换图时不能换成另一套。"""
        self.task._run_summary = object()
        self.ground, kept = None, self.ground
        self.assertEqual("录制的", self.chosen())
        self.ground = kept
        self.assertEqual("录制的", self.chosen())
        self.task._run_summary = object()
        self.assertEqual("排好的", self.chosen())

    def test_the_ground_is_there_even_when_it_is_not_flown_by(self):
        """版本对不上的地形跑图照用。"""
        self.newer = 200
        self.assertIs(self.ground, self.task._real_ground("fls"))
        self.assertTrue(self.task._will_fly_exact("fls"), "跑整图照用上一版的，飞高一点")
        self.newer = None
        self.assertTrue(self.task._will_fly_exact("fls"))
        self.task.config[FOLLOW_CLEARANCE] = "写坏了"
        self.assertIs(self.ground, self.task._real_ground("fls"))
        self.task.config[FOLLOW_SWITCH] = False
        self.assertIsNone(self.task._real_ground("fls"))

    def test_replaying_my_own_recording_is_not_affected(self):
        self.task._replay_plan = ("fls", [Path("我录的")])
        self.assertEqual("我录的", self.chosen())
        self.assertEqual([], self.task._full_segments("xysg"))
        self.assertEqual([], self.asked)


class StartTest(unittest.TestCase):
    """打开软件：数据包在后台展开，窗口不等它。"""

    def test_unpacking_starts_after_the_only_one_lock_and_before_the_window(self):
        import main
        order, begun = [], threading.Event()

        class App:
            """抢「只开一份」的锁在造它的时候，窗口在 start 里出来。"""
            def __init__(self, config):
                time.sleep(.05)
                order.append("抢到锁")

            def start(self):
                begun.wait(5)
                order.append("窗口")

        def prepare():
            order.append("展开" if threading.current_thread() is not threading.main_thread() else "在界面线程里展开")
            begun.set()
        with patch.dict(sys.modules, {"ok": SimpleNamespace(OK=App), "src.config": SimpleNamespace(config={})}), patch.object(sys, "argv", ["main.py"]), \
                patch.object(data_pack, "prepare", prepare), patch("src.kibo.game_screen.arm") as screen, patch("src.kibo.launcher_off.arm") as launcher, \
                patch("src.kibo.startup_apps.restore") as startup:
            main.main()
        self.assertEqual((1, 1, 1), (screen.call_count, launcher.call_count, startup.call_count), "真打开了软件，这几样才动这台电脑")
        self.assertEqual(["抢到锁", "展开", "窗口"], order, "锁还没抢到就展开的话，连点两次图标，两份会同时展开")

    def test_offline_window_does_not_unpack(self):
        import main
        with patch.dict(sys.modules, {"src.ui.OfflineWindow": SimpleNamespace(run=lambda: 0)}), patch.object(sys, "argv", ["main.py", "--offline"]), \
                patch.object(data_pack, "prepare", side_effect=AssertionError("离线窗口不用")):
            self.assertEqual(0, main.main())


if __name__ == "__main__":
    unittest.main()
