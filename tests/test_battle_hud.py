"""战斗界面读数：全用画出来的假界面，不依赖本机截图。

假界面的尺寸是另外照真实截图量的，故意不从 hud.py 里取：那边的位置写歪了，这里就会失败。
印记的位置颜色、头顶血条和圆标的比例，两边抄的是同一次测量，量错了这里看不出来，要靠真实画面核对。
"""
import contextlib
import io
import json
import math
import tempfile
import unittest
from dataclasses import fields
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from src.kibo.battle import hud
from src.kibo.battle.controller import Alert, Controller, Foe, Reading
from tools import check_battle_hud as tool

W, H = 1920, 1080
SHOTS = Path(r"ui_refs\capture")        # 只在本机
BADGE = {1: (110, 112, 255), 2: (72, 158, 255), 3: (124, 154, 206), 4: (90, 220, 170), 5: (216, 217, 104), 6: (252, 190, 110),
         7: (255, 152, 128), 8: (62, 196, 222), 9: (220, 116, 150), 0: (206, 182, 150)}      # 属性圆标的底色（蓝绿红）
ORB_HUE = {1: 2, 2: 15, 3: 10, 4: 60, 5: 88, 6: 100, 7: 117, 8: 21, 9: 131}
LIGHT = {"红": (.09, .112, 1.), "黄": (.241, .606, 1.)}      # 闪光那几条线的颜色，来自特效数据
TO_LIGHT = (np.arange(256, dtype=np.float32) / 255) ** 2.2
FROM_LIGHT = (np.linspace(0, 1, 4096) ** (1 / 2.2) * 255).astype(np.uint8)


@lru_cache(maxsize=8)
def ground(seed=0, light=90):
    """花背景：大块颜色加细纹理。真实画面没这么艳，所以颜色和灰度各掺一半。"""
    rng = np.random.default_rng(seed)
    big = rng.integers(0, 2 * light, (9, 16, 3)) * .5 + rng.integers(0, 2 * light, (9, 16, 1)) * .5
    big = cv2.resize(big.astype(np.uint8), (W, H), interpolation=cv2.INTER_CUBIC)
    return cv2.add(big, cv2.resize(rng.integers(0, 36, (270, 480, 3), np.uint8), (W, H)))


class Screen:
    """一张 1920×1080 的假界面。每个方法画一块，返回自己，可以连着写。"""

    def __init__(self, seed=0, light=90, back=None):
        self.img = ground(seed, light).copy() if back is None else np.full((H, W, 3), back, np.uint8)

    def glass(self, x0, y0, x1, y1, draw, alpha):
        """半透明地画：draw 在这一小块的副本上画，再按 alpha 叠回去。"""
        x0, y0, x1, y1 = (int(round(v)) for v in (x0, y0, x1, y1))
        part = self.img[y0:y1, x0:x1]
        layer = part.copy()
        draw(layer, x0, y0)
        cv2.addWeighted(layer, alpha, part, 1 - alpha, 0, part)
        return self

    def disc(self, x, y, r, colour, alpha=1., thick=-1):
        return self.glass(x - r - 6, y - r - 6, x + r + 7, y + r + 7, lambda p, a, b: cv2.circle(
            p, (round((x - a) * 16), round((y - b) * 16)), round(r * 16), colour, thick, cv2.LINE_AA, 4), alpha)

    def bar(self, x0, x1, y0, y1, colour, alpha=1.):
        return self.glass(x0, y0, x1, y1, lambda p, a, b: p.__setitem__(slice(None), colour), alpha)

    def word(self, text, x, y, size, colour=(255, 255, 255), thick=2, edge=(30, 30, 30)):
        (w, h), _ = cv2.getTextSize(text, 0, size, thick)
        at = round(x - w / 2), round(y + h / 2)
        if edge:
            cv2.putText(self.img, text, at, 0, size, edge, thick + 2, cv2.LINE_AA)
        cv2.putText(self.img, text, at, 0, size, colour, thick, cv2.LINE_AA)
        return self

    # ---- 界面 ----

    def menu(self, battle=False):
        """右上角一排图标。打首领时只剩最右边两个。"""
        for x, key in list(zip((1278, 1350, 1424, 1495, 1567, 1638, 1710, 1781, 1854), "YABDEFGPC"))[7 if battle else 0:]:
            cv2.rectangle(self.img, (x - 14, 34), (x + 14, 62), (70, 70, 70), 5)
            cv2.rectangle(self.img, (x - 13, 35), (x + 13, 61), (255, 255, 255), 4)
            cv2.circle(self.img, (x, 48), 5, (255, 255, 255), -1)
            self.disc(x, 90, 13, (40, 40, 40), .62).word(key, x, 90, .45, thick=1, edge=None)
        return self

    def team(self, active=1, hp=(100, 100, 100), energy=(100, 50, 10), dead=(), charging=()):
        """charging 是星携技还没好的人：编号外面没有亮环，只有一小段白弧在回充。"""
        for i, (life, power) in enumerate(zip(hp, energy)):
            y = 85 * i
            cv2.ellipse(self.img, (1806, 238 + y), (32, 36), 0, 0, 360, (190, 150, 220), -1, cv2.LINE_AA)
            if i in dead:
                self.bar(1776, 1836, 226 + y, 254 + y, (46, 40, 38))
                cv2.fillPoly(self.img, [np.array([(1794, 230 + y), (1804, 240 + y), (1794, 250 + y), (1784, 240 + y)])], (50, 30, 190))
            self.bar(1684, 1773, 262 + y, 268 + y, (0, 0, 0), .5)
            if life:
                self.bar(1685, 1685 + 87 * life / 100, 263 + y, 267 + y, (255, 255, 255))
            self.bar(1722, 1773, 270 + y, 275 + y, (0, 0, 0), .5)
            if power:
                self.bar(1722, 1722 + 50 * power / 100, 271 + y, 274 + y, (242, 180, 34))
            shown = .38 if i + 1 == active else 1.
            if i + 1 in charging:
                cv2.ellipse(self.img, (1859, 233 + y), (12, 12), 0, -90, -10, (250, 250, 250), 2, cv2.LINE_AA)
            else:
                self.disc(1859.4, 233 + y, 17, (190, 132, 129), .5 * shown).disc(1859.4, 233 + y, 11.3, (224, 162, 152), shown, 2)
            self.disc(1859.4, 233 + y, 10, (36, 34, 34), shown)
            before = self.img[218 + y:249 + y, 1844:1875].copy()
            self.word(str(i + 1), 1859.4, 233 + y, .55, edge=None)
            if i + 1 == active:
                part = self.img[218 + y:249 + y, 1844:1875]
                cv2.addWeighted(part, .45, before, .55, 0, part)
        return self

    def icon(self, x, y, kind):
        """技能图案：几种笔画分布不同的形状，亮白色。"""
        c, white = (round(x), round(y)), (250, 252, 255)
        if kind == "星":
            for k in range(8):
                a = k * math.pi / 4
                cv2.line(self.img, c, (round(x + 29 * math.sin(a)), round(y - 29 * math.cos(a))), white, 5, cv2.LINE_AA)
        elif kind == "叶":           # 12 点前面没有笔画，只看那里亮不亮会判错
            cv2.ellipse(self.img, (c[0], c[1] + 6), (24, 13), 0, 0, 360, white, -1, cv2.LINE_AA)
        else:
            cv2.circle(self.img, c, 25, white, 5, cv2.LINE_AA)
            cv2.circle(self.img, c, 8, white, -1, cv2.LINE_AA)
        return self

    def cooling(self, x, y, left, text):
        """冷却遮罩：从 12 点起顺时针一点点露出来，还剩的部分压暗一半，中间写秒数。"""
        r = 38
        a, b = round(x) - r, round(y) - r
        yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
        turn = (np.degrees(np.arctan2(xx, -yy)) + 360) % 360
        part = self.img[b:b + 2 * r + 1, a:a + 2 * r + 1]
        part[(turn >= 360 * (1 - left)) & (np.hypot(xx, yy) <= 36.8)] //= 2
        return self.word(text, x, y, .62)

    def ring(self, x, y, r, share):
        """能量环：从 12 点起逆时针长，满了整圈发白。"""
        self.disc(x, y, 37.5, (55, 58, 55), 1., 3)
        if share >= 1:
            # 真的白圈里外都镶着一道蓝边，圆心也不会正好落在整像素上
            return self.disc(x, y, 36.6, (250, 190, 60), .8, 8).disc(x + .7, y + .4, 36.5, (255, 255, 255), 1., 3)
        if share > 0:
            box = (round(x * 16), round(y * 16)), (round(r * 16),) * 2
            cv2.ellipse(self.img, *box, 0, -90 - 360 * share, -90, (253, 183, 27), 3, cv2.LINE_AA, 4)
        return self

    def skills(self, e=0., e_text="7", icon="圈", r=1., q=1., q_left=0., dodge=3, bare=False):
        """e、q_left 是冷却还剩几成，r、q 是能量几成。bare 是没带奇波又正打着：没有 Q 那一格，左边两个往右挪一格。"""
        s = 99.7 * bare
        for x, y, size in ((1450.5 + s, 991.5, 34), (1550.2 + s, 991.7, 34), *(() if bare else ((1643.8, 986, 39),)), (1742, 987, 39), (1839.2, 985.8, 39)):
            self.disc(x, y, size, (36, 34, 32), .62).disc(x, y, size, (90, 90, 90), .6, 1)
        for k in range(3):
            colour, alpha = ((168, 224, 128), 1.) if k < dodge else ((255, 255, 255), .15)
            self.glass(round(1512 + s), 954, round(1590 + s), 1032, lambda p, a, b, k=k: cv2.ellipse(
                p, (round((1550.2 + s - a) * 16), round((991.7 - b) * 16)), (488, 488), 0, -86 + 120 * k, 26 + 120 * k, colour, 3, cv2.LINE_AA, 4), alpha)
        cv2.line(self.img, (round(1436 + s), 1002), (round(1464 + s), 980), (175, 175, 175), 5, cv2.LINE_AA)
        cv2.line(self.img, (round(1540 + s), 978), (round(1562 + s), 1006), (225, 225, 225), 6, cv2.LINE_AA)
        for x, y, size, share in ((1643.8, 986, 36.6, q), (1839.2, 985.8, 34.5, r))[bare:]:
            cv2.line(self.img, (round(x) - 14, round(y) + 12), (round(x) + 16, round(y) - 10), (235, 245, 255), 7, cv2.LINE_AA)
            self.ring(x, y, size, share)
        self.label("Shift", 1550.7 + s, 31).label("E", 1741.8, 8)
        self.icon(1742, 987, icon)
        if e:
            self.cooling(1742, 987, e, e_text)
        if q_left:
            self.cooling(1643.8, 986, q_left, "15")
        return self

    def label(self, text, x, wide):
        """按钮下面写着按哪个键：深色的小条上几个白字，wide 是字有多宽。"""
        self.bar(x - wide / 2 - 9, x + wide / 2 + 9, 1030, 1053, (40, 38, 36), .8)
        size = wide / cv2.getTextSize(text, 0, 1., 2)[0][0]
        return self.word(text, x, 1041, size, edge=None)

    def mounted(self, two=False):
        """两种排法：带第三格的（Space、Shift、E），和只有两格、往右靠的（two，蝴蝶）。"""
        keys = ((1747, "Space", 40), (1833, "Shift", 31)) if two else ((1650, "Space", 40), (1735, "Shift", 31), (1839, "E", 8))
        for x, key, wide in keys:
            self.disc(x, 990, 37, (36, 34, 32), .62).word("^", x, 990, 1.).label(key, x, wide)
        return self

    def badge(self, x, y, r, element):
        self.disc(x, y, r, BADGE[element]).disc(x, y, r * .42, (250, 250, 250))
        return self

    def boss(self, hp=100, stance=100, elements=(7,), broken=False, trail=0, fury=False, card=835.5):
        """card 是捕捉线上那张小卡片的横坐标，默认在 29.7% 处；有的首领没有，写 None。"""
        left, wide = 653, 615
        if fury:
            self.bar(600, 1320, 60, 88, (40, 60, 240), .85).bar(600, 1320, 107, 113, (40, 30, 200), .8)
        self.bar(left - 6, left + wide + 6, 88, 107, (120, 120, 120), .5).bar(left - 6, left + wide + 6, 87, 89, (215, 215, 215), .8)
        self.bar(left - 6, left + wide + 6, 106, 108, (215, 215, 215), .8).bar(left - 4, left + wide + 4, 90, 105, (20, 20, 20), .55)
        if hp:
            self.bar(left, left + wide * hp / 100, 93, 103, (72, 94, 250))
        if trail:
            self.bar(left + wide * hp / 100, left + wide * (hp + trail) / 100, 93, 103, (255, 255, 255))
        if card:                        # 歪着放，黑底白框，中间一只白色的小动物头；会盖住一截血条
            for w, h, colour in ((13, 15, (62, 66, 62)), (11.2, 13.2, (250, 250, 250)), (9.4, 11.4, (52, 50, 62)), (4.8, 6.5, (255, 255, 255))):
                cv2.fillPoly(self.img, [np.array([(round((card + .97 * u + .24 * v) * 16), round((98.5 - .24 * u + .97 * v) * 16))
                                                  for u, v in ((-w, -h), (w, -h), (w, h), (-w, h))])], colour, cv2.LINE_AA, 4)
        if stance is not None:
            self.bar(left - 1, left + wide + 2, 114, 123, (20, 20, 20), .5)
            if stance:
                self.bar(left + 1, left + 1 + wide * stance / 100, 116, 121, (255, 255, 255))
            for x in (825, 1086):
                if left + wide * stance / 100 > x:
                    self.bar(x - 5, x + 5, 111, 126, (60, 60, 60)).bar(x - 2, x + 2, 112, 125, (255, 255, 255))
        if broken:
            self.glass(908, 104, 1014, 134, lambda p, a, b: cv2.ellipse(p, (961 - a, 119 - b), (50, 13), 0, 0, 360, (40, 150, 200), -1, cv2.LINE_AA), .5)       # 牌子外面一圈金光
            self.bar(918, 1004, 110, 128, (14, 60, 90)).word("BREAK", 961, 119, .6, (60, 200, 250), 1, (20, 24, 90))
        for k, e in enumerate(elements):
            self.badge(909 - 14.5 * (len(elements) - 1) + 29 * k, 71.7, 12.5, e)
        return self.word("ABC", 960 + 14 * (len(elements) - 1), 72, .7).word("Lv.84", 602, 98, .8)

    def enemy(self, x, y, wide=118, hp=100, elements=(3,), stance=None, slope=0., star=False, frame=False):
        """头顶血条：左端上方是属性圆标，精英更长、下面多一条白色架势槽，外面还有一圈红边。"""
        size = wide / (9.8 if stance is not None else 7.4)      # 圆标直径
        thick = size * (.39 if stance is not None else .33)

        def strip(x0, x1, y0, y1, colour, alpha=1.):
            tall = 6 + abs(slope) * wide
            self.glass(x - 4, y + y0 - tall, x + wide + 5, y + y1 + tall, lambda p, a, b: cv2.fillPoly(p, [np.array(
                [(round((x + u - a) * 16), round((y + v + slope * u - b) * 16)) for u, v in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))])],
                colour, cv2.LINE_AA, 4), alpha)
        if frame:
            strip(-8, wide + 8, -1.15 * thick, -.85 * thick, (60, 50, 200), .8)
            strip(-8, wide + 8, .95 * thick, 1.15 * thick, (60, 50, 200), .7)
            cv2.fillPoly(self.img, [np.array([(round(x + wide + u), round(y + v)) for u, v in ((10, 0), (18, -8), (26, 0), (18, 8))])], (60, 50, 210))
        strip(0, wide, -thick / 2, 0, (190, 190, 190), .6)
        strip(0, wide, 0, thick / 2, (90, 90, 90), .6)
        if hp:
            strip(0, wide * hp / 100, -thick / 2, 0, (118, 112, 238))
            strip(0, wide * hp / 100, 0, thick / 2, (58, 52, 224))
        if stance is not None:
            strip(0, wide, .55 * size, .75 * size, (30, 30, 30), .6)
            strip(0, wide * stance / 100, .55 * size, .75 * size, (255, 255, 255))
        for k, e in enumerate(elements):
            u = (.47 + 1.26 * k) * size
            self.badge(x + u, y - 1.1 * size + slope * u, size / 2, e)
        u = (.47 + 1.26 * len(elements)) * size
        cv2.putText(self.img, "Lv.70", (round(x + u), round(y - .8 * size + slope * u)), 0, size / 34, (245, 245, 245), 2, cv2.LINE_AA)
        return self.star(x + wide / 2, y + 150) if star else self

    def star(self, x, y):
        """锁定标记：八角白星，外面一圈红晕。"""
        r = 34
        yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
        glow = np.clip(1 - np.hypot(xx, yy) / r, 0, 1)[..., None] * .85
        part = self.img[round(y) - r:round(y) + r + 1, round(x) - r:round(x) + r + 1]
        part[:] = (part * (1 - glow) + np.array((50, 40, 215)) * glow).astype(np.uint8)
        for k in range(8):
            a, n = k * math.pi / 4, 22 if k % 2 == 0 else 11
            cv2.line(self.img, (round(x), round(y)), (round(x + n * math.sin(a)), round(y - n * math.cos(a))), (255, 255, 255), 3, cv2.LINE_AA)
        cv2.circle(self.img, (round(x), round(y)), 6, (255, 255, 255), -1, cv2.LINE_AA)
        return self

    FADES = (27, .06), (24, .1), (21, .15), (18, .35)          # 真的红晕是越往外越淡

    def lock(self, x, y, body=(235, 235, 235), wide=62, glow=((27, .45),)):
        """锁上以后身上那颗星，照实机的大小画：四条细长的臂越往外越淡，斜着四条短的，底下一块半透明的红。body 是身子的颜色，占一大块，wide 是它的半径；glow 是一圈圈红晕：(半径, 多浓)。"""
        if body is not None:
            self.disc(x, y, wide, body)
        for r, alpha in glow:
            self.disc(x, y, r, (70, 40, 215), alpha)

        def rays(first, long):
            return lambda p, a, b: [cv2.line(p, (x - a, y - b), (round(x - a + long * math.sin(t)), round(y - b - long * math.cos(t))), (255, 255, 255), 1, cv2.LINE_AA)
                                    for t in (first + k * math.pi / 2 for k in range(4))]
        for first, long, alpha in ((0, 14, .55), (0, 9, .75), (math.pi / 4, 6, .9)):
            self.glass(x - 20, y - 20, x + 21, y + 21, rays(first, long), alpha)
        return self.disc(x, y, 3, (255, 255, 255))

    def tag(self, x, y, level="Lv.9", name="■■", size=1., faint=1.):
        """没招惹过的奇波头上的名牌：半透明的深色底，白字，右边一个蓝圈套一张白卡，下面是名字。x、y 是「Lv.」的左上角。faint 是淡到几成。"""
        font, small = (ImageFont.truetype(face, round(n * size)) for face, n in (("arial.ttf", 13.6), ("msyh.ttc" if max(name, default="") >= "一" else "arial.ttf", 11.5)))
        wide = round((10 * len(level) - 7) * size)
        self.bar(x - 5 * size, x + wide + 22 * size, y - 2 * size, y + 15 * size, (40, 38, 42), .62 * faint)
        before = self.img.copy() if faint < 1 else None
        image = Image.fromarray(self.img)
        pen = ImageDraw.Draw(image)
        pen.text((x + 1.5 * size, y + 11.6 * size), level, font=font, fill=(255, 255, 255), anchor="ls")
        pen.text((x + 11 * size, y + 28 * size), name, font=small, fill=(214, 216, 220), anchor="ls")
        self.img = np.array(image)
        self.disc(x + wide + 11 * size, y + 6.5 * size, 10 * size, (195, 168, 101), 1., 2)
        cv2.rectangle(self.img, (round(x + wide + 7 * size), round(y + 2 * size)), (round(x + wide + 15 * size), round(y + 11 * size)), (245, 245, 245), 1, cv2.LINE_AA)
        self.disc(x + wide + 11 * size, y + 6.5 * size, 2.6 * size, (255, 255, 255))
        if before is not None:
            self.img = cv2.addWeighted(self.img, faint, before, 1 - faint, 0)
        return self

    def sliver(self, x, y, wide, hp=3., elite=False):
        """只剩一丝血的血条，照 1080p 真图画：一条灰槽，上半边亮、下半边暗，最左边一点红；左上两个圆标，后面写着「Lv.31」。elite：精英的长，圆标、字比起来小一截。"""
        size = wide / (9.8 if elite else 7.4)
        self.bar(x, x + wide, y, y + 3, (205, 208, 206), .68).bar(x, x + wide, y + 3, y + 6, (30, 30, 30), .35)
        self.bar(x, x + wide * hp / 100, y, y + 5, (90, 90, 250))
        self.badge(x + .47 * size, y - 1.1 * size, size / 2, 9).badge(x + 1.73 * size, y - 1.1 * size, size / 2, 2)
        letters = wide / (165 if elite else 125)
        return self.tag(x + .36 * wide, y - 22.5 * letters, "Lv.31", name="", size=letters)

    def marks(self, *orbs):
        """血条上方的印记：一颗小球是 1 枚；大球带 V 是 5 枚，占两格，排在最左边。整排以 988 居中。每颗外面有一圈同色的光晕。"""
        slots = sum(2 if five else 1 for _, five in orbs)
        x = 988 - 13.5 * slots
        for element, five in orbs:
            pick = lambda s, v: tuple(int(c) for c in cv2.cvtColor(np.uint8([[[ORB_HUE[element], s, v]]]), cv2.COLOR_HSV2BGR)[0, 0])
            cy, r = (965.5, 15.5) if five else (969.5, 10)
            cx = x + 13.5
            self.disc(cx, cy, r + 2.5, pick(170, 200), .35)
            self.disc(cx, cy, r, pick(110, 255)).disc(cx, cy, r - 1.5, pick(185, 235)).disc(cx - r * .5, cy - r * .5, r * .2, (255, 255, 255))
            if five:
                self.word("V", x + 29.5, 977.5, .72, (250, 245, 250), 2, (60, 40, 120))
            x += 54 if five else 27
        return self

    def coop(self, ring=(250, 250, 252)):
        self.disc(1063, 450, 42, (60, 90, 120), .75).disc(1063, 450, 44.5, ring, 1., 3)
        cv2.circle(self.img, (1063, 455), 13, (250, 252, 255), -1, cv2.LINE_AA)
        for k in range(5):
            a = (k - 2) * .6
            cv2.circle(self.img, (round(1063 + 24 * math.sin(a)), round(452 - 24 * math.cos(a))), 6, (120, 215, 255), -1, cv2.LINE_AA)
        return self.disc(1063, 509, 12, (95, 100, 110)).word("F", 1063, 509, .55, edge=None)

    def flash(self, colour, x, y, arm=400, tilt=0., near=.25, arc=False):
        """头顶的十字闪光。它是发光叠上去的：线芯烧得近白，外面一圈光晕才看得出颜色，周围还罩着一大片同色的光。"""
        dx, dy = np.arange(W, dtype=np.float32) - x, (np.arange(H, dtype=np.float32) - y)[:, None]
        line = lambda d: 2.2 * np.exp(-d * d / 8) + .6 * np.exp(-np.abs(d) / 7.5)
        fade = lambda u: np.clip((arm - np.abs(u)) / (.25 * arm), 0, 1)
        far = dx * dx + dy * dy
        power = np.maximum(line(dy - tilt * dx) * fade(dx), line(dx + 0 * dy) * fade(dy)) + near * np.exp(-far / 1e5) + 2 * np.exp(-far / 160)
        if arc:                         # 真实那张里还有一大圈扩开的光环，会和臂相交
            power = np.maximum(power, line(np.sqrt(far) - 560))
        lit = TO_LIGHT[self.img] + power[..., None] * np.array(LIGHT[colour], np.float32)
        self.img = FROM_LIGHT[(np.clip(lit, 0, 1) * 4095).astype(np.uint16)]
        return self

    # ---- 出图 ----

    def special(self, x, y, wide, glow=True, word=True):
        """特殊奇波头上那一行「SPECIAL」：一团左边泛青、右边泛紫的光，上面是衬线的字，头一个字母大一号。x、y 是字的左上角，wide 是字有多宽。"""
        k, across = wide / 82, np.linspace(0, 1, W, dtype=np.float32)
        tint = np.interp(np.arange(W), (x, x + wide), (0, 1))[None, :, None] * np.float32([45, -45, 105]) + np.float32([170, 175, 70])
        mask = np.zeros((H, W), np.float32)
        cv2.rectangle(mask, (round(x), round(y + 3 * k)), (round(x + wide), round(y + 20 * k)), 1., -1)
        part = slice(max(0, round(y - 20 * k)), round(y + 45 * k)), slice(max(0, round(x - 20 * k)), round(x + wide + 20 * k))
        mask = .85 * cv2.GaussianBlur(mask[part], (0, 0), 4 * k)[..., None] * glow
        self.img[part] = (self.img[part] * (1 - mask) + np.broadcast_to(tint, (H, W, 3))[part] * mask).astype(np.uint8)
        image = Image.fromarray(self.img)
        pen, at = ImageDraw.Draw(image), x
        big, small = (ImageFont.truetype("timesbd.ttf", round(n * k)) for n in (28, 21))
        for n, letter in enumerate("SPECIAL" if word else ""):
            pen.text((at, y + (19 if n else 21) * k), letter, font=small if n else big, fill=(205 + 6 * n, 245 - 6 * n, 235 + 2 * n) if glow else (240, 240, 240), anchor="ls")
            at += (small if n else big).getlength(letter) * wide / (big.getlength("S") + small.getlength("PECIAL"))
        self.img = np.array(image)
        return self

    def at(self, width):
        size = width, width * 9 // 16
        return self.img if width == W else cv2.resize(self.img, size, interpolation=cv2.INTER_AREA if width < W else cv2.INTER_CUBIC)


def world(seed=0, battle=False, **skills):
    return Screen(seed).menu(battle).team(active=2).skills(**skills)


SIZES = (1920, 2560, 1280)
SMALL = 640                 # 跑图记录里存的小图


class Case(unittest.TestCase):
    def sees(self, item, value, delta=None, least=hud.TRUST):
        """读到了、把握够、值对。"""
        self.assertIsNotNone(item.value, f"应该读到 {value}")
        self.assertGreaterEqual(item.sure, least)
        self.assertLessEqual(item.sure, 1.)
        self.assertEqual(item.value, value) if delta is None else self.assertAlmostEqual(item.value, value, delta=delta)

    def blind(self, item):
        self.assertTrue(item.value is None or item.sure < hud.TRUST, f"看不清却给了 {item}")


class FrameCost(Case):
    def test_fast_read_skips_unused_colour_planes(self):
        """快拍只认十字，不为下一张才需要的血条拆出整块色道。"""
        screen = world(45, True).flash("黄", 860, 380).enemy(820, 420).img
        reference = hud.look(screen)
        x, y, right, bottom = hud.FIELD
        expected = ((bottom - y) // 2, (right - x) // 2)
        with patch.object(cv2, "split", wraps=cv2.split) as split:
            fast = hud.look(screen, slow=False)
            self.assertEqual(reference.flashes, fast.flashes)
            self.assertIsNone(fast.foes)
            self.assertFalse(any(call.args[0].shape[:2] == expected for call in split.call_args_list))
        slow = hud.look(screen, fast=False)
        self.assertEqual(reference.foes, slow.foes)
        self.assertEqual(reference.star, slow.star)
        self.assertEqual(reference.items, slow.items)

    def test_match_peak_and_location_are_read_together(self):
        glyph = np.pad(hud._letters(1.), 5)
        with patch.object(cv2, "minMaxLoc", wraps=cv2.minMaxLoc) as scan:
            found = hud._levels(glyph, [1.])
        self.assertEqual([(5, 5, 1., 1.)], found)
        self.assertEqual(2, scan.call_count, "找出一块名牌，遮掉再看一眼")

    def test_no_level_candidate_does_not_need_a_gray_screen(self):
        frame = np.full((1080, 1920, 3), 80, np.uint8)
        with patch.object(cv2, "cvtColor", wraps=cv2.cvtColor) as convert:
            self.assertEqual((), hud.tags(frame))
        self.assertFalse(any(call.args[1] == cv2.COLOR_BGR2GRAY for call in convert.call_args_list))


class Geometry(Case):
    def test_full_frames_need_no_trimming(self):
        for size in ((1920, 1080), (2560, 1440), (640, 360)):
            self.assertEqual(hud.frame_box(np.full((size[1], size[0], 3), 90, np.uint8)), (0, 0, *size))

    def test_black_bars_are_trimmed(self):
        for size, pads in (((1920, 1080), (60, 60, 0, 0)), ((1920, 1080), (0, 0, 320, 320)), ((1280, 720), (31, 9, 40, 40)), ((2560, 1440), (80, 80, 0, 0)),
                           ((1920, 1080), (5, 5, 0, 0)), ((1920, 1080), (8, 8, 8, 8))):
            with self.subTest(size=size, pads=pads):
                top, bottom, left, right = pads
                frame = cv2.copyMakeBorder(world().at(size[0]), top, bottom, left, right, cv2.BORDER_CONSTANT)
                box = hud.frame_box(frame)
                self.assertTrue(np.allclose(box, (left, top, left + size[0], top + size[1]), atol=2), box)
                self.sees(hud.look(frame)["active"], 2)
                self.sees(hud.look(frame)["skill"], True)

    def test_a_few_black_rows_are_still_the_picture(self):
        """夜里、洞里最上面几行会全黑，去掉它们以后也差不多是 16:9，但那不是黑边，去了整张都会读歪。"""
        frame = world(40, True).img.copy()
        for rows in (1, 5, 6):
            frame[:rows] = 0
            self.assertEqual(hud.frame_box(frame), (0, 0, 1920, 1080))
        self.sees(hud.look(frame)["ultimate"], True)

    def test_a_wider_picture_inside_the_window_is_not_guessed(self):
        """窗口是 16:9，游戏画面更宽、上下留黑边：位置对不上，不硬套。"""
        self.assertIsNone(hud.frame_box(cv2.copyMakeBorder(np.full((810, 1920, 3), 90, np.uint8), 135, 135, 0, 0, cv2.BORDER_CONSTANT)))

    def test_black_bars_with_an_alpha_channel(self):
        frame = cv2.copyMakeBorder(world().img, 60, 60, 0, 0, cv2.BORDER_CONSTANT)
        self.assertEqual(hud.frame_box(cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)), (0, 60, 1920, 1140))

    def test_bars_next_to_a_dark_part_of_the_picture(self):
        frame = np.full((1080, 1920, 3), 90, np.uint8)
        frame[:300] = 0                 # 画面上半截本来就黑，和黑边连成一片
        self.assertEqual(hud.frame_box(cv2.copyMakeBorder(frame, 60, 60, 0, 0, cv2.BORDER_CONSTANT)), (0, 60, 1920, 1140))

    def test_a_dark_scene_is_not_mistaken_for_bars(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[200:700, 500:1500] = 120
        self.assertEqual(hud.frame_box(frame), (0, 0, 1920, 1080))

    def test_other_shapes_are_not_guessed(self):
        frame = cv2.resize(world().img, (2560, 1080))
        self.assertIsNone(hud.frame_box(frame))
        got = hud.look(frame)
        self.assertTrue(all(item.value is None for item in got.items.values()))
        self.assertIsNone(got.foes)
        self.assertIsNone(got.flashes)

    def test_nothing_to_read(self):
        for frame in (None, np.zeros((0, 0, 3), np.uint8), np.zeros((1080, 1920), np.uint8), np.zeros((1080, 1920, 3), np.uint8)):
            got = hud.look(frame, 3.)
            self.assertEqual(got.t, 3.)
            for name, item in got.items.items():
                with self.subTest(name=name):
                    self.blind(item)

    def test_four_channels_and_the_frame_is_left_alone(self):
        frame = world(battle=True).boss().at(1920)
        before = frame.copy()
        want = hud.look(frame)
        self.assertTrue(np.array_equal(frame, before))
        self.assertEqual(hud.look(cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)).items, want.items)

    def test_readings_are_plain_values(self):
        """读数要能直接写进日志，也不能让「is True」因为是别的库的布尔而落空。"""
        got = hud.look(world(34, True, e=.5, r=.4, q=.7).boss(52, 60).enemy(820, 420, star=True).marks((6, False)).img)
        for name, item in [*got.items.items(), *((k, getattr(foe, k)) for foe in got.foes for k in ("hp", "stance", "broken", "elements"))]:
            with self.subTest(name=name):
                self.assertIn(type(item.value), (type(None), bool, int, float, tuple, dict))
        self.assertTrue(all(type(foe.locked) is bool for foe in got.foes))


class Battle(Case):
    def test_all_icons_mean_no_battle_and_two_mean_battle(self):
        for seed, light in ((0, 90), (1, 40), (2, 120)):
            for size in (*SIZES, SMALL):
                for battle in (False, True):
                    with self.subTest(seed=seed, size=size, battle=battle):
                        self.sees(hud.look(Screen(seed, light).menu(battle).team().skills().at(size))["in_battle"], battle)

    def test_a_bright_sky_still_shows_the_icons(self):
        for battle in (False, True):
            self.sees(hud.look(Screen(back=(250, 246, 240)).menu(battle).team().skills().img)["in_battle"], battle)

    def test_no_kibo_moves_the_first_two_keys(self):
        """没带奇波的，一打起来 Q 那一格就没了，左边两个往右挪一格（12-31 璐璐卡实机，一打就认不出战斗界面）。"""
        for seed, light in ((0, 90), (1, 40), (2, 120)):
            for size in SIZES:
                for dodge in (0, 1, 3):
                    with self.subTest(seed=seed, size=size, dodge=dodge):
                        img = Screen(seed, light).menu().team().skills(bare=True, dodge=dodge).at(size)
                        got = hud.look(img)
                        self.assertTrue(hud.fighting_ui(img))
                        self.sees(got["kibo"], False)
                        self.sees(got["dodge"], dodge)
                        self.blind(got["kibo_left"])
        self.assertFalse(hud.fighting_ui(Screen(1, 90).menu().team().mounted().img))

    def test_riding_past_something_dark_is_not_a_fight(self):
        """骑着的时候 Space、Shift 那两格正好压在挪过一格的闪避、星鸣技上，左边再有一团黑（树、暗处的地面），
        就和没带奇波的一样，只有底下写的键不同（12-09、12-22 真图）。只有两格的，黑的要多一团。"""
        for seed, light in ((0, 90), (1, 40), (2, 120)):
            for size in (*SIZES, 640):
                for two in (False, True):
                    with self.subTest(seed=seed, size=size, two=two):
                        img = Screen(seed, light).menu().team()
                        for x in (1550, 1650)[:1 + two]:
                            img.disc(x, 991, 33, (10, 12, 10), .7)
                        img = img.mounted(two).at(size)
                        self.assertFalse(hud.fighting_ui(img))
                        self.blind(hud.look(img)["kibo"])

    def test_the_missing_key_says_the_fight_goes_on(self):
        """同一位的技能栏五格、少一格都见过，才拿它说在不在打；一眼认错不算；一直五格的（带着奇波）说不准。"""
        full, bare = (Screen(0, 90).menu().team().skills(bare=one).img for one in (False, True))
        for frames, want in (((full, bare, bare), None), ((full, bare, bare, bare), True), ((full, bare, bare, bare, full), False), ((bare,) * 4, None), ((full,) * 4, None)):
            reader = hud.BattleHud()
            for k, frame in enumerate(frames):
                reader.read(frame, .11 * k)
            with self.subTest(frames=[frame is bare for frame in frames]):
                self.assertIs(want, reader.engaged)

    def test_a_key_not_seen_for_long_says_nothing(self):
        """倒下以后技能栏正好让亮光盖住、怎么都认不出来：以前看到的「在打」过三秒就不作数，不能一直当成还有一只。"""
        full, bare = (Screen(0, 90).menu().team().skills(bare=one).img for one in (False, True))
        reader, lost = hud.BattleHud(), Screen(0, 90).menu().team().img
        for k, frame in enumerate((full, bare, bare, bare)):
            reader.read(frame, .1 * k)
        for t, want in ((2., True), (3.2, True), (3.5, None)):
            reader.read(lost, t)
            self.assertIs(want, reader.engaged, t)

    def test_when_the_last_bite_was(self):
        """咬一口是一眼掉一截，记的是掉的那一刻：hurt 要过三秒才消。烧着、中毒一点一点掉的不算让谁咬了，读错一眼的也不算。"""
        items = lambda hp: {name: hud.Seen(value, .9) for name, value in zip(("hp1", "hp2", "hp3"), (hp, 100., 100.))}
        for says, hps, want in (("一口", [100.] * 5 + [95.4] * 20, .5), ("烧着", [100. - .4 * k for k in range(25)], -math.inf), ("读错一眼", [100.] * 5 + [90.] + [100.] * 19, -math.inf)):
            reader = hud.BattleHud()
            for k, hp in enumerate(hps):
                reader._hurt(hud.Hud(.1 * k, items(hp), (), None, None))
            with self.subTest(says):
                self.assertAlmostEqual(want, reader.bitten_at)

    def test_the_star_far_below_the_bar_of_a_tall_one(self):
        """20261231_022308 第 82.5 秒：叶冠驼的血条在画面最上边，星在四百四十个像素下面，正对着它：是锁着它。矮的照旧不认，歪出去的、隔得比它的个子还远的也不认。"""
        reader, bar = hud.BattleHud(), hud.Enemy("小怪", hud.Seen(28.5, .9), box=(812, 58, 1040, 68))
        for tallest, star, own in ((4.01, (829, 508), True), (0., (829, 508), False), (4.01, (700, 508), False), (2., (829, 860), False)):
            reader.tallest = tallest
            got = reader._claim(hud.Hud(0., {}, (bar,), None, star))
            with self.subTest(tallest=tallest, star=star):
                self.assertEqual((own, star if own else None, None if own else star), (got.foes[0].locked, got.foes[0].star, got.star))

    def test_small_fights_keep_the_icons(self):
        """右上角图标只有打首领时才收起来，打小怪、精英时都在：看到敌人血条或预警就是在打。"""
        self.sees(hud.look(world(2).enemy(820, 420, hp=70).img)["in_battle"], True)
        self.sees(hud.look(world(2).flash("红", 860, 380).img)["in_battle"], True)
        on_foot, riding = hud.look(world(2).img)["in_battle"], hud.look(Screen(2).menu().team().mounted().img)["in_battle"]
        self.sees(riding, False)
        self.sees(on_foot, False)
        self.assertLess(on_foot.sure, .8)           # 站在地上时，敌人也可能只是在镜头外面
        self.assertGreater(riding.sure, .9)

    def test_a_flash_over_a_menu_is_not_a_fight(self):
        self.blind(hud.look(Screen(3).flash("黄", 860, 380).img)["in_battle"])

    def test_no_icons_at_all_is_unknown(self):
        self.blind(hud.look(Screen(3).img)["in_battle"])

    def test_a_boss_bar_is_enough(self):
        self.sees(hud.look(Screen(3).boss(hp=70).img)["in_battle"], True)

    def test_a_boss_fight_with_the_bar_hidden_is_not_an_empty_field(self):
        got = hud.look(world(3, True).img)
        self.sees(got["in_battle"], True)
        self.assertIsNone(got.foes)


class Team(Case):
    def test_who_is_on_the_field(self):
        for size in (*SIZES, SMALL):
            for active in (1, 2, 3):
                for seed, light in ((4, 90), (5, 30), (6, 125)):
                    with self.subTest(size=size, active=active, light=light):
                        self.sees(hud.look(Screen(seed, light).menu().team(active).skills().at(size))["active"], active)

    def test_who_has_the_join_skill_ready(self):
        """编号外面的亮环是这个人自己的星携技好了没有，不是能不能换他上来。主控自己的那圈是半透明的，不读。"""
        for size in SIZES:
            for charging in ((), (1, 3), (1,)):
                got = hud.look(Screen(4).menu(True).team(2, charging=charging).skills().at(size))
                with self.subTest(size=size, charging=charging):
                    self.sees(got["join1"], 1 not in charging)
                    self.sees(got["join3"], 3 not in charging)
                    self.blind(got["join2"])
        self.blind(hud.look(Screen(4).menu(True).team(2).skills().at(SMALL))["join1"])       # 小图上环和天空分不开
        sky = hud.look(Screen(back=(232, 184, 112)).menu(True).team(2, charging=(1, 3)).skills().img)
        self.assertFalse(sky.value("join1") or sky.value("join3"))

    def test_health(self):
        for size, close in ((1920, 2.), (2560, 2.), (1280, 3.), (SMALL, 5.)):
            got = hud.look(Screen(7).menu(True).team(2, hp=(100, 61.8, 23)).skills().at(size))
            for slot, want in enumerate((100, 61.8, 23), 1):
                with self.subTest(size=size, slot=slot):
                    self.sees(got[f"hp{slot}"], want, close)

    def test_a_sliver_of_health_is_not_zero(self):
        got = hud.look(Screen(8).menu(True).team(1, hp=(100, 4, 100)).skills().img)["hp2"]
        self.sees(got, 4, 2.)
        self.assertGreater(got.value, 0)

    def test_who_is_on_the_field_when_someone_is_down(self):
        got = hud.look(Screen(9).menu(True).team(3, hp=(100, 0, 100), dead=(1,)).skills().at(1280))
        self.sees(got["active"], 3)
        self.assertGreater(got["active"].sure, .8)

    def test_down_needs_an_empty_bar_and_the_mark(self):
        got = hud.look(Screen(9).menu(True).team(1, hp=(100, 0, 100), dead=(1,)).skills().img)
        self.sees(got["hp2"], 0)
        self.sees(got["hp1"], 100, 2.)
        self.blind(hud.look(Screen(9).menu(True).team(1, hp=(100, 0, 100)).skills().img)["hp2"])

    def test_the_level_up_banner_is_not_lost_blood(self):
        """升级的时候，那一位的血条右半截让一块天蓝色的「LV.60」横幅盖住，一秒半：那几眼她的血不作数，别人的、谁在场照读。20261231_091637 读成 100 → 47 → 40，当成自己还在掉血。
        五趟记录一万两千张小图里，这样的 13 张全认出来，别的一张没认错。"""
        for small in (False, True):
            for who in (1, 2, 3):
                for left in (1700, 1722, 1745):             # 滑出来、停住、收回去
                    scene = Screen().menu().team(active=1)
                    y = 85 * (who - 1)
                    scene.bar(left, 1826, 253 + y, 278 + y, (216, 176, 44))
                    scene.word("LV.60", 1775, 266 + y, .7, edge=None)
                    frame = cv2.resize(scene.img, (640, 360), interpolation=cv2.INTER_AREA) if small else scene.img
                    seen = hud.look(frame, 0.)
                    with self.subTest(small=small, who=who, left=left):
                        self.assertEqual([None if k == who else 100. for k in (1, 2, 3)], [seen.value(f"hp{k}") for k in (1, 2, 3)])
                        self.assertEqual(1, seen.value("active"))
        eyes = hud.BattleHud()
        for k in range(30):
            scene = Screen().menu().team(active=1)
            if 5 <= k < 17:
                scene.bar(1722, 1826, 253 + 170, 278 + 170, (216, 176, 44))
            eyes.read(scene.img, .12 * k)
            self.assertFalse(eyes.hurt)
        self.assertEqual(-math.inf, eyes.bitten_at)

    def test_real_loss_against_a_blue_sky_is_still_read(self):
        """天是蓝的、血真掉了的，照读。"""
        for sky in ((235, 175, 120), (250, 200, 90), (200, 150, 60)):
            scene = Screen()
            scene.img[:] = sky
            seen = hud.look(scene.menu().team(active=1, hp=(40, 100, 100)).img, 0.)
            self.assertAlmostEqual(40., seen.value("hp1"), delta=3., msg=str(sky))

    def test_a_dark_red_picture_is_not_a_dead_team(self):
        """过场的暗红画面和倒下的人头像上那块黑牌很像。三个人都读成 0，控制器会以为全倒了，再也不动。"""
        got = hud.look(Screen(back=(14, 12, 84)).img)
        for slot in (1, 2, 3):
            self.blind(got[f"hp{slot}"])

    def test_energy_in_front_of_a_blue_sky(self):
        got = hud.look(Screen(back=(232, 184, 112)).menu(True).team(1, energy=(5, 50, 100)).skills().img)
        for slot, want in enumerate((5, 50, 100), 1):
            self.sees(got[f"energy{slot}"], want, 5.)

    def test_energy_is_too_thin_on_a_small_picture(self):
        self.blind(hud.look(Screen(10).menu(True).team(1).skills().at(SMALL))["energy1"])

    def test_energy(self):
        got = hud.look(Screen(10).menu(True).team(1, energy=(100, 46, 0)).skills().img)
        for slot, want in enumerate((100, 46, 0), 1):
            self.sees(got[f"energy{slot}"], want, 5.)

    def test_hidden_hud_gives_nothing(self):
        for light in (30, 90, 125):
            got = hud.look(Screen(11, light).img)
            for name in ("active", "join1", "join2", "join3", "hp1", "hp2", "hp3", "energy1", "skill", "ultimate", "kibo", "dodge", "coop", "marks"):
                with self.subTest(light=light, name=name):
                    self.blind(got[name])


class Skills(Case):
    def test_ready(self):
        for size in (*SIZES, SMALL):
            for icon in ("圈", "星", "叶"):
                with self.subTest(size=size, icon=icon):
                    got = hud.look(world(12, True, icon=icon).at(size))
                    self.sees(got["skill"], True)
                    self.blind(got["skill_left"]) if got["skill_left"].value else self.assertIn(got["skill_left"].value, (None, 0.))

    def test_cooling_down(self):
        for size in (*SIZES, SMALL):
            for icon in ("圈", "星", "叶"):
                for left in (1., .8, .4, .12):
                    with self.subTest(size=size, icon=icon, left=left):
                        self.sees(hud.look(world(13, True, icon=icon, e=left).at(size))["skill"], False)

    def test_how_much_is_left(self):
        for left in (.9, .7, .4, .15):
            for icon in "圈星叶":           # 星形图案有从圆心放射的亮边，和遮罩的边很像
                for seed in (8, 14, 25):
                    with self.subTest(left=left, icon=icon, seed=seed):
                        self.sees(hud.look(Screen(seed, 50).menu(True).team(2).skills(icon=icon, e=left).img)["skill_left"], left, .06)

    def test_energy_rings(self):
        for size in (*SIZES, SMALL):
            for share in (0., .3, .75, .95):
                with self.subTest(size=size, share=share):
                    got = hud.look(world(15, True, r=share, q=share).at(size))
                    self.sees(got["ultimate"], False)
                    self.sees(got["kibo"], False)
                    if size != SMALL:
                        self.sees(got["ultimate_energy"], round(100 * share), 5)
            got = hud.look(world(15, True).at(size))
            self.sees(got["ultimate"], True)
            self.sees(got["kibo"], True)
            self.sees(got["ultimate_energy"], 100)

    def test_the_kibo_skill_can_cool_down_with_a_full_ring(self):
        """能量满了、还在冷却时，圈是满的但还是蓝的；整圈发白才是能用。白圈被压暗一截也不算好了。"""
        for share in (.99, 1.):
            got = hud.look(world(16, True, q=share, q_left=.6).img)
            with self.subTest(share=share):
                self.sees(got["kibo"], False)
                self.sees(got["kibo_left"], .6, .08)

    def test_dodges_left(self):
        for size in SIZES:
            for left in (3, 2, 1, 0):
                with self.subTest(size=size, left=left):
                    self.sees(hud.look(world(17, True, dodge=left).at(size))["dodge"], left)
        for left in (3, 1, 0):          # 草地和环一样绿
            self.sees(hud.look(Screen(back=(60, 180, 90)).menu(True).team().skills(dodge=left).img)["dodge"], left)
        self.blind(hud.look(world(17, True).at(SMALL))["dodge"])        # 小图上环不到一个像素宽

    def test_riding_has_no_battle_skills(self):
        for size in (1920, SMALL):
            got = hud.look(Screen(18).menu(True).team().mounted().at(size))
            for name in ("skill", "ultimate", "kibo", "dodge"):
                with self.subTest(size=size, name=name):
                    self.blind(got[name])

    def test_coop_prompt(self):
        for size in SIZES:
            self.sees(hud.look(world(19, True).coop().at(size))["coop"], True)
            self.sees(hud.look(world(19, True).at(size))["coop"], False)
        self.sees(hud.look(world(19, True).coop(ring=(110, 112, 112)).img)["coop"], False)     # 正在淡出，按了没用


class Boss(Case):
    def foe(self, screen, size=1920):
        foes = hud.look(screen.at(size)).foes
        self.assertTrue(foes, "没看到首领")
        self.assertEqual(foes[0].kind, "首领")
        return foes[0]

    def test_health_and_stance(self):
        for size, close in ((1920, 1.5), (2560, 1.5), (1280, 2.), (SMALL, 3.)):
            for hp, stance in ((100, 100), (72, 84), (41, 60), (18, 6)):
                with self.subTest(size=size, hp=hp):
                    foe = self.foe(world(20, True).boss(hp, stance), size)
                    self.sees(foe.hp, hp, close)
                    self.sees(foe.stance, stance, close + 1)
                    self.sees(foe.broken, False)

    def test_the_white_trail_after_a_hit_is_not_health(self):
        self.sees(self.foe(world(21, True).boss(55, 90, trail=6)).hp, 55, 1.5)

    def test_flames_around_the_bar(self):
        self.sees(self.foe(world(22, True).boss(97, 31, fury=True)).hp, 97, 1.5)

    def test_broken(self):
        for stance in (0, 25):
            foe = self.foe(world(23, True).boss(58, stance, broken=True))
            self.sees(foe.broken, True)
            self.sees(foe.stance, 0)

    def test_golden_scenery_is_not_a_broken_stance(self):
        """秋叶、沙地、红岩背后也是一片金，不能说成架势破了：控制器会把预警全扔掉。"""
        for back in ((60, 150, 200), (60, 90, 130), (90, 200, 235)):
            for stance in (84, 30):
                foe = self.foe(Screen(back=back).menu(True).team(2).skills().boss(72, stance))
                with self.subTest(back=back, stance=stance):
                    self.assertIsNot(hud._trusted(foe.broken), True)
                    if foe.stance.value is not None and foe.stance.sure >= hud.TRUST:
                        self.assertAlmostEqual(foe.stance.value, stance, delta=2)
            self.sees(self.foe(Screen(back=back).menu(True).team(2).skills().boss(72, 0, broken=True)).broken, True)

    def test_a_golden_patch_right_behind_the_word(self):
        """正中间恰好有一块金色的石头、草堆：字的笔画只占四五成，一整片金的不是字。"""
        for stance in (84, 30):         # 一根棕色树干。架势还多时，白条看得见从那里穿过去
            foe = self.foe(Screen(back=(110, 100, 70)).menu(True).team(2).skills().bar(910, 1010, 60, 135, (60, 90, 130)).boss(72, stance))
            self.assertIs(hud._trusted(foe.broken), False)
            self.sees(foe.stance, stance, 2)
        for light, size in ((80, 1920), (120, 1920), (120, 2560), (120, 1280)):
            for stance in (100, 30, 8, None):
                foe = self.foe(Screen(36, light).menu(True).team(2).skills().boss(72, stance), size)
                with self.subTest(light=light, size=size, stance=stance):
                    self.assertIsNot(hud._trusted(foe.broken), True)

    def test_almost_dead(self):
        """血剩一点点时红的只有一小截，靠架势槽、破架势的金字或者右上角图标作证。"""
        for hp in (6, 3):
            for more in (dict(stance=40), dict(stance=None), dict(stance=0, broken=True)):
                with self.subTest(hp=hp, **more):
                    self.sees(self.foe(world(3, True).boss(hp, **more)).hp, hp, 1.5)
        self.assertFalse([foe for foe in hud.look(world(3).bar(653, 690, 93, 103, (72, 94, 250)).img).foes or () if foe.kind == "首领"])

    def test_no_stance_bar(self):
        foe = self.foe(world(24, True).boss(80, None))
        self.blind(foe.stance)
        self.sees(foe.hp, 80, 1.5)

    def test_elements(self):
        for elements in ((7,), (5, 3), (1, 3), (2,), (3,), (8, 9), (6, 4)):
            for size in SIZES:
                with self.subTest(elements=elements, size=size):
                    self.sees(self.foe(world(25, True).boss(elements=elements), size).elements, elements)
        self.sees(self.foe(world(25, True).boss(elements=(0,))).elements, (0,))
        self.sees(self.foe(world(25, True).boss(elements=(1, 6, 4))).elements, (1, 6, 4))
        self.sees(self.foe(world(25, True).boss(elements=(5, 3)), SMALL).elements, (5, 3))

    def test_catch_line(self):
        """血要低到小卡片那里才能捉。卡片在哪因首领而异，没有卡片就不说。"""
        for card, hp, want in ((835.5, 34, False), (835.5, 24, True), (745.25, 24, False), (745.25, 20, False), (745.25, 9, True)):     # 29.7%、15%
            got = hud.look(world(26, True).boss(hp, 40, card=card).img)
            with self.subTest(card=card, hp=hp):
                self.sees(got["can_catch"], want)
                self.sees(got.foes[0].hp, hp, 1.5)
        self.blind(hud.look(world(26, True).boss(24, 40, card=None).img)["can_catch"])
        self.blind(hud.look(world(26).img)["can_catch"])

    def test_health_ending_under_the_card(self):
        """血正好剩到卡片底下，看不见尽头：按卡片的位置报，不说能不能捉。"""
        for hp in (28.6, 29.7, 30.8):
            got = hud.look(world(26, True).boss(hp, 40).img)
            with self.subTest(hp=hp):
                self.sees(got.foes[0].hp, hp, 2.)
                self.blind(got["can_catch"])

    def test_red_leaves_are_not_a_boss(self):
        """旧判断只看一行够不够红，红枫叶和火龙坐骑会让它误报。"""
        rng = np.random.default_rng(1)
        for seed in range(4):
            screen = world(27 + seed)
            for _ in range(60):
                x, y = rng.integers(500, 1400), rng.integers(10, 200)
                cv2.ellipse(screen.img, (int(x), int(y)), (90, 26), int(rng.integers(0, 180)), 0, 360, (40, int(rng.integers(60, 110)), 235), -1)
            with self.subTest(seed=seed):
                got = hud.look(screen.menu().img)
                self.assertFalse([foe for foe in got.foes or () if foe.kind == "首领"])
                self.sees(got["in_battle"], False)


class Locked(Case):
    """没招惹过的没有血条，锁上以后身上只有一颗白星。"""

    def star(self, screen, size=1920):
        return hud.look(screen.at(size)).star

    def test_found_whatever_the_body_looks_like(self):
        for size in (1920, 2560):
            for body in ((235, 235, 235), (60, 70, 110), (90, 180, 90), (215, 165, 80), (60, 60, 190), None):
                star = self.star(world(35).lock(1082, 418, body), size)
                with self.subTest(size=size, body=body):
                    self.assertIsNotNone(star)
                    self.assertLessEqual(math.dist(star, (1082, 418)), 3)

    def test_a_small_blue_body_on_the_sand(self):
        """水灵仔一系：身子蓝，把红晕压没了；身子又小，最外那一圈落在沙地上，沙地自己偏红。12-25 一趟里过半认不出来，又按一下锁定，等于自己解开。没有红晕的白十字不算。"""
        flat = lambda back: Screen(back=back).menu().team().skills()
        for size in (1920, 2560):
            for wide in (28, 36):
                star = self.star(flat((110, 150, 190)).lock(1082, 418, (235, 185, 70), wide, Screen.FADES), size)
                with self.subTest(size=size, wide=wide):
                    self.assertIsNotNone(star)
                    self.assertLessEqual(math.dist(star, (1082, 418)), 3)
        self.assertIsNone(self.star(flat((110, 150, 190)).lock(1082, 418, (235, 185, 70), 28, ())))
        self.assertIsNone(self.star(flat((120, 150, 175)).lock(1082, 418, None, glow=())))

    def test_the_last_bit_of_health_is_still_a_bar(self):
        """血剩百分之三，红的短得认不出血条，只剩一条灰槽。锁着它的时候算一条血条：以前只看得到星，SPECIAL 永远攒不够眼数，站在跟前二十几秒一刀不挥（12-25 08:41 那趟第 2 场）。"""
        flat = lambda: Screen(back=(90, 110, 100)).menu().team().skills()
        for size in (1920, 2560):
            for wide in (118, 140):
                got = hud.look(flat().sliver(820, 420, wide).lock(820 + wide // 2, 520, (60, 70, 110)).at(size))
                with self.subTest(size=size, wide=wide):
                    self.assertIsNone(got.star, "星算给这条血条了")
                    one, = got.foes
                    self.assertEqual(("小怪", True), (one.kind, one.locked))
                    self.assertTrue(0 < one.hp.value <= 8 and one.hp.sure >= hud.TRUST, one.hp)
                    self.assertLessEqual(max(abs(one.box[0] - 820), abs(one.box[2] - 820 - wide)), 5, one.box)
                    self.assertLessEqual(abs(one.box[1] - 420), 3)

    def test_the_empty_bar_of_an_elite_is_not_called_a_small_one(self):
        """精英只剩一丝血：报成小怪，单子外的就会当成要打的。照字的大小看得出槽长出一截，不报，星照旧单独报。"""
        for wide in (140, 165, 185):
            got = hud.look(Screen(back=(90, 110, 100)).menu().team().skills().sliver(820, 420, wide, elite=True).lock(820 + wide // 2, 520, (60, 70, 110)).img)
            with self.subTest(wide=wide):
                self.assertEqual([], [foe for foe in got.foes or () if foe.locked])
                self.assertIsNotNone(got.star)

    def test_what_only_looks_like_an_empty_bar(self):
        """没锁着谁的不认；真名牌后面正好横着一根长木头的不认；槽上面没写着「Lv.」的不认；星不在它底下的不认。"""
        flat = lambda: Screen(back=(90, 110, 100)).menu().team().skills()
        plank = lambda screen, x0, x1: screen.bar(x0, x1, 419, 425, (205, 208, 206), .7)
        for name, screen, star in (("没有星", flat().sliver(820, 420, 140), None), ("长木头", plank(flat().tag(844, 396, name="嘟噜"), 700, 1100).lock(872, 520), (872, 520)),
                                   ("没有字", plank(flat(), 820, 960).lock(890, 520), (890, 520)), ("星在旁边", flat().sliver(820, 420, 140).lock(1010, 520, (60, 70, 110)), (1010, 520))):
            got = hud.look(screen.img)
            with self.subTest(name):
                self.assertEqual([], [foe for foe in got.foes or () if foe.locked])
                self.assertTrue(got.star is None if star is None else math.dist(got.star, star) <= 3, got.star)

    def test_other_white_things_are_not_the_lock(self):
        """采集物的白闪光、伤害数字、白花、左边的任务图标，还有「BATTLE」那一大颗。"""
        screen = world(35)
        for k, (x, y) in enumerate(((700, 420), (1150, 492))):
            for a in range(4):
                cv2.line(screen.img, (x, y), (round(x + 14 * math.sin(a * math.pi / 2)), round(y - 14 * math.cos(a * math.pi / 2))), (255, 255, 255), 2, cv2.LINE_AA)
            cv2.circle(screen.img, (x, y), 4, (255, 255, 255), -1, cv2.LINE_AA)
        screen.word("1147", 1180, 600, .9).disc(900, 640, 9, (240, 240, 240)).disc(560, 700, 30, (60, 60, 210)).disc(560, 700, 8, (250, 250, 250))
        self.assertIsNone(self.star(screen))
        self.assertIsNone(self.star(world(35).lock(90, 350)), "左边任务栏上的图标也是白的")

    def test_the_key_hints_left_over_from_riding_are_not_the_lock(self):
        """下了坐骑，按键提示顶上有时还留着「提升高度 Space」「降低高度 Ctrl」（12-23 实机，一场里十几眼把 Space 上的字母认成了星）。"""
        self.assertIsNone(self.star(world(35).lock(1846, 615)))
        self.assertIsNotNone(self.star(world(35).lock(1560, 615)), "再往左就是场地，照样认")

    def test_a_bar_keeps_its_own_star(self):
        got = hud.look(world(34, True).enemy(820, 420, star=True).img)
        self.assertTrue(got.foes[0].locked)
        self.assertIsNone(got.star, "这颗星已经算给那条血条了")

    def test_on_any_body_it_belongs_to_the_bar_above(self):
        """身子什么颜色都有。顶着血条的被锁上了，不能说成「旁边有颗星、没有血条」。"""
        for body in ((235, 235, 235), (60, 70, 110), (90, 180, 90), (215, 165, 80), (60, 60, 190)):
            got = hud.look(world(34).enemy(820, 420).enemy(1200, 380).lock(879, 570, body).img)
            with self.subTest(body=body):
                self.assertIsNone(got.star)
                self.assertEqual([True, False], [foe.locked for foe in got.foes], "锁着的排前面")
                self.assertLess(got.foes[0].box[0], 900)
                self.assertLessEqual(math.dist(got.foes[0].star, (879, 570)), 4)

    def test_beside_the_bar_it_belongs_to_somebody_else(self):
        """要打的顶着血条，旁边那只没招惹过的没有血条、被锁上了：说成锁着要打的那只，一刀就砍在旁边那只身上。"""
        got = hud.look(world(34).enemy(700, 330, wide=150).lock(879, 550, body=(60, 70, 110)).img)
        self.assertEqual([False], [foe.locked for foe in got.foes])
        self.assertLessEqual(math.dist(got.star, (879, 550)), 3)

    def test_the_wide_bar_of_an_elite_does_not_take_it(self):
        """精英怪贴到脸上，血条五百多点宽：星在旁边那只要打的身上，不是它的。"""
        got = hud.look(world(34).enemy(400, 308, wide=528, stance=90, elements=(3, 4)).lock(1078, 470, body=(60, 70, 110)).img)
        self.assertEqual(["精英", False], [got.foes[0].kind, got.foes[0].locked])
        self.assertLessEqual(math.dist(got.star, (1078, 470)), 3)

    def test_a_star_under_no_bar_is_still_told(self):
        got = hud.look(world(34).enemy(400, 300, hp=80).lock(1300, 520).img)
        self.assertEqual([False], [foe.locked for foe in got.foes])
        self.assertLessEqual(math.dist(got.star, (1300, 520)), 3)


class Tags(Case):
    """没招惹过的奇波头上的名牌。"""

    def test_found_where_it_is(self):
        for size in (1920, 2560):
            for x, y, big in ((1014, 335, 1.), (760, 437, .9), (1618, 411, 1.1), (300, 620, 1.),
                              (1000, 400, 1.35), (700, 300, 1.6), (1200, 500, 1.9), (900, 200, 2.3), (1100, 560, 2.8)):          # 后五块是贴近的：12-25 以前一块都认不出来
                got = hud.tags(world(36).tag(x, y, size=big).at(size))
                with self.subTest(size=size, x=x, big=big):
                    self.assertEqual(1, len(got))
                    self.assertLessEqual(math.dist((got[0].x, got[0].y), (x, y)), 4 * max(1., big))
                    self.assertAlmostEqual(big, got[0].size, delta=.15 * max(1., big))

    def test_the_level_above_a_health_bar_is_not_one(self):
        """血条上面也写着「Lv.9」，远一点的字和名牌一样大：当成名牌，就凭空多出来一只叫不出名字的。"""
        plate = world(36, True).tag(844, 396)
        self.assertEqual(1, len(hud.plates(plate.img)))
        self.assertEqual((), hud.plates(plate.enemy(820, 420, wide=120).img))
        self.assertEqual(1, len(hud.plates(world(36, True).tag(844, 350).enemy(820, 420, wide=120).img)), "隔得开的是站在后面那只的")
        self.assertEqual(1, len(hud.plates(world(36, True).enemy(820, 420, wide=170).tag(858, 384).img)), "这么宽的血条，上面的字比名牌大得多：这块就是名牌")
        self.assertIsNone(hud.plates(None))

    def test_the_big_letters_above_a_wide_bar_are_not_a_plate(self):
        """贴近的血条宽两百多点，上面的「Lv.31」也放大了：血还多的靠旁边那条血条认，只剩一丝血、血条认不出来的靠下面那条槽。一样大的真名牌，名字五个字的，还在。"""
        for wide in (200, 240):
            for hp in (60, 10, 1):
                img = world(36, True).enemy(820, 420, wide=wide, hp=hp).tag(820 + .2 * wide, 420 - .2 * wide, "Lv.31", name="", size=wide / 125).img
                with self.subTest(wide=wide, hp=hp):
                    self.assertTrue(hud.tags(img), "字要认得出来，才说明是去掉的")
                    self.assertEqual((), hud.plates(img))
        for size in (1.35, 1.6, 1.9, 2.3, 2.8):
            with self.subTest(size=size):
                self.assertEqual(1, len(hud.plates(world(36, True).tag(844, 396, name="秋日守望者", size=size).img)))

    def test_special_is_looked_for_before_a_plate_is_thrown_away(self):
        """名字长的特殊奇波（前面多「异色」两个字），那行字也会占得像一条槽：写着 SPECIAL 的一律留下，不然没人看它。看着像槽的、旁边真有一条血条的，都一样。"""
        for size in (1.35, 1.6, 2.3):
            img = world(36, True).tag(844, 396, name="异色蓝羽西格尼", size=size).special(844 - 6 * size, 396 - 21 * size, 65 * size).img
            with self.subTest(size=size):
                self.assertEqual(1, len(hud.plates(img)))
        for hp in (60, 1):
            screen = world(36, True).enemy(820, 420, wide=200, hp=hp).tag(860, 380, "Lv.31", name="", size=1.6)
            with self.subTest(hp=hp):
                self.assertEqual((), hud.plates(screen.img))
                self.assertEqual(1, len(hud.plates(screen.special(860 - 9.6, 380 - 33.6, 104).img)))

    def test_the_letters_over_the_last_bit_of_health(self):
        """锁着的那只只剩一条灰槽，上面的「Lv.31」和名牌一样大：不是又来了一块叫不出名字的名牌。没锁着的说不准，留着去锁它；写着 SPECIAL 的一律留下。"""
        screen = Screen(back=(90, 110, 100)).menu().team().skills().sliver(820, 420, 140)
        self.assertEqual(1, len(hud.plates(screen.img)))
        self.assertEqual((), hud.plates(screen.lock(890, 520, (60, 70, 110)).img))
        size, x, y = 140 / 125, 820 + .36 * 140, 420 - .18 * 140
        self.assertEqual(1, len(hud.plates(screen.special(x - 6 * size, y - 21 * size, 65 * size).img)))

    def test_like_a_bar_but_the_line_cannot_be_seen(self):
        """像有一条槽，写 SPECIAL 的那一行又压在右上角图标底下：留着，算没看清的名牌，不能悄悄丢了没人知道。旁边真认出了血条的照去，血条自己会看。"""
        for y, hp, kept in ((125, 1, 1), (125, 60, 0), (300, 1, 0)):
            img = world(36, True).enemy(1360, y + 40, wide=200, hp=hp).img
            with self.subTest(y=y, hp=hp), patch.object(hud, "tags", lambda frame, y=y: (hud.Tag(1400., float(y), 1.6, .9),)):
                self.assertEqual(kept, len(hud.plates(img)))

    def test_a_big_plate_over_a_small_bar_stays(self):
        """贴近那只的大名牌，正好盖住远处一条小血条：不能当成那条血条上的字。"""
        self.assertEqual((True, False, False, True, False), tuple(hud.fits_bar(hud.Tag(0., 0., size, .9), wide, kind) for size, wide, kind in (
            (1.6, 200, "小怪"), (1., 200, "小怪"), (2.3, 90, "小怪"), (1.12, 200, "精英"), (1., 240, "精英"))))

    def test_two_that_overlap_are_two(self):
        got = hud.tags(world(36).tag(1014, 335).tag(1062, 337, "Lv.69").img)
        self.assertEqual(2, len(got))
        for tag, x in zip(sorted(got, key=lambda t: t.x), (1014, 1062)):
            self.assertAlmostEqual(x, tag.x, delta=4)

    def test_bright_ground_behind_it(self):
        for back in ((205, 215, 240), (120, 190, 225), (90, 160, 80)):
            with self.subTest(back=back):
                self.assertEqual(1, len(hud.tags(Screen(back=back).menu().team().skills().tag(1000, 400).img)))

    def test_other_white_words_are_not_tags(self):
        """NPC 的名字、任务、按键提示、伤害数字、队伍栏，都没有「Lv.」。"""
        screen = world(36).word("ABC", 700, 400, .5, thick=1).word("1147", 1180, 600, .9).word("COMBO", 490, 355, .9).word("Lot 5", 900, 300, .4, thick=1)
        screen.tag(200, 330).tag(1750, 300).tag(1720, 700)              # 这几块界面占着的地方不看
        self.assertEqual((), hud.tags(screen.img))

    def test_cannot_look_is_not_nobody(self):
        for frame in (None, np.zeros((360, 640, 3), np.uint8), np.zeros((1080, 1080, 3), np.uint8)):
            self.assertIsNone(hud.tags(frame))

    def test_what_is_written_on_it(self):
        """放大了给识字的，位置在名牌上；字认错了也照样拆得开。"""
        img, seen = world(36).tag(1014, 335).img, []
        tag, = hud.tags(img)

        def ocr(part):
            seen.append(part.shape)
            return " Lv.9 嘟噜M"
        self.assertEqual((9, "嘟噜"), hud.label(img, tag, ocr))
        high, wide = seen[0][:2]
        self.assertTrue(90 <= high <= 130 and 200 <= wide <= 280, seen)
        for said, want in (("LV.69嘟", (69, "嘟")), ("Lv.9嘟噜Lv.9嘟", (9, "嘟噜嘟")), ("", (None, "")), (None, (None, "")), ("Lv.999", (None, ""))):
            self.assertEqual(want, hud.label(img, tag, lambda part, said=said: said))
        self.assertEqual((9, ""), hud.label(world(36).tag(66, 62).img, hud.Tag(62., 60., 1., .9), lambda part: "Lv.9"), "贴着边的也裁得出来")


class Specials(Case):
    """头上有没有彩色的「SPECIAL」。打起来以后小地图图标、画面上的标记、名字都没了，只剩这一行。"""

    def test_seen_above_a_bar(self):
        for size in (1920, 2560):
            for seed, x, y, wide in ((31, 820, 420, 120), (5, 500, 300, 96), (12, 1200, 560, 170), (8, 903, 640, 220)):
                screen = world(seed, True).enemy(x, y, wide=wide)
                with self.subTest(size=size, x=x):
                    foe, = hud.look(screen.at(size)).foes
                    self.assertIsNone(hud.special(screen.at(size), foe))
                    img = screen.special(x + .155 * wide, y - .475 * wide, .685 * wide).at(size)
                    foe, = hud.look(img).foes
                    sure, at, *_ = hud.special(img, foe)
                    self.assertGreater(sure, .42)
                    self.assertLess(math.dist(at, (x + wide / 2, y - .38 * wide)), .08 * wide)

    def test_seen_above_a_plate(self):
        for x, y, big in ((1014, 335, 1.), (760, 437, .8), (300, 620, 1.12), (900, 400, 1.45), (700, 420, 2.1), (1000, 450, 2.55), (800, 500, 2.8)):          # 后四块是贴近的，大小故意落在两档中间
            screen = world(36).tag(x, y, "Lv.72", size=big)
            with self.subTest(x=x, big=big):
                self.assertEqual([None], [hud.special(screen.img, tag) for tag in hud.tags(screen.img)])
                img = screen.special(x - 6 * big, y - 21 * big, 65 * big).img
                self.assertTrue(all(hud.special(img, tag) for tag in hud.tags(img)))
                self.assertTrue(hud.tags(img))

    def test_never_says_none_whatever_the_size(self):
        """名牌多大只认成九档，真的大小常落在两档中间：写着 SPECIAL 的，认得出，或者说看不到，绝不能说没有；没写的说没有。"""
        for seed, x, y in ((36, 900, 420), (12, 1100, 520)):
            for step in range(17):
                big = 1.2 + .11 * step
                screen = world(seed).tag(x, y, "Lv.72", size=big)
                with self.subTest(seed=seed, big=big):
                    self.assertEqual([None], [hud.special(screen.img, tag) for tag in hud.tags(screen.img)])
                    img = screen.special(x - 6 * big, y - 21 * big, 65 * big).img
                    said = [hud.special(img, tag) for tag in hud.tags(img)]
                    self.assertTrue(said and None not in said, said)

    def test_a_line_under_the_icons_is_not_seen(self):
        """贴近的大名牌，上面那一行压在右上角图标、队伍栏底下：说看不到，不说没有。挪开了的照说没有。"""
        img = world(36, True).img
        for x, y, size, said in ((1300, 130, 2.3, False), (1300, 130, 1., False), (1300, 180, 2.3, None), (1300, 140, 1., None), (1000, 130, 2.3, None), (1600, 300, 2.3, False), (1480, 300, 2.3, None)):
            with self.subTest(x=x, y=y, size=size):
                self.assertIs(said, hud.special(img, hud.Tag(float(x), float(y), size, .9)))

    def test_a_plate_sliding_off_the_edge_never_breaks_it(self):
        """名牌一点一点滑出画面上边、左边、右边：每一格都答得出，切掉了的说看不到。以前切得剩两三格的那一下会出错，整眼都白看。"""
        img = world(36, True).img
        for size in (.6, 1., 1.7):
            for step in range(0, 130):
                for x, y in ((900., 20. + step), (20. + step, 400.), (1900. - step, 600.)):
                    self.assertIn(hud.special(img, hud.Tag(x, y, size, .9)), (None, False), (x, y, size))

    def test_letters_and_colours_must_both_be_there(self):
        for glow, word in ((False, True), (True, False)):
            img = world(31, True).enemy(820, 420, wide=120).special(838.6, 363, 82.2, glow=glow, word=word).img
            self.assertIsNone(hud.special(img, hud.look(img).foes[0]), (glow, word))
        self.assertIsNone(hud.special(world(31, True).enemy(820, 420, wide=120).word("SPECIAL", 880, 374, .6).img, hud.Enemy("小怪", box=(820, 420, 940, 424))))

    def test_the_red_elite_line_is_not_it(self):
        """从真画面上裁下来的十二小块（没有号码）。前六块是真的，除了第三块都是最不像的：让特效冲淡的、让界面和伞面盖住半截的，一块都不许漏。
        后六块是精英怪叠在一起，别人那行红色的 ELITE 正好落在该写 SPECIAL 的地方：以前都认成了，玩家白等十八分钟（2026-12-30）。它们要说「没有」，不能说看不清，不然围着一堆精英怪永远不敢挥。"""
        sheet = cv2.imdecode(np.fromfile(Path(__file__).parent / "images/special_lines.jpg", np.uint8), cv2.IMREAD_COLOR)
        kinds = (("小怪", 72, 85, 96), ("小怪", 60, 85, 119), ("小怪", 66, 85, 109), ("名牌", 98, 45, 1.), ("名牌", 100, 45, .9), ("名牌", 98, 45, 1.),
                 ("精英", 9, 81, 127), ("小怪", 49, 99, 141), ("小怪", 79, 76, 82), ("小怪", 79, 77, 82), ("小怪", 77, 79, 87), ("小怪", 73, 80, 94))
        for n, (kind, x, y, wide) in enumerate(kinds):
            img = np.zeros((1080, 1920, 3), np.uint8)
            img[400:510, 800:1040] = sheet[n // 4 * 110:n // 4 * 110 + 110, n % 4 * 240:n % 4 * 240 + 240]
            one = hud.Tag(800. + x, 400. + y, wide, .9) if kind == "名牌" else hud.Enemy(kind, box=(800 + x, 400 + y, 800 + x + wide, 404 + y))
            for size in (1920, 2560):
                got = hud.special(img if size == 1920 else cv2.resize(img, (2560, 1440), interpolation=cv2.INTER_CUBIC), one)
                with self.subTest(n=n, size=size):
                    if n >= 6:
                        self.assertIsNone(got)
                        continue
                    self.assertTrue(got)
                    self.assertTrue(got.red >= 25 and got.blue >= 40 and got.elite < got.score + .05, got)
                    self.assertEqual(n == 2, got.clear, "另外五块算是看到了，可不算看清楚：叫不叫他来要看有没有清楚的一眼")

    def test_a_glow_over_a_real_one_is_not_nothing(self):
        """真的那行字上盖了一层暖光、右头被压得偏红（审查 2026-12-30）：字还有六成像，ELITE 从没到过五成，不能照颜色说「没有」。字让光压得只剩四成多的，说看不到，不许说没有。"""
        sheet = cv2.imdecode(np.fromfile(Path(__file__).parent / "images/special_lines.jpg", np.uint8), cv2.IMREAD_COLOR)
        for n, (x, y, wide), glow, much, want in ((2, (66, 85, 109), (0, 90, 255), .3, True), (2, (66, 85, 109), (40, 60, 230), .4, True), (0, (72, 85, 96), (0, 90, 255), .3, False)):
            img = np.zeros((1080, 1920, 3), np.uint8)
            img[400:510, 800:1040] = (sheet[:110, n * 240:n * 240 + 240] * (1 - much) + np.array(glow) * much).astype(np.uint8)
            got = hud.special(img, hud.Enemy("小怪", box=(800 + x, 400 + y, 800 + x + wide, 404 + y)))
            with self.subTest(n=n, glow=glow):
                self.assertTrue(got if want else got is False, got)

    def test_the_one_beside_it_is_not_one(self):
        """旁边那只的字，不能算到这只头上：两只挨着，差着大半条血条。"""
        img = world(31, True).enemy(700, 420, wide=120).enemy(860, 430, wide=120).special(878.6, 373, 82.2).img
        self.assertEqual([False, True], [hud.special(img, foe) is not None for foe in sorted(hud.look(img).foes, key=lambda foe: foe.box[0])])

    def test_at_the_edge_of_the_picture(self):
        """有一截在画面外面：说看不到，不能说成没有，也不能报错。只切掉一点点的也认不出来了（各种底、各种大小画上去试，十五张一张都认不出），一样是看不到。"""
        img = world(31, True).img
        for box in ((900, 50, 1020, 54), (-20, 400, 100, 404), (1850, 400, 1970, 404), (900, 2, 1020, 6)):
            self.assertIs(False, hud.special(img, hud.Enemy("小怪", box=box)), box)
        for wide in (100, 140, 190):
            for up in (3.2, 3.5, 4.2):          # 血条顶边离画面上边有几个圆标高：3.52 个的时候，那一行正好顶着画面上边
                x, y = 860, up * wide / 7.4
                img = world(12, True).special(x + .155 * wide, y - .475 * wide, .685 * wide).img
                with self.subTest(wide=wide, up=up):
                    said = hud.special(img, hud.Enemy("小怪", box=(x, y, x + wide, y + 4)))
                    self.assertTrue(said if up > 4 else said is False, said)
        self.assertIs(False, hud.special(img, hud.Tag(1., 1., 1., .9)))
        self.assertIsNone(hud.special(img, hud.Enemy("小怪", box=(900, 400, 1020, 404))))

    @unittest.skipUnless(SHOTS.is_dir(), "这台电脑上没有特殊奇波打起来的真照片")
    def test_on_real_pictures(self):
        """真照片只在本机。打起来的特殊奇波，血条看得到的那几张都要认得出；追着人咬的精英怪不是。"""
        found = {}
        for name in ("throw_bobo6_083721", "throw_bobo5_083649", "throw_camel5_081719"):
            for path in sorted((SHOTS / name).glob("*.jpg"))[::4]:
                img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
                view = hud._View(img, hud.frame_box(img))           # 星结界面里 look() 不看敌人，直接找血条
                found.setdefault(name, []).extend(hud.special(img, foe) is not None for foe in hud._enemies(view, hud._field(view))[0]
                                                  if (foe.kind == "精英") == (name == "throw_camel5_081719"))
        self.assertGreater(len(found["throw_bobo6_083721"]), 2)
        self.assertGreater(len(found["throw_bobo5_083649"]), 5)
        self.assertGreaterEqual(sum(sum(row) for row in list(found.values())[:2]), .85 * sum(map(len, list(found.values())[:2])))
        self.assertFalse(any(found["throw_camel5_081719"]))


class Enemies(Case):
    def foes(self, screen, size=1920):
        return hud.look(screen.at(size)).foes

    def test_a_plain_enemy(self):
        for size in SIZES:
            for hp in (100, 80, 38, 15):
                for elements in ((3,), (2, 8), (4,)):
                    with self.subTest(size=size, hp=hp, elements=elements):
                        foes = self.foes(world(31, True).enemy(820, 420, hp=hp, elements=elements), size)
                        self.assertEqual(len(foes), 1)
                        self.sees(foes[0].hp, hp, 5)
                        self.sees(foes[0].elements, elements)
                        self.assertEqual(foes[0].kind, "小怪")

    def test_half_of_it_outside_the_picture(self):
        """血条有一截在画面右边外面：只算看得见的，不能看成又长又近，丢下正前方那只转过去。"""
        for hp in (100, 90):
            foe, = self.foes(world(31, True).enemy(1800, 540, wide=166, hp=hp))
            self.assertLessEqual(foe.box[2], 1920)
            self.assertLess((foe.box[2] - foe.box[0]) / 7.4, 23)
            self.assertIsNone(foe.hp.value, "一直红到画面边上，不知道外面那截是红的还是空的")

    def test_an_elite_has_a_stance_bar(self):
        foes = self.foes(world(32, True).enemy(700, 360, wide=200, hp=38, elements=(4,), stance=80))
        self.assertEqual(len(foes), 1)
        self.assertEqual(foes[0].kind, "精英")
        self.sees(foes[0].hp, 38, 5)
        self.sees(foes[0].stance, 80, 6)

    def test_a_tilted_bar(self):
        foes = self.foes(world(33, True).enemy(900, 400, hp=85, slope=-.09))
        self.assertEqual(len(foes), 1)
        self.sees(foes[0].hp, 85, 7)

    def test_the_locked_one_comes_first(self):
        foes = self.foes(world(34, True).enemy(500, 380, wide=150, hp=90).enemy(1000, 400, hp=50, star=True))
        self.assertEqual([foe.locked for foe in foes], [True, False])
        self.sees(foes[0].hp, 50, 5)

    def test_one_star_locks_one_enemy(self):
        """两个敌人站得近，血条宽的那个也够得着星，但锁定的只有一个。"""
        foes = self.foes(world(34, True).enemy(700, 330, wide=150).enemy(820, 400, star=True))
        self.assertEqual([(foe.locked, round(foe.box[0], -1)) for foe in foes], [(True, 820), (False, 700)])

    def test_the_boss_is_not_locked_when_the_star_is_on_someone_else(self):
        foes = self.foes(world(34, True).boss(80).enemy(820, 420, star=True))
        self.assertEqual([(foe.kind, foe.locked) for foe in foes], [("首领", False), ("小怪", True)])

    def test_two_bars_side_by_side(self):
        """第一条后面紧跟着另一条的红色，不能连成一条。白墙、亮云前面也一样。"""
        for screen, first in ((world(34, True), 60), (Screen(back=(205, 215, 240)).menu(True).team(2).skills(), 100)):
            foes = self.foes(screen.enemy(700, 400, hp=first).enemy(840, 400, hp=80))
            with self.subTest(first=first):
                self.assertEqual(len(foes), 2)
                for foe, want in zip(sorted(foes, key=lambda foe: foe.box[0]), (first, 80)):
                    self.sees(foe.hp, want, 4)

    def test_two_that_overlap_are_two(self):
        """两只肩并肩，一条血条的头插在另一条中间，高低只差几个像素：是两条，不是一条认了两遍。先看哪一条都一样。"""
        for wide, x, y in ((160, 780, 388), (160, 780, 384), (160, 760, 412), (150, 790, 409)):
            for order in (1, -1):
                screen = world(34, True)
                for at in ((700, 400), (x, y))[::order]:
                    screen = screen.enemy(*at, wide=wide)
                with self.subTest(wide=wide, x=x, y=y, order=order):
                    self.assertEqual([700, x], sorted(round(foe.box[0], -1) for foe in self.foes(screen)))

    def test_a_red_thing_far_behind_a_bar_on_pale_ground(self):
        foe, *_ = self.foes(Screen(back=(205, 215, 240)).menu().team().skills().enemy(700, 400, hp=100).bar(1000, 1020, 392, 408, (60, 60, 230)))
        self.sees(foe.hp, 100, 3)

    def test_a_bar_near_the_top_of_the_screen(self):
        """离得近的大个子，血条会跑到首领血条那一带。右上角图标都在，就不是首领。"""
        foes = self.foes(world(32).enemy(700, 90, wide=290, hp=80, elements=(7, 3), stance=60, frame=True))
        self.assertEqual([foe.kind for foe in foes], ["精英"])
        self.sees(foes[0].hp, 80, 5)
        self.assertEqual([foe.kind for foe in self.foes(world(31).enemy(640, 98, wide=150))], ["小怪"])

    def test_a_short_bar_without_a_readable_badge_is_not_nobody(self):
        """水属性的圆标在蓝天前面看不出来，红的又只剩一小截，但后面的空槽看得见。"""
        for hp in (20, 30):
            got = hud.look(Screen(back=(232, 184, 112)).menu().team().skills().enemy(820, 420, hp=hp, elements=(6,)).img)
            with self.subTest(hp=hp):
                self.assertNotEqual(got.foes, ())
                self.assertIsNot(got.value("in_battle"), False)

    def test_too_many_red_things_to_look_at(self):
        """满屏红花时细看的名额会用完，没看完就不能说没有敌人。"""
        screen = Screen(back=(110, 100, 70)).menu().team().skills()
        for k in range(30):
            screen.bar(200 + 45 * k, 220 + 45 * k, 700, 702, (70, 70, 230))
        self.assertNotEqual(self.foes(screen.enemy(820, 380, wide=92, hp=20)), ())

    def test_a_red_badge_is_not_the_lock(self):
        """火属性的圆标也是红底白心，站在旁边那个敌人血条下面时，看着像锁定标记。"""
        foes = self.foes(world(34, True).enemy(300, 230, wide=360, elements=(4,), stance=80, frame=True).enemy(640, 330, wide=224, elements=(1,), stance=80, frame=True))
        self.assertEqual([foe.locked for foe in foes], [False, False])

    def test_stance_when_little_health_is_left(self):
        """红的只剩一小截时，血条斜多少量不准；架势槽很长，不能跟丢。背景太亮看不出尽头时不说。"""
        for seed, light, x, y, wide, hp, stance in ((42, 80, 200, 414, 360, 8, 100), (57, 80, 620, 316, 180, 20, 75), (48, 100, 200, 323, 224, 20, 100)):
            for size in SIZES:
                foe = self.foes(Screen(seed, light).menu().team().skills().enemy(x, y, wide=wide, hp=hp, elements=(4,), stance=stance, frame=True), size)[0]
                with self.subTest(seed=seed, size=size):
                    self.sees(foe.stance, stance, 7) if hud._trusted(foe.stance) is not None else self.blind(foe.stance)

    def test_nobody_locked_when_no_star(self):
        foes = self.foes(world(34, True).enemy(500, 380, wide=150, hp=90).enemy(1000, 400, hp=50))
        self.assertEqual([foe.locked for foe in foes], [False, False])

    def test_an_elite_at_full_health(self):
        foes = self.foes(world(32, True).enemy(420, 300, wide=290, hp=100, elements=(7, 3), stance=100, frame=True))
        self.assertEqual([foe.kind for foe in foes], ["精英"])
        self.sees(foes[0].hp, 100, 5)
        self.sees(foes[0].stance, 100, 6)
        self.sees(foes[0].elements, (7, 3))

    def test_the_red_trim_of_an_elite_is_not_health(self):
        """精英血条右端有一块红色饰边，血快满时离得很近。"""
        for hp, stance in ((80, 60), (90, 60), (95, 60), (90, 84)):
            foes = self.foes(world(32, True).enemy(420, 300, wide=290, hp=hp, elements=(7, 3), stance=stance, frame=True))
            with self.subTest(hp=hp, stance=stance):
                self.assertEqual([foe.kind for foe in foes], ["精英"])
                self.sees(foes[0].hp, hp, 3)
                self.sees(foes[0].stance, stance, 4)

    def test_a_badge_the_same_colour_as_the_ground(self):
        for back, elements in (((60, 170, 130), (4,)), ((60, 170, 130), (2, 4)), ((60, 170, 130), (4, 2)), ((232, 184, 112), (3, 6))):
            foes = self.foes(Screen(back=back).menu().team().skills().enemy(820, 420, elements=elements))
            with self.subTest(elements=elements):
                self.assertEqual(len(foes), 1)
                self.assertIn(foes[0].elements.value if foes[0].elements.sure >= hud.TRUST else None, (None, elements))

    def test_the_text_beside_a_badge_is_not_another_badge(self):
        """圆标右边写着白字「Lv.」，背后的石头又恰好是某种属性的颜色，看着就像还有一个圆标。说不准就不说。"""
        for seed, light, size, x, y, wide, hp, elements in ((59, 100, 2560, 520, 239, 150, 45, (3,)), (16, 100, 1280, 250, 275, 150, 100, (5, 1)),
                                                            (52, 120, 1280, 1360, 237, 118, 45, (7,)), (57, 120, 1920, 250, 488, 100, 80, (5, 3))):
            foe, = self.foes(Screen(seed, light).menu().team().skills().enemy(x, y, wide=wide, hp=hp, elements=elements), size)
            with self.subTest(elements=elements):
                self.assertIn(hud._trusted(foe.elements), (None, elements))

    def test_no_element_and_three_elements(self):
        self.sees(self.foes(world(31, True).enemy(820, 420, wide=150, elements=(0,)))[0].elements, (0,))
        self.sees(self.foes(world(31, True).enemy(820, 420, wide=150, elements=(1, 6, 4)))[0].elements, (1, 6, 4))

    def test_a_big_elite_close_by(self):
        foes = self.foes(world(32, True).enemy(420, 420, wide=420, hp=60, elements=(1, 6), stance=70, frame=True))
        self.assertEqual([foe.kind for foe in foes], ["精英"])
        self.sees(foes[0].hp, 60, 5)
        self.sees(foes[0].elements, (1, 6))

    def test_an_elite_in_your_face(self):
        """2026-12-22 拍到的：精英怪自己冲上来，贴到脸上，血条有五六百点长、二十多点厚。原来嫌它太长太厚，当成一只都没有。
        红条下面那条细白的是架势，不是另一只。"""
        for size in SIZES:
            for x, y, wide in ((400, 298, 528), (690, 219, 500), (380, 420, 640)):
                for hp in (100, 62, 35):
                    foes = self.foes(world(32, True).enemy(x, y, wide=wide, hp=hp, elements=(2, 7), stance=100, frame=True), size)
                    with self.subTest(size=size, wide=wide, hp=hp):
                        self.assertEqual([foe.kind for foe in foes], ["精英"])
                        self.sees(foes[0].hp, hp, 4)
                        self.assertAlmostEqual(foes[0].box[2] - foes[0].box[0], wide, delta=.05 * wide)

    def test_an_elite_with_its_badges_out_of_sight(self):
        """贴得太近，血条左边一截、或者上面那排圆标出了画面：可以说不准有多少血，不能说没有敌人。"""
        for hidden in ((slice(150, 400), slice(300, 620)), (slice(150, 281), slice(300, 1100))):
            for hp in (100, 70):
                screen = world(32, True).enemy(420, 300, wide=560, hp=hp, elements=(2, 7), stance=100, frame=True)
                screen.img[hidden] = 90
                foes = self.foes(screen)
                with self.subTest(hidden=hidden, hp=hp):
                    self.assertIn([foe.kind for foe in foes or ()], ([], ["精英"]))
                    self.assertNotEqual((), foes)
                    self.assertTrue(not foes or foes[0].hp.value is None or abs(foes[0].hp.value - hp) <= 5)

    def test_a_weak_one_among_many_red_things(self):
        """满地红花红叶时，残血敌人的那一小截红也不能漏。"""
        screen, rng = world(37, True), np.random.default_rng(8)
        for _ in range(30):
            x, y = int(rng.integers(200, 1600)), int(rng.integers(560, 880))
            cv2.ellipse(screen.img, (x, y), (int(rng.integers(30, 60)), int(rng.integers(9, 14))), 0, 0, 360, (70, 75, int(rng.integers(200, 250))), -1)
        foes = self.foes(screen.enemy(820, 380, hp=18))
        self.assertEqual(len(foes), 1)
        self.sees(foes[0].hp, 18, 5)

    def test_a_badge_half_hidden_behind_someone(self):
        screen = world(37, True).enemy(700, 360, wide=224, hp=12, elements=(2, 8), stance=50, frame=True)
        cv2.ellipse(screen.img, (690, 335), (22, 30), 20, 0, 360, (190, 150, 235), -1, cv2.LINE_AA)
        foes = self.foes(screen)
        self.assertEqual(len(foes), 1)
        self.sees(foes[0].hp, 12, 3)
        self.blind(foes[0].elements)            # 只看得清第二个，不能说它只有一个属性

    def test_wind_and_earth_far_away_are_not_guessed(self):
        screen = world(38, True).enemy(820, 420, wide=92, elements=())
        screen.disc(820 + .47 * 12.4, 420 - 1.1 * 12.4, 6.2, (118, 180, 226)).disc(820 + .47 * 12.4, 420 - 1.1 * 12.4, 2.4, (250, 250, 250))
        foes = self.foes(screen)
        self.assertEqual(len(foes), 1)
        self.blind(foes[0].elements)

    def test_a_bar_beside_the_team_panel(self):
        """实机上打倒一只以后，另一只跑到画面右边，血条在队伍栏和按键提示之间。这里原来是不看的，数成了一只都没有。"""
        for size in SIZES:
            for x, y in ((1655, 486), (1730, 512), (20, 560)):
                for hp in (100, 45):
                    foes = self.foes(world(31).enemy(x, y, wide=166, hp=hp), size)
                    with self.subTest(size=size, x=x, hp=hp):
                        self.assertEqual(1, len(foes))
                        self.sees(foes[0].hp, hp, 5)

    def test_the_panels_themselves_are_not_enemies(self):
        """队伍头像、菜单上的红点、小地图上的红圈，再红也不是血条。"""
        screen = world(31)
        for x, y in ((1700, 300), (1760, 400), (1300, 70), (1700, 90), (1700, 700), (100, 150)):
            screen.enemy(x, y, wide=110)
        self.assertEqual((), self.foes(screen))

    def test_leaves_behind_a_full_bar_are_not_an_empty_slot(self):
        """满血的血条右边正好是一丛叶子，上亮下暗，看着像空槽又长了一截：实机上这样把满血读成了 95.9。"""
        screen = world(31).enemy(700, 400, wide=163)
        screen.bar(863, 870, 396, 400, (60, 130, 90)).bar(863, 870, 400, 404, (45, 95, 55))
        self.sees(self.foes(screen)[0].hp, 100, 2)

    def test_flames_and_rails_are_not_enemies(self):
        rng = np.random.default_rng(5)
        for seed in range(4):
            screen = world(39 + seed)
            for _ in range(14):
                x, y, n = rng.integers(250, 1400), rng.integers(200, 820), int(rng.integers(60, 260))
                for k in range(n):          # 长长一条，颜色一路在变
                    c = (int(60 + 50 * math.sin(k / 9)), int(90 + 60 * math.sin(k / 13)), 235)
                    cv2.line(screen.img, (int(x) + k, int(y)), (int(x) + k, int(y) + 9), c, 1)
            with self.subTest(seed=seed):
                self.assertEqual(self.foes(screen), ())

    def test_a_red_stripe_without_a_badge_is_neither_an_enemy_nor_nobody(self):
        """像血条、又没有圆标：不当敌人报，也不说「没有敌人」。圆标可能正好被挡住。"""
        got = hud.look(world(35).bar(700, 830, 400, 404, (118, 112, 238)).bar(700, 830, 404, 408, (58, 52, 224)).img)
        self.assertIsNone(got.foes)
        self.blind(got["in_battle"])

    def test_looked_and_nobody_there(self):
        self.assertEqual(self.foes(world(36)), ())
        self.assertIsNone(hud.look(Screen(36).img).foes)        # 界面都没有，不能说「没有敌人」
        self.assertIsNone(hud.look(world(36).at(SMALL)).foes)   # 小图上远处的血条不到两个像素高，没找到不等于没有


class Flashes(Case):
    def only(self, screen, colour, x, y, sizes=(*SIZES, SMALL)):
        for size in sizes:
            with self.subTest(size=size, colour=colour):
                seen = hud.look(screen.at(size)).flashes
                self.assertEqual([f.colour for f in seen], [colour])
                self.assertLess(math.hypot(seen[0].x - x, seen[0].y - y), 16)

    def test_colours(self):
        for seed, light in ((40, 90), (41, 40), (42, 110)):
            for colour in "红黄":
                self.only(Screen(seed, light).menu(True).team().skills().flash(colour, 860, 380), colour, 860, 380)

    def test_it_can_fill_the_whole_screen(self):
        """真实的一次金光：横竖都贯穿整个画面，横线有点斜，半边画面都被照成橙色。"""
        for colour in "红黄":
            self.only(world(45).flash(colour, 709, 690, arm=2400, tilt=-.04, near=.5, arc=True), colour, 709, 690)

    def test_a_small_one_far_away(self):
        for colour in "红黄":
            self.only(world(46, True).flash(colour, 1200, 420, arm=170, tilt=.03), colour, 1200, 420)

    def test_two_enemies_at_once(self):
        """两个敌人站得一样高，横着的臂连成一条，也是两次。"""
        for y in (420, 450):
            for colours in ("黄黄", "红黄"):
                seen = hud.look(world(48, True).flash(colours[0], 600, 420, near=.1).flash(colours[1], 1100, y, near=.1).img).flashes
                with self.subTest(y=y, colours=colours):
                    self.assertEqual([(round(f.x, -2), f.colour) for f in sorted(seen, key=lambda f: f.x)], [(600, colours[0]), (1100, colours[1])])

    def found(self, screen, *want, close=20):
        """这几处都要看见。红的看成红的或者分不清都行，看成黄的就会去反制一个只能躲的攻击。"""
        seen = hud.look(screen.img).flashes
        for colour, x, y in want:
            near = [f for f in seen if math.hypot(f.x - x, f.y - y) < close]
            with self.subTest(colour=colour, x=x, y=y):
                self.assertTrue(near, seen)
                self.assertIn(near[0].colour, (colour, None))

    def test_long_arms_over_each_other(self):
        """真的那次金光，臂贯穿整个屏幕。两个敌人同时闪时，臂会叠在另一个十字上。"""
        for y in (420, 480, 444):
            for a, b in ("红黄", "黄红", "黄黄"):
                self.found(Screen(back=(90, 90, 90)).menu(True).team().skills().flash(a, 600, 420, arm=900, near=.1).flash(b, 1100, y, arm=900, near=.1), (a, 600, 420), (b, 1100, y), close=80)          # 两条臂的交点离得太近，会说成是那里

    def test_three_enemies_at_once(self):
        """臂两两相交，像十字的地方有九处，真的三处都要看到。"""
        spots = ("黄", 600, 250), ("黄", 900, 400), ("红", 750, 550)
        screen = Screen(back=(90, 90, 90)).menu(True).team().skills()
        for spot in spots:
            screen.flash(*spot, arm=600, near=.1)
        self.found(screen, *spots)

    def test_beside_a_health_bar(self):
        """血条就在闪光上面二十来个像素，不能把横着的臂抵掉。"""
        for y in (418, 424, 430):
            self.found(Screen(back=(60, 60, 60)).menu(True).team().skills().enemy(801, 400).flash("黄", 860, y), ("黄", 860, y))

    def test_same_height_near_the_edge(self):
        self.found(world(48, True).flash("黄", 230, 420, near=.1).flash("黄", 900, 420, near=.1), ("黄", 230, 420), ("黄", 900, 420))

    def test_the_ground_does_not_change_the_colour(self):
        """红光叠在草地、沙地上，看上去是黄的。认成黄的就会去反制一个只能躲的攻击。"""
        for back in ((60, 170, 130), (50, 130, 100), (90, 165, 200), (60, 180, 90), (110, 190, 215)):
            for colour in "红黄":
                self.only(Screen(back=back).menu(True).team().skills().flash(colour, 860, 380), colour, 860, 380, sizes=(1920, SMALL))

    def test_near_the_edges(self):
        """敌人很高、离得很近时，头顶的闪光会贴着画面上沿。最上面 72 个像素、首领血条那一行看不了。"""
        self.only(world(40).flash("黄", 500, 78), "黄", 500, 78)
        self.only(world(40, True).boss().flash("红", 960, 140), "红", 960, 140)
        self.assertEqual(hud.look(world(43, True).flash("黄", 1700, 500).img).flashes, ())      # 右边 282 个像素里的看不了，写在说明页里

    def test_an_arm_behind_the_boss_bar_is_not_a_second_one(self):
        """竖着的臂穿过首领血条，也像一个十字。"""
        for y in (300, 420):
            self.only(world(44, True).boss(hp=90).flash("红", 900, y, arm=600), "红", 900, y)

    def test_one_arm_may_be_hidden(self):
        screen = world(47, True).flash("黄", 860, 380)
        screen.bar(700, 850, 300, 460, (60, 70, 60))
        self.only(screen, "黄", 860, 380)

    def test_in_front_of_something_bright(self):
        self.only(Screen(back=(150, 175, 190)).menu(True).team().skills().flash("红", 900, 420), "红", 900, 420)
        self.only(Screen(back=(150, 175, 190)).menu(True).team().skills().flash("黄", 900, 420), "黄", 900, 420)
        self.only(Screen(back=(200, 160, 100)).menu(True).team().skills().flash("红", 900, 420), "红", 900, 420)       # 蓝天前面，红线是粉紫色

    def test_nothing_that_only_looks_a_bit_like_one(self):
        plain = world(43, True)
        star = world(43, True).star(900, 420)
        band = world(43, True)
        band.bar(500, 1300, 396, 440, (40, 45, 250)).bar(880, 924, 200, 800, (40, 45, 250))      # 很粗的十字
        stripe = world(43, True).bar(600, 1200, 418, 422, (150, 240, 255))                       # 只有一条线
        corner = world(43, True).bar(900, 1200, 418, 422, (150, 240, 255)).bar(900, 904, 420, 700, (150, 240, 255))
        white = world(43, True).bar(600, 1200, 418, 422, (255, 255, 255)).bar(898, 902, 150, 700, (255, 255, 255))       # 白十字不是预警
        leaves = world(43, True).enemy(820, 420, hp=60)
        for name, screen in (("空", plain), ("锁定星", star), ("粗十字", band), ("单线", stripe), ("拐角", corner), ("白十字", white), ("血条", leaves)):
            with self.subTest(name=name):
                self.assertEqual(hud.look(screen.img).flashes, ())

    def test_only_the_fast_part(self):
        got = hud.look(world(44, True).flash("黄", 860, 380).boss().img, slow=False)
        self.assertEqual(len(got.flashes), 1)
        self.assertIsNone(got.foes)
        self.assertTrue(all(item.value is None for item in got.items.values()))
        self.assertIsNone(hud.look(world(44, True).img, fast=False).flashes)


class Alerts(Case):
    @classmethod
    def setUpClass(cls):
        cls.plain = world(50, True).img
        cls.yellow = world(50, True).flash("黄", 860, 380).img
        cls.red = world(50, True).flash("红", 860, 380).img
        cls.other = world(50, True).flash("黄", 1300, 500).img

    def setUp(self):
        self.reader = hud.BattleHud()

    def alerts(self, frame, t):
        return self.reader.read(frame, t, slow=False).alerts

    def test_one_flash_keeps_its_first_moment(self):
        self.assertEqual(self.alerts(self.plain, 0.), ())
        self.assertEqual(self.alerts(self.yellow, .1), (Alert("黄", .1),))
        for t in (.16, .24, .4):
            self.assertEqual(self.alerts(self.yellow, t), (Alert("黄", .1),))
        self.assertEqual(self.alerts(self.plain, .8), ())
        self.assertEqual(self.alerts(self.yellow, 1.6), (Alert("黄", 1.6),))      # 隔了这么久是另一次

    def test_a_missed_frame_does_not_start_a_new_one(self):
        self.alerts(self.yellow, .1)
        self.assertEqual(self.alerts(self.plain, .15), (Alert("黄", .1),))
        self.assertEqual(self.alerts(self.yellow, .2), (Alert("黄", .1),))

    def test_two_enemies_are_two_alerts(self):
        self.alerts(self.yellow, .1)
        seen = self.alerts(self.other, .2)
        self.assertEqual(sorted(a.seen_at for a in seen), [.1, .2])

    def test_a_new_flash_beside_an_old_one_does_not_steal_its_moment(self):
        """两个敌人挨得近，后亮的那个先被看到，也不能把先亮的那次顶掉。"""
        flash = lambda x: hud.Flash("黄", x, 400., .9)
        reader = hud.BattleHud()
        reader._alerts(hud.Hud(.1, {}, None, (flash(900.),)))
        seen = reader._alerts(hud.Hud(.25, {}, None, (flash(1060.), flash(905.))))
        self.assertEqual(sorted(a.seen_at for a in seen), [.1, .25])
        self.assertEqual({round(track.x): track.first for track in reader.tracks}, {905: .1, 1060: .25})

    def moments(self, *flashes, until=4., step=.06):
        """按 (颜色, 从几秒, 到几秒, x, 每秒横着挪多少) 亮灭，每 0.06 秒看一次：前后报过哪些预警，{开始时刻: 颜色}。"""
        reader, seen = hud.BattleHud(), {}
        for k in range(round(until / step)):
            t = k * step
            lit = {at: hud.Flash(colour, at + sum(rest) * t, 400., .9) for colour, a, z, at, *rest in flashes if a <= t < z}       # 同一处叠着两次，也只看得见一个十字
            for alert in reader._alerts(hud.Hud(t, {}, None, tuple(lit.values()))):
                seen[round(alert.seen_at, 2)] = alert.kind
        return seen

    def test_the_same_enemy_flashing_again_is_a_new_warning(self):
        """出招数据里，同一个敌人头上最多连着闪三次，隔 0.5 到 0.95 秒；一次亮 0.7 秒，隔得近的首尾相接，中间不灭。"""
        for gap, close in ((.5, .35), (.6, .17), (.68, .17), (.8, .1), (.95, .1)):
            starts = [.3, .3 + gap, .3 + 2 * gap]
            seen = self.moments(*(("红", a, a + .7, 900.) for a in starts))
            with self.subTest(gap=gap):
                self.assertEqual(len(seen), 3, seen)
                for got, want in zip(sorted(seen), starts):
                    self.assertLess(abs(got - want), close, seen)

    def test_another_colour_on_the_same_enemy_is_a_new_warning(self):
        """黄圈还没灭，同一个敌人又亮了红圈：红的只能躲，不能并进前面那次黄的。叠着的时候看着是黄的，黄的灭了才认得出。"""
        seen = self.moments(("黄", .3, .66, 900.), ("红", .66, 1.36, 900.))
        self.assertEqual(sorted(seen.values()), ["红", "黄"])
        self.assertLess(abs(max(seen) - .66), .1)

    def test_one_flash_is_one_warning_however_often_we_look(self):
        """没去看，不等于灭了。"""
        for step in (.06, .1, .2, .21, .3):
            with self.subTest(step=step):
                self.assertEqual(len(self.moments(("黄", .1, .8, 900.), step=step)), 1)

    def test_one_wrong_colour_in_between_changes_nothing(self):
        reader = hud.BattleHud()
        for k, colour in enumerate("黄黄红黄黄"):
            seen = reader._alerts(hud.Hud(.1 + k * .06, {}, None, (hud.Flash(colour, 900., 400., .9),)))
        self.assertEqual(seen, (Alert("黄", .1),))

    def test_unclear_colours_do_not_count(self):
        reader = hud.BattleHud()
        for k, colour in enumerate((None, None, "黄", None)):
            seen = reader._alerts(hud.Hud(k * .06, {}, None, (hud.Flash(colour, 900., 400., .9),)))
            self.assertEqual([alert.kind for alert in seen], [None if k < 2 else "黄"])

    def test_something_lit_all_the_time_is_scenery(self):
        """预警最多连着闪三次。一直亮着不灭的是红花、灯，不能让人一直躲。"""
        reader = hud.BattleHud()
        for k in range(100):
            seen = reader._alerts(hud.Hud(k * .06, {}, None, (hud.Flash("红", 900., 400., .9),)))
        self.assertEqual(seen, ())
        reader, frame = hud.BattleHud(), world(67).flash("红", 860, 380).img
        fights = [reader.read(frame, k * .1).in_battle for k in range(80)]
        self.assertIs(fights[10], True)
        self.assertIs(fights[-1], None)         # 也不能一直说还在打

    def test_a_warning_keeps_its_moment_while_the_camera_turns(self):
        self.assertEqual(self.moments(("黄", .3, .95, 300., 1200.)), {.3: "黄"})

    def test_red_comes_last(self):
        """控制器把挨得近的几次并成一次，颜色听最后一个的。红的只能躲，要排最后。"""
        lit = tuple(hud.Flash(colour, x, 400., .9) for colour, x in (("红", 400.), (None, 900.), ("黄", 1400.)))
        self.assertEqual([alert.kind for alert in hud.BattleHud()._alerts(hud.Hud(1., {}, None, lit))], ["黄", None, "红"])
        brain, reader = Controller([None] * 3), hud.BattleHud()
        done = [brain.react(Reading(k * .06, True, alerts=reader._alerts(hud.Hud(k * .06, {}, None, lit[::2] if k < 11 else ())))) for k in range(14)]
        self.assertEqual({intent.action for intent in done if intent}, {"dodge"})

    def test_the_colour_seen_more_often_wins(self):
        self.alerts(self.red, .1)
        self.alerts(self.yellow, .15)
        self.assertEqual(self.alerts(self.yellow, .2)[0].kind, "黄")

    def test_a_dead_picture_is_unknown_not_clear(self):
        self.assertIsNone(self.alerts(np.zeros((1080, 1920, 3), np.uint8), 1.))
        self.assertIsNone(self.alerts(None, 1.1))


class ForTheController(Case):
    def test_fields_line_up(self):
        reader = hud.BattleHud()
        frame = Screen(60).menu(True).team(2, hp=(100, 61.8, 23)).skills(e=.5, r=.4).boss(72, 84, (5, 3)).marks((6, False)).img
        reading = reader.read(frame, 12.5)
        self.assertIsInstance(reading, Reading)
        self.assertEqual((reading.t, reading.in_battle, reading.active), (12.5, True, 2))
        self.assertEqual((reading.skill, reading.ultimate, reading.kibo, reading.coop), (False, False, True, False))
        self.assertTrue(np.allclose(reading.hp, (100, 61.8, 23), atol=2))
        self.assertEqual(reading.alerts, ())
        foe, = reading.foes
        self.assertIsInstance(foe, Foe)
        self.assertEqual((foe.kind, foe.elements, foe.broken, foe.locked), ("首领", (5, 3), False, True))
        self.assertTrue(np.allclose((foe.hp, foe.stance), (72, 84), atol=2))
        self.assertIsNone(reading.swap)         # 能不能换人，画面上看不出来
        self.assertIsNone(reading.special)      # 特殊奇波由小地图那边认

    def test_unsure_becomes_none(self):
        reading = hud.BattleHud().read(Screen(61).img, 1.)
        for field in fields(Reading):
            if field.name not in ("t", "hp", "alerts"):
                with self.subTest(name=field.name):
                    self.assertIsNone(getattr(reading, field.name))
        self.assertEqual(reading.hp, (None, None, None))
        for sure, want in ((.59, None), (.6, True)):        # 把握不到线的一律当看不清
            self.assertIs(hud.Hud(0., dict.fromkeys(hud.ITEMS, hud.BLIND) | {"skill": hud.Seen(True, sure)}).value("skill"), want)
        reader = hud.BattleHud()
        foe, = reader._foes(hud.Hud(0., dict.fromkeys(hud.ITEMS, hud.BLIND), (hud.Enemy("小怪", hud.Seen(40., .59), elements=hud.Seen((3,), .5)),)))
        self.assertEqual((foe.hp, foe.elements), (None, ()))

    def test_losing_health_means_a_fight(self):
        """敌人在镜头外面打人：看不到血条，也看不到预警，但血在掉。"""
        reader = hud.BattleHud()
        frame = lambda hp: world(68).team(2, hp=(100, hp, 100)).img
        for k, (hp, want) in enumerate(((90, False), (90, False), (82, False), (82, True), (82, True))):       # 单独跳一次不算数
            reading = reader.read(frame(hp), 10 + k * .3)
            with self.subTest(k=k):
                self.assertIs(reading.in_battle, want)
        self.assertIsNone(reading.foes)         # 不能说「没有敌人」

    def test_nobody_in_view_is_not_nobody_there(self):
        reader, plain = hud.BattleHud(), world(66).img
        self.assertEqual(reader.read(plain, 0.).foes, ())
        reader.read(world(66).enemy(820, 420).img, 1.)
        self.assertIsNone(reader.read(plain, 2.).foes)
        self.assertEqual(reader.read(plain, 6.).foes, ())

    def test_a_fight_does_not_end_when_a_bar_is_hidden_for_a_moment(self):
        reader, plain = hud.BattleHud(), world(66).img
        self.assertIs(reader.read(plain, 0.).in_battle, False)
        self.assertIs(reader.read(world(66).enemy(820, 420).img, 1.).in_battle, True)
        self.assertIsNone(reader.read(plain, 2.).in_battle)         # 被特效盖住、转到镜头外都会这样
        self.assertIsNone(reader.read(plain, 4.).in_battle)
        self.assertIs(reader.read(plain, 6.).in_battle, False)

    def test_a_flash_seen_by_the_fast_loop_tells_the_slow_loop(self):
        reader, plain = hud.BattleHud(), world(67).img
        self.assertIs(reader.read(plain, 0., fast=False).in_battle, False)
        self.assertIsNone(reader.read(world(67).flash("黄", 860, 380).img, .1, slow=False).in_battle)
        self.assertIs(reader.read(plain, .2, fast=False).in_battle, True)

    def test_the_two_loops_may_read_separately(self):
        reader = hud.BattleHud()
        frame = world(62, True).flash("红", 900, 400).img
        fast, slow = reader.read(frame, 1., slow=False), reader.read(frame, 1., fast=False)
        self.assertEqual([a.kind for a in fast.alerts], ["红"])
        self.assertIsNone(fast.skill)
        self.assertIsNone(slow.alerts)
        self.assertTrue(slow.skill)

    def test_a_controller_can_live_on_it(self):
        reader, brain = hud.BattleHud(), Controller([None, None, None])
        calm, red = world(63, True).boss(90).img, world(63, True).boss(90).flash("红", 900, 420).img
        for k in range(12):
            intent = brain.step(reader.read(calm, k * .1))
        self.assertEqual(intent.action, "ultimate")
        seen = [brain.react(reader.read(red, 1.2 + k * .06, slow=False)) for k in range(12)]
        self.assertEqual({intent.action for intent in seen if intent}, {"dodge"})       # 红的只能躲

    def test_elements_are_not_read_every_frame(self):
        """圆标在一场里不会变，读到了就记着，隔几秒确认一次。"""
        reader, first, second = hud.BattleHud(), world(64, True).boss(90, elements=(7,)).img, world(64, True).boss(89, elements=(1,)).img
        hidden = world(64, True).boss(88, elements=()).img
        seen = [reader.read(first if t < 1 else second if t < 5 else hidden, t).foes[0].elements for t in np.arange(0, 19, .5)]
        self.assertEqual(seen[:7], [(7,)] * 7)          # 三秒内不重看，所以这时还看不出变了
        self.assertEqual(seen[7:32], [(1,)] * 25)       # 后来被特效盖住，用记着的
        self.assertEqual(seen[-1], ())

    def test_a_new_boss_is_looked_at_again(self):
        """上一个倒了，紧接着来了另一个：血一下子满了，或者中间血条没了。"""
        first, second = world(64, True).boss(8, elements=(7,)).img, world(64, True).boss(100, elements=(1,)).img
        reader = hud.BattleHud()
        reader.read(first, 0.)
        reader.read(second, 1.)
        self.assertEqual(reader.read(second, 1.2).foes[0].elements, (1,))
        reader = hud.BattleHud()
        reader.read(world(64, True).boss(95, elements=(7,)).img, 0.)
        reader.read(world(64).enemy(820, 420).img, 1.)
        self.assertNotEqual(reader.read(second, 1.5).foes[0].elements, (7,))
        self.assertEqual(reader.read(second, 1.7).foes[0].elements, (1,))

    def test_the_catch_line_is_remembered(self):
        """看见过卡片在哪，后来它被盖住了也还知道；换一个首领就忘掉。"""
        reader = hud.BattleHud()
        reader.read(world(65, True).boss(60, 40).img, 0.)
        reader.read(world(65, True).boss(22, 40, card=None).img, 1.)
        self.assertIs(reader.hud.value("can_catch"), True)
        reader.read(Screen(65).img, 2.)             # 放大招时界面会整个收起来一阵
        reader.read(world(65, True).boss(20, 40, card=None).img, 4.)
        self.assertIs(reader.hud.value("can_catch"), True)
        reader.read(world(65, True).boss(90, 40, card=None).img, 5.)
        self.assertIsNone(reader.hud.value("can_catch"))


class Marks(Case):
    def test_counts(self):
        for orbs, want in ((((6, False),), {6: 1}), (((6, False),) * 3, {6: 3}), (((6, True), (4, False), (4, False), (1, False), (8, False)), {6: 5, 4: 2, 1: 1, 8: 1}),
                           (((6, False),) * 4 + ((2, False), (2, False), (4, False), (8, False)), {6: 4, 2: 2, 4: 1, 8: 1}), (((8, True), (6, True), (4, False)), {8: 5, 6: 5, 4: 1}),
                           (((8, True), (6, False), (6, False), (4, False), (7, False)), {8: 5, 6: 2, 4: 1, 7: 1}), (((9, False), (2, False)), {9: 1, 2: 1}),
                           (((5, True), (3, False), (3, False)), {5: 5, 3: 2}), (((3, True), (5, False)), {3: 5, 5: 1})):
            for size in SIZES:
                with self.subTest(want=want, size=size):
                    self.sees(hud.look(Screen(70, 60).menu(True).team().skills().marks(*orbs).at(size))["marks"], want)

    def test_none_yet(self):
        self.sees(hud.look(world(71, True).img)["marks"], {})

    def test_a_red_flower_is_not_a_mark(self):
        for x, y, r in ((988, 961, 12), (975, 966, 9), (988, 970, 15)):
            screen = world(72, True)
            for k in range(4):
                a = k * math.pi / 2 + .6
                cv2.circle(screen.img, (round(x + r * math.sin(a)), round(y - r * math.cos(a))), round(r * .85), (105, 100, 232), -1, cv2.LINE_AA)
            with self.subTest(x=x, r=r):
                self.assertFalse(hud.look(screen.img).value("marks"))


class Words(Case):
    """假的识字：只有那几个亮字完整落在截的这一块里，才算认得出来。截歪了、截小了都会失败。"""

    @staticmethod
    def ink(image):
        """亮字有多宽多高；碰到边就是没截全，返回 None。"""
        light = image.min(axis=2) > 225
        rows, cols = np.nonzero(light.any(axis=1))[0], np.nonzero(light.any(axis=0))[0]
        if not rows.size or rows[0] < 3 or cols[0] < 3 or rows[-1] > len(light) - 4 or cols[-1] > light.shape[1] - 4:
            return None
        return (cols[-1] - cols[0] + 1) / (rows[-1] - rows[0] + 1)

    def read(self, screen, answer):
        frame, reader = screen.img, hud.BattleHud()
        reader.read(frame, 1.)
        return reader.words(frame, 1., answer)

    def test_boss_level_and_name(self):
        """等级在血条左边，名字在圆标右边。"""
        answer = lambda image: "" if self.ink(image) is None else {200: "▲Lv.84", 520: "环影猴"}.get(image.shape[1], "")
        for elements in ((7,), (5, 3)):
            got = self.read(Screen(80, 20).menu(True).team(2).skills().boss(elements=elements), answer)
            with self.subTest(elements=elements):
                self.sees(got["boss_level"], 84)
                self.sees(got["boss_name"], "环影猴")

    def test_seconds_left(self):
        """星鸣技和奇波技各看各的按钮：一个剩一位数，一个剩两位数。"""
        got = self.read(Screen(80, 20).menu(True).team(2).skills(e=1., e_text="7", q=.5, q_left=1.), lambda image: {True: "15", False: "7"}.get(self.ink(image) and self.ink(image) > 1, ""))
        self.sees(got["skill_s"], 7)
        self.sees(got["kibo_s"], 15)
        ready = self.read(Screen(80, 20).menu(True).team(2).skills(), lambda image: "15")
        self.blind(ready["skill_s"])
        self.blind(ready["kibo_s"])

    def test_the_level_beside_an_overhead_bar(self):
        """头顶血条右上方写着等级。只看排第一的那个，也就是锁定的，没有锁定就是最大的。"""
        for screen in (Screen(84, 20).menu(True).team(2).skills().enemy(500, 380, wide=150, elements=(2, 8)).enemy(1000, 400, wide=118, star=True),
                       Screen(84, 20).menu(True).team(2).skills().enemy(500, 380, wide=290, elements=(2, 8), stance=60, frame=True),
                       Screen(84, 20).menu(True).team(2).skills().enemy(400, 298, wide=528, elements=(2, 7), stance=100, frame=True)):
            asked = []
            got = self.read(screen, lambda image: asked.append(image) or "Lv.58" if not asked else "")
            self.sees(got["foe_level"], 58)
            self.assertGreater((asked[0].min(axis=2) > 200).mean(), .03, "没截到等级那几个字")
            self.assertIsNone(self.read(screen, lambda image: "风光")["foe_level"].value)

    def test_nonsense_is_not_a_number(self):
        for text in ("", "Lv.", "Lv.999", "||", "Lv.8 4 x"):
            got = self.read(world(81, True, e=.5).boss(), lambda image: text)
            with self.subTest(text=text):
                self.assertIn(got["boss_level"].value, (None, 84))
                self.blind(got["skill_s"])

    def test_nothing_is_read_where_there_is_nothing(self):
        asked = []
        got = self.read(world(82), lambda image: asked.append(image.shape) or "")
        self.assertLessEqual(len(asked), 1)         # 没有首领、没有冷却，只看屏幕中间的提示
        self.blind(got["boss_level"])
        self.assertEqual(hud.words(None, str, hud.look(None)), dict.fromkeys(hud.WORDS, hud.BLIND))

    def test_words_still_work_between_two_fast_looks(self):
        """快慢两个循环交替时，最近一次可能只看了预警；识字要用最近一次看全的。"""
        reader, frame = hud.BattleHud(), world(85, True, e=.5).boss().img
        self.assertTrue(reader.words_due(0.))
        reader.read(frame, 1., fast=False)
        reader.read(frame, 1.05, slow=False)
        self.sees(reader.words(frame, 1.1, lambda image: "Lv.84")["boss_level"], 84)
        self.assertFalse(reader.words_due(1.5))     # 识字慢，隔一阵才再认一次
        self.assertTrue(reader.words_due(3.))

    def test_prompts(self):
        """词照游戏文字表里的原话。说「不能」的话不能当成「能」。"""
        screen = Screen(83, 20).menu(True).team(2).skills().word("LEVEL", 960, 300, 1.2)
        for text, want in (("升级成功", ("升级",)), ("角色等级提升至 40", ("升级",)), ("F 进行合击", ("可合击",)), ("进行反制", ("可反制",)),
                           ("该奇波不可星结", ("不能捕捉",)), ("当前没有可星结的奇波", ("不能捕捉",)), ("奇波血量过高，无法星结", ("不能捕捉",)),
                           ("战斗中无法升级角色", ()), ("今天天气不错", ()), ("STARLINK", ())):
            with self.subTest(text=text):
                self.assertEqual(self.read(screen, lambda image: text if self.ink(image) else "")["prompts"].value, want)


class Shadow(Case):
    def test_it_joins_the_shadow_run(self):
        watcher = hud.shadow_watcher(SimpleNamespace(observation=lambda t: None))
        self.assertEqual(watcher.name, "战斗界面")
        self.assertTrue(watcher.wants_frame)
        self.assertIsNone(watcher.watch({"t": 0., "type": "tick"}, None))
        self.assertIsNone(watcher.watch({"t": 1., "frame": 1}, world(90).at(SMALL)))            # 平时不写，免得一趟几千行
        row = watcher.watch({"t": 2., "frame": 2}, world(91, True).boss(72, 84).at(SMALL))
        self.assertTrue(row["in_battle"])
        self.assertAlmostEqual(row["foes"][0]["hp"], 72, delta=3)
        json.dumps(row, ensure_ascii=False)
        self.assertIsNone(watcher.watch({"t": 2.5, "frame": 3}, world(92).at(SMALL)))
        text = watcher.summary()
        self.assertIn("看了 3 张", text)
        self.assertIn("战斗 1 张（其中首领血条 1 张）", text)

    def test_warnings_are_counted_by_whether_an_enemy_is_in_sight(self):
        """闪光自己也算「在战斗」的证据，拿在不在战斗来判断它认没认错，等于自己给自己作证。"""
        watcher = hud.shadow_watcher(None)
        watcher.watch({"t": 1.}, world(91, True).boss(72, 84).flash("红", 500, 420).at(SMALL))
        row = watcher.watch({"t": 20.}, world(93).flash("黄", 860, 420).at(SMALL))
        self.assertEqual(row["alerts"], ["黄"])
        self.assertIsNone(row["foes"])          # 小图上说不准有没有敌人，不能记成「没有」
        self.assertIn("预警 2 张：1 张同时看得到敌人，1 张看不到", watcher.summary())


class Tool(Case):
    """看图工具：核对规则和画框。"""

    def test_right_wrong_or_not_read(self):
        yes, unsure, blind = hud.Seen(62., .9), hud.Seen(62., .4), hud.Seen()
        self.assertEqual([tool.compare("hp2", want, item) for want, item in ((61.8, yes), (40, yes), (61.8, unsure), (61.8, blind))],
                         ["读对", "读错", "没读", "没读"])
        self.assertEqual([tool.compare("skill", None, item) for item in (hud.Seen(True, .9), unsure, blind)], ["读错", "不该读", "不该读"])      # 单独数，不算读对
        self.assertEqual(tool.compare("marks", {"6": 2}, hud.Seen({6: 2}, .8)), "读对")

    def test_small_pictures_get_more_slack(self):
        """640×360 上队员血条一个像素就是 3.4，大图不该放这么宽。"""
        self.assertEqual([tool.compare("hp", 31, hud.Seen(27.8, .9), small) for small in (False, True)], ["读错", "读对"])

    def test_down_is_not_almost_down(self):
        self.assertEqual(tool.compare("hp2", 0, hud.Seen(1., .9)), "读错")
        self.assertEqual(tool.compare("hp2", 1, hud.Seen(0., .9)), "读错")
        self.assertEqual(tool.compare("hp2", 0, hud.Seen(0., .9)), "读对")

    def results(self, expect, seen, words=None):
        return [(name, result) for name, result, *_ in tool.check({"expect": expect}, seen, words)]

    def test_enemies_on_a_small_picture_may_stay_unknown(self):
        small, busy = hud.look(world(95).at(SMALL)), hud.look(world(95).enemy(820, 420).img)
        self.assertEqual(self.results({"foes": None}, small), [("头顶血条", "不该读")])
        self.assertEqual(self.results({"foes": None}, busy), [("头顶血条", "读错")])
        self.assertEqual(self.results({"foes": []}, small), [("头顶血条", "没读")])

    def test_saying_nobody_is_there_is_wrong_not_unread(self):
        """「看不了」是没读，「看了，没有」而其实有，是读错。"""
        blank = dict.fromkeys(hud.ITEMS, hud.BLIND)
        for foes, flashes, result in ((None, None, "没读"), ((), (), "读错")):
            seen = hud.Hud(0., blank, foes, flashes)
            with self.subTest(foes=foes):
                self.assertEqual(self.results({"foes": [{}]}, seen), [("头顶血条", result)])
                self.assertEqual(self.results({"boss": {}}, seen), [("首领血条", result)])
                self.assertEqual(self.results({"flashes": ["黄"]}, seen), [("预警", result)])

    def test_a_missed_enemy_counts_for_every_value(self):
        seen = hud.look(world(95).enemy(820, 420, hp=40).img)
        got = self.results({"foes": [{"hp": 40, "elements": [3]}, {"hp": 80, "elements": [2]}]}, seen)
        self.assertEqual(got, [("头顶血条", "没读"), ("敌人血量", "没读"), ("敌人属性", "没读"), ("敌人血量", "没读"), ("敌人属性", "没读")])

    def test_warnings_in_any_order(self):
        flash = lambda *colours: hud.Hud(0., dict.fromkeys(hud.ITEMS, hud.BLIND), None, tuple(hud.Flash(c, 900., 400., .9) for c in colours))
        for want, seen, result in ((["黄", "红"], flash("红", "黄"), "读对"), (["黄", "红"], flash("黄"), "没读"), (["黄"], flash("红"), "读错"), (["黄"], flash(None), "没读"),
                                   ([], flash(), "读对"), ([], flash("红"), "读错"), (None, flash(), "不该读"), (None, flash("红"), "读错"), (["黄"], flash(), "读错")):
            with self.subTest(want=want, seen=seen.flashes):
                self.assertEqual(self.results({"flashes": want}, seen), [("预警", result)])

    def test_unknown_names_are_shown_not_dropped(self):
        self.assertEqual(self.results({"swap": True}, hud.look(None))[0][1], "没读")

    def test_labels_say_what_was_left_out(self):
        """一张都没比、漏了几项，都不能说「没有读错或漏读的」。"""
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            cv2.imwrite(str(home / "a.png"), world(95, True).boss(72, 84).img)
            (home / "empty.png").write_bytes(b"")
            rows = [{"file": str(home / "a.png"), "expect": {"in_battle": True, "boss": {"hp": 72}}}, {"file": str(home / "没有.png"), "expect": {"in_battle": True}},
                    {"file": str(home / "empty.png"), "expect": {"in_battle": True}},
                    {"file": str(home / "a.png"), "paste": [{"file": str(home / "a.png"), "part": [3, 3], "at": [0, 0]}], "expect": {"in_battle": True}}]
            for pick, extra, want, no in ((rows[:1], {}, "没有读错或漏读的", "跳过"), (rows, {}, "3 张没比成", "没有读错"), (rows[1:3], {}, "一张都没比", "没有读错"),
                                          (rows[:1], {"boss_level": 84}, "1 项要识字，没比", "没有读错")):
                (home / "labels.json").write_text(json.dumps([{**row, "expect": row["expect"] | extra} for row in pick]), encoding="utf-8")
                with self.subTest(want=want), contextlib.redirect_stdout(io.StringIO()) as said:
                    tool.run_labels(home / "labels.json", None)
                self.assertIn(want, said.getvalue())
                self.assertNotIn(no, said.getvalue())

    def test_report_and_boxes(self):
        frame = world(96, True, e=.35, dodge=1).boss(72, 84).enemy(820, 420).marks((6, False)).flash("黄", 500, 600).img
        before, seen = frame.copy(), hud.look(frame)
        text = tool.report(seen)
        for label in hud.ITEMS.values():
            self.assertIn(label, text)
        self.assertIn("首领（锁定） 在", text)
        self.assertIn("小怪 在", text)
        self.assertIn("黄光", text)
        self.assertRegex(text, r"星鸣技冷却还剩几成：3\.\d")           # 三成半，不是 0.35 成
        drawn = tool.draw(frame, seen)
        self.assertEqual(drawn.shape, frame.shape)
        self.assertGreater((drawn != frame).any(axis=2).mean(), .002)
        self.assertTrue(np.array_equal(frame, before))
        self.assertEqual(tool.draw(np.zeros((300, 900, 3), np.uint8), seen).shape, (300, 900, 3))       # 不是 16:9 的原样还回来
        self.assertIn("敌人：没有", tool.report(hud.look(world(96).img)))

    def test_same_name_different_folder(self):
        """每趟记录里的图都叫 000120.jpg，画框图不能互相盖掉。"""
        self.assertNotEqual(tool.output(Path("a/frames/000120.jpg")), tool.output(Path("b/frames/000120.jpg")))
        self.assertEqual(tool.output(Path("a/frames/000120.jpg")), tool.output(Path("a/frames/000120.jpg")))


class SpoilsTests(unittest.TestCase):
    """左边那一列掉落。画面是照真的样子画的：半透明的深底、淡蓝的圆头、一枚斜着的银币。"""

    @staticmethod
    def paint(*rows, wide=1920, back=(70, 90, 60), seed=1):
        """rows：(第几行, 画什么)，画什么是 尤尼、轮盘（亮的圆圈、中间是深的）、晶核（紫的）、滑进来（银币还在右边）。"""
        rnd = np.random.default_rng(seed)
        img = np.clip(np.full((1080, 1920, 3), back, np.int16) + rnd.integers(-25, 26, (1080, 1920, 3)), 0, 255).astype(np.uint8)
        for y, what in rows:
            img[y - 17:y + 18, 30:240] = img[y - 17:y + 18, 30:240] // 4 + 14
            cv2.ellipse(img, (46, y + 6), (15, 11), 0, 0, 360, (190, 130, 90), -1, cv2.LINE_AA)
            x = 75 if what == "滑进来" else 49
            tint = {"晶核": (190, 60, 200), "轮盘": (220, 225, 190)}.get(what, (205, 208, 206))
            cv2.ellipse(img, (x, y), (14, 11), -22, 0, 360, tint, -1, cv2.LINE_AA)
            if what == "轮盘":
                cv2.circle(img, (x, y), 7, (70, 60, 30), -1, cv2.LINE_AA)
            else:
                spot = img[y - 9:y + 10, x - 11:x + 12].astype(np.int16)
                img[y - 9:y + 10, x - 11:x + 12] = np.clip(spot + rnd.integers(-30, 31, spot.shape[:2])[..., None], 0, 255)
        return cv2.resize(img, (wide, wide * 9 // 16), interpolation=cv2.INTER_AREA)

    def test_reads_where_the_coins_are(self):
        for rows, want in (((), []), (((664, "尤尼"),), [664]), (((664, "轮盘"), (705, "尤尼")), [705]), (((664, "晶核"), (705, "尤尼"), (746, "晶核"), (787, "尤尼")), [705, 787]), (((664, "尤尼"), (705, "尤尼")), [664, 705]),
                           (((664, "滑进来"),), [])):
            for wide in (1280, 1920, 2560):
                for back in ((70, 90, 60), (20, 25, 15), (190, 150, 210)):
                    with self.subTest(rows=rows, wide=wide, back=back):
                        got = hud.spoils(self.paint(*rows, wide=wide, back=back))
                        self.assertEqual(len(want), len(got), got)
                        self.assertTrue(all(abs(a - b) <= 4 for a, b in zip(want, got)), got)

    def test_a_picture_it_cannot_use(self):
        self.assertIsNone(hud.spoils(np.zeros((400, 500, 3), np.uint8)))
        self.assertIs(hud.BattleHud.spoils, hud.spoils)


if __name__ == "__main__":
    unittest.main()
