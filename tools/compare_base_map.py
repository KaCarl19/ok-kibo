"""换大地图底图之前的核对：两套底图对不对得齐、内容一不一样，换了以后定位和避障会不会变。

用法（只读底图、跑图记录和解包产物；不按键，不碰软件的地图缓存；结果写到 user_data/base_map，只留本机）：
    .venv/Scripts/python.exe -X utf8 tools/compare_base_map.py align             # 逐块配准、找不同、差异图、障碍和水面
    .venv/Scripts/python.exe -X utf8 tools/compare_base_map.py sample            # 从跑图记录里抽小地图
    .venv/Scripts/python.exe -X utf8 tools/compare_base_map.py locate --seconds 50   # 各定位一遍，到时间就停，再跑接着做
    .venv/Scripts/python.exe -X utf8 tools/compare_base_map.py replay 20261222_015718 # 按时间顺序放给跟踪器
    .venv/Scripts/python.exe -X utf8 tools/compare_base_map.py bigmap            # 传送时认大地图
    .venv/Scripts/python.exe -X utf8 tools/compare_base_map.py report            # 按地形汇总
新底图先用 tools/build_base_map.py 切好。约定见 docs/spec/base-map.md。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]
from bsm import capture, locator as loc, mapdata  # noqa: E402
from bsm.render import METERS_PER_PIXEL  # noqa: E402

RUNS, OUT = ROOT / "user_data" / "runs", ROOT / "user_data" / "base_map"
REGIONS = mapdata.TILE_REGIONS
SETS = ("现用", "原版")
HIT_PX = 40          # 约 10 米。日志坐标和画面不是同一刻：认对的 99% 在 20 像素以内，留一倍余量
FAR_PX = 100         # 差这么远就是认到别处去了
CELL_PX = 64         # 抽样时同一趟在这么大一格里只取一张
VIEW_PX = 197        # 小地图圆盘盖住的半径（113 × 1.74）
CAPS = {"原尺寸": None, "丢定位": None, "密帧": 30, "缩小": 60}   # 每图每类地形最多几张；前两种本来就少，全用
SETTINGS = Lock()     # 屏蔽读设置时别的线程不能插进来，否则会读到玩家的设置
TERRAINS = (("城区", .1), ("雪山", .3), ("水面", .4), ("森林", .5))   # 盖住的比例够了就算这一类，靠前的优先


# ---- 读底图 ----

def read_canvas(folder, first=".png", size=mapdata.SIZE):
    """一张图的瓦片拼成整幅。同一格 png 和 webp 都有时用 first 那种；缺块就停下。"""
    paths = sorted((p for p in Path(folder).iterdir() if p.suffix in (".png", ".webp")), key=lambda p: p.suffix == first)
    half, cells = size // 512, {tuple(map(int, p.stem.split("_"))): p for p in paths}   # 后写的盖住先写的
    if len(cells) != (2 * half)**2:
        raise SystemExit(f"{folder} 只有 {len(cells)} 块，应有 {(2 * half)**2} 块")
    canvas = np.empty((size, size, 3), np.uint8)
    for (x, y), path in cells.items():
        canvas[(y + half) * 256:(y + half + 1) * 256, (x + half) * 256:(x + half + 1) * 256] = mapdata.read_image(path)
    return canvas


def base(canvas):
    """整幅 → 定位器用的缩小图，缩法和 mapdata.build_maps 一样，只是不写缓存。"""
    data = mapdata.MapData.__new__(mapdata.MapData)
    data.display = {f: cv2.resize(canvas, None, fx=1 / f, fy=1 / f, interpolation=cv2.INTER_AREA) for f in mapdata.LEVELS}
    data.levels = {f: (image, np.full(image.shape[:2], 255, np.uint8), 0, 0) for f, image in data.display.items()}
    return data


def load_maps(folder, first):
    maps = {region: base(read_canvas(Path(folder) / region, first)) for region in REGIONS}
    village = mapdata.MapData.__new__(mapdata.MapData)   # 两边用同一张。绕开构造函数：缓存坏了它会去重建
    village.region, village.cache = "xll", mapdata.ROOT / "maps" / "cache"
    try:
        village._load_cache()
        maps["xll"] = village
    except OSError:
        print("夏露露村没有现成缓存，整图搜索时不带它")
    return maps


# ---- 对齐和找不同 ----

def blocks(old, new, step=256, window=512):
    """逐窗口配准，每行 [窗口中心 x, y, 右移, 下移, 同位相关]。纯色的云没有纹理，跳过。"""
    a, b = (cv2.cvtColor(v, cv2.COLOR_BGR2GRAY).astype(np.float32) for v in (old, new))
    hann, rows = cv2.createHanningWindow((window, window), cv2.CV_32F), []
    for top in range(0, a.shape[0] - window + 1, step):
        for left in range(0, a.shape[1] - window + 1, step):
            # 必须复制：边长是 512 这类数时，phaseCorrelate 会把窗函数直接乘进传入的数组；窗口又重叠，后面的位移全被拉向 0
            p, q = (v[top:top + window, left:left + window].copy() for v in (a, b))
            if p.std() >= 2 and q.std() >= 2:
                ncc = cv2.matchTemplate(p, q, cv2.TM_CCOEFF_NORMED)[0, 0]
                (dx, dy), _ = cv2.phaseCorrelate(p, q, hann)
                rows.append((left + window / 2, top + window / 2, dx, dy, ncc))
    return np.array(rows, float)


def fit(rows):
    """各窗口的位移拆成整体偏移、缩放和旋转，剩下的是局部错位（像素）。"""
    x, y, dx, dy = rows[:, :4].T
    x, y, one, zero = x - x.mean(), y - y.mean(), np.ones_like(x), np.zeros_like(x)
    lhs = np.vstack([np.column_stack([one, zero, x, -y]), np.column_stack([zero, one, y, x])])
    rhs = np.r_[dx, dy]
    best = np.linalg.lstsq(lhs, rhs, rcond=None)[0]
    left = np.hypot(*(rhs - lhs @ best).reshape(2, -1))
    return {"windows": len(rows), "dx": float(best[0]), "dy": float(best[1]), "scale": 1 + float(best[2]),
            "turn_deg": math.degrees(best[3]), "median": float(np.median(left)), "p95": float(np.percentile(left, 95)),
            "worst": float(left.max()), "ncc_min": float(rows[:, 4].min())}


def odd_cells(old, new, cell=64):
    """内容真的不一样的地方：颜色差一截，或纹理对不上。编码留下的噪点先糊掉。返回 [(左, 上, 宽, 高)]。"""
    a, b = (cv2.GaussianBlur(cv2.resize(v, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA), (0, 0), 1.5)
            .astype(np.float32) for v in (old, new))
    side = old.shape[0] // cell

    def mean(image):
        return cv2.resize(image, (side, side), interpolation=cv2.INTER_AREA)
    changed = np.abs(mean(a) - mean(b)).max(axis=2) > 8
    a, b = (cv2.cvtColor(v, cv2.COLOR_BGR2GRAY) for v in (a, b))
    ma, mb = mean(a), mean(b)
    va, vb, ab = mean(a * a) - ma * ma, mean(b * b) - mb * mb, mean(a * b) - ma * mb
    changed |= (np.maximum(va, vb) > 16) & (ab < .8 * np.sqrt(np.maximum(va * vb, 1e-6)))
    _, _, stats, _ = cv2.connectedComponentsWithStats(changed.astype(np.uint8))
    return [tuple(int(v) * cell for v in row[:4]) for row in stats[1:]]


def picture(old, new, path):
    """并排三幅：现用、原版、差异（亮度放大 20 倍）。"""
    small = [cv2.resize(v, (1024, 1024), interpolation=cv2.INTER_AREA) for v in (old, new)]
    gap = cv2.resize(cv2.absdiff(old, new).max(axis=2), (1024, 1024), interpolation=cv2.INTER_AREA)
    heat = cv2.applyColorMap(cv2.convertScaleAbs(gap, alpha=20), cv2.COLORMAP_INFERNO)
    mapdata.imwrite_any(path, np.hstack([*small, heat]), [cv2.IMWRITE_JPEG_QUALITY, 88])


def quarter(canvas):
    """避障认颜色用的四分之一图，缩法和 obstacles.raster 一样：缓存里那张半幅再缩一半。"""
    for _ in range(2):
        canvas = cv2.resize(canvas, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    return canvas


def decisions(canvas, region):
    """软件按颜色从底图里认出来的硬障碍和水面，用这套底图照原算法算一遍。"""
    from src.kibo import obstacles
    from src.tasks import KiboRouteTask as task
    image = quarter(canvas)
    with patch.object(obstacles, "raster", lambda _: (image, np.ones(image.shape[:2], bool))):
        return (obstacles.regional.__wrapped__(region, METERS_PER_PIXEL[region]), task._water_mask.__wrapped__(region))


def changed_decisions(old, new, region):
    """两套底图认出来的障碍、水面差多少；随包路线和群落点上的判断有几处翻了。"""
    from src.kibo import susu
    from src.tasks import KiboRouteTask as task
    lines = [[(w["x"], w["y"]) for w in json.loads(p.read_text(encoding="utf-8"))["waypoints"]]
             for p in sorted((ROOT / "assets/routes/full").glob(f"full-{region}-*.json"))]
    spots = [p for line in lines for p in line] + [(p.x, p.y) for p in susu.load().points
                                                   if p.region == region and p.category == "kiboHabitat"]
    edges = [edge for line in lines for edge in zip(line, line[1:])]
    answers, masks = [], []
    for grid, water in (decisions(old, region), decisions(new, region)):
        with patch.object(task, "_water_mask", lambda _: water):
            answers.append(([grid.contains(p) for p in spots], [grid.crosses(*e) for e in edges],
                            [task.over_water(region, *p) for p in spots]))
        masks.append((grid.mask, water))
    out = {}
    for i, name in enumerate(("障碍", "水面")):
        a, b = masks[0][i], masks[1][i]
        out[name] = {"面积比": float(a.mean()), "变了": float((a != b).mean()), "重合": float((a & b).sum() / max(1, (a | b).sum()))}
    for name, a, b in zip((f"{len(spots)} 个路线点和群落点在不在障碍里", f"{len(edges)} 段航线碰不碰障碍",
                           f"{len(spots)} 个点下面是不是水"), *answers):
        out[name] = sum(bool(p) != bool(q) for p, q in zip(a, b))
    return out


def align(args):
    result = {}
    for region in REGIONS:
        old, new = read_canvas(Path(args.old) / region), read_canvas(Path(args.new) / region, ".webp")
        gap = cv2.absdiff(old, new).max(axis=2)
        result[region] = {**fit(blocks(old, new)), "mean_gap": float(gap.mean()), "over_20": float((gap > 20).mean()),
                          "odd": odd_cells(old, new), "decisions": changed_decisions(old, new, region)}
        picture(old, new, OUT / f"diff_{region}.jpg")
        # 换图以后避障继续认这张旧颜色图，飞行判断就不变。质量过百是无损
        mapdata.imwrite_any(OUT / f"colour_{region}.webp", quarter(old), [cv2.IMWRITE_WEBP_QUALITY, 101])
        print(mapdata.REGIONS[region], json.dumps(result[region], ensure_ascii=False, indent=1), flush=True)
    (OUT / "align.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")


# ---- 抽样 ----

def terrain_shares(canvas, region):
    """每处小地图圆盘里各种地形占多少，缩小八倍存。水面的算法和跑图任务里的一样。"""
    from src.kibo.no_go import DEFAULT
    small = cv2.resize(canvas, None, fx=1 / 8, fy=1 / 8, interpolation=cv2.INTER_AREA).astype(np.int16)
    b, g, r = cv2.split(small)
    low, high = small.min(axis=2), small.max(axis=2)
    city = np.zeros(b.shape, np.uint8)
    for area in DEFAULT.get(region, ()):
        cv2.fillPoly(city, [np.array(area["polygon"]) // 8], 1)
    snow = (high - low <= 40) & (low >= 150) & (region == "fls")   # 新芽没有雪，灰白的是岩地
    masks = {"城区": city > 0, "雪山": snow,
             "水面": (b > r + 20) & (g > r + 12) & (b * 10 > g * 8), "森林": (g > r + 8) & (g > b + 8) & (g < 135)}
    reach = VIEW_PX / 8
    y, x = np.ogrid[-math.ceil(reach):math.ceil(reach) + 1, -math.ceil(reach):math.ceil(reach) + 1]
    disc = (x * x + y * y <= reach * reach).astype(np.float32)
    return {name: cv2.filter2D(mask.astype(np.float32), -1, disc / disc.sum(), borderType=cv2.BORDER_CONSTANT)
            for name, mask in masks.items()}


def terrain_name(share):
    return next((name for name, least in TERRAINS if share[name] >= least), "其他")


def frames_in(run):
    """一趟记录里每张带小地图的画面，和当时的坐标。
    原尺寸和丢定位的画面旁边没写坐标，用前后两拍插值；两拍离得越远，slack 越大，判对错时放得越宽。"""
    run, rows, fixes, bare = Path(run), [], [], []
    for r in read_rows(run / "log.jsonl"):
        if r.get("probe_frame"):
            bare.append(("原尺寸", r["t"], r["probe_frame"]))
        elif str(r.get("still", "")).startswith("loss_map_"):
            bare.append(("丢定位", r["t"], r["still"] + ".jpg"))
        for frame in r["frames"] if "probe_burst" in r else [r]:
            if frame.get("x") is None or not frame.get("region") or not frame.get("located", frame.get("located_fix")):
                continue
            place = dict(region=frame["region"], x=frame["x"], y=frame["y"])
            if "probe_burst" in r:
                rows.append(dict(place, kind="密帧", t=frame["t"], file=f"{r['probe_burst']}/{frame['file']}", slack=0))
                continue
            fixes.append((r["t"], place))
            if r.get("frame") is not None:
                rows.append(dict(place, kind="缩小", t=r["t"], file=f"frames/{r['frame']:06d}.jpg", slack=0))
    for kind, t, name in bare:
        before = max((f for f in fixes if f[0] <= t), key=lambda f: f[0], default=None)
        after = min((f for f in fixes if f[0] >= t), key=lambda f: f[0], default=None)
        if before and after and before[1]["region"] == after[1]["region"] and after[0] - before[0] <= 30:
            (t0, a), (t1, b) = before, after
            k = (t - t0) / (t1 - t0) if t1 > t0 else 0
            rows.append(dict(region=a["region"], x=a["x"] + (b["x"] - a["x"]) * k, y=a["y"] + (b["y"] - a["y"]) * k,
                             kind=kind, t=t, file=name, slack=math.dist((a["x"], a["y"]), (b["x"], b["y"])) / 2))
    there = {p.relative_to(run).as_posix() for p in run.rglob("*.jpg")}   # 旧趟的画面会被清掉，日志还在
    return [dict(r, run=run.name, file=f"{run.name}/{r['file']}") for r in rows if r["file"] in there]


def spread(rows):
    """打散：同一趟在一格里只取一张，顺序由文件名的散列定，重跑结果一样，也不会挨着取。"""
    cells = {}
    for r in sorted(rows, key=lambda r: hashlib.sha1(r["file"].encode()).digest()):
        cells.setdefault((r["run"], r["x"] // CELL_PX, r["y"] // CELL_PX), r)
    return list(cells.values())


class Cropper(capture.ExternalFrameCapture):
    """照软件的办法从整张画面里裁出小地图，但不读玩家的设置。"""
    def __init__(self):
        with SETTINGS, patch.object(capture, "load", return_value={"calibration": {}}):
            super().__init__(lambda: self.image, lambda: None)
        self.image = None

    def crop(self, image, now=1.):
        self.image = image
        return self.grab(now)[0]


def grab(image):
    """单张画面里的小地图；认不出圆环返回 None。"""
    source = Cropper()
    frame = source.crop(image)
    return frame if frame is not None and source.circle and loc.minimap_visible(frame) else None


def whole_minimap(disc):
    """丢定位时只存了圆那一块，补回定位器要的整框。圆外本来就不参与匹配。"""
    side, left, top = 2 * loc.RADIUS, loc.CENTER[0] - loc.RADIUS, loc.CENTER[1] - loc.RADIUS
    frame = np.zeros((loc.FRAME_SIZE[1], loc.FRAME_SIZE[0], 3), np.uint8)
    frame[top:top + side, left:left + side] = cv2.resize(disc, (side, side))
    return frame


def sample(args):
    shares = {region: terrain_shares(read_canvas(Path(args.new) / region, ".webp"), region) for region in REGIONS}
    groups = defaultdict(list)
    for run in sorted(p for p in Path(args.runs).iterdir() if (p / "log.jsonl").is_file()):
        for r in frames_in(run):
            if r["region"] in shares and 0 <= r["x"] < mapdata.SIZE and 0 <= r["y"] < mapdata.SIZE:
                spot = int(r["y"] // 8), int(r["x"] // 8)
                r["terrain"] = terrain_name({k: v[spot] for k, v in shares[r["region"]].items()})
                groups[r["kind"], r["region"], r["terrain"]].append(r)
    folder, picked = OUT / "samples", []
    folder.mkdir(parents=True, exist_ok=True)
    for key, rows in sorted(groups.items()):
        cap, tried, before = CAPS[key[0]], 0, len(picked)
        for r in rows if cap is None else spread(rows):
            if len(picked) - before == cap:
                break
            tried += 1
            image = mapdata.read_image(Path(args.runs) / r["file"])
            frame = None if image is None else whole_minimap(image) if key[0] == "丢定位" else grab(image)
            if frame is not None and loc.minimap_visible(frame):
                r["id"] = len(picked)
                mapdata.imwrite_any(folder / f"{r['id']:04d}.png", frame)
                picked.append(r)
        print(*key, f"：记录里 {len(rows)} 张，看了 {tried} 张，留下 {len(picked) - before} 张", flush=True)
    write_rows(OUT / "samples.jsonl", picked, "w")
    print("共", len(picked), "张")


# ---- 定位 ----

def read_rows(path):
    """一行一条的记录。软件被中途关掉时，尾行可能只写了一半，跳过。"""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows


def write_rows(path, rows, mode="a"):
    with path.open(mode, encoding="utf-8", newline="\n") as stream:
        stream.writelines(json.dumps(r, ensure_ascii=False, allow_nan=False) + "\n" for r in rows)


def locate(matcher, frame, sample, scope):
    """同一张小地图：先整图搜（不知道在哪），再在已知位置附近找（飞行中的跟踪）。"""
    frame = loc.normalized(frame)
    clean = loc.clean_mask(frame, loc.fog_mask(frame))
    start = time.perf_counter()
    vote = matcher.global_search(frame, loc.SCALES, scope, clean=clean)
    middle = time.perf_counter()
    origin = loc.Fix(sample["region"], sample["x"], sample["y"], vote.scale if vote else loc.SCALES[0], 0.)
    near = matcher.local(frame, origin, HIT_PX + sample["slack"], clean=clean)
    end = time.perf_counter()
    return {"vote": vote and [vote.region, vote.x, vote.y, vote.scale, vote.score, vote.margin],
            "near": near and [near.x, near.y, near.score], "detail": getattr(matcher.peak_evidence, "correlation", None),
            "ms": (middle - start) * 1000, "near_ms": (end - middle) * 1000}


def locate_all(args):
    path, start = OUT / "locate.jsonl", time.perf_counter()
    done = Counter(r["id"] for r in read_rows(path))
    todo = [s for s in read_rows(OUT / "samples.jsonl") if done[s["id"]] < len(SETS)]
    matchers = {name: loc.Matcher(load_maps(folder, first))
                for name, folder, first in zip(SETS, (args.old, args.new), (".png", ".webp"))}

    def both(s):
        frame = mapdata.read_image(OUT / "samples" / f"{s['id']:04d}.png")
        scope = None if s["kind"] in ("原尺寸", "丢定位") else s["region"]   # 原尺寸的连认错图一起考
        order = SETS if s["id"] % 2 else SETS[::-1]                       # 轮流先跑，耗时才比得公平
        return [dict(id=s["id"], set=name, **locate(matchers[name], frame, s, scope)) for name in order]

    cv2.setNumThreads(1)   # 一次搜索本来就只用得上一个核，四张画面分头做
    with ThreadPoolExecutor(max_workers=4) as pool:
        while todo and time.perf_counter() - start < args.seconds:
            for rows in pool.map(both, todo[:16]):
                write_rows(path, rows)
            del todo[:16]
    print(f"还剩 {len(todo)} 张")


def judge(vote, sample):
    if vote is None:
        return "没认出"
    away = math.dist(vote[1:3], (sample["x"], sample["y"])) - sample["slack"]
    if vote[0] != sample["region"] or away > FAR_PX:
        return "认错"
    return "命中" if away <= HIT_PX else "偏了"


def summarize(samples, rows, by=("region", "terrain")):
    """每组一行：两套底图各命中多少、单帧就能认准多少、认错多少、附近跟得住多少；再列出答案不同的画面。"""
    found, groups, flips = {(r["id"], r["set"]): r for r in rows}, defaultdict(list), []
    for s in samples:
        if all((s["id"], name) in found for name in SETS):
            groups[tuple(s[k] for k in by)].append(s)
    table = []
    for key, members in sorted(groups.items()):
        row = dict(zip(by, key), count=len(members))
        for name in SETS:
            mine = [found[s["id"], name] for s in members]
            answers = [judge(r["vote"], s) for r, s in zip(mine, members)]
            votes = [r["vote"] and loc.Fix(*r["vote"]) for r in mine]
            near = [r["near"] for r in mine]
            row[name] = {"hit": answers.count("命中"),
                         "sure": sum(a == "命中" and loc.strong(v) for a, v in zip(answers, votes)),
                         "wrong": sum(a == "认错" and loc.eligible(v) for a, v in zip(answers, votes)),
                         "track": sum(bool(n) and n[2] >= loc.TRACK_SCORE for n in near),
                         "score": float(np.median([v.score for v in votes if v] or [0])),
                         "detail": float(np.median([r["detail"] for r in mine if r["detail"] is not None] or [0])),
                         "ms": float(np.median([r["ms"] for r in mine])),
                         "near_ms": float(np.median([r["near_ms"] for r in mine]))}
        both = [[found[s["id"], name]["vote"] for name in SETS] for s in members]
        gaps = [math.dist(a[1:3], b[1:3]) for s, (a, b) in zip(members, both) if judge(a, s) == judge(b, s) == "命中"]
        table.append({**row, "apart": max(gaps, default=0), "moved": sum(g > 0 for g in gaps)})
        flips += [(s["id"], judge(a, s), judge(b, s)) for s, (a, b) in zip(members, both) if judge(a, s) != judge(b, s)]
    return table, sorted(flips)


def replay(matcher, frames, region, start=None):
    """按时间顺序喂给跟踪器，丢了就当场整图搜索。返回每拍的位置，没认准是 None。start 是开头已经认准的位置。"""
    tracker, out = loc.Tracker(matcher, region), []
    if start:
        tracker.visible = tracker.matchable = True
        tracker.lock(start, frames[0][0] - .1)
    for t, frame in frames:
        fix, state, _ = tracker.step(frame, t)
        fix = fix if state == "已定位" else None
        if tracker.matchable and (not fix or tracker.provisional) and tracker.search_due(t):
            scope = tracker.search_region
            vote = matcher.global_search(frame, loc.SCALES, scope, clean=tracker.prepared_clean)
            fix = tracker.verify_search(vote, frame, t, t, scope) or fix
        out.append(fix and [fix.x, fix.y, fix.score])
    return out


def replay_runs(args):
    """密帧每秒 5 到 10 张，和飞行中的跟踪一样，一串约 3 秒。每秒一张的隔得太久，每张都要重新找，专看找回得快不快。"""
    matchers = [loc.Matcher(load_maps(folder, first)) for folder, first in ((args.old, ".png"), (args.new, ".webp"))]
    cv2.setNumThreads(1)
    for run in args.run:
        rows = [r for r in frames_in(Path(args.runs) / run) if r["kind"] == args.kind]
        if not rows:
            continue
        region = Counter(r["region"] for r in rows).most_common(1)[0][0]
        rows = [r for r in rows if r["region"] == region]
        if args.kind == "密帧":
            series = [list(group) for _, group in groupby(rows, key=lambda r: r["file"].rsplit("/", 1)[0])]
        else:
            first = max(0, (len(rows) - args.frames) // 2)
            series = [rows[first:first + args.frames]]

        def play(matcher):
            paths = []
            for part in series:
                source = Cropper()
                frames = [(r["t"], source.crop(mapdata.read_image(Path(args.runs) / r["file"]), r["t"])) for r in part]
                start = loc.Fix(region, part[0]["x"], part[0]["y"], loc.SCALES[0], .8, .2) if args.kind == "密帧" else None
                paths.append(replay(matcher, frames, region, start))
            return paths
        with ThreadPoolExecutor(max_workers=2) as pool:
            both = list(pool.map(play, matchers))
        result = {"run": run, "region": region, "kind": args.kind, "series": len(series), "frames": sum(map(len, series))}
        for name, paths in zip(SETS, both):
            off = [math.dist(p[:2], (r["x"], r["y"])) for path, part in zip(paths, series) for p, r in zip(path, part) if p]
            result[name] = {"located": len(off), "lost": sum(bool(a) and not b for path in paths for a, b in zip(path, path[1:])),
                            "off_median": float(np.median(off or [0])), "far": sum(d > FAR_PX for d in off)}
        gaps = [math.dist(a[:2], b[:2]) for old, new in zip(*both) for a, b in zip(old, new) if a and b]
        result["apart_worst"], result["apart_over_4"] = max(gaps, default=0), sum(g > 4 for g in gaps)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        write_rows(OUT / "replay.jsonl", [result])


def shots_in(run):
    """一趟里拖大地图时的截图，和当时开的是哪张图（看落地后人在哪）。同名截图后一次会盖掉前一次。"""
    waiting, found = [], {}
    for r in read_rows(Path(run) / "log.jsonl"):
        if str(r.get("still", "")).startswith("teleport_drag_"):
            waiting.append(r["still"])
        elif waiting and r.get("located") and r.get("region"):
            found.update(dict.fromkeys(waiting, r["region"]))
            waiting = []
    return [(path, region) for name, region in found.items() if (path := Path(run) / f"{name}.jpg").is_file()]


def bigmap(args):
    """传送前认大地图也读这套底图：抽拖地图的截图，两套各整图配一遍，比中心、比例和分数。"""
    from src.kibo.teleport import register_global
    atlases = []
    for folder, first in ((args.old, ".png"), (args.new, ".webp")):
        canvases = {region: read_canvas(Path(folder) / region, first) for region in REGIONS}
        atlases.append({region: SimpleNamespace(display=base(c).display, original_crop=lambda l, t, r, b, c=c: c[t:b, l:r])
                        for region, c in canvases.items()})
    shots = [shot for run in sorted(Path(args.runs).iterdir()) if (run / "log.jsonl").is_file() for shot in shots_in(run)]
    shots.sort(key=lambda shot: hashlib.sha1(shot[0].relative_to(args.runs).as_posix().encode()).digest())
    result = {}
    cv2.setNumThreads(1)
    for region in REGIONS:
        chosen = [path for path, where in shots if where == region][:args.count]

        def both(path):
            image = mapdata.read_image(path)
            return [register_global(image, atlas[region]) for atlas in atlases]
        with ThreadPoolExecutor(max_workers=4) as pool:
            pairs = list(pool.map(both, chosen))
        good = [(a, b) for a, b in pairs if a and b]
        result[region] = {"shots": len(pairs), "matched": [sum(bool(p[i]) for p in pairs) for i in (0, 1)],
                          "score": [float(np.median([g[i][2] for g in good] or [0])) for i in (0, 1)],
                          "apart_worst_px": max((math.dist(a[1], b[1]) for a, b in good), default=0),
                          "scale_changed": sum(a[0] != b[0] for a, b in good)}
        print(mapdata.REGIONS[region], json.dumps(result[region], ensure_ascii=False), flush=True)
    (OUT / "bigmap.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")


def report(args):
    samples, rows = read_rows(OUT / "samples.jsonl"), read_rows(OUT / "locate.jsonl")
    lines = []
    for title, by in (("按地形", ("region", "terrain")), ("按画面来源", ("region", "kind"))):
        table, flips = summarize(samples, rows, by)
        lines += [f"\n{title}（每格：现用 / 原版）\n",
                  "| 图 | 类别 | 张数 | 命中 | 单帧认准 | 认错 | 附近跟得住 | 分数 | 细节相关 | 坐标最多差 | 整图搜索毫秒 | 跟踪毫秒 |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in table:
            a, b = r["现用"], r["原版"]
            cells = [f"{a[k]} / {b[k]}" for k in ("hit", "sure", "wrong", "track")]
            cells += [f"{a[k]:.3f} / {b[k]:.3f}" for k in ("score", "detail")] + [f"{r['apart']:.0f} 像素（{r['moved']} 张不同）"]
            cells += [f"{a[k]:.0f} / {b[k]:.0f}" for k in ("ms", "near_ms")]
            lines.append(f"| {mapdata.REGIONS[r['region']]} | {r[by[1]]} | {r['count']} | " + " | ".join(cells) + " |")
    lines += ["\n答案不一样的画面（编号、现用、原版）：" + ("；".join(f"{i} {a}→{b}" for i, a, b in flips) or "没有")]
    (OUT / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))


def main():
    import psutil
    psutil.Process().nice(psutil.IDLE_PRIORITY_CLASS)
    cv2.setNumThreads(4)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--old", default=str(ROOT / "apmap" / "maps" / "tiles"), help="现在的瓦片")
    parser.add_argument("--new", default=str(OUT / "tiles"), help="新切的瓦片")
    parser.add_argument("--runs", default=str(RUNS), help="跑图记录")
    steps = parser.add_subparsers(dest="step", required=True)
    for name, work in (("align", align), ("sample", sample), ("locate", locate_all), ("replay", replay_runs), ("bigmap", bigmap),
                       ("report", report)):
        step = steps.add_parser(name)
        step.set_defaults(work=work)
        if name == "locate":
            step.add_argument("--seconds", type=float, default=50)
        if name == "bigmap":
            step.add_argument("--count", type=int, default=20, help="每张图抽几张截图")
        if name == "replay":
            step.add_argument("run", nargs="+")
            step.add_argument("--kind", default="密帧", choices=("密帧", "缩小"))
            step.add_argument("--frames", type=int, default=240, help="每秒一张的取中间多少张")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    args.work(args)


if __name__ == "__main__":
    main()
