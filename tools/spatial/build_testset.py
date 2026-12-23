"""从已有本地素材建空间感知测试集（只读素材，输出到 user_data/spatial/testset/，不提交）。

B 组「落地参考」：跑图时原地垂直下降直到落地的记录。下降前存了一张原尺寸截图（probe_NNNN.jpg），
落地后记了按住下降键的秒数。参考高度 = (秒数 - 1.3 秒起降延迟) × 8 米/秒——这是游戏内计时换算，
不是精确真值（下降速度按坐骑默认值，没有逐只实测），只用来检验模型给的高度是否单调、是否成比例。
A 组：主人手飞录制帧（1280×720），等间隔抽样。

用法：.venv/Scripts/python.exe tools/spatial/build_testset.py
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "user_data/spatial/testset"
RUNS = [ROOT / "user_data/runs", Path("installed/user_data/runs")]
RECORD = Path("user_data/recorded_routes")
LAG_S, DOWN_MPS = 1.3, 8.
MIN_HELD_S = 2.  # 太短的下降多半是刚起飞就落地，参考意义小


def probes(run: Path):
    """按日志顺序把每张下降前截图和随后那次下降的结果配对。"""
    pending = None
    rows = []
    for line in (run / "log.jsonl").open(encoding="utf-8"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if "probe_frame" in r:
            pending = (r["probe_frame"], r["t"], None)
        elif r.get("probe") and "x" in r and pending and pending[2] is None:
            pending = (pending[0], pending[1], (r["x"], r["y"]))
        elif "probe_result" in r and pending:
            rows.append(dict(frame=pending[0], t=pending[1], xy=pending[2], result=r["probe_result"],
                             held=float(r.get("held_seconds") or 0.)))
            pending = None
    return rows


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "B").mkdir(exist_ok=True)
    (OUT / "A").mkdir(exist_ok=True)
    index = []
    for base in RUNS:
        if not base.exists():
            continue
        for run in sorted(p for p in base.iterdir() if (p / "log.jsonl").exists()):
            for row in probes(run):
                src = run / row["frame"]
                if row["result"] != "下探已触地" or row["held"] < MIN_HELD_S or not src.exists():
                    continue
                name = f"{run.name}_{row['frame']}"
                dst = OUT / "B" / name
                if not dst.exists():
                    shutil.copyfile(src, dst)
                index.append(dict(group="B", file=f"B/{name}", run=run.name, held_s=row["held"],
                                  ref_m=round((row["held"] - LAG_S) * DOWN_MPS, 1), xy=row["xy"]))
    for folder in sorted(RECORD.glob("frames_*")):
        files = sorted(folder.iterdir())
        if len(files) < 1000:
            continue
        for f in files[200::len(files) // 150][:150]:
            name = f"{folder.name}_{f.name}"
            dst = OUT / "A" / name
            if not dst.exists():
                shutil.copyfile(f, dst)
            index.append(dict(group="A", file=f"A/{name}"))
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    b = [r for r in index if r["group"] == "B"]
    print(f"B 组 {len(b)} 张（参考高度 {min(r['ref_m'] for r in b):.0f}–{max(r['ref_m'] for r in b):.0f} 米），"
          f"A 组 {len(index) - len(b)} 张 → {OUT}")


if __name__ == "__main__":
    sys.exit(main())
