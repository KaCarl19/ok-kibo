"""把本机解包产物整理成软件能直接用的数据包：user_data/game_data/<资源版本>/。

用法（游戏开不开都行，只读解包产物，不读游戏目录、不发按键）：
    .venv/Scripts/python.exe -X utf8 tools/build_game_data.py --harvest harvest
解包产物怎么来：要自己准备。产出只留本机，不提交、不随软件发布。
约定见 docs/spec/exact-terrain-flight.md；读取方是 src/kibo/game_data.py。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo import colliders, game_data  # noqa: E402
from src.kibo.patrol_mesh.extract import MAPS  # noqa: E402

BEIJING = timezone(timedelta(hours=8))
SCENES = {"xysg": 100, "fls": 101}
LIMIT_Y = {"xysg": 330.1, "fls": 380.05}   # gapfill/flight/height_limit：限高碰撞体的上表面
MARGIN_M = 48                              # 地图边外多留一圈
STACK_GAP_M = 2.                           # 碰撞体底离下面的面这么近就算叠在上面（坐在地上的石头、建筑）
WIDE_M = 7                                 # 顶面至少这么宽才算「地面」；更窄的（树、柱子）留给障碍物
WATER_LOW_M, LIMIT_KEEP_M = 1., 2.         # 水面低于地形这么多是地下水；贴着限高面的是网格假面


def crop(array, x0, z0, box):
    """array[iz, ix] 的 1 米格 → box=(x 起, z 起, 宽, 高) 的窗口，图外为 NaN。"""
    left, bottom, width, height = box
    out = np.full((height, width), np.nan, np.float32)
    i0, j0 = int(round(left - x0)), int(round(bottom - z0))
    a0, b0 = max(0, i0), max(0, j0)
    a1, b1 = min(array.shape[1], i0 + width), min(array.shape[0], j0 + height)
    if a1 > a0 and b1 > b0:
        out[b0 - j0:b1 - j0, a0 - i0:a1 - i0] = array[b0:b1, a0:a1]
    return out


def stacked_top(ground, table, box, gap=STACK_GAP_M):
    """从地面往上，挨着叠上去的碰撞体的顶。没有地形的格从最低的碰撞体开始。"""
    left, bottom, width, height = box
    top = ground.copy()
    counts = np.diff(table.starts)
    cells = np.nonzero(counts)[0]
    ix, iz = cells // table.nz, cells % table.nz
    col = np.round(table.x0 + ix * table.cell - left).astype(np.int64)
    row = np.round(table.z0 + iz * table.cell - bottom).astype(np.int64)
    ok = (col >= 0) & (row >= 0) & (col < width) & (row < height)
    cells, col, row = cells[ok], col[ok], row[ok]
    current = top[row, col].astype(np.float64)
    for k in range(int(counts.max()) if len(counts) else 0):
        live = counts[cells] > k
        if not live.any():
            break
        at = table.starts[cells[live]] + k
        lo, hi, now = table.lo[at], table.hi[at], current[live]
        joined = np.isnan(now) | (lo <= now + gap)
        current[live] = np.where(joined, np.fmax(now, hi), now)
    top[row, col] = current
    return top


def wide_surface(ground, stacked, wide=WIDE_M):
    """叠上去的顶里，只有够宽的才当地面：先收缩再放大，窄的树干、柱子会消失。"""
    base = np.where(np.isnan(stacked), -1e4, stacked).astype(np.float32)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (wide, wide))
    opened = cv2.morphologyEx(base, cv2.MORPH_OPEN, kernel)
    opened[opened < -9e3] = np.nan
    return np.fmax(ground, opened)


def pack(values):
    out = np.full(values.shape, game_data.NODATA, np.int16)
    ok = np.isfinite(values)
    out[ok] = np.clip(np.round(values[ok] / game_data.UNIT_M), -32767, 32767).astype(np.int16)
    return out


def build_region(region, harvest, folder, log=print):
    scene = SCENES[region]
    cx, cz, side = MAPS[region]
    left, bottom = int(np.floor(cx - side / 2 - MARGIN_M)), int(np.floor(cz - side / 2 - MARGIN_M))
    size = int(np.ceil(side + 2 * MARGIN_M)) + 1
    box = (left, bottom, size, size)
    with np.load(harvest / "terrain" / f"{region}_terrain_1m.npz", allow_pickle=False) as data:
        if int(data["scene"]) != scene:
            raise ValueError(f"{region} 的地形文件是场景 {int(data['scene'])}")
        version = str(data["version"])
        terrain = crop(data["h_max"], *data["origin_xz"], box)
    with np.load(harvest / "gapfill" / "world" / "water" / f"{scene}.npz", allow_pickle=False) as data:
        water = crop(data["water_surface_y"].T, float(data["x0"]), float(data["z0"]), box)
    limit = LIMIT_Y[region]
    wet = np.isfinite(water) & (water < limit - LIMIT_KEEP_M) & (np.isnan(terrain) | (water >= terrain - WATER_LOW_M))
    ground = np.where(wet, np.fmax(terrain, water), terrain)
    started = time.time()
    with np.load(harvest / "world" / "colliders_pc" / f"{scene}.npz", allow_pickle=False) as data:
        arrays = {k: data[k] for k in data.files}
    table = colliders.Table.build(arrays, cell=1., bounds=(left, bottom, left + size, bottom + size))
    log(f"{region}：碰撞体 {len(arrays['kind'])} 个 → {len(table.lo)} 段，用时 {time.time() - started:.0f} 秒")
    stacked = stacked_top(ground, table, box)
    surface = wide_surface(ground, stacked)
    flags = (np.where(wet & (np.isnan(terrain) | (water > terrain + .1)), game_data.WATER, 0)
             | np.where(np.isnan(terrain), game_data.NO_TERRAIN, 0)
             | np.where(np.nan_to_num(surface - ground, nan=0.) > .5, game_data.SOLID, 0)).astype(np.uint8)
    np.save(folder / f"{region}-ground.npy", pack(ground))
    np.save(folder / f"{region}-surface.npy", pack(surface))
    np.save(folder / f"{region}-flags.npy", flags)
    table.save(folder / f"{region}-solids.npz")
    inside = np.zeros_like(flags, bool)
    inside[MARGIN_M:-MARGIN_M, MARGIN_M:-MARGIN_M] = True
    log(f"{region}：地图内没有地面高度的格 {np.isnan(surface[inside]).mean():.3%}，"
        f"水面 {(flags[inside] & game_data.WATER > 0).mean():.1%}，宽石头和建筑 {(flags[inside] & game_data.SOLID > 0).mean():.1%}")
    return version, {"scene": scene, "cx": cx, "cz": cz, "side": side, "x0": left, "z0": bottom, "cell": 1.,
                     "limit_y": limit}


def places(harvest):
    """能传送的点：世界坐标和准确高度。"""
    points = json.loads((harvest / "gapfill" / "world" / "world" / "teleports_v2.json").read_text(encoding="utf-8"))["points"]
    names = {scene: region for region, scene in SCENES.items()}
    out = {region: [] for region in SCENES}
    for p in points:
        if p["scene"] in names and p["teleportable"]:
            out[names[p["scene"]]].append({"id": p["id"], "name": p.get("name") or "", "x": p["x"], "y": p["y"], "z": p["z"]})
    return out


def install(work, target):
    """做好的文件夹换上去。别的工具放在同一个版本文件夹里的资料（战斗、养成、知识库等）原样留着。"""
    old = None
    if target.exists():
        for path in target.iterdir():
            if path.is_file() and path.name != "pack.json" and not (work / path.name).exists():      # pack.json 是「包展开来的」的单子，这里已经是自己做的了
                shutil.copy2(path, work / path.name)
        old = target.with_name(f"_old-{target.name}-{int(time.time())}")
        os.replace(target, old)
    os.replace(work, target)
    if old is not None:
        shutil.rmtree(old, ignore_errors=True)


def build(harvest, root, regions=tuple(SCENES), log=print):
    harvest, root = Path(harvest), Path(root)
    work = root / "_building"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    rows, versions = {}, set()
    for region in regions:
        version, rows[region] = build_region(region, harvest, work, log)
        versions.add(version)
    if len(versions) != 1:
        raise ValueError(f"两张图的资源版本不一致：{versions}")
    version = versions.pop()
    (work / "places.json").write_text(json.dumps(places(harvest), ensure_ascii=False, indent=0), encoding="utf-8")
    files = {}
    for path in sorted(work.iterdir()):
        files[path.name] = {"bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    manifest = {"schema": game_data.SCHEMA, "version": version, "built_beijing": datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M"),
                "source": "本机解包产物：terrain、world/colliders_pc、gapfill/world（water、teleports）、gapfill/flight/height_limit",
                "regions": rows, "files": files}
    (work / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    target = root / version
    install(work, target)
    bad = game_data.verify(target)
    if bad:
        raise ValueError(f"写出的文件核对不上：{bad}")
    log(f"数据包 {version} 已写到 {target}，共 {sum(r['bytes'] for r in files.values()) / 1e6:.0f} MB")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", required=True, help="解包产物目录")
    parser.add_argument("--out", default=str(game_data.ROOT))
    parser.add_argument("--region", action="append", choices=sorted(SCENES), help="只做一张图（调试用，会替换整个数据包）")
    args = parser.parse_args()
    build(args.harvest, args.out, tuple(args.region or SCENES))
