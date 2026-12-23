import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from tools.spatial.audit_stall_evidence import audit, evidence, stall_contexts


def frames():
    return [dict(frame=i, t=i+1., region="xysg", heading=(359+i) % 360,
                 mounted=True, located=True, x=100., y=100.-i*18) for i in range(3)]


def controls():
    return [dict(t=i/2, region="xysg", w=True, space=False, ctrl=False,
                 located_fix=True, x=100., y=118.-i*9) for i in range(9)]


class StallContextTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(r, type="flight", y=10, position_present=True, height_integral=32)
                     for r in controls()]
        self.stop = self.rows[-1]
        self.press = dict(t=4., event="回放：速度为 0，重按前进（按定位停滞推断）")
        self.notice = dict(t=4.4, event="回放：顶住不动，往上抬升 2 秒再继续（第 1 次）")
        self.key = dict(self.stop, t=4.5, space=True)
        self.seq = [self.press, self.notice, self.key]
        self.next = dict(self.stop, t=6.75, x=110.)

    def report(self, extra):
        result, = stall_contexts(self.rows+extra, "xysg", lambda n: None)
        return result

    def test_command_copy_does_not_supply_position(self):
        w = self.report(self.seq)
        self.assertEqual((w["seconds"], w["samples"], w["after"]), (4., 9, {"fixes": 0}))
        self.assertIsNone(w["target"])

    def test_no_lift_from_unpaired_event_or_different_state(self):
        for seq in (self.seq[1:], self.seq[:2], self.seq[::-1],
                    [self.press, self.notice, dict(self.key, height_integral=35)],
                    [self.press, dict(t=4.2, level_down_px=120), self.notice, self.key]):
            self.assertIsNone(self.report([*seq, self.next])["after"])

    def test_still_after_action_is_not_displacement(self):
        result = self.report(self.seq + [dict(self.next, x=100.), dict(self.stop, t=7.2)])
        self.assertEqual(result["after"], dict(fixes=2, first_s=2.75, distances_m=(0., 0.)))

    def test_dont_skip_bad_or_remote_fix(self):
        for bad in (dict(located_fix=False), dict(region="fls"), dict(x=5000.), dict(y=None),
                    dict(space=True), dict(ctrl=True), dict(position_present=False)):
            invalid = dict(self.next, **bad)
            after = self.report(self.seq+[invalid, dict(self.next,t=7.1)])["after"]
            self.assertEqual(after["fixes"], 0)

    def test_post_window_ends_at_gap_or_intervention(self):
        for end in (dict(self.next,t=8.5), dict(t=7., level_down_px=120),
                    dict(t=7., event="准备侧绕"), dict(self.next,t=9.1)):
            after = self.report(self.seq+[self.next, end, dict(self.next,t=8.6)])["after"]
            self.assertEqual(after["fixes"], 1)

    def test_target_needs_consistent_frames(self):
        window = [dict(r, target=32) for r in frames()]
        self.rows = sorted(self.rows + window, key=lambda r: r["t"])
        result = self.report(self.seq + [self.next, dict(self.next,t=7.2,x=112.)])
        self.assertEqual((result["target"], result["tracked"], result["after"]["fixes"]), (33,0,2))
        self.assertEqual(result["view"], "图像不可用")
        window[-1]["target"] = 33
        self.assertIsNone(self.report(self.seq)["target"])


class StallEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        texture = np.random.default_rng(2026).integers(0, 256, (1024, 1024), dtype=np.uint8)
        texture = cv2.GaussianBlur(texture, (0, 0), 1.)
        y, x = np.indices((360, 640), dtype=np.float32)
        depth = 320*20/np.maximum(y-179.5, 1)
        cls.images = [cv2.remap(texture, (x-319.5)*depth/32, (depth+i)*10,
                                cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP) for i in range(3)]

    def test_ground_expands_across_north(self):
        self.assertEqual(evidence(frames(), self.images.__getitem__), "连续向外扩张")

    def test_missing_frozen_loop_and_center_animation(self):
        self.assertEqual(evidence(frames(), lambda i: None), "图像不可用")
        loop = [self.images[0], self.images[1], self.images[0]]
        self.assertEqual(evidence(frames(), loop.__getitem__), "双侧刷新不足")
        center = [self.images[0].copy() for _ in range(3)]
        for i, image in enumerate(center):
            image[:, 240:400] = 50*i
        self.assertEqual(evidence(frames(), center.__getitem__), "双侧刷新不足")

    def test_intermediate_frame_required(self):
        for change in (dict(t=1.), dict(frame=3), dict(heading=None), dict(heading=9),
                       dict(region="fls"), dict(mounted=False), dict(landed=True)):
            samples = frames()
            samples[1].update(change)
            self.assertNotEqual(evidence(samples, self.images.__getitem__), "连续向外扩张")

    def test_no_cherry_picking_good_pair_or_pitch(self):
        for second, expected in ((None, "仅部分帧对扩张"), (.45, "地平线变化")):
            fits = [SimpleNamespace(confidence=.8, horizon=h) if h else None for h in (.3, second)]
            with patch("tools.spatial.audit_stall_evidence.estimate", side_effect=fits):
                self.assertEqual(evidence(frames(), self.images.__getitem__), expected)

    def test_disjoint_controls_and_stationary_coordinates(self):
        data = controls()
        rows = sorted(data+frames(), key=lambda r: r["t"])
        still, moving = audit(rows, "xysg", self.images.__getitem__)
        self.assertFalse(still)
        self.assertEqual(moving, {"连续向外扩张": 1})
        data[4]["ctrl"] = True
        self.assertFalse(any(audit(rows, "xysg", self.images.__getitem__)))
        data[4]["ctrl"] = False
        for item in rows:
            item["y"] = 100.
        still, moving = audit(rows, "xysg", self.images.__getitem__)
        self.assertEqual(still, {"连续向外扩张": 1})
        self.assertFalse(moving)
