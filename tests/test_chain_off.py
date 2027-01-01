"""挂机单子几时关机：「都做完就关机」要每一样都真的做完；「没做完也关」才管没做完的；等他来的时候哪个勾都不关。
钟、外壳、开始、关机都是假的，一次都不会真的关这台电脑。约定见 docs/spec/chain.md「做完关机」。"""
import os

os.environ["KIBO_NEVER_SHUT_DOWN"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from src.kibo import chain, kicked
from src.kibo.chain import CHEST, EGG, HUNT, NEXT, RUN, WAIT, Item, Plan
from src.ui import actions, chain_kinds as kinds, chain_run
from src.ui.hunting import Hunting
from src.ui.ui_state import Chore
from tests.test_chain_rescue import EARLY, FULL, Night
from tests.test_chain_run import OLD, TRIED, facts


class Ends(Night):
    def setUp(self):
        super().setUp()
        self.owed = False
        self.enterContext(patch.object(kinds, "owes", lambda item: self.owed))

    def one(self, ending="done", **more):
        self.go()
        return self.end(ending, **more)

    def stays(self, *words):
        """没关，而且一句话说清楚为什么；电脑照平时那样能睡了。"""
        self.assertIn(self.run.state, ("over", "stuck"))
        line = self.run.look(self.f).line
        for word in (*words, "没有关机"):
            self.assertIn(word, line)
            self.assertIn(word, self.run.stays_on(), "手机上写的是这一句")
        self.awake.assert_called_with(False)
        for _ in range(100):
            self.beat(60)
        self.off.assert_not_called()
        self.assertEqual(0, self.host.left)

    def leaves(self, end="done"):
        self.assertEqual(("count", end), (self.run.state, self.run.end))
        self.assertEqual("", self.run.stays_on())
        for _ in range(3):
            self.beat(chain_run.COUNT_S)
        self.off.assert_called_once_with()


class EveryOne(Ends):
    """只勾了「都做完就关机」。"""

    def test_every_one_done(self):
        self.begin(RUN, EGG, CHEST, Item(HUNT, hours=1), off=True)
        for told in ("跑完了，但有路段没到终点：新芽山谷", "捡蛋结束：3 个没捡成", "捡宝箱结束：今天没有 5 处，没看清 13 处"):
            self.one(told=told)
        self.go(61, hunt=Hunting(kills=50))
        self.end(hunt=Hunting(kills=50), told=FULL)
        self.assertEqual(["done"] * 4, [row.how for row in self.run.rows])
        self.leaves()

    def test_one_not_done(self):
        """走到了头、别的都做成了，有一样没做成：不关，说是哪一样。"""
        self.begin(RUN, EGG, off=True)
        self.one("help:hungry")
        self.one()
        self.assertEqual([(RUN, "failed"), (EGG, "done")], self.did())
        self.stays("跑图")
        self.assertNotIn("捡蛋", self.run.stays_on())
        self.assertIn("没有关机", self.host.told[-1][0], "右下角弹的也说")

    def test_made_up_for_later(self):
        """头一回没做成，走到头补成了：都做完了。"""
        self.begin(RUN, EGG, off=True)
        self.one("help:portal")
        self.one()
        self.assertEqual("retry", self.run.state)
        self.one()
        self.leaves()

    def test_farming_that_stopped_early(self):
        """反复打奇波打倒过几只，可没打满：不算做完。"""
        from src.kibo.hunt_loop import NOWHERE
        self.begin(Item(HUNT, hours=3), EGG, off=True)
        self.go(5, hunt=Hunting(kills=9))
        self.end(hunt=Hunting(kills=9), told=NOWHERE)
        self.one()
        self.stays("反复打奇波")

    @OLD
    def test_farming_that_stopped_early_the_old_way(self):
        """「自己想办法」关着的时候也一样。"""
        self.begin(Item(HUNT, hours=3), EGG, off=True)
        self.go(5, hunt=Hunting(kills=0))
        self.beat(1, phase="run", hunt=Hunting(kills=9))
        self.end(hunt=Hunting(kills=9), told=EARLY)
        self.one()
        self.stays("反复打奇波")

    def test_farming_that_ended_while_the_list_was_broken(self):
        """单子自己那一拍出错、说不出做成什么样：没打满的不能当成做完了。"""
        for told, how in ((EARLY, "failed"), (FULL, "done")):
            with self.subTest(told):
                self.setUp()
                self.begin(Item(HUNT, hours=3), off=True)
                self.go(hunt=Hunting(kills=9))
                self.f = facts(ending="done", told=told, hunt=Hunting(kills=9))
                for _ in range(13):
                    self.clock += 1
                    self.run.broke(RuntimeError("坏了"), self.f) if self.run.state == "doing" else None
                self.assertEqual([(HUNT, how)], self.did())
                self.doCleanups()

    def test_he_skipped_one(self):
        for when in ("doing", "retry"):
            with self.subTest(when):
                self.setUp()
                self.begin(RUN, EGG, off=True)
                self.go()
                if when == "retry":
                    self.end("help:dropped")
                self.run.skip()
                self.end("stopped")
                self.one()
                self.assertEqual([(RUN, "skipped"), (EGG, "done")], self.did())
                self.leaves()
                self.doCleanups()

    def test_he_skipped_everything(self):
        self.begin(RUN, off=True, off_anyway=True)
        self.one("help:dropped")
        self.run.skip()
        self.end("stopped")
        self.assertEqual([(RUN, "skipped")], self.did())
        self.stays("一样都没做成")

    def test_he_picked_one_special_is_enough(self):
        """单子上选了「记下位置，做下一样」：碰到一只就收工是他定的，算做完。"""
        self.begin(HUNT, special=NEXT, off=True)
        self.go(hunt=Hunting(kills=1))
        self.run._cut("done", "碰到一只特殊奇波，记下位置了", "")
        self.end("stopped", hunt=Hunting(kills=1))
        self.leaves()

    def test_skipped_because_he_has_not_said(self):
        """外服先试过的、他还没说做对没有：软件跳过的，不是他跳过的。"""
        with patch.object(kinds, "troubles", lambda plan, f, timed=False: TRIED if self.tried and plan.items[0].kind == EGG else ()), patch.object(actions, "doubt", lambda job: ("问他", "zh-TW") if job == EGG else ()):
            for anyway in (False, True):
                with self.subTest(anyway):
                    self.tried = False
                    self.begin(RUN, EGG, off=True, off_anyway=anyway)
                    self.tried = True
                    self.one()
                    self.beat(5)
                    self.assertEqual([(RUN, "done"), (EGG, "skipped")], self.did())
                    if anyway:
                        self.assertNotIn("都做完了", self.run.look(self.f).line)
                        self.leaves()
                    else:
                        self.stays("捡蛋")
                        self.run.ok()

    def test_never_set_off(self):
        """一个都没去、不是因为没有：捡蛋没有地形、头还没点。这种任务也说「做完了」。"""
        for told in ("新芽山谷：没有这张图的地形资料，或者没打开贴地飞行，不敢降到蛋巢旁边，不捡了", "没有去捡宝箱：你收回了同意"):
            with self.subTest(told):
                self.setUp()
                self.begin(EGG, RUN, off=True)
                self.one(told=told)
                self.one()
                self.assertEqual([(EGG, "failed"), (RUN, "done")], self.did())
                self.stays("捡蛋")
                self.doCleanups()
        source = (Path(chain_run.__file__).resolve().parents[1] / "tasks/KiboRouteTask.py").read_text(encoding="utf-8")
        for words in chain_run.NOT_WENT:
            self.assertIn(words, source)

    def test_broke_off_before_the_first_one(self):
        """捡宝箱还没飞到第一处就断了、头没点：任务也说「做完了」，话里写着中途停下。"""
        for told in ("去捡宝箱，中途停下了：读不出地图在哪", "让软件自己捡蛋，第一次要你点头：在「地图」点「去捡蛋」"):
            with self.subTest(told):
                self.setUp()
                self.begin(CHEST, RUN, off=True)
                self.one(told=told)
                self.one()
                self.assertEqual([(CHEST, "failed"), (RUN, "done")], self.did())
                self.stays("捡宝箱")
                self.doCleanups()

    def test_farming_that_was_only_a_trial(self):
        """外服头一回只试一圈就收工：单子上写的是打 3 小时，没打满。"""
        for anyway in (False, True):
            with self.subTest(anyway):
                self.setUp()
                self.tried = False
                with patch.object(actions, "doubt", lambda job: ("问他", "zh-TW") if job == HUNT and self.tried else ()):
                    self.begin(Item(HUNT, hours=3), EGG, off=True, off_anyway=anyway)
                    self.go(8, hunt=Hunting(kills=12))
                    self.tried = True
                    self.end(hunt=Hunting(kills=12), told="先试的那一圈打完了。这次用了 8 分")
                    self.one()
                    self.assertEqual([(HUNT, "done"), (EGG, "done")], self.did())
                    self.leaves() if anyway else self.stays("反复打奇波")
                self.doCleanups()

    def test_nothing_there_today_is_done(self):
        for told in ("新芽山谷：还不知道哪个蛋巢有蛋。先跑一趟这张图，路过时会认出来", "新芽山谷：剩下的 2 个蛋软件去不了，要自己去捡。「地图」上画着", "没捡完（有宝箱要花东西才能开）：新芽山谷，开了 3 个"):
            with self.subTest(told):
                self.setUp()
                self.begin(EGG, off=True)
                self.one(told=told)
                self.leaves()
                self.doCleanups()

    def test_the_time_ran_out(self):
        self.begin(RUN, EGG, off=True)
        self.live(chain_run.SPAN_H + 2, "help:dropped")
        self.assertEqual("stuck", self.run.state)
        self.stays()

    def test_cut_off_and_taken_up_again(self):
        """软件断过一回、重新打开接着做完的，两个勾都还在，照样算。"""
        for bad in (False, True):
            with self.subTest(bad):
                self.setUp()
                self.begin(RUN, EGG, off=True)
                self.one("help:hungry" if bad else "done")
                self.beat()
                self.run = self.reopen(json.loads(json.dumps(self.run.snapshot())))
                self.one()
                self.stays("跑图") if bad else self.leaves()
                self.doCleanups()


class Anyway(Ends):
    """另外勾了「没做完也关」。"""

    def test_one_not_done(self):
        self.begin(RUN, EGG, off=True, off_anyway=True)
        self.one("help:hungry")
        self.one()
        line = self.run.look(self.f).line
        self.assertIn("没做完也关", line)
        self.assertNotIn("都做完了", line)
        self.assertTrue(self.run.partly)
        self.leaves()

    def test_nothing_done(self):
        self.begin(RUN, off=True, off_anyway=True)
        self.one("help:hungry")
        self.assertIn(self.run.rows[0].why, self.run.look(self.f).line)
        self.leaves("stuck")

    def test_the_time_ran_out(self):
        self.begin(RUN, EGG, off=True, off_anyway=True)
        self.live(chain_run.SPAN_H + 2, "help:dropped")
        self.assertEqual(("off", "stuck"), (self.run.state, self.run.end))

    def test_an_old_list_means_the_same(self):
        """早先存着的单子勾过「出错了也关机」的，就是现在的「没做完也关」。"""
        saved = {"at": "", "items": [{"kind": RUN, "map": "两图都跑", "hours": 3, "order": {}}], "special": "on", "off": True, "off_anyway": True}
        plan = Plan.of(saved, (RUN,))
        self.assertEqual((True, True), (plan.off, plan.off_anyway))
        self.assertEqual(saved, {key: value for key, value in plan.row().items() if key in saved})          # 后来加的几格（循环到几时、自动抓）照没写过的样子


class Never(Ends):
    """两个勾都勾着也不关。"""

    def test_waits_for_him(self):
        for ending, more in (("help:kicked", {}), ("help:barred", {}), ("found", dict(special=WAIT))):
            with self.subTest(ending):
                self.setUp()
                self.begin(RUN, EGG, off=True, off_anyway=True, **more)
                self.one(ending)
                self.assertEqual("stuck", self.run.state)
                self.stays()
                self.doCleanups()

    def test_paid_screen_twice(self):
        """重开过还是付费画面，全停了等他：不关。"""
        self.begin(RUN, off=True, off_anyway=True)
        for _ in range(2):
            self.one("help:popup", ending_text="遇到氪金画面")
        self.assertEqual("stuck", self.run.state)
        self.stays()

    def test_signed_in_elsewhere(self):
        """最后一样做完了，号又在别处登录了：那边有人在玩。"""
        self.begin(RUN, off=True, off_anyway=True)
        self.go()
        self.held = kicked.Out(kicked.KICKED)
        self.end()
        self.assertEqual("over", self.run.state)
        self.stays("别的设备上登录了")
        self.assertEqual("这个号在别的设备上登录了，所以没有关机。", self.run.stays_on(), "只说缘故，不夹着叫他去做什么")

    def test_the_phone_says_what_it_waits_for(self):
        """停着等他的：手机上那一句也写着是为什么停的，光说「正等着你来」不知道出了什么事。页面上不说两遍。"""
        self.begin(RUN, off=True)
        self.live(chain_run.SPAN_H + 2, "help:dropped")
        self.assertIn("游戏掉线了", self.run.stays_on())
        self.assertEqual(1, self.run.look(self.f).line.count("游戏掉线了"))

    def test_signed_in_elsewhere_between_two(self):
        self.begin(RUN, EGG, off=True, off_anyway=True)
        self.one()
        self.held = kicked.Out(kicked.KICKED)
        self.beat(5)
        self.assertEqual("stuck", self.run.state)
        self.stays()

    def test_level_or_team_not_given_back(self):
        self.begin(Item(HUNT, hours=1), off=True, off_anyway=True)
        self.owed = True
        self.go(61, hunt=Hunting(kills=50))
        self.end(hunt=Hunting(kills=50), told=FULL)
        for _ in range(chain_run.GIVES):
            self.assertIn(self.run.state, ("gap", "retry"), "先自己去调")
            self.one(told="读不出现在是哪一档")
        self.assertEqual("over", self.run.state)
        self.stays("世界等级")

    def test_level_not_given_back_when_the_time_ran_out(self):
        self.begin(HUNT, off=True, off_anyway=True)
        self.owed = True
        self.live(chain_run.SPAN_H + 2, "help:dropped", hunt=Hunting(kills=0))
        self.assertEqual("stuck", self.run.state)
        self.stays("世界等级")

    def test_a_special_one_he_has_not_come_for(self):
        """选了「停下来等我」，捡宝箱时看到一只、没停下来问就做完了：他还不知道，不关。他来过了的才关。"""
        for came in (False, True):
            with self.subTest(came):
                self.setUp()
                self.begin(CHEST, EGG, special=WAIT, off=True, off_anyway=True)
                self.one(found=1)
                if came:
                    self.one("help:kicked")
                    self.assertEqual("stuck", self.run.state)
                    self.run.go_on()
                self.one()
                self.leaves() if came else self.stays("特殊奇波")
                self.doCleanups()

    def test_a_special_one_when_the_flow_broke(self):
        """反复打奇波正等着他来抓，流程自己断了：别的接着做，可是不关。软件断过一回也记得。"""
        self.begin(HUNT, EGG, special=WAIT, off=True, off_anyway=True)
        self.go(hunt=Hunting(kills=1, caught=True))
        self.end("help:hungry", hunt=Hunting(kills=1))
        self.beat()
        self.run = self.reopen(json.loads(json.dumps(self.run.snapshot())))
        self.one()
        self.stays("特殊奇波")

    def test_a_special_one_and_then_it_dropped(self):
        """捡宝箱时看到一只，接着掉线、卡死、软件崩了，再来一回才走到头：那一回没看到新的，可他还是没来过。"""
        for how in ("dropped", "hung", "crashed"):
            with self.subTest(how):
                self.setUp()
                self.begin(CHEST, special=WAIT, off=True, off_anyway=True)
                self.go(found=1)
                if how == "dropped":
                    self.end("help:dropped", found=1)
                elif how == "hung":
                    self.beat(chain_run.IDLE_S + 1, phase="run", found=1)
                    for _ in range(80):
                        self.beat(30, phase="run", found=1)
                        if self.run.state == "retry":
                            break
                    self.f = facts()
                else:
                    self.run = self.reopen(json.loads(json.dumps(self.run.snapshot())))
                self.assertEqual("retry", self.run.state)
                self.one()
                self.stays("特殊奇波")
                self.doCleanups()

    def test_a_special_one_the_flow_gave_up_waiting_for(self):
        """选了「停下来等我」，反复打奇波等了他十分钟没人来，流程自己先放下、接着打满了时长：那只还在等他，不关。以前攒着的那几只不算。"""
        loop = NS(question=None, _answer=None, run={"special": None, "unmet": [["闪光奇波在新芽山谷", "2026-12-29"]]})
        for new, crash in ((False, False), (True, False), (True, True)):
            with self.subTest(new=new, crash=crash), patch.object(actions, "hunting", lambda: loop):
                self.setUp()
                loop.run["unmet"] = loop.run["unmet"][:1]
                self.begin(Item(HUNT, hours=1), special=WAIT, off=True, off_anyway=True)
                self.go(5, hunt=Hunting(kills=3, caught=new))
                if new:
                    loop.run["unmet"] = [*loop.run["unmet"], ["异色奇波在新芽山谷", "2026-12-30"]]
                self.beat(1, phase="run", hunt=Hunting(kills=4))
                if crash:
                    self.run = self.reopen(json.loads(json.dumps(self.run.snapshot())))
                self.go(61, hunt=Hunting(kills=50))
                self.end(hunt=Hunting(kills=50), told=FULL)
                self.stays("特殊奇波") if new else self.leaves()
                self.doCleanups()

    def test_he_skipped_after_seeing_one(self):
        """捡宝箱时看到一只，他在跟前点了「跳过这一样」：人来过了，别的做完照样关。"""
        self.begin(CHEST, EGG, special=WAIT, off=True)
        self.go(found=1)
        self.run.skip()
        self.beat(1, phase="run", found=1)
        self.end("stopped", found=1)
        self.one()
        self.leaves()

    def test_he_skipped_the_one_with_a_special(self):
        """眼前有一只等着他，他点了「跳过这一样」：人来过了，做完照样关。"""
        self.begin(HUNT, EGG, special=WAIT, off=True)
        self.go(hunt=Hunting(kills=1, caught=True))
        self.run.skip()
        self.end("stopped", hunt=Hunting(kills=1))
        self.one()
        self.leaves()

    def test_still_trying(self):
        """正隔着时间再试、正整套重开：不是走到头，不关。"""
        for clean in (False, True):
            with self.subTest(clean):
                self.setUp()
                self.fresh.return_value = clean
                self.begin(RUN, off=True, off_anyway=True)
                self.one("help:popup" if clean else "help:dropped", ending_text="遇到氪金画面" if clean else "")
                self.assertEqual(("retry", clean), (self.run.state, self.run.clean))
                for _ in range(50):
                    self.beat(1)
                    self.assertNotIn(self.run.state, (*chain_run.LEAVING, "off"))
                self.off.assert_not_called()
                self.doCleanups()

    def test_somebody_came_while_it_counted(self):
        self.begin(RUN, off=True)
        self.one()
        self.assertEqual("count", self.run.state)
        self.beat(5, chore=Chore(1, "看一遍家园"))
        self.stays("有人在用")

    def test_windows_would_not(self):
        self.off.return_value = "Windows 给的代码是 5"
        self.begin(RUN, off=True)
        self.one()
        for _ in range(3):
            self.beat(chain_run.COUNT_S)
        self.assertEqual("over", self.run.state)
        self.assertIn("代码是 5", self.run.stays_on())

    def test_missed(self):
        """到点的时候电脑睡着了，没开始：不关，也写着为什么。"""
        self.begin(RUN, at="04:05", off=True, off_anyway=True)
        self.beat(self.run.alarm.due - self.clock + chain.LATE_S + 1)
        self.assertEqual(("over", "missed"), (self.run.state, self.run.report.how))
        self.assertIn("睡着了", self.run.stays_on())

    def test_he_stops_it_while_it_waits_for_him(self):
        self.begin(RUN, off=True)
        self.one("help:kicked")
        self.stays()
        self.run.cancel()
        self.assertEqual(("over", ""), (self.run.state, self.run.stays_on()))

    def test_says_nothing_when_he_did_not_ask(self):
        """没勾关机、他自己点的「别关机」、他停的：不说「没有关机」。"""
        for off, do in ((False, None), (True, "keep_on"), (True, "cancel")):
            with self.subTest(off=off, do=do):
                self.setUp()
                self.begin(RUN, off=off)
                self.go()
                if do == "cancel":
                    self.run.cancel()
                self.end("stopped" if do == "cancel" else "done")
                if do == "keep_on":
                    self.run.keep_on()
                self.assertEqual(("over", ""), (self.run.state, self.run.stays_on()))
                self.assertNotIn("没有关机", self.run.look(self.f).line)
                self.doCleanups()


if __name__ == "__main__":
    unittest.main()
