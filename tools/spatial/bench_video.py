"""连续帧测试（离线）：时间稳定性、摄像机转动时的稳定性、角色/坐骑遮挡对地面拟合的影响、连续推理延迟。
输入：user_data/video/raw108/all.mkv（软件窗口录屏，30 帧/秒），裁出嵌在窗口里的游戏画面（1435×807）。
  .venv-spatial/Scripts/python.exe tools/spatial/bench_video.py [模型名 ...]

指标
- 闪烁 flicker：地面采样区里 |d_t - (d_{t-1}+d_{t+1})/2| 的中位 / 深度中位。二阶差分抵消匀速运动带来的平滑变化，
  剩下的主要是模型逐帧乱跳。相对深度模型先对每帧做中位数归一化（只看形状，不看尺度）。数值越小越稳。
- 按画面整体水平光流把帧分成「转向中」和「直行」两组分别算闪烁：转向时变差多少 = 摄像机旋转稳定性。
- 遮挡：同一帧地面平面拟合，只用地面采样区 vs 把画面中间角色/坐骑区也算进去，内点比例和高度差。
"""
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_depth as bd  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "user_data/video/raw108/all.mkv"
OUT = ROOT / "user_data/spatial/bench"
CROP = (350, 216, 1435, 807)  # x, y, w, h：子会话页里游戏画面的位置（按 f150.png 亮度跳变定）
CLIPS = [(150, 12), (432, 12), (476, 12)]  # (开始秒, 长度秒)：整图跑图直行段、回放起飞转向段、回放巡航段
STEP = 2  # 每 2 帧取 1 帧 → 15 帧/秒
CENTER = (.36, .40, .64, .97)


def frames(start, length):
    cap = cv2.VideoCapture(str(SRC))
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    x, y, w, h = CROP
    out = []
    for i in range(int(length * 30)):
        ok, f = cap.read()
        if not ok:
            break
        if i % STEP == 0:
            out.append(np.ascontiguousarray(f[y:y + h, x:x + w]))
    cap.release()
    return out


def turn_rate(prev, cur):
    """整幅画面中位水平光流（像素/帧），转向时大。"""
    a = cv2.cvtColor(cv2.resize(prev, (320, 180)), cv2.COLOR_BGR2GRAY)
    b = cv2.cvtColor(cv2.resize(cur, (320, 180)), cv2.COLOR_BGR2GRAY)
    flow = cv2.calcOpticalFlowFarneback(a, b, None, .5, 3, 15, 3, 5, 1.2, 0)
    return float(np.median(flow[30:150, :, 0]))


def center_mask(h, w):
    m = np.zeros((h, w), bool)
    x0, y0, x1, y1 = CENTER
    m[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)] = True
    return m


def plane_with(depth, hfov, mask, rng):
    old = bd.ground_mask
    bd.ground_mask = lambda h, w: mask
    try:
        return bd.plane_height(depth, hfov, rng)
    finally:
        bd.ground_mask = old


def run(name, hfov=90.):
    model = bd.MODELS[name]()
    rng = np.random.default_rng(0)
    res = dict(model=name, clips=[])
    all_flick, turn_flick, straight_flick, ms = [], [], [], []
    occl = []
    for start, length in CLIPS:
        fs = frames(start, length)
        if hasattr(model, "reset"):
            model.reset()
        depths, kinds = [], None
        for i, f in enumerate(fs):
            torch.cuda.synchronize()
            t = time.perf_counter()
            if isinstance(model, bd.VDA):
                d, kind, info = model(f, fresh=(i == 0))  # 流式：同一段连续喂
            else:
                d, kind, info = model(f)
            torch.cuda.synchronize()
            if i >= 3:
                ms.append((time.perf_counter() - t) * 1000)
            d = np.asarray(d, np.float32)
            kinds = kind
            depths.append(d)
            if i % 10 == 0 and kind in ("metric", "depth"):
                h, w = d.shape
                g = bd.ground_mask(h, w)
                hf = info.get("hfov", hfov)
                a = plane_with(d, hf, g, rng)
                b = plane_with(d, hf, g | center_mask(h, w), rng)
                if a[0] and b[0]:
                    occl.append(dict(h_ground=a[0], h_with_center=b[0], inl_ground=a[1], inl_with_center=b[1]))
        h, w = depths[0].shape
        g = bd.ground_mask(h, w)
        norm = [d / max(1e-6, float(np.median(d[g]))) for d in depths]
        flick, turns = [], []
        for i in range(1, len(norm) - 1):
            v = np.abs(norm[i] - (norm[i - 1] + norm[i + 1]) / 2)[g]
            flick.append(float(np.median(v)))
            turns.append(abs(turn_rate(fs[i - 1], fs[i + 1])) / 2)
        flick, turns = np.array(flick), np.array(turns)
        turning = turns > 2.0
        res["clips"].append(dict(start=start, frames=len(fs), flicker=round(float(np.median(flick)), 4),
                                 turning_frames=int(turning.sum()),
                                 flicker_turning=round(float(np.median(flick[turning])), 4) if turning.any() else None,
                                 flicker_straight=round(float(np.median(flick[~turning])), 4) if (~turning).any() else None))
        all_flick += list(flick)
        turn_flick += list(flick[turning])
        straight_flick += list(flick[~turning])
        if start == CLIPS[0][0]:
            vis = cv2.applyColorMap(cv2.normalize(depths[len(depths) // 2], None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8), cv2.COLORMAP_INFERNO)
            cv2.imwrite(str(OUT / f"{name}_video_sample.jpg"), np.hstack([cv2.resize(fs[len(fs) // 2], (640, 360)), cv2.resize(vis, (640, 360))]))
    res.update(kind=kinds, flicker=round(float(np.median(all_flick)), 4),
               flicker_turning=round(float(np.median(turn_flick)), 4) if turn_flick else None,
               flicker_straight=round(float(np.median(straight_flick)), 4) if straight_flick else None,
               ms_median=round(float(np.median(ms)), 1), ms_p95=round(float(np.percentile(ms, 95)), 1),
               input=f"{CROP[2]}x{CROP[3]} 裁剪画面")
    if occl:
        hg = np.array([o["h_ground"] for o in occl])
        hc = np.array([o["h_with_center"] for o in occl])
        res["occlusion"] = dict(n=len(occl), height_change_median=round(float(np.median(np.abs(hc - hg) / hg)), 3),
                                inliers_ground=round(float(np.median([o["inl_ground"] for o in occl])), 3),
                                inliers_with_center=round(float(np.median([o["inl_with_center"] for o in occl])), 3))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}_video.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "clips"}, ensure_ascii=False))
    del model
    torch.cuda.empty_cache()


if __name__ == "__main__":
    for n in sys.argv[1:] or list(bd.MODELS):
        try:
            run(n)
        except Exception as error:
            import traceback
            traceback.print_exc()
            print(json.dumps(dict(model=n, error=f"{type(error).__name__}: {error}"), ensure_ascii=False))
