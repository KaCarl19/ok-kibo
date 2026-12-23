"""固定平均周期 16 ms 的长短交替压力测试，只输出汇总。"""
from collections import Counter, defaultdict

from tools.spatial.audit_press_ids import _evaluate, _prepare
from tools.spatial.audit_recordings import recordings


def compare(samples, keys, images, offsets=(0, 1, 2, 4, 8, 14)):
    if not offsets or any(type(d) is not int or not 0 <= d <= 14 for d in offsets):
        raise ValueError("交替间隔不能超出 30 ms 窗口保护时间")
    context = _prepare(samples, keys, images, 16 + max(offsets))
    fixed = _evaluate(16, *context)
    groups = {}
    for d in offsets:
        rows = _evaluate(32, *context, split=16+d)
        reverse = _evaluate(32, *context, split=16-d)
        for i, row in rows.items():
            # 交换长短顺序只是移动原点，不重复扩大样本量。
            assert row == [reverse[i][(phase + 16 + d) % 32] for phase in range(32)]
            if d == 0:
                assert row == fixed[i] * 2
        groups[d] = rows
    return groups


def aggregate(groups):
    common = set.intersection(*(set(i for i, row in rows.items() if "unknown" not in row)
                                for rows in groups.values()))
    for d, rows in groups.items():
        misses = [sum(x in ("released", "repress") for x in rows[i]) for i in common]
        yield d, Counter(total=len(rows), paired=len(common), affected=sum(n > 0 for n in misses),
                         missed=sum(misses))


if __name__ == "__main__":
    totals = defaultdict(Counter)
    for _, samples, keys, images in recordings():
        for d, counts in aggregate(compare(samples, keys, images)):
            totals[d].update(counts)
    for d, c in totals.items():
        rate = c["missed"] / (32 * c["paired"]) if c["paired"] else None
        print(d, "总数、可比、受影响、平均遗漏率", c["total"], c["paired"], c["affected"], rate)
