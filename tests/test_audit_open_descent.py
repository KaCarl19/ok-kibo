import unittest

from tools.spatial.audit_open_descent import audit, branch_evidence, crossing_pairs, followup


class SettleBranchTest(unittest.TestCase):
    def setUp(self):
        self.event = dict(t=4.7, event="下坡补降：视觉测高 86 米（主人附近 无读数，目标 28），下降 0.9 秒")
        self.end = dict(t=5., type="flight", open_settle_low=85.8, open_settle_target=28.,
                        open_settle_held=.921)

    def check(self, *rows, branch="未知", count=1):
        self.assertEqual(branch_evidence(rows, "xysg"), {(branch, "缺按键或前定位"): count})

    def after(self, *rows):
        return followup([self.event, self.end, *rows], 1, "xysg")

    @staticmethod
    def height(t, h):
        return dict(t=t, visual_height=h, visual_confidence=.7, visual_horizon=.4, visual_gated=None)

    def test_ignore_cross_action_and_late_frames(self):
        status, values = self.after(self.height(9, 7), self.height(14, 30), self.height(17, 28),
                                    self.height(17.1, 110))
        self.assertEqual(status, "末两次在目标上方 10 米内")
        self.assertEqual(values, ((14, 2), (17, 0)))

    def test_isolated_low_or_weak_evidence(self):
        self.assertEqual(self.after(self.height(14, 27), self.height(16, 25), dict(t=18))[0],
                         "末两次低于目标")
        for bad in (dict(visual_gated="定位异常"), dict(visual_confidence=.3), dict(t=14)):
            self.assertEqual(self.after(self.height(14, 27), dict(self.height(16, 25), **bad),
                                        dict(t=18))[0], "末段测高不足")

    def test_stop_on_interruption(self):
        for stop, status in ((dict(space=True), "窗口内再次升高指令"), (dict(ctrl=True), "其他动作截断"),
                             (dict(region="fls"), "定位或航段中断"), (dict(located=False), "定位或航段中断"),
                             (dict(event="新芽山谷 第 2/3 段结束"), "定位或航段中断")):
            self.assertEqual(self.after(dict(t=8, **stop), self.height(14, 50), self.height(17, 55)),
                             (status, ()))

    def test_incomplete_or_disordered_window(self):
        self.assertEqual(self.after(self.height(15, 38), self.height(16, 50))[0], "观察未满 12 秒")
        self.assertEqual(self.after(self.height(15, 38), self.height(14, 50)), ("时序异常", ()))
        self.assertEqual(self.after(self.height(15, 38), self.height(17, 50))[0], "末两次仍高出至少 10 米")

    def test_either_branch_with_or_without_still(self):
        self.check(self.event, dict(t=4.8, still=7), self.end, branch="下坡")
        text = self.event["event"].replace("下坡", "开阔地").replace("无读数", "37 米")
        self.check(dict(self.event, event=text, t=4.5), self.end, branch="开阔地")

    def test_refusal_and_unmatched_events_are_not_success(self):
        reject = dict(t=4.8, event="开阔地补降未触发原因（近 1 分钟）：障碍或地形")
        self.check(reject, self.end)
        self.assertFalse(branch_evidence([reject, self.event], "xysg"))
        self.check(self.end)

    def test_ambiguous_rounded_duration_or_duplicate_booking(self):
        other = dict(self.event, t=4.8, event=self.event["event"].replace("下坡", "开阔地"))
        self.check(self.event, other, self.end)
        self.check(self.event, self.end, dict(self.end, t=5.1), count=2)

    def test_stale_reordered_or_interrupted_pair(self):
        for t in (4.49, 5.01, None, float("nan")):
            self.check(dict(self.event, t=t), self.end)
        for mid in (dict(t=4.6, still=1), dict(t=4.8, w=True), dict(t=4.8, level_down_px=1)):
            self.check(self.event, mid, self.end)
        self.check(self.end, self.event)

    def test_same_duration_but_wrong_height_or_target(self):
        for edit in (dict(open_settle_target=30), dict(open_settle_low=87),
                     dict(open_settle_held=.81), dict(open_settle_low=True)):
            self.check(self.event, dict(self.end, **edit))


class OpenDescentTest(unittest.TestCase):
    def setUp(self):
        self.pre = dict(type="flight", t=1., w=True, x=5, y=7, region="xysg",
                        position_present=True, located_fix=True, height_integral=90.,
                        space=False, ctrl=False, observed_heading=359, owner_pitch_px=10)
        self.key = dict(self.pre, t=1.3, w=False, ctrl=True)
        self.end = dict(type="flight", t=2.32, open_settle_held=1.)
        self.post = dict(self.pre, t=2.6, observed_heading=1)
        self.read = dict(type="flight", t=2.55, visual_height=70, visual_confidence=.8,
                         visual_gated=None, visual_horizon=23)

    def check(self, reason, *extra):
        counts, readings = audit([self.pre, self.key, self.end, *extra], "xysg")
        self.assertEqual(counts, {reason: 1})
        return readings

    def test_old_hover_and_event_only_do_not_count(self):
        rows = [self.pre, self.key, {"event": "开阔地补降：", "t": 2.3}, self.post]
        self.assertEqual(audit(rows, "xysg"), ({}, {}))

    def test_duration_must_be_valid_and_match(self):
        for held in (True, 0, float("nan")):
            self.end["open_settle_held"] = held
            self.assertFalse(self.check("无有效记账", self.post))
        self.end["open_settle_held"] = .2
        self.check("未匹配独立悬停降键", self.post)

    def test_key_copy_not_a_fix(self):
        self.check("待后定位", self.read)
        self.check("无独立后定位", dict(self.post, t=self.end["t"]))
        self.check("无独立后定位", dict(self.post, located_fix=False), self.post)
        self.check("无独立后定位", dict(self.post, region="fls"))
        self.check("返回后定位延迟", dict(self.post, t=6.6))

    def test_forward_ctrl_and_stale_commands(self):
        self.key["w"] = True
        self.check("未匹配独立悬停降键", self.post)
        self.key.update(w=False, x=7)
        self.check("未匹配独立悬停降键", self.post)

    def test_movement_and_camera(self):
        self.check("前后水平位移超限", dict(self.post, x=300))
        self.check("缺朝向或俯仰参照", dict(self.post, observed_heading=None))
        self.check("朝向或俯仰变化", dict(self.post, observed_heading=4))
        self.check("朝向或俯仰变化", dict(self.post, owner_pitch_px=11))
        self.assertEqual(self.check("位置接近仍待画面验证", self.read, self.post),
                         {"四秒内可能跨动作": 1})

    def test_interruption_and_reading_window(self):
        for other in (dict(level_down_px=123), dict(space=True, w=False), dict(probe=True, ctrl=True)):
            got = self.check("被其他动作截断", dict(other, t=2.4), self.read, self.post)
            self.assertEqual(got, {"下个动作前无可用后测": 1})
        got = self.check("位置接近仍待画面验证", dict(self.read, visual_gated="失效"),
                         self.post, dict(self.read, t=6.5))
        self.assertEqual(got, {"较晚读数仍需帧对": 1})
        self.check("时序异常", dict(self.post, t=2.1))

    def test_second_marker_cannot_reuse_first_command(self):
        counts, reads = audit([self.pre, self.key, self.end, dict(self.end, t=2.4)], "xysg")
        self.assertEqual(counts, {"被其他动作截断": 1, "缺按键或前定位": 1})
        self.assertEqual(sum(reads.values()), 2)

    def test_crossing_excludes_boundary_and_missing_times(self):
        groups = {1: [self.pre, self.key]}
        pairs = [(None, dict(t=t, dt=1.)) for t in (1.3, 2.3, float("nan"), True, 1.9)]
        self.assertEqual(list(crossing_pairs(groups, pairs)), [(1, *pairs[-1])])

    def test_crossing_counts_each_pair_once_and_resets_by_leg(self):
        pair = [(None, dict(t=3., dt=2.))]
        groups = {1: [self.pre], 2: [self.key]}
        self.assertFalse(list(crossing_pairs(groups, pair)))
        groups = {1: [self.pre, self.key, dict(self.pre, t=2.), dict(self.key, t=2.3)]}
        self.assertEqual(list(crossing_pairs(groups, pair)), [(1, *pair[0])])
