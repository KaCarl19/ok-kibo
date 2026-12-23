"""把游戏自己给每个角色推荐的装备整理成一个小文件：user_data/game_data/<资源版本>/outfits.json，「推荐队伍」那一块用。

用法（只读解包产物，不读游戏目录、不发按键，游戏开不开都行）：
    .venv/Scripts/python.exe -X utf8 tools/build_outfit_data.py --harvest harvest
产出只留本机，不提交、不随软件发布。装备的名字照同一个文件夹里的 growth.json 写，要先有它（build_growth_data.py）。
只收装备。游戏推荐的灵子不收：有的要抽，不往那边引。没有这个文件，界面上就不写装备。读取方是 src/kibo/growth/fights.py。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo.growth import data as growth, fights  # noqa: E402

PIECES = "weapon", "top", "bottom", "head", "hand"


def collect(harvest, packs) -> tuple:
    """(资源版本, 整理好的)。"""
    raw = json.loads((Path(harvest) / "gapfill/tables/combat/combat_ext.json").read_text(encoding="utf-8"))
    data = growth.open_data(packs)
    try:
        if not re.search(rf"(?<!\d){data.version}(?!\d)", raw["source"]):
            raise ValueError(f"解包产物和本机资料不是同一个资源版本：{raw['source']}；{data.version}")
        gears, heroes = data.part("gears"), data.part("heroes")
        found = {who: [{"level": plan["star_level"], "gears": [gears[str(plan[piece])]["name"] for piece in PIECES]} for plan in plans]
                 for who, plans in raw["team_recommend"]["accessory_plans"].items() if who in heroes}
    finally:
        data.close()
    return data.version, {"schema": fights.SCHEMA, "version": data.version, "heroes": found}


def build(harvest, root, log=print) -> Path:
    version, made = collect(harvest, root)
    target = Path(root) / version / fights.OUTFITS
    fresh = target.with_name(target.name + ".tmp")
    fresh.write_text(json.dumps(made, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="\n")
    os.replace(fresh, target)
    log(f"写到 {target}：{len(made['heroes'])} 个角色，每人 {'、'.join(map(str, sorted({len(rows) for rows in made['heroes'].values()})))} 套")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", required=True, help="解包产物目录")
    parser.add_argument("--out", default=str(growth.ROOT))
    args = parser.parse_args()
    build(args.harvest, args.out)
