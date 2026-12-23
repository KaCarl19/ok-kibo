"""按实测快捷编号位置反推展开行。合成数据不读游戏；本机样本测试需手动开启。"""
import os
import unittest
from pathlib import Path

import numpy as np

from src.kibo import card_menu as cm

SAMPLE = Path("user_data/ai_control/shot_7651589176867438716203067475.png")


class LayoutRowTest(unittest.TestCase):
    def test_measured_badges_pick_the_unique_layout(self):
        for selected in range(1, 6):
            with self.subTest(selected=selected):
                rows = tuple(top + (1 if i % 2 else -1) for i, top in enumerate(cm.expected_rows(selected)))
                self.assertEqual(cm.spacing_row(rows), selected)

    def test_partial_or_off_layout_badges_give_nothing(self):
        self.assertIsNone(cm.spacing_row(()))
        self.assertIsNone(cm.spacing_row(cm.expected_rows(1)[:4]))
        self.assertIsNone(cm.spacing_row((320, 460, 600, 700, 820)))

    @unittest.skipUnless(SAMPLE.is_file() and os.environ.get("KIBO_LOCAL_SAMPLES"), "本机样本测试需设置 KIBO_LOCAL_SAMPLES")
    def test_local_sample_reads_all_five(self):
        import logging
        import cv2
        from onnxocr.onnx_paddleocr import ONNXPaddleOcr

        logger = logging.getLogger("card_sample")
        logger.disabled = True
        ocr = ONNXPaddleOcr(use_angle_cls=False, use_npu=False, use_openvino=True, logger=logger).ocr
        frame = cv2.imdecode(np.fromfile(SAMPLE, np.uint8), cv2.IMREAD_COLOR)
        read = cm.inspect_menu(frame, ocr)
        self.assertEqual(read.selected, 1)
        self.assertEqual(read.counts, (301, 184, 412, 658, 17))
        checked = cm.verify_menu(frame, ocr)
        self.assertEqual(checked.counts, read.counts)
        self.assertTrue(checked.excluded_rows[4])
        self.assertFalse(checked.can_probe(1))
        self.assertIsNone(checked.wheel)


if __name__ == "__main__":
    unittest.main()
