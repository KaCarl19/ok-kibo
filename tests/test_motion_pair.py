import unittest
import numpy as np
from tools.spatial.motion_pair import displacement, background, rotation, landmarks, overlap, fit_view
from tools.spatial.audit_turn_series import sequences


class PairTests(unittest.TestCase):
    def test_gap_before_first_shot(self):
        def shot(t):
            return dict(op="shot",result=dict(t=t,ok=True,path="shot_test.png"))
        def recorded_pulse(t,x=100,y=0):
            return dict(op="mouse",params=dict(dx=x,dy=y),result=dict(t=t,ok=True))
        rows=[shot(1),shot(42),recorded_pulse(43),recorded_pulse(44),shot(45),
              recorded_pulse(46,200,1),shot(47),recorded_pulse(48,200),shot(49)]
        self.assertEqual([len(s) for s in sequences(rows,200,0,50)], [2,2])
        self.assertFalse(list(sequences(rows,-200,0,50)))
        self.assertFalse(list(sequences(rows,200,43,47)))

    def test_known_rotation_and_focal(self):
        pts = np.random.default_rng(61).uniform([100,110],[700,400],size=(100,2))
        t = np.deg2rad(15)
        R = np.array([[np.cos(t),0,-np.sin(t)],[0,1,0],[np.sin(t),0,np.cos(t)]])
        rays = np.column_stack((pts-[480,270],np.full(len(pts),470))) @ R
        dst = 470*rays[:,:2]/rays[:,2:]+[480,270]
        angle, med, p90 = rotation(pts,dst,470)
        self.assertAlmostEqual(angle,15,places=6)
        self.assertLess(p90,1e-6)
        self.assertGreater(rotation(pts,dst,700)[1],med+1)
        self.assertIsNone(fit_view([(pts,dst)]*10))
        estimate = fit_view([(pts,dst)]*5+[None]+[(pts,dst)]*5)
        self.assertEqual(estimate["qualified"],5)
        self.assertAlmostEqual(estimate["step_degrees"],15,delta=.1)
        self.assertAlmostEqual(estimate["fov"],np.degrees(2*np.arctan(480/470)),delta=.25)
        self.assertIsNone(fit_view([(pts,pts)]*11))

    def test_untextured_rejected(self):
        blank = landmarks(np.zeros((540,960),np.uint8))
        self.assertIsNone(overlap(blank, blank))

    def test_heading_wrap_and_invalid(self):
        a = dict(region="xysg", x=0,y=0,heading=356,ok=True)
        b = dict(a,heading=2,x=4)
        self.assertEqual(displacement(a,b),dict(metres=1.03,yaw=6))
        self.assertIsNone(displacement(a,dict(b,ok=False)))
        self.assertIsNone(displacement(a,dict(b,region="fls")))
        self.assertIsNone(displacement(a,dict(b,x=float("inf"))))
        self.assertIsNone(displacement(a,dict(b,heading=None))["yaw"])

    def test_pair(self):
        a = np.random.default_rng(61).integers(0,256,(360,640),dtype=np.uint8)
        for x,y in [(0,0),(4,-3),(-3,5)]:
            result = background(a,np.roll(a,(y,x),axis=(0,1)))
            self.assertAlmostEqual(result["dx"],x,delta=.25)
            self.assertAlmostEqual(result["dy"],y,delta=.25)
        a[:,320:] = 0
        self.assertIsNone(background(a,a))
        self.assertIsNone(background(a,None))
