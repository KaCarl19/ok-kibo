"""蛋图标测高：认图标、读米数、反推高度（约定见 docs/spec/nest-gauge.md）。

画面是合成的：随机底色，图标按模块里的小样画，数字另外用本机无损画面里抠出来的真实笔画核对。
几何部分用假飞行：真实高度、账本推算、慢半拍的位置都是算出来的。真实录像还在本机时，最后再核对手工量过的 14 个例子。"""
import json
import math
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cv2
import numpy as np

from src.kibo import nest_gauge
from src.kibo.nest_gauge import NestGauge, read
from tools import build_nests

ROOT = Path(__file__).resolve().parents[1]

# 1080p 实际像素的笔画浓度（0–9）。左上角在图标中心整数格的左 18、下 30 处；后两个数是图标中心的小数部分。
REAL = {
    68: (.36, .75, """
000000000000000000000000000000000000000000000000
000000000000000000000000000000000000000000000000
000000000001444000000245542000000000000000000000
000000000004994000004899998400000000000000000000
000000000028960000028985579830000000000000000000
000000000059830000049930038940000000000000000000
000000000389500000039820028940000000000000000000
000000000697555200027963259720000000000000000000
000000003999999730003699897300233343034400000000
000000006996568970004798897400284777477840000000
000000028950004993038952248940285237622660000000
000000039930002893069600005960284007500571000000
000000029940002893079600005980284007500570000000
000000017962015982069830037970284007500570000000
000000004998679950038987789940284007500571000000
000000000489998500004799997400264006500561000000
000000000023442000000134431000000000000000000000
000000000000000000000000000000000000000000000000
"""),
    18: (.84, .09, """
000000000000000000000000000000000000000000000000
000000000000000000000011000000000000000000000000
000000000002576000025788640000000000000000000000
000000000258997000169999995000000000000000000000
000000000499797000499533698200000000000000000000
000000000474597000597000399300000000000000000000
000000000310597000497200498200000000000000000000
000000000000597000169755895000000000000000000000
000000000000597000026999940004635642565100000000
000000000000597000279766895004865686558400000000
000000000000597000696200389404830385017500000000
000000000000597002894000069603820284006500000000
000000000000597002895000079603820284006500000000
000000000000597000698533699503820284006500000000
000000000000597000379999996103820284006500000000
000000000000555000025788641003320233004400000000
000000000000000000000011000000000220000000000000
000000000000000000000000000000000220000000000000
"""),
    102: (.71, .34, """
000000000000000000000000000000000000000000000000
000000000000000000000000000000000000000000000000
000000255300000466630000014676400000000000000000
000025899400016999995000279999960001000000000000
000079999400059964699300798536993000000000000000
000077489400189600279600473002895000000000000000
000040089400399300059810020000795000000000000000
000000089400498100039920000003994000000000000000
000000089400598000039930000027970024335303440000
000000089400598000039930000069830028456746574000
000000089400498000029930000699300028402760056000
000000089400398200049920005993000028300640056000
000000089300289400069700059940000027300640056000
000000079300069730499500599544444027300640046000
000000079304248998997000899999997027200640046000
000000066314324699852000666666665014200440044000
000000000014432022100000000000000000000000000000
000000200023220000000000000000000000000000000000
"""),
}


@lru_cache(maxsize=1)
def _noise():
    rng = np.random.default_rng(1)
    blobs = cv2.resize(rng.normal(0, 1, (18, 32, 3)).astype(np.float32), (1920, 1080), interpolation=cv2.INTER_CUBIC)
    fine = cv2.GaussianBlur(rng.normal(0, 1, (540, 960, 3)).astype(np.float32), (0, 0), 1.2)
    return (22 * blobs + 18 * np.tile(fine, (2, 2, 1))).astype(np.int16)


def backdrop(seed, tone=70):
    """有明暗起伏和细纹的底色；换个编号就错开一段。"""
    shift = np.roll(_noise(), (seed * 131 % 1080, seed * 257 % 1920), axis=(0, 1))
    return cv2.convertScaleAbs(np.maximum(shift + tone, 0))


def layer(grid, zoom, x, y, w, h):
    """把小样放大 zoom 倍、左上角摆在 (x, y)（可以带小数），铺成 w×h 的一层。"""
    at = np.float32([[zoom, 0, x + (zoom - 1) / 2], [0, zoom, y + (zoom - 1) / 2]])
    return cv2.warpAffine(grid, at, (w, h), flags=cv2.INTER_CUBIC)


def paint(frame, x, y, metres=None, icon=True):
    """1080p 画面上画一个蛋图标（中心 x, y）和下面的数字。"""
    left, top = int(x) - 40, int(y) - 30
    box = frame[top:top + 90, left:left + 90].astype(np.float32)
    if icon:
        egg = layer(nest_gauge._EGG, 2., x - left - 15, y - top - 18, 90, 90)
        yy, xx = np.mgrid[0:90, 0:90] + .5
        inside = ((xx - x + left) / 14.4) ** 2 + ((yy - y + top) / 17.4) ** 2
        a = np.clip((1.04 - inside) * 8, 0, 1)[..., None]
        box = box * (1 - a) + egg * a
    if metres is not None:
        text, at = str(metres), x - left - sum(nest_gauge._ADVANCE[int(c)] for c in str(metres)) / 2
        ink = np.zeros((90, 90), np.float32)
        for c in text + "m":
            ink = np.maximum(ink, layer(nest_gauge._GLYPHS[c], 1., at - 1, y - top + 31, 90, 90))
            at += nest_gauge._ADVANCE[int(c)] if c != "m" else 0
        ink = np.clip(ink, 0, 1)[..., None]
        box = box * (1 - ink) + 255 * ink
    frame[top:top + 90, left:left + 90] = np.clip(box, 0, 255).astype(np.uint8)
    return frame


def small(frame, quality=70):
    """跑图录像里存的小图：缩到 640×360 再压成有损图片。"""
    image = cv2.resize(frame, (640, 360), interpolation=cv2.INTER_AREA)
    return cv2.imdecode(cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])[1], cv2.IMREAD_COLOR)


class ReadingTests(unittest.TestCase):
    spots = [(700.3, 420.8), (1200.7, 330.2), (960.5, 860.1), (430.2, 640.6), (1500.4, 700.9)]

    def test_numbers_on_all_kinds_of_ground(self):
        numbers = [0, 8, 5, 10, 18, 33, 47, 49, 52, 68, 71, 86, 90, 99, 100, 101, 113, 128, 145, 199]
        for i, metres in enumerate(numbers):
            x, y = self.spots[i % 5]
            for tone in (30, 90, 170):
                got = read(paint(backdrop(i, tone), x, y, metres))
                self.assertEqual([m for _, _, m in got], [metres], (metres, tone))
                self.assertLess(math.dist(got[0][:2], (x, y)), 1.)

    def test_real_digits(self):
        """数字换成真实画面里抠出来的笔画。"""
        for metres, (fx, fy, art) in REAL.items():
            ink = np.array([[int(c) for c in row] for row in art.split()], np.float32)[..., None] / 9
            for x, y in ((700, 420), (1100, 700)):
                frame = paint(backdrop(metres, 45), x + fx, y + fy)
                box = frame[y + 30:y + 48, x - 18:x + 30]
                box[:] = (box * (1 - ink) + 255 * ink).astype(np.uint8)
                self.assertEqual([m for _, _, m in read(frame)], [metres])

    def test_two_icons_at_once(self):
        frame = paint(paint(backdrop(3), 520.2, 700.4, 87), 1300.6, 420.7, 104)
        self.assertEqual(sorted(m for _, _, m in read(frame)), [87, 104])

    def test_other_sizes(self):
        frame = paint(backdrop(4), 820.4, 610.3, 76)
        for w, h in ((2560, 1440), (1600, 900), (1280, 720)):
            size = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA if h < 1080 else cv2.INTER_CUBIC)
            self.assertEqual([m for _, _, m in read(size)], [76], h)

    def test_recorded_small_frames(self):
        """录像里只有 640×360 的小图，离线核对要能读。相位（图标落在像素格的哪里）逐个试。"""
        wrong = missed = 0
        for i, metres in enumerate((10, 18, 24, 33, 40, 57, 63, 75, 89, 97, 102, 126)):
            got = [m for _, _, m in read(small(paint(backdrop(i, 60), 700 + i * 31.7, 400 + i * 23.3, metres)))]
            missed += not got
            wrong += got not in ([], [metres])
        self.assertEqual(wrong, 0)
        self.assertLessEqual(missed, 3)

    def test_things_that_are_not_the_icon(self):
        plain = backdrop(5, 60)
        eggs = plain.copy()                               # 地上真的蛋：白的、椭圆、没有花纹
        cv2.ellipse(eggs, (800, 500), (14, 17), 0, 0, 360, (225, 235, 240), -1, cv2.LINE_AA)
        flowers = plain.copy()
        rng = np.random.default_rng(5)
        for x, y in rng.integers((400, 300), (1500, 800), (300, 2)):
            cv2.circle(flowers, (int(x), int(y)), int(rng.integers(2, 7)), (235, 240, 240), -1, cv2.LINE_AA)
        special = paint(plain.copy(), 800.2, 500.4, 80, icon=False)       # 特殊奇波的标记：紫色小兔子加白底座，下面也有米数
        cv2.ellipse(special, (800, 496), (11, 12), 0, 0, 360, (225, 140, 165), -1, cv2.LINE_AA)
        cv2.rectangle(special, (789, 507), (811, 516), (205, 228, 236), -1, cv2.LINE_AA)
        cases = {"空画面": plain, "地上的蛋": eggs, "白花": flowers,
                 "只有图标没有数字": paint(plain.copy(), 800.2, 500.4),
                 "只有数字": paint(plain.copy(), 800.2, 500.4, 49, icon=False),
                 "特殊奇波的标记": special}
        for name, frame in cases.items():
            for image in (frame, small(frame)):
                self.assertEqual(read(image), [], name)

    def test_outside_the_oval(self):
        """图标贴边时停在一个椭圆上，椭圆外只有小地图、队伍、按键提示。"""
        for x, y in ((150.3, 120.4), (1700.2, 300.6), (300.4, 980.2), (960.3, 1000.2)):
            self.assertEqual(read(paint(backdrop(6), x, y, 45)), [])

    def test_covered_number_is_not_guessed(self):
        """有一位被亮东西盖住：宁可不读，也不能读成别的数。"""
        for metres in (68, 113, 45, 90):
            for left in range(-14, 12, 3):
                for wide, tone in ((11, 235), (6, 255), (11, 20)):
                    frame = paint(backdrop(7), 800.2, 500.4, metres)
                    frame[528:552, 800 + left:800 + left + wide] = tone
                    self.assertIn([m for _, _, m in read(frame)], ([], [metres]), (metres, left, wide, tone))

    def test_bad_frames(self):
        for frame in (None, np.zeros((0, 0, 3), np.uint8), np.zeros((1080, 1920), np.uint8), np.zeros((90, 160, 3), np.uint8)):
            self.assertEqual(read(frame), [])


PX = .3                      # 假地图：1 像素 0.3 米


def fake(ground=100.):
    """假数据包：平地高 ground。"""
    return SimpleNamespace(region="xysg", version="0", ground=SimpleNamespace(at=lambda x, z: ground),
                           pixel=lambda x, z: (x / PX, -z / PX), world=lambda px, py: (px * PX, -py * PX))


def trip(gauge, spots, path, height, guess, sigma=4., start=0., until=30., every=.5, reach=115., spoil=None):
    """假飞行。path(t) 返回世界坐标 (x, z)，height(t) 真实高度，guess(t) 账本推算。
    画面上的数字按画面那一刻算、去尾；位置慢 0.17 秒，按 2 像素一档取整。返回 [(t, 给出的高度, 误差)]。"""
    out, t = [], start
    while t <= until:
        x, z = path(t)
        eggs = [int(d) for d in (math.dist((x, height(t), z), s) for s in spots) if d <= reach]
        if spoil:
            eggs = spoil(t, eggs)
        px, py = (round(v / 2) * 2. for v in fake().pixel(*path(t - .17)))
        with mock.patch.object(nest_gauge, "read", lambda frame: [(960., 540., m) for m in eggs]):
            got = gauge.feed("画面", px, py, PX, t, guess(t), sigma(t) if callable(sigma) else sigma)
        if got:
            out.append((t, *got))
        t += every
    return out


class HeightTests(unittest.TestCase):
    def check(self, out, height, least=5, worst=3.):
        self.assertGreaterEqual(len(out), least)
        for t, h, e in out:
            self.assertLess(abs(h - height(t)), max(worst, 1.5 * e), (t, h, e))
            self.assertLessEqual(e, 6.)
            self.assertGreaterEqual(e, .5)

    def test_flying_past_a_nest(self):
        spot = (0., 120., 0.)
        for off in (-15., -4., 0., 6., 15.):              # 账本差多少都要能找回来，它自报的误差只有 3 米
            path, height = lambda t: (-100. + 10 * t, 18.), lambda t: 145.
            out = trip(NestGauge(fake(), [spot]), [spot], path, height, lambda t: 145. + off, 3., until=20.)
            self.check(out, height)
            self.assertLess(min(e for *_, e in out), 1.6)

    def test_climbing_while_passing(self):
        """一边飞一边升，账本多算了一成半：前后的读数要照账本的变化接起来。"""
        spot = (0., 120., 0.)
        path, height = lambda t: (-90. + 10 * t, -22.), lambda t: 130. + 4. * min(max(t - 4., 0.), 6.)
        guess = lambda t: 138. + 4.6 * min(max(t - 4., 0.), 6.)
        self.check(trip(NestGauge(fake(), [spot]), [spot], path, height, guess, until=18.), height, worst=4.)

    def test_nest_above_us(self):
        """巢在岩石顶上、人在它下面飞：不能认成在它上面。"""
        spot = (0., 175., 0.)
        path, height = lambda t: (-90. + 10 * t, 15.), lambda t: 135.
        self.check(trip(NestGauge(fake(), [spot]), [spot], path, height, lambda t: 142., 4., until=18.), height)

    def test_below_ground_is_ruled_out(self):
        """两个解里低的那个在地面以下，账本再没把握也不会选它。"""
        spot = (0., 104., 0.)
        path, height = lambda t: (-90. + 10 * t, 15.), lambda t: 134.
        self.check(trip(NestGauge(fake(), [spot]), [spot], path, height, lambda t: 112., 20., until=18.), height)

    def test_two_nests_help_each_other(self):
        spots = [(0., 120., 0.), (40., 131., -60.), (400., 120., 0.)]
        path, height = lambda t: (-90. + 10 * t, -25.), lambda t: 150.
        self.check(trip(NestGauge(fake(), spots), spots[:2], path, height, lambda t: 141., 5., until=20.), height, least=15)

    def test_one_wild_reading_is_ignored(self):
        spot = (0., 120., 0.)
        path, height = lambda t: (-100. + 10 * t, 18.), lambda t: 145.
        spoil = lambda t, eggs: [m + 30 if t in (6., 11.) else m for m in eggs]
        self.check(trip(NestGauge(fake(), [spot]), [spot], path, height, lambda t: 152., 5., until=20., spoil=spoil), height)

    def test_egg_we_do_not_know(self):
        """画面上的蛋不在资料里（旁边恰好有别的巢）：不给高度，不硬凑。"""
        known, unknown = (0., 120., 0.), (30., 128., 70.)
        path, height = lambda t: (-90. + 10 * t, 20.), lambda t: 145.
        self.assertEqual(trip(NestGauge(fake(), [known]), [unknown], path, height, lambda t: 145., 4., until=20.), [])

    def test_level_with_the_nest_far_away(self):
        """和巢差不多高、又离得远：距离对高度几乎不敏感，误差大就不给。"""
        spot = (0., 143., 0.)
        path, height = lambda t: (-110. + 5 * t, 60.), lambda t: 145.
        self.assertEqual(trip(NestGauge(fake(), [spot]), [spot], path, height, lambda t: 147., 4., until=10.), [])

    def test_ledger_corrected_on_the_way(self):
        """中途账本重新定准过（误差一下子变小）：之前的读数作废，重新攒够了再给。"""
        spot = (0., 120., 0.)
        path, height = lambda t: (-100. + 10 * t, 18.), lambda t: 145.
        guess, sigma = (lambda t: 157. if t < 8. else 145.5), (lambda t: 9. if t < 8. else 1.)
        out = trip(NestGauge(fake(), [spot]), [spot], path, height, guess, sigma, until=20.)
        self.check(out, height)
        self.assertFalse([t for t, *_ in out if 8. <= t < 9.])

    def test_one_or_two_readings_are_not_enough(self):
        spot = (0., 120., 0.)
        path, height = lambda t: (-60. + 10 * t, 18.), lambda t: 145.
        spoil = lambda t, eggs: eggs if t in (5., 5.5) else []
        self.assertEqual(trip(NestGauge(fake(), [spot]), [spot], path, height, lambda t: 150., 5., until=12., spoil=spoil), [])

    def test_looking_often_is_not_more_evidence(self):
        """真机一秒能看好几次：挤在一秒里的读数几乎是同一个，不够排除认错巢；看得太勤也不重复读画面。"""
        spot, looks = (0., 120., 0.), []
        path, height = lambda t: (-60. + 10 * t, 18.), lambda t: 145.
        spoil = lambda t, eggs: looks.append(t) or eggs
        out = trip(NestGauge(fake(), [spot]), [spot], path, height, lambda t: 152., 5., until=9., every=.05, spoil=spoil)
        self.check(out, height)
        self.assertGreaterEqual(out[0][0], 1.5)
        steps = np.diff([t for t, *_ in out])
        self.assertGreaterEqual(steps.min(), .14)

    def test_frozen_position(self):
        """定位卡住不动、人还在飞：不能拿旧位置算。"""
        spot = (0., 120., 0.)
        path, height = lambda t: (-100. + 10 * t, 18.), lambda t: 145.
        gauge = NestGauge(fake(), [spot])
        for k in range(24):
            t = k * .5
            x, z = path(min(t, 6.) - .17)
            metres = int(math.dist((path(t)[0], 145., 18.), spot))
            with mock.patch.object(nest_gauge, "read", lambda frame: [(960., 540., metres)]):
                got = gauge.feed("画面", *fake().pixel(x, z), PX, t, 145., 4.)
            if got:
                self.assertLess(abs(got[0] - 145.), 5., t)
            if t > 7.5:
                self.assertIsNone(got, t)

    def test_answer_goes_straight_into_the_ledger(self):
        """账本的 anchor 只收纯数字，numpy 的数会被它当成坏数据悄悄丢掉。"""
        from src.kibo.altitude_ledger import AltitudeLedger
        from src.kibo.flight_motion import FlightKeys
        spot, now = (0., 120., 0.), [0.]
        gauge = NestGauge(fake(), [spot])
        out = trip(gauge, [spot], lambda t: (-100. + 10 * t, 18.), lambda t: 145., lambda t: np.float64(152.), np.float64(5.), until=12.)
        _, height, error = out[-1]
        self.assertEqual({type(height), type(error)}, {float})
        book = AltitudeLedger(SimpleNamespace(seen=0), FlightKeys(clock=lambda: now[0]))
        book.anchor(height, sigma=error)
        self.assertEqual(book.value, height)
        self.assertGreaterEqual(gauge.note["used"], 3)

    def test_no_nest_near_means_no_work(self):
        gauge = NestGauge(fake(), [(500., 120., 0.)])
        with mock.patch.object(nest_gauge, "read", side_effect=AssertionError("不该读画面")):
            for t in range(6):
                self.assertIsNone(gauge.feed("画面", 0., 0., PX, float(t), 145., 4.))

    def test_bad_input(self):
        gauge = NestGauge(fake(), [(0., 120., 0.)])
        with mock.patch.object(nest_gauge, "read", lambda frame: [(960., 540., 30)]):
            for args in ((None, 0., PX, 0., 145., 4.), (0., 0., None, 0., 145., 4.), (0., 0., PX, 0., None, 4.),
                         (0., 0., PX, 0., 145., None), (math.nan, 0., PX, 0., 145., 4.)):
                self.assertIsNone(gauge.feed("画面", *args))
        self.assertIsNone(NestGauge(fake(), []).feed("画面", 0., 0., PX, 0., 145., 4.))


    def test_far_off_needs_two_different_readings(self):
        """推算低了 60 米也找得回来；一下子要改这么多，头一眼先不给，读数没变的也不算第二眼。"""
        spot = (0., 120., 0.)
        path, height = lambda t: (-100. + 10 * t, 18.), lambda t: 175.
        gauge = NestGauge(fake(), [spot])
        waits, feed = [], gauge.feed

        def watch(*args):
            got = feed(*args)
            waits.append((gauge.note.get("why") == "差得太远，再看一眼", got is not None, tuple(gauge.note.get("eggs", ()))))
            return got
        gauge.feed = watch
        out = trip(gauge, [spot], path, height, lambda t: 115., 3., until=20.)
        self.check(out, height, least=3)
        first = next(k for k, row in enumerate(waits) if row[1])
        before = next(k for k, row in enumerate(waits) if row[0])
        self.assertLess(before, first)
        self.assertNotEqual(waits[before][2], waits[first][2])

    def test_lower_than_thought_is_told_at_once(self):
        """推算偏高三十米，正往山上撞：一眼就给，不等第二眼。"""
        spot = (0., 120., 0.)
        path, height = lambda t: (-100. + 10 * t, 18.), lambda t: 145.
        gauge, whys = NestGauge(fake(), [spot]), []
        self.check(trip(gauge, [spot], path, height, lambda t: whys.append(gauge.note.get("why")) or 175., 3., until=20.), height)
        self.assertNotIn("差得太远，再看一眼", whys)

    def test_real_flights(self):
        """2026-12-22、23 真记录抄下来的读数。镜头没放平那一段账本低了五十来米，原来只找上下 45 米，一次也没找着；
        平时那十段，次数、高度都要和原来一样。"""
        for row in json.loads((ROOT / "tests/nest_records.json").read_text(encoding="utf-8")):
            floor = {(x, y): low for _, x, y, _, _, _, low in row["rows"]}
            data = SimpleNamespace(region="", version="0", ground=SimpleNamespace(at=lambda *p: floor[p]), pixel=lambda x, z: (x, z), world=lambda x, y: (x, y))
            gauge = NestGauge(data, [(x, high, y) for x, y, high in row["nests"]], look=lambda eggs: [(0, 0, m) for m in eggs])
            got = [gauge.feed(eggs, x, y, row["scale"], t, guess, sigma) for t, x, y, guess, sigma, eggs, _ in row["rows"]]
            with self.subTest(row["kind"], rows=len(got)):
                if row["kind"] == "没放平":
                    off = [new[0] - line[3] for new, line in zip(got, row["rows"]) if new]
                    self.assertGreater(len(off), 4)
                    self.assertTrue(all(45. < v < 60. for v in off), off)
                    continue
                for new, old in zip(got, row["old"]):
                    self.assertEqual(old is None, new is None)
                    if old is not None:
                        self.assertAlmostEqual(old, new[0], delta=.5)


class DataTests(unittest.TestCase):
    def harvest(self, folder):
        world = Path(folder) / "gapfill" / "world" / "world"
        world.mkdir(parents=True)
        nests = [{"id": 1, "scene": 100, "x": 1.23456, "y": 120.5, "z": -3.}, {"id": 2, "scene": 101, "x": 5., "y": 250., "z": 6.},
                 {"id": 3, "scene": 200, "x": 0., "y": 0., "z": 0.}]
        fixed = [{"object": 11, "scene": 100, "x": 7., "y": 130., "z": 8., "init_hidden": False},
                 {"object": 12, "scene": 100, "x": 9., "y": 131., "z": 8., "init_hidden": True}]
        (world / "egg_nests.json").write_text(json.dumps({"nests": nests}), encoding="utf-8")
        (world / "kibo_eggs_v2.json").write_text(json.dumps(fixed), encoding="utf-8")
        return Path(folder)

    def test_both_kinds_are_collected(self):
        """画面上的蛋图标也属于固定蛋点；默认藏着的剧情蛋不收。"""
        with tempfile.TemporaryDirectory() as folder:
            rows = build_nests.nests(self.harvest(folder))
        self.assertEqual([(r["id"], r["name"]) for r in rows["xysg"]], [(1, "随机蛋巢"), (11, "固定蛋点")])
        self.assertEqual([r["id"] for r in rows["fls"]], [2])
        self.assertEqual({k: v for k, v in rows["xysg"][0].items() if k in "xyz"}, {"x": 1.235, "y": 120.5, "z": -3.})

    def test_spots_come_from_the_package_of_the_same_version(self):
        rows = {"xysg": [{"id": 1, "name": "随机蛋巢", "x": 1., "y": 120., "z": 2.}], "fls": []}
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "nests.json").write_text(json.dumps(rows), encoding="utf-8")
            packs = [(8, Path(folder) / "没有", {"version": "8"}), (7, Path(folder), {"version": "7"})]
            with mock.patch.object(nest_gauge.game_data, "packages", lambda: packs):
                self.assertEqual(nest_gauge.load_spots(SimpleNamespace(region="xysg", version="7")), [(1., 120., 2.)])
                self.assertEqual(nest_gauge.load_spots(SimpleNamespace(region="xysg", version="8")), [])
                self.assertEqual(nest_gauge.load_spots(SimpleNamespace(region="fls", version="7")), [])
                (Path(folder) / "nests.json").write_text("{坏的", encoding="utf-8")
                self.assertEqual(nest_gauge.load_spots(SimpleNamespace(region="xysg", version="7")), [])


class RecordedTests(unittest.TestCase):
    """2026-12-22 弗利斯实飞里手工核对过的 14 帧。录像只在本机，删掉以后跳过。"""
    folder = ROOT / "user_data" / "runs" / "20261222_115306" / "frames"
    frames = {257: 40, 258: 30, 259: 18, 260: 10, 261: 13, 262: 21, 263: 33, 264: 43, 265: 57,
              270: 49, 271: 48, 273: 63, 274: 75, 276: 97}

    def test_worked_examples(self):
        if not all((self.folder / f"{i:06d}.jpg").exists() for i in self.frames):
            self.skipTest("本机没有这趟录像")
        for i, metres in self.frames.items():
            image = cv2.imdecode(np.fromfile(self.folder / f"{i:06d}.jpg", np.uint8), cv2.IMREAD_COLOR)
            self.assertEqual([m for _, _, m in read(image)], [metres], i)


if __name__ == "__main__":
    unittest.main()
