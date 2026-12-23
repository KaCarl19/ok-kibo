"""只读统计录制帧之后的输入变化。结果是窗口数，不能直接作为空闲标签。"""
from bisect import bisect_left, bisect_right
from collections import Counter

from tools.spatial.audit_recordings import recordings, timeline


def classify(samples, keys, images, horizon=250, margin=30, max_gap=500, *, score=None,
             named_score=None):
    if not 0 <= margin < horizon or max_gap <= 0:
        raise ValueError("窗口参数无效")
    events = keys["events"]
    times = timeline([x["t"] for x in samples])
    edges = timeline([x[0] for x in events])
    mouse = timeline([x[0] for x in keys["mouse"]])
    names = [(s.get("flags") or {}).get("frame") or s.get("frame") for s in samples]
    copies = Counter(names)
    held = set()
    after = [frozenset()]
    for _, key, down in events:
        if down not in (0, 1) or bool(down) == (key in held):
            raise ValueError("按键状态不连续，无法推断持有状态")
        if down:
            held.add(key)
        else:
            held.remove(key)
        after.append(frozenset(held))
    # 未松开的键只在最后一次按下之后标为未知，不污染前面的完整按键段。
    open_since = {key: max(t for t, e in zip(edges, events) if e[1] == key and e[2])
                  for key in held}
    counts = Counter()
    for i, (t, name) in enumerate(zip(times, names)):
        if not name or name not in images or copies[name] != 1:
            continue
        counts["frames"] += 1
        stop = t + horizon
        # 最后一条输入变化之后没有轮询存活证据，保守排除尾部。
        if (not edges or not mouse or stop > max(edges[-1], mouse[-1])
                or t < min(edges[0], mouse[0]) or stop > times[-1]):
            counts["outside"] += 1
            continue
        j = bisect_left(times, stop)
        if (any(not s.get("located") or s.get("loading") or not s.get("region")
                or s["region"] != samples[i].get("region") for s in samples[i:j+1])
                or any(times[k+1]-times[k] > max_gap for k in range(i,j))):
            counts["boundary"] += 1
            continue
        left = bisect_left(edges, t)
        right = bisect_right(edges, stop)
        if left < right and edges[left] < t+margin:
            counts["near_edge"] += 1
            continue
        moving = bisect_right(mouse, stop) > bisect_left(mouse, t)
        if any(e[2] for e in events[left:right]):
            label = "press"
        elif right > left:
            label = "release_only"
        elif any(t >= open_since.get(key, float("inf")) for key in after[left]):
            label = "unclosed_hold"
        elif after[left]:
            label = "held"
        elif moving:
            label = "mouse_only"
        else:
            label = "no_change_observed"
        counts[label] += 1
        if score is not None or named_score is not None:
            # 仅离线评估使用。末状态与区间事件均为标签，不能进入模型输入。
            if not any(t <= begin <= stop or (begin < t and key in after[left])
                       for key, begin in open_since.items()):
                args = (t, stop, after[left], after[right], events[left:right])
                if score is not None:
                    score(*args)
                if named_score is not None:
                    named_score(name, *args)
    return counts


if __name__ == "__main__":
    total = Counter()
    for _, samples, keys, images in recordings():
        result = classify(samples, keys, images)
        print(dict(result))
        total.update(result)
    print("total", dict(total))
