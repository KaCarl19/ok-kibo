"""作业层：只跟眼睛和手打交道，怎么结束都松开键、都有一句给用户看的话。画面和手全是假的。"""
from contextlib import ExitStack
from datetime import datetime
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.channel import scenes as s
from src.kibo.channel import tier, work
from src.kibo.channel.pages import Look, Word, recognise
from tests.test_navigate import Game


def world():
    return Look(tuple(Word(text, .9, .5 + i * .04) for i, text in enumerate(s.HUD[:4])), minimap=True, mounted=False)


def setUpModule():
    """世界等级读到了会存一份，别存到用户的文件夹里。"""
    folder = unittest.enterModuleContext(TemporaryDirectory())
    unittest.enterModuleContext(patch.object(work, "TIER_FILE", Path(folder) / "tier_read" / "now.json"))


class FakeHands:
    """说什么画面就是什么画面，记下发过什么。"""

    def __init__(self, *looks, picture=None):
        self.looks, self.sent, self.said, self.clock, self.holds = list(looks), [], [], 0., []
        self.frame = np.zeros((8, 8, 3), np.uint8) if picture is None else picture

    def look(self):
        return self.looks.pop(0) if len(self.looks) > 1 else self.looks[0] if self.looks else None

    def picture(self):
        return self.frame

    def read(self, part):
        return ""

    def boxes(self, part):
        return []

    def key(self, name, hold=.05):
        self.sent.append(("key", name))
        self.holds.append((name, hold))

    def aside(self):
        self.sent.append("aside")

    def spot(self, x, y, what="", still=None):
        self.sent.append(("spot", x, y))

    def pull(self, start, end, what=""):
        self.sent.append(("pull", start, end))

    def open(self):
        self.sent.append("open")

    def release(self):
        self.sent.append("release")

    def now(self):
        return self.clock

    def sleep(self, seconds):
        self.clock += seconds

    def say(self, text):
        self.said.append(text)

    ends = ""

    def tail(self, text):
        self.ends = text


class BeginTests(unittest.TestCase):
    def kind(self, run, **more):
        return patch.dict(work.KINDS, {"x": work.Kind("试一试", run, 1, **more)})

    def test_makes_sure_whose_game_this_is_before_touching_it(self):
        """刚换完游戏号就点「看仓库」：先认准是哪个号，不然会记到上一个号名下。还没进游戏的不问，进去那条路最后会认。"""
        done = Mock(return_value=work.Report(True, "好了"))
        for look, asked in ((world(), 1), (Look((Word("开始旅程", .5, .9),)), 0)):
            with self.kind(done), patch.object(work, "outside", return_value=not asked), patch.object(work.account, "kept", return_value="有人盯着"), \
                    patch.object(work.account, "meet") as meet:
                self.assertTrue(work.begin("x", FakeHands(look), {}).ok)
            self.assertEqual(asked, meet.call_count)
        done.reset_mock()
        hands = FakeHands(world())
        with self.kind(done), patch.object(work.account, "kept", return_value="有人盯着"), \
                patch.object(work.account, "meet", side_effect=work.account.Stuck("换了一个游戏号，记录还没分开。")):
            got = work.begin("x", hands, {})
        self.assertEqual((False, "换了一个游戏号，记录还没分开。"), (got.ok, got.text))
        done.assert_not_called()
        self.assertEqual("release", hands.sent[-1])

    def test_every_ending_lets_go_of_the_keys(self):
        for run, ok, text in ((lambda hands: work.Report(True, "好了"), True, "好了"),
                              (Mock(side_effect=work.Halted("你点了停止")), False, "你点了停止"),
                              (Mock(side_effect=KeyError("内部细节")), False, "软件出了错")):
            hands = FakeHands()
            with self.subTest(text), self.kind(run), patch.object(work.logger, "exception"):
                got = work.begin("x", hands, {})
                self.assertEqual(ok, got.ok)
                self.assertIn(text, got.text)
                self.assertNotIn("内部细节", got.text)
                self.assertEqual("release", hands.sent[-1])

    def test_stopping_the_task_is_not_swallowed(self):
        """任务被停掉时框架抛自己的异常，作业不能当成出错接着往下走。"""
        class Disabled(Exception):
            pass
        hands = FakeHands()
        with self.kind(Mock(side_effect=Disabled)), self.assertRaises(Disabled):
            work.begin("x", hands, {})
        self.assertEqual(["release"], hands.sent)

    def test_unknown_work_and_options_are_refused_before_anything_moves(self):
        with self.assertRaises(ValueError):
            work.begin("没有这个", FakeHands(), {})
        with self.kind(lambda hands: None, options=("level",)), self.assertRaisesRegex(ValueError, "速度"):
            work.check("x", {"level": 3, "速度": 1})

    def test_every_kind_reads_like_a_sentence(self):
        for name, kind in work.KINDS.items():
            self.assertRegex(name, r"^[a-z_]+$")
            self.assertRegex(kind.title, r"^[\u4e00-\u9fff]+$")
            self.assertGreater(kind.minutes, 0)


class DriveTests(unittest.TestCase):
    def test_steps_become_keys_and_taps_until_done(self):
        steps = [tier.Rest(2.), tier.Press("m"), tier.Tap(.1, .2, "按钮"), tier.Done(True, 5)]
        job, hands = SimpleNamespace(step=Mock(side_effect=steps)), FakeHands(None, world())
        self.assertEqual(tier.Done(True, 5), work.drive(hands, job))
        self.assertEqual([("key", "m"), ("spot", .1, .2)], hands.sent)
        self.assertEqual(2. + 2 * work.STEP, hands.clock)
        first, second = job.step.call_args_list[:2]
        self.assertEqual((None, None), first.args[:2])                   # 没有新画面时，画面也不给
        self.assertIs(hands.frame, second.args[1])

    def test_every_step_of_the_level_jobs_is_said_so_a_picture_is_kept(self):
        """说一句就存一张图（_Hands.say）。2026-12-22 换等级失败了，一张图都没有，没法知道当时看到了什么。"""
        from tests.test_tier import Game
        for run, steps in ((lambda hands: work.difficulty_set(hands, 4), ["按 M 打开大地图", "点等级按钮", "点第 4 档", "点「启用该难度」", "关掉大地图"]),
                           (work.difficulty_read, ["按 M 打开大地图", "点等级按钮", "点第 3 档", "关掉等级面板", "关掉大地图"])):
            game, hands = Game(), FakeHands()

            def glance():
                seen, hands.frame = game.look()
                return seen
            hands.look, hands.now = glance, lambda: game.at
            hands.sleep = lambda seconds: setattr(game, "at", game.at + seconds)
            hands.key = lambda name, hold=.05: game.act(tier.Press(name, hold))
            hands.spot = lambda x, y, what="": game.act(tier.Tap(x, y, what))
            with patch.object(work, "settle", lambda *args, **more: None):
                got = run(hands)
            self.assertTrue(got.ok, got.text)
            self.assertIn("新芽山谷", got.text)                              # 两张图各调各的，要说清是哪张
            self.assertEqual(steps, hands.said[1:])
            self.assertTrue(hands.said[0].startswith("正在"))               # 头一眼就停下的，也留得下一张

    def test_it_starts_from_the_world_so_the_map_is_the_one_he_stands_on(self):
        """停在另一张图的大地图上、别人开着的面板上：先关掉，从大世界重新打开，不然改的是那一张的等级。"""
        went = []
        with patch.object(work, "go", side_effect=lambda hands, need: went.append(need)), \
                patch.object(work, "drive", side_effect=lambda *args, **more: went.append("做") or tier.Done(True, 4 if len(went) < 3 else (4, None))):
            work.difficulty_set(FakeHands(), 4)
            work.difficulty_read(FakeHands())
        self.assertEqual(["做", "做"], went[1::2])
        for need in went[::2]:
            self.assertLessEqual({*s.WORLD, "battle", "boss_battle"}, set(need))       # 正在打的不用先跑开

    def test_the_name_of_the_map_may_be_covered(self):
        """图名被首领的头像压住的，问定位人在不在这张图上，和打群落一样。刚关掉大地图认不出，等一会儿；人在别的图上、定位没开着的，不当成是。"""
        from src.kibo.map_service import MapService
        nowhere, here, there = (SimpleNamespace(fix=fix, region=region) for fix, region in ((False, None), (True, "xysg"), (True, "fls")))
        for seen, stands in (([here], True), ([nowhere, nowhere, here], True), ([there], False), ([nowhere] * 9, False), (None, False)):
            for ask in (lambda: work.difficulty_set(FakeHands(), 4, "新芽山谷"), lambda: work.difficulty_read(FakeHands(), "xysg")):
                service = seen and SimpleNamespace(state=Mock(side_effect=seen))
                with patch.object(MapService, "running", return_value=service), patch.object(work, "go"), patch.object(work, "drive", return_value=tier.Done(False)) as drive:
                    ask()
                self.assertIs(stands, drive.call_args.args[1].standing, seen)

    def level(self, *chased, flees=()):
        """换一次等级。chased：每一回是不是因为战斗没换成；flees：每一次飞开成没成。返回 (回话, 试了几回)。"""
        tried, flees = [], list(flees)

        def drive(hands, job, say=False):
            job.chased = chased[len(tried)]
            tried.append(job)
            return tier.Done(False, None, "", tier.CHASED) if job.chased else tier.Done(True, 4)
        with patch.object(work, "drive", drive), patch.object(work, "fly_off", lambda hands, again: flees.pop(0)):
            got = work.difficulty_set(FakeHands(world()), 4)
        self.assertEqual([], flees)
        return got, len(tried)

    def test_chased_by_something_it_flies_off_and_tries_again(self):
        got, tried = self.level(True, False, flees=[True])
        self.assertEqual((True, 2), (got.ok, tried))
        self.assertIn("「莹之星洄」", got.text)
        got, tried = self.level(True, True, False, flees=[True, True])
        self.assertEqual((True, 3), (got.ok, tried))

    def test_still_chased_after_two_flights_is_told_to_the_user(self):
        got, tried = self.level(True, True, True, flees=[True, True])
        self.assertEqual((False, 3), (got.ok, tried))
        self.assertIn("先脱战再换", got.text)

    def test_cannot_fly_off_is_told_right_away(self):
        got, tried = self.level(True, flees=[False])
        self.assertEqual((False, 1, tier.CHASED), (got.ok, tried, got.text))

    def test_difficulty_says_it_in_words(self):
        with patch.object(work, "drive", return_value=tier.Done(True, (5, (3, 4, 5)))):
            got = work.difficulty_read(FakeHands(world()))
        self.assertEqual("现在是「灵之星流」，能选：跃之星涌、莹之星洄、灵之星流。", got.text)
        with patch.object(work, "drive", return_value=tier.Done(False, None, "locked", "「幽之星洋」还没解锁。")):
            got = work.difficulty_set(FakeHands(world()), 6)
        self.assertEqual((False, "「幽之星洋」还没解锁。", "locked"), (got.ok, got.text, got.value["note"]))


    def test_the_level_of_each_map_is_kept_for_the_ai(self):
        work.TIER_FILE.unlink(missing_ok=True)
        self.assertEqual({}, work.saved_tiers())

        def drive(shown, done):
            def play(hands, job, say=False):
                job.shown = shown
                return done
            return patch.object(work, "drive", play)
        with drive("新芽山谷", tier.Done(True, (5, (3, 4, 5)))):
            self.assertTrue(work.difficulty_read(FakeHands(world())).text.startswith("新芽山谷现在是「灵之星流」"))
        with drive("弗利斯城邦", tier.Done(True, (2, None))):
            work.difficulty_read(FakeHands(world()))
        with drive("新芽山谷", tier.Done(True, 4)):                            # 换档的时候不看能选哪几档，上次看到的留着
            self.assertTrue(work.difficulty_set(FakeHands(world()), 4).text.startswith("新芽山谷的世界等级换成「莹之星洄」了。"))
        with drive("", tier.Done(True, 7)):                                    # 没看到图名：不知道是哪张图的，不记
            work.difficulty_set(FakeHands(world()), 7)
        with drive("新芽山谷", tier.Done(False, None, "locked", "「幽之星洋」还没解锁。")):
            work.difficulty_set(FakeHands(world()), 6)
        saved = work.saved_tiers()
        self.assertEqual({"新芽山谷": (4, [3, 4, 5]), "弗利斯城邦": (2, [])}, {name: (row["level"], row["can"]) for name, row in saved.items()})
        work.note_tier("新芽山谷", 6)                                          # 后来新解锁的一档，换上去了就是能选的
        work.note_tier("弗利斯城邦", 3)                                        # 从没看清过能选哪几档的，不拿一档充数
        saved = work.saved_tiers()
        self.assertEqual({"新芽山谷": (6, [3, 4, 5, 6]), "弗利斯城邦": (3, [])}, {name: (row["level"], row["can"]) for name, row in saved.items()})
        work.TIER_FILE.write_text('{"新芽山谷": {"level": "五"}}', encoding="utf-8")
        self.assertEqual({}, work.saved_tiers())
        with patch.object(work, "keep", side_effect=OSError), patch.object(work.logger, "warning"), drive("新芽山谷", tier.Done(True, 4)):
            self.assertTrue(work.difficulty_set(FakeHands(world()), 4).ok)     # 没存下来，不耽误换


class GoTests(unittest.TestCase):
    def test_already_there_sends_nothing(self):
        hands = FakeHands(world())
        self.assertIn(work.go(hands, "world"), s.WORLD)
        self.assertEqual([], [one for one in hands.sent if one != "release"])

    def test_no_way_there_stops_with_a_sentence(self):
        paying = Look((Word("支付", .5, .5), Word("请输入密码", .5, .6)))
        with self.assertRaises(work.Halted) as caught:
            work.go(FakeHands(paying), "world")
        self.assertTrue(str(caught.exception).endswith("。"))


class OpenTests(unittest.TestCase):
    """交代作业时游戏不一定开着。没开、停在标题页、正在开的，都交给 hands.open()，和跑图开头是同一条路；已经在游戏里的自己走回去。"""

    def hands(self, start, moves=None, **more):
        game = Game(start, moves)

        def enter():
            game.act("open")
            game.sleep(1.)                                                 # 进去了才返回
        return game, SimpleNamespace(look=game.look, key=lambda name, hold=.05: game.act(name), spot=lambda x, y, what="": game.act(what),
                                     now=lambda: game.at, sleep=game.sleep, release=lambda: None, say=lambda text: None,
                                     **{"open": enter, **more})

    def test_pages_in_the_game_are_closed_one_by_one(self):
        """停在背包、地图、主菜单、家园，都能自己回大世界，不用重开游戏。"""
        for start, keys in (("bag", ["esc"]), ("map", ["esc"]), ("menu", ["esc"]), ("world_map", ["esc", "esc"]), ("home", ["h", "确认"])):
            game, hands = self.hands(start)
            with self.subTest(start=start):
                got = work.begin("world", hands, {})
                self.assertTrue(got.ok, got.text)
                self.assertEqual(keys, game.keys)

    def test_every_screen_before_the_game_goes_the_same_way_as_a_run(self):
        """登录、更新也是进游戏之前的画面，常常一闪而过。等不等、停下来怎么说，都由那条路定。"""
        for start in ("offline", "title", "login", "update"):
            game, hands = self.hands(start, {(start, "open"): "world_ride"})
            with self.subTest(start=start):
                self.assertTrue(work.begin("world", hands, {}).ok)
                self.assertEqual(["open"], game.keys)                      # 「开始旅程」只由 open() 点

    def test_black_picture_while_starting_is_handed_over_too(self):
        """黑着的、像剧情的不按 Esc，直接交给那条路去等。没见过的整页先按一下试试。"""
        for start, keys in (("blank", ["open"]), ("unknown", ["esc", "open"])):
            game, hands = self.hands(start, {(start, "esc"): None, (start, "open"): "world_walk"})
            with self.subTest(start=start):
                self.assertTrue(work.begin("world", hands, {}).ok)
                self.assertEqual(keys, game.keys)

    def test_on_the_users_own_desktop_the_real_reason_is_said(self):
        """软件没法替他开游戏，可是游戏明明开着：要说的是剧情没看完，不是「软件不替你开」。"""
        story = Look((Word("某某", .5, .78), Word("你终于来了。", .5, .85)))
        for own, keys in ((True, []), (False, ["open"])):
            game, hands = self.hands(story, {(story, "open"): "world_walk"})
            hands.own = own
            with self.subTest(own=own):
                report = work.begin("world", hands, {})
                self.assertEqual((not own, keys), (report.ok, game.keys))
                self.assertTrue(not own or "请看完这段剧情" in report.text)

    def test_any_work_goes_on_from_there(self):
        game, hands = self.hands("offline", {("offline", "open"): "world_walk", ("world_walk", "p"): "kibo_house"})
        self.assertEqual("kibo_house", work.go(hands, "kibo_house"))
        self.assertEqual(["open", "p"], game.keys)

    def test_world_level_work_also_has_the_game_opened_first(self):
        """看等级、换等级不走路，照自己的步骤做。开好以后看到的那一眼才交给它；本来就在游戏里的，一眼都不多看。"""
        for start, sent in (("offline", ["open"]), ("title", ["open"]), ("map", [])):
            game, hands = self.hands(start, {(start, "open"): "world_walk"}, frame="画面")
            job = SimpleNamespace(step=Mock(return_value=tier.Done(True, 5)))
            with self.subTest(start=start):
                self.assertTrue(work.drive(hands, job).ok)
                self.assertEqual(sent, game.keys)
                self.assertEqual("world_walk" if sent else start, recognise(job.step.call_args.args[0]).scene)

    def test_reason_for_not_getting_in_reaches_the_user(self):
        def closed():
            raise work.Halted("需要手动登录。请到后台桌面里弄好，再试一次。")
        for start in ("offline", "title", "login", "update"):
            game, hands = self.hands(start, open=closed)
            got = work.begin("world", hands, {})
            self.assertEqual((False, "需要手动登录。请到后台桌面里弄好，再试一次。", []), (got.ok, got.text, game.keys))

    def test_payment_is_left_alone(self):
        game, hands = self.hands("pay_now")
        got = work.begin("world", hands, {})
        self.assertFalse(got.ok)
        self.assertIn("付款", got.text)
        self.assertEqual([], game.keys)

    def test_steps_nobody_can_do_yet_say_so(self):
        game, hands = self.hands("boss_battle")
        got = work.begin("world", hands, {})
        self.assertFalse(got.ok)
        self.assertIn("跑开脱战", got.text)
        self.assertEqual([], game.keys)


class DailyTests(unittest.TestCase):
    """凌晨 4 点的月卡、奖励画面：用户开了「自动关掉每日月卡和奖励画面」，打群落、作业也替他关；没开的照旧停下来请他关。"""
    CLOSE, STOPPED = ["空白处关闭"], "游戏停在「获得奖励的画面」，「自动关掉每日月卡和奖励画面」没有打开。请自己关掉奖励画面，回到大世界后再点继续。"

    def go(self, start, monthly, later=()):
        """走回大世界。返回 (到了没有, 停下的话, 点过哪几下, 按过哪几个键)。monthly 是 None 的，这双手没说过开没开。"""
        game, clicks, keys = Game(start), [], []
        for scene, after in later:
            game.goto(scene, after)

        def spot(x, y, what=""):
            clicks.append(what)
            game.act(what)
        hands = Mock(look=game.look, key=lambda name, hold=.05: keys.append(name), spot=spot, now=lambda: game.at, sleep=game.sleep, own=True)
        if monthly is not None:
            hands.monthly = monthly
        try:
            return work.go(hands, "world") in s.WORLD, "", clicks, keys
        except work.Halted as halt:
            return False, str(halt), clicks, keys

    def test_the_reward_page_is_closed_once_when_the_switch_is_on(self):
        self.assertEqual((True, "", self.CLOSE, []), self.go("reward", True))

    def test_the_switch_off_leaves_it_to_the_user(self):
        """没开的、说不清开没开的（Mock 什么都答应），一下都不点。"""
        for monthly in (False, None, 1, "开"):
            with self.subTest(monthly=monthly):
                self.assertEqual((False, self.STOPPED, [], []), self.go("reward", monthly))

    def test_the_claim_page_counts_down_and_only_the_reward_is_clicked(self):
        self.assertEqual((True, "", self.CLOSE, []), self.go("monthly_card", True, [("reward", 6)]))
        self.assertEqual((False, self.STOPPED, [], []), self.go("monthly_card", False, [("reward", 6)]))

    def test_anything_about_money_on_the_page_is_never_clicked(self):
        for more in ("前往", "购买", "￥30"):
            page = Look((Word("获得", .5, .3), Word("点击下方空白处关闭", .5, .89), Word(more, .5, .6)))
            with self.subTest(more=more):
                ok, why, clicks, _ = self.go(page, True)
                self.assertEqual((False, []), (ok, clicks))
                self.assertTrue(why)

    def test_the_switch_is_the_one_in_the_run_settings(self):
        """作业和打群落的手，看的都是跑图设置里那一个。每次现看：跑到一半打开的，马上算数。"""
        from src.kibo.game_launcher import MONTHLY
        from src.tasks.AIControlTask import _Hands
        from src.tasks.hunt_hands import RouteHands
        for kind in (_Hands, RouteHands):
            hands, route = kind.__new__(kind), SimpleNamespace(config={})
            hands.task = SimpleNamespace(executor=SimpleNamespace(get_task_by_class_name={"KiboRouteTask": route}.get))
            with self.subTest(kind=kind.__name__):
                for value, on in ((None, False), (False, False), ("开", False), (True, True)):
                    route.config = {MONTHLY: value}
                    self.assertIs(on, hands.monthly)
                route.config = None
                self.assertIs(False, hands.monthly)
                hands.task.executor.get_task_by_class_name = lambda name: None
                self.assertIs(False, hands.monthly)


class FlyOffTests(unittest.TestCase):
    """旁边有奇波在追：骑上坐骑升高一点，往前飞一百米左右，停几秒。"""

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.here, self.bosses = SimpleNamespace(fix=True, region="xysg", x=1000., y=1000., m_per_px=.5), [(3000., 1000.)]
        self.service = SimpleNamespace(state=lambda: self.here)
        stack.enter_context(patch("src.kibo.map_service.MapService.running", side_effect=lambda: self.service))
        stack.enter_context(patch("src.kibo.susu.load", return_value="点位"))
        stack.enter_context(patch("src.kibo.sweep_store.region_index", side_effect=lambda data, region: SimpleNamespace(
            points=[SimpleNamespace(category="地区首领", x=x, y=y) for x, y in self.bosses])))
        stack.enter_context(patch.object(work, "TERRITORY", Path("没有这个文件")))

    @staticmethod
    def rider(*hints):
        """骑着的样子，右边写着这几句。"""
        return Look(tuple(Word(text, .92, .7 + i * .04) for i, text in enumerate(hints)), minimap=True, mounted=True)

    def hands(self, *, called=("退出骑乘", "提升高度", "降低高度"), start=None):
        """站在地上。长按空格坐骑就出来，人已经在天上了；called 是空的，就是叫不出来。"""
        hands = FakeHands()
        hands.look = lambda: start or (self.rider(*called) if called and hands.holds and hands.holds[0][0] == "space" else world())
        return hands

    def test_calls_the_mount_flies_a_hundred_metres_and_waits(self):
        """长按空格召唤，坐骑出来人就在天上了。飞多远照量过的速度算：每按一次 W 都从停着起步。"""
        from src.kibo.flight_motion import Motion, SUMMON_MPS, SUMMON_S
        hands = self.hands()
        self.assertTrue(work.fly_off(hands))
        self.assertEqual("space", hands.holds[0][0])
        self.assertGreater(hands.holds[0][1], SUMMON_S + .5)
        far = 0.
        for name, hold in hands.holds:
            self.assertLessEqual(hold, 1.8, "助手一下最多按这么久")
            if name == "w":
                motion = Motion()
                far += motion.advance(hold, True, 0, SUMMON_MPS, 0.)[0] + motion.advance(1., False, 0, SUMMON_MPS, 0.)[0]
        self.assertTrue(85 < far < work.AWAY_M - 10, far)
        self.assertGreaterEqual(hands.clock, 5.)

    def test_already_in_the_air_nothing_is_called(self):
        hands = self.hands(start=self.rider("退出骑乘", "提升高度", "降低高度"))
        self.assertTrue(work.fly_off(hands))
        self.assertEqual({"w"}, {name for name, hold in hands.holds if name != "space" or hold < 1.})

    def test_standing_on_the_ground_with_a_mount_it_does_not_run_blindly(self):
        """能跑能飞的坐骑站在地上，要很快地双击空格才飞得起来，这只手做不到；只会跑的更不行。朝着看不清的方向乱跑，不如说清楚。"""
        for hint in ("双击起飞", "冲刺"):
            hands = self.hands(start=self.rider("退出骑乘", hint))
            self.assertFalse(work.fly_off(hands))
            self.assertEqual([], hands.sent)

    def test_place_is_known_again_a_moment_after_the_map_closes(self):
        """地图开着的时候看不到小地图，刚关掉那一两眼还没认出人在哪：等几秒，不是马上放弃。"""
        self.here.fix, hands = False, self.hands()
        sleep = hands.sleep
        hands.sleep = lambda seconds: (sleep(seconds), setattr(self.here, "fix", self.here.fix or hands.clock > 2.))
        self.assertTrue(work.fly_off(hands))

    def test_a_boss_within_reach_or_an_unknown_place_keeps_it_on_the_ground(self):
        """往哪边飞看镜头朝哪，说不准：半径一百来米里有首领的领地就不飞；认不出在哪也不飞。"""
        for change in (lambda: self.bosses.append((1300., 1000.)), lambda: setattr(self.here, "fix", False), lambda: setattr(self, "service", None)):
            change()
            hands = self.hands()
            self.assertFalse(work.fly_off(hands))
            self.assertEqual([], hands.sent)
            self.assertLess(hands.clock, 15.)
            self.bosses, self.here.fix, self.service = [(3000., 1000.)], True, SimpleNamespace(state=lambda: self.here)

    def test_locating_is_started_when_nobody_did(self):
        """这次开软件还没点过大地图：把定位开起来等它一会儿，不是一声不响就不飞了。"""
        service, self.service, self.here.fix = self.service, None, False
        hands = self.hands()
        sleep = hands.sleep
        hands.sleep = lambda seconds: (sleep(seconds), setattr(self.here, "fix", self.here.fix or hands.clock > 14.))
        with patch("src.kibo.map_service.MapService.ensure_running", side_effect=lambda: setattr(self, "service", service) or service) as start:
            self.assertTrue(work.fly_off(hands))
        start.assert_called_once_with()

    def test_he_is_told_where_he_was_left_whatever_stops_it(self):
        """人飞走了、骑着停在半空。用户点停止时，抛的是框架自己的异常，不是 Halted：所以头一下按键之前就先把这句话留好。"""
        class Disabled(Exception):
            pass
        for at in (1, 2, 5):                                                    # 正在叫坐骑、刚起步、飞到一半
            hands = self.hands()
            key = hands.key
            hands.key = lambda name, hold=.05: key(name, hold) if len(hands.sent) < at - 1 else (_ for _ in ()).throw(Disabled())
            with self.subTest(at), self.assertRaises(Disabled):
                work.fly_off(hands)
            self.assertRegex(hands.ends, "飞开.*半空")
        hands = self.hands()
        self.assertTrue(work.fly_off(hands))
        self.assertRegex(hands.ends, "飞开.*半空")

    def test_cannot_get_on_the_mount(self):
        """打着的时候坐骑常常叫不出来：试一次就算了，不往前走。"""
        hands = self.hands(called=())
        self.assertFalse(work.fly_off(hands))
        self.assertEqual([("key", "space")], hands.sent)
        self.assertEqual("", hands.ends)                                        # 还站在原地，没有什么要说的

    def test_flown_off_once_is_not_forgotten_the_second_time(self):
        """飞开过一回，再试还是说在打架；第二回坐骑没叫出来，人早就不在原来的地方了：那句话不能擦掉。"""
        hands, tries = self.hands(), []

        def drive(hands, job, say=False):
            job.chased = True
            tries.append(1)
            if len(tries) == 2:                                                 # 又落回地上了，这回叫不出坐骑
                hands.look = lambda: world()
            return tier.Done(False, None, "", tier.CHASED)
        with patch.object(work, "drive", drive), patch.object(work, "go"):
            got = work.difficulty_set(hands, 4)
        self.assertEqual((False, 2), (got.ok, len(tries)))
        self.assertRegex(hands.ends, "飞开.*不在原来的地方")

    def test_stop_is_still_a_stop(self):
        hands = self.hands()
        hands.key = Mock(side_effect=work.Halted("已经停下了。"))
        with self.assertRaisesRegex(work.Halted, "已经停下"):
            work.fly_off(hands)


class HomeTests(unittest.TestCase):
    def test_bad_save_keeps_old_book_without_a_draft(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "now.json"
            work.keep(path, {"原来": [1, 2]})
            old = path.read_bytes()
            with self.assertRaises(TypeError):
                work.keep(path, {"第一项": [3, 4], "坏的": object()})
            self.assertEqual(old, path.read_bytes())
            self.assertEqual([path], list(path.parent.iterdir()))

    """看家园：照步骤做，等到了才做下一步；一步两次都不成就停。"""

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.folder = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(work, "HOME_FILE", self.folder / "home" / "now.json"))
        self.went = []
        stack.enter_context(patch.object(work, "go", lambda hands, need: self.went.append(need)))
        from src.kibo.home import data, read
        self.read = read
        stack.enter_context(patch.object(data, "load", return_value="资料"))
        stack.enter_context(patch.object(read, "load_icons"))
        stack.enter_context(patch.object(read, "page", return_value="家园"))
        self.merge = stack.enter_context(patch.object(read, "merge", return_value=({"pets": [1, 2], "buildings": []}, ["家园等级没有读到。"])))
        self.hands = FakeHands()

    def walk(self, steps, take, skip=False):
        """steps 一步一步给，做完一步才给下一步。skip：没做成的那一步以后不再排，真的里面奇波名单、某一座建筑就是这样。"""
        left = list(steps)

        def took(seen, step, frame, ocr):
            done = take(step)
            if done:
                left.pop(0)
                if step.until == self.read.LABOR:
                    seen.crews.append("名单")
            return done
        with patch.object(self.read, "plan_walk", lambda seen, boxes, inside=True: tuple(left)), patch.object(self.read.Seen, "take", took), \
                patch.object(self.read.Seen, "give_up", lambda *args: left.pop(0) if skip else None):
            return work.begin("home_read", self.hands, {})

    def test_looks_at_everything_then_comes_back(self):
        Step = self.read.Step
        steps = [Step("看", "家园", "看等级"), Step("按键", "家园中枢", "打开中枢", key="g"),
                 Step("点", "劳作管理", "点奇波管理", at=(.9, .8)), Step("拖", "劳作管理", "往上拖", at=(.7, .7), to=(.7, .5))]
        got = self.walk(steps, lambda step: True)
        self.assertTrue(got.ok)
        self.assertEqual(["home", "world"], self.went)
        self.assertEqual([("key", "g"), ("spot", .9, .8), ("pull", (.7, .7), (.7, .5)), "release"], self.hands.sent)
        self.assertEqual([step.note for step in steps], self.hands.said)
        self.assertIn("2 只奇波", got.text)
        self.assertEqual(("家园等级没有读到。",), got.missing)
        saved = json.loads(work.HOME_FILE.read_text(encoding="utf-8"))
        self.assertEqual({"pets": [1, 2], "buildings": []}, saved["home"])

    def test_the_box_list_learns_what_each_is_doing(self):
        """看过仓库、后来才看家园：名单上的牌子当场记到仓库的清单里，不用再看一遍仓库。"""
        from src.kibo.petbox import data as pets
        from tests import test_petbox_kit as kit
        path, at = self.folder / "petbox" / "petbox.sqlite", datetime.now().timestamp()
        self.enterContext(patch.object(pets, "load", return_value=kit.facts()))
        kit.open_store(self, path=path).take({1: [kit.sight(1, n, only=kit.GRID[:-1]) for n in (1, 6)]}, 2, at)
        self.merge.return_value = {"pets": [], "seats": [[1, 1, 11, "放牧中"], [1, 6, 11, ""]]}, []
        self.assertTrue(self.walk([self.read.Step("看", "劳作管理", "看名单")], lambda step: True).ok)
        self.assertEqual(["home", "idle"], [pet.known("duty") for pet in kit.open_store(self, path=path).pets()])
        path.with_name("坏的").write_bytes(b"x" * 5000)
        with patch("src.kibo.petbox.store.PATH", Path("坏的")), patch.object(work.logger, "warning") as said:
            self.assertTrue(self.walk([self.read.Step("看", "劳作管理", "看名单")], lambda step: True).ok)       # 仓库的清单坏了，不耽误看家园
        self.assertEqual(2, said.call_count)                    # 没得补种类、没记成在做什么，日志里各一条

    def test_the_box_list_lends_who_is_who(self):
        """家园名单上没认出种类的，照仓库清单同一格补：交给拼现状的是每一间每一格是谁。看过超过一天的那几间不给，空着的给空的。"""
        from src.kibo.petbox import data as pets
        from tests import test_petbox_kit as kit
        path, now = self.folder / "petbox" / "petbox.sqlite", datetime.now().timestamp()
        self.enterContext(patch.object(pets, "load", return_value=kit.facts()))
        self.assertEqual({}, work._box_kinds())                 # 没看过仓库
        box = kit.open_store(self, path=path)
        box.take({3: [kit.sight(3, 1, species=101)]}, 1, now - 25 * 3600)
        box.take({1: [kit.sight(1, 1), kit.sight(1, 2, special=1), kit.sight(1, 6, special=2, species=21), kit.sight(1, 7, sure=.3)], 2: []}, 5, now - 60)
        self.walk([self.read.Step("看", "劳作管理", "看名单")], lambda step: True)
        seen, know, told = self.merge.call_args.args
        self.assertEqual({1: {1: (11, False), 2: (11, True), 6: (21, False), 7: (None, False)}, 2: {}}, told)
        with patch("src.kibo.petbox.store.PATH", Path("坏的")), patch.object(work.logger, "warning"):
            path.with_name("坏的").write_bytes(b"x" * 5000)
            self.assertTrue(self.walk([self.read.Step("看", "劳作管理", "看名单")], lambda step: True).ok)
        self.assertEqual({}, self.merge.call_args.args[2])        # 清单坏了：不耽误看家园，只是没得补

    def test_a_click_the_game_swallowed_is_made_again(self):
        """2026-12-23 实机：家园中枢刚打开就点「奇波管理」，游戏没理，等了十一秒就当进不去，二十多只奇波一只都没读到。"""
        step = self.read.Step("点", "劳作管理", "点右下角的奇波管理", at=(.9, .8))
        got = self.walk([step], lambda _step: self.hands.sent.count(("spot", .9, .8)) > 1, skip=True)
        self.assertTrue(got.ok)
        self.assertEqual([("spot", .9, .8)] * 2 + ["release"], self.hands.sent)

    def test_nothing_is_clicked_again_once_the_screen_has_changed(self):
        """点开了、只是认不出来的那种，再点一下就点在里面的东西上了。"""
        step = self.read.Step("点", "建筑详情", "点开第 3 座", at=(.4, .4), number=3)
        with patch.object(self.read, "page", side_effect=["建筑管理"] + [None] * 99):
            self.walk([step], lambda _step: False, skip=True)
        self.assertEqual([("spot", .4, .4), "release"], self.hands.sent)

    def test_the_rest_is_not_worth_a_look_without_the_list_of_kibo(self):
        steps = [self.read.Step("点", "劳作管理", "点右下角的奇波管理", at=(.9, .8)), self.read.Step("点", "建筑管理", "点左边的建筑管理", at=(.1, .6))]
        got = self.walk(steps, lambda _step: False, skip=True)
        self.assertIn("名单没打开", got.text)
        self.assertEqual([("spot", .9, .8)] * 2 + ["release"], self.hands.sent)
        self.assertEqual(["home", "world"], self.went)

    def test_a_look_that_never_saw_the_kibo_keeps_the_last_one(self):
        """名单没打开过，就不知道谁在干活、谁闲着。存下来只会把上次好好的一份冲掉。"""
        work.HOME_FILE.parent.mkdir()
        work.HOME_FILE.write_text("上次的", encoding="utf-8")
        got = self.walk([self.read.Step("看", "家园", "看等级")], lambda step: True)
        self.assertFalse(got.ok)
        self.assertIn("上次的还在", got.text)
        self.assertEqual("上次的", work.HOME_FILE.read_text(encoding="utf-8"))
        self.assertEqual(["home", "world"], self.went)

    def test_same_step_failing_twice_stops_there(self):
        got = self.walk([self.read.Step("点", "建筑管理", "点左边的建筑管理", at=(.1, .6))], lambda step: False)
        self.assertFalse(got.ok)
        self.assertIn("点左边的建筑管理", got.text)
        self.assertEqual([("spot", .1, .6)] * 4 + ["release"], self.hands.sent)             # 一次里点两下
        self.assertEqual(["home"], self.went)                           # 停在原地，不再乱按
        self.assertFalse(work.HOME_FILE.exists())

    def test_without_the_local_data_nobody_enters(self):
        """缺的是资料还是小图，说的要对上：软件带的数据包里有资料，没有小图。原话里有脚本名，那是说给开发的人听的。"""
        from src.kibo.home import data
        for where, name, missing in ((data, "load", "没有能用的家园资料"), (self.read, "load_icons", "没有认家园用的小图")):
            with self.subTest(missing), patch.object(where, name, side_effect=data.NoHomeData("先用 tools/build_home_icons.py 从本机解包产物生成。")):
                got = self.walk([], None)
                self.assertEqual((False, []), (got.ok, self.went))
                self.assertIn(missing, got.text)
                self.assertIn("没有动游戏", got.text)
                self.assertNotRegex(got.text, "tools|解包|[A-Za-z]")

    def test_saved_home_is_none_when_missing_or_broken(self):
        self.assertIsNone(work.saved_home())
        work.HOME_FILE.parent.mkdir()
        work.HOME_FILE.write_text("{坏的", encoding="utf-8")
        with self.assertLogs(work.logger, "WARNING"):
            self.assertIsNone(work.saved_home())


class RosterTests(unittest.TestCase):
    """看角色和背包：照走法一步一步做，读到的送回去；没读到的不动用户手填的。"""

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.folder = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(work, "GROWTH_FILE", self.folder / "now.json"))
        self.went = []
        stack.enter_context(patch.object(work, "go", lambda hands, need: self.went.append(need)))
        from src.kibo.battle import data as battle, roster
        from src.kibo.growth import read
        self.read, self.roster = read, roster
        self.know = SimpleNamespace(data="资料", icons="小图")
        stack.enter_context(patch.object(read, "load", lambda: self.know))
        stack.enter_context(patch.object(battle, "load", return_value=None))
        self.kept = stack.enter_context(patch.object(roster, "save"))
        stack.enter_context(patch.object(roster, "load", return_value=Mock(merged=lambda newer: ("合起来", newer))))
        stack.enter_context(patch.object(roster, "from_dict", side_effect=lambda raw, facts: raw))

    def test_steps_are_done_in_order_and_pages_go_back_in(self):
        given = []

        def walk(heroes, bag, know, seen):
            given.append((yield {"do": "key", "key": "hero", "why": "打开角色页", "read": "read_hero"}))
            given.append((yield {"do": "click", "at": [.1, .2], "why": "点头像", "read": "read_hero"}))
            given.append((yield {"do": "drag", "at": [.1, .8], "to": [.1, .3], "why": "往上拖", "read": ""}))
            yield {"do": "done", "why": "走完了", "seen": ["一页"]}
        made = {"goals": {"甲": []}, "stock": {"石头": 3}, "kibo": [], "missing": ["有一处"], "roster": {"characters": [{"id": 1}], "kibo": None}}
        hands = FakeHands()
        with patch.object(self.read, "plan_walk", walk), patch.object(self.read, "read_hero", side_effect=["第一页", "第二页"]), \
                patch.object(self.read, "merge", return_value=made) as merge:
            got = work.begin("roster_read", hands, {})
        self.assertTrue(got.ok, got.text)
        self.assertEqual(["第一页", "第二页", None], given)
        self.assertEqual([("key", s.key_for("hero")), ("spot", .1, .2), ("pull", [.1, .8], [.1, .3]), "release"], hands.sent)
        merge.assert_called_once_with(["一页"], self.know, whole=True)
        self.assertEqual({"石头": 3}, json.loads(work.GROWTH_FILE.read_text(encoding="utf-8"))["stock"])
        self.kept.assert_called_once_with(("合起来", made["roster"]))
        self.assertEqual(["world", "world"], self.went)
        self.assertIn("1 个角色，1 种材料", got.text)

    def test_stopped_halfway_keeps_what_was_already_read(self):
        """2026-12-22 实机：看了八分半钟角色，打开背包时停下，一个字都没存。"""
        def walk(heroes, bag, know, seen):
            seen.append((yield {"do": "key", "key": "hero", "why": "打开角色页", "read": "read_hero"}))
            yield {"do": "key", "key": "bag", "why": "打开背包", "read": "read_bag"}
        work.keep(work.GROWTH_FILE, {"at": "上次", "goals": {"甲": ["旧"], "乙": ["旧"]}, "stock": {"石头": 3}, "kibo": [], "missing": []})
        made = {"goals": {"甲": ["新"]}, "stock": {}, "kibo": [], "missing": ["没看背包"], "roster": {"characters": [{"id": 1}], "kibo": None}}
        hands = FakeHands()
        hands.key = Mock(side_effect=[None, work.Halted("你点了停止。")])
        with patch.object(self.read, "plan_walk", walk), patch.object(self.read, "read_hero", return_value="第一页"), \
                patch.object(self.read, "merge", return_value=made) as merge:
            got = work.begin("roster_read", hands, {})
        self.assertEqual((False, "你点了停止。已经看完的都记下来了。"), (got.ok, got.text))
        merge.assert_called_once_with(["第一页"], self.know, whole=False)          # 没看完，认不出名字的不许猜成主角
        kept = json.loads(work.GROWTH_FILE.read_text(encoding="utf-8"))
        self.assertEqual(({"甲": ["新"], "乙": ["旧"]}, {"石头": 3}), (kept["goals"], kept["stock"]))        # 没翻到的沿用上一次
        self.kept.assert_called_once_with(("合起来", made["roster"]))

    def test_without_local_data_nothing_is_pressed(self):
        for data, icons, missing in ((None, None, "没有养成用的资料"), (None, "小图", "没有养成用的资料"), ("资料", None, "没有认角色和材料用的小图")):
            self.know = SimpleNamespace(data=data, icons=icons)
            hands = FakeHands()
            got = work.begin("roster_read", hands, {})
            with self.subTest(missing):
                self.assertFalse(got.ok)
                self.assertIn(missing, got.text)
                self.assertEqual((["release"], []), (hands.sent, self.went))


class House(FakeHands):
    """一座假的奇波小屋，点哪里就照游戏的样子变。画面是一小块会变的数字，旁边写着这一眼是什么样子，换掉的读法照着它答。

    按钮的位置是实机量的，两处容易点岔的也照样摆着：红叉清掉以后，那里是小屋的锁；「确认」点完，那里是「喂食」。点岔了记进 oops。"""
    LANE = (.2958, .6481), (.2958, .3481)           # 往下翻从哪拖到哪：实机从这里拖过，一只都没拖走
    AT = {"漏斗": (530, 1005), "当前小屋": (1389, 187), "所有小屋": (1655, 187), "异色": (1294, 920), "星彩": (1455, 920), "闪光": (1657, 920), "确认": (1649, 978),
          "左下角": (84, 1005), "箭头": (1878, 43)}

    def __init__(self, boxes, on=None, panel=False, picked=("当前小屋",)):
        """boxes：{间: {格: 那一只}}；on：开头就筛着的条件；panel：开头面板就开着；picked：面板打开时选着哪几样。"""
        super().__init__()
        self.boxes, self.on, self.panel, self.picked, self.left, self.box = boxes, on, panel, set(picked), set(picked), 1
        self.oops, self.taps, self.scenes, self.tick, self.waiting = [], [], {}, 0, []
        self.deaf, self.stuck, self.hidden, self.extra, self.before = [], None, (), {}, lambda name: None
        self.shot, self.slow = None, None
        self.opened, self.over, self.tab, self.lost_keys, self.lost_tabs, self.cover, self.frozen = None, 0, "battle", 0, 0, (), None
        self.off, self.pulls, self.numb, self.blocked, self.turned = 0., 0, 0, False, False    # 单子往下翻了多少像素；拖了几下；还有几下拖了没反应；空当里有没有东西；单子倒着排

    def sheet(self):
        """筛出来的单子：按小屋、格子的先后排。"""
        kinds = {"异色": (1, 3), "星彩": (4, 5), "闪光": (2, 3, 5)}
        kind = next(iter(self.on & set(kinds)), None)
        mine = [one for box in ([self.box] if "当前小屋" in self.on else sorted(self.boxes)) for _, one in sorted(self.boxes[box].items()) if one.kind in kinds.get(kind, range(6))]
        return kind, (mine[::-1] if self.turned else mine) + self.extra.get(kind, [])

    def end(self):
        """最多能往下翻多少，照实机的两张单子量的。"""
        return max(0., 162 * math.ceil(len(self.sheet()[1]) / 6) - 873.6)

    def picture(self):
        if self.slow and self.clock > self.slow[0]:             # 点过的那下隔了好一阵才生效
            self.press(self.slow[1])
            self.slow = None
        if self.shot is None or not (self.waiting or self.frozen and self.opened == self.frozen):               # 卡住的时候，画面一直停在原来那张
            self.tick += 1
            self.shot = np.full((4, 4, 3), self.tick % 251, np.uint8)
            self.scenes[id(self.shot)] = self.shot, dict(page="筛选" if self.panel else "筛过" if self.on else "平时", box=self.box, picked=set(self.picked),
                                                        sheet=self.sheet() if self.on else None, off=self.off, end=self.end() if self.on else 0., opened=self.opened, over=self.over, tab=self.tab)
        self.frame = self.shot
        return self.shot

    def scene(self, frame):
        return self.scenes[id(frame)][1]

    def key(self, name, hold=.05):
        super().key(name, hold)
        if self.lost_keys and name in ("a", "d") and self.taps:         # 筛选做完以后的那几下，游戏没理
            self.lost_keys -= 1
            return
        self.box += {"a": -1, "d": 1}.get(name, 0) * (not self.panel and not self.on)

    def aside(self):
        self.over = 0
        super().aside()

    def spot(self, x, y, what="", still=None):
        from src.kibo.petbox import read
        if still is not None and not still(self.picture()):
            return False
        super().spot(x, y, what)
        if not self.panel and not self.on:
            for n in range(1, 31):
                sx, sy = read.spot(n)
                if math.hypot((x - sx) * 1920, (y - sy) * 1080) < 3:
                    self.opened, self.over = (self.box, n), n
                    self.taps.append(f"第 {n} 格")
                    return
            if self.opened and math.dist((x * 1920, y * 1080), read.SPOTS["battle"]) < 3:
                self.taps.append("战斗信息")
                if self.lost_tabs:
                    self.lost_tabs -= 1
                else:
                    self.tab = "battle"
                return
        name = min(self.AT, key=lambda one: abs(self.AT[one][0] - x * 1920) + abs(self.AT[one][1] - y * 1080))
        assert abs(self.AT[name][0] - x * 1920) < 3 and abs(self.AT[name][1] - y * 1080) < 3, (x, y, what)
        self.taps.append(name)
        self.before(name)
        if name == self.stuck:
            self.waiting.append(name)
        elif name in self.deaf:
            self.deaf.remove(name)
        else:
            self.press(name)

    def pull(self, start, end, what=""):
        super().pull(start, end, what)
        self.pulls += 1
        self.before(what)
        if max(abs(a - b) for a, b in zip((*start, *end), (*self.LANE[0], *self.LANE[1]))) > .002 or self.panel or not self.on or self.blocked:
            self.oops.append("拖在不该拖的地方")
        elif self.stuck == what:
            self.waiting.append(what)
        elif self.numb:
            self.numb -= 1
        else:
            self.press(what)

    def press(self, name):
        if name == "往下翻":
            self.off = min(self.off + 337, self.end())
            return
        self.off = 0.
        if name == "左下角":
            if self.panel or not self.on:
                self.oops.append("点了小屋的锁")
            else:
                self.on, self.picked = None, set(self.left)
        elif name == "确认":
            if self.panel:
                self.panel, self.on = False, set(self.picked)
            else:
                self.oops.append("点了喂食")
        elif name == "漏斗":
            self.panel = not self.panel
        elif name == "箭头":
            if not self.panel:
                self.oops.append("点了关闭")
            self.panel = False
        elif self.panel:                                        # 一组只能选一个，再点一下选着的就取消
            group = {"当前小屋", "所有小屋"} if "小屋" in name else {"异色", "星彩", "闪光"}
            self.picked = self.picked - {name} if name in self.picked else self.picked - group | {name}
        else:
            self.oops.append(f"点了「{name}」，可是面板没开")


class TapTests(unittest.TestCase):
    """游戏点完红叉就卡住，过一会儿醒来：补的那下不能点在下一屏上，红叉的位置那时是小屋的锁。"""

    def run_it(self, after):
        """after：头一下点完、等过了一轮以后看到的画面，一张一个字：旧（还是要点的那屏）、新（已经换过来了）。同一个数字的是同一张图。"""
        import numpy as np
        taps, frames = [], [("旧", 1), ("旧", 2)]
        stuck = [("旧", 9)]

        def picture():
            if not taps:
                kind = frames.pop(0) if len(frames) > 1 else frames[0]
            elif waited[0] < work.GLANCES:
                waited[0] += 1
                kind = stuck[0]
            else:
                kind = after.pop(0) if len(after) > 1 else after[0]
            return np.array([kind[0] == "旧", kind[1]])
        waited = [0]

        def spot(x, y, what="", still=None):
            if still is not None and not still(now := picture()):
                return False
            taps.append("锁" if len(taps) and after[0][0] == "新" else "红叉")
        from types import SimpleNamespace
        hands = SimpleNamespace(picture=picture, spot=spot, sleep=lambda seconds: None)
        done = work._tap(hands, (60, 1020), "清掉筛选", lambda frame: bool(frame[0]), lambda frame: not frame[0], work.PRESSES)
        return done, taps

    def test_the_stale_frame_does_not_count(self):
        self.assertEqual((True, ["红叉"]), self.run_it([("旧", 9), ("旧", 10), ("新", 11)]))

    def test_one_last_look_before_the_second_click(self):
        self.assertEqual((True, ["红叉"]), self.run_it([("旧", 9), ("旧", 10), ("旧", 11), ("新", 12)]))

    def test_a_click_that_was_lost_is_made_again(self):
        self.assertEqual((True, ["红叉", "红叉"]), self.run_it([("旧", 9), ("旧", 10), ("旧", 11), ("旧", 12), ("旧", 13), ("新", 14)]))


class WarehouseTests(unittest.TestCase):
    """看仓库：每间连着两次读得一样才收；再用游戏自带的筛选认出特殊的，认回清单；怎么停下都不把筛选留给用户。"""

    def setUp(self):
        from src.kibo.petbox import data, read, store
        from tests import test_petbox_kit as kit
        stack = self.enterContext(ExitStack())
        self.read, self.store, facts = read, store, kit.facts()
        self.went = stack.enter_context(patch.object(work, "go"))
        stack.enter_context(patch.object(data, "load", return_value=facts))
        self.icons = stack.enter_context(patch.object(read, "load_icons", return_value="小图"))
        self.box = kit.open_store(self, facts)
        self.closed = stack.enter_context(patch.object(self.box, "close"))
        stack.enter_context(patch.object(store, "Store", return_value=self.box))
        stack.enter_context(patch.object(read, "BOXES", 3))
        stack.enter_context(patch.object(work, "HOME_FILE", Path(stack.enter_context(TemporaryDirectory())) / "home" / "now.json"))
        walk = read.plan_walk
        stack.enter_context(patch.object(read, "plan_walk", side_effect=lambda grid, done=(), look=(): walk(grid, done, look, boxes=3)))
        # 没给画面的（游戏卡住了），真的读法说「认不出」，这里也一样
        stack.enter_context(patch.object(read, "page_of", side_effect=lambda frame, ocr: None if frame is None else self.hands.scene(frame)["page"]))
        stack.enter_context(patch.object(read, "box_of", side_effect=lambda frame, ocr: None if frame is None or read.page_of(frame, ocr) != "平时" else self.hands.scene(frame)["box"]))
        stack.enter_context(patch.object(read, "chosen", side_effect=lambda frame: None if frame is None else self.hands.scene(frame)["picked"]))
        self.grids = stack.enter_context(patch.object(read, "read_grid", side_effect=lambda frame, ocr, facts, off=0.: read.Grid() if frame is None else self.grid(self.hands.scene(frame), off)))
        stack.enter_context(patch.object(read, "moved", side_effect=lambda old, new: None if new is None else self.hands.scene(new)["off"] - self.hands.scene(old)["off"]))
        stack.enter_context(patch.object(read, "clear_lane", side_effect=lambda frame: not self.hands.blocked))
        stack.enter_context(patch.object(read, "at_bottom", side_effect=lambda frame, grid: grid.off == self.hands.scene(frame)["end"]))
        self.foggy = set()
        stack.enter_context(patch.object(read, "read_detail", side_effect=self.detail))

    def detail(self, frame, ocr, facts, brief=False):
        scene = self.hands.scene(frame)
        self.hands.sent.append("读细节")
        if scene["over"] or scene["opened"] in self.foggy:
            return self.read.Detail()
        box, slot = scene["opened"]
        one, Seen = self.hands.boxes[box][slot], self.read.Seen
        return self.read.Detail(slot, scene["tab"], {"level": Seen(10 * (box - 1) + slot, .99), "species": one.species, "grade": one.grade})

    def one(self, score, kind=0, species=32, sure=.97, **more):
        """一只奇波，样样看得清。kind 是它真正的特殊类型，画面上看不出来，测试自己记着。"""
        Seen = self.read.Seen
        items = {"grade": 4, "score": score, "aptitude": 1, "locked": False} | more
        slot = self.read.Slot(1, Seen(True, .99), Seen(species, sure), ((species, .97),), Seen(kind in (1, 3), .97), **{name: Seen(value, sure) for name, value in items.items()})
        object.__setattr__(slot, "kind", kind)
        return slot

    def slots(self, ones, first=0):
        """{格: 那一只} → 30 格。first：单子往下翻过，露出来的头一格前面还有几格。"""
        from dataclasses import replace
        empty = self.read.Seen(False, .99)
        return tuple(replace(ones[n], slot=first + n) if n in ones else self.read.Slot(first + n, empty) for n in range(1, 31))

    def grid(self, scene, off=0.):
        if scene["page"] == "筛过":
            kind, rows = scene["sheet"]
            if kind in self.hands.hidden or abs(off - scene["off"]) > 3:            # 翻了多少说错了，真的读法什么都认不出
                return self.read.Grid()
            first, last = math.ceil((scene["off"] - 42) / 162) * 6, math.floor((scene["off"] + 735) / 162) * 6 + 6       # 整行都露出来的，有时四行有时五行
            return self.read.Grid("筛过", slots=self.slots(dict(enumerate(rows[first:last], 1)), first)[:last - first], off=scene["off"])
        return self.read.Grid(scene["page"], self.read.Seen(scene["box"], .99), self.slots(self.hands.boxes[scene["box"]]))

    def go(self, boxes=None, change=None, **options):
        """走一遍。boxes 默认三间六只，每种特殊各一只；change 在开始之前改一改假小屋。"""
        self.hands = House(boxes or {1: {1: self.one(5000), 2: self.one(5001, 1)}, 2: {7: self.one(5002, 2), 9: self.one(5003, 3)}, 3: {4: self.one(5004, 4), 30: self.one(5005, 5)}}, **options)
        if change:
            change(self.hands)
        return work.begin("warehouse_read", self.hands, {})

    def known(self):
        return {(pet.box, pet.slot): pet.known("special") for pet in self.box.pets()}

    ALL = {(1, 1): 0, (1, 2): 1, (2, 7): 2, (2, 9): 3, (3, 4): 4, (3, 30): 5}

    def details(self, count, change=None, third=None):
        kinds = (1, 2, 4, 1, 2)
        self.hands = House({1: {}, 2: {n: self.one(5000 + n, kind) for n, kind in enumerate(kinds[:max(3, count)], 1)}, 3: third or {}})
        if change:
            change(self.hands)
        return work.warehouse_read(self.hands, details=count)

    def levels(self):
        return {pet.slot: pet.known("level") for pet in self.box.pets()}

    def test_the_pointer_moves_off_a_slot_before_it_is_read(self):
        got = self.details(2)
        self.assertEqual(2, sum(level is not None for level in self.levels().values()))
        self.assertTrue(got.text.endswith("点开看了 2 只。"), got.text)
        sent = self.hands.sent
        self.assertEqual(3, sent.count("aside"))  # 进小屋和点两格各一次，换页签不挪
        for n, level in self.levels().items():
            if level is not None:
                i = sent.index(("spot", *self.read.spot(n)))
                self.assertEqual("aside", sent[i + 1])

    def test_one_unreadable_kibo_does_not_stop_the_rest(self):
        self.details(0)
        self.box.detail(2, 2, {"level": (8, .99)})
        self.foggy = {(2, 2)}
        got = self.details(3)
        self.assertTrue(got.ok)
        self.assertEqual({1: 11, 2: 8, 3: 13}, self.levels())
        self.assertEqual(("点开了没看清的：第 2 间第 2 格。",), got.missing)
        self.assertTrue(got.text.endswith("点开看了 2 只。" + got.missing[0]), got.text)
        self.assertNotIn("所以没在单子上的", got.text)

    def test_three_unreadable_in_a_row_stops(self):
        self.foggy = {(2, 2), (2, 3), (2, 4)}
        with self.assertRaisesRegex(work.Halted, "读第 4 格的细节"):
            self.details(5)
        self.assertEqual({1: 11, 2: None, 3: None, 4: None, 5: None}, self.levels())
        self.assertNotIn("第 5 格", self.hands.taps)
        self.assertEqual(([], None, False), (self.hands.oops, self.hands.on, self.hands.panel))

    def test_a_miss_then_a_hit_starts_the_count_over(self):
        self.foggy = {(2, 1), (2, 2), (2, 4), (2, 5)}
        got = self.details(5)
        self.assertTrue(got.ok)
        self.assertEqual({1: None, 2: None, 3: 13, 4: None, 5: None}, self.levels())
        self.assertEqual(("点开了没看清的有 4 只：第 2 间第 1 格、第 2 间第 2 格、第 2 间第 4 格等。",), got.missing)
        self.assertTrue(got.text.endswith("点开看了 1 只。" + got.missing[0]), got.text)

    def test_leaving_the_house_is_never_skipped(self):
        self.foggy = {(2, 1)}
        real = self.grids.side_effect
        self.grids.side_effect = lambda *a, **kw: self.read.Grid() if self.hands.opened else real(*a, **kw)
        with self.assertRaisesRegex(work.Halted, "读第 1 格的细节"):
            self.details(3)
        self.assertEqual((2, 1), self.hands.opened)

    def test_a_box_that_did_not_change_is_never_clicked(self):
        """换间那一下游戏没理：两间同一格就算是同一种、同样评级，也一格不点，不把别人的资料记过来。"""
        for species in (32, 33):
            with self.subTest(species=species):
                self.box.wipe()
                third = {n: self.one(6000 + n, 0, species) for n in (1, 2, 3)}
                with self.assertRaisesRegex(work.Halted, "看不准现在是不是第 2 间"):
                    self.details(3, lambda hands: setattr(hands, "lost_keys", 99), third)
                self.assertEqual((None, 3), (self.hands.opened, self.hands.box))
                self.assertEqual({None}, {pet.known("level") for pet in self.box.pets()})

    def test_something_over_the_grid_stops_the_clicking(self):
        """弹出来的框只盖住几格，底下还认得出是奇波小屋：点过那一格就停。变成筛选、放生模式、换了一间也一样。"""
        from dataclasses import replace
        Seen, real = self.read.Seen, self.grids.side_effect
        for name, spoil in (("弹框", lambda got: replace(got, slots=tuple(replace(one, taken=self.read.BLIND) if one.slot in (15, 16, 17) else one for one in got.slots))),
                            ("筛选", lambda got: replace(got, page=self.read.FILTER)), ("放生", lambda got: replace(got, page=self.read.RELEASE)),
                            ("别的小屋", lambda got: replace(got, box=Seen(1, .99)))):
            with self.subTest(name):
                self.box.wipe()
                self.foggy = {(2, 1)}
                self.grids.side_effect = lambda *a, **kw: spoil(real(*a, **kw)) if self.hands.opened else real(*a, **kw)
                with self.assertRaisesRegex(work.Halted, "读第 1 格的细节"):
                    self.details(3)
                self.assertEqual((2, 1), self.hands.opened)

    def test_a_frozen_game_gets_no_more_clicks(self):
        self.foggy = {(2, 2)}
        with self.assertRaisesRegex(work.Halted, "读第 2 格的细节"):
            self.details(5, lambda hands: setattr(hands, "frozen", (2, 2)))
        self.assertEqual((2, 2), self.hands.opened)

    def test_the_wrong_tab_is_pressed_again(self):
        """头一格没点开，换页签的那下也落空了：后面的先换过来再读，不把没有因子的那一页算成看过。"""
        def basic(lost):
            return lambda hands: (setattr(hands, "tab", "basic"), setattr(hands, "lost_tabs", lost))
        self.foggy = {(2, 1)}
        got = self.details(4, basic(1))
        self.assertEqual(({1: None, 2: 12, 3: 13, 4: 14}, 2), (self.levels(), self.hands.taps.count("战斗信息")))
        self.assertIn("点开看了 3 只。", got.text)
        self.box.wipe()
        with self.assertRaisesRegex(work.Halted, "读第 3 格的细节"):
            self.details(5, basic(99))
        self.assertEqual({None}, set(self.levels().values()))

    def test_another_kibo_in_the_slot_is_not_written_down(self):
        """同一间里点开的那一格，和清单上的不是同一只，或者右边还是上一格的：都不记，算没看清。"""
        real = self.detail
        from dataclasses import replace
        for name, spoil in (("换了一只", lambda got: replace(got, items=got.items | {"species": self.read.Seen(33, .99)})), ("上一格", lambda got: replace(got, slot=1))):
            with self.subTest(name):
                self.box.wipe()
                with patch.object(self.read, "read_detail", side_effect=lambda *a, **kw: spoil(got) if (got := real(*a, **kw)).slot == 2 else got):
                    got = self.details(3)
                self.assertEqual({1: 11, 2: None, 3: 13}, self.levels())
                self.assertEqual(("点开了没看清的：第 2 间第 2 格。",), got.missing)

    def test_two_or_three_unreadable_are_all_named(self):
        for foggy, said in (((1, 3), "第 2 间第 1 格、第 2 间第 3 格。"), ((1, 3, 5), "第 2 间第 1 格、第 2 间第 3 格、第 2 间第 5 格。")):
            with self.subTest(foggy):
                self.box.wipe()
                self.foggy = {(2, slot) for slot in foggy}
                self.assertEqual(("点开了没看清的：" + said,), self.details(5).missing)

    def test_details_when_the_grid_cannot_be_read(self):
        real = self.grids.side_effect
        self.grids.side_effect = lambda *a, **kw: self.read.Grid() if self.hands.taps.count("左下角") == 3 else real(*a, **kw)
        got = self.details(3)
        self.assertTrue(got.ok)
        self.assertIsNone(self.hands.opened)
        self.assertEqual(("看不清奇波小屋里的格子，没有点开看细节。",), got.missing)
        self.assertTrue(got.text.endswith(got.missing[0]), got.text)

    def test_the_report_is_unchanged_without_details(self):
        got = self.go()
        self.assertEqual("仓库看完了 3 间。一共 6 只，都是头一次记下。特殊的 5 只：异色 1、闪光 1、闪光异色 1、星彩 1、闪光星彩 1。", got.text)

    def test_without_the_pictures_nobody_goes_in(self):
        """没有小图，格子里是谁一只都认不出：以前走到奇波小屋、待十秒，说看不清格子，白跑一趟。"""
        self.icons.return_value = None
        got = self.go()
        self.assertFalse(got.ok)
        self.assertIn("没有认奇波用的小图", got.text)
        self.assertEqual((["release"], 0), (self.hands.sent, self.went.call_count))

    def test_every_special_one_is_told_from_the_rest(self):
        got = self.go()
        self.assertTrue(got.ok, got.text)
        self.assertEqual(self.ALL, self.known())
        self.assertEqual(6, self.box.snapshot().shown)                 # 三间都读全了，数出来的就当总数
        self.assertIn("特殊的 5 只：异色 1、闪光 1、闪光异色 1、星彩 1、闪光星彩 1。", got.text)
        self.assertEqual((), got.missing)
        one = ["漏斗", "所有小屋", "{}", "确认", "左下角"]
        self.assertEqual([name.format(kind) for kind in ("异色", "星彩", "闪光") for name in one], self.hands.taps)
        self.assertEqual(([], None, False, ""), (self.hands.oops, self.hands.on, self.hands.panel, self.hands.ends))
        self.assertEqual(("aside", 0), (self.hands.sent[0], self.hands.pulls))      # 鼠标停在格子上，那一格会放大，先挪开；一屏放得下的不拖
        self.closed.assert_called_once_with()

    def test_two_equal_looks_are_needed(self):
        """换间的动画里，第二只还没出来；总评认岔了一眼的也不收，认回去要靠它。"""
        real, looks = self.grids.side_effect, []

        def shaky(frame, ocr, facts, off=0.):
            got = real(frame, ocr, facts, off)
            looks.append(got.box.value)
            if got.page == "平时" and got.box.value == 2 and looks.count(2) in (1, 3):
                ones = {7: self.one(5002, 2)} | ({9: self.one(9999, 3)} if looks.count(2) == 3 else {})
                return self.read.Grid(got.page, got.box, self.slots(ones))
            return got
        self.grids.side_effect = shaky
        self.assertTrue(self.go().ok)
        self.assertEqual(self.ALL, self.known())

    def test_a_filter_left_on_is_cleared_first(self):
        """开头就开着筛选：软件自己清掉再读，不用用户动手。面板开着的先收起来。"""
        for start, first in (({"on": {"所有小屋", "闪光"}}, ["左下角"]), ({"panel": True}, ["箭头"]), ({"on": {"当前小屋", "异色"}, "panel": True}, ["箭头", "左下角"])):
            with self.subTest(start):
                self.box.wipe()
                got = self.go(**start)
                self.assertTrue(got.ok, got.text)
                self.assertEqual(self.ALL, self.known())
                self.assertEqual([*first, "漏斗"], self.hands.taps[:len(first) + 1])
                self.assertEqual([], self.hands.oops)

    def test_a_filter_that_cannot_be_cleared_stops_there(self):
        got = self.go(on={"所有小屋", "闪光"}, change=lambda hands: setattr(hands, "deaf", ["左下角"] * 9))
        self.assertFalse(got.ok)
        self.assertIn("点左下角的红叉", got.text)
        self.assertEqual({}, self.known())

    def test_one_list_not_read_and_nobody_is_called_plain(self):
        got = self.go(change=lambda hands: setattr(hands, "hidden", ("闪光",)))
        self.assertTrue(got.ok, got.text)
        self.assertEqual({(1, 1): None, (1, 2): None, (2, 7): None, (2, 9): None, (3, 4): None, (3, 30): None}, self.known())
        self.assertEqual({(1, 2): 1, (2, 9): 1, (3, 4): 4, (3, 30): 4}, {(p.box, p.slot): p.cell("special").value for p in self.box.pets() if p.cell("special").value})
        self.assertIn("特殊的认出 4 只：异色 2、星彩 2（其中 4 只可能不止这一种），还有 2 只没认过。", got.text)
        self.assertRegex(got.text, "闪光的.*没看清")
        self.assertEqual(1, len(got.missing))
        self.assertEqual((None, [], ""), (self.hands.on, self.hands.oops, self.hands.ends))        # 没看清的那张也要清掉再走

    def many(self, flash):
        """闪光的有这么多只，分在头两间；第三间普通的、异色的、星彩的各一只。"""
        ones = [self.one(5000 + n, 2) for n in range(flash)]
        return {1: dict(enumerate(ones[:30], 1)), 2: dict(enumerate(ones[30:60], 1)), 3: {1: self.one(6001), 2: self.one(6002, 1), 3: self.one(6003, 4)} | dict(enumerate(ones[60:], 4))}

    def test_longer_than_one_screen(self):
        """一屏只放得下 30 只：往下翻着看到底。最后一行有空位的，看到空位就是底了；排满的，要拖了不动、停的高度也对才算。"""
        for count, pulls in ((29, 0), (30, 1), (31, 1), (44, 2), (48, 3), (80, 5)):
            with self.subTest(count):
                self.box.wipe()
                got = self.go(self.many(count))
                self.assertTrue(got.ok, got.text)
                known = self.known()
                self.assertEqual([0, 1, 4], [known.pop((3, n)) for n in (1, 2, 3)])
                self.assertEqual((count, {2}), (len(known), set(known.values())))
                self.assertEqual((pulls, [], None, "", ()), (self.hands.pulls, self.hands.oops, self.hands.on, self.hands.ends, got.missing))

    def half(self, got, seen=30):
        """闪光那张没看全：看到的照记，别的都不许写成普通；话要说清楚，筛选要清掉。"""
        self.assertTrue(got.ok, got.text)
        known = self.known()
        self.assertEqual([None, None, None], [known.pop((3, n)) for n in (1, 2, 3)])       # 异色、星彩那两只闪不闪光也不知道了
        self.assertEqual([2] * seen + [None] * (len(known) - seen), [known[place] for place in sorted(known)])
        self.assertEqual(([], None, "", 1), (self.hands.oops, self.hands.on, self.hands.ends, len(got.missing)))
        self.assertIn(got.missing[0], got.text)

    def test_a_drag_the_game_swallowed_is_made_again(self):
        for numb in (1, 2):
            with self.subTest(numb):
                self.box.wipe()
                got = self.go(self.many(44), change=lambda hands: setattr(hands, "numb", numb))
                self.assertEqual(((), 2 + numb), (got.missing, self.hands.pulls))
                self.assertEqual(0, self.known()[3, 1])

    def test_a_list_that_will_not_move_is_not_whole(self):
        """拖了不动，可是停的高度不像到了底：不许当成看完了。"""
        got = self.go(self.many(44), change=lambda hands: setattr(hands, "numb", 99))
        self.half(got)
        self.assertEqual(3, self.hands.pulls)
        self.assertRegex(got.text, "闪光的.*拖不动")

    def test_screens_that_do_not_fit_together(self):
        """翻过去以后，重着的几行和刚才的不一样：后面的不接，照实说。"""
        def slip(hands):
            hands.before = lambda name: name == "往下翻" and hands.extra.update({"闪光": []}) or hands.boxes[1].pop(1, None) if name == "往下翻" else None
        got = self.go(self.many(44), change=slip)
        self.half(got)
        self.assertEqual(1, self.hands.pulls)
        self.assertRegex(got.text, "闪光的.*对不上")

    def test_there_is_an_end_to_dragging(self):
        with patch.object(work, "PULLS", 1):
            got = self.go(self.many(60))
        self.half(got, seen=42)
        self.assertEqual(1, self.hands.pulls)
        self.assertIn("往下翻了 1 次还没到底", got.text)

    def test_never_drags_a_kibo(self):
        """要按住的那块空当里有东西，或者画面忽然不是单子了：一下都不拖。"""
        got = self.go(self.many(44), change=lambda hands: setattr(hands, "blocked", True))
        self.half(got)
        self.assertEqual(0, self.hands.pulls)
        self.assertRegex(got.text, "闪光的.*没敢往下翻")

    def test_a_game_that_freezes_while_dragging(self):
        """拖了以后画面停在原来那张：不当成到了底，也不接着拖。"""
        got = self.go(self.many(48), change=lambda hands: setattr(hands, "stuck", "往下翻"))
        self.assertEqual((False, "奇波小屋的筛选没清掉，先停下了。已经看完的都记下来了。", 1), (got.ok, got.text, self.hands.pulls))
        self.assertIn("点左下角的红叉", self.hands.ends)
        self.assertEqual({None, 2}, set(self.known().values()))
        self.assertLess(self.hands.clock, 180)

    def test_a_payment_stop_while_dragging(self):
        def paid(hands):
            def before(name):
                if name == "往下翻":
                    self.read.page_of.side_effect = lambda frame, ocr: None
                    raise work.Halted("检测到「￥」，已发送 Esc，先停下了。")
            hands.before = before
        got = self.go(self.many(44), change=paid)
        self.assertEqual((False, "检测到「￥」，已发送 Esc，先停下了。", 1, "确认"), (got.ok, got.text, self.hands.pulls, self.hands.taps[-1]))
        self.assertIn("点左下角的红叉", self.hands.ends)

    def test_a_list_in_another_order_is_not_whole(self):
        """单子本来照小屋、格子的先后排。先后对不上，就是哪里认错了：认准的照记，谁都不写普通。"""
        got = self.go(change=lambda hands: setattr(hands, "turned", True))
        self.assertTrue(got.ok, got.text)
        self.assertEqual(None, self.known()[1, 1])
        self.assertEqual(3, self.known()[2, 9])
        self.assertIn("异色、星彩、闪光的单子，先后和格子对不上", got.text)

    def test_an_empty_list_is_not_taken_at_its_word(self):
        """一只都没有时画面写什么，还没见过，先不当真。"""
        got = self.go({1: {1: self.one(5000)}, 2: {7: self.one(5002, 2)}, 3: {4: self.one(5004, 4)}})
        self.assertEqual({(1, 1): None, (2, 7): None, (3, 4): 4}, self.known())        # 异色和星彩不会同时有，所以星彩那只认得准
        self.assertIn("异色的", got.missing[0])
        self.assertIn("空", got.missing[0])

    def test_one_that_is_only_on_the_list(self):
        got = self.go(change=lambda hands: hands.extra.update({"星彩": [self.one(7777, 4)]}))
        self.assertIn("有 1 只对不上", got.text)
        self.assertIsNone(self.known()[1, 1])                           # 同一种的可能就是它，读错了分数

    def test_twins_with_only_one_listed(self):
        got = self.go({1: {1: self.one(5000), 2: self.one(5001, 1)}, 2: {7: self.one(5000, 2)}, 3: {4: self.one(5004, 4), 5: self.one(5009, species=21)}})
        self.assertTrue(got.ok)
        self.assertEqual({(1, 1): None, (1, 2): 1, (2, 7): None, (3, 4): 4, (3, 5): 0}, self.known())

    def test_what_was_read_is_kept_when_it_stops_half_way(self):
        got = self.go(change=lambda hands: setattr(hands, "key", lambda name, hold=.05: None))         # 怎么按都换不到第二间
        self.assertFalse(got.ok)
        self.assertIn("第 2 间", got.text)
        self.assertEqual([(1, 1), (1, 2)], sorted(self.known()))
        self.assertIsNone(self.box.snapshot().shown)                    # 没读全，不能说总数
        self.assertEqual([], self.hands.taps)                           # 没读全就不去筛：单子上的认不回来

    def test_a_bug_half_way_still_clears_the_filter(self):
        real = self.grids.side_effect

        def broken(frame, ocr, facts, off=0.):
            if frame is not None and self.hands.scene(frame)["page"] == "筛过":
                raise ValueError("读单子时出了错")
            return real(frame, ocr, facts, off)
        self.grids.side_effect = broken
        with patch.object(work.logger, "exception"):
            got = self.go()
        self.assertFalse(got.ok)
        self.assertEqual((None, False, [], ""), (self.hands.on, self.hands.panel, self.hands.oops, self.hands.ends))
        self.assertEqual(6, len(self.known()))                          # 二十间已经看完的照样记下

    def test_stopped_by_the_user_he_is_told_the_filter_may_be_on(self):
        """用户点了停止，手就不能再动了，只能把怎么清掉说给他听。"""
        def stop(hands):
            def halt(*_):
                raise work.Halted("已经停下了。")

            def after(name):
                if name == "确认":
                    hands.picture = hands.sleep = hands.look = hands.spot = halt
            hands.before = after
        got = self.go(change=stop)
        self.assertEqual((False, "已经停下了。"), (got.ok, got.text))
        self.assertIn("点左下角的红叉", self.hands.ends)
        self.assertEqual(6, len(self.known()))

    def test_a_payment_stop_is_a_stop(self):
        """付费把关拦下来以后，小屋已经被它关掉了：不许接着点，也不许去看下一种。"""
        def paid(hands):
            def after(name):
                if name == "确认":
                    hands.taps.append("拦下")
                    self.read.page_of.side_effect = lambda frame, ocr: None
                    raise work.Halted("检测到「￥」，已发送 Esc，先停下了。")
            hands.before = after
        got = self.go(change=paid)
        self.assertEqual((False, "检测到「￥」，已发送 Esc，先停下了。"), (got.ok, got.text))
        self.assertEqual("拦下", self.hands.taps[-1])
        self.assertIn("点左下角的红叉", self.hands.ends)

    def test_a_click_the_game_swallowed_is_made_again(self):
        for name in ("漏斗", "所有小屋", "异色", "确认", "左下角"):
            with self.subTest(name):
                self.box.wipe()
                got = self.go(change=lambda hands: hands.deaf.append(name))
                self.assertTrue(got.ok, got.text)
                self.assertEqual((self.ALL, []), (self.known(), self.hands.oops))
                self.assertEqual(16, len(self.hands.taps))

    def test_a_slow_click_is_not_made_again(self):
        """点了十秒才有反应：第二下还没点，屏上已经换过来了，就不用再点。"""
        for name in ("漏斗", "确认", "左下角"):
            with self.subTest(name):
                self.box.wipe()

                def late(hands):
                    def before(one):
                        if one == name and hands.taps.count(name) == 1:
                            hands.deaf.append(name)
                            hands.slow = hands.clock + work.GLANCES * work.STEP, name
                    hands.before = before
                got = self.go(change=late)
                self.assertTrue(got.ok, got.text)
                self.assertEqual((self.ALL, [], 15), (self.known(), self.hands.oops, len(self.hands.taps)))

    def test_a_frozen_game_is_never_clicked_twice(self):
        """游戏自己会卡住一分多钟，画面停在原来那张，点的那下排着队。这时再点一下，等它醒过来，就点在小屋的锁、「喂食」上了。"""
        for name in ("漏斗", "所有小屋", "确认", "左下角"):
            with self.subTest(name):
                self.box.wipe()
                got = self.go(change=lambda hands: setattr(hands, "stuck", name))
                self.assertEqual((1, name), (self.hands.taps.count(name), self.hands.taps[-1]))
                self.assertEqual((False, "奇波小屋的筛选没清掉，先停下了。已经看完的都记下来了。"), (got.ok, got.text))
                self.assertLess(self.hands.clock, 120)                  # 也不能陪着它干等
                self.assertIn("点左下角的红叉", self.hands.ends)
                self.assertEqual(6, len(self.known()))
                for one in self.hands.waiting:                          # 醒过来了
                    self.hands.press(one)
                self.assertEqual([], self.hands.oops)

    def keys(self, hands, swallow=0, after=lambda: None):
        """换间的键，头 swallow 下游戏没理；每按一下，跟着做 after。"""
        real, left = hands.key, [swallow]

        def key(name, hold=.05):
            if left[0]:
                left[0] -= 1
                hands.sent.append(("key", name))
            else:
                real(name, hold)
            after()
        hands.key = key

    def test_a_key_the_game_swallowed_is_pressed_again(self):
        """2026-12-23 实机：换到第 2 间那一下游戏没理，干等二十多秒就停了。"""
        for lost in (1, 2):
            with self.subTest(lost):
                self.box.wipe()
                got = self.go(change=lambda hands: self.keys(hands, lost))
                self.assertTrue(got.ok, got.text)
                self.assertEqual((self.ALL, 2 + lost, []), (self.known(), self.hands.sent.count(("key", "d")), self.hands.oops))

    def test_a_key_back_to_an_earlier_room_is_pressed_again(self):
        """筛完停在第 3 间，要回第 2 间点开看：往回换的也一样补，补完停在第 2 间，不多换。"""
        got = self.details(3, lambda hands: setattr(hands, "lost_keys", 2))
        self.assertEqual((True, 2, 3), (got.ok, self.hands.box, self.hands.sent.count(("key", "a"))))
        self.assertEqual({1: 11, 2: 12, 3: 13}, self.levels())

    def test_a_dead_key_is_pressed_three_times_at_most(self):
        got = self.go(change=lambda hands: self.keys(hands, 99))
        self.assertEqual((False, 3, 1, []), (got.ok, self.hands.sent.count(("key", "d")), self.hands.box, self.hands.taps))
        self.assertIn("「读第 2 间的格子」没读成", got.text)

    def test_a_slow_key_is_not_pressed_again(self):
        """按了三秒才换过来：还在等，不补。补的那下会多换一间。"""
        def late(hands):
            real, due = hands.picture, []

            def picture():
                if due and hands.clock > due[0]:
                    hands.box, due[:] = hands.box + 1, []
                return real()
            hands.picture = picture
            self.keys(hands, 99, lambda: due.append(hands.clock + 3))
        got = self.go(change=late)
        self.assertTrue(got.ok, got.text)
        self.assertEqual((self.ALL, 2), (self.known(), self.hands.sent.count(("key", "d"))))

    def test_no_second_key_unless_it_is_still_the_same_room(self):
        """画面停住了、换成了筛选面板、有东西盖着、换到了别的间：都不补，照旧停下。"""
        from dataclasses import replace
        real = self.grids.side_effect

        def covered():
            self.grids.side_effect = lambda *a, **kw: replace(got := real(*a, **kw), slots=tuple(replace(one, taken=self.read.BLIND) if one.slot == 15 else one for one in got.slots))
        for name, after in (("停住", lambda hands: hands.waiting.append("d")), ("面板", lambda hands: setattr(hands, "panel", True)),
                            ("盖着", lambda hands: covered()), ("别的间", lambda hands: setattr(hands, "box", 3))):
            with self.subTest(name):
                self.box.wipe()
                self.grids.side_effect = real
                got = self.go(change=lambda hands: self.keys(hands, 99, lambda: after(hands)))
                self.assertEqual((False, 1, []), (got.ok, self.hands.sent.count(("key", "d")), self.hands.oops))
                self.assertIn("第 2 间", got.text)

    def test_the_red_cross_gets_two_more_clicks_at_most(self):
        for lost, ok in ((2, True), (9, False)):
            with self.subTest(lost):
                self.box.wipe()
                got = self.go(change=lambda hands: hands.deaf.extend(["左下角"] * lost))
                self.assertEqual((ok, []), (got.ok, self.hands.oops))
                self.assertEqual(5 if ok else 3, self.hands.taps.count("左下角"))

    def test_a_page_not_recognised_for_a_while_is_looked_at_again(self):
        """2026-12-23 实机：要清筛选时连着十来秒没认出是哪一屏，一下都没点就停了。认不出时不点，多认一轮，认出来了再清。"""
        real, blind = self.read.page_of.side_effect, []

        def page_of(frame, ocr):
            if self.hands.said and self.hands.said[-1] == "清掉筛选" and len(blind) < work.GLANCES + 2:
                blind.append(len(self.hands.taps))
                return None
            return real(frame, ocr)
        self.read.page_of.side_effect = page_of
        got = self.go()
        self.assertTrue(got.ok, got.text)
        self.assertEqual((self.ALL, [], 15, 1), (self.known(), self.hands.oops, len(self.hands.taps), len(set(blind))))

    def test_what_is_already_chosen_is_not_clicked_off(self):
        """面板记得上次选的「所有小屋」：再点一下就取消了。"""
        got = self.go(picked=("所有小屋",))
        self.assertTrue(got.ok, got.text)
        self.assertEqual((self.ALL, 0), (self.known(), self.hands.taps.count("所有小屋")))

    def test_other_conditions_in_the_way(self):
        """还选着别的条件，筛出来的不全：不按「确认」，收起面板，照实说。"""
        got = self.go(picked=("所有小屋", "评分"))
        self.assertNotIn("确认", self.hands.taps)
        self.assertEqual({None}, set(self.known().values()))
        self.assertIn("还选着别的", got.missing[0])
        self.assertEqual((None, False, []), (self.hands.on, self.hands.panel, self.hands.oops))

    def test_what_each_is_doing_comes_from_the_home_list(self):
        """奇波小屋里看不出谁在忙。先看过家园的，照那份名单记；没看过、文件坏了的不耽误看仓库。"""
        work.HOME_FILE.parent.mkdir()
        seats = [[1, 1, 32, ""], [1, 2, None, "解谜小队"], [2, 1, 32, ""]]                # 第 2 间第 1 格现在是空的：那一间挪过了，不信
        old, new = ({"at": "2027-01-15 12:00:00", "home": {"pets": []} | more} for more in ({}, {"seats": seats}))
        for text, want in (("{坏的", {}), (json.dumps(old), {}), (json.dumps(new), {(1, 1): "idle", (1, 2): "puzzle"})):
            work.HOME_FILE.write_text(text, encoding="utf-8")
            self.box.wipe()
            with patch.object(work.logger, "warning"):
                self.assertTrue(self.go().ok)
            self.assertEqual(want, {(p.box, p.slot): p.known("duty") for p in self.box.pets() if p.known("duty")})
        self.assertEqual({1_800_000_000. - 4 * 3600}, {p.cell("duty").at for p in self.box.pets() if p.known("duty")})          # 写的是看家园的时刻，过一天就不算数

    def test_a_closer_look_goes_to_those_it_can_help(self):
        """爱好、工种这几样点开也读不到，每一只都永远缺着：不能因为它们每次从头点开同样那几只。
        认不准是不是同一只的排最前；再是待核对的，看完就知道能不能放；已经有别的理由要留的在后。一样的，没点开过的在前。"""
        def pet(slot, look, doubt="", at=0., group="check"):
            return SimpleNamespace(look=look, group=group, pet=SimpleNamespace(box=1, slot=slot, here=True, doubt=doubt, cell=lambda name: SimpleNamespace(at=at)))
        rows = [pet(1, ("hobby", "labour", "talents", "duty", "trained")), pet(6, ("factors",), group="keep"), pet(2, ("potentials", "hobby"), at=50.), pet(3, ("factors",)),
                pet(4, ("species",), doubt="像两只", group="keep"), pet(5, ("level",), at=20.)]
        asked, real = [], self.read.plan_walk.side_effect
        self.read.plan_walk.side_effect = lambda grid, done=(), look=(): asked.append(look) or ([] if look else real(grid))
        self.hands = House({n: {1: self.one(5000 + n)} for n in (1, 2, 3)})
        with patch("src.kibo.petbox.rules.sort_out", return_value=rows):
            work.begin("warehouse_read", self.hands, {"details": 3})
        self.assertEqual([(1, 4), (1, 3), (1, 5)], asked[-1])


class Rider(FakeHands):
    """骑着坐骑的人。按下降键降一截，drops 截才到地上；按坐骑键下来，还在天上就按是摔下来。"""

    def __init__(self, drops=0, stuck=False, blur=0):
        super().__init__()
        self.drops, self.stuck, self.blur, self.mounted, self.fell = drops, stuck, blur, True, False

    def look(self):
        words = ("退出骑乘", "提升高度", "降低高度") if self.drops else ("退出骑乘", "起飞双击")
        if self.blur and self.sent:                 # 按过一下以后，有几眼右边的字看不清
            self.blur -= 1
            words = ()
        return Look(tuple(Word(text, .9, .6 + .05 * k) for k, text in enumerate(words)), minimap=True, mounted=True) if self.mounted else world()

    def key(self, name, hold=.05):
        super().key(name, hold)
        if name == "ctrl":
            self.drops = max(0, self.drops - 1)
        elif name == "t" and not self.stuck:
            self.mounted, self.fell = False, self.drops > 0


class FightTests(unittest.TestCase):
    """打眼前这一群：开头把不该打的都挡在前面，打的那一段交给 battle/play.py，最后说清楚打成什么样。"""

    def setUp(self):
        from src.kibo.battle import play
        self.play, self.went, self.made = play, [], []
        stack = self.enterContext(ExitStack())
        self.walk = patch.object(work, "go", lambda hands, need: self.went.append(need))
        self.walk.start()
        self.addCleanup(self.walk.stop)
        self.here = SimpleNamespace(fix=True, region="xysg", x=1000., y=1000., m_per_px=.5)
        from src.kibo.map_service import MapService
        self.kept = None                                                   # 最后认准在哪、过了几秒，见 MapService.lately
        service = SimpleNamespace(state=lambda: self.here, lately=lambda seconds: self.kept if self.kept and self.kept[1] <= seconds else None, special_kibo_at=0., by_float=False, _ring_far=False, clock=lambda: 1e9, beside=lambda: MapService.beside(service))
        stack.enter_context(patch("src.kibo.map_service.MapService.ensure_running", return_value=service))
        stack.enter_context(patch("src.kibo.map_service.MapService.running", return_value=service))
        self.service, self.bosses = service, [(3000., 1000.)]
        stack.enter_context(patch("src.kibo.susu.load", return_value="点位"))
        stack.enter_context(patch("src.kibo.sweep_store.region_index", side_effect=lambda data, region: SimpleNamespace(
            points=[SimpleNamespace(category="地区首领", x=x, y=y) for x, y in self.bosses] + [SimpleNamespace(category="奇波", x=1000., y=1000.)])))
        self.marks = []
        stack.enter_context(patch("src.kibo.kibo_marks.KiboMarks.shared", return_value=SimpleNamespace(clock=lambda: 5000., marks=lambda region: self.marks)))
        self.levels = []
        stack.enter_context(patch("src.kibo.battle.roster.load", side_effect=lambda facts: SimpleNamespace(
            characters=[SimpleNamespace(level=level) for level in self.levels])))
        stack.enter_context(patch("src.kibo.battle.data.load", return_value=None))
        stack.enter_context(patch.object(work, "TERRITORY", Path("没有这个文件")))
        self.end = play.End("won", play.SAID["won"], 41.3, 3, (), 58, 96, "某处")
        stack.enter_context(patch.object(play, "Diary", Mock(return_value="记录")))
        stack.enter_context(patch.object(play, "Lookout", side_effect=lambda told: SimpleNamespace(told=told)))
        stack.enter_context(patch.object(play, "Play", side_effect=lambda port, team, **more: self.made.append((port, dict(more, team=team))) or SimpleNamespace(run=lambda: self.end)))

    def hands(self, *looks, who=None):
        hands = who or FakeHands(*(looks or (world(),)))
        hands.quick = Mock(return_value=self.enterContextQuietly())
        return hands

    @staticmethod
    def enterContextQuietly():
        port = Mock(name="快手")
        port.__enter__, port.__exit__ = Mock(return_value=port), Mock(return_value=None)
        return port

    def fight(self, *looks, hands=None, **options):
        self.used = hands or self.hands(*looks)
        return work.begin("fight", self.used, options)

    def test_it_is_on_the_list(self):
        kind = work.KINDS["fight"]
        self.assertEqual(("打眼前这一群", True, ("minutes",)), (kind.title, kind.changes, kind.options))

    def test_only_icons_during_fight(self):
        from src.kibo.kibo_marks import KiboMarks
        store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json")
        screen = SimpleNamespace(held=0)
        for _ in range(2):
            store.observe("xysg", 1000., 1000., True, source="只有画面标记", radius=30.)
        during = []

        def run():
            during.append(screen.held)
            return self.end

        with (patch.dict("sys.modules", apmap_app=SimpleNamespace(kibo_screen=screen)),
              patch.object(KiboMarks, "shared", return_value=store),
              patch.object(self.play, "Play", return_value=SimpleNamespace(run=run))):
            self.assertFalse(work.special_near(self.service))
            self.assertTrue(self.fight().ok)
        self.assertEqual([1], during)
        self.assertEqual(0, screen.held)

    def test_goes_to_the_world_then_fights_and_tells_how_it_went(self):
        got = self.fight(minutes=5)
        self.assertTrue(got.ok, got.text)
        self.assertEqual([(*s.WORLD, "battle")], self.went)
        (port, more), = self.made
        self.assertIs(port, self.used.quick.return_value)
        self.assertEqual(5., more["minutes"])
        self.assertIsNone(more["level"])
        self.assertEqual(3, len(more["team"]))
        for one in more["team"]:                            # 一放好几秒收不回来，过场里也看不到特殊奇波。实机看清楚了再放开
            self.assertFalse({"ultimate", "coop"} & {*one.moves, *one.order}, one.order)
            self.assertLessEqual({"attack", "skill", "command_kibo", "counter", "dodge_forward"}, set(one.moves))
        for words in ("41 秒", "大约打倒 3 只", "估", "没有人倒下"):
            self.assertIn(words, got.text)
        self.assertEqual(("won", 3), (got.value["why"], got.value["kills"]))
        self.assertEqual(["release"], self.used.sent)

    def test_minutes_stay_within_reason(self):
        for given, used in ((3, 3.), (0, .5), (600, 30.), ("2", 2.)):
            self.made.clear()
            self.fight(minutes=given)
            self.assertEqual(used, self.made[0][1]["minutes"])

    def test_special_kibo_is_a_good_ending_and_the_rest_are_told_as_they_are(self):
        self.end = self.play.End("special", self.play.SAID["special"], 12., 1, (2,), 9, 80)
        got = self.fight()
        self.assertTrue(got.ok)
        self.assertIn("特殊奇波", got.text)
        self.assertIn("2 号位", got.text)
        self.end = self.play.End("stuck", self.play.SAID["stuck"])
        got = self.fight()
        self.assertEqual((False, self.play.SAID["stuck"]), (got.ok, got.text), "一下都没打，就不说打了多久")

    def test_nobody_to_press_the_keys_means_nothing_is_touched(self):
        hands = self.hands()
        hands.quick.side_effect = work.Halted("自动战斗只在后台桌面里打。")
        got = self.fight(hands=hands)
        self.assertEqual((False, ["release"], [], []), (got.ok, hands.sent, self.went, self.made))

    def test_gets_off_the_mount_and_makes_sure(self):
        rider = Rider()
        self.assertTrue(self.fight(hands=self.hands(who=rider)).ok)
        self.assertEqual(([("key", "t"), "release"], False), (rider.sent, rider.mounted))
        self.assertEqual(1, len(self.made))

    def test_in_the_air_it_comes_all_the_way_down_first(self):
        """人在四十米高的地方按坐骑键，会掉下去。先降到地上再下。"""
        rider = Rider(drops=3)
        self.assertTrue(self.fight(hands=self.hands(who=rider)).ok)
        self.assertEqual([("key", "ctrl")] * 3 + [("key", "t"), "release"], rider.sent)
        self.assertFalse(rider.fell)
        rider = Rider(drops=2, blur=5)
        self.assertTrue(self.fight(hands=self.hands(who=rider)).ok)
        self.assertFalse(rider.fell, "看不出落没落地，就接着看，不能当成落地了")
        rider = Rider(drops=2, blur=999)
        self.assertFalse(self.fight(hands=self.hands(who=rider)).ok)
        self.assertNotIn(("key", "t"), rider.sent)

    def test_the_words_are_enough_to_tell_it_is_on_foot(self):
        """跟着的奇波挡住技能栏，键帽认不出来，可是右边的字写着步行：不用干等。"""
        unsure = Look(world().words, minimap=True, mounted=None)
        self.assertEqual("world_walk", recognise(unsure).scene)
        self.assertTrue(self.fight(unsure).ok)

    def test_a_mount_that_only_flies_is_left_after_enough_descents(self):
        """只会飞的坐骑落了地也写着「提升高度」。降够了就下来：真还悬着的，掉下去也不掉血（主人 2026-12-24）。"""
        rider = Rider(drops=99)
        got = self.fight(hands=self.hands(who=rider))
        self.assertTrue(got.ok)
        self.assertEqual([("key", "ctrl")] * work.DROPS + [("key", "t")], [row for row in rider.sent if row[0] == "key"][:work.DROPS + 1])

    def test_a_mount_that_stays_under_you_stops_it(self):
        rider = Rider(stuck=True)
        got = self.fight(hands=self.hands(who=rider))
        self.assertFalse(got.ok)
        self.assertIn("坐骑", got.text)
        self.assertEqual(([("key", "t")] * 2 + ["release"], []), (rider.sent, self.made))

    def test_nothing_is_pressed_before_the_place_is_known_to_be_fine(self):
        """骑着飞过首领上空时点了它：先查清楚再下坐骑，不能把人放进首领的领地里才说不打。"""
        for wrong in (dict(bosses=[(1100., 1000.)]), dict(fix=False)):
            self.bosses, self.here.fix = wrong.get("bosses", []), wrong.get("fix", True)
            rider = Rider(drops=2)
            with self.subTest(wrong):
                self.assertFalse(self.fight(hands=self.hands(who=rider)).ok)
                self.assertEqual((["release"], True), (rider.sent, rider.mounted))

    def test_a_special_seen_here_a_moment_ago_means_no_fight(self):
        """定位线程只在头一回看到时提醒。提醒过了、图标这会儿又被挡住，也不能当没有。"""
        for far, ago, fights in ((150, 20, False), (190, 20, False), (210, 20, True), (150, 90, True)):      # 一像素半米
            self.marks, self.made[:] = [dict(x=1000. + far, y=1000., last=5000. - ago)], []
            got = self.fight()
            self.assertEqual((True, fights), (got.ok, bool(self.made)), (far, ago))
            self.assertEqual("won" if fights else "special", got.value["why"])
        rider = Rider(drops=2)
        self.marks = [dict(x=1150., y=1000., last=4980.)]
        self.assertEqual("special", self.fight(hands=self.hands(who=rider)).value["why"])
        self.assertEqual(["release"], rider.sent, "先查清楚再下坐骑")

    def test_losing_the_place_does_not_turn_it_into_a_bug(self):
        """查完首领，定位刚好丢了：一分钟里看准过特殊奇波，就当它在附近，别说成软件出了错。"""
        seen = []

        def state():
            seen.append(1)
            return self.here if len(seen) == 1 else SimpleNamespace(fix=False, region=None, x=None, y=None, m_per_px=None)
        self.service.state = state
        self.marks = [dict(x=1150., y=1000., last=4980.)]
        self.assertEqual("special", self.fight().value["why"])

    def test_a_bug_in_the_middle_still_gets_an_answer(self):
        import cv2
        for error in (RuntimeError("出错"), ZeroDivisionError("出错"), cv2.error("出错")):
            with patch.object(self.play, "Play", side_effect=error), patch("logging.Logger.exception"):
                got = self.fight()
            self.assertFalse(got.ok)
            self.assertIn("软件出了错", got.text)

    def test_already_fighting_is_not_a_reason_to_run(self):
        """站在一群奇波中间，它们先动了手：不用先脱战再回来。"""
        fighting = Look((Word("星结奇波", .9, .5), Word("动作表情", .9, .55), Word("唤回奇波", .9, .6)), minimap=True, mounted=False)
        self.assertEqual("battle", recognise(fighting).scene)
        self.walk.stop()                    # 用真的走路：第一眼就在打，或者走到一半才打起来，都不能叫用户先脱战
        for looks in ((fighting,), (world(), fighting)):
            got = self.fight(*looks)
            self.assertTrue(got.ok, got.text)
            self.assertEqual(["release"], self.used.sent)

    def test_boss_grounds_are_off_limits(self):
        self.bosses = [(1100., 1000.)]                                     # 50 米，默认要离 60 米
        got = self.fight()
        self.assertEqual((False, []), (got.ok, self.made))
        self.assertIn("首领", got.text)
        self.bosses = [(1140., 1000.)]
        self.assertTrue(self.fight().ok)
        warned = Look((*world().words, Word("已进入某某的领地", .5, .13)), minimap=True, mounted=False)
        self.assertIn("领地", self.fight(warned).text)

    def test_not_knowing_where_you_are_is_not_the_same_as_safe(self):
        self.here.fix = False
        got = self.fight()
        self.assertEqual((False, []), (got.ok, self.made))
        self.assertIn("地图", got.text)

    def test_the_place_was_lost_a_moment_ago(self):
        """刚停下、这一会儿认不出位置：几秒前认准过的照样拿来问首领，这几秒里可能走开的也算在里面。太久的、离首领不够远的，照旧不打。"""
        self.here.fix = False
        for age, boss, good in ((2., 1400., True), (2., 1170., False), (6., 1400., False)):
            self.bosses = [(boss, 1000.)]
            self.made.clear()
            self.kept = SimpleNamespace(**vars(self.here)), age
            with self.subTest(age=age, boss=boss):
                self.assertEqual(good, self.fight().ok)

    def test_the_time_it_waited_counts_too(self):
        """先等的那两眼里人也还能走开：算可能差几米照用的那一刻，不照头一眼。"""
        from src.kibo.map_service import MapService
        self.here.fix, self.bosses = False, [(3000., 1000.)]
        self.kept = SimpleNamespace(**vars(self.here)), 2.
        hands = FakeHands(world())
        _, slack = work.clear_of_bosses(hands, world())
        self.assertGreater(hands.clock, 0.)
        self.assertAlmostEqual(work.KEPT_MPS * (2. + hands.clock), slack)
        self.bosses = [(1000. + 2. * (60. + work.KEPT_MPS * 2. + 1.), 1000.)]              # 照头一眼刚好够不着，再等这一会儿就够得着了
        with self.assertRaises(work.Halted):
            work.clear_of_bosses(FakeHands(world()), world())

    def test_other_servers_are_left_alone(self):
        got = self.fight(Look(world().words, minimap=True, mounted=False, lang="ja"))
        self.assertEqual((False, []), (got.ok, self.made))

    def test_not_known_yet_waits_instead_of_calling_it_foreign(self):
        blank = Look(minimap=True, mounted=False, lang="")
        self.assertTrue(self.fight(blank, blank, world()).ok, "多看两眼就认出来了")
        self.made.clear()
        got = self.fight(blank)
        self.assertEqual((False, []), (got.ok, self.made))
        self.assertIn("还没认出", got.text)

    def test_team_level_is_a_guess_from_the_three_best(self):
        self.levels = [80, None, 41, 60, 55]
        self.fight()
        self.assertEqual(55, self.made[0][1]["level"])
        self.levels = [80, 60]
        self.fight()
        self.assertIsNone(self.made[1][1]["level"], "不够三个人，不猜")

    def test_map_thread_seeing_a_special_kibo_counts_too(self):
        self.fight()
        told = self.made[0][1]["lookout"].told
        self.assertFalse(told())
        self.service.special_kibo_at = 1e9 - 3
        self.assertTrue(told())
        self.service.special_kibo_at = 1e9 - 60
        self.assertFalse(told())


if __name__ == "__main__":
    unittest.main()
