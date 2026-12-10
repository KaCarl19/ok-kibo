import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from src.kibo.camera_check import horizon
from src.kibo.visual_height import estimate
from src.tasks.KiboRouteTask import KiboRouteTask


class ScreenFlightTests(unittest.TestCase):
    def test_collects_diagnostic_even_if_pose_unconfirmed(self):
        import json
        task = SimpleNamespace(frame=np.zeros((180,320,3),np.uint8), _camera_leveled=False, _holding=True, _pressed=set())
        sample = SimpleNamespace(located=True, m_per_px=.305, mounted=True, region="fls", heading=20, x=100,y=100)
        with TemporaryDirectory() as folder, patch("src.tasks.KiboRouteTask.Path",return_value=Path(folder)), patch("src.tasks.KiboRouteTask.time.monotonic",side_effect=[100.,102.,121.,123.]):
            for x,leveled in [(100,False),(112,False),(120,True),(134,True)]:
                sample.x,task._camera_leveled=x,leveled
                KiboRouteTask._visual_height_tick(task,sample)
            self.assertEqual(len(list(Path(folder).glob("*.png"))),4)
            records=[json.loads(p.read_text()) for p in Path(folder).glob("*.json")]
            self.assertEqual(sorted(m["usable"] for m in records),[False,True])

    def test_pitch_with_static_foreground(self):
        rng=np.random.default_rng(21)
        tex=cv2.GaussianBlur(rng.integers(0,256,(1024,1024),np.uint8),(0,0),1)
        y,x=np.indices((180,320),np.float32)
        f=160.
        angle=np.arctan((89.5-59.5)/f)
        c,s=np.cos(angle),np.sin(angle)
        z=30/np.maximum(.01,s+c*(y-89.5)/f)
        forward=z*(c-s*(y-89.5)/f)
        side=z*(x-159.5)/f
        def render(pos):
            frame=cv2.remap(tex,(side*2).astype(np.float32),((forward+pos)*2).astype(np.float32),cv2.INTER_LINEAR,borderMode=cv2.BORDER_WRAP)
            frame[100:,100:215]=tex[:80,:115]
            return frame
        r=estimate(render(0),render(4),4,crop_fraction=1.)
        self.assertIsNotNone(r)
        self.assertLess(abs(r.meters/30-1),.15)

    def test_horizon_abstains_in_fog_and_dark(self):
        for value in (20,190):
            img=np.full((144,240,3),value,np.uint8)
            self.assertLess(horizon(img).confidence,.65)
        img[:50]=(230,180,100)
        img[50:]=(32,50,30)
        obs=horizon(img)
        self.assertGreater(obs.confidence,.65)
        self.assertAlmostEqual(obs.row,50/144,delta=.025)

    def test_forest_climbs_and_suspends_probe(self):
        from dataclasses import replace
        from src.kibo.route import FlightHeight, Navigator, Route, Waypoint
        from src.kibo.route_sim import SimWorld
        w=SimWorld()
        w.x,w.y,w.mounted=1608,5150,True
        f=FlightHeight(height=40)
        events=[]
        nav=Navigator(lambda:replace(w.state(),region="fls"), lambda _:None, w.forward,
                      self.fail,w.sleep,lambda:w.time,lambda _:None,flight=f,
                      climb=lambda t:w.press("space",t),descend=self.fail,
                      route_event=lambda name,*_:events.append(name))
        nav.probe_period=.1
        nav.walk(Route("树林","fls",[Waypoint(1608,5100)],arrive_m=8))
        self.assertNotIn("probe",events)
        self.assertGreater(f.height,40)

    def test_static_wall_enters_recovery_with_local_animation(self):
        from src.kibo.route import Navigator, Route, Waypoint
        from src.kibo.route_sim import SimWorld
        w=SimWorld(obstacle=lambda w: w.recoveries==0)
        calls=[]
        def image():
            f=np.full((36,64),60,np.uint8)
            f[5:12,17:21]=int(w.time*100)%255
            return f
        def recover():
            calls.append(w.time)
            w.recover()
        nav=Navigator(w.state,lambda _:None,w.forward,recover,w.sleep,lambda:w.time,
                      lambda _:None,tick=.5,on_frozen=self.fail)
        nav.forward_held=lambda:w.holding
        nav.frame=image
        nav.walk(Route("岩壁","模拟",[Waypoint(0,-18)],arrive_m=2))
        self.assertLessEqual(calls[0],9.)

    def test_level_is_absolute_without_horizon_nudges(self):
        from unittest.mock import Mock
        from src.kibo.camera_check import Horizon
        task=Mock()
        task.config={"视角放平(像素)":100}
        with patch("src.kibo.camera_check.horizon",return_value=Horizon(.16,.95)),patch("src.kibo.camera_check.yaw_offset",return_value=22):
            KiboRouteTask._level_camera(task)
        dy=[c.kwargs["dy"] for c in task._child.call.call_args_list]
        full=[120]*26+[-100]
        self.assertEqual(dy[:27],full)
        # 2026-12-10：绝对放平之后不再按地平线微调（误判会抬头导致一直爬升）。Claude
        self.assertEqual(dy[27:],[])
        self.assertTrue(task._camera_leveled)
        self.assertEqual(task._recorder.flight.call_count,1)

    def test_calibration_joins_run_timestamps_without_wall_archive(self):
        import json
        from tools import eval_visual_height as evaluation
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/"run"
            folder.mkdir()
            rows=[dict(t=8.,visual_height=30.,visual_confidence=.9),
                  dict(t=10.,calibration_event="probe"),dict(t=15.,calibration_event="landed")]
            (folder/"log.jsonl").write_text("\n".join(json.dumps(r) for r in rows),encoding="utf8")
            with patch.object(evaluation,"ROOT",root):
                _,pairs,_,_=evaluation.analyze(folder)
            self.assertEqual(pairs,[[10.,5.,30.]])
