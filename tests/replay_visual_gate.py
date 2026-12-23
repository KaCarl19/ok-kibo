"""只读离线复算。输入各趟目录。旧日志未记镜头意图，使用上个采样到目标的方向作代理。"""
import argparse
import bisect
import collections
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo import visual_height
from src.kibo.route import bearing
from src.tasks.KiboRouteTask import KiboRouteTask


def replay(folder):
    events = []
    fix = None
    for line in (folder / "log.jsonl").read_text(encoding="utf8").splitlines():
        row = json.loads(line)
        if "located_fix" in row:
            fix = row
        reason = row.get("visual_wait") or row.get("visual_miss") or ("读数" if "visual_height" in row else None)
        if reason and fix:
            events.append((row["t"], fix, reason))

    # 定时保留的无损帧对只复核光流，不能把首帧或抽帧 JPEG 算作有效光流。
    times = [t for t, _, _ in events]
    pairs = {}
    for meta in (folder.parents[1] / "visual_height").glob("*.json"):
        v = json.loads(meta.read_text(encoding="utf8"))
        if v.get("run") != folder.name:
            continue
        i = bisect.bisect_left(times, v["t"])
        if (i < len(times) and 0 <= times[i] - v["t"] < .35
                and v["usable"] == (events[i][2] in ("读数", "画面无法估计"))):
            images = [cv2.imread(str(meta.with_name(meta.stem + suffix)), 0)
                      for suffix in ("_a.png", "_b.png")]
            if all(im is not None for im in images):
                pairs[i] = visual_height.estimate(*images, v["distance"], crop_fraction=1.) is not None

    # 只重估原门槛拦住的帧对。原送估结果原样保留。时间取日志决策时刻，未记的节流拍不可恢复。
    task = SimpleNamespace(frame=np.zeros((360, 640, 3), np.uint8), _pressed=set(),
                           _camera_leveled=True, _vh_dumps=200, log_info=lambda *_: None,
                           _route_direction=SimpleNamespace(yaw=None))
    observed = collections.defaultdict(collections.Counter)
    result = collections.defaultdict(collections.Counter)
    sample = collections.defaultdict(collections.Counter)
    last = None
    with patch("src.tasks.KiboRouteTask.time.monotonic", new=lambda: now), \
            patch.object(visual_height, "estimate", new=lambda *a, **kw: None):
        for i, (now, s, reason) in enumerate(events):
            region = s["region"]
            counts = result[region]
            observed[region][reason] += 1
            counts[reason] += 1
            if reason in ("首帧", "间隔过长") or not last or last["region"] != region:
                task._vh_prev = task._vh_dir = None
                if reason == "首帧":
                    task._vh_turn = now
            task._holding = s["w"]
            if last and last["edge"] and last["x"] is not None:
                task._route_direction.yaw = bearing(last["x"], last["y"], *last["edge"][-1])
            else:
                task._route_direction.yaw = None
            task._vh_why = collections.Counter()
            KiboRouteTask._visual_height_tick(task, SimpleNamespace(
                x=s["x"], y=s["y"], heading=s["observed_heading"], located=s["position_present"],
                mounted=True, region=region, m_per_px=(2100 if region == "xysg" else 2500)/8192))
            last = s
            proposed = next(iter(task._vh_why), None)
            if i in pairs:
                sample[region]["原送估" if reason in ("读数", "画面无法估计") else "原拒绝", pairs[i]] += 1
            if (reason in ("缺方向参照", "方向变化", "转向未稳定")
                    and proposed in ("缺方向参照", "转向未稳定", "方向变化", "画面无法估计")):
                counts[reason] -= 1
                if proposed == "画面无法估计":
                    counts["新增送估"] += 1
                    if i in pairs:
                        sample[region]["新增", pairs[i]] += 1
                else:
                    counts[proposed] += 1
    for region, counts in result.items():
        old, saved = observed[region], sample[region]
        # 对未存图的新增帧对只给敏感性估算。转向场景成功率可能更低。
        new = counts.pop("新增送估", 0)
        actual = saved["新增", True]
        unknown = new - actual - saved["新增", False]
        rate = old["读数"] / max(1, old["读数"] + old["画面无法估计"])
        counts["读数"] += actual
        counts["画面无法估计"] += saved["新增", False]
        counts["新增无图"] = unknown
        assert sum(old.values()) == sum(counts.values())
        print(folder.name, region, "原记录", dict(old), "门槛复算", dict(counts))
        print("新增送估", new, "存图复算", dict(saved), "沿用原送估成功率的情景值",
              round(counts["读数"] + unknown * rate))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    for run in parser.parse_args().folders:
        replay(run)
