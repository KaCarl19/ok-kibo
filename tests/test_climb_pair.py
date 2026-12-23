import json
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo.route import fit_climb_pair
from src.tasks.KiboRouteTask import KiboRouteTask, SENSITIVITY


class ClimbPairTests(unittest.TestCase):
    def test_free_intercept_slope_uncertainty_and_paired_model(self):
        # 往返总前飞 6/14 秒（回程比去程短），截距 6，漂移 0.3，重复误差 ±0.5 秒。
        rows = [dict(trial="悬停基线", valid=True, held_seconds=6.1)]
        for trial, seconds in [("往返4", 6), ("往返8", 14)]:
            for error in (.5, -.5):
                rows.append(dict(trial=trial, valid=True, forward_seconds=seconds,
                                 held_seconds=6 + .3*seconds + error))
        # 起飞、地形共同偏移随轮次变化；第二对的乙无效，不能错配到第三对。
        for pair, offset in enumerate((1, 100, 2), 1):
            for trial, forward, climb, k in [("甲", 5.1, 5.1, 1), ("乙", 4.9, 4.9, 1.4)]:
                rows.append(dict(trial=trial, pair=pair, valid=(pair, trial) != (2, "乙"),
                                 forward_seconds=forward, climb_seconds=climb,
                                 held_seconds=offset + .3*forward + k*climb))
        result = fit_climb_pair(rows)
        self.assertAlmostEqual(result["drift_per_forward_second"], .3)
        self.assertAlmostEqual(result["drift_intercept_seconds"], 6)
        self.assertAlmostEqual(result["drift_residual_sd_seconds"], math.sqrt(.5))
        self.assertAlmostEqual(result["drift_per_forward_second_sd"], math.sqrt(.5)/8)
        self.assertAlmostEqual(result["k_forward"], 1.4)
        self.assertEqual(len(result["differences"]), 2)
        self.assertAlmostEqual(result["paired_sd"], 0)
        self.assertTrue(result["significant"])

    def test_insufficient_or_degenerate_trips(self):
        row = dict(trial="往返4", valid=True, forward_seconds=7, held_seconds=8)
        for rows in ([], [row], [row]*3, [row, row, dict(row, trial="往返8")],
                     [row, row, dict(row, trial="往返8", forward_seconds=float("nan"))]):
            result = fit_climb_pair(rows)
            self.assertEqual(result["drift_per_forward_second"], "不足")
            self.assertEqual(result["k_forward"], "不足")

        trips = [row, row, dict(row, trial="往返8", forward_seconds=15)]
        a = dict(trial="甲", valid=True, pair=1, forward_seconds=5, climb_seconds=5, held_seconds=6)
        b = dict(a, trial="乙", held_seconds=7)
        result = fit_climb_pair([*trips, a, b, dict(a, pair=2), dict(b, pair=2, climb_seconds=0)])
        self.assertEqual(result["drift_per_forward_second"], 0)
        self.assertEqual(result["differences"], [1])
        self.assertEqual(result["k_forward"], "不足")
        self.assertEqual(result["paired_sd"], "不足")

    def run_experiment(self, folder, *, bad_second_b=False, interrupt=False, miss_return=False, offset=0.):
        task = Mock()
        task.config = {SENSITIVITY: 10, "前进键": "w"}
        task._child = None
        task._holding = False
        task._last_takeoff_method = "双击"
        task._align_mount_camera.return_value = offset
        task._tap_interrupted = None
        task._landed.return_value = True
        task._in_combat.return_value = False
        s = SimpleNamespace(x=0., y=0., heading=0., region="fls", located=True, mounted=True, m_per_px=.3)
        clock = 0.
        b_count = 0

        def tap(key, duration, forward_only=False):
            nonlocal clock, b_count
            clock += duration
            if task._holding and key == "space":
                b_count += 1
                if bad_second_b and b_count == 2:
                    s.x += 80
                else:
                    s.y -= 80
                if interrupt:
                    task._tap_interrupted = clock
            elif task._holding or forward_only:
                s.y -= 33*duration
            return duration

        task._tap.side_effect = tap

        def forward(on):
            if on and not task._holding:
                task._forward_since = clock
            task._holding = on

        task._hold_forward.side_effect = forward
        task._descend_probe.side_effect = lambda *args: ("下探已触地", 7., s)
        nav = SimpleNamespace(state=lambda: s)
        path = Path(folder)/"climb_pair.json"
        with patch("src.tasks.KiboRouteTask.time.monotonic", side_effect=lambda: clock), patch(
                "src.tasks.KiboRouteTask.Path", return_value=path), patch(
                "src.tasks.KiboRouteTask.Navigator") as navigator:
            def fly_back(route, **kwargs):
                nonlocal clock
                hold = navigator.call_args.args[2]
                for duration in (1., 2.):
                    hold(True)
                    clock += duration
                    hold(True)  # 导航每帧重复发前进
                    hold(False)
                    clock += 5  # 停键读定位，不计入返程
                goal = route.waypoints[0]
                s.x, s.y = goal.x, goal.y + (100 if miss_return else 0)

            navigator.return_value.walk.side_effect = fly_back
            if interrupt or miss_return:
                with self.assertRaisesRegex(RuntimeError, "按键中断" if interrupt else "偏离本次起点"):
                    KiboRouteTask._climb_pair(task, nav, s)
            else:
                KiboRouteTask._climb_pair(task, nav, s)
        self.assertFalse(task._holding)
        return json.loads(path.read_text(encoding="utf8")), task

    def test_unknown_camera_offset_uses_arrow(self):
        with TemporaryDirectory() as tmp:
            result, task = self.run_experiment(tmp, offset=None)
        self.assertTrue(all(r["valid"] for r in result["samples"]))
        self.assertEqual(sum(abs(c.args[0]) == 1800 for c in task._pixels.call_args_list), 4)

    def test_actions_roundtrips_and_result(self):
        with TemporaryDirectory() as tmp:
            result, task = self.run_experiment(tmp)
        rows = result["samples"]
        self.assertEqual([r["trial"] for r in rows], [
            "悬停基线", "往返4", "甲", "乙", "往返8", "甲", "乙", "往返4", "甲", "乙", "往返8", "前进下降"])
        self.assertTrue(all(r["valid"] and r["start"] == [0, 0] for r in rows))
        for r in rows:
            if "return_seconds" in r:
                seconds = int(r["trial"][-1])
                self.assertEqual(r["return_seconds"], 3)
                self.assertEqual(r["forward_seconds"], seconds + 3)
                self.assertEqual(r["start"], r["end"])
        self.assertEqual(sum(abs(c.args[0]) == 1800 for c in task._pixels.call_args_list), 4)
        self.assertEqual(result["fits"]["ctrl_remaining_difference"], 0)
        self.assertEqual(result["fits"]["k_forward"], 1)

    def test_direction_failure_skips_only_bad_round(self):
        with TemporaryDirectory() as tmp:
            result, task = self.run_experiment(tmp, bad_second_b=True)
        rows = result["samples"]
        rejected, = [r for r in rows if not r["valid"]]
        self.assertEqual((rejected["trial"], rejected["pair"]), ("乙", 2))
        self.assertIn("方向", rejected["skip_reason"])
        self.assertEqual(rows[-1]["trial"], "前进下降")
        self.assertEqual(result["fits"]["differences"], [0, 0])
        self.assertIn("有效甲乙 2 对", task.log_info.call_args.args[0])

    def test_interrupted_forward_releases_and_saves_partial(self):
        with TemporaryDirectory() as tmp:
            result, _ = self.run_experiment(tmp, interrupt=True)
        self.assertEqual([r["trial"] for r in result["samples"]], ["悬停基线", "往返4", "甲"])
        self.assertEqual(result["fits"]["k_forward"], "不足")

    def test_missed_return_cannot_be_measured_as_drift(self):
        with TemporaryDirectory() as tmp:
            result, task = self.run_experiment(tmp, miss_return=True)
        self.assertEqual(task._descend_probe.call_count, 1)  # 仅悬停基线
        self.assertEqual(result["fits"]["drift_per_forward_second"], "不足")
