"""只读复核短按升降前后各两次定位和地标变化。像素变化不代表离地高度。"""
import argparse
from collections import Counter, deque
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from tools.audit_basic_motion import load, numeric
from tools.spatial.audit_pitch_series import _same_pose
from tools.spatial.motion_pair import landmarks, overlap


def windows(rows, folder):
    """只接受两组定位/截图、一次短按、两组定位/截图，不跨失败、乱序或混合输入。"""
    root = folder.resolve()
    held = set()
    recent = deque(maxlen=9)
    pattern = ("state", "shot") * 2 + ("key",) + ("state", "shot") * 2
    for row in rows:
        if not isinstance(row, dict):
            recent.clear()
            continue
        op, p, r = row.get("op"), row.get("params", {}), row.get("result")
        if (not isinstance(p, dict) or not isinstance(r, dict)
                or r.get("ok") is not True or not numeric(r.get("t"))):
            recent.clear()
            continue
        key = p.get("key")
        if op in ("release_all", "stop"):
            held.clear()
        elif op == "down" and isinstance(key, str):
            held.add(key)
        elif op == "up" and isinstance(key, str):
            held.discard(key)
        if held or op not in pattern:
            recent.clear()
            continue
        if recent and not 0 < r["t"] - recent[-1][2]["t"] <= 2:
            recent.clear()
        recent.append((op, p, r))
        if tuple(item[0] for item in recent) != pattern:
            continue
        cmd = recent[4][1]
        if (cmd.get("key") not in ("space", "ctrl") or not numeric(cmd.get("duration"))
                or not 0 < cmd["duration"] <= 1):
            continue
        files, fixes = [], []
        for i in (0, 2, 5, 7):
            fix = recent[i][2]
            _, args, shot = recent[i+1]
            # 两次定位可能分别落在起点两侧。限制整个窗口的跨度，不能只比较起点。
            if (not all(_same_pose(other, fix) for other in fixes) or shot["t"]-fix["t"] > .5
                    or args.get("region") not in (None, [0, 0, 1, 1])
                    or not isinstance(shot.get("path"), str)):
                break
            path = Path(shot["path"]).resolve()
            if path.parent != root or not path.match("shot_*.png"):
                break
            files.append(path)
            fixes.append(fix)
        if len(set(files)) == 4:
            yield cmd["key"], cmd["duration"], tuple(files)


@lru_cache(maxsize=12)
def features(path):
    try:
        buf = np.fromfile(path, np.uint8)
        frame = cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf.size else None
    except (OSError, cv2.error):
        return None
    if frame is None or frame.shape[1]*9 != frame.shape[0]*16:
        return None
    return landmarks(frame)


def shift(a, b, reasons=None):
    """以 960 宽画面的背景地标为准。必须有足够的左右两侧匹配，拒绝相同画面。"""
    def reject(reason):
        if reasons is not None:
            reasons[reason] += 1
        return None

    x, y = features(a), features(b)
    if x is None or y is None:
        return reject("图像不可用")
    pair = overlap(x, y)
    if pair is None:
        return reject("地标匹配不足")
    p, q = pair
    delta = q-p
    if not np.isfinite(delta).all() or not np.any(delta):
        return reject("冻结或无效")
    sides = [delta[p[:, 0] < 360], delta[p[:, 0] > 600]]
    if min(map(len, sides)) < 4:
        return reject("单侧地标不足")
    left, right = [np.median(v, axis=0) for v in sides]
    if max(abs(left[0]), abs(right[0])) > 3:
        return reject("水平变化过大")
    # 远近景的视差可能很大。判断稳定取变化较大侧，判方向取变化较小侧。
    if max(abs(left[1]), abs(right[1])) <= 2:
        return float(max((left[1], right[1]), key=abs))
    if left[1]*right[1] <= 0 or min(abs(left[1]), abs(right[1])) <= 2:
        return reject("左右竖向响应不一致")
    return float(min((left[1], right[1]), key=abs))


def assess(key, files, measure=shift):
    """前后各自先检查稳定性，再检查前一帧到两张后帧的响应，不能只挑成功的帧。"""
    a, b, c, d = files
    before, after = measure(a, b), measure(c, d)
    if not all(numeric(v) and abs(v) <= 2 for v in (before, after)):
        return "前后稳定性待核"
    steps = measure(b, c), measure(b, d)
    if not all(numeric(v) for v in steps):
        return "双帧证据不足"
    sign = 1 if key == "space" else -1
    if all(sign*v >= 3 for v in steps):
        return "双帧方向相符"
    return "方向或幅度待核"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    reasons = Counter()
    counts = Counter((key, seconds, assess(key, files, lambda a,b: shift(a,b,reasons)))
                     for key, seconds, files in windows(load(args.folder/"log.jsonl"), args.folder))
    print("下列为水平定点候选的画面响应，不能证明实际升降距离或起降成功。")
    for (key, seconds, status), count in sorted(counts.items()):
        print("升" if key == "space" else "降", seconds, "秒", status, count)
    for reason, count in reasons.most_common():
        print("未采用的图像对", reason, count)
