"""只读对比北京时间当天的飞行录像，支持传入 YYYYMMDD。"""
import json
import sys
from collections import Counter
from datetime import datetime, timedelta
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo.records import BEIJING
from src.kibo.route import (FlightHeight, Waypoint, flight_zones, flight_zone, mountain_ahead,
                            PLAIN_TRUST_SECONDS, PLAIN_TRUST_M, TRUST_MOVE_SECONDS, TRUST_MOVE_M)


def samples(path, counts):
    rows = []
    segment = mark = None
    with path.open("rb") as stream:
        limit = stream.seek(0, 2)
        stream.seek(0)
        while stream.tell() < limit:
            line = stream.readline(limit-stream.tell())
            if not line.endswith(b"\n"):
                break
            row = json.loads(line)
            if "seg" in row:
                if segment != row["seg"]:
                    mark = None
                segment = row["seg"]
            if row.get("probe_result") in ("下探已触地", "下探到水面") or row.get("calibration_event") == "landed":
                mark = row["t"]
            if "height_trusted" in row:
                if "ground_time_age" not in row:
                    counts["旧格式行"] += 1
                    row["ground_time_age"] = row["t"]-mark if mark is not None else None
                    row["ground_level"] = None
                row["segment"] = segment
                rows.append(row)
    return rows


def replay(path, counts, events):
    start = datetime.strptime(path.parent.name, "%Y%m%d_%H%M%S")
    rows = samples(path, counts)
    for (region, _), group in groupby(rows, lambda r: (r["region"], r["segment"])):
        labels = flight_zones(region)
        scale = METERS_PER_PIXEL.get(region)
        if not scale:
            continue
        flight = FlightHeight()
        previous = None
        # 用随后实际记录的连续航段重建折线；断开处截断。
        legs = [(edge, list(batch)) for edge, batch in groupby(group, lambda r: r.get("edge"))]
        for i, (edge, batch) in enumerate(legs):
            points = []
            if edge:
                points.append(Waypoint(*edge[-1]))
                for other, _ in legs[i+1:]:
                    if not other or other[0] != [points[-1].x, points[-1].y]:
                        break
                    points.append(Waypoint(*other[-1]))
            for r in batch:
                now = r["t"]
                age = r["ground_time_age"]
                mark = None if age is None else now-age
                if mark is None or flight.ground_time is None or abs(mark-flight.ground_time) > .15:
                    flight.ground_time = mark
                valid = r["located_fix"]
                airborne = r["height"] is not None
                if previous:
                    t, off, on = previous
                    if 0 <= now-t <= 5:
                        counts["飞行秒"] += now-t
                        counts["关"] += (now-t)*off
                        counts["开"] += (now-t)*on
                x, y = r["x"], r["y"]
                zone = flight_zone(labels, x, y) if valid else 0
                sample = SimpleNamespace(x=x, y=y, m_per_px=scale)
                climb = airborne and zone > 0 and mountain_ahead(labels, sample, points)
                counts["爬升"] += bool(climb and not flight.terrain_climb)
                if flight.note_zone(region, zone, climb):
                    events.append((region, x, y, start+timedelta(seconds=now)))
                    counts["额外下探"] += bool(airborne and r["height_trusted"])
                if valid:
                    flight.note_position((x, y), scale)
                extension = (valid and flight.same_plain and age is not None and
                             r["ground_level"] is None and 0 <= age <= PLAIN_TRUST_SECONDS and
                             flight.moved_m is not None and flight.moved_m <= PLAIN_TRUST_M and
                             (age > TRUST_MOVE_SECONDS or flight.moved_m > TRUST_MOVE_M))
                trusted = (r["height_trusted"] or extension) and not flight.terrain_invalid
                previous = (now, not r["height_trusted"], not trusted) if airborne else None


def main():
    day = sys.argv[1] if len(sys.argv) > 1 else datetime.now(BEIJING).strftime("%Y%m%d")
    paths = sorted((ROOT/"user_data/runs").glob(day+"_*/log.jsonl"))
    counts, events = Counter(), []
    for path in paths:
        replay(path, counts, events)
    print(f"北京时间 {day}，录像 {len(paths)} 份，飞行观测 {counts['飞行秒']:.1f} 秒，"
          f"缺校准年龄的旧格式行 {counts['旧格式行']} 条仅以已记录的触地或水面事件重建校准。")
    if counts["飞行秒"]:
        for mode in ("关", "开"):
            print(f"{mode}：不可信时间 {100*counts[mode]/counts['飞行秒']:.2f}%，"
                  f"额外下探估计 {counts['额外下探'] if mode=='开' else 0} 次，"
                  f"提前爬升 {counts['爬升'] if mode=='开' else 0} 次")
    print("以实录信任为基线，按相邻采样间隔计时，排除超过 5 秒的空档。"
          "每次失效时若原本可信，计一次额外下探候选；实际执行还受目标、禁区及冷却限制。")
    print(f"高山→平原触发点共 {len(events)} 个（区域，地图 x，地图 y，北京时间）")
    for region, x, y, stamp in events:
        print(f"{region}, {x:.1f}, {y:.1f}, {stamp:%Y-%m-%d %H:%M:%S.%f}")


if __name__ == "__main__":
    main()
