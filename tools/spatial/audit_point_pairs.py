"""新芽第 3 段手飞对照。只统计可比证据，不从画面匹配直接推断离地高度。"""
import argparse
from collections import Counter
import json
from math import dist
from pathlib import Path

import cv2
import numpy as np

from src.kibo.route import _project
from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.spatial.compare_owner_frames import ROOT, angle, distance, load, recordings, texture
from tools.spatial.flight_comparison import baseline, observe, replay, valid


def nearby(frames, route, point, scale):
    """手飞没有航段号。仅用同图投影初筛，不假定地面同层。"""
    cum = [0.]
    for a, b in zip(route, route[1:]):
        cum.append(cum[-1]+dist(a, b))
    if not 1 <= point <= len(route):
        raise ValueError("航点超出范围")
    for f in frames:
        if (f.get("region") != "xysg" or f.get("leg", "3/3") != "3/3"
                or not valid(f) or not all(numeric(f[k]) for k in ("x", "y", "t", "heading"))):
            continue
        along, off, _ = _project(route, cum, (f["x"], f["y"]), point-4, point+3)
        if abs(along-cum[point-1])*scale <= 112 and off*scale <= 40:
            yield f


def pair_once(manual, flown):
    """按平距、朝向差、时刻排序后贪心配对。不得按匹配质量或测高结果重选画面。"""
    candidates = []
    for a in manual:
        for b in flown:
            if a["region"] != b["region"]:
                continue
            d, yaw = distance(a, b), angle(a["heading"], b["heading"])
            if d <= 8 and yaw <= 12:
                candidates.append((d, yaw, a, b))
    used = set()
    for d, yaw, a, b in sorted(candidates, key=lambda c: (c[0], c[1], c[2]["t"], c[3]["t"])):
        if a["path"] == b["path"] or a["path"] in used or b["path"] in used:
            continue
        used.update((a["path"], b["path"]))
        yield d, a, b


def continuation(f):
    """相邻帧要有直飞定位，拒绝跨过坏帧、时间断口、升降或放平。"""
    i = f["i"]+1
    if i >= len(f["seq"]):
        return None
    nxt = f["seq"][i]
    if f["path"] == nxt["path"] or not baseline(f, nxt):
        return None
    return nxt


def inspect_pairs(manual, flown):
    counts = Counter()
    anchors = set()
    cache, used = {}, set()
    for d, a, b in pair_once(manual, flown):
        counts["近邻"] += 1
        if d <= 3:
            counts["三米内"] += 1
        left, right = load(a), load(b)
        if left is None or right is None or np.array_equal(left, right):
            continue
        anchors.add(a["path"])
        counts["可读"] += 1
        ratio, _ = texture(cv2.cvtColor(left, cv2.COLOR_BGR2GRAY),
                           cv2.cvtColor(right, cv2.COLOR_BGR2GRAY))
        if ratio is not None:
            counts["地标匹配候选"] += 1
        aa, bb = continuation(a), continuation(b)
        if aa is None or bb is None:
            continue
        paths = {q["path"] for q in (a, aa, b, bb)}
        if len(paths) != 4 or paths & used:
            continue
        used.update(paths)
        counts["双侧连续"] += 1
        va, vb = observe(a, cache), observe(b, cache)
        if not va or not vb:
            continue
        counts["双侧光流有解"] += 1
        speed_a = distance(a, aa)/(aa["t"]-a["t"])
        speed_b = distance(b, bb)/(bb["t"]-b["t"])
        if (ratio is not None and d <= 3 and distance(aa, bb) <= 3
                and min(speed_a, speed_b) >= .8*max(speed_a, speed_b)
                and angle(aa["heading"], bb["heading"]) <= 12
                and all(numeric(x) for x in (va[0], va[2], vb[0], vb[2]))
                and max(va[0], va[2], vb[0], vb[2])-min(va[0], va[2], vb[0], vb[2]) <= .08):
            counts["待核地形层次"] += 1
    return counts, anchors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path, help="同一条路线的实跑目录，按时间顺序")
    parser.add_argument("--owner", type=Path, default=ROOT.parent/"ok-kibo-record/user_data/recorded_routes")
    parser.add_argument("--route", type=Path, help="各趟共同使用的新芽第 3 段路线")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    file = args.route or args.runs[0].parent.parent/"routes/full-xysg-03.json"
    path = [(p["x"], p["y"]) for p in json.loads(file.read_text("utf-8-sig"))["waypoints"]]
    scale = METERS_PER_PIXEL["xysg"]
    manual = recordings(args.owner, {"xysg"})["xysg"]
    flights = [replay(run, "xysg", scale) for run in args.runs]
    print("取前后 112 米、横偏不超过 40 米。近邻平距不超过 8 米，朝向差不超过 12 度。")
    for point in (33, 43):
        refs = list(nearby(manual, path, point, scale))
        common = []
        for i, flight in enumerate(flights, 1):
            counts, matched = inspect_pairs(refs, list(nearby(flight, path, point, scale)))
            common.append(matched)
            fields = ("近邻", "三米内", "可读", "地标匹配候选", "双侧连续", "双侧光流有解", "待核地形层次")
            print(f"第 {point} 点 第 {i} 趟", "，".join(f"{k} {counts[k]}" for k in fields))
        print("各趟共同匹配的手飞帧", len(set.intersection(*common)))
    print("同位置不保证同一地形层次。无有效样本时不能推断高度改善。")


if __name__ == "__main__":
    main()
