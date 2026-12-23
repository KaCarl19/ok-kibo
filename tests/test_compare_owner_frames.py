import tempfile
import unittest
from pathlib import Path

import numpy as np

from tools.spatial.compare_owner_frames import detail, nearest, snapshot, judge


class CompareTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"sample.jpg"
        self.path.touch()
        self.r = dict(x=0,y=0,region="a",heading=359,scale=.5,path=self.path)

    def test_nearest_eligible(self):
        best = dict(self.r,x=6,heading=2)
        pool = [dict(self.r,region="b"),dict(self.r,heading=60),dict(self.r,x=12),best]
        self.assertEqual(nearest(self.r,pool),(3,3,best))

    def test_thresholds(self):
        pool = [dict(self.r,x=30,heading=29)]
        self.assertIsNotNone(nearest(self.r,pool))
        self.assertIsNone(nearest(self.r,pool,14))
        self.assertIsNone(nearest(self.r,pool,degrees=29))
        self.assertIsNone(nearest(dict(self.r,heading=None),pool))

    def test_missing(self):
        self.assertIsNone(nearest(self.r,[]))
        self.assertIsNone(nearest(self.r,[dict(self.r,path=self.path.with_suffix(".missing"))]))

    def test_partial_log(self):
        self.path.write_bytes(b'{"frame":0}\n{"t":"\xe4')
        self.assertEqual(snapshot(self.path),[{"frame":0}])
        self.path.write_bytes(b'{"frame":1}')
        self.assertEqual(snapshot(self.path),[{"frame":1}])

    def test_detail(self):
        x = np.indices((360,640))[1]
        def wave(period):
            return detail(128+60*np.sin(2*np.pi*x/period))
        self.assertAlmostEqual(wave(6)/wave(12),.5,delta=.06)
        self.assertIsNone(detail(x*0))
        self.assertEqual(judge({}, {}, None, 0),"无法判定")
