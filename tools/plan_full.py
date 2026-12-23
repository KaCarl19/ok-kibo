"""整图全覆盖规划：假设今天什么都没扫，给每张大地图生成覆盖全部奇波点（含首领）的分段路线 + 预览图。

用法：.venv/Scripts/python.exe tools/plan_full.py [xysg fls] [--minutes 5]
输出：user_data/routes/staging/<区域>/ 下的路线和待审核预览图
只读素素点位与地图边界，不读扫图存档、不碰游戏。
"""
import argparse
import json
from tempfile import TemporaryDirectory
import sys
from math import cos, dist, sin, tau
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from src.kibo.run_stats import attempts
from src.kibo.obstacles import BUFFER_M, raster, regional
from src.kibo.terrain import approved
from src.kibo import susu  # noqa: E402
from src.kibo.boundary import inside  # noqa: E402
from src.kibo.planner import plan_segments  # noqa: E402
from src.kibo.no_go import zones
from src.kibo.route import Route, Waypoint, transfer_timing, transfer_splits, travel_speed  # noqa: E402
from src.kibo.stuck_points import planning_avoid  # noqa: E402
from src.kibo.sweep_store import region_index  # noqa: E402
from src.kibo.teleport import BORDER_RADIUS  # noqa: E402
from bsm.mapdata import REGIONS, MapData  # noqa: E402
from bsm.regions import load_game_boundary  # noqa: E402
from bsm.render import METERS_PER_PIXEL  # noqa: E402

COLORS = [(66, 135, 245), (245, 160, 66), (80, 200, 120), (200, 80, 200), (240, 220, 60),
          (60, 220, 230), (230, 90, 90), (150, 150, 255), (120, 255, 160), (255, 140, 200)]


def transfers(data, region):
    borders = [(p.x, p.y) for p in data.points if p.region == region and p.category == "transfer"
               and p.sub == "sceneBorderTransfer"]
    return [(p.x, p.y) for p in data.points if p.region == region and p.category == "transfer"
            and p.sub in ("transfer", "subTransfer")
            and not any(dist((p.x, p.y), b) <= BORDER_RADIUS for b in borders)]


def preview(region, points, segments, stations, path, bosses=(), stuck=(), groups=()):
    factor = 2
    base = MapData(region).display[factor].copy()
    poly = load_game_boundary().get(region)
    if poly:
        xs, ys = poly[0][:, 0], poly[0][:, 1]
        left, top = max(0, int(xs.min()) - 200), max(0, int(ys.min()) - 200)
        right, bottom = int(xs.max()) + 200, int(ys.max()) + 200
    else:
        left = top = 0
        right = bottom = 8192
    s = 1 / factor

    def px(p):
        return int(p[0] * s), int(p[1] * s)

    dim = (base * .55).astype(np.uint8)
    if poly:
        mask = np.zeros(base.shape[:2], np.uint8)
        cv2.fillPoly(mask, [(poly[0] * s).astype(np.int32)], 255)
        base = np.where(mask[..., None] > 0, base, dim)
        cv2.polylines(base, [(poly[0] * s).astype(np.int32)], True, (60, 60, 230), 3, cv2.LINE_AA)
    for z in zones(region,METERS_PER_PIXEL[region]):
        layer = base.copy()
        contour = np.array([px(q) for q in z.vertices],np.int32)
        cv2.fillPoly(layer,[contour],(30,30,240))
        cv2.polylines(layer,[contour],True,(30,30,240),max(1,round(2*z.radius*s)))
        base = cv2.addWeighted(base,.65,layer,.35,0)
    for group in groups:
        center = np.mean([(p.x,p.y) for p in group],axis=0)
        cv2.circle(base,px(center),int(35*s/METERS_PER_PIXEL[region]),(200,215,45),2)
    for p in points:
        cv2.circle(base, px((p.x, p.y)), 4, (170, 90, 230), -1)
    for b in bosses:
        cv2.circle(base, px(b), int(60 / METERS_PER_PIXEL[region] / 2), (40, 40, 220), 2)
    for x, y, r in stuck:  # 常卡点：橙色圈
        cv2.circle(base, px((x, y)), max(3, int(r / METERS_PER_PIXEL[region] / 2)), (0, 140, 255), 2)
    for i, seg in enumerate(segments):
        color = COLORS[i % len(COLORS)]
        line = [px(seg.transfer)] + [px((w.x, w.y)) for w in seg.waypoints]
        cv2.polylines(base, [np.array(line, np.int32)], False, color, 3, cv2.LINE_AA)
        cv2.circle(base, px(seg.transfer), 11, color, -1)
        cv2.putText(base, str(i + 1), (px(seg.transfer)[0] - 7, px(seg.transfer)[1] + 7),
                    cv2.FONT_HERSHEY_SIMPLEX, .7, (0, 0, 0), 2, cv2.LINE_AA)
    for t in stations:
        cv2.drawMarker(base, px(t), (255, 255, 255), cv2.MARKER_DIAMOND, 14, 2)
    crop = base[int(top * s):int(bottom * s), int(left * s):int(right * s)]
    cv2.imencode(".png", crop)[1].tofile(str(path))


def colonies(points, scale):
    """以最密集的栖息地点为种子，划分不重叠的 150 米群落。"""
    nearby = {p.id: {q.id for q in points if dist((p.x,p.y),(q.x,q.y))*scale <= 150}
              for p in points}
    remaining = {p.id:p for p in points}
    result = []
    while remaining:
        seed = max(remaining,key=lambda k:len(nearby[k] & remaining.keys()))
        members = sorted(nearby[seed] & remaining.keys())
        if len(members)<3:
            break
        result.append([remaining.pop(k) for k in members])
    return result


def metrics(paths, points, scale, areas, speed, setup):
    stops = [q for path in paths for q in path]
    covered = {p.id for p in points if any(dist((p.x,p.y),q)*scale <= 80.000001 for q in stops)}
    edges = [(a,b) for path in paths for a,b in zip(path,path[1:])]
    length = sum(dist(a,b)*scale for a,b in edges)
    return covered,length,(length/speed+len(paths)*setup)/60,sum(any(z.crosses(a,b) for z in areas) for a,b in edges)


def connect_scan(candidates, paths, allowed, scale):
    """从合法扫描位置反向搜索，绕开直线进场无法穿过的障碍。"""
    from collections import deque
    if not candidates:
        return None
    step = 12
    def cell(q):
        return tuple(round(v/step)*step for v in q)
    def nearby(q):
        x,y = cell(q)
        for dx in (-step,0,step):
            for dy in (-step,0,step):
                yield x+dx,y+dy
    anchors = {}
    for i,path in enumerate(paths):
        for j,q in enumerate(path):
            for node in nearby(q):
                anchors.setdefault(node,[]).append((i,j,q))
    parent = {}
    queue = deque()
    for q in candidates:
        for node in nearby(q):
            if node not in parent and allowed(node,q) and allowed(q,node):
                parent[node] = (None,q)
                queue.append(node)
    lo = [min(q[i] for q in candidates)-500/scale for i in (0,1)]
    hi = [max(q[i] for q in candidates)+500/scale for i in (0,1)]
    while queue:
        node = queue.popleft()
        for i,j,anchor in anchors.get(node,[]):
            if allowed(anchor,node) and allowed(node,anchor):
                chain = []
                while node is not None:
                    chain.append(node)
                    node,q = parent[node]
                chain.append(q)
                # 只合并双向均可安全通过的直线。
                simple = [anchor]
                start = 0
                while start < len(chain):
                    end = next(k for k in reversed(range(start,len(chain)))
                               if allowed(simple[-1],chain[k]) and allowed(chain[k],simple[-1]))
                    simple.append(chain[end])
                    start = end+1
                return i,j,simple[1:]+simple[-2::-1]
        for nxt in nearby(node):
            if nxt in parent or not all(lo[i]<=nxt[i]<=hi[i] for i in (0,1)):
                continue
            if allowed(nxt,node) and allowed(node,nxt):
                parent[nxt] = (node,None)
                queue.append(nxt)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("regions", nargs="*", default=["xysg", "fls"])
    ap.add_argument("--minutes", type=float, default=5, help="每段目标分钟数，允许为减少传送而延长")
    ap.add_argument("--boss-m", type=float, default=60, help="离地区首领至少多少米")
    ap.add_argument("--out", default=None)
    ap.add_argument("--review-only", action="store_true", help="仅在独立审核子目录导出覆盖未达标的候选")
    ap.add_argument("--compare", type=Path, help="将现行与暂存整图的比较写入 Markdown")
    ap.add_argument("--stuck", default=str(ROOT / "user_data" / "stuck_points.json"),
                    help="tools/analyze_runs.py 生成的常卡点，规划时绕开")
    ap.add_argument("--buffer-m", type=float, default=BUFFER_M, help="建筑与岩壁缓冲米数")
    args = ap.parse_args(argv)
    if not np.isfinite(args.buffer_m) or args.buffer_m < 0:
        ap.error("障碍缓冲必须为非负有限数")
    reports = []
    comparison = ["# 整图路线传送比较", "",
        "按相同实测速率估时，含每段一次进场。风险长度按每 5 米以内的中点采样，累计城区、建筑障碍、岩石或已审核地形等级 ≥4 的并集。", "",
        "| 区域 | 方案 | 预计分钟 | 飞行米数 | 传送次数 | 风险米数 | 穿越障碍/禁飞长度（米） | 覆盖点数 |",
        "|---|---|---:|---:|---:|---:|---:|---:|"]
    data = susu.load()
    for region in args.regions:
        out = Path(args.out) if args.out else ROOT / "user_data/routes/staging" / region
        if out.resolve() == (ROOT/"user_data/routes").resolve():
            raise ValueError("请选择暂存目录，不能写入现行路线目录")
        out.mkdir(parents=True, exist_ok=True)
        scale = METERS_PER_PIXEL[region]
        index = region_index(data, region).points
        points = [p for p in index if p.category == "可捕捉奇波"]
        bosses = [(p.x, p.y) for p in index if p.category == "地区首领"]  # 会拉进战斗：当禁飞区绕开
        stations = transfers(data, region)
        stuck = planning_avoid(Path(args.stuck), region)
        if stuck:
            print(f"  绕开录像里常卡住的 {len(stuck)} 处")
        group = [a for a in attempts(ROOT / "user_data/runs") if a.region == region]
        speed = travel_speed(group, ROOT/"user_data/routes", stations, scale)
        setup, timing_count = transfer_timing(ROOT/"logs/ok-script.log", group)
        print(f"  航线有效推进速度 {speed:.2f} 米/秒，每段准备 {setup:.1f} 秒")
        areas = zones(region,scale)
        reasons = {}
        for p in points:
            if any(z.contains((p.x,p.y)) for z in areas):
                reasons[p.id] = "城区或其缓冲带"
            elif not inside(region,p.x,p.y,scale):
                reasons[p.id] = "游戏边界外或贴边"
        valid = [p for p in points if p.id not in reasons]
        groups = colonies(valid,scale)
        dense = {p.id for g in groups for p in g}
        for p in valid:
            if p.id not in dense and any(dist((p.x,p.y),(x,y))*scale <= r for x,y,r in stuck):
                reasons[p.id] = "孤立栖息点位于常卡圈"
        anchors = [*(t for t in stations if not any(z.contains(t) for z in areas)),
                   *((p.x,p.y) for p in valid if p.id in dense)]
        for p in valid:
            if p.id not in dense and anchors and min(dist((p.x,p.y),q) for q in anchors)*scale > 400:
                reasons.setdefault(p.id, "孤立点距最近群落成员或传送点超过 400 米")
        from src.kibo.stuck_points import route_history
        blocked,trapped,hazards = route_history(ROOT/"user_data",region)
        centers = tuple(tuple(np.mean([(p.x,p.y) for p in g],axis=0)) for g in groups)
        grid = regional(region,scale,args.buffer_m,centers)
        image, coverage = raster(region)
        for layer,color in ((grid.rejected,(220,90,190)),(grid.buildings,(40,40,230)),(grid.cliffs,(0,155,245))):
            image[layer] = image[layer]*.4 + np.array(color)*.6
        from src.kibo.terrain import STEP
        for p in points:
            cv2.circle(image,(int(p.x//STEP),int(p.y//STEP)),2,(255,255,0),-1)
        for x,y in centers:
            cv2.drawMarker(image,(int(x//STEP),int(y//STEP)),(255,255,255),cv2.MARKER_CROSS,9,1)
        pct = 100*np.count_nonzero(grid.mask & coverage)/coverage.sum()
        stats = {"moved":0,"bends":0}
        options = dict(inside=lambda x,y:inside(region,x,y,scale),groups=groups,
                       speed=speed,setup_s=setup,segment_minutes=args.minutes,
                       avoid=[*bosses,*stuck],avoid_m=args.boss_m,terrain=approved(region),blocked=blocked)
        selected = [p for p in valid if p.id not in reasons]
        baseline,_ = plan_segments(selected,stations,region,scale,obstacles=None,**options)
        old = [[s.transfer,*[(w.x,w.y) for w in s.waypoints]] for s in baseline]
        segments,_ = plan_segments(selected,stations,region,scale,obstacles=grid,stats=stats,**options)
        paths = [[seg.transfer,*[(w.x,w.y) for w in seg.waypoints]] for seg in segments]
        from src.kibo.planner import clean_segments, safe_edge
        circles = [(x,y,args.boss_m/scale) for x,y in bosses]+[(x,y,r/scale) for x,y,r in stuck]
        eligible = [p for p in points if not any(z.contains((p.x,p.y)) for z in areas)]
        def allowed(a,b):
            return ((a,b) not in blocked and not grid.crosses(a,b) and
                    safe_edge(a,b,lambda x,y:inside(region,x,y,scale),scale,circles,areas))

        # 新航线有时失去旧途经点附带的覆盖。优先从已有安全航点做短距离往返补扫。
        wanted = metrics(old,eligible,scale,areas,speed,setup)[0] | dense
        for p in eligible:
            target = (p.x,p.y)
            if p.id not in wanted or any(dist(target,q)*scale<=80 for path in paths for q in path):
                continue
            anchors = sorted((dist(target,q),i,j,q) for i,path in enumerate(paths) for j,q in enumerate(path))
            candidates = [target,*[(p.x+r*cos(tau*k/48)/scale,p.y+r*sin(tau*k/48)/scale)
                                    for r in (79,64,48,32,16) for k in range(48)]]
            candidates = [q for q in candidates if not grid.contains(q) and inside(region,*q,scale)
                          and not any(z.contains(q) for z in areas)
                          and all(dist(q,(x,y))>r for x,y,r in circles)]
            for _,i,j,anchor in anchors:
                q = next((q for q in sorted(candidates,key=lambda q:dist(q,anchor))
                          if allowed(anchor,q) and allowed(q,anchor)),None)
                if q is not None:
                    paths[i][j+1:j+1] = [q,anchor]
                    segments[i].waypoints[j:j] = [Waypoint(*q),Waypoint(*anchor)]
                    stats["bends"] += 2
                    break
        # 禁飞带约束飞行位置；仍可从合法位置扫描带内的目标。
        if region == "fls":
            reference = [Route.load(f) for f in sorted((ROOT/"user_data/routes").glob("full-fls-*.json"))]
            original = [[(w.x,w.y) for w in route.waypoints] for route in reference]
            comparable = [p for p in points if not any(z.contains((p.x,p.y)) for z in areas
                                                        if not z.observed_building)]
            wanted = metrics(original,comparable,scale,[],speed,setup)[0] | dense
            for p in comparable:
                target = (p.x,p.y)
                if p.id not in wanted or any(dist(target,q)*scale <= 80 for path in paths for q in path):
                    continue
                candidates = [(p.x+r*cos(tau*k/96)/scale,p.y+r*sin(tau*k/96)/scale)
                              for r in (79.9,72,64,48,32,16,0) for k in range(96)]
                candidates = [q for q in candidates if allowed(q,q)]
                anchors = sorted((dist(target,q),i,j,q) for i,path in enumerate(paths) for j,q in enumerate(path))
                for _,i,j,anchor in anchors:
                    q = next((q for q in candidates if allowed(anchor,q) and allowed(q,anchor)),None)
                    if q is not None:
                        paths[i][j+1:j+1] = [q,anchor]
                        segments[i].waypoints[j:j] = [Waypoint(*q),Waypoint(*anchor)]
                        break
                else:
                    link = connect_scan(candidates, paths, allowed, scale)
                    if link:
                        i,j,extra = link
                        paths[i][j+1:j+1] = extra
                        segments[i].waypoints[j:j] = [Waypoint(*q) for q in extra]
                        continue
                    from src.kibo.planner import Segment
                    origins = [[q] for q in stations if allowed(q,q)]
                    entry = connect_scan(candidates, origins, allowed, scale)
                    if entry:
                        i,_,extra = entry
                        origin = origins[i][0]
                        paths.append([origin,*extra])
                        segments.append(Segment(origin,[Waypoint(*q) for q in extra],0,set()))
                        continue
                    print(f"安全补扫未接通 {p.name}，合法采样位置 {len(candidates)}")
        before = metrics(paths,eligible,scale,areas,speed,setup)[0]
        segments,moved,pending = clean_segments(segments,[(p.x,p.y) for p in points],stations,scale,
            lambda a,b:not grid.crosses(a,b) and safe_edge(a,b,lambda x,y:inside(region,x,y,scale),scale,circles,areas),
            blocked,trapped,hazards)
        paths = [[seg.transfer,*[(w.x,w.y) for w in seg.waypoints]] for seg in segments]
        after = metrics(paths,eligible,scale,areas,speed,setup)[0]
        print(f"{region} 拉黑边 {len(blocked)}，外推点 {moved}，无法外推 {pending}，覆盖 {len(before)} → {len(after)}")
        if before != after:
            raise ValueError("清洗前后覆盖目标集不同")
        def crossings(lines):
            return sum(grid.crosses(a,b) for line in lines for a,b in zip(line,line[1:]))
        violations = crossings(paths)
        if violations or any(grid.contains(q) for path in paths for q in path):
            raise ValueError(f"{region} 最终路线进入硬障碍")
        previous = metrics(old,eligible,scale,areas,speed,setup)[0]
        print(f"{region} 掩膜 {pct:.2f}%，挪位 {stats['moved']}，穿越 {crossings(old)} → {violations}，"
              f"绕行插点 {stats['bends']}，覆盖 {len(previous)} → {len(after)}")
        print(f"掩膜内目标 {sum(grid.contains((p.x,p.y)) for p in points)}："+ "、".join(f"{p.id}({p.x:.0f},{p.y:.0f})" for p in points if grid.contains((p.x,p.y))))
        for p in points:
            if p.id in previous-after:
                print(f"覆盖变化 {p.id}：" + reasons.get(p.id,"安全航点或进场路线未覆盖"))
        labels = []
        for label,lines in (("启用障碍前",old),("新 staging",paths)):
            hit,length,minutes,violations = metrics(lines,eligible,scale,areas,speed,setup)
            labels.append(f"| {region} | {label} | {len(groups)} | {len(hit & dense)}/{len(dense)} | "
                          f"{len(hit)}/{len(points)} ({100*len(hit)/len(points):.1f}%) | {len(points)-len(hit)} | "
                          f"{length:.0f} | {minutes:.1f} | {violations} |")
        incomplete = dense-hit or previous-hit
        review_only = args.review_only
        if review_only and (not args.out or (ROOT/f"user_data/routes/staging/{region}").resolve() not in out.resolve().parents):
            raise ValueError("审核候选须写入该区域 staging 的独立子目录")
        if violations or not paths or any(not allowed(a,b) for path in paths for a,b in zip(path,path[1:])):
            raise ValueError(f"{region} 最终路线含不安全的边或为空")
        if incomplete and not review_only:
            raise ValueError(f"{region} 校验失败：穿禁区 {violations}，群落漏点 {sorted(dense-hit)}")
        if region == "fls":
            final_hits = metrics(paths,comparable,scale,[],speed,setup)[0]
            print(f"原清单覆盖 {len(wanted & final_hits)}/{len(wanted)}，候选总覆盖 {len(final_hits)}")
            if wanted - final_hits and not review_only:
                raise ValueError("候选未覆盖原清单")
        if args.compare:
            terrain = approved(region)
            active = [Route.load(p) for p in sorted((ROOT/"user_data/routes").glob(f"full-{region}-*.json"))]
            active_paths = [[(w.x,w.y) for w in r.waypoints] for r in active]
            cut_count = sum(len(transfer_splits(r,data,scale,speed=speed,setup_s=setup,keep_stops=True))
                            for r in active)
            drawing_cuts = sum(len(transfer_splits(r,data,scale,speed=speed,setup_s=setup))
                               for r in active)
            for label, lines in (("现行",active_paths),("暂存",paths)):
                hit_count,length,minutes,_ = metrics(lines,eligible,scale,areas,speed,setup)
                risk = 0.
                hard_length = 0.
                for path in lines:
                    for a,b in zip(path,path[1:]):
                        meters = dist(a,b)*scale
                        steps = max(1,int(np.ceil(meters/5)))
                        for i in range(steps):
                            t = (i+.5)/steps
                            q = tuple(x+(y-x)*t for x,y in zip(a,b))
                            level,rock = terrain.point(*q) if terrain else (255,False)
                            hard = grid.contains(q) or any(z.contains(q) for z in areas)
                            if hard:
                                hard_length += meters/steps
                            if rock or 4<=level<255 or hard:
                                risk += meters/steps
                if label == "现行":
                    old_hard_length = hard_length
                elif hard_length > old_hard_length + 1e-8:
                    raise ValueError(f"{region} 穿越障碍/禁飞长度超过现行方案")
                comparison.append(f"| {region} | {label} | {minutes:.2f} | {length:.0f} | {len(lines)} | {risk:.0f} | {hard_length:.1f} | {len(hit_count)} |")
            reports.append(f"{region}：现行整图中途切点 {cut_count} 处；同一批点按普通画线运行会切 {drawing_cuts} 处。速度 {speed:.2f} 米/秒；进场代理中位数 {setup:.2f} 秒（{timing_count} 次）。")
        reports.extend(labels)
        reports.append("放弃点："+"、".join(f"{p.id} {p.name}（{reasons.get(p.id,'无安全航点或进场线')}）"
                                      for p in points if p.id not in hit))
        with TemporaryDirectory(dir=out.parent) as tmp:
            folder = Path(tmp)
            cv2.imencode(".png",image)[1].tofile(str(folder/f"obstacles_{region}.png"))
            for i,seg in enumerate(segments,1):
                name = f"full-{region}-{i:02d}"
                Route(name,region,[Waypoint(*seg.transfer),*seg.waypoints],arrive_m=10.).save(folder/f"{name}.json")
            preview(region,points,segments,stations,folder/f"full-{region}.png",bosses,stuck,groups)
            (out/"READY").unlink(missing_ok=True)
            for f in folder.iterdir():
                f.replace(out/f.name)
            for f in out.glob(f"full-{region}-*.json"):
                if int(f.stem.split("-")[-1])>len(segments):
                    f.unlink()
            if args.out is None:
                from src.kibo.route_optimizer import planning_key, meta_file
                meta_file(out,region).write_text(json.dumps(planning_key(region,stuck)),encoding="utf8")

    if args.compare:
        comparison.extend(["", *(line for line in reports if "现行整图中途切点" in line),
                           "", "历史日志没有成对的传送开始和骑乘确认事件。历史代理区间取出现加载提示且无传送报错的段首至录像首次确认骑乘。未审核地形不计入风险长度。"])
        args.compare.write_text("\n".join(comparison)+"\n",encoding="utf8")
    print("\n".join(reports))


if __name__ == "__main__":
    main()
