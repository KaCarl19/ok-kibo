"""用同一套模拟、同一个扫到的标准，比较几套整图路线：要多久、飞了多远、传送几次、必扫的站位扫到多少、还要补飞几个、擦碰几次、离地多高。

    .venv/Scripts/python.exe -X utf8 tools/compare_routes.py --region xysg                    现用的和 staging 里的，各飞 3 趟
    .venv/Scripts/python.exe -X utf8 tools/compare_routes.py --region fls --new 目录 --seeds 1
    加 --flat 70：站位扫到的标准改成水平 70 米、高差 100 米；软件账上的两列一直是它自己的 100 米

在模拟里飞的是软件真正的导航代码（tools/sim_terrain_flight.py），坐骑、定位误差、偶尔丢定位都照实飞做。
飞之前照软件的规矩：先挪开山体，太长的在传送点附近切开，首尾离得近的两段接着飞不传送；自动排的（Route.designed）照样飞，不挪也不切。
加上补飞：漏掉的照软件自己的补飞排法（route_design.catch_up）估；飞不进去的地方由软件传送到首领旁边去看，不算漏，那一趟也没算时间。
录制路线的「中途传送」没算，实飞记录里没见它起过作用。
只读数据，不碰游戏，不改任何路线文件。约定见 docs/spec/route-design.md。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT / "tools", ROOT / "apmap", ROOT):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import sim_terrain_flight as sim  # noqa: E402
from src.kibo import snap, swept  # noqa: E402
from src.kibo.colliders import Table  # noqa: E402
from src.kibo.coverage import Coverage  # noqa: E402
from src.kibo.exact_ground import ExactGround  # noqa: E402
from src.kibo.game_data import NODATA, UNIT_M, Grid  # noqa: E402
from src.kibo.route import Route, Stuck, TransferRemainder, Waypoint  # noqa: E402
from src.kibo.route_cost import open_sky  # noqa: E402
from src.kibo.route_design import catch_up, flown_room, shut_in, spots_at  # noqa: E402
from src.kibo.swept import RULE, Rule  # noqa: E402

NAMES = {"xysg": "新芽山谷", "fls": "弗利斯城邦"}
TRANSFER_S = 26.         # 传送一次，从上一块飞完到重新骑好：12-22 两趟实飞 18 次，平均 26.7 秒，最短 15、最长 53
MOUNT_S = 8.             # 模拟里传送、骑乘占的时间，算总用时的时候换成上面那个数
CHAIN_M = 60.            # 下一段的起点离得这么近，软件不传送，直接接着飞
GIVE_UP_S = 3600.


@dataclass
class Flight:
    """一块在模拟里飞一趟的结果。track 每行是 (秒, x, y, 高度)；passed[k] 是经过第 k 个航点的时刻，零点是能起飞的那一刻。
    looks 是软件记账的每一拍 (秒, x, y, 高度, 误差)，都是它自己以为的，认不出位置的那拍是空的。扫没扫到，软件只按这些拍算：
    飞到最后一个点马上开始传送，后面就没有了。"""
    seconds: float
    metres: float
    transfers: int
    track: np.ndarray
    looks: np.ndarray
    passed: np.ndarray
    hits: list = field(default_factory=list)       # (秒, x, y)
    stuck: list = field(default_factory=list)
    jumps: list = field(default_factory=list)      # 照规矩切开、中间传送的 (秒, 实际比模拟里多花几秒)
    agl: np.ndarray = None


class _World(sim.World):
    """多记两样：每一刻的真实位置，擦碰发生的时刻。"""

    def _step(self, dt):
        before = len(self.hits)
        super()._step(dt)
        self.track.append((self.t, self.x, self.y, self.z))
        if len(self.hits) > before:
            self.bumps.append((self.t, self.x, self.y))


class _Grid(Grid):
    """和原来一样的高度图，只是一次查一个点时快得多：模拟里每 0.05 秒要查好几次。"""

    def at(self, x, z):
        i, j = math.floor((x - self.x0) / self.cell), math.floor((z - self.z0) / self.cell)
        if not (0 <= i < self.values.shape[1] and 0 <= j < self.values.shape[0]):
            return None
        raw = self.values.item(j, i)
        return None if raw == NODATA else raw * UNIT_M


class _Solids(Table):
    """和原来一样的碰撞体表，一次查一处快得多。"""

    def intervals(self, x, z):
        i, j = math.floor((x - self.x0) / self.cell), math.floor((z - self.z0) / self.cell)
        first, last, found = max(0, j - 1), min(self.nz, j + 2), []
        if first < last:
            for a in range(max(0, i - 1), min(self.nx, i + 2)):
                begin, end = self.starts.item(a * self.nz + first), self.starts.item(a * self.nz + last)
                if begin < end:
                    found += zip(self.lo[begin:end].tolist(), self.hi[begin:end].tolist())
        return sorted(found)


@lru_cache(maxsize=2)
def quick(ground):
    """同一份地面，换成上面两种查得快的表。查出来的数一个都不变。"""
    data, solids = ground.data, ground.data.solids
    grids = {name: _Grid(g.x0, g.z0, g.cell, np.array(g.values)) for name, g in (("ground", data.ground), ("surface", data.surface))}
    table = _Solids(solids.x0, solids.z0, solids.nx, solids.nz, solids.cell, solids.starts, solids.lo, solids.hi)
    return ExactGround(replace(data, solids=table, **grids), ground.clearance, ground._tops, ground._roof, ground._needs, ground._low)


def fly(region, ground, points, spot, seed, *, lost=sim.World.LOST_PER_MIN, hang=0., allowed=None, landings=None, cuts=()):
    """从落脚处 spot 起飞，照航点 points 飞完一块。被困时和任务一样：传送到断点附近再试一次，还不行就跳过那个点。
    lost、hang：每分钟丢几次定位、游戏卡住几次。landings(x, y) 给出再传送时的落脚处，不给就用 spot。cuts：飞到第几个航点之前先传送一次。"""
    ground = quick(ground)
    world = _World(ground, spot, np.random.default_rng(seed), region=region, pitch=sim.PITCH.get(region, 14.2), lost_per_min=lost,
                   hang_per_min=hang)
    world.bumps, looks = [], []
    nav = sim.navigator(world, ground)

    def look(fix):
        z = getattr(nav.owner_alt, "value", None) if fix else None
        looks.append((world.t, *((math.nan,) * 4 if z is None else (fix.x, fix.y, z, nav.owner_alt.sigma))))

    def observe(state, valid, severity):
        """和 sim.navigate 里的接法一样，测试会逐趟核对；多记一份软件看到的。"""
        look(state if valid else None)
        world.busy()

    def climbing(elapsed, steer=world.during):
        """边飞边升降时主循环停着，任务拿导航刚读到的位置记一拍（KiboRouteTask._book_while_holding）。"""
        let_go, fix = steer(elapsed), nav._exact_fix
        if fix is not None and fix.located and getattr(nav.owner_alt, "value", None) is not None:
            look(fix)
        return let_go
    nav.exact_allowed, nav.observe, world.during = allowed, observe, climbing
    route = Route("block", region, [Waypoint(*p) for p in points], arrive_m=10., replay=True)
    passed, stuck, jumps, tried, begin, transfers = np.full(len(points), np.nan), [], [], {}, 0, 0
    while begin < len(points) and world.t < GIVE_UP_S:
        if begin in cuts:
            jumps.append((world.t, TRANSFER_S - MOUNT_S))
        if transfers:
            world.forward(False)
            world.place(*(landings(*points[begin]) if landings else spot))
        transfers += 1
        world.sleep(MOUNT_S)
        nav.flight.height, nav.flight.teleport_pending = 0., True
        reached, stop = [begin], next((c for c in cuts if c > begin), len(points))

        def progress(lap, index, first=begin):
            reached[0] = first + index
            passed[:reached[0]] = np.where(np.isnan(passed[:reached[0]]), world.t, passed[:reached[0]])
        try:
            nav.walk(replace(route, waypoints=route.waypoints[begin:stop]), 1, progress=progress, teleported=True)
            progress(0, stop - begin)
            begin = stop
        except (Stuck, TransferRemainder):
            stuck.append((world.t, world.x, world.y))
            tried[reached[0]] = tried.get(reached[0], 0) + 1
            begin = reached[0] + (tried[reached[0]] > 1)
    end, metres = world.t, world.flown
    passed = np.where(np.isnan(passed), end, passed)
    track, looks = np.array(world.track), np.array(looks).reshape(-1, 5)
    track[:, 0] -= MOUNT_S
    looks[:, 0] -= MOUNT_S
    return Flight(end - MOUNT_S + (transfers - 1) * (TRANSFER_S - MOUNT_S), metres, transfers, track, looks, passed - MOUNT_S,
                  [(t - MOUNT_S, x, y) for t, x, y in world.bumps], [(t - MOUNT_S, x, y) for t, x, y in stuck],
                  [(t - MOUNT_S, more) for t, more in jumps], np.array(world.agl))


# ---- 软件会怎么飞这些文件 ----


@lru_cache(maxsize=2)
def software(region):
    """软件开飞前用到的几样判断：选传送点、哪里不让去、挪开山体。"""
    import cv2

    from apmap.bsm.regions import load_game_boundary
    from src.kibo import boss_territory, susu
    from src.kibo.boundary import MARGIN_M
    from src.kibo.exact_ground import ground_for
    from src.kibo.no_go import zones
    from src.kibo.planner import flight_edge_check
    from src.kibo.route import route_transfer
    from src.kibo.route_cost import stations
    from src.kibo.sweep_store import region_index
    ground, data = ground_for(region, 15.), susu.load()
    if ground is None:
        raise SystemExit(f"{NAMES[region]}没有本机数据包，不能模拟")
    scale, legal, areas = ground.scale, flight_edge_check(region, ground.scale), zones(region, ground.scale)
    points = region_index(data, region).points
    table = boss_territory.load(ROOT / "user_data" / "boss_territory.json")
    bosses = [(p.x, p.y, boss_territory.radius(table, region, (p.x, p.y))) for p in points if p.category == "地区首领"]
    gates = stations(region, ground, data)
    edges = [p.astype(np.float32) for p in load_game_boundary().get(region, ())]

    def inner(x, y):
        """离红线多少米，外面是负的。和 boundary.signed_distance 一样，只是不用每次重新换算。"""
        return max((cv2.pointPolygonTest(p, (float(x), float(y)), True) for p in edges), default=math.inf) * scale

    def gate(x, y, recorded=False, near=False):
        """软件从哪个传送点飞去 (x, y)，和 KiboRouteTask._select_transfer 一样：先看 150 米内最近的，连线不合法再到远处找合法的。
        recorded：主人录制的路线，连线不合法也照用。near：只看 150 米内连线合法的，切块时用。"""
        for reach in (150., 3000.)[:1 if near else 2]:
            if any(math.dist(g.icon, (x, y)) * scale <= reach for g in gates):
                icon = route_transfer(data, region, x, y, max_m=reach, allowed=legal, into_obstacle=recorded, next_legal=reach > 150.)
                if icon is not None and not (near and not legal((icon.x, icon.y), (x, y))):
                    return next((g for g in gates if g.icon == (icon.x, icon.y)), None)
        return None

    def allowed(a, b):
        """往旁边绕时不让去的地方，和 KiboRouteTask._exact_allowed 一样。"""
        return (inner(*b) >= MARGIN_M and not any(z.crosses(a, b) for z in areas)
                and not any(math.dist(b, (x, y)) * scale <= r < math.dist(a, (x, y)) * scale for x, y, r in bosses))

    def trespass(x, y):
        """飞进了哪种不该进的地方；没有是空的。"""
        if inner(x, y) < 0.:
            return "红线外"
        if any(z.contains((x, y)) for z in areas):
            return "禁飞区"
        return "首领领地" if any(math.dist((x, y), (u, v)) * scale <= r for u, v, r in bosses) else ""
    return SimpleNamespace(ground=ground, scale=scale, data=data, gate=gate, legal=legal, allowed=allowed, trespass=trespass,
                           bosses=[(x, y) for x, y, _ in bosses],
                           colonies=sorted({(round(p.x, 1), round(p.y, 1)) for p in points if p.category == "可捕捉奇波"}))


def _off_hills(route, soft):
    """软件开飞前把航点往旁边挪开山体和首领领地。用的就是任务里的那几个函数。"""
    from src.tasks import KiboRouteTask as task
    limits = task.KiboRouteTask._reroute_limits(SimpleNamespace(_boss_points=lambda r: soft.bosses, _colony_points=lambda r: soft.colonies),
                                                route.region, soft.scale)
    task._avoid_hills(route, None, limits.ok_point, limits.ok_leg, limits.keep_out, limits.keep_near, ground=soft.ground)


def cuts_of(route, soft):
    """「按传送点分块跑」开着时，太长的路线会在哪几个航点之前切开。软件另外还算飞回来要翻多高的坡，这里没算；
    实飞记录里两张图分成 14 块和 13 块，和这里算出来的一样。"""
    from src.kibo.route import block_cuts

    def near(w):
        station = soft.gate(w.x, w.y, near=True)
        return station and SimpleNamespace(x=station.icon[0], y=station.icon[1])
    return [i for _, i in block_cuts(route, soft.data, soft.scale, station=near)]


def as_flown(files, shift=True):
    """软件会把这些路线文件切成哪几块飞：[(文件名, 航点, 从哪个传送点出发, 是不是主人录制的)]。自动排的照样飞，别的先挪开山体、
    太长的切开（「贴地时绕开山体」「按传送点分块跑」都开着）。shift：假地图里没有山，测试时不挪。"""
    blocks = []
    for path in files:
        route = Route.load(path)
        soft = software(route.region)
        if shift and not route.designed:
            _off_hills(route, soft)
        cuts = [0, *(() if route.designed else cuts_of(route, soft)), len(route.waypoints)]
        for i, j in zip(cuts, cuts[1:]):
            points = [(w.x, w.y) for w in route.waypoints[i:j]]
            if not i and blocks and math.dist(blocks[-1][1][-1], points[0]) * soft.scale <= CHAIN_M:
                blocks[-1] = (blocks[-1][0], blocks[-1][1] + points, *blocks[-1][2:])    # 接着飞，不传送
                continue
            recorded = bool(route.actions)
            blocks.append((Path(path).stem, points, soft.gate(*points[0], recorded), recorded))
    return blocks


# ---- 比较 ----


def in_caves(region, places):
    """places [(x, y)] 里，飞不进去、跑完由软件传送到首领旁边去看的是第几个（KiboRouteTask._backfill_tour）。不归路线扫，也不算路线漏的。"""
    return {k for _, seen in shut_in(region, places) for k in seen}


@lru_cache(maxsize=2)
def spots_of(region):
    """路线必扫的站位：官方登记的（snap.stands），去掉飞不进去的。"""
    stands = snap.stands(region)
    if not stands:
        raise SystemExit(f"{NAMES[region]}没有本机刷新点资料，先照 src/kibo/snap.py 开头那句生成")
    shut = in_caves(region, [(s.x, s.y) for s in stands])
    return tuple(s for k, s in enumerate(spots_at(software(region).ground, stands)) if k not in shut)


@lru_cache(maxsize=2)
def open_map(region):
    return open_sky(region)


def flown_again(region, left):
    """漏掉的几处，软件跑完主线一起排成几程去补（KiboRouteTask._backfill_tour），大约几秒。"""
    return catch_up(open_map(region), left, legal=lambda station, p: software(region).gate(*p) == station).seconds if left else 0.


def ledgers(region, soft, flights):
    """照软件自己的两本账数一遍，都是 100 米那个标准：(swept.py 里没扫到几处，就是 tools/swept_report.py 打印的数；
    coverage.py 里跑完还要补飞的那几处；一共几处)。飞不进去、由软件传送去看的不算在内。"""
    places, data, none = swept.spots_for(region), soft.ground.data, np.zeros((0, 0))
    book = swept.Book(region, "", swept.Cells(region, data.version, soft.scale, none, none, none, none, data), places)       # 只数登记点，不记格子
    stands = [snap.Stand(k, name, x, y, None if math.isnan(z) else z)
              for k, name, x, y, z in zip(places.ids, places.names, *(v.tolist() for v in (places.x, places.y, places.base)))]
    again = Coverage(stands)
    for f in flights:
        book.begin()
        for t, x, y, z, sigma in f.looks.tolist():
            if math.isfinite(z):
                book.observe(t, x, y, z, sigma)
                again.observe_exact(t, (x, y), soft.scale, z, sigma, None, soft.ground.surface)
            else:
                book.lose(t)
                again.interrupt(t)
    shut = in_caves(region, list(zip(places.x.tolist(), places.y.tolist())))
    done = again.covered() | {places.ids[k] for k in shut}
    return (sum(k not in shut for k in np.flatnonzero(book.seen == swept.MISSED).tolist()),
            [s for s in stands if s.id not in done], len(places.ids) - len(shut))


def judge(region, blocks, spots, seed, rule=RULE, lost=sim.World.LOST_PER_MIN, hang=0.):
    """整套飞一趟，返回一行数字。"""
    soft, flights = software(region), []
    for k, (_, points, station, recorded) in enumerate(blocks):
        flights.append(fly(region, soft.ground, points, station.spot, seed * 1000 + k, lost=lost, hang=hang, allowed=soft.allowed,
                           landings=lambda x, y: (soft.gate(x, y, recorded) or station).spot))
    left = flown_room(rule, spots, soft.scale, [f.looks for f in flights])
    wrong = {}
    for f in flights:
        t = np.arange(0., f.track[-1, 0], .5)            # 每半秒看一眼
        for x, y in zip(*(np.interp(t, f.track[:, 0], f.track[:, k]) for k in (1, 2))):
            if why := soft.trespass(x, y):
                wrong[why] = wrong.get(why, 0.) + .5
    unseen, again, places = ledgers(region, soft, flights)
    minutes = (sum(f.seconds for f in flights) + TRANSFER_S * len(flights)) / 60
    return dict(minutes=minutes, total=minutes + flown_again(region, again) / 60, km=sum(f.metres for f in flights) / 1000,
                transfers=sum(f.transfers for f in flights), blocks=len(blocks), seen=int((left >= 0).sum()), spots=len(spots),
                points=len({s.key for s in spots}) - len({s.key for s, r in zip(spots, left) if r < 0}), all_points=len({s.key for s in spots}),
                unseen=unseen, again=len(again), places=places,
                hits=sum(len(f.hits) for f in flights), stuck=sum(len(f.stuck) for f in flights),
                agl50=float(np.median(np.concatenate([f.agl for f in flights]))), agl90=float(np.percentile(np.concatenate([f.agl for f in flights]), 90)),
                wrong=wrong, missed=[k for k, r in enumerate(left) if r < 0], flights=flights)


HEAD = ("| 路线 | 主飞（分钟） | 加上补飞 | 飞了（公里） | 传送（次） | 站位扫到 | 刷新点扫全 | 软件账上没扫到 | 还要补飞（个） | 擦碰（次） | 被困（次） | "
        "离地中位 / 九成（米） | 进禁区（秒） |")


def row(name, runs):
    """几趟合成表里的一行：用时给平均和范围，公里和离地给平均，别的一趟一趟照实列。"""
    get = lambda key: [r[key] for r in runs]
    each = lambda values: "、".join(str(v) for v in values)
    first = runs[0]
    return (f"| {name} | {np.mean(get('minutes')):.1f}（{min(get('minutes')):.1f}–{max(get('minutes')):.1f}） | {np.mean(get('total')):.1f} | "
            f"{np.mean(get('km')):.2f} | {each(get('transfers'))} | "
            f"{each(get('seen'))} / {first['spots']} | {each(get('points'))} / {first['all_points']} | {each(get('unseen'))} / {first['places']} | "
            f"{each(get('again'))} | {each(get('hits'))} | {each(get('stuck'))} | "
            f"{np.mean(get('agl50')):.0f} / {np.mean(get('agl90')):.0f} | {each(f'{sum(w.values()):.0f}' for w in get('wrong'))} |")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--region", choices=tuple(NAMES), required=True)
    parser.add_argument("--old", default=str(ROOT / "assets/routes/full"), help="现用路线的文件夹")
    parser.add_argument("--new", action="append", help="新路线的文件夹，可以给几个；默认 user_data/routes/staging")
    parser.add_argument("--seeds", default="1,2,3", help="飞哪几趟，逗号隔开")
    parser.add_argument("--flat", type=float, help="扫到的标准改成水平这么多米、高差 100 米")
    parser.add_argument("--lost", type=float, default=sim.World.LOST_PER_MIN, help="每分钟丢几次定位")
    parser.add_argument("--hang", type=float, default=0., help=f"往前飞时每分钟卡几次；后台很忙的那两趟实飞约 {sim.World.HANG_PER_MIN:.0f} 次")
    parser.add_argument("--save", help="数字存成 JSON")
    args = parser.parse_args()
    calm()
    rule = Rule(ball=math.inf, flat=args.flat, tall=100.) if args.flat else RULE
    spots, seeds = spots_of(args.region), [int(v) for v in args.seeds.split(",")]              # 没有数据包，这一句会说清楚再停下
    print(f"{NAMES[args.region]}：必扫 {len({s.key for s in spots})} 个刷新点、{len(spots)} 个站位；{rule.words()}，连着 1.5 秒算扫到\n")
    print(HEAD + "\n|" + "---|" * (HEAD.count("|") - 1), flush=True)
    kept = {}
    for k, folder in enumerate([args.old, *(args.new or [str(ROOT / "user_data/routes/staging")])]):
        files = sorted(Path(folder).glob(f"full-{args.region}-*.json"))
        if not files:
            print(f"（{folder} 里没有这张图的路线）")
            continue
        blocks = as_flown(files)
        runs = [judge(args.region, blocks, spots, seed, rule, args.lost, args.hang) for seed in seeds]
        name = "/".join(Path(folder).parts[-2:]) if k else "现用的录制路线"
        print(row(name, runs), flush=True)
        kept[name] = [{key: v for key, v in r.items() if key != "flights"} for r in runs]
    if args.save:
        Path(args.save).write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")


def calm():
    """最低优先级、单线程：主人在用电脑。"""
    import cv2
    import psutil
    psutil.Process().nice(psutil.IDLE_PRIORITY_CLASS)
    cv2.setNumThreads(1)


if __name__ == "__main__":
    main()
