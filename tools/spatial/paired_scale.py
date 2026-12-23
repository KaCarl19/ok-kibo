"""150 离线配对帧研究。仅输出统计和数值，不生成对照图，不接入控制器。"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
import json
import math
from pathlib import Path
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.spatial.compare_owner_frames import angle, distance, load, nearest, recordings, snapshot
from tools.spatial.owner_height_pairs import closest
from tools.spatial.replay_obstacle_audit import segment
from tools.spatial.open_settle_replay import geometry
from src.kibo import route as r

# KiboRouteTask 的 OWNER_HORIZON、VFOV_HALF_TAN、PITCH_PX_PER_DEG。
LOOK = {"fls": 104, "xysg": 212}
FOCAL = 180 / .488
SEGMENTS = ("fls1", "fls2", "fls3", "fls4", "fls5", "xysg1", "xysg2", "xysg3")
RUNS = ("102032", "123612", "145635")


@dataclass
class Result:
    reason: str
    matches: int = 0
    inliers: int = 0
    error: float | None = None
    zones: int = 0
    spread: float | None = None
    confidence: float = 0.
    s: float | None = None

    @property
    def height(self):
        return 1 / self.s if self.s is not None else None


def ground(pixel, look):
    """反投影至单位高度水平面。复数的实部向右，虚部向前。"""
    pitch = math.radians(look / 14.9)
    x, y = ((pixel - (320., 180.)) / FOCAL).T
    c, d = math.cos(pitch), math.sin(pitch)
    return (x + 1j * (c - d*y)) / (d + c*y)


def project(point, look):
    pitch = math.radians(look / 14.9)
    c, d = math.cos(pitch), math.sin(pitch)
    depth = c*point.imag + d
    return (320+180j) + FOCAL * (point.real + 1j*(c - d*point.imag)) / np.maximum(.01, depth)


def support(p, k, t, left, right, images):
    """在拟合点附近直接验证纹理。两个坐标都须在地面掩码内，禁止跨坐骑采样。"""
    dx, dy = np.meshgrid(np.arange(-12, 13, 2), np.arange(-12, 13, 2))
    u = p[:, 0, None]+1j*p[:, 1, None] + (dx+1j*dy).ravel()
    rays = ground(np.column_stack((u.real.ravel(), u.imag.ravel())), left)
    v = project(k*rays+t, right).reshape(u.shape)
    patches = []
    for grid, image in zip((u, v), images):
        px, py = grid.real, grid.imag
        ok = (((px >= 52) & (px < 248)) | ((px >= 391) & (px < 562))) & (py >= 180) & (py < 309)
        patch = cv2.remap(image, px.astype('f'), py.astype('f'), cv2.INTER_LINEAR).astype(float)
        patches.append((patch, ok))
    valid = patches[0][1] & patches[1][1]
    vectors = []
    for patch, _ in patches:
        avg = (valid*patch).sum(axis=1)/np.maximum(1, valid.sum(axis=1))
        centered = valid*(patch-avg[:, None])
        vectors.append(centered/np.maximum(40, np.linalg.norm(centered, axis=1, keepdims=True)))
    return (valid.sum(axis=1) >= 84) & ((vectors[0]*vectors[1]).sum(axis=1) >= .55)


def fit(a, b, left, right, yaw, images=None):
    """在地面拟合，按双向像素误差取共识。平移吸收两机位差，s = 主人高 / 回放高。"""
    result = Result("不足", len(a))
    if len(a) < 6:
        return result
    u, v = ground(a, left), ground(b, right)
    x, y = a @ [1, 1j], b @ [1, 1j]
    i, j = np.triu_indices(len(u), 1)
    good = (abs(x[i]-x[j]) > 20) & (abs(y[i]-y[j]) > 20)
    i, j = i[good], j[good]
    scale = (v[j]-v[i]) / (u[j]-u[i])
    keep = ((abs(scale) > .25) & (abs(scale) < 4) &
            (abs((np.angle(scale, deg=True)-yaw+180) % 360-180) <= 16))
    if not keep.any():
        result.reason = "方向或跨度"
        return result
    select = np.flatnonzero(keep)
    if len(select) > 512:
        select = np.random.default_rng(150).choice(select, 512, replace=False)
    k = scale[select, None]
    t = v[i[select], None] - k*u[i[select], None]

    def residual(k, t):
        return np.maximum(abs(project(k*u+t, right)-y), abs(project((v-t)/k, left)-x))

    err = residual(k, t)
    best = np.maximum(0, 1-(err/5)**2).sum(axis=1).argmax()
    k, t = k[best, 0], t[best, 0]
    for threshold in (5, 4):
        mask = residual(k, t) <= threshold
        if mask.sum() < 4:
            break
        w = u[mask] - u[mask].mean()
        k = np.vdot(w, v[mask]) / np.vdot(w, w).real
        if not .25 < abs(k) < 4:
            return result
        t = (v[mask]-k*u[mask]).mean()
    err = residual(k, t)
    mask = err <= 4
    result.inliers = n = int(mask.sum())
    result.reason = "共识"
    if n < 5 or n < .06 * len(a) or angle(np.angle(k, deg=True), yaw) > 16:
        return result
    result.error = float(np.median(err[mask]))
    result.reason = "分区"
    # 两帧都需有二维支撑。各区可共享跨区弦，不能当成独立样本。
    p, q = a[mask], b[mask]
    if min(cv2.contourArea(cv2.convexHull(z.astype(np.float32))) for z in (p, q)) < 650:
        return result
    zones = (p[:, 0] // 96) + 10*(p[:, 1] // 64)
    verified = support(p, k, t, left, right, images) if images is not None else np.ones(n, bool)
    if verified.sum() < max(3, .35*n) or len(np.unique(zones[verified])) < 2:
        result.reason = "纹理复核"
        return result
    ratios = []
    for zone in np.unique(zones):
        idx = np.flatnonzero(zones == zone)
        if not verified[idx].any():
            continue
        # 各区以区内验证点为起点，跨区长弦减轻近地平线量化误差。
        ii, jj = np.meshgrid(idx[verified[idx]], np.flatnonzero(zones != zone))
        valid = (abs(x[mask][ii]-x[mask][jj]) > 28) & (abs(y[mask][ii]-y[mask][jj]) > 28)
        if valid.any():
            ii, jj = ii[valid], jj[valid]
            ratios.append(np.median(abs((v[mask][ii]-v[mask][jj])/(u[mask][ii]-u[mask][jj]))))
    result.zones = len(ratios)
    if len(ratios) < 2:
        return result
    result.spread = float(max(abs(np.log(np.array(ratios)/abs(k)))))
    result.reason = "残差或姿态"
    penalty = abs(left-right)/120 + result.spread + result.error/8
    score = (.4*min(1, n/10) + .20*min(1, n/len(a)*5) + .20*verified.mean()
             + .20*min(1, len(ratios)/3))
    result.confidence = float(score * math.exp(-penalty))
    if result.spread <= .22 and result.error <= 2.6 and result.confidence >= .45:
        result.reason, result.s = "可判", float(abs(k))
    return result


def features(image, *, screen=True):
    # 只对下半部两个独立裁剪提特征，避免大尺度描述子触及中央坐骑、边缘 HUD。
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    sift = cv2.SIFT_create(contrastThreshold=.012)
    points, desc = [], []
    reasons = []
    for x1, x2 in ((52, 249), (391, 563)):
        patch = gray[180:310, x1:x2]
        hue, sat, _ = cv2.split(hsv[180:310, x1:x2])
        blue = (hue >= 82) & (hue <= 125) & (sat > 65)
        green = (hue >= 32) & (hue <= 81) & (sat > 85)
        detail = cv2.absdiff(patch, cv2.GaussianBlur(patch, (0, 0), 2))
        if blue.mean() > .70 and (detail > 8).mean() < .13:
            reasons.append("疑水")
        if green.mean() > .60 and (detail > 8).mean() > .30:
            reasons.append("疑树")
        if patch.std() < 5 or detail.mean() < 1.2:
            continue
        keys, descriptors = sift.detectAndCompute(cv2.createCLAHE(2., (4, 3)).apply(patch), None)
        for key, vector in zip(keys, descriptors if keys else ()):
            points.append((key.pt[0]+x1, key.pt[1]+180))
            desc.append(vector)
    if screen and reasons:
        return reasons[0]
    if len(points) < 8:
        return "弱纹理"
    d = np.array(desc, np.float32)
    return np.array(points), np.sqrt(d / np.maximum(1, d.sum(axis=1, keepdims=True))), gray


def estimate(owner, replay, left, right, yaw):
    if left is None or right is None or not (0 < left <= 400 and 0 < right <= 400):
        return Result("俯仰缺失")
    for f in (owner, replay):
        if isinstance(f, str):
            return Result(f)
    p, d, first = owner
    q, e, second = replay
    matcher = cv2.BFMatcher()
    back = {m.queryIdx: m.trainIdx for m in matcher.match(e, d)}
    matches = [m for m, n in matcher.knnMatch(d, e, k=2)
               if m.distance < .92*n.distance and back.get(m.trainIdx) == m.queryIdx]
    used, seen, pairs = set(), set(), []
    for m in sorted(matches, key=lambda m: m.distance):
        a, b = p[m.queryIdx], q[m.trainIdx]
        i, j = tuple(a//4), tuple(b//4)
        if i not in used and j not in seen:
            used.add(i)
            seen.add(j)
            pairs.append((a, b))
    if not pairs:
        return Result("不足")
    return fit(*map(np.array, zip(*pairs)), left, right, yaw, (first, second))


@lru_cache(32)
def read_features(path):
    image = load(dict(path=path))
    return "缺图" if image is None else features(image)


def evaluate(pair):
    replay, owner = pair
    if not replay["mounted"] or not owner["flags"]["mounted"] or owner["flags"]["landed"]:
        return Result("非骑乘")
    if replay["heading"] is None or owner["heading"] is None:
        return Result("缺方向")
    return estimate(read_features(owner["path"]), read_features(replay["path"]),
                    LOOK[owner["region"]], replay["pitch"], replay["heading"]-owner["heading"])


def control(pair):
    """仅诊断。去掉颜色筛查，并以同区远处朝向相近的另一张主人帧做负对照。"""
    row, owner = pair
    if row["pitch"] is None or not row["mounted"] or not owner["flags"]["mounted"] or owner["flags"]["landed"]:
        return 0, 0, 0
    other = next((o for o in owner["seq"] if o["heading"] is not None
                  and distance(o, row) > 300 and angle(o["heading"], row["heading"]) <= 30
                  and o["path"].is_file()), None)

    def raw(p):
        image = load(p)
        return features(image, screen=False) if image is not None else "缺图"

    second = raw(row)

    def accepted(o):
        z = estimate(raw(o), second, LOOK[row["region"]], row["pitch"], row["heading"]-o["heading"])
        return int(z.s is not None)

    return accepted(owner), int(other is not None), accepted(other) if other else 0


def route_bin(seg, row, scale):
    path, cum, _ = geometry(seg)
    s, d, _ = r._project(path, cum, (row["x"], row["y"]))
    total = math.ceil(cum[-1]*scale)
    return min(total-1, int(s*scale)) if d*scale <= 8 else None


def coverage(bins, total, radius=0):
    return len({j for i in bins if i is not None
                for j in range(max(0, i-radius), min(total, i+radius+1))})


def frames(run):
    rows = snapshot(run/"log.jsonl")
    poses = [s for s in rows if "owner_pitch_px" in s]
    pitch = closest(poses) if poses else None
    result = []
    for s in rows:
        if not s.get("located") or s.get("frame") is None:
            continue
        pose = pitch(s["t"]) if pitch else None
        look = (pose["owner_pitch_px"] if pose and pose["region"] == s["region"]
                and abs(pose["t"]-s["t"]) <= .5 else None)
        path = run/"frames"/f'{s["frame"]:06d}.jpg'
        if path.is_file():
            result.append(dict(s, path=path, pitch=look, key=segment(s["seg"])))
    return result


def frame_pairs(rows, owners):
    # 等价于 compare_owner_frames.nearest，先以外接方框缩小遍历范围。
    positions = {reg: np.array([(o["x"], o["y"]) for o in seq]) for reg, seq in owners.items()}
    for row in rows:
        reg = row["region"]
        seq = owners[reg]
        offset = positions[reg] - (row["x"], row["y"])
        nearby = np.flatnonzero(np.max(abs(offset), axis=1) <= 15/seq[0]["scale"] + 1e-8)
        match = nearest(row, (seq[i] for i in nearby))
        if match:
            yield row, match[2]


def percentile(values):
    return "/".join(f"{v:.3f}" for v in np.percentile(values, (25, 50, 75))) if values else "—"


def report(pairs, results, owners):
    totals = np.zeros(6, int)
    print("段 米格 配对 可判 原始配对米格 可判米格 可判±5米格 直接率 邻域率 s四分位 高度比四分位")
    for key in SEGMENTS:
        scale = owners[key[:-1]][0]["scale"]
        total = math.ceil(geometry(key)[1][-1]*scale)
        group = [(route_bin(key, row, scale), z) for (row, _), z in zip(pairs, results, strict=True)
                 if row["key"] == key]
        valid = [i for i, z in group if z.s]
        stats = [total, len(group), len(valid), coverage([i for i, z in group], total),
                 coverage(valid, total), coverage(valid, total, 5)]
        totals += stats
        print(key, *stats, f"{stats[4]/total:.2%}", f"{stats[5]/total:.2%}",
              percentile([z.s for _, z in group if z.s]),
              percentile([z.height for _, z in group if z.s]))
    print("全程", *totals, f"{totals[4]/totals[0]:.2%}", f"{totals[5]/totals[0]:.2%}",
          percentile([z.s for z in results if z.s]),
          percentile([z.height for z in results if z.s]))
    print(Counter(z.reason for z in results))


GRADE = {"replay_too_low_near_contact": -2, "replay_lower": -1, "similar": 0,
         "replay_somewhat_higher": 1, "replay_much_higher": 2, "cannot_judge": None}


def direction(ratio):
    if ratio is None:
        return None
    return 1 if ratio > 1.15 else -1 if ratio < 1/1.15 else 0


def spearman(x, y):
    def ranks(values):
        _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
        return (np.cumsum(counts) - .5*counts)[inverse]
    if len(set(x)) < 2 or len(set(y)) < 2:
        return None
    return float(np.corrcoef(ranks(x), ranks(y))[0, 1])


def compare(values):
    """低、近、高三行，模型低、近、高、拒判四列。等级相关保留五级人工顺序。"""
    matrix = np.zeros((3, 4), int)
    x, y = [], []
    for grade, result in values:
        if grade is None:
            continue
        prediction = direction(result.height)
        matrix[int(np.sign(grade))+1, 3 if prediction is None else prediction+1] += 1
        if prediction is not None:
            x.append(grade)
            y.append(result.height)
    print(matrix.tolist(), "一致/可比", matrix.trace(), len(x), "等级相关", spearman(x, y))
    return matrix


def human(judge, pairs, results, details):
    summary = json.loads((ROOT/judge["compare_dir"]/"summary.json").read_bytes())
    index = {(s["sheet"], s["row"]): s for s in summary["pairs"]}
    estimated = {(row["key"], row["frame"], o["path"].parent.name, o["frame"]): z
                 for (row, o), z in zip(pairs, results, strict=True)}
    if (judge["run"] != summary["run"] or len(index) != len(summary["pairs"])
            or len(index) != len(judge["rows"]) or len(estimated) != len(pairs)):
        raise ValueError("人工表或帧对不唯一")
    values = []
    if details:
        print("行 段 人工等级 状态 匹配 内点 残差 分区 离散 置信度 s 高度比 方向")
    for i, row in enumerate(judge["rows"], 1):
        s = index.pop((row["sheet"], row["row"]))
        o = s["owner"]
        key = segment(s["segment"])
        z = estimated[key, s["replay"]["frame"], o["folder"], o["frame"]]
        grade = GRADE[row["verdict"]]
        values.append((grade, z))
        if details:
            print(i, key, grade, z.reason, z.matches, z.inliers, z.error, z.zones, z.spread,
                  z.confidence, z.s, z.height, direction(z.height))
    print("人工", len(values), "无法判定", sum(g is None for g, _ in values))
    compare(values)


def absolute(table, rows, owners, pool, details):
    # 148 存视觉观测时刻和主人帧号，未存该时刻回放原图。使用同段最近存图，并另列时差。
    index = {(region, o["frame"]): o for region, seq in owners.items() for o in seq}
    if len(index) != sum(map(len, owners.values())):
        raise ValueError("主人帧号重复")
    lookup = {key: closest([s for s in rows if s["key"] == key]) for key in SEGMENTS}
    pairs = [(lookup[p["segment"]](p["t"]), index[p["segment"][:-1], p["owner_frame"]])
             for p in table]
    values, strict = [], []
    if details:
        print("行 段 时差秒 严格对齐 状态 s 高度比 方向 148方向")
    for i, (p, (row, o), z) in enumerate(zip(table, pairs, pool.map(evaluate, pairs), strict=True), 1):
        dt = abs(p["t"]-row["t"])
        if dt > 1:
            z = Result("时间差")
        near = (dt <= .35 and distance(o, row) <= 15 and row["heading"] is not None
                and angle(o["heading"], row["heading"]) <= 30)
        ratio = p["replay"]/p["owner"]
        values.append((direction(ratio), z, p["delta"], ratio))
        if near:
            strict.append(values[-1])
        if details:
            print(i, p["segment"], round(dt, 3), int(near), z.reason, z.s, z.height,
                  direction(z.height), direction(ratio))
    for group in (values, strict):
        comparable = [(d, h, z.height) for _, z, d, h in group if z.s]
        print("148", len(group), "拒因", Counter(z.reason for _, z, _, _ in group))
        compare([(label, z) for label, z, _, _ in group])
        if comparable:
            delta, ratio, height = zip(*comparable)
            print("差米/比值相关", spearman(delta, height), spearman(ratio, height),
                  "正负同向", sum(np.sign(d) == np.sign(h-1) for d, _, h in comparable))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    parser.add_argument("owner", type=Path)
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--details", action="store_true", help="逐行显示两表数值，行号从 1 起")
    parser.add_argument("--checks-only", action="store_true", help="只复核人工表和 148 对照表")
    parser.add_argument("--control", action="store_true", help="另做基线去色筛与远处错配诊断")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    owners = recordings(args.owner, set(LOOK))
    for reg in LOOK:
        if not owners[reg] or len(owners[reg][0]["seq"]) != len(owners[reg]):
            parser.error("每区需要一份完整原始录制")
    judge = json.loads((ROOT/"ai/judge_baseline_1215.json").read_bytes())
    path = ROOT/"user_data/spatial/owner_compare/20261215_164450_569154"
    if (judge["run"] != "20261215_"+RUNS[0] or
            json.loads((path/"summary.json").read_bytes())["run"] != "20261215_"+RUNS[-1]):
        parser.error("对照趟次不匹配")
    table = json.loads((path/"height_pairs.json").read_bytes())
    with ThreadPoolExecutor(args.workers) as pool:
        for run in RUNS:
            rows = frames(args.runs / ("20261215_"+run))
            if run == RUNS[-1]:
                absolute(table, rows, owners, pool, args.details)
            if args.checks_only and run != RUNS[0]:
                continue
            pairs = list(frame_pairs(rows, owners))
            if args.checks_only:
                summary = json.loads((ROOT/judge["compare_dir"]/"summary.json").read_bytes())
                subset = {s["replay"]["frame"] for s in summary["pairs"]}
                pairs = [(row, o) for row, o in pairs if row["frame"] in subset]
            print(run, len(rows), len(pairs), flush=True)
            results = list(pool.map(evaluate, pairs))
            if not args.checks_only:
                report(pairs, results, owners)
            if run == RUNS[0]:
                human(judge, pairs, results, args.details)
                if args.control:
                    controls = list(pool.map(control, pairs))
                    expanded = 0
                    for key in SEGMENTS:
                        scale = owners[key[:-1]][0]["scale"]
                        total = math.ceil(geometry(key)[1][-1]*scale)
                        bins = [route_bin(key, row, scale) for (row, _), test in zip(pairs, controls)
                                if row["key"] == key and test[0]]
                        expanded += coverage(bins, total, 5)
                    print("诊断 去色筛可判/远处对照数/误收/±5米格", *np.sum(controls, axis=0), expanded)


if __name__ == "__main__":
    main()
