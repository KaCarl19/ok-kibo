"""深度模型对比（离线，只读测试集）。在 .venv-spatial 里跑：
  .venv-spatial/Scripts/python.exe tools/spatial/bench_depth.py [模型名 ...]

对每个模型、B 组每张「落地前截图」：
  - 计时（CUDA 同步后的单帧推理，含预处理，不含读图），记显存峰值；
  - 取画面里「地面采样区」（避开小地图、右侧按键提示、底部技能栏、中间的角色和坐骑）的深度中位数；
  - 度量模型另外用假设视场角把采样区反投影成点，RANSAC 拟合地面平面，相机到平面的距离 = 离地高度估计。
与参考高度比较：Spearman 等级相关（不需要尺度，相对 / 度量模型都能比），度量模型再报中位绝对误差和比例。
参考高度是下降计时换算，不是精确真值——见 build_testset.py。
结果写 user_data/spatial/bench/<模型>.json，并在终端打印一行摘要。
"""
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[2]
TP = ROOT / "third_party"
W = ROOT / "models/spatial"
TS = ROOT / "user_data/spatial/testset"
OUT = ROOT / "user_data/spatial/bench"
DEV = "cuda"
HFOV_ASSUMED = 60.  # DA3 Small/Base 在 B 组估出水平视场角中位 59.4°/63.7°；游戏真值未知

# 地面采样区（相对坐标 x0, y0, x1, y1），按 1920×1080 游戏画面里 HUD 的位置定的
GROUND = [(.04, .58, .30, .86), (.60, .80, .72, .88), (.84, .48, .97, .80)]


def ground_mask(h, w):
    m = np.zeros((h, w), bool)
    for x0, y0, x1, y1 in GROUND:
        m[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)] = True
    return m


# ---------------------------------------------------------------- 模型适配：返回 (depth[h,w], kind, info)
class DAV2:
    def __init__(self, metric=False):
        sub = TP / ("Depth-Anything-V2/metric_depth" if metric else "Depth-Anything-V2")
        sys.path.insert(0, str(sub))
        from depth_anything_v2.dpt import DepthAnythingV2
        cfg = dict(encoder="vits", features=64, out_channels=[48, 96, 192, 384])
        if metric:
            m = DepthAnythingV2(**cfg, max_depth=80)
            m.load_state_dict(torch.load(W / "Depth-Anything-V2-Metric-VKITTI-Small/depth_anything_v2_metric_vkitti_vits.pth", map_location="cpu"))
        else:
            m = DepthAnythingV2(**cfg)
            m.load_state_dict(torch.load(W / "Depth-Anything-V2-Small/depth_anything_v2_vits.pth", map_location="cpu"))
        self.m = m.to(DEV).eval()
        self.kind = "metric" if metric else "disparity"
        self.mean = torch.tensor([.485, .456, .406], device=DEV)[None, :, None, None]
        self.std = torch.tensor([.229, .224, .225], device=DEV)[None, :, None, None]
        sys.path.remove(str(sub))
        for k in [k for k in sys.modules if k.startswith("depth_anything_v2")]:
            del sys.modules[k]

    @torch.no_grad()
    def __call__(self, bgr):
        from torch.nn.functional import interpolate
        h, w = bgr.shape[:2]
        scale = 518 / min(h, w)
        size = tuple(round(x * scale / 14) * 14 for x in (h, w))
        x = torch.from_numpy(bgr).to(DEV).permute(2, 0, 1).flip(0)[None].float() / 255
        x = interpolate(x, size, mode="bicubic", align_corners=False)
        x = ((x - self.mean) / self.std).contiguous()
        y = self.m(x)
        return interpolate(y[:, None], (h, w), mode="bilinear", align_corners=True)[0, 0].cpu().numpy(), self.kind, {}


class VDA:
    """流式 Video Depth Anything；单张图测试时每张都当作新视频的第一帧（不发挥时间模块，速度按第一帧算）。"""
    def __init__(self, metric=False):
        sub = TP / "Video-Depth-Anything"
        sys.path.insert(0, str(sub))
        from video_depth_anything.video_depth_stream import VideoDepthAnything
        self.cls = VideoDepthAnything
        name = "metric_video_depth_anything_vits" if metric else "video_depth_anything_vits"
        folder = "Metric-Video-Depth-Anything-Small" if metric else "Video-Depth-Anything-Small"
        self.state = torch.load(W / folder / f"{name}.pth", map_location="cpu")
        self.kind = "metric" if metric else "disparity"
        self.reset()

    def reset(self):
        m = self.cls(encoder="vits", features=64, out_channels=[48, 96, 192, 384])
        m.load_state_dict(self.state, strict=True)
        self.m = m.to(DEV).eval()

    @torch.no_grad()
    def __call__(self, bgr, fresh=True):
        if fresh:
            self.m.transform = None
            self.m.frame_id_list, self.m.frame_cache_list, self.m.id = [], [], -1
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        return self.m.infer_video_depth_one(rgb, input_size=518, device=DEV), self.kind, {}


class DA3:
    def __init__(self, name):
        sys.path.insert(0, str(TP / "Depth-Anything-3/src"))
        import types
        for mod in ("moviepy", "moviepy.editor"):  # 只有导出视频用得到，测试不导出，免装
            if mod not in sys.modules:
                stub = types.ModuleType(mod)
                stub.__getattr__ = lambda name: None
                sys.modules[mod] = stub
        from depth_anything_3.api import DepthAnything3
        self.m = DepthAnything3.from_pretrained(str(W / name)).to(DEV).eval()
        self.name = name
        self.hfov = HFOV_ASSUMED

    @torch.no_grad()
    def __call__(self, bgr):
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        p = self.m.inference([rgb], process_res=504)
        depth = p.depth[0]
        info = {}
        if "METRIC" in self.name and p.intrinsics is None:
            # 官方 README：metric_depth = focal * net_output / 300，focal 为像素焦距（输出分辨率）。
            hd, wd = depth.shape
            focal = wd / 2 / np.tan(np.radians(self.hfov) / 2)
            depth = depth * focal / 300.
            info["hfov"] = self.hfov
            info["focal_px"] = float(focal)
            return depth, "metric", info
        if p.intrinsics is not None:
            k = p.intrinsics[0]
            hd, wd = depth.shape
            info["hfov"] = float(np.degrees(2 * np.arctan(wd / 2 / k[0, 0])))
            info["K"] = k.tolist()
        if p.sky is not None:
            info["sky_share"] = float(np.mean(p.sky[0] > .5))
        kind = "metric" if p.is_metric else "depth"
        return depth, kind, info


MODELS = {
    "dav2_s": lambda: DAV2(False),
    "dav2_s_metric": lambda: DAV2(True),
    "vda_s": lambda: VDA(False),
    "vda_s_metric": lambda: VDA(True),
    "da3_small": lambda: DA3("DA3-SMALL"),
    "da3_base": lambda: DA3("DA3-BASE"),
    "da3_metric_large": lambda: DA3("DA3METRIC-LARGE"),
}


# ---------------------------------------------------------------- 几何
def plane_height(depth, hfov, rng, iters=200, tol=.04):
    """采样区反投影（针孔，主点在中心）→ RANSAC 平面 → 相机到平面距离。tol 为相对深度的内点阈值。"""
    h, w = depth.shape
    f = w / 2 / np.tan(np.radians(hfov) / 2)
    ys, xs = np.nonzero(ground_mask(h, w))
    pick = rng.choice(len(xs), min(4000, len(xs)), replace=False)
    xs, ys = xs[pick], ys[pick]
    z = depth[ys, xs].astype(np.float64)
    ok = np.isfinite(z) & (z > .1)
    xs, ys, z = xs[ok], ys[ok], z[ok]
    if len(z) < 50:
        return None, 0.
    P = np.stack([(xs - w / 2) * z / f, (ys - h / 2) * z / f, z], 1)
    best, best_n = None, 0
    for _ in range(iters):
        a, b, c = P[rng.choice(len(P), 3, replace=False)]
        n = np.cross(b - a, c - a)
        norm = np.linalg.norm(n)
        if norm < 1e-9:
            continue
        n /= norm
        d = -n @ a
        inl = np.abs(P @ n + d) < tol * z
        if inl.sum() > best_n:
            best, best_n = (n, d, inl), inl.sum()
    if best is None:
        return None, 0.
    n, d, inl = best
    # 用内点最小二乘重拟合
    Q = P[inl]
    c = Q.mean(0)
    _, _, vt = np.linalg.svd(Q - c)
    n = vt[-1]
    d = -n @ c
    return float(abs(d)), float(inl.mean())


def _rank(a):
    a = np.asarray(a, float)
    order = a.argsort(kind="mergesort")
    r = np.empty(len(a))
    r[order] = np.arange(len(a))
    for v in np.unique(a):  # 并列取平均秩
        m = a == v
        if m.sum() > 1:
            r[m] = r[m].mean()
    return r


def spearman(a, b):
    return float(np.corrcoef(_rank(a), _rank(b))[0, 1])


def run(name, hfov_assumed):
    index = json.loads((TS / "index.json").read_text(encoding="utf-8"))
    rows = [r for r in index if r["group"] == "B"]
    torch.cuda.reset_peak_memory_stats()
    base = torch.cuda.memory_allocated()
    t0 = time.perf_counter()
    model = MODELS[name]()
    load_s = time.perf_counter() - t0
    rng = np.random.default_rng(0)
    out, times = [], []
    for i, r in enumerate(rows):
        bgr = cv2.imread(str(TS / r["file"]))
        torch.cuda.synchronize()
        t = time.perf_counter()
        depth, kind, info = model(bgr)
        torch.cuda.synchronize()
        dt = time.perf_counter() - t
        if i >= 3:  # 前几张含 CUDA 预热
            times.append(dt * 1000)
        depth = np.asarray(depth, np.float32)
        m = ground_mask(*depth.shape)
        med = float(np.median(depth[m]))
        row = dict(file=r["file"], run=r["run"], ref_m=r["ref_m"], ground_median=med, kind=kind, ms=dt * 1000)
        if "hfov" in info:
            row["hfov"] = info["hfov"]
        if kind in ("metric", "depth"):
            hf = info.get("hfov", hfov_assumed)
            row["plane_h"], row["inliers"] = plane_height(depth, hf, rng)
        out.append(row)
        if i == 0:
            vis = cv2.applyColorMap(cv2.normalize(depth, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8), cv2.COLORMAP_INFERNO)
            OUT.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(OUT / f"{name}_sample.jpg"), np.hstack([cv2.resize(bgr, (640, 360)), cv2.resize(vis, (640, 360))]))
    peak = (torch.cuda.max_memory_allocated() - base) / 2**20
    ref = [r["ref_m"] for r in out]
    kind = out[0]["kind"]
    sign = -1 if kind == "disparity" else 1
    summary = dict(model=name, kind=kind, n=len(out), load_s=round(load_s, 1),
                   ms_median=round(float(np.median(times)), 1), ms_p95=round(float(np.percentile(times, 95)), 1),
                   vram_peak_mb=round(peak), input="1920x1080 原图，模型内部缩放",
                   spearman_ground_median=round(sign * spearman([r["ground_median"] for r in out], ref), 3))
    hp = [(r["plane_h"], r["ref_m"]) for r in out if r.get("plane_h")]
    if hp:
        h, rf = np.array(hp).T
        summary.update(spearman_plane_h=round(spearman(h, rf), 3), plane_n=len(hp),
                       plane_ratio_median=round(float(np.median(h / rf)), 3),
                       plane_abs_err_median_m=round(float(np.median(np.abs(h - rf))), 1))
    # 趟内相关：同一趟基本是同一只坐骑，避开「每只坐骑下降速度不同」带来的跨趟尺度差
    def within(key, sgn=1):
        vals = []
        for run_name in {r["run"] for r in out}:
            rr = [r for r in out if r["run"] == run_name and r.get(key) is not None]
            if len(rr) >= 5:
                vals.append(sgn * spearman([r[key] for r in rr], [r["ref_m"] for r in rr]))
        return (round(float(np.median(vals)), 3), len(vals)) if vals else (None, 0)
    summary["within_run_ground_median"] = within("ground_median", sign)
    if hp:
        summary["within_run_plane_h"] = within("plane_h")
    hf = [r["hfov"] for r in out if "hfov" in r]
    if hf:
        summary["hfov_median"] = round(float(np.median(hf)), 1)
        summary["hfov_iqr"] = [round(float(np.percentile(hf, 25)), 1), round(float(np.percentile(hf, 75)), 1)]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(dict(summary=summary, rows=out), ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    del model
    torch.cuda.empty_cache()


if __name__ == "__main__":
    names = sys.argv[1:] or list(MODELS)
    hfov = HFOV_ASSUMED
    for n in names:
        if n.startswith("--hfov="):
            hfov = float(n.split("=")[1])
    for n in [n for n in names if not n.startswith("--")]:
        try:
            run(n, hfov)
        except Exception as error:
            import traceback
            traceback.print_exc()
            print(json.dumps(dict(model=n, error=f"{type(error).__name__}: {error}"), ensure_ascii=False))
