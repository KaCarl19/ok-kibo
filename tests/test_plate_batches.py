"""名牌分区并读仍然按画面原顺序合并，不复用跨帧结果。"""
from concurrent.futures import ThreadPoolExecutor
from threading import get_ident
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from src.kibo.battle import hud
from tests.test_battle_hud import world


def crowded(seed=12, count=100):
    frame = world(seed, True).img
    for i in range(count):
        x, y = 430 + 106 * (i % 12), 168 + 59 * (i // 12)
        cv2.putText(frame, "86", (x, y), 0, .66, (237, 239, 245), 2, cv2.LINE_AA)
    return frame


class Regions(TestCase):
    def test_independent_regions_share_the_work_on_a_busy_frame(self):
        board = crowded()
        seen, origin = set(), get_ident()
        old = hud._levels

        def observe(*args):
            seen.add(get_ident())
            return old(*args)

        with patch.object(hud, "_levels", observe):
            hud.tags(board)
        self.assertIn(origin, seen)
        self.assertIn(len(seen), (2, 3, 4))

    def test_mask_reuses_scratch_channels_not_the_capture(self):
        a, b = crowded(1, 4), crowded(2, 8)
        colour = cv2.split
        buffers = []

        def split(image, *dst, **kw):
            got = colour(image, *dst, **kw)
            if image.shape[:2] == (hud.TAGS[3]-hud.TAGS[1], hud.TAGS[2]-hud.TAGS[0]):
                buffers.append(got)
            return got

        first, second = a.copy(), b.copy()
        with patch.object(cv2, "split", split):
            hud.tags(a)
            hud.tags(b)
        self.assertEqual(2, len(buffers))
        self.assertTrue(all(np.shares_memory(x, y) for x, y in zip(*buffers)))
        self.assertFalse(any(np.shares_memory(x, a) for x in buffers[0]))
        self.assertTrue(np.array_equal(first, a))
        self.assertTrue(np.array_equal(second, b))

    def test_equal_scores_do_not_change_order_and_calls_do_not_cross(self):
        images = [crowded(12+i, 87+i) for i in range(3)]
        # 返回同分时顺序影响后面的去重。所有结果必须和串行扫图次序严格相同。
        with patch.object(hud, "_levels", lambda *args: [(1, 1, 1., .77)]):
            first = [hud.tags(frame) for frame in images]
            for tags in first:
                self.assertGreater(len(tags), 40)
            with ThreadPoolExecutor(max_workers=3) as workers:
                actual = list(workers.map(hud.tags, images*3))
            self.assertEqual(first*3, actual)

    def test_one_region_failure_reaches_the_caller_instead_of_becoming_no_tags(self):
        board = crowded()
        me = get_ident()

        def late(*_):
            if get_ident() != me:
                raise ValueError("识图中断")
            return []

        with patch.object(hud, "_levels", late):
            with self.assertRaisesRegex(ValueError, "识图中断"):
                hud.tags(board)

    def test_overlapping_rare_plate_in_the_middle_of_the_clutter(self):
        screen = world(36, True).enemy(820, 420, wide=200, hp=1)
        screen.tag(860, 380, "Lv.31", name="", size=1.6)
        screen.special(860 - 9.6, 380 - 33.6, 104)
        extra = crowded(15)
        for start in (0, 570):
            screen.img[start:start+250] = extra[start:start+250]
        before = screen.img.copy()
        parts = hud.plates(screen.img)
        self.assertTrue(any(hud.special(screen.img, tag) for tag in parts))
        self.assertTrue(np.array_equal(screen.img, before))
