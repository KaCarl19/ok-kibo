"""只读复算整图回放覆盖。项目根目录运行 python -m tools.spatial.coverage_fixed 趟目录 ..."""
import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from src.kibo.coverage import Coverage, FIXED_HEIGHT_M
from tools.audit_basic_motion import METERS_PER_PIXEL, numeric
from tools.spatial.coverage_delta import lost_targets
from tools.spatial.coverage_repeat import complete_legs
from tools.spatial.segment_audit import snapshot


def recount(targets, legs, scale):
    """旧档高度积分仅用有无判空中状态，不读数值。复用原报告上界确认，重算直接估计。"""
    lost_targets(targets, targets)  # 拒绝重复编号及未知状态
    book = Coverage(SimpleNamespace(**t) for t in targets)
    for leg in legs:
        book.interrupt()
        for r in leg:
            if "height_integral" not in r or "replay_visual_height" not in r:
                raise ValueError("缺少回放飞行状态")
            if not numeric(r.get("t")):
                book.interrupt()
                continue
            xy = None
            if (r.get("located_fix") is True and r.get("position_present") is True
                    and r["height_integral"] is not None and numeric(r.get("x")) and numeric(r.get("y"))):
                xy = r["x"], r["y"]
            book.observe_fixed(r["t"], xy, scale)
            height = r["replay_visual_height"]
            book.observe(r["t"], xy, scale, None, height if numeric(height) else None)
    original = {t["id"] for t in targets if t["status"] in ("ESTIMATED", "SCANNED")}
    replay = book.estimate.scanned | {t["id"] for t in targets if t["status"] == "SCANNED"}
    return (len(original), len(replay), len(replay-original), len(original-replay),
            len(book.fixed.scanned) if book.fixed else 0, len(targets))


def compare(folders):
    reference = {}
    for folder in folders:
        data = json.loads((folder / "coverage.json").read_text(encoding="utf-8-sig"))
        rows = snapshot(folder / "log.jsonl")
        for region in ("fls", "xysg"):
            targets = data[region]["targets"]
            if region in reference:
                lost_targets(reference[region], targets)
            reference[region] = targets
            yield folder.name, region, *recount(targets, complete_legs(rows, region), METERS_PER_PIXEL[region])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    print(f"趟次 区域 原估计 复算估计 多计 少计 假定{FIXED_HEIGHT_M}米 目标数")
    for row in compare(parser.parse_args().folders):
        print(*row)
