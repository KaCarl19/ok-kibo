"""给一张图自动排整图路线：能出特殊奇波的刷新点全扫到，总用时尽量短。写进 user_data/routes/staging，不动现用的路线。

    .venv/Scripts/python.exe -X utf8 tools/design_routes.py --region xysg              一块飞过 2.5 公里、又经过传送点附近才切
    加 --long：不限块长，少传送几次，写进 staging/long。飞得越久高度推算漂得越多，太长的块没有实飞过
    加 --flat 70：扫到的标准改成水平 70 米、高差 100 米，写进 staging/flat70
    加 --reach 300：照 300 米的扫描范围排，写进 staging/r300
    加 --seed 2：换一个种子。同一个种子、同一份数据，每次排出来都一样

一张图六到八分钟。排好以后用 tools/compare_routes.py 和现用路线比。只读数据，不碰游戏。约定见 docs/spec/route-design.md。

飞这些路线要把「贴地 30 米（试验）」打开、贴地离地高度 15 米。软件认得出是自动排的，不会再挪航点、切块、中途传送。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.kibo.route import Route, Waypoint  # noqa: E402
from src.kibo.route_cost import open_sky  # noqa: E402
from src.kibo.route_design import Options, design  # noqa: E402
from src.kibo.swept import Rule, rule_now  # noqa: E402
from tools import compare_routes as cr  # noqa: E402

STAGING = ROOT / "user_data/routes/staging"
LAND_M = 8.              # 传送落地离登记的落脚处最远这么远（实飞 3 到 7 米）


def pilot(region, max_m=Options.block_m):
    """给 design 用的三样：在模拟里飞一块；软件从那里起飞会不会选这个传送点、连线合不合法；比 max_m 米长的块该在哪里切开（0 是不切）。"""
    soft = cr.software(region)

    def cut(points):
        cuts = cr.cuts_of(Route("block", region, [Waypoint(*p) for p in points]), soft, max_m) if max_m else ()
        return [(i, soft.gate(*points[i], near=True)) for i in cuts]

    def fly(points, station, seed):
        return cr.fly(region, soft.ground, points, station.spot, seed, lost=0., allowed=soft.allowed, cuts=[i for i, _ in cut(points)],
                      landings=lambda x, y: (soft.gate(x, y) or station).spot)

    def legal(station, point):
        """人落地会偏几米，偏了以后连线也要合法：不合法软件就不直飞了。"""
        x, y = station.spot
        around = [(x + LAND_M / soft.scale * u, y + LAND_M / soft.scale * v) for u, v in ((1, 0), (-1, 0), (0, 1), (0, -1))]
        return (soft.gate(*point, near=True) == station and soft.legal(station.spot, point)
                and all(soft.legal(p, point) for p in around if soft.legal(p, p)))
    return fly, legal, cut


def written(folder, region):
    """这个工具上次在这里写的同一张图的路线。有别人放的就停下，什么都不动。"""
    paths = sorted(Path(folder).glob(f"full-{region}-*.json"))
    for path in paths:
        try:
            ours = json.loads(path.read_text(encoding="utf-8"))["mesh_metadata"]["planner"] == "route_design"
        except (ValueError, KeyError, TypeError):
            ours = False
        if not ours:
            raise SystemExit(f"{path} 不是这个工具写的，先挪走再排")
    return paths


def report(plan, options, version):
    """排完以后的说明，和路线放在一起。"""
    return dict(region=plan.region, data_version=version, seed=options.seed, rule=(options.rule or rule_now()).words(), minutes=round(plan.seconds / 60, 1),
                blocks=[dict(station=b.station.name, minutes=round(b.seconds / 60, 2), metres=round(b.metres)) for b in plan.blocks],
                cannot_scan=[dict(point=s.key, name=s.name, x=round(s.x), y=round(s.y), why=why) for s, why in plan.missed],
                sometimes_missed=[dict(point=s.key, name=s.name, x=round(s.x), y=round(s.y), times=n) for s, n in plan.late], steps=list(plan.log))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--region", choices=tuple(cr.NAMES), required=True)
    parser.add_argument("--long", action="store_true")
    parser.add_argument("--flat", type=float)
    parser.add_argument("--reach", type=int, help="游戏扫一次扫多少米，不给就照现在设的")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--search", type=int, default=Options.search, help="找走法时，每遍改多少次")
    parser.add_argument("--tries", type=int, default=Options.tries, help="照模拟修的时候，第一遍每块最多改几次，后面几遍减半")
    parser.add_argument("--out", help="写到哪个文件夹")
    args = parser.parse_args()
    cr.calm()
    begin = time.time()
    say = lambda text: print(f"{time.time() - begin:4.0f} 秒  {text}", flush=True)
    rule = Rule(ball=math.inf, flat=args.flat, tall=100.) if args.flat else Rule(ball=args.reach) if args.reach else rule_now()
    options = Options(rule=rule, block_m=0. if args.long else Options.block_m, seed=args.seed, search=args.search, tries=args.tries)
    folder = Path(args.out) if args.out else STAGING / "/".join(filter(None, ("long" if args.long else "", f"flat{args.flat:.0f}" if args.flat else "", f"r{args.reach}" if args.reach else "")))
    old, sky = written(folder, args.region), open_sky(args.region)
    if sky is None:
        raise SystemExit("本机没有这张图的数据包，排不了")
    spots = cr.spots_of(args.region)
    say(f"{cr.NAMES[args.region]}：必扫 {len({s.key for s in spots})} 个刷新点、{len(spots)} 个站位；{rule.words()}")
    plan = design(sky, spots, options, *pilot(args.region, options.block_m), say)
    folder.mkdir(parents=True, exist_ok=True)
    for path in old:
        path.unlink(missing_ok=True)
    version = sky.ground.data.version
    paths = plan.save(folder, data_version=version)
    (folder / f"plan-{args.region}.json").write_text(json.dumps(report(plan, options, version), ensure_ascii=False, indent=1), encoding="utf-8")
    say(f"排好了：约 {plan.seconds / 60:.1f} 分钟，{len(plan.blocks)} 块，{sum(b.metres for b in plan.blocks) / 1000:.1f} 公里；写了 {len(paths)} 个文件到 {folder}")
    for spot, why in plan.missed:
        print(f"  扫不到 {spot.name}（地图 {spot.x:.0f}, {spot.y:.0f}）：{why}")
    if plan.late:
        print(f"  换 {len(options.checks)} 趟飞还会漏：{'、'.join(f'{s.name}（地图 {s.x:.0f}, {s.y:.0f}，漏 {n} 趟）' for s, n in plan.late)}")


if __name__ == "__main__":
    main()
