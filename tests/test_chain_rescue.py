"""挂机单子没人在的时候自己想办法：隔多久再试、整套重开、没进展就重来、提前收工接着打、全停的一下都不再试、关掉再开接着做。
钟、外壳、开始、停止、关机都是假的。约定见 docs/spec/chain.md「没人在的时候自己想办法」。"""
import os

os.environ["KIBO_NEVER_SHUT_DOWN"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from datetime import timedelta
import json
import random
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo import account, kicked
from src.kibo.chain import CHEST, EGG, HUNT, RUN, WAIT, Item, Report
from src.kibo.plain_words import HELP
from src.ui import actions, chain_kinds as kinds, chain_run
from src.ui.chain_run import HALT, Runner
from src.ui.hunting import Hunting
from src.ui.panels.shell_chain import Chained
from src.ui.texts import TEXTS
from tests.test_chain_run import NOW, Walk, facts

HOUR = 3600.
FULL = "到了你设的时长，打了 3 小时。这次用了 3 小时"
EARLY = "连续 3 处都没打成（找不到要打的）。这次用了 20 分"


class Night(Walk):
    """一晚上没人。step 秒一拍。"""

    def setUp(self):
        super().setUp()
        self.held = None
        self.fresh = Mock(return_value=False)
        self.run.fresh_start = self.fresh
        self.enterContext(patch.object(kicked, "held", lambda: self.held))

    def go(self, minutes=1., **more):
        """等到开始，做这么多分钟。隔着时间再试的也等。"""
        for _ in range(2400):
            if self.run.state == "doing" or self.beat() == "doing":
                break
        self.assertEqual("doing", self.run.state)
        self.beat(1, phase="run", **more)
        self.spend(minutes, **more)

    def live(self, hours, ending, runs=60., step=30., **more):
        """过这么多小时。每一次开始都做 runs 秒，再照 ending 停下。返回两次开始之间最久隔了几秒。"""
        end, began, last, worst, done = self.clock + hours * HOUR, None, self.clock, 0., len(self.starts)
        while self.clock < end and self.run.on and self.run.state != "stuck":
            if self.run.state != "doing":
                began = None
                self.beat(step)
            elif began is None or self.clock - began < runs:
                began = self.clock if began is None else began
                self.beat(step, phase="run", **more)
            else:
                self.beat(step, ending=ending, **more)
            if len(self.starts) > done:
                worst, last, done = max(worst, self.clock - last), self.clock, len(self.starts)
        return worst

    def reopen(self, saved, after=60.):
        self.clock += after
        made = Runner.resume(saved, NOW + timedelta(seconds=self.clock - 1000), clock=lambda: self.clock, today=lambda: NOW + timedelta(seconds=self.clock - 1000))
        self.assertIsNotNone(made)
        made.host, made.fresh_start, self.f = self.host, self.fresh, facts()
        return made

    def gaps(self, ending="help:dropped", count=7, **more):
        """每一回停下以后，隔了几分钟才又开始。"""
        made = []
        for _ in range(count):
            self.go(.5, **more)
            self.end(ending, **more)
            at, n = self.clock, len(self.starts)
            while len(self.starts) == n and self.run.state not in ("stuck", "over"):
                self.beat(1)
            made.append(round((self.clock - at) / 60))
        return made


class Ladder(Night):
    def test_waits_longer_each_time(self):
        self.begin(RUN)
        self.assertEqual([1, 5, 0, 10, 30, 30, 30], self.gaps())
        self.assertEqual(2, self.fresh.call_count, "第 3、6 回先问能不能整套重开；没有就直接再试")
        self.assertEqual({RUN}, {one[0] for one in self.starts}, "做的一直是同一样")
        self.assertEqual([False] + [True] * 7, [one[4] for one in self.starts], "自己再试的都不算他亲手点的")

    def test_no_stop_stands_still_for_long(self):
        """24 种停下来的缘故，各过一晚：除了要全停的，没有哪一次站着不动超过半小时；单子的时间用完才停下来等他。"""
        texts = {"popup": ("需要人工确认弹窗", "角色倒下了。请自己点「复活」", "游戏里正在放剧情", "还在打架", "请手动关闭公告", "需要手动登录")}
        for case in HELP:
            for text in texts.get(case, ("",)):
                with self.subTest(case, text=text):
                    self.setUp()
                    self.begin(RUN, Item(HUNT, hours=11))
                    worst = self.live(23, f"help:{case}", ending_text=text)
                    if case in HALT:
                        self.assertEqual(("stuck", 1, 0), (self.run.state, len(self.starts), self.fresh.call_count))
                        self.awake.assert_called_with(False)
                    else:
                        self.assertLessEqual(worst, 1800 + 180)
                        self.assertGreater(len(self.starts), 6 if case not in chain_run.FED else 1)
                        self.assertIn(self.run.state, ("stuck", "over"))
                        self.assertFalse(any(call.args[0] is False for call in self.awake.call_args_list[:-1]), "还在试的时候不许睡")
                    self.doCleanups()

    def test_every_other_way_it_ends_is_tried_again(self):
        for ending in ("left", "taken", "unopened", "stopped", ""):
            with self.subTest(ending):
                self.setUp()
                self.begin(RUN)
                self.go()
                self.end(ending)
                self.assertEqual("retry", self.run.state)
                self.go()
                self.assertEqual(2, len(self.starts))
                self.live(3, ending)
                if ending:
                    self.fresh.assert_not_called()             # 有人正用着、要他自己打开游戏的：重开也没用
                self.doCleanups()

    def test_never_began_is_tried_again(self):
        self.begin(RUN, EGG)
        self.beat()
        self.beat(chain_run.BEGIN_S + 1)
        self.assertEqual(("retry", []), (self.run.state, self.did()))

    def test_ready_too_late_is_tried_again(self):
        """正忙着、差着别的：三分钟以后不再干等，隔着时间再看。换好了就接着做。"""
        self.why = "busy"
        self.begin(EGG)
        for _ in range(200):
            self.beat(3)
        self.assertIn(self.run.state, ("retry", "gap"))
        self.assertTrue(self.run.rescues)
        self.why = ""
        self.live(1, "done")
        self.assertEqual([(EGG, "done")], self.did())
        self.fresh.assert_not_called()

    def test_missing_something_when_it_is_time(self):
        """到点的时候还差着：不是风险的勾、不是号被退出来的，先隔着时间看，补上了就开始。"""
        self.begin(RUN, at="04:05")
        self.lacks = kinds.Trouble("open", "先自己打开游戏。"),
        self.beat(self.run.alarm.due - self.clock + 1)
        self.beat(200)
        self.assertEqual(("retry", []), (self.run.state, self.starts))
        self.lacks = ()
        self.go(1)
        self.assertEqual(1, len(self.starts))

    def test_goes_on_from_where_it_stood(self):
        self.begin(RUN, EGG)
        self.go(12, maps=("xysg",), seg=3, found=1)
        self.end("help:dropped", maps=("xysg",), seg=3, found=1)
        self.go(20)
        self.assertEqual(kinds.Rest(("xysg", "fls"), 3), self.starts[1][2])
        self.end(found=2)
        row = self.run.rows[0]
        self.assertEqual(("done", 32, 3), (row.how, row.minutes, row.found), "隔着等的那一分钟不算")
        self.assertIn("中间停过 1 回（游戏掉线了）", row.why)

    def test_getting_somewhere_starts_the_count_again(self):
        self.begin(RUN)
        self.gaps(count=3)
        self.go(.5, maps=("xysg",), seg=1, pct=0)
        self.beat(30, phase="run", maps=("xysg",), seg=2, pct=30)
        self.end("help:dropped", maps=("xysg",), seg=2, pct=30)
        self.assertEqual(60, self.run.ready - self.clock, "飞得比上回远过，从头数")
        self.gaps(count=1, maps=("xysg",), seg=2, pct=30)
        self.go(.5, maps=("xysg",), seg=2, pct=30)
        self.end("help:dropped", maps=("xysg",), seg=2, pct=30)
        self.assertEqual("retry", self.run.state)
        self.assertGreater(self.run.tries, 1, "又停在原地的接着数")

    def test_a_paid_screen_twice_is_the_end(self):
        """付费画面：一下都不点，只许整套重开一次。再碰到就全停。"""
        for works in (False, True):
            with self.subTest(works):
                self.setUp()
                self.fresh.return_value = works
                self.begin(RUN, EGG)
                self.live(10, "help:popup", ending_text="遇到氪金画面")
                self.assertEqual(("stuck", 2, 1), (self.run.state, len(self.starts), self.fresh.call_count))
                before = len(self.starts)
                for _ in range(100):
                    self.beat(600)
                self.assertEqual(before, len(self.starts))
                self.doCleanups()

    def test_a_paid_screen_in_the_middle_of_farming(self):
        """打着打着弹出付费画面，流程停下来等人：一样只许重开一次，不能当成血少歇一阵又回来。"""
        self.begin(Item(HUNT, hours=8), EGG)
        held = Hunting(kills=3, held="游戏里打开了付费画面。请自己关掉付费画面，再点继续")
        with patch.object(actions, "hunting", lambda: NS(question=None, _answer=None, run={"special": None}, port=NS(order=NS(anyway=True)))):
            for n in (1, 2):
                self.go(hunt=Hunting(kills=3))
                for _ in range(12):
                    self.beat(30, phase="pause", hunt=held)
                self.assertEqual(n, self.stop.call_count)
                self.end("stopped", hunt=Hunting(kills=3), told="停了")
                self.assertEqual("retry" if n == 1 else "stuck", self.run.state)
        self.assertEqual((2, 1), (len(self.starts), self.fresh.call_count))

    def test_wants_a_login(self):
        """要登录的不替他填，也不重开，每半小时看一眼。"""
        self.begin(RUN)
        self.assertEqual([30, 30, 30], self.gaps("help:popup", 3, ending_text="需要手动登录"))
        self.fresh.assert_not_called()

    def test_the_time_is_up(self):
        """单子的时间用完了才停下来等他，放开别让电脑睡。勾了「没做完也关」的，这时候才关。"""
        for anyway in (False, True):
            with self.subTest(anyway):
                self.setUp()
                self.begin(RUN, off=True, off_anyway=anyway)
                self.live(chain_run.SPAN_H - .1, "help:dropped")
                self.assertIn(self.run.state, ("retry", "gap", "doing"))
                self.live(2, "help:dropped")
                self.assertEqual("off" if anyway else "stuck", self.run.state)
                if anyway:
                    self.off.assert_called_once()
                    self.assertEqual("stuck", self.host.kept["chain_last"]["how"])
                else:
                    self.off.assert_not_called()
                    self.awake.assert_called_with(False)
                    self.assertIn("单子的时间用完了", self.run.look(self.f).line)
                    self.run.go_on()
                    self.go()
                    self.assertFalse(self.starts[-1][4], "他点的接着做")
                self.doCleanups()

    def test_a_long_list_has_more_time(self):
        self.begin(Item(HUNT, hours=12))
        self.assertEqual(18 * HOUR, self.run.limit - self.clock)

    def test_what_he_sees_while_it_waits(self):
        self.begin(RUN, EGG)
        self.go()
        self.end("help:dropped")
        now = self.run.look(self.f)
        self.assertEqual(("retry", ["doing", "next"]), (now.state, [row.state for row in now.rows]))
        self.assertIn("自己在想办法", now.title)
        self.assertIn("游戏掉线了。1 分后再试一次", now.line)
        self.assertEqual(["chain_go_on", "chain_skip", "chain_cancel"], [press.do for press in now.presses])
        self.assertEqual([], self.host.told, "半夜不吵他")

    def test_his_buttons_while_it_waits(self):
        for press, state, starts in (("go_on", "doing", 2), ("skip", "doing", 2), ("cancel", "over", 1)):
            with self.subTest(press):
                self.setUp()
                self.begin(RUN, EGG)
                self.go()
                self.end("help:dropped")
                getattr(self.run, press)()
                self.beat(5)
                self.beat(5)
                self.assertEqual((state, starts), (self.run.state, len(self.starts)))
                self.doCleanups()

    def test_somebody_is_using_the_computer(self):
        """用自己的桌面，他正动着鼠标：等他放下，不抢。"""
        self.f = facts(where="desk")
        self.begin(RUN)
        self.go(where="desk")
        self.end("help:covered", where="desk")
        with patch.object(chain_run, "touched_s", lambda: 3.):
            for _ in range(100):
                self.beat(30)
            self.assertEqual(1, len(self.starts))
        with patch.object(chain_run, "touched_s", lambda: 300.):
            self.beat(30)
            self.beat(5)
        self.assertEqual(2, len(self.starts))


class Halts(Night):
    """要全停的：之后一次开始、一次重开都没有。"""

    def quiet(self, starts):
        for _ in range(200):
            self.beat(600)
        self.assertEqual((starts, 0), (len(self.starts), self.fresh.call_count))

    def test_signed_in_elsewhere_whatever_it_said(self):
        """不管这一回怎么停的，号还拦着就一下都不试。"""
        self.begin(RUN, EGG, HUNT)
        self.go()
        self.held = kicked.Out(kicked.KICKED)
        self.end("help:dropped")
        self.assertEqual("stuck", self.run.state)
        self.assertIn("别的设备上登录了", self.run.look(self.f).line)
        self.quiet(1)

    def test_signed_in_elsewhere_while_it_waits(self):
        self.begin(RUN)
        self.go()
        self.end("help:dropped")
        self.held = kicked.Out(kicked.OTHER)
        self.assertEqual("stuck", self.beat())
        self.held = None
        self.quiet(1)

    def test_signed_in_elsewhere_between_two(self):
        self.begin(RUN, EGG)
        self.go()
        self.end()
        self.held = kicked.Out(kicked.BARRED)
        self.beat(5)
        self.assertEqual("stuck", self.run.state)
        self.quiet(1)

    def test_he_took_the_risk_tick_away(self):
        for when in ("ending", "waiting"):
            with self.subTest(when):
                self.setUp()
                self.begin(RUN, off=True, off_anyway=True)
                self.go()
                self.end("help:dropped", risk=when == "waiting")
                self.beat(1, risk=False)
                self.assertEqual("stuck", self.run.state, "他自己收回的，也不关机")
                self.quiet(1)
                self.doCleanups()

    def test_his_stop_wins_at_once(self):
        """等着再试的时候、整套重开的时候、叫停了还没停好的时候，他按停止都是下一拍就停，以后再也不动。"""
        for when in ("waiting", "clean", "hung"):
            with self.subTest(when):
                self.setUp()
                self.fresh.return_value = when == "clean"
                self.begin(RUN, off=True, off_anyway=True)
                self.go()
                if when == "waiting":
                    self.end("help:dropped")
                elif when == "clean":
                    self.end("help:popup", ending_text="遇到氪金画面")
                    self.assertTrue(self.run.clean)
                    self.fresh.reset_mock()
                else:
                    for _ in range(62):
                        self.beat(30, phase="run")
                    self.assertIsNotNone(self.run.cut)
                self.clock += 1
                actions.stop_all()
                self.assertEqual("over", self.beat(1, phase="idle"))
                self.assertEqual({}, self.run.snapshot(), "没有可接着的：重开的那一头不许再打开")
                self.quiet(1)
                self.off.assert_not_called()
                self.doCleanups()

    def test_he_picked_to_wait_for_a_special_one(self):
        self.begin(RUN, EGG, special=WAIT)
        self.go()
        self.end("found")
        self.assertEqual("stuck", self.run.state)
        self.quiet(1)


class CleanStart(Night):
    def test_goes_on_after_it(self):
        """重开以前存下来的，正好是重开以后要接着做的那一份。"""
        kept = []
        self.fresh.side_effect = lambda why: kept.append(json.loads(json.dumps(self.run.snapshot()))) or True
        self.begin(RUN, EGG)
        self.gaps(count=2)
        self.go(4, maps=("xysg",), seg=2)
        self.end("help:dropped", maps=("xysg",), seg=2)
        self.assertEqual(("retry", 1), (self.run.state, len(kept)))
        self.assertIn("整个关掉重开", self.run.look(self.f).line)
        self.assertTrue(kept[0]["clean"])
        before = len(kept[0]["tried"])
        self.run = self.reopen(kept[0])
        self.go()
        self.assertEqual((RUN, kinds.Rest(("xysg", "fls"), 2)), (self.starts[-1][0], self.starts[-1][2]))
        self.assertTrue(self.starts[-1][4], "不是他点的")
        self.assertEqual(before, len(self.run.rescues), "自己叫的重开，不另算一回")

    def test_not_too_often(self):
        self.fresh.return_value = True
        self.begin(Item(HUNT, hours=12), EGG)
        self.live(5.5, "help:deaf")
        self.assertEqual(chain_run.CLEAN_FEW, self.fresh.call_count)
        self.live(20, "help:deaf")
        self.assertLessEqual(self.fresh.call_count, chain_run.CLEAN_MOST)
        self.assertGreater(self.fresh.call_count, chain_run.CLEAN_FEW)            # 六小时以后又能重开了

    def test_it_blew_up(self):
        self.fresh.side_effect = RuntimeError("坏了")
        self.begin(RUN)
        self.assertEqual([1, 5, 0, 10], self.gaps(count=4))


class NoProgress(Night):
    def hunt(self, minutes, kills, phase="run", **more):
        for _ in range(round(minutes * 2)):
            self.beat(30, phase=phase, hunt=Hunting(kills=kills, **more))

    def test_writes_logs_but_gets_nowhere(self):
        """日志一直在写、画面一直在动，可是半小时一只都没多打倒：叫停，过一会儿再来。"""
        self.begin(Item(HUNT, hours=8))
        self.go(.5, hunt=Hunting(kills=4))
        self.hunt(29, 4)
        self.stop.assert_not_called()
        self.hunt(2, 4)
        self.stop.assert_called_once()
        self.end("stopped", hunt=Hunting(kills=4), told="停了")
        self.assertEqual("retry", self.run.state)
        self.live(.1, "done", runs=999, hunt=Hunting(kills=4))
        self.assertEqual([HUNT, HUNT], [one[0] for one in self.starts])

    def test_three_times_and_it_is_put_aside(self):
        self.begin(Item(HUNT, hours=8), EGG)
        for _ in range(chain_run.STILL_MOST):
            self.go(.5, hunt=Hunting(kills=0))
            self.hunt(31, 0)
            self.end("stopped", hunt=Hunting(kills=0), told="停了")
        self.assertEqual([(HUNT, "failed")], self.did())
        self.assertIn("半小时一点进展都没有", self.run.rows[0].why)
        self.go()
        self.assertEqual(EGG, self.starts[-1][0])

    def test_waiting_for_them_to_come_back(self):
        self.begin(Item(HUNT, hours=8))
        self.go(.5, hunt=Hunting(kills=0))
        for n in range(1, 20):
            self.hunt(12, n)
        self.stop.assert_not_called()

    def test_made_up_nights(self):
        """照真跑过的几趟的样子编的：一阵一阵地打，一圈等一次重生，偶尔一圈漏几处。一次都不该叫停。"""
        for seed in range(5):
            with self.subTest(seed):
                self.setUp()
                dice, kills = random.Random(seed), 0
                self.begin(Item(HUNT, hours=3))
                self.go(.5, hunt=Hunting(kills=0))
                while self.clock < 1000 + 3 * HOUR:
                    for _ in range(dice.randint(6, 17)):
                        self.hunt(dice.choice((.5, .5, 1, 1.5, 2)), kills)
                        kills += dice.choice((0, 1, 2, 3, 5))
                    self.hunt(dice.uniform(1, 11), kills)
                self.stop.assert_not_called()
                self.doCleanups()

    def test_a_slow_computer_opens_the_game(self):
        """开游戏那一段单独算：开了二十几分钟，飞过去又十几分钟，都不算没进展。一直开不起来的半小时收掉。"""
        self.begin(Item(HUNT, hours=8))
        self.beat()
        self.hunt(25, 0, phase="boot")
        self.hunt(25, 0)
        self.stop.assert_not_called()
        self.setUp()
        self.begin(RUN)
        self.beat()
        for _ in range(61):
            self.beat(30, phase="boot")
        self.stop.assert_called_once()

    def test_the_flight_and_the_places(self):
        """跑图看飞到哪一段、几成，蛋和宝箱看去了几处：有一样在变就不算停着。都不变才收。"""
        for item, first, then in ((RUN, dict(maps=("xysg",), seg=1, total=5, pct=0), [dict(maps=("xysg",), seg=1, total=5, pct=20), dict(maps=("xysg",), seg=2, total=5, pct=25), dict(maps=("fls",), seg=1, total=5, pct=0)]),
                                  (EGG, dict(egg=(1, 9)), [dict(egg=(2, 9)), dict(egg=(3, 9))]), (CHEST, dict(chest=(1, 9)), [dict(chest=(2, 9)), dict(chest=(3, 9))])):
            with self.subTest(item):
                self.setUp()
                self.begin(item)
                self.go(.5, **first)
                for more in then:
                    for _ in range(50):
                        self.beat(30, phase="run", **more)
                self.stop.assert_not_called()
                for n in range(70):
                    self.beat(30, phase="run", **{**then[-1], "height": n})
                self.stop.assert_called()
                self.doCleanups()

    def test_the_same_road_again_is_not_progress(self):
        """每回都从那一段开头飞起、又停在老地方：不算有进展，照样越隔越久。"""
        self.begin(RUN)
        waits = []
        for _ in range(4):
            for pct in (0, 10, 20):
                self.go(.1, maps=("xysg",), seg=1, pct=pct) if self.run.state != "doing" else self.beat(30, phase="run", maps=("xysg",), seg=1, pct=pct)
            self.end("help:dropped", maps=("xysg",), seg=1, pct=20)
            waits.append(round((self.run.ready - self.clock) / 60))
        self.assertEqual([1, 5, 0, 10], waits)

    def test_looking_back_at_the_end_takes_longer(self):
        """路线飞完、在回头补看：那二十分钟里没有新的一段可飞。"""
        self.begin(RUN)
        done = dict(maps=("fls",), seg=5, total=5, pct=99)
        with patch.object(actions, "_task", lambda *_: NS(config={actions.REFILL: 20})):
            self.go(.5, **done)
            for _ in range(96):
                self.beat(30, phase="run", **done)
            self.stop.assert_not_called()
            for _ in range(6):
                self.beat(30, phase="run", **done)
        self.stop.assert_called_once()

    def test_paused_or_asleep_does_not_count(self):
        self.begin(Item(HUNT, hours=8))
        self.go(.5, hunt=Hunting(kills=0))
        self.hunt(28, 0)
        self.hunt(25, 0, phase="pause")                        # 他按了暂停
        self.beat(7 * HOUR, phase="run", hunt=Hunting(kills=0))          # 电脑睡过去了
        self.stop.assert_not_called()
        self.hunt(4, 0)
        self.stop.assert_called_once()

    def test_he_said_he_would_come(self):
        self.begin(Item(HUNT, hours=8), special=WAIT)
        self.go(.5, hunt=Hunting(kills=0))
        self.hunt(300, 0, caught=True, ask=("yours", "问", ("抓到了",)))
        self.stop.assert_not_called()

    def test_does_not_stop_when_told(self):
        """叫停以后三分钟还没停好：整套重开。重开不了的马上放手，停好了再接着做。"""
        for works in (True, False):
            with self.subTest(works):
                self.setUp()
                self.fresh.return_value = works
                self.begin(Item(HUNT, hours=8))
                self.go(.5, hunt=Hunting(kills=0))
                self.hunt(30, 0)
                self.fresh.assert_not_called()
                self.hunt(3, 0, phase="stopping")
                self.fresh.assert_called_once()
                self.assertEqual("retry", self.run.state)
                self.assertEqual(not works, self.stop.call_args.kwargs.get("at_once", False))
                self.beat(200, phase="stopping")
                self.beat(1, phase="idle", ending="stopped")
                self.live(.2, "done", runs=999, hunt=Hunting(kills=0))
                self.assertEqual(2, len(self.starts))
                self.doCleanups()

    def test_the_last_one_does_not_stop(self):
        """最后一样做太久了，叫停又停不下来：不能因为它卡着，单子就一直没个结果。（回头补过一回的，不再补。）"""
        self.begin(RUN, off=True, off_anyway=True)
        self.run.parts[0].rounds = 1
        self.go(.5)
        self.f = facts(phase="run", maps=("xysg",), seg=1, pct=0)
        for n in range(320):
            self.beat(30, phase="run", maps=("xysg",), seg=n // 20 + 1, pct=0)
        self.assertIn("放下", self.run.rows[0].why)
        self.assertIn(self.run.state, ("retry", "gap"))
        self.beat(400, phase="idle", ending="stopped")
        for _ in range(20):
            self.beat(30)
        self.assertIn(self.run.state, (*chain_run.LEAVING, "off"))

    def test_three_times_the_estimate(self):
        """一直有进展，可是做满了估计的三倍：收掉，做下一样，走到头再补一回，那一回重新给这么多时间。补一回就够了。"""
        self.begin(RUN, EGG)
        self.go(.5, maps=("xysg",), seg=1)
        for n in range(302):                                   # 估的是 50 分钟
            self.beat(30, phase="run", maps=("xysg",), seg=n // 20 + 2)
        self.stop.assert_called_once()
        self.end("stopped")
        self.assertEqual([(RUN, "failed")], self.did())
        self.go()
        self.end()
        self.assertEqual(("retry", [(EGG, "done")]), (self.run.state, self.did()))
        self.stop.reset_mock()
        self.go(.5, maps=("fls",), seg=1)
        for n in range(280):
            self.beat(30, phase="run", maps=("fls",), seg=n // 20 + 2)
        self.stop.assert_not_called()
        for n in range(280, 303):
            self.beat(30, phase="run", maps=("fls",), seg=n // 20 + 2)
        self.stop.assert_called_once()
        self.end("stopped")
        self.assertEqual(("over", [(EGG, "done"), (RUN, "failed")]), (self.run.state, self.did()))


class RealTime(Night):
    """做了多久只算真在做的：开游戏、睡着、按着暂停的都不算。上限、剩几小时、小结里的分钟都照它。"""

    def boots(self, minutes):
        """开了这么多分钟的游戏，没进去。"""
        while self.run.state != "doing":
            self.beat(5)
        for _ in range(round(minutes * 6)):
            self.beat(10, phase="boot")
        self.end("help:dropped")

    def test_a_night_without_the_net_is_not_too_long(self):
        """估 8 分钟的宝箱，断网 3 个多小时，每回开 8 分钟进不去：网好了照样做。"""
        self.enterContext(patch.dict(kinds.KINDS, {CHEST: replace(kinds.KINDS[CHEST], minutes=lambda *_: 8)}))
        self.begin(CHEST, RUN)
        since = self.clock
        while self.clock - since < 5 * HOUR:
            self.boots(8)
            self.assertEqual([], self.did())
        self.go(5, chest=(1, 9))
        self.end()
        self.assertEqual([(CHEST, "done")], self.did())
        self.assertAlmostEqual(5, self.run.rows[0].minutes, delta=1)

    def test_asleep_in_the_middle(self):
        """飞了 5 分钟，电脑睡了 3 小时，醒来掉线：再开始不能说做得太久。"""
        self.begin(RUN, EGG)
        here = dict(maps=("xysg",), seg=1, total=9, pct=5)
        self.go(5, **here)
        self.beat(3 * HOUR, phase="run", **here)
        self.beat(5, phase="run", **here)
        self.end("help:dropped", **here)
        self.go(.5, **here)
        self.stop.assert_not_called()
        self.assertIsNone(self.run.cut)
        self.end(**here)
        self.assertAlmostEqual(6, self.run.rows[0].minutes, delta=1)

    def test_the_hours_left_are_right(self):
        self.begin(Item(HUNT, hours=3))
        self.go(10, hunt=Hunting(kills=5))
        self.beat(2 * HOUR, phase="run", hunt=Hunting(kills=5))
        self.beat(5, phase="run", hunt=Hunting(kills=5))
        for _ in range(10):
            self.beat(30, phase="pause", hunt=Hunting(kills=5))          # 他按着暂停
        self.assertAlmostEqual(3 - 10 / 60, self.run.snapshot()["hours_left"], delta=.03)
        self.end("help:dropped", hunt=Hunting(kills=5))
        for _ in range(6):
            self.boots(8)
        self.go(1)
        self.assertAlmostEqual(10, self.starts[-1][2].minutes, delta=1)

    def test_the_loop_has_a_clock_of_its_own(self):
        """流程自己说打了 20 分钟的，照它：它不算调等级、重新进游戏那几段。接着早先那趟的，只算多出来的。"""
        self.begin(Item(HUNT, hours=3))
        self.go(.5, hunt=Hunting(kills=5, minutes=40))
        self.spend(30, hunt=Hunting(kills=9, minutes=60))
        self.end("help:dropped", hunt=Hunting(kills=9, minutes=60))
        self.go(1)
        self.assertEqual(20, self.starts[-1][2].minutes)


class WaitsForHim(Night):
    """单子上选了「停下来等我」，眼前有一只特殊奇波：他什么时候来都行。"""

    def found(self, hours=1):
        self.begin(Item(HUNT, hours=hours), RUN, special=WAIT)
        self.go(20, hunt=Hunting(kills=20))

    def test_all_night(self):
        for hours in (1, 3):
            with self.subTest(hours):
                self.setUp()
                self.found(hours)
                held = Hunting(kills=20, caught=True, ask=("yours", "找到一只", ("抓到了", "先不管它")))
                for n in range(14 * 60):
                    self.beat(60, phase="pause" if n % 2 else "run", hunt=held)
                self.stop.assert_not_called()
                self.fresh.assert_not_called()
                self.assertEqual("doing", self.run.state)
                self.assertEqual("special", self.run.halted(), "存着的写成全停：软件没了也不许重开，那会把游戏关掉")
                self.assertEqual("special", self.run.snapshot()["halted"])
                self.go_on_farming()
                self.doCleanups()

    def go_on_farming(self):
        """他抓好了，接着打剩下的。"""
        self.beat(1, phase="run", hunt=Hunting(kills=20))
        self.assertEqual("", self.run.halted())
        self.assertAlmostEqual(20, self.run._spent(), delta=1)

    def test_one_turns_up_while_it_is_being_stopped(self):
        """叫停以后、收尾的时候才看见一只：也不整套重开、不马上放手。"""
        self.found()
        for _ in range(61):
            self.beat(30, phase="run", hunt=Hunting(kills=20))
        self.stop.assert_called_once()
        for _ in range(500):
            self.beat(30, phase="run", hunt=Hunting(kills=20, caught=True, ask=("keep", "调不调回去", ("先不调", "调回去")), closing=True))
        self.fresh.assert_not_called()
        self.stop.assert_called_once()
        self.end("stopped", hunt=Hunting(kills=20))
        self.assertEqual("retry", self.run.state)

    def test_read_back_it_still_waits(self):
        """存着的是全停：真读回来也不自己接着打。"""
        self.found()
        self.beat(5, phase="run", hunt=Hunting(kills=20, caught=True))
        made = self.reopen(json.loads(json.dumps(self.run.snapshot())))
        self.assertEqual("stuck", made.state)


class PutAside(Night):
    """不能让一样占掉整个晚上，后面的一次都轮不到。"""

    def test_never_stops_when_told(self):
        """半小时没进展，叫停又停不下来：三回以后放下，做下一样。"""
        for works in (True, False):
            with self.subTest(works):
                self.setUp()
                self.fresh.return_value = works
                self.begin(Item(HUNT, hours=6), EGG)
                since = self.clock
                while self.run.i == 0 and self.clock - since < 8 * HOUR:
                    if self.run.state == "doing":
                        self.beat(20, phase="run", hunt=Hunting(kills=0))
                    else:
                        self.beat(5, **(dict(ending="stopped") if self.f.phase != "idle" else {}))
                self.assertEqual((chain_run.STILL_MOST, [(HUNT, "failed")]), (len(self.starts), self.did()))
                self.assertTrue(self.run.parts[0].again, "走到头再回来补")
                self.beat(5, ending="stopped")
                self.go()
                self.assertEqual(EGG, self.starts[-1][0])
                self.doCleanups()

    def chop(self, minutes, kills=1, ending="help:stuck", **more):
        self.go(minutes, hunt=Hunting(kills=0))
        self.beat(30, phase="run", hunt=Hunting(kills=kills))
        self.end(ending, hunt=Hunting(kills=kills), **more)

    def test_a_few_minutes_each_time(self):
        """每回打倒一只就卡住：四回以后先做别的，最后再回来打。后面没有别的了，就一直接着打，不再放下。"""
        self.begin(Item(HUNT, hours=6), EGG, CHEST)
        for n in range(chain_run.SHORT_MOST):
            self.assertEqual([], self.did(), n)
            self.chop(3)
        self.assertEqual([(HUNT, "failed")], self.did())
        for _ in range(2):
            self.go()
            self.end()
        self.assertEqual(([(EGG, "done"), (CHEST, "done")], "retry"), (self.did(), self.run.state))
        for _ in range(2 * chain_run.SHORT_MOST):
            self.chop(3)
        self.assertEqual(([(EGG, "done"), (CHEST, "done")], "retry"), (self.did(), self.run.state), "只剩它了：接着试")
        self.go(30, hunt=Hunting(kills=20))
        self.end(hunt=Hunting(kills=20), told=FULL)
        self.assertEqual((HUNT, "done"), self.did()[-1])

    def test_a_drop_every_few_minutes_is_the_same(self):
        self.begin(Item(HUNT, hours=6), EGG)
        for _ in range(chain_run.SHORT_MOST):
            self.chop(3, ending="help:dropped")
        self.assertEqual([(HUNT, "failed")], self.did())

    def test_one_good_while_starts_the_count_again(self):
        self.begin(Item(HUNT, hours=6), EGG)
        for minutes in (3, 3, 3, 25, 3, 3, 3):
            self.chop(minutes)
            self.assertEqual([], self.did())

    def test_which_time_it_is(self):
        """提前收工的，写这一样停过第几回，不是每一行都「第 1 次」。"""
        self.begin(Item(HUNT, hours=8))
        for n in range(1, 4):
            self.chop(3)
            self.assertIn(f"（第 {n} 次试）", self.run.rescues[-1])


class Closing(Night):
    def test_winding_up_takes_minutes(self):
        """他点了跳过：传送走、调等级、换编队要好几分钟，不能三分钟就掐断。真停不下来的还是收。"""
        self.begin(Item(HUNT, hours=3), EGG)
        self.go(1, hunt=Hunting(kills=3))
        self.run.skip()
        self.stop.reset_mock()
        for _ in range(20 * 12):
            self.beat(5, phase="stopping", hunt=Hunting(kills=3, closing=True))
        self.assertEqual("doing", self.run.state)
        self.stop.assert_not_called()
        for _ in range(8 * 12):
            self.beat(5, phase="stopping", hunt=Hunting(kills=3, closing=True))
        self.assertEqual(("retry", [(HUNT, "skipped")]), (self.run.state, self.did()))


class NextDay(Night):
    def test_from_the_start_after_four(self):
        """过了凌晨 4 点又从头来：飞过的那几段重飞，也是在往前走。"""
        for item, view in ((RUN, lambda n: dict(maps=("xysg",), seg=n + 1, total=9, pct=n * 11)), (EGG, lambda n: dict(egg=(n + 1, 20)))):
            with self.subTest(item):
                self.setUp()
                self.begin(item)
                self.beat(4.6 * HOUR)                          # 北京 3:29
                for n in range(8):
                    self.go(3, **view(n)) if self.run.state != "doing" else self.spend(3, **view(n))
                self.end("help:dropped", **view(7))
                self.clock += .6 * HOUR
                self.stop.reset_mock()
                while self.run.state != "doing":
                    self.beat(5)
                for n in range(8):
                    for _ in range(10):
                        self.beat(30, phase="run", **view(n))
                self.stop.assert_not_called()
                self.doCleanups()


class OtherAccount(Night):
    """单子做到一半，认准是另一个游戏号。"""

    def quiet(self, starts):
        for _ in range(100):
            self.beat(600)
        self.assertEqual((starts, 0, "stuck"), (len(self.starts), self.fresh.call_count, self.run.state))
        self.off.assert_not_called()

    def test_while_it_works(self):
        self.begin(RUN, EGG, off=True, off_anyway=True)
        self.go()
        self.run.other_account()
        self.stop.assert_called_once()
        self.assertEqual("account", self.run.halted(), "这时候断了，也不许自己接着做")
        self.end("stopped")
        self.assertEqual("stuck", self.run.state)
        self.assertIn("另一个游戏号", self.run.look(self.f).line)
        self.quiet(1)
        self.run.go_on()
        self.go()
        self.assertEqual((RUN, False), (self.starts[-1][0], self.starts[-1][4]), "他点了才接着")

    def test_does_not_stop_when_told(self):
        """叫停又停不下来：马上放手，不整套重开。"""
        self.begin(RUN)
        self.go()
        self.run.other_account()
        for _ in range(20):
            self.beat(30, phase="run")
        self.assertTrue(self.stop.call_args.kwargs.get("at_once"))
        self.end("stopped")
        self.quiet(1)

    def test_while_it_waits(self):
        self.begin(RUN)
        self.go()
        self.end("help:dropped")
        self.run.other_account()
        self.assertEqual("stuck", self.run.state)
        self.quiet(1)

    def test_signed_in_elsewhere_comes_first(self):
        self.begin(RUN)
        self.go()
        self.run.other_account()
        self.held = kicked.Out(kicked.KICKED)
        self.end("help:kicked")
        self.assertIn("别的设备上登录了", self.run.look(self.f).line)


class CannotTell(Night):
    """认不出现在开着的是哪个号：不算全停，没人在就隔着时间再认，认出来了接着做。"""

    def setUp(self):
        super().setUp()
        self.seen, self.again = "号一", Mock(return_value=True)
        for name, fake in (("_keeper", NS(again=self.again)), ("proven", lambda: self.seen), ("_meant", lambda: ""), ("at", lambda *_: NS(tag="号一", known=[], title=lambda one: one))):
            self.enterContext(patch.object(account, name, fake))

    def test_keeps_looking(self):
        self.begin(RUN, EGG)
        self.go()
        self.seen = ""
        self.end()
        for _ in range(85):
            self.beat(2)
        self.assertEqual(("gap", 1), (self.run.state, len(self.starts)), "人站在大世界里，等它认")
        for _ in range(10):
            self.beat(2)
        self.assertEqual("retry", self.run.state)
        self.again.assert_called_once()
        for _ in range(300):
            self.beat(20)
        self.assertEqual(1, len(self.starts), "一直认不出来就一直不动手")
        self.assertGreater(self.again.call_count, 3, "每一回都重新认：认过一分钟没认出来的，不叫它就不再看了")
        self.fresh.assert_not_called()
        self.seen = "号一"
        for _ in range(200):
            if self.beat(20) == "doing":
                break
        self.assertEqual(("doing", 2), (self.run.state, len(self.starts)))

    def test_the_task_could_not_tell(self):
        """游戏是它打开的，进去以后还是认不出来：同一样过会儿再来，不当成这一样做不了。"""
        self.begin(RUN, EGG)
        self.go(located=False)
        self.end("help:other", ending_text=f"{account.UNKNOWN}，挂机单子没有开始", located=False)
        self.assertEqual(("retry", "who", 0), (self.run.state, self.run.key, self.run.i))
        self.assertIn("认不出", self.run.look(self.f).line)
        self.run.go_on()
        self.seen = ""
        self.assertFalse(self.run.waived, "点的时候认准了的，用不着照他说的")


class FarmEnded(Night):
    def farm(self, minutes, before, after, told, ending="done"):
        """打这么多分钟，中间一直有倒下的。"""
        self.go(.5, hunt=Hunting(kills=before))
        for n in range(round(minutes)):
            self.beat(60, phase="run", hunt=Hunting(kills=before + round((after - before) * (n + 1) / minutes)))
        self.end(ending, hunt=Hunting(kills=after), told=told)

    def test_goes_on_until_the_time_is_full(self):
        """排 3 小时，每 20 分钟就自己收工一回：歇 10 分钟接着打剩下的，打满为止，那时候才算做完、才关机。"""
        self.begin(Item(HUNT, hours=3), off=True)
        for n in range(7):
            self.farm(20, 0, 15, EARLY)
            self.assertEqual("retry", self.run.state, n)
            self.assertAlmostEqual(600, self.run.ready - self.clock, delta=1)
            self.off.assert_not_called()
        self.assertGreater(self.starts[-1][2].minutes, 120)
        self.farm(15, 0, 9, FULL)
        self.assertEqual(([(HUNT, "done")], "count"), (self.did(), self.run.state))
        self.assertIn("前后一共打了 114 只", self.run.rows[0].why)
        self.assertIn("中间停过 7 回（连续 3 处都没打成（找不到要打的））", self.run.rows[0].why)
        self.fresh.assert_not_called()

    def test_nothing_three_times_and_the_next_one(self):
        self.begin(Item(HUNT, hours=3), EGG)
        for _ in range(chain_run.EARLY_MOST):
            self.farm(5, 0, 0, EARLY)
            self.assertEqual("retry", self.run.state)
        self.farm(5, 0, 0, EARLY)
        self.assertEqual([(HUNT, "failed")], self.did())
        self.assertIn("中间停过 3 回", self.run.rows[0].why)
        self.go()
        self.assertEqual(EGG, self.starts[-1][0])

    def test_felling_one_starts_the_count_again(self):
        self.begin(Item(HUNT, hours=8), EGG)
        for kills in (0, 0, 0, 3, 0, 0, 0):
            self.farm(5, 0, kills, EARLY)
            self.assertEqual("retry", self.run.state)
        self.farm(5, 0, 0, EARLY)
        self.assertEqual("failed", self.run.rows[0].how)

    def test_nowhere_to_go(self):
        from src.kibo.hunt_loop import NO_CAVE, NOWHERE
        for words in (NOWHERE, NO_CAVE):
            with self.subTest(words):
                self.setUp()
                self.begin(Item(HUNT, hours=3), EGG)
                self.farm(5, 0, 2, f"{words}。这次用了 5 分")
                self.assertEqual(([(HUNT, "failed")], "gap"), (self.did(), self.run.state))
                self.assertFalse(self.run.parts[0].again)
                self.doCleanups()

    def test_nearly_full_is_full(self):
        """差不到时长的一成算打满，最多十五分钟。只设一小时的，差十分钟还要接着打。"""
        for hours, minutes, full in ((1, 56, True), (1, 50, False), (.5, 20, False), (8, 468, True), (8, 460, False)):
            with self.subTest(hours=hours, minutes=minutes):
                self.setUp()
                self.begin(Item(HUNT, hours=hours))
                self.farm(minutes, 0, 40, EARLY)
                self.assertEqual([(HUNT, "done")] if full else [], self.did())
                self.doCleanups()

    def test_he_ended_it_himself(self):
        for told in chain_run.HIS:
            with self.subTest(told):
                self.setUp()
                self.begin(Item(HUNT, hours=8))
                self.farm(5, 0, 2, f"{told}。这次用了 5 分")
                self.assertEqual([(HUNT, "done")], self.did())
                self.doCleanups()

    def test_the_words_are_still_the_same_over_there(self):
        from pathlib import Path
        source = (Path(chain_run.__file__).resolve().parents[1] / "kibo/hunt_loop.py").read_text(encoding="utf-8")
        for words in (*chain_run.HIS, chain_run.FULL_TIME):
            self.assertIn(words, source)

    def test_too_little_blood(self):
        """血太少停下来等人的：没人来，收尾歇一阵接着打。"""
        self.begin(Item(HUNT, hours=8), RUN)
        with patch.object(actions, "hunting", lambda: NS(question=None, _answer=None, run={"special": None}, port=NS(order=NS(anyway=True)))):
            self.go(hunt=Hunting(kills=3))
            for _ in range(12):
                self.beat(30, phase="pause", hunt=Hunting(kills=3, held="血量低于 35%，先停下。补好血再点继续"))
        self.stop.assert_called_once()
        self.end("stopped", hunt=Hunting(kills=3), told="停了")
        self.assertEqual("retry", self.run.state)
        self.assertIn("血量低于 35%", self.run.why)
        self.go(hunt=Hunting(kills=0))
        self.assertEqual(HUNT, self.starts[-1][0])

    def test_dropped_out_of_it_keeps_the_hours(self):
        self.begin(Item(HUNT, hours=8))
        self.farm(60, 0, 50, "", "help:dropped")
        self.go(hunt=Hunting(kills=0))
        self.assertAlmostEqual(61, self.starts[-1][2].minutes, delta=1)


class GiveBack(Night):
    """打的时候换过世界等级、编队，打到一半断了、放下了：单子走到头，再去一趟调回去。"""

    def setUp(self):
        super().setUp()
        self.owed = True
        self.enterContext(patch.object(kinds, "owes", lambda item: self.owed))

    def broke(self, *more, **plan):
        """反复打奇波连着两回断在同一处，放下了，也回头补过了。别的都做完。"""
        self.begin(Item(HUNT, hours=3), *more, **plan)
        self.run.parts[0].rounds = 1
        for _ in range(chain_run.BREAKS):
            self.go(4, hunt=Hunting(kills=5))
            self.run = self.reopen(json.loads(json.dumps(self.run.snapshot())))
            self.run.parts[0].breaks += self.run.parts[0].breaks == 0
        for _ in more:
            self.go()
            self.end()

    def test_goes_back_once_everything_is_done(self):
        self.broke(EGG, off=True, off_anyway=True)
        self.assertEqual([(EGG, "done")], self.did(), "奇波那一行先拿掉，回来再写")
        self.assertEqual("gap", self.run.state)
        self.off.assert_not_called()
        self.go(1)
        kind, _map, rest, _also, auto = self.starts[-1]
        self.assertEqual((HUNT, True, True), (kind, rest.give, auto))
        self.assertIn("调回原来的", self.run.look(self.f).title)
        self.owed = False
        self.end(told=FULL)
        self.assertEqual([(EGG, "done"), (HUNT, "failed")], self.did(), "原来没做成的，还是没做成")
        self.assertIn("断在这一样上", self.run.rows[1].why)
        self.assertIn("又去调回原来的了", self.run.rows[1].why)
        self.assertEqual("count", self.run.state, "调回去了才关机。奇波那一样没做成，所以要勾着「没做完也关」")

    def test_only_a_minute_or_so(self):
        """只去一趟调等级，不接着打。"""
        item = Item(HUNT, hours=8, order={"region": "xysg", "wants": [["500002", True]]})
        self.assertLess(kinds.order_of(item, "on", kinds.Rest(give=True))["hours"] * 60, 2)
        self.assertEqual(8, kinds.order_of(item, "on", kinds.Rest())["hours"])

    def test_twice_and_no_more(self):
        """调不回去：隔几分钟再去一趟，还不成就算了，写明要他自己调。不能没完没了。"""
        self.broke()
        for n in (1, 2):
            self.go(1)
            self.assertTrue(self.starts[-1][2].give)
            self.end("help:dropped" if n == 1 else "done", told="读不出现在是哪一档")
            self.assertEqual("retry" if n == 1 else "over", self.run.state)
        self.assertIn("要你自己调一下", self.run.rows[0].why)
        for _ in range(100):
            self.beat(600)
        self.assertEqual(4, len(self.starts))

    def test_busy_for_a_moment_is_not_a_trip(self):
        """软件正忙、过两秒再试的，不算去过一趟。"""
        self.broke()
        self.beat(chain_run.BACK_S)
        before, self.why = len(self.starts), "busy"
        for _ in range(10):
            self.beat(2)
        self.assertGreater(len(self.starts), before + 5, "真的一直在试")
        self.why = ""
        self.go(1)
        self.assertEqual(1, self.run.part.gives)

    def test_a_paid_screen_on_the_way(self):
        self.broke()
        self.go(1)
        self.end("help:popup", ending_text="遇到氪金画面")
        self.assertEqual("over", self.run.state)
        self.assertIn("要你自己调一下", self.run.rows[0].why)

    def test_cut_off_on_the_way(self):
        """回去的路上软件又断了：接着去，那一行还在。"""
        self.broke()
        self.go(1)
        self.run = self.reopen(json.loads(json.dumps(self.run.snapshot())))
        self.go(1)
        self.assertTrue(self.starts[-1][2].give)
        self.owed = False
        self.end()
        self.assertEqual(("over", [(HUNT, "failed")]), (self.run.state, self.did()))

    def test_kicked_on_the_way(self):
        self.broke()
        self.go(1)
        self.held = kicked.Out(kicked.KICKED)
        self.end("help:kicked")
        self.assertEqual("stuck", self.run.state)
        before = len(self.starts)
        for _ in range(100):
            self.beat(600)
        self.assertEqual(before, len(self.starts))

    def test_nothing_owed_nothing_to_do(self):
        self.owed = False
        self.begin(Item(HUNT, hours=1), EGG)
        self.go(61, hunt=Hunting(kills=50))
        self.end(told=FULL, hunt=Hunting(kills=50))
        self.go()
        self.end()
        self.assertEqual(("over", 2), (self.run.state, len(self.starts)))


class BackOver(Night):
    def test_what_failed_is_done_again_at_the_end(self):
        """因为自己的事没做成的，先做别的，走到头再回来补。补成了小结里只有一行，写着中间停过。"""
        self.begin(RUN, EGG, CHEST, off=True)
        self.go(5, maps=("xysg",), seg=2)
        self.end("help:stuck", maps=("xysg",), seg=2)
        for _ in range(2):
            self.go()
            self.end()
        self.assertEqual(([(EGG, "done"), (CHEST, "done")], "retry"), (self.did(), self.run.state))
        self.off.assert_not_called()
        self.go()
        self.assertEqual((RUN, kinds.Rest(("xysg", "fls"), 2)), (self.starts[-1][0], self.starts[-1][2]))
        self.end()
        self.assertEqual(([(EGG, "done"), (CHEST, "done"), (RUN, "done")], "count"), (self.did(), self.run.state))
        self.assertIn("中间停过 1 回（角色半天没动）", self.run.rows[-1].why)

    def test_hungry_mounts_wait_for_him(self):
        """坐骑饿了：做下一样，也不回头补，那要他去喂。"""
        self.begin(RUN, EGG)
        self.go()
        self.end("help:hungry")
        self.go()
        self.end()
        self.assertEqual(([(RUN, "failed"), (EGG, "done")], "over"), (self.did(), self.run.state))
        self.assertIn("走到头了", self.run.look(self.f).title, "没做成的不能说「做完了」")

    def test_gives_up_in_the_end(self):
        """补了六回都不成：没有进展的不关机，写清楚。"""
        self.begin(RUN, off=True)
        self.live(11, "help:portal")
        self.assertEqual(("over", chain_run.ROUNDS + 1, [(RUN, "failed")]), (self.run.state, len(self.starts), self.did()))
        self.assertIn("没有关机", self.run.look(self.f).line)
        self.off.assert_not_called()

    def test_off_only_after_it_gave_up(self):
        """补到头还是没做成：勾了「没做完也关」才关，只勾了「都做完就关机」的不关。"""
        for anyway in (True, False):
            with self.subTest(anyway):
                self.setUp()
                self.begin(RUN, EGG, off=True, off_anyway=anyway)
                self.go()
                self.end()
                self.go()
                self.end("help:portal")
                self.assertEqual("retry", self.run.state)
                self.live(3, "help:portal")
                self.assertIn(self.run.state, (*chain_run.LEAVING, "off") if anyway else ("over",))
                self.assertTrue(self.run.partly)
                self.doCleanups()

    def test_twice_in_a_row_takes_a_break(self):
        self.begin(RUN, EGG, CHEST)
        self.go()
        self.end("help:portal")
        self.go()
        self.end("help:lost")
        self.assertEqual(("retry", 2), (self.run.state, len(self.starts)))
        self.go()
        self.assertEqual(CHEST, self.starts[-1][0])


class Written(Night):
    def test_one_line_each_in_the_log_and_the_report(self):
        self.begin(RUN, EGG)
        with self.assertLogs(chain_run.logger, "INFO") as log:
            self.gaps(count=2)
            self.gaps("help:upkeep", count=1)
            self.go()
            self.end()
            self.go()
            self.end()
        lines = [text.partition("自救")[2] for text in log.output if "自救第" in text]
        self.assertEqual(3, len(lines))
        for n, (line, why) in enumerate(zip(lines, ("游戏掉线了", "游戏掉线了", "游戏服务器在维护")), 1):
            self.assertRegex(line, rf"^第 {n} 回：\d\d:\d\d 第 1 样，{why}，.+（第 {n} 次试）$")
        report = self.run.report
        self.assertEqual([line.partition("：")[2] for line in lines], list(report.rescues))
        self.assertEqual(report, Report.of(json.loads(json.dumps(report.row()))))
        now = self.run.look(self.f)
        self.assertIn("自己想过 3 次办法", now.line)
        self.assertEqual(list(report.rescues), [row.name for row in now.rows if row.state == "tried"])

    def test_a_long_night_is_kept_short(self):
        self.begin(RUN, Item(HUNT, hours=8))
        self.live(30, "help:dropped")
        self.run.cancel()
        rows = [row.name for row in self.run.look(self.f).rows if row.state == "tried"]
        self.assertEqual(chain_run.TOLD_MOST + 1, len(rows))
        self.assertIn("更早的", rows[-1])


class OwnMistake(Night):
    """单子自己那一拍出了错：不能一声不响停在那里。"""

    def shell(self):
        return NS(_chain=self.run, state=NS(facts=self.f), notes={}, _keep_chain=lambda: None)

    def mind(self, seconds=1., **more):
        self.clock += seconds
        self.f = facts(**more)
        shell = self.shell()
        with patch("src.ui.panels.shell_chain.logger"):
            Chained._mind_chain(shell)
        return self.run.state

    def test_between_two(self):
        self.begin(RUN)
        with patch.object(kinds, "troubles", side_effect=RuntimeError("坏了")):
            self.assertEqual("retry", self.mind())
            self.assertEqual("retry", self.mind(90))
        self.go()
        self.assertEqual("doing", self.run.state)

    def test_one_bad_look_does_not_start_the_wait_again(self):
        self.begin(RUN)
        self.gaps(count=4)
        self.go()
        self.end("help:dropped")
        ready = self.run.ready
        self.mind(600)
        with patch.object(self.run, "_retry", side_effect=RuntimeError("坏了")):
            self.mind()
        self.mind()
        self.assertEqual((ready, "retry"), (self.run.ready, self.run.state))

    def test_starting_blew_up(self):
        self.why = RuntimeError("坏了")
        self.begin(RUN)
        self.assertEqual("retry", self.beat())

    def test_while_it_works(self):
        self.begin(RUN)
        self.go()
        with patch.object(self.run, "_watch", side_effect=RuntimeError("坏了")):
            for _ in range(5):
                self.mind(1, phase="run")
            self.stop.assert_not_called()                      # 一两眼没看全，不动它
            for _ in range(10):
                self.mind(1, phase="run")
            self.stop.assert_called_once()
        self.mind(1, ending="stopped")
        self.assertEqual("retry", self.run.state)

    def test_done_but_cannot_say_so(self):
        """做完了，只是写不出做成什么样：别再做一遍。"""
        self.begin(RUN, EGG)
        self.go()
        with patch.object(self.run, "_judge", side_effect=RuntimeError("坏了")):
            for _ in range(13):
                self.mind(1, ending="done")
        self.assertEqual([(RUN, "done")], self.did())

    def test_he_stopped_it(self):
        self.begin(RUN)
        self.go()
        self.clock += 1
        actions.stop_all()
        with patch.object(self.run, "_halted", side_effect=RuntimeError("坏了")):
            for _ in range(60):
                self.mind(30)
        self.mind()
        self.assertEqual(("over", 1), (self.run.state, len(self.starts)))

    def test_before_it_is_time(self):
        self.begin(RUN, at="04:05")
        with patch.object(self.run, "_armed", side_effect=RuntimeError("坏了")):
            for _ in range(30):
                self.assertEqual("armed", self.mind())
        self.assertEqual([], self.starts)

    def test_on_the_way_to_shutting_down(self):
        self.begin(RUN, off=True)
        self.go()
        self.end()
        with patch.object(self.run, "_count", side_effect=RuntimeError("坏了")):
            for _ in range(20):
                self.mind()
        self.assertEqual("over", self.run.state)
        self.off.assert_not_called()

    def test_even_the_rescue_is_broken(self):
        self.begin(RUN)
        with patch.object(self.run, "_rescue", side_effect=RuntimeError("坏了")), patch.object(kinds, "troubles", side_effect=RuntimeError("坏了")):
            self.assertEqual("retry", self.mind())
        self.go(1)
        self.assertEqual("doing", self.run.state)


class Resumed(Night):
    """软件被掐断、关掉再开：从断的那一样接着做。"""

    def cut(self):
        return json.loads(json.dumps(self.run.snapshot()))

    def test_cut_off_anywhere(self):
        """每一步都掐断一次：做过的不重做，剩下的小时数对得上。"""
        for when in ("gap", "doing", "retry"):
            with self.subTest(when):
                self.setUp()
                self.begin(RUN, Item(HUNT, hours=8), EGG)
                self.go()
                self.end(found=1)
                if when != "gap":
                    self.go(60, hunt=Hunting(kills=3), found=1)
                if when == "retry":
                    self.end("help:dropped", hunt=Hunting(kills=3), found=1)
                saved = self.cut()
                self.assertEqual(when, saved["state"])
                self.assertAlmostEqual(8 if when == "gap" else 7, saved["hours_left"], delta=.02)
                self.assertEqual("", saved["halted"])
                self.run = self.reopen(saved)
                self.assertEqual([(RUN, "done")], self.did())
                self.go(hunt=Hunting(kills=0))
                self.assertEqual(HUNT, self.starts[-1][0])
                self.assertAlmostEqual(0 if when == "gap" else 60, self.starts[-1][2].minutes, delta=1)
                self.assertTrue(self.starts[-1][4], "不是他点的：号被顶下线的照样拦着")
                self.assertTrue(any("中途关了" in line for line in self.run.rescues))
                self.awake.assert_called_with(True)
                self.end(hunt=Hunting(kills=9), told=FULL)
                self.go()
                self.end()
                self.assertEqual([(RUN, "done"), (HUNT, "done"), (EGG, "done")], self.did())
                self.assertEqual(0 if when == "gap" else 1, self.run.rows[1].found)
                self.doCleanups()

    def test_what_it_saw_survives_the_file(self):
        """走到过哪些地方（里面套着「第几处、一共几处」）存成 JSON 再读回来还认得：以前捡蛋、捡宝箱断在半路的，整张单子读不回来。"""
        self.begin(EGG)
        self.go(5, maps=("xysg",), at=(3, 20), egg=(17, 20), seg=2, pct=30, total=5)
        marks = self.run.part.marks
        self.assertTrue(any(isinstance(one, tuple) for mark in marks for one in mark), "里面真的套着一层")
        self.run = self.reopen(self.cut())
        self.assertEqual(marks, self.run.part.marks)

    def test_before_the_time_came(self):
        self.begin(RUN, at="04:05")
        self.run = self.reopen(self.cut(), 600)
        self.assertEqual("armed", self.beat(5 * HOUR))
        self.assertEqual([], self.starts)
        self.beat(3 * 60)
        self.beat(5)
        self.assertEqual(1, len(self.starts))

    def test_the_time_came_while_it_was_off(self):
        """到点的时候软件正断着（电脑自己重启了）：不算错过，重新打开以后接着就开始。"""
        self.begin(RUN, EGG, at="04:05")
        self.beat(5 * HOUR)
        self.run = self.reopen(self.cut(), HOUR)
        self.assertEqual("retry", self.beat(1))
        self.assertTrue(self.run.back)
        self.go()
        self.end()
        self.go()
        self.end()
        self.assertEqual([(RUN, "done"), (EGG, "done")], self.did())
        self.assertTrue(self.starts[0][4], "不算他亲手点的")

    def test_he_stopped_it_but_it_has_not_settled(self):
        """按了停止、点了「不做了」，还没停好就断了：没有可接着的。"""
        for way in ("key", "button"):
            with self.subTest(way):
                self.setUp()
                self.begin(Item(HUNT, hours=3))
                self.go(10)
                self.clock += 1
                actions.stop_all() if way == "key" else self.run.cancel()
                self.assertEqual({}, self.run.snapshot())
                self.beat(1, phase="run")
                self.assertEqual({}, self.run.snapshot())
                self.doCleanups()

    def test_stopped_for_good_stays_stopped(self):
        """全停的，重开以后还是停着；号还拦着的，一次都不开始。"""
        self.begin(RUN)
        self.go()
        self.end("help:kicked")
        self.assertTrue(self.cut()["halted"], "看着软件的那个小程序照它认：有字的不许接着做")
        self.run = self.reopen(self.cut())
        for _ in range(100):
            self.beat(600)
        self.assertEqual(("stuck", 1), (self.run.state, len(self.starts)))
        self.setUp()
        self.begin(RUN)
        self.go()
        saved, self.held = self.cut(), kicked.Out(kicked.KICKED)
        self.run = self.reopen(saved)
        for _ in range(100):
            self.beat(600)
        self.assertEqual(("stuck", 1), (self.run.state, len(self.starts)))

    def test_twice_on_the_same_one(self):
        """连着两回断在同一样上、中间没有进展：放下它做下一样（2026-12-31 定成两回，原来三回）。"""
        self.begin(RUN, EGG)
        for _ in range(2):
            self.go()
            self.run = self.reopen(self.cut())
        self.beat(chain_run.BACK_S + 1)
        self.assertEqual([(RUN, "failed")], self.did())
        self.assertIn("断在这一样上", self.run.rows[0].why)

    def test_broken_twice_is_tried_once_more_at_the_end(self):
        self.begin(RUN, EGG)
        for _ in range(2):
            self.go()
            self.run = self.reopen(self.cut())
        self.beat(chain_run.BACK_S + 1)
        self.go()
        self.end()
        self.assertEqual(([(EGG, "done")], "retry"), (self.did(), self.run.state))
        for _ in range(2):
            self.go()
            self.run = self.reopen(self.cut())
        self.beat(chain_run.BACK_S + 1)
        self.assertEqual(([(EGG, "done"), (RUN, "failed")], "over"), (self.did(), self.run.state), "只补一回")

    def test_cut_off_while_it_only_waited(self):
        """隔着时间等的时候软件没了：不是断在这一样上，两回也不放下。"""
        self.begin(RUN, EGG)
        self.go()
        self.end("help:dropped")
        for _ in range(3):
            self.run = self.reopen(self.cut())
            self.beat(5)
        self.go()
        self.assertEqual((RUN, []), (self.starts[-1][0], self.did()))

    def test_skipped_and_cut_off(self):
        """他点了跳过，还没停好软件就没了：接回来是下一样，跳过的那样也写着。"""
        self.begin(RUN, EGG)
        self.go(5)
        self.run.skip()
        self.beat(1, phase="stopping")
        saved = self.cut()
        self.run = self.reopen(saved)
        self.assertEqual([(RUN, "skipped")], self.did())
        self.assertAlmostEqual(5, self.run.rows[0].minutes, delta=1)
        self.go()
        self.end()
        self.assertEqual((EGG, "over"), (self.starts[-1][0], self.run.state))
        self.setUp()
        self.begin(RUN)                                        # 跳过的就是最后一样
        self.go(5)
        self.run.skip()
        self.run = self.reopen(self.cut())
        self.beat(chain_run.BACK_S + 1)
        self.assertEqual(("over", [(RUN, "skipped")]), (self.run.state, self.did()))

    def test_the_clock_of_the_computer_went_back(self):
        """电脑的钟倒退了十年、存着的时刻被改坏：最多还试存的那一刻剩下的那么久，也不会等上几年才开始。"""
        self.begin(RUN)
        self.go()
        self.end("help:dropped")
        left, good = self.run.limit - self.clock, self.cut()
        for more in ({"deadline": good["deadline"] + 10 * 365 * 86400}, {"deadline": None}, {"ready": "2036-01-01T00:00:00+08:00"}, {"deadline": 9e15, "left": 9e15}, {"deadline": 9e15, "left": None}):
            with self.subTest(more):
                made = self.reopen({**good, **more})
                self.assertLessEqual(made.limit - self.clock, max(left, chain_run.LEFT_H * HOUR))
                if "left" not in more:
                    self.assertLessEqual(made.limit - self.clock, chain_run.SPAN_H * HOUR)
                self.assertLessEqual(made.ready - self.clock, 1800)

    def test_odd_numbers_are_not_believed(self):
        self.begin(RUN)
        self.go()
        for key in ("spent", "base", "breaks", "gives", "still", "early", "short", "rounds"):
            for odd in ("3", None, 1.5, True, -1):
                saved = self.cut()
                saved["progress"]["parts"][0][key] = odd
                self.assertIsNone(Runner.resume(saved, NOW), (key, odd))

    def test_how_it_is_written(self):
        """存它的那一头照这几格的名字和样子收，对不上就不存。"""
        self.begin(RUN, Item(HUNT, hours=8))
        self.gaps(count=3)
        saved = self.cut()
        for key, plain in (("id", str), ("list", dict), ("index", int), ("progress", dict), ("deadline", float), ("rescues", int), ("restarts", int), ("halted", str)):
            self.assertIs(plain, type(saved[key]), key)
        self.assertEqual((3, 0), (saved["rescues"], saved["restarts"]))
        self.assertIsNone(saved["hours_left"], "跑图说不出还剩几小时")
        self.assertAlmostEqual((NOW + timedelta(seconds=self.run.limit - 1000)).timestamp(), saved["deadline"], delta=1)
        made = self.reopen(saved)
        self.assertEqual((saved["id"], self.run.limit), (made.id, made.limit))

    def test_nothing_to_go_on_with(self):
        self.assertEqual({}, self.run.snapshot())
        self.begin(RUN, off=True)
        good = self.cut()
        self.go()
        self.end()
        self.assertEqual({}, self.run.snapshot(), "正要关机的，重开以后不再关")
        for bad in (None, {}, 3, {**good, "v": 9}, {**good, "index": 5}, {**good, "progress": {"parts": [], "rows": []}}, {**good, "state": "count"}, {**good, "deadline": "坏的"}, {**good, "list": {**good["list"], "items": [{"kind": "没有这一样"}]}}):
            with self.subTest(bad=bad):
                self.assertIsNone(Runner.resume(bad, NOW))

    def test_the_time_ran_out_while_it_was_off(self):
        self.begin(RUN)
        self.go()
        self.run = self.reopen(self.cut(), 20 * HOUR)
        self.beat()
        self.assertEqual(("stuck", 1), (self.run.state, len(self.starts)))

    def test_put_in_the_place_of_the_old_one(self):
        self.begin(RUN)
        made = self.reopen(self.cut())
        with patch.object(chain_run, "_runner", None):
            chain_run.put(made)
            self.assertIs(made, chain_run.runner())
            made.bring_back(None, {"at": "", "names": []}, self.host)
            self.assertEqual("retry", made.state, "接着做的，不能又写一句「上回的没做完」")


class Words(unittest.TestCase):
    def test_nothing_reads_like_a_manual(self):
        from tests.test_ui_texts import JARGON
        for key in ("retry", "retry_line", "retry_clean", "no_move", "too_long", "hung", "odd", "broke", "redo", "cut_off", "used_up", "halts", "early", "try", "over_rescues"):
            text = TEXTS[f"chain.{key}"]
            self.assertEqual([], [word for word in (*JARGON, "自救", "重试", "异常") if word in text], key)


del Walk                                                       # 引进来只当底子，别在这里又跑一遍


if __name__ == "__main__":
    unittest.main()
