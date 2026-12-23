"""离线筛选水平运动片段。复用原基准光流阈值，候选不等同于真实转向。"""
import argparse
import json
from pathlib import Path


def select(rates, fps=15, seconds=4, limit=8, sparse=False):
    """默认连续三帧同向；稀疏模式允许一秒内同向三次，跨段留两秒。"""
    size = fps * seconds
    if size < 5 or fps < 1 or limit < 1:
        raise ValueError("窗口参数无效")
    candidates = []
    for start in range(0, len(rates) - size + 1, fps):
        seq = rates[start+1:start+size-1]
        longest = streak = last = count = 0
        for v in seq:
            sign = int(v > 2) - int(v < -2)
            count += bool(sign)
            streak = (streak + 1 if sign == last else 1) if sign else 0
            last = sign
            longest = max(longest, streak)
        peak = longest
        if sparse and count >= 3:
            peak = max(sum(sign*v > 2 for v in seq[j:j+fps])
                       for j in range(len(seq)) for sign in (-1, 1))
        if peak >= 3:
            candidates.append((count, longest, start))
    chosen = []
    for count, streak, start in sorted(candidates, reverse=True):
        if all(abs(start - i) >= size + 2*fps for i in chosen):
            chosen.append(start)
            if len(chosen) == limit:
                break
    return [(i//fps, seconds) for i in sorted(chosen)]


def scan(bv, reuse=False, sparse=False):
    import cv2
    import numpy as np
    cache = bv.OUT.parent / "turn_candidates" / "flow.json"
    if reuse:
        data = json.loads(cache.read_text(encoding="utf8"))
        if cache.stat().st_mtime < bv.SRC.stat().st_mtime or data["end_ms"] < (data["reported"]/30-1)*1000:
            raise ValueError("缓存过期或不完整")
        return select(data["rates"], sparse=sparse)
    cap = cv2.VideoCapture(str(bv.SRC))
    rates = [0.]
    x, y, w, h = bv.CROP
    previous = []
    try:
        if not cap.isOpened() or cap.get(cv2.CAP_PROP_FPS) != 30 or bv.STEP != 2:
            raise ValueError("视频不可用或采样率变化")
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        i = -1
        while cap.grab():
            i += 1
            if i % bv.STEP:
                continue
            ok, frame = cap.retrieve()
            if not ok or frame.shape[:2] != (1080, 1920):
                raise ValueError("帧尺寸变化或解码失败")
            crop = np.ascontiguousarray(frame[y:y+h, x:x+w])
            if len(previous) == 2:
                rates.append(float(bv.turn_rate(previous.pop(0), crop))/2)
            previous.append(crop)
            if i % 3000 == 0:
                print("decoded", i, flush=True)
            end_ms = cap.get(cv2.CAP_PROP_POS_MSEC)
        if len(previous) < 2:
            raise ValueError("无有效帧")
        print("reported, decoded, last_seconds", total, i+1, end_ms/1000)
        cache.write_text(
            json.dumps(dict(reported=total, decoded=i+1, end_ms=end_ms, rates=rates+[0.])), encoding="utf8")
        if end_ms < (total / 30 - 1) * 1000:
            raise ValueError("未解码到片尾，请检查视频时间轴")
    finally:
        cap.release()
    rates.append(0.)
    return select(rates, sparse=sparse)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="+")
    parser.add_argument("--reuse", action="store_true")
    parser.add_argument("--sparse", action="store_true")
    args = parser.parse_args()
    import bench_video as bv
    out = Path(bv.OUT).parent / "turn_candidates"
    out.mkdir(exist_ok=True)
    manifest = out / "clips.json"
    if not args.models:
        clips = scan(bv, args.reuse, args.sparse)
        if not clips:
            raise ValueError("没有满足条件的片段")
        counts = []
        for start, length in clips:
            frames = bv.frames(start, length)
            if len(frames) != length*15:
                raise ValueError("复核片段不完整")
            counts.append(sum(abs(bv.turn_rate(a, b))/2 > 2 for a, b in zip(frames, frames[2:])))
        manifest.write_text(json.dumps(dict(clips=clips, counts=counts, sparse=args.sparse)), encoding="utf8")
        print("clips, moving, eligible", len(clips), sum(counts), sum(n*15-2 for _, n in clips))
        return
    data = json.loads(manifest.read_text(encoding="utf8"))
    bv.CLIPS, bv.OUT = data["clips"], out
    for name in args.models:
        bv.run(name)
        result = json.loads((out / f"{name}_video.json").read_text(encoding="utf8"))
        if [c["turning_frames"] for c in result["clips"]] != data["counts"]:
            raise ValueError("转向计数与筛选清单不符")


if __name__ == "__main__":
    main()
