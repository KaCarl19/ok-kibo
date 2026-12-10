"""只读回放旧版录像。时间窗口命中是代理指标，不是真值标注。"""
import argparse
from bisect import bisect_right
import json
from pathlib import Path
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]
from bsm.render import METERS_PER_PIXEL
from src.kibo.wall_sense import WallSense, thumbnail
from tools.collision_report import kind_of


def evaluate(folder, until=None):
    rows = []
    for line in (folder / "log.jsonl").read_bytes().splitlines():
        try:
            row = json.loads(line)
            if until is None or row["t"] <= until:
                rows.append(row)
        except ValueError:
            continue
    labels = [(r["t"], kind_of(str(r["event"]))) for r in rows if "event" in r]
    targets = [(t, k) for t, k in labels if k in {"受阻爬升", "后退绕行", "被困"}]
    times = [t for t, _ in targets]
    sense = WallSense()
    leads = {}
    observable = set()
    normal = false = pairs = missing = 0
    unclear = flying = 0
    last_key = None
    for r in rows:
        if "event" in r:
            sense.reset()
            continue
        if "frame" not in r:
            continue
        key = (r.get("region"), r.get("seg"), r.get("target"))
        if key != last_key:
            sense.reset()
        last_key = key
        if (r.get("mounted") is not True or not r.get("located") or key[0] not in METERS_PER_PIXEL
                or any(r.get(k) is None for k in ("x", "y", "heading", "frame"))):
            sense.reset()
            continue
        path = folder / "frames" / f"{r['frame']:06d}.jpg"
        image = cv2.imread(str(path))
        if image is None:
            missing += 1
            sense.reset()
            continue
        t = r["t"]
        old = sense.previous
        hit = sense.update(thumbnail(image), t, r["x"], r["y"], METERS_PER_PIXEL[key[0]], r["heading"])
        if all(abs(t-et) > 4 for et, kind in labels if kind):
            flying += 1
            unclear += hit == "看不清"
        hit = hit is True
        if old is None or not .08 <= t-old[1] <= 2.5 or abs((r["heading"]-old[4]+180)%360-180) > 8:
            continue
        pairs += 1
        idx = bisect_right(times, t)
        if idx < len(times) and times[idx]-t <= 4:
            observable.add(idx)
            if hit:
                leads.setdefault(idx, times[idx]-t)
        elif all(abs(t-et) > 4 for et, kind in labels if kind):
            normal += 1
            false += int(hit)
    values = list(leads.values())
    return {"正常代理帧": flying, "正常代理看不清": unclear, "快照截止秒": max((r["t"] for r in rows), default=0),
            "事件数": len(times), "窗口有可比较帧对": len(observable),
            "提前命中": len(values), "提前秒数": [round(v, 2) for v in values],
            "召回率%": round(100*len(values)/len(times), 2) if times else None,
            "提前量中位数": round(float(np.median(values)), 2) if values else None,
            "可比较帧对": pairs, "正常代理帧对": normal, "误报帧对": false,
            "代理误报率%": round(100*false/normal, 2) if normal else None, "缺图": missing}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--until", type=float, help="只统计相对时间不超过指定秒数的记录")
    parser.add_argument("--frames", nargs="+", type=int, default=[], help="单独检查指定帧的可见背景")
    args = parser.parse_args()
    for run in args.runs:
        for index in args.frames:
            frame = cv2.imread(str(run / "frames" / f"{index:06d}.jpg"))
            sample = thumbnail(frame)
            verdict = WallSense().update(sample, 0, 0, 0, 1, None)
            print(index, f"{1-np.ma.getmaskarray(sample).mean():.1%}", "看不清" if verdict == "看不清" else "可分析")
        print(run.name, json.dumps(evaluate(run, args.until), ensure_ascii=False))
