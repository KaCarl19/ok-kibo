"""导出特殊奇波的匿名观察记录，写到指定的文件。不联网，不上传，不改任何本机记录。

用法：
    .venv/Scripts/python.exe -X utf8 tools/export_obs.py 观察记录.csv [--since 2026-12-08] [--until 2026-12-22] [--replace]
每行只有六样：资料版本、游戏日、图、刷新点编号、特殊类型、这天扫过几次。没有账号、昵称、时刻、坐标、路线、截图、电脑信息。
有一个值不合规就整份不写。字段说明见 docs/spec/special-kibo.md。
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo import stats_local as stats  # noqa: E402
from src.kibo.records import DEFAULT_PATH, RecordBook  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="写到哪个文件")
    parser.add_argument("--since", default="", help="从哪个游戏日开始")
    parser.add_argument("--until", default="9999", help="到哪个游戏日为止")
    parser.add_argument("--replace", action="store_true", help="文件已经有了也重写")
    parser.add_argument("--records", default=DEFAULT_PATH, help="发现记录，默认用本机的")
    parser.add_argument("--runs", help="跑图记录的文件夹")
    parser.add_argument("--swept", help="扫过的地方的存档")
    args = parser.parse_args(argv)
    if args.out.exists() and not args.replace:
        print(f"已经有 {args.out}，没有写。要重写请加 --replace。")
        return 1
    if not args.out.absolute().parent.is_dir():
        print(f"没有这个文件夹：{args.out.absolute().parent}。没有写。")
        return 1
    days = stats.history(RecordBook(args.records).all(), args.swept, args.runs, args.since, args.until)
    rows = stats.observations(days)
    if not rows:
        print("没有可以导出的：这几天没有扫过的记录，或者本机没有刷新点资料。没有写文件。")
        return 1
    try:
        stats.check(rows)
    except ValueError as error:
        print(f"检查没通过：{error}。没有写文件。")
        return 1
    text = io.StringIO()
    csv.writer(text, lineterminator="\n").writerows([stats.FIELDS, *rows])
    draft = args.out.with_name(args.out.name + ".tmp")
    draft.write_text(text.getvalue(), encoding="utf-8", newline="\n")
    os.replace(draft, args.out)
    print(f"写好了 {args.out}：{len({row[1] for row in rows})} 个游戏日，扫过 {len({row[1:4] for row in rows if row[5]})} 次，"
          f"出过 {sum(bool(row[4]) for row in rows)} 只。")
    print("只写了文件，没有上传。前几行是：")
    print("\n".join(text.getvalue().splitlines()[:4]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
