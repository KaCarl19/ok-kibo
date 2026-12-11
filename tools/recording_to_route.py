"""把手飞录制转换为带栖息地补线的离线分段路线。"""
import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo import susu
from src.kibo.planner import flight_edge_check, safe_drawing
from src.kibo.route import Route, Waypoint, avoid_field_obstacles


def nearest(lines, target):
    best = (math.inf, None, None, None)
    for i, line in enumerate(lines):
        for j, (a, b) in enumerate(zip(line, line[1:])):
            dx, dy = b[0]-a[0], b[1]-a[1]
            size = dx*dx + dy*dy
            t = min(1., max(0., ((target[0]-a[0])*dx + (target[1]-a[1])*dy)/size)) if size else 0.
            foot = a[0]+t*dx, a[1]+t*dy
            distance = math.dist(foot, target)
            if distance < best[0]:
                best = distance, i, j, foot
    return best


def add_spurs(lines, habitats, scale, allowed):
    distances = [nearest(lines, h)[0]*scale for h in habitats]
    before = sum(d <= 82 for d in distances)
    for target, original in zip(habitats, distances):
        if not 82 < original <= 150:
            continue
        distance, i, j, foot = nearest(lines, target)
        if distance*scale <= 82:
            continue
        # 最近的圆周落点被建筑覆盖时，也尝试半径内更靠近目标或两侧的落点。
        direction = math.atan2(foot[1]-target[1], foot[0]-target[0])
        tips = [target]
        for radius in (60., 30.):
            for step in range(16):
                angle = direction + math.tau*step/16
                tips.append((target[0] + radius/scale*math.cos(angle),
                             target[1] + radius/scale*math.sin(angle)))
        branch = None
        for tip in sorted(tips, key=lambda xy: math.dist(foot, xy)):
            if not allowed(tip, tip):
                continue
            try:
                branch = safe_drawing([Waypoint(*foot), Waypoint(*tip)], scale, allowed)
                break
            except ValueError:
                continue
        if branch is None:
            continue
        points = [(p.x, p.y) for p in branch]
        line = lines[i]
        excursion = points + points[-2::-1]
        if foot == line[j]:
            excursion = excursion[1:]
        if foot == line[j+1]:
            excursion = excursion[:-1]
        line[j+1:j+1] = excursion
    after = sum(nearest(lines, h)[0]*scale <= 82 for h in habitats)
    return before, after


def convert(recording, track, folder):
    route = Route.load(recording)
    metadata = json.loads(track.read_text(encoding="utf8"))
    scale = float(metadata["m_per_px"])
    if route.region not in susu.REGIONS.values() or metadata["region"] != route.region or not (scale > 0 and math.isfinite(scale)):
        raise ValueError("路线与轨迹地区或比例有误")
    allowed = flight_edge_check(route.region, scale)
    lines = []
    for _, stroke in route.strokes():
        if len(stroke) < 3:
            continue
        segment = Route(route.name, route.region, stroke)
        avoid_field_obstacles(segment, scale)
        points = safe_drawing(segment.waypoints, scale, allowed)
        lines.append([(p.x, p.y) for p in points])
    habitats = [(p.x, p.y) for p in susu.load().points if p.region == route.region and p.category == "kiboHabitat"]
    before, after = add_spurs(lines, habitats, scale, allowed)
    folder.mkdir(parents=True, exist_ok=True)
    total = 0.
    for i, line in enumerate(lines, 1):
        name = f"full-{route.region}-{i:02d}"
        Route(name, route.region, [Waypoint(*xy) for xy in line], arrive_m=10.).save(folder / (name+".json"))
        total += sum(math.dist(a, b)*scale for a, b in zip(line, line[1:]))
    print(f"82 米内栖息地：补线前 {before}/{len(habitats)}，补线后 {after}/{len(habitats)}，总长 {total:.1f} 米")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path, help="录制路线 JSON")
    parser.add_argument("--track", type=Path, help="配套轨迹，默认读取同名 .track.json")
    parser.add_argument("--output", "--output-dir", required=True, type=Path, help="输出文件夹")
    args = parser.parse_args()
    convert(args.recording, args.track or args.recording.with_suffix(".track.json"), args.output)


if __name__ == "__main__":
    main()
