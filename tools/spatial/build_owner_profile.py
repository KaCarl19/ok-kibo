"""从完整录制离线生成内置路线数值剖面。不读取运行日志，不导出图像。"""
import argparse
from functools import lru_cache
import json
import math
from pathlib import Path
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.kibo.visual_height import estimate
from src.kibo.route import _project
from tools.spatial.compare_owner_frames import angle, distance, load, recordings

DEST = Path(__file__).with_name("owner_profile_v1.json")


def measure_track(seq):
    """使用回放同款 640 宽光流。每个终点只取一对，优先约半秒的前飞。"""
    @lru_cache(16)
    def gray(i):
        frame = load(seq[i])
        return None if frame is None else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    def straight(p):
        flags = p["flags"]
        return (p["heading"] is not None and flags["mounted"] and not flags["landed"]
                and flags["keys"].get("W") and not any(a <= p["t"] <= b for a,b in p["spans"]))

    flying = list(map(straight, seq))
    for i, p in enumerate(seq):
        if not flying[i]:
            continue
        for j in sorted(range(max(0, i-10), i), key=lambda j: abs(p["t"]-seq[j]["t"]-.5)):
            q = seq[j]
            dt = p["t"] - q["t"]
            if not (.25 <= dt <= 1.3 and all(flying[j:i]) and
                    all(b["t"] - a["t"] <= .38 for a,b in zip(seq[j:i], seq[j+1:i+1]))):
                continue
            d = distance(p, q)
            direction = math.degrees(math.atan2(p["x"]-q["x"], q["y"]-p["y"]))
            if (not 1 <= d <= 35*dt or angle(direction, p["heading"]) > 25
                    or any(angle(s["heading"], p["heading"]) > 5 for s in seq[j:i])):
                continue
            if gray(j) is None or gray(i) is None:
                continue
            reading = estimate(gray(j), gray(i), d, crop_fraction=1.)
            if (reading and reading.confidence >= .5 and reading.horizon <= .52
                    and 0 < reading.meters <= 150):
                yield i, [p["x"], p["y"], round(reading.meters, 2)]
                break


def groups(seq, readings, lo, hi):
    """局部两侧有证据的孤低/高尖峰一律挖空。空洞和长间隔切段，不做外推。"""
    raw = [(i, p) for i, p in readings if lo <= i <= hi]
    result = []
    previous = None
    for k, (i, p) in enumerate(raw):
        neighbors = [q[2] for j,q in raw[max(0, k-3):k+4]
                     if j != i and abs(seq[j]["t"]-seq[i]["t"]) <= 1.2]
        if (not neighbors or min(abs(h-p[2]) for h in neighbors) > 5
                or abs(float(np.median(neighbors))-p[2]) > 6):
            previous = None
            continue
        if (previous is None or seq[i]["t"]-seq[previous]["t"] > .8
                or distance(seq[i], seq[previous]) > 8 or i-previous > 5
                or abs(result[-1][-1][2]-p[2]) > 6):
            result.append([])
        result[-1].append(p)
        previous = i
    return [g for g in result if len(g) >= 2 and any(p[:2] != g[0][:2] for p in g)]


def coverage(points, runs, scale):
    """沿折线按一米格计数。仅计投影到路线 8 米内的实际观测所在的米格。"""
    cum = [0.]
    for a,b in zip(points, points[1:]):
        cum.append(cum[-1]+math.dist(a,b))
    total = math.ceil(cum[-1]*scale)
    covered = set()
    for group in runs:
        for x,y,h in group:
            s,d,_ = _project(points, cum, (x,y))
            if d*scale <= 8:
                covered.add(min(total-1, int(s*scale)))
    return len(covered), total


def build(folder):
    owners = recordings(folder, {"fls","xysg"})
    out = []
    for region, count in (("fls",5), ("xysg",3)):
        seq = owners[region]
        if not seq or len(seq[0]["seq"]) != len(seq):
            raise ValueError("每区需要一份完整原始录制")
        xy = np.array([(p["x"], p["y"]) for p in seq])
        scale = seq[0]["scale"]
        readings = list(measure_track(seq))
        last = -1
        for n in range(1,count+1):
            name = f"full-{region}-{n:02}"
            route = json.loads((ROOT/f"assets/routes/full/{name}.json").read_bytes())
            points = [[p["x"],p["y"]] for p in route["waypoints"]]
            d = np.array([np.linalg.norm(xy-p, axis=1) for p in points])
            indices = d.argmin(axis=1)
            lo,hi = indices[0],indices[-1]
            if lo <= last or min(np.diff(indices)) < 0 or d.min(axis=1).max()*scale > 12:
                raise ValueError("录制与路线顺序不一致 " + name)
            last = hi
            runs = groups(seq, readings, lo, hi)
            out.append([points,runs])
            used,total = coverage(points, runs, scale)
            print(name, "保留/原始/定位", sum(map(len,runs)), sum(lo<=i<=hi for i,_ in readings),
                  hi-lo+1, "米格", used,total, f"{used/total:.2%}", flush=True)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("owner", type=Path)
    cv2.setNumThreads(1)
    data = build(parser.parse_args().owner)
    DEST.write_bytes((json.dumps(data, allow_nan=False, separators=(",",":"))+"\n").encode())
