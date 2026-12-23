"""养成资料的整理工具：用几张编造的小原始表跑一遍，核对拆掉落、认条件、去付费内容。"""
import json
import tempfile
import unittest
from pathlib import Path

from tools import build_growth_data as B


def drop(did, sub, weight, kind, item, low, high=None):
    return {"dropId": did, "dropGroupId": sub, "weight": weight, "type": kind, "itemId": item,
            "minValue": low, "maxValue": low if high is None else high}


def coin(number, name, way="", said="", hold=0):
    return {"id": number, "name": name, "way": way, "wayDesc": said, "desc": "", "holdLimit": hold}


def chest(where, need, group, shown, first=0):
    return {"worldFilter": where, "need": need, "drop": group, "rewardDisplay": shown, "firstclear": first}


class Drops(unittest.TestCase):
    def expand(self, *rows, did=1):
        return {key: tuple(round(v, 4) for v in value) for key, value in B.expand(B.group(rows, "dropId"), did, {500: "15:77"}).items()}

    def test_fixed_and_range(self):
        got = self.expand(drop(1, 1, 100, 3, 9, 4), drop(1, 2, 100, 10, 2, 9, 11))
        self.assertEqual(got, {"3:9": (4, 4, 4, 0), "10:2": (10, 9, 11, .6667)})

    def test_one_of_a_subgroup_by_relative_weight(self):
        """同一子组只出一样，权重只看比例；写明「什么都没有」的那行也占份。"""
        got = self.expand(drop(1, 1, 30, 3, 9, 2), drop(1, 1, 10, 0, 0, 0))
        self.assertEqual(got, {"3:9": (1.5, 0, 2, .75)})
        same = self.expand(drop(1, 1, 100, 3, 9, 1), drop(1, 1, 100, 3, 9, 1))
        self.assertEqual(same, {"3:9": (1, 1, 1, 0)})
        self.assertEqual(self.expand(drop(1, 1, 0, 3, 9, 1)), {})

    def test_nested_group_runs_several_times(self):
        got = self.expand(drop(1, 1, 100, 27, 2, 2, 4), drop(2, 1, 50, 3, 9, 1), drop(2, 1, 50, 3, 8, 1))
        # 平均 3 回，每回一半机会：3*0.25 + 2/3*0.25
        self.assertEqual(got, {"3:9": (1.5, 0, 4, .9167), "3:8": (1.5, 0, 4, .9167)})

    def test_gear_template_becomes_the_gear(self):
        self.assertEqual(self.expand(drop(1, 1, 1, 33, 500, 1)), {"15:77": (1, 1, 1, 0)})

    def test_display_check(self):
        gain = {"3:9": (2., 2, 2, 0.), "10:2": (10., 9, 11, .7), "3:8": (.5, 0, 1, .25)}
        self.assertEqual(B.display_problems("3#9#2|10#2#9#11|3#8#-1#1", gain, {}), [])
        self.assertEqual(len(B.display_problems("3#9#3|3#7#-1#1", gain, {})), 2)


class Conditions(unittest.TestCase):
    def test_levels_and_story(self):
        self.assertEqual(B.condition("2004#15|13112#10101#1"), {"player": 15, "before": 10101})
        self.assertEqual(B.condition("2004#30|13044#24#1"), {"player": 30, "story": 24})
        self.assertEqual(B.condition("(12045#1#2)&&(2004|20)"), {"player": 20})
        self.assertEqual(B.condition(""), {})

    def test_cost_text(self):
        self.assertEqual(B.cost("3#5#2|10#2#100|10#2#50"), {"3:5": 2, "10:2": 150})
        self.assertEqual(B.cost(""), {})
        self.assertEqual(B.cost("0"), {})
        self.assertEqual(B.money("71#5|72#6"), {"10:71": 5, "10:72": 6})
        for text in ("71#5", "3#5", "3#5#x"):       # 看不懂就停，不能悄悄漏掉
            with self.subTest(text=text), self.assertRaises(ValueError):
                B.cost(text)
        with self.assertRaises(ValueError):
            B.money("10#71#5")


def tables():
    """最小的一套原始表：一个角色、一个灵子、一件装备、一只奇波、两个副本。"""
    return {
        "words": [{"title": f"talent_page_skill_type_{i}", "words": name} for i, name in enumerate(("平砍", "小招", "大招", "换人招"), 1)],
        "game": [{"title": k, "value": v} for k, v in (("HERO_LEVELUP_GOLD", "2000"), ("WEAPON_LEVELUP_GOLD", "3000"), ("PET_LEVELUP_GOLD", "0"),
                 ("STAMINA_TIME", "360"), ("STAMINA_LIMIT", "1000"), ("Weeklychallengetimes", "3"), ("PET_DNA_MAX_NUM", "8"))],
        "currency": [coin(1, "钻石"), coin(2, "铜板"), coin(71, "火尘", "5", hold=600), coin(104, "票根"), coin(413, "碎玻璃", said="打碎瓶子")],
        "common_jump": [{"id": i, "type": 1, "page": page, "param": ""} for i, page in (
            (5, "pageHomeCollection"), (6, "PageBattlePass"), (7, "pageProductAccessoryNew"), (8, "pageDungeonMaterial"))],
        "common_item": [{"id": i, "name": n, "type": t, "useFunction": f, "way": "", "wayDesc": w, "giftBagReward": g} for i, n, t, f, w, g in (
            (11, "小书", 400, "100", "", ""), (21, "红石一", 424, "", "", ""), (22, "红石二", 424, "", "", ""), (31, "磨石", 401, "", "", ""),
            (41, "小果", 402, "100", "", ""), (51, "青果", 321, "", "家园果树", ""), (52, "小鸟的回声", 503, "", "", ""), (53, "力量果", 320, "", "家园果树", ""),
            (54, "勇气果", 322, "", "商城购买", ""), (55, "勇气果", 322, "", "果树", ""), (56, "小鸟的回声", 503, "", "图鉴", ""),
            (61, "挑一个的盒子", 6, "", "某个商店", "3#21#1|3#22#1"), (62, "花钱的盒子", 6, "", "", "3#21#1|9#1#1"))],
        "hero": [{"id": 1, "name": "阿木", "isUsable": 1}, {"id": 2, "name": "", "isUsable": 0}],
        "hero_level": [{"lv": i, "exp": i * 10, "condition": f"2004|{1 if i < 3 else 20}"} for i in (1, 2, 3)],
        "talent_rank": [{"heroId": 1, "rank": r, "rankBreakthroughItem": "1|2", "rankBreakthroughCoin": "10#2#400" if r == 1 else "",
                         "rankLevelLimit": r, "condition": "2009|2", "isVisible": 1} for r in (2, 1)],
        "talent_rune": [{"id": 1, "runeItem": 21, "equipRuneThroughCoin": 100, "equipRuneCoin": "71#5", "equipRuneCost": "", "runeSkill": "1#1"},
                        {"id": 2, "runeItem": 22, "equipRuneThroughCoin": 200, "equipRuneCoin": "", "equipRuneCost": "", "runeSkill": ""}],
        "talent_rune_compose": [{"id": 22, "items": "3#21#5", "condition": "13044#3#1"}],
        "soulessence": [{"id": 1, "name": "木牌", "rarity": 3, "way": ""}, {"id": 2, "name": "花钱的牌", "rarity": 3, "way": "6|"}],
        "soulessence_level": [{"lv": i, "rarity": 3, "exp": i} for i in (1, 2)],
        "soulessence_rank": [{"relatedId": s, "rank": r, "rankUpItem": "", "rankUpCoin": 10 * r, "condition": "2004|20" if r == 1 else "0",
                              "rankLevelLimit": r} for s in (1, 2) for r in (1, 2)],
        "accessory": [{"id": 77, "name": "铁剑", "rarity": 2, "type": 1, "way": "7|8", "wayDesc": ""},
                      {"id": 78, "name": "木剑", "rarity": 0, "type": 1, "way": "9", "wayDesc": "随身小手工"}],
        "accessory_level": [{"accessoryId": 77, "level": 1, "item": ""}, {"accessoryId": 77, "level": 0, "item": "3#31#2|10#2#5"}],
        "accessory_upgrade": [{"rarity": 2, "grade": 1, "count": 1, "cost": "10#2#50"}],
        "accessory_customed": [{"id": 500, "accessoryId": 77}],
        "pet": [{"id": i, "name": "小鸟", "starsoulId": 1000, "starsoulItem": echo, "dnaRecommend": "81|82", "attrRecommend": "1",
                 "iconographyDrop": "", "iconographyshow": 1, "iconographyNumSuffix": mark} for i, echo, mark in ((9, 52, ""), (10, 56, "A"))],
        "pet_level": [{"lv": 1, "exp": 5, "condition": "2004|1"}],
        "pet_rank": [{"petId": 9, "nextPetId": 0, "levelNeed": 0, "rankBreakthroughItem": "", "rankBreakthroughCoin": 0}],
        "pet_starsoul": [{"templateId": 1000, "group": 1, "node": 1, "type": 1, "unlocklevel": 0, "item": "3#51#4", "kiboItemNum": 1},
                         {"templateId": 1000, "group": 2, "node": 1, "type": 3, "unlocklevel": 0, "item": "", "kiboItemNum": 0}],
        "pet_talent_upgrade": [{"attrId": 1, "level": 1, "nextExpVal": 100}, {"attrId": 1, "level": 2, "nextExpVal": 0}],
        "pet_learningenum": [{"name": "攻", "attributeEnum": 1}],
        "pet_feed_item": [{"id": 53, "type": 1, "param": "1#100", "dnaParam": 0}, {"id": 54, "type": 3, "param": "", "dnaParam": 81},
                          {"id": 55, "type": 3, "param": "", "dnaParam": 82}],
        "pet_dna": [{"id": 81, "name": "勇气·一", "rarity": 3}, {"id": 82, "name": "勇气·二", "rarity": 4}],
        "skill_level": [{"skillId": 81, "level": 1, "skillDescribe": "<b>力气</b>加一。"}],
        "dungeon_entrust_type": [{"id": 1, "name": "主线"}, {"id": 6, "name": "每周"}, {"id": 7, "name": "日常"}, {"id": 10, "name": "讨伐"}],
        "dungeon_material_tag": [{"id": 1, "name": "基础", "unlock": "2004#2"}],
        "dungeon_material_type": [{"id": 101, "tagId": 1, "unlock": "13044#3#1"}],
        "dungeon_material_diff": [{"diff": 1, "name": "一"}],
        "dungeon_material": [{"id": 10101, "name": "数钱", "type": 101, "diff": 1, "dungeonId": 700, "unlock": "2004#1", "level": 15}],
        "dungeon_weekly": [{"id": 101, "name": "大蛇", "difficulty": 1, "dungeonId": 701, "taskUnlock": "2004#10", "recommendedlevel": "20"}],
        "dungeon_entrust": [{"id": 3, "subName": "1-3", "name": "过桥", "dungeonId": 702, "taskUnlock": "13044#2#1", "level": 10}],
        "stamina_chest_drop": [chest("1|702", "10#3#30", 2, "3#21#1", 2), chest("4|700", "10#3#30", 1, "10#2#1000|33#500#-1#1"),
                               chest("4|701", "10#3#40|10#104#1", 2, "3#21#1", 2)],
        "drop": [drop(1, 1, 100, 10, 2, 1000), drop(1, 2, 100, 10, 1, 5), drop(1, 3, 1, 33, 500, 1), drop(1, 3, 1, 0, 0, 0),
                 drop(2, 1, 100, 3, 21, 1), drop(3, 1, 100, 3, 41, 2, 4), drop(3, 2, 100, 3, 11, 1)],
        "shop": [{"shopId": 1, "shopName": "讨伐", "goodsList": "91|92|93|94", "timelimit": 0, "endTime": ""},
                 {"shopId": 2, "shopName": "活动", "goodsList": "91", "timelimit": 7, "endTime": ""}],
        "shop_group": [{"shopGroupName": "别的商店", "shopList": "9", "isMall": 0}],
        "shop_slot": [{"slotId": i, "slotParam": i} for i in (91, 92, 93, 94)],
        "goods": [{"goodsId": g, "item": i, "costId": c, "goodsNum": n, "refreshType": r, "commonCondition": u} for g, i, c, n, r, u in (
            (91, "3#31#1", "10#413#25", 24, 3, "2004#25"), (92, "3#31#1", "10#1#5", 1, 1, ""),
            (93, "3#999#1", "10#413#5", 1, 1, ""), (94, "3#22#2", "10#2#900", -1, 1, ""))],
        "player_level": [{"id": 1, "stamina": 300}],
        "world_difficulty_drop": [{"drop": 3}],
    }


class WholeFile(unittest.TestCase):
    def build(self, **change):
        raw = {**tables(), **change}
        return B.build(lambda name: raw.get(name, []), "42")

    def test_sections(self):
        got = self.build()
        self.assertEqual((got["meta"]["schema"], got["meta"]["version"], got["skills"]), (1, "42", ["平砍", "小招", "大招", "换人招"]))
        self.assertEqual(got["levels"]["hero"], {"exp": [10, 20, 30], "player": [1, 1, 20], "gold": 2000})
        self.assertEqual(got["levels"]["soul3"], {"exp": [1, 2], "player": [], "gold": 3000})
        rank = got["heroes"]["1"]["ranks"][0]
        self.assertEqual((rank["level"], rank["cost"]), (1, {"10:2": 400}))
        self.assertEqual(rank["runes"], [{"item": "3:21", "cost": {"10:2": 100, "10:71": 5}, "skill": [[1, 1]]},
                                         {"item": "3:22", "cost": {"10:2": 200}, "skill": []}])
        self.assertEqual(got["gears"]["77"]["levels"], [{"3:31": 2, "10:2": 5}])
        self.assertEqual(got["gears"]["77"]["stars"], [{"same": 1, "cost": {"10:2": 50}}])
        self.assertEqual(got["source_lines"]["1000"], [{"stage": 1, "node": 1, "level": 0, "cost": {"3:51": 4}, "echo": 1}])
        self.assertEqual(got["kibos"]["9"], {"name": "小鸟", "next": None, "line": "1000", "echo": "3:52", "factors": ["82", "81"], "attrs": ["攻"]})
        self.assertEqual(got["potential"], {"fruit": {"攻": "3:53"}, "need": 100, "gives": 100, "max": 2})
        self.assertEqual(got["factors"]["81"], {"name": "勇气·一", "text": "力气加一。", "fruit": "3:54"})
        self.assertEqual(got["recipes"], [{"make": "3:22", "count": 1, "use": {"3:21": 5}, "story": 3}])
        self.assertEqual(got["items"]["3:11"], {"name": "小书", "exp": ["hero", 100]})
        self.assertEqual(got["items"]["10:71"], {"name": "火尘", "where": ["家园采集设施"], "hold": 600})
        self.assertEqual(got["items"]["3:41"], {"name": "小果", "exp": ["kibo", 100], "where": ["野外击败奇波"]})
        self.assertEqual(got["items"]["10:413"]["where"], ["打碎瓶子"])
        self.assertEqual(got["items"]["15:77"], {"name": "铁剑", "other": ["手工制作（要另外的材料，没算进来）"]})     # 有副本出，不算白拿的
        self.assertEqual(got["items"]["15:78"], {"name": "木剑", "where": ["随身小手工"]})
        self.assertEqual(got["items"]["10:2"], {"name": "铜板"})       # 主要靠副本，不能当成「随手就能收集」
        self.assertEqual(got["stamina"], {"item": "10:3", "seconds": 360, "cap": [300], "hard_cap": 1000})

    def test_same_names_are_told_apart(self):
        """同名的果实有好几档、同名的奇波有特别款：加个括号，不然玩家填名字时分不清，结果里也会混在一起。"""
        got = self.build()
        self.assertEqual([got["items"][key]["name"] for key in ("3:54", "3:55")], ["勇气果（一）", "勇气果（二）"])
        self.assertEqual([got["kibos"][key]["name"] for key in ("9", "10")], ["小鸟", "小鸟（图鉴编号带 A）"])
        self.assertEqual([got["items"][key]["name"] for key in ("3:52", "3:56")], ["小鸟的回声", "小鸟的回声（图鉴编号带 A）"])
        self.assertEqual(got["factors"]["82"]["fruit"], "3:55")

    def test_stages(self):
        first, story, second = self.build()["stages"]
        self.assertEqual((story["id"], story["name"], story["label"], story["story"]), ("story:3", "主线 1-3 过桥", "1-3", 2))
        self.assertEqual({k: first[k] for k in ("id", "name", "stamina", "tickets", "player", "story", "recommend")},
                         {"id": "material:10101", "name": "基础·数钱 一", "stamina": 30, "tickets": {}, "player": 2, "story": 3, "recommend": 15})
        self.assertEqual(first["drops"], {"10:2": [1000, 1000, 1000, 0], "15:77": [.5, 0, 1, .25]})
        self.assertEqual((second["name"], second["stamina"], second["tickets"], second["free_first"]), ("每周·大蛇 难度1", 40, {"10:104": 1}, True))
        self.assertEqual(self.build()["tickets"], {"10:104": {"per_week": 3, "cap": 3, "most": 3}})

    def test_nothing_paid_gets_in(self):
        got = self.build()
        text = json.dumps(got, ensure_ascii=False)
        for word in ("钻石", "花钱", "商城", "活动"):
            self.assertNotIn(word, text)
        self.assertEqual([(row["shop"], row["make"], row["stock"], row["per"], row["player"]) for row in got["shops"]],
                         [("讨伐商店", "3:31", 24, "month", 25), ("讨伐商店", "3:22", None, "once", 0)])
        self.assertEqual(got["boxes"], [{"use": "3:61", "choices": {"3:21": 1, "3:22": 1}}])
        self.assertNotIn("where", got["items"]["3:54"])
        self.assertNotIn("where", got["items"]["3:61"])

    def test_refuses_when_display_disagrees(self):
        raw = tables()["stamina_chest_drop"]
        raw[1] = {**raw[1], "rewardDisplay": "10#2#1200"}
        with self.assertRaises(B.Mismatch) as caught:
            self.build(stamina_chest_drop=raw)
        self.assertIn("数钱", str(caught.exception))

    def test_never_overwrites_quietly(self):
        out = Path(tempfile.mkdtemp()) / "42" / "growth.json"
        try:
            B.write(self.build(), out)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["meta"]["version"], "42")
            with self.assertRaises(FileExistsError):
                B.write(self.build(), out)
            B.write(self.build(), out, force=True)
        finally:
            out.unlink()
            out.parent.rmdir()
            out.parent.parent.rmdir()


if __name__ == "__main__":
    unittest.main()
