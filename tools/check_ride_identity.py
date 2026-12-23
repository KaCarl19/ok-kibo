"""使用 ok 做只读坐骑图案核对。仅本机离线使用，无输入、取帧、存档或现场权限。"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path

import cv2
import numpy as np

from src.kibo import mounts
from src.kibo.patrol_mesh.apc_flight import Hold, finite, require


# 与已有 32 像素头像距离约定一致。此处仅做候选筛选，不代表实测误差或概率。
SAME = .027
OTHER = .062
SIDE = 32


def _valid(frame):
    return (isinstance(frame, np.ndarray) and frame.dtype == np.uint8 and frame.ndim == 3
            and frame.shape[2] == 3 and frame.shape[0] >= 300 and frame.shape[1] >= frame.shape[0])


def _icon(image):
    require(isinstance(image, np.ndarray) and image.dtype == np.uint8
            and image.shape == (SIDE, SIDE, 3)
            and cv2.cvtColor(image[6:-6, 6:-6], cv2.COLOR_BGR2GRAY).std() >= 9,
            "图案缺失或中心细节不足")
    return image


class Matcher:
    """独立特征集，避免修改主画面尺寸和缓存。未命中或接口异常不能视为排除了混淆项。"""
    def __init__(self, *, wheel=False, _refine=False):
        from ok.feature.FeatureSet import FeatureSet
        self.features = FeatureSet(False, None, 0, 0)
        self.scale = 8 if _refine else 4 if wheel else 1
        self._finer = None

    def _align(self, icon):
        if self.scale == 1:
            return icon
        smoothed = cv2.GaussianBlur(icon, (0, 0), .95)
        return cv2.resize(smoothed, None, fx=self.scale, fy=self.scale, interpolation=cv2.INTER_LINEAR)

    def distance(self, reference, image):
        unit = self.scale
        edge = 6 * unit
        side = 20 * unit
        template = self._align(_icon(reference))[edge:-edge, edge:-edge]
        search = self._align(_icon(image))
        # 即使对照项得分很低也要求实际返回峰值，不能把匹配器失效当成可靠的负例。
        hits = self.features.find_one_feature(search, None, template=template,
                                              threshold=-1., limit=1, screenshot=False)
        require(hits and len(hits) == 1, "ok 特征匹配未返回峰值")
        hit = hits[0]
        x, y, score = hit.x, hit.y, hit.confidence
        require(type(x) is int and type(y) is int and 0 <= x <= 2 * edge and 0 <= y <= 2 * edge
                and finite(score) and -1 <= score <= 1, "ok 特征坐标或置信度无效")
        window = (4 * unit, 4 * unit)
        diff = cv2.absdiff(template, search[y:y+side, x:x+side]).max(axis=2)
        peak = cv2.blur(diff.astype(np.float32), window).max()
        color = float((diff.mean() + np.percentile(diff, 95) + peak) / 765.)
        distance = max(.27 * (1 - score), color)
        if unit > 1 and distance <= SAME:
            # 用未平滑图复核局部细节。超限只归为模糊，不能借此当成可靠负样本。
            raw = cv2.resize(reference, None, fx=unit, fy=unit)[edge:-edge, edge:-edge]
            sample = cv2.resize(image, None, fx=unit, fy=unit)[y:y+side, x:x+side]
            fine = cv2.absdiff(raw, sample).max(axis=2)
            if (score < .97 or fine.mean() > 12 or np.percentile(fine, 95) > 27
                    or cv2.blur(fine.astype(np.float32), window).max() > 24):
                return (SAME + OTHER) / 2
        return distance

    def same(self, a, b):
        score = max(self.distance(a, b), self.distance(b, a))
        if self.scale == 4 and SAME < score < OTHER:
            # 四分之一图标像素仍可能有量化误差。只复查模糊项，不改变判定阈值。
            if self._finer is None:
                self._finer = Matcher(_refine=True)
            return self._finer.same(a, b)
        return score <= SAME

    def distinct(self, a, b):
        return min(self.distance(a, b), self.distance(b, a)) >= OTHER


def wheel_icons(frame):
    """实测左侧坐骑页。没有明确页签或只有一张头像时无法排除其他格。"""
    require(_valid(frame) and mounts.wheel_tabs(frame), "轮盘不可辨认")
    h, w = frame.shape[:2]
    region = frame[round(.143*h):round(.165*h), round(w/2-.20*h):round(w/2-.05*h)]
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    require(((hsv[..., 2] > 215) & (hsv[..., 1] < 40)).mean() > .6, "未选中坐骑页签")
    slots, icons = mounts.live_slots(frame)
    require(len(icons) >= 2 and slots.keys() == icons.keys(), "轮盘缺少其他头像参照")
    if h != 1080:
        # 格位先在原帧确认。按相同比例重新取样，避免头像半径取整导致的尺寸变化。
        normalized = cv2.resize(frame, (round(w * 1080 / h), 1080), interpolation=cv2.INTER_LINEAR)
        resized, icons = mounts.live_slots(normalized)
        require(slots.keys() == resized.keys() == icons.keys()
                and all(slots[k].ground == resized[k].ground for k in slots), "缩放前后徽章或格位不一致")
    return slots, {d: _icon(np.frombuffer(bytes.fromhex(v), np.uint8).reshape(SIDE, SIDE, 3))
                   for d, v in icons.items()}


def _result(**fields):
    return dict(fields, identified=False, grounded=False, executable=False)


def wheel_report(frame):
    """单帧只报告可区分的图案数量，不保留坐骑、位置、画面或哈希。"""
    _, icons = wheel_icons(frame)
    matcher = Matcher(wheel=True)
    count = sum(matcher.same(icon, icon) and
                all(matcher.distinct(icon, other) for k, other in icons.items() if k != key)
                for key, icon in icons.items())
    return _result(source="轮盘单帧", icons=len(icons), separated=count, ambiguous=len(icons)-count)


@dataclass(frozen=True)
class Source:
    session: int
    hwnd: int
    generation: int
    region: str
    version: str

    def valid(self):
        return (all(type(v) is int and v > 0 for v in (self.session, self.hwnd, self.generation))
                and self.region in ("xysg", "fls") and isinstance(self.version, str) and bool(self.version.strip()))


@dataclass(frozen=True)
class Frame:
    source: Source = field(repr=False)
    stamp: float
    image: np.ndarray = field(repr=False)


def _sequence(frames, source, *, minimum):
    require(isinstance(source, Source) and source.valid() and isinstance(frames, (tuple, list))
            and len(frames) >= 3, "缺少同源连续帧")
    digests = set()
    for i, row in enumerate(frames):
        require(isinstance(row, Frame) and isinstance(row.source, Source) and row.source.valid()
                and row.source == source and finite(row.stamp) and row.stamp > 0 and _valid(row.image)
                and row.image.shape == frames[0].image.shape, "会话、画面或版本不一致")
        require(not i or 0 < row.stamp - frames[i-1].stamp <= .65, "采样倒序或断档")
        digest = sha256(np.ascontiguousarray(row.image)).digest()
        require(digest not in digests, "相同画面不能重复计数")
        digests.add(digest)
    require(frames[-1].stamp - frames[0].stamp >= minimum, "观测间隔过短")


def wheel_review(frames, source, direction):
    """与首张头像双向核对，防止逐帧漂移或中途换格。"""
    _sequence(frames, source, minimum=.15)
    require(direction in mounts.DIRECTIONS, "方向无效")
    matcher = Matcher(wheel=True)
    first = None
    for row in frames:
        slots, icons = wheel_icons(row.image)
        require(direction in icons, "指定格不可见")
        if first is None:
            first, reference = slots, icons[direction]
        require(first == slots, "徽章或格位发生变化")
        target = icons[direction]
        require(matcher.same(reference, target), "指定头像不连续")
        require(all(matcher.distinct(target, icon) and matcher.distinct(reference, icon)
                    for d, icon in icons.items() if d != direction), "存在相似头像")
    return _result(source="轮盘候选", samples=len(frames), consistent=True)


def _sample(row, roi, recognize, mounted):
    from src.kibo.patrol_mesh.apc_observer import pose

    frame = row.image
    require(not mounts.wheel_tabs(frame) and not mounts.live_slots(frame)[1],
            "世界画面残留轮盘或徽章")
    state, hint = pose(frame, recognize)
    require(state is mounted and hint in (("起飞提示", "仅退出骑乘", "升降提示", "下降提示")
                                          if mounted else ("步行提示",)), "世界姿态不明或不符")
    x, y, side = roi
    require(0 <= x <= frame.shape[1] - side and 0 <= y <= frame.shape[0] - side,
            "图案区域越界")
    return _icon(cv2.resize(frame[y:y+side, x:x+side], (SIDE, SIDE), interpolation=cv2.INTER_AREA))


def world_review(frames, source, *, target, foot, other, roi, recognize):
    """诊断一处人工选定的世界内图案。对照样本要来自另一次明确的观测。

    不从轮盘指定世界图案，也不假定任何 HUD 位置能唯一代表个体。脚下高度完全不在本函数估计。
    """
    _sequence(frames, source, minimum=1.)
    require(isinstance(roi, tuple) and len(roi) == 3 and all(type(v) is int for v in roi)
            and 20 <= roi[2] <= frames[0].image.shape[0] * .2, "缺少可复核的世界图案区域")
    controls = (target, foot, other)
    fingerprints = {sha256(np.ascontiguousarray(row.image)).digest() for row in frames}
    for row in controls:
        require(isinstance(row, Frame) and isinstance(row.source, Source) and row.source.valid()
                and row.source.version == source.version and _valid(row.image)
                and row.image.shape == frames[0].image.shape and finite(row.stamp) and row.stamp > 0,
                "参考样本缺失或版本、尺寸不符")
        digest = sha256(np.ascontiguousarray(row.image)).digest()
        require(digest not in fingerprints, "不能使用同一画面自证")
        fingerprints.add(digest)
    reference = _sample(target, roi, recognize, True)
    controls = (_sample(foot, roi, recognize, False), _sample(other, roi, recognize, True))
    matcher = Matcher()
    require(all(matcher.distinct(reference, icon) for icon in controls), "图案在步行或其他坐骑上也出现")
    for row in frames:
        icon = _sample(row, roi, recognize, True)
        require(matcher.same(reference, icon) and all(matcher.distinct(icon, item) for item in controls),
                "世界图案不持续或存在混淆")
    return _result(source="世界图案候选", samples=len(frames), consistent=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path, help="本机轮盘截图，只输出匿名计数")
    args = parser.parse_args()
    try:
        image = cv2.imdecode(np.fromfile(args.wheel, dtype=np.uint8), cv2.IMREAD_COLOR)
        result = wheel_report(image)
    except Hold as exc:
        result = _result(error=str(exc))
    except (OSError, cv2.error, ValueError):
        result = _result(error="本机轮盘画面不可用")
    print(json.dumps(result, ensure_ascii=False))
    return int("error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
