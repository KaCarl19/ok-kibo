import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.map_service import MapService, load_apmap


class ChildCaptureTests(unittest.TestCase):
    def test_route_scope_survives_restarts_and_ignores_late_old_frames(self):
        from types import SimpleNamespace
        from src.kibo.route import Route, Waypoint
        app = load_apmap()
        service = MapService(Mock())
        old_fix = SimpleNamespace(region="fls", x=10, y=20, score=.9)
        route = Route("补飞", "xysg", [Waypoint(1, 2)])
        with (patch("src.kibo.map_service.uses_child_session", return_value=False),
              patch.object(app.LiveWorker, "start"), patch("src.kibo.terrain.mountain_spans", return_value=())):
            service.set_region("fls")
            service.start()
            old = service.generation
            service._apply("frame", (old, old_fix, "已定位", 1, 8, 0))
            service.set_route(route)
            generation = service.generation
            self.assertGreater(generation, old)
            self.assertEqual(service.worker.selection.get_nowait(), (old, "fls"))
            self.assertEqual(service.worker.selection.get_nowait(), (generation, "xysg", True))
            service.worker.events.put(("frame", (old, old_fix, "已定位", 1, 8, 0)))
            service.poll()
            self.assertFalse(service.state().located)
            self.assertEqual(service.region, "fls")
            service.set_route(route)
            service.set_region("xll")
            self.assertEqual(service.generation, generation)
            service.restart_requested = True
            service.poll()
            self.assertEqual(service.worker.selection.get_nowait(), (service.generation, "xysg", True))
            self.assertEqual(service.region, "fls")
            service.set_locator_region("fls")  # 模拟仍带着上条路线的区域锁
            self.assertTrue(service.request_locator_reset("xysg"))
            service.poll()
            self.assertIsNone(service.region)
            self.assertEqual(service.worker.selection.get_nowait(), (service.generation, "xysg", True))
            service.set_route(Route("换区", "fls", [Waypoint(3, 4)]))
            self.assertEqual(service.worker.selection.get_nowait(), (service.generation, "fls", True))
            service.set_route(None)
            self.assertEqual(service.worker.selection.get_nowait(), (service.generation, "xll"))

    def test_full_reset_replaces_worker_and_capture_and_rejects_stale_results(self):
        from bsm import locator, mapdata
        app = load_apmap()
        for child in (True, False):
            with self.subTest(child=child):
                service = MapService(Mock())
                listener = Mock()
                service.listeners.append(listener)
                make_capture = Mock(side_effect=lambda: Mock(calibration={"old": [1, 2, 3]},
                                                              manual={"chosen": [4, 5, 6]}))
                with (patch("src.kibo.map_service.uses_child_session", return_value=child),
                      patch("bsm.capture.HAS_MSS", True),
                      patch("src.kibo.map_service.child_capture" if child else "apmap_app.Capture", make_capture),
                      patch.object(app.LiveWorker, "start"), patch.object(mapdata, "clear_tiles") as clear,
                      patch("src.kibo.map_service.time.monotonic") as clock):
                    service.set_region("xysg")
                    service.start(5)
                    old = service.worker
                    old.sweep_active.set()
                    first_capture = old.capture_factory()
                    service.fix = Mock()
                    service.route_points = ((1, 2),)
                    clock.return_value = 5
                    locator.base_mask()
                    locator.ring_coordinates()
                    service.restart_requested = True
                    self.assertTrue(service.request_locator_reset("fls"))
                    self.assertFalse(service.state().located)
                    self.assertFalse(service.request_locator_reset("fls"))
                    old.events.put(("frame", (service.generation, Mock(), "已定位", 10, 5, 90)))
                    service.poll()
                    new = service.worker
                    self.assertIsNot(old, new)
                    self.assertTrue(old.stop.is_set())
                    self.assertTrue(new.sweep_active.is_set())
                    self.assertIsNone(new.region)
                    self.assertEqual(new.recovery_region, "fls")
                    self.assertEqual(new.selection.get_nowait(), (service.generation, None))
                    self.assertEqual(service.route_points, ((1, 2),))
                    listener.assert_any_call("auto_region", None)
                    listener.assert_any_call("sweep_break", service.generation)
                    clear.assert_called_once()
                    self.assertEqual(locator.base_mask.cache_info().currsize, 0)
                    self.assertEqual(locator.ring_coordinates.cache_info().currsize, 0)
                    fresh = new.capture_factory()
                    self.assertIsNot(first_capture, fresh)
                    self.assertEqual(fresh.calibration, {})
                    self.assertEqual(fresh.manual, {"chosen": [4, 5, 6]})
                    self.assertTrue(first_capture.calibration)
                    service.poll()
                    self.assertIs(service.worker, new)
                    self.assertFalse(service.state().located)
                    clock.return_value = 604.9
                    self.assertFalse(service.request_locator_reset("fls"))
                    clock.return_value = 605
                    self.assertTrue(service.request_locator_reset("fls"))

    def test_single_frame_supplies_minimap_and_client_regions(self):
        app = load_apmap()
        api = app.capture_api
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[20:30, 40:50] = [12, 34, 56]
        source = Mock()
        source.frame.side_effect = [frame, None]
        with patch.object(api, "load", return_value={"calibration": {}, "manual_minimap": {
                "1920x1080": [125, 115, 80]}}):
            capture = api.ExternalFrameCapture(source.frame, source.close)
        worker = app.LiveWorker(8, None, capture_factory=lambda: capture)
        cap = worker.capture_factory()
        minimap, status = cap.grab(1)
        self.assertIsNone(status)
        self.assertGreater(minimap.size, 0)
        self.assertEqual(cap.circle, (125, 115, 80))
        self.assertTrue(cap.foreground_now())
        self.assertEqual(cap.client_size(), "1920x1080")
        np.testing.assert_array_equal(cap.grab_client(region=(40, 20, 10, 10)), frame[20:30, 40:50])
        source.frame.assert_called_once()
        self.assertEqual(cap.grab(2), (None, "抓屏失败"))
        self.assertIsNone(cap.grab_client())
        cap.close()
        source.close.assert_called_once()

    def test_switch_replaces_worker_and_invalidates_fix(self):
        service = MapService(Mock())
        with patch("src.kibo.map_service.load_apmap") as app, patch(
                "src.kibo.map_service.uses_child_session", side_effect=[False, True, True]):
            service.start()
            old = service.worker
            service.fix = Mock()
            service.poll()
            old.stop.set.assert_called_once()
            self.assertIsNone(service.fix)
            self.assertIsNotNone(app.return_value.LiveWorker.call_args.kwargs["capture_factory"])
