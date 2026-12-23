"""离线评估；默认分析最近三份 wall.bin。图表仅含统计数据。"""
import argparse
from bisect import bisect_right
import csv
import json
from pathlib import Path
import struct
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.kibo.visual_height import estimate

HEADER = struct.Struct("<d4fBBI")


def frames(path):
    with path.open("rb") as stream:
        end = path.stat().st_size
        while stream.tell()+HEADER.size <= end:
            t, x, y, scale, heading, mounted, w, size = HEADER.unpack(stream.read(HEADER.size))
            if not 0 < size <= min(end-stream.tell(), 2_000_000):
                break
            gray = cv2.imdecode(np.frombuffer(stream.read(size), np.uint8), cv2.IMREAD_GRAYSCALE)
            yield t, x, y, scale, heading, mounted, w, gray


def saved_readings(folder, root):
    result = []
    for path in root.glob("*.json"):
        try:
            meta = json.loads(path.read_text(encoding="utf8"))
            if meta["run"] != folder.name or not meta["usable"]:
                continue
            a,b = [cv2.imdecode(np.fromfile(path.with_name(f"{path.stem}_{k}.png"), np.uint8), 0)
                   for k in ("a","b")]
            if a is None or b is None:
                continue
            reading = estimate(a,b,meta["distance"],crop_fraction=1.)
            if reading:
                result.append((meta["t"],reading.meters,reading.confidence))
        except (OSError,ValueError,KeyError,cv2.error):
            continue
    return result


def analyze(folder):
    rows = []
    for line in (folder/"log.jsonl").read_bytes().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    flight = [r for r in rows if r.get("type") == "flight" and "w" in r]
    times = [r["t"] for r in flight]
    previous = None
    curve = []
    candidates = total = 0
    for frame in (frames(folder/"wall.bin") if (folder/"wall.bin").exists() else ()):
        old, previous = previous, frame
        total += 1
        t, x, y, scale, heading, mounted, w, gray = frame
        if old is None or gray is None or old[-1] is None:
            continue
        dt = t-old[0]
        dist = np.hypot(x-old[1], y-old[2])*scale
        if not (.12 <= dt <= 1 and 3 <= dist/dt <= 35 and mounted == old[5] == w == old[6] == 1
                and abs((heading-old[4]+180)%360-180) <= 2 and scale == old[3]):
            continue
        i = bisect_right(times, old[0])-1
        if i<0 or t-times[i]>2 or any(r.get("ctrl") or r.get("space") or not r.get("w")
                for r in flight[i:bisect_right(times,t)]):
            continue
        candidates += 1
        result = estimate(old[-1], gray, dist)
        if result:
            curve.append((t, result.meters, result.confidence))
    live = saved_readings(folder, ROOT/"user_data/visual_height")
    logged = [(r["t"],r["visual_height"],r["visual_confidence"]) for r in rows
              if "visual_height" in r]
    if logged or live:
        # 同一帧对也可能同时出现在实时日志里。优先真实飞行读数，避免重复计权。
        curve = logged + [point for point in live if
                          not any(abs(point[0]-t)<.15 for t,_,_ in logged)]
    curve.sort()
    pairs = []
    start = None
    structured = any(r.get("calibration_event") == "probe" for r in rows)
    for row in rows:
        event = row.get("event", "")
        kind = row.get("calibration_event")
        if kind == "probe" or (not structured and "定期触地" in event):
            start = row["t"]
            recent = [h for t,h,_ in curve if start-3 <= t <= start]
            pairs.append([start, None, float(np.median(recent)) if recent else None])
        elif start is not None and (kind == "landed" or (not structured and "坐骑落地在跑" in event)):
            if 0 < row["t"]-start <= 30:
                pairs[-1][1] = row["t"]-start
            start = None
    return curve, pairs, total, candidates


def plot(path, curve, pairs):
    image = Image.new("RGB",(920,340),"white")
    d = ImageDraw.Draw(image)
    font = ImageFont.truetype("msyh.ttc", 14)
    def panel(x, width, title, points):
        d.text((x,8), title, font=font, fill="black")
        d.line([(x,48),(x,298),(x+width,298)], fill="black")
        xmax = max([p[0] for p in points]+[1])
        ymax = max([p[1] for p in points]+[1])
        d.text((x,30), f"{ymax:.1f} m", font=font, fill="black")
        d.text((x,300), "0", font=font, fill="black")
        d.text((x+width-55,300), f"{xmax:.1f} s", font=font, fill="black")
        for t,h in points:
            px, py = x+width*t/xmax, 298-245*h/ymax
            d.ellipse((px-2,py-2,px+2,py+2),fill="#166684")
    valid = [(s,h) for _,s,h in pairs if s is not None and h is not None]
    r = correlation(valid)
    panel(20,535,"视觉高度（米）随跑图时间（秒）变化，空白表示无读数",[(t,h) for t,h,_ in curve])
    panel(595,290,f"下降时长（秒）与高度（米）  r={r}",valid)
    image.save(path)


def correlation(points):
    if len(points)<2 or min(np.ptp(np.array(points),axis=0))<=0:
        return "不可计算"
    return f"{np.corrcoef(np.array(points).T)[0,1]:.3f}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="*", type=Path)
    args = parser.parse_args()
    folders = args.folders or [p.parent for p in sorted((ROOT/"user_data/runs").glob("*/log.jsonl"),
                      key=lambda p:p.stat().st_mtime, reverse=True)[:3]]
    out = ROOT/"ai"
    out.mkdir(exist_ok=True)
    with (out/"visual_height_calibration.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["跑图","下降开始秒","落地时长秒","下降前3秒视觉中位高度米"])
        for folder in folders:
            curve,pairs,total,candidates = analyze(folder)
            plot(out/f"visual_height_{folder.name}.png",curve,pairs)
            writer.writerows([folder.name,*row] for row in pairs)
            valid = [(s,h) for _,s,h in pairs if s is not None and h is not None]
            print(folder.name, "总帧/候选/读数", total,candidates,len(curve),
                  "校准/已落地/配对",len(pairs),sum(s is not None for _,s,_ in pairs),len(valid),
                  "相关系数",correlation(valid))


if __name__ == "__main__":
    main()
