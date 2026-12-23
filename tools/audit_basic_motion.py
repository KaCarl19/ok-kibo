"""用实跑日志筛查基础动作疑点。仅输出聚合，不产生按键或自动验收结论。"""
from collections import Counter
from math import hypot, isfinite
from pathlib import Path
import json
import sys

from apmap.bsm.render import METERS_PER_PIXEL


def numeric(x):
    return type(x) in (int, float) and isfinite(x)


def audit(rows, observe=None):
    """仅检查同区连续前进或松开后的首段静止意图。单独取 frame 的位置，避免复用 flight 的坐标。"""
    counts = Counter()
    points = []
    current = last = None
    released = False
    segment = None

    def reset():
        nonlocal current, last, released, segment
        points.clear()
        current = last = segment = None
        released = False

    for row in rows:
        if not isinstance(row, dict):
            reset()
            continue
        frame = "frame" in row
        command = row.get("type") == "flight" and "w" in row
        if not frame and not command:
            if ("event" in row or row.get("probe") or "level_down_px" in row
                    or "camera_dy" in row or "cruise_descent_held" in row):
                reset()
            continue
        t, region = row.get("t"), row.get("region")
        if not numeric(t) or t < 0 or region not in METERS_PER_PIXEL:
            reset()
            continue
        if last is not None and (region != current[0] or not 0 <= t - last <= 1.0):
            reset()
        if command:
            if (row.get("located_fix") is not True or type(row.get("w")) is not bool
                    or row.get("space") is not False or row.get("ctrl") is not False):
                reset()
                continue
            key = (region, row["w"])
            if current != key:
                released = bool(current and current[1] and not key[1])
                counts["松键意图转换"] += int(released)
                points.clear()
                current = key
            last = t
            continue
        if (not current or row.get("located") is not True or row.get("mounted") is not True
                or not numeric(row.get("x")) or not numeric(row.get("y")) or not row.get("seg")):
            reset()
            continue
        if segment is not None and row["seg"] != segment:
            reset()
            continue
        segment = row["seg"]
        if points and not 0 < t - points[-1][0] <= 2:
            reset()
            continue
        if not current[1] and not released:
            continue
        points.append((t, row["x"], row["y"], row))
        if len(points) < 3 or t - points[0][0] < 2:
            continue
        # 最大偏移避免绕回原点被误判为一直没动。窗口互不共享位置帧。
        _, x, y, _ = points[0]
        excursion = max(hypot(xx-x, yy-y) for _, xx, yy, _ in points) * METERS_PER_PIXEL[region]
        if observe:
            observe(current[1], [p[3] for p in points], excursion)
        if current[1]:
            counts["前进窗"] += 1
            counts["前进偏移不足1米"] += int(excursion < 1)
        else:
            counts["松键窗"] += 1
            counts["松键后偏移超过3米"] += int(excursion > 3)
            released = False
        points.clear()
    return counts


def load(path):
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            try:
                yield json.loads(line)
            except ValueError:
                yield None


if __name__ == "__main__":
    result = audit(load(Path(sys.argv[1]) / "log.jsonl"))
    for key in ("前进窗", "前进偏移不足1米", "松键意图转换", "松键窗", "松键后偏移超过3米"):
        print(key, result[key])
