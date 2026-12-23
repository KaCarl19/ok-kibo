"""双图拾蛋的整轮边界。仅替换静态网格计算，使用合成端口和临时账本。"""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import egg_collection as eggs, egg_patrol, egg_routes
from src.kibo.game_launcher import PAID, RISK
from src.kibo.patrol import Hold, PROJECTIONS, VERSION
from tests.test_egg_collection import FakeDriver, empty, success
from tests.test_egg_routes import sample


BOTH = ("xysg", "fls")
DONE = ["arrive", "pick", "rejoin", "release"]


def two_stops(plan):
    """同一趟的 a、c 均可近地，b 仍巡查，d 无路。"""
    trip, = plan.trips
    scout, = plan.scouts
    c = plan.nests[2]
    second = replace(trip.stops[0][1], nest=c, node=(7, 1), landing=c.xy)
    trip = replace(trip, path=tuple((i, 1) for i in range(8)), spans=((0, 7, 29.),),
                   stops=(*trip.stops, (7, second)))
    return replace(plan, trips=(trip,), scouts=(replace(scout, stops=scout.stops[:1]),),
                   blocked={k: v for k, v in plan.blocked.items() if k != c.sid})


class EggSweepTests(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.folder = Path(tmp) / VERSION
        self.path = Path(tmp) / "sweep.sqlite"
        self.book = self.ledger()
        self.config = {RISK: True}
        batches = [sample(r) for r in BOTH]
        self.catalog = SimpleNamespace(points=tuple(p for data, _, _ in batches for p in data.points))
        self.plans = {plan.region: plan for _, plan, _ in batches}
        self.directory = egg_patrol.catalog(self.catalog)
        self.opened = []
        self.ports = {region: self.port(region) for region in BOTH}

        def load(folder, region, catalog):
            self.assertEqual(folder, self.folder)
            self.assertIs(catalog, self.catalog)
            return SimpleNamespace(region=region, mesh=SimpleNamespace(map_params=PROJECTIONS[region]))

        self.enterContext(patch.object(egg_routes.apc_local, "load", side_effect=load))
        self.enterContext(patch.object(egg_routes.apc_local, "cached", return_value=()))
        self.planner = self.enterContext(patch.object(
            egg_routes.eggs, "plan", side_effect=lambda terrain, *args, **kwargs: self.plans[terrain.region]))

    def ledger(self, cycle="one", *, memory=False):
        return self.enterContext(eggs.Ledger(":memory:" if memory else self.path, "test-A", cycle))

    def port(self, region, *, epoch=None, start=None, ids=("eggNest.a",)):
        epoch = (3 if region == "xysg" else 4) if epoch is None else epoch
        start = (10. if region == "xysg" else 20.) if start is None else start
        frames = [replace(f, ground=10., epoch=epoch)
                  for i, sid in enumerate(ids)
                  for f in success(self.directory.get(region, sid), start+i, 7+i)]
        driver = FakeDriver(*frames)
        driver.t = start-1.
        driver.identity = ("test-A", 7, epoch)
        return driver

    def open_trip(self, region, trip):
        self.assertIn(trip, self.plans[region].trips)
        self.opened.append(region)
        return self.ports[region]

    def sweep(self, *, book=None, opener=None, **kwargs):
        return eggs.run_sweep(self.folder, self.catalog, book or self.book,
                              opener or self.open_trip, self.config, **kwargs)

    def single(self, driver):
        return eggs.run_trip(self.plans["xysg"].trips[0], self.book, driver, self.config,
                             directory=self.directory)

    def test_prepare_preserves_complete_trips_and_separate_display_routes(self):
        directory, plans, visits = eggs.prepare_sweep(
            self.folder, self.catalog, BOTH, lambda: False, lambda _: None)
        self.assertEqual(directory, self.directory)
        self.assertEqual(plans, tuple(self.plans.values()))
        kinds = (egg_routes.NEAR, egg_routes.SCOUT, egg_routes.SCOUT, egg_routes.UNSEEN)
        expected = [(r, n.sid, kind) for r in BOTH for n, kind in zip(self.plans[r].nests, kinds, strict=True)]
        self.assertEqual([(v.point.region, v.point.sid, v.kind) for v in visits], expected)
        self.assertEqual(self.planner.call_count, 2)
        self.assertFalse(self.opened)
        self.assertFalse(self.book.unresolved())

    def test_preview_returns_original_pair_and_unlocks_on_failure_or_cancellation(self):
        stopped = Mock(return_value=False)
        progress = Mock()
        args = self.folder, self.catalog, BOTH, stopped, progress
        original = egg_routes.prepare(*args)
        with patch.object(egg_routes, "prepare", side_effect=[OSError("读取失败"), original]) as prepare, \
                patch.object(eggs, "rehearse", side_effect=AssertionError("普通试算不应进入演练")):
            with self.assertRaises(OSError):
                eggs.prepare_preview(*args)
            self.assertIs(eggs.prepare_preview(*args), original)
            prepare.assert_called_with(*args)
        with self.assertRaises(Hold):
            eggs.prepare_preview(self.folder, self.catalog, BOTH, lambda: True, progress)
        self.assertEqual(eggs.prepare_preview(*args), original)
        self.assertFalse(self.opened)
        self.assertFalse(self.book.unresolved())

    def test_preview_practice_and_real_queue_share_nonblocking_lock(self):
        def preview(progress):
            return eggs.prepare_preview(self.folder, self.catalog, BOTH, lambda: False, progress)

        def practice(progress):
            return eggs.rehearse(self.folder, self.catalog, BOTH, lambda: False, progress)

        active = self.ports["xysg"]
        checks = []

        def check(_):
            # 同一线程内重入，不得排队、打开端口，也不得因内层拒绝而释放外层锁。
            fail = Mock(side_effect=AssertionError("内层调用不应启动"))
            before = list(active.actions)
            for call in (preview, practice, lambda _: self.sweep(opener=fail),
                         lambda _: self.single(active), preview):
                with self.assertRaisesRegex(Hold, "已有拾蛋"):
                    call(fail)
            fail.assert_not_called()
            self.assertEqual(active.actions, before)
            checks.append(True)

        for call in (preview, practice, lambda progress: self.sweep(progress=progress)):
            checks.clear()
            call(check)
            self.assertTrue(checks)
            self.assertFalse(eggs._busy.locked())
        self.assertEqual(self.opened, list(BOTH))
        self.assertEqual(active.actions, DONE)

    def test_two_regions_same_sid_only_near_points_get_ports(self):
        result = self.sweep()
        self.assertEqual(self.opened, list(BOTH))
        self.assertEqual((result.new_picks, result.trips), (2, 2))
        states = ("picked", "scout", "scout", "unseen")
        expected = tuple((r, n.sid, state) for r in BOTH for n, state in zip(self.plans[r].nests, states, strict=True))
        self.assertEqual(result.states, expected)
        for r in BOTH:
            self.assertEqual(self.ports[r].actions, DONE)
            self.assertEqual([self.book.status(n) for n in self.plans[r].nests], ["picked", None, None, None])

    def test_only_scout_and_unseen_never_open_a_port_or_record_empty(self):
        plan = self.plans["fls"]
        first = plan.nests[0].sid
        self.plans["fls"] = replace(plan, trips=(), blocked={**plan.blocked, first: "未接入"},
                                    unseen=(first, *plan.unseen))
        result = self.sweep(regions=("fls",))
        self.assertEqual((self.opened, result.trips, result.new_picks), ([], 0, 0))
        self.assertEqual([state for _, _, state in result.states], ["unseen", "scout", "scout", "unseen"])
        self.assertTrue(all(self.book.status(n) is None for n in plan.nests))

    def test_second_map_bad_height_or_spans_abort_before_first_port(self):
        plan = self.plans["fls"]
        trip, = plan.trips
        (i, stop), = trip.stops
        for bad in (replace(trip, stops=((i, replace(stop, height=11.)),)), replace(trip, spans=())):
            self.plans["fls"] = replace(plan, trips=(bad,))
            with self.subTest(trip=bad):
                # 展示层可以画出这条线，调度层仍须在任何端口打开前校验第二图。
                self.assertEqual(egg_routes.review(self.plans["fls"], self.catalog)[0].kind, egg_routes.NEAR)
                with self.assertRaises(Hold):
                    self.sweep()
                self.assertFalse(self.opened)
                self.assertIsNone(self.book.status(self.plans["xysg"].nests[0]))

    def test_cancel_during_second_map_preparation_and_before_entry(self):
        for phase in ("planning", "entry"):
            cancelled = False

            def progress(text):
                nonlocal cancelled
                if self.planner.call_count == (1 if phase == "planning" else 2):
                    cancelled = True

            self.planner.reset_mock()
            with self.subTest(phase=phase), self.assertRaises(Hold):
                self.sweep(stopped=lambda: cancelled, progress=progress)
            self.assertTrue(cancelled)
            self.assertFalse(self.opened)

    def test_prior_pending_outside_selected_region_and_near_list_blocks_all(self):
        pending = self.plans["fls"].nests[-1]
        self.ledger("previous")._record(pending, "pending")
        with self.assertRaises(Hold):
            self.sweep(regions=("xysg",))
        self.assertFalse(self.opened)
        self.assertEqual(self.book.status(pending), "pending")
        self.assertIsNone(self.book.status(self.plans["xysg"].nests[0]))

    def test_initial_pending_snapshot_aborts_even_if_peer_finishes_before_next_read(self):
        other = self.ledger()
        nest = self.plans["xysg"].nests[0]
        read = self.book.status

        def pending_then_picked(n):
            if n != nest:
                return read(n)
            other._record(n, "pending")
            state = read(n)
            other._confirm(n, lambda: True)
            return state

        with patch.object(self.book, "status", pending_then_picked), self.assertRaisesRegex(Hold, "未核实"):
            self.sweep()
        self.assertEqual(read(nest), "picked")
        self.assertFalse(self.book.unresolved())
        self.assertFalse(self.opened)
        self.assertFalse(eggs._busy.locked())

    def test_cross_connection_picks_in_same_trip_are_not_ours(self):
        plan = self.plans["xysg"] = two_stops(self.plans["xysg"])
        other = self.ledger()
        first, second = plan.nests[0], plan.nests[2]
        port = self.ports["xysg"] = self.port("xysg", ids=(second.sid,))

        def open_after_peer(region, trip):
            other._record(first, "pending")
            other._confirm(first, lambda: True)
            return self.open_trip(region, trip)

        result = self.sweep(regions=("xysg",), opener=open_after_peer)
        self.assertEqual(port.actions, DONE)
        self.assertEqual((result.trips, result.new_picks), (1, 1))
        self.assertEqual([sid for _, sid, state in result.states if state == "picked"], [first.sid, second.sid])
        self.assertEqual(self.sweep(regions=("xysg",)).new_picks, 0)

    def test_other_connection_completed_whole_trip_before_or_during_open(self):
        for phase in ("progress", "open"):
            self.book, other = self.ledger(phase), self.ledger(phase)
            nest = self.plans["xysg"].nests[0]
            self.opened.clear()
            self.ports["xysg"] = self.port("xysg")

            def finish():
                other._record(nest, "pending")
                other._confirm(nest, lambda: True)

            def progress(message):
                if phase == "progress" and "核实入口" in message:
                    finish()

            def opener(region, trip):
                if phase == "open":
                    finish()
                return self.open_trip(region, trip)

            with self.subTest(phase=phase):
                result = self.sweep(regions=("xysg",), opener=opener, progress=progress)
                self.assertEqual((result.new_picks, result.trips), (0, 0))
                self.assertEqual(result.states[0], ("xysg", nest.sid, "picked"))
                self.assertEqual(self.ports["xysg"].actions, ["release"] if phase == "open" else [])

    def test_other_cycle_pending_during_arrival_blocks_first_submission(self):
        # 在同一线程用第二个连接模拟其他进程。_busy 只能保证本进程互斥。
        other = self.ledger("old")
        pending = self.plans["fls"].nests[0]
        first = self.ports["xysg"]
        arrive = first.arrive

        def late_pending(*args):
            arrived = arrive(*args)
            other._record(pending, "pending")
            return arrived

        first.arrive = late_pending
        with self.assertRaises(Hold):
            self.sweep()
        self.assertEqual(self.opened, ["xysg"])
        self.assertEqual(self.book.status(pending), "pending")
        self.assertEqual(first.actions, ["arrive", "release"])
        self.assertIsNone(self.book.status(self.plans["xysg"].nests[0]))

    def test_reentry_in_either_direction_never_releases_active_port_or_lock(self):
        for outer in ("single", "sweep"):
            self.book = self.ledger(outer, memory=True)
            active = self.port("xysg")
            self.ports["xysg"] = active
            nested_open = Mock(side_effect=AssertionError("重入不应创建端口"))
            release = active.release
            checks = []

            def nested():
                # 连续两轮反向重入，防止一次失败误释放外层的锁或端口。
                for _ in range(2):
                    with self.assertRaisesRegex(Hold, "已有拾蛋"):
                        self.sweep(opener=nested_open)
                    with self.assertRaisesRegex(Hold, "已有拾蛋"):
                        self.single(active)
                self.assertNotIn("release", active.actions)
                checks.append(True)

            def releasing():
                nested()
                release()

            with self.subTest(outer=outer), patch.object(active, "release", releasing):
                original = active.arrive

                def arrival(*args):
                    nested()
                    return original(*args)

                active.arrive = arrival
                if outer == "single":
                    self.single(active)
                else:
                    self.sweep(regions=("xysg",))
            nested_open.assert_not_called()
            self.assertEqual(len(checks), 2)
            self.assertEqual(active.actions, DONE)
            self.assertEqual(self.sweep(regions=("xysg",), opener=nested_open).trips, 0)

    def test_cancel_after_first_release_then_reopen_only_outstanding_map(self):
        first = self.ports["xysg"]
        with self.assertRaises(Hold):
            self.sweep(stopped=lambda: "release" in first.actions)
        self.assertEqual(self.opened, ["xysg"])
        self.assertEqual(first.actions, DONE)
        self.assertFalse(self.ports["fls"].actions)
        self.opened.clear()
        result = self.sweep(book=self.ledger())
        self.assertEqual((self.opened, result.new_picks, result.trips), (["fls"], 1, 1))
        self.assertEqual(self.ports["fls"].actions, DONE)
        self.opened.clear()
        resumed = self.sweep(book=self.ledger())
        self.assertEqual((resumed.states, resumed.new_picks, resumed.trips), (result.states, 0, 0))
        self.assertFalse(self.opened)

    def test_release_error_stops_queue_and_unlocks_without_replaying_success(self):
        first = self.ports["xysg"]
        release = first.release

        def lost():
            release()
            raise OSError("模拟释放端口时断线")

        first.release = lost
        with self.assertRaises(OSError):
            self.sweep()
        self.assertEqual(self.opened, ["xysg"])
        self.assertEqual(first.actions, DONE)
        self.assertFalse(self.ports["fls"].actions)
        resumed = FakeDriver()
        self.assertEqual(self.single(resumed), (("eggNest.a", "picked"),))
        self.assertEqual(resumed.actions, ["release"])

    def test_config_and_directory_rechecked_between_ports(self):
        for change in ("paid", "risk", "catalog"):
            self.opened.clear()
            self.config = {RISK: True}
            original = self.catalog.points
            first = self.port("xysg")
            self.ports["xysg"] = first

            def release():
                first.actions.append("release")
                if change == "catalog":
                    self.catalog.points = original[:-1]
                else:
                    self.config[PAID if change == "paid" else RISK] = change == "paid"

            first.release = release
            book = self.ledger(memory=True)
            with self.subTest(change=change), self.assertRaises(Hold):
                self.sweep(book=book)
            self.assertEqual(self.opened, ["xysg"])
            self.assertEqual(first.actions, DONE)
            self.assertEqual(book.status(self.plans["xysg"].nests[0]), "picked")
            self.catalog.points = original

    def test_second_map_must_advance_epoch_even_with_identical_sid(self):
        for epoch in (2, 3):
            first = self.ports["xysg"] = self.port("xysg")
            second = self.ports["fls"] = self.port("fls", epoch=epoch)
            book = self.ledger(memory=True)
            with self.subTest(epoch=epoch), self.assertRaises(Hold):
                self.sweep(book=book)
            self.assertEqual(first.actions, DONE)
            self.assertEqual(second.actions[-1], "release")
            self.assertNotIn("pick", second.actions)
            self.assertEqual(book.status(self.plans["xysg"].nests[0]), "picked")
            self.assertIsNone(book.status(self.plans["fls"].nests[0]))

    def test_new_epoch_can_bind_at_second_arrival(self):
        second = self.ports["fls"]
        second.identity = ("test-A", 7, 3)
        arrive = second.arrive

        def renewed(*args):
            second.identity = ("test-A", 7, 4)
            return arrive(*args)

        second.arrive = renewed
        self.assertEqual(self.sweep().new_picks, 2)
        self.assertEqual(second.actions, DONE)

    def test_city_frame_from_previous_generation_cannot_confirm_same_sid(self):
        second = self.ports["fls"] = self.port("fls", epoch=3)
        second.identity = ("test-A", 7, 4)
        with self.assertRaises(Hold):
            self.sweep()
        self.assertEqual(second.actions, ["arrive", "release"])
        self.assertEqual(self.book.status(self.plans["xysg"].nests[0]), "picked")
        self.assertIsNone(self.book.status(self.plans["fls"].nests[0]))

    def test_empty_and_previously_unknown_are_not_new_picks_on_resume(self):
        first = self.ports["xysg"]
        point = self.directory.get("xysg", "eggNest.a")
        first.frames = iter(replace(f, ground=10.) for f in empty(point))
        self.book._record(self.plans["fls"].nests[0], "unknown")
        result = self.sweep()
        self.assertEqual((result.new_picks, result.trips), (0, 1))
        self.assertEqual([state for _, sid, state in result.states if sid == point.sid], ["empty", "unknown"])
        self.assertEqual(first.actions, ["arrive", "rejoin", "release"])
        self.opened.clear()
        again = self.sweep(book=self.ledger())
        self.assertEqual((again.states, again.new_picks, again.trips), (result.states, 0, 0))
        self.assertFalse(self.opened)

    def test_second_map_session_change_or_clock_rollback_blocks_arrival(self):
        for mode in ("session", "clock"):
            self.ports["xysg"] = self.port("xysg")
            second = self.ports["fls"] = self.port("fls")
            if mode == "session":
                second.identity = ("test-A", 8, 4)
            else:
                second.t = 10.3  # 早于上一图回执 10.385，后续帧本身仍是递增的。
            with self.subTest(mode=mode), self.assertRaises(Hold):
                self.sweep(book=self.ledger(memory=True))
            self.assertEqual(second.actions, ["release"])

    def test_cross_map_disconnect_after_submit_keeps_pending_no_replay(self):
        second = self.ports["fls"]
        nest = self.plans["fls"].nests[0]
        pick = second.pick_once

        def lost(*args):
            pick(*args)
            self.assertEqual(self.ledger("next").status(nest), "pending")
            raise OSError("模拟断线")

        second.pick_once = lost
        with self.assertRaises(OSError):
            self.sweep()
        self.assertEqual(second.actions, ["arrive", "pick", "release"])
        self.assertEqual(self.book.status(self.plans["xysg"].nests[0]), "picked")
        self.opened.clear()
        for cycle in ("one", "next"):
            with self.assertRaises(Hold):
                self.sweep(book=self.ledger(cycle))
        self.assertFalse(self.opened)
        self.assertEqual(self.book.status(nest), "pending")

    def test_expired_second_map_submit_stops_before_second_stop(self):
        self.plans["fls"] = two_stops(self.plans["fls"])
        second = self.ports["fls"]
        second.duration = 5.
        second.observe = Mock(wraps=second.observe)
        with self.assertRaises(Hold):
            self.sweep()
        self.assertEqual(self.ports["xysg"].actions, DONE)
        self.assertEqual(second.observe.call_count, 2)
        self.assertEqual(second.actions, ["arrive", "pick", "release"])
        self.assertEqual(self.book.status(self.plans["fls"].nests[0]), "pending")
        self.assertIsNone(self.book.status(self.plans["fls"].nests[2]))
        self.assertTrue(self.book.unresolved())

    def test_two_stops_same_trip_keep_epoch_and_rejoin_before_next_map(self):
        self.plans["xysg"] = two_stops(self.plans["xysg"])
        first = self.ports["xysg"] = self.port("xysg", ids=("eggNest.a", "eggNest.c"))
        result = self.sweep()
        self.assertEqual((result.trips, result.new_picks), (2, 3))
        self.assertEqual(first.actions, DONE[:-1]*2 + ["release"])
        self.assertEqual(self.ports["fls"].actions, DONE)
        self.assertEqual([state for region, _, state in result.states if region == "xysg"],
                         ["picked", "scout", "picked", "unseen"])

    def test_same_trip_second_stop_cannot_rebind_before_opening_next_region(self):
        plan = self.plans["xysg"] = two_stops(self.plans["xysg"])
        first = self.ports["xysg"] = self.port("xysg", ids=("eggNest.a", "eggNest.c"))
        arrive = first.arrive

        def changed(trip, index, stop):
            if stop.nest == plan.nests[2]:
                first.identity = ("test-A", 7, 4)
            return arrive(trip, index, stop)

        first.arrive = changed
        first.observe = Mock(wraps=first.observe)
        with self.assertRaises(Hold):
            self.sweep()
        self.assertEqual(first.actions, ["arrive", "pick", "rejoin", "arrive", "release"])
        self.assertEqual(first.observe.call_count, 3)
        self.assertEqual(self.opened, ["xysg"])
        self.assertEqual(self.book.status(plan.nests[0]), "picked")
        self.assertIsNone(self.book.status(plan.nests[2]))

    def test_failure_rejoining_first_stop_never_continues_and_resume_skips_it(self):
        plan = self.plans["xysg"] = two_stops(self.plans["xysg"])
        first = self.ports["xysg"]
        first.returned = False
        with self.assertRaises(Hold):
            self.sweep()
        self.assertEqual(first.actions, DONE)
        self.assertEqual(self.opened, ["xysg"])
        self.assertEqual(self.book.status(plan.nests[0]), "picked")
        self.assertIsNone(self.book.status(plan.nests[2]))
        self.ports["xysg"] = self.port("xysg", epoch=5, start=30., ids=("eggNest.c",))
        self.ports["fls"] = self.port("fls", epoch=6, start=40.)
        result = self.sweep(book=self.ledger())
        self.assertEqual((result.trips, result.new_picks), (2, 2))
        self.assertEqual(self.ports["xysg"].actions, DONE)
        self.assertEqual(self.book.status(plan.nests[2]), "picked")

