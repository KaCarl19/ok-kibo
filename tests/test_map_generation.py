"""只用合成帧、临时时钟和内存队列审查定位回调。"""
from datetime import datetime
from queue import SimpleQueue
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import map_service as maps
from src.kibo.records import BEIJING


class DeliveryTests(TestCase):
    def setUp(self):
        self.reset = datetime(2027, 1, 1, 4, tzinfo=BEIJING).timestamp()
        self.now = self.reset - 2.
        self.enterContext(patch.object(maps, "time", SimpleNamespace(
            time=lambda: self.now, perf_counter=lambda: 100. + self.now - self.reset)))
        self.service = maps.MapService(marks=Mock())
        self.pending = []
        self.worker = self.service.worker = SimpleNamespace(
            stop=Event(), selection=SimpleQueue(), mount_reset=Event(),
            include_frame_source=True, drain=self.drain)
        self.events = []
        self.service.listeners.append(lambda name, value: self.events.append((name, value)))

    def drain(self):
        pending, self.pending = self.pending, []
        return pending

    def send(self, *events):
        self.pending.extend(events)
        self.service.poll()

    def frame(self, stamp=None, x=3., *, lost=False):
        fix = SimpleNamespace(region="xysg", x=x, y=4., score=.9)
        return "frame", (self.service.generation, None if lost else fix,
                         "定位中" if lost else "已定位", 1., 8., 90.,
                         self.now if stamp is None else stamp, lost)

    def test_delayed_duplicate_and_older_frames_cannot_renew_fix(self):
        self.send(self.frame(self.now-1.51))
        self.assertFalse(self.service.state().located)
        self.send(self.frame(self.now-1.), self.frame(self.now-1., x=5.),
                  self.frame(self.now-1.1, x=7.))
        self.assertEqual(self.service.state().x, 3.)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(len(self.events[0][1]), 6)
        self.now += .51
        state = self.service.state()
        self.assertFalse(state.located)
        self.assertIsNone(state.heading)
        self.assertIsNone(state.fix_at)

    def test_loss_supersedes_queued_fix_and_clock_rollback_fails_closed(self):
        self.send(self.frame(lost=True), self.frame(self.now-.1))
        self.assertFalse(self.service.state().located)
        self.now += .25
        self.send(self.frame())
        self.assertTrue(self.service.state().located)
        self.now -= .1
        self.assertFalse(self.service.state().located)

    def test_bad_source_stamp_generation_or_shape_is_not_a_legacy_frame(self):
        _, row = self.frame()
        for bad in (None, True, float("nan"), float("inf"), 0, self.now+.1):
            self.send(("frame", (*row[:6], bad, False)))
        self.send(("frame", (False, *row[1:])), ("region_unavailable", (1, "xysg")),
                  ("auto_done", (1, None, None, None)), ("frame", row[:6]),
                  ("frame", (0,)), ("mount_state", (0, 1)), ("special_kibo_batch", (0,)))
        self.assertFalse(self.events)
        self.worker.include_frame_source = False
        self.send(("frame", row[:6]))
        self.assertTrue(self.service.state().located)

    def test_patience_uses_elapsed_seconds_across_wall_clock_changes(self):
        self.now = self.reset + 7200.
        with patch.object(maps.helpers_alive, "KEEPER", SimpleNamespace(broken=False)), \
                patch.object(maps.time, "perf_counter", lambda: self.tick), \
                patch.object(self.service, "_restart_worker") as restart:
            self.tick = 100.
            self.send(self.frame())
            self.now += 3600.                     # 校快一小时，只过了一秒
            self.tick += 1.
            self.send()
            restart.assert_not_called()
            self.send(self.frame())
            self.now -= 3600.
            self.service._source_at = None        # 没有在途定位，单看线程等了多久
            for _ in range(10):
                self.tick += 1.
                self.send()
            restart.assert_not_called()
            self.tick += 1.
            self.send()
            restart.assert_called_once_with()

    def test_same_day_rollback_retires_future_source_but_previous_day_stays_closed(self):
        self.now = self.reset + 7200.
        with patch.object(self.service, "_restart_worker") as restart:
            self.send(self.frame())
            self.now = self.reset - 1.
            self.send(self.frame())
            self.assertFalse(self.service.state().located)
            restart.assert_not_called()
            self.now = self.reset + 3600.
            self.send(self.frame())
            restart.assert_called_once_with()

    def test_resume_after_an_hour_first_drains_a_new_picture(self):
        self.now = self.reset + 1.
        with patch.object(self.service, "_restart_worker") as restart:
            self.send(self.frame())
            self.now += 3600.
            self.send(self.frame(x=7.))
            self.send()
            restart.assert_not_called()
            self.assertEqual(7., self.service.state().x)

    def test_invalid_fix_or_heading_cannot_reach_navigation(self):
        _, row = self.frame()
        for x in (None, True, 8192, float("nan"), float("inf")):
            self.send(self.frame(x=x))
        self.send(("frame", (*row[:5], float("nan"), *row[6:])))
        self.assertFalse(self.events)
        self.assertFalse(self.service.state().located)

    def test_untagged_native_alert_cannot_cross_a_manual_region_switch(self):
        self.service.set_region("fls")
        self.send(("special_kibo", 98.))
        self.assertFalse(self.events)
        self.assertIsNone(self.service.state().notice)

    def test_listener_changing_search_retires_frame_before_next_listener(self):
        self.service.listeners.insert(0, lambda *_: self.service.set_region("fls"))
        self.send(self.frame(), ("mount_state", (0, True)))
        self.assertFalse(self.events)
        self.assertFalse(self.service.state().located)
        self.assertIsNone(self.service.mounted)

    def test_listener_requesting_restart_cannot_restore_old_pose(self):
        def restart(*_):
            self.service.restart_requested = True

        self.service.listeners.insert(0, restart)
        self.send(self.frame(), ("mount_state", (0, True)))
        self.assertFalse(self.events)
        self.assertFalse(self.service.state().located)
        self.assertIsNone(self.service.mounted)

    def test_inner_poll_supersedes_older_frame_in_same_generation(self):
        def replace(name, payload):
            if name == "frame" and payload[1].x == 3.:
                self.send(self.frame(x=7.))

        self.service.listeners.insert(0, replace)
        self.send(self.frame(self.now-.1))
        self.assertEqual([payload[1].x for _, payload in self.events], [7.])
        self.assertEqual(self.service.state().x, 7.)

    def test_auto_region_change_wont_revive_previous_frame_without_a_new_generation(self):
        self.send(self.frame(self.now-.1), ("mount_state", (0, True)))
        self.send(("special_kibo_region", 0), self.frame(self.now-.2))
        self.assertFalse(self.service.state().located)
        self.assertIsNone(self.service.mounted)
        self.assertTrue(self.worker.mount_reset.is_set())
        self.worker.mount_reset.clear()
        self.send(self.frame(), ("mount_state", (0, True)))
        self.assertTrue(self.service.state().located)
        self.assertIs(self.service.mounted, True)

    def test_second_listener_does_not_receive_a_frame_aged_by_first_listener(self):
        self.service.listeners.insert(0, lambda *_: setattr(self, "now", self.now + 1.6))
        self.send(self.frame())
        self.assertFalse(self.events)
        self.assertFalse(self.service.state().located)

    def test_edge_and_precise_roles_are_not_interchangeable(self):
        edge = ("xysg", 10., 20., True, .9, "边缘", 55., None)
        precise = ("xysg", 10., 20., False, .9, "小地图", 8., None)
        for rim, hits in ((precise, ()), (None, (edge,)), (None, None), (None, (precise[:2],))):
            self.send(("special_kibo_batch", (0, 98., rim, hits, True)))
        self.service.kibo_marks.observe.assert_not_called()
        self.assertFalse(self.events)
        self.send(("special_kibo_batch", (0, 98., None, (), True)))
        self.assertEqual(self.events, [("special_kibo", 98.)])

    def test_each_batch_is_kept_for_telling_which_one_it_was(self):
        """响了一声说的是哪几个图标，每一拍都留着；响了可没看出在哪的，两样都空着。"""
        self.service.kibo_marks.observe.return_value = None
        edge = ("xysg", 10., 20., True, .9)
        self.send(("special_kibo_batch", (0, 97.5, edge, (), True)))
        self.send(("special_kibo_batch", (0, 98., None, (), True)))
        self.assertEqual([(self.now, (), (edge,)), (self.now, (), ())], list(self.service.kibo_sights))

    def test_retiring_thread_has_bounded_wait_and_old_queue_is_ignored(self):
        self.worker.thread = Mock(spec=maps.Thread)
        self.worker.thread.is_alive.return_value = True
        self.pending.append(self.frame())
        with self.assertLogs(maps.logger, level="WARNING"):
            self.service.stop()
        self.worker.thread.join.assert_called_once_with(timeout=.1)
        self.service.poll()
        self.assertFalse(self.events)

    def test_stop_during_edge_notification_cannot_publish_followup_alert(self):
        self.service.listeners.insert(0, lambda *_: self.service.stop())
        edge = ("xysg", 10., 20., True, .9)
        self.send(("special_kibo_batch", (0, 98., edge, (), True)))
        self.assertTrue(self.worker.stop.is_set())
        self.assertFalse(self.events)
        self.assertIsNone(self.service.state().notice)

    def test_day_refresh_clears_mounted_and_requests_a_fresh_sample(self):
        self.send(self.frame(), ("mount_state", (0, True)))
        self.assertIs(self.service.state().mounted, True)
        self.now = self.reset
        self.send(("mount_state", (0, True)))
        self.assertTrue(self.worker.mount_reset.is_set())
        self.assertIsNone(self.service.state().mounted)
        self.assertFalse(self.service.state().located)
        self.worker.mount_reset.clear()
        self.send(self.frame(), ("mount_state", (0, False)))
        self.assertIs(self.service.state().mounted, False)
        self.assertTrue(self.service.state().located)

    def test_listener_crossing_day_prevents_stale_forwarding(self):
        self.service.listeners.insert(0, lambda *_: setattr(self, "now", self.reset))
        self.send(self.frame())
        self.assertFalse(self.events)
        self.assertFalse(self.service.state().located)

    def test_repeated_stop_start_keeps_only_latest_worker(self):
        app = maps.load_apmap()
        with patch.object(app.LiveWorker, "start"), patch.object(maps, "uses_child_session", return_value=False):
            for _ in range(50):
                old = self.service.worker
                stale = self.frame()
                self.service.stop()
                self.assertTrue(old.stop.is_set())
                self.service.stop()
                self.service.start()
                self.service.worker.events.put(stale)
                self.service.poll()
                self.assertFalse(self.service.state().located)
        self.service.stop()
        self.assertFalse(self.events)
