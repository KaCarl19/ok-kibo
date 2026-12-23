"""每趟独立统计按下事件的相位敏感性，不保存或输出按键和时间。"""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict

from tools.spatial.audit_delayed import audit
from tools.spatial.audit_recordings import recordings, timeline
from tools.spatial.audit_windows import classify


def press_risks(samples, keys, images):
    return compare_periods(samples, keys, images, (25,))[25]


def compare_periods(samples, keys, images, periods=(10, 16, 20, 25, 30)):
    if not periods or any(type(p) is not int or not 1 <= p <= 30 for p in periods):
        raise ValueError("周期须为 1 至 30 毫秒，不能超过窗口前沿保护时间")
    context = _prepare(samples, keys, images, max(periods))
    return {p: _evaluate(p, *context) for p in periods}


def _prepare(samples, keys, images, max_gap):
    events = keys["events"]
    times = timeline([e[0] for e in events])
    transitions, after, active = defaultdict(list), {}, {}
    for i, (_, key, down) in enumerate(events):
        transitions[key].append(times[i])
        if down:
            active[key] = i
        else:
            if key not in active:
                raise ValueError("未配对的释放")
            after[active.pop(key)] = times[i]

    selected = {}
    last = -1

    def collect(start, stop, previous, actual, changes):
        nonlocal last
        if start <= last:
            return
        last = stop
        first = bisect_left(times, start)
        if changes and times[first] >= start + 30:
            for i in range(first, first + len(changes)):
                if events[i][2]:
                    assert i not in selected
                    selected[i] = stop

    classify(samples, keys, images, horizon=500, margin=0, score=collect)
    # 仅需确认有跨窗按下的那些采样点仍在有效范围。
    valid = {}
    for extension in range(1, max_gap):
        valid[extension] = set()
        classify(samples, keys, images, horizon=500 + extension, margin=0,
                 score=lambda start, *_: valid[extension].add(start + 500))
    return selected, times, events, after, transitions, valid


def _evaluate(period, selected, times, events, after, transitions, valid, *, split=None):
    risks = {}
    for i, stop in selected.items():
        row = []
        for phase in range(period):
            gap = period
            wait = (phase - times[i]) % period
            if split is not None:
                # 下一采样点位于周期中间还是周期起点，决定前一段实际间隔。
                middle = (phase + split - times[i]) % period
                gap = split if middle < wait else period - split
                wait = min(wait, middle)
            tick = times[i] + wait
            if after[i] <= min(tick, stop):
                reason = "released"
            # 上一次采样时必须确实按住。区间内的短按释放不代表前一拍按住。
            elif bisect_right(transitions[events[i][1]], tick - gap) % 2:
                reason = "repress"
            elif tick > stop and stop not in valid[tick-stop]:
                reason = "unknown"
            elif after[i] <= tick:
                reason = "released"
            else:
                reason = "seen"
            row.append(reason)
        risks[i] = row
    return risks


def summarize(risks):
    counts = Counter(press=len(risks))
    for row in risks.values():
        misses = row.count("released") + row.count("repress")
        counts["affected"] += int(misses > 0)
        counts["always"] += int(misses == len(row))
        counts["uncertain"] += int("unknown" in row)
        counts["short"] += int("released" in row)
        counts["repeat"] += int("repress" in row)
        counts["both"] += int("released" in row and "repress" in row)
        counts["max_phases"] = max(counts["max_phases"], misses)
    return counts


def paired_counts(groups):
    """只在所有周期可判定的同一批事件上计算主结果，另报全样本上下界。"""
    ids = set(next(iter(groups.values())))
    if any(set(rows) != ids for rows in groups.values()):
        raise ValueError("对照事件不一致")
    complete = {i for i in ids if all("unknown" not in rows[i] for rows in groups.values())}
    for period, rows in groups.items():
        c = Counter(events=len(ids), paired=len(complete))
        for i, row in rows.items():
            if len(row) != period:
                raise ValueError("相位数与周期不一致")
            misses = row.count("released") + row.count("repress")
            c["lower"] += misses
            c["upper"] += misses + row.count("unknown")
            if i in complete:
                c["misses"] += misses
                c["affected"] += int(misses > 0)
        yield period, c


if __name__ == "__main__":
    runs = []
    for _, samples, keys, images in recordings():
        risks = press_risks(samples, keys, images)
        for phase, expected in enumerate(audit(samples, keys, images, recording_clock=True)):
            row = Counter(outcomes[phase] for outcomes in risks.values())
            assert len(risks) == expected["press"]
            assert row["unknown"] == expected["unknown"]
            assert row["released"] + row["repress"] == expected["missed"]
        runs.append(summarize(risks))
    print("趟次、有按下、有遗漏", len(runs), sum(bool(r["press"]) for r in runs),
          sum(bool(r["affected"]) for r in runs))
    for key in ("press", "affected", "always", "uncertain", "short", "repeat", "both"):
        print(key, sum(r[key] for r in runs))
    print("单次按下最多遗漏相位", max((r["max_phases"] for r in runs), default=0))
