"""全队倒下的那一屏：怎么认、该不该点「复苏」、点了怎么走回大世界、跑图捡蛋捡宝箱怎么接着来（docs/spec/hunt.md「全队倒下，自己复苏」）。

字和位置照 2026-12-31 实机真图抄的（tests.test_pages.REAL）。不连接游戏。
"""
import logging
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo.channel import pages as p
from src.kibo.channel import scenes as s
from src.kibo.game_launcher import LaunchPaused
from src.tasks import KiboRouteTask as route_task
from src.tasks.KiboRouteTask import KiboRouteTask
from tests.test_navigate import Game
from tests.test_pages import REAL, WALK, look, real, world

ROWS = {row[0]: row for row in REAL["全队倒下"][2]}
TITLE, SAYS, BUTTON = (ROWS[name] for name in ("CHALLENGE FAILED", s.FALLEN_SAYS, "复苏"))
WAYS = [ROWS[name] for name in s.FALLEN_WAYS]
SPOT = BUTTON[1], BUTTON[2], "复苏"


class SeeingTests(unittest.TestCase):
    def test_the_real_screen(self):
        seen = p.recognise(real("全队倒下"))
        self.assertEqual(("defeated", .9), (seen.scene, seen.sure))
        self.assertEqual((SPOT, ""), p.stand_up(real("全队倒下")))

    def test_read_a_little_wrong(self):
        """标题错几个字母、拆成两块、那句淡字认错两个或者没认出来：照样认得、照样点。"""
        for title in ((TITLE,), (("CHALLENGE", .43, .28), ("FAILED", .60, .28)), (("CHALLENCE FAlLED", .5, .28),), (("CHALLENGEFAILED", .5, .28),), (("BATTLE FAILED", .5, .28),)):
            for says in ((SAYS, *WAYS), (("通过以下途经提开队伍实力", .5, .41),), WAYS[:3]):
                with self.subTest(title=title, says=says):
                    seen = look(*title, *says, BUTTON)
                    self.assertEqual("defeated", p.recognise(seen).scene)
                    self.assertEqual((SPOT, ""), p.stand_up(seen))

    def test_two_of_three_is_enough_to_know_but_not_to_press(self):
        for rows in ((TITLE, SAYS), (TITLE, BUTTON), (SAYS, *WAYS, BUTTON)):
            with self.subTest(rows):
                self.assertEqual("defeated", p.recognise(look(*rows)).scene)
                self.assertIsNone(p.stand_up(look(*rows))[0])

    def test_other_screens_are_not_it(self):
        for name in REAL:
            if name != "全队倒下":
                with self.subTest(name):
                    self.assertNotEqual("defeated", p.recognise(real(name)).scene)
                    self.assertIsNone(p.stand_up(real(name))[0])
        self.assertEqual("world_walk", p.recognise(world(*WALK, ("无敌的星临者倒下了", .5, .2))).scene, "站起来以后弹的那行成就，不挡事")

    def test_the_older_word(self):
        """只写着「复活」的照旧认得出是倒下了；和这一屏不一样的，不点。"""
        self.assertEqual("defeated", p.recognise(look("复活")).scene)
        self.assertIsNone(p.stand_up(look(("复活", .5, .74)))[0])
        self.assertEqual("复活", p.stand_up(look(TITLE, SAYS, ("复活", .492, .741)))[0][2])

    def test_anything_else_beside_the_button(self):
        """旁边写着数字、道具名、价钱，或者还有别的按钮：一下都不点，说为什么。"""
        for more, why in ((("x1", .55, .74), "旁边"), (("3", .47, .80), "旁边"), (("复活币", .60, .74), "旁边"), (("消耗1个", .49, .70), "旁边"), (("99", .3, .66), "旁边"),
                          (("6元", .55, .74), "花钱"), (("购买", .55, .74), "花钱"), (("返回", .9, .05), "返回"), (("取消", .3, .5), "取消"), (("复苏", .60, .74), "不止一个")):
            with self.subTest(more):
                spot, said = p.stand_up(real("全队倒下", more))
                self.assertIsNone(spot)
                self.assertIn(why, said)
        self.assertEqual(SPOT, p.stand_up(real("全队倒下", ("UID 123456789", .08, .98), ("46ms", .15, .98)))[0], "左下角的编号不算")
        self.assertEqual(SPOT, p.stand_up(real("全队倒下", ("v", .56, .75)))[0], "按钮上的闪光读成一个字母，不算")

    def test_one_strange_word_anywhere(self):
        """约定是「和见过的那一屏有一点不一样就不点」：不管写在哪里，多出一个没见过的字就不点，说多了哪个字。框上的按钮没读出来的也一样。"""
        for more in (("是否使用复活道具？", .5, .5), ("是否使用祖灵之雨x1？", .5, .5), ("剩余复苏次数：2", .5, .62), ("剩余复苏次数：2", .5, .95), ("离开副本", .06, .05),
                     ("结算退出", .5, .95), ("点击空白处关闭", .5, .95), ("网络超时", .5, .5), ("服务器即将维护，请尽快下线", .5, .5), ("重新挑战本关", .9, .95),
                     ("10", .5, .60), ("x1", .5, .5), ("Skip", .9, .05), ("没见过的字", None, None), ("复苏币", .08, .98), ("再CHALLENGEFAILED", .5, .5)):
            for facts in ({}, dict(minimap=True)):           # 糊掉的小地图偶尔还认得出来：那时候左边任务那一栏的字不参与认画面，可照样要看
                with self.subTest(more, **facts):
                    spot, said = p.stand_up(real("全队倒下", more, **facts))
                    self.assertIsNone(spot)
                    self.assertIn(more[0][:12], said)
        for fine in (("v", .56, .75), ("il", .3, .5), ("—", .5, .53), ("ctimuog", .5, .325), ("角色等紫", .32, .598)):
            with self.subTest(fine):
                self.assertEqual(SPOT, p.stand_up(real("全队倒下", fine))[0], "读出来的零碎笔画不算")

    def test_what_the_reader_really_says(self):
        """真图缩放、调亮调暗以后识字库真读出来的：四个图标两边的小箭头会读成一个字，标题会带上括号。这些不算多出来的字；别处的一个数字还是不点。"""
        for title, *arrows in (("CHALLENGE)FAILEJ", ("L", .293, .528), ("L", .664, .528)), ("CHALLENGE)FAILED", ("2", .292, .528)), ("CHALLENGE)FAILEL", ("人", .664, .527)),
                               ("CHALLENGEFAILE]", ("2", .719, .53))):
            with self.subTest(title, arrows=arrows):
                seen = look((title, .49, .28), SAYS, *WAYS, BUTTON, *arrows)
                self.assertEqual(("defeated", (SPOT, "")), (p.recognise(seen).scene, p.stand_up(seen)))
        for more in (("2", .5, .528), ("2", .292, .60), ("x2", .292, .528), ("2个", .664, .528)):
            with self.subTest(more):
                self.assertIsNone(p.stand_up(real("全队倒下", more))[0])

    def test_the_button_must_be_where_it_was(self):
        for at in ((.2, .74), (.49, .5), (None, None)):
            with self.subTest(at):
                self.assertIsNone(p.stand_up(look(TITLE, SAYS, *WAYS, ("复苏", *at)))[0])


class WalkingTests(unittest.TestCase):
    def test_one_press_and_back_in_the_world(self):
        game = Game("defeated")
        result = game.nav(trust=(), gates=()).ensure("world")
        self.assertTrue(result.ok, result.message)
        self.assertEqual([("defeated", "复苏")], game.sent)
        self.assertLess(game.at, 12.)

    def test_a_second_try_and_then_the_end(self):
        game = Game("defeated", {("defeated", "复苏"): None})
        result = game.nav(trust=()).ensure("world")
        self.assertEqual((False, ["复苏"] * 2), (result.ok, game.keys))
        self.assertGreater(game.at, 40., "每一下都等满二十秒")
        self.assertIn("2 次「复苏」", result.message)
        self.assertIn("请自己点", result.message)

    def test_the_first_press_was_swallowed(self):
        game = Game("defeated", {("defeated", "复苏"): None})
        game.goto("defeated", 0.)
        real_act = game.act

        def act(what):
            got = real_act(what)
            game.moves["defeated", "复苏"] = "blank", 3., "world_walk"
            return got
        game.act = act
        self.assertTrue(game.nav(trust=()).ensure("world").ok)
        self.assertEqual(["复苏"] * 2, game.keys)

    def test_it_would_cost_something(self):
        for more, why in ((("x1", .55, .74), "怕是要花东西"), (("复活币", .60, .74), "怕是要花东西")):
            game = Game(real("全队倒下", more))
            result = game.nav().ensure("world")
            with self.subTest(more):
                self.assertEqual((False, []), (result.ok, game.keys))
                self.assertIn(why, result.message)
                self.assertTrue(result.message.endswith("再点继续。"))

    def test_abroad_and_without_consent_nothing_is_pressed(self):
        for game, more in ((Game(real("全队倒下", lang="zh-TW")), {}), (Game(real("全队倒下", lang="ja")), {}), (Game("defeated"), dict(consent=False))):
            self.assertFalse(game.nav(**more).ensure("world").ok)
            self.assertEqual([], game.keys)


class OtherTasksTests(unittest.TestCase):
    """跑图、捡蛋、捡宝箱：传送没成的时候看一眼，是这一屏就站起来，手上这一步从头来。"""

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def task(self, scene="defeated", **more):
        task = NS(_child=object(), executor=NS(check_enabled=lambda **k: None), _world_hud=lambda frame: scene == "world_walk", ocr=lambda **k: ["字"], logger=logging.getLogger("t"),
                  said=[], back=[], hunt=None)
        task.log_info = lambda text, notify=False: task.said.append((text, notify))
        task._restore_game = lambda **k: task.back.append("走回去")
        vars(task).update(more)
        self.enterContext(patch.object(KiboRouteTask, "_fresh_look", lambda one: None))
        self.enterContext(patch("src.kibo.map_service.newest", lambda executor: "最后那张"))
        self.enterContext(patch("src.tasks.AIControlTask.look_at", lambda one, frame, boxes: real("全队倒下") if scene == "defeated" else real("背包")))
        return task

    def test_it_gets_up(self):
        task = self.task()
        self.assertTrue(KiboRouteTask._stand_up(task))
        self.assertEqual((["走回去"], True), (task.back, task.said[0][1]))

    def test_other_pages_and_the_world_are_left_alone(self):
        for scene in ("bag", "world_walk"):
            task = self.task(scene)
            self.assertFalse(KiboRouteTask._stand_up(task))
            self.assertEqual(([], []), (task.back, task.said))

    def test_farming_minds_itself(self):
        task = self.task(hunt=object())
        self.assertFalse(KiboRouteTask._stand_up(task))

    def test_on_his_own_desktop(self):
        for took, walked in ((True, ["自己的桌面"]), (False, [])):
            task = self.task(_child=None, _took_over=took)
            with patch.object(KiboRouteTask, "_walk_out", lambda one: task.back.append("自己的桌面")):
                self.assertEqual(took, KiboRouteTask._stand_up(task))
            self.assertEqual(walked, task.back)

    def test_he_pauses_on_his_own_desktop(self):
        """自己的桌面上，正在点「复苏」、等回大世界的时候他按了暂停：等他继续，再从头来。不是整趟结束。点了停止的照停。"""
        from src.tasks.hunt_hands import PAUSED
        for stops in (False, True):
            tries, naps = [], []
            task = self.task(_child=None, _took_over=True, paused=False)
            task.executor.blocked_by_pause = lambda: False

            def walk(one, task=task, tries=tries):
                tries.append(1)
                if len(tries) == 1:
                    task.paused = True
                    raise LaunchPaused(PAUSED)

            def nap(seconds, task=task, naps=naps, stops=stops):
                naps.append(seconds)
                if len(naps) == 3:
                    task.paused = False
                    if stops:
                        task._stall = NS(fired=False, stopped=True)
            with self.subTest(stops=stops), patch.object(KiboRouteTask, "_walk_out", walk), patch.object(route_task.time, "sleep", nap):
                if stops:
                    self.assertRaises(LaunchPaused, KiboRouteTask._stand_up, task)
                else:
                    self.assertTrue(KiboRouteTask._stand_up(task))
                self.assertEqual((1 if stops else 2, 3, 1), (len(tries), len(naps), len(task._fell_at)), "停着的时候一下都不动；同一回倒下只数一次")

    def test_a_real_failure_still_ends_it(self):
        task = self.task(_child=None, _took_over=True, paused=False)
        task.executor.blocked_by_pause = lambda: False
        with patch.object(KiboRouteTask, "_walk_out", Mock(side_effect=LaunchPaused("点了 2 次「复苏」都没有反应"))) as walk:
            self.assertRaisesRegex(LaunchPaused, "没有反应", KiboRouteTask._stand_up, task)
        self.assertEqual(1, walk.call_count)

    def test_a_new_run_counts_from_zero(self):
        """上一趟倒下三回停下的，他换了强的队伍再开：从头数，不是倒一回就又停。"""
        task = Mock(spec=KiboRouteTask)
        vars(task).update(_fell_at=[time.monotonic()] * 2, config={}, _feedback_sessions={})
        seen = []
        with patch("src.kibo.stall_watch.StallWatch"), patch.object(KiboRouteTask, "_mind_pause", lambda one: lambda: None), patch.object(KiboRouteTask, "_stand", lambda *a, **k: None), \
                patch.object(route_task.scan_auto, "settle", lambda: None), patch.object(KiboRouteTask, "_run_route", lambda one: seen.append(list(one._fell_at))):
            KiboRouteTask._run_watched(task)
        self.assertEqual([[]], seen)

    def test_the_third_time_in_an_hour_is_the_end(self):
        task = self.task()
        for _ in range(route_task.FELL_MOST - 1):
            self.assertTrue(KiboRouteTask._stand_up(task))
        with self.assertRaisesRegex(LaunchPaused, "3 回"):
            KiboRouteTask._stand_up(task)
        self.assertEqual(2, len(task.back))
        task._fell_at = [time.monotonic() - route_task.FELL_WITHIN_S - 1.] * 2
        self.assertTrue(KiboRouteTask._stand_up(task))

    def test_a_look_that_fails_is_a_no(self):
        task = self.task(ocr=Mock(side_effect=ValueError))
        self.assertFalse(KiboRouteTask._stand_up(task))

    def test_the_transfer_starts_over(self):
        """传送没成、是因为倒下了：站起来以后这一程从头再来一次，不算失败。"""
        tries, up = [], [True]
        task = self.task()

        def go(route, state, **options):
            tries.append(1)
            if len(tries) == 1:
                raise RuntimeError("没认出地图")
            return "到了"
        task._teleport_to_start = go
        with patch.object(KiboRouteTask, "_mind_box", lambda one: False), patch.object(KiboRouteTask, "_stand", lambda *a: None), \
                patch.object(KiboRouteTask, "_stand_up", lambda one: up.pop()):
            self.assertEqual("到了", KiboRouteTask._transfer(task, None, None))
        self.assertEqual((2, 0), (len(tries), task._transfer_failures))


if __name__ == "__main__":
    unittest.main()
