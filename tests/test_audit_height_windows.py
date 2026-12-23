import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from tools.spatial.audit_height_windows import (
    camera_overlap, camera_spans, compare_windows, describe, pair_index, pair_summary, point_diagnostics,
)
from tools.spatial.segment_audit import command_copy


def samples():
    rows = [dict(t=2, frame=0, target=1)]
    for t, x in enumerate((-35, -28, 0, 31, 33, 55, 70, 71, 90, 111, 113)):
        rows.append(dict(t=t, x=x, y=0, w=True, region="xysg", located_fix=True))
    return rows


def windows(rows):
    return [passes for _, passes in compare_windows(rows, [(-50,0), (0,0), (120,0)], 2, 1)]


class HeightWindowsTests(unittest.TestCase):
    def flight(self):
        rows = samples()
        for r in rows[1:]:
            r.update(type="flight", position_present=True, height_integral=50.,
                     ctrl=False, space=False)
        return rows

    def diagnostics(self, rows):
        return point_diagnostics(rows, [(-100,0), (0,0), (140,0)], 2, 1)

    def test_camera_measurement_ends_before_pitch_and_preserves_full_gap(self):
        anchor, start = self.flight()[:2]
        level = dict(t=3.67, level_down_px=3000, level_elapsed_s=3.672)
        pitch = dict(t=4.01, event="按录制时的视角低头 80 像素")
        gaps, counts = self.diagnostics([anchor, start, level, pitch, dict(start, t=4.19, x=-20)])
        self.assertEqual(gaps[0]["seconds"], 4.19)
        self.assertEqual(gaps[0]["camera"], dict(overlap=3.66, pitch=True, unknown=False))
        for offset in (1481., 3000.):
            cams = camera_spans([dict(level, t=level["t"]+offset)])
            self.assertEqual(camera_overlap(cams, offset, offset+4.19)["overlap"], 3.66)
        self.assertFalse(counts)

    def test_overlapping_levels_are_clipped_and_not_added_twice(self):
        cams = camera_spans([dict(t=t, level_down_px=1, level_elapsed_s=3.) for t in (5., 6.)])
        self.assertIsNone(camera_overlap(cams, 7., 9.))
        result = camera_overlap(cams, 3., 5.5)
        self.assertAlmostEqual(result["overlap"], 2.49, delta=.011)

    def test_unknown_duration_does_not_estimate_wait_or_bind_later_pitch(self):
        for elapsed in (True, -1., None, 0., float("nan"), 100.):
            cams = camera_spans([dict(t=2, w=True), dict(t=4, level_down_px=1, level_elapsed_s=elapsed),
                                 dict(t=5, w=True), dict(t=6, event="按录制时的视角低头 60 像素")])
            self.assertEqual(camera_overlap(cams, 2., 5.), dict(overlap=0, pitch=False, unknown=True))
            self.assertIsNone(camera_overlap(cams, 5., 7.))

    @patch("tools.spatial.audit_height_windows.replay_pair", return_value="可复算")
    def test_camera_pair_rejects_straddling_and_recovery(self, replay):
        cams = camera_spans([dict(t=3, level_down_px=1, level_elapsed_s=1.),
                             dict(t=3.8, event="按录制时的视角低头 90 像素")])
        pairs = [(None, dict(t=t, dt=dt)) for t, dt in
                 ((1.9,.5), (2.,.5), (3.6,.5), (4.,2.5), (4.5,.5))]
        self.assertEqual(pair_summary(pairs, (0., 5.), cameras=cams),
                         {"可复算": 2, "跨放平或恢复俯角": 3})
        self.assertEqual(replay.call_count, 2)

    def test_time_cutoff_and_rejected_fix_have_different_reasons(self):
        for change, reason in ((dict(t=23), "超出目标时间窗"),
                               (dict(located_fix=False), "有坐标但定位未采信"),
                               (dict(position_present=False), "有坐标但定位未采信"),
                               (dict(x=None), "坐标缺失或无效")):
            rows = self.flight()
            rows[7].update(change)
            rejected = {}
            reports = dict(compare_windows(rows, [(-50,0),(0,0),(120,0)], 2, 1, rejected=rejected))
            self.assertFalse(reports[33,71])
            self.assertEqual(rejected[33,71][0]["reason"], reason)

    def test_vertical_plan_keeps_full_gap_and_offsets(self):
        anchor, start = self.flight()[:2]
        plan = dict(t=.1, event="视觉测高 91 米偏高，下降 4.0 秒")
        press = dict(start, t=.4, ctrl=True, w=False)
        end = dict(start, t=4.7, x=-25)
        gaps, counts = self.diagnostics([anchor, start, plan, press, end])
        self.assertEqual(gaps, [dict(seconds=4.7, offsets=(-35., -25.),
                                     command="悬停下降指令，计划 4.0 秒")])
        self.assertFalse(counts)
        self.assertNotIn("4.0 秒", self.diagnostics([anchor, start, press, plan, end])[0][0]["command"])

    def test_replay_notice_is_after_key_and_can_be_before_waypoint(self):
        anchor, start = self.flight()[:2]
        press = dict(start, t=.3, space=True)
        plan = dict(t=5.4, event="照主人录制爬升 5.0 秒（3/9）")
        end = dict(start, t=5.8, x=-5)
        gaps, _ = self.diagnostics([anchor, start, press, plan, end])
        self.assertEqual(gaps[0]["command"], "前进爬升指令，计划 5.0 秒")
        self.assertEqual(gaps[0]["offsets"], (-35., -5.))
        for extra in ([dict(plan, t=.1), press], [press, dict(plan, event="照主人录制下降 5.0 秒（3/9）")],
                      [press, dict(press, t=.5), plan], [press, dict(t=2, probe=True), plan]):
            summary = self.diagnostics([anchor, start, *extra, end])[0]
            self.assertNotIn("5.0 秒", summary[0]["command"])

    def test_no_pairing_over_invalid_fix_or_across_visits(self):
        anchor, start = self.flight()[:2]
        end = dict(start, t=5, x=-15)
        for change in (dict(region="fls"), dict(located_fix=False), dict(x=float("nan")),
                       dict(position_present=False)):
            rows = [anchor, start, dict(start, t=1, **change), end]
            self.assertFalse(self.diagnostics(rows)[0])
        self.assertFalse(self.diagnostics([anchor, start, dict(end, y=45)])[0])
        self.assertFalse(self.diagnostics([anchor, start, dict(end, t=70), dict(anchor,t=71)])[0])
        self.assertEqual(self.diagnostics([start, end]), ([], None))

    def test_repeated_missing_and_sparse_are_distinct(self):
        anchor, start = self.flight()[:2]
        seq = [anchor, *(dict(start, t=t) for t in range(4)),
               *(dict(start, t=t, x=None, y=None, located_fix=False) for t in range(4, 8)),
               dict(start, t=8), dict(start, t=11, x=5)]
        gaps, counts = self.diagnostics(seq)
        self.assertEqual(counts, {"still": 1, "lost": 1})
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["command"], "未见升降按键副本")

    def test_short_gap_not_promoted_by_command_time(self):
        anchor, start = self.flight()[:2]
        rows = [anchor, start, dict(start, t=.3, space=True), dict(start, t=1.6, x=-7)]
        self.assertFalse(self.diagnostics(rows)[0])

    def test_copy_requires_full_state_and_new_vertical_key(self):
        origin = self.flight()[5]
        press = dict(origin, t=4.1, ctrl=True)
        self.assertTrue(command_copy(origin, press))
        for change in (dict(height_integral=52.), dict(x=34.), dict(ctrl=False),
                       dict(t=3.), dict(t=6.), dict(space=None)):
            self.assertFalse(command_copy(origin, dict(press, **change)))
        self.assertFalse(command_copy(origin, dict(press, extra=1)))

    def test_same_timestamp_press_is_not_a_second_position(self):
        rows = self.flight()
        rows.insert(6, dict(rows[5], ctrl=True))
        result, = windows(rows)[1]
        self.assertEqual(result["fixes"], 3)
        self.assertEqual(result["context"]["command_samples"]["降"], 1)
        self.assertEqual(result["context"]["command_copies"], 1)

    def test_press_cannot_extend_measurement_window(self):
        rows = self.flight()
        rows.insert(8, dict(rows[7], t=6.4, space=True))
        rows.append(dict(t=6.2, visual_height=92, visual_gated=None))
        result, = windows(rows)[1]
        self.assertEqual((result["fixes"], result["valid"]), (3, 0))
        self.assertEqual(result["context"]["trailing_commands"], {"升": 1})
        self.assertIn("未延长测高区间", describe(result))

    def test_copy_cannot_bridge_a_gap_or_merge_local_heights(self):
        rows = self.flight()
        rows[7]["t"] = 6.9
        rows.insert(7, dict(rows[6], t=5.5, ctrl=True))
        rows.extend(dict(t=t, visual_height=h, visual_gated=None)
                    for t,h in ((4.5,81.),(5.2,120.),(6.1,95.)))
        rejected = {}
        reports = dict(compare_windows(rows, [(-50,0),(0,0),(120,0)], 2, 1, rejected=rejected))
        self.assertFalse(reports[33,71])
        first, second = rejected[33,71]
        self.assertEqual((first["reason"],first["interval"]), ("定位间隔过长",1.9))
        self.assertEqual(first["pending_commands"], {"降":1})
        self.assertEqual(first["visual_m"], (81.,81.))
        self.assertEqual(second["reason"], "缺少连续入口")
        self.assertEqual(second["valid"], 0)
        self.assertEqual(sum(v["fixes"] for v in rejected[33,71]), 3)
    def test_pair_index_never_substitutes_another_run(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            for name, run in (("a", "one"), ("b", "two"), ("c", None)):
                (folder/f"{name}.json").write_text(json.dumps({"run":run}))
            (folder/"partial.json").write_text("{")
            self.assertEqual([p.stem for p, _ in pair_index(folder, "one")], ["a"])

    @patch("tools.spatial.audit_height_windows.replay_pair", return_value="已复算")
    def test_both_ends_must_be_inside_the_same_pass(self, replay):
        reports = windows(samples())[1]
        interval = reports[0]["context"]["fix_interval"]
        self.assertEqual(interval, (4, 6))
        pairs = [(None, dict(t=t, dt=d)) for t, d in
                 ((4.2, .5), (6.3, .5), (5.0, .999), (5.999, .5),
                  (5.2, .6), (3, 1), (8, 1), (5, 0), (None, 1), (5, float("nan")))]
        self.assertEqual(pair_summary(pairs, interval), {"跨界或边界不明":4, "已复算":1})
        replay.assert_called_once()

    @patch("tools.spatial.audit_height_windows.estimate")
    def test_gating_missing_files_and_repeated_image_are_not_fit_failures(self, fit):
        with TemporaryDirectory() as root:
            path = Path(root)/"example.json"
            data = dict(t=5, dt=.6, distance=3., usable=True, heading_stable=True,
                        leveled=True, mounted=True, baseline_qualified=True, current_qualified=True)
            def summary(**changes):
                return pair_summary([(path, dict(data, **changes))], (4., 6.))
            self.assertEqual(summary(usable=False), {"原条件未满足":1})
            self.assertEqual(summary(heading_stable=None), {"条件缺失或矛盾":1})
            self.assertEqual(summary(distance=40.), {"条件缺失或矛盾":1})
            self.assertEqual(summary(), {"图像不可用":1})
            im = np.zeros((360, 640), np.uint8)
            for suffix in ("a", "b"):
                cv2.imencode(".png", im)[1].tofile(Path(root)/f"example_{suffix}.png")
            self.assertEqual(summary(), {"画面不匹配或重复":1})
            fit.assert_not_called()
            cv2.imencode(".png", im+25)[1].tofile(Path(root)/"example_b.png")
            fit.return_value = None
            self.assertEqual(summary(), {"离线拟合无解":1})
            fit.return_value = object()
            self.assertEqual(summary(), {"离线拟合有解":1})

    def test_no_import_from_adjacent_windows_or_coverage(self):
        rows = samples()
        for r in rows:
            if 4 <= r["t"] <= 6:
                r.update(replay_visual_height=90, space=False, ctrl=False)
        rows.extend([dict(t=3, visual_height=100, visual_gated=None),
                     dict(t=4, visual_height=50, visual_gated="定位异常"),
                     dict(t=5, visual_miss="方向变化"),
                     dict(t=7, visual_height=75, visual_gated=None)])
        (before,), (inside,), (after,) = windows(rows)
        self.assertEqual(before["context"]["visual_m"], (100, 100))
        self.assertEqual(after["context"]["visual_m"], (75, 75))
        self.assertIsNone(inside["context"]["visual_m"])
        self.assertEqual(inside["context"]["report_m"], (90, 90))
        self.assertEqual(inside["context"]["report_samples"], 3)
        self.assertEqual(inside["gaps"]["distinct_times"], 0)
        self.assertEqual(inside["visual_miss"], {"方向变化": 1})
        self.assertIn("有效估高 0 次", describe(inside))

    def test_missing_fields_and_commands_are_not_motion(self):
        rows = samples()
        rows[5].update(ctrl=True, space=False)
        rows[6].update(ctrl=False, space=True)
        rows.extend([dict(t=5, level_down_px=30), dict(t=6.1, level_down_px=20)])
        (inside,) = windows(rows)[1]
        context = inside["context"]
        self.assertEqual(context["command_samples"], {"升": 1, "降": 1, "未知": 1})
        self.assertEqual(context["leveling"], 1)
        self.assertEqual(context["report_fields"], 0)
        self.assertIn("无字段", describe(inside))
        self.assertIsNone(context["visual_m"])

    def test_bad_fix_rejects_only_affected_pass(self):
        rows = samples()
        rows[6]["located_fix"] = False
        self.assertEqual([len(p) for p in windows(rows)], [1, 0, 1])

    def test_invalid_estimates_are_not_report_samples(self):
        rows = samples()
        for r, value in zip(rows[5:8], (None, float("inf"), -5)):
            r["replay_visual_height"] = value
        (inside,) = windows(rows)[1]
        self.assertEqual(inside["context"]["report_fields"], 3)
        self.assertIsNone(inside["context"]["report_m"])
        self.assertIn("有值 0/3", describe(inside))
