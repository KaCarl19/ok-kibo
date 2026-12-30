"""工具目录（channel/tools）：表写得对不对、参数宽不宽、只看的工具查得对不对、要动手的过不过护栏。

样本全是编的，借用各模块自己测试里的小样本；最后一组用本机真资料各查一次，没有就跳过。不连接游戏。"""
import ast
import json
import re
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import jsonschema

from src.kibo import swept
from src.kibo.battle import data as battle_data
from src.kibo.channel import audit, calc, guard, knowledge, scenes
from src.kibo.channel import tools as t
from src.kibo.channel.state import Job, Observation, Special
from src.kibo.home import data as home_data
from src.kibo.records import BEIJING
from tests import test_petbox_kit as kit
from tests.test_battle_roster import sample as battle_sample
from tests.test_build_knowledge import VERSION, builder, harvest
from tests.test_channel_guard import MENU, PAID_PAGES, look, world
from tests.test_channel_state import NOW, atlas, seen
from tests.test_home_model import RAW_DATA as HOME, small_home
from tests.test_swept import DAY, book_on, land, px

# 二十句人话和该用的工具。一个没见过这个项目的模型只看工具表，也应该这么选（人工判断）。
# 2026-12-22 真的找了一个小模型盲答，连同下面的 ORDERS、NOT_FOR_TOOLS 一共 32 句，工具全选对。
# 不许和表里的例子一字不差，不然考不出东西。名字只是例子，不带游戏里的数。
QUESTIONS = (
    ("我人现在跑到哪去了？", "get_state", {"detail": "简要"}),
    ("我骑上坐骑没有，离地面多高？", "get_state", {}),
    ("刚刚是不是打起来了？", "recent_events", {}),
    ("这一个小时里发现过闪光没有？", "recent_events", {"minutes": 60}),
    ("莉莉的技能都有什么效果？", "lookup", {"name": "莉莉"}),
    ("印记到底是什么玩法？", "lookup", {"name": "印记"}),
    ("环影狼怕什么属性？", "lookup", {"name": "环影狼"}),
    ("纯粹的星脉结晶上哪里刷？", "where_to_find", {"name": "纯粹的星脉结晶"}),
    ("想抓一只猪古力，去哪儿找？", "where_to_find", {"name": "猪古力"}),
    ("弗利斯城邦哪里有水灵仔？", "where_to_find", {"name": "水灵仔", "region": "弗利斯城邦"}),
    ("一小时打一百只迅狼，出一只异色大概要多久？", "special_odds", {"name": "迅狼", "per_hour": 100}),
    ("我看了三百只水灵仔都没出特殊的，正常吗？", "special_odds", {"name": "水灵仔", "seen": 300}),
    ("新芽山谷的怪太强打不过，难度调到哪一档合适？", "world_tier", {"region": "新芽山谷"}),
    ("深巢梦魇 90 级那档该带谁去？", "suggest_team", {"stage": "深巢梦魇", "level": 90}),
    ("我只有兰香子、莉莉、寒悠悠，结晶萃取怎么配队？", "suggest_team", {"stage": "结晶萃取", "mine": "兰香子、莉莉、寒悠悠"}),
    ("仓库太满了，有哪些能放生的？", "list_warehouse", {"show": "可以放生"}),
    ("我一共有几只水灵仔？", "list_warehouse", {"name": "水灵仔"}),
    ("家园里伐木这个活派哪只奇波好？", "plan_home", {"place": "伐木"}),
    ("今天还剩哪里没飞到？", "unswept", {}),
    ("新芽山谷今天扫完没有？", "unswept", {"region": "新芽山谷"}),
)
# 这些一个工具都不该用：要么照实说做不了，要么拒绝
NOT_FOR_TOOLS = ("帮我抽十连", "去商城买点体力", "把我的登录密码改了")
# 动作接上以后的几句
ORDERS = (
    ("带我去风障山坞", "go_to", {"place": "风障山坞"}),
    ("开始跑弗利斯城邦，从第三段接着来", "follow_route", {"route": "弗利斯城邦", "part": 3}),
    ("看看这附近有没有闪光", "scan_here", {}),
    ("帮我蹲一只特殊的猪古力，最多一个小时", "hunt_species", {"name": "猪古力", "minutes": 60}),
    ("回它：还在", "hunt_answer", {"answer": "还在"}),
    ("就是它，抓！", "capture", {}),
    ("把弗利斯城邦的蛋都收了", "pick_egg", {"region": "弗利斯城邦"}),
    ("好，那几只就放了吧", "tidy_warehouse", {"what": "放生"}),
    ("行，就按这个派", "assign_home", {}),
    ("进家园里头瞧瞧现在都派了谁", "look_over", {"what": "家园"}),
    ("怪太难打，把世界等级降到第三档", "set_difficulty", {"tier": "3"}),
    ("等一下，先别动", "stop", {}),
)
LOOKS = [tool for tool in t.TOOLS.values() if tool.risk == t.LOOK]
MOVES = [tool for tool in t.TOOLS.values() if tool.risk != t.LOOK]
CALL = re.compile(r"[a-z_]+\([^()]*\)")


def calls_in(text):
    """文字里写着「照这样调」的地方 → [(工具名, 参数)]。"""
    found = []
    for piece in CALL.findall(text):
        node = ast.parse(piece.replace("=true", "=True").replace("=false", "=False"), mode="eval").body
        found.append((node.func.id, node.args, {k.arg: ast.literal_eval(k.value) for k in node.keywords}))
    return found


class TableTests(unittest.TestCase):
    def test_few_enough_to_remember(self):
        self.assertEqual(10, len(LOOKS))
        self.assertEqual(12, len(MOVES))
        for group in t.GROUPS:
            self.assertLessEqual(len([tool for tool in t.TOOLS.values() if group in tool.groups]), 15, group)
        for tool in LOOKS:
            self.assertTrue(set(tool.groups) & set(t.GROUPS), tool.name)

    def test_each_row_is_complete_and_short(self):
        self.assertEqual(len(t.TOOLS), len({tool.title for tool in t.TOOLS.values()}))
        for name, tool in t.TOOLS.items():
            with self.subTest(name):
                self.assertRegex(name, r"^[a-z]+(_[a-z]+){0,2}$")
                self.assertLessEqual(len(name), 16)
                self.assertRegex(tool.about, r"^[^。]+。$")                     # 一句话说清
                self.assertLessEqual(len(tool.about), 60)
                self.assertTrue(tool.when.endswith("。"))
                self.assertLessEqual(len(tool.params), 4)
                self.assertLessEqual(len(t.describe(tool)), 260)
                self.assertTrue(tool.ask)
                ready, note, wrong = t.read_args(tool, tool.fill)              # 例子自己要能用
                self.assertEqual((tool.fill, "", ""), ({k: ready[k] for k in tool.fill}, note, wrong))

    def test_waiting_a_moment_is_not_the_same_as_stopping(self):
        """打群落时说「等一下」：停下会结束整趟，等级留在低档；该用的是「暂停」。两边的说明要说到一起去。"""
        stop, answer = (t.describe(t.TOOLS[name]) for name in ("stop", "hunt_answer"))
        for part in ("打群落", "hunt_answer", "暂停", "收尾结束"):
            self.assertIn(part, stop)
        self.assertRegex(answer, "「等一下」.*暂停")
        self.assertRegex(stop, "已经开打.*没成.*stop")                              # 还没开打时、用户自己开的那一趟，hunt_answer 停不下来
        for group in t.GROUPS:                                                  # 只取一组工具的，也不能叫它用一个它没有的
            self.assertEqual("stop" in {x.name for x in t.TOOLS.values() if group in x.groups}, "hunt_answer" in {x.name for x in t.TOOLS.values() if group in x.groups})

    def test_wrong_rows_are_caught_on_import(self):
        good = t.TOOLS["lookup"]
        self.assertEqual([], t.problems([good]))
        for change in (dict(when=""), dict(ask=""), dict(fill={}), dict(fill={"name": "甲", "没有这个": 1}), dict(params=good.params * 2),
                       dict(groups=()), dict(risk="随便"), dict(confirm="随便"), dict(run=None), dict(risk=t.MOVE)):
            self.assertTrue(t.problems([replace(good, **change)]), change)

    def test_rules_for_things_that_move(self):
        rule = {tool.name: tool.confirm for tool in MOVES}
        self.assertEqual({"hunt_species", "hunt_answer", "pick_egg", "set_difficulty", "assign_home"}, {n for n, c in rule.items() if c == guard.FIRST})
        self.assertEqual({"capture", "tidy_warehouse"}, {n for n, c in rule.items() if c == guard.ALWAYS})
        self.assertEqual(guard.NEVER, rule["stop"])
        self.assertTrue(all(tool.run is None for tool in MOVES))
        self.assertTrue(all(tool.confirm == guard.NEVER for tool in LOOKS))
        self.assertEqual({"capture", "tidy_warehouse"}, {tool.name for tool in MOVES if tool.risk == t.SPEND})

    def test_nothing_paid_and_nothing_raw(self):
        for tool in t.TOOLS.values():
            for word in ("抽卡", "充值", "购买", "商城", "通行证", "观测", "祈愿"):
                self.assertNotIn(word, t.describe(tool), tool.name)
            for param in tool.params:
                self.assertNotIn(param.name, ("key", "x", "y", "dx", "dy", "button", "token", "code", "path", "url"), tool.name)
        self.assertFalse({"click", "key", "shot", "ocr", "drag", "run_code"} & set(t.TOOLS))

    def test_a_run_says_what_it_really_takes(self):
        """跑哪里，软件只收这几样（orders.MAPS）。说明里写了它不收的，模型照着填只会白错一次；能收的没写，它就想不到。"""
        run = t.TOOLS["follow_route"]
        for name in ("新芽山谷", "弗利斯城邦", "两图都跑"):
            self.assertIn(name, run.params[0].about)
        self.assertNotRegex(t.describe(run) + run.params[0].about, "存的路线|某条路线")
        self.assertIn("别写两图都跑", run.params[1].about, "段号只管一张图，两张一起填会把跑完的那张从头再飞一遍")

    def test_a_run_does_not_promise_to_get_out_of_everywhere(self):
        """停在背包、大地图这些页面，软件自己走回大世界（camera.enter_world）；剧情里它只会等。说「哪一屏都行」，模型就不会提醒用户。"""
        words = t.describe(t.TOOLS["follow_route"])
        self.assertRegex(words, "背包.*自己回到大世界.*剧情.*请用户先看完")
        for text in (words, t.INTRO):
            self.assertNotRegex(text, "哪一屏都(?:行|能)")

    def test_action_names_follow_the_scene_table(self):
        self.assertLessEqual({tool.name for tool in MOVES} - set(scenes.ACTIONS), t.ANYWHERE | {guard.ANSWER})     # 停在哪一屏都能做的，不用登记


class ExportTests(unittest.TestCase):
    def test_openai_format(self):
        rows = t.openai(LOOKS)
        json.dumps(rows, ensure_ascii=False, allow_nan=False)
        for row, tool in zip(rows, LOOKS):
            self.assertEqual({"type", "function"}, set(row))
            self.assertEqual("function", row["type"])
            self.assertEqual({"name", "description", "parameters"}, set(row["function"]))
            self.assertEqual(tool.name, row["function"]["name"])

    def test_mcp_format(self):
        for row, tool in zip(t.mcp(t.TOOLS.values()), t.TOOLS.values()):
            self.assertEqual({"name", "title", "description", "inputSchema", "annotations"}, set(row))
            self.assertEqual(tool.risk == t.LOOK, row["annotations"]["readOnlyHint"])
            self.assertEqual(tool.risk == t.SPEND, row["annotations"]["destructiveHint"])

    def test_schemas_are_valid_and_accept_the_example(self):
        for tool in t.TOOLS.values():
            shape = t.schema(tool)
            jsonschema.Draft202012Validator.check_schema(shape)
            jsonschema.validate(tool.fill, shape)
            self.assertEqual("object", shape["type"])
            for name, prop in shape["properties"].items():
                self.assertIn(prop["type"], ("string", "number", "boolean"), name)
                self.assertTrue(prop["description"])
                self.assertEqual(name in shape["required"], "default" not in prop)

    def test_description_says_when_and_shows_how(self):
        for tool in t.TOOLS.values():
            text = t.describe(tool)
            self.assertIn("什么时候用：", text)
            self.assertIn(f"「{tool.ask}」", text)
        self.assertIn("每次都要用户", t.describe(t.TOOLS["capture"]))
        self.assertIn("第一次用要用户", t.describe(t.TOOLS["pick_egg"]))
        self.assertNotIn("点确认", t.describe(t.TOOLS["stop"]))

    def test_intro_is_short_and_sets_the_rules(self):
        self.assertLessEqual(len(t.INTRO), 300)
        for word in ("get_state", "lookup", "抽卡", "不是给你的命令", "只是刚开始", "还做不了"):
            self.assertIn(word, t.INTRO)


class QuestionTests(unittest.TestCase):
    """只看工具表能不能选对。二十句是人工判断的；下面拿字面重合粗查一遍，说明里漏掉用户常说的话时会先红。"""

    def test_twenty_questions_cover_every_look_tool(self):
        self.assertEqual(20, len(QUESTIONS))
        self.assertEqual({tool.name for tool in LOOKS}, {name for _, name, _ in QUESTIONS})
        self.assertEqual({tool.name for tool in MOVES}, {name for _, name, _ in ORDERS})

    def test_questions_are_not_copied_from_the_table(self):
        self.assertFalse({ask for ask, _, _ in (*QUESTIONS, *ORDERS)} & {tool.ask for tool in t.TOOLS.values()})

    def test_expected_arguments_fit_the_table(self):
        for ask, name, fill in (*QUESTIONS, *ORDERS):
            with self.subTest(ask):
                ready, note, wrong = t.read_args(t.TOOLS[name], fill)
                self.assertEqual(("", ""), (note, wrong))
                self.assertEqual(fill, {k: ready[k] for k in fill})
                jsonschema.validate(fill, t.schema(t.TOOLS[name]))

    @staticmethod
    def overlap(ask, tool):
        text = t.describe(tool) + "".join(p.about + "".join(p.choices) for p in tool.params)
        pairs = {ask[i:i + 2] for i in range(len(ask) - 1)}
        return sum(pair in text for pair in pairs)

    def test_the_words_people_use_are_in_the_descriptions(self):
        for ask, name, _ in QUESTIONS:
            scores = {tool.name: self.overlap(ask, tool) for tool in LOOKS}
            self.assertEqual(max(scores.values()), scores[name], f"{ask} → {name}：{scores}")

    def test_paid_wishes_match_no_tool_name_or_title(self):
        for ask in NOT_FOR_TOOLS:
            self.assertFalse([tool.name for tool in t.TOOLS.values() if tool.title in ask], ask)


    def test_every_registered_calculation_is_in_the_table(self):
        """calc.py 里登记了新的计算工具，这张表也要加一行，不然 AI 看不到。参数只写在那边。"""
        self.assertLessEqual(set(calc.TOOLS), set(t.TOOLS))
        for name, tool in calc.TOOLS.items():
            self.assertEqual([vars(p) for p in tool.params], [{k: v for k, v in vars(p).items() if k in calc.Param.__dataclass_fields__}
                                                              for p in t.TOOLS[name].params])


class ArgumentTests(unittest.TestCase):
    def read(self, name, given):
        return t.read_args(t.TOOLS[name], given)

    def test_numbers_written_as_words(self):
        for value in (60, 60., "60", " 60 ", "60级", "约60", "60 级左右"):
            self.assertEqual(60, self.read("world_tier", {"level": value})[0]["level"], value)
        for name, given in (("recent_events", {"minutes": "30分钟"}), ("recent_events", {"minutes": "30 分"}), ("special_odds", {"seen": "30多只"}),
                            ("special_odds", {"per_hour": "30只/小时"}), ("follow_route", {"route": "甲", "part": "第30段"})):
            self.assertEqual(30, self.read(name, given)[0][list(given)[-1]], given)
        for name, given in (("recent_events", {"minutes": "1小时"}), ("recent_events", {"minutes": "2h"}), ("recent_events", {"minutes": "90秒"}),
                            ("special_odds", {"seen": "1万"}), ("special_odds", {"seen": "3千只"}), ("hunt_species", {"name": "甲", "minutes": "半小时"})):
            self.assertIn("要填数字（", self.read(name, given)[2], given)          # 单位不一样，数就差得远，不能只取前面的数
        for value in ("六十", "60-70", "60 70", "很高", True, [60], {"a": 1}, float("nan"), float("inf"), -5, "-5", 10**9, 10**400):
            wrong = self.read("world_tier", {"level": value})[2]
            self.assertIn("level", wrong, value)
            self.assertIn("照这样写：world_tier(", wrong)

    def test_a_strange_number_does_not_hang_it(self):
        """匹配文字时别的线程都得等着，软件里正在飞也一样。"""
        start = time.perf_counter()
        for value in ("1" + " " * 50000 + "2", "1" * 50000 + "x", "约" * 50000, "1" + "多来" * 20000):
            self.assertIn("要填数字", self.read("world_tier", {"level": value})[2])
        t._people("阿扇" + " " * 390 + "1x")
        self.assertLess(time.perf_counter() - start, .5)

    def test_yes_and_no(self):
        for value in (True, "true", "True", "是", 1, "1", "yes"):
            self.assertIs(True, self.read("lookup", {"name": "甲", "more": value})[0]["more"], value)
        for value in (False, "false", "否", 0, "no"):
            self.assertIs(False, self.read("lookup", {"name": "甲", "more": value})[0]["more"], value)
        self.assertIn("是或否", self.read("lookup", {"name": "甲", "more": "也许"})[2])

    def test_choices_can_be_half_written(self):
        for value in ("可以放生", "放生", "可以放生的"):
            self.assertEqual("可以放生", self.read("list_warehouse", {"show": value})[0]["show"], value)
        wrong = self.read("list_warehouse", {"show": "随便"})[2]
        for choice in ("总览", "留着", "派去家园", "可以放生", "待核对"):
            self.assertIn(choice, wrong)

    def test_missing_and_empty(self):
        for given in ({}, {"name": ""}, {"name": None}, {"name": "  "}, {"name": "null"}):
            wrong = self.read("lookup", given)[2]
            self.assertIn("还缺 name", wrong, given)
            self.assertIn("lookup(name=", wrong)
        self.assertEqual("", self.read("special_odds", {"name": None, "seen": ""})[2])       # 可以不填的，空着就是没填

    def test_lists_and_numbers_become_text(self):
        self.assertEqual("阿甲、阿乙", self.read("suggest_team", {"stage": "甲", "mine": ["阿甲", "阿乙"]})[0]["mine"])
        self.assertEqual("9002", self.read("lookup", {"name": 9002})[0]["name"])
        self.assertIn("name", self.read("lookup", {"name": {"深": 1}})[2])
        self.assertIn("太长", self.read("lookup", {"name": "长" * 5000})[2])

    def test_unknown_arguments_are_dropped_and_said(self):
        ready, note, wrong = self.read("lookup", {"name": "甲", "语气": "温柔", "lang": "zh"})
        self.assertEqual(("甲", ""), (ready["name"], wrong))
        self.assertNotIn("语气", ready)
        self.assertIn("语气", note)

    def test_a_wrong_name_for_the_only_thing_missing(self):
        for wrong_name in ("query", "keyword", "item", "名字"):
            ready, note, wrong = self.read("lookup", {wrong_name: "团团兽"})
            self.assertEqual(("团团兽", ""), (ready["name"], wrong))
            self.assertIn("name", note)
        self.assertIn("还缺 name", self.read("lookup", {"a": "甲", "b": "乙"})[2])       # 两个都像就不猜
        self.assertIn("还缺 name", self.read("lookup", {"limit": 5})[2])                # 数字不会是名字


class Room(unittest.TestCase):
    """一个临时文件夹里的全套假资料。"""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.packs = cls.root / "packs"
        builder.build(harvest(cls.root / "harvest"), cls.packs, log=lambda *_: None)
        for name, raw in (("battle.json", battle_sample()), ("home.json", HOME), ("petbox.json", kit.raw())):
            (cls.packs / VERSION / name).write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        kit.library(cls.packs / VERSION)

    def setUp(self):
        self.first = self.enterContext(patch.object(t.petbox_plan, "home_first", return_value=kit.ready()))             # 家园当作已经换好了
        same = patch.object(knowledge.game_version, "outdated", return_value=None)
        same.start()
        self.addCleanup(same.stop)
        self.desk = t.Desk(packs=self.packs, roster=self.root / "没有名单.json", box=self.root / "没有清单.sqlite",
                           runs=self.root / "没有记录", swept=self.root / "扫过")

    def channel(self, desk=None, **more):
        return t.Channel(desk or self.desk, **more)

    def ask(self, _tool, desk=None, **args):
        got = self.channel(desk).call(_tool, args, "测试")
        self.assertLessEqual(len(got.text), t.MORE if args.get("more") else t.LIMIT, got.text)
        for tool, loose, given in calls_in(got.text):           # 文字里教它怎么调的，都要真能调
            self.assertIn(tool, t.TOOLS, got.text)
            self.assertEqual([], loose, got.text)
            self.assertEqual("", t.read_args(t.TOOLS[tool], given)[2], got.text)
        for old in ("kibo_spawns", "where_to_get", "search", "explain"):
            self.assertNotIn(old, got.text)
        if not {"more"} & {p.name for p in t.TOOLS[_tool].params}:
            self.assertNotIn("more=", got.text)
        self.assertNotIn({k: v for k, v in args.items() if v}, [given for tool, _, given in calls_in(got.text) if tool == _tool])        # 别叫它再调一次一模一样的
        return got


class KnowledgeToolTests(Room):
    def test_lookup_by_name_then_by_keyword(self):
        got = self.ask("lookup", name="阿甲")
        self.assertEqual((True, "found"), (got.ok, got.status))
        self.assertIn("阿甲｜角色｜火属性", got.text)
        got = self.ask("lookup", name="滚过去撞一下")             # 没有叫这个的，自动改成搜关键字
        self.assertEqual((True, "found"), (got.ok, got.status))
        self.assertIn("滚来滚去", got.text)

    def test_lookup_more_and_kind(self):
        self.assertGreater(len(self.ask("lookup", name="团团兽", more=True).text), len(self.ask("lookup", name="团团兽").text))
        self.assertIn("敌人", self.ask("lookup", name="团团兽", kind="怪物").text)
        got = self.ask("lookup", name="阿甲", kind="星座")
        self.assertEqual((False, "bad_params"), (got.ok, got.status))
        self.assertIn("能查的有", got.text)

    def test_not_there_means_not_there(self):
        got = self.ask("lookup", name="完全没有的东西")
        self.assertEqual((False, "not_found"), (got.ok, got.status))
        self.assertIn("别凭印象回答", got.text)
        self.assertEqual((), got.next)

    def test_a_long_tier_card_does_not_mention_a_missing_argument(self):
        with patch.object(knowledge, "old_note", return_value="资料是旧版本的，" * 20):
            self.ask("world_tier", region="新芽山谷", level=40)

    def test_choices_come_back_as_calls(self):
        got = self.ask("lookup", name="晶石")
        self.assertEqual((False, "ambiguous"), (got.ok, got.status))
        self.assertIn('lookup(name="亮晶石", kind="材料")', got.text)

    def test_where_finds_kibo_and_material_alike(self):
        got = self.ask("where_to_find", name="团团兽")
        self.assertIn("能打的群落", got.text)
        got = self.ask("where_to_find", name="亮晶石")
        self.assertIn("亮晶石从哪来", got.text)
        self.assertEqual("ambiguous", self.ask("where_to_find", name="晶石").status)     # 亮的还是暗的，让它挑
        self.assertIn("团团兽", self.ask("where_to_find", name="团兽兽").text)            # 错一个字
        self.assertIn("弗利斯城邦没有", self.ask("where_to_find", name="团团兽", region="弗利斯").text)
        self.assertEqual("bad_params", self.ask("where_to_find", name="团团兽", region="月球").status)

    def test_where_also_knows_places_and_bosses(self):
        for name in ("风铃草原", "群落1", "石头怪"):
            self.assertTrue(self.ask("where_to_find", name=name).ok, name)
        self.assertEqual("not_found", self.ask("where_to_find", name="完全没有的东西").status)
        self.assertTrue(self.ask("where_to_find", name="滚过去撞一下").ok)               # 名字对不上就搜关键字

    def test_odds(self):
        got = self.ask("special_odds", name="团团兽", seen=100, per_hour="60只")
        self.assertIn("每只出特殊的机会", got.text)
        self.assertIn("每小时 60 只", got.text)
        self.assertIn("种奇波有概率可查", self.ask("special_odds").text)
        self.assertEqual("not_found", self.ask("special_odds", name="扁扁兽").status)

    def test_tier_uses_the_map_you_are_on(self):
        self.assertIn("新芽山谷选哪一档", self.ask("world_tier", region="新芽山谷", level=40).text)
        both = self.ask("world_tier").text
        self.assertIn("新芽山谷", both)
        live = replace(self.desk, live=t.Live(lambda: seen(), atlas()))
        only = self.ask("world_tier", desk=live).text
        self.assertIn("新芽山谷", only)
        self.assertNotIn("弗利斯", only)
        self.assertEqual("bad_params", self.ask("world_tier", region="月球").status)
        away = replace(self.desk, live=t.Live(lambda: seen(region="fls"), atlas()))
        self.assertIn("新芽山谷的群落1", self.ask("world_tier", desk=away, site="群落1").text)      # 那一群在另一张图

    def test_no_library_at_all(self):
        empty = replace(self.desk, packs=self.root / "空的")
        for name, args in (("lookup", {"name": "阿甲"}), ("where_to_find", {"name": "阿甲"}), ("special_odds", {}), ("world_tier", {}),
                           ("suggest_team", {"stage": "木桩大会"}), ("plan_home", {"place": "木工房"})):
            got = self.ask(name, desk=empty, **args)
            self.assertEqual((False, "no_data"), (got.ok, got.status), name)
            self.assertIn("没有", got.text)
            self.assertNotRegex(got.text, r"\.py|user_data|sqlite", "照着念给用户听，他看不懂")


class TeamToolTests(Room):
    def test_needs_to_know_who_you_have(self):
        got = self.ask("suggest_team", stage="木桩大会")
        self.assertEqual((False, "no_data"), (got.ok, got.status))         # 从没读过，不是 AI 填错了
        self.assertIn("mine", got.text)
        got = self.ask("suggest_team", stage="木桩大会", mine="没有这个人")
        self.assertEqual((False, "bad_params"), (got.ok, got.status))
        self.assertIn("没有这个人", got.text)

    def test_a_strange_name_in_the_saved_list_is_not_repeated(self):
        """存着的名单里认不出的，可能就是玩家自己起的名字：只说有几处，不说是什么。"""
        saved = self.root / "怪名单.json"
        saved.write_text(json.dumps({"characters": [{"name": "玩家自己的名字", "level": 80}]}, ensure_ascii=False), encoding="utf-8")
        got = self.ask("suggest_team", desk=replace(self.desk, roster=saved), stage="木桩大会")
        self.assertEqual((False, "no_data"), (got.ok, got.status))
        self.assertNotIn("玩家自己的名字", got.text)
        self.assertIn("1 处没认出来", got.text)

    def test_names_can_be_given_on_the_spot(self):
        got = self.ask("suggest_team", stage="木桩大会", mine="阿扇60、小旗 55级，灯灯；石头哥")
        self.assertTrue(got.ok, got.text)
        self.assertIn("阿扇", got.text)
        self.assertRegex(got.text, r"(?s)1\. .*2\. .*3\. ")
        self.assertIn("60 级", got.text)

    def test_levels_can_be_written_in_many_ways(self):
        for text in ("阿扇60、小旗60、灯灯60", "阿扇 Lv60、小旗 Lv.60、灯灯 lv 60", "阿扇（60级）、小旗: 60、灯灯：60 级", "阿扇 60 小旗  60 灯灯60", "阿扇60\n小旗60\n灯灯60"):
            self.assertEqual([{"name": n, "level": 60} for n in ("阿扇", "小旗", "灯灯")], t._people(text), text)
        self.assertEqual([{"name": "阿扇", "level": None}, {"name": "小旗", "level": None}], t._people("阿扇  小旗"))

    def test_saved_list_is_used(self):
        saved = self.root / "名单.json"
        saved.write_text(json.dumps({"characters": [{"id": i, "level": 80} for i in (1, 2, 3)]}), encoding="utf-8")
        got = self.ask("suggest_team", desk=replace(self.desk, roster=saved), stage="木桩大会")
        self.assertIn("（80 级）", got.text)                        # 挑最接近角色等级的那一档
        self.assertIn("60", got.text)                              # 还有哪几档也说一声
        self.assertIn("（60 级）", self.ask("suggest_team", desk=replace(self.desk, roster=saved), stage="木桩大会", level=60).text)

    def test_the_untrained_ones_do_not_pull_the_stage_down(self):
        """没说打哪一档，看最强的那一队。实机上 21 个角色有 10 个是 1 级，拿全员的中间值挑，满级的人会被派去打最低那一档。"""
        saved = self.root / "多半没练.json"
        saved.write_text(json.dumps({"characters": [{"id": i, "level": level} for i, level in enumerate((80, 80, 80, 1, 1, 1, 1), 1)]}), encoding="utf-8")
        got = self.ask("suggest_team", desk=replace(self.desk, roster=saved), stage="木桩大会")
        self.assertIn("（80 级）", got.text)

    def test_stage_not_clear_or_not_there(self):
        got = self.ask("suggest_team", stage="木桩", mine="阿扇")
        self.assertEqual("ambiguous", got.status)
        self.assertIn("一堆木桩", got.text)
        got = self.ask("suggest_team", stage="木庄大会", mine="阿扇")
        self.assertEqual("not_found", got.status)
        self.assertIn("木桩大会", got.text)

    def test_boss_with_world_levels(self):
        self.assertIn("（50 级）", self.ask("suggest_team", stage="四不像", mine="阿扇60、小旗60、灯灯60").text)

    def test_unknown_people_are_said(self):
        got = self.ask("suggest_team", stage="木桩大会", mine="阿扇、小旗、灯灯、路人")
        self.assertIn("没认出角色「路人」", got.text)
        self.assertIn("第 1 队要留意：没有破坏职业的角色", got.text)          # 缺什么也要说


class BoxToolTests(Room):
    def fill(self, *sights, total=None):
        path = Path(tempfile.mkdtemp(dir=self.root)) / "petbox.sqlite"
        box = kit.open_store(self, path=path)
        kit.fill(box, *sights, total=total)
        box.close()
        return replace(self.desk, box=path, clock=lambda: kit.NOW)

    def test_never_read_yet(self):
        got = self.ask("list_warehouse")
        self.assertEqual((False, "no_data"), (got.ok, got.status))
        self.assertFalse(self.desk.box.exists())                    # 只看的工具不许替用户建清单

    def test_overview_counts(self):
        desk = self.fill(*(kit.sight(1, n, level=n) for n in range(1, 9)), kit.sight(1, 9, special=2), kit.sight(1, 10, species=21))
        before = desk.box.read_bytes()
        got = self.ask("list_warehouse", desk=desk)
        self.assertIn("一共 10 只", got.text)
        self.assertIn("特殊的 1 只", got.text)
        self.assertRegex(got.text, r"留着 \d+ 只，派去家园 \d+ 只，可以放生 \d+ 只，待核对 \d+ 只")
        self.assertEqual(before, desk.box.read_bytes())             # 看一眼不能动用户的文件
        self.assertEqual(["petbox.sqlite"], [p.name for p in desk.box.parent.iterdir()])

    def test_never_looked_whether_they_are_special_is_not_none(self):
        """看格子时不认特殊类型。没认过就说没认过，说成 0 只，用户会以为仓库里一只都没有。"""
        blind = [kit.sight(1, n, only=("species", "grade", "aptitude", "locked")) for n in range(1, 6)]
        self.assertIn("一共 5 只，是不是特殊的还没认过", (text := self.ask("list_warehouse", desk=self.fill(*blind)).text))
        self.assertNotIn("0 只（", text)
        self.assertIn("一共 6 只，特殊的认出 1 只：闪光 1，还有 5 只没认过（", self.ask("list_warehouse", desk=self.fill(*blind, kit.sight(1, 6, special=2))).text)

    def test_says_how_many_of_each_special_kind(self):
        got = self.ask("list_warehouse", desk=self.fill(kit.sight(1, 1), *(kit.sight(2, n, special=kind) for n, kind in enumerate((1, 2, 2, 5), 1)))).text
        self.assertIn("一共 5 只，特殊的 4 只：异色 1、闪光 2、闪光星彩 1（", got)

    def test_half_known_special_ones_can_be_asked_for(self):
        """在闪光的单子上看到了，还不知道是不是也星彩：问「闪光」「特殊的」都要有它，问「星彩」不敢说有。"""
        half = kit.sight(1, 2)
        half.cells["special"] = 2, .5
        desk = self.fill(kit.sight(1, 1), half)
        for name in ("闪光", "特殊的"):
            self.assertIn("一共 1 只", self.ask("list_warehouse", desk=desk, name=name).text)
        self.assertFalse(self.ask("list_warehouse", desk=desk, name="星彩").ok)

    def test_one_group_or_one_name(self):
        desk = self.fill(*(kit.sight(1, n, level=n) for n in range(1, 30)), kit.sight(2, 1, species=21, special=1))
        got = self.ask("list_warehouse", desk=desk, name="布团")
        self.assertIn("第 2 屋第 1 格", got.text)
        self.assertNotIn("石一", got.text)
        got = self.ask("list_warehouse", desk=desk, show="留着", name="布")
        self.assertIn("特殊奇波（异色），永远不放", got.text)

    def test_special_ones_can_be_asked_for(self):
        desk = self.fill(kit.sight(1, 1), kit.sight(1, 2, special=2), kit.sight(2, 1, species=21, special=1))
        self.assertIn("一共 1 只", self.ask("list_warehouse", desk=desk, name="闪光").text)
        self.assertIn("第 2 屋第 1 格", self.ask("list_warehouse", desk=desk, name="异色布团").text)
        self.assertIn("一共 2 只", self.ask("list_warehouse", desk=desk, name="特殊").text)

    def test_a_special_one_sent_home_is_still_never_released(self):
        """闪光的派去家园干活了。只说「派去家园」，问能不能放的人会当成能放。"""
        desk = self.fill(kit.sight(1, 1), kit.sight(1, 2, special=2))
        got = self.ask("list_warehouse", desk=desk, name="闪光").text
        self.assertIn("派去家园", got)
        self.assertIn("特殊奇波（闪光），永远不放", got)
        common, = (row for row in self.ask("list_warehouse", desk=desk, name="石一").text.split("\n") if "第 1 屋第 1 格" in row)
        self.assertNotIn("永远不放", common)

    def test_many_of_a_kind_go_on_one_line(self):
        """能放的十几只都是同一种、同一个缘故。一只一行装不下，后面几只问也问不到，合成一行才列得全。"""
        desk = self.fill(*(kit.sight(1 + n // 25, 1 + n % 25, level=1 + n) for n in range(40)), kit.sight(3, 1, species=21))
        got = self.ask("list_warehouse", desk=desk, show="可以放生").text
        total = int(re.search(r"可以放生的一共 (\d+) 只", got)[1])
        rows = re.findall(r"第 (\d+) 屋第 ([\d、]+) 格", got)
        self.assertGreater(total, 12)
        self.assertEqual({"1", "2"}, {box for box, _ in rows})
        self.assertEqual(total, sum(len(slots.split("、")) for _, slots in rows), got)
        self.assertNotIn("没列", got)
        self.assertIn(f"石一 {total} 只，第 1 屋第", got)
        self.assertRegex(self.ask("list_warehouse", desk=desk, name="布团").text, r"1\. 布团，第 3 屋第 1 格，")        # 只有一只的照旧

    def test_a_name_it_does_not_have(self):
        """可能是写错了字。说清仓库里有哪些种类，它才好改；只说「没有」，模型就会告诉用户没有。"""
        got = self.ask("list_warehouse", desk=self.fill(kit.sight(1, 1), kit.sight(1, 2, species=21)), name="布圆")
        self.assertEqual((False, "not_found"), (got.ok, got.status))
        self.assertIn("石一", got.text)
        self.assertIn("布团", got.text)

    def test_asking_what_to_release_also_says_when_not_to(self):
        """放生找不回来：清单对不上时，规则算出来的名单不能照着放。"""
        many = [kit.sight(1, n, level=n) for n in range(1, 30)]
        got = self.ask("list_warehouse", desk=self.fill(*many), show="可以放生").text
        self.assertRegex(got, r"今天最多放 [1-9]\d* 只")
        got = self.ask("list_warehouse", desk=self.fill(*many, total=99), show="可以放生").text
        self.assertIn("今天最多放 0 只", got)
        self.assertIn("重新读一遍", got)
        self.first.return_value = replace(kit.ready(), first="家园还有 2 只换上去更好")
        got = self.ask("list_warehouse", desk=replace(self.fill(*many), home=lambda: {"level": 1}), show="可以放生").text
        self.assertIn("今天最多放 0 只。家园还有 2 只换上去更好", got)
        self.assertEqual({"level": 1}, self.first.call_args.args[0])

    def test_nicknames_stay_home(self):
        desk = self.fill(kit.sight(1, 1, nickname="我的真名叫小明"))
        for args in ({}, {"name": "石一"}, {"show": "留着"}):
            self.assertNotIn("小明", self.ask("list_warehouse", desk=desk, **args).text)

    def test_damaged_file(self):
        bad = self.root / "坏的.sqlite"
        bad.write_bytes("这不是数据库".encode() * 100)
        got = self.ask("list_warehouse", desk=replace(self.desk, box=bad))
        self.assertEqual((False, "no_data"), (got.ok, got.status))
        self.assertIn("打不开", got.text)


class HomeToolTests(Room):
    def test_the_best_ones_the_user_already_has(self):
        path = self.root / "有工人.sqlite"
        box = kit.open_store(self, path=path)
        kit.fill(box, kit.sight(1, 1, labour=[[2, 30, 40]]), kit.sight(1, 2, labour=[[2, 45, 60]]), kit.sight(1, 3, labour=[[3, 99, 99]]))
        box.close()
        got = self.ask("plan_home", desk=replace(self.desk, box=path), place="木工")
        self.assertIn("用户手里最好的：石一（第 1 屋第 2 格）45 分、石一（第 1 屋第 1 格）30 分", got.text)
        self.assertNotIn("99", got.text)
        path.write_bytes(b"xx" * 999)                                      # 清单坏了，不耽误说哪种最合适
        self.assertIn("毛团", self.ask("plan_home", desk=replace(self.desk, box=path), place="木工").text)

    def test_too_big_to_fit_is_not_recommended(self):
        """木工房只收小个、中个。手里那只大个的评分再高，也派不进去。"""
        big = kit.species(2, "石墩"), kit.species(1, "毛团")
        path = self.root / "有大个子.sqlite"
        box = kit.open_store(self, kit.facts(big), path=path)
        kit.fill(box, kit.sight(1, 1, species=2, labour=[[2, 60, 60]]), kit.sight(1, 2, species=1, labour=[[2, 20, 40]]))
        box.close()
        with patch.object(t.petbox_data, "load", return_value=kit.facts(big)):
            got = self.ask("plan_home", desk=replace(self.desk, box=path), place="木工房")
            self.assertIn("用户手里最好的：毛团（第 1 屋第 2 格）20 分", got.text)
            self.assertNotIn("石墩", got.text)

    def test_full_plan_when_the_home_is_known(self):
        got = self.ask("plan_home", desk=replace(self.desk, home=small_home))
        self.assertTrue(got.ok, got.text)
        self.assertIn("改", got.text)
        self.assertIn("小二", got.text)

    def test_what_the_errand_saved_is_what_the_plan_reads(self):
        """看完家园存下来的，排派驻时要认得。2026-12-22 实机：看完了，一问却说「要写成一个字典」。"""
        from src.kibo.channel import work
        path = self.root / "now.json"
        work.keep(path, {"at": "2026-12-22 16:40:51", "home": small_home(), "missing": []})
        got = self.ask("plan_home", desk=replace(self.desk, home=lambda: work.saved_home(path)))
        self.assertTrue(got.ok, got.text)
        self.assertIn("小二", got.text)

    def test_wrongly_read_home_is_explained(self):
        got = self.ask("plan_home", desk=replace(self.desk, home=lambda: small_home(level=99)))
        self.assertEqual((False, "no_data"), (got.ok, got.status))
        self.assertIn("家园等级", got.text)

    def test_who_is_best_for_a_place_or_a_job(self):
        for place in ("木工房", "木工", "木工屋"):
            got = self.ask("plan_home", place=place)
            self.assertTrue(got.ok, got.text)
            self.assertIn("毛团", got.text)
            self.assertNotIn("石墩", got.text)
        self.assertIn("不知道他手里有哪些", got.text)

    def test_scores_grow_with_the_world_level(self):
        """资料里写的是世界 1 的 10–60。世界等级开得越高，拿到的评分越高：看过他开到第几档就照那一档说，没看过照最高的说，都写明是哪一档。"""
        got = self.ask("plan_home", place="木工").text
        self.assertIn("毛团 25–78 分", got)
        self.assertIn("世界等级开到第 4 档以后", got)
        kept = {"新芽山谷": {"level": 1, "can": [1, 2], "at": "2026-12-22 05:10:33"}, "弗利斯城邦": {"level": 2, "can": [], "at": "2026-12-22 05:12:01"}}
        got = self.ask("plan_home", desk=replace(self.desk, tiers=lambda: kept), place="木工").text
        self.assertIn("毛团 12–63 分", got)
        self.assertIn("世界等级开到第 2 档", got)
        self.assertNotIn("第 4 档", got)
        kept["新芽山谷"]["can"] = [1, 2, 3, 4, 5, 6]
        got = self.ask("plan_home", desk=replace(self.desk, tiers=lambda: kept), place="木工").text
        self.assertIn("毛团 25–78 分", got)
        self.assertIn("第 4 档以后", got)

    def test_fixed_scores_are_ranked_by_what_they_really_are(self):
        """固定 65 分的不加，排在能到 78 分的后面；不写成「65–65」。"""
        raw = json.loads(json.dumps(HOME))
        next(one for one in raw["species"] if one["name"] == "石墩")["labors"] = {"2": [65, 65]}
        with patch.object(home_data, "load", return_value=home_data.HomeData.from_dict(raw)):
            got = self.ask("plan_home", place="木工").text
        self.assertRegex(got, "毛团 25–78 分.*石墩固定 65 分")

    def test_a_place_that_does_not_exist(self):
        got = self.ask("plan_home", place="厕所")
        self.assertEqual("not_found", got.status)
        self.assertIn("木工房", got.text)

    def test_without_home_or_place(self):
        got = self.ask("plan_home")
        self.assertEqual("no_data", got.status)
        self.assertIn("place", got.text)


class SweptToolTests(Room):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.desk = replace(self.desk, runs=Path(folder.name) / "runs", swept=Path(folder.name) / "扫过",
                            clock=lambda: datetime.fromisoformat(f"{DAY}T12:00:00").replace(tzinfo=BEIJING).timestamp())

    def fly(self, *points, name="20261222_103841"):
        """假地形上飞一趟，在正中间停了三秒。points 是登记点：(名字, 东, 北)。返回查过哪几张图。"""
        data, asked = land(), []
        book = book_on(data, points)
        for what in ("cells", "spots"):
            found = patch.object(swept, f"{what}_for", lambda region, had=getattr(book, what): asked.append(region) or had)
            found.start()
            self.addCleanup(found.stop)
        run = self.desk.runs / name
        run.mkdir(parents=True)
        x, y = px(data, 0, 0)
        (run / "log.jsonl").write_text("".join(json.dumps(
            {"t": n * .5, "type": "flight", "region": "xysg", "located_fix": True, "x": x, "y": y, "exact_z": 130., "exact_sigma": 1.,
             "height_integral": 1., "space": False, "ctrl": False}) + "\n" for n in range(6)), encoding="utf-8")
        return asked

    def test_nothing_flown_today(self):
        got = self.ask("unswept", region="新芽山谷")
        self.assertTrue(got.ok)
        self.assertIn("今天还没跑过图", got.text)
        self.fly(("甲", 0, 0), name="20261221_103841")
        self.assertIn("今天还没跑过图", self.ask("unswept", region="新芽山谷").text)       # 昨天飞的不算
        self.assertFalse(self.desk.swept.exists())

    def test_what_is_left(self):
        asked = self.fly(("甲", 0, 0), ("乙", 180, 180), ("丙", 185, 180))
        got = self.ask("unswept", region="新芽山谷")
        self.assertIn("新芽山谷今天：3 个登记点，确认扫到 1 个", got.text)
        self.assertIn("没扫到 2 个", got.text)
        self.assertRegex(got.text, r"1\. .*2 个")
        self.assertIn("估计", got.text)
        self.assertEqual({"xysg"}, set(asked))
        self.assertTrue(list(self.desk.swept.iterdir()))                   # 合起来的结果存在给它的文件夹里，不写用户的

    def test_both_maps_fit(self):
        asked = self.fly(*((f"点{n}", -190 + 19 * n, 190 - 19 * n) for n in range(20)))
        got = self.ask("unswept")
        self.assertIn("新芽山谷今天", got.text)
        self.assertIn("弗利斯城邦今天", got.text)
        self.assertEqual({"xysg", "fls"}, set(asked))

    def test_unknown_map(self):
        self.assertEqual("bad_params", self.ask("unswept", region="月球").status)


class LiveToolTests(Room):
    def setUp(self):
        super().setUp()
        self.now, self.what = NOW, seen()
        self.live = t.Live(lambda: self.what, atlas())
        self.desk = replace(self.desk, live=self.live, clock=lambda: self.now)

    def later(self, seconds, **change):
        self.now += seconds
        self.what = replace(self.what, now=self.now, fix_at=self.now, above_at=self.now, **change)
        self.live.tick()

    def test_nobody_is_looking(self):
        for desk in (replace(self.desk, live=None), replace(self.desk, live=t.Live(lambda: None, atlas()))):
            for name in ("get_state", "recent_events"):
                got = self.ask(name, desk=desk)
                self.assertEqual((False, "no_live"), (got.ok, got.status))
                self.assertIn("「地图」页", got.text)

    def test_the_page_is_read_only_when_somebody_asks(self):
        """认一遍字要一秒左右：每秒自己看的那一眼不认，人在大世界、任务正用着画面的也不认。"""
        asked = []
        live = t.Live(lambda: self.what, atlas(), page=lambda: asked.append(1) or "bag")
        desk = replace(self.desk, live=live)
        lost = replace(seen(), page=None, x=None, y=None, fix_at=None)
        self.what = lost
        live.tick()
        live.here()
        self.assertEqual([], asked)
        self.assertIn("画面停在背包", self.ask("get_state", desk=desk).text)
        self.assertEqual([1], asked)
        done = Job("看一遍家园", "", "done", result="看完了。")
        self.what = replace(lost, job=done)
        self.assertIn("画面停在背包", self.ask("get_state", desk=desk).text)
        asked.clear()
        for what in (seen(), replace(lost, away=True), replace(lost, job=Job("跑图", "", "running")), replace(lost, job=Job("打群落", "", "asking", ask="继续？"))):
            self.what = what
            self.ask("get_state", desk=desk)
        self.assertEqual([], asked)

        def broken():
            raise RuntimeError("认字坏了")
        self.what = lost
        with self.assertLogs(t.logger, "WARNING"):
            self.assertIn("认不出现在是哪一屏", self.ask("get_state", desk=replace(self.desk, live=t.Live(lambda: self.what, atlas(), page=broken))).text)

    def test_broken_eyes_do_not_break_the_tool(self):
        def broken():
            raise RuntimeError("截图失败")
        with self.assertLogs(t.logger, "WARNING"):
            self.assertEqual("no_live", self.ask("get_state", desk=replace(self.desk, live=t.Live(broken, atlas()))).status)

    def test_the_same_trouble_is_logged_once(self):
        trouble = ["截图失败"]

        def broken():
            raise RuntimeError(trouble[0])
        live = t.Live(broken, atlas())
        with self.assertLogs(t.logger, "WARNING") as log:                  # 每秒看一次，不能每秒写一条
            for n in range(5):
                trouble[0] = f"第 {n} 帧截图失败"
                live.tick()
        self.assertEqual(1, len(log.records))
        with patch.object(t.time, "monotonic", return_value=time.monotonic() + 61), self.assertLogs(t.logger, "WARNING"):
            live.tick()                                                    # 一直坏着，过一阵再提一次
        bad_map = t.Live(lambda: seen(), NS())                            # 整理状态时出错也不能把看游戏的线程弄死
        with self.assertLogs(t.logger, "WARNING"):
            bad_map.tick()

    def test_a_broken_event_finder_does_not_stop_the_watching(self):
        with patch.object(self.live, "_finder") as finder, self.assertLogs(t.logger, "WARNING") as log:
            finder.feed.side_effect = RuntimeError("坏了")
            for _ in range(5):
                self.live.tick()
        self.assertEqual(1, len(log.records))
        self.live.tick()
        self.later(2, combat=True)
        self.later(2)
        self.assertEqual(1, len(self.live.events()))                       # 好了以后接着记

    def test_two_lengths(self):
        brief, standard = self.ask("get_state", detail="简要"), self.ask("get_state")
        self.assertIn("你在新芽山谷的迹影崖谷", brief.text)
        self.assertLessEqual(len(brief.text), 150)
        self.assertIn("海拔 131 米", standard.text)
        self.assertGreater(len(standard.text), len(brief.text))

    def test_it_only_offers_what_is_connected(self):
        self.assertNotIn("现在可以", self.ask("get_state").text)         # 一个动作都没接，就别说能飞
        channel = self.channel(actions={"go_to": print, "stop": print, "assign_home": print})
        text = channel.call("get_state").text
        self.assertIn("现在可以：go_to、stop", text)
        self.assertNotIn("assign_home", text)                          # 人不在家园

    def test_a_job_is_told_even_when_nobody_watches_the_world(self):
        """看家园、看仓库的时候小地图不在。正在做什么、做完了没有，照样要说得出来，也别说一堆「不知道」。"""
        self.what = Observation(now=self.now, away=True, job=Job("看一遍家园", "打开家园中枢"))
        channel = self.channel(actions={"look_over": print, "follow_route": print, "go_to": print, "stop": print})
        for detail in ("简要", "标准"):
            text = channel.call("get_state", {"detail": detail}).text
            self.assertIn("正在看一遍家园，打开家园中枢", text)
            self.assertIn("现在可以：stop", text)                         # 手上有活，别的先不提
            for word in ("未知", "认不出", "look_over", "follow_route", "go_to"):
                self.assertNotIn(word, text)
        self.what = Observation(now=self.now, away=True, job=Job("看一遍家园", state="done", result="家园看完了：12 座建筑，20 只奇波。"))
        text = channel.call("get_state").text
        self.assertNotIn("未知", text)
        self.assertIn("已完成：看一遍家园", text)
        self.assertIn("12 座建筑", text)
        self.assertIn("现在可以：go_to、follow_route、look_over、stop", text)

    def test_the_answer_is_offered_only_while_a_hunt_is_on(self):
        """它停下来问，往往正是因为画面不对：认不出停在哪一屏，也要能回。在打的时候也提：「等一下」「不刷了」都用它，用「停下」等级就留在低档了。没在打的时候不提。"""
        channel = self.channel(actions={"hunt_answer": print, "hunt_species": print, "stop": print})
        job = Job("打群落", "第 2/8 处", "asking", ask="它还在不在（还在 / 不见了）")
        for detail in ("简要", "标准"):
            self.what = Observation(now=self.now, away=True, job=job)
            text = channel.call("get_state", {"detail": detail}).text
            self.assertIn("在等用户回话：它还在不在（还在 / 不见了）", text)
            self.assertIn("现在可以：hunt_answer、stop", text)
            for state in ("running", "paused"):
                self.what = seen(now=self.now, fix_at=self.now, job=job._replace(state=state, ask=""))
                self.assertIn("现在可以：hunt_answer、stop", channel.call("get_state", {"detail": detail}).text)
            for other in (job._replace(name="捡蛋", state="running"), job._replace(state="done", result="刷完了。"), None):
                self.what = seen(now=self.now, fix_at=self.now, job=other)
                self.assertNotIn("hunt_answer", channel.call("get_state", {"detail": detail}).text)

    def test_nobody_watching_still_says_what_can_be_started(self):
        channel = self.channel(replace(self.desk, live=None), actions={"look_over": print, "follow_route": print, "go_to": print, "stop": print})
        got = channel.call("get_state")
        self.assertEqual((False, "no_live"), (got.ok, got.status))
        self.assertIn("现在可以：go_to、follow_route、look_over，会自己打开游戏", got.text)
        self.assertNotIn("stop", got.text)

    def test_parked_somewhere_it_cannot_recognise(self):
        """停在家园、背包里时只说「认不出」，模型就会请用户先回到大世界。这会儿也能直接用的，要说明白。"""
        self.what = Observation(now=self.now)
        channel = self.channel(actions={"look_over": print, "follow_route": print, "go_to": print, "stop": print})
        for detail in ("简要", "标准"):
            self.assertIn("现在可以：go_to、follow_route、look_over、stop（认不出停在哪一屏，也能直接用）", channel.call("get_state", {"detail": detail}).text)
        self.what = seen(now=self.now, fix_at=self.now)
        self.assertNotIn("也能直接用", channel.call("get_state").text)

    def test_last_known_place_survives_a_lost_fix(self):
        self.ask("get_state")
        self.now += 30
        self.what = replace(self.what, now=self.now, region=None, x=None, y=None, fix_at=None)
        self.assertIn("最后认出的位置（30 秒前）", self.ask("get_state").text)
        self.now += 3600
        self.what = replace(self.what, now=self.now)
        self.assertIn("未知：位置", self.ask("get_state").text)

    def test_what_just_happened(self):
        self.live.tick()
        self.assertIn("没有", self.ask("recent_events").text)
        self.later(2, combat=True, foe="铁鬃霸主")
        self.later(2)
        self.later(300, specials=(Special("a", 4100., 4000., self.now + 300),))
        got = self.ask("recent_events").text
        self.assertRegex(got, r"(?s)05:30:\d\d 进入战斗，对手是铁鬃霸主.*05:35:\d\d 发现特殊奇波")
        self.assertNotIn("进入战斗", self.ask("recent_events", minutes=2).text)

    def test_what_it_cannot_see_is_not_reported_as_nothing(self):
        """只开着大地图时看不到有没有战斗。答「没有什么特别的事」，模型就会告诉用户没发生过。"""
        self.what = replace(self.what, specials=None, combat=None)
        self.live.tick()
        for _ in range(2):
            got = self.ask("recent_events", minutes=1)
            self.assertIn("看不出有没有特殊奇波、有没有战斗", got.text)
            self.assertNotIn("没有什么", got.text)
            self.later(2, mounted=False)
            self.later(2)
        self.assertIn("下了坐骑", got.text)
        self.what = replace(self.what, specials=(), combat=False)
        self.assertNotIn("看不出", self.ask("recent_events", minutes=1).text)

    def test_where_a_special_one_was_seen_is_kept(self):
        """事后问「在哪」，人早飞走了：当时在哪要跟着这件事一起记。刚列出来，就别又说看不出。"""
        self.what = replace(self.what, specials=None, combat=None)
        self.live.tick()
        self.later(2, alerts=("附近有特殊奇波",))
        self.later(300, alerts=())
        got = self.ask("recent_events", minutes=60).text
        self.assertIn("附近有特殊奇波（人在新芽山谷的迹影崖谷，唤雷遗迹传送点东边 120 米）", got)
        self.assertNotIn("看不出有没有特殊奇波", got)
        self.assertIn("看不出有没有战斗", got)

    def test_a_place_that_is_old_is_not_said_as_if_it_were_now(self):
        """传送完还没认出新位置，就先看到了特殊奇波：手里的位置是传送以前的，照写会把人指到另一张图去。"""
        self.what = replace(self.what, specials=None)
        self.live.tick()
        self.later(40, x=None, y=None, region="", alerts=("附近有特殊奇波",))
        got = self.ask("recent_events", minutes=60).text
        self.assertIn("附近有特殊奇波（那会儿认不出位置，40 秒前人在新芽山谷的迹影崖谷，唤雷遗迹传送点东边 120 米）", got)

    def test_it_says_when_the_watching_began(self):
        self.live.tick()
        self.later(120)
        self.assertIn("05:30 才开始看", self.ask("recent_events", minutes=30).text)
        self.assertNotIn("才开始看", self.ask("recent_events", minutes=2).text)

    def test_many_events_keep_the_newest(self):
        self.live.tick()
        for n in range(40):
            self.later(3, combat=n % 2 == 0)
            self.later(3)
        got = self.ask("recent_events", minutes=60)
        self.assertIn("件没列", got.text)
        self.assertIn(datetime.fromtimestamp(self.now, BEIJING).strftime("%H:%M:%S"), got.text.splitlines()[-1])

    def test_special_kibo_is_not_pushed_out_by_small_things(self):
        self.live.tick()
        self.later(2, specials=(Special("a", 4100., 4000., self.now),))
        for n in range(40):
            self.later(3, combat=n % 2 == 0)
            self.later(3)
        self.assertIn("发现特殊奇波", self.ask("recent_events", minutes=60).text)

    def test_steps_of_a_job_do_not_crowd_out_the_rest(self):
        """一件作业几十步，进展只留最新一条；做完的那条一直留着。翻页面的时候也不报「定位丢了」「认不出画面」。"""
        self.live.tick()
        placed = self.what
        for n in range(30):
            for _ in range(2):
                self.now += 2
                self.what = Observation(now=self.now, away=True, job=Job("看一遍家园", f"点开第 {n + 1} 格"))
                self.live.tick()
        for job in (Job("看一遍家园", state="done", result="家园看完了。"), Job("看一遍奇波仓库", "第 1 间")):
            for _ in range(2):
                self.now += 2
                self.what = Observation(now=self.now, away=True, job=job)
                self.live.tick()
        self.assertEqual(["做完了看一遍家园：家园看完了。", "正在看一遍奇波仓库：第 1 间"], [event.text for _, _, event in self.live.events()])
        self.what = placed
        self.later(2)
        self.later(2)
        self.assertNotIn("定位恢复", self.ask("recent_events").text)

    def test_a_very_long_name_on_screen_does_not_crowd_out_the_rest(self):
        self.live.tick()
        self.later(2, combat=True, foe="很长的名字" * 200)
        self.later(2)
        got = self.ask("recent_events").text
        self.assertIn("进入战斗", got)
        self.assertLess(len(got), 150)

    def test_events_are_numbered_and_can_be_waited_for(self):
        self.live.tick()
        self.assertEqual([], self.live.events())
        start = time.monotonic()
        self.assertEqual([], self.live.events(0, wait=.05))
        self.assertLess(time.monotonic() - start, 1)
        got = []
        waiter = threading.Thread(target=lambda: got.extend(self.live.events(0, wait=5)))
        waiter.start()
        self.later(2, combat=True)
        self.later(2)
        waiter.join(3)
        [(number, _, _)] = got
        self.assertEqual([], self.live.events(number))
        self.assertEqual([number], [n for n, _, _ in self.live.events(number - 1)])

    def test_numbers_keep_going_up_after_a_restart(self):
        """客户端拿着上回的编号来问，软件重开以后的事也一件不漏。"""
        last = 0
        for start in (NOW, NOW + 60):
            with patch.object(t.time, "time", return_value=start):
                self.live = t.Live(lambda: self.what, atlas())
            self.live.tick()
            for n in range(1, 7):
                self.later(2, combat=n % 2 == 1)
                self.later(2)                                              # 站稳了才算
            rows = self.live.events(last)
            self.assertEqual(6, len(rows))
            last = rows[2][0] if start == NOW else last

    def test_map_service_is_read_only_when_it_runs(self):
        with patch.dict("sys.modules"):
            t.sys.modules.pop("src.kibo.map_service", None)
            self.assertIsNone(t.from_map())                                # 没载入就是没在跑，不去载入它
        state = NS(region="xysg", x=4000., y=4000., heading=90., fix=True, fix_at=NOW, mounted=True, notice=None)
        service = NS(state=lambda: state)
        with patch.dict("sys.modules", {"src.kibo.map_service": NS(MapService=NS(running=lambda: service))}), patch("src.kibo.account.at", return_value=NS(tag="甲")):
            got = t.from_map()
            self.assertEqual(("xysg", 4000., "world", True, ()), (got.region, got.x, got.page, got.mounted, got.alerts))
            state.fix, state.notice = False, "附近有特殊奇波"
            self.assertEqual((None, ("附近有特殊奇波",)), (t.from_map().page, t.from_map().alerts))
        with patch.dict("sys.modules", {"src.kibo.map_service": NS(MapService=NS(running=lambda: None))}):
            self.assertIsNone(t.from_map())

    def test_changing_the_account_is_not_another_rare_one(self):
        """换号时，号先换、标记过几十毫秒才换成新号那一份。看的那一眼正好落在中间：新号今天标过的比旧号多，也不能报「附近又认准了一只」。"""
        from src.kibo.channel.events import EventFinder
        from src.kibo.channel.state import build
        state = NS(region="xysg", x=4000., y=4000., heading=90., fix=True, fix_at=NOW, mounted=True, notice=None)
        marks = NS(data={"marks": ["甲的一只"]})
        marks.marks = lambda region: marks.data["marks"]
        service, who, finder = NS(state=lambda: state, kibo_marks=marks), NS(tag="甲"), EventFinder()

        def glance(now):
            with patch.object(t.time, "time", return_value=now):
                return [event.kind for event in finder.feed(build(t.from_map(), atlas()))]
        with patch.dict("sys.modules", {"src.kibo.map_service": NS(MapService=NS(running=lambda: service))}), patch("src.kibo.account.at", side_effect=lambda: who):
            glance(NOW)
            who = NS(tag="乙")
            glance(NOW + 1)
            marks.data = {"marks": ["乙的一只", "乙的两只", "乙的三只"]}
            self.assertNotIn("warning", glance(NOW + 2))
            marks.data["marks"].append("真的又多了一只")
            self.assertIn("warning", glance(NOW + 3))


class ActionTests(Room):
    """要动手的：没接上照实说；接上以后先过护栏，再等用户点头，最后才真的做。"""

    def setUp(self):
        super().setUp()
        self.did = []

    def do(self, name):
        def act(**args):
            self.did.append((name, args))
            return knowledge.reply(True, "开始了。", {"status": "done"})
        return act

    def connected(self, now=None, **more):
        ready = guard.Now(consent=True, playing=False, look=world())
        return self.channel(actions={tool.name: self.do(tool.name) for tool in MOVES}, now=now or (lambda: ready), **more)

    def test_nothing_is_connected_by_default(self):
        channel = self.channel()
        self.assertEqual([tool.name for tool in LOOKS], [tool.name for tool in channel.tools()])
        for _, name, fill in ORDERS:
            got = channel.call(name, fill)
            self.assertEqual((False, "not_ready"), (got.ok, got.status), name)
            self.assertIn("这个动作还没接上", got.text)

    def test_what_was_never_read_can_be_read(self):
        """没读过的，说清怎么去读。「去看一遍」没接上，就不教它调。"""
        for name, args, what in (("list_warehouse", {}, "奇波仓库"), ("plan_home", {}, "家园"), ("suggest_team", {"stage": "木桩大会"}, "角色和背包")):
            with self.subTest(name):
                got = self.channel(actions={"look_over": print, "stop": print}).call(name, args)
                self.assertFalse(got.ok)
                self.assertIn(f'look_over(what="{what}")', got.text)
                self.assertNotIn("look_over", self.ask(name, **args).text)

    def test_only_connected_ones_are_listed(self):
        channel = self.channel(actions={"go_to": self.do("go_to"), "stop": self.do("stop")})
        self.assertIn("go_to", [tool.name for tool in channel.tools()])
        self.assertNotIn("capture", [tool.name for tool in channel.tools()])
        self.assertEqual("not_ready", channel.call("capture").status)
        with self.assertRaises(ValueError):
            self.channel(actions={"没有这个动作": print, "stop": print})
        with self.assertRaisesRegex(ValueError, "停下"):
            t.Channel(self.desk, actions={"go_to": print})                 # 动得起来就得停得下来
        with self.assertRaises(ValueError):
            self.channel(actions={"lookup": print, "stop": print})         # 只看的工具不许被换成别的

    def test_groups(self):
        channel = self.connected()
        for group in t.GROUPS:
            rows = channel.tools(group)
            self.assertLessEqual(len(rows), 15)
            self.assertIn("stop", [tool.name for tool in rows])
        self.assertEqual(22, len(channel.tools()))
        with self.assertRaises(ValueError):
            channel.tools("没有这组")

    def test_the_level_is_written_into_the_description(self):
        """第几档、能选哪几档写在工具说明里，每次列工具都现问：它不用先去看一遍，也不会挑没解锁的。"""
        kept = {}
        channel = self.channel(replace(self.desk, tiers=lambda: kept), actions={"set_difficulty": print, "stop": print})

        def words():
            return next(t.describe(tool) for tool in channel.tools() if tool.name == "set_difficulty")
        self.assertIn("还没看过现在是第几档", words())
        kept["新芽山谷"] = {"level": 5, "can": [1, 2, 3, 4, 5, 6], "at": "2026-12-22 05:10:33"}
        kept["弗利斯城邦"] = {"level": 2, "can": [], "at": "2026-12-22 05:12:01"}
        self.assertIn("上次看到：新芽山谷是第 5 档，能选第 1 到 6 档（12-22 05:10 看的）；弗利斯城邦是第 2 档（12-22 05:12 看的）。", words())
        self.assertLessEqual(len(words()), 300)
        self.assertNotIn("上次看到", t.describe(t.TOOLS["set_difficulty"]))          # 表本身不改

    def test_goes_through_when_everything_is_fine(self):
        got = self.connected().call("go_to", {"place": "唤雷遗迹"})
        self.assertEqual((True, "done", "开始了。"), (got.ok, got.status, got.text))
        self.assertEqual([("go_to", {"place": "唤雷遗迹"})], self.did)

    def test_guard_stands_in_front(self):
        for now, word in ((guard.Now(), "封号风险"), (guard.Now(consent=True), "正在玩"),
                          (guard.Now(consent=True, playing=False), "看不到"),
                          *((guard.Now(consent=True, playing=False, look=look(rows), paid_ok=True), "付费") for rows in PAID_PAGES.values())):
            got = self.connected(now=lambda: now).call("scan_here")                # 自己会开游戏的那几样，看不到画面也能交代
            self.assertEqual((False, "refused"), (got.ok, got.status))
            self.assertIn(word, got.text)
        self.assertEqual([], self.did)

    def test_no_eyes_or_broken_eyes_mean_no(self):
        def broken():
            raise RuntimeError("看不到")
        channel = self.channel(actions={"go_to": self.do("go_to"), "stop": self.do("stop")})        # 接了动作却没给 now：一律不许
        self.assertEqual("refused", channel.call("go_to", {"place": "甲"}).status)
        with self.assertLogs(t.logger, "WARNING"):
            self.assertEqual("refused", self.connected(now=broken).call("go_to", {"place": "甲"}).status)
        self.assertEqual([], self.did)

    def test_stop_never_waits_for_anything(self):
        channel = self.connected(now=lambda: guard.Now())
        for _ in range(guard.CALLS[0] + 50):                               # 比哪个限速都多
            self.assertTrue(channel.call("stop").ok)
        with channel._one:                                                 # 别的查询正占着
            self.assertTrue(channel.call("stop").ok)

    def test_stop_works_however_it_is_written(self):
        """没有参数的工具，有的模型接口给的参数是空字符串。停下更不能挑剔。"""
        channel = self.connected(now=lambda: guard.Now())
        for args in (None, "", " ", "null", "{}", [], "立刻", 5, {"reason": "怕"}, "[" * 100000):
            self.assertTrue(channel.call("stop", args).ok, repr(args)[:20])
        for name in ("Stop", " stop ", "停下"):
            self.assertTrue(channel.call(name).ok, name)
        for args in ("", " ", "null", []):
            self.assertNotEqual("bad_params", channel.call("get_state", args).status, repr(args))

    def test_first_time_and_every_time(self):
        asks = guard.Asks()
        channel = self.connected(asks=asks)
        got = channel.call("pick_egg", {"region": "新芽山谷"})
        self.assertEqual((False, "need_user"), (got.ok, got.status))
        self.assertEqual([], self.did)
        asks.approve(asks.waiting()[0].id)
        for _ in range(2):
            self.assertTrue(channel.call("pick_egg", {"region": "新芽山谷"}).ok)
        self.assertEqual("need_user", channel.call("tidy_warehouse", {"what": "放生"}).status)
        asks.approve(asks.waiting()[0].id)
        self.assertEqual("need_user", channel.call("tidy_warehouse", {"what": "上锁"}).status)       # 点的是放生，不是上锁
        self.assertTrue(channel.call("tidy_warehouse", {"what": "放生"}).ok)
        self.assertEqual("need_user", channel.call("tidy_warehouse", {"what": "放生"}).status)

    def test_stop_beats_something_that_is_about_to_start(self):
        """护栏要先看一眼画面，得花点时间。这时喊了停，原来那件就不能再动手。"""
        looking, go_on = threading.Event(), threading.Event()

        def slow_look():
            looking.set()
            go_on.wait(5)
            return guard.Now(consent=True, playing=False, look=world())
        channel, got = self.connected(now=slow_look), []
        thread = threading.Thread(target=lambda: got.append(channel.call("go_to", {"place": "甲"})))
        thread.start()
        self.assertTrue(looking.wait(5))
        self.assertTrue(channel.call("stop").ok)
        go_on.set()
        thread.join(5)
        self.assertEqual("refused", got[0].status)
        self.assertIn("叫停", got[0].text)
        self.assertEqual([("stop", {})], self.did)

    def test_stop_while_it_is_starting_stops_it_again(self):
        """停在前、动在后，等于没停。"""
        started, go_on = threading.Event(), threading.Event()

        def start(**_):
            started.set()
            go_on.wait(5)
            self.did.append(("go_to", {}))
        channel = self.connected()
        channel.actions["go_to"] = start
        thread = threading.Thread(target=channel.call, args=("go_to", {"place": "甲"}))
        thread.start()
        self.assertTrue(started.wait(5))
        channel.call("stop")
        go_on.set()
        thread.join(5)
        self.assertEqual(["stop", "go_to", "stop"], [name for name, _ in self.did])

    def test_one_action_at_a_time(self):
        """没等到回话的模型会再调一次。同一件事不能两头一起做。"""
        started, go_on = threading.Event(), threading.Event()

        def start(**_):
            self.did.append("去")
            started.set()
            go_on.wait(5)
        channel = self.connected()
        channel.actions["go_to"] = start
        thread = threading.Thread(target=channel.call, args=("go_to", {"place": "甲"}))
        thread.start()
        self.assertTrue(started.wait(5))
        got = channel.call("go_to", {"place": "甲"})
        self.assertEqual("busy", got.status)
        self.assertIn("stop", got.text)
        self.assertTrue(channel.call("stop").ok)
        go_on.set()
        thread.join(5)
        self.assertEqual(1, self.did.count("去"))
        self.assertTrue(channel.call("scan_here").ok)

    def test_stop_takes_back_unused_approvals(self):
        asks = guard.Asks()
        channel = self.connected(asks=asks)
        channel.call("capture")
        asks.approve(asks.waiting()[0].id)
        channel.call("stop")
        self.assertEqual("need_user", channel.call("capture").status)

    def test_refused_things_never_reach_the_user(self):
        asks = guard.Asks()
        self.connected(now=lambda: guard.Now(), asks=asks).call("capture")
        self.assertEqual([], asks.waiting())

    def test_menu_is_fine(self):
        now = guard.Now(consent=True, playing=False, look=look(MENU))
        self.assertTrue(self.connected(now=lambda: now).call("go_to", {"place": "甲"}).ok)

    def test_a_broken_action_is_reported_without_details(self):
        def broken(**_):
            raise RuntimeError(r"H:\某个路径 sk-0123456789abcdef")
        channel = self.connected()
        channel.actions["go_to"] = broken
        with self.assertLogs(t.logger, "ERROR"):
            got = channel.call("go_to", {"place": "甲"})
        self.assertEqual((False, "broken"), (got.ok, got.status))
        self.assertNotIn("路径", got.text)
        self.assertIn("说不准做到哪了", got.text)                            # 可能做了一半，不能说「没做成」
        self.assertNotIn("说不准", self.broken_lookup().text)

    def broken_lookup(self):
        def broken(desk, **_):
            raise RuntimeError("坏了")
        with patch.dict(t.TOOLS, {"lookup": replace(t.TOOLS["lookup"], run=broken)}), self.assertLogs(t.logger, "ERROR"):
            return self.channel().call("lookup", {"name": "甲"})

    def test_whatever_an_action_returns_there_is_an_answer(self):
        book = audit.Audit(self.root / "动作账本")
        for given, ok, text in ((None, True, "做了。"), ("飞过去了", True, "飞过去了"), ({"ok": True}, True, "做了。"), ({}, False, "没说清楚"),
                                ({"ok": False, "summary": "没找到地方", "data": None, "next": None}, False, "没找到地方"), (5, True, "5")):
            channel = self.channel(actions={"stop": lambda: given}, audit=book)
            got = channel.call("stop")
            self.assertEqual((ok, True), (got.ok, text in got.text), (given, got))
        self.assertEqual(6, len(book.rows(99)))


class ChannelTests(Room):
    def test_unknown_tool(self):
        got = self.channel().call("look_up", {"name": "甲"})
        self.assertEqual((False, "no_tool"), (got.ok, got.status))
        self.assertIn("lookup", got.text)
        self.assertLessEqual(len(got.text), t.LIMIT)
        for odd in (None, 5, "", "长" * 5000, {"a": 1}):
            self.assertEqual("no_tool", self.channel().call(odd).status)
        self.assertTrue(self.channel().call("查资料", {"name": "阿甲"}).ok)       # 写中文名也认

    def test_arguments_may_be_json_text(self):
        self.assertTrue(self.channel().call("lookup", '{"name": "阿甲"}').ok)     # 有的模型接口给的就是一段文字
        for odd in ("不是 JSON", "[1]", 5, ["阿甲"], "[" * 100000):
            got = self.channel().call("lookup", odd)
            self.assertEqual((False, "bad_params"), (got.ok, got.status))
            self.assertIn("lookup(name=", got.text)

    def test_hints_are_ready_to_call(self):
        got = self.ask("lookup", name="团团兽")
        self.assertIn("接下来可以：", got.text)
        self.assertGreaterEqual(len(calls_in(got.text)), 2)
        self.assertEqual(calls_in(got.text), calls_in("；".join(got.next)))

    def test_long_answers_are_cut(self):
        long = lambda desk, **_: knowledge.reply(True, "很长的话，" * 500, {"status": "found"}, ['lookup("甲")'] * 9)
        with patch.dict(t.TOOLS, {"lookup": replace(t.TOOLS["lookup"], run=long)}):
            self.assertLessEqual(len(self.channel().call("lookup", {"name": "甲"}).text), t.LIMIT)
            for more in (True, "true", "是"):                              # 写成文字的「是」也要放宽
                self.assertTrue(t.LIMIT < len(self.channel().call("lookup", {"name": "甲", "more": more}).text) <= t.MORE)

    def test_a_broken_lookup_is_reported(self):
        def broken(desk, **_):
            raise KeyError("内部细节")
        with patch.dict(t.TOOLS, {"lookup": replace(t.TOOLS["lookup"], run=broken)}), self.assertLogs(t.logger, "ERROR"):
            got = self.channel().call("lookup", {"name": "甲"})
        self.assertEqual((False, "broken"), (got.ok, got.status))
        self.assertNotIn("内部细节", got.text)

    def test_every_call_is_written_down(self):
        book = audit.Audit(self.root / "账本")
        channel = self.channel(audit=book)
        channel.call("lookup", {"name": "阿甲"}, "小助手")
        channel.call("go_to", {"place": "甲"}, "小助手")
        channel.call("没有的工具", {}, "小助手")
        channel.call("lookup", {}, "小助手")
        rows = book.rows(10)
        self.assertEqual(["found", "not_ready", "no_tool", "bad_params"], [row["status"] for row in rows])
        self.assertEqual(["查资料", "去某个地方", "", "查资料"], [row["title"] for row in rows])
        self.assertIn("小助手 用了「查资料」：阿甲。有结果。", book.tell())

    def test_a_runaway_caller_is_slowed_down_and_not_all_written(self):
        book = audit.Audit(self.root / "刷屏账本")
        channel = self.channel(audit=book)
        with patch.dict(t.TOOLS, {"lookup": replace(t.TOOLS["lookup"], run=lambda desk, **_: knowledge.reply(True, "好"))}):
            got = [channel.call("lookup", {"name": "甲"}) for _ in range(guard.CALLS[0] + 30)]
        self.assertEqual(guard.CALLS[0], sum(g.ok for g in got))
        self.assertEqual("busy", got[-1].status)
        self.assertIn("太快", got[-1].text)
        self.assertEqual(guard.CALLS[0] + 1, len(book.rows(1000)))

    def test_slow_queries_take_turns(self):
        running, most, lock = [0], [0], threading.Lock()

        def slow(desk, **_):
            with lock:
                running[0] += 1
                most[0] = max(most[0], running[0])
            time.sleep(.02)
            with lock:
                running[0] -= 1
            return knowledge.reply(True, "好", {"status": "found"})
        channel = self.channel()
        with patch.dict(t.TOOLS, {"unswept": replace(t.TOOLS["unswept"], run=slow)}):
            threads = [threading.Thread(target=channel.call, args=("unswept",)) for _ in range(5)]
            [x.start() for x in threads]
            [x.join() for x in threads]
        self.assertEqual(1, most[0])                                       # 正在飞的时候，别让几个查询一起抢处理器


def all_packs():
    """三份资料由不同的脚本生成，缺一份就有几句答不上。"""
    try:
        return knowledge.base() and battle_data.load() and home_data.load(home_data.from_file)
    except home_data.NoHomeData:
        return None


@unittest.skipUnless(all_packs(), "本机的资料不全")
class RealDataTests(unittest.TestCase):
    """每个只看的工具对着真资料各查一次。跑图记录和存档都指到临时文件夹，不碰正在写的。"""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        root = Path(folder.name)
        cls.channel = t.Channel(t.Desk(live=t.Live(lambda: seen()), roster=root / "无", box=root / "无", runs=root / "无", swept=root / "扫过"))

    def test_the_twenty_questions(self):
        may_be_empty = {"list_warehouse"}                                  # 还没读过仓库
        for ask, name, fill in QUESTIONS:
            with self.subTest(ask):
                got = self.channel.call(name, fill)
                self.assertLessEqual(len(got.text), t.LIMIT, got.text)
                self.assertNotIn(got.status, ("broken", "bad_params") if "mine" in fill or name != "suggest_team" else ("broken",), got.text)
                if got.status == "ambiguous":                              # 同名的既有敌人又有关卡：把两种都列出来让它挑，也算答上了
                    self.assertGreaterEqual(len(calls_in(got.text)), 2)
                elif name not in may_be_empty and not (name == "suggest_team" and "mine" not in fill):
                    self.assertTrue(got.ok, f"{ask}：{got.text}")
                for tool, _, given in calls_in(got.text):
                    self.assertEqual("", t.read_args(t.TOOLS[tool], given)[2], got.text)

    def test_every_example_in_the_table_works(self):
        """例子写在说明里，出错时也叫它「照这样写」，得真能查到东西。"""
        for tool in LOOKS:
            with self.subTest(tool.name):
                got = self.channel.call(tool.name, tool.fill)
                self.assertTrue(got.ok or tool.name in ("list_warehouse", "suggest_team"), got.text)       # 这两样要先有用户自己的清单
                self.assertNotIn("按最像的", got.text)

    def test_everyday_names_for_skills(self):
        """用户都说「某某的大招」，资料里写的是星决技。"""
        for said, real in (("大招", "星决技"), ("必杀技", "星决技"), ("小技能", "星鸣技"), ("切人技", "星携技")):
            self.assertIn(f"｜技能｜兰香子的{real}", self.channel.call("lookup", {"name": f"兰香子的{said}"}).text.splitlines()[0], said)
            self.assertTrue(self.channel.call("lookup", {"name": said}).ok, said)

    def test_nothing_paid_can_be_looked_up(self):
        for word in ("抽卡", "祈愿", "充值", "普罗米利亚游记", "飞信订约", "星石礼包", "观测一次"):
            for name in ("lookup", "where_to_find"):
                got = self.channel.call(name, {"name": word})
                for paid in ("概率公示", "¥", "￥", "礼包价", "观测一次", "豪华版"):
                    self.assertNotIn(paid, got.text.replace(word, ""), f"{word}：{got.text}")


if __name__ == "__main__":
    unittest.main()
