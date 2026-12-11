"""固定历史轨迹与视觉读数，离线比较回放高度决策。"""
import argparse
from bisect import bisect_right
from collections import Counter, deque
import json
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import route as current


def evaluate(path, logic=current):
    rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]
    stats = Counter()
    nav = None
    readings = deque(maxlen=10)
    epoch = None
    previous = None
    mounted = False
    observations = []
    samples = []
    segment = 0
    for row in rows:
        now = row["t"]
        event = row.get("event", "")
        match = re.search(r"第\s*\d+/\d+\s*段：full-(fls|xysg)-(\d+)", event)
        if match:
            route = logic.Route.load(ROOT / "assets/routes/full" / f"full-{match[1]}-{match[2]}.json")
            nav = logic.Navigator.__new__(logic.Navigator)
            nav.owner_actions = logic.owner_actions_for(route)
            nav.owner_heights = logic.owner_heights_for(route)
            nav.owner_index = nav.remaining_index = 0
            nav.owner_route, nav.owner_path, nav.owner_cum, nav.owner_progress = route, None, None, 0.
            nav.flight = logic.FlightHeight()
            nav.clock = lambda: now
            nav.forward = nav.log = lambda *_: None
            def climb(seconds, **kwargs):
                stats["net"] -= seconds * nav.flight.up * logic.FORWARD_CLIMB_GAIN
                return seconds

            def descend(seconds, **kwargs):
                stats["net"] += seconds * nav.flight.down
                return seconds
            nav._climb, nav._descend = climb, descend
            scale = METERS_PER_PIXEL[route.region]
            readings.clear()
            epoch = previous = None
            mounted = False
            segment += 1
        if nav is None:
            continue
        if "target" in row:
            nav.remaining_index = max(0, min(row["target"], len(route.waypoints)-1))
            mounted = row.get("mounted") is True
        if "起飞爬升结束" in event:
            nav._owner_forget_height()
            nav.owner_takeoff_s = nav.owner_progress
            nav.owner_settles = nav.owner_lifts = 0
        if "偏高（主人贴地飞）" in event:
            stats["observed"] += 1
        if "visual_height" in row:
            value = row["visual_height"]
            if epoch != nav.flight.visual_epoch:
                readings.clear()
                epoch = nav.flight.visual_epoch
            readings.append(value)
            samples.append((now, segment, value))
            ordered = sorted(readings)
            nav.flight.visual_median = ordered[len(ordered)//2] if len(ordered) >= 6 else None
            nav.flight.visual_recent = (now, median(list(readings)[-3:])) if len(readings) >= 3 else None
        if "located_fix" not in row:
            continue
        if previous:
            start, usable, airborne = previous
            if airborne:
                stats["time"] += now-start
                stats["usable"] += (now-start)*usable
        estimate = nav.flight.visual_median
        previous = now, estimate is not None, mounted
        if not (mounted and row["located_fix"] and row["region"] == route.region):
            continue
        x, y = row["x"], row["y"]
        if not nav._owner_on_line(x, y, scale):
            continue
        observations.append((now, segment, estimate))
        if row["space"] or row["ctrl"]:
            continue
        before = stats["net"]
        if nav._owner_step(x, y, scale):
            stats["net"] = before
            continue
        if nav._owner_lift_back(scale):
            continue
        if nav._owner_lift(scale):
            stats["lift"] += 1
            continue
        if nav._owner_settle(scale):
            stats["settle"] += 1
    times = [t for t, _, _ in samples]
    for t, seg, estimate in observations:
        future = [v for _, s, v in samples[bisect_right(times,t):bisect_right(times,t+12)] if s == seg]
        if future:
            truth = median(future)
            high = estimate is not None and estimate >= 60
            stats["high"] += truth >= 60
            stats["found"] += high and truth >= 60
            stats["flag"] += high
            stats["false"] += high and truth < 40
    return stats


def report(paths, logic):
    total = Counter()
    for path in paths:
        total.update(evaluate(path, logic))
    def ratio(a, b):
        return f"{100*total[a]/total[b]:.1f}%" if total[b] else "无样本"
    print(f"中位数可用时间 {ratio('usable','time')}，偏高发现率 {ratio('found','high')}，"
          f"误报偏高率 {ratio('false','flag')}，补降 {total['settle']} 次，补升 {total['lift']} 次，"
          f"净修正下降 {total['net']:.1f} 米，日志实记偏高修正 {total['observed']} 次")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, nargs="+")
    parser.add_argument("--compare", action="store_true", help="同时运行仓库内的 v1.0.7 基线代码")
    args = parser.parse_args()
    if args.compare:
        revision = "cdcf6c6c5ec2d616926f66020bb2c56238b38653"
        cmd = ["git", "-c", f"safe.directory={ROOT.as_posix()}", "show", revision + ":src/kibo/route.py"]
        source = subprocess.check_output(cmd, cwd=ROOT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        baseline = ModuleType("owner_height_baseline")
        sys.modules[baseline.__name__] = baseline
        exec(compile(source, "baseline/route.py", "exec"), baseline.__dict__)
        print("改动前", end="　")
        report(args.logs, baseline)
    print("工作区", end="　")
    report(args.logs, current)


if __name__ == "__main__":
    main()
