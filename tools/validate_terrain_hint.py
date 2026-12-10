"""离线核对两天的下探记录，图片只叠加北京时间 12 月 9 日的点。"""
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.kibo.obstacles import raster
from src.kibo.terrain import STEP, UNKNOWN, approved
from src.kibo.terrain_hint import ZONE_LIMIT, highland_score, zone

REGIONS = ("fls", "xysg")
CONTACT = "下探已触地"
WATER = "下探到水面"
NAMES = {"mountain": "高山", "plains": "平原", "unknown": "未知", "first": "无前次"}
RATE = 8


@dataclass
class Probe:
    region: str
    pos: tuple
    outcome: str
    previous: str
    current: str
    delta: float | None
    today: bool


def read_run(path, skipped):
    flight = pos = None
    previous = "first"
    # 活动日志仅处理打开时已写完的行。
    with path.open("rb") as stream:
        limit = stream.seek(0, 2)
        stream.seek(0)
        while stream.tell() < limit:
            line = stream.readline(limit - stream.tell())
            if not line.endswith(b"\n"):
                break
            row = json.loads(line)
            if row.get("type") != "flight":
                continue
            if not row.get("probe"):
                if "region" in row:
                    if flight and flight["region"] != row["region"]:
                        previous = "first"
                    flight, pos = row, None
                continue
            if row.get("x") is not None and row.get("y") is not None:
                pos = row["x"], row["y"]
            outcome = row.get("probe_result")
            if not outcome:
                continue
            if not flight or flight["region"] not in REGIONS:
                skipped[outcome] += 1
                if outcome in (CONTACT, WATER):
                    previous = "unknown"
                pos = flight = None
                continue
            region = flight["region"]
            if pos is None and flight.get("located_fix"):
                pos = flight.get("x"), flight.get("y")
            if pos is None or None in pos:
                skipped[outcome] += 1
                if outcome in (CONTACT, WATER):
                    previous = "unknown"
            else:
                current = zone(region, *pos)
                delta = None
                if outcome in (CONTACT, WATER) and row.get("held_seconds") is not None and flight.get("height") is not None:
                    delta = RATE * row["held_seconds"] - flight["height"]
                yield Probe(region, pos, outcome, previous, current, delta,
                            path.parent.name.startswith("20261209_"))
                if outcome in (CONTACT, WATER):
                    previous = current
            flight = pos = None


def draw(region, probes, out):
    image, _ = raster(region)
    score = highland_score(region)
    tint = image.copy()
    tint[score >= ZONE_LIMIT] = (90, 95, 225)
    tint[score <= -ZONE_LIMIT] = (225, 155, 75)
    right = cv2.addWeighted(image, .42, tint, .58, 0)
    for p in probes:
        if p.region != region or not p.today:
            continue
        color = (170, 170, 170)
        if p.delta is not None:
            t = min(abs(p.delta)/50, 1)
            end = (0, 0, 255) if p.delta >= 0 else (255, 0, 0)
            color = tuple(round(255*(1-t)+v*t) for v in end)
        point = tuple(int(n//STEP) for n in p.pos)
        cv2.circle(right, point, 7, (0, 0, 0), -1)
        cv2.circle(right, point, 5, color, -1)
    target = out / f"{region}_hint.jpg"
    cv2.imencode(".jpg", np.hstack((image, right)))[1].tofile(target)


def main():
    out = ROOT / "user_data/terrain_score"
    out.mkdir(exist_ok=True)
    probes = []
    skipped = Counter()
    for path in sorted((ROOT / "user_data/runs").glob("2026120[89]_*/log.jsonl")):
        probes.extend(read_run(path, skipped))
    grid = approved("fls")
    if grid is None:
        raise RuntimeError("缺少已审核的 fls 层级网格")
    score = highland_score("fls")
    _, valid = raster("fls")
    known = valid & (grid.levels != UNKNOWN)
    print(f"fls 审核格数 {known.sum()}，含中性分的皮尔逊相关系数 {np.corrcoef(score[known], grid.levels[known])[0,1]:.3f}")
    for region in REGIONS:
        rows = [p for p in probes if p.region == region]
        print(region, "已定位下探", dict(Counter(p.outcome for p in rows)))
        groups = defaultdict(list)
        for p in rows:
            if p.delta is not None:
                groups[p.outcome, p.previous, p.current].append(p.delta)
        for (result, prev, cur), values in sorted(groups.items()):
            print(f"  {result} {NAMES[prev]}→{NAMES[cur]} 次数 {len(values)}，偏差中位数 {np.median(values):+.1f} 米")
        draw(region, rows, out)
    crossings = [p.delta for p in probes if p.outcome == CONTACT and p.previous == "mountain" and p.current == "plains" and p.delta is not None]
    median = f"{np.median(crossings):+.1f} 米" if crossings else "无样本"
    print(f"两图高山→平原触地下探共 {len(crossings)} 次，偏差中位数 {median}")
    print("缺少配对或坐标", dict(skipped))
    print("图左原图，右侧暖色高山、冷色平原；点由蓝经白至红表示 -50 至 +50 米，灰点无偏差。")
    print("水面结果为超时推定；分组前点为同次运行同图最近的触地或水面下探。")


if __name__ == "__main__":
    main()

