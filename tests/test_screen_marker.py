"""画面上特殊奇波头顶的标记。2026-12-23 实机：后面是一片白芦苇，拿连着绿草地的小地图图标去比，十几张一张都没认出来。"""
import unittest
from types import SimpleNamespace

import cv2
import numpy as np

from src.kibo import screen_marker
from tests.test_battle_play import marker


def field(kind, seed=1):
    """一张背景：白芦苇、暗的、草地、花的。"""
    rnd = np.random.default_rng(seed)
    base = {"芦苇": (205, 225, 245), "暗": (45, 40, 35), "草": (60, 140, 110), "水": (190, 150, 60)}[kind]
    rough = cv2.resize(rnd.normal(0, 1, (68, 120, 1)).astype(np.float32), (1920, 1080), interpolation=cv2.INTER_CUBIC)
    fine = cv2.GaussianBlur(rnd.normal(0, 1, (1080, 1920)).astype(np.float32), (0, 0), 1.2) * 3
    return SimpleNamespace(img=np.clip(np.array(base, np.float32) + (10 * rough + 8 * fine)[:, :, None], 0, 255).astype(np.uint8))


class MarkerTest(unittest.TestCase):
    KINDS = "芦苇", "暗", "草", "水"

    def test_found_whatever_is_behind_it(self):
        for kind in self.KINDS:
            for metres in (15, 42, 88):
                with self.subTest(kind=kind, metres=metres):
                    seen, = screen_marker.find(marker(field(kind), metres, 700, 520).img)
                    self.assertLessEqual(max(abs(seen.x - 700), abs(seen.y - 520)), 1)

    def test_nothing_there(self):
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                self.assertEqual([], screen_marker.find(field(kind, 7).img))
                self.assertEqual([], screen_marker.find(marker(field(kind), 42, 700, 520, "灰").img), "形状一样、没有颜色的不算")
        for frame in (None, np.zeros((1080, 1920), np.uint8), np.zeros((0, 0, 3), np.uint8), np.zeros((8, 8, 3), np.uint8), np.full((1080, 1920, 3), 255, np.uint8)):
            self.assertEqual([], screen_marker.find(frame))

    def test_only_half_like_it(self):
        """上半身一样、脚下没有彩色底边的，颜色对调的，都不算。门槛放松就会认错。"""
        whole = marker(field("暗"), 42, 700, 520).img
        feet, swapped = whole.copy(), whole.copy()
        feet[520 + 4:520 + 20, 670:730] = (40, 40, 40)
        swapped[480:550, 670:730] = whole[480:550, 670:730, ::-1]
        for name, img in (("没有底边", feet), ("颜色对调", swapped)):
            with self.subTest(name):
                self.assertEqual([], screen_marker.find(img))

    def test_where_the_metres_are(self):
        """米数的格子照实拍量的：图标正中往左 24、往下 17 起，个位再往右 11；远处小的往左 17、往下 26 起。"""
        self.assertEqual([(1., (23, 30), (-24, 17)), (.8, (20, 24), (-17, 26))], [(size, middle, text) for size, _, middle, text in screen_marker.SIZES])
        self.assertEqual(11, screen_marker.NEXT)

    def test_every_number_is_right_or_not_read_at_all(self):
        """丢一位最糟：17 读成 10，往前走一步再读到 14，就当成越走越远。"""
        for kind in self.KINDS:
            read = 0
            for metres in range(10, 100, 3 if kind == "芦苇" else 7):
                got = screen_marker.look(marker(field(kind), metres, 700, 520).img)[0].metres
                self.assertIn(got, (metres, None), kind)
                read += got is not None
            self.assertGreater(read, 8, kind)

    def test_a_hundred_and_three_is_not_ten(self):
        """扫到以后飞远了，标记照样跟着，写 103、109（2026-12-31 实机，日志里读成 13、19 米）。说不出几米，也不能说成就在跟前：真的十几米画的是大图标。"""
        for metres in (100, 103, 109, 112):
            self.assertEqual([None], [seen.metres for seen in screen_marker.look(marker(field("暗"), metres, 700, 520).img)], metres)
        self.assertEqual(15, screen_marker.look(marker(field("暗"), 15, 700, 520).img)[0].metres)

    def test_two_at_once_and_no_metres(self):
        img = marker(marker(field("草"), 28, 700, 500), 83, 1300, 420).img
        self.assertEqual({(28, 700), (83, 1300)}, {(seen.metres, seen.x) for seen in screen_marker.look(img)})
        img[500 + 14:500 + 50, 660:740] = 240                   # 米数让一片白的盖住了
        covered, = [seen for seen in screen_marker.look(img) if abs(seen.x - 700) < 5]
        self.assertIsNone(covered.metres)
        self.assertEqual((1300 / 1920, 83), screen_marker.marker(img), "要米数的地方，跳过读不出来的那处")

    def test_the_minimap_is_left_out(self):
        img = marker(field("暗"), 42, 700, 520).img
        self.assertEqual([], screen_marker.find(img, (700, 520, 80)))

    def test_without_the_pictures(self):
        """文件没带上：什么都认不出来，不能让整条线停下。"""
        from pathlib import Path
        from unittest.mock import patch
        self.addCleanup(screen_marker._icons.cache_clear)
        with patch.object(screen_marker, "ICON", Path("没有.png")):
            screen_marker._icons.cache_clear()
            self.assertEqual([], screen_marker.find(field("草").img))


if __name__ == "__main__":
    unittest.main()
