"""离线盘点全图参考。网格只索引证据，不由底图颜色、轨迹密度或按键推导高度。"""
import argparse
from collections import Counter, defaultdict
import json
from math import hypot, isfinite, ceil
from pathlib import Path

import cv2
import numpy as np

from apmap.bsm.mapdata import SIZE
from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import susu
from tools.audit_basic_motion import load, numeric
from tools.spatial.compare_owner_frames import angle, recordings, ROOT

CELL = 25
REGIONS = ("xysg", "fls", "xll")


def point(row, scale):
    if (row.get("located") is not True or row.get("mounted") is not True
            or not all(numeric(row.get(k)) for k in ("x", "y", "heading", "t"))
            or not all(0 <= row[k] < SIZE for k in ("x", "y"))):
        return None
    return (row["x"] * scale, row["y"] * scale, row["heading"])


def cell(p):
    return int(p[0] // CELL), int(p[1] // CELL)


def nearby(index, p, radius, degrees=None):
    """跨格查找，但按实际平距与圆周角差过滤。"""
    x, y = cell(p)
    n = ceil(radius / CELL)
    for i in range(x-n, x+n+1):
        for j in range(y-n, y+n+1):
            for q in index.get((i, j), ()):
                if (hypot(p[0]-q[0], p[1]-q[1]) <= radius
                        and (degrees is None or angle(p[2], q[2]) <= degrees)):
                    yield q


def covered_cells(mask, width):
    """任何有效底图像素所在的格，含边缘残格及水面，不代表可飞面积。"""
    h, w = mask.shape
    xs = ((np.arange(w) + .5) * width / w / CELL).astype(int)
    result = set()
    for y in range(ceil(width / CELL)):
        lo, hi = [max(0, ceil(i * CELL * h / width - .5)) for i in (y, y+1)]
        result.update((int(x), y) for x in np.unique(xs[np.any(mask[lo:hi], axis=0)]))
    return result


def history(folders, indices):
    hits = {r: defaultdict(set) for r in indices}
    seen = set()
    for base in folders:
        for log in sorted(base.glob("*/log.jsonl")):
            run = log.parent.name
            frames = log.parent / "frames"
            if not frames.is_dir() or run in seen:
                continue
            available = {p.name for p in frames.glob("*.jpg") if p.stat().st_size}
            if not available:
                continue
            seen.add(run)
            for row in load(log):
                if not isinstance(row, dict) or type(row.get("frame")) is not int:
                    continue
                r = row.get("region")
                if r not in indices or f'{row["frame"]:06d}.jpg' not in available:
                    continue
                p = point(row, METERS_PER_PIXEL[r])
                if p is None:
                    continue
                for q in nearby(indices[r], p, 8, 12):
                    hits[r][cell(q)].add(run)
    return hits


def build(owner, folders):
    tracks = recordings(owner, set(REGIONS))
    indices = {r: defaultdict(list) for r in REGIONS}
    for r, samples in tracks.items():
        for s in samples:
            f = s["flags"]
            if (f.get("landed") is not False or not isfinite(s["scale"])
                    or abs(s["scale"] - METERS_PER_PIXEL[r]) > 1e-6
                    or not s["path"].is_file() or not s["path"].stat().st_size):
                continue
            p = point(dict(s, mounted=f.get("mounted")), METERS_PER_PIXEL[r])
            if p:
                indices[r][cell(p)].append(p)
    hits = history(folders, indices)
    atlas = {}
    for r, idx in indices.items():
        mask = ROOT / f"apmap/maps/cache/{r}_z7_d2_mask.png"
        image = cv2.imdecode(np.fromfile(mask, np.uint8), 0)
        cells = covered_cells(image, SIZE * METERS_PER_PIXEL[r])
        targets = [(p.x*METERS_PER_PIXEL[r], p.y*METERS_PER_PIXEL[r])
                   for p in susu.load().points if p.region == r and p.category == "kiboHabitat"]
        gaps = Counter(cell(p) for p in targets if not any(nearby(idx, p, 15)))
        layers = [dict(col=x, row=y, demo_frames=len(idx.get((x,y), ())),
                       gaps=gaps[x,y],
                       replay_runs=len(hits[r].get((x,y), ())), height_m=None)
                  for x, y in sorted(cells)]
        atlas[r] = dict(summary=dict(
            mask_cells=len(cells), demo_cells=len(cells.intersection(idx)),
            demo_frames=sum(map(len, idx.values())), outside_cells=len(set(idx)-cells),
            paired_cells=sum(a["replay_runs"] > 0 for a in layers),
            repeated_cells=sum(a["replay_runs"] >= 2 for a in layers),
            habitats=len(targets),
            near_demo=len(targets)-sum(gaps.values())), cells=layers)
    return dict(cell_m=CELL, match_m=8, match_deg=12, habitat_radius_m=15,
                note="平面候选，未检验俯仰、同层、遮挡或高度，禁止据此判为已扫描。", regions=atlas)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", type=Path, default=ROOT.parent/"ok-kibo-record/user_data/recorded_routes")
    parser.add_argument("--runs", type=Path, nargs="+", default=[ROOT/"user_data/runs"])
    args = parser.parse_args()
    if not list(args.owner.glob("*.track.json")) or not all(d.is_dir() for d in args.runs):
        parser.error("请检查手飞录制与实跑目录")
    atlas = build(args.owner, args.runs)
    dest = ROOT / "user_data/spatial/reference_atlas.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(atlas, ensure_ascii=False), encoding="utf-8")
    template = Path(__file__).with_name("atlas_view.html").read_text(encoding="utf-8")
    dest.with_suffix(".html").write_text(template.replace("__ATLAS__", dest.read_text("utf-8")),
                                          encoding="utf-8")
    for name, data in atlas["regions"].items():
        print(name, data["summary"])
