"""从录像内的同钟事件配对，不依赖电脑时区和滚动文本日志。"""
import json
import sys
from collections import Counter, defaultdict
from math import dist
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.kibo.route import fit_climb


def read_pairs(path, counts):
    anchor = start = climb = position = level = region = None
    mode = "空中直接爬升（推定）"
    adjusted = False
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = r["t"]
            msg = r.get("event", "")
            if "传送" in msg or r.get("calibration_event") == "landed" and climb is not None:
                anchor = None
            if "双击空格起飞" in msg:
                mode = "地面双击起飞"
            if "重新召唤飞行坐骑" in msg:
                mode = "重新召唤"
            if msg == "起飞爬升开始":
                if start is not None:
                    anchor = None
                start = t
            if msg == "起飞爬升结束" and start is not None:
                climb = (climb or 0) + t-start
                start = None
            if r.get("region"):
                region = r["region"]
            if r.get("terrain_level") is not None:
                level = r["terrain_level"]
            if r.get("x") is not None and r.get("y") is not None:
                position = r["x"], r["y"]
            if "space" in r and not r.get("probe"):
                if start is None and (r["space"] or r.get("ctrl")):
                    adjusted = True
            result = r.get("probe_result")
            if not result:
                continue
            ground = result == "下探已触地"
            water = result == "下探到水面"
            if anchor and climb and ground and start is None and anchor[0] == region:
                near = (position and anchor[1] and dist(position, anchor[1]) <= 120
                        and level == anchor[2] and level not in (None, 255))
                label = mode
                if adjusted:
                    counts["触地配对另有升降输入"] += 1
                    label += "（含额外升降，仅作敏感性对照）"
                yield label, bool(near), climb, r["held_seconds"]
            elif anchor and water:
                counts["水面超时终点"] += 1
            elif anchor and adjusted:
                counts["爬升后仍有升降输入"] += 1
            anchor = (region, position, level) if ground or water else None
            mode = "水面起飞" if water else "空中直接爬升（推定）"
            start = climb = None
            adjusted = False


def main():
    groups = defaultdict(list)
    counts = Counter()
    for p in sorted((ROOT/"user_data/runs").glob("2026120*/log.jsonl")):
        for mode, near, x, y in read_pairs(p, counts):
            groups[mode].append((x, y))
            if near:
                groups["近邻同地形层（120地图像素内）/"+mode].append((x, y))
    print("以触地按键时长为因变量；残差为下降秒 RMSE。假定下降 8 米/秒时，秒数乘 8 为等效米数。")
    for label, rows in groups.items():
        xs = [x for x, _ in rows]
        print(f"{label}：{len(rows)} 对，爬升 {min(xs):.2f}～{max(xs):.2f} 秒")
        for name, m in fit_climb(rows).items():
            print(f"  {name}：升降比 {m['ratio']:.3f}，偏移 {m['offset_seconds']:.2f} 秒，残差 {m['rmse_seconds']:.2f} 秒")
    print("排除统计", dict(counts))
    print("水面满时长缺少首次贴水时刻。地形变化、未采到的按键和触地检测延迟限制置信度；绝对升速与降速不能单独识别。")


if __name__ == "__main__":
    main()
