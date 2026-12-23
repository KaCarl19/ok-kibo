"""纯合成的拾蛋端口与假时钟。所有数据库均在专用临时目录。"""
from dataclasses import replace
from math import inf, nan
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from src.kibo import egg_collection as eggs, egg_patrol
from src.kibo.game_launcher import PAID, RISK
from src.kibo.patrol import Hold, PROJECTIONS, VERSION
from src.kibo.patrol_mesh import apc_eggs as routes
from src.kibo.susu import SusuPoint


POINT = SusuPoint("eggNest.fake.1", "神秘的蛋", "eggNest", None, None, "xysg", 4096., 4096., None)
NAMED = replace(POINT, name="柔风鹰蛋", region="fls")
SECOND = replace(POINT, sid="eggNest.fake.2", x=4140.)


def directory(*points):
    return egg_patrol.catalog(SimpleNamespace(points=points))


def approach(point, node=None):
    nest = routes.Nest(point.region, point.sid, (point.x, point.y), point.name, egg_patrol.renewable(point))
    node = node or {"xysg": (1, -6), "fls": (75, 75)}[point.region]
    return routes.Approach(nest, node, 42., 20., PROJECTIONS[point.region][2]/8192, nest.xy)


def trip(*stops):
    return routes.Trip("transfer.fake", 42., (stops[0].node,), (), tuple((0, s) for s in stops))


STOP = approach(POINT)
TRIP = trip(STOP)
CATALOG = directory(POINT, NAMED, SECOND)


def frame(t=10., point=POINT, **changes):
    f = egg_patrol.EggFrame(VERSION, point.region, point.sid, 7, 3, t, t+.01,
                            (point.x, point.y), 20., .1, (point.name,), 7,
                            landed=True, same_layer=True, clear=True)
    return replace(f, **changes)


def success(point=POINT, start=10., count=7):
    return (frame(start, point, count=count), frame(start+.125, point, count=count),
            frame(start+.375, point, prompts=(), count=count+1, obtained=True))


def empty(point=POINT):
    return [frame(10.+i*.25, point, prompts=()) for i in range(11)]


class FakeDriver:
    def __init__(self, *frames):
        self.frames = iter(frames)
        self.t = 9.
        self.identity = ("test-A", 7, 3)
        self.actions = []
        self.allowed = True
        self.calibrated = True
        self.arrived = True
        self.returned = True
        self.result = True
        self.duration = .03

    def guard(self):
        if not self.allowed:
            raise Hold("模拟中止")

    def binding(self):
        return self.identity

    def exclusive(self):
        return self.allowed

    def verified(self, version):
        return self.calibrated if version == VERSION else False

    def now(self):
        return self.t

    def observe(self, stop):
        sample = next(self.frames)
        self.t = sample.seen
        return sample

    def arrive(self, plan, i, stop):
        self.actions.append("arrive")
        return self.arrived

    def pick_once(self, stop, sample):
        self.actions.append("pick")
        self.t += self.duration
        return self.result

    def rejoin(self, plan, i, stop):
        self.actions.append("rejoin")
        return self.returned

    def release(self):
        self.actions.append("release")


class EggCollectionTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.sqlite"
        self.book = self.open()

    def open(self, cycle="one", profile="test-A", path=None):
        book = eggs.Ledger(path or self.path, profile, cycle)
        self.addCleanup(book.close)
        return book

    def drive(self, port, plan=TRIP, *, catalog=CATALOG, book=None, config=None, **kwargs):
        return eggs.run_trip(plan, book or self.book, port, {RISK: True} if config is None else config,
                             directory=catalog, **kwargs)

    def test_confirmed_once_without_daily_reset(self):
        for result in (True, None):
            book = self.open(cycle=str(result))
            d = FakeDriver(*success())
            d.result = result
            self.assertEqual(self.drive(d, book=book), ((POINT.sid, "picked"),))
            self.assertEqual(d.actions, ["arrive", "pick", "rejoin", "release"])
            resumed = FakeDriver()
            resumed.t = 10.+86400
            self.assertEqual(self.drive(resumed, book=self.open(str(result))), ((POINT.sid, "picked"),))
            self.assertEqual(resumed.actions, ["release"])
        self.assertIsNone(self.open("new").status(STOP.nest))

    def test_pending_durable_before_callback_and_blocked_across_cycles(self):
        d = FakeDriver(*success())
        def interrupted(stop, sample):
            self.assertEqual(sample, success()[1])
            self.assertEqual(self.open("two").status(stop.nest), "pending")
            raise OSError("模拟断线")
        d.pick_once = interrupted
        with self.assertRaises(OSError):
            self.drive(d)
        self.assertEqual(d.actions, ["arrive", "release"])
        for cycle in ("one", "two"):
            fresh = FakeDriver(*success())
            self.assertRaises(Hold, self.drive, fresh, book=self.open(cycle))
            self.assertEqual(fresh.actions, ["release"])
        self.assertIsNone(self.open(profile="test-B").status(STOP.nest))
        self.assertIsNone(self.book.status(approach(NAMED).nest))

    def test_pending_in_last_stop_blocks_entire_trip(self):
        later = approach(SECOND)
        blocked = FakeDriver(*success(SECOND)[:2])
        self.assertRaises(Hold, self.drive, blocked, trip(later))
        d = FakeDriver(*success())
        self.assertRaises(Hold, self.drive, d, trip(STOP, later), book=self.open("later"))
        self.assertEqual(d.actions, ["release"])

    def test_same_region_two_ids_at_shared_node_and_second_map_same_id(self):
        b = approach(SECOND)
        d = FakeDriver(*success(), *success(SECOND, 11., 8))
        self.assertEqual(self.drive(d, trip(STOP, b)), ((POINT.sid, "picked"), (SECOND.sid, "picked")))
        self.assertEqual(d.actions, ["arrive", "pick", "rejoin"]*2+["release"])
        self.assertEqual(self.drive(FakeDriver(*success(NAMED)), trip(approach(NAMED))),
                         ((NAMED.sid, "picked"),))

    def test_empty_and_unknown_not_pickups(self):
        for p, state in ((POINT, "empty"), (NAMED, "unknown")):
            d = FakeDriver(*empty(p))
            self.assertEqual(self.drive(d, trip(approach(p))), ((p.sid, state),))
            self.assertEqual(d.actions, ["arrive", "rejoin", "release"])
            self.assertEqual(self.open().status(approach(p).nest), state)
            self.assertIsNone(self.open("two").status(approach(p).nest))

    def test_empty_and_unknown_must_still_be_current_when_written(self):
        for point in (POINT, NAMED):
            for mode in ("epoch", "stale", "cancel"):
                d = FakeDriver(*empty(point))
                stop = approach(point)
                writing = []

                def change(sql):
                    if sql.startswith("INSERT"):
                        writing.append(True)
                        if mode == "epoch":
                            d.identity = ("test-A", 7, 4)
                        elif mode == "stale":
                            d.t += .25

                self.book._db.set_trace_callback(change)
                try:
                    with self.subTest(region=point.region, mode=mode), self.assertRaises(Hold):
                        self.drive(d, trip(stop), stopped=lambda: bool(writing) and mode == "cancel")
                finally:
                    self.book._db.set_trace_callback(None)
                self.assertTrue(writing)
                self.assertIsNone(self.book.status(stop.nest))
                self.assertFalse(self.book._db.in_transaction)
                self.assertEqual(d.actions, ["arrive", "release"])

    def test_early_empty_or_lone_prompt_not_enough(self):
        for samples in (empty()[:-1], empty()[:-1]+[frame(12.5)], [frame()]):
            d = FakeDriver(*samples)
            self.assertRaises(Hold, self.drive, d)
            self.assertIsNone(self.book.status(STOP.nest))
            self.assertEqual(d.actions, ["arrive", "release"])

    def test_rejects_scout_duplicates_unsorted_mixed_or_changed_stops_before_departure(self):
        next_node = (2, -6)
        b = approach(SECOND, next_node)
        line = routes.Trip("s", 42., (STOP.node, next_node), ((0, 1, 42.),), ((0, STOP), (1, b)))
        for bad in (replace(TRIP, stops=()), replace(TRIP, stops=((0, POINT.sid),)),
                    replace(TRIP, stops=((False, STOP),)), replace(TRIP, stops=((1, STOP),)),
                    trip(STOP, STOP), trip(STOP, approach(NAMED, STOP.node)),
                    replace(line, stops=line.stops[::-1]), replace(line, spans=()),
                    replace(line, path=(STOP.node, (3, -6), next_node), spans=((0, 2, 42.),)),
                    replace(line, path=(STOP.node, next_node, STOP.node), spans=((0, 2, 42.),),
                            stops=((2, STOP),)), replace(line, departure=nan)):
            with self.subTest(trip=bad):
                d = FakeDriver(*success())
                self.assertRaises(Hold, self.drive, d, bad)
                self.assertEqual(d.actions, ["release"])
        self.assertEqual(len(self.drive(FakeDriver(*success(), *success(SECOND, 11., 8)), line)), 2)

    def test_rejects_directory_drift_or_invalid_approach(self):
        for change in (dict(version="old"), dict(region="fls"), dict(sid="no"),
                       dict(name="其他"), dict(renewable=False), dict(xy=(4096., 4097.))):
            self.assertRaises(Hold, self.drive, FakeDriver(), trip(replace(STOP, nest=replace(STOP.nest, **change))))
        for change in (dict(ground=inf), dict(height=nan), dict(scale=.01), dict(landing=(4200., 4096.)),
                       dict(node=(25, -6)), dict(height=20.)):
            self.assertRaises(Hold, self.drive, FakeDriver(), trip(replace(STOP, **change)))
        self.assertRaises(Hold, self.drive, FakeDriver(), catalog=directory(replace(POINT, prereq="未核")))
        self.assertRaises(Hold, self.drive, FakeDriver(), catalog=directory(SECOND))
        self.assertRaises(Hold, self.drive, FakeDriver(), catalog=None)

    def test_current_planner_single_cell_and_scout_with_real_trip_type(self):
        node = STOP.node
        terrain = SimpleNamespace(mesh=SimpleNamespace(map_params=PROJECTIONS["xysg"]))
        def make(items):
            return routes._trip(terrain, {node: (39., 48.)}, {node: []}, {node: (1., "s", 42.)},
                                {node: items}, frozenset(), lambda: None, set())
        self.assertEqual(routes.directory(directory(POINT), POINT.region), (STOP.nest,))
        scout = make([POINT.sid])
        self.assertRaises(Hold, self.drive, FakeDriver(), scout)
        plan = make([STOP])
        self.assertEqual(self.drive(FakeDriver(*success()), plan), ((POINT.sid, "picked"),))

    def test_planner_two_nodes_and_first_stop_resumed(self):
        cx, cz, side = PROJECTIONS["xysg"]
        mesh = SimpleNamespace(map_params=(cx, cz, side),
                               world=lambda x, y: (cx+(x-4096)*side/8192, cz-(y-4096)*side/8192))
        terrain = SimpleNamespace(mesh=mesh, allowed=lambda a, b: True)
        next_stop = approach(SECOND, (2, -6))
        cells = {STOP.node: (39., 48.), next_stop.node: (39., 48.)}
        plan = routes._trip(terrain, cells, routes.net.edges(cells), {STOP.node: (1., "s", 42.)},
                            {STOP.node: [STOP], next_stop.node: [next_stop]},
                            frozenset(), lambda: None, set())
        self.assertEqual(plan.stops, ((0, STOP), (1, next_stop)))
        self.drive(FakeDriver(*empty()))
        d = FakeDriver(*success(SECOND))
        self.assertEqual(self.drive(d, plan), ((POINT.sid, "empty"), (SECOND.sid, "picked")))
        self.assertEqual(d.actions, ["arrive", "pick", "rejoin", "release"])

    def test_interaction_requires_matching_icon_count_and_legible_rows(self):
        good = SimpleNamespace(name="奇波蛋", confidence=.90)
        self.assertEqual(eggs.interaction_rows([], 0), ())
        self.assertEqual(eggs.interaction_rows((good,), 1), ("奇波蛋",))
        for boxes, count in ((None, 0), ([], 1), ([good], 0), ([good], True), ([good, good], 2),
                             ([SimpleNamespace(name="", confidence=.98)], 1), ([object()], 1)):
            self.assertRaises(Hold, eggs.interaction_rows, boxes, count)
        for bad in (.8999, nan, 1.1, None, True, "0.91"):
            self.assertRaises(Hold, eggs.interaction_rows, [SimpleNamespace(name="奇波蛋", confidence=bad)], 1)

    def test_observation_cannot_be_substituted_by_rehearsal_or_untrusted_frame(self):
        for value in (None, egg_patrol.Result("simulated", "演练"), SimpleNamespace(frame=10.)):
            d = FakeDriver()
            d.observe = lambda stop: value
            self.assertRaises(Hold, self.drive, d)
            self.assertIsNone(self.book.status(STOP.nest))
            self.assertEqual(d.actions, ["arrive", "release"])

    def test_first_receipt_cannot_be_authorized_by_late_or_future_clock(self):
        for now in (10.37, 10.63):
            book = self.open(path=self.path.with_name(f"late{now}.db"))
            d = FakeDriver(*success())
            observe = d.observe
            def observed(stop):
                sample = observe(stop)
                if sample.obtained:
                    d.t = now
                return sample
            d.observe = observed
            self.assertRaises(Hold, self.drive, d, book=book)
            self.assertEqual(book.status(STOP.nest), "pending")
            self.assertEqual(d.actions, ["arrive", "pick", "release"])

    def test_guards_fail_closed_and_always_release(self):
        for config in ({}, {RISK: 1}, {RISK: True, PAID: True}, {RISK: True, PAID: 0}):
            d = FakeDriver()
            self.assertRaises(Hold, self.drive, d, config=config)
            self.assertEqual(d.actions, ["release"])
        for attr, value in (("allowed", False), ("calibrated", 1), ("identity", ("test-B", 7, 3)),
                            ("identity", ("test-A", True, 3)), ("identity", ("test-A", 7, 0)),
                            ("t", nan), ("guard", lambda: False)):
            with self.subTest(attr=attr, value=value):
                d = FakeDriver()
                setattr(d, attr, value)
                self.assertRaises(Hold, self.drive, d)
                self.assertEqual(d.actions, ["release"])
        self.assertRaises(Hold, self.drive, FakeDriver(), stopped=lambda: True)
        self.assertRaises(Hold, self.drive, FakeDriver(), stopped=lambda: None)
        self.assertIsNone(self.book.status(STOP.nest))

    def test_arrival_and_rejoin_need_independent_success(self):
        d = FakeDriver(*success())
        d.arrived = 1
        self.assertRaises(Hold, self.drive, d)
        self.assertIsNone(self.book.status(STOP.nest))
        self.assertEqual(d.actions, ["arrive", "release"])
        d = FakeDriver(*success())
        d.returned = False
        self.assertRaises(Hold, self.drive, d, trip(STOP, approach(SECOND)))
        self.assertEqual(d.actions, ["arrive", "pick", "rejoin", "release"])
        self.assertEqual(self.open().status(STOP.nest), "picked")
        self.assertIsNone(self.book.status(approach(SECOND).nest))

    def test_precommit_frames_need_ground_identity_and_consistent_prompt(self):
        for change in (dict(region="fls"), dict(sid=SECOND.sid), dict(version="old"), dict(session=8),
                       dict(epoch=4), dict(epoch=True), dict(ground=20.42), dict(ground=nan),
                       dict(xy=(POINT.x+4, POINT.y)), dict(error=inf), dict(error=-.1), dict(error=.501),
                       dict(xy=(nan, 10.)), dict(same_layer=False), dict(landed=False),
                       dict(clear=False), dict(obtained=True), dict(count=True), dict(count=6),
                       dict(prompts=("奇波蛋",)), dict(prompts=()), dict(prompts=(POINT.name, "使用")),
                       dict(prompts=("传送",)), dict(prompts=("奇波蛋 3m",)), dict(frame=10.),
                       dict(frame=nan), dict(seen=9.), dict(seen=10.38), dict(frame=10.09, seen=10.08)):
            with self.subTest(change=change):
                d = FakeDriver(frame(), replace(frame(10.125), **change))
                self.assertRaises(Hold, self.drive, d)
                self.assertEqual(d.actions, ["arrive", "release"])
                self.assertIsNone(self.book.status(STOP.nest))

    def test_3d_distance_and_ambiguous_second_nest(self):
        # 水平 0.85 米、垂直 0.4 米、误差 0.1 米，分轴可过但三维超 1 米。
        d = FakeDriver(frame(xy=(POINT.x+.85/STOP.scale, POINT.y), ground=20.4))
        self.assertRaises(Hold, self.drive, d)
        self.assertEqual(d.actions, ["arrive", "release"])
        for dx in (0., 1.05):
            nearby = replace(SECOND, x=POINT.x+dx/STOP.scale)
            d = FakeDriver(*success())
            self.assertRaises(Hold, self.drive, d, catalog=directory(POINT, nearby))
            self.assertEqual(d.actions, ["arrive", "release"])

    def test_early_stale_frames_and_gap_limits(self):
        for sequence in ((frame(9.),), (frame(), frame(10.2501)),
                         (frame(prompts=()), frame(10.501, prompts=()))):
            d = FakeDriver(*sequence)
            self.assertRaises(Hold, self.drive, d)
            self.assertIsNone(self.book.status(STOP.nest))
        d = FakeDriver(frame(10., seen=10.25), frame(10.25, seen=10.5),
                       frame(10.75, seen=11., obtained=True, count=8, prompts=()))
        self.assertEqual(self.drive(d), ((POINT.sid, "picked"),))

    def test_pending_write_delay_or_cancel_never_sends(self):
        for mode in ("expired", "cancelled", "profile", "epoch", "rollback"):
            book = self.open(path=self.path.with_name(mode+".db"))
            d = FakeDriver(*success())
            write = book._record
            def late(nest, state):
                write(nest, state)
                if mode == "expired":
                    d.t += .25
                elif mode == "cancelled":
                    d.allowed = False
                elif mode == "rollback":
                    d.t -= .001
                else:
                    d.identity = ("other", 7, 3) if mode == "profile" else ("test-A", 7, 4)
            with self.subTest(mode=mode), patch.object(book, "_record", late):
                self.assertRaises(Hold, self.drive, d, book=book)
                self.assertEqual(d.actions, ["arrive", "release"])
                self.assertEqual(book.status(STOP.nest), "pending")

    def test_failed_write_cannot_submit(self):
        d = FakeDriver(*success())
        with patch.object(self.book, "_record", side_effect=sqlite3.OperationalError):
            self.assertRaises(sqlite3.OperationalError, self.drive, d)
        self.assertIsNone(self.book.status(STOP.nest))
        self.assertEqual(d.actions, ["arrive", "release"])

    def test_concurrent_claim_cannot_overwrite_pending_or_confirm_other_round(self):
        second = self.open("two")
        self.book._record(STOP.nest, "pending")
        for state in ("empty", "unknown", "picked", "pending"):
            self.assertRaises(Hold, second._record, STOP.nest, state)
        self.assertRaises(Hold, second._confirm, STOP.nest)
        self.assertEqual(self.book.status(STOP.nest), "pending")

    def test_interrupt_immediately_after_begin_releases_both_write_locks(self):
        # 让真实 SQLite 成功取锁，再从 execute 返回前打断，不依赖实现的行号。
        db = self.book._db
        other = self.open()
        other._db.execute("PRAGMA busy_timeout=0")

        class Interrupted:
            def __getattr__(self, name):
                return getattr(db, name)

            def execute(self, sql, *args):
                cur = db.execute(sql, *args)
                if sql.startswith("BEGIN"):
                    raise KeyboardInterrupt
                return cur

        for confirm in (False, True):
            if confirm:
                self.book._record(STOP.nest, "pending")
            with self.subTest(confirm=confirm), patch.object(self.book, "_db", Interrupted()):
                with self.assertRaises(KeyboardInterrupt):
                    if confirm:
                        self.book._confirm(STOP.nest, lambda: True)
                    else:
                        self.book._record(STOP.nest, "pending")
            self.assertFalse(db.in_transaction)
            other._db.execute("BEGIN IMMEDIATE")
            other._db.rollback()
            self.assertEqual(other.status(STOP.nest), "pending" if confirm else None)

    def test_real_sqlite_busy_begin_commit_and_confirmation_never_replay(self):
        for mode in ("begin", "commit", "confirm-reader", "confirm-writer"):
            path = self.path.with_name(mode+".db")
            book = self.open(path=path)
            other = self.open(path=path)
            book._db.execute("PRAGMA busy_timeout=0")
            driver = FakeDriver(*success())
            pick = driver.pick_once
            confirming = mode.startswith("confirm")

            def block():
                if mode in ("begin", "confirm-writer"):
                    other._db.execute("BEGIN IMMEDIATE")
                else:
                    other._db.execute("BEGIN")
                    other.status(STOP.nest)

            def submitted(*args):
                result = pick(*args)
                block()
                return result

            if confirming:
                driver.pick_once = submitted
            else:
                block()
            with self.subTest(mode=mode):
                try:
                    with self.assertRaises(sqlite3.OperationalError) as error:
                        self.drive(driver, book=book)
                    self.assertEqual(error.exception.sqlite_errorcode, sqlite3.SQLITE_BUSY)
                finally:
                    other._db.rollback()
                self.assertFalse(book._db.in_transaction)
                self.assertEqual(other.status(STOP.nest), "pending" if confirming else None)
                self.assertEqual(driver.actions, ["arrive"]+["pick"]*int(confirming)+["release"])
                other._db.execute("BEGIN IMMEDIATE")
                other._db.rollback()
                self.assertFalse(eggs._busy.locked())

    def test_pending_claim_is_connection_local_and_competing_claim_is_checked_under_lock(self):
        peer = self.open()
        later = approach(SECOND).nest

        def just_before_begin(sql):
            if sql.startswith("BEGIN"):
                peer._record(later, "pending")

        self.book._db.set_trace_callback(just_before_begin)
        driver = FakeDriver(*success())
        try:
            self.assertRaises(Hold, self.drive, driver)
        finally:
            self.book._db.set_trace_callback(None)
        self.assertEqual(driver.actions, ["arrive", "release"])
        self.assertFalse(self.book._db.in_transaction)
        self.assertIsNone(peer.status(STOP.nest))
        self.assertRaises(Hold, self.book._confirm, later, lambda: True)
        self.assertEqual(peer.status(later), "pending")

    def test_only_own_pending_may_be_visible_while_waiting_for_receipt(self):
        # 老格式的唯一索引只约束单个蛋点，旧连接仍能给同档案的另一点写入未决。
        peer = self.open("other")
        other = approach(NAMED).nest
        driver = FakeDriver(*success())
        pick = driver.pick_once

        def conflict(*args):
            result = pick(*args)
            peer._db.execute("INSERT INTO egg_visits VALUES(?,?,?,?,?,?)", (*peer._key(other), "pending"))
            return result

        driver.pick_once = conflict
        with self.assertRaises(Hold):
            self.drive(driver)
        self.assertEqual(driver.actions, ["arrive", "pick", "release"])
        self.assertEqual(self.book.status(other), "pending")
        self.assertEqual(peer.status(STOP.nest), "pending")
        self.assertFalse(self.book._db.in_transaction)

    def test_interrupted_or_ambiguous_final_check_rolls_back_uncommitted_update(self):
        self.book._record(STOP.nest, "pending")
        peer = self.open()

        def interrupt():
            self.assertTrue(self.book._db.in_transaction)
            self.assertEqual(self.book.status(STOP.nest), "picked")
            raise KeyboardInterrupt

        for check, exc in ((interrupt, KeyboardInterrupt), (lambda: None, Hold), (lambda: 1, Hold)):
            with self.assertRaises(exc):
                self.book._confirm(STOP.nest, check)
            self.assertFalse(self.book._db.in_transaction)
            self.assertEqual(peer.status(STOP.nest), "pending")

    def test_confirm_rechecks_guard_and_both_clocks_after_update_before_commit(self):
        for case in ("stop", "profile", "session", "epoch", "risk", "paid", "calibration",
                     "clock", "stale", "deadline"):
            path = self.path.with_name(case+".db")
            book = self.open(path=path)
            config = {RISK: True}
            a, b, win = success()
            d = FakeDriver(a, b, win)
            if case == "deadline":
                wait = tuple(frame(10.5+i*.5, prompts=()) for i in range(10))
                # 回执本身仍很新，只有从提交算起的五秒上限会超出。
                d = FakeDriver(a, replace(b, seen=10.25), *wait,
                               replace(win, frame=15.125, seen=15.25))
            updates = []

            def change(sql):
                if not sql.startswith("UPDATE"):
                    return
                updates.append(book._db.in_transaction)
                if case in ("profile", "session", "epoch"):
                    d.identity = {"profile": ("wrong", 7, 3), "session": ("test-A", 8, 3),
                                  "epoch": ("test-A", 7, 4)}[case]
                elif case == "risk":
                    config[RISK] = False
                elif case == "paid":
                    config[PAID] = True
                elif case == "calibration":
                    d.calibrated = False
                elif case != "stop":
                    d.t += {"clock": -.001, "stale": .25, "deadline": .001}[case]

            book._db.set_trace_callback(change)
            with self.subTest(case=case):
                try:
                    with self.assertRaises(Hold):
                        self.drive(d, book=book, config=config, stopped=lambda: bool(updates) and case == "stop")
                finally:
                    book._db.set_trace_callback(None)
                self.assertEqual(updates, [True])
                self.assertFalse(book._db.in_transaction)
                self.assertEqual(self.open("recover", path=path).status(STOP.nest), "pending")
                self.assertEqual(d.actions, ["arrive", "pick", "release"])

    def test_unrelated_pending_blocks_skipped_trip_and_rejoin_even_after_success(self):
        for phase in ("skipped", "before-rejoin", "after-rejoin", "release"):
            path = self.path.with_name(phase+".db")
            book, peer = self.open(path=path), self.open("other", path=path)
            other = approach(NAMED).nest
            d = FakeDriver(*success())
            if phase == "skipped":
                book._record(STOP.nest, "empty")
                peer._record(other, "pending")
            elif phase == "before-rejoin":
                guard = d.guard

                def before():
                    guard()
                    if not book._db.in_transaction and book.status(STOP.nest) == "picked":
                        peer._record(other, "pending")

                d.guard = before
            elif phase == "after-rejoin":
                rejoin = d.rejoin

                def after(*args):
                    peer._record(other, "pending")
                    return rejoin(*args)

                d.rejoin = after
            else:
                release = d.release

                def closing():
                    release()
                    peer._record(other, "pending")

                d.release = closing
            with self.subTest(phase=phase), self.assertRaises(Hold):
                self.drive(d, book=book)
            self.assertEqual(book.status(other), "pending")
            expected = [] if phase == "skipped" else ["arrive", "pick"]
            if phase in ("after-rejoin", "release"):
                expected.append("rejoin")
            self.assertEqual(d.actions, expected+["release"])
            self.assertEqual(book.status(STOP.nest), "empty" if phase == "skipped" else "picked")

    def test_declined_or_uncertain_commit_stays_pending(self):
        for i, (result, duration) in enumerate(((False, .03), (0, .03), ("ok", .03), (True, -.1),
                                               (True, 5.), (True, nan), (True, inf), (True, .3))):
            with self.subTest(result=result, duration=duration):
                book = self.open(path=self.path.with_name(f"commit{i}.db"))
                d = FakeDriver(*success())
                d.result, d.duration = result, duration
                self.assertRaises(Hold, self.drive, d, book=book)
                self.assertEqual(book.status(STOP.nest), "pending")
                self.assertEqual(d.actions, ["arrive", "pick", "release"])

    def test_receipt_requires_same_fresh_frame_with_both_independent_signals(self):
        a, b, win = success()
        for i, change in enumerate((dict(obtained=False), dict(count=7), dict(count=9),
                                    dict(prompts=(POINT.name,)), dict(prompts=("对话",)),
                                    dict(clear=False), dict(landed=False), dict(same_layer=False),
                                    dict(sid=SECOND.sid), dict(session=8), dict(epoch=4),
                                    dict(ground=21.), dict(frame=b.frame), dict(seen=10.7),
                                    dict(frame=10.7, seen=10.71))):
            with self.subTest(change=change):
                book = self.open(path=self.path.with_name(f"outcome{i}.db"))
                d = FakeDriver(a, b, replace(win, **change))
                self.assertRaises(Hold, self.drive, d, book=book)
                self.assertEqual(book.status(STOP.nest), "pending")
                self.assertEqual(d.actions, ["arrive", "pick", "release"])

    def test_receipt_splicing_inventory_rollback_and_changed_target(self):
        a, b, win = success()
        waiting = replace(win, obtained=False)
        next_frame = replace(win, frame=10.6, seen=10.61)
        for i, samples in enumerate((
                (replace(win, count=7), replace(next_frame, obtained=False)),
                (waiting, replace(next_frame, count=7, obtained=False),
                 replace(win, frame=10.8, seen=10.81)),
                (replace(waiting, prompts=("奇波蛋",)), next_frame))):
            book = self.open(path=self.path.with_name(f"split{i}.db"))
            d = FakeDriver(a, b, *samples)
            self.assertRaises(Hold, self.drive, d, book=book)
            self.assertEqual(d.actions, ["arrive", "pick", "release"])
            self.assertEqual(book.status(STOP.nest), "pending")

    def test_cached_receipt_during_or_at_completion_is_rejected(self):
        a, b, win = success()
        for i, delay in enumerate((.1, .125)):
            book = self.open(path=self.path.with_name(f"cache{i}.db"))
            d = FakeDriver(a, b, replace(win, frame=b.seen+delay, seen=b.seen+.15))
            d.duration = .125
            self.assertRaises(Hold, self.drive, d, book=book)
            self.assertEqual(book.status(STOP.nest), "pending")

    def test_timeout_from_dispatch_includes_completion_and_final_validation(self):
        a, b, win = success()
        # 0.125 秒用于端口回执，之后每次间隔小于半秒。
        b = replace(b, seen=10.25)
        waiting = tuple(frame(10.5+i*.5, prompts=()) for i in range(10))
        for i, extra in enumerate((.0, .001)):
            book = self.open(path=self.path.with_name(f"deadline{i}.db"))
            d = FakeDriver(a, b, *waiting, replace(win, frame=15.125, seen=15.25+extra))
            d.duration = .125
            if extra:
                self.assertRaises(Hold, self.drive, d, book=book)
                self.assertEqual(book.status(STOP.nest), "pending")
            else:
                self.assertEqual(self.drive(d, book=book), ((POINT.sid, "picked"),))
            self.assertEqual(d.actions.count("pick"), 1)

    def test_cancel_or_changed_binding_after_commit_never_confirms_or_rejoins(self):
        for case in ("cancel", "epoch", "session", "profile", "paid", "risk", "calibration"):
            with self.subTest(case=case):
                book = self.open(path=self.path.with_name(case+".db"))
                d = FakeDriver(*success())
                config = {RISK: True}
                def stop():
                    if "pick" in d.actions:
                        if case == "cancel":
                            return True
                        if case == "paid":
                            config[PAID] = True
                        elif case == "risk":
                            config[RISK] = False
                        elif case == "calibration":
                            d.calibrated = False
                        else:
                            d.identity = {"session": ("test-A", 8, 3), "profile": ("test-B", 7, 3),
                                          "epoch": ("test-A", 7, 4)}[case]
                    return False
                self.assertRaises(Hold, self.drive, d, book=book, config=config, stopped=stop)
                self.assertEqual(d.actions, ["arrive", "pick", "release"])
                self.assertEqual(book.status(STOP.nest), "pending")

    def test_arrival_may_bind_new_epoch_only_at_first_entry(self):
        d = FakeDriver(*success(), *success(SECOND, 11., 8))
        d.identity = ("test-A", 7, 2)
        def arrival(plan, index, stop):
            d.identity = ("test-A", 7, 3 if stop == STOP else 4)
            return True
        d.arrive = arrival
        self.assertRaises(Hold, self.drive, d, trip(STOP, approach(SECOND)))
        self.assertEqual(self.book.status(STOP.nest), "picked")
        self.assertIsNone(self.book.status(approach(SECOND).nest))
        self.assertEqual(d.actions, ["pick", "rejoin", "release"])

    def test_first_arrival_cannot_roll_back_to_an_older_epoch(self):
        d = FakeDriver(*success())
        d.identity = ("test-A", 7, 4)
        arrive = d.arrive
        def stale(*args):
            d.identity = ("test-A", 7, 3)
            return arrive(*args)
        d.arrive = stale
        with self.assertRaises(Hold):
            self.drive(d)
        self.assertIsNone(self.book.status(STOP.nest))
        self.assertEqual(d.actions, ["arrive", "release"])

    def test_release_not_confirmed_stops_before_opening_second_map(self):
        first = FakeDriver(*success())
        second = FakeDriver(*(replace(f, epoch=4) for f in success(NAMED, 20.)))
        second.identity, second.t = ("test-A", 7, 4), 19.
        opened = []

        def open_trip(region, plan):
            opened.append(region)
            return first if region == POINT.region else second

        def release():
            first.actions.append("release")
            return False

        first.release = release
        plans = tuple(routes.Plan(s.nest.region, (s.nest,), (trip(s),), {}, 0, (), ())
                      for s in (STOP, approach(NAMED)))
        catalog = directory(POINT, NAMED)
        with patch("src.kibo.egg_routes.prepare", return_value=(plans, ())), self.assertRaises(Hold):
            eggs.run_sweep(None, catalog, self.book, open_trip, {RISK: True})
        self.assertEqual(opened, [POINT.region])
        self.assertFalse(second.actions)
        self.assertEqual(self.book.status(STOP.nest), "picked")
        self.assertIsNone(self.book.status(approach(NAMED).nest))
        self.assertFalse(eggs._busy.locked())
        # 单趟复用同一释放约定，旧确认不可重放。
        with self.assertRaises(Hold):
            self.drive(first)
        self.assertEqual(first.actions, ["arrive", "pick", "rejoin", "release", "release"])

    def test_commit_failed_after_obtained_does_not_lose_pending(self):
        d = FakeDriver(*success())
        with patch.object(self.book, "_confirm", side_effect=sqlite3.OperationalError):
            self.assertRaises(sqlite3.OperationalError, self.drive, d)
        self.assertEqual(self.open("recover").status(STOP.nest), "pending")
        self.assertEqual(d.actions, ["arrive", "pick", "release"])

    def test_incomplete_port_still_releases_before_failing_closed(self) -> None:
        for name in ("binding", "exclusive", "verified", "guard", "now", "arrive",
                     "observe", "pick_once", "rejoin"):
            driver = FakeDriver(*success())
            setattr(driver, name, None)
            with self.subTest(name=name), self.assertRaisesRegex(Hold, "不可执行"):
                self.drive(driver)
            self.assertEqual(driver.actions, ["release"])
            self.assertFalse(self.book.unresolved())
            self.assertFalse(eggs._busy.locked())

    def test_missing_port_fails_closed_without_claim_or_busy_lock(self) -> None:
        missing = FakeDriver(*success())
        setattr(missing, "release", None)
        for driver in (None, missing, object(), egg_patrol.Result("simulated", "演练")):
            with self.subTest(driver=driver), self.assertRaisesRegex(Hold, "不可执行"):
                self.drive(driver)
        self.assertEqual(missing.actions, [])
        self.assertFalse(self.book.unresolved())
        self.assertIsNone(self.book.status(STOP.nest))
        self.assertFalse(eggs._busy.locked())

    def test_bad_sweep_factory_is_rejected_before_planning(self) -> None:
        with patch("src.kibo.egg_routes.prepare") as prepare:
            for opener in (None, False, object(), "offline", egg_patrol.Result("simulated", "演练")):
                with self.subTest(opener=opener), self.assertRaisesRegex(Hold, "不可执行"):
                    eggs.run_sweep(None, CATALOG, self.book, opener, {RISK: True})
            prepare.assert_not_called()
        self.assertFalse(self.book.unresolved())
        self.assertFalse(eggs._busy.locked())

    def test_sweep_factory_returning_partial_port_still_releases(self) -> None:
        plan = routes.Plan(POINT.region, (STOP.nest,), (TRIP,), {}, 0, (), ())
        partial = FakeDriver(*success())
        setattr(partial, "rejoin", None)
        with patch("src.kibo.egg_routes.prepare", return_value=((plan,), ())):
            for port in (None, partial):
                with self.subTest(port=port), self.assertRaisesRegex(Hold, "不可执行"):
                    eggs.run_sweep(None, directory(POINT), self.book, lambda r, t: port,
                                   {RISK: True}, regions=(POINT.region,))
        self.assertEqual(partial.actions, ["release"])
        self.assertFalse(eggs._busy.locked())
        self.assertIsNone(self.book.status(STOP.nest))

    def test_lost_methods_after_submit_do_not_hide_interruption_or_prevent_release(self) -> None:
        driver = FakeDriver(*success())

        def disconnect(stop: routes.Approach, sample: egg_patrol.EggFrame) -> bool:
            setattr(driver, "observe", None)
            setattr(driver, "release", None)
            raise OSError("模拟端口已断开")

        with patch.object(driver, "pick_once", side_effect=disconnect) as pick:
            with self.assertRaisesRegex(OSError, "已断开"):
                self.drive(driver)
            pick.assert_called_once()
        self.assertEqual(driver.actions, ["arrive", "release"])
        self.assertEqual(self.book.status(STOP.nest), "pending")
        self.assertFalse(eggs._busy.locked())

    def test_practice_identity_cannot_write_to_an_unrelated_ledger(self) -> None:
        driver = eggs._PracticeTrip(POINT.region, TRIP, 1, 1.)
        book = self.open("one", profile="practice")
        with self.assertRaisesRegex(Hold, "不可执行"):
            self.drive(driver, book=book)
        self.assertTrue(driver.closed)
        self.assertIsNone(driver.active)
        self.assertIsNone(book.status(STOP.nest))

    def test_entire_queue_is_checked_for_wrong_region_duplicate_or_missing_stop(self) -> None:
        second = approach(NAMED)
        first = routes.Plan(POINT.region, (STOP.nest,), (TRIP,), {}, 0, (), ())
        city = routes.Plan(NAMED.region, (second.nest,), (trip(second),), {}, 0, (), ())
        for trips in ((TRIP,), city.trips * 2, ()):
            plans = first, replace(city, trips=trips)
            with self.subTest(trips=trips), patch("src.kibo.egg_routes.prepare", return_value=(plans, ())):
                with patch.object(FakeDriver, "arrive") as arrive, self.assertRaises(Hold):
                    eggs.run_sweep(None, directory(POINT, NAMED), self.book,
                                   lambda r, t: self.fail("不应调用端口工厂"), {RISK: True})
                arrive.assert_not_called()
            self.assertFalse(eggs._busy.locked())
            self.assertIsNone(self.book.status(STOP.nest))

    def test_factory_timeout_after_first_map_keeps_only_confirmed_visits(self) -> None:
        second = approach(NAMED)
        data = directory(POINT, NAMED)
        plans = tuple(routes.Plan(s.nest.region, (s.nest,), (trip(s),), {}, 0, (), ())
                      for s in (STOP, second))
        opened: list[str] = []
        first = FakeDriver(*success())

        def open_trip(region: str, plan: routes.Trip) -> FakeDriver:
            opened.append(region)
            if region == NAMED.region:
                self.assertEqual(first.actions, ["arrive", "pick", "rejoin", "release"])
                raise TimeoutError("模拟切图超时")
            self.assertEqual(plan, TRIP)
            return first

        with patch("src.kibo.egg_routes.prepare", return_value=(plans, ())):
            with self.assertRaises(TimeoutError):
                eggs.run_sweep(None, data, self.book, open_trip, {RISK: True})
        self.assertEqual(opened, [POINT.region, NAMED.region])
        self.assertFalse(eggs._busy.locked())
        self.assertIsNone(self.book.status(second.nest))
        self.assertEqual(self.open().status(STOP.nest), "picked")
        self.assertFalse(self.book.unresolved())

    def test_keyboard_interrupt_during_pick_leaves_claim_across_rounds(self) -> None:
        driver = FakeDriver(*success())
        with patch.object(driver, "pick_once", side_effect=KeyboardInterrupt) as pick:
            with self.assertRaises(KeyboardInterrupt):
                self.drive(driver)
            pick.assert_called_once()
        self.assertEqual(driver.actions, ["arrive", "release"])
        self.assertFalse(eggs._busy.locked())
        later = self.open("next")
        self.assertEqual(later.status(STOP.nest), "pending")
        blocked = FakeDriver(*success(NAMED))
        with self.assertRaises(Hold):
            self.drive(blocked, trip(approach(NAMED)), book=later)
        self.assertEqual(blocked.actions, ["release"])
        self.assertIsNone(later.status(approach(NAMED).nest))

    def test_ledger_keeps_only_anonymous_fields_and_works_with_original_schema(self):
        for value in (None, "", " ", " test", "bad\n", True, 1):
            self.assertRaises(Hold, eggs.Ledger, self.path, value, "one")
            self.assertRaises(Hold, eggs.Ledger, self.path, "ok", value)
        with sqlite3.connect(self.path) as conn:
            data = ("test-A", VERSION, "xysg", POINT.sid, "yesterday", "pending")
            conn.execute("INSERT INTO egg_visits VALUES (?,?,?,?,?,?)", data)
            self.assertEqual(tuple(r[1] for r in conn.execute("PRAGMA table_info(egg_visits)")),
                             ("profile", "version", "region", "sid", "cycle", "state"))
        conn.close()
        with eggs.Ledger(self.path, "test-A", "tomorrow") as book:
            self.assertEqual(book.status(STOP.nest), "pending")
            self.assertRaises(Hold, book.status, replace(STOP.nest, version="other"))
        with self.assertRaises(sqlite3.ProgrammingError):
            book.status(STOP.nest)
