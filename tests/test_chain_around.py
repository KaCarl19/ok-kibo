"""挂机单子一遍一遍做、整张点一次头用卡抓特殊奇波：每天那几样一天一回，过了 4 点先做新的，到时候收尾；卡不多用一张；中间断了接着做。
钟、游戏、外壳、关机都是假的；头、凭证、账本是真的，写在临时文件里。约定见 docs/spec/chain.md「自动抓」「一直循环到」、docs/spec/list-cards.md。"""
import os

os.environ["KIBO_NEVER_SHUT_DOWN"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from src.kibo import capture_plan, catch_cards, catch_skips, chain, kicked, list_cards
from src.kibo.capture_plan import Book, Purse, Refused, Rules, Target
from src.kibo.chain import CATCH, CHEST, EGG, HUNT, NEXT, RUN, Item, Report
from src.kibo.chain_laps import LEAST_S
from src.kibo.records import BEIJING
from src.ui import actions, chain_kinds as kinds, chain_run
from src.ui.chain_run import Runner
from src.ui.hunting import Hunting
from tests.test_capture_plan import EASY, PLAIN
from tests.test_chain_run import NOW, Walk, facts

HOUR, DAY = 3600., 86400.
FULL = "到了你设的时长，打了 3 小时。这次用了 3 小时"
TAKES_M = {RUN: 47, EGG: 20, CHEST: 15}


class World(Walk):
    """一个会自己走的假游戏。开始了一样就做那么久；到了 specials 写的时刻冒出一只特殊的，带着凭证的去抓。"""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.who, self.settings = Path(folder.name) / "capture_log.jsonl", Mock(tag="甲号"), Rules()
        for what in (patch.object(catch_skips, "PATH", Path(folder.name) / "kibo_skips.json"), patch.object(catch_cards, "PATH", Path(folder.name) / "kibo_cards.json"), patch.object(capture_plan, "PATH", self.path),
                     patch.object(capture_plan.account, "at", return_value=self.who), patch.object(capture_plan, "faces", return_value={}), patch.dict(list_cards._ended, clear=True), patch.dict(capture_plan._tickets, clear=True),
                     patch("src.kibo.game_launcher.playing", return_value=""), patch("src.ui.panels.p_hunt.unfit", lambda _catches: ("", False)), patch.object(kinds, "card_rules", lambda: self.settings),
                     patch.object(kinds, "met", self._met), patch.object(kinds, "owes", lambda item: False), patch.object(kicked, "held", lambda: self.held)):
            self.enterContext(what)
        self.held, self.doing, self.specials, self.marks, self.log, self.ends = None, None, [], {}, [], {}
        self.phase, self.extra, self.base = "run", {}, {}         # 正做着的时候是哪一步（暂停着的写 pause）、反复打奇波另外几格、每一眼都有的
        self.run.fresh_start = Mock(return_value=False)

    # ---- 假的那一头 ----
    def wall(self):
        return NOW + timedelta(seconds=self.clock - 1000)

    def stamp(self):
        return self.wall().timestamp()

    def book(self):
        return Book(self.path, clock=self.stamp)

    def _begin(self, id):
        def start(item, plan, rest, window, ticket=""):
            self.starts.append((id, item.map, rest, dict(actions._run.also), actions._run.auto))
            if self.why:
                return self.why
            minutes = 1 if rest.give else item.hours * 60 - rest.minutes if id == HUNT else TAKES_M[id] - 5 * (rest.seg - 1)          # 跑图停在半路的，从那一段接
            purse = Purse(ticket, lambda: self.settings, self.book(), clock=self.stamp) if ticket else None
            self.doing = {"id": id, "end": self.clock + minutes * 60, "kills": 0, "purse": purse, "found": 0, "stop": False, "began": self.clock, "seg": rest.seg}
            self.log.append((self.wall(), id, bool(ticket), round(minutes)))
            return ""
        return start

    def _stop_all(self, at_once=False, why=""):
        if self.doing:
            self.doing["stop"] = True
        return super()._stop_all(at_once, why)

    def _met(self, since):
        day = chain.day_at(self.wall())
        return {id: (how, "多半是加多利", place, chain.day_at(first)) for id, (how, place, first, tried) in self.marks.items() if chain.day_at(first) == day and (first >= since or tried is not None and tried >= since)}

    def _turn_up(self, one):
        """冒出来一只：带着卡包的照单子去抓，投到抓到、或者不许再投为止。"""
        _at, id, place, results = one
        how, tried, purse, doing = chain.LEFT, None, self.doing["purse"], self.doing
        doing["found"] += 1
        for result in results if purse is not None else ():
            try:
                card = purse.spend(PLAIN, Target(id, EASY, special="异色"), .5)
            except Refused as why:
                self.refused = str(why)
                break
            purse.settle(card, result)
            tried = self.wall()
            if result == "caught":
                how = chain.CAUGHT
                break
        self.marks[id] = how, place, self.wall(), tried

    def tick(self, step=30.):
        doing = self.doing
        self.clock += step
        if doing is None:
            self.f = replace(facts(**self.base), now=self.wall(), ending=self.f.ending, told=self.f.told, hunt=self.f.hunt, found=self.f.found, ending_text=self.f.ending_text) if self.f.ending else facts(**self.base)
            self.run.beat(self.f)
            return
        if self.specials and self.wall() >= self.specials[0][0]:
            self._turn_up(self.specials.pop(0))
        doing["kills"] = int((self.clock - doing["began"]) / 120)
        hunt = Hunting(kills=doing["kills"], **self.extra) if doing["id"] == HUNT else None
        if self.phase == "pause" or self.extra:                # 停着、正等着、正收着尾的，不会自己做完
            doing["end"] = max(doing["end"], self.clock + 1)
        ending = self.ends.get(doing["id"], "") if self.clock - doing["began"] > 60 else ""
        if doing["stop"] or self.clock >= doing["end"] or ending:
            told = FULL if doing["id"] == HUNT and self.clock >= doing["end"] else ""
            where = dict(maps=("xysg",), seg=doing["seg"] + int(self.clock - doing["began"]) // 300) if doing["id"] == RUN else {}
            self.f, self.doing = facts(**self.base, **where, ending=ending or ("stopped" if doing["stop"] else "done"), told=told, hunt=hunt, found=doing["found"]), None
        else:
            self.f = facts(**self.base, phase=self.phase, hunt=hunt, found=doing["found"], maps=("xysg",), seg=doing["seg"] + int(self.clock - doing["began"]) // 300)
        self.run.beat(self.f)

    def until(self, when, step=30.):
        while self.wall() < when:
            self.tick(step)

    # ---- 排单子 ----
    def list(self, *ids, until=None, cards=False, **more):
        plan = self.plan(*ids, until=until.strftime(chain.UNTIL) if until else "", special=CATCH if cards else more.pop("special", chain.ON), **more)
        listed = kinds.cards_list(plan, "单子甲") if cards else None
        self.assertEqual((), self.run.begin(plan, facts(), self.host, listed))
        return plan

    def reopen(self, after=60.):
        """软件没了又打开：内存里的都没了，存着的单子和账本还在。"""
        saved = json.loads(json.dumps(self.run.snapshot()))
        list_cards._ended.clear()
        capture_plan._tickets.clear()
        self.doing, self.f = None, facts()
        self.clock += after
        made = Runner.resume(saved, self.wall(), clock=lambda: self.clock, today=self.wall)
        self.assertIsNotNone(made)
        made.host, made.fresh_start, self.run = self.host, Mock(return_value=False), made
        return saved

    def thrown(self):
        return [row for row in map(json.loads, self.path.read_text("utf-8").splitlines()) if row["event"] == "throw"] if self.path.exists() else []

    def began(self, id):
        return [when for when, one, *_ in self.log if one == id]


def bj(day, hour=0, minute=0, month=12, year=2026):
    return datetime(year, month, day, hour, minute, tzinfo=BEIJING)


class ThreeDays(World):
    """从头到尾走三天：两只特殊的，一只抓到、一只没抓成；卡用完；中间软件没了一回；到时候收尾、关机。"""

    def test_from_the_start_to_the_last_minute(self):
        end = datetime(2027, 1, 1, 22, 0, tzinfo=BEIJING)
        self.specials = [(bj(30, 4, 30), "甲", "新芽山谷，唤雷遗迹传送点东边 120 米", ["escaped", "caught"]),
                         (bj(31, 9, 0), "乙", "弗利斯城邦，风车传送点南边 60 米", ["escaped"] * 9),
                         (bj(1, 4, 40, 1, 2027), "丙", "新芽山谷，湖边", ["caught"])]
        self.list(RUN, EGG, Item(HUNT, hours=3), until=end, cards=True, cap=4, each=3, total=4, off=True)
        self.until(bj(31, 12, 0))
        self.assertTrue(any(kind == HUNT and when.date() == bj(31).date() for when, kind, *_ in self.log))
        saved = self.reopen()
        self.assertEqual((1, None), (1, saved["hours_left"] and None))
        self.until(end - timedelta(minutes=1))
        self.assertIn(self.run.state, ("doing", "gap", "retry"))
        self.off.assert_not_called()
        self.until(end + timedelta(minutes=10))

        # 每天那几样一天一回，过了 4:05 先做它们
        for kind in (RUN, EGG):
            days = [chain.work_day(when) for when in self.began(kind)]
            self.assertEqual(["2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"], days, kind)
        for when in self.began(RUN)[1:]:
            self.assertLess((when - when.replace(hour=4, minute=5)).total_seconds(), 120, "换了新的一批马上就去，不等手上那几小时打完")
        gaps = [(after[0] - before[0]).total_seconds() / 60 - before[3] for before, after in zip(self.log, self.log[1:])]
        self.assertLess(max(gaps), 15, "中间的时间都在打，没有空站着")
        self.assertFalse([one for one in self.log if one[0] >= end], "到时候了就不再开始")

        # 卡：一共四张，都投给了特殊的；第三只没卡了，只记位置
        rows = self.thrown()
        self.assertEqual((4, {"甲": 2, "乙": 2}), (len(rows), {id: sum(row["target"] == id for row in rows) for id in ("甲", "乙")}))
        self.assertTrue(all(row["special"] for row in rows))
        self.assertIn("一共最多 4 张", self.refused)
        self.assertNotIn(True, [one[2] for one in self.log if one[0] > bj(31, 9)], "用完以后开始的都不带凭证")
        self.assertTrue(all(one[2] for one in self.log if one[1] in (RUN, HUNT) and one[0] < bj(31, 8)))
        self.assertFalse(any(one[2] for one in self.log if one[1] == EGG), "捡蛋只记位置")

        # 早上看的结果
        report = Report.of(self.host.kept["chain_last"])
        self.assertEqual(("done", 1, 4, 3), (report.how, report.caught, report.cards, report.found))
        self.assertGreater(report.laps, 8)
        self.assertEqual({"弗利斯城邦，风车传送点南边 60 米", "新芽山谷，湖边"}, {place for row in report.rows for how, _who, place, *_ in row.met if how == chain.LEFT})
        self.assertTrue(any("中途关了" in line for line in report.rescues))
        self.assertEqual(self.host.kept["chain_past"], self.host.kept["chain_last"])
        said = "\n".join(f"{row.name} {row.note}" for row in self.run.look(None).rows)
        self.assertNotIn("还留在弗利斯城邦，风车传送点南边 60 米", said, "是昨天的，4 点已经换掉")
        self.assertRegex(said, "弗利斯城邦，风车传送点南边 60 米.*换掉")
        self.assertIn("还留在新芽山谷，湖边", said, "今天的还在")

        # 头到此为止；关机在这以后才数
        self.assertIsNone(self.run.nod)
        self.assertEqual(1, self.off.call_count)
        ended = [row for row in map(json.loads, self.path.read_text("utf-8").splitlines()) if row["event"] == "over" and row.get("why")]
        self.assertEqual([list_cards.LATE], [row["why"] for row in ended])


class Laps(World):
    def test_only_once_is_still_only_once(self):
        self.list(RUN, Item(HUNT, hours=1))
        self.until(NOW + timedelta(hours=8))
        self.assertEqual(([RUN, HUNT], "over"), ([one[1] for one in self.log], self.run.state))
        self.assertEqual({1}, {row.lap for row in self.run.report.rows})

    def test_the_day_things_wait_for_the_next_batch(self):
        """单子上只有每天那几样：今天的做完了就歇着，等到 4:05。歇着的时候他按停止键不算叫停。"""
        self.list(EGG, CHEST, until=bj(31, 6))
        self.until(bj(30, 1))
        self.assertEqual(("rest", 2), (self.run.state, len(self.log)))
        now = self.run.look(self.f)
        self.assertIn("今天的都做完了", now.line)
        self.assertFalse(now.moving, "歇着的时候别的开始按钮照常能点")
        actions._run.stopped_at = self.clock
        self.until(bj(30, 4, 4))
        self.assertEqual(2, len(self.log))
        self.until(bj(30, 6))
        self.assertEqual([EGG, CHEST, EGG, CHEST], [one[1] for one in self.log])
        self.assertEqual((4, 5), (self.log[2][0].hour, self.log[2][0].minute))
        self.assertEqual("rest", self.run.state)
        self.run.cancel()
        self.assertEqual(("over", "stopped", 4), (self.run.state, self.run.report.how, len(self.run.report.rows)))

    def test_hunting_goes_on_where_it_was(self):
        """打到一半换了新的一批：先做新一天的，回头只打剩下的时间，不从头数。"""
        self.list(RUN, Item(HUNT, hours=12), until=bj(31, 3))
        self.until(bj(30, 6))
        hunts = [one for one in self.log if one[1] == HUNT]
        self.assertEqual(12 * 60, hunts[0][3])
        self.assertAlmostEqual(12 * 60 - (bj(30, 4, 5) - hunts[0][0]).total_seconds() / 60, hunts[1][3], delta=3)
        self.assertEqual([RUN, HUNT, RUN, HUNT], [one[1] for one in self.log])
        rows = self.run.laps.before
        self.assertEqual([RUN], [row.kind for row in rows], "还没打完的先不写成做完了")

    def test_not_while_a_special_one_is_right_there(self):
        """4:05 那一刻跟前正有一只特殊的：等它处理完再走，正抓着不能打断。"""
        self.list(RUN, Item(HUNT, hours=12), until=bj(31, 3))
        self.until(bj(30, 4))
        with patch.object(Hunting, "caught", True, create=True):
            real = self.run._new_day
            self.assertFalse(real(facts(phase="run", hunt=Hunting(kills=3, caught=True))))
        self.until(bj(30, 4, 10))
        self.assertEqual(RUN, self.log[-1][1])

    def test_begun_before_four_is_done_again_after(self):
        self.list(RUN, Item(HUNT, hours=1), until=bj(30, 9), at="03:40")
        self.until(bj(30, 9, 5))
        first, second = self.began(RUN)
        self.assertEqual((3, 40), (first.hour, first.minute))
        self.assertLess(second - bj(30, 4, 27), timedelta(minutes=2), "昨天那一批没跑完就换了：跑完再跑一回新的")

    def test_the_hunt_is_told_only_what_is_left(self):
        """离收尾只剩一个多小时：就叫它打这么久，自己收工，不用从外面叫停。"""
        self.list(Item(HUNT, hours=5), until=NOW + timedelta(minutes=90))
        self.until(NOW + timedelta(hours=3))
        self.assertEqual([90], [one[3] for one in self.log])
        self.assertEqual(("over", "done"), (self.run.state, self.run.report.how))

    def test_winds_up_whatever_it_is_doing(self):
        """到时候了正跑着图、正等着再试：都收尾，不再开始，头也作废。"""
        for ending, minutes in (("", 40), ("help:dropped", 40)):
            with self.subTest(ending):
                self.setUp()
                self.ends = {RUN: ending} if ending else {}
                self.list(RUN, until=NOW + timedelta(minutes=minutes), cards=True, off=True)
                self.until(NOW + timedelta(minutes=minutes, seconds=90))
                started = len(self.log)
                self.assertIn(self.run.state, ("count", "over"))
                self.assertIsNone(self.run.nod)
                self.until(NOW + timedelta(hours=3))
                self.assertEqual(started, len(self.log))
                self.doCleanups()

    def test_does_not_spin(self):
        """一遍一遍都马上做不成：隔得越来越久，不来回空转。"""
        self.ends = {HUNT: "done"}
        self.list(Item(HUNT, hours=3), until=NOW + timedelta(hours=20))
        self.until(NOW + timedelta(hours=19))
        self.assertLess(len(self.log), 100)
        self.assertGreater(len(self.log), 30, "可也没有放着不管")

    def test_two_laps_are_some_way_apart(self):
        self.why = "nothing"                                   # 没有要做的，马上就算做完了
        self.list(EGG, Item(HUNT, hours=1), until=NOW + timedelta(hours=10))
        self.until(NOW + timedelta(hours=2))
        hunts = sum(one[0] == HUNT for one in self.starts)
        self.assertLessEqual(hunts, 2 * HOUR / LEAST_S + 1)

    def test_not_done_today_is_tried_in_the_next_lap(self):
        """捡蛋卡住了：不原地等，先打一小时奇波，下一遍再补；一天补到头就算了，第二天从头来。"""
        self.ends = {EGG: "help:stuck"}
        self.list(EGG, Item(HUNT, hours=1), until=bj(30, 20))
        self.until(bj(30, 3, 50))
        self.assertGreater(len(self.began(EGG)), 2)
        self.assertTrue(all(one[1] != two[1] for one, two in zip(self.log, self.log[1:])), "中间都隔着一回反复打奇波")
        self.ends = {}
        self.until(bj(30, 9))
        self.assertEqual(1, sum(when >= bj(30, 4, 5) for when in self.began(EGG)))

    def test_does_not_stand_by_one_for_days(self):
        """跑图一开就掉线，一直这样：试够了先放下，去打奇波，下一遍再来。"""
        self.ends = {RUN: "help:dropped"}
        self.list(RUN, Item(HUNT, hours=2), until=bj(31, 22))
        self.until(bj(30, 3))
        self.assertIn(HUNT, [one[1] for one in self.log])
        self.ends = {}
        self.until(bj(30, 12))
        self.assertTrue(any(row.kind == RUN and row.how == "done" for row in (*self.run.laps.before, *self.run.rows)))

    def test_signed_out_stops_everything(self):
        self.list(RUN, Item(HUNT, hours=3), until=bj(31, 9), cards=True)
        self.until(NOW + timedelta(minutes=20))
        self.ends, self.held = {RUN: "help:kicked"}, kicked.Out(kicked.KICKED)
        self.until(bj(30, 12))
        self.assertEqual(("stuck", 1), (self.run.state, len(self.log)))
        self.assertTrue(self.run.snapshot()["halted"])

    def test_skipped_and_cut_off_in_the_same_breath(self):
        """他刚点了跳过跑图，还没停好软件就没了：今天的跑图算过去了，接回来、下一遍都不再跑；明天照跑。用掉的卡只算一回。"""
        self.specials = [(NOW + timedelta(minutes=5), "甲", "湖边", ["escaped"])]
        self.list(RUN, Item(HUNT, hours=1), until=bj(30, 12), cards=True)
        self.until(NOW + timedelta(minutes=10))
        self.run.skip()
        self.assertEqual("gap", self.reopen()["state"])
        self.until(bj(30, 3, 30))
        self.assertEqual(1, len(self.began(RUN)))
        self.until(bj(30, 6))
        self.assertEqual(2, len(self.began(RUN)))
        self.until(bj(30, 13))
        self.assertEqual((1, [RUN]), (self.run.report.cards, [row.kind for row in self.run.report.rows if row.how == "skipped"]))

    def test_cut_off_while_resting(self):
        self.list(EGG, until=bj(31, 6))
        self.until(bj(30, 1))
        self.reopen()
        self.assertEqual("rest", self.run.state)
        self.until(bj(30, 5))
        self.assertEqual(2, len(self.log))

    def test_off_past_the_end_just_ends(self):
        """软件断着的时候过了他定的时间：打开以后只写结果，什么都不做。"""
        self.list(RUN, Item(HUNT, hours=3), until=NOW + timedelta(hours=3), cards=True)
        self.until(NOW + timedelta(hours=1))
        self.reopen(4 * HOUR)
        started = len(self.log)
        for _ in range(10):
            self.tick()
        self.assertEqual(("over", started), (self.run.state, len(self.log)))
        self.assertIsNone(self.run.nod)

    def test_an_old_save_is_read(self):
        """以前存的没有循环、用卡那几格：照只做一遍、没点过头接着做。"""
        self.list(RUN, EGG)
        self.until(NOW + timedelta(minutes=5))
        saved = json.loads(json.dumps(self.run.snapshot()))
        for key in ("whole", "laps", "nod", "nod_id", "nod_why", "since"):
            del saved[key]
        for part in saved["progress"]["parts"]:
            for key in ("no", "lap_day", "at", "met", "cards"):
                del part[key]
        for key in ("until", "cap", "each", "total"):
            del saved["list"][key]
        made = Runner.resume(saved, self.wall(), clock=lambda: self.clock, today=self.wall)
        self.assertEqual((None, None, 2), (made.laps, made.nod, len(made.whole)))

    def test_times_that_do_not_fit(self):
        for until, words in ((NOW - timedelta(hours=1), "已经过了"), (NOW + timedelta(minutes=5), "晚 30 分钟"), (NOW + timedelta(days=9), "7 天")):
            short = self.run.begin(self.plan(RUN, until=until.strftime(chain.UNTIL)), facts(), self.host)
            self.assertIn(words, short[0].words)
            self.assertEqual("idle", self.run.state)


class Cards(World):
    def test_without_the_nod_it_is_as_before(self):
        """选了自动抓、没有点过的清单：照旧只记位置，一张卡不用。"""
        self.specials = [(NOW + timedelta(minutes=10), "甲", "湖边", ["caught"])]
        self.assertEqual((), self.run.begin(self.plan(RUN, special=CATCH), facts(), self.host))
        self.until(NOW + timedelta(hours=2))
        self.assertEqual(([], [False]), (self.thrown(), [one[2] for one in self.log]))
        self.assertEqual(kinds.FOUND_GO, self.starts[0][3][actions.ON_FOUND])
        self.assertIn("还留在湖边", "\n".join(row.name for row in self.run.look(None).rows))

    def test_lands_only_when_it_may_catch(self):
        self.list(RUN, cards=True)
        self.until(NOW + timedelta(minutes=5))
        also = self.starts[0][3]
        self.assertEqual((actions.CATCH, True, True, False), tuple(also[key] for key in (actions.ON_FOUND, actions.FOLLOW, actions.CLIMB, actions.EGGS_AFTER)))

    def test_taken_back_at_once(self):
        """点了「先别抓了」：正做着的那一样也不投；单子照做，重开以后也不会又抓。"""
        self.specials = [(NOW + timedelta(minutes=20), "甲", "湖边", ["caught"]), (NOW + timedelta(hours=2), "乙", "山上", ["caught"])]
        self.list(RUN, Item(HUNT, hours=3), cards=True)
        self.until(NOW + timedelta(minutes=10))
        now = self.run.look(self.f)
        self.assertIn("chain_no_cards", [press.do for press in now.presses])
        self.assertIn("还能用 10 张卡", now.line)
        purse, before = self.doing["purse"], self.run.mark()
        self.run.hands_off()
        self.assertEqual(list_cards.BACK, purse.off())
        self.assertNotEqual(before, self.run.mark(), "马上存一份")
        self.assertIsNone(self.run.snapshot()["nod"])
        now = self.run.look(self.f)
        self.assertNotIn("chain_no_cards", [press.do for press in now.presses])
        self.assertIn("只记位置", now.line)
        self.until(NOW + timedelta(minutes=40))
        self.reopen()
        self.until(NOW + timedelta(hours=6))
        self.assertEqual(([], "over"), (self.thrown(), self.run.state))
        self.assertEqual((2, 0), (self.run.report.found, self.run.report.caught))

    def test_another_account(self):
        """换了游戏号：头当场没了，告诉他一声，换回来也不算。"""
        self.list(RUN, Item(HUNT, hours=3), cards=True)
        self.until(NOW + timedelta(minutes=10))
        self.who.tag = ""
        self.tick()
        self.assertIsNotNone(self.run.nod, "这一会儿认不出来，不算换了")
        self.who.tag = "乙号"
        self.tick()
        self.assertIsNone(self.run.nod)
        self.assertTrue(any("另一个游戏号" in text for text, _do in self.host.told))
        self.who.tag = "甲号"
        self.until(NOW + timedelta(hours=2))
        self.assertEqual([True, False], [one[2] for one in self.log])

    def test_what_the_cut_off_one_used_is_still_counted(self):
        """软件断在半路：那一回投掉的卡、标出来的，重新打开以后从账上、从地图上补数，不少写一张。"""
        self.specials = [(NOW + timedelta(minutes=20), "甲", "湖边", ["escaped", "escaped", "escaped"])]
        self.list(RUN, cards=True)
        self.until(NOW + timedelta(minutes=20, seconds=30), 15.)
        self.assertEqual(3, len(self.thrown()))
        self.reopen()
        self.until(NOW + timedelta(hours=3))
        row, = self.run.report.rows
        self.assertEqual((3, ["湖边"]), (row.cards, [one[2] for one in row.met]))

    def test_a_start_that_failed_gives_the_ticket_back(self):
        self.why = "busy"
        self.list(RUN, cards=True)
        for _ in range(3):
            self.tick()
        self.assertTrue(self.starts)
        self.assertEqual({}, capture_plan._tickets, "没开始成的凭证不留着")

    def test_the_nod_ends_with_the_list(self):
        for how in ("cancel", "done", "stop"):
            with self.subTest(how):
                self.setUp()
                self.list(RUN, cards=True)
                nod = self.run.nod
                self.until(NOW + timedelta(minutes=5))
                if how == "cancel":
                    self.run.cancel()
                elif how == "stop":
                    self._stop_all()
                self.until(NOW + timedelta(hours=2))
                self.assertEqual("over", self.run.state)
                self.assertTrue(nod.gone(self.stamp))
                list_cards._ended.clear()
                self.assertEqual(0, nod.look(self.book(), self.stamp)[0], "账上也写了，软件重开也不算")
                self.doCleanups()

    def test_not_one_more_card_after_he_gave_it_up(self):
        """点了「不做了」，手上这一样还在收尾：头马上作废，不等它停好。"""
        self.list(Item(HUNT, hours=3), cards=True)
        self.until(NOW + timedelta(minutes=10))
        purse = self.doing["purse"]
        self.assertGreater(purse.left("甲")[0], 0)
        with patch.object(actions, "press_stop"):
            self.run.cancel()
        self.assertEqual(("doing", 0), (self.run.state, purse.left("甲")[0]))
        self.assertTrue(purse.off())

    def test_the_list_he_saw_is_the_list_that_counts(self):
        plan = self.plan(RUN, special=CATCH, total=9)
        listed = kinds.cards_list(plan, "单子甲")
        for changed in (replace(plan, total=99), replace(plan, cap=4), replace(plan, until=(NOW + timedelta(days=1)).strftime(chain.UNTIL)), replace(plan, special=NEXT)):
            short = self.run.begin(changed, facts(), self.host, listed)
            self.assertEqual(["cards"], [one.key for one in short])
        self.assertEqual(("idle", []), (self.run.state, self.thrown()))

    def test_a_day_still_has_its_own_limit(self):
        self.settings = Rules(per_day=3)
        self.specials = [(NOW + timedelta(minutes=5 * n), str(n), "湖边", ["escaped"] * 9) for n in range(1, 5)]
        self.list(RUN, cards=True, total=50)
        self.until(NOW + timedelta(hours=2))
        self.assertEqual(3, len(self.thrown()))

    def test_his_star_key_was_changed(self):
        """星结键在游戏里改过：不带凭证开始，只记位置，不让任务停在那里。"""
        self.list(RUN, cards=True)
        with patch("src.ui.panels.p_hunt.unfit", lambda catches: ("星结键改过了", True) if catches else ("", False)):
            self.until(NOW + timedelta(minutes=5))
        self.assertEqual([False], [one[2] for one in self.log])


class Marks(unittest.TestCase):
    def test_what_is_read_off_the_map(self):
        """照地图上今天的标记写：这一样开始以后头一次看到的、去抓过的才算；说过看错了的不算。地图没起来就没有，不去开它。"""
        from src.kibo.map_service import MapService
        from src.kibo.kibo_marks import KiboMarks
        since = NOW
        with patch.object(MapService, "_instance", None):
            self.assertEqual({}, kinds.met(since))
        with tempfile.TemporaryDirectory() as folder:
            store = KiboMarks(Path(folder) / "marks.json", clock=lambda: NOW.timestamp() + 600)
            store.ensure_day()
            base = dict(region="xysg", x=4000., y=4000., precise_hits=3, hits=3, last=NOW.timestamp() + 500)
            store.data["marks"] = [{**base, "id": id, "first": NOW.timestamp() + first, **more} for id, first, more in (
                ("早先的", -600, {}), ("早先的去抓了", -600, {"catch": {"how": "caught", "text": "抓到了", "at": NOW.timestamp() + 60}}), ("新的", 60, {}), ("跑了", 90, {"catch": {"how": "gone", "text": "跑了", "at": NOW.timestamp() + 95}}), ("看错了", 90, {"doubt": True}))]
            with patch.object(MapService, "_instance", Mock(kibo_marks=store)):
                found = kinds.met(since)
        self.assertEqual({"早先的去抓了": chain.CAUGHT, "新的": chain.LEFT, "跑了": chain.GONE}, {id: how for id, (how, *_) in found.items()})
        self.assertTrue(all(place.startswith("新芽山谷") for _how, _who, place, _day in found.values()))
        self.assertEqual({chain.day_at(NOW)}, {one[3] for one in found.values()}, "是哪一天的，4 点以后好说它已经换掉")


class Words(unittest.TestCase):
    def test_who_catches(self):
        with patch("src.kibo.game_launcher.playing", return_value=""):
            items = tuple(map(Item, (RUN, EGG, CHEST, HUNT, RUN)))
            self.assertEqual((("跑图", "反复打奇波"), ("捡蛋", "捡宝箱")), kinds.who_catches(items))
            with patch.object(catch_skips, "READY", False):
                self.assertEqual(("反复打奇波",), kinds.who_catches(items)[0], "跑图那道门关上，单子里的跑图也只记")
        with patch("src.kibo.game_launcher.playing", return_value="ja"):
            self.assertFalse(kinds.can_catch(), "外服只记不抓")

    def test_what_the_hunt_is_given(self):
        item = Item(HUNT, hours=2, order={"region": "xysg", "wants": [["500002", True]]})
        plain, catches = kinds.order_of(item, CATCH), kinds.order_of(item, CATCH, ticket="凭证")
        self.assertNotIn("special", plain)
        self.assertEqual(("capture", "凭证", False, "continue"), tuple(catches[key] for key in ("special", "ticket", "raise_first", "after")))


del Walk                                                       # 引进来只当底子


if __name__ == "__main__":
    unittest.main()
