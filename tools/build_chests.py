"""从解包的表里挑出每天轮换的宝箱在哪，照本机地形看哪几处去得了，写成随包的 assets/chests.json。

用法（只读解包产物和本机数据包，不读游戏目录、不发按键，游戏开不开都行）：
    .venv/Scripts/python.exe -X utf8 tools/build_chests.py --harvest harvest
只有编号和位置，不收掉落、不收名字。换了游戏版本、重做数据包以后要再跑一次。读取方是 src/kibo/chest_book.py，约定见 docs/spec/chests.md。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]
from src.kibo import boss_territory, chest_book, chest_pick, game_data, no_go, susu  # noqa: E402
from src.kibo.exact_ground import ExactGround  # noqa: E402
from src.kibo.sweep_store import region_index  # noqa: E402

HARVEST, TABLES = Path("harvest"), "tables/local/tables"
SCENES = {"xysg": 100, "fls": 101}
DAILY = "2|4"                    # 刷新周期：每天凌晨 4 点
BOX, MIMIC = 33, 52              # world_spawner 的 objectType：宝箱、装成宝箱的宝箱怪
LOOK_FIRST = (100704, 100902, 100908, 101004)     # 照碰撞体像是裹在石头里。飞到上空看过、其实去得了的，从这里去掉再重做一份
OPEN = (100703, 100804)          # 碰撞体说裹在石头里，照原始三角面是敞着的（2026-12-26，还没实机）


def chests(harvest):
    """{图: {"groups": {组: 每天几个}, "spots": [[编号, 组, x, 高, z, 哪一种], …]}}。"""
    def rows(name):
        return json.loads((Path(harvest) / TABLES / f"{name}.json").read_text(encoding="utf-8"))["rows"]

    groups = {row["id"]: row["rebornQuantity"] for row in rows("world_reborn_group") if row["rebornCycle"] == DAILY and row["rebornQuantity"]}
    actions = {row["id"]: row["actionList"] for row in rows("world_reborn_action")}
    types = {row["id"]: row["objectType"] for row in rows("world_spawner")}
    found = {region: {"groups": {}, "spots": []} for region in SCENES}
    for row in rows("world_reborn_pos"):
        region = next((region for region, scene in SCENES.items() if scene == row["sceneId"]), None)
        if region is None or row["groupId"] not in groups:           # 组表里没有的是废数据
            continue
        kinds = {types.get(int(one.split("#")[1])) for level in row["worldDiffRule"].split("|")
                 for one in actions.get(int(level.split("#")[1]), "0#0").split("|")}
        if not kinds <= {BOX, MIMIC}:
            continue
        kind = chest_book.SURE if kinds == {BOX} else chest_book.MIMIC_ONLY if kinds == {MIMIC} else chest_book.MAYBE
        found[region]["groups"][row["groupId"]] = groups[row["groupId"]]
        found[region]["spots"].append([row["id"], row["groupId"], *(round(float(v), 3) for v in row["position"].split("|")), kind])
    for one in found.values():
        one["spots"].sort()
    return found


def ground(data):
    """只问踩在哪、头顶有什么，用不着飞行那几张大表。"""
    return ExactGround(data, 15., None, needs=(), lows=())


def judge(region, data, rows):
    """每一行后面添上为什么去不了、有没有路跑。首领圈按没去过的算：在这台电脑上学到的半径不进随包的文件。"""
    land = ground(data)
    shut = no_go.zones(region, land.scale, True)
    bosses = [((p.x, p.y), boss_territory.DEFAULT_M / land.scale) for p in region_index(susu.load(), region).points if p.category == "地区首领"]
    told = []
    for id, group, x, high, z, kind in rows:
        px, py = data.pixel(x, z)
        spot = SimpleNamespace(x=px, y=py, height=high, closed=chest_pick.WRAPPED if id in LOOK_FIRST else "")
        told.append([id, group, x, high, z, kind, chest_pick.closed(land, spot, shut, bosses), int(bool(chest_pick.ways(land, spot, shut, bosses)))])
        if not told[-1][6] and id not in OPEN and chest_pick.wrapped(land, spot):
            print(f"{id}：照碰撞体像是裹在石头里，却没写进 LOOK_FIRST。没看过画面的话加上再跑一次")
    return told


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", type=Path, required=True, help="解包产物目录")
    parser.add_argument("--packs", type=Path, default=game_data.ROOT, help="数据包放在哪个文件夹")
    args = parser.parse_args()
    no_go.CONFIG = no_go.BUNDLED                                     # 这台电脑自己改过的禁飞区不算
    found, versions = chests(args.harvest), set()
    for region, one in found.items():
        data = game_data.load(region, args.packs)
        if data is None:
            parser.error("本机没有数据包，先跑 tools/build_game_data.py")
        versions.add(data.version)
        one["spots"] = judge(region, data, one["spots"])
    row = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    text = ",\n".join([f'"schema": {chest_book.SCHEMA}', f'"data": {row(max(versions))}'] + [
        f'"{region}": {{"groups": {row(one["groups"])}, "spots": [\n' + ",\n".join(map(row, one["spots"])) + "]}" for region, one in found.items()])
    out = chest_book.SHIPPED
    draft = out.with_suffix(".tmp")
    draft.write_text("{" + text + "}\n", encoding="utf-8", newline="\n")
    os.replace(draft, out)
    print(f"{out}：" + "，".join(f"{region} {len(one['spots'])} 处，去得了 {sum(not spot[6] for spot in one['spots'])} 处" for region, one in found.items()))


if __name__ == "__main__":
    main()
