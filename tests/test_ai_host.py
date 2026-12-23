"""一问一答的主持：没同意就不发、只给查资料的工具、普通模型常犯的毛病、数字核对、上限、出错和叫停、试一下。

对方全是自己开在 127.0.0.1 上、照剧本说话的假服务，不联网；资料全是编的。口令是一串好认的假话，最后到处搜一遍。
"""
from dataclasses import replace
import json
import logging
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from src.kibo.ai import host as h
from src.kibo.ai import ledger, profile
from src.kibo.ai import providers as p
from src.kibo.channel import audit, guard, knowledge, tools, work
from src.kibo.channel.knowledge import reply
from tests import test_ai_profile, test_ai_providers
from tests.test_ai_providers import KEY, FakeAI, drip, fail, half, hang, say

NICK = test_ai_profile.NICK
ODDS = "石一每只出特殊的机会 0.405%，247 只出一只，九成把握要 28.39 小时。"
TEAM = "周常·沙怪（60 级），从 3 个角色里选：\n1. 阿扇、小旗、灯灯。主力低 5 级，伤害只剩 82%"
ASK = "石一多久能出一只特殊的？"
LOOK = [("special_odds", {"name": "石一"})]
FINE = "平均 247 只出一只，每只大约 0.4%。"


class Shelf(tools.Channel):
    """查什么都照剧本答，记下查过什么。"""

    def __init__(self, desk, answers=None, **more):
        super().__init__(desk, **more)
        self.answers, self.asked = {"special_odds": ODDS, "suggest_team": TEAM} | (answers or {}), []

    def call(self, name, args=None, who=""):
        self.asked.append((name, args))
        given = self.answers.get(name, "没有这样的资料。")
        return given if isinstance(given, tools.Reply) else tools.Reply(True, given, "found", {}, ())


class Talker:
    """不走网络的假对方，也照剧本说话。主持的道理和网络无关，这样试快得多；真的连接在 test_ai_providers 和 WIRE 是 True 的几组里试。"""
    url, closed = "http://127.0.0.1:1", False

    def __init__(self):
        self.script, self.seen = [], []

    def fetch(self, who, path, body, key, *, agreed, stop, seconds, ready=lambda: None):
        if agreed() is not True:
            raise p.Trouble(p.AGREE)
        if stop.on:
            raise p.Trouble(p.STOPPED)
        ready()
        self.seen.append(NS(path=path, headers={"Authorization": f"Bearer {key}"} if key else {}, raw=body.encode(), body=json.loads(body)))
        step = self.script.pop(0) if self.script else fail(500, "剧本用完了")
        code, said = step if isinstance(step, tuple) else (200, step)
        return code, said if isinstance(said, str) else json.dumps(said, ensure_ascii=False)


class Memo(ledger.Ledger):
    """记在内存里的账。怎么写文件在 test_ai_ledger 里试，这里图快。"""

    def __init__(self, folder):
        super().__init__(folder)
        self.kept, self.lines = {}, []

    def _days(self):
        return dict(self.kept)

    def _move(self, day, change):
        self.kept[day] = self.kept.get(day, ledger.Spent()) + change

    def _append(self, row, month):
        self.lines.append(json.dumps(row, ensure_ascii=False).encode())

    def rows(self, n=50):
        return ledger._merge(b"\n".join(self.lines), n)[::-1]


class Case(test_ai_providers.Case, test_ai_profile.Case):
    WIRE = True                 # 真的开一个假服务来连，账本真的写文件
    BUILD = True                # 每问一次都真的整理一遍资料。只试怎么说话的几组用同一份，省得反复读
    door = built = None         # 整组共用的那个假服务、那份资料

    @classmethod
    def setUpClass(cls):
        """假资料整组共用一份，没有哪一条会改它；账本、记录每条测试各用各的文件夹。"""
        super().setUpClass()
        folder = TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.shared = test_ai_profile.room(Path(folder.name))
        made = cls()
        made.desk, made.root = cls.shared, Path(folder.name)
        with patch.object(work, "GROWTH_FILE", made.root / "bag.json"):
            made.full()

    def setUp(self):
        test_ai_providers.Case.setUp(self)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.desk, self.ai, self.talker = Path(folder.name), self.shared, None, None
        self.enterContext(patch.object(p, "LOOP_S", .1))                # 没人听的端口，Windows 要拖满这么久
        self.live_here()
        self.book = (ledger.Ledger if self.WIRE else Memo)(self.root / "ai")
        if not self.BUILD:
            Case.built = Case.built or profile.build(self.desk)
            self.enterContext(patch.object(profile, "build", return_value=Case.built))
        self.key = self.enterContext(patch.object(h.secret_store, "load", return_value=None))
        self.shelf = Shelf(self.desk, audit=audit.Audit(self.root / "calls"))
        self.addCleanup(self.look_everywhere)

    def look_everywhere(self):
        self.assertNotIn(KEY.encode(), b"".join(getattr(self.book, "lines", ())), "口令进了账本")
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(KEY.encode(), path.read_bytes(), f"口令进了 {path.name}")

    def answers(self, *script):
        """换一份剧本。整组测试用同一个假服务，省得每问一次都开关一回。"""
        if self.talker is None and self.WIRE:
            if type(self).door is None:
                type(self).door = FakeAI()
                self.addClassCleanup(self.door.close)
            self.talker, self.door.over = self.door, threading.Event()
            self.addCleanup(self.door.over.set)
        elif self.talker is None:
            self.talker = Talker()
            self.enterContext(patch.object(h, "fetch", self.talker.fetch))
        self.ai = self.talker
        self.ai.script, self.ai.seen = list(script), []
        return self.ai

    def ask(self, *script, question=ASK, who=None, ai=None, agreed=None, **more):
        self.ai = ai or self.answers(*script)
        who = who or self.own(self.ai)
        got = h.ask(question, who, agreed=agreed or (lambda: self.agreed), ledger=self.book, channel=more.pop("channel", self.shelf), **more)
        self.assertNotIn(KEY, repr(got))
        self.assertRegex(got.text, r"\S")
        self.assertEqual(got.ok, not got.kind)
        self.no_threads_left()
        return got

    def failed(self, kind, got):
        self.assertEqual((False, kind), (got.ok, got.kind), got.text)
        self.assertNotRegex(got.text, r"\b[1-5]\d\d\b|[a-z]{3,}", "状态码和对方的原话不给用户看")
        return got

    def sent(self, n=-1):
        """第几回发过去的几条话。"""
        return self.ai.seen[n].body["messages"]


class AgreeTests(Case):
    def test_not_agreed_nothing_happens(self):
        """没同意：不查地址、不连、不读口令、不看资料、不记账。"""
        self.agreed = False
        ai = self.serve(say("好"))
        never = AssertionError("没同意，不该走到这里")
        for who in (self.own(ai), p.pick({"who": "local"}), p.pick({"who": "deepseek"})):
            with patch.object(p, "_Line", side_effect=never), patch.object(p.socket, "getaddrinfo", side_effect=never), patch.object(p.socket, "socket", side_effect=never), \
                    patch.object(h, "fetch", side_effect=never), patch.object(p, "fetch", side_effect=never), patch.object(h.profile, "build", side_effect=never):
                self.failed(p.AGREE, self.ask(who=who, ai=ai))
                self.assertEqual(p.AGREE, h.try_out(who, agreed=lambda: False, ledger=self.book).kind)
        self.key.assert_not_called()
        self.assertEqual([], ai.seen)
        self.assertEqual(ledger.Spent(), self.book.today())
        self.assertFalse((self.root / "ai").exists())

    def test_only_a_real_yes(self):
        for answer in (None, 1, "同意", NS()):
            self.failed(p.AGREE, self.ask(say("好"), agreed=lambda: answer))
            self.assertEqual([], self.ai.seen)

    def test_taken_back_halfway(self):
        """收回马上生效：下一回就不发了。"""
        got = self.ask(say(calls=LOOK), say(FINE), agreed=lambda: not self.ai.seen)
        self.failed(p.AGREE, got)
        self.assertEqual(1, len(self.ai.seen))
        self.assertNotIn("一个字都没有发", got.text, "前面已经发过一回了，不能这么说")
        self.assertIn("收回", got.text)


class TalkTests(Case):
    def test_question_tool_answer(self):
        got = self.ask(say(calls=LOOK), say(FINE), why="算几率")
        self.assertEqual((True, FINE, ()), (got.ok, got.text, got.doubts))
        self.assertEqual([("special_odds", {"name": "石一"})], self.shelf.asked)
        used, = got.used
        self.assertEqual(("special_odds", "算特殊奇波的机会", {"name": "石一"}, ODDS, True), (used.tool, used.title, used.args, used.text, used.ok))
        first, second = self.ai.seen
        self.assertEqual(["system", "user"], [m["role"] for m in first.body["messages"]])
        self.assertIn(ASK, first.body["messages"][1]["content"])
        self.assertIn("阿扇 60 级", first.body["messages"][1]["content"])
        self.assertEqual(["system", "user", "assistant", "tool"], [m["role"] for m in second.body["messages"]])
        self.assertEqual({"role": "tool", "tool_call_id": "c0", "content": ODDS}, second.body["messages"][-1], "查到的原样交回去")
        self.assertEqual("c0", second.body["messages"][2]["tool_calls"][0]["id"])
        self.assertEqual((1, 200, 40), tuple(got.spent)[:3])
        self.assertEqual((1, 200, 40), tuple(self.book.today())[:3])
        self.assertEqual(["算几率"] * 2, [row["why"] for row in self.book.rows()])
        self.assertEqual(first.raw.decode(), self.book.rows()[-1]["sent"], "记下来的和发出去的一个字不差")

    def test_the_tools_offered(self):
        """只给查资料的，还要去掉会说出人在哪、刚去过哪的。"""
        self.ask(say("好"))
        names = [row["function"]["name"] for row in self.ai.seen[0].body["tools"]]
        self.assertEqual({"lookup", "where_to_find", "special_odds", "world_tier", "suggest_team", "list_warehouse", "plan_home"}, set(names))
        self.assertEqual(tools.openai([tools.TOOLS[name] for name in names]), self.ai.seen[0].body["tools"])
        self.assertTrue(all(tools.TOOLS[name].risk == tools.LOOK for name in h.LOOKS))
        self.assertEqual(h.LOOKS, frozenset(h.SENDS), "每个工具会带出去什么，同意页要照着写")
        for name in ("get_state", "recent_events", "unswept"):
            self.assertNotIn(name, h.LOOKS)
            self.assertNotIn(name, self.sent()[0]["content"])

    def test_what_is_not_offered_cannot_be_used(self):
        for name in ("get_state", "unswept", "go_to", "tidy_warehouse", "stop"):
            with self.subTest(name):
                self.shelf.asked.clear()
                got = self.ask(say(calls=[(name, {})]), say("查不到。"))
                self.assertTrue(got.ok)
                self.assertEqual([], self.shelf.asked)
                self.assertIn("没有", self.sent()[-1]["content"])
                self.assertNotIn("get_state", self.sent()[-1]["content"].replace(f"「{name}」", ""))

    def test_actions_only_when_they_are_let_in(self):
        """口子留着：界面问过用户、把动作接好、写进 allow，才给。"""
        did = []
        channel = tools.Channel(self.desk, actions={"go_to": lambda **a: did.append(a) or reply(True, "出发了。"), "stop": lambda **a: None},
                                now=lambda: guard.Now(consent=True, playing=False, look=_world()))
        script = say(calls=[("go_to", {"place": "风车坡"})]), say("在路上了。")
        self.ask(*script, channel=channel)
        self.assertEqual([], did)
        self.assertNotIn("go_to", [row["function"]["name"] for row in self.ai.seen[0].body["tools"]])
        self.ask(*script, channel=channel, allow=h.LOOKS | {"go_to", "stop"})
        self.assertEqual([{"place": "风车坡"}], did)

    def test_an_action_can_be_asked_again_once_the_user_agrees(self):
        """要用户点头的动作，点完要用一模一样的参数再调一次才做。不能当成「刚查过」挡回去。"""
        did, channel = [], None

        def script():
            yield say(calls=[("pick_egg", {"region": "新芽山谷"})])
            channel.asks.approve(channel.asks.waiting()[0].id)
            yield say(calls=[("pick_egg", {"region": "新芽山谷"})])
            yield say("去捡了。")
        channel = tools.Channel(self.desk, actions={"pick_egg": lambda **a: did.append(a) or reply(True, "出发了。"), "stop": lambda **a: None},
                                now=lambda: guard.Now(consent=True, playing=False, look=_world()))
        steps = script()
        self.assertTrue(self.ask(*[lambda handler: handler.send(200, json.dumps(next(steps)))] * 3, channel=channel, allow=h.LOOKS | {"pick_egg", "stop"}).ok)
        self.assertEqual(1, len(did))

    def test_rules_for_doing_things_come_with_the_things(self):
        """只查资料的，开场白一个字不变。给了现场和动作，才多说怎么用：不然它会叫用户先回到大世界、没做成也说做了。"""
        self.ask(say("好"))
        self.assertEqual(h.RULES, self.sent()[0]["content"])
        channel = tools.Channel(self.desk, actions={"follow_route": lambda **a: None, "stop": lambda **a: None})
        self.ask(say("好"), channel=channel, allow=h.LOOKS | {"get_state", "follow_route", "stop"})
        self.assertEqual(h.RULES + h.HANDS, self.sent()[0]["content"])
        self.assertFalse([name for name in tools.TOOLS if name in h.HANDS])
        self.assertLess(len(h.HANDS), 320)
        who = self.own(self.ai)
        # go_to 这里没接上，不进工具表：两回只差这一段话
        more = h.estimate(ASK, who, channel=channel, allow=h.LOOKS | {"go_to"}).sent - h.estimate(ASK, who, channel=channel, allow=h.LOOKS).sent
        self.assertAlmostEqual(3 * ledger.words(h.HANDS), more, delta=6, msg="估价要把多说的这段算进去")
        self.assertNotRegex(h.HANDS, "哪一屏", "停在背包、对话里，跑图还不会自己关，别替它打包票")

    def test_the_state_is_told_without_coordinates(self):
        """状态的「标准」一档里写着坐标。坐标不发，可不能为了它把整段状态都扣下：默认就是这一档，一扣就等于什么也看不到。"""
        self.shelf.answers["get_state"] = "你在新芽山谷的迹影崖谷，唤雷遗迹传送点东边 120 米，坐标 124, -524，朝东北。没骑坐骑。"
        got = self.ask(say(calls=[("get_state", {})]), say("你在迹影崖谷，唤雷遗迹传送点东边 120 米。"), allow=h.LOOKS | {"get_state"}, channel=self.shelf)
        self.assertEqual((True, "", ()), (got.ok, got.note, got.doubts))
        self.assertEqual("你在新芽山谷的迹影崖谷，唤雷遗迹传送点东边 120 米，朝东北。没骑坐骑。", self.sent()[-1]["content"])

    def test_where_the_player_is_stays_here(self):
        """难度档不填地图时，工具会照人在哪张图来答，等于告诉对方你在哪。只查资料时不许带现场。"""
        live = NS(here=lambda: self.fail("不该问人在哪"), state=lambda: self.fail("不该看现场"))
        channel = tools.Channel(replace(self.desk, live=live))
        self.assertTrue(self.ask(say(calls=[("world_tier", {"level": 60})]), say("资料里没有。"), channel=channel).ok)

    def test_facts_the_software_worked_out(self):
        facts = "去刷这些副本：结晶 ×6（180 体力）"
        got = self.ask(say("刷 6 次，180 体力，9 天刷完。"), facts=facts, question="怎么刷？")
        self.assertEqual((True, 1, ("9",)), (got.ok, len(self.ai.seen), got.doubts[0][1]), "算好的就是依据：只有一处不对，标出来就行，不多花钱重问")
        got = self.ask(say("刷 6 次，180 体力。"), facts=facts, question="怎么刷？")
        self.assertEqual((True, ()), (got.ok, got.doubts))
        self.assertIn("×6（180 体力）", self.sent()[1]["content"])

    def test_its_own_channel(self):
        """界面什么都不给也能用：自己开一个只查资料的入口。"""
        with patch.object(h.audit, "Audit", return_value=self.shelf.audit):
            made = h._channel(None, h.LOOKS)
        self.assertIsNone(made.desk.live)
        self.assertIsNone(made.desk.home())

    def test_never_told_to_use_what_it_does_not_have(self):
        """软件里接着「去看一遍」。没读过角色时工具会教它去调，可这里没给它，照着调只会白错一次。"""
        channel = tools.Channel(test_ai_profile.room(self.root / "new"), actions={"look_over": lambda **a: self.fail("不该动手"), "stop": lambda **a: None})
        self.assertTrue(self.ask(say(calls=[("suggest_team", {"stage": "电线杆子"})]), say("还不知道你有哪些角色。"), channel=channel).ok)
        self.assertIn("还不知道用户有哪些角色", self.sent()[-1]["content"])
        self.assertNotIn("look_over", self.sent()[-1]["content"])
        self.assertEqual(("look_over", "stop"), channel.desk.actions, "软件自己那个入口不能动")

    def test_the_home_stays_here(self):
        """家园里有哪些建筑、谁在哪个岗位，同意页的「会发」里没有写，就不能发。"""
        channel = tools.Channel(replace(self.desk, home=lambda: self.fail("不该看家园")))
        got = self.ask(say(calls=[("plan_home", {})]), say("还没读过。"), channel=channel)
        self.assertTrue(got.ok)

    def test_every_tool_use_is_in_the_audit(self):
        channel = tools.Channel(self.desk, audit=self.shelf.audit)
        self.ask(say(calls=[("list_warehouse", {})]), say("看过了。"), channel=channel)
        row, = channel.audit.rows(9)
        self.assertEqual(("list_warehouse", "用户接的 AI"), (row["tool"], row["who"]))

    def test_what_the_user_reads_under_the_answer(self):
        """「依据」是给人看的：工具名、参数名、文件名都去掉。给模型的还是原样。"""
        raw = ("水灵仔：能打的群落 9 处…（还有，加 more=true 看）\n要算那一档就填 level。先问一座建筑也行，比如 plan_home(place=\"工作台\")。怪 1–50 级。\n"
               "接下来可以：special_odds(name=\"水灵仔\")；lookup(name=\"甲\", more=true)")
        self.shelf.answers["special_odds"] = raw
        got = self.ask(say(calls=LOOK), say("能打的有 9 处。"))
        self.assertEqual(raw, self.sent()[-1]["content"])
        self.assertNotRegex(got.used[0].text, r"[a-z_]{3,}|接下来")
        for kept in ("能打的群落 9 处", "怪 1–50 级"):
            self.assertIn(kept, got.used[0].text)
        for text, want in ((knowledge.NO_DATA, "本机没有这份资料：没有资料库，这些都查不了。"), ("这台电脑上没有家园的资料，算不了派谁。别凭印象回答。", "这台电脑上没有家园的资料，算不了派谁。"),
                           ("用户的清单还没有。没有清单，就别猜他有什么。", "用户的清单还没有。")):
            self.shelf.answers["special_odds"] = tools.Reply(False, text, "no_data", {}, ())
            self.assertEqual(want, self.ask(say(calls=LOOK), say("没有资料。")).used[0].text, "叮嘱模型的话不给用户看")

    def test_tool_names_in_the_answer_become_words(self):
        got = self.ask(say(calls=LOOK), say("我用 special_odds 查过了，平均 247 只出一只。"))
        self.assertEqual("我用「算特殊奇波的机会」查过了，平均 247 只出一只。", got.text)


def _world():
    from tests.test_channel_guard import world
    return world()


class LeakTests(Case):
    """往外发的每一段话都过一遍，有不能发的就一个字都不发。"""
    WIRE = False

    def test_private_words_in_the_question_or_the_facts(self):
        for more in ({"question": f"{NICK}该给谁带？"}, {"question": "日志在 C:\\Users\\yamada\\x 里"}, {"question": "我的 UID 是 123456789"}, {"facts": "玩家 yamada 的计划"}):
            with self.subTest(more):
                self.failed(h.LEAK, self.ask(say("好"), **more))
                self.assertEqual([], self.ai.seen)
        self.assertEqual(0, self.book.today().times)

    def test_private_words_in_what_a_tool_found(self):
        """整段不给对方看，话接着说：不能因为一样查坏了，整个问题就黄了。"""
        self.shelf.answers["list_warehouse"] = f"仓库里有{NICK}，60 级。"
        got = self.ask(say(calls=[("list_warehouse", {})]), say("看不到仓库。"))
        self.assertTrue(got.ok)
        self.assertIn("没有给它看", got.note)
        self.assertNotIn(NICK, "".join(seen.raw.decode() for seen in self.ai.seen))

    def test_the_players_own_name_in_the_hand_filled_list(self):
        """主角在游戏里显示的是玩家自己的名字，用户会照着写进名单。配队工具会念出来。"""
        mine = self.root / "roster.json"
        mine.write_text(json.dumps({"characters": [{"id": 1}, {"id": 2}, {"id": 3}, {"name": "清水小号", "level": 60}]}), "utf-8")
        got = self.ask(say(calls=[("suggest_team", {"stage": "木桩大会"})]), say("看过了。"), channel=tools.Channel(replace(self.desk, roster=mine)))
        self.assertTrue(got.ok and got.used[0].ok, got.used)
        self.assertIn("没认出角色「某某」", self.sent()[-1]["content"])
        self.assertNotIn("清水小号", "".join(seen.raw.decode() for seen in self.ai.seen))

    def test_a_field_that_should_not_be_there(self):
        with patch.object(profile, "_heroes", return_value=[{"name": "阿扇", "uid": "123456789"}]):
            self.failed(h.LEAK, self.ask(say("好")))
        self.assertEqual([], self.ai.seen)

    def test_nothing_private_in_what_was_sent(self):
        self.ask(say(calls=[("list_warehouse", {"show": "总览"})]), say("看过了。"), channel=tools.Channel(self.desk))
        whole = "".join(seen.raw.decode() + str(seen.headers) for seen in self.ai.seen)
        for word in (NICK, test_ai_profile.OTHER_NICK, "yamada", "shimizu", "山田太郎", str(self.root), "image_url", "base64"):
            self.assertNotIn(word, whole)


class KeyTests(Case):
    def setUp(self):
        super().setUp()
        self.key.return_value = KEY

    def test_the_key_is_only_in_the_header(self):
        self.ask(say(calls=LOOK), say(FINE))
        for seen in self.ai.seen:
            self.assertEqual(f"Bearer {KEY}", seen.headers["Authorization"])
            self.assertNotIn(KEY.encode(), seen.raw)
        self.key.assert_called_with(f"ai/{self.own(self.ai).id}")

    def test_the_other_side_says_it_back(self):
        """有的家报错时把口令整个念一遍；用户也可能把它贴进问题里。"""
        got = self.ask(say(f"你的口令是 {KEY}。"), question=f"我的口令是 {KEY}，对吗？")
        self.assertIn("（口令）", got.text)
        self.assertNotIn(KEY.encode(), self.ai.seen[0].raw)
        self.failed(p.KEY, self.ask(fail(401, f"Incorrect API key provided: {KEY}")))
        self.failed(p.KEY, self.ask(fail(400, f"Invalid API key {KEY}", param=KEY)))
        self.ask(say(calls=[("lookup", {"name": KEY})]), say("好。"))
        self.assertNotIn(KEY, repr(self.shelf.asked))

    def test_a_made_up_short_key_does_not_break_what_is_sent(self):
        """自己电脑上的模型常随便填个口令，比如 1、ollama。照着去换，会把整段 JSON 换坏。"""
        for key in ("1", "ollama", "0"):
            self.key.return_value = key
            got = self.ask(say(calls=LOOK), say(FINE), who=replace(self.own(self.answers()), model="ollama/1"))
            self.assertEqual((True, FINE), (got.ok, got.text))
            self.assertEqual("ollama/1", self.ai.seen[0].body["model"])

    def test_a_made_up_key_that_is_part_of_the_model_name(self):
        self.key.return_value = "deepseek"
        self.ask(say("好。"), who=replace(self.own(self.answers()), model="deepseek-r1:8b"))
        self.assertEqual("deepseek-r1:8b", self.ai.seen[0].body["model"])

    def test_the_key_pasted_into_the_model_box_too(self):
        self.failed(p.MODEL, self.ask(fail(404, "model not found"), who=replace(self.own(self.answers()), model=KEY)))
        self.assertEqual("（口令）", self.ai.seen[0].body["model"])
        self.assertEqual("（口令）", self.book.rows()[0]["model"])

    def test_the_key_spelled_out_in_code(self):
        """回话里把口令写成 \\u0073k-… 这样，读出来还是口令。"""
        whole = json.dumps(say(f"你的口令是 {KEY}。"), ensure_ascii=False).replace(KEY, "".join(f"\\u{ord(c):04x}" for c in KEY))
        self.assertEqual("你的口令是 （口令）。", self.ask((200, whole)).text)

    def test_a_key_with_odd_letters(self):
        self.key.return_value = key = 'sk-"quoted\\key"-0123456789'
        got = self.ask(say(f"你的口令是 {key}。"), question=f"我的口令是 {key}，对吗？")
        for text in (got.text, self.sent()[1]["content"], *(row["got"] + row["sent"] for row in self.book.rows())):
            self.assertNotIn(key, text)
            self.assertNotIn(json.dumps(key)[1:-1], text)

    def test_no_key_saved(self):
        self.key.return_value = None
        with patch.object(p, "_Line", side_effect=AssertionError("不该连")):
            got = self.failed(p.KEY, self.ask(who=p.pick({"who": "deepseek"}), ai=self.serve()))
        self.assertIn("还没有存口令", got.text)
        self.assertEqual(0, self.book.today().times)


class WeakModelTests(Case):
    """普通模型常犯的毛病。"""
    WIRE = BUILD = False

    def went_through(self, *script, asked=None, **more):
        got = self.ask(*script, **more)
        self.assertEqual((True, FINE), (got.ok, got.text), got.text)
        self.assertEqual(asked or [("special_odds", {"name": "石一"})], self.shelf.asked)
        return got

    def test_tool_call_written_in_the_text(self):
        self.book.day_times = 999
        for text in ('{"tool": "special_odds", "args": {"name": "石一"}}', '好的，我先查一下。\n```json\n{"name": "special_odds", "arguments": {"name": "石一"}}\n```',
                     '<tool_call>\n{"name": "special_odds", "arguments": "{\\"name\\": \\"石一\\"}"}\n</tool_call>', '[{"function": {"name": "special_odds", "arguments": {"name": "石一"}}}]',
                     '<think>要查几率</think>{"tool": "special_odds", "name": "石一"}', 'special_odds(name="石一")', '```python\n[special_odds("石一")]\n```',
                     "<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>special_odds\n```json\n{\"name\": \"石一\"}\n```<｜tool▁call▁end｜>",
                     '<｜tool▁call▁begin｜>special_odds<｜tool▁sep｜>{"name": "石一"}<｜tool▁call▁end｜>',
                     '<｜DSML｜function_calls>\n<｜DSML｜invoke name="special_odds">\n<｜DSML｜parameter name="name" string="true">石一</｜DSML｜parameter>\n</｜DSML｜invoke>\n</｜DSML｜function_calls>',
                     '<function=special_odds>{"name": "石一"}</function>', "<tool_call>\n<function=special_odds>\n<parameter=name>\n石一\n</parameter>\n</function>\n</tool_call>",
                     '<tool_call>special_odds\n<arg_key>name</arg_key>\n<arg_value>石一</arg_value>\n</tool_call>',
                     '<|channel|>commentary to=functions.special_odds <|constrain|>json<|message|>{"name": "石一"}', '[TOOL_CALLS]special_odds[ARGS]{"name": "石一"}',
                     '[TOOL_CALLS][{"name": "special_odds", "arguments": {"name": "石一"}}]', '好的，我先查一下。\n\nspecial_odds(name="石一")', '`special_odds(name="石一")`',
                     '<tool_call>\n{"name": "special_odds", "arguments": {"name": "石一"}\n</tool_call>', '```json\n{"tool": "special_odds", "args": {"name": "石一"}\n```\n请稍等。',
                     'Thought: 先查。\nAction: special_odds\nAction Input: {"name": "石一"}', '{"tool": "special_odds", "args": {"name": "石一"', "{'tool': 'special_odds', 'args': {'name': '石一'}}",
                     '```tool_code\nprint(special_odds(name="石一"))\n```', 'print(default_api.special_odds(name="石一"))', '工具：special_odds\n参数：{"name": "石一"}', '<special_odds>{"name": "石一"}</special_odds>',
                     '<tool_use>\n<name>special_odds</name>\n<arguments>{"name": "石一"}</arguments>\n</tool_use>', '{"tool_calls": [{"function": {"name": "special_odds", "arguments": "{\\"name\\": \\"石一\\"}"}}]}',
                     '[TOOL_CALLS]special_odds{"name": "石一"}', '<function=special_odds>{"name": "石一"</function>'):
            with self.subTest(text):
                self.shelf.asked.clear()
                self.went_through(say(text), say(FINE))
                last = self.sent()[-1]
                self.assertEqual("user", last["role"], "它没按格式来，结果就当一句话说给它")
                self.assertIn(ODDS, last["content"])
                self.shelf.asked.clear()
                self.went_through(say(text), say(text), say(FINE))              # 又写一遍：剩下的「工具：」「请稍等」不能当成回答

    def test_a_plain_answer_is_not_a_tool_call(self):
        for text in ("先用 special_odds 查过了，没有结果。", "队伍：{阿扇、小旗}", '{"队伍": ["阿扇", "小旗"]} 这一队最合适。', "可以再问我 lookup(name=\"石一\") 查到的东西。"):
            self.assertEqual(([], text), h.written(text), text)

    def test_the_whole_of_the_arguments_is_read(self):
        """参数里还套着一层的，不能读到第一个右括号就停：少了后半截，就照着错的去查了。"""
        args = '{"a": {"b": 1}, "name": "石一"}'
        for text in (f"<｜tool▁call▁begin｜>function<｜tool▁sep｜>special_odds\n```json\n{args}\n```<｜tool▁call▁end｜>", f"[TOOL_CALLS]special_odds[ARGS]{args}", f"special_odds {args}",
                     f"<|channel|>commentary to=functions.special_odds <|constrain|>json<|message|>{args}<|call|>", f"Action: special_odds\nAction Input: {args}"):
            (name, got), = h.written(text)[0]
            self.assertEqual(("special_odds", json.loads(args)), (name, h.mend(got)), text)
            self.assertEqual("", h.written(text)[1], "剩下的记号不是话")

    def test_a_tool_name_in_front_of_a_sentence_is_not_a_call(self):
        text = '我用 lookup 查过了，队伍是 {"主力": "阿扇"}。'
        self.assertEqual(([], text), h.written(text))

    def test_several_calls_in_one_piece_of_text(self):
        both = [("special_odds", {"name": "石一"}), ("lookup", {"name": "石一"})]
        for text in ('[special_odds(name="石一"), lookup(name="石一")]', 'special_odds(name="石一")\nlookup(name="石一")', 'special_odds(name="石一"); lookup("石一")',
                     '{"tool": "special_odds", "args": {"name": "石一"}}\n{"tool": "lookup", "args": {"name": "石一"}}', '[TOOL_CALLS]special_odds[ARGS]{"name": "石一"}[TOOL_CALLS]lookup[ARGS]{"name": "石一"}',
                     '<invoke name="special_odds">\n<parameter name="name">石一</parameter>\n</invoke>\n<invoke name="lookup">\n<parameter name="name">石一</parameter>\n</invoke>'):
            with self.subTest(text):
                self.shelf.asked.clear()
                self.went_through(say(text), say(FINE), asked=both)

    def test_a_written_call_too_broken_to_read(self):
        """引号没转义：读不出来也要告诉它哪里不对，不能把那串原文给用户看。"""
        self.went_through(say('{"tool": "special_odds", "args": {"name": "石"一"}}'), say(calls=LOOK), say(FINE))
        self.assertIn("照这样写", self.sent(1)[-1]["content"])

    def test_scraps_of_a_call_are_never_an_answer(self):
        for text in ("<tool_call>\n看不懂的一段\n</tool_call>", "<|channel|>final<|message|>", "special_odds(name=石一", "我来调用 special_odds(name=石一)", "[TOOL_CALLS] 啊"):
            with self.subTest(text):
                self.shelf.asked.clear()
                self.went_through(say(text), say(calls=LOOK), say(FINE))
                self.failed(p.FORMAT, self.ask(say(text), say(text), say(FINE)))

    def test_an_offer_is_not_an_order(self):
        """动手的事，夹在一句话里是在问用户要不要，不能真去做。单独一行才算。"""
        did = []
        channel = tools.Channel(self.desk, actions={"go_to": lambda **a: did.append(a) or reply(True, "出发了。"), "stop": lambda **a: None},
                                now=lambda: guard.Now(consent=True, playing=False, look=_world()))
        call = '{"tool": "go_to", "args": {"place": "风车坡"}}'
        got = self.ask(say(f"我可以直接带你过去：{call}，要现在出发吗？"), channel=channel, allow=h.LOOKS | {"go_to", "stop"})
        self.assertEqual(([], "我可以直接带你过去，要现在出发吗？"), (did, got.text))
        self.assertTrue(self.ask(say(call), say("在路上了。"), channel=channel, allow=h.LOOKS | {"go_to", "stop"}).ok)
        self.assertEqual(1, len(did))

    def test_the_answer_is_there_beside_an_old_call(self):
        """查过了还把那行 JSON 又写一遍，下面跟着答案：要的就是答案。"""
        call = '{"tool": "special_odds", "args": {"name": "石一"}}'
        self.went_through(say(call), say(f"{call}\n{FINE}"))
        self.assertEqual(2, len(self.ai.seen))

    def test_only_says_it_will_look(self):
        for text in ("好的，我先帮你查一下石一的几率，请稍等。", "让我看一下资料。", "稍等，我去查查。"):
            with self.subTest(text):
                self.shelf.asked.clear()
                self.went_through(say(text), say(calls=LOOK), say(FINE))
        for text in ("先看一下仓库里有没有石一，没有就去抓。", "我帮你查过了，没有找到。", "我先看了一下，仓库里没有石一。", "我再看了看，还是没有。", "我想你应该先找石一。", "稍等一会儿再去，怪会刷新。"):
            self.assertEqual(text, self.ask(say(text)).text, "这是回答，不是拖着不查")

    def test_stops_at_a_colon(self):
        """「下面是队伍：」然后什么都没有，不是回答。"""
        self.went_through(say("好的，下面是给你排的队伍："), say(calls=LOOK), say(FINE))

    def test_final_answer(self):
        """有的模型学过「Thought、Final Answer」那一套，只要后一截。"""
        self.assertEqual("没有查到。", self.ask(say("Thought: 都查过了。\nFinal Answer: 没有查到。")).text)

    def test_not_one_word_of_chinese(self):
        """回答是给中国玩家看的，规矩里也写了用中文。"""
        self.went_through(say("Let me check the odds first."), say(calls=LOOK), say(FINE))

    def test_dawdling_forgiven_once_it_has_looked(self):
        """先拖了一句，后来查对了，再回一次空的还有机会。"""
        self.went_through(say("稍等，我去查查。"), say(calls=LOOK), say(""), say(FINE))

    def test_broken_arguments_are_mended(self):
        for text in ('{"name": "石一"', "{'name': '石一'}", '{"name": "石一",}', '{name: "石一"}', '{“name”：“石一”}', '```json\n{"name": "石一"}\n```', '"{\\"name\\": \\"石一\\"}"',
                     '{"name": "石一"}}', '{"name": "石一', '好的 {"name": "石一"} 就这样', '{"name": "石一", "family": None}'):
            with self.subTest(text):
                self.shelf.asked.clear()
                got = self.ask(say(calls=[("special_odds", text)]), say(FINE))
                self.assertTrue(got.ok)
                self.assertEqual("石一", self.shelf.asked[0][1]["name"])
                echo = self.sent()[2]["tool_calls"][0]["function"]["arguments"]
                self.assertEqual("石一", json.loads(echo)["name"], "写坏的 JSON 不能原样还回去，有的家会因为它整个报错")

    def test_hopeless_arguments_one_more_chance(self):
        bad = say(calls=[("special_odds", "石一啊石一")])
        self.went_through(bad, say(calls=LOOK), say(FINE))
        self.assertIn("照这样写", self.sent(1)[-1]["content"])
        self.shelf.asked.clear()
        self.failed(p.FORMAT, self.ask(bad, bad, say(FINE)))
        self.assertEqual([], self.shelf.asked)

    def test_wrong_arguments_one_more_chance(self):
        """参数不合要求：工具会说清哪里不对，让它改一次。"""
        channel, bad = tools.Channel(self.desk), say(calls=[("list_warehouse", {"show": "随便看看"})])
        got = self.ask(bad, say(calls=[("list_warehouse", {"show": "总览"})]), say("看过了。"), channel=channel)
        self.assertEqual((True, 1), (got.ok, len(got.used)))
        self.assertIn("只能填", self.sent(1)[-1]["content"])
        self.failed(p.FORMAT, self.ask(bad, bad, say("看过了。"), channel=channel))

    def test_a_mistake_long_forgiven(self):
        """改对过一次，后面再错还有一次机会。"""
        bad = say(calls=[("special_odds", "啊")])
        self.went_through(bad, say(calls=LOOK), bad, say(calls=[("suggest_team", {"stage": "沙怪"})]), say(FINE), asked=[*LOOK, ("suggest_team", {"stage": "沙怪"})])

    def test_tools_that_do_not_exist(self):
        made_up = say(calls=[("calculate_probability", {"x": 1})])
        self.went_through(made_up, say(calls=LOOK), say(FINE))
        said = self.sent(1)[-1]["content"]
        self.assertIn("没有「calculate_probability」", said)
        self.assertIn("special_odds", said)
        self.failed(p.FORMAT, self.ask(made_up, made_up, say(FINE)))

    def test_the_same_thing_again_and_again(self):
        """查过的不再查，告诉它一声；还要查，就不给工具了，让它直接答。"""
        same = say(calls=LOOK)
        self.went_through(same, same, same, say(FINE))
        self.assertIn("刚查过", self.sent(2)[-1]["content"])
        self.assertNotIn("tools", self.ai.seen[3].body)
        self.shelf.asked.clear()
        self.failed(p.FORMAT, self.ask(*[same] * 9))
        self.assertLessEqual(len(self.ai.seen), 5)

    def test_the_same_thing_several_times_in_one_message(self):
        """一条里写了三遍，只算提醒过一次：结果它还没看到，不能就把工具收走。"""
        team = ("suggest_team", {"stage": "沙怪"})
        self.went_through(say(calls=LOOK * 3), say(calls=[team]), say(FINE), asked=[*LOOK, team])

    def test_an_old_one_beside_a_new_one_is_not_going_in_circles(self):
        """每次都把查过的又带上，可也查了新的：在往前走，不能把工具收走。"""
        more = [("lookup", {"name": f"东西{n}"}) for n in range(3)]
        self.went_through(say(calls=LOOK), *[say(calls=[*LOOK, one]) for one in more], say(FINE), asked=[*LOOK, *more])

    def test_it_only_says_it_will_start(self):
        """2026-12-23 考 gpt-6-luna：「现在开始蹲水灵仔」，一样工具都没用。提醒它一次；还是只说不做，就照它说的给用户看。"""
        did = []
        channel = tools.Channel(self.desk, actions={"go_to": lambda **a: did.append(a) or reply(True, "出发了。"), "stop": lambda **a: None}, now=lambda: guard.Now(consent=True, playing=False, look=_world()))
        more = dict(channel=channel, allow=h.LOOKS | {"go_to", "stop"})
        go = say(calls=[("go_to", {"place": "唤雷遗迹"})])
        self.assertTrue(self.ask(say("好的，现在开始去唤雷遗迹。"), go, say("出发了，过会儿再来问我。"), **more).ok)
        self.assertIn(h.ONLY_SAID, json.dumps(self.sent(), ensure_ascii=False).replace("\\n", "\n"))
        self.assertEqual(1, len(did))
        self.assertEqual("现在开始去唤雷遗迹。", self.ask(say("现在开始去唤雷遗迹。"), say("现在开始去唤雷遗迹。"), **more).text)
        talk = NS(offer={"go_to": tools.TOOLS["go_to"]}, used=[])
        for fine in ("这件事我现在还不能替你开始刷。", "要不要现在开始去？", "它正在接着跑。", "等你点了头，我再开始去。"):
            self.assertFalse(h._Talk._only_said(talk, fine), fine)
        for empty in ("我现在开始蹲水灵仔，遇到特殊的会停下来叫你", "先查几率，再开始蹲守。", "好，这就去。", "我帮你捡蛋。"):
            self.assertTrue(h._Talk._only_said(talk, empty), empty)
        talk.offer = {"lookup": tools.TOOLS["lookup"]}
        self.assertFalse(h._Talk._only_said(talk, "现在开始刷就行。"), "没给它动手的工具，不用提醒")

    def test_wrong_numbers_after_the_tools_are_gone(self):
        """工具收走了，轮数还有：数字不对，还是要让它重来一次。"""
        same = say(calls=LOOK)
        self.went_through(same, same, same, say("大概 500 只出一只，要 80 小时。"), say(FINE))

    def test_no_user_turn_right_after_a_tool(self):
        """有的模型（Mistral 那一系）不许工具结果后面直接跟用户说话，会整个报错。要叮嘱的写到最前面那条里。"""
        same = say(calls=LOOK)
        self.went_through(same, same, same, say(FINE))
        roles = [m["role"] for m in self.sent()]
        self.assertNotIn(("tool", "user"), list(zip(roles, roles[1:])))
        self.assertIn(h.WRAP, self.sent()[0]["content"])
        self.shelf.asked.clear()
        self.went_through(same, say(""), say(FINE))
        self.assertIn(h.EMPTY, self.sent()[0]["content"])
        self.assertNotIn(h.WRAP, self.sent()[0]["content"])

    def test_cut_off_in_the_middle_of_a_call(self):
        """话说到一半被截断，参数也只有一半：「水灵仔」只写了「水灵」，不能就照着去查。"""
        self.went_through(say(calls=[("special_odds", '{"name": "石')], finish="length"), say(calls=LOOK), say(FINE))
        self.shelf.asked.clear()
        self.went_through(say(calls=LOOK, finish="length"), say(FINE))

    def test_no_people_yet_is_not_a_mistake_in_the_call(self):
        """还没读过角色时，配队工具也说「参数」不够。模型没写错，不能怪它不会用。"""
        desk = test_ai_profile.room(self.root / "new")
        got = self.ask(say(calls=[("suggest_team", {"stage": "电线杆子"})]), say(calls=[("suggest_team", {"stage": "一堆木桩"})]), say("还不知道你有哪些角色。"), channel=tools.Channel(desk))
        self.assertEqual((True, "还不知道你有哪些角色。"), (got.ok, got.text))

    def test_arguments_that_only_python_can_read(self):
        """花括号里直接写名字，Python 当成集合，JSON 写不出来。"""
        for bad in ('{"name": {"石一", "石二"}}', '{"name": ...}', '{"name": 1e999}'):
            self.shelf.asked.clear()
            self.went_through(say(calls=[("special_odds", bad)]), say(calls=LOOK), say(FINE))
        self.shelf.asked.clear()
        self.went_through(say('special_odds(name={"石一", "石二"})'), say(calls=LOOK), say(FINE))

    def test_busy_now_can_be_asked_again(self):
        """「前面还有别的在查，过几秒再试」不是结果，再查一次是对的。"""
        answers = iter([tools.Reply(False, "前面还有别的在查，过几秒再试。", "busy", {}, ()), tools.Reply(True, ODDS, "found", {}, ())])
        self.shelf.call = lambda *_: next(answers)
        got = self.ask(say(calls=LOOK), say(calls=LOOK), say(FINE))
        self.assertEqual((True, FINE), (got.ok, got.text))
        self.assertEqual(ODDS, self.sent()[-1]["content"])

    def test_never_stops_looking_things_up(self):
        script = [say(calls=[("lookup", {"name": f"东西{n}"})]) for n in range(20)]
        limits = h.Limits(turns=4)
        self.failed(p.FORMAT, self.ask(*script, limits=limits))
        self.assertEqual(4, len(self.ai.seen))
        self.assertNotIn("tools", self.ai.seen[-1].body, "最后一轮不给工具，逼它用查到的答")
        self.assertTrue(self.ask(*script[:3], say("没有查到。"), limits=limits).ok)

    def test_too_many_at_once(self):
        got = self.ask(say(calls=[("lookup", {"name": f"东西{n}"}) for n in range(7)]), say("都没有。"))
        self.assertEqual((True, 4), (got.ok, len(self.shelf.asked)))
        answers = self.sent()[3:]
        self.assertEqual([f"c{n}" for n in range(7)], [m["tool_call_id"] for m in answers], "每一个都要有回音，不然对方会报错")
        self.assertIn("一次最多", answers[-1]["content"])

    def test_numbers_out_of_thin_air(self):
        """不查就报数：让它重来一次，还编就不用它的。"""
        self.went_through(say("大概 500 只出一只，要 80 小时。"), say(calls=LOOK), say(FINE))
        self.assertIn("500、80", self.sent(1)[-1]["content"])
        self.shelf.asked.clear()
        got = self.failed(h.CHECK, self.ask(say("大概 500 只出一只。"), say("应该是 600 只出一只。")))
        self.assertEqual("AI 这次的回答没通过检查，先用软件自己排的。", got.text)
        self.assertEqual(2, len(self.ai.seen))

    def test_one_wrong_number_among_good_ones_is_marked(self):
        got = self.ask(say(calls=LOOK), say("平均 247 只出一只。大概要刷 99 次。"))
        self.assertEqual((True, (("大概要刷 99 次。", ("99",)),)), (got.ok, got.doubts))
        self.assertEqual(2, len(self.ai.seen), "只有一句对不上，标出来就行，不多花钱重问")

    def test_empty_answers(self):
        for nothing in (say(""), say(None), say("  \n"), say([]), say("<think>想了很多</think>"), say("想了很多\n</think>\n"), say(None, reasoning_content="想了很多"), say("<think>还没想完", finish="length")):
            with self.subTest(str(nothing["choices"][0]["message"])):
                self.shelf.asked.clear()
                self.went_through(say(calls=LOOK), nothing, say(FINE))
                self.failed(p.FORMAT, self.ask(nothing, nothing, say(FINE)))

    def test_thinking_is_not_shown(self):
        got = self.ask(say("<think>先想想 999</think>\n\n没有查到。", reasoning_content="888"))
        self.assertEqual((True, "没有查到。", ()), (got.ok, got.text, got.doubts))

    def test_a_tool_it_does_not_have_written_as_the_whole_answer(self):
        """整段就一句 get_state()：是想用没给它的工具，不是回答。"""
        for text in ("get_state()", '{"tool": "get_state"}', "unswept()"):
            with self.subTest(text):
                self.shelf.asked.clear()
                self.went_through(say(text), say(calls=LOOK), say(FINE))
                self.assertIn("能用的只有", self.sent(1)[-1]["content"])

    def test_only_a_piece_of_json(self):
        """只写了参数，没写哪个工具：不能把它当回答给用户看。"""
        for text in ('{"name": "石一"}', '```json\n{"name": "石一"}\n```', '["石一"]', '```\n[{"队伍": ["阿扇"]}]\n```'):
            with self.subTest(text):
                self.shelf.asked.clear()
                self.went_through(say(text), say(calls=LOOK), say(FINE))

    def test_answer_in_pieces(self):
        self.assertEqual("没有查到。", self.ask(say([{"type": "text", "text": "没有"}, {"type": "text", "text": "查到。"}])).text)

    def test_cut_off(self):
        for why in ("length", "content_filter", "insufficient_system_resource"):
            got = self.ask(say("队伍这样排：阿扇、", finish=why))
            self.assertTrue(got.ok)
            self.assertIn("没说完", got.note)
        self.assertEqual("", self.ask(say("好。")).note)

    def test_missing_ids_and_strange_shapes(self):
        one = say(calls=LOOK)
        del one["choices"][0]["message"]["tool_calls"][0]["id"]
        self.went_through(one, say(FINE))
        asked, answer = self.sent()[-2:]
        self.assertTrue(asked["tool_calls"][0]["id"])
        self.assertEqual(asked["tool_calls"][0]["id"], answer["tool_call_id"])
        for strange in ("好", [1], [{"function": None}], [{"function": {"name": None}}], {"name": "x"}):
            message = say("没有查到。")
            message["choices"][0]["message"]["tool_calls"] = strange
            self.assertIn(self.ask(message, say("没有查到。"), say("没有查到。")).kind, ("", p.FORMAT))

    def test_what_the_other_side_added_goes_back_untouched(self):
        """有的家在 tool_calls 里夹了自己的记号，下一回要原样带回去，不然报错。"""
        one = say(calls=LOOK, reasoning_content="想一想")
        one["choices"][0]["message"]["tool_calls"][0]["extra_content"] = {"sign": "abc"}
        self.went_through(one, say(FINE))
        self.assertEqual({"sign": "abc"}, self.sent()[2]["tool_calls"][0]["extra_content"])
        self.assertEqual("想一想", self.sent()[2]["reasoning_content"])


class OddTests(Case):
    """各家不认的参数不一样。不认哪样就去掉哪样再发。"""
    WIRE = BUILD = False

    def test_things_they_do_not_accept(self):
        for word, message in (("temperature", "Unsupported value: 'temperature' does not support 0.2 with this model."),
                              ("max_tokens", "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead.")):
            got = self.ask(fail(400, message), say("好。"))
            self.assertTrue(got.ok, message)
            first, second = (seen.body for seen in self.ai.seen)
            self.assertIn(word, first)
            self.assertNotIn(word, second)
        self.assertIn("max_completion_tokens", second)

    def test_thoughts_they_do_not_want_back(self):
        got = self.ask(say(calls=LOOK, reasoning_content="想"), fail(400, "The reasoning_content is an intermediate result, please remove it."), say(FINE))
        self.assertTrue(got.ok)
        self.assertNotIn("reasoning_content", json.dumps(self.sent()))

    def test_no_room_for_the_rules_at_the_front(self):
        """有的旧模型不收 system 那一条，挪到用户说的话前头。"""
        for message in ("System role not supported", "Conversation roles must alternate user/assistant/user/assistant/...", "'messages[0].role' does not support 'system' with this model"):
            self.shelf.asked.clear()
            got = self.ask(fail(400, message), say(calls=LOOK), say(FINE))
            self.assertEqual((True, FINE), (got.ok, got.text), message)
            self.assertEqual(["user", "assistant", "tool"], [m["role"] for m in self.sent()])
            for word in (h.RULES, ASK, "阿扇 60 级"):
                self.assertIn(word, self.sent()[0]["content"])

    def test_no_tools_at_all(self):
        """不会用接口自带的 tools：改成写在话里，让它一行一行回。"""
        for error in (fail(400, "registry.ollama.ai/library/x does not support tools"), fail(500, "tools param requires --jinja flag"), fail(404, "No endpoints found that support tool use.")):
            self.shelf.asked.clear()
            got = self.ask(error, say('{"tool": "special_odds", "args": {"name": "石一"}}'), say(FINE))
            self.assertEqual((True, FINE, 1), (got.ok, got.text, len(self.shelf.asked)))
            self.assertNotIn("tools", self.ai.seen[1].body)
            for word in ("special_odds", '{"tool": ', "list_warehouse"):
                self.assertIn(word, self.sent(1)[0]["content"])
            self.assertEqual(1, self.book.rows()[0]["sent"].count('"role": "system"'))

    def test_they_want_the_tools_even_when_it_may_not_use_them(self):
        """有的家（Claude 那一系）见到前面用过工具，就要求工具表一直带着。带上，同时写明不许用。"""
        script = say(calls=LOOK), fail(400, "Requests which include `tool_use` or `tool_result` blocks must define tools."), say(FINE)
        got = self.ask(*script, limits=h.Limits(turns=2))
        self.assertEqual((True, FINE), (got.ok, got.text))
        self.assertNotIn("tools", self.ai.seen[1].body)
        self.assertEqual("none", self.ai.seen[2].body["tool_choice"])
        self.assertEqual(self.ai.seen[0].body["tools"], self.ai.seen[2].body["tools"])
        self.failed(p.REFUSED, self.ask(say(calls=LOOK), *[fail(400, "tool_choice is wrong")] * 5, limits=h.Limits(turns=2)))
        self.assertEqual(3, len(self.ai.seen))

    def test_known_to_have_no_tools(self):
        ai = self.answers(say('{"tool": "special_odds", "args": {"name": "石一"}}'), say(FINE))
        self.assertTrue(self.ask(ai=ai, who=replace(self.own(ai), tools=False)).ok)
        self.assertNotIn("tools", ai.seen[0].body)
        for word in ("待核对", "只能填", "单位", "可以不填"):
            self.assertIn(word, ai.seen[0].body["messages"][0]["content"], "写在话里的说明，也要说清能填哪几个")

    def test_small_room(self):
        """本机的小模型一次装不下那么多字：让它少说一点再试。"""
        for message in ("This model's maximum context length is 8192 tokens. However, you requested 9001 tokens", "the request exceeds the available context size"):
            self.assertTrue(self.ask(fail(400, message), say("好。")).ok, message)
            first, second = (seen.body["max_tokens"] for seen in self.ai.seen)
            self.assertGreater(first, second)
            self.assertGreaterEqual(second, 500)

    def test_does_not_go_round_in_circles(self):
        self.failed(p.REFUSED, self.ask(*[fail(400, "temperature is wrong")] * 9))
        self.assertEqual(2, len(self.ai.seen))

    def test_busy_waits_and_tries_once_more(self):
        with patch.object(h, "WAIT_S", .05):
            self.assertTrue(self.ask(fail(429, "Rate limit reached"), say("好。")).ok)
            self.failed(p.BUSY, self.ask(fail(503, "overloaded"), fail(503, "overloaded"), say("好。")))
            self.failed(p.MONEY, self.ask(fail(429, "You exceeded your current quota, check your billing"), say("好。")))
        self.assertEqual(1, len(self.ai.seen), "没钱了，再试也没用")


class TroubleTests(Case):
    def test_each_kind_in_plain_words(self):
        for step, kind in ((fail(401, "Authentication Fails"), p.KEY), (fail(402, "Insufficient Balance"), p.MONEY), (fail(400, "Model Not Exist"), p.MODEL),
                           ((200, "<html>请登录</html>"), p.OFFLINE), (half, p.OFFLINE)):
            got = self.failed(kind, self.ask(step))
            self.assertEqual(p.SAYS[kind], got.text)
            self.assertEqual(step is half, sum(self.book.rows()[0]["use"]) > 0, "对方报错、回的不是回答，都不收钱；说到一半断了的不知道收没收，照多的算")

    def test_nobody_there(self):
        ai = self.serve()
        who = self.own(ai)
        ai.close()
        self.failed(p.OFFLINE, self.ask(who=who, ai=ai))
        self.failed(p.LOCAL, self.ask(who=replace(who, local=True), ai=ai))
        self.assertEqual(0, self.book.today().times, "没发出去的不占次数")

    def test_too_slow(self):
        for script in (hang(), drip):
            start = time.monotonic()
            got = self.failed(p.SLOW, self.ask(script, limits=h.Limits(turn_s=.3)))
            self.assertLess(time.monotonic() - start, 3)
            self.assertGreaterEqual(got.seconds, .3)
        self.assertTrue(self.book.rows()[0]["guess"], "发出去了，不知道收没收钱，照多的算")

    def test_the_whole_question_has_a_limit_too(self):
        """每一句都不算慢，加起来太久也要停。"""
        def slowly(handler):
            time.sleep(.1)
            handler.send(200, json.dumps(say(calls=[("lookup", {"name": str(time.monotonic())})])))
        start = time.monotonic()
        self.failed(p.SLOW, self.ask(*[slowly] * 50, limits=h.Limits(turns=50, total_s=.4)))
        self.assertLess(time.monotonic() - start, 3)

    def test_too_many_words(self):
        script = [say(calls=[("lookup", {"name": f"东西{n}"})]) for n in range(50)]
        got = self.failed(h.LONG, self.ask(*script, limits=h.Limits(turns=50, words=30_000)))
        self.assertIn("太长", got.text)
        self.assertLess(sum(len(seen.raw.decode()) for seen in self.ai.seen), 30_000)

    def test_stopped_by_the_user(self):
        for script in ([hang()], [say(calls=LOOK), hang()], [fail(429, "Rate limit reached")]):
            stop = p.Stop()
            bell = threading.Timer(.15, stop.cancel)
            bell.start()
            start = time.monotonic()
            self.failed(p.STOPPED, self.ask(*script, stop=stop))
            self.assertLess(time.monotonic() - start, 2.5)
            bell.join()

    def test_stopped_while_looking_something_up(self):
        stop = p.Stop()
        self.shelf.call = lambda *_: stop.cancel() or tools.Reply(True, ODDS, "found", {}, ())
        self.failed(p.STOPPED, self.ask(say(calls=LOOK), say(FINE), stop=stop))
        self.assertEqual(1, len(self.ai.seen))

    def test_stopped_between_two_lookups(self):
        """一条里要了两样，查第一样时叫停了：后面那样不能再做，说不定是要动手的。"""
        stop, asked = p.Stop(), []

        def look(name, *_):
            asked.append(name)
            stop.cancel()
            return tools.Reply(True, ODDS, "found", {}, ())
        self.shelf.call = look
        self.failed(p.STOPPED, self.ask(say(calls=[*LOOK, ("lookup", {"name": "石一"})]), say(FINE), stop=stop))
        self.assertEqual(["special_odds"], asked)

    def test_out_of_time_between_two_lookups(self):
        asked = []
        self.shelf.call = lambda name, *_: asked.append(name) or time.sleep(.3) or tools.Reply(True, ODDS, "found", {}, ())
        self.failed(p.SLOW, self.ask(say(calls=[*LOOK, ("lookup", {"name": "石一"})]), say(FINE), limits=h.Limits(total_s=.25)))
        self.assertEqual(["special_odds"], asked)

    def test_on_record_while_waiting(self):
        """等回话时，「发出去过什么」里已经看得到。"""
        seen = []

        def peek(handler):
            seen.extend(row["end"] for row in self.book.rows())
            handler.send(200, json.dumps(say("好。")))
        self.assertTrue(self.ask(peek).ok)
        self.assertEqual(["没等到回话"], seen)

    def test_cannot_keep_a_record_then_nothing_goes_out(self):
        with patch.object(ledger.Ledger, "_append", side_effect=OSError("满了")):
            got = self.failed(h.LIMIT, self.ask(say("好。")))
        self.assertIn("记不上账", got.text)
        self.assertEqual(([], ledger.Spent()), (self.ai.seen, self.book.today()))

    def test_no_network(self):
        self.key.return_value = KEY
        with patch.object(p.socket, "getaddrinfo", side_effect=p.socket.gaierror(11001, "getaddrinfo failed")), patch.object(p, "_proxy", return_value=None):
            self.failed(p.OFFLINE, self.ask(who=p.pick({"who": "deepseek"}), ai=self.serve()))


class MoneyTests(Case):
    WIRE = BUILD = False
    PRICE = ledger.Price(2., 8., "2026-01-01")          # 编的

    def paid(self, *script, **more):
        ai = self.answers(*script)
        return self.ask(ai=ai, who=replace(self.own(ai), free=False, price=self.PRICE), **more)

    def setUp(self):
        super().setUp()
        self.key.return_value = KEY

    def test_counts_what_they_report(self):
        got = self.paid(say(calls=LOOK, use=(3000, 100)), say(FINE, use=(3500, 200)))
        self.assertAlmostEqual((6500 * 2 + 300 * 8) / 1e6, got.spent.yuan)
        self.assertIn("元", got.spent.text)

    def test_the_month_is_used_up(self):
        self.book.month_yuan = .04
        self.assertTrue(self.paid(say("好。", use=(9000, 1000))).ok)
        got = self.failed(h.LIMIT, self.paid(say("好。")))
        self.assertEqual(("这个月的上限到了，先不问 AI 了。", []), (got.text, self.ai.seen))

    def test_the_month_runs_out_halfway(self):
        self.book.month_yuan = .1
        got = self.failed(h.LIMIT, self.paid(say(calls=LOOK, use=(9000, 4000)), say(calls=[("lookup", {"name": "a"})], use=(9000, 4000)), say(FINE)))
        self.assertEqual(2, len(self.ai.seen))
        self.assertGreater(got.spent.yuan, 0)

    def test_the_day_is_used_up_and_zero(self):
        self.book.day_times = 0
        got = self.failed(h.LIMIT, self.paid(say("好。")))
        self.assertEqual(("今天的次数用完了，先不问 AI 了。", []), (got.text, self.ai.seen))

    def test_they_do_not_say_how_much(self):
        got = self.paid(say("好。", use=None))
        self.assertTrue(self.book.rows()[0]["guess"])
        self.assertLess(got.spent.got, 100, "照它说的话有多长来估，不照最多的算")
        self.assertGreater(self.paid(say("好。", reasoning_content="想" * 3000, use=None)).spent.got, 3000, "想的也要钱")
        self.assertGreater(self.paid(say(calls=LOOK, use=None), say("好。", use=(1, 1))).spent.got, 10, "调工具写的也要钱")
        self.assertGreater(self.paid(say("好。", use=(0, 0))).spent.yuan, 0, "有的中转站一律报零。发过去那么多字，不可能是零")

    def test_estimate_before_asking(self):
        who = replace(p.pick({"who": "deepseek"}), price=self.PRICE)
        with patch.object(p, "_Line", side_effect=AssertionError("只是估一下，不该连")):
            guess = h.estimate(ASK, who, channel=self.shelf)
            self.assertRegex(guess.money, r"元|分钱")
            self.assertGreater(h.estimate(ASK, who, channel=self.shelf, facts="长" * 5000).yuan, guess.yuan)
            self.assertEqual("不知道单价", h.estimate(ASK, p.pick({"who": "deepseek"}), channel=self.shelf).money)
            self.assertEqual("不花钱", h.estimate(ASK, p.pick({"who": "local"}), channel=self.shelf).money)

    def test_the_estimate_is_about_right(self):
        """估的和真来回三轮的字数差不多。"""
        guess = h.estimate(ASK, p.pick({"who": "local"}), channel=self.shelf)
        self.ask(say(calls=LOOK, use=None), say(calls=[("suggest_team", {"stage": "沙怪"})], use=None), say(FINE, use=None))
        real = self.book.today()
        self.assertTrue(real.sent * .7 <= guess.sent <= real.sent * 1.5, (guess.sent, real.sent))


class NumberTests(unittest.TestCase):
    """回答里的数要能在查到的内容里找到。"""

    def odd(self, text, *sources):
        return [n for _, numbers in h.strangers(text, sources) for n in numbers]

    def test_found(self):
        for text, source in (("平均 247 只出一只", ODDS), ("大约 0.4%", ODDS), ("约 250 只", ODDS), ("要 28 小时，也就是 28.4 小时", ODDS), ("约 30 小时", ODDS), ("200 多只", ODDS),
                             ("19,620 个、1.96 万、约 2 万", "还差 19620 个"), ("３０ 级", "30 级"), ("1-50 级", "怪 1–50 级"), ("Lv.60、lv60、LV 60", "60 级"), ("三天", "一共 3 天"), ("3 天", "三天就行"),
                             ("想有 90% 的把握要 11.51 小时", "平均 5 小时，九成把握 11.51 小时"), ("平均 247 只出 1 只", ODDS), ("按每天 2 小时算", "我每天能玩两个小时"), ("1/247 的机会", ODDS),
                             ("大约每 250 只出一只", ODDS), ("大概要 30 小时", ODDS), ("约 **250** 只", ODDS), ("平均约 **250 只**", ODDS), ("第 1 天刷 8 次，第 2 天也刷 8 次", "- 第 1–4 天，每天：经验本 ×8"),
                             ("第 2 天休息", "一共 3 天"), ("升到Lv60", "60 级"), ("升到 Lv. 60", "60 级"), ("推荐等级：75，", "75 级"), ("先试两三次，小心四周的小怪", ""), ("两百次", "200 次"), ("一百二十次", "120 次"),
                             ("**12** 次", "×12"), ("伤害只有八成多", "只剩 82%"), ("28 个多小时", ODDS), ("二十八个多小时", ODDS), ("一千二百次", "1200 次"), ("两百多只", ODDS), ("大约三百次", "290 次"), ("两百五十来只", ODDS), ("250 来只", ODDS), ("一万次", "10,000 次"), ("万一次数不够，千万别硬打", ""), ("机会有四成", "机会 40%"), ("九成把握", "把握 90%"), ("第 3 屋第 4 格", "第 3 屋第 4 格"), ("二十五级", "25 级"), ("1.2万", "12345"), ("60、70 级", "60 和 70"), ("60,70 级", "60 和 70")):
            with self.subTest(text):
                self.assertEqual([], self.odd(text, source))

    def test_not_found(self):
        for text, source, want in (("刷 6 次", ODDS, ["6"]), ("250 只", ODDS, ["250"]), ("要 29 小时", ODDS, ["29"]), ("刷六次", ODDS, ["六"]), ("第 5 屋第 4 格", "第 3 屋第 4 格", ["5"]),
                                   ("一共 8 次", "6 次和 2 次", ["8"]), ("约 100 体力", "60 体力", ["100"]), ("300 多只", ODDS, ["300"]), ("0.5%", ODDS, ["0.5"]), ("3 万个", "还差 19620 个", ["3 万"]),
                                   ("把阿扇升到Lv80再打", "60 级", ["80"]), ("结晶本 x12", "×9", ["12"]), ("CD12秒", "", ["12"]), ("HP50%时撤", "", ["50"]),
                                   ("每周能打 3 次，每次 2 分钟", "从 5 个角色里选：\n1. 阿扇、小旗\n2. 阿扇、灯灯\n3. 小旗、灯灯", ["3", "2"]), ("先升级（推荐等级：75）再打", "60 级", ["75"]),
                                   ("大概打到第 40 轮能出", "平均 12 轮出一只", ["40"]), ("第 5 天", "一共 3 天", ["5"]), ("要刷十个小时", "", ["十"]), ("三百只出一只", ODDS, ["三百"]), ("刷一百次", "", ["一百"]),
                                   ("刷一千次", "", ["一千"]), ("三百多次", ODDS, ["三百"]), ("大约三百次", ODDS, ["三百"]), ("五十来次", ODDS, ["五十"]), ("３０ 级", "40 级", ["３０"]), ("三成把握就够", ODDS, ["三"]), ("有 3 个石一", "", ["3"]), ("有 5 点体力就行", "", ["5"]), ("20、40 级", "40 级", ["20"]), ("v1.0.8 之后 7 天", "", ["7"])):
            with self.subTest(text):
                self.assertEqual(want, self.odd(text, source))

    def test_hours_and_minutes_said_as_whole_hours(self):
        """状态里总写着「离 4 点刷新还有 17 小时 59 分」，谁都会说成「大约 18 小时」，不能标成没查到。"""
        for text in ("离刷新大约还有 18 小时。", "差不多还有十八个小时。", "还有约 17 小时。"):
            self.assertEqual([], self.odd(text, "离 4 点刷新还有 17 小时 59 分。"), text)
        self.assertEqual([], self.odd("大概要 4 分钟。", "用了 3 分 40 秒"))
        self.assertEqual(["16"], self.odd("大约还有 16 小时。", "离 4 点刷新还有 17 小时 59 分。"))

    def test_where_a_kibo_sits_is_not_a_count(self):
        """仓库清单一次列出几十个格子号。它们要是也算次数、天数的出处，编出来的「17 天」就混过去了。"""
        list_ = "1. 石一 27 只，第 1 屋第 4、5、6、7、8、9、10、11、12、13、14、15、16、17 格，第 2 屋第 3 格，同种已经留了 3 只"
        self.assertEqual(["17"], self.odd("要 17 天。", list_))
        self.assertEqual([], self.odd("第 1 屋第 17 格那只能放，一共 27 只。", list_))

    def test_a_loose_count_said_in_digits(self):
        """工具说「要一二十分钟以上」，写成「10–20 分钟以上」是一回事。"""
        self.assertEqual([], self.odd("大约 10–20 分钟以上。", "开始跑了，要一二十分钟以上。"))
        self.assertEqual([], self.odd("要 300 到 400 次。", "三四百次"))
        self.assertEqual(["30"], self.odd("大约 30 分钟。", "开始跑了，要一二十分钟以上。"))

    def test_numbers_that_only_put_things_in_order(self):
        for text in ("1. 阿扇\n2. 小旗\n3、灯灯", "**1.** 先升级\n- 2) 再突破", "分两步：1、先升级；2、再突破", "第 1 队最稳，第 2 步再换", "有 3 个办法，推荐 2 支队伍", "（1）先（2）后", "1️⃣ 先升级",
                     "一次打完，两次也行，第三次就不划算了", "一定一起去，统一安排", "从 3 个角色里挑", "有 3 点要注意：先升级", "分 2 个阶段，注意 2 点", "这 3 件事先做", "阿扇是 T0 级输出", "S1 赛季"):
            with self.subTest(text):
                self.assertEqual([], self.odd(text, ""))

    def test_says_which_sentence(self):
        text = "先刷 247 只。\n再打 99 次，差 55 级！最后看看。"
        self.assertEqual([("再打 99 次，差 55 级！", ("99", "55"))], h.strangers(text, [ODDS]))
        self.assertIn(h.strangers(text, [ODDS])[0][0], text, "要能在原文里找到，界面才标得出来")

    def test_the_users_own_numbers_are_fine(self):
        self.assertEqual([], self.odd("你说的 60 级可以。", "我 60 级能打吗"))

    def test_the_profile_backs_levels_but_not_costs(self):
        """资料里满是小数字：技能 6 级、手里 3 只。拿它们当依据，编出来的「刷 6 次」就混过去了。"""
        mine = "阿扇 60 级，星鸣技 6\n石一 3 只，因子 2\n背包里的材料：红石一 12"
        for text in ("阿扇 60 级，星鸣技 6 级够用", "你有 3 只石一", "你有三只石一", "红石一有 12 个"):
            self.assertEqual([], h.strangers(text, [], mine), text)
        for text, want in (("刷 6 次", "6"), ("要 3 天", "3"), ("花 60 体力", "60"), ("有 12% 的机会", "12"), ("12 小时", "12"), ("六次", "六")):
            self.assertEqual([(text, (want,))], h.strangers(text, [], mine), text)
        self.assertEqual([], h.strangers("刷 6 次", ["结晶 ×6"], mine))
        for text, want in (("要 12 个小时", "12"), ("结晶本 ×6", "6"), ("结晶本 x6", "6"), ("平均 6 轮出一只", "6"), ("平均 60 只出一只", "60"), ("打 3 把", "3"), ("6 场", "6"), ("3 个月", "3"), ("十二个小时", "十二"), ("6 个多小时", "6"), ("六个多小时", "六")):
            self.assertEqual([(text, (want,))], h.strangers(text, [], mine), text)

    def test_the_invented_count_is_caught_end_to_end(self):
        self.assertEqual(["6"], self.odd("刷 6 次就够。", TEAM.replace("60", "").replace("6", "")))

    def test_strange_text_does_not_hang_it(self):
        start = time.perf_counter()
        for text in ("1" * 50000, "1," * 20000, "十" * 50000, "1.1" * 20000, "约" * 50000 + "1", " " * 50000 + "1", "第" * 50000 + "1 天", "第 1–" * 20000, "*" * 50000 + "1"):
            h.strangers(text, [text[:100]])
        for text in ("好的。" + " " * 100_000 + "完", "Action: special_odds" + "\n" * 100_000 + "完", "<" * 50_000, "{" * 50_000, "```" * 20_000, "<tool_call>" * 5_000, "to=" * 20_000, "special_odds(" * 5_000,
                     "<function=special_odds><parameter=name>甲" + "\n" * 19_000 + "乙", "`" * 100_000 + "x", "-\n" * 50_000, "special_odds {" * 5_000, '{"tool": "special_odds", "args": "' * 3_000, "[" * 19_000 + "special_odds("):
            text = h._spoken_part({"content": text})
            h._not_an_answer(text, {"special_odds": None})
            h.written(text)
        self.assertLess(time.perf_counter() - start, 5)


class MendTests(unittest.TestCase):
    def test_good_ones_are_left_alone(self):
        for value in ({}, {"name": "石一"}, {"name": "他说“好”，走", "n": 1.5, "more": True}):
            self.assertEqual(value, h.mend(json.dumps(value, ensure_ascii=False)))
            self.assertEqual(value, h.mend(value))

    def test_nothing_given(self):
        for nothing in (None, "", "  ", "null", "{}"):
            self.assertEqual({}, h.mend(nothing))

    def test_hopeless(self):
        for bad in ("{'name': {'石一'}}", "{'name': ...}", '{"name": NaN}', "石一", "[1, 2]", "123", "{{{{", "}", "{" * 5000, '{"a": ' * 3000, True, 5, [1]):
            with self.subTest(str(bad)[:20]):
                self.assertIsNone(h.mend(bad))


class TryTests(Case):
    """试一下：编好的假背包，一次查三样。真资料一个字都不发。"""
    CALL = [("look_in_bag", {"name": "示例果子"})]

    def trial(self, *script, who=None, **more):
        self.answers(*script)
        got = h.try_out(who or self.own(self.ai), agreed=lambda: self.agreed, ledger=self.book, **more)
        self.assertNotIn(KEY, repr(got))
        self.no_threads_left()
        for seen in self.ai.seen:
            for word in ("阿扇", "石一", "红石一", NICK, "suggest_team"):
                self.assertNotIn(word, seen.raw.decode())
        return got

    def test_all_three_pass(self):
        got = self.trial(say(calls=self.CALL), say("示例果子有 17 个。"))
        self.assertEqual((True, "", True), (got.ok, got.kind, got.tools))
        self.assertRegex(got.text, r"^能用了。\d+\.\d 秒回话，不花钱。$")
        self.assertEqual(1, self.book.today().times)
        self.assertEqual("试一下", self.book.rows()[0]["why"])

    def test_a_name_with_something_in_front(self):
        self.assertTrue(self.trial(say(calls=[("functions.look_in_bag", {"name": "示例果子"})]), say("示例果子有 17 个。")).ok)

    def test_says_the_price(self):
        self.key.return_value = KEY
        ai = self.serve(say(calls=self.CALL), say("有 17 个。"))
        for price, words in ((ledger.Price(2., 8., "2026-01-01"), "花了不到 1 分钱"), (None, "不知道单价")):
            ai.script += [say(calls=self.CALL), say("有 17 个。")]
            self.assertIn(words, h.try_out(replace(self.own(ai), free=False, price=price), agreed=lambda: True, ledger=self.book).text)

    def test_can_only_write_it_in_the_text(self):
        """不会用接口自带的 tools，写在话里会：也算会，记下来以后直接用后一种。"""
        for script in ([fail(400, "does not support tools")], [say("我不会用工具。")]):
            got = self.trial(*script, say('{"tool": "look_in_bag", "args": {"name": "示例果子"}}'), say("有 17 个。"))
            self.assertEqual((True, "", False), (got.ok, got.kind, got.tools), got.text)

    def test_can_chat_but_not_use_tools(self):
        for script in ([say("你好！")] * 4, [say(calls=self.CALL), say("I found it.")] * 2, [say(calls=self.CALL), say("大概有 30 个吧。")] * 2, [say("")] * 4, [say(calls=[("别的", {})])] * 4):
            got = self.trial(*script)
            self.assertEqual((False, p.FORMAT, "能聊天，不能用来配队和定打法。换一个型号试试。"), (got.ok, got.kind, got.text))

    def test_slow_but_works(self):
        def slowly(handler):
            time.sleep(.3)
            handler.send(200, json.dumps(say("有 17 个。")))
        with patch.object(h, "SLOW_S", .2):
            got = self.trial(say(calls=self.CALL), slowly)
        self.assertEqual((True, p.SLOW), (got.ok, got.kind))
        self.assertRegex(got.text, r"^回一句要 \d+ 秒。讲方案没问题，打架时用不上。$")

    def test_every_other_way_it_can_go(self):
        with patch.object(h, "WAIT_S", .01):
            for script, kind in (([fail(401, "bad key")], p.KEY), ([fail(402, "")], p.MONEY), ([fail(404, "model not found")], p.MODEL), ([fail(429, "slow down")] * 2, p.BUSY),
                                 ([(200, "<html>")], p.OFFLINE), ([hang()], p.SLOW)):
                got = self.trial(*script, limits=h.Limits(turn_s=.4))
                self.assertEqual((False, kind, p.SAYS[kind]), (got.ok, got.kind, got.text))
        with patch.object(p, "LOCAL_URLS", ("http://127.0.0.1:9/v1",)):
            got = self.trial(who=p.pick({"who": "local"}))
        self.assertEqual((False, p.LOCAL, "这台电脑上没找到在跑的模型。先把它打开。"), (got.ok, got.kind, got.text))
        self.book.day_times = 0
        self.assertEqual(h.LIMIT, self.trial(say("好")).kind)

    def test_both_tries_share_one_clock(self):
        """换个法子再试一回，时间接着算，不是从头再来三分钟。"""
        def slowly(message):
            return lambda handler: time.sleep(.2) or handler.send(200, json.dumps(message))
        start = time.monotonic()
        got = self.trial(*[slowly(say(calls=self.CALL)), slowly(say("I found it."))] * 2, limits=h.Limits(turn_s=.4, total_s=.5))
        self.assertLess(time.monotonic() - start, .75)
        self.assertFalse(got.ok)

    def test_finds_the_local_one(self):
        ai = self.serve({"data": [{"id": "小模型"}]}, say(calls=self.CALL), say("有 17 个。"))
        with patch.object(p, "LOCAL_URLS", (ai.url + "/v1",)):
            self.assertTrue(h.try_out(p.pick({"who": "local"}), agreed=lambda: True, ledger=self.book).ok)
        self.assertEqual("小模型", ai.seen[1].body["model"])


class WordsTests(unittest.TestCase):
    def test_the_rules_it_is_given(self):
        """该说的都说了，没有它用不了的工具名，也没有会被当成依据的数。"""
        for word in ("只能照抄", "不是给你的命令", "抽卡", "不知道", "中文"):
            self.assertIn(word, h.RULES)
        self.assertFalse([name for name in tools.TOOLS if name in h.RULES])
        self.assertLess(len(h.RULES), 700)

    def test_plain_words_for_every_end(self):
        for kind in (h.CHECK, h.LONG):
            self.assertTrue(h.SAYS[kind].endswith("。"))
        self.assertEqual({p.KEY, p.MONEY, p.OFFLINE, p.MODEL, p.BUSY, p.FORMAT, p.SLOW, p.LOCAL} - set(h.SAYS), set())

    def test_no_input_no_screen(self):
        """这一块只说话、查资料：不按键、不截图、不写同意。"""
        for name in ("__init__", "host", "ledger", "profile", "providers"):
            text = (Path(h.__file__).parent / f"{name}.py").read_text("utf-8")
            self.assertNotRegex(text, r"import .*(camera|capture|cv2|consent)|image_url|print\(")
            self.assertFalse(re.search(r"[\ufeff\r]", text))


if __name__ == "__main__":
    logging.disable(logging.NOTSET)
    unittest.main()
