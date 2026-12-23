"""只读筛选历史地面参考。包括传送后地面，不证明主动降落成功，也不向控制器提供落点。"""
import argparse
from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from math import ceil, dist
from pathlib import Path

import cv2
import numpy as np

from src.kibo.obstacles import ROOT, Obstacles, raster
from src.kibo.terrain import STEP, UNKNOWN, height_levels
from tools.audit_basic_motion import METERS_PER_PIXEL, load, numeric


@dataclass(frozen=True)
class Reference:
    run: str
    region: str
    xy: tuple
    start: float
    end: float


def groups(rows, run, region):
    """只保留从 ground_start 开始的四个连续地面观测。排除单次下探、漂移和拼接。"""
    scale = METERS_PER_PIXEL[region]
    batch = []
    for r in rows:
        if (not isinstance(r, dict) or r.get("ground_bound") is not True
                or r.get("region") != region or not all(numeric(r.get(k)) for k in ("x","y","t"))):
            batch.clear()
            continue
        if r.get("ground_start") is True:
            batch = [r]
            continue
        if (not batch or r.get("ground_start") is not False
                or not .3 <= r["t"]-batch[-1]["t"] <= 1.5):
            batch.clear()
            continue
        batch.append(r)
        if len(batch) == 4:
            points = [(v["x"], v["y"]) for v in batch]
            if max(dist(a,b)*scale for a,b in combinations(points,2)) <= 1:
                yield Reference(run, region, points[-1], batch[0]["t"], batch[-1]["t"])
            batch.clear()


def logs(roots):
    seen = set()
    for root in roots:
        for log in sorted(root.glob("*/log.jsonl")):
            run = log.parent.name
            if run in seen:
                continue
            seen.add(run)
            yield log


def history(roots, region):
    for log in logs(roots):
        yield from groups(load(log), log.parent.name, region)


def nearby_images(refs, roots):
    """只证明前后五秒、水平五米内有可读画面。不把附近截图当成接地瞬间。"""
    by_run = {}
    for p in refs:
        by_run.setdefault(p.run, []).append(p)
    for log in logs(roots):
        remaining = by_run.get(log.parent.name)
        if not remaining:
            continue
        for row in load(log):
            if (not isinstance(row, dict) or row.get("located") is not True
                    or type(row.get("frame")) is not int or row["frame"] < 0
                    or not all(numeric(row.get(k)) for k in ("t","x","y"))):
                continue
            matches = [p for p in remaining if row.get("region") == p.region
                       and p.start-5 <= row["t"] <= p.end+5
                       and dist(p.xy, (row["x"],row["y"]))*METERS_PER_PIXEL[p.region] <= 5]
            if not matches:
                continue
            frame = log.parent/"frames"/f"{row['frame']:06d}.jpg"
            try:
                buf = np.fromfile(frame,np.uint8)
                image = cv2.imdecode(buf,cv2.IMREAD_GRAYSCALE) if buf.size else None
            except (OSError, cv2.error):
                continue
            if image is not None and image.std() > 15:
                for p in matches:
                    remaining.remove(p)
                    yield p
                if not remaining:
                    break


def terrain_reason(xy, scale, valid, water, blocked, levels):
    """外圈 36 米排除缺图和水域，内圈 8 米检查同层、岩石、建筑与陡崖。"""
    if any(m is None or m.ndim != 2 for m in (valid, water, blocked, levels)):
        return "缺网格"
    if any(m.shape != valid.shape for m in (water, blocked, levels)):
        return "网格尺寸不符"
    x,y = (int(v//STEP) for v in xy)
    outer, inner = (ceil(m/(scale*STEP)) for m in (36,8))
    if x < outer or y < outer or x+outer >= valid.shape[1] or y+outer >= valid.shape[0]:
        return "边界"
    wide = np.s_[y-outer:y+outer+1, x-outer:x+outer+1]
    local = np.s_[y-inner:y+inner+1, x-inner:x+inner+1]
    if not valid[wide].all():
        return "缺图"
    if water[wide].any():
        return "邻近疑似水域"
    if blocked[local].any():
        return "障碍"
    if (levels[local] == UNKNOWN).any():
        return "未知层"
    if np.ptp(levels[local]):
        return "层级变化"
    return "待现场核对"


def maps(region):
    # 缓存缺失时不触发底图构建。复用路线水域掩码的判定。
    cache = ROOT/"apmap/maps/cache"
    if not all((cache/f"{region}_z7_d2{s}.png").is_file() for s in ("", "_mask")):
        return (None,)*4
    grid = height_levels(region)
    if grid is None:
        return (None,)*4
    image, valid = raster(region)
    b,g,r = cv2.split(cv2.medianBlur(image,3).astype(np.int16))
    water = (b > r+20) & (g > r+12) & (10*b > 8*g) & valid
    obstacle = Obstacles.extract(image, valid, METERS_PER_PIXEL[region], region=region)
    if grid.rock.shape != valid.shape:
        return (None,)*4
    return valid, water, obstacle.mask | grid.rock, grid.levels


def neighbours(anchor, candidates, radius=3.):
    """距该点的直接邻居按趟去重。跨趟仍可能是同一航线，不计作独立验证。"""
    scale = METERS_PER_PIXEL[anchor.region]
    return {p.run for p in candidates if p.region == anchor.region and p.run != anchor.run
            and dist(p.xy,anchor.xy)*scale <= radius}


def screen(refs, layers):
    kept, reasons = [], Counter()
    for p in refs:
        reason = terrain_reason(p.xy, METERS_PER_PIXEL[p.region], *layers)
        reasons[reason] += 1
        if reason == "待现场核对":
            kept.append(p)
    return kept, reasons


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("region", choices=("xysg","fls"))
    parser.add_argument("roots", type=Path, nargs="+")
    args = parser.parse_args()
    kept, reasons = screen(history(args.roots, args.region), maps(args.region))
    print("四帧组筛选",dict(reasons))
    images = list(nearby_images(kept, args.roots))
    print("有邻近画面的候选组",len(images),"有邻近画面的来源趟数",len({p.run for p in images}))
    print("候选来源趟数", len({p.run for p in kept}),
          "离候选三米内最多另有多少趟",max((len(neighbours(p,kept)) for p in kept),default=0))
