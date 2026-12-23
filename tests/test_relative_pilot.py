import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from tools.spatial.relative_pilot import intrinsics, rebuild, triplets, write_view


class RelativePilotTest(unittest.TestCase):
    def test_view_only_receives_relative_data(self):
        sample = dict(map_anchor=[12345,67890], xyz=[[.5,.3,3]], median_px=[.1,.2])
        data = dict(regions=dict(xysg=dict(counts={"a":1},patches=[sample]),
                                 fls=dict(counts={},patches=[])))
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"view.html"
            write_view(data,path)
            html = path.read_text(encoding="utf8")
        self.assertNotIn("map_anchor",html)
        self.assertNotIn("12345",html)
        self.assertNotIn("__PILOT_DATA__",html)
        self.assertIn("0.5, 0.3, 3.0",html)

    def scene(self, planar=False):
        xyz = np.random.default_rng(10).uniform([-4,-2,5],[4,2,18],(240,3))
        if planar:
            xyz[:,2] = 12

        def view(x):
            q = (xyz-[x,0,0]) @ intrinsics(87).T
            return q[:,:2]/q[:,2:]

        return view(0),view(1),view(2)

    def test_perspective_scene(self):
        status,data = rebuild(self.scene())
        self.assertEqual(status,"局部候选")
        self.assertGreater(len(data["xyz"]),150)
        self.assertTrue(all(x[2]>0 for x in data["xyz"]))
        self.assertLess(max(data["median_px"]),1.)

    def test_flat_and_pure_rotation(self):
        self.assertIsNone(rebuild(self.scene(True))[1])
        a,b,c = self.scene()
        rot = np.array([[.98,-.2],[.2,.98]])
        self.assertIsNone(rebuild((a,a@rot,c))[1])

    def test_scrambled_third_and_missing_points(self):
        a,b,c = self.scene()
        self.assertIsNone(rebuild((a,b,c[::-1]))[1])
        self.assertIsNone(rebuild(None)[1])
        self.assertIsNone(rebuild((a[:20],b[:20],c[:20]))[1])
        a[0,1] = np.nan
        self.assertIsNone(rebuild((a,b,c))[1])

    def track(self):
        seq = []
        for i in range(6):
            seq.append(dict(t=i*.25, x=i*5.,y=0., scale=1.,flags=dict(mounted=True),
                            heading=0,region="fls",seq=seq,i=i,sample_index=i,spans=[]))
        return seq

    def test_no_shared_frames(self):
        seq = self.track()
        groups = list(triplets(seq))
        self.assertEqual([[v["i"] for v in g] for g in groups],[[0,1,2],[3,4,5]])

    def test_interrupted_sequence(self):
        for edit in (dict(sample_index=22),dict(region="xysg"),dict(t=2.),
                     dict(flags=dict(mounted=True,landed=True)),dict(heading=45)):
            seq = self.track()[:3]
            seq[-1].update(edit)
            self.assertEqual(list(triplets(seq[:1])),[])
        seq = self.track()
        seq[0]["spans"]=[(.1,.2)]
        self.assertEqual(list(triplets(seq[:1])),[])
