"""查本机资料库（channel/knowledge）。样本库里的名字都是编的；最后一组用真库核对，没有数据包就跳过。"""
import ast
import json
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from src.kibo.channel import knowledge as K
from tests.test_build_knowledge import VERSION, builder, harvest, package

FIELDS = {"ok", "summary", "data", "next"}


class SampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        root = Path(cls.folder.name)
        builder.build(harvest(root / "harvest"), root / "data", log=lambda *_: None)
        cls.root = root / "data"

    def setUp(self):
        seen = patch.object(K.game_version, "outdated", return_value=None)
        seen.start()
        self.addCleanup(seen.stop)

    def ask(self, tool, *args, **kwargs):
        got = getattr(K, tool)(*args, root=self.root, **kwargs)
        self.assertEqual(FIELDS, set(got))
        self.assertLessEqual(len(got["summary"]), K.MORE if kwargs.get("more") else K.CARD)
        json.dumps(got, ensure_ascii=False)          # 要能原样交给模型
        for line in got["next"]:                     # 建议要写得能直接照着调
            ast.parse(line, mode="eval")
        return got


class LookupTests(SampleTests):
    def test_character_card_puts_the_moves_first(self):
        got = self.ask("lookup", "阿甲")
        self.assertTrue(got["ok"])
        lines = got["summary"].splitlines()
        self.assertEqual("阿甲｜角色｜火属性，快手，木棍", lines[0])
        self.assertIn("小招「火花四溅」（冷却 9 秒）", lines[1])
        self.assertIn("大招「大火球」（要 100 能量）", lines[1])
        self.assertIn("平打「三连敲」（松开按键才出手）", lines[1])
        self.assertEqual({"name": "圆圆兽", "why": "火花搭档"}, got["data"]["recommended_kibo"][0])

    def test_skill_text_is_filled_in_and_keys_are_readable(self):
        got = self.ask("lookup", "火花四溅")
        self.assertIn("扔出火花，造成100%伤害", got["summary"])
        self.assertIn("按【鼠标右键】能接着扔", got["summary"])
        self.assertIn("升到 3 级：火花 100%→200%、余波 40%→60%", got["summary"])
        self.assertNotIn("<", got["summary"])
        self.assertNotIn("levels", got["data"])
        self.assertEqual(3, len(self.ask("lookup", "火花四溅", more=True)["data"]["levels"]))

    def test_odds_are_suggested_only_when_the_table_has_them(self):
        self.assertIn('special_odds("团团兽")', self.ask("lookup", "团团兽")["next"])
        self.assertFalse(any("special_odds" in ask for ask in self.ask("lookup", "扁扁兽")["next"]))

    def test_skill_described_elsewhere_points_there(self):
        with tempfile.TemporaryDirectory() as folder:
            def child(files):
                files["combat/combat.json"]["skills"]["16"].update(parent=11, description_in_parent=True)
            builder.build(harvest(Path(folder) / "h", child), Path(folder) / "d", log=lambda *_: None)
            got = K.lookup("16", kind="技能", root=Path(folder) / "d")
        self.assertIn("说明写在「三连敲」里", got["summary"])
        self.assertEqual(['lookup("三连敲", kind="技能")'], got["next"])

    def test_owner_and_role_find_the_skill(self):
        for name in ("阿甲的小招", "阿甲 小招", "团团兽专属技"):
            self.assertEqual("技能", self.ask("lookup", name)["data"]["kind"], name)
        self.assertEqual("阿甲的被动", self.ask("lookup", "15", kind="技能")["data"]["name"])   # 内部名字不给人看

    def test_loose_names_still_match_and_say_so(self):
        for name in ("團團獸", "团 团·兽", "ダンダン"):
            got = self.ask("lookup", name)
            self.assertEqual("团团兽", got["data"]["name"], name)
            self.assertNotIn("按最像的", got["summary"])
        for name in ("团兽兽", "方方", "方方兽兽"):          # 错一个字、少一个字、多一个字
            got = self.ask("lookup", name)
            self.assertTrue(got["ok"], name)
            self.assertIn(f"没有叫「{name}」的，按最像的", got["summary"])

    def test_one_creature_with_several_roles_is_not_ambiguous(self):
        got = self.ask("lookup", "团团兽")
        self.assertEqual("奇波", got["data"]["kind"])
        self.assertIn("同名资料还有：敌人、坐骑", got["summary"])
        self.assertIn('lookup("团团兽", kind="敌人")', got["next"])
        enemy = self.ask("lookup", "团团兽", kind="怪物")
        self.assertEqual("敌人", enemy["data"]["kind"])
        self.assertEqual([302, 301], [v["code"] for v in enemy["data"]["variants"]])
        self.assertIn("地怕风", enemy["summary"])

    def test_really_different_things_return_choices(self):
        got = self.ask("lookup", "晶石")
        self.assertFalse(got["ok"])
        self.assertEqual("ambiguous", got["data"]["status"])
        self.assertEqual({"亮晶石", "暗晶石"}, {c["name"] for c in got["data"]["candidates"]})
        self.assertIn('lookup("亮晶石", kind="材料")', got["next"])

    def test_nothing_is_made_up(self):
        got = self.ask("lookup", "完全没有的东西")
        self.assertFalse(got["ok"])
        self.assertIn("本机没有「完全没有的东西」这份资料", got["summary"])
        self.assertEqual("not_found", got["data"]["status"])
        for empty in ("", "  ", "？？"):
            self.assertFalse(self.ask("lookup", empty)["ok"])
        self.assertIn("能查的有", self.ask("lookup", "阿甲", kind="星座")["summary"])

    def test_codes_match_exactly_or_not_at_all(self):
        self.assertEqual("圆圆兽", self.ask("lookup", "9002")["data"]["name"])
        self.assertEqual("试炼洞", self.ask("lookup", 502)["data"]["name"])
        self.assertFalse(self.ask("lookup", "900")["ok"])

    def test_kibo_card_has_the_line_and_the_places(self):
        got = self.ask("lookup", "圆圆兽", kind="奇波")
        self.assertIn("进化：团团兽 →（20 级） 圆圆兽", got["summary"])
        got = self.ask("lookup", "团团兽", more=True)
        self.assertIn("能打的群落：新芽山谷 3 群（风铃草原）", got["summary"])
        self.assertIn("专属技「滚来滚去」：滚过去撞一下，造成300%伤害。（冷却 18 秒，要 100 能量）", got["summary"])
        self.assertIn("官方推荐因子：勤快", got["summary"])
        self.assertIn("官方推荐属性：暴击率、攻击", got["summary"])
        self.assertIn("血量要先打到 30% 以下", self.ask("lookup", "方方兽")["summary"])

    def test_stage_boss_place_and_mount_cards(self):
        stage = self.ask("lookup", "试炼洞")
        self.assertIn("每天委托·基础材料，2 个难度，推荐 15–30 级", stage["summary"])
        self.assertIn("石头怪（首领，地属性）", stage["summary"])
        self.assertIn("每次 30 体力水，最高难度平均每次给：亮晶石 10", stage["summary"])
        boss = self.ask("lookup", "圆圆兽", kind="首领")
        self.assertIn("1 档 30、2 档 50", boss["summary"])
        self.assertNotIn("9 档", boss["summary"])                          # 这张图没有的档不列
        self.assertIn("血量打到 15% 以下才能星结", boss["summary"])
        self.assertIn("首次打赢给：亮晶石 9", boss["summary"])
        place = self.ask("lookup", "听雨亭")
        self.assertIn("新芽山谷·风铃草原，小地方", place["summary"])
        self.assertIn("群落 1 个，1 个能出特殊；奇波最多的：团团兽 4", place["summary"])
        self.assertIn("地面 8 米/秒", self.ask("lookup", "团团兽", kind="坐骑")["summary"])
        self.assertIn("圆蛋 75%", self.ask("lookup", "新芽山谷的蛋巢")["summary"])

    def test_place_and_its_node_belong_together(self):
        got = self.ask("lookup", "风铃")                      # 「风铃草原」和「风铃草原·大节点」是一处
        self.assertTrue(got["ok"])
        self.assertEqual("风铃草原", got["data"]["name"])
        self.assertIn("相关资料还有：风铃草原·大节点", got["summary"])
        self.assertTrue(self.ask("lookup", "风铃草原·大节点")["data"]["name"].endswith("大节点"))

    def test_story_form_follows_the_character(self):
        with tempfile.TemporaryDirectory() as folder:
            def twin(files):
                files["capture/capture.json"]["kibo_species"][3]["name"]["zh-CN"] = "阿甲"
            builder.build(harvest(Path(folder) / "h", twin), Path(folder) / "d", log=lambda *_: None)
            got = K.lookup("阿甲", root=Path(folder) / "d")
        self.assertEqual("角色", got["data"]["kind"])
        self.assertIn("同名资料还有：奇波", got["summary"])

    def test_group_code_from_kibo_spawns_can_be_looked_up(self):
        got = self.ask("lookup", "群落0")
        self.assertIn("群落0｜地点｜新芽山谷·风铃草原·听雨亭，风铃草原节点南 40 米", got["summary"])
        self.assertIn("能出特殊的约 4 只：团团兽 4", got["summary"])
        self.assertIn("每档难度的等级：1 档 5–9 级、2 档 30–44 级", got["summary"])
        self.assertIn('special_odds("群落0")', got["next"])
        self.assertIn("不出特殊的：团团兽 2（夜晚才有）", self.ask("lookup", "群落 1")["summary"])
        self.assertIn("平时不出现（剧情或任务才有）：团团兽 2", self.ask("lookup", "群落4")["summary"])
        self.assertIn("出不出特殊没核实：团团兽 2", self.ask("lookup", "站立0")["summary"])
        self.assertEqual("not_found", self.ask("lookup", "群落99")["data"]["status"])

    def test_wrong_kind_says_where_the_name_is(self):
        got = self.ask("lookup", "阿甲", kind="坐骑")
        self.assertFalse(got["ok"])
        self.assertIn("「阿甲」在别的类里有：角色", got["summary"])
        self.assertIn('lookup("阿甲", kind="角色")', got["next"])

    def test_two_kibo_with_one_name_keep_their_own_places(self):
        with tempfile.TemporaryDirectory() as folder:
            def twin(files):
                files["capture/capture.json"]["kibo_species"][3]["name"]["zh-CN"] = "团团兽"
            builder.build(harvest(Path(folder) / "h", twin), Path(folder) / "d", log=lambda *_: None)
            self.assertIn("能打的群落", K.lookup("9001", kind="奇波", root=Path(folder) / "d")["summary"])
            self.assertIn("野外没有它的刷新点", K.lookup("9004", root=Path(folder) / "d")["summary"])

    def test_foes_are_not_listed_as_kibo(self):
        got = self.ask("lookup", "碎石滩")
        self.assertEqual([], got["data"]["kibo"])
        self.assertIn("别的敌人：石头怪 1", got["summary"])


class EdgeTests(SampleTests):
    def test_several_threads_can_ask_at_once(self):
        """界面、后台任务、AI 通道会同时来查。"""
        asks = [("lookup", "团团兽"), ("kibo_spawns", "团团兽"), ("where_to_get", "亮晶石"), ("search", "兽")]
        want = {ask: self.ask(*ask) for ask in asks}
        wrong = []

        def worker(shift):
            for i in range(150):
                ask = asks[(i + shift) % len(asks)]
                try:
                    if getattr(K, ask[0])(ask[1], root=self.root) != want[ask]:
                        wrong.append(ask)
                except Exception as error:
                    wrong.append((ask, repr(error)))
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual([], wrong[:3])

    def test_long_or_quoted_names_do_not_break_the_card(self):
        for name in ("啊" * 900, "团团兽" + "啊" * 900, '团团兽"' * 90, "石头怪" + "x" * 900, '没有"这个', "群落" + "9" * 900):
            for tool in ("lookup", "search", "where_to_get", "kibo_spawns", "explain", "world_tier"):
                self.ask(tool, name)                 # 字数和建议的写法在 ask 里查
        self.ask("lookup", "团团兽", kind="车" * 900)
        self.ask("kibo_spawns", "团团兽", region="车" * 900)
        self.ask("world_tier", "xysg", site="车" * 900)

    def test_numbers_may_come_as_text(self):
        self.assertEqual(self.ask("world_tier", "xysg", 50), self.ask("world_tier", "xysg", "50"))
        self.assertEqual(self.ask("world_tier", "xysg"), self.ask("world_tier", "xysg", None))
        for wrong in ("很高", "nan"):
            self.assertEqual("bad_number", self.ask("world_tier", "xysg", wrong)["data"]["status"])
        self.assertEqual(1, len(self.ask("search", "兽", limit="1")["data"]["hits"]))
        self.assertEqual(self.ask("search", "兽"), self.ask("search", "兽", limit="很多"))
        self.assertEqual(self.ask("world_tier", "xysg", site="群落0"), self.ask("world_tier", "xysg", site=" 群落 0"))


class PackageTests(unittest.TestCase):
    def test_without_a_package_every_tool_says_so(self):
        with tempfile.TemporaryDirectory() as folder:
            for got in (K.lookup("阿甲", root=folder), K.search("火", root=folder), K.where_to_get("亮晶石", root=folder),
                        K.kibo_spawns("团团兽", root=folder), K.explain("反制", root=folder), K.world_tier("新芽山谷", root=folder)):
                self.assertFalse(got["ok"])
                self.assertIn("本机没有这份资料", got["summary"])
                self.assertEqual("no_data", got["data"]["status"])
        self.assertIsNone(K.base(Path(folder) / "没有这个目录"))

    def test_broken_or_unknown_format_counts_as_no_package(self):
        root = package(self)
        path = root / VERSION / K.FILE
        good = path.read_bytes()
        path.write_bytes(good[:len(good) // 3])
        self.assertIsNone(K.base(root))
        path.write_bytes(good)
        with patch.object(K, "SCHEMA", 99):
            self.assertIsNone(K.base(root))
        self.assertIsNotNone(K.base(root))

    def test_newest_version_wins(self):
        root = package(self)
        newer = root / "200"
        newer.mkdir()
        self.assertEqual(VERSION, K.base(root).version)          # 只有地形包、没有资料库的新目录跳过
        (newer / K.FILE).write_bytes((root / VERSION / K.FILE).read_bytes())
        K._open.cache_clear()
        with patch.object(K.Base, "__init__", lambda self, path: setattr(self, "version", Path(path).parent.name)):
            self.assertEqual("200", K.base(root).version)
        K._open.cache_clear()

    def test_rebuild_is_picked_up_while_the_old_one_is_in_use(self):
        root = package(self)
        self.assertTrue(K.lookup("阿甲", root=root)["ok"])

        def rename(files):
            files["combat/combat.json"]["characters"][0]["name"] = "阿丙"
        builder.build(harvest(root.parent / "second", rename), root, log=lambda *_: None)     # Windows 上文件被占着会替换失败
        self.assertTrue(K.lookup("阿丙", root=root)["ok"])

    def test_old_package_answers_with_a_warning(self):
        root = package(self)
        with patch.object(K.game_version, "outdated", return_value=456):
            for got in (K.lookup("阿甲", root=root), K.kibo_spawns("团团兽", root=root), K.where_to_get("亮晶石", root=root)):
                self.assertTrue(got["ok"])
                self.assertIn("游戏已是 456 版", got["summary"])
                self.assertLessEqual(len(got["summary"]), K.CARD)

    def test_kinds_left_out_of_the_build_are_named(self):
        root = package(self, lambda files: files.pop("gapfill/flight/mount/mounts.json"), allow_missing=True)
        got = K.lookup("云朵船", kind="坐骑", root=root)
        self.assertFalse(got["ok"])
        self.assertIn("建库时少了这些：坐骑", got["summary"])


class OtherToolTests(SampleTests):
    def test_search_returns_at_most_five_lines(self):
        got = self.ask("search", "团团")
        self.assertTrue(got["ok"])
        self.assertLessEqual(len(got["data"]["hits"]), 5)
        self.assertEqual(1 + len(got["data"]["hits"]), len(got["summary"].splitlines()))
        self.assertGreater(got["data"]["total"], 5)
        self.assertEqual("奇波", got["data"]["hits"][0]["kind"])            # 名字里有的排在正文里有的前面
        self.assertEqual(["阿甲"], [h["name"] for h in self.ask("search", "火 快手", kind="角色")["data"]["hits"]])
        self.assertFalse(self.ask("search", "没有的词")["ok"])
        self.assertEqual(2, len(self.ask("search", "团团", limit=2)["data"]["hits"]))

    def test_where_to_get_gives_cost_and_average(self):
        got = self.ask("where_to_get", "亮晶石")
        self.assertIn("1. 试炼洞（每天委托）第 Ⅱ 档，平均每次 10 个，每次 30 体力水", got["summary"])
        first = got["data"]["ways"][0]
        self.assertEqual([{"name": "体力水", "count": 30}], first["cost"])
        self.assertAlmostEqual(4.375, first["tiers"][0]["expect"])
        self.assertTrue(got["data"]["ways"][-1]["once"])
        self.assertIn("还有 2 个没名字的副本也给，表里查不到是哪里", self.ask("where_to_get", "亮晶石", more=True)["summary"])
        self.assertEqual(2, got["data"]["unnamed"])
        self.assertFalse(any("没名字" in w["name"] for w in got["data"]["ways"]))
        self.assertEqual(["试炼洞Ⅰ"], got["data"]["official"])
        dark = self.ask("where_to_get", "暗晶石")
        self.assertIn("送信（主要委托 1-1）给多少表里没写", dark["summary"])
        self.assertIn("打大世界的普通怪（大世界）1–30 级，平均每只 0.5 个", dark["summary"])
        self.assertFalse(self.ask("where_to_get", "团团兽")["ok"])

    def test_kibo_spawns_counts_heads_and_marks_specials(self):
        got = self.ask("kibo_spawns", "团团兽")
        self.assertIn("能打的群落 3 处（2 处能出特殊），站着不动的 1 处；另有 2 处平时不出现（剧情或任务才有）", got["summary"])
        first, *_, last = [s for s in got["data"]["sites"] if not s["hidden"]]
        self.assertEqual({"site": "群落0", "map": "新芽山谷", "area": "风铃草原", "place": "听雨亭", "count": 4., "can_be_special": True},
                         {k: first[k] for k in ("site", "map", "area", "place", "count", "can_be_special")})
        self.assertEqual({"1": [5, 9], "2": [30, 44]}, first["levels"])
        self.assertEqual("风铃草原·大节点", first["port"])                     # 藏起来的节点不算
        self.assertIsNone(last["can_be_special"])                          # 站着不动的没核实，不能写能也不能写不能
        night = next(s for s in got["data"]["sites"] if s["site"] == "群落1")
        self.assertEqual((False, "夜晚"), (night["can_be_special"], night["when"]))
        self.assertTrue(all(s["hidden"] for s in got["data"]["sites"][-1:]))   # 平时不出现的排最后

    def test_story_only_kibo_are_not_sent_to_farm(self):
        with tempfile.TemporaryDirectory() as folder:
            def story(files):
                for p in files["gapfill/world/world/spawn_points.json"]:
                    p["init_hidden"] = True
                files["gapfill/world/world/kibo_spawns_v2.json"].clear()
            builder.build(harvest(Path(folder) / "h", story), Path(folder) / "d", log=lambda *_: None)
            got = K.kibo_spawns("团团兽", root=Path(folder) / "d")
            self.assertIn("团团兽：平时在野外见不到，剧情或任务里有 4 处", got["summary"])
            self.assertFalse(any("world_tier" in ask for ask in got["next"]))
            self.assertIn("平时在野外见不到", K.lookup("团团兽", root=Path(folder) / "d")["summary"])

    def test_conditions_of_a_point_are_told(self):
        site = next(s for s in self.ask("kibo_spawns", "方方兽")["data"]["sites"] if s["site"] == "群落5")
        self.assertEqual("任务「开头」做到节点 3 以后、夜晚", site["when"])
        self.assertIn("任务「开头」做到节点 3 以后、夜晚才有", self.ask("lookup", "群落5")["summary"])

    def test_random_point_counts_only_the_batch_after_the_switch(self):
        got = self.ask("kibo_spawns", "方方兽")
        self.assertEqual(1., got["data"]["sites"][0]["count"])               # 两组各一半，都是它
        self.assertIn("完成任务「小考一」以后才有", got["summary"])
        early = next(s for s in self.ask("kibo_spawns", "团团兽")["data"]["sites"] if s["site"] == "群落2")
        self.assertEqual(1, early["phase"])

    def test_kibo_spawns_with_the_whole_line_or_one_map(self):
        got = self.ask("kibo_spawns", "圆圆兽")
        self.assertTrue(got["ok"])
        self.assertIn("没有圆圆兽的野外刷新点", got["summary"])
        self.assertIn('kibo_spawns("圆圆兽", family=true)', got["next"])
        self.assertEqual(6, self.ask("kibo_spawns", "圆圆兽", family=True)["data"]["total"])
        self.assertEqual(0, self.ask("kibo_spawns", "团团兽", region="fls")["data"]["total"])
        self.assertIn("能查的有", self.ask("kibo_spawns", "团团兽", region="月球")["summary"])

    def test_explain_accepts_everyday_words(self):
        for topic in ("反制", "弹反", "反制技"):
            got = self.ask("explain", topic)
            self.assertTrue(got["ok"], topic)
            self.assertIn("看见黄圈就准备", got["summary"])
            self.assertIn("按【鼠标右键】打断它", got["summary"])
        self.assertIn("火克风；风克地；地克火。克制时伤害 +25%", self.ask("explain", "相克")["summary"])
        self.assertIn("往前走。\n往后走。", self.ask("explain", "走路")["summary"])   # 「其一」「其二」合在一起
        self.assertIn("每秒掉一点血", self.ask("explain", "冒烟")["summary"])
        self.assertFalse(self.ask("explain", "占位")["ok"])                      # 说明和名字一样的没有用
        self.assertIn("攒着能加一点攻击", self.ask("explain", "火花印")["summary"])

    def test_choices_in_the_middle_of_a_word_do_not_hide_the_exact_one(self):
        self.assertEqual("反制技", self.ask("lookup", "反制技")["data"]["name"])


class TierTests(SampleTests):
    def test_tier_is_found_by_name_number_and_nickname(self):
        for name, kind in (("二之星", ""), ("第2档", ""), ("难度2", ""), ("2", "难度"), ("不容易", ""), ("星脉吵闹", ""), ("二之心", "")):
            got = self.ask("lookup", name, kind=kind)
            self.assertEqual(("难度", "二之星"), (got["data"].get("kind"), got["data"].get("name")), name)
        self.assertEqual("二之星", self.ask("search", "二之星")["data"]["hits"][0]["name"])

    def test_tier_card_has_both_maps(self):
        got = self.ask("lookup", "二之星", more=True)
        self.assertIn("大世界难度第 2 档，不容易，星脉吵闹", got["summary"])
        self.assertIn("新芽山谷：怪 25–60 级，潜能最高 SS，做完任务「小考一」（星识 25 级能接）", got["summary"])
        self.assertIn("弗利斯城邦：怪 40–70 级", got["summary"])
        self.assertIn("因子库 1001（3 种，新增 胆大）", got["summary"])
        self.assertIn("新芽山谷从第 2 档解锁起会多出：方方兽", got["summary"])
        first = self.ask("lookup", "一之星")
        self.assertIn("任务「开头」做到节点 3", first["summary"])
        self.assertEqual(["新芽山谷"], [m["map"] for m in first["data"]["maps"]])         # 弗利斯没有第 1 档

    def test_what_the_data_does_not_say_is_said(self):
        got = self.ask("explain", "换难度", more=True)
        self.assertEqual("大世界难度", got["data"]["name"])
        self.assertIn("表里的数是 1，没写单位，要实机看", got["summary"])
        self.assertIn("已经刷出来的奇波换档后还在不在，数据里没有，要实机看", got["summary"])
        self.assertIn("变身的时候不能换", got["summary"])

    def test_world_tier_answers_weakest_and_best_potential(self):
        got = self.ask("world_tier", "新芽山谷")
        self.assertEqual((1, 2, None), tuple(got["data"][k] for k in ("weakest", "best_potential", "fit")))
        self.assertEqual(2, self.ask("world_tier", "fls")["data"]["weakest"])
        self.assertEqual(1, self.ask("world_tier", "xysg", 59)["data"]["fit"])
        self.assertEqual(2, self.ask("world_tier", "xysg", 60)["data"]["fit"])
        low = self.ask("world_tier", "xysg", 10)
        self.assertIsNone(low["data"]["fit"])
        self.assertIn("没有哪一档的怪全在 10 级以内，最弱的一档也到 30 级", low["summary"])
        self.assertFalse(self.ask("world_tier", "月球")["ok"])
        self.assertEqual(1, self.ask("world_tier", "xysg", 30)["summary"].count("一之星"))      # 同一档不说两遍

    def test_world_tier_can_look_at_one_group(self):
        got = self.ask("world_tier", "xysg", 44, site="群落0")
        self.assertEqual(2, got["data"]["fit"])
        self.assertEqual([(5, 9), (30, 44)], [(t["low"], t["high"]) for t in got["data"]["tiers"]])
        self.assertEqual(1, self.ask("world_tier", "xysg", 43, site="0")["data"]["fit"])
        self.assertFalse(self.ask("world_tier", "xysg", 43, site="群落99")["ok"])


@unittest.skipUnless(K.base(), "本机没有资料库")
class RealPackageTests(unittest.TestCase):
    """只看规矩守没守住，不写任何游戏里的名字和数字。"""

    def test_every_entry_can_be_found_and_fits_the_card(self):
        db = K.base()
        for row in db.rows("SELECT kind, code, name FROM entry"):
            got = K.lookup(row["code"], kind=row["kind"])
            self.assertTrue(got["ok"], tuple(row))
            self.assertLessEqual(len(got["summary"]), K.CARD, tuple(row))
            self.assertNotRegex(got["summary"], r"<[a-z/]|\{\d+\}|None", tuple(row))

    def test_names_of_playable_things_are_enough(self):
        db = K.base()
        for row in db.rows("SELECT kind, name FROM entry WHERE kind IN ('角色', '奇波', '首领', '敌人', '坐骑', '关卡', '材料', '难度')"):
            got = K.lookup(row["name"], kind=row["kind"])
            self.assertTrue(got["ok"] or got["data"]["status"] == "ambiguous", tuple(row))

    def test_no_paid_words_in_anything_a_model_can_see(self):
        words = re.compile("|".join(re.escape(w) for w in builder.PAID_WORDS if w not in builder.HARMLESS))
        for row in K.base().rows("SELECT kind, name, brief, lines, data FROM entry"):
            self.assertIsNone(words.search(" ".join(row)), row["name"])

    def test_one_query_stays_under_fifty_milliseconds(self):
        names = [r["name"] for r in K.base().rows("SELECT name FROM entry WHERE kind IN ('奇波', '技能') ORDER BY id LIMIT 400")][::20]
        K.lookup(names[0])
        limit = float(os.environ.get("KNOWLEDGE_MS", 50))
        for tool, args in [(K.lookup, (n,)) for n in names] + [(K.lookup, (n[:-1] + "错",)) for n in names] + [(K.search, (n[:2],)) for n in names]:
            best = min(self.clock(tool, args) for _ in range(3))       # 电脑正忙时单次会被别的进程打断
            self.assertLess(best, limit, (tool.__name__, args))

    @staticmethod
    def clock(tool, args):
        started = time.perf_counter()
        tool(*args)
        return (time.perf_counter() - started) * 1000


if __name__ == "__main__":
    unittest.main()
