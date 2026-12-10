from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.kibo.map_service import MapService

from apmap.bsm.locator import CENTER, RADIUS
from apmap.bsm.special_kibo import icon_to_map
from src.kibo.kibo_marks import KiboMarks, record_position
from src.kibo.records import BEIJING


class MarksTests(unittest.TestCase):
    def test_coordinates(self):
        cx, cy = CENTER
        def convert(dx, dy):
            return icon_to_map(300, 500, 1.7, (2*(cx+dx), 2*(cy+dy)), 580)
        self.assertEqual(convert(0, 0), (300, 500, False))
        self.assertEqual(convert(10, -20), (317, 466, False))
        self.assertTrue(convert(.86*RADIUS, 0)[2])
        self.assertFalse(convert(.65*RADIUS, 0)[2])

    def test_edge_sighting_on_ray_merges_into_precise_mark(self):
        # 2026-12-08 实测：精确点 (3566,3980)，飞离后边缘推算点 (3642,4119) 约 97 米外被记成第二只
        from math import atan2, hypot
        with TemporaryDirectory() as directory:
            store = KiboMarks(Path(directory)/"marks.json", lambda: 1000)
            store.observe("fls", 3566, 3980, False)
            ox, oy = 3480, 3830
            dx, dy = 3566-ox, 3980-oy
            ray = (ox, oy, atan2(dx, -dy))
            store.observe("fls", ox+dx*1.8, oy+dy*1.8, True, radius=36, ray=ray)
            self.assertEqual(len(store.marks("fls", include_suspect=True)), 1)
            # 偏离射线 60 米的边缘观测仍是新标点
            L = hypot(dx, dy); px, py = -dy/L, dx/L
            from apmap.bsm.render import METERS_PER_PIXEL
            off = 60 / METERS_PER_PIXEL["fls"]
            store.observe("fls", ox+dx*1.8+px*off, oy+dy*1.8+py*off, True, radius=36,
                          ray=(ox+px*off, oy+py*off, atan2(dx, -dy)))
            self.assertEqual(len(store.marks("fls", include_suspect=True)), 2)

    def test_hit_only_disk_throttle(self):
        now = 1000
        with TemporaryDirectory() as directory:
            store = KiboMarks(Path(directory)/"marks.json", lambda: now)
            with patch.object(store, "_save", wraps=store._save) as save:
                store.observe("fls", 0, 0, False)
                now += 1
                store.observe("fls", 0, 0, True)
                self.assertEqual(save.call_count, 1)
                now += 1
                store.observe("fls", 0, 0, True)
                self.assertEqual(save.call_count, 2)
                store.observe("fls", 4, 4, False)
                self.assertEqual(save.call_count, 3)

    def test_service_rollover_without_worker(self):
        now = datetime(2026, 12, 8, 3, 59, tzinfo=BEIJING).timestamp()
        with TemporaryDirectory() as directory:
            store = KiboMarks(Path(directory)/"marks.json", lambda: now)
            service = MapService(store)
            service._apply("special_kibo_seen", ("xysg", 30, 40, False, .9))
            service._apply("special_kibo", 100)
            service.record_scan(SimpleNamespace(region="xysg", x=30, y=40))
            self.assertEqual(len(store.marks("xysg", include_suspect=True)), 1)
            version = service.marks_version
            now += 120
            service.poll()
            self.assertGreater(service.marks_version, version)
            self.assertFalse(store.marks(include_suspect=True))
            self.assertFalse(service.scans)
            self.assertEqual(service.special_kibo_at, 0)

    def test_daily_marks(self):
        now = datetime(2026, 12, 8, 3, 59, tzinfo=BEIJING).timestamp()
        with TemporaryDirectory() as directory:
            path = Path(directory)/"marks.json"
            store = KiboMarks(path, lambda: now)
            first = store.observe("xysg", 20, 40, True)
            store.observe("xysg", 30, 50, True)
            store.observe("xysg", 10, 20, False)
            store.observe("xysg", 12, 24, False)
            mark = store.observe("xysg", 20, 40, True)
            self.assertEqual(mark["id"], first["id"])
            self.assertEqual((mark["x"], mark["y"], mark["edge"], mark["hits"]), (11, 22, False, 5))
            state = SimpleNamespace(fix=True, region="xysg", x=25, y=35)
            self.assertEqual(record_position(state, "", store), (11, 22, "小地图图标推算"))
            now += 11
            self.assertEqual(record_position(state, "", store), (None, None, ""))
            self.assertTrue(store.delete(first["id"]))
            store = KiboMarks(path, lambda: now)
            self.assertIsNone(store.observe("xysg", 21, 40, True))
            store.observe("fls", 20, 40, False)
            now += 109
            self.assertTrue(store.ensure_day(now))
            self.assertFalse(store.marks(include_suspect=True))
            self.assertIsNotNone(store.observe("xysg", 21, 40, True))


class FusionTests(unittest.TestCase):
    def test_edge_and_camera_disagreement(self):
        from apmap.bsm.kibo_screen import estimate
        from apmap.bsm.render import METERS_PER_PIXEL
        scale = METERS_PER_PIXEL["fls"]
        fix = SimpleNamespace(region="fls", x=0, y=0)
        mini = (0, -40/scale, True)
        x, y, edge, source, radius = estimate(fix, mini, 180, (.5, 80))
        self.assertAlmostEqual(x, 0)
        self.assertAlmostEqual(-y*scale, 70)
        self.assertTrue(edge)
        self.assertNotIn("测距", source)
        self.assertGreaterEqual(radius, 20)

    def test_record_without_fix_and_old_capture(self):
        from src.kibo.records import RecordBook
        with TemporaryDirectory() as d:
            book = RecordBook(Path(d)/"records")
            self.assertIsNone(book.add("fls", None, None, None, "map_minimap"))
            self.assertIsNone(book.add("fls", 1, 2, None, "map_catch"))
            self.assertFalse(book.path.exists())

    def test_waypoint_weighted_progress(self):
        from src.kibo.route import Route, Waypoint
        with TemporaryDirectory() as d:
            service = MapService(KiboMarks(Path(d)/"marks"))
            routes = [Route("段", "xysg", [Waypoint(3491,5114)]*n) for n in (2,8)]
            paths = [Path(d)/str(i) for i in range(2)]
            for route,path in zip(routes,paths):
                route.save(path)
            service.set_route(routes[0])
            service.set_progress(1,1,2,[2,8])
            service.set_route(routes[1])
            service.set_progress(2,2,2,[2,8])
            snap = service.route_snapshot("xysg")
            self.assertIn("点 3/8 · 本段 25% · 整图 30%", snap["progress"])
            service.set_route(None)
            self.assertFalse(service.route_snapshot("xysg")["progress"])

    def test_screen_icon_requires_distance(self):
        import cv2
        import numpy as np
        from apmap.bsm.kibo_screen import marker
        from apmap.bsm.special_kibo import load_template
        template = load_template()
        frame = np.zeros((540,960,3), np.uint8)
        frame[280:300,590:610] = cv2.resize(template,(20,20))
        self.assertIsNone(marker(frame,template,lambda _: "菜单"))
        self.assertIsNone(marker(frame,template,lambda _: "180m"))
        self.assertEqual(marker(frame,np.dstack((template,template[:,:,0])),lambda _: "90m"), (600/960,90))

    def test_best_radius_survives_departure(self):
        with TemporaryDirectory() as d:
            store = KiboMarks(Path(d)/"marks")
            first = store.observe("fls", 1, 2, True, radius=16)
            for radius in range(18, 56, 2):
                mark = store.observe("fls", radius, 2, True, radius=radius)
            self.assertEqual(mark["id"], first["id"])
            self.assertEqual(mark["best_radius"], 16)
            self.assertLessEqual(mark["radius"], 20)
            self.assertIn([1, 2], mark["samples"])
            store.marks(include_suspect=True)[0]["samples"].clear()
            self.assertTrue(store.marks(include_suspect=True)[0]["samples"])

    def test_crossing_rays_and_parallel_rejection(self):
        from math import pi
        from src.kibo.kibo_marks import intersect
        self.assertIsNone(intersect([(0,10,0), (1,10,0)], 1))
        with TemporaryDirectory() as d:
            store = KiboMarks(Path(d)/"marks")
            store.observe("fls", 1, 2, True, ray=(0,40,0))
            mark = store.observe("fls", 3, 2, True, ray=(-40,0,pi/2))
            self.assertAlmostEqual(mark["x"], 0)
            self.assertAlmostEqual(mark["y"], 0)
            self.assertIn("交会", mark["source"])

    def test_bad_json_legacy_fields_and_restore(self):
        import json
        with TemporaryDirectory() as d:
            path = Path(d)/"marks"
            path.write_text("{")
            store = KiboMarks(path)
            mark = store.observe("fls", 3, 4, False)
            data = json.loads(path.read_text("utf8"))
            del data["deleted"]
            path.write_text(json.dumps(data))
            store = KiboMarks(path)
            self.assertTrue(store.delete(mark["id"]))
            store.restore_deleted()
            self.assertEqual(store.marks(include_suspect=True), [mark])

    def test_stale_fix_cannot_bind_or_change_region(self):
        from src.kibo.kibo_marks import recent_mark
        with TemporaryDirectory() as d:
            store = KiboMarks(Path(d)/"marks")
            service = MapService(store)
            fix = SimpleNamespace(region="fls", x=3, y=4, score=.9)
            service._apply("frame", (0, fix, "定位中", 0, 8, 20))
            self.assertIsNone(service.region)
            self.assertEqual(service.fix_at, 0)
            store.observe("fls", 3, 4, False)
            self.assertIsNone(recent_mark(SimpleNamespace(fix=False,region="fls",x=3,y=4), store))

    def test_watchdog_preserves_selection_while_searching(self):
        import time
        from unittest.mock import Mock
        service = MapService(Mock())
        with patch("src.kibo.map_service.load_apmap") as app, patch(
                "src.kibo.map_service.uses_child_session", return_value=False):
            service.start()
            service.set_region("fls")
            before = service.generation
            service.status = "定位中"
            service.frame_at = time.time()-20
            service.poll()
            self.assertEqual(service.generation, before+1)
            self.assertEqual(app.return_value.LiveWorker.call_args.args, (8., "fls"))

    def test_rim_threshold_stability_and_pairing(self):
        import math
        import numpy as np
        from apmap.bsm.special_kibo import SpecialKiboMonitor
        from apmap.bsm.kibo_screen import clamped, estimate
        from apmap.bsm.locator import FRAME_SIZE
        from apmap.bsm.render import METERS_PER_PIXEL
        frame = np.zeros((FRAME_SIZE[1], FRAME_SIZE[0],3), np.uint8)
        for radius, expected in ((.659,False),(.661,True)):
            self.assertEqual(clamped(frame,(CENTER[0]+radius*RADIUS,CENTER[1])),expected)
        monitor = SpecialKiboMonitor()
        self.assertFalse(monitor.stable_edge("fls",math.radians(359)))
        self.assertTrue(monitor.stable_edge("fls",0))
        self.assertFalse(monitor.stable_edge("fls",math.radians(6)))
        fix = SimpleNamespace(region="fls",x=0,y=0)
        scale = METERS_PER_PIXEL["fls"]
        mini = (0,-40/scale,True)
        self.assertIsNone(estimate(fix,mini,180,(.5,90),single_channel=True))
        self.assertIsNone(estimate(fix,mini,0,(.5,20),single_channel=True))
        x,y,*_ = estimate(fix,mini,20,(.5,90))
        self.assertAlmostEqual(x,0)
        self.assertAlmostEqual(-y*scale,math.sqrt(90**2-18**2))
        self.assertGreater(estimate(fix,(*mini[:2],False),0,(.5,94))[-1],8)

    def test_narrow_one_on_bright_background(self):
        import numpy as np
        from apmap.bsm.kibo_screen import read_digits
        strip = np.full((38,75,3),198,np.uint8)
        strip[10:23,22:25] = 253
        strip[17:23,28:34] = 253
        self.assertEqual(read_digits(strip),1)

    def test_progress_cannot_revive_cleared_plan(self):
        from threading import Event, Thread
        from src.kibo.route import Route, Waypoint
        service = MapService()
        service.set_route(Route("段","fls",[Waypoint(1,1)]))
        started = Event()
        def update():
            started.set()
            service.set_progress(0,1,1,[1])
        with service._lock:
            writer = Thread(target=update)
            writer.start()
            self.assertTrue(started.wait(1))
            service.set_route(None)
        writer.join(2)
        self.assertFalse(writer.is_alive())
        self.assertIsNone(service.plan_counts)
        self.assertIsNone(service.target_index)
        self.assertEqual(service.progress_text, "")
