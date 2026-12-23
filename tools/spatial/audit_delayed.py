"""仅离线核对窗口末端未检出的按下是否延迟到下一周期。"""
from bisect import bisect_right
from collections import Counter

from tools.spatial.audit_cadence import sample_counts
from tools.spatial.audit_recordings import recordings, timeline
from tools.spatial.audit_windows import classify


def tail_outcome(start, stop, previous, actual, events, phase, following):
    c = sample_counts(start, stop, previous, actual, events, 25, phase)
    result = Counter(press=c["press"], on_time=c["seen"] - c["tail_gain"],
                     missed=c["press"] - c["seen"])
    if not c["tail_gain"]:
        return result
    if following is None:
        result["unknown"] = c["tail_gain"]
        return result
    held = set(previous)
    for t, (_, key, down) in zip(timeline([e[0] for e in events]), events):
        if t > stop - 25 + phase:
            break
        if down:
            held.add(key)
        else:
            held.remove(key)
    pending = actual - held
    assert len(pending) == c["tail_gain"]
    # 原事件流已通过连续性校验。下一次采样前一旦释放，后续重按不能替代这次按下。
    released = {key for _, key, down in following if not down}
    result["late"] = len(pending - released)
    result["missed"] += len(pending & released)
    return result


def audit(samples, keys, images, *, recording_clock=False):
    events = keys["events"]
    times = timeline([e[0] for e in events])
    windows = {}
    last = -1

    def collect(start, stop, previous, actual, changes):
        nonlocal last
        if start <= last:
            return
        last = stop
        if not changes or timeline([changes[0][0]])[0] >= start + 30:
            windows[start] = (start, stop, previous, actual, changes)

    classify(samples, keys, images, horizon=500, margin=0, score=collect)
    totals = [Counter() for _ in range(25)]
    for phase in range(25):
        valid = set()
        classify(samples, keys, images, horizon=500 + phase, margin=0,
                 score=lambda start, *_: valid.add(start))
        for start, args in windows.items():
            # 以录制时间零点为原点。首 30 ms 无变化，首次采样前没有待归因的按下。
            index = (start + phase) % 25 if recording_clock else phase
            total = totals[index]
            total["windows"] += 1
            stop = start + 500
            following = (events[bisect_right(times, stop):bisect_right(times, stop + phase)]
                         if start in valid else None)
            total.update(tail_outcome(*args, phase, following))
    for total in totals:
        assert total["windows"] == len(windows)
        assert total["press"] == sum(total[k] for k in ("on_time", "late", "missed", "unknown"))
        yield total


if __name__ == "__main__":
    totals = [[Counter() for _ in range(25)] for _ in range(2)]
    for _, samples, keys, images in recordings():
        for fixed, group in enumerate(totals):
            for total, row in zip(group, audit(samples, keys, images, recording_clock=bool(fixed))):
                total.update(row)
    for key in ("windows", "press", "on_time", "late", "missed", "unknown"):
        left, right = [[row[key] for row in group] for group in totals]
        assert sum(left) == sum(right)
        print(key, "逐窗", min(left), max(left), "整趟", min(right), max(right))
