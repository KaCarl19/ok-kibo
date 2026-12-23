import unittest
from types import SimpleNamespace

from src.kibo.coverage import Coverage
from src.kibo.run_summary import RunSummary
from tools.spatial.coverage_fixed import recount


class FixedCoverageTests(unittest.TestCase):
    def test_independent_sphere_and_summary(self):
        book = Coverage([SimpleNamespace(id=x, x=x, y=0) for x in (95, 96)])
        for t in (0, 1.5, 3):
            book.replay_height(t, True, None)
            book.observe_fixed(t, (0, 0), 1)
            book.observe_bound(t, (0, 0), 1, None, None, "fls", None, None)
        self.assertEqual(book.fixed.scanned, {95})
        self.assertFalse(book.scanned or book.estimate.scanned or book.segment_scanned)
        self.assertEqual([r["status"] for r in book.rows()], ["UNSCANNED"] * 2)
        summary = RunSummary()
        summary.maps["fls"].segments["1/5"] = "到段尾"
        report = "\n".join(summary.lines({"fls": book}, {}))
        self.assertIn("估计覆盖 0 个", report)
        self.assertIn("假定离地 30 米的航迹覆盖 1 个", report)

    def test_interrupt_invalid_position_and_gap_reset_dwell(self):
        for reason in ("break", "invalid", "gap"):
            book = Coverage([SimpleNamespace(id=1, x=0, y=0)])
            book.observe_fixed(0, (0, 0), 1)
            if reason == "break":
                book.interrupt()
            if reason == "invalid":
                book.observe_fixed(1, None, 1)
            book.observe_fixed(1.6 if reason == "gap" else 1.5, (0, 0), 1)
            self.assertFalse(book.fixed.scanned)

    def test_recount_excludes_ground_and_carried_and_ignores_height_value(self):
        targets = [dict(id=1, x=0, y=0, status="CARRIED")]
        def row(t):
            return dict(t=t, x=0, y=0, located_fix=True, position_present=True,
                        height_integral=999, replay_visual_height=None)
        legs = [[row(0), row(1.5)]]
        self.assertEqual(recount(targets, legs, 1), (0, 0, 0, 0, 1, 1))
        self.assertEqual(recount(targets, [[row(0)], [row(1.5)]], 1)[4], 0)
        for field in ("located_fix", "position_present", "height_integral"):
            self.assertEqual(recount(targets, [[row(0), {**row(1.5), field: None}]], 1)[4], 0)
