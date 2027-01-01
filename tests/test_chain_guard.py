"""挂机单子和存盘、看着软件的小程序之间接线的一层：几时存、几时叫它看着、几时说不用看了，重新打开时接不接。钟、小程序、登记都是假的。"""
import os

os.environ["KIBO_NEVER_SHUT_DOWN"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo import account, chain_save as cs, guardian as g, health, hunt_loop, kicked, outfit
from src.kibo.chain import EGG, HUNT, RUN, WAIT, Item
from src.tasks import hunt_hands
from src.ui import actions, chain_guard, chain_kinds as kinds, chain_run
from src.ui.desk import Desk
from src.ui.hunting import Hunting
from tests.test_chain_run import Walk, facts
from tests.test_guardian import Boot

WALL = 1_798_000_000.


class Link:
    """假的小程序：叫过什么都记着。"""

    def __init__(self):
        self.did, self.watching, self.resume, self.armed, self.beats, self.task, self.fresh, self.left = [], False, False, "", 0, None, True, 0

    def begin(self, number, back, boot=False):
        self.did.append(("begin", back, boot))
        self.watching, self.resume = True, False
        return True

    def beat(self, task=None, desk=False):
        self.beats, self.task, self.desk = self.beats + 1, task, desk

    def _final(self, *what):
        self.did.append(what)
        self.watching = False

    def over(self, why="done"): self._final("over", why)
    def stopped(self): self._final("stopped")
    def updating(self): self._final("updating") if self.watching else None

    def kicked(self, why):
        cs.mark_kicked(why, self.folder)
        self._final("kicked", why)

    def leave_app(self): self.left += 1

    def fresh_start(self, reason, state, account, leave):
        self.did.append(("fresh", reason))
        self.state = state
        (leave or self.leave_app)()
        return self.fresh


class Kept(Walk):
    def setUp(self):
        super().setUp()
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        self.folder = Path(room.name) / "user_data" / "unattended"
        self.link = Link()
        self.link.folder = self.folder
        self.who, self.sure, self.busy, self.held = "号一", True, False, None
        self.boot = Boot()
        for one in (patch.object(g, "_boot", return_value=self.boot), patch.object(actions, "updating", lambda: self.busy), patch.object(kicked, "held", lambda: self.held), patch.object(cs.os, "fsync"),
                    patch.object(health, "note"), patch.object(account, "_keeper", NS(again=lambda: True)), patch.object(account, "proven", lambda: self.who if self.sure else ""),
                    patch.object(account, "at", lambda *_: NS(tag=self.who, now=self.who, known=[dict(id=one) for one in ("号一", "号二")], title=lambda one: one)), patch.object(account, "_meant", lambda: "")):
            self.enterContext(one)
        self.wall = lambda: WALL + self.clock
        self.keep = self.made()
        self.run.restart = lambda why: self.keep.fresh(self.run, self.f, why)

    def made(self):
        return chain_guard.Keep(self.folder, self.link, lambda: self.clock, self.wall, lambda: self.who)

    def beat(self, seconds=1., **more):
        super().beat(seconds, **more)
        self.keep.look(self.run, self.f)
        return self.run.state

    def saved(self, who=None):
        return cs.load(who, self.folder)

    def file(self, there=True):
        """kicked.json，真的是 kicked.py 写的。"""
        path = self.folder.parent / cs.SIGNED_OUT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", "utf-8") if there else path.unlink()

    def reopen(self, left=None, asked=True):
        """软件重新打开：新的单子、新的接线。"""
        self.link, self.keep = Link(), None
        self.link.folder, self.link.resume, self.link.watching = self.folder, asked, asked
        account.expect(lambda: "")
        self.keep = self.made()
        return self.keep.take_up(left)


class Saving(Kept):
    def test_from_the_first_to_the_last(self):
        self.begin(RUN, EGG)
        self.beat()
        self.assertEqual([("begin", True, False)], self.link.did)
        self.assertEqual(("", 0, "号一"), (self.saved().why, self.saved().state["index"], self.saved().account))
        self.go(3)
        self.end()
        self.assertEqual(1, self.saved().state["index"], "一换一样就存")
        self.go()
        self.end()
        self.assertEqual([("begin", True, False), ("over", "done")], self.link.did)
        self.assertEqual("none", self.saved().why)
        before = self.link.beats
        self.beat(5)
        self.assertEqual(before, self.link.beats, "没有单子的时候什么都不做")

    def test_every_minute(self):
        self.begin(Item(HUNT, hours=8))
        self.go()
        with patch.object(cs, "save", wraps=cs.save) as save:
            for _ in range(600):
                self.beat(1, phase="run")
            self.assertTrue(9 <= save.call_count <= 11, save.call_count)
        self.assertAlmostEqual(8 - 11 / 60, self.saved().state["hours_left"], delta=.04)

    def test_he_skips_one(self):
        """他点了跳过：当场存。没停好软件就没了，接回来是下一样。"""
        self.begin(RUN, EGG)
        self.go(3)
        self.run.skip()
        self.keep.look(self.run, self.f)
        self.assertEqual((1, "skipped"), (self.saved().state["index"], self.saved().state["progress"]["rows"][0]["how"]))

    def test_a_file_that_is_busy(self):
        """存着的那份正被别的程序开着：在界面线程里最多等几十毫秒，隔一阵再来，同一句警告只写一次。单子一变马上再试。"""
        self.begin(Item(HUNT, hours=8), EGG)
        self.go()
        self.clock += 61
        with patch.object(cs, "replace", side_effect=PermissionError) as swap, self.assertLogs(cs.logger, "WARNING") as log:
            for _ in range(120):
                self.beat(.5, phase="run")
            self.assertTrue(2 <= swap.call_count <= 4, swap.call_count)
            self.assertLessEqual(max(call.args[2] for call in swap.call_args_list), 2)
            self.assertEqual(1, len(log.output))
            before = swap.call_count
            self.end("help:dropped")
            self.assertEqual(before + 1, swap.call_count, "样子变了，不等")
            self.run._used_up()
            self.beat(.5)
            self.assertGreater(swap.call_args.args[2], 2, "全停了的一定要写成，多试几下")
        self.clock += 30
        self.beat()
        self.assertEqual("halted", self.saved().why)

    def test_he_stops(self):
        self.begin(RUN)
        self.go()
        self.clock += 1
        actions.stop_all()
        self.beat(1, phase="run")                                # 还没停好
        self.assertEqual(("stopped",), self.link.did[-1])
        self.assertEqual("none", self.saved().why)
        self.beat(1, ending="")
        self.beat(40)
        self.assertEqual(1, self.link.did.count(("stopped",)))
        self.assertEqual(("stopped",), self.link.did[-1])

    def test_waiting_for_him_to_come(self):
        """试到头了停着等他：存着的写明全停，不许自己接；他点了接着做，又重新看着。"""
        self.begin(RUN)
        self.go()
        self.end("help:dropped")
        self.run._used_up()
        self.beat()
        self.assertEqual("halted", self.saved().why)
        self.link.over("session")                                # 小程序自己先退了
        self.beat(60)
        self.assertEqual(("over", "session"), self.link.did[-1], "停着的时候不用再叫它")
        self.run.go_on()
        self.beat(1)
        self.assertEqual(("begin", True, False), self.link.did[-1])
        self.assertEqual("", self.saved().why)

    def test_getting_a_new_version(self):
        """正在换新版：不看了，由更新程序重开；没换成的，接着看。"""
        self.begin(RUN, at="04:05")
        self.beat()
        self.busy = True
        self.beat(60)
        self.beat(60)
        self.assertEqual([("begin", True, False), ("updating",)], self.link.did)
        self.assertIs(False, self.keep.fresh(self.run, self.f, "冻住了"))
        self.busy = False
        self.beat(60)
        self.assertEqual(("begin", True, False), self.link.did[-1])

    def test_his_own_desktop_and_the_switch(self):
        self.f = facts(where="desk")
        self.begin(RUN, at="04:05")
        self.beat()
        self.assertEqual(("begin", False, False), self.link.did[-1])
        self.keep.boot = lambda: True                            # 做到一半他勾了「开机自动打开」
        self.beat()
        self.assertEqual(("begin", False, True), self.link.did[-1])
        self.beat(60)
        self.assertEqual(2, len(self.link.did))

    def test_the_little_program_does_not_start(self):
        """叫不起来的隔一阵再试，不是每一拍都试。"""
        self.link.begin = Mock(return_value=False)
        self.begin(RUN, at="04:05")
        for _ in range(61):
            self.beat()
        self.assertEqual(3, self.link.begin.call_count)

    def test_writes_one_line_every_ten_minutes(self):
        self.beat(3600)
        self.begin(RUN, at="04:05")
        with patch.object(chain_guard, "Thread") as thread:
            for _ in range(3600):
                self.beat()
            self.assertEqual(6, thread.call_count)
            self.run.cancel()
            self.beat(6000)
            self.assertEqual(6, thread.call_count, "没有单子在做就不写")

    def test_the_one_switch_turns_it_all_off(self):
        """chain_run.TRIES 关掉就回到老规矩：不存、不看、软件没了就作废。"""
        with patch.object(chain_run, "TRIES", False):
            self.begin(RUN)
            self.go()
            self.assertEqual(([], "none"), (self.link.did, self.saved().why))
            self.link.resume = self.link.watching = True
            self.assertEqual((None, None), self.keep.take_up({"at": "", "names": []}))
            self.assertEqual([("over", "off")], self.link.did)

    def test_closed_in_tests(self):
        with patch.dict(os.environ, {g.NEVER: "1"}):
            keep = chain_guard.Keep(None, self.link, lambda: self.clock)
            self.begin(RUN)
            keep.look(self.run, self.f)
            self.assertEqual((None, None), keep.take_up({"at": "", "names": []}))
            self.assertIs(False, keep.fresh(self.run, self.f, ""))
        self.assertEqual([], self.link.did)


class OneMoreList(Kept):
    """号被退出来过；他自己点了开始，游戏还在登录，这一两分钟里又定了一张新单子。"""

    def test_it_is_not_marked(self):
        self.file()
        self.begin(Item(HUNT, hours=8))
        for _ in range(20):
            self.beat()
        self.assertEqual([], self.link.did, "先不叫小程序：它一看到那份记号，就把这张新单子也记死了")
        self.file(False)                                         # 他进了大世界
        self.beat()
        self.assertEqual([("begin", True, False)], self.link.did)
        self.assertEqual("", self.saved().why)


class Account(Kept):
    """单子动起来以后认准的那个游戏号，就是这张单子的号。"""

    def halted(self):
        return self.run.halted(), self.saved().why

    def test_changed_half_way(self):
        self.begin(RUN, EGG)
        self.go(3)
        self.who = "号二"
        self.beat(1, phase="run")
        self.stop.assert_called_once()
        self.assertEqual(("account", "halted"), self.halted(), "这时候软件没了，也不许自己接着做")
        self.assertEqual("号一", self.saved().account, "不改成新的那个")
        self.end("stopped")
        for _ in range(50):
            self.beat(60)
        self.assertEqual(("stuck", 1), (self.run.state, len(self.starts)))
        self.assertIs(False, self.keep.fresh(self.run, self.f, "冻住了"))
        self.run.go_on()                                         # 他说就用这个号
        self.go()
        self.assertEqual((2, "", "号二"), (len(self.starts), self.saved().why, self.saved().account))
        self.stop.assert_called_once()

    def test_changed_while_the_app_was_off(self):
        """刚打开的时候认不出号，名单上还是原来那个：先接着做，进了游戏认准是另一个，马上停。"""
        self.begin(RUN, EGG)
        self.go(3)
        self.sure = False
        made, _told = self.reopen({"at": "", "names": []})
        self.assertEqual("号一", made.who)
        self.run, made.host, self.f = made, self.host, facts(link="off", located=False)
        for _ in range(int(chain_run.BACK_S) + 2):
            self.beat()
        self.assertEqual("号一", account._meant(), "重新打开的也登记上：任务进了游戏、动手以前就会对")
        self.beat(1, phase="run")
        self.assertEqual(("doing", "号一"), (self.run.state, self.saved().account))
        self.who, self.sure = "号二", True
        self.beat(1, phase="run")
        self.assertEqual("account", self.run.halted())
        self.end("stopped")
        self.assertEqual("stuck", self.run.state)

    def test_not_known_at_first(self):
        """一直没认准的，存空的，哪个号都收；头一次认准了再补上。"""
        self.sure = False
        self.begin(RUN)
        self.go(3)
        self.assertEqual("", self.saved().account)
        self.who, self.sure = "号二", True                        # 名单上最后那个是号一，他现在玩的是号二
        self.beat(61, phase="run")
        self.assertEqual(("", "号二"), (self.run.halted(), self.saved().account))

    def test_he_plays_another_one_before_it_is_time(self):
        """等着到点的时候他自己在玩别的号：不停，到点的时候才对。单子还是定的时候那个号的。"""
        self.begin(RUN, at="04:05")
        self.beat()
        self.who = "号二"
        self.beat()
        self.assertEqual(("armed", "号一"), (self.run.state, self.saved().account))

    def test_known_is_saved_at_once(self):
        """认准的那一下就存，不等满一分钟：这中间软件没了，接回来就不知道是谁的。"""
        self.sure = False
        self.begin(RUN)
        self.go(3)
        self.sure = True
        self.beat(1, phase="run")
        self.assertEqual("号一", self.saved().account)

    def test_his_new_choice_does_not_skip_what_the_other_one_flew(self):
        """改成给另一个号做：飞过哪几段是以前那个号的，从头飞。打奇波剩几小时照旧。"""
        for item in (RUN, Item(HUNT, hours=3)):
            with self.subTest(item):
                self.setUp()
                self.begin(item)
                self.go(3, maps=("xysg",), seg=4, total=9, pct=50, hunt=Hunting(kills=3))
                self.who = "号二"
                self.beat(1, phase="run", maps=("xysg",), seg=4, total=9, pct=50, hunt=Hunting(kills=3))
                self.end("stopped", maps=("xysg",), seg=4, total=9, pct=50, hunt=Hunting(kills=3))
                self.assertEqual("stuck", self.run.state)
                before = self.run.part.rest
                self.run.go_on()
                self.go()
                self.assertEqual(kinds.Rest() if item == RUN else before, self.starts[-1][2])
                self.assertTrue(before.seg == 4 if item == RUN else before.minutes)
                self.doCleanups()

    def test_every_list_has_its_own(self):
        self.begin(RUN)
        self.go()
        self.end()
        self.run.ok()
        self.who = "号二"
        self.begin(EGG)
        self.go()
        self.assertEqual(("", "号二"), (self.run.halted(), self.saved().account))


class ForHim(Kept):
    """停着等他来抓特殊奇波：一直等。软件这时候没了，也不重开，那会把游戏关掉。"""

    def test_nothing_takes_it_away(self):
        self.begin(Item(HUNT, hours=1), special=WAIT)
        self.go(5, hunt=Hunting(kills=5))
        self.assertEqual("", self.saved().why)
        self.keep._task = lambda: (True, 9999.)
        for _ in range(200):
            self.beat(30, phase="run", hunt=Hunting(kills=5, caught=True))
        self.assertEqual("halted", self.saved().why)
        self.assertIsNone(self.link.task, "做事的线程在等他，不是卡死")
        self.assertIs(False, self.keep.fresh(self.run, self.f, "冻住了"))
        self.stop.assert_not_called()
        _made, told = self.reopen({"at": "", "names": []}, asked=False)
        self.assertIn("来抓一只特殊奇波", told.why)

    def test_only_a_question(self):
        """流程问了别的话、眼前没有特殊奇波：也等他，可软件没了照样重开。"""
        self.begin(Item(HUNT, hours=1), special=WAIT)
        self.go(5, hunt=Hunting(kills=5))
        for _ in range(10):
            self.beat(60, phase="run", hunt=Hunting(kills=5, ask=("off", "还在不在", ("在", "不在"))))
        self.assertEqual(("", "doing"), (self.saved().why, self.run.state))

    def test_goes_on_after_that(self):
        self.begin(Item(HUNT, hours=1), special=WAIT)
        self.go(5, hunt=Hunting(kills=5))
        self.beat(1, phase="run", hunt=Hunting(kills=5, caught=True))
        self.beat(1, phase="run", hunt=Hunting(kills=5))
        self.assertEqual("", self.saved().why)
        self.assertEqual(1, len(self.link.did), "一直是同一回看着")


class SignedOut(Kept):
    def kick(self):
        self.begin(RUN, EGG)
        self.go()
        self.held = kicked.Out(kicked.KICKED)
        self.file()
        self.end("help:kicked")

    def test_marked_for_good(self):
        self.kick()
        self.assertEqual(("kicked", "kicked"), self.link.did[-1])
        self.assertEqual("kicked", self.saved().why)
        beats = self.link.beats
        for _ in range(100):
            self.beat(60)
        self.assertEqual((1, beats), (self.link.did.count(("kicked", "kicked")), self.link.beats))
        self.assertIs(False, self.keep.fresh(self.run, self.f, "冻住了"))
        self.run.cancel()
        self.beat()
        self.assertEqual("kicked", self.saved().why, "他点了不做了，记号也留着")

    def test_only_he_can_take_it_up_again(self):
        """他亲手点了接着做、真的进了游戏，那份记号才没用了。光是点了、还没进去的不算。"""
        self.kick()
        self.run.go_on()
        self.held = None                                         # kicked.held：他点的那一趟还在做
        self.beat(1)
        self.beat(5, phase="boot")
        self.assertEqual(("kicked", "kicked"), self.link.did[-1])
        self.assertEqual("kicked", self.saved().why)
        self.file(False)                                         # kicked.entered：进了大世界
        self.beat(1, phase="run")
        self.assertEqual(("begin", True, False), self.link.did[-1])
        self.assertEqual("", self.saved().why)

    def test_before_it_was_time(self):
        """等着到点的时候号被退出来了：一样记死。"""
        self.begin(RUN, at="04:05")
        self.beat()
        self.held = kicked.Out(kicked.BARRED)
        self.beat()
        self.assertEqual("kicked", self.saved().why)


class Fresh(Kept):
    def test_saves_what_comes_after(self):
        """第三回整套重开：存下来的正好是重开以后要做的。"""
        self.begin(RUN)
        for _ in range(3):
            self.go()
            self.end("help:dropped")
            if self.run.clean:
                break
            self.clock = self.run.ready
        self.assertTrue(self.run.clean)
        self.assertEqual(("fresh", "游戏掉线了"), self.link.did[-1])
        self.assertTrue(self.link.state["clean"])
        self.assertEqual((1, 1), (self.link.left, self.link.state["restarts"]))

    def test_lets_go_of_the_keys_first(self):
        """用自己的桌面：先停下、松了键再退。这一下停止是我们叫的，不算他按的。"""
        self.f = facts(where="desk")
        self.begin(RUN)
        self.go(where="desk")
        did = []
        self.link.leave_app = lambda: did.append("退")
        with patch.object(actions, "release_keys", lambda: did.append("松")):
            self.assertTrue(self.keep.fresh(self.run, self.f, "叫它停，它一直没停好"))
        self.stop.assert_called_once_with(at_once=True, why="叫它停，它一直没停好")
        self.assertEqual(["松", "退"], did)
        self.assertTrue(self.run.goes_on())
        self.clock += 1
        actions.stop_all()
        self.assertFalse(self.run.goes_on(), "他后来按的照样算")

    def test_release_keys(self):
        lifted = []
        task = NS(config={"前进键": "w"}, _pressed={"w", "space"}, _child=None, _force_release=lifted.append)
        with patch.object(actions, "_task", lambda: task):
            actions.release_keys()
            self.assertEqual({"w", "space"}, set(lifted))
            task._child = object()
            lifted.clear()
            actions.release_keys()
            self.assertEqual([], lifted, "在后台跑的由助手松")


class TakeUp(Kept):
    def cut(self, *ids, **more):
        """做完一样、第二样做到一半，软件没了。"""
        self.begin(RUN, Item(HUNT, hours=3), EGG, **more)
        self.go(30)
        self.end(found=1)
        self.go(40)
        self.beat(1, phase="run")

    def test_goes_on(self):
        self.cut()
        self.clock += 600
        made, told = self.reopen({"at": "", "names": []})
        self.assertIsNone(told)
        self.assertEqual(("retry", 1, True), (made.state, made.i, made.back))
        self.assertEqual(60, made.ready - self.clock)
        self.run, made.host, self.f = made, self.host, facts()
        self.beat()
        self.assertEqual([("begin", True, False)], self.link.did, "接上了，马上说一声，别被当成卡死")
        self.beat(chain_run.BACK_S - 5)
        self.assertEqual(2, len(self.starts), "先倒数")
        self.beat(5)
        self.go()
        self.assertEqual((HUNT, True), (self.starts[-1][0], self.starts[-1][4]))
        self.assertAlmostEqual(41, self.starts[-1][2].minutes, delta=1)

    def test_he_opened_it_himself(self):
        """没带「接着做」，是他自己打开的：人就在跟前，不自己动，只说做过哪几样。"""
        self.cut()
        made, told = self.reopen({"at": "2026-12-29 22:53", "names": ["跑图"]}, asked=False)
        self.assertIsNone(made)
        self.assertEqual(("closed", [(RUN, "done")], 1), (told.how, [(row.kind, row.how) for row in told.rows], told.found))
        self.assertIn("2026-12-29 22:53 定的", told.why)
        self.assertEqual("none", self.saved().why)
        self.assertIs(False, self.boot.on, "开机那一条也删了")

    def test_not_this_time(self):
        for why, words in (("late", "断了太久"), ("account", "另一个游戏号"), ("kicked", "没有自己登回去"), ("version", ""), ("halted", "")):
            with self.subTest(why):
                self.setUp()
                self.cut()
                if why == "late":
                    self.clock += 12 * 3600 + 60
                elif why == "account":
                    self.who = "号二"
                elif why == "kicked":
                    self.file()
                elif why == "version":
                    for name in (cs.FILE, cs.OLD):
                        (self.folder / name).write_text(json.dumps({"version": 99}), "utf-8")
                else:
                    self.run._used_up()
                    self.beat()
                made, told = self.reopen({"at": "", "names": []})
                self.assertIsNone(made)
                self.assertEqual(("over", why), self.link.did[-1], "一定要说一声，不然七分钟后被当成卡死")
                if words:
                    self.assertIn(words, told.why)
                self.assertEqual("kicked" if why == "kicked" else "none", self.saved().why)
                self.doCleanups()

    def test_nothing_was_left(self):
        self.assertEqual((None, None), self.reopen(None, asked=False))
        self.assertEqual((None, None), self.reopen({"at": "", "names": []}, asked=False))

    def test_the_summary_reads_well(self):
        self.cut()
        _made, told = self.reopen({"at": "2026-12-29 22:53", "names": []}, asked=False)
        fresh = chain_run.Runner(clock=lambda: self.clock)
        fresh.bring_back(None, {"at": "", "names": []}, self.host, told)
        now = fresh.look(self.f)
        self.assertEqual(("over", "上回的单子没做完"), (now.state, now.title))
        self.assertEqual("done", now.rows[0].state)
        self.assertNotIn("， 结束", now.line)


class Alive(Kept):
    """做事的那条线程还动不动。"""

    def test_connected_to_the_desktop(self):
        """软件连着后台桌面的时候才说，小程序照它记是几号。"""
        self.begin(RUN)
        for where, live, want in (("back", False, False), ("back", True, True), ("desk", True, False)):
            self.beat(1, phase="run", where=where, desk=Desk(live=live))
            self.assertIs(want, self.link.desk)

    def look(self, **more):
        watch = NS(stopped=False, paused=lambda: False, clock=lambda: self.clock, last=self.clock - 50, **{})
        for key, value in more.items():
            setattr(watch, key, value)
        with patch.object(actions, "_task", lambda: NS(_stall=watch)):
            return self.keep._task()

    def test_what_it_says(self):
        self.enterContext(patch("ok.og.executor", NS(thread=None), create=True))
        self.assertEqual((True, 50.), self.look())
        self.assertIsNone(self.look(paused=lambda: True), "他按了暂停")
        self.assertIsNone(self.look(stopped=True), "已经退出来了")
        with patch.object(actions, "_task", lambda: None):
            self.assertIsNone(self.keep._task())

    def test_the_thread_is_gone(self):
        self.enterContext(patch("ok.og.executor", NS(thread=NS(is_alive=lambda: False)), create=True))
        self.keep._task()
        self.clock += 700
        self.assertEqual((False, 700.), self.keep._task())


class Owes(unittest.TestCase):
    """世界等级、编队还欠不欠着：看的是流程自己记的那两份账。"""

    def setUp(self):
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        self.state = Path(room.name) / "hunt_state.json"
        self.given = True
        for one in (patch.object(hunt_hands, "STATE", self.state), patch.object(kinds, "_live", lambda window=None: None), patch.object(outfit, "FILE", Path(room.name) / "outfit.json"),
                    patch.object(kinds.consent, "given", lambda *who: self.given)):
            self.enterContext(one)

    def item(self, **more):
        return Item(HUNT, order={"region": "xysg", "wants": [["500002", True]], **more})

    def test_the_level(self):
        self.assertFalse(kinds.owes(self.item()))
        self.state.write_text(json.dumps({"schema": hunt_loop.SCHEMA, "ledger": {"restore": {"xysg": {"original": 4, "ours": [1]}}}}), "utf-8")
        self.assertTrue(kinds.owes(self.item()))
        self.assertFalse(kinds.owes(self.item(region="fls")), "别的图欠的，这一样还不了")
        self.assertFalse(kinds.owes(self.item(tiers=False, dress=False)), "单子上写着不动等级")

    def test_the_team(self):
        with patch.object(outfit.Wardrobe, "owed", lambda robe: ("甲带着乙", {})):
            self.assertTrue(kinds.owes(self.item(dress=True)))
            self.assertFalse(kinds.owes(self.item(dress=False)))
            self.given = False
            self.assertFalse(kinds.owes(self.item(dress=True)), "点头收回了的不动")
        with patch.object(outfit.Wardrobe, "owed", side_effect=outfit.Astray("写坏了")):
            self.given = True
            self.assertFalse(kinds.owes(self.item(dress=True)))


class Health(unittest.TestCase):
    def test_memory_is_real(self):
        """真的问一次 Windows：自己占多少，和别的办法问来的差不多。"""
        import psutil
        mine, game = health.memory()
        self.assertIsInstance(game, int)
        self.assertAlmostEqual(psutil.Process().memory_info().rss, mine, delta=mine * .2)
        self.assertEqual(None, health.memory(pid=2)[0], "没有这个进程")

    def test_the_line(self):
        with patch.object(health, "memory", lambda: (812 << 20, 6120 << 20)), patch.object(shutil, "disk_usage", lambda root: NS(free=120 << 30)), patch.object(health, "latency", lambda: "43ms"):
            self.assertEqual("挂机中：软件内存 812 MB，游戏内存 6120 MB，硬盘还剩 120.0 GB，网络延迟 43ms", health.line())
        with patch.object(health, "memory", lambda: (None, 0)), patch.object(shutil, "disk_usage", side_effect=OSError), patch.object(health, "latency", lambda: ""):
            self.assertEqual("挂机中：软件内存 不知道，游戏内存 没开着，硬盘还剩 不知道", health.line())

    def test_latency_only_if_known(self):
        task = NS(_lag_last=("43ms", 1000.))
        with patch("ok.og.executor", NS(get_task_by_class_name=lambda name: task), create=True):
            self.assertEqual("43ms", health.latency(lambda: 1100.))
            self.assertEqual("", health.latency(lambda: 1700.), "太久以前的")
            del task._lag_last
            self.assertEqual("", health.latency(lambda: 1100.))

    def test_never_in_the_way(self):
        with patch.object(health, "line", side_effect=RuntimeError("坏了")), self.assertLogs(health.logger, "WARNING"):
            health.note()


if __name__ == "__main__":
    unittest.main()
