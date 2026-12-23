"""受阻前的离线配对探查。仅输出聚合，不使用图像分数选择对照。"""
import json
from bisect import bisect_left
from collections import Counter
from math import isfinite
from statistics import median

import cv2
import numpy as np


def clusters(events, gap=10):
    groups = []
    for t in sorted(events):
        if not groups or t - groups[-1][-1] > gap:
            groups.append([])
        groups[-1].append(t)
    return groups


def angle(a, b):
    return abs((a - b + 180) % 360 - 180)


def inspect_window(rows, times, start, max_gap=3):
    """收集所有可观察的失败原因；缺失值不推断为转向或场景切换。"""
    if start < 0:
        return [], {"negative"}
    part = rows[bisect_left(times, start):bisect_left(times, start+6)]
    if not part:
        return [], {"sparse"}
    flags = set()
    if len(part) < 2:
        flags.add("sparse")
    elif part[-1]["t"] - part[0]["t"] < 2:
        flags.add("short")
    first = part[0]
    def valid(v):
        return type(v) in (int, float) and isfinite(v)
    for row in part:
        if not row.get("located") or not row.get("region"):
            flags.add("location")
        if row.get("region") and first.get("region") and row["region"] != first["region"]:
            flags.add("region")
        for key in ("seg", "mounted"):
            if row.get(key) != first.get(key):
                flags.add(key)
        if type(row.get("frame")) is not int:
            flags.add("frame")
        if not valid(row.get("heading")):
            flags.add("heading")
        elif valid(first.get("heading")) and angle(first["heading"], row["heading"]) > 30:
            flags.add("turn")
    if any(b["t"]-a["t"] > max_gap for a, b in zip(part, part[1:])):
        flags.add("gap")
    return part, flags


def window(rows, times, start, max_gap=3):
    part, reasons = inspect_window(rows, times, start, max_gap)
    return None if reasons else part


def pairs(rows, events, counts, max_gap=3):
    times = [r["t"] for r in rows]
    if times != sorted(times) or not events:
        return
    controls = []
    for start in range(0, int(times[-1]) - 5 if times else 0, 6):
        if any(start-30 <= t <= start+36 for t in events):
            continue
        c = window(rows, times, start, max_gap)
        if c:
            controls.append(c)
    last = float("-inf")
    for group in clusters(events):
        t = group[0]
        previous, last = last, group[-1]
        if t < 18 or t - previous < 48:
            counts["early_or_recent"] += 1
            continue
        (p, near), (b, early) = (inspect_window(rows, times, t-offset, max_gap) for offset in (8, 18))
        blocked = near | early
        if blocked:
            counts["window"] += 1
            counts["both" if near and early else "near" if near else "early"] += 1
            counts.update("any:" + key for key in sorted(blocked))
            counts["set:" + "+".join(sorted(blocked))] += 1
            continue
        def matches(c):
            return (all(c[0].get(k) == p[0].get(k) for k in ("region", "mounted", "seg"))
                    and angle(c[0]["heading"], p[0]["heading"]) <= 45
                    and abs((c[-1]["t"]-c[0]["t"])-(p[-1]["t"]-p[0]["t"])) <= 1)
        if not matches(b):
            counts["baseline"] += 1
            continue
        choices = [i for i, c in enumerate(controls) if matches(c)]
        if not choices:
            counts["no_control"] += 1
            continue
        idx = min(choices, key=lambda i: abs(controls[i][0]["t"] - t))
        yield p, b, controls.pop(idx)


def motion(folder, part):
    images = []
    for row in part:
        path = folder / "frames" / ("%06d.jpg" % row["frame"])
        if not path.is_file():
            return None
        im = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
        if im is None:
            return None
        im = cv2.resize(im, (160, 90), interpolation=cv2.INTER_AREA)
        images.append(np.hstack((im[25:70, 12:56], im[25:70, 104:148])).astype(float))
    # 使用全部相邻帧，避免首尾恰好相同掩盖中途变化。
    return median(float(np.mean(abs(a-b)))/(y["t"]-x["t"])
                  for a,b,x,y in zip(images, images[1:], part, part[1:]))


def main(max_gap=3):
    from build_testset import RUNS
    counts = Counter()
    results = []
    for base in RUNS:
        for path in sorted(base.glob("*/log.jsonl")):
            rows, events = [], []
            with path.open(encoding="utf8") as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        counts["broken_runs"] += 1
                        events = []
                        break
                    if "frame" in row:
                        rows.append(row)
                    if row.get("type") == "route_obstacle":
                        events.append(row["t"])
            if not events:
                continue
            counts["events"] += len(events)
            counts["clusters"] += len(clusters(events))
            scores = []
            for triple in pairs(rows, events, counts, max_gap):
                values = [motion(path.parent, part) for part in triple]
                if None in values:
                    counts["decode"] += 1
                    continue
                scores.append(values)
            if scores:
                counts["pairs"] += len(scores)
                results.append(np.median(scores, axis=0))
    print(dict(counts), "runs", len(results))
    if results:
        p,b,c = np.array(results).T
        print("median event/earlier/control", np.median(results, axis=0).round(3))
        print("runs event<control, earlier<control, event<earlier", sum(p<c), sum(b<c), sum(p<b))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-gap", type=int, choices=(3, 4), default=3,
                        help="对三个窗口统一设置最大采样间隔（秒），4 仅用于敏感性分析")
    main(parser.parse_args().max_gap)
