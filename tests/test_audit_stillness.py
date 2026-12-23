import unittest

import numpy as np

from tools.spatial.audit_stillness import inspect, inspect_regions


class StillnessTests(unittest.TestCase):
    def test_side_comparison_uses_only_same_run_steps(self):
        # 前导跳变及结束跳变不计入，中央往返运动不能用首尾差替代。
        pixels = [[80, 80, 80], [0, 0, 0], [1, 6, 5], [0, 0, 20], [80, 80, 80]]
        rows = [dict(t=i/4, located=True, region="A", frame=str(i)) for i in range(5)]
        images = {str(i):np.array([p], dtype=np.uint8) for i, p in enumerate(pixels)}
        reports = []
        inspect_regions(rows, images, {"2"}, read=lambda x:x, thresholds=(1.,),
                        on_side=lambda *args:reports.append(args))
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0][:5], ("左侧", 1., 3, 500, 1))
        np.testing.assert_allclose(reports[0][-1], [[1, 0], [6, 1], [10, .5]])

    def test_side_comparison_restarts_after_gap(self):
        rows = [dict(t=t, located=True, region="A", frame=str(i))
                for i, t in enumerate([0, .4, .65, .9])]
        images = {str(i):np.array([[v, v, 0]], dtype=np.uint8)
                  for i, v in enumerate([100, 0, 20, 40])}
        reports = []
        inspect_regions(rows, images, set(), read=lambda x:x, thresholds=(1., 2.),
                        on_side=lambda *args:reports.append(args))
        self.assertEqual(len(reports), 2)
        for report in reports:
            self.assertEqual(report[0], "右侧")
            np.testing.assert_allclose(report[-1], [[20, 1], [20, 1], [0, 0]])

    def run_case(self, values, step=.25, change=None):
        rows = [dict(t=i*step, located=True, region="A", flags={"frame":str(i)})
                for i in range(len(values))]
        if change:
            rows[1].update(change)
        files = {str(i):v for i,v in enumerate(values)}
        return inspect(rows, files, {"0"}, read=lambda v: None if v is None else
                       np.full((5, 5), v, dtype=np.uint8), thresholds=(1., 2.))[1]

    def test_anchor_and_duration(self):
        c = self.run_case([20, 21, 22])
        self.assertFalse(c[1])
        self.assertEqual(c[2]["action_frames"], 1)
        self.assertEqual(c[2]["longest_ms"], 500)
        self.assertFalse(self.run_case([20]*3, .2)[2])

    def test_discontinuities(self):
        for change in (dict(loading=True), dict(region="B"), dict(located=False),
                       dict(flags={"frame":"0"})):
            self.assertFalse(self.run_case([20]*3, change=change)[2])
        self.assertFalse(self.run_case([20, None, 20])[2])
        self.assertFalse(self.run_case([20]*3, .351)[2])

    def test_disjoint_runs(self):
        c = self.run_case([20]*3+[30]*3)
        self.assertEqual(c[1]["segments"], 2)
        self.assertEqual(c[1]["frames"], 6)


    def zones(self, times, pixels=None):
        rows = [dict(t=t/1000, located=True, region="A", frame=str(i))
                for i, t in enumerate(times)]
        files = {str(i): np.array([v], dtype=np.uint8)
                 for i, v in enumerate(pixels or [[0, 0, 0]]*len(times))}
        return inspect_regions(rows, files, {"1"}, read=lambda x: x, thresholds=(1.,))

    def test_background_changes_independently(self):
        _, counts, missed = self.zones([0, 250, 500], [[0, i, i] for i in (0, 20, 40)])
        self.assertEqual(counts["左侧"][1]["frames"], 3)
        for side in ("中央", "右侧", "双侧同时"):
            self.assertFalse(counts[side][1])
        self.assertFalse(missed)

    def test_both_sides_with_moving_center(self):
        _, counts, _ = self.zones([0, 350, 500], [[1, i, 1] for i in (0, 30, 60)])
        self.assertEqual(counts["双侧同时"][1]["action_frames"], 1)
        self.assertFalse(counts["中央"][1])

    def test_drift_at_side(self):
        _, counts, _ = self.zones([0, 250, 500], [[i, 0, 0] for i in range(3)])
        self.assertFalse(counts["左侧"][1])
        self.assertFalse(counts["双侧同时"][1])

    def test_short_run_boundaries(self):
        self.assertEqual(self.zones([0, 351, 702])[2],
                         [("间隔超过350ms", "间隔超过350ms", 1, 0)])
        self.assertEqual(self.zones([0, 250, 499])[2],
                         [("录制开始", "录制结束", 3, 499)])
        self.assertEqual(self.zones([0, 0, 250])[2][0][0], "时间相同")
        with self.assertRaises(ValueError):
            self.zones([0, 350, 349])

    def test_target_accounting(self):
        rows = [dict(t=i/8, located=i not in (0,5), region="A", frame=str(i))
                for i in range(6)]
        _, _, missed = inspect_regions(rows, {str(i):i for i in range(6)}, {"2","6"},
                                        read=lambda _:np.zeros((2,6),np.uint8))
        self.assertEqual(missed, [("失去定位","失去定位",4,375), ("未解码","未解码",0,0)])
