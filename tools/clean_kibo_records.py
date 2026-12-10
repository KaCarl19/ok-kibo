"""清理特殊奇波记录里的重复：同一游戏日、彼此 40 米内连成一片的算同一只。

用法：python tools/clean_kibo_records.py [--apply]
不带 --apply 只预览。会先备份到 user_data/backup/。只读写本地记录文件。
"""
import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo.records import BEIJING, DEFAULT_PATH, RecordBook, same_kibo  # noqa: E402

ICON_NOTE = "小地图图标推算"


def clusters(records):
    groups = []
    for r in records:
        hits = [g for g in groups if any(same_kibo(r, m) for m in g)]
        merged = [r]
        for g in hits:
            merged = g + merged
            groups.remove(g)
        groups.append(merged)
    return groups


def representative(group):
    group = sorted(group, key=lambda r: r.time_bj)
    icon = [r for r in group if r.note == ICON_NOTE]
    best = icon[0] if icon else group[len(group) // 2]
    shots = Path("user_data/kibo_shots")
    # 早期截图存在 screenshots/（ok 每次启动清空），已经不在了的就不引用
    shot = next((r for r in (icon + group) if r.screenshot and (shots / f"{r.screenshot}.png").is_file()), None)
    route = next((r.route for r in (icon + group) if r.route), None)
    from dataclasses import replace
    return replace(best, time_bj=group[0].time_bj, route=route,
                   screenshot=shot.screenshot if shot else "", source=shot.source if shot else best.source)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--path", default=str(DEFAULT_PATH))
    args = ap.parse_args(argv)
    book = RecordBook(args.path)
    records = book.all()
    kept = sorted((representative(g) for g in clusters(records)), key=lambda r: r.time_bj)
    print(f"原有 {len(records)} 条 → 清理后 {len(kept)} 只")
    for r in kept:
        print(f"  {r.time_bj}  {r.region}  ({r.x:.0f}, {r.y:.0f})  {r.route or '-'}  {r.screenshot or '无截图'}  {r.note}")
    if args.apply:
        backup = Path("user_data/backup") / f"kibo_records_{datetime.now(BEIJING):%Y%m%d_%H%M%S}.jsonl"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(book.path, backup)
        book._write(kept)
        print(f"已写回；备份在 {backup}")


if __name__ == "__main__":
    main()
