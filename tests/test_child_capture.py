import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.map_service import MapService, load_apmap


class ChildCaptureTests(unittest.TestCase):
    def test_child_capture_uses_current_session_registration_when_checkout_has_junction(self):
        from pathlib import Path
        from src.kibo import map_service

        roots = {
            str(Path.cwd()): {"session": 36, "port": 60023},
            str(map_service.APMAP_DIR.parent): {"session": 33, "port": 63601},
        }
        with (patch("ok.child_session.win_api.child_session_id", return_value=36),
              patch("ok.child_session.protocol.agent_file", side_effect=lambda root: root),
              patch("ok.child_session.protocol.read_json", side_effect=lambda path: roots.get(path))):
            self.assertEqual(map_service._child_project_dir(), str(Path.cwd()))

    def test_no_picture_is_asked_for_while_the_game_is_being_opened(self):
        """开游戏那一会儿，助手看的是启动器窗口，画面不动就好几秒才有一张：别处要走一张，那边就等不到了。"""
        from src.kibo import game_launcher, map_service
        client = Mock()
        with patch("ok.child_session.client.AgentClient", return_value=client), patch.object(map_service, "_child_project_dir", return_value="x"):
            eye = map_service.child_capture()
        with game_launcher.LOCK:
            self.assertIsNone(eye.read_frame())
        client.frame.assert_not_called()
        self.assertIs(client.frame.return_value, eye.read_frame())

    def test_the_latest_picture_is_kept_for_whoever_asks(self):
        """AI 问停在哪一屏时看的就是它。画面不动时没有新的一张，手里那张还是现在的样子；助手断了、好一会儿没去要过的，不能再当成现在的。"""
        from ok.child_session.protocol import AgentError
        from src.kibo import map_service
        client, clock = Mock(), [100.]
        with patch("ok.child_session.client.AgentClient", return_value=client), patch.object(map_service, "_child_project_dir", return_value="x"), \
                patch.object(map_service, "_seen", (None, 0., 0.)), patch.object(map_service.time, "monotonic", lambda: clock[0]), patch.object(map_service.helpers_alive, "KEEPER"):
            eye = map_service.child_capture()
            self.assertIsNone(map_service.latest())
            client.frame.return_value = "甲"
            self.assertEqual("甲", eye.read_frame())
            client.frame.return_value = None
            for _ in range(3):
                clock[0] += 9
                self.assertIsNone(eye.read_frame())
                self.assertEqual("甲", map_service.latest())
            clock[0] += 11
            self.assertIsNone(map_service.latest())
            eye.read_frame()
            client.frame.side_effect = AgentError("断了")
            with self.assertRaises(AgentError):
                eye.read_frame()
            self.assertIsNone(map_service.latest())
            method = Mock(get_frame=Mock(side_effect=["乙", None, RuntimeError("截不到"), "丙"]))
            desk = map_service.desktop_capture(Mock(), source=lambda: method)
            got = [(desk.read_frame(), map_service.latest()) for _ in range(4)]
            self.assertEqual([("乙", "乙"), (None, "乙"), (None, None), ("丙", "丙")], got)
            gone = [method, None]
            desk = map_service.desktop_capture(Mock(), source=lambda: gone.pop(0) if gone else None)
            desk.read_frame()                                                 # 游戏关掉了：最后那张不是现在的样子
            self.assertIsNone(map_service.latest())

    def test_whoever_got_the_newer_picture(self):
        """跑图和定位各要各的画面，一张只给一边。问最后那张是什么样，取两边里晚的那张；画面没变、又去要过一次的，不算更晚。"""
        from src.kibo import map_service
        client, clock = Mock(), [100.]
        task = lambda frame, at: Mock(_last_frame=frame, _last_frame_time=at)
        with patch("ok.child_session.client.AgentClient", return_value=client), patch.object(map_service, "_child_project_dir", return_value="x"), \
                patch.object(map_service, "_seen", (None, 0., 0.)), patch.object(map_service.time, "time", lambda: clock[0]):
            eye = map_service.child_capture()
            self.assertEqual("跑图的", map_service.newest(task("跑图的", 50.)))
            self.assertIsNone(map_service.newest(task(None, 0.)))
            client.frame.return_value = "定位的"
            eye.read_frame()
            client.frame.return_value = None
            clock[0] = 300.
            eye.read_frame()
            self.assertEqual(["定位的", "跑图的", "定位的"], [map_service.newest(task(*one)) for one in (("跑图的", 99.), ("跑图的", 101.), (None, 0.))])

    def test_child_capture_falls_back_to_host_path_when_no_current_registration(self):
        from pathlib import Path
        from src.kibo import map_service

        with (patch("ok.child_session.win_api.child_session_id", return_value=36),
              patch("ok.child_session.protocol.agent_file", side_effect=lambda root: root),
              patch("ok.child_session.protocol.read_json", return_value=None)):
            self.assertEqual(map_service._child_project_dir(), str(Path.cwd()))

    def test_daily_marking_only_starts_in_existing_child_session(self):
        service = MapService(Mock())
        with patch("src.kibo.map_service.uses_child_session",return_value=False), \
                patch("src.kibo.map_service.load_apmap") as loader:
            service.start(native_only=True)
            self.assertIsNone(service.worker)
            loader.assert_not_called()
            self.assertIn("已停止",service.status)

    def test_native_marking_restart_and_device_switch_never_create_desktop_capture(self):
        app = load_apmap()
        for restart in (False,True):
            service = MapService(Mock())
            with self.subTest(restart=restart), patch.object(app.LiveWorker,"start") as started, \
                    patch("src.kibo.map_service.uses_child_session",return_value=True) as source, \
                    patch("src.kibo.map_service.child_capture") as capture:
                service.start(native_only=True)
                self.assertIs(service.worker.capture_factory, capture)
                service.worker.sweep_active.set()
                old = service.worker
                service.restart_requested = True
                service.poll()
                self.assertIsNot(old, service.worker)
                self.assertTrue(old.stop.is_set())
                self.assertIs(service.worker.capture_factory, capture)
                self.assertTrue(service.worker.sweep_active.is_set())
                old = service.worker
                source.return_value = False
                service.restart_requested = restart
                service.poll()
                self.assertIsNone(service.worker)
                self.assertTrue(old.stop.is_set())
                self.assertIn("已停止",service.status)
                self.assertEqual(started.call_count,2)
                capture.assert_not_called()

    def test_only_recent_same_generation_detail_defers_replay_loss_restart(self):
        from src.kibo.route import Navigator
        service = MapService(Mock())
        service.worker = Mock()
        service._locator_region = "fls"
        nav = Navigator.__new__(Navigator)
        nav.owner_replay = True
        nav.recent_route_detail = service.recent_route_detail
        with patch("src.kibo.map_service.time.perf_counter", return_value=100):
            service.worker.route_detail = service.generation, 99.
            self.assertFalse(nav._lost_restart_due(12))
            self.assertTrue(nav._lost_restart_due(18))
            nav.owner_replay = False
            self.assertTrue(nav._lost_restart_due(5))
            nav.owner_replay = True
            for signal in (None, (service.generation - 1, 100.), (service.generation, 98.)):
                service.worker.route_detail = signal
                self.assertTrue(nav._lost_restart_due(12))
            service.worker.route_detail = service.generation, 99.
            service._locator_region = None
            self.assertTrue(nav._lost_restart_due(12))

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
