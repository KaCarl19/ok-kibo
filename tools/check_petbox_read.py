"""给奇波小屋的画面，打印每格和右侧读到什么，并拼一张对照图给人看。只读图片，不碰游戏和软件。

    .venv/Scripts/python.exe -X utf8 tools/check_petbox_read.py 图.png [更多图]      打印读数，对照图存到 user_data/petbox_read/对照/
    加 --out 目录：对照图换个地方存
    .venv/Scripts/python.exe -X utf8 tools/check_petbox_read.py --roll 图1 图2 …     同一张筛完的单子往下翻的几屏：各翻了多少，接起来是哪几只，到没到底
    .venv/Scripts/python.exe -X utf8 tools/check_petbox_read.py --labels             按标注逐格核对，出「对、错、没读」的表
    .venv/Scripts/python.exe -X utf8 tools/check_petbox_read.py --drill 8            用本机小图画 8 间假小屋来考它，不用识字引擎；加 --seed 数字 换一批

标注在 user_data/petbox_read/labels.json，只留本机：[{"file": 图, "box": 1, "slots": {"1": {"species": 编号, "grade": 7, …}},
"detail": {"slot": 1, "level": 60, …}}]。没写在 slots 里的格子应该是空的。值写 null 表示「不该读出来」。
对照图里有小屋里的东西，只留本机，不要外传。
"""
from __future__ import annotations

import os

if __name__ == "__main__":      # 要赶在 numpy 载入之前，不然它会开满所有核
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(name, "1")

import argparse
import json
import math
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.kibo.petbox import data, read, store  # noqa: E402

HOME = ROOT / "user_data" / "petbox_read"
NAMES = {"species": "物种", "grade": "评级", "score": "总评", "aptitude": "资质", "locked": "锁", "tag": "标记", "special": "特殊类型", "nickname": "昵称",
         "level": "等级", "cap": "等级上限", "potentials": "潜能", "factors": "因子", "trained": "养过", "elements": "属性", "role": "定位", "trait": "特性",
         "friend": "好感等级", "stats": "六维数值", "skill": "主技能", "skill_levels": "技能等级", "body": "体型", "height": "身高", "race": "种类",
         "stage": "成长期", "labour": "工种评分", "taken": "有没有主", "box": "第几间", "slot": "点开第几格"}


# ---------------------------------------------------------------- 画一间假的小屋

class Words:
    """假的字：每句话画成一小块彩色方格，read 再把它认回来。这样不用识字引擎，也能知道有没有看对地方。"""
    MARK, ONE, ZERO, CELL = (255, 0, 255), (0, 255, 255), (255, 255, 0), 4

    def __init__(self):
        self.said, self.calls = [], 0

    def put(self, canvas, text, x, y):
        """左边在 x、中线在 y。"""
        if text not in self.said:
            self.said.append(text)
        code, c, x, y = self.said.index(text), self.CELL, round(x), round(y) - self.CELL
        canvas[y:y + 2 * c, x:x + c] = self.MARK
        for bit in range(10):
            row, col = divmod(bit, 5)
            canvas[y + row * c:y + (row + 1) * c, x + (col + 1) * c:x + (col + 2) * c] = self.ONE if code >> bit & 1 else self.ZERO

    def read(self, part):
        self.calls += 1
        near = (np.abs(part.astype(int) - self.MARK).max(-1) < 60).astype(np.uint8)
        out = []
        for x, y, w, h, area in sorted(map(tuple, cv2.connectedComponentsWithStats(near)[2][1:])):
            size = h / 2
            at = [(y + (bit // 5 + .5) * size, x + (bit % 5 + 1.5) * size) for bit in range(10)]
            if area < 8 or at[-1][0] >= part.shape[0] or at[-1][1] + size / 4 >= part.shape[1]:
                continue
            code = sum((part[round(a), round(b)][0] < 128) << bit for bit, (a, b) in enumerate(at))
            out.append(self.said[code] if code < len(self.said) else "")
        return "".join(out)


def put(canvas, rgba, k, x, y, tint=None):
    """把一张小图放大 k 倍盖上去，中心在 (x, y)。"""
    ink = rgba.astype(np.float32)
    if tint is not None:
        ink[..., :3] *= tint
    ink[..., :3] *= ink[..., 3:] / 255
    h, w = rgba.shape[:2]
    x0, y0 = int(x - w * k / 2) - 2, int(y - h * k / 2) - 2
    size = int(w * k) + 5, int(h * k) + 5
    if not -size[1] < y0 < canvas.shape[0]:         # 翻到画面外面去了
        return
    n = 1 if k >= 1 else 3                          # 缩小的时候多取几个点再平均，不然边上全是锯齿
    at = np.float32([[k * n, 0, (x - x0 + .5) * n - .5 - k * n * (w - 1) / 2], [0, k * n, (y - y0 + .5) * n - .5 - k * n * (h - 1) / 2]])
    ink = cv2.resize(cv2.warpAffine(ink, at, (size[0] * n, size[1] * n), flags=cv2.INTER_LINEAR), size, interpolation=cv2.INTER_AREA)
    top, left = max(0, -y0), max(0, -x0)
    part = canvas[y0 + top:y0 + size[1], x0 + left:x0 + size[0]]
    ink = ink[top:top + part.shape[0], left:left + part.shape[1]]
    part[:] = (ink[..., :3] + part * (1 - ink[..., 3:] / 255)).round().clip(0, 255).astype(np.uint8)


def lock(canvas, icons, k, x, y):
    put(canvas, icons.sheets["bolt"][0], 64 / 60 * k, x, y)
    put(canvas, icons.sheets["bolt"][1], .75 * k, x - 1.2 * k, y - k, (.208, .749, 1.))


def backdrop(rng):
    """虚化的风景：大片的浅色，没有细节。"""
    rough = cv2.resize(rng.uniform(150, 235, (5, 8, 3)).astype(np.float32), (1920, 1080), interpolation=cv2.INTER_CUBIC)
    return rough.clip(0, 255).astype(np.uint8)


def paint(icons, pets, words, box=1, page=read.HOUSE, opened=0, detail=None, shift=0, title="奇波小屋", bar=None, called="", rng=None, chosen=("当前小屋",), off=0.):
    """画一张 1920×1080 的假小屋。pets：{格子: {"look": 第几种样子, "slab": 台子, "letter": 评级, "score": 总评, …}}；
    detail：右边那只，见 paint_detail。shift：整排格子横着挪开多少（正在换间）；bar：底下短横停在第几间，默认和编号一致；called：小屋的名字。
    page 是筛完的单子时，pets 按单子上的位置写，off 是往下翻了多少像素；chosen：筛选面板上选上了哪几样，像 read.chosen 说的那样。"""
    rng = rng or np.random.default_rng(1)
    canvas = backdrop(rng)
    release = page == read.RELEASE
    if page == read.SIFTED:
        paint_list(canvas, icons, words, pets, opened, shift, rng, off)
    words.put(canvas, title, 100, 48)
    if page == read.SIFTED:
        if detail:
            paint_detail(canvas, icons, words, detail)
        return canvas
    words.put(canvas, f"{box:02d}{called}", 130 if release else 112, 1024 if release else 1004)
    y, left, right = (941, 116, 966) if release else (962, 72, 1097)
    middle = left + ((bar or box) - .5) * (right - left) / read.BOXES
    canvas[y - 1:y + 2, round(middle) - 15:round(middle) + 16] = canvas[y - 1:y + 2, round(middle) - 15:round(middle) + 16] // 2
    if release:
        canvas[1000:1045, 1420:1800] = (112, 214, 241)
    cv2.circle(canvas, (495 if release else 530, 1023 if release else 1004), 20, (190, 232, 248) if page == read.FILTER else (240, 240, 240), -1)
    if page == read.FILTER:
        words.put(canvas, "筛选范围", 1276, 141)
        for name, x, y in read.OPTIONS:
            half = 115 if y == 187 else 50 if name in ("异色", "星彩") else 110 if name == "闪光" else 75
            cv2.rectangle(canvas, (x - half, y - 20 * (y != 912)), (x + half, y + 20), (75, 70, 70) if name in chosen else (242, 243, 242), -1)
    for n in range(read.COLS * read.ROWS):
        x, y = read._centre(n)
        x += shift
        pet = pets.get(n + 1)
        if pet is None:
            put(canvas, icons.sheets["tile"][0], .792, x, y + 33.5)
            continue
        paint_pet(canvas, icons, words, pet, x, y, n + 1 == opened, rng)
    if detail:
        paint_detail(canvas, icons, words, detail)
    return canvas


def list_end(count):
    """单子上有这么多只，最多能往下翻多少像素。照主号的两张真单子量的：68 只 1070，48 只 422。"""
    return max(0., read.LIST.tall * math.ceil(count / read.COLS) - 873.6)


def paint_list(canvas, icons, words, pets, opened, shift, rng, off=0.):
    """筛完的单子：一行六只紧挨着排，空位是暗一点的椭圆，左下角一个红叉。超过 30 只的，第 6 行露出个头。
    翻过的整张往上挪，停在半个像素上也是常事；上面到标题那么高就看不见了。"""
    edge, down = canvas[:37].copy(), math.floor(off)
    for n in range(max(read.COLS * read.ROWS, math.ceil(max(pets, default=0) / read.COLS) * read.COLS)):
        x, y = read._centre(n, read.LIST)
        y -= down
        if not -90 < y < 1150:
            continue
        if n + 1 in pets:
            paint_pet(canvas, icons, words, pets[n + 1], x + shift, y, n + 1 == opened, rng, read.LIST)
        elif 0 < y < 1000:
            left, top = round(x + shift) - 32, round(y + read.LIST.bare) - 20
            shade, part = np.zeros((41, 65), np.float32), canvas[top:top + 41, left:left + 65]
            cv2.ellipse(shade, (32, 20), (30, 18), 0, 0, 360, .08, -1)
            part[:] = (part * (1 - shade[..., None])).round().astype(np.uint8)
    if off > down:
        canvas[:] = cv2.warpAffine(canvas, np.float32([[1, 0, 0], [0, 1, down - off]]), (1920, 1080), borderMode=cv2.BORDER_REPLICATE)
    canvas[:37] = edge
    canvas[962:] = 200                              # 底下那一条盖在单子上面
    cv2.circle(canvas, (84, 1006), 19, (45, 45, 42), -1)
    cv2.drawMarker(canvas, (84, 1006), (90, 90, 215), cv2.MARKER_TILTED_CROSS, 12, 4)
    words.put(canvas, "奇波筛选中", 118, 1006)
    cv2.circle(canvas, (530, 1004), 20, (190, 232, 248), -1)


def paint_pet(canvas, icons, words, pet, x, y, opened, rng, lay=read.HOME):
    _, _, px, py, first = icons.looks[pet["look"]]
    art = np.repeat(np.repeat(icons.art[first + pet.get("frame", 0)], 2, 0), 2, 1)
    slab, size, unit = icons.sheets["base"][pet.get("slab", 2) - 1], lay.size, read.UNIT * lay.size
    if opened:                                      # 点开的那只，台子外面一圈白边
        solid = cv2.dilate((slab[..., 3] > 127).astype(np.uint8), np.ones((7, 7), np.uint8))
        put(canvas, np.dstack([np.full((*solid.shape, 3), 255, np.uint8), solid * 255]), read.SLAB / 2 * size, x, y + lay.stand)
    put(canvas, slab, read.SLAB / 2 * size, x, y + lay.stand)
    put(canvas, art, read.DOT / 2 * size, x + px * unit, y - (py - read.FLAT) * unit)
    tier = pet.get("crown", max(0, pet.get("slab", 2) - 1) if pet.get("slab", 2) > 2 else 0)
    if tier:
        put(canvas, icons.sheets["crown"][tier - 1], .8, x + lay.crown[0], y + lay.crown[1][pet.get("low", 0)])
    tag, bar = pet.get("tag"), lay.bar
    middle = y + lay.pill - (read.LIFT if tag else 0)
    cv2.rectangle(canvas, (round(x - 34 * bar), round(middle - 12 * bar)), (round(x + 48 * bar), round(middle + 12 * bar)), (75, 82, 78), -1)
    put(canvas, icons.sheets["badge"][pet.get("letter", 4) - 1], .46 * bar, x - 33 * bar + pet.get("nudge", 0), middle - (0 if lay is read.LIST else .15 if tag else .6))
    words.put(canvas, str(pet.get("score", 5000)), x - 8, middle)
    if tag:
        cv2.rectangle(canvas, (round(x) - 50, round(y + read.PILL) - 13), (round(x) + 50, round(y + read.PILL) + 13), (250, 236, 226), -1)
        words.put(canvas, tag, x - 20, y + read.PILL)
    if pet.get("locked"):
        lock(canvas, icons, .5 if lay is read.LIST else .54, x + lay.lock[0], y + lay.lock[1])
    if pet.get("dot"):
        cv2.circle(canvas, (round(x + 49), round(y - 34)), 8, (70, 70, 235), -1)
    if pet.get("new"):
        cv2.rectangle(canvas, (round(x + 25), round(y - 38)), (round(x + 66), round(y - 22)), (215, 205, 255), -1)
    for _ in range(pet.get("sparks", 0)):           # 闪光、星彩的亮点，随便落在哪
        cx, cy = round(x + rng.uniform(-45, 45)), round(y + rng.uniform(-45, 30))
        cv2.line(canvas, (cx - 7, cy), (cx + 7, cy), (190, 250, 255), 2)
        cv2.line(canvas, (cx, cy - 7), (cx, cy + 7), (190, 250, 255), 2)


def paint_detail(canvas, icons, words, d):
    """右边那只：tab、letter、score、name、level、crown、locked、marks（哪几个特殊标记）、elements、row（定位加特性）、stats、friend、factors…"""
    sheets, tab = icons.sheets, d.get("tab", "battle")
    for left, on in ((1242, tab == "battle"), (1531, tab == "basic")):
        canvas[614:660, left:left + 288] = 255 if on else 137
    cv2.rectangle(canvas, (1262, 112), (1440, 138), (200, 140, 160), -1)
    if d.get("letter"):
        put(canvas, sheets["strip"][d["letter"] - 1], .79, 1292.3, 124.3)
    words.put(canvas, str(d.get("score", 5000)), 1320, 125)
    for n, key in enumerate(d.get("marks", ())):
        put(canvas, sheets["mark"][key], .8, 1519 + 33 * n, 123)
    cv2.rectangle(canvas, (1262, 148), (1542, 182), (72, 76, 82), -1)
    if d.get("crown"):
        put(canvas, sheets["crown"][d["crown"] - 1], .8, 1283, 165)
    words.put(canvas, d.get("name", ""), 1306, 165)
    put(canvas, sheets["pen"][0], .7, 1394, 165)
    words.put(canvas, d.get("level", "10/100"), 1476, 165)
    if d.get("locked"):
        lock(canvas, icons, .82, 1565, 167)
    for x, key in zip((1264, 1309), d.get("elements", (1,))):
        cv2.circle(canvas, (x + 4, 207), 14, tuple(map(float, icons.elements[key - 1])), -1)
    words.put(canvas, d.get("row", ""), 1340, 207)
    for (x, y), letter, value in zip(read.STATS, d.get("stats", (5,) * 6), d.get("numbers", ("100",) * 6)):
        put(canvas, sheets["stat"][letter - 1], read.STAT, x + sheets["stat"].shape[2] / 2 * read.STAT, y)
        words.put(canvas, value, x + icons.widths[letter - 1] * read.STAT + 6, y + 4)
    words.put(canvas, str(d.get("friend", 1)), 1816, 539)
    if tab == "battle":
        words.put(canvas, d.get("skill", ""), 1346, 709)
        words.put(canvas, d.get("first", "Lv.1"), 1344, 736)
        words.put(canvas, d.get("rest", "Lv.1Lv.1Lv.1"), 1610, 744)
        for (x, y), row in zip(read.FACTORS, d.get("factors", ())):
            if row:
                name, rarity = row
                colour = {1: (187, 186, 184), 2: (187, 186, 184), 3: (255, 201, 153), 4: (242, 165, 196), 5: (58, 137, 183), 6: (255, 255, 239)}[rarity]
                cv2.rectangle(canvas, (x, y - 15), (x + 263, y + 15), colour, -1)
                words.put(canvas, name, x + 170, y)
    else:
        words.put(canvas, d.get("body", ""), 1290, 761)
        words.put(canvas, d.get("race", ""), 1290, 799)
        for n, (key, value) in enumerate(d.get("jobs", ())):
            put(canvas, sheets["job"][key], .48, 1696 - 110 * n, 706)
            words.put(canvas, str(value), 1716 - 110 * n, 706)


def drill(icons, facts, rounds, log=print, seed=7, blur=0.):
    """随便摆，画出来考它。每一种样子轮着上，动画的 8 帧、台子、王冠、字母、锁、红点、亮点都随机；每四间里有一间是放生模式，一间是筛完的单子。
    blur：画面糊掉多少，单子上的小图本来就糊一点。返回 {(项目, 结果): 几次}。"""
    rng, tally, wrong, blank, order = np.random.default_rng(seed), Counter(), [], [], []
    lows = {n: [facts.floor(facts.species(look[0]), g) for g in range(1, 10)] if facts.species(look[0]) else [] for n, look in enumerate(icons.looks)}
    for turn in range(rounds):
        words, pets, page = Words(), {}, (read.HOUSE, read.SIFTED, read.HOUSE, read.RELEASE)[turn % 4]
        for slot in range(1, 31):
            if rng.random() < .15 if page != read.SIFTED else slot > 27:        # 单子上一只挨一只，空位都在最后
                continue
            if not order:
                order = list(rng.permutation(len(icons.looks)))
            n, letter = int(order.pop()), int(rng.integers(1, 10))
            low = lows[n][letter - 1] if lows[n] and lows[n][8] else 600 * letter
            pets[slot] = {"look": n, "slab": int(rng.integers(1, 7)), "letter": letter, "score": low + 5 + 100 * (low == 0), "locked": bool(rng.random() < .5),
                          "low": int(rng.integers(2)), "dot": bool(rng.random() < .15), "new": bool(rng.random() < .15), "sparks": int(rng.integers(0, 4)),
                          "nudge": int(rng.integers(-4, 4)), "tag": "骑乘中" if page == read.RELEASE and rng.random() < .4 else None}
        opened = int(rng.choice(sorted(pets)))
        pets[opened]["frame"] = int(rng.integers(8))            # 点开的那只会动
        frame = paint(icons, pets, words, page=page, opened=0 if page == read.RELEASE else opened, rng=rng)
        if blur:
            frame = cv2.GaussianBlur(frame, (0, 0), blur)
        frame = (frame + rng.normal(0, 2, frame.shape)).round().clip(0, 255).astype(np.uint8)
        grid = read.read_grid(frame, words.read, facts, icons)
        for slot in grid.slots:
            pet = pets.get(slot.slot)
            want = {"taken": pet is not None}
            if pet:
                want |= {"species": icons.looks[pet["look"]][0], "grade": pet["letter"], "score": pet["score"], "aptitude": max(1, pet["slab"] - 1), "locked": pet["locked"]}
            for name, value in want.items():
                got = getattr(slot, name)
                result = "没读" if got.value is None or got.sure < store.SURE else "对" if got.value == value else "错"
                tally[name, result] += 1
                if result != "对":
                    (wrong if result == "错" else blank).append(f"  {result}  第 {turn} 间第 {slot.slot} 格 {NAMES[name]}：应该 {value}，读到 {got.value}（{got.sure:.2f}）{pet}")
        if not grid.slots:
            wrong.append(f"  错  第 {turn} 间没认出是小屋")
    log(table(tally))
    log("\n".join(wrong[:40]) if wrong else "有把握的没有一个错。")
    log("\n".join(blank[:40]))
    return tally


# ---------------------------------------------------------------- 给人看

def show(name, value, facts):
    if value is None:
        return "看不清"
    if name in ("species", "special", "nickname", "level", "grade", "aptitude", "factors", "locked", "trained"):
        return store.FIELDS[name].words(value, facts) or "（没起）"
    if name == "role":
        return facts.label("role", value)
    if name == "elements":
        return "、".join(facts.label("element", e) for e in value)
    if name == "potentials":
        return " ".join(store.GRADES[v - 1] for v in value)
    if name == "labour":
        return "、".join(f"{facts.label('labour', job)} {now}" for job, now in value)
    return "没有标记" if value == "" else str(value)


def words_of(slot, facts):
    """一格读到什么，一项一句。"""
    if not slot.taken.value:
        return ["空" if slot.taken.value is False else "看不清有没有主"]
    parts = []
    for name in ("species", "grade", "score", "aptitude", "locked", *(("tag",) if slot.tag.value is not None else ())):
        item = getattr(slot, name)
        parts.append(f"{NAMES[name]} {show(name, item.value, facts)}" + ("" if item.value is None or item.sure >= store.SURE else "（没把握）"))
    others = [f"{facts.species(sid).name if facts.species(sid) else sid} {share:.0%}" for sid, share in slot.kinds[1:]]
    return parts + ["正点开着"] * slot.picked + ([f"也像 {'、'.join(others)}"] if others else [])


def report(grid, detail, facts):
    if grid.page is None:
        return "  不是奇波小屋的画面"
    if grid.page == read.SIFTED:
        listed = grid.listed
        rows = [f"  筛完的单子，头一屏 {len(listed)} 只，{'放满了，后面多半还有' if len(listed) == len(grid.slots) else '全在这儿了'}" if listed is not None else "  筛完的单子，没看清"]
    else:
        rows = [f"  {grid.page}，第 {grid.box.value or '？'} 间，{'整间都看清了' if grid.whole else '没看全，不能交给清单'}"]
    rows += [f"  第 {slot.slot:2} 格  " + "，".join(words_of(slot, facts)) for slot in grid.slots if slot.taken.value is not False]
    rows.append(f"  空的：{'、'.join(str(s.slot) for s in grid.slots if s.taken.value is False) or '没有'}")
    if detail.tab:
        where = f"第 {detail.slot} 格" if detail.slot else "不在这一间，或者还没换过来"
        rows.append(f"  右边：{where}，{'战斗信息' if detail.tab == 'battle' else '基础信息'}")
        rows += [f"    {NAMES[name]}：{show(name, item.value, facts)}（{item.sure:.2f}）" for name, item in detail.items.items() if name in NAMES]
    return "\n".join(rows)


def sheet(image, grid, detail, facts, icons):
    """对照图：每格左边是画面，右边是认出来的那张小图，下面写读数。"""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 15)
    except OSError:
        font = ImageFont.load_default()
    view, wide, tall = read._view(image), 310, 268
    out = np.full((tall * read.ROWS + 420, wide * read.COLS, 3), 38, np.uint8)
    texts = []
    for slot in grid.slots:
        row, col = divmod(slot.slot - 1, read.COLS)
        x, y = (round(v) for v in read._centre(slot.slot - 1, read.LIST if grid.page == read.SIFTED else read.HOME))
        left, top = col * wide, row * tall
        part = view[max(0, y - 75):y + 92, x - 72:x + 72]
        out[top + 4 + 167 - part.shape[0]:top + 171, left + 4:left + 4 + part.shape[1]] = part
        if slot.kinds:
            look = next(look for look in icons.looks if look[0] == slot.kinds[0][0] and bool(look[1]) == bool(slot.dyed.value))
            put(out, np.repeat(np.repeat(icons.art[look[4]], 2, 0), 2, 1), 1.45, left + 230, top + 88)
        parts = words_of(slot, facts)
        colour = (255, 210, 90) if any("没把握" in p or "看不清" in p for p in parts) else (255, 255, 255)
        row = col = 0
        for part in parts:                          # 两句一行，长的自己占一行
            long = font.getlength(part) > 145
            row, col = (row + 1, 0) if long and col else (row, col)
            texts.append(((left + 6 + 150 * col, top + 174 + row * 18), part, colour))
            row, col = (row + 1, 0) if long or col else (row, 1)
    base = tall * read.ROWS
    if detail.tab:
        part = cv2.resize(view[90:950, 1140:1900], None, fx=.47, fy=.47, interpolation=cv2.INTER_AREA)
        out[base + 8:base + 8 + part.shape[0], 8:8 + part.shape[1]] = part
        rows = [r.strip() for r in report(grid, detail, facts).splitlines() if r.startswith("    ")]
        texts += [((390 + 560 * (n // 18), base + 10 + 22 * (n % 18)), r[:60], (255, 255, 255)) for n, r in enumerate(rows)]
    picture = Image.fromarray(out[..., ::-1])
    pen = ImageDraw.Draw(picture)
    for at, text, colour in texts:
        pen.text(at, text, font=font, fill=colour)
    return np.array(picture)[..., ::-1]


# ---------------------------------------------------------------- 按标注核对

def table(tally):
    names = dict.fromkeys(name for name, _ in tally)
    rows = [f"  {'项目':<8}\t对\t错\t没读"]
    rows += [f"  {NAMES.get(name, name):<8}\t" + "\t".join(str(tally[name, r]) for r in ("对", "错", "没读")) for name in names]
    return "\n".join(rows)


def compare(row, grid, detail):
    """一张图的标注 → [(项目, 对/错/没读, 哪里, 应该, 读到)]。"""
    out = []

    def one(name, where, want, item):
        got = item.value if item.value is not None and item.sure >= store.SURE else None
        got = list(got) if isinstance(got, tuple) else got
        out.append((name, "对" if json.dumps(got) == json.dumps(want) else "没读" if got is None else "错", where, want, got))
    one("box", "左下角", row["box"], grid.box)
    for slot in grid.slots:
        want = row["slots"].get(str(slot.slot))
        one("taken", f"第 {slot.slot} 格", want is not None, slot.taken)
        for name, value in (want or {}).items():
            one(name, f"第 {slot.slot} 格", value, getattr(slot, name))
    for name, value in row.get("detail", {}).items():
        one(name, "右边", value, read.Seen(detail.slot, 1.) if name == "slot" else detail[name])
    return out


def run_labels(path, ocr, facts, icons):
    totals, wrong = defaultdict(Counter), []
    for row in json.loads(path.read_text(encoding="utf-8")):
        image = load(row["file"])
        grid, detail = read.read_grid(image, ocr, facts, icons), read.read_detail(image, ocr, facts, icons)
        for name, result, where, want, got in compare(row, grid, detail):
            totals["左边格子" if where != "右边" else "右边详情"][name, result] += 1
            if result != "对":
                wrong.append(f"  {result}  {NAMES.get(name, name)}：应该 {want}，读到 {got}  ←  {Path(row['file']).name} {where}")
    for group, tally in totals.items():
        print(f"\n【{group}】\n{table(tally)}")
    print("\n" + ("\n".join(wrong) if wrong else "没有读错或漏读的。"))


def run_roll(paths, ocr, facts, icons):
    """同一张单子先后几屏，照作业那样一屏一屏接起来。"""
    rows, before, grid = (), None, read.Grid()
    for path in paths:
        now = load(path)
        by = 0. if before is None else read.moved(before, now)
        if by is None:
            print(f"{path.name}  和上一屏对不上，量不出翻了多少")
            return
        grid = read.read_grid(now, ocr, facts, icons, off=grid.off + by)
        if not grid.listed:
            print(f"{path.name}  往下翻了 {by:.1f}，没看清")
            return
        rows = read.joined(rows, grid.listed) if rows else grid.listed
        if rows is None:
            print(f"{path.name}  往下翻了 {by:.1f}，重着的几行和上一屏不一样")
            return
        end = len(grid.listed) < len(grid.slots) or read.at_bottom(now, grid)
        print(f"{path.name}  往下翻了 {by:.1f}，露出第 {grid.listed[0].slot} 到第 {grid.listed[-1].slot} 只，{'到底了' if end else '下面还有'}，空当{'空着' if read.clear_lane(now) else '里有东西'}")
        before = now
    print(f"一共 {len(rows)} 只：")
    print("\n".join(f"  第 {slot.slot:2} 只  " + "，".join(words_of(slot, facts)) for slot in rows))


def load(path):
    path = Path(path)
    image = cv2.imdecode(np.fromfile(path if path.is_absolute() else ROOT / path, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"打不开 {path}")
    return image


def main():
    parser = argparse.ArgumentParser(description="看奇波小屋的画面读到了什么")
    parser.add_argument("images", nargs="*", help="画面文件")
    parser.add_argument("--out", default=str(HOME / "对照"), help="对照图存到哪")
    parser.add_argument("--roll", nargs="+", type=Path, metavar="图", help="同一张筛完的单子往下翻的几屏，按先后写")
    parser.add_argument("--labels", nargs="?", const=str(HOME / "labels.json"), help="按标注核对")
    parser.add_argument("--drill", type=int, help="画这么多间假小屋来考它")
    parser.add_argument("--seed", type=int, default=7, help="假小屋换一批")
    parser.add_argument("--icons", help="图标包所在的文件夹，默认用本机的")
    args = parser.parse_args()
    try:
        import psutil
        psutil.Process().nice(psutil.IDLE_PRIORITY_CLASS if os.name == "nt" else 19)
    except Exception as error:
        print(f"没能降低优先级：{error}")
    cv2.setNumThreads(1)
    facts, icons = data.load(), read.load_icons(args.icons)
    if icons is None:
        print("本机没有图标包，先跑 tools/build_petbox_icons.py")
        return
    if args.drill:
        drill(icons, facts, args.drill, seed=args.seed)
        return
    if not args.labels and not args.images and not args.roll:
        parser.print_help()
        return
    from tools.check_battle_hud import reader
    ocr = reader()
    if args.labels:
        run_labels(Path(args.labels), ocr, facts, icons)
    if args.roll:
        run_roll([path.resolve() for path in args.roll], ocr, facts, icons)
    for path in args.images:
        image = load(Path(path).resolve())
        began = time.perf_counter()
        grid, detail = read.read_grid(image, ocr, facts, icons), read.read_detail(image, ocr, facts, icons)
        print(f"{Path(path).name}  用时 {time.perf_counter() - began:.1f} 秒\n{report(grid, detail, facts)}")
        if grid.page:
            out = Path(args.out) / f"{Path(path).stem}.jpg"
            out.parent.mkdir(parents=True, exist_ok=True)
            cv2.imencode(".jpg", sheet(image, grid, detail, facts, icons), [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tofile(out)
            print(f"  对照图：{out}")


if __name__ == "__main__":
    main()
