"""离线俯仰审计。所有行比例从顶部起算，光流是相对运动方向的代理量。"""
import argparse

import json
import math
from pathlib import Path
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.spatial.compare_owner_frames import angle, distance, load, measure, nearest, recordings, snapshot
from src.kibo.camera_check import horizon, Horizon
from src.kibo.visual_height import estimate

OUT = ROOT / "user_data/spatial/pitch_audit"
OWNER = ROOT.parent / "ok-kibo-record/user_data/recorded_routes"
TARGET = {"xysg": .24, "fls": .375}


def skyline(h):
    if h.row in (None, .05, .70) or h.confidence < .4:
        return None
    return h.row


def flow(a, b, gray, other):
    if gray is None or other is None or None in (a.get("heading"), b.get("heading")):
        return None
    dt = b["t"] - a["t"]
    d = distance(a, b)
    bearing = math.degrees(math.atan2(b["x"]-a["x"], a["y"]-b["y"]))
    if not (0 < dt <= 1.6 and 1 <= d <= 35*dt and angle(a["heading"], b["heading"]) <= 5
            and angle(a["heading"], bearing) <= 25):
        return None
    if any(l < b["t"] and r > a["t"] for l, r in a.get("spans", ())):
        return None
    v = estimate(gray, other, d, crop_fraction=1.)
    return v.horizon if v and v.confidence >= .5 else None


def scan(seq):
    prev = gray = None
    meters = 0.
    for p in seq:
        im = load(p)
        current = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) if im is not None else None
        h = horizon(im)
        p.update(sky=skyline(h), flow=None, raw=h.row, missing=im is None)
        if prev and prev["region"] == p["region"] and prev.get("located") and p.get("located"):
            d = distance(prev, p)
            if d <= 35*(p["t"]-prev["t"]):
                meters += d
            prev["flow"] = flow(prev, p, gray, current)
        p["m"] = round(meters, 2)
        prev, gray = p, current


def stats(values):
    v = [x for x in values if x is not None]
    if not v:
        return {"n": 0}
    return dict(n=len(v), **dict(zip(("min", "q1", "median", "q3", "max"),
                                    np.round(np.percentile(v, [0,25,50,75,100]), 4).tolist())))


def quality(seq):
    delta = [abs(p["sky"]-p["flow"]) for p in seq if None not in (p["sky"], p["flow"])]
    return dict(total=len(seq), missing=sum(p["missing"] for p in seq),
                sentinel=sum(p["raw"] in (.05,.70) for p in seq),
                skyRejected=sum(p["sky"] is None for p in seq),
                flowRejected=sum(p["flow"] is None for p in seq),
                sameFrameAbs=stats(delta), within05=sum(d <= .05 for d in delta))


def owner_report(seq, target, key):
    hits = sum(p[key] is not None and abs(p[key]-target) <= .05+1e-10 for p in seq)
    adjacent = [abs(a[key]-b[key]) for a,b in zip(seq,seq[1:])
                if None not in (a[key],b[key]) and 0 < b["t"]-a["t"] <= .5]
    bins = [[] for _ in range(10)]
    for p in seq:
        bins[min(9,int(10*p["m"]/max(.01,seq[-1]["m"])))].append(p[key])
    return dict(values=stats(p[key] for p in seq), target=target, hits=hits,
                adjacentAbs=stats(adjacent), deciles=list(map(stats,bins)))


def buckets(samples, levels):
    groups = {k: [] for k in (0,10,30,60)}
    for t,y in samples:
        age = t-max((s for s in levels if s <= t), default=-math.inf)
        if age < 95:
            groups[max(k for k in groups if k <= age)].append(y)
    return {k:stats(v) for k,v in groups.items()}


def changes(samples, events):
    diffs = []
    for t in events:
        pre = [y for s,y in samples if t-3 <= s < t]
        post = [y for s,y in samples if t < s <= t+3]
        if pre and post:
            diffs.append(float(np.median(post)-np.median(pre)))
    return dict(events=len(events), **stats(diffs))


def drift(samples, levels):
    diffs = []
    for start,end in zip(levels,levels[1:]+[math.inf]):
        early = [y for t,y in samples if start <= t < min(end,start+10)]
        late = [y for t,y in samples if start+60 <= t < min(end,start+95)]
        if early and late:
            diffs.append(float(np.median(late)-np.median(early)))
    return stats(diffs)


def audit(rows, frames, owners):
    levels = [p for p in rows if "level_down_px" in p]
    clean = [skyline(Horizon(p["horizon"],p["horizon_confidence"])) for p in levels]
    result = dict(end=max(p["t"] for p in rows), quality=quality(frames),
                  level=dict(total=len(levels), full=sum(p["level_down_px"]==3120 for p in levels),
                             detected=sum(p["level_limit_detected"] for p in levels),
                             fallback=sum(p["horizon"]==.05 for p in levels),
                             measured=stats(p["horizon"] for p in levels if p["horizon"] not in (None,.05,.70)),
                             accepted=stats(clean)), owner={}, series={}, pairs={})
    for region,seq in owners.items():
        result["owner"][region] = dict(quality=quality(seq), meters=seq[-1]["m"],
            **{k:owner_report(seq,TARGET[region],k) for k in ("sky","flow")})
    events = {name:[p["t"] for p in rows if p.get("event","").startswith(prefix)]
              for name,prefix in [("爬升",("照主人录制爬升","照主人录制原地爬升")),
                                  ("下降","照主人录制下降"),("受阻","回放：顶住不动，往上抬升"),
                                  ("传送加载","传送加载中")]}
    events["航向变化≥15度"] = [b["t"] for a,b in zip(frames,frames[1:])
        if a["region"]==b["region"] and 0 < b["t"]-a["t"] <= 2
        and None not in (a["heading"],b["heading"]) and angle(a["heading"],b["heading"])>=15]
    series = {k:[(p["t"],p[k]) for p in frames if p[k] is not None] for k in ("sky","flow")}
    series["日志光流"] = [(p["t"],p["visual_horizon"]) for p in rows
                        if p.get("visual_horizon") is not None and not p.get("visual_gated")
                        and p["visual_confidence"] >= .5]
    for key, samples in series.items():
        result["series"][key] = dict(total=len(samples), buckets=buckets(samples,[p["t"] for p in levels]),
            pairedDrift=drift(samples,sorted(p["t"] for p in levels)),
            events={name:changes(samples,times) for name,times in events.items()})
    pairs = []
    logs = [r for r in rows if r.get("visual_horizon") is not None
            and not r.get("visual_gated") and r["visual_confidence"] >= .5]
    for i,p in enumerate(frames):
        p.update(seq=frames,i=i)
        match = nearest(p,owners[p["region"]])
        if match and not p["missing"]:
            d,deg,o = match
            pair = dict(x=p["x"],y=p["y"],ownerX=o["x"],ownerY=o["y"],
                        region=p["region"],t=p["t"],distance=d,angle=deg)
            for k in ("sky","flow"):
                pair[k] = p[k]-o[k] if None not in (p[k],o[k]) else None
            pair["compare"] = None
            for label,point,source in (("replay",p,logs),("owner",o,[])):
                im = load(point)
                if im is None:
                    break
                info = measure(point,cv2.cvtColor(im,cv2.COLOR_BGR2GRAY),source)
                pair[label] = info["horizon"] if (info.get("confidence") or 0) >= .5 else None
                pair[label+"Source"] = info["source"]
            if None not in (pair.get("owner"),pair.get("replay")):
                pair["compare"] = pair["replay"]-pair["owner"]
            pairs.append(pair)
    result["pairs"] = dict(total=len(pairs), **{k:stats(p[k] for p in pairs) for k in ("sky","flow","compare")})
    result["checks"] = [p for p in pairs if p["region"]=="xysg" and
                        (p["ownerX"],p["ownerY"]) in ((5620,3790),(6208,3356),(6116,3212))]
    result["pairDetails"] = pairs
    return result

def fmt(s):
    if not s["n"]:
        return "无法判定（0）"
    return f"{s['n']}  {s['q1']:.3f}  {s['median']:.3f}  {s['q3']:.3f}"


def first_segment(rows):
    label = "新芽山谷 第 1/3 段"
    start = next(i for i,r in enumerate(rows) if r.get("event","").startswith(label+"："))
    for i in range(start+1,len(rows)):
        event = rows[i].get("event","")
        if event.startswith(label+"结束"):
            return rows[start:i+1], True
        if "段：full-" in event:
            return rows[start:i], False
    return rows[start:], False


def compare_runs(paths, folder):
    from PIL import Image, ImageDraw, ImageFont
    owners = recordings(folder, ["xysg"])["xysg"]
    if not owners:
        raise ValueError("缺少新芽山谷录制")
    out = OUT / (paths[0].name+"_"+paths[1].name)
    out.mkdir(parents=True,exist_ok=True)
    table = ["新芽山谷第一段  样本数 下四分位 中位 上四分位"]
    groups = [owners]
    shared = {}
    def owner_flow(o):
        if "flow" not in o:
            pair = [q.copy() for q in o["seq"][o["i"]:o["i"]+2]]
            scan(pair)
            o["flow"] = pair[0]["flow"]
        return o["flow"]

    for title,path in zip(("修正前","修正后"),paths):
        rows,done = first_segment(snapshot(path/"log.jsonl"))
        events = [r.get("event","") for r in rows]
        levels = [r["t"] for r in rows if "level_down_px" in r]
        frames = [r for r in rows if r.get("located") and r.get("frame") is not None
                  and r.get("region")=="xysg"]
        spans = [(r["t"]-.3,r["t"]+.5) for r in rows if r.get("space") or r.get("ctrl")]
        for p in frames:
            p.update(path=path/"frames"/f'{p["frame"]:06d}.jpg',scale=owners[0]["scale"],spans=spans)
        scan(frames)
        groups.append(frames)
        table.append(f'{title} {path.name} 截至 {rows[-1]["t"]} 秒 {"已结束" if done else "未确认结束"}')
        table.append(f'放平 {len(levels)} 低头 {sum("视角低头" in e for e in events)} '+
                     " ".join(f'{k} {sum(k in e for e in events)}' for k in
                              ("贴树太低","顶住不动","被地形困住","丢定位")))
        fixes = [r["located_fix"] for r in rows if "located_fix" in r]
        table.append(f'定位有效转无效 {sum(a and not b for a,b in zip(fixes,fixes[1:]))} 次，'
                     f'无效 {fixes.count(False)}/{len(fixes)}，定位卡住 {sum("定位结果卡住" in e for e in events)} 次')
        logs = [r for r in rows if r.get("visual_horizon") is not None
                and r["visual_confidence"] >= .5]
        for key,items in [("日志",logs),("通过门控",[r for r in logs if not r.get("visual_gated")])]:
            table.append(key+"视觉高度米 "+fmt(stats(r.get("visual_height") for r in items)))
            samples = [(r["t"],r["visual_horizon"]) for r in items]
            table.append(key+"光流 "+fmt(stats(y for _,y in samples)))
            for t,s in buckets(samples,levels).items():
                table.append(f"{key}放平后 {t}–{ {0:10,10:30,30:60,60:95}[t]} 秒 "+fmt(s))
        for t,s in buckets([(p["t"],p["flow"]) for p in frames],levels).items():
            table.append(f"邻帧放平后 {t} 秒起 "+fmt(s))
        diff,base,replay = [],[],[]
        for p in frames:
            if p["flow"] is None:
                continue
            match = nearest(p,owners)
            if not match:
                continue
            o = match[2]
            if owner_flow(o) is not None:
                base.append(o["flow"])
                replay.append(p["flow"])
                diff.append(p["flow"]-o["flow"])
        for key,values in (("同位置主人",base),("同位置回放",replay),("回放减主人",diff)):
            table.append(key+" "+fmt(stats(values)))
        for p in frames:
            log = min(logs,key=lambda r:abs(r["t"]-p["t"]),default=None)
            if log and abs(log["t"]-p["t"]) <= .35:
                p["logged"] = log["visual_horizon"]
    # 以旧趟的合格帧为锚，要求两趟都匹配同一张主人图。
    triples = []
    used = set()
    candidates = [p for p in groups[2] if "logged" in p]
    for p in groups[1]:
        if "logged" not in p:
            continue
        match = nearest(p,owners)
        if not match or owner_flow(match[2]) is None:
            continue
        o = match[2]
        other = nearest(o,candidates)
        if other and o["path"] not in used and other[2]["path"] not in used:
            used.update((o["path"],other[2]["path"]))
            triples.append((o["flow"],p["logged"],other[2]["logged"]))
    for i,label in enumerate(("主人邻帧","修正前日志","修正后日志")):
        table.append("三方同点 "+label+" "+fmt(stats(t[i] for t in triples)))
        if i:
            table.append("三方同点 差 "+fmt(stats(t[i]-t[0] for t in triples)))
    sheet = Image.new("RGB",(1920,2460),"#182635")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",19)
    points = [(5620,3790),(6208,3356),(6116,3212),(4428,1868),(3798,1820)]
    for i,(x,y) in enumerate(points+points[:1]):
        ref = dict(x=x,y=y,scale=owners[0]["scale"])
        owner = min(owners,key=lambda p:distance(ref,p))
        if i == len(points):
            owner = next((p for p in sorted(owners,key=lambda q:distance(ref,q))
                          if distance(ref,p)<=15 and all(nearest(p,g) for g in groups[1:])),owner)
        for j,(label,group) in enumerate(zip(("主人","修正前","修正后"),groups)):
            match = nearest(owner,group) if j else (0,0,owner)
            caption = label+(" 补图" if i == len(points) else "")+f" 目标({x},{y})  "
            im = None
            if not match and group:
                p = min(group,key=lambda q:distance(owner,q))
                a = (angle(owner["heading"],p["heading"])
                     if None not in (owner.get("heading"),p.get("heading")) else None)
                match = distance(owner,p),a,p
                caption += "仅示意 "
            if match:
                d,a,p = match
                im = load(p)
                caption += f'({p["x"]:.0f},{p["y"]:.0f}) 距主人{d:.1f}米 '
                caption += "方向未知" if a is None else f"方向差{a:.1f}°"
            if im is None:
                caption += " 无合格图"
            else:
                sheet.paste(Image.fromarray(cv2.cvtColor(im,cv2.COLOR_BGR2RGB)),(640*j,410*i+50))
            draw.text((640*j+8,410*i+10),caption,font=font)
            table.append(caption)
    sheet.save(out/"points.jpg",quality=94)
    report = "\n".join(table)
    (out/"table.txt").write_text(report,"utf-8")
    print(report,out,sep="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--after",type=Path,help="对比新芽山谷第一段，指定修正后目录")
    parser.add_argument("--owner", type=Path, default=OWNER)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    if args.after:
        return compare_runs([args.run,args.after],args.owner)
    rows = snapshot(args.run/"log.jsonl")
    owners = recordings(args.owner,TARGET)
    for region in TARGET:
        if not owners[region]:
            parser.error(f"缺少主人定位帧 {region}")
        scan(owners[region])
    frames = [p for p in rows if p.get("located") and p.get("frame") is not None and p["region"] in TARGET]
    spans = [(r["t"]-.3,r["t"]+.5) for r in rows if r.get("space") or r.get("ctrl")]
    for p in frames:
        p.update(path=args.run/"frames"/f'{p["frame"]:06d}.jpg',scale=owners[p["region"]][0]["scale"],
                 spans=spans)
    scan(frames)
    result = audit(rows,frames,owners)
    print("截至",result["end"],"秒  样本数  下四分位  中位  上四分位")
    names = {"flow":"邻帧光流","sky":"天际线","日志光流":"日志光流"}
    for k,s in result["series"].items():
        print(names[k],"（仅为代理量）")
        for t,v in s["buckets"].items():
            print("距放平",t,"秒起",fmt(v))
        for event,v in s["events"].items():
            print(event,v["events"],"次，前后变化",fmt(v))
    for region,s in result["owner"].items():
        for k in ("sky","flow"):
            print(region,names[k],fmt(s[k]["values"]),"常数附近",s[k]["hits"],"相邻绝对差",fmt(s[k]["adjacentAbs"]))
    for name,q in [("回放",result["quality"])]+[(k,v["quality"]) for k,v in result["owner"].items()]:
        print(name,q["total"],"天际线、光流剔除",q["skyRejected"],q["flowRejected"],"同帧绝对差",fmt(q["sameFrameAbs"]))
    print("放平后",fmt(result["level"]["accepted"]),"硬限位无法判定，缺下压末帧")
    print("同位置差 对照脚本光流",fmt(result["pairs"]["compare"]))
    for k in ("sky","flow"):
        print("同位置差",names[k],fmt(result["pairs"][k]))
    result["trajectory"] = {k:[{i:p[i] for i in ("t","m","x","y","sky","flow")} for p in seq]
                            for k,seq in owners.items()}
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"summary.json").write_text(json.dumps(result,ensure_ascii=False,allow_nan=False),"utf-8")


if __name__ == "__main__":
    main()
