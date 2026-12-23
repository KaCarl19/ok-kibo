"""只读复核新芽跨趟直飞估高。四秒为可能的光流取帧范围，不能据此确认实际帧对。"""
import argparse
import json
from bisect import bisect_right
from collections import Counter
from pathlib import Path
from statistics import median

from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.spatial.audit_height_windows import camera_overlap, camera_spans
from tools.spatial.segment_audit import (
    SEGMENT, _bearing, _distance, angle, height_passes, snapshot, split, straight_readings,
)


def split_probe_metadata(rows):
    """密帧由后台写入，原图时刻还会取整。只将纯附件时间单列，绝不重排控制和定位。"""
    sequence, probes = [], []
    for row in rows:
        t = row.get("t")
        if not numeric(t) or t < 0:
            raise ValueError("航段时间无效")
        if set(row) == {"t", "probe_frame"} and isinstance(row["probe_frame"], str):
            probes.append(t)
        elif (set(row) == {"t", "probe_burst", "frames"} and isinstance(row["probe_burst"], str)
              and isinstance(row["frames"], list)):
            probes.append(t)
        else:
            if sequence and t < sequence[-1]["t"]:
                raise ValueError("航段时间倒序")
            sequence.append(row)
    return sequence, probes


def history(rows, region, scale, *, decisions=None, probe_times=()):
    """在原直飞筛选之上，排除最多四秒内可见的动作混杂。报告首个排除原因。"""
    if not numeric(scale) or scale <= 0:
        raise ValueError("比例尺无效")
    rows, attachments = split_probe_metadata(rows)
    attachments.extend(probe_times)
    times = [r["t"] for r in rows]
    for row in rows:
        if "visual_height" in row and row.get("visual_gated", "unknown") is None:
            if not all(numeric(row.get(k)) for k in ("visual_height", "visual_confidence", "visual_horizon")):
                raise ValueError("有效测高字段不完整")
    cameras = camera_spans(rows)
    indices = [i for i, r in enumerate(rows) if "w" in r]
    controls = [times[i] for i in indices]
    seen = Counter(r["t"] for r in rows if "visual_height" in r)

    def reject(v):
        t = v["t"]
        if seen[t] != 1:
            return "同刻多读数"
        first = bisect_right(controls, t-4.01)-1
        if first < 0 or t-4.01-controls[first] > 1.6:
            return "前史不足"
        end = bisect_right(controls, t)
        if end < len(controls) and (end == 0 or controls[end]-t < t-controls[end-1]):
            end += 1
        start, finish = controls[first], max(t, controls[end-1])
        window = rows[indices[first]:bisect_right(times, finish)]
        if any(SEGMENT.match(r.get("event") or "") for r in window):
            return "航段边界"
        if any(r.get("space") or r.get("ctrl") or r.get("probe") for r in window):
            return "升降或下探"
        # 附件不是按键证据。靠近下探截图的时间窗单独排除，避免异步落盘掩盖动作。
        if any(start-.01 <= at <= finish+.01 for at in attachments):
            return "下探截图邻近"
        if camera_overlap(cameras, start, finish):
            return "调平或恢复俯角"
        fixes = [r for r in window if "w" in r]
        if any(r.get("region", region) != region or r.get("located") is False
               or r.get("mounted") is False for r in window):
            return "画面状态变化"
        if any(r["w"] is not True or r.get("located_fix") is not True
               or r.get("position_present") is not True or r.get("region") != region
               or not all(numeric(r.get(k)) for k in ("x", "y")) for r in fixes):
            return "前进或定位中断"
        if any(not numeric(r.get("owner_pitch_px")) or r["owner_pitch_px"] != fixes[0]["owner_pitch_px"]
               for r in fixes):
            return "俯角指令变化或缺失"
        for a, b in zip(fixes, fixes[1:]):
            dt = b["t"]-a["t"]
            if not 0 < dt <= 1.6 or not .1 <= _distance(a, b, scale) <= 35*dt:
                return "位置不连续"
            if angle(_bearing(a, b), v["bearing"]) > 12:
                return "航向变化"
        return None

    kept, reasons = [], Counter()
    for v in straight_readings(rows, region, scale):
        why = reject(v)
        if decisions is not None:
            decisions.append((v, why))
        if why:
            reasons[why] += 1
        else:
            kept.append(v)
    return kept, reasons


def comparable(left, right, scale):
    """先筛位置、位移方向和地平线，再按最近距离一对一配对。"""
    candidates = sorted((_distance(a, b, scale), i, j)
                        for i, a in enumerate(left) for j, b in enumerate(right)
                        if angle(a["bearing"], b["bearing"]) <= 12
                        and abs(a["pitch"]-b["pitch"]) <= .08
                        and _distance(a, b, scale) <= 8)
    used_a, used_b, delta = set(), set(), []
    for _, i, j in candidates:
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            delta.append(right[j]["meters"]-left[i]["meters"])
    return len(delta), round(median(delta), 1) if delta else None


def focused(rows, path, point, scale, *, lo=33., hi=71.):
    """仅在同一次完整穿越的首末定位之间筛选，区分读数缺失、混合动作与未穿越。"""
    decisions = []
    rows, probes = split_probe_metadata(rows)
    history(rows, "xysg", scale, decisions=decisions, probe_times=probes)
    passes = height_passes(rows, "xysg", scale, path, point, lo=lo, hi=hi, with_context=True)
    reports = []
    for visit in passes:
        start, end = visit["context"]["fix_interval"]
        # 不重复使用也可能落在另一次穿越边缘的同刻读数。
        local = [(v, why) for v, why in decisions if start < v["t"] < end]
        reports.append(dict(valid=visit["valid"], straight=len(local),
                            rejected=dict(Counter(why for _, why in local if why)),
                            samples=[v for v, why in local if why is None]))
    return reports


def report_points(runs, routes, scale):
    for leg, points in (("2/3", (3, 4, 76)), ("3/3", (33, 43))):
        route = routes / f"full-xysg-0{leg[0]}.json"
        waypoints = json.loads(route.read_text(encoding="utf-8-sig"))["waypoints"]
        path = [(v["x"], v["y"]) for v in waypoints]
        for point in points:
            groups = [focused(run.get(("xysg", leg), []), path, point, scale) for run in runs]
            print(leg, f"第 {point} 点后 33–71 米")
            for name, visits in zip(("基线", "本趟"), groups):
                if not visits:
                    print(name, "未确认完整穿越")
                for i, visit in enumerate(visits, 1):
                    print(name, "穿越", i, "区间估高", visit["valid"],
                          "区间内直飞", visit["straight"], "严筛保留", len(visit["samples"]),
                          "首个排除原因", visit["rejected"])
            # 多次穿越可能包含补飞或掉头，不自行选取最有利的配对。
            if all(len(group) == 1 for group in groups):
                count, delta = comparable(groups[0][0]["samples"], groups[1][0]["samples"], scale)
                print("同窗可比", count, "估高差中位数", delta if count else "证据不足")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs=2, help="依次提供基线和本趟目录")
    parser.add_argument("--routes", type=Path, help="两趟共用的新芽分段目录，路线不同请勿共用")
    args = parser.parse_args()
    paths = args.runs
    if paths[0].resolve() == paths[1].resolve():
        parser.error("需要两趟不同的记录")
    runs = [split(snapshot(path/"log.jsonl")) for path in paths]
    scale = METERS_PER_PIXEL["xysg"]
    for leg in ("2/3", "3/3"):
        checked = []
        for name, run in zip(("基线", "本趟"), runs):
            samples, rejected = history(run.get(("xysg", leg), []), "xysg", scale)
            checked.append(samples)
            print(leg, name, "保留", len(samples), "首个排除原因", dict(rejected))
        count, change = comparable(*checked, scale)
        print("配对", count, "估高差中位数", change if count else "无可比读数")
    if args.routes:
        report_points(runs, args.routes, scale)
    print("仅作复核筛选。无法证明同一地形层、精确俯仰或真实离地高度。")


if __name__ == "__main__":
    main()

