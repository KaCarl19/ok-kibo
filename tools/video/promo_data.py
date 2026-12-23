"""把已结束的本地记录变成绘图用的数据，不访问运行中的任务。"""
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo.route import Route
from tools.plan_full import colonies
from tools.video.edl import ROOT, VIDEO, asset
from tools.video.hud import FIND, TOUCH
from tools.video.promo_motion import GRID, INK


def rows(path):
    with path.open(encoding="utf8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def local(base, ref, directory):
    path = (base/ref).resolve()
    if not path.is_relative_to(directory.resolve()) or not path.is_file():
        raise ValueError("本地输入路径无效")
    return path


def map_image(path):
    im = cv2.imdecode(np.fromfile(path,np.uint8),cv2.IMREAD_COLOR)
    if im is None:
        raise ValueError("地图底图不可读")
    return im


def event_at(records, t, regex):
    for row in records:
        if abs(row["t"]-t)<.025 and (m:=regex.search(row.get("event",""))):
            return [float(s) for s in m.groups()]
    raise ValueError("指定日志时刻无对应事件")


def track_segments(records, region):
    """间断、传送、跳点均断线。只采用成功定位且速度合理的相邻采样。"""
    points, parts = [], []
    for row in records:
        if "located_fix" not in row and "located" not in row:
            continue
        if row.get("region") != region or not row.get("located_fix",row.get("located")) or row.get("x") is None:
            if points:
                parts.append(np.array(points))
            points = []
            continue
        p = row["t"],row["x"],row["y"]
        if points:
            dt = p[0]-points[-1][0]
            meters = math.dist(p[1:],points[-1][1:])*METERS_PER_PIXEL[region]
            if dt == 0 and meters == 0:
                continue
            if dt<=0 or dt>10 or meters>30*dt:
                parts.append(np.array(points))
                points = []
        points.append(p)
    if points:
        parts.append(np.array(points))
    return [p for p in parts if len(p)>1]


class Data:
    def __init__(self, spec, base=VIDEO):
        region = spec["region"]
        self.maps = {reg:map_image(asset(base,path,"map")) for reg,path in spec["maps"].items()}
        runpath = asset(base,spec["run"],"telemetry")
        records = rows(runpath)
        self.found = event_at(records,spec["event"],FIND)
        self.touch = event_at(records,spec["touch"],TOUCH)[0]
        self.heights = np.array([(r["t"],r["height"]) for r in records
                                 if r.get("region")==region and isinstance(r.get("height"),(float,int))])
        self.tracks = track_segments(records,region)
        a,b = spec["profile"]
        levels = np.array([(r["t"],r["terrain_level"]) for r in records if a<=r["t"]<=b
                           and r.get("region")==region and r.get("located_fix") and 0<=r.get("terrain_level",255)<255])
        # 对未知格留白的数据做局部插值，仅表示相对级别。
        u = np.linspace(a,b,240)
        self.profile = cv2.GaussianBlur(np.interp(u,levels[:,0],levels[:,1]).reshape(1,-1),(25,1),4).ravel()
        route = Route.load(local(base,spec["route"],ROOT/"user_data/routes"))
        self.waypoints = np.array([[w.x,w.y] for w in route.waypoints])
        self.zones = [np.array(z["polygon"]) for z in json.loads((ROOT/"user_data/no_go.json").read_text("utf8"))[region]]
        coverage = json.loads((runpath.parent/"coverage.json").read_text("utf8"))
        self.habitats = np.array([(p["x"],p["y"]) for p in coverage[region]["targets"]])
        self.night = {r:[] for r in self.maps}
        targets, scanned, discoveries = {}, set(), []
        distance,seconds = 0.,0.
        for ref in spec["night_logs"]:
            p = asset(base,ref,"telemetry")
            data = rows(p)
            current = None
            start = datetime.strptime(p.parent.name,"%Y%m%d_%H%M%S")
            for row in data:
                current = row.get("region") or current
                if current in self.maps and (m:=FIND.search(row.get("event",""))):
                    xy = (float(m[1]),float(m[2]))
                    day = (start+timedelta(seconds=row["t"],hours=-4)).date()
                    if not any(reg==current and d==day and math.dist(xy,q)*METERS_PER_PIXEL[reg]<=40
                               for reg,d,q in discoveries):
                        discoveries.append((current,day,xy))
            for reg in self.maps:
                parts = track_segments(data,reg)
                for part in parts:
                    distance += np.linalg.norm(np.diff(part[:,1:],axis=0),axis=1).sum()*METERS_PER_PIXEL[reg]
                    part[:,0] += seconds
                self.night[reg].extend(parts)
            seconds += max(row["t"] for row in data)
            cov = p.parent/"coverage.json"
            if cov.is_file():
                for reg, snapshot in json.loads(cov.read_text("utf8")).items():
                    if reg not in self.maps:
                        continue
                    pool = targets.setdefault(reg,{})
                    for v in snapshot["targets"]:
                        pool[v["id"]] = SimpleNamespace(id=v["id"],x=v["x"],y=v["y"])
                        if v["status"]=="SCANNED":
                            scanned.add((reg,v["id"]))
        groups = sum(any((reg,p.id) in scanned for p in group) for reg,pool in targets.items()
                     for group in colonies(list(pool.values()),METERS_PER_PIXEL[reg]))
        self.metrics = [distance/1000,groups,len(discoveries),seconds/3600]
        self.duration = seconds
        self.region = region


def contour_tile(im):
    """从本地地图图块提取等色线，供示意图的暗色底纹使用。"""
    gray = cv2.cvtColor(cv2.GaussianBlur(im,(15,15),4),cv2.COLOR_BGR2GRAY)
    tile = np.empty_like(im)
    tile[:] = INK
    for threshold in range(26,240,14):
        contours,_ = cv2.findContours((gray>threshold).astype(np.uint8),cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(tile,[c for c in contours if cv2.arcLength(c,True)>45],-1,GRID,1,cv2.LINE_AA)
    return tile

