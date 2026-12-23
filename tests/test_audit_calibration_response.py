import unittest

from tools.spatial.audit_calibration_response import audit, before_target, BEGIN, START, END


class TargetCalibrationTest(unittest.TestCase):
    def setUp(self):
        idle = dict(region="xysg", w=False, space=False, ctrl=False, height_integral=9.,
                    located_fix=False, position_present=True, x=4., y=5.)
        self.rows = [dict(t=0., event=BEGIN), dict(t=1., calibrate_result="下探已触地"),
                     dict(t=2., event=START), dict(idle, t=2., space=True),
                     dict(t=3., event=END), dict(idle, t=3.2, height_integral=14.1),
                     dict(t=3.5, event="照主人录制爬升 2.0 秒（1/2）"),
                     dict(t=6., region="xysg", frame=12, target=32)]

    def check_target(self, rows):
        return before_target(rows, "xysg", 33)

    def test_internal_estimate_is_separate_from_fix_and_later_actions(self):
        result = self.check_target(self.rows + [dict(t=1., probe_frame="late")])
        self.assertEqual(result["起飞后积分米"], 14.1)
        self.assertEqual(result["校准结果距目标秒"], 5.)
        self.assertFalse(result["首样定位采信"])
        self.assertEqual(result["至目标间录制动作提示"], 1)
        self.rows[5]["located_fix"] = True
        self.assertTrue(self.check_target(self.rows)["首样定位采信"])

    def test_no_substitution_after_bad_or_late_first_sample(self):
        for change in (dict(height_integral=None), dict(height_integral=float("nan")),
                       dict(space=True), dict(ctrl=True), dict(region="fls")):
            rows = self.rows[:5] + [dict(self.rows[5], t=3.1, **change)] + self.rows[5:]
            self.assertNotIn("起飞后积分米", self.check_target(rows))
        self.rows[5]["t"] = 4.7
        self.assertNotIn("起飞后积分米", self.check_target(self.rows[:6]+self.rows[-1:]))

    def test_never_attach_older_calibration_after_interrupt_or_new_event(self):
        for text in (BEGIN, START, "被地形困住：传送脱困", "重启定位", "断点恢复",
                     "跳过测试点：原地脱困失败", "新芽山谷 第 3/3 段结束"):
            rows = self.rows[:-1]+[dict(t=4., event=text), self.rows[-1]]
            self.assertNotIn("起飞后积分米", self.check_target(rows))
        self.assertNotIn("起飞后积分米", self.check_target(self.rows[1:]))

    def test_first_target_only_and_no_target_is_unknown(self):
        self.assertEqual(self.check_target(self.rows[:-1])["状态"], "未见目标帧")
        first = dict(self.rows[-1], t=0., frame=0)
        self.assertEqual(self.check_target([first]+self.rows)["状态"], "未见在先校准")
        self.assertEqual(before_target(self.rows, "xysg", 32)["状态"], "未见目标帧")

    def test_mixed_press_or_aborted_calibration_has_no_takeoff_sample(self):
        for change in (dict(w=True), dict(space=False), dict(ctrl=True)):
            rows = self.rows.copy()
            rows[3] = dict(rows[3], **change)
            self.assertNotIn("起飞后积分米", self.check_target(rows))
        self.rows[1]["calibrate_result"] = "下探中止"
        self.assertNotIn("起飞后积分米", self.check_target(self.rows))


def sample():
    rows = [dict(t=0., event=BEGIN), dict(t=1., calibrate_result="下探已触地"),
            dict(t=1.5, event=START), dict(t=2., event=END)]
    for i in range(25):
        t = 2.+i/2
        rows.append(dict(t=t, x=i*6., y=0., region="xysg", owner_pitch_px=80,
                         w=True, space=False, ctrl=False, located_fix=True, position_present=True))
        if i in (12, 22):
            rows.append(dict(t=t, visual_height=65., visual_confidence=.8,
                             visual_gated=None, visual_horizon=.3))
    return rows


class CalibrationResponseTests(unittest.TestCase):
    def test_two_readings_one_command(self):
        counts = audit(sample(), "xysg")
        self.assertEqual((counts["有严筛后测的回升"], counts["严筛估高数"]), (1, 2))

    def test_discard_after_action_or_reset(self):
        for fields in (dict(space=True), dict(ctrl=True), dict(event="重启定位"),
                       dict(located_fix=False), dict(position_present=False),
                       dict(event="新芽山谷 第 2/3 段结束")):
            with self.subTest(fields=fields):
                rows = sample()
                rows[8].update(fields)
                counts = audit(rows, "xysg")
                self.assertEqual(counts["观察截断且无后测"], 1)
                self.assertEqual(counts["严筛估高数"], 0)

    def test_gap_or_early_stop_is_not_a_complete_window(self):
        rows = sample()
        for seq in (rows[:9], rows[:9]+rows[14:]):
            self.assertEqual(audit(seq, "xysg")["观察截断且无后测"], 1)
        no_height = [r for r in rows if "visual_height" not in r]
        self.assertEqual(audit(no_height, "xysg")["完整窗口无后测"], 1)

    def test_delayed_probe_attachment_cuts_off_later_measurements(self):
        for t, expected in ((1., 2), (3., 0), (9., 1)):
            rows = sample()+[dict(t=t, probe_burst="d", frames=[])]
            self.assertEqual(audit(rows, "xysg")["严筛估高数"], expected)

    def test_time_reversal_is_not_reordered_into_a_response(self):
        rows = sample()
        rows[7], rows[8] = rows[8], rows[7]
        with self.assertRaises(ValueError):
            audit(rows, "xysg")

    def test_no_orphan_or_cross_calibration_pair(self):
        rows = sample()
        self.assertEqual(audit(rows[1:], "xysg")["结果缺起始提示"], 1)
        for fields in (dict(event=BEGIN), dict(event="传送脱困"), dict(event=END)):
            seq = rows[:2]+[dict(t=1.25, **fields)]+rows[2:]
            self.assertEqual(audit(seq, "xysg")["未匹配回升"], 1)
        self.assertFalse(audit(rows[2:], "xysg"))

    def test_aborted_probe_has_its_own_command_and_cap(self):
        for drop, capped in ((14., 1), (14.1, 0), (None, 0)):
            rows = sample()
            rows[1].update(calibrate_result="下探中止", calibrate_drop_m=drop)
            self.assertEqual(audit(rows, "xysg")["未匹配回升"], 1)
            rows[2:4] = [dict(t=2., event="落地校准中断：已降 1 秒，回升 10 米")]
            counts = audit(rows, "xysg")
            self.assertEqual(counts["已匹配回升提示"], 1)
            self.assertEqual(counts["中止分支下降量不超过14"], capped)

