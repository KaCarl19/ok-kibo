"""把本机的游戏数据压成一个能随软件发出去的文件：ok-kibo-data-<资源版本>.zip。只读本机数据包，不读游戏目录，不联网，不上传。

    .venv/Scripts/python.exe -X utf8 tools/build_data_pack.py --harvest 解包产物目录              做包，再展开一遍和原来逐样核对，约两分钟
    .venv/Scripts/python.exe -X utf8 tools/build_data_pack.py --harvest 解包产物目录 --check 包   只核对已经做好的包
    加 --source 数据包文件夹、--out 放哪；默认放在仓库外面的 ok-kibo-archive/data_pack。核对过了才顶掉上一个
    不给 --harvest 也能做，只是没法和游戏原文比；要发出去的一定要比过

地形：红线外 128 米以内的原样留着，更远的飞不到，不放。碰撞体：去掉埋在地下、贴着地面怎么都碰不到的。
数值表：说明文字换成自己写的几句事实，读出来的数要和原来一样，差一点就停。付费的、给开发看的不放。
读画面的四样小图照原样放；背包小图里付费的东西先去掉。
读的那一头是 src/kibo/data_pack.py，约定见 docs/spec/data-pack.md。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import runpy
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT / "apmap", ROOT):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
from src.kibo import data_pack, game_data  # noqa: E402
from src.kibo.battle import data as battle_data  # noqa: E402
from src.kibo.channel.knowledge import norm  # noqa: E402
from src.kibo.channel.scenes import PAID, PAID_TITLES  # noqa: E402
from src.kibo.colliders import Table  # noqa: E402
from src.kibo.game_data import NODATA, UNIT_M  # noqa: E402
from src.kibo.game_locale import PAID_WORDS  # noqa: E402
from tools import build_knowledge  # noqa: E402

OUT = ROOT.parent / "ok-kibo-archive" / "data_pack"
BEIJING = timezone(timedelta(hours=8))
REACH_M = 128            # 红线外留这么宽：估一段路多高要往前看 90 米、往两边看 16 米（route_cost），再加身位和格子
AROUND = 5               # 问一处时，最远会看到几格外的碰撞体（exact_ground：前后左右一个身位再加一格，或者外扩 5 米）
LOW = 25                 # 比四周脚下都高不到半米的石头面不留（单位 UNIT_M）：查落脚、查挡不挡，门槛都在 0.6 米以上
NOWHERE = -40000         # 没有地面数据的格，当成无底洞：那里的碰撞体一个都不去掉


# ---- 地形和碰撞体 ----

def mixed(values):
    """data_pack._numbers 反过来：正负交错着编号，低 8 位排一起、高 8 位排一起。"""
    v = np.asarray(values).astype(np.int16).ravel()
    zig = (v << 1 ^ v >> 15).astype(np.uint16)
    return np.concatenate([(zig & 255).astype(np.uint8), (zig >> 8).astype(np.uint8)]).tobytes()


def stepped(values, known):
    """data_pack._grid 反过来：横竖两个方向都只记差多少。没有数据的格一律记 0，压完几乎不占地方。"""
    out, above, at = np.zeros(values.shape, np.uint16), np.zeros(values.shape[1], np.uint16), np.arange(values.shape[1])
    for j, row in enumerate(values.astype(np.uint16)):
        last = np.maximum.accumulate(np.where(known[j], at, 0))        # 空格照抄左边那格的差
        up = np.where(known[j][last], row[last] - above[last], 0).astype(np.uint16)
        out[j] = np.diff(up, prepend=np.uint16(0))
        above = above + up
    return out.view(np.int16)


def play_area(data, polygons, reach):
    """哪些格子要留：红线里面和外面 reach 米以内，加上每个传送点四周这么远。人到不了别处。"""
    grid = data.surface
    h, w = grid.values.shape
    inside = np.zeros((h, w), np.uint8)
    for polygon in polygons:
        x, z = data.world(*np.asarray(polygon, float).T)
        cv2.fillPoly(inside, [np.round(np.column_stack([x - grid.x0, z - grid.z0])).astype(np.int32)], 1)
    keep = cv2.distanceTransform(1 - inside, cv2.DIST_L2, cv2.DIST_MASK_PRECISE) <= reach
    zz, xx = np.ogrid[:h, :w]
    for p in data.places:
        keep |= np.hypot(xx + grid.x0 + .5 - p.x, zz + grid.z0 + .5 - p.z) <= reach
    return keep


def _lowest(ground, cells):
    size = 2 * cells + 1
    wide = cv2.copyMakeBorder(ground.astype(np.float32), cells, cells, cells, cells, cv2.BORDER_CONSTANT, value=NOWHERE)
    return cv2.erode(wide, np.ones((size, size), np.uint8))[cells:-cells, cells:-cells].astype(np.int32)


def needed(data, keep):
    """用得到的碰撞体：(落地的在哪几格, 顶比地面高多少, 每格悬着几段, 悬着的底, 悬着的顶)，格子先走 x 再走 z。

    整段埋在四周地面以下的碰不到；底埋着的，底多深没人问。两样去掉以后，软件问的每一处答案都不变（见 same）。"""
    table, surface = data.solids, data.surface
    h, w = surface.values.shape
    ground = np.where((surface.values == NODATA) | ~keep, NOWHERE, surface.values.astype(np.int32))
    cell = np.repeat(np.arange(table.nx * table.nz), np.diff(table.starts))
    ix, iz = (cell // table.nz + round(table.x0 - surface.x0), cell % table.nz + round(table.z0 - surface.z0))
    here = (ix >= 0) & (iz >= 0) & (ix < w) & (iz < h)
    here[here] = keep[iz[here], ix[here]]
    ix, iz = ix[here], iz[here]
    lo, hi = (np.clip(np.round(v[here].astype(np.float64) / UNIT_M), data_pack.UNDER, 32767).astype(np.int32) for v in (table.lo, table.hi))
    floor = _lowest(ground, AROUND)[iz, ix]
    use = hi > floor
    ix, iz, lo, hi, floor = (v[use] for v in (ix, iz, lo, hi, floor))
    cell, rest = ix * h + iz, lo <= floor
    over = np.bincount(cell[~rest], minlength=w * h)
    step = _lowest(ground, 1)[iz, ix] + LOW
    use = ~(rest & (hi <= step) & (over[cell] == 0))
    cell, lo, hi, rest = (v[use] for v in (cell, lo, hi, rest))
    base = ground.T.ravel()[cell]
    return cell[rest], np.where(base == NOWHERE, hi, hi - base)[rest], over, cell[~rest], lo[~rest], hi[~rest]


def squeeze(data, keep):
    """一张图 → 包里的几段。data_pack.unfold 反过来。"""
    ground, surface = (np.where(keep, g.values, NODATA) for g in (data.ground, data.surface))
    known, seen = ground != NODATA, surface != NODATA
    rise = np.where(known & seen, surface.astype(np.int32) - ground, surface)
    rest, tops, over, cell, lo, hi = needed(data, keep)
    if over.max(initial=0) > 255 or (known & ~seen).any():
        raise ValueError("碰撞体或高度图超出了写法能记的范围")
    lies = np.zeros(keep.size, bool)
    lies[rest] = True
    nth = np.arange(len(cell)) - np.r_[0, np.cumsum(over)][cell]
    layers = np.lexsort((cell, nth))                    # 一层一层地排，挨着的格子高低差不多，最好压
    flags = np.where(keep, data.flags, game_data.NO_TERRAIN).astype(np.uint8) ^ data_pack.marks(ground, surface)
    return {"known": np.packbits(np.stack([known, seen])).tobytes(), "ground": mixed(stepped(ground, known)), "rise": mixed(stepped(rise, seen)),
            "flags": flags.tobytes(), "rest": np.packbits(lies).tobytes(), "tops": mixed(tops), "over": over.astype(np.uint8).tobytes(),
            "lows": mixed(np.diff(lo[layers], prepend=0)), "highs": mixed(np.diff(hi[layers], prepend=0))}


# ---- 数值表：不带游戏原文 ----

def facts(who):
    """角色的技能说明 → 只剩打分要用的事实，用自己的话写：每一招的倍率、入场还是离场、印记和加成。"""
    texts, found = who["skills"], battle_data.marks(who["skills"])
    skills = []
    for text in texts:
        parts, line = re.split(r"【([^】]+)】", battle_data.plain(text)), ""
        for name, body in zip([""] + parts[1::2], parts[0::2]):
            said = "".join(f"{n}%攻击力的{element}属性伤害。" for n, element in battle_data._DAMAGE.findall(body))
            said += next((f"{when}时触发。" for when in ("入场", "离场") if name == "星携技" and f"{when}时触发" in body), "")
            line += (f"【{name}】" if name else "") + said if said else ""
        skills.append(line + f"（{texts.index(text) + 1}）" if line else "")          # 编上号：两招写出来一样的，不会被当成同一招
    mark = lambda pairs: "或".join(f"{n}枚{element}印记" for n, element in pairs)
    last = [f"获得{n}枚{element}印记。" for element, n in found.gain.items()] + [f"消耗{mark(p)}。" for p in found.spend]
    last += [f"拥有{mark(p)}。" for p in found.hold] + [f"再次获得{found.copy}枚上次获得的印记。"] * bool(found.copy)
    for stat, value in battle_data.buffs(texts).items():
        what = f"敌方防御力降低{value!r}%。" if stat == "敌方防御" else f"全队{stat}{'属性伤害' if len(stat) == 1 else ''}提高{value!r}%。"
        last.append(what)
    return {**who, "skills": [*skills, "【普攻】" + "".join(last)] if last else skills}


def battle(raw):
    """配队资料。换完说明以后重新读一遍，读出来的和原来差一点都不行。"""
    old, made = battle_data.BattleData(raw), {k: v for k, v in raw.items() if k != "trial_teams"}
    made["characters"] = [facts(who) for who in raw["characters"]]
    made["kibo"] = [{**k, "how": way(k.get("how", "")), "skills": [
        "".join(f"获得1枚{e}印记。" if kind == "印记" else f"全队{'攻击力' if e == '通用' else e + '属性伤害'}提高。" for kind, e in sorted(battle_data.kibo_gives(k["skills"])))]}
        for k in raw["kibo"]]
    made["stages"] = [{**s, "advice": []} for s in raw["stages"]]
    new = battle_data.BattleData(made)
    lost = [one.name for i, one in old.characters.items() if one != new.characters[i] or _power(raw, i) != _power(made, i)]
    lost += [one.name for i, one in old.kibo.items() if one.gives != new.kibo[i].gives]
    if lost:
        raise ValueError(f"换掉说明以后读出来不一样了：{'、'.join(lost)}")
    return made


def _power(raw, code):
    """growth/fights.py 认主力技能的那个算法要的四个数。"""
    from src.kibo.growth.fights import HIT
    who = next(p for p in raw["characters"] if p["id"] == code)
    return [sum(float(n) for hit in HIT.findall(battle_data.plain(t)) for n in re.findall(r"\d+(?:\.\d+)?", hit)) for t in who["skills"][:4]]


WAYS = ((r"由(.+?)进化", "由{}进化来的"), (r"可前往(.+?)寻找", "野外有：{}"), (r"提高(.+?)好感度", "把{}的好感度提上去就给"), (r"(奇波蛋)孵化", "从{}里孵"),
        ("(暂未发现)", "游戏里没写从哪弄"))


def way(text):
    """奇波去哪弄，换成自己的话。认不出的不写。"""
    return next((said.format(found[1].replace("-", "·")) for rule, said in WAYS if (found := re.search(rule, text or ""))), "")


def growth(raw):
    """养成资料。因子的效果写成「哪一项提高多少」。"""
    effect = lambda text: "、".join(f"{re.sub('自身|造成的', '', what)}{verb} {n}{unit}" for what, verb, n, unit in
                                   re.findall(r"([^，。]+?)(提高|降低)([\d.]+)(%|点)", text or ""))
    return {**raw, "meta": {k: raw["meta"][k] for k in ("schema", "version")},
            "factors": {code: {**row, "text": effect(row.get("text"))} for code, row in raw.get("factors", {}).items()}}


def plain(raw):
    """别的表：去掉只给开发看的几栏。"""
    return {k: v for k, v in raw.items() if k not in ("source", "built_beijing", "tables")} if isinstance(raw, dict) else raw


# ---- 读画面的小图 ----

ICONS = "capture", "growth", "home", "petbox"           # <名字>_icons.npz：选卡栏的卡面，背包和装备，家园，奇波小屋
SOLD = ("旅伴邀约",)      # 名字里没有付费的词，可是给自己挑一个角色，不付费的表里又查不到从哪来：当成付费的
FREE = ("购买", "星光商店")                              # 说到来源时不算付费：铺子里拿尤尼买种子；活动商店，用打关卡得的流光棱片换


def _sold(text):
    """这段话里有哪些付费的词。"""
    return [w for w in dict.fromkeys((*PAID_WORDS, *PAID, *PAID_TITLES, *SOLD)) if w not in build_knowledge.HARMLESS and w in text]


def _boxed(raw):
    """小图文件 → {名字: 数组}。每一样都真的读一遍，坏了在这里就停。"""
    with np.load(io.BytesIO(raw), allow_pickle=False) as box:
        return {name: box[name] for name in box.files}


def goods(raw, log=print):
    """背包小图：名字带付费的词的去掉。和它共用一张图的也去掉，不然会把它认成那一样。去掉的在背包里碰到了，就是「不认识」。"""
    box = _boxed(raw)
    note = json.loads(str(box["note"]))
    bad = np.array([any(_sold(note["info"][key][0]) for key in keys) for keys in note["keys"]], bool)
    if not bad.any():
        return raw
    gone = [key for keys, out in zip(note["keys"], bad) if out for key in keys]
    log(f"背包小图去掉 {bad.sum()} 张：{'、'.join(note['info'][key][0] for key in gone)}")
    note["keys"] = [keys for keys, out in zip(note["keys"], bad) if not out]
    note["info"] = {key: row for key, row in note["info"].items() if key not in gone}
    made = io.BytesIO()
    np.savez_compressed(made, **{**box, "note": np.array(json.dumps(note, ensure_ascii=False)), "items": box["items"][~bad]})
    return made.getvalue()


def priced(raw, harvest):
    """留下的背包小图，照解包目录再查一遍：图标的文件名在付费名单上的，游戏自己写的来源、说明里提到付费的。返回名字。"""
    paid = runpy.run_path(str(Path(harvest) / "tables/scripts/paid.py"))["paid_name"]
    sheet = json.loads((Path(harvest) / "tables/local/tables/common_item.json").read_text(encoding="utf-8"))
    words, rows, found = sheet["texts"]["zh-CN"], {f"3:{row['id']}": row for row in sheet["rows"]}, []
    for key, (name, *_) in json.loads(str(_boxed(raw)["note"]))["info"].items():
        said = "\n".join(words.get(code, "") for column in ("name", "desc", "wayDesc") for code in str(rows[key][column]).split("|"))
        if paid(rows[key]["icon"]) or _sold(re.sub("|".join(FREE), "", said)):
            found.append(name)
    return found


def _readable(source, folder):
    """包里的小图，四个读画面的模块都要读得进来。本机有、包里没有的也算没读进来。"""
    from src.kibo import capture_plan
    from src.kibo.growth import read as bag
    from src.kibo.home import read as home
    from src.kibo.petbox import read as petbox
    readers = {"capture": capture_plan.faces, "growth": lambda root: bag.load(root).icons, "home": home.load_icons, "petbox": petbox.load_icons}
    names = [name for name in ICONS if (source / f"{name}_icons.npz").is_file()]
    for name in names:
        try:
            found, why = readers[name](folder.parent), None
        except Exception as error:                      # 家园那份读不了是抛的
            found, why = None, error
        if found is None:
            raise ValueError(f"包里的 {name}_icons.npz 读不进来") from why
    return names


GONE = "说明文字没有随软件带，要看游戏里的。"
MISSING = {"file": "", "lost": "技能、机制、效果的说明文字（游戏原文，没有随软件带）"}


def library(path):
    """资料库 → 不带游戏原文的资料库。技能说明、教程、状态、道具描述都拿掉，留名字、数字和在哪能弄到。
    说明全没了的也留个名字：不留的话，问「印记」会被当成名字像的「某某印记」那件装备。"""
    with closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)) as con:
        rows = {name: con.execute(f"SELECT * FROM {name}").fetchall() for name in ("entry", "alias", "site", "habitat", "odds", "way", "tier", "port", "nest")}
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
    kept = []
    for item, kind, code, name, brief, lines, data, family, _ in rows["entry"]:
        lines, data = _bare(kind, code, json.loads(lines), json.loads(data))
        body = norm(name + brief + "".join(line for line in lines if line != GONE))         # 搜「说明」不该搜出一千条
        kept.append((item, kind, code, name, brief, build_knowledge.dump(lines), build_knowledge.dump(data), family, body))
    book = SimpleNamespace(rows=kept, **{name: rows[name] for name in rows if name != "entry"})
    lost = [*json.loads(meta["missing"]), MISSING]
    with tempfile.TemporaryDirectory() as temp:
        made = Path(temp) / "knowledge.sqlite"
        build_knowledge.write(made, book, {"schema": meta["schema"], "version": meta["version"], "missing": build_knowledge.dump(lost)})
        return made.read_bytes()


def _bare(kind, code, lines, data):
    """一条资料去掉原文以后剩什么。哪几行是原文，照 tools/build_knowledge.py 怎么拼的来认。"""
    if kind in ("效果", "机制"):
        return lines[:1] if code == "属性克制" else [GONE], data          # 克制的头一行是从表里算出来的，后面和别的都是教程
    if kind == "技能":
        return [GONE, *(line for line in lines if re.match(r"升到 \d+ 级：", line))], data
    if kind == "角色":
        long = ("被动：", *(move["role"] + "：" for move in data.get("moves", ())))
        return [*(line for line in lines if not line.startswith(long)), GONE], data
    if kind == "材料":
        return [line for line in lines if line.startswith("游戏里写的途径：")], data
    if kind == "奇波":
        cost = r"(（(?:冷却 [\d.]+ 秒)?，?(?:要 \d+ 能量)?）)?$"
        lines = [re.sub(r"^((?:专属技|特性|合击技)「[^」]*」)：.*?" + cost, lambda m: m[1] + (m[2] or ""), line, flags=re.S) for line in lines]
        lines = [re.sub(r"^(野外没有它的刷新点。|平时在野外见不到，剧情或任务里有 \d+ 处。).*", r"\1", line, flags=re.S) for line in lines]
        return lines, {**data, "hint": way(data.get("hint", ""))}
    return lines, data


# ---- 做包 ----

TABLES = {"battle": battle, "growth": growth, **dict.fromkeys(("capture", "home", "hunt", "nests", "outfits", "petbox", "places", "spawns"), plain)}


def _cells(name, raw):
    """一张表里所有的字。资料库是一格一格的，别的整份一起。小图文件里也有字：道具、建筑叫什么。"""
    if name.endswith(".npz"):
        cells = [str(cell) for key, art in _boxed(raw).items() for cell in (key, *(art.ravel() if art.dtype.kind in "US" else ()))]
        return [json.dumps(json.loads(cell), ensure_ascii=False) if cell.startswith("{") else cell for cell in cells]      # 有的把汉字写成了 \u 加编号
    if not name.endswith(".sqlite"):
        return [raw.decode("utf-8")]
    with closing(sqlite3.connect(":memory:")) as con:
        con.deserialize(raw)
        tables = [row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return [cell for table in tables for row in con.execute(f"SELECT * FROM {table}") for cell in row if isinstance(cell, str)]


def _refuse(name, raw):
    """最后一道：付费的词、本机路径、像密钥的长串，有一处就不出包。"""
    text = "\n".join(_cells(name, raw)).replace("\\\\", "\\")          # 存在 JSON 里的反斜杠写成两个，不换回来就认不出 Windows 的路径
    words = _sold(text)
    if words or (found := re.search(r"(?<![A-Za-z])[A-Za-z]:[/\\]\w|\\\\\w|(?<![0-9a-zA-Z])(?:0x)?[0-9a-fA-F]{32,}(?![0-9a-zA-Z])", text)):
        raise ValueError(f"{name} 里有不该发出去的：{'、'.join(words) or found[0]}")


SAME = 24                # 去掉空格和标签以后，连着这么多个字和游戏文字表一样，就是原文。二十个字以内，自己写的加成说明也会撞上


def copied(parts, lang, most=SAME):
    """数值表里有没有整句的游戏原文：{哪张表: 对上几处}。上游哪一行换了写法，原文就可能漏进来，发出去收不回来。lang 是解包出来的文字表。"""
    clean = lambda text: re.sub(r"<[^>]*>|\\+n|\s", "", text)
    books = sorted(Path(lang).glob("*_texts_zh_ja_tw.tsv"))
    if not books:
        raise ValueError(f"{lang} 里没有游戏的文字表，没法和原文比")
    ours, hits = {}, Counter()
    for name, raw in parts.items():
        for text in map(clean, _cells(name, raw)):
            for run in re.findall(r"[^\"\[\]{}]{%d,}" % most, text):
                ours.update((run[i:i + most], name) for i in range(len(run) - most + 1))
    for path in books:
        with path.open(encoding="utf-8") as file:
            for line in file:
                text = clean((line.split("\t") + [""] * 5)[4])              # 编号、表名……第五栏是中文
                hits.update(ours[piece] for i in range(len(text) - most + 1) if (piece := text[i:i + most]) in ours)
    return dict(hits)


def build(source, out=OUT, edges=None, reach=REACH_M, log=print, when=None):
    """本机数据包文件夹 → 一个 zip，返回它在哪。edges 是 {图: 红线多边形}，不给就用随包的那份。"""
    source, out = Path(source), Path(out)
    card = game_data._manifest(source)
    if card is None or not data_pack._mine(source):
        raise ValueError(f"{source} 不是本机做好的数据包，先运行 tools/build_game_data.py")
    if edges is None:
        from apmap.bsm.regions import load_game_boundary
        edges = load_game_boundary()
    parts, regions = {}, {}
    for name, change in TABLES.items():
        if (source / f"{name}.json").is_file():
            made = change(json.loads((source / f"{name}.json").read_text(encoding="utf-8")))
            parts[f"{name}.json"] = json.dumps(made, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if (source / "knowledge.sqlite").is_file():
        parts["knowledge.sqlite"] = library(source / "knowledge.sqlite")
    for name in (f"{name}_icons.npz" for name in ICONS):
        if (source / name).is_file():
            raw = (source / name).read_bytes()
            parts[name] = goods(raw, log) if name == "growth_icons.npz" else raw
        else:
            log(f"没有 {name}：只靠这个包的人，要用它的那几页画面读不了")
    for name, raw in parts.items():
        _refuse(name, raw)
    size = sum(map(len, parts.values()))
    for region, row in card["regions"].items():
        data = game_data._load(region, str(source))
        keep = play_area(data, edges[region], reach)
        rows = squeeze(data, keep)
        parts.update({f"{region}/{name}": raw for name, raw in rows.items()})
        regions[region] = {**row, "shape": list(keep.shape)}
        kept = (len(rows["tops"]) + len(rows["lows"])) // 2
        size += round(keep.size * 5.5 + kept * 5.5)     # 两张高度图各 2 字节一格，标记 1；碰撞体表是压着的，照实测估
        log(f"{region}：留下 {keep.mean():.0%} 的面积；碰撞体 {len(data.solids.lo)} 段，留下 {kept} 段")
    told = {"format": data_pack.FORMAT, "schema": card["schema"], "version": card["version"],
            "built_beijing": when or datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M"), "unpacked": size, "regions": regions,
            "files": {name: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()} for name, raw in parts.items()}}
    parts = {"manifest.json": json.dumps(told, ensure_ascii=False, indent=1).encode("utf-8"), **parts}
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"ok-kibo-data-{card['version']}.zip"
    draft = path.with_suffix(".tmp")
    with zipfile.ZipFile(draft, "w") as pack:
        for name, raw in parts.items():
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))      # 时间写死：同样的数据做出来的包一个字节都不差
            info.compress_type = zipfile.ZIP_LZMA
            pack.writestr(info, raw)
    os.replace(draft, path)
    log(f"已写到 {path}，{path.stat().st_size / 1e6:.2f} MB")
    return path


# ---- 核对 ----

def same(source, path, clearance=15., log=print):
    """把包展开，和本机那份逐样比。高度要一格不差；「要翻的东西有多高」要夹在原来的碰撞体往里、往外各挪 2 厘米算出来的两个数之间。
    有一格不是就抛 ValueError。返回随机问的那些里，答案变了的占多少。"""
    from src.kibo import exact_ground as eg
    source, changed = Path(source), []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        started = time.perf_counter()
        folder = data_pack.install(path, temp)
        log(f"展开用 {time.perf_counter() - started:.1f} 秒，占 {sum(p.stat().st_size for p in folder.iterdir()) / 1e6:.0f} MB")
        log(f"读画面的小图：{'、'.join(f'{name} 读得进来' for name in _readable(source, folder)) or '本机一样都没有'}")
        for region in json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["regions"]:
            old, new = game_data._load(region, str(source)), game_data._load(region, str(folder))
            keep = new.surface.values != NODATA
            for name in ("ground", "surface"):
                a, b = (np.asarray(getattr(d, name).values) for d in (old, new))
                if (a[b != NODATA] != b[b != NODATA]).any() or (a[keep] != b[keep]).any():
                    raise ValueError(f"{region} 的 {name} 展开以后和原来不一样")
            log(f"{region}：两张高度图 {keep.sum()} 格一格不差；水面 {int(((old.flags[keep] ^ new.flags[keep]) & game_data.WATER).sum())} 格不同；"
                f"碰撞体 {len(old.solids.lo)} → {len(new.solids.lo)} 段")
            inner = _lowest(np.where(keep, 0, NOWHERE), 16) == 0            # 离没放的地方 16 米以上，外扩、往四周看都够不着那边
            tables, gap = [], eg.gap_for(clearance)
            for data in (old, new):
                tops = eg.obstacle_grid(data, gap)
                tables.append((tops, eg.roof_grid(data), eg.need_grid(data, clearance, tops), eg.low_grid(data, tops)))
            least, most = (eg.obstacle_grid(_moved(old, by), gap).astype(np.int32) for by in (-.02, .02))
            if out := int(((tables[1][0] < least - 1) | (tables[1][0] > most + 1))[inner].sum()):
                raise ValueError(f"{region} 有 {out} 格要翻的高度，挪 2 厘米也解释不了")
            log("  要翻的东西多高：每一格都在原来的碰撞体挪 2 厘米算出来的范围里")
            for name, a, b in zip(("要翻的东西", "至少飞多高", "再低就危险"), *(t[:1] + t[2:] for t in tables)):
                off = np.abs(a.astype(np.int32) - b)[inner] > 2
                log(f"  {name}：{inner.sum()} 格里 {off.sum()} 格差 5 厘米以上")
            changed += _asked(old, new, tables, clearance, inner, log)
            game_data._load.cache_clear()
    return float(np.mean(changed))


def _moved(data, by):
    """碰撞体往外（负的是往里）挪一点。"""
    t = data.solids
    return replace(data, solids=Table(t.x0, t.z0, t.nx, t.nz, t.cell, t.starts, t.lo - np.float32(by), t.hi + np.float32(by)))


def _asked(old, new, tables, clearance, inner, log, spots=1500):
    """随机挑些地方，把飞行时会问的都问一遍。"""
    from src.kibo.exact_ground import ExactGround
    a, b = (ExactGround(d, clearance, *t) for d, t in zip((old, new), tables))
    rng, rows = np.random.default_rng(0), {k: [] for k in ("落脚", "头顶悬着的", "往前飞", "照直飞")}
    zs, xs = np.nonzero(inner)
    for k in rng.integers(0, len(xs), spots):
        x, y = old.pixel(xs[k] + old.surface.x0 + rng.random(), zs[k] + old.surface.z0 + rng.random())
        here, course = old.surface.at(*old.world(x, y)), rng.uniform(0, 2 * math.pi)
        if here is None:
            continue
        path = [(x, y), (x + 90 / old.scale * math.sin(course), y - 90 / old.scale * math.cos(course))]
        near = dict(near=here + rng.normal(0, 4), sigma=3.)
        rows["落脚"].append(_gap(a.footing(x, y, **near), b.footing(x, y, **near)))
        rows["头顶悬着的"].append(_gap(a.overhead(x, y), b.overhead(x, y)))
        if not _inside(inner, old.surface, old.world(*np.transpose(path))):
            continue
        z = here + rng.uniform(5, 60)
        one, two = (g.ahead(path, 90., z=z) for g in (a, b))
        limit = old.limit_y or 1e4                      # 比限高还高的上限等于没有上限
        rows["往前飞"].append(max(_gap(one.need, two.need), _gap(one.floor, two.floor), _gap(np.minimum(one.cap, limit), np.minimum(two.cap, limit))))
        rows["照直飞"].append(_gap(a.straight(x, y, math.degrees(course), 40.).need, b.straight(x, y, math.degrees(course), 40.).need))
    off = {name: np.array(gaps) > .05 for name, gaps in rows.items()}
    log("  随机问：" + "，".join(f"{name} {len(v)} 处里 {v.sum()} 处" for name, v in off.items()) + "，答案差 5 厘米以上")
    return [flag for v in off.values() for flag in v]


def _gap(one, two):
    """两份答案差几米。一边有一边没有的算 99 米。"""
    one, two = (np.array([] if v is None else v, float).ravel() for v in (one, two))
    if one.shape != two.shape or (np.isfinite(one) != np.isfinite(two)).any():
        return 99.
    known = np.isfinite(one)
    return float(np.abs(one[known] - two[known]).max(initial=0.))


def _inside(inner, grid, world):
    t = np.linspace(0, 1, 91)
    i, j = (np.floor(v[0] + (v[1] - v[0]) * t - o).astype(int) for v, o in zip(world, (grid.x0, grid.z0)))
    ok = (i >= 0) & (j >= 0) & (i < inner.shape[1]) & (j < inner.shape[0])
    return ok.all() and inner[j, i].all()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", help="本机数据包文件夹，默认 user_data/game_data 里最新、自己做的那份")
    parser.add_argument("--harvest", help="解包产物目录，用里面的文字表查有没有带出游戏原文")
    parser.add_argument("--out", default=str(OUT))
    parser.add_argument("--check", help="只核对这个包，不重做")
    args = parser.parse_args(argv)
    build_knowledge.lower_priority()
    cv2.setNumThreads(1)
    source = args.source or next((str(folder) for _, folder, _ in game_data._scan(game_data.ROOT) if data_pack._mine(folder)), None)
    if source is None:
        raise SystemExit("本机没有自己做的数据包，先运行 tools/build_game_data.py")
    path = Path(args.check) if args.check else build(source, Path(args.out) / "没核对完")
    with zipfile.ZipFile(path) as pack:
        for info in pack.infolist():
            print(f"  {info.filename:20} {info.file_size / 1e6:8.2f} MB → {info.compress_size / 1e6:6.3f} MB")
        parts = {name: pack.read(name) for name in pack.namelist() if data_pack.TABLE.fullmatch(name) and name != "manifest.json"}
    for name, raw in parts.items():
        _refuse(name, raw)
    if not args.harvest:
        print("没给 --harvest，没有和游戏原文比过。要发出去的，加上它再 --check 一遍")
    elif hits := copied(parts, Path(args.harvest) / "tables" / "lang"):
        raise ValueError("带出了游戏原文：" + "、".join(f"{name} {n} 处" for name, n in hits.items()))
    elif "growth_icons.npz" in parts and (sold := priced(parts["growth_icons.npz"], args.harvest)):
        raise ValueError("背包小图里还有付费的，名字里认得出的词加进 SOLD：" + "、".join(sold))
    else:
        print("和游戏原文比过，没有整句一样的；小图也对过付费名单")
    same(source, path)
    if not args.check:                                  # 核对过了才顶掉上一个
        os.replace(path, Path(args.out) / path.name)
        shutil.rmtree(path.parent, ignore_errors=True)
        print(f"核对过了，放在 {Path(args.out) / path.name}")


if __name__ == "__main__":
    main()
