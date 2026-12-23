"""将 APbetterMap 预设中的笔画转成可跑路线。"""
import argparse
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apmap.bsm.render import METERS_PER_PIXEL
from apmap.bsm.store import read_route_file
from src.kibo.route import Route, Waypoint


def resample(points, step):
    result = [Waypoint(*points[0])]
    remaining = step
    for start, end in zip(points, points[1:]):
        length = math.dist(start, end)
        while remaining <= length:
            t = remaining / length
            result.append(Waypoint(*(a + (b - a) * t for a, b in zip(start, end))))
            remaining += step
        remaining -= length
        if math.dist((result[-1].x, result[-1].y), end) > 1e-7:
            result.append(Waypoint(*end))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preset", type=Path)
    parser.add_argument("--list", action="store_true", help="列出笔画")
    parser.add_argument("--stroke", type=int, help="笔画编号，从 1 开始，默认导出全部")
    parser.add_argument("--spacing", type=float, default=12, help="途径点间距（米）")
    args = parser.parse_args()
    (region, strokes), = read_route_file(args.preset).items()
    scale = METERS_PER_PIXEL[region]
    if args.list:
        for i, stroke in enumerate(strokes, 1):
            points = stroke["points"]
            length = sum(math.dist(a, b) for a, b in zip(points, points[1:])) * scale
            print(f"{i:2}  {len(points)} 点  {length:.1f} 米  起点 {points[0]}")
        return
    if (args.stroke is not None and not 1 <= args.stroke <= len(strokes)) or not math.isfinite(args.spacing) or args.spacing <= 0:
        parser.error("请检查笔画编号和间距，间距须为正数")
    selected = strokes if args.stroke is None else [strokes[args.stroke-1]]
    waypoints = []
    for stroke in selected:
        points = stroke["points"]
        if not points:
            parser.error("笔画没有坐标")
        sampled = resample(points, args.spacing / scale)
        sampled[0].stroke_start = True
        waypoints.extend(sampled)
    if not waypoints:
        parser.error("预设没有笔画")
    name = f"{args.preset.name.removesuffix('.apbroute.json')}-{args.stroke or 'all'}"
    path = ROOT / "user_data" / "routes" / f"{name}.json"
    if path.exists():
        parser.error(f"路线已存在：{path}，请先移走旧文件")
    path.parent.mkdir(parents=True, exist_ok=True)
    route = Route(name, region, waypoints, source="drawn")
    route.save(path)
    print(f"{path}（{len(route.waypoints)} 个途径点）\n起点 {(waypoints[0].x, waypoints[0].y)}，先传送到起点附近再开始")


if __name__ == "__main__":
    main()
