"""仅合成的同拍配对和内存标点。项目根下以 unittest discover -s 指定此目录。"""
from threading import Event, RLock
from types import SimpleNamespace
import unittest

from src.kibo.map_service import MapService, NOTICE_SECONDS
from src.kibo.special_alerts import SpecialAlerts, METERS_PER_PIXEL, REARM


class AlertsTest(unittest.TestCase):
    def setUp(self):
        self.t = 100.
        self.store = SimpleNamespace(lock=RLock(), version=0, data={"marks": []})
        self.s = MapService(marks=self.store, clock=lambda: 1700000000. + self.t)
        self.store.data["day"] = self.s._day
        self.s.special_alerts = None
        self.connect()

    def connect(self):
        self.s._next_generation()
        self.s.worker = SimpleNamespace(stop=Event(), failed=Event(), thread=object(), drain=lambda: ())
        self.a = SpecialAlerts.attach(self.s, clock=lambda: self.t)

    def pair(self, mid="first", meters=0, *, edge=False, delta=0, **changes):
        x = 500. + meters / METERS_PER_PIXEL["xysg"]
        obs = ("xysg", x, 500., edge, .95, "合成", 8, None)
        if not edge:
            obs += (self.t + .25 + delta,)
        m = dict(id=mid, name="同名", region="xysg", x=x, y=500., last=self.s.clock() + .25,
                 edge=False, precise_hits=1, verified_frames=True)
        m.update(changes)
        rows = self.store.data["marks"]
        rows[:] = [r for r in rows if r["id"] != mid] + [m]
        self.store.version += 1
        return obs, m

    def send(self, *pairs):
        self.t += .25
        self.a.receive(self.s.generation, self.t, pairs, not pairs)
        return self.a.view()

    def test_no_location_does_not_reuse_recent_history(self):
        self.pair(last=self.s.clock() - 1)
        self.s.special_kibo_at = self.s.clock()
        self.assertFalse(self.a.view().pause_requested)
        v = self.send()
        self.assertTrue(v.pause_requested)
        self.assertIn("尚无可信位置", v.text)
        self.assertEqual((v.places, v.session_marks), ((), 0))

    def test_weak_signal_merged_into_old_star_and_missing_result(self):
        for change in (dict(edge=True), dict(review="待复核"), dict(precise_hits=0),
                       dict(verified_frames=False), dict(delta=-.01), dict(last=1.), None):
            with self.subTest(change=change):
                self.a.stop()
                self.connect()
                pair = self.pair(**change) if change else (self.pair()[0], None)
                v = self.send(pair)
                self.assertTrue(v.pause_requested)
                self.assertIn("仅边缘方向" if pair[0][3] else "位置待核", v.text)
                self.assertEqual((v.places, v.session_marks), ((), 0))

    def test_distinct_unverified_ids_then_promotion(self):
        for mid in ("first", "second"):
            v = self.send(self.pair(mid, review="待核"))
            self.assertTrue(self.a.acknowledge(v))
            self.assertFalse(self.send(self.pair(mid, review="待核")).pause_requested)
        v = self.send(self.pair())
        self.assertEqual(len(v.places), 1)
        newer = self.send(self.pair(meters=1))
        self.assertIs(v.review, newer.review)
        self.assertIsNone(self.a.locate(v))
        self.assertIsNotNone(self.a.locate(newer))

    def test_neighbours_and_same_name_do_not_share_ticket(self):
        old = self.send(self.pair())
        v = self.send(self.pair("second", 12), self.pair())
        self.assertEqual((v.session_marks, len(v.places)), (2, 2))
        self.assertFalse(self.a.acknowledge(old))
        self.assertIsNone(self.a.locate(old))
        self.assertTrue(self.a.acknowledge(v))
        self.assertFalse(self.a.acknowledge(v))
        self.assertFalse(self.send(self.pair()).pause_requested)
        self.t += REARM - .25
        self.assertTrue(self.send(self.pair()).pause_requested)

    def test_one_id_two_peaks_or_mixed_verdicts(self):
        for change in (dict(meters=12), dict(review="待核")):
            for reverse in (False, True):
                self.a.stop()
                self.connect()
                pairs = [self.pair(), self.pair(**change)]
                v = self.send(*(pairs[::-1] if reverse else pairs))
                self.assertIn("位置待核", v.text)
                self.assertEqual((v.session_marks, v.places), (0, ()))

    def test_jump_or_old_median_suppresses_location(self):
        for change in (dict(meters=12), dict(meters=1, x=600.)):
            self.a.stop()
            self.connect()
            self.a.acknowledge(self.send(self.pair()))
            v = self.send(self.pair(**change))
            self.assertIn("信号有变化", v.text)
            self.assertFalse(v.places)
            self.assertEqual(v.session_marks, 1)

    def test_ambiguous_peak_or_store_never_supplies_a_link(self):
        v = self.send(self.pair(), self.pair("second"), self.pair("third", 12))
        self.assertEqual((v.session_marks, v.places), (1, (("xysg", "third"),)))
        self.assertIn("位置待核", v.text)
        pair = self.pair()
        self.store.data["marks"].append(dict(pair[1]))
        v = self.send(pair)
        self.assertEqual((v.session_marks, v.places), (1, ()))

    def test_multiple_batches_before_ui_refresh(self):
        self.send(self.pair())
        self.send()
        v = self.send(self.pair())
        self.assertIn("此前尚无可信位置", v.text)
        self.assertTrue(self.a.acknowledge(v))
        self.assertNotIn("此前", self.send(self.pair("new", 12)).text)
        self.assertFalse(self.send().places)

    def test_stale_replayed_or_wrong_session(self):
        self.t += 5
        for g, t in ((1, 100.), (1, 103.), (1, 106.), (1, float("nan")), (True, 105.), (1., 105.), (2, 105.)):
            self.a.receive(g, t, (), True)
            self.assertFalse(self.a.view().pause_requested)
        v = self.send()
        self.a.receive(1, self.t, (self.pair(delta=-.25),), False)
        self.assertEqual(self.a.view(), v)

    def test_stop_reconnect_and_old_buttons(self):
        a = self.a
        self.assertIs(a, SpecialAlerts.attach(self.s))
        old = self.send(self.pair())
        self.s.stop()
        self.assertTrue(a.view().stopped)
        self.assertIsNone(SpecialAlerts.attach(self.s))
        self.connect()
        v = self.send(self.pair())
        self.assertTrue(v.pause_requested)
        self.assertFalse(self.a.acknowledge(old))
        self.assertIsNone(a.locate(old))
        self.s.worker = object()
        self.assertTrue(self.a.view().stopped)

    def test_worker_failure_disabled_detection_or_thread_change(self):
        for key, value in (("failed", Event()), ("stop", Event()), ("special_kibo_enabled", False),
                           ("special_kibo_failed", True), ("thread", object())):
            self.a.stop()
            self.connect()
            v = self.send(self.pair())
            if isinstance(value, Event):
                value.set()
            setattr(self.s.worker, key, value)
            self.assertTrue(self.a.view().stopped)
            self.assertFalse(self.a.acknowledge(v))
            self.assertIsNone(self.a.locate(v))

    def test_region_change_and_day_rollover(self):
        v = self.send(self.pair())
        self.a.changed_region()
        self.assertTrue(self.a.view().pause_requested)
        self.assertIsNone(self.a.locate(v))
        self.s._day = "次日"
        self.assertTrue(self.a.view().stopped)

    def test_manual_locate_and_no_side_effects(self):
        v = self.send(self.pair())
        for token in ("500", "first", "合成", "xysg"):
            self.assertNotIn(token, repr(v))
        self.assertEqual(self.a.locate(v), ("xysg", (500., 500.)))
        self.assertIsNone(self.a.locate(v, False))
        self.assertIsNone(self.a.locate(v, 1))
        self.assertEqual((v.scanned, v.executable, self.store.version), (0, False, 1))
        self.assertFalse(self.s.scans or self.s.listeners)
        self.assertTrue(self.a.acknowledge(v))
        self.assertIsNone(self.a.locate(v))

    def test_invalidation_on_change_duplicate_delete_and_expiry(self):
        for mode in ("move", "review", "duplicate", "delete", "version", "region", "expiry"):
            with self.subTest(mode=mode):
                self.s.region = None
                v = self.send(self.pair())
                self.assertTrue(v.places)
                rows = self.store.data["marks"]
                if mode == "move": rows[0]["x"] += 1
                if mode == "review": rows[0]["review"] = "待核"
                if mode == "duplicate": rows.append(dict(rows[0]))
                if mode == "delete": rows.clear()
                if mode == "version": self.store.version += 1
                if mode == "region": self.s.region = "fls"
                if mode == "expiry": self.t += NOTICE_SECONDS
                self.assertIsNone(self.a.locate(v))
                self.assertFalse(self.a.view().places)
                self.assertTrue(self.a.view().pause_requested)
