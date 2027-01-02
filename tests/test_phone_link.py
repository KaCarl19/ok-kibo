"""手机网页怎么接到软件上：摆哪几个按钮、发出去什么、点了以后走哪、后台怎么开关。真的外壳，假的任务；网络只用本机。"""
from dataclasses import replace
import http.client
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from tests import _floating_env as env
from tests.test_home_panels import cases, hunts
from tests.test_shell import Shelled

load_tests = env.own_process(__name__)


class Linked(Shelled):
    def setUp(self):
        super().setUp()
        from src.kibo.phone.server import Order
        from src.ui import actions, phone_link
        self.ui, self.actions, self.Order = phone_link, actions, Order
        self.link = phone_link.link()
        self.enterContext(patch.object(phone_link.net, "addresses", return_value=["127.0.0.1"]))
        self.enterContext(patch.object(phone_link.net, "still_here", return_value=True))
        self.homes = self.enterContext(patch.object(phone_link.net, "homes", return_value=frozenset({"127.0.0.1"})))
        self.front = self.enterContext(patch.object(phone_link, "game_in_front", return_value=True))
        self.addCleanup(self.off)
        self.assertIs(self.shell, self.link.shell)
        for name in ("_to_game", "_come", "open_main"):                       # 手机点的，绝不许把哪个窗口弹到前面
            self.enterContext(patch.object(self.shell, name, side_effect=AssertionError(f"手机点的不许叫 {name}")))

    def off(self):
        self.link.turn(False)
        if self.link._keeper is not None:
            self.link._keeper.join(5)
        for phone in self.link.book.phones:
            self.link.book.drop(phone.id)

    def keys(self):
        return {one.do: one for one in self.ui.keys(self.shell)}

    def on_top(self, facts):
        """当作首页是这样。"""
        self.now(**{name: getattr(facts, name) for name in facts.__dataclass_fields__})

    def press(self, do, mark=None, pick=None):
        key = self.keys().get(do)
        return self.link._do(self.Order(do, mark if mark is not None else key.mark if key else "", pick))


class Buttons(Linked):
    def test_ready(self):
        self.now()
        self.assertEqual({"start"}, set(self.keys()))
        start = self.keys()["start"]
        self.assertEqual((self.shell.state.view.main.text, True, "", True), (start.text, start.on, start.why, start.sure))

    def test_says_what_will_run(self):
        """选的是哪张图写在按钮上面。接着跑、每天刷新，按钮自己写着；开始不了的不写。"""
        from src.ui.ui_state import CHOICES
        spent = tuple((name, 30, True) for name in ("两图都跑", *[one for one in CHOICES if one != "两图都跑"]))
        said = lambda **more: (self.now(spent=spent, **more), self.ui.picture(self.shell)["plan"])[1]
        self.assertIn("两张都跑", said())
        self.assertIn("弗利斯城邦", said(choice="弗利斯城邦"))
        self.assertIn("你画的路线", said(route="mine"))
        for route in ("recorded", "auto", "eggs", "chest", "hunt", "trial"):
            self.assertTrue(said(route=route), route)
        self.assertIn("弗利斯城邦今天还没看过的地方", said(route="auto", choice="弗利斯城邦", low=15))
        both = said(route="auto", low=15)
        self.assertNotIn("两张都跑", both)
        self.assertRegex(both, "新芽山谷.*今天还没看过的地方")
        self.assertNotIn("没看过", said(route="auto", low=None), "排不了的，飞的是默认路线")
        self.assertEqual("", said(route="goto"))
        self.assertEqual("", said(risk=False))
        self.assertEqual("", said(**self.RUN))

    def test_the_risk_box_decides(self):
        self.now(risk=False)
        start = self.keys()["start"]
        self.assertEqual((False, self.ui.t("web.pc_risk")), (start.on, start.why))
        with patch.object(self.actions, "press") as press:
            self.assertEqual((False, "到电脑上点：风险那个勾还没打"), self.press("start"))
            press.assert_not_called()

    def test_things_to_do_on_the_computer(self):
        from src.kibo.kicked import Out
        t = self.ui.t
        for why, facts in (("pc_first", dict(ran_before=False)), ("pc_out", dict(out=Out("kicked", "重复登录"))), ("pc_remote", dict(owner="别的程序"))):
            with self.subTest(why):
                self.now(**facts)
                key = self.keys().get("start")
                self.assertTrue(key is None and why == "pc_remote" or (key.on, key.why) == (False, t(f"web.{why}")))
        over = hunts()["hunt-over"]
        self.on_top(over)
        self.assertEqual(("see_found", "hunt_again"), (self.shell.state.view.main.do, self.shell.state.view.second.do))
        self.assertEqual((False, t("web.pc_list")), (self.keys()["start"].on, self.keys()["start"].why))
        self.on_top(replace(over, marked=0))
        self.assertEqual(("hunt_again", "start_run"), (self.shell.state.view.main.do, self.shell.state.view.second.do))
        self.assertEqual((True, "start_run"), (self.keys()["start"].on, self.keys()["start"].press.do), "「再打一次」不给，旁边那个「开始跑图」照样能点")
        self.now()
        with patch.object(self.actions, "wants_cards", return_value=True):
            self.assertEqual((False, t("web.pc_cards")), (self.keys()["start"].on, self.keys()["start"].why))

    def test_every_state_has_sane_buttons(self):
        """首页的每一种样子都过一遍：有事在做就有停止，停止和开始不会一起出来，话都有字。"""
        for name, facts in (cases() | hunts()).items():
            with self.subTest(name):
                self.on_top(facts)
                keys, seen = self.keys(), self.ui.picture(self.shell)
                self.assertEqual(self.shell.now.stop or self.shell.now.stopping, "stop" in keys)
                self.assertFalse({"stop", "start"} <= set(keys))
                self.assertTrue(all(one.text for one in keys.values()))
                self.assertTrue(all(one.on or one.why or one.do == "stop" for one in keys.values()))
                self.assertEqual((self.shell.now.say, self.shell.state.view.title), (seen["say"], seen["title"]))
                self.assertLessEqual(set(keys), {"start", "pause", "resume", "stop"})
                json.dumps(seen)

    def test_pause_and_go_on(self):
        task = self.actions._task() or env.make_task("KiboRouteTask")
        task.KEYS_UP_ON_PAUSE = True
        with patch.object(self.actions, "_task", return_value=task):
            self.now(**self.RUN)
            self.assertEqual({"stop", "pause"}, set(self.keys()))
            task.KEYS_UP_ON_PAUSE = False
            self.assertEqual({"stop"}, set(self.keys()), "暂停时不会松开按键的，不给这个按钮")
            with patch.object(self.actions, "on_hold", return_value=True):
                self.now(**(self.RUN | dict(phase="pause", keys_up=True)))
                self.assertIn("resume", self.keys())
                self.now(**(self.RUN | dict(phase="pause", keys_up=True, risk=False)))
                self.assertFalse(self.keys()["resume"].on)

    def test_a_mark_never_looks_like_a_long_number(self):
        """发出去以前，八个连着的数字会当成 UID 遮掉。记号里碰巧有的，那个按钮就怎么点都不行：一百个里有六个。"""
        from src.kibo.phone import server
        for n in range(300):
            mark = self.ui._mark("start", n)
            self.assertEqual(mark, self.ui.clean(mark))
            self.assertTrue(server.MARK.fullmatch(mark))
        self.now(where="desk", choice="两图都跑", route="default", on_found="stop")
        sent = next(one for one in self.ui.picture(self.shell)["keys"] if one["do"] == "start")
        self.assertEqual(self.keys()["start"].mark, sent["mark"])

    def test_go_on_has_no_key_name(self):
        """电脑上那个按钮带着快捷键，手机上没有键。"""
        with patch.object(self.actions, "on_hold", return_value=True):
            self.now(**(self.RUN | dict(phase="pause", keys_up=True, pause_key="F10")))
            self.assertIn("F10", self.shell.state.view.main.text)
            self.assertEqual("接着跑", self.keys()["resume"].text)

    def test_paused_while_the_game_is_still_opening(self):
        """游戏还在开就按了暂停：手机上给「不停了」，不再给一个点了没用的「暂停」。"""
        task = self.actions._task() or env.make_task("KiboRouteTask")
        task.KEYS_UP_ON_PAUSE = True
        with patch.object(self.actions, "_task", return_value=task), patch.object(self.actions, "on_hold", return_value=True):
            self.now(**(self.RUN | dict(hold=True)))
            keys = self.keys()
            self.assertNotIn("pause", keys)
            self.assertEqual((self.ui.t("state.hold.undo"), True), (keys["resume"].text, keys["resume"].on))

    def test_about_to_switch_the_computer_off(self):
        """单子做完正倒数关机：手机上写着，停止那个按钮就是「别关机」，不摆「开始」。"""
        from src.ui.ui_state import Alert
        from src.ui.chain_run import Now
        self.now()
        said = Now("count", "95 秒后关机", "停在半路了：坐骑饿了。你选了「没做完也关」。点「别关机」取消。")
        with patch.object(self.ui.chain_run, "runner", return_value=MagicMock(state="count", look=lambda f: said)):
            self.assertEqual(["stop"], [one.do for one in self.ui.keys(self.shell)])
            self.assertEqual("别关机", self.keys()["stop"].text)
            self.shell.alerts = (*self.shell.alerts, Alert("off", "挂机单子做完了", "还在用电脑就点「别关机」"))
            self.assertIn({"title": said.title, "line": said.line}, self.ui.picture(self.shell)["tell"], "停在半路的不能说成都做完了")

    def test_why_it_stayed_on(self):
        """勾了关机、又没关的：手机上也写一句为什么。没勾的、他自己不让关的不写。"""
        from src.ui.chain_run import Now
        self.now()
        why = "跑图没做完，所以没有关机。"
        for state, said, shown in (("over", why, True), ("stuck", why, True), ("over", "", False), ("idle", "", False)):
            with self.subTest(state, said=said), patch.object(self.ui.chain_run, "runner", return_value=MagicMock(state=state, look=lambda f: Now(state, "单子走到头了"), stays_on=lambda: said)):
                self.assertEqual(shown, {"title": "单子走到头了", "line": why} in self.ui.picture(self.shell)["tell"])

    def test_the_list_will_start_again_by_itself(self):
        """单子停了一下、等着自己再试：没有事在做，可手机上一样要停得了它。点两下，走「不做了」。"""
        from src.ui.chain_run import Now
        said = Now("retry", "第 2 样停了一下，软件自己在想办法", "游戏掉线了。5 分后再试一次。")
        for state in ("retry", "gap"):
            with self.subTest(state):
                self.now()
                runner = MagicMock(state=state, on=True, look=lambda f: said)
                with patch.object(self.ui.chain_run, "runner", return_value=runner), patch.object(self.shell, "_after_chain") as after:
                    (stop,) = self.ui.keys(self.shell)
                    self.assertEqual(("stop", True, True), (stop.do, stop.on, stop.sure))
                    self.assertIn({"title": said.title, "line": said.line}, self.ui.picture(self.shell)["tell"])
                    self.assertEqual((True, ""), self.press("stop", stop.mark))
                    runner.cancel.assert_called_once_with()
                    after.assert_called_once_with()
                    self.now(**self.RUN)                         # 点下去那一刻它刚好又开始了
                    self.assertEqual("", self.keys()["stop"].mark)
                    self.press("stop", stop.mark)
                    self.assertEqual(2, runner.cancel.call_count)

    def test_the_list_is_resting(self):
        """循环的单子歇着等下一遍：手机上看得到它还在，也停得了。这时候他自己要跑别的照样能开始，和电脑上一样。"""
        from src.ui.chain_run import Now
        said = Now("rest", "歇一会儿，接着做第 2 遍", "今天的都做完了，3 小时后换了新的一批再做。")
        self.now()
        runner = MagicMock(state="rest", on=True, look=lambda f: said)
        with patch.object(self.ui.chain_run, "runner", return_value=runner), patch.object(self.shell, "_after_chain"):
            keys = self.keys()
            self.assertEqual({"stop", "start"}, set(keys))
            self.assertEqual(("停下挂机单子", True), (keys["stop"].text, keys["stop"].sure))
            self.assertIn({"title": said.title, "line": said.line}, self.ui.picture(self.shell)["tell"])
            self.assertEqual((True, ""), self.press("stop", keys["stop"].mark))
            runner.cancel.assert_called_once_with()

    def test_letting_go_takes_two_taps(self):
        self.on_top(hunts()["hunt-closing"])
        stop = self.keys()["stop"]
        self.assertEqual(("now", True, self.shell.now.halt), (stop.mark, stop.sure, stop.text))
        self.now(**self.RUN)
        self.assertEqual(("", False), (self.keys()["stop"].mark, self.keys()["stop"].sure))

    def test_question(self):
        self.on_top(hunts()["hunt-yours"])
        ask = self.ui.question(self.shell)
        self.assertEqual((["抓到了", "没抓到", "先不管它", "看过了，没有"], True), (ask["options"], ask["on"]))
        self.on_top(hunts()["hunt"])
        self.assertIsNone(self.ui.question(self.shell))

    def test_a_nod_is_not_answered_from_the_phone(self):
        asked = hunts()["hunt-asked"]
        self.on_top(replace(asked, hunt=replace(asked.hunt, ask=("explain", "会用掉星结卡。", ("知道了，开始", "先不了")))))
        ask = self.ui.question(self.shell)
        self.assertEqual((False, self.ui.t("web.pc_nod")), (ask["on"], ask["why"]))
        with patch.object(self.actions, "answer_hunt") as answer:
            self.assertFalse(self.press("answer", ask["mark"], 0)[0])
            answer.assert_not_called()


class Told(Linked):
    def test_nothing_private_goes_out(self):
        """停下来的原话里有路径、用户名、UID 的，发出去以前都换掉。"""
        name = Path.home().name
        self.now(**(self.HELP | dict(ending="help:other", ending_text=f"打不开 C:\\Users\\{name}\\Desktop\\a b.log，UID 123456789", reason=f"{name} 的 D:/games/x.exe 不见了")))
        text = json.dumps(self.ui.picture(self.shell), ensure_ascii=False)
        for word in ("C:\\\\Users", "Desktop", "123456789", "D:/games", *([name] if len(name) >= 3 else [])):
            self.assertNotIn(word, text)

    def test_clean(self):
        clean = self.ui.clean
        self.assertEqual("飞完 1234567 步，还剩 12 分钟", clean("飞完 1234567 步，还剩 12 分钟"))
        self.assertEqual("在 …，再试", clean(r"在 C:\a\b.png，再试"))
        self.assertEqual("在 … 里", clean(r"在 \\nas\share\x 里"))
        self.assertEqual({"a": ["…", 5, None, True], "b": {"c": "号 …"}}, clean({"a": ("D:/x", 5, None, True), "b": {"c": "号 100200300"}}))
        with patch.object(self.ui, "_OURS", [self.ui.re.compile(r"(?<![0-9A-Za-z])bob(?![0-9A-Za-z])", self.ui.re.I)]):
            self.assertEqual("… 的电脑，bobcat", clean("Bob 的电脑，bobcat"))

    def test_what_is_sent(self):
        """多发一样，都要先想想该不该发，再改这里。"""
        self.on_top(hunts()["hunt"])
        seen = self.ui.picture(self.shell)
        self.assertEqual({"id", "dot", "say", "title", "line", "tone", "pct", "numbers", "recent", "steps", "tell", "keys", "plan", "ask", "desk", "hunt", "finds", "at"}, set(seen))
        self.assertEqual({"do", "text", "mark", "on", "why", "sure", "tone"}, set(seen["keys"][0]))
        self.assertEqual(self.shell.state.facts.hunt.kills, seen["hunt"]["kills"])

    def test_finds_of_this_trip(self):
        from types import SimpleNamespace as NS
        from datetime import datetime
        from src.kibo.records import BEIJING
        find = lambda id, minute, **more: NS(**(dict(id=id, region="xysg", x=4100.4, y=4090., at=datetime(2026, 12, 21, 20, minute, tzinfo=BEIJING), place="传送点旁边", guess="", over=False, wrong="") | more))
        self.now(**self.RUN)
        tracker = self.shell.state.tracker
        with patch.object(self.shell, "_today", return_value=((find("a", 1), find("b", 5), find("c", 9, wrong="you")), frozenset())), \
                patch.object(tracker, "trip", NS(known=frozenset({"a"}))), patch.object(tracker, "_ids", frozenset({"a", "b", "c"})):
            self.assertEqual([("20:05", True), ("20:01", False)], [(one["time"], one["mine"]) for one in self.ui.picture(self.shell)["finds"]])
        with patch.object(self.shell, "_today", return_value=((find("a", 1), find("b", 5)), frozenset())), patch.object(tracker, "trip", None), patch.object(tracker, "over", NS(marks=frozenset({"a"}))):
            self.assertEqual([False, True], [one["mine"] for one in self.ui.picture(self.shell)["finds"]])

    def test_where_he_is(self):
        import numpy as np
        from types import SimpleNamespace as NS
        class Data:
            levels = {2: (np.zeros((1000, 2000, 3), np.uint8), None, 100, 200)}
        data = Data()
        flight = NS(above=32.4)
        service = NS(state=lambda: NS(fix=True, region="xysg", x=4100.6, y=4090.2, heading=93., m_per_px=.27), maps={"xysg": data}, height=NS(now=lambda region: flight))
        self.now()
        with patch.object(self.ui.MapService, "running", return_value=service):
            at = self.ui.picture(self.shell)["at"]
            self.assertEqual(("xysg", "新芽山谷", True, 4101, 4090, 95, 32, [200, 400, 4000, 2000]), tuple(at[name] for name in ("region", "name", "here", "x", "y", "heading", "height", "box")))
            photo = self.link._photo("xysg")
            self.assertTrue(photo.startswith(b"\xff\xd8"))
            self.assertIs(photo, self.link._photo("xysg"), "同一张图只压一次")
            self.assertIsNone(self.link._photo("fls"))
        with patch.object(self.ui.MapService, "running", return_value=None):
            self.assertFalse(self.ui.picture(self.shell, "fls")["at"]["here"])
            self.assertIsNone(self.link._photo("xysg"))

    def test_quick_enough_for_every_beat(self):
        self.on_top(hunts()["hunt"])
        begun = time.perf_counter()
        for _ in range(50):
            self.ui.picture(self.shell)
        self.assertLess((time.perf_counter() - begun) / 50, .01)


class Pressed(Linked):
    def setUp(self):
        super().setUp()
        self.link.state = "on"                  # 没真的开服务，只当它开着：关着的时候点什么都不理
        self.enterContext(patch("src.ui.ui_state.may_ask", return_value=False))          # 没跑完先问的那一句，另在 BeforeItIsDone 里试

    def test_start_is_the_button_on_the_front_page(self):
        from src.kibo import kicked
        self.now()
        said = []
        with patch.object(self.actions, "press", side_effect=lambda press, window: said.append((press, window, kicked._not_him)) or "") as press:
            self.assertEqual((True, ""), self.press("start"))
        self.assertEqual([(self.shell.state.view.main, self.window, True)], said, "同一个按钮、同一个函数，但不算他在电脑上亲手点的")
        self.assertEqual(1, press.call_count)

    def test_phone_start_and_resume_explain_the_version_without_a_popup(self):
        from src.ui import guard11_ui
        def check(*args):
            return "" if guard11_ui.permit(self.window, "farm") else "guard11"

        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)), patch("src.kibo.game_launcher.look_once") as look, \
                patch.object(guard11_ui, "_ask", return_value=False) as ask, patch.object(self.actions, "press", side_effect=check):
            self.now()
            started = self.press("start")
            with patch.object(self.actions, "on_hold", return_value=True), patch.object(self.actions, "resume_run", side_effect=check):
                self.now(**(self.RUN | dict(phase="pause", keys_up=True)))
                resumed = self.press("resume")
            for ok, words in (started, resumed):
                self.assertFalse(ok)
                self.assertIn("电脑", words)
                self.assertIn("确认", words)
            self.assertIn("暂停", self.ui.refused("guard11_pause"))
            ask.assert_not_called()
            look.assert_not_called()

    def test_every_refusal_is_said(self):
        """actions 说得出来的每一种没开始，手机上都有话，要点头的都叫他去电脑上。"""
        for why in ("risk", "hotkey", "day", "soon", "busy", "owner", "none", "admin", "tested", "cards", "abroad", "first", "first_chest", "first_egg", "first_new_egg", "first_ok_chest", "nothing", "wait", "far", "update"):
            with self.subTest(why), patch.object(self.actions, "press", return_value=why):
                self.now()
                done, text = self.press("start")
                self.assertFalse(done)
                self.assertTrue(text)
                self.assertEqual(why in ("risk", "hotkey", "admin", "tested", "cards", "abroad") or why.startswith("first"), text.startswith("到电脑上点"))

    def test_it_never_covers_what_someone_is_using(self):
        """用自己桌面的：开始那一下会把游戏切到最前面。游戏没露在最前面，手机上点的不做。"""
        self.front.return_value = False
        for where, done in (("desk", False), ("back", True)):
            with self.subTest(where), patch.object(self.actions, "press", return_value="") as press:
                self.now(where=where)
                self.assertEqual(done, self.press("start")[0])
                self.assertEqual(done, press.called)
        with patch.object(self.actions, "resume_run", return_value="") as go_on:             # 游戏还没开出来就按了暂停：反悔不会切窗口
            self.now(**(self.RUN | dict(where="desk", hold=True)))
            self.assertTrue(self.press("resume")[0])
            go_on.assert_called_once()

    def test_cards_never_get_a_ticket(self):
        """手机上开始的，一张用卡的凭证都不许带。"""
        self.now()
        with patch.object(self.actions, "press", return_value="cards") as press, patch("src.kibo.capture_plan.agree") as agree:
            self.press("start")
            self.assertEqual(((self.shell.state.view.main, self.window), {}), tuple(press.call_args))
            agree.assert_not_called()

    def test_changed_meanwhile(self):
        """手机上看到的是「开始」，电脑上已经选了别的图、跑起来了：不做。"""
        self.now()
        mark = self.keys()["start"].mark
        self.now(choice="新芽山谷")
        with patch.object(self.actions, "press") as press:
            self.assertEqual((False, self.ui.t("web.changed")), self.press("start", mark))
            self.now(**self.RUN)
            self.assertEqual((False, self.ui.t("web.changed")), self.press("start", mark))
            press.assert_not_called()

    def test_stop(self):
        with patch.object(self.actions, "press_stop") as stop:
            self.now(**self.RUN)
            self.assertEqual((True, ""), self.press("stop", ""))
            stop.assert_called_once_with(False)
            stop.reset_mock()
            self.now(risk=False)
            self.press("stop", "")
            stop.assert_called_once_with(False)
            stop.reset_mock()
            self.on_top(hunts()["hunt-closing"])
            self.press("stop", "")
            stop.assert_called_once_with(False)               # 手机上还写着「停止」，点下去它刚好自己开始收尾
            stop.reset_mock()
            self.press("stop", "now")
            stop.assert_called_once_with(True)
            stop.reset_mock()
            self.now(**self.RUN)
            self.press("stop", "now")
            stop.assert_called_once_with(False)

    def test_pause_and_go_on_use_the_same_functions(self):
        task = env.make_task("KiboRouteTask")
        task.KEYS_UP_ON_PAUSE = True
        with patch.object(self.actions, "_task", return_value=task), patch.object(self.actions, "pause_run") as pause, patch.object(self.actions, "resume_run", return_value="") as resume:
            self.now(**self.RUN)
            self.assertTrue(self.press("pause")[0])
            pause.assert_called_once_with()
            with patch.object(self.actions, "on_hold", return_value=True):
                self.now(**(self.RUN | dict(phase="pause", keys_up=True)))
                self.assertTrue(self.press("resume")[0])
                resume.assert_called_once_with()

    def test_answers(self):
        self.on_top(hunts()["hunt-yours"])
        ask = self.ui.question(self.shell)
        with patch.object(self.actions, "answer_hunt", return_value=True) as answer:
            self.assertEqual((True, ""), self.press("answer", ask["mark"], 1))
            answer.assert_called_once_with("yours", "没抓到")
            answer.reset_mock()
            self.assertFalse(self.press("answer", ask["mark"], 7)[0])
            self.assertFalse(self.press("answer", "abc", 1)[0])
            self.on_top(hunts()["hunt-asked"])
            self.assertEqual((False, self.ui.t("web.changed")), self.press("answer", ask["mark"], 1), "已经换了一问")
            answer.assert_not_called()

    def far(self, order, pumps):
        """在别的线程里点，界面隔一会儿才转。"""
        got = []
        thread = threading.Thread(target=lambda: got.append(self.link.act(order)))
        thread.start()
        if pumps:
            until = time.monotonic() + 5
            while thread.is_alive() and time.monotonic() < until:
                env.pump(.01)
        thread.join(5)
        return got[0]

    def test_switched_off_means_off_at_once(self):
        """他刚关掉，后台那条线还在问地址：手机这时候点的不做。"""
        self.link.state = "off"
        with patch.object(self.actions, "press_stop") as stop:
            self.assertFalse(self.link.act(self.Order("stop", "", None))[0])
            stop.assert_not_called()

    def test_a_tap_still_waiting_when_it_is_cut_off_does_nothing(self):
        """手机点了开始，还排着队，他在电脑上关了开关、删了这台：那一下不做。停止是往安全那边的，照做。"""
        self.now()
        key = self.link.book.add("iPhone")
        phone, mark = self.link.book.find(key).id, self.keys()["start"].mark
        cuts = (lambda: self.link.turn(False), lambda: self.link.book.drop(phone))
        for cut in cuts:
            self.link.state = "on"
            with self.subTest(cut), patch.object(self.actions, "press", return_value="") as press:
                got = []
                thread = threading.Thread(target=lambda: got.append(self.link.act(self.Order("start", mark, None, phone))))
                thread.start()
                time.sleep(.1)                                  # 界面这会儿没在转：那一下排着队
                cut()
                until = time.monotonic() + 5
                while thread.is_alive() and time.monotonic() < until:
                    env.pump(.01)
                thread.join(5)
                press.assert_not_called()
                self.assertEqual([(False, self.ui.t("web.no_reply"))], got)

    def test_cut_off_before_it_is_written_down(self):
        """写盘可能卡上一阵：先断开，再去写。"""
        self.link.state, seen = "on", []
        self.link.book.on = True
        with patch.object(self.link.book, "put", side_effect=lambda **_: seen.append(self.link.state)):
            self.link.turn(False)
        self.assertEqual(["off"], seen)

    def test_leaving_tries_once_more(self):
        """删了没写进盘的，退出以前再写一次。"""
        from src.kibo.phone.book import Book
        key = self.link.book.add("iPhone")
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            self.link.book.drop(self.link.book.find(key).id)
        self.link.close()
        self.assertIsNone(Book(self.link.book.path).find(key))

    def test_runs_on_the_interface_thread(self):
        self.now(**self.RUN)
        seen = []
        with patch.object(self.actions, "press_stop", side_effect=lambda let_go: seen.append(threading.current_thread())):
            self.assertEqual((True, ""), self.far(self.Order("stop"), True))
        self.assertEqual([threading.main_thread()], seen)

    def test_frozen_window(self):
        """界面卡住了：开始作废，不会过一会儿突然开始；停止照样要做到。"""
        self.now()
        mark = self.keys()["start"].mark
        with patch.object(self.ui, "WAIT_S", .1), patch.object(self.actions, "press", return_value="") as press, patch.object(self.actions, "press_stop") as stop:
            self.assertEqual((False, self.ui.t("web.no_reply")), self.far(self.Order("start", mark), False))
            env.pump(.05)
            press.assert_not_called()
            self.assertFalse(self.far(self.Order("stop"), False)[0])
            env.pump(.05)
            stop.assert_called_once()

    def test_broken_inside(self):
        self.now(**self.RUN)
        with patch.object(self.actions, "press_stop", side_effect=RuntimeError("坏了")), patch.object(self.ui.logger, "exception"):
            self.assertEqual((False, self.ui.t("web.broken")), self.far(self.Order("stop"), True))


class Switched(Linked):
    def until(self, done, seconds=6):
        end = time.monotonic() + seconds
        while not done() and time.monotonic() < end:
            env.pump(.02)
        self.assertTrue(done())

    def get(self, path, key=""):
        service = self.link.service
        line = http.client.HTTPConnection("127.0.0.1", service.port, timeout=5)
        try:
            line.request("GET", path, headers={"Authorization": f"Bearer {key}"} if key else {})
            got = line.getresponse()
            return got.status, got.read()
        finally:
            line.close()

    def test_on_and_off(self):
        self.now()
        self.assertEqual(("off", None), (self.link.state, self.link.service))
        self.link.turn(True)
        self.assertEqual("opening", self.link.state)
        self.until(lambda: self.link.state == "on")
        port = self.link.service.port
        self.assertEqual((True, port), (self.link.book.on, self.link.book.port))
        key = self.link.book.add("iPhone")
        self.link.beat()
        code, body = self.get("/api/now", key)
        self.assertEqual((200, self.shell.now.say), (code, json.loads(body)["state"]["say"]))
        self.assertEqual(200, self.get("/")[0])
        self.link.turn(False)
        self.assertEqual("off", self.link.state)
        self.until(lambda: self.link.service is None)
        self.assertFalse(self.link.book.on)
        self.link.turn(True)
        self.until(lambda: self.link.state == "on")
        self.assertEqual(port, self.link.service.port, "手机存着的钥匙认端口")
        self.assertEqual(200, self.get("/api/now", key)[0], "配过的还认得")

    def test_cut_off_while_the_watcher_is_busy(self):
        """后台那条线正卡着问这台电脑有哪几个地址（换了网络要开一次 PowerShell，好几秒）：关掉照样这一刻就看不到，不等它忙完。"""
        self.now()
        go, asked = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        with patch.object(self.ui, "LOOK_S", .1):
            self.link.turn(True)
            self.until(lambda: self.link.state == "on")
            key = self.link.book.add("iPhone")
            self.link.beat()
            self.assertEqual(200, self.get("/api/now", key)[0])
            self.homes.side_effect = lambda: asked.set() or go.wait(10) and frozenset({"127.0.0.1"})
            self.until(asked.is_set)
            first = self.link.service
            self.link.turn(False)
            self.assertIs(first, self.link.service, "还没轮到它收拾")
            self.assertEqual(503, self.get("/api/now", key)[0])
            self.assertEqual(503, self.get("/")[0])
            go.set()
            self.until(lambda: self.link.service is None)
            self.link._keeper.join(6)
            self.assertEqual(-1, first.fileno(), "端口照样放开")

    def test_opens_by_itself_next_time(self):
        self.link.book.put(on=True)
        self.link.detach(self.shell)
        self.link.attach(self.shell)
        self.until(lambda: self.link.state == "on")
        self.link.close()
        self.assertEqual(("off", None, True), (self.link.state, self.link.service, self.link.book.on), "退出软件，开关记着的不动")

    def test_no_network_then_it_comes_back(self):
        self.ui.net.addresses.return_value = []
        with patch.object(self.ui, "AGAIN_S", .1):
            self.link.turn(True)
            self.until(lambda: self.link.state == "no_net")
            self.ui.net.addresses.return_value = ["127.0.0.1"]
            self.until(lambda: self.link.state == "on")

    def test_the_address_moved(self):
        with patch.object(self.ui, "LOOK_S", .1):
            self.link.turn(True)
            self.until(lambda: self.link.state == "on")
            first = self.link.service
            self.ui.net.still_here.return_value = None
            env.pump(.4)
            self.assertIs(first, self.link.service, "问不出来不算换了")
            self.ui.net.still_here.return_value = False
            self.until(lambda: self.link.service not in (None, first))
            self.assertTrue(first.stopping.is_set())
            self.ui.net.still_here.return_value = True

    def test_wifi_came_back(self):
        """Wi-Fi 断了几十秒，只剩虚拟网卡的地址，就开在那上面。Wi-Fi 回来了，那个地址也一直都在：要自己换回去。"""
        self.ui.net.addresses.return_value, self.homes.return_value = ["127.0.0.2"], frozenset({"127.0.0.2"})
        with patch.object(self.ui, "LOOK_S", .1), patch.object(self.ui.net, "real", side_effect=lambda ip: ip != "127.0.0.2"):
            self.link.turn(True)
            self.until(lambda: self.link.state == "on")
            self.assertEqual("127.0.0.2", self.link.service.address)
            first = self.link.service
            self.ui.net.addresses.return_value, self.homes.return_value = ["127.0.0.2", "127.0.0.3"], frozenset({"127.0.0.2", "127.0.0.3"})
            env.pump(.4)
            self.assertIs(first, self.link.service, "多出来的排在后面，不用换")
            self.assertEqual(("127.0.0.2", "127.0.0.3"), self.link.choices)
            self.ui.net.addresses.return_value, self.homes.return_value = ["127.0.0.1", "127.0.0.2"], frozenset({"127.0.0.1", "127.0.0.2", "127.0.0.3"})
            env.pump(.3)
            self.homes.return_value = frozenset({"127.0.0.2"})
            env.pump(.3)
            self.homes.return_value = frozenset({"127.0.0.1", "127.0.0.2"})
            self.until(lambda: self.link.service is not None and self.link.service.address == "127.0.0.1")
            first = self.link.service
            self.ui.net.addresses.return_value, self.homes.return_value = ["127.0.0.3", "127.0.0.1"], frozenset({"127.0.0.1", "127.0.0.3"})
            env.pump(.4)
            self.assertIs(first, self.link.service, "正用着的就是真网卡的，不为排在前面的换：换了要重新扫码")

    def test_turned_off_while_opening(self):
        go = threading.Event()
        self.ui.net.addresses.side_effect = lambda: go.wait(5) and ["127.0.0.1"]
        self.link.turn(True)
        self.link.turn(False)
        go.set()
        self.link._keeper.join(5)
        self.assertEqual(("off", None), (self.link.state, self.link.service))

    def test_turned_off_at_the_very_last_moment(self):
        """端口已经听上了、正要说「开着」，他关了：不能停在「开着」、服务却没了。"""
        from apmap.bsm import qr
        real, made = self.ui.Service, []
        with patch.object(self.ui, "Service", side_effect=lambda *a, **k: made.append(real(*a, **k)) or made[-1]), \
                patch.object(qr, "cached_matrix", side_effect=lambda url: self.link.turn(False)):
            self.link.turn(True)
            self.link._keeper.join(6)
        self.assertEqual(("off", None, 1), (self.link.state, self.link.service, len(made)))
        self.assertTrue(made[0].stopping.is_set())

    def test_every_port_is_taken(self):
        with patch.object(self.ui, "SAME_PORT", 2), patch.object(self.ui, "NEXT_PORTS", 2), patch.object(self.ui, "Service", side_effect=OSError("占着")), patch.object(self.ui.logger, "warning"):
            self.link.turn(True)
            self.until(lambda: self.link.state == "failed")

    def test_a_phone_knocks(self):
        """要配对的来了：提醒条上说一声，带他去那一块。答完就收。"""
        self.now()
        self.link.turn(True)
        self.until(lambda: self.link.state == "on")
        row = self.link.pairing.ask("iPhone", "192.168.1.9")
        self.link._poke()
        env.pump()
        note = self.shell.notes["phone"]
        self.assertIn(self.ui.spaced(row.code), note.line)
        self.assertEqual(("see_page", "phone"), (note.buttons[0].do, note.buttons[0].arg))
        self.assertEqual("tools", self.shell.page_with("phone"))
        self.link.pairing.refuse(row.id)
        self.link.beat()
        self.assertNotIn("phone", self.shell.notes)

    def test_a_mistake_here_never_breaks_the_window(self):
        self.now()
        self.link.turn(True)
        self.until(lambda: self.link.state == "on")
        with patch.object(self.ui, "picture", side_effect=RuntimeError("坏了")), patch.object(self.ui.logger, "exception") as said:
            for _ in range(5):
                self.shell.beat()
            self.assertEqual(1, said.call_count, "只写一次日志")

    def test_window_rebuilt(self):
        """换语言重建窗口：服务不断，新窗口接着放。"""
        self.link.turn(True)
        self.until(lambda: self.link.state == "on")
        service = self.link.service
        self.link.detach(MagicMock())
        self.assertIs(self.shell, self.link.shell, "别的窗口拆的不算")
        self.link.detach(self.shell)
        self.link.beat()
        self.assertIs(service, self.link.service)
        self.link.attach(self.shell)

    def test_off_costs_nothing(self):
        self.now()
        with patch.object(self.ui, "picture") as made:
            self.shell.beat()
            made.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class BeforeItIsDone(Linked):
    """手机上的停止一下就停。电脑已经为停止而暂停的，手机也能选接着跑。"""

    def flying(self, **more):
        from tests.test_run_to_the_end import TWO, flying
        self.on_top(flying(2, TWO, **more))

    def held(self, **more):
        self.shell.state.tracker.ask_leave("stop", time.monotonic())
        self.flying(phase="pause", leave="stop", keys_up=True, **more)

    def test_stop_never_asks(self):
        state = self.shell.state
        self.flying()
        self.assertEqual("停止", self.keys()["stop"].text)
        with patch.object(self.actions, "press_stop") as stop, patch.object(state, "hold") as hold:
            for mark in ("", "", "now"):
                self.assertEqual((True, ""), self.press("stop", mark))
                stop.assert_called_once_with(False)
                stop.reset_mock()
            self.held(risk=False)
            self.assertEqual((True, ""), self.press("stop"))
            stop.assert_called_once_with(False)
            hold.assert_not_called()

    def test_held_stop_shows_the_same_warning_and_only_one_resume(self):
        with patch.object(self.actions, "on_hold", return_value=True):
            self.held()
            state = self.shell.state
            shown = self.ui.picture(self.shell)
            self.assertEqual("pause", shown["id"])
            self.assertCountEqual([("stop", "就停在这里"), ("resume", "接着跑")], [(key["do"], key["text"]) for key in shown["keys"]])
            self.assertTrue(all(key["on"] and not key["sure"] for key in shown["keys"]))
            stay = state.view.stay
            self.assertIn("2 只", stay.line)
            self.assertIn("3 分钟", stay.title + stay.line)
            self.assertEqual(1, shown["tell"].count({"title": stay.title, "line": stay.line}))

    def test_resume_held_uses_the_protected_action(self):
        from src.kibo import kicked
        tracker = self.shell.state.tracker
        with patch.object(self.actions, "on_hold", return_value=True):
            self.held()
            seen = []
            with patch.object(self.actions, "resume_run", side_effect=lambda: seen.append(kicked._not_him) or ""):
                self.assertEqual((True, ""), self.press("resume"))
            self.assertEqual([True], seen)
            self.assertEqual("", tracker.leaving(time.monotonic()))
            self.held()
            with patch.object(self.actions, "resume_run", return_value="soon"):
                self.assertEqual((False, self.ui.t("toast.wait_a_sec")), self.press("resume"))
            tracker.ask_leave("stop", time.monotonic() - 181)
            with patch.object(self.actions, "resume_run") as resume, patch.object(self.actions, "press_stop"):
                self.assertEqual((False, self.ui.t("web.changed")), self.press("resume"))
                resume.assert_not_called()

    def test_held_resume_rechecks_permission_and_foreground(self):
        with patch.object(self.actions, "on_hold", return_value=True), patch.object(self.shell.state, "resume_held") as resume:
            self.held(risk=False)
            self.assertFalse(self.keys()["resume"].on)
            self.assertIn(self.ui.t("web.pc_risk"), self.press("resume")[1])
            self.held(where="desk")
            self.front.return_value = False
            self.assertIn(self.ui.t("web.pc_front"), self.press("resume")[1])
            with patch.object(self.ui.kicked, "held", return_value=object()):
                self.assertIn(self.ui.t("web.pc_out"), self.press("resume")[1])
            resume.assert_not_called()

    def test_an_old_resume_cannot_answer_a_new_stop(self):
        with patch.object(self.actions, "on_hold", return_value=True), patch.object(self.shell.state, "resume_held") as resume:
            self.flying(phase="pause", keys_up=True)
            ordinary = self.keys()["resume"].mark
            self.held()
            first = self.keys()["resume"].mark
            self.assertEqual((False, self.ui.t("web.changed")), self.press("resume", ordinary))
            self.assertEqual(first, self.keys()["resume"].mark)
            self.shell.state.tracker.ask_leave("stop", time.monotonic() - 1)
            self.assertEqual((False, self.ui.t("web.changed")), self.press("resume", first))
            resume.assert_not_called()

    def test_pause_question_is_still_just_a_question(self):
        type(self.task).KEYS_UP_ON_PAUSE = True
        self.flying(leave="pause")
        keys = self.keys()
        self.assertEqual(("停止", "接着跑", "还是要暂停"), (keys["stop"].text, keys["resume"].text, keys["pause"].text))
        told = self.ui.picture(self.shell)["tell"]
        self.assertIn("还有 2 只没看清", told[0]["line"])
        self.shell.state.tracker.ask_leave("pause", time.monotonic())
        with patch.object(self.actions, "resume_run") as resume:
            self.assertEqual((True, ""), self.press("resume"))
            resume.assert_not_called()
        self.assertEqual("", self.shell.state.tracker.leaving(time.monotonic()))

    def test_pause_asks_once(self):
        type(self.task).KEYS_UP_ON_PAUSE = True
        self.flying()
        with patch.object(self.actions, "pause_run") as pause, patch.object(self.shell.state, "hold", side_effect=[True, False]):
            self.assertFalse(self.press("pause")[0])
            pause.assert_not_called()
            self.assertEqual((True, ""), self.press("pause"))
            pause.assert_called_once()

    def test_going_to_look_at_the_rest(self):
        from tests.test_run_to_the_end import TWO, flying
        self.on_top(flying(2, TWO, phase="idle", ending="stopped", carry=None))
        self.assertEqual(("接着去看（2 只）", "look_rest"), (self.keys()["start"].text, self.keys()["start"].press.do))
