"""按整趟日志有效视觉测高对齐主人帧。只在指定本地对照目录输出派生结果。"""
import argparse
import json
import math
import sys
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.spatial.compare_owner_frames import angle, distance, load, measure, recordings, snapshot
from tools.spatial.replay_obstacle_audit import segment


def closest(seq):
    times = [s["t"] for s in seq]

    def find(t):
        i = bisect_left(times, t)
        return min(seq[max(0, i-1):i+1], key=lambda s: abs(s["t"]-t))
    return find


def usable(row):
    v = row.get("visual_height")
    return (v is not None and math.isfinite(v) and v > 0 and row["visual_gated"] is None
            and row["visual_confidence"] >= .5 and row["visual_horizon"] <= .52)


def pairs(rows, owners):
    frame = closest([s for s in rows if s.get("seg")])
    fix = closest([s for s in rows if "located_fix" in s])

    @lru_cache(None)
    def owner_read(region, index):
        o = owners[region][index]
        im = load(o)
        if im is None:
            return None
        info = measure(o, cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), [])
        if (info["visual"] and info["visual"] > 0 and info["confidence"] >= .5
                and info["horizon"] is not None and info["horizon"] <= .52):
            return info

    for r in rows:
        if not usable(r):
            continue
        t = r["t"]
        f, p = frame(t), fix(t)
        if (abs(f["t"]-t) > 1 or abs(p["t"]-t) > .35 or not p["located_fix"]
                or p["region"] != f["region"] or p["observed_heading"] is None
                or not f["mounted"] or p["space"] or p["ctrl"] or not p["w"] or p["cloud"]):
            continue
        region = p["region"]
        options = []
        for i, o in enumerate(owners[region]):
            d = distance(o, p)
            if d <= 15 and o["heading"] is not None:
                a = angle(o["heading"], p["observed_heading"])
                if a <= 30:
                    options.append((d+.6*a, i, d, a))
        for _, i, d, a in sorted(options):
            h = owner_read(region, i)
            if h and abs(h["horizon"]-r["visual_horizon"]) <= .08:
                yield dict(segment=segment(f["seg"]), point=f["target"]+1, t=t,
                           x=p["x"], y=p["y"], distance=d, angle=a, owner=h["visual"],
                           replay=r["visual_height"], delta=r["visual_height"]-h["visual"],
                           owner_frame=h["frame"])
                break


def stats(paired):
    print("段 配对 主人帧数 回放中位 主人中位 差值P25 P50 P75 最大值 航点 X Y")
    for key in ("fls1", "fls2", "fls3", "fls4", "fls5", "xysg1", "xysg2", "xysg3"):
        group = [p for p in paired if p["segment"] == key]
        if not group:
            print(key, "无合格配对")
            continue
        worst = max(group, key=lambda p: p["delta"])
        print(key, len(group), len(set(p["owner_frame"] for p in group)),
              *[round(float(np.median([p[k] for p in group])), 1) for k in ("replay", "owner")],
              *[round(float(x), 1) for x in np.percentile([p["delta"] for p in group], (25, 50, 75, 100))],
              worst["point"], round(worst["x"]), round(worst["y"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("owner", type=Path)
    parser.add_argument("comparison", type=Path)
    args = parser.parse_args()
    summary = json.loads((args.comparison / "summary.json").read_bytes())
    if summary["run"] != args.run.name or not summary["pairs"]:
        parser.error("对照表为空或趟次不符")
    rows = snapshot(args.run / "log.jsonl")
    paired = list(pairs(rows, recordings(args.owner, {"xysg", "fls"})))
    (args.comparison / "height_pairs.json").write_text(json.dumps(paired, allow_nan=False), "utf8")
    stats(paired)
    print("同时有地面锚的子集")
    fix = closest([s for s in rows if "located_fix" in s])
    stats([p for p in paired if fix(p["t"])["height_trusted"]])
    print("收紧至10米、15度")
    stats([p for p in paired if p["distance"] <= 10 and p["angle"] <= 15])


if __name__ == "__main__":
    main()
