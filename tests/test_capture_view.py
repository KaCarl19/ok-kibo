"""看星结界面：全用画出来的假界面，不依赖本机截图。

卡片四个角、圈的半径、红叉和张数的位置，是另外照真截图量的，故意不从 capture_view.py 里取：那边写歪了，这里就会失败。
彩色的弧、成功率、右边那几行字的位置，2026-12-22 照真图核对过；准心另有真照片裁下来的小样 images/capture_crosshair.jpg。
"""
import contextlib
import io
import re
import tempfile
import unittest
from unittest.mock import patch
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from src.kibo import capture_plan as plan
from src.kibo import capture_view as view
from src.kibo.capture_cards import KINDS, RAINBOW

W, H = 1920, 1080
WHITE_CARD, GREEN_CARD, BLUE_CARD, PURPLE_CARD, GOLD_CARD = "1000001", "1000002", "1000003", "1000004", "1000009"
PAGE = WHITE_CARD, GREEN_CARD, "1000007", BLUE_CARD, "1000008"
ARC = {"红": (72, 84, 255), "黄": (40, 170, 250), "绿": (200, 220, 20), "彩": (255, 190, 200)}
SHOTS = Path(r"ui_refs\capture")
OLD = Path(__file__).resolve().parents[1] / "user_data/ai_control/shot_7651589176867438716203067475.png"


@lru_cache(maxsize=8)
def ground(seed=0, light=90):
    rng = np.random.default_rng(seed)
    big = rng.integers(0, 2 * light, (9, 16, 3)) * .5 + rng.integers(0, 2 * light, (9, 16, 1)) * .5
    big = cv2.resize(big.astype(np.uint8), (W, H), interpolation=cv2.INTER_CUBIC)
    return cv2.add(big, cv2.resize(rng.integers(0, 36, (270, 480, 3), np.uint8), (W, H)))


@lru_cache(maxsize=2)
def faces(seed=7):
    """十种假卡面：都有同一个大轮廓，同颜色的两种格外像，幻彩自成一路。像多少照真卡面来（同颜色 0.9 上下，幻彩 0.6 上下）。"""
    rng = np.random.default_rng(seed)
    cloth = lambda n: cv2.resize(rng.normal(size=(n, n, 3)), (118, 166), interpolation=cv2.INTER_CUBIC)
    shape, tints = cloth(9), [cloth(11) for _ in range(5)]
    made = {kind.key: 120 + 40 * shape + 22 * tints[kind.tint] + 14 * cloth(13) for kind in KINDS.values()}
    made[RAINBOW] = 120 + 34 * shape + 40 * cloth(13)
    return {key: np.clip(face, 0, 255).astype(np.uint8) for key, face in made.items()}


@lru_cache(maxsize=2)
def bank():
    return view.templates(faces())


class Screen:
    """一张 1920×1080 的假界面。每个方法画一块，返回自己，可以连着写。

    要识字的地方画的是条码：一格白的打头，后面六格是编号，一格白的收尾。read() 照条码认，切歪了、切掉一截就认不出来。"""

    def __init__(self, seed=0, light=90, back=None):
        self.img = (ground(seed, light) if back is None else np.full((H, W, 3), back, np.uint8)).copy()
        self.texts = []

    def star(self, cards=PAGE, chosen=1, counts=None, cross=True, ring=True):
        """整个星结界面，准心没压着东西。"""
        self.column(cards, chosen, counts)
        if cross:
            self.cross()
        return self.ring() if ring else self

    def column(self, cards, chosen=1, counts=None):
        for i in range(5):
            row = 305 + 112 * i + (28 if not chosen else 0 if i + 1 < chosen else 28 if i + 1 == chosen else 56)     # chosen 是 0：选中的在另一页
            key = cards[i] if i < len(cards) else ""
            cv2.circle(self.img, (43, row), 11, (38, 36, 36), -1, cv2.LINE_AA)
            if key == "":               # 空格子：很淡的一张卡的边，编号圈里没有数字
                part = self.img[row - 47:row + 44, 90:158]
                part[:] = cv2.addWeighted(cv2.rectangle(part.copy(), (4, 3), (62, 86), (255, 255, 255), 2), .14, part, .86, 0)
                continue
            cv2.putText(self.img, str(i + 1), (39, row + 5), 0, .42, (235, 235, 235), 1, cv2.LINE_AA)
            self.card(key, row, i + 1 == chosen, at=i + 1)
            if counts and i < len(counts):
                self.number(counts[i], *((136, row + 45) if i + 1 == chosen else (126, row + 36)))
        return self

    def card(self, key, row, big, grow=1., at=1):
        """按真截图上量到的四个角贴一张卡。row 是编号圆圈的高度。选中的越靠下，越低、越矮一点（2026-12-23 主号四格各拍一张量的）。"""
        corners = np.float32([(90, -35), (169, -35), (98, 85), (176, 85)] if big else [(91, -47), (151, -47), (96, 43), (157, 43)])
        if big:
            corners = corners - (0, 28)
            middle = corners[:, 1].mean()
            corners[:, 1] = (corners[:, 1] - middle) * (1 - .0097 * (at - 1)) + middle + .58 * (at - 1)
        corners = (corners - corners.mean(axis=0)) * grow + corners.mean(axis=0) + (-80, 80)
        face, part = faces()[key] if isinstance(key, str) else key, self.img[row - 80:row + 80, 80:190]
        move = cv2.getAffineTransform(np.float32([(0, 0), (118, 0), (0, 166)]), corners[:3].astype(np.float32))
        put, mask = (cv2.warpAffine(image, move, (110, 160)) for image in (face, np.full(face.shape[:2], 255, np.uint8)))
        mask = mask[..., None] / 255.
        part[:] = (part * (1 - mask) + put * mask).round().astype(np.uint8)
        if big:
            cv2.polylines(part, [np.int32(corners[[0, 1, 3, 2]] + [(-3, -3), (3, -3), (3, 3), (-3, 3)])], True, (150, 230, 255), 4, cv2.LINE_AA)
        return self

    def pages(self, now=2):
        """选卡栏右边的翻页记号：一共两页，亮线是现在这一页，暗点是另一页。"""
        line, dot = ((526, 556), (516, 520)) if now == 2 else ((516, 546), (552, 556))
        self.img[line[0]:line[1] + 1, 188:193] = (250, 250, 250)
        self.img[dot[0]:dot[1] + 1, 188:193] = self.img[dot[0]:dot[1] + 1, 188:193] // 2 + 60
        return self

    def number(self, n, x, y):
        part = self.img[y - 9:y + 10, x - 30:x + 30]
        part[:] = (part * .45).astype(np.uint8)
        for i, digit in enumerate(str(n)):          # 一位一位写，中间隔开：真图上的数字高 11 到 13，互不相连
            cv2.putText(self.img, digit, (round(x + 11 * (i - len(str(n)) / 2)), y + 6), 0, .55, (255, 255, 255), 1, cv2.LINE_8)
        return self

    def cross(self, x=1179, y=1000):
        cv2.circle(self.img, (x, y), 22, (40, 40, 40), -1, cv2.LINE_AA)
        for d in (-1, 1):
            cv2.line(self.img, (x - 6, y - 6 * d), (x + 6, y + 6 * d), (99, 113, 255), 4)
        return self

    def ring(self, blend=1.):
        part = self.img[490:590, 910:1010]
        layer = part.copy()
        cv2.circle(layer, (50 * 16, 50 * 16), round(36.9 * 16), (250, 252, 252), 2, cv2.LINE_AA, 4)
        for a in np.arange(0, 2 * np.pi, .1):
            cv2.circle(layer, (round(50 + 30.2 * np.cos(a)), round(50 + 30.2 * np.sin(a))), 1, (235, 235, 235), -1)
        cv2.addWeighted(layer, blend, part, 1 - blend, 0, part)
        return self

    def arc(self, colour, shown=None, board=("星结卡加成", "同名奇波加成"), inner=False):
        """准心压着奇波：普通的圈没了，外面一圈彩色的弧，从左上绕过右边到右下，圆心比准心偏右下一点。"""
        cv2.circle(self.img, (960, 540), 28, (245, 250, 250) if inner else (205, 210, 210), 2 if inner else 1, cv2.LINE_AA)
        cv2.ellipse(self.img, (966, 546), (58, 58), 0, -112, 58, ARC[colour], 5, cv2.LINE_AA)
        if shown is not None:
            self.text(shown, 905, 484)
        for i, line in enumerate(board):
            self.text(line, 1047, 452 + 31 * i)
        return self

    # ---- 条码字 ----

    def text(self, text, x, y):
        self.texts.append(text)
        n = len(self.texts)
        cells = [1, 0, *(n >> k & 1 for k in range(6)), 0, 1]
        cv2.rectangle(self.img, (x - 4, y - 4), (x + 5 * len(cells) + 3, y + 13), (30, 30, 30), -1)
        for i, on in enumerate(cells):
            if on:
                self.img[y:y + 10, x + 5 * i:x + 5 * i + 5] = 255
        return self

    def read(self, part):
        """放大几倍都行：先缩回原来的大小再对条码。"""
        for zoom in (3, 2, 1):
            small = cv2.resize(part, None, fx=1 / zoom, fy=1 / zoom, interpolation=cv2.INTER_AREA).min(axis=2)
            found, rest = [], (small > 140).astype(np.uint8)
            for n, text in enumerate(self.texts, 1):
                code = np.pad(np.kron(np.uint8([[1, 0, *(n >> k & 1 for k in range(6)), 0, 1]]), np.ones((10, 5), np.uint8)), 2)
                if code.shape[0] <= rest.shape[0] and code.shape[1] <= rest.shape[1]:
                    apart = cv2.matchTemplate(rest, code, cv2.TM_SQDIFF)
                    y, x = np.unravel_index(apart.argmin(), apart.shape)
                    if apart[y, x] < 20:            # 差一格就是 50
                        found.append((y // 6, x, text))
            if found:
                return "".join(text for _, _, text in sorted(found))
        return ""


def look(screen, cards=None):
    return view.look(getattr(screen, "img", screen), cards or bank())


class LookTests(unittest.TestCase):
    def test_every_card_and_which_one_is_picked(self):
        for chosen in range(1, 6):
            for seed in (0, 3):
                with self.subTest(chosen=chosen, seed=seed):
                    seen = look(Screen(seed).star(PAGE, chosen, (12, 7, 141, 30, 5)))
                    self.assertIs(True, seen.inside)
                    self.assertEqual(chosen, seen.chosen)
                    self.assertEqual(PAGE, tuple(slot.key for slot in seen.slots))
                    self.assertEqual(PAGE[chosen - 1], seen.card)
                    self.assertEqual([1, 5], [seen.where(PAGE[0]), seen.where(PAGE[4])])
                    self.assertIsNone(seen.where(GOLD_CARD))

    def test_a_smaller_screen(self):
        """实机 1280×720（20261230_193643）：选中的那张差一点不够像，换不到卡，一张没投。画面小，图样也要跟着糊。"""
        for size in ((1280, 720), (1600, 900)):
            for chosen in (1, 4):
                with self.subTest(size=size, chosen=chosen):
                    seen = look(cv2.resize(Screen(0).star(PAGE, chosen, (12, 7, 141, 30, 5)).img, size, interpolation=cv2.INTER_AREA))
                    self.assertEqual((True, chosen, PAGE), (seen.inside, seen.chosen, tuple(slot.key for slot in seen.slots)))
        made = bank()
        soft = [made.at(720 / 1080)[1], made.at(1.)[1]]
        self.assertFalse(np.allclose(*soft), "小画面另有一套糊过的图样")
        self.assertIs(made.at(1.), made.at(4 / 3), "大画面照 1080p 的，不另备一套")

    def test_the_picked_one_is_on_the_other_page(self):
        """翻过去的那一页上没有放大的，五张一样大，整列往下挪半格。2026-12-23 主号实机：选着金卡翻到白卡那页，被当成没翻过去。"""
        for seed in (0, 3):
            for page in (PAGE, (BLUE_CARD, GREEN_CARD), (BLUE_CARD,)):
                with self.subTest(seed=seed, page=page):
                    seen = look(Screen(seed).star(page, 0, (12, 7, 141, 30, 5)[:len(page)]))
                    self.assertEqual((True, None, None), (seen.inside, seen.chosen, seen.card))
                    self.assertEqual((*page, *[""] * (5 - len(page))), tuple(slot.key for slot in seen.slots))
        self.assertEqual((), look(Screen(2).cross().ring()).slots, "栏里什么都没有的不算一页")

    def test_every_kind_in_both_sizes(self):
        for key in faces():
            with self.subTest(key=key):
                self.assertEqual(key, look(Screen(1).star((key, BLUE_CARD), 1)).card)
                self.assertEqual((BLUE_CARD, key), tuple(s.key for s in look(Screen(1).star((BLUE_CARD, key), 1)).slots[:2]))

    def test_the_rainbow_card_is_never_taken_for_another(self):
        rng = np.random.default_rng(3)
        for n in range(24):
            screen = Screen(n % 5, light=60 + 5 * n).star((GOLD_CARD, RAINBOW), 1 + n % 2)
            row = (473, 445)[n % 2]
            spoil = n // 6                  # 干净的、发糊的、有噪点的、盖住一角的
            column = screen.img[:, 60:200]
            if spoil == 1:
                column[:] = cv2.GaussianBlur(column, (0, 0), 1.2 + .3 * (n % 6))
            elif spoil == 2:
                column[:] = np.clip(column + rng.normal(0, 12 * (n % 6 + 1), column.shape), 0, 255).astype(np.uint8)
            elif spoil == 3:
                cv2.circle(screen.img, (110, row - 30), 10 + 5 * (n % 6), (250, 240, 200), -1)
            with self.subTest(n=n):
                slots = look(screen).slots
                self.assertIn(slots[1].key if slots else None, (RAINBOW, None))

    def test_whether_there_is_another_page(self):
        """有翻页记号就是还有别的页。翻不过去的时候，靠它分清是只有一页，还是键没按成。"""
        for seed in range(5):
            screen = Screen(seed, light=50 + 30 * seed).star(PAGE, 1 + seed)
            self.assertIs(False, look(screen).more)
            for now in (1, 2):
                self.assertIs(True, look(Screen(seed, light=50 + 30 * seed).star(PAGE, 1 + seed).pages(now)).more)
        snow = Screen(back=246).star(PAGE, 1)
        self.assertIs(False, look(snow).more)
        self.assertIs(False, look(Screen(2).cross().ring()).more)

    def test_an_unknown_card_is_not_an_empty_slot(self):
        strange = np.random.default_rng(99).integers(0, 255, (166, 118, 3), np.uint8)
        screen = Screen(2).star((BLUE_CARD, "", GREEN_CARD), 1)
        screen.card(cv2.GaussianBlur(strange, (0, 0), 6) * 2, 305 + 112 + 56, False)
        cv2.putText(screen.img, "2", (39, 478), 0, .42, (235, 235, 235), 1, cv2.LINE_AA)
        self.assertEqual((BLUE_CARD, None, GREEN_CARD, "", ""), tuple(s.key for s in look(screen).slots))

    def test_half_covered_is_not_recognized(self):
        screen = Screen(1).star(PAGE, 1)
        screen.img[470:530, 60:180] = (200, 210, 220)
        slots = look(screen).slots
        self.assertIsNone(slots[1].key)
        self.assertEqual(PAGE[2:], tuple(s.key for s in slots[2:]))

    def test_while_the_column_is_moving_nothing_is_picked(self):
        moving = Screen(1).cross().ring()
        for i, key in enumerate(PAGE):
            moving.card(key, 305 + 112 * i + (14 if i == 0 else 42), i < 2, grow=.86)
        seen = look(moving)
        self.assertIs(True, seen.inside)
        self.assertEqual((None, None, ()), (seen.chosen, seen.card, seen.slots))

    def test_the_ordinary_world(self):
        for seed in range(6):
            seen = look(Screen(seed, light=60 + 25 * seed))
            self.assertIs(False, seen.inside)
            self.assertEqual((None, None, (), None), (seen.chosen, seen.card, seen.slots, seen.arc))

    def test_coming_or_going_is_neither(self):
        """淡进淡出的那几帧，只剩一两样东西：说不准就说不准。"""
        for name, screen in (("只剩圈", Screen(1).ring()), ("只剩红叉", Screen(1).cross()), ("圈很淡", Screen(4, light=40).ring(.55))):
            with self.subTest(name):
                self.assertIsNone(look(screen).inside)

    def test_the_red_cross_that_stays_behind(self):
        """2026-12-23 实机：已经退回大世界，右下角的红叉还留着。小地图看得见，就是出来了；看不见的照旧说不准。"""
        out = Screen(1).cross()
        self.assertIsNone(look(out).inside)
        cv2.circle(out.img, (145, 124), 92, (220,) * 3, 2, cv2.LINE_AA)
        self.assertIs(False, look(out).inside)
        inside = Screen(1).star()
        cv2.circle(inside.img, (145, 124), 92, (220,) * 3, 2, cv2.LINE_AA)
        self.assertIs(True, look(inside).inside, "卡还在的，不管小地图")

    def test_on_foot_the_red_cross_may_be_somewhere_else(self):
        """红叉的位置是骑着坐骑量的。没找到红叉，认得出选中的卡也算在星结界面里。"""
        self.assertIs(True, look(Screen(1).star(cross=False)).inside)
        self.assertIs(True, look(Screen(1).star(cross=False, ring=False)).inside)

    def test_other_sizes_and_black_borders(self):
        whole = Screen(3).star(PAGE, 2).img
        for size in ((1280, 720), (1600, 900), (2560, 1440)):
            with self.subTest(size=size):
                seen = look(cv2.resize(whole, size, interpolation=cv2.INTER_AREA if size[0] < W else cv2.INTER_LINEAR))
                self.assertEqual((True, 2, PAGE), (seen.inside, seen.chosen, tuple(s.key for s in seen.slots)))
        framed = cv2.copyMakeBorder(whole, 60, 20, 30, 30, cv2.BORDER_CONSTANT)
        self.assertEqual((True, 2, PAGE[1]), (look(framed).inside, look(framed).chosen, look(framed).card))

    def test_nothing_to_look_at(self):
        for frame in (None, np.zeros((H, W, 3), np.uint8)[:, :1200], np.full((600, 600, 3), 90, np.uint8)):
            self.assertEqual(view.Sight(), view.look(frame, bank()))

    def test_without_the_pictures_no_card_is_known(self):
        """本机没有卡面图样：分不清幻彩卡，就一张都认不出来，也就一张都投不了。"""
        self.assertIsNone(view.templates(None))
        seen = view.look(Screen(1).star().img, None)
        self.assertIs(True, seen.inside)            # 圈和红叉都在
        self.assertIsNone(seen.card)

    def test_the_picture_is_left_alone(self):
        screen = Screen(1).star(counts=(1, 2, 3, 4, 5))
        before = screen.img.copy()
        seen = look(screen)
        view.count(screen.img, seen, 1, lambda part: "")
        view.aim(screen.img, seen, lambda part: "")
        self.assertTrue(np.array_equal(before, screen.img))


class ArcTests(unittest.TestCase):
    def test_colours(self):
        for colour in "红黄绿":
            for seed in range(6):
                with self.subTest(colour=colour, seed=seed):
                    self.assertEqual(colour, look(Screen(seed).star(ring=False).arc(colour)).arc)

    def test_a_white_line_inside_the_arc(self):
        """压住的时候准心里面也有一圈白的细线，半径 28；没压住时那一圈是 37，别弄混。"""
        for colour in "红黄绿":
            self.assertEqual(colour, look(Screen(1).star(ring=False).arc(colour, inner=True)).arc)

    def test_nothing_under_the_crosshair(self):
        self.assertEqual({""}, {look(Screen(seed).star()).arc for seed in range(6)})

    def test_an_unknown_colour_is_not_a_guess(self):
        self.assertIsNone(look(Screen(1).star(ring=False).arc("彩")).arc)

    def test_a_field_of_the_same_colour_is_no_arc(self):
        """准心对着一片黄树、一片青绿的水：到处都是这个颜色，不是一段弧。"""
        for colour in "红黄绿":
            screen = Screen(1).star(ring=False)
            cv2.circle(screen.img, (960, 540), 140, ARC[colour], -1)
            self.assertIsNone(look(screen).arc)
            self.assertEqual("", look(screen.ring()).arc)

    def test_on_real_pictures(self):
        """从真投的照片上裁下来的准心（没有号码）：上面六张压住了，下面六张没压住。没压住时有一圈白的，压住了就没有；
        黄土地、蓝翅膀、过场的闪光，颜色都够得上弧，不能信。夜里、大太阳底下白圈淡，也得认得出。"""
        sheet = cv2.imread(str(Path(__file__).parent / "images/capture_crosshair.jpg"))
        for n in range(12):
            screen = Screen(1).star(ring=False)
            screen.img[450:630, 870:1050] = sheet[n // 6 * 180:n // 6 * 180 + 180, n % 6 * 180:n % 6 * 180 + 180]
            with self.subTest(n):
                self.assertEqual("绿" if n < 6 else "", look(screen).arc)

    def test_the_arc_fades_or_is_cut(self):
        screen = Screen(1).star(ring=False)
        cv2.ellipse(screen.img, (966, 546), (58, 58), 0, -112, -40, ARC["绿"], 5, cv2.LINE_AA)
        self.assertIsNone(look(screen).arc)


# 真照片认出来的字（2026-12-22 首席真投的那几次）：字、左、上、右、下，按 1920×1080。号码不在这一块里
ROWS = {
    "异色火花雀": [("SPECIAL", 937, 429, 997, 450), ("Lv.68", 940, 447, 999, 464), ("100%", 885, 466, 980, 520), ("异色火花雀", 938, 461, 999, 477),
              ("5/5", 1098, 487, 1143, 516), ("星结卡加成", 1060, 527, 1168, 553), ("连结力影响", 1057, 557, 1164, 585)],
    "跟前的星彩加多利": [("SPECIAL", 905, 171, 1054, 220), ("Lv.71", 921, 218, 1006, 259), ("星彩加多利", 907, 256, 1060, 295), ("100%", 882, 470, 975, 515)],
    "闪光夜猫鸮和一只普通的": [("SPECIAI", 1002, 308, 1058, 326), ("Lv.74", 1004, 326, 1047, 343), ("夜猫鸭", 1012, 340, 1053, 358), ("94.2%", 876, 468, 978, 517),
                    ("Lv.74", 1286, 568, 1330, 586), ("夜猫鸮", 1293, 584, 1339, 604), ("980", 1125, 783, 1168, 806)],
    "名字没认出来": [("89m", 1306, 282, 1344, 304), ("SPECIAL", 1189, 355, 1278, 387), ("Lv.68M", 1193, 381, 1278, 409), ("Lv.69", 1256, 569, 1297, 590), ("焰火雀", 1261, 584, 1305, 604)],
    "只认出名字": [("30m", 758, 220, 801, 245), ("J", 984, 336, 996, 353), ("星彩焰翎龙", 934, 349, 995, 368), ("100%", 887, 468, 980, 516), ("3/5", 1098, 492, 1134, 510)],
    "打起来了": [("SPECIAL", 921, 375, 994, 399), ("Lv.73", 937, 403, 976, 420), ("-38", 673, 451, 722, 485), ("100%", 887, 470, 977, 516), ("5/5", 1101, 492, 1141, 514)],
    "打起来了，等级读花了": [("SPECIAL", 913, 405, 978, 424), ("$Lw73", 916, 432, 964, 446), ("星结卡加成", 1061, 529, 1169, 552)]}
# 普通的叠在特殊的下面，投出去抓到的就是那只普通的。前后五眼，字粘得一眼一个样
STACKED = [
    [("SPECIAL", 1025, 409, 1085, 433), ("Lv.73", 1030, 425, 1086, 446), ("星彩暖哦丁Lv.73", 1027, 440, 1119, 461), ("啵啵丁", 1087, 460, 1120, 474)],
    [("SPECIAI", 945, 399, 998, 417), ("Lv.73", 950, 417, 1002, 431), ("星彩LV.73", 942, 427, 1007, 456), ("啵啵丁", 972, 452, 1005, 466), ("100%", 886, 468, 977, 517)],
    [("SPECIAL", 952, 398, 1004, 415), ("Lv.73", 955, 414, 994, 431), ("LV.73", 939, 428, 997, 451), ("啵啵了", 947, 449, 979, 463), ("100%", 886, 468, 977, 517)],
    [("SPECIAI", 952, 395, 1005, 412), ("Lv.73", 957, 412, 993, 427), ("Lv.73", 921, 435, 960, 449), ("破啵丁", 975, 426, 1006, 440), ("啵啵丁", 926, 449, 961, 463)],
    [("Lv.73.73", 910, 415, 994, 440), ("SPECIA", 951, 406, 999, 424), ("啵啵丁星彩暖暖丁", 916, 432, 1006, 454), ("100%", 887, 469, 977, 517)],
    [("Lv.73SPECIAI", 899, 401, 990, 427), ("啵啵丁LV.73", 905, 418, 983, 438), ("星彩啵啵", 935, 434, 990, 448), ("100%", 876, 468, 977, 516)]]


class PlateTests(unittest.TestCase):
    """近了头上有名牌：彩色的 SPECIAL、等级、名字，一行压一行。特殊的就靠它认。"""

    def one(self, name):
        found = [plate for plate in view.plates(ROWS[name]) if plate.special]
        self.assertEqual(1, len(found), found)
        return found[0]

    def test_the_three_rows_are_one_plate(self):
        for name, want in (("异色火花雀", (970, 456, 68, "火花雀", "异色")), ("跟前的星彩加多利", (964, 238, 71, "加多利", "星彩")),
                           ("闪光夜猫鸮和一只普通的", (1026, 334, 74, "夜猫鸭", "特殊"))):
            with self.subTest(name):
                plate = self.one(name)
                self.assertEqual(want[2:], (plate.level, plate.name, plate.special))
                self.assertLess(abs(plate.x - want[0]) + abs(plate.y - want[1]), 4, plate)

    def test_a_row_may_be_missing(self):
        plate = self.one("名字没认出来")
        self.assertEqual((68, "", "特殊"), (plate.level, plate.name, plate.special))
        plate = self.one("只认出名字")
        self.assertEqual((None, "焰翎龙", "星彩"), (plate.level, plate.name, plate.special))
        self.assertLess(abs(plate.x - 965) + abs(plate.y - 344), 6, plate)          # 位置照样算到等级那一行

    def test_once_it_fights_there_is_no_name(self):
        for name in ("打起来了", "打起来了，等级读花了"):
            with self.subTest(name):
                plate = self.one(name)
                self.assertEqual((73, "", "特殊"), (plate.level, plate.name, plate.special))
                self.assertLess(abs(plate.size - 1), .12, "打起来以后 SPECIAL 那行字本来就大一号，不是离得近")

    def test_how_much_bigger_it_got(self):
        self.assertLess(abs(self.one("跟前的星彩加多利").size - 2.57), .1)
        self.assertLess(abs(self.one("异色火花雀").size - 1), .1)

    def test_ordinary_ones_beside_it(self):
        others = lambda name: [(plate.level, plate.name) for plate in view.plates(ROWS[name]) if not plate.special]
        self.assertEqual([(74, "夜猫鸮")], others("闪光夜猫鸮和一只普通的"))
        self.assertEqual([(69, "焰火雀")], others("名字没认出来"))
        for name in ("异色火花雀", "跟前的星彩加多利", "只认出名字", "打起来了", "打起来了，等级读花了"):
            with self.subTest(name):
                self.assertEqual([], others(name), "右边那几行加成、成功率、张数都不是名牌")

    def test_an_ordinary_one_overlapping_it(self):
        for n, rows in enumerate(STACKED):
            with self.subTest(n):
                plates = view.plates(rows)
                mine, = [plate for plate in plates if plate.special]
                others = [plate for plate in plates if not plate.special and plate.level]
                self.assertEqual(None if n == 4 else 73, mine.level)        # 第五眼两行「Lv.73」粘成一条，算在旁边那只头上
                self.assertEqual(1, len(others), plates)
                self.assertLess(abs(others[0].x - mine.x), 60)

    def test_a_name_alone_is_kept(self):
        plate, = view.plates([("拉加野猪", 994, 278, 1044, 294)])
        self.assertEqual((None, "拉加野猪", ""), (plate.level, plate.name, plate.special))

    def test_the_order_of_the_words_does_not_matter(self):
        rng = np.random.default_rng(3)
        for rows in (*ROWS.values(), *STACKED):
            want = {(plate.level, plate.name, plate.special) for plate in view.plates(rows)}
            for _ in range(5):
                self.assertEqual(want, {(plate.level, plate.name, plate.special) for plate in view.plates([rows[i] for i in rng.permutation(len(rows))])})

    def test_reading_real_pictures(self):
        """从真投的照片上裁下来的六小块（没有号码），真的认一遍字再归堆：贴在跟前的、空中往下看的、打起来的、普通的叠在下面的、闪光的、只有米数的。"""
        try:
            _, rows = view._tools()
        except (ImportError, OSError):
            self.skipTest("没有识字的模型")
        sheet = cv2.imread(str(Path(__file__).parent / "images/capture_plates.jpg"))
        want = (830, 160, [("星彩", 71)], 0), (783, 210, [("异色", 72)], 0), (806, 340, [("特殊", 73)], 0), (808, 380, [("星彩", 73)], 1), (880, 270, [("特殊", 74)], 0), (808, 400, [], 0)
        for n, (x, y, special, others) in enumerate(want):
            frame = np.zeros((1080, 1920, 3), np.uint8)
            frame[y:y + 140, x:x + 300] = sheet[n // 3 * 140:n // 3 * 140 + 140, n % 3 * 300:n % 3 * 300 + 300]
            plates = view.plates(view.words(frame, lambda part: [view._box(*row) for row in rows(part)], (x + 150, y + 70)))
            with self.subTest(n, plates=plates):
                self.assertEqual([level for _, level in special], [73 if plate.level == 75 else plate.level for plate in plates if plate.special])        # 打起来以后等级那行又小又淡，会认成 75
                self.assertTrue(all(plate.special in (kind, "特殊") for (kind, _), plate in zip(special, [plate for plate in plates if plate.special])))
                self.assertEqual(others, sum(plate.level is not None and not plate.special for plate in plates))

    def test_nothing_there(self):
        self.assertEqual((), view.plates([]))
        self.assertEqual((), view.plates([("25m", 936, 446, 980, 475), ("100%", 887, 469, 977, 516), ("5/5", 1098, 488, 1143, 516), ("星结卡加成", 1061, 530, 1168, 553), ("连结力影响", 1057, 558, 1164, 584)]))

    def test_where_it_looks(self):
        """整块正中刚好不用缩小就能认字；知道它在哪以后，只看它周围。"""
        seen = []
        def boxes(part):
            seen.append(part.shape[:2])
            return [SimpleNamespace(name="SPEC IAL", x=10., y=20., width=58., height=18.)]
        for size in ((1920, 1080), (1280, 720), (2560, 1440)):
            frame = np.zeros((size[1], size[0], 3), np.uint8)
            (text, x0, y0, x1, y1), = view.words(frame, boxes)
            self.assertEqual(("SPECIAL", 490, 34, 548, 52), (text, *(round(v) for v in (x0, y0, x1, y1))))
            self.assertEqual((856, 960), seen[-1])
            (text, x0, y0, x1, y1), = view.words(frame, boxes, (900, 300))
            self.assertEqual((580, 130), (round(x0), round(y0)))
            self.assertEqual((400, 660), seen[-1])
            view.words(frame, boxes, (300, 900))                    # 靠边的不出界
        self.assertEqual([], view.words(None, boxes))


class HealthTests(unittest.TestCase):
    def test_the_bar_at_the_bottom(self):
        for part in (1., .94, .5, .1):
            screen = Screen(1)
            cv2.rectangle(screen.img, (829, 998), (829 + round(311 * part), 1003), (255, 255, 255), -1)
            self.assertAlmostEqual(part, view.health(screen.img), delta=.02)
        self.assertIsNone(view.health(Screen(1).img))
        self.assertIsNone(view.health(None))


class CountTests(unittest.TestCase):
    """剩几张：只把数字的笔画抠出来，并排写三遍再认，三遍一样才算。"""

    def seen(self, n, chosen=1, slot=1):
        screen = Screen(2).star(PAGE, chosen, [n] * 5)
        asked = []

        def read(part):
            asked.append(part)
            return self.reply(len(asked), n)
        return view.count(screen.img, look(screen), slot, read), asked

    def reply(self, turn, n):
        return " ".join([str(n)] * 3)

    def test_reads(self):
        for n in (4, 5, 17, 141, 689, 1204):
            for chosen, slot in ((1, 1), (1, 2), (3, 3), (3, 5)):
                with self.subTest(n=n, chosen=chosen, slot=slot):
                    self.assertEqual(n, self.seen(n, chosen, slot)[0])

    def test_only_the_digits_are_shown_to_the_reader(self):
        """卡的白边、花纹都抹掉：拿去认的图里，数字以外全黑，三遍一模一样。"""
        _, (part, *_) = self.seen(4)
        grey = part.min(axis=2)
        columns = np.nonzero(grey.max(axis=0) > 100)[0]
        runs = np.split(columns, np.nonzero(np.diff(columns) > 8)[0] + 1)
        self.assertEqual(3, len(runs))
        widths = {len(run) for run in runs}
        self.assertLessEqual(max(widths) - min(widths), 2)
        self.assertLess((grey > 100).mean(), .25)

    def test_three_different_answers_are_no_answer(self):
        for said in ("141 141 147", "141141", "141", "111", "", "4", "1O1 1O1 1O1", "0 0 0", "abc", "44"):
            with self.subTest(said):
                self.reply = lambda turn, n: said
                self.assertIsNone(self.seen(141)[0])

    def test_tries_a_second_size(self):
        self.reply = lambda turn, n: "" if turn == 1 else "141141141"
        self.assertEqual(141, self.seen(141)[0])

    def test_digits_that_touch_each_other(self):
        """真照片上裁下来的（只有数字）：「3」和后面那位常粘成一块，有一张还和花纹连在一起。丢掉粘着的那块，134 就成了 1。"""
        try:
            _, rows = view._tools()
        except (ImportError, OSError):
            self.skipTest("没有识字的模型")
        sheet, sight = cv2.imread(str(Path(__file__).parent / "images/capture_counts.png")), view.Sight(True, 1, (view.Slot(GOLD_CARD, 136, 378),))
        for n, wanted in enumerate((134, 134, 138, 136, 135, 140, 141, 137)):
            frame = np.zeros((1080, 1920, 3), np.uint8)
            frame[364:392, 102:170] = sheet[28 * n:28 * n + 28]
            with self.subTest(n, wanted=wanted):
                self.assertEqual(wanted, view.count(frame, sight, 1, lambda part: "".join(text for _, (text, _) in sorted(rows(part), key=lambda row: row[0][0][0]))))
                self.assertIsNone(view.count(frame, sight, 1, lambda part: "111"), "认出来的位数和亮块对不上，就是没看清")

    def test_a_smaller_screen(self):
        """1280×720 的真图上裁下来的五小块。以前照大画面的门槛切，笔画断成几截，184 读成 1、348 读成 4。"""
        try:
            _, rows = view._tools()
        except (ImportError, OSError):
            self.skipTest("没有识字的模型")
        sheet = cv2.imread(str(Path(__file__).parent / "images/capture_counts_720.png"))
        for n, (wanted, x, y) in enumerate(((348, 136, 378), (184, 126, 509), (569, 126, 621), (999, 126, 733), (19, 126, 845))):
            frame, left, top = np.zeros((720, 1280, 3), np.uint8), round((x - 34) * 2 / 3), round((y - 14) * 2 / 3)
            frame[top:top + 20, left:left + 46] = sheet[20 * n:20 * n + 20]
            frame[0], frame[-1], frame[:, 0], frame[:, -1] = 40, 40, 40, 40          # 四边不是黑的，整张都是游戏画面
            with self.subTest(wanted):
                self.assertEqual(wanted, view.count(frame, view.Sight(True, 1, (view.Slot(GOLD_CARD, x, y),)), 1,
                                                    lambda part: "".join(text for _, (text, _) in sorted(rows(part), key=lambda row: row[0][0][0]))))

    def test_nothing_written_there(self):
        screen = Screen(2).star(PAGE[:2], 1)
        for slot in (1, 2, 3):
            self.assertIsNone(view.count(screen.img, look(screen), slot, lambda part: self.fail("没有数字也去认")))
        self.assertIsNone(view.count(screen.img, view.Sight(), 1, lambda part: "1 1 1"))


class RateTests(unittest.TestCase):
    def test_both_looks_must_agree(self):
        screen = Screen(1).star(ring=False).arc("黄", "48.3%")
        self.assertAlmostEqual(.483, view.rate(screen.img, screen.read))
        for first, second in (("48.3%", "43.3%"), ("48.3%", ""), ("", "48.3%"), ("483%", "483%"), ("48.%", "48.%"), ("..3%", "..3%"), ("0483%", "0483%"), ("0.75%", "0.7%"), ("0.755%", "0.755%")):
            with self.subTest(first=first, second=second):
                said = iter((first, second))
                self.assertIsNone(view.rate(screen.img, lambda part: next(said, "")))

    def test_a_plate_right_above_the_number(self):
        """压着的那只的名牌常常就在数字头顶上：一起切进来，会读成「Lv.2166.8%」，投不出去（主人录像第 19 张）。"""
        screen = Screen(1).star(ring=False).arc("绿", "66.8%").text("Lv.21", 905, 447)
        self.assertAlmostEqual(.668, view.rate(screen.img, screen.read))
        with patch.object(view, "RATE", (850, 440, 1020, 522)):
            self.assertIsNone(view.rate(screen.img, screen.read), "以前那样切")

    def test_ways_to_write_it(self):
        for text, want in (("100%", 1.), ("1.4%", .014), ("0.5 %", .005), ("0%", 0.), ("48.3", .483), ("48.3％", .483), ("°7.0%", .07), ("100of", 1.), ("0.75%", .0075), ("0.75 %连", .0075)):
            with self.subTest(text):
                self.assertAlmostEqual(want, view.rate(Screen(1).img, lambda part: text))

    def test_one_of_the_looks_keeps_only_white_strokes(self):
        """弧、背景都是有颜色的，数字是白的：有一眼只看白的，两眼一样才信。"""
        parts = []
        view.rate(Screen(1).star(ring=False).arc("绿", "100%").img, lambda part: parts.append(part) or "100%")
        spread = [int((part.max(axis=2).astype(int) - part.min(axis=2)).max()) for part in parts]
        self.assertEqual(2, len(parts))
        self.assertGreater(max(spread), 100)
        self.assertEqual(0, min(spread))


class AimTests(unittest.TestCase):
    def aim(self, screen):
        return view.aim(screen.img, look(screen), screen.read)

    def on(self, colour="黄", shown="48.3%", board=("星结卡加成", "同名奇波加成"), seed=1):
        return Screen(seed).star(ring=False).arc(colour, shown, board)

    def test_on_a_kibo(self):
        for colour, text, want in (("红", "1.4%", .014), ("黄", "48.3%", .483), ("绿", "100%", 1.)):
            got = self.aim(self.on(colour, text))
            self.assertIs(True, got.ready)
            self.assertAlmostEqual(want, got.shown)
            self.assertEqual((colour, ""), (got.colour, got.why))

    def test_nothing_under_it(self):
        got = self.aim(Screen(1).star())
        self.assertEqual((False, None, ""), (got.ready, got.shown, got.why))

    def test_the_number_lingers_after_leaving(self):
        """准心移开以后，成功率还会停一会儿，右边那几行加成马上没了：不算压住。"""
        self.assertIsNone(self.aim(self.on(board=())).ready)
        lingering = Screen(1).star().text("48.3%", 905, 484)
        self.assertIs(False, self.aim(lingering).ready)

    def test_anything_unclear_is_not_ready(self):
        for name, screen in (("没有数字", self.on(shown=None)), ("颜色和数字对不上", self.on("绿", "2.0%")), ("颜色和数字对不上", self.on("红", "95.0%")),
                             ("弧认不出颜色", self.on("彩", "100%"))):
            with self.subTest(name):
                self.assertIsNone(self.aim(screen).ready)

    def test_the_board_says_why_not(self):
        for board, why in (("等级过高", "等级"), ("血量过高", "血"), ("已达本周上限", "这一周"), ("敌方召唤物", "召唤"), ("该星结卡不适配", "这种卡"), ("狂暴状态", "狂暴"),
                           ("凶兽种", "凶兽"), ("剧情任务奇波", "剧情")):
            for screen in (self.on(board=(board,)), Screen(1).star().text(board, 1084, 531)):
                with self.subTest(board):
                    got = self.aim(screen)
                    self.assertIs(False, got.ready)
                    self.assertIn(why, got.why)
                    self.assertEqual(view.said(board).kind, got.kind)          # 手要照它决定是再试、走近，还是算了

    def test_outside_the_star_link_screen(self):
        screen = Screen(1).text("48.3%", 905, 484).text("星结卡加成", 1047, 452)
        self.assertIsNone(self.aim(screen).ready)

    def test_the_rainbow_card_in_hand(self):
        """选中的是幻彩卡：压得再准、把握再大也不许投。"""
        for n in (1, 2):
            screen = Screen(1).star((RAINBOW, GOLD_CARD) if n == 1 else (GOLD_CARD, RAINBOW), n, ring=False).arc("绿", "100%")
            got = self.aim(screen)
            self.assertEqual((False, "rainbow"), (got.ready, got.kind))
            self.assertIn("幻彩", got.why)

    def test_no_card_known_is_not_ready(self):
        """压住了也没用：选中的是哪种卡没认出来，就不能投。"""
        got = view.aim(self.on().img, view.look(self.on().img, None), self.on().read)
        self.assertIsNone(got.ready)


class RimTests(unittest.TestCase):
    """介绍页上那只身上有没有一圈亮黄的描边（闪光的才有）。画是照实拍的颜色画的；真图五张另外对过：两张有、三张没有。"""

    def page(self, rim=True, body=(60, 120, 90), ground=(110, 160, 205)):
        image = np.full((1080, 1920, 3), ground, np.uint8)
        cv2.ellipse(image, (700, 420), (150, 110), 0, 0, 360, body, -1)
        cv2.circle(image, (600, 330), 45, body, -1)
        if rim:
            shape, _ = cv2.findContours((np.abs(image.astype(int) - body).sum(2) == 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            cv2.drawContours(image, shape, -1, (90, 235, 250), 6, cv2.LINE_AA)
        return image

    def test_the_bright_yellow_outline(self):
        for ground in ((110, 160, 205), (200, 120, 50), (90, 160, 120)):         # 岩、水、草三种底色
            with self.subTest(ground=ground):
                self.assertTrue(view.rimmed(self.page(ground=ground)))
                self.assertTrue(view.rimmed(cv2.resize(self.page(ground=ground), (1280, 720), interpolation=cv2.INTER_AREA)))
                self.assertFalse(view.rimmed(self.page(False, ground=ground)))
                self.assertFalse(view.rimmed(self.page(False, body=(60, 220, 240), ground=ground)), "身上本来就是黄的，不算")
        self.assertFalse(view.rimmed(None))

    def test_the_gold_ring_on_the_right_is_not_it(self):
        """右边那个「先天」外面也有金圈。"""
        image = self.page(False)
        cv2.circle(image, (1380, 355), 160, (60, 190, 250), 10, cv2.LINE_AA)
        self.assertFalse(view.rimmed(image))


class SaidTests(unittest.TestCase):
    def test_every_sentence_the_game_has(self):
        for text, kind in {
                "星结成功！": "caught", "奇波星结进度 3/5": "caught", "Lv.9 嘟噜 奇波星结进度3/5": "caught",
                "它跑了！看来是惹它不高兴了……": "fled",
                "奇波等级过高，暂无法星结": "never", "无法与凶兽种进行星结": "never", "无法与剧情任务中的奇波进行星结": "never", "该奇波不可星结": "never",
                "本周强力奇波星结次数已达上限": "never", "该奇波为异色奇波，无法使用幻彩的星结卡星结": "never",
                "奇波小屋已满，无法星结": "full", "奇波已达上限": "full",
                "星结卡不足": "empty", "未持有任何星结卡": "empty",
                "奇波血量过高，无法星结": "hp", "目标距离过远，无法星结": "far",
                "进入战斗中，无法星结奇波": "fight", "正在进入战斗，暂时无法进行星结。": "fight",
                "当前状态(下)无法星结": "here", "当前场景无法星结": "here", "骑乘状态无法星结": "here", "联机模式下，当前区域禁止使用星结功能": "here",
                "星结冷却中": "wait", "奇波星结冷却未完成": "wait",
                "当前没有可星结的奇波": "aim", "请选择一个目标进行星结": "aim"}.items():
            with self.subTest(text):
                got = view.said(text)
                self.assertEqual(kind, got.kind)
                self.assertTrue(got.why.endswith("。"))
                self.assertIsNone(re.search(r"[A-Za-z]", got.why))

    def test_ordinary_words_mean_nothing(self):
        for text in ("", "切换星结卡 星结 退出星结模式 G", "Space Shift G ~ 141 4", "星结卡加成 星识等级影响 连结力影响 累积星结加成 低血量加成 同名奇波加成 料理加成", "48.3%",
                     "使用后提高星结成功率", "星结成功率 48.3%"):
            with self.subTest(text):
                self.assertEqual(view.Said(), view.said(text))

    def test_the_big_english_letters(self):
        """抓到以后正中写着 STARLINK，花体字，每次认出来都差一两个字母；已经有的那种接着飘「EXP+」。这些都是真投时认到的。"""
        for text in ("STARLNK", "STARIEN", "USTARLNK", "STVRINE", "STARINK", "STARUINK", "STARIINK", "SPARUNK", "SPARTINK", "TARLINK", "TARENK", "EXP+39", "连结力影响EXP+39星结卡加成5/5"):
            with self.subTest(text):
                self.assertEqual("caught", view.said(text).kind)
        for text in ("Shift退出星结模式切换星结卡SpaceCtrlG", "SPECIAL Lv.73", "BATTLE", "ELITE Lv.75", "START"):
            with self.subTest(text):
                self.assertEqual("", view.said(text).kind)

    def test_where_the_result_is_written(self):
        """正中的 STARLINK，底下那排按钮和最后一行，左上角的名字。左下角的号码不看。"""
        screen = Screen(1).text("STARLINK", 1000, 420).text("一键放生", 640, 926).text("点击空白区域关闭", 930, 1000).text("异色叶冠驼", 160, 128).text("号码", 120, 1060)
        seen = view.text(screen.img, lambda part: screen.read(part))
        self.assertEqual({"STARLINK", "一键放生点击空白区域关闭", "异色叶冠驼"}, set(seen.split()))
        self.assertEqual("page", view.said(seen).kind)
        self.assertEqual("", view.text(None, screen.read))

    def test_the_ledger_does_not_require_the_release_button(self):
        self.assertTrue(view.page(Screen(1).img, lambda _: "选择小屋查看详情点击空白区域关闭"))

    def test_the_page_of_a_new_kibo_right_now(self):
        """点它的空白之前最后看一眼：只认底下那一条，又快又准。按钮、「点击空白区域关闭」两样都在才算。"""
        asked = []
        for words, fine in ((("一键放生", "选择小屋", "点击空白区域关闭"), True), (("一键放生", "选择小屋"), False), (("点击空白区域关闭",), False), ((), False)):
            screen = Screen(1).text("切换星结卡", 900, 300)
            for n, word in enumerate(words):
                screen.text(word, 620 + 200 * n, 926 + 34 * n)
            with self.subTest(words):
                self.assertEqual(fine, view.page(screen.img, lambda part: asked.append(part.shape[:2]) or screen.read(part)))
        self.assertFalse(view.page(None, screen.read))
        self.assertEqual({(160, 960)}, set(asked))

    def test_what_the_game_said_when_it_would_not_open(self):
        """进不去星结界面时，只看正中弹出来的那一句。左边的任务、飘着的经验、准心没对着谁，都不是缘故。"""
        for words, why in (((("进入战斗中，无法星结奇波", 820, 300),), "正在战斗，现在不能星结。"), ((("主线：剧情任务", 60, 420),), ""), ((("EXP+12", 900, 500),), ""),
                           ((("当前没有可星结的奇波", 820, 300),), ""), ((("一键放生", 640, 926),), ""), ((), "")):
            screen = Screen(1)
            for word in words:
                screen.text(*word)
            with self.subTest(words):
                self.assertEqual(why, view.refusal(screen.img, screen.read).why)
        self.assertEqual("", view.refusal(None, screen.read).why)

    def test_spaces_and_line_breaks_do_not_matter(self):
        self.assertEqual("never", view.said("奇波等级 过高\n暂无法星结").kind)

    def test_a_success_wins_over_leftovers(self):
        """成了的画面上可能还留着别的提示，别因此当成没成，再去投一张。"""
        self.assertEqual("caught", view.said("星结冷却中 星结成功！").kind)

    def test_new_kibo_page(self):
        """第一次抓到的会停在一页上等人点。那一页有「一键放生」，绝不能按。"""
        got = view.said("嘟噜 Lv.9 选择小屋 一键放生 查看详情 点击空白区域关闭")
        self.assertEqual("page", got.kind)
        self.assertEqual("caught", view.said("星结成功！ 点击继续").kind)


class CheckTests(unittest.TestCase):
    """对着图片核对的那条命令：首席拍了新图，先用它看认成什么样。"""

    def test_prints_what_it_sees(self):
        screen, out = Screen(1).star(ring=False).arc("黄", "48.3%"), io.StringIO()
        with contextlib.redirect_stdout(out):
            view.show(screen.img, bank(), screen.read)
        for word in ("在星结界面里", "「普通的星结卡」", "黄", "48.3%", "可以投"):
            self.assertIn(word, out.getvalue())

    def test_a_file_that_is_no_picture(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as out:
            (Path(folder) / "坏的.png").write_bytes(b"not a picture")
            view.main([str(Path(folder) / "坏的.png"), str(Path(folder) / "没有.png")], tools=lambda: (None, lambda image: self.fail("没有图也去认字")))
        self.assertEqual(2, out.getvalue().count("打不开"))

    def test_warns_about_the_rainbow_card(self):
        screen, out = Screen(1).star((RAINBOW, GOLD_CARD), 1), io.StringIO()
        with contextlib.redirect_stdout(out):
            view.show(screen.img, bank(), screen.read)
        self.assertIn("幻彩卡，不许投", out.getvalue())


@unittest.skipUnless(SHOTS.is_dir() and plan.faces(), "这台电脑上没有星结界面的真图或卡面")
class RealPictureTests(unittest.TestCase):
    """真图只看像素的那几样，不认字，不到一秒。"""

    def setUp(self):
        self.bank = view.templates(plan.faces())

    def load(self, path):
        return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)

    def test_new_account(self):
        for name, inside in (("0_没进", False), ("1_进去", True), ("2_转了45度", True), ("3_按了Tab", True), ("4_再按G", False)):
            with self.subTest(name):
                seen = view.look(self.load(SHOTS / f"骑着悬空_{name}.png"), self.bank)
                self.assertIs(inside, seen.inside)
                if inside:
                    self.assertEqual((1, "1000009", "", True), (seen.chosen, seen.card, seen.arc, seen.more))
                    self.assertEqual(("1000009", RAINBOW, "", "", ""), tuple(s.key for s in seen.slots))

    @unittest.skipUnless(OLD.is_file(), "旧号那张图不在")
    def test_old_account(self):
        seen = view.look(self.load(OLD), self.bank)
        self.assertEqual((True, 1, "", True), (seen.inside, seen.chosen, seen.arc, seen.more))
        self.assertEqual(("1000004", "1000006", "1000005", "1000009", RAINBOW), tuple(s.key for s in seen.slots))


if __name__ == "__main__":
    unittest.main()
