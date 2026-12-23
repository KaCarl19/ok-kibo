"""按同一手飞点比较两趟回放。只读已保存的画面，不回传控制指令。"""
from collections import defaultdict
import math
import re

import cv2
import numpy as np

from src.kibo.camera_check import horizon
from src.kibo.visual_height import estimate
from tools.spatial.compare_owner_frames import angle, distance, load, snapshot
from tools.spatial.pitch_audit import skyline


def valid(p):
    flags = p.get("flags", p)
    return (p.get("located") and flags.get("mounted") is True
            and flags.get("landed", False) is False
            and all(isinstance(p.get(k), (int, float)) and math.isfinite(p[k])
                    for k in ("heading", "x", "y", "t")))


def replay(path, region, scale):
    rows = snapshot(path / "log.jsonl")
    spans = [(r["t"]-.3, r["t"]+.5) for r in rows if r.get("space") or r.get("ctrl")]
    spans += [(r["t"]-r.get("level_elapsed_s", 0)-.3, r["t"]+.5)
              for r in rows if "level_down_px" in r]
    frames = []
    for sample_index, r in enumerate(r for r in rows if "frame" in r):
        if type(r.get("frame")) is not int or r["frame"] < 0 or r.get("region") != region:
            continue
        seg = re.search(r"第\s*([1-5]/[35])\s*段", str(r.get("seg")))
        frames.append(dict(r, path=path/"frames"/f'{r["frame"]:06d}.jpg', scale=scale, sample_index=sample_index,
                           spans=spans, seq=frames, i=len(frames), leg=seg[1] if seg else None))
    return frames


def baseline(a, b):
    if "sample_index" in a and "sample_index" in b and b["sample_index"] != a["sample_index"]+1:
        return
    if ("sample_index" in a and type(a.get("frame")) is int and type(b.get("frame")) is int
            and b["frame"] != a["frame"]+1):
        return
    if (not valid(a) or not valid(b) or a["region"] != b["region"]
            or a.get("leg") != b.get("leg") or angle(a["heading"], b["heading"]) > 5):
        return
    dt = b["t"]-a["t"]
    d = distance(a, b)
    bearing = math.degrees(math.atan2(b["x"]-a["x"], a["y"]-b["y"]))
    if (0 < dt <= 1.6 and 1 <= d <= 35*dt and angle(a["heading"], bearing) <= 25
            and not any(l < b["t"] and h > a["t"] for l, h in a["spans"])):
        return d


def observe(p, cache):
    i = p["i"]
    if i+1 >= len(p["seq"]):
        return
    q = p["seq"][i+1]
    d = baseline(p, q)
    if not d:
        return
    key = (p["path"], q["path"], d)
    if key not in cache:
        im, other = load(p), load(q)
        if im is None or other is None:
            return
        v = estimate(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY),
                     cv2.cvtColor(other, cv2.COLOR_BGR2GRAY), d, crop_fraction=1.)
        if (v and v.confidence >= .5 and v.horizon is not None
                and math.isfinite(v.horizon) and math.isfinite(v.meters) and v.meters > 0):
            cache[key] = (float(v.horizon), float(v.meters), skyline(horizon(im)))
        else:
            cache[key] = None
    return cache[key]


def cell(p):
    return tuple(math.floor(p[k]*p["scale"]/8) for k in ("x", "y"))


def index(seq):
    grid = defaultdict(list)
    for p in seq:
        if valid(p):
            grid[cell(p)].append(p)
    return grid


def near(a, b):
    return (a["region"] == b["region"] and distance(a, b) <= 8
            and angle(a["heading"], b["heading"]) <= 12)


def options(p, grid):
    x, y = cell(p)
    return sorted((a for i in range(x-1, x+2) for j in range(y-1, y+2)
                   for a in grid.get((i, j), ()) if near(a, p)),
                  key=lambda a: distance(a, p)+.25*angle(a["heading"], p["heading"]))


def triples(owner, old, new):
    manual, previous = index(owner), index(old)
    used = set()
    for p in new:
        if not valid(p) or not p.get("leg"):
            continue
        before = [b for b in options(p, previous) if b["leg"] == p["leg"] and b["path"] not in used]
        match = next(((a, b) for a in options(p, manual) if a["path"] not in used
                      for b in before if near(a, b)), None)
        if match:
            used.update(a["path"] for a in match)
            yield (*match, p)


def median(seq):
    return round(float(np.median(seq)), 4) if seq else None


def stats(group):
    good = [v for v in group if all(v)]
    def errors(i):
        return [abs(v[i][0]-v[0][0]) for v in good]
    # 只有三方天际线可见、与光流相符且三方姿态接近，才列入高度候选。
    height = [v for v in good if all(s is not None and abs(s-f) <= .08 for f, _, s in v)
              and np.ptp([a[0] for a in v]) <= .08 and np.ptp([a[2] for a in v]) <= .08]
    return dict(matched=len(group), flow=len(good), old=median(errors(1)), new=median(errors(2)),
                height=len(height), heights=[median([v[i][1] for v in height]) for i in range(3)])


def tail(rows, region):
    """逐段监测，不跨定位失败、调镜、升降或长间隔串联高值。"""
    groups = {}
    active = last = None
    count = 0
    for r in rows:
        if "frame" in r:
            seg = re.search(r"第\s*([1-5]/[35])\s*段", str(r.get("seg")))
            leg = seg[1] if seg and r.get("region") == region and valid(r) else None
            if leg != active:
                count = 0
            active = leg
            last = r["t"]
        if not active:
            continue
        if ("level_down_px" in r or r.get("space") or r.get("ctrl")
                or r.get("located_fix") is False or r["t"]-last > 2):
            count = 0
            active = None
            continue
        if "visual_height" not in r:
            continue
        g = groups.setdefault(active, dict(total=0, readings=[], high=0, streak=0))
        g["total"] += 1
        h = r["visual_height"]
        if (r.get("visual_gated", "未知") is not None or not isinstance(h, (int, float))
                or not math.isfinite(h) or h <= 0):
            count = 0
            continue
        g["readings"].append(h)
        if h >= 80:
            g["high"] += 1
            count = count+1 if count and 0 < r["t"]-prev <= 2 else 1
            prev = r["t"]
            if count > g["streak"]:
                g.update(streak=count, end=round(prev, 1))
        else:
            count = 0
    for g in groups.values():
        v = g.pop("readings")
        g.update(n=len(v), p90=round(float(np.percentile(v, 90)), 1) if v else None)
    return groups


def paired(owner, new, cache):
    grid = index(owner)
    used = set()
    errors = defaultdict(list)
    for p in new:
        if not p.get("leg") or not valid(p):
            continue
        v = observe(p, cache)
        if v is None:
            continue
        for a in options(p, grid):
            if a["path"] in used:
                continue
            ref = observe(a, cache)
            if ref is not None:
                errors[p["leg"]].append(v[0]-ref[0])
                used.add(a["path"])
                break
    return {k: dict(pairs=len(v), signed=median(v), err=median(list(map(abs, v))))
            for k,v in errors.items()}


def compare(owner, old, new, cache):
    legs = defaultdict(list)
    for p in new:
        if p["leg"]:
            legs[p["leg"]]
    for a, b, c in triples(owner, old, new):
        legs[c["leg"]].append(tuple(observe(p, cache) for p in (a, b, c)))
    pairs = paired(owner, new, cache)
    return {leg: {**stats(group), **pairs.get(leg, {})} for leg, group in sorted(legs.items())}
