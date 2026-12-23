"""把本机解包产物里认奇波小屋要用的小图，整理成 user_data/game_data/<资源版本>/petbox_icons.npz。

用法（只读解包产物，不读游戏目录、不发按键）：
    .venv/Scripts/python.exe -X utf8 tools/build_petbox_icons.py --harvest harvest
产出不提交；发给别人的在随软件带的数据包里（docs/spec/data-pack.md）。读取方是 src/kibo/petbox/read.py，约定见 docs/spec/petbox.md。
同一版本的文件夹里还有别人的文件：这里只写自己的 petbox_icons.npz，已经有了就停下，加 --replace 才换。
tools/build_game_data.py 会整个替换那个版本的文件夹，跑过它以后要重跑这里。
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
from src.kibo.petbox import read  # noqa: E402
from tools.build_petbox_data import version_in  # noqa: E402

FRAMES = 8
GRADES = "f", "e", "d", "c", "b", "a", "s", "ss", "sss"
UI = "gapfill/ui/"
# 名字 → 几张图。每张补回透明边、按同一个中心叠在一起；(图, 缩小几倍)
SHEETS = {
    "base": ([f"capture/icons/ui/special_pixel_fx/tex_bg_pixelbase_t{n}.png" for n in range(1, 7)], 1),
    "crown": ([f"{UI}icons/pettalent/tex_icon_pet_talent_crown0{n}.png" for n in range(1, 6)], 1),
    "badge": ([f"{UI}icons/petscore/tex_icon_petscore_{g.upper()}.png" for g in GRADES], 2),
    "strip": ([f"{UI}icons/petboxnew/tex_pet_icon_{g}.png" for g in GRADES], 1),
    "stat": ([f"{UI}icons/petscore/tex_icon_attr_petscore_{g}.png" for g in GRADES], 1),
    "mark": ([f"{UI}hud/atlas/PetBox/Radar/tex_pet_icon_shanguang.png", "capture/icons/ui/special/tex_pet_icon_yise.png",
              f"{UI}hud/atlas/PetBox/Radar/tex_pet_icon_xuancai.png"], 1),
    "tile": ([f"{UI}hud/atlas/PetBox/tex_pet_icon_base2.png"], 1),
    "bolt": ([f"{UI}hud/atlas/PetBox/common/tex_pet_bg_lockbg1.png", f"{UI}hud/prefab_used/ActivityCommit/tex_common_icon_lock02.png"], 1),
    "pen": ([f"{UI}hud/prefab_used/icon/tex_common_icon_write.png"], 1),
    "elem": ([f"capture/icons/ui/element/tex_icon_petelem_{name}.png" for name in
              ("fire", "wind", "earth", "wood", "ice", "water", "thunder", "light", "dark")], 1),
    "job": ([f"{UI}icons/homelabor/tex_icon_homesift_{name}.png" for name in
             ("fire1", "gongzuotai1", "wood01", "element1", "plant1", "water01", "mine01", "care1", "duanzhao1")], 1),
}


def rects(harvest):
    """每张图原来的矩形和裁掉的透明边：路径 → (宽, 高, 左边留白, 下边留白)。"""
    out = {}
    for name, prefix, keys in (
            ("capture/index.csv", "capture/", ("sprite_rect_w", "sprite_rect_h")),
            (f"{UI}sprite_meta/gapfill_t19_sprite_meta.csv", UI, ("rect_w", "rect_h")),
            (f"{UI}sprite_meta/gapfill_prefab_used_sprite_meta.csv", UI, ("rect_w", "rect_h"))):
        path = harvest / name
        if path.exists():
            with path.open(encoding="utf-8-sig", newline="") as file:
                for row in csv.DictReader(file):
                    if row.get(keys[0]):
                        out[prefix + row["file"]] = tuple(round(float(row[k])) for k in (*keys, "tex_rect_off_x", "tex_rect_off_y"))
    return out


def whole(harvest, name, sizes):
    """读一张图，补回裁掉的透明边。"""
    image = cv2.imdecode(np.fromfile(harvest / name, np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim != 3 or image.shape[2] != 4:
        raise ValueError(f"{name} 不是带透明通道的图")
    h, w = image.shape[:2]
    wide, tall, left, low = sizes.get(name, (w, h, 0, 0))
    wide, tall = max(wide, left + w), max(tall, low + h)
    out = np.zeros((tall, wide, 4), np.uint8)
    out[tall - low - h:tall - low, left:left + w] = image
    return out


def shrink(image, times):
    """缩小几倍。先乘上透明度再平均，边上才不会掺进底色。"""
    if times == 1:
        return image
    h, w = (n // times * times for n in image.shape[:2])
    part = image[:h, :w].astype(np.float32)
    part[..., :3] *= part[..., 3:] / 255
    part = part.reshape(h // times, times, w // times, times, 4).mean((1, 3))
    part[..., :3] *= 255 / np.maximum(part[..., 3:], 1e-3)
    return part.round().clip(0, 255).astype(np.uint8)


def stack(images, left=False):
    """大小不一的几张图叠成一摞，按中心对齐；画面上靠左摆的那种就靠左。"""
    h, w = (max(image.shape[k] for image in images) for k in (0, 1))
    out = np.zeros((len(images), h, w, 4), np.uint8)
    for page, image in zip(out, images):
        y, x = (h - image.shape[0]) // 2, 0 if left else (w - image.shape[1]) // 2
        page[y:y + image.shape[0], x:x + image.shape[1]] = image
    return out


def sprites(harvest, sizes, pets):
    """每种奇波的像素小图：(looks, art)。looks 一行是 物种、第几种异色（0 = 平常的样子）、往右和往上挪几个画布单位、第一帧排第几。"""
    looks, art, first = [], [], {}
    for pet in pets:
        ways = [(0, pet["petPixelIcon"], pet["petPixelPosition"].split("|"))] if pet["petPixelIcon"] else []
        if pet["petPixelIconSp"]:
            places = pet["petPixelPositionSp"].split("|")
            ways += [(n, icon, place.split("#")) for n, (icon, place) in enumerate(zip(pet["petPixelIconSp"].split("|"), places), 1)]
        for kind, icon, place in ways:
            folder = "kibo_shiny" if kind else "kibo"
            stem = f"capture/icons/{folder}/pixel/{Path(icon).stem[:-1]}"
            if not (harvest / f"{stem}1.png").exists():
                continue
            if stem not in first:
                first[stem] = len(art)
                art += [shrink(whole(harvest, f"{stem}{n}.png", sizes), 2) for n in range(1, FRAMES + 1)]
            looks.append([pet["id"], kind, float(place[0]), float(place[1]), first[stem]])
    return np.array(looks, np.float32).reshape(-1, 5), np.stack(art)


def build(harvest, root=read.ROOT, replace=False, log=print):
    harvest = Path(harvest)
    version = version_in(json.loads((harvest / "capture/capture.json").read_text(encoding="utf-8"))["resource_version"])
    path = Path(root) / version / read.FILE
    if path.exists() and not replace:
        raise FileExistsError(f"{path} 已经有了，要重做请加 --replace")
    pets = json.loads((harvest / "tables/local/tables/pet.json").read_text(encoding="utf-8"))["rows"]
    dna = json.loads((harvest / "tables/local/tables/pet_dna.json").read_text(encoding="utf-8"))
    words, sizes = dna["texts"]["zh-CN"], rects(harvest)
    looks, art = sprites(harvest, sizes, pets)
    sheets = {name: stack([shrink(whole(harvest, file, sizes), times) for file in files], name == "stat") for name, (files, times) in SHEETS.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("wb") as file:
        np.savez_compressed(file, schema=read.SCHEMA, version=version, looks=looks, art=art, factors=np.array([[row["id"], row["rarity"], row["talentDnaType"] == 1] for row in dna["rows"]], np.int32),
                            factor_names=np.array([words.get(row["name"], row["name"]) for row in dna["rows"]]), **sheets)
    os.replace(temp, path)
    log(f"{len(set(looks[:, 0]))} 种奇波、{len(looks)} 种样子、{len(art)} 帧小图已写到 {path}，{path.stat().st_size / 1e6:.1f} MB")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", required=True, help="解包产物目录")
    parser.add_argument("--out", default=str(read.ROOT))
    parser.add_argument("--replace", action="store_true", help="换掉这个版本已有的 petbox_icons.npz")
    args = parser.parse_args()
    build(args.harvest, args.out, args.replace)
