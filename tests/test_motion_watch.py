import unittest
import numpy as np
from tools.motion_watch import classify, diff, audit


class MotionWatchTests(unittest.TestCase):
    def setUp(self):
        self.frames = [dict(heading=h, region="xysg", x=20, y=100-i*40, t=i,
                            frame=i, located=True, mounted=True, seg="s")
                       for i,h in enumerate([359,0,1])]

    def test_heading_and_time(self):
        f = self.frames
        self.assertEqual(classify(f, 20, .3), "方向一致")
        self.assertEqual(classify(f, 20, None), "无有效画面")
        self.assertEqual(classify(f, 20, .05), "变化不足")
        for p in f:
            p["heading"] = 180
        self.assertEqual(classify(f, 20, .3), "方向不符")
        f[1]["heading"] = 150
        self.assertEqual(classify(f, 20, .3), "转向中")
        f[1]["heading"] = None
        self.assertEqual(classify(f, 20, .3), "朝向缺失")
        f[1].update(heading=180, x=2000)
        self.assertEqual(classify(f, 20, .3), "定位跳变")

    def test_no_fix_motion_despite_picture_change(self):
        self.assertEqual(classify(self.frames, .5, .35), "定位近静画面在变")
        self.assertEqual(classify(self.frames, .5, .05), "定位近静其余")

    def test_sides_only(self):
        rng = np.random.default_rng(1)
        a = rng.integers(0,256,size=(360,640),dtype=np.uint8)
        b = a.copy()
        b[:,:400] = 255-a[:,:400]
        self.assertEqual(diff(a,b), 0)
        self.assertGreater(diff(a,255-a), .8)
        self.assertIsNone(diff(a,np.zeros_like(a)))
        self.assertIsNone(diff(a,None))

    def test_interrupted_command_windows(self):
        rows = []
        for frame in self.frames:
            rows.extend([dict(type="flight", region="xysg", located_fix=True,
                              t=frame["t"], w=True, space=False, ctrl=False),frame])
        observed = []
        audit(rows, lambda w,frames,m: observed.append((w,len(frames),m)))
        self.assertEqual(len(observed),1)
        self.assertEqual(observed[0][:2],(True,3))
        for key in ["camera_dy","cruise_descent_held"]:
            self.assertFalse(audit(rows[:3]+[{key:1}]+rows[3:])["前进窗"])
