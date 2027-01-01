"""挂机单子只算不画的那一半：存取、几点开始、现成的几张、小结。时间都自己拨。"""
from dataclasses import replace
from datetime import datetime, timedelta
import unittest

from src.kibo import chain
from src.kibo.records import BEIJING

KNOWN = chain.RUN, chain.EGG, chain.CHEST, chain.HUNT


def at(day, hour, minute, second=0):
    return datetime(2026, 12, day, hour, minute, second, tzinfo=BEIJING)


class Saved(unittest.TestCase):
    def test_comes_back_as_it_was(self):
        plan = chain.Plan("23:30", (chain.Item(chain.RUN, "弗利斯城邦"), chain.Item(chain.RUN, "弗利斯城邦"), chain.Item(chain.HUNT, hours=5, order={"region": "xysg", "wants": [["100101", True]]})),
                          chain.ON, True, True)
        self.assertEqual(plan, chain.Plan.of(plan.row(), KNOWN))
        self.assertEqual("", chain.Plan.of(replace(plan, at="").row(), KNOWN).at, "现在就开始的也记得")

    def test_a_broken_one_loses_only_what_is_broken(self):
        self.assertEqual(chain.Plan(), chain.Plan.of(None, KNOWN))
        self.assertEqual(chain.Plan(), chain.Plan.of([1], KNOWN))
        rows = [{"kind": "run", "map": "不存在的图"}, {"kind": "放生"}, 7, {"kind": "hunt", "hours": 99, "order": "坏的"}, {"kind": "egg", "map": "新芽山谷", "hours": True}]
        got = chain.Plan.of({"at": "25:00", "items": rows, "special": "打它", "off": "是", "off_anyway": 1}, KNOWN)
        self.assertEqual((chain.FOUR, chain.ON, False, False), (got.at, got.special, got.off, got.off_anyway))
        self.assertEqual((chain.Item(chain.RUN), chain.Item(chain.HUNT), chain.Item(chain.EGG, "新芽山谷")), got.items)

    def test_no_more_than_so_many(self):
        rows = [{"kind": "egg"}] * 40
        self.assertEqual(chain.MOST, len(chain.Plan.of({"items": rows}, KNOWN).items))

    def test_nothing_that_is_still_shut_can_be_put_in(self):
        """门还关着的那几样，以前存着也读不回来。"""
        self.assertEqual((), chain.Plan.of({"items": [{"kind": "egg"}]}, (chain.RUN,)).items)

    def test_shutting_down_is_off_unless_asked(self):
        self.assertEqual((False, False), (chain.Plan().off, chain.Plan().off_anyway))
        self.assertEqual((False, False), (chain.once(chain.Plan(off=True, off_anyway=True)).off, chain.once(chain.Plan(off=True, off_anyway=True)).off_anyway))
        self.assertEqual("04:05", chain.once(chain.Plan("04:05")).at, "几点还记着，只是不会自己再来一次")


class Around(unittest.TestCase):
    """一直循环到几号几点。默认只做一遍。"""

    def test_once_unless_asked(self):
        self.assertEqual(("", None), (chain.Plan().until, chain.Plan().ends))
        plan = chain.Plan(until="2027-01-04 04:00")
        self.assertEqual(plan, chain.Plan.of(plan.row(), KNOWN))
        self.assertEqual(datetime(2027, 1, 4, 4, tzinfo=BEIJING), plan.ends)
        for bad in ("2027-1-4 4:00", "明天", "2027-13-01 04:00", 5, None):
            self.assertEqual("", chain.Plan.of({"until": bad}, KNOWN).until, bad)

    def test_what_is_wrong_with_that_time(self):
        now = at(29, 22, 53)
        for start, until, why in (("", "", ""), ("", "2026-12-29 22:50", "past"), ("", "2026-12-29 23:10", "soon"), ("04:05", "2026-12-30 04:00", "soon"), ("04:05", "2026-12-30 05:00", ""),
                                  ("", "2027-01-05 22:53", ""), ("", "2027-01-05 23:00", "far")):
            with self.subTest(start=start, until=until):
                self.assertEqual(why, chain.until_wrong(chain.Plan(start, until=until), now))

    def test_a_new_day_starts_a_little_after_four(self):
        self.assertEqual(chain.work_day(at(30, 4, 4)), chain.work_day(at(29, 22, 0)))
        self.assertNotEqual(chain.work_day(at(30, 4, 5)), chain.work_day(at(30, 4, 4)))


class Cards(unittest.TestCase):
    def test_what_he_picked_is_kept(self):
        plan = chain.Plan(special=chain.CATCH, cap=4, each=2, total=30)
        self.assertEqual(plan, chain.Plan.of(plan.row(), KNOWN))
        plain = chain.Plan()
        self.assertEqual(chain.ON, plain.special, "默认只记位置")
        for bad in ({"cap": 5}, {"cap": -1}, {"cap": True}, {"each": 0}, {"each": 11}, {"total": 0}, {"total": 201}, {"total": "很多"}):
            self.assertEqual(plain, chain.Plan.of(bad, KNOWN), bad)

    def test_the_same_tops_as_where_cards_are_spent(self):
        from src.kibo import capture_plan, list_cards
        self.assertEqual((capture_plan.MOST_EACH, list_cards.MOST), (chain.EACH_MOST, chain.TOTAL_MOST))


class Clock(unittest.TestCase):
    def test_next_time_it_is_that_late(self):
        for now, when in ((at(29, 22, 53), at(30, 4, 5)), (at(30, 1, 0), at(30, 4, 5)), (at(30, 4, 4, 59), at(30, 4, 5)), (at(30, 4, 5), at(31, 4, 5)), (at(30, 4, 5, 30), at(31, 4, 5))):
            with self.subTest(now=now):
                self.assertEqual(when, chain.next_at("04:05", now))

    def test_only_the_steady_clock_counts(self):
        """定下来以后，电脑的时钟怎么改都不管：只看过去了多少秒。"""
        alarm = chain.set_alarm("04:05", at(29, 22, 53), 1000.)
        self.assertEqual((1000. + 5 * 3600 + 12 * 60, at(30, 4, 5)), (alarm.due, alarm.at))
        self.assertAlmostEqual(-60., alarm.late(alarm.due - 60))
        self.assertAlmostEqual(200., alarm.late(alarm.due + 200))

    def test_beijing_time_whatever_the_computer_says(self):
        from datetime import timezone
        there = at(29, 22, 53).astimezone(timezone(timedelta(hours=-10)))
        self.assertEqual(at(30, 4, 5), chain.next_at("04:05", there))
        self.assertEqual(BEIJING, chain.next_at("04:05", there).tzinfo)

    def test_which_part_of_the_day(self):
        said = {hour: chain.part_of(at(30, hour, 0)) for hour in (0, 4, 5, 6, 10, 11, 12, 13, 14, 17, 18, 23)}
        self.assertEqual({0: "dawn", 4: "dawn", 5: "dawn", 6: "morning", 10: "morning", 11: "noon", 12: "noon", 13: "noon", 14: "afternoon", 17: "afternoon", 18: "evening", 23: "evening"}, said)
        self.assertEqual(["today", "tomorrow"], [chain.day_of(when, at(29, 22, 0)) for when in (at(29, 23, 0), at(30, 4, 5))])

    def test_does_it_cross_four(self):
        self.assertTrue(chain.crosses(at(29, 22, 0), at(30, 4, 5)))
        self.assertFalse(chain.crosses(at(30, 4, 5), at(30, 12, 0)))


class Ready(unittest.TestCase):
    def test_the_one_he_described(self):
        """主人打的比方：凌晨 4 点跑两张图，捡蛋，捡宝箱，群落循环几个小时，关机。"""
        plan = chain.PRESETS["night"]
        self.assertEqual(("04:05", [chain.RUN, chain.EGG, chain.CHEST, chain.HUNT], 3, True), (plan.at, [one.kind for one in plan.items], plan.items[-1].hours, plan.off))

    def test_every_one_is_fit_to_use(self):
        for name, plan in chain.PRESETS.items():
            with self.subTest(name):
                self.assertTrue(plan.items)
                self.assertEqual(plan, chain.Plan.of(plan.row(), KNOWN))
                self.assertEqual((chain.ON, False), (plan.special, plan.off_anyway), "没做完也关，只能他自己勾")


class Told(unittest.TestCase):
    ROWS = chain.Done(chain.RUN, "跑图", "done", "没有漏掉的点", 47, 2), chain.Done(chain.EGG, "捡蛋", "failed", "传送不成", 3), chain.Done(chain.HUNT, "反复打奇波", "skipped", "", 0, 1)

    def test_kept_over_a_restart(self):
        report = chain.Report("done", "2026-12-30 04:05", "2026-12-30 08:40", self.ROWS, "")
        self.assertEqual(report, chain.Report.of(report.row()))
        self.assertEqual(3, report.found)
        self.assertEqual(1, report.good)

    def test_what_it_tried_is_kept(self):
        report = chain.Report("done", "", "", self.ROWS, "", ("02:10 第 1 样，游戏掉线了，1 分后再试（第 1 次试）",))
        self.assertEqual(report, chain.Report.of(report.row()))
        old = {key: value for key, value in report.row().items() if key != "rescues"}
        self.assertEqual((), chain.Report.of(old).rescues, "老版本存的没有这一项，照读")
        self.assertIsNone(chain.Report.of({**report.row(), "rescues": [3]}))

    def test_every_lap_and_every_special_one(self):
        rows = (chain.Done(chain.RUN, "跑图", "done", "", 47, 2, 1, "2026-12-30 04:05", (("caught", "多半是加多利", "唤雷遗迹传送点东边 120 米", "a"), ("left", "", "新芽山谷", "b")), 2),
                chain.Done(chain.HUNT, "反复打奇波", "done", "", 60, 1, 2, "2026-12-30 05:00", (("gone", "", "新芽山谷", "c"),), 1))
        report = chain.Report("done", "", "", rows, "")
        self.assertEqual(report, chain.Report.of(report.row()))
        self.assertEqual((2, 3, 1), (report.laps, report.cards, report.caught))
        old = report.row()
        for key in ("lap", "at", "met", "cards"):
            del old["rows"][0][key]
        self.assertEqual((1, "", (), 0), tuple(getattr(chain.Report.of(old).rows[0], key) for key in ("lap", "at", "met", "cards")), "老版本存的没有这几样，照读")
        for bad in ({"lap": "2"}, {"at": "昨天"}, {"met": [["caught"]]}, {"met": 3}, {"cards": None}):
            self.assertIsNone(chain.Report.of({**report.row(), "rows": [{**report.row()["rows"][0], **bad}]}), bad)

    def test_a_broken_one_is_no_report(self):
        for bad in (None, 3, {}, {"how": "奇怪"}, {"how": "done", "rows": "x"}, {"how": "done", "began": 1, "ended": "", "rows": []}, {"how": "done", "began": "", "ended": "", "rows": [{"kind": 3}], "why": ""}):
            with self.subTest(bad=bad):
                self.assertIsNone(chain.Report.of(bad))


if __name__ == "__main__":
    unittest.main()
