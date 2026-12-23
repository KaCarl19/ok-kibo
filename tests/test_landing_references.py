import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cv2
import numpy as np

from tools.spatial.landing_references import (
    Reference, groups, history, nearby_images, neighbours, terrain_reason,
)


def rows():
    return [dict(t=i*.55, x=100, y=100, region="xysg", ground_bound=True,
                 ground_start=i == 0) for i in range(4)]


class LandingReferencesTest(unittest.TestCase):
    def test_requires_complete_unbroken_ground_observation(self):
        self.assertEqual(len(list(groups(rows(), "a", "xysg"))), 1)
        for changes in (dict(region="fls"),dict(t=.1),dict(t=3),dict(x=125),
                        dict(y=float("nan")),dict(ground_start=True),dict(ground_bound=False)):
            batch = rows()
            batch[2].update(changes)
            self.assertEqual(list(groups(batch, "a","xysg")), [])
        self.assertEqual(list(groups(rows()[:2]+[dict(probe_result="下探已触地")]+rows()[2:],
                                     "a", "xysg")), [])

    def test_same_run_copies_count_once_and_nearby_image_must_decode(self):
        with TemporaryDirectory() as temp:
            roots = [Path(temp)/name for name in ("one","two")]
            for root in roots:
                target = root/"run"
                (target/"frames").mkdir(parents=True)
                frames = [dict(t=t,x=100,y=100,located=True,frame=n,region=r)
                          for n,t,r in [(0,1.7,"xysg"),(1,10,"xysg"),(2,2,"fls")]]
                (target/"log.jsonl").write_text("\n".join(map(json.dumps,rows()+frames)),encoding="utf8")
            kept = list(history(roots,"xysg"))
            self.assertEqual(len(kept),1)
            folder = roots[0]/"run"/"frames"
            _, buf = cv2.imencode(".jpg", np.indices((60,80))[0].astype(np.uint8)*4)
            (folder/"000000.jpg").write_bytes(b"bad")
            for i in (1,2):
                (folder/f"{i:06d}.jpg").write_bytes(buf.tobytes())
            self.assertFalse(list(nearby_images(kept,roots)))
            (folder/"000000.jpg").write_bytes(buf.tobytes())
            self.assertEqual(list(nearby_images(kept,roots)), kept)

    def test_distinct_runs_same_map_and_direct_neighbours_only(self):
        def ref(name,x,region="xysg"):
            return Reference(name,region,(x,0),0.,1.6)
        anchor = ref("a",0)
        others = [ref("a",1),ref("b",1),ref("b",2),ref("c",0,"fls"),ref("d",50)]
        self.assertEqual(neighbours(anchor,others), {"b"})

    def test_map_checks_reject_unknown_and_incomplete_layers(self):
        valid = np.ones((31,31),bool)
        water = np.zeros_like(valid)
        obstacle = np.zeros_like(valid)
        levels = np.ones(valid.shape,np.uint8)
        def result(x=60):
            return terrain_reason((x,60),1.,valid,water,obstacle,levels)
        self.assertEqual(result(), "待现场核对")
        self.assertEqual(result(0), "边界")
        for layer,index,value,reason in [(valid,6,False,"缺图"),(water,6,True,"邻近疑似水域"),
                                         (obstacle,13,True,"障碍"),(levels,14,255,"未知层"),
                                         (levels,14,2,"层级变化")]:
            orig = layer[15,index]
            layer[15,index] = value
            self.assertEqual(result(), reason)
            layer[15,index] = orig
        self.assertEqual(terrain_reason((60,60),1.,valid,water,None,levels),"缺网格")
