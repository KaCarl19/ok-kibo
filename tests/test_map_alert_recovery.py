"""内置地图的提醒、同帧重定位与持久化，只使用临时合成场景。"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import test_manual_region as sim
from src.kibo.kibo_marks import KiboMarks
from src.kibo.map_service import MapService, load_apmap
from src.ui.MapTab import MapTab


class AlertRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.json"
        self.store = KiboMarks(self.path)
        self.svc = MapService(self.store)
        self.book = Mock()

        def ui(event, payload):
            if event in ("special_kibo", "special_kibo_record"):
                return MapTab._on_event(
                    SimpleNamespace(service=self.svc, book=self.book, canvas=Mock()), event, payload)

        self.svc.listeners.append(ui)

    def run_frames(self, frames, home, hz=4):
        app = load_apmap()
        center = sim.loc.CENTER
        with (patch.object(sim, "MapService", return_value=self.svc),
              patch.object(app.special_kibo, "load_template", return_value=object()),
              patch.object(app.special_kibo, "detect_score", return_value=(True, .92)),
              patch.object(app.special_kibo, "detect_location",
                           return_value=(True, .92, (center[0]+20, center[1]))),
              patch.object(app.kibo_screen, "clamped", return_value=False),
              patch.object(app.kibo_screen, "marker", return_value=None)):
            svc, _, events = sim.simulate(frames, home=home, alerts=True, hz=hz)
        self.assertFalse(svc.worker.special_kibo_failed)
        return events

    def test_verified_current_frame_is_first_of_three_independent_votes(self):
        fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        events = self.run_frames([sim.sample(100+i) for i in range(4)], fix)
        self.assertEqual([t for t,e,p in events if e == "frame" and p[1]], [.25,.5,.75])
        self.assertEqual([t for t,e,p in events if e == "special_kibo"], [.75])
        mark, = KiboMarks(self.path).marks()
        self.assertAlmostEqual(mark["x"], 512 + 20*1.74)
        self.assertEqual(self.book.add.call_count, 1)

    def test_no_fix_two_hits_alert_but_no_point_or_record(self):
        events = self.run_frames([sim.sample(100+i) for i in range(6)], None)
        self.assertEqual([t for t,e,p in events if e == "special_kibo"], [.25])
        self.assertFalse(self.store.marks(include_suspect=True))
        self.book.add.assert_not_called()

    def test_auto_change_rearms_fresh_discoveries_within_one_generation(self):
        from dataclasses import replace
        app = load_apmap()
        home = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        original = app.Tracker.step

        def switched(tracker, frame, now, **kwargs):
            fix, state, detail = original(tracker, frame, now, **kwargs)
            if now >= 1. and fix is not None:
                fix = replace(fix, region="fls")
            return fix, state, detail

        with (patch.object(sim, "MapService", return_value=self.svc),
              patch.object(app.Tracker, "step", switched),
              patch.object(app.special_kibo, "load_template", return_value=object()),
              patch.object(app.special_kibo, "detect_score", return_value=(False, .1)),
              patch.object(app.special_kibo, "detect_location", return_value=(True, .92, (165, 150))),
              patch.object(app.kibo_screen, "clamped", return_value=False),
              patch.object(app.kibo_screen, "marker", return_value=None)):
            _, _, events = sim.simulate([sim.sample(100+i) for i in range(8)],
                                        selected=None, foreign=home, alerts=True, hz=4)
        self.assertFalse(self.svc.worker.special_kibo_failed)
        self.assertEqual([(t,p["region"]) for t,e,p in events if e == "special_kibo_record"],
                         [(.75, "xysg"), (1.5, "fls")])
        self.assertEqual([t for t,e,_ in events if e == "special_kibo"], [.75, 1.5])
        self.assertEqual(self.book.add.call_count, 2)

    def test_cooldown_survives_recovery_with_identical_pixels(self):
        fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        votes = iter((None, fix))
        frames = [sim.sample(100+i) for i in range(10)]
        frames.extend([sim.sample(109), sim.sample(110), sim.sample(111)])
        events = self.run_frames(frames, lambda: next(votes, fix))
        self.assertEqual([t for t,e,_ in events if e == "special_kibo"], [.25])
        self.assertEqual([t for t,e,_ in events if e == "special_kibo_record"], [3.])
        self.assertIn("没定出位置", self.svc.mark_notice("xysg"))
        self.book.add.assert_called_once()

    def test_frozen_unlocated_frame_is_only_one_vote(self):
        events = self.run_frames([sim.sample()] * 12, None)
        self.assertFalse([e for _, e, _ in events if e == "special_kibo"])
        self.assertFalse(self.store.marks(include_suspect=True))
        self.book.add.assert_not_called()

    def test_short_recovery_with_two_failed_searches_lands_before_icon_leaves(self):
        for hz in (4, 5, 8):
            with self.subTest(hz=hz):
                fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
                votes = iter((None, None))
                self.store = KiboMarks(self.path.with_name(f"t{hz}.json"))
                new = MapService(self.store)
                new.listeners.extend(self.svc.listeners[:1])
                self.svc = new
                self.book.reset_mock()
                events = self.run_frames([sim.sample(100+i) for i in range(5*hz)],
                                         lambda: next(votes, fix), hz=hz)
                self.assertEqual(len([1 for _,e,_ in events if e == "special_kibo"]), 1)
                self.assertEqual(len(KiboMarks(self.store.path).marks()), 1)
                self.book.add.assert_called_once()

    def test_alert_bounds_search_rate_and_does_not_invent_fix(self):
        app = load_apmap()
        schedules = {}
        frames = [sim.sample(100+i) for i in range(64)]
        for mode in ("clear", "frozen", "hit"):
            with (patch.object(app.special_kibo, "load_template", return_value=object()),
                  patch.object(app.special_kibo, "detect_score", return_value=(mode!="clear", .92))):
                svc, searches, events = sim.simulate(
                    [frames[0]]*64 if mode=="frozen" else frames, alerts=True, hz=4)
            self.assertFalse(svc.worker.special_kibo_failed)
            self.assertEqual(len([1 for _,e,_ in events if e=="special_kibo"]), int(mode=="hit"))
            self.assertFalse(any(e in ("special_kibo_seen", "special_kibo_record") for _,e,_ in events))
            schedules[mode] = [t for t, region in searches if region]
        self.assertEqual(schedules["clear"], schedules["frozen"])
        hits = schedules["hit"]
        self.assertLessEqual(len(hits), len(schedules["clear"])+2)
        self.assertTrue(all(b-a>=1. for a,b in zip(hits, hits[1:])))
        self.assertTrue(all(b-a>=4. for a,b in zip(hits[3:], hits[4:])))

    def test_unlocated_duplicate_does_not_advance_second_vote(self):
        events = self.run_frames([sim.sample()] * 3 + [sim.sample(116)], None)
        self.assertEqual([t for t,e,_ in events if e == "special_kibo"], [.75])
        self.book.add.assert_not_called()

    def test_unchanged_pixels_can_start_fresh_localized_sequence(self):
        fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        frames = [sim.sample(), sim.sample(), sim.sample(111), sim.sample(112)]
        events = self.run_frames(frames, fix)
        self.assertEqual([t for t,e,_ in events if e == "special_kibo_record"], [.75])
        self.book.add.assert_called_once()

    def test_retry_on_new_precision_after_io_failure_does_not_replay_alarm(self):
        pt = ("xysg", 500, 400, False, .9, "小地图图标推算", 8, None)
        self.book.add.side_effect = [OSError("synthetic write failure"), None]
        with patch("src.kibo.map_service.logger.exception"):
            self.batch(1, (pt,))
        at = self.svc.special_kibo_at
        self.batch(1.25, (pt,), alert=False)
        self.batch(1.75, edge=("xysg", 710, 400, True, .9), alert=False)
        self.assertEqual(self.book.add.call_count, 1)
        self.batch(2.5, (pt,), alert=False)
        self.batch(4., (pt,), alert=False)
        self.assertEqual(self.book.add.call_count, 2)
        self.assertEqual(self.svc.special_kibo_at, at)
        self.assertEqual({c.kwargs["mark_id"] for c in self.book.add.call_args_list},
                         {self.store.marks()[0]["id"]})

    def test_temporarily_absent_ui_can_record_existing_id_without_backfill(self):
        pt = ("fls", 500, 400, False, .9, "小地图图标推算", 8, None)
        ui = self.svc.listeners.pop()
        self.batch(1, (pt,), alert=False)
        self.svc.listeners.append(ui)
        self.batch(3)
        self.book.add.assert_not_called()
        self.batch(4, (pt,), alert=False)
        self.assertEqual(self.book.add.call_count, 1)
        self.assertEqual(self.book.add.call_args.kwargs["mark_id"], self.store.marks()[0]["id"])
        self.assertIn("没定出位置", self.svc.mark_notice("fls"))

    def test_switch_during_observation_does_not_consume_receipt(self):
        pt = ("xysg", 500, 400, False, .9, "小地图图标推算", 8, None)
        def switch(event, payload):
            if event == "special_kibo_seen":
                self.svc._next_generation()
        self.svc.listeners.append(switch)
        self.batch(1, (pt,), alert=False)
        self.book.add.assert_not_called()
        self.svc.listeners.remove(switch)
        self.batch(3, (pt,), alert=False)
        self.book.add.assert_called_once()

    def test_delete_after_failed_write_is_not_resurrected(self):
        pt = ("xysg", 500, 400, False, .9, "小地图图标推算", 8, None)
        self.book.add.side_effect = OSError("synthetic write failure")
        with patch("src.kibo.map_service.logger.exception"):
            self.batch(1, (pt,), alert=False)
        self.store.delete(self.store.marks()[0]["id"])
        self.batch(4, (pt,), alert=False)
        self.assertFalse(self.store.marks())
        self.book.add.assert_called_once()

    def test_two_neighbours_retry_only_one_failed_write(self):
        from apmap.bsm.render import METERS_PER_PIXEL
        points = [("xysg", 400 + dx/METERS_PER_PIXEL["xysg"], 400, False, .9,
                   "小地图图标推算", 8, None) for dx in (0,12)]
        self.book.add.side_effect = [None, OSError("synthetic write failure"), None]
        with patch("src.kibo.map_service.logger.exception"):
            self.batch(1, points, alert=False)
        self.batch(3, points[::-1], alert=False)
        self.batch(5, points, alert=False)
        first, second, retried = [c.kwargs["mark_id"] for c in self.book.add.call_args_list]
        self.assertNotEqual(first, second)
        self.assertEqual(retried, second)

    def test_day_reset_forgets_write_receipts_and_retry_deadlines(self):
        from datetime import datetime
        from src.kibo.records import BEIJING
        boundary = datetime(2026, 12, 16, 4, tzinfo=BEIJING).timestamp()
        now = [boundary-1]
        self.store.clock = lambda: now[0]
        svc = MapService(self.store)
        svc.listeners.extend(self.svc.listeners)
        self.svc = svc
        a = ("xysg", 500, 400, False, .9, "小地图图标推算", 8, None)
        b = ("xysg", 750, 400, False, .9, "小地图图标推算", 8, None)
        self.book.add.side_effect = [None, OSError("synthetic"), None, None]
        with patch("src.kibo.map_service.logger.exception"):
            self.batch(1, (a,b), alert=False)
        self.assertTrue(svc._recorded_marks and svc._retry_after)
        now[0] += 2
        svc._check_day()
        self.assertFalse(svc._recorded_marks or svc._retry_after)
        self.batch(1.1, (a,b), alert=False)
        self.assertEqual(self.book.add.call_count, 4)

    def test_real_record_book_writes_only_the_fresh_retry(self):
        from src.kibo.records import RecordBook
        self.book = RecordBook(self.path.with_name("retry.jsonl"))
        pt = ("xysg", 500, 400, False, .9, "小地图图标推算", 8, None)
        with (patch.object(self.book, "add", side_effect=PermissionError("synthetic")),
              patch("src.kibo.map_service.logger.exception")):
            self.batch(1, (pt,))
        self.assertFalse(self.book.path.exists())
        self.batch(2.5, (pt,), alert=False)
        self.batch(4., (pt,), alert=False)
        r, = RecordBook(self.book.path).all()
        self.assertEqual(r.mark_id, self.store.marks()[0]["id"])

    def test_a_broken_line_is_kept_and_the_new_one_still_gets_written(self):
        """以前有一行坏了就一条都记不进去；现在坏的原样留着，新的照记（docs/spec 的记录一节）。"""
        from src.kibo.records import RecordBook
        self.book = RecordBook(self.path.with_name("broken.jsonl"))
        self.book.path.write_text("{broken", encoding="utf8")
        pt = ("xysg", 500, 400, False, .9, "小地图图标推算", 8, None)
        with patch("src.kibo.map_service.logger.exception") as error:
            for stamp in (1, 2.5, 4, 5.5):
                self.batch(stamp, (pt,), alert=stamp == 1)
        error.assert_not_called()
        self.assertEqual("{broken", self.book.path.read_text(encoding="utf8").splitlines()[0])
        self.assertEqual(1, len(self.book.all()))
        self.assertFalse(self.svc._record_errors)

    def test_record_errors_distinguish_cause_identity_and_success(self):
        a, b = dict(region="xysg", id="a"), dict(region="xysg", id="b")
        def listener(event, mark):
            return self.book.add()
        self.svc.listeners = [listener]
        self.book.add.side_effect = [OSError(5, "a"), OSError(5, "b"), OSError(28, "b"),
                                     OSError(28, "b"), True, OSError(28, "b")]
        with patch("src.kibo.map_service.logger.exception") as error:
            for i, mark in enumerate((a, a, a, b, a, a)):
                self.svc._record_confirmation(mark, 2*i+1, True)
            self.assertEqual(error.call_count, 4)
            self.svc._day = None
            self.svc._check_day()
            self.assertFalse(self.svc._record_errors)

    def test_other_callback_errors_are_not_suppressed(self):
        self.svc.listeners = [Mock(side_effect=ValueError("synthetic"))]
        with patch("src.kibo.map_service.logger.exception") as error:
            for _ in range(3):
                self.svc._notify("frame", None)
            self.assertEqual(error.call_count, 3)

    def test_region_change_discards_old_notice_not_current_generation(self):
        gen = self.svc.generation
        self.batch(1)
        self.assertGreater(self.svc.special_kibo_at, 0.)
        for value in [gen-1, gen]:
            self.svc.worker = SimpleNamespace(drain=lambda: [("special_kibo_region", value)])
            self.svc.poll()
            self.assertEqual(self.svc.special_kibo_at == 0., value == gen)
        self.assertFalse(self.svc._alert_unlocated)
        self.assertEqual(gen, self.svc.generation)

    def test_frozen_edge_cannot_make_stable_ray(self):
        app = load_apmap()
        fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        with (patch.object(sim, "MapService", return_value=self.svc),
              patch.object(app.special_kibo, "load_template", return_value=object()),
              patch.object(app.special_kibo, "detect_score", return_value=(False, .1)),
              patch.object(app.special_kibo, "detect_location", return_value=(True, .91, (153., 24.))),
              patch.object(app.kibo_screen, "marker", return_value=None)):
            _, _, events = sim.simulate([sim.sample()] * 10, home=fix, alerts=True, hz=4)
        self.assertFalse(self.svc.worker.special_kibo_failed)
        self.assertFalse([e for _,e,_ in events if e in ("special_kibo", "special_kibo_seen")])
        self.assertFalse(self.store.marks(include_suspect=True))
        self.book.add.assert_not_called()

    def test_frozen_recovery_does_not_supply_multiple_votes(self):
        fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        self.run_frames([sim.sample()]*8, fix)
        self.assertFalse(self.store.marks(include_suspect=True))
        self.book.add.assert_not_called()

    def test_one_unlocated_hit_does_not_count_as_position_evidence(self):
        fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        self.run_frames([sim.sample(100+i) for i in range(3)], fix)
        self.assertFalse(self.store.marks(include_suspect=True))
        self.book.add.assert_not_called()

    def test_after_unlocated_alert_reacquire_without_new_alarm_or_backfill(self):
        fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        returns = iter((None, fix))
        events = self.run_frames([sim.sample(100+i) for i in range(13)], lambda: next(returns, fix))
        self.assertEqual([t for t,e,p in events if e == "special_kibo"], [.25])
        self.assertEqual(len(self.store.marks()), 1)
        self.assertEqual([t for t,e,p in events if e == "special_kibo_seen"], [3.])
        self.assertIn("没定出位置", self.svc.mark_notice("xysg"))
        self.book.add.assert_called_once()
        self.assertEqual(self.book.add.call_args.kwargs["mark_id"], self.store.marks()[0]["id"])
        self.assertEqual([t for t,e,p in events if e == "special_kibo_record"], [3.])

    def test_two_new_peaks_during_cooldown_are_separate_discoveries(self):
        from apmap.bsm.render import METERS_PER_PIXEL
        from src.kibo.records import RecordBook
        self.book = RecordBook(self.path.with_name("book.jsonl"))
        points = [("xysg", 400 + dx/METERS_PER_PIXEL["xysg"], 400, False, .9,
                   "小地图图标推算", 8, None) for dx in (0,12)]
        self.batch(1)
        before = self.svc.special_kibo_at
        self.assertFalse(self.book.all())
        self.batch(2, points, alert=False)
        self.batch(3, points[::-1], alert=False)
        self.assertEqual(self.svc.special_kibo_at, before)
        saved = [row.mark_id for row in RecordBook(self.book.path).all()]
        self.assertEqual(len(saved), 2)
        self.assertCountEqual(saved, [m["id"] for m in self.store.marks()])

    def test_silent_edge_or_old_generation_creates_no_discovery(self):
        point = ("xysg", 500, 400, False, .9, "小地图图标推算", 8, None)
        self.batch(1)
        self.batch(2, (point,), alert=False, generation=self.svc.generation-1)
        self.batch(3, edge=("xysg", 710, 400, True, .9), alert=False)
        self.book.add.assert_not_called()

    def test_later_precision_does_not_repeat_or_reassign_existing_mark(self):
        point = ("xysg", 500, 400, False, .9, "小地图图标推算", 8, None)
        self.batch(1, (point,))
        self.book.add.reset_mock()
        self.batch(2)
        self.batch(3, (point,), alert=False)
        self.book.add.assert_not_called()

    def batch(self, stamp, precise=(), edge=None, alert=True, generation=None):
        gen = self.svc.generation if generation is None else generation
        event = ("special_kibo_batch", (gen, stamp, edge, precise, alert))
        self.svc.worker = SimpleNamespace(drain=lambda: [event])
        self.svc.poll()

    def test_no_coordinate_does_not_reuse_recent_mark_or_pending_feedback(self):
        fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        self.svc._apply("frame", (0, fix, "已定位", 0, 8, 0))
        self.svc._apply("special_kibo_seen", ("xysg", 513, 510, False, .9))
        self.batch(10)
        self.assertGreater(self.svc.special_kibo_at, 0)
        self.assertIn("还没定出位置", self.svc.mark_notice("xysg"))
        self.book.add.assert_not_called()
        self.assertEqual(len(self.store.marks()), 1)

    def test_switch_discards_old_batch_and_pending_notice(self):
        self.batch(10)
        self.assertGreater(self.svc.special_kibo_at, 0)
        gen = self.svc.generation
        self.svc.worker.selection = Mock()
        self.svc.set_region("fls")
        self.batch(11, edge=("xysg", 400, 400, True, .9), generation=gen)
        self.assertFalse(self.svc.special_kibo_at)
        self.assertFalse(self.store.marks(include_suspect=True))

    def test_adjacent_confirmed_peaks_persist_without_extra_edge_record(self):
        from apmap.bsm.render import METERS_PER_PIXEL
        points = [("xysg", 400 + dx/METERS_PER_PIXEL["xysg"], 400, False, .9,
                   "小地图图标推算", 8, None) for dx in (0,12)]
        self.batch(12, points)
        self.assertEqual(len(KiboMarks(self.path).marks()), 2)
        self.assertEqual(self.book.add.call_count, 2)
        self.batch(13, edge=("xysg", 750, 400, True, .9))
        self.assertEqual(self.book.add.call_count, 2)
        self.assertEqual(self.store.suspect_count(), 1)

    def test_early_recovery_between_samples_uses_current_frame(self):
        fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        events = self.run_frames([sim.sample(100+i) for i in range(6)], fix, hz=8)
        self.assertEqual([t for t,e,p in events if e == "special_kibo_seen"], [.625])
        self.assertEqual(len(self.store.marks()), 1)

    def test_deleted_point_does_not_trigger_record_for_another_peak(self):
        point = self.store.observe("xysg", 500, 400, False)
        self.store.delete(point["id"])
        self.batch(11, [("xysg", 500, 400, False, .95, "小地图图标推算", 8, None)])
        self.assertIn("说过看错", self.svc.mark_notice("xysg"))
        self.assertFalse(self.store.marks(include_suspect=True))
        self.book.add.assert_not_called()

    def _pixels(self, *, hz=4, late=False, frozen=False, visible=True):
        from apmap.tests.test_round36 import synthetic_icon
        app = load_apmap()
        fix = sim.loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        template = synthetic_icon()
        votes = iter([None, fix] if late else [fix])
        frames = []
        for j in range(13 if late else (6 if hz == 8 else 4)):
            frame = sim.sample(100 if frozen else 100+j)
            if visible:
                x, y = sim.loc.CENTER
                frame[y-19:y+19, x+24:x+62] = template
            frames.append(frame)
        # 只替换外部采集、定位票和全屏测距，使用真正的模板检测、投影与轨迹确认。
        with (patch.object(sim, "MapService", return_value=self.svc),
              patch.object(app.special_kibo, "load_template", return_value=template),
              patch.object(app.kibo_screen, "marker", return_value=None)):
            svc, _, events = sim.simulate(frames, home=lambda: next(votes, fix), alerts=True, hz=hz)
        self.assertFalse(svc.worker.special_kibo_failed)
        alerts = [t for t,e,p in events if e == "special_kibo"]
        seen = [t for t,e,p in events if e == "special_kibo_seen"]
        return alerts, seen, len(KiboMarks(self.path).marks()), self.store.suspect_count()

    def test_synthetic_icon_verified_at_sample_boundary(self):
        self.assertEqual(self._pixels(), ([.75], [.75], 1, 0))

    def test_synthetic_icon_verified_between_samples(self):
        self.assertEqual(self._pixels(hz=8), ([.625], [.625], 1, 0))

    def test_synthetic_icon_late_fix_after_alarm(self):
        self.assertEqual(self._pixels(late=True), ([.25], [3.], 1, 0))
        self.book.add.assert_called_once()

    def test_synthetic_icon_frozen_no_mark(self):
        self.assertEqual(self._pixels(frozen=True), ([], [], 0, 0))

    def test_synthetic_icon_absent_no_mark(self):
        self.assertEqual(self._pixels(visible=False), ([], [], 0, 0))
