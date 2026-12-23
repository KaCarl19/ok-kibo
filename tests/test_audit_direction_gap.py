import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.spatial.audit_direction_gap import (
    SCALE, bound, diagnose, direction, gap, minimum, pairs, sample_check, summarize,
)
from collections import Counter


def trace(angles, length=6, slip=0):
    refs = [(.27, -.32, 0)]
    for h in angles:
        x, y, _ = refs[-1]
        angle = math.radians(h + slip)
        refs.append((x + length * math.sin(angle), y - length * math.cos(angle), h))
    return [(2*round(x/2), 2*round(y/2)) for x, y, _ in refs], refs


def flight(t, x, **kw):
    row = dict(type="flight", t=t, x=x, y=3, region="fls", w=True, position_present=True,
               located_fix=True, space=False, ctrl=False, observed_heading=90, owner_pitch_px=0)
    return dict(row, **kw)


class DirectionTest(unittest.TestCase):
    def test_static_jitter(self):
        self.assertEqual(diagnose([(0,0),(2,2),(0,0),(2,0)], [0]*4, [(0,0,0)]*4,
                                  still=True), "静止抖动")

    def test_quantization(self):
        points, refs = trace([17]*5, 3.2)
        self.assertEqual(diagnose(points, [17]*6, refs), "仅取整")

    def test_two_pixel_grid(self):
        refs = [(1, 1-6*i, 0) for i in range(4)]
        points = [(0, -6*i) for i in range(4)]
        self.assertEqual(diagnose(points, [0]*4, refs), "仅取整")
        for bad in [(1, 0), (-2, 0)]:
            self.assertEqual(diagnose([bad, *points[1:]], [0]*4, refs), "证据不足")

    def test_short_baseline(self):
        for region, angle, residual in [("xysg", 24.778, .222), ("fls", 29.930, .084)]:
            result = sample_check(1.73, 33.19, SCALE[region])
            self.assertAlmostEqual(result["rounding_max_deg"], angle)
            self.assertAlmostEqual(result["beyond_rounding_m"], residual)

    def test_lag(self):
        points, refs = trace([30, 80, 20, 40])
        self.assertEqual(diagnose(points, [0, 0, 30, 80, 20], refs), "朝向滞后一帧")

    def test_constant_turn_could_be_offset(self):
        points, refs = trace([25, 50, 75])
        self.assertEqual(diagnose(points, [0, 0, 25, 50], refs), "证据不足")

    def test_slip(self):
        points, refs = trace([0]*4, slip=32)
        self.assertEqual(diagnose(points, [0]*5, refs), "持续侧移")

    def test_ambiguous(self):
        points, refs = trace([30, 80, 20], slip=32)
        self.assertEqual(diagnose(points, [0]*4, None), "证据不足")
        self.assertEqual(diagnose(points, [0, 0, 30, 80], refs), "证据不足")
        self.assertEqual(diagnose(points, [0, 30, 80, 20], refs, still=True), "证据不足")

    def test_axes_and_wrap(self):
        self.assertEqual([direction(*p) for p in ((0,-1),(1,0),(0,1),(-1,0))], [0,90,180,270])
        self.assertEqual(gap(359,1), 2)
        self.assertIsNone(direction(0,0))

    def test_limits(self):
        for scale in SCALE.values():
            self.assertIsNone(bound(.1, scale))
            for extra in (0, 1):
                self.assertAlmostEqual(bound(minimum(scale, 10, extra), scale, extra), 10)
            self.assertIsNone(bound(2 * math.sqrt(2) * scale, scale))
            for angle in range(360):
                pts, _ = trace([angle], 1.73/scale)
                dx, dy = (v-u for u,v in zip(*pts))
                self.assertLessEqual(gap(direction(dx,dy), angle), bound(math.hypot(dx,dy)*scale,scale))

    def test_rejects_bad_inputs(self):
        for scale in (False, 0, -1, float("nan")):
            with self.assertRaises(ValueError):
                minimum(scale)
        with self.assertRaises(ValueError):
            minimum(.3, 90)

    def test_breaks(self):
        a, b = flight(0,0), flight(1,6)
        self.assertEqual(len(list(pairs([a,b],Counter()))), 1)
        for mid in ({"event":"x"}, {"frame":1, "located":False}, {"camera_dy":0},
                    flight(.5,3,w=False), flight(.5,3,space=True), flight(.5,3,region="xysg"),
                    flight(.5,3,located_fix=False),flight(.5,3,observed_heading=None),
                    flight(.5,3,owner_pitch_px=2),flight(.5,3,observed_heading=120),
                    flight(.5,0), flight(.5,500), flight(-1,1), flight(0,1)):
            self.assertFalse(list(pairs([a,mid,b],Counter())), mid)

    def test_grouping(self):
        with TemporaryDirectory() as td:
            files = [Path(td)/str(i) for i in range(3)]
            for f in files:
                f.write_text("".join(json.dumps(flight(j*.25,j*20))+"\n" for j in range(22)))
            self.assertFalse(summarize(files[:1])["bins"][0]["candidate"])
            row = summarize(files)["bins"][0]
            self.assertEqual((row["n"],row["runs"],row["p95"]), (63,3,0))
            self.assertTrue(row["candidate"])
