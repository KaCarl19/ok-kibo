"""仅在本机复核飞行短按前进。命令回执无法提供物理松键时间或精确制动距离。"""
from collections import deque
from itertools import combinations
from pathlib import Path
import argparse

import cv2
import numpy as np

from tools.audit_basic_motion import load, numeric
from tools.spatial.audit_hover_scene import preflight
from tools.spatial.motion_pair import background, displacement


def windows(rows, folder):
    """三组定点定位和画面、一次短按、九组观察。只允许穿插成功的只读 OCR。"""
    root = folder.resolve()
    pattern = ("state", "shot") * 3 + ("key",) + ("state", "shot") * 9
    recent = deque(maxlen=len(pattern))
    blocked = False
    for row in rows:
        row = row if isinstance(row, dict) else {}
        op, p, r = row.get("op"), row.get("params", {}), row.get("result")
        if op == "down":
            blocked = True
        if (not isinstance(p, dict) or not isinstance(r, dict) or r.get("ok") is not True
                or not numeric(r.get("t"))):
            recent.clear()
            continue
        if op in ("release_all", "stop"):
            blocked = False
        if blocked or op not in (*pattern, "ocr"):
            recent.clear()
            continue
        if op == "ocr":
            continue
        if recent and not 0 < r["t"]-recent[-1][2]["t"] <= 2:
            recent.clear()
        recent.append((op, p, r))
        if tuple(v[0] for v in recent) != pattern:
            continue
        cmd = recent[6][1]
        if cmd.get("key") != "w" or not numeric(cmd.get("duration")) or not 0 < cmd["duration"] <= 1:
            continue
        samples = []
        for i in (*range(0, 6, 2), *range(7, len(pattern), 2)):
            fix = recent[i][2]
            _, args, shot = recent[i+1]
            if (shot["t"]-fix["t"] > .5 or args.get("region") not in (None, [0,0,1,1])
                    or not isinstance(shot.get("path"), str)):
                break
            path = Path(shot["path"]).resolve()
            if path.parent != root or not path.match("shot_*.png"):
                break
            samples.append((fix, shot["t"], path))
        if len({p for _, _, p in samples}) == 12:
            yield cmd["duration"], samples


def read(path):
    try:
        buf = np.fromfile(path, np.uint8)
        return cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE) if buf.size else None
    except (OSError, cv2.error):
        return None


def assess(samples):
    """只报相对运动和末段稳定性。阈值用于筛选候选，不代表设备精度。"""
    if len(samples) != 12:
        return None
    if any(not 0 < b[1]-a[1] <= 2 for a, b in zip(samples, samples[1:])):
        return None
    fixes, times, images = zip(*samples)
    origin = fixes[2]
    if not isinstance(origin.get("region"), str) or not numeric(origin.get("m_per_px")):
        return None
    if any(im is None or im.shape != (540, 960) or im.dtype != np.uint8 for im in images):
        return None
    if any(np.array_equal(a, b) for a, b in combinations(images, 2)):
        return None
    if any(not preflight(samples[i:i+3]).startswith("候选") for i in (0, 7, 8, 9)):
        return None
    distances = []
    for fix in fixes:
        d = displacement(origin, fix, rounded=False)
        if (not d or d["yaw"] is None or abs(d["yaw"]) > 5
                or fix.get("m_per_px") != origin["m_per_px"]):
            return None
        distances.append(d["metres"])

    def still(first, stop):
        for i, j in combinations(range(first, stop), 2):
            flow = background(images[i], images[j])
            if (not flow or max(abs(flow[k]) for k in ("dx", "dy", "spread")) > .5
                    or displacement(fixes[i], fixes[j], rounded=False)["metres"] > .5):
                return False
        return True

    if not still(0, 3):
        return None
    # 相对同一张按键前画面，两张后帧都要有左向左、右向右的扩张。
    flows = [background(images[2], im) for im in images[3:5]]
    if not all(flows):
        return None
    expanded = all(f["spread"]/2-abs(f["dx"]) > .5 for f in flows)
    return dict(forward=expanded and min(distances[3:5]) >= 1,
                max_metres=round(max(distances[3:]), 2), tail_seconds=round(times[-1]-times[-5], 2),
                settled=times[-1]-times[-5] >= 2 and still(7, 12))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    for duration, batch in windows(load(args.folder / "log.jsonl"), args.folder):
        result = assess([(s, t, read(p)) for s, t, p in batch])
        print(f"短按 {duration:g} 秒", result or "证据不足")
