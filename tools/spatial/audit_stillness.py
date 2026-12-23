"""只读审计连续低变化片段。低变化不是捕获冻结的证据，不删除任何帧。"""
from collections import Counter

import cv2
import numpy as np

from tools.spatial.audit_recordings import audit, recordings, timeline


def thumbnail(path):
    try:
        buf = np.frombuffer(path.read_bytes(), dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_REDUCED_GRAYSCALE_8)
    except (OSError, cv2.error):
        return None
    if img is None:
        return None
    # 去掉周围主要界面；保留中央场景和角色。
    return cv2.resize(img, (160, 90), interpolation=cv2.INTER_AREA)[15:75, 32:128].copy()


def step_changes(previous, current):
    """同一时间步，分别统计左、中、右三块的灰度变化及绝对差超过 5 的像素占比。"""
    delta = cv2.absdiff(previous, current)
    w = delta.shape[1] // 3
    return tuple((cv2.mean(part)[0], np.count_nonzero(part > 5) / part.size)
                 for part in (delta[:, :w], delta[:, w:-w], delta[:, -w:]))


def fixed_windows(pending, t, img, index, on_window):
    """每个起点只检查首次达到 500 ms 的窗口。峰值超过阈值后再延长也不能通过。"""
    w = img.shape[1] // 3
    sides = (img[:, :w], img[:, -w:])

    def distance(old):
        return [cv2.mean(cv2.absdiff(a, b))[0] for a, b in zip(old, sides)]

    if pending:
        step = distance(pending[-1][1])
        for start, anchor, peaks, first in pending:
            np.maximum(peaks, [step, distance(anchor)], out=peaks)
            if t - start >= 500 and index - first >= 2:
                on_window(first, index, t - start, peaks)
        pending[:] = [p for p in pending if t-p[0] < 500 or index-p[3] < 2]
    pending.append((t, sides, np.zeros((2, 2)), index))


def inspect_regions(samples, images, targets, read=thumbnail, thresholds=(0.5, 1., 2.),
                    *, on_side=None, on_window=None, on_segment=None, on_decoded=None):
    """左右取原中央裁剪的外侧各三分之一。连续性单独统计，不把低变化当作冻结。"""
    times = timeline([s["t"] for s in samples])
    names = [(s.get("flags") or {}).get("frame") or s.get("frame") for s in samples]
    copies = Counter(names)
    limits = tuple(dict.fromkeys((*thresholds, float("inf"))))
    shared = Counter()
    missed = []
    counters = {area: {v: Counter() for v in limits}
                for area in ("中央", "左侧", "右侧", "双侧同时")}
    live = {}
    pending = []
    start_reason = "录制开始"
    unseen = set(targets)

    def close(key, reason):
        group = live.pop(key, None)
        if not group:
            return
        area, limit = key
        span = group["end"] - group["start"]
        if group["n"] < 3 or span < 500:
            if area == "中央" and limit == float("inf"):
                for _ in range(group["hits"]):
                    missed.append((group["before"], reason, group["n"], span))
            return
        counts = counters[area][limit]
        if on_segment is not None and limit != float("inf"):
            on_segment(area, limit, group["first"], group["index"])
        if area in ("左侧", "右侧") and limit != float("inf"):
            if on_side is not None:
                on_side(area, limit, group["n"], span, group["hits"],
                        group["changes"] / (group["n"] - 1))
            # 描述段首纹理和首尾变化，不根据纹理自动剔除样本。
            first = group["anchor"][0]
            last = group["last"][0]
            counts["anchor_std_sum"] += round(float(first.std()), 3)
            counts["end_mad_sum"] += round(cv2.mean(cv2.absdiff(first, last))[0], 3)
        counts["segments"] += 1
        counts["frames"] += group["n"]
        counts["action_frames"] += group["hits"]
        counts["longest_ms"] = max(counts["longest_ms"], span)

    def split(reason):
        nonlocal start_reason
        pending.clear()
        for key in list(live):
            close(key, reason)
        start_reason = reason

    region = previous = None
    for t, sample, name in zip(times, samples, names):
        current = sample.get("region")
        if sample.get("loading") or not (current and sample.get("located")):
            split("加载" if sample.get("loading") else "失去定位")
            region = previous = None
            continue
        if region is not None and current != region:
            split("区域切换")
            previous = None
        region = current
        if not name:  # 定位采样频率可能高于截图频率
            continue
        img = read(images[name]) if name in images and copies[name] == 1 else None
        if img is None:
            shared["missing_or_bad"] += 1
            split("图像不可用")
            previous = None
            continue
        if previous is not None and not 0 < t-previous <= 350:
            split("时间相同" if t == previous else "间隔超过350ms")
        previous = t
        shared["decoded"] += 1
        if on_decoded is not None:
            on_decoded(shared["decoded"], name)
        unseen.discard(name)
        w = img.shape[1] // 3
        if not w:
            raise ValueError("图像宽度不足三列")
        if on_window is not None:
            fixed_windows(pending, t, img, shared["decoded"], on_window)
        views = {"中央": (img,), "左侧": (img[:, :w],), "右侧": (img[:, -w:],)}
        views["双侧同时"] = views["左侧"] + views["右侧"]
        changes = None
        for area, parts in views.items():
            for limit in limits:
                key = (area, limit)
                group = live.get(key)
                if group and limit != float("inf") and any(
                    cv2.mean(cv2.absdiff(a, b))[0] > limit
                    for prior in (group["last"], group["anchor"])
                    for a, b in zip(parts, prior)
                ):
                    close(key, "画面变化")
                    group = None
                if group is None:
                    group = live[key] = dict(start=t, anchor=parts, n=0, hits=0,
                                             before=start_reason, first=shared["decoded"])
                if on_side is not None and area in ("左侧", "右侧") and limit != float("inf"):
                    if not group["n"]:
                        group["changes"] = np.zeros((3, 2))
                    else:
                        if changes is None:
                            changes = step_changes(group["full"], img)
                        group["changes"] += changes
                    group["full"] = img
                group["last"] = parts
                group["index"] = shared["decoded"]
                group["end"] = t
                group["n"] += 1
                group["hits"] += name in targets
    split("录制结束")
    missed.extend(("未解码", "未解码", 0, 0) for _ in unseen)
    return shared, counters, missed


def inspect(samples, images, targets, read=thumbnail, thresholds=(0.5, 1., 2.)):
    thresholds = tuple(thresholds)
    shared, counts, _ = inspect_regions(samples, images, targets, read, thresholds)
    return shared, {v: counts["中央"][v] for v in thresholds}


def report_side(area, limit, n, span, hits, averages):
    print(area, limit, n, span, hits, "左中右逐步平均灰度差及变化占比",
          averages.round(4).tolist())


if __name__ == "__main__":
    for index, (_, samples, keys, images) in enumerate(recordings(), 1):
        targets = set()
        audit(samples, keys["events"], images, limits=(250,),
              on_match=lambda key, t, captured, name: targets.add(name))
        shared, counters, missed = inspect_regions(
            samples, images, targets, on_side=report_side)
        continuous = counters["中央"][float("inf")]
        assert continuous["action_frames"] + len(missed) == len(targets)
        print("录制", index, dict(shared), "候选数", len(targets), "连续", dict(continuous))
        print("未覆盖候选（前边界、后边界、段帧数、跨度毫秒）", missed)
        for area, counts in counters.items():
            print(area, {v: dict(c) for v, c in counts.items() if v != float("inf")}, flush=True)

