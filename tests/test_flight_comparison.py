import unittest

from tools.spatial.flight_comparison import baseline, stats, tail, triples


def frame(t=0, **kw):
    return dict(dict(t=t, region="xysg", mounted=True, located=True, x=0, y=0,
                     heading=0, scale=1, spans=[], frame=1, leg="1/3", path="A",
                     seg="第 1/3 段"), **kw)


def reading(t, h=85, gated=None):
    return dict(t=t, visual_height=h, visual_gated=gated)


class FlightComparisonTest(unittest.TestCase):
    def test_mixed_motion(self):
        self.assertEqual(baseline(frame(), frame(1, y=-10, heading=359)), 10)
        for change in [dict(leg="2/3"), dict(located=False), dict(heading=None),
                       dict(mounted=False), dict(x=10), dict(region="fls"), dict(y=0)]:
            self.assertIsNone(baseline(frame(), frame(1, **{"y": -10, **change})))
        self.assertIsNone(baseline(frame(spans=[(.1,.5)]), frame(1,y=-10)))

    def test_all_three_sides_and_unique(self):
        a, b, c = frame(x=-6), frame(x=6, path="B"), frame(path="C")
        self.assertFalse(list(triples([a], [b], [c])))
        a.update(x=1, heading=359)
        self.assertEqual(len(list(triples([a], [b], [c, frame(path="D")]))), 1)
        b.update(leg="2/3")
        self.assertFalse(list(triples([a], [b], [c])))

    def test_missing_sky_or_pitch_mismatch(self):
        clean = (.21, 38, .2)
        group = [(clean, clean, q) for q in (clean, (.35, 42, .35), (.22, 70, None), None)]
        result = stats(group)
        self.assertEqual((result["matched"], result["flow"], result["height"]), (4,3,1))
        self.assertIsNone(stats([])["new"])

    def test_tail_reset(self):
        for noise in [dict(space=True), dict(ctrl=True), dict(located_fix=False),
                      dict(level_down_px=100), dict(visual_height=88, visual_gated="低"),
                      dict(visual_height=77, visual_gated=None)]:
            rows = [frame(), reading(.1), dict(noise, t=.2), frame(.4), reading(.5), reading(.9)]
            self.assertEqual(tail(rows,"xysg")["1/3"]["streak"], 2)
        self.assertFalse(tail([frame(), reading(3)], "xysg"))
        rows = [frame(), reading(.2, 80), reading(.5), reading(.7), frame(1, seg="第2/3段"), reading(1.2)]
        self.assertEqual(tail(rows, "xysg")["1/3"]["streak"], 3)
        self.assertEqual(tail(rows, "xysg")["2/3"]["streak"], 1)
