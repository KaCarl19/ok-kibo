"""分析跑图录像，列出经常卡住的地方，写 user_data/stuck_points.json（tools/plan_full.py 会绕开它们）。

用法：.venv/Scripts/python.exe tools/analyze_runs.py [--min-score 3] [--preview]
只读 user_data/runs/ 的录像，不碰游戏。
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]

from src.kibo.stuck_points import AVOID_SCORE, cluster, save  # noqa: E402
from bsm.mapdata import REGIONS  # noqa: E402
from bsm.render import METERS_PER_PIXEL  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=str(ROOT / "user_data" / "runs"))
    ap.add_argument("--out", default=str(ROOT / "user_data" / "stuck_points.json"))
    ap.add_argument("--min-score", type=float, default=AVOID_SCORE)
    ap.add_argument("--report", type=Path, default=ROOT / "ai/19_report.md")
    args = ap.parse_args(argv)
    spots = cluster(Path(args.runs), METERS_PER_PIXEL)
    if not spots:
        print("录像里没有受阻记录")
    for s in spots[:30]:
        kinds = "、".join(f"{k}×{n}" for k, n in sorted(s.kinds.items(), key=lambda kv: -kv[1]))
        mark = "绕开" if s.score >= args.min_score else "    "
        print(f"{mark} {REGIONS.get(s.region, s.region)} ({s.x:.0f}, {s.y:.0f}) 分数 {s.score:.1f}，"
              f"{s.events} 次，{len(s.runs)} 次跑图；{kinds}；{'/'.join(sorted(s.segments))}")
    rows = save(spots, Path(args.out), args.min_score)
    from run_report import write_report
    write_report(Path(args.runs), args.report)
    print(f"报告已写入 {args.report}")
    print(f"写入 {len(rows)} 个绕开点 → {args.out}")


if __name__ == "__main__":
    main()
