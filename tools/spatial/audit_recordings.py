"""只读核对录制时间轴。只输出汇总，不导出图像、坐标或按键内容。"""
from bisect import bisect_right
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from tools.spatial.build_testset import RECORD, ROOT, RUNS


def fingerprint(samples, events):
    # 迁移副本的路径和鼠标信息可能不同，按本次评估使用的轨迹与按键去重。
    return sha256(json.dumps([samples, events], sort_keys=True, separators=(",", ":")).encode()).digest()


def timeline(times):
    if any(type(t) not in (float, int) or not isfinite(t) or t < 0 for t in times):
        raise ValueError("时间戳无效")
    if any(a > b for a, b in zip(times, times[1:])):
        raise ValueError("时间回退")
    return [round(t * 1000) for t in times]


def audit(samples, events, available, margin=30, limits=(100, 250, 500), *, on_match=None):
    """毫秒。只取截止时间前的原始定位画面，加载/失定位/跨区使旧帧失效。"""
    if margin <= 0 or any(limit < margin for limit in limits):
        raise ValueError("时间窗口无效")
    ts = timeline([s["t"] for s in samples])
    te = timeline([e[0] for e in events])
    counts = Counter(samples=len(ts), events=len(te))
    files = Counter((s.get("flags") or {}).get("frame") or s.get("frame") for s in samples)
    boundaries = []
    frames = []
    names = []
    region = None
    for t, s in zip(ts, samples):
        if s.get("loading") or not s.get("located") or not s.get("region"):
            boundaries.append(t)
            region = None
            continue
        if region is not None and region != s["region"]:
            boundaries.append(t)
        region = s["region"]
        name = (s.get("flags") or {}).get("frame")
        if not name:
            continue
        if files[name] != 1 or name not in available:
            counts["missing_or_ambiguous"] += 1
            continue
        frames.append(t)
        names.append(name)
    counts["located_images"] = len(frames)
    held = set()
    for t, (_, key, down) in zip(te, events):
        if down not in (0, 1) or bool(down) == (key in held):
            counts["invalid_edge"] += 1
            continue
        if not down:
            held.remove(key)
            continue
        held.add(key)
        counts["press"] += 1
        idx = bisect_right(frames, t-margin)-1
        cut = bisect_right(boundaries, t)-1
        if idx < 0 or (cut >= 0 and frames[idx] <= boundaries[cut]):
            counts["no_prior"] += 1
            continue
        if on_match is not None and t-frames[idx] <= max(limits):
            on_match(key, t, frames[idx], names[idx])
        for limit in limits:
            if t-frames[idx] <= limit:
                counts[f"within_{limit}"] += 1
    counts["unclosed"] = len(held)
    return counts


def recordings():
    groups = defaultdict(list)
    for folder in (RECORD, ROOT/"user_data/recorded_routes", RUNS[1].parent/"recorded_routes"):
        for p in sorted(folder.glob("*.keys.json")):
            track = p.with_name(p.name.removesuffix(".keys.json") + ".track.json")
            if not track.exists():
                print("缺少配套轨迹，跳过一份")
                continue
            keys = json.loads(p.read_text(encoding="utf8"))
            samples = json.loads(track.read_text(encoding="utf8"))["samples"]
            name = Path(keys.get("frames") or "").name
            images = {f.name: f for f in (folder/name).glob("*.jpg") if f.stat().st_size} if name.startswith("frames_") else {}
            timeline([m[0] for m in keys.get("mouse", [])])
            groups[fingerprint(samples, keys["events"])].append((samples, keys, images))
    for copies in groups.values():
        samples, keys, images = max(copies, key=lambda x: len(x[2]))
        yield len(copies), samples, keys, images


def main():
    total = Counter()
    unique = 0
    for copies, samples, keys, images in recordings():
        unique += 1
        result = audit(samples, keys["events"], images)
        result["mouse_changes"] = len(keys.get("mouse", []))
        total.update(result)
        print("copies", copies, dict(result))
    print("unique", unique, dict(total))


if __name__ == "__main__":
    main()
