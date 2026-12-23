"""本机只读复核新芽第 3 段。相邻区间单独统计，不能用前后的高度推算中间。"""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re

import cv2
import numpy as np

from src.kibo.visual_height import estimate
from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.spatial.segment_audit import command_copy, height_passes, snapshot, split, windows


def pair_index(directory, run):
    """元数据由本趟录制器按单调时钟记录，禁止按文件修改时间关联。"""
    for path in directory.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("run") == run:
            yield path, data


def replay_pair(path, data):
    if data.get("usable") is False:
        return "原条件未满足"
    dt, distance = data["dt"], data.get("distance")
    if (not all(data.get(k) is True for k in ("usable", "leveled", "mounted", "heading_stable",
                                               "baseline_qualified", "current_qualified"))
            or not numeric(distance) or not 1 <= distance <= 35*dt):
        return "条件缺失或矛盾"
    try:
        frames = []
        for tail in ("_a.png", "_b.png"):
            file = path.with_name(path.stem+tail)
            if file.is_symlink():
                return "图像不可用"
            buf = np.fromfile(file, np.uint8)
            im = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED) if buf.size else None
            if im is None or im.ndim != 2 or im.dtype != np.uint8 or im.shape[1] != 640:
                return "图像不可用"
            frames.append(im)
        first, second = frames
        if first.shape != second.shape or np.array_equal(first, second):
            return "画面不匹配或重复"
        reading = estimate(first, second, distance, crop_fraction=1.)
    except (OSError, cv2.error):
        return "图像不可用"
    return "离线拟合有解" if reading is not None else "离线拟合无解"


def camera_spans(rows):
    """放平落盘早于恢复俯角。只用同轮后续提示扩展帧对排除区间，不延长放平计时。"""
    spans = []
    last_fix = active = None
    for row in rows:
        t = row.get("t")
        if "w" in row:
            active = None
            last_fix = t if numeric(t) else None
        if "level_down_px" in row:
            active = None
            if not numeric(t):
                continue
            elapsed = row.get("level_elapsed_s")
            begin = t-elapsed if numeric(elapsed) and 0 < elapsed <= t+.005 else None
            # 无耗时则整段先排除，不估计重叠秒数。
            fallback = last_fix if last_fix is not None and last_fix <= t else 0.
            active = dict(start=begin, end=t, exclude_from=begin if begin is not None else fallback,
                          exclude_to=t, pitch=False)
            spans.append(active)
        elif (active and numeric(t) and t >= active["end"]
              and re.fullmatch(r"按录制时的视角低头 -?\d+ 像素", row.get("event", ""))):
            active.update(exclude_to=t, pitch=True)
    return spans


def camera_overlap(spans, start, stop):
    """按百分秒日志精度保守取交集并合并重叠部分。只报告重叠，不推断其余时间。"""
    relevant = [v for v in spans if v["exclude_from"] <= stop+.01 and v["exclude_to"] >= start-.01]
    if not relevant:
        return None
    total = 0.
    edge = start+.005
    for v in sorted((s for s in relevant if s["start"] is not None), key=lambda s: s["start"]):
        left, right = max(edge, v["start"]+.005), min(stop, v["end"])-.005
        total += max(0., right-left)
        edge = max(edge, right)
    # 先消除大时间戳相减带来的浮点尾差，避免同一段平移后少算百分之一秒。
    return dict(overlap=math.floor(round(total*100, 7))/100, unknown=any(v["start"] is None for v in relevant),
                pitch=any(v["pitch"] and start <= v["exclude_to"] <= stop for v in relevant))


def pair_summary(pairs, interval, *, cameras=()):
    """录制定位时间保留两位小数。只复算两端确定落在该次穿越内的帧对。"""
    start, stop = interval
    counts = Counter()
    for path, data in pairs:
        end, dt = data.get("t"), data.get("dt")
        if not numeric(end) or not numeric(dt) or not .4 <= dt <= 4 or end < dt:
            continue
        begin = end-dt
        if end < start-.005 or begin > stop+.005:
            continue
        if begin < start+.005 or end > stop-.005:
            counts["跨界或边界不明"] += 1
        elif any(begin <= s["exclude_to"]+.005 and end >= s["exclude_from"]-.005 for s in cameras):
            counts["跨放平或恢复俯角"] += 1
        else:
            counts[replay_pair(path, data)] += 1
    return counts


_DROP = re.compile(r"^(?:视觉测高|连续测高下限|新芽短降：[^，]+) [0-9]+ 米偏高，下降 ([0-9]+\.[0-9]) 秒$")
_REPLAY = re.compile(r"^照主人录制(原地)?(爬升|下降) ([0-9]+\.[0-9]) 秒（[0-9]+/[0-9]+）$")


def _gap_command(start, end, middle):
    """仅识别执行顺序明确的两类提示。计划时长不抵扣空档，也不当成实按时长。"""
    keys = [r for r in middle if "w" in r]
    if not keys:
        return "未见升降按键副本"
    if (len(keys) != 1 or any("level_down_px" in r or r.get("probe") for r in middle)
            or start.get("space") is not False or start.get("ctrl") is not False):
        return "多动作或状态不明"
    key = keys[0]
    if key["ctrl"] == key["space"] or type(key.get("w")) is not bool:
        return "按键状态不明"
    action = ("前进" if key["w"] else "悬停") + ("下降指令" if key["ctrl"] else "爬升指令")
    hints = []
    last = start["t"]
    for row in middle:
        if not numeric(row.get("t")) or not last <= row["t"] < end["t"]:
            return action + "，时序不明"
        last = row["t"]
        event = row.get("event", "")
        drop, replay = _DROP.fullmatch(event), _REPLAY.fullmatch(event)
        if drop and not key["w"] and key["ctrl"] and 0 < key["t"]-last <= .8:
            hints.append(drop[1])
        if (replay and last > key["t"] and key["w"] == (not replay[1])
                and key["space"] == (replay[2] == "爬升")):
            hints.append(replay[3])
    return action + (f"，计划 {hints[0]} 秒" if len(hints) == 1 else "，计划不明")


def point_diagnostics(rows, path, point, scale):
    """按同一目标帧的时间窗筛选。分别报告稀疏采样与连续前进时的定位异常。"""
    from src.kibo.route import _project

    anchors = [r["t"] for r in rows if "frame" in r and r.get("target") == point-1
               and numeric(r.get("t"))]
    if not anchors or not 1 <= point <= len(path):
        return [], None
    cum = [0.]
    for a, b in zip(path, path[1:]):
        cum.append(cum[-1]+math.dist(a, b))

    def nearby(t0, t1):
        return any(t-12 <= t0 <= t1 <= t+20 for t in anchors)

    counts = Counter(kind for kind, t0, t1 in windows(rows, scale) if nearby(t0, t1))
    cameras = camera_spans(rows)
    gaps = []
    previous = None
    for i, row in enumerate(rows):
        if "w" not in row or (previous and command_copy(previous[1], row)):
            continue
        if (row.get("located_fix") is not True or row.get("region") != "xysg"
                or row.get("position_present") is False
                or not all(numeric(row.get(k)) for k in ("x", "y", "t"))):
            previous = None
            continue
        if previous:
            j, start = previous
            dt = row["t"]-start["t"]
            if dt > 1.6 and nearby(start["t"], row["t"]):
                ends = [_project(path, cum, (r["x"], r["y"]), point-4, point+3)
                        for r in (start, row)]
                offsets = [(s-cum[point-1])*scale for s, _, _ in ends]
                if max(d*scale for _, d, _ in ends) <= 40 and min(map(abs, offsets)) <= 112:
                    gaps.append(dict(seconds=round(dt, 2), offsets=tuple(round(s, 1) for s in offsets),
                                     command=_gap_command(start, row, rows[j+1:i])))
                    camera = camera_overlap(cameras, start["t"], row["t"])
                    if camera:
                        gaps[-1]["camera"] = camera
        previous = i, row
    return gaps, dict(counts)


def compare_windows(rows, path, point, scale, *, rejected=None):
    for lo, hi in ((-28, 33), (33, 71), (71, 112)):
        partial = [] if rejected is not None else None
        passes = height_passes(rows, "xysg", scale, path, point, lo=lo, hi=hi,
                               with_gaps=True, with_context=True, rejected=partial)
        if rejected is not None:
            rejected[lo, hi] = partial
        yield (lo, hi), passes


def describe(report):
    def counts(items):
        return "、".join(f"{key} {n} 次" for key, n in items.items())

    def interval(values):
        if not values:
            return "无读数"
        a, b = values
        return f"{a:g} 米" if a == b else f"{a:g}–{b:g} 米"

    ctx, gaps = report["context"], report["gaps"]
    coverage = interval(ctx["report_m"]) if ctx["report_fields"] else "无字段"
    result = [f"定位 {report['fixes']} 次",
              f"有效估高 {report['valid']} 次（{interval(ctx['visual_m'])}）",
              f"覆盖报告估计 {coverage}（有值 {ctx['report_samples']}/{ctx['report_fields']}）",
              f"最长测高空白 {gaps['longest_s']:g} 秒",
              f"升降指令采样（{counts(ctx['command_samples'])}，疑似沿用定位 {ctx['command_copies']} 次）",
              f"调平记录 {ctx['leveling']} 次"]
    if ctx["trailing_commands"]:
        result.append(f"末次定位后另有指令（{counts(ctx['trailing_commands'])}，未延长测高区间）")
    for field, label in (("visual_miss", "未估出"), ("visual_wait", "等待记录")):
        if field in report:
            result.append(f"{label}（{counts(report[field])}）")
    return "，".join(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="单趟实跑目录")
    parser.add_argument("--route", type=Path, help="本趟对应的新芽第 3 段路线文件")
    parser.add_argument("--pairs", action="store_true", help="复算同一趟保留的测高帧对")
    args = parser.parse_args()
    rows = split(snapshot(args.folder / "log.jsonl")).get(("xysg", "3/3"))
    if not rows:
        print("本趟无新芽第 3 段记录")
        return
    route = args.route or args.folder.parent.parent / "routes" / "full-xysg-03.json"
    points = json.loads(route.read_text(encoding="utf-8-sig"))["waypoints"]
    path = [(p["x"], p["y"]) for p in points]
    if args.pairs:
        pairs = list(pair_index(args.folder.parent.parent / "visual_height", args.folder.name))
        cameras = camera_spans(rows)
        print("帧对约每 20 秒抽存。缺样不能判为拟合失败，离线有解也不能证明真实高度。")
    print("里程为相对航点的路线投影，右端不含。仅统计区内首末定位之间，指令与报告估计均不能证明真实高度。")
    for point in (33, 43):
        gaps, counts = point_diagnostics(rows, path, point, METERS_PER_PIXEL["xysg"])
        if counts is None:
            print(f"第 {point} 点未见目标时间参照，无法统计定位异常。")
            continue
        print(f"第 {point} 点目标时间窗内连续前进指令至少 3 秒，坐标近似不变 {counts.get('still', 0)} 次，"
              f"无坐标 {counts.get('lost', 0)} 次。空档不推算轨迹，计划时长不作扣除。")
        for gap in gaps:
            left, right = gap["offsets"]
            details = [gap["command"]]
            if cam := gap.get("camera"):
                if cam["overlap"]:
                    details.append(f"放平记录与空档重叠约 {cam['overlap']:g} 秒（保守估计）")
                if cam["unknown"]:
                    details.append("有放平记录缺有效耗时")
                if cam["pitch"]:
                    details.append("有恢复俯角指令")
            print(f"  导航采样空档 {gap['seconds']:g} 秒，两端相对里程 {left:+g}、{right:+g} 米，"
                  + "，".join(details))
        rejected = {}
        for (lo, hi), passes in compare_windows(rows, path, point, METERS_PER_PIXEL["xysg"],
                                                rejected=rejected):
            label = f"第 {point} 点 [{lo}, {hi}) 米"
            if not passes:
                print(label, "无可核验的完整穿越")
            for piece in rejected[lo, hi]:
                gap = "" if piece["interval"] is None else f" {piece['interval']:g} 秒"
                heights = piece["visual_m"]
                local = f"{heights[0]:g}–{heights[1]:g} 米" if heights else "无区间内部读数"
                tail = "、".join(f"{k} {n} 次" for k,n in piece["pending_commands"].items()) or "无"
                print(label, "片段不计入验收", piece["reason"]+gap,
                      f"定位 {piece['fixes']} 次，末次定位后指令（{tail}），"
                      f"片段估高 {piece['valid']} 次（{local}）")
            for i, report in enumerate(passes, 1):
                print(label, f"第 {i} 次", describe(report))
                if args.pairs:
                    summary = pair_summary(pairs, report["context"]["fix_interval"], cameras=cameras)
                    print("  帧对", "、".join(f"{k} {n} 对" for k, n in summary.items()) or "无可归属样本")


if __name__ == "__main__":
    main()
