"""从上面下不去的蛋巢、宝箱，从旁边哪一面能平着飞进去：照原始碰撞三角面算，写成随包的 assets/side_ways.json。

用法（只读解包产物和本机数据包，不读游戏目录、不发按键；一处三四秒，一共两分钟左右，单线程）：
    .venv/Scripts/python.exe -X utf8 tools/build_side_ways.py --harvest harvest
可以分几次：后面加编号就只重算那几处，别的照旧。先跑 build_nest_shut.py、build_chests.py，这里只算它们说从上面下不去的。
换了游戏版本要重做一份。读取方是 src/kibo/side_way.py，怎么算的见 docs/spec/eggs.md「从旁边进去」。
高度说的都是人的脚。随包的碰撞体粗一层，凹进去的地方是填实的，所以要三角面，只有开发机有。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")
import cv2  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap"), str(ROOT / "tools")]
import landing  # noqa: E402
from build_chests import SCENES  # noqa: E402
from src.kibo import boss_territory, chest_book, chest_pick, egg_sightings, game_data, no_go, side_way, susu  # noqa: E402
from src.kibo.game_data import WATER  # noqa: E402
from src.kibo.sweep_store import region_index  # noqa: E402

H = .5                                      # 一格多大（米）
WIDE, LOW, HIGH = 46., 14., 42.             # 往四面、往下、往上看多远
TALL = 3.                                   # 骑着的时候从脚到坐骑背，照画面估的
RADII = 1., 1.5, 2., 2.5, 3., 4., 5.        # 身子半径；1 米是量过的（docs/spec/exact-terrain-flight.md）
FAR, LEAST_M = 40., 20.                     # 那条线最长看这么远；至少通这么远才算
RISES = 0., 2., 4.                          # 起点比停的地方高多少。再高要斜着往下扎，不会
EASY_M = 2.                                 # 高出这么多以内算平着进，先挑
FRONT_M, LAST_M = 4., 2.                    # 前面一段、最后三米至少多宽
NEAR_M, LEVEL_M = 2.5, 1.                   # 停在目标旁边这么近；掉下去踩到的面和目标差不到这么多
START_M, ROOM_M = 16., 1.5                  # 起点至少离停的地方这么远，前后这么远头上都空着
STEADY, OFF_M = .9, .8                      # 停的地方偏出去这么多米上下，也要有这么多成落得住、走得到箱子跟前。只对宝箱：蛋的那几行没查过
SAG_M, NEARLY_M = 1., 6.                    # 最后这么远，人低这么多也不能蹭到栏杆、墙头：高低差一米多就不再对了，推算自己也差一米上下。撞住的时候离停的地方不到 4 米就在那里下（side_way.ENOUGH_M），栏杆外面就是空的。也只对宝箱


class Mesh:
    """原始碰撞三角面。"""

    def __init__(self, folder, scene):
        data = np.load(folder / f"{scene}.npz")
        self.kind, self.matrix, self.mesh, self.layer = data["kind"], data["matrix"].astype(np.float64), data["mesh"], data["layer"]
        self.center, self.size = data["center"], data["size"]
        self.points, self.trios = data["mesh_vertices"].astype(np.float64), data["mesh_triangles"]
        self.point_at, self.trio_at = np.append(data["mesh_vertex_starts"], len(self.points)), np.append(data["mesh_triangle_starts"], len(self.trios))
        low, high = np.zeros((len(self.point_at) - 1, 3)), np.zeros((len(self.point_at) - 1, 3))
        for i, (a, b) in enumerate(zip(self.point_at, self.point_at[1:])):
            if b > a:
                low[i], high[i] = self.points[a:b].min(0), self.points[a:b].max(0)
        box = (self.kind == 0)[:, None]
        middle = np.where(box, self.center, (low[self.mesh] + high[self.mesh]) / 2)
        half = np.where(box, self.size / 2, (high[self.mesh] - low[self.mesh]) / 2)
        self.middle = np.einsum("nij,nj->ni", self.matrix[:, :, :3], middle) + self.matrix[:, :, 3]
        self.half = np.einsum("nij,nj->ni", np.abs(self.matrix[:, :, :3]), half)

    def faces(self, low, high):
        """碰得到这个盒子的三角面：(几片, 三个角, 世界 x 高 z)。"""
        corners = np.array([[x, y, z] for x in (-.5, .5) for y in (-.5, .5) for z in (-.5, .5)])
        sides = np.array([(0, 1, 3), (0, 3, 2), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 3, 7), (1, 7, 5)])
        near = np.nonzero((self.middle + self.half >= low).all(1) & (self.middle - self.half <= high).all(1) & (self.layer != 24) & np.isin(self.kind, (0, 2)))[0]
        found = []
        for i in near:
            m = self.mesh[i]
            points, trios = ((corners * self.size[i] + self.center[i], sides) if self.kind[i] == 0 else
                             (self.points[self.point_at[m]:self.point_at[m + 1]], self.trios[self.trio_at[m]:self.trio_at[m + 1]]))
            found.append((points @ self.matrix[i, :, :3].T + self.matrix[i, :, 3])[trios])
        faces = np.concatenate([np.zeros((0, 3, 3)), *found])
        return faces[(faces.max(1) >= low).all(1) & (faces.min(1) <= high).all(1)]

    def inside(self, low, high):
        """盒子里的碰撞面，隔 0.35 米一个点。"""
        faces = self.faces(low, high)
        cuts = np.ceil(np.maximum.reduce([np.linalg.norm(faces[:, a] - faces[:, b], axis=1) for a, b in ((0, 1), (1, 2), (2, 0))]) / .35).astype(int).clip(1, 1500)
        out = [np.zeros((0, 3))]
        for k in np.unique(cuts):
            u, v = np.meshgrid(np.arange(k + 1), np.arange(k + 1), indexing="ij")
            u, v = (one[u + v <= k] / k for one in (u, v))
            batch, step = faces[cuts == k], max(1, 2_000_000 // len(u))
            for a in range(0, len(batch), step):
                part = batch[a:a + step]
                points = (part[:, None, 0] * (1 - u - v)[None, :, None] + part[:, None, 1] * u[None, :, None] + part[:, None, 2] * v[None, :, None]).reshape(-1, 3)
                out.append(points[(points >= low).all(1) & (points < high).all(1)])
        return np.concatenate(out)


def world(harvest, scene):
    """一张图的 (碰撞三角面, (地形高度, 左下角 x, z))。"""
    raw = np.load(harvest / "world" / "terrain_pc" / f"{scene}.npz")
    return Mesh(harvest / "world" / "colliders_pc", scene), (raw["height"], float(raw["x0"]), float(raw["z0"]))


def solid(mesh, data, terrain, at):
    """at 周围哪里有东西：[东, 北, 上] 半米一格，和左下角。"""
    side, tall = int(2 * WIDE / H), int((LOW + HIGH) / H)
    low = np.array([at[0] - WIDE, at[1] - LOW, at[2] - WIDE])
    high = low + np.array([side, tall, side]) * H
    x, z = (one.ravel() for one in np.meshgrid(*(low[k] + (np.arange(side) + .5) * H for k in (0, 2)), indexing="ij"))
    base = data.ground.sample(x, z)                                 # 地形和水面，1 米一格取最高
    heights, x0, z0 = terrain                                       # 陡的地方照格心的地形
    i, j = np.floor(x - x0).astype(int), np.floor(z - z0).astype(int)
    ok, fine = (i >= 0) & (j >= 0) & (i < heights.shape[0]) & (j < heights.shape[1]), np.full(len(x), np.nan)
    fine[ok] = heights[i[ok], j[ok]]
    i, j, ok = data.surface._index(x, z)
    wet = np.zeros(len(x), bool)
    wet[ok] = data.flags[j[ok], i[ok]] & WATER > 0
    base = np.where(wet | ~np.isfinite(fine), base, fine)
    full = (np.nan_to_num(base, nan=-1e4).reshape(side, side)[:, :, None] > low[1] + (np.arange(tall) + .5) * H).astype(np.uint8)
    points = mesh.inside(low, high)
    cell = np.floor((points - low) / H).astype(int).clip(0, [side - 1, tall - 1, side - 1])
    full[cell[:, 0], cell[:, 2], cell[:, 1]] = 1
    return full, low


def fits(full, radius):
    """脚放在这一格，身子（圆柱）碰不碰得到东西，碰不到是真。"""
    up = np.zeros_like(full)
    for k in range(int(TALL / H)):
        up[:, :, :full.shape[2] - k] |= full[:, :, k:]
    reach = np.arange(-round(radius / H), round(radius / H) + 1) * H
    disc = (np.hypot(*np.meshgrid(reach, reach)) <= radius + .01).astype(np.uint8)
    return cv2.merge([cv2.dilate(up[:, :, k].copy(), disc, borderValue=0) for k in range(up.shape[2])]) == 0


def scan(full, low, at, aside, shut, steady=None):
    """每个方向最宽的一条直路：[{way, wide, end, far, rise, start, stop}]。aside：最好停在目标旁边几米。shut(东, 北) 说这一点去不去得。
    steady(东, 北, 高)：停在这里下坐骑，落不落得稳。给了的，进去的最后几米低一点（SAG_M）也不能碰到东西；不给两样都不管。"""
    free = {radius: fits(full, radius) for radius in RADII}
    sky = {radius: np.logical_and.accumulate(free[radius][:, :, ::-1], 2)[:, :, ::-1] for radius in (1.5, 2.)}       # 头上一直到顶都空着
    side, tall = full.shape[0], full.shape[2]
    middle = [int((at[k] - low[k]) // H) for k in (0, 2, 1)]
    stops = []
    for a in range(middle[0] - 5, middle[0] + 6):
        for b in range(middle[1] - 5, middle[1] + 6):
            east, north = (a + .5) * H + low[0] - at[0], (b + .5) * H + low[2] - at[2]
            under = np.nonzero(full[a, b, :middle[2] + 3])[0]
            if math.hypot(east, north) > NEAR_M or not len(under) or abs((under[-1] + 1) * H + low[1] - at[1]) > LEVEL_M:
                continue
            roof = next(iter(np.nonzero(full[a, b, under[-1] + 1:])[0]), tall) + under[-1] + 1            # 人直直落下去，先踩到的得是那层地：中间隔着棚子就落在棚顶上了
            for k in range(middle[2], min(tall, middle[2] + 8, roof)):
                if room := max((radius for radius in RADII if free[radius][a, b, k]), default=0):
                    high, off = (k - middle[2]) * H, math.hypot(east, north)
                    if steady and not steady(east, north, high):
                        continue
                    # 别处都停不了才停的：太低了，坐骑会压着蛋、窝边、箱子，被顶到一旁；紧挨着棚子边，定位差一点就落到棚顶上
                    late = high < (1. if aside else 1.5), bool(full[a - 1:a + 2, b - 1:b + 2, middle[2] + 3:k].any())
                    stops.append(((late, abs(off - aside) > .6, -min(room, 1.5), abs(off - aside), abs(high - 1.5)), (a, b, k), (east, north, high)))
    along, best = np.arange(0, FAR + .1, H), {}
    for order, (a, b, k), stop in sorted(stops)[:60]:
        for way in range(0, 360, 10):
            east, north = math.sin(math.radians(way)), math.cos(math.radians(way))
            for rise in RISES:
                i, j = (a + .5 + along * east / H).astype(int), (b + .5 + along * north / H).astype(int)
                up = np.minimum((k + .5 + rise * np.minimum(1., along / side_way.RAMP_M) / H).astype(int), tall - 1)
                for radius in RADII[::-1]:
                    line = free[radius][i, j, up].copy()
                    line[:7] |= free[RADII[0]][i[:7], j[:7], up[:7]]           # 最后三米旁边就是墙也正常，单另看多宽
                    far = len(along) if line.all() else int(line.argmin())
                    clear = sky[min(2., max(1.5, radius))][i[:far], j[:far], up[:far]]
                    start = next((n for n in range(int(START_M / H), far - int(ROOM_M / H)) if clear[n - int(ROOM_M / H):n + int(ROOM_M / H) + 1].all()), None)
                    if start is None or far * H < LEAST_M or 2 * radius < FRONT_M:
                        continue
                    sag = np.maximum(up[:int(NEARLY_M / H) + 1] - int(SAG_M / H), 0)
                    if steady and not free[RADII[0]][i[:len(sag)], j[:len(sag)], sag].all():
                        break                                  # 再窄也一样，看的是最细的身子
                    last = 2 * max(one for one in RADII if free[one][i[:7], j[:7], up[:7]].all())
                    row = dict(way=way, wide=2 * radius, end=last, far=far * H, rise=rise, start=along[start], stop=stop, late=order[0])
                    score = order[0], rise > EASY_M, not aside and math.ceil(math.hypot(*stop[:2])), -row["wide"], -min(last, 5.), rise
                    if last >= LAST_M and (way not in best or score < best[way][0]) and not any(
                            shut(stop[0] + metres * east, stop[1] + metres * north) for metres in np.arange(0, row["start"] + 1, 3)):
                        best[way] = score, row
                    break
    return [row for _, row in best.values()]


def ways_in(full, low, at, aside, shut, steady):
    """先只要停下来落得稳的（101001 停在栏杆外面，底下 60 米空着，进去了也必掉）。一面都不剩的照旧不看这一条：不能因此变回「去不了」。返回 (每个方向, 落不落得稳)。"""
    rows = scan(full, low, at, aside, shut, steady)
    return (rows, True) if rows or not steady else (scan(full, low, at, aside, shut), False)


def choose(rows, aside):
    """挑一面：两边都还有余地的、最后三米宽的、平着进的先。"""
    ways = {row["way"] for row in rows}

    def room(way):
        return next((n for n in range(9) if not {(way + 10 * (n + 1)) % 360, (way - 10 * (n + 1)) % 360} <= ways), 9)
    return min(rows, default=None, key=lambda row: (row["late"], row["rise"] > EASY_M, not aside and math.ceil(math.hypot(*row["stop"][:2])), -min(room(row["way"]), 2),
                                                    -min(row["end"], 5.), -row["wide"], -room(row["way"]), row["rise"], math.hypot(*row["stop"][:2])))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", type=Path, required=True, help="解包产物目录")
    parser.add_argument("--packs", type=Path, default=game_data.ROOT, help="数据包放在哪个文件夹")
    parser.add_argument("only", nargs="*", type=int, help="只重算这几处的编号")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    no_go.CONFIG = no_go.BUNDLED                                    # 这台电脑自己改过的禁飞区不算
    out, eggs, boxes = side_way.SHIPPED, json.loads(egg_sightings.SHIPPED.read_text(encoding="utf-8")), json.loads(chest_book.SHIPPED.read_text(encoding="utf-8"))
    kept = json.loads(out.read_text(encoding="utf-8")) if args.only else {}
    if len({eggs["data"], boxes["data"], kept.get("data", eggs["data"])}) != 1:
        parser.error("几张表不是同一版地形的，先把前面两张重做")
    found = {region: dict(kept.get(region, {})) for region in SCENES}
    for region, scene in SCENES.items():
        data = game_data.load(region, args.packs)
        if data is None or data.version != eggs["data"]:
            parser.error("本机没有这一版的数据包，先跑 tools/build_game_data.py")
        folder = next(folder for version, folder, _ in game_data.packages(args.packs) if str(version) == data.version)
        nests = json.loads((folder / "nests.json").read_text(encoding="utf-8"))[region]
        rows = [(row["id"], (row["x"], row["y"], row["z"]), 0.) for row in nests if str(row["id"]) in eggs[region]["shut"]]
        rows += [(row[0], tuple(row[2:5]), 1.4) for row in boxes[region]["spots"] if row[6] in chest_pick.SHUT]
        rows = [row for row in rows if not args.only or row[0] in args.only]
        if not rows:
            continue
        zones, bosses = no_go.zones(region, data.scale, True, True), [((p.x, p.y), boss_territory.DEFAULT_M / data.scale)
                                                          for p in region_index(susu.load(), region).points if p.category == "地区首领"]
        mesh, terrain = world(args.harvest, scene)
        for id, at, aside in rows:
            shut = lambda east, north: chest_pick._shut(data.pixel(at[0] + east, at[2] + north), zones, bosses)
            land = landing.around(mesh, terrain, at) if aside else None
            open_ways, steady = ways_in(*solid(mesh, data, terrain, at), at, aside, shut, land and (lambda *stop: land.share(*stop, OFF_M) >= STEADY))
            row = choose(open_ways, aside)
            found[region].pop(str(id), None)
            if row is None:
                print(f"{region} {id}：没有一面进得去", flush=True)
                continue
            if not steady:
                print(f"{region} {id}：停在哪一面都不太落得住，照旧用原来那样挑出来的", flush=True)
            found[region][str(id)] = [row["way"], *(round(float(value), 2) for value in (row["start"], row["rise"], *row["stop"]))]
            print(f"{region} {id}：{row['way']} 度，从 {row['start']:.0f} 米外、高 {row['rise']:.0f} 米开始，前面宽 {row['wide']:.0f} 米、最后三米宽 {row['end']:.0f} 米，"
                  f"停在旁边 {math.hypot(*row['stop'][:2]):.1f} 米、上面 {row['stop'][2]} 米", flush=True)
    text = ",\n".join(['"schema": 1', f'"data": {json.dumps(eggs["data"])}'] + [
        f'"{region}": {{\n' + ",\n".join(f'"{id}": {json.dumps(rows[id])}' for id in sorted(rows)) + "}" for region, rows in found.items()])
    draft = out.with_suffix(".tmp")
    draft.write_text("{" + text + "}\n", encoding="utf-8", newline="\n")
    os.replace(draft, out)
    print(f"{out}：" + "，".join(f"{region} {len(rows)} 处" for region, rows in found.items()))


if __name__ == "__main__":
    main()
