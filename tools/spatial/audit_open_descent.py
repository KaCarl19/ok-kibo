"""只读统计开阔地补降后的定位与测高缺口。动作返回不证明游戏响应。"""
import argparse
import re
from collections import Counter
from math import hypot
from pathlib import Path

from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.spatial.segment_audit import SEGMENT, angle, command_copy, snapshot, split


_SETTLE = re.compile(
    r"(开阔地|下坡)补降：视觉测高 (\d+) 米（主人附近 (?:无读数|\d+ 米)，目标 (\d+)），下降 (\d+\.\d) 秒"
)


def _branch(rows, index):
    """两分支共用记账字段。仅允许成功提示和记账之间插入静帧标记。"""
    mark = rows[index]
    t = mark.get("t")
    if not all(numeric(mark.get(k)) and mark[k] > 0 for k in
               ("open_settle_held", "open_settle_low", "open_settle_target")) or not numeric(t):
        return "未知"
    matches = []
    for j, row in enumerate(rows):
        if j == index or not numeric(row.get("t")) or abs(row["t"]-t) > .5:
            continue
        if "open_settle_held" in row:
            return "未知"
        event = row.get("event")
        if isinstance(event, str) and (parsed := _SETTLE.fullmatch(event)):
            matches.append((j, parsed))
    # 相同显示时长可能对应不同动作。相邻两条成功提示也不能用最近者推定分支。
    if len(matches) != 1:
        return "未知"
    j, parsed = matches[0]
    if j >= index or rows[j]["t"] > t:
        return "未知"
    last = rows[j]["t"]
    for mid in rows[j+1:index]:
        if set(mid) != {"t", "still"} or not numeric(mid["t"]) or not last <= mid["t"] <= t:
            return "未知"
        last = mid["t"]
    if parsed.groups()[1:] != (f"{mark['open_settle_low']:.0f}", f"{mark['open_settle_target']:.0f}",
                              f"{mark['open_settle_held']:.1f}"):
        return "未知"
    return parsed[1]


def branch_evidence(rows, region):
    """单段内逐条归因，分开统计提示分支和实际可见的定位证据。"""
    return Counter((_branch(rows, i), _evidence(rows, i, region, METERS_PER_PIXEL[region]))
                   for i, r in enumerate(rows) if "open_settle_held" in r)


def _fix(row, region):
    return (row.get("region") == region and row.get("located_fix") is True
            and row.get("position_present") is True
            and all(numeric(row.get(k)) for k in ("x", "y")))


def _readable(r):
    return (r.get("visual_gated", True) is None
            and all(numeric(r.get(k)) for k in ("visual_height", "visual_horizon", "visual_confidence"))
            and r["visual_height"] > 0 and r["visual_confidence"] >= .5)


def _evidence(rows, i, region, scale):
    # _owner_open_settle 在 _hover_descend 返回后记账，只与最近一次悬停 Ctrl 配对。
    end = rows[i]
    held = end["open_settle_held"]
    if not numeric(held) or held <= 0 or not numeric(end.get("t")):
        return "无有效记账"
    before = []
    last = end["t"]
    for j in range(i-1, -1, -1):
        r = rows[j]
        if ("open_settle_held" in r or "level_down_px" in r or r.get("probe") or not numeric(r.get("t"))
                or r["t"] > last or end["t"]-r["t"] > held+2.2):
            break
        last = r["t"]
        if "w" in r:
            before.append(r)
            if len(before) == 2:
                break
    if len(before) != 2:
        return "缺按键或前定位"
    key, pre = before
    # 拒绝串用上一个动作；计时有百分秒舍入，返回后仍需恢复 W 和记日志。
    if (key.get("ctrl") is not True or key.get("w") is not False
            or key.get("space") is not False or pre.get("space") is not False
            or pre.get("ctrl") is not False or not command_copy(pre, key)
            or not -.011 <= end["t"]-key["t"]-held <= .5):
        return "未匹配独立悬停降键"
    if not _fix(pre, region):
        return "前定位无效"
    last = end["t"]
    for j in range(i+1, len(rows)):
        post = rows[j]
        if not numeric(post.get("t")) or post["t"] < last:
            return "时序异常"
        last = post["t"]
        if "open_settle_held" in post or "level_down_px" in post or post.get("probe"):
            return "被其他动作截断"
        if "w" not in post:
            continue
        if post.get("ctrl") is not False or post.get("space") is not False:
            return "被其他动作截断"
        if post["t"] <= end["t"] or not _fix(post, region):
            return "无独立后定位"
        if post["t"]-end["t"] > 1.6:
            return "返回后定位延迟"
        if hypot(post["x"]-pre["x"], post["y"]-pre["y"])*scale > .55:
            return "前后水平位移超限"
        if not all(numeric(r.get(k)) for r in (pre, post)
                   for k in ("observed_heading", "owner_pitch_px")):
            return "缺朝向或俯仰参照"
        if (angle(pre["observed_heading"], post["observed_heading"]) > 2
                or pre["owner_pitch_px"] != post["owner_pitch_px"]):
            return "朝向或俯仰变化"
        return "位置接近仍待画面验证"
    return "待后定位"


def audit(rows, region):
    """按段统计。另列返回后的首个可读估高，避免将跨动作光流当成独立后测。"""
    outcomes, readings = Counter(), Counter()
    pending = None
    for i, r in enumerate(rows):
        if pending is not None:
            t = r.get("t")
            if not numeric(t) or t < pending or t-pending > 8:
                readings["八秒内无可用后测或时序异常"] += 1
                pending = None
            elif ("open_settle_held" in r or "level_down_px" in r
                  or r.get("ctrl") or r.get("space")):
                readings["下个动作前无可用后测"] += 1
                pending = None
            elif _readable(r):
                # _visual_height_tick 允许两帧相隔至多 4 秒。记录时间也含处理延迟。
                readings["四秒内可能跨动作" if t-pending <= 4.01 else "较晚读数仍需帧对"] += 1
                pending = None
        if "open_settle_held" in r:
            result = _evidence(rows, i, region, METERS_PER_PIXEL[region])
            outcomes[result] += 1
            if result != "无有效记账":
                pending = r["t"]
    if pending is not None:
        readings["段末未见后测"] += 1
    return outcomes, readings


def followup(rows, i, region):
    """补降返回后 12 秒内的独立读数。只描述相对目标的位置，不推断高度真值或动作因果。"""
    mark = rows[i]
    t0, goal = mark.get("t"), mark.get("open_settle_target")
    if not numeric(t0) or not numeric(goal) or goal <= 0 or _branch(rows, i) == "未知":
        return "无法匹配补降", ()
    last = t0
    values = []
    for r in rows[i+1:]:
        t = r.get("t")
        if not numeric(t) or t < last:
            return "时序异常", ()
        if t > t0+12:
            break
        last = t
        if (r.get("region", region) != region or SEGMENT.match(r.get("event") or "")
                or r.get("located_fix") is False or r.get("located") is False
                or r.get("position_present") is False or r.get("mounted") is False):
            return "定位或航段中断", tuple(values)
        if r.get("space"):
            return "窗口内再次升高指令", tuple(values)
        if r.get("ctrl") or "level_down_px" in r or r.get("probe") or "open_settle_held" in r:
            return "其他动作截断", tuple(values)
        # 视觉测高最长跨 4 秒，动作后首段读数可能仍含动作前画面。
        if t > t0+4.01 and _readable(r) and (not values or t > values[-1][0]):
            values.append((t, r["visual_height"]-goal))
    else:
        if last < t0+12:
            return "观察未满 12 秒", tuple(values)
    if len(values) < 2 or values[-1][0] < t0+10 or values[-1][0]-values[-2][0] < .5:
        status = "末段测高不足"
    elif all(v < 0 for _, v in values[-2:]):
        status = "末两次低于目标"
    elif all(0 <= v < 10 for _, v in values[-2:]):
        status = "末两次在目标上方 10 米内"
    elif all(v >= 10 for _, v in values[-2:]):
        status = "末两次仍高出至少 10 米"
    else:
        status = "末两次区间不一致"
    return status, tuple(values)


def crossing_pairs(groups, pairs):
    """标出抽存帧之间出现升降按键的情况。每对只算一次，不以插值推断航点。"""
    commands = []
    for leg, rows in groups.items():
        previous = None
        for row in rows:
            if "w" not in row:
                continue
            if command_copy(previous, row):
                commands.append((leg, row["t"]))
            previous = row
    for path, data in pairs:
        end, dt = data.get("t"), data.get("dt")
        if not numeric(end) or not numeric(dt) or not .4 <= dt <= 4 or dt > end:
            continue
        # 动作时间仅精确至百分秒，紧贴边界的样本不归因。
        legs = {leg for leg, t in commands if end-dt+.01 < t < end-.01}
        if len(legs) == 1:
            yield legs.pop(), path, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="单趟实跑目录")
    parser.add_argument("--pairs", action="store_true", help="另查全段跨升降按键的抽存测高帧对")
    args = parser.parse_args()
    groups = split(snapshot(args.folder / "log.jsonl"))
    for (region, leg), rows in groups.items():
        outcomes, readings = audit(rows, region)
        print(region, leg, "补降记账", sum(outcomes.values()), dict(outcomes), "首个估高", dict(readings))
        for (branch, evidence), n in branch_evidence(rows, region).items():
            print("  分支", branch, evidence, n)
    if args.pairs:
        from tools.spatial.audit_height_windows import pair_index, replay_pair
        pairs = list(pair_index(args.folder.parent.parent / "visual_height", args.folder.name))
        counts = Counter((region, leg, replay_pair(path, data) if data.get("usable") is True
                          else "未标可用")
                         for (region, leg), path, data in crossing_pairs(groups, pairs))
        print("抽存", len(pairs), "跨升降按键", sum(counts.values()), "（含非补降动作）")
        for (region, leg, reason), count in sorted(counts.items()):
            print(region, leg, reason, count)
    print("统计的是按键记录、定位与估高时序，不能确认松键时刻、镜头不变或真实离地高度。")


if __name__ == "__main__":
    main()
