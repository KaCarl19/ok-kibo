"""将轨迹覆盖、耗时和事件按区域及尝试写入本机中文报告。"""
import json
import re
from collections import Counter
from math import dist

import numpy as np

from plan_full import ROOT, METERS_PER_PIXEL, inside, region_index, susu, transfers
from src.kibo.run_stats import attempts, calibration, geometry, historical_lengths, motion, xy
from src.kibo.route_optimizer import meta_file


def unseen(points, coords, scale):
    if not coords:
        return points
    positions = np.asarray(coords)
    return [p for p in points if not np.any(np.sum((positions - (p.x, p.y)) ** 2, axis=1) <= (80 / scale)**2)]


def comparison(folder, region, points, stations, scale, speed, setup):
    paths = sorted(folder.glob(f"full-{region}-*.json"))
    if not paths:
        return ""
    distance = ingress = 0
    coords = []
    for path in paths:
        stops = [xy(w) for w in json.loads(path.read_text(encoding="utf-8"))["waypoints"]]
        length, hop = geometry(stops, stations, scale)
        distance += length
        ingress += hop
        coords.extend(stops)
    meta = json.loads(meta_file(folder, region).read_text(encoding="utf-8"))
    zones = meta["avoid"] if isinstance(meta, dict) else meta
    missed = unseen(points, coords, scale)
    ids = "（" + "、".join(str(p.id) for p in missed) + "）" if missed else ""
    return (f"{len(paths)} 段，段首传送预算 {len(paths)} 次，进场 {ingress:.0f} 米，"
            f"预计 {(distance/speed+len(paths)*setup)/60:.1f} 分钟，录像及复核绕开区 {len(zones)} 个，"
            f"界内航点圆未覆盖 {len(missed)} 个{ids}")


def write_report(runs, path):
    groups = list(attempts(runs))
    logs = list(runs.glob("*/log.jsonl"))
    data = susu.load()
    routes = ROOT / "user_data/routes"
    lines = ["# 今晚整图路线复盘", "", f"读取 {len(logs)} 个录像目录。实际时间为本次尝试的已记录跨度；中断、重跑分别列出。"
             "旧计划按归档航点长度÷8 米/秒加 10 秒重建。真实传送成功缺少统一事件，只统计明确的传送意图。"
             "进场距离是传送点到首航点的直线距离。骑乘速度含停顿，仅用间隔不超过 3 秒、速度不超过 30 米/秒的相邻骑乘样本。"
             "有效推进速度用完整段计划距离除以首个定位至段结束的总时间，包含绕路、卡住和恢复。", "",
             "扫描为半径 100 米球体。下列轨迹覆盖使用 80 米水平半径，要求高度差不超过 60 米；无高度记录。"
             "只用定位样本，不在传送、长间隔或失定位处补线。新芽山谷另计主人离线复核的失定位区一处。"]
    for region in ("fls", "xysg"):
        group = [a for a in groups if a.region == region]
        scale = METERS_PER_PIXEL[region]
        points = [p for p in region_index(data, region).points if p.category == "可捕捉奇波"]
        valid = [p for p in points if inside(region, p.x, p.y, scale)]
        stations = transfers(data, region)
        lengths = historical_lengths(group, routes, stations, scale)
        speed, setup = calibration(group, lengths)
        coords = [xy(s) for a in group for s in a.samples]
        missing = unseen(points, coords, scale)
        travel = [motion(a, scale) for a in group]
        avg = sum(m for m, _ in travel) / max(1, sum(t for _, t in travel))
        lines.extend(["", f"## {region}", "", f"骑乘样本均速 {avg:.2f} 米/秒，有效推进 {speed:.2f} 米/秒，准备 {setup:.1f} 秒。"
                      f"轨迹平面覆盖 {len(points)-len(missing)}/{len(points)}（全量素素点，含边界），未覆盖 {len(missing)}。",
                      "", "现用路线：" + comparison(routes, region, valid, stations, scale, speed, setup)])
        staging = routes / "staging" / region
        if (staging / "READY").exists():
            lines.append("暂存路线：" + comparison(staging, region, valid, stations, scale, speed, setup))
        lines.extend(["", "|录像（北京时间）|段|旧计划秒|记录秒|骑乘米/秒|计划进场米|明确远传/脱困传送|受阻/被困/失位提示/禁骑|结束|",
                      "|---|---:|---:|---:|---:|---:|---|---|---|"])
        details = []
        totals = Counter()
        for a, (meters, seconds) in zip(group, travel):
            length = lengths.get((a.total, a.index, a.count))
            counts = Counter()
            for event, sample in a.events:
                kind = next((k for k, pattern in [
                    ("受阻", r"L[123]|检测到卡住"), ("被困", "判定被困"), ("失位", "定位丢失|没有定位|认不出位置|暂未定位"),
                    ("禁骑", "上不了坐骑|无法上坐骑"), ("脱困传送", "传送脱困"), ("远传", "先传送到"),
                    ("特殊奇波", "发现特殊奇波")] if re.search(pattern, event)), None)
                if kind:
                    counts[kind] += 1
                    location = xy(sample) if sample and "传送后暂未定位" not in event else "无可靠位置"
                    details.append(f"- {a.run} 第 {a.index} 段 · {event} · {location}")
            totals.update(counts)
            end = "完成" if a.closed and a.samples and a.samples[-1]["target"] >= a.count-1 else "部分或未确认"
            lines.append("|"+"|".join(map(str, [a.run, a.index, round(length[0]/8+10) if length else "—",
                         round(a.end-a.start), round(meters/seconds, 2) if seconds else "—", round(length[1]) if length else "—",
                         f"{counts['远传']}/{counts['脱困传送']}", "/".join(str(counts[k]) for k in ("受阻","被困","失位","禁骑")), end]))+"|")
        lines.extend(["", "全图事件合计：" + "、".join(f"{k} {v}" for k, v in totals.items())])
        lines.extend(["", "### 轨迹未覆盖点（编号、像素位置）", "",
                      "、".join(f"{p.id} ({p.x:.0f},{p.y:.0f})" for p in missing) or "无",
                      "", "### 事件位置（特殊奇波以事件内坐标为准）", "", *details])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines)+"\n", encoding="utf-8")

