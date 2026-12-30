"""做 3D 地图的网格：石头、房子、树、桥、洞壁的完整碰撞面，外加几档粗的，压成 <图>-map3d.npz。只读解包产物和本机数据包，不联网。

    .venv/Scripts/python.exe -X utf8 tools/build_map3d.py --harvest 解包产物目录 --out 放哪 [--region xysg]

先跑过 tools/build_game_data.py 才能做（地面高度用它做好的）。简化网格要装一个小包 fast-simplification 0.2.0（MIT，0.3 MB），只有做的时候用，不随软件带：
    .venv/Scripts/python.exe -m pip install --no-deps --target 文件夹 fast-simplification==0.2.0，再把那个文件夹加进 PYTHONPATH
核对用 tools/check_map3d.py。读的那一头是 src/kibo/map3d_data.py，格式和怎么画见 docs/spec/map3d.md。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT / "apmap", ROOT):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
from src.kibo import colliders, game_data, map3d_data as m3  # noqa: E402
from src.kibo.game_data import NODATA, UNIT_M  # noqa: E402

SCENES = {"xysg": 100, "fls": 101}
REACH_M = 128                           # 红线外留这么宽，和随包的地形一样
RATIOS = .5, .25, .12, .06, .03, .015   # 每个网格试着减到这么多三角形，量一量差多少，够用的才留
MIN_FACES = 4
SAMPLES = 300                           # 量差多少时，两边各取这么多点
LEAST_M = .01                           # 简化过的至少算差这么多：最细一档一定用没简化过的
OVERHEAD_M = 15                         # 头顶这么近有东西盖着才算洞：天上的浮空岛不算
KINDS = ((m3.BRIDGE, r"\w*bridge|briage|plankroad|pathway|aqueduct"),
         (m3.PLANT, r"trees?|trunk|turnk|plants?|shurb|vine|grass|sapling"),
         (m3.ROCK, r"rocks?|crystals?|gravel|floatingisland|snowmountain|terrain|steel|stonehenge|dragonborndungeon_stone"))


def kind_of(name):
    """这个网格是什么，照名字分。认不出的当房子（人造的）。"""
    name = re.sub(r"^ast_(fbx|pb|ast)_|\.asset$", "", name)
    return next((kind for kind, words in KINDS if re.search(rf"(?:^|_)(?:{words})(?:_|$)", name)), m3.BUILDING)


# ---- 一个网格的几档粗细 ----

def tidy(points, faces, fine):
    """位置取整到 fine，叠在一起的点并成一个，压扁了的、重复的三角形去掉。返回 (取整后的点, 三角形)。"""
    whole = np.round(points / fine).astype(np.int64)
    whole, back = np.unique(whole, axis=0, return_inverse=True)
    faces = back.ravel()[faces]
    faces = faces[(faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])]
    if len(faces):
        faces = faces[np.sort(np.unique(np.sort(faces, axis=1), axis=0, return_index=True)[1])]
    return whole, faces


def linked(faces):
    """挨着的三角形排在一起，压完小三分之一。"""
    beside, rows = {}, faces.tolist()
    for i, (a, b, c) in enumerate(rows):
        for edge in ((a, b), (b, c), (c, a)):
            beside.setdefault(edge if edge[0] < edge[1] else edge[::-1], []).append(i)
    done, order = bytearray(len(rows)), []
    for start in range(len(rows)):
        todo = [start]
        while todo:
            i = todo.pop()
            if done[i]:
                continue
            done[i] = 1
            order.append(i)
            a, b, c = rows[i]
            for edge in ((a, b), (b, c), (c, a)):
                todo += [j for j in beside[edge if edge[0] < edge[1] else edge[::-1]] if not done[j]]
    return faces[order]


def away(points, corners):
    """每个点离这堆三角形（n, 3, 3）最近多远。能摊成矩阵乘的都摊开，比一个点一个点算快十倍。"""
    a, b, c = (corners[:, k] for k in range(3))
    normal = np.cross(b - a, c - a)
    area = np.maximum((normal ** 2).sum(axis=1), 1e-18)
    flat = (points @ normal.T - (a * normal).sum(axis=1)) ** 2 / area
    inside, near = np.ones(flat.shape, bool), np.full(flat.shape, np.inf)
    for s, e in ((a, b), (b, c), (c, a)):
        line = e - s
        wall, long = np.cross(normal, line), np.maximum((line ** 2).sum(axis=1), 1e-18)
        inside &= points @ wall.T >= (s * wall).sum(axis=1)
        to = (points ** 2).sum(axis=1)[:, None] - 2 * points @ s.T + (s ** 2).sum(axis=1)
        along = points @ line.T - (s * line).sum(axis=1)
        t = np.clip(along / long, 0, 1)
        near = np.minimum(near, to - 2 * t * along + t * t * long)
    return np.sqrt(np.maximum(np.where(inside, flat, near).min(axis=1), 0))


def spots(points, faces, pick):
    every = np.concatenate([points[np.unique(faces)], points[faces].mean(axis=1)])
    return every[pick.choice(len(every), min(SAMPLES, len(every)), replace=False)]


def ladder(points, faces, most):
    """完整的网格 → 从细到粗几档：[(最多差几米, 点, 三角形)]，没放大时的米。每粗一档至少少三成，差过 most 就不往下试。"""
    import fast_simplification
    made, pick, start = [(0., points, faces)], np.random.default_rng(0), spots(points, faces, np.random.default_rng(1))
    for ratio in RATIOS if most else ():
        want = max(MIN_FACES, round(len(faces) * ratio))
        if want > len(made[-1][2]) * .7:
            continue
        at, tri = fast_simplification.simplify(points, faces.astype(np.int32), target_count=want, agg=7)
        if not MIN_FACES <= len(tri) <= len(made[-1][2]) * .7:
            continue
        off = max(LEAST_M, away(start, at[tri]).max(), away(spots(at, tri, pick), points[faces]).max())
        if off > most:
            break
        made.append((max(float(off), made[-1][0]), at, tri))
    return made


BOX = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)]), \
    np.array([[0, 1, 2], [2, 1, 3], [4, 6, 5], [5, 6, 7], [0, 4, 1], [1, 4, 5], [2, 3, 6], [6, 3, 7], [0, 2, 4], [4, 2, 6], [1, 5, 3], [3, 5, 7]])


# ---- 摆在哪 ----

def pieces(arrays, names):
    """碰撞体 → (每样东西用哪个网格, 3×3, 位置, 是什么)，和用到的网格 {编号: (点, 三角形)}。盒子、胶囊也变成网格。"""
    solid = ~np.isin(arrays["layer"], colliders.IGNORED_LAYERS)
    matrix = arrays["matrix"].astype(np.float64)
    turn, move, mesh = matrix[:, :, :3].copy(), matrix[:, :, 3].copy(), arrays["mesh"].astype(np.int64)
    kind = np.full(len(mesh), m3.BUILDING, np.uint8)
    starts = [np.append(arrays[f"mesh_{part}_starts"], len(arrays[f"mesh_{rows}"])) for part, rows in (("vertex", "vertices"), ("triangle", "triangles"))]
    kinds, shapes = np.array([kind_of(name) for name in names], np.uint8), {}
    faced = np.diff(starts[1]) > 0
    for i in np.flatnonzero(solid):
        if arrays["kind"][i] == colliders.KIND_MESH:
            solid[i], kind[i] = faced[mesh[i]], kinds[mesh[i]]
            continue
        size = arrays["size"][i].astype(float) if arrays["kind"][i] == colliders.KIND_BOX else np.full(3, 2. * arrays["radius"][i])
        if arrays["kind"][i] == colliders.KIND_CAPSULE:                  # 一共就一个，当方柱子画
            size[arrays["direction"][i]] = max(size[0], arrays["height"][i])
        move[i] += turn[i] @ arrays["center"][i]
        turn[i] *= size
        mesh[i], solid[i] = len(names), (size > 0).all()
    for m in np.unique(mesh[solid]):
        if m == len(names):
            shapes[m] = BOX
        else:
            shapes[m] = arrays["mesh_vertices"][starts[0][m]:starts[0][m + 1]].astype(np.float64), arrays["mesh_triangles"][starts[1][m]:starts[1][m + 1]]
    mesh, turn, move, kind = mesh[solid], turn[solid], move[solid], kind[solid]
    same = np.round(np.column_stack([mesh, turn.reshape(-1, 9), move]), 3)                 # 一字不差叠在一起的留一个
    once = np.sort(np.unique(same, axis=0, return_index=True)[1])
    return mesh[once], turn[once], move[once], kind[once], shapes


def spins(turn):
    """3×3 → (四元数, 三个方向的大小)。照镜子的把第一个方向的大小记成负的。"""
    scale = np.linalg.norm(turn, axis=1)
    scale[:, 0] *= np.where(np.linalg.det(turn) < 0, -1, 1)
    r = turn / np.where(scale == 0, 1, scale)[:, None, :]
    xx, yy, zz = r[:, 0, 0], r[:, 1, 1], r[:, 2, 2]
    four = np.stack([1 + xx + yy + zz, 1 + xx - yy - zz, 1 - xx + yy - zz, 1 - xx - yy + zz], axis=1)
    a, b, c = r[:, 2, 1] - r[:, 1, 2], r[:, 0, 2] - r[:, 2, 0], r[:, 1, 0] - r[:, 0, 1]
    d, e, f = r[:, 0, 1] + r[:, 1, 0], r[:, 0, 2] + r[:, 2, 0], r[:, 1, 2] + r[:, 2, 1]
    ways = np.stack([np.stack([four[:, 0], a, b, c], 1), np.stack([a, four[:, 1], d, e], 1), np.stack([b, d, four[:, 2], f], 1), np.stack([c, e, f, four[:, 3]], 1)], axis=1)
    out = ways[np.arange(len(r)), four.argmax(axis=1)]                  # 挑最大的那一路算，数最稳
    out /= np.linalg.norm(out, axis=1, keepdims=True)
    return out * np.where(out[:, :1] < 0, -1, 1), scale


# ---- 洞底、水底 ----

def cave_floor(data, points, faces, keep):
    """能走的地方里，头顶 OVERHEAD_M 米以内有石头或者地形盖着的：每 FLOOR_M 米一格记下脚下多高。细的（树、墙边）不算。"""
    grid, table = data.ground, data.solids
    h, w = grid.values.shape
    clip = grid.x0, grid.z0, grid.x0 + w, grid.z0 + h
    near = (points[faces][:, :, 0].max(1) > clip[0]) & (points[faces][:, :, 0].min(1) < clip[2]) & (points[faces][:, :, 2].max(1) > clip[1]) & (points[faces][:, :, 2].min(1) < clip[3])
    x, y, z = colliders._mesh_points(points.astype(np.float64), faces[near].astype(np.int64), 1., clip).T
    i, j, ok = grid._index(x, z)
    ok[ok] = keep[j[ok], i[ok]]
    i, j, y = i[ok], j[ok], y[ok]
    earth = grid.values[j, i] * UNIT_M
    over = earth > y + m3.HEAD_M
    a, b = i + round(grid.x0 - table.x0), j + round(grid.z0 - table.z0)
    here = np.flatnonzero((a >= 0) & (b >= 0) & (a < table.nx) & (b < table.nz))
    at, end = (table.starts[a[here] * table.nz + b[here] + k] for k in (0, 1))
    while len(here):
        live = at < end
        here, at, end = here[live], at[live], end[live]
        over[here] |= (table.lo[at] < y[here] + OVERHEAD_M) & (table.hi[at] > y[here] + m3.HEAD_M)
        at = at + 1
    low = np.full(h * w, np.inf)
    np.minimum.at(low, j[over] * w + i[over], y[over])
    low = low.reshape(h, w)
    wide = cv2.dilate(cv2.morphologyEx(np.isfinite(low).astype(np.uint8), cv2.MORPH_OPEN, np.ones((4, 4), np.uint8)), np.ones((3, 3), np.uint8))
    low[np.isinf(low)] = 1e6
    low = cv2.erode(low.astype(np.float32), np.ones((3, 3), np.uint8))
    low[(wide == 0) | (low > 9e5)] = 1e6
    small = np.full((-(-h // 2) * 2, -(-w // 2) * 2), 1e6, np.float32)
    small[:h, :w] = low
    small = small.reshape(small.shape[0] // 2, 2, small.shape[1] // 2, 2).min(axis=(1, 3))
    return np.where(small > 9e5, NODATA, np.round(small / UNIT_M)).astype(np.int16)


def water_bed(data, terrain):
    """水有多深，十厘米一档，FLOOR_M 米一格。没有水的是 0。"""
    wet = data.flags & game_data.WATER > 0
    deep = np.where(wet & np.isfinite(terrain), data.ground.values * UNIT_M - terrain, 0)
    h, w = deep.shape
    wide = np.zeros((-(-h // 2) * 2, -(-w // 2) * 2), np.float32)
    wide[:h, :w] = deep
    mean = wide.reshape(wide.shape[0] // 2, 2, wide.shape[1] // 2, 2).mean(axis=(1, 3))
    return np.clip(np.round(mean * 10), 0, 255).astype(np.uint8)


# ---- 做包 ----

def build(region, harvest, out, data=None, edges=None, log=print):
    from tools.build_data_pack import play_area
    from tools.build_game_data import crop
    data = data or game_data.load(region, game_data.ROOT)
    if edges is None:
        from apmap.bsm.regions import load_game_boundary
        edges = load_game_boundary()
    harvest, scene, began = Path(harvest), SCENES[region], time.time()
    with np.load(harvest / "world/colliders_pc" / f"{scene}.npz", allow_pickle=False) as pack:
        arrays = {name: pack[name] for name in pack.files}
    names = next(row["mesh_names"] for row in json.loads((harvest / "world/colliders_pc.json").read_text(encoding="utf-8")) if row["scene"] == scene)
    keep = play_area(data, edges[region], REACH_M)
    with np.load(harvest / "world/dl_apd/repo/apc/nav_mesh" / f"{scene}.npz", allow_pickle=False) as pack:
        floor = cave_floor(data, pack["vertices"], pack["triangles"], keep)
    grid = data.ground
    h, w = grid.values.shape
    with np.load(harvest / "terrain" / f"{region}_terrain_1m.npz", allow_pickle=False) as pack:
        if str(pack["version"]) != data.version:
            raise ValueError(f"地形是 {pack['version']} 的，数据包是 {data.version} 的")
        bed = water_bed(data, crop(pack["h_max"], *pack["origin_xz"], (int(grid.x0), int(grid.z0), w, h)))
    mesh, turn, move, kind, shapes = pieces(arrays, names)

    # 只留红线里外够得着的；整个埋在地下、旁边又没有洞的不要
    low, high = (np.array([f(shapes[m][0][np.unique(shapes[m][1])], axis=0) if m in shapes else np.zeros(3) for m in range(len(names) + 1)]) for f in (np.min, np.max))
    half = np.einsum("nij,nj->ni", np.abs(turn), (high - low)[mesh] / 2)
    middle = np.einsum("nij,nj->ni", turn, (high + low)[mesh] / 2) + move
    cave = cv2.dilate(cv2.resize((floor > NODATA).astype(np.uint8), None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)[:h, :w], np.ones((9, 9), np.uint8))
    lowest = np.where(grid.values == NODATA, -1e4, grid.values * UNIT_M)
    use, buried = np.zeros(len(mesh), bool), 0
    for n in range(len(mesh)):
        (i0, j0), (i1, j1) = (np.floor(side[[0, 2]] - (grid.x0, grid.z0)).astype(int) for side in (middle[n] - half[n], middle[n] + half[n]))
        box = slice(max(0, j0), max(0, j1 + 1)), slice(max(0, i0), max(0, i1 + 1))
        if keep[box].any():
            use[n] = cave[box].any() or middle[n, 1] + half[n, 1] > lowest[box].min() - .3
            buried += not use[n]
    log(f"{region}：摆着 {len(mesh)} 样，红线里外够得着的 {use.sum() + buried} 样，其中整个埋在地下的 {buried} 样不要")
    mesh, turn, move, kind, middle, half = (part[use] for part in (mesh, turn, move, kind, middle, half))
    spin, scale = spins(turn)
    side = max(-(-n // m3.BLOCK_M) for n in (h, w))
    code = m3.morton(*(np.clip((middle[:, k] - start) // m3.BLOCK_M, 0, side - 1).astype(np.int64) for k, start in ((0, grid.x0), (2, grid.z0))))
    order = np.lexsort((mesh, code))
    mesh, spin, scale, move, kind, code, half = (part[order] for part in (mesh, spin, scale, move, kind, code, half))

    used, mesh = np.unique(mesh, return_inverse=True)
    big, wide = np.abs(scale).max(axis=1), 2 * half.max(axis=1)
    rows = {name: [] for name in ("rungs", "off", "fine", "low", "high", "points", "faces", "corners", "steps")}
    whole = 0
    for n, m in enumerate(used):
        mine = mesh == n
        fine = .01 / big[mine].max()
        base, faces = tidy(*shapes[m], fine)
        whole += len(faces) * int(mine.sum())
        # 每样东西画在每一档时最多能差多少；用不到的粗细不留
        spare = {m3.OFF_M[level] / size for level in range(1, m3.LEVELS) for size in np.unique(big[mine & (wide >= m3.SMALL_M[level])])}
        steps = ladder(base * fine, faces, max(spare, default=0))
        need = {0} | {max(k for k, row in enumerate(steps) if row[0] <= most) for most in spare}
        rows["rungs"].append(len(need))
        for k in sorted(need):
            off, at, faces = steps[k]
            unit = max(fine, off / 8)
            at, faces = tidy(at, np.asarray(faces), unit)
            codes, sort = m3.pack_faces(linked(faces))
            at = at[sort]
            rows["off"].append(off), rows["fine"].append(unit), rows["points"].append(len(at)), rows["faces"].append(len(faces))
            rows["corners"].append(codes), rows["steps"].append(np.diff(at, axis=0, prepend=at[:1])), rows["low"].append(at[0] * unit if len(at) else np.zeros(3))
            if k == 0:
                rows["high"].append([at.min(axis=0) * unit, at.max(axis=0) * unit] if len(at) else np.zeros((2, 3)))      # 有几个网格本来就是压扁的一条线
    corners, steps = np.concatenate(rows["corners"]), np.concatenate(rows["steps"])
    if corners.max() > 65535 or np.abs(steps).max() >= 1 << 22:
        raise ValueError("有个网格大得记不下")
    note = {"format": m3.FORMAT, "version": data.version, "region": region, "x0": grid.x0, "z0": grid.z0, "shape": [h, w],
            "things": len(mesh), "meshes": len(used), "faces": int(np.sum(rows["faces"])), "placed": whole}
    box = np.array(rows["high"])
    pack = {"note": np.array(json.dumps(note)), "rungs": np.array(rows["rungs"], np.uint8), "off": np.array(rows["off"], np.float32),
            "fine": np.array(rows["fine"], np.float64), "start": np.array(rows["low"], np.float64), "low": box[:, 0], "high": box[:, 1],
            "points": np.array(rows["points"], np.uint32), "faces": np.array(rows["faces"], np.uint32),
            "corners": np.concatenate([corners & 255, corners >> 8]).astype(np.uint8), "steps": m3.planes(steps.T, 3),
            "mesh": mesh.astype(np.uint16), "kind": kind, "spin": m3.planes(np.round(spin * m3.SPIN).T, 2), "scale": scale.astype(np.float32).T.ravel(),
            "move": m3.planes(np.diff(np.round(move / m3.UNIT_M), axis=0, prepend=0).T, 3), "code": np.diff(code, prepend=0).astype(np.uint32),
            "floor": floor, "bed": bed}
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{region}-map3d.npz"
    sizes = write(path, pack)
    log(f"{region}：{len(mesh)} 样东西、{len(used)} 种网格；画全了 {whole} 个三角形，存下来 {note['faces']} 个。"
        f"{path.name} {path.stat().st_size / 1e6:.2f} MB，用时 {time.time() - began:.0f} 秒")
    log("  " + "，".join(f"{name} {size / 1e3:.0f}K" for name, size in sorted(sizes.items(), key=lambda row: -row[1])))
    return path


def write(path, pack):
    """写成 np.load 能直接读的 npz，用 LZMA 压。时间写死：同样的数据做出来一个字节都不差。"""
    draft = path.with_suffix(".tmp")
    with zipfile.ZipFile(draft, "w") as box:
        for name, values in pack.items():
            raw, info = io.BytesIO(), zipfile.ZipInfo(f"{name}.npy", (1980, 1, 1, 0, 0, 0))
            np.lib.format.write_array(raw, np.asarray(values, order="C"), allow_pickle=False)
            info.compress_type = zipfile.ZIP_LZMA
            box.writestr(info, raw.getvalue())
        sizes = {info.filename[:-4]: info.compress_size for info in box.infolist()}
    os.replace(draft, path)
    return sizes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", required=True, help="解包产物目录")
    parser.add_argument("--out", required=True, help="放哪个文件夹")
    parser.add_argument("--data", default=str(game_data.ROOT), help="本机数据包放在哪")
    parser.add_argument("--region", action="append", choices=sorted(SCENES), help="只做一张图")
    args = parser.parse_args()
    for region in args.region or SCENES:
        build(region, args.harvest, args.out, game_data.load(region, args.data))
