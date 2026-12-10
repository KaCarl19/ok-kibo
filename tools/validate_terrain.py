"""用同一场录像的移动航迹作对照，验证颜色地形与撞墙的关联。"""
import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]
import cv2
import numpy as np
from bsm.mapdata import MapData, REGIONS
from bsm.render import METERS_PER_PIXEL
from src.kibo.stuck_points import read_events
from src.kibo.terrain import CACHE, STEP, Terrain

KINDS = {"L1","L2","L3","判定被困","传送脱困","检测到卡住","脱困失败"}


class ReadOnlyMap(MapData):
    def __init__(self, region):
        self.region = region
        self.cache = ROOT / "apmap/maps/cache"
        self._load_cache()


def main():
    cv2.setNumThreads(1)
    report = ["# 地形与撞墙验证", "", "今晚录像按目录名 20261208、20261209 选取。每个区域、每场分别按事件数有放回抽取十倍随机移动样本（相邻定位发生移动且有目标）。固定种子 23。重复撞墙会重复计数。距离为到最近层界或岩石边缘的地图平面米数。AUC 为撞墙点更近的概率，同距计半。预设启用标准为至少 20 次事件、2 场有对照且 AUC ≥ 0.65。", ""]
    runs = sorted(p.parent for p in (ROOT/"user_data/runs").glob("2026120[89]*/log.jsonl"))
    report.append(f"读取 {len(runs)} 场，最后一场 {runs[-1].name}，运行中按已写入内容取样。")
    CACHE.mkdir(parents=True, exist_ok=True)
    for region in REGIONS:
        data = ReadOnlyMap(region)
        img, mask, ox, oy = data.levels[2]
        valid = np.zeros(data.display[2].shape[:2],np.uint8)
        valid[oy:oy+mask.shape[0],ox:ox+mask.shape[1]] = mask
        t = Terrain.extract(cv2.resize(data.display[2], (2048,2048),interpolation=cv2.INTER_AREA),
                            valid[::2,::2]>0)
        distances = cv2.distanceTransform((~t.edges()).astype(np.uint8),cv2.DIST_L2,5)*STEP*METERS_PER_PIXEL[region]
        rng = np.random.default_rng(23)
        hits, controls, pairs = [], [], []
        unavailable = 0
        for run in runs:
            events = [(x,y) for r,x,y,_,_,k in read_events(run) if r==region and k in KINDS]
            if not events:
                continue
            pool = []
            prev = None
            for line in (run/"log.jsonl").read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if "event" in row:
                    continue
                pos = (row.get("x"),row.get("y"))
                if row.get("region")==region and row.get("located") and None not in pos and row.get("target") is not None:
                    if prev is not None and pos!=prev:
                        pool.append(pos)
                    prev = pos
                else:
                    prev = None
            if not pool:
                unavailable += len(events)
                continue
            def measure(points):
                return np.array([distances[int(y//STEP),int(x//STEP)] for x,y in points])
            cs = measure([pool[i] for i in rng.integers(len(pool),size=len(events)*10)])
            hs = measure(events)
            pairs.append(np.mean((hs[:,None]<cs).astype(float)+.5*(hs[:,None]==cs)))
            hits.extend(events)
            controls.extend(cs)
        auc = np.average(pairs) if pairs else 0.
        enabled = len(hits)>=20 and len(pairs)>=2 and auc>=.65
        with NamedTemporaryFile(dir=CACHE,delete=False) as f:
            np.savez_compressed(f, levels=t.levels, rock=t.rock, approved=enabled)
        Path(f.name).replace(CACHE/f"{region}.npz")
        report.extend(["",f"## {REGIONS[region]}",f"可配对事件 {len(hits)}，对照 {len(controls)}，有对照场数 {len(pairs)}，缺对照事件 {unavailable}。"])
        if hits:
            hs = measure(hits)
            for label, vals in [("撞墙/被困",hs),("随机移动航迹",controls)]:
                report.append(f"- {label} P25 / 中位数 / P75（米）："+ " / ".join(f"{q:.1f}" for q in np.percentile(vals,[25,50,75])))
            report.append(f"- 各场等权 AUC {auc:.3f}。")
        report.append("启用地形成本和提前爬升。" if enabled else "证据不足，本区仅使用录像绕开区。")
        if region=="xysg":
            palette = np.array([[48,84,41],[65,118,65],[91,151,102],[117,172,140],[144,191,194],[171,213,217]],np.uint8)
            pic=palette[t.levels.clip(0,5)]
            pic[t.levels==255]=(35,35,35)
            pic[t.rock]=(135,135,135)
            for x,y in hits:
                cv2.circle(pic,(int(x//STEP),int(y//STEP)),5,(40,40,255),2)
            cv2.imwrite(str(ROOT/"ai/23_xysg_terrain.png"),pic)
    (ROOT/"ai/23_terrain_report.md").write_text("\n".join(report)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()
