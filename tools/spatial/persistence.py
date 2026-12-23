"""不训练模型，按录制分别评估按键状态延续假设。"""
from collections import Counter

from tools.spatial.audit_recordings import recordings, timeline
from tools.spatial.audit_windows import classify


class Persistence:
    def __init__(self, disjoint=False):
        self.disjoint = disjoint
        self.last_stop = -1
        self.counts = Counter()

    def __call__(self, start, stop, previous, actual, events):
        if self.disjoint and start <= self.last_stop:
            return
        self.last_stop = stop
        # 预测仅使用截图前状态。所有真实按下均为漏报，所有释放后仍预测的键均为多报。
        predicted = previous
        downs = Counter(key for _, key, down in events if down)
        pressed = bool(downs)
        # 已校验的交替边沿中，只有末态仍持有的最后一次按下没有在窗内释放。
        completed = sum(n - int(key in actual) for key, n in downs.items())
        repressed = bool(previous.intersection(downs))
        hidden = pressed and predicted == actual
        self.counts.update(
            windows=1, exact=int(predicted == actual),
            missed_press_windows=int(pressed),
            hidden_press_windows=int(hidden),
            completed_presses=completed,
            completed_windows=int(completed > 0),
            hidden_completed_only=int(hidden and completed and not repressed),
            hidden_repress_only=int(hidden and not completed and repressed),
            hidden_both=int(hidden and completed > 0 and repressed),
            release_windows=int(any(not down for _, _, down in events)),
            extra_keys=len(predicted - actual), missing_keys=len(actual - predicted),
        )


class MarginComparison:
    """先固定候选窗口，再对同一批窗口施加过滤，避免删窗改变后续采样相位。"""

    def __init__(self, disjoint=False):
        self.disjoint = disjoint
        self.last_stop = -1
        self.groups = {m: Persistence() for m in (0, 1, 30)}

    def __call__(self, start, stop, previous, actual, events):
        if self.disjoint and start <= self.last_stop:
            return
        self.last_stop = stop
        first = timeline([events[0][0]])[0] if events else stop
        for margin, scorer in self.groups.items():
            if first - start >= margin:
                scorer(start, stop, previous, actual, events)


def press_report():
    """按录制汇总。窗口内完成和原持有键重按可能同时发生，单独列出交集。"""
    for index, (_, samples, keys, images) in enumerate(recordings(), 1):
        score = MarginComparison(disjoint=True)
        classify(samples, keys, images, margin=0, score=score)
        for margin, group in score.groups.items():
            c = group.counts
            denominator = c["missed_press_windows"]
            hidden = c["hidden_press_windows"]
            parts = (c["hidden_completed_only"], c["hidden_repress_only"], c["hidden_both"])
            assert sum(parts) == hidden
            print("录制", index, "过滤毫秒", margin, "总窗", c["windows"],
                  "有按下", denominator, "首尾相同", hidden,
                  "占比", f"{hidden/denominator:.2%}" if denominator else "无样本",
                  "仅窗内完成/仅原键重按/兼有", parts,
                  "全部窗内完成窗数及次数", c["completed_windows"], c["completed_presses"])


def compare():
    for disjoint in (False, True):
        totals = {m: Counter() for m in (0, 1, 30)}
        for _, samples, keys, images in recordings():
            comparison = MarginComparison(disjoint)
            classify(samples, keys, images, margin=0, score=comparison)
            for margin, scorer in comparison.groups.items():
                totals[margin].update(scorer.counts)
        for margin, c in totals.items():
            print("fixed_disjoint", disjoint, "margin_ms", margin, "n", c["windows"],
                  "exact", c["exact"], "press", c["missed_press_windows"],
                  "release", c["release_windows"],
                  "match_pct", round(100*c["exact"]/c["windows"], 3) if c["windows"] else None)


if __name__ == "__main__":
    for disjoint in (False, True):
        total = Counter()
        for _, samples, keys, images in recordings():
            scorer = Persistence(disjoint)
            classify(samples, keys, images, score=scorer)
            print(disjoint, dict(scorer.counts))
            total.update(scorer.counts)
        if total["windows"]:
            print("total", dict(total), round(100*total["exact"]/total["windows"], 2))
    compare()
    press_report()
