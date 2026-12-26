"""新手头一趟该说什么：第 2 步、用自己的桌面（游戏没开、切出来、量镜头、等超时）、跑完、停下来的缘故、第 3 步的那张卡。"""
from dataclasses import replace
from tempfile import TemporaryDirectory
import unittest

from src.kibo.run_index import BOTH, RunIndex
from src.ui import ui_state
from src.ui.texts import TEXTS, t
from src.ui.ui_state import Found, Raw, view
from tests.test_ui_state import DONE, HALTED, HUNGRY, NOW, STAR, Film, facts, kinds, last, over, running

DESK = dict(where="desk", link="none", located=False, region=None)
AWAY = "游戏不在前台：已松开前进键，切回游戏后自动继续"
STUCK = "跑图已经 180 秒没有任何进展，已自动松开按键并停止。"
RATES = ("游戏里的镜头设置和上次量的时候不一样了，重新量一下，十来秒", "第一次用这个号，先花十来秒量一下镜头转得多快", "停在空中量一下镜头转得多快，十来秒",
         "转向和量的时候对不上了，重新量一下镜头转得多快，十来秒", "放平了几次镜头还是偏，重新量一下镜头转得多快，十来秒")


def told(got) -> str:
    """这一屏上写着的每一句。"""
    return " ".join(filter(None, (got.say, got.title, got.line, got.small, got.notify, *(words for _ok, words in got.ticks), *got.then,
                                  *(press.text for press in (got.main, got.second, got.extra) if press is not None))))


class OpenTests(unittest.TestCase):
    """用自己的桌面、游戏没开：软件不替他开，话要说实在。"""

    def test_nothing_says_it_opens_by_itself(self):
        screens = {"ready": facts(**DESK), "resume": facts(last=last(), **DESK), "count": facts(phase="count", count=5, **DESK),
                   "boot": facts(phase="boot", **(DESK | dict(link="linking"))), "unopened": facts(ending="unopened", **DESK)}
        for name, f in screens.items():
            for looked in (False, True):
                with self.subTest(name, looked=looked):
                    got = view(replace(f, looked=looked))
                    self.assertEqual(name, got.id)
                    for lie in ("会自己打开", "不用管它", "3 分钟后", "马上归软件", "软件试了一次"):
                        self.assertNotIn(lie, told(got))
                    self.assertNotIn(got.main.do, ("start_run", "resume_run"))

    def test_look_first_then_a_way_round(self):
        """大按钮是「看一眼」；看过还没看到，才多出「直接开始」，给软件认错窗口的人留条路。"""
        for f, go in ((facts(**DESK), ("start_run", None)), (facts(last=last(), **DESK), ("resume_run", 2)), (facts(ending="unopened", **DESK), ("start_run", None)),
                      (facts(ending="unopened", flown="goto", **DESK), ("go_again", None)), (facts(ending="unopened", flown="eggs", picking="弗利斯城邦", **DESK), ("fetch_eggs", "弗利斯城邦"))):
            with self.subTest(f.ending or "ready", go=go):
                got = view(f)
                self.assertEqual(("ring", "look_game", "primary", None), (got.dot, got.main.do, got.main.tone, got.second))
                got = view(replace(f, looked=True))
                self.assertEqual((t("state.open.still"), "look_game"), (got.line, got.main.do))
                self.assertEqual(("直接开始", *go, "plain"), (got.second.text, got.second.do, got.second.arg, got.second.tone))
        self.assertIn((False, "游戏没开，要你自己打开"), view(facts(**DESK)).ticks)

    def test_window_there_but_not_walking_yet(self):
        loading = facts(**(DESK | dict(link="on", looking=True, lost_for=5.)))
        got = view(loading)
        self.assertEqual((t("state.open.world_title"), t("state.open.world_line"), "start_run", "plain"), (got.title, got.line, got.main.do, got.main.tone))
        for more in (dict(looking=False), dict(lost_for=4.), dict(where="back")):
            with self.subTest(more):
                got = view(replace(loading, **more))
                self.assertEqual("准备好了，可以开始", got.title)
                self.assertIn((False, "还没认出你在哪，开始以后会再认"), got.ticks)
        self.assertEqual("resume_run", view(replace(loading, last=last())).main.do)

    def test_the_picture_has_the_wrong_size(self):
        """窗口选得和屏幕一样大，画面被压成 2560×1362：原来一直写「没认出你在哪」，叫他关菜单，怎么做都没用（2026-12-24 实机）。"""
        odd = facts(**(DESK | dict(link="on", looking=True, lost_for=1., fit=((2560, 1362), (1920, 1080), True))))
        got = view(odd)
        self.assertEqual(("画面大小不对，点开始会帮你改", "start_run", "primary"), (got.title, got.main.do, got.main.tone))
        self.assertIn("2560×1362", got.line)
        self.assertIn("改成 1920×1080", got.line)
        self.assertIn((False, "游戏画面是 2560×1362，开始时会改成 1920×1080"), got.ticks)
        self.assertNotIn("认出你在哪，", got.line)
        self.assertIn("改成 1920×1080", view(replace(odd, ran_before=False, setup=frozenset({"where"}))).seen)
        full = view(replace(odd, fit=((2560, 1600), (1920, 1080), False)))
        self.assertEqual("先改一下游戏画面的大小", full.title)
        self.assertIn("「分辨率」选「1920×1080」", full.line)
        for fine in (dict(located=True, region="xysg"), dict(fit=None), dict(where="back", fit=None)):
            self.assertNotIn("1362", str(view(replace(odd, **fine))))

    def test_the_other_way_is_word_for_word_as_before(self):
        got = view(facts(link="none", located=False, region=None))
        self.assertIn("会自己打开游戏，大约 3 分钟后起飞。", got.small)
        self.assertEqual("5 秒后开始，先别碰鼠标键盘", view(facts(phase="count", count=5, link="none")).say)
        self.assertEqual("正在打开游戏", view(facts(phase="boot", link="linking")).title)


class DoneTests(unittest.TestCase):
    """跑完了说下一步。"""

    def done(self, **more):
        return view(over("done", **(dict(found=0, carry=None, reached=(3, 3), missed=0, choice="新芽山谷", done_today=frozenset({"xysg"})) | more)))

    def test_found_some(self):
        first = self.done(found=2, today=2, teach=True)
        self.assertEqual(("看这 2 只", "see_found", 3), (first.main.text, first.main.do, len(first.then)))
        self.assertIn("去这里", first.then[1])
        for more in (dict(teach=False), dict(teach=True, on_found="catch")):
            with self.subTest(more):
                got = self.done(found=2, today=2, **more)
                self.assertEqual(((), t("state.done.renew")), (got.then, got.small))

    def test_nothing_new_but_some_earlier_today(self):
        """同一天第二趟，图上明明标着 3 只：不能说「没遇到」。"""
        got = self.done(today=3)
        self.assertEqual(("跑完了，没有新的", "今天前面找到的 3 只，都还在「发现」里。", "看今天的 3 只", "see_today"), (got.title, got.small, got.main.text, got.main.do))
        self.assertNotIn("没遇到", told(got))
        self.assertIn("没有新的", got.notify)

    def test_none_at_all(self):
        got = self.done()
        self.assertEqual(("跑完了，这趟没遇到特殊奇波", t("state.done.none")), (got.title, got.small))
        self.assertEqual(("换弗利斯城邦跑", "pick_map", "弗利斯城邦"), (got.main.text, got.main.do, got.main.arg))
        self.assertEqual(("start_run", "plain"), (got.second.do, got.second.tone))
        self.assertIn("没遇到特殊奇波", got.notify)
        self.assertEqual(t("state.done.none_short"), self.done(none_told=True).small)

    def test_none_and_both_maps_done(self):
        got = self.done(done_today=frozenset({"xysg", "fls"}))
        self.assertEqual(("start_run", "plain", None, t("state.done.all")), (got.main.do, got.main.tone, got.second, got.small))

    def test_none_and_the_map_not_finished(self):
        got = self.done(done_today=frozenset(), reached=(2, 3), missed=3)
        self.assertEqual(("start_run", "primary"), (got.main.do, got.main.tone))
        self.assertTrue(got.small.startswith(t("state.done.none_part")))

    def test_no_other_map_left_to_change_to(self):
        """没整张跑完、又没有另一张可换：不能还写「换一张图更划算」，漏了的也不能劝他别再跑。"""
        for more in (dict(choice=BOTH, maps=("xysg", "fls"), done_today=frozenset()), dict(choice=BOTH, maps=("xysg", "fls"), done_today=frozenset({"xysg"})), dict(maps=("xysg",), done_today=frozenset({"fls"}))):
            for reached in ((2, 3), (3, 3)):
                for before in (False, True):
                    with self.subTest(more, reached=reached, before=before):
                        got = self.done(reached=reached, none_told=before, **more)
                        self.assertNotIn("换一张图", told(got))
                        self.assertNotIn("再跑一趟，", told(got))
                        self.assertEqual((t("state.done.none_part") if reached == (2, 3) else "") + t("state.done.none_here"), got.small)
                        self.assertEqual(("start_run", "primary"), (got.main.do, got.main.tone))

    def test_own_line_does_not_talk_about_another_map(self):
        got = self.done(flown="mine", route="mine")
        self.assertNotIn("换一张图", told(got))
        self.assertNotIn("pick_map", (got.main.do, got.second and got.second.do))

    def test_the_other_places_say_the_same(self):
        for f, words in ((over("stopped", found=0), "没遇到特殊奇波"), (over("stopped", found=0, today=1), "没有新的"), (over("help:hungry", found=0), "没遇到特殊奇波"),
                         (over("stopped", found=0, leftover="新芽山谷", eggs=3), "没遇到特殊奇波")):
            with self.subTest(words, ending=f.ending):
                self.assertIn(words, told(view(f)))
        self.assertEqual("没有新的", ui_state.new_words(0), "说的是以前，不知道那天的，不改")


class FirstStepTests(unittest.TestCase):
    NEW = dict(ran_before=False, risk=False, setup=frozenset({"where"}))

    def test_step_two_says_how_the_map_looks(self):
        for more, ok, said in ((dict(), True, "认出你在新芽山谷，小地图对了。"), (dict(region="home_1"), True, "认出你在哪了，小地图对了。"),
                               (DESK, False, t("first.game_nogame") + t("first.game_screen")), (DESK | dict(link="on"), False, t("first.game_look")),
                               (DESK | dict(where="back"), False, t("first.game_nogame"))):
            with self.subTest(more):
                got = view(facts(**(self.NEW | dict(where="desk") | more)))
                self.assertEqual([None, ok, None], [one for one, _words in got.ticks], "看不出来的画小圆点，不画成没做")
                self.assertIn("空中骑乘快捷操作", got.ticks[0][1])
                self.assertEqual(said, got.seen)

    def test_step_three_tells_what_happens_next(self):
        third = self.NEW | dict(setup=frozenset({"where", "game"}))
        got = view(facts(**(third | dict(where="desk"))))
        self.assertEqual((t("start.then"), 5, "ask"), (got.then_title, len(got.then), got.try_key))
        self.assertIn("F9", got.then[3])
        self.assertEqual("ok", view(facts(**(third | dict(where="desk", key_tried="F9")))).try_key)
        self.assertEqual("ask", view(facts(**(third | dict(where="desk", key_tried="F9", hotkey="F10")))).try_key, "后来换了键的，新的那个没试过")
        busy = view(facts(**(third | dict(where="desk", hotkey_ok=False, key_tried="F9"))))
        self.assertEqual("busy", busy.try_key)
        self.assertNotIn("F9", " ".join(busy.then), "按不了的键不教他按")
        self.assertEqual("busy", view(facts(**(third | dict(where="desk", hotkey="")))).try_key)
        self.assertEqual((4, "ask"), (len(view(facts(**third)).then), view(facts(**third)).try_key))
        self.assertEqual("", view(facts(**(third | dict(hotkey="")))).try_key, "在后台跑，没有停止键也行")

    def test_the_card_stays_until_he_has_run_once(self):
        ready = self.NEW | dict(setup=frozenset({"where", "game", "risk"}), risk=True, where="desk")
        self.assertEqual(("ready", 5), (view(facts(**ready)).id, len(view(facts(**ready)).then)))
        self.assertEqual(((), ""), (view(facts(where="desk")).then, view(facts(where="desk")).try_key))


class WaitTests(Film):
    """快放：自己的桌面。"""

    def setUp(self):
        super().setUp()
        self.next(back=False)

    def away(self, seconds=3.5, **more):
        """切出去了，过了这么久。"""
        self.next(log=AWAY, front=False, **more)
        return self.next(seconds)

    def test_switched_out_is_not_trouble(self):
        self.start()
        self.fly(1, 5)
        self.assertEqual("run", self.next(log=AWAY, front=False).id, "看一眼就回来的不吵")
        got = self.next(3)
        self.assertEqual(("away", "pause", "text"), (got.id, got.dot, got.tone))
        self.assertEqual(("stop_all", "切到游戏", "go_game"), (got.main.do, got.second.text, got.second.do))
        self.assertEqual(self.facts.pct, got.pct)
        self.assertNotIn("help", kinds(got))
        self.assertEqual("run", self.next(front=True).id, "切回去以后任务不写日志，还是那一句：看窗口在不在最前面")

    def test_told_once_after_a_minute(self):
        for ours, want in ((True, [False, False]), (False, [False, True])):
            with self.subTest(ours=ours):
                self.setUp()
                self.start()
                self.fly(1, 5)
                self.tracker.turned = False
                self.away(58.5, ours=ours)
                seen = [self.tracker.turned]
                self.next(2)
                self.assertEqual(want, seen + [self.tracker.turned])
                self.assertEqual(t("state.away.notify"), self.view.notify)
                self.tracker.turned = False
                self.next(30, ours=False)
                self.assertFalse(self.tracker.turned)
        self.next(front=True)
        self.assertFalse(self.tracker.turned)

    def test_stopping_while_away_is_stopping(self):
        self.start()
        self.fly(1, 5)
        self.away()
        self.assertEqual("stopping", self.next(stopped_at=self.raw.clock + .2).id)

    def test_before_take_off_too(self):
        """头一次量镜头的时候切出去，还没报过进度。"""
        self.start()
        self.assertEqual("away", self.away().id)

    def test_paused_while_away_is_paused(self):
        """暂停着切回去不会自己接着跑，看门狗也不数时间：不能写「它自己接着跑」「最多等 3 分钟」，要一直点得到「接着跑」。最小化游戏的时候，框架自己就会暂停。"""
        for flying in (True, False):
            with self.subTest(flying=flying):
                self.setUp()
                self.start()
                if flying:
                    self.fly(1, 5)
                self.assertEqual("away", self.away().id)
                steps = dict(paused=True), dict(seconds=5), dict(seconds=300), dict(front=True), dict(seconds=3), dict(front=False), dict(seconds=300)
                for step in steps:
                    got = self.next(**step)
                    self.assertEqual(("pause", "resume_run", ""), (got.id, got.main.do, self.facts.live), step)
                self.assertEqual("count", self.next(count=3).id)
                self.tracker.turned = False
                self.assertEqual("run" if flying else "boot", self.next(count=0, paused=False).id, "时间从接着跑的那一刻重新算")
                self.assertEqual("away", self.next(3).id)
                self.assertFalse(self.tracker.turned, "看门狗也是从头数的，这时弹「再过 2 分钟」就早了")

    def test_waited_too_long(self):
        self.start()
        self.fly(1, 49)
        self.fly(2, 5)
        self.away(178)
        self.raw = replace(self.raw, log=STUCK)
        got = self.finish(STUCK)
        self.assertEqual(("left", "stopped", "等了你 3 分钟，先停下了", "text"), (self.facts.ending, got.id, got.title, got.tone))
        self.assertEqual(("接着跑（从第 2 段）", "resume_run", 2), (got.main.text, got.main.do, got.main.arg))
        self.assertEqual(("stopped", "left"), (self.index.last().ended, self.index.last().why))
        got = self.next(31)
        self.assertEqual("resume", got.id)
        self.assertIn("你切出去太久", got.line)

    def test_really_stuck_is_still_stuck(self):
        self.start()
        self.fly(1, 5)
        self.away()
        self.next(front=True)
        self.assertEqual("help:stuck", (self.finish(STUCK), self.facts.ending)[1])
        self.assertEqual(("see_guide", "game", "再看一遍游戏里的设置"), (self.view.extra.do, self.view.extra.arg, self.view.extra.text))

    def test_covered_in_the_back_is_as_before(self):
        self.next(back=True)
        self.start()
        self.fly(1, 5)
        self.away()
        self.assertEqual(("help", "covered"), (self.view.id, self.view.case))
        self.assertIsNone(self.view.extra)

    def test_the_game_never_came(self):
        self.next(game=False, here=None)
        self.next(pending=True)
        self.assertEqual("等你打开游戏", self.view.title)
        self.tracker.note(self.raw.clock, "启动超时!", failed=True)
        got = self.finish()
        self.assertEqual(("unopened", "ring", "look_game"), (got.id, got.dot, got.main.do))
        self.assertTrue(self.tracker.turned)
        self.tracker.looked = True
        self.assertIsNotNone(self.next().second)
        self.assertEqual("ready", self.next(game=True, here=(1, 1)).id, "看到游戏了，这一屏自己会换")
        self.assertEqual((False, "ready"), (self.facts.looked, self.next(game=False, here=None).id))

    def test_no_idea_where_the_game_is(self):
        """从没认到过游戏的，框架当场就说开不了，没有等两分钟；也不是「没找到游戏」那种要红着写的事。"""
        self.next(game=False, here=None)
        self.next(pending=True)
        self.tracker.note(self.raw.clock, "无法启动游戏, 请手动打开游戏", failed=True)
        got = self.finish()
        self.assertEqual(("unopened", "ring", "text", "look_game"), (got.id, got.dot, got.tone, got.main.do))
        self.assertEqual((t("state.open.say"), t("state.open.line")), (got.title, got.line))
        self.assertNotIn("两分钟", told(got))

    def test_the_game_never_came_in_the_back(self):
        self.next(back=True, game=False, here=None)
        self.next(pending=True)
        self.tracker.note(self.raw.clock, "启动超时!", failed=True)
        self.finish()
        self.assertEqual("help:manual", self.facts.ending)

    def test_measuring_the_camera(self):
        for flying in (False, True):
            for log in RATES:
                with self.subTest(log, flying=flying):
                    self.setUp()
                    self.start()
                    if flying:
                        self.fly(1, 5)
                    got = self.next(3, log=log)
                    self.assertEqual(("rates", t("state.self.rates_line")), (self.facts.doing, got.line))
                    self.assertIn("正在量镜头", got.title + got.say)
        from src.kibo import camera_rate
        for log in (camera_rate.POOR, "镜头量好了，转一圈 5.2 秒", "镜头有没有放平没看准，过十来秒再放一次"):
            with self.subTest(log):
                self.next(3, log=log)
                self.assertNotEqual("rates", self.facts.doing)

    def test_the_real_reason_if_he_can_read_it(self):
        """归不出是哪一种的：英文报错、整句总结、状态不抄；任务说过的一句中文，抄。"""
        for said, want in ((("list index out of range",), ""), ((HUNGRY.replace("发现特殊奇波 1 只，", ""),), ""), (("发现特殊奇波 @ (4351, 1160)，已记录",), ""),
                           (("前面有一扇门打不开\n第二行", "list index out of range"), "前面有一扇门打不开")):
            with self.subTest(said):
                self.setUp()
                self.start()
                self.next(status="正在飞")
                for text in said:
                    self.say(text)
                self.finish()
                self.assertEqual("help:other", self.facts.ending)
                self.assertEqual(t("case.other.raw", why=want) if want else t("case.other.line"), self.view.line)

    def test_what_was_found_today(self):
        self.next(finds=(STAR,), seen_day="2026-12-22")
        self.assertEqual(1, self.facts.today)
        self.whole()
        self.assertEqual(("done", 0, 1), (self.finish().id, self.facts.found, self.facts.today))
        self.assertEqual("see_today", self.view.main.do)

    def test_told_before_is_as_of_the_start(self):
        """头一回跑完一只都没有的长说明：看着的时候不许自己变短。"""
        self.whole()
        self.assertEqual(t("state.done.none"), self.finish().small)
        self.assertEqual(t("state.done.none"), self.next(none_told=True).small)


class KeepTests(unittest.TestCase):
    def state(self, ran_before, **data):
        index = RunIndex(self.enterContext(TemporaryDirectory()))
        index.ran_before = ran_before
        prefs = ui_state._Memory()
        prefs.data.update(data)
        self.raw = Raw(1000., NOW, risk=True, choice="新芽山谷", hotkey="F9", game=True, here=(1, 1), region="xysg")
        self.told = []
        made = ui_state.UiState(prefs=prefs, index=index, read=lambda: self.raw)
        made.notice.connect(self.told.append)
        return made

    def test_people_who_ran_before_have_seen_it(self):
        one = self.state(True)
        one.old_hands()
        self.assertIs(True, one.prefs.data["seen"]["none_told"])
        one = self.state(True, newbie={"list": True}, seen={"tip_map": 1})
        one.old_hands()
        self.assertEqual({"tip_map": 1}, one.prefs.data["seen"], "装上以后才头一次跑的，还是新用户")
        one = self.state(False)
        one.old_hands()
        self.assertNotIn("seen", one.prefs.data)

    def test_saying_it_once_is_enough(self):
        from src.ui.ui_state import _Trip
        one = self.state(False, seen={"tip_map": 1})
        one.tick()
        one.tracker.over = _Trip(900., NOW, self.raw, frozenset(), ending="done", ended=NOW, quit=1000.)
        one.tick()
        self.assertEqual("done", one.view.id)
        self.assertEqual({"tip_map": 1, "none_told": True}, one.prefs.data["seen"])

    def test_not_said_yet_is_not_said(self):
        """这一趟没写长的那几句，就不能记成说过了。"""
        from src.ui.ui_state import _Trip
        one = self.state(False)
        self.raw = replace(self.raw, choice=BOTH)
        one.tick()
        one.tracker.over = _Trip(900., NOW, self.raw, frozenset(), ending="done", ended=NOW, quit=1000.)
        one.tick()
        self.assertEqual("done", one.view.id)
        self.assertNotIn("seen", one.prefs.data)

    def test_a_look_that_found_nothing(self):
        self.raw = None
        one = self.state(True)
        self.raw = replace(self.raw, game=False, here=None)
        one.tick()
        self.assertIsNone(one.view.second)
        one.looked()
        self.assertEqual("直接开始", one.view.second.text)
        self.raw = replace(self.raw, game=True)
        one.looked()
        self.assertFalse(one.facts.looked)


class SourceTests(unittest.TestCase):
    """认的是别处写的原话：那边改了字，这里要跟着改。"""

    def test_what_the_run_really_writes(self):
        from pathlib import Path
        run = (Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py").read_text(encoding="utf-8")
        for words in RATES:
            self.assertIn(words, run)
        self.assertIn(AWAY, run)
        from src.kibo.stall_watch import LIMIT_SECONDS, MESSAGE
        self.assertEqual("stuck", ui_state.classify(MESSAGE))
        self.assertEqual(180, LIMIT_SECONDS, "话里写着「最多等 3 分钟」「再过 2 分钟」")


class ReadTests(unittest.TestCase):
    def test_which_window_is_in_front(self):
        from types import SimpleNamespace as NS
        from unittest.mock import patch
        prefs = ui_state._Memory()
        window = NS(exists=True, visible=False)
        manager = NS(hwnd_window=window, back=False)
        manager.uses_child_session = lambda: manager.back
        for name, value in (("executor", None), ("app", None), ("device_manager", manager)):
            self.enterContext(patch(f"ok.og.{name}", value, create=True))
        read = ui_state.Reader(NS(run_bar=None), prefs)
        self.assertFalse(read().front)
        window.visible = True
        self.assertTrue(read().front)
        window.visible, manager.back = False, True
        self.assertTrue(read().front, "在后台跑的不看这个")
        self.assertEqual((False, False), (read().none_told, read().teach))
        for newbie, want in (({"list": True, "got": ["run"]}, True), ({"list": True, "got": ["mark"]}, False), ({"list": False, "got": []}, False), ({"list": True, "got": 3}, True), (7, False)):
            with self.subTest(newbie):
                prefs.data.update(newbie=newbie, seen={"none_told": True})
                self.assertEqual((True, want), (read().none_told, read().teach))
