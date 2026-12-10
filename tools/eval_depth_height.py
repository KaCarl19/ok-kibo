"""离线评估：单目深度模型（Depth-Anything-V2-Small, ONNX, OpenVINO）能否测出飞行离地高度。

真值：跑图录像 user_data/runs/*/log.jsonl 里每次下探（悬停按住 Ctrl 到触地/水面）的按键秒数 × 8 米/秒。
样本：下探开始前 4 秒内最后一帧录像（640x360，镜头已放平）。
特征：按规格的「镜头到坐骑距离当尺子」把相对视差换成 Z_norm（坐骑=1），
      画面下方左右两侧地面区每行的 Z_norm × sin(该行俯角) ≈ 离地高度 / 尺子长度。
输出：留一交叉验证的误差（米），与现有按键积分估算对照。只读录像，不碰游戏。Claude 2026-12-09
"""
import json, math, sys, time
from pathlib import Path
import numpy as np, cv2

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "user_data" / "runs"
MODEL = ROOT / "models" / "depth" / "model_fp16.onnx"
DOWN = 8.0          # 米/秒，悬停下降
VFOV = math.radians(float(sys.argv[1]) if len(sys.argv) > 1 else 50.)  # 竖直视场角（未知，扫几个值）
W, H = 518, 294     # 输入尺寸（14 的倍数，约 16:9）


def samples():
    out = []
    for run in sorted(RUNS.iterdir()):
        log = run / "log.jsonl"
        if not log.exists():
            continue
        frames, starts, rows = [], [], []
        for line in log.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                r = json.loads(line)
            except Exception:
                continue
            rows.append(r)
            if "frame" in r and r.get("mounted"):
                frames.append((r["t"], r["frame"], r.get("region")))
        start = None
        for r in rows:
            ev = r.get("event", "")
            if "下探" in ev and ev.startswith("开始"):
                start = r["t"]
            if r.get("probe") and r.get("probe_result") and start is not None:
                res = r.get("probe_result")
                held = r.get("held_seconds")
                if res in ("下探已触地", "下探到水面") and held and 1.5 < held < 21.5:
                    cand = [f for f in frames if start - 4 <= f[0] <= start + .3]
                    if cand:
                        t, idx, region = cand[-1]
                        p = run / "frames" / f"{idx:06d}.jpg"
                        if p.exists():
                            out.append(dict(path=p, truth=held*DOWN, water=res == "下探到水面",
                                            region=region, run=run.name))
                start = None
    return out


def main():
    import openvino as ov
    core = ov.Core()
    dev = "CPU"  # 本机 GPU 插件编译 fp16 模型失败（Convert kernel 缺失）
    net = core.compile_model(core.read_model(str(MODEL)), dev)
    data = samples()
    print(f"样本 {len(data)} 个（设备 {dev}）")
    mean = np.array([.485, .456, .406], np.float32); std = np.array([.229, .224, .225], np.float32)
    feats, truths, keep = [], [], []
    tcost = []
    for s in data:
        img = cv2.imread(str(s["path"]))
        if img is None:
            continue
        x = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2RGB), (W, H)).astype(np.float32) / 255.
        x = ((x - mean) / std).transpose(2, 0, 1)[None]
        t0 = time.perf_counter()
        d = net(x)[0][0]
        tcost.append(time.perf_counter() - t0)
        d = cv2.resize(np.asarray(d, np.float32), (W, H))
        # 尺子：坐骑背部（画面正中偏下）
        torso = np.median(d[int(.50*H):int(.68*H), int(.46*W):int(.54*W)])
        far = np.percentile(d, 1)
        f = []
        for v0 in (.70, .76, .82, .88, .94):
            v1 = v0 + .05
            band = np.concatenate([d[int(v0*H):int(v1*H), int(.06*W):int(.32*W)].ravel(),
                                   d[int(v0*H):int(v1*H), int(.68*W):int(.94*W)].ravel()])
            dg = np.percentile(band, 50)
            z = (torso - far) / max(dg - far, 1e-4)
            angle = ((v0 + v1) / 2 - .5) * VFOV       # 镜头放平：画面中线≈水平
            f.append(z * math.sin(angle))
        feats.append(f); truths.append(s["truth"]); keep.append(s)
    F = np.array(feats); T = np.array(truths)
    print(f"推理 {1000*np.median(tcost):.0f} 毫秒/帧（中位）")
    # 方法 1：每个行带一个比例系数（留一），取各带预测的中位数
    def loo(pred_fn):
        errs = []
        for i in range(len(T)):
            m = np.ones(len(T), bool); m[i] = False
            errs.append(pred_fn(m, i) - T[i])
        return np.array(errs)
    def scale_pred(m, i):
        ks = np.median(T[m, None] / np.maximum(F[m], 1e-6), axis=0)
        return float(np.median(F[i] * ks))
    e1 = loo(scale_pred)
    # 方法 2：对数线性回归（log 高度 ~ log 特征）
    L = np.log(np.maximum(F, 1e-6)); A = np.c_[L, np.ones(len(T))]
    def reg_pred(m, i):
        w, *_ = np.linalg.lstsq(A[m], np.log(T[m]), rcond=None)
        return float(np.exp(A[i] @ w))
    e2 = loo(reg_pred)
    base = np.abs(T - np.median(T))
    for name, e in (("比例尺法", e1), ("对数回归", e2), ("只猜中位数(对照)", T*0 + np.median(T) - T)):
        a = np.abs(e)
        print(f"{name}: 误差中位 {np.median(a):.1f} 米，75% {np.percentile(a,75):.1f}，90% {np.percentile(a,90):.1f}，"
              f"≤10 米 {np.mean(a<=10)*100:.0f}%，偏差 {np.median(e):+.1f}")
    print(f"真值分布：中位 {np.median(T):.0f} 米，10–90% {np.percentile(T,10):.0f}–{np.percentile(T,90):.0f}")
    for tag, sel in (("陆地", [not s["water"] for s in keep]), ("水面", [s["water"] for s in keep])):
        sel = np.array(sel)
        if sel.any():
            print(f"  {tag} {sel.sum()} 个：对数回归误差中位 {np.median(np.abs(e2[sel])):.1f} 米")
    out = ROOT / "user_data" / "depth_eval.json"
    out.write_text(json.dumps([dict(run=s["run"], path=str(s["path"]), truth=float(t), pred_err=float(e))
                               for s, t, e in zip(keep, T, e2)], ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
