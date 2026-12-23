"""把认背包和装备要用的小图，整理成 user_data/game_data/<资源版本>/growth_icons.npz。

用法（只读解包产物，不读游戏目录、不发按键）：
    .venv/Scripts/python.exe -X utf8 tools/build_item_icons.py --harvest harvest
产出不提交；发给别人的在随软件带的数据包里（docs/spec/data-pack.md）。读取方是 src/kibo/growth/read.py，约定见 docs/spec/growth.md「读画面」。
同一版本的文件夹里还有别人的文件：这里只写自己的 growth_icons.npz，已经有了就停下，加 --replace 才换。
tools/build_game_data.py 会整个替换那个版本的文件夹，跑过它以后要重跑这里。

付费道具的图标解包时已经拿掉了，这里不补：背包里碰到就是「不认识」。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo.growth import read  # noqa: E402
from tools.build_growth_data import reader, version_of  # noqa: E402

# 哪份清单、里面的路径从哪个目录算起。星结卡的图在捕捉那一批里
LISTS = ("gapfill/ui/sprite_meta/gapfill_t20_sprite_meta.csv", "gapfill/ui"), ("capture/index.csv", "capture")
GOODS = 3               # 背包「道具」这一类；料理、任务道具和养成无关，不收
COIN = "UI/Icon/Currency/tex_icon_currency_gold2.png"


def _shrink(image, wide, tall):
    """缩成小图，颜色先乘上透明度：直接平均会把透明处的底色掺进来。"""
    soft = image.astype(np.float32)
    soft[..., :3] *= soft[..., 3:] / 255
    return cv2.resize(soft, (wide, tall), interpolation=cv2.INTER_AREA).round().clip(0, 255).astype(np.uint8)


def item_tile(image):
    """道具图标。画面上图标 94.46 像素见方，读的时候切 96 像素再缩一半，所以四周按比例留一点边。"""
    edge = round(image.shape[0] * (96 / 94.46 - 1) / 2)
    return _shrink(cv2.copyMakeBorder(image, edge, edge, edge, edge, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0)), 48, 48)


def gear_tile(image):
    return _shrink(image, 52, 91)


def coin_tile(image):
    return _shrink(image, 20, 20)


def sprites(harvest):
    """贴图名 → 一个能读出整张图的函数。解包出来的图裁掉了透明边，按记下的偏移放回原来的方框。"""
    rows = {}
    for name, folder in LISTS:
        if (harvest / name).is_file():
            with (harvest / name).open(encoding="utf-8-sig", newline="") as file:
                for row in csv.DictReader(file):
                    if box := row.get("rect_w") or row.get("sprite_rect_w"):
                        size = box, row.get("rect_h") or row["sprite_rect_h"], row["tex_rect_off_x"], row["tex_rect_off_y"]
                        rows.setdefault(row["container"].lower().removeprefix("assets/arts/"), (harvest / folder / row["file"], size))

    def whole(place):
        path, size = rows.get(place.lower(), (None, ()))
        image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED) if path and path.is_file() else None
        if image is None or image.ndim != 3 or image.shape[2] != 4:
            return None
        wide, tall, left, low = (round(float(value)) for value in size)
        h, w = image.shape[:2]
        wide, tall = max(wide, w), max(tall, h)
        x, y = min(max(left, 0), wide - w), min(max(tall - low - h, 0), tall - h)
        out = np.zeros((tall, wide, 4), np.uint8)
        out[y:y + h, x:x + w] = image
        return out
    return whole


def build(harvest, root=read.ROOT, replace=False, log=print):
    harvest = Path(harvest)
    tables = harvest / "tables/local/tables"
    path = Path(root) / version_of(tables) / read.FILE
    if path.exists() and not replace:
        raise FileExistsError(f"{path} 已经有了，要重做请加 --replace")
    table, whole = reader(tables), sprites(harvest)
    same, info, without = {}, {}, 0
    for row in table("common_item"):
        if row["bagType"] == GOODS and row["icon"]:
            same.setdefault(row["icon"], []).append(row)
    items, keys = [], []
    for icon, rows in same.items():
        image = whole(icon)
        if image is None:
            without += len(rows)
            continue
        items.append(item_tile(image))
        keys.append([f"3:{row['id']}" for row in rows])
        info |= {f"3:{row['id']}": [row["name"], row["rarity"], row["subType"]] for row in rows}
    gears = {}
    for row in table("accessory"):
        places = (row["texture"] or "").split(",")
        image = whole(places[1]) if len(places) > 1 else None
        if image is not None:
            gears[str(row["id"])] = gear_tile(image)
    coin = whole(COIN)
    if not items or not gears or coin is None:
        raise SystemExit("图标不齐，解包目录不对？")
    note = json.dumps({"schema": read.SCHEMA, "keys": keys, "info": info, "gear_ids": list(gears)}, ensure_ascii=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("wb") as file:
        np.savez_compressed(file, note=note, items=np.stack(items), gears=np.stack(list(gears.values())), coin=coin_tile(coin))
    os.replace(temp, path)
    log(f"{len(info)} 种道具（{len(items)} 张图）、{len(gears)} 件装备已写到 {path}，{path.stat().st_size / 1e6:.1f} MB；没有图标的道具 {without} 种")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", required=True, help="解包产物目录")
    parser.add_argument("--out", default=str(read.ROOT))
    parser.add_argument("--replace", action="store_true", help="换掉这个版本已有的 growth_icons.npz")
    args = parser.parse_args()
    build(args.harvest, args.out, args.replace)
