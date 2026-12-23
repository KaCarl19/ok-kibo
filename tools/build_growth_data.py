"""把本机解包出来的配置表整理成养成资料：user_data/game_data/<资源版本>/growth.json。

用法（游戏开不开都行，只读解包产物，不读游戏目录、不发按键）：
    .venv/Scripts/python.exe -X utf8 tools/build_growth_data.py --tables harvest/tables/local/tables
产出只留本机，不提交、不随软件发布；默认不覆盖已有文件，要重做加 --force。格式见 docs/spec/growth.md，读取方是 src/kibo/growth/data.py。

生成时逐个副本核对：按掉落表算出来的固定奖励，必须和游戏界面显示的奖励一样，对不上就停。
只收需要的材料和免费的来源；商城、通行证这类要花钱的一律不收。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLD, STAMINA = "10:2", "10:3"
MONEY = {"10:2", "10:103", "10:413", "10:417"}      # 商店里只认这几种玩着就能拿到的货币
PERIOD = {1: "once", 3: "month", 4: "day", 5: "week"}
PAID = re.compile("商城|购买|充值|礼包|通行证|月卡")
PLACES = {"pageHomeCollection": "家园采集设施", "pageHomeRanchNew": "家园牧场", "pageProduct": "家园制造", "pagePetCatalogue": "图鉴里的调查任务"}
CRAFT_PAGE, CRAFTED = "pageProductAccessoryNew", "手工制作（要另外的材料，没算进来）"
BOOKS, CHOICE_BOX, WILD = {400: "hero", 402: "kibo"}, 6, 97     # 道具类型：经验道具、自选盒子；跳转类型：野外的奇波
STORY, WEEKLY, CRISIS = 1, 6, 10                                # 委托类型编号
WEEKLY_TICKET = "10:104"
TERMS = {"player": "ui_home_technology_des_07", "rank": "ui_talent_rank_title"}
SYSTEMS = {"gift": 1012, "source": 5004, "potential": 5002}


class Mismatch(ValueError):
    """算出来的奖励和游戏显示的对不上：掉落规则变了，不能再用。"""


def group(rows, key):
    found = defaultdict(list)
    for row in rows:
        found[row[key]].append(row)
    return found


def numbers(text):
    return [int(n) for n in re.findall(r"\d+", str(text or ""))]


def cost(text, size=3):
    """「3#5#2|10#2#100」-> {"3:5": 2, "10:2": 100}。看不懂的格式直接报错，免得悄悄漏算。"""
    found = Counter()
    for part in str(text or "").split("|"):
        if part in ("", "0"):
            continue
        bits = part.split("#")
        if len(bits) != size or not all(bit.isdigit() for bit in bits):
            raise ValueError(f"看不懂的消耗：{part}（整格是 {text}）")
        found[":".join(["10"] * (3 - size) + bits[:-1])] += int(bits[-1])
    return dict(found)


def money(text):
    """只写货币编号的那种：「700#20」-> {"10:700": 20}"""
    return cost(text, 2)


def condition(text):
    """解锁条件里认得的几种：账号等级、主线委托第几关、上一难度。其余（剧情任务）不管。"""
    found = {}
    for code, *rest in ((int(m[1]), *numbers(m[2])) for m in re.finditer(r"(\d+)([#|][\d#]*\d)", str(text or ""))):
        if code == 2004 and rest:
            found["player"] = max(found.get("player", 0), rest[0])
        elif code == 13044 and rest:
            found["story"] = max(found.get("story", 0), rest[0])
        elif code in (13112, 13117) and rest:
            found["before"] = rest[0]
    return found


def expand(drops, did, templates):
    """一个掉落组 -> {材料: (平均, 最少, 最多, 方差)}。

    同一子组按相对权重只出一行，写着「0」的那行是什么都没有；类型 27 是再开另一个掉落组若干回；类型 33 是装备模板。
    """
    total = {}
    for rows in group(drops.get(did, ()), "dropGroupId").values():
        weight = sum(row["weight"] for row in rows)
        if weight <= 0:
            continue
        seen = defaultdict(list)
        for row in rows:
            low, high = row["minValue"], row["maxValue"]
            mean, spread = (low + high) / 2, ((high - low + 1) ** 2 - 1) / 12
            if row["weight"] <= 0 or row["type"] == 0:
                continue
            if row["type"] == 27:
                inner = expand(drops, row["itemId"], templates)
                result = {key: (mean * m, low * a, high * b, mean * v + spread * m * m) for key, (m, a, b, v) in inner.items()}
            else:
                key = templates.get(row["itemId"]) if row["type"] == 33 else f"{row['type']}:{row['itemId']}"
                result = {key: (mean, low, high, spread)} if key else {}
            for key, value in result.items():
                seen[key].append((row["weight"] / weight, *value))
        for key, ways in seen.items():
            mean = sum(p * m for p, m, *_ in ways)
            spread = sum(p * (v + m * m) for p, m, _, _, v in ways) - mean ** 2
            low = min(a for _, _, a, _, _ in ways) if sum(p for p, *_ in ways) > 1 - 1e-9 else 0
            old = total.get(key, (0, 0, 0, 0))
            total[key] = (old[0] + mean, old[1] + low, old[2] + max(b for *_, b, _ in ways), old[3] + max(0., spread))
    return total


def display_problems(text, gain, templates):
    """游戏显示的奖励和算出来的对不对得上。数量写 -1 的是随机的，只要求确实会掉。"""
    wrong = []
    for part in filter(None, str(text or "").split("|")):
        kind, item, *count = (int(n) for n in part.split("#"))
        key = templates.get(item) if kind == 33 else f"{kind}:{item}"
        got = gain.get(key)
        if count[0] == -1:
            if not got or got[0] <= 0:
                wrong.append(f"{part} 显示会掉，算出来没有")
        elif not got or (got[1], got[2]) != (count[0], count[1] if len(count) > 1 else count[0]):
            wrong.append(f"{part} 显示的数量和算出来的 {got and got[1:3]} 不一样")
    return wrong


def tell_apart(rows, marks):
    """同名的加个括号区分。marks：钥匙 -> 括号里写什么。"""
    count = Counter(row["name"] for row in rows.values())
    for key, row in rows.items():
        if count[row["name"]] > 1 and marks.get(key):
            row["name"] += f"（{marks[key]}）"


class _Builder:
    def __init__(self, read, version):
        self.read, self.version = read, version
        self.word = {row["title"]: row["words"] for row in read("words")}
        self.const = {row["title"]: row["value"] for row in read("game")}
        self.goods = {f"3:{row['id']}": row for row in read("common_item")} | {f"10:{row['id']}": row for row in read("currency")}
        self.gear = {row["id"]: row for row in read("accessory")}
        self.templates = {row["id"]: f"15:{row['accessoryId']}" for row in read("accessory_customed")}
        self.drops = group(read("drop"), "dropId")
        self.jump = {row["id"]: row for row in read("common_jump")}

    def number(self, name, default=0):
        return int(self.const.get(name, default))

    def level_table(self, rows, gold):
        rows = sorted(rows, key=lambda row: row["lv"])
        player = [condition(row.get("condition")).get("player", 1) for row in rows] if "condition" in (rows[0] if rows else {}) else []
        return {"exp": [row["exp"] for row in rows], "player": player, "gold": self.number(gold)}

    def heroes(self):
        runes = {row["id"]: row for row in self.read("talent_rune")}
        ranks = group(self.read("talent_rank"), "heroId")

        def rune(number):
            row = runes[number]
            spend = Counter({GOLD: row["equipRuneThroughCoin"]}) + Counter(money(row["equipRuneCoin"])) + Counter(cost(row["equipRuneCost"]))
            return {"item": f"3:{row['runeItem']}", "cost": dict(spend), "skill": [numbers(part) for part in row["runeSkill"].split("|") if part]}

        return {str(hero["id"]): {"name": hero["name"], "ranks": [
            {"level": row["rankLevelLimit"], "world": (numbers(row["condition"]) + [0, 0])[1], "cost": cost(row["rankBreakthroughCoin"]),
             "runes": [rune(n) for n in numbers(row["rankBreakthroughItem"])]}
            for row in sorted(ranks[hero["id"]], key=lambda row: row["rank"])]}
            for hero in self.read("hero") if hero["isUsable"] and hero["id"] in ranks}

    def souls(self):
        ranks = group(self.read("soulessence_rank"), "relatedId")
        found = {}
        for row in self.read("soulessence"):
            pages = [self.jump.get(n, {}).get("page") or "" for n in numbers(row["way"])]
            if any("battlepass" in page.lower() for page in pages):
                continue        # 只能从通行证拿到的不收
            found[str(row["id"])] = {"name": row["name"], "table": f"soul{row['rarity']}", "ranks": [
                {"cap": step["rankLevelLimit"], "player": condition(step["condition"]).get("player", 0),
                 "cost": dict(Counter(cost(step["rankUpItem"])) + Counter({GOLD: step["rankUpCoin"]}))}
                for step in sorted(ranks[row["id"]], key=lambda step: step["rank"])]}
        return found

    def gears(self):
        levels, stars = group(self.read("accessory_level"), "accessoryId"), group(self.read("accessory_upgrade"), "rarity")
        return {str(key): {"name": row["name"], "rarity": row["rarity"],
                           "levels": [cost(step["item"]) for step in sorted(levels[key], key=lambda step: step["level"])[:-1]],
                           "stars": [{"same": step["count"], "cost": cost(step["cost"])}
                                     for step in sorted(stars[row["rarity"]], key=lambda step: step["grade"])]}
                for key, row in self.gear.items()}

    def kibos(self):
        dna = {row["id"]: row for row in self.read("pet_dna")}
        steps = {row["petId"]: row for row in self.read("pet_rank")}
        names = {row["attributeEnum"]: row["name"] for row in self.read("pet_learningenum")}
        pets = {row["id"]: row for row in self.read("pet") if row["iconographyshow"] and row["starsoulId"] and row["starsoulItem"]}

        self.marks = {str(key): f"图鉴编号带 {row['iconographyNumSuffix']}" for key, row in pets.items() if row.get("iconographyNumSuffix")}

        def factors(text):      # 高档的在前
            return [str(n) for n in sorted((n for n in numbers(text) if n in dna), key=lambda n: -dna[n]["rarity"])]

        def following(key):
            step = steps.get(key)
            if not step or step["nextPetId"] not in pets:
                return None
            spend = Counter(cost(step["rankBreakthroughItem"])) + Counter({GOLD: step["rankBreakthroughCoin"]})
            return {"to": str(step["nextPetId"]), "level": step["levelNeed"], "cost": dict(spend)}

        return {str(key): {"name": row["name"], "next": following(key), "line": str(row["starsoulId"]), "echo": f"3:{row['starsoulItem']}",
                           "factors": factors(row["dnaRecommend"]), "attrs": [names[n] for n in numbers(row["attrRecommend"]) if n in names]}
                for key, row in pets.items()}

    def source_lines(self):
        """最后一个节点只是「全部点完」的标记，不要材料，不算。"""
        return {str(line): [{"stage": row["group"], "node": row["node"], "level": row["unlocklevel"],
                             "cost": cost(row["item"]), "echo": row["kiboItemNum"]}
                            for row in sorted(rows, key=lambda row: (row["group"], row["node"])) if row["type"] != 3]
                for line, rows in group(self.read("pet_starsoul"), "templateId").items()}

    def potential(self):
        names = {row["attributeEnum"]: row["name"] for row in self.read("pet_learningenum")}
        fruit, gives = {}, 100
        for row in self.read("pet_feed_item"):
            if row["type"] == 1:
                attr, gives = numbers(row["param"])[:2]
                fruit[names[attr]] = f"3:{row['id']}"
        steps = [row for row in self.read("pet_talent_upgrade")]
        return {"fruit": fruit, "need": next((row["nextExpVal"] for row in steps if row["nextExpVal"]), 0), "gives": gives,
                "max": max((row["level"] for row in steps), default=1)}

    def factors(self, kibos):
        fruit = {row["dnaParam"]: f"3:{row['id']}" for row in self.read("pet_feed_item") if row["dnaParam"]}
        used = {int(n) for row in kibos.values() for n in row["factors"]} | set(fruit)
        text = {}
        for row in self.read("skill_level"):
            if row["skillId"] in used:
                text.setdefault(row["skillId"], re.sub("<[^>]+>", "", row["skillDescribe"] or "").strip())
        return {str(row["id"]): {"name": row["name"], "text": text.get(row["id"], ""), "fruit": fruit.get(row["id"])}
                for row in self.read("pet_dna") if row["id"] in used}

    # ---- 副本 ----

    def stages(self):
        kinds = {row["id"]: row["name"] for row in self.read("dungeon_entrust_type")}
        tags = {row["id"]: row for row in self.read("dungeon_material_tag")}
        types = {row["id"]: row for row in self.read("dungeon_material_type")}
        marks = {row["diff"]: row["name"] for row in self.read("dungeon_material_diff")}
        chests = {numbers(row["worldFilter"])[-1]: row for row in self.read("stamina_chest_drop")}
        found, wrong = [], []

        def add(kind, row, name, unlock, recommend, **more):
            chest = chests[row["dungeonId"]]
            gain = expand(self.drops, chest["drop"], self.templates)
            wrong.extend(f"{name}：{text}" for text in display_problems(chest["rewardDisplay"], gain, self.templates))
            need = cost(chest["need"])
            rule = condition("|".join(unlock))
            found.append({"id": f"{kind}:{row['id']}", "name": name, "kind": kind, "stamina": need.pop(STAMINA, 0), "tickets": need,
                          "player": rule.get("player", 1), "story": rule.get("story", 0), "recommend": recommend,
                          "before": f"{kind}:{rule['before']}" if "before" in rule else "", "free_first": chest["firstclear"] == 2,
                          "drops": {key: [round(v, 6) for v in value] for key, value in gain.items()}, **more})

        for row in self.read("dungeon_material"):
            kind = types[row["type"]]
            tag = tags[kind["tagId"]]
            add("material", row, f"{tag['name']}·{row['name']} {marks[row['diff']]}", (row["unlock"], kind["unlock"], tag["unlock"]), row["level"])
        for row in self.read("dungeon_entrust"):
            add("story", row, f"{kinds[STORY]} {row['subName']} {row['name']}", (row["taskUnlock"],), row["level"], label=row["subName"])
        for row in self.read("dungeon_weekly"):
            add("weekly", row, f"{kinds[WEEKLY]}·{row['name']} 难度{row['difficulty']}", (row["taskUnlock"],),
                (numbers(row["recommendedlevel"]) or [0])[0])
        for row in self.read("dungeon_crisiscrusade"):
            add("crisis", row, f"{kinds[CRISIS]}·{row['name']} 难度{row['difficulty']}", (row["taskUnlock"],), row["level"])
        if wrong:
            raise Mismatch(f"{len(wrong)} 处奖励对不上，掉落规则可能变了：\n" + "\n".join(wrong[:20]))
        return found

    def tickets(self, stages):
        """每周限次的票：恢复几张写在道具说明里，往上限看常量。"""
        caps = {}
        for name in ("DUNGEON_ADMISSION_FEE_LIMIT", "SPECIAL_DUNGEON_ADMISSION_FEE_LIMIT"):
            pair = numbers(self.const.get(name))
            if len(pair) == 2:
                caps[f"10:{pair[0]}"] = pair[1]
        found = {}
        for key in sorted({key for row in stages for key in row["tickets"]}):
            text = self.goods[key].get("desc") or ""
            weekly, extra = re.search(r"每周一.*?恢复(\d+)", text), re.search(r"额外获得(\d+)", text)
            each = self.number("Weeklychallengetimes") if key == WEEKLY_TICKET else int(weekly[1]) if weekly else 0
            found[key] = {"per_week": each, "cap": caps.get(key, each), "most": each + (int(extra[1]) if extra else 0)}
        return found

    # ---- 合成、商店、盒子、材料名 ----

    def shops(self, wanted):
        groups = {number: row for row in self.read("shop_group") for number in numbers(row["shopList"])}
        slots = {row["slotId"]: row["slotParam"] for row in self.read("shop_slot")}
        goods = {row["goodsId"]: row for row in self.read("goods")}
        found = []
        for shop in self.read("shop"):
            home = groups.get(shop["shopId"], {})
            if shop["timelimit"] or shop["endTime"] or home.get("isMall") or PAID.search(shop["shopName"]):
                continue        # 限时活动和商城不收
            name = (shop["shopName"].replace("-", "·") if "商店" in shop["shopName"] else
                    f"{home['shopGroupName']}·{shop['shopName']}" if home else shop["shopName"] + "商店")
            for number in numbers(shop["goodsList"]):
                row = goods.get(slots.get(number, number))
                make, use = (cost(row["item"]), cost(row["costId"])) if row else ({}, {})
                if len(make) == 1 and set(make) <= wanted and use and set(use) <= MONEY:
                    (key, count), = make.items()
                    found.append({"shop": name, "make": key, "count": count, "use": use, "stock": row["goodsNum"] if row["goodsNum"] > 0 else None,
                                  "per": PERIOD.get(row["refreshType"], "once"), "player": condition(row["commonCondition"]).get("player", 0)})
        return found

    def boxes(self, wanted):
        """手里有的自选盒子可以换成材料；怎么得到盒子不管。"""
        found = []
        for key, row in self.goods.items():
            if row.get("type") == CHOICE_BOX:
                choices = cost(row["giftBagReward"])
                if choices and set(choices) <= wanted and len(choices) == len(row["giftBagReward"].split("|")):
                    found.append({"use": key, "choices": choices})
        return found

    def where(self, key):
        """不花体力的来源，写成一两句人话。副本、合成、商店另外有表，这里不重复。"""
        row, found = self.goods[key], []
        jumps = [self.jump[n] for n in numbers(row["way"]) if n in self.jump]
        pages = [jump["page"] or "" for jump in jumps]
        text = (row["wayDesc"] or "").strip()
        if text and not PAID.search(text) and not any("pageDungeon" in page or page == "PageHomeShop" for page in pages):
            found.append(text)
        found += [PLACES[page] for page in pages if page in PLACES and not any(PLACES[page] in had for had in found)]
        if key in self.wild_drops and row.get("type") in BOOKS:
            found.append("野外击败奇波")
        if any(jump["type"] == WILD for jump in jumps):
            names = self.dropped_by.get(int(key.split(":")[1]), [])
            found.append("野外的奇波" + (f"：{'、'.join(names[:5])}" + (f" 等 {len(names)} 种" if len(names) > 5 else "") if names else ""))
        elif "野外击败" in (row.get("desc") or ""):
            found.append("野外击败或星结奇波")
        return list(dict.fromkeys(found))

    def item(self, key):
        if key.startswith("15:"):
            row = self.gear[int(key[3:])]
            text = (row.get("wayDesc") or "").strip()
            crafted = any(self.jump.get(n, {}).get("page") == CRAFT_PAGE for n in numbers(row.get("way")))
            return {"name": row["name"], **({"where": [text]} if text and not PAID.search(text) else {}), **({"other": [CRAFTED]} if crafted else {})}
        row = self.goods[key]
        found = {"name": row["name"]}
        exp = [BOOKS[row["type"]], int(row["useFunction"])] if row.get("type") in BOOKS and str(row["useFunction"]).isdigit() else None
        if exp:
            found["exp"] = exp
        # 通用货币和角色经验靠副本刷，不写「随手能收集」；自选盒子只管手里有的
        if key != GOLD and row.get("type") != CHOICE_BOX and not (exp and exp[0] == "hero"):
            if places := self.where(key):
                found["where"] = places
        if row.get("holdLimit"):
            found["hold"] = row["holdLimit"]
        return found

    def build(self):
        heroes, souls, gears, kibos = self.heroes(), self.souls(), self.gears(), self.kibos()
        lines, potential, factors = self.source_lines(), self.potential(), self.factors(kibos)
        stages = self.stages()
        recipes = [{"make": f"3:{row['id']}", "count": 1, "use": cost(row["items"]), "story": condition(row["condition"]).get("story", 0)}
                   for row in self.read("talent_rune_compose")]
        wanted = {GOLD, *potential["fruit"].values(), *(row["fruit"] for row in factors.values() if row["fruit"])}
        ranks = [rank for hero in heroes.values() for rank in hero["ranks"]]
        wanted |= {key for rank in ranks for part in (rank["cost"], *(rune["cost"] for rune in rank["runes"])) for key in part}
        wanted |= {rune["item"] for rank in ranks for rune in rank["runes"]}
        wanted |= {key for soul in souls.values() for rank in soul["ranks"] for key in rank["cost"]}
        wanted |= {key for gear in gears.values() for part in (*gear["levels"], *(s["cost"] for s in gear["stars"])) for key in part}
        wanted |= {f"15:{key}" for key in gears}
        wanted |= {key for kibo in kibos.values() for key in (kibo["echo"], *(kibo["next"] or {"cost": ()})["cost"])}
        wanted |= {key for line in lines.values() for node in line for key in node["cost"]}
        wanted |= {key for row in recipes for key in (row["make"], *row["use"])}
        wanted |= {key for key, row in self.goods.items() if row.get("type") in BOOKS and str(row.get("useFunction")).isdigit()}
        self.wild_drops = {key for row in self.read("world_difficulty_drop") for key in expand(self.drops, row["drop"], self.templates)}
        self.dropped_by = defaultdict(list)
        for row in self.read("pet"):
            for number in numbers(row["iconographyDrop"]) if row["iconographyshow"] else ():
                if row["name"] not in self.dropped_by[number]:
                    self.dropped_by[number].append(row["name"])
        shops, boxes, tickets = self.shops(wanted), self.boxes(wanted), self.tickets(stages)
        money = {key for row in shops for key in row["use"]}
        for row in stages:
            row["drops"] = {key: value for key, value in row["drops"].items() if key in wanted | money}
        items = {key: self.item(key) for key in sorted(wanted | money | set(tickets) | {row["use"] for row in boxes})}
        tell_apart(items, {row["fruit"]: row["name"].split("·")[-1] for row in factors.values() if row["fruit"]}
                   | {kibos[key]["echo"]: mark for key, mark in self.marks.items()})
        tell_apart(kibos, self.marks)
        names = {row["id"]: row["name"] for row in self.read("system_unlock")}
        terms = {key: self.word.get(word) for key, word in TERMS.items()}
        terms |= {key: (names.get(n) or "").removeprefix("奇波") for key, n in SYSTEMS.items()}
        levels = {"hero": self.level_table(self.read("hero_level"), "HERO_LEVELUP_GOLD"),
                  "kibo": self.level_table(self.read("pet_level"), "PET_LEVELUP_GOLD")}
        for rarity, rows in group(self.read("soulessence_level"), "rarity").items():
            levels[f"soul{rarity}"] = self.level_table(rows, "WEAPON_LEVELUP_GOLD")
        return {
            "meta": {"schema": 1, "version": self.version, "source": "本机解包的配置表",
                     "built_beijing": f"{datetime.now(timezone(timedelta(hours=8))):%Y-%m-%d %H:%M}"},
            "terms": {key: word for key, word in terms.items() if word},
            "items": items, "levels": levels, "skills": [self.word[f"talent_page_skill_type_{i}"] for i in (1, 2, 3, 4)],
            "heroes": heroes, "souls": souls, "gears": gears, "kibos": kibos, "source_lines": lines, "potential": potential,
            "factors": factors, "factor_slots": self.number("PET_DNA_MAX_NUM", 8), "stages": stages, "recipes": recipes, "shops": shops,
            "boxes": boxes, "tickets": tickets,
            "stamina": {"item": STAMINA, "seconds": self.number("STAMINA_TIME", 360),
                        "cap": [row["stamina"] for row in sorted(self.read("player_level"), key=lambda row: row["id"])],
                        "hard_cap": self.number("STAMINA_LIMIT")},
        }


def build(read, version):
    """read(表名) 返回这张表的全部行；返回整份资料。"""
    return _Builder(read, version).build()


def reader(folder):
    """读解包出来的表：一张表一个 json，文本列存的是编号，换成中文。"""
    def read(name):
        table = json.loads((Path(folder) / f"{name}.json").read_text(encoding="utf-8"))
        words = table.get("texts", {}).get("zh-CN", {})
        columns = [column["name"] for column in table["columns"] if column.get("text")]
        return [{**row, **{c: words.get(str(row[c]), "") for c in columns if row.get(c) not in (None, "", "0")}} for row in table["rows"]]
    return read


def version_of(folder):
    source = json.loads((Path(folder) / "hero_level.json").read_text(encoding="utf-8")).get("source", "")
    found = re.search(r"hot (\d+)", source)
    if not found:
        raise SystemExit("表里没写资源版本，请用 --version 指定")
    return found[1]


def write(data, out, force=False):
    out = Path(out)
    if out.exists() and not force:
        raise FileExistsError(f"{out} 已经有了，要重做请加 --force")
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    part.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="\n")
    os.replace(part, out)


def main():
    parser = argparse.ArgumentParser(description="整理养成资料")
    parser.add_argument("--tables", required=True, help="解包出来的配置表目录")
    parser.add_argument("--version", help="资源版本，默认从表里读")
    parser.add_argument("--out", help="写到哪，默认 user_data/game_data/<版本>/growth.json")
    parser.add_argument("--force", action="store_true", help="已经有了也重做")
    args = parser.parse_args()
    version = args.version or version_of(args.tables)
    out = Path(args.out) if args.out else ROOT / "user_data" / "game_data" / version / "growth.json"
    data = build(reader(args.tables), version)
    write(data, out, args.force)
    print(f"写好了 {out}（{out.stat().st_size / 1024:.0f} KB）")
    print("、".join(f"{word} {len(data[key])}" for key, word in (("heroes", "角色"), ("souls", "灵子"), ("gears", "装备"), ("kibos", "奇波"),
                                                            ("stages", "副本"), ("items", "材料"), ("recipes", "合成"), ("shops", "兑换"))))


if __name__ == "__main__":
    sys.exit(main())
