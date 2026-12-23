import unittest

import numpy as np

from tools.spatial.audit_hover_scene import preflight


def scene():
    rng = np.random.default_rng(83)
    base = rng.integers(0, 256, (540, 960), dtype=np.uint8)
    samples = []
    for i in range(3):
        state = dict(t=i+1., ok=True, region="xysg", x=12., y=17.,
                     m_per_px=.3, heading=(359+i) % 360)
        image = base.copy()
        image[180:380:10, 128:832:7] = i * 40
        samples.append((state, i+1.2, image))
    return samples


class HoverSceneTest(unittest.TestCase):
    def test_textured_scene_across_north(self):
        self.assertIn("候选背景", preflight(scene()))

    def test_frozen_background_with_animated_hud_and_character(self):
        samples = scene()
        for i, (_, _, image) in enumerate(samples):
            image[176:392] = samples[0][2][176:392]
            image[:150] = image[:, 360:600].mean()+i
            image[:, 360:600] = i*30
        self.assertIn("刷新", preflight(samples))

    def test_loop_and_one_sided_refresh(self):
        for left in (0, 616):
            samples = scene()
            samples[2][2][:, left:] = samples[0][2][:, left:]
            self.assertIn("刷新", preflight(samples))

    def test_flat_right_with_brightness_changes(self):
        samples = scene()
        for i, (_, _, image) in enumerate(samples):
            image[:, 590:] = i*30
        self.assertIn("地标", preflight(samples))

    def test_static_texture_with_small_animated_strips(self):
        samples = scene()
        for i, (_, _, image) in enumerate(samples):
            image[:] = samples[0][2]
            image[185:195, 128:832] = 50*i
        self.assertIn("地标", preflight(samples))

    def test_stale_and_invalid_pose(self):
        for key, value in (("t", 1.1), ("ok", False), ("heading", 3), ("x", 30),
                           ("region", None), ("m_per_px", float("nan"))):
            samples = scene()
            samples[1][0][key] = value
            self.assertNotIn("候选", preflight(samples))

    def test_output_requires_three_full_frames(self):
        samples = scene()
        self.assertNotIn("候选", preflight(samples[:2]))
        state, t, image = samples[-1]
        samples[-1] = state, t, image[10:]
        self.assertIn("规格", preflight(samples))
