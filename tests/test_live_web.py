import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request
from unittest.mock import Mock, patch
from types import SimpleNamespace
import time

import cv2
import numpy as np

from src.kibo.live_web import LiveWeb
from src.kibo.map_service import MapService
from src.kibo.kibo_marks import KiboMarks
from src.kibo.records import RecordBook
from src.kibo.apmap_client import MapState
from src.kibo.route import Route, Waypoint
from src.kibo.sweep_store import SweepStore


class LiveWebTests(unittest.TestCase):
    def test_clock_rollback_drops_future_cache_and_accepts_the_next_picture(self):
        from src.kibo import live_web
        frame = live_web.LiveFrame(SimpleNamespace(route_region="xysg"))
        executor = Mock(_last_frame=np.zeros((24, 40, 3), np.uint8), _last_frame_time=7200., current_task=object())
        fake = SimpleNamespace(og=SimpleNamespace(executor=executor))
        wall, ticks = 7200., 0.
        with patch.dict("sys.modules", ok=fake), patch.object(live_web, "time", SimpleNamespace(
                time=lambda: wall, monotonic=lambda: ticks)):
            self.assertEqual(7200., frame()[1])
            wall, ticks = 3600., 1.1
            self.assertIsNone(frame())
            executor._last_frame_time = wall = 3601.
            ticks += 1.1
            self.assertEqual(3601., frame()[1])
            executor.method.get_frame.assert_not_called()

    def test_frame_endpoint(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            service = MapService(KiboMarks(path / "marks.json"))
            web = LiveWeb(service, token_path=path / "token.json")
            port = web.start(0, "127.0.0.1")
            self.addCleanup(web.stop)
            url = f"http://127.0.0.1:{port}/api/frame.jpg"
            opener = build_opener(ProxyHandler({}))
            executor = Mock(_last_frame=None, _last_frame_time=0, current_task=object())
            fake_ok = SimpleNamespace(og=SimpleNamespace(executor=executor))
            with patch.dict("sys.modules", ok=fake_ok):
                with self.assertRaises(HTTPError) as error:
                    opener.open(url, timeout=3)
                self.assertEqual(error.exception.code, 403)
                url += "?k=" + web.server.token
                with opener.open(url, timeout=3) as response:
                    self.assertEqual(response.status, 204)
                executor._last_frame = np.zeros((720, 1280, 3), np.uint8)
                executor._last_frame_time = time.time() - 10
                web.server.live_frame.next_check = 0
                with opener.open(url, timeout=3) as response:
                    self.assertEqual(response.headers.get_content_type(), "image/jpeg")
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    self.assertEqual(float(response.headers["X-Frame-Time"]), executor._last_frame_time)
                    jpeg = np.frombuffer(response.read(), dtype=np.uint8)
                    self.assertEqual(cv2.imdecode(jpeg, cv2.IMREAD_COLOR).shape[:2], (540, 960))
                executor.method.get_frame.assert_not_called()
                executor.current_task = None
                executor.method.get_frame.return_value = executor._last_frame
                web.server.live_frame.next_check = 0
                web.server.live_frame()
                web.server.live_frame()
                executor.method.get_frame.assert_called_once()

    def test_snapshots_and_access(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            marks = KiboMarks(path/"marks.json")
            mark = marks.observe("xysg", 11, 22, False)
            service = MapService(marks)
            service.region = "xysg"
            service.set_route(Route("测试", "xysg", [Waypoint(10, 20)]))
            service.set_target(0)
            store = SweepStore(path/"sweep.json", path/"absent")
            sample = MapState("xysg", 10, 20, 90, 1, True, 1., None, None)
            for _ in range(22):
                service.record_scan(sample)
            book = RecordBook(path/"records.jsonl")
            book.add("xysg", 1, 2, None, "map_minimap")
            from src.kibo.susu import SusuCategory, SusuData, SusuPoint
            category = SusuCategory("kiboHabitat", "奇波", None, [], True, 1)
            point = SusuPoint("example", "测试点", category.key, None, None, "fls", 120, 220, "示例前置")
            data = SusuData([category], [point], {})
            web = LiveWeb(service, store, data, book=book, token_path=path/"live_web.json")
            port = web.start(0, "127.0.0.1")
            try:
                url = f"http://127.0.0.1:{port}/api/state?k="
                opener = build_opener(ProxyHandler({}))
                with opener.open(url + web.server.token, timeout=3) as reply:
                    state = json.load(reply)
                def get(endpoint):
                    address = f"http://127.0.0.1:{port}/api/{endpoint}&k=" + web.server.token
                    with opener.open(address, timeout=3) as response:
                        return json.load(response)

                catalog = get("pois?region=fls")
                self.assertEqual(catalog["points"][0]["prereq"], "示例前置")
                self.assertTrue(catalog["categories"]["奇波"]["on"])
                self.assertEqual(get("sweep?region=fls")["unseen"], ["example"])
                self.assertEqual(get("pois?region=xysg")["points"], [])
                self.assertNotIn("points", state)
                self.assertEqual(state["route"], [[10, 20]])
                spans = f"http://127.0.0.1:{port}/api/route_spans?region=xysg&v={state['route_revision']}&k="
                with opener.open(spans + web.server.token) as response:
                    self.assertEqual(json.load(response), [])
                terrain = f"http://127.0.0.1:{port}/api/terrain?region=xysg&k="
                web.server.terrain_png = lambda region: b"layer"
                with opener.open(terrain + web.server.token) as response:
                    self.assertEqual(response.headers.get_content_type(), "image/png")
                    self.assertEqual(response.read(), b"layer")
                self.assertEqual(len(state["scans"]), 20)
                self.assertEqual(state["last_scan_t"], state["scans"][-1][2])
                self.assertEqual(state["special_kibo"], [{k: mark[k] for k in
                    ("id", "x", "y", "edge", "hits", "first", "last", "source", "radius")}], "没标过的不多带东西")
                def post(endpoint, data, expected, token=True):
                    target = f"http://127.0.0.1:{port}/api/{endpoint}"
                    if token:
                        target += "?k=" + web.server.token
                    req = Request(target, data=json.dumps(data).encode(),
                                  headers={"Content-Type": "application/json"})
                    try:
                        with opener.open(req, timeout=3) as response:
                            code = response.status
                    except HTTPError as exc:
                        code = exc.code
                    self.assertEqual(code, expected)

                action = {"action": "delete", "id": mark["id"]}
                post("kibo_mark", action, 403, False)
                post("kibo_mark", {"action": "delete"}, 400)
                post("done", action, 403)
                post("kibo_mark", action, 204)
                post("kibo_mark", action, 404)
                self.assertFalse(marks.marks())
                self.assertEqual(len(book.all()), 1)
                self.assertTrue(state["running"])
                self.assertEqual(state["target_index"], 0)
                for field in ("scan_radius_px", "last_scan_t", "scans", "special_kibo"):
                    self.assertIn(field, state)
                for request in (url + "wrong", Request(url + web.server.token, data=b"{}")):
                    with self.assertRaises(HTTPError) as exc:
                        opener.open(request, timeout=3)
                    self.assertEqual(exc.exception.code, 403)
                with patch("bsm.lan.is_local_ipv4", return_value=False):
                    with self.assertRaises(HTTPError) as exc:
                        opener.open(url + web.server.token, timeout=3)
                    self.assertEqual(exc.exception.code, 403)
            finally:
                web.stop()
