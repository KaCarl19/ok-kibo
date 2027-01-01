"""画面上特殊奇波头顶的标记。2026-12-23 实机：后面是一片白芦苇，拿连着绿草地的小地图图标去比，十几张一张都没认出来。"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from src.kibo import nest_gauge, scan_range, screen_marker
from tests.test_battle_play import marker


def field(kind, seed=1):
    """一张背景：白芦苇、暗的、草地、花的。"""
    rnd = np.random.default_rng(seed)
    base = {"芦苇": (205, 225, 245), "暗": (45, 40, 35), "草": (60, 140, 110), "水": (190, 150, 60)}[kind]
    rough = cv2.resize(rnd.normal(0, 1, (68, 120, 1)).astype(np.float32), (1920, 1080), interpolation=cv2.INTER_CUBIC)
    fine = cv2.GaussianBlur(rnd.normal(0, 1, (1080, 1920)).astype(np.float32), (0, 0), 1.2) * 3
    return SimpleNamespace(img=np.clip(np.array(base, np.float32) + (10 * rough + 8 * fine)[:, :, None], 0, 255).astype(np.uint8))


def written(screen, metres, x, y, aside=0):
    """图标照旧，底下的米数自己写：整串往右挪 aside 个像素，后面跟着 m。"""
    img = marker(screen, 88 if metres >= 60 else 42, x, y).img
    left, top = (x - 17, y + 26) if metres >= 60 else (x - 24, y + 17)
    img[top - 1:top + 19, left - 1:left + 30] = field_under(img, top, left)
    sheet = cv2.imdecode(np.fromfile(screen_marker.DIGITS, np.uint8), cv2.IMREAD_GRAYSCALE).astype(np.float32) / 255
    glyphs = [sheet[:, 13 * int(c):13 * int(c) + (8 if c == "1" else 13)] for c in str(metres)]
    em = cv2.copyMakeBorder(nest_gauge._GLYPHS["m"], 2, 2, 0, 0, cv2.BORDER_CONSTANT)[:18]
    for n, glyph in enumerate([*glyphs, em]):
        at = left + aside + n * screen_marker.NEXT
        spot = img[top:top + glyph.shape[0], at:at + glyph.shape[1]]
        shade = 1 - .15 * (cv2.dilate(glyph, np.ones((3, 3)))[:, :, None] > .3)          # 白字外面一圈淡淡的影子，照 test_battle_play.marker
        spot[:] = np.maximum(spot * shade, 255 * ((glyph > .45) * glyph)[:, :, None])
    return screen


def field_under(img, top, left):
    """盖掉原来那两位数：拿旁边的背景补上。"""
    return img[top - 1:top + 19, left + 60:left + 91]


class MarkerTest(unittest.TestCase):
    KINDS = "芦苇", "暗", "草", "水"

    def test_metres_use_the_same_resized_picture_as_the_icon(self):
        image = marker(field("草"), 42, 700, 520).img
        for width in (1280, 1920, 2560):
            frame = cv2.resize(image, (width, width * 9 // 16))
            saved = frame.copy()
            circle = tuple(v * width / 1920 for v in (700, 520, 80))
            expected, = screen_marker.find(frame)
            with patch.object(screen_marker, "_reference", wraps=screen_marker._reference) as resize:
                self.assertEqual([expected._replace(metres=42)], screen_marker.look(frame))
                self.assertEqual(1, resize.call_count)
            self.assertEqual([], screen_marker.look(frame, circle))
            self.assertTrue(np.array_equal(saved, frame))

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

    def test_three_digits_once_the_range_grows(self):
        """扫描范围大于一百米以后才认三位数。没有真图：数字居中、靠左两种画法都试，后面跟着 m。宁可读不出，也不能丢一位。"""
        with scan_range.pretend(1000):
            for kind, aside in (("芦苇", -6), ("暗", -6), ("草", 0), ("水", -5)):
                read = 0
                for metres in (100, 128, 203, 377, 480, 555, 699, 712, 941):
                    got = screen_marker.look(written(field(kind), metres, 700, 520, aside).img)[0].metres
                    self.assertIn(got, (metres, None), (kind, metres))
                    read += got is not None
                self.assertGreaterEqual(read, 2 if kind == "芦苇" else 7, kind)          # 白底上两位数的也多半读不出
                for metres in (38, 71) if kind == "芦苇" else (10, 38, 71, 99):
                    self.assertEqual(metres, screen_marker.look(written(field(kind), metres, 700, 520).img)[0].metres, (kind, "两位数照旧"))

    def test_a_hundred_and_six_is_not_ten(self):
        """扫描范围一百米，扫到以后飞远了，标记照样跟着，写 106、111（2026-12-30 实机，三位数居中）。只认前两位成了 10 米：说不出几米，也不能说错。"""
        for metres in (100, 103, 106, 111, 119):
            got = screen_marker.look(written(field("暗"), metres, 700, 520, -6).img)
            self.assertEqual([None], [seen.metres for seen in got], metres)
        self.assertEqual(15, screen_marker.look(marker(field("暗"), 15, 700, 520).img)[0].metres, "真的十几米画的是大图标")

    def test_three_digits_only_say_it_is_far(self):
        """一百米以上的三位数（居中）：far 说得出几米，扫描范围是多少都一样；metres 照旧读不出来。两位数的一律不许读成三位。"""
        for kind in self.KINDS:
            read = 0
            for metres in (150, 412, 756, 999):
                seen, = screen_marker.look(written(field(kind), metres, 700, 520, -6).img)
                self.assertIn(seen.far, (metres, None), (kind, metres))
                if seen.far is not None:
                    self.assertIsNone(seen.metres, (kind, metres))
                    read += 1
            self.assertGreaterEqual(read, 0 if kind == "芦苇" else 2, kind)          # 白底上两位数的也多半读不出
            for metres in (12, 37, 45, 62, 88, 98):
                self.assertEqual([None], [seen.far for seen in screen_marker.look(marker(field(kind), metres, 700, 520).img)], (kind, metres))
        self.assertEqual([None], [seen.far for seen in screen_marker.find(written(field("暗"), 412, 700, 520, -6).img)], "只找在哪的那一种不读数")

    def test_where_each_one_is(self):
        """离画面正中往右多远，照画面高算，窗口多大都一样；钉在画面边上的另外说。"""
        frame = np.zeros((720, 1280, 3), np.uint8)
        seen = [screen_marker.Seen(960 + 270, 500, .9, (0, 0), None, 412), screen_marker.Seen(434, 730, .9, (0, 0))]
        (right, metres, held), (left, none, pinned) = screen_marker.where(frame, seen)
        self.assertAlmostEqual(.25, right)
        self.assertLess(left, 0.)
        self.assertEqual((412, False, None, True), (metres, held, none, pinned))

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
