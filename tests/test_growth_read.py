"""从画面读现状：全用画出来的假画面，不依赖本机截图和游戏资料。

假画面的位置是另外照真实截图量的，故意不从 read.py 里取：那边写歪了，这里就会失败。
假识字只认画面里真看得见的东西：每个词画成一块独有的颜色，切到的那一块里露全了才算看见；背包里的数字是真画出来的字形。
"""
import csv
import json
import random
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from src.kibo.battle import roster
from src.kibo.growth import plan_growth, read
from src.kibo.petbox.data import Book
from tests.test_growth_data import BLUE, GOLD, RED1, RED2, RED3, sample
from tools import build_item_icons as builder

DIGITS = {"0": "01110 10001 10001 10001 10001 10001 01110", "1": "010 110 010 010 010 010 111", "2": "01110 10001 00001 00010 00100 01000 11111",
          "3": "11110 00001 00001 01110 00001 00001 11110", "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
          "6": "01110 10000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 00100 00100 00100", "8": "01110 10001 10001 01110 10001 10001 01110",
          "9": "01110 10001 10001 01111 00001 00001 01110"}
DIGITS = {n: np.array([[int(v) for v in row] for row in rows.split()], np.uint8) for n, rows in DIGITS.items()}
LINE = {0: (182, 172, 150), 1: (141, 212, 42), 2: (255, 180, 61), 3: (255, 98, 150), 4: (47, 186, 255)}      # 格子下沿那条品质线
CARD = {0: (218, 220, 220), 1: (200, 232, 216), 2: (240, 226, 200), 3: (242, 214, 220), 4: (204, 226, 240)}
TAB = {"详情": 160, "星赐": 317, "装备": 474, "定弦": 632, "资料": 789}
NODES = (1109, 440), (1238, 586), (1385, 399), (1520, 671), (1635, 486)
SLOTS = (1369.1, 636.4), (1462.9, 668.4), (1553.7, 636.4), (1646.1, 668.4), (1736.6, 636.4)
STONES = {RED1: "红石一", RED2: "红石二", RED3: "红石三", BLUE: "蓝石一"}
SPECIES = [{"id": 501, "name": "小鸟", "also": ["星彩小鸟"]}, {"id": 502, "name": "大鸟"}, {"id": 503, "name": "双生鸟"}, {"id": 504, "name": "双生鸟"}]


def art(seed, wide=250, tall=250):
    """一张编的图标：几块颜色拼的，四周透明。"""
    rng = np.random.default_rng(seed)
    out = np.zeros((tall, wide, 4), np.uint8)
    for _ in range(7):
        at = (int(rng.integers(.3 * wide, .7 * wide)), int(rng.integers(.3 * tall, .7 * tall)))
        size = (int(rng.integers(.1 * wide, .24 * wide)), int(rng.integers(.1 * tall, .24 * tall)))
        cv2.ellipse(out, at, size, int(rng.integers(0, 180)), 0, 360, (*(int(v) for v in rng.integers(20, 235, 3)), 255), -1, cv2.LINE_AA)
    return out


ART = {RED1: art(1), RED2: art(2), RED3: art(3), BLUE: art(4), "3:7": art(7), "3:98": art(9)}
GEAR = {"9001": art(21, 130, 228), "9002": art(22, 130, 228)}
COIN = art(31, 50, 50)
GEARS = {**sample().part("gears"), "9002": {"name": "木盾", "rarity": 0, "levels": [{}] * 3, "stars": []}}


def pack():
    """图标资料。3:98 和 3:99 共用一张图、同一种品质；3:7 是养成用不到的东西。"""
    info = {RED1: ("红石一", 1, 32), RED2: ("红石二", 2, 32), RED3: ("红石三", 4, 32), BLUE: ("蓝石一", 1, 32), "3:7": ("旧玩具", 1, 31),
            "3:98": ("同名货", 3, 32), "3:99": ("同名货二", 3, 32), "3:12a": ("别的红石", 3, 32)}
    keys = ((RED1,), (RED2, "3:12a"), (RED3,), (BLUE,), ("3:7",), ("3:98", "3:99"))
    return read.Icons(np.stack([builder.item_tile(ART[row[0]]) for row in keys]), keys, info,
                      np.stack([builder.gear_tile(a) for a in GEAR.values()]), tuple(GEAR), builder.coin_tile(COIN))


KNOW = read.Know(sample(gears=GEARS), Book({"version": "1", "species": SPECIES}), pack())


class Screen:
    """一张 1920×1080 的假画面。每个方法画一块，返回自己，可以连着写。"""

    def __init__(self, seed=0):
        rng = np.random.default_rng(seed)
        self.img = cv2.resize(rng.integers(92, 118, (27, 48, 3), np.uint8), (1920, 1080), interpolation=cv2.INTER_CUBIC)
        self.words = {}

    def word(self, text, x, y, w=0, h=20):
        """一个词：画成一块独有的颜色。"""
        n = len(self.words) + 1
        assert n < 50, "颜色不够用了"
        colour = (8 + 40 * (n % 5), 200 - 34 * (n // 5 % 5), 24 + 130 * (n // 25))
        w = w or sum(11 if c.isascii() else 19 for c in text)
        x0, y0 = round(x - w / 2), round(y - h / 2)
        self.img[y0:y0 + h, x0:x0 + w] = colour
        self.words[n] = text
        return self

    def digits(self, text, x, y):
        """真画出来的数字：高 14，中间隔 2。"""
        glyphs = [np.kron(DIGITS[c], np.ones((2, 2), np.uint8)) for c in text]
        left = round(x - (sum(g.shape[1] + 2 for g in glyphs) - 2) / 2)
        for g in glyphs:
            self.img[round(y) - 7:round(y) + 7, left:left + g.shape[1]][g > 0] = 232
            left += g.shape[1] + 2
        return self

    def paste(self, image, cx, cy, wide, tall=None, fade=1.):
        """照游戏那样贴一张带透明度的图：直接取样，不做平滑。"""
        tall = tall or wide
        x0, y0 = int(cx - wide / 2) - 2, int(cy - tall / 2) - 2
        w, h = int(wide) + 5, int(tall) + 5
        kx, ky = wide / image.shape[1], tall / image.shape[0]
        move = np.float64([[kx, 0, cx - x0 - wide / 2 + kx / 2 - .5], [0, ky, cy - y0 - tall / 2 + ky / 2 - .5]])
        soft = image.astype(np.float32)
        soft[..., :3] *= soft[..., 3:] / 255
        layer = cv2.warpAffine(soft, move, (w, h), flags=cv2.INTER_LINEAR)
        back = self.img[y0:y0 + h, x0:x0 + w]
        back[:] = (layer[..., :3] * fade + back * (1 - fade * layer[..., 3:] / 255)).round().clip(0, 255)
        return self

    # ---- 角色页 ----

    def hero_page(self, tab="详情", slot=2, heads=9, top=152.):
        self.img[1012:1055, 22:1897] = 42
        cv2.rectangle(self.img, (TAB[tab] - 90, 1017), (TAB[tab] + 91, 1049), (255, 255, 255), -1)
        for name, x in TAB.items():
            self.word(name, x + 12 * (name == tab), 1033)
        for i in range(heads):
            at = 82, round(top + 97.6 * i)
            cv2.circle(self.img, at, 33, (70, 60, 90), -1)
            if i + 1 == slot:
                cv2.circle(self.img, at, 42, (255, 255, 255), 5)
            else:
                cv2.circle(self.img, at, 35, (58, 188, 244) if i % 3 else (240, 106, 160), 3)
        return self

    def detail(self, name="阿木", level="6", exp="150/600", rank="IV", skills=("Lv.2", "Lv.5", "Lv.2", "Lv.1", "Max"), kibo="4小鸟"):
        self.word(name, 1563, 271, 40 * len(name), 38).word("破坏", 1575, 312)
        self.word(level, 1455, 363).word(exp, 1714 - 5 * len(exp), 362, 9 * len(exp), 14)
        if rank:
            self.word(rank + "临阶度", 1414, 422, 80, 20)
        for i, (name, value) in enumerate((("生命", "8171"), ("攻击", "1537"), ("防御", "324"), ("破韧值", "955"), ("暴击率", "5.0%"), ("超限强度", "179"))):
            y = round(495 + 34.7 * i)
            self.word(name, 1401 + 9 * len(name), y, 18 * len(name)).word(value, 1757 - 5 * len(value), y, 10 * len(value))
        for i, text in enumerate(skills):
            if text:
                self.word(text, 1392 + 86 * i, 812, 38, 16)
        return self.word(kibo, 222, 932, 112, 20) if kibo else self

    def host(self):
        """主角：写的是玩家起的名字，属性圆标是「无」。"""
        cv2.circle(self.img, (1387, 367), 20, (228, 209, 165), -1)
        cv2.circle(self.img, (1387, 367), 7, (255, 255, 255), -1)
        return self

    def runes(self, stones, dark=(), faded=(), now=True, rank="I", hide=(), button="临阶"):
        if now:
            self.word("当前", 1382, 116)
        if rank:
            self.word(rank, 1383, 167, 50, 60)
        for i, ((x, y), key) in enumerate(zip(NODES, stones)):
            self.paste(ART[key], x, y, 115.2, fade=.35 if i in faded else 1.)
            if i not in hide:
                self.word(STONES[key] + "·辉", x, y + 91, 130, 24)
            if i in dark:
                self.word("未赐予", x + 50, y - 49, 56, 18)
        return self.word(button, 1743, 940, 44, 24)

    def gear(self, worn=("9001",) * 5, levels=("+0", "+1", "+2", "+3", "+0"), soul="8", cap="100"):
        if soul:
            self.word(soul, 1455, 334, 38, 25).word(cap, 1483, 350, 31, 14)
        for (x, y), key, level in zip(SLOTS, worn, levels):
            cv2.rectangle(self.img, (round(x) - 36, round(y) - 74), (round(x) + 36, round(y) + 74), (10, 24, 34), -1)
            if key:
                self.paste(GEAR[key], x, y, 104, 182.4)
                self.word(level, x + 16, y + 50, 22, 16)
        return self

    # ---- 背包 ----

    def bag_page(self, tab=2, coin="188889", money=True):
        self.img[60:960, 150:1340] = self.img[60:960, 150:1340] // 3
        self.word("背包", 118, 47, 50, 30)
        cv2.rectangle(self.img, (172, 238), (200, 262), (255, 255, 255), -1)
        for i, x in enumerate((525, 702, 878, 1053), 1):
            cv2.rectangle(self.img, (x - 11, 179), (x + 11, 201), (215, 243, 255) if i == tab else (96, 96, 96), -1)
        self.img[24:64, 1430:1810] = 40
        self.word("137987", 1543, 45, 74, 18)
        if money:
            self.paste(COIN, 1650, 43.5, 40)
        return self.digits(coin, 1744, 45)

    def cell(self, row, col, key, count, rarity=1, shift=0, picked=False, clock=False):
        """第 row 行第 col 格（从 1 数起），整排往下挪 shift。"""
        cx, cy = round(313 + 119.25 * (col - 1)), 297 + 133 * (row - 1) + shift
        top, line = cy - 60, cy + 33
        bottom = min(cy + 60, 932)          # 列表下边界
        layer = self.img.copy()
        cv2.rectangle(self.img, (cx - 53, top), (cx + 53, line), CARD[rarity], -1)
        if key:
            self.paste(ART[key], cx, cy - 13, 94.46)
        if clock:
            cv2.circle(self.img, (cx - 38, cy + 16), 11, (30, 40, 50), -1)
        cv2.rectangle(self.img, (cx - 53, line), (cx + 53, line + 3), LINE[rarity], -1)
        cv2.rectangle(self.img, (cx - 53, line + 4), (cx + 53, cy + 60), (42, 30, 29), -1)
        if count is not None:
            self.digits(str(count), cx, cy + 49)
        if picked:
            cv2.rectangle(self.img, (cx - 56, top - 3), (cx + 56, cy + 62), (231, 250, 255), 4)
        for a, b in ((0, 231), (bottom if bottom < cy + 60 else 1080, 1080)):      # 露在列表外面的看不见
            self.img[a:b, cx - 60:cx + 60] = layer[a:b, cx - 60:cx + 60]
        return self

    def panel(self, name, count):
        self.img[205:245, 1368:1500] = 40
        return self.digits(str(count), 1376 + 6 * len(str(count)), 229).word(name, 1583, 379, 22 * len(name), 26)

    # ---- 编队 ----

    def team_page(self, first=True):
        self.word("编队", 118, 47, 50, 30)
        cv2.rectangle(self.img, (712, 28) if first else (980, 28), (940, 67) if first else (1210, 67), (240, 240, 240), -1)
        return self

    def label(self, name, level, x, y, elements=(), hero=False):
        self.word(name, x, y, 19 * len(name)).word(f"Lv.{level}", x - 105, y + 1, 52, 20)
        for i, colour in enumerate(elements):
            at = x - (82 if hero else 48) + 30 * i, y + 33
            cv2.circle(self.img, at, 11, colour, -1, cv2.LINE_AA)
            cv2.circle(self.img, at, 4, (255, 255, 255), -1, cv2.LINE_AA)
        return self

    # ---- 假识字 ----

    def ocr(self, image):
        """给一小块画面，返回看见的词。放大过也认得，颜色块中间那些像素不会变。"""
        part = image.astype(np.int16)
        steps = [(part[..., 0] + 12) // 40, (217 - part[..., 1]) // 34, (part[..., 2] + 41) // 130]
        exact = [8 + 40 * steps[0], 200 - 34 * steps[1], 24 + 130 * steps[2]]
        hit = np.all([(np.abs(part[..., i] - exact[i]) <= 4) & (steps[i] >= 0) & (steps[i] < (5, 5, 2)[i]) for i in range(3)], axis=0)
        code, out = np.where(hit, steps[0] + 5 * steps[1] + 25 * steps[2], 0), []
        for n in np.nonzero(np.bincount(code.ravel(), minlength=1)[1:] >= 20)[0] + 1:
            if n in self.words:
                stats = cv2.connectedComponentsWithStats((code == n).astype(np.uint8))[2][1:]
                x, y, w, h, _ = max(stats, key=lambda row: row[4])          # 图标里碰巧也有这种颜色的小点，不算
                if x and y and x + w < image.shape[1] and y + h < image.shape[0]:       # 顶到边上的是被切掉了一截
                    out.append(box(self.words[n], x, y, w, h))
        return out or self.numbers(image)       # 切出来的一块里不会又有词又有画出来的数字

    @staticmethod
    def numbers(image):
        grey = image.min(axis=2)
        if grey.size == 0 or np.median(grey) > 80:
            return []
        _, _, stats, _ = cv2.connectedComponentsWithStats((grey > 110).astype(np.uint8), connectivity=8)
        found = sorted(tuple(int(v) for v in s[:4]) for s in stats[1:] if s[3] >= 12 and s[2] < 1.2 * s[3])
        text = ""
        for x, y, w, h in found:
            glyph = grey[y:y + h, x:x + w] > 110
            size = lambda g: (g.shape[1], g.shape[0])
            fit = {n: np.abs(cv2.resize(glyph.astype(np.float32), size(g), interpolation=cv2.INTER_AREA) - g).mean()
                   for n, g in DIGITS.items() if abs(w / h - g.shape[1] / 7) < .15}
            text += min(fit, key=fit.get) if fit else "?"
        return [box(text, found[0][0], found[0][1], found[-1][0] + found[-1][2] - found[0][0], found[0][3])] if text else []


def box(name, x, y, w, h):
    return SimpleNamespace(name=name, x=int(x), y=int(y), width=int(w), height=int(h))


def dim(screen, by=.87):
    """整个画面暗一点：(画面, 认字)。字还是认得出。"""
    return (screen.img * by).round().astype(np.uint8), lambda image: screen.ocr((image / by).round().clip(0, 255))


def twist(screen, change):
    """识字出错：change(第几次叫到这个词, 原来的字) → 认成什么。"""
    count = {}

    def ocr(image):
        rows = screen.ocr(image)
        for row in rows:
            count[row.name] = count.get(row.name, 0) + 1
            row.name = change(count[row.name], row.name)
        return rows
    return ocr


class Hero(unittest.TestCase):
    def read(self, screen, ocr=None):
        return read.read_hero(screen.img, ocr or screen.ocr, KNOW)

    def test_everything_on_the_page(self):
        got = self.read(Screen().hero_page().detail())
        self.assertEqual({}, got["why"])
        self.assertEqual(("详情", 2, "1", "阿木", "破坏", 6, 150, 4), tuple(got[k] for k in ("page", "slot", "hero", "name", "job", "level", "exp", "rank")))
        self.assertEqual({"普攻": 2, "星鸣技": 5, "星决技": 2, "星携技": 1}, got["skills"])
        self.assertEqual({"生命": 8171, "攻击": 1537, "防御": 324, "破韧值": 955, "暴击率": 5.0, "超限强度": 179}, got["stats"])
        self.assertEqual({"id": 501, "name": "小鸟", "prefix": "", "level": 4}, got["kibo"])
        self.assertEqual(9, len(got["heads"]))
        json.dumps(got, ensure_ascii=False)

    def test_other_sizes_read_the_same(self):
        screen = Screen().hero_page().detail()
        for size in ((2560, 1440), (3840, 2160)):
            big = cv2.resize(screen.img, size, interpolation=cv2.INTER_NEAREST)
            got = read.read_hero(big, screen.ocr, KNOW)
            self.assertEqual((6, 150, "1"), (got["level"], got["exp"], got["hero"]), size)

    def test_not_this_page(self):
        hero, bag, team = Screen().hero_page("星赐"), Screen().bag_page(), Screen().team_page()
        blank = [(image, hero.ocr) for image in (None, *(np.zeros((*size, 3), np.uint8) for size in ((1080, 1920), (600, 800), (1000, 1000))))]
        for look, others in ((read.read_hero, (hero, bag, team)), (read.read_hero_rank, (bag, team)), (read.read_hero_gear, (hero, bag, team)),
                             (read.read_bag, (hero, team)), (read.read_team, (hero, bag))):
            for image, ocr in blank + [(screen.img, screen.ocr) for screen in others]:
                got = look(image, ocr, KNOW)
                self.assertIsNone(got["page"], look.__name__)
                self.assertTrue(got["why"]["page"])
        self.assertEqual(["星赐", None], [self.read(screen)["tab"] for screen in (hero, bag)], "角色页开着，只是停在别的页签")

    def test_dimmed_by_a_dialog_is_not_this_page(self):
        screen = Screen().hero_page().detail()
        screen.img //= 2
        self.assertIsNone(self.read(screen)["page"])

    def test_experience_limit_checks_the_level(self):
        got = self.read(Screen().hero_page().detail(level="6", exp="150/700"))
        self.assertEqual((None, None), (got["level"], got["exp"]))
        self.assertIn("对不上", got["why"]["level"])

    def test_level_comes_from_the_limit_when_only_that_is_clear(self):
        screen = Screen().hero_page().detail(level="6", exp="150/600")
        got = self.read(screen, twist(screen, lambda n, text: "" if text == "6" else text))
        self.assertEqual((6, 150), (got["level"], got["exp"]))

    def test_top_level_has_no_limit_to_check(self):
        got = self.read(Screen().hero_page().detail(level="10", exp="MAX"))
        self.assertEqual((10, 0), (got["level"], got["exp"]))

    def test_two_readings_must_agree(self):
        screen = Screen().hero_page().detail()
        got = self.read(screen, twist(screen, lambda n, text: f"Lv.{n}" if text == "Lv.5" else text))
        self.assertNotIn("星鸣技", got["skills"])
        self.assertIn("星鸣技", got["why"]["skills"])
        self.assertEqual(2, got["skills"]["普攻"])

    def test_two_out_of_three_is_enough(self):
        screen = Screen().hero_page().detail()
        got = self.read(screen, twist(screen, lambda n, text: "" if text == "150/600" and n == 1 else text))
        self.assertEqual(150, got["exp"])

    def test_a_skill_at_its_top_says_max(self):
        got = self.read(Screen().hero_page().detail(skills=("Lv.2", "Max", "Lv.2", "Lv.1", "Max")))
        self.assertEqual(6, got["skills"]["星鸣技"], "1 级加上星赐能加的 5 级")

    def test_unknown_name_is_not_guessed_or_repeated(self):
        got = self.read(Screen().hero_page().detail(name="阿水"))
        self.assertEqual((None, None, 6), (got["hero"], got["name"], got["level"]))
        self.assertIn("名单", got["why"]["name"])
        self.assertNotIn("阿水", json.dumps(got, ensure_ascii=False), "可能是玩家起的名字，不能带出去")

    def test_host_is_known_by_having_no_element(self):
        twins = {**sample().part("heroes"), "4": {"name": "星临者", "ranks": [{"level": 1, "world": 1, "cost": {}, "runes": []}]}}
        know = read.Know(sample(heroes=twins), KNOW.kibo, KNOW.icons)
        screen = Screen().hero_page().detail(name="我的名字").host()
        got = read.read_hero(screen.img, screen.ocr, know)
        self.assertEqual(("4", "星临者"), (got["hero"], got["name"]))
        self.assertNotIn("我的名字", json.dumps(got, ensure_ascii=False))

    def test_host_named_after_someone_else_is_not_chosen(self):
        """玩家给主角起了别的角色的名字：名字像那个人，属性却是主角的，说不准。"""
        twins = {**sample().part("heroes"), "4": {"name": "星临者", "ranks": [{"level": 1, "world": 1, "cost": {}, "runes": []}]}}
        screen = Screen().hero_page().detail().host()
        got = read.read_hero(screen.img, screen.ocr, read.Know(sample(heroes=twins), KNOW.kibo, KNOW.icons))
        self.assertEqual((None, None), (got["hero"], got["name"]))
        self.assertTrue(got["why"]["name"])

    def test_two_and_three_look_alike(self):
        """识字常把 III 认成 II。第几阶以「星赐」那页为准，这里不给。"""
        for rank in ("II", "III"):
            got = self.read(Screen().hero_page().detail(rank=rank))
            self.assertIsNone(got["rank"])
            self.assertIn("星赐", got["why"]["rank"])

    def test_same_name_twice_is_not_chosen(self):
        got = self.read(Screen().hero_page().detail(name="双生子", kibo="4双生鸟"))
        self.assertIsNone(got["hero"])
        self.assertIsNone(got["kibo"])
        self.assertTrue(got["why"]["name"] and got["why"]["kibo"])

    def test_kibo_with_a_prefix_or_none(self):
        self.assertEqual({"id": 501, "name": "小鸟", "prefix": "星彩", "level": 61}, self.read(Screen().hero_page().detail(kibo="61/星彩小鸟"))["kibo"])
        got = self.read(Screen().hero_page().detail(kibo=""))
        self.assertIsNone(got["kibo"])
        self.assertIn("奇波", got["why"]["kibo"])

    def test_a_little_darker_is_still_the_same_page(self):
        image, ocr = dim(Screen().hero_page().detail())
        got = read.read_hero(image, ocr, KNOW)
        self.assertEqual(("详情", 2, 9, 6, 150), (got["page"], got["slot"], len(got["heads"]), got["level"], got["exp"]))

    def test_heads_are_not_counted_when_the_first_is_unclear(self):
        """头像列是从最上面排起的。第一个都没认出来，数出来的第几个就靠不住。"""
        screen = Screen().hero_page(slot=3).detail()
        cv2.circle(screen.img, (82, 152), 36, (90, 90, 90), 6)
        got = self.read(screen)
        self.assertEqual(([], None), (got["heads"], got["slot"]))
        self.assertIn("头像", got["why"]["heads"])
        self.assertEqual("阿木", got["name"], "别的照样读")

    def test_scrolled_list_of_heads(self):
        got = self.read(Screen().hero_page(slot=3, heads=7, top=181.).detail())
        self.assertEqual(3, got["slot"])
        np.testing.assert_allclose([y * 1080 for y in got["heads"]], [181 + 97.6 * i for i in range(7)], atol=2)

    def test_roman_numbers(self):
        for text, want in (("I", 1), ("Ⅱ", 2), ("Ⅲ", 3), ("IV", 4), ("VIII", 8), ("Ⅻ", 12), ("ⅡI", None), ("IIII", None), ("", None), ("XX", None)):
            self.assertEqual(want, read.roman(text), text)


class Rank(unittest.TestCase):
    ONE, TWO = (RED1, RED1, BLUE, RED1, RED2), (RED2, RED2, BLUE, RED1, RED1)

    def read(self, screen, ocr=None):
        return read.read_hero_rank(screen.img, ocr or screen.ocr, self.know)

    def setUp(self):
        heroes = {**sample().part("heroes")}
        items = {**sample().part("items")}
        for key, name in STONES.items():
            items[key] = {"name": name + "·辉"}
        self.know = read.Know(sample(heroes=heroes, items=items), KNOW.kibo, KNOW.icons)

    def page(self, stones=ONE, **kw):
        return Screen().hero_page("星赐").runes(stones, **kw)

    def test_all_lit(self):
        got = self.read(self.page())
        self.assertEqual({}, got["why"])
        self.assertEqual(("星赐", 2, 1, [True] * 5), (got["page"], got["slot"], got["rank"], got["lit"]))
        self.assertEqual(2, self.read(self.page(self.TWO, rank="II"))["rank"])

    def test_sign_says_not_given(self):
        got = self.read(self.page(dark=(1, 4), faded=(1, 4), button="一键赐予"))
        self.assertEqual([True, False, True, True, False], got["lit"])

    def test_faded_without_a_sign_is_unknown(self):
        got = self.read(self.page(faded=(2,)))
        self.assertEqual([True, True, None, True, True], got["lit"])
        self.assertIn("第 3 个", got["why"]["lit"])

    def test_button_that_disagrees_leaves_it_open(self):
        """按钮写着「临阶」就是五个都亮了；和看到的不一样时哪边都不信。"""
        self.assertEqual([None] * 5, self.read(self.page(dark=(1,), faded=(1,)))["lit"])
        self.assertEqual([None] * 5, self.read(self.page(button="一键赐予"))["lit"])

    def test_looking_at_another_rank(self):
        got = self.read(self.page(now=False))
        self.assertEqual((None, None), (got["rank"], got["lit"]))
        self.assertIn("别的阶", got["why"]["rank"])

    def test_names_decide_even_with_two_missing(self):
        self.assertEqual(1, self.read(self.page(hide=(2, 3)))["rank"])
        got = self.read(self.page(hide=(0, 1, 4)))
        self.assertIsNone(got["rank"], "剩下两个名字哪一阶都有")

    def test_number_that_disagrees(self):
        got = self.read(self.page(rank="V"))
        self.assertIsNone(got["rank"])
        self.assertIn("对不上", got["why"]["rank"])

    def test_no_icons_no_guess(self):
        screen = self.page()
        got = read.read_hero_rank(screen.img, screen.ocr, read.Know(self.know.data, KNOW.kibo, None))
        self.assertEqual((1, [None] * 5), (got["rank"], got["lit"]))


class Gear(unittest.TestCase):
    def read(self, screen, ocr=None, know=KNOW):
        return read.read_hero_gear(screen.img, ocr or screen.ocr, know)

    def test_soul_and_five_pieces(self):
        got = self.read(Screen().hero_page("装备").gear(("9001", "9002", "9001", "9002", "9001")))
        self.assertEqual("装备", got["page"])
        self.assertEqual([("9001", "铁剑", 0), ("9002", "木盾", 1), ("9001", "铁剑", 2), ("9002", "木盾", 3), ("9001", "铁剑", 0)],
                         [(g["id"], g["name"], g["level"]) for g in got["gears"]])
        self.assertEqual(8, got["soul"]["level"])
        self.assertIn("名字", got["why"]["soul"])

    def test_unknown_or_empty_piece(self):
        got = self.read(Screen().hero_page("装备").gear(("9001", None, "9001", "9001", "9001")))
        self.assertEqual({"id": None, "name": None, "level": None}, got["gears"][1])
        self.assertIn("第 2 件", got["why"]["gears"])
        self.assertEqual("9001", got["gears"][2]["id"])

    def test_level_above_the_top_is_wrong(self):
        got = self.read(Screen().hero_page("装备").gear(levels=("+9", "+1", "+2", "+3", "+0")))
        self.assertIsNone(got["gears"][0]["level"])
        self.assertIn("第 1 件", got["why"]["gears"])

    def test_soul_level_needs_a_sane_limit(self):
        self.assertIsNone(self.read(Screen().hero_page("装备").gear(soul="80", cap="17"))["soul"]["level"])
        self.assertIsNone(self.read(Screen().hero_page("装备").gear(soul=""))["soul"]["level"])

    def test_without_icons_levels_still_count(self):
        got = self.read(Screen().hero_page("装备").gear(), know=read.Know(KNOW.data, KNOW.kibo, None))
        self.assertEqual([(None, 0), (None, 1), (None, 2), (None, 3), (None, 0)], [(g["id"], g["level"]) for g in got["gears"]])


class Bag(unittest.TestCase):
    def read(self, screen, ocr=None, know=KNOW):
        return read.read_bag(screen.img, ocr or screen.ocr, know)

    def cells(self, got):
        return [(c["row"], c["col"], c["key"], c["count"]) for c in got["cells"]]

    def test_items_and_numbers(self):
        got = self.read(Screen().bag_page().cell(1, 1, RED1, 19).cell(1, 2, RED2, 1, 2).cell(1, 9, RED3, 14780, 4).cell(2, 1, BLUE, 208))
        self.assertEqual({}, got["why"])
        self.assertEqual([(1, 1, RED1, 19), (1, 2, RED2, 1), (1, 9, RED3, 14780), (2, 1, BLUE, 208)], self.cells(got))
        self.assertEqual(("背包", ["道具", 2], 188889, False, None), tuple(got[k] for k in ("page", "tab", "coins", "more", "picked")))
        first = got["cells"][0]
        self.assertEqual("红石一", first["name"])
        np.testing.assert_allclose((first["at"][0] * 1920, first["at"][1] * 1080), (313, 297), atol=4)
        json.dumps(got, ensure_ascii=False)

    def test_same_picture_is_told_apart_by_colour(self):
        got = self.read(Screen().bag_page().cell(1, 1, RED2, 5, 2).cell(1, 2, RED2, 7, 3).cell(1, 3, RED2, 9, 4))
        self.assertEqual([(1, 1, RED2, 5), (1, 2, "3:12a", 7), (1, 3, None, 9)], self.cells(got))
        self.assertEqual([], got["cells"][2]["maybe"], "图一样，可是没有这种颜色的")

    def test_same_picture_same_colour_gives_candidates(self):
        got = self.read(Screen().bag_page().cell(1, 1, "3:98", 4, 3))
        cell = got["cells"][0]
        self.assertEqual((None, ["3:98", "3:99"], 4), (cell["key"], cell["maybe"], cell["count"]))
        self.assertTrue(cell["why"])

    def test_name_on_the_right_settles_it(self):
        screen = Screen().bag_page().cell(1, 1, RED1, 19).cell(1, 2, "3:98", 4, 3, picked=True).panel("同名货二", 4)
        got = self.read(screen)
        self.assertEqual([(1, 1, RED1, 19), (1, 2, "3:99", 4)], self.cells(got))
        self.assertEqual({"row": 1, "col": 2, "key": "3:99", "count": 4}, got["picked"])
        self.assertEqual(["3:98", "3:99"], got["cells"][1]["maybe"])

    def test_name_that_does_not_fit_the_picture(self):
        screen = Screen().bag_page().cell(1, 1, RED1, 19, picked=True).panel("红石三", 19)
        cell = self.read(screen)["cells"][0]
        self.assertIsNone(cell["key"])
        self.assertIn("对不上", cell["why"])

    def test_number_on_the_right_must_match(self):
        screen = Screen().bag_page().cell(1, 1, RED1, 19, picked=True).panel("红石一", 18)
        cell = self.read(screen)["cells"][0]
        self.assertIsNone(cell["count"])
        self.assertIn("对不上", cell["why"])

    def test_the_right_side_may_still_show_the_last_one(self):
        """刚点开时右边可能还没换过来：数量对不上，名字也就不能用。"""
        screen = Screen().bag_page().cell(1, 1, "3:98", 4, 3).cell(1, 2, "3:98", 9, 3, picked=True).panel("同名货", 4)
        cell = self.read(screen)["cells"][1]
        self.assertEqual((None, None, ["3:98", "3:99"]), (cell["key"], cell["count"], cell["maybe"]))

    def test_the_name_needs_the_number_too(self):
        """右边的总数没读出来，就说不准右边写的是不是这一件。"""
        screen = Screen().bag_page().cell(1, 1, "3:98", 4, 3, picked=True).word("同名货二", 1583, 379, 88, 26)
        cell = self.read(screen)["cells"][0]
        self.assertEqual((None, 4), (cell["key"], cell["count"]))

    def test_reading_only_the_opened_cell(self):
        screen = Screen().bag_page().cell(1, 1, RED1, 19).cell(1, 2, "3:98", 4, 3, picked=True).cell(2, 1, BLUE, 5).panel("同名货二", 4)
        whole, calls = self.read(screen), []
        got = read.read_picked(screen.img, lambda image: calls.append(1) or screen.ocr(image), KNOW)
        self.assertEqual([whole["cells"][1]], got["cells"])
        self.assertEqual([whole[k] for k in ("page", "tab", "picked", "more")], [got[k] for k in ("page", "tab", "picked", "more")])
        self.assertLess(len(calls), 8, "别的格子和右上角都不用认字")
        self.assertEqual({RED1: 19, "3:99": 4, BLUE: 5, GOLD: 188889}, read.merge([{**whole, "cells": [{**c, "key": c["key"] if n != 1 else None}
                         for n, c in enumerate(whole["cells"])]}, got], KNOW)["stock"])
        self.assertEqual([], read.read_picked(*(lambda s: (s.img, s.ocr))(Screen().bag_page().cell(1, 1, RED1, 19)), KNOW)["cells"])

    def test_one_letter_read_wrong_in_the_name(self):
        """少见的字常被认成别的写法。可要是正好也有东西叫那个名字，就不能当成认错。"""
        screen = Screen().bag_page().cell(1, 1, "3:98", 4, 3, picked=True).panel("同名货三", 4)
        self.assertEqual("3:99", self.read(screen)["cells"][0]["key"])
        screen = Screen().bag_page().cell(1, 1, RED1, 4, picked=True).panel("红石八", 4)
        self.assertEqual(RED1, self.read(screen)["cells"][0]["key"])

    def test_picture_unknown_but_name_known(self):
        screen = Screen().bag_page()
        screen.cell(1, 1, None, 6, 4, picked=True).panel("红石三", 6)
        cv2.ellipse(screen.img, (313, 284), (30, 22), 20, 0, 360, (10, 240, 20), -1)
        self.assertEqual([(1, 1, RED3, 6)], self.cells(self.read(screen)))

    def test_unknown_picture(self):
        screen = Screen().bag_page().cell(1, 1, None, 6)
        cv2.ellipse(screen.img, (313, 284), (30, 22), 20, 0, 360, (10, 240, 20), -1)
        cell = self.read(screen)["cells"][0]
        self.assertEqual((None, [], 6), (cell["key"], cell["maybe"], cell["count"]))

    def test_clock_badge_does_not_hide_the_item(self):
        self.assertEqual([(1, 1, RED1, 3)], self.cells(self.read(Screen().bag_page().cell(1, 1, RED1, 3, clock=True))))

    def test_dropped_or_mistaken_digits_are_refused(self):
        screen = Screen().bag_page().cell(1, 1, RED1, 11).cell(1, 2, RED2, 1, 2).cell(1, 3, RED3, 45, 4)
        wrong = {"11": "1", "1": "7", "45": "4S"}
        got = self.read(screen, twist(screen, lambda n, text: wrong.get(text, text)))
        self.assertEqual([None] * 3, [c["count"] for c in got["cells"]], "漏了一个 1、把 1 认成 7、混进字母，都看得出来")
        self.assertTrue(all(c["why"] for c in got["cells"]))

    def test_a_little_darker_still_shows_the_tab_and_the_opened_cell(self):
        got = read.read_bag(*dim(Screen().bag_page(tab=3).cell(1, 1, RED1, 19).cell(2, 3, BLUE, 4, picked=True).panel("蓝石一", 4)), KNOW)
        self.assertEqual((["道具", 3], (2, 3)), (got["tab"], (got["picked"]["row"], got["picked"]["col"])))

    def test_scrolled_to_anywhere(self):
        screen = Screen().bag_page()
        for row in range(0, 7):         # 第 0 行上半截被切掉，最后一行下半截被切掉
            screen.cell(row, 1, RED1, 10 + row, shift=57).cell(row, 4, BLUE, 20 + row, shift=57)
        got = self.read(screen)
        self.assertEqual([(r, c, k, n + r) for r in range(1, 5) for c, k, n in ((1, RED1, 10), (4, BLUE, 20))], self.cells(got))
        self.assertTrue(got["more"], "最底下还露着半行")

    def test_full_page_may_have_more(self):
        screen = Screen().bag_page()
        for row in range(1, 6):
            for col in range(1, 10):
                screen.cell(row, col, RED1, row * col)
        got = self.read(screen)
        self.assertEqual((45, True), (len(got["cells"]), got["more"]))
        self.assertEqual([row * col for row in range(1, 6) for col in range(1, 10)], [c["count"] for c in got["cells"]])

    def test_only_the_free_currency_is_read(self):
        got = self.read(Screen().bag_page(money=False).cell(1, 1, RED1, 2))
        self.assertIsNone(got["coins"])
        self.assertIn("尤尼", got["why"]["coins"])
        self.assertNotIn("137987", json.dumps(got, ensure_ascii=False))

    def test_empty_bag(self):
        got = self.read(Screen().bag_page())
        self.assertEqual(("背包", [], False), (got["page"], got["cells"], got["more"]))

    def test_without_icons_the_name_still_works(self):
        know = read.Know(KNOW.data, KNOW.kibo, None)
        screen = Screen().bag_page().cell(1, 1, RED1, 19, picked=True).cell(1, 2, BLUE, 4).panel("红石一", 19)
        got = self.read(screen, know=know)
        self.assertEqual([(1, 1, RED1, 19), (1, 2, None, 4)], self.cells(got))


class Team(unittest.TestCase):
    DARK, BOLT, ICE = (220, 137, 166), (255, 155, 132), (216, 219, 115)

    def page(self):
        return (Screen().team_page().label("星彩小鸟", 80, 437, 309, (self.DARK, self.BOLT)).label("阿木", 100, 608, 281, (self.DARK,), True)
                .label("大鸟", 61, 895, 235, (self.DARK,)))

    def test_three_places(self):
        screen = self.page()
        got = read.read_team(screen.img, screen.ocr, KNOW)
        self.assertEqual("编队", got["page"])
        self.assertEqual([({"id": "1", "name": "阿木", "level": 100, "elements": "暗"}, {"id": 501, "name": "小鸟", "prefix": "星彩", "level": 80, "elements": "暗雷"}),
                          (None, {"id": 502, "name": "大鸟", "prefix": "", "level": 61, "elements": "暗"}), (None, None)],
                         [(m["hero"], m["kibo"]) for m in got["members"]])
        self.assertIn("第 2 位的角色", got["why"]["members"])
        self.assertIn("第 3 位的奇波", got["why"]["members"])

    def test_grey_tag_is_not_an_element(self):
        """属性后面跟着职业标签，也是圆的，灰底白花纹。画面暗一点也不能多认、少认。"""
        screen = self.page()
        for grey in ((181, 158, 147), (228, 209, 165)):
            cv2.circle(screen.img, (556, 314), 11, grey, -1, cv2.LINE_AA)
            cv2.circle(screen.img, (556, 314), 4, (255, 255, 255), -1, cv2.LINE_AA)
            for image, ocr in ((screen.img, screen.ocr), dim(screen)):
                got = read.read_team(image, ocr, KNOW)
                self.assertEqual([("暗", "暗雷"), "暗"], [tuple(who["elements"] for who in got["members"][0].values()), got["members"][1]["kibo"]["elements"]])

    def test_level_hidden_behind_another_label(self):
        screen = self.page()
        got = read.read_team(screen.img, twist(screen, lambda n, text: "增福V.80" if text == "Lv.80" else text), KNOW)
        self.assertEqual(80, got["members"][0]["kibo"]["level"])

    def test_other_tab(self):
        screen = Screen().team_page(first=False)
        self.assertIsNone(read.read_team(screen.img, screen.ocr, KNOW)["page"])


def detail(**kw):
    return {"page": "详情", "heads": [.1, .2], "slot": 1, "hero": "1", "name": "阿木", "job": "破坏", "level": 6, "exp": 150, "rank": 2,
            "stats": {"生命": 1}, "skills": {"普攻": 2, "星鸣技": 5, "星决技": 2, "星携技": 1}, "kibo": {"id": 501, "name": "小鸟", "prefix": "", "level": 4}, "why": {}, **kw}


def ranks(**kw):
    """第 2 阶，第 1、2 个亮着：小招多 2 级、大招多 1 级。"""
    return {"page": "星赐", "heads": [.1, .2], "slot": 1, "rank": 2, "lit": [True, True, False, False, False], "why": {}, **kw}


def worn(**kw):
    return {"page": "装备", "heads": [.1, .2], "slot": 1, "soul": {"level": 3}, "gears": [{"id": "9001", "name": "铁剑", "level": n} for n in (0, 1, 2, 3, 3)], "why": {}, **kw}


def bag(cells, tab=2, more=False, coins=5000, **kw):
    rows = [{"row": 1, "col": i, "at": [.1 * i, .3], "count": n, "rarity": 1, "maybe": maybe, "key": key, "name": None, "why": ""}
            for i, (key, maybe, n) in enumerate(cells, 1)]
    return {"page": "背包", "tab": ["道具", tab], "cells": rows, "picked": None, "coins": coins, "more": more, "why": {}, **kw}


class Merge(unittest.TestCase):
    def test_feeds_the_planner(self):
        got = read.merge([detail(), ranks(), worn(), bag([(RED1, [RED1], 12), ("3:7", ["3:7"], 9)], tab=1), bag([(BLUE, [BLUE], 3)])], KNOW)
        rows = got["goals"]["阿木"]
        self.assertEqual({"kind": "角色", "name": "阿木", "now": {"level": 6, "exp": 150, "rank": 2, "filled": [1, 2]}}, rows[0])
        self.assertEqual([("装备", "铁剑", {"level": n}) for n in (0, 1, 2, 3, 3)], [(r["kind"], r["name"], r["now"]) for r in rows if r["kind"] == "装备"])
        self.assertIn({"kind": "奇波", "name": "小鸟", "now": {"level": 4}}, rows)
        self.assertEqual({GOLD: 5000, RED1: 12, BLUE: 3}, got["stock"], "养成用不到的东西不往里放")
        plan = plan_growth({"goals": [{**rows[0], "goal": {"level": 8}}, {**rows[1], "goal": {"level": 3}}], "stock": got["stock"]}, sample(gears=GEARS))
        self.assertTrue(plan["ok"], plan)

    def test_feeds_the_roster(self):
        got = read.merge([detail(), ranks(), worn()], KNOW)
        book = SimpleNamespace(character=lambda key: SimpleNamespace(id=1, name="阿木") if key in (1, "阿木") else None, find_kibo=lambda key: None)
        team = roster.from_dict(got["roster"], book)
        self.assertEqual((), team.problems)
        one, = team.characters
        self.assertEqual((6, 3, 2, None, {"普攻": 2, "星鸣技": 5, "星决技": 2, "星携技": 1}), (one.level, one.spirit, one.gear, one.rank, one.skills))
        self.assertIsNone(team.kibo, "只看到带在身上的，不能当成全部，不然会盖掉手填的名单")
        self.assertEqual([{"id": 501, "name": "小鸟", "prefix": "", "level": 4}], got["kibo"])

    def test_skill_levels_check_the_lit_places(self):
        got = read.merge([detail(), ranks(lit=[False, True, False, False, False])], KNOW)
        self.assertEqual({"level": 6, "exp": 150, "rank": 2}, got["goals"]["阿木"][0]["now"])
        self.assertTrue(any("亮着的位置" in text for text in got["missing"]))
        got = read.merge([detail(), ranks(rank=3)], KNOW)
        self.assertEqual({"level": 6, "exp": 150}, got["goals"]["阿木"][0]["now"])
        self.assertTrue(any("临阶" in text for text in got["missing"]))

    def test_page_after_the_list_moved_is_left_out(self):
        got = read.merge([detail(), ranks(heads=[.13, .23])], KNOW)
        self.assertNotIn("filled", got["goals"]["阿木"][0]["now"], "还是第一个头像，可是列表挪过了，不是同一个人")
        self.assertTrue(any("对不上是谁" in text for text in got["missing"]))

    def test_page_of_someone_else_is_left_out(self):
        got = read.merge([detail(), ranks(slot=2), worn(slot=None)], KNOW)
        self.assertEqual({"level": 6, "exp": 150, "rank": 2}, got["goals"]["阿木"][0]["now"])
        self.assertEqual(1, sum(r["kind"] != "奇波" for r in got["goals"]["阿木"]))
        self.assertTrue(any("对不上是谁" in text for text in got["missing"]))

    def test_reading_twice_keeps_the_later_one(self):
        got = read.merge([detail(level=5, exp=0), detail(), ranks()], KNOW)
        self.assertEqual(6, got["goals"]["阿木"][0]["now"]["level"])
        self.assertEqual(1, len(got["roster"]["characters"]))

    def test_nameless_hero_is_reported(self):
        got = read.merge([detail(hero=None, name=None, why={"name": "名字不在名单里"}), ranks()], KNOW)
        self.assertEqual(({}, []), (got["goals"], got["roster"]["characters"]))
        self.assertTrue(any("6 级" in text and "名单" in text for text in got["missing"]))

    def test_host_goes_by_name(self):
        """主角在资料里有男女两条，内容一样：用名字，别把编号给用户看。"""
        host = {"name": "星临者", "ranks": [{"level": 1, "world": 1, "cost": {}, "runes": []}]}
        know = read.Know(sample(heroes={**sample().part("heroes"), "8": host, "9": dict(host)}), KNOW.kibo, KNOW.icons)
        got = read.merge([detail(hero="8", name="星临者", rank=None, skills={})], know)
        self.assertEqual((["星临者"], "星临者"), (list(got["goals"]), got["goals"]["星临者"][0]["name"]))

    HOST = {"name": "星临者", "ranks": [{"level": 1, "world": 1, "cost": {}, "runes": []}]}
    HOSTED = read.Know(sample(heroes={**sample().part("heroes"), "8": HOST, "9": dict(HOST)}), KNOW.kibo, KNOW.icons)

    def odd(self, **kw):
        """名字清楚、可是不在名单里的一页。"""
        return detail(**{"hero": None, "name": None, "slot": 2, "level": 7, "exp": 0, "rank": None, "stats": {"生命": 9}, "skills": {}, "kibo": None, "why": {"name": read.UNLISTED}, **kw})

    def test_the_only_name_not_on_the_list_is_the_host(self):
        """主角到后来有了属性，名字又是玩家起的。别人都认得出，剩下的这一个就是主角。"""
        got = read.merge([detail(), ranks(), worn(), self.odd(), worn(slot=2)], self.HOSTED)
        self.assertEqual(["阿木", "星临者"], list(got["goals"]))
        self.assertEqual({"level": 7, "exp": 0}, got["goals"]["星临者"][0]["now"])
        self.assertEqual(5, sum(row["kind"] == "装备" for row in got["goals"]["星临者"]))
        self.assertFalse(any("名单" in text for text in got["missing"]))

    def test_host_is_not_guessed_when_it_could_be_someone_else(self):
        for name, seen, more in (("有两个", [self.odd(), self.odd(slot=3, stats={"生命": 8})], {}), ("主角认出来了", [detail(hero="8", name="星临者", rank=None, skills={}), self.odd()], {}),
                                 ("漏了一个头像", [self.odd(), {"page": read.LOST, "of": "头像", "why": {"walk": "漏了一个角色"}}], {}), ("没看完", [self.odd()], {"whole": False}),
                                 ("数值没读清，说不准是不是同一个", [self.odd(stats=None)], {}), ("名字没读清", [self.odd(why={"name": "名字没读清"})], {})):
            with self.subTest(name):
                got = read.merge([detail(), *seen], self.HOSTED, **more)
                self.assertNotEqual({"level": 7, "exp": 0}, got["goals"].get("星临者", [{"now": None}])[0]["now"])
                self.assertTrue(any("7 级" in text for text in got["missing"]))

    def test_the_same_thing_about_many_people_is_one_line(self):
        """二十个角色一人一句「星级看不到」，用户看见的是「八十处没看清」，会以为全读坏了。"""
        got = read.merge([detail(), worn(), detail(hero="2", name="双生子", slot=2), worn(slot=2)], KNOW)
        self.assertEqual(["阿木、双生子：装备的星级这几页看不到，不填就按 0 星算"], [text for text in got["missing"] if "星级" in text])

    def test_rank_read_on_the_other_page_is_not_missing(self):
        dim = detail(rank=None, why={"rank": "临阶度没读清"})
        self.assertFalse(any("临阶度" in text for text in read.merge([dim, ranks()], KNOW)["missing"]))
        self.assertTrue(any("临阶度" in text for text in read.merge([dim], KNOW)["missing"]))

    def test_team_page_fills_in_people_not_visited(self):
        team = {"page": "编队", "members": [{"hero": {"id": "1", "name": "阿木", "level": 6, "elements": ""}, "kibo": None},
                                          {"hero": None, "kibo": {"id": 502, "name": "大鸟", "prefix": "星彩", "level": 9, "elements": ""}}], "why": {}}
        got = read.merge([team], KNOW)
        self.assertEqual([{"id": 1, "name": "阿木", "level": 6}], got["roster"]["characters"])
        self.assertEqual({"level": 6}, got["goals"]["阿木"][0]["now"])
        self.assertEqual([{"id": 502, "name": "大鸟", "prefix": "星彩", "level": 9}], got["kibo"])
        got = read.merge([detail(level=7, exp=0), team], KNOW)
        self.assertNotIn("level", got["goals"]["阿木"][0]["now"], "两处写的等级不一样，哪个都不信")
        self.assertTrue(any("等级" in text for text in got["missing"]))

    def test_opened_cells_settle_the_same_screen(self):
        blank = [(RED1, [RED1], 2), (None, ["3:98", "3:99"], 4), (None, ["3:98", "3:99"], 5)]
        first, second = bag(blank), bag([blank[0], ("3:98", ["3:98", "3:99"], 4), blank[2]])
        third = bag([blank[0], blank[1], ("3:99", ["3:98", "3:99"], 5)])
        got = read.merge([first, second, third], KNOW)
        self.assertEqual({RED1: 2, "3:98": 4, "3:99": 5, GOLD: 5000}, got["stock"])
        got = read.merge([first, second], KNOW)
        self.assertEqual({RED1: 2, "3:98": 4, GOLD: 5000}, got["stock"])
        self.assertTrue(any("第 1 行第 3 格" in text for text in got["missing"]))

    def test_a_clash_after_opening_beats_the_first_reading(self):
        first = bag([(RED1, [RED1], 2), (BLUE, [BLUE], 4)])
        opened = {**first["cells"][0], "count": None, "why": "格子里的数量和右边写的对不上"}, {**first["cells"][1], "key": None, "why": "图标和右边写的名字对不上"}
        got = read.merge([first, *({**first, "cells": [cell]} for cell in opened)], KNOW)
        self.assertEqual({GOLD: 5000}, got["stock"])
        self.assertTrue(any("红石一" in text and "数量" in text for text in got["missing"]))
        self.assertTrue(any("第 1 行第 2 格" in text and "名字对不上" in text and "再读一次" not in text for text in got["missing"]))

    def test_overlapping_screens(self):
        got = read.merge([bag([(RED1, [RED1], 2), (BLUE, [BLUE], 7)], more=True), bag([(BLUE, [BLUE], 7), (RED3, [RED3], 1)])], KNOW)
        self.assertEqual({RED1: 2, BLUE: 7, RED3: 1, GOLD: 5000}, got["stock"], "两屏重叠的那行不能加两遍")
        got = read.merge([bag([(BLUE, [BLUE], 7)], more=True), bag([(BLUE, [BLUE], 8), (RED3, [RED3], 1)])], KNOW)
        self.assertEqual({RED3: 1, GOLD: 5000}, got["stock"])
        self.assertTrue(any("蓝石一" in text for text in got["missing"]))

    def test_rows_are_counted_from_the_top_of_the_whole_list(self):
        """翻过页以后，说第几行要按整个列表数；两屏重叠的行不报两遍。"""
        rows = {n: [(None, ["3:98", "3:99"], n), (None, [], 1)] for n in range(1, 6)}
        screen = lambda *which: {**bag([]), "cells": [{**cell, "row": r} for r, n in enumerate(which, 1) for cell in bag(rows[n])["cells"]]}
        missing = read.merge([{**screen(1, 2, 3), "more": True}, screen(3, 4, 5)], KNOW)["missing"]
        self.assertEqual([f"背包第 2 个页签第 {n} 行第 1 格（{n} 个）" for n in range(1, 6)], [text.partition("可能")[0] for text in missing if "可能是" in text])
        self.assertTrue(any("5 格图标不认识" in text for text in missing))

    def test_same_thing_in_two_cells_of_one_screen(self):
        got = read.merge([bag([(BLUE, [BLUE], 7), (BLUE, [BLUE], 7)])], KNOW)
        self.assertNotIn(BLUE, got["stock"])
        self.assertTrue(any("蓝石一" in text for text in got["missing"]))

    def test_says_what_was_not_looked_at(self):
        missing = read.merge([detail(), bag([(RED1, [RED1], 2)], tab=1)], KNOW)["missing"]
        for words in ("「星赐」这一页没读", "「装备」这一页没读", "第 2 个页签没读", "票根"):
            self.assertTrue(any(words in text for text in missing), words)
        missing = read.merge([detail(), bag([(RED1, [RED1], 2)], more=True)], KNOW)["missing"]
        self.assertTrue(any("第 2 个页签没翻到底" in text for text in missing))
        self.assertTrue(any("背包没读" in text for text in read.merge([detail()], KNOW)["missing"]))

    def test_nothing_at_all(self):
        got = read.merge([], KNOW)
        self.assertEqual(({}, {}, []), (got["goals"], got["stock"], got["roster"]["characters"]))
        self.assertTrue(got["missing"])


class World:
    """照着点的假游戏：头像和背包按像素滚动，点到不该点的地方就报错。

    slack 是拖动开头白拖掉的几个像素，slip 是松手以后还会滑多远，deaf 是第几次点头像没反应，follow 是点了头像列表自己会滚。
    """
    FORBID = ((1390, 866, 1780, 920), (1616, 916, 1872, 966), (1331, 916, 1588, 966), (1563, 806, 1820, 855), (1735, 347, 1776, 386), (1430, 20, 1810, 70))

    def __init__(self, heads=9, rows=(4, 5), stuck=(), shut=(), slack=12, slip=0, deaf=(), follow=False, frozen=False, down=0, tab="详情", at=0, late=0, bright=()):
        self.heads, self.rows, self.stuck, self.shut, self.bright = heads, rows, set(stuck), shut, bright        # bright：背景太亮，看不出亮着哪个头像的几页
        self.slack, self.slip, self.deaf, self.follow, self.frozen = slack, slip, deaf, follow, frozen
        self.page, self.tab, self.at, self.bag, self.open = "world", tab, at, 1, None
        self.off = {"hero": self.fit("hero", down), "bag": 0}
        self.down, self.late, self.wait = down, late, 0
        self.steps, self.seen, self.taps = [], [], 0

    def fit(self, page, off):
        long = 97.6 * self.heads + 6 - 884 if page == "hero" else 133 * self.rows[self.bag - 1] - 701
        return min(max(0., off), max(0., long))

    def places(self):
        """露全了的头像或格子：[(第几个, 高度)]。"""
        first, gap, count, low, high = (152, 97.6, self.heads, 137, 949) if self.page == "hero" else (297, 133, self.rows[self.bag - 1], 291, 873)
        spots = [(i, first + gap * i - self.off[self.page]) for i in range(count)]
        return [(i, y) for i, y in spots if low <= y <= high]

    def do(self, step):
        self.steps.append(step)
        if step["do"] == "key":
            page = {"hero": "hero", "bag": "bag", "back": "world"}[step["key"]]
            assert (page == "world") != (self.page == "world"), f"{self.page} 里不该按这个键：{step}"
            self.page, self.wait = self.page if page in self.shut else page, self.late
            return
        if step["do"] == "wait":
            return
        assert self.page != "world", f"还在大世界里就点：{step}"
        x, y = step["at"][0] * 1920, step["at"][1] * 1080
        assert 0 < x < 1920 and 0 < y < 1080
        assert not any(a <= x <= c and b <= y <= d for a, b, c, d in self.FORBID), f"点到了不该点的地方：{step}"
        if step["do"] == "drag":
            far = y - step["to"][1] * 1080
            far = 0 if self.frozen else far + (self.slip - self.slack) * (1 if far > 0 else -1)
            self.off[self.page] = self.fit(self.page, self.off[self.page] + far)
            return
        hit = next((i for i, middle in self.places() if abs(y - middle) < 45), None)
        if self.page == "hero" and x < 130:
            assert hit is not None, "点空了"
            self.taps += 1
            if self.taps not in self.deaf:
                self.at = hit
                if self.follow:
                    self.off["hero"] = self.fit("hero", 97.6 * hit - 390)
        elif self.page == "hero":
            self.tab = min(TAB, key=lambda name: abs(TAB[name] - x))
        elif x < 230:
            self.open = None
        elif y < 215:
            self.bag, self.open = 1 + round((x - 525) / 176), None
            self.off["bag"] = self.fit("bag", self.down)
        else:
            self.open = hit, round((x - 313) / 119.25)

    def read(self, name):
        self.wait -= 1          # 刚按了键，头几次看到的还是切换画面
        spots = self.places() if self.page != "world" else []
        if name not in ("read_bag", "read_picked"):
            want = {"read_hero": "详情", "read_hero_rank": "星赐", "read_hero_gear": "装备"}[name]
            tab = self.tab if self.page == "hero" and self.wait < 0 else None
            if tab != want or (self.at, want) in self.stuck:
                return {"page": None, "tab": tab, "heads": [], "slot": None, "why": {"page": "不是这一页"}}
            slot = next((n for n, (i, _) in enumerate(spots, 1) if i == self.at and (i, want) not in self.bright), None)
            return {"page": want, "tab": tab, "heads": [y / 1080 for _, y in spots], "slot": slot, "hero": str(self.at), "name": f"角色{self.at}",
                    "stats": {"生命": self.at}, "why": {}}
        if self.page != "bag" or self.wait >= 0:
            return {"page": None, "tab": None, "cells": [], "picked": None, "more": False, "why": {"page": "不是背包"}}
        cells, picked = [], None
        for n, (r, y) in enumerate(spots, 1):
            for c in range(9):
                unsure = (r + c) % 11 == 0
                key = None if unsure and self.open != (r, c) else f"{self.bag}-{r}-{c}"
                cell = {"row": n, "col": c + 1, "at": [(313 + 119.25 * c) / 1920, y / 1080], "rarity": 1, "count": r * 9 + c + 1,
                        "maybe": ["a", "b"] if unsure else [key], "key": key, "name": key, "why": ""}
                if self.open == (r, c):
                    picked = cell
                if name == "read_bag" or picked is cell:
                    cells.append(cell)
        total = self.rows[self.bag - 1]
        return {"page": "背包", "tab": ["道具", self.bag], "cells": cells, "picked": picked and {k: picked[k] for k in ("row", "col", "key", "count")},
                "more": bool(spots) and spots[-1][0] < total - 1, "why": {}}

    def run(self, walk, limit=700):
        step = next(walk)
        while step["do"] != "done":
            self.do(step)
            step = walk.send(self.read(step["read"]) if step["read"] else None)
            assert len(self.steps) < limit, "停不下来"
        self.seen = step["seen"]
        return self

    @property
    def lost(self):
        return [text for page in self.seen if page["page"] == read.LOST for text in page["why"].values()]

    def people(self):
        return {(page["page"], page["hero"]) for page in self.seen if "hero" in page}

    def things(self):
        return {cell["key"] for page in read._screens([page for page in self.seen if page["page"] == "背包"]) for cell in page["cells"]}


BARE = read.Know()       # 没有资料：认不准的格子都点开


def walk(**kw):
    return read.plan_walk(know=BARE, **kw)


class Walk(unittest.TestCase):
    def whole(self, world):
        """每个角色的三页、每个格子都看过，最后回到大世界。"""
        world.run(walk())
        self.assertEqual({(tab, str(i)) for tab in ("详情", "星赐", "装备") for i in range(world.heads)}, world.people())
        self.assertEqual({f"{n}-{r}-{c}" for n, rows in enumerate(world.rows, 1) for r in range(rows) for c in range(9)}, world.things(), "认不准的格子都点开看过")
        self.assertEqual("world", world.page)
        return world

    def test_visits_everyone_and_every_cell(self):
        for heads, rows in ((1, (1, 1)), (8, (5, 0)), (10, (4, 6)), (14, (2, 13)), (27, (0, 7))):
            with self.subTest(heads=heads, rows=rows):
                self.assertEqual([], self.whole(World(heads, rows)).lost)

    def test_lists_that_open_halfway_or_slide_too_far(self):
        for how in ({"down": 333}, {"slip": 150}, {"slip": 330}, {"slip": 40, "down": 700}, {"follow": True}, {"deaf": (1, 7, 24), "at": 8}, {"tab": "资料"}, {"late": 2}):
            with self.subTest(**how):
                self.assertEqual([], self.whole(World(23, (12, 9), **how)).lost)

    def test_never_misses_anything_quietly(self):
        """怎么滑、从哪开始、哪几下没点上，随便组合：要么全看到，要么说漏了。"""
        rng = random.Random(3)
        for _ in range(150):
            how = {"heads": rng.randint(1, 40), "rows": (rng.randint(0, 18), rng.randint(0, 18)), "slack": rng.choice((0, 5, 12, 30)),
                   "slip": rng.choice((0, 20, 60, 120, 300, 450)), "deaf": rng.sample(range(1, 40), rng.choice((0, 1, 3))), "down": rng.choice((0, 60, 333, 900, 2000))}
            follow = rng.random() < .3
            how |= {"at": rng.randrange(how["heads"]), "follow": follow, "frozen": not follow and rng.random() < .1}
            with self.subTest(**how):
                world = World(**how).run(walk())
                self.assertTrue(len(world.people()) == 3 * world.heads or any("头像" in text for text in world.lost))
                unfinished = {tuple(page["tab"]): page["more"] for page in world.seen if page["page"] == "背包"}
                self.assertTrue(len(world.things()) == 9 * sum(world.rows) or any(unfinished.values()) or any("小页签" in text for text in world.lost))

    def test_every_step_is_plain_data(self):
        world = World(12, (2, 9)).run(walk())
        json.dumps(world.seen, ensure_ascii=False)
        for step in world.steps:
            json.dumps(step, ensure_ascii=False)
            self.assertIn(step["do"], ("key", "click", "drag", "wait"))
            self.assertTrue(step["why"])
            self.assertTrue(step["read"] == "" or callable(getattr(read, step["read"])))
            self.assertEqual("to" in step, step["do"] == "drag")

    def test_a_page_that_never_opens_is_skipped_and_told(self):
        world = World(4, (1, 1), stuck={(1, "星赐"), (2, "详情")}).run(walk())
        self.assertEqual({("详情", "0"), ("星赐", "0"), ("装备", "0"), ("详情", "1"), ("装备", "1"), ("详情", "3"), ("星赐", "3"), ("装备", "3")}, world.people())
        self.assertEqual("world", world.page)
        self.assertEqual(1, len(world.lost))
        self.assertIn("漏了一个角色", world.lost[0])

    def test_a_page_too_bright_to_tell_who_still_belongs_to_the_same_person(self):
        """从「详情」过来只点了页签，没换过人：看不出亮着哪个头像，也还是他。"""
        world = World(12, (1, 1), bright={(2, "装备"), (4, "星赐"), (5, "详情")}).run(walk())
        self.assertEqual([], world.lost)
        slots = {tab: {page["hero"]: (page["slot"], page["heads"]) for page in world.seen if page["page"] == tab} for tab in ("详情", "星赐", "装备")}
        self.assertEqual(12, len(slots["详情"]))
        self.assertEqual(slots["详情"], slots["星赐"])
        self.assertEqual(slots["详情"], slots["装备"])
        self.assertNotIn(None, [slot for slot, _ in slots["详情"].values()])

    def test_nothing_is_clicked_until_the_page_is_open(self):
        world = World(shut=("hero", "bag")).run(walk())      # 还在大世界就点会报错，多按一次返回也会
        self.assertEqual({"key", "wait"}, {step["do"] for step in world.steps})
        self.assertEqual(2, len(world.lost))

    def test_a_drag_that_does_nothing_is_told(self):
        world = World(14, (9, 1), frozen=True).run(walk())
        self.assertTrue(any("头像" in text for text in world.lost))
        self.assertTrue([page for page in world.seen if page.get("tab") == ["道具", 1]][-1]["more"], "拼的时候会说没翻到底")
        self.assertLess(sum(step["do"] == "drag" for step in world.steps), 7)

    def test_only_cells_the_planner_needs_are_opened(self):
        rows = [{"row": 1, "col": n, "at": [.1 * n, 297 / 1080], "rarity": 3, "maybe": maybe, "key": None, "name": None, "count": 1, "why": ""}
                for n, maybe in enumerate((["3:7", "3:8"], ["3:98", RED1], []), 1)]
        steps = read.plan_walk(heroes=False, know=KNOW)
        step, opened, n = next(steps), [], 1
        while step["do"] != "done":
            opened += [step["at"]] if "看名字" in step["why"] else []
            n = 2 if "第 2 个小页签" in step["why"] else n
            step = steps.send({"page": "背包", "tab": ["道具", n], "cells": rows if n == 1 else [], "picked": {"row": 1, "col": 2, "key": RED1}, "more": False, "why": {}})
        self.assertEqual([[.2, 297 / 1080]], opened)

    def test_only_one_half(self):
        self.assertFalse(any(step.get("key") == "bag" for step in World().run(walk(bag=False)).steps))
        self.assertFalse(any(step.get("key") == "hero" for step in World().run(walk(heroes=False)).steps))


class Build(unittest.TestCase):
    """整理图标的工具：给一个编的解包目录，做出来的能读回去。"""

    def harvest(self, root):
        meta, lines = root / "gapfill/ui/sprite_meta", []
        tables = root / "tables/local/tables"
        for folder in (meta, tables):
            folder.mkdir(parents=True)

        def sprite(place, image):
            """存成裁掉透明边的图，另记它原来的方框。"""
            ys, xs = np.nonzero(image[..., 3])
            x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
            file = "icons/growth/" + Path(place).name
            (root / "gapfill/ui/icons/growth").mkdir(parents=True, exist_ok=True)
            cv2.imencode(".png", image[y0:y1, x0:x1])[1].tofile(str(root / "gapfill/ui" / file))
            lines.append({"file": file, "container": "Assets/Arts/" + place, "rect_w": image.shape[1], "rect_h": image.shape[0],
                          "tex_rect_off_x": int(x0), "tex_rect_off_y": int(image.shape[0] - y1)})
        sprite("UI/Icon/Item/red.png", ART[RED1])
        sprite("UI/Icon/EquipmentUI/sword.png", GEAR["9001"])
        sprite("UI/Icon/Currency/tex_icon_currency_gold2.png", COIN)
        with (meta / "gapfill_t20_sprite_meta.csv").open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, lines[0].keys())
            writer.writeheader()
            writer.writerows(lines)

        def table(name, rows):
            (tables / f"{name}.json").write_text(json.dumps({"source": "hot 77", "columns": [], "rows": rows}, ensure_ascii=False), encoding="utf-8")
        item = {"bagType": 3, "subType": 32, "icon": "UI/Icon/Item/red.png"}
        table("common_item", [{**item, "id": 11, "name": "红石一", "rarity": 1}, {**item, "id": 12, "name": "红石二", "rarity": 2},
                              {**item, "id": 13, "name": "没有图的", "rarity": 2, "icon": "UI/Icon/Item/paid.png"}, {**item, "id": 14, "name": "一道菜", "rarity": 2, "bagType": 4}])
        table("accessory", [{"id": 9001, "texture": "UI/Icon/EquipmentItem/x.png,UI/Icon/EquipmentUI/sword.png,y"}])
        table("hero_level", [])
        return root

    def test_built_file_reads_back(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = builder.build(self.harvest(root / "harvest"), root / "out", log=lambda text: None)
            self.assertEqual(root / "out" / "77" / read.FILE, path)
            icons = read.load(root / "out").icons
            self.assertEqual(((RED1, RED2),), icons.keys)
            self.assertEqual({RED1: ("红石一", 1, 32), RED2: ("红石二", 2, 32)}, icons.info)
            self.assertEqual(("9001",), icons.gear_ids)
            np.testing.assert_allclose(icons.items[0], builder.item_tile(ART[RED1]), atol=1)
            with self.assertRaises(FileExistsError):
                builder.build(root / "harvest", root / "out", log=lambda text: None)
            builder.build(root / "harvest", root / "out", replace=True, log=lambda text: None)
            path.write_bytes(b"broken")
            self.assertIsNone(read.load(root / "out").icons)


class RealIcons(unittest.TestCase):
    def test_a_few_real_materials(self):
        """本机有图标资料才跑：抽一些真图标画进格子里，候选里一定有它。全部 337 种的结果写在 docs/spec/growth.md。"""
        know = read.load()
        if know.data is None or know.icons is None:
            self.skipTest("本机没有图标资料")
        place = {key: i for i, keys in enumerate(know.icons.keys) for key in keys}
        for key in random.Random(8).sample([key for key in know.data.part("items") if key in place], 20):
            tile, rarity = know.icons.items[place[key]].astype(np.float32), know.icons.info[key][1]
            tile[..., :3] *= 255 / np.maximum(tile[..., 3:], 1)
            image = Screen().bag_page().cell(1, 1, None, 5, rarity).paste(tile.clip(0, 255), 313.3, 283.8, 96).img
            self.assertEqual(rarity, read._colour(image, 313, 297))
            self.assertIn(key, read._like(image, 313, 297, rarity, know.icons), know.data.name(key))


class Safety(unittest.TestCase):
    def test_reader_only_reads(self):
        source = Path(read.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"camera|input_backend|SendInput|keybd|onnx|urllib|requests|socket", source))


if __name__ == "__main__":
    unittest.main()
