"""只读复核手飞与回放的静态背景。通过筛选仅代表可尝试重建，不输出高度。"""
import argparse
from collections import Counter
from pathlib import Path
import json
import cv2
import numpy as np
from tools.spatial.compare_owner_frames import angle, distance, recordings


def features(path):
    if not path.is_file():
        return None
    image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None:
        return None
    image = cv2.resize(image, (640, 360), interpolation=cv2.INTER_AREA)
    mask = np.zeros_like(image)
    mask[92:296, 56:238] = mask[92:296, 402:584] = 255
    keys, desc = cv2.SIFT_create(contrastThreshold=.02).detectAndCompute(image, mask)
    if len(keys) < 2:
        return None
    return np.float64([k.pt for k in keys]), desc


def match(a, b):
    pairs = cv2.BFMatcher().knnMatch(a, b, k=2)
    return {p.queryIdx: p.trainIdx for p, q in pairs if p.distance < .75*q.distance}


def screen(x, y):
    """保留四分之一匹配点作样本外几何检查，排除单个平面即可解释的匹配。"""
    if len(x) < 32:
        return "匹配不足"
    order = np.random.default_rng(17).permutation(len(x))
    test, train = order[::4], np.delete(order, np.s_[::4])
    f, mask = cv2.findFundamentalMat(x[train], y[train], cv2.FM_RANSAC, 1.5, .999)
    if f is None or f.shape != (3, 3) or mask.sum() < 18:
        return "几何不足"
    a, b = (np.column_stack((pts[test], np.ones(len(test)))) for pts in (x,y))
    lines, rev = a @ f.T, b @ f
    norm = np.minimum(np.linalg.norm(lines[:,:2], axis=1), np.linalg.norm(rev[:,:2], axis=1))
    keep = np.abs((lines*b).sum(axis=1)) < 2*norm
    if keep.sum() < max(6, len(test)*.65):
        return "留出点不符"
    use = np.r_[train[mask.ravel() != 0], test[keep]]
    for pts in (x[use], y[use]):
        if min((pts[:,0] < 240).sum(), (pts[:,0] > 400).sum()) < 5:
            return "特征集中"
    h, support = cv2.findHomography(x[use], y[use], cv2.RANSAC, 3)
    if h is None or support.mean() >= .85:
        return "平面或转镜可解释"
    return "可进一步重建"


def check(owner, replay):
    a, b = features(owner), features(replay)
    if a is None or b is None:
        return "缺图或特征"
    rev = match(b[1], a[1])
    pairs = [(i,j) for i,j in match(a[1], b[1]).items() if rev.get(j) == i]
    # SIFT 同一点可能有多个主方向，先去重，防止同一特征泄漏到留出集。
    left, right, valid = set(), set(), []
    for i,j in pairs:
        x, y = tuple(a[0][i].round()), tuple(b[0][j].round())
        if x not in left and y not in right:
            left.add(x)
            right.add(y)
            valid.append((a[0][i], b[0][j]))
    if not valid:
        return "匹配不足"
    return screen(*map(np.asarray, zip(*valid)))


def adjacent(sample):
    """只在同一次录制内用连续帧寻找小基线，拒绝跨传送和定位空白。"""
    seq, start = sample["seq"], sample["i"]
    prev = sample
    for other in seq[start+1:start+16]:
        dt = other["t"] - prev["t"]
        if (not 0 < dt <= .35 or other["t"] - sample["t"] > 1.2
                or other["region"] != sample["region"] or distance(prev, other) > 35*dt+1
                or other.get("heading") is None or sample.get("heading") is None
                or angle(sample["heading"], other["heading"]) > 12
                or other["flags"].get("mounted") is not True):
            break
        if 4 <= distance(sample, other) <= 10:
            return other
        prev = other


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="compare_owner_frames 生成的 summary.json")
    parser.add_argument("run", type=Path)
    parser.add_argument("--owner", type=Path, default=Path(__file__).resolve().parents[3]/
                        "ok-kibo-record/user_data/recorded_routes")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    summary = json.loads(args.summary.read_text(encoding="utf-8"))
    if Path(summary["run"]).name != args.run.name:
        parser.error("实跑目录和对照报告不匹配")
    tracks = recordings(args.owner, {p["owner"]["region"] for p in summary["pairs"]})
    samples = {(s["path"].parent.name, s["frame"]): s for seq in tracks.values() for s in seq}
    counts, local = Counter(), Counter()
    for pair in summary["pairs"]:
        a, b = pair["owner"], pair["replay"]
        result = check(args.owner/Path(a["folder"]).name/(Path(a["frame"]).name+".jpg"),
                       args.run/"frames"/f'{b["frame"]:06d}.jpg')
        counts[result] += 1
        sample = samples.get((Path(a["folder"]).name, a["frame"]))
        other = adjacent(sample) if sample else None
        local[check(sample["path"], other["path"]) if other else "无连续片段"] += 1
    print("跨趟", sum(counts.values()), dict(counts))
    print("手飞内部", sum(local.values()), dict(local))
