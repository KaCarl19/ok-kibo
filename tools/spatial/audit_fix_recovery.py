"""复核路线定位恢复。时间跨度包含空档及有效回报，不能当作持续丢定位时长。"""
import argparse
from math import hypot
from pathlib import Path

from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.spatial.audit_height_windows import camera_overlap, camera_spans
from tools.spatial.segment_audit import command_copy, snapshot, split


def status(row):
    if (row.get("located_fix") is False and row.get("position_present") is False
            and "x" in row and "y" in row and row["x"] is None and row["y"] is None):
        return "missing"
    if (row.get("located_fix") is True and row.get("position_present") is True
            and numeric(row.get("x")) and numeric(row.get("y"))):
        return "valid"
    return "other"


def episodes(rows, region, *, min_seconds=2., max_gap=1.6):
    """从明确空坐标起，直到连续至少三次、持续足够且有合理位移。只判断输出序列。"""
    scale = METERS_PER_PIXEL[region]
    cameras = camera_spans(rows)
    prev = current = None
    streak = []
    closed = []

    def finish(reason):
        nonlocal current, prev
        if current is not None:
            current["end"] = reason
            start = current.pop("start")
            current["span_s"] = round(prev["t"]-start, 2)
            current["levels"] = sum(start <= cam["end"] <= prev["t"] for cam in cameras)
            current["pitch_returns"] = sum(cam["pitch"] and start <= cam["end"] <= cam["exclude_to"] <= prev["t"]
                                           for cam in cameras)
            for key in ("missing_s", "gap_s", "level_s"):
                current[key] = round(current[key], 2)
            closed.append(current)
        current = prev = None
        streak.clear()

    for r in rows:
        event = r.get("event", "")
        if any(s in event for s in ("按被困处理", "段结束", "传送到", "开始传送", "传送后")):
            finish("边界截断")
            continue
        if current is not None and "重启定位" in event:
            current["restarts"] += 1
            streak.clear()
        if current is not None and event.startswith("定位恢复，"):
            if "重新校平" in event:
                current["relevel"] += 1
            elif "沿用刚放平" in event:
                current["reuse"] += 1
        if "level_down_px" in r:
            streak.clear()
        if "w" not in r or command_copy(prev, r):
            continue
        if r.get("region") != region or not numeric(r.get("t")):
            finish("区域或时间异常")
            continue
        t, state = r["t"], status(r)
        if prev is not None and t <= prev["t"]:
            finish("时间不递增")
        if current is None:
            if state == "missing":
                current = dict(start=t, missing=1, missing_s=0., gaps=0, gap_s=0.,
                               level_s=0., restarts=0, short=0, other=0, relevel=0, reuse=0)
            prev = r
            continue
        dt = t-prev["t"]
        if dt > max_gap:
            current["gaps"] += 1
            current["gap_s"] += dt
            cam = camera_overlap(cameras, prev["t"], t)
            if cam:
                current["level_s"] += cam["overlap"]
            streak.clear()
        elif state == "missing" and status(prev) == "missing":
            current["missing_s"] += dt
        prev = r
        if state != "valid":
            current[state] += 1
            streak.clear()
            continue
        if streak:
            last = streak[-1]
            step = hypot(r["x"]-last["x"], r["y"]-last["y"])*scale
            if step > 35*(t-last["t"]):
                streak.clear()
        streak.append(r)
        current["short"] += 1
        first = streak[0]
        if (len(streak) >= 3 and t-first["t"] >= min_seconds
                and hypot(r["x"]-first["x"], r["y"]-first["y"])*scale > .55):
            current["short"] -= len(streak)
            current["confirmed"] = len(streak)
            finish("连续回报并有位移")
    finish("末尾待确认")
    return closed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="单趟实跑目录")
    args = parser.parse_args()
    for (region, leg), rows in split(snapshot(args.folder/"log.jsonl")).items():
        items = episodes(rows, region)
        print(region, leg, "待核区间", len(items))
        for e in items:
            print(f"  {e['end']}，观察跨度 {e['span_s']} 秒，空坐标 {e['missing']} 次，"
                  f"相邻空坐标间隔合计 {e['missing_s']} 秒，未成连续组的有效回报 {e['short']} 次，"
                  f"未采信或不明 {e['other']} 次，长空档 {e['gaps']} 次合计 {e['gap_s']} 秒，"
                  f"其中放平重叠约 {e['level_s']} 秒，重启提示 {e['restarts']} 次，"
                  f"放平记录 {e['levels']} 次，随后恢复俯角指令 {e['pitch_returns']} 次，"
                  f"复用提示 {e['reuse']} 次，重新校平提示 {e['relevel']} 次")
    print("只复核坐标输出，不证明角色实际移动、定位服务失效或重启有效。")


if __name__ == "__main__":
    main()
