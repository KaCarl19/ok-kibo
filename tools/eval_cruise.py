"""离线重排现用航点，并比较相同录像步长、航向观测误差下的两套转向控制。"""
import argparse
from collections import Counter
from functools import cache
import json
from math import dist, radians, sin, cos
from pathlib import Path
import re
from statistics import mean

from plan_full import ROOT, METERS_PER_PIXEL, inside, region_index, susu, preview, transfers
from src.kibo.planner import safe_edge, shorten_segment, Segment
from src.kibo.route import Route, angle_diff, bearing, cruise_turn


def crossings(points):
    def side(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
    edges = list(zip(points, points[1:]))
    return sum(side(a,b,c)*side(a,b,d) < -1e-8 and side(c,d,a)*side(c,d,b) < -1e-8
               for i,(a,b) in enumerate(edges) for c,d in edges[i+2:])


def metrics(route, scale):
    xy = [(p.x,p.y) for p in route.waypoints]
    return sum(dist(a,b) for a,b in zip(xy,xy[1:]))*scale, crossings(xy)


def routes(region, stage):
    folder = ROOT / "user_data/routes"
    dest = folder / "staging" / region
    data = susu.load()
    scale = METERS_PER_PIXEL[region]
    stations = transfers(data, region)
    index = region_index(data, region).points
    bosses = [(p.x,p.y) for p in index if p.category == "地区首领"]
    points = [p for p in index if p.category == "可捕捉奇波"]
    meta = json.loads((folder / f"full-{region}.avoid.json").read_text("utf8"))
    zones = [(x,y,r/scale) for x,y,r in meta["avoid"]] + [(x,y,60/scale) for x,y in bosses]
    @cache
    def allowed(a,b):
        return safe_edge(a,b,lambda x,y: inside(region,x,y,scale),scale,zones)
    prepared = []
    segments = []
    for path in sorted(folder.glob(f"full-{region}-*.json")):
        route = Route.load(path)
        start = route.waypoints[0]
        before = metrics(route,scale)
        order = shorten_segment(route.waypoints, allowed)
        assert order[0] is start and Counter(map(id,order)) == Counter(map(id,route.waypoints))
        route.waypoints = order
        after = metrics(route,scale)
        print(path.stem, f"{before[0]:.1f} {after[0]:.1f}", before[1], after[1])
        station = min(stations, key=lambda p: dist(p,(start.x,start.y)))
        segments.append(Segment(station,order,0,set()))
        prepared.append((path.name,route))
    if stage:
        dest.mkdir(exist_ok=True,parents=True)
        (dest / "READY").unlink(missing_ok=True)
        for name,route in prepared:
            route.save(dest/name)
        for old in dest.glob(f"full-{region}-*.json"):
            if old.name not in dict(prepared):
                old.unlink()
        preview(region,points,segments,stations,dest/f"full-{region}.png",bosses,meta["avoid"])
        (dest/f"full-{region}.avoid.json").write_text(json.dumps(dict(meta, version=6)), "utf8")
        (dest/"READY").write_text("ok","utf8")


def angles(track):
    sampled = [track[0]]
    carry = 0.
    for a,b in zip(track,track[1:]):
        length = dist(a,b)
        while length + carry >= 40:
            t = (40-carry)/length
            a = (a[0]+t*(b[0]-a[0]), a[1]+t*(b[1]-a[1]))
            sampled.append(a)
            length,carry = dist(a,b),0.
        carry += length
    heads = [bearing(*a,*b) for a,b in zip(sampled,sampled[1:])]
    return [abs(angle_diff(a,b)) for a,b in zip(heads,heads[1:])]


def replay(rows, goal, control):
    xy = [(r["x"],r["y"]) for r in rows]
    result = [xy[0]]
    heading = bearing(*xy[0],*xy[1])
    for i,(a,b) in enumerate(zip(xy,xy[1:])):
        # 用前一帧实际航迹相对 HUD 箭头的误差作共同输入。
        prior = bearing(*xy[max(0,i-1)],*a) if i else heading
        noise = angle_diff(rows[i]["heading"],prior)
        if abs(noise)>75:
            noise = 0
        diff = angle_diff(bearing(*result[-1],goal.x,goal.y),heading+noise)
        heading += control(diff)
        result.append((result[-1][0]+dist(a,b)*sin(radians(heading)),
                       result[-1][1]-dist(a,b)*cos(radians(heading))))
    return angles(result)


def evaluate(run):
    groups = []
    last = None
    for line in (ROOT/"user_data/runs"/run/"log.jsonl").read_bytes().splitlines():
        r=json.loads(line)
        if "frame" not in r:
            continue
        key=(r.get("region"),r.get("seg"),r.get("target"))
        valid = r.get("located") and r.get("mounted") and r.get("heading") is not None and all(k is not None for k in key)
        if not valid:
            last=None
            continue
        if last is None or key!=last[0] or r["t"]-last[1]["t"]>2.5 or not 0.1<dist((r["x"],r["y"]),(last[1]["x"],last[1]["y"]))<160:
            groups.append((key,[]))
        groups[-1][1].append(r)
        last=(key,r)
    stats=[[],[],[]]
    for (region,label,index),rows in groups:
        if len(rows)<3:
            continue
        segment=int(re.search(r"第 (\d+)/",label)[1])
        route=Route.load(ROOT/f"user_data/routes/full-{region}-{segment:02d}.json")
        if index>=len(route.waypoints):
            continue
        goal=route.waypoints[index]
        for bucket,values in zip(stats, (angles([(r["x"],r["y"]) for r in rows]),
                replay(rows,goal,lambda d:max(-55,min(55,.8*d)) if abs(d)>10 else 0),
                replay(rows,goal,cruise_turn))):
            bucket.extend(values)
    print(run,[(len(a),round(mean(a),2)) if a else None for a in stats])


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--stage",action="store_true")
    args=parser.parse_args()
    for region in ("xysg","fls"):
        routes(region,args.stage)
    for run in ("20261209_030408","20261209_031810","20261209_035557"):
        evaluate(run)
