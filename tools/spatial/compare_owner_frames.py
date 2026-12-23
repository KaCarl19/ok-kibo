"""离线同位置对照。主人帧号为原图文件名中的录制秒数。"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.kibo.visual_height import estimate

LABELS = ("明显偏高", "相近", "明显偏低", "无法判定")
NOTE = ("左主人，右回放。坐标为地图像素，主人帧号为录制秒数。地平线从顶端算起。"
        "视觉值为原算法光流估计，非实测高度。回放优先取前后0.35秒内日志原值，否则尝试邻帧。"
        "纹理比为下半部频谱重心倒数之比（回放/主人），仅供参考。"
        "朝向差≤12°、地平线差≤0.08（若都有）时，同名特征尺度比≤0.8或≥1.25提示偏高或偏低，"
        "0.9至1.11提示相近。视觉值之比若明显反向则弃判。坡度、俯仰、遮挡和水平错位均会影响结果。")


def snapshot(path):
    lines = path.read_bytes().splitlines()
    rows = []
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except (ValueError, UnicodeError):
            if i != len(lines)-1:
                raise
    return rows


def angle(a, b):
    return abs((a-b+180) % 360-180)


def distance(a, b):
    return math.hypot(a["x"]-b["x"], a["y"]-b["y"]) * a["scale"]


def nearest(r, owners, radius=15, degrees=30):
    if r.get("heading") is None:
        return None
    candidates = ((distance(o, r), angle(o["heading"], r["heading"]), o)
                  for o in owners if o["region"] == r["region"] and o.get("heading") is not None)
    return min((c for c in candidates if c[0] <= radius and c[1] <= degrees
                and c[2]["path"].is_file()), key=lambda c: c[:2], default=None)


def recordings(folder, regions):
    index = defaultdict(list)
    for track in sorted(folder.glob("*.track.json")):
        data = json.loads(track.read_text("utf-8"))
        region = data["region"]
        if region not in regions:
            continue
        keyfile = track.with_name(track.name.removesuffix(".track.json")+".keys.json")
        if not keyfile.exists():
            continue
        keys = json.loads(keyfile.read_text("utf-8"))
        if not keys.get("frames"):
            continue
        images = folder / Path(keys["frames"]).name
        down, spans = {}, []
        for t, key, pressed in keys["events"]:
            if key in ("Space", "Ctrl"):
                if pressed:
                    down.setdefault(key, t)
                elif key in down:
                    spans.append((down.pop(key)-.3, t+.5))
        spans.extend((t-.3, math.inf) for t in down.values())
        seq = []
        for sample_index, s in enumerate(data["samples"]):
            flags = s.get("flags") or {}
            if not s.get("located") or not flags.get("frame") or s["region"] != region:
                continue
            path = images / flags["frame"]
            seq.append(dict(s, path=path, frame=path.stem, sample_index=sample_index, heading=flags.get("heading"),
                            scale=data["m_per_px"], spans=spans, seq=seq, i=len(seq)))
        index[region].extend(seq)
    return index


def load(p):
    try:
        im = cv2.imdecode(np.fromfile(p["path"], np.uint8), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        return None
    if im is not None:
        return cv2.resize(im, (640, 360), interpolation=cv2.INTER_AREA)


def measure(p, gray, logs):
    info = {k: p[k] for k in ("region", "x", "y", "heading", "frame", "t")}
    info.update(folder=p["path"].parent.name, horizon=None, visual=None, source=None)
    v = min(logs, key=lambda s: abs(s["t"]-p["t"]), default=None)
    if v and abs(v["t"]-p["t"]) <= .35:
        info.update(horizon=v.get("visual_horizon"), visual=v["visual_height"],
                    source="日志", dt=v["t"]-p["t"], confidence=v.get("visual_confidence"))
        return info
    i = p["i"]
    nearby = p["seq"][max(0,i-8):i+9]
    for q in sorted(nearby, key=lambda q: abs(abs(q["t"]-p["t"])-.5)):
        a, b = sorted((p,q), key=lambda s: s["t"])
        dt = b["t"]-a["t"]
        d = distance(p,q)
        if not (0 < dt <= 1.6 and 1 <= d <= 35*dt and q.get("heading") is not None
                and angle(p["heading"],q["heading"]) <= 5
                and angle(p["heading"], math.degrees(math.atan2(b["x"]-a["x"],a["y"]-b["y"]))) <= 25):
            continue
        if any(l < b["t"] and h > a["t"] for l,h in p.get("spans", ())):
            continue
        other = load(q)
        if other is None:
            continue
        pair = (gray, cv2.cvtColor(other, cv2.COLOR_BGR2GRAY))
        reading = estimate(*(pair if a is p else pair[::-1]), d, crop_fraction=1.)
        if reading and math.isfinite(reading.meters):
            info.update(horizon=reading.horizon, visual=reading.meters, source="邻帧",
                        neighbor=q["frame"], dt=dt, confidence=reading.confidence)
            break
    return info


def detail(gray):
    """多个地面小块的典型波长。排除平坦区域、亮度渐变和高频噪声。"""
    freq = np.fft.fftfreq(64)
    f = np.hypot(freq[:,None],freq)
    band = (f >= .04) & (f <= .32)
    window = np.outer(np.hanning(64),np.hanning(64))
    sizes = []
    for y in (184,248):
        for x in (56,120,184,384,448,512):
            patch = gray[y:y+64,x:x+64].astype(float)
            if patch.std()<4:
                continue
            weights = abs(np.fft.fft2((patch-patch.mean())*window))[band]**2
            if weights.sum()>0:
                sizes.append(1/np.average(f[band],weights=weights))
    return float(np.median(sizes)) if len(sizes)>=4 else None


def texture(left, right):
    """避开坐骑和边缘界面，要求匹配点分散且支持同一个局部相似变换。"""
    mask = np.zeros_like(left)
    mask[180:312, 55:255] = mask[180:312, 385:565] = 255
    sift = cv2.SIFT_create(contrastThreshold=.018)
    (ka, da), (kb, db) = [sift.detectAndCompute(g, mask) for g in (left,right)]
    if da is None or db is None or len(db)<2:
        return None, 0
    matches = [m for m,n in cv2.BFMatcher().knnMatch(da,db,k=2) if m.distance < .75*n.distance]
    if len(matches)<6:
        return None, len(matches)
    x = np.float32([ka[m.queryIdx].pt for m in matches])
    y = np.float32([kb[m.trainIdx].pt for m in matches])
    mat, ok = cv2.estimateAffinePartial2D(x,y,ransacReprojThreshold=4)
    if mat is None:
        return None, 0
    pts = x[ok.ravel()>0]
    if len(pts)<max(6,len(matches)*.5) or cv2.contourArea(cv2.convexHull(pts))<900:
        return None, len(pts)
    return math.hypot(*mat[:,0]), len(pts)


def judge(o,r,ratio,delta):
    if ratio is None or delta>12 or (o["horizon"] is not None and r["horizon"] is not None
                                    and abs(o["horizon"]-r["horizon"])>.08):
        return LABELS[3]
    v = r["visual"]/o["visual"] if o["visual"] and r["visual"] else None
    if ratio<=.8 and (v is None or v>1):
        return LABELS[0]
    if ratio>=1.25 and (v is None or v<1):
        return LABELS[2]
    if .9<=ratio<=1.11 and (v is None or .75<v<1.33):
        return LABELS[1]
    return LABELS[3]


def sample(group, spacing):
    if not group:
        return []
    start, end = group[0][0], group[-1][0]
    if spacing:
        targets = np.arange(start,end+.001,spacing)
        return [group[i] for i in sorted({min(range(len(group)),key=lambda i: abs(group[i][0]-t))
                                         for t in targets})]
    bins = defaultdict(list)
    for item in group:
        bins[min(13,int(14*(item[0]-start)/max(.001,end-start)))].append(item)
    return [min(items,key=lambda item: item[2]+.6*item[3]) for items in bins.values()]


def fmt(x):
    return "—" if x is None else f"{x:.3f}"


def describe(p):
    return f'{p["frame"]} ({p["x"]:.1f},{p["y"]:.1f})'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("--owner",type=Path,default=ROOT.parent/"ok-kibo-record/user_data/recorded_routes")
    parser.add_argument("--distance",type=float,default=15,help="最大距离（米）")
    parser.add_argument("--angle",type=float,default=30,help="最大朝向差（度）")
    parser.add_argument("--spacing",type=float,help="采样间隔（米），默认每段14对")
    args = parser.parse_args()
    if args.spacing is not None and args.spacing<=0:
        parser.error("间隔必须大于零")
    rows = snapshot(args.run/"log.jsonl")
    fixes = [s for s in rows if s.get("located") and s.get("frame") is not None]
    logs = [s for s in rows if s.get("visual_height") is not None]
    owners = recordings(args.owner,{s["region"] for s in fixes})
    out = ROOT/"user_data/spatial/owner_compare"/datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S_%f")
    out.mkdir(parents=True)
    counts = Counter(定位=len(fixes))
    groups = []
    last = None
    for r in fixes:
        region = r["region"]
        key = region,r.get("seg")
        if key != last:
            seq, group, travel = [], [], 0
            groups.append(group)
            last = key
        if not owners[region]:
            counts["无主人轨迹"] += 1
            continue
        r.update(path=args.run/"frames"/f'{r["frame"]:06d}.jpg',scale=owners[region][0]["scale"],
                 seq=seq,i=len(seq))
        if seq:
            travel += distance(r,seq[-1])
        seq.append(r)
        if not r["path"].is_file():
            counts["缺回放图"] += 1
            continue
        match = nearest(r,owners[region],args.distance,args.angle)
        if match is None:
            counts["缺朝向" if r.get("heading") is None else "无合格主人帧"] += 1
            continue
        group.append((travel,r,*match))
        counts["匹配"] += 1

    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",18)
    pairs = []
    print(NOTE)
    print("段 地图 主人帧(坐标) 回放帧(坐标) 距离米 朝向差° 地平线主/回 视觉主/回 纹理比 同名尺度比 判定")
    for num,group in enumerate(groups,1):
        tiles = []
        for travel,r,d,delta,o in sample(group,args.spacing):
            left,right = load(o),load(r)
            if left is None or right is None:
                counts["解码失败"] += 1
                continue
            a,b = [cv2.cvtColor(im,cv2.COLOR_BGR2GRAY) for im in (left,right)]
            owner,replay = measure(o,a,[]),measure(r,b,logs)
            ratio,n = texture(a,b)
            owner["detail_px"],replay["detail_px"] = detail(a),detail(b)
            spectral = replay["detail_px"]/owner["detail_px"] if owner["detail_px"] and replay["detail_px"] else None
            label = judge(owner,replay,ratio,delta)
            row = dict(segment=r.get("seg"),travel_m=travel,owner=owner,replay=replay,
                       distance_m=d,angle_deg=delta,texture_ratio=spectral,feature_ratio=ratio,inliers=n,label=label)
            pairs.append(row)
            print(num,r["region"],describe(o),describe(r),f"{d:.1f} {delta:.1f}",
                  *(fmt(owner[k])+"/"+fmt(replay[k]) for k in ("horizon","visual")),fmt(spectral),fmt(ratio),label)
            tile = Image.new("RGB",(1280,404),"#142437")
            draw = ImageDraw.Draw(tile)
            draw.text((12,9),f'主人  {o["region"]}  {describe(o)}',font=font)
            draw.text((652,9),f'回放  {describe(r)}   相距 {d:.1f} 米   朝向差 {delta:.1f}°   {label}',font=font)
            tile.paste(Image.fromarray(cv2.cvtColor(np.hstack((left,right)),cv2.COLOR_BGR2RGB)),(0,44))
            tiles.append((tile,row))
        pages = (len(tiles)+3)//4
        for j in range(pages):
            batch = tiles[j*len(tiles)//pages:(j+1)*len(tiles)//pages]
            sheet = Image.new("RGB",(1280,404*len(batch)))
            name = f"seg{num:02d}_{j+1:02d}.jpg"
            for i,(tile,row) in enumerate(batch):
                sheet.paste(tile,(0,i*404))
                row.update(sheet=name,row=i+1)
            sheet.save(out/name,quality=94)
    distribution = {k:sum(p["label"]==k for p in pairs) for k in LABELS}
    top = sorted((p for p in pairs if p["label"]==LABELS[0]),key=lambda p:p["feature_ratio"])[:5]
    review = sorted((p for p in pairs if p["texture_ratio"] is not None
                     and p["texture_ratio"] < 1 and p["angle_deg"] <= 12
                     and p["label"] == LABELS[3]),key=lambda p:p["texture_ratio"])[:5]
    summary = dict(run=args.run.name,distance_m=args.distance,angle_deg=args.angle,spacing_m=args.spacing,
                   note=NOTE,counts=counts,distribution=distribution,top5=top,
                   texture_review_only=review,pairs=pairs)
    (out/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False),"utf-8")
    print(dict(counts),distribution)
    print("最偏高（最多五对）" if top else "没有足够证据列出明显偏高点")
    for p in top:
        print(p["owner"]["region"],describe(p["owner"]),describe(p["replay"]),p["sheet"],p["row"])
    if review:
        print("另列纹理变细的复核点（不能据此判高，最多五对）")
        for p in review:
            print(p["owner"]["region"],describe(p["owner"]),describe(p["replay"]),
                  fmt(p["texture_ratio"]),p["sheet"],p["row"])
    print(out)


if __name__ == "__main__":
    main()
