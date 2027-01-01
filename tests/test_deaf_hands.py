"""后台桌面里的游戏画面在动、按键一下都不理（docs/spec/standstill.md「不理按键」）：认得出来，请它接一回，不成就停下说清楚。

照玩家 2026-12-30 的日志演：大卡一阵以后，地图键按了 80 下都没开，软件怪了二十分钟的地形和传送。不开游戏，不按真键。
"""
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from ok import BaseTask

import src.kibo.map_service  # noqa: F401  把 bsm 的位置加进搜索路径
from src.kibo import plain_words, standing
from src.kibo.camera_agent import ChildInputError, ChildInputLost
from src.tasks import deaf_hands, KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask, LaunchPaused, _check_route_active
from src.ui.ui_state import _spoken
from tests import test_chain_run, test_chest_round, test_egg_round, test_goto_hands, test_hunt_hands, test_run_summary, test_ui_state
from tests.test_standing import Clock, Service

SEEN = {"ok": True, "front": "game", "hung": False, "enabled": True, "focus": False, "keys": ["alt"], "left": True, "back": True}


class Game:
    """假的游戏。hears：理哪几样（map 地图键、turn 转镜头、walk 走路）；cures：接一回以后又理了，是数的，过这么多秒大地图才开，这中间镜头、走路都不理；
    opens：第几秒大地图自己开（按键攒着，卡完才进去）；
    stalls：[(第几秒, 卡几秒)]，卡着的时候一张画面都没有；dim：景物认不出来；fix：定位认不认得出。"""

    def __init__(self, hears=(), cures=False, opens=None, stalls=(), dim=False, fix=True, page="unknown", queued=False):
        self.clock, self.hears, self.cures, self.opens, self.stalls = Clock(), set(hears), cures, opens, list(stalls)
        self.dim, self.fix, self.page, self.queued = dim, fix, page, queued
        self.turned = self.walked = 0.
        self.map, self.world, self.sent, self.shots, self.lines = False, True, [], [], []
        self.reply = dict(SEEN)

    def shoot(self):
        self.clock.sleep(.4)
        for begin, long in self.stalls:
            if begin <= self.clock.now < begin + long:
                self.clock.now = begin + long
        if self.opens is not None and self.clock.now >= self.opens:
            self.map = True
        frame = np.zeros((9, 16, 3), np.uint8)
        frame[0, 0, 0] = int(self.turned) % 250
        return frame

    def turn(self, px, **_):
        self.sent.append(("turn", self.clock.now))
        self.turned += px * ("turn" in self.hears)

    def tap(self, key, seconds, **_):
        self.sent.append((key, self.clock.now))
        self.clock.sleep(seconds)
        if key == "m" and "map" in self.hears:
            self.map = not self.map
        self.walked += {"w": 4., "s": -4.}.get(key, 0.) * ("walk" in self.hears)

    def call(self, cmd, **more):
        self.sent.append((cmd, self.clock.now))
        if cmd == "wake":
            self.asked = more
            if isinstance(self.reply, Exception):
                raise self.reply
            if self.cures is not True and self.cures:
                self.opens = self.clock.now + self.cures
            elif self.cures:
                self.hears = {"map", "turn", "walk"}
                self.map = self.queued
            return self.reply
        return {"ok": True}

    def count(self, what):
        return sum(name == what for name, _ in self.sent)


class DeafTests(unittest.TestCase):
    def play(self, *, own=False, **how):
        game = self.game = Game(**how)
        self.service = Service()
        for patch in (mock.patch.object(module, "time", game.clock), mock.patch.object(deaf_hands, "time", game.clock),
                      mock.patch("src.kibo.map_service.MapService.instance", lambda: self.service),
                      mock.patch.object(BaseTask, "next_frame", lambda task: game.shoot()),
                      mock.patch.object(deaf_hands.camera_rate, "see", lambda frame: int(frame[0, 0, 0])),
                      mock.patch.object(deaf_hands, "_moved", lambda a, b: None if game.dim else a != b),
                      mock.patch.object(deaf_hands, "save_shot", lambda frame: game.shots.append(game.clock.now)),
                      mock.patch.object(deaf_hands, "_page", lambda task, frame: game.page),
                      mock.patch("ok.child_session.win_api.child_session_id", lambda: 3),
                      mock.patch.object(module.pc_look, "in_front", lambda: "AzurPromilia.exe"), mock.patch.object(module.pc_look, "higher", lambda window: False)):
            self.enterContext(patch)
        task = self.task = KiboRouteTask.__new__(KiboRouteTask)
        vars(task).update(_child=None if own else SimpleNamespace(call=game.call, lost=False), _took_over=True, config={"前进键": "w"}, _pressed={"w"}, _holding=True,
                          logger=mock.Mock(info=game.lines.append), log_info=lambda text, **_: game.lines.append(text), info_set=mock.Mock(),
                          _pixels=game.turn, _tap=game.tap, sleep=game.clock.sleep, _require_front=lambda: None,
                          _world_hud=lambda frame: game.world and not game.map, _map_title_visible=lambda frame=None: (frame is not None or game.shoot() is not None) and game.map, _loading_screen=lambda frame: False)
        if own:
            self.enterContext(mock.patch.object(KiboRouteTask, "_glance", lambda task, seconds: game.shoot()))
        self.state = lambda: SimpleNamespace(located=game.fix, region="xysg", x=100. + game.walked, y=100., m_per_px=1., mounted=False)
        return game

    def round(self, seconds=27.):
        """大地图键按满一轮（三下，每下看八眼）都没开，和 _teleport 一样来问。"""
        began = self.game.clock.now
        while self.game.clock.now < began + seconds:
            self.task.next_frame()
        self.began = began
        with mock.patch("bsm.calibrate.detect_minimap", return_value=None):
            return deaf_hands.settle(self.task, self.state, began)

    def since(self):
        return self.game.clock.now - self.began

    # ---- 认得出来 ----

    def test_the_player_of_1230(self):
        """什么都不理，接了也没用：一分多钟认出来，接过一回再等一分多钟，就停下，不用等二十分钟。"""
        game = self.play()
        with self.assertRaises(LaunchPaused) as stopped:
            self.round()
        self.assertEqual(deaf_hands.DEAF, str(stopped.exception))
        self.assertTrue(deaf_hands.LATE_S <= next(at for name, at in game.sent if name == "wake") - self.began <= 100.)
        self.assertTrue(2 * deaf_hands.LATE_S <= self.since() <= 190., self.since())
        self.assertEqual((1, 1, 1), (game.count("wake"), game.count("m"), len(game.shots)), "接一回，再按一次地图，留一张图")
        self.assertNotIn("click", [name for name, _ in game.sent])
        self.assertEqual(dict(session=3), game.asked, "只许在后台桌面里做，助手要核对")
        with self.assertRaises(LaunchPaused):
            _check_route_active(self.task)                   # 外面吞掉了也不往下跑：一个键都不再发
        self.assertIsNone(standing.told(self.service.flight_status) or None, "停下来以后，首页不能还写着正在让它接上")

    def test_one_line_tells_the_causes_apart(self):
        game = self.play()
        game.reply = {**SEEN, "front": "other", "front_class": "SearchWindow", "front_exe": "SearchHost.exe", "hung": True, "left": False}
        with self.assertRaises(LaunchPaused):
            self.round()
        line = next(line for line in game.lines if "游戏不理按键" in line and "SearchHost.exe" in line)
        for word in ("SearchWindow", "没反应", "焦点", "alt", "转镜头没动", "走路没动"):
            self.assertIn(word, line)

    def test_it_wakes_up_and_the_run_goes_on(self):
        game = self.play(cures=True)
        self.assertIs(True, self.round())
        self.assertTrue(game.map)
        self.assertIsNone(vars(self.task).get("_out"))
        self.assertTrue(any("收得到按键" in line for line in game.lines))
        self.assertEqual(set(), self.task._pressed)
        self.assertFalse(self.task._holding)

    def test_the_keys_it_had_saved_up_open_the_map(self):
        """接上以后，先前攒着的那几下自己把大地图打开了：再按一下反而关掉。"""
        game = self.play(cures=True, queued=True)
        self.assertIs(True, self.round())
        self.assertEqual((0, True), (game.count("m"), game.map))

    def test_only_one_try_a_run(self):
        """接上了又不理的：不再接，直接停。"""
        game = self.play(cures=True)
        self.assertTrue(self.round())
        game.map, game.hears, game.cures = False, set(), False
        with self.assertRaises(LaunchPaused):
            self.round()
        self.assertEqual((1, 1), (game.count("wake"), len(game.shots)))

    def test_a_slow_computer_that_wakes_up_opens_the_map_late_too(self):
        """接回来了，可是电脑慢，大地图照样要半分钟、一分钟才开，这中间镜头、走路都不理。别把刚好的游戏当成没救。"""
        for late in (3, 12, 20, 30, 60, 74):
            with self.subTest(late=late):
                game = self.play(cures=late)
                self.assertIs(True, self.round())
                self.assertEqual((1, int(late > deaf_hands.WOKE_S)), (game.count("wake"), game.count("m")), "先等几秒，攒着的那几下自己开了就不再按")
                self.assertIsNone(vars(self.task).get("_out"))

    def test_a_stall_right_after_it_wakes_up_is_waited_out(self):
        game = self.play(cures=20. + 60.)
        call = game.call
        self.task._child.call = lambda cmd, **more: (call(cmd, **more), cmd == "wake" and game.stalls.append((game.clock.now + 2., 18.)))[0]
        self.assertIs(True, self.round())
        self.assertEqual(1, game.count("wake"))

    def test_the_map_opens_during_the_very_last_try(self):
        """等满了再试转镜头、走路，那十来秒里大地图开了：开着大地图，不能说收不到按键。没得接的（自己的桌面、接过一回的）也一样。"""
        for late in (76, 79, 82, 84):
            for own in (True, False):
                with self.subTest(late=late, own=own):
                    game = self.play(own=own, opens=100. + late)
                    self.task._main_thread, self.task.hwnd_front = None, True
                    if not own:
                        self.task._deaf = deaf_hands.Book(woken=True)
                    with mock.patch.object(KiboRouteTask, "_game_front", lambda task: True):
                        self.assertIs(True, self.round())
                    self.assertEqual((0, 0), (game.count("wake"), len(game.shots)))
            with self.subTest(late=late, woken=True):
                game = self.play(cures=late)
                self.assertIs(True, self.round())
                self.assertEqual((1, 1), (game.count("wake"), game.count("m")))

    # ---- 不是这回事 ----

    def test_the_view_turns(self):
        """镜头转得动：它收得到，只是这里开不了大地图。照旧算没开成，马上放手，也不来回走。"""
        game = self.play(hears={"turn"})
        self.assertIs(False, self.round())
        self.assertLess(self.since(), 36)
        self.assertEqual((0, 0, 0), (game.count("wake"), game.count("w"), len(game.shots)))

    def test_the_view_is_stuck_but_he_walks(self):
        game = self.play(hears={"walk"})
        self.assertIs(False, self.round())
        self.assertEqual((0, 0), (game.count("wake"), len(game.shots)))

    def test_a_slow_computer_opens_the_map_late(self):
        """卡过一阵的电脑，大地图晚 30 到 70 秒才开。这中间镜头也不动、人也不走，和不理按键一个样，只差等一等。"""
        for late in (30, 50, 70):
            with self.subTest(late=late):
                game = self.play(opens=100. + late)
                self.assertIs(True, self.round())
                self.assertEqual((0, 0), (game.count("wake"), game.count("m")), "开着了，不能再按一下关掉")

    def test_a_slow_computer_opens_the_map_late_in_the_next_round_too(self):
        """上一轮没开成，隔几秒又传：这一下也可能晚一分钟才开，从这一轮自己的头一下等起。上一轮镜头转得动的、说不准的都一样。"""
        for before in (dict(hears={"turn", "walk"}), dict(hears={"turn"}), dict(dim=True, fix=False)):
            for late in (50, 60, 70):
                with self.subTest(before=before, late=late):
                    game = self.play(**before)
                    self.assertIs(False, self.round())
                    game.clock.sleep(3.)
                    game.hears, game.opens = set(), game.clock.now + late
                    self.assertIs(True, self.round())
                    self.assertEqual(0, game.count("wake"))

    def test_stuck_between_rocks(self):
        """「被地形困住」才叫传送的：镜头转得动，人往哪都走不动，大地图又一直没开。它收得到按键，几轮都不算。"""
        game = self.play(hears={"turn"})
        for _ in range(4):
            self.assertIs(False, self.round())
        game.dim = True                                         # 又遇上一轮镜头说不准的：从头数，光是走不动不算
        self.assertIs(False, self.round())
        self.assertEqual((0, 0), (game.count("wake"), len(game.shots)))
        self.assertIsNone(vars(self.task).get("_out"))

    def test_no_new_frames_is_another_matter(self):
        """按的时候画面断过：那是卡，另外有人管。"""
        game = self.play(stalls=[(110., 8.)])
        self.assertIs(False, self.round())
        self.assertEqual([], game.sent)

    def test_a_stall_while_waiting_starts_the_wait_again(self):
        game = self.play(stalls=[(150., 12.)], opens=162. + 70.)
        self.assertIs(True, self.round())
        self.assertEqual(0, game.count("wake"))

    def test_stalls_without_end(self):
        """一直一阵一阵地卡，每一阵都把等的时间从头算：等到两分半还是一下都不理，也够了。以前到这里算没开成、一句不说，下一轮又白等两分半，五轮要十来分钟。"""
        for gap in (40, 60, 70, 90, 120):
            with self.subTest(gap=gap):
                game = self.play(stalls=[(100. + gap * k, 4.) for k in range(1, 40)])
                with self.assertRaises(LaunchPaused):
                    self.round()
                self.assertEqual(1, game.count("wake"))
                self.assertLess(self.since(), 27 + 2 * deaf_hands.GIVE_UP_S + 60)

    def test_stalls_without_end_and_the_game_does_hear(self):
        """一阵一阵地卡，等满以后又理了：不接，也不停。"""
        game = self.play(stalls=[(100. + 40. * k, 4.) for k in range(1, 40)])
        game.clock.passed = lambda: game.hears.update({"turn", "walk"}) if game.clock.now > 127 + deaf_hands.GIVE_UP_S - 20 else None
        self.assertIs(False, self.round())
        self.assertEqual((0, 0), (game.count("wake"), len(game.shots)))

    def test_he_asks_the_farming_to_stop(self):
        game = self.play()
        self.task.hunt = SimpleNamespace(held=True)
        self.assertIs(False, self.round())
        self.assertLess(self.since(), 45)
        self.assertEqual(0, game.count("wake"))

    def test_another_page_is_up(self):
        """弹着框、在加载、在放剧情：地图键当然没用。"""
        for page in ("loading", "dialog", "story", "offline", "battle"):
            with self.subTest(page):
                game = self.play(page=page)
                self.assertIs(False, self.round())
                self.assertEqual([], game.sent)
        game = self.play()
        game.world = False
        self.assertIs(False, self.round())
        self.assertEqual([], game.sent)

    def test_a_page_comes_up_while_it_waits(self):
        game = self.play()
        game.clock.passed = lambda: vars(game).update(page="story") if game.clock.now > 150 else None
        self.assertIs(False, self.round())
        self.assertEqual(0, game.count("wake"))

    # ---- 说不准的 ----

    def test_nothing_to_go_by_takes_two_rounds(self):
        """景物认不出来、定位也没有：接连两轮都没开才算。"""
        game = self.play(dim=True, fix=False)
        self.assertIs(False, self.round())
        self.assertEqual(0, game.count("wake"))
        with self.assertRaises(LaunchPaused):
            self.round()

    def test_two_rounds_far_apart_do_not_add_up(self):
        game = self.play(dim=True, fix=False)
        for _ in range(3):
            self.assertIs(False, self.round())
            game.clock.sleep(deaf_hands.APART_S + 1)

    def test_an_opened_map_starts_the_count_again(self):
        self.play(dim=True, fix=False)
        self.assertIs(False, self.round())
        deaf_hands.opened(self.task)
        self.assertIs(False, self.round())

    def test_rounds_after_a_long_wait_still_add_up(self):
        """一轮自己就要等两三分钟。接不接连，从上一轮问完算起，不从它开始算。"""
        game = self.play(dim=True, fix=False)
        self.assertIs(False, self.round())
        with mock.patch.object(deaf_hands, "_ignored", lambda task, state, book: game.clock.sleep(deaf_hands.APART_S - 20) or False):
            self.assertIs(False, self.round())
        with self.assertRaises(LaunchPaused):
            self.round()
        self.assertEqual(3, self.task._deaf.rounds)

    def test_walking_is_tried_both_ways(self):
        """前面可能是墙：往前没动，还要往后试一下。"""
        game = self.play()
        with self.assertRaises(LaunchPaused):
            self.round()
        self.assertGreater(game.count("s"), 0)

    # ---- 看世界等级时没开出来的 ----

    def knock(self):
        self.began = self.game.clock.now
        with mock.patch("bsm.calibrate.detect_minimap", return_value=None):
            return deaf_hands.knock(self.task, self.state)

    def test_the_level_page_never_opened(self):
        """群落循环先看世界等级，不走传送那条路：自己把一轮按满，再照样看。"""
        game = self.play()
        with self.assertRaises(LaunchPaused):
            self.knock()
        self.assertEqual((4, 1), (game.count("m"), game.count("wake")))

    def test_the_map_opens_when_asked_again(self):
        game = self.play(hears={"map"})
        self.assertIs(True, self.knock())
        self.assertEqual((1, True), (game.count("m"), game.map))

    def test_hunting_on_another_server_presses_nothing_more(self):
        """外服反复打奇波：这里的几下不过按键以前看整屏的那一关，看等级、传送时都一下不多按，照没开成算。外服跑图照旧试。"""
        game = self.play()
        self.task._game_lang, self.task.hunt = "zh-TW", SimpleNamespace(held=False)
        self.assertEqual((False, False), (self.knock(), self.round()))
        self.assertEqual([], game.sent)
        self.task.hunt = None
        with self.assertRaises(LaunchPaused):
            self.round()
        self.assertGreater(game.count("turn"), 0)

    def test_nothing_is_pressed_on_another_page(self):
        game = self.play(page="story")
        self.assertIs(False, self.knock())
        self.assertEqual([], game.sent)

    # ---- 助手和自己的桌面 ----

    def test_the_helper_refuses(self):
        """没接成的，什么都没变：不用再等一分多钟，直接停。"""
        game = self.play()
        game.reply = ChildInputError("不在后台桌面里，没有动")
        with self.assertRaises(LaunchPaused):
            self.round()
        self.assertLess(self.since(), 110)
        self.assertEqual(0, game.count("m"))
        self.assertTrue(any("没有动" in line for line in game.lines))

    def test_a_helper_that_breaks_is_waited_for_as_always(self):
        game = self.play()
        game.reply = ChildInputLost("断了")
        with self.assertRaises(ChildInputLost):
            self.round()
        self.assertIsNone(vars(self.task).get("_out"))

    def test_on_his_own_desktop_it_only_stops(self):
        """他自己的桌面上不换最前面的窗口，只停下来说清楚。"""
        game = self.play(own=True)
        self.task._main_thread, self.task.hwnd_front = None, True
        with mock.patch.object(KiboRouteTask, "_game_front", lambda task: True), self.assertRaises(LaunchPaused) as stopped:
            self.round()
        self.assertEqual(deaf_hands.OWN, str(stopped.exception))
        self.assertEqual((0, 1), (game.count("wake"), len(game.shots)))

    def test_nobody_has_taken_over_yet(self):
        game = self.play(own=True)
        self.task._took_over = False
        self.assertIs(False, self.round())
        self.assertEqual([], game.sent)

    # ---- 说的话 ----

    def test_what_he_reads(self):
        for text in (deaf_hands.DEAF, deaf_hands.OWN):
            self.assertEqual(("deaf", text), (plain_words.classify(text), plain_words.plain(text)), "自己算一种，话照原样写，不套别的说法")
            why, ask = _spoken(text)
            self.assertIn("收不到按键", why)
            self.assertIn("重开", ask)
            for word in ("子会话", "助手", "焦点", "传送", "地形"):
                self.assertNotIn(word, text)
        for word in ("聊天框", "输入法"):
            self.assertLess(deaf_hands.OWN.index(word), deaf_hands.OWN.index("重开"), "不用重开就能好的先看")


# 那位玩家的三趟：每一轮地图键几时按起、第三下看完是几时（12:59 以后的秒数）。中间画面断过 3 秒以上的几段：几时起、断多久
RUNS = (((148.7, 196.4), (207.3, 235.7), (245.2, 302.2), (309.2, 336.7)),
        ((419.5, 447.3), (449.2, 475.4), (525., 551.4), (557.4, 583.9), (585.7, 613.5), (618.5, 645.7), (654.9, 683.2), (685.3, 713.1), (778.8, 805.7), (809.9, 835.9), (838.2, 864.9)),
        ((966., 994.7), (996.3, 1023.4), (1066., 1092.2), (1094., 1119.8), (1121.7, 1147.9), (1150.6, 1176.4), (1184.2, 1208.8), (1210.4, 1234.9), (1290.5, 1315.1), (1319., 1343.3), (1344.8, 1368.7)))
GAPS = (151., 3.6), (175., 15.), (196., 3.6), (249., 18.8), (268., 5.4), (282., 5.4), (768.3, 3.4)
GAVE_UP = 349., 866., 1370.                # 他自己按了停止；后两趟是「连续五次传送失败」


class ReplayTests(DeafTests):
    """照他日志里的时刻再按一遍：三趟都认得出来，比原来早停。"""

    def runs(self, **how):
        """每一趟停在第几秒，第几轮。没停的是 None。"""
        ends = []
        for rounds in RUNS:
            game, late, end = self.play(stalls=GAPS, **how), 0., None
            self.task._map_title_steady = lambda tries=3, game=game: game.clock.sleep(1. * tries) or game.map
            for n, (began, told) in enumerate(rounds, 1):
                late = max(0., game.clock.now + 1. - began) if n > 1 else 0.              # 前一轮多花的时间，后面的跟着往后推
                game.clock.now = began + late
                while game.clock.now < told + late:
                    self.task.next_frame()
                try:
                    with mock.patch("bsm.calibrate.detect_minimap", return_value=object()):
                        self.assertIs(False, deaf_hands.settle(self.task, self.state, began + late))
                except LaunchPaused:
                    end = n, game.clock.now
                    break
            ends.append(end)
        return ends

    def test_every_run_of_his_is_stopped_early(self):
        for name, how, most in (("看得出没转", {}, (2, 1, 1)), ("骑着，说不准转没转", dict(dim=True), (4, 2, 2)), ("一直没有定位", dict(dim=True, fix=False), (4, 2, 2))):
            with self.subTest(name):
                ends = self.runs(**how)
                self.assertEqual(most, tuple(n for n, _ in ends), "画面断过的那几轮不算")
                for (_, at), rounds, gave_up in list(zip(ends, RUNS, GAVE_UP))[1:]:
                    self.assertLess(at, gave_up - 150)
                    self.assertLess(at - rounds[0][0], 260)

    def test_none_of_it_stops_a_game_that_hears(self):
        for hears in ({"turn"}, {"turn", "walk"}, {"walk"}):
            with self.subTest(hears):
                self.assertEqual([None] * 3, self.runs(hears=hears))


for _name in [name for name in dir(DeafTests) if name.startswith("test_")]:
    setattr(ReplayTests, _name, None)                          # 只借它的假游戏，那些用例不再跑一遍


class WholeRunTests(unittest.TestCase):
    """每一种趟，传送的时候认出不理按键、整趟停：任务写的那句话是真的流程写出来的，放给首页和挂机单子看，都要停在这里等他。"""
    ROUTES = {"run": "default", "egg": "eggs", "chest": "chest", "goto": "goto", "hunt": "hunt"}

    @contextmanager
    def case(self, kind):
        """借别的测试里那一套假的趟，用完就收，不留给下一种趟。"""
        case = kind()
        try:
            case.setUp()
            yield case
        finally:
            case.doCleanups()

    def stop(self, *_, **__):
        raise LaunchPaused(self.text)

    def run_said(self):
        def rig(task):
            task._walk_with_transfers.side_effect = self.stop
            task._out = None
        with self.case(test_run_summary.SummaryTests) as case, mock.patch.object(KiboRouteTask, "_recover_game", return_value=False), \
                mock.patch("src.kibo.range_watch.learn"):
            return case.said(rig=rig)

    def egg_said(self):
        with self.case(test_egg_round.RoundTests) as case:
            with self.assertRaises(LaunchPaused):
                case.task._egg_round("xysg", case.nav, lambda: case.at, self.stop)
            return case.task._run_summary.headline(module.REGION_NAMES, self.text)

    def chest_said(self):
        with self.case(test_chest_round.RoundTests) as case:
            with self.assertRaises(LaunchPaused):
                test_chest_round.chest_hands.trip(case.task, ["xysg"], case.nav, lambda: case.here, self.stop)
            return case.task._run_summary.headline(module.REGION_NAMES, self.text)

    def goto_said(self):
        with self.case(test_goto_hands.TripTests) as case:
            with self.assertRaises(LaunchPaused):
                test_goto_hands.goto_hands.run(case.task, test_goto_hands.Goal("xysg", 5000., 5000., "甲站传送点"), mock.Mock(), lambda: case.at, self.stop)
            return case.task.went[1]

    def hunt_said(self):
        with self.case(test_hunt_hands.Bench) as case:
            port, loop = case.begin(test_hunt_hands.World(n=1))
            port.fly = self.stop
            case.go()
            self.assertIsInstance(port.fatal, LaunchPaused)
            self.assertEqual("done", loop.phase)
            return loop.message

    def page(self, kind, line, own):
        """这一趟停下以后，首页写什么、状态机认成什么。"""
        ui = test_ui_state
        with self.case(ui.Film) as film:
            film.raw = replace(film.raw, back=not own)
            film.start(route=self.ROUTES[kind], **(dict(daily=(ui.BOTH, "chest"), stock=(("xysg", ui.tally(17, 3, 1)), ("fls", ui.tally(29, reach=29)))) if kind == "chest" else {}))
            if kind == "hunt":
                film.next(60, hunt=replace(ui.HUNT, said="开始刷。"), hunt_on=True)
            elif kind == "run":
                film.fly(2, 5)
            else:
                film.next(60, progress={"goto": "去甲站传送点", "egg": "新芽山谷 第 1/3 个蛋", "chest": "新芽山谷 第 1/3 处宝箱"}[kind])
            film.next(1, prepare=self.text)                     # _pause_here
            if kind == "hunt":
                film.next(1, hunt=replace(ui.HUNT, phase="done", tier="", said=line), hunt_on=False)
            return film.finish(None if kind == "hunt" else line), film.facts

    def list_goes(self, kind, facts):
        """挂机单子上后面还有一样，做完关机。过三个多小时没人理。"""
        run = test_chain_run
        with self.case(run.Walk) as walk:
            walk.begin(dict(run=run.RUN, egg=run.EGG, chest=run.CHEST, hunt=run.HUNT)[kind], run.EGG if kind == "run" else run.RUN, off=True)
            walk.go()
            walk.end(facts.ending, told=facts.told, hunt=facts.hunt)
            for _ in range(20):
                walk.beat(600)
            return walk

    def test_every_kind_of_run_waits_for_him(self):
        for kind in self.ROUTES:
            for own, self.text in ((False, deaf_hands.DEAF), (True, deaf_hands.OWN)):
                with self.subTest(kind=kind, own=own):
                    line = getattr(self, f"{kind}_said")()
                    self.assertIn("收不到按键", line)
                    got, facts = self.page(kind, line, own)
                    self.assertEqual(("help", "deaf", "bad"), (got.id, got.case, got.tone))
                    self.assertEqual("停下来了，要你帮个忙：游戏收不到按键了", got.say)
                    self.assertEqual({"run": "resume_run", "egg": "fetch_eggs", "chest": "do_daily", "goto": "go_again", "hunt": "hunt_again"}[kind], got.main.do)
                    self.assertEqual(3, len(got.steps))
                    self.assertEqual(self.text.partition("。")[2].partition("，再点开始")[0] + "。", got.alerts[0].line)
                    if kind == "goto":                          # 挂机单子上没有这一种
                        continue
                    for tries in (False, True):                 # 没人在的时候自己想办法（chain.md）：关着的停下来等他，开着的只再试同一样
                        with mock.patch.object(test_chain_run.chain_run, "TRIES", tries):
                            walk = self.list_goes(kind, facts)
                        self.assertEqual({walk.starts[0][0]}, {one[0] for one in walk.starts}, "后面那一样不能接着在同一个游戏上开")
                        if not tries:
                            self.assertEqual(("stuck", 1), (walk.run.state, len(walk.starts)))
                        walk.off.assert_not_called()
                        walk.close.assert_not_called()

    def test_the_three_steps(self):
        view = lambda **more: test_ui_state.view(test_ui_state.over("help:deaf", ending_text=deaf_hands.OWN if more.get("where") == "desk" else deaf_hands.DEAF, **more))
        back, hand, own = view(), view(enter=False), view(where="desk")
        for got in (back, hand):
            self.assertRegex(got.steps[0].text, "^去后台桌面.*「停止」.*关掉$")
            self.assertEqual("go_game", got.steps[0].go.do)
            self.assertIn("「启动」", got.steps[1].text)
            self.assertNotIn("仅查看", "".join(step.text for step in got.steps), "先进画面里点，点的是已经不理人的游戏")
        self.assertIn("软件会自己打开游戏", back.steps[2].text)
        self.assertIn("在里面打开游戏", hand.steps[1].text)
        self.assertNotIn("自己打开", hand.steps[2].text)
        self.assertRegex(own.steps[1].text, "聊天框.*输入法.*关掉.*重新打开")
        self.assertNotIn("「停止」", "".join(step.text for step in own.steps), "自己的桌面上没有那两个按钮")
        for got in (back, hand, own):
            self.assertIn("下面的大按钮", got.steps[-1].text)


class SightTests(unittest.TestCase):
    """真的认景物：转没转，分得出来。"""

    def look(self, deaf, place="山野"):
        from tools.check_camera_rate import Game as Scene
        scene = Scene(3, place, high=18., size=(640, 360), deaf=(0., 99.) if deaf else (0., 0.), yaw=13., pitch=13.)
        task = SimpleNamespace(next_frame=scene.grab, sleep=scene.sleep, config={}, _pixels=lambda px: scene.push(px, 0))
        clock = SimpleNamespace(monotonic=scene.clock)
        with mock.patch.object(deaf_hands, "time", clock):
            return deaf_hands._turns(task), scene

    def test_it_tells_a_turned_view_from_a_dead_one(self):
        for place in ("山野", "树林", "夜里"):
            with self.subTest(place):
                got, scene = self.look(False, place)
                self.assertIs(True, got)
                self.assertAlmostEqual(0., scene.want[0], places=3, msg="看完要转回来")
                self.assertIs(False, self.look(True, place)[0])

    def test_nothing_to_see(self):
        for deaf in (False, True):
            self.assertIsNone(self.look(deaf, "海上")[0], "只有天和水，说不准")


if __name__ == "__main__":
    unittest.main()
