"""「每天刷新」那一页开始的一趟：跑完图接着捡宝箱、捡蛋，或者只去捡。先后、哪样做不了、什么时候全停。不碰游戏。"""
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo import account, chest_book, consent, egg_sightings, game_settings
from src.kibo.day_plan import Day
from src.kibo.run_summary import RunSummary
from src.tasks import KiboRouteTask as module, chest_hands
from src.tasks.KiboRouteTask import CHESTS, EGGS, FULL_MAP, KiboRouteTask

BOTH = "两图都跑"
ROOT = Path(__file__).resolve().parents[1]


def bare(**more):
    task = KiboRouteTask.__new__(KiboRouteTask)
    task.config = {"前进键": "w", "路线来源": FULL_MAP, "整图地图": BOTH}
    for name in ("log_info", "info_set", "sleep"):
        setattr(task, name, Mock())
    vars(task).update(dict(_child="助手", _run_summary=RunSummary(), _recorder=NS(folder="这一趟")) | more)
    return task


def said(task):
    return [call.args[0] for call in task.log_info.call_args_list]


class Picks(unittest.TestCase):
    def setUp(self):
        self.done, self.given = [], {"捡宝箱", "捡蛋"}
        self.enterContext(patch.object(consent, "given", side_effect=lambda kind, who="": who in self.given))
        self.enterContext(patch.object(egg_sightings, "todo", lambda region: ["巢"] if region in self.eggs else []))
        self.enterContext(patch.object(KiboRouteTask, "_leave_replay_for_backfill"))
        self.enterContext(patch.object(chest_book, "READY", True))
        self.enterContext(patch.object(chest_hands, "eyes", return_value="眼睛"))
        self.enterContext(patch.object(chest_hands, "trip", lambda task, regions, *a: self.go("宝箱", regions)))
        self.eggs, self.answers = ["xysg", "fls"], {}
        self.task = bare(_egg_trip=lambda regions, *a: self.go("蛋", regions), _count_eggs=lambda folder: self.done.append("记"))
        self.at, self.nav = NS(located=True, region="fls"), NS(floor_follow=True)

    def go(self, what, regions):
        self.done += [(region, what) for region in regions]
        answer = self.answers.get((regions[0], what), "")
        if isinstance(answer, Exception):
            raise answer
        return answer() if callable(answer) else answer

    def after(self, day, regions=("fls",)):
        self.task._day = day
        self.why = self.task._picks_after(list(regions), self.nav, lambda: self.at, "飞")
        return self.done


class AfterTests(Picks):
    ALL = Day(BOTH, ("run", "chest", "egg"), ("fls",), 1, ("xysg", "fls"), ("xysg", "fls"))
    ORDER = ["记", ("fls", "宝箱"), ("fls", "蛋"), ("xysg", "宝箱"), ("xysg", "蛋")]

    def test_one_map_at_a_time_starting_where_we_stand(self):
        """只跑了弗利斯，新芽剩下的宝箱和蛋照样去。"""
        self.assertEqual(self.ORDER, self.after(self.ALL))
        self.assertIn("整图全部跑完，接着去捡宝箱", said(self.task))
        self.assertTrue(self.task._run_summary.flown)

    def test_an_egg_map_with_nothing_known_is_passed_over(self):
        self.eggs = ["fls"]
        self.assertEqual(self.ORDER[:-1], self.after(self.ALL))
        self.assertFalse([line for line in said(self.task) if "蛋巢" in line])

    def test_the_switch_in_the_settings_does_not_matter(self):
        """「跑完顺便捡蛋」开着，这一份里没勾蛋：不捡。"""
        self.task.config[module.EGGS_AFTER] = True
        self.assertEqual([], self.after(Day(BOTH, ("run",), ("fls",))))

    def test_what_cannot_be_done_is_named_and_the_rest_goes_on(self):
        self.given = {"捡蛋"}
        self.assertEqual(["记", ("fls", "蛋"), ("xysg", "蛋")], self.after(self.ALL))
        self.assertTrue(any("宝箱" in line and "点头" in line for line in said(self.task)))
        self.done, self.given = [], {"捡宝箱"}
        self.assertEqual(["记", ("fls", "宝箱"), ("xysg", "宝箱")], self.after(self.ALL))
        self.assertTrue(any("捡蛋" in line and "点头" in line for line in said(self.task)))

    def test_on_my_own_desktop_too(self):
        """1.2.2 起，用自己的桌面也捡宝箱。"""
        self.task._child = None
        self.assertEqual(self.ORDER, self.after(self.ALL))

    def test_before_it_is_ready_the_word_is_never_said(self):
        with patch.object(chest_book, "READY", False):
            self.assertEqual(["记", ("fls", "蛋"), ("xysg", "蛋")], self.after(self.ALL))
        self.assertNotIn("宝箱", "".join(said(self.task)))

    def test_trouble_with_one_does_not_stop_the_next(self):
        self.answers = {("fls", "宝箱"): RuntimeError("连着传送失败")}
        self.assertEqual(self.ORDER, self.after(self.ALL))
        self.assertTrue(any("连着传送失败" in line for line in said(self.task)))

    def test_a_full_bag_only_stops_the_eggs(self):
        """蛋的背包满了：另一张图的蛋不去了，宝箱照样去；弹一句，总结里写停下的是捡蛋。"""
        self.answers = {("fls", "蛋"): module.BAG_SAYS}
        self.assertEqual(self.ORDER[:-1], self.after(self.ALL))
        self.assertTrue(any(module.BAG_SAYS in call.args[0] and call.kwargs.get("notify") for call in self.task.log_info.call_args_list))
        self.assertEqual("捡蛋", self.task._run_summary.picking)

    def test_a_job_on_trial_only_stops_itself(self):
        """外服先试的那一样做完了、或者连着几处没做成：换了图也不再去，别的照做。没做成的，最后那句要写。"""
        from src.kibo import server_trial
        for what, kind, tried, order in (("蛋", "egg", True, self.ORDER[:-1]), ("宝箱", "chest", True, self.ORDER[:3] + self.ORDER[4:]), ("宝箱", "chest", False, self.ORDER[:3] + self.ORDER[4:])):
            with self.subTest(what=what, tried=tried):
                self.done, self.task._trial_over = [], {}

                def answer(kind=kind, tried=tried):
                    self.task._trial_over[kind] = tried
                    return "" if tried else "连着 3 处都没做成"
                self.answers = {("fls", what): answer}
                self.assertEqual(order, self.after(self.ALL))
                self.assertEqual("" if tried else "连着 3 处都没做成", self.why)
                self.assertTrue(server_trial.over(self.task, kind))

    def test_told_to_stop_means_everything_stops(self):
        for why in ("已按发现特殊奇波后的设置停下", "发现付费相关画面", "你收回了「捡宝箱」的同意"):
            self.done, self.answers = [], {("fls", "宝箱"): why}
            self.assertEqual(self.ORDER[:2], self.after(self.ALL), why)
        self.done, self.task._run_summary.cancelled = [], "连续五次传送失败，结束补飞"
        self.assertEqual([], self.after(self.ALL))

    def test_the_user_stopping_goes_straight_out(self):
        from ok.task.exceptions import TaskDisabledException
        self.answers = {("fls", "宝箱"): TaskDisabledException("停")}
        with self.assertRaises(TaskDisabledException):
            self.after(self.ALL)
        self.assertEqual(self.ORDER[:2], self.done)

    def test_not_without_terrain_or_on_another_server(self):
        self.nav.floor_follow = False
        self.assertEqual([], self.after(self.ALL))
        self.assertIn(module.FOLLOW_SWITCH, said(self.task)[-1])
        self.nav.floor_follow, self.task._game_lang = True, "ja"
        self.assertEqual([], self.after(self.ALL))
        self.assertIn("日服", said(self.task)[-1])

    def test_without_the_page_it_is_what_it_was(self):
        """老用户：看「跑完顺便捡蛋」，只捡这一趟跑的图，几张一起交给捡蛋那边，每一句话都一样。"""
        self.assertEqual([], self.after(None))
        self.task.config[module.EGGS_AFTER] = True
        calls = []
        self.task._egg_trip = lambda regions, *a: calls.append(regions) or ""
        self.after(None, ("xysg", "fls"))
        self.assertEqual([["xysg", "fls"]], calls)
        self.assertEqual(["整图全部跑完，接着去捡蛋"], said(self.task))


class StartTests(Picks):
    """真的走一遍 _run_route 的开头：取走这一份、写进记录、设置核对哪几样、只去捡的怎么去。"""

    fits = False                                    # 核对完设置就停：后面要动游戏

    def start(self, day=None, source=CHESTS, **more):
        task = self.task
        task.config.update({"路线来源": source, "骑乘方式": "长按空格"})
        task.daily, self.rows = day, []
        for name, value in more.items():
            setattr(task, name, value)
        for name in ("_migrate_defaults", "_default_route_source", "_restore_game", "_start_child", "_stop_child", "_force_release", "_close_map_ui", "_take_over"):
            setattr(task, name, Mock())
        task._stall, task._took_over, task._holding, task._ai_on = Mock(fired=False), False, False, False
        task._meet_account = more.get("_meet_account", lambda order: order)
        task._close_map_ui.side_effect = InterruptedError
        fit, self.recorder = Mock(return_value=self.fits), Mock()
        self.recorder.return_value.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch("src.kibo.map_service.uses_child_session", return_value=more.get("_child", "助手") is not None), patch.object(KiboRouteTask, "_settings_fit", fit), \
                patch("src.kibo.run_recorder.RunRecorder", self.recorder), suppress(InterruptedError):
            task._run_route()
        return fit.call_args and fit.call_args.args[-1]

    def test_never_takes_off_before_it_is_ready(self):
        with patch.object(chest_book, "READY", False):
            self.assertIsNone(self.start(Day(BOTH, ("chest",), chest=("fls",))))
            self.task._restore_game.assert_not_called()
            self.assertTrue(said(self.task), "说明白，不能一声不响")
            self.assertNotIn("宝箱", "".join(said(self.task)))
            self.assertIsNotNone(self.start(chest_only=(102010,)), "点了名的实机试验才放行")
        with patch.object(chest_hands, "eyes", return_value=None):
            self.assertIsNone(self.start(chest_only=(102010,)), "没有眼睛绝不起飞")
            self.task._restore_game.assert_not_called()

    def test_needs_a_yes_on_both_desktops(self):
        self.given = {"捡蛋"}
        for child in ("助手", None):
            self.assertIsNone(self.start(_child=child))
            self.assertIn("让软件自己去捡宝箱，第一次要你点头：在新界面左边的「每天刷新」点「去捡宝箱」", said(self.task)[-1])

    def test_which_game_settings_are_looked_at(self):
        run, eggs, chest = game_settings.RUN, game_settings.EGGS, game_settings.CHEST
        for day, source, doing in ((None, CHESTS, (chest,)), (Day(BOTH, ("chest", "egg"), chest=("fls",), egg=("fls",)), CHESTS, (chest, eggs)),
                                   (Day(BOTH, ("egg",), egg=("fls",)), EGGS, (eggs,)), (None, EGGS, (eggs,)), (None, FULL_MAP, (run,)),
                                   (Day(BOTH, ("run", "chest", "egg"), ("fls",), 1, ("fls",), ("fls",)), FULL_MAP, (run, chest, eggs))):
            self.assertEqual(set(doing), set(self.start(day, source)), (day, source))

    def test_the_plan_is_used_once(self):
        day = Day(BOTH, ("run", "chest"), ("fls", "xysg"), 8, ("fls",))
        self.start(day, FULL_MAP, chest_cards="凭证")
        self.assertEqual((None, "", day, "凭证"), (self.task.daily, self.task.chest_cards, self.task._day, self.task._chest_cards))
        self.assertEqual((["fls", "xysg"], 8), (self.task._full_regions("xysg"), self.task._first_seg()))
        self.start(None, FULL_MAP)
        self.assertEqual((None, ""), (self.task._day, self.task._chest_cards))
        self.task.config["从第几段开始"] = 3
        self.assertEqual((["xysg", "fls"], 3), (self.task._full_regions("xysg"), self.task._first_seg()))

    def test_going_on_keeps_the_order_it_was_given(self):
        """接着跑：段号是照停下的那张图给的，人站到另一张图去了也不能把先后换过来。只管这一趟。"""
        self.start(None, FULL_MAP, map_order=("fls", "xysg"))
        self.assertEqual(((), ["fls", "xysg"]), (self.task.map_order, self.task._full_regions("xysg")))
        self.task.config["整图地图"] = "新芽山谷"
        self.assertEqual(["xysg"], self.task._full_regions("fls"), "只跑一张的不看它")
        self.task.config["整图地图"] = BOTH
        self.start(None, FULL_MAP)
        self.assertEqual(["xysg", "fls"], self.task._full_regions("xysg"))

    def test_another_account_does_not_get_this_plan(self):
        """打开游戏才认出换了号：那一份是照原来那个号的账算的，从第 8 段起会漏掉前面 7 段。停下来请他再点一次。"""
        day, book = Day(BOTH, ("run", "chest"), ("fls",), 8, ("fls",)), NS(now="甲", tag="甲")
        with patch.object(account, "at", return_value=book), patch("src.kibo.map_service.MapService"), patch.object(module, "live"), \
                patch.multiple(KiboRouteTask, _rates_begin=Mock(), _swept_start=Mock(), _swept_end=Mock(), _recheck_marks=Mock(), _count_eggs=Mock()):
            self.fits, self.task._diagnostic = True, Mock()
            for first, then, plan, stops in (("甲", "乙", day, True), ("甲", "甲", day, False), ("", "乙", day, False), ("甲", "乙", None, False)):      # 头一回认出号，眼前这些账就是它的
                book.now = first
                self.task.log_info.reset_mock()
                self.start(plan, FULL_MAP, _meet_account=lambda order: setattr(book, "now", then))
                self.assertEqual(stops, any("另一个游戏号" in line for line in said(self.task)), (first, then))
                self.assertEqual(not stops, self.task._take_over.called)

    def test_a_start_that_never_ran_leaves_nothing(self):
        self.task.daily, self.task.chest_cards = Day(BOTH, ("chest",), chest=("fls",)), "凭证"
        self.task.run()                             # 风险没勾
        self.assertEqual((None, ""), (self.task.daily, self.task.chest_cards))

    def test_only_picking(self):
        day = Day(BOTH, ("chest", "egg"), chest=("xysg", "fls"), egg=("xysg", "fls"))
        self.assertEqual([("chest", ("fls",)), ("egg", ("fls",)), ("chest", ("xysg",)), ("egg", ("xysg",))], self.task._day_trips(day, "fls"))
        self.assertEqual("", self.task._pick_trips(self.task._day_trips(day, "fls"), self.nav, lambda: self.at, "飞"))
        self.assertEqual(AfterTests.ORDER[1:], self.done)
        self.answers = {("fls", "宝箱"): RuntimeError("岔子")}
        self.assertEqual("岔子", self.task._pick_trips(self.task._day_trips(day, "fls"), self.nav, lambda: self.at, "飞"), "最后那句要写没捡完")

    def test_what_the_page_asked_for_is_in_the_log(self):
        """软件重开以后，靠跑图记录里这一行认出是从哪一页开始的，还勾着什么。"""
        for day, written in ((AfterTests.ALL, [[BOTH, "run", "chest", "egg"]]), (None, [])):
            with patch("src.kibo.map_service.MapService"), patch.object(module, "live"), \
                    patch.multiple(KiboRouteTask, _rates_begin=Mock(), _swept_start=Mock(), _swept_end=Mock(), _recheck_marks=Mock(), _count_eggs=Mock()):
                self.fits, self.task._diagnostic = True, Mock()
                self.start(day, FULL_MAP)
            self.assertEqual(written, [call.kwargs["daily"] for call in self.recorder.return_value.flight.call_args_list if "daily" in call.kwargs])


class NamesTests(unittest.TestCase):
    def test_the_choice_is_out_of_sight_until_it_is_ready(self):
        for ready in (False, True):
            with patch.object(chest_book, "READY", ready), patch.object(chest_book, "can_catch", return_value=True):
                task = KiboRouteTask(Mock(), Mock())
            text = repr((task.default_config, task.config_description, task.config_type, task.description))
            self.assertEqual(ready, "宝箱" in text)
            self.assertEqual(ready, CHESTS in task.config_type["路线来源"]["options"])
            self.assertEqual("不管它" if ready else None, task.default_config.get(module.ON_MIMIC))
        with patch.object(chest_book, "READY", True):
            task = KiboRouteTask(Mock(), Mock())
        self.assertNotIn(module.ON_MIMIC, {**task.default_config, **task.config_description, **task.config_type}, "「特殊的就抓」还没在游戏里试过，设置里也不给选")
        self.assertIn(CHESTS, task.config_type["路线来源"]["options"])

    def test_the_names_are_the_ones_agreed(self):
        self.assertEqual(("去捡宝箱", "碰到宝箱怪", {"leave": "不管它", "catch": "特殊的就抓"}), (module.CHESTS, module.ON_MIMIC, module.MIMICS))
        self.assertEqual([("first_r2", "捡宝箱"), ("first_r2", "抓宝箱怪")], [module.CHESTING, module.CATCHING])
        self.assertIn(CHESTS, module.FLOWN)

    def test_only_our_own_scripts_can_name_the_places(self):
        """设了它，没开通也肯开始：界面和 AI 通道里不许出现这个名字。"""
        for folder in ("src/ui", "src/kibo/channel"):
            for path in (ROOT / folder).rglob("*.py"):
                self.assertNotIn("chest_only", path.read_text(encoding="utf-8"), path)


if __name__ == "__main__":
    unittest.main()
