"""把游戏原版大地图切成软件用的底图瓦片：<输出>/<区域>/x_y.webp，每块 256 像素，编号和现在的瓦片一样。

用法（只读解包产物，不读游戏目录、不发按键，也不碰软件正在用的底图）：
    .venv/Scripts/python.exe -X utf8 tools/build_base_map.py --harvest harvest
默认写到 user_data/base_map/tiles，只留本机。游戏更新、重新解包以后重跑一次，再用 tools/compare_base_map.py 核对。
约定见 docs/spec/base-map.md。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]
from bsm import mapdata  # noqa: E402

OUT = ROOT / "user_data" / "base_map" / "tiles"
STITCHED = "ui_map/map/minimap_tiles_stitched"
SOURCES = {"xysg": "minimap_100000_full.png", "fls": "minimap_101000_full.png"}
TILE = 256
QUALITY = 95   # 定位只看亮度，这一档几乎每块都比现在的 256 色瓦片更接近原图；体积是现在的六成


def cut(image):
    """整幅 → 一块块 (x, y, 小图)。左上角那块是 (-16, -16)，和现在的瓦片同一套编号。"""
    half = image.shape[0] // TILE // 2
    for y in range(-half, half):
        for x in range(-half, half):
            top, left = (y + half) * TILE, (x + half) * TILE
            yield x, y, np.ascontiguousarray(image[top:top + TILE, left:left + TILE])


def build(source, folder, quality=QUALITY, size=mapdata.SIZE):
    """切一张图，返回 {块数, 字节数, 原图校验值}。原图不对就停下，一块都不写。"""
    source, folder = Path(source), Path(folder)
    image = mapdata.read_image(source, cv2.IMREAD_UNCHANGED)
    if image is None or image.dtype != np.uint8 or image.ndim != 3 or image.shape[:2] != (size, size):
        raise SystemExit(f"{source} 读不出来，或不是 {size}×{size} 的彩色图")
    if image.shape[2] == 4 and image[:, :, 3].min() < 250:
        raise SystemExit(f"{source} 有透明的地方，不是整幅底图")
    folder.mkdir(parents=True, exist_ok=True)

    def save(tile):
        x, y, pixels = tile
        path = folder / f"{x}_{y}.webp"
        mapdata.imwrite_any(path, pixels, [cv2.IMWRITE_WEBP_QUALITY, quality])
        return path.stat().st_size

    with ThreadPoolExecutor(max_workers=4) as pool:
        sizes = list(pool.map(save, cut(image[:, :, :3])))
    return {"tiles": len(sizes), "bytes": sum(sizes), "source": source.name, "quality": quality,
            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}


if __name__ == "__main__":
    import psutil
    psutil.Process().nice(psutil.IDLE_PRIORITY_CLASS)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", required=True, help="解包产物目录")
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--quality", type=int, default=QUALITY)
    args = parser.parse_args()
    out, made = Path(args.out), {}
    for region, name in SOURCES.items():
        made[region] = build(Path(args.harvest) / STITCHED / name, out / region, args.quality)
        print(f"{mapdata.REGIONS[region]}：{made[region]['tiles']} 块，{made[region]['bytes'] / 1e6:.1f} MB", flush=True)
    (out / "base_map.json").write_text(json.dumps(made, ensure_ascii=False, indent=1) + "\n",
                                       encoding="utf-8", newline="\n")
    print("已写到", out)
