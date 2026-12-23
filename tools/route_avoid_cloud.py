"""把整图路线里落在大地图「云层」里的航点去掉（主人 2026-12-11：这里不再从云里跑了，绕开云）。

云层 = 地图瓦片上又亮又灰、没有纹理的大片区域（雪山同样亮，但有深色轮廓线，不算）。
云里小地图认不出位置、还常有空气墙。只读本地地图瓦片和路线文件，不碰游戏。

用法：python tools/route_avoid_cloud.py assets/routes/full/full-fls-05.json [...]
"""
from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
TILES = ROOT / "apmap" / "maps" / "tiles"
MARGIN_PX = 60  # 云边再让开这么多像素（约 15–18 米）


@lru_cache(maxsize=4)
def cloud_mask(region, tiles=TILES):
    canvas = np.zeros((8192, 8192, 3), np.uint8)
    found = False
    for path in (Path(tiles) / region).glob("*.png"):
        try:
            x, y = map(int, path.stem.split("_"))
        except ValueError:
            continue
        tile = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
        if tile is None or tile.shape != (256, 256, 3) or not (-16 <= x < 16 and -16 <= y < 16):
            continue
        canvas[(y + 16) * 256:(y + 17) * 256, (x + 16) * 256:(x + 17) * 256] = tile
        found = True
    if not found:
        return None
    hsv = cv2.cvtColor(canvas, cv2.COLOR_BGR2HSV)
    pale = ((hsv[..., 1] < 45) & (hsv[..., 2] > 170)).astype(np.float32)
    gray = cv2.cvtColor(canvas, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 40, 120).astype(np.float32) / 255.
    soft = cv2.blur(edges, (61, 61)) < .02           # 云没有轮廓线，雪山有
    mask = ((cv2.blur(pale, (41, 41)) > .5) & soft).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((31, 31), np.uint8))
    return cv2.dilate(mask, np.ones((2 * MARGIN_PX + 1, 2 * MARGIN_PX + 1), np.uint8)).astype(bool)


def in_cloud(region, x, y):
    mask = cloud_mask(region)
    if mask is None:
        return False
    xi, yi = int(round(x)), int(round(y))
    return 0 <= xi < mask.shape[1] and 0 <= yi < mask.shape[0] and bool(mask[yi, xi])


def strip(data):
    """返回 (新路线 dict, 去掉的航点序号)。首尾点保留，至少留 3 个点。"""
    points = data["waypoints"]
    drop = [i for i, p in enumerate(points) if 0 < i < len(points) - 1 and in_cloud(data["region"], p["x"], p["y"])]
    if not drop or len(points) - len(drop) < 3:
        return data, []
    gone = set(drop)
    return {**data, "waypoints": [p for i, p in enumerate(points) if i not in gone]}, drop


def main(paths):
    for name in paths:
        path = Path(name)
        data = json.loads(path.read_text(encoding="utf8"))
        new, drop = strip(data)
        if drop:
            path.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf8")
        print(f"{path.name}：去掉云里的航点 {[i + 1 for i in drop] or '无'}")


if __name__ == "__main__":
    main(sys.argv[1:])
