"""离线对照 DAV2 Small 官方路径、GPU 预处理和混合精度。只输出汇总。"""
import json
import statistics
from time import perf_counter

import numpy as np


def resized_shape(h, w, size=518):
    if min(h, w, size) <= 0 or size % 14:
        raise ValueError("图像尺寸须为正，输入边长须为 14 的倍数")
    scale = size / min(h, w)
    return tuple(round(x * scale / 14) * 14 for x in (h, w))


def deviation(ref, pred, mask):
    if pred.shape != ref.shape or mask.shape != ref.shape or not mask.any():
        raise ValueError("输出或地面掩码不匹配")
    if not np.isfinite(pred).all() or not np.isfinite(ref).all():
        raise ValueError("非有限输出")
    scale = np.mean(np.abs(ref))
    if scale <= 0:
        raise ValueError("基准输出全零")
    return (float(np.mean(np.abs(pred-ref))/scale),
            float(abs(np.median(pred[mask])-np.median(ref[mask]))/scale))


def main():
    import cv2
    import torch
    from torch.nn.functional import interpolate
    import bench_depth as bd

    index = json.loads((bd.TS / "index.json").read_text(encoding="utf8"))
    rows = [r for r in index if r["group"] == "B"]
    if len(rows) < 33:
        raise ValueError("需要至少 33 张 B 组图像")
    if torch.cuda.mem_get_info()[0] < 2 * 2**30:
        raise RuntimeError("可用显存不足 2 GiB，停止离线测试")
    model = bd.DAV2(False).m
    mean = torch.tensor([.485, .456, .406], device="cuda")[None, :, None, None]
    std = torch.tensor([.229, .224, .225], device="cuda")[None, :, None, None]

    def gpu(frame, amp):
        shape = frame.shape[:2]
        x = torch.from_numpy(frame).to("cuda").permute(2, 0, 1).flip(0)[None].float() / 255
        x = interpolate(x, resized_shape(*shape), mode="bicubic", align_corners=False)
        x = ((x - mean) / std).contiguous()
        with torch.autocast("cuda", dtype=torch.float16, enabled=amp):
            y = model(x)
        return interpolate(y.float()[:, None], shape, mode="bilinear", align_corners=True)[0, 0].cpu().numpy()

    paths = [model.infer_image, lambda f: gpu(f, False), lambda f: gpu(f, True)]
    latency = [[], [], []]
    errors = [[], [], []]
    with torch.inference_mode():
        for i, j in enumerate(np.linspace(0, len(rows)-1, 33, dtype=int)):
            frame = cv2.imread(str(bd.TS / rows[j]["file"]))
            if frame is None:
                raise ValueError("样本读取失败")
            outputs = {}
            # 轮换顺序，避免同一路径总是先运行。
            for k in (i % 3, (i+1) % 3, (i+2) % 3):
                torch.cuda.synchronize()
                start = perf_counter()
                outputs[k] = paths[k](frame)
                torch.cuda.synchronize()
                if i >= 3:
                    latency[k].append((perf_counter()-start)*1000)
            if i >= 3:
                mask = bd.ground_mask(*frame.shape[:2])
                for k in (1, 2):
                    errors[k].append(deviation(outputs[0], outputs[k], mask))
    for k, name in enumerate(("official", "gpu32", "gpu_amp16")):
        print(name, len(latency[k]), "ms_p50_p95", np.percentile(latency[k], [50, 95]).round(2),
              "paired_speedup", round(statistics.median(a/b for a, b in zip(latency[0], latency[k])), 2))
        if k:
            print("global_and_ground_pct_p50_p95", np.round(np.percentile(errors[k], [50, 95], axis=0)*100, 3))


if __name__ == "__main__":
    main()
