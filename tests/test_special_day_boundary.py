"""北京时间 04:00 合成回归。只用假时钟、内存事件和临时存档。"""
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from apmap.bsm import special_kibo
from apmap.bsm.special_kibo import IconTracks, SpecialKiboMonitor
from apmap.bsm.sweep import sweep_day_key
from src.kibo import map_service, records, sweep_store
from src.kibo.kibo_marks import KiboMarks
from src.kibo.special_alerts import SpecialAlerts


RESET = datetime(2027, 1, 1, 4, tzinfo=records.BEIJING)
BEFORE = RESET - timedelta(seconds=.25)
OLD = "2026-12-31"
NEW = "2027-01-01"
PRECISE = ("xysg", 1024., 1024., False, .96, "小地图图标推算", 8., None)
SITE = sweep_store.SweepPoint("example", "合成群落", 1024., 1024., "可捕捉奇波")


class Boundary(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = BEFORE
        self.clock = lambda: self.now.timestamp()
        self.mono = lambda: 100. + (self.now - RESET).total_seconds()
        clock = SimpleNamespace(time=self.clock, perf_counter=self.mono, monotonic=self.mono)
        for module in (map_service, records, special_kibo):
            self.enterContext(patch.object(module, "time", clock))
        self.marks = KiboMarks(self.root / "marks.json", clock=self.clock)
        self.service = map_service.MapService(marks=self.marks, clock=self.clock)
        self.book = records.RecordBook(self.root / "book.jsonl")
        self.events = []
        self.service.listeners.append(self.listen)

    def listen(self, name, payload):
        self.events.append(name)
        if name == "special_kibo_record":
            self.book.add(payload["region"], payload["x"], payload["y"], None, "apmap_notice",
                          mark_id=payload["id"])
            return True

    def batch(self):
        return ("special_kibo_batch", (self.service.generation, self.mono(), None, (PRECISE,), True))

    def deliver(self, event):
        self.service.worker = SimpleNamespace(drain=lambda: (event,), include_frame_source=True)
        self.service.poll()

    def test_beijing_day_agrees_at_year_boundary_even_from_utc_minus_ten(self):
        for dt, day in ((BEFORE, OLD), (RESET, NEW), (RESET + timedelta(hours=23), NEW)):
            self.assertEqual(sweep_day_key(dt.astimezone(timezone(timedelta(hours=-10)))), day)
            self.assertEqual(KiboMarks._day(dt.timestamp()), day)
            self.assertEqual(records.game_day(dt.strftime("%Y-%m-%d %H:%M:%S")), day)

    def test_fresh_frames_each_day_survive_record_dedup_and_old_deletion(self):
        self.deliver(self.batch())
        mark, = self.marks.marks()
        self.assertTrue(self.marks.delete(mark["id"]))
        self.now = RESET
        self.service.state()
        self.assertFalse(self.marks.data["deleted"])
        self.deliver(self.batch())
        current, = self.marks.marks()
        self.assertNotEqual(current["id"], mark["id"])
        self.assertEqual([records.game_day(r.time_bj) for r in self.book.all()], [OLD, NEW])
        self.assertEqual(self.events.count("special_kibo_record"), 2)

    def test_same_mark_id_cannot_merge_across_refresh(self):
        for t in (BEFORE, BEFORE, RESET, RESET):
            self.book.add("fls", 1100., 1200., None, "apmap_notice", now=t.timestamp(), mark_id="same")
        self.assertEqual([records.game_day(r.time_bj) for r in self.book.all()], [OLD, NEW])

    def test_delayed_yesterday_batch_cannot_create_today_mark_record_or_notice(self):
        queued = self.batch()
        self.now = RESET
        self.deliver(queued)
        self.assertEqual((len(self.marks.marks()), len(self.book.all()), self.service.state().notice),
                         (0, 0, None))

    def test_delayed_precise_frame_cannot_recreate_deleted_yesterday_mark(self):
        old = self.marks.observe(*PRECISE[:4])
        self.marks.delete(old["id"])
        queued = ("special_kibo_frame", (self.service.generation, self.mono(), (PRECISE,)))
        self.now = RESET
        self.deliver(queued)
        self.assertEqual(len(self.marks.marks(include_suspect=True)), 0)

    def test_reentrant_day_change_during_notification_cannot_commit_old_confirmation(self):
        def advance(name, payload):
            if name == "special_kibo_seen":
                self.now = RESET
                self.service.state()  # 从监听器重入，会清空昨日标点

        self.service.listeners.append(advance)
        self.deliver(self.batch())
        self.assertEqual((len(self.marks.marks()), len(self.book.all()), self.service.state().notice),
                         (0, 0, None))

    def test_listener_rollover_before_book_or_another_observation_cancels_rest_of_batch(self):
        def rollover(name, payload):
            if name == "special_kibo_record":
                self.now = RESET

        self.service.listeners.insert(0, rollover)
        other = ("fls", *PRECISE[1:])
        self.deliver(("special_kibo_batch", (0, self.mono(), None, (PRECISE, other), True)))
        self.assertNotIn("special_kibo_record", self.events)
        self.assertFalse(self.service._recorded_marks or self.service._retry_after)
        self.assertFalse(self.marks.marks() or self.book.all() or self.service.state().notice)

    def test_replayed_or_stale_or_invalid_batch_never_reenters_listeners(self):
        self.now = RESET + timedelta(seconds=20)
        for stamp in (self.mono() - 1.51, self.mono() + .01, 1, None, False, float("nan"), float("inf")):
            self.deliver(("special_kibo_batch", (0, stamp, None, (PRECISE,), True)))
        self.assertEqual(self.events, [])
        self.service.listeners.append(lambda name, _: self.service.poll() if name == "special_kibo_seen" else None)
        self.deliver(self.batch())
        self.deliver(self.batch())
        self.assertEqual(self.events, ["special_kibo_seen", "special_kibo_record", "special_kibo"])
        self.assertEqual(self.marks.marks()[0]["hits"], 1)

    def test_newer_batch_in_listener_prevents_old_notice_and_book_callback(self):
        self.now = RESET + timedelta(seconds=2)
        queue = [self.batch()]
        self.service.worker = SimpleNamespace(drain=lambda: (queue.pop(),), include_frame_source=True)

        def reenter(name, payload):
            if name == "special_kibo_seen" and payload[0] == "xysg":
                self.now += timedelta(seconds=.25)
                queue.append(("special_kibo_batch", (0, self.mono(), None, (("fls", *PRECISE[1:]),), True)))
                self.service.poll()

        self.service.listeners.insert(0, reenter)
        self.service.poll()
        self.assertEqual([r.region for r in self.book.all()], ["fls"])
        self.assertEqual(self.events.count("special_kibo"), 1)

    def test_slow_callback_cannot_restart_notice_clock(self):
        self.now = RESET + timedelta(seconds=2)

        def delay(name, payload):
            if name == "special_kibo_seen":
                self.now += timedelta(seconds=10)

        self.service.listeners.append(delay)
        self.deliver(self.batch())
        self.assertFalse(self.service.state().notice)
        self.assertNotIn("special_kibo", self.events)
        self.assertFalse(self.book.all())
        self.service.listeners.remove(delay)
        self.deliver(self.batch())
        self.assertEqual(len(self.book.all()), 1)

    def test_delayed_frame_scan_and_coverage_are_not_today_evidence(self):
        fix = SimpleNamespace(region="xysg", x=1., y=2., t=self.clock(), score=.99)
        frame = ("frame", (0, fix, "已定位", 1., 8., 0., self.clock(), False))
        old = ("sweep_fix", (0, fix, False, self.mono()))
        self.deliver(frame)
        self.assertTrue(self.service.state().fix)
        self.service.record_scan(fix)
        self.now = RESET
        self.events.clear()
        self.deliver(frame)
        self.deliver(old)
        self.service.record_scan(fix)
        self.assertFalse(self.service.scans or self.events or self.service.state().fix)
        fix.t = self.clock()
        self.deliver(("sweep_fix", (0, fix, False, self.mono())))
        self.service.record_scan(fix)
        self.assertEqual((self.events, len(self.service.scans)), (["sweep_fix"], 1))

    def test_first_today_banner_survives_attach_after_capture_old_button_is_inert(self):
        self.service._next_generation()
        queue = []
        self.service.worker = SimpleNamespace(drain=lambda: tuple(queue), include_frame_source=True)
        yesterday = SpecialAlerts.attach(self.service, clock=self.mono)
        self.now += timedelta(seconds=.1)
        queue.append(self.batch())
        self.service.poll()
        button = yesterday.view()
        self.assertIsNotNone(yesterday.locate(button))
        self.now = RESET
        queue.append(self.batch())
        self.now += timedelta(seconds=.1)
        today = SpecialAlerts.attach(self.service, clock=self.mono)
        self.service.poll()
        self.assertIsNot(today, yesterday)
        self.assertTrue(yesterday.view().stopped)
        self.assertFalse(yesterday.acknowledge(button))
        self.assertIsNone(today.locate(button))
        self.assertEqual(today.view().session_marks, 1)
        self.assertIsNotNone(today.locate(today.view()))
        self.assertEqual(len(self.book.all()), 2)

    def test_banner_cannot_reuse_old_mark_before_ui_poll(self):
        self.service._next_generation()
        self.service.worker = SimpleNamespace(drain=lambda: (self.batch(),), include_frame_source=True)
        alerts = SpecialAlerts.attach(self.service, clock=self.mono)
        self.now += timedelta(seconds=.1)
        self.service.poll()
        banner = alerts.view()
        self.assertTrue(banner.places)
        self.now = RESET
        self.assertFalse(alerts.acknowledge(banner))
        self.assertIsNone(alerts.locate(banner))
        self.assertEqual(alerts.view().session_marks, 0)

    def test_legacy_relative_clock_keeps_its_generation_and_fresh_receipt(self):
        self.service.worker = SimpleNamespace(drain=lambda: (("special_kibo_batch", (0, 1., None, (PRECISE,), True)),))
        self.service.poll()
        self.assertEqual(len(self.book.all()), 1)
        self.service._next_generation()
        self.service.poll()
        self.assertEqual(self.events.count("special_kibo_record"), 1)

    def test_late_old_timestamp_does_not_destroy_today_mark_or_deletion(self):
        self.now = RESET
        current = self.marks.observe("fls", 3000., 3000., False)
        removed = self.marks.observe("fls", 4000., 4000., False)
        self.marks.delete(removed["id"])
        self.marks.observe(*PRECISE[:4], now=BEFORE.timestamp())
        reopened = KiboMarks(self.marks.path, clock=self.clock)
        self.assertEqual(([m["id"] for m in reopened.marks()], [m["id"] for m in reopened.data["deleted"]]),
                         ([current["id"]], [removed["id"]]))

    def test_invalid_or_future_observation_date_cannot_change_existing_mark_file(self):
        self.marks.observe(*PRECISE[:4])
        before = self.marks.path.read_bytes()
        for stamp in (RESET.timestamp(), True, -1, float("nan"), float("inf"), 10**25):
            with self.subTest(stamp=stamp):
                self.assertIsNone(self.marks.observe(*PRECISE[:4], now=stamp))
                self.assertEqual(self.marks.path.read_bytes(), before)

    def test_independent_notice_and_edge_cannot_borrow_old_event_at_refresh(self):
        edge = (*PRECISE[:3], True, .95, "边缘", 55., None)
        stamp = self.mono()
        self.now = RESET
        self.deliver(("special_kibo", stamp))
        self.deliver(("special_kibo_batch", (0, stamp, edge, (), True)))
        self.assertFalse(self.events or self.service.state().notice or self.marks.suspect_count())
        self.deliver(("special_kibo_batch", (0, self.mono(), edge, (), True)))
        self.assertEqual(self.marks.suspect_count(), 1)
        self.assertFalse(self.book.all())
        self.assertTrue(self.service.state().notice)

    def test_clock_jitter_across_reset_does_not_clear_today_twice(self):
        self.now = RESET
        self.deliver(self.batch())
        mark, = self.marks.marks()
        self.now = BEFORE
        self.service.state()
        self.now = RESET + timedelta(seconds=.25)
        self.service.state()
        self.assertEqual([m["id"] for m in self.marks.marks()], [mark["id"]])

    def test_reopening_during_rollback_keeps_the_persisted_day_and_rejects_old_events(self):
        self.now = RESET
        self.deliver(self.batch())
        before = self.marks.path.read_bytes()
        self.now = BEFORE
        self.marks = KiboMarks(self.marks.path, clock=self.clock)
        self.service = map_service.MapService(self.marks)
        self.service.listeners.append(self.listen)
        self.events.clear()
        self.deliver(self.batch())
        self.assertEqual(self.events, [])
        self.assertEqual(self.marks.path.read_bytes(), before)
        self.now = RESET + timedelta(seconds=.25)
        self.deliver(self.batch())
        self.assertEqual((self.marks.marks()[0]["hits"], len(self.book.all())), (2, 1))

    def test_notice_queried_before_next_poll_does_not_use_yesterday(self):
        self.deliver(self.batch())
        self.now = RESET
        self.assertEqual(self.service.mark_notice("xysg"), "还没定出位置，再看几眼就有了")

    def test_producer_resets_votes_rays_and_cooldown_on_first_fresh_frame(self):
        self.now = BEFORE - timedelta(seconds=.25)
        tracks, monitor = IconTracks(), SpecialKiboMonitor()
        for i in range(2):
            self.assertFalse(tracks.confirmed([PRECISE], memoryview(bytes([i])), self.mono(), .25))
            self.now += timedelta(seconds=.25)
        self.now = BEFORE
        self.assertFalse(monitor.stable_edge("xysg", 0.))
        self.assertTrue(monitor.update(True, self.mono(), confirmed=True))
        self.now = RESET
        self.assertFalse(monitor.stable_edge("xysg", 0.))
        self.assertTrue(monitor.update(True, self.mono(), confirmed=True))
        for i in range(3):
            result = tracks.confirmed([PRECISE], memoryview(bytes([i+2])), self.mono(), .25)
            self.assertEqual(result, [PRECISE] if i == 2 else [])
            self.now += timedelta(seconds=.25)

    def test_producer_rejects_late_first_sample_and_restarts_two_vote_pair(self):
        monitor, tracks = SpecialKiboMonitor(), IconTracks()
        paired = (*PRECISE[:5], "小地图位置＋画面标记", *PRECISE[6:])
        old_stamp = self.mono()
        self.now = RESET
        self.assertFalse(monitor.update(True, old_stamp, confirmed=True))
        self.assertFalse(tracks.confirmed([paired], memoryview(b"a"), old_stamp, .25))
        self.assertFalse(monitor.update(True, self.mono()))
        self.assertFalse(tracks.confirmed([paired], memoryview(b"b"), self.mono(), .25))
        self.now += timedelta(seconds=.25)
        self.assertTrue(monitor.update(True, self.mono()))
        self.assertEqual(tracks.confirmed([paired], memoryview(b"c"), self.mono(), .25), [paired])

    def test_fresh_day_does_not_inherit_single_unlocated_hit(self):
        monitor = SpecialKiboMonitor()
        self.assertFalse(monitor.update(True, self.mono()))
        self.now = RESET
        self.assertFalse(monitor.update(True, self.mono()))
        self.now += timedelta(seconds=.25)
        self.assertTrue(monitor.update(True, self.mono()))

    def test_delayed_old_sample_does_not_clear_new_votes_or_rearm_cooldown(self):
        monitor, tracks = SpecialKiboMonitor(), IconTracks()
        old = self.mono()
        self.now = RESET
        self.assertTrue(monitor.update(True, self.mono(), confirmed=True))
        for i in range(2):
            self.assertFalse(tracks.confirmed([PRECISE], memoryview(bytes([i])), self.mono(), .25))
            self.now += timedelta(seconds=.25)
        self.assertFalse(monitor.update(True, old, confirmed=True))
        self.assertFalse(tracks.confirmed([PRECISE], memoryview(b"old"), old, .25))
        self.assertFalse(monitor.update(True, self.mono(), confirmed=True))
        self.assertEqual(tracks.confirmed([PRECISE], memoryview(b"new"), self.mono(), .25), [PRECISE])

    def test_boundary_in_old_rim_sample_cannot_complete_first_new_edge(self):
        monitor = SpecialKiboMonitor()
        old = self.mono()
        self.now = RESET
        self.assertFalse(monitor.stable_edge("xysg", .5))
        self.assertFalse(monitor.update(False, old))
        self.assertFalse(monitor.stable_edge("xysg", .5))
        self.assertTrue(monitor.stable_edge("xysg", .5))

    def test_repeated_temporary_wall_rollback_with_monotonic_clock_keeps_stored_day(self):
        self.now = RESET
        self.deliver(self.batch())
        first, = self.marks.marks()
        self.now = BEFORE
        self.service.worker = SimpleNamespace(drain=lambda: (("special_kibo_batch", (0, 100.1, None,
                                                (("fls", *PRECISE[1:]),), True)),), include_frame_source=True)
        with patch.object(map_service.time, "perf_counter", return_value=100.1):
            self.service.poll()
        self.assertEqual(self.marks.data["day"], NEW)
        self.assertIsNone(self.marks.observe("fls", 22., 22., False))
        self.now = RESET + timedelta(seconds=.5)
        self.assertEqual(self.marks.marks(), [first])
        self.assertEqual(len(self.book.all()), 1)


class DailyCoverage(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = BEFORE
        # SweepStore 使用 bsm.sweep 的别名，替换实际导入的模块时钟。
        module = sys.modules[sweep_store.SweepTracker.__module__]
        self.enterContext(patch.object(module, "datetime", SimpleNamespace(now=lambda tz: self.now.astimezone(tz))))
        self.store = sweep_store.SweepStore(Path(folder.name) / "sweep.json", legacy=None)
        self.tracker = self.store.tracker
        self.tracker.record("xysg", SITE.x, SITE.y, mono=99.75)
        self.store.dirty = True
        self.store.flush()
        self.assertEqual(self.tracker.day, OLD)
        self.assertFalse(self.uncovered())

    def uncovered(self):
        future = Future()
        self.store.requests.put(("xysg", (SITE,), future))
        self.store.answer_requests()
        return future.result(timeout=0)

    def test_request_after_reset_before_next_fix_must_not_skip_old_coverage(self):
        self.now = RESET
        self.assertEqual((len(self.uncovered()), self.tracker.day, self.store.dirty), (1, NEW, True))

    def test_explicit_day_refresh_and_reopen_both_drop_old_coverage(self):
        self.now = RESET
        self.assertTrue(self.tracker.ensure_fresh_day())
        self.assertEqual(self.uncovered(), (SITE,))
        reopened = sweep_store.SweepStore(self.store.path, legacy=None)
        self.assertEqual(reopened.tracker.day, NEW)
        self.assertEqual(reopened.tracker.stats("xysg", (SITE,))["uncovered"], [SITE])

    def test_delayed_old_fix_must_not_repaint_today_after_explicit_reset(self):
        self.now = RESET
        self.tracker.ensure_fresh_day()
        self.tracker.record("xysg", SITE.x, SITE.y, now=BEFORE, mono=99.75)
        self.assertEqual((self.tracker.day, len(self.uncovered())), (NEW, 1))

    def test_query_crossing_refresh_does_not_issue_yesterdays_result(self):
        original = self.tracker.stats

        def late(*args):
            result = original(*args)
            self.now = RESET
            return result

        with patch.object(self.tracker, "stats", late), self.assertRaisesRegex(ValueError, "刷新"):
            self.uncovered()
        self.assertTrue(self.store.dirty)
        self.assertEqual(self.uncovered(), (SITE,))

    def test_clock_rollback_preserves_new_coverage_and_rejects_lookup(self):
        self.now = RESET
        self.tracker.record("xysg", SITE.x, SITE.y, mono=100.)
        self.now = BEFORE
        self.tracker.record("fls", SITE.x, SITE.y, mono=100.25)
        with self.assertRaisesRegex(ValueError, "时钟"):
            self.uncovered()
        self.now = RESET
        self.assertFalse(self.uncovered())
        self.assertEqual(self.tracker.stats("fls", (SITE,))["uncovered"], [SITE])

    def test_reset_clears_two_regions_and_disables_old_undo(self):
        self.tracker.record("fls", SITE.x, SITE.y, mono=99.75)
        self.assertTrue(self.tracker.clear("fls"))
        self.tracker.record("fls", SITE.x, SITE.y, mono=99.80)
        self.now = RESET
        self.assertEqual(self.uncovered(), (SITE,))
        self.assertFalse(self.tracker.undo_clear("fls"))
        self.assertEqual(self.tracker.stats("fls", (SITE,))["uncovered"], [SITE])
        self.store.flush()
        reopened = sweep_store.SweepStore(self.store.path, legacy=None)
        self.assertEqual(reopened.tracker.day, NEW)
        self.assertFalse(reopened.tracker.grids)

    def test_refresh_after_ui_answer_before_reader_wakes_rejects_old_snapshot(self):
        # 在当前线程交付 Future，精确模拟等待者跨日才读到答复。
        def finish(request):
            request[-1].set_result(())
            self.now = RESET

        self.store.requests = SimpleNamespace(put=finish)
        with self.assertRaisesRegex(ValueError, "刷新"):
            self.store.uncovered("xysg", (SITE,))
