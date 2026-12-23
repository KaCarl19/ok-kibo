from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from tools.spatial.audit_forward_tap import assess, windows


def records():
    rows = []
    for i in range(12):
        t = i*.7
        if i == 3:
            rows.extend([dict(op="ocr", result=dict(ok=True, t=t-.45)),
                         dict(op="key", params=dict(key="w", duration=.25),
                              result=dict(ok=True, t=t-.1))])
        state = dict(ok=True, region="xysg", m_per_px=.3, heading=3.,
                     x=80. if i < 3 else 90., y=100., t=t)
        rows.extend([dict(op="state",result=state),
                     dict(op="shot",result=dict(ok=True, t=t+.1, path=f"shot_{i}.png"))])
    return rows


def batch():
    _, samples = next(windows(records(), Path.cwd()))
    return [(s,t,np.full((540,960),i,np.uint8)) for i,(s,t,_) in enumerate(samples)]


class ForwardTapTest(unittest.TestCase):
    def test_isolated_samples_only(self):
        for bad in ("mouse", "down", "release_all", "click", "key"):
            rows = records()
            rows.insert(13, dict(op=bad,result=dict(ok=True,t=3.25)))
            self.assertFalse(list(windows(rows,Path.cwd())))
        for key,value in (("ok",False), ("t",0), ("path","shot_0.png"),
                          ("path","../shot_4.png")):
            rows = records()
            rows[11]["result"][key] = value
            self.assertFalse(list(windows(rows,Path.cwd())))

    def test_no_input_motion_or_release_claim_from_frozen_frames(self):
        samples = batch()
        samples[-1] = (*samples[-1][:2], samples[-3][2].copy())
        self.assertIsNone(assess(samples))

    def test_round_only_after_motion_and_release_decisions(self):
        from tools.audit_basic_motion import METERS_PER_PIXEL
        scale = METERS_PER_PIXEL["xysg"]
        samples = batch()
        samples[3][0]["x"] = 80 + .997/scale
        samples[11][0]["x"] = 90 + .504/scale
        def flow(a, b):
            return dict(dx=0., dy=0., spread=3. if a[0, 0] == 2 and b[0, 0] in (3, 4) else 0.)
        with patch("tools.spatial.audit_forward_tap.preflight", return_value="候选背景"), \
             patch("tools.spatial.audit_forward_tap.background", side_effect=flow):
            result = assess(samples)
            self.assertFalse(result["forward"])
            self.assertFalse(result["settled"])

    def test_forward_and_settled_are_independent(self):
        def flow(a,b):
            step = int(a[0,0]) == 2 and int(b[0,0]) in (3,4)
            return dict(dx=0., dy=0., spread=3. if step else 0.)
        samples = batch()
        with patch("tools.spatial.audit_forward_tap.preflight",return_value="候选背景"), \
             patch("tools.spatial.audit_forward_tap.background",side_effect=flow):
            result = assess(samples)
            self.assertTrue(result["forward"] and result["settled"])
            samples[9][0]["x"] += 5
            self.assertFalse(assess(samples)["settled"])
            samples[3][0]["x"] = 80.
            self.assertFalse(assess(samples)["forward"])

    def test_one_sided_motion_is_not_expansion(self):
        def flow(a,b):
            dx = 2. if a[0,0] == 2 and b[0,0] in (3,4) else 0.
            return dict(dx=dx, dy=0., spread=2*dx)
        with patch("tools.spatial.audit_forward_tap.preflight",return_value="候选背景"), \
             patch("tools.spatial.audit_forward_tap.background",side_effect=flow):
            self.assertFalse(assess(batch())["forward"])
