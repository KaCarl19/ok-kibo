"""从主人手飞录制的画面算出离地高度曲线，写进整图路线的 heights 字段（回放时按主人高度补升/补降）。

用法：python tools/owner_heights.py <录制 JSON> <帧文件夹> <路线 JSON ...> [--m-per-px 0.3052]
只读录制和帧，改写给出的路线文件。视觉测高与跑图时相同（src/kibo/visual_height.estimate）。"""
import argparse
import bisect
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo.visual_height import estimate  # noqa: E402
from apmap.bsm.render import METERS_PER_PIXEL  # noqa: E402

STEP = 4      # 帧对间隔（帧），录制约 0.13 秒一帧 → 约 0.5 秒
STRIDE = 2    # 每隔几帧取一对
NEAR_M = 40.  # 读数离路线多远以内才写进这条路线


def held_spans(events, keys=("Space", "Ctrl")):
    """按住空格/Ctrl 的时段（前后放宽），这时在升降，光流测高不准。"""
    spans, down = [], {}
    for t, key, pressed in sorted(events, key=lambda e: e[0]):
        if key not in keys:
            continue
        if pressed:
            down.setdefault(key, t)
        elif key in down:
            spans.append((down.pop(key) - .3, t + .5))
    return spans


def profile(recording, frames, m_per_px):
    base = recording.with_suffix("")
    track = json.loads(Path(f"{base}.track.json").read_text(encoding="utf-8"))["samples"]
    events = json.loads(Path(f"{base}.keys.json").read_text(encoding="utf-8")).get("events", [])
    spans = held_spans(events)
    located = [s for s in track if s.get("located")]
    times = [s["t"] for s in located]
    files = sorted(frames.glob("*.jpg"))
    stamps = [float(f.stem) for f in files]

    def where(t):
        i = bisect.bisect_left(times, t)
        near = [located[j] for j in (i - 1, i) if 0 <= j < len(located)]
        if not near:
            return None
        s = min(near, key=lambda s: abs(s["t"] - t))
        return (s["x"], s["y"]) if abs(s["t"] - t) < .3 else None

    def gray(path):
        image = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
        return cv2.cvtColor(cv2.resize(image, (640, 360), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)

    out = []
    for i in range(0, len(files) - STEP, STRIDE):
        t0, t1 = stamps[i], stamps[i + STEP]
        a, b = where(t0), where(t1)
        if not a or not b or any(s < t1 and e > t0 for s, e in spans):
            continue
        distance = math.dist(a, b) * m_per_px
        if not 1 <= distance <= 35 * (t1 - t0):
            continue
        reading = estimate(gray(files[i]), gray(files[i + STEP]), distance, crop_fraction=1.)
        if reading is not None and math.isfinite(reading.meters):
            out.append(dict(x=round(a[0], 1), y=round(a[1], 1), m=round(float(reading.meters), 1)))
    return out


def line_distance(points, xy):
    best = math.inf
    for a, b in zip(points, points[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        size = dx * dx + dy * dy
        t = min(1., max(0., ((xy[0] - a[0]) * dx + (xy[1] - a[1]) * dy) / size)) if size else 0.
        best = min(best, math.dist((a[0] + t * dx, a[1] + t * dy), xy))
    return best


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("frames", type=Path)
    parser.add_argument("routes", type=Path, nargs="+")
    parser.add_argument("--m-per-px", type=float)
    args = parser.parse_args()
    region = json.loads(args.recording.read_text(encoding="utf-8")).get("region")
    scale = args.m_per_px or METERS_PER_PIXEL[region]
    readings = profile(args.recording, args.frames, scale)
    print(f"{len(readings)} 个主人离地读数")
    for path in args.routes:
        data = json.loads(path.read_text(encoding="utf-8"))
        points = [(w["x"], w["y"]) for w in data["waypoints"]]
        data["heights"] = [r for r in readings if line_distance(points, (r["x"], r["y"])) * scale <= NEAR_M]
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{path.name}: {len(data['heights'])} 个")


if __name__ == "__main__":
    main()
