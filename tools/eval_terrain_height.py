"""按跑图留一评估起探前的高度。只读运行日志，不连接游戏。"""
import argparse
from collections import Counter, deque
from dataclasses import dataclass
import json
from math import isfinite
from pathlib import Path
import re
from statistics import correlation, mean, median


ROOT = Path(__file__).resolve().parents[1]
TRUTH = re.compile(r"触地实测约\s*(\d+(?:\.\d+)?)\s*米（估算\s*(\d+(?:\.\d+)?)\s*米）")
GAINS = (.25, .5, 1.)
METHODS = ("积分", "原始视觉", "标定视觉", "融合")


def numeric(value):
    return type(value) in (float, int) and isfinite(value)


@dataclass(frozen=True)
class Reading:
    t: float
    meters: float
    confidence: float
    integral: float | None
    valid: bool


@dataclass(frozen=True)
class Probe:
    run: str
    truth: float
    integral: float
    readings: tuple
    terrain: str

    @property
    def visual(self):
        return median(r.meters for r in self.readings) if self.readings else None

    @property
    def trusted(self):
        return [r for r in self.readings if r.valid and r.integral is not None]


def terrain_group(event, levels):
    if "水面" in event:
        return "地图水面"
    known = [v for _, v in levels if v is not None and v != 255]
    if len(set(known)) > 1:
        return "陆地·地图层级变化"
    if len(known) >= 2 and len(known) == len(levels):
        return "陆地·地图层级稳定"
    return "陆地·层级资料不足"


def leg_boundary(row, event):
    return (row.get("calibration_event") in {"takeoff_start", "takeoff_end", "landed"}
            or row.get("ground_start") or row.get("mounted") is False
            or any(s in event for s in ("起飞", "传送", "段结束", "换坐骑前降落", "换上坐骑后")))


def extract(rows, run, min_age, max_age, counts):
    readings, levels = deque(), deque()
    last_height = pending = region = None
    landed = False
    for row in rows:
        t = row["t"]
        event = row.get("event", "")
        new_region = row.get("region")
        if leg_boundary(row, event) or (region and new_region and region != new_region):
            readings.clear()
            levels.clear()
            last_height = pending = None
            landed = False
        if new_region:
            region = new_region
        while readings and readings[0].t < t - max_age:
            readings.popleft()
        while levels and levels[0][0] < t - max_age:
            levels.popleft()

        if event.startswith(("开始按需点地下探", "开始标定下探")):
            recent = tuple(r for r in readings if min_age <= t-r.t <= max_age)
            pending = recent, terrain_group(event, levels)
            landed = False
            readings.clear()
            levels.clear()
            last_height = None
        elif "probe_result" in row:
            landed = row["probe_result"] == "下探已触地"
            counts["触地结果"] += int(landed)
            if not landed:
                pending = None
        elif match := TRUTH.fullmatch(event):
            counts["真值行"] += 1
            if pending is not None and landed:
                yield Probe(run, *map(float, match.groups()), *pending)
            pending = None
            landed = False
        elif not row.get("probe") and pending is None:
            if "terrain_level" in row:
                levels.append((t, row["terrain_level"] if row.get("located_fix") else None))
                last_height = (t, row["height"]) if numeric(row.get("height")) else None
            # 排除重复的任务摘要以及下探过程中附带的读数。
            if numeric(row.get("visual_height")) and numeric(row.get("visual_confidence")):
                confidence = row["visual_confidence"]
                horizon = row.get("visual_horizon")
                valid = (row.get("visual_gated") is None and confidence >= .5
                         and numeric(horizon) and -.15 < horizon <= .52)
                integral = last_height[1] if last_height and 0 <= t-last_height[0] <= 2 else None
                readings.append(Reading(t, row["visual_height"], confidence, integral, valid))


def snapshot(path, limit, counts):
    # 固定读取长度，正在写入的最后一行留到下次。
    with path.open("rb") as stream:
        remaining = path.stat().st_size
        while remaining > 0:
            line = stream.readline(remaining)
            remaining -= len(line)
            if not line or not line.endswith(b"\n"):
                break
            try:
                row = json.loads(line)
            except ValueError:
                counts["损坏行"] += 1
                continue
            if isinstance(row, dict) and numeric(row.get("t")) and row["t"] <= limit:
                yield row


def line_fit(pairs):
    if not pairs:
        return None
    x, y = zip(*pairs)
    mx, my = mean(x), mean(y)
    variance = sum((v-mx)**2 for v in x)
    a = sum((v-mx)*(h-my) for v, h in pairs) / variance if variance else 0.
    return a, my-a*mx


def fit(probes):
    raw, drift = [], []
    for p in probes:
        if p.readings:
            raw.append((p.visual, p.truth))
        if good := p.trusted:
            # 将真值平移回视觉采样时刻，之后由积分承接短时升降。
            drift.append((median(r.meters for r in good),
                          p.truth - p.integral + median(r.integral for r in good)))
    return line_fit(raw), line_fit(drift)


def predict(p, models, gain):
    raw_fit, drift_fit = models
    visual = p.visual
    calibrated = None
    if raw_fit and visual is not None:
        calibrated = raw_fit[0]*visual + raw_fit[1]
    fused = p.integral
    good = p.trusted
    if drift_fit and good:
        a, b = drift_fit
        delta = a*median(r.meters for r in good) + b - median(r.integral for r in good)
        fused = max(0., fused + gain*median(r.confidence for r in good)*delta)
    return p.integral, visual, calibrated, fused


def folds(probes):
    for run in sorted({p.run for p in probes}):
        yield [p for p in probes if p.run != run], [p for p in probes if p.run == run]


def select_gain(probes):
    errors = {gain: [] for gain in GAINS}
    for train, valid in folds(probes):
        models = fit(train)
        for p in valid:
            for gain in GAINS:
                errors[gain].append(abs(predict(p, models, gain)[3] - p.truth))
    return min(GAINS, key=lambda g: sum(errors[g]))


def evaluate(probes):
    results, gains = [], Counter()
    for train, test in folds(probes):
        gain = select_gain(train)
        gains[gain] += 1
        models = fit(train)
        results.extend((p, predict(p, models, gain)) for p in test)
    return results, gains


def metrics(results, method):
    pairs = [(p.truth, pred[method]) for p, pred in results if pred[method] is not None]
    if not pairs:
        return 0, None, None, 0
    truth, pred = zip(*pairs)
    r = correlation(truth, pred) if len(set(truth)) > 1 and len(set(pred)) > 1 else None
    return len(pairs), r, mean(abs(t-h) for t, h in pairs), sum(t < 20 and h >= 40 for t, h in pairs)


def fmt(v, digits=2):
    return "—" if v is None else f"{v:.{digits}f}"


def conf_group(probe):
    if not probe.readings:
        return "无读数"
    c = median(r.confidence for r in probe.readings)
    return "<0.50" if c < .5 else "0.50–<0.75" if c < .75 else "≥0.75"


def report(probes, counts):
    results, gains = evaluate(probes)
    matched = [item for item in results if item[0].readings]
    print(f"成功触地 {counts['触地结果']}，真值行 {counts['真值行']}，配对起探 {len(probes)}，"
          f"含视觉 {len(matched)}，含可融合读数 {sum(bool(p.trusted) for p in probes)}，"
          f"带真值运行 {sum(gains.values())}，损坏行 {counts['损坏行']}")
    print("| 样本 | 方法 | N | Pearson r | MAE（米） | 危险高估 |")
    print("|---|---|---:|---:|---:|---:|")
    for group, rows, methods in (("全部", results, (0, 3)), ("有视觉", matched, range(4))):
        for i in methods:
            n, r, mae, danger = metrics(rows, i)
            print(f"| {group} | {METHODS[i]} | {n} | {fmt(r,3)} | {fmt(mae)} | {danger} |")
    print("| 分组 | 总数 | 有视觉 | 积分 MAE | 原始 MAE | 标定 MAE | 融合 MAE | 危险高估 积分→融合 |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for label in (conf_group, lambda p: p.terrain):
        for key in sorted({label(p) for p in probes}):
            rows = [r for r in results if label(r[0]) == key]
            scores = [metrics(rows, i) for i in range(4)]
            print(f"| {key} | {len(rows)} | {scores[1][0]} | " + " | ".join(fmt(s[2]) for s in scores)
                  + f" | {scores[0][3]}→{scores[3][3]} |")
    _, _, baseline, old = metrics(results, 0)
    _, _, fused, new = metrics(results, 3)
    if not baseline:
        print("无法验收：缺少非零基线误差。")
        return
    gain = select_gain(probes)
    raw, drift = fit(probes)
    print(f"全数据留一选增益 {gain:g}；外层各折由训练运行选增益 {dict(gains)}")
    for name, model in (("原始视觉标定", raw), ("融合用视觉标定", drift)):
        if model:
            print(f"{name} a={model[0]:.5f}, b={model[1]:.3f} 米")
    improvement = 1 - fused / baseline
    fixed_error = sum(abs(p.truth-p.integral) for p in probes if not p.readings)
    ceiling = 1 - fixed_error / (len(probes)*baseline)
    print(f"无视觉回退积分，即使有视觉时全部预测正确，全量 MAE 最大降幅 {ceiling:.1%}。")
    sustained = sum(len(rs) >= 3 and rs[-1].t-rs[0].t >= 4 for rs in (p.trusted for p in probes))
    print(f"至少 3 条可融合读数且跨度 ≥4 秒的探针 {sustained}；真值 <20 米的探针 "
          f"{sum(p.truth < 20 for p in probes)}。")
    if len({p.run for p in probes if p.trusted}) < 3:
        print("带可融合读数的运行少于三份，无法验证内外两层按运行留一。")
        return
    passed = counts['真值行'] == len(probes) and improvement >= .30 and new <= old
    print(f"融合全量 MAE 降幅 {improvement:.1%}（要求 ≥30%），危险高估 {old}→{new}；"
          f"验收{'通过' if passed else '未通过'}。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-age", type=float, default=5., help="读数离起探至少几秒")
    parser.add_argument("--max-age", type=float, default=20., help="读数离起探至多几秒")
    parser.add_argument("--through", metavar="运行名:秒数", help="复现截点，末次运行使用相对秒数")
    args = parser.parse_args()
    if not 0 <= args.min_age < args.max_age:
        parser.error("需要 0 ≤ min-age < max-age")
    end, limit = "", float("inf")
    if args.through:
        if not re.fullmatch(r"\d{8}_\d{6}:\d+(?:\.\d+)?", args.through):
            parser.error("截点格式应为 YYYYMMDD_HHMMSS:秒数")
        end, sec = args.through.split(":")
        limit = float(sec)
    probes, counts = [], Counter()
    last, nlogs = None, 0
    for path in sorted((ROOT/"user_data/runs").glob("2026121*/log.jsonl")):
        run = path.parent.name
        if end and run > end:
            break
        rows = list(snapshot(path, limit if run == end else float("inf"), counts))
        nlogs += 1
        if rows:
            last = f"{run}:{max(r['t'] for r in rows)}"
            probes.extend(extract(rows, run, args.min_age, args.max_age, counts))
    print(f"读取 {nlogs} 份运行日志，截点 {last}，起探前 {args.min_age:g}–{args.max_age:g} 秒。")
    report(probes, counts)


if __name__ == "__main__":
    import sys
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    main()
