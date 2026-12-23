"""离线检查有先前画面的按键时长标签。只报告汇总，不生成训练样本。"""
from bisect import bisect_left, bisect_right
from collections import Counter
from statistics import median

from tools.spatial.audit_recordings import audit, recordings, timeline


def inspect_holds(samples, events, images, poll_ms):
    if type(poll_ms) is not int or poll_ms <= 0:
        raise ValueError("轮询间隔无效")
    matched = set()
    audit(samples, events, images, limits=(250,),
          on_match=lambda key, t, *_: matched.add((key, t)))
    ticks = timeline([s["t"] for s in samples])
    times = timeline([e[0] for e in events])
    counts = Counter()
    open_keys, released = {}, {}
    spans = []
    uncertain = set()
    for t, (_, key, down) in zip(times, events):
        if down not in (0, 1):
            raise ValueError("按键状态无效")
        if down:
            if key in open_keys:
                uncertain.add((key, open_keys[key]))
                counts["duplicate_down"] += 1
                continue
            if key in released:
                prev, end = released[key]
                if t - end < 2*poll_ms:
                    uncertain.update(((key, prev), (key, t)))
            open_keys[key] = t
        elif key not in open_keys:
            counts["orphan_release"] += 1
        else:
            start = open_keys.pop(key)
            released[key] = start, t
            spans.append((key, start, t))
    counts.update(closed=len(spans), unclosed=len(open_keys))
    # 半开区间。按下时间相同的不同键不推断先后，未闭合键也可能参与组合。
    all_spans = spans + [(k, t, float("inf")) for k, t in open_keys.items()]
    durations = []
    for key, start, end in spans:
        if (key, start) in uncertain or end-start < poll_ms:
            counts["ambiguous"] += 1
            continue
        if (key, start) not in matched:
            counts["no_picture"] += 1
            continue
        left = bisect_right(ticks, start)-1
        right = bisect_left(ticks, end)
        if left < 0 or right == len(ticks):
            counts["truncated_track"] += 1
            continue
        section = samples[left:right+1]
        if any(s.get("loading") or not s.get("located") or not s.get("region")
               or s["region"] != section[0].get("region") for s in section):
            counts["boundary"] += 1
            continue
        if any(k != key and a < end and b > start for k, a, b in all_spans):
            counts["overlap"] += 1
        if any(k != key and a <= start < b for k, a, b in all_spans):
            counts["overlap_at_start"] += 1
        if any(k != key and a <= start < b for k, a, b in spans):
            counts["closed_overlap_at_start"] += 1
        earlier = any(k != key and a < start < b for k, a, b in all_spans)
        simultaneous = any(k != key and a == start for k, a, _ in all_spans)
        counts[("solo", "simultaneous", "held_before", "both")[2*earlier+simultaneous]] += 1
        durations.append(end-start)
    counts["candidate"] = len(durations)
    return counts, durations


if __name__ == "__main__":
    total, lengths = Counter(), []
    for _, samples, keys, images in recordings():
        counts, durations = inspect_holds(samples, keys["events"], images, round(keys["poll_s"]*1000))
        total.update(counts)
        lengths.extend(durations)
        print(dict(counts))
    print(dict(total), "median_ms", median(lengths) if lengths else None)
