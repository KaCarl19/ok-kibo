"""只读拆分两趟覆盖报告差异。复用 100 米、连续 1.5 秒的估计规则，不推断实际发现。"""
import argparse
from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace

from src.kibo.coverage import Coverage
from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.spatial.segment_audit import snapshot, split


def lost_targets(previous, current):
    def lookup(rows):
        if any(v["status"] not in ("SCANNED", "ESTIMATED", "CARRIED", "UNSCANNED") for v in rows):
            raise ValueError("目标覆盖状态未知")
        targets = {v["id"]: v for v in rows}
        if len(targets) != len(rows):
            raise ValueError("目标编号重复")
        return targets

    a, b = lookup(previous), lookup(current)
    if a.keys() != b.keys() or any((a[k]["x"], a[k]["y"]) != (b[k]["x"], b[k]["y"]) for k in a):
        raise ValueError("目标或位置变化，不能逐点比较")
    def covered(table):
        return {k for k, v in table.items() if v["status"] in ("SCANNED", "ESTIMATED")}
    old, new = covered(a), covered(b)
    return [SimpleNamespace(**b[k]) for k in old-new], len(new-old)


def explain(previous, current, legs, scale):
    targets, gained = lost_targets(previous, current)
    return Counter(减少=len(targets), 新增=gained, **explain_misses(targets, legs, scale))


def explain_misses(targets, legs, scale):
    """若只保留水平距离、要求有估计、再计入原估高，逐层复算。零值仅用于去掉高度项。"""
    planar, available, fitted = (Coverage(targets) for _ in range(3))
    for rows in legs:
        for book in (planar, available, fitted):
            book.interrupt()
        for r in rows:
            if "w" not in r:
                continue
            if not numeric(r.get("t")):
                for book in (planar, available, fitted):
                    book.interrupt()
                continue
            xy = None
            if r.get("located_fix") is True and numeric(r.get("x")) and numeric(r.get("y")):
                xy = (r["x"], r["y"])
            height = r.get("replay_visual_height")
            ok = numeric(height) and height >= 0
            planar.observe(r["t"], xy, scale, 0.)
            available.observe(r["t"], xy, scale, 0. if ok else None)
            fitted.observe(r["t"], xy, scale, height if ok else None)
    return Counter(水平距离或持续时间不足=len(targets)-len(planar.scanned),
                   缺连续估高=len(planar.scanned-available.scanned),
                   计入高度后不满足=len(available.scanned-fitted.scanned),
                   离线复算不一致=len(fitted.scanned))


def compare(old, new, region):
    def targets(folder):
        return json.loads((folder/"coverage.json").read_text(encoding="utf-8-sig"))[region]["targets"]
    legs = [leg for (name, _), leg in split(snapshot(new/"log.jsonl")).items() if name == region]
    if not legs or not any("replay_visual_height" in r for leg in legs for r in leg):
        raise ValueError("缺少对应的回放测高记录")
    return explain(targets(old), targets(new), legs, METERS_PER_PIXEL[region])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--region", choices=("xysg", "fls"), default="xysg")
    args = parser.parse_args()
    print(dict(compare(args.old, args.new, args.region)))
