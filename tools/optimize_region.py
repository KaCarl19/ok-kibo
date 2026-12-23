"""后台优化一张图的整图路线（跑图任务在跑另一张图时调用，低优先级子进程）。

用法：.venv/Scripts/python.exe tools/optimize_region.py <区域> <暂存目录>
1. 分析全部录像 → user_data/stuck_points.json
2. 这张图的常卡点和现有路线当时绕开的一样 → 不用重规划，退出码 3
3. 否则规划到暂存目录，写 READY 标记；跑图任务进这张图前（或下次开跑时）换上
只读录像与素素点位，不碰游戏。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap"), str(ROOT / "tools")]

from src.kibo.stuck_points import cluster, planning_avoid, save  # noqa: E402
from src.kibo.route_optimizer import avoid_key, meta_file  # noqa: E402
from bsm.render import METERS_PER_PIXEL  # noqa: E402

UNCHANGED = 3


def main(argv=None):
    args = argv or sys.argv[1:]
    region = args[0]
    staging = Path(args[1]) if len(args) > 1 else ROOT / "user_data/routes/staging" / region
    routes = ROOT / "user_data" / "routes"
    stuck_file = ROOT / "user_data" / "stuck_points.json"
    if len(args) > 2:
        stuck_file = Path(args[2])  # 离线复核用独立文件，避免影响正在跑的任务
    save(cluster(ROOT / "user_data" / "runs", METERS_PER_PIXEL), stuck_file)
    avoid = planning_avoid(stuck_file, region)
    from src.kibo.terrain import CACHE, approved
    terrain_stamp = (CACHE / f"{region}.npz").stat().st_mtime_ns if approved(region) is not None else 0
    key = {"version": 5, "terrain": terrain_stamp, "avoid": avoid_key(avoid)}
    for folder in (staging, routes):
        if folder == staging and not (staging / "READY").exists():
            continue
        try:
            used = json.loads(meta_file(folder, region).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if used == key and any(folder.glob(f"full-{region}-*.json")):
            if folder == routes:
                (staging / "READY").unlink(missing_ok=True)
            print("绕开区没变，不用重新规划")
            return UNCHANGED
    import plan_full
    staging.mkdir(parents=True, exist_ok=True)
    for old in staging.iterdir():
        old.unlink()
    plan_full.main([region, "--out", str(staging), "--stuck", str(stuck_file)])
    if not any(staging.glob(f"full-{region}-*.json")):
        return 1
    meta_file(staging, region).write_text(json.dumps(key), encoding="utf-8")
    (staging / "READY").write_text("ok", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
