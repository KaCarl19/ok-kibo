import contextlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.tasks.KiboRouteTask import KiboRouteTask


class HeightDiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.task = SimpleNamespace(frame=np.zeros((90,160,3),np.uint8), _pressed=set(),
                                    _camera_leveled=True, _vh_dumps=200, _vh_logged=100.,
                                    _recorder=SimpleNamespace(flight=lambda **v: self.events.append(v)))
        self.sample = SimpleNamespace(located=True, x=10., y=10., m_per_px=1., mounted=True,
                                      heading=30., region="xysg")

    def tick(self, t, x=10., **changes):
        vars(self.sample).update(x=x, **changes)
        with patch("src.tasks.KiboRouteTask.time.monotonic", return_value=100.+t):
            return KiboRouteTask._visual_height_tick(self.task,self.sample)

    def test_previous_unqualified_is_not_excess_speed(self):
        self.task._pressed.add("space")
        self.tick(0)
        self.task._pressed.clear()
        with patch("src.kibo.visual_height.estimate") as estimate:
            self.tick(.6, 13.)
            estimate.assert_not_called()
        self.assertEqual(self.events, [dict(visual_wait="首帧"),dict(visual_miss="前帧条件不符")])
        self.assertEqual(self.task._vh_why, {"前帧条件不符":1})

    def test_nothing_is_left_on_the_disk(self):
        """以前每趟存两百对画面给调参用，在玩家电脑上只涨不清（主人的机器上攒到 1.9 GB）。原始帧 wall.bin 里都有。"""
        del self.task._vh_dumps
        with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder), patch("src.kibo.visual_height.estimate", return_value=None) as estimate:
            self.tick(0)
            self.tick(.6, 13.)
            estimate.assert_called_once()
            self.assertEqual([], list(Path(folder).rglob("*")))

    def test_wait_is_rate_limited_and_throttle_is_not_a_miss(self):
        self.tick(0, located=False)
        self.tick(.2)
        self.tick(1.1)
        self.tick(1.2,located=True)
        self.tick(1.4,12.)
        self.assertEqual(self.events,[dict(visual_wait=k) for k in ("无定位","无定位","首帧")])

    def test_missing_heading_and_motion_conditions(self):
        self.tick(0,heading=None)
        self.tick(1,12.)
        self.tick(2,12.)
        self.tick(3,55.)
        self.tick(4,52.)
        self.assertEqual([v["visual_miss"] for v in self.events[1:]],
                         ["缺方向参照","位移过小","位移过大","缺方向参照"])

    def test_direction_reference_does_not_cross_a_discontinuity(self):
        for reason in ("定位丢失", "换区", "超时", "时间倒退", "跳点", "升降", "节流升降", "节流转镜"):
            with self.subTest(reason=reason), patch("src.kibo.visual_height.estimate", return_value=None) as estimate:
                self.setUp()
                self.tick(0, heading=None)
                self.tick(.6, 13.)
                self.assertIsNotNone(self.task._vh_dir)
                t, x = 1.2, 13.
                if reason == "定位丢失":
                    self.tick(.7, located=False)
                    self.tick(t, x, located=True)
                elif reason == "换区":
                    self.tick(t, x, region="fls")
                elif reason in ("超时", "时间倒退"):
                    t = 5. if reason == "超时" else .5
                    self.tick(t, x)
                elif reason == "跳点":
                    x = 300.
                    self.tick(t, x)
                elif reason == "节流转镜":
                    self.tick(1.2, 16., heading=0.)
                    self.tick(1.3, 16., heading=90.)
                    t, x = 1.8, 19.
                    self.tick(t, x, heading=None)
                else:
                    self.task._pressed.add("space")
                    self.tick(.75 if reason == "节流升降" else 1.2, x)
                    self.task._pressed.clear()
                    t, x = 1.8, 15.
                    self.tick(t, x)
                self.assertIsNone(self.task._vh_dir)
                estimate.reset_mock()
                self.tick(t+.6, x+3.)
                estimate.assert_not_called()
                self.assertEqual(self.events[-1], dict(visual_miss="缺方向参照"))
                self.tick(t+1.2, x+6.)
                estimate.assert_called_once()

    def test_submetre_noise_does_not_create_a_direction_reference(self):
        with patch("src.kibo.visual_height.estimate", return_value=None) as estimate:
            self.tick(0, heading=None)
            self.tick(.6, 10.61)
            self.assertIsNone(self.task._vh_dir)
            self.assertEqual(self.task._vh_prev[1], 10.)
            self.tick(1.2, 11.22)
            estimate.assert_not_called()
            self.assertIsNotNone(self.task._vh_dir)
            self.tick(1.8, 13.)
            estimate.assert_called_once()

    def test_valid_turn_replaces_direction_instead_of_reusing_old_straight_line(self):
        with patch("src.kibo.visual_height.estimate", return_value=None) as estimate:
            self.tick(0, heading=None)
            self.tick(.6, 13.)
            self.tick(1.2, 13., y=7.)
            self.assertEqual(self.events[-1], dict(visual_miss="方向变化"))
            estimate.assert_not_called()
            self.tick(1.8, 13., y=4.)
            estimate.assert_called_once()

    def test_estimator_failure_no_result_and_filtered_value_are_distinct(self):
        self.tick(0)
        value = SimpleNamespace(meters=43.,confidence=.9,horizon=.5)
        with patch("src.kibo.visual_height.estimate", side_effect=[None,ValueError(),value]):
            self.tick(.6,13.)
            self.tick(1.2,16.)
            self.tick(1.8,19.)
        self.assertEqual(self.events[1:3], [dict(visual_miss="画面无法估计"),dict(visual_miss="估计异常")])
        self.assertEqual(self.events[3]["visual_height"],43.)
        self.assertEqual(self.events[3]["visual_gated"],"无飞行参照")
        self.assertNotIn("visual_miss",self.events[3])

    def test_diagnostic_io_failure_does_not_interrupt_tracking(self):
        self.task._recorder.flight = Mock(side_effect=OSError())
        self.tick(0)
        self.tick(1,13.,heading=90.)
        self.assertEqual(self.task._vh_why, {"方向变化":1})
        self.assertEqual(self.task._vh_prev[1],13.)
