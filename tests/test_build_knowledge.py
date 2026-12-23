"""资料库怎么建（tools/build_knowledge）。源文件全是这里现编的小样本，名字、数字都不是游戏里的。"""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from tools import build_knowledge as builder

VERSION = "123"
RED, BLUE = {"普通": 990000, "异色": 5000, "闪光": 5000, "异色闪光": 0, "星彩": 0, "星彩闪光": 0}, \
            {"普通": 998000, "异色": 1000, "闪光": 1000, "异色闪光": 0, "星彩": 0, "星彩闪光": 0}
PAID = '''
EXCLUDED = {"secret_shop"}
PAID_TEXT_ROWS = {}
PAID_ROW_KEYS = {"game": ("title", r"^PASS_")}
PAID_ROW_IDS = {"common_item": (77,)}
PAID_TEXT_COLS = {}
import re
def paid_name(path):
    return "通行证" if re.search(r"(^|/)BP_", path) else None
'''


def table(rows, text=()):
    """配置表的样子：文字列里存的是键，文字另放。"""
    texts, out = {}, []
    for row in rows:
        row = dict(row)
        for name in text:
            keys = []
            for part in str(row.get(name, "")).split("|"):
                keys.append(str(len(texts) + 1))
                texts[keys[-1]] = part
            row[name] = "|".join(keys)
        out.append(row)
    names = list(dict.fromkeys(k for row in rows for k in row))
    return {"columns": [{"name": n, "text": n in text} for n in names], "rows": out, "texts": {"zh-CN": texts}}


def skill(i, name, role, owner, **logic):
    return {"id": i, "name_zh": name, "element": "1", "used_by": [f"{owner}:{role}"],
            "logic": {"cool_down_ms": 0, "sp_cost": 0, **logic}, "description_in_parent": False}


def kibo(i, name, element, stage, before=None, after=None, **more):
    return {"id": i, "codex_no": i - 9000, "in_codex": True, "name": {"zh-CN": name, "ja-JP": more.pop("ja", "")},
            "element": [element], "race_name": ["毛绒族"], "stage": stage, "rarity": 1, "pet_group": 7,
            "pet_group_name": "团圆系", "evo_from": before, "evo_next": after, "evo_level_need": 20 if after else None,
            "evo_items": [], "catchable": True, "catch_hp": 10000, "is_special_individual": 0, "innate_dna": [], "special_dna": [],
            "how_to_get": {"zh-CN": "还没见过，去找找吧"}, "eggs": [], **more}


def species(pet, name, group=None, time=None, blocked=False, param=11, area=""):
    row = {"pack": pet, "enemy": pet, "enemy_name": name, "pet": pet, "name": name,
           "level_policy": {"type": 1, "param": param, "area_param": area}}
    if group is not None:
        row.update(group=group, time=time, group_no_special=blocked)
    return row


def point(obj, cluster, x, z, rows, scene=100, random=None, no_special=False, category="fixed", time="", hidden=False, appear=()):
    return {"scene": scene, "object": obj, "x": x, "y": 5., "z": z, "region": scene * 1000 + 2, "areas": [scene * 1000 + 2],
            "category": category, "cluster": cluster, "species": rows, "random": random, "no_special": no_special,
            "display_count": len(rows), "group": {"appear_time": time}, "refresh": {"raw": "6|600"},
            "init_hidden": hidden, "appear": {"raw": "", "decoded": list(appear)}}


def sources():
    """源文件路径 → 内容。团团兽、圆圆兽是一个系；方方兽只在随机点出；石头怪不是奇波。"""
    T = "tables/local/tables/"
    lucky = {"id": 1, "by_time": [{"time": 0, "groups": [{"group": 51, "prob": 1.}]}],
             "after_condition": [{"time": 0, "groups": [{"group": 52, "prob": .5}, {"group": 53, "prob": .5}]}],
             "common_condition": [{"text": "完成任务「小考一」"}]}
    square = [[0, 0], [100, 0], [100, 100], [0, 100]]
    out = {
        "tables/scripts/paid.py": PAID,
        "combat/combat.json": {
            "elements": [{"id": i, "name": n + "属性", "abbr": n} for i, n in enumerate("无火风地")],
            "restraint_matrix": {"element_ids": [0, 1, 2, 3], "values_permyriad": [
                [0, 0, 0, 0], [0, 0, 2500, -2500], [0, -2500, 0, 2500], [0, 2500, -2500, 0]]},
            "element_marks": [{"id": 1, "name": "火花印", "kind": "element_mark", "held": "攒着能加一点攻击。", "spent": "用掉会炸一下。",
                               "desc_plain": "攒着能加一点攻击。用掉会炸一下。"}],
            "professions": [{"id": 1, "name": "快手", "desc_plain": "打得很快。"}],
            "enums": {"skill_role_zh": {"attack": "平打", "skill": "小招", "ultimate": "大招", "exit": "换人招", "counter": "反制技"}},
            "keybindings": {"pc_default_from_settings_table": [
                {"action_zh": "反制技", "default_key": "RMB", "input_actions": ["MainCounter"]}]},
            "characters": [{"id": 1, "name": "阿甲", "english_name": "A JIA", "gender": None, "rarity": 4, "element": 1, "sub_element": None,
                            "profession_name": "快手", "weapon_type_name": "木棍", "swap_skill_type": "exit", "passive_skills": [15],
                            "combat_profile": {
                                "attack": {"skill": 11, "cd_ms": 0, "sp_cost": 0, "trigger": "Up"},
                                "skill": {"skill": 12, "cd_ms": 9000, "sp_cost": 0, "trigger": "Down"},
                                "ultimate": {"skill": 13, "cd_ms": 0, "sp_cost": 100, "trigger": "Down"},
                                "exit": {"skill": 14, "cd_ms": 20000, "sp_cost": 0, "trigger": "Down"}}}],
            "skills": {"11": skill(11, "三连敲", "attack", "hero:1"), "12": skill(12, "火花四溅", "skill", "hero:1", cool_down_ms=9000),
                       "13": skill(13, "大火球", "ultimate", "hero:1", sp_cost=100), "14": skill(14, "回头一敲", "exit", "hero:1"),
                       "15": skill(15, "被动技能2", "passive", "hero:1"), "16": skill(16, "Skill9 -【备用】", "variant", "hero:1"),
                       "21": skill(21, "滚来滚去", "signature", "kibo:9001", cool_down_ms=18000, sp_cost=100),
                       "22": skill(22, "软绵绵", "trait", "kibo:9001")},
            "kibo_specials": [{"id": 9001, "name": "团团兽", "signature_skills": [21], "joint_skills": [], "trait_skills": [22]}],
            "buffs": [{"id": 1, "name_zh": "冒烟", "desc_zh": "每秒掉一点血。"}, {"id": 2, "name_zh": "占位", "desc_zh": "占位"}],
            "enemies": {str(i): {"id": i, "name_zh": n, "enemy_type": t, "elements": [e], "stance_breakable": s, "catch_hp": h, "pet_id": p,
                                 "joint_attack_points_permyriad": [7000] if s else []}
                        for i, n, t, e, s, h, p in ((301, "团团兽", 3, 3, 0, 0, 9001), (302, "团团兽", 2, 3, 1, 3000, 9001),
                                                    (303, "石头怪", 1, 3, 1, 0, None))},
            "stages": [{"dungeon": d, "enemies": [{"enemy": 303, "name_zh": "石头怪", "count": 1, "type": 1, "elements": [3]}]}
                       for d in (501, 502, 601)],
            "world_bosses": [{"id": 71, "name_zh": "圆圆兽", "enemy_name_zh": "圆圆兽", "kind": "boss", "scene": 100, "element": [2],
                              "battle_radius_m": 25, "levels_by_world_difficulty": [[1, 30], [2, 50], [9, 99]], "catch_hp": 1500, "pet": 9002}]},
        "gapfill/tables/combat/combat_ext.json": {
            "team_recommend": {"formation_petsell_types": {"1": "火花搭档"}, "heroes": {"1": {"recommended_kibo": [[1, 9002]]}}},
            "battle_attributes": [{"id": 1, "name": "攻击"}, {"id": 7, "name": "暴击率"}]},
        "capture/capture.json": {
            "resource_version": VERSION + " (样本)",
            "starlink_cards": [{"item_id": 88, "name": {"zh-CN": "普通的圆卡"}, "catch_value": 20, "is_fixed": False,
                                "quality_name": "白", "obtain_hint": ["家里做"], "description": {"zh-CN": "抓奇波用。"}}],
            "kibo_species": [kibo(9001, "团团兽", 3, 1, after=9002, ja="ダンダン"), kibo(9002, "圆圆兽", 2, 2, before=9001),
                             kibo(9003, "方方兽", 1, 1, pet_group=8, pet_group_name="方方系", catch_hp=3000),
                             kibo(9004, "扁扁兽", 1, 1, pet_group=9, pet_group_name="扁扁系")]},
        T + "pet.json": table([{"id": 9001, "attrRecommend": "7|1", "dnaRecommend": "31|32"}]),
        T + "pet_dna.json": table([{"id": 31, "name": "勤快·普通"}, {"id": 32, "name": "勤快·优良"}, {"id": 33, "name": "胆大·普通"}], ["name"]),
        T + "pet_dnapool.json": table([{"id": 1, "dnaGroup": 1000, "dna": 31}, {"id": 2, "dnaGroup": 1000, "dna": 32},
                                       {"id": 3, "dnaGroup": 1001, "dna": 31}, {"id": 4, "dnaGroup": 1001, "dna": 32},
                                       {"id": 5, "dnaGroup": 1001, "dna": 33}]),
        T + "skill_level.json": table(
            [{"skillId": 12, "level": n, "skillDescribe": d, "name": "火花|余波", "value": v} for n, d, v in (
                (1, "扔出火花，造成{0}伤害。\n按<actionkey>MainInput/MainCounter</actionkey>能<color=#f00>接着扔</color>，再造成{1}伤害。", "100%|40%"),
                (2, "", "150%|40%"), (3, "", "200%|60%"))]
            + [{"skillId": 11, "level": 1, "skillDescribe": "连敲三下，造成{0}伤害。", "name": "敲", "value": "80%"},
               {"skillId": 15, "level": 1, "skillDescribe": "攻击提高一成。", "name": "", "value": ""},
               {"skillId": 21, "level": 1, "skillDescribe": "滚过去撞一下，造成{0}伤害。", "name": "撞", "value": "300%"},
               {"skillId": 22, "level": 1, "skillDescribe": "挨打少掉一成血。", "name": "", "value": ""}], ["skillDescribe", "name"]),
        "world/world/kibo_special.json": {
            "species": [{"id": i, "name": n, "refresh_daily_ppm": RED if ok else None, "refresh_once_ppm": BLUE if ok else None}
                        for i, n, ok in ((9001, "团团兽", 1), (9002, "圆圆兽", 1), (9003, "方方兽", 1), (9004, "扁扁兽", 0))],
            "boss_special_prob": [{"monster": 9002, "pet": 9002, "name": "圆圆兽", "refresh_daily_ppm": BLUE, "refresh_once_ppm": BLUE}]},
        "gapfill/world/world/spawn_points.json": [
            point(1, 0, 10, 10, [species(9001, "团团兽")] * 3), point(2, 0, 12, 10, [species(9001, "团团兽", area="100002#12")]),
            point(3, 1, 60, 60, [species(9001, "团团兽")] * 2, no_special=True, time="夜晚"),
            point(4, 2, 80, 20, [species(9001, "团团兽", 51, 0), species(9003, "方方兽", 52, 0), species(9003, "方方兽", 53, 0, True)],
                  random=lucky, category="random"),
            point(5, 3, 30, 30, [{**species(303, "石头怪"), "pet": None, "name": None}], scene=101),
            point(6, 4, 90, 90, [species(9001, "团团兽")] * 2, hidden=True, no_special=True),          # 剧情用的，平时不在
            point(7, 5, 95, 5, [species(9003, "方方兽")], appear=[
                {"code": 12045, "params": ["7", "3"], "task_name": "开头", "text": ""}, {"code": 2010, "params": ["18", "6"], "text": ""}])],
        "gapfill/world/world/kibo_spawns_v2.json": [
            {"scene": 100, "object": i, "x": x, "y": 0., "z": 40., "region": 100002, "pet": pet, "name": name, "init_status": off,
             "appear": {"decoded": []}}
            for i, x, pet, name, off in ((900, 40., 9001, "团团兽", 0), (901, 41., 9001, "团团兽", 0), (950, 41., None, None, 0),
                                         (960, 5., 9001, "团团兽", 1))],
        "world/world/kibo_clusters.json": {"clusters": [
            {"id": 0, "scene": 100, "objects": [900, 901, 950]}, {"id": 1, "scene": 100, "objects": [960]}]},
        "world/world/regions.json": [
            {"id": 100001, "scene": 100, "kind": "region", "name": "风铃草原", "parent": 100000, "polygon_xz": square},
            {"id": 100002, "scene": 100, "kind": "zone", "name": "1-1", "parent": 100001, "polygon_xz": square},
            {"id": 100003, "scene": 100, "kind": "place", "name": "听雨亭", "parent": 100001,
             "polygon_xz": [[0, 0], [20, 0], [20, 20], [0, 20]]},
            {"id": 101001, "scene": 101, "kind": "region", "name": "碎石滩", "parent": 101000, "polygon_xz": square},
            {"id": 101002, "scene": 101, "kind": "zone", "name": "2-1", "parent": 101001, "polygon_xz": square}],
        "world/world/markers.json": [
            {"scene": 100, "type": 2, "type_name": "大节点", "name": "风铃草原·大节点", "region": 100001, "hidden": False,
             "landing": {"id": 1, "scene": 100, "x": 10., "y": 5., "z": 50., "type": 2}},
            {"scene": 100, "type": 2, "type_name": "大节点", "name": "藏起来的节点", "region": 100001, "hidden": True,
             "landing": {"id": 2, "scene": 100, "x": 11., "y": 5., "z": 11., "type": 2}}],
        "gapfill/world/world/teleports_v2.json": {"points": [
            {"id": 1, "name": "", "scene": 100, "type": 2, "teleportable": True, "x": 10., "y": 5., "z": 50.},
            {"id": 2, "name": "", "scene": 100, "type": 2, "teleportable": True, "x": 11., "y": 5., "z": 11.},
            {"id": 3, "name": "只是地名", "scene": 100, "type": 3, "teleportable": False, "x": 1., "y": 5., "z": 1.}]},
        "world/world/bosses.json": [{"id": 71, "name": "圆圆兽", "scene": 100, "region": 100001, "object": 700, "position": {"x": 5., "y": 5., "z": 5.},
                                     "group": {"no_special_kibo": False}}],
        "gapfill/world/world/egg_nests.json": {
            "groups": [{"group": 1, "quantity_per_round": 2, "cycle": {"text": "每周刷新（推断，需实机确认）"}, "scenes": [100]}],
            "nests": [{"id": i, "group": 1, "scene": 100, "x": 15. + i, "y": 9., "z": 15.,
                       "actions_by_world_level": {"1": {"entries": [{"name": "圆蛋", "prob": .75}, {"name": "扁蛋", "prob": .25}]}}}
                      for i in range(3)]},
        "gapfill/tables/growth/growth_sources.json": {
            "stages": [{"kind": "material", "id": 1, "name": "试炼洞", "tag_name": "基础材料", "diff": n, "diff_name": m, "dungeon": d,
                        "recommended_level": lv, "star_rewards": [[{"type": 3, "id": 81, "count": 5, "name": "亮晶石"}]]}
                       for n, m, d, lv in ((1, "Ⅰ", 501, 15), (2, "Ⅱ", 502, 30))],
            "stamina_chests": [{"id": i, "type": 7, "world_filter": f"4|{d}", "drop": drop, "rewards": show,
                                "cost": [{"type": 10, "id": 3, "count": 30, "name": "体力水"}]}
                               for i, d, drop, show in ((1, 501, 1001, []), (2, 502, 1002, []),
                                                        (3, 601, 1003, [{"type": 3, "id": 82, "count": -1, "name": "暗晶石"}]),
                                                        (4, 999, 1002, []), (5, 998, 1002, []))],
            "boss_first_chests": [{"id": 1, "drop": 1003, "world_filter": "100|700",
                                   "rewards": [{"type": 10, "id": None, "paid_hidden": True}, {"type": 3, "id": 81, "count": 9, "name": "亮晶石"}]}],
            "world_difficulty_drop": [{"id": 1, "monster_type": 3, "level_range": [1, 30], "drop": 1004}],
            "items": {"3:81": {"type": 3, "id": 81, "name": "亮晶石"}, "3:82": {"type": 3, "id": 82, "name": "暗晶石"},
                      "33:5": {"type": 33, "id": 5, "name": None}, "3:77": {"type": 3, "id": 77, "name": "氪金石"},
                      "3:78": {"type": 3, "id": 78, "name": "季票奖章"}, "3:99": {"type": 3, "id": 99, "name": None}}},
        T + "drop.json": table([
            {"id": n, "dropId": d, "dropGroupId": g, "weight": w, "type": t, "itemId": i, "minValue": lo, "maxValue": hi,
             "tacticsGroup": 0, "tacticsWeight": 0, "tacticsValue": 0, "allowanceValue": 0}
            for n, (d, g, w, t, i, lo, hi) in enumerate((
                (1001, 1, 100, 3, 81, 4, 4), (1001, 2, 50, 27, 2001, 2, 4), (1001, 2, 50, 0, 0, 0, 0),
                (1002, 1, 100, 3, 81, 10, 10), (1003, 1, 100, 15, 6, 1, 1), (1004, 1, 100, 3, 82, 0, 1),
                (2001, 1, 30, 3, 82, 1, 1), (2001, 1, 10, 3, 81, 1, 1)))]),
        T + "common_item.json": table(
            [{"id": 81, "name": "亮晶石", "desc": "会发光的石头。", "wayDesc": "试炼洞Ⅰ|商城购买", "icon": "UI/a.png"},
             {"id": 82, "name": "暗晶石", "desc": "不发光的石头。", "wayDesc": "", "icon": "UI/b.png"},
             {"id": 77, "name": "氪金石", "desc": "要花钱。", "wayDesc": "", "icon": "UI/c.png"},
             {"id": 78, "name": "季票奖章", "desc": "季票里的。", "wayDesc": "", "icon": "UI/BP_1.png"}], ["name", "desc", "wayDesc"]),
        T + "accessory.json": table([{"id": 6, "name": "旧手套", "desc": "破了个洞。"}], ["name", "desc"]),
        T + "accessory_customed.json": table([{"id": 5, "accessoryId": 6}]),
        T + "dungeon_entrust.json": table([{"id": 1, "subName": "1-1", "name": "送信", "dungeonId": 601, "level": 10}], ["subName", "name"]),
        T + "dungeon_entrust_type.json": table([{"id": i, "name": n} for i, n in ((1, "主要委托"), (6, "每周委托"), (7, "每天委托"), (10, "危险委托"))], ["name"]),
        "gapfill/flight/mount/mounts.json": {"version": VERSION, "mounts": [
            {"id": 9001, "name": "团团兽", "moveType": [1], "moveType_meaning": ["陆行"], "can_fly": False, "hook_fly": False, "glide": False,
             "derived": {"ground_speed_mps(35)": 8., "fly_speed_mps(35*47)": None, "hover_vertical_target_mps": None}}]},
        "gapfill/battle/out/tutorial/tutorial.json": {
            "tutorial_groups": [{"id": 1, "tab": "战斗", "name": "反制技", "guide_pic_ids": [1, 2]}],
            "guide_pics": [{"id": 1, "title": "能反制的时候", "desc": "看见<color={highlight}>黄圈</color>就准备。"},
                           {"id": 2, "title": "反制技", "desc": "按<actionkey>MainInput/MainCounter</actionkey>打断它。"},
                           {"id": 3, "title": "走路·其一", "desc": "往前走。"}, {"id": 4, "title": "走路·其二", "desc": "往后走。"},
                           {"id": 5, "title": "【废弃】", "desc": ""}]},
        T + "world_difficulty.json": table([{"id": 1, "name": "容易", "modifierName": "一之星", "modifierTitle": "星脉|安静"},
                                            {"id": 2, "name": "不容易", "modifierName": "二之星", "modifierTitle": "星脉|吵闹"}],
                                           ["name", "modifierName", "modifierTitle"]),
        T + "world_difficulty_city.json": table(
            [{"id": i, "mapid": m, "difficultLv": n, "name": a, "modifierTitle": b, "desc": d, "condition": c, "dnaPoolList": p, "addPet": e,
              "petAbilityTop": f"UI/x/tex_icon_petscore_{s}.png"} for i, m, n, a, b, d, c, p, e, s in (
                (1, 100, 1, "一之星", "星脉|安静", "Lv.1 - Lv.30", "12045#7#3", "1000", "", "C"),
                (2, 100, 2, "二之星", "星脉|吵闹", "Lv.25 - Lv.60", "2007#8", "1001", "9003", "SS"),
                (3, 101, 2, "二之星", "星脉|吵闹", "Lv.40 - Lv.70", "2007#8", "1000", "", "SS"))], ["name", "modifierTitle", "desc"]),
        T + "world_difficulty_obj_level.json": table([{"groupid": g, "difficultLv": n, "mapid": m, "monsterLevel": v} for g, n, m, v in (
            (11, 1, 100, 5), (11, 2, 100, 30), (12, 1, 100, 9), (12, 2, 100, 44), (11, 2, 101, 41))]),
        T + "task.json": table([{"id": 7, "name": "开头", "unlockcondition": ""},
                                {"id": 8, "name": "小考一", "unlockcondition": "2007#7|2004#25"}], ["name"]),
        T + "game.json": table([{"title": "WORLD_DIFFICULT_CD", "value": "1"}, {"title": "PASS_PRICE", "value": "68"}]),
        T + "words.json": table([{"title": "notice_worlddifficulty_explanation", "words": "越往上怪越凶，东西越好。"},
                                 {"title": "world_difficulty_cd", "words": "刚换过，等等再换"},
                                 {"title": "monster_mode_block_difficulty", "words": "变身的时候不能换"}], ["words"]),
    }
    return out


def harvest(root, change=None):
    """把样本写成解包产物目录；change 可以先改内容，返回 None 的文件不写。"""
    files = sources()
    if change:
        change(files)
    for name, data in files.items():
        path = Path(root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return Path(root)


def package(case, change=None, **kwargs):
    """建好一份样本库，返回放数据包的目录。"""
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    root = Path(folder.name)
    builder.build(harvest(root / "harvest", change), root / "game_data", log=lambda *_: None, **kwargs)
    return root / "game_data"


def query(root, sql, *args):
    with closing(sqlite3.connect(Path(root) / VERSION / "knowledge.sqlite")) as con:
        return con.execute(sql, args).fetchall()


class BuildTests(unittest.TestCase):
    def test_database_and_manifest_are_written_together(self):
        root = package(self)
        folder = root / VERSION
        self.assertEqual({"knowledge.sqlite", "knowledge.json"}, {p.name for p in folder.iterdir()})
        note = json.loads((folder / "knowledge.json").read_text(encoding="utf-8"))
        self.assertEqual(VERSION, note["version"])
        self.assertEqual((folder / "knowledge.sqlite").stat().st_size, note["file"]["bytes"])
        self.assertEqual(64, len(note["file"]["sha256"]))
        self.assertEqual(len(builder.SOURCES), len(note["sources"]))
        self.assertTrue(all(row["bytes"] > 0 and len(row["sha256"]) == 64 for row in note["sources"]))
        self.assertEqual([], note["missing"])
        self.assertEqual(4, note["counts"]["奇波"])
        self.assertEqual(1, note["counts"]["角色"])
        self.assertRegex(note["built_beijing"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")

    def test_missing_source_stops_and_says_what_is_lost(self):
        root = package(self)
        before = (root / VERSION / "knowledge.sqlite").read_bytes()

        def cut(files):
            del files["gapfill/flight/mount/mounts.json"]
        source = harvest(root.parent / "short", cut)
        with self.assertRaises(builder.Missing) as caught:
            builder.build(source, root, log=lambda *_: None)
        self.assertIn("gapfill/flight/mount/mounts.json", str(caught.exception))
        self.assertIn("坐骑", str(caught.exception))
        self.assertEqual(before, (root / VERSION / "knowledge.sqlite").read_bytes())
        said = []
        builder.build(source, root, allow_missing=True, log=said.append)
        note = json.loads((root / VERSION / "knowledge.json").read_text(encoding="utf-8"))
        self.assertEqual("gapfill/flight/mount/mounts.json", note["missing"][0]["file"])
        self.assertIn("坐骑", note["missing"][0]["lost"])
        self.assertTrue(any("mounts.json" in line for line in said))

    def test_any_single_missing_source_can_be_worked_around(self):
        root = package(self)
        source, aside = root.parent / "harvest", root.parent / "aside"
        for key, (name, lost) in builder.SOURCES.items():
            if key == "paid":
                continue
            with self.subTest(name):               # 只写一套样本，轮流藏起一个文件
                (source / name).rename(aside)
                builder.build(source, root, allow_missing=True, log=lambda *_: None)
                aside.rename(source / name)
                note = json.loads((root / VERSION / "knowledge.json").read_text(encoding="utf-8"))
                self.assertEqual([{"file": name, "lost": lost}], note["missing"])

    def test_point_without_an_area_code_is_placed_by_its_position(self):
        root = package(self, lambda f: f["gapfill/world/world/spawn_points.json"][4].update(region=None, areas=[]))
        self.assertEqual([("碎石滩",)], query(root, "SELECT area FROM site WHERE code = '群落3'"))

    def test_paid_list_itself_is_required(self):
        with tempfile.TemporaryDirectory() as folder:
            source = harvest(Path(folder) / "h", lambda files: files.pop("tables/scripts/paid.py"))
            with self.assertRaises(builder.Missing):
                builder.build(source, Path(folder) / "out", allow_missing=True, log=lambda *_: None)

    def test_failed_build_keeps_the_old_database(self):
        root = package(self)
        before = (root / VERSION / "knowledge.sqlite").read_bytes()
        with patch.object(builder, "write", side_effect=RuntimeError("写到一半")), self.assertRaises(RuntimeError):
            builder.build(root.parent / "harvest", root, log=lambda *_: None)
        self.assertEqual(before, (root / VERSION / "knowledge.sqlite").read_bytes())
        self.assertEqual({"knowledge.sqlite", "knowledge.json"}, {p.name for p in (root / VERSION).iterdir()})

    def test_other_files_of_the_package_are_left_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            keep = Path(folder) / "out" / VERSION / "manifest.json"
            keep.parent.mkdir(parents=True)
            keep.write_text("地形包的清单", encoding="utf-8")
            builder.build(harvest(Path(folder) / "h"), Path(folder) / "out", log=lambda *_: None)
            self.assertEqual("地形包的清单", keep.read_text(encoding="utf-8"))

    def test_sources_of_different_versions_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            source = harvest(Path(folder) / "h", lambda f: f["gapfill/flight/mount/mounts.json"].update(version="124"))
            with self.assertRaisesRegex(ValueError, "版本"):
                builder.build(source, Path(folder) / "out", log=lambda *_: None)

    def test_paid_things_are_filtered_again_and_counted(self):
        said = []
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            builder.build(harvest(root / "h"), root / "out", log=said.append)
            text = "\n".join(str(row) for row in query(root / "out", "SELECT name, brief, lines, data FROM entry"))
            note = json.loads((root / "out" / VERSION / "knowledge.json").read_text(encoding="utf-8"))
        for word in ("氪金石", "季票奖章", "商城", "购买"):   # 按编号、按图标、按途径里的字
            self.assertNotIn(word, text)
        self.assertIn("试炼洞Ⅰ", text)                       # 同一格里没问题的途径还在
        self.assertEqual({"编号在名单里": 1, "图标是付费的": 1, "文字提到付费": 1, "常量在名单里": 1}, note["paid_dropped"])
        self.assertTrue(any("付费" in line and "4" in line for line in said))

    def test_paid_table_can_never_be_a_source(self):
        extra = dict(builder.SOURCES, shop=("tables/local/tables/secret_shop.json", "不该有"))
        with patch.object(builder, "SOURCES", extra), tempfile.TemporaryDirectory() as folder:
            source = harvest(Path(folder) / "h", lambda f: f.update({"tables/local/tables/secret_shop.json": table([{"id": 1}])}))
            with self.assertRaisesRegex(ValueError, "付费"):
                builder.build(source, Path(folder) / "out", log=lambda *_: None)

    def test_nested_drops_become_an_average_per_run(self):
        root = package(self)
        rows = {(name, tier): expect for name, tier, expect in
                query(root, "SELECT way.name, tier, expect FROM way JOIN entry ON entry.id = item WHERE entry.name = '亮晶石' AND once = 0")}
        self.assertAlmostEqual(4 + .5 * 3 * .25, rows[("试炼洞", "Ⅰ")])    # 固定 4 个，加一半机会开 2–4 次小袋子
        self.assertAlmostEqual(10, rows[("试炼洞", "Ⅱ")])
        dark = query(root, "SELECT expect FROM way JOIN entry ON entry.id = item WHERE entry.name = '暗晶石' AND way.name = '送信'")
        self.assertEqual([(None,)], dark)                                 # 游戏里显示会掉，掉落表里没写数量：留空，不猜

    def test_unnamed_reward_is_resolved_through_the_equipment_table(self):
        self.assertEqual([("旧手套",)], query(package(self), "SELECT name FROM entry WHERE code = '33:5'"))

    def test_levels_follow_the_first_area_of_the_point(self):
        root = package(self)
        rows = {json.dumps(json.loads(v), sort_keys=True) for v, in query(
            root, "SELECT levels FROM habitat JOIN site ON site.id = site WHERE site.code = '群落0'")}
        self.assertEqual({'{"1": 5, "2": 30}', '{"1": 9, "2": 44}'}, rows)

    def test_build_runs_at_the_lowest_priority(self):
        calls = []
        with patch.object(builder, "lower_priority", side_effect=lambda: calls.append("低")), \
                patch.object(builder, "build", side_effect=lambda *a, **k: calls.append("建")):
            builder.main(["--harvest", "x", "--out", "y"])
        self.assertEqual(["低", "建"], calls)


if __name__ == "__main__":
    unittest.main()
