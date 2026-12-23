"""角色循环档案。小样本全是编的；和真实数据核对的测试在没有本机数据时跳过。"""
import gzip
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main, skipUnless

from src.kibo.battle import profile as pf

ASSET = "Assets/样例/SubSkill/ast_{}.asset"


def logic(cd=0, count=0, cost=0, trigger=0, hold=0, tag="NormalSkill"):
    return {"cool_down_ms": cd, "cool_down_count": count, "sp_cost": cost, "input_trigger_type": trigger,
            "hold_trigger_time_ms": hold, "tags_enum": [tag]}


def skill(name="", text=None, **kw):
    return {"name_zh": name, "logic": logic(**kw), "levels": [{"level": 1, "description_plain_filled": text}]}


def character(uid=900001, name="测试员甲", swap="entry", **slots):
    base = dict(attack=1, heavy_attack=2, skill=3, ultimate=4, dodge_forward=5, counter=6, limit_evade=7,
                extreme_counter=8, coop=9, command_kibo=10, **{swap: 11})
    base.update(slots)
    return {"id": uid, "name": name, "element": 1, "sub_element": 4, "profession": 3, "profession_name": "猛攻",
            "swap_skill_type": swap, "slots": [{"role": r, "skill": s} for r, s in base.items()]}


ATTACK = "【普攻】至多两段攻击，对敌方造成至多200%攻击力的火属性伤害。普攻第二段命中敌方时，获得1枚火印记。\n\n" \
         "【重击】造成65%攻击力的火属性伤害。\n拥有「余温」效果时，造成4次100%攻击力的火属性伤害。\n\n【闪击】造成35%攻击力的火属性伤害。"
SKILL = "【星鸣技】对敌方造成180%攻击力的火属性伤害与120%攻击力的木属性伤害，获得2枚火印记与1枚木印记。获得「余温」效果，持续15秒。\n" \
        "拥有2枚及以上水印记时更疼。\n\n【星结合击】造成45%攻击力的火属性伤害。"
ULTIMATE = "【星决技】造成900%攻击力的火属性伤害，可消耗至多3枚火印记或至多2枚木印记，每消耗1枚印记多打一下。"
SWAP = "【星携技】入场时触发。\n造成150%攻击力的火属性伤害。\n\n【极限反击】造成95%攻击力的火属性伤害。\n\n" \
       "【精准防御】挡住这一下并还手，造成70%攻击力的火属性伤害。"


def sources(**change):
    skills = {"1": skill("样例普攻", ATTACK, trigger=2, tag="NormalAttack"), "2": skill(trigger=1, hold=250, tag="WhackAttack"),
              "3": skill("样例星鸣", SKILL, cd=16000), "4": skill("样例星决", ULTIMATE, cost=100, tag="UltraSkill"),
              "5": skill(cd=1000, count=3, tag="Dodge"), "6": skill(trigger=1, hold=10), "7": skill(), "8": skill(), "9": skill(),
              "10": skill(), "11": skill("样例星携", SWAP, cd=24000)}
    hit = lambda t, uid=70: {"sub": 0, "t": [t, t + .1], "damage": [{"id": uid}]}
    safe = lambda end: {"sub": 0, "t": [0., end], "state": "InjectElement", "int": 700000, "track": "无敌"}
    tracks = {"1": {"duration_s": 2., "hits": [hit(.2)]}, "12": {"duration_s": 3., "hits": [hit(.1), hit(.3)]},
              "3": {"duration_s": 4., "hits": [hit(.5, 71), hit(.9, 71)], "other_states": [
                  safe(1.), {"sub": 0, "t": [0., 1.5], "state": "SwapCancel", "int": 0, "track": "合轴"}]},
              "4": {"duration_s": 6., "hits": [hit(2.)], "other_states": [safe(6.)]}, "11": {"duration_s": 4., "hits": [hit(.6)]}}
    every = {"counter", "dodge_forward", "ultimate", "skill", "heavy_attack", "attack"}
    opens = {(1, 0): [(0., every - {"attack"}), (.8, every)], (12, 0): [(0., every - {"attack"}), (1.1, every)],
             (3, 0): [(0., {"counter", "ultimate"}), (1.4, every)], (4, 0): [(3.5, every)], (11, 0): [(0., {"ultimate"}), (1.6, every)]}
    chain = {(1, 0): (.5, 12, 0)}
    row = dict(characters=[character()], skills=skills, tracks=tracks, opens=opens, chain=chain,
               hits={70: (.5, 2., .1), 71: (1., 4., .3)}, charge={2: 1.25}, versus={1: {4: .25, 6: -.25}})
    row.update(change)
    return pf.Sources(**row)


class BuildTests(TestCase):
    def setUp(self):
        self.p = pf.build(sources())[900001]

    def test_slots_come_from_tables(self):
        m = self.p.moves
        self.assertEqual((m["skill"].cooldown_s, m["skill"].charges, m["skill"].name), (16., 1, "样例星鸣"))
        self.assertEqual((m["dodge_forward"].cooldown_s, m["dodge_forward"].charges), (1., 3))
        self.assertEqual((m["ultimate"].cost, m["attack"].trigger, m["heavy_attack"].trigger, m["heavy_attack"].hold_s),
                         (100, "松开", "按住", .25))
        self.assertEqual((self.p.name, self.p.element, self.p.sub_element, self.p.profession, self.p.swap),
                         ("测试员甲", 1, 4, "猛攻", "entry"))

    def test_marks_and_power_are_read_from_the_right_paragraph(self):
        m = self.p.moves
        self.assertEqual((m["skill"].gains, m["skill"].spends, m["skill"].power), ({"火": 2, "木": 1}, {}, 300.))
        self.assertEqual((m["ultimate"].gains, m["ultimate"].spends, m["ultimate"].power), ({}, {"火": 3, "木": 2}, 900.))
        self.assertEqual((m["attack"].gains, m["attack"].power, m["heavy_attack"].power), ({"火": 1}, 200., 65.))
        self.assertEqual((m["entry"].power, m["extreme_counter"].power, m["counter"].power, m["coop"].power), (150., 95., 70., 45.))
        self.assertEqual(m["skill"].effect_s, 15.)

    def test_timing_comes_from_tracks(self):
        s, u = self.p.moves["skill"], self.p.moves["ultimate"]
        self.assertEqual((s.length_s, s.safe_s, s.swap_s, s.hits_s), (4., 1., 1.5, (.5, .9)))
        self.assertEqual((s.free("counter"), s.free("dodge_forward"), s.free("attack")), (0., 1.4, 1.4))
        self.assertEqual((u.free("counter"), u.safe_s), (3.5, 6.))
        self.assertEqual((s.energy, s.kibo_energy, round(s.stance, 3)), (2., 8., .6))

    def test_element_edge_and_full_charge(self):
        self.assertEqual(self.p.versus, {4: .25, 6: -.25})
        self.assertEqual(self.p.moves["heavy_attack"].full_s, 1.25)
        self.assertEqual(pf.build(sources(charge={}))[900001].moves["heavy_attack"].full_s, .25, "不用蓄力的按住够触发就行")

    def test_attack_is_the_whole_chain(self):
        a = self.p.moves["attack"]
        self.assertEqual(a.steps_s, (0., .5))
        self.assertEqual(a.hits_s, (.2, .6, .8))
        self.assertAlmostEqual(a.length_s, .5 + 1.1)
        self.assertEqual((a.free("counter"), a.free("dodge_forward")), (0., 0.))

    def test_state_given_by_the_skill_is_spent_by_a_heavy_attack(self):
        self.assertEqual(self.p.follow["skill"], ("heavy_attack", 400., 1.85), "蓄力 1.25 秒，再加收招")
        self.assertNotIn("ultimate", self.p.follow)

    def test_other_ways_of_writing_a_follow_up(self):
        row = sources()
        row.skills["3"]["levels"][0]["description_plain_filled"] = "【星鸣技】造成100%攻击力的伤害。\n放完这招再重击，派生重击第二型。"
        row.skills["1"]["levels"][0]["description_plain_filled"] = "【普攻】造成90%攻击力的伤害。\n\n【重击】造成50%攻击力的伤害。\n" \
            "重击第二型：由普攻派生。蓄力造成210%攻击力的伤害，可提前结束蓄力造成50%攻击力的伤害。"
        row.skills["11"]["levels"][0]["description_plain_filled"] = "【星携技】造成80%攻击力的伤害。\n再次按攻击键可派生追击，造成130%攻击力的伤害。"
        p = pf.build(row)[900001]
        self.assertEqual(p.follow, {"skill": ("heavy_attack", 210., 1.85), "entry": ("attack", 130., 1.)})
        row.opens[2, 0], row.opens[2, 3] = [(1., {"attack"})], [(3.1, {"attack"}), (3.4, {"attack", "skill"})]
        self.assertEqual(pf.build(row)[900001].follow["skill"][2], 3.1, "强化以后动作更长，按最慢的那套算")

    def test_damage_that_needs_a_state_first_is_not_counted(self):
        row = sources()
        row.skills["3"]["levels"][0]["description_plain_filled"] = "【星鸣技】全队攻击力提高7%，持续21秒。\n在「连击」效果期间施放，造成250%攻击力的伤害。"
        p = pf.build(row)[900001]
        self.assertEqual((p.moves["skill"].power, p.moves["skill"].effect_s), (0., 21.))
        row.skills["3"]["levels"][0]["description_plain_filled"] = "【星鸣技】若前方有敌人，造成80%攻击力的伤害。"
        self.assertEqual(pf.build(row)[900001].moves["skill"].power, 80., "打架时前方总有敌人，这种条件不算")

    def test_builder_before_spender(self):
        self.assertLess(self.p.order.index("skill"), self.p.order.index("ultimate"))
        row = sources()
        row.skills["3"]["levels"][0]["description_plain_filled"] = "【星鸣技】造成100%攻击力的伤害，可消耗1枚火印记。"
        row.skills["4"]["levels"][0]["description_plain_filled"] = "【星决技】造成100%攻击力的伤害，获得3枚火印记。"
        p = pf.build(row)[900001]
        self.assertLess(p.order.index("ultimate"), p.order.index("skill"))
        self.assertEqual(p.order[0], "coop")

    def test_every_value_says_where_it_came_from(self):
        rows = {(slot, field): source for slot, field, _, source in pf.explain(self.p)}
        self.assertEqual(rows["skill", "cooldown_s"], pf.TABLE)
        self.assertEqual(rows["skill", "safe_s"], pf.TRACK)
        self.assertEqual(rows["skill", "gains"], pf.TEXT)
        self.assertEqual(rows["", "order"], pf.GUESS)
        self.assertEqual(rows["", "follow"], pf.TEXT)
        self.assertTrue(set(rows.values()) <= {pf.TABLE, pf.TRACK, pf.TEXT, pf.GUESS})

    def test_without_tracks_timing_is_marked_as_a_guess(self):
        p = pf.build(sources(tracks={}, opens={}, chain={}, hits={}))[900001]
        rows = {(slot, field): source for slot, field, _, source in pf.explain(p)}
        self.assertEqual(rows["skill", "length_s"], pf.GUESS)
        self.assertEqual(rows["skill", "cooldown_s"], pf.TABLE)
        self.assertGreater(p.moves["skill"].length_s, 0)
        self.assertGreater(p.moves["attack"].length_s, 0)
        self.assertEqual(p.moves["skill"].safe_s, 0., "没有时间轴就不能说它有无敌")

    def test_unset_hit_records_are_not_taken_as_real_numbers(self):
        """回能是 0、削架势正好 1 的条目是没填的默认值：有别的命中就按别的补，一个都没有就估，并标成推断。"""
        row = sources()
        row.hits[70] = (0., 0., 1.)
        p = pf.build(row)[900001]
        rows = {(slot, field): source for slot, field, _, source in pf.explain(p)}
        self.assertEqual(rows["attack", "energy"], pf.GUESS)
        self.assertGreater(p.moves["attack"].energy, 0)
        self.assertLess(p.moves["attack"].stance, 1.)
        self.assertEqual((rows["skill", "energy"], p.moves["skill"].energy), (pf.TRACK, 2.))
        row = sources()
        row.tracks["3"]["hits"].append({"sub": 0, "t": [1., 1.1], "damage": [{"id": 72}]})
        row.hits[72] = (0., 0., 1.4)
        self.assertAlmostEqual(pf.build(row)[900001].moves["skill"].energy, 3., places=3)

    def test_skill_without_recorded_hits_still_has_an_estimate(self):
        row = sources()
        row.tracks["3"]["hits"] = []
        p = pf.build(row)[900001]
        self.assertGreater(p.moves["skill"].energy, 0)
        self.assertEqual({(s, f): src for s, f, _, src in pf.explain(p)}["skill", "energy"], pf.GUESS)
        self.assertEqual(p.moves["ultimate"].energy, 0., "星决技不给自己回能")

    def test_window_the_data_forgot_uses_the_last_known_one(self):
        row = sources()
        row.opens[3, 0] = [(0., {"counter"}), (.9, {"heavy_attack", "skill", "dodge_forward"})]
        self.assertEqual(pf.build(row)[900001].moves["skill"].free("attack"), .9)

    def test_missing_slot_or_text_is_not_an_error(self):
        row = sources()
        row.characters[0]["slots"] = [s for s in row.characters[0]["slots"] if s["role"] not in ("coop", "limit_evade")]
        row.skills["3"]["levels"] = []
        del row.skills["4"]
        p = pf.build(row)[900001]
        self.assertNotIn("coop", p.moves)
        self.assertEqual((p.moves["skill"].gains, p.moves["skill"].cooldown_s), ({}, 16.))
        self.assertNotIn("ultimate", p.moves)
        self.assertNotIn("ultimate", p.order)

    def test_save_load_and_owner_edit(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "档案.json"
            pf.save({self.p.id: self.p}, path)
            self.assertEqual(pf.load(path), {self.p.id: self.p})
            edited = pf.edit(self.p, {"order": ["ultimate", "skill"], "moves": {"skill": {"cooldown_s": 12}}})
            self.assertEqual((edited.order, edited.moves["skill"].cooldown_s), (("ultimate", "skill"), 12.))
            self.assertEqual(self.p.moves["skill"].cooldown_s, 16., "原来那份不能跟着变")
            rows = {(slot, field): source for slot, field, _, source in pf.explain(edited)}
            self.assertEqual((rows["skill", "cooldown_s"], rows["", "order"]), (pf.OWNER, pf.OWNER))
            pf.save({edited.id: edited}, path)
            self.assertEqual(pf.load(path)[edited.id], edited)
        self.assertEqual(pf.edit(self.p, {"moves": {"ultimate": {"cost": 99.5}}}).moves["ultimate"].cost, 99.5, "表里是整数也不能把小数截掉")
        self.assertEqual(pf.edit(self.p, {"moves": {"skill": {"charges": 2.0}}}).moves["skill"].charges, 2)
        for bad in ({"order": ["飞天"]}, {"moves": {"skill": {"cooldown_s": -1}}}, {"moves": {"没有": {}}}, {"moves": {"skill": {"没有": 1}}},
                    {"没有": 1}, {"moves": {"skill": {"charges": 1.5}}}):
            with self.subTest(bad), self.assertRaises(ValueError):
                pf.edit(self.p, bad)

    def test_unknown_hero_still_has_a_usable_profile(self):
        p = pf.basic()
        self.assertEqual({"attack", "skill", "ultimate", "counter", "dodge_forward"} - set(p.moves), set())
        self.assertTrue(all(source == pf.GUESS for *_, source in pf.explain(p)))


class ReadTests(TestCase):
    def test_reads_the_files_the_extraction_left(self):
        row = sources()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            def put(name, data):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                rows = data if name.endswith("gz") else [data]
                with (gzip.open if name.endswith("gz") else open)(path, "wt", encoding="utf-8") as file:
                    file.write("\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
            put("combat/combat.json", {"characters": row.characters, "skills": row.skills,
                                       "elements": [{"id": 1, "restraint_permyriad": {"0": 0, "4": 2500, "6": -2500}}]})
            put("gapfill/battle/out/skill_summary_all.json", {"skills": row.tracks})
            objects = "gapfill/tables/azurconfig/objects/"
            put(objects + "ConfigSkillControlConfig.jsonl.gz", [
                {"_path": "Assets/x/skill_control_1.asset", "skillControlData": {"skillPlayers": [{"skillTrackDatas": [ASSET.format(1) + "#5"]}]}},
                {"_path": "Assets/x/skill_control_99.asset", "skillControlData": {"skillPlayers": [{"skillTrackDatas": [ASSET.format(99) + "#5"]}]}}])
            link = lambda bridge, **more: {"_path": ASSET.format(1), "bridge": bridge, "type": "Wait", "interruptBehavior": "None", **more}
            put(objects + "ConfigEventBridgeBehaviorData.jsonl.gz", [
                link("InterruptSkill", allowDodge=True, allowSkill3=True), link("InterruptSkill", startFrame=48, allowAttack=True),
                link("ContinuousAttack", startFrame=30, skillId=12), link("Charging", skillId=1), link("Charging", startFrame=75, skillId=1),
                {"_path": ASSET.format(99), "bridge": "InterruptSkill", "allowDodge": True}])
            put(objects + "ConfigTDamageElementParams.jsonl.gz", [
                {"elementConfigId": 70, "recoverSP": 5000, "petRecoverSP": 20000, "weakBreakDamageRate": 1000}])
            got = pf.read_sources(root)
        self.assertEqual(got.opens, {(1, 0): [(0., {"dodge_forward", "ultimate"}), (.8, {"attack"})]})
        self.assertEqual(got.chain, {(1, 0): (.5, 12, 0)})
        self.assertEqual(got.hits, {70: (.5, 2., .1)})
        self.assertEqual((got.versus, got.charge), ({1: {4: .25, 6: -.25}}, {1: 1.25}))
        self.assertEqual(got.tracks["3"]["duration_s"], 4.)

    def test_warning_leads(self):
        self.assertEqual(pf.leads([("红", .98), ("红", 1.), ("红", 1.7), ("黄", .7), ("黄", .1)]), {"红": (.99, 1.7), "黄": (.7,)})
        self.assertEqual(pf.leads([("黄", .1)]), {}, "来不及反应的不算")
        fx = lambda t, name, sub=0: {"sub": sub, "t": [t, t + 1.], "fx": name}
        hit = lambda t, sub=0: {"sub": sub, "t": [t, t + .1]}
        with TemporaryDirectory() as tmp:
            self.assertEqual(pf.read_leads(tmp), {})
            path = Path(tmp) / "gapfill/battle/out/battle_timeline.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"enemies": [{"enemy_id": 5, "skills": [{"skill_id": 1}, {"skill_id": 2}]}], "skills": {"1": {
                "warnings": [fx(.5, "pre_boss_attackhint_1"), fx(2., "pre_warning_line", 1), fx(3., "别的特效")],
                "hits": [hit(.2), hit(1.4), hit(2.2, 0), hit(3.1, 1)]}}}), encoding="utf-8")
            self.assertEqual(pf.read_leads(tmp), {5: {"黄": (.9,), "地面": (1.1,)}})

    def test_no_data_means_none(self):
        with TemporaryDirectory() as tmp:
            self.assertIsNone(pf.read_sources(tmp))
            (Path(tmp) / "combat").mkdir()
            (Path(tmp) / "combat/combat.json").write_text("{坏的", encoding="utf-8")
            self.assertIsNone(pf.read_sources(tmp))


@skipUnless((pf.HARVEST / "combat/combat.json").is_file(), "这台电脑没有解包出来的战斗数据")
class RealDataTests(TestCase):
    """不经过 profile.py 的读法，直接翻原始表逐项比。"""
    @classmethod
    def setUpClass(cls):
        cls.raw = json.loads((pf.HARVEST / "combat/combat.json").read_text(encoding="utf-8"))
        cls.built = pf.build(pf.read_sources(pf.HARVEST))

    def test_everyone_has_a_complete_profile(self):
        self.assertEqual(set(self.built), {c["id"] for c in self.raw["characters"]})
        for p in self.built.values():
            with self.subTest(p.name):
                self.assertEqual({"attack", "heavy_attack", "skill", "ultimate", "counter", "dodge_forward", p.swap} - set(p.moves), set())
                for slot in ("attack", "skill", "ultimate"):
                    m = p.moves[slot]
                    self.assertGreater(m.power, 0 if slot != "skill" else -1, slot)     # 有的星鸣技只给增益
                    self.assertGreater(m.length_s, 0, slot)
                self.assertEqual({s for s in p.order} - set(p.moves), set())

    def test_table_fields_match_the_raw_tables(self):
        for c in self.raw["characters"]:
            for role, row in c["combat_profile"].items():
                move = self.built[c["id"]].moves.get(role)
                if move is None:
                    continue
                with self.subTest(c["name"], role=role):
                    self.assertEqual(move.cooldown_s, row["cd_ms"] / 1000)
                    self.assertEqual(move.charges, row["charges"] or 1)
                    self.assertEqual(move.cost, row["sp_cost"])
                    self.assertEqual(move.hold_s, row["hold_ms"] / 1000)

    def test_marks_match_what_the_text_says(self):
        for c in self.raw["characters"]:
            p = self.built[c["id"]]
            for role in ("skill", "ultimate"):
                text = self.raw["skills"][str(p.moves[role].skill_id)]["levels"][0]["description_plain_filled"]
                part = text.split("【星结合击】")[0]
                named = set(re.findall(r"\d枚(.)印记", part))
                with self.subTest(p.name, role=role):
                    self.assertTrue(set(p.moves[role].gains) - {pf.SAME} | set(p.moves[role].spends) <= named)


if __name__ == "__main__":
    main()
