import unittest

from tools.spatial.audit_straight_history import comparable, focused, history


def flight():
    controls = [dict(t=i/2, w=True, space=False, ctrl=False, x=i*3., y=1.,
                     region="xysg", located_fix=True, position_present=True, owner_pitch_px=80)
                for i in range(11)]
    return controls + [dict(t=5., visual_height=90., visual_confidence=.8,
                            visual_gated=None, visual_horizon=.25)]


class StraightHistoryTest(unittest.TestCase):
    def result(self, rows):
        return history(rows, "xysg", 1.)

    def test_stable_and_truncated(self):
        kept, rejected = self.result(flight())
        self.assertEqual((len(kept), rejected), (1, {}))
        self.assertEqual(self.result(flight()[2:]), ([], {"前史不足": 1}))

    def test_excludes_earlier_motion_not_seen_in_last_second(self):
        for why, edit in (("航向变化", dict(y=5.)),
                          ("俯角指令变化或缺失", dict(owner_pitch_px=0)),
                          ("升降或下探", dict(ctrl=True)),
                          ("前进或定位中断", dict(position_present=False)),
                          ("前进或定位中断", dict(w=False)),
                          ("画面状态变化", dict(mounted=False)),
                          ("位置不连续", dict(x=3.))):
            with self.subTest(why=why):
                rows = flight()
                rows[2].update(edit)
                self.assertEqual(self.result(rows), ([], {why: 1}))

    def test_levelling_before_last_second(self):
        rows = flight()
        rows.insert(5, dict(t=2.25, level_down_px=300, level_elapsed_s=1.))
        self.assertEqual(self.result(rows), ([], {"调平或恢复俯角": 1}))

    def test_fails_closed_on_bad_clocks_or_duplicate_reading(self):
        rows = flight()
        self.assertEqual(self.result(rows+[rows[-1]]), ([], {"同刻多读数": 2}))
        for bad in (None, float("nan"), -1):
            with self.assertRaises(ValueError):
                self.result(rows+[dict(t=bad)])

    def test_delayed_probe_attachment_does_not_reorder_motion(self):
        rows = flight()
        rows.extend([dict(t=.104, probe_burst="burst", frames=[]), dict(t=.1, probe_frame="p.jpg")])
        self.assertEqual(len(self.result(rows)[0]), 1)
        self.assertEqual(rows[-1]["t"], .1)
        for item in (dict(t=3., probe_frame="p.jpg"), dict(t=3., probe_burst="d", frames=[])):
            self.assertEqual(self.result(rows+[item]), ([], {"下探截图邻近": 1}))

    def test_motion_disguised_as_metadata_fails_closed(self):
        for suffix in (dict(t=.1, probe_frame="p.jpg", ctrl=True),
                       dict(t=.1, probe_burst="d", frames=[], event="转向"),
                       dict(t=.1, probe_burst="d", frames=None),
                       dict(t=None, probe_frame="p.jpg"), dict(t=-1., probe_frame="p.jpg")):
            with self.assertRaises(ValueError):
                self.result(flight()+[suffix])

    def test_metadata_cannot_mask_unordered_controls(self):
        with self.assertRaises(ValueError):
            self.result(flight()+[dict(t=.1, probe_frame="p.jpg"), dict(t=3., w=True)])

    def test_bad_visual_fields(self):
        for field in ("visual_height", "visual_confidence", "visual_horizon"):
            rows = flight()
            rows[-1][field] = float("nan")
            with self.assertRaises(ValueError):
                self.result(rows)

    def test_incompatible_candidate_does_not_occupy_match(self):
        a = dict(x=0., y=0., meters=80., pitch=.31, bearing=358.)
        b = dict(a, x=5., meters=45., bearing=4.)
        for edit in (dict(x=9.), dict(pitch=.5), dict(bearing=180.)):
            self.assertEqual(comparable([a], [dict(a, **edit)], 1.), (0, None))
        self.assertEqual(comparable([a, dict(a, x=1.)], [dict(a, pitch=.5), b], 1.), (1, -35.))



class FocusedTests(unittest.TestCase):
    path = [(-100., 0.), (0., 0.), (130., 0.)]

    def section(self):
        # x 从 0 到 84 米，进入窗口时 t=5.5，离开时 t=12。
        rows = [dict(t=i/2, w=True, space=False, ctrl=False, x=i*3., y=0.,
                     region="xysg", located_fix=True, position_present=True, owner_pitch_px=80)
                for i in range(29)]
        rows.append(dict(t=2., frame=1, target=1))
        for t in (5., 5.5, 8., 10., 11.5, 13.):
            rows.append(dict(t=t, visual_height=87., visual_confidence=.8,
                             visual_gated=None, visual_horizon=.28))
        return sorted(rows, key=lambda r:r["t"])

    def test_never_borrow_nearby_or_boundary_samples(self):
        report, = focused(self.section(), self.path, 2, 1.)
        self.assertEqual([r["t"] for r in report["samples"]], [8., 10.])
        self.assertEqual(report["straight"], 2)
        self.assertEqual(report["rejected"], {})

    def test_history_includes_inputs_before_entry(self):
        rows = self.section()
        next(r for r in rows if r["t"] == 4.5)["ctrl"] = True
        report, = focused(rows, self.path, 2, 1.)
        self.assertEqual(report["rejected"], {"升降或下探": 1})
        self.assertEqual([r["t"] for r in report["samples"]], [10.])

    def test_no_reading_is_distinct_from_no_crossing(self):
        rows = [r for r in self.section() if "visual_height" not in r]
        report, = focused(rows, self.path, 2, 1.)
        self.assertEqual((report["valid"], report["samples"]), (0, []))
        self.assertEqual(focused(rows[:-6], self.path, 2, 1.), [])
        self.assertEqual(focused([r for r in rows if "frame" not in r], self.path, 2, 1.), [])
