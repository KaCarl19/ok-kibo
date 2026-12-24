"""从本机解包的 world_area 表里取九片分区的名字和轮廓，写成随包的 apmap/maps/poi/region-exploration-data.js。

用法（只读解包产物，不读游戏目录、不发按键）：
    .venv/Scripts/python.exe -X utf8 tools/build_regions.py --harvest harvest
游戏更新、重新解包以后再跑一次。读取方是 apmap/bsm/regions.py，格式照它认得的写：[lat, lng]，8192 见方的画布，lat 从下往上数。
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "apmap")]
from bsm.regions import ASSIGNMENT, MAP_IDS, REGION_FILE, decode_regions  # noqa: E402
from src.kibo.patrol_mesh.extract import MAPS  # noqa: E402

TABLES, SIZE = "tables/local/tables", 8192


def build(tables: Path) -> str:
    """一张图下面那一层（mainArea 是图自己的编号）就是九片分区；再往下是小片，不要。"""
    table = json.loads((tables / "world_area.json").read_text(encoding="utf-8"))
    names, maps = table["texts"]["zh-CN"], {}
    for region, map_id in MAP_IDS.items():
        cx, cz, side = MAPS[region]
        for row in table["rows"]:
            if row["mainArea"] != int(map_id.removeprefix("tc-")):
                continue
            x0, _y, z0 = map(float, row["areaPos"].split("|"))
            corners = [tuple(map(float, one.split("#"))) for one in row["vertices"].split("|")]
            outline = [[round(SIZE / 2 + (z0 + z - cz) * SIZE / side, 5), round(SIZE / 2 + (x0 + x - cx) * SIZE / side, 5)] for x, _y, z in corners]
            maps.setdefault(map_id, []).append({"id": row["id"], "name": names[row["name"]], "outline": outline})
    version = re.search(r"hot (\d+)", table["source"])[1]
    text = f"{ASSIGNMENT}={json.dumps({'resourceVersion': version, 'maps': maps}, ensure_ascii=False, separators=(',', ':'))};"
    decode_regions(text)                       # 软件认不出来的不写
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", type=Path, required=True, help="解包产物目录")
    text = build(parser.parse_args().harvest / TABLES)
    draft = REGION_FILE.with_suffix(".tmp")
    draft.write_text(text, encoding="utf-8", newline="\n")
    os.replace(draft, REGION_FILE)
    print(f"{REGION_FILE}：" + "，".join(f"{region} {len(rows)} 片" for region, rows in decode_regions(text).items()))


if __name__ == "__main__":
    main()
