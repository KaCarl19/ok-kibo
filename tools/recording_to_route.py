"""把手飞录制转换为带栖息地补线的离线分段路线。"""
import argparse
import json
from dataclasses import replace
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo import susu
from src.kibo.planner import flight_edge_check, safe_drawing
from src.kibo.route import Route, Waypoint, avoid_field_obstacles


from route_avoid_cloud import in_cloud  # noqa: E402  同目录工具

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


def owner_actions(keys, samples, press_keys=("Space", "Ctrl"), merge_s=.25):
    """从 100 Hz 按键记录取出每次空格/Ctrl 按住的时段，配上当时的地图位置和是否按着 W。"""
    held, start, episodes = {"W": False}, {}, []
    for t, key, down in sorted(keys.get("events", []), key=lambda e: e[0]):
        if key == "W":
            held["W"] = bool(down)
        if key not in press_keys:
            continue
        if down and key not in start:
            start[key] = (t, not held["W"])
        elif not down and key in start:
            t0, hover = start.pop(key)
            last = next((e for e in reversed(episodes) if e[1] == key), None)
            if last and t0 - last[0] - last[2] <= merge_s:
                last[2] = t - last[0]
            else:
                episodes.append([t0, key, t - t0, hover])
    located = [(s["t"], s["x"], s["y"]) for s in samples if s.get("located") and s.get("x") is not None]
    times = [t for t, _, _ in located]
    import bisect
    result = []
    for t0, key, dur, hover in episodes:
        i = bisect.bisect_left(times, t0)
        near = [located[k] for k in (i-1, i) if 0 <= k < len(located)]
        if not near:
            continue
        nt, x, y = min(near, key=lambda r: abs(r[0]-t0))
        if abs(nt - t0) > 1.5 or dur < .05:
            continue
        result.append({"x": round(x, 1), "y": round(y, 1), "key": "up" if key == "Space" else "down",
                       "dur": round(dur, 2), "hover": bool(hover and key == "Space"), "t": round(t0, 2)})
    return result


def assign_actions(lines, actions, scale, max_m=40.):
    """每个动作归到离它最近的分段（40 米内）；保持录制时间顺序。"""
    out = [[] for _ in lines]
    for a in actions:
        d, i, _, _ = nearest(lines, (a["x"], a["y"]))
        if i is not None and d * scale <= max_m:
            out[i].append(a)
    return out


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


def safe_pieces(points, scale, allowed, min_points=3):
    """逐边校验；某两点之间没有安全绕行路径时在这里断开，自动跑图会传送跨过这段。"""
    pieces, current = [], []
    for point in points:
        xy = point.x, point.y
        if not allowed(xy, xy):
            continue  # 障碍内的采样点：由前后点之间的绕行代替
        if not current:
            current = [point]
            continue
        try:
            leg = safe_drawing([current[-1], point], scale, allowed)
        except ValueError:
            if len(current) >= min_points:
                pieces.append(current)
            current = [point]
            continue
        current.extend(leg[1:])
    if len(current) >= min_points:
        pieces.append(current)
    return pieces


def despike(line, scale, min_m=20., track=(), keep_m=15.):
    """去掉「出去又折回来」的尖角点——只去主人轨迹 15 米外的（转换拼接产生的假尖角）。
    主人真飞过的往返要保留：反复删尖端会把整段往返吃掉，只剩一条穿过风车的捷径直线
    （实跑 2026-12-10 弗利斯第 2 段 (2660,2106)→(2844,2336) 连撞两次）。"""
    out = list(line)
    flown = lambda p: any(math.dist(p, q) * scale <= keep_m for q in track)
    changed = True
    while changed and len(out) >= 3:
        changed = False
        for i in range(1, len(out) - 1):
            a, b, c = out[i - 1], out[i], out[i + 1]
            ab, bc = math.dist(a, b), math.dist(b, c)
            if min(ab, bc) * scale > min_m and math.dist(a, c) < .3 * min(ab, bc) and not flown(b):
                del out[i]
                changed = True
                break
    return out


def convert(recording, track, folder, spurs=False, detour=False):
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
        # 手飞常从城里/建筑旁的传送点起步（fls 第二张图首点在城区）：首尾落在障碍或禁飞区的点去掉，
        # 自动跑图会传送到最近的合法传送点再接上这条线。Claude 2026-12-10
        stroke = list(stroke)
        # 不绕行时保留主人整笔（主人 2026-12-11：去掉首点后起点离主人用的传送点 99 米，「传送点过远」）
        while detour and stroke and not allowed((stroke[0].x, stroke[0].y), (stroke[0].x, stroke[0].y)):
            stroke.pop(0)
        while detour and stroke and not allowed((stroke[-1].x, stroke[-1].y), (stroke[-1].x, stroke[-1].y)):
            stroke.pop()
        if len(stroke) < 3:
            print(f"一笔几乎全在障碍/禁飞区内，跳过（{len(stroke)} 点）")
            continue
        stroke[0] = replace(stroke[0], stroke_start=True)
        segment = Route(route.name, route.region, stroke)
        # 不再按自动跑图积累的障碍点绕行：绕行点不在主人轨迹上，最远偏 100 米，反而撞进风车/石墙
        # （实跑 2026-12-10 弗利斯第 2 段）。主人飞过的线就是能飞的线。Claude
        # 默认完全照主人飞的线：地图标的建筑/悬崖区他实际飞过，按地图绕行会偏到 100 米外撞上真障碍
        # （实跑 2026-12-10 弗利斯第 2 段）。--detour 保留旧的逐边绕行。Claude
        pieces = safe_pieces(segment.waypoints, scale, allowed) if detour else [segment.waypoints]
        for piece in pieces:
            lines.append([(p.x, p.y) for p in piece])
    habitats = [(p.x, p.y) for p in susu.load().points if p.region == route.region and p.category == "kiboHabitat"]
    if spurs:
        before, after = add_spurs(lines, habitats, scale, allowed)
    else:
        # 主人 2026-12-10：路线只按他飞的线，不加突出去的折返直线（会扎进建筑区）
        before = after = sum(1 for h in habitats if nearest(lines, h)[0] * scale <= 82)
    if not spurs:
        flown = [(s["x"], s["y"]) for s in metadata.get("samples", []) if s.get("located")]
        lines = [despike(line, scale, track=flown) for line in lines]
    keys_file = Path(str(recording)).with_suffix(".keys.json")
    actions = []
    if keys_file.is_file():
        actions = owner_actions(json.loads(keys_file.read_text(encoding="utf8")), metadata.get("samples", []))
    per_line = assign_actions(lines, actions, scale)
    print(f"主人升降操作：{len(actions)} 次，归入分段 {sum(map(len, per_line))} 次")
    folder.mkdir(parents=True, exist_ok=True)
    total = 0.
    for i, line in enumerate(lines, 1):
        name = f"full-{route.region}-{i:02d}"
        # 主人 2026-12-11：不从云里跑。云里的航点去掉（首尾保留），线直接连过去
        cloudless = [xy for k, xy in enumerate(line) if k in (0, len(line) - 1) or not in_cloud(route.region, *xy[:2])]
        line = cloudless if len(cloudless) >= 3 else line
        Route(name, route.region, [Waypoint(*xy) for xy in line], arrive_m=10.,
              actions=per_line[i-1]).save(folder / (name+".json"))
        total += sum(math.dist(a, b)*scale for a, b in zip(line, line[1:]))
    print(f"82 米内栖息地：补线前 {before}/{len(habitats)}，补线后 {after}/{len(habitats)}，总长 {total:.1f} 米")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path, help="录制路线 JSON")
    parser.add_argument("--track", type=Path, help="配套轨迹，默认读取同名 .track.json")
    parser.add_argument("--output", "--output-dir", required=True, type=Path, help="输出文件夹")
    parser.add_argument("--spurs", action="store_true", help="给漏扫群落加短折返线（默认不加，只按手飞的线）")
    parser.add_argument("--detour", action="store_true", help="按地图障碍逐边绕行（默认不绕，完全照手飞的线）")
    args = parser.parse_args()
    convert(args.recording, args.track or args.recording.with_suffix(".track.json"), args.output, args.spurs, args.detour)


if __name__ == "__main__":
    main()
