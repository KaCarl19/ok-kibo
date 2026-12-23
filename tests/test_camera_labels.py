import unittest
from pathlib import Path

import cv2
from src.kibo.camera_check import horizon

SAMPLES = {
    "shot_40670628206434416287115172640.png": "下俯",
    "shot_16566517200987440655931206576.png": "下俯",
    "shot_68966531957765145382263212639.png": "下俯",
    "shot_35515111406986990562058649662.png": "下俯",
    "shot_64134174872928101375274066206.png": "下俯",
    "shot_31301502777644488748573449161.png": "水平",
    "shot_33169094923642266147173415009.png": "水平",
    "shot_43796569452127503841425930074.png": "水平",
    "shot_65938614230728286574957477498.png": "水平",
    "shot_26746137543723045352154536745.png": "水平",
    "shot_36623607619131520592160730509.png": "上仰",
    "shot_62501367993465400095391650209.png": "上仰",
    "shot_67801602842934202838970769647.png": "下俯",
    "shot_17582016710743234125457117425.png": "水平",
    "shot_19052004111593802982795993397.png": "水平",
    "shot_55737273205099350060317225180.png": "水平",
    "shot_64856048839706039699461130099.png": "水平",
    "shot_28372166152522511868588779754.png": "水平",
    "shot_3200667949869476622472094911.png": "上仰",
}


class CameraLabels(unittest.TestCase):
    def test_local_labels(self):
        for name, expected in SAMPLES.items():
            with self.subTest(name=name):
                path = Path(__file__).resolve().parents[1] / "user_data/ai_control" / name
                if not path.exists():
                    self.skipTest("未提供本地截图")
                result = horizon(cv2.imread(str(path)))
                actual = "水平"
                if result.row is not None and result.confidence >= .65:
                    if result.row < .25:
                        actual = "下俯"
                    elif result.row > .6:
                        actual = "上仰"
                self.assertEqual(actual, expected)

    def test_xysg_canopy_centers(self):
        from src.kibo.terrain import canopy_extra
        for center in ((2616,3158),(2296,3700)):
            self.assertEqual(canopy_extra("xysg", *center), 30)
        self.assertEqual(canopy_extra("xysg", 2844,2638), 0)

    def test_temple_clearance(self):
        from src.kibo.no_go import zones
        zone, = [z for z in zones("xysg", .3) if z.observed_building]
        self.assertTrue(zone.crosses((2500,2638),(3200,2638)))
        self.assertFalse(zone.crosses((2500,2850),(3200,2850)))

    def test_cruise_moves_are_bounded_and_vertical_keys_suspend(self):
        from unittest.mock import Mock, patch
        from src.kibo.camera_check import Horizon
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = Mock()
        task.config = {"视角放平(像素)": 800}
        task._holding = True
        task._pressed = {"ctrl"}
        with patch("src.kibo.camera_check.horizon", return_value=Horizon(.05,.82)):
            KiboRouteTask._cruise_camera(task)
            task.next_frame.assert_not_called()
            task._pressed.clear()
            KiboRouteTask._cruise_camera(task)
        # 判为俯视时改做一次绝对放平，不再逐步上抬（2026-12-08）
        task._child.call.assert_not_called()
        task._level_camera.assert_called_once()
        self.assertEqual(task._recorder.flight.call_count, 1)
