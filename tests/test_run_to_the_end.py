"""没跑完先别停（主人 2026-12-30）：两步写清楚，点停止、暂停先问一句，停了以后接着去看没看清的那几只。约定见 docs/spec/ui-shell.md「没跑完先别停」。"""
from dataclasses import replace
import unittest
from unittest.mock import patch

from tests.test_ui_state import NAMES, STAR, Film, facts, hunting, running
from tests.test_ui_texts import JARGON
from src.kibo.run_index import Run
from src.ui import actions, ui_state
from src.ui.ui_state import view

TWO = replace(STAR, id="q1"), replace(STAR, id="q2", x=STAR.x + 200)
BACK_LOOK, BACK_FILL = "回头看 没看清的特殊奇波", "回头看 漏掉的 第 1/3 程，从唤雷遗迹出发"
press = lambda button: button and (button.text, button.do, button.arg)


def flying(back=1, unclear=(), **more):
    """正在跑整张图。back：1 还在飞第一步，2 回头看。"""
    return running(**{**dict(back=back, returns=True, unclear=unclear, likely=len(unclear), found=0), **more})


class Words(unittest.TestCase):
    def test_two_steps_are_always_there(self):
        for back, unclear, want in (
                (1, (), (("第一步：照路线飞", "now"), ("第二步：回头补漏看的地方", "next"))),
                (1, TWO, (("第一步：照路线飞", "now"), ("第二步：回头看没看清的特殊奇波，2 只，约 2 分钟", "next"))),
                (2, TWO, (("第一步：照路线飞", "done"), ("第二步：回头看没看清的特殊奇波，还剩 2 只，约 2 分钟", "now")))):
            for phase in ("run", "pause"):
                with self.subTest(back=back, n=len(unclear), phase=phase):
                    self.assertEqual(want, tuple((one.text, one.state) for one in view(flying(back, unclear, phase=phase, keys_up=True)).stages))
        self.assertEqual("第二步：回头补漏看的地方，约 4 分钟", view(flying(2, left=4)).stages[1].text)
        self.assertEqual("第二步：回头补漏看的地方", view(flying(2, left=None)).stages[1].text, "估不出来的不写")
        for f in (running(), hunting(), flying(egg=(1, 5)), flying(flown="look", back=2, unclear=TWO), facts(returns=True)):
            self.assertEqual((), view(f).stages, "没有第二步的、已经在捡蛋的、没在跑的不摆")

    def test_unclear_ones_are_told_all_the_way(self):
        got = view(flying(1, TWO))
        self.assertEqual("看到方向、还没看清的 2 只：跑完会专门飞过去看，不用现在停。", got.unclear)
        self.assertEqual("新芽山谷 43%，大约还要 24 分钟，2 只没看清的跑完去看", got.say, "翻到别的页、缩成小条、右下角图标上也看得到")
        self.assertEqual(("", ""), (view(flying(1)).unclear, view(flying(2, TWO)).unclear), "一只都没有、已经在看了的不写")
        self.assertEqual("", view(flying(0, TWO)).unclear, "照录制的高度飞，跑完不会去看：不能说会去")
        self.assertNotIn("跑完去看", view(flying(0, TWO)).say)

    def test_the_second_step_does_not_look_like_flying_about(self):
        got = view(flying(2, TWO, doing="look", pct=99))
        self.assertEqual(("第二步：回头看没看清的特殊奇波，还剩 2 只，约 2 分钟", "路线飞完了，正在回头看", None), (got.say, got.title, got.pct))
        self.assertIn("不是乱飞", got.line)
        self.assertEqual("第二步：正在传送", view(flying(2, TWO, doing="portal")).say)
        got = view(flying(2, doing="backfill", left=4, where="desk"))
        self.assertEqual(("第二步：回头补漏看的地方，约 4 分钟", "正在回头看，先别碰鼠标键盘"), (got.say, got.title))
        self.assertIn("不是乱飞", got.line)

    def test_what_he_would_miss(self):
        def told(what="stop", **more):
            one = view(flying(leave=what, **more)).stay
            return one.title, one.line
        end = "3 分钟内不选就结束本趟。"
        self.assertEqual(("已暂停，还没跑完", "还有 2 只没看清，约 2 分钟看完。现在停就看不到了。" + end), told(back=2, unclear=TWO))
        self.assertEqual("还有 2 只没看清，飞完就去看，约 2 分钟。现在停就看不到了。" + end, told(unclear=TWO)[1])
        route = "这张图还有 2 段没飞完，大约还要 24 分钟。现在停就看不到后面的地方了。" + end
        self.assertEqual(route, told()[1])
        self.assertEqual("这张图还有 2 段没飞完。现在停就看不到后面的地方了。" + end, told(left=None)[1])
        self.assertEqual("路线还没飞完。现在停就看不到后面的地方了。" + end, told(left=None, seg=None, total=None)[1])
        self.assertEqual(route, told(hotkey_ok=False)[1], "已经暂停，不再叫他按停止键")
        self.assertEqual(route, told(back=0, unclear=TWO)[1], "跑完不会去看的，不拿它留人")
        title, line = told("pause", back=2, unclear=TWO)
        self.assertEqual(("还没跑完，先别急着暂停", "还有 2 只没看清，约 2 分钟看完。现在暂停就先看不到了。急着用电脑就按 F9。"), (title, line))
        for what, word in (("stop", "就停在这里"), ("pause", "还是要暂停")):
            got = view(flying(leave=what))
            self.assertEqual([("接着跑", "stay_on", None), (word, "leave_now", what)], [press(one) for one in got.stay.buttons])
            self.assertEqual("primary", got.stay.buttons[0].tone)
            self.assertEqual("stop_all", got.main.do, "状态条、小窗上的「停止」照旧在，再点就真停")
            self.assertEqual("stay", got.alerts[0].kind, "排最前面")
        self.assertIsNone(view(flying()).stay)

    def test_when_it_asks(self):
        asks = lambda f: ui_state.may_ask(f)
        for f in (flying(), flying(0), flying(2, TWO), flying(flown="auto"), flying(flown="look", back=2, unclear=TWO), flying(doing="dodge"), flying(doing="look", back=2, unclear=TWO), flying(catching="正在飞过去"),
                  flying(live="covered", where="desk")):
            self.assertTrue(asks(f), f)
        for why, f in dict(只剩补漏=flying(2), 捡蛋=flying(egg=(1, 5)), 捡宝箱=flying(chest=(1, 5)), 打奇波=hunting(), 去一处=flying(flown="goto"), 只去捡蛋=flying(flown="eggs"), 自己画的线=flying(flown="recorded"),
                           暂停着=flying(phase="pause"), 打开游戏=flying(phase="boot"), 数秒=flying(phase="count"), 正在停=flying(phase="stopping"), 没在跑=facts(), 只量一次=flying(testing=True),
                           重开=flying(doing="reopen"), 断了=flying(doing="rejoin"), 停着等=flying(doing="stand"), 等他动手=flying(asks="请登录"), 出事=flying(live="card"), 被挡住=flying(live="covered"),
                           认不出位置=flying(doing="locate", lost_for=31.)).items():
            self.assertFalse(asks(f), why)

    def test_stopped_half_way_says_where_they_are(self):
        done = dict(phase="idle", ending="stopped", minutes=31, carry=None, returns=True, unclear=TWO, likely=2, found=0)
        got = view(flying(**(done | dict(back=2))))
        self.assertEqual("没看清的 2 只在这里", got.then_title)
        self.assertEqual(tuple(one.place for one in TWO), got.then)
        self.assertIn("新芽山谷，唤雷遗迹传送点东边 120 米", got.then[0])
        self.assertEqual(("接着去看（2 只）", "look_rest", ("xysg",)), press(got.main))
        self.assertEqual("start_run", got.second.do)
        self.assertIn("约 2 分钟", got.small)
        self.assertIn("可能有 2 只没看清", got.line)
        got = view(flying(**(done | dict(back=1, carry=2))))
        self.assertEqual(("接着跑（从第 2 段）", "resume_run", 2), press(got.main), "没做完的是第一步，接着飞，飞完自己会去看")
        self.assertIn("飞完会自己去看", got.small)
        got = view(flying(**(done | dict(back=1))))
        self.assertEqual(("start_run", ("先去看这 2 只", "look_rest", ("xysg",))), (got.main.do, press(got.second)), "停在第 1 段的，从头跑")
        many = tuple(replace(STAR, id=str(i)) for i in range(8))
        got = view(flying(**(done | dict(back=2, unclear=many, likely=8))))
        self.assertEqual((5, "还有 4 只，地图上画着问号。"), (len(got.then), got.then[4]))
        got = view(flying(**(done | dict(back=2, returns=False))))
        self.assertNotIn("look_rest", [one.do for one in (got.main, got.second) if one], "现在的设置去不了的不给")
        self.assertTrue(got.then)
        self.assertEqual((), view(flying(**(done | dict(back=2, unclear=(), likely=0)))).then)

    def test_a_day_of_chores_still_offers_it(self):
        """从「每天刷新」跑的，停在回头看那一步：先看这几只，旁边是接着做剩下的。"""
        got = view(flying(2, TWO, phase="idle", ending="stopped", daily=("新芽山谷", "run", "egg"), rest="捡蛋", carry=None))
        self.assertEqual(("look_rest", "do_daily"), (got.main.do, got.second.do))

    def test_the_first_time_he_is_told(self):
        for where in ("back", "desk"):
            lines = view(facts(where=where, ran_before=False, returns=True, setup=frozenset({"where", "game", "risk"}))).then
            self.assertTrue(any("飞回去看没看清的" in line and "全程约 45 分钟" in line for line in lines), lines)
            lines = view(facts(where=where, ran_before=False, returns=True, spent=(), setup=frozenset({"where", "game", "risk"}))).then
            self.assertTrue(any("飞回去看没看清的" in line for line in lines))
            self.assertFalse(any("分钟" in line for line in lines), "估不出来的不写")
            lines = view(facts(where=where, ran_before=False, setup=frozenset({"where", "game", "risk"}))).then
            self.assertFalse(any("飞回去" in line for line in lines), "照录制飞的不会回去")

    def test_only_looking(self):
        got = view(flying(2, TWO, flown="look", pct=None, seg=None, total=None, next=None, left=2, left_sure=False, doing="look"))
        self.assertEqual(("回头看没看清的特殊奇波，还剩 2 只，约 2 分钟", "正在回头看没看清的特殊奇波", "2 分钟"), (got.say, got.title, got.numbers[0].value))
        got = view(flying(2, TWO, flown="look", phase="idle", ending="stopped", seg=None, total=None, carry=None, returns=True, minutes=1))
        self.assertEqual(("接着去看（2 只）", "look_rest", ("xysg",)), press(got.main))

    def test_trouble_while_only_looking(self):
        """只去看那几只的一趟出了事：弄好以后接着去看，不是把整张图从头跑一遍。"""
        more = dict(flown="look", phase="idle", seg=None, total=None, carry=None)
        self.assertEqual(("look_rest", ("xysg",)), press(view(flying(2, TWO, ending="help:hungry", **more)).main)[1:])
        self.assertEqual(("reconnect", ("look", "xysg")), press(view(flying(2, TWO, ending="help:desk", **more)).main)[1:])

    def test_carrying_on_does_not_go_back_to_the_other_map(self):
        """停在第二张图上的，「接着跑」只飞这一张，前面那张上没看清的它不会去：不能说会，旁边给「先去看」。"""
        there = tuple(replace(one, region="fls") for one in TWO)
        done = dict(phase="idle", ending="stopped", minutes=31, returns=True, found=0, maps=("xysg", "fls"), seg=2, total=5, choice="两图都跑")
        got = view(flying(1, TWO, carry=2, **done))
        self.assertEqual(("resume_run", ("先去看这 2 只", "look_rest", ("xysg",))), (got.main.do, press(got.second)))
        self.assertNotIn("自己去看", got.small)
        self.assertIn("看完再", got.small)
        self.assertEqual("start_run", view(flying(1, there, carry=2, **done)).second.do, "都在停下的这张图上的，接着跑自己会去看")
        got = view(flying(1, TWO, carry=None, daily=("两图都跑", "run", "egg"), rest="跑图、捡蛋", **done))
        self.assertEqual(("do_daily", "look_rest"), (got.main.do, got.second.do))

    def test_what_comes_after_the_look(self):
        """看完那几只还要补漏的，不能说「看完就跑完了」：接着又飞二十分钟，他当是乱飞。"""
        self.assertNotIn("看完就跑完了", view(flying(2, TWO, doing="look")).line)
        self.assertIn("再补漏看的地方", view(flying(2, TWO, doing="look")).line)
        self.assertIn("看完就跑完了", view(flying(2, TWO, doing="look", fills=False)).line)

    def test_after_looking_the_stopped_run_can_go_on(self):
        """先去看完那几只，上次停下的那一趟还接得上，大按钮不是从头再跑。"""
        run = Run("20261222_090000", "2026-12-22", "2026-12-22 09:00:00", "2026-12-22 09:20:00", choice="新芽山谷", regions=("xysg",), seg=2, total=3, ended="stopped")
        got = view(facts(ending="done", flown="look", maps=("xysg",), minutes=3, before=run, last=replace(run, route="look", whole=False)))
        self.assertEqual(("resume_run", 2), (got.main.do, got.main.arg))

    def test_plain_words(self):
        """玩家看得到的地方没有「补飞」，也没有别的行话。"""
        for f in (flying(), flying(1, TWO), flying(2, TWO, doing="look"), flying(2, doing="backfill"), flying(2, TWO, leave="stop"), flying(2, TWO, phase="idle", ending="stopped", carry=None)):
            got = view(f)
            said = " ".join((got.say, got.title, got.line, got.small, got.unclear, *got.then, *(one.text for one in got.stages), *(got.stay and (got.stay.title, got.stay.line) or ())))
            self.assertEqual([], [word for word in JARGON if word in said], said)


class Told(Film):
    """从任务的样子到界面上的话。"""

    def setUp(self):
        super().setUp()
        self.quiet = dict(fill=20., returns=True, route="default", choice="新芽山谷", stopped_at=None)
        self.fill = dict(overall="新芽山谷 第 3/3 段 · 点 1/1", plan=(50, 60, 1), counts={1: 50, 2: 60, 3: 0})

    def seen(self, *ones):
        return dict(maybes=tuple((one, 5.) for one in ones))

    def test_a_whole_run(self):
        self.start(**self.quiet)
        self.fly(1, 5)
        self.assertEqual((1, ()), (self.facts.back, self.facts.unclear))
        self.fly(2, 5, **self.seen(*TWO, replace(STAR, id="别处", region="fls")))
        self.assertEqual((1, TWO), (self.facts.back, self.facts.unclear), "没跑的那张图，这一趟不会去看")
        self.fly(3, 39, 600)
        self.next(3, progress=BACK_LOOK, **self.fill)
        self.assertEqual((2, 2, "look"), (self.facts.back, len(self.facts.unclear), self.facts.doing))
        self.assertGreaterEqual(self.facts.left, 2, "还剩两只，不能写「不到 1 分钟」")
        self.next(70, tried=(("q1", True),))
        self.assertEqual([TWO[1]], list(self.facts.unclear), "飞到跟前看过的不再算")
        self.next(5, tried=(("q1", True), ("q2", False)), progress=BACK_FILL)
        self.assertEqual(((), "backfill"), (self.facts.unclear, self.facts.doing), "去过、没飞到的，这一趟也不会再去")
        self.next(stopped_at=self.raw.clock + .1)
        self.finish()
        self.assertEqual([TWO[1]], list(self.facts.unclear), "停了以后说的是真没看清的：没飞到的算")

    def test_settings_that_never_go_back(self):
        """照录制的高度飞的，跑完不回头看：不能写有第二步。"""
        self.start(**(self.quiet | dict(returns=False)))
        self.fly(1, 5, **self.seen(*TWO))
        self.assertEqual((0, ()), (self.facts.back, self.view.stages))

    def test_stopped_while_looking(self):
        """回头看的时候停的：留着那几只在哪，接着去看；不跟着三十秒收掉。看清了、过了凌晨四点就没有了。"""
        self.start(**self.quiet)
        self.fly(1, 0)
        self.fly(3, 39, 1740)
        self.next(30, progress=BACK_LOOK, **self.fill, **self.seen(*TWO))
        self.next(stopped_at=self.raw.clock + .1)
        told = "没跑完（中途停止了）：新芽山谷，用时 30 分钟，3/3 段到了终点，这趟没发现特殊奇波，可能还有 2 只没看清。去「地图」看位置。"
        self.finish(told)
        for wait in (1, 600):
            got = self.next(wait, tried=())
            self.assertEqual(("stopped", ("接着去看（2 只）", "look_rest", ("xysg",)), 2), (got.id, press(got.main), len(got.then)))
        self.assertEqual(("done", "xysg"), (self.index.last().ended, self.index.last().regions[0]))
        self.assertEqual(1, len(self.next(5, **self.seen(TWO[0])).then), "另一只看清了")
        self.assertEqual("ready", self.next(5, maybes=()).id)

    def test_stopped_on_the_way(self):
        self.start(**self.quiet)
        self.fly(1, 49)
        self.fly(2, 20, **self.seen(*TWO))
        self.next(stopped_at=self.raw.clock + .1)
        got = self.finish("没跑完（中途停止了）：新芽山谷，用时 9 分钟，1/2 段到了终点，这趟没发现特殊奇波，可能还有 2 只没看清。")
        self.assertEqual((("接着跑（从第 2 段）", "resume_run", 2), 2), (press(got.main), len(got.then)))
        self.assertEqual("stopped", self.next(600).id)

    def test_only_looking_is_not_a_run_of_the_map(self):
        """只去看那几只的一趟：不动这张图飞到第几段了，不拿去估时间。"""
        self.start(**(self.quiet | dict(route="look", fill=0.)), **self.seen(*TWO))
        self.assertEqual("boot", self.view.id)
        self.next(5, progress=BACK_LOOK)
        self.assertEqual((2, 2, 2, "look"), (self.facts.back, len(self.facts.unclear), self.facts.left, self.facts.flown))
        got = self.finish("跑完了：新芽山谷，回头看没看清的特殊奇波，用时 3 分钟，这趟没发现特殊奇波。")
        self.assertEqual("done", got.id)
        run = self.index.last()
        self.assertEqual(("look", False, "done"), (run.route, run.whole, run.ended))
        self.assertIsNone(self.index.last_map())
        self.assertFalse(self.facts.done_today)

    def test_only_looking_stopped_before_it_took_off(self):
        """点了「接着去看」又在起飞以前停了：那几只还没看，按钮还得在，不能只剩从头跑。"""
        self.start(**(self.quiet | dict(route="look", fill=0.)), **self.seen(*TWO))
        self.next(5, stopped_at=self.raw.clock + .1)
        self.finish()
        for wait in (1, 600):
            got = self.next(wait, route="default")
            self.assertEqual(("stopped", ("接着去看（2 只）", "look_rest", ("xysg",))), (got.id, press(got.main)))

    def test_asking_on_his_own_desktop(self):
        """用自己的桌面跑的，要点「停止」总得先切出来：三秒以后写成「你切出来了」，那一句照样问得出、留得住。"""
        self.start(**self.quiet, back=False)
        self.fly(1, 5)
        self.next(1, front=False, ours=True, log="游戏不在前台：等你切回去")
        self.assertTrue(ui_state.may_ask(self.facts))
        self.next(5)
        self.assertEqual("away", self.view.id)
        self.assertTrue(ui_state.may_ask(self.facts))
        self.tracker.ask_leave("stop", self.raw.clock)
        for wait in (1, 5, 16):
            self.assertIsNotNone(self.next(wait, paused=True, whose="him", keys_up=True).stay)
            self.assertEqual("pause", self.view.id)

    def test_only_the_pause_question_expires_by_itself(self):
        self.start(**self.quiet)
        self.fly(1, 5)
        self.tracker.ask_leave("pause", self.raw.clock)
        self.assertEqual("pause", self.next(5).stay and self.facts.leave)
        self.assertEqual("run", self.view.id)
        self.next(11)
        self.assertEqual("", self.facts.leave, "放着不理，当他选了接着跑")
        self.tracker.ask_leave("pause", self.raw.clock)
        self.next(1)
        self.tracker.stay_on()
        self.assertEqual("", self.next(1) and self.facts.leave)
        self.tracker.ask_leave("stop", self.raw.clock)
        self.next(1, status="游戏掉线，正在重开游戏")
        self.assertEqual("", self.next(3) and self.facts.leave, "这时出了事，不留着那一条")
        self.next(1, status="")
        self.next(stopped_at=self.raw.clock + .1)
        self.assertEqual(("", "stopping"), (self.facts.leave, self.facts.phase), "停止键按下去，那一条马上没了")


class Gate(unittest.TestCase):
    """UiState.hold：该不该先问。真的钟换成假的。"""

    def setUp(self):
        self.clock = 1000.
        self.enterContext(patch.object(ui_state.time, "monotonic", lambda: self.clock))
        self.state = ui_state.UiState(read=lambda: None, index=ui_state.RunIndex("nowhere"))
        self.state.tick = lambda: None
        self.tracker = self.state.tracker
        self.pause = self.enterContext(patch.object(ui_state.actions, "pause_run"))
        self.held = self.enterContext(patch.object(ui_state.actions, "on_hold", return_value=True))

    def ask(self, what="stop", **more):
        self.state.facts = replace(flying(**more), leave=self.tracker.leaving(self.clock))
        return self.state.hold(what)

    def test_the_first_press_asks_and_the_second_goes(self):
        self.assertTrue(self.ask())
        self.pause.assert_called_once_with()
        self.clock += .2
        self.assertFalse(self.ask(), "连点第二下也真停")
        self.clock += 5
        self.assertTrue(self.ask("pause"), "停过、又开的，从头问")
        self.clock += 1
        self.assertFalse(self.ask("stop"), "问的是暂停，他又点了停止：不再问第二遍")

    def test_no_automatic_continue(self):
        self.assertTrue(self.ask())
        self.clock += 16
        self.assertFalse(self.ask())
        self.pause.assert_called_once_with()

    def test_pause_failure_must_stop(self):
        self.held.return_value = False
        self.assertFalse(self.ask())
        self.pause.side_effect = RuntimeError()
        self.assertFalse(self.ask())
        self.assertFalse(self.tracker.leaving(self.clock))

    def test_nothing_to_lose_goes_at_once(self):
        for more in (dict(back=2), dict(phase="pause"), dict(live="card"), dict(flown="hunt")):
            self.assertFalse(self.ask(**more), more)


class Going(unittest.TestCase):
    def test_what_it_borrows(self):
        """只去看那几只：照整图那样飞，一段都不飞，补漏也不补；都只借这一趟。"""
        with patch.object(actions, "_unsettled", return_value=False), patch.object(actions, "_unasked", return_value=False), patch.object(actions, "_start", return_value="") as start:
            self.assertEqual("", actions.look_rest(("xysg",)))
            self.assertEqual({actions.SOURCE: actions.WHOLE, actions.MAP: "新芽山谷", actions.LOOKS: True, actions.REFILL: 0}, start.call_args.args[2])
            actions.look_rest(("xysg", "fls"), ticket="票")
            self.assertEqual(("两图都跑", "票"), (start.call_args.args[2][actions.MAP], start.call_args.kwargs["ticket"]))
            self.assertEqual("", actions.press(ui_state.Button("", "look_rest", ("fls",))))
            self.assertEqual("弗利斯城邦", start.call_args.args[2][actions.MAP])
        with patch.object(actions, "_unsettled", return_value=False), patch.object(actions, "_unasked", return_value=True), patch.object(actions, "_start") as start:
            self.assertEqual("cards", actions.look_rest(("xysg",)), "路上会去抓的，照样先看用卡的清单")
            start.assert_not_called()

    def test_his_own_route_is_not_asked_about(self):
        """路线是软件借好的。拿他自己选的那条去问，外壳那边列出来是空的，马上又收起来：按钮怎么点都没反应。"""
        with patch.object(actions, "_refusal", return_value=""), patch.object(actions, "restore_map"), patch.object(actions, "just_started", return_value=False), \
                patch.object(actions, "to_ask", lambda own=True: (("某一行",) if own else (), "")), patch.object(actions, "_unasked", return_value=False), patch.object(actions, "_start", return_value="") as start:
            self.assertEqual("", actions.look_rest(("xysg",)))
            start.assert_called_once()

    def test_the_names_match_the_task(self):
        from src.kibo.run_summary import BACK, UNCLEAR
        from src.tasks import KiboRouteTask as module
        self.assertEqual((module.LOOKS_ONLY, ui_state.FILLING), (actions.LOOKS, BACK))
        self.assertIn(UNCLEAR, BACK_LOOK)
        self.assertTrue(set(NAMES) <= set(ui_state.MAPS))


if __name__ == "__main__":
    unittest.main()
