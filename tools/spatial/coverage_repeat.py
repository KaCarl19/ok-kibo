"""同一地图多趟覆盖稳定性。只分析指定的完整区域，沿用读数单列，不判定游戏内发现。"""
import argparse
from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace

from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.spatial.coverage_delta import explain_misses, lost_targets
from tools.spatial.segment_audit import SEGMENT, REGION, command_copy, snapshot, split


def history(books):
    if len(books) < 2 or not books[0]:
        raise ValueError("至少需要两趟非空的同区域报告")
    hits = Counter()
    for book in books:
        lost_targets(books[0], book)  # 校验编号、坐标和状态，不按列表顺序比较。
        hits.update(r["id"] for r in book if r["status"] in ("SCANNED", "ESTIMATED"))
    bins = Counter(hits[r["id"]] for r in books[0])
    n = len(books)
    return dict(目标=len(books[0]), 每趟达标=bins[n], 部分达标=len(books[0])-bins[n]-bins[0],
                从未达标=bins[0], 本趟沿用=sum(r["status"] == "CARRIED" for r in books[-1]))


def complete_legs(rows, region):
    n = {"xysg": 3, "fls": 5}[region]
    groups = split(rows)
    legs = []
    for i in range(1, n+1):
        label = f"{i}/{n}"
        leg = groups.get((region, label), [])
        markers = [m[3] for r in leg if (m := SEGMENT.match(r.get("event", "")))
                   and REGION[m[1]] == region and m[2] == label]
        if markers != ["：", "结束"] or not any("replay_visual_height" in r for r in leg):
            raise ValueError(f"{label} 缺完整的单次起止标记或回放测高字段")
        clean = []
        prev = None
        for row in leg:
            if "w" not in row:
                continue
            copied = command_copy(prev, row)
            prev = row
            if copied:
                continue
            if row.get("region") != region or row.get("position_present") is not True:
                row = dict(row, located_fix=False)
            clean.append(row)
        if not any(r.get("located_fix") is True and all(numeric(r.get(k)) for k in ("t","x","y"))
                   for r in clean):
            raise ValueError(f"{label} 缺可用定位")
        legs.append(clean)
    return legs


def compare(folders, region):
    if len({p.resolve() for p in folders}) != len(folders):
        raise ValueError("不能重复计入同一趟")
    books = [json.loads((p/"coverage.json").read_text(encoding="utf-8-sig"))[region]["targets"]
             for p in folders]
    stats = history(books)
    for p in folders:
        legs = complete_legs(snapshot(p/"log.jsonl"), region)
    missing = [SimpleNamespace(**r) for r in books[-1] if r["status"] in ("UNSCANNED", "CARRIED")]
    return stats, explain_misses(missing, legs, METERS_PER_PIXEL[region])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path, help="从旧到新传入独立实跑目录")
    parser.add_argument("--region", choices=("xysg", "fls"), required=True)
    args = parser.parse_args()
    stable, reasons = compare(args.folders, args.region)
    print("跨趟覆盖估计", stable)
    print("末趟未达标的分层复算", dict(reasons))
    print("仅比较报告门槛，不证明碰撞、实际离地高度或游戏内发现。")
