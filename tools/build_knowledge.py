"""把本机解包产物整理成能查的资料库：user_data/game_data/<资源版本>/knowledge.sqlite，旁边写清单 knowledge.json。

用法（只读解包产物，不读游戏目录，不联网，不发按键；进程自己调到最低优先级）：
    .venv/Scripts/python.exe -X utf8 tools/build_knowledge.py --harvest harvest
缺源文件时停下来，说清缺哪个、会少哪类资料；确实要先用着，加 --allow-missing，缺的会记进清单和查询结果。
产出只留本机，不提交、不随软件发布。查询方是 src/kibo/channel/knowledge.py，约定见 docs/spec/knowledge.md。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import runpy
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo import game_data  # noqa: E402
from src.kibo.channel.knowledge import FILE, KINDS, MAPS, NAMELESS, SCHEMA, cost_text, norm, number  # noqa: E402
from src.kibo.game_locale import PAID_WORDS  # noqa: E402
from src.kibo.lineage import lineage  # noqa: E402
from src.kibo.place_text import WAYS  # noqa: E402

BEIJING = timezone(timedelta(hours=8))
T = "tables/local/tables/"
SOURCES = {     # 名字 → (解包目录里的文件, 缺了会少什么)
    "paid": ("tables/scripts/paid.py", "付费名单（没有它不建库）"),
    "combat": ("combat/combat.json", "角色、技能、敌人、关卡里的敌人、克制、印记"),
    "combat_ext": ("gapfill/tables/combat/combat_ext.json", "角色的官方推荐奇波"),
    "skill_level": (T + "skill_level.json", "技能的说明文字和每级数值"),
    "capture": ("capture/capture.json", "奇波、星结卡"),
    "pet": (T + "pet.json", "奇波的推荐因子和推荐属性"),
    "pet_dna": (T + "pet_dna.json", "因子名字"),
    "pet_dnapool": (T + "pet_dnapool.json", "大世界难度的因子库"),
    "special": ("world/world/kibo_special.json", "特殊奇波概率"),
    "spawns": ("gapfill/world/world/spawn_points.json", "群落、奇波在哪出没"),
    "standing": ("gapfill/world/world/kibo_spawns_v2.json", "站着不动的奇波"),
    "standing_groups": ("world/world/kibo_clusters.json", "站着不动的奇波怎么分群"),
    "regions": ("world/world/regions.json", "地点：区域"),
    "markers": ("world/world/markers.json", "地点：有名字的传送点"),
    "teleports": ("gapfill/world/world/teleports_v2.json", "地点：传送点"),
    "bosses": ("world/world/bosses.json", "首领在哪"),
    "nests": ("gapfill/world/world/egg_nests.json", "地点：蛋巢"),
    "growth": ("gapfill/tables/growth/growth_sources.json", "材料、关卡掉落"),
    "drop": (T + "drop.json", "掉落数量"),
    "common_item": (T + "common_item.json", "材料的说明和官方途径"),
    "accessory": (T + "accessory.json", "装备名字"),
    "accessory_customed": (T + "accessory_customed.json", "掉落的装备对应哪件"),
    "entrust": (T + "dungeon_entrust.json", "主线委托关卡的名字"),
    "entrust_type": (T + "dungeon_entrust_type.json", "关卡分类的名字"),
    "mounts": ("gapfill/flight/mount/mounts.json", "坐骑"),
    "tutorial": ("gapfill/battle/out/tutorial/tutorial.json", "机制说明"),
    "tier": (T + "world_difficulty.json", "大世界难度"),
    "tier_city": (T + "world_difficulty_city.json", "大世界难度：两张图各档"),
    "tier_level": (T + "world_difficulty_obj_level.json", "大世界难度：每群怪每档多少级"),
    "task": (T + "task.json", "大世界难度的解锁任务"),
    "game": (T + "game.json", "大世界难度的冷却常量"),
    "words": (T + "words.json", "大世界难度的说明文字"),
}
SPECIAL = ("异色", "闪光", "异色闪光", "星彩", "星彩闪光")
STAGE_TYPES = {"entrust": 1, "weekly": 6, "material": 7, "crisis": 10}     # growth 里的关卡种类 → dungeon_entrust_type 的编号
MONSTERS = {1: "首领", 2: "精英", 3: "普通"}
DAY = {1: "白天", 2: "夜晚"}
HARMLESS = ("祈愿",)               # 付费词表里有它，但这个游戏的装备说明、技能名把它当普通词用
NODE_TYPES = (2, 44)               # 地图标记里能选来传送的两种节点
ROLES = {"signature": "专属技", "joint": "合击技", "trait": "特性", "passive": "被动", "variant": "变化招式"}   # 表里没有中文名的几种
INTERNAL = re.compile(r"^(Skill\s?\d|备用技能|被动技能?\d*$|前闪$|后闪$|闪A$|指挥宠物|下落攻击$|入场动作$|占位)")
KEYS = {"LMB": "鼠标左键", "RMB": "鼠标右键", "MainMovement": "移动键", "MainMouseScroll": "鼠标滚轮", "MainLockTarget": "鼠标中键"}
GRADES = "F E D C B A S SS SSS".split()      # 潜能评级从低到高
ALIASES = {     # 玩家常用的说法 → 教程标题
    "反制技": ("反制", "弹反", "弹刀", "招架", "格挡"), "奇波星结": ("星结", "捕捉", "捕获", "抓奇波", "抓宠"),
    "属性克制": ("克制", "相克", "元素克制", "属性相克", "弱点", "元素属性"), "星决技": ("大招", "必杀技", "终结技"),
    "星鸣技": ("小技能", "战技"), "星携技": ("切人技", "换人技"), "架势": ("韧性", "破韧", "架势槽"),
    "大世界难度": ("世界难度", "地图难度", "换难度", "切换难度", "星脉活跃度", "世界等级"),
}


class Missing(FileNotFoundError):
    """源文件不全。"""


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def join(parts, mark="、"):
    return mark.join(str(p) for p in parts if p)


class Paid:
    """按解包目录里的付费名单再筛一遍，记下筛掉多少。名单只在本机，仓库里不抄。"""

    def __init__(self, path):
        self.rules = runpy.run_path(str(path))
        self.words = re.compile("|".join(re.escape(w) for w in PAID_WORDS if w not in HARMLESS))
        self.dropped = Counter()

    def rows(self, table, rows):
        ids = {*self.rules["PAID_ROW_IDS"].get(table, ()), *self.rules["PAID_TEXT_ROWS"].get(table, ())}
        column, pattern = self.rules["PAID_ROW_KEYS"].get(table, ("", ""))
        blank = self.rules["PAID_TEXT_COLS"].get(table, ())
        kept = []
        for row in rows:
            if row.get("id") in ids:
                self.dropped["编号在名单里"] += 1
            elif column and re.search(pattern, str(row[column])):
                self.dropped["常量在名单里"] += 1
            else:
                kept.append({**row, **dict.fromkeys(blank, "")} if blank else row)
        return kept

    def icon(self, path):
        hit = bool(path and self.rules["paid_name"](path))
        self.dropped["图标是付费的"] += hit
        return hit

    def texts(self, parts):
        """几段话里提到付费的那几段拿掉。"""
        kept = [p for p in parts if not self.words.search(p)]
        self.dropped["文字提到付费"] += len(parts) - len(kept)
        return kept


class Sources:
    """读源文件。缺的给空内容，由 build 决定停不停；配置表的文字列换成中文，付费的行在这里就拿掉。"""

    def __init__(self, harvest):
        self.root = Path(harvest)
        self.missing = [{"file": name, "lost": lost} for name, lost in SOURCES.values() if not (self.root / name).is_file()]
        if any(m["file"] == SOURCES["paid"][0] for m in self.missing):
            raise Missing(f"缺付费名单 {SOURCES['paid'][0]}，不建库。")
        self.paid = Paid(self.root / SOURCES["paid"][0])
        banned = [name for name, _ in SOURCES.values() if Path(name).stem in self.paid.rules["EXCLUDED"]]
        if banned:
            raise ValueError(f"{banned} 是付费表，不能拿来建库")
        self.data, self.tables = {}, {}

    def __call__(self, key):
        if key not in self.data:
            path = self.root / SOURCES[key][0]
            self.data[key] = json.loads(path.read_bytes()) if path.is_file() else {}
        return self.data[key]

    def rows(self, key):
        if key not in self.tables:          # 只筛一遍，付费的条数才不会重复数
            data = self(key)
            texts = data.get("texts", {}).get("zh-CN", {})
            columns = [c["name"] for c in data.get("columns", ()) if c.get("text")]
            self.tables[key] = [{**row, **{c: "|".join(texts.get(k, "") for k in str(row.get(c, "")).split("|")) for c in columns}}
                                for row in self.paid.rows(Path(SOURCES[key][0]).stem, data.get("rows", ()))]
        return self.tables[key]

    def listing(self):
        found = []
        for name, _ in SOURCES.values():
            if (self.root / name).is_file():
                raw = (self.root / name).read_bytes()
                found.append({"file": name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
        return found

    def version(self):
        """几份源文件写的资源版本要一致，不一致就是混了两次导出。"""
        seen = {key: re.match(r"\d+", str(self(key).get(field, ""))) for key, field in (("capture", "resource_version"), ("mounts", "version"))}
        seen = {key: match[0] for key, match in seen.items() if match}
        if len(set(seen.values())) != 1:
            raise ValueError(f"源文件的资源版本对不上或没写：{seen}")
        return next(iter(seen.values()))


class Book:
    """收条目和各张表的行。条目有一行简介、按常用程度排好的几行话、给程序用的数。"""

    def __init__(self):
        self.rows, self.alias = [], set()
        self.site, self.habitat, self.odds, self.way, self.tier, self.port, self.nest = [], [], [], [], [], [], []

    def add(self, kind, code, name, brief, lines, data=None, alias=(), family=None):
        item = len(self.rows) + 1
        lines = [line for line in lines if line]
        body = norm(name + brief + "".join(lines))
        self.rows.append((item, kind, str(code), name, brief, dump(lines), dump(data or {}), family or f"{kind}:{code}", body))
        self.alias.update((key, item) for key in map(norm, (name, code, *alias)) if key)
        return item


class Elements:
    """属性名和克制关系。"""

    def __init__(self, combat):
        self.name = {e["id"]: e["abbr"] for e in combat.get("elements", ())}
        matrix = combat.get("restraint_matrix", {"element_ids": [], "values_permyriad": []})
        self.beats = {a: [b for b, v in zip(matrix["element_ids"], row) if v > 0]
                      for a, row in zip(matrix["element_ids"], matrix["values_permyriad"])}
        self.gain = number(max((v for row in matrix["values_permyriad"] for v in row), default=0) / 100)

    def text(self, ids):
        return join((self.name.get(i) for i in ids if i), "/") + "属性" if any(ids) else "无属性"

    def fears(self, ids):
        """哪些属性克它。几种属性叠在一起怎么算，教程只说「综合计算」，所以按每种分开写。"""
        return join((f"{self.name[i]}怕{join(self.name[a] for a, hit in self.beats.items() if i in hit)}" for i in ids if i and i in self.name), "；")


def one_line(text):
    """几行并成一行：上一行没有标点就补一个分号。"""
    out = ""
    for part in filter(None, map(str.strip, text.split("\n"))):
        out += ("；" if out and out[-1] not in "，。；：！？~、…" else "") + part
    return out


def cleaner(combat):
    """去掉颜色、链接、图片标记；按键占位换成按键名。"""
    keys = dict(KEYS)
    for row in combat.get("keybindings", {}).get("pc_default_from_settings_table", ()):
        if row["default_key"]:
            keys.update(dict.fromkeys(row.get("input_actions") or (), KEYS.get(row["default_key"], row["default_key"])))

    def clean(text):
        text = re.sub(r"<actionkey(?:hold)?>(?:[^<]*/)?([^<]*)</actionkey(?:hold)?>", lambda m: f"【{keys.get(m[1], m[1])}】", text or "")
        return one_line(re.sub(r"</?(?:color|link|img|size|b|i|u)\b[^>]*>", "", text))
    return clean


def role_names(combat, whole=False):
    """招式种类的中文名：「甲·乙(丙)」只留「甲」；whole 时留「甲·乙」。"""
    names = combat.get("enums", {}).get("skill_role_zh", {})
    return {role: re.split(r"[(（]" if whole else r"[·(（]", name)[0] for role, name in names.items()}


def kibo_names(src):
    return {k["id"]: k["name"]["zh-CN"] for k in src("capture").get("kibo_species", ())}


def family(src, name):
    """同名的奇波、敌人、首领、坐骑是同一样东西；和角色同名的是那个角色的剧情形态，跟着角色走。"""
    return ("角色:" if any(c["name"] == name for c in src("combat").get("characters", ())) else "名字:") + name


def add_skills(src, book, clean):
    """技能说明一律用本机 skill_level 表：公开整理件缺了不少文字。返回 编号 → 给角色、奇波卡片用的几样。"""
    combat = src("combat")
    levels = defaultdict(dict)
    for row in src.rows("skill_level"):
        levels[str(row["skillId"])][row["level"]] = row
    names = {("hero", str(c["id"])): c["name"] for c in combat.get("characters", ())}
    names.update({("kibo", str(i)): name for i, name in kibo_names(src).items()})
    roles = {**ROLES, **role_names(combat)}
    skills = combat.get("skills", {})
    found = {}
    for code, s in skills.items():
        users = [u.split(":") for u in s["used_by"] if u.count(":") == 2]
        users = list(dict.fromkeys((names[kind, i], roles.get(role, role)) for kind, i, role in users if (kind, i) in names and role != "ui"))
        owners = list(dict.fromkeys(owner for owner, _ in users))
        role = users[0][1] if users else ""
        name = s["name_zh"] or ""
        if not name or INTERNAL.match(name):
            name = f"{owners[0]}的{role}" if users else f"没标是谁的招式 {code}"
        rows = [levels[code][n] for n in sorted(levels.get(code, ()))]
        values = [str(r["value"]).split("|") for r in rows] or [[]]
        labels = str(rows[0]["name"]).split("|") if rows else []
        raw = next((r["skillDescribe"] for r in rows if r["skillDescribe"]), "")
        # 子招式借用主招式的说明，自己只有一个数，其余的空着
        text = re.sub(r"\{(\d+)\}", lambda m: values[0][int(m[1])] if int(m[1]) < len(values[0]) else "（没写）", clean(raw))
        parent = skills.get(str(s.get("parent")), {}).get("name_zh") if s.get("description_in_parent") else None
        cool, energy = s["logic"]["cool_down_ms"] / 1000, s["logic"]["sp_cost"]
        cost = join((cool and f"冷却 {number(cool)} 秒", energy and f"要 {energy} 能量"), "，")
        grow = [f"{label or f'第 {i} 项'} {a}→{b}" for i, (label, a, b) in enumerate(zip_longest(labels, values[0], values[-1]), 1)
                if a and b and a != b]
        whose = join(owners[:3]) + (f"等 {len(owners)} 个" if len(owners) > 3 else "")
        # 表里的 element 不是伤害属性：88 个角色招式里 60 个和说明对不上。属性只看说明里写的
        book.add("技能", code, name, join((whose and f"{whose}的{role}", cost), "，") or "没标是谁用的",
                 [text or (f"说明写在「{parent}」里。" if parent else "表里没有说明文字。"), grow and f"升到 {rows[-1]['level']} 级：{join(grow)}"],
                 {"owners": owners[:6], "role": role, "described_in": parent, "cool_down_s": cool, "energy": energy,
                  "max_level": rows[-1]["level"] if rows else None, "values": {"labels": labels, "first": values[0], "last": values[-1]},
                  "more": {"hold_ms": s["logic"].get("hold_trigger_time_ms", 0),
                           "levels": [{"level": r["level"], "values": v} for r, v in zip(rows, values)]}},
                 [owner + role for owner, role in users])
        found[code] = {"name": name, "text": text, "cost": cost}
    return found


def add_characters(src, book, elements, skill):
    combat, team = src("combat"), src("combat_ext").get("team_recommend", {})
    kibo, whys = kibo_names(src), team.get("formation_petsell_types", {})
    roles = role_names(combat, whole=True)
    for c in combat.get("characters", ()):
        moves, long = [], []
        for role in ("skill", "ultimate", "exit", "entry", "attack"):
            p = c["combat_profile"].get(role)
            s = p and skill.get(str(p["skill"]))
            if not s:
                continue
            cost = join((p["cd_ms"] and f"冷却 {number(p['cd_ms'] / 1000)} 秒", p["sp_cost"] and f"要 {p['sp_cost']} 能量",
                         p["trigger"] == "Up" and "松开按键才出手"), "，")
            title = roles.get(role, role)
            long.append(s["text"] and f"{title}：{s['text']}")
            moves.append(({"role": title, "name": s["name"], "skill": p["skill"], "cool_down_s": p["cd_ms"] / 1000, "energy": p["sp_cost"],
                           "on_release": p["trigger"] == "Up"}, f"{title}「{s['name']}」" + (f"（{cost}）" if cost else "")))
        advice = team.get("heroes", {}).get(str(c["id"]), {}).get("recommended_kibo", ())
        advice = [(kibo[pet], whys.get(str(why), "")) for why, pet in advice if pet in kibo]
        passive = dict.fromkeys(f"被动：{skill[str(p)]['text']}" for p in c["passive_skills"] if skill.get(str(p), {}).get("text"))
        own = kibo.get(int(c.get("exclusive_kibo") or 0))
        book.add("角色", c["id"], c["name"] + {"female": "（女）", "male": "（男）"}.get(c.get("gender"), ""),
                 join((elements.text([c["element"], c["sub_element"]]), c["profession_name"], c["weapon_type_name"]), "，"),
                 [join((text for _, text in moves), "；"), advice and "官方推荐带：" + join(f"{k}（{why}）" if why else k for k, why in advice),
                  own and f"专属奇波：{own}", *passive, *long],
                 {"element": elements.name.get(c["element"]), "sub_element": elements.name.get(c["sub_element"]), "profession": c["profession_name"],
                  "weapon": c["weapon_type_name"], "rarity": c["rarity"], "moves": [move for move, _ in moves],
                  "recommended_kibo": [{"name": k, "why": why} for k, why in advice], "exclusive_kibo": own},
                 [c["name"], c.get("english_name") or ""], family=family(src, c["name"]))


def inside(x, z, polygon):
    hit = False
    for (x1, z1), (x2, z2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (z1 > z) != (z2 > z) and x < (x2 - x1) * (z - z1) / (z2 - z1) + x1:
            hit = not hit
    return hit


class Atlas:
    """地名：某个点在哪片大区、哪处小地方，离它最近的传送点叫什么。"""

    def __init__(self, src):
        self.region = {r["id"]: r for r in src("regions") or () if r["name"]}
        self.nodes = [{"id": m["landing"]["id"], "name": m["name"], "scene": m["landing"]["scene"], "x": m["landing"]["x"], "z": m["landing"]["z"],
                       "region": m["region"], "type": m["type_name"]}
                      for m in src("markers") or () if m["type"] in NODE_TYPES and m["landing"] and m["landing"]["type"] == 2 and not m["hidden"]]

    def area(self, code):
        """小分区往上找到大区；不在任何大区里的返回空。"""
        row = self.region.get(code)
        while row and row["kind"] != "region":
            row = self.region.get(row["parent"])
        return row["name"] if row else ""

    def at(self, kind, scene, x, z):
        """这个点落在哪个大区（region）或小地方（place）里。"""
        return next((r["name"] for r in self.region.values() if r["kind"] == kind and r["scene"] == scene and inside(x, z, r["polygon_xz"])), "")

    def node(self, scene, x, z):
        """最近的传送点：(名字, 从它往哪边走, 多少米)。世界坐标 x 往东、z 往北。"""
        near = min((n for n in self.nodes if n["scene"] == scene), key=lambda n: math.hypot(x - n["x"], z - n["z"]), default=None)
        if near is None:
            return "", "", None
        east, north = x - near["x"], z - near["z"]
        return near["name"], WAYS[round(math.atan2(-north, east) / (math.pi / 4)) % 8], round(math.hypot(east, north))


class Levels:
    """某个刷新点的怪在每一档难度下多少级。规则来自客户端代码：先看刷新点第一个分区有没有单独的等级组，没有就用默认组。"""

    def __init__(self, src):
        self.table = {(r["groupid"], r["difficultLv"], r["mapid"]): r["monsterLevel"] for r in src.rows("tier_level")}
        self.tiers = defaultdict(list)
        for r in src.rows("tier_city"):
            self.tiers[r["mapid"]].append(r["difficultLv"])

    def at(self, point, policy):
        tiers = self.tiers[point["scene"]]
        if policy["type"] == 2:             # 固定等级，不跟难度走
            return {str(n): policy["param"] for n in tiers}
        if policy["type"] != 1:             # 跟任务、副本走的，表里查不到
            return {}
        special = dict(part.split("#")[:2] for part in str(policy.get("area_param") or "").split("|") if "#" in part)
        group = int(special.get(str(point["areas"][0]), policy["param"]) if point["areas"] else policy["param"])
        found = {str(n): self.table.get((group, n, point["scene"])) for n in tiers}
        return {n: level for n, level in found.items() if level is not None}


def moment(point, day=""):
    """这个点什么时候才有怪：「任务「某某」做到节点 3 以后、夜晚」。一直都有的是空的。"""
    found = []
    for c in point["appear"]["decoded"]:
        if c["code"] == 2010:
            hours = tuple(map(int, c["params"][:2]))
            found.append({(6, 18): "白天", (18, 6): "夜晚"}.get(hours, f"{hours[0]}–{hours[1]} 点"))
        elif c["code"] == 12045:
            found.append(f"任务「{c['task_name']}」做到节点 {c['params'][1]} 以后")
        else:
            found.append(f"{c['text']}以后")
    return join(dict.fromkeys((*found, day)))


def members(point):
    """这个点上会有哪些怪：[(平均几只, 阶段, 什么时候, 出不出特殊, 怪)]。阶段 0 一直是这批，1 做完条件任务之前，2 之后。
    随机点按各组的机会算；分白天夜晚的各算一半。"""
    if not point["random"]:
        day = (point["group"] or {}).get("appear_time") or ""
        return [(1., 0, moment(point, day if day in DAY.values() else ""), not point["no_special"], s) for s in point["species"]]
    after = point["random"].get("after_condition") or ()
    return [(g["prob"] / len(parts), phase, moment(point, DAY.get(part["time"], "")), not s["group_no_special"], s)
            for phase, parts in ((1 if after else 0, point["random"]["by_time"]), (2, after)) for part in parts for g in part["groups"]
            for s in point["species"] if (s["group"], s["time"]) == (g["group"], part["time"])]


def add_spawns(src, book, atlas):
    """群落（会打架的）和站着不动的奇波。返回 奇波编号或名字 → {群落编号: 平时在不在}。"""
    special, levels = src("special"), Levels(src)
    for key, rows, column in (("pet", special.get("species", ()), "id"), ("enemy", special.get("boss_special_prob", ()), "monster")):
        book.odds += [(f"{key}:{r[column]}", r["name"], dump(r["refresh_daily_ppm"]), dump(r["refresh_once_ppm"]))
                      for r in rows if r["refresh_daily_ppm"] and r["refresh_once_ppm"]]
    weighted = {row[0] for row in book.odds}
    where = defaultdict(dict)

    def add_site(code, kind, points, switch=""):
        scene = points[0]["scene"]
        x, y, z = (sum(p[k] for p in points) / len(points) for k in "xyz")
        area = next(filter(None, (atlas.area(p["region"]) for p in points)), "") or atlas.at("region", scene, x, z)
        book.site.append((len(book.site) + 1, code, kind, scene, area, atlas.at("place", scene, x, z), x, y, z, *atlas.node(scene, x, z), len(points),
                          int(any(p.get("category") == "boss" for p in points)), switch))
        return len(book.site)

    def add_heads(site, heads):
        for row, count in heads.items():
            book.habitat.append((site, *row, count))
            for key in row[:2]:
                where[key][site] = where[key].get(site, False) or not row[5]
    groups = defaultdict(list)
    for p in src("spawns") or ():
        groups[p["cluster"]].append(p)
    for cluster, points in sorted(groups.items()):
        lucky = [p["random"] for p in points if p["random"] and p["random"].get("after_condition")]
        heads = Counter()
        for p in points:
            for share, phase, when, may, s in members(p):
                odds = f"enemy:{s['enemy']}" if f"enemy:{s['enemy']}" in weighted else f"pet:{s['pet']}"
                level = dump(levels.at(p, s["level_policy"]))
                heads[s["pet"], s["name"] or s["enemy_name"], int(may and odds in weighted), phase, when, int(p["init_hidden"]), level, odds] += share
        add_heads(add_site(f"群落{cluster}", "群落", points, join(dict.fromkeys(c["text"] for r in lucky for c in r["common_condition"]))), heads)
    still = {(p["scene"], p["object"]): p for p in src("standing") or ()}
    for c in src("standing_groups").get("clusters", ()):
        points = [still[c["scene"], o] for o in c["objects"] if (c["scene"], o) in still]
        if points:
            add_heads(add_site(f"站立{c['id']}", "站立", points),
                      Counter((p["pet"], p["name"], 0, 0, moment(p), p["init_status"], "{}", f"pet:{p['pet']}") for p in points if p["pet"]))
    return where


def spots_text(book, sites, want="群落"):
    """「某图 3 群（甲地、乙地）」，卡片里的一行。sites：群落编号 → 平时在不在。"""
    found = [book.site[i - 1] for i in sorted(sites) if sites[i] and book.site[i - 1][2] == want]
    lines = []
    for scene, (_, name) in MAPS.items():
        areas = Counter(row[4] for row in found if row[3] == scene)
        if areas:
            lines.append(f"{name} {areas.total()} 群" + (f"（{join(a for a, _ in areas.most_common(3))}）" if any(areas) else ""))
    return join(lines)


def add_kibo(src, book, elements, skill, where):
    rows = {str(k["id"]): k for k in src("capture").get("kibo_species", ())}
    moves = {str(k["id"]): k for k in src("combat").get("kibo_specials", ())}
    more = {str(r["id"]): r for r in src.rows("pet")}
    dna = {r["id"]: r["name"] for r in src.rows("pet_dna")}
    attr = {r["id"]: r["name"] for r in src("combat_ext").get("battle_attributes", ())}
    items = {str(r["id"]): r["name"] for r in src.rows("common_item")}
    names = {code: k["name"]["zh-CN"] for code, k in rows.items()}
    table = {code: (names[code], k["pet_group"], k["stage"], str(k["evo_from"] or ""), str(k["evo_next"] or ""),
                    k["is_special_individual"], k["catchable"]) for code, k in rows.items()}

    def step(a, b):
        """进化的一步：「 →（20 级，要「某物」×1） 乙」。"""
        level, wants = rows[a]["evo_level_need"], join(f"「{items.get(str(i['id']), i['id'])}」×{i['amount']}" for i in rows[a]["evo_items"])
        need = join((level and f"{level} 级", wants and f"要{wants}"), "，")
        return f" →{f'（{need}）' if need else ''} {names[b]}"

    def picks(code, column, titles):
        return [titles[int(i)] for i in str(more.get(code, {}).get(column) or "").split("|") if i.isdigit() and int(i) in titles]
    for code, k in rows.items():
        line = lineage(code, True, table=table)
        use = {role: [skill[str(i)] for i in moves.get(code, {}).get(f"{role}_skills", ()) if str(i) in skill]
               for role in ("signature", "trait", "joint")}
        hint = (k["how_to_get"] or {}).get("zh-CN", "")
        sites = where.get(k["id"], {})
        spots, still = (spots_text(book, sites, want) for want in ("群落", "站立"))
        rare = f"平时在野外见不到，剧情或任务里有 {len(sites)} 处。{hint}" if sites else f"野外没有它的刷新点。{hint}"
        hp = (k["catch_hp"] or 0) / 100
        catch = "不能星结" if not k["catchable"] else f"能星结，血量要先打到 {number(hp)}% 以下" if 0 < hp < 100 else "能星结，满血也行"
        genes = list(dict.fromkeys(name.split("·")[0] for name in picks(code, "dnaRecommend", dna)))
        traits = picks(code, "attrRecommend", attr)
        book.add("奇波", code, names[code], join((elements.text(k["element"]), k["codex_no"] and f"图鉴 {k['codex_no']} 号", catch), "，"),
                 ["进化：" + names[line[0]] + "".join(step(a, b) for a, b in zip(line, line[1:])) if len(line) > 1 else "",
                  join((spots and f"能打的群落：{spots}", still and f"站着不动的：{still}"), "；") or rare,
                  *(f"专属技「{s['name']}」：{s['text']}" + (f"（{s['cost']}）" if s["cost"] else "") for s in use["signature"]),
                  *(f"特性「{s['name']}」：{s['text']}" for s in use["trait"] if s["text"]),
                  genes and f"官方推荐因子：{join(genes)}", traits and f"官方推荐属性：{join(traits)}",
                  *(f"合击技「{s['name']}」：{s['text']}" for s in use["joint"] if s["text"]),
                  k["race_name"] and f"种族：{join(k['race_name'])}，第 {k['stage']} 阶段"],
                 {"codex": k["codex_no"], "element": [elements.name.get(e) for e in k["element"]], "stage": k["stage"], "catchable": k["catchable"],
                  "catch_hp_percent": hp, "line": [{"code": i, "name": names[i]} for i in line], "hint": hint,
                  "recommended_genes": genes, "recommended_attributes": traits,
                  "more": {"race": k["race_name"], "innate_genes": [d["name"] for d in k["innate_dna"]],
                           "flash_genes": [d["name"] for d in k["special_dna"]]}},
                 [k["name"].get("ja-JP") or ""], family=family(src, names[code]))


def add_enemies(src, book, elements, where):
    """敌人按名字合成一条：同名的普通、精英、首领版本列在一起。"""
    groups, stages = defaultdict(list), defaultdict(set)
    for e in src("combat").get("enemies", {}).values():
        groups[e["name_zh"]].append(e)
    for row in book.rows:
        if row[1] == "关卡":
            for enemy in json.loads(row[6])["enemies"]:
                stages[enemy].add(row[3])
    for name, rows in groups.items():
        rows.sort(key=lambda e: (e["enemy_type"], e["id"]))
        types = Counter(MONSTERS.get(e["enemy_type"], "没标种类") for e in rows)
        element, code = rows[0]["elements"], rows[0]["id"]
        joint = next((e["joint_attack_points_permyriad"] for e in rows if e["joint_attack_points_permyriad"]), ())
        stance = "有架势槽，能打空" + (f"；合击点在 {join(number(p / 100) for p in joint)}% 处" if joint else "")
        catch = join((number(hp / 100) for hp in sorted({e["catch_hp"] for e in rows if e["catch_hp"]})), "/")
        fears, spots, at = elements.fears(element), spots_text(book, where.get(name, {})), sorted(stages.get(name, ()))
        book.add("敌人", code, name or f"没名字的敌人 {code}",
                 join((join((f"{t} {n} 种" if n > 1 else t for t, n in types.items()), "/"), elements.text(element)), "，"),
                 [fears and f"克它的属性：{fears}（各 +{elements.gain}% 伤害）", stance if any(e["stance_breakable"] for e in rows) else "没有架势槽",
                  catch and f"有的版本血量要先打到 {catch}% 以下才能星结", spots and f"大世界：{spots}", at and f"关卡：{join(at[:6])}"],
                 {"element": [elements.name.get(i) for i in element], "stages": at[:12], "variants": [
                     {"code": e["id"], "type": MONSTERS.get(e["enemy_type"]), "stance": bool(e["stance_breakable"]),
                      "catch_hp_percent": e["catch_hp"] / 100, "kibo": e["pet_id"]} for e in rows]},
                 [e["id"] for e in rows], family=family(src, name))


def average(drops, code, seen=()):
    """一组掉落平均给多少：每个子组按权重出一条；类型 27 是再开一组。用到没查清的数量策略时返回 None。"""
    if code in seen:
        raise ValueError(f"掉落组 {code} 自己套自己")
    total = Counter()
    for rows in drops.get(code, {}).values():
        weight = sum(r["weight"] for r in rows)
        for r in rows:
            if r["tacticsGroup"] or r["tacticsWeight"] or r["tacticsValue"] or r["allowanceValue"]:
                return None
            count = r["weight"] / weight * (r["minValue"] + r["maxValue"]) / 2 if weight else 0
            if r["type"] == 27:
                deeper = average(drops, r["itemId"], (*seen, code))
                if deeper is None:
                    return None
                for key, n in deeper.items():
                    total[key] += count * n
            elif r["type"]:
                total[f"{r['type']}:{r['itemId']}"] += count
    return total


def add_items(src, book):
    """材料、装备和星结卡。返回 (类型:编号 → (条目编号, 名字), 没名字没收的条数)。"""
    wear = {r["id"]: r for r in src.rows("accessory")}
    tables = {3: {r["id"]: r for r in src.rows("common_item")}, 15: wear,
              33: {r["id"]: wear.get(r["accessoryId"]) for r in src.rows("accessory_customed")}}      # 33 是定制装备，编号全都对得上
    listed = {r["id"] for r in src("common_item").get("rows", ())}
    cards = {c["item_id"]: c for c in src("capture").get("starlink_cards", ())}
    wanted = dict(src("growth").get("items", {}))
    wanted.update({f"3:{i}": {"type": 3, "id": i, "name": c["name"]["zh-CN"]} for i, c in cards.items()})
    for k in src("capture").get("kibo_species", ()):          # 进化要的材料
        wanted.update({f"3:{i['id']}": {"type": 3, "id": int(i["id"]), "name": ""} for i in k["evo_items"] if i["table"] == "common_item"})
    found, nameless = {}, 0
    for key, item in wanted.items():
        row = tables.get(item["type"], {}).get(item["id"]) or {}
        if item["type"] == 3 and not row and item["id"] in listed:        # 刚才按付费名单拿掉的
            continue
        name = row.get("name") or item["name"]
        nameless += not name
        if not name or src.paid.icon(row.get("icon")):
            continue
        card = cards.get(item["id"], {}) if item["type"] == 3 else {}
        official = src.paid.texts([way for way in str(row.get("wayDesc", "")).split("|") if way]) or card.get("obtain_hint", [])
        kind = {33: "装备", 15: "装备", 10: "货币", 14: "奇波蛋", 5: "奇波"}.get(item["type"]) or row.get("tag") or "道具"
        power = card and ("必定成功，但会把奇波变成别的样子" if card["is_fixed"] else f"捕捉系数 {card['catch_value']}（越大越容易）")
        found[key] = book.add("材料", key, name, join((kind, power), "，"),
                              [*src.paid.texts([one_line(row.get("desc") or "")]), official and "游戏里写的途径：" + join(official)],
                              {"type": kind, "official": official, "catch_value": card.get("catch_value")}), name
    return found, nameless


def add_stages(src, book, elements, items):
    """关卡：同名的几个难度合成一条；每次平均给多少按掉落表算。返回有几个宝箱在没名字的副本里。"""
    growth, types = src("growth"), {r["id"]: r["name"] for r in src.rows("entrust_type")}
    drops = defaultdict(lambda: defaultdict(list))
    for r in src.rows("drop"):
        drops[r["dropId"]][r["dropGroupId"]].append(r)
    enemies = {s["dungeon"]: s["enemies"] for s in src("combat").get("stages", ())}
    chests = {int(c["world_filter"].split("|")[1]): c for c in growth.get("stamina_chests", ())}
    groups = defaultdict(list)
    for s in growth.get("stages", ()):
        groups[s["kind"], s["name"]].append({
            "tag": s.get("tag_name") or "", "no": s.get("diff") or s.get("difficulty") or 1,
            "tier": s.get("diff_name") or str(s.get("difficulty") or ""), "dungeon": s["dungeon"],
            "level": int(s["recommended_level"] or 0), "stars": s["star_rewards"]})
    for r in src.rows("entrust"):
        groups["entrust", r["name"]].append({"tag": r["subName"], "no": 1, "tier": "", "dungeon": r["dungeonId"], "level": r["level"], "stars": []})

    def way(key, name, label, no, tier, level, cost, expect, once, rank):
        if key in items:
            book.way.append((items[key][0], name, label, no, tier, level, dump(cost), expect, once, rank))

    def opened(chest):
        """开一次宝箱：(花什么, {东西: 平均几个})。界面上写着会给、掉落表里没数量的记 None。"""
        shown = {f"{r['type']}:{r['id']}": None for r in chest["rewards"] if r.get("name") or r["type"] == 33}
        return [{"name": c["name"], "count": c["count"]} for c in chest["cost"]], {**shown, **(average(drops, chest["drop"]) or {})}
    for (kind, name), rows in groups.items():
        rows.sort(key=lambda s: s["no"])
        label, tag = types.get(STAGE_TYPES[kind], ""), rows[0]["tag"]
        source, tiers = f"{label} {tag}" if kind == "entrust" else label, []
        for s in rows:
            cost, got = opened(chests.pop(s["dungeon"])) if s["dungeon"] in chests else ([], {})
            for key, expect in got.items():
                way(key, name, source, s["no"], s["tier"], s["level"], cost, expect, 0, list(STAGE_TYPES).index(kind))
            for r in (r for star in s["stars"] for r in star if r.get("count")):
                way(f"{r['type']}:{r['id']}", name, f"{source}，首次达成星级", s["no"], s["tier"], s["level"], [], r["count"], 1, 0)
            tiers.append({"tier": s["tier"], "level": s["level"], "dungeon": s["dungeon"], "cost": cost,
                          "drops": [{"name": items[key][1], "expect": n} for key, n in got.items() if key in items]})
        low, top = tiers[0], tiers[-1]
        foes = {e["name_zh"]: e for s in rows for e in enemies.get(s["dungeon"], ())}
        fears = join(dict.fromkeys(elements.fears(e["elements"]) for e in foes.values() if e["type"] <= 2), "；")
        given = join(f"{d['name']} {number(d['expect'])}" if d["expect"] else d["name"] for d in top["drops"])
        level = f"推荐 {low['level']}{'' if low['level'] == top['level'] else f'–{top["level"]}'} 级" if top["level"] else ""
        book.add("关卡", low["dungeon"], name, join((join((label, tag), "·"), len(rows) > 1 and f"{len(rows)} 个难度", level), "，"),
                 [foes and "敌人：" + join(f"{n}（{join((MONSTERS.get(e['type']), elements.text(e['elements'])), '，')}）" for n, e in foes.items()),
                  fears and f"首领和精英怕的属性：{fears}",
                  join((top["cost"] and f"每次 {cost_text(top['cost'])}", given and f"{'最高难度' if len(rows) > 1 else ''}平均每次给：{given}"), "，")],
                 {"type": label, "enemies": list(foes), "cost": top["cost"], "drops": top["drops"], "levels": [t["level"] for t in tiers],
                  "more": {"tiers": tiers}},
                 [tag if kind == "entrust" else "", *(s["dungeon"] for s in rows)])
    for dungeon, chest in chests.items():
        cost, got = opened(chest)
        for key, expect in got.items():
            way(key, f"没名字的副本 {dungeon}", NAMELESS, 1, "", None, cost, expect, 0, 8)
    for d in growth.get("world_difficulty_drop", ()):
        low, high = d["level_range"]
        name, tier = f"打大世界的{MONSTERS.get(d['monster_type'], '其他')}怪", f"{low}–{high} 级" if high < 999 else f"{low} 级以上"
        for key, expect in (average(drops, d["drop"]) or {}).items():
            way(key, name, "大世界", low, tier, None, [], expect, 0, 9)
    boss = {f"{b['scene']}|{b['object']}": b["name"] for b in src("bosses") or ()}
    for c in growth.get("boss_first_chests", ()):
        for r in gifts(c):
            way(f"{r['type']}:{r['id']}", f"首次打赢{boss.get(c['world_filter'], '首领')}", "首领首通", 1, "", None, [], r["count"], 1, 1)
    return len(chests)


def gifts(chest):
    """首通宝箱里写明了数量的东西。付费货币那一行没有编号，不列。"""
    return [r for r in chest.get("rewards", ()) if r.get("id") and r.get("name") and (r.get("count") or 0) > 0]


def add_bosses(src, book, elements, atlas):
    info = {b["id"]: b for b in src("bosses") or ()}
    tiers = {(r["mapid"], r["difficultLv"]) for r in src.rows("tier_city")}
    chests = {c["world_filter"]: c for c in src("growth").get("boss_first_chests", ())}
    for b in src("combat").get("world_bosses", ()):
        at, scene = info.get(b["id"], {}), b["scene"]
        pos, area = at.get("position") or {}, atlas.area(at.get("region"))
        node, way, away = atlas.node(scene, pos["x"], pos["z"]) if pos else ("", "", None)
        levels = {str(n): v for n, v in b["levels_by_world_difficulty"] if not tiers or (scene, n) in tiers}
        first = join(f"{r['name']} {r['count']}" for r in gifts(chests.get(f"{scene}|{at.get('object')}", {})))
        blocked, fears, hp = (at.get("group") or {}).get("no_special_kibo"), elements.fears(b["element"]), (b["catch_hp"] or 0) / 100
        book.add("首领", b["id"], b["name_zh"],
                 join((join((MAPS[scene][1], area), "·"), node and f"离{node}{way} {away} 米", elements.text(b["element"])), "，"),
                 ["每档难度的等级：" + join(f"{n} 档 {v}" for n, v in levels.items()), fears and f"克它的属性：{fears}",
                  f"战场半径 {b['battle_radius_m']} 米，走出去就脱战", hp and f"血量打到 {number(hp)}% 以下才能星结",
                  {True: "不会刷出特殊的", False: "有机会刷出特殊的"}.get(blocked), first and f"首次打赢给：{first}"],
                 {"map": MAPS[scene][1], "area": area, "x": pos.get("x"), "z": pos.get("z"), "levels": levels,
                  "battle_radius_m": b["battle_radius_m"], "catch_hp_percent": hp or None,
                  "can_be_special": None if blocked is None else not blocked},
                 [b["enemy_name_zh"]], family=family(src, b["enemy_name_zh"]))


class Living:
    """一片地方有几群、几群能出特殊、哪些奇波最多。平时不出现的不数；随机点只数换过以后的那一批。"""

    def __init__(self, book):
        self.heads, self.lucky = defaultdict(Counter), set()
        for site, pet, name, special, phase, _, hidden, _, _, count in book.habitat:
            if phase != 1 and not hidden:
                self.heads[site][name or "没名字的", bool(pet)] += count
                self.lucky.update([site] if special else [])
        self.sites = [s for s in book.site if s[2] == "群落" and s[0] in self.heads]

    def count(self, test):
        ids = [s[0] for s in self.sites if test(s)]
        total = sum((self.heads[i] for i in ids), Counter()).most_common()
        kibo, foes = ([{"name": name, "count": round(n, 1)} for (name, is_kibo), n in total if is_kibo is want][:8] for want in (True, False))
        return {"groups": len(ids), "special_groups": len(self.lucky.intersection(ids)), "kibo": kibo, "foes": foes}


def living_text(live):
    if not live["groups"]:
        return ""
    kibo, foes = (join(f"{k['name']} {number(k['count'])}" for k in live[key][:5]) for key in ("kibo", "foes"))
    return join((f"群落 {live['groups']} 个，{live['special_groups']} 个能出特殊", kibo and f"奇波最多的：{kibo}", foes and f"别的敌人：{foes}"), "；")


def add_places(src, book, atlas):
    """整张图、大区、小地方、内部分区、传送点；另把全部能传送的落点存成表。"""
    names = {n["id"]: n["name"] for n in atlas.nodes}
    book.port += [(p["id"], p["scene"], names.get(p["id"], p["name"]), p["x"], p["y"], p["z"])
                  for p in src("teleports").get("points", ()) if p["teleportable"]]
    living, lairs, merged = Living(book), defaultdict(list), defaultdict(list)
    for b in src("bosses") or ():
        lairs[b["scene"]].append((b["name"], atlas.area(b["region"]), atlas.at("place", b["scene"], b["position"]["x"], b["position"]["z"])))
    for r in atlas.region.values():
        if r["scene"] in MAPS:
            area = atlas.area(r["parent"]) if r["kind"] == "zone" and re.fullmatch(r"[\d-]+", r["name"]) else ""      # 「1-4」前面补上大区名
            merged[r["scene"], area + r["name"]].append(r)
    for scene, (code, name) in MAPS.items():
        areas = [r["name"] for r in atlas.region.values() if r["scene"] == scene and r["kind"] == "region"]
        nodes = [n["name"] for n in atlas.nodes if n["scene"] == scene]
        live = living.count(lambda s: s[3] == scene)
        if areas:
            book.add("地点", scene, name, "整张大地图",
                     [f"大区：{join(areas)}", living_text(live), nodes and f"能传送的节点 {len(nodes)} 个：{join(nodes)}",
                      lairs[scene] and f"世界首领：{join(n for n, *_ in lairs[scene])}"],
                     {"map": name, "areas": areas, "ports": nodes, **live}, [code])
    sizes = {"region": "大区", "place": "小地方", "zone": "内部分区"}
    for (scene, title), rows in merged.items():
        rows.sort(key=lambda r: [*sizes, r["kind"]].index(r["kind"]))
        first, polygons, where = rows[0], [r["polygon_xz"] for r in rows], MAPS[scene][1]
        live = living.count(lambda s: s[3] == scene and any(inside(s[6], s[8], p) for p in polygons))
        nodes = [n["name"] for n in atlas.nodes if n["scene"] == scene and any(inside(n["x"], n["z"], p) for p in polygons)]
        boss = [n for n, *places in lairs[scene] if title in places]
        area = join(dict.fromkeys(atlas.area(r["parent"]) for r in rows))
        x, z = (round(sum(point[i] for p in polygons for point in p) / sum(map(len, polygons)), 1) for i in (0, 1))
        book.add("地点", first["id"], title + ("（主城一带）" if title == where else ""), join((join((where, area), "·"), sizes.get(first["kind"])), "，"),
                 [living_text(live), nodes and f"传送点：{join(nodes)}", boss and f"世界首领：{join(boss)}"],
                 {"map": where, "area": area, "x": x, "z": z, "ports": nodes, "bosses": boss, **live},
                 [title, *(r["id"] for r in rows)], family=f"地点:{first['parent']}" if first["kind"] == "zone" else None)      # 分区跟着大区走
    for n in atlas.nodes:
        if n["scene"] in MAPS:
            live = living.count(lambda s: s[3] == n["scene"] and s[9] == n["name"] and s[11] <= 200)
            home = merged.get((n["scene"], n["name"].split("·")[0]))
            book.add("地点", f"节点{n['id']}", n["name"], join((join((MAPS[n["scene"]][1], atlas.area(n["region"])), "·"), n["type"], "能传送过来"), "，"),
                     [live["groups"] and "200 米内" + living_text(live)], {"map": MAPS[n["scene"]][1], "x": n["x"], "z": n["z"], **live},
                     [f"{n['name']}传送点"], family=home and f"地点:{home[0]['id']}")


def add_nests(src, book, atlas):
    nests = src("nests").get("nests", ())
    groups = {g["group"]: g for g in src("nests").get("groups", ())}
    book.nest += [(n["id"], n["scene"], atlas.at("place", n["scene"], n["x"], n["z"]), n["x"], n["y"], n["z"]) for n in nests]
    for scene, (_, name) in MAPS.items():
        here = [n for n in nests if n["scene"] == scene]
        if not here:
            continue
        group = groups.get(here[0]["group"], {})
        eggs = {tier: [{"name": e["name"], "chance": e["prob"]} for e in sorted(action["entries"], key=lambda e: -e["prob"])]
                for tier, action in here[0]["actions_by_world_level"].items()}
        low = min(eggs, key=int)
        book.add("地点", f"{scene}-蛋巢", f"{name}的蛋巢", f"{len(here)} 个巢位，每次出 {group.get('quantity_per_round')} 个蛋",
                 [group.get("cycle", {}).get("text"), f"第 {low} 档难度出哪种蛋：" + join(f"{e['name']} {number(e['chance'] * 100)}%" for e in eggs[low][:6]),
                  "哪些巢这周有蛋由服务器定，表里没有。"],
                 {"map": name, "nests": len(here), "per_round": group.get("quantity_per_round"), "more": {"eggs": eggs}}, ["蛋巢", "奇波蛋巢"])


def add_mounts(src, book):
    for m in src("mounts").get("mounts", ()):
        ground, fly, hover = (m["derived"].get(k) for k in ("ground_speed_mps(35)", "fly_speed_mps(35*47)", "hover_vertical_target_mps"))
        book.add("坐骑", m["id"], m["name"],
                 join((join(m["moveType_meaning"], "/"), fly and f"平飞 {number(fly)} 米/秒", ground and f"地面 {number(ground)} 米/秒"), "，"),
                 [(ground or fly) and "速度是表里的基础值，个体有快慢" + ("；实飞量到的比表里快。" if m["hook_fly"] else "。"),
                  hover and f"只按升降时 {number(hover)} 米/秒", m["hook_fly"] and "人挂在下面飞，只按升降时和平飞一样快（实测）"],
                 {"moves": m["moveType_meaning"], "ground_mps": ground, "fly_mps": fly, "hover_mps": hover, "can_fly": m["can_fly"],
                  "hook_fly": m["hook_fly"], "glide": m["glide"]}, family=family(src, m["name"]))


def unlock_text(tasks, condition):
    """解锁条件写成人话，返回 (文字, 要多少星识等级)。只认「做完任务」和「任务做到哪个节点」两种。"""
    code, _, rest = condition.partition("#")
    task, _, step = rest.partition("#")
    row = tasks.get(task)
    if code not in ("2007", "12045") or not row:
        return f"条件 {condition}（没解出来）", None
    stars = next((int(part[5:]) for part in str(row["unlockcondition"]).split("|") if part.startswith("2004#")), None)
    text = f"任务「{row['name']}」做到节点 {step}" if step else f"做完任务「{row['name']}」"
    return text + (f"（星识 {stars} 级能接）" if stars else ""), stars


def add_tiers(src, book):
    """大世界难度：每档两张图各自的怪物等级、解锁条件、潜能上限、因子库、解锁后多出的奇波。"""
    tasks = {str(r["id"]): r for r in src.rows("task")}
    dna = {r["id"]: r["name"].split("·")[0] for r in src.rows("pet_dna")}
    kibo = {str(i): name for i, name in kibo_names(src).items()}
    pools, cities, before = defaultdict(set), defaultdict(list), {}
    for r in src.rows("pet_dnapool"):
        pools[str(r["dnaGroup"])].add(r["dna"])
    for r in src.rows("tier_city"):
        cities[r["difficultLv"]].append(r)
    first = min((no for no, rows in cities.items() if any(r["addPet"] for r in rows)), default=None)
    for t in src.rows("tier"):
        no, title, lines, maps = t["id"], t["modifierTitle"].replace("|", ""), [], []
        for c in cities[no]:
            scene, pool = c["mapid"], set().union(*(pools[p] for p in str(c["dnaPoolList"]).split("|")))
            low, high = map(int, re.findall(r"\d+", c["desc"])[:2])
            grade = re.search(r"petscore_(\w+)\.", c["petAbilityTop"])[1]
            unlock, stars = unlock_text(tasks, c["condition"])
            fresh = sorted({dna[i] for i in pool - before[scene] if i in dna}) if scene in before else []
            before[scene] = pool
            name = MAPS.get(scene, ("", str(scene)))[1]
            book.tier.append((scene, no, c["name"], low, high, unlock, stars, grade, GRADES.index(grade), len(pool)))
            maps.append({"map": name, "monster_level": [low, high], "unlock": unlock, "star_level": stars, "potential_max": grade,
                         "gene_pool": str(c["dnaPoolList"]), "genes": len(pool), "new_genes": fresh,
                         "new_kibo": [kibo[i] for i in str(c["addPet"]).split("|") if i in kibo]})
            more = f"，新增 {join(fresh)}" if fresh else ""
            lines.append(f"{name}：怪 {low}–{high} 级，潜能最高 {grade}，{unlock}，因子库 {c['dnaPoolList']}（{len(pool)} 种{more}）")
        lines += [f"{m['map']}从第 {first} 档解锁起会多出：{join(m['new_kibo'])}" for m in maps if m["new_kibo"]]
        book.add("难度", no, t["modifierName"], f"大世界难度第 {no} 档，{t['name']}，{title}", lines,
                 {"no": no, "plain_name": t["name"], "title": title, "maps": maps},
                 [t["name"], title, *(text.format(no) for text in ("第{}档", "{}档", "难度{}", "世界难度{}", "大世界难度{}"))])
    words = {r["title"]: r["words"] for r in src.rows("words") if "difficult" in r["title"]}
    cool = next((r["value"] for r in src.rows("game") if r["title"] == "WORLD_DIFFICULT_CD"), None)
    if words:
        up, down = words.get("world_difficulty_tips_up"), words.get("world_difficulty_tips_down")
        book.add("机制", "大世界难度", "大世界难度", f"一共 {len(cities)} 档，越高怪越强、奖励越好",
                 [one_line(words.get("notice_worlddifficulty_explanation", "")), "每一档要先做完指定的任务才能换过去，查那一档能看到是哪个任务。",
                  cool and f"换档有冷却（游戏里有「{words.get('world_difficulty_cd', '')}」的提示），表里的数是 {cool}，没写单位，要实机看。",
                  "已经刷出来的奇波换档后还在不在，数据里没有，要实机看。", words.get("monster_mode_block_difficulty"),
                  up and f"调高：{up}", down and f"调低：{down}"],
                 {"cooldown_raw": cool, "cooldown_unit": None, "tiers": sorted(cities)}, ALIASES["大世界难度"])


def add_mechanics(src, book, elements, clean):
    """玩法说明：教程原文、属性克制、印记、职业，还有技能说明里「」括起来的状态。"""
    combat, tutorial = src("combat"), src("tutorial")
    pages = {p["id"]: p for p in tutorial.get("guide_pics", ())}
    topics, used = defaultdict(list), set()
    for g in tutorial.get("tutorial_groups", ()):
        topics[g["name"]] += [pages[i] for i in g["guide_pic_ids"] if i in pages]
        used.update(g["guide_pic_ids"])
    for i, p in pages.items():                 # 没归组的按标题归，「某某·其二」算「某某」
        title = re.sub(r"·其.$", "", p["title"])
        if i not in used and title and "废弃" not in title:
            topics[title].append(p)
    texts = {name: list(dict.fromkeys(src.paid.texts([clean(p["desc"]) for p in rows if p["desc"]]))) for name, rows in topics.items()}
    beats = {elements.name[a]: [elements.name[b] for b in hit] for a, hit in elements.beats.items() if hit}
    if beats:
        rule = join((f"{a}克{''.join(hit)}" for a, hit in beats.items()), "；") + f"。克制时伤害 +{elements.gain}%，被克时 -{elements.gain}%。"
        same = [text for name in ALIASES["属性克制"] for text in texts.pop(name, ())]
        book.add("机制", "属性克制", "属性克制", "哪种属性打哪种更疼", [rule, *same], {"beats": beats}, ALIASES["属性克制"])
    for m in combat.get("element_marks", ()):
        held, spent = m.get("held"), m.get("spent")
        lines = [f"攒着：{clean(held)}", spent and f"用掉：{clean(spent)}"] if held else [clean(m["desc_plain"])]
        book.add("机制", f"mark{m['id']}", m["name"], "印记，全队共用" if m["kind"] == "element_mark" else "战斗属性", lines)
    for p in combat.get("professions", ()):
        book.add("机制", f"job{p['id']}", f"{p['name']}（职业）", "角色的职业", [clean(p["desc_plain"])], alias=[p["name"], f"{p['name']}职业"])
    for name, lines in texts.items():
        if lines:
            book.add("机制", f"topic{topics[name][0]['id']}", name, "游戏里的教程", lines, alias=ALIASES.get(name, ()))
    states = defaultdict(dict)                 # 同名的状态合成一条；说明和名字一样的没有用，不收
    for b in combat.get("buffs", ()):
        text = re.sub(r"\{\d+\}", "（没写）", clean(b["desc_zh"]))        # 有的数值要到战斗里才填
        if b["name_zh"] and text and norm(text) != norm(b["name_zh"]):
            states[b["name_zh"]].setdefault(text, b["id"])
    for name, found in states.items():
        book.add("效果", f"buff{min(found.values())}", name, "战斗里的状态", list(found))


TABLES = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE entry(id INTEGER PRIMARY KEY, kind TEXT, code TEXT, name TEXT, brief TEXT, lines TEXT, data TEXT, family TEXT, body TEXT);
CREATE TABLE alias(norm TEXT, entry INTEGER, PRIMARY KEY(norm, entry)) WITHOUT ROWID;
CREATE TABLE site(id INTEGER PRIMARY KEY, code TEXT, kind TEXT, scene INTEGER, area TEXT, place TEXT, x REAL, y REAL, z REAL,
    port TEXT, port_way TEXT, port_m INTEGER, points INTEGER, boss INTEGER, switch TEXT);
CREATE TABLE habitat(site INTEGER, pet INTEGER, name TEXT, special INTEGER, phase INTEGER, moment TEXT, hidden INTEGER, levels TEXT, odds TEXT,
    count REAL);
CREATE TABLE odds(key TEXT PRIMARY KEY, name TEXT, daily TEXT, respawn TEXT);
CREATE TABLE way(item INTEGER, name TEXT, label TEXT, tier_no INTEGER, tier TEXT, level INTEGER, cost TEXT, expect REAL, once INTEGER, rank INTEGER);
CREATE TABLE tier(scene INTEGER, no INTEGER, name TEXT, low INTEGER, high INTEGER, unlock TEXT, star_level INTEGER, potential TEXT,
    potential_no INTEGER, genes INTEGER, PRIMARY KEY(scene, no));
CREATE TABLE port(id INTEGER PRIMARY KEY, scene INTEGER, name TEXT, x REAL, y REAL, z REAL);
CREATE TABLE nest(id INTEGER PRIMARY KEY, scene INTEGER, place TEXT, x REAL, y REAL, z REAL);
"""
INDEXES = """
CREATE INDEX habitat_pet ON habitat(pet);
CREATE INDEX habitat_site ON habitat(site);
CREATE INDEX way_item ON way(item);
"""


def write(path, book, meta):
    with closing(sqlite3.connect(path)) as con:
        con.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;" + TABLES)
        con.executemany("INSERT INTO meta VALUES(?, ?)", meta.items())
        for name, rows in (("entry", book.rows), ("alias", sorted(book.alias)), ("site", book.site), ("habitat", book.habitat), ("odds", book.odds),
                           ("way", book.way), ("tier", book.tier), ("port", book.port), ("nest", book.nest)):
            if rows:
                con.executemany(f"INSERT INTO {name} VALUES({','.join('?' * len(rows[0]))})", rows)
        con.executescript(INDEXES)
        con.commit()
        con.execute("VACUUM")


def build(harvest, root, allow_missing=False, log=print):
    started = time.time()
    src = Sources(harvest)
    if src.missing:
        text = "；".join(f"缺 {m['file']}，会少：{m['lost']}" for m in src.missing)
        if not allow_missing:
            raise Missing(f"源文件不全，没有动现有的资料库。{text}")
        log(f"源文件不全，先建出能建的：{text}")
    version = src.version()
    book, combat = Book(), src("combat")
    elements, clean, atlas = Elements(combat), cleaner(combat), Atlas(src)
    skill = add_skills(src, book, clean)
    add_characters(src, book, elements, skill)
    where = add_spawns(src, book, atlas)
    add_kibo(src, book, elements, skill, where)
    items, nameless = add_items(src, book)
    unnamed = add_stages(src, book, elements, items)
    add_enemies(src, book, elements, where)
    add_bosses(src, book, elements, atlas)
    add_places(src, book, atlas)
    add_nests(src, book, atlas)
    add_mounts(src, book)
    add_tiers(src, book)
    add_mechanics(src, book, elements, clean)
    kinds = Counter(row[1] for row in book.rows)
    counts = {**{k: kinds[k] for k in KINDS}, "群落": sum(s[2] == "群落" for s in book.site), "站立的奇波群": sum(s[2] == "站立" for s in book.site),
              "传送点": len(book.port), "蛋巢": len(book.nest), "有特殊概率的": len(book.odds), "材料途径": len(book.way),
              "敌人（没合并前）": len(combat.get("enemies", ())), "关卡（没合并前）": len(combat.get("stages", ())),
              "没名字没收的材料": nameless, "没名字的副本宝箱": unnamed}
    folder = Path(root) / version
    folder.mkdir(parents=True, exist_ok=True)
    built = datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M")
    dropped = {k: n for k, n in src.paid.dropped.items() if n}
    temp, note = folder / f"{FILE}.tmp", folder / "knowledge.json.tmp"
    try:
        temp.unlink(missing_ok=True)
        write(temp, book, {"schema": str(SCHEMA), "version": version, "built_beijing": built, "missing": dump(src.missing)})
        raw = temp.read_bytes()
        manifest = {"schema": SCHEMA, "version": version, "built_beijing": built, "seconds": round(time.time() - started, 1),
                    "harvest": Path(harvest).resolve().as_posix(),
                    "file": {"name": FILE, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}, "counts": counts,
                    "paid_dropped": dropped, "missing": src.missing, "sources": src.listing()}
        note.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temp, folder / FILE)
        os.replace(note, folder / "knowledge.json")
    finally:
        temp.unlink(missing_ok=True)
        note.unlink(missing_ok=True)
    log(f"按付费名单又去掉 {sum(dropped.values())} 处：{dropped or '没有'}")
    log("条数：" + "，".join(f"{k} {n}" for k, n in counts.items()))
    log(f"资料库 {version} 已写到 {folder / FILE}，{len(raw) / 1e6:.1f} MB，用时 {time.time() - started:.1f} 秒")
    return folder / FILE


def lower_priority():
    """建库不急，别跟正在跑的游戏和跑图抢 CPU。"""
    import psutil
    try:
        psutil.Process().nice(psutil.IDLE_PRIORITY_CLASS if os.name == "nt" else 19)
    except psutil.Error:
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", required=True, help="解包产物目录")
    parser.add_argument("--out", default=str(game_data.ROOT))
    parser.add_argument("--allow-missing", action="store_true", help="源文件不全也建，缺的写进清单")
    args = parser.parse_args(argv)
    lower_priority()
    build(args.harvest, args.out, args.allow_missing)


if __name__ == "__main__":
    try:
        main()
    except Missing as error:
        sys.exit(str(error))
