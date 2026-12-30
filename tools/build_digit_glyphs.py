"""给外服的三种读数画数字样板：坐骑速度、蛋离多远、特殊奇波离多远。产出 assets/servers/digits_<服>.npz。

    .venv/Scripts/python.exe -X utf8 tools/build_digit_glyphs.py               画，用装在 Windows 里的字体
    .venv/Scripts/python.exe -X utf8 tools/build_digit_glyphs.py --real 文件    拿外服真字体画的画面去考，只看不写。再加 --shuffle 3000 是随便挑着考
    .venv/Scripts/python.exe -X utf8 tools/build_digit_glyphs.py --only ja --shuffle 6000 --up 3 --like       日服：拿真字体、别的粗细、相近的字体各考一遍

只把十个数字画成小图存下来，不带字体。真字体只在本机（terrain 摸底时取的 fonts.pkl），不随包、不提交：繁中服只用来考，日服没有能代替的，样板就是照它画的。
考不过的那一种不写进文件，那里就一律读不出来。做法、来源、考的结果见 docs/spec/servers.md「三种数字样板」。
"""
from __future__ import annotations

import argparse
from functools import lru_cache
import io
from pathlib import Path
import pickle
import random
import sys
from typing import NamedTuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo import nest_gauge, screen_marker, server_digits, speed_gauge  # noqa: E402
from src.kibo.server_digits import MARK, NEST, SPEED  # noqa: E402
from src.kibo.servers import CN, JA, TW  # noqa: E402

FONTS = Path("C:/Windows/Fonts")
REAL = Path("Y:/ap-servers/_work/terrain/fonts.pkl")                # 真字体，只在做样板的那台电脑上


class Thin(NamedTuple):
    """描了一圈暗边的字：暗边往里占掉一点，看得见的笔画每边细这么多（1080p 的像素）。"""
    which: tuple | bytes
    much: float


# 服 → 哪一种 → (字体文件, 多粗)。粗细只有能调的字体才写。没写的种类就是没有样板
FROM = {
    TW: {SPEED: ("MiSans-Normal.ttf", None)},                       # 真的是 MiSans TC Regular
    # 日服的新丸ゴ Windows 里没有像的，照真字体画，写成 (哪个服, 哪个字体)。速度那行字描了暗边，细多少是拿国服的字对着实拍的字形量的
    JA: {SPEED: Thin(("jp", "b00"), .45), NEST: ("jp", "b00"), MARK: ("jp", "b00")},
}
SAME = {TW: (NEST, MARK)}                                           # 数字和国服一样的，用国服原来的
# 字多大（1080p 的像素）：拿国服的真字体和实拍的数字对出来的，外服当成一样大
SIZE, SMALL = {SPEED: 19.5, NEST: 17.7, MARK: 17.7}, 12.6            # 后面那个是蛋的米数后头小一号的 m
# 几分像才算、要比第二像的多几分；速度还有离纯色多近才算笔画：繁中的字细，720p 上照国服那么严会断成几截
# 日服的 3、6、8、9 挨得近，又没有真画面，另外再严一级：速度最多 1 个有颜色的像素没着落，蛋每一位都要有 .82 分像
MATCH = {(TW, SPEED): (.60, .10, .30),      # 中间那个 .07 时随便挑着考 6000 次读错 1 次（720p 上 1089 读成 1087）
         (JA, SPEED): (.70, .08, .30, 1), (JA, NEST): (.78, .02, .82), (JA, MARK): (.76, .06)}
FINE = 8


@lru_cache(maxsize=1)
def real():
    return pickle.loads(REAL.read_bytes())


def missing(which):
    """这台电脑上没有这个字体。"""
    which = which.which if isinstance(which, Thin) else which
    return not (isinstance(which, bytes) or (REAL if isinstance(which[1], str) else FONTS / which[0]).is_file())


@lru_cache(maxsize=64)
def font(which, px):
    """which 是 (文件, 多粗)、(哪个服, 哪个真字体)，或者字体的内容；外面可以再套一层 Thin。"""
    which = which.which if isinstance(which, Thin) else which
    if not isinstance(which, bytes) and isinstance(which[1], str):
        which = real()[which]
    if isinstance(which, bytes):
        return ImageFont.truetype(io.BytesIO(which), px)
    drawn = ImageFont.truetype(str(FONTS / which[0]), px)
    if which[1]:
        drawn.set_variation_by_axes([which[1]])
    return drawn


def ink(pieces, wide, high, k=1.):
    """画在 wide×high 的一块上，浓度 0–1。pieces 是 [(字, 字体, 多大, 笔位 x, 底线 y)]，都是 1080p 的像素，k 是画面高 / 1080。"""
    out = np.zeros((round(high * k), round(wide * k)), np.float32)
    for text, which, px, x, y in pieces:
        layer = Image.new("L", (out.shape[1] * FINE, out.shape[0] * FINE))
        ImageDraw.Draw(layer).text((x * k * FINE, y * k * FINE), text, 255, font(which, px * k * FINE), anchor="ls")
        layer = np.asarray(layer)
        if isinstance(which, Thin) and which.much:
            deep = cv2.distanceTransform((layer > 127).astype(np.uint8), cv2.DIST_L2, 5)
            layer = 255 * np.clip(deep - which.much * k * FINE + .5, 0, 1)
        out = np.maximum(out, cv2.resize(layer, out.shape[::-1], interpolation=cv2.INTER_AREA) / 255.)
    return out


def advances(which, px):
    drawn = font(which, 200)
    return [drawn.getlength(str(digit)) * px / 200 for digit in range(10)]


# ---- 画样板 ----
def draw(part, which, edge=speed_gauge._INK_MIN):
    """这一种读数的样板：{"glyphs", "ratios"}。ratios 按种类不同：速度是宽高比，蛋是各占多宽，标记是那张小图多宽。"""
    px = SIZE[part]
    if part == NEST:
        glyphs = [ink([(c, which, px if c != "m" else SMALL, 1., 16.4)], 13, 20) for c in "0123456789m"]
        return dict(glyphs=np.stack(glyphs), ratios=advances(which, px))
    glyphs, ratios = [], []
    for digit in "0123456789":
        shots = [ink([(digit, which, px, 6 + i / 4, 18 + j / 4)], 24, 24) for i in range(4) for j in range(4)]
        if part == SPEED:                   # 和读的时候一样：照笔画切下来，拉成 10×14，落在像素格的哪里都算上，取平均
            cut = []
            for shot in shots:
                x, y, w, h = cv2.boundingRect((shot >= edge).astype(np.uint8))
                cut.append((cv2.resize(shot[y:y + h, x:x + w], (10, 14), interpolation=cv2.INTER_AREA), w / h))
            glyphs.append(np.mean([one for one, _ in cut], 0)); ratios.append(np.mean([ratio for _, ratio in cut]))
        else:
            glyphs.append(ink([(digit, which, px, 1., 15.5)], 13, 18)); ratios.append(min(13, round(advances(which, px)[int(digit)] + 1)))
    return dict(glyphs=np.stack(glyphs), ratios=ratios)


def build(lang, sources=None, keep=(SPEED, NEST, MARK)):
    book = dict(same=np.array(SAME.get(lang, ()), "U8"))
    for part, which in (sources or FROM[lang]).items():
        if part in keep:
            made = draw(part, which, *MATCH[lang, part][2:3])
            book |= {f"{part}_glyphs": (made["glyphs"] * 255).round().astype(np.uint8), f"{part}_ratios": np.array(made["ratios"], np.float32),
                     f"{part}_match": np.array(MATCH[lang, part], np.float32)}
    return book


# ---- 考：把数字照游戏的样子画到画面上，让真的读数函数去读 ----
def back(high, tone, seed=0):
    """一张底色：一片纯色，seed 不是 0 的带起伏。"""
    frame = np.full((high, round(high * 16 / 9), 3), tone, np.uint8)
    if seed:
        rough = cv2.resize(np.random.default_rng(seed).normal(0, 1, (18, 32, 3)).astype(np.float32), frame.shape[1::-1], interpolation=cv2.INTER_CUBIC)
        frame = np.clip(frame + 16 * rough, 0, 255).astype(np.uint8)
    return frame


def put(frame, pieces, left, top, wide, high, colour):
    k = frame.shape[0] / 1080
    i, j = round(top * k), round(left * k)
    shot = ink([(text, which, px, x - j / k, y - i / k) for text, which, px, x, y in pieces], wide, high, k)[..., None]
    part = frame[i:i + shot.shape[0], j:j + shot.shape[1]]
    part[:] = (part * (1 - shot) + np.array(colour) * shot).round()


def ask(part, which, number, high=1080, bigger=1., dx=0., dy=0., tone=60, seed=0):
    """画一个数，读出来是几。which 是真字体。dx、dy 是挪多少像素，bigger 是大几倍。"""
    frame, px = back(high, tone, seed), SIZE[part] * bigger
    if part == SPEED:
        dark = frame[round(780 * high / 1080):round(811 * high / 1080), round(1080 * high / 1080):round(1200 * high / 1080)]
        dark[:] = dark * .6                 # 游戏在数字底下垫着一条半透明的黑
        put(frame, [(str(number), which, px, 1128 + dx, 802 + dy)], 1080, 770, 140, 50, speed_gauge.TEXT_BGR)
        return speed_gauge.read_speed(frame)
    x, y, steps = 800.3, 500.4, advances(which, px)
    if part == NEST:
        at, pieces = x + dx - sum(steps[int(c)] for c in str(number)) / 2, []
        for c in str(number):
            pieces.append((c, which, px, at, y + dy + 45.4)); at += steps[int(c)]
        put(frame, [*pieces, ("m", which, SMALL * bigger, at, y + dy + 45.4)], 740, 520, 120, 40, (255, 255, 255))
        return nest_gauge._metres(frame, x * high / 1080, y * high / 1080, high / 1080)
    left = 776 + 1 + dx + (11. * 2 - sum(steps[int(c)] for c in str(number))) / 2
    put(frame, [(str(number), which, px, left, 517 + 15.5 + dy)], 740, 500, 120, 40, (255, 255, 255))
    return screen_marker._metres(screen_marker._reference(frame), screen_marker.Seen(800, 500, 1., screen_marker.SIZES[0][3]))


NUMBERS = {SPEED: [0, 3, 8, *range(13, 1200, 29), 237, 311, 333, 338, 348, 383, 550, 804, 833, 838, 883, 888, 891, 935, 980, 1024],
           NEST: [*range(0, 200, 7), 3, 8, 13, 18, 33, 38, 66, 69, 83, 88, 96, 99, 133, 138, 183, 188],
           MARK: [*range(10, 100, 5), 13, 18, 33, 38, 66, 69, 83, 88, 96, 99]}


def exam(part, which, numbers=None, highs=(720, 1080, 1440), places=((0., 0.), (.4, .5)), sizes=(1., 1.03), looks=((60, 0), (110, 3))):
    """(读对几成, 读错的)。先 use_server 换好再叫。"""
    right, wrong, count = 0, [], 0
    for high in highs:
        for number in numbers or NUMBERS[part]:
            for dx, dy in places:
                for bigger in sizes:
                    for tone, seed in looks:
                        got = ask(part, which, number, high, bigger, dx, dy, tone, seed)
                        count += 1
                        right += got == number
                        if got not in (None, number):
                            wrong.append((number, got, high))
    return right / count, wrong


def shuffled(part, which, count, seed=7, up=1., sizes=(.97, 1.05)):
    """(读对几成, 读错的)。数、画面多大、位置、大小、底色都随便挑：整整齐齐那样考不出「图标偏一个像素」这类错。up 是上下最多挪几个像素。"""
    pick, right, wrong = random.Random(seed), 0, []
    low, high = {SPEED: (0, 1100), NEST: (0, 150), MARK: (10, 99)}[part]
    for _ in range(count):
        number = pick.randint(low, high)
        how = dict(high=pick.choice([720, 900, 1080, 1440]), bigger=pick.uniform(*sizes), dx=pick.uniform(-1, 1), dy=pick.uniform(-up, up), tone=pick.randint(20, 150), seed=pick.randint(0, 5))
        got = ask(part, which, number, **how)
        right += got == number
        if got not in (None, number):
            wrong.append((number, got, how["high"]))
    return right / count, wrong


# 相近的字体：万一真机上不是我们以为的那个字体、那么粗，也不许读错。Thin 是描了暗边的样子，(… , 0.) 是没描边
LIKE = [("jp", "a00"), Thin(("jp", "b00"), 0.), Thin(("jp", "b00"), .3), Thin(("jp", "b00"), .6), ("cn", "a00"), ("cn", "b00"), ("tw", "a00"),
        *((name, None) for name in ("arial.ttf", "arialbd.ttf", "meiryo.ttc", "meiryob.ttc", "BIZ-UDGothicR.ttc", "BIZ-UDGothicB.ttc", "YuGothM.ttc", "YuGothB.ttc", "UDDigiKyokashoN-B.ttc", "GOTHIC.TTF", "segoeuib.ttf")),
        ("NotoSansJP-VF.ttf", 500), ("NotoSansJP-VF.ttf", 700)]
GAUGES = {SPEED: speed_gauge, NEST: nest_gauge, MARK: screen_marker}


def main():
    ask_for = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask_for.add_argument("--real", type=Path, help="真字体，{(jp|tw, a00|b00): 内容}")
    ask_for.add_argument("--only", nargs="*", default=[TW, JA])
    ask_for.add_argument("--shuffle", type=int, default=0, help="和 --real 一起用：随便挑着考这么多次，不照固定的那几种")
    ask_for.add_argument("--up", type=float, default=1., help="和 --shuffle 一起用：上下最多挪几个像素")
    ask_for.add_argument("--like", action="store_true", help="和 --shuffle 一起用：照样板的字体考完，再拿相近的字体各考一遍")
    ask_for.add_argument("--part", nargs="*", default=[SPEED, NEST, MARK])
    args = ask_for.parse_args()
    if args.like:
        for lang in args.only:
            for part in args.part:
                GAUGES[part].use_server(lang)
                for which in [FROM[lang][part], *LIKE]:
                    if not missing(which):
                        share, wrong = shuffled(part, which, args.shuffle, up=args.up, sizes=(.95, 1.07))
                        print(lang, part, which, f"读对 {share:.1%}，读错 {len(wrong)}", wrong[:8], flush=True)
                GAUGES[part].use_server(CN)
        return
    if args.real:
        real = pickle.loads(args.real.read_bytes())
        for lang in args.only:
            for part, gauge in GAUGES.items():
                gauge.use_server(lang)
                which = FROM[JA][part] if lang == JA else real["tw", "a00" if part == SPEED else "b00"]
                share, wrong = shuffled(part, which, args.shuffle) if args.shuffle else exam(part, which)
                gauge.use_server(CN)
                print(lang, part, f"读对 {share:.1%}，读错 {len(wrong)}", wrong[:8], flush=True)
        return
    server_digits.FOLDER.mkdir(parents=True, exist_ok=True)
    for lang in args.only:
        np.savez_compressed(server_digits.FOLDER / f"digits_{lang}.npz", **build(lang))
        print("写好", lang)


if __name__ == "__main__":
    main()
