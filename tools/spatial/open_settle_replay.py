"""离线比较采样门槛。每个有效测高最多计一次，未模拟后续保护和假想下降。"""
import argparse
import math
import re
import sys
from collections import defaultdict
from functools import lru_cache
from itertools import accumulate, pairwise
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.kibo import route as r
from apmap.bsm.render import METERS_PER_PIXEL

AREAS = {
    "xysg3": [(2618, 2138), (2106, 2540), (3386, 1528)],
    "fls4": [(1864, 2670), (1940, 2846)],
    "fls5": [(4752, 2770), (4634, 2788)],
}


@lru_cache(None)
def geometry(seg):
    route = r.Route.load(ROOT / f"assets/routes/full/full-{seg[:-1]}-0{seg[-1]}.json")
    path = [(w.x, w.y) for w in route.waypoints]
    cum = list(accumulate((math.dist(a, b) for a, b in pairwise(path)), initial=0.))
    return path, cum, r.owner_heights_for(route)


def old(samples, now, target):
    last = samples[-3:]
    values = [v for _, v in last]
    return (len(last) == 3 and now - last[-1][0] <= 2 and now - last[0][0] <= 8
            and min(values) >= target + 10 and max(values) <= 1.5 * min(values))


def new(samples, now, target):
    return r.owner_open_low(samples, now, target)[0] is not None


def observations(file):
    # 以最近一次定位近似测高位置，按日志可见的升降事件近似样本失效边界。
    seg = fix = None
    flight = r.FlightHeight()
    with file.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            now = row["t"]
            if row.get("seg"):
                match = re.search(r"(\d+)/([35])", row["seg"])
                if match:
                    key = ("xysg" if match[2] == "3" else "fls") + match[1]
                    if key != seg:
                        seg, fix = key, None
                        flight.replay_samples = ()
            if "located_fix" in row:
                fix = row if row["located_fix"] else None
            if (row.get("space") or row.get("ctrl") or "cruise_descent_held" in row
                    or "open_settle_held" in row or "calibrate_held" in row):
                flight.replay_samples = ()
            if not seg or "visual_height" not in row or row["visual_gated"] is not None:
                continue
            v = row["visual_height"]
            if not math.isfinite(v) or v <= 0:
                continue
            flight.record_replay_height(now, v, None)
            if not fix or now-fix["t"] > 3 or fix["region"] != seg[:-1]:
                continue
            xy = fix["x"], fix["y"]
            scale = METERS_PER_PIXEL[fix["region"]]
            path, cum, heights = geometry(seg)
            progress = r._project(path, cum, xy)[0]
            near = r.owner_height_max(heights, progress, scale)
            target = max(r.OWNER_FLOOR_M, r.OWNER_OPEN_FLOOR_M, (near or 0.) + r.OWNER_OPEN_MARGIN_M)
            hit = any(math.dist(xy, p)*scale <= 150 for p in AREAS.get(seg, ()))
            yield seg, xy, hit, flight.replay_samples, now, target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    parser.add_argument("--positions", action="store_true")
    args = parser.parse_args()
    print("场次 路段 有效 旧 新 命中 新增 新增命中 命中率")
    totals = [0]*6
    for stamp in ("161707", "171639", "181803"):
        counts = defaultdict(lambda: [0]*6)
        for seg, xy, hit, samples, now, target in observations(
                args.runs / ("20261214_"+stamp) / "log.jsonl"):
            a, b = old(samples, now, target), new(samples, now, target)
            delta = b and not a
            counts[seg] = [x+y for x, y in zip(counts[seg], (1, a, b, b and hit, delta, delta and hit))]
            if args.positions and (a or b):
                print(stamp, seg, round(now, 1), *map(round, xy), "旧" if a else "-", "新" if b else "-")
        for seg in ("xysg1", "xysg2", "xysg3", "fls1", "fls2", "fls3", "fls4", "fls5"):
            values = counts[seg]
            totals = [a+b for a, b in zip(totals, values)]
            ratio = f"{values[3]/values[2]:.1%}" if values[2] else "-"
            print(stamp, seg, *values, ratio)
    print("合计", *totals)


if __name__ == "__main__":
    main()

