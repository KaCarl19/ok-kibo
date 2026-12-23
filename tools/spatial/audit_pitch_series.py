"""从本机已有截图复算相对俯仰与往返误差，不推断绝对零点或离地高度。"""
import argparse
from pathlib import Path

import cv2
import numpy as np

from tools.audit_basic_motion import load, numeric
from tools.spatial.audit_turn_series import timestamp
from tools.spatial.motion_pair import displacement, landmarks, overlap, rotation


def _same_pose(a, b):
    """只筛水平位置和朝向，不从定位推断静止高度或镜头俯仰。"""
    if not isinstance(a.get("region"), str):
        return False
    scale = a.get("m_per_px")
    if not numeric(scale) or scale <= 0 or not numeric(b.get("m_per_px")) or scale != b["m_per_px"]:
        return False
    delta = displacement(a, b, rounded=False)
    return (delta is not None and delta["yaw"] is not None
            and delta["metres"] <= .5 and abs(delta["yaw"]) <= 2)


def moves(rows, folder, start, end, *, stationary=False, bridges=None):
    """定点候选要求两张全屏图各自紧邻一条成功定位，动作后不得复用动作前定位。"""
    anchor = last = None
    fix = None
    held = set()
    dy = 0
    for index, row in enumerate(rows):
        row = row if isinstance(row, dict) else {}
        result, p = row.get("result"), row.get("params", {})
        if not isinstance(result, dict) or not isinstance(p, dict):
            anchor, dy, last, fix = None, 0, None, None
            continue
        t, op = result.get("t"), row.get("op")
        ok = result.get("ok") is True and numeric(t)
        if stationary and ok and t <= end:
            key = p.get("key")
            if op == "release_all" or op == "stop":
                held.clear()
            elif op == "down" and isinstance(key, str):
                held.add(key)
            elif op == "up" and isinstance(key, str):
                held.discard(key)
        if not ok or not start <= t <= end or held:
            anchor, dy, last, fix = None, 0, None, None
            continue
        if last is not None and not 0 <= t-last <= 15:
            anchor, dy = None, 0
        last = t
        before, fix = fix, None
        if op == "state" and stationary:
            if not _same_pose(result, result) or (anchor and not _same_pose(anchor[2], result)):
                anchor, dy = None, 0
                continue
            fix = result
            continue
        if op == "shot" and isinstance(result.get("path"), str):
            if stationary and (before is None or not 0 <= t-before["t"] <= .5
                               or p.get("region") not in (None, [0, 0, 1, 1])):
                anchor, dy = None, 0
                continue
            path = Path(result["path"]).resolve()
            if (path.parent != folder.resolve() or path.suffix.lower() != ".png"
                    or not path.stem.startswith("shot_")):
                anchor, dy = None, 0
                continue
            if anchor and dy and 0 < t-anchor[0] <= 18 and anchor[1] != path:
                yield anchor[1], path, dy
            elif (stationary and bridges is not None and anchor and not dy and index-anchor[3] == 2
                  and 0 < t-anchor[0] <= 2 and anchor[1] != path):
                # 上一次动作结束后又做了一次「定位、截图」，仅允许这一对连续采样。
                # 只是候选，仍须用背景地标检查两张中间图是否真的对齐。
                bridges.add((anchor[1], path))
            anchor, dy = (t, path, before, index), 0
        elif (op == "mouse" and not p.get("dx") and numeric(p.get("dy"))
              and p["dy"] and dy*p["dy"] >= 0):
            dy += p["dy"]
        elif op not in ("wait", "ocr", "state"):
            anchor, dy = None, 0


def evaluate(pairs, *, bridges=None):
    cache = {}
    def read(path):
        if path not in cache:
            buf = np.fromfile(path, np.uint8) if path.is_file() else None
            im = cv2.imdecode(buf, 1) if buf is not None and buf.size else None
            cache[path] = landmarks(im) if im is not None and im.shape[1]*9 == im.shape[0]*16 else None
        return cache[path]

    def fit(a, b):
        first, second = read(a), read(b)
        if first is None or second is None:
            return
        matched = overlap(first, second)
        if matched is None:
            return
        x, y = matched
        delta = np.median(y-x, axis=0)
        values = {}
        for fov in (82, 92):
            r = rotation(x, y, 480/np.tan(np.deg2rad(fov/2)))
            if r is None:
                return
            values[fov] = [round(v, 3) for v in r]
        return dict(points=len(x), dx=round(float(delta[0]), 2),
                    dy=round(float(delta[1]), 2), rotations=values)

    previous = None
    for a, b, step in pairs:
        item = dict(command=step, motion=fit(a, b))
        if previous and previous[2] == -step and previous[0] != b:
            shared = previous[1] == a
            if not shared and bridges and (previous[1], a) in bridges:
                middle = fit(previous[1], a)
                shared = (middle is not None and np.hypot(middle["dx"], middle["dy"]) <= 3
                          and all(abs(deg) <= .5 and p90 <= 3
                                  for deg, _, p90 in middle["rotations"].values()))
            if shared and previous[3] and item["motion"]:
                item["round_trip"] = fit(previous[0], b)
        yield item
        previous = a, b, step, item["motion"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--start", type=timestamp, required=True)
    parser.add_argument("--end", type=timestamp, required=True)
    parser.add_argument("--stationary", action="store_true",
                        help="仅看两端截图前 0.5 秒内有定位、水平偏移 ≤0.5 米且朝向变化 ≤2° 的候选")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    bridges = set()
    pairs = moves(load(args.folder/"log.jsonl"), args.folder, args.start, args.end,
                  stationary=args.stationary, bridges=bridges)
    if args.stationary:
        print("定点候选仅核对水平位置和朝向；仍须看画面响应，不能据此判定离地高度。")
    print("视场候选 → 相对旋转度数、留出点误差中位及 P90（折合 960 宽像素）")
    for item in evaluate(pairs, bridges=bridges):
        print(item)
