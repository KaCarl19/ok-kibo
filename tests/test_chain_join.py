"""几条分支各管一样，合到一张挂机单子里还对不对：整张点一次头的卡、单子归哪个号、断了接着做、血少和倒下、没人答、停下来等他、号被挤下线、循环和关机。
真的单子（Runner）、真的流程（HuntLoop）、真的头和账本（写在临时文件里），钟和游戏是假的，一次都不会真的关这台电脑。约定见 docs/spec/chain.md、accounts.md、list-cards.md、hunt.md。"""
import os

os.environ["KIBO_NEVER_SHUT_DOWN"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from datetime import timedelta
import json
import logging
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo import account, capture_plan, chain, kicked, list_cards
from src.kibo.chain import CHEST, EGG, HUNT, NEXT, ON, PART, RUN, WAIT, Item
from src.kibo.channel.orders import winding
from src.kibo import hunt_loop
from src.kibo.hunt_loop import IDLE_S
from src.ui import actions, chain_kinds as kinds, chain_run, hunting
from src.ui.chain_run import Runner
from tests.test_chain_around import HOUR, World, bj
from tests.test_chain_rescue import Night
from tests.test_chain_run import NOW, facts
from tests.test_hunt_alone import Nurse
from tests.test_hunt_loop import UNSURE, make_plan, start


def setUpModule():
    logging.getLogger("src.kibo.hunt_loop").disabled = True


def tearDownModule():
    logging.getLogger("src.kibo.hunt_loop").disabled = False


class Accounts(World):
    """单子、头、画面上认准的是同一份号。"""

    def setUp(self):
        super().setUp()
        self.seen = "甲号"                                    # 画面上认准的是谁，空的是认不出
        self.who.known = [{"id": "甲号长长的"}, {"id": "乙号长长的"}]
        self.who.title = lambda one: one[:2]
        for name, fake in (("_keeper", NS(again=Mock(return_value=True))), ("proven", lambda: self.seen), ("expect", Mock())):
            self.enterContext(patch.object(account, name, fake))

    def switch(self, who):
        self.seen = self.who.tag = who

    def reopen(self, after=60.):
        """软件没了又打开：外壳把存着的号填回来（chain_guard.Keep.take_up）。"""
        who, resume = self.run.who, Runner.resume
        with patch.object(Runner, "resume", lambda *args, **more: resume(*args, **more, who=who)):
            return super().reopen(after)


class CardsAcrossACrash(Accounts):
    def test_no_extra_cards_and_the_same_account(self):
        """开着自动抓，一只用到第二张的时候软件没了；接着做，又碰到它：每只、整张两个数都接着数，还是那个号。"""
        for kind in (RUN, HUNT):
            with self.subTest(kind):
                self.setUp()
                self.specials = [(NOW + timedelta(minutes=10), "甲", "新芽山谷，湖边", ["escaped"] * 2)]
                self.list(Item(kind, hours=3), cards=True, each=3, total=4, cap=4)
                self.until(NOW + timedelta(minutes=12))
                self.assertEqual(2, len(self.thrown()))
                saved = self.reopen()
                self.assertEqual(("甲号", self.run.id), (self.run.who, self.run.nod.list))
                self.specials = [(self.wall() + timedelta(minutes=8), "甲", "新芽山谷，湖边", ["escaped"] * 9),
                                 (self.wall() + timedelta(minutes=11), "乙", "新芽山谷，山顶", ["escaped"] * 9)]
                self.until(self.wall() + timedelta(hours=4))
                self.assertEqual({"甲": 3, "乙": 1}, {one: sum(row["target"] == one for row in self.thrown()) for one in ("甲", "乙")})
                self.assertEqual(4, self.run.report.cards, "结果里写的和账本一样")
                self.assertTrue(saved["nod"])
                self.doCleanups()

    def test_another_account_after_the_crash(self):
        """重新打开以后认准是小号：一样都不开始，头当场作废。他点了接着做，才改成给小号做，一张卡都不用；再换回大号也不认。"""
        self.list(RUN, EGG, Item(HUNT, hours=2), cards=True, each=3, total=4, cap=4, off=True, off_anyway=True)
        self.until(NOW + timedelta(minutes=12))
        self.reopen()
        self.switch("乙号")
        count = len(self.log)
        self.until(self.wall() + timedelta(hours=3))
        self.assertEqual(("stuck", "account", count, None), (self.run.state, self.run.key, len(self.log), self.run.nod))
        self.off.assert_not_called()
        self.assertTrue(any(list_cards.OTHER in text for text, _do in self.host.told))
        self.specials = [(self.wall() + timedelta(minutes=10), "甲", "新芽山谷，湖边", ["escaped"] * 9)]
        self.run.go_on()
        self.until(self.wall() + timedelta(minutes=30))
        self.assertEqual("乙号", self.run.who)
        self.assertEqual([False], [one[2] for one in self.log[count:]])
        self.switch("甲号")
        self.until(self.wall() + timedelta(minutes=10))
        self.assertEqual(("stuck", []), (self.run.state, self.thrown()))

    def test_the_list_of_cards_says_whose_it_is(self):
        """睡前定的时候游戏没开，认不准；清单上写着用甲号的卡。到点开着的是乙号：停下来等他，不拿乙号去做，也不用卡。"""
        self.seen = ""
        self.list(RUN, cards=True, each=3, total=4, cap=4, at="04:05")
        self.assertEqual("甲号", self.run.who)
        self.switch("乙号")
        self.until(bj(30, 6))
        self.assertEqual(("stuck", "account", []), (self.run.state, self.run.key, self.log))

    def test_cannot_tell_who_it_is(self):
        """一直认不出是哪个号、他说就照现在这个做：活照做，卡不用。后来认准了是它，下一样又能用。"""
        self.list(RUN, Item(HUNT, hours=1), cards=True, each=3, total=4, cap=4)
        self.seen = ""
        self.until(NOW + timedelta(minutes=10))
        self.assertEqual(("retry", "who", []), (self.run.state, self.run.key, self.log))
        self.run.go_on()
        self.until(self.wall() + timedelta(minutes=5))
        self.assertEqual([(RUN, False)], [one[1:3] for one in self.log])
        self.assertIn(list_cards.UNSEEN, self.run.look(self.f).line)
        self.assertIsNotNone(self.run.nod, "只是这会儿认不出，头没作废")
        self.seen = "甲号"
        self.until(self.wall() + timedelta(hours=1))
        self.assertEqual([(RUN, False), (HUNT, True)], [one[1:3] for one in self.log])

    def test_what_the_other_account_did_today_does_not_count(self):
        """循环的：大号今天跑过的图，改成给小号做以后要再跑。"""
        self.list(RUN, Item(HUNT, hours=1), until=bj(30, 3))
        self.until(NOW + timedelta(minutes=60))
        self.assertEqual([RUN, HUNT], [one[1] for one in self.log])
        self.switch("乙号")
        self.until(self.wall() + timedelta(minutes=3))
        self.assertEqual("stuck", self.run.state)
        self.run.go_on()
        self.until(self.wall() + timedelta(minutes=70))
        self.assertIn(RUN, [one[1] for one in self.log[2:]])

    def test_a_ticket_knows_both_the_list_and_the_account(self):
        self.list(RUN, cards=True, each=3, total=4, cap=4)
        with self.assertRaises(capture_plan.Refused):
            list_cards.lend(self.run.nod, "另一张单子", self.settings, self.book(), self.stamp, who="单子路上碰到的")
        ticket = list_cards.lend(self.run.nod, self.run.id, self.settings, self.book(), self.stamp, who="单子路上碰到的")
        self.assertEqual("甲号", capture_plan.peek(ticket, self.stamp).account)
        self.switch("乙号")
        with self.assertRaises(capture_plan.Refused):
            capture_plan.peek(ticket, self.stamp)


class Farm(Night):
    """单子上的反复打奇波，打的是真的流程：血少、倒下、问话都照它自己的走。一拍流程，一秒一眼。"""

    def setUp(self):
        super().setUp()
        self.loop, self.world = None, None
        for name, fake in (("hunting", lambda: self.loop), ("answer_hunt", lambda key, choice: self.loop.reply(choice, key)), ("closing_hunt", lambda: winding(self.loop))):
            self.enterContext(patch.object(actions, name, fake))
        self.stop.side_effect = self._stop_farm
        self.enterContext(patch.object(kinds, "owes", lambda item: False))

    def _begin(self, id):
        plain = super()._begin(id)

        def farm(item, plan, rest, window):
            order = kinds.order_of(item, plan.special, rest)
            self.world = Nurse(make_plan(n=6), answers={key: None for key in ("yours", "there", "page", "off", "keep", "switch")})
            self.loop = self.world.loop = start(self.world.plan, self.world, {"low": 3, "high": None, **{key: order[key] for key in ("after", "waits", "hours", "raise_first") if key in order}})
            return plain(item, plan, rest, window)
        return farm if id == HUNT else plain

    def _stop_farm(self, at_once=False, why=""):
        if self.loop is not None:
            self.loop.stop()
            self.loop._why = why or self.loop._why           # 真的那边也把缘故传过去，流程收尾时照说
        return self._stop_all(at_once, why)

    def farm(self, seconds, until=lambda: False):
        """打这么久，或者到 until 成立、到这一样结束。"""
        end = self.clock + seconds
        for _ in range(4000):
            if self.run.state == "doing" or self.beat(1) == "doing":
                break
        self.assertEqual("doing", self.run.state)
        while self.clock < end and not until():
            wait = self.loop.step()
            self.assertEqual(0, self.loop.errors, self.loop.trouble)
            if wait is None:
                self.end("done", told=self.loop.message, hunt=hunting.read(self.loop), flown="hunt")
                return
            self.world.advance(wait)
            self.clock += wait
            if self.clock - self.run.eyed >= 1:
                self.beat(0, phase="run", flown="hunt", hunt=hunting.read(self.loop))

    def bleed(self):
        self.farm(600, lambda: self.loop.phase == "fight")
        self.world.hp = .2
        self.farm(120, lambda: self.loop.phase == "heal")
        self.farm(120, lambda: self.loop.phase != "heal")

    def fall(self):
        self.farm(600, lambda: self.loop.phase == "fight")
        self.world.hp, self.world.scene = 0., "down"
        self.farm(300, lambda: self.world.scene == "world")

    def met(self, kind="异色"):
        """刚到的这一处冒出一只特殊的。"""
        self.farm(900, lambda: self.loop.phase != "watch")
        self.farm(900, lambda: self.loop.phase == "watch")
        self.world.put(self.loop.run["index"], kind)


class NotAFailure(Farm):
    def test_blood_and_falls_inside_one_item(self):
        """打两小时，中间血低了五回、倒下过一回：流程自己站起来接着打。单子这头一回自救都不算，打满了是做完，照样关机。"""
        self.begin(Item(HUNT, hours=2), off=True)
        for n in range(6):
            self.bleed() if n != 2 else self.fall()
            self.farm(900)
        self.assertGreaterEqual(self.loop.run["healed"], 5)
        self.farm(3 * HOUR, lambda: self.run.state != "doing")
        self.assertEqual([(HUNT, "done")], self.did())
        self.assertEqual(([], [], 0, 0), (self.run.rescues, self.run.parts[0].stops, self.run.failed, self.run.parts[0].still))
        self.stop.assert_not_called()
        self.assertEqual("count", self.run.state)

    def test_falls_too_often(self):
        """一小时里倒下三回，流程自己收尾：歇一阵接着打剩下的，打倒过的不算没进展。"""
        self.begin(Item(HUNT, hours=3), EGG)
        for _ in range(3):
            self.fall()
            self.farm(600, lambda: self.run.state != "doing")
        self.farm(600, lambda: self.run.state != "doing") if self.run.state == "doing" else None
        self.assertEqual(("retry", "early", 0), (self.run.state, self.run.key, self.run.parts[0].early))
        self.fresh.assert_not_called()


class WhoAnswers(Farm):
    def test_the_list_answers_first(self):
        """单子上写好了怎么办的，问出来就照单子答，轮不到流程那条「十分钟没人答」，也没有答两遍。"""
        self.begin(Item(HUNT, hours=2), special=ON)
        self.farm(300)
        self.met()
        self.farm(900, lambda: self.loop.question is not None)
        at = self.clock
        self.farm(900, lambda: self.loop.question is None)
        self.assertLess(self.clock - at, 10)
        self.assertEqual((0, 1), (self.world.asked_him, len(self.loop.run["left"])))
        self.assertEqual([], self.loop.run["unmet"], "不是流程替他放下的")
        self.farm(4 * IDLE_S)
        self.assertEqual(("doing", 1), (self.run.state, self.world.asked.count("yours")))
        self.stop.assert_not_called()

    def test_next_one_after_a_fall(self):
        """选了「记下位置，做下一样」，正要去看的时候倒下了：流程自己先放着，没有问。单子照样当碰到了一只，收尾做下一样。"""
        self.begin(Item(HUNT, hours=2), EGG, special=NEXT)
        self.farm(300)
        self.met()
        self.farm(900, lambda: self.loop.run["special"])
        self.world.hp, self.world.scene = 0., "down"
        self.farm(1200, lambda: self.run.state != "doing")
        self.assertEqual([(HUNT, "done")], self.did())
        self.assertEqual(1, len(self.loop.run["unmet"]))

    def test_one_marked_earlier_then_a_fall(self):
        """选了「记下位置，做下一样」，去看的是今天早先就标过的那只，路上倒下了，流程自己先放着：不算碰到新的，和平时答它一样接着打满。"""
        self.begin(Item(HUNT, hours=2), EGG, special=NEXT)
        self.farm(30)
        self.world.put(3, "异色", old=True)
        self.farm(3000, lambda: self.loop.run["special"])
        self.assertIs(True, self.loop.run["special"]["old"])
        self.world.hp, self.world.scene = 0., "down"
        self.farm(1200, lambda: self.world.scene == "world")
        self.farm(1200)
        self.assertEqual(("doing", 1), (self.run.state, len(self.loop.run["unmet"])))
        self.stop.assert_not_called()

    def test_a_new_one_after_the_old_one(self):
        """早先标过的那只放过去以后，又碰到新的、也是路上倒下了的：这回算碰到了。"""
        self.begin(Item(HUNT, hours=2), EGG, special=NEXT)
        self.farm(30)
        for old in (True, False):
            self.world.put(3, "异色", old=True) if old else self.met()
            self.farm(3000, lambda: self.loop.run["special"])
            self.world.hp, self.world.scene = 0., "down"
            self.farm(1200, lambda: self.world.scene == "world")
            self.farm(300, lambda: self.run.state != "doing")
        self.assertEqual([(HUNT, "done")], self.did())


class HeStopsIt(Farm):
    def test_a_stop_while_the_list_is_winding_it_up(self):
        """单子自己正叫它收尾（做下一样、换了新的一天、歇一阵再打），他在电脑上、手机上点了停止：不当成马上放手，尾巴照收，可单子到此为止，不接着做下一样。"""
        for then in ("next", "day", "early"):
            with self.subTest(then):
                self.setUp()
                self.begin(Item(HUNT, hours=2), EGG, off=True, off_anyway=True)
                self.farm(300)
                self.run._cut("done", "", "先收尾", then)
                self.farm(5)
                self.assertTrue(winding(self.loop))
                self.stop.reset_mock()
                actions.press_stop()
                self.stop.assert_not_called()
                self.assertEqual({}, self.run.snapshot(), "这时候软件没了也不接着做")
                self.farm(1200, lambda: self.run.state != "doing")
                for _ in range(60):
                    self.beat(30)
                self.assertEqual(("over", "stopped", [HUNT]), (self.run.state, self.run.report.how, [one[0] for one in self.starts]))
                self.off.assert_not_called()
                self.doCleanups()

    def test_giving_up_while_it_winds_up(self):
        """正收着尾点了「不做了」：单子到此为止，收尾时流程问的「调不调回去」照旧替他答，不干等。"""
        self.begin(Item(HUNT, hours=2), EGG)
        self.farm(300)
        self.run._cut("done", "", "先收尾", "next")
        self.farm(5)
        self.run.cancel()
        self.assertEqual({}, self.run.snapshot())
        self.assertFalse(self.run._stopped())
        self.farm(1200, lambda: self.run.state != "doing")
        self.assertEqual(("over", "stopped", 1), (self.run.state, self.run.report.how, len(self.starts)))


class ForEver(Farm):
    """「停下来等我」：说多久就多久。"""

    def dawn(self, more=0.):
        """流程的钟走到北京时间 4 点，再过 more 秒。"""
        self.farm(24 * HOUR - (self.world.t + 4 * HOUR) % (24 * HOUR) + more)

    def test_one_met_just_after_dawn_is_todays(self):
        """4:02 碰到、4:03 倒下的是今天新的一只：站起来以后照样等他，不当成昨天那只。"""
        self.begin(Item(HUNT, hours=2), special=WAIT)
        self.farm(900, lambda: self.loop.phase == "fight")
        self.world.advance(24 * HOUR - (self.world.t + 4 * HOUR) % (24 * HOUR) + 60)          # 人正在一处，拨到 4:01，不用真打十几个小时
        self.world.put(self.loop.run["index"], "异色")
        self.farm(200, lambda: self.loop.run["special"])
        self.assertLess((self.world.t + 4 * HOUR) % (24 * HOUR), hunt_loop.SWAP_S, "要在 4:05 以前碰到，不然考不到")
        self.world.hp, self.world.scene = 0., "down"
        self.farm(200, lambda: self.loop.question is not None and self.world.scene == "world")
        self.assertEqual([], self.loop.run["unmet"])
        self.waits(2)

    def test_a_blur_at_dawn_is_not_gone(self):
        """昨天那只还站着，4 点前后糊了半个钟头：接着等。看清楚真的没有了才走。"""
        self.begin(Item(HUNT, hours=9), special=WAIT)
        self.farm(300)
        self.met()
        self.farm(900, lambda: self.loop.question is not None)
        self.dawn(-60.)
        self.world.extra, real = [[*self.world.here, "异色"]], self.world.look
        with patch.object(self.world, "look", lambda: replace(real(), minimap=UNSURE, guide=UNSURE, head=UNSURE)):
            self.farm(1800)
            self.world.extra = []
            self.farm(1800)
            self.assertEqual("yours", self.loop.question.key, "没看清，不能说它没了")
            self.world.extra = [[*self.world.here, "异色"]]
        self.farm(1800)
        self.assertEqual("yours", self.loop.question.key, "又看清楚了，还在")
        self.world.extra = []
        self.farm(1800)
        self.assertIsNone(self.loop.run["special"])

    def test_gone_means_twenty_seconds_in_a_row(self):
        """清楚几秒、糊（或者没画面）一分钟、又清楚几秒：不算，从头数。接连清楚二十秒才走。"""
        for blind in ("blur", "none"):
            with self.subTest(blind):
                self.setUp()
                self.begin(Item(HUNT, hours=9), special=WAIT)
                self.farm(300)
                self.met()
                self.farm(900, lambda: self.loop.question is not None)
                self.dawn(-60.)
                real, bad = self.world.look, [True]

                def peek():
                    clear = replace(real(), minimap="", guide="", head="")
                    return clear if not bad[0] else None if blind == "none" else replace(clear, head=UNSURE)
                with patch.object(self.world, "peek", peek):
                    self.farm(600)
                    for _ in range(3):
                        bad[0] = False
                        self.farm(hunt_loop.AWAY_CLEAR_S - 2 * self.loop.limits.peek)
                        self.assertIsNotNone(self.loop._missing, "没给过看清楚的一眼，考不到")
                        bad[0] = True
                        self.farm(60)
                        self.assertEqual("yours", self.loop.question.key)
                    bad[0] = False
                    self.farm(120)
                    self.assertIsNone(self.loop.run["special"])
                self.doCleanups()

    def until_dawn(self, seen):
        """等到 4 点前：还在等。过了 4 点，眼前还有没有它由 seen 说。返回过后半小时停没停在那一问上。"""
        self.begin(Item(HUNT, hours=9), special=WAIT)
        self.farm(300)
        self.met()
        self.farm(900, lambda: self.loop.question is not None)
        self.farm(24 * HOUR - (self.world.t + 4 * HOUR) % (24 * HOUR) - 60)          # 流程的钟，北京时间 4 点前一分钟。到点假世界自己整图换一批
        self.assertEqual("yours", self.loop.question.key, "4 点以前一直等")
        if seen:
            self.world.extra = [[*self.world.here, "异色"]]
        self.farm(1800)
        return self.loop.question is not None and self.loop.question.key == "yours"

    def test_not_past_dawn_for_one_that_is_gone(self):
        """过了凌晨 4 点，那只已经换掉了：不再等，说清楚，接着打，位置照旧记着是昨天的。"""
        self.assertFalse(self.until_dawn(seen=False))
        self.assertEqual("doing", self.run.state)
        self.assertIsNone(self.loop.run["special"])
        self.assertEqual(1, len(self.loop.run["unmet"]))
        self.assertTrue(any("已经换掉了" in str(said) for said in self.world.told), self.world.told[-5:])

    def test_past_dawn_while_it_still_stands_there(self):
        self.assertTrue(self.until_dawn(seen=True))

    def waits(self, hours=20):
        at, asked = self.clock, self.world.asked.count("yours")
        self.farm(hours * HOUR)
        self.assertGreaterEqual(self.clock - at, hours * HOUR - 5)
        self.assertEqual(("doing", "ask", "yours"), (self.run.state, self.loop.phase, self.loop.question.key))
        self.assertEqual(asked, self.world.asked.count("yours"))
        self.stop.assert_not_called()
        self.fresh.assert_not_called()
        self.off.assert_not_called()
        self.assertEqual(("special", "special"), (self.run.halted(), self.run.snapshot()["halted"]), "这时候软件没了也不自己重开")
        self.assertNotIn("没人理", self.loop.question.text, "不能说十分钟没人理就先不管它")

    def test_all_night_and_day(self):
        """没有人来：十五个小时都停在那里。流程不替他答，单子不叫停，不当成没进展；他来了接着打完。"""
        self.begin(Item(HUNT, hours=2), EGG, special=WAIT, off=True, off_anyway=True)
        self.farm(300)
        self.met()
        self.farm(900, lambda: self.loop.question is not None)
        self.waits(15)
        self.world.user_catches()
        self.assertTrue(self.loop.reply("抓到了"))
        self.farm(4 * HOUR, lambda: self.run.state != "doing")
        self.assertEqual((1, HUNT), (self.loop.run["caught"], self.run.rows[0].kind))

    def test_after_a_fall(self):
        """走过去的路上倒下了：站起来以后还是等他，不替他「先不管」。"""
        self.begin(Item(HUNT, hours=2), special=WAIT)
        self.farm(300)
        self.met()
        self.farm(900, lambda: self.loop.run["special"])
        self.world.hp, self.world.scene = 0., "down"
        self.farm(1200, lambda: self.loop.question is not None and self.world.scene == "world")
        self.assertIn("已经自己复苏", self.loop.question.text)
        self.assertEqual([], self.loop.run["unmet"])
        self.waits(3)

    def test_time_up_is_said_once(self):
        """到了他定的时间收尾：流程自己也说一遍为什么停，结果里只写一遍。"""
        self.begin(Item(HUNT, hours=5), until=(NOW + timedelta(hours=1)).strftime(chain.UNTIL))
        self.farm(2 * HOUR, lambda: self.run.state != "doing")
        why = self.run.rows[0].why
        self.assertEqual(1, why.count("到了你定的时间"), why)

    def test_until_he_said_has_passed(self):
        """循环到几点的，到时候了也接着等。"""
        self.begin(Item(HUNT, hours=5), special=WAIT, until=(NOW + timedelta(hours=1)).strftime(chain.UNTIL), off=True)
        self.farm(300)
        self.met()
        self.farm(900, lambda: self.loop.question is not None)
        self.waits(6)


class Kicked(World):
    """号在别处登录了：哪一步碰上都一样，之后一次开始都没有，不关机，软件重新打开也不接着做。"""

    def test_at_every_step_of_a_list_that_goes_round(self):
        for step in ("doing", "gap", "retry", "rest", "late"):
            with self.subTest(step):
                self.setUp()
                self.list(RUN, EGG, *([] if step == "rest" else [Item(HUNT, hours=2)]), until=bj(31, 22), cards=True, cap=4, each=3, total=9, off=True, off_anyway=True)
                if step == "retry":
                    self.until(NOW + timedelta(minutes=5))
                    self.ends = {RUN: "help:dropped"}
                if step == "late":                             # 正收着尾
                    self.until(bj(31, 21, 59))
                    self.run.time_up = self.clock
                    self.tick()
                else:
                    for _ in range(9000):                      # 头一样刚点开始的不算：那一下是他亲手点的
                        if self.run.state == step and self.clock > 1600 and self.log:
                            break
                        self.tick(1.)
                self.assertEqual("doing" if step == "late" else step, self.run.state)
                self.held, count = kicked.Out(kicked.KICKED), len(self.log)
                if self.doing:
                    self.ends = {id: "help:kicked" for id in (RUN, EGG, HUNT)}
                self.until(bj(1, 23, 0, 1, 2027), 120.)
                self.assertEqual(("over" if step == "late" else "stuck", count), (self.run.state, len(self.log)))
                self.assertIn("别的设备上登录了", self.run.look(self.f).line)
                self.off.assert_not_called()
                self.run.fresh_start.assert_not_called()
                if step == "late":                             # 到时候了，已经走到头：写好结果，没有可接着的
                    self.assertEqual({}, self.run.snapshot())
                    self.doCleanups()
                    continue
                self.reopen()
                self.until(self.wall() + timedelta(hours=8), 120.)
                self.assertEqual(("stuck", count, 0), (self.run.state, len(self.log), self.off.call_count))
                self.doCleanups()


class Resting(World):
    def test_he_plays_while_it_rests(self):
        """循环的歇着等 4:05，他自己玩一会儿、按了停止键：不算叫停单子，存着的那份也得留着，这时候软件没了照样接得回来。"""
        self.list(EGG, until=bj(31, 9))
        self.until(NOW + timedelta(hours=1))
        self.assertEqual("rest", self.run.state)
        self._stop_all()
        self.tick()
        self.assertEqual(("rest", True), (self.run.state, self.run.goes_on()))
        self.reopen()
        self.until(bj(30, 4, 30))
        self.assertEqual(2, len(self.log), "过了 4:05 照样去捡新一天的")


class StoppedWithOnePutAside(World):
    """过了 4:05，打到一半的先放着、去做新一天的，这时候他叫停：放着的那一回也写一行，打了几分钟、用了几张卡都在。"""

    def aside(self):
        self.specials = [(bj(30, 1), "甲", "湖边", ["escaped"] * 9)]
        self.list(EGG, Item(HUNT, hours=12), until=bj(31, 9), cards=True, each=2, total=5, cap=4)
        self.until(bj(30, 4, 10))
        self.assertEqual((EGG, 2), (self.run.item.kind, len(self.thrown())))

    def test_however_he_stops_it(self):
        for how in ("stop", "cancel", "between"):
            with self.subTest(how):
                self.setUp()
                self.aside()
                if how == "between":                           # 新一天的做完了，正要回头接着打
                    for _ in range(9000):
                        if self.run.state == "gap":
                            break
                        self.tick(1.)
                    self.assertEqual(("gap", HUNT), (self.run.state, self.run.item.kind))
                self._stop_all() if how == "stop" else self.run.cancel()
                for _ in range(5):
                    self.tick()
                self.assertEqual(("over", "stopped"), (self.run.state, self.run.report.how))
                hunts = [row for row in self.run.report.rows if row.kind == HUNT]
                self.assertEqual([("halted", 2, ["湖边"])], [(row.how, row.cards, [one[2] for one in row.met]) for row in hunts])
                self.assertGreater(hunts[0].minutes, 200)
                self.assertEqual(2, self.run.report.cards, "和账本一样")
                self.doCleanups()

    def test_put_back_levels_and_stopped_in_between(self):
        """都做完了，正要回去把世界等级调回来，他叫停了：打过的那一行照原来的写，不能没了。"""
        self.enterContext(patch.object(kinds, "owes", lambda item: item.kind == HUNT))
        self.list(Item(HUNT, hours=1), EGG)
        for _ in range(900):
            if self.run.part.kept is not None:
                break
            self.tick()
        self.assertEqual("gap", self.run.state)
        self.run.cancel()
        self.assertEqual([(EGG, "done"), (HUNT, "done")], [(row.kind, row.how) for row in self.run.report.rows])


class RoundsThenOff(World):
    """一直循环到几点、做完关机：到时候了，每一样看最近那一遍。"""

    END = bj(31, 9)

    def rounds(self, **more):
        self.list(EGG, Item(HUNT, hours=2), until=self.END, **{"off": True, **more})

    def finish(self):
        self.until(self.END + timedelta(minutes=10))
        for _ in range(20):
            self.tick()
        return self.off.call_count

    def test_a_bad_first_day_made_up_for_later(self):
        """头一天没捡成、第二天捡成了：到时候照样关。"""
        self.rounds()
        self.tick()
        self.assertIn("到时候关机", self.run.look(self.f).line)
        self.assertNotIn("都做完就关机", self.run.look(self.f).line)
        self.ends = {EGG: "help:hungry"}
        self.until(bj(30, 3))
        self.ends = {}
        self.assertEqual(1, self.finish())
        self.assertTrue(any(row.kind == EGG and row.how == "failed" for row in self.run.report.rows))

    def test_the_last_one_was_not_done(self):
        """最近一回没捡成：只勾了「都做完就关机」的不关，写明是哪一样；勾了「没做完也关」的关。"""
        for anyway in (False, True):
            with self.subTest(anyway):
                self.setUp()
                self.rounds(off_anyway=anyway)
                self.until(bj(31, 3))
                self.ends = {EGG: "help:hungry"}
                self.assertEqual(int(anyway), self.finish())
                if not anyway:
                    self.assertIn("捡蛋没做完，所以没有关机", self.run.stays_on())
                self.doCleanups()

    def test_cut_short_by_the_time_he_chose(self):
        """到了他定的时间，图才跑到一半：时间是他定的，照样关，结果里写做到一半。"""
        self.list(RUN, EGG, until=NOW + timedelta(minutes=31), off=True)
        self.until(NOW + timedelta(minutes=45))
        self.assertEqual((1, PART), (self.off.call_count, self.run.report.rows[0].how))

    def test_levels_owed_from_an_earlier_round(self):
        """世界等级还欠着、怎么都还不上：到时候了也不关，说一声。"""
        self.enterContext(patch.object(kinds, "owes", lambda item: item.kind == HUNT))
        self.rounds(off_anyway=True)
        self.assertEqual(0, self.finish())
        self.assertIn("世界等级或者编队还没调回原来的", self.run.stays_on())


if __name__ == "__main__":
    unittest.main()
