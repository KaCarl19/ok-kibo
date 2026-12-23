"""从跑图记录算「扫过的地方」：打印中文小结，每张地图存一张图。只读跑图记录，不碰游戏和软件界面。

    .venv/Scripts/python.exe -X utf8 tools/swept_report.py 20261222_103841        一趟（正在写的也行）
    .venv/Scripts/python.exe -X utf8 tools/swept_report.py --day 2026-12-22       一天，几趟合起来，顺便存好当天的结果
    加 --flat 70：按总体规划写的「水平 70 米、高差 100 米」再算一遍（人群密度中档 52，低档 35）
"""
import argparse
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.kibo import swept
from src.kibo.game_data import MAP_PX
from src.kibo.swept import CELL_M, MAYBE, MISSED, SURE, WORDS

LONG_PX = 1500
FONT = "C:/Windows/Fonts/msyh.ttc"


def compare(folder, region, rule):
    """和跑图时 coverage.py 写下的登记点对照。它只在每段结束时写一次，所以这里也只算到它最后写的那一刻。"""
    path = folder / "coverage.json"
    try:
        theirs = {row["id"]: row["status"] for row in json.loads(path.read_text(encoding="utf-8"))[region]["targets"]}
        until = path.stat().st_mtime - swept.started(folder.name).timestamp()
    except (OSError, ValueError, KeyError, TypeError):
        return ["没有 coverage.py 的登记点结果，不能对照。"]
    books = [book for (_, name), book in swept.rebuild_run(folder, rule, until).items() if name == region]
    if not books:
        return ["coverage.py 写结果之前这里还没有数，不能对照。"]
    mine = {}
    for book in books:
        for key, state in zip(book.spots.ids, book.seen.tolist()):
            mine[key] = max(mine.get(key, 0), state)
    keys = [k for k in theirs if k in mine]
    ours = lambda state: {k for k in keys if mine[k] == state}
    guess = {k for k in keys if theirs[k] in ("ESTIMATED", "CARRIED")}
    sure = {k for k in keys if theirs[k] == "SCANNED"}
    rest = {k for k in keys if theirs[k] == "UNSCANNED"}
    rows = [f"和 coverage.py 对照（算到它最后写的第 {until:.0f} 秒，{len(keys)} 个登记点）：它确认 {len(sure)}、估计 {len(guess)}、没扫到 {len(rest)}；"
            f"这里确认 {len(ours(SURE))}、可能 {len(ours(MAYBE))}、没扫到 {len(ours(MISSED))}。",
            f"  都确认 {len(sure & ours(SURE))}；只有它确认 {len(sure - ours(SURE))}；只有这里确认 {len(ours(SURE) - sure)}（其中它估计 {len(ours(SURE) & guess)}）；"
            f"它估计、这里没扫到 {len(guess & ours(MISSED))}；它没扫到、这里可能 {len(rest & ours(MAYBE))}。"]
    if len(keys) != len(theirs):
        rows.append(f"  {len(theirs) - len(keys)} 个登记点编号现在的点位表里没有，没算。")
    return rows


def _base(region, left, top, zoom, width, height):
    """软件自己缓存的底图；没有就用深色底。"""
    for factor in (2, 8):
        path = ROOT / "apmap/maps/cache" / f"{region}_z7_d{factor}.png"
        try:
            image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
        except OSError:
            image = None
        if image is not None:
            grow = factor * zoom
            shift = np.float32([[grow, 0, -left * zoom + (grow - 1) / 2], [0, grow, -top * zoom + (grow - 1) / 2]])
            return cv2.warpAffine(image, shift, (width, height), flags=cv2.INTER_AREA if grow < 1 else cv2.INTER_LINEAR)
    return np.full((height, width, 3), 28, np.uint8)


def picture(book, path, title):
    """底图、图层、还没扫到的登记点（红圈）和图例。"""
    cells, spots = book.cells, book.spots
    js, is_ = np.nonzero(cells.play)
    step = CELL_M / cells.scale
    left, top = is_.min() * step - 60, js.min() * step - 60
    right, bottom = min(MAP_PX, (is_.max() + 1) * step) + 60, min(MAP_PX, (js.max() + 1) * step) + 60
    zoom = LONG_PX / max(right - left, bottom - top)
    width, height = round((right - left) * zoom), round((bottom - top) * zoom)
    image = _base(book.region, left, top, zoom, width, height).astype(np.float32)
    layer = swept.render(book, ((left + right) / 2, (top + bottom) / 2, zoom), width, height).astype(np.float32)
    alpha = layer[..., 3:] / 255
    image = (image * (1 - alpha) + layer[..., 2::-1] * alpha).round().astype(np.uint8).copy()
    for i in np.nonzero(book.seen == MISSED)[0]:
        at = round((spots.x[i] - left) * zoom), round((spots.y[i] - top) * zoom)
        cv2.circle(image, at, 5, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.circle(image, at, 5, (80, 80, 255), 2, cv2.LINE_AA)
    sheet = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    try:
        font, small = ImageFont.truetype(FONT, 26), ImageFont.truetype(FONT, 20)
    except OSError:
        font = small = ImageFont.load_default()
    counts, page = swept.count(book), Image.new("RGB", (max(width, 900), height + 96), (24, 26, 32))
    page.paste(sheet, (0, 96))
    draw = ImageDraw.Draw(page)
    draw.text((14, 8), title, font=font, fill=(237, 237, 242))
    x = 14
    for state in (SURE, MAYBE, MISSED):
        tile = Image.fromarray(swept.swatch(state, 34, 22), "RGBA")
        back = Image.new("RGBA", tile.size, (70, 84, 78, 255))
        page.paste(Image.alpha_composite(back, tile).convert("RGB"), (x, 58))
        text = f"{WORDS[state]} {counts.points[state]}"
        draw.text((x + 42, 54), text, font=small, fill=(237, 237, 242))
        x += 60 + round(draw.textlength(text, font=small))
    draw.ellipse((x, 60, x + 18, 78), outline=(255, 80, 80), width=3)
    draw.text((x + 26, 54), "没扫到的登记点　数字是登记点个数", font=small, fill=(182, 194, 212))
    path.parent.mkdir(parents=True, exist_ok=True)
    page.save(path)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description="从跑图记录算扫过的地方，打印小结并存图。")
    parser.add_argument("runs_", nargs="*", metavar="哪一趟", help="user_data/runs 里的文件夹名")
    parser.add_argument("--day", help="哪个游戏日，例如 2026-12-22；北京时间凌晨 4 点换天")
    parser.add_argument("--map", choices=("xysg", "fls", "xll"), help="只看一张图")
    parser.add_argument("--flat", type=float, help="改用「水平不超过这么多米、高差不超过 100 米」的判据")
    parser.add_argument("--runs", default=swept.RUNS, help="跑图记录在哪")
    parser.add_argument("--store", default=swept.ROOT, help="当天的结果存在哪")
    parser.add_argument("--out", help="图存在哪，默认在当天结果旁边的 pictures 文件夹")
    args = parser.parse_args(argv)
    if bool(args.runs_) == bool(args.day):
        parser.error("要么给一趟或几趟的文件夹名，要么给 --day")
    out = Path(args.out) if args.out else Path(args.store) / "pictures"
    rule = swept.Rule(ball=math.inf, flat=args.flat, tall=100.) if args.flat else None
    mark = f"-flat{args.flat:.0f}" if args.flat else ""
    lines, pictures = [], []

    def tell(*rows):
        lines.extend(rows)
        print(*rows, sep="\n")

    def show(book, title, stem):
        rows = swept.report(book, title)
        pictures.append(picture(book, out / f"{stem}-{book.region}{mark}.png", title))
        tell(*rows, f"图：{pictures[-1]}")

    for name in args.runs_:
        folder = Path(name) if Path(name).is_dir() else Path(args.runs) / name
        books = swept.rebuild_run(folder, rule)
        if not books:
            tell(f"{folder.name}：这趟没有定位记录。")
        for (day, region), book in sorted(books.items()):
            if args.map in (None, region):
                show(book, f"{swept.place_text.MAPS[region]}　{folder.name}（算 {day} 的，记到第 {max(book.runs.values()):.0f} 秒）",
                     f"{folder.name}-{day}" if len(books) > 1 else folder.name)
                tell(*compare(folder, region, rule))
    if args.day:
        for region in (args.map,) if args.map else ("xysg", "fls"):
            if rule is None:
                book = swept.open_day(args.day, region, args.store, args.runs)
            else:                       # 换了判据的只看不存，免得盖掉平时用的
                book = swept.Book(region, args.day, rule=rule)
                for folder, _ in swept.runs_of(args.day, args.runs):
                    if (part := swept.rebuild_run(folder, rule).get((args.day, region))) is not None:
                        book.merge(part)
            if book.runs and (book.state >= MAYBE).any():
                show(book, f"{swept.place_text.MAPS[region]}　{args.day}（{len(book.runs)} 趟）", args.day)
            else:
                tell(f"{swept.place_text.MAPS[region]}　{args.day}：这天没有扫过。")
    return lines, pictures


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
