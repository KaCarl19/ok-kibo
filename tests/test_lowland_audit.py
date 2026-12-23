import unittest

import numpy as np

from tools.spatial.audit_lowland import stable_reference, steady, corridor
from tools.spatial.coverage_delta import explain


class LowlandTests(unittest.TestCase):
    def test_local_reference_must_span_position_and_be_consistent(self):
        self.assertEqual(stable_reference([(0, 24), (10, 21), (20, 25)], 10), 24)
        for ref in ([(0, 24), (10, 21), (20, 45)], [(0, 12)]*3,
                    [(0, 24), (5, 24), (8, 25)], [(9, 24), (10, 24), (11, 24)]):
            self.assertIsNone(stable_reference(ref, 10))

    def test_stable_straight_motion_only(self):
        rows = [dict(t=i*.5, s=i*4, bearing=(359+i)%360, meters=42+i, pitch=.35)
                for i in range(3)]
        self.assertTrue(steady(rows, 25))
        self.assertFalse(steady(rows, 39))
        for update in (dict(t=3), dict(meters=28), dict(bearing=20), dict(pitch=.5), dict(s=0)):
            self.assertFalse(steady([rows[0],dict(rows[1], **update),rows[2]], 25))

    def test_terrain_is_checked_ahead(self):
        labels = np.ones((100, 100), np.int32)
        valid = labels.astype(bool)
        water, rock, levels = [np.zeros_like(labels) for _ in range(3)]
        def check():
            return corridor((160,160), 0., 1., labels, (valid, water, rock, levels))
        self.assertEqual(check(), "待人工复看")
        for layer in (water, rock, levels):
            layer[40, 54] = 1
            self.assertEqual(check(), "地形未排险")
            layer[40, 54] = 0
        labels[40, 54] = 0
        self.assertEqual(check(), "地形未排险")


class CoverageDeltaTests(unittest.TestCase):
    def test_nested_replay_and_status_change(self):
        before = [dict(id=i, x=x, y=0, status="ESTIMATED")
                  for i, x in enumerate([0, 90, 150, 500, 600])]
        after = [dict(r, status="UNSCANNED") for r in before]
        before[-1]["status"], after[-1]["status"] = "CARRIED", "SCANNED"
        rows = [dict(t=t, w=True, x=x, y=0, located_fix=True, replay_visual_height=h)
                for t,x,h in ((0,0,60),(1,0,60),(2,0,60),(3,150,None),(4,150,None),(5,150,None))]
        result = explain(before, after, [rows], 1.)
        self.assertEqual(result, dict(减少=4, 新增=1, 水平距离或持续时间不足=1,
                                      缺连续估高=1, 计入高度后不满足=1, 离线复算不一致=1))

    def test_cannot_stitch_segments_or_changed_targets(self):
        before = [dict(id=1, x=0, y=0, status="ESTIMATED")]
        after = [dict(before[0], status="UNSCANNED")]
        rows = [dict(t=t, w=True, x=0, y=0, located_fix=True, replay_visual_height=40)
                for t in (0,1,2,3)]
        self.assertEqual(explain(before, after, [rows[:2], rows[2:]], 1.)["水平距离或持续时间不足"], 1)
        with self.assertRaises(ValueError):
            explain(before, [dict(after[0], x=1)], [rows], 1.)
