"""把奇波蛋点的准确坐标写进本机数据包：user_data/game_data/<资源版本>/nests.json。

用法（只读解包产物，不读游戏目录、不发按键，游戏开不开都行）：
    .venv/Scripts/python.exe -X utf8 tools/build_nests.py --harvest harvest
产出只留本机，不提交、不随软件发布。格式和 places.json 一样：图名 → [{id, name, x, y, z}]，单位米，y 是高度。
只写 nests.json 这一个文件；换了游戏版本、重做数据包以后要再跑一次。读取方是 src/kibo/nest_gauge.py，
约定见 docs/spec/nest-gauge.md。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo import game_data  # noqa: E402

SCENES = {"xysg": 100, "fls": 101}
WORLD = "gapfill/world/world"


def nests(harvest):
    """随机蛋巢（每轮只有一部分有蛋）和固定蛋点。两种在画面上是同一个图标，少收一种就会把它认成旁边的巢。
    默认藏着的剧情蛋不收：平时画面上没有它。"""
    def rows(name):
        return json.loads((Path(harvest) / WORLD / name).read_text(encoding="utf-8"))

    found = [(n["scene"], n["id"], "随机蛋巢", n) for n in rows("egg_nests.json")["nests"]]
    found += [(e["scene"], e["object"], "固定蛋点", e) for e in rows("kibo_eggs_v2.json") if not e.get("init_hidden")]
    return {region: [{"id": key, "name": name, **{axis: round(float(p[axis]), 3) for axis in "xyz"}}
                     for where, key, name, p in found if where == scene] for region, scene in SCENES.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", type=Path, required=True, help="解包产物目录")
    parser.add_argument("--package", type=Path, help="写进哪个数据包，默认最新的")
    args = parser.parse_args()
    packs = game_data.packages()
    folder = args.package or (packs[0][1] if packs else None)
    if folder is None or not Path(folder).is_dir():
        parser.error("本机没有数据包，先跑 tools/build_game_data.py")
    found = nests(args.harvest)
    out = Path(folder) / "nests.json"
    draft = out.with_suffix(".tmp")
    draft.write_text(json.dumps(found, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    os.replace(draft, out)
    print(f"{out}：" + "，".join(f"{region} {len(rows)} 个（固定 {sum(r['name'] == '固定蛋点' for r in rows)}）"
                               for region, rows in found.items()))


if __name__ == "__main__":
    main()
