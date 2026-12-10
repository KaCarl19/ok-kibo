"""边跑边画「实测地形」：只读跑图录像日志，把撞墙、被困、爬升、窄缝、丢定位画在大地图上。

用法：.venv/Scripts/python.exe tools/terrain_live.py <区域 xysg|fls> [--watch 60]
输出：user_data/terrain_learned/<区域>.png（预览）和 <区域>.json（按 50 像素格子统计）
只读 user_data/runs/*/log.jsonl 与地图底图；不碰游戏、不改路线。
"""
import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from bsm.mapdata import MapData  # noqa: E402
from bsm.regions import load_game_boundary  # noqa: E402

CELL = 50
# 事件文字 → (类别, 颜色 BGR)
KINDS = [
    ("被困", "stuck", (40, 40, 230)),
    ("窄缝", "narrow", (200, 60, 200)),
    ("上不了坐骑", "narrow", (200, 60, 200)),
    ("L3", "wall", (60, 60, 255)),
    ("L2", "wall", (60, 60, 255)),
    ("L1", "wall", (60, 60, 255)),
    ("画面预判", "wall_ahead", (0, 200, 255)),
    ("调整巡航高度", "rise", (0, 165, 255)),
    ("提前爬升", "rise", (0, 165, 255)),
    ("短暂爬升", "rise", (0, 165, 255)),
    ("定位丢失", "lost", (160, 160, 160)),
    ("没有定位", "lost", (160, 160, 160)),
]
COLOR = {k: c for _, k, c in KINDS}
LABEL = {"wall": "撞墙", "wall_ahead": "画面预判", "stuck": "被困", "narrow": "窄缝",
         "rise": "地势升高（爬升）", "lost": "丢定位"}


def collect(region, heights=None):
    cells = defaultdict(lambda: defaultdict(int))
    track = []
    runs = 0
    for log in sorted((ROOT / "user_data/runs").glob("*/log.jsonl")):
        last = None
        used = False
        try:
            lines = log.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if heights is not None and row.get("type") == "flight" and row.get("region")==region and row.get("located_fix",True) and all(row.get(k) is not None for k in ("x","y","height")):
                heights.append((row["x"],row["y"],row["height"]))
            if row.get("located"):
                last = row if row.get("region") == region else None
                if last:
                    track.append((row["x"], row["y"]))
                continue
            text = row.get("event")
            if not text or last is None:
                continue
            for key, kind, _ in KINDS:
                if key in text:
                    cells[(int(last["x"] // CELL), int(last["y"] // CELL))][kind] += 1
                    used = True
                    break
        runs += used
    return cells, track, runs


def render(region, cells, track, out, heights=()):
    factor = 2
    base = MapData(region).display[factor].copy()
    s = 1 / factor
    poly = load_game_boundary().get(region)
    if poly:
        xs, ys = poly[0][:, 0], poly[0][:, 1]
        left, top = max(0, int(xs.min()) - 200), max(0, int(ys.min()) - 200)
        right, bottom = int(xs.max()) + 200, int(ys.max()) + 200
    else:
        left = top = 0
        right = bottom = 8192
    base = (base * .6).astype(np.uint8)
    for x, y in track[::3]:
        cv2.circle(base, (int(x * s), int(y * s)), 1, (200, 200, 200), -1)
    for x,y,h in heights:
        red = int(max(0,min(255,h*255/100)))
        cv2.circle(base,(int(x*s),int(y*s)),2,(255-red,80,red),-1)
    order = ["lost", "rise", "wall_ahead", "wall", "narrow", "stuck"]
    for kind in order:
        for (cx, cy), counts in cells.items():
            n = counts.get(kind, 0)
            if not n:
                continue
            c = (int((cx + .5) * CELL * s), int((cy + .5) * CELL * s))
            r = int(min(28, 5 + 3 * n ** .7))
            cv2.circle(base, c, r, COLOR[kind], 2 if kind in ("rise", "lost") else -1, cv2.LINE_AA)
    crop = base[int(top * s):int(bottom * s), int(left * s):int(right * s)]
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imencode(".png", crop)[1].tofile(str(out))


def run(region, height=False):
    heights = []
    cells, track, runs = collect(region, heights if height else None)
    out = ROOT / "user_data/terrain_learned" / f"{region}.png"
    render(region, cells, track, out, heights)
    data = {"region": region, "cell": CELL, "runs": runs, "legend": LABEL,
            "cells": [{"x": cx * CELL, "y": cy * CELL, **counts} for (cx, cy), counts in sorted(cells.items())]}
    (out.with_suffix(".json")).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    totals = defaultdict(int)
    for counts in cells.values():
        for k, v in counts.items():
            totals[k] += v
    print(f"{region}: {runs} 轮，{len(cells)} 个格子，" +
          "，".join(f"{LABEL[k]} {v}" for k, v in sorted(totals.items())), flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("regions", nargs="+")
    ap.add_argument("--watch", type=float, default=0, help="每隔多少秒重画一次（0 = 只画一次）")
    ap.add_argument("--height", action="store_true", help="航迹按估计高度着色（蓝低红高，0–100米）")
    args = ap.parse_args(argv)
    while True:
        for region in args.regions:
            run(region,args.height)
        if not args.watch:
            break
        time.sleep(args.watch)


if __name__ == "__main__":
    main()
