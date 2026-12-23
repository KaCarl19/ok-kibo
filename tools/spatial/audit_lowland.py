"""只读筛选回放偏高的复看区间。只报数量，不生成按键、落点或离地真值。"""
import argparse
import json
from collections import Counter
from itertools import combinations
from math import dist
from pathlib import Path
from statistics import median

from src.kibo.route import _project, flight_zone, flight_zones, OWNER_HIGH_M, OWNER_CLEAR_M
from src.kibo.terrain import STEP
from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.spatial.landing_references import maps, terrain_reason
from tools.spatial.segment_audit import angle, snapshot, split, straight_readings


def stable_reference(heights, s):
    """手飞参考里程用米。拒绝集中在一处、单边或高度相差过大的读数。"""
    local = [(p, h) for p, h in heights if s-25 <= p <= s+35 and numeric(h) and h > 0]
    if len(local) < 3:
        return None
    positions, values = zip(*local)
    if (len(set(positions)) < 3 or not min(positions) < s < max(positions)
            or max(positions)-min(positions) < 8 or max(values)-min(values) > 10):
        return None
    return median(values)


def steady(samples, owner):
    """检查短时重复观测。10 米差值只用于找复看对象，不是控制器阈值。"""
    if len(samples) != 3 or not numeric(owner) or owner <= 0:
        return False
    if any(not all(numeric(p.get(k)) for k in ("t", "s", "bearing", "meters", "pitch"))
           for p in samples):
        return False
    if any(not .25 <= b["t"]-a["t"] <= 1.25 or not 0 < b["s"]-a["s"] <= 35*(b["t"]-a["t"])
           for a, b in zip(samples, samples[1:])):
        return False
    for a, b in combinations(samples, 2):
        if (angle(a["bearing"], b["bearing"]) > 8 or abs(a["pitch"]-b["pitch"]) > .05
                or abs(a["meters"]-b["meters"]) > 10):
            return False
    return all(max(owner, OWNER_CLEAR_M)+10 <= p["meters"] < max(OWNER_HIGH_M, owner+35)
               for p in samples)


def corridor(xy, bearing, scale, labels, layers):
    """直飞方向前 60 米逐点检查图层。地形图上的平原不保证前方开阔。"""
    from math import cos, radians, sin
    zone = flight_zone(labels, *xy)
    if zone <= 0:
        return "非明确平原"
    level = None
    for step in range(0, 61, 2):
        p = (xy[0]+cos(radians(bearing))*step/scale, xy[1]+sin(radians(bearing))*step/scale)
        if flight_zone(labels, *p) != zone or terrain_reason(p, scale, *layers) != "待现场核对":
            return "地形未排险"
        x, y = (int(v//STEP) for v in p)
        current = layers[-1][y, x]
        if level is not None and current != level:
            return "地形未排险"
        level = current
    return "待人工复看"


def audit(rows, route, labels, layers):
    region = route["region"]
    scale = METERS_PER_PIXEL[region]
    path = [(v["x"], v["y"]) for v in route["waypoints"]]
    cumulative = [0.]
    for a, b in zip(path, path[1:]):
        cumulative.append(cumulative[-1]+dist(a,b))
    heights, actions = [], []
    for h in route.get("heights") or ():
        s, d, _ = _project(path, cumulative, (h["x"],h["y"]))
        if d*scale <= 8:
            heights.append((s*scale, h["m"]))
    for a in route.get("actions") or ():
        s, _, _ = _project(path, cumulative, (a["x"],a["y"]))
        actions.append(s*scale)
    readings = list(straight_readings(rows, region, scale))
    result = Counter()
    # 不跨缺读、丢定位、调平和升降按键拼接。此处只做离线复查。
    selected = {p["t"] for p in readings}
    breaks = [v["t"] for v in rows if v.get("located_fix") is False or v.get("space")
              or v.get("ctrl") or "level_down_px" in v or "visual_miss" in v or "visual_wait" in v
              or ("visual_height" in v and v["t"] not in selected)
              or v.get("visual_gated") or ("w" in v and not v["w"])]
    history = []
    for p in readings:
        xy = p["x"], p["y"]
        s, d, _ = _project(path, cumulative, xy)
        p["s"] = s = s*scale
        if d*scale > 8 or flight_zone(labels, *xy) <= 0:
            history.clear()
            result["非明确平原或偏航"] += 1
            continue
        if history and (any(history[-1]["t"] <= t <= p["t"] for t in breaks)
                        or flight_zone(labels, history[-1]["x"], history[-1]["y"]) != flight_zone(labels, *xy)):
            history.clear()
        history = (history+[p])[-3:]
        owner = stable_reference(heights, s)
        if owner is None:
            result["缺稳定手飞参考"] += 1
        elif not steady(history, owner):
            result["未连续偏高"] += 1
        elif any(s-25 <= t <= s+60 for t in actions) or s+60 > cumulative[-1]*scale:
            result["邻近录制动作或段尾"] += 1
        else:
            result[corridor(xy, p["bearing"], scale, labels, layers)] += 1
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="单趟实跑目录")
    folder = parser.parse_args().folder
    region = None
    for (name, leg), rows in split(snapshot(folder/"log.jsonl")).items():
        if name != region:
            region = name
            layers = maps(region)
            labels = flight_zones(region) if layers[0] is not None else None
        path = folder.parent.parent/"routes"/f"full-{region}-{int(leg.split('/')[0]):02d}.json"
        route = json.loads(path.read_text(encoding="utf-8-sig"))
        if route["region"] != region:
            raise ValueError("路线区域不符")
        counts = audit(rows, route, labels, layers)
        print(region, leg, "直飞读数", sum(counts.values()), dict(counts))


if __name__ == "__main__":
    main()
