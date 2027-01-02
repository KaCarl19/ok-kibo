"""挂机单子循环的时候那几个要紧的时刻：到了他定的时间、过了凌晨 4 点、歇着、收着尾断了。两位审查（2027-01-01）提的，一条一个。
假游戏、假钟用 test_chain_around 那一套。约定见 docs/spec/chain.md「一直循环到」「早上看的结果」。"""
import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import patch

from src.kibo import chain
from src.kibo.chain import CHEST, DONE, EGG, FAILED, HUNT, PART, RUN, SKIPPED, WAIT, Item, Report
from src.kibo.records import BEIJING
from src.ui import chain_kinds as kinds, chain_run
from tests.test_chain_around import HOUR, World, bj
from tests.test_chain_run import NOW, facts


class TimeUp(World):
    def owing(self):
        """打的时候调低过世界等级，还没调回去；专门回去一趟以后就还了。"""
        self.enterContext(patch.object(kinds, "owes", lambda item: item.kind == HUNT and not self.gave()))

    def gave(self):
        return sum(rest.give for _id, _map, rest, *_ in self.starts)

    def test_a_debt_from_a_previous_run_is_restored_even_when_the_farm_is_skipped(self):
        self.owing()
        self.list(Item(HUNT, hours=3), EGG)
        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)):
            self.until(NOW + timedelta(hours=1))
        self.assertEqual([(HUNT, True), (EGG, False)], [(one[0], one[2].give) for one in self.starts])
        self.assertEqual(SKIPPED, self.run.rows[0].how)
        self.assertIn("跳过", self.run.rows[0].why)

    def test_maintenance_skip_just_before_deadline_keeps_the_restore_job(self):
        self.owing()
        end = NOW + timedelta(hours=2)
        self.list(Item(HUNT, hours=3), until=end)
        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)):
            self.tick(30)
            self.assertIsNotNone(self.run.part.kept)
            self.run.time_up = self.clock + 1
            self.until(NOW + timedelta(minutes=10))
        self.assertEqual(1, self.gave())
        self.assertEqual(SKIPPED, self.run.report.rows[0].how)

    def test_pause_waits_for_withdrawal_without_a_rescue(self):
        self.list(EGG, off=True)
        with patch("src.kibo.pause_notice.blocked", side_effect=lambda *jobs: "lists" in jobs):
            self.until(NOW + timedelta(minutes=10))
            self.assertFalse(self.starts)
            self.assertFalse(self.run.rescues)
        self.until(NOW + timedelta(hours=1))
        self.assertEqual([EGG], [one[0] for one in self.starts])
        self.off.assert_called_once()

    def test_a_list_pause_does_not_lose_the_end_time_or_shutdown(self):
        end = NOW + timedelta(hours=1)
        self.list(EGG, RUN, until=end, off=True, off_anyway=True)
        with patch("src.kibo.pause_notice.blocked", side_effect=lambda *jobs: "lists" in jobs and self.wall() >= NOW + timedelta(minutes=2)):
            self.until(end + timedelta(minutes=10))
        self.assertEqual(1, len(self.starts))
        self.off.assert_called_once()

    def test_paused_daily_item_can_still_run_today(self):
        end = NOW + timedelta(hours=2)
        self.list(EGG, until=end)
        with patch("src.kibo.pause_notice.blocked", side_effect=lambda *jobs: "eggs" in jobs):
            self.until(NOW + timedelta(minutes=5))
            self.assertFalse(self.starts)
        self.until(end)
        self.assertEqual([EGG], [one[0] for one in self.starts])

    def test_active_loop_offers_a_button_after_update(self):
        self.list(Item(HUNT, hours=2), until=NOW + timedelta(hours=5))
        self.until(NOW + timedelta(minutes=3))
        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)):
            self.assertIn("chain_confirm_version", [p.do for p in self.run.look(self.f).presses])

    def test_restore_after_eight_hours_of_an_interrupted_farm(self):
        self.owing()
        self.list(Item(HUNT, hours=10), EGG, off=True, off_anyway=True)
        self.run.part.spent = 480
        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)):
            self.until(NOW + timedelta(hours=2), step=5.)
        self.assertEqual([(EGG, False), (HUNT, True)], [(one[0], one[2].give) for one in self.starts])
        self.assertEqual(1, self.gave())
        self.stop.assert_not_called()
        self.off.assert_called_once()

    def test_running_one_shot_list_can_still_confirm_for_a_later_farm(self):
        self.list(EGG, Item(HUNT, hours=1))
        self.until(NOW + timedelta(minutes=2))
        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)):
            self.assertIn("chain_confirm_version", [button.do for button in self.run.look(self.f).presses])

    def test_continue_after_a_title_stop_confirms_before_resuming(self):
        from types import SimpleNamespace
        from src.ui.panels.shell_chain import Chained
        self.list(Item(HUNT, hours=1), RUN, cards=True)
        self.run.state, self.run.key = "stuck", "title"
        shell = SimpleNamespace(_chain=self.run, window=object(), _after_chain=lambda: None)
        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)), \
                patch("src.ui.guard11_ui.permit", side_effect=(False, True)) as ask:
            for n, state in enumerate(("stuck", "retry"), 1):          # 问过一次就接着做，说不用的也不把单子卡在那里
                self.run.state = state
                Chained._do_chain_go_on(shell, None)
                self.assertEqual(n, ask.call_count)
                self.assertEqual({"catch", "farm"}, set(ask.call_args.args[1:]))
                self.assertEqual("gap", self.run.state)

    def test_a_skipped_farm_only_needs_restoration(self):
        self.owing()
        self.list(Item(HUNT, hours=3))
        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)):
            self.tick()
            self.assertIsNotNone(self.run.part.kept)
            self.assertNotIn("chain_confirm_version", [p.do for p in self.run.look(self.f).presses])

    def test_notice_wait_has_its_own_title_and_end_reason(self):
        self.list(EGG)
        with patch("src.kibo.pause_notice.blocked", side_effect=lambda *jobs: "lists" in jobs):
            self.tick()
            view = self.run.look(self.f)
            self.assertIn("暂停", view.title)
            self.assertIn("撤回", view.line)
            self.assertIn("半小时", view.line)
            self.assertNotIn("。。", view.line)
            self.run.limit = self.clock + 1
            self.tick()
            self.assertIn("暂停", self.run.why)
            self.assertNotIn("自救", self.run.why)

    def test_restore_after_the_version_changes(self):
        from src.ui import actions
        self.owing()
        end = NOW + timedelta(minutes=35)
        self.list(Item(HUNT, hours=3), until=end)
        self.until(NOW + timedelta(minutes=10))
        calls = []
        original = self._begin(HUNT)

        def check(*args, **kwargs):
            calls.append(actions._run.restore)
            return original(*args, **kwargs) if actions._run.restore else "guard11"

        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)), patch.dict(kinds.KINDS, {HUNT: replace(kinds.KINDS[HUNT], start=check)}):
            self.until(end + timedelta(minutes=20))
        self.assertEqual([True], calls)
        self.assertEqual(1, self.gave())

    def test_the_hunt_put_aside_is_written_down(self):
        """4:05 打到一半先放着去做新一天的，还没回来就到时候了：打了多久、抓到几只、用了几张卡都要写上。"""
        end = bj(30, 4, 40)
        self.specials = [(bj(30, 3), "甲", "新芽山谷，湖边", ["escaped", "caught"])]
        self.list(RUN, Item(HUNT, hours=3), until=end, cards=True, off=True)
        self.until(end + timedelta(minutes=10))
        report = self.run.report
        self.assertEqual((2, 1, 1), (len(self.thrown()), report.caught, report.found))
        self.assertEqual(len(self.thrown()), report.cards, "结果里写的和账本一样")
        self.assertEqual([RUN, HUNT, HUNT, RUN], [row.kind for row in report.rows])
        aside = report.rows[2]
        began = [one for one in self.log if one[1] == HUNT][-1][0]
        self.assertEqual((DONE, f"{began:%Y-%m-%d %H:%M}"), (aside.how, aside.at))
        self.assertAlmostEqual((bj(30, 4, 5) - began).total_seconds() / 60, aside.minutes, delta=3)
        self.assertEqual(1, self.off.call_count)

    def test_levels_still_owed_are_put_back_before_switching_off(self):
        """欠着的是放着的那一回，或者前面哪一遍的：都再去一趟，只调回去，然后才关机。"""
        for aside in (True, False):
            with self.subTest(aside=aside):
                self.setUp()
                self.owing()
                if aside:
                    end = bj(30, 4, 40)
                    self.list(RUN, Item(HUNT, hours=3), until=end, off=True)
                else:
                    end = NOW + timedelta(minutes=31)
                    self.list(Item(HUNT, hours=3), until=end, off=True, off_anyway=True)          # 最近一遍没打成：勾了「没做完也关」才关
                    self.until(NOW + timedelta(minutes=6))
                    self.ends = {HUNT: "help:hungry"}          # 打了几分钟坐骑饿了，第一遍早早走到头，后面都开不成
                    self.until(end - timedelta(minutes=1))
                    self.assertTrue(self.run.laps.before)
                self.until(end)
                self.ends = {}
                self.until(end + timedelta(minutes=15))
                self.assertEqual((1, 1), (self.gave(), self.off.call_count))
                rows = self.run.report.rows
                self.assertEqual(1, sum("调回原来的" in row.why for row in rows))
                self.assertEqual(len({(row.kind, row.at) for row in rows}), len(rows), "那一行没有写两遍")
                self.doCleanups()

    def test_it_gives_up_putting_them_back(self):
        """怎么都调不回去：去两趟就算了，写明白，不一直去。要他自己调，所以不关机（chain.md「做完关机」，两个勾都不管用）。"""
        self.enterContext(patch.object(kinds, "owes", lambda item: item.kind == HUNT))
        end = NOW + timedelta(minutes=31)
        self.list(Item(HUNT, hours=3), until=end, off=True, off_anyway=True)
        self.until(NOW + timedelta(minutes=6))
        self.ends = {HUNT: "help:hungry"}
        self.until(end + timedelta(hours=2))
        self.assertLessEqual(self.gave(), chain_run.GIVES)
        self.assertEqual((0, "over"), (self.off.call_count, self.run.state))
        self.assertIn("要你自己调一下，所以没有关机", self.run.stays_on())
        self.assertEqual(1, sum("要你自己调一下" in row.why for row in self.run.report.rows))

    def test_one_he_said_he_would_catch_is_worth_waiting_for(self):
        """选了「停下来等我」，眼前正有一只：到时候了也不叫停、不关机。他处理完了再收尾。"""
        end = NOW + timedelta(hours=3)
        self.list(Item(HUNT, hours=5), until=end, special=WAIT, off=True)
        self.until(NOW + timedelta(hours=1))
        self.extra = {"caught": True}
        self.until(end + timedelta(hours=2))
        self.assertEqual(("doing", 0), (self.run.state, self.off.call_count))
        self.stop.assert_not_called()
        self.assertEqual("special", self.run.snapshot()["halted"], "这时候软件没了也不自己重开")
        self.extra, self.doing["end"] = {}, self.clock + 600          # 他处理完了，流程接着打
        self.until(end + timedelta(hours=2, minutes=10))
        self.assertEqual(1, self.off.call_count)

    def test_his_pause_is_his(self):
        """他自己按着暂停：过了 4:05、到时候了都不替他解开。点了继续才往下走。"""
        for end, when in ((bj(31, 3), bj(30, 4, 5)), (bj(30, 3), bj(30, 3))):
            with self.subTest(when):
                self.setUp()
                self.list(RUN, Item(HUNT, hours=12), until=end)
                self.until(when - timedelta(minutes=5))
                self.phase, count = "pause", len(self.log)
                self.until(when + timedelta(minutes=20))
                self.stop.assert_not_called()
                self.assertEqual(("doing", count), (self.run.state, len(self.log)))
                self.phase = "run"
                self.until(when + timedelta(minutes=23))
                self.stop.assert_called()
                self.doCleanups()

    def test_held_for_someone_is_not_his_pause(self):
        """流程自己停下来等人的不算他按的暂停：没有人来，照样去做新一天的。"""
        self.list(RUN, Item(HUNT, hours=12), until=bj(31, 3))
        self.until(bj(30, 4, 4))
        self.phase, self.extra = "pause", {"held": "血太少了。"}
        self.until(bj(30, 4, 8))
        self.stop.assert_called()

    def test_closing_already_is_not_told_twice(self):
        """它自己正在传送走、调等级、换编队：再叫一次停就是马上放手，等级调不回去。只记下停好以后做什么。"""
        for end, when in ((bj(31, 3), bj(30, 4, 5)), (bj(30, 3), bj(30, 3)), (None, None)):
            with self.subTest(when):
                self.setUp()
                self.list(RUN, Item(HUNT, hours=12), *([EGG] if when is None else []), until=end)
                at = when or NOW + timedelta(hours=3)
                self.until(at - timedelta(minutes=1))
                self.extra = {"closing": True}
                if when is None:
                    self.tick()
                    self.run.skip()
                self.until(at + timedelta(minutes=5))
                self.stop.assert_not_called()
                self.assertEqual("doing", self.run.state, "等它自己停好")
                self.doing["stop"], self.extra = True, {}
                self.until(at + timedelta(minutes=8))
                if end == bj(30, 3):
                    self.assertEqual("over", self.run.state)
                else:
                    self.assertEqual(RUN if when else EGG, self.log[-1][1])
                self.doCleanups()

    def test_cut_off_while_winding_up(self):
        """收着尾软件没了，过了四十分钟才接回来：照样写结果、关机，不停在半路等人。"""
        end = NOW + timedelta(hours=3)
        for after in (60., 40 * 60.):
            with self.subTest(after):
                self.setUp()
                self.list(RUN, Item(HUNT, hours=9), until=end, off=True)
                self.until(end - timedelta(minutes=1))
                self.doing["end"] += 60                        # 它还没自己收工
                self.run.time_up = self.clock + 10
                self.extra = {"closing": True}
                self.tick()
                self.assertTrue(self.run.laps.over)
                self.extra = {}
                self.reopen(after)
                self.until(self.wall() + timedelta(minutes=10))
                self.assertEqual((1, "done"), (self.off.call_count, self.run.report.how))
                self.assertEqual(HUNT, self.run.report.rows[-1].kind)
                self.doCleanups()

    def test_wound_up_too_long(self):
        """半小时都没收好（回去调等级的那一趟一直开不起来）：照做到哪写结果，不停在半路。等级还欠着，不关机。"""
        self.enterContext(patch.object(kinds, "owes", lambda item: item.kind == HUNT))
        self.list(Item(HUNT, hours=9), until=NOW + timedelta(hours=1), off=True)
        self.until(NOW + timedelta(minutes=61))
        self.lacks = kinds.Trouble("open", "游戏没开着"),
        self.until(NOW + timedelta(hours=3))
        self.assertEqual((0, "over", "done"), (self.off.call_count, self.run.state, self.run.report.how))
        self.assertIn("要你自己调一下，所以没有关机", self.run.stays_on())

    def test_half_a_map_is_not_a_map(self):
        """图跑了一半就到时候了：标题说到时候了，那一样写做到一半，不算做成。"""
        self.list(RUN, EGG, until=NOW + timedelta(minutes=31), off=True)
        self.until(NOW + timedelta(minutes=33))
        self.assertEqual("count", self.run.state)
        now = self.run.look(self.f)
        self.assertIn("到了你定的时间", now.line)
        self.assertNotIn("都做完了", now.line)
        self.run.keep_on()
        now = self.run.look(self.f)
        self.assertEqual("到了你定的时间，停下了，1 样做成 0 样", now.title)
        self.assertEqual([PART], [row.how for row in self.run.report.rows])
        self.assertEqual(self.run.report, Report.of(json.loads(json.dumps(self.run.report.row()))))
        self.assertIn("到了你定的时间", chain_run.look_back(self.host.kept["chain_past"]).title)


class Four(World):
    def test_from_four_sharp(self):
        """定在 4:00 开始：做的已经是新的一批，过了 4:05 不再从头做一遍。3:58 开始的是昨天那批，要再做。"""
        for at, times in (("04:00", 1), ("04:04", 1), ("04:05", 1), ("03:58", 2)):
            with self.subTest(at):
                self.setUp()
                self.list(RUN, EGG, Item(HUNT, hours=3), until=bj(30, 12), at=at)
                self.until(bj(30, 12, 5))
                self.assertEqual((times, 1), (len(self.began(RUN)), len(self.began(EGG))))
                self.doCleanups()

    def test_a_new_day_is_a_new_lap(self):
        self.list(RUN, Item(HUNT, hours=12), until=bj(31, 9))
        self.until(bj(31, 9, 10))
        runs = [row.lap for row in self.run.report.rows if row.kind == RUN]
        self.assertEqual((3, 3), (len(runs), len(set(runs))), "没有两行都叫第 1 遍跑图")
        self.assertEqual(sorted(runs), runs)
        hunt = next(row for row in self.run.report.rows if row.kind == HUNT)
        self.assertEqual((1, "2026-12-29"), (hunt.lap, hunt.at[:10]), "昨晚开始、今天接着打完的，还是昨晚那一遍")

    def test_specials_are_gone_after_four(self):
        """昨天没抓到的，4 点已经换掉：不能还叫他去那里找。今天的照样写在哪。"""
        self.specials = [(bj(30, 1), "甲", "新芽山谷，湖边", []), (bj(30, 5), "乙", "弗利斯城邦，风车", [])]
        self.list(Item(HUNT, hours=3), until=bj(30, 9))
        self.until(bj(30, 9, 10))
        said = lambda now: "\n".join(f"{row.name} {row.note}" for row in now.rows)
        words = said(self.run.look(None))
        self.assertIn("还留在弗利斯城邦，风车", words)
        self.assertNotIn("还留在新芽山谷，湖边", words)
        self.assertRegex(words, "新芽山谷，湖边.*换掉")
        self.assertEqual(1, words.count("还留着 1 只"))
        past = self.host.kept["chain_past"]
        self.assertIn("还留在弗利斯城邦，风车", said(chain_run.look_back(past, bj(31, 3, 50))))
        words = said(chain_run.look_back(past, bj(31, 4, 10)))
        self.assertNotIn("还留", words, "过了一天再点开，也照那时候算")
        self.assertIn("弗利斯城邦，风车", words)

    def test_an_old_result_has_no_day(self):
        row = chain.done_of({"kind": RUN, "name": "跑图", "met": [["left", "", "湖边", "甲"]]})
        self.assertEqual((("left", "", "湖边", "甲"),), row.met)
        shown = chain_run.look_back(Report("done", "2026-12-30 04:05", "2026-12-30 20:00", (row,)).row(), bj(31, 9))
        self.assertIn("还留在湖边", "\n".join(one.name for one in shown.rows), "不知道是哪一天的，照旧写")
        for bad in ([["left", "", "湖边"]], [["left", "", "湖边", "甲", 3]]):
            with self.assertRaises(ValueError):
                chain.done_of({"kind": RUN, "name": "跑图", "met": bad})


class Between(World):
    def test_the_map_goes_on_where_it_broke(self):
        """跑图卡在半路：先打一回奇波，下一遍从停的那一段接，飞完的不重飞；换了一天的从头来。"""
        from src.ui import chain_kinds
        self.enterContext(patch.object(chain_kinds, "datetime", type("Clock", (datetime,), {"now": classmethod(lambda cls, tz=None: self.wall())})))
        self.list(RUN, Item(HUNT, hours=1), until=bj(30, 9))
        self.until(NOW + timedelta(minutes=25))
        self.ends = {RUN: "help:stuck"}
        self.tick()
        self.ends = {}
        self.until(bj(30, 9, 5))
        runs = [rest for id, _map, rest, *_ in self.starts if id == RUN]
        self.assertEqual(3, len(runs))
        self.assertEqual((1, ()), (runs[0].seg, runs[0].regions))
        self.assertGreater(runs[1].seg, 3)
        self.assertEqual("xysg", runs[1].regions[0])
        self.assertEqual((1, ()), (runs[2].seg, runs[2].regions), "新的一天从头跑")
        hunts = [rest.minutes for id, _map, rest, *_ in self.starts if id == HUNT]
        self.assertEqual(0, hunts[1], "打过的那几分钟不带到下一遍去")

    def test_he_is_at_his_own_computer(self):
        """歇完要开始的时候，他正用着自己的桌面：先让着他，放下了再开始，页面上写着。在后台跑的不用等。"""
        for desk, starts in ((True, 1), (False, 2)):
            with self.subTest(desk=desk), patch.object(chain_run, "touched_s", lambda: 1.):
                self.setUp()
                self.list(EGG, until=bj(31, 6))
                self.until(bj(30, 1))
                self.base = {"where": "desk"} if desk else {}
                self.until(bj(30, 4, 20))
                self.assertEqual(starts, len(self.log))
                if desk:
                    self.assertEqual("rest", self.run.state)
                    self.assertIn("你正在用电脑", self.run.look(self.f).line)
                    with patch.object(chain_run, "touched_s", lambda: 90.):
                        self.until(bj(30, 4, 21))
                    self.assertEqual(2, len(self.log))
                self.doCleanups()

    def test_closed_with_nothing_left(self):
        """软件没了、这回不接着做的：后面没有剩下的时候，话也要说完。"""
        left = {"at": "2026-12-29 22:53"}
        self.list(EGG, until=bj(31, 6))
        self.until(bj(30, 1))
        report = chain_run.cut_report(json.loads(json.dumps(self.run.snapshot())), left)
        self.assertIn("后面几天的没有做", report.why)
        self.assertNotIn("：。", report.why)
        self.run.cancel()
        host = self.host
        self.run = chain_run.Runner(clock=lambda: self.clock, now=self.wall)
        self.run.bring_back(None, {"at": "2026-12-29 22:53", "names": []}, host)
        self.assertNotIn("：。", self.run.report.why)

    def test_how_many_were_folded_up(self):
        """结果太长：收起来的按样数数，不把「还留在哪」那几行也算成一样；从一样的开头截。"""
        met = tuple(("left", "", f"第 {n} 处", str(n), "2026-12-30") for n in range(2))
        rows = tuple(chain.Done(HUNT, f"打{n}", lap=n + 1, at="2026-12-30 05:00", met=tuple((*one[:3], f"{n}-{one[3]}", one[4]) for one in met)) for n in range(24))
        shown = chain_run.look_back(Report("done", "2026-12-30 04:05", "2026-12-30 20:00", rows).row(), bj(30, 21)).rows
        self.assertLessEqual(len(shown), chain_run.ROWS_MOST + 1)
        kept = [row for row in shown if row.name.startswith("第 ")]
        self.assertIn(f"更早的 {24 - len(kept)} 样", shown[0].name)
        self.assertTrue(shown[1].name.startswith("第 "), "不从半截开始")


del World


if __name__ == "__main__":
    unittest.main()
