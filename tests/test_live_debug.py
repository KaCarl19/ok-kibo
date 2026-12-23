import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler

import cv2
import numpy as np

from src.kibo.live_web import LanServer
from src.kibo.live_debug import DebugImages, RouteDebug, Snapshot, SnapshotStore, metrics, scan_radius


class LiveDebugTests(unittest.TestCase):
    def test_route_publishes_observed_values_and_freezes_mutable_collections(self):
        raw = np.zeros((90,160,3),np.uint8)
        svc = NS(route_region="xysg",route_points=((10,20),(30,40)),target_index=1,
                 progress_text="第 1/2 段 · 点 2/2",climbing=False,worker=None)
        debug = RouteDebug(svc,[dict(region="xysg",x=12,y=23)])
        book = NS(targets={"a":(15,20)},scanned={"a"},estimate=NS(scanned={"a"}),segment_scanned={"a"})
        debug.observe("xysg",book,-1,False)
        debug.nav = NS(clock=lambda: 50,vmg=NS(eta=.2,nominal=8),
                       taboo=NS(radius_m=25,zones=[NS(xy=(22,23),expires=55),NS(xy=(0,0),expires=49)]))
        debug.sample = NS(located=True,x=10,y=20,heading=0,score=.8,m_per_px=1,region="xysg",mounted=True)
        debug.probing = True
        debug.flight_event({"detour":"选点","detour_xy":[33,44]})
        flight = NS(height=21,cruise_height=31,bound=NS(height=42,region="xysg"),awaiting_takeoff=False)
        task = NS(_flight=flight,_transfer_pending=False,_pressed=set(),executor=NS(_last_frame=raw,_last_frame_time=0))
        s = debug.snapshot(task)
        book.scanned.clear()
        debug.flight_event({"detour":"到达"})
        self.assertEqual((s.action,s.height,s.bound,s.trusted,s.zone),("下探",31,42,False,-1))
        self.assertEqual((s.eta,s.nominal,s.taboo,s.detour),(.2,8,(((22,23),25),),(33,44)))
        self.assertEqual((s.scanned,s.avoid,s.index),(frozenset("a"),((12,23),),1))
        self.assertIs(s.frame,raw)
        debug.probing = False
        debug.sample.located = False
        missing = debug.snapshot(task)
        self.assertEqual((missing.action, missing.bound, missing.xy, missing.detour),("定位中",None,None,None))

    def test_radius_and_segment_metrics(self):
        for h in (None, -1, 96, 110, float("nan")):
            self.assertEqual(scan_radius(h), 0)
        self.assertEqual(scan_radius(0), 96)
        self.assertAlmostEqual(scan_radius(48), (96**2-48**2)**.5)
        s = Snapshot(route=((0,0),(500,0)),scale=1,targets=(("a",(1,1)),("b",(250,10)),("c",(0,200))),
                     scanned=frozenset("ac"),estimated=frozenset("b"),segment_scanned=frozenset("a"))
        self.assertEqual(metrics(s)["coverage"], [1,2,2])
        self.assertEqual(metrics(s)["pass_confirmed"], 1)

    def test_publish_throttle_and_concurrent_clear(self):
        now = [0.]
        store = SnapshotStore(lambda: now[0])
        a = Snapshot(action="下探")
        build = Mock(return_value=a)
        with store.lock:
            store.publish(build)
        build.assert_not_called()
        store.publish(build)
        now[0] = .499
        store.publish(build)
        build.assert_called_once()
        self.assertIs(store.read(), a)
        entered, finish = Event(), Event()
        def slow():
            entered.set()
            finish.wait(3)
            return Snapshot(action="旧录像")
        now[0] = .5
        writer = Thread(target=lambda: store.publish(slow))
        writer.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertIs(store.read(), a)
            store.clear()
            self.assertIsNone(store.read())
            store.publish(lambda: a)
        finally:
            finish.set()
            writer.join(2)
        self.assertFalse(writer.is_alive())
        self.assertIs(store.read(), a)

    def test_slow_jpeg_never_blocks_route_and_is_lazy(self):
        now = [0.]
        store = SnapshotStore(lambda: now[0])
        images = DebugImages(store, {}.get, lambda: now[0])
        raw = np.zeros((120,240,4), np.uint8)
        snap = Snapshot(frame=raw,xy=(30,40),scale=1,action="脱困")
        entered, finish = Event(), Event()
        real_encoder = cv2.imencode
        def encode(*args):
            entered.set()
            finish.wait(3)
            return real_encoder(*args)
        result = []
        with patch("src.kibo.live_debug.cv2.imencode", side_effect=encode) as encoder:
            store.publish(lambda: snap)
            encoder.assert_not_called()
            reader = Thread(target=lambda: result.append(images.get("frame")))
            reader.start()
            try:
                self.assertTrue(entered.wait(2))
                now[0] = .5
                store.publish(lambda: Snapshot(action="巡航",frame=raw))
                self.assertEqual(store.read().action, "巡航")
            finally:
                finish.set()
                reader.join(2)
            decoded = cv2.imdecode(np.frombuffer(result[0],np.uint8),cv2.IMREAD_COLOR)
            self.assertEqual(decoded.shape[:2], (480,960))
            self.assertFalse(raw.any())
            self.assertEqual(encoder.call_args.args[2], [cv2.IMWRITE_JPEG_QUALITY,70])
        now[0] = 1
        store.publish(lambda: snap)
        with patch("src.kibo.live_debug.mini_map",return_value=raw[:,:,:3]) as render:
            images.get("map")
            now[0] = 1.5
            store.publish(lambda: Snapshot(xy=(40,50), scale=1))
            images.get("map")
            self.assertEqual(render.call_count, 1)
            now[0] = 2
            images.get("map")
            self.assertEqual(render.call_count, 2)
            store.clear()
            self.assertIsNone(images.get("map"))

    def test_authenticated_idle_and_active_responses(self):
        with TemporaryDirectory() as temp:
            server = LanServer(token_path=Path(temp)/"token.json")
            store = SnapshotStore()
            server.debug_state = lambda: metrics(store.read())
            server.debug_image = DebugImages(store,{}.get).get
            server.read_only = True
            base = f"http://127.0.0.1:{server.start(0,'127.0.0.1')}"
            opener = build_opener(ProxyHandler({}))
            def get(path):
                return opener.open(base+path+"?k="+server.token,timeout=3)
            try:
                for path in ("/recognition","/api/debug/state","/api/debug/frame.jpg","/api/debug/map.jpg"):
                    with self.assertRaises(HTTPError) as exc:
                        opener.open(base+path,timeout=3)
                    self.assertEqual(exc.exception.code,403)
                with get("/recognition") as r:
                    self.assertIn("当前没有在跑图",r.read().decode())
                    self.assertIn("HttpOnly",r.headers["Set-Cookie"])
                with get("/api/debug/state") as r:
                    self.assertEqual(json.load(r),{"running":False})
                for path in ("/api/debug/frame.jpg","/api/debug/map.jpg"):
                    with get(path) as r:
                        self.assertEqual(r.status,204)
                store.publish(lambda: Snapshot(frame=np.zeros((60,120,3),np.uint8), xy=(20,30), scale=1))
                for path in ("/api/debug/frame.jpg","/api/debug/map.jpg"):
                    with get(path) as r:
                        self.assertEqual(r.headers.get_content_type(),"image/jpeg")
                        self.assertTrue(r.read().startswith(b"\xff\xd8"))
                store.clear()
                with get("/api/debug/frame.jpg") as r:
                    self.assertEqual(r.status,204)
            finally:
                server.stop()
