"""往返短线观察只验证相对位置。无游戏或用户数据。"""
from dataclasses import replace
from types import SimpleNamespace as NS
import math
import unittest

from src.kibo import susu
from src.kibo.patrol import PROJECTIONS, Route
from src.kibo.patrol_mesh.apc_entry import Capture, PreviewTrack, current_fix
from src.kibo.patrol_mesh.apc_flight import Hold


def sample(region="xysg", key="sample-preview"):
    scale = PROJECTIONS[region][2] / 8192
    start, turn = (4096., 4096.), (4096.+4.845/scale, 4096.)
    route = Route(key, "测试", region, (start, turn, start))
    point = susu.SusuPoint("site", "公开群落", "kiboHabitat", "500304", None, region, 4156., 4112., None)
    return route, point


def frame(x, y=0., *, region="xysg", t=10.):
    scale = PROJECTIONS[region][2] / 8192
    return Capture(5, t+.05, t, region, (4096.+x/scale, 4096.+y/scale), scale, True, False)


class TrackTests(unittest.TestCase):
    def setUp(self):
        self.track = PreviewTrack(*sample())
        self.t = 10.

    def feed(self, *positions, region="xysg"):
        for x in positions:
            fix = frame(x, region=region, t=self.t)
            result = self.track.observe(fix,5,self.t+.1,self.t+100)
            self.t += .2
        return result

    def test_both_regions_and_origins(self):
        for region in ("xysg","fls"):
            for key in ("sample-preview","field-preview"):
                self.track = PreviewTrack(*sample(region,key))
                walk = lambda *xs: self.feed(*xs,region=region)
                self.assertEqual(walk(.1,.3,.5), self.track.labels[1])
                self.assertEqual(walk(1.2,1.9,2.5,3.,4.,4.3,4.8),self.track.labels[2])
                self.assertEqual(walk(3.7,3.,2.,1.,.2,0.), self.track.labels[3])
                self.assertIn("未核实扫描",walk(.4))
                self.assertFalse(any(hasattr(self.track, field) for field in
                                     ("execute","dispatch","verified","grounded","scanned","confirmed")))

    def test_no_tick_can_be_a_new_sample(self):
        for i in range(5):
            self.track.observe(frame(.1),5,10.1+i*.1,110.+i*.1)
        self.assertEqual(self.track.stage,0)
        self.assertEqual(len(self.track._dwell),1)
        self.assertFalse(self.track.observe(frame(.2),5,10.6,110.5))
        self.assertIsNone(self.track.last)

    def test_too_short_or_far_dwell(self):
        for i in range(3):
            self.track.observe(frame(0., t=10.+.1*i),5,10.1+.1*i,110.+.1*i)
        self.assertEqual(self.track.stage,0)
        self.track.clear()
        self.feed(-1.1,.2,1.1)
        self.assertEqual(self.track.stage,0)

    def test_not_spliced(self):
        self.feed(0.,0.,0.,1.,1.4,3.5,4.,4.5)
        self.assertLess(self.track.stage,2)
        self.feed(2.7,4.,4.4,4.6)
        self.assertEqual(self.track.stage,2)
        self.feed(.1,.1,.1)
        self.assertLess(self.track.stage,2)

    def test_jumps_and_time_anomalies_reset(self):
        for change in (dict(generation=6),dict(mounted=True),dict(mounted=None),
                       dict(mounted=0),dict(frame=float("inf")),dict(received=None),
                       dict(region="fls"),dict(xy=(4106.,4096.)),dict(xy=[4096.,4096.]),
                       dict(valid=1),dict(valid=False),dict(xy=(True,4096.)),dict(scale=.0305)):
            with self.subTest(change=change):
                self.setUp()
                self.feed(0.,0.,0.)
                self.assertEqual(self.track.stage,1)
                self.assertEqual(self.track.observe(replace(frame(0.,t=self.t),**change),5,self.t+.1,self.t+100),"")
                self.assertEqual(self.track.stage,0)
                self.assertIsNone(self.track.last)

    def test_boundaries_and_no_carry(self):
        fix = frame(0.)
        exact = replace(fix,received=10.15)
        self.assertTrue(current_fix(exact,"xysg",5,10.65))
        self.assertFalse(current_fix(exact,"xysg",5,math.nextafter(10.65, math.inf)))
        self.assertFalse(current_fix(replace(exact,received=math.nextafter(10.15, math.inf)),"xysg",5,10.5))
        self.assertFalse(current_fix(None,"xysg",5,10.5))
        for skew in (-1.,.101,.66,float("nan")):
            self.setUp()
            self.feed(0.,.2,.4)
            self.assertFalse(self.track.observe(frame(.5,t=self.t),5,self.t+.1,self.t+100+skew))
            self.assertEqual(self.track.stage,0)
        self.feed(0.,0.,0.)
        self.t+=.7
        self.assertEqual(self.feed(0.),"")
        self.assertEqual(self.track.stage,0)

    def test_leaving_corridor_and_backtracking(self):
        self.feed(0.,0.,.1,1.,1.9,1.7,1.4)
        self.assertFalse(self.track._middle)
        self.assertEqual(self.track.observe(frame(1.,1.52,t=self.t),5,self.t+.1,self.t+100),"定位在短线外")
        self.assertIsNone(self.track.last)
        self.assertEqual(self.track.stage,0)

    def test_invalid_target_and_mutated_points(self):
        route,point=sample()
        self.assertTrue(self.track.matches(route,point))
        self.assertFalse(self.track.matches(route,replace(point,sid="other")))
        self.assertFalse(self.track.matches(replace(route,key="field-preview"),point))
        for bad in (replace(route,key="standard"),replace(route,region="fls"),
                    replace(route,points=(route.points[0], (4096.,4097.),route.points[0])),
                    replace(route,points=route.points[:2])):
            with self.assertRaises(Hold):
                PreviewTrack(bad,point)
