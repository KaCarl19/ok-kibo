import unittest
from tools.spatial.segment_audit import compare_leg, height_passes, repeated_lifts, split, summarize, windows


def row(t, **changes):
    return dict(dict(t=t, region="xysg", w=True, x=0, y=0, located_fix=True), **changes)


class SegmentAuditTests(unittest.TestCase):
    def passage(self, samples, extra=()):
        data = [dict(t=0, frame="a", target=1), *samples, *extra]
        return height_passes(data, "xysg", 1, [(-10,0), (0,0), (120,0)], 2)

    def test_full_passage_separates_missing_filtered_and_unclassified(self):
        samples = [row(t, x=x) for t,x in enumerate((30,33,50,70,71))]
        first, = self.passage(samples)
        self.assertEqual(first, dict(fixes=3, seconds=2, travel=37, still=False,
                                     valid=0, gated=0, unknown=0))
        events = [dict(t=.99, visual_height=50, visual_gated=None),
                  dict(t=1, visual_height=40, visual_gated=None),
                  dict(t=2, visual_height=25, visual_gated="转向"),
                  dict(t=3, visual_height=30)]
        measured, = self.passage(samples, events)
        self.assertEqual((measured["valid"], measured["gated"], measured["unknown"]), (1,1,1))

    def test_passage_cannot_bridge_bad_fixes_or_skipped_window(self):
        for mid in (row(2, x=46, located_fix=False), row(2, x=46, region="fls"),
                    row(2, x=34), row(2, x=46, y=38), row(1.01, x=46), row(2, x=None)):
            self.assertFalse(self.passage([row(0,x=30), row(1,x=35), mid,
                                           row(3,x=54), row(4,x=65), row(5,x=73)]))
        self.assertFalse(self.passage([row(0,x=32),row(1.5,x=72)]))
        self.assertFalse(self.passage([row(1,x=35),row(2,x=60),row(3,x=80)]))

    def test_height_diagnostics_do_not_count_as_estimates(self):
        samples = [row(t, x=x) for t,x in enumerate((30,33,50,70,71))]
        result, = self.passage(samples, [dict(t=1,visual_wait="首帧"),
                                         dict(t=2,visual_miss="前帧条件不符"),
                                         dict(t=3,visual_miss="画面无法估计"),
                                         dict(t=3.1,visual_miss="估计异常")])
        self.assertEqual(result["visual_wait"], {"首帧":1})
        self.assertEqual(result["visual_miss"], {"前帧条件不符":1, "画面无法估计":1})
        self.assertEqual(result["valid"] + result["gated"] + result["unknown"], 0)

    def test_still_window_is_reported_separately(self):
        samples = [row(t,x=x) for t,x in enumerate((30,35,35,35,35,60,73))]
        self.assertTrue(self.passage(samples)[0]["still"])

    def gap_report(self, events):
        data = [dict(t=0, frame=0, target=1)]
        data.extend(row(t, x=x) for t,x in enumerate((28,35,45,55,68,74)))
        report, = height_passes(data+events, "xysg", 1, [(-10,0),(0,0),(120,0)], 2,
                                with_gaps=True)
        return report["gaps"]

    def test_unsampled_edges_and_rejected_heights_are_not_coverage(self):
        gaps = self.gap_report([dict(t=.9, visual_height=35, visual_gated=None),
                                dict(t=1, visual_wait="首帧"), dict(t=2, visual_miss="方向变化"),
                                dict(t=2, visual_height=12, visual_gated="被过滤"),
                                dict(t=2, visual_height=10), dict(t=3, visual_height=0, visual_gated=None),
                                dict(t=3, visual_height=float("inf"), visual_gated=None),
                                dict(t=4.1, visual_height=30, visual_gated=None)])
        self.assertEqual(gaps, dict(distinct_times=0, observed_m=33., longest_s=3.,
                                    gap_lower_m=33., gap_upper_m=33.))

    def test_gap_at_entry_and_exit_with_repeated_timestamps(self):
        for stamp, expected in ((2,23.), (3,20.)):
            event = dict(t=stamp, visual_height=33, visual_gated=None)
            gaps = self.gap_report([event, event])
            self.assertEqual(gaps["distinct_times"], 1)
            self.assertEqual((gaps["gap_lower_m"], gaps["gap_upper_m"]), (expected, expected))
            self.assertEqual(gaps["longest_s"], 2.)

    def test_gap_between_samples_is_bounded_without_interpolation(self):
        gaps = self.gap_report([dict(t=t, visual_height=33, visual_gated=None)
                                for t in (3.9,1.1,1.2)])
        self.assertEqual(gaps["distinct_times"], 3)
        self.assertEqual(gaps["longest_s"], 2.7)
        self.assertEqual((gaps["gap_lower_m"], gaps["gap_upper_m"]), (10.,33.))

    def test_replay_cleanup_is_not_segment_completion(self):
        rows = [row(0), dict(t=1, event="回放段结束，未归还抬升 24.0 米")]
        self.assertFalse(summarize(rows, "xysg", 1)["done"])
        rows.append(dict(t=2, event="新芽山谷 第 2/3 段结束"))
        self.assertTrue(summarize(rows, "xysg", 1)["done"])

    def test_repeat_lifts_across_vertical_motion(self):
        lifts = [dict(t=t+.1, event="回放：顶住不动") for t in (0,4,8)]
        rows = sorted(lifts + [row(t, space=True, x=t%2) for t in range(9)], key=lambda r:r["t"])
        self.assertEqual(windows(rows, 1), [])
        self.assertEqual(repeated_lifts(rows, 1), 2)
        self.assertEqual(repeated_lifts(rows, 3), 0)

    def test_repeat_rejects_gaps_jumps_and_stale_positions(self):
        a, b = (dict(t=t, event="顶住不动") for t in (.1, 6.1))
        for mid in [[], [row(3, x=3)], [row(3, x=None)], [row(3, region="fls")], [row(3, x=float("nan"))]]:
            self.assertEqual(repeated_lifts([row(0), a, row(1), *mid, row(5), row(6), b], 1), 0)
        self.assertEqual(repeated_lifts([row(0), a, row(2), row(4), b], 1), 0)

    @staticmethod
    def straight(height=85, pitch=.35, direction=1, **changes):
        return [row(0),row(.5,x=3*direction,**changes),row(1,x=6*direction),
                dict(t=1.,visual_height=height,visual_horizon=pitch,visual_gated=None,visual_confidence=.75)]

    def test_same_direction_match_once(self):
        old = self.straight()
        new = self.straight(55)
        result = compare_leg(old,new+[new[-1]],"xysg",1)
        self.assertEqual((result["matched"],result["comparable"],result["change"],result["high"]),
                         (1,1,-30,[1,0]))
        self.assertEqual(compare_leg(old,self.straight(direction=-1),"xysg",1)["matched"],0)

    def test_pitch_change_does_not_prove_height_change(self):
        result = compare_leg(self.straight(),self.straight(25,.5),"xysg",1)
        self.assertEqual((result["matched"],result["comparable"],result["change"]),(1,0,None))

    def test_exclude_corrupted_path(self):
        old = self.straight()
        for changes in [dict(ctrl=True),dict(region="fls"),dict(located_fix=False),dict(y=4)]:
            self.assertEqual(compare_leg(old,self.straight(**changes),"xysg",1)["matched"],0)
        self.assertEqual(compare_leg(old,old+[dict(t=1.3,level_down_px=1,level_elapsed_s=.4)],
                                     "xysg",1)["matched"],0)

    def test_no_heading_expected_when_stalled(self):
        rows = [row(t, x=t%2) for t in range(6)]
        rows.extend(dict(t=t,frame=t,heading=None) for t in (1,3,4))
        s = summarize(sorted(rows,key=lambda r:r["t"]),"xysg",.25)
        self.assertEqual((s["still"],s["still_max"],s["still_blind"]),(1,5,1))

    def test_gap_lost_and_input(self):
        for change in [dict(w=False),dict(ctrl=True),dict(space=True),dict(x=5),dict(x=None),
                       dict(located_fix=False,x=None,y=None),dict(region="fls")]:
            self.assertFalse(windows([row(0),row(1),row(2,**change),row(3),row(4)],.25))
        self.assertFalse(windows([row(t) for t in (0,1,4,5)], .25))
        self.assertEqual(windows([row(t,located_fix=False,x=None,y=None) for t in range(5)],.25),
                         [("lost",0,4)])

    def test_repeated_fix_rejected_by_observer_is_not_missing(self):
        self.assertEqual(windows([row(t,located_fix=t<2) for t in range(6)],.25),
                         [("still",0,5)])
        self.assertFalse(windows([row(t,located_fix=False,x=None) for t in range(6)],.25))

    def test_motion_relative_to_anchor(self):
        self.assertFalse(windows([row(i,x=i) for i in range(12)],.25))
        self.assertFalse(windows([row(0),row(1),dict(t=1.1,level_down_px=10),row(2),row(3)],.25))

    def test_no_bleed(self):
        groups = split([dict(event="新芽山谷 第 2/3 段：测试"),row(1),
                        dict(event="新芽山谷 第 2/3 段结束"),row(2),dict(event="新芽山谷 第 3/3 段：测试"),row(3)])
        self.assertEqual([len(v) for v in groups.values()],[3,2])
