from collections import Counter
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from tools.spatial.audit_vertical_series import assess, shift, windows


def sample():
    rows = []
    for i in range(4):
        if i == 2:
            rows.append(dict(op="key", params=dict(key="space", duration=.35),
                             result=dict(t=3., ok=True)))
        t = i+1.+(i >= 2)
        rows.extend([dict(op="state", result=dict(ok=True, t=t, region="xysg",
                                                   x=15., y=11., heading=359., m_per_px=.3)),
                     dict(op="shot", result=dict(ok=True, t=t+.2, path=f"shot_{i}.png"))])
    return rows


class VerticalSeriesTest(unittest.TestCase):
    def test_all_four_fixes_must_fit_one_stationary_window(self):
        for key, left, right in (("x", 13.8, 16.2), ("heading", 357.5, .5)):
            with self.subTest(key=key):
                rows = sample()
                rows[2]["result"][key] = left
                rows[7]["result"][key] = right
                self.assertFalse(list(windows(rows, Path.cwd())))

    def test_thresholds_use_original_precision(self):
        from tools.audit_basic_motion import METERS_PER_PIXEL
        for change in (dict(x=15 + .504/METERS_PER_PIXEL["xysg"]), dict(heading=1.04)):
            with self.subTest(change=change):
                rows = sample()
                rows[5]["result"].update(change)
                self.assertFalse(list(windows(rows, Path.cwd())))
        rows = sample()
        rows[5]["result"].update(x=15 + .499/METERS_PER_PIXEL["xysg"], heading=1.)
        self.assertEqual(len(list(windows(rows, Path.cwd()))), 1)

    def test_four_distinct_local_frames(self):
        items = list(windows(sample(), Path.cwd()))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0][:2], ("space", .35))
        self.assertEqual(len(items[0][2]), 4)

    def test_no_mixed_or_unlocalized_evidence(self):
        for index, change in [(0, dict(x=50)), (2, dict(heading=10)), (3, dict(t=2.7)),
                              (5, dict(region="fls")), (6, dict(ok=False)),
                              (7, dict(heading=None)), (8, dict(path="shot_0.png")),
                              (8, dict(path="../shot_new.png"))]:
            with self.subTest(index=index, change=change):
                rows = sample()
                rows[index]["result"].update(change)
                self.assertFalse(list(windows(rows, Path.cwd())))
        for cmd in ["mouse", "down"]:
            rows = sample()
            rows.insert(3 if cmd=="mouse" else 0,
                        dict(op=cmd, params=dict(key="w"), result=dict(t=.1, ok=True)))
            self.assertFalse(list(windows(rows, Path.cwd())))

    def test_separates_key_from_actual_response(self):
        for key, values, expected in [
                ("space", [0, 1, 6, 4], "双帧方向相符"),
                ("ctrl", [0, 0, -4, -8], "双帧方向相符"),
                ("space", [1, 0, 6, None], "双帧证据不足"),
                ("ctrl", [1, 0, -5, 4], "方向或幅度待核"),
                ("space", [5, 0, 6, 6], "前后稳定性待核")]:
            moves = iter(values)
            self.assertEqual(assess(key, range(4), lambda a,b: next(moves)), expected)

    @patch("tools.spatial.audit_vertical_series.features", return_value=True)
    @patch("tools.spatial.audit_vertical_series.overlap")
    def test_parallax_frozen_and_one_sided_views(self, match, features):
        p = np.array([[x, i] for x in (200., 700.) for i in range(8)])
        reasons = Counter()
        for dy, expected in [((15., 5.), 5.), ((-15., -5.), -5.), ((0., 0.), None),
                             ((-9., 6.), None), ((0., 7.), None), ((.5, 2.), 2.)]:
            q = p.copy()
            q[:,1] += np.repeat(dy, 8)
            match.return_value = p, q
            self.assertEqual(shift(None, None, reasons), expected)
        match.return_value = p[:8], p[:8]+1
        self.assertIsNone(shift(None, None, reasons))
        self.assertEqual(reasons["单侧地标不足"], 1)
        self.assertEqual(reasons["冻结或无效"], 1)
