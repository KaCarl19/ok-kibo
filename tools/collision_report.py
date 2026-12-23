"""把一次跑图录像里的撞墙（受阻/后退/重新上坐骑/被困）整理成表，追加到 docs/RUN_ISSUES.md。

撞墙说明这段路线不稳定（主人 2026-12-09）：每次都记，供规划绕开和人工复查。
用法：python tools/collision_report.py [录像目录]   不给目录就用最新一次。--dry 只打印不写文件。
只读录像，不碰游戏。
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KINDS = (("画面预判前方有墙", "画面预判"), ("判定被困", "被困"), ("传送脱困", "传送脱困"), ("L3", "重新上坐骑"),
         ("L2", "后退绕行"), ("L1", "受阻爬升"), ("检测到卡住", "卡住"))


def kind_of(text):
    for key, name in KINDS:
        if key in text:
            return name
    return None


def collisions(run_dir: Path):
    rows, last = [], None
    takeoff_until = -float("inf")
    for line in (run_dir / "log.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        event = row.get("event")
        if event == "起飞爬升开始":
            takeoff_until = float("inf")
        elif event == "起飞爬升结束":
            takeoff_until = row["t"] + 2
        if row.get("located") and row.get("x") is not None:
            last = row
        elif "event" in row and (kind := kind_of(str(row["event"]))):
            if kind in {"受阻爬升", "后退绕行"} and row.get("t", 0) <= takeoff_until:
                kind = "起飞误判"
            rows.append(dict(t=row.get("t", 0), kind=kind, seg=(last or {}).get("seg") or "-",
                             target=(last or {}).get("target"), region=(last or {}).get("region"),
                             x=(last or {}).get("x"), y=(last or {}).get("y")))
    return rows


def markdown(run_dir: Path, rows):
    out = [f"\n### 撞墙记录 {run_dir.name}\n"]
    if not rows:
        return out + ["本次没有撞墙。\n"]
    predictions = sum(r["kind"] == "画面预判" for r in rows)
    takeoffs = sum(r["kind"] == "起飞误判" for r in rows)
    if takeoffs:
        out.append(f"起飞误判 {takeoffs} 次，单列。\n\n")
    if predictions or takeoffs:
        out.append(f"画面预判 {predictions} 次，实际受阻事件 {len(rows)-predictions-takeoffs} 次。\n\n")
    per_seg = Counter(r["seg"] for r in rows if r["kind"] not in {"画面预判", "起飞误判"})
    if per_seg:
        out.append("各段次数：" + "，".join(f"{seg} {n} 次" for seg, n in per_seg.items()) + "\n\n")
    out.append("| 时间(秒) | 段 | 去第几个点 | 类型 | 位置 |\n|---|---|---|---|---|\n")
    for r in rows:
        where = f"{r['region']} ({r['x']:.0f}, {r['y']:.0f})" if r["x"] is not None else "未定位"
        target = "-" if r["target"] is None else r["target"] + 1
        out.append(f"| {r['t']:.0f} | {r['seg']} | {target} | {r['kind']} | {where} |\n")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("run", nargs="?")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args(argv)
    runs = ROOT / "user_data" / "runs"
    run_dir = Path(args.run) if args.run else max(
        (d for d in runs.iterdir() if (d / "log.jsonl").is_file()), key=lambda d: d.name)
    text = "".join(markdown(run_dir, collisions(run_dir)))
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    if not args.dry:
        doc = ROOT / "docs" / "RUN_ISSUES.md"
        body = doc.read_text(encoding="utf-8")
        if f"撞墙记录 {run_dir.name}" in body:
            print("这次录像已经记过了")
            return
        if "## 撞墙记录" not in body:
            body += "\n## 撞墙记录（撞墙 = 路线不稳定，规划会把反复撞的地方绕开）\n"
        doc.write_text(body + text, encoding="utf-8")


if __name__ == "__main__":
    main()
