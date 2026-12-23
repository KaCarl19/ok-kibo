"""只读审核定距落地校准后是否有独立估高。不会把回升指令视为实测净空。"""
import argparse
from collections import Counter
from pathlib import Path

from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.spatial.audit_straight_history import history, split_probe_metadata
from tools.spatial.segment_audit import SEGMENT, snapshot, split

BEGIN = "回放：定距落地校准"
ABORT = "落地校准中断"
START, END = "起飞爬升开始", "起飞爬升结束"


def boundary(row):
    text = row.get("event", "")
    return (SEGMENT.match(text) or BEGIN in text or "calibrate_result" in row
            or any(word in text for word in ("传送脱困", "断点恢复", "重启定位", "照主人录制")))


def response(rows, index):
    """从校准结果开始。须先见成对起飞提示或明确的中止回升提示。"""
    mark = rows[index]
    kind = mark["calibrate_result"]
    if kind not in ("下探已触地", "下探未触地", "下探中止"):
        return None
    started = False
    for j in range(index+1, len(rows)):
        r = rows[j]
        if boundary(r) or r["t"]-mark["t"] > 20:
            break
        event = r.get("event", "")
        if ABORT in event:
            return j if kind == "下探中止" and "回升" in event else None
        if START in event:
            if started or kind == "下探中止":
                break
            started = True
        if END in event:
            return j if started and START not in event else None
    return None


def audit(rows, region):
    """不从剩余航段的局部里程反推完整路线上的主人读数。"""
    rows, probes = split_probe_metadata(rows)
    kept, _ = history(rows, region, METERS_PER_PIXEL[region], probe_times=probes)
    counts = Counter()
    pending = False
    for i, row in enumerate(rows):
        if BEGIN in row.get("event", ""):
            counts["校准提示"] += 1
            pending = True
            continue
        if "calibrate_result" not in row:
            if boundary(row):
                pending = False
            continue
        if not pending:
            counts["结果缺起始提示"] += 1
            continue
        pending = False
        counts["配对结果"] += 1
        kind = row["calibrate_result"]
        drop = row.get("calibrate_drop_m")
        # 下探中止分支用 min(目标, 已下降量)。下降量不超过 14 时，18→14 不改变该上限。
        if kind == "下探中止" and numeric(drop) and 0 <= drop <= 14:
            counts["中止分支下降量不超过14"] += 1
        end = response(rows, i)
        if end is None:
            counts["未匹配回升"] += 1
            continue
        counts["已匹配回升提示"] += 1
        t = rows[end]["t"]
        stop = t
        last_fix = t
        next_probe = min((at for at in probes if at >= t-.01), default=float("inf"))
        for nxt in rows[end+1:]:
            if (nxt["t"] >= next_probe-.01 or boundary(nxt) or nxt.get("space") or nxt.get("ctrl") or nxt.get("probe")
                    or START in nxt.get("event", "") or "level_down_px" in nxt
                    or nxt.get("located_fix") is False or nxt.get("located") is False
                    or nxt.get("mounted") is False or nxt.get("region", region) != region):
                break
            if "w" not in nxt:
                continue
            if (nxt["t"]-last_fix > 1.6 or nxt.get("position_present") is not True
                    or nxt.get("located_fix") is not True):
                break
            stop = last_fix = nxt["t"]
            if stop >= t+12:
                break
        # 前四秒光流可能跨动作，严格限制在下个动作之前。没有后续记录时不外推。
        valid = [s for s in kept if t+4.01 < s["t"] <= t+12 and s["t"] <= stop]
        if valid:
            counts["有严筛后测的回升"] += 1
            counts["严筛估高数"] += len(valid)
        elif stop < t+12:
            counts["观察截断且无后测"] += 1
        else:
            counts["完整窗口无后测"] += 1
    return counts


def before_target(rows, region, point):
    """只看首次目标帧之前的同段记录，不把中断前的校准配到重试后。"""
    rows, _ = split_probe_metadata(rows)
    if type(point) is not int or point < 1:
        raise ValueError("航点从 1 起")
    begin = result = None
    reason = "未见在先校准"
    for i, row in enumerate(rows):
        text = row.get("event", "")
        if (SEGMENT.match(text) or row.get("region", region) != region
                or any(x in text for x in ("传送脱困", "断点恢复", "重启定位", "原地脱困失败"))):
            begin = result = None
            reason = "未见在先校准" if SEGMENT.match(text) else "中途恢复或中断"
            continue
        if ("frame" in row and type(row["frame"]) is int and row["frame"] >= 0
                and row.get("region") == region and type(row.get("target")) is int
                and row["target"] == point - 1):
            break
        if BEGIN in text:
            begin, result = i, None
            reason = "校准未完成"
        if "calibrate_result" in row:
            result = i if begin is not None else None
            begin = None
            reason = "校准起点缺失"
        elif begin is not None and ("照主人录制" in text or START in text or END in text):
            begin = None
            reason = "校准中混入其他操作"
    else:
        return {"状态": "未见目标帧"}
    if result is None:
        return {"状态": reason}
    mark = rows[result]
    info = {"状态": mark["calibrate_result"], "校准结果距目标秒": round(row["t"]-mark["t"], 2)}
    if mark["calibrate_result"] != "下探已触地":
        return info
    end = response(rows[:i], result)
    if end is None:
        return dict(info, 取样="未匹配起飞")
    after = rows[end+1:i]
    if any(START in r.get("event", "") or END in r.get("event", "") for r in after):
        return dict(info, 取样="另有起飞提示")
    # 一次静止爬升指令，结束后只读第一条导航采样。定位未采信时仍可查看内部积分，
    # 但不得借用下一次定位去证明这一次位移，也不能从积分判断实际离地高度。
    start = next(j for j in range(result+1, end) if START in rows[j].get("event", ""))
    keys = [r for r in rows[start+1:end] if "w" in r]
    if (len(keys) != 1 or keys[0].get("space") is not True or keys[0]["w"] is not False
            or rows[end]["t"] <= keys[0]["t"]
            or keys[0].get("ctrl") is not False or keys[0].get("region") != region):
        return dict(info, 取样="升键不明确")
    for r in after:
        if (r["t"]-rows[end]["t"] > 1.6 or boundary(r) or r.get("probe")
                or "level_down_px" in r or r.get("mounted") is False):
            break
        if "w" not in r:
            continue
        h = r.get("height_integral")
        if (r.get("region") != region or r.get("space") is not False or r.get("ctrl") is not False
                or type(r["w"]) is not bool or not numeric(h) or h < 0):
            break
        return dict(info, 起飞后积分米=round(h, 1), 首样定位采信=(
            r.get("located_fix") is True and r.get("position_present") is True
            and numeric(r.get("x")) and numeric(r.get("y"))),
            至目标间录制动作提示=sum("照主人录制" in v.get("event", "") for v in after))
    return dict(info, 取样="缺少紧邻的起飞后样本")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+", help="各趟记录目录")
    parser.add_argument("--targets", action="store_true", help="核对重点航点前最近一次校准与起飞积分")
    args = parser.parse_args()
    for i, path in enumerate(args.runs, 1):
        groups = split(snapshot(path/"log.jsonl"))
        if args.targets:
            for region, leg, points in (("fls", "1/5", (114,)), ("xysg", "2/3", (3, 4, 76)),
                                        ("xysg", "3/3", (33, 43))):
                for point in points:
                    try:
                        info = before_target(groups.get((region, leg), []), region, point)
                    except ValueError:
                        info = {"状态": "时序异常"}
                    print(i, leg, "第", point, "点首次目标前", info)
        for leg in ("2/3", "3/3"):
            rows = groups.get(("xysg", leg), [])
            try:
                counts = audit(rows, "xysg")
            except ValueError:
                print(i, leg, "记录字段或时序异常，本段不作判断")
                continue
            ended = any((m := SEGMENT.match(r.get("event", ""))) and m[3] == "结束" for r in rows)
            print(i, leg, "已结束" if ended else "未确认结束", dict(counts) or "未见校准记录")
    print("回升目标来源未单独记录，不能据此判定使用了无读数分支，也不能推断真实高度。")


if __name__ == "__main__":
    main()

