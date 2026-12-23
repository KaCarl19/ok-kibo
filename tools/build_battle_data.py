"""把本机解包产物里的战斗资料整理成配队用的一个文件：user_data/game_data/<资源版本>/battle.json。

用法（只读解包产物，不读游戏目录、不发按键，游戏开不开都行）：
    .venv/Scripts/python.exe -X utf8 tools/build_battle_data.py --harvest harvest
    加 --facts 某处/核对.md 另存一份「从技能描述里抽出了什么」给人看，不要放进仓库。
产出只留本机，不提交、不随软件发布。只写 battle.json 这一个文件；重做地形数据包（build_game_data.py）会把整个文件夹换掉，
做完要再跑一次本工具。字典里有哪些键见 docs/spec/team.md；读取方是 src/kibo/battle/data.py。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.kibo.battle import data as battle_data  # noqa: E402

TABLES = "tables/local/tables"
# (表, 类别, 等级那一列)；关卡名和等级分在四张表里
STAGE_TABLES = (("dungeon_material", "材料副本", "level"), ("dungeon_weekly", "周常", "recommendedlevel"),
                ("dungeon_crisiscrusade", "危机讨伐", "level"), ("dungeon_entrust", "委托", "level"))
BOSS_KINDS = {"boss": "世界首领", "elite": "世界精英", "phantom": "幻域兽"}
HP_ROWS = {"首领": "1", "精英": "2", "小怪": "3"}    # 难度模板 1001 里的三档：同级血量约 8 : 3 : 1，和敌人类型编号对得上
PAID = re.compile("抽卡|充值|商城|通行证|月卡|礼包|卡池")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def table(harvest, name):
    """配置表 → (行, 文字)。文字列存的是键，要拿键去查。"""
    raw = read(harvest / TABLES / f"{name}.json")
    return raw["rows"], raw["texts"].get("zh-CN") or {}


def descriptions(harvest):
    """技能编号 → 1 级描述（代入数值）。必须用本机这张表：公开版丢了三千多条。1 级没写字的取最近的一级。"""
    rows, texts = table(harvest, "skill_level")
    found = {}
    for row in sorted(rows, key=lambda r: r["level"]):
        words = texts.get(str(row["skillDescribe"]))
        if words and row["skillId"] not in found:
            values = str(row["value"]).split("|")
            found[row["skillId"]] = battle_data.plain(re.sub(
                r"\{(\d+)\}", lambda m: values[int(m.group(1))] if int(m.group(1)) < len(values) else m.group(0), words))
    return found


def characters(combat, extra, harvest, element, words):
    tags, texts = table(harvest, "battle_tag")
    tag = {str(r["id"]): texts.get(str(r["title"])) for r in tags}
    advice = extra["team_recommend"]
    kinds, out = advice["formation_petsell_types"], []
    for p in combat["characters"]:
        advised = advice["heroes"].get(str(p["id"]), {}).get("recommended_kibo", ())
        out.append({"id": p["id"], "name": p["name"], "element": element[p["element"]], "sub_element": element.get(p["sub_element"], ""),
                    "profession": p["profession_name"], "swap": {"exit": "留场", "entry": "入场"}.get(p["swap_skill_type"], ""),
                    "tags": [tag[t] for t in p["battle_tag"].split("|") if tag.get(t)],
                    "skills": [words[s] for s in p["ui_skill_list"] if s in words],
                    "kibo": [[kinds[str(kind)], i] for kind, i in advised], "own_kibo": int(p["exclusive_kibo"] or 0) or None})
    return out


def kibos(combat, harvest, element, words):
    """只收专属技的描述：官方推荐的分类看这个就对得上，特性只加一点点，拿来归类会什么都沾边。"""
    species = {k["id"]: k for k in read(harvest / "capture/capture.json")["kibo_species"]}
    tags, texts = table(harvest, "battle_tag")
    tag = {str(r["id"]): texts.get(str(r["title"])) for r in tags}
    out = []
    for k in combat["kibo_specials"]:
        if not k["is_battle"]:
            continue
        found = species.get(k["id"], {})
        how = (found.get("how_to_get", {}).get("zh-CN") or "").replace("暂未发现该奇波，", "")
        before = species.get(found.get("evo_from"))
        if "探索" in how or not how:            # 「去探索一下吧」等于没说
            how = f"由{before['name']['zh-CN']}进化" if before else ""
        out.append({"id": k["id"], "name": k["name"], "elements": [element[int(e)] for e in k["element"]],
                    "role": tag.get(str(k["battle_tag"])) or "", "catchable": bool(found.get("catchable")), "how": how,
                    "skills": [words[s] for s in k["signature_skills"] if s in words]})
    return out


def stages(combat, harvest, element):
    named = {}
    for name, kind, level in STAGE_TABLES:
        rows, texts = table(harvest, name)
        for r in rows:
            digits = re.search(r"\d+", texts.get(str(r[level])) or str(r[level]))
            named[r["dungeonId"]] = {"name": texts.get(str(r["name"])) or "", "kind": kind, "level": int(digits.group()) if digits else None,
                                     "advice": [element[int(e)] for e in str(r.get("recommendedelement") or "").split("|") if e]}
    out = [{"id": s["dungeon"], **named[s["dungeon"]], "enemies": [[e["enemy"], e["count"]] for e in s["enemies"]]}
           for s in combat["stages"] if s["dungeon"] in named]
    out += [{"id": b["id"], "name": b["name_zh"], "kind": BOSS_KINDS[b["kind"]], "level": None, "advice": [],
             "enemies": [[e, 1] for e in b["enemies"]], "levels": b["levels_by_world_difficulty"]} for b in combat["world_bosses"]]
    return out


def curves(extra, growth):
    """随等级变的几条线：角色攻击、灵子攻击、三种敌人的血量。"""
    values = extra["attribute_templates"]["template_value"]
    hero = {r["level"]: values[str(r["template"])]["1"] for r in extra["hero_growth"]["routes"]["1"]}
    templates = extra["enemy_level_templates"]["by_difficulty"]["1001"]
    foe = {t: {r["level"]: values[str(r["template"])]["5"] for r in rows} for t, rows in templates.items()}
    spirits, spirit = growth["soulessence"]["tables"], defaultdict(list)
    gold = {r["id"] for r in spirits["soulessence"] if r["rarity"] == 4}
    for r in spirits["soulessence_value"]:
        kind, level = divmod(r["id"], 1000)
        if kind in gold:
            spirit[level].append(int(dict(p.split("#") for p in r["baseAttribute"].split("|"))["1"]))
    ranks = [v for rows in growth["characters"]["hero_rank"].values() for r in rows for stat, v in r["attributes"] if stat == 1]
    levels = range(1, 101)
    return {"hero_attack": [hero[n] for n in levels], "spirit_attack": [median(spirit[n]) for n in levels], "rank_attack": median(ranks),
            "enemy_hp": {rank: [foe[t][n] for n in levels] for rank, t in HP_ROWS.items()},
            "pressure": [r["pressure"] for r in sorted(extra["level_pressure"]["rows"], key=lambda r: r["level_diff"])]}


def trial_teams(harvest, known):
    """官方给角色试炼配的三人队，拿来核对打分准不准，不拿来推荐。"""
    who = {r["id"]: r["heroId"] for r in table(harvest, "hero_interim")[0]}
    found = set()
    for row in table(harvest, "heropet_interim_group")[0]:
        ids = [who.get(int(p.split("#")[-1])) for p in str(row["hero_id"]).split("|")]
        if len(ids) == 3 and set(ids) <= known:
            found.add(tuple(sorted(ids)))
    return sorted(found)


def collect(harvest):
    combat = read(harvest / "combat/combat.json")
    extra = read(harvest / "gapfill/tables/combat/combat_ext.json")
    growth = read(harvest / "gapfill/tables/growth/growth.json")
    version = re.search(r"资源版本 (\d+)", combat["about"]).group(1)
    if version not in extra["source"] or version not in growth["source"]:
        raise ValueError(f"几份解包产物不是同一个资源版本：{version}；{extra['source']}；{growth['source']}")
    element = {e["id"]: e["abbr"] for e in combat["elements"]}
    grid, words = combat["restraint_matrix"], descriptions(harvest)
    raw = {"schema": battle_data.SCHEMA, "version": version,
           "restraint": {element[a]: {element[b]: n for b, n in zip(grid["element_ids"], row) if n}
                         for a, row in zip(grid["element_ids"], grid["values_permyriad"])},
           **curves(extra, growth), "characters": characters(combat, extra, harvest, element, words),
           "kibo": kibos(combat, harvest, element, words),
           "enemies": [{"id": e["id"], "name": e["name_zh"], "rank": {1: "首领", 2: "精英"}.get(e["enemy_type"], "小怪"),
                        "elements": [element[x] for x in e["elements"]], "stance": bool(e["stance_breakable"])} for e in combat["enemies"].values()],
           "stages": stages(combat, harvest, element)}
    raw["trial_teams"] = trial_teams(harvest, {p["id"] for p in raw["characters"]})
    paid = PAID.search(json.dumps(raw, ensure_ascii=False))
    if paid:
        raise ValueError(f"资料里混进了付费内容：{paid.group()}")
    return raw


def check(raw, harvest):
    """和原始表逐条对，返回对不上的。"""
    rows, texts = table(harvest, "element_type")
    names = {r["id"]: texts[str(r["abbrName"])] for r in rows}
    data, bad, cells = battle_data.BattleData(raw), [], 0
    for r in rows:
        for pair in r["restraint"].split("|"):
            other, n = (int(x) for x in pair.split("#"))
            cells += 1
            if round((data.restraint(names[r["id"]], [names[other]]) - 1) * 10000) != n:
                bad.append(f"{names[r['id']]}打{names[other]}：原始表是 {n}")
    for p in data.characters.values():
        if p.swap != p.table_swap:
            bad.append(f"{p.name}：描述里是{p.swap or '没写'}，原始表是{p.table_swap}")
        if len(next(c for c in raw["characters"] if c["id"] == p.id)["skills"]) < 4:
            bad.append(f"{p.name}：四个技能的描述不齐")
    return cells, bad


def facts(raw):
    """抽出来的东西和它的原句并排放，给人核对。"""
    data, lines = battle_data.BattleData(raw), ["# 从技能描述里抽出来的（只留本机，不要提交）", ""]

    def need(options):
        return "或".join(f"{n}枚{e}" for n, e in options)
    for p in data.characters.values():
        m = p.marks
        lines += [f"## {p.name}（{p.id}）{p.element}{p.sub_element} {p.profession}", "",
                  f"- 星携技：{p.swap}（原始表：{p.table_swap}）　官方标签：{'、'.join(p.tags)}",
                  f"- 伤害属性：{'、'.join(f'{e} {n:.0%}' for e, n in sorted(p.damage.items(), key=lambda x: -x[1]))}",
                  f"- 叠出：{'、'.join(f'{e} {n}' for e, n in m.gain.items()) or '无'}" + (f"；复制 {m.copy}" if m.copy else ""),
                  f"- 消耗：{'；'.join(need(o) for o in m.spend) or '无'}", f"- 要留着：{'；'.join(need(o) for o in m.hold) or '无'}",
                  f"- 给队伍的加成：{'、'.join(f'{k} {v:g}%' for k, v in p.buffs.items()) or '无'}", "- 原句："]
        for text in next(c for c in raw["characters"] if c["id"] == p.id)["skills"]:
            for part in re.split(r"(?=【)", text):
                lines += [f"  - {s.strip()}" for s in re.split(r"[。\n]", part) if re.search("印记|提高|降低", s)]
        lines.append("")
    lines += ["# 奇波给队伍什么", ""]
    for k in data.kibo.values():
        gives = "、".join(f"{e}{kind}" for kind, e in sorted(k.gives)) or "只管自己"
        lines.append(f"- {k.name}（{''.join(k.elements)}，{k.role}{'' if k.catchable else '，弄不到'}）：{gives}　{k.how}")
    return "\n".join(lines) + "\n"


def build(harvest, root, log=print):
    harvest = Path(harvest)
    raw = collect(harvest)
    cells, bad = check(raw, harvest)
    if bad:
        raise ValueError("和原始表对不上：" + "；".join(bad))
    target = Path(root) / raw["version"] / battle_data.FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    fresh = target.with_name(target.name + ".tmp")
    fresh.write_text(json.dumps(raw, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="\n")
    os.replace(fresh, target)
    log(f"写到 {target}（{target.stat().st_size / 1024:.0f} KB）：角色 {len(raw['characters'])}，奇波 {len(raw['kibo'])}，敌人 {len(raw['enemies'])}，"
        f"关卡 {dict(Counter(s['kind'] for s in raw['stages']))}，官方试炼队 {len(raw['trial_teams'])}；克制表 {cells} 格和原始表全部一致")
    return raw


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harvest", required=True, help="解包产物目录")
    parser.add_argument("--out", default=str(battle_data.ROOT))
    parser.add_argument("--facts", help="另存抽取结果给人核对（不要放进仓库）")
    args = parser.parse_args()
    made = build(args.harvest, args.out)
    if args.facts:
        Path(args.facts).write_text(facts(made), encoding="utf-8", newline="\n")
