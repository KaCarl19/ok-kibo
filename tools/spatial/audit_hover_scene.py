"""只读筛选定点升降的候选背景。不能判断玩家接管、场景安全、悬停或真实高度。"""
from itertools import combinations

import cv2
import numpy as np

from tools.audit_basic_motion import numeric
from tools.spatial.audit_pitch_series import _same_pose
from tools.spatial.motion_pair import landmarks, overlap


def _side(gray, left):
    # 躲开小地图、角色、边缘快捷键、顶部与底部状态栏。
    return gray[176:392, left:left + 216]


def _coverage(points, left):
    cells = {(int(x-left)//72, int(y-176)//72) for x, y in points
             if left <= x < left+216 and 176 <= y < 392}
    return len(cells) >= 4 and len({x for x, _ in cells}) >= 2 and len({y for _, y in cells}) >= 2


def preflight(samples):
    """三组相邻的 (state 返回值, shot 完成时间, 灰度画面)，只返回背景质量摘要。"""
    if len(samples) != 3:
        return "需要三帧"
    previous = None
    frames = []
    for state, end, image in samples:
        start = state.get("t") if isinstance(state, dict) else None
        if (not numeric(start) or not numeric(end) or not 0 < end-start <= 1
                or (previous is not None and not 0 < start-previous <= 2)):
            return "定位和画面时间不连续"
        previous = end
        if (not isinstance(image, np.ndarray) or image.ndim != 2 or image.dtype != np.uint8
                or image.shape[1] < 960 or image.shape[0]*16 != image.shape[1]*9
                or image.shape != samples[0][2].shape):
            return "画面规格不一致"
        frames.append(cv2.resize(image, (960, 540), interpolation=cv2.INTER_AREA))

    pairs = list(combinations(range(3), 2))
    sides = (128, 616)
    for i, j in pairs:
        if not _same_pose(samples[i][0], samples[j][0]):
            return "水平定位或朝向不稳定"
        diff = cv2.absdiff(frames[i], frames[j])
        for left in sides:
            # 两边都要有分散的刷新迹象，避免仅时钟、角色或一小块提示变化。
            active = (_side(diff, left) >= 5).reshape(3, 72, 3, 72).sum(axis=(1, 3))
            if np.count_nonzero(active >= 24) < 2:
                return "双侧背景刷新证据不足"

    features = [landmarks(frame) for frame in frames]
    tracks = []
    for i, j in pairs:
        match = overlap(features[i], features[j])
        if match is None:
            return "背景匹配不足"
        p, q = match
        tracks.append({tuple(x): tuple(y) for x, y in zip(p, q) if np.linalg.norm(x-y) <= 2})
    ab, ac, bc = tracks
    # 排除三帧邻域完全不变的覆盖层。真实静态地物也可能被排除，宁可待复测。
    changed = cv2.max(cv2.absdiff(frames[0], frames[1]), cv2.absdiff(frames[1], frames[2]))
    refresh = cv2.boxFilter((changed >= 5).astype(np.uint8), cv2.CV_16U, (21, 21), normalize=False)
    stable = [p for p, q in ab.items() if p in ac and bc.get(q) == ac[p]
              and refresh[int(p[1]), int(p[0])] >= 3]
    if not all(_coverage(stable, left) for left in sides):
        return "双侧稳定地标分布不足"
    return "候选背景，仍需核实现场和动作"
