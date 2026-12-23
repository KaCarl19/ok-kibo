"""GPT 85：按原顺序回放同一批起探快照，只打印汇总，无需启动游戏。"""
from collections import Counter
from dataclasses import dataclass
from statistics import mean, median
import sys

from src.kibo.route import FlightHeight
from tools.eval_terrain_height import ROOT, TRUTH, numeric, snapshot


RUN_A = ("20261210_112754", "20261210_122038", "20261210_143121")
RUN_B = "20261210_153348"


@dataclass
class Pair:
    run: str
    region: str
    water: bool
    raw: float
    truth: float
    predicted: float
    takeoffs: int
    after_takeoff: float | None
    rise: bool
    descent: bool
    forward_climb: bool
    after_miss: bool


def replay(rows, run):
    flight = FlightHeight()
    last = pending = held = region = None
    previous_result = None
    boundary = 0
    for i, row in enumerate(rows):
        event = row.get("event", "")
        new_region = row.get("region")
        if "段结束" in event or (new_region and region and new_region != region):
            boundary = i
            last = pending = held = previous_result = None
        if new_region:
            region = new_region
        if "terrain_level" in row:
            last = row
        if event.startswith("开始按需点地下探"):
            pending = held = None
            if last is None or not numeric(last.get("height")):
                continue
            # 最近一次地面计时及本段中更晚的边界。记录耗时和百分秒量化留 0.3 秒余量。
            age = last.get("ground_time_age")
            start = last["t"] - age - .3 if numeric(age) else float("-inf")
            j = i
            while j > boundary and rows[j-1]["t"] >= start:
                j -= 1
            leg = rows[j:i]
            pulses = [r["t"] for r in leg if r.get("event") == "起飞爬升结束"]
            controls = [r for r in leg if "terrain_level" in r]
            pending = dict(run=run, region=last["region"], water="水面" in event,
                           raw=last["height"], takeoffs=len(pulses),
                           after_takeoff=row["t"]-pulses[-1] if pulses else None,
                           rise=any("前方地形上升" in r.get("event", "") for r in leg),
                           descent=any(r.get("ctrl") and not r["w"] and r["cloud"] == 0 for r in controls),
                           forward_climb=any(r.get("space") and r["w"] for r in controls),
                           after_miss=previous_result == "下探未触地")
        elif "probe_result" in row:
            previous_result = row["probe_result"]
            held = row.get("held_seconds") if previous_result == "下探已触地" else None
            if held is None:
                pending = None
        elif match := TRUTH.fullmatch(event):
            if pending is None or held is None:
                raise ValueError(f"{run} 有真值但未配到起探和成功触地")
            truth_label, estimate_label = map(float, match.groups())
            # A/B 的下降参考 8 米/秒、识别延迟 1.3 秒；逐对核对取整日志。
            truth = max(0., (held-1.3)*8.)
            if abs(truth-truth_label) > .501 or abs(pending["raw"]-estimate_label) > .501:
                raise ValueError(f"{run} 的高度或标定参数与历史取整记录不符")
            flight.height = pending["raw"]
            context = flight.bias_context = pending["region"], pending["water"]
            yield Pair(**pending, truth=truth, predicted=flight.cruise_height)
            flight.learn_cruise_bias(context, flight.height, truth)
            pending = held = None


def scores(pairs):
    before = [p.raw-p.truth for p in pairs]
    after = [p.predicted-p.truth for p in pairs]
    mae = mean(abs(e) for e in before)
    new_mae = mean(abs(e) for e in after)
    return (median(p.truth for p in pairs), median(p.raw for p in pairs),
            median(before), mae, median(after), new_mae, 100*(1-new_mae/mae) if mae else 0.)


def show(label, pairs):
    if pairs:
        print(label, len(pairs), *(f"{v:.1f}" for v in scores(pairs)), sep="\t")


def takeoff_audit(rows):
    durations, movement = [], []
    start = before = None
    awaiting = False
    holds = Counter()
    for row in rows:
        event = row.get("event")
        if event == "起飞爬升开始":
            start, before = row["t"], None
            awaiting = False
        elif event == "起飞爬升结束" and start is not None:
            durations.append(row["t"] - start)
            start, awaiting = None, before is not None
        elif "terrain_level" in row:
            if start is not None and row.get("space"):
                holds[row["w"]] += 1
                before = row["height"]
            elif awaiting:
                if numeric(row.get("height")):
                    movement.append(row["height"] - before)
                awaiting = False
    return durations, movement, holds


def main():
    print("范围\t对数\t实测中位\t原积分中位\t原偏差\t原MAE\t回放偏差\t回放MAE\t降幅%")
    groups = {}
    for run in (*RUN_A, RUN_B):
        counts = Counter()
        rows = list(snapshot(ROOT/"user_data/runs"/run/"log.jsonl", float("inf"), counts))
        if counts["损坏行"]:
            raise ValueError(f"{run} 记录损坏")
        pairs = groups[run] = list(replay(rows, run))
        if not pairs or len(pairs) != sum(r.get("probe_result") == "下探已触地" for r in rows):
            raise ValueError(f"{run} 触地配对不完整")
        show(run, pairs)
        for region in sorted({p.region for p in pairs}):
            show(region, [p for p in pairs if p.region == region])
        if run == RUN_B:
            durations, movement, holds = takeoff_audit(rows)
            print(f"B 起飞脉冲 {len(durations)} 个，中位 {median(durations):.2f} 秒，"
                  f"W 松开/按住 {holds[False]}/{holds[True]}；相邻积分可比 {len(movement)} 个，"
                  f"增加 {sum(d > 0 for d in movement)} 个，中位增量 {median(movement):.2f} 米。")
    show("A 合并", [p for run in RUN_A for p in groups[run]])
    b = groups[RUN_B]
    for label, field in [("水边", "water"), ("地形爬升", "rise"), ("巡航下降", "descent"),
                         ("带前进爬升", "forward_climb"), ("前次未触地", "after_miss")]:
        for flag in (True, False):
            show(label + ("有" if flag else "无"), [p for p in b if getattr(p, field) == flag])
    show("无地形爬升且无巡航下降", [p for p in b if not p.rise and not p.descent])
    for low, high in [(-1, 15), (15, 30), (30, 60), (60, float("inf"))]:
        show(f"起飞后 ({low},{high}] 秒", [p for p in b if p.after_takeoff is not None and low < p.after_takeoff <= high])
    show("本段无起飞脉冲", [p for p in b if p.after_takeoff is None])
    for n in sorted({p.takeoffs for p in b}):
        show(f"起飞脉冲 {n} 次", [p for p in b if p.takeoffs == n])


if __name__ == "__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    main()
