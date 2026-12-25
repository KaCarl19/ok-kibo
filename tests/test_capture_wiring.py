"""自动星结接进群落循环以后要守住的几条（docs/spec/capture.md「怎么接」）。接线还没打进来的时候整个跳过。

最要紧的一条：用过卡、又没亲眼看清结果的，绝不能当成「它不在了」接着打。它可能已经变成敌人，头上没有标记，看上去和普通的一样。
"""
import copy
import unittest
from dataclasses import asdict, replace
from datetime import datetime
from math import dist, inf
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import tests.test_capture_hands as hand_tests        # 只借里面的假世界；测试类直接引进来会再跑一遍
import tests.test_hunt_hands as port_tests
import tests.test_hunt_loop as loop_tests
from src.kibo import capture_plan
from src.kibo.channel import work
from src.kibo.hunt_loop import NEAR_M, SOME, HuntLoop, Limits, Result
from src.kibo.records import BEIJING
from src.tasks import capture_hands, hunt_hands
from src.tasks.capture_hands import Outcome
from tests.test_hunt_loop import KINDS, drive, make_plan, start

WIRED = hasattr(Limits(), "rounds")
G = "游戏可能还停在星结界面里，是的话请按一下 G 退出来，在那里别点左键。"
UNCLEAR = Outcome("left", "卡用掉了，没看清抓没抓到，请到奇波小屋里看一眼。", 1, stirred=True, unsure=True)
SHOOK_OFF = Outcome("escaped", "没抓住，它跑开了几步。", 1, stirred=True)
FLED = Outcome("gone", "没抓住，它跑了。", 1, stirred=True, alone=True)
CAUGHT = Outcome("caught", "抓到了。", 1, stirred=True, alone=True)
CUT = Outcome("left", "你按了暂停，已经停手。", back=False, stuck=G)          # 抓到一半按暂停，真的 catch() 就是这样回来的：一个键都按不了，人还在星结界面里
HERE, AWAY = "还在", "没了"                          # 那一回以后它真的怎么样了


class Hostile(loop_tests.World):
    """投过卡的特殊奇波会变成敌人：头上没有标记，看上去和普通的一样，calm 秒以后才消气。ends 是一回一个 (Outcome, 它真的怎么样了)。
    behind：投完以后头几眼敌人在镜头后面，看不到血条。真的端口三样信号说的都是「特殊」，说不出是哪一种。"""

    def __init__(self, plan, *ends, calm=inf, behind=0, answers=None):
        super().__init__(plan, unsure=0., blink=0., answers={"off": "还在，或者不知道", **(answers or {})})
        self.ends, self.calm, self.behind, self.blind, self.during, self.overs = list(ends), calm, behind, 0, lambda: None, []

    def _do_throw(self, kind, place):
        self.rounds.append((kind, place))
        self.during()
        end, really = self.ends.pop(0)
        key, it = min(self.specials(), key=lambda row: (dist(self.places[row[0]], self.here), row[1]["shown"] > self.t))
        if really == AWAY:
            it["alive"] = False
            self._settle(key)
        elif end.stirred:
            it["shown"], self.fighting, self.blind = self.t + self.calm, True, self.behind
        if end.stuck:
            self.scene = "page"
        return Result(True, asdict(end), end.why)

    def look(self):
        look = super().look()
        look = replace(look, **{name: SOME for name in ("guide", "head") if getattr(look, name) in KINDS})
        if self.fighting and self.blind > 0:
            self.blind -= 1
            return replace(look, fighting=False)
        return look

    def over(self, target, place):
        self.overs.append(target)

    def struck(self, index):
        """在第几处旁边打过几下。"""
        at = self.plan.spots[index].where
        return sum(dist(self.places[key], at) <= NEAR_M for _, key in self.strikes)

    def he_threw_one(self, calm=inf):
        """用户自己投了一张，没抓住。"""
        for _, one in self.specials():
            one["shown"] = self.t + calm
        self.fighting = True


@unittest.skipUnless(WIRED, "群落循环还没接上自动星结")
class LoopTests(unittest.TestCase):
    """流程这一头。第 1 处放一只特殊的，两处离着 60 米。"""

    def hunt(self, world, saved=None, **rules):
        return start(world.plan, world, {"on_special": "capture", "raise_first": False, "after": "continue", "hours": 20., **rules}, saved=saved)

    def begin(self, *ends, rules=None, n=2, **world):
        world = Hostile(make_plan(n=n), *ends, **world)
        world.put(1)
        return world, self.hunt(world, **(rules or {}))

    # ---- 用过卡、没看清的 ----

    def test_used_and_unclear_is_never_fought_again(self):
        """用掉一张、没看清：停下交给用户。他说先不管、没抓到的，那一处今天都不再打，另一处照打；另开一趟也一样；第二天才放开。"""
        for choice in ("先不管它", "没抓到"):
            world, loop = self.begin((UNCLEAR, HERE), answers={"yours": choice})
            with self.subTest(choice):
                drive(loop, world, until=lambda: loop.meter.visits >= 6)
                self.assertEqual((["yours"], 0, 0, 1), (world.asked, world.hidden_hits, world.struck(1), len(world.specials())))
                self.assertGreater(world.struck(0), 0)
                self.assertEqual(1, sum("那一处今天都不去了" in text for text in world.told), world.told)
                self.assertEqual(1, sum("先不去" in text for text in world.told), "跳过的时候说一次，别每圈都说")
                log = [row for row in world.log if isinstance(row, tuple)]
                self.assertNotIn(("go", world.plan.spots[1].where, world.plan.spots[1].key), log[[row[0] for row in log].index("throw"):], "连去都不去")
                blows = len(world.strikes)
                for index, struck in ((1, 0), (0, 1)):                              # 前面哪里写错了，在那一处也打不出去
                    loop.phase, loop._fresh, loop.run["index"] = "fight", True, index
                    loop._hit(replace(world.look(), frame=world.t, targets=2))
                    self.assertEqual(blows + struck, len(world.strikes))
                loop._go("travel")
                again = self.hunt(world, saved={**copy.deepcopy(world.saved), "run": None})
                drive(again, world, until=lambda: again.meter.visits >= 4)
                self.assertEqual((0, 0), (world.hidden_hits, world.struck(1)), "另开一趟，那一处还是不许打")
                world.t += 86400.
                world.groups[world.plan.spots[1].key] = []                    # 过了一天，那一只也刷没了
                later = self.hunt(world, saved={**copy.deepcopy(world.saved), "run": None})
                self.assertEqual([], later.ledger["off"])

    def test_the_user_threw_his_own_card(self):
        """只提醒的、软件投不了的，都是用户自己抓：他投了一张没抓住，它变成敌人、没了标记。照实答「没抓到」「先不管它」，软件不能几秒后就回去把它打死。"""
        for rules in ({"on_special": "remind"}, {}):
            for choice in ("没抓到", "先不管它"):
                world, loop = self.begin(*[(Outcome("left", "今天的卡用完了，不再投。"), HERE)] * bool(not rules), rules=rules, answers={"yours": None})
                with self.subTest(choice=choice, **rules):
                    drive(loop, world, until=lambda: loop.question is not None)
                    world.he_threw_one()
                    loop.reply(choice)
                    drive(loop, world, until=lambda: loop.meter.visits >= 6)
                    self.assertEqual((0, 0, 1), (world.hidden_hits, world.struck(1), len(world.specials())))
                    self.assertGreater(world.struck(0), 0)

    def test_it_was_seen_in_the_middle_of_a_fight(self):
        """打着架才认出来的（头上只剩一行 SPECIAL），多半已经被带进来打了：走开再回来没有标记，不能当它不在了、接着打。
        等一会儿它消了气，照常处理；一直看不到就交给用户，那一处今天不去。没在打的时候看到的，和以前一样。"""
        for rules, resumed in (({"on_special": "remind"}, False), ({}, False), ({}, True)):
            for calm, asked, rounds in ((inf, 1, 0), (20., 0, 1)):
                world = Hostile(make_plan(n=2), (CAUGHT, AWAY), calm=calm, answers={"yours": "先不管它"})
                loop = self.hunt(world, **rules)
                drive(loop, world, until=lambda: loop.phase == "fight" and world.fighting and world.gaps[world.plan.spots[1].key] < 15.)
                world.put(1)
                if resumed:                                   # 打到一半停过，回来先重新找，那时候才认出它
                    loop.phase = "watch"
                drive(loop, world, until=lambda: loop.run["special"] is not None)
                self.assertTrue(loop.run["special"]["drawn"])
                for _, one in world.specials():
                    one["shown"] = world.t + calm
                blows, world.blind, jobs = len(world.strikes), 2, len(world.log)            # 头两眼敌人正好在镜头后面，看不到血条：也要真的跑开一次
                with self.subTest(calm=calm, resumed=resumed, **rules):
                    drive(loop, world, until=lambda: world.asked or world.rounds or len(world.strikes) > blows)
                    self.assertEqual((blows, 0), (len(world.strikes), world.hidden_hits), world.told)
                    self.assertIn(("retreat",), world.log[jobs:])
                    if rules:
                        self.assertEqual(["yours"], world.asked)
                    else:
                        self.assertEqual((asked, rounds), (len(world.asked), len(world.rounds)), world.told)

    def test_others_were_seen_and_he_caught_one(self):
        """抓的时候看到旁边还有一只，后来是用户自己抓到了一只：另一只还在不在说不准，那一处照样封着。"""
        world, loop = self.begin((replace(SHOOK_OFF, others=1), HERE), answers={"yours": "抓到了"})
        drive(loop, world, until=lambda: "yours" in world.asked and loop.phase != "ask" and loop.run["special"] is None)
        self.assertEqual(1, len(loop.ledger["off"]), world.told)

    def test_it_runs_away_first_after_a_break(self):
        """惹过它以后断在半路：接着来的第一件事是真的跑开，别站在它旁边等。"""
        world, loop = self.begin((SHOOK_OFF, HERE))
        drive(loop, world, until=lambda: loop.run["special"] and loop.run["special"]["stirred"])
        again = self.hunt(world, saved=copy.deepcopy(world.saved))
        jobs = len(world.log)
        drive(again, world, until=lambda: any(isinstance(row, tuple) and row[0] in ("go", "retreat") for row in world.log[jobs:]))
        self.assertEqual("retreat", next(row[0] for row in world.log[jobs:] if isinstance(row, tuple) and row[0] in ("go", "retreat")))

    def test_an_old_notice_is_not_seeing_it(self):
        """打着架时看到的那只，走回来的头几秒，定位线程的提醒还留着，也算「看到了」；它其实没有标记。投不着、提醒没了以后，不能当它不在了接着打。"""
        world = Hostile(make_plan(n=2), (Outcome("escaped", "转了几圈都没看到它。"), HERE), answers={"yours": "先不管它"})
        loop = self.hunt(world)
        drive(loop, world, until=lambda: loop.phase == "fight" and world.fighting and world.gaps[world.plan.spots[1].key] < 15.)
        world.put(1)
        drive(loop, world, until=lambda: loop.phase == "act")                      # 走回来的头几秒还看得到
        for _, one in world.specials():
            one["shown"] = inf
        blows = len(world.strikes)
        drive(loop, world, until=lambda: world.asked or len(world.strikes) > blows)
        self.assertEqual((["yours"], blows, 0), (world.asked, len(world.strikes), world.hidden_hits), world.told)

    def test_he_threw_one_while_the_screen_was_stuck(self):
        """一张没投，可是没能退出星结界面，请用户去弄好。他顺手投了一张，没抓住：答了「弄好了」以后看不到它，不能当它不在了接着打。"""
        stuck = Outcome("escaped", "转了几圈都没看到它。", back=False, stuck=G)
        world, loop = self.begin((stuck, HERE), answers={"page": None, "yours": "先不管它"})
        drive(loop, world, until=lambda: loop.question is not None)
        world.scene = "world"
        world.he_threw_one()
        loop.reply("弄好了")
        drive(loop, world, until=lambda: "yours" in world.asked or world.hidden_hits)
        self.assertEqual((["page", "yours"], 0), (world.asked, world.hidden_hits), world.told)

    def test_he_threw_one_while_it_was_paused(self):
        """特殊的还没处理完，用户按暂停自己去投，没抓住：点了继续以后看不到它，不能说「不在了」接着打，要问他。"""
        world, loop = self.begin((CAUGHT, AWAY), answers={"yours": "先不管它"})
        drive(loop, world, until=lambda: loop.phase == "confirm")
        loop.pause()
        drive(loop, world, until=lambda: loop.phase == "paused")
        world.he_threw_one()
        loop.resume()
        drive(loop, world, until=lambda: loop.meter.visits >= 5)
        self.assertEqual((["yours"], 0, 0), (world.asked, world.hidden_hits, world.struck(1)))

    def test_the_user_saw_it_was_caught(self):
        """他说抓到了：那一处放开，接着打；用卡的账上，同一处以后再出来的从头数。"""
        world, loop = self.begin((UNCLEAR, AWAY), answers={"yours": "抓到了"})
        world.during = lambda: loop.run["special"].update(target="甲")
        drive(loop, world, until=lambda: loop.meter.visits >= 6)
        self.assertEqual((["yours"], 1, ["甲"]), (world.asked, loop.run["caught"], world.overs))
        self.assertGreater(world.struck(1), 0)

    def test_power_goes_out_in_the_middle(self):
        """投之前就记下那个地方：抓到一半断电、软件没了，重开以后看不到它，也不能当它走了接着打。"""
        kept = []
        for left_over, asked in (("同一趟接着", "yours"), ("单子改过了", "off")):
            world, loop = self.begin((UNCLEAR, HERE), answers={"yours": "先不管它"})
            world.during = lambda world=world: kept.append(copy.deepcopy(world.saved))
            drive(loop, world, until=lambda: world.rounds)
            saved = kept.pop()
            self.assertEqual(1, len(saved["ledger"]["off"]))
            world.job, world.fighting, world.asked = None, False, []
            again = self.hunt(world, saved=saved if left_over == "同一趟接着" else {**saved, "run": None})
            with self.subTest(left_over):
                drive(again, world, until=lambda: again.meter.visits >= 4)
                self.assertEqual((0, 0, 1), (world.hidden_hits, world.struck(1), len(world.specials())))
                self.assertEqual([asked], world.asked)

    def test_four_in_the_morning(self):
        """凌晨 4 点那一批刚出来就投的，日子要照投的那一刻算：账上写成昨天，一重开、另开一趟就作废，把它打死。快到 4 点才投的，过了 4 点也不马上放开。"""
        for clock, freed in ((4, 24.), (3, 1.9)):
            four = datetime(2030, 1, 2, clock, 0 if clock == 4 else 50, tzinfo=BEIJING).timestamp()
            world, loop = self.begin((UNCLEAR, HERE), answers={"yours": "先不管它"})
            drive(loop, world, until=lambda: loop.phase == "watch")
            world.t = loop._last = four + 13.                  # 人正在这一处打着，日子还没换过来
            world.groups[world.plan.spots[1].key] = []
            world.put(1)
            drive(loop, world, until=lambda: world.rounds)
            drive(loop, world, until=lambda: not loop.run["special"])
            saved = copy.deepcopy(world.saved)
            with self.subTest(clock=clock):
                for hours in (.6, freed + 1.):
                    world.t = four + 3600. * hours
                    again = self.hunt(world, saved={**copy.deepcopy(saved), "run": None})
                    self.assertEqual(hours < freed, bool(again.ledger["off"]))
                    self.assertEqual(hours < freed, loop._shut(loop.plan.spots[1]), "一直跑着的那一趟也一样")

    def test_only_what_is_written_on_the_screen_counts_as_gone(self):
        """画面上明写着它跑了，才算不在了：不用问谁，那一处接着打。用掉过卡的，也算处理完一只：说好处理完就停的要停。"""
        world, loop = self.begin((FLED, AWAY))
        drive(loop, world, until=lambda: loop.meter.visits >= 6)
        self.assertEqual(([], 0), (world.asked, loop.run["caught"]))
        self.assertGreater(world.struck(1), 0)
        for end, word in ((FLED, "跑了，用掉 1 张卡"), (CAUGHT, "抓到了一只")):
            world, loop = self.begin((end, AWAY), rules={"after": "stop"})
            drive(loop, world)
            self.assertEqual(("done", 1, 5, 0), (loop.phase, len(world.rounds), world.tier, world.struck(1)))
            self.assertIn("特殊奇波处理完了", world.told[-1])
            self.assertIn("用掉 1 张卡", world.told[-1])
            self.assertTrue(any(word in text for text in world.told), world.told)
            self.assertFalse(any("接着打" in text for text in world.told[1:]), world.told)

    def test_nobody_threw_anything_and_it_left(self):
        """一张都没投、它自己走了：和以前一样，接着打，说好处理完就停的也不停。"""
        world, loop = self.begin((Outcome("escaped", "离它还有 30 米，太远了，没有投。"), AWAY), rules={"after": "stop"})
        drive(loop, world, until=lambda: loop.meter.visits >= 4)
        self.assertEqual(([], []), (world.asked, loop.ledger["off"]))
        self.assertGreater(world.struck(1), 0)

    def test_it_turned_on_us_from_behind_the_camera(self):
        """没抓住，敌人在镜头后面，头几眼看不到血条：也要真的跑开一次再走回去。回去没看到标记，不能当它不在了。"""
        for calm, asked, rounds in ((inf, ["yours"], 1), (4., [], 2)):                       # 一直没消气的、跑开以后消了气的
            world, loop = self.begin((SHOOK_OFF, HERE), (CAUGHT, AWAY), calm=calm, behind=9, answers={"yours": "先不管它"})
            with self.subTest(calm=calm):
                drive(loop, world, until=lambda: loop.meter.visits >= 5)
                jobs = [row[0] for row in world.log if isinstance(row, tuple)]
                self.assertEqual(["throw", "retreat", "go"], jobs[jobs.index("throw"):][:3])
                self.assertEqual((asked, rounds, 0, 0), (world.asked, len(world.rounds), world.hidden_hits, world.struck(1)))
        self.assertTrue(any("没抓住，它跑开了几步" in text for text in world.told), world.told)

    def test_not_seen_while_something_is_hitting_us(self):
        """正被别的追着打的时候，特殊奇波头上也没有标记：看不到不算没有，交给用户。"""
        world, loop = self.begin(answers={"yours": "先不管它"})
        drive(loop, world, until=lambda: loop.run["special"])
        for _, one in world.specials():
            one["shown"] = inf
        look = world.look
        world.look = lambda: replace(look(), fighting=True) if loop.phase in ("confirm", "act") else look()
        drive(loop, world, until=lambda: world.asked)
        self.assertEqual((["yours"], []), (world.asked, world.rounds))
        self.assertIn("看不清它还在不在", world.told[-1])

    # ---- 同一处不止一只 ----

    def test_another_one_stands_nearby(self):
        """抓到了这只，旁边还有一只正在打架、头上没有标记的：不说「处理完了」。跑开一次再回来找它，消了气的接着抓；还是看不到就交给用户。不管说好停还是接着打，没下落以前那里都不许打。"""
        for after in ("continue", "stop"):
            world, loop = self.begin((replace(CAUGHT, others=1, alone=False), AWAY), rules={"after": after}, answers={"yours": None})
            world.put(1, "异色", shown=inf)
            with self.subTest(after):
                drive(loop, world, until=lambda: loop.question is not None)
                self.assertEqual(("yours", 1), (loop.question.key, loop.run["caught"]))
                self.assertIn("头上没有标记", loop.question.text)
                self.assertTrue(any("旁边还有一只特殊奇波" in text for text in world.told), world.told)
                self.assertFalse(any("处理完了" in text for text in world.told), world.told)
                loop.reply("先不管它")
                drive(loop, world, until=lambda: loop.meter.visits >= 5)
                self.assertEqual((1, 0, 0, 1), (loop.run["caught"], world.hidden_hits, world.struck(1), len(world.specials())))
                self.assertEqual(2, loop.found)
        for shown in (0., 30.):                               # 头上有标记的、跑开以后消了气的，软件自己接着抓
            world, loop = self.begin((replace(CAUGHT, others=1, alone=False), AWAY), (CAUGHT, AWAY), rules={"after": "stop"})
            world.put(1, "异色", shown=inf)
            world.during = lambda world=world, shown=shown: world.groups[world.plan.spots[1].key][-1].update(shown=world.t + shown) if len(world.rounds) == 1 else None
            with self.subTest(shown=shown):
                drive(loop, world)
                self.assertEqual(([], 2, "done"), (world.asked, loop.run["caught"], loop.phase))

    def test_nobody_looked_around(self):
        """头一次抓到的停在介绍页，没转过一圈：旁边有没有别的特殊奇波不知道。不用问谁，那一处今天不去就是了。"""
        world, loop = self.begin((replace(CAUGHT, alone=False), AWAY))
        world.put(1, "异色", shown=inf)
        drive(loop, world, until=lambda: loop.meter.visits >= 5)
        self.assertEqual(([], 1, 0, 0), (world.asked, loop.run["caught"], world.hidden_hits, world.struck(1)))
        self.assertTrue(any("旁边可能还有别的特殊奇波，那一处今天都不去了" in text for text in world.told), world.told)

    def test_the_one_we_came_back_to_is_another_one(self):
        """第一只没抓住，变成敌人、没了标记；走回来眼前是另一只，抓到了。第一只还在那里：不能放开。
        端口只说得出「特殊」，抓的那一段也分不出两只同种同级的，所以碰过以后再抓到的一律不放开，哪怕其实就是它。不拿这个去问用户，告诉他就行。"""
        for calm, another in ((inf, True), (4., False)):
            world, loop = self.begin((SHOOK_OFF, HERE), (CAUGHT, AWAY), calm=calm)
            if another:
                world.put(1, "闪光")
            with self.subTest(another=another):
                drive(loop, world, until=lambda: loop.meter.visits >= 5)
                self.assertEqual((2, 1, 0, 0, []), (len(world.rounds), loop.run["caught"], world.hidden_hits, world.struck(1), world.asked))
                self.assertTrue(any("先前碰过的那只说不准还在不在，那一处今天都不去了" in text for text in world.told), world.told)

    def test_the_place_was_shut_already(self):
        """那一处早上就封着：在那里新发现的一只抓到了，只划掉为它自己封的，早上那只还没有下落。"""
        world, loop = self.begin((UNCLEAR, HERE), answers={"yours": "先不管它"})
        drive(loop, world, until=lambda: loop.meter.visits >= 1 and not loop.run["special"] and world.rounds)
        world.ends = [(replace(CAUGHT), AWAY)]
        world.here = world.plan.spots[1].where                # 中午另开一趟，人就站在旁边，又看到一只
        world.put(1, "异色")
        again = self.hunt(world, saved={**copy.deepcopy(world.saved), "run": None})
        drive(again, world, until=lambda: again.meter.visits >= 5)
        self.assertEqual((2, 1, 0, 0), (len(world.rounds), again.run["caught"], world.hidden_hits, world.struck(1)))

    # ---- 开跑之前 ----

    def test_what_became_of_the_one_from_before(self):
        """上一趟没看清下落的，开跑前先问一句：处理完了就放开；还在、不知道的照样封着，别处照打；哪里都去不了的，当场说，不白跑。"""
        for n, answer, struck in ((2, "处理完了，那里照打", True), (2, "还在，或者不知道", False), (1, "还在，或者不知道", False), (1, "处理完了，那里照打", True)):
            world = Hostile(make_plan(n=n), answers={"off": answer})
            place = world.plan.spots[n - 1].where
            loop = self.hunt(world, saved={"schema": 1, "run": None, "ledger": {"off": [{"region": "xysg", "place": [*place], "until": world.t + 3600.}]}})
            with self.subTest(n=n, answer=answer):
                drive(loop, world, until=lambda: loop.meter.visits >= 3)
                self.assertEqual(["off"], world.asked)
                self.assertEqual(struck, world.struck(n - 1) > 0)
                self.assertEqual(n == 1 and not struck, loop.phase == "done")
                if loop.phase == "done":
                    self.assertIn("没有地方可以打了", world.told[-1])
                    self.assertFalse(any(row[0] == "set_tier" for row in world.log if isinstance(row, tuple)))

    def test_one_he_named_is_handed_to_him(self):
        """名单上点过名不抓的：一张没投就退出来，照样停手、交给他，缘故原样说出来；那一处今天不打。"""
        why = "它头上写着异色加多利，也可能是你点过名的闪光异色，没有抓。"
        world, loop = self.begin((Outcome("left", why, spared=True, code="500133", kinds=("异色", "闪光异色")), HERE), answers={"yours": "先不管它"})
        drive(loop, world, until=lambda: loop.meter.visits >= 6)
        self.assertEqual((["yours"], 1, 0, 0), (world.asked, len(world.rounds), world.hidden_hits, world.struck(1)))
        self.assertTrue(any(why.rstrip("。") in text for text in world.told), world.told)
        self.assertEqual(1, len(loop.ledger["off"]))

    def test_one_bad_visit_does_not_end_the_night(self):
        """两处里封了一处，另一处有一回重生晚了、没打成：不是没有地方可以打了，接着来。"""
        world, loop = self.begin((UNCLEAR, HERE), answers={"yours": "先不管它"})
        drive(loop, world, until=lambda: loop.ledger["off"] and loop.meter.visits >= 3)
        key = world.plan.spots[0].key
        world.groups[key], world.empty_at[key] = [], world.t + 300.          # 这一回晚了五分钟
        seen = loop.meter.visits
        drive(loop, world, until=lambda: loop.meter.visits >= seen + 2)
        self.assertNotEqual("done", loop.phase, world.told[-3:])

    # ---- 画面没退回来、暂停、停止 ----

    def test_the_page_first_then_what_really_happened(self):
        """画面还停在介绍页、星结界面里：先请他弄好，一个键都不按。弄好以后照真的结果走，抓错了旁边的不能说成抓到了一只特殊奇波；
        「请按一下 G」「点左边空白」那句只说一次：他弄好以后再照做，就是一下普攻。"""
        wrong = Outcome("escaped", "抓到了一只，可是特殊的还在那里：抓到的是挨着它的那只。", 1, page=True, back=False, stirred=True, stuck="画面停在它的介绍页上，请点一下左边空白的地方。")
        for first, really, more, caught in ((wrong, HERE, 1, 1), (replace(CAUGHT, page=True, back=False, stuck=wrong.stuck), AWAY, 0, 1), (replace(UNCLEAR, back=False, stuck=G), HERE, 0, 0)):
            world, loop = self.begin((first, really), (CAUGHT, AWAY), calm=4., answers={"page": None, "yours": "先不管它"})
            with self.subTest(first.how):
                drive(loop, world, until=lambda: loop.question is not None)
                self.assertEqual(("page", 0), (loop.question.key, loop.run["caught"]))
                self.assertIn(first.why + first.stuck, loop.question.text)
                seen, told = len(world.log), len(world.told)
                for _ in range(20):
                    loop.step()
                    world.advance(1.)
                self.assertEqual((seen, told), (len(world.log), len(world.told)), "没回答之前什么都不做")
                world.scene = "world"
                loop.reply("弄好了")
                drive(loop, world, until=lambda: loop.meter.visits >= 5)
                self.assertEqual((1 + more, caught), (len(world.rounds), loop.run["caught"]))
                self.assertEqual(caught, sum("抓到了一只特殊奇波" in text for text in world.told))
                self.assertEqual((0, 0), (world.hidden_hits, sum(first.stuck in text for text in world.told)), world.told)

    def test_it_says_how_many_cards_went(self):
        """走回去试了几回、用掉几张，分开说：有的回一张都没投。"""
        world, loop = self.begin((SHOOK_OFF, HERE), (Outcome("escaped", "它一直横着跑，怕投空，没有投。"), HERE), (SHOOK_OFF, HERE),
                                 calm=4., answers={"yours": "先不管它"}, rules={"after": "stop"})
        drive(loop, world)
        self.assertTrue(any("走回去试了 3 回，用掉 2 张卡，都没抓到" in text for text in world.told), world.told)
        self.assertIn("用掉 2 张卡", world.told[-1])

    def test_paused_in_the_middle_goes_on_afterwards(self):
        """抓到一半暂停：人还停在星结界面里，先告诉他。不算一回，不问他，也不交给他；点了继续，自己退出来，走回去看清它还在再接着抓。
        卡已经投出去、没看到结果的不行：先请他弄好，再交给他。"""
        world, loop = self.begin((CUT, HERE), (CAUGHT, AWAY))
        world.during = lambda: len(world.rounds) == 1 and loop.pause()
        drive(loop, world, until=lambda: loop.phase == "paused")
        self.assertEqual(0, loop.run["special"]["throws"])
        self.assertIn("请按一下 G", world.told[-1])
        loop.resume()
        drive(loop, world, until=lambda: loop.run["caught"])
        self.assertEqual(([], 2), (world.asked, len(world.rounds)))
        self.assertIn(("home",), world.log)
        world, loop = self.begin((replace(UNCLEAR, back=False, stuck=G), HERE), answers={"yours": "先不管它"})
        world.during = loop.pause
        drive(loop, world, until=lambda: len(world.asked) == 2)
        self.assertEqual(["page", "yours"], world.asked)

    def test_paused_right_after_it_was_caught(self):
        """说好处理完一只就停的：刚抓到就按了暂停，点继续以后不能把这句话忘了，接着去打下一只、再用卡。断在这里重开的也一样。"""
        for how in ("暂停", "重开"):
            world, loop = self.begin((CAUGHT, AWAY), rules={"after": "stop"})
            drive(loop, world, until=lambda: loop.phase == "again")
            if how == "暂停":
                loop.pause()
                drive(loop, world, until=lambda: loop.phase == "paused")
                loop.resume()
            else:
                loop = self.hunt(world, saved=copy.deepcopy(world.saved), after="stop")
            blows = len(world.strikes)
            with self.subTest(how):
                drive(loop, world)
                self.assertEqual(("done", blows), (loop.phase, len(world.strikes)), world.told[-3:])
                self.assertIn("特殊奇波处理完了", world.told[-1])

    # ---- 存盘 ----

    def test_a_checkpoint_from_before(self):
        """上一版存下的进度，特殊奇波那一条少几样：照样接得上。试过的当碰过它。"""
        for tried in (0, 1):
            world, loop = self.begin((CAUGHT, AWAY), calm=4.)
            drive(loop, world, until=lambda: loop.phase == "act")
            saved = copy.deepcopy(world.saved)
            saved["ledger"].pop("off")
            for name in HuntLoop._fresh_marks():
                saved["run"]["special"].pop(name)
            for name in ("cards", "again", "beside"):
                saved["run"].pop(name)
            saved["run"]["special"]["throws"] = tried
            again = self.hunt(world, saved=saved)
            with self.subTest(tried=tried):
                self.assertEqual((tried > 0, tried > 0), (again.run["special"]["stirred"], again.run["special"]["touched"]))
                drive(again, world, until=lambda: again.meter.visits >= 3)
                self.assertEqual((1, 0), (again.run["caught"], world.hidden_hits))

    def test_broken_rows_in_the_ledger(self):
        world = Hostile(make_plan(n=2))
        good = {"region": "xysg", "place": [60., 0.], "until": world.t + 60.}
        bad = {**good, "until": world.t - 1.}, {**good, "until": None}, {**good, "place": None}, {**good, "place": [1., "2"]}, {name: good[name] for name in ("place", "until")}, 3, None
        for off, kept in (([good], 1), ([good, *bad], 1), ("坏的", 0), (None, 0)):
            with self.subTest(off=off):
                loop = self.hunt(world, saved={"schema": 1, "run": None, "ledger": {"raise": "kept", "restore": {}, "off": off}})
                self.assertEqual(kept, len(loop.ledger["off"]))


@unittest.skipUnless(WIRED, "群落循环还没接上自动星结")
class PauseButtonTests(port_tests.Bench):
    """界面上的「暂停」「停止」动的是任务，流程那边还不知道。从 hunt_hands.run 那一圈走。"""
    run_it = port_tests.DriverTests.run_it

    def capture(self, press, *ends):
        """碰到特殊奇波以后，capture_hands.for_hunt 换成假的：头一回抓到一半，用户按下 press()。结局照真的 catch() 那时候回来的写。"""
        world, self.calls = port_tests.World(n=1), []

        def for_hunt(port, purse, kind, place):
            self.calls.append(kind)
            world.advance(5.)
            if len(self.calls) == 1:
                press()
            for mob in world.living():
                mob.bar = False
            end = ends[len(self.calls) - 1]
            if end.how == "caught":
                for mob in world.specials():
                    mob.hp = 0.
            if end.stuck:
                world.scene = "other"
            return end
        world.on_tick = lambda: world.fought and not self.put and self.put.append(world.put("xysg:0", at=(-50., 6.)))
        self.put = []
        self.back = self.enterContext(patch.object(port_tests.HuntPort, "_home", Mock(side_effect=lambda: setattr(world, "scene", "world") or Result(True))))
        self.enterContext(patch.object(capture_hands, "for_hunt", for_hunt))
        self.enterContext(patch.object(capture_plan, "Purse", lambda *a, **k: NS(offer=NS(cards=()), over=Mock())))
        return self.run_it(world, port_tests.Order("xysg", port_tests.LINES, hours=1., low=1, anyway=True, special="capture", ticket="凭证", raise_first=False))          # 先调档要问人，是另一份的事

    def test_pause_then_go_on(self):
        """按了暂停，过一会儿点继续：自己退出星结界面，接着抓这一只，不问他，也不算试过一回。"""
        def press():
            self.task.pause()
            self.world.at_resume = self.world.t + 25.
        real = port_tests.Task.sleep

        def sleep(task, seconds):
            real(task, seconds)
            if task.paused and self.world.t >= getattr(self.world, "at_resume", inf):
                task.unpause()
        with patch.object(port_tests.Task, "sleep", sleep):
            self.capture(press, CUT, CAUGHT)
        self.assertEqual((2, []), (len(self.calls), self.world.asked), self.said())
        self.back.assert_called()
        self.assertIn("请按一下 G", self.said(), "停着的时候他可能自己接着玩")
        self.assertNotIn("交给你", self.said())
        self.assertIn("抓到了一只", self.said())

    def stopped(self, end):
        with self.assertRaises((port_tests.LaunchPaused, port_tests.TaskDisabledException)):
            self.capture(lambda: setattr(self.task, "enabled", False), end)
        self.assertEqual((1, [], None), (len(self.calls), self.world.asked, self.loop.question))
        self.assertNotIn("交给你", self.said())
        return self.said()

    def test_stop_asks_nothing_more(self):
        """点了停止：不再问他，也不再说交给他。投出去过一张的、画面还停在星结界面里的，那句话要说完；用掉几张、抓到几只先记好账。"""
        said = self.stopped(Outcome("left", "你点了停止。刚投出去一张，还没看到结果，请你看一眼。", 1, back=False, stirred=True, stuck=G, unsure=True))
        self.assertIn("刚投出去一张，还没看到结果", said)
        self.assertIn("请按一下 G", said)
        self.assertIn("用掉 1 张卡", said)
        self.assertEqual(1, len(self.loop.ledger["off"]), "下次开打也不在它旁边打")

    def test_stop_before_anything_was_thrown(self):
        self.stopped(Outcome("left", "你点了停止。"))
        self.assertEqual([], self.loop.ledger["off"], "一张没投，和没碰过一样")

    def test_stop_with_the_screen_still_open(self):
        said = self.stopped(Outcome("left", "你点了停止。", back=False, stuck=G))
        self.assertIn("请按一下 G", said, "在那里点左键就是投卡")
        self.assertEqual(1, len(self.loop.ledger["off"]), "他可能顺手投一张：下次开打先问他")

    def signed_out(self, end):
        """号被别的设备顶下线：整趟停，不问他弄好了没有，也不说交给他。end 是抓到一半收的场；None 是拿起快手的时候就看见了。"""
        words, look, gone = "这个号在别的设备上登录了，软件已经停下。", port_tests.HuntPort._look, []

        def press():
            gone.append(1)
            if end is None:
                raise work.SignedOut(words)

        def seen(port):
            if gone:
                raise work.SignedOut(words)
            return look(port)
        with patch.object(port_tests.HuntPort, "_look", seen), patch("src.kibo.kicked.held", lambda: gone or None), self.assertRaises(port_tests.LaunchPaused):
            self.capture(press, end or CAUGHT)
        self.assertEqual((1, [], None), (len(self.calls), self.world.asked, self.loop.question))
        self.assertNotIn("交给你", self.said())
        self.assertIn(words, self.said())
        self.assertNotIn("。。", self.said())
        return self.said()

    def test_signed_out_before_anything_was_pressed(self):
        self.assertNotIn("张卡", self.signed_out(None))

    def test_signed_out_with_a_card_in_the_air(self):
        said = self.signed_out(Outcome("left", "这个号在别的设备上登录了，软件已经停下。刚投出去一张，还没看到结果，请你看一眼。", 1, back=False, stirred=True, stuck=G, unsure=True))
        self.assertIn("用掉 1 张卡", said)
        self.assertEqual(1, len(self.loop.ledger["off"]))

    def test_stop_right_after_it_was_caught(self):
        said = self.stopped(CAUGHT)
        self.assertIn("抓到 1 只特殊奇波", said)
        self.assertIn("用掉 1 张卡", said)
        self.assertEqual([], self.loop.ledger["off"])


@unittest.skipUnless(WIRED, "群落循环还没接上自动星结")
class BorrowedHandsTests(hand_tests.ai.FakeTask):
    """群落循环的那双手是借来的（RouteHands）。"""
    hands = hand_tests.BlankClickTests.hands

    def test_closing_the_page(self):
        """关介绍页那一下一样先看再点、带着时限，点没点出去也带得回来。"""
        for changes, clicks in (((), 1), (((.2, "inside"),), 0)):           # 后一种：头一遍认字的时候还是介绍页，认完已经自己关了
            game = hand_tests.PageGame(*changes)
            self.hands(game)
            borrowed, own = hand_tests.ai.Task._execute.__globals__, hunt_hands._Hands._do.__globals__           # 假时钟、假识字也给这双手换上
            self.enterContext(patch.dict(own, time=borrowed["time"], look_at=borrowed["look_at"]))
            self.enterContext(patch.object(hunt_hands._Hands, "read", borrowed["_Hands"].read))
            self.task._child, self.task.paused, self.task.executor.blocked_by_pause = game, False, lambda: False
            hand = hunt_hands.RouteHands(self.task, None)
            self.assertIs(False, hand.spot(.12, .6, "空白", lambda frame: False), "没点出去的要说没点")
            self.assertEqual("world", capture_hands.shut(hand))
            self.assertEqual(["page"] * clicks, [screen for _, screen in game.clicks])


@unittest.skipUnless(WIRED, "群落循环还没接上自动星结")
class BeforeItStartsTests(unittest.TestCase):
    """开跑之前就查：别等打了几小时、特殊奇波出来了，才说投不了。"""
    setUp = port_tests.OrderTests.setUp

    def test_no_pictures_of_the_cards(self):
        """这台电脑上没有卡面图样：不开始，说清楚为什么；点过的头还在，补上图样不用重新点。"""
        ticket = capture_plan.agree(capture_plan.Offer("这一趟碰到的", (), ("1000001",), 3, 6, (None,)))
        hunt_hands.write_order(["苗鸡"], "xysg", special="capture", ticket=ticket)
        with patch.object(capture_plan, "faces", return_value=None):
            self.assertIsNone(hunt_hands.begin(self.task))
        self.assertIn("没有星结卡的图样", self.task.log_info.call_args.args[0])
        with patch.object(capture_plan, "_recognisable"):
            self.assertEqual("capture", hunt_hands.begin(self.task).special)


if __name__ == "__main__":
    unittest.main()
