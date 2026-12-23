"""离线复核传送站附近干地及示例短线。只读公开点位和本机网格，不连接游戏。"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from copy import deepcopy
from math import ceil, cos, dist, sin, tau
from types import SimpleNamespace
from unicodedata import normalize

from src.kibo import patrol, susu
from src.kibo.air_line import crosses_caution, footprint, projected
from src.kibo.habitat_patrol import safe_path
from src.kibo.nearby_patrol import origin_issue
from src.kibo.patrol_mesh import apc_batch, apc_local, apc_network, apc_pilots
from src.kibo.patrol_mesh.apc_entry import vertical_issue
from src.kibo.patrol_mesh.apc_flight import Flight, Hold, coordinate, finite, require
from src.kibo.patrol_mesh.corridor import guarded

# 3.83、8.52、11.94 是历史复核半径。不能据此预测下一次传送的方向或距离。
RADII = (0., .5, 1., 1.5, 2., 3.83, 4., 6., 8., 8.52, 10., 11.94, 12., 15.)
SCENARIOS = apc_batch.SCENARIOS + apc_pilots.EXTRA
TYPES = ("transfer", "subTransfer")


def stopped():
    return False


def name_key(text):
    require(isinstance(text, str) and text.isprintable(), "站点名称无效")
    return "".join(c for c in normalize("NFKC", text).casefold() if c.isalnum())


def unique_station(catalog, region, sid):
    """仅判断静态目录身份。不从相似名字、缺字或同名条目推断真实菜单选项。"""
    require(region in patrol.REGIONS and isinstance(sid, str) and sid.strip(), "区域或编号不明")
    records = [p for p in catalog.points if p.region == region and p.category == "transfer"]
    selected = [p for p in records if p.sid == sid]
    require(len(selected) == 1, "站点编号缺失或重复")
    station = selected[0]
    require(station.sub in TYPES and coordinate((station.x, station.y)), "过图入口或无效站点")
    key = name_key(station.name)
    require(key and sum(name_key(p.name) == key for p in records) == 1, "站点名称缺失或不唯一")
    return station


def ring(center, scale, radius):
    require(coordinate(center) and finite(scale, radius) and scale > 0 and 0 <= radius <= 15., "偏移参数无效")
    if radius == 0.:
        return (tuple(center),)
    return tuple((center[0] + radius*cos(k*tau/8)/scale, center[1] + radius*sin(k*tau/8)/scale)
                 for k in range(8))


def dry(t, blocked, point):
    require(coordinate(point) and t.allowed(point, point), "超出允许范围")
    require(not crosses_caution(t, blocked, point, point), "与避让区相交")
    return t.ground(point)  # 所有命中必须是同一高度的非水面。


def walk_strip(t, volumes, blocked, start, end, cancel=stopped):
    """中心脚下或短步行带。横向每半米、纵向每四分之一米检查，逐米查三角面及体素。"""
    require(coordinate(start) and coordinate(end), "起终点无效")
    length = dist(start, end) * t.scale
    require(0 <= length <= 15.000001 and t.allowed(start, end), "地面核对范围无效")
    require(not crosses_caution(t, blocked, start, end), "步行带与避让区相交")
    rows = []
    steps = ceil(length*4)
    sx, sy = (0., 0.) if not steps else ((end[0]-start[0])/steps, (end[1]-start[1])/steps)
    dx, dy = (1./t.scale, 0.) if not steps else ((end[0]-start[0])/length, (end[1]-start[1])/length)
    centers = []
    for i in range(steps+1):
        require(not cancel(), "已取消")
        x, y = start[0]+sx*i, start[1]+sy*i
        centers.append(projected(t.mesh, (x, y)))
        samples = [(x-dy*d, y+dx*d) for d in (-1., -.5, 0., .5, 1.)]
        if not steps:
            samples.extend([(x-dx*d, y-dy*d) for d in (-1., -.5, .5, 1.)])
        heights = [dry(t, blocked, p) for p in samples]
        require(all(abs(a-b) <= .32 for a, b in zip(heights[:4], heights[1:5])), "横坡或台阶")
        if not steps:
            require(max(heights)-min(heights) <= .5, "脚下高差")
        if rows:
            require(all(abs(a-b) <= .64*length/steps for a, b in zip(heights, rows[-1])), "纵坡或台阶")
        rows.append(heights)
    for i in range(0, max(1, steps), 4):
        require(not cancel(), "已取消")
        j = min(steps, i+4)
        bands = guarded(t.mesh, volumes, centers[i], centers[j], 1.)
        lo, hi = min(map(min, rows[i:j+1])), max(map(max, rows[i:j+1]))
        require(any(a <= lo+.5 and b >= hi+2.5 for a, b in bands or ()), "近地净空不足")


def area_clear(t, volumes, blocked, start, end, height):
    """2 米落点扰动叠加 3 米原通道，保守检查第一段及起飞柱。"""
    if (not coordinate(start) or not coordinate(end) or not finite(height)
            or not t.allowed(start, end) or dist(start, end)*t.scale > t.max_segment):
        return False
    a, b = projected(t.mesh, start), projected(t.mesh, end)
    parts = max(1, ceil(dist(a, b)/30.))
    previous = a
    for i in range(1, parts+1):
        point = tuple(x+(y-x)*i/parts for x, y in zip(a, b))
        if not blocked.isdisjoint(footprint(previous, point, margin=4.)):
            return False
        previous = point
    floor = t.ground(start)
    ceiling = height + Flight.max_error + 2.
    launch = guarded(t.mesh, volumes, a, a, 5.) or ()
    if not floor < height or not any(lo <= floor+2 and hi > ceiling for lo, hi in launch):
        return False
    path = guarded(t.mesh, volumes, a, b, 5.) or ()
    return any(lo <= height-Flight.max_error-2 and hi > ceiling for lo, hi in path)


def checked_call(fn, *args, cancel=stopped):
    require(not cancel(), "已取消")
    try:
        fn(*args)
    except Hold as exc:
        if str(exc) in ("已取消", "已停止") or cancel():
            raise
        return str(exc)
    return None

class Survey:
    def __init__(self, t, volumes, catalog, cancel=stopped):
        require(not cancel(), "已取消")
        require(t.region in patrol.REGIONS and tuple(t.mesh.map_params) == patrol.PROJECTIONS[t.region]
                and t.scale == patrol.PROJECTIONS[t.region][2]/8192, "地图投影不一致")
        self.t, self.volumes, self.catalog, self.cancel = t, volumes, catalog, cancel
        self.blocked = apc_network.caution_cells(t, catalog)
        require(self.blocked, "缺少避让区")
        self.cells = apc_network.nodes(t, volumes, catalog)
        require(not cancel() and self.cells, "已取消或缺少空中方格")

    def station(self, p):
        """目录中心及 1.5 米八向，分开统计落脚、起飞、离开中心的地面走廊。"""
        t, blocked = self.t, self.blocked
        require(p.region == t.region and coordinate((p.x, p.y)), "区域或站点无效")
        a = (p.x, p.y)
        stats, failures = Counter(), Counter()
        levels = []
        for point in (a, *ring(a, t.scale, 1.5)):
            require(not self.cancel(), "已取消")
            try:
                levels.append(dry(t, blocked, point))
            except Hold as error:
                failures[str(error)] += 1
                continue
            stats["干地"] += 1
            if not vertical_issue(t, [point]):
                stats["垂直"] += 1
            issue = checked_call(walk_strip, t, self.volumes, blocked, point, point, self.cancel, cancel=self.cancel)
            if not issue:
                stats["落脚"] += 1
            else:
                failures[issue] += 1
            if point != a:
                issue = checked_call(walk_strip, t, self.volumes, blocked, a, point, self.cancel, cancel=self.cancel)
                if not issue:
                    stats["步行带"] += 1
        spread = max(levels)-min(levels) if levels else None
        try:
            reason = origin_issue(t, self.cells, blocked, a)
            wide = not reason and area_clear(t, self.volumes, blocked, a, a, t.ground(a)+18.)
        except Hold as error:
            reason, wide = str(error), False
        require(not self.cancel(), "已取消")
        return dict(name=p.name, counts=dict(stats), rejects=dict(failures), issue=reason, wide=bool(wide),
                    spread_m=round(spread, 3) if spread is not None else None,
                    static=bool(wide and stats["落脚"] == stats["垂直"] == 9 and
                                stats["步行带"] == 8 and spread <= .5))

    def sample(self, point, leg, span):
        """落点不沿用目录中心的高度或避让结论。原计划不合格时不自动换高。"""
        t = self.t
        dry(t, self.blocked, point)
        require(safe_path(t, self.blocked, point, leg["route"]), "首段或后续段进入避让区")
        issue = vertical_issue(t, [point])
        require(not issue, issue)
        node = tuple(leg["route"][0])
        station = SimpleNamespace(x=point[0], y=point[1])
        windows = apc_network.entry_windows(t, station, node, span)
        require(windows, "入口无通道")
        altitude = leg["entry"]["y"]
        require(min(lo for lo, _ in windows) == altitude, "入口高度需重算")
        answer = patrol._pilot_model(t, tuple(point), leg, SCENARIOS, self.blocked, self.cancel)
        require(len(SCENARIOS) == answer["cases"] == 9, "模拟不完整")

    def offsets(self, station, leg, center=None, radii=RADII):
        """center 可传同区新定位做纯几何复核。函数不读取定位，也不判定到站或触地。"""
        t = self.t
        require(station.region == t.region and leg["entry"]["station"] == station.sid, "区域或入口不符")
        anchor = (station.x, station.y)
        require(center is None or coordinate(center), "位置无效")
        center = tuple(center) if center is not None else anchor
        require(coordinate(center) and dist(anchor, center)*t.scale <= 15., "超出站点复核范围")
        node = tuple(leg["route"][0])
        span = self.cells[node]
        first = apc_network.pixel(t.mesh, apc_network.world(node))
        try:
            wide = area_clear(t, self.volumes, self.blocked, center, first, leg["entry"]["y"])
        except Hold:
            wide = False
        results = []
        for radius in radii:
            failures = Counter()
            points = ring(center, t.scale, radius)
            for point in points:
                issue = checked_call(self.sample, point, leg, span, cancel=self.cancel)
                if issue:
                    failures[issue] += 1
            results.append(dict(radius_m=radius, total=len(points), passed=len(points)-sum(failures.values()),
                                rejected=dict(failures)))
        require(not self.cancel(), "已取消")
        return dict(name=station.name, wide_entry=wide, offsets=results)


def _verified_examples(survey, source, report):
    """按主项目预检重新计算旧摘要。只改内存副本，并独立复核清单、跨度、覆盖与九组统计。"""
    t = survey.t
    current = deepcopy(report)
    subset = current[t.region]
    selected = []
    rejected = []
    for leg in subset["legs"]:
        require(not survey.cancel(), "已取消")
        station = unique_station(survey.catalog, t.region, leg["entry"]["station"])
        origin = (station.x, station.y)
        try:
            dry(t, survey.blocked, origin)
            require(safe_path(t, survey.blocked, origin, leg["route"]), "计划航段进入避让区")
            for key, scenarios in (("model", apc_batch.SCENARIOS), ("cross_check", apc_pilots.EXTRA)):
                leg[key] = patrol._pilot_model(t, origin, leg, scenarios, survey.blocked, survey.cancel)
        except Hold as error:
            if str(error) in ("已取消", "已停止") or survey.cancel():
                raise
            subset["missing"].extend(uid for v in leg["visits"] for uid in v["ids"])
            rejected.append(dict(area=leg["area"], name=station.name, issue=str(error),
                                 wide_entry=False, offsets=[]))
        else:
            selected.append(leg)
    subset["legs"] = selected
    verified = apc_pilots.checked(source, current, t, survey.volumes, survey.catalog)
    require(not survey.cancel(), "已取消")
    return verified, rejected


def examples(survey, source, report):
    verified, results = _verified_examples(survey, source, report)
    for leg in verified:
        p = unique_station(survey.catalog, survey.t.region, leg["entry"]["station"])
        results.append(dict(area=leg["area"], issue=None, **survey.offsets(p, leg)))
    return sorted(results, key=lambda item: item["area"])


def landing_review(survey, region, sid, xy):
    """只读真实落点的几何对照。不接入现场、保存位置或确认到站。"""
    t = survey.t
    require(not survey.cancel() and region == t.region and coordinate(xy), "已取消或位置与区域不符")
    xy = tuple(xy)
    station = unique_station(survey.catalog, region, sid)
    gap = dist(xy, (station.x, station.y))*t.scale
    require(gap <= 15., "超出站点复核范围")
    result = dict(region=region, offset_m=round(gap, 2), grounded=False, height=None,
                  executable=False, verified=False, scanned=0, route=None, geometry_consistent=False)
    nearby = SimpleNamespace(region=region, name=station.name, x=xy[0], y=xy[1])
    result["footing"] = survey.station(nearby)
    folder = t.verified_folder
    require(folder.name == apc_local.VERSION and t.mesh.version == apc_local.VERSION, "地形版本不一致")
    source, report, _ = patrol.pilots(folder, survey.catalog)
    matches = [leg for leg in report[region]["legs"] if leg["entry"]["station"] == sid]
    if not matches:
        return dict(result, issue="本站没有对应的示例短线")
    require(len(matches) == 1, "站点对应多条短线，需指定计划")
    verified, rejected = _verified_examples(survey, source, report)
    for row in rejected:
        if row["area"] == matches[0]["area"]:
            return dict(result, issue=row["issue"])
    legs = [leg for leg in verified if leg["entry"]["station"] == sid]
    require(len(legs) == 1, "未找到匹配的已复核入口")
    summary = survey.offsets(station, legs[0], center=xy, radii=(0., 1.5))
    result["route"] = summary
    probes = [(r["radius_m"], r["total"], r["passed"]) for r in summary["offsets"]]
    require(not survey.cancel(), "已取消")
    if not result["footing"]["static"]:
        return dict(result, issue="实际落点周围步行或起飞条件不足")
    if not summary["wide_entry"]:
        return dict(result, issue="起飞柱或首段的扩大范围未通过")
    if probes != [(0., 1, 1), (1.5, 8, 8)]:
        return dict(result, issue="落点及周围的原高度复核不完整")
    return dict(result, geometry_consistent=True, issue=None)


def audit(folder, region, *, cancel=stopped, with_offsets=True):
    require(folder.name == apc_local.VERSION and region in patrol.REGIONS, "地图或版本不符")
    catalog = susu.load()
    t = apc_local.load(folder, region, catalog)
    volumes = apc_local.cached(folder, region)
    survey = Survey(t, volumes, catalog, cancel)
    result = dict(region=region, stations=[], examples=[], executable=False, grounded=False,
                  unlocked=None, cost_verified=False, scanned=0)
    for p in catalog.points:
        if p.region != region or p.category != "transfer" or p.sub not in TYPES:
            continue
        try:
            station = unique_station(catalog, region, p.sid)
        except Hold as error:
            # 目录中存在与跨区门同名的普通图标。拒绝该站且继续复核无歧义的项。
            result["stations"].append(dict(name=p.name, counts={}, static=False, issue=str(error)))
        else:
            result["stations"].append(survey.station(station))
    require(not cancel(), "已取消")
    if with_offsets:
        source, report, _ = patrol.pilots(folder, catalog)
        result["examples"] = examples(survey, source, report)
    require(not cancel(), "已取消")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", choices=tuple(patrol.REGIONS), help="只核对指定区域")
    parser.add_argument("--stations-only", action="store_true", help="仅做站点静态核对")
    args = parser.parse_args()
    folder = patrol.DATA / "terrain_local" / apc_local.VERSION
    try:
        reports = [audit(folder, r, with_offsets=not args.stations_only)
                   for r in ((args.region,) if args.region else patrol.REGIONS)]
    except (ValueError, KeyError, TypeError, IndexError, OSError):
        parser.exit(1, "复核未完成，请核对地形、路线和站点目录。\n")
    print(json.dumps(dict(note="仅为静态抽样，不确认解锁、免费、到站、触地或实扫。", regions=reports),
                     ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
