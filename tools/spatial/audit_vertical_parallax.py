"""只读复核定点升降。用纯俯仰动作作对照，不推算离地米数或地形分层。"""
import argparse
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from tools.audit_basic_motion import load
from tools.spatial.audit_pitch_series import moves
from tools.spatial.audit_vertical_series import assess, features, windows


def matches(first, second):
    # overlap 会先删除不符合单平面模型的点，不能拿筛过的点再检验平面假设。
    if first is None or second is None:
        return None
    p, a = first
    q, b = second
    if min(len(p), len(q)) < 48 or a is None or b is None:
        return None

    def good(x, y):
        return {u.queryIdx: u.trainIdx for u, v in cv2.BFMatcher().knnMatch(x, y, k=2)
                if u.distance < .72*v.distance}

    reverse = good(b, a)
    left, right, pairs = set(), set(), []
    for i,j in good(a,b).items():
        if reverse.get(j) != i:
            continue
        x, y = tuple(p[i].round()), tuple(q[j].round())
        if x not in left and y not in right:
            left.add(x)
            right.add(y)
            pairs.append((i,j))
    if not pairs:
        return None
    i,j = np.asarray(pairs).T
    return p[i], q[j]


def screen(p, q):
    """同一光心转镜或同一平面均可由单应解释。两次交换空间留出集，排查残差。"""
    if (p.shape != q.shape or p.ndim != 2 or p.shape[1] != 2 or len(p) < 48
            or not np.isfinite(p).all() or not np.isfinite(q).all()):
        return "地标不足"
    if not np.any(q-p):
        return "画面冻结"
    # 按空间格而非特征序号切分，避免同一纹理同时出现在拟合和校验中。
    grid = np.floor(p/48).astype(int)
    folds = grid.sum(axis=1) % 2
    votes = []
    for fold in (0,1):
        test = folds == fold
        if min(test.sum(), (~test).sum()) < 20:
            return "分布不足"
        for x in (p[test], p[~test], q[test], q[~test]):
            if (min((x[:,0] < 360).sum(), (x[:,0] > 600).sum()) < 5
                    or np.ptp(x[:,1]) < 100):
                return "分布不足"
        h, mask = cv2.findHomography(p[~test], q[~test], cv2.RANSAC, 2.)
        if h is None or mask is None or mask.mean() < .45:
            return "拟合不稳"
        den = p[test] @ h[2,:2] + h[2,2]
        if np.min(abs(den)) < 1e-6 or np.min(den)*np.max(den) <= 0:
            return "拟合不稳"
        delta = q[test] - (p[test] @ h[:2,:2].T + h[:2,2])/den[:,None]
        if not np.isfinite(delta).all():
            return "拟合不稳"
        err = np.linalg.norm(delta, axis=1)
        if np.median(err) <= 1.5 and np.mean(err <= 3) >= .85:
            votes.append(0)
            continue
        # 两侧都要有多个格子的同向竖直残差。单棵树或单侧遮挡不够。
        directions = []
        for sign in (-1,1):
            vertical = (sign*delta[:,1] >= 3) & (abs(delta[:,0]) <= 2)
            if vertical.mean() < .15:
                continue
            if all(len(set(map(tuple,grid[test][vertical & side]))) >= 3
                   for side in (p[test,0] < 360, p[test,0] > 600)):
                directions.append(sign)
        if len(directions) != 1:
            return "残差不确定"
        votes.append(directions[0])
    if votes[0] != votes[1]:
        return "交叉检验不一致"
    return "单平面或转镜可解释" if not votes[0] else "双侧视差候选"


def pitch_profile(p, q):
    """960×540 地标。返回每种假设视场下左、右两侧的下区减上区角移差。

    固定光心绕水平轴转动时 atan((y-cy)/f) 只增加同一个角。
    差值乘焦距以中心像素表示。动态物体、斜面和相机跟随也能产生差值。
    """
    if (p.shape != q.shape or p.ndim != 2 or p.shape[1] != 2 or len(p) < 48
            or not np.isfinite(p).all() or not np.isfinite(q).all() or np.array_equal(p, q)):
        return None
    d = q - p
    good = (abs(d[:, 0]) < 2) & (abs(d[:, 1] - np.median(d[:, 1])) < 4)
    if good.sum() < max(48, len(p) * .5):
        return None
    p, q = p[good], q[good]
    result = {}
    for fov in (82, 92, 102):
        f = 480 / np.tan(np.radians(fov / 2))
        shift = f * (np.arctan((q[:, 1]-270)/f) - np.arctan((p[:, 1]-270)/f))
        sides = []
        for side in (p[:, 0] < 360, p[:, 0] > 600):
            lower = side & (p[:, 1] > 305)
            upper = side & (p[:, 1] < 235)
            for mask in (lower, upper):
                cells = np.floor(p[mask] / 48).astype(int)
                if mask.sum() < 8 or len(np.unique(cells, axis=0)) < 3:
                    return None
            sides.append(float(np.median(shift[lower]) - np.median(shift[upper])))
        result[fov] = tuple(sides)
    return result


def profile_ranges(folder):
    """仅汇总区间。短按需前后静止对照、两后帧和双侧证据，缺失保留计数。"""
    rows = list(load(folder / "log.jsonl"))
    groups = {"俯仰": [], "升": [], "降": []}

    def measure(a, b):
        points = matches(features(a), features(b))
        return pitch_profile(*points) if points is not None else None

    for a, b, _ in moves(rows, folder, 0, float("inf"), stationary=True):
        groups["俯仰"].append([measure(a, b)])
    for key, _, files in windows(rows, folder):
        a, b, c, d = files
        stable = (assess(key, files) == "双帧方向相符"
                  and all(pair(*ab) == "单平面或转镜可解释" for ab in ((a, b), (c, d))))
        groups["升" if key == "space" else "降"].append(
            [measure(b, c), measure(b, d)] if stable else [None])
    for label, series in groups.items():
        complete = [item for item in series if all(item)]
        bounds = [value for item in complete for frame in item
                  for sides in frame.values() for value in sides]
        yield label, len(complete), len(series), (min(bounds), max(bounds)) if bounds else None


def pair(a, b):
    points = matches(features(a), features(b))
    return screen(*points) if points is not None else "地标不足"


def classify(files, check=pair):
    a,b,c,d = files
    if not all(check(*x) == "单平面或转镜可解释" for x in ((a,b),(c,d))):
        return "静止对照不稳"
    results = [check(b,c), check(b,d)]
    return results[0] if results[0] == results[1] else "后帧不一致"


def audit(folder):
    rows = list(load(folder/"log.jsonl"))
    result = Counter()
    for key, _, files in windows(rows, folder):
        status = assess(key, files)
        if status == "双帧方向相符":
            status = classify(files)
        result["升" if key == "space" else "降",status] += 1
    for a,b,_ in moves(rows, folder, 0, float("inf"), stationary=True):
        result["俯仰指令对照",pair(a,b)] += 1
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--profile", action="store_true", help="另列上下地标角移差，用于对照纯俯仰")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    for (action,status),n in audit(args.folder).items():
        print(action, status, n)
    if args.profile:
        for label, used, total, bounds in profile_ranges(args.folder):
            span = "证据不足" if not bounds else f"{bounds[0]:+.3f} 至 {bounds[1]:+.3f} 像素"
            print(label, "上下角移差（960 宽）", span, f"可算 {used}/{total}")
    print("像素阈值仅用于筛查。视差可能来自相机跟随或动态背景，不能证明角色垂直位移。")
