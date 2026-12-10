"""只读回放；历史记录的替代信号与统计口径见输出说明。"""
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.kibo.route import FlightHeight, VISUAL_SCALE, angle_diff
from src.kibo.terrain import approved
from apmap.bsm.render import METERS_PER_PIXEL


def old_trust(f, now, valid, level, raw):
    if not valid or f.ground_time is None:
        return False
    recent = [v for t, v in raw[-5:] if 0 <= now-t <= 6]
    if len(recent) >= 3 and median(recent) > max(80, 2*f.height):
        return False
    if f.ground_level is None:
        return (now-f.ground_time <= 25 or
                (len(recent) >= 3 and abs(median(recent[-3:])-f.height) < min(15, .3*f.height)))
    return level != 255 and abs(level-f.ground_level) <= 1 and now-f.ground_time <= 120


def replay(path):
    counts = defaultdict(Counter)
    f = FlightHeight()
    region = seg = heading = last_heading = prev = None
    last_climb = -math.inf
    ground = horizon = None
    raw, pending, speeds = [], [], []
    # 用打开时的文件长度固定活动日志末尾。
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        stream.seek(0)
        while stream.tell() < end:
            line = stream.readline(end-stream.tell())
            if not line.endswith(b"\n"):
                break
            r = json.loads(line)
            now = r["t"]
            if "seg" in r:
                match = re.search(r"(\d+/\d+)", str(r["seg"]))
                label = match[1] if match else "未标段"
                if seg != label or region != r["region"]:
                    f, prev, raw, pending, speeds = FlightHeight(), None, [], [], []
                    last_climb = -math.inf
                    ground = horizon = last_heading = None
                seg, region, heading = label, r["region"], r.get("heading")
            climb = r.get("event") == "起飞爬升开始"
            if (climb and now-last_climb > 8) or r.get("calibration_event") == "landed":
                ground = now
                raw, pending, speeds = [], [], []
                prev = None
            if climb:
                last_climb = now
            if "horizon" in r:
                horizon = ((now, r["horizon"]) if r["horizon_confidence"] >= .65
                           and not r.get("camera_dy") else None)
            if "visual_height" in r:
                v = r["visual_height"]
                raw.append((now, v))
                raw = raw[-5:]
                row = r.get("visual_horizon")
                if row is None and horizon and 0 <= now-horizon[0] <= 6:
                    row = horizon[1]
                f.record_visual(now, v, r["visual_confidence"], row)
                pending.append((now, v*VISUAL_SCALE))
            if "height_trusted" not in r or r["region"] not in ("fls", "xysg"):
                continue
            reg = r["region"]
            valid = r["located_fix"]
            grid = approved(reg)
            xy = r["x"], r["y"]
            level = grid.point(*xy)[0] if grid and valid else 255
            if ground is not None:
                f.record_ground_level(valid, level)
                f.ground_time, ground = ground, None
            if not valid:
                f.last_bad_fix = now
            f.height = r["height"]
            straight = (valid and r["w"] and not r["ctrl"] and not r["space"] and
                        heading is not None and last_heading is not None and
                        abs(angle_diff(heading, last_heading)) <= 4)
            speeds = [(t, v) for t, v in speeds if now-t <= 10]
            scale = METERS_PER_PIXEL[reg]
            f.track_speed(now, xy, scale, median(v for _, v in speeds) if speeds else None, straight)
            if prev and straight and 0 < now-prev[0] <= 2:
                v = math.dist(xy, prev[1])*scale/(now-prev[0])
                if 0 < v <= 35:
                    speeds.append((now, v))
            prev = (now, xy) if straight else None
            last_heading = heading
            eligible = f.height is not None and (grid is None or f.ground_level is not None)
            old = eligible and old_trust(f, now, valid, level, raw)
            new = eligible and f.observed_height(now, valid, level) is not None
            c = counts[reg, seg if region == reg and seg else "未标段"]
            high = sum(0 <= now-t <= 6 and v > 70 for t,v in pending)
            c.update(rows=1, logged=int(r["height_trusted"]), old=int(old), new=int(new),
                     fp=high if new else 0, added_fp=high if new and not old else 0)
            pending.clear()
    return counts


def main():
    print("| 区域 | 运行 | 段 | 判定行 | 实录可信 | v5 回放 | v6 回放 | 变化(百分点) | FP代理(条) | 其中新增放行 |")
    print("|---|---|---|---:|---:|---:|---:|---:|---:|---:|")
    totals = defaultdict(Counter)

    def show(region, run, seg, c):
        pct = 100/c["rows"]
        print(f"| {region} | {run} | {seg} | {c['rows']} | {c['logged']*pct:.1f}% | "
              f"{c['old']*pct:.1f}% | {c['new']*pct:.1f}% | {(c['new']-c['old'])*pct:+.1f} | {c['fp']} | {c['added_fp']} |")

    for path in sorted((ROOT/"user_data/runs").glob("2026120[89]*/log.jsonl")):
        for (region, seg), c in replay(path).items():
            show(region, path.parent.name, seg, c)
            totals[region].update(c)
    for region, c in sorted(totals.items()):
        show(region, "合计", "全部", c)


if __name__ == "__main__":
    main()
