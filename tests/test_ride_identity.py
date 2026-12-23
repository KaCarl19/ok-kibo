"""完全合成的离线坐骑图案核对。不访问本机相册、存档或游戏。"""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from tools import check_ride_identity as rid


class RideIdentityTests(unittest.TestCase):
    def setUp(self):
        self.source = rid.Source(3, 4, 7, "xysg", "test")
        self.rng = np.random.default_rng(3337)
        self.icons = self.rng.integers(0, 230, (4, 32, 32, 3), dtype=np.uint8)

    def image(self):
        frame = np.zeros((720, 1280, 3), np.uint8)
        frame[255:300, 110:180] = self.rng.integers(0, 200, (45, 70, 3), dtype=np.uint8)
        return frame

    def wheel(self, stamp, *, left=True, close=False, swap=False, faded=False, thin=False):
        image = self.image()
        x = 498 if left else 675
        if not faded:
            image[101:121, x:x+107] = 252
        for i, (cx, cy) in enumerate(((640, 194), (798, 346))):
            index = 0 if close else 1-i if swap else i
            icon = cv2.resize(self.icons[index], (34, 34), interpolation=cv2.INTER_NEAREST)
            image[cy-17:cy+17, cx-17:cx+17] = icon
            cv2.circle(image, (cx+38, cy-25), 5, (0, 145, 255), 1 if thin else 2)
        return rid.Frame(self.source, stamp, image)

    def world(self, stamp, kind=0, foot=False, with_wheel=False):
        image = self.wheel(stamp, faded=True).image if with_wheel else self.image()
        image[200:232, 100:132] = self.icons[kind]
        for center, width in ((1100, 7 if foot else 26), (1157, 6 if foot else 21)):
            image[695:699, center-width//2:center-width//2+width] = 255
        image[380:385, 1000:1005] = 210 if foot else 90
        return rid.Frame(self.source, stamp, image)

    def review(self, frames, **edits):
        controls = dict(target=self.world(1.), foot=self.world(2., 2, True), other=self.world(3., 1),
                        roi=(100, 200, 32), recognize=lambda frame:
                        "骑乘轮盘" if frame[34, 44, 0] == 210 else "退出骑乘")
        return rid.world_review(frames, self.source, **{**controls, **edits})

    def test_real_ok_bidirectional_and_brightness_veto(self):
        matcher = rid.Matcher()
        icon = self.icons[0]
        self.assertTrue(matcher.same(icon, np.roll(icon, (2, -3), (0, 1))))
        self.assertTrue(matcher.distinct(icon, self.icons[1]))
        self.assertFalse(matcher.same(icon, icon//2))
        for bad in (icon[1:], np.zeros_like(icon), icon.astype(float), None):
            with self.assertRaises(rid.Hold):
                matcher.same(icon, bad)

    def test_failed_match_is_never_a_negative_control(self):
        matcher = rid.Matcher()
        for result in ([], [SimpleNamespace(x=20, y=2, confidence=1.)],
                       [SimpleNamespace(x=1, y=1, confidence=float("nan"))]):
            with patch.object(matcher.features, "find_one_feature", return_value=result) as api:
                with self.assertRaises(rid.Hold):
                    matcher.distinct(*self.icons[:2])
                self.assertIs(api.call_args.kwargs["screenshot"], False)

    def test_subpixel_alignment_does_not_erase_different_detail(self):
        matcher = rid.Matcher(wheel=True)
        icon = cv2.GaussianBlur(self.icons[0], (3, 3), .7)
        shifted = cv2.warpAffine(icon, np.float32([[1, 0, 1.25], [0, 1, -1.25]]), (32, 32))
        self.assertTrue(matcher.same(icon, shifted))
        self.assertTrue(matcher.distinct(icon, self.icons[1]))
        changed = icon.copy()
        changed[12:16, 12:16] = 255-changed[12:16, 12:16]
        self.assertFalse(matcher.same(icon, changed))
        self.assertFalse(matcher.same(icon, icon//2))

    def test_badge_must_remain_visible_at_both_scales(self):
        fragile = self.wheel(1., thin=True).image
        self.assertEqual(len(rid.mounts.live_slots(fragile)[1]), 2)
        with self.assertRaisesRegex(rid.Hold, "缩放"):
            rid.wheel_report(fragile)

    def test_ambiguous_wheel_confirmation_is_bounded_and_bidirectional(self):
        matcher = rid.Matcher(wheel=True)
        a, b = self.icons[:2]
        with patch.object(rid.Matcher, "distance", side_effect=(.03, .02, .01, .04)) as distance:
            self.assertFalse(matcher.same(a, b))
            self.assertEqual(distance.call_count, 4)
        with patch.object(rid.Matcher, "distance", side_effect=(.10, .02)) as distance:
            self.assertFalse(matcher.same(a, b))
            self.assertEqual(distance.call_count, 2)

    def test_wheel_stability_and_ambiguity(self):
        rows = [self.wheel(t) for t in (1., 1.2, 1.4)]
        report = rid.wheel_report(rows[0].image)
        self.assertEqual(report["separated"], 2)
        self.assertEqual(rid.wheel_report(self.wheel(1., close=True).image)["ambiguous"], 2)
        checked = rid.wheel_review(rows, self.source, "上")
        self.assertTrue(checked["consistent"])
        for key in ("identified", "executable", "grounded"):
            self.assertFalse(report[key] or checked[key])
        for edits in (dict(left=False), dict(close=True), dict(swap=True), dict(faded=True)):
            with self.assertRaises(rid.Hold):
                rid.wheel_review([rows[0], self.wheel(1.2, **edits), rows[2]], self.source, "上")

    def test_world_independent_controls_and_still_ambiguous_ground(self):
        frames = [self.world(t) for t in (10., 10.5, 11.)]
        checked = self.review(frames)
        self.assertTrue(checked["consistent"])
        self.assertFalse(checked["grounded"] or checked["identified"] or checked["executable"])
        for changes in (dict(target=frames[0]), dict(foot=self.world(3., 0, True)), dict(other=self.world(2., 0)),
                        dict(roi=(-1, 20, 32)), dict(roi=(30, 20, 240)), dict(recognize=lambda _: "")):
            with self.assertRaises(rid.Hold):
                self.review(frames, **changes)

    def test_world_rejects_wheel_fade_switch_or_dismount(self):
        for center in (self.wheel(10.5), self.world(10.5, with_wheel=True),
                       self.world(10.5, 1), self.world(10.5, foot=True)):
            with self.assertRaises(rid.Hold):
                self.review([self.world(10.), center, self.world(11.)])

    def test_clock_repeat_source_and_dimensions(self):
        a, b, c = [self.world(t) for t in (10., 10.5, 11.)]
        changed = [replace(b, source=replace(self.source, **edit)) for edit in
                   (dict(region="fls"), dict(version="other"), dict(generation=2), dict(session=True), dict(hwnd=2))]
        for middle in changed + [replace(b, image=a.image), replace(b, stamp=10.),
                                replace(b, stamp=10.01), replace(b, stamp=float("nan")),
                                replace(b, image=b.image[:-1])]:
            with self.assertRaises(rid.Hold):
                self.review([a, middle, c])
        with self.assertRaises(rid.Hold):
            self.review([a, b, replace(c, stamp=10.8)])

    def test_proof_does_not_log_images(self):
        frame = self.world(10.)
        self.assertNotIn("array", repr(frame))
        self.assertNotIn("session", repr(frame))


if __name__ == "__main__":
    unittest.main()
