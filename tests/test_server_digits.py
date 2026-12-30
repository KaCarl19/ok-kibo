"""三种数字读数在外服：换了字体要换样板，没有样板的不猜。

样板用系统字体画，日服用真字体画。这里拿同一种字体画画面来考；外服真字体只在本机，有的话再考一遍（tools/build_digit_glyphs.py --real 考得更全）。
"""
from pathlib import Path
import pickle
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from src.kibo import nest_gauge, screen_marker, server_digits, speed_gauge
from src.kibo.server_digits import MARK, NEST, SPEED
from src.kibo.servers import CN, JA, MADE, TW
from tests import test_nest_gauge as eggs, test_speed_reading as speeds
from tools import build_digit_glyphs as tool

REAL = Path("Y:/ap-servers/_work/terrain/fonts.pkl")
LENT = "NotoSansJP-VF.ttf", 700
SOME = {SPEED: (0, 8, 38, 237, 348, 550, 696, 935, 1024), NEST: (0, 7, 38, 69, 83, 101, 138), MARK: (13, 38, 69, 83, 96)}
# 日服真画面上的速度 613，写法和 test_speed_reading.REAL 一样
ROUND_613 = """
0000014541000000000330000000014530000
0000599999500000000980000000699999300
0003982139930000006980000005961049910
0009910003970001479980000009900006940
0029700000420007999980000009700003960
0059500000000000002980000001000004950
0069416874000000002980000000000009910
0089699899700000002980000000005799100
0089940019940000002980000000006899600
0089700004980000002980000000000006960
0079400002990000002980000000000000990
0069400001990000002980000037200000991
0039600003980000002980000059500000990
0009900006950000002980000029800004980
0004984369900000002980000007984369930
0000499998100000002980000000699999400
0000003310000000000310000000002310000
0000000000000000000000000000000000000
"""


def use(lang):
    for gauge in tool.GAUGES.values():
        gauge.use_server(lang)


class ServerDigits(unittest.TestCase):
    def setUp(self):
        self.addCleanup(use, CN)

    @staticmethod
    def forget():
        for keep in (nest_gauge._book, nest_gauge._written, screen_marker._digits):
            keep.cache_clear()

    def lend(self):
        """给日服临时画一套别的字体、认得松一点的：考加样板时走的那条路，和一行字摆高摆低找不找得到。"""
        if not (tool.FONTS / LENT[0]).is_file():
            self.skipTest("没有画样板的那种字体")
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(tool.MATCH, {(JA, SPEED): (.72, .10, .42), (JA, NEST): (.72, .02), (JA, MARK): (.60, .08)}))
        np.savez_compressed(folder / "digits_ja.npz", **tool.build(JA, dict.fromkeys((SPEED, NEST, MARK), LENT)))
        self.enterContext(patch.object(server_digits, "FOLDER", folder))
        self.addCleanup(self.forget)
        self.forget()
        use(JA)

    def test_home_is_untouched(self):
        """国服、没认出是哪个服的，用的就是原来那一套；换出去再换回来也一样。"""
        before = [vars(gauge)["_set"] for gauge in tool.GAUGES.values()]
        frame = speeds.frame_with("933", plain=60)
        for lang in (None, CN, JA, CN):
            use(lang)
            if lang != JA:
                self.assertEqual(933, speed_gauge.read_speed(frame))
                for now, was in zip((vars(gauge)["_set"] for gauge in tool.GAUGES.values()), before):
                    self.assertEqual(len(was), len(now))
                    self.assertTrue(all(one is two or one == two for one, two in zip(was, now)))

    def test_no_samples_means_no_number(self):
        """没有样板的服不拿国服的去认：日服的 3 会读成 8。"""
        speed, egg = speeds.frame_with("933", plain=60), eggs.paint(eggs.backdrop(1), 700.3, 420.8, 49)
        leaf = speed.copy()
        cv2.ellipse(leaf, (1099, 793), (11, 9), -45, 0, 360, speed_gauge.TEXT_BGR, -1)
        for lang in ("没听说过的",):
            use(lang)
            self.assertIsNone(speed_gauge.read_speed(speed))
            self.assertEqual([None], [metres for _, _, metres in nest_gauge.marks(egg)], "图标还认，米数不猜")
            self.assertEqual([], nest_gauge.read(egg))
            if (tool.FONTS / LENT[0]).is_file():
                self.assertIsNone(tool.ask(MARK, LENT, 38))
            self.assertEqual(3, speed_gauge.speed_digits(leaf), "只数有几位，和字体没关系")
        use(CN)
        self.assertEqual([49], [metres for _, _, metres in nest_gauge.read(egg)])

    def test_a_broken_file_is_no_samples(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(server_digits, "FOLDER", Path(folder)):
            (Path(folder) / "digits_ja.npz").write_bytes(b"not a zip")
            with self.assertLogs("src.kibo.server_digits", "WARNING"):
                self.assertIsNone(server_digits.load(JA, SPEED))
            self.assertIsNone(server_digits.load(TW, SPEED))

    def test_what_is_shipped(self):
        """只有画好的小图和几个数，不许有字体。繁中的米数和国服是同样的字，不另做。"""
        self.assertEqual({f"digits_{lang}.npz" for lang in (TW, JA)}, {path.name for path in server_digits.FOLDER.glob("digits_*.npz")})
        self.assertEqual((CN, CN), (server_digits.load(TW, NEST), server_digits.load(TW, MARK)))
        for path in server_digits.FOLDER.glob("digits_*.npz"):
            self.assertLess(path.stat().st_size, 10_000)
            with np.load(path) as book:
                for name in book:
                    kind, _, what = name.partition("_")
                    self.assertTrue(name == "same" or kind in (SPEED, NEST, MARK) and what in ("glyphs", "ratios", "match"), name)
        self.assertLessEqual(set(tool.FROM), set(MADE))

    def test_japan_has_its_own_and_home_glyphs_stay_out(self):
        """日服三种都有自己的样板。国服的字照样读不出来，不许凑成别的数。"""
        for part in (SPEED, NEST, MARK):
            self.assertIsInstance(server_digits.load(JA, part), dict, part)
        use(JA)
        for text in speeds.REAL:
            self.assertIn(speed_gauge.read_speed(speeds.frame_with(text, plain=60)), (None, int(text)))
        for metres in (8, 33, 49, 83, 86, 138):
            for _, _, got in nest_gauge.marks(eggs.paint(eggs.backdrop(1), 700.3, 420.8, metres)):
                self.assertIn(got, (None, metres))

    def test_a_faint_four_is_not_a_one(self):
        """审查时考出来的一张（2026-12-26）：42 的 4 左半边快没了，读成 12。照那一张的深浅重画，0 到 9。"""
        faint = """
            00000011000000121211100
            00000134200001233332210
            00000356310002444333310
            00001466410013532223421
            00001346400014420123431
            00002235400012210113441
            00012135400001101113431
            00011125400000001123421
            01121135410000001233310
            12222236510000012332210
            12333346620011233321110
            12333357620013343211110
            01122346520024543221110
            00011235410025653222110
            00000123200013544433211
            00000111100002322222211""".split()
        frame = np.zeros((1080, 1920, 3), np.uint8)
        for y, row in enumerate(faint, 788):
            for x, deep in enumerate(row, 1128):
                if deep != "0":
                    frame[y, x] = np.array(speed_gauge.TEXT_BGR) - 90 * (9 - int(deep)) // 9
        use(JA)
        self.assertIsNone(speed_gauge.read_speed(frame))

    @unittest.skipUnless(REAL.is_file(), "外服的真字体只在做样板的那台电脑上")
    def test_japan_reads_the_real_picture(self):
        """日服玩家的真画面，速度写着 613（2026-12-27，只取这几个数字）。"""
        speed_gauge.use_server(JA)
        self.addCleanup(speed_gauge.use_server, None)
        with patch.dict(speeds.REAL, {"613": ROUND_613}):
            for height in (720, 900, 1080, 1440):
                self.assertIn(speed_gauge.read_speed(speeds.frame_with("613", plain=60, height=height)), (613, None))
            self.assertEqual(613, speed_gauge.read_speed(speeds.frame_with("613", plain=60)))
            speed_gauge.use_server(None)
            self.assertIsNone(speed_gauge.read_speed(speeds.frame_with("613", plain=60)))

    @unittest.skipUnless(REAL.is_file(), "外服的真字体只在做样板的那台电脑上")
    def test_japan_never_reads_wrong(self):
        """数、画面、位置、大小、底色随便挑，上下挪 3 个像素以内。读错的一个都不许有，读不出可以。全的考法在工具里，这里只抽一百来次。"""
        for part, least in ((SPEED, .7), (NEST, .7), (MARK, .85)):
            with self.subTest(part=part):
                use(JA)
                share, wrong = tool.shuffled(part, tool.FROM[JA][part], 120, up=3.)
                self.assertEqual([], wrong)
                self.assertGreaterEqual(share, least)

    @unittest.skipUnless(REAL.is_file(), "外服的真字体只在做样板的那台电脑上")
    def test_japan_with_a_font_we_did_not_expect(self):
        """真机上万一不是这个字体、粗细不一样：可以读不出，不许读错。这几张只要少严一条就会读错，下面换成宽的试给你看。"""
        thin, bold, round_ = tool.Thin(("jp", "b00"), .6), ("arialbd.ttf", None), ("BIZ-UDGothicB.ttc", None)
        cases = {SPEED: (lambda m: m[:3], thin, (               # 「1」两边空，后面几位又淡：1171 会只剩一个 1，当成停住了
                     (1171, 720, 1.036, -.58, 1.99, 88, 2), (1107, 1440, 1.047, -.88, -1.68, 51, 4), (1170, 900, 1.03, -.51, -1.45, 108, 5),
                     (1143, 1440, 1.024, -.05, -2.65, 61, 0), (1117, 1080, 1.021, -.29, 2.16, 110, 5))),
                 NEST: (lambda m: m[:2], bold, (                # 整串像，头一位不像
                     (18, 900, 1.043, -.91, -2.45, 45, 5), (17, 720, 1.025, .77, -2.17, 21, 5), (13, 900, 1.064, -.41, 2.13, 128, 3), (11, 720, 1.052, -.25, .18, 101, 0))),
                 MARK: (lambda m: np.float32([.6, .04]), round_, (
                     (97, 900, .987, -.55, 1.82, 81, 2), (12, 1440, .956, .83, -2.32, 52, 2), (77, 1080, .962, .88, -.75, 114, 3), (33, 1440, .993, -.47, -.7, 54, 0)))}
        ours = server_digits.load
        for part, (loose, which, asked) in cases.items():
            if tool.missing(which):
                continue
            with self.subTest(part=part):
                wrong = lambda: [one for one in ((case[0], tool.ask(part, which, *case)) for case in asked) if one[1] not in (None, one[0])]
                self.addCleanup(nest_gauge._book.cache_clear)
                nest_gauge._book.cache_clear()
                with patch.object(server_digits, "load", lambda lang, kind: dict(ours(lang, kind), match=loose(ours(lang, kind)["match"]))):
                    tool.GAUGES[part].use_server(JA)
                    self.assertEqual(len(asked), len(wrong()), "放宽了就会读错")
                nest_gauge._book.cache_clear()
                tool.GAUGES[part].use_server(JA)
                self.assertEqual([], wrong())

    @staticmethod
    def fonts_missing(lang, part):
        return tool.missing(tool.FROM[lang][part])

    def test_drawn_with_the_same_font(self):
        """三种分辨率、两种位置：一个都不许读错。画样板的那种字比繁中真的还细，小画面上断得更多，读出来的少一些。"""
        for lang, parts in tool.FROM.items():
            for part, which in parts.items():
                if self.fonts_missing(lang, part):
                    continue
                with self.subTest(lang=lang, part=part):
                    use(lang)
                    share, wrong = tool.exam(part, which, SOME[part], sizes=(1.,), looks=((60, 0),))
                    self.assertEqual([], wrong)
                    self.assertGreaterEqual(share, {TW: .65, JA: .6}[lang])        # 日服认得最严，这里挑的又都是 3、6、8、9
        self.lend()
        for part in (SPEED, NEST, MARK):
            share, wrong = tool.exam(part, LENT, SOME[part], sizes=(1.,), looks=((60, 0),))
            self.assertEqual([], wrong)
            self.assertGreaterEqual(share, .85)

    def test_a_line_a_little_higher_or_lower(self):
        """外服一行字摆多高没有真画面可以量，差几个像素也要读得出来：上下 3 个以内都行。"""
        self.lend()
        for part in (NEST, MARK):
            for dy in (-3, 3):
                got = [tool.ask(part, LENT, number, dy=dy) for number in SOME[part]]
                self.assertEqual(list(SOME[part]), got, (part, dy))

    @unittest.skipUnless(REAL.is_file(), "外服的真字体只在做样板的那台电脑上")
    def test_drawn_with_the_real_font(self):
        real = pickle.loads(REAL.read_bytes())
        for lang, short in ((TW, "tw"), (JA, "jp")):
            for part in (SPEED, NEST, MARK):
                with self.subTest(lang=lang, part=part):
                    use(lang)
                    share, wrong = tool.exam(part, real[short, "a00" if part == SPEED else "b00"], SOME[part], sizes=(1.,), looks=((60, 0),))
                    self.assertEqual([], wrong)
                    self.assertGreaterEqual(share, .6 if lang == JA else .9)

    @unittest.skipUnless(REAL.is_file(), "外服的真字体只在做样板的那台电脑上")
    def test_the_icon_almost_a_pixel_off(self):
        """繁中服的米数和国服是同样的字。图标认偏将近一个像素，照国服那样找，开头的 4 会读成 1。"""
        real = pickle.loads(REAL.read_bytes())["tw", "b00"]
        cases = ((44, 1080, 1.0037, -.941, .426, 46, 2), (44, 720, .9827, -.937, -.938, 138, 1), (46, 1440, .9786, -.917, -.129, 23, 4), (43, 1440, .9949, -.886, -.437, 36, 1),
                 (47, 1080, .9855, -.903, -.566, 55, 0), (49, 1440, 1.0199, -.961, -.56, 121, 4), (17, 1440, 1.0221, .925, .576, 133, 1), (130, 720, 1.0484, .085, -.283, 141, 2))
        ask = lambda: [(case[0], tool.ask(NEST, real, *case)) for case in cases]
        self.assertTrue([one for one in ask() if one[1] not in (None, one[0])], "这几张国服那样读是会错的")
        use(TW)
        self.assertEqual([], [one for one in ask() if one[1] not in (None, one[0])])

    @unittest.skipUnless(REAL.is_file(), "外服的真字体只在做样板的那台电脑上")
    def test_eleven_is_not_forty_one(self):
        """标记的米数也一样：照国服那样认，11 有时读成 41、17 读成 47。"""
        real = pickle.loads(REAL.read_bytes())["tw", "b00"]
        cases = ((11, 1440, 1.0226, .225, -.194, 86, 1), (11, 720, 1.0152, .921, -.52, 150, 2), (11, 900, 1.0245, .675, -.171, 120, 4), (17, 1080, .9809, .935, .99, 92, 1))
        ask = lambda: [tool.ask(MARK, real, *case) for case in cases]
        self.assertEqual([41, 41, 41, 47], ask(), "这几张国服那样读是会错的")
        use(TW)
        self.assertEqual([None] * 4, ask())


if __name__ == "__main__":
    unittest.main()
