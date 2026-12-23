"""低变化窗口只用于事后分层，不作实时特征，不删除原始数据。"""
from collections import Counter

from tools.spatial.audit_recordings import audit, recordings
from tools.spatial.audit_stillness import inspect_regions
from tools.spatial.audit_windows import classify
from tools.spatial.persistence import MarginComparison


def merge(spans):
    """闭区间只合并有共同帧的片段，连续编号也可能跨采样断点。"""
    out = []
    for a, b in sorted(spans):
        if a > b:
            raise ValueError("窗口起止倒置")
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def coverage(samples, images, **kwargs):
    names, greedy, fixed = {}, [], []

    def window(a, b, span, peaks):
        if peaks.max(axis=0).min() <= 2:
            fixed.append((a, b))

    def segment(area, limit, a, b):
        if area in ("左侧", "右侧"):
            greedy.append((a, b))

    inspect_regions(samples, images, set(), thresholds=(2.,), on_window=window,
                    on_segment=segment, on_decoded=names.__setitem__, **kwargs)

    def expand(spans):
        return {names[i] for a, b in merge(spans) for i in range(a, b+1)}

    old, new = expand(greedy), expand(fixed)
    return old, new, len(merge(greedy+fixed))


class Contrast:
    """仅按评估起点对应的截图分层。先固定采样，再筛时间边缘和低变化帧。"""
    def __init__(self, excluded):
        self.excluded = excluded
        self.last = -1
        self.groups = {k: MarginComparison() for k in ("全部", "保留", "命中")}

    def __call__(self, name, start, stop, *args):
        if start <= self.last:
            return
        self.last = stop
        self.groups["全部"](start, stop, *args)
        self.groups["命中" if name in self.excluded else "保留"](start, stop, *args)


def main():
    totals = {}
    for index, (_, samples, keys, images) in enumerate(recordings(), 1):
        targets = set()
        audit(samples, keys["events"], images, limits=(250,),
              on_match=lambda key, t, captured, name: targets.add(name))
        old, new, n = coverage(samples, images)
        print("录制", index, "合并段", n, "原覆盖/新增/仅原覆盖/并集（帧、候选）",
              [(len(s), len(s & targets)) for s in (old, new-old, old-new, old|new)], flush=True)
        contrast = Contrast(old | new)
        classify(samples, keys, images, margin=0, named_score=contrast)
        for label, comparison in contrast.groups.items():
            for margin, scorer in comparison.groups.items():
                totals.setdefault((label, margin), Counter()).update(scorer.counts)
    for (label, margin), c in totals.items():
        print(label, margin, c["windows"], c["exact"], c["missed_press_windows"],
              round(100*c["exact"]/c["windows"], 4) if c["windows"] else None)


if __name__ == "__main__":
    main()
