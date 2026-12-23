"""从同一批有效的非重叠长窗截取前缀，按录制比较终态遗漏。"""
from collections import Counter

from tools.spatial.audit_recordings import recordings, timeline
from tools.spatial.audit_windows import classify
from tools.spatial.persistence import Persistence


class PrefixComparison:
    def __init__(self, horizons=(100, 250, 500), margins=(0, 30)):
        self.horizons = tuple(sorted(set(horizons)))
        self.margins = tuple(dict.fromkeys(margins))
        if not self.horizons or not self.margins or not 0 <= min(self.margins) <= max(self.margins) < self.horizons[0]:
            raise ValueError("时限或过滤参数无效")
        self.last_stop = -1
        self.groups = {(m, h, fixed): Persistence() for m in self.margins
                       for h in self.horizons for fixed in (False, True)}

    def __call__(self, start, stop, previous, actual, events):
        if stop - start != self.horizons[-1]:
            raise ValueError("长窗跨度不符")
        if start <= self.last_stop:
            return
        self.last_stop = stop
        edges = timeline([e[0] for e in events])
        if edges and (edges[0] < start or edges[-1] > stop):
            raise ValueError("按键事件越界")
        current = set(previous)
        i = 0
        for h in self.horizons:
            while i < len(edges) and edges[i] <= start+h:
                _, key, down = events[i]
                if down:
                    current.add(key)
                else:
                    current.remove(key)
                i += 1
            if h == self.horizons[0]:
                early = any(e[2] for e in events[:i])
            for m in self.margins:
                if edges and edges[0] < start+m:
                    continue
                for fixed in (False, True):
                    if not fixed or early:
                        self.groups[m, h, fixed](start, start+h, previous, current, events[:i])
        if current != actual:
            raise ValueError("重建的窗口末状态不符")


def main():
    total = {}
    for index, (_, samples, keys, images) in enumerate(recordings(), 1):
        comparison = PrefixComparison()
        classify(samples, keys, images, horizon=comparison.horizons[-1], margin=0, score=comparison)
        for key, group in comparison.groups.items():
            total.setdefault(key, Counter()).update(group.counts)
            report(index, key, group.counts)
    for key, counts in total.items():
        report("合计", key, counts)


def report(index, key, c):
    m, h, fixed = key
    n = c["missed_press_windows"]
    hidden = c["hidden_press_windows"]
    print(index, m, h, "首段按下" if fixed else "全部", c["windows"],
          f"{hidden}/{n}", f"{hidden/n:.2%}" if n else "无样本")


if __name__ == "__main__":
    main()
