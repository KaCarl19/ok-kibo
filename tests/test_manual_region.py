"""内置定位工作线程、服务事件和选区回退。直接运行本文件可只读回放本机昼夜帧。"""
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.kibo.map_service import MapService, load_apmap
from bsm import locator as loc


def simulate(frames, *, matcher=None, selected="xysg", route=None, foreign=None, home=None,
             verify=True, hz=5, change_at=None, alerts=False, landing=None):
    """模拟 5/8 Hz 到帧，异步结果下一帧交付，禁用截屏、采样、识别和持久化。"""
    app = load_apmap()
    service = MapService(Mock())
    events, searches = [], []
    service.listeners.append(lambda name, data: events.append((step[0]/hz, name, data)))
    service.set_region(selected)
    service.set_locator_region(route)
    service._generation = 1
    worker = service.worker = app.LiveWorker(hz, route or selected, include_pois=False)
    service._select_worker_region(worker)
    worker.special_kibo_enabled = alerts
    worker.stop = Mock()
    step = [0]
    worker.stop.is_set.side_effect = lambda: step[0] >= len(frames)

    def advance(_):
        service.poll()
        step[0] += 1
        if step[0] == change_at:
            service.set_locator_region("xysg")

    worker.stop.wait.side_effect = advance
    capture = Mock(circle=None, client_key=None, circle_source="prior", last_good=0,
                   is_foreground=True, window_snapshot=(1, None, None))
    capture.grab.side_effect = lambda *a, **kw: (frames[step[0]], None)
    real = matcher is not None
    if not real:
        matcher = Mock(levels={"xysg": {}, "fls": {}})
        matcher.local.side_effect = lambda frame, vote, *a, **kw: vote if verify else None

    def submit(fn, model, frame, scope, *args):
        future = Future()
        searches.append((step[0]/hz, scope))
        if real:
            result = fn(model, frame, scope, *args)
        else:
            vote = foreign if scope is None else home
            result = (vote() if callable(vote) else vote), 20
        future.set_result(result)
        return future

    executor = Mock()
    executor.submit.side_effect = submit
    with (patch.object(app, "perf_counter", side_effect=lambda: step[0]/hz),
          patch.object(app, "SweepSampler"), patch.object(app, "estimate_heading", return_value=0)):
        if landing:
            service.request_landing_prior(route, *landing)
        worker.track(capture, matcher, executor)
    return service, searches, events


def sample(value=110):
    frame = np.full((*loc.FRAME_SIZE[::-1], 3), value, np.uint8)
    cv2.circle(frame, loc.CENTER, loc.RADIUS, (205, 205, 205), 2)
    return frame


def competing_maps():
    """真实 NCC。两区共享部分纹理，本区第二峰恰好允许配对，合搜的外区赢家分差不足。"""
    from apmap.tests.test_night_locator import terrain, minimap
    signal = terrain(700)

    def mix(a, seed):
        return np.clip(115 + 22*(a*signal + (1-a*a)**.5*terrain(seed)), 25, 201).astype(np.uint8)

    def region(a, b, seed):
        combined = np.hstack((mix(a, seed), mix(b, seed+1)))
        levels = {}
        for d in (2, 8):
            im = cv2.resize(combined, (2048//d, 1024//d), interpolation=cv2.INTER_AREA)
            levels[d] = cv2.cvtColor(im, cv2.COLOR_GRAY2BGR), np.full_like(im, 255), 0, 0
        return SimpleNamespace(levels=levels)

    matcher = loc.Matcher({"xysg": region(.55, .51, 701), "fls": region(.56, .44, 703)})
    return matcher, minimap(mix(1, 705)), minimap(mix(0, 706))


class ManualRegionTests(unittest.TestCase):
    def test_landing_stays_private_until_normal_tracking_takes_over(self):
        from apmap.tests.test_night_locator import map_levels, terrain, minimap
        day = terrain(60)
        matcher = loc.Matcher({"fls": map_levels(np.clip(120 + 30*day, 20, 220).astype(np.uint8))})

        def view(k, dx):
            gray = np.clip(120 + 30*(k*day + (1-k*k)**.5*terrain(61)), 20, 220).astype(np.uint8)
            return minimap(np.roll(gray, -dx, axis=1))

        frames = [view(.375, 0)]*3 + [view(.4, 3)]*11
        with self.assertLogs("ok.apmap", level="INFO") as logs:
            service, searches, events = simulate(frames, matcher=matcher, route="fls", landing=(475, 512))
        self.assertIn("先验重定位已启用", str(logs.output))
        self.assertIn("先验重定位锁定为临时", str(logs.output))
        self.assertFalse(service.state().located)
        self.assertGreaterEqual(len(searches), 2)
        self.assertTrue(all(not p[1] for _, name, p in events if name == "frame"))
        self.assertEqual(service.status, "临时定位")
        service, _, _ = simulate(frames + [view(.46, 3)], matcher=matcher, route="fls", landing=(475, 512))
        self.assertFalse(service.state().located)
        self.assertEqual(service.status, "临时定位")
        service, _, _ = simulate(frames + [view(.46, 3)]*2, matcher=matcher, route="fls", landing=(475, 512))
        self.assertTrue(service.state().located)
        self.assertEqual(service.state().region, "fls")

    def test_confirmed_detail_hold_does_not_schedule_another_search(self):
        with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "apmap/tests"), *sys.path]):
            from apmap.tests.test_detail_track import overlay
        from apmap.tests.test_night_locator import map_levels
        gray, clear, weak = overlay(12)
        matcher = loc.Matcher({"fls": map_levels(gray)})
        home = loc.Fix("fls", 512, 512, 1.74, .9, .2)
        with patch.object(matcher, "global_search", return_value=home):
            service, searches, events = simulate([clear]*2 + [weak]*5, matcher=matcher, route="fls")
        self.assertEqual(searches, [(0., "fls")])
        self.assertEqual(service.state().x, home.x)
        published = [p[1] for _, name, p in events if name == "frame" and p[1]]
        self.assertGreaterEqual(len(published), 5)
        self.assertTrue(all(hit.x == home.x and not hit.provisional for hit in published))

    def test_async_conflict_wins_over_same_tick_tracking_upgrade(self):
        from apmap.tests.test_night_locator import map_levels, terrain, minimap
        gray = np.clip(120 + 30*terrain(60), 20, 220).astype(np.uint8)
        matcher = loc.Matcher({"fls": map_levels(gray)})
        frames = [minimap(gray)]*3 + [minimap(np.roll(gray, -3, axis=1))]*10
        far = loc.Fix("fls", 850, 512, 1.74, .59, .07)

        def local(frame, origin, radius, **kw):
            if origin == far:
                return far
            # 第 2 次异步全局结果在 2.4 秒到达，同拍局部达到普通跟踪门槛。
            score = .55 if frame is frames[-1] else .42
            return replace(origin, score=score, margin=.15, provisional=False)

        frames[-1] = frames[-1].copy()
        with (patch.object(matcher, "global_search", side_effect=[None, far, far]),
              patch.object(matcher, "local", side_effect=local),
              patch.object(matcher, "continuity", side_effect=local)):
            service, searches, events = simulate(frames, matcher=matcher, route="fls", landing=(475, 512))
        self.assertEqual(searches, [(0., "fls"), (2.2, "fls"), (2.4, "fls")])
        states = [p[2] for _, name, p in events if name == "frame"]
        self.assertEqual(states[-2:], ["临时定位", "搜索中"])
        self.assertFalse(service.state().located)
        self.assertFalse(any(p[1] for _, name, p in events if name == "frame"))

    def test_route_temporal_snapshot_is_marked_without_changing_navigation(self):
        vote = loc.Fix("fls", 512, 512, 1.74, .59, .03)
        service, _, _ = simulate([sample()]*13, route="fls", home=vote)
        self.assertTrue(service.state().located)
        self.assertTrue(service.state().provisional)

    other = loc.Fix("fls", 512, 512, 1.74, .8, .2)
    frames = [sample()] * 42

    def test_real_weak_foreign_winner_cannot_starve_home_pair(self):
        matcher, frame, unrelated = competing_maps()
        home = matcher.global_search(frame, loc.SCALES, "xysg")
        foreign = matcher.global_search(frame, loc.SCALES)
        self.assertTrue(loc.eligible(home) and not loc.strong(home))
        self.assertAlmostEqual(home.score, .55, delta=.005)
        self.assertAlmostEqual(home.margin, .06, delta=.005)
        self.assertEqual(foreign.region, "fls")
        self.assertFalse(loc.eligible(foreign))
        service, searches, events = simulate([unrelated]*20 + [frame]*42, matcher=matcher)
        self.assertEqual([t for t, r in searches if r], [0., 2.2, 6.4, 6.6])
        self.assertIn((4., None), searches)
        self.assertEqual(next(t for t, e, p in events if e == "frame" and p[1]), 6.8)
        self.assertEqual(service.fix.region, "xysg")
        self.assertEqual(service._selected_region, "xysg")
        outcomes = service.worker.diagnostic_snapshot[3]["search_outcomes"]
        self.assertEqual(outcomes[0]["detail"], "detail-rejected")
        self.assertEqual(outcomes[-1]["outcome"], "paired")

    def test_real_missing_manual_region_falls_back_but_route_stays_locked(self):
        matcher, frame, _ = competing_maps()
        del matcher.levels["xysg"]
        for route in (None, "xysg"):
            with self.subTest(route=route):
                service, searches, events = simulate([frame]*12, matcher=matcher, route=route)
                self.assertEqual([p for _, e, p in events if e == "region_unavailable"], [(1, "xysg")])
                if route:
                    self.assertFalse(searches)
                    self.assertIsNone(service.fix)
                else:
                    self.assertEqual(searches, [(0., None), (.2, None)])
                    self.assertEqual(service.fix.region, "fls")

    def test_real_twin_veto_and_strong_fallback(self):
        from apmap.tests.test_night_locator import twins, challenge
        day, matcher = twins(42)
        frame = challenge(day, .25, 2, 0)
        self.assertIsNone(matcher.global_search(frame, loc.SCALES, "xysg"))
        self.assertTrue(loc.strong(matcher.global_search(frame, loc.SCALES)))
        service, _, events = simulate([frame]*34, matcher=matcher)
        self.assertEqual(service.fix.region, "fls")
        self.assertEqual([t for t, e, _ in events if e == "auto_region"], [6.2])

    def test_foreign_probes_yield_to_home_temporal_chain(self):
        home = replace(self.other, region="xysg", score=.59, margin=.03)
        votes = iter((None, None, home, home, home))
        service, searches, _ = simulate(self.frames[:1]*44, home=votes.__next__,
                                        foreign=replace(self.other, score=.55))
        self.assertEqual([t for t, r in searches if r], [0., 2.2, 6.4, 7.4, 8.4])
        self.assertEqual([t for t, r in searches if r is None], [4., 5., 6.])
        self.assertEqual(service.fix, home)
        self.assertEqual(service.worker.diagnostic_snapshot[3]["search_outcomes"][-1]["outcome"], "temporal")

    def test_probe_resumes_if_home_chain_breaks(self):
        for score, margin in ((.58, .02), (.62, .054), (.56, .06)):
            home = replace(self.other, region="xysg", score=score, margin=margin)
            votes = iter((None, None, home, None))
            with self.subTest(score=score):
                service, searches, _ = simulate(self.frames, home=votes.__next__)
                home_times = [t for t, region in searches if region]
                self.assertEqual(home_times[2:], [6.4, 7.4 if margin < .055 else 6.6])
                self.assertFalse(any(region is None and 6.4 <= t <= home_times[-1]
                                     for t, region in searches))
                self.assertTrue(any(region is None and t > home_times[-1] for t, region in searches))
                self.assertIsNone(service.fix)

    def test_unlocated_alert_needs_two_hits_and_never_emits_coordinates(self):
        app = load_apmap()
        with (patch.object(app.special_kibo, "load_template", return_value=object()),
              patch.object(app.special_kibo, "detect_score", return_value=(True, .91)),
              patch.object(app.special_kibo, "detect_location") as located):
            service, _, events = simulate([sample(100+i) for i in range(len(self.frames))], alerts=True)
        located.assert_not_called()
        self.assertEqual([t for t, e, _ in events if e == "special_kibo"], [.4])
        self.assertFalse(any(e in ("special_kibo_seen", "special_kibo_frame") for _, e, _ in events))
        self.assertIsNone(service.fix)
        self.assertGreater(service.special_kibo_at, 0.)

    def test_confirmed_location_stable_rim_alerts_without_precise_track(self):
        app = load_apmap()
        home = replace(self.other, region="xysg")
        icon = (153., 24.)
        for single, reading, alerts in ((False, None, [1.2]), (True, (.5, 80), [2.]), (True, None, [])):
            with (self.subTest(single=single, reading=reading),
                  patch.object(app.special_kibo, "load_template", return_value=object()),
                  patch.object(app.special_kibo, "detect_score", return_value=(False, .1)),
                  patch.object(app.special_kibo, "detect_location", return_value=(not single, .91, icon)),
                  patch.object(app.kibo_screen, "rim_candidate", return_value=icon),
                  patch.object(app.kibo_screen, "marker", return_value=reading)):
                service, _, events = simulate([sample(100+i) for i in range(len(self.frames))], home=home, alerts=True)
                self.assertEqual(service.fix, home)
                self.assertFalse(service.worker.special_kibo_failed)
                self.assertEqual([t for t, e, _ in events if e == "special_kibo"], alerts)
                seen = [p for _, e, p in events if e == "special_kibo_seen"]
                self.assertEqual(bool(seen), bool(alerts))
                self.assertTrue(all(p[3] for p in seen))
                self.assertFalse(any(e == "special_kibo_frame" for _, e, _ in events))

    def test_restarts_preserve_queued_fallback_but_ignore_late_duplicates(self):
        app = load_apmap()
        for reason in ("landing", "stall", "session"):
            with (self.subTest(reason=reason), patch.object(app.LiveWorker, "start"),
                  patch("src.kibo.map_service.uses_child_session", return_value=False)):
                service = MapService(Mock())
                service.set_region("xysg")
                service.start()
                old = service.worker
                events = []
                service.listeners.append(lambda name, data: events.append(name))
                event = ("region_fallback", (service.generation, "xysg"))
                old.events.put(("frame", (service.generation, self.other, "已定位", 10, 5, 90)))
                for _ in range(app.POLL_EVENT_LIMIT):
                    old.events.put(("status", "旧状态"))
                old.events.put(event)
                if reason == "landing":
                    self.assertTrue(service.request_locator_reset("xysg"))
                elif reason == "stall":
                    service.restart_requested = True
                else:
                    service._child_session = True
                service.poll()
                self.assertIsNot(old, service.worker)
                self.assertIsNone(service._selected_region)
                self.assertEqual(service.worker.selection.get_nowait(), (service.generation, None))
                self.assertIsNone(service.fix)
                self.assertNotIn("frame", events)
                self.assertEqual(events.count("auto_region"), 1)
                self.assertEqual(events.count("region_notice"), 1)
                service.set_region("xysg")
                service.worker.events.put(event)
                service.poll()
                self.assertEqual(service._selected_region, "xysg")
                self.assertEqual(events.count("auto_region"), 1)
                service.stop()

    def test_restart_rejects_stale_mismatched_or_route_fallback(self):
        app = load_apmap()
        for route in (None, "fls"):
            with (self.subTest(route=route), patch.object(app.LiveWorker, "start"),
                  patch("src.kibo.map_service.uses_child_session", return_value=False)):
                service = MapService(Mock())
                service.set_region("xysg")
                service.set_locator_region(route)
                service.start()
                service.worker.events.put(("region_fallback", (service.generation-1, "xysg")))
                service.worker.events.put(("region_fallback", (service.generation, "fls")))
                if route:
                    service.worker.events.put(("region_fallback", (service.generation, "xysg")))
                service.restart_requested = True
                service.poll()
                self.assertEqual(service._selected_region, "xysg")
                self.assertEqual(service.worker.region, route or "xysg")
                service.stop()

    def test_good_selection_never_widens(self):
        home = loc.Fix("xysg", 512, 512, 1.74, .8, .2)
        service, searches, events = simulate(self.frames, home=home, foreign=self.other)
        self.assertEqual(service.fix, home)
        self.assertEqual(service._selected_region, "xysg")
        self.assertEqual({r for _, r in searches}, {"xysg"})
        self.assertFalse(any(e == "auto_region" for _, e, _ in events))

    def test_three_strong_global_votes_release_manual_once(self):
        for hz in (5, 8):
            service, searches, events = simulate([sample()] * (8*hz), foreign=self.other, hz=hz)
            self.assertEqual([t for t, r in searches if r is None], [4., 5., 6.])
            self.assertEqual(service.fix, self.other)
            self.assertEqual(service.worker.tracking_selection, (1, None, False))
            self.assertIsNone(service._selected_region)
            self.assertEqual([(t, p) for t, e, p in events if e == "auto_region"], [(6+1/hz, None)])
            self.assertEqual([p for _, e, p in events if e == "region_notice"],
                             ["当前不在所选区域，已改为自动"])
            self.assertFalse(any(p[1] for t, e, p in events if e == "frame" and t < 6+1/hz))

    def test_no_vote_weak_singleton_or_failed_live_check_keeps_searching(self):
        for vote, verify in ((None, True), (replace(self.other, margin=.07), True),
                             (replace(self.other, margin=None), True), (self.other, False)):
            with self.subTest(vote=vote, verify=verify):
                service, searches, events = simulate(self.frames, foreign=vote, verify=verify)
                self.assertIn(None, [r for _, r in searches])
                self.assertIsNone(service.fix)
                self.assertEqual(service._selected_region, "xysg")
                self.assertFalse(any(e == "auto_region" for _, e, _ in events))

    def test_route_only_and_route_takeover_never_release(self):
        for route, change_at in (("xysg", None), (None, 31)):
            service, searches, events = simulate(self.frames, route=route, change_at=change_at,
                                                foreign=self.other)
            self.assertTrue(all(r == "xysg" for t, r in searches if not change_at or t >= 6.2))
            self.assertEqual(service._locator_region, "xysg")
            self.assertEqual(service._selected_region, "xysg")
            self.assertFalse(any(e == "auto_region" for _, e, _ in events))

    def test_invisible_fog_unusable_and_interrupted_timing(self):
        for invalid in (None, sample(30), sample(255)):
            frames = self.frames[:18] + [invalid] * 24 + self.frames[:18]
            service, searches, events = simulate(frames, foreign=self.other)
            self.assertNotIn(None, [r for _, r in searches])
            self.assertEqual(service._selected_region, "xysg")
            self.assertFalse(any(e == "auto_region" for _, e, _ in events))

    def test_fog_after_two_votes_resets_evidence(self):
        service, _, events = simulate(self.frames[:29]+[sample(30)]+self.frames[:26], foreign=self.other)
        self.assertEqual(service._selected_region, "xysg")
        self.assertFalse(any(e == "auto_region" for _, e, _ in events))

    def test_strong_but_jumping_peaks_cannot_release(self):
        from itertools import cycle
        votes = cycle([self.other, replace(self.other, x=1500)])
        service, _, events = simulate(self.frames, foreign=lambda: next(votes))
        self.assertEqual(service._selected_region, "xysg")
        self.assertFalse(any(e == "auto_region" for _, e, _ in events))

    def test_service_discards_late_release_after_user_change(self):
        service, _, events = simulate(self.frames[:1])
        previous = service.generation
        service.set_region("fls")
        service.worker.events.put(("region_fallback", (previous, "xysg")))
        service.worker.events.put(("region_fallback", (service.generation, "xysg")))
        service.poll()
        self.assertEqual(service._selected_region, "fls")
        self.assertFalse(any(e == "auto_region" for _, e, _ in events))

    def test_main_thread_notice_expires_without_changing_fix_status(self):
        from src.ui import MapTab as ui

        # 模拟仍在轮询的页面和没有提醒订阅的旧版定位服务。
        tab = Mock(_map_disposed=False)
        tab.service._lock = None
        tab.service.loading = ""
        tab.service.status = "已定位"
        tab.service.kibo_marks.marks.return_value = []
        tab.service.route_snapshot.return_value = {"progress": ""}
        message = "当前不在所选区域，已改为自动"
        with patch.object(ui.time, "monotonic", return_value=1.) as clock:
            ui.MapTab._on_event(tab, "auto_region", None)
            ui.MapTab._on_event(tab, "region_notice", message)
            tab.region_box.setCurrentIndex.assert_called_once_with(0)
            tab.service.set_region.assert_not_called()
            ui.MapTab._tick(tab)
            tab.status_label.set_message.assert_called_with(message + " · 已定位")
            clock.return_value = 7.
            ui.MapTab._tick(tab)
            tab.status_label.set_message.assert_called_with("已定位")
            tab._map_disposed = True
            ui.MapTab._tick(tab)
            self.assertEqual(tab.service.poll.call_count, 2)
            self.assertEqual(tab.status_label.set_message.call_count, 2)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "apmap" / "tests"))
    from replay_night import crop, read_map, mapdata

    cv2.setNumThreads(2)
    model = loc.Matcher({name: read_map(name) for name in mapdata.REGIONS})
    frames = [crop(mapdata.read_image(path))[0] for path in sorted((root/"ai"/"night_frames").glob("*.png"))]
    assert len(frames) == 6
    service, searches, events = simulate([frame for frame in frames for _ in range(7)], matcher=model)
    assert service._selected_region is None and service.fix.region == "fls"
    assert (service.fix.x, service.fix.y) == (5762, 1886)
    print("搜索范围", searches, "切换时间", [t for t, e, _ in events if e == "auto_region"],
          "定位", service.fix.region, service.fix.x, service.fix.y)
