"""对正式路线与隔离 staging 做相同口径的几何复核。"""
from pathlib import Path
from math import dist
import argparse
import json

from plan_full import ROOT, METERS_PER_PIXEL, attempts, travel_speed, transfer_timing, region_index, susu, transfers
from src.kibo.terrain import CACHE, Terrain
import numpy as np


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--staging", type=Path, help="复核指定暂存根目录，仅输出结果")
    args = parser.parse_args()
    data = susu.load()
    routes = ROOT / "user_data/routes"
    report = ["## 导出路线复核", "", "预计时间含每段传送准备，按同一批录像校准。按第一航点最近的可用传送点计入进场。全量点对折线以 80 米核算平面覆盖。跨层数含上下两个方向，岩障计进入次数。", "",
              "|区域|版本|段数|预计分钟|跨层|入岩障|绕开区|漏扫点|","|---|---|---:|---:|---:|---:|---:|---:|"]
    for r in ("xysg","fls"):
        scale=METERS_PER_PIXEL[r]
        stations=transfers(data,r)
        group=[a for a in attempts(ROOT/"user_data/runs") if a.region==r]
        speed=travel_speed(group,routes,stations,scale)
        setup,_=transfer_timing(ROOT/'logs/ok-script.log',group)
        points=[p for p in region_index(data,r).points if p.category=="可捕捉奇波"]
        coords=np.array([(p.x,p.y) for p in points])
        with np.load(CACHE/f"{r}.npz") as raw:
            grid=Terrain(raw["levels"],raw["rock"])
        for version,folder in [("旧",routes),("新",(args.staging or routes/"staging/terrain_review")/r)]:
            length=cliffs=rocks=0
            covered=np.zeros(len(coords),bool)
            files=sorted(folder.glob(f"full-{r}-*.json"))
            if not files:
                raise ValueError(f"{folder} 缺少 {r} 路线")
            for f in files:
                line=[(p["x"],p["y"]) for p in json.loads(f.read_text())["waypoints"]]
                line.insert(0,min(stations,key=lambda t:dist(t,line[0])))
                for a,b in zip(line,line[1:]):
                    c,o,_=grid.segment(a,b)
                    cliffs+=c
                    rocks+=o
                    length+=dist(a,b)*scale
                    v=np.subtract(b,a)
                    u=coords-a
                    t=np.clip(u@v / max(v@v,1e-12),0,1)
                    covered |= np.linalg.norm(u-t[:,None]*v,axis=1)*scale <=80
            zone_file=folder/f"full-{r}.avoid.json"
            zones=json.loads(zone_file.read_text(encoding="utf8")) if zone_file.exists() else None
            if isinstance(zones,dict):
                zones=zones["avoid"]
            missed=[str(p.id) for p,ok in zip(points,covered) if not ok]
            report.append(f"|{r}|{version}|{len(files)}|{(length/speed+len(files)*setup)/60:.1f}|{cliffs}|{rocks}|{len(zones) if zones is not None else "—"}|{len(missed)} {'、'.join(missed)}|")
    path=ROOT/"ai/23_terrain_report.md"
    if not args.staging:
        path.write_text(path.read_text(encoding="utf-8").split("## 导出路线复核")[0].rstrip()+"\n\n"+"\n".join(report)+"\n",encoding="utf-8")
    print("\n".join(report))


if __name__=="__main__":
    main()
