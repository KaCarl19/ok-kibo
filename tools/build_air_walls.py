"""从解包产物算出「空气墙围住、飞不进去」的地方，写成 assets/air_walls.json。

用法（只读解包产物和红线数据，不读游戏目录、不发按键）：
    .venv/Scripts/python.exe -X utf8 tools/build_air_walls.py --harvest harvest
游戏更新、重新解包以后重跑一次即可。读取方是 src/kibo/no_go.py，约定见 docs/spec/exact-terrain-flight.md「空气墙」。

做法：把红线以内的地方涂成能走，把一直都在的高墙涂成不能走，看从哪一块出发能到最多的传送点，那一块就是大世界；
其余连不过去的块就是墙围住的地方。离红线很近的窄条不登记：规划本来就离红线 10 米。
样条墙同一处放了好多份旧稿，只有一份是开着的；哪份开着由 gapfill/world/scripts/airwall_clips.py 读出（要在游戏关闭时跑）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]
from src.kibo import game_data  # noqa: E402

OUT = ROOT / "assets" / "air_walls.json"
SCENES = {"xysg": 100, "fls": 101}
CELL_PX = 4              # 每格 4 个地图像素，约 1 米
TALL_M = 100.            # 这么高的墙才翻不过去；矮的是谜题和任务的小挡板
MARGIN_M = 3.            # 从墙面再留这么多：坐骑身宽 1 米，定位误差 1 到 2 米。主人录的线最近离墙不到 2 米，不能再大
SMALL_M2 = 100.          # 比这还小的是墙和红线之间的缝，不用登记
SIMPLE_PX = 6.           # 轮廓简化到这么粗
EDGE_M = 7.              # 离红线这么近的不登记


def standing(wall):
    """一直都在的墙。做完任务才消失、或开始时藏着的不算：每个人进度不一样，软件也看不到。"""
    return not wall["init_hidden"] and not wall.get("appear") and not wall.get("disappear")


def tall_boxes(walls, scene):
    """这张图里翻不过去的盒子墙：底面四角（世界坐标，米）。"""
    return [np.asarray(b["xz_footprint"], float)
            for w in walls if w["scene"] == scene and standing(w) for b in w["boxes"] or []
            if b["enabled"] and b["go_active"] and not b["trigger"] and b["y_max"] - b["y_min"] >= TALL_M]


def live_splines(walls, clips, scene):
    """这张图里开着的样条墙：一串点（世界坐标 x、z，米），头尾接上。"""
    lines = []
    for w in walls:
        name = w["prefab"].split("/")[-1].removesuffix(".prefab")
        on = {r["go"] for r in clips.get(name) or () if r["kind"] == "MeshCollider" and r["active"] and r["enabled"]}
        if w["scene"] == scene and standing(w):
            for s in w["splines"] or []:
                if s["go"] in on:
                    points = [(p[0], p[2]) for p in s["points_xyz"]]
                    lines.append(np.asarray(points + points[:1] if s["closed"] else points, float))
    return lines


def pockets(boundary, boxes, stations, lines=(), size=game_data.MAP_PX, scale=.2563, cell=CELL_PX):
    """红线多边形、墙的底面、墙的走线、传送点都是地图像素。返回飞不进去的地方，连同围着它的墙身：
    [(多边形, 墙里面的面积平方米, 里面的传送点下标)]。界内单独立着的高墙也算一处，面积是 0。"""
    n = size // cell
    inside = np.zeros((n, n), np.uint8)
    for ring in boundary:
        cv2.fillPoly(inside, [np.round(np.asarray(ring, float) / cell).astype(np.int32)], 1)
    free = inside.copy()
    for box in boxes:
        ring = [np.round(np.asarray(box, float) / cell).astype(np.int32)]
        cv2.fillPoly(free, ring, 0)
        cv2.polylines(free, ring, True, 0, 1)
    for line in lines:
        cv2.polylines(free, [np.round(np.asarray(line, float) / cell).astype(np.int32)], False, 0, 1)
    count, label = cv2.connectedComponents(free, connectivity=4)
    if count < 2:
        return []
    spots = [(index, int(x // cell), int(y // cell)) for index, (x, y) in enumerate(stations)]
    spots = [(index, i, j) for index, i, j in spots if 0 <= i < n and 0 <= j < n]
    held = np.bincount([label[j, i] for _, i, j in spots if label[j, i]], minlength=count)
    size_of = np.bincount(label.ravel(), minlength=count)
    main = max(range(1, count), key=lambda k: (held[k], size_of[k]))      # 传送点最多的一块就是大世界
    metres = (cell * scale) ** 2
    core = (cv2.distanceTransform(cv2.copyMakeBorder(inside, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0), cv2.DIST_L2, 5)[1:-1, 1:-1]
            * cell * scale >= EDGE_M).astype(np.uint8)
    blocks, shut = cv2.connectedComponents(core & (label != main).astype(np.uint8), connectivity=8)
    found = []
    for k in range(1, blocks):
        body = shut == k
        if body.sum() * metres < SMALL_M2:
            continue
        rings, _ = cv2.findContours(body.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        ring = cv2.approxPolyDP(max(rings, key=cv2.contourArea), SIMPLE_PX / cell, True)[:, 0, :]
        polygon = [[int(x) * cell + cell // 2, int(y) * cell + cell // 2] for x, y in ring]
        found.append((polygon, float((body & (label > 0)).sum()) * metres,
                      [index for index, i, j in spots if body[j, i] and label[j, i]]))
    return found


def build(harvest, log=print):
    from bsm.regions import load_game_boundary
    folder = Path(harvest) / "gapfill/world/world"
    walls = json.loads((folder / "airwalls_3d.json").read_text(encoding="utf-8"))["walls"]
    clips = json.loads((folder / "airwall_clips.json").read_text(encoding="utf-8"))
    out, versions = {}, set()
    for region, scene in SCENES.items():
        data = game_data.load(region)
        if data is None:
            raise SystemExit(f"{region} 没有本机数据包，先运行 tools/build_game_data.py")
        versions.add(data.version)
        boxes = [[data.pixel(x, z) for x, z in box] for box in tall_boxes(walls, scene)]
        lines = [[data.pixel(x, z) for x, z in line] for line in live_splines(walls, clips, scene)]
        places = data.places
        rows = []
        for polygon, area, inside in pockets(load_game_boundary().get(region) or (), boxes,
                                             [data.pixel(p.x, p.z) for p in places], lines, scale=data.scale):
            name = next((places[i].name for i in inside if places[i].name), "")
            what = "空气墙围住的地方" if area else "空气墙"
            rows.append({"name": f"{what}{f'（{name}）' if name else ''}", "polygon": polygon,
                         "margin_m": MARGIN_M, "air_wall": True})
            log(f"{region}：{rows[-1]['name']} {area:.0f} 平方米，{len(polygon)} 个角，里面有 {len(inside)} 个传送落点")
        out[region] = rows
    return {"version": max(versions), "source": "tools/build_air_walls.py：游戏里一直都在的空气墙", **out}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", required=True, help="解包产物目录")
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args()
    data = build(args.harvest)
    Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print("已写到", args.out)
