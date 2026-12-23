import unittest

from src.kibo.route import fit_climb


class ClimbFitTests(unittest.TestCase):
    def test_ratio_and_offset(self):
        fit = fit_climb([(t, 1.5*t+2) for t in (2, 4, 6, 8)])
        model = fit["速度比和偏移"]
        self.assertAlmostEqual(model["ratio"], 1.5)
        self.assertAlmostEqual(model["offset_seconds"], 2)
        self.assertAlmostEqual(model["rmse_seconds"], 0)
        for name in ("仅速度比", "仅固定偏移", "基准"):
            self.assertGreater(fit[name]["rmse_seconds"], 0)

    def test_same_duration_cannot_separate_offset(self):
        self.assertNotIn("速度比和偏移", fit_climb([(4, 7), (4, 8)]))

    def test_invalid(self):
        for rows in ([], [(2, float("nan"))], [(0, 2)]):
            with self.assertRaises(ValueError):
                fit_climb(rows)
