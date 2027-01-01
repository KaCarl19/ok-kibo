"""现在该说什么：每种状态一条，先后两两都对，一整趟从点开始到结束快放一遍，要你帮忙的 24 种都说得全。"""
from dataclasses import fields, replace
from datetime import datetime, timedelta
from itertools import combinations, product
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.kibo import kicked, standing  # noqa: E402
from src.kibo.catch_skips import Catch  # noqa: E402
from src.kibo.plain_words import HELP, classify  # noqa: E402
from src.kibo.records import BEIJING  # noqa: E402
from src.kibo.run_index import BOTH, Flown, Run, RunIndex  # noqa: E402
from src.kibo.watch import Watching  # noqa: E402
from src.ui import look, ui_state  # noqa: E402
from src.ui.hunting import Hunting  # noqa: E402
from src.ui.texts import TEXTS  # noqa: E402
from src.ui.ui_state import Facts, Found, Raw, Tracker, view  # noqa: E402
from src.kibo.game_launcher import ASKS, SIGN_IN, STILL_THERE  # noqa: E402
from tests.test_plain_words import MORE, RAW  # noqa: E402
from tests.test_ui_texts import JARGON  # noqa: E402

NOW = datetime(2026, 12, 22, 14, 32, tzinfo=BEIJING)
STAR = Found("m1", "xysg", 4533 + 120 / .2563, 1915, NOW, 4)               # 唤雷遗迹传送点往东 120 米
VIEW_ONLY = "到了那一页鼠标点不进去，就把右下角的「仅查看」关掉。"
SPENT = ((("新芽山谷", 45, True), ("弗利斯城邦", 35, False), (BOTH, 80, False)))


def facts(**more):
    """什么都不缺、没在跑。发现的几只，地图上都还标着；不标了的另给 marked。"""
    more = {"marked": more.get("found", 0)} | more
    return replace(Facts(NOW, where="back", ran_before=True, risk=True, hotkey="F9", link="on", located=True, region="xysg", choice="新芽山谷",
                         spent=SPENT), **more)


def running(**more):
    return facts(**{**dict(phase="run", maps=("xysg",), seg=2, total=3, pct=43, left=24, left_sure=True, next="fls", height=28, height_from="terrain",
                           found=2, blocked=1), **more})


def over(ending, **more):
    return facts(**{**dict(ending=ending, maps=("xysg",), seg=2, total=3, found=2, minutes=43, carry=2), **more})


def rest(out):
    """号被退出来了，标题下面那句：标题说过的半句不再说。"""
    return kicked.words(out).removeprefix("这个号在别的设备上登录了，").removeprefix("游戏服务器在维护，")


def kinds(got):
    return [one.kind for one in got.alerts]


def last(**more):
    return Run(**{**dict(id="x", day="2026-12-22", start="2026-12-22 13:50:00", end="2026-12-22 14:28:00", choice="新芽山谷", regions=("xysg",), seg=2,
                         total=3, ended="stopped", found=2), **more})


HUNT = Hunting("甲、乙", (3, 8), "travel", 41, 35, 2, "11 小时", "25 小时", tier="灵之星流", said="开始刷。", region="xysg")
SWEEP = "sweep", "今天还没把两张图扫过一遍，先扫图划算得多。", ("先去扫图", "不扫了，直接刷")


def hunting(**more):
    """正在反复打奇波。more 里是 Hunting 的字段。"""
    return running(flown="hunt", route="hunt", pct=None, seg=None, total=None, left=None, next=None, hunt=replace(HUNT, **more))


SETTINGS = ("还没开跑。游戏里有 2 处设置要先改，改好再点开始：\n1. 按住空格召不出坐骑。请选「长按跳跃」，现在是「连续跳跃」。\n"
            "2. 小地图要锁定方向。请选「锁定方向」，现在是「锁定镜头」。\n另外有 1 处设置建议改：\n1. 捡蛋、打群落时可能被打断。建议选「关闭」，现在是「开启」。\n"
            "游戏开在「后台桌面」那一页里。")


class ViewTests(unittest.TestCase):
    """规格「每种情况说什么」那张表，一行一条。"""

    def check(self, f, name, dot, say, title=None, **more):
        got = view(f)
        self.assertEqual((name, dot, say, title or say), (got.id, got.dot, got.say, got.title))
        for key, want in more.items():
            have = getattr(got, key)
            if key in ("main", "second") and have is not None:
                have = (have.text, have.do) + ((have.arg,) if have.arg is not None else ())
            with self.subTest(part=key):
                self.assertEqual(want, have)
        return got

    def test_first_time_three_steps(self):
        new = facts(ran_before=False, risk=False, where=None, setup=frozenset())
        first = self.check(new, "first", "ring", "还差 3 步就能用", "想让软件在哪里跑？", main=None, step=1,
                           small="先不选也行，左边的地图和发现现在就能看。")
        self.assertEqual([("用我现在的桌面", "第一次先用这个", "set_where", "desk"), ("在后台跑", "用熟了再开", "set_where", "back"),
                          ("我自己玩，只帮我盯着", "", "watch_on", None)], [(one.name, one.tag, one.do, one.arg) for one in first.options])
        self.assertTrue(all(one.note for one in first.options))
        self.assertIn("手柄要先断开", first.options[1].note)
        self.assertEqual(["desk", None], [one.arg for one in view(replace(new, can_back=False)).options], "这台电脑开不了后台桌面，就不给这一样")
        second = self.check(replace(new, setup=frozenset({"where"}), where="back", located=False), "first", "ring", "还差 2 步就能用", "去游戏里弄好两样",
                            step=2, main=("都弄好了，下一步", "game_done"), second=("上一步", "first_back"))
        self.assertEqual([None, False, None], [ok for ok, _words in second.ticks])
        self.assertEqual(("去后台桌面，我来操作", "desk_hands"), (second.go.text, second.go.do))
        self.assertIn(VIEW_ONLY, second.small, "按钮只带到那一页，鼠标点不进去，得说怎么才点得动")
        second = view(replace(new, setup=frozenset({"where"}), where="desk"))
        self.assertEqual([(True, "「其他」里：小地图锁定模式，选「锁定方向」")], [one for one in second.ticks if one[0]], "认得出位置，小地图就是对的；别的几样软件看不出来")
        self.assertEqual("切到游戏", second.go.text)
        self.assertNotIn(VIEW_ONLY, second.small)
        third = replace(new, setup=frozenset({"where", "game"}))
        got = self.check(third, "first", "ring", "还差 1 步就能用", "看清风险，打个勾", step=3, main=("先看清上面的风险，打个勾", "show_risk"),
                         small="这次先跑「新芽山谷」，大约 45 分钟。以后在这里能换。")
        self.assertEqual("plain", got.main.tone)
        self.check(replace(third, risk=True), "first", "ring", "还差 1 步就能用", "看清风险，打个勾", main=("开始跑图", "start_run"))
        self.assertIn("「两张都跑」，大约 80 分钟", view(replace(third, choice=BOTH)).small)          # 选的是两张，不能还说先跑新芽山谷

    def test_people_who_ran_before_skip_the_three_steps(self):
        self.assertEqual("ready", view(facts(setup=frozenset())).id)

    def test_one_thing_missing(self):
        self.check(facts(risk=False), "need", "ring", "还差一步：看清风险，打个勾", "还差一步", line="看清风险，打个勾。做完这一步就能开始。",
                   main=("先看清风险，打个勾", "show_risk"))
        self.check(facts(where=None), "need", "ring", "还差一步：选在哪里跑", "还差一步", main=("选在哪里跑", "pick_where"))
        self.check(facts(where="desk", hotkey_ok=False), "need", "ring", "还差一步：定一个停止键", "还差一步", main=("定一个停止键", "pick_hotkey"),
                   small="用你的桌面跑，停止键必须能用。现在 F9 被别的软件占了。")
        self.assertIn("一个都没定", view(facts(where="desk", hotkey="")).small)
        self.assertEqual("ready", view(facts(where="back", hotkey="")).id)                # 在后台跑不占键盘

    def test_ready(self):
        got = self.check(facts(), "ready", "dot", "准备好了，可以开始", main=("开始跑图", "start_run"), second=None, linked="已连上游戏",
                         ticks=((True, "游戏开着"), (True, "认出你在新芽山谷"), (True, "风险看过了")))
        self.assertEqual("这次跑：默认路线，从头开始。记得骑上蝴蝶坐骑。想停随时点「停止」，或者按 F9。", got.small)
        self.assertEqual([("新芽山谷", "大约 45 分钟", True), ("弗利斯城邦", "大约 35 分钟，先估的", False), ("两张都跑", "大约 80 分钟，先估的", False)],
                         [(one.name, one.note, one.picked) for one in got.choices])

    def test_ready_with_the_game_closed(self):
        got = view(facts(link="none", located=False, region=None, hotkey=""))
        self.assertEqual(((False, "游戏没开，会自己打开"), (False, "还没认出你在哪，开始以后会再认")), got.ticks[:2])
        self.assertTrue(got.small.endswith("会自己打开游戏，大约 3 分钟后起飞。想停随时点「停止」。"))
        self.assertEqual("没连上游戏", got.linked)

    def test_ready_but_lost(self):
        self.assertIn("小地图露出来", view(facts(located=False, lost_for=31)).ticks[1][1])
        self.assertIn("开始以后会再认", view(facts(located=False, lost_for=29)).ticks[1][1])

    def test_ready_says_what_will_be_flown(self):
        self.assertIn("默认路线，贴着地面 15 米，从头开始", view(facts(low=15)).small)
        got = view(facts(route="recorded"))
        self.assertIn("这次跑：你录的路线，从头开始。", got.small)
        self.assertFalse(any(one.picked for one in got.choices))

    def test_ready_hints_about_the_day(self):
        self.assertIn("今天这张图跑过了", view(facts(done_today=frozenset({"xysg"}))).small)
        self.assertNotIn("跑过了", view(facts(done_today=frozenset({"xysg"}), choice=BOTH)).small)
        self.assertIn("刚过 4 点", view(facts(now=NOW.replace(hour=4))).small)

    def test_stopped_half_way_earlier_today(self):
        got = self.check(facts(last=last()), "resume", "dot", "上次停在第 2 段，可以接着跑", "上次停在第 2 段",
                         line="新芽山谷，14:28 停的，你点了停止。前面 1 段已经飞完了。", main=("接着上次跑（从第 2 段）", "resume_run", 2),
                         second=("从头跑", "start_run"))
        self.assertIn("从第 2 段开始", got.small)
        self.assertIn("坐骑饿了", view(facts(last=last(ended="help", why="hungry"))).line)
        self.assertEqual("新芽山谷，14:28 停的。前面 1 段已经飞完了。", view(facts(last=last(ended="error"))).line)

    def test_nothing_to_carry_on(self):
        for run, f in ((last(ended="done"), {}), (last(end="2026-12-22 03:59:00"), {}), (last(seg=1), {}), (last(seg=None), {}),
                       (last(), dict(choice="弗利斯城邦")),
                       (last(), dict(route="mine")),
                       (last(whole=False), {})):               # 上一趟飞的是自己画的线，设置已经还回来了
            with self.subTest(run=run, f=f):
                self.assertEqual("ready", view(facts(last=run, **f)).id)
        for f in (dict(), dict(choice=BOTH), dict(choice="弗利斯城邦", done_today=frozenset(("xysg",)))):        # 从头来也是一样的飞法：不用问
            self.assertEqual("ready", view(facts(last=last(regions=("fls",), seg=1, choice=f.get("choice", "新芽山谷")), **f)).id, f)
        both = last(regions=("xysg", "fls"), seg=1, choice=BOTH)
        self.assertEqual("resume", view(facts(last=both, choice=BOTH)).id)               # 第二张的第 1 段，前面整整飞完了一张

    def test_counting_down(self):
        self.check(facts(phase="count", count=5, where="desk"), "count", "spin", "5 秒后开始，先别碰鼠标键盘", line="鼠标键盘马上归软件。要停按 F9。",
                   main=("先不开始", "cancel_count"))

    def test_opening_the_game(self):
        self.check(facts(phase="boot", step="locate"), "boot", "spin", "游戏开着，正在准备起飞", "正在准备起飞",
                   line="好了会自己开始跑，不用管它。现在：认你在哪")
        for step, word in dict(launcher="打开启动器", window="等游戏出来", world="进到能走动的画面").items():
            self.check(facts(phase="boot", step=step, link="linking"), "boot", "spin", "正在打开游戏，大约 3 分钟", "正在打开游戏",
                       line=f"好了会自己开始跑，不用管它。现在：{word}", main=("停止　F9", "stop_all"), linked="正在连游戏")

    def test_waiting_for_him_to_open_the_game(self):
        """用自己的桌面、游戏没开就点了开始。开着「自动启动游戏」的，软件会等到标题页替他点进去：再叫他点一次开始，点到的是「停止」。"""
        waits = facts(phase="boot", where="desk", link="none", located=False)
        on = self.check(waits, "boot", "spin", "在等你打开游戏", "等你打开游戏", main=("停止　F9", "stop_all"))
        self.assertIn("不用再点", on.line)
        self.assertIn("替你点「开始旅程」", on.line)
        self.assertNotIn("再点一次", on.line)
        for more in (dict(enter=False), dict(server="日服")):                                # 外服的标题页软件不碰
            off = view(replace(waits, **more)).line
            self.assertIn("再点一次开始", off)
            self.assertNotIn("替你", off)

    def test_waiting_for_him(self):
        """停在登录、剧情那里的时候，不能还写「不用管它」。原话照说，里面用户不懂的词换掉；弄好了软件自己看得出来，不用他回来点。"""
        got = self.check(facts(phase="boot", asks=SIGN_IN, link="linking"), "waits", "alert", "软件在等你，要你动一下手", "要你动一下手", tone="bad",
                         line="游戏要登录。请到「后台桌面」里登录，登好以后会自己接着进能走动的画面，最多等 10 分钟。", main=("去后台桌面", "go_game"), second=("停止", "stop_all"),
                         small="弄好以后什么都不用点，软件自己接着走。" + VIEW_ONLY)
        self.assertEqual(f"{got.say}：{got.line}", got.notify)
        self.assertEqual([("help", got.line, "go_game")], [(one.kind, one.line, one.buttons[0].do) for one in got.alerts], "翻在别的页上也看得到")
        self.assertEqual("waits", view(running(asks=SIGN_IN, doing="reopen")).id, "半路重开游戏，也会停在登录那里")
        self.assertEqual("切到游戏", view(facts(phase="boot", asks=SIGN_IN, where="desk")).main.text)

    def test_signed_out_by_the_game(self):
        """被顶下线、被查以后，软件不自己登回去。那一屏收起来以后，平常写「可以开始了」的地方写着为什么停，大按钮照旧，他亲手点了就是可以再进。"""
        out, title = kicked.Out("kicked", "重复登录"), "这个号在别的设备上登录了"
        why = "软件已经停下，不会自己登回去，免得把那边挤下线。要接着用，先在那边退出，再点一次开始。"
        self.assertEqual(f"{title}，{why}", kicked.words(out))
        for more, name, do in (({}, "ready", ("开始跑图", "start_run")), (dict(last=last()), "resume", ("接着上次跑（从第 2 段）", "resume_run", 2))):
            got = self.check(facts(out=out, **more), name, "alert", title, line=why, tone="bad", main=do, notify="")
            self.assertEqual([("help", title, why, ["go_help"])], [(one.kind, one.title, one.line, [button.do for button in one.buttons]) for one in got.alerts])
        for more in (dict(risk=False), dict(ending="stopped"), dict(ending="done", found=2), dict(ending="help:pc"), dict(watch=Watching(True, NOW)), dict(phase="run"),
                     dict(chore=ui_state.Chore(1, "看世界等级", ok=True, text="现在是世界等级 5。")), dict(owner="mcp:1")):
            with self.subTest(more):
                got = view(facts(out=out, **more))
                first = got.alerts[0]
                self.assertEqual(("out", title, why, ()), (first.kind, first.title, first.line, first.buttons), "那一块在说别的，这一条到处都挂着，没有「知道了」")
        got = view(facts(out=kicked.Out("upkeep", "服务器正在维护中")))
        self.assertEqual(("停下来的时候，游戏服务器在维护", "开了以后再点一次开始。"), (got.say, got.line), "过了一夜也还挂着，说不准现在还在不在维护")
        self.assertEqual((), view(facts(out=out, phase="count", count=5)).alerts, "他刚点过开始，正数着秒：照「再点一次开始」去点，就把刚才的取消了")
        told = kicked.words(out).replace("再点一次开始", "再试一次")
        chored = view(facts(out=out, chore=ui_state.Chore(1, "看一遍家园", ok=False, text=told)))
        self.assertEqual((told, ["help"]), (chored.line, kinds(chored)), "作业那一块自己写着的，首页上不说两遍")
        self.assertEqual((title, told.removeprefix(f"{title}，")), (chored.alerts[0].title, chored.alerts[0].line))
        self.assertEqual(("alert", title, told), (chored.dot, chored.say, chored.notify), "作业在后台做，他多半没在看")
        self.assertEqual(["help"], kinds(view(over("help:kicked", out=out, ending_text=kicked.words(out)))), "刚停下的那一趟也一样")

    def test_when_he_has_to_close_the_box_himself(self):
        """用自己的桌面玩的、关了自动进游戏的，那个框软件不替他关，也不替他登进去。只叫他「回来点大按钮」的话，头一下一定不成。"""
        for kind in ("kicked", "upkeep"):
            for more, own in (({}, False), (dict(where="desk"), True), (dict(enter=False), True)):
                with self.subTest(kind, **more):
                    steps = view(over(f"help:{kind}", out=kicked.Out(kind), **more)).steps
                    said = " ".join(step.text for step in steps)
                    self.assertEqual((own, own), ("点那个提示右上角的 ×，自己登进去" in said, any(step.go for step in steps)), "还要带他过去")
                    self.assertFalse(own and "软件会关掉那个提示" in said)

    def test_the_box_he_has_not_closed_yet(self):
        """他听过缘故、又点了开始，那个框还在、软件又不替他关：说的是「点它右上角的 ×」。首页、提醒条、通知都照这一句，不能旁边还写着「再点一次开始」。"""
        still = kicked.STILL.format(go="到后台桌面里")
        self.assertEqual("popup", classify(still))
        self.assertEqual([True, True], [ui_state.CROSS in text for text in (kicked.STILL, STILL_THERE)], "靠这几个字认出说的是那个框")
        for out in (kicked.Out("barred", "已被封禁"), kicked.Out("kicked", "重复登录")):
            run = view(over("help:popup", out=out, ending_text=still))
            chored = view(facts(out=out, chore=ui_state.Chore(1, "看一遍家园", ok=False, text=still)))
            for got in (run, chored):
                with self.subTest(kind=out.kind, view=got.id):
                    self.assertEqual(["help"], [one.kind for one in got.alerts])
                    self.assertIn("右上角的 ×", got.alerts[0].line)
                    self.assertNotIn("再点一次开始", got.alerts[0].line)
            self.assertTrue(any("右上角的 ×" in step.text for step in run.steps), run.steps)
            self.assertEqual(("alert", "bad", f"游戏里有个窗口要你点。{ui_state._everyday(still)}"), (chored.dot, chored.tone, chored.notify))
            self.assertIn("自己进到能走动的画面", chored.line)
            other = view(facts(out=out, chore=ui_state.Chore(1, "看世界等级", ok=True, text="现在是世界等级 5。")))
            self.assertEqual(["out"], [one.kind for one in other.alerts], "作业说的是别的事，缘故照样挂着")
            for text in ("坐骑食物或饱腹不足，已暂停。", "需要手动登录。请到后台桌面里弄好，再试一次。"):
                other = view(facts(out=out, chore=ui_state.Chore(1, "看一遍家园", ok=False, text=text)))
                self.assertEqual((["out"], "ring", ""), (kinds(other), other.dot, other.notify), "为别的停下的，不能说成号被退出来了")
            for text in ("需要手动登录", ""):                                   # 空的：他说「不是这样」，自己改成了这一种
                self.assertEqual(["out", "help"], kinds(view(over("help:popup", out=out, ending_text=text))), "也归在这一种，说的却是另一件事，缘故照样挂着")

    def test_what_the_game_said_when_it_threw_him_out(self):
        """说账号、客户端有问题的，照抄游戏的原话：是哪一样有问题，只有它说得清。"""
        for kind, said, words in (("barred", "客户端行为检测异常 断开连接", "游戏断开了连接，说：『客户端行为检测异常 断开连接』"), ("signed_out", "某某原因", "游戏把号退出来了，说：『某某原因』")):
            out = kicked.Out(kind, said)
            whole = kicked.words(out)
            self.assertTrue(whole.startswith(words), whole)
            for text in (whole, f"没跑完（{whole}）：新芽山谷，用时 9 分钟，1/2 段到了终点。"):       # 断线重连时才被查的，总结说在后面，里头也裹着这句
                got = view(over("help:barred", out=out, ending_text=text))
                self.assertEqual(("barred", "停下来了，要你帮个忙：游戏自己断开了连接", whole), (got.case, got.say, got.line))
                self.assertTrue(got.steps[0].text.startswith("先别用自动操作。去后台桌面"), got.steps[0].text)
            got = view(over("help:barred", out=out, flown="hunt", hunt=HUNT, carry=None, told=f"{whole}这次用了 12 分钟，打了 30 只。"))
            self.assertEqual((whole, "这次用了 12 分钟，打了 30 只。"), (got.line, got.small), "同一句不写两遍")
            got = view(over("help:barred", out=out, flown="eggs", picking="弗利斯城邦", carry=None, told=f"没捡完（{whole}）：弗利斯城邦，用时 3 分钟，一个都没捡到。"))
            self.assertEqual("弗利斯城邦，用时 3 分钟，一个都没捡到。", got.small, "原话里自己就有冒号")
        self.assertEqual("停下来的时候，游戏服务器在维护，进不去。软件不会自己反复去试。", view(over("help:upkeep", ending_text=kicked.SAYS["upkeep"])).line)

    def test_going_to_one_place(self):
        there = running(flown="goto", going="唤雷遗迹传送点", seg=None, total=None, pct=None, left=None, next=None)
        got = self.check(there, "run", "spin", "正在飞去唤雷遗迹传送点", "正在飞过去", line="到了就停在那里的上空，不落地，也不捡东西。", main=("停止　F9", "stop_all"))
        self.assertEqual(["离地", "这趟新发现", "被挡住"], [one.name for one in got.numbers], "估不出还要几分钟，就不写")
        self.assertEqual("self", view(replace(there, doing="portal")).id)
        told = "没跑完（路上有东西挡着，绕不过去）：没到唤雷遗迹传送点（新芽山谷），停在离它约 77 米的地方。"
        self.check(over("done", flown="goto", told=told, reason="路上有东西挡着，绕不过去", carry=None), "done", "ring", "没能飞到",
                   line="路上有东西挡着，绕不过去。没到唤雷遗迹传送点（新芽山谷），停在离它约 77 米的地方。", main=("再去一次", "go_again"), second=("知道了", "quit"))
        self.check(over("stopped", flown="goto", carry=None), "stopped", "ring", "停好了，按键都松开了", line="你点了停止。", main=("再去一次", "go_again"),
                   second=("开始跑图", "start_run"))
        there = view(over("done", flown="goto", told="跑完了：到了唤雷遗迹传送点（新芽山谷），停在那里。", carry=None, last=last(route="goto", whole=False), before=last()))
        self.assertEqual(("知道了", "接着上次跑（从第 2 段）"), (there.main.text, there.second.text), "从头跑起来的话，没跑完的那趟就接不回去了")
        for ending, main in (("help:dropped", ("再去一次", "go_again", None)), ("help:setting", ("我改好了，再试一次", "go_again", None)), ("help:desk", ("重新打开后台桌面", "reconnect", "goto"))):
            with self.subTest(ending):
                button = view(over(ending, flown="goto", carry=3)).main
                self.assertEqual(main, (button.text, button.do, button.arg), "弄好了是再去那一处，不是跑整张图")
        self.assertEqual("go_again", view(over("found", flown="goto", caught=STAR, carry=None)).second.do)

    def test_running(self):
        got = self.check(running(), "run", "spin", "新芽山谷 43%，大约还要 24 分钟", "正在跑图，不用管它", pct=43,
                         line="新芽山谷，第 2 段，共 3 段。跑完接着去弗利斯城邦。", main=("停止　F9", "stop_all"), small="停下会马上松开所有按键。",
                         note="你可以接着用电脑，游戏在后台跑。")
        self.assertEqual([("24 分钟", "大约还要", ""), ("28 米", "离地", "按地形算的"), ("2 只", "这趟新发现", ""), ("1 次", "被挡住", "都自己绕开了")],
                         [(one.value, one.name, one.note) for one in got.numbers])
        self.assertEqual("stop", got.main.tone)

    def test_running_on_my_desktop(self):
        self.check(running(where="desk", next=None), "run", "spin", "新芽山谷 43%，大约还要 24 分钟", "正在跑图，先别碰鼠标键盘",
                   line="新芽山谷，第 2 段，共 3 段。", note="鼠标键盘现在归软件，先别碰。")

    def test_numbers_we_are_not_sure_of(self):
        def numbers(**more):
            return [(one.value, one.note) for one in view(running(**more)).numbers]
        self.assertEqual(("约 28 米", "估的，可能差很多"), numbers(height_from="guess")[1])
        self.assertEqual(("还不知道", "没在飞的时候量不了"), numbers(height=None, height_from="")[1])
        self.assertEqual(("没在量", "这趟不骑坐骑"), numbers(height=None, height_from="foot")[1])
        self.assertEqual(("24 分钟", "先估的"), numbers(left_sure=False)[0])
        self.assertEqual(("不到 1 分钟", ""), numbers(left=0)[0])
        self.assertEqual(("第一次跑，还估不准", ""), numbers(left=None)[0])
        self.assertEqual(("0 次", ""), numbers(blocked=0)[3])

    def test_ride_put_back_stays_on_the_home_page(self):
        """「骑乘方式」替他改过来的，这一趟一直写着；真出过什么事的，先说那件事。"""
        words = "「骑乘方式」已经改成「长按空格」。别的飞不起来，或者高度算不准。"
        self.assertEqual(words, view(running(ride=True)).recent)
        self.assertEqual("刚才：14:28 被挡了一下，自己绕开了", view(running(ride=True, recent=("14:28", "dodge"))).recent)
        self.assertEqual("", view(running()).recent)
        self.assertNotIn(words, view(facts(ride=True)).recent, "没在跑就不说了")

    def test_flying_high_stays_on_the_home_page(self):
        """没贴着地面飞的，一直写着会怎样、怎么改；刚才出过什么事、正在绕开东西，都不挤掉它。"""
        for high in ("off", "none", "route"):
            words = view(running(high=high, high_map="xysg")).high
            with self.subTest(high):
                self.assertTrue(words.startswith("这趟没贴着地面飞，山多的地方会飞很高"), words)
                self.assertRegex(words, "自动跑图|更新和关于|更新游戏", "要点哪里")
                self.assertEqual(words, view(running(high=high, high_map="xysg", recent=("14:28", "dodge"), doing="dodge")).high)
        self.assertIn("用不上新芽山谷的地形数据", view(running(high="none", high_map="xysg", maps=("xysg", "fls"))).high, "回头去前一张图补漏，说的是那一张")
        self.assertIn("不骑坐骑", view(running(high="foot")).high)
        self.assertEqual("", view(running()).high)
        self.assertEqual("", view(over("done", high="off")).high, "跑完了就不说了")

    def test_every_reason_the_task_gives_has_words(self):
        from src.tasks.KiboRouteTask import NOT_LOW
        for why in NOT_LOW:
            self.assertTrue(view(running(high=why)).high)

    def test_running_sentence_when_time_is_short_or_unknown(self):
        self.assertEqual("新芽山谷 99%，还要不到 1 分钟", view(running(pct=99, left=0)).say)
        self.assertEqual("新芽山谷 43%", view(running(left=None)).say)
        got = view(running(pct=None, seg=None, total=None, left=None, flown="mine", maps=()))
        self.assertEqual(("正在跑图", "跑的是你画的路线。"), (got.say, got.line))

    def test_software_is_dealing_with_it(self):
        for doing, word in dict(dodge="正在绕开障碍", portal="正在传送", locate="正在认你在哪", backfill="正在回头补漏看的地方",
                                reopen="游戏掉线正在重开（第 2 次，最多 2 次）", rejoin="后台桌面断了一下，正在等它接上").items():
            self.check(running(doing=doing, nth=2), "self", "spin", f"新芽山谷 43%，{word}", "正在跑图，不用管它", line=f"{word}。不用你动手。",
                       main=("停止　F9", "stop_all"))

    def test_what_just_happened(self):
        self.assertEqual("刚才：14:28 被挡了一下，自己绕开了", view(running(recent=("14:28", "dodge"))).recent)

    def test_paused(self):
        self.check(running(phase="pause", keys_up=True), "pause", "pause", "暂停了，按键都松开了", "暂停了", line="角色停在原地。停在新芽山谷第 2 段。",
                   main=("接着跑", "resume_run"), second=("停止", "stop_all"), small="暂停 30 分钟没动静就自己停下。")
        got = view(running(phase="pause"))                       # 任务没说会松键，就不能说「都松开了」
        self.assertNotIn("松开了", got.say)
        self.assertIn("不一定松开", got.line)

    def test_the_pause_key_is_written_beside_the_stop_key(self):
        for more in (dict(), dict(flown="goto", going="甲"), dict(egg=(1, 5))):
            with self.subTest(more):
                self.assertIn("暂停按 F10。", view(running(pause_key="F10", **more)).small)
                self.assertNotIn("暂停按", view(running(**more)).small, "没定、被占着的不写")
        for where in ("back", "desk"):
            self.assertIn("暂停按 F10。", view(replace(hunting(), where=where, pause_key="F10")).small)
            self.assertIn("暂停按 F10。", view(facts(where=where, pause_key="F10")).small, "准备好了那一屏")
            lines = view(facts(where=where, ran_before=False, setup=frozenset({"where", "game", "risk"}), pause_key="F10")).then
            self.assertEqual(1, sum("；暂停按 F10" in line for line in lines), lines)
        self.assertEqual("接着跑　F10", view(running(phase="pause", keys_up=True, pause_key="F10")).main.text)

    def test_asked_to_pause_but_still_opening_the_game(self):
        """停不下来的时候，不能写「暂停了」。"""
        for more in (dict(phase="boot"), dict(doing="reopen", nth=1)):
            got = view(running(hold=True, keys_up=True, **more))
            self.assertIn(got.id, ("boot", "self"))
            self.assertTrue(got.say.endswith("，进去以后就停"), got.say)
            self.assertNotIn("暂停了", got.say + got.title)
            self.assertIn("停不下来", got.small)
            self.assertEqual((("不停了", "resume_run"), "stop_all"), ((got.second.text, got.second.do), got.main.do))

    def test_found_one_and_flying_on(self):
        got = self.check(running(fresh=(STAR,), flash=True), "run", "star", "新芽山谷 43%，又发现一只特殊奇波", "正在跑图，不用管它")
        self.assertEqual(("found", "又发现一只特殊奇波", "新芽山谷，唤雷遗迹传送点东边 120 米，14:32，大约差 4 米。已经记下来了，跑图没有停。"),
                         (got.alerts[0].kind, got.alerts[0].title, got.alerts[0].line))
        self.assertEqual([("在地图上看", "see_place", STAR), ("知道了", "ok_found", ("m1",))], [(b.text, b.do, b.arg) for b in got.alerts[0].buttons])
        two = view(running(fresh=(STAR, replace(STAR, id="m2")), flash=True)).alerts[0]
        self.assertEqual(("又发现 2 只特殊奇波", ("m1", "m2")), (two.title, two.buttons[1].arg))
        later = view(running(fresh=(STAR,)))                     # 10 秒以后：那句话变回来，星还挂着
        self.assertEqual(("star", "新芽山谷 43%，大约还要 24 分钟"), (later.dot, later.say))

    def test_found_one_and_stopped(self):
        f = over("found", caught=STAR, fresh=(STAR,), here=(4533, 1915))
        got = self.check(f, "found_stop", "star", "发现一只特殊奇波，停下来了", tone="found",
                         line="新芽山谷，唤雷遗迹传送点东边 120 米。14:32 看到的，离你大约 120 米。", main=("去后台桌面，我来抓", "go_game"),
                         second=("不抓了，接着跑", "resume_run", 2), small="位置已经记好了，不会丢。" + VIEW_ONLY)
        self.assertIn("角色停在附近", got.alerts[0].line)
        desk = view(replace(f, where="desk", here=None))
        self.assertEqual(("切到游戏，我来抓", "位置已经记好了，不会丢。"), (desk.main.text, desk.small))
        self.assertTrue(desk.line.endswith("14:32 看到的。"))

    def test_stopping(self):
        got = self.check(running(phase="stopping"), "stopping", "spin", "正在停下，先松开按键", "正在停下", line="先松开所有按键。")
        self.assertEqual(("正在停下…", False), (got.main.text, got.main.on))

    def test_stopped(self):
        self.check(over("stopped"), "stopped", "ring", "停好了，按键都松开了", line="你点了停止。停在新芽山谷第 2 段，用了 43 分钟，发现 2 只，都存好了。",
                   main=("接着跑（从第 2 段）", "resume_run", 2), second=("从头跑", "start_run"))
        self.check(over("stopped", seg=1, carry=None), "stopped", "ring", "停好了，按键都松开了", main=("再跑一趟", "start_run"), second=None)
        early = dict(maps=(), seg=None, carry=None, found=0, minutes=0)
        self.check(over("stopped", **early), "stopped", "ring", "你点了停止，还没起飞", line="", main=("开始跑图", "start_run"), second=None)
        self.assertTrue(view(over("taken")).line.startswith("别的程序接手，这趟就停了。停在新芽山谷第 2 段"))
        self.assertEqual("别的程序接手，这趟就停了。还没起飞。", view(over("taken", **early)).line)

    def test_my_own_line_is_not_a_whole_map(self):
        """画的线、录的路线停在半路：它的第几段和整张图的对不上，不写段号，也不给「接着跑」。"""
        got = self.check(over("stopped", flown="recorded", carry=None), "stopped", "ring", "停好了，按键都松开了",
                         line="你点了停止。跑的是一条自己的线，用了 43 分钟，发现 2 只，都存好了。", main=("再跑一趟", "start_run"), second=None)
        self.assertNotIn("段", got.line)
        done = view(over("done", flown="recorded", carry=None, reached=(1, 1), missed=0))
        self.assertEqual("跑的是一条自己的线，用了 43 分钟。没有漏掉的点。", done.line)
        self.assertEqual("跑的是一条自己的线。", view(running(flown="recorded")).line)
        self.assertEqual("跑的是今天还没看过的地方。", view(running(flown="auto")).line)
        self.assertNotIn("段", view(over("help:hungry", flown="mine", carry=None)).small)

    def test_a_planned_route(self):
        """「让软件规划」：飞哪张图看得见；几分钟说不准就不写；一段都没有要飞的是看完了，不是出了岔子。"""
        ready = facts(route="auto", choice="弗利斯城邦", low=15)
        self.assertEqual([("弗利斯城邦", "", True)], [(one.value, one.note, one.picked) for one in ui_state.choices(ready) if one.picked])
        self.assertIn("弗利斯城邦今天还没看过的地方", ui_state._plan(ready))
        self.assertIn("两张图今天还没看过的地方".replace("两张图", "弗利斯城邦、新芽山谷"), ui_state._plan(facts(route="auto", choice=BOTH, low=15)).replace("新芽山谷、弗利斯城邦", "弗利斯城邦、新芽山谷"))
        self.assertEqual("只飞没看过的，说不准", ui_state._numbers(running(flown="auto", left=None))[0].value)
        for more in (dict(low=None), dict(bare=("fls",))):                   # 排不了的，点下去飞的是默认路线：不能还说只飞没看过的
            off = replace(ready, **more)
            self.assertIn("默认路线", ui_state._plan(off))
            self.assertNotIn("今天还没看过的地方", ui_state._plan(off))
            self.assertEqual(["弗利斯城邦"], [one.value for one in ui_state.choices(off) if one.picked], "选着的那张照样看得出")
        self.assertIn("今天还没看过的地方", ui_state._plan(facts(route="auto", choice=BOTH, low=15, bare=("fls",))), "另一张排得出来")
        done = view(over("done", flown="auto", maps=(), seg=None, total=None, found=0, minutes=0, carry=None))
        self.assertEqual(("done", "没有要飞的了", "quit"), (done.id, done.title, done.main.do))
        self.assertNotIn("0 分钟", done.line)

    def test_finished(self):
        f = over("done", reached=(3, 3), missed=4, seg=3, carry=None, done_today=frozenset(("fls",)))
        self.check(f, "done", "check", "跑完了，发现 2 只", line="新芽山谷，用了 43 分钟，3 段都到了终点。漏了 4 个点。", main=("看这 2 只", "see_found"),
                   second=("再跑一趟", "start_run"), notify="跑完了，新芽山谷，发现 2 只")
        self.check(replace(f, found=0, missed=0), "done", "check", "跑完了，这趟没遇到特殊奇波", main=("再跑一趟", "start_run"), second=None,
                   line="新芽山谷，用了 43 分钟，3 段都到了终点。没有漏掉的点。", notify="跑完了，新芽山谷，没遇到特殊奇波")
        self.assertEqual("新芽山谷，用了 43 分钟，2 段到了终点，有 1 段中间跳过了。", view(replace(f, reached=(2, 3), missed=None)).line)
        self.assertEqual("用了 43 分钟。", view(replace(f, reached=(), missed=None)).line)

    def test_only_one_of_the_two_maps_was_flown(self):
        """第一次用，软件先替他选成了只跑新芽山谷。跑完了要说另一张没跑，给个按钮换过去；两张今天都跑过的不提。"""
        f, go = over("done", reached=(3, 3), missed=0, seg=3, carry=None), ("换弗利斯城邦跑", "pick_map", "弗利斯城邦")
        said = lambda got: (got.second.text, got.second.do, got.second.arg)
        self.assertTrue(view(f).line.endswith("弗利斯城邦今天还没跑。"), view(f).line)
        self.assertEqual(go, said(view(f)))
        self.assertEqual(go, said(view(replace(f, found=0, marked=0, today=2))))
        for more in (dict(done_today=frozenset(("fls",))), dict(maps=("xysg", "fls")), dict(flown="mine"), dict(daily=(BOTH, "run"))):
            got = view(replace(f, **more))
            self.assertNotIn("还没跑", got.line, more)
            self.assertNotEqual("pick_map", got.second and got.second.do, more)
        # 今天跑到一半停过的：不能说「还没跑」
        for seg, said in ((1, "弗利斯城邦今天还没跑。"), (4, "弗利斯城邦今天只跑到第 4 段。")):
            got = view(replace(f, flights=(("xysg", Flown(True), 3), ("fls", Flown(False, seg), 5))))
            self.assertTrue(got.line.endswith(said), got.line)
            self.assertEqual(go, (got.second.text, got.second.do, got.second.arg))

    def test_off_catching_one(self):
        """飞过去抓的时候，说在做什么、做到哪一步；百分比和几个数照旧。"""
        for more in ({}, dict(doing="portal"), dict(flash=True, fresh=(STAR,)), dict(pct=None, left=None)):
            f = running(catching="正在落到它旁边", **more)
            got, plain = view(f), view(replace(f, catching=""))
            self.assertEqual(("正在去抓一只特殊奇波", "正在去抓一只特殊奇波", "正在落到它旁边。"), (got.say, got.title, got.line), more)
            self.assertEqual((plain.pct, plain.numbers, plain.main), (got.pct, got.numbers, got.main))
        self.assertEqual("新芽山谷，唤雷遗迹传送点东边 120 米，14:32。已经记下来了，软件正去抓它。",
                         view(running(catching="正在飞过去", fresh=(STAR,))).alerts[0].line)
        asked = view(running(catching="正在用星结卡抓", asks="人还在星结界面里，请按一下 Esc"))
        self.assertEqual("waits", asked.id, "停着等他动手的，先说要他做什么")

    def test_finished_says_what_was_caught(self):
        catches = tuple(Catch(f"m{i}", "xysg", 0., 0., how) for i, how in enumerate(("caught", "spared", "left", "unsure", "gone")))
        f = over("done", reached=(3, 3), missed=0, seg=3, carry=None, catches=catches, done_today=frozenset(("fls",)))
        self.assertEqual("新芽山谷，用了 43 分钟，3 段都到了终点。没有漏掉的点。抓到 1 只特殊奇波。留给你 3 只。", view(f).line)
        self.assertNotIn("抓到", view(replace(f, catches=catches[1:2])).line)
        self.assertNotIn("留给你", view(replace(f, catches=catches[:1])).line)

    def test_nothing_new_is_not_nothing_there(self):
        """今天的特殊奇波都是之前记过的，这趟又看到了一遍。写「没发现」就错了，写「没有新的」。"""
        for f in (over("stopped", found=0), over("help:hungry", found=0), over("done", found=0, reached=(3, 3)), over("stopped", found=0, flown="recorded", carry=None)):
            got = view(replace(f, today=3))
            said = "".join((got.say, got.line, got.small, got.notify))
            self.assertIn("没有新的", said)
            self.assertNotIn("没发现", said)
            self.assertNotIn("0 只", said)
        self.assertEqual("这趟新发现", view(running()).numbers[2].name)

    def test_a_chore(self):
        """看一遍家园、换世界等级这些作业，状态条也要写正在做什么、做成了没有，也停得掉。"""
        from src.ui.ui_state import Chore
        doing = Chore(1, "看一遍家园", "点开第 3 座")
        got = self.check(facts(chore=doing), "chore", "spin", "正在看一遍家园：点开第 3 座", "正在看一遍家园", line="点开第 3 座。", main=("停止　F9", "stop_all"))
        self.assertEqual("正在看一遍家园", view(facts(chore=replace(doing, said=""))).say)
        self.check(facts(chore=replace(doing, halt=True)), "stopping", "spin", "正在停下，先松开按键", "正在停下", main=None if got is None else ("正在停下…", ""))
        done = replace(doing, ok=True, text="家园看完了：5 座小屋，缺 3 个人。")
        self.check(facts(chore=done), "chored", "check", "家园看完了：5 座小屋，缺 3 个人", "看一遍家园，做完了", line=done.text, main=("开始跑图", "start_run"),
                   second=("知道了", "quit"))
        failed = replace(doing, ok=False, text="「看一遍家园」没做完：没看到家园的按钮。")
        self.check(facts(chore=failed), "chored", "ring", "「看一遍家园」没做完：没看到家园的按钮", "看一遍家园，没做完", line=failed.text)
        self.check(facts(chore=replace(failed, halt=True)), "chored", "ring", "你点了停止，看一遍家园没做完", line=failed.text)
        self.assertEqual((), view(facts(chore=failed)).alerts, "作业没做成不是出了事，不出红条")

    def test_watching(self):
        on = Watching(True, NOW)
        self.check(facts(watch=on), "watch", "eye", "正在帮你盯着，只看不动", "正在帮你盯着", line="你玩你的。见到特殊奇波，软件会记下来叫你一声。",
                   main=("不盯了", "watch_off"), second=("改成自动跑图", "start_run"), small="不碰鼠标键盘，所以不用勾风险。")
        self.assertIn("先别盖住它", view(facts(watch=replace(on, why="blind"))).say)
        self.assertIn("打开游戏", view(facts(watch=replace(on, why="blind"), link="none")).say)
        self.assertIn("小地图", view(facts(watch=replace(on, why="lost"))).line)
        self.assertEqual("watch", view(facts(watch=on, risk=False, ran_before=False)).id)            # 只看不动，没勾风险也能用

    def test_another_program_is_at_it(self):
        """别的程序占着的时候，哪里都不能还写着「准备好了，可以开始」（原型验收第 9 条）。"""
        got = self.check(facts(owner="自动捡蛋"), "remote", "link", "别的程序正在操作 ok-kibo：自动捡蛋", "别的程序正在操作 ok-kibo", ticks=(),
                         main=("停止　F9", "stop_all"), second=None, small="断开以后，ok-kibo 又归你用。",
                         line="是「自动捡蛋」，它可能在动鼠标键盘。不认识的话就点「停止」，马上断开。")
        self.assertFalse(any("准备好了" in text for text in (got.say, got.title, got.line, got.small)))
        self.assertEqual(("owner", "是「自动捡蛋」。不认识的话就断开。", "cut_owner"), (got.alerts[0].kind, got.alerts[0].line, got.alerts[0].buttons[0].do))
        self.assertEqual("别的程序正在操作 ok-kibo：电脑上的编程助手", view(facts(owner="mcp:0f3c9a")).say)

    def test_ai_at_the_controls(self):
        self.check(facts(ai="换下一只奇波"), "ai", "link", "AI 正在帮你操作：换下一只奇波", "AI 正在帮你操作", line="它选了：换下一只奇波。按键由软件来按。",
                   main=("停止　F9", "stop_all"), small="停下以后，权限自动退回「只给建议」。")

    def test_a_finished_run_with_unclear_ones_does_not_say_none(self):
        """跑完了，还有几只只在小地图边上看到过：不能说没遇到。"""
        done = over("done", found=0, likely=4, unsure=3, maps=("fls",), reached=(11, 11), missed=0, carry=None)
        got = view(done)
        self.assertEqual("跑完了，弗利斯城邦，可能有 3 只没看清", got.notify)
        self.assertEqual("跑完了，这趟没遇到特殊奇波", view(replace(done, unsure=0)).title, "以前那几趟的、别的图上的，不算在这一趟头上")
        self.assertEqual("跑完了，这趟没遇到特殊奇波", view(replace(done, likely=0)).title, "后来都看清了")
        for ending in ("stopped", "help:stuck"):
            shown = view(over(ending, found=0, likely=1, unsure=1))
            self.assertIn("可能有 1 只没看清", shown.line + shown.small)
            self.assertNotIn("没遇到", shown.line + shown.small)
        self.assertEqual("跑完了，可能有 3 只没看清", got.title)
        self.assertEqual(("see_likely", ("fls",)), (got.main.do, got.main.arg))
        self.assertIn("发现 1 只，都存好了，可能还有 1 只没看清", view(over("stopped", found=1, likely=1, unsure=1)).line)
        self.assertIn("去这里", got.small)
        self.assertIn("另外可能还有 3 只", view(replace(done, found=1)).small)

    def test_other_reminders(self):
        self.assertEqual(("reopen", "第 1 次，最多 2 次。打开以后从第 2 段接着跑，不用管它。"),
                         (lambda one: (one.kind, one.line))(view(running(doing="reopen")).alerts[0]))
        one = view(running(maybe=STAR, likely=2)).alerts[0]
        self.assertEqual(("maybe", "可能还有 2 只"), (one.kind, one.title))
        self.assertIn("新芽山谷", one.line)
        self.assertEqual(("在地图上看", "see_likely"), (one.buttons[0].text, one.buttons[0].do))
        busy = view(running(owner="x", fresh=(STAR,), maybe=STAR, doing="reopen", live="card"))
        self.assertEqual(["help", "found", "owner", "reopen", "maybe"], [one.kind for one in busy.alerts])


class HelpTests(unittest.TestCase):
    """24 种要你帮忙，两种桌面，每一种都说得全。"""

    def test_the_switch_we_name_is_really_on_that_page(self):
        """「后台桌面」是框架自带的页，平时不收鼠标，右下角那个开关关了才点得进去。以前写的是「我来操作」，哪一页都没有这个按钮，人就卡在那里。"""
        import ok
        words = (Path(ok.__file__).parent / "ui/qt/i18n/zh_CN.ts").read_text("utf-8")
        name = re.search(r"<source>View only</source>\s*<translation>(.*?)</translation>", words)[1]
        for key in ("state.view_only", "state.help.go_back"):
            self.assertIn(f"右下角的「{name}」", TEXTS[key])
        self.assertEqual([], [key for key, text in TEXTS.items() if "点「我来操作" in text])

    def test_says_where_it_stopped_and_what_to_do(self):
        """开跑前走不回去时停下的那些话，专门写给人看：停在哪，拿来当说明；请他做什么，当第二步。软件内部的说法不这么写，照旧用写好的那几句。"""
        got = view(over("help:popup", ending_text="你在副本里，退出会丢掉进度。请自己打完或退出来，再点继续。"))
        self.assertEqual(("停下来了，要你帮个忙：你在副本里，退出会丢掉进度", "你在副本里，退出会丢掉进度。", "处理好了，接着跑"), (got.say, got.line, got.main.text))
        self.assertEqual(["去后台桌面，把右下角的「仅查看」关掉", "自己打完或退出来", "弄好了，回来点下面的大按钮"], [step.text for step in got.steps])
        self.assertEqual("go_game", got.steps[0].go.do)
        self.assertEqual(["请自己打完或退出来。"], [one.line for one in got.alerts], "停在哪，提醒条的上一行已经写了；这一行写要他做什么")
        self.assertEqual(["按 Esc 退出背包，回到能走动的画面", "到后台桌面里登录，再点「开始旅程」，进到能走动的画面"], [view(over("help:popup", ending_text=text)).steps[1].text for text in (
            "游戏停在「背包」，按了 3 次 Esc 都没有反应。请按 Esc 退出背包，回到大世界后再点继续。", "游戏要手动登录。请到后台桌面里登录，再点「开始旅程」，进到大世界后再点开始")])
        spoken = [text for text in RAW | MORE if ui_state._spoken(text)[1]]
        self.assertTrue(all(text in spoken for text in MORE if text.endswith("再点继续。")), "这种写法的，一句都不能漏")
        for text in ("需要人工确认登录、付费或弹窗", "等待游戏进入大世界超时，请在小地图可见后再点开始", "游戏掉线了。本趟已自动重开 2 次，不再重试，请检查网络或游戏后再开始"):
            self.assertNotIn(text, spoken)
        self.assertEqual(TEXTS["case.popup.line"], view(over("help:popup", ending_text="需要手动登录")).line)

    def test_open_on_his_own_desktop_is_not_sent_to_the_background_one(self):
        """要关的在他自己的桌面上，头一步不能叫他去后台桌面。"""
        from src.kibo.game_launcher import HERE, NOT_OPENED
        for text in (HERE["game_here"], HERE["launcher_here"], NOT_OPENED["window_here"], NOT_OPENED["running"]):
            with self.subTest(text):
                got = view(over("help:here", ending_text=text, maps=(), seg=None, carry=None, found=0))
                self.assertEqual((2, None, "start_run"), (len(got.steps), got.steps[0].go, got.main.do))
                self.assertEqual(text.partition("。")[0] + "。", got.line)
        for code in ("no_button", "no_window"):                  # 缘故在后台桌面里的，头一步就是去那里
            got = view(over("help:manual", ending_text=NOT_OPENED[code]))
            self.assertEqual((3, "go_game"), (len(got.steps), got.steps[0].go.do))

    def test_every_case_on_both_desktops(self):
        for case, where in product(HELP, ("back", "desk")):
            with self.subTest(case=case, where=where):
                got = view(over(f"help:{case}", where=where))
                self.assertEqual(("help", "alert", "bad", case), (got.id, got.dot, got.tone, got.case))
                self.assertTrue(got.say.startswith("停下来了，要你帮个忙："))
                self.assertIn(len(got.steps), (2, 3))
                self.assertTrue(got.line and got.main.text and got.notify == got.say)
                self.assertEqual(("今天不跑了", "quit"), (got.second.text, got.second.do))
                self.assertEqual("停在新芽山谷第 2 段，这趟发现 2 只，都存好了。接着跑就从这一段开始。", got.small)
                for step in got.steps:
                    self.assertNotIn("{", step.text)
                    if step.go:
                        self.assertEqual("切到游戏" if where == "desk" else "去后台桌面", step.go.text)
                        self.assertIn("切到游戏" if where == "desk" else "去后台桌面", step.text)

    def test_carry_on_from_where_it_stopped(self):
        self.assertEqual(("喂好了，接着跑", "resume_run", 2), (lambda b: (b.text, b.do, b.arg))(view(over("help:hungry")).main))
        got = view(over("help:popup", maps=(), seg=None, carry=None, found=0))                       # 还没起飞就被挡住
        self.assertEqual(("start_run", ""), (got.main.do, got.small))

    def test_two_that_need_more_than_carrying_on(self):
        self.assertEqual(("reconnect", 2), (lambda b: (b.do, b.arg))(view(over("help:desk")).main))
        admin = view(over("help:pc", ending_text="PC版需要管理员权限，请以管理员权限重启此应用！"))
        self.assertEqual("restart_admin", admin.main.do)
        self.assertEqual((True, False), tuple("接着跑" in got.small for got in (view(over("help:desk")), admin)), "用管理员重开，按下去不是接着跑")
        self.assertIn("管理员", admin.line)

    def test_which_setting_is_wrong(self):
        for text, word in {"显示设置自动HDR已打开, 可能导致任务运行异常!": "自动 HDR", "不支持当前分辨率800x600": "1920×1080",
                           "NVIDIA RTX HDR 已启用，可能导致功能异常！": "Alt 加 F3"}.items():
            self.assertIn(word, view(over("help:pc", ending_text=text)).steps[0].text)

    def test_which_game_settings_to_change(self):
        """不改就跑不成的那几处原样写出来；只是建议的不写，免得以为都非改不可。"""
        got = view(over("help:setting", ending_text=SETTINGS, maps=(), seg=None, carry=None, found=0))
        self.assertEqual(("停下来了，要你帮个忙：游戏里有设置要改", "我改好了，再试一次", "start_run"), (got.say, got.main.text, got.main.do))
        self.assertEqual("1. 按住空格召不出坐骑。请选「长按跳跃」，现在是「连续跳跃」。\n2. 小地图要锁定方向。请选「锁定方向」，现在是「锁定镜头」。", got.line)
        only = view(over("help:setting", ending_text=SETTINGS.replace("有 2 处", "有 1 处").replace("2. 小地图要锁定方向。请选「锁定方向」，现在是「锁定镜头」。\n", "")))
        self.assertEqual("按住空格召不出坐骑。请选「长按跳跃」，现在是「连续跳跃」。", only.line, "只有一处就不编号")
        self.assertTrue(view(over("help:setting")).line, "人自己点的这一种，没有原文可抄")
        hunted = view(over("help:setting", ending_text=SETTINGS, flown="hunt", carry=None))
        self.assertEqual(("我改好了，再试一次", "hunt_again"), (hunted.main.text, hunted.main.do))

    def test_who_has_the_keyboard(self):
        self.assertIn("给编程助手用的接口", view(over("help:busy", busy="给编程助手用的接口")).steps[0].text)
        self.assertNotIn("：", view(over("help:busy")).steps[0].text)

    def test_monthly_card_can_be_left_to_the_software(self):
        self.assertEqual("以后软件自己关", view(over("help:card")).switch)
        self.assertEqual("", view(over("help:card", month=True)).switch)

    def test_the_user_knows_better(self):
        """「不是这样？看看别的原因」：换成他说的那种，状态条、提醒条、首页说的是同一种。还在等的时候不给换，那是正看着画面认出来的。"""
        self.assertTrue(view(over("help:hungry")).others)
        self.assertFalse(view(running(live="card")).others)
        for kind, case in (("kicked", "kicked"), ("signed_out", "barred")):
            out = kicked.Out(kind, "重复登录")
            self.assertFalse(view(over(f"help:{case}", out=out, ending_text=kicked.words(out))).others, "照游戏的原话认的，没有别的原因可选")
            self.assertTrue(view(over("help:manual", out=out)).others, "又点了一次、没开成，那是另一件事，照样能改")

    def test_waiting_for_the_card_to_be_closed(self):
        """4 点的画面：任务没退，一直在等。人关掉以后它自己接着跑，不能让人再点一次开始。"""
        got = view(running(live="card"))
        self.assertEqual(("help", "stop_all", None), (got.id, got.main.do, got.second))
        self.assertIn("自己接着跑", got.steps[-1].text)

    def test_waiting_for_the_game_to_come_back_to_front(self):
        """在后台跑、被别的窗口盖住：要他帮忙。用自己的桌面、人切到别的窗口去了，不算出事：任务松开按键干等，切回来自己接着飞。"""
        got = view(running(live="covered"))
        self.assertEqual(("help", "covered", "stop_all", "去后台桌面"), (got.id, got.case, got.main.do, got.steps[0].go.text))
        self.assertIn("自己接着跑", got.steps[-1].text)
        got = view(running(live="covered", where="desk"))
        self.assertEqual(("away", "", "stop_all", "go_game", "text"), (got.id, got.case, got.main.do, got.second.do, got.tone))
        self.assertIn("自己接着跑", got.line)
        self.assertEqual([], kinds(got), "提醒条上不说「要你帮忙」")

    def test_asked_while_away_is_still_asked(self):
        """用自己的桌面，正问着他、停着等他的时候他本来就在看我们这边：问题和按钮一直在，不被「你切出来了」盖住，也不说成要他帮忙。"""
        away = dict(where="desk", live="covered")
        for name, f in (("asked", hunting(phase="ask", ask=SWEEP)), ("pause", replace(hunting(phase="paused", held="有个窗口我不敢替你点，请你看一眼。"), phase="pause", keys_up=True)),
                        ("waits", running(asks=SIGN_IN)), ("waits", facts(phase="boot", asks=SIGN_IN)), ("asked", replace(hunting(phase="ask", ask=SWEEP, closing=True), phase="stopping"))):
            with self.subTest(name):
                got = view(replace(f, **away))
                self.assertEqual(name, got.id)
                self.assertEqual(view(replace(f, where="desk")), got, "和没切走时一字不差")

    def test_stop_stays_where_it_was(self):
        """他切出来多半就是为了点停止：跑着的时候大按钮是停止，满 3 秒换成「你切出来了」，那个位置还得是停止，字也一样。"""
        for name, f in (("run", running()), ("egg", running(flown="eggs", picking="新芽山谷")), ("goto", running(flown="goto")), ("hunt", hunting(phase="fight")), ("aim", hunting(phase="act"))):
            with self.subTest(name):
                here, gone = view(replace(f, where="desk")), view(replace(f, where="desk", live="covered"))
                self.assertEqual(("away", "stop_all"), (gone.id, here.main.do))
                self.assertEqual(here.main, gone.main)
                self.assertEqual(("切到游戏", "go_game"), (gone.second.text, gone.second.do))
                small = view(replace(f, phase="pause", keys_up=True, where="desk", stand=standing.WHY["window"]))          # 最小化切出来的：框架停的，窗口回来它自己接着跑
                self.assertEqual(("pause", here.main, gone.second, standing.WHY["window"]), (small.id, small.main, small.second, small.line))
                his = view(replace(f, phase="pause", keys_up=True, where="desk"))
                self.assertEqual(("resume_run", "stop_all"), (his.main.do, his.second.do), "他自己按的暂停，要一直点得到「接着跑」")

    def test_letting_go_never_takes_the_place_of_stop(self):
        """用自己的桌面，收尾的时候「马上放手」点下去，等级就留在低的那一档。原来是停止、是「切到游戏」的那两个位置，什么时候都不许是它。"""
        late = {"没切走，刚切走还不满 3 秒": {}, "切走了": dict(live="covered"), "最小化了": dict(stand=standing.WHY["window"]), "月卡画面挡着": dict(live="card"),
                "掉线了": dict(doing="reopen"), "停在登录": dict(asks=SIGN_IN)}
        for tier in ("灵之星流", ""):
            for name, more in late.items():
                for ask in ((), SWEEP, self.KEEP):
                    with self.subTest(name, tier=tier, ask=ask[:1]):
                        got = view(replace(hunting(phase="clean", closing=True, tier=tier, ask=ask), phase="stopping", where="desk", **more))
                        self.assertNotIn("stop_all", [press.do for press in (got.main, got.second) if press is not None])
                        self.assertEqual(("马上放手", "stop_all", True), (got.extra.text, got.extra.do, got.extra.arg), "换成下面的一行小字，还点得到")
                        self.assertEqual("go_game" if got.id == "away" else "", got.main.do)
        got = view(replace(hunting(phase="clean", closing=True), phase="stopping", where="desk"))
        self.assertEqual(("正在收尾", False, None), (got.main.text, got.main.on, got.second))

    KEEP = "keep", "那只还没处理。", ("先不调", "调回去")

    def test_switched_away_while_hunting(self):
        """打群落切走了：说清手停了、角色可能挨打。瞄着的时候要他别点画面；收尾的时候写还差调回哪一档，底下那行小字是真能放手的那种。"""
        away = dict(where="desk", live="covered")
        got = view(replace(hunting(phase="fight"), **away))
        self.assertEqual(("away", "go_game", ("stop_all", None)), (got.id, got.second.do, (got.main.do, got.main.arg)))
        for words in ("按键都松开了", "停手", "可能会挨打", "自己接着打", "3 分钟"):
            self.assertIn(words, got.line)
        got = view(replace(hunting(phase="act", caught=True), **away))
        self.assertIn("别点游戏画面", got.line)
        self.assertIn("任务栏", got.line)
        for phase in ("run", "stopping"):                      # 到点了自己收尾，他点了停止
            got = view(replace(hunting(phase="clean", closing=True), phase=phase, **away))
            self.assertEqual(("away", "还差一步：切回游戏，它才能把世界等级调回去"), (got.id, got.title))
            self.assertIn("「灵之星流」", got.line)
            self.assertEqual(("马上放手", "stop_all", True), (got.extra.text, got.extra.do, got.extra.arg), "写着停止的话，再点没反应")
            self.assertIn("自己", got.small)
            self.assertIn("「灵之星流」", got.notify)
        got = view(replace(hunting(phase="clean", closing=True, tier=""), phase="stopping", **away))
        self.assertNotIn("世界等级", got.title + got.line + got.small + got.notify)
        self.assertEqual(("stop_all", True), (got.extra.do, got.extra.arg))
        self.assertEqual("stopping", view(running(phase="stopping", **away)).id, "别的趟点了停止，就是在停，不说切走")

    def test_minimised_while_it_winds_down(self):
        """收尾的时候游戏被最小化：框架把软件停了，写着「要十几秒」就一直是那句。要说停着等他、怎么放回来，能放手；看门狗不数，不许说 3 分钟。"""
        gone = dict(phase="stopping", where="desk", stand=standing.WHY["window"])
        got = view(replace(hunting(phase="clean", closing=True), **gone))
        self.assertEqual(("away", "go_game", "stop_all", True), (got.id, got.main.do, got.extra.do, got.extra.arg))
        self.assertIn("最小化", got.line)
        self.assertNotIn("分钟", got.line)
        self.assertTrue(got.notify)
        self.assertNotIn("世界等级", view(replace(hunting(phase="clean", closing=True, tier=""), **gone)).title)
        self.assertEqual("closing", view(replace(hunting(phase="clean", closing=True), **{**gone, "where": "back"})).id)
        self.assertEqual("closing", view(replace(hunting(phase="clean", closing=True), **{**gone, "stand": ""})).id)

    def test_still_stopped_is_not_said_while_counting(self):
        """正数着秒，就是他点过开始了。别的时候，首页上不管摆着什么都挂着。"""
        for more, there in ((dict(phase="count", count=3), []), ({}, ["still"]), (dict(risk=False), ["still"]), (dict(ending="done"), ["still"]), (dict(owner="mcp:1"), ["owner", "still"])):
            with self.subTest(more):
                self.assertEqual(there, kinds(view(facts(still="back", **more))))

    def test_unknown_case_falls_back(self):
        self.assertEqual("other", view(over("help:以后才有的")).case)


class ToastTests(unittest.TestCase):
    """任务自己弹的那些，还在跑的时候换成一句人话。"""

    def test_said_by_somebody_else_already(self):
        for text in ("发现特殊奇波 @ (4351, 1160)，已记录", "整图全部跑完", DONE, HALTED, "整图已跑到末段，部分点段已跳过", "Stopped", "", None):
            self.assertEqual("", ui_state.toast(text))

    def test_short_words_for_trouble(self):
        self.assertEqual("游戏掉线了", ui_state.toast("游戏掉线了，自动重开游戏，之后从新芽山谷第 1/3 段重新开始（第 1 次）"))
        self.assertEqual("进入首领战斗，背离首领跑开脱战", ui_state.toast("进入首领战斗，背离首领跑开脱战"))

    def test_the_hunt_speaks_on_its_own_page(self):
        """流程问的、停的、总结的，那一块上都写着，不再弹一条点不了的小提示。只有开头说「这次不打谁」的那一句，别处没有。"""
        for said in ("有个窗口我不敢替你点，请你看一眼，处理好以后再点继续", "角色倒下了，没能自己复活。这次刷了 35 分钟", "有一只异色奇波，处理完告诉我：（抓到了 / 没抓到）"):
            self.assertEqual("", ui_state.toast(f"打群落：{said}"))
        for said in ("这次不打嘟噜：新芽山谷没有，弗利斯城邦有 1 处能去。", "世界等级：你选的是「灵之星流」，这个号最高只能选到「莹之星洄」，这一趟就在「莹之星洄」打", "谁上场打：2 号位上不来，这一处用现在在场的打。", "打得很慢。想换一位伤害高的，先停下来，再在单子的「谁上场打」里选。"):
            self.assertEqual(said, ui_state.toast(f"打群落：{said}"))

    def test_what_happened_to_a_caught_one_is_told_once(self):
        """去抓的那几句电脑右下角会弹，不再来一条小提示。"""
        self.assertEqual("", ui_state.toast("抓奇波：抓到了异色加多利，用掉 1 张卡。接着跑图。"))

    def test_waiting_for_him_is_said_by_the_front_page(self):
        for note in ASKS:
            self.assertEqual("", ui_state.toast(note), "首页写着，电脑右下角也弹，不再来一条小提示")


class OrderTests(unittest.TestCase):
    """同时符合几种时，取最前面的。两两都摆一遍。"""
    SHOWS = ("remote", "away", "help", "asked", "closing", "stopping", "count", "waits", "boot", "pause", "chore", "ai", "measure", "self", "run", "chored", "found_stop", "watch", "stopped", "unopened",
             "done", "first", "need", "resume", "ready")
    MAKES = dict(remote=dict(owner="x"), away=dict(phase="run", live="covered", where="desk"), unopened=dict(ending="unopened"), help=dict(ending="help:hungry"), asked=dict(phase="run", hunt=replace(HUNT, ask=SWEEP)),
                 closing=dict(phase="run", hunt=replace(HUNT, closing=True)), stopping=dict(phase="stopping"), count=dict(phase="count", count=3),
                 waits=dict(phase="boot", asks=SIGN_IN), boot=dict(phase="boot"), pause=dict(phase="pause"), ai=dict(ai="x"), measure=dict(phase="run", testing=True),
                 self=dict(phase="run", doing="portal"), run=dict(phase="run"),
                 found_stop=dict(ending="found"), watch=dict(watch=Watching(True, NOW)), stopped=dict(ending="stopped"), done=dict(ending="done"),
                 first=dict(ran_before=False, setup=frozenset()), need=dict(risk=False), resume=dict(last=last()), ready={},
                 chore=dict(chore=ui_state.Chore(1, "看一遍家园", "点开第 3 座")), chored=dict(chore=ui_state.Chore(1, "看世界等级", ok=True, text="现在是世界等级 5。")))

    def test_spec_order(self):
        self.assertEqual(self.SHOWS, tuple(name for name, _fits, _make in ui_state.ORDER))

    def test_alone(self):
        for name, more in self.MAKES.items():
            with self.subTest(name=name):
                self.assertEqual(name, view(facts(**more)).id)

    def test_every_pair(self):
        """一趟只有一种结局、一刻只在做一件事：抢同一个字段的凑不到一块，别的每一对都要对。"""
        met = 0
        for one, two in combinations(self.SHOWS, 2):
            a, b = self.MAKES[one], self.MAKES[two]
            if any(key in b and a[key] != b[key] for key in a):
                self.assertTrue({"phase", "ending", "chore"} & a.keys() & b.keys(), (one, two))
                continue
            met += 1
            with self.subTest(one=one, two=two):
                wins = two if (one, two) == ("away", "asked") else one          # 正问着他的，切没切走都先看得到那一问
                self.assertEqual(wins, view(facts(**{**b, **a})).id)
        self.assertGreater(met, 150)


ALL_DAY = BOTH, "run", "chest", "egg"


def tally(left, looked=0, opened=0, odd=0, reach=20, daily=8.7, special=0):
    from src.kibo.chest_book import Tally
    return Tally(opened, 0, odd, looked, left, reach, daily, special)


def today(xysg=1, fls=1, chests=(20, 29), eggs=((0, 0), (0, 0)), **more):
    """今天做到哪了：两张图各从第几段接着飞（0 是飞齐了）、还有几处宝箱没看、(还有几处蛋, 捡到几个)。"""
    from src.kibo.run_index import Flown
    flights = tuple((region, Flown(not seg, seg or 1), total) for region, seg, total in (("xysg", xysg, 9), ("fls", fls, 11)))
    return dict(flights=flights, stock=tuple((region, one if not isinstance(one, int) else tally(one, reach=most)) for region, one, most in zip(("xysg", "fls"), chests, (20, 29))),
                nests=tuple((region, *row) for region, row in zip(("xysg", "fls"), eggs) if any(row))) | more


class DailyViewTests(unittest.TestCase):
    """从「每天刷新」开始的那种趟：停在哪一样，大按钮都是接着做剩下的。别处开始的一个字都不变。"""

    def setUp(self):
        from src.kibo import chest_book
        self.enterContext(patch("src.kibo.egg_sightings.next_day", return_value="1 月 3 日凌晨 4 点"))
        self.enterContext(patch.object(chest_book, "READY", True))

    def press(self, button):
        return button.text, button.do, button.arg

    def test_what_is_left_is_counted_now(self):
        rest = lambda want=("run", "chest", "egg"), name=BOTH, **more: ui_state.rest_words(facts(**today(**more)), name, want)
        self.assertEqual("跑新芽山谷、跑弗利斯城邦、捡宝箱（49 处没看）、捡蛋", rest())
        self.assertEqual("跑弗利斯城邦（从第 8 段起）、跑新芽山谷", rest(("run",), fls=8), "停着的那张在前")
        self.assertEqual("跑弗利斯城邦、捡宝箱（29 处没看）、捡蛋（14 处）", rest(xysg=0, chests=(0, 29), eggs=((8, 0), (6, 0))))
        self.assertEqual("捡蛋（6 处）", rest(xysg=0, fls=0, chests=(0, 0), eggs=((0, 3), (6, 0))))
        self.assertEqual("", rest(xysg=0, fls=0, chests=(0, 0)))
        self.assertEqual("捡宝箱（20 处没看）", rest(("chest",), "新芽山谷"))

    def test_what_cannot_be_done_is_not_left(self):
        """没有地形、外服：做不了的那样不算还剩，不然按下去什么都不会开始。用自己的桌面，三样都做得了。"""
        whole = dict(xysg=0, fls=0, eggs=((8, 0), (6, 0)))
        rest = lambda **more: ui_state.rest_words(facts(**today(**whole), **more), BOTH, ("run", "chest", "egg"))
        self.assertEqual("捡宝箱（49 处没看）、捡蛋（14 处）", rest(where="desk"))
        self.assertEqual("捡宝箱（20 处没看）、捡蛋（8 处）", rest(bare=("fls",)))
        self.assertEqual("", rest(bare=("xysg", "fls")))
        self.assertEqual("捡宝箱（49 处没看）、捡蛋（14 处）", rest(server="日服"))
        with patch.dict("src.kibo.servers.CAN", {"ja": {"run": "open", "chest": "try"}}):
            self.assertEqual("捡宝箱（49 处没看）", rest(server="日服"), "还没做好的不算")
        from src.kibo import chest_book
        with patch.object(chest_book, "READY", False):
            self.assertEqual("捡蛋（14 处）", rest())

    def test_every_way_it_stops_goes_on_with_the_rest(self):
        on, more = ("接着做剩下的", "do_daily", ALL_DAY), dict(daily=ALL_DAY, rest="捡宝箱（29 处没看）、捡蛋（6 处）")
        for f in (over("stopped"), over("taken"), over("stopped", leftover=BOTH, at="chest", carry=None), over("stopped", flown="chest", carry=None, told="没捡完（你按了停止）：新芽山谷，用时 9 分钟，开了 5 个。"),
                  over("stopped", flown="eggs", picking="弗利斯城邦", carry=None, told=EGGS), facts(last=last()), facts()):
            got = view(replace(f, **more))
            with self.subTest(id=got.id, at=f.at):
                self.assertEqual(on, self.press(got.main))
                self.assertIn("还剩：捡宝箱（29 处没看）、捡蛋（6 处）。", got.small)
        got = view(replace(over("found", caught=STAR), **more))
        self.assertEqual(on, self.press(got.second))
        self.assertIn("还剩：", got.small)
        for case in HELP:
            for f in (over(f"help:{case}"), over(f"help:{case}", leftover=BOTH, eggs=2, carry=None), over(f"help:{case}", flown="chest", told="", carry=None)):
                got = view(replace(f, **more))
                with self.subTest(case=case):
                    self.assertIn("还剩：", got.small)
                    if case == "desk":
                        self.assertEqual(("reconnect", ("daily", *ALL_DAY)), (got.main.do, got.main.arg))
                    elif got.main.do != "restart_admin":
                        self.assertEqual(("弄好了，接着做剩下的", "do_daily", ALL_DAY), self.press(got.main))

    def test_nothing_left_is_not_offered(self):
        for f in (over("stopped"), over("stopped", leftover=BOTH, at="egg", carry=None), over("help:hungry", carry=None), facts()):
            got = view(replace(f, daily=ALL_DAY, rest=""))
            self.assertNotIn("do_daily", [one.do for one in (got.main, got.second) if one])
            self.assertNotIn("fetch_eggs", [one.do for one in (got.main, got.second) if one], "剩下的蛋也没有了，不劝他再去")

    def test_going_on_never_means_the_whole_map_from_the_start(self):
        """这一趟里没有剩的了：说都做完了，给「知道了」。写着「接着」「再试一次」、按下去却照首页选着的图从头跑一整遍的，一个都不许有。"""
        done = dict(daily=(BOTH, "egg"), rest="", nests=(("xysg", 0, 8),))
        picks, after = dict(flown="eggs", picking=BOTH, told="", carry=None, seg=None), dict(leftover=BOTH, at="egg", eggs=3, carry=None)
        for case in (*HELP, "found", "stopped", "taken"):
            for more in (picks, after):
                got = view(over(case if case not in HELP else f"help:{case}", **more, **done))
                with self.subTest(case=case, more=more):
                    self.assertIn("勾着的都做完了。蛋要等到 1 月 3 日凌晨 4 点。", got.small)
                    self.assertNotIn("还没捡完", got.line + got.small)
                    for one in filter(None, (got.main, got.second)):
                        self.assertTrue(one.do != "start_run" or one.text == "开始跑图", one)
                        self.assertNotEqual("reconnect", one.do, "重连以后会接着跑，没有可接着的")
                    self.assertFalse([step.text for step in got.steps if "大按钮" in step.text or "接着跑" in step.text])
        got = view(over("help:hungry", **picks, **done))
        self.assertEqual((("知道了", "quit", None), None), (self.press(got.main), got.second))
        self.assertEqual("知道了", view(over("found", caught=STAR, **picks, **done)).second.text)

    def test_again_goes_on_from_where_it_stopped(self):
        """「再跑一遍」「再去看看」停下来：账上今天早就做完了，照这一趟自己的接。"""
        rows = ("fls", 2),
        for ending, on in (("help:hungry", "弄好了，接着做剩下的"), ("stopped", "接着做剩下的")):
            got = view(over(ending, daily=("弗利斯城邦", "run"), again=rows, rest="跑弗利斯城邦（从第 2 段起）", maps=("fls",), carry=None, **today(xysg=0, fls=0)))
            self.assertEqual((on, "look_again", ("弗利斯城邦", "run", *rows)), self.press(got.main))
            self.assertIn("还剩：跑弗利斯城邦（从第 2 段起）。", got.small)
        got = view(over("help:desk", daily=("弗利斯城邦", "run"), again=rows, rest="跑弗利斯城邦", maps=("fls",), carry=None))
        self.assertEqual(("reconnect", ("again", "弗利斯城邦", "run", *rows)), (got.main.do, got.main.arg))

    def test_why_there_is_nothing_to_do(self):
        """「都做完了」只在真做过、又一处都没剩的时候说。去不了的、还不知道在哪的，写为什么。"""
        said = lambda want, name=BOTH, **more: ui_state.nothing_words(facts(**more), name, want)
        done = dict(xysg=0, fls=0, chests=(tally(0, 20, 8), tally(0, 29, 18, reach=29)))
        self.assertEqual("勾着的都做完了。跑图和捡宝箱凌晨 4 点以后再来。蛋要等到 1 月 3 日凌晨 4 点。", said(ALL_DAY[1:], **today(**done, eggs=((0, 8), (0, 6)))))
        self.assertEqual("还不知道哪里有蛋。先跑一趟图，路过时会认出来。", said(("egg",), **today()))
        self.assertEqual("跑图时没看到蛋。蛋巢 1 月 3 日凌晨 4 点换一批。", said(("egg",), **today(xysg=0, fls=0)))
        self.assertEqual("跑图凌晨 4 点以后再来。跑图时没看到蛋。蛋巢 1 月 3 日凌晨 4 点换一批。", said(("run", "egg"), **today(xysg=0, fls=0)))
        self.assertEqual("这台电脑没有弗利斯城邦的地形资料，捡蛋先用不了。", said(("egg",), bare=("fls",), **today(eggs=((0, 8), (6, 0)))))
        with patch.dict("src.kibo.servers.CAN", {"ja": {"run": "open", "chest": "try"}}):
            self.assertEqual("日服现在只能跑图、捡每日宝箱，别的还没做好。玩的不是日服、软件认错了的，才到「设置」里「是哪个服」改。", said(("egg",), server="日服", **today()))
        with patch.object(ui_state.server_trial, "wrong", lambda lang, job: job == "egg"):
            self.assertEqual("你说过繁中服上回没做对，这一样先关着，等软件更新了再试。", said(("egg",), server="繁中服", **today()))
        self.assertEqual("", ui_state.barred_words(facts(where="desk", **today()), "chest", BOTH), "自己的桌面上也捡得了")
        self.assertEqual("勾着的都做完了。", said(("egg",), **today(eggs=((8, 0), (0, 0)))), "按下去的那一刻账刚变，说不出更多的")
        from src.kibo import chest_book
        with patch.object(chest_book, "READY", False):
            self.assertEqual("勾着的都做完了。", said(("chest",), where="desk", **today()))

    def test_picking_chests(self):
        at = running(flown="chest", chest=(13, 20), at="chest", did="run", daily=ALL_DAY, pct=None, seg=None, total=None, left=None, next=None)
        got = view(at)
        self.assertEqual(("run", "正在捡宝箱：第 13/20 处", "正在捡宝箱", "新芽山谷，一处一处飞过去看，有宝箱就打开。", 60, "13/20", "第几处", "跑图做完了，接着捡宝箱。"),
                         (got.id, got.say, got.title, got.line, got.pct, got.numbers[0].value, got.numbers[0].name, got.recent))
        self.assertEqual("先看看哪几处去得了。", view(replace(at, chest=(), maps=())).line)
        self.assertEqual("宝箱怪跳出来了，正在跑开", view(replace(at, doing="mimic")).say)
        self.assertEqual("捡蛋做完了，接着捡宝箱。", view(replace(at, did="egg")).recent)
        told = "捡宝箱结束：新芽山谷，用时 17 分钟，开了 7 个，10 处今天没有，2 处没看清，碰到 1 只宝箱怪（没理它）。"
        got = view(over("done", flown="chest", told=told, carry=None, found=0))
        self.assertEqual(("捡宝箱结束", told.partition("：")[2]), (got.title, got.line))
        self.assertEqual("这次没捡宝箱", view(over("done", flown="chest", told="这台电脑没有地形资料", carry=None, found=0)).title)
        self.assertIn("顺便开了 7 个宝箱。", view(over("done", chests=7, reached=(3, 3), missed=0)).line)
        self.assertIn("顺便开了 7 个宝箱。2 处宝箱旁边有特殊奇波，没去开。", view(over("done", chests=7, beside=2, reached=(3, 3), missed=0)).line)
        got = view(over("stopped", leftover=BOTH, at="chest", chests=3, carry=None))
        self.assertEqual("你点了停止。图已经跑完了，宝箱开了 3 个，还没看完。", got.line, "停在顺便捡宝箱，不能说没跑完")

    def test_not_from_that_page_nothing_changes(self):
        """首页「开始跑图」、大地图「去捡蛋」、任务列表开始的：没有 daily，今天剩着什么都不提。"""
        books = today(eggs=((8, 0), (6, 0)))
        for f in (facts(), facts(last=last()), over("stopped"), over("found", caught=STAR), over("done"), over("stopped", leftover="新芽山谷", eggs=7, carry=None),
                  over("stopped", flown="eggs", picking="弗利斯城邦", told=EGGS), *(over(f"help:{case}") for case in HELP), running(), running(egg=(3, 21), flown="eggs")):
            self.assertEqual(view(f), view(replace(f, **books)))


class HuntViewTests(unittest.TestCase):
    """反复打一种奇波：打到哪了、停下来问的话、收尾、打完。"""

    def test_going_round(self):
        got = view(hunting())
        self.assertEqual(("run", "spin", "打甲、乙：打了 41 只，正在去下一处", "正在反复打奇波", "正在去下一处。第 3 处，共 8 处。", None),
                         (got.id, got.dot, got.say, got.title, got.line, got.pct))
        self.assertEqual([("41 只", "打掉了", ""), ("2%", "打这么多，出一只的机会", ""), ("11 小时", "平均还要", "九成把握要 25 小时"), ("2 只", "这趟新发现", "")],
                         [(one.value, one.name, one.note) for one in got.numbers])
        self.assertEqual(("stop_all", "停下以前先把世界等级调回去，十几秒到一两分钟。"), (got.main.do, got.small))
        self.assertEqual("停下以前先离开战斗，几秒到一分钟。", view(hunting(tier="")).small, "没动过世界等级的，打到一半也要先跑开")
        self.assertEqual("照概率出不了", view(hunting(mean="", most="")).numbers[2].value)

    def test_on_my_own_desktop_hands_off(self):
        """用自己的桌面打：鼠标键盘归软件。以前写死「你可以接着用电脑」，照着做就把它打断了。"""
        got = view(replace(hunting(phase="fight"), where="desk"))
        self.assertEqual(("run", "正在反复打奇波，先别碰鼠标键盘", "鼠标键盘现在归软件，先别碰。"), (got.id, got.title, got.note))
        self.assertTrue(got.small.startswith("想停就按 F9"), "怎么停，先写停止键：点我们窗口上的停止，要先切出来")
        self.assertIn("世界等级", got.small)
        self.assertNotIn("世界等级", view(replace(hunting(tier=""), where="desk")).small)
        self.assertNotIn("F9", view(replace(hunting(), where="desk", hotkey_ok=False)).small, "被别的软件占了的，不叫他按")
        self.assertIn("自己重新进游戏", view(replace(hunting(phase="lost"), where="desk")).line)
        self.assertIn("你可以接着用电脑", view(hunting()).note, "在后台跑的照旧")
        closing = view(replace(hunting(phase="clean", closing=True), phase="stopping", where="desk"))
        self.assertIn("别碰鼠标键盘", closing.line)
        self.assertNotIn("别碰", view(replace(hunting(phase="clean", closing=True), phase="stopping")).line)

    def test_answering_on_my_own_desktop_brings_the_game_up(self):
        """答完以后游戏自己到最前面来，先说一声，别吓着他。"""
        for ask in (SWEEP, self.YOURS, ("keep", "那只还没处理。", ("先不调", "调回去"))):
            with self.subTest(ask[0]):
                self.assertIn("游戏自己到最前面", view(replace(hunting(phase="ask", ask=ask), where="desk")).small)
                self.assertNotIn("最前面", view(hunting(phase="ask", ask=ask)).small)

    def test_every_phase_has_its_words(self):
        """流程里的每一段都有话说。那边加了一段，这里要跟着加，不能露出编号。"""
        from src.kibo.hunt_loop import HuntLoop
        phases = {name.removeprefix("_p_") for name in vars(HuntLoop) if name.startswith("_p_")}
        self.assertGreater(len(phases), 12)
        for phase in phases:
            with self.subTest(phase=phase):
                self.assertIn(f"state.hunting.{phase}", TEXTS)

    def test_software_is_dealing_with_something(self):
        self.assertEqual("打甲、乙：打了 41 只，正在传送", view(replace(hunting(), doing="portal")).say)
        self.assertEqual("reopen", view(replace(hunting(), doing="reopen")).alerts[0].kind)
        self.assertIn("正在去下一处", view(replace(hunting(), doing="locate")).say, "站在地上打的时候小地图常被挡住，不是认不出在哪")

    def test_asks_and_waits(self):
        got = view(hunting(phase="ask", ask=SWEEP))
        self.assertEqual(("asked", "停下来了，等你选一个", "等你选一个", SWEEP[1]), (got.id, got.say, got.title, got.line))
        self.assertEqual([("先去扫图", "answer_hunt", ("sweep", "先去扫图")), ("不扫了，直接刷", "answer_hunt", ("sweep", "不扫了，直接刷"))],
                         [(one.name, one.do, one.arg) for one in got.options])
        self.assertEqual("stop_all", got.main.do)
        self.assertIn(SWEEP[1], got.notify)
        alert = got.alerts[0]
        self.assertEqual(("ask", "停下来了，等你选一个", SWEEP[1], "go_help"), (alert.kind, alert.title, alert.line, alert.buttons[0].do))
        self.assertEqual("asked", view(replace(hunting(ask=SWEEP), phase="pause")).id, "暂停着的时候问的，也要看得见、能答")
        got = view(replace(hunting(ask=("keep", "那只还没处理。", ("先不调", "调回去")), closing=True), phase="stopping"))
        self.assertEqual(("asked", "马上放手", ("stop_all", True)), (got.id, got.main.text, (got.main.do, got.main.arg)), "收尾时也会问。这时再停一下，等级就留在低档了，按钮上要写明白")
        self.assertIn("自己", got.small)

    def test_a_find_while_hunting_waits_for_you(self):
        """打着打着出了一只：软件已经停手在等他，提醒条不能还写「跑图没有停」。问「处理完告诉我」的时候，要有去游戏里的按钮。"""
        said = lambda f: next(alert.line for alert in view(f).alerts if alert.kind == "found")
        line = said(replace(hunting(phase="act", caught=True), fresh=(STAR,)))
        self.assertNotIn("跑图", line)
        self.assertIn("等你", line)
        for name, f in (("早上跑图标的，打的时候还没点知道了", hunting(phase="fight")), ("打完了", over("done", flown="hunt", route="hunt", hunt=replace(HUNT, tier=""))),
                        ("那一块翻篇以后，什么都没在跑", facts())):
            with self.subTest(name):
                line = said(replace(f, fresh=(STAR,)))
                self.assertIn("已经记下来了", line)
                self.assertNotIn("跑图", line)
                self.assertNotIn("等你", line, "它正打着，跑去接手的话就把它打断了")
        early = said(replace(hunting(phase="act", caught=True), fresh=(STAR,), found=1, marked=0))
        self.assertNotIn("等你", early, "刚冒出来的那只地图上还没标，标着的是早上那只：别叫他去早上那里")
        for key in ("switch", "there", "keep"):
            with self.subTest(key):
                got = view(hunting(phase="ask", ask=(key, "有一只异色奇波，它在「甲」旁边。处理完告诉我：", ("抓到了", "没抓到"))))
                self.assertEqual(("去后台桌面，我来抓", "go_game"), (got.second.text, got.second.do))
                self.assertIn(VIEW_ONLY, got.small)
        self.assertIsNone(view(hunting(phase="ask", ask=SWEEP)).second)
        self.assertNotIn(VIEW_ONLY, view(hunting(phase="ask", ask=SWEEP)).small)

    YOURS = "yours", "找到一只特殊奇波，软件停下来等你抓，不是出错。它在「甲」旁边。处理完告诉我，我就收尾：", ("抓到了", "没抓到", "先不管它", "看过了，没有")

    def test_waiting_for_him_to_catch_it_does_not_look_broken(self):
        """玩家反馈（2026-12-24）「遇到特殊奇波后直接报错不动了」：以前只写「等你选一个」，最大的是红底的停止。一眼要看得出是找到了、在等他抓。"""
        got = view(hunting(phase="ask", caught=True, ask=self.YOURS))
        self.assertEqual(("asked", "star", "找到特殊奇波了，等你来抓", "找到特殊奇波了，等你来抓", "found"), (got.id, got.dot, got.say, got.title, got.tone))
        self.assertEqual(("去后台桌面，我来抓", "go_game", "primary"), (got.main.text, got.main.do, got.main.tone), "最大的那个是去抓，不是停止")
        self.assertEqual(("stop_all", "stop"), (got.second.do, got.second.tone), "停止也还在")
        self.assertIn("不是出错", got.line)
        self.assertIn(VIEW_ONLY, got.small)
        self.assertIn("抓完", got.small)
        self.assertEqual(["抓到了", "没抓到", "先不管它", "看过了，没有"], [one.name for one in got.options])
        self.assertTrue(got.notify.startswith("找到特殊奇波了，等你来抓"))
        self.assertEqual("找到特殊奇波了，等你来抓", next(one for one in got.alerts if one.kind == "ask").title)
        late = view(replace(hunting(ask=self.YOURS, closing=True), phase="stopping"))
        self.assertEqual("马上放手", late.main.text, "已经叫停了的，照收尾说")

    def test_he_is_told_when_his_character_is_in_trouble(self):
        """等他来的时候角色倒下了、在挨打：盖过「等你来抓」那句，说清楚要快。"""
        got = view(hunting(phase="ask", ask=self.YOURS, alarm="角色倒下了，快去看一眼"))
        self.assertEqual(("asked", "bad", "角色倒下了，快去看一眼"), (got.id, got.tone, got.title))
        self.assertIn(self.YOURS[1], got.line)
        self.assertTrue(got.notify.startswith("角色倒下了"))
        self.assertEqual(4, len(got.options))

    def test_our_own_mistake_is_not_an_ordinary_ending(self):
        """软件真出了错停下的：照「要你帮忙」说，带上它自己说的那句和打包那一步，不能和打完了长得一样。"""
        told = "软件出了错，停下了，按键都松开了。还有一只特殊奇波没处理，它在「甲」旁边，请你自己去看一眼。"
        got = view(over("help:other", flown="hunt", hunt=replace(HUNT, tier="", said=told), told=told, ending_text=told, carry=None))
        self.assertEqual(("help", "other", told, "hunt_again"), (got.id, got.case, got.line, got.main.do))
        self.assertIn("打包", got.steps[-1].text)
        self.assertNotIn(told, got.small)

    def test_reopening_has_no_part_to_go_on_from(self):
        line = view(replace(hunting(), doing="reopen", nth=1)).alerts[0].line
        self.assertNotIn("段", line)
        self.assertIn("接着打", line)

    def test_waits_for_a_hand(self):
        """有个窗口它不敢点、血太少：流程自己停下来，任务跟着暂停。要写为什么，不能只说「暂停了」。"""
        got = view(replace(hunting(phase="paused", held="有个窗口我不敢替你点，请你看一眼。"), phase="pause", keys_up=True))
        self.assertEqual(("pause", "alert", "停下来了，要你看一眼", "有个窗口我不敢替你点，请你看一眼。"), (got.id, got.dot, got.say, got.line))
        self.assertEqual(("resume_run", "弄好了，继续", "stop_all"), (got.main.do, got.main.text, got.second.do))
        self.assertEqual("ask", got.alerts[0].kind)
        self.assertIn("请你看一眼", got.notify)
        self.assertIn("30 分钟", got.small, "没人理它，30 分钟就自己停掉，和人按的暂停一样")
        plain = view(replace(hunting(phase="paused"), phase="pause", keys_up=True))
        self.assertEqual(("暂停了，按键都松开了", ()), (plain.say, plain.alerts), "用户自己按的暂停，照平常说")

    def test_covered_while_closing_up(self):
        """4 点的月卡画面挡着，它干等着人去关。点一下停止它才开始收尾，画面上什么都没变；再点一下就该放手，不能点了没反应。"""
        got = view(replace(hunting(phase="travel", closing=True), live="card"))
        self.assertEqual(("help", "card", "马上放手", True), (got.id, got.case, got.main.text, got.main.arg))
        self.assertIn("自己在游戏里的大地图左上角调回来", got.small)
        self.assertNotIn("接着跑", got.steps[-1].text)
        self.assertEqual(("stop_all", None), (lambda one: (one.do, one.arg))(view(replace(hunting(), live="card")).main))

    def test_closing_up(self):
        got = view(replace(hunting(phase="travel", closing=True), phase="stopping"))        # 点停止的时候还在传送、在飞：手上那一步停稳了才去调等级
        self.assertNotIn("已经停手了", got.line)
        self.assertIn("「灵之星流」", got.line)
        for phase in ("run", "stopping"):                                # 到点了自己收尾，或者人点了停止
            with self.subTest(phase=phase):
                got = view(replace(hunting(phase="clean", closing=True), phase=phase))
                self.assertEqual(("closing", "正在收尾，先别关游戏", "正在收尾"), (got.id, got.say, got.title))
                self.assertIn("「灵之星流」", got.line)
                self.assertIn("十几秒", got.line)
                self.assertEqual(("马上放手", "stop_all", True), (got.main.text, got.main.do, got.main.arg), "写着马上放手，就不去猜是不是刚才那一下")
                self.assertIn("自己", got.small)
        self.assertNotIn("世界等级", view(replace(hunting(phase="clean", closing=True, tier=""), phase="run")).line)
        for name, more, words in (("后台桌面断了", dict(doing="rejoin"), "后台桌面"), ("掉线了，正在重开", dict(doing="reopen"), "重开"), ("停在登录", dict(asks=SIGN_IN), "游戏要登录")):
            with self.subTest(name):                                     # 流程这时听不见「停止」，要等它接上。还写「十几秒」的话，几分钟不动，也不知道是在等他
                got = view(replace(hunting(phase="travel", closing=True), phase="stopping", **more))
                self.assertIn(words, got.line)
                self.assertIn("可能要好几分钟", got.line)
                self.assertEqual("马上放手", got.main.text)

    def test_over(self):
        told = "到了你设的时长。这次刷了 2 小时，打了 312 只，抓到 0 只特殊奇波。"
        press = lambda button: (button.text, button.do, button.arg)
        done = replace(HUNT, said=told, tier="")
        got = view(over("done", flown="hunt", hunt=done, found=0, told=told, carry=None))
        self.assertEqual(("done", "停下来了", told, ("再打一次", "hunt_again", None)), (got.id, got.say, got.line, press(got.main)))
        self.assertEqual(("开始跑图", "start_run", None), press(got.second), "打完一趟，首页还得有地方开始跑图")
        self.assertIn("312 只", got.notify)
        got = view(over("done", flown="hunt", hunt=done, found=1, told=told, carry=None))
        self.assertEqual(("see_found", "hunt_again"), (got.main.do, got.second.do))
        got = view(over("done", flown="hunt", hunt=done, found=1, marked=0, told=told, carry=None))
        self.assertEqual("hunt_again", got.main.do, "过了凌晨 4 点，昨天标的已经清了，点过去什么都没有")
        got = view(over("done", flown="hunt", hunt=done, found=0, told=told, carry=None, last=last(route="hunt", whole=False), before=last()))
        self.assertEqual(("接着上次跑（从第 2 段）", "resume_run", 2), press(got.second))
        got = view(over("stopped", flown="hunt", hunt=done, found=0, told=told, carry=None))
        self.assertEqual(("stopped", "停好了，按键都松开了", told, "hunt_again", ""), (got.id, got.say, got.line, got.main.do, got.notify))
        got = view(over("help:dropped", flown="hunt", hunt=done, told=told, carry=None))
        self.assertEqual(("help", "dropped", "hunt_again", told), (got.id, got.case, got.main.do, got.small), "出了事的，弄好以后回去再开一次，不是从头跑整张图")
        self.assertEqual(("重新打开后台桌面", "reconnect", "hunt"), press(view(over("help:desk", flown="hunt", hunt=done, told=told, carry=None)).main), "再开始的时候本来就会先连上")

    def test_level_left_low(self):
        """停下来了，等级却没调回去：要他自己动手。不能只说「停好了」，要弹通知，看过了才翻篇。"""
        told = "你按了停止。档位没调回「灵之星流」，现在是「初之星溯」。请你在大地图左上角自己调回来。"
        for ending in ("stopped", "done", "taken"):
            with self.subTest(ending):
                got = view(over(ending, flown="hunt", hunt=replace(HUNT, said=told), found=0, told=told, carry=None))
                self.assertIn("世界等级没调回「灵之星流」", got.say)
                self.assertIn(told, got.line)
                self.assertIn("世界等级没调回", got.notify)
                self.assertEqual(("知道了", "quit"), (got.second.text, got.second.do))

    def test_level_left_low_is_said_when_something_else_is_on_the_front(self):
        """那一块换成别的话的时候，提醒条要接着说；那一块自己写着的时候不说两遍。"""
        low = over("stopped", flown="hunt", hunt=HUNT, left_low=(("xysg", HUNT.tier),), carry=None)
        said = lambda f: [one.title for one in view(f).alerts if one.kind == "tier"]
        self.assertEqual([], said(low))
        for name, more in (("打开了帮我盯着", dict(watch=Watching(True, NOW))), ("别的程序占着", dict(owner="x")), ("要你帮忙", dict(ending="help:dropped"))):
            with self.subTest(name):
                self.assertEqual(["新芽山谷的世界等级还没调回「灵之星流」"], said(replace(low, **more)))
        both = replace(low, left_low=(("xysg", HUNT.tier), ("fls", "启之星泉")))
        self.assertEqual(["弗利斯城邦的世界等级还没调回「启之星泉」"], said(both), "另一张图的，那一块没写")
        self.assertEqual(1, len(said(replace(both, hunt=None, ending=""))), "一张一张说，点掉一张再说另一张")


class WordsTests(unittest.TestCase):
    """真说出来的每一句：没有行话，没有没填的大括号，图案都认得。"""

    def everything(self):
        yield from (facts(**more) for more in OrderTests.MAKES.values())
        yield from (running(doing=doing, where=where, fresh=(STAR,), maybe=STAR, flash=flash, recent=("14:28", "found"))
                    for doing in ("", "dodge", "portal", "locate", "backfill", "look", "reopen", "rejoin") for where in ("back", "desk") for flash in (True, False))
        yield from (over(f"help:{case}", where=where) for case in HELP for where in ("back", "desk"))
        yield from (over(ending, caught=STAR, reached=(3, 3), missed=0) for ending in ("done", "stopped", "taken", "found"))
        yield from (facts(out=kicked.Out(kind, said), **more) for kind in kicked.STOPS for said in ("", "客户端环境异常，请检查客户端完整性") for more in ({}, dict(last=last()), dict(risk=False)))
        yield from (over("help:barred", out=kicked.Out(kind, "已被封禁"), ending_text=kicked.words(kicked.Out(kind, "已被封禁"))) for kind in ("barred", "signed_out"))
        yield from (facts(out=out, chore=ui_state.Chore(1, "看一遍家园", ok=False, text=text)) for out in (kicked.Out(kind, "已被封禁") for kind in kicked.STOPS)
                    for text in (kicked.words(out), kicked.STILL.format(go=""), kicked.STILL.format(go="到后台桌面里"), STILL_THERE))
        yield from (facts(route=route, low=15) for route in ("default", "mine", "recorded", "auto", "trial", "eggs", "goto"))
        yield from (facts(phase=phase, asks=note, where=where) for note in ASKS for phase in ("boot", "run") for where in ("back", "desk"))
        yield from (over(f"help:{case}", ending_text=text, where=where) for text, case in (RAW | MORE).items() for where in ("back", "desk"))
        yield from (replace(f, flown="goto", going="唤雷遗迹传送点", told=told, reason=why, pct=None, seg=None, total=None, left=None, carry=None)
                    for f in (running(), running(doing="portal"), over("done"), over("stopped"), over("taken"), over("found", caught=STAR), over("help:hungry"))
                    for told, why in ((THERE, ""), (SHORT, "路上有东西挡着，绕不过去")))
        yield from (replace(f, flown="eggs", picking="弗利斯城邦", egg=(3, 21), pct=None, seg=None, total=None, left=None, told=EGGS)
                    for f in (running(), running(doing="portal"), running(egg=()), over("done"), over("done", found=0), over("stopped"), over("taken"),
                              over("found", caught=STAR), *(over(f"help:{case}") for case in HELP)))
        yield from (running(live="covered", where="desk", doing=doing) for doing in ("", "rates"))
        yield from (facts(where="desk", located=False, loading=True, flown=flown, **more) for flown in ("default", "hunt", "goto")
                    for more in (dict(phase="boot", live="covered"), dict(phase="pause", stand=standing.WHY["window"], keys_up=True), dict(ending="left", ending_text=ui_state.NEVER_BACK)))
        yield from (facts(phase="boot", doing="rates", where=where) for where in ("back", "desk"))
        yield from (over(ending, where="desk", link="none", located=False, looked=looked) for ending in ("left", "unopened") for looked in (True, False))
        yield from (facts(where="desk", link=link, located=False, looking=True, lost_for=9, looked=looked, last=run, ran_before=ran, setup=frozenset({"where", "game", "risk"}), hotkey_ok=ok or ran)
                    for link in ("none", "on") for looked in (True, False) for run in (None, last()) for ran in (True, False) for ok in (True, False))
        yield from (over("done", found=found, today=today, teach=teach, reached=(2, 3), missed=missed, done_today=done, none_told=teach, carry=None)
                    for found, today in ((2, 2), (0, 3), (0, 0)) for teach in (True, False) for missed in (0, 3) for done in (frozenset(), frozenset({"xysg"}), frozenset({"xysg", "fls"})))
        yield from (over("help:other", reason=reason, route=route) for route in ("default", "eggs")
                    for reason in ("发现付费相关画面", "无法确认当前界面", TEXTS["state.why_found"], TEXTS["state.why_risk"]))
        yield from (over(ending, leftover="新芽山谷", eggs=7, caught=STAR, carry=None) for ending in ("stopped", "taken", "found", *(f"help:{case}" for case in HELP)))
        yield from (facts(ran_before=False, setup=frozenset(done)) for done in ((), ("where",), ("where", "game")))
        yield from (replace(hunting(phase=phase, tier=tier, closing=closing), where="desk", live=live) for phase in ("fight", "act", "lost", "clean") for tier in ("灵之星流", "") for closing in (True, False)
                    for live in ("", "covered"))
        yield from (hunting(phase=phase, tier=tier) for phase in ("read", "lower", "travel", "rest", "watch", "fight", "leave", "raise") for tier in ("灵之星流", ""))
        yield facts(route="hunt")
        yield from (replace(f, flown="chest", chest=(13, 20), at="chest", did="egg", daily=ALL_DAY, rest=rest, pct=None, seg=None, total=None, left=None, carry=None,
                            told="捡宝箱结束：新芽山谷，用时 17 分钟，开了 7 个，10 处今天没有。") for rest in ("捡宝箱（29 处没看）、捡蛋（6 处）", "")
                    for f in (running(), running(doing="mimic"), running(chest=()), over("done"), over("stopped"), over("taken"), over("found", caught=STAR), *(over(f"help:{case}") for case in HELP)))
        yield from (facts(pad=pad) for pad in ("on", "move"))
        yield from (replace(hunting(phase="travel", closing=True), phase="stopping", **more) for more in (dict(doing="rejoin"), dict(doing="reopen"), *(dict(asks=note) for note in ASKS)))
        yield from (hunting(**more) for more in (dict(ask=SWEEP), dict(held="有个窗口我不敢替你点。"), dict(closing=True), dict(closing=True, tier=""), dict(mean="", most="")))
        yield from (over(ending, flown="hunt", hunt=HUNT, told=told, carry=None, caught=STAR) for told in ("打完了。", "")
                    for ending in ("done", "stopped", "taken", "help:dropped"))

    def said(self, value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, tuple):
            for one in value:
                yield from self.said(one)
        elif hasattr(value, "__dataclass_fields__") and not isinstance(value, Found):
            for one in fields(value):
                if one.name not in ("id", "do", "arg", "dot", "tone", "case", "kind", "value"):
                    yield from self.said(getattr(value, one.name))

    def test_nothing_strange_reaches_the_user(self):
        for f in self.everything():
            got = view(f)
            self.assertIn(got.dot, look.DOTS)
            self.assertIn(got.tone, look.COLORS)
            for text in self.said(got):
                with self.subTest(state=got.id, text=text):
                    self.assertNotRegex(text, r"[{}]|None|。。|，，|[，、]。")
                    self.assertFalse([word for word in JARGON if word in text])
                    self.assertNotRegex(text, r"\d{3,}, ?\d{3,}")                     # 坐标



HUNGRY = ("跑完了，但有路段没到终点：新芽山谷，用时 9 分钟，1/2 段到了终点，发现特殊奇波 1 只，有 12 个点没飞到。去「大地图」看位置。")
DONE = "跑完了：新芽山谷，用时 30 分钟，3/3 段到了终点，发现特殊奇波 1 只，有 2 个点没飞到。去「大地图」看位置。"
HALTED = "没跑完（中途停止了）：新芽山谷，用时 9 分钟，1/2 段到了终点，这趟没发现特殊奇波。"
EGGS = "捡蛋结束：弗利斯城邦，用时 18 分钟，捡到 19 个（天使的蛋 12、小火的蛋 7），2 个没捡成。"
THERE = "跑完了：到了唤雷遗迹传送点（新芽山谷），停在那里。"
SHORT = "没跑完（路上有东西挡着，绕不过去）：没到唤雷遗迹传送点（新芽山谷），停在离它约 77 米的地方。"
NAMES = {"xysg": "新芽山谷", "fls": "弗利斯城邦"}


class Film(unittest.TestCase):
    """把一趟快放：每一格说哪几样变了，时间往前拨。"""

    def setUp(self):
        self.index = RunIndex(self.enterContext(TemporaryDirectory()))
        self.index.ran_before = True
        self.tracker = Tracker(self.index)
        self.raw = Raw(1000., NOW, risk=True, choice="新芽山谷", back=True, game=True, region="xysg", here=(4000, 4000), hotkey="F9")
        self.next()

    def next(self, seconds=.5, **more):
        self.raw = replace(self.raw, clock=self.raw.clock + seconds, now=self.raw.now + timedelta(seconds=seconds), **more)
        self.facts = self.tracker.update(self.raw)
        self.view = view(self.facts)
        return self.view

    def say(self, text):
        """任务发的通知。真的软件里它比状态文字先到。"""
        self.tracker.note(self.raw.clock, text)

    def start(self, **more):
        """点了开始：排队，然后任务清掉上一趟的话。"""
        self.next(pending=True, **more)
        return self.next(3, pending=False, enabled=True, running=True, progress="", status="", prepare="", log="")

    def test_pausing_before_it_has_got_in(self):
        """打开游戏那几分钟任务不看暂停。真的停住了，才写「暂停了」。"""
        self.start()
        self.assertEqual(("boot", False), (self.next().id, self.facts.hold))
        self.assertEqual(("boot", True), (self.next(paused=True, whose="him", stood=False).id, self.facts.hold))
        self.assertEqual("boot", self.next(600).id, "多久都不变，它还在开")
        self.assertEqual(("pause", False), (self.next(stood=True).id, self.facts.hold))
        self.assertEqual(("boot", False), (self.next(paused=False, whose="").id, self.facts.hold))

    def test_pausing_while_the_game_is_reopened(self):
        self.start()
        self.fly(1, 5)
        self.assertEqual("pause", self.next(paused=True, whose="him", stood=False).id, "飞着的，眨眼就停住，不用另说")
        self.next(paused=False, whose="", stood=True)
        self.assertEqual("self", self.next(3, status="游戏掉线，正在重开游戏").id)
        self.assertEqual(("self", True), (self.next(paused=True, whose="him", stood=False).id, self.facts.hold))
        self.assertEqual(("pause", False), (self.next(status="游戏已重开，从第 1 段接着跑", stood=True).id, self.facts.hold))

    def test_pausing_while_still_in_line(self):
        self.assertEqual(("boot", False), (self.next(pending=True).id, self.facts.hold))
        self.assertTrue(self.next(later=True) and self.facts.hold)

    def fly(self, k, point, seconds=60, region="xysg", offset=0, plan=(50, 60, 40), first=1, **more):
        """正飞在第 k 段第 point 个点。前面的段都飞完了。"""
        total, name, g = len(plan) if not offset and len(plan) < 6 else {"xysg": 3, "fls": 5}[region], NAMES[region], offset + k
        counts = {i: plan[i - 1] for i in range(first, g)} | {g: point}
        return self.next(seconds, region=region, progress=f"{name} 第 {k}/{total} 段 · 点 {point + 1}/{plan[g - 1]}",
                         overall=f"{name} 第 {g}/{len(plan)} 段 · 点 {point + 1}/{plan[g - 1]}", counts=counts, plan=plan, **more)

    def finish(self, status=None, seconds=.5):
        """任务自己退了。"""
        if status:
            self.say(status)
            self.raw = replace(self.raw, status=status)
        self.next(seconds, pending=False, enabled=False, running=False, plan=(), counts={}, overall="", flight="")
        return self.next(.5)

    def not_today(self):
        """他点了「今天不跑了」「知道了」。"""
        self.tracker.fold()
        self.tracker.dismiss()

    def whole(self):
        self.start()
        self.fly(1, 0)
        self.fly(1, 49, 540)
        self.fly(2, 59, 600)
        self.fly(3, 39, 600)
        self.say("整图全部跑完")


class TripTests(Film):
    def test_from_start_to_end(self):
        self.assertEqual("ready", self.view.id)
        self.assertEqual("boot", self.next(pending=True, game=False).id)
        self.assertEqual("正在连游戏", self.view.linked)
        self.start(log="启动器已通过命中测试点击「启动游戏」，等待游戏窗口")
        self.assertEqual("boot", self.view.id)
        self.assertIn("等游戏出来", self.next(log="启动器已通过命中测试点击「启动游戏」，等待游戏窗口").line)
        self.assertIn("进到能走动的画面", self.next(20, game=True, here=None, region=None).line)
        self.assertIn("认你在哪", self.next(60, log="正在自动定位（首次加载地图约需十几秒）…").line)
        self.next(here=(4000, 4000))
        self.assertEqual(("run", "新芽山谷 0%，大约还要 20 分钟"), (self.fly(1, 0).id, self.view.say))
        self.assertEqual("新芽山谷 73%", self.fly(3, 0, 1500).say.split("，")[0])
        self.fly(3, 39, 300)
        self.say("整图全部跑完")
        self.assertEqual("run", self.view.id)
        got = self.finish(DONE)
        self.assertEqual(("done", "新芽山谷，用了 30 分钟，3 段都到了终点。漏了 2 个点。弗利斯城邦今天还没跑。"), (got.id, got.line))
        run = self.index.last()
        self.assertEqual(("2026-12-22", "新芽山谷", ("xysg",), 1, 3, 3, "done", "", 0, 2), (
            run.day, run.choice, run.regions, run.first, run.seg, run.total, run.ended, run.why, run.found, run.missed))
        self.assertEqual({"xysg": 30.0}, run.minutes)
        self.assertEqual("done", self.next(3600).id)                     # 一直留着，等人看到
        self.tracker.dismiss()
        self.assertEqual("ready", self.next().id)
        self.assertIn("今天这张图跑过了", self.view.small)

    def test_gone_after_four_in_the_morning(self):
        self.whole()
        self.finish(DONE)
        self.assertEqual("done", self.next(3600 * 12).id)
        self.assertEqual("ready", self.next(3600 * 1.5).id)

    def test_flown_across_four_in_the_morning(self):
        """3 点 50 开始、4 点 20 跑完的，说的是刚跑完，不能一结束就当成昨天的收掉。"""
        self.raw = replace(self.raw, now=NOW.replace(hour=3, minute=50))
        self.whole()
        self.assertEqual("done", self.finish(DONE).id)
        self.assertEqual("2026-12-21", self.index.last().day)

    def test_hungry_mount(self):
        """任务最后留下的是总结，真正的原因只在通知和一闪而过的状态里。"""
        self.start()
        self.fly(1, 49)
        self.fly(2, 20)
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        got = self.finish(HUNGRY)
        self.assertEqual(("help", "hungry", 2), (got.id, got.case, got.main.arg))
        self.assertEqual("停在新芽山谷第 2 段，这趟没遇到特殊奇波。接着跑就从这一段开始。", got.small)
        self.assertEqual(("help", "hungry", 2, 12), (lambda run: (run.ended, run.why, run.seg, run.missed))(self.index.last()))
        self.tracker.dismiss()                                           # 今天不跑了
        self.assertEqual("上次停在第 2 段，可以接着跑", self.next().say)
        self.assertIn("坐骑饿了", self.view.line)
        self.assertEqual("boot", self.next(pending=True).id)             # 又开始一趟，上一趟的话全收掉

    def test_only_measuring(self):
        """只量转头、不跑图：不报进度，也没有总结。正在量的时候不能写「正在跑图」，量完不算出事，也不算跑了一趟。"""
        self.start(testing=True, here=None, region=None)
        self.assertEqual("boot", self.view.id)                           # 还没认出人在哪，还没开始量
        got = self.next(5, here=(4000, 4000))
        self.assertEqual(("measure", "正在量，不用管它", "正在量，不用管它", (), "stop_all"), (got.id, got.say, got.title, got.numbers, got.main.do))
        self.assertEqual("measure", self.next(2, here=None).id, "转镜头的时候认不出来一下，话不来回换")
        self.assertEqual("正在量，先别碰鼠标键盘", self.next(back=False).say)
        self.tracker.turned = False
        self.next(testing=False)                                         # 量完马上把开关写回去，人还没退出来
        self.assertEqual("ready", self.finish("转向校准完成，已保存 8.900 像素/度。关闭「仅校准转向」即可跑图").id)
        self.assertEqual((None, ""), (self.index.last(), self.view.notify))
        self.start(testing=True)
        self.next(stopped_at=self.raw.clock)
        self.assertEqual("ready", self.finish().id, "自己点停的也一样，量没量完写在「重新校准」里")

    def test_launch_was_blocked(self):
        self.start()
        self.next(prepare="需要人工确认登录、付费或弹窗")
        got = self.finish()
        self.assertEqual(("help", "popup", "start_run", ""), (got.id, got.case, got.main.do, got.small))
        self.assertIsNone(self.index.last())                             # 没飞起来不算一趟

    def test_waiting_for_the_background_desktop_to_sign_in(self):
        """点了开始，后台桌面停在输密码那一步：这时任务还排着队，首页就要说去哪看。"""
        from src.kibo.game_launcher import DESK_SIGN_IN
        from src.ui.ok_patches import _SESSION_WAIT
        self.next()
        self.next(pending=True, back=True)
        got = self.next(30, asks=DESK_SIGN_IN)
        self.assertEqual(("waits", "去后台桌面"), (got.id, got.main.text))
        self.assertIn("输密码", got.line)
        self.next(90, asks="")
        self.tracker.note(self.raw.clock, _SESSION_WAIT, failed=True)
        self.next(pending=False)
        got = self.next(1)
        self.assertEqual(("help", "desk", "reconnect"), (got.id, got.case, got.main.do))
        self.assertIn("输密码", got.steps[1].text)

    def test_waiting_for_him_to_sign_in(self):
        """等登录能等 10 分钟，比「打开太久」的 8 分钟还长：等着的时候一直写要他登录，登好以后接着写正在打开，不能变成正在跑图。"""
        self.start(here=None)
        self.next(200)
        self.assertEqual("waits", self.next(asks=SIGN_IN).id)
        self.assertEqual("waits", self.next(590).id)
        self.assertEqual("boot", self.next(5, asks="").id)
        self.assertEqual("boot", self.next(400).id)
        self.next(100)
        self.assertEqual("run", self.facts.phase)

    def test_flown_to_one_place(self):
        self.index.append(last())
        self.start(route="goto")
        self.assertEqual("正在飞过去", self.next(5, progress="去唤雷遗迹传送点").title)
        self.assertEqual("正在飞去唤雷遗迹传送点", self.next(40, progress="去唤雷遗迹传送点，再试一次").say)
        got = self.finish(THERE)
        self.assertEqual(("done", "到了", "到了唤雷遗迹传送点（新芽山谷），停在那里。"), (got.id, got.title, got.line))
        self.assertEqual("goto", self.index.last().route)
        self.tracker.dismiss()
        self.assertEqual("resume", self.next(route="default").id, "先前那张图停在第几段还接得上")

    def test_could_not_get_to_one_place(self):
        """没飞到不算出了事，话里写着停在哪、为什么。坐骑饿了、要登录这些才归到「要你帮忙」。"""
        self.start(route="goto")
        self.next(5, progress="去唤雷遗迹传送点")
        got = self.finish(SHORT)
        self.assertEqual(("done", "没能飞到"), (got.id, got.title))
        self.assertIn("停在离它约 77 米的地方", got.line)
        self.start(route="goto")
        self.say("没有出发。还没说要去哪里。")
        self.assertEqual(("done", "没能飞到", "没有出发。还没说要去哪里。"), (lambda one: (one.id, one.title, one.line))(self.finish()))
        self.start(route="goto")
        self.next(5, progress="去唤雷遗迹传送点")
        self.say("坐骑食物或饱腹不足，已暂停")
        self.assertEqual(("help", "hungry"), (lambda one: (one.id, one.case))(self.finish(SHORT)))

    def test_kept_out_until_he_starts_again(self):
        """被顶下线以后关了软件再开、过了一天，还是「要你帮忙」那一屏。点「今天不跑了」收起来，状态条和提醒条照样写着；再出一回，重新摆出来；他亲手点了开始才没。"""
        out, other = kicked.Out("kicked", "重复登录"), kicked.Out("signed_out", "某某原因")
        got = self.next(out=out)
        self.assertEqual(("help", "kicked", "开始跑图", "start_run", "这个号在别的设备上登录了"),
                         (got.id, got.case, got.main.text, got.main.do, got.say.partition("：")[2]), "没有可接着的，不能写「接着跑」")
        self.assertFalse(got.others, "刚打开软件，没有哪一趟可改，点了没反应")
        self.assertEqual("help", self.next(86400, out=out).id)
        self.tracker.dismiss()                                              # 量完转头、认出换了号、带他去打勾，都会替他翻一次篇
        self.assertEqual("help", self.next(out=out).id, "他一次都没点过「今天不跑了」，那一屏不能自己没了")
        self.not_today()
        got = self.next(out=out)
        self.assertEqual(("ready", "这个号在别的设备上登录了", rest(out)), (got.id, got.say, got.line))
        got = self.next(out=other)
        self.assertEqual(("help", "barred", kicked.words(other), ["help"]), (got.id, got.case, got.line, kinds(got)))
        self.not_today()
        self.assertEqual("ready", self.next(out=other).id)
        self.assertEqual(("ready", "准备好了，可以开始"), (lambda one: (one.id, one.say))(self.next(out=None)))
        self.assertEqual("help", self.next(out=other).id, "点了开始又没进去成的，算新的一回，重新摆出来")

    def test_he_changed_accounts(self):
        """大号被顶以后，他登了小号来玩：被退出来的不是小号，红的那几句不能再说；可软件还停着，得平平常常说一句。换回大号，那一屏还在。
        现在是哪个号认不出的照旧说。被查、说不清的多半是这台电脑的事，换了号也照旧说。"""
        out = kicked.Out("kicked", "重复登录", who="大号")
        self.next(who="大号")
        self.assertEqual("help", self.next(out=out).id)
        self.tracker.dismiss()                                              # 换号的那一下，account_watch 会翻篇
        got = self.next(who="小号")
        self.assertEqual(("ready", "准备好了，可以开始", "text"), (got.id, got.say, got.tone))
        self.assertEqual([("still", "软件还停着", "上次被退出来的是另一个号。要用现在这个号，再点一次开始。")], [(one.kind, one.title, one.line) for one in got.alerts])
        self.assertEqual("help", self.next(who="").id, "认不出是哪个号，不能当成换了")
        self.assertEqual("help", self.next(who="大号").id)
        self.next(who="小号", out=None)
        self.assertEqual("help", self.next(out=replace(out, who="小号")).id, "小号自己也被顶了，说的就是它")
        for kind, who, red in (("upkeep", "大号", False), ("barred", "大号", True), ("signed_out", "大号", True), ("kicked", "", True)):
            with self.subTest(kind, who=who):
                self.next(out=None)
                got = self.next(out=kicked.Out(kind, "某某原因", who=who))
                self.assertEqual("help" if red else "ready", got.id)
                self.assertEqual(["help"] if red else ["still"], kinds(got))
        self.next(out=None)
        late = kicked.Out("upkeep", "服务器正在维护中", who="大号")
        self.assertEqual("ready", self.next(out=late).id)
        self.start(out=None)                                                # 拿小号点了开始，也碰上维护：拦着的还是大号那一回，这一趟为什么停照样要说
        self.next(prepare=kicked.words(late))
        self.raw = replace(self.raw, out=late)
        self.assertEqual(("help", "upkeep"), (lambda one: (one.id, one.case))(self.finish()))
        self.assertEqual("help", self.next(60).id)

    def test_he_came_back_by_himself(self):
        """他自己登回来在玩，软件还停着：不能还红着说「先在那边退出」。平平常常说一句，点了「知道了」就收，点开菜单、进了副本也不变回红的。
        刚弹出来的那一两秒位置还是上一眼的，不算；被查、说不清的，登回来看的就是账号，那几句照旧。"""
        for kind in ("kicked", "upkeep", "barred", "signed_out"):
            with self.subTest(kind):
                self.setUp()
                out, red = kicked.Out(kind, "某某原因"), kind in ("barred", "signed_out")
                for _ in range(20):
                    self.assertEqual("help", self.next(1, out=out).id, "人一直没离开过，是框弹出来以前认的位置")
                self.assertEqual("help", self.next(1, here=None).id)
                for _ in range(3):                                          # 标题页上偶尔认错一眼
                    self.assertEqual("help", self.next(1, here=(4000, 4000)).id)
                    self.assertEqual("help", self.next(1, here=None).id)
                for _ in range(5):
                    self.assertEqual("help", self.next(1, here=(4000, 4000)).id)
                got = self.next(1)
                if red:
                    self.assertEqual(("help", "barred"), (got.id, got.case))
                    continue
                self.assertEqual(("ready", "准备好了，可以开始", "text"), (got.id, got.say, got.tone))
                self.assertEqual([("still", "软件还停着", "要让它接着跑，再点一次开始。", ("知道了", "ok_still"))],
                                 [(one.kind, one.title, one.line, (one.buttons[0].text, one.buttons[0].do)) for one in got.alerts])
                self.assertEqual(["still"], kinds(self.next(60, here=None)))
                self.tracker.ok_still()
                for here in (None, (4000, 4000)):
                    self.assertEqual(("ready", ()), (lambda one: (one.id, one.alerts))(self.next(60, here=here)))
                self.next(6)
                self.next(out=None)
                got = self.next(out=out)
                self.assertEqual(("ready", ["still"]), (got.id, kinds(got)), "又点了一次、没进去成：他还在玩，软件还停着，得再说一句")
                self.tracker.ok_still()
                self.next(out=None, here=None)
                for _ in range(8):                                          # 点了开始，进去的路上那边又登录了。闸记的还是那一份，缘故得重新摆出来
                    self.assertEqual("help", self.next(1, out=out).id)
                self.next(1, here=(4000, 4000))
                self.assertEqual(("ready", ["still"]), (lambda one: (one.id, kinds(one)))(self.next(5)))
                self.next(out=None)
                self.assertEqual("help", self.next(out=kicked.Out(kind, "某某原因")).id, "又被退出来一次，从头说起")

    def test_opened_while_he_is_already_playing(self):
        """他自己登回来玩着，才把软件打开。"""
        tracker, out = Tracker(self.index), kicked.Out("kicked", "重复登录")
        looks = [view(tracker.update(replace(self.raw, clock=self.raw.clock + n, out=out))).id for n in range(7)]
        self.assertEqual(["help"] * 5 + ["ready"] * 2, looks)

    def test_what_was_on_the_page_goes_with_it(self):
        """被退出来的那一趟、那件作业还摆在首页上，写的也是「先在那边退出」：他登回来了，一起收掉。没飞完的照样能接着跑。以后再停下，说的是别的事，不许收。"""
        out = kicked.Out("kicked", "重复登录")
        self.start()
        self.fly(1, 49)
        self.fly(2, 20)
        self.next(prepare=kicked.words(out), out=out)
        self.assertEqual(("help", "kicked", 2), (lambda one: (one.id, one.case, one.main.arg))(self.finish()))
        self.next(here=None)
        self.next(here=(4000, 4000))
        got = self.next(5)
        self.assertEqual(("resume", 2, ["still"]), (got.id, got.main.arg, kinds(got)))
        self.start(out=None)
        self.say("启动超时!")
        self.raw = replace(self.raw, out=out)
        self.assertEqual(("help", "manual", ["help", "still"]), (lambda one: (one.id, one.case, kinds(one)))(self.finish()))
        self.start(out=None)
        self.next(prepare=kicked.STILL.format(go=""))
        self.raw = replace(self.raw, out=out)
        self.assertEqual(("popup", ["help"]), (lambda one: (one.case, kinds(one)))(self.finish()), "正叫他去点那个 ×，不另说一句")
        self.setUp()                                                        # 任务收尾慢，他登回来了那一趟才停好
        self.start()
        self.fly(1, 49)
        self.fly(2, 20)
        self.next(prepare=kicked.words(out), out=out, here=None)
        self.next(here=(4000, 4000))
        self.next(6)
        self.assertEqual(("resume", ["still"]), (lambda one: (one.id, kinds(one)))(self.finish()))
        self.setUp()
        job = ui_state.Chore(7, "看一遍家园", ok=False, text=kicked.words(out))
        self.assertEqual("chored", self.next(out=out, chore=job).id)
        self.next(here=None)
        self.next(here=(4000, 4000))
        self.assertEqual(("ready", ["still"]), (lambda one: (one.id, kinds(one)))(self.next(5)))
        self.assertEqual("chored", self.next(chore=replace(job, key=8, text="没看到家园的按钮。")).id)

    def test_what_he_has_to_do_first_is_said_first(self):
        """关掉再开，还有更要紧的先说那个，缘故挂在提醒条最前面，弄好了那一屏再摆出来。
        跑图的勾没打过的（只用过作业，或者后来收回了）最要紧：那一屏上没有打勾的地方，大按钮点了没反应。"""
        out = kicked.Out("kicked", "重复登录")
        for name, more, done in (("need", dict(risk=False), dict(risk=True)), ("watch", dict(watch=Watching(True, NOW, "lost")), dict(watch=Watching())),
                                 ("remote", dict(owner="mcp:1"), dict(owner=None)), ("chore", dict(chore=ui_state.Chore(7, "看一遍家园")), dict(chore=None))):
            with self.subTest(name):
                self.setUp()
                got = self.next(out=out, **more)
                self.assertEqual((name, "out"), (got.id, got.alerts[0].kind))
                self.assertEqual("help", self.next(**done).id)
        self.setUp()
        self.index.ran_before = False
        got = self.next(out=out, setup={}, risk=False)
        self.assertEqual(("first", "out"), (got.id, got.alerts[0].kind), "第一次用的三步还没走完")

    def test_started_again_but_never_got_in(self):
        """他又点了开始，还没进到大世界就停了，后来又碰上维护：照样拦着。停下那一屏照旧，提醒条挂着缘故；收起来以后，写「可以开始了」的地方还是写着缘故。"""
        for out in (kicked.Out("kicked", "重复登录"), kicked.Out("upkeep", "服务器正在维护中")):
            with self.subTest(out.kind):
                self.setUp()
                self.next(out=out)
                self.not_today()
                self.start(out=None)                                        # 正在进去的路上，不算拦着
                self.assertEqual((), self.view.alerts)
                self.raw = replace(self.raw, stopped_at=self.raw.clock + .5, out=out)
                got = self.finish()
                self.assertEqual(("stopped", ["out"]), (got.id, [one.kind for one in got.alerts]))
                self.assertEqual(rest(out), got.alerts[0].line)
                self.assertEqual("help", self.next(86400).id, "又没进去成，是新的一回：停下那一屏翻篇以后，重新摆出来")
                self.not_today()
                got = self.next(out=out)
                self.assertEqual(("ready", rest(out)), (got.id, got.line))
                for text, case in (("启动超时!", "manual"), ("需要手动登录", "popup")):        # 再点一回，这回是游戏没打开、要重新登录：两件事各说各的
                    self.next(pending=True, out=None)
                    self.say(text)
                    self.raw = replace(self.raw, out=out)
                    got = self.finish()
                    self.assertEqual(("help", case, ["out", "help"]), (got.id, got.case, kinds(got)))
                    self.assertNotEqual(got.alerts[0].line, got.alerts[1].line)

    def test_thrown_out_in_the_middle_of_a_job(self):
        """作业做到一半号被退出来了：首页说的是作业怎么样了。点了「知道了」，写「可以开始了」的地方还是写着缘故。"""
        out = kicked.Out("kicked", "重复登录")
        got = self.next(out=out, chore=ui_state.Chore(7, "看一遍家园", ok=False, text=kicked.words(out)))
        self.assertEqual(("chored", kicked.words(out), ["help"]), (got.id, got.line, kinds(got)))
        self.assertEqual("chored", self.next(out=out, chore=ui_state.Chore(8, "看世界等级", ok=False, text="没看到世界等级。")).id)
        self.not_today()
        got = self.next()
        self.assertEqual(("ready", rest(out)), (got.id, got.line))

    def test_kept_out_goes_on_with_what_it_was_doing(self):
        """关掉再开以后，大按钮接着被退出来的时候在做的那件事，不是一律跑整张图。后来又点了一次、碰上维护或者被查的，那一次没飞起来、不记，做的还是那件事。
        没有可接着的写「开始跑图」：写「接着跑」，他以为只是登回去，按下去却是一趟新的整图。"""
        out, late = kicked.Out("kicked", "重复登录"), dict(ended="help", why="kicked")
        for now, words in ((out, "那边退出了，接着跑"), (kicked.Out("upkeep", "服务器正在维护中"), "开服了，接着跑"), (kicked.Out("barred", "已被封禁"), "看过了，接着跑")):
            for run, do in ((last(**late), (words, "resume_run", 2)), (last(**late, whole=False, route="hunt"), ("再打一次", "hunt_again", None)),
                            (last(**late, whole=False, route="goto"), ("再去一次", "go_again", None)),
                            (last(**late, whole=False, route="eggs", regions=("fls",)), ("弄好了，接着捡", "fetch_eggs", "弗利斯城邦")),
                            (last(whole=False, route="hunt"), ("开始跑图", "start_run", None)), (last(ended="done", seg=3), ("开始跑图", "start_run", None))):
                with self.subTest(run.route, why=run.why, now=now.kind):
                    self.setUp()
                    self.index.append(run)
                    got = self.next(out=now, route="default")
                    self.assertEqual(("help", *do), (got.id, got.main.text, got.main.do, got.main.arg))
                    self.assertEqual("接着跑的是新芽山谷，从第 2 段开始。" if do[1] == "resume_run" else "", got.small, "按下去跑哪张图、从第几段，按之前就写清楚")
        for since, do in (("2026-12-22 14:27:58", "hunt_again"), ("2026-12-22 14:28:02", "hunt_again"), ("2026-12-22 18:00:00", "start_run")):      # 那一趟是 14:28 停的
            self.setUp()
            self.index.append(last(**late, whole=False, route="hunt"))
            self.assertEqual(do, self.next(out=replace(out, since=since)).main.do, "以前也被顶过、后来进去过了的那一趟，跟这一回没关系")
        self.setUp()                                                        # 夜里停下，过了凌晨 4 点再来看：没有可接的了，按钮要能从头开始，不能还写着接着跑、按下去没反应
        self.index.append(last(**late))
        self.assertEqual("resume_run", self.next(out=out).main.do)
        got = self.next(14 * 3600, out=out)
        self.assertEqual(("help", "kicked", "开始跑图", "start_run"), (got.id, got.case, got.main.text, got.main.do))

    def test_the_games_own_words_are_not_the_summary(self):
        """断了线、接回去的时候才被查的：缘故先说，总结晚一拍才到，里头也裹着它。首页写的是那一句，不是整条总结。"""
        out = kicked.Out("barred", "您的账号已被封禁，如有问题请联系客服")
        self.start()
        self.fly(1, 5)
        self.next(.5, prepare=kicked.words(out), out=out)
        got = self.finish(f"没跑完（{kicked.words(out)}）：新芽山谷，用时 9 分钟，0/1 段到了终点，这趟没发现特殊奇波，有 12 个点没飞到。")
        self.assertEqual(("help", "barred", kicked.words(out)), (got.id, got.case, got.line))

    def test_the_words_written_for_him_win_over_the_summary(self):
        """停下的原话写在「游戏准备」里，总结晚一拍才到，里头也裹着它。从总结里认不出停在哪、要他做什么，得用原话。"""
        late = next(text for text in MORE if "还在放剧情" in text)
        self.start()
        self.fly(1, 5)
        self.next(.5, prepare=late)
        got = self.finish(f"没跑完（{late}）：新芽山谷，用时 2 分钟，0/1 段到了终点，这趟没发现特殊奇波。")
        self.assertEqual(("help", "popup", "看完这段剧情"), (got.id, got.case, got.steps[1].text))
        self.assertIn("还在放剧情", got.say)

    def test_a_reason_that_ends_with_a_stop(self):
        """有的缘故自己带着句号，拼进别的句子不能成了两个。"""
        self.start(route="goto")
        self.next(5, progress="去唤雷遗迹传送点")
        got = self.finish("没跑完（中途出了岔子。）：没到唤雷遗迹传送点（新芽山谷）。")
        self.assertEqual("中途出了岔子。没到唤雷遗迹传送点（新芽山谷）。", got.line)

    def test_the_server_he_chose_is_not_the_one_running(self):
        """选错了服停下来的：首页那一块除了叫他去改，还有一条路「就按我选的跑」（主人 2026-12-30）。大按钮照旧，手机上只有大按钮。"""
        said = "你选的是国服，开着的游戏是日服。请到「设置」里「是哪个服」改选日服，画面换成简体的也选它；就要照国服跑的，在那里点「我知道，就按我选的跑」，再点开始。"
        self.start()
        self.next(1, prepare=said)
        got = self.finish()
        self.assertEqual(("help", "你选的是国服，开着的游戏是日服。"), (got.id, got.line))
        self.assertEqual(("我知道，就按我选的跑", "force_server", got.main), (got.extra.text, got.extra.do, got.extra.arg))
        self.assertIn("改选日服", got.steps[0].text)
        self.assertNotEqual("force_server", got.second and got.second.do)

    def test_no_mount_on_the_way_to_one_place(self):
        """坐骑一直没出来：是要他帮忙，摆出去改哪一项，不是一句「没能飞到」。"""
        from src.kibo import tested
        said = tested.stop_mount(None, None)
        for paused in (True, False):
            self.setUp()
            self.start(route="goto")
            self.next(5, progress="去唤雷遗迹传送点")
            if paused:
                self.next(prepare=said)
            got = self.finish(f"没跑完（{said.rstrip('。')}）：没到唤雷遗迹传送点（新芽山谷）。")
            self.assertEqual("mount", got.case)
            self.assertTrue(any("空中骑乘快捷操作" in step.text for step in got.steps))

    def test_no_mount_at_all_while_hunting(self):
        """停之前就说了坐骑没出来，接着要花二十来秒把世界等级调回去：照样是要他帮忙，不能写成打完了。坐骑饿了的也一样。"""
        from src.kibo import tested
        mount = tested.stop_mount("zh-CN", None)
        for case, note, why, ask in (("mount", mount, mount.rstrip("。"), "空中骑乘快捷操作"), ("hungry", "坐骑食物或饱腹不足，已暂停", "坐骑饱腹不足，请先喂一下坐骑", "喂")):
            for wait in (1, 25):
                with self.subTest(case, wait=wait):
                    self.setUp()
                    self.start(route="hunt")
                    self.next(60, hunt=HUNT, hunt_on=True)
                    self.next(1, prepare=note)
                    told = f"{why}。这次刷了 1 分钟，打了 0 只。"
                    self.next(wait, hunt=replace(HUNT, phase="done", kills=0, tier="", said=told), hunt_on=False)
                    got = self.finish()
                    self.assertEqual(("help", case, "hunt_again"), (got.id, got.case, got.main.do))
                    self.assertTrue(any(ask in step.text for step in got.steps))
                    self.assertIn("这次刷了 1 分钟", got.small)
                    if case == "mount":
                        self.assertNotIn(ask, got.small, "同一句不写两遍")

    def test_blocked_again_while_carrying_on(self):
        """接着第 2 段跑，游戏没打开。弄好以后还是从第 2 段，不能从头来。跑哪张图、从第几段，按之前就写着。"""
        self.index.append(last())
        self.start(first=2)
        self.next(prepare="需要人工确认登录、付费或弹窗")
        got = self.finish()
        self.assertEqual(("resume_run", 2, "接着跑的是新芽山谷，从第 2 段开始。"), (got.main.do, got.main.arg, got.small))

    def test_blocked_again_at_the_start_of_the_second_map(self):
        """两张都跑，停在第二张的第 1 段：接着跑是借成只跑第二张、从第 1 段开始。没起飞就停了，不能变成从第一张重飞。"""
        both = ui_state.BOTH
        self.index.append(last(choice=both, regions=("xysg", "fls"), seg=1, total=5))
        self.start(first=1, choice="弗利斯城邦")
        self.next(prepare="需要人工确认登录、付费或弹窗", choice=both)
        got = self.finish()
        self.assertEqual(("resume_run", 1, "接着跑的是弗利斯城邦，从第 1 段开始。"), (got.main.do, got.main.arg, got.small))
        self.start(first=1)                                                 # 他点的是「从头跑」，弄好以后也是从头
        self.next(prepare="需要人工确认登录、付费或弹窗")
        self.assertEqual("start_run", self.finish().main.do)

    def test_nothing_today_to_carry_on_from(self):
        """从中间段开始、还没起飞就停下，今天又没有一趟接得上的：过了凌晨 4 点，自己填的起始段，AI 从中间段开的。
        大按钮得从头开始：还写着接着跑的话，按下去 resume_run 不收，一点反应都没有。"""
        for name, runs in (("一趟都没有", ()), ("昨天的", (last(day="2026-12-21", start="2026-12-21 13:50:00", end="2026-12-21 14:28:00"),)), ("今天的跑完了", (last(ended="done", seg=3),))):
            with self.subTest(name):
                self.setUp()
                for run in runs:
                    self.index.append(run)
                self.start(first=2)
                self.next(prepare="需要人工确认登录、付费或弹窗")
                got = self.finish()
                self.assertEqual(("help", "popup", "start_run", None, ""), (got.id, got.case, got.main.do, got.main.arg, got.small))

    def test_framework_could_not_start_it(self):
        self.next(pending=True)
        self.say("启动超时!")
        self.assertEqual(("help", "manual"), (self.finish().id, self.view.case))

    def test_stopped_by_hand(self):
        self.start()
        self.fly(1, 49)
        self.fly(2, 20)
        got = self.next(stopped_at=self.raw.clock + .4, enabled=False)
        self.assertEqual("stopping", got.id)
        got = self.finish(HALTED)
        self.assertEqual(("stopped", 2), (got.id, got.main.arg))
        self.assertEqual("stopped", self.next(28).id)
        got = self.next(3)
        self.assertEqual(("resume", "你点了停止"), (got.id, got.line.split("，")[2].split("。")[0]))

    def test_a_planned_trip_is_written_down_as_one(self):
        """「让软件规划」的那一趟：记的是看没看过的地方，不是「一条自己的线」；没排成、飞了默认路线的，照整张图记。跑完才改的扫描范围不算它的。"""
        for fell in (False, True):
            with self.subTest(fell=fell), patch.object(ui_state.run_index, "scan_now", side_effect=lambda: now[0]):
                now = [150]
                self.start(route="auto", low=15, fell=False)
                self.fly(1, 0, fell=fell)
                self.assertEqual("default" if fell else "auto", self.facts.flown)
                self.assertEqual(fell, self.view.line is not None and "没看过" not in self.view.line)
                self.fly(3, 39, 1800)
                now[0] = None
                self.finish("整图全部跑完")
                run = self.index.last()
                self.assertEqual((fell, "" if fell else "auto", "新芽山谷" if fell else ""), (run.whole, run.route, run.choice))
                self.assertEqual(150, run.scan)
            self.next(60, fell=False)

    def test_stopped_on_a_line_of_my_own(self):
        """画的线停在半路，平时选的整图路线已经还回来了：不能说「接着上次跑」，那会从整图的第 2 段飞起。"""
        self.start(route="recorded")
        self.fly(1, 49)
        self.fly(2, 20)
        self.next(stopped_at=self.raw.clock + .4, enabled=False)
        self.finish(HALTED)
        self.assertEqual("ready", self.next(40, route="default").id)
        self.assertFalse(self.index.last().whole)

    def test_reason_from_the_time_before(self):
        """上一趟坐骑饿了，这一趟一句话没说就退了：不能还说坐骑饿了。"""
        self.start()
        self.fly(1, 5)
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        self.assertEqual("hungry", self.finish(HUNGRY).case)
        self.start()
        self.fly(1, 5)
        self.assertEqual(("help", "other"), (self.finish().id, self.view.case))

    def test_stopped_by_hand_the_time_before(self):
        """上一趟是人停的，这一趟是坐骑饿了。"""
        self.start()
        self.fly(1, 5)
        self.next(stopped_at=self.raw.clock + .1)
        self.assertEqual("stopped", self.finish(HALTED).id)
        self.start()
        self.fly(1, 5)
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        self.assertEqual(("help", "hungry"), (self.finish(HUNGRY).id, self.view.case))

    def test_stopped_before_taking_off(self):
        self.start()
        self.next(stopped_at=self.raw.clock + .4)
        got = self.finish()
        self.assertEqual(("stopped", "你点了停止，还没起飞", "start_run"), (got.id, got.say, got.main.do))
        self.assertIsNone(self.index.last())

    def test_cancelled_before_the_game_is_open(self):
        """2026-12-22 真出过：启动时卡了几秒，对着「开始」点下去其实是取消。状态条却写「停下来了，要你帮个忙：出了点没见过的事」。
        从哪里取消的都一样，连只看得到「不排队了」的那种也算自己停的。"""
        for heard in (True, False):
            with self.subTest(heard=heard):
                self.setUp()
                self.next(pending=True)
                self.next(3)
                more = dict(stopped_at=self.raw.clock + .4) if heard else {}
                self.next(.5, pending=False, starting=False, **more)
                got = self.next(.5)
                self.assertEqual(("stopped", "你点了停止，还没起飞", ("开始跑图", "start_run")), (got.id, got.say, (got.main.text, got.main.do)))
                self.assertEqual((), got.alerts)
                self.assertIsNone(self.index.last())
                self.assertEqual("ready", self.next(31).id)

    def first_of_two(self, **more):
        """两张都跑，新芽山谷飞到头了。"""
        plan = (50, 60, 40, 30, 30, 30, 30, 30)
        self.start(choice=BOTH, **more)
        self.fly(1, 0, plan=plan)
        self.fly(3, 39, 1800, plan=plan)

    def test_the_second_map_never_took_off(self):
        """玩家（1.1.2）：「跑完一张就停了，显示跑完了」。第二张一段一段全跳过，任务也说走到了末段：不算跑完，接着跑的是第二张的第 1 段。"""
        self.first_of_two()
        self.next(100, log="本轮跳过：弗利斯城邦 第 1/5 段（取不到游戏画面）；弗利斯城邦 第 2/5 段（取不到游戏画面）")
        self.say("整图已跑到末段，部分点段已跳过")
        got = self.finish("没跑完（弗利斯城邦没跑成，取不到游戏画面）：新芽山谷、弗利斯城邦，用时 32 分钟，3/8 段到了终点，这趟没发现特殊奇波，有 150 个点没飞到。")
        self.assertEqual(("help", "resume_run", 1), (got.id, got.main.do, got.main.arg))
        self.assertIn("弗利斯城邦没跑成，取不到游戏画面", got.line)
        run = self.index.last()
        self.assertEqual((("xysg", "fls"), 1, 5, "help", {"xysg": 30.0}), (run.regions, run.seg, run.total, run.ended, run.minutes), "等着传送的那一会儿不算新芽山谷的")
        self.assertTrue(self.index.flown("xysg", run.day).done)
        self.assertFalse(self.index.flown("fls", run.day).done)

    def test_could_not_be_sent_to_the_second_map(self):
        self.first_of_two()
        self.say("连续五次传送失败，暂停跑图")
        got = self.finish("没跑完（连续五次传送失败）：新芽山谷、弗利斯城邦，用时 32 分钟，3/8 段到了终点，这趟没发现特殊奇波，弗利斯城邦没跑。", 120)
        self.assertEqual(("help", "portal", "resume_run", 1), (got.id, got.case, got.main.do, got.main.arg))
        self.assertIn("弗利斯城邦", got.small)

    LAID = 50, 60, 40, 30, 30, 30, 30, 30

    def test_only_the_first_part_of_the_second_map_was_flown(self):
        """第二张只飞了第 1 段，后面全跳过：不许写「跑完了」，不许记成今天飞齐，接着跑从第 2 段起。"""
        self.first_of_two()
        self.fly(1, 0, 60, region="fls", offset=3, plan=self.LAID)
        self.fly(1, 29, 300, region="fls", offset=3, plan=self.LAID)
        self.next(100, log="本轮跳过：弗利斯城邦 第 2/5 段（取不到游戏画面）")
        self.say("整图已跑到末段，部分点段已跳过")
        got = self.finish("没跑完（弗利斯城邦第 2 段起没跑成，取不到游戏画面）：新芽山谷、弗利斯城邦，用时 40 分钟，4/8 段到了终点，这趟没发现特殊奇波，有 120 个点没飞到。")
        self.assertEqual(("help", "resume_run", 2), (got.id, got.main.do, got.main.arg))
        self.assertIn("弗利斯城邦第 2 段起没跑成", got.line)
        self.assertIn("停在弗利斯城邦第 2 段", got.small)
        self.assertEqual((True, (False, 2)), (self.index.flown("xysg", "2026-12-22").done, (lambda one: (one.done, one.seg))(self.index.flown("fls", "2026-12-22"))))
        self.assertEqual("resume", self.press_away().id)

    def press_away(self):
        self.not_today()
        return self.next()

    def test_the_last_parts_of_the_only_map_were_never_flown(self):
        """只跑一张的也一样。哪怕只差最后一段，后来捡蛋时自己点了停止，也不算今天飞齐了。"""
        said = "没跑完（新芽山谷第 {} 段起没跑成，取不到游戏画面）：新芽山谷，用时 9 分钟，{}/3 段到了终点，这趟没发现特殊奇波，有 40 个点没飞到。"
        for k, points in ((2, 49), (3, 59)):
            for eggs in (False, True):
                with self.subTest(k=k, eggs=eggs):
                    self.setUp()
                    self.start(route="default")
                    self.fly(1, 0)
                    self.fly(k - 1, points, 600)
                    if eggs:
                        self.next(5, progress="新芽山谷 第 1/19 个蛋")
                        self.next(60, stopped_at=self.raw.clock + .1)
                    else:
                        self.say("整图已跑到末段，部分点段已跳过")
                    self.finish(said.format(k, k - 1))
                    run, one = self.index.last(), self.index.flown("xysg", "2026-12-22")
                    self.assertNotEqual("done", run.ended)
                    self.assertEqual((k, False, k), (run.seg, one.done, one.seg))
                    self.assertEqual("resume", self.press_away().id)
                    self.assertEqual(k, self.view.main.arg)

    def test_the_first_map_never_took_off_but_the_second_did(self):
        """头一张一段没起飞、第二张飞齐了：停在的是头一张。不能叫他接着飞第二张，也不能把第二张记成没飞齐。"""
        self.start(choice=BOTH)
        self.fly(1, 0, plan=self.LAID, region="fls", offset=3, first=4)
        self.fly(5, 29, 1800, plan=self.LAID, region="fls", offset=3, first=4)
        self.say("整图已跑到末段，部分点段已跳过")
        got = self.finish("没跑完（新芽山谷没跑成，取不到游戏画面）：新芽山谷、弗利斯城邦，用时 32 分钟，5/8 段到了终点，这趟没发现特殊奇波，有 150 个点没飞到。")
        self.assertEqual(("help", "resume_run", 1), (got.id, got.main.do, got.main.arg))
        self.assertIn("停在新芽山谷第 1 段", got.small)
        run = self.index.last()
        self.assertEqual((("fls", "xysg"), 1, 3), (run.regions, run.seg, run.total))
        self.assertEqual((True, False), tuple(self.index.flown(region, run.day).done for region in ("fls", "xysg")))

    def test_stopped_twice_at_the_start_of_the_second_map(self):
        """停在第二张第 1 段，接着跑（借成只跑这一张）又在第 1 段停下：还是接着跑，不能变成两张都从头，新芽山谷飞齐了的。"""
        for ending, status, seen in (("stopped", HALTED, "stopped"), ("help", "跑完了，但有路段没到终点：弗利斯城邦，用时 1 分钟，0/1 段到了终点，这趟没发现特殊奇波。", "help")):
            with self.subTest(ending):
                self.setUp()
                self.first_of_two()
                self.fly(1, 3, 60, region="fls", offset=3, plan=self.LAID)
                self.next(stopped_at=self.raw.clock + .1)
                self.finish(HALTED)
                self.start(choice="弗利斯城邦", stopped_at=None)
                self.next(1, choice=BOTH)                                       # 读到设置就还回去了
                self.fly(1, 5, 60, region="fls", offset=0, plan=self.LAID[3:])
                if ending == "stopped":
                    self.next(stopped_at=self.raw.clock + .1)
                else:
                    self.say("坐骑食物或饱腹不足，已暂停跑图")
                got = self.finish(status)
                self.assertEqual((seen, "resume_run", 1), (got.id, got.main.do, got.main.arg))
                got = self.press_away()
                self.assertEqual(("resume", "resume_run", 1), (got.id, got.main.do, got.main.arg))
                self.assertNotIn("前面 0 段", got.line)
                self.assertIn("新芽山谷今天飞完了，接下来是弗利斯城邦", got.line)

    def test_stopped_before_the_first_map_is_over(self):
        """第一张还没飞到头就停了：接着跑的还是第一张，后面那张本来就没轮到。"""
        plan = (50, 60, 40, 30, 30, 30, 30, 30)
        self.start(choice=BOTH)
        self.fly(1, 0, plan=plan)
        self.fly(3, 10, 900, plan=plan)
        self.next(stopped_at=self.raw.clock + .1)
        self.assertEqual(("stopped", 3), (self.finish(HALTED).id, self.view.main.arg))
        self.assertEqual(("xysg",), self.index.last().regions)

    def test_stopped_while_the_game_is_being_opened(self):
        """任务页上的「停止」不经过 actions，准备游戏时说过的话里又有「启动器」三个字，也不能算成游戏没能自己打开。"""
        self.start()
        self.next(prepare="正在检查启动器和游戏画面…", game=False)
        self.next(5, log="启动器已通过命中测试点击「启动游戏」，等待游戏窗口")
        self.next(stopped_at=self.raw.clock + .4, enabled=False)
        self.assertEqual(("stopped", "你点了停止，还没起飞"), (self.finish().id, self.view.say))

    def test_my_line_cannot_be_carried_on(self):
        """画的线分了几段、停在第 2 段：接着跑会从整张图的第 2 段起，飞的不是那条线。"""
        self.start(route="recorded")
        self.fly(1, 49)
        self.fly(2, 20)
        self.next(stopped_at=self.raw.clock + .1)
        got = self.finish(HALTED)
        self.assertEqual(("stopped", "再跑一趟", None), (got.id, got.main.text, got.second))
        self.assertNotIn("段", got.line)
        self.assertEqual("ready", self.next(40).id)

    def test_stop_that_does_not_finish(self):
        """10 秒还没停好，多半是按键没松开。任务自己说了是没进展，就按没进展说。"""
        self.start()
        self.fly(1, 10)
        self.next(stopped_at=self.raw.clock + .4, enabled=False)
        self.assertEqual("stopping", self.next(9).id)
        self.assertEqual(("help", "keys"), (self.next(2).id, self.view.case))
        self.say("任务线程没有响应。跑图已经 190 秒没有任何进展，已自动松开按键并停止。")
        self.assertEqual("stuck", self.next().case)

    def test_stopped_from_the_top_bar(self):
        """框架顶栏上的小叉不经过 actions，只看得到任务被关掉了。"""
        self.start()
        self.fly(1, 49)
        self.fly(2, 5)
        self.assertEqual("run", self.next(enabled=False).id)             # 自己跑完也会这样闪一下，先不说
        self.assertEqual("stopping", self.next(1).id)
        self.assertEqual("stopped", self.finish(HALTED).id)

    def test_found_one_and_set_to_stop(self):
        self.start(on_found="stop")
        self.fly(1, 10)
        self.next(finds=(replace(STAR, at=self.raw.now),))
        got = self.finish("跑完了，但有路段没到终点：新芽山谷，用时 2 分钟，0/1 段到了终点，发现特殊奇波 1 只。")
        self.assertEqual(("found_stop", "star"), (got.id, got.dot))
        self.assertIn("唤雷遗迹传送点东边 120 米", got.line)
        self.assertEqual(("stopped", "found", 1), (lambda run: (run.ended, run.why, run.found))(self.index.last()))

    def test_another_program_took_over(self):
        self.start()
        self.fly(1, 49)
        self.fly(2, 5)
        self.assertEqual("remote", self.next(owner="mcp:1").id)
        self.finish("跑完了，但有路段没到终点：新芽山谷，用时 9 分钟，1/2 段到了终点，这趟没发现特殊奇波。")
        self.assertIn("别的程序接手", self.next(owner=None).line)
        self.assertEqual(("stopped", "taken"), (lambda run: (run.ended, run.why))(self.index.last()))

    def test_every_part_was_skipped(self):
        """2026-12-22 09:01 那趟：助手断了，三段一段没飞，任务说「跑到末段」。"""
        self.start()
        self.fly(1, 0, 30)
        self.fly(2, 0, 30, plan=(50, 60, 40))
        self.fly(3, 0, 30)
        self.next(100, log="本轮跳过：新芽山谷 第 3/3 段（和子会话输入助手的连接断开了）")
        self.say("整图已跑到末段，部分点段已跳过")
        got = self.finish("跑完了，但有路段没到终点：新芽山谷，用时 5 分钟，0/3 段到了终点，这趟没发现特殊奇波，有 178 个点没飞到。")
        self.assertEqual(("help", "desk", "reconnect"), (got.id, got.case, got.main.do))
        self.assertEqual({}, self.index.last().minutes)

    def test_a_part_that_fell_short_is_not_a_full_map(self):
        """飞过了九成多，总结却说有一段没到终点：这趟的时间不拿去估下一趟，和从旧日志补的一个算法。"""
        self.start()
        self.fly(1, 48)
        self.fly(2, 59, 600)
        self.fly(3, 39, 600)
        self.say("整图已跑到末段，部分点段已跳过")
        self.finish("跑完了，但有路段没到终点：新芽山谷，用时 21 分钟，2/3 段到了终点，这趟没发现特殊奇波，有 1 个点没飞到。")
        self.assertEqual(("done", {}), (self.index.last().ended, self.index.last().minutes))

    def test_the_very_last_point_is_never_seen(self):
        """2026-12-24 起四趟飞齐的整图都没记下用了多久：到最后一个点的那一刻任务就把进度清了，界面半秒看一次，看到的还差一个点。最后一段只有 3 个点，差一个就不到九成。
        几段到了终点，任务的总结写得清清楚楚，照它的。总结说有一段没到的，仍然不记。"""
        for said, minutes in (("跑完了：新芽山谷，用时 21 分钟，3/3 段到了终点，这趟没发现特殊奇波。", {"xysg": 20.0}),
                              ("跑完了，但有路段没到终点：新芽山谷，用时 21 分钟，2/3 段到了终点，这趟没发现特殊奇波，有 1 个点没飞到。", {}),
                              ("跑完了：新芽山谷，用时 21 分钟，2/2 段到了终点，这趟没发现特殊奇波。", {})):          # 总结里少了一段：没有起飞过的那种
            with self.subTest(said):
                self.start(route="default")
                self.fly(1, 0, plan=(50, 60, 3))
                self.fly(2, 59, 600, plan=(50, 60, 3))
                self.fly(3, 2, 600, plan=(50, 60, 3))
                self.say("整图全部跑完")
                self.finish(said)
                self.assertEqual(("done", minutes), (self.index.last().ended, self.index.last().minutes))
                self.next(40)

    def test_eggs_right_after_a_last_point_nobody_saw(self):
        """最后一个点没看见，接着就去顺便捡蛋，捡到一半被退出来：整张图还是飞完了的，不叫他从最后一段接着跑。"""
        self.start(route="default")
        self.fly(1, 0, plan=(50, 60, 3))
        self.fly(2, 59, 600, plan=(50, 60, 3))
        self.fly(3, 2, 600, plan=(50, 60, 3))
        self.next(5, progress="新芽山谷 第 1/19 个蛋")
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        self.finish("跑完了：新芽山谷，用时 21 分钟，3/3 段到了终点，这趟没发现特殊奇波，顺便捡到 7 个蛋，捡蛋半路停下了（坐骑饿了）。")
        self.assertEqual(("done", ["xysg"]), (self.index.last().ended, list(self.index.last().minutes)))

    def test_the_last_words_may_come_a_moment_late(self):
        """通知要排队才到界面这边，任务已经退了，原因可能晚一拍才来。"""
        self.start()
        self.fly(1, 5)
        self.next(enabled=False, running=False, plan=(), counts={}, overall="")
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        self.assertEqual("hungry", self.next().case)

    def test_last_part_given_up_halfway(self):
        self.start()
        self.fly(1, 0, 30)
        self.fly(3, 16, 900)                                             # 40 个点飞了 16 个
        self.next(5, log="本轮跳过：新芽山谷 第 3/3 段（和子会话输入助手的连接断开了）")
        self.say("整图已跑到末段，部分点段已跳过")
        got = self.finish("跑完了，但有路段没到终点：新芽山谷，用时 16 分钟，2/3 段到了终点，这趟没发现特殊奇波，有 24 个点没飞到。")
        self.assertEqual(("help", "desk", 3), (got.id, got.case, self.index.last().seg))

    def test_no_tick_no_run(self):
        """从任务页直接点开始、又没勾风险：任务自己就退了，这是差一步，不是出了事。"""
        self.next(risk=False)
        self.start()
        self.say("自动跑图会模拟键鼠：请先在任务设置里勾选「我已了解键鼠模拟的封号风险」")
        self.assertEqual("need", self.finish().id)

    def test_hunting_from_start_to_end(self):
        """反复打一种奇波那种趟：流程建好以前算在开游戏；问了话马上弹通知；到点收尾；结束时照流程的总结说。"""
        self.start(route="hunt", stopped_at=1.)
        self.assertEqual("boot", self.next(90).id)
        self.assertEqual("run", self.next(30, hunt=replace(HUNT, kills=0), hunt_on=True).id)
        self.tracker.turned = False
        self.assertEqual(("asked", True), (self.next(5, hunt=replace(HUNT, phase="ask", ask=SWEEP)).id, self.tracker.turned))
        self.tracker.turned = False
        self.next(5)
        self.assertFalse(self.tracker.turned, "同一问只提醒一次")
        self.assertEqual("run", self.next(5, hunt=HUNT).id)
        self.assertEqual("closing", self.next(60, hunt=replace(HUNT, phase="clean", closing=True)).id)
        told = "到了你设的时长。这次刷了 2 小时，打了 312 只，抓到 0 只特殊奇波。"
        self.next(20, hunt=replace(HUNT, phase="done", kills=312, said=told), hunt_on=False)         # 流程收场只有几十毫秒，看到的时候它已经没了
        got = self.finish()
        self.assertEqual(("done", told), (got.id, got.line))
        run = self.index.last()
        self.assertEqual(("hunt", False, "done", 312, ("xysg",)), (run.route, run.whole, run.ended, run.kills, run.regions))
        self.tracker.dismiss()
        self.assertEqual("ready", self.next(5, route="default").id, "不能说「接着上次跑」")
        self.start()                                                     # 接着去跑图：上一趟的流程还留着样子，不能当成是这一趟的
        self.assertEqual((None, "run"), (self.facts.hunt, self.fly(1, 5).id))

    def test_hunting_stopped_by_hand(self):
        """点一下停止：先收尾，过了十秒也不能说「按键可能没松开」。收完尾才算停好。"""
        self.start(route="hunt")
        self.next(60, hunt=HUNT, hunt_on=True)
        self.next(1, stopped_at=self.raw.clock + .5, hunt=replace(HUNT, phase="clean", closing=True))
        self.assertEqual("closing", self.next(40).id)
        self.tracker.turned = False
        for more in (dict(), dict(hunt_on=False), dict()):               # 流程走完了，任务还要一会儿才退：关记录、收助手
            got = self.next(1, hunt=replace(HUNT, phase="done", tier="", said="你按了停止。这次刷了 35 分钟，打了 41 只。"), **more)
            self.assertEqual(("stopping", False), (got.id, self.tracker.turned), "收尾花掉的那几十秒不算没停好")
        self.assertEqual(("stopped", "你按了停止。这次刷了 35 分钟，打了 41 只。"), (self.finish().id, self.view.line))
        self.assertEqual("ready", self.next(40, route="default").id)

    def test_hunting_level_left_low_stays(self):
        """等级没调回去的那一句，留着等他点。人多半没盯着，三十秒就收掉的话，回来只看到「准备好了，可以开始」。过了凌晨 4 点也留着。"""
        self.start(route="hunt")
        self.next(60, hunt=HUNT, hunt_on=True)
        told = "你按了停止。档位没调回「灵之星流」，现在是「初之星溯」。请你在大地图左上角自己调回来。"
        self.next(1, stopped_at=self.raw.clock + .5, hunt=replace(HUNT, phase="clean", closing=True))
        self.next(20, hunt=replace(HUNT, phase="done", said=told), hunt_on=False)
        self.finish()
        for seconds in (40, 24 * 3600):
            self.assertIn("世界等级没调回", self.next(seconds, route="default").say)
        got = view(replace(self.facts, found=1, marked=1))
        self.assertEqual(("see_found", "知道了"), (got.main.do, got.second.text), "这一趟发现过的也要有「知道了」，不然没有地方点")
        self.tracker.dismiss()
        self.assertNotIn("世界等级", self.next(1).say)

    def test_level_left_low_is_not_forgotten_by_doing_something_else(self):
        """等级没调回去，没点「知道了」就去看一遍仓库、跑一趟图：上一趟翻篇了，等级可还低着。提醒条上接着写，直到他点了，或者下一趟打奇波把它调了回去。"""
        from src.ui.ui_state import Chore

        def low():
            return [(alert.title, [button.do for button in alert.buttons]) for alert in self.view.alerts if alert.kind == "tier"]

        def hunt(left):
            self.start(route="hunt", stopped_at=None)
            self.next(60, hunt=HUNT, hunt_on=True)
            self.assertEqual([], low(), "正在打，打完它自己会调")
            self.next(5, hunt=replace(HUNT, phase="done", tier=left, said="停了。"), hunt_on=False)
            self.finish()
            self.next(5, hunt=None, route="default")
        said = [("新芽山谷的世界等级还没调回「灵之星流」", ["ok_tier"])]
        hunt("灵之星流")
        self.assertIn("世界等级没调回", self.view.say)
        self.assertEqual([], low(), "刚停下来的那一块自己写着")
        self.next(5, chore=Chore(1, "看一遍仓库"))
        self.assertEqual(said, low())
        self.next(5, chore=Chore(1, "看一遍仓库", ok=True, text="看完了。"))
        self.start()
        self.fly(1, 5)
        self.assertEqual(said, low())
        self.finish(DONE)
        self.assertEqual(said, low())
        self.tracker.dismiss()
        self.next(1)
        self.assertEqual(said, low(), "跑图那一块点掉了，等级还是低的")
        hunt("")
        self.assertEqual([], low(), "这一趟把它调回去了")
        hunt("灵之星流")
        self.tracker.forget_tier("xysg")
        self.assertNotIn("世界等级", self.next(1).say)
        self.assertEqual([], low())

    def test_level_left_low_outlives_a_run_that_leaves_the_level_alone(self):
        """外服、单子上不动世界等级的那一趟，等级一眼都没看过，账上还欠着：上回的提醒照旧留着。真调回去了的才收掉。"""
        def titles():
            return [alert.title for alert in self.view.alerts if alert.kind == "tier"]

        def hunt(**left):
            self.start(route="hunt", stopped_at=None)
            self.next(60, hunt=replace(HUNT, **left), hunt_on=True)
            during.append(titles())
            self.next(5, hunt=replace(HUNT, phase="done", said="停了。", **left), hunt_on=False)
            self.finish()
            self.tracker.dismiss()
            self.next(5, hunt=None, route="default")
        during = []
        hunt()
        low = ["新芽山谷的世界等级还没调回「灵之星流」"]
        self.assertEqual(low, titles())
        hunt(tier="", owes=True)
        self.assertEqual(low, titles(), "没碰过，不等于调回去了")
        self.assertEqual([[], low], during, "正打着的那一趟不碰等级，几个小时里也要看得到")
        hunt(tier="")
        self.assertEqual([], titles())

    def test_level_left_low_when_it_needs_help(self):
        got = view(over("help:dropped", flown="hunt", route="hunt", hunt=HUNT, left_low=(("xysg", HUNT.tier),)))
        self.assertEqual(["help", "tier"], [alert.kind for alert in got.alerts], "帮忙那一页写的是怎么接上，等级得另外说")

    def test_level_left_low_belongs_to_one_map_and_one_account(self):
        """两张图的世界等级各调各的，两个号也是。在另一张图上打完一趟、换了一个号，都不算调回去了；换回来还要接着说。"""
        def titles():
            return [alert.title for alert in self.view.alerts if alert.kind == "tier"]

        def hunt(region, left):
            self.start(route="hunt", stopped_at=None)
            self.next(60, hunt=replace(HUNT, region=region), hunt_on=True)
            self.next(5, hunt=replace(HUNT, phase="done", region=region, tier=left, said="停了。"), hunt_on=False)
            self.finish()
            self.tracker.dismiss()
            self.next(5, hunt=None, route="default")
        self.next(who="a")
        hunt("xysg", "灵之星流")
        hunt("fls", "")
        self.assertEqual(["新芽山谷的世界等级还没调回「灵之星流」"], titles(), "弗利斯那一趟好好收了尾，新芽可还低着")
        self.next(who="b")
        self.assertEqual([], titles(), "这个号的等级没人动过，叫他去调就调错了")
        self.next(who="a")
        self.assertEqual(1, len(titles()))
        self.tracker.forget_tier("xysg")
        self.next()
        self.assertEqual([], titles())

    def test_a_level_lowered_before_the_account_was_known(self):
        self.start(route="hunt")
        self.next(60, hunt=HUNT, hunt_on=True)
        self.next(5, who="a")
        self.assertEqual({"a": {"xysg": "灵之星流"}}, self.tracker.low)

    def test_hunting_through_the_night(self):
        """打一整夜很平常。凌晨 4 点地图上的标记清空了，这一趟出过的那一只不能跟着变成 0 只；怎么停的，到早上还得看得到。"""
        self.start(route="hunt")
        self.next(60, hunt=HUNT, hunt_on=True)
        self.next(5, finds=(STAR,), hunt=replace(HUNT, found=1))
        self.assertEqual((1, 1), (self.facts.found, self.facts.marked))
        night = 14 * 3600
        self.next(night, finds=(), hunt=replace(HUNT, found=1))
        self.assertEqual((1, 0), (self.facts.found, self.facts.marked))
        self.next(5, hunt=replace(HUNT, phase="done", tier="", found=1, said="到了你设的时长。"), hunt_on=False)
        got = self.finish()
        self.assertEqual(("done", "hunt_again", 1), (got.id, got.main.do, self.index.last().found))
        self.assertEqual("done", self.next(20 * 3600, route="default").id, "又过了一次凌晨 4 点，也还留着")
        self.assertEqual("ready", self.next(5 * 3600).id)

    def test_what_the_hunt_itself_says_is_no_accident(self):
        """流程发的通知带着「打群落：」的开头，说的就是总结那一句。全队倒下停的，不能写成「游戏里有个窗口要你点」。"""
        told = "角色倒下了，没能自己复活：请自己点「复活」。这次刷了 35 分钟，打了 41 只。"
        self.start(route="hunt")
        self.next(60, hunt=HUNT, hunt_on=True)
        self.say(f"打群落：{told}")
        self.next(1, hunt=replace(HUNT, phase="done", tier="", said=told), hunt_on=False)
        got = self.finish()
        self.assertEqual(("done", told), (got.id, got.line))

    def test_the_hunt_breaking_down_asks_for_help(self):
        told = "软件出了错，先停下。这次用了 35 分钟，打了 41 只。"
        self.start(route="hunt")
        self.next(60, hunt=HUNT, hunt_on=True)
        self.next(1, hunt=replace(HUNT, phase="done", tier="", said=told), hunt_on=False)
        got = self.finish()
        self.assertEqual(("help", "other", told), (got.id, got.case, got.line))

    def test_hunting_counts_only_this_time(self):
        """断了以后照原单子接着打，流程从上次的 41 只往上数。这一趟的记录只算这一趟的，不然加起来多出 41 只。"""
        self.start(route="hunt")
        self.next(60, hunt=HUNT, hunt_on=True)
        self.next(600, hunt=replace(HUNT, kills=51))
        self.next(1, hunt=replace(HUNT, phase="done", kills=51, tier="", said="到了你设的时长。"), hunt_on=False)
        self.finish()
        self.assertEqual(10, self.index.last().kills)

    def test_hunting_does_not_lose_the_place(self):
        """跑到第 2 段停了，去打了一会儿奇波，回来还能接着上次跑。"""
        self.start(route="default", choice="新芽山谷", stopped_at=None)
        self.fly(1, 49)
        self.fly(2, 20)
        self.next(stopped_at=self.raw.clock + .1)
        self.finish(HALTED)
        self.next(40)
        self.start(route="hunt", stopped_at=None)
        self.next(60, hunt=HUNT, hunt_on=True)
        self.next(5, hunt=replace(HUNT, phase="done", tier="", said="到了你设的时长。"), hunt_on=False)
        self.finish()
        self.tracker.dismiss()
        self.assertEqual(("resume", 2), (self.next(1, route="default").id, self.view.main.arg))

    def test_hunting_ignores_stop_when_found(self):
        """「发现以后停下来」管的是跑图。打奇波的停不停归流程管，它的总结不能被盖掉。"""
        self.start(route="hunt", on_found="stop")
        self.next(60, hunt=HUNT, hunt_on=True)
        self.next(5, finds=(replace(STAR, at=self.raw.now),), hunt=replace(HUNT, phase="act"))
        self.next(5, hunt=replace(HUNT, phase="done", tier="", said="特殊奇波处理完了。"), hunt_on=False)
        got = self.finish()
        self.assertEqual(("done", "特殊奇波处理完了。"), (got.id, got.line))

    def test_hunting_dropped_at_once(self):
        """收尾时又点了一下：马上放手。这时候没松开键，就是真的没松开。"""
        self.start(route="hunt")
        self.next(60, hunt=HUNT, hunt_on=True)
        self.next(1, stopped_at=self.raw.clock + .5, hunt=replace(HUNT, phase="clean", closing=True))
        for on in (True, False):                                         # 线程卡住的时候流程还在，样子也还是收尾；可任务已经关了，不会再调了
            with self.subTest(on=on):
                self.next(1, stopped_at=self.raw.clock + .5, hunt_on=on, enabled=False)
                self.assertEqual("stopping", self.next(5).id)
                self.assertEqual(("help", "keys"), (self.next(10).id, self.view.case))

    def test_hunting_that_never_began(self):
        """单子不对、没有这张图的资料：任务说过为什么，照着写，不算出事。"""
        self.start(route="hunt")
        self.say("本机没有新芽山谷的群落资料，不知道去哪打。")
        self.next(30, status="没打成：本机没有新芽山谷的群落资料，不知道去哪打。")
        got = self.finish()
        self.assertEqual(("done", "这次没打成", "本机没有新芽山谷的群落资料，不知道去哪打。"), (got.id, got.say, got.line))

    def test_hunting_said_why_but_the_loop_did_not(self):
        """流程建好了却一步没走（要先飞去另一张图，没飞成），或者连流程都没建：缘故是任务说的，不能写「说不准为什么」。"""
        for said, made in (("没能去到弗利斯城邦：等画面超过 90 秒", True), ("没打成：这台电脑上没有新芽山谷的地形，没有开始。", False)):
            with self.subTest(said):
                self.setUp()
                self.start(route="hunt")
                if made:
                    self.next(30, hunt=replace(HUNT, phase="check", said="", kills=0, tier=""), hunt_on=True)
                    self.next(90, status=f"没打成：{said}", hunt_on=False)
                self.say(said)
                got = self.finish()
                self.assertEqual(("done", said.removeprefix("没打成：")), (got.id, got.line))

    def test_hunting_refused_in_the_blink_of_an_eye(self):
        """任务开起来不到半秒就说完缘故退了，界面半秒看一次，只看到它排过队。不能说成「你点了停止」。"""
        for said in ("现在开着的是另一个游戏号，还剩什么要照它重新算，没有开始。请再点一次。",
                     "游戏里有日文，先不反复打奇波。日服反复打奇波现在只认得简体中文的画面（打了汉化的）：换世界等级要看的那几处日文还没有核对过，怕按错。汉化没翻全、旁边玩家的名字是日文的，也会这样：走到没人的地方再点一次开始。跑图、捡蛋、捡宝箱不受影响。这一趟没有开始。"):
            for status in ("", f"没打成：{said}"):
                with self.subTest(said[:8], status=bool(status)):
                    self.setUp()
                    self.start(route="hunt")
                    self.next(5, prepare=said, **({"status": status} if status else {}))
                    self.say(said)
                    got = self.finish()
                    self.assertEqual(("done", "这次没打成", said), (got.id, got.say, got.line), "起飞以前就停了的，缘故整句给他看")
        self.setUp()
        said = "没打成：这台电脑上没有新芽山谷的地形，没有开始。"
        self.next(pending=True, route="hunt")
        self.say(said)
        got = self.finish()
        self.assertEqual(("done", said.removeprefix("没打成：")), (got.id, got.line))
        self.tracker.dismiss()
        self.next(40)
        self.next(pending=True, route="hunt")
        self.assertEqual("stopped", self.finish().id, "没人说过什么，才是有人点了取消")

    def test_hunting_the_game_was_lost(self):
        self.start(route="hunt")
        self.next(60, hunt=HUNT, hunt_on=True)
        self.next(5, hunt=replace(HUNT, phase="done", said="掉线以后没能回到游戏。"), hunt_on=False)
        got = self.finish("游戏掉线了，重开次数已用完")
        self.assertEqual(("help", "dropped"), (got.id, got.case))

    def test_settings_to_change_before_it_starts(self):
        """开跑前核对出来的。话里写着「蛋」「群落」，不能当成是没找到蛋、单子不对。"""
        for route in ("default", "eggs", "hunt"):
            with self.subTest(route=route):
                self.start(route=route)
                self.say(SETTINGS)
                got = self.finish()
                self.assertEqual(("help", "setting"), (got.id, got.case))
                self.assertIn("长按跳跃", got.line)

    def test_old_progress_while_waiting(self):
        self.whole()
        self.finish(DONE)
        self.assertEqual("boot", self.next(pending=True).id)             # 上一趟的进度还没清
        self.assertEqual("boot", self.next(60, pending=False, enabled=True).id)

    def test_fetching_eggs(self):
        """大地图上「去捡蛋」那种趟：说捡到第几个；结束时照任务的总结说；算不上跑完整张图，也不能接着上次跑。"""
        self.start(route="eggs", choice="弗利斯城邦")
        got = self.next(60, region="fls", progress="弗利斯城邦 第 3/21 个蛋")
        self.assertEqual(("run", "正在捡蛋：第 3/21 个", "正在捡蛋", "弗利斯城邦，一个一个飞过去捡，捡到的都在背包里。", 9),
                         (got.id, got.say, got.title, got.line, got.pct))
        self.assertEqual(("3/21", "第几个蛋"), (got.numbers[0].value, got.numbers[0].name))
        self.assertEqual("正在传送", self.next(3, portal=True).say)
        self.next(60, portal=False, progress="弗利斯城邦 第 21/21 个蛋")
        self.say("被首领挡住，坐骑食物或饱腹不足")                                         # 半路上说过的，后来自己过去了
        got = self.finish(EGGS)
        self.assertEqual(("done", "捡蛋结束", "弗利斯城邦，用时 18 分钟，捡到 19 个（天使的蛋 12、小火的蛋 7），2 个没捡成。", "开始跑图", None),
                         (got.id, got.say, got.line, got.main.text, got.second))
        self.assertEqual(EGGS.rstrip("。"), got.notify)
        run = self.index.last()
        self.assertEqual(("eggs", False, "done", ("fls",)), (run.route, run.whole, run.ended, run.regions))
        self.assertEqual(frozenset(), self.facts.done_today, "捡了一遍蛋，不算今天跑完过这张图")
        self.tracker.dismiss()
        self.assertEqual("ready", self.next(5, route="default").id, "不能说「接着上次跑」")

    def test_fetching_eggs_cut_short(self):
        """自己停的、出了事的：剩下的能接着捡，不会变成从头跑整张图。"""
        told = "没捡完（{}）：弗利斯城邦，用时 5 分钟，捡到 3 个（天使的蛋 3），18 个没捡成。"
        rest = "弗利斯城邦，用时 5 分钟，捡到 3 个（天使的蛋 3），18 个没捡成。"
        again = ("接着捡剩下的", "fetch_eggs", "弗利斯城邦")
        press = lambda button: (button.text, button.do, button.arg)
        self.start(route="eggs", choice="弗利斯城邦")
        self.next(60, region="fls", progress="弗利斯城邦 第 4/21 个蛋")
        self.next(stopped_at=self.raw.clock + .1)
        got = self.finish(told.format("中途停止了"))
        self.assertEqual(("stopped", "你点了停止。" + rest, again, "start_run"), (got.id, got.line, press(got.main), got.second.do))
        self.start(route="eggs")
        self.next(60, progress="弗利斯城邦 第 2/18 个蛋")
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        got = self.finish(told.format("坐骑饿了"))
        self.assertEqual(("help", "hungry", ("弄好了，接着捡", *again[1:]), rest), (got.id, got.case, press(got.main), got.small))
        self.start(route="eggs")
        self.next(60, progress="弗利斯城邦 第 2/18 个蛋")
        self.say("子会话已切换")
        got = self.finish(told.format("后台桌面断开了"))
        self.assertEqual(("desk", "reconnect", "弗利斯城邦"), (got.case, got.main.do, got.main.arg))

    def test_no_eggs_to_fetch(self):
        """还不知道哪个蛋巢有蛋：照任务说的写，不当成出了事。"""
        self.start(route="eggs", choice="弗利斯城邦")
        self.say("弗利斯城邦：还不知道哪个蛋巢有蛋。先跑一趟这张图，路过时会认出来")
        got = self.finish("跑完了，但有路段没到终点：地图，用时 0 分钟，0/0 段到了终点，这趟没发现特殊奇波。")
        self.assertEqual(("done", "这次没捡", "还不知道哪个蛋巢有蛋。先跑一趟这张图，路过时会认出来"), (got.id, got.say, got.line))
        self.assertIsNone(self.index.last())

    def test_a_line_of_my_own_is_not_the_whole_map(self):
        self.start(route="mine")
        self.next(60, progress="海边一圈 第 1 圈 · 点 3/20", overall="新芽山谷 第 1/1 段 · 点 3/20", plan=(20,), counts={1: 2})
        self.finish("跑完了：新芽山谷，用时 5 分钟，1/1 段到了终点，这趟没发现特殊奇波。")
        self.assertEqual(frozenset(), self.facts.done_today, "飞了一条自己的线，不能说「今天跑完过了」")

    def test_my_own_route(self):
        self.start(route="mine")
        got = self.next(60, progress="海边一圈 第 1 圈 · 点 3/20", overall="新芽山谷 第 1/1 段 · 点 3/20", plan=(20,), counts={1: 2})
        self.assertEqual(("run", "正在跑图", "跑的是你画的路线。"), (got.id, got.say, got.line))
        got = self.finish("跑完了：新芽山谷，用时 5 分钟，1/1 段到了终点，这趟没发现特殊奇波。")
        self.assertEqual(("done", "跑的是你画的路线，用了 1 分钟。没有漏掉的点。"), (got.id, got.line))
        self.assertEqual(("", None), (self.index.last().choice, self.index.last().seg))


class DailyTripTests(Film):
    """一趟里三样接着做：在跑图、宝箱、蛋三处各断一次，软件重开以后也认得出，照当时的账接着做剩下的。"""
    ON = "接着做剩下的", "do_daily", ALL_DAY
    TOLD = "跑完了：新芽山谷、弗利斯城邦，用时 71 分钟，8/8 段到了终点，这趟没发现特殊奇波{}。"
    BOTH_PLAN = (50, 60, 40, 30, 30, 30, 30, 30)

    def setUp(self):
        from src.kibo import chest_book
        self.enterContext(patch.object(chest_book, "READY", True))
        super().setUp()
        self.next(choice=BOTH, stock=(("xysg", tally(20)), ("fls", tally(29, reach=29))))

    def press(self, button):
        return button.text, button.do, button.arg

    def reopened(self):
        """软件关了又开：只剩每趟的索引和这几本账。"""
        self.tracker = Tracker(self.index)
        self.raw = replace(self.raw, status="", progress="", stopped_at=None)
        self.next()
        return self.next()

    def go(self, **more):
        self.start(daily=ALL_DAY, stopped_at=None, **more)

    def halt(self, told):
        self.next(stopped_at=self.raw.clock + .1)
        return self.finish(told)

    def both(self):
        self.fly(1, 0, plan=self.BOTH_PLAN)
        self.fly(3, 39, 600, plan=self.BOTH_PLAN)
        self.fly(1, 0, 60, region="fls", offset=3, plan=self.BOTH_PLAN)
        self.fly(5, 29, 600, region="fls", offset=3, plan=self.BOTH_PLAN)

    def test_cut_while_flying(self):
        self.go()
        self.fly(1, 0, plan=self.BOTH_PLAN)
        self.fly(2, 5, 600, region="fls", offset=3, plan=self.BOTH_PLAN)
        got = self.halt(HALTED)
        self.assertEqual(("stopped", self.ON), (got.id, self.press(got.main)))
        self.assertIn("还剩：跑弗利斯城邦（从第 2 段起）、捡宝箱（49 处没看）、捡蛋。", got.small)
        self.assertEqual(ALL_DAY, self.index.last().daily)
        self.assertEqual(self.ON, self.press(self.next(40).main), "那一屏过去了，也还接得上")
        got = self.next(1, choice="新芽山谷")
        self.assertEqual(self.ON, self.press(got.main), "首页选的是别的图，不碍事")
        got = self.reopened()
        self.assertEqual(self.ON, self.press(got.main))
        self.assertIn("从第 2 段起", got.small)

    def test_cut_while_opening_chests(self):
        self.go()
        self.both()
        self.next(5, region="fls", progress="弗利斯城邦 第 1/29 处宝箱")
        self.assertEqual(("正在捡宝箱：第 1/29 处", "跑图做完了，接着捡宝箱。"), (self.view.say, self.view.recent))
        self.assertIsNone(self.facts.left)
        self.assertEqual("正在捡宝箱：第 7/29 处", self.next(300, progress="弗利斯城邦 第 7/29 处宝箱", stock=(("xysg", tally(20)), ("fls", tally(22, 7, 5, reach=29)))).say)
        got = self.halt(self.TOLD.format("，顺便开了 5 个宝箱，捡宝箱半路停下了（中途停止了）"))
        self.assertEqual(("stopped", self.ON), (got.id, self.press(got.main)))
        self.assertIn("图已经跑完了，宝箱开了 5 个，还没看完。", got.line)
        self.assertIn("还剩：捡宝箱（42 处没看）。", got.small)
        self.assertEqual("done", self.index.last().ended, "图是跑完了的")
        self.assertEqual(frozenset({"xysg", "fls"}), self.facts.done_today)
        got = self.reopened()
        self.assertEqual(self.ON, self.press(got.main))
        self.assertIn("还剩：捡宝箱（42 处没看）。", got.small)

    def test_cut_while_picking_eggs(self):
        self.go()
        self.both()
        self.next(5, region="fls", progress="弗利斯城邦 第 29/29 处宝箱", stock=(("xysg", tally(20)), ("fls", tally(0, 29, 18, reach=29))))
        self.next(60, progress="弗利斯城邦 第 1/6 个蛋", nests=(("xysg", 8, 0), ("fls", 6, 0)))
        self.assertEqual(("正在捡蛋：第 1/6 个", "捡宝箱做完了，接着捡蛋。", (), (1, 6)), (self.view.say, self.view.recent, self.facts.chest, self.facts.egg))
        got = self.next(300, region="xysg", progress="新芽山谷 第 2/20 处宝箱", nests=(("xysg", 8, 0), ("fls", 0, 6)))
        self.assertEqual(("正在捡宝箱：第 2/20 处", "捡蛋做完了，接着捡宝箱。", ()), (got.say, got.recent, self.facts.egg))
        self.next(300, progress="新芽山谷 第 1/8 个蛋", stock=(("xysg", tally(0, 20, 8)), ("fls", tally(0, 29, 18, reach=29))))
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        got = self.finish(self.TOLD.format("，顺便开了 26 个宝箱，顺便捡到 6 个蛋，捡蛋半路停下了（坐骑饱腹不足）"))
        self.assertEqual(("help", "hungry", ("弄好了，接着做剩下的", "do_daily", ALL_DAY)), (got.id, got.case, self.press(got.main)))
        self.assertIn("还剩：捡蛋（8 处）。", got.small)
        self.assertEqual(self.ON, self.press(self.reopened().main))

    def test_all_done_offers_nothing(self):
        self.go()
        self.both()
        self.next(5, progress="弗利斯城邦 第 29/29 处宝箱", stock=(("xysg", tally(0, 20, 8)), ("fls", tally(0, 29, 18, reach=29))))
        got = self.finish(self.TOLD.format("，顺便开了 26 个宝箱"))
        self.assertEqual("done", got.id)
        self.assertTrue(got.line.endswith("顺便开了 26 个宝箱。"), got.line)
        self.next(1, nests=(("xysg", 2, 6),))
        self.assertNotIn("do_daily", [one.do for one in (self.view.main, self.view.second) if one], "有两个没捡成，这一趟也算做完了，不催他")
        self.assertEqual("开始跑图", self.reopened().main.text)

    EGGS_CUT = "没捡完（你按了停止）：新芽山谷，用时 9 分钟，捡到 1 个。"
    LAST_RUN = "接着上次跑（从第 3 段）", "resume_run", 3

    def halted_at_home(self):
        """首页开始的，跑新芽停在第 3 段。"""
        self.start(daily=(), choice="新芽山谷", stopped_at=None)
        self.fly(1, 0)
        self.fly(3, 5, 600)
        self.halt(HALTED)
        self.next(40)
        self.assertEqual(self.LAST_RUN, self.press(self.view.main))

    def picks(self, told, stop=True):
        """从「每天刷新」只去捡蛋。做完设置还回去。"""
        self.start(daily=(BOTH, "egg"), route="eggs", choice=BOTH, stopped_at=None, nests=(("xysg", 8, 0), ("fls", 6, 0)))
        self.next(60, progress="新芽山谷 第 2/8 个蛋", nests=(("xysg", 7, 1), ("fls", 6, 0)))
        self.halt(told) if stop else self.finish(told)
        return self.next(route="default", choice="新芽山谷")

    def test_picking_eggs_does_not_lose_the_halted_map(self):
        """首页跑图停在第 3 段，再从这一页只去捡蛋：停下、过一会、捡完、软件重开，都还接得上第 3 段。"""
        self.halted_at_home()
        got = self.picks(self.EGGS_CUT)
        self.assertEqual((("接着做剩下的", "do_daily", (BOTH, "egg")), self.LAST_RUN), (self.press(got.main), self.press(got.second)))
        for got in (self.next(40), self.reopened()):
            self.assertEqual(("resume", self.LAST_RUN, "从头跑"), (got.id, self.press(got.main), got.second.text), "标题说第几段，按下去就接那一段")
            self.assertIn("第 3 段", got.title)
        got = self.picks("捡蛋结束：新芽山谷，用时 9 分钟，捡到 13 个，1 个没捡成。", stop=False)
        self.assertEqual(("done", self.LAST_RUN), (got.id, self.press(got.main)))

    def test_the_halted_map_of_this_page_keeps_its_chests_and_eggs(self):
        """三样一起做、停在第 2 段，后来又单去捡蛋：接着的还是三样，不只剩跑图。"""
        self.go(choice="新芽山谷")
        self.fly(1, 0)
        self.fly(2, 5, 600)
        self.halt(HALTED)
        self.picks(self.EGGS_CUT)
        self.assertEqual(self.ON, self.press(self.next(40).main))
        self.assertEqual(self.ON, self.press(self.reopened().main))

    def test_the_last_egg_then_hungry(self):
        """只勾捡蛋，最后一个刚捡到坐骑就饿了：没有可接着的，不给「接着跑」。他根本没要跑图。"""
        self.start(daily=(BOTH, "egg"), route="eggs", choice=BOTH, stopped_at=None, nests=(("xysg", 1, 7),))
        self.next(60, progress="新芽山谷 第 1/1 个蛋", nests=(("xysg", 0, 8),))
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        got = self.finish("没捡完（坐骑饱腹不足）：新芽山谷，用时 2 分钟，捡到 1 个。")
        self.assertEqual(("help", ("知道了", "quit", None)), (got.id, self.press(got.main)))
        self.assertIn("勾着的都做完了。", got.small)

    def test_flown_again_and_halted(self):
        """今天都飞齐了，点「两张再跑一遍」，停在第二张要人帮忙，首页选的是新芽：从弗利斯停下的那一段接，不从头跑新芽。"""
        self.go()
        self.both()
        self.finish(self.TOLD.format(""))
        self.next(1, choice="新芽山谷")
        self.start(daily=(BOTH, "run"), again=(("fls", 1), ("xysg", 1)), choice=BOTH, stopped_at=None)
        plan = 30, 30, 30, 30, 30, 50, 60, 40
        at = lambda k, point: self.next(60, region="fls", progress=f"弗利斯城邦 第 {k}/5 段 · 点 {point}/30", overall=f"弗利斯城邦 第 {k}/8 段 · 点 {point}/30", plan=plan, counts={i: 30 for i in range(1, k)} | {k: point})
        at(1, 1)
        at(4, 5)
        self.assertEqual(("run", True), (self.view.id, all(one.done for _region, one, _total in self.facts.flights)), "今天早就跑完了，还是跑完了")
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        self.finish("没跑完（坐骑饱腹不足）：弗利斯城邦，用时 9 分钟，3/4 段到了终点，这趟没发现特殊奇波。")
        got = self.next(choice="新芽山谷")
        self.assertEqual(("help", ("弄好了，接着做剩下的", "look_again", (BOTH, "run", ("fls", 4), ("xysg", 1)))), (got.id, self.press(got.main)))
        self.assertIn("还剩：跑弗利斯城邦（从第 4 段起）、跑新芽山谷。", got.small)

    def test_looking_again_and_halted(self):
        """「再去看看」停下来：还有没看清的就再去看，都看清了说都做完了。"""
        unclear = lambda n: (("xysg", tally(0, 20, 8, n)), ("fls", tally(0, 29, 18, reach=29)))
        self.next(stock=unclear(2))
        self.start(daily=(BOTH, "chest"), again=(("xysg", 1),), route="chest", stopped_at=None)
        self.assertEqual("chest", self.facts.at, "还没到第一处，也是在捡宝箱")
        self.next(60, progress="新芽山谷 第 2/2 处宝箱", stock=unclear(1))
        got = self.halt("没捡完（你按了停止）：新芽山谷，用时 3 分钟，开了 0 个。")
        self.assertEqual(("接着做剩下的", "look_again", (BOTH, "chest")), self.press(got.main))
        self.assertIn("还剩：捡宝箱（1 处没看清）。", got.small)
        for odd, special, words in ((3, 2, "1 处没看清，2 处旁边有特殊奇波"), (2, 2, "2 处旁边有特殊奇波")):
            self.assertIn(f"还剩：捡宝箱（{words}）。", self.next(1, stock=(("xysg", tally(0, 20, 8, odd, special=special)), ("fls", tally(0, 29, 18, reach=29)))).small)
        self.assertNotIn("look_again", [one.do for one in (self.next(1, stock=unclear(0)).main, self.view.second) if one])

    def test_todays_flights_count_the_trip_in_the_air(self):
        """每趟的索引要等整趟结束才记：飞完的那张、正在飞到第几段，做的时候就得看得出来。「接着跑」照旧只看索引。"""
        said = lambda: tuple((region, one.done, one.seg) for region, one, _total in self.facts.flights)
        self.go()
        self.fly(1, 0, plan=self.BOTH_PLAN)
        self.assertEqual((("xysg", False, 1), ("fls", False, 1)), said())
        self.fly(3, 39, 600, plan=self.BOTH_PLAN)
        self.assertEqual((("xysg", False, 3), ("fls", False, 1)), said())
        self.fly(2, 3, 60, region="fls", offset=3, plan=self.BOTH_PLAN)
        self.assertEqual((("xysg", True, 1), ("fls", False, 2)), said())
        self.fly(5, 29, 600, region="fls", offset=3, plan=self.BOTH_PLAN)
        self.next(5, region="fls", progress="弗利斯城邦 第 1/29 处宝箱")
        self.assertEqual((("xysg", True, 1), ("fls", True, 1)), said())
        self.assertEqual("捡宝箱（49 处没看）", self.facts.rest)
        self.assertEqual(frozenset(), self.facts.done_today, "首页那几句照旧等它记下来")

    def test_a_skipped_last_leg_is_not_flown(self):
        """最后一段没飞到头就去捡蛋了（后台桌面断开、后面全跳过的那种）：那张图不算飞齐。"""
        self.go()
        self.fly(1, 0, plan=self.BOTH_PLAN)
        self.fly(5, 3, 600, region="fls", offset=3, plan=self.BOTH_PLAN)
        self.next(5, region="fls", progress="弗利斯城邦 第 1/29 处宝箱")
        self.assertEqual((("xysg", True, 1), ("fls", False, 5)), tuple((region, one.done, one.seg) for region, one, _total in self.facts.flights))

    def test_a_trip_from_before_four_is_not_todays(self):
        """3 点 50 开始的，过了 4 点还在飞：那几段已经换了一批，不算今天飞过。"""
        self.next(3600 * 13 + 60 * 18)
        self.go()
        self.fly(1, 0, plan=self.BOTH_PLAN)
        self.fly(3, 5, 1200, plan=self.BOTH_PLAN)
        self.assertEqual(4, self.raw.now.hour)
        self.assertEqual([(False, 1), (False, 1)], [(one.done, one.seg) for _region, one, _total in self.facts.flights])

    def test_kicked_out_while_fighting(self):
        """三样做到一半，后来去反复打奇波，号被退出来：接着的是打奇波，不是早上那一趟。"""
        self.go()
        self.fly(2, 5, 600, plan=self.BOTH_PLAN)
        self.halt(HALTED)
        run = replace(self.index.last(), id="z", route="hunt", whole=False, daily=(), ended="help", why="kicked", start=f"{self.raw.now:%Y-%m-%d %H:%M:%S}", end=f"{self.raw.now:%Y-%m-%d %H:%M:%S}")
        self.index.append(run)
        self.next(40)
        got = self.next(out=kicked.Out("kicked"))
        self.assertEqual("hunt_again", got.main.do)

    def test_only_chests(self):
        """只勾宝箱的那种趟：单独一种路线，不算跑过图，也不打断没跑完的那一趟。"""
        mine = BOTH, "chest"
        self.start(daily=mine, route="chest", stopped_at=None)
        self.next(60, progress="新芽山谷 第 3/20 处宝箱")
        self.next(60, stock=(("xysg", tally(17, 3, 1)), ("fls", tally(29, reach=29))))
        got = self.halt("没捡完（你按了停止）：新芽山谷，用时 9 分钟，开了 1 个，还有 17 处没看。")
        self.assertEqual("你点了停止。新芽山谷，用时 9 分钟，开了 1 个，还有 17 处没看。", got.line)
        self.assertEqual(("接着做剩下的", "do_daily", mine), self.press(got.main))
        run = self.index.last()
        self.assertEqual(("chest", mine, "stopped", False), (run.route, run.daily, run.ended, run.whole))
        self.assertEqual(("接着做剩下的", "do_daily", mine), self.press(self.reopened().main))
        self.start(daily=mine, route="chest", stopped_at=None)
        self.next(60, progress="新芽山谷 第 17/17 处宝箱")
        got = self.finish("捡宝箱结束：新芽山谷，用时 17 分钟，开了 7 个，10 处今天没有。")
        self.assertEqual(("done", "捡宝箱结束"), (got.id, got.title))

    def test_the_first_try_abroad_ends_like_any_other(self):
        """外服先试了一个就收工的：是做完了，不是要人帮忙。请他看看的那句，首页、单子、AI 都照原话说。"""
        ask = "繁中服先试的 1 个蛋、1 个箱子做完了，请看看做对了没有。软件都忙完以后，到「每天刷新」说一声。"
        for route, head in (("chest", "捡宝箱结束：新芽山谷，用时 9 分钟，开了 1 个，还有 17 处没看，顺便捡到 1 个蛋。"), ("eggs", "捡蛋结束：新芽山谷，用时 3 分钟，捡到 1 个（天使的蛋 1）。")):
            with self.subTest(route):
                self.start(daily=(BOTH, "chest", "egg"), route=route, stopped_at=None)
                self.next(60, progress="新芽山谷 第 3/20 处宝箱" if route == "chest" else "新芽山谷 第 1/3 个蛋")
                got = self.finish(head + ask)
                self.assertEqual("done", self.facts.ending)
                self.assertTrue(got.line.endswith(ask), got.line)

    def test_yesterdays_is_over(self):
        """过了凌晨 4 点，昨天没做完的不再接：跑过的那几段、宝箱都换了一批。"""
        self.go()
        self.fly(2, 5, 600, plan=self.BOTH_PLAN)
        self.halt(HALTED)
        self.assertEqual(self.ON, self.press(self.next(3600).main))
        self.next(3600 * 13)
        self.assertNotIn("do_daily", [one.do for one in (self.view.main, self.view.second) if one])

    def test_a_later_plain_run_takes_over(self):
        """后来在首页点了「开始跑图」、又停下：接的是那一趟，按钮和以前一字不差。"""
        self.go()
        self.fly(2, 5, 600, plan=self.BOTH_PLAN)
        self.halt(HALTED)
        self.next(40)
        self.start(daily=(), choice="新芽山谷", stopped_at=None)
        self.fly(3, 5, 600)
        got = self.halt(HALTED)
        self.assertEqual(("接着跑（从第 3 段）", "resume_run", 3), self.press(got.main))
        self.assertEqual("resume_run", self.reopened().main.do)

    def test_flown_in_two_goes_counts_as_done_today(self):
        """停在第 2 段、再从第 2 段接着跑完：今天这张图跑过了。以前只认从头一口气跑完的。"""
        self.start(choice="新芽山谷", stopped_at=None)
        self.fly(1, 0)
        self.fly(2, 5, 600)
        self.halt(HALTED)
        self.assertEqual((("xysg", (False, 2), 3), ("fls", (False, 1), 0)), tuple((region, (one.done, one.seg), total) for region, one, total in self.facts.flights))
        self.start(first=2, stopped_at=None)
        self.fly(2, 0, first=2)
        self.fly(3, 39, 900, first=2)
        self.say("整图全部跑完")
        self.finish(DONE)
        self.assertEqual(frozenset({"xysg"}), self.facts.done_today)


class FlyingTests(Film):
    def test_both_maps(self):
        plan = (50, 60, 40, 10, 20, 30, 20, 20)
        self.start(choice=BOTH)
        got = self.fly(1, 25, plan=plan)
        self.assertEqual((16, "fls", 3), (got.pct, self.facts.next, self.facts.total))                     # 25/150，不是 25/250
        self.assertAlmostEqual(20 * (1 - 25 / 150) + 30, self.facts.left, delta=1)
        self.assertIn("跑完接着去弗利斯城邦", got.line)
        self.fly(3, 39, 1500, plan=plan)
        got = self.fly(1, 5, 60, region="fls", offset=3, plan=plan)
        self.assertEqual((("xysg", "fls"), 1, 5, 5, None), (self.facts.maps, self.facts.seg, self.facts.total, got.pct, self.facts.next))
        self.fly(5, 19, 1800, region="fls", offset=3, plan=plan)
        self.say("整图全部跑完")
        got = self.finish(DONE.replace("3/3", "8/8"))
        self.assertIn("新芽山谷、弗利斯城邦，用了", got.line)
        run = self.index.last()
        self.assertEqual((BOTH, ("xysg", "fls"), 5, 5, "done"), (run.choice, run.regions, run.seg, run.total, run.ended))
        self.assertEqual({"xysg": 26.0, "fls": 30.0}, {name: round(value) for name, value in run.minutes.items()})

    def test_read_right_at_a_new_part(self):
        """第几段记在两个地方，不是同时改的。正好读在中间，不能闪回 0%。"""
        plan = (50, 60, 40, 10, 20, 30, 20, 20)
        self.start(choice=BOTH)
        before = self.fly(1, 49, plan=plan).pct
        self.assertEqual(before, self.next(overall="新芽山谷 第 2/8 段 · 点 1/60", counts={1: 50, 2: 0}).pct)
        self.assertEqual((33, 2), (self.fly(2, 0, plan=plan).pct, self.facts.seg))

    def test_stopped_just_before_the_very_end(self):
        """没飞完，也看不出补漏要多久，第二张的时间不拿去估下一趟。第一张是飞完了的。"""
        plan = (50, 60, 40, 10, 20, 30, 20, 20)
        self.start(choice=BOTH)
        self.fly(1, 0, plan=plan)
        self.fly(3, 39, 1500, plan=plan)
        self.fly(1, 0, 60, region="fls", offset=3, plan=plan)
        self.fly(5, 19, 1800, region="fls", offset=3, plan=plan)
        self.next(stopped_at=self.raw.clock + .1)
        self.finish(HALTED)
        self.assertEqual(("stopped", ["xysg"]), (self.index.last().ended, list(self.index.last().minutes)))

    def test_the_last_point_of_the_first_map_is_never_seen_either(self):
        """第一张的最后一个点，看到的时候已经在第二张了：那时候的数里它是齐的。"""
        plan = (50, 60, 3, 10, 20, 30, 20, 20)
        self.start(choice=BOTH)
        self.fly(1, 0, plan=plan)
        self.fly(3, 2, 1500, plan=plan)
        self.fly(1, 0, 60, region="fls", offset=3, plan=plan)
        self.next(stopped_at=self.raw.clock + .1)
        self.finish(HALTED.replace("1/2", "3/4"))
        self.assertEqual(("stopped", ["xysg"]), (self.index.last().ended, list(self.index.last().minutes)))

    def test_stopped_in_the_second_map(self):
        plan = (50, 60, 40, 10, 20, 30, 20, 20)
        self.start(choice=BOTH)
        self.fly(3, 39, plan=plan)
        self.fly(1, 5, region="fls", offset=3, plan=plan)
        self.next(stopped_at=self.raw.clock + .1)
        got = self.finish(HALTED)
        self.assertEqual(("resume_run", 1), (got.main.do, got.main.arg))         # 第二张的第 1 段也算有得接
        self.assertEqual("resume", self.next(40).id)

    def test_carrying_on_counts_what_was_flown_before(self):
        self.start(first=3)
        got = self.fly(3, 4, first=3)
        self.assertEqual(76, got.pct)                                    # (110 + 4) / 150
        self.assertAlmostEqual(20 * (1 - 114 / 150), self.facts.left, delta=1)
        self.say("整图全部跑完")
        self.fly(3, 39, 300, first=3)
        self.finish(DONE)
        self.assertEqual((3, {}), (self.index.last().first, self.index.last().minutes))

    def test_filling_the_gaps(self):
        self.start(fill=20.)
        self.fly(1, 0)
        self.fly(3, 39, 1740)
        self.next(progress="回头看 扫描目标 kiboHabitat.1", overall="新芽山谷 第 3/3 段 · 点 1/1", plan=(50, 60, 1), counts={1: 50, 2: 60, 3: 0})
        got = self.next(3)
        self.assertEqual(("self", 99, "新芽山谷 99%，正在回头补漏看的地方", 5), (got.id, got.pct, got.say, self.facts.left))
        self.next(210)
        self.assertEqual(1, self.facts.left)
        self.next(390)
        self.assertEqual(0, self.facts.left, "比先估的久，就写快好了")
        self.next(stopped_at=self.raw.clock + .1)
        self.assertEqual("stopped", self.finish(HALTED.replace("1/2", "3/3")).id)
        run = self.index.last()                                          # 路线飞完了，没什么可接着跑的
        self.assertEqual(("done", 29.0), (run.ended, run.minutes["xysg"]))
        self.assertGreater(run.tail, 10)
        self.assertEqual("ready", self.next(40).id)

    def test_eggs_after_the_whole_map(self):
        """跑完顺便捡蛋：说捡到第几个，不再一直写着「99%，大约还要 16 分钟」。这时候按停止，整张图照样算今天跑完过，没有「接着跑」；
        捡蛋花的时间不算进补漏，不然下次开跑前说的「大约几分钟」会多出一大截。"""
        fill = dict(progress="回头看 扫描目标 kiboHabitat.1", overall="新芽山谷 第 3/3 段 · 点 1/1", plan=(50, 60, 1), counts={1: 50, 2: 60, 3: 0})
        for filled, tail in ((False, 0.), (True, 10.)):
            with self.subTest(filled=filled):
                self.start(fill=20., route="default", stopped_at=None)
                self.fly(1, 0)
                self.fly(3, 39, 1740)
                if filled:
                    self.next(**fill)
                    self.next(600)
                got = self.next(5, progress="新芽山谷 第 1/19 个蛋")
                self.assertEqual(("run", "正在捡蛋：第 1/19 个", "正在捡蛋", "新芽山谷，一个一个飞过去捡，捡到的都在背包里。", 0, "1/19"),
                                 (got.id, got.say, got.title, got.line, got.pct, got.numbers[0].value))
                self.assertIsNone(self.facts.left)
                self.assertEqual("正在传送", self.next(3, portal=True).say)
                self.assertEqual("正在捡蛋：第 8/19 个", self.next(600, portal=False, progress="新芽山谷 第 8/19 个蛋").say)
                self.next(stopped_at=self.raw.clock + .1)
                got = self.finish("跑完了：新芽山谷，用时 39 分钟，3/3 段到了终点，这趟没发现特殊奇波，顺便捡到 7 个蛋，捡蛋半路停下了（中途停止了）。")
                self.assertEqual("stopped", got.id)
                self.assertNotIn("resume_run", [button.do for button in (got.main, got.second) if button is not None])
                run = self.index.last()
                self.assertEqual(("done", True, "default"), (run.ended, run.whole, run.route or "default"))
                self.assertAlmostEqual(29., run.minutes["xysg"], delta=.2)
                self.assertAlmostEqual(tail, run.tail, delta=.2)
                self.assertEqual(frozenset({"xysg"}), self.facts.done_today)
                self.next(40)

    def test_trouble_while_picking_after_the_whole_map(self):
        """整张图跑完了，顺便捡蛋时坐骑饿了、又发现一只停下来了：接着捡剩下的，不把整张图再跑一遍。今天算跑完过。"""
        told = "跑完了：新芽山谷，用时 39 分钟，3/3 段到了终点，这趟没发现特殊奇波，顺便捡到 7 个蛋，捡蛋半路停下了（{}）。"
        press = lambda button: (button.text, button.do, button.arg)
        def picking(**more):
            self.start(fill=0., route="default", choice="新芽山谷", stopped_at=None, **more)
            self.fly(1, 0)
            self.fly(3, 39, 1740)
            self.next(600, progress="新芽山谷 第 8/19 个蛋")
        picking()
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        got = self.finish(told.format("坐骑饱腹不足"))
        self.assertEqual(("help", "hungry", ("弄好了，接着捡", "fetch_eggs", "新芽山谷")), (got.id, got.case, press(got.main)))
        self.assertEqual("图已经跑完了，蛋捡到 7 个，还没捡完。这趟没遇到特殊奇波。", got.small)
        self.assertEqual(("done", frozenset({"xysg"})), (self.index.last().ended, self.facts.done_today))
        self.tracker.dismiss()
        self.assertEqual("ready", self.next(5).id, "明明跑完了，不能说「上次停在第 3 段」")
        picking()
        self.say("子会话已切换")
        got = self.finish(told.format("后台桌面断开了"))
        self.assertEqual(("desk", "reconnect", "新芽山谷"), (got.case, got.main.do, got.main.arg))
        picking(on_found="stop")
        self.next(1, finds=(replace(STAR, at=self.raw.now),))
        got = self.finish(told.format("发现特殊奇波，已停止"))
        self.assertEqual(("found_stop", ("接着捡剩下的", "fetch_eggs", "新芽山谷")), (got.id, press(got.second)))
        picking(on_found="go")
        self.assertEqual(36, self.next(5, paused=True).pct, "暂停了还是捡到第几个，不跳回 99%")
        self.next(5, paused=False)
        self.next(stopped_at=self.raw.clock + .1)
        got = self.finish(told.format("中途停止了"))
        self.assertEqual(("stopped", ("接着捡剩下的", "fetch_eggs", "新芽山谷"), "start_run"), (got.id, press(got.main), got.second.do))
        self.assertEqual("你点了停止。图已经跑完了，蛋捡到 7 个，还没捡完。这趟没有新的。", got.line)
        picking(on_found="go")
        got = self.finish("跑完了：新芽山谷，用时 45 分钟，3/3 段到了终点，这趟没发现特殊奇波，顺便捡到 19 个蛋。")
        self.assertEqual(("done", True), (got.id, got.line.endswith("没有漏掉的点。顺便捡到 19 个蛋。弗利斯城邦今天还没跑。")), got.line)

    def test_skipped_to_the_end_then_eggs_is_not_done(self):
        """后台桌面断开过，后面的段一起跳过，照样走到捡蛋：图没跑完，不能记成跑完了，弄好以后还是接着跑图。"""
        self.start(fill=0., route="default", choice="新芽山谷")
        self.fly(1, 0)
        self.fly(3, 2, 600)
        self.next(60, progress="新芽山谷 第 2/19 个蛋")
        self.say("子会话已切换")
        got = self.finish("跑完了，但有路段没到终点：新芽山谷，用时 12 分钟，1/3 段到了终点，这趟没发现特殊奇波。")
        self.assertEqual(("help", "desk", 3), (got.id, got.case, got.main.arg))
        self.assertEqual((("help", "desk"), frozenset()), ((self.index.last().ended, self.index.last().why), self.facts.done_today))

    def test_last_part_never_took_off_then_eggs(self):
        """最后一段一个点都没飞就跳过了（开头传送连着不成、画面断了一下），照样走到补漏和捡蛋：不能说「图已经跑完了」，还得从前一段接着跑。"""
        told = "跑完了，但有路段没到终点：新芽山谷，用时 12 分钟，2/3 段到了终点，这趟没发现特殊奇波。"
        fill = dict(progress="回头看 扫描目标 kiboHabitat.1", overall="新芽山谷 第 2/3 段 · 点 60/60")
        for name, more, stop in (("捡蛋时饿了", dict(progress="新芽山谷 第 2/19 个蛋"), False), ("捡蛋时点停止", dict(progress="新芽山谷 第 2/19 个蛋"), True),
                                 ("补漏时点停止", fill, True)):
            with self.subTest(name):
                self.start(fill=0., route="default", choice="新芽山谷", stopped_at=None)
                self.fly(1, 49)
                self.fly(2, 59, 600)
                self.next(60, **more)
                if stop:
                    self.next(stopped_at=self.raw.clock + .1)
                else:
                    self.say("坐骑食物或饱腹不足，已暂停跑图")
                got = self.finish(told)
                self.assertEqual(("stopped" if stop else "help", "resume_run", 2), (got.id, got.main.do, got.main.arg))
                self.assertEqual((2, frozenset()), (self.index.last().seg, self.facts.done_today))
                self.next(40)

    def test_a_trip_for_eggs_does_not_lose_the_place(self):
        """跑到第 2 段停了，去捡了一趟蛋，回来还能接着上次跑。捡完那一屏的按钮就是它。"""
        self.start(route="default", choice="新芽山谷", stopped_at=None)
        self.fly(1, 49)
        self.fly(2, 20)
        self.next(stopped_at=self.raw.clock + .1)
        self.finish(HALTED)
        self.next(40)
        again = ("接着上次跑（从第 2 段）", "resume_run", 2)
        press = lambda button: (button.text, button.do, button.arg)
        self.assertEqual(again, press(self.view.main))
        self.start(route="eggs", stopped_at=None)
        self.next(60, progress="新芽山谷 第 4/4 个蛋")
        got = self.finish(EGGS.replace("弗利斯城邦", "新芽山谷"))
        got = self.next(1, route="default")
        self.assertEqual(("done", again), (got.id, press(got.main)))
        self.tracker.dismiss()
        self.assertEqual(("resume", again), (self.next(1).id, press(self.view.main)))
        self.assertEqual("eggs", self.facts.last.route, "「上一趟」写的还是捡蛋那趟")
        self.start(route="eggs", stopped_at=None)
        self.next(60, progress="新芽山谷 第 2/4 个蛋")
        self.next(stopped_at=self.raw.clock + .1)
        self.finish("没捡完（中途停止了）：新芽山谷，用时 1 分钟，捡到 1 个（天使的蛋 1）。")
        got = self.next(1, route="default")
        self.assertEqual(("stopped", "fetch_eggs", again), (got.id, got.main.do, press(got.second)), "捡到一半停下，旁边那个按钮也是接着上次跑，不是从头来")

    def test_says_the_reason_it_was_given(self):
        """说不准是哪一种，可总结里写了缘故：照着写，不能说「说不准为什么」。只写了「出错停下了」的，等于没说。"""
        task = "".join((Path(__file__).resolve().parents[1] / "src" / name).read_text("utf-8") for name in ("tasks/KiboRouteTask.py", "kibo/run_summary.py"))
        for route, head in (("eggs", "没捡完（{}）：新芽山谷，用时 5 分钟，捡到 3 个（天使的蛋 3），18 个没捡成。"),
                            ("default", "没跑完（{}）：新芽山谷，用时 9 分钟，1/2 段到了终点，这趟没发现特殊奇波。")):
            for why, line in (("发现付费相关画面", "软件停下了，缘故是：发现付费相关画面。"), ("无法确认当前界面", "软件停下了，缘故是：无法确认当前界面。"),
                              ("风险确认已取消", "软件停下了，缘故是：你把封号风险那个勾去掉了。"),
                              ("已按发现特殊奇波后的设置停下", "软件停下了，缘故是：你设了发现以后停下来。"), ("出错停下了", "软件停下了，但说不准为什么。")):
                with self.subTest(route=route, why=why):
                    self.assertIn(why, task, "要拿任务真会写的话来试，编的查不出行话")
                    self.start(route=route, stopped_at=None)
                    self.fly(1, 20) if route == "default" else self.next(60, progress="新芽山谷 第 4/21 个蛋")
                    got = self.finish(head.format(why))
                    self.assertEqual(("help", "other", line), (got.id, got.case, got.line))

    def test_trouble_while_filling_the_gaps(self):
        """路线飞完了，回头补漏时坐骑饿了：从最后一段接着，那几分钟以后再补；不能把整张图从头跑。自己停的照旧当跑完了。"""
        self.start(fill=20., route="default")
        self.fly(1, 0)
        self.fly(3, 39, 1740)
        self.next(60, progress="回头看 扫描目标 kiboHabitat.1", overall="新芽山谷 第 3/3 段 · 点 1/1", plan=(50, 60, 1), counts={1: 50, 2: 60, 3: 0})
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        got = self.finish(HALTED.replace("1/2", "3/3"))
        self.assertEqual(("help", "resume_run", 3), (got.id, got.main.do, got.main.arg))

    def test_eggs_on_the_other_map(self):
        """两张图都跑完了，回第一张图捡蛋：写的是蛋在的那张图。"""
        self.start(plan=(50, 60, 40), fill=0.)
        both = dict(plan=(50, 60, 40, 30, 30, 30, 30, 30))
        self.fly(3, 39, 600, **both)
        self.fly(5, 29, 600, region="fls", offset=3, **both)
        got = self.next(5, region="xysg", progress="新芽山谷 第 2/4 个蛋")
        self.assertEqual(("正在捡蛋：第 2/4 个", "新芽山谷，一个一个飞过去捡，捡到的都在背包里。"), (got.say, got.line))
        self.finish("跑完了：新芽山谷、弗利斯城邦，用时 39 分钟，8/8 段到了终点，这趟没发现特殊奇波，顺便捡到 4 个蛋。")
        self.assertEqual(("xysg", "fls"), self.index.last().regions)

    def test_time_left_does_not_jump_about(self):
        self.start()
        self.fly(1, 0)
        shown = [self.facts.left]
        for point in range(1, 50):
            self.fly(1, point, 11)
            shown.append(self.facts.left)
        changes = [(a, b) for a, b in zip(shown, shown[1:]) if a != b]
        self.assertLess(len(changes), 5)
        self.assertTrue(all(abs(a - b) >= 3 for a, b in changes), changes)

    def test_what_it_is_dealing_with(self):
        self.start()
        self.fly(1, 5)
        self.assertEqual("dodge", self.next(events=1, event="stuck", stuck=1).id and self.facts.doing)
        self.assertEqual((1, f"{self.raw.now:%H:%M}"), (self.facts.blocked, self.facts.recent[0]))
        self.next(9)
        self.assertEqual("", self.facts.doing)
        self.next(3, portal=True)
        self.assertEqual("portal", self.facts.doing)
        self.next(.5, portal=False)
        self.assertEqual("portal", self.facts.doing)                     # 一句话至少留两秒
        self.next(2)
        self.assertEqual("", self.facts.doing)

    def test_lost_only_counts_after_five_seconds(self):
        self.start()
        self.fly(1, 5)
        self.next(4, here=None)
        self.next(.5)
        self.assertEqual("run", self.view.id)
        self.next(5)
        self.assertEqual("正在认你在哪。不用你动手。", self.view.line)
        self.assertIn("让游戏左上角的小地图露出来", self.next(25).line)          # 满 30 秒还认不出才说小地图
        self.next(3, here=(1, 1))
        self.assertEqual("run", self.view.id)

    def test_game_dropped_and_came_back(self):
        self.start()
        self.fly(1, 5)
        self.say("游戏掉线了，自动重开游戏，之后从新芽山谷第 1/3 段重新开始（第 1 次）")
        self.next(status="游戏掉线了，正在重开游戏")
        self.assertEqual("新芽山谷 3%，游戏掉线正在重开（第 1 次，最多 2 次）", self.view.say)
        self.assertEqual("reopen", self.view.alerts[0].kind)
        self.next(90, status="游戏已重开，从新芽山谷第 1/3 段接着跑")
        self.assertEqual("run", self.view.id)
        self.next(10, stopped_at=self.raw.clock + 9)
        self.finish(HALTED)
        self.assertEqual(1, self.index.last().reopened)

    def test_waiting_for_the_helper_to_come_back(self):
        """后台桌面的助手断了，跑图停在原地等它接上。不说的话，人会以为卡死了去按停止。"""
        self.start()
        self.fly(1, 5)
        self.next(status="后台桌面的助手断了，停在原地等它接上")
        self.assertEqual(("新芽山谷 3%，后台桌面断了一下，正在等它接上", "rejoin"), (self.view.say, self.view.alerts[0].kind))
        self.next(40, here=None)                                         # 断着的时候也看不到人在哪，说的还是等它接上
        self.assertEqual("后台桌面断了一下，正在等它接上。不用你动手。", self.view.line)
        self.next(3, status="助手接上了，接着跑", here=(1, 1))             # 「自己接上了」那一句只写进日志，不弹通知，这边听得到的就是这个状态
        self.assertEqual(("run", ()), (self.view.id, self.view.alerts))
        self.assertIn("后台桌面断了一下，自己接上了", self.view.recent)

    def test_helper_that_never_came_back(self):
        from src.kibo import helpers_alive
        self.start()
        self.fly(1, 5)
        self.next(status="后台桌面的助手断了，停在原地等它接上")
        self.next(180)
        for words in (helpers_alive.FAILED, helpers_alive.REFUSED_BY_USER, helpers_alive.TOO_LONG, helpers_alive.DESK_GONE):
            with self.subTest(words=words):
                self.assertEqual("desk", classify(words))
        self.finish(helpers_alive.FAILED + "。停在新芽山谷第 1 段，接上以后从这一段接着跑就行")
        self.assertEqual(("help", "desk", "reconnect"), (self.view.id, self.view.case, self.view.main.do))

    def test_four_in_the_morning(self):
        self.start()
        self.fly(1, 5)
        self.next(flight="4 点刷新已暂停，请依次关闭月卡和奖励提示，返回大世界")
        self.assertEqual(("help", "card", "stop_all"), (self.view.id, self.view.case, self.view.main.do))
        self.next(30, flight="")
        self.assertEqual("run", self.view.id)

    def test_switched_away_from_the_game(self):
        self.start()
        self.fly(1, 5)
        self.next(log="游戏不在前台：已松开前进键，切回游戏后自动继续")
        self.assertEqual("run", self.view.id)                            # 看一眼就回来的不吵
        self.assertEqual(("help", "covered"), (self.next(3).id, self.view.case))
        self.assertEqual("run", self.next(log="视觉测高 20，估算 22 米").id)

    def test_away_from_my_own_desktop_while_asked(self):
        """正问着他：切走多久都不弹「软件停着等你」，那句问话已经弹过了。答完还没切回去的，从答完那一刻才数起。"""
        self.start(route="hunt", back=False)
        self.next(60, hunt=HUNT, hunt_on=True)
        gone = dict(log="游戏不在前台：已松开前进键，切回游戏后自动继续", front=False)
        self.tracker.turned = False
        self.assertEqual(("asked", True), (self.next(1, hunt=replace(HUNT, phase="ask", ask=SWEEP), **gone).id, self.tracker.turned))
        self.tracker.turned = False
        for _ in range(4):
            self.assertEqual(("asked", False), (self.next(60).id, self.tracker.turned))
        self.assertEqual("run", self.next(1, hunt=replace(HUNT, phase="fight")).id)
        self.assertEqual(("away", False), (self.next(3).id, self.tracker.turned))
        self.assertEqual(("away", True), (self.next(60).id, self.tracker.turned))
        self.assertIn("停着等你", self.view.notify)

    def test_minimised_says_stop_from_the_first_moment(self):
        """最小化切出来，马上就去点停止：任务还没来得及写缘故，那个位置也得是停止。他自己按了暂停再最小化的，窗口回来也不会自己接着跑，还是「接着跑」。"""
        told = standing.HEAD + standing.WHY["window"]
        for flown in ("default", "hunt"):
            with self.subTest(flown):
                self.setUp()
                self.start(back=False, route=flown)
                self.fly(1, 5) if flown == "default" else self.next(60, hunt=HUNT, hunt_on=True)
                stop = self.view.main
                for flight in ("", told):
                    self.assertEqual(("pause", stop, standing.WHY["window"]), (self.next(1, paused=True, whose="frame", front=False, flight=flight).id, self.view.main, self.view.line))
                for flight in (told, ""):
                    self.assertEqual("resume_run", self.next(1, whose="him", flight=flight).main.do)
                    self.assertNotIn("自己接着跑", self.view.line)
        self.next(1, whose="frame", flight="", stopped_at=self.raw.clock + .5, hunt=replace(HUNT, phase="clean", closing=True))
        self.assertEqual(("away", "go_game"), (self.view.id, self.view.main.do))

    def test_away_while_closing_up_and_after_three_minutes(self):
        """收尾要在游戏里调等级：点了停止、还没切回去的，写还差一步。满 3 分钟停下的，照流程的总结说，不说成被别的窗口挡住、卡住了。"""
        self.start(route="hunt", back=False)
        self.next(60, hunt=HUNT, hunt_on=True)
        gone = dict(log="游戏不在前台：已松开前进键，切回游戏后自动继续", front=False)
        self.next(1, stopped_at=self.raw.clock + .5, hunt=replace(HUNT, phase="clean", closing=True), **gone)
        self.assertEqual(("away", "马上放手"), (self.next(3).id, self.view.extra.text))
        self.setUp()
        self.start(route="hunt", back=False)
        self.next(60, hunt=HUNT, hunt_on=True)
        self.next(1, **gone)
        self.assertEqual("away", self.next(4).id)
        told = "你切出去满 3 分钟了。这次刷了 35 分钟，打了 41 只。世界等级没调回「灵之星流」。"
        self.next(176, hunt=replace(HUNT, phase="done", said=told), hunt_on=False)
        self.say("你切出去满 3 分钟了，一直没有进展，已自动松开按键并停止。回到游戏，再点一次「开始打」。")
        got = self.finish()
        self.assertEqual(("done", told, "停下来了，世界等级没调回「灵之星流」"), (got.id, got.line, got.title))

    def test_reopening_that_failed_is_not_still_going_on(self):
        self.start()
        self.fly(1, 5)
        self.next(status="游戏掉线了，正在重开游戏")
        self.assertEqual("reopen", self.facts.doing)
        self.say("自动重开游戏没成功：超时。请手动把游戏开到大世界后再开始")
        self.next(3)                                                     # 状态文字没人改，还写着「正在重开」
        self.assertEqual("", self.facts.doing)
        self.next(3, status="游戏窗口不见了，可能崩溃或被关掉，正在重开游戏")
        self.assertEqual("reopen", self.facts.doing)

    def test_height_says_where_it_comes_from(self):
        self.start()
        self.fly(1, 5, flight="离地约 28 米（按三维地形）")
        self.assertEqual((28, "terrain"), (self.facts.height, self.facts.height_from))
        self.next(flight="离地约 41 米（估）")
        self.assertEqual((41, "guess"), (self.facts.height, self.facts.height_from))
        self.next(flight="")
        self.assertEqual((None, ""), (self.facts.height, self.facts.height_from))
        self.next(flight="没骑坐骑，不量离地多高")
        self.assertEqual((None, "foot"), (self.facts.height, self.facts.height_from))
        self.next(flight="离地约 28 米（按三维地形）", ride=True, high="off", high_map="fls")
        self.assertTrue(self.facts.ride)
        self.assertEqual(("off", "fls"), (self.facts.high, self.facts.high_map))

    def test_heights_go_into_the_index(self):
        self.start()
        for metres in range(10, 30):
            self.fly(1, metres, 6, flight=f"离地约 {metres} 米（按三维地形）")
        for _ in range(20):
            self.next(6, flight="离地约 90 米（估）")                    # 估的可能差很多，不记
        self.next(stopped_at=self.raw.clock + .1)
        self.finish(HALTED)
        self.assertEqual((15, 20), self.index.last().height)

    def test_paused(self):
        self.start()
        self.fly(1, 5)
        self.assertEqual("pause", self.next(paused=True).id)
        self.assertEqual("5 秒后开始，先别碰鼠标键盘", self.next(paused=True, count=5).say)      # 用自己的桌面跑，接着跑之前也先数几秒
        self.assertEqual("pause", self.next(paused=True, count=0).id)
        self.assertEqual("run", self.next(paused=False).id)

    def test_task_that_never_reports_progress(self):
        """标定这类任务不报进度，不能一直写「正在打开游戏」。"""
        self.start()
        self.assertEqual("boot", self.next(400).id)
        self.assertEqual(("run", "正在跑图"), (self.next(100).id, self.view.say))


class PadTests(Film):
    """后台在跑的时候，手柄也会推着那边的角色走。只提醒，不停、不弹通知。"""

    def titles(self):
        return {"接着手柄，它可能会同时控制后台的游戏": "on", "看到你动了手柄，后台的角色可能也跟着动了": "move"}

    def pad(self):
        got = [one for one in self.view.alerts if one.kind == "pad"]
        for one in got:
            self.assertEqual([("知道了", "ok_pad")], [(button.text, button.do) for button in one.buttons])
            self.assertIn("断开手柄", one.line)
        self.assertLessEqual(len(got), 1)
        return self.titles()[got[0].title] if got else ""

    def look(self, pad, seconds=2, **more):
        self.next(seconds, pad=pad, **more)
        return self.pad()

    def test_said_before_the_start(self):
        self.assertEqual("", self.look(""))
        for pad in ("on", "blind", "move"):
            self.assertEqual("on", self.look(pad), "还没跑，说的是接着手柄")
        self.assertEqual("on", self.look("on", count=3), "正数着秒，也还没开始")
        self.assertEqual("", self.look("", count=0), "断开就没了")
        self.assertEqual("on", self.look("on"))
        self.tracker.ok_pad()
        self.assertEqual("", self.look("on"))
        self.assertEqual("", self.look("on", 3600), "点过了，一直插着的不再念叨")
        self.look("")
        self.assertEqual("on", self.look("on"), "断开又接上，是新的一回")

    def test_nobody_is_told_when_it_does_not_run_in_the_back(self):
        self.assertEqual("", self.look("move", back=False))
        self.assertEqual("", self.look("on", back=True, watch=Watching(True, NOW)), "他自己在玩，手柄就是拿来玩的")
        fresh = Tracker(RunIndex(self.enterContext(TemporaryDirectory())))
        self.assertEqual([], [one for one in view(fresh.update(replace(self.raw, pad="on", watch=Watching()))).alerts if one.kind == "pad"], "还没选在哪里跑")
        self.look("move", watch=Watching(), back=False)
        self.start()
        self.assertEqual("", self.look("move"), "用自己的桌面跑")

    def test_only_a_moving_one_during_a_run(self):
        self.look("on")
        self.start()
        self.assertEqual("", self.pad(), "插着没碰，不碍事")
        self.fly(1, 5)
        self.assertEqual("move", self.look("move"))
        self.assertEqual("move", self.look("on", 60), "他在玩别的，回来才看得到：这一趟里一直留着")
        self.tracker.ok_pad()
        self.assertEqual("", self.look("on"))
        self.assertEqual("", self.look("move"), "这一趟不再说")
        self.look("")
        self.assertEqual("", self.look("move"), "断开又接上，也还是这一趟")
        self.finish(DONE)
        self.assertEqual("on", self.look("on"), "跑完了，说的又是接着手柄：刚才断开过")
        self.start()
        self.assertEqual("move", self.look("move"), "下一趟又动了，再说一次")
        self.assertEqual("", self.look(""), "断开就没了")

    def test_knowing_it_is_plugged_in_does_not_hide_that_it_moves(self):
        self.look("on")
        self.tracker.ok_pad()
        self.start()
        self.assertEqual("move", self.look("move"))

    def test_one_that_cannot_be_read_stays_until_he_says_so(self):
        """PS 手柄这类看不出动没动，只能说接着。"""
        self.look("blind")
        self.start()
        self.assertEqual("on", self.look("blind"))
        self.tracker.ok_pad()
        self.assertEqual("", self.look("blind"))
        self.finish(DONE)
        self.assertEqual("", self.look("blind"))

    def test_everything_that_moves_the_game_counts(self):
        """跑图、捡蛋、打奇波、停着等人、外面的 AI、交代的作业，一样都不漏。"""
        chore = ui_state.Chore(1, "看一遍家园")
        for name, begin in (("捡蛋", dict(route="eggs", enabled=True)), ("打奇波", dict(route="hunt", enabled=True, hunt=HUNT, hunt_on=True)),
                            ("暂停", dict(enabled=True, paused=True)), ("还在开游戏", dict(pending=True)), ("AI 在操作", dict(busy="x")),
                            ("别的程序在操作", dict(owner="x")), ("作业", dict(chore=chore)), ("软件自己交代的作业", dict(chore=replace(chore, key=2, quiet=True)))):
            with self.subTest(name):
                self.look("on", enabled=False, pending=False, paused=False, hunt=None, hunt_on=False, busy="", owner=None, chore=None)
                self.next(5)
                self.tracker.ok_pad()
                self.assertEqual("", self.look("on"))
                self.assertEqual("move", self.look("move", **begin))
        self.assertEqual("", self.look("on", chore=replace(chore, key=2, ok=True)), "作业做完了")

    def test_where_it_is_seen(self):
        """首页只先露两条。「要你帮忙」「等你选」那两种首页自己写着，不占地方，剩下最多一条排在它前面。"""
        star = dict(fresh=(STAR,), maybe=STAR, likely=1, left_low=(("fls", "启之星泉"),), owner="x")
        for f in (facts(pad="on", out=kicked.Out("kicked", "重复登录"), chore=ui_state.Chore(1, "x"), **star), running(pad="move", doing="reopen", **star),
                  running(pad="move", live="keys", **star), replace(hunting(ask=SWEEP), pad="move", **star), over("help:hungry", pad="on", **star)):
            order = [kind for kind in kinds(view(f)) if kind not in ("help", "ask")]
            self.assertIn("pad", order[:2])
            self.assertLess(order.index("pad"), order.index("found"))

    def test_nothing_pops_up_and_nothing_stops(self):
        with patch.object(ui_state.actions, "stop_all") as stop:
            state = ui_state.UiState(prefs=SimpleNamespace(data={}, put=lambda **_k: None), index=self.index, read=lambda: self.raw)
            told = []
            state.notice.connect(told.append)
            with self.assertLogs("ok.kibo.pads", "INFO") as said:
                for more in (dict(pad="on"), dict(pad="on"), dict(pad="move", enabled=True, running=True), dict(pad="move"), dict(pad="on")):
                    self.raw = replace(self.raw, clock=self.raw.clock + 2, **more)
                    state.tick()
            self.assertEqual(2, len(said.output), "日志里每换一种说法写一行")
            self.assertIn("动了手柄", said.output[1])
            state.ok_pad()
            self.assertNotIn("pad", kinds(state.view))
        self.assertEqual([], told)
        stop.assert_not_called()


class FindTests(Film):
    def test_new_one_is_announced_once(self):
        self.next(finds=(STAR,))
        self.assertEqual([STAR], self.tracker.news)
        self.tracker.news.clear()
        self.assertEqual("found", self.view.alerts[0].kind)
        self.start()
        self.fly(1, 5)
        self.assertEqual("star", self.view.dot)
        self.assertEqual("新芽山谷 3%，大约还要 19 分钟", self.view.say)    # 10 秒早过了
        two = replace(STAR, id="m2", at=self.raw.now)
        self.assertIn("又发现一只", self.next(finds=(STAR, two)).say)
        self.assertEqual((1, "m2"), (self.facts.found, self.facts.fresh[0].id))                             # 只数这趟的，新的在前
        self.next(seen_day="2026-12-22", seen=frozenset({"m1", "m2"}))
        self.assertEqual(("spin", ()), (self.view.dot, self.view.alerts))
        self.assertEqual([two], self.tracker.news)

    def test_one_that_was_caught_is_not_waiting_for_him(self):
        """软件已经抓到了、它跑了的，首页不再挂着「又发现一只，去看看」。只数照算。"""
        self.start()
        self.fly(1, 5, finds=(STAR,))
        self.assertEqual("found", self.view.alerts[0].kind)
        self.next(finds=(replace(STAR, over=True),))
        self.assertEqual(((), 1, "spin"), (self.view.alerts, self.facts.found, self.view.dot))
        self.next(finds=(STAR,))
        self.assertEqual("found", self.view.alerts[0].kind, "同一处又冒出来一只")

    def test_ones_from_before_are_not_news(self):
        """软件刚打开，今天早些时候的发现不能又弹一遍。"""
        tracker = Tracker(self.index)
        self.assertEqual((), tracker.update(replace(self.raw, finds=(STAR,))).fresh)
        self.assertEqual([], tracker.news)

    def test_not_acknowledged_yet_is_still_new_after_reopening(self):
        tracker = Tracker(self.index)
        got = tracker.update(replace(self.raw, finds=(STAR, replace(STAR, id="m2")), seen_day="2026-12-22", seen=frozenset({"m1"})))
        self.assertEqual((["m2"], []), ([one.id for one in got.fresh], tracker.news))

    def test_maybe_only_for_twenty_seconds(self):
        self.next(maybes=((STAR, 3.),))
        self.assertEqual("maybe", self.view.alerts[0].kind)
        self.next(maybes=((STAR, 21.),))
        self.assertEqual(((), 1), (self.view.alerts, self.facts.likely), "提醒条收了，今天还可能有几只照样记着")

    def test_a_run_that_broke_off_says_why(self):
        """结束那句现在写成「没跑完（缘故）」。缘故认得出来，就是那一种要帮忙；「发现 2 只」是这趟看到的，都是以前记过的就不算新的。"""
        self.start()
        self.fly(1, 49)
        self.fly(2, 10, finds=(STAR,), seen_day="2026-12-22", seen=frozenset({STAR.id}))
        self.tracker._ids = self.tracker.trip.known = frozenset({STAR.id})
        got = self.finish("没跑完（需要手动登录）：新芽山谷，用时 5 分钟，1/3 段到了终点，发现特殊奇波 2 只，有 12 个点没飞到。去「大地图」看位置。")
        self.assertEqual(("help", "popup"), (got.id, got.case))
        self.assertIn("没有新的", got.small)
        run = self.index.last()
        self.assertEqual(("help", "popup", 0, 12, 2), (run.ended, run.why, run.found, run.missed, run.seg))
        self.start()
        self.fly(1, 49)
        got = self.finish("没跑完（出错停下了）：新芽山谷，用时 5 分钟，0/3 段到了终点，这趟没发现特殊奇波。")
        self.assertEqual(("help", "other"), (got.id, got.case))

    def test_a_new_chore_puts_the_old_trouble_away(self):
        """上一趟出错停下以后，让它去看家园，它干得好好的，顶上却一直红着写「停下来了，要你帮个忙」（12-22 真机）。"""
        from src.ui.ui_state import Chore
        self.start()
        self.fly(1, 49)
        self.assertEqual("help", self.finish("没跑完（出错停下了）：新芽山谷，用时 5 分钟，0/3 段到了终点，这趟没发现特殊奇波。").id)
        chore = Chore(7, "看一遍家园")
        self.assertEqual(("chore", ()), (self.next(chore=chore).id, self.view.alerts))
        self.assertEqual("正在看一遍家园：点开第 3 座", self.next(chore=replace(chore, said="点开第 3 座")).say)
        chore = replace(chore, ok=True, text="家园看完了。")
        self.assertEqual("家园看完了", self.next(chore=chore).say)
        self.assertEqual("chored", self.next(900).id, "结果一直写着，等人看")
        self.tracker.dismiss()
        self.assertIn(self.next().id, ("ready", "resume"))
        self.assertEqual("chore", self.next(chore=Chore(8, "看世界等级")).id)
        self.assertEqual("正在连游戏", self.next(game=False).linked, "作业自己会把游戏开起来，不能写「没连上游戏」")
        self.next(chore=Chore(8, "看世界等级", ok=True, text="现在是世界等级 5。"), game=True)
        self.assertEqual("chore", self.next(chore=Chore(7, "看一遍家园")).id, "编号是内存地址，前面那件没了以后会被重用，不能当成翻过篇的那件")
        self.start()                                             # 又去跑图，作业那句就翻篇
        self.assertEqual("boot", self.view.id)
        self.fly(1, 49)
        self.next(stopped_at=self.raw.clock + .1)
        self.assertEqual("stopped", self.finish(HALTED).id)


    def test_getting_into_the_world_by_itself(self):
        """软件打开时会自己交代一件「回到大世界」。没人在等这个结果：做成了就翻篇，不能挡着「第一次用」和「接着上次跑」。"""
        from src.ui.ui_state import Chore
        chore = Chore(3, "回到大世界", "正在回到大世界", quiet=True)
        self.assertEqual(("chore", "正在回到大世界", "马上就开始。"), (self.next(chore=chore).id, self.view.say, self.view.line), "同一句不说两遍")
        self.assertEqual("正在回到大世界：正在打开启动器", self.next(chore=replace(chore, said="正在打开启动器")).say)
        self.assertEqual("ready", self.next(chore=replace(chore, ok=True, text="已经在大世界里了。")).id)
        failed = replace(chore, ok=False, text="游戏要更新。更新好了再点一次。")
        self.assertEqual(("chored", "游戏要更新。更新好了再点一次。"), (self.next(chore=failed).id, self.view.line), "没做成的要说为什么")


class CatchTests(Film):
    """路上去抓的那几只：这一趟的归这一趟。"""
    ONE, TWO = Catch("m1", "xysg", 0., 0., "caught", text="抓到了。"), Catch("m2", "xysg", 0., 0., "left", text="留给你。")

    def test_turning_aside_to_look_says_so(self):
        """半路拐过去看一只没看清的：人偏离了航线，得说一声在干什么。"""
        self.start()
        self.fly(1, 5)
        self.assertNotIn("没看清的特殊奇波", self.view.say)
        self.raw = replace(self.raw, clock=self.raw.clock + 5, glance=True)
        self.fly(1, 5)
        self.assertIn("正在飞去看没看清的特殊奇波", self.view.say)

    def test_left_over_from_the_last_run_is_not_this_ones(self):
        self.next(catches=(self.ONE,))
        self.start()
        self.assertEqual((), self.facts.catches, "上一趟的还没清掉")
        self.fly(1, 0, catches=())
        self.fly(1, 5, catches=(self.TWO,), catching="正在飞过去")
        self.assertEqual(((self.TWO,), "正在飞过去"), (self.facts.catches, self.facts.catching))
        self.say("整图全部跑完")
        self.raw = replace(self.raw, catching="")
        self.finish(DONE)
        self.assertEqual(("done", (self.TWO,)), (self.view.id, self.facts.catches))
        self.assertIn("留给你 1 只。", self.view.line)
        self.tracker.dismiss()
        self.assertEqual((), (self.next(), self.facts.catches)[1])

    def test_each_one_is_told_once(self):
        tracker = Tracker(self.index)
        tracker.update(replace(self.raw, catches=(self.ONE,)))
        self.assertEqual([], tracker.settled, "软件打开时早就有的不弹")
        for _ in range(2):
            tracker.update(replace(self.raw, catches=(self.ONE, self.TWO)))
        self.assertEqual([self.TWO], tracker.settled)
        tracker.update(self.raw)
        tracker.update(replace(self.raw, catches=(self.TWO,)))
        self.assertEqual([self.TWO, self.TWO], tracker.settled, "下一趟又去抓了一回，照样说")
        tracker.update(replace(self.raw, catches=(self.ONE,)))
        self.assertEqual([self.TWO, self.TWO, self.ONE], tracker.settled, "两眼之间换了一趟，只数一样多也是新的")

    def test_two_of_them_under_one_mark_are_both_told(self):
        """甲抓到了，旁边那只乙是点过名的，两只共用一条标记：两句都要弹，乙正是他要自己来抓的。"""
        spared, tracker = Catch("m1", "xysg", 0., 0., "spared", text="碰到闪光乙，你点过名不抓，留给你。"), Tracker(self.index)
        tracker.update(self.raw)
        tracker.update(replace(self.raw, catches=(self.ONE,)))
        tracker.update(replace(self.raw, catches=(self.ONE, spared)))
        self.assertEqual([self.ONE, spared], tracker.settled)


class GlueTests(unittest.TestCase):
    """定时器和信号那一层。"""

    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        self.index = RunIndex(self.enterContext(TemporaryDirectory()))
        self.index.ran_before = True
        self.raw, self.prefs = Raw(1000., NOW, risk=True, choice="新芽山谷", back=True, hotkey="F9"), ui_state._Memory()
        self.state = ui_state.UiState(prefs=self.prefs, index=self.index, read=lambda: self.raw)
        self.views, self.told = [], []
        self.state.changed.connect(self.views.append)
        self.state.notice.connect(self.told.append)

    def next(self, seconds=.5, **more):
        self.raw = replace(self.raw, clock=self.raw.clock + seconds, now=self.raw.now + timedelta(seconds=seconds), **more)
        self.state.tick()

    def test_only_speaks_when_something_changed(self):
        self.next()
        self.next()
        self.assertEqual(["ready"], [one.id for one in self.views])
        self.next(game=True)
        self.assertEqual(2, len(self.views))
        self.assertEqual(self.state.view, self.views[-1])

    def test_stopped_in_the_card_screen_says_how_to_get_out(self):
        """瞄准时按了停止，人还留在星结界面里：按什么出来，跟着这一只的话一起弹。那时候任务已经停了，别处都看不到。"""
        from types import SimpleNamespace
        from src.tasks.route_catch import Catcher
        said, one = [], SimpleNamespace(enabled=False, catches=(), log_info=lambda text, notify=False: said.append(text))
        catcher = Catcher.__new__(Catcher)
        catcher.task, catcher.marks, catcher.summary, catcher.record = one, Mock(), SimpleNamespace(catches=[]), Mock()
        catcher.its, catcher.before, catcher.only, catcher.stuck = True, {}, None, "游戏可能还停在星结界面里，是的话请按一下 G 退出来，在那里别点左键。"
        catcher.one = Catch("m1", "xysg", 1000., 1000., "unsure", thrown=1)
        self.next()
        catcher._stop_here()
        self.next(catches=one.catches)
        self.assertIn("请按一下 G 退出来", self.told[-1])
        self.assertEqual([""], [ui_state.toast(text) for text in said], "小提示不弹第二遍")

    def test_a_yes_that_was_not_used_is_taken_back(self):
        with patch.object(ui_state.actions, "take_back_unused") as back:
            self.next()
        back.assert_called_once_with()

    def test_what_became_of_each_one_is_told_in_a_corner(self):
        self.next()
        one = Catch("m1", "xysg", 0., 0., "spared", text="碰到异色加多利，你点过名不抓，留给你。")
        self.next(catches=(one,))
        self.next(catches=(one,))
        self.assertEqual([one.text], self.told)

    def test_looks_more_often_while_running(self):
        self.next()
        self.assertEqual(1000, self.state.timer.interval())
        self.next(enabled=True, running=True)
        self.assertEqual(500, self.state.timer.interval())

    def test_notices(self):
        self.next()
        self.next(finds=(STAR,))
        self.assertEqual(["发现一只特殊奇波：新芽山谷，唤雷遗迹传送点东边 120 米"], self.told)
        self.next(enabled=True, running=True)
        self.state.tracker.note(self.raw.clock, "坐骑食物或饱腹不足，已暂停跑图")
        self.next(enabled=False, running=False)
        self.next(1)
        self.next(1)
        self.assertEqual("停下来了，要你帮个忙：坐骑饿了", self.told[-1])
        self.assertEqual(2, len(self.told))
        for _ in range(2):                                               # 马上又停在同一件事上，一分钟内不再弹
            self.next(enabled=True, running=True)
            self.state.tracker.note(self.raw.clock, "坐骑饱腹不足")
            self.next(enabled=False, running=False)
            self.next(1)
        self.assertEqual(2, len(self.told))

    def test_tells_him_when_a_job_was_thrown_out(self):
        """作业在后台做，他多半没在看：做到一半号被退出来的，电脑右下角弹一次。平常没做成的不弹，首页写着。"""
        out, job = kicked.Out("kicked", "重复登录"), ui_state.Chore(7, "看一遍家园")
        self.next()
        self.next(chore=job)
        self.next(chore=replace(job, ok=False, text="没看到家园的按钮。"))
        self.assertEqual([], self.told)
        self.next(chore=replace(job, key=8))
        for _ in range(3):                                               # 隔久一点：同一句一分钟内本来就不弹第二次，靠它挡着的不算数
            self.next(61, out=out, chore=replace(job, key=8, ok=False, text=kicked.words(out)))
        self.assertEqual([kicked.words(out)], self.told)

    def test_tells_him_when_nothing_else_would(self):
        """外面的 AI 正操作着、只量一次的时候号被退出来：没有哪一趟、哪件作业替它说，也弹一次。
        软件打开时就拦着的不弹。点了「开始量」、没进去就停了的，停的缘故是别的，也不弹：校准那一块写着。"""
        out, said = kicked.Out("kicked", "重复登录"), "停下来了，要你帮个忙：这个号在别的设备上登录了"

        def measure(*then):
            self.next(61, pending=True, testing=True, out=None)
            self.next(pending=False, enabled=True, running=True)
            self.next(61, out=then[0])
            self.next(enabled=False, running=False)
            for _ in range(3):
                self.next(61)
        self.next(out=out)
        self.next(61)
        measure(out)
        self.assertEqual([], self.told)
        measure(kicked.Out("kicked", "重复登录"))                           # 进去过了，量着的时候又被顶
        self.assertEqual([said], self.told)
        self.next(61, testing=False, out=None)
        for _ in range(3):
            self.next(61, out=(barred := kicked.Out("barred", "已被封禁")) if self.raw.out is None else self.raw.out)
        self.assertEqual([said, "停下来了，要你帮个忙：游戏自己断开了连接"], self.told)

    def test_tells_him_even_if_the_page_says_something_else(self):
        """外面的 AI 直接操作着被退出来。首页还摆着跑完的那一趟、做完的作业、「还差一步」，说的都不是这件事，照样弹一次。正做着作业的由作业说，不弹两次。"""
        said = "停下来了，要你帮个忙：这个号在别的设备上登录了"
        done = dict(enabled=True, running=True), dict(enabled=False, running=False), {}
        job = ui_state.Chore(7, "看一遍家园")
        for name, steps, told in (("done", done, said), ("chored", (dict(chore=job), dict(chore=replace(job, ok=True, text="看完了。"))), said), ("need", (dict(risk=False),), said)):
            with self.subTest(name):
                self.setUp()
                self.next()
                for step in steps:
                    self.next(61, **step)
                    self.state.tracker.note(self.raw.clock, DONE)
                self.assertEqual(name, self.state.view.id)
                before = list(self.told)
                for _ in range(3):
                    self.next(61, out=self.raw.out or kicked.Out("kicked", "重复登录"))
                self.assertEqual((name, [*before, told]), (self.state.view.id, self.told))
        self.setUp()
        out = kicked.Out("kicked", "重复登录")
        self.next()
        self.next(61, chore=job)
        self.next(out=out)
        for _ in range(3):
            self.next(61, chore=replace(job, ok=False, text=kicked.words(out)))
        self.assertEqual([kicked.words(out)], self.told)
        self.next(61, out=None, chore=replace(job, key=8))
        self.next(out=kicked.Out("kicked", "重复登录"))
        self.next(61, chore=replace(job, key=8, ok=False, text="没看到家园的按钮。"))
        self.assertEqual([kicked.words(out), said], self.told, "作业自己没认出来是怎么停的，还是得有人说")

    def test_whose_it_was_outlives_the_software(self):
        """大号被顶、换了小号玩，关掉软件再开：小号上照样不红着说，换回大号照样说。是哪个号记在闸那边（kicked.json），界面自己不另存一份。"""
        def again(**more):
            state = ui_state.UiState(prefs=self.prefs, index=self.index, read=lambda: replace(self.raw, **more))
            state.tick()
            return state.view.id
        self.next(who="大号")
        self.next(out=kicked.Out("kicked", "重复登录", who="大号"))
        self.next(who="小号")
        self.assertEqual("ready", self.state.view.id)
        self.assertEqual(("ready", "help", "help"), (again(), again(who="大号"), again(who="")))
        self.assertEqual({}, self.prefs.data)

    def test_the_gate_hears_that_he_came_back(self):
        """他自己登回来在玩：闸那边以前说过的都不算了，以后再弹的框要先停下、告诉他。闸照样关着。"""
        with patch.object(kicked, "_held", None), patch.object(kicked, "_told", None), patch.object(kicked, "_said", ("", 0.)), patch.object(kicked, "_back", False):
            kicked.stop(kicked.Out("kicked", "重复登录"))
            self.next(1, game=True, out=kicked.held())
            self.next(1, here=(4000, 4000))
            self.assertIn("在别的设备上登录了", kicked.told())
            self.next(5)
            self.assertEqual("ready", self.state.view.id)
            self.assertEqual((kicked.AGAIN, kicked.AGAIN), (kicked.told(), kicked.why()))
            self.assertIsNotNone(kicked.held())

    def test_still_stopped_is_said_until_he_nods(self):
        """「软件还停着」那一条，点了「知道了」当场就收，以后也不再说。"""
        self.next(who="小号", out=kicked.Out("kicked", "重复登录", who="大号"))
        self.assertEqual(["still"], kinds(self.state.view))
        self.state.ok_still()
        self.assertEqual([], kinds(self.state.view))
        self.next(3600)
        self.assertEqual([], kinds(self.state.view))
        self.assertEqual([], self.told, "他人就在游戏里，电脑右下角不弹")

    def test_tells_him_once_that_he_is_needed(self):
        """他多半没盯着软件：停下来等他的时候弹到电脑右下角，同一件事只弹一次。"""
        self.next(pending=True)
        self.next(pending=False, enabled=True, running=True, game=True, asks=SIGN_IN)
        self.next(90)
        self.assertEqual(1, len(self.told), self.told)
        self.assertIn("游戏要登录", self.told[0])
        self.next(asks="")
        self.next(asks=next(note for note in ASKS if "剧情" in note))
        self.assertEqual(2, len(self.told))

    def test_another_program_passing_by_does_not_repeat_the_notice(self):
        self.next(enabled=True, running=True)
        self.state.tracker.note(self.raw.clock, "坐骑饱腹不足")
        self.next(enabled=False, running=False)
        self.next(1)
        self.assertEqual(1, len(self.told))
        self.next(600, owner="mcp:1")
        self.next(600, owner=None)
        self.assertEqual("help", self.state.view.id)
        self.assertEqual(1, len(self.told))

    def test_a_level_left_low_outlives_the_software(self):
        """打到一半软件没了，世界等级还低着。重开以后要提醒；点过「知道了」的，再重开也不说了。"""
        low = lambda state: [alert.title for alert in state.view.alerts if alert.kind == "tier"]

        def again():
            state = ui_state.UiState(prefs=self.prefs, index=self.index, read=lambda: self.raw)
            state.tick()
            return state
        self.next(who="a", pending=True, route="hunt")
        self.next(pending=False, enabled=True, running=True, hunt=HUNT, hunt_on=True)
        self.raw = replace(self.raw, enabled=False, running=False, hunt=None, hunt_on=False)
        state = again()
        self.assertEqual(["新芽山谷的世界等级还没调回「灵之星流」"], low(state))
        state.forget_tier("xysg")
        self.assertEqual([], low(again()))
        for bad in (None, [], {"a": 5}, {"a": {"别处": "灵之星流", "xysg": 3}}):
            self.prefs.put(low_tiers=bad)
            self.assertEqual([], low(again()), bad)

    def test_what_happened_while_you_were_away(self):
        self.index.append(last(id="a", ended="done", found=2, reopened=1, end="2026-12-22 14:00:00"),
                          last(id="b", found=1, end="2026-12-22 14:20:00"),
                          last(id="c", ended="done", found=9, end="2026-12-22 13:00:00"))
        self.assertEqual("你不在的时候：跑完了 1 趟，发现 3 只，掉线重开过 1 次。", self.state.while_away(NOW - timedelta(hours=1)))
        self.assertEqual("", self.state.while_away(NOW))

    def test_waiting_for_a_person_is_announced(self):
        self.next(enabled=True, running=True)
        self.next(progress="新芽山谷 第 1/3 段 · 点 1/50", flight="4 点刷新已暂停，请依次关闭月卡和奖励提示，返回大世界")
        self.next(5)
        self.assertEqual(["停下来了，要你帮个忙：月卡画面挡住了"], self.told)

    def test_finished_is_announced(self):
        self.next(enabled=True, running=True)
        self.state.tracker.note(self.raw.clock, DONE)
        self.next(enabled=False, running=False)
        self.next(1)
        self.assertEqual(["跑完了，这趟没遇到特殊奇波"], self.told)

    def test_one_bad_read_does_not_stop_it(self):
        self.next()
        self.state.read = Mock(side_effect=RuntimeError("窗口正在换"))
        with self.assertLogs("src.ui.ui_state", "ERROR") as logs:
            self.state.tick()
            self.state.tick()
        self.assertEqual(1, len(logs.records))
        self.state.read = lambda: self.raw
        self.next(game=True)
        self.assertEqual("已连上游戏", self.views[-1].linked)

    def test_half_an_hour_of_pause_ends_it(self):
        self.next(enabled=True, running=True)
        self.next(progress="新芽山谷 第 1/3 段 · 点 1/50")
        self.next(paused=True)
        with patch.object(ui_state.actions, "stop_all") as stop:
            self.next(1799)
            stop.assert_not_called()
            self.next(1)
            stop.assert_called_once_with()

    def test_half_an_hour_of_pause_in_a_hunt_does_not_blame_him(self):
        self.next(enabled=True, running=True, route="hunt")
        self.next(hunt=HUNT, hunt_on=True)
        self.next(paused=True, hunt=replace(HUNT, phase="paused", held="有个窗口我不敢替你点。"))
        with patch.object(ui_state.actions, "stop_all") as stop:
            self.next(1800)
        self.assertIn("没人来", stop.call_args.kwargs["why"])

    def test_the_one_he_said_he_would_come_for(self):
        """挂机单子上选了「停下来等我」、眼前正有一只：停着等他多久都行，不照半小时没动静自己停。那样单子会当成没人管，过会儿又重开。"""
        waits = [True]
        self.state.for_him = lambda: waits[0]
        self.next(enabled=True, running=True, route="hunt")
        self.next(hunt=HUNT, hunt_on=True)
        self.next(paused=True, hunt=replace(HUNT, phase="paused", caught=True, held="有个窗口我不敢替你点。"))
        with patch.object(ui_state.actions, "stop_all") as stop, patch.object(ui_state.actions, "nobody_came") as left:
            for _ in range(20):
                self.next(1800)
            stop.assert_not_called()
            waits[0] = False
            self.next(1)
            stop.assert_called_once()
            left.assert_called_once_with()

    ASKED = "yours", "找到一只特殊奇波，软件停下来等你抓，不是出错。它在「甲」旁边。处理完告诉我，我就收尾：", ("抓到了", "没抓到", "先不管它", "看过了，没有")

    def test_it_reminds_him_again(self):
        """右下角只弹一次的话，走开的人就错过了：5、15、30 分钟各再说一遍，每回写着已经等了多久。答完就不说了。"""
        self.next(enabled=True, running=True, route="hunt")
        self.next(hunt=HUNT, hunt_on=True)
        self.next(hunt=replace(HUNT, phase="ask", ask=self.ASKED))
        self.assertEqual(1, len(self.told))
        for wait, words in ((299, ""), (2, "5 分钟"), (599, "15 分钟"), (901, "30 分钟"), (7200, "")):
            before = len(self.told)
            self.next(wait)
            with self.subTest(wait=wait):
                self.assertEqual(int(bool(words)), len(self.told) - before, self.told)
                if words:
                    self.assertIn(words, self.told[-1])
                    self.assertIn("找到特殊奇波了", self.told[-1])
        self.next(hunt=HUNT)
        before = len(self.told)
        self.next(400)
        self.assertEqual(before, len(self.told))

    def test_his_character_in_trouble_is_announced(self):
        self.next(enabled=True, running=True, route="hunt")
        self.next(hunt=HUNT, hunt_on=True)
        asked = replace(HUNT, phase="ask", ask=self.ASKED)
        self.next(hunt=asked)
        self.next(20, hunt=replace(asked, alarm="角色倒下了，快去看一眼"))
        self.assertEqual(2, len(self.told))
        self.assertIn("倒下", self.told[-1])
        self.next(20)
        self.next(20, hunt=asked)
        self.assertEqual(2, len(self.told), "好了就不再说")

    def test_buttons_that_end_a_story(self):
        self.next(enabled=True, running=True)
        self.state.tracker.note(self.raw.clock, "坐骑饱腹不足")
        self.next(enabled=False, running=False)
        self.next(1)
        self.assertEqual("help", self.state.view.id)
        self.state.dismiss()
        self.assertEqual("ready", self.state.view.id)

    def test_got_it_is_remembered(self):
        with patch.object(ui_state, "datetime", SimpleNamespace(now=lambda _zone: NOW)):
            self.next(finds=(replace(STAR, id="old"),))
            self.next(finds=(replace(STAR, id="old"), STAR))
            self.assertEqual(["m1"], [one.id for one in self.state.facts.fresh])
            self.state.ok_found(("m1",))
        self.assertEqual({"day": "2026-12-22", "ids": ["m1", "old"]}, self.prefs.data["found_seen"])

    def test_uses_the_preferences_the_window_already_has(self):
        """和「简易｜进阶」共用一份 kibo_ui.json。两边各开一份，后写的会把先写的冲掉。"""
        from src.ui.mode import Prefs
        with TemporaryDirectory() as folder:
            prefs = Prefs(Path(folder) / "kibo_ui.json")
            state = ui_state.UiState(SimpleNamespace(_kibo_mode=SimpleNamespace(prefs=prefs)), index=self.index, read=lambda: self.raw)
            prefs.put(mode="advanced")
            state.ok_found(("m1",))
            again = Prefs(Path(folder) / "kibo_ui.json")
            self.assertEqual(("advanced", ["m1"]), (again.get("mode"), again.data["found_seen"]["ids"]))

    def test_hears_what_the_software_says(self):
        from ok.core.events import communicate
        with patch.object(self.index, "fill"), patch.object(ui_state.actions, "restore_map") as restore:
            self.state.start()
            self.addCleanup(self.state.timer.stop)
            restore.assert_called_once_with()
            communicate.notification.emit("坐骑食物或饱腹不足，已暂停跑图", None, False, True, None, None, None)
            communicate.starting_emulator.emit(True, "启动超时!", 0)
            communicate.starting_emulator.emit(False, None, 30)
            self.assertEqual(["坐骑食物或饱腹不足，已暂停跑图", "启动超时!"], [text for _clock, text in self.state.tracker.notes])
            self.state.stop()
            communicate.notification.emit("再说一句")
        self.assertEqual(2, len(self.state.tracker.notes))
        self.assertFalse(self.state.timer.isActive())


class ReaderTests(unittest.TestCase):
    """从真软件的样子读出来。用假的软件，字段名和真的一样。"""

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.map_service import MapService
        self.marks = KiboMarks(folder / "marks.json")
        self.service = MapService(self.marks)
        self.enterContext(patch.object(MapService, "_instance", self.service))
        config = {ui_state.RISK: True, ui_state.MAP: BOTH, ui_state.FIRST: 2, ui_state.SOURCE: "回放我的录制", ui_state.ON_FOUND: "记录并停止",
                  ui_state.FOLLOW: True, ui_state.CLEARANCE: 15., ui_state.FILL: 20, ui_state.MONTH: True}
        self.task = SimpleNamespace(enabled=True, running=True, paused=False, config=config, _transfer_pending=True,
                                    info={"跑图状态": "a", "游戏准备": "b", "进度": "c", "Log": "d"})
        self.channel = channel = type("AIControlTask", (), dict(enabled=True))()
        self.window = SimpleNamespace(exists=True)
        self.executor = SimpleNamespace(onetime_tasks=[self.task, channel], paused=True, exclusive_owner="mcp:1",
                                        get_task_by_class_name={"KiboRouteTask": self.task, "AIControlTask": channel}.get)
        manager = SimpleNamespace(hwnd_window=self.window, uses_child_session=lambda: True)
        for name, value in (("executor", self.executor), ("device_manager", manager),
                            ("app", SimpleNamespace(start_controller=SimpleNamespace(starting=True)))):
            self.enterContext(patch(f"ok.og.{name}", value, create=True))
        self.bar = SimpleNamespace(run_bar=SimpleNamespace(hotkey=lambda: "F9", _kibo_hotkey_ok=False))
        self.prefs = SimpleNamespace(data={"setup": {"where": "back"}, "found_seen": {"day": "2026-12-22", "ids": ["m1"]}})
        self.read = ui_state.Reader(self.bar, self.prefs)

    def test_every_field_comes_from_somewhere(self):
        raw = self.read()
        self.assertEqual((True, True, False, True, True, "a", "b", "c", "d"),
                         (raw.enabled, raw.running, raw.pending, raw.paused, raw.portal, raw.status, raw.prepare, raw.progress, raw.log))
        self.assertEqual((True, BOTH, 2, "recorded", 15, 20., True, "stop"),
                         (raw.risk, raw.choice, raw.first, raw.route, raw.low, raw.fill, raw.month, raw.on_found))
        self.assertEqual((True, True, True, "F9", False, "mcp:1", "给编程助手用的接口"),
                         (raw.game, raw.back, raw.starting, raw.hotkey, raw.hotkey_ok, raw.owner, raw.busy))
        self.assertEqual(({"where": "back"}, "2026-12-22", frozenset({"m1"})), (raw.setup, raw.seen_day, raw.seen))
        self.prefs.data = {"setup": "坏了", "found_seen": ["坏了"]}
        self.assertEqual(({}, "", frozenset()), (lambda one: (one.setup, one.seen_day, one.seen))(self.read()))
        self.assertTrue(raw.enter, "没存过的就是开着")
        self.assertEqual(("", ""), (raw.high, raw.high_map))
        self.task.flies_high, self.task.flies_over = "none", "fls"
        self.assertEqual(("none", "fls"), (lambda one: (one.high, one.high_map))(self.read()))
        self.task.config[ui_state.ENTER] = False
        self.assertFalse(self.read().enter)

    def test_who_paused_it(self):
        """最小化的时候框架停掉整个软件，任务那边隔 5 秒才写得出缘故。这几秒里也要认得出不是他按的，不然大按钮先变成「接着跑」。"""
        self.assertEqual("", self.read().whose)
        self.task._frame_paused = 5.
        self.assertEqual("frame", self.read().whose)
        self.task.paused = True
        self.assertEqual("him", self.read().whose, "他先按了暂停，再最小化的")
        self.executor.paused = False
        self.assertEqual("him", self.read().whose)
        self.task.paused = False
        self.assertEqual("", self.read().whose, "窗口回来，又跑起来了")
        self.executor.paused, self.task._child = True, object()
        self.assertEqual("", self.read().whose, "后台桌面里的不归这条管")
        self.task._child, self.task.running = None, False
        self.assertEqual("", self.read().whose, "上一趟留下的那一笔不算")

    def test_pads_are_only_looked_at_in_the_back(self):
        with patch.object(self.read, "pads", Mock(return_value="move")) as look:
            self.assertEqual("move", self.read().pad)
            look.assert_called_once()
            with patch("ok.og.device_manager", SimpleNamespace(hwnd_window=self.window, uses_child_session=lambda: False)):
                self.assertEqual("", self.read().pad)
            look.assert_called_once()

    def test_held_out_until_he_presses_start(self):
        from tests.test_child_prepare import UNHELD
        with patch.multiple(kicked, **UNHELD):
            self.assertIsNone(self.read().out)
            kicked.stop(kicked.Out("kicked", "重复登录"))
            self.assertEqual("kicked", self.read().out.case)
            kicked.go_on(lambda: True)
            self.assertIsNone(self.read().out, "他点了，那一次还在做：不算拦着")
            kicked.go_on(lambda: "没进去")
            self.assertEqual("kicked", self.read().out.case, "没进去就完了的，接着拦")

    def test_what_the_run_is_catching(self):
        raw = self.read()
        self.assertEqual(("", ()), (raw.catching, raw.catches), "任务上没有这两样也读得了")
        self.task.catching, self.task.catches = "正在飞过去", (1, 2)
        raw = self.read()
        self.assertEqual(("正在飞过去", (1, 2)), (raw.catching, raw.catches))
        self.assertIs(False, raw.glance)
        self.task.glancing = True
        self.assertIs(True, self.read().glance)
        with patch("src.kibo.catch_skips.READY", False):          # 设置里存着、可去抓还没放出来：任务只记下来，首页不能还写着「会落下来用星结卡抓」，也不能不教他自己去抓
            self.task.config[ui_state.ON_FOUND] = "记录并去抓"
            self.assertEqual("go", self.read().on_found)
        self.enterContext(patch("src.kibo.catch_skips.READY", True))
        for value, want in (("记录并去抓", "catch"), ("记录并继续", "go"), ("记录并停止", "stop"), ("没见过的", "go"), (None, "go")):
            self.task.config[ui_state.ON_FOUND] = value
            self.assertEqual(want, self.read().on_found)

    def test_switches_that_only_measure(self):
        """这几个开关开着就只做测试、不跑图，跑完没有总结。开着哪一个都算。"""
        from src.ui.window_fixes import TEST_ONLY
        self.assertFalse(self.read().testing)
        for key in TEST_ONLY:
            self.task.config[key] = True
            self.assertTrue(self.read().testing, key)
            self.task.config[key] = False

    def test_risk_must_be_really_ticked(self):
        for value in (1, "true", None):
            self.task.config[ui_state.RISK] = value
            self.assertFalse(self.read().risk)

    def test_flying_low_decides_the_return_for_gaps(self):
        self.task.config[ui_state.FOLLOW] = False
        self.assertEqual((None, 0.), (self.read().low, self.read().fill))
        self.task.config.update({ui_state.FOLLOW: True, ui_state.LIFT: False})
        self.assertIsNone(self.read().low, "以前关掉过「地形提前爬升」的，真飞起来还是照录制的高度，不能写成贴着地面")

    def test_what_the_map_knows(self):
        self.service.worker = object()
        self.service.plan_counts, self.service.segment_counts = [5, 6], {1: 3}
        self.service.route_events = [("stuck", "xysg", 1, 2), ("L1", "xysg", 1, 2), ("stuck", "xysg", 1, 2)]
        self.service.flight_status, self.service.progress_text = "离地约 9 米（估）", "x"
        with patch.object(self.service, "state", return_value=SimpleNamespace(fix=True, region="fls", x=1., y=2.)):
            raw = self.read()
        self.assertEqual(((5, 6), {1: 3}, 2, 3, "stuck", "离地约 9 米（估）", "x", "fls", (1., 2.)),
                         (raw.plan, raw.counts, raw.stuck, raw.events, raw.event, raw.flight, raw.overall, raw.region, raw.here))
        self.assertIsNot(raw.counts, self.service.segment_counts)

    def test_a_chore_is_read_from_the_channel(self):
        from src.kibo.channel.work import Report
        from src.tasks.AIControlTask import Errand
        self.assertIsNone(self.read().chore)
        self.channel.errand = errand = Errand("home_read", "看一遍家园", said="点开第 3 座")
        first = self.read().chore
        self.assertEqual(("看一遍家园", "点开第 3 座", False, None, ""), (first.title, first.said, first.halt, first.ok, first.text))
        errand.halt, errand.report = True, Report(False, "没做完。")
        self.assertEqual((first.key, True, False, "没做完。"), (lambda one: (one.key, one.halt, one.ok, one.text))(self.read().chore))
        self.channel.errand = Errand("home_read", "看一遍家园")
        self.assertNotEqual(first.key, self.read().chore.key)
        self.assertFalse(first.quiet)
        from src.kibo.channel import work
        self.channel.errand = Errand("world", work.KINDS["world"].title)
        self.assertEqual(("回到大世界", True), (self.read().chore.title, self.read().chore.quiet))

    def test_sure_and_not_so_sure(self):
        """只闪过一两眼的不提。看了很多眼、几个方向交在一处的，才说「可能还有」。"""
        import time
        from src.kibo.kibo_marks import CROSSED, LIKELY
        self.marks.observe("fls", 100, 100, True, radius=30)
        self.marks.observe("xysg", 900, 900, False, now=time.time())
        self.assertEqual((), self.read().maybes)
        self.marks.data["marks"][0].update(source=CROSSED, radius=9., hits=LIKELY)
        self.marks.version += 1
        raw = self.read()
        self.assertEqual((["xysg"], ["fls"]), ([one.region for one in raw.finds], [one.region for one, _ago in raw.maybes]))
        self.assertIs(raw.finds, self.read().finds)                      # 没变就不再抄一遍
        self.marks.delete(raw.finds[0].id)
        self.assertEqual((), self.read().finds)

    def test_before_the_software_is_ready(self):
        with patch("ok.og.executor", None, create=True), patch("ok.og.app", None, create=True), patch("ok.og.device_manager", None, create=True):
            raw = ui_state.Reader()()
        self.assertEqual((False, False, "", False), (raw.enabled, raw.risk, raw.hotkey, raw.back))
        self.assertEqual("first", view(Tracker(RunIndex(Path("没有这个文件夹"))).update(raw)).id)

    def test_setting_names_are_real(self):
        source = (Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py").read_text(encoding="utf-8")
        for key in (ui_state.RISK, ui_state.MAP, ui_state.FIRST, ui_state.SOURCE, ui_state.ON_FOUND, ui_state.FILL, ui_state.MONTH, ui_state.LIFT,
                    ui_state.FOLLOW, ui_state.CLEARANCE, ui_state.HILLS, *ui_state.ROUTES):
            with self.subTest(key=key):
                self.assertIn(f'"{key}"', source)
        for said in ("跑图状态", "游戏准备", "进度"):
            self.assertIn(f'info_set("{said}"', source)
        for said in ("本轮跳过：", "正在重开游戏", "自动重开游戏，之后从", "重开游戏没成功", "_transfer_pending", ui_state.AWAY):
            self.assertIn(said, source)

    def test_height_text_is_still_written_that_way(self):
        source = (Path(__file__).resolve().parents[1] / "src/kibo/route.py").read_text(encoding="utf-8")
        for said in ("米（按三维地形）", "米（估）", ui_state.ON_FOOT):
            self.assertIn(said, source)


class PickedCaseTests(Film):
    def test_everything_follows_the_picked_case(self):
        self.start()
        self.fly(1, 49)
        self.fly(2, 5)
        self.say("坐骑食物或饱腹不足，已暂停跑图")
        self.finish(HUNGRY)
        self.tracker.pick_case("lost")
        got = self.next()
        self.assertEqual(("lost", "停下来了，要你帮个忙：认不出你在哪", ("resume_run", 2)), (got.case, got.say, (got.main.do, got.main.arg)))
        self.assertEqual(got.say, got.alerts[0].title)
        self.assertEqual("hungry", self.index.last().why, "记录里留着软件自己认的那种，好改分类")
        self.tracker.dismiss()
        self.assertEqual("resume", self.next().id)


class RealStopTests(Film):
    """43 条真实停止原文，从通知进来，到最后说的那句话。"""

    def test_every_real_stop_ends_up_right(self):
        for text, case in RAW.items():
            with self.subTest(text=text):
                self.setUp()
                self.start()
                self.fly(1, 5)
                self.say(text)
                got = self.finish("跑完了，但有路段没到终点：新芽山谷，用时 2 分钟，0/1 段到了终点，这趟没发现特殊奇波。")
                self.assertEqual(("help", case), (got.id, got.case))


if __name__ == "__main__":
    unittest.main()
