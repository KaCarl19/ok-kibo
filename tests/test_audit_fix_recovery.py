import unittest

from tools.spatial.audit_fix_recovery import episodes


def sample(t, x=None, **extra):
    return dict(dict(type="flight", region="xysg", t=t, x=x, y=0 if x is not None else None,
                     w=True, space=False, ctrl=False, height_integral=40.,
                     position_present=x is not None, located_fix=x is not None), **extra)


class RecoveryTests(unittest.TestCase):
    def test_short_return_and_restart_do_not_close_episode(self):
        rows = [sample(0), sample(.5), sample(1, 2), sample(1.5),
                dict(t=1.6, event="定位丢失 12 秒，重启定位"),
                sample(2, 2), sample(3, 6), sample(4, 10)]
        e, = episodes(rows, "xysg")
        self.assertEqual((e["missing"], e["missing_s"], e["short"], e["restarts"]), (3, .5, 1, 1))
        self.assertEqual((e["span_s"], e["confirmed"]), (4., 3))

    def test_camera_wait_not_added_to_missing_intervals(self):
        rows = [sample(0), sample(1), dict(t=4., level_down_px=1100, level_elapsed_s=2.4),
                dict(t=4.2, event="按录制时的视角低头 60 像素"),
                dict(t=4.4, event="定位恢复，背景已变或特征不足，重新校平"),
                sample(5), sample(6)]
        e, = episodes(rows, "xysg")
        self.assertEqual((e["levels"], e["pitch_returns"], e["relevel"]), (1, 1, 1))
        self.assertEqual((e["missing_s"], e["gap_s"], e["level_s"]), (2., 4., 2.39))
        self.assertEqual(e["end"], "末尾待确认")

    def test_stationary_jumps_and_short_runs_not_sufficient(self):
        for tail in ([sample(i, 4) for i in (1, 2, 3, 4)],
                     [sample(1, 0), sample(2, 200), sample(3, 204)],
                     [sample(1, 0), sample(1.6, 4), sample(2.1, 8)],
                     [sample(1, 0), sample(2, 4), sample(4, 8)]):
            e, = episodes([sample(0), *tail], "xysg")
            self.assertNotIn("confirmed", e)

    def test_key_copy_and_rejected_position_are_not_missing_samples(self):
        first = sample(0)
        e, = episodes([first, dict(first, t=.2, space=True), sample(1, 4, located_fix=False),
                       sample(2), sample(3, 1), sample(4, 5), sample(5, 10)], "xysg")
        self.assertEqual((e["missing"], e["missing_s"], e["other"]), (2, 0., 1))
        self.assertEqual(e["confirmed"], 3)

    def test_restart_breaks_recovery_streak(self):
        e, = episodes([sample(0), sample(1, 0), sample(2, 5),
                       dict(t=2.1, event="重启定位"), sample(3, 8)], "xysg")
        self.assertEqual((e["short"], e["restarts"]), (3, 1))
        self.assertNotIn("confirmed", e)

    def test_no_pairing_over_teleport_clock_reset_or_region_change(self):
        for boundary in (dict(t=1.5, event="开始传送"), sample(0, 3),
                         sample(2, 5, region="fls"), sample(float("nan"), 6)):
            e, = episodes([sample(0), sample(1, 1), boundary, sample(3, 6), sample(4, 10)], "xysg")
            self.assertNotIn("confirmed", e)
            self.assertEqual(e["span_s"], 1)

    def test_missing_fields_do_not_start_episode(self):
        self.assertEqual(episodes([dict(w=True, t=0, located_fix=False, region="xysg"),
                                   sample(1, 0, located_fix=False)], "xysg"), [])
