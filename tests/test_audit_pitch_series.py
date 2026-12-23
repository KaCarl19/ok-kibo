from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from tools.spatial.audit_pitch_series import evaluate, moves


class PitchSeriesTest(unittest.TestCase):
    @staticmethod
    def stationary_rows():
        def row(t, op, **values):
            return dict(op=op, params={}, result=dict(t=t, ok=True, **values))
        pose = dict(x=100., y=200., region="xysg", m_per_px=.3)
        rows = [row(1, "state", heading=359, **pose), row(1.2, "shot", path="shot_before.png"),
                row(2, "mouse"), row(3, "state", heading=1, **pose),
                row(3.2, "shot", path="shot_after.png")]
        rows[2]["params"] = dict(dy=-100, dx=0)
        return rows

    def stationary(self, rows):
        return [cmd for _, _, cmd in moves(rows, Path.cwd(), 1, 8, stationary=True)]

    def test_stationary_requires_fresh_localization_on_both_sides(self):
        rows = self.stationary_rows()
        self.assertEqual(self.stationary(rows), [-100])
        self.assertEqual(self.stationary(rows[1:]), [])
        self.assertEqual(self.stationary(rows[:3]+rows[4:]), [])
        rows[-1]["result"]["t"] = 3.51
        self.assertEqual(self.stationary(rows), [])

    def test_rejects_position_heading_scale_or_region_change(self):
        for changes in (dict(x=120), dict(heading=None), dict(heading=5), dict(ok=False),
                        dict(region="fls"), dict(m_per_px=.25), dict(x=float("nan"))):
            with self.subTest(changes=changes):
                rows = self.stationary_rows()
                rows[3]["result"].update(changes)
                self.assertEqual(self.stationary(rows), [])

    def test_rejects_motion_before_window_crop_and_hidden_excursion(self):
        rows = self.stationary_rows()
        down = dict(op="down", params=dict(key="w"), result=dict(ok=True, t=.5))
        self.assertEqual(self.stationary([down]+rows), [])
        release = dict(op="release_all", result=dict(ok=True, t=.8))
        self.assertEqual(self.stationary([down, release]+rows), [-100])
        other = dict(op="state", result=dict(rows[3]["result"], t=2.3, x=150))
        self.assertEqual(self.stationary(rows[:3]+[other]+rows[3:]), [])
        rows[-1]["params"]["region"] = [0, 0, .5, .5]
        self.assertEqual(self.stationary(rows), [])

    def test_round_trip_requires_matching_stationary_bridge(self):
        rows = self.stationary_rows()
        second = self.stationary_rows()
        for row in second:
            row["result"]["t"] += 3
        second[1]["result"]["path"] = "shot_second.png"
        second[4]["result"]["path"] = "shot_end.png"
        second[2]["params"]["dy"] = 100
        for pause, shift, expected in [(False, 0., True), (False, 8., False), (True, 0., False)]:
            middle = [dict(op="wait", result=dict(ok=True, t=3.5))] if pause else []
            bridges = set()
            pairs = list(moves(rows+middle+second, Path.cwd(), 1, 8, stationary=True, bridges=bridges))
            self.assertEqual(len(pairs), 2)
            points = np.arange(80).reshape(-1, 2).astype(float)
            with patch.object(Path, "is_file", return_value=True), \
                    patch("tools.spatial.audit_pitch_series.np.fromfile", return_value=np.ones(1)), \
                    patch("tools.spatial.audit_pitch_series.landmarks", return_value=points), \
                    patch("tools.spatial.audit_pitch_series.cv2.imdecode", return_value=np.zeros((9,16,3))), \
                    patch("tools.spatial.audit_pitch_series.overlap", return_value=(points, points+shift)), \
                    patch("tools.spatial.audit_pitch_series.rotation", return_value=(0., 0., 0.)):
                result = list(evaluate(pairs, bridges=bridges))
            self.assertEqual(bool(result[1].get("round_trip")), expected)

    def run_sequence(self, *commands):
        def row(i, op, **params):
            result = dict(ok=True, t=i)
            if op == "shot":
                result["path"] = f"shot_{i}.png"
            return dict(op=op, params=params, result=result)
        seq = [row(1, "shot")]
        seq.extend(row(i, "mouse", **cmd) for i,cmd in enumerate(commands, 2))
        seq.append(row(len(seq)+1, "shot"))
        return [p[2] for p in moves(seq, Path.cwd(), 0, 100)]

    def test_pitch_only(self):
        self.assertEqual(self.run_sequence(dict(dy=-30), dict(dy=-70)), [-100])
        self.assertEqual(self.run_sequence(dict(dy=-30), dict(dy=70)), [])
        self.assertEqual(self.run_sequence(dict(dx=1, dy=100)), [])
