"""只读复核空间测试集与现有基准结果，仅输出汇总。"""
import hashlib
import json
from collections import Counter, defaultdict
from math import isfinite
from statistics import correlation, median
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "user_data/spatial"


def ranks(values):
    counts = Counter(values)
    start, rank = 0, {}
    for value in sorted(counts):
        rank[value] = start + (counts[value] + 1) / 2
        start += counts[value]
    return [rank[v] for v in values]


def rho(pairs):
    if len(pairs) < 2:
        return None
    x, y = zip(*pairs)
    if len(set(x)) < 2 or len(set(y)) < 2:
        return None
    return round(correlation(ranks(x), ranks(y)), 4)


def score(index, rows, key):
    groups = defaultdict(list)
    seen = set()
    for row in rows:
        name = row["file"]
        if name in seen or name not in index or row["ref_m"] != index[name]["ref_m"]:
            raise ValueError("重复、未知样本或参考值变化")
        seen.add(name)
        v = row.get(key)
        if v is None or not isfinite(v):
            continue
        r = index[name]
        groups[r["run"]].append((r["held_s"], -v if row["kind"] == "disparity" else v))
    if seen != set(index):
        raise ValueError("结果不完整")
    pairs = [p for group in groups.values() for p in group]
    within = [s for g in groups.values() if len(g) >= 5 and (s := rho(g)) is not None]
    return len(pairs), rho(pairs), len(within), median(within) if within else None


def timing(lines):
    pending = None
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            pending = None
            continue
        if "probe_frame" in r:
            pending = r
        elif "probe_result" in r and pending:
            if r["probe_result"] == "下探已触地" and r.get("held_seconds") is not None:
                yield pending["probe_frame"], r["held_seconds"], r["t"] - pending["t"] - r["held_seconds"]
            pending = None


def video_support(clips):
    """三帧差分每段去掉两端，转向计数是帧数，不是独立事件数。"""
    total = turning = 0
    for clip in clips:
        n = clip["frames"] - 2
        t = clip["turning_frames"]
        if not 0 <= t <= n:
            raise ValueError("视频有效帧计数异常")
        total += n
        turning += t
    return total, turning


def main():
    ts = DATA / "testset"
    samples = json.loads((ts / "index.json").read_text(encoding="utf8"))
    b = [r for r in samples if r["group"] == "B"]
    index = {r["file"]: r for r in b}
    if len(index) != len(b) or not b:
        raise ValueError("B 组为空或路径冲突")
    digests = {hashlib.sha256((ts / r["file"]).read_bytes()).digest() for r in samples}
    runs = Counter(r["run"] for r in b)
    print("总量、字节重复、B、趟数、单趟最多", len(samples), len(samples)-len(digests), len(b), len(runs), max(runs.values()))
    refs = [r["ref_m"] for r in b]
    print("范围、超过80、公式不符", min(refs), max(refs), sum(v > 80 for v in refs),
          sum(round((r["held_s"]-1.3)*8, 1) != r["ref_m"] for r in b))
    gaps = []
    for run in runs:
        for base in (ROOT / "user_data/runs", Path("installed/user_data/runs")):
            path = base / run / "log.jsonl"
            if path.exists():
                with path.open(encoding="utf8") as f:
                    for name, held, gap in timing(f):
                        if index.get(f"B/{run}_{name}", {}).get("held_s") == held:
                            gaps.append(gap)
    if gaps:
        print("日志匹配次数、非按键时间秒 min/median/max", len(gaps), *[round(fn(gaps), 3) for fn in (min, median, max)])
    for path in sorted((DATA / "bench").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf8"))
        if path.stem.endswith("_video"):
            print(path.stem, "有效帧、转向帧", video_support(data["clips"]),
                  "直行、转向闪烁", data["flicker_straight"], data["flicker_turning"])
            continue
        if "rows" not in data:
            continue
        s = data["summary"]
        print(path.stem, s["kind"], s["ms_median"], s["ms_p95"], s["vram_peak_mb"],
              score(index, data["rows"], "ground_median"), score(index, data["rows"], "plane_h"))


if __name__ == "__main__":
    main()
