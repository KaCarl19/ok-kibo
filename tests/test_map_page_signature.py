"""地图菜单身份只读核对。正文地名不能伪造当前区域。"""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np

from src.kibo import mesh_station as station
from src.kibo.patrol_mesh.apc_flight import Hold


def box(name, x=12, y=10, width=92, height=22):
    return NS(name=name, x=x, y=y, width=width, height=height)


def page(*extra):
    image = np.zeros((720, 1280, 3), np.uint8)
    boxes = [box("冒险地图·新芽山谷")]
    boxes.extend(extra)
    return image, boxes


class MapPageSignatureTests(unittest.TestCase):
    def test_title_and_bottom_switch_are_stable(self):
        image, boxes = page(box("世界地图", 1110, 660, 100, 24))
        self.assertEqual(station.map_page_signature(image, boxes),
                         ("冒险地图·新芽山谷", True, ()))

    def test_body_region_is_not_current_region(self):
        image, boxes = page(box("弗利斯城邦", 600, 300))
        self.assertEqual(station.map_page_signature(image, boxes)[0], "冒险地图·新芽山谷")

    def test_rejects_bad_title_or_conflict(self):
        cases = (
            [box("冒险地")],
            [box("冒险地图·新芽")],
            [box("冒险地图·新芽山谷·弗利斯城邦")],
            [box("冒险地图·新芽山谷"), box("世界地图", 700, 300)],
            [box("冒险地图·新芽山谷"), box("传送", 1030, 650, 90, 24)],
            [box("冒险地图·新芽山谷"), box("确定", 500, 300)],
        )
        for boxes in cases:
            with self.subTest(boxes=[b.name for b in boxes]):
                with self.assertRaises(ValueError):
                    station.map_page_signature(np.zeros((720, 1280, 3), np.uint8), boxes)

    def test_title_fragments_must_share_a_line(self):
        image = np.zeros((720, 1280, 3), np.uint8)
        with self.assertRaises(ValueError):
            station.map_page_signature(image, [box("冒险", 12), box("地图", 150)])

    def test_gap_is_still_the_original_hold_without_a_review(self):
        image, boxes = page(box("相邻标记", 203))
        for index in (None, 0, 3, True, "1", 2.):
            with self.subTest(index=index), self.assertRaises(Hold) as caught:
                station.map_page_signature(image, boxes, review_index=index)
            self.assertIs(type(caught.exception), Hold)
            self.assertEqual(str(caught.exception), "地图标题位置冲突")
            self.assertNotIn("map_row_v1", vars(caught.exception))

    def test_gap_brackets_the_actual_rejected_pair(self):
        for scale in (1, 2, 3):
            image = np.zeros((720*scale, 1280*scale, 3), np.uint8)
            for gap in (-4, -3, 20, 21):
                first = box("冒险", 12*scale, 10*scale, 54*scale, 20*scale)
                other = box("地图", (66+gap)*scale, 10*scale, 54*scale, 20*scale)
                if gap in (-3, 20):
                    self.assertEqual(station.map_page_signature(
                        image, [first, other], review_index=1)[0], "冒险地图")
                    continue
                with self.assertRaises(Hold) as caught:
                    station.map_page_signature(image, [other, first], review_index=2)
                detail = caught.exception.map_row_v1
                self.assertEqual(detail, dict(frame=2, count=2, pair=1, step=round(gap/2),
                                              side=int(gap > 0), bands=[0, (66+gap)//64], complete=[False, False]))

    def test_gap_counter_is_bounded_after_sorting(self):
        image = np.zeros((720, 1280, 3), np.uint8)
        row = [box("字", 8+i*10, 2, 10, 2) for i in range(12)]
        row.append(box("非标题内容", 360, 2, 1, 2))
        with self.assertRaises(Hold) as caught:
            station.map_page_signature(image, row[::-1], review_index=1)
        self.assertEqual(caught.exception.map_row_v1, dict(
            frame=1, count=8, pair=7, step=100, side=1, bands=[1, 5], complete=[False, False]))

    def test_missing_diagnostic_never_replaces_original_refusal(self):
        class ReadOnly(Hold):
            def __setattr__(self, name, value):
                raise RuntimeError("cannot assign")
        image, boxes = page(box("相邻标记", 203))
        with patch.object(station, "Hold", ReadOnly), self.assertRaisesRegex(Hold, "地图标题位置冲突"):
            station.map_page_signature(image, boxes, review_index=1)
