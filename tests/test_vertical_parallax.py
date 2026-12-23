import unittest

import numpy as np

from tools.spatial.audit_vertical_parallax import classify, matches, pitch_profile, screen


class ParallaxTest(unittest.TestCase):
    def setUp(self):
        self.x = np.random.default_rng(32).uniform([100,100],[840,410],(470,2))

    def test_fixed_center_pitch_not_accepted(self):
        x = self.x
        rays = np.column_stack((x-[480,270], np.full(len(x),460.)))
        c,s = np.cos(.04),np.sin(.04)
        q = rays @ np.array([[1,0,0],[0,c,-s],[0,s,c]])
        y = 460*q[:,:2]/q[:,2:] + [480,270]
        self.assertEqual(screen(x,y), "单平面或转镜可解释")

    def test_translation_on_one_plane_is_ambiguous(self):
        self.assertEqual(screen(self.x,self.x+[0,5]),"单平面或转镜可解释")

    def test_fixed_center_pitch_cancels_in_angle_space(self):
        f = 480 / np.tan(np.radians(46))
        y = self.x.copy()
        y[:, 1] = 270 + f*np.tan(np.arctan((y[:, 1]-270)/f)+.006)
        np.testing.assert_allclose(pitch_profile(self.x, y)[92], [0., 0.], atol=1e-8)

    def test_lower_layer_moves_more_in_both_directions(self):
        for sign in (-1, 1):
            y = self.x.copy()
            y[:, 1] += sign * np.where(y[:, 1] > 270, 3., 1.)
            result = pitch_profile(self.x, y)
            self.assertEqual(set(result), {82, 92, 102})
            self.assertTrue(all(sign*d > 1 for pair in result.values() for d in pair))

    def test_one_sided_motion_is_not_averaged_and_bad_matches_are_rejected(self):
        y = self.x.copy()
        y[:, 1] += np.where((y[:, 0] < 360) & (y[:, 1] > 305), 2., 0.)
        left, right = pitch_profile(self.x, y)[92]
        self.assertGreater(left, 1.)
        self.assertEqual(right, 0.)
        self.assertIsNone(pitch_profile(self.x, self.x))
        self.assertIsNone(pitch_profile(self.x, self.x+[6., 1.]))
        mask = self.x[:, 0] < 360
        self.assertIsNone(pitch_profile(self.x[mask], y[mask]))
        y[1, 1] = np.nan
        self.assertIsNone(pitch_profile(self.x, y))

    def test_repeated_bilateral_depth_difference(self):
        y = self.x+[0,5.]
        y[:120,1] += 8.
        self.assertEqual(screen(self.x,y), "双侧视差候选")

    def test_one_sided_motion_and_bad_frames(self):
        y = self.x+[0,5.]
        y[self.x[:,0]<280,1] += 8.
        self.assertNotEqual(screen(self.x,y), "双侧视差候选")
        self.assertEqual(screen(self.x,self.x), "画面冻结")
        self.assertIsNone(matches(None,None))
        y[0,0]=np.nan
        self.assertEqual(screen(self.x,y), "地标不足")

    def test_both_post_frames_and_baselines_matter(self):
        flat,depth = "单平面或转镜可解释","双侧视差候选"
        for seq,reason in (((flat,flat,depth,flat),"后帧不一致"),
                           ((depth,flat,depth,depth),"静止对照不稳")):
            vals=iter(seq)
            self.assertEqual(classify("abcd",lambda a,b:next(vals)),reason)
