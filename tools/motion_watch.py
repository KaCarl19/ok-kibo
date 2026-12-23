"""在已有跑图中只读复核移动。全程不发输入，只输出汇总，不能放行补采。"""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from math import atan2, degrees, hypot
from pathlib import Path
import time

import cv2
import numpy as np

from tools.audit_basic_motion import audit, load, numeric, METERS_PER_PIXEL


def diff(a, b):
    if a is None or b is None or a.shape != b.shape:
        return None
    # 两侧背景独立比较，排除中心角色、小地图、底部技能栏等。
    h, w = a.shape
    changes = []
    for left, right in ((.1, .35), (.65, .90)):
        area = np.s_[int(.31*h):int(.76*h), int(left*w):int(right*w)]
        if min(a[area].std(), b[area].std()) < 6:
            return None
        changes.append(np.mean(cv2.absdiff(a[area], b[area]) > 12))
    return min(changes)


@lru_cache(maxsize=4096)
def change(path1, path2, stamp1, stamp2):
    def read(p):
        data = np.fromfile(p, np.uint8)
        return cv2.imdecode(data, 0) if data.size else None
    return diff(read(path1), read(path2))


def measure(folder, a, b):
    if any(type(row.get("frame")) is not int for row in [a,b]):
        return None
    p, q = [folder/"frames"/f'{r["frame"]:06d}.jpg' for r in (a,b)]
    try:
        return change(p, q, p.stat().st_mtime_ns, q.stat().st_mtime_ns)
    except (OSError, cv2.error):
        return None


def classify(frames, excursion, change_ratio):
    start, end = frames[0], frames[-1]
    if change_ratio is None:
        return "无有效画面"
    if excursion < 1:
        return "定位近静画面在变" if change_ratio >= .20 else "定位近静其余"
    if not all(numeric(r.get("heading")) for r in frames):
        return "朝向缺失"
    delta = lambda a,b: abs((a-b+180)%360-180)
    if max(delta(r["heading"], start["heading"]) for r in frames) > 10:
        return "转向中"
    scale = METERS_PER_PIXEL[start["region"]]
    for a,b in zip(frames, frames[1:]):
        if hypot(b["x"]-a["x"], b["y"]-a["y"])*scale > 35*(b["t"]-a["t"])+1:
            return "定位跳变"
    dx, dy = end["x"]-start["x"], start["y"]-end["y"]
    if hypot(dx,dy)*scale < 3 or change_ratio < .20:
        return "变化不足"
    return "方向一致" if delta(degrees(atan2(dx,dy)),start["heading"]) <= 20 else "方向不符"


def observe(folder):
    counts = Counter()
    def window(w, frames, excursion):
        if w:
            ratio = measure(folder, frames[0], frames[-1])
            counts[classify(frames, excursion, ratio)] += 1
    counts.update(audit(load(folder/"log.jsonl"), window))
    return counts


def publish(folder, path):
    c = observe(folder)
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%H:%M:%S")
    age = time.time() - (folder/"log.jsonl").stat().st_mtime
    done = (folder/"summary.md").exists() or age > 300
    status = "已停更" if done else "记录延迟" if age > 60 else "当前实跑累计"
    html = f"""<!doctype html><meta charset="utf-8"><style>
    body{{font:15px/1.7 'Microsoft YaHei',sans-serif;color:#c5d7ed;margin:0}}
    b{{color:#66e3ce}}span{{color:#ffbf82}}</style>
    <b>{status} · 北京时间 {now}</b>　前进观察窗 {c['前进窗']}　位置、方向与背景变化相符 {c['方向一致']}　方向不符 {c['方向不符']}<br>
    位移不足 1 米 {c['前进偏移不足1米']}　其中背景明显变化 {c['定位近静画面在变']}　松键观察窗 {c['松键窗']}<br>
    <span>补采未放行</span>　混合飞行仅排查疑点。转向、缺图、定位跳变等不计入方向对照。"""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(html, encoding="utf-8")
    tmp.replace(path)
    return done


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--watch", action="store_true")
    opt = parser.parse_args()
    cv2.setNumThreads(1)
    dest = Path(__file__).resolve().parents[1]/"dist/progress/motion.html"
    dest.parent.mkdir(parents=True, exist_ok=True)
    end = time.monotonic()+10800
    while not publish(opt.run, dest) and opt.watch and time.monotonic()<end:
        time.sleep(10)
