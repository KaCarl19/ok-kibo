"""只读复核前进时的坐标停滞。对照按定位选取，画面仅作独立观察。"""
import argparse
from collections import Counter
from itertools import combinations
from math import hypot
from pathlib import Path

import cv2
import numpy as np

from src.kibo.visual_height import estimate
from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.motion_watch import diff
from tools.spatial.compare_owner_frames import angle, snapshot
from tools.spatial.flight_comparison import baseline
from tools.spatial.motion_pair import background
from tools.spatial.segment_audit import command_copy, split, windows


def read_frame(folder, index):
    try:
        data = np.fromfile(folder / "frames" / f"{index:06d}.jpg", np.uint8)
        return cv2.imdecode(data, 0) if data.size else None
    except (OSError, cv2.error):
        return None


def evidence(frames, read):
    """整窗都要合格。两边同时向外扩张只是前进线索，不能证明位移或碰撞。"""
    if len(frames) < 3:
        return "不足三帧"
    if any(not numeric(f.get("heading")) for f in frames):
        return "朝向缺失"
    if any(angle(a["heading"], b["heading"]) > 5 for a, b in combinations(frames, 2)):
        return "朝向变化"
    if any(type(f.get("frame")) is not int or f["frame"] < 0 or not numeric(f.get("t"))
           or f.get("mounted") is not True or f.get("landed") is True
           or f.get("region") != frames[0].get("region") for f in frames):
        return "帧状态不全"
    if any(b["frame"] != a["frame"]+1 or not 0 < b["t"]-a["t"] <= 1.6
           for a, b in zip(frames, frames[1:])):
        return "采样不连续"
    images = [read(f["frame"]) for f in frames]
    if any(im is None or im.shape != (360, 640) or im.dtype != np.uint8 for im in images):
        return "图像不可用"
    if any((ratio := diff(a, b)) is None or ratio < .005 for a, b in combinations(images, 2)):
        return "双侧刷新不足"
    # 远近景扩张速度不同，平移模型会漏掉正常前进。借用地面径向拟合，
    # 单位基线只消去未知尺度，不能读取或使用返回的米数。
    fits = [estimate(a, b, 1., crop_fraction=1.) for a, b in zip(images, images[1:])]
    horizons = [r.horizon for r in fits if r and r.confidence >= .5 and numeric(r.horizon)]
    if len(horizons) != len(fits):
        return "仅部分帧对扩张" if horizons else "径向证据不足"
    if max(horizons)-min(horizons) > .05:
        return "地平线变化"
    return "连续向外扩张"


def _after_stall(rows, index, scale):
    """仅配对同一停滞末尾依次出现的重按、抬升提示和升键副本。不跳过中间的无效定位。"""
    origin = rows[index]
    stage = 0
    last = origin["t"]
    fixes = []
    for i in range(index+1, len(rows)):
        row = rows[i]
        t = row.get("t")
        if (not numeric(t) or t < last or t-origin["t"] > 5 or "level_down_px" in row
                or row.get("probe") or row.get("region", origin["region"]) != origin["region"]):
            break
        last = t
        if stage < 3 and t-origin["t"] > 1.6:
            break
        event = row.get("event", "")
        if "重按前进" in event:
            if stage:
                break
            stage = 1
        elif "顶住不动，往上抬升" in event:
            if stage != 1:
                break
            stage = 2
        elif any(term in event for term in ("侧绕", "传送", "重启定位", "重新定位", "段结束")):
            break
        if "w" not in row:
            continue
        if stage == 2 and command_copy(origin, row) and row["space"] and row["w"] and not row["ctrl"]:
            stage = 3
            previous = row
            continue
        if (stage != 3 or row.get("located_fix") is not True or row.get("position_present") is not True
                or row.get("region") != origin["region"] or row["w"] is not True
                or row.get("space") is not False or row.get("ctrl") is not False
                or not all(numeric(row.get(k)) for k in ("x", "y"))):
            break
        dt = t-previous["t"]
        step = hypot(row["x"]-previous["x"], row["y"]-previous["y"])*scale
        # 第一次定位之前可能在同步等待升键。只保留两端，不把中间当成连续前进。
        if dt <= 0 or (fixes and dt > 1.6) or step > 35*dt:
            break
        fixes.append((t, hypot(row["x"]-origin["x"], row["y"]-origin["y"])*scale))
        previous = row
    if stage != 3:
        return None
    result = dict(fixes=len(fixes))
    if fixes:
        result["first_s"] = round(fixes[0][0]-origin["t"], 2)
        result["distances_m"] = tuple(round(d, 1) for _, d in (fixes[0], fixes[-1]))
    return result


def stall_contexts(rows, region, read):
    """停滞、背景跟踪、前进重按与升键后的坐标变化分别展示，不判断碰撞或动作因果。"""
    scale = METERS_PER_PIXEL[region]
    for mode, start, stop in windows(rows, scale):
        if mode != "still":
            continue
        controls = [(i, r) for i, r in enumerate(rows) if "w" in r and r.get("region") == region
                    and numeric(r.get("t")) and start <= r["t"] <= stop
                    and r["w"] is True and r.get("space") is False and r.get("ctrl") is False]
        if not controls or controls[-1][1]["t"] != stop:
            continue
        frames = [r for r in rows if "frame" in r and numeric(r.get("t")) and start <= r["t"] <= stop]
        targets = {v.get("target") if v.get("region") == region and type(v.get("target")) is int
                   and type(v.get("frame")) is int and v["frame"] >= 0 else None for v in frames}
        target = next(iter(targets)) if len(targets) == 1 else None
        images = {}
        for f in frames:
            n = f["frame"]
            if type(n) is int and n >= 0 and f.get("region") == region:
                im = read(n)
                if im is not None and im.shape == (360, 640) and im.dtype == np.uint8:
                    images[n] = im
        tracked = sum(type(a["frame"]) is int and type(b["frame"]) is int
                      and a["frame"] in images and b["frame"] in images
                      and b["frame"] == a["frame"]+1 and 0 < b["t"]-a["t"] <= 1.6
                      and background(images[a["frame"]], images[b["frame"]]) is not None
                      for a, b in zip(frames, frames[1:]))
        yield dict(target=target+1 if type(target) is int and target >= 0 else None,
                   seconds=round(stop-start, 2), samples=len(controls),
                   accepted=sum(r.get("located_fix") is True for _, r in controls),
                   frames=len(frames), tracked=tracked, view=evidence(frames, images.get),
                   after=_after_stall(rows, controls[-1][0], scale))


def audit(rows, region, read):
    scale = METERS_PER_PIXEL[region]
    still, moving = Counter(), Counter()
    spans = [(r["t"]-.3, r["t"]+.5) for r in rows if r.get("space") or r.get("ctrl")]
    spans.extend((r["t"]-r.get("level_elapsed_s", 0)-.3, r["t"]+.5)
                 for r in rows if "level_down_px" in r)
    frames = [dict(r, spans=spans, scale=scale) for r in rows if "frame" in r]
    stops = [(a, b) for mode, a, b in windows(rows, scale) if mode == "still"]
    for a, b in stops:
        part = [f for f in frames if a <= f["t"] <= b]
        if any(l <= b and h >= a for l, h in spans):
            still["升降或调平相邻"] += 1
        else:
            still[evidence(part, read)] += 1

    # 先按定位、航向和指令挑不重叠的直飞三帧，再读画面。不得按光流挑对照。
    i = 0
    while i+2 < len(frames):
        a, b, c = part = frames[i:i+3]
        i += 1
        if (a.get("region") != region or not baseline(a, b) or not baseline(b, c)
                or angle(a["heading"], c["heading"]) > 5
                or any(l <= c["t"] and h >= a["t"] for l, h in stops)):
            continue
        commands = [r for r in rows if "w" in r and a["t"] <= r["t"] <= c["t"]]
        if (not commands or any(r.get("w") is not True or r.get("space") is not False
                                or r.get("ctrl") is not False or r.get("located_fix") is not True
                                or r.get("region") != region for r in commands)):
            continue
        times = [a["t"], *(r["t"] for r in commands), c["t"]]
        if any(not 0 <= y-x <= 1 for x, y in zip(times, times[1:])):
            continue
        moving[evidence(part, read)] += 1
        i += 2
    return still, moving


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--recoveries", action="store_true", help="逐窗核实重按前进和抬升后的定位")
    args = parser.parse_args()
    folder = args.folder
    cv2.setNumThreads(1)
    for (region, leg), rows in split(snapshot(folder / "log.jsonl")).items():
        if args.recoveries:
            for w in stall_contexts(rows, region, lambda i: read_frame(folder, i)):
                after = w["after"]
                detail = "未完整匹配重按前进与抬升"
                if after is not None:
                    detail = f"重按前进并抬升指令后，窗末起 5 秒内连续定位 {after['fixes']} 次"
                    if after["fixes"]:
                        first, last = after["distances_m"]
                        detail += f"，首个定位距窗末 {after['first_s']} 秒，首末距停滞点 {first}、{last} 米"
                print(region, leg, "目标", w["target"] or "未确定",
                      f"坐标近似不变 {w['seconds']} 秒，采信 {w['accepted']}/{w['samples']}，"
                      f"{w['frames']} 帧，双侧跟踪 {w['tracked']} 对，{w['view']}。{detail}")
            continue
        still, moving = audit(rows, region, lambda i: read_frame(folder, i))
        print(region, leg, "定位停滞", dict(still), "直飞对照", dict(moving))
