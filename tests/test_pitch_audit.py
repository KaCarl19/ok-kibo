import unittest
from unittest.mock import patch
import numpy as np

from tools.spatial import pitch_audit as pa


class PitchAuditTests(unittest.TestCase):
    def test_reset_and_boundaries(self):
        samples = [(t,t) for t in (-1,0,10,30,60,95,100,105)]
        groups = pa.buckets(samples,[0,100])
        self.assertEqual([s["n"] for s in groups.values()], [3,1,1,1])
        self.assertEqual(groups[0]["median"],100)

    def test_event_windows(self):
        s = pa.changes([(0,.2),(2,.4),(3,.9),(6,.1),(7,.6)], [3,20])
        self.assertEqual((s["events"],s["n"],s["median"]), (2,1,-.2))

    def test_no_cross_reset_drift(self):
        samples = [(0,.2),(61,.5),(100,.4),(164,.1)]
        self.assertEqual(pa.drift(samples,[0,100,150]),{"n":1,"min":.3,
                         "q1":.3,"median":.3,"q3":.3,"max":.3})

    def test_reject(self):
        for y,c in [(.05,.82),(.7,.8),(.4,.2),(None,0)]:
            self.assertIsNone(pa.skyline(pa.Horizon(y,c)))
        self.assertEqual(pa.skyline(pa.Horizon(.33,.5)),.33)

    def test_adjacent(self):
        seq = [dict(t=i*.1,m=i,sky=y) for i,y in enumerate([.19,.29,None,.4])]
        s = pa.owner_report(seq,.24,"sky")
        self.assertEqual(s["hits"],2)
        self.assertEqual(s["adjacentAbs"]["n"],1)
        self.assertEqual(s["deciles"][-1]["median"],.4)

    @patch.object(pa,"estimate")
    def test_motion_gate(self, estimate):
        a = dict(t=0,x=0,y=0,heading=359,scale=1,spans=[(.1,.3)])
        b = dict(a,t=.2,y=-2,heading=1)
        im = np.zeros((32,32),np.uint8)
        self.assertIsNone(pa.flow(a,b,im,im))
        estimate.assert_not_called()
        a["spans"] = []
        estimate.return_value.horizon = .32
        estimate.return_value.confidence = .6
        self.assertEqual(pa.flow(a,b,im,im),.32)

    @patch.object(pa,"measure")
    @patch.object(pa,"load",return_value=np.zeros((32,32,3),np.uint8))
    @patch.object(pa,"nearest")
    def test_pair_sign_and_confidence(self, nearest, load, measure):
        p = dict(x=5620,y=3790,region="xysg",t=1,missing=False,raw=.05,
                 flow=.4,sky=None,m=0)
        o = dict(p,flow=.25)
        p["x"] += 2
        nearest.return_value = (1,0,o)
        measure.side_effect = [dict(horizon=y,confidence=.6,source="邻帧") for y in (.4,.3)]
        report = pa.audit([dict(t=1)], [p], {"xysg":[o]})
        self.assertEqual(report["pairs"]["compare"]["median"],.1)
        self.assertEqual(report["pairs"]["flow"]["median"],.15)
        self.assertEqual(len(report["checks"]),1)
