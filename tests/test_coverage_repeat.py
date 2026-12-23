import unittest
from pathlib import Path
from types import SimpleNamespace

from tools.spatial.coverage_repeat import compare, complete_legs, history
from tools.spatial.coverage_delta import explain_misses


def region_rows():
    for i in range(1, 4):
        label = f"新芽山谷 第 {i}/3 段"
        yield dict(event=label+"：起点")
        pre = dict(type="flight", t=0., x=0, y=0, w=True, ctrl=False, space=False,
                   region="xysg", located_fix=True, position_present=True,
                   replay_visual_height=None, height_integral=10.)
        yield pre
        yield dict(pre, t=1.5, ctrl=True)
        yield dict(event=label+"结束")


class CoverageRepeatTest(unittest.TestCase):
    def setUp(self):
        self.book = [dict(id=i, x=i, y=0, status=s) for i,s in
                     enumerate(["ESTIMATED", "UNSCANNED", "CARRIED"])]

    def test_carried_is_not_coverage_and_order_does_not_matter(self):
        other = [self.book[2], dict(self.book[1], status="ESTIMATED"),
                 dict(self.book[0], status="SCANNED")]
        self.assertEqual(history([self.book, other]),
                         dict(目标=3, 每趟达标=1, 部分达标=1, 从未达标=1, 本趟沿用=1))

    def test_noncomparable_reports(self):
        for other in ([], self.book[1:], self.book*2, [dict(r,x=7) for r in self.book]):
            with self.assertRaises(ValueError):
                history([self.book, other])
        with self.assertRaises(ValueError):
            compare([Path("."), Path(".")], "xysg")

    def test_partial_repeated_or_wrong_region_is_rejected(self):
        rows = list(region_rows())
        for bad in (rows[:-1], rows*2, [dict(r,region="fls") for r in rows],
                    [dict(r,position_present=False) for r in rows]):
            with self.assertRaises(ValueError):
                complete_legs(bad, "xysg")

    def test_control_copy_does_not_extend_dwell(self):
        legs = complete_legs(list(region_rows()), "xysg")
        self.assertEqual([len(leg) for leg in legs], [1,1,1])
        gaps = explain_misses([SimpleNamespace(**self.book[0])], legs, 1.)
        self.assertEqual(gaps["水平距离或持续时间不足"], 1)

    def test_funnel_is_exclusive(self):
        targets = [SimpleNamespace(id=i, x=x, y=0) for i,x in enumerate([0, 95, 400, 900])]
        def leg(x, height):
            return [dict(t=t, x=x, y=0, located_fix=True, w=True,
                         replay_visual_height=height) for t in [0.,1.5]]
        result = explain_misses(targets, [leg(0, 40), leg(400, None)], 1.)
        self.assertEqual(result, dict(水平距离或持续时间不足=1, 缺连续估高=1,
                                     计入高度后不满足=1, 离线复算不一致=1))
