"""从解包的表和随包的点位里挑出每日宝箱以外的宝箱，写成随包的 assets/world_chests.json。

用法（只读解包产物和随包资料，不读游戏目录、不发按键，几秒跑完）：
    .venv/Scripts/python.exe -X utf8 tools/build_world_chests.py --harvest harvest
换了游戏版本以后，和 build_chests.py 一起再跑一次。原来有、现在没有的，打印出来就停下，不写文件：用户标过的认的是编号，
改了号的先写进旧文件的 was（旧编号: 新编号），真没了的从旧文件里删掉那一行，再跑。读取方是 src/kibo/world_chests.py，约定见 docs/spec/world-chests.md。
"""
from __future__ import annotations

import argparse
from functools import lru_cache
import json
from math import dist, isnan
import os
from pathlib import Path
import re
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]
from apmap.bsm import poi  # noqa: E402
from src.kibo import susu, world_chests  # noqa: E402
from src.kibo.world_chests import BOX, CHAIN, CONSOLE, CRYSTAL  # noqa: E402

HARVEST, TABLES = Path("harvest"), "tables/local/tables"
VERSION = "35614636"             # 解包的是哪一版，产物里没有写。换了版本改这里
SITE, MIMIC, CHAINED = 101, 52, 50034        # world_spawner 的 objectType：一处玩法、宝箱怪；带锁链的那种箱子的编号
QUEST, WUMI = 7, 31              # playable 的 type：任务里的；深藏器中·乌咪（表里没列箱子，奖励和金箱同一档，照样算）
FAR_M, HIGH_M, UNDER_M = 30, 15, -5          # 箱子离起点这么远才标；图上那个点比地面高、低这么多才说
BARRIERS = {3600014: (3600002, 3600015), 3600023: (1500127,), 3600027: (1500128,), 3600038: (3600047, 3600042),
            3600761: (1500129, 3600770, 3600771, 3600109)}      # 能量屏障的控制装置 → 箱子在它后面的。照坐标推断，表里没有连着


def _table(harvest, name):
    """一张表，{编号: 行}，名字已经换成中文。"""
    data = json.loads((Path(harvest) / TABLES / f"{name}.json").read_text(encoding="utf-8"))
    words, columns = (data.get("texts") or {}).get("zh-CN", {}), [one["name"] for one in data.get("columns", ()) if one["text"]]
    return {row["id"]: row | {column: words.get(str(row[column]), row[column]) for column in columns} for row in data["rows"]}


def _at(text):
    return [float(value) for value in text.split("|")]


@lru_cache(maxsize=1)
def archive():
    """随包的另一份点位：{(场景, 那一处): {箱子在玩法里排第几: (箱子是哪一种, 坐标)}}。有些玩法的箱子在哪只有它写着。"""
    found = {}
    for region, name in poi.FILES.items():
        scene = next(scene for scene, one in susu.REGIONS.items() if one == region)
        for point in poi.decode(ROOT / "apmap/maps/poi" / name)["points"]:
            raw = point["raw"]
            if point["categoryLabel"] == "宝箱" and raw.get("slot") is not None:
                found.setdefault((scene, raw.get("parentId") or raw["id"]), {})[raw["slot"]] = int(raw["spawnerId"]), point["xyz"]
    return found


def _need(text, tasks):
    """「做到任务「…」」。认不出的条件报错：漏说一样，用户会白跑一趟。"""
    kind, value, *_ = text.split("#")
    if kind == "2004":
        return f"星识等级到 {value} 级"
    return {"12045": "做到任务「{}」", "2007": "做完任务「{}」"}[kind].format(tasks[int(value)]["name"])


def _over(harvest, scene, at):
    """比地面高几米。差得不多、没有地形的是 0。"""
    if (ground := _ground(harvest, scene)) is None:
        return 0
    height, x0, z0, step = ground
    i, j = int((at[0] - x0) // step), int((at[2] - z0) // step)
    low = float(height[i, j]) if 0 <= i < height.shape[0] and 0 <= j < height.shape[1] else float("nan")
    over = 0 if isnan(low) else round(at[1] - low)
    return over if over >= HIGH_M or over <= UNDER_M else 0


@lru_cache(maxsize=4)
def _ground(harvest, scene):
    path = Path(harvest) / f"world/terrain_pc/{scene}.npz"
    if not path.is_file():
        return None
    with np.load(path) as data:
        return data["height"], float(data["x0"]), float(data["z0"]), float(data["res"])


def rows(harvest: Path) -> list[list]:
    """[[编号, 有哪几个箱子, 高几米, [要先做到的], [[哪一样, x, 高, z], …]], …]，照编号排。任务里的不收：会让人白跑。"""
    kinds, sites, tasks = (_table(harvest, name) for name in ("world_spawner", "playable", "task"))
    chests = {id: str(row["name"])[0] for id, row in kinds.items() if "宝箱" in str(row["name"]) and row["objectType"] != MIMIC}      # 名字头一个字就是哪一种
    found = []
    for scene in susu.REGIONS:
        world = _table(harvest, f"worldmap_{scene}")
        behind = {chest: control for control, chests_ in BARRIERS.items() for chest in chests_} if scene == 100 else {}

        def group(id):
            """和它连在一起的：晶石和锁链、晶石和控制装置靠同一个 event 号。"""
            event = re.search(r"event_\d+_\d+", world[id]["expandParams"])
            return [_at(row["position"]) for row in world.values() if event and row["id"] != id and event[0] in row["expandParams"]]
        for id, row in world.items():
            kind = kinds.get(row["spawnerId"], {})
            if row["isstory"] or row["initStatus"] or not row["position"]:
                continue
            at, boxes, stops = _at(row["position"]), {}, []
            if row["spawnerId"] in chests:
                boxes = {0: (row["spawnerId"], at)}
                stops = [[CHAIN, *one] for one in group(id)] if row["spawnerId"] == CHAINED else []
            elif kind.get("objectType") == SITE and (site := sites.get(row["expandId"])) and site["type"] != QUEST:
                for one in filter(None, site["objectAoiRanges"].split("|")):
                    slot, which, *off = one.split("#")
                    if int(which) in chests:
                        boxes[int(slot)] = int(which), [a + float(b) for a, b in zip(at, off)]
                for slot, (which, xyz) in archive().get((scene, id), {}).items():
                    if slot not in boxes or dist(boxes[slot][1], xyz) > .3:          # 这一处转过方向的，表里的偏移没算进去
                        boxes[slot] = which, xyz
                if not boxes and not (site["type"] == WUMI and site["statusReward"]):
                    continue
            else:
                continue
            if id in behind:
                stops += [[CRYSTAL, *one] for one in group(behind[id])] + [[CONSOLE, *_at(world[behind[id]]["position"])]]
            first = boxes[min(boxes)][1] if boxes else at
            if dist(first[::2], at[::2]) >= FAR_M:
                stops.append([BOX, *first])
            found.append([f"{scene}:{id}", "".join(sorted((chests[which] for which, _ in boxes.values()), key="木铁金神".index)), _over(harvest, scene, at),
                          [_need(one, tasks) for one in filter(None, row["appearCond"].split("|"))],
                          [[what, *(round(value, 1) for value in xyz)] for what, *xyz in stops]])
    return sorted(found, key=lambda row: tuple(map(int, row[0].split(":"))))


def gone(old: dict, new: list) -> list[str]:
    """旧文件里有、新的里没有、was 也没接上的。"""
    now, was = {row[0] for row in new}, old.get("was", {})
    return [row[0] for row in old.get("places", ()) if row[0] not in now and was.get(row[0]) not in now]


def build(harvest: Path, out: Path = world_chests.SHIPPED) -> str:
    """写好了返回空的，不能写返回为什么。"""
    old, new = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}, rows(harvest)
    if lost := gone(old, new):
        return f"原来有、现在没有的 {len(lost)} 处：{'、'.join(lost)}。改了号的写进 was，真没了的从旧文件里删掉，再跑一次"
    on_map = {world_chests.id_of(point.sid): point.sub for point in susu.load().points}
    if odd := [row[0] for row in new if on_map.get(row[0]) not in world_chests.KINDS]:
        return f"地图点位里没有，或者没写怎么开的 {len(odd)} 处：{'、'.join(odd)}"
    text = json.dumps({"schema": world_chests.SCHEMA, "data": VERSION, "was": old.get("was", {})}, ensure_ascii=False, separators=(",", ":"))[:-1]
    draft = out.with_suffix(".tmp")
    draft.write_text(text + ',"places":[\n' + ",\n".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in new) + "]}\n",
                     encoding="utf-8", newline="\n")
    os.replace(draft, out)
    return ""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", type=Path, default=HARVEST, help="解包产物目录")
    if why := build(parser.parse_args().harvest):
        sys.exit(why)
    print(f"{world_chests.SHIPPED}：{len(json.loads(world_chests.SHIPPED.read_text(encoding='utf-8'))['places'])} 处")


if __name__ == "__main__":
    main()
