"""同一批 500 ms 窗口内，对比状态采样和原始按下事件。只输出汇总。"""
from collections import Counter

from tools.spatial.audit_recordings import recordings, timeline
from tools.spatial.audit_windows import classify


def sample_counts(start, stop, previous, actual, events, period, phase=0):
    """首个区间包含起点，其后左开右闭。仅区间末仍按住的最后一次按下可能被检测。"""
    if period <= 0 or stop <= start or (stop-start) % period:
        raise ValueError("采样周期必须整除窗口")
    if type(phase) is not int or not 0 <= phase < period:
        raise ValueError("采样相位越界")
    edges = timeline([e[0] for e in events])
    if edges and (edges[0] < start or edges[-1] > stop):
        raise ValueError("按键事件越界")
    counts = Counter(windows=1)
    held = set(previous)
    i = 0
    last_down = {}
    # 相位相对窗口起点。额外终态只作对照，单列其新增检出数。
    ends = list(range(start+(phase or period), stop, period))
    for end in ends + [stop]:
        before = held.copy()
        downs = Counter()
        while i < len(edges) and edges[i] <= end:
            _, key, down = events[i]
            if down not in (0, 1) or bool(down) == (key in held):
                raise ValueError("按键状态不连续")
            if down:
                held.add(key)
                downs[key] += 1
                last_down[key] = edges[i]
            else:
                held.remove(key)
                if last_down.pop(key, None) == edges[i]:
                    counts["same_ms_tap"] += 1
            i += 1
        counts["seen"] += len(held - before)
        if end == stop and phase:
            counts["tail_gain"] += len(held - before)
        for key, n in downs.items():
            counts["press"] += n
            # 互斥归因：区间内已释放的全部算成对消失；仅最后仍持有的一次可归因于重按。
            counts["released"] += n - int(key in held)
            counts["repress"] += int(key in held and key in before)
    if held != actual:
        raise ValueError("终态不一致")
    assert counts["press"] == counts["seen"] + counts["released"] + counts["repress"]
    counts["miss_windows"] = int(counts["seen"] < counts["press"])
    counts["periodic_miss"] = counts["press"] - counts["seen"] + counts["tail_gain"]
    return counts


class PhaseSweep:
    """固定起点和事件集合，逐毫秒移动周期采样点。"""
    def __init__(self, period=25, margin=30):
        if period <= 0 or 500 % period or margin < 0:
            raise ValueError("参数无效")
        self.margin = margin
        self.last = -1
        self.groups = [Counter() for _ in range(period)]

    def __call__(self, start, stop, previous, actual, events):
        if start <= self.last:
            return
        self.last = stop
        if events and timeline([events[0][0]])[0] - start < self.margin:
            return
        for phase, counts in enumerate(self.groups):
            counts.update(sample_counts(start, stop, previous, actual, events,
                                        len(self.groups), phase))


class Cadence:
    def __init__(self):
        self.last = -1
        self.groups = {(m, p): Counter() for m in (0, 30) for p in (500, 250, 100, 50, 25)}

    def __call__(self, start, stop, previous, actual, events):
        if start <= self.last:
            return
        self.last = stop
        first = timeline([events[0][0]])[0] if events else stop
        for (margin, period), counts in self.groups.items():
            if first-start >= margin:
                counts.update(sample_counts(start, stop, previous, actual, events, period))


if __name__ == "__main__":
    phases = PhaseSweep().groups
    totals = Cadence().groups
    for index, (_, samples, keys, images) in enumerate(recordings(), 1):
        score = Cadence()
        sweep = PhaseSweep()
        classify(samples, keys, images, horizon=500, margin=0, score=sweep)
        for total, group in zip(phases, sweep.groups):
            total.update(group)
        classify(samples, keys, images, horizon=500, margin=0, score=score)
        for pair, counts in score.groups.items():
            totals[pair].update(counts)
            if pair[0] == 30:
                print(index, pair, counts["seen"], counts["press"])
    for pair, counts in totals.items():
        print(pair, dict(counts))
    assert phases[0] == totals[30, 25]
    for phase, c in enumerate(phases):
        print("相位、周期遗漏、补终态新增、同毫秒短按", phase, c["periodic_miss"],
              c["tail_gain"], c["same_ms_tap"])
