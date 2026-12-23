"""连续窗口逐起点检查，输出汇总，不导出原图或时间戳。"""
from tools.spatial.audit_stillness import inspect_regions, recordings


def compare(samples, images, **kwargs):
    windows, segments = [], []
    inspect_regions(samples, images, set(), thresholds=(2.,),
                    on_window=lambda *row: windows.append(row),
                    on_segment=lambda *row: segments.append(row), **kwargs)
    result = {}
    for area, columns in (("左侧", [0]), ("右侧", [1]), ("双侧同时", [0, 1])):
        matched = [(i, j) for i, j, _, peaks in windows if peaks[:, columns].max() <= 2.]
        spans = [(a, b) for side, _, a, b in segments if side == area]
        missed = sum(not any(a <= i and j <= b for a, b in spans) for i, j in matched)
        result[area] = (len(matched), missed)
    return windows, result


if __name__ == "__main__":
    for index, (_, samples, _, images) in enumerate(recordings(), 1):
        windows, counts = compare(samples, images)
        print("录制", index, "窗口数", len(windows), "通过数及未被贪心段覆盖数", counts)
        for _, _, span, peaks in windows:
            if peaks.max(axis=0).min() <= 2:
                print(span, "毫秒 左右相邻峰值及段首峰值", peaks.round(4).tolist())
