"""离线方向差审计。只输出跨趟统计，不访问游戏，不把历史相关性当作物理因果。"""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from statistics import median

# 与 apmap/bsm/render.py 同口径，独立工作树无需地图资源。
SCALE = {"xysg": 2100 / 8192, "fls": 2500 / 8192}
# Matcher.peaks 的精定位层 factor=2，输出坐标乘回区域像素。
GRID_PX = 2
BINS = (0, 1, 2, 3, 4, 6, 8, 12, 20, math.inf)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def gap(a, b):
    return abs((a - b + 180) % 360 - 180)


def direction(dx, dy):
    """与 route.bearing 一致，北为零，顺时针为正。"""
    return math.degrees(math.atan2(dx, -dy)) % 360 if dx or dy else None


def budget(scale, extra_px=0):
    """每端每轴最多半格（±1 区域像素），另加每端有界的径向误差。"""
    if not (number(scale) and scale > 0 and number(extra_px) and extra_px >= 0):
        raise ValueError("无效尺度或误差界")
    return (GRID_PX * math.sqrt(2) + 2 * extra_px) * scale


def bound(metres, scale, extra_px=0):
    radius = budget(scale, extra_px)
    if not number(metres) or metres <= radius:
        return None
    return math.degrees(math.asin(radius / metres))


def minimum(scale, angle=10, extra_px=0):
    if not number(angle) or not 0 < angle < 90:
        raise ValueError("角度容差需在 0 与 90 度之间")
    return budget(scale, extra_px) / math.sin(math.radians(angle))


def sample_check(metres, delta, scale):
    """若真实位移沿朝向，两端至少还需多少额外误差才可能解释观测。"""
    if not number(delta) or not 0 <= delta <= 180:
        raise ValueError("无效方向差")
    limit = bound(metres, scale)
    if limit is None:
        return None
    minimum_error = metres * math.sin(math.radians(min(delta, 90)))
    return dict(rounding_max_deg=round(limit, 3),
                beyond_rounding_m=round(max(0, minimum_error - budget(scale)), 3),
                min_10deg_m=round(minimum(scale), 3),
                min_10deg_extra_1px_m=round(minimum(scale, extra_px=1), 3))


def diagnose(points, headings, reference, *, still=False):
    """有独立机体朝向与高精度位置的合成对照。参考行是 (x, y, 机体角)。
    各角度对应到达该点的区间。不能用同源小地图读数充当参考。
    """
    if (not reference or len(points) < 4 or len(points) != len(headings)
            or len(points) != len(reference) or not all(map(number, headings))
            or not all(len(p) == 2 and all(map(number, p)) for p in points)
            or not all(len(r) == 3 and all(map(number, r)) for r in reference)):
        return "证据不足"
    if still:
        if any(math.dist(reference[0][:2], r[:2]) > 1e-6 for r in reference):
            return "证据不足"
        return "静止抖动" if any(p != points[0] for p in points) else "静止"
    moves = [direction(b[0]-a[0], b[1]-a[1]) for a, b in zip(reference, reference[1:])]
    if None in moves:
        return "证据不足"
    body = [r[2] for r in reference]
    drift = [gap(v, h) for v, h in zip(moves, body[1:])]
    sync = [gap(v, h) for v, h in zip(headings[1:], body[1:])]
    delayed = [gap(v, h) for v, h in zip(headings[1:], body[:-1])]
    if any(v % GRID_PX or abs(v-u) > GRID_PX / 2 + 1e-6
           for p, r in zip(points, reference) for v, u in zip(p, r)):
        return "证据不足"
    if max(drift) <= 2 and median(sync) >= 10 and max(delayed) <= 2:
        turns = [(b-a) % 360 for a,b in zip(body, body[1:])]
        # 匀速转向的固定夹角也能拟合一帧滞后，缺少变速对照时拒判。
        if any(gap(turns[0], t) > 5 for t in turns[1:]):
            return "朝向滞后一帧"
    if max(sync) <= 2 and min(drift) >= 10:
        return "持续侧移"
    if max(sync) <= 2 and max(drift) <= 2:
        return "仅取整" if any(tuple(p) != tuple(r[:2]) for p, r in zip(points, reference)) else "一致"
    return "证据不足"


def pairs(rows, rejected):
    """相邻的飞行采样，不拼接跳点、冻结、缺失或动作边界。只筛前进意图。"""
    prev = None
    for r in rows:
        if (not isinstance(r, dict) or any(k in r for k in
                ("event", "probe", "camera_dy", "level_down_px", "cruise_descent_held"))
                or r.get("located") is False or r.get("mounted") is False):
            prev = None
            continue
        if r.get("type") != "flight":
            if "w" in r or (prev and "frame" in r and r.get("region") != prev["region"]):
                prev = None
            continue
        if (r.get("region") not in SCALE
                or any(r.get(k) is not True for k in ("w", "position_present", "located_fix"))
                or any(r.get(k) is not False for k in ("space", "ctrl"))
                or not all(number(r.get(k)) for k in ("t", "x", "y", "observed_heading", "owner_pitch_px"))
                or r["t"] < 0):
            prev = None
            continue
        a, prev = prev, r
        if not a or a["region"] != r["region"] or a["owner_pitch_px"] != r["owner_pitch_px"]:
            continue
        dt = r["t"] - a["t"]
        dx, dy = r["x"] - a["x"], r["y"] - a["y"]
        length = math.hypot(dx, dy) * SCALE[r["region"]]
        if not 0 < dt <= 1.6 or length > 35 * dt or length == 0:
            rejected["时间、冻结或跳点"] += 1
            prev = None
            continue
        if gap(a["observed_heading"], r["observed_heading"]) > 8:
            rejected["转向"] += 1
            continue
        d = direction(dx, dy)
        yield r["region"], length, gap(d, r["observed_heading"]), gap(d, a["observed_heading"])


def percentile95(values):
    return sorted(values)[math.ceil(len(values) * .95) - 1]


def summarize(paths):
    """各桶的 P95 为经验分位数。相邻样本相关，另报各趟的最差 P95。"""
    buckets = defaultdict(lambda: defaultdict(list))
    rejected = Counter()
    used = 0
    for i, path in enumerate(paths):
        with path.open(encoding="utf-8-sig") as stream:
            rows = (json.loads(line) for line in stream if line.strip())
            found = False
            for region, m, end, start in pairs(rows, rejected):
                found = True
                j = next(j for j, stop in enumerate(BINS[1:]) if m < stop)
                buckets[region, j][i].append((end, start))
            used += int(found)
    report = []
    for (region, j), runs in sorted(buckets.items()):
        ends, starts = zip(*(pair for run in runs.values() for pair in run))
        per_run = [percentile95([x for x, _ in run]) for run in runs.values() if len(run) >= 20]
        worst = max(per_run) if per_run else None
        report.append(dict(region=region, metres=f"{BINS[j]}-{BINS[j+1]}", n=len(ends),
                           runs=len(runs), p50=round(median(ends), 2), p95=round(percentile95(ends), 2),
                           start_p95=round(percentile95(starts), 2), runs20=len(per_run),
                           worst95=round(worst, 2) if per_run else None,
                           within10=sum(d <= 10 for d in ends),
                           candidate=(len(per_run) >= 3 and worst <= 10 and percentile95(ends) <= 10
                                      and BINS[j] >= minimum(SCALE[region]))))
    return dict(usable_runs=used, rejected=dict(rejected), bins=report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    args = parser.parse_args()
    files = sorted(args.runs.glob("*/log.jsonl"))
    if not files:
        parser.error("无可用的航段记录")
    print(json.dumps({k: sample_check(1.73, 33.19, v) for k, v in SCALE.items()}))
    print(json.dumps(summarize(files), ensure_ascii=False))
