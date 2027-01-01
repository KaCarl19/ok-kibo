"""跑图时停在原地不动（docs/spec/standstill.md）：每一种都有个头，满 15 秒说得出在等什么，走不下去的停下来说清楚。

玩家 2026-12-24 说的三种都没有日志，这里的情形照代码演。不开游戏，不按真键。
"""
import threading
import time
import types
import unittest
from dataclasses import replace
from unittest import mock

import ok.task.TaskExecutor as framework
from ok import BaseTask

import src.kibo.map_service  # noqa: F401  把 bsm 的位置加进搜索路径
from src.kibo import plain_words, standing
from src.kibo.stall_watch import StallWatch
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask, LaunchPaused
from tests.test_ui_state import Film


class Clock:
    def __init__(self):
        self.now = 100.

    def monotonic(self):
        return self.now

    def time(self):
        self.now += 1e-6                    # 框架剩下的零头小到加了等于没加：真钟自己会走，假的不走就永远停在那里
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.passed()

    passed = staticmethod(lambda: None)


class Service:
    def __init__(self):
        self.flight_status, self.said = "", []

    def set_flight_status(self, text):
        self.flight_status = text
        self.said.append(text)


class StandingTests(unittest.TestCase):
    def setUp(self):
        self.clock, self.said, self.over = Clock(), [], []
        self.book = standing.Standing(lambda text, key, waited, first: self.said.append((text, round(waited), first)),
                                      lambda kinds, waited: self.over.append((kinds, round(waited))), self.clock.monotonic)

    def wait(self, key, seconds, **fill):
        for _ in range(round(seconds)):
            self.book.wait(key, **fill)
            self.clock.sleep(1.)

    def test_a_short_stop_says_nothing(self):
        self.wait("lost", 14)
        self.book.go()
        self.assertEqual(([], []), (self.said, self.over))

    def test_it_speaks_once_after_fifteen_seconds_and_notes_the_end(self):
        self.wait("lost", 40)
        self.assertEqual([(standing.HEAD + standing.WHY["lost"], 15, True)], self.said)
        self.book.go()
        self.assertEqual([(("lost",), 40)], self.over)

    def test_waiting_for_one_thing_after_another_is_one_stop(self):
        """丢了定位，中间又停下来等画面：人一直没动，时间接着数，不从头等 15 秒。"""
        self.wait("lost", 10)
        self.wait("frame", 8)
        self.assertEqual([standing.HEAD + standing.WHY["frame"]], [text for text, _, _ in self.said])
        self.wait("lost", 3)
        self.wait("frame", 3)
        self.assertEqual([True, True, False], [first for _, _, first in self.said], "来回换的，日志里一样只写一次")
        self.book.go()
        self.assertEqual([(("lost", "frame"), 24)], self.over)

    def test_a_minimised_game_is_told_at_once(self):
        self.book.wait("window")
        self.assertEqual(1, len(self.said))

    def test_a_hang_is_counted_from_when_it_began(self):
        """卡在一步里的，看门狗满 15 秒才认得出来：认出来就说，记的也是真停了多久。"""
        self.book.wait("busy", since=self.clock.now - 17)
        self.assertEqual([(standing.HEAD + standing.WHY["busy"], 17, True)], self.said)

    def test_said_again_when_something_else_wrote_over_it(self):
        """中间助手断过、关过月卡，都会把飞行状态清空：还停着的，那一句要写回去。日志里不重复写。"""
        here = ["那一句"]
        self.book._still = lambda: here[0]
        self.wait("lost", 20)
        self.assertEqual(1, len(self.said))
        here[0] = ""
        self.book.wait("lost")
        self.assertEqual([True, False], [first for _, _, first in self.said])

    def test_every_sentence_tells_what_happens_next(self):
        for key, words in standing.WHY.items():
            with self.subTest(key):
                self.assertIn(key, standing.NAMES)
                self.assertEqual("other", plain_words.classify(words), "说着等的话，不能被当成停下来的原因")
                self.assertTrue("不用你动手" in words or "请" in words, words)
        self.assertEqual("在等", standing.told(standing.HEAD + "在等"))
        self.assertEqual("", standing.told("离地约 30 米（估）"))

    def test_where_names_the_line_a_thread_is_stuck_on(self):
        gate, inside = threading.Event(), threading.Event()

        def stuck_here():
            inside.set()
            gate.wait(5)
        thread = threading.Thread(target=stuck_here, daemon=True)
        thread.start()
        self.addCleanup(gate.set)
        inside.wait(5)
        self.assertIn("stuck_here", standing.where(thread.ident))
        self.assertNotIn(":\\", standing.where(thread.ident), "不带电脑上的路径")


class DeskBench(unittest.TestCase):
    """用自己的桌面跑。框架用真的：游戏不在最前面、软件被停下，它就在里面一直睡，不看时限。钟是假的，一秒来一张画面。"""

    def setUp(self):
        self.clock, self.service, self.front, self.shot_at = Clock(), Service(), True, 0.
        self.clock.passed = self.pass_by
        self.enterContext(mock.patch.object(module, "time", self.clock))
        self.enterContext(mock.patch.object(framework, "time", self.clock))
        self.enterContext(mock.patch("src.kibo.map_service.MapService.instance", lambda: self.service))
        self.enterContext(mock.patch.object(module.pc_look, "in_front", lambda: "chat.exe"))
        self.enterContext(mock.patch.object(module.pc_look, "higher", lambda window: False, create=True))
        self.enterContext(mock.patch.object(KiboRouteTask, "_keep_forward", lambda task: None))
        self.enterContext(mock.patch.object(BaseTask, "ocr", lambda task, *_, frame=None, **__: [task.executor.frame if frame is None else frame]))
        self.window = types.SimpleNamespace(is_foreground=lambda: self.front, exists=True, pos_valid=True, thread=None)
        self.events, self.watched, self.busy, self.let_go = [], False, False, []          # (第几秒, 做什么)；看门狗那条线来不来看；哪些键真松了
        executor = self.executor = framework.TaskExecutor.__new__(framework.TaskExecutor)
        vars(executor).update(_frame=None, _last_frame=None, _last_frame_time=100., paused=False, debug_mode=False, current_job=None, current_task=None, _exclusive_owner=None,
                              exit_event=threading.Event(), thread=threading.current_thread(), lock=threading.RLock(), pause_start=0., pause_end_time=0., scene=None,
                              blur_overlay_processor=None, device_manager=types.SimpleNamespace(
                                  get_preferred_device=lambda: {"device": "windows"}, hwnd_window=self.window, interaction=types.SimpleNamespace(should_capture=lambda: self.front, _key_controller=lambda key: (types.SimpleNamespace(release=self.let_go.append), key)),
                                  capture_method=types.SimpleNamespace(connected=lambda: self.window.exists, get_frame=self.picture)))
        self.lines = []
        task = self.task = KiboRouteTask.__new__(KiboRouteTask)
        vars(task).update(_executor=executor, config={"前进键": "w", "我已了解键鼠模拟的封号风险": True}, _took_over=True, _child=None, _holding=False, _paused=False,
                          _pressed=set(), _ai_on=False, _refresh_paused=0., logger=mock.Mock(), _force_release=mock.Mock(), _main_thread=threading.get_ident(),
                          send_key_down=mock.Mock(), log_info=lambda text, **_: self.lines.append(text))
        if hasattr(KiboRouteTask, "_mind_pause"):
            self.addCleanup(KiboRouteTask._mind_pause(task))

    def picture(self, busy_wait=0):
        if self.clock.now - self.shot_at < 1:
            return None
        self.shot_at = self.clock.now
        return types.SimpleNamespace(shape=(1080, 1920, 3))

    def pass_by(self):
        """钟走一下：到点的事做掉，看门狗那条线五秒来看一眼。"""
        if self.clock.now > 1000:
            raise AssertionError("一直站着，没有个头")
        if self.busy:
            return
        self.busy = True
        try:
            while self.events and self.clock.now >= self.events[0][0]:
                self.events.pop(0)[1]()
            if self.watched and self.clock.now >= self.look_at:
                self.look_at += 5.
                self.task._from_outside()
        finally:
            self.busy = False

    def watch(self):
        self.watched, self.look_at = True, self.clock.now + 5.
        self.task._stall, self.task._main_beat = mock.Mock(last=self.clock.now, fired=False, stopped=False), self.clock.now

    def at(self, seconds, **new):
        def do():
            for name, value in new.items():
                setattr(self if name == "front" else self.window, name, value)
        self.events.append((self.clock.now + seconds, do))

    def pause_from(self, window):
        """框架看窗口的那条线停的，还是他在界面上按的。"""
        thread = threading.Thread(target=lambda: self.executor.pause())
        self.window.thread = thread if window else threading.Thread()
        thread.start()
        thread.join()

    def out(self, seconds, back, front=False):
        """第几秒窗口不对了、第几秒又好了。框架先停下软件，再记窗口不对。"""
        def gone():
            self.pause_from(window=True)
            self.front, self.window.pos_valid = front, False
        self.events.append((self.clock.now + seconds, gone))
        self.at(back, front=True, pos_valid=True)


class Desk(DeskBench):
    def test_asking_for_a_picture_while_he_is_in_another_window(self):
        """2026-12-24 玩家：「自己不动了也没调地图」。别的窗口抢走最前面，正好在要画面：以前一声不吭站到看门狗来。"""
        for ask in (self.task.next_frame, lambda: module._short_capture(self.task)):
            with self.subTest(ask):
                self.lines.clear()
                self.front, self.task._holding, before = False, True, self.task._refresh_paused
                self.at(50., front=True)
                self.assertIsNotNone(ask())
                self.assertTrue(self.lines[0].startswith("游戏不在前台："), self.lines)
                self.assertIn("切回来了", self.lines[-1])
                self.assertRegex(self.lines[-1], "等了 5[01] 秒")
                self.assertAlmostEqual(50., self.task._refresh_paused - before, delta=1., msg="导航的钟不走这一段")
                self.task._force_release.assert_any_call("w")

    def test_a_cached_or_unasked_picture_does_not_sleep_in_the_framework_either(self):
        """self.frame、不给画面的认字，走的是框架自己的 frame：以前卡满二十几秒，键没松、话没说、导航的钟照走。"""
        for name, ask in (("手上的画面", lambda: self.task.frame), ("认字", lambda: self.task.ocr(.7, .5, 1., .85)[0])):
            for how in ("切走", "最小化", "一截出屏"):
                with self.subTest(name, how=how):
                    self.lines.clear(), self.service.said.clear(), self.task._force_release.reset_mock()
                    self.executor._frame, self.shot_at, self.task._holding, before, begun = None, self.clock.now, True, self.task._refresh_paused, self.clock.now
                    if how == "切走":
                        self.at(.35, front=False)
                        self.at(23., front=True)
                    else:
                        self.out(.35, 23., front=how == "一截出屏")
                    told = []
                    self.task._force_release.side_effect = lambda key: told.append(self.clock.now - begun)
                    self.assertIsNotNone(ask())
                    self.assertGreater(self.clock.now - begun, 22)
                    self.assertLess(told[0], 2, "要当场松开前进")
                    self.assertAlmostEqual(22.6, self.task._refresh_paused - before, delta=2.)
                    self.assertTrue(any("不在前台" in line for line in self.lines) if how == "切走" else "最小化" in standing.told(self.service.said[0]))
                    self.assertFalse(self.executor.paused)

    def test_a_picture_from_before_he_left_is_not_used(self):
        self.executor._frame, self.front = "走开以前的", False
        self.at(5., front=True)
        self.assertNotEqual("走开以前的", self.task.frame)
        self.executor._frame = kept = types.SimpleNamespace()
        self.assertIs(kept, self.task.frame, "没走开过的，手上有就用手上的")

    def test_no_picture_at_all_reads_no_words(self):
        self.executor.device_manager.capture_method.get_frame = lambda busy_wait=0: None
        self.assertEqual([], self.task.ocr(.7, .5, 1., .85))
        self.assertLess(self.clock.now, 110)

    def test_a_climb_ends_even_when_the_window_slips_off_the_screen(self):
        """按着空格往上升，窗口被拖出去一截，游戏还在最前面：以前松键那一下睡在框架里，窗口多久不拉回来就升多久。"""
        for key in ("space", "ctrl", "w"):
            with self.subTest(key):
                self.let_go.clear()
                self.clock.monotonic(), self.out(.5, 60., front=True)
                begun, up = self.clock.now, []
                self.task.executor.interaction._key_controller = lambda name: (types.SimpleNamespace(press=lambda parsed: None, release=lambda parsed: up.append((parsed, self.clock.now - begun))), name)
                self.enterContext(mock.patch.object(BaseTask, "send_key_up", lambda task, name, after_sleep=0: task.executor.sleep(1)))
                self.task.send_key_down = lambda name, **_: self.task._pressed.add(name)
                self.task._tap(key, 1.)
                self.assertEqual([key], [name for name, _ in up])
                self.assertLess(up[0][1], 2.)
                self.assertNotIn(key, self.task._pressed)
                self.clock.sleep(60.)
                self.task._see_front()

    def test_out_again_within_half_a_second_of_coming_back(self):
        """正拖着窗口：刚回到屏幕里，半秒内又出去一截。还得接着等、接着说，等掉的都不算进导航的钟。"""
        before, begun = self.task._refresh_paused, self.clock.now
        self.pause_from(window=True)
        self.window.pos_valid = False
        self.at(5., pos_valid=True)
        self.out(5.3, 60., front=True)
        self.task._wait_front()
        self.assertGreater(self.clock.now - begun, 59.)
        self.assertAlmostEqual(self.clock.now - begun, self.task._refresh_paused - before, delta=2.5)

    def stuck_inside(self):
        """主线程卡在框架里：我们管不到的那些入口，都是这样睡的。"""
        self.watch()
        self.task._holding, self.task._pressed, begun = True, {"w", "space"}, self.clock.now
        self.executor._frame, self.shot_at = None, begun                     # 这一秒里还没有新画面，它只好等
        self.executor.frame
        return self.clock.now - begun

    def test_stuck_inside_the_framework_the_watchdog_speaks_and_lets_go(self):
        for front in (False, True):
            with self.subTest(front=front):
                self.service.said.clear(), self.let_go.clear()
                before = self.task._refresh_paused
                self.out(.3, 23., front=front)
                self.assertLess(self.stuck_inside(), 32)
                self.assertIn("最小化", standing.told(self.service.said[0]))
                self.assertEqual(["space", "w"], sorted(self.let_go))
                self.assertTrue(self.task._lifted, "主线程回来要重新按下前进")
                self.assertGreater(self.task._refresh_paused - before, 22)
                self.assertLess(self.task._refresh_paused - before, 30)
                self.clock.sleep(5.)
                self.assertEqual("", self.service.flight_status, "窗口回来了，那一句要收回")
                self.watched = False
                vars(self.task).pop("_lifted")

    def test_the_watchdog_side_never_gets_stuck_behind_the_main_thread(self):
        """主线程正松着前进、拿着锁睡在框架里：看门狗那条线死等这把锁的话，窗口回来了也没人接着跑。"""
        begun, lock, done = time.monotonic(), self.task._forward_lock(), threading.Event()
        self.pause_from(window=True)
        self.window.pos_valid, self.task._holding = False, True
        threading.Thread(target=lambda: (lock.acquire(), done.set(), time.sleep(3), lock.release()), daemon=True).start()
        done.wait(3)
        self.task._stall = types.SimpleNamespace(last=self.clock.now)
        self.task._from_outside()
        self.assertLess(time.monotonic() - begun, 2.5)
        self.assertIn("最小化", standing.told(self.service.flight_status))

    def test_two_seconds_out_and_back_before_anybody_looked(self):
        """全屏游戏丢了焦点自己最小化，他两三秒就点回来：看门狗头一眼看到的是「停着、窗口好好的」，以前就当成他自己按的暂停，永远不接着跑。"""
        self.out(.3, 2.3)
        self.assertLess(self.stuck_inside(), 12)
        self.assertFalse(self.executor.paused)

    def test_the_main_thread_takes_the_count_over(self):
        """看门狗先替它数着，主线程随后自己走到了等的那一步：等掉的时间只算一遍。"""
        self.watch()
        self.out(0., 30.)
        self.clock.sleep(.1)
        self.clock.sleep(5.)                                 # 还在认字
        self.assertIsNotNone(self.task._outed)
        self.assertTrue(self.task._require_front())
        self.clock.sleep(6.)
        self.assertAlmostEqual(30., self.task._refresh_paused, delta=2.)

    def test_the_framework_gets_its_pause_back(self):
        plain = self.executor.pause
        KiboRouteTask._mind_pause(self.task)()
        self.assertIs(plain, self.executor.pause)

    def test_the_time_away_is_taken_off_once(self):
        """停着等网络的时候他切走了：两边都扣，导航的钟会往回走。"""
        reads = iter([1200, 1200])
        vars(self.task).update(_box_next=float("inf"), ocr=lambda *_, **__: [types.SimpleNamespace(name=f"{next(reads, 120)}ms")])
        self.executor.device_manager.capture_method.get_frame = lambda busy_wait=0: types.SimpleNamespace(shape=(1080, 1920, 3))
        self.at(2.8, front=False)
        self.at(42.8, front=True)
        begun = self.clock.now
        while not self.task._lag_guard():
            self.clock.sleep(.5)
        self.assertGreater(self.clock.now - begun, 40)
        self.assertLessEqual(self.task._refresh_paused, self.clock.now - begun)

    def test_a_short_wait_for_a_picture_leaves_nothing_behind(self):
        """捡蛋、打群落的时候导航不在转，没人来收回：过一阵看门狗那条线会以为还在等画面。"""
        self.shot_at = self.clock.now
        self.assertTrue(self.task._wait_to_see())
        self.clock.sleep(30)
        self.task._standing.look()
        self.assertEqual([], self.service.said)

    def test_who_took_the_focus_is_in_the_log(self):
        self.front = False
        self.at(5, front=True)
        self.task.next_frame()
        self.assertIn("chat.exe", str(self.task.logger.info.mock_calls))

    def test_before_it_took_over_nothing_changes(self):
        self.task._took_over = False
        with mock.patch.object(KiboRouteTask.__mro__[1], "next_frame", create=True, new=lambda task: "原来的"):
            self.assertEqual("原来的", self.task.next_frame())

    def test_a_picture_that_never_comes_still_ends(self):
        self.executor.device_manager.capture_method.get_frame = lambda busy_wait=0: None
        begun = self.clock.now
        self.assertIsNone(self.task.next_frame())
        self.assertLess(self.clock.now - begun, 7)

    def test_the_game_is_gone(self):
        self.front = self.window.exists = False
        with self.assertRaisesRegex(LaunchPaused, "没有找到游戏窗口") as stopped:
            self.task._require_front()
        self.assertLess(self.clock.now, 100 + 15)
        self.assertEqual("nogame", plain_words.classify(str(stopped.exception)))

    def test_the_game_is_gone_while_it_was_minimised(self):
        """最小化着的时候关掉了：窗口放不回来，以前一直写着「请把它放回来」。框架的暂停也要替它解开，不然收尾又睡在里面。"""
        self.out(0., 900.)
        self.at(3., exists=False)
        self.events.sort(key=lambda one: one[0])
        self.clock.sleep(.1)
        with self.assertRaisesRegex(LaunchPaused, "没有找到游戏窗口"):
            self.task._require_front()
        self.assertLess(self.clock.now, 100 + 20)
        self.assertFalse(self.executor.paused)

    def test_a_minimised_game_goes_on_by_itself_when_it_is_back(self):
        """框架见游戏最小化就把软件暂停，窗口回来了也不继续，首页只写「暂停了」。"""
        self.out(0., 40.)
        self.clock.sleep(.1)
        self.assertTrue(self.task._require_front())
        self.assertFalse(self.executor.paused)
        self.assertIn("最小化", standing.told(self.service.said[0]))
        self.assertEqual("", self.service.flight_status)

    def test_part_of_the_window_off_the_screen(self):
        self.out(0., 30., front=True)                        # 还在最前面，只是有一截出去了
        self.clock.sleep(.1)
        self.assertIsNotNone(self.task.next_frame())
        self.assertFalse(self.executor.paused)
        self.assertGreater(self.clock.now, 125)

    def test_his_own_pause_is_never_undone(self):
        """旧界面运行栏上的暂停，停的也是整个软件。"""
        self.pause_from(window=False)
        for valid in (True, False, True):                    # 他停着的时候又把游戏最小化、放回来
            self.window.pos_valid = valid
            self.clock.sleep(5.)
            self.assertFalse(self.task._window_out())
            self.assertTrue(self.executor.paused)

    def test_his_pause_takes_back_what_it_was_waiting_for(self):
        """正等着认位置、话已经说了，他自己按了暂停：停着的时候软件什么都不会做，不能还写着「再认不出就传送，不用你动手」。"""
        for _ in range(20):
            self.task._stand("lost")
            self.clock.sleep(1.)
        self.assertNotEqual("", self.service.flight_status)
        self.task._paused, seen = True, []
        self.events.append((self.clock.now + 10., lambda: (seen.append(self.service.flight_status), setattr(self.task, "_paused", False))))
        self.task._require_front()
        self.assertEqual([""], seen)

    def test_the_watchdog_speaks_for_a_thread_that_hangs(self):
        self.watch()                                          # 不在飞也一样：上坐骑、开大地图那些步子也会卡住
        self.clock.sleep(10)
        self.task.logger.info.assert_not_called()
        self.clock.sleep(5), self.clock.sleep(1)
        self.assertIn("这一步做得有点久", standing.told(self.service.flight_status), "满 15 秒就要说")
        self.assertIn("停了 15 秒", str(self.task.logger.info.mock_calls), "从真的停下那一刻算")
        for _ in range(6):
            self.clock.sleep(5)
        logged = [str(call.args[0]) for call in self.task.logger.info.mock_calls]
        self.assertEqual(1, sum("秒没有动静" in text for text in logged), "同一回只写一次")
        self.assertIn("test_the_watchdog_speaks_for_a_thread_that_hangs", logged[0], "卡在哪一行要写出来")
        self.task._main_beat = self.clock.now                # 又动了
        self.task._from_outside()
        self.assertEqual("", self.service.flight_status)

    def test_reading_the_level_of_the_world_is_not_a_long_step(self):
        """12-24 起这句「做得有点久」说过 28 次，14 次其实正在看、调世界等级，平常就要十几秒。说清楚在做什么；做完了收回来。真没动静了，看门狗照旧停，时限不动。"""
        self.watch()
        self.task._stand("tier")
        for _ in range(8):
            self.clock.sleep(5)
        self.assertEqual({standing.WHY["tier"]}, {standing.told(said) for said in self.service.said if said})
        self.assertIn("世界等级", standing.WHY["tier"])
        self.task._stand()
        self.assertEqual("", self.service.flight_status)

    def test_before_it_took_over_a_long_step_is_not_told(self):
        """还在开游戏、等他登录的，那边自己有话。"""
        for more in (dict(_took_over=False), dict(asks="请在游戏里登录")):
            with self.subTest(more):
                vars(self.task).update(more)
                self.watch()
                for _ in range(8):
                    self.clock.sleep(5)
                self.assertEqual([], self.service.said)
                vars(self.task).update(_took_over=True, asks="")

    def test_clues_do_not_say_more_than_is_known(self):
        """按键发没发出去框架不说：只写按了、那时谁在最前面。游戏身份比软件高的，按了也进不去。"""
        self.task._note_key("w", True)
        self.assertIn("按下 w，0.0 秒前，按了，游戏在最前面", self.task._clues())
        self.front = False
        self.task._sent("点一下 f")
        self.assertIn("游戏不在最前面，没有按", self.task._clues())
        self.executor._last_frame_time = 0
        self.assertIn("最近一帧：还没有过", self.task._clues())
        with mock.patch.object(module.pc_look, "higher", lambda window: True, create=True):
            self.assertIn("游戏是管理员身份，软件不是", self.task._clues())
        self.task._route_locator = types.SimpleNamespace(locator_facts=lambda: "定位线程没了")
        self.assertIn("定位线程没了", self.task._clues())

    def test_stopped_because_he_was_away(self):
        self.front = False
        self.task._stall = types.SimpleNamespace(reason="任务线程没有响应", wait_stopped=lambda seconds: True)
        self.task.disable = self.task.info_set = mock.Mock()
        self.task.notification = mock.Mock()
        self.task._on_stall(180.)
        said = self.task.notification.call_args.args[0]
        self.assertIn("你切出去满 3 分钟", said)
        self.assertNotIn("弹出了窗口", said)
        self.assertEqual("stuck", plain_words.classify(said), "首页靠这个认出「你切出去太久」")
        self.assertIn("最前面的程序：chat.exe", str(self.task.logger.info.mock_calls))

    def test_a_thread_that_never_comes_back(self):
        self.task.notification = mock.Mock()
        self.task._still_stuck(types.SimpleNamespace(wait_stopped=lambda seconds: True))
        self.task.notification.assert_not_called()
        self.task._still_stuck(types.SimpleNamespace(wait_stopped=lambda seconds: False))
        self.assertIn("重新打开", self.task.notification.call_args.args[0])


class WatchTests(unittest.TestCase):
    def test_what_the_watchdog_says_is_not_progress(self):
        """看门狗那条线替主线程说话，说一句就续命的话，它自己永远不会响。"""
        clock, hits = Clock(), []
        watch = StallWatch(hits.append, limit=.2, look=lambda: watch.beat())
        watch.start(.02)
        self.addCleanup(watch.stop)
        until = time.monotonic() + 3
        while not hits and time.monotonic() < until:
            time.sleep(.01)
        self.assertEqual(1, len(hits))


class LagTests(unittest.TestCase):
    def setUp(self):
        self.clock, self.service = Clock(), Service()
        self.enterContext(mock.patch.object(module, "time", self.clock))
        self.enterContext(mock.patch("src.kibo.map_service.MapService.instance", lambda: self.service))
        self.enterContext(mock.patch.object(KiboRouteTask, "executor", new_callable=mock.PropertyMock, return_value=mock.Mock()))
        task = self.task = KiboRouteTask.__new__(KiboRouteTask)
        self.ms = 1200
        vars(task).update(_child=mock.Mock(), _refresh_paused=0., _box_next=float("inf"), log_info=mock.Mock(), logger=mock.Mock(), _lag_read=lambda: self.ms)

    def fly(self, seconds):
        """飞这么久，返回里面有几秒是站着等网络的。"""
        stood, end = 0., self.clock.now + seconds
        while self.clock.now < end:
            before = self.clock.now
            if self.task._lag_guard():
                stood += self.clock.now - before
            self.clock.sleep(.5)
        return stood

    def test_a_connection_that_is_always_slow_does_not_stop_it_for_ever(self):
        """延迟一直一千多的、把字认错的：以前等 90 秒、飞三四秒、再等 90 秒，没有头。"""
        self.assertLess(self.fly(3600), 600)

    def test_a_connection_that_recovers_is_waited_for_every_time(self):
        """真的卡一阵又好了的，下回再卡照样停下来等，不受「先不为这个停」管。"""
        for _ in range(3):
            reads = iter([1200] * 5)
            self.task._lag_read = lambda: next(reads, 120)
            self.assertGreater(self.fly(10), 3)

    def test_a_long_one_that_got_better_does_not_hide_the_next(self):
        """卡 100 秒没等到，照飞；后来好了两分钟，又真卡 60 秒：第二回照样要停下来等。以前五分钟里根本不读。"""
        begun = self.clock.now
        self.task._lag_read = lambda: 1200 if self.clock.now - begun < 100 or self.clock.now - begun >= 220 else 120
        self.assertGreater(self.fly(210), 80)
        self.assertGreater(self.fly(70), 40)

    def test_after_it_got_better_the_count_starts_over(self):
        self.fly(100)
        self.assertEqual(1, self.task._lag_rounds)
        self.ms = 120
        self.assertEqual(0, self.fly(10))
        self.assertEqual(0, self.task._lag_rounds)

    def test_the_home_page_hears_about_it(self):
        self.fly(10)
        self.fly(1)
        said = [standing.told(text) for text in self.service.said if text]
        self.assertEqual(1, len(said))
        self.assertIn("网络卡，左下角的延迟是 1200ms", said[0])
        self.assertEqual("", self.service.flight_status, "接着跑了就不能还挂着")

    def test_digits_glued_together_are_not_a_latency(self):
        from src.kibo.route import parse_latency
        self.assertIsNone(parse_latency("12206ms"))
        self.assertEqual(9500, parse_latency("9500ms"))


class TakeoffTests(unittest.TestCase):
    """「突然就不动了」，停在大片草地上：坐骑落了地等着起飞，右下的提示认不出来，以前一声不吭站满 180 秒。"""

    def setUp(self):
        self.enterContext(mock.patch.object(module.time, "sleep"))
        task = self.task = mock.Mock()
        self.text = "双击空格起飞"
        vars(task).update(_landed_check=0, _landed_tries=0, _holding=False, _fly_only=False, _transfer_takeoff=False, _takeoff_fail=None, _game_lang="zh-CN", config={},
                          _flight=types.SimpleNamespace(grounded=0, height=40., level=3., last_anchor=1, awaiting_takeoff=False, takeoff_blocked=False, takeoff_escape=False),
                          ocr=lambda *_, **__: [types.SimpleNamespace(name=self.text)])
        task._mounted.return_value = True
        task._landed = KiboRouteTask._landed.__get__(task)
        self.here = types.SimpleNamespace(mounted=True, located=True, region="xysg", x=5760, y=4378, m_per_px=1.)

    def tick(self, now):
        self.task._landed_check = 0
        return KiboRouteTask._takeoff_if_landed(self.task, self.here, now=now)

    def land(self):
        self.tick(10.)
        self.assertTrue(self.task._flight.awaiting_takeoff)
        self.task.send_key.reset_mock()
        self.text = "S pa"

    def test_it_tries_again_and_then_leaves(self):
        self.land()
        blocked = next(now for now in range(11, 200) if (self.tick(float(now)), self.task._flight.takeoff_blocked)[1])
        self.assertLess(blocked, 60)
        self.assertEqual(6, self.task.send_key.call_count, "双击三次")
        self.assertNotIn(mock.call("t", .08), self.task._tap.mock_calls, "说不准是不是在天上，不许下坐骑")
        self.assertIn("S pa", str(self.task.log_info.mock_calls), "读到什么字要写出来")

    def test_nothing_is_pressed_on_a_box_it_cannot_read(self):
        """右下是弹窗上的字、技能栏也看不到：空格说不定就是那个框上的「确认」。不按，次数用完照样传送走。"""
        self.land()
        self.text = "确认 取消"
        self.task._world_hud.return_value = False
        blocked = next(now for now in range(11, 200) if (self.tick(float(now)), self.task._flight.takeoff_blocked)[1])
        self.assertLess(blocked, 60)
        self.assertEqual([], self.task.send_key.mock_calls + self.task._tap.mock_calls)
        self.task._world_hud.assert_called_with(self.task.next_frame.return_value)

    def test_the_hint_comes_back_after_a_blind_try(self):
        self.land()
        for now in range(11, 21):
            self.tick(float(now))
        self.text = "提升高度 降低高度"
        self.assertTrue(self.tick(22.))
        self.assertFalse(self.task._flight.awaiting_takeoff)

    def test_in_the_air_an_unreadable_hint_changes_nothing(self):
        self.text = "S pa"
        for now in range(10, 120):
            self.assertFalse(self.tick(float(now)))
        self.task.send_key.assert_not_called()


class NoHeadwayTests(unittest.TestCase):
    def setUp(self):
        task = self.task = KiboRouteTask.__new__(KiboRouteTask)
        vars(task).update(config={"从第几段开始": 1}, _skipped=[], log_info=mock.Mock(), logger=mock.Mock(), _box_next=float("inf"), _catcher=None, _hold_forward=mock.Mock(),
                          _diagnostic=mock.Mock(), _transfer=mock.Mock(return_value=False), _transfer_failures=0, _gave_up="", _child=None,
                          _state=lambda: types.SimpleNamespace(mounted=True), _finish_transfer_timing=mock.Mock(), _learn_replay_stuck=mock.Mock())
        self.enterContext(mock.patch.object(module.pc_look, "in_front", lambda: "", create=True))
        self.enterContext(mock.patch.object(KiboRouteTask, "_recover_game", return_value=False))
        self.enterContext(mock.patch.object(KiboRouteTask, "_map_may_differ", return_value=False))         # 更新过以后怎么办在 test_dead_legs_after_update

    def nav(self, *passed):
        """每飞一程走过几个点就被困。"""
        from src.kibo.route import Stuck
        legs = iter(passed)

        def walk(route, *_, **__):
            done = next(legs, None)
            if done is not None:
                raise Stuck(min(done, len(route.waypoints) - 1) + 1)
            return False
        return types.SimpleNamespace(walk=walk, owner_segment_offset=0)

    def walk(self, nav, points=40):
        from src.kibo.route import Route, Waypoint
        return self.task._walk(nav, Route("测试", "模拟", [Waypoint(i, 0) for i in range(points)]), 1, lambda s: False, lambda lap, i: None, True, "测试段")

    def test_stuck_again_and_again_without_moving_gives_the_leg_up(self):
        with self.assertRaises(module.NoHeadway):
            self.walk(self.nav(*[0] * 30))
        self.assertEqual(module.STUCK_IN_ROW - 1, self.task._transfer.call_count)

    def test_small_blocks_do_not_start_the_count_over(self):
        """整段按传送点分成几个点一块，每一块各走一次。每块从头数的话，永远数不满。"""
        with self.assertRaises(module.NoHeadway):
            for _ in range(5):
                self.walk(self.nav(0, 0), points=1)

    def test_a_hard_leg_that_still_moves_on_is_flown_to_the_end(self):
        self.assertFalse(self.walk(self.nav(*[0, 1, 0, 2] * 5)))

    def full(self, *errors):
        ran, left = [], list(errors)

        def segment(region, k, total, path):
            ran.append(k)
            if left and (error := left.pop(0)):
                raise error
        self.task._full_segments = lambda region: list(range(6))
        return self.task._run_full(["fls"], segment, mock.Mock(apply=mock.Mock(return_value=False))), ran

    def test_two_legs_in_a_row_end_the_run_and_say_why(self):
        for error, case in ((module.NoMount("召不出"), "mount"), (module.NoHeadway("没往前走"), "stuck")):
            with self.subTest(case):
                self.task.log_info.reset_mock()
                self.assertEqual((False, [1, 2]), self.full(error, error))
                said = self.task.log_info.call_args.args[0]
                self.assertEqual(case, plain_words.classify(said))
                self.assertEqual(case, plain_words.classify(self.task._gave_up))
                from src.kibo import run_index
                self.assertTrue(run_index._reason(said), "软件重开以后，从日志里也要认得出为什么停")

    def test_a_new_leg_starts_from_nothing(self):
        """上一段末尾两个点各困两回，不能算到下一段头上：那样头一个点再困两回，好好的一段整段就不飞了。"""
        seen = []

        def segment(region, k, total, path):
            seen.append(self.task._stuck_row)
            self.task._stuck_row = (0, 4)
        self.task._full_segments = lambda region: list(range(3))
        self.task._run_full(["fls"], segment, mock.Mock(apply=mock.Mock(return_value=False)))
        self.assertEqual([None] * 3, seen)

    def test_two_causes_taking_turns_also_end_the_run(self):
        a, b = module.NoMount("召不出"), module.NoHeadway("没往前走")
        self.assertEqual((False, [1, 2, 3, 4]), self.full(a, b, a, b))
        from src.kibo import run_index
        self.assertEqual("stuck", plain_words.classify(self.task._gave_up))
        self.assertTrue(run_index._reason(self.task.log_info.call_args.args[0]))

    def test_filling_in_a_gap_leaves_nothing_behind(self):
        """补漏、捡蛋、打群落直接叫导航，不走 _walk：停着的那一句没人收，看门狗那条线会一直报下去。"""
        from src.kibo.route import Route, Waypoint
        self.enterContext(mock.patch("src.kibo.map_service.MapService.instance", lambda: Service()))
        def walk(*_, **__):
            self.task._stand("lost")
            raise RuntimeError("补飞受阻")
        vars(self.task).update(_coverage_break=mock.Mock(), _reset_wall=mock.Mock(), _verify_backfill_screen=walk, _run_summary=None)
        ok, _why = self.task._backfill_point(types.SimpleNamespace(on_skip=None), Route("测试", "xysg", [Waypoint(4000, 4000)]), mock.Mock(), mock.Mock())
        self.assertFalse(ok)
        self.assertEqual("", self.task._standing.key)

    def test_one_bad_leg_is_skipped_as_before(self):
        bad = module.NoMount("召不出")
        self.assertEqual((True, [1, 2, 3, 4, 5, 6]), self.full(bad, None, bad, None, bad))
        self.assertEqual((True, [1, 2, 3, 4, 5, 6]), self.full(bad, module.NoHeadway("没往前走"), None, bad))


class DeskFrontTests(unittest.TestCase):
    """后台桌面里别的窗口跑到最前面：按键全打给它，助手照样回「按了」。"""

    def setUp(self):
        self.clock, self.service, self.front, self.asked = Clock(), Service(), "", 0
        self.enterContext(mock.patch.object(module, "time", self.clock))
        self.enterContext(mock.patch("src.kibo.map_service.MapService.instance", lambda: self.service))
        self.calls = []
        window = types.SimpleNamespace(info=self.info, bring_to_front=self.bring)
        self.moving = True                                # 游戏画面还在动
        executor = types.SimpleNamespace(device_manager=types.SimpleNamespace(hwnd_window=window), check_enabled=lambda **_: self.clock.now < 300 or self.fail("没有个头"),
                                         _last_frame_time=100., next_frame=lambda time_out=6: "画面" if self.moving else None)
        task = self.task = KiboRouteTask.__new__(KiboRouteTask)
        self.keys = mock.Mock(pressed=lambda name: None)
        vars(task).update(_executor=executor, _child=types.SimpleNamespace(call=lambda cmd, **more: self.calls.append((cmd, more.get("key"))), lost=False), config={"前进键": "w"},
                          _holding=True, _forward_since=0., _pressed={"w"}, _refresh_paused=0., log_info=mock.Mock(), logger=mock.Mock(), _flight_keys=self.keys)
        self.helps = 1

    def info(self, refresh=False):
        return {"exists": True, "foreground": not self.front, "foreground_window": {"class": self.front, "title": "聊天对象的名字"} if self.front else None}

    def bring(self):
        """助手按进程认：最前面是游戏自己开的窗口，也回「在最前面了」。"""
        self.asked += 1
        if self.asked >= self.helps:
            self.front = ""
        return not self.front or self.front == "GameOwn"

    def test_a_game_that_does_not_answer_is_not_blamed_on_a_window(self):
        """游戏大清理，画面停一分多钟：Windows 盖上来一个替身窗口，请不走，也不用谁去关。以前 20 秒就停了整趟。"""
        self.front, self.helps, self.moving = "Ghost", 10 ** 6, False
        for _ in range(140):
            self.assertFalse(self.task._desk_front())
            self.clock.sleep(.5)
        self.assertEqual(([], 0), (self.calls, self.asked))
        self.assertIn("Ghost", self.task._desk_top(), "日志里要认得出来")

    def test_a_window_the_game_opened_itself_does_not_stop_it(self):
        self.front, self.helps = "GameOwn", 10 ** 6
        self.assertTrue(self.task._desk_front())
        self.assertLess(self.clock.now, 102)
        self.calls.clear()
        for _ in range(140):                                 # 认过了，不再松键
            self.assertFalse(self.task._desk_front())
            self.clock.sleep(.5)
        self.assertEqual([], self.calls)
        self.front = "SearchWindow"                          # 换成别的程序的，照样管
        self.helps = self.asked + 2
        self.clock.sleep(module.DESK_FRONT_EVERY_S)
        self.assertTrue(self.task._desk_front())

    def test_no_picture_does_not_count_against_the_window(self):
        self.front, self.helps, self.moving = "SearchWindow", 10 ** 6, False
        self.clock.passed = lambda: self.clock.now >= 170 and vars(self).update(moving=True, front="")
        self.assertTrue(self.task._desk_front())
        self.assertGreater(self.clock.now, 165)

    def test_the_game_in_front_costs_nothing(self):
        self.assertFalse(self.task._desk_front())
        self.assertEqual([], self.calls)

    def test_it_lets_go_calls_the_game_back_and_goes_on(self):
        self.front, self.helps = "SearchWindow", 3
        self.assertTrue(self.task._desk_front())
        self.assertEqual(("release_all", None), self.calls[0])
        self.assertIn(("tap", "w"), self.calls, "按满三秒的前进要再点一下才停")
        self.assertFalse(self.task._holding)
        self.assertGreater(self.task._refresh_paused, 1.)
        self.assertNotIn("聊天对象", str(self.task.logger.mock_calls) + str(self.task.log_info.mock_calls))

    def test_height_is_not_trusted_after_keys_went_elsewhere(self):
        book = mock.Mock()
        self.task._debug = types.SimpleNamespace(nav=types.SimpleNamespace(owner_alt=book))
        for pressed, lost in ((False, 0), (True, 1)):
            with self.subTest(pressed=pressed):
                self.task._front_next, self.asked, self.front = 0., 0, ""
                self.task._desk_front()
                self.clock.sleep(4)
                at = self.clock.now - 1 if pressed else None
                self.keys.pressed, self.front = lambda name, at=at: at, "SearchWindow"
                self.assertTrue(self.task._desk_front())
                self.assertEqual(lost, book.lose.call_count)

    def test_a_window_that_never_goes_away_ends_the_run(self):
        self.front, self.helps = "SearchWindow", 10 ** 6
        with self.assertRaises(LaunchPaused) as stopped:
            self.task._desk_front()
        self.assertEqual("covered", plain_words.classify(str(stopped.exception)))
        self.assertLess(self.clock.now, 100 + 30)
        self.assertIn("别的窗口", standing.told(self.service.said[0]))

    def test_nothing_in_front_is_not_written_as_the_game(self):
        """最前面一个窗口都没有的时候，日志里以前写的也是「没有别的窗口」，和游戏在最前面分不开。"""
        self.task._main_thread = threading.get_ident()
        window = self.task._executor.device_manager.hwnd_window
        for front, words in ((None, "没有别的窗口"), ({"class": ""}, "一个窗口都没有"), ({"class": "SearchWindow"}, "SearchWindow")):
            with self.subTest(words):
                window.info = lambda refresh=False, front=front: {"exists": True, "foreground": front is None, "foreground_window": front}
                self.assertIn(f"后台桌面最前面：{words}", self.task._clues())

    def test_unknown_front_is_left_alone(self):
        """问不出最前面是谁的，不停：说不准是不是真被挡着。"""
        for info in ({}, {"exists": True, "foreground": False, "foreground_window": {"class": ""}}, {"exists": False}):
            with self.subTest(info=info):
                self.task._front_next = 0.
                self.task._executor.device_manager.hwnd_window.info = lambda refresh=False: info
                self.assertFalse(self.task._desk_front())
        self.assertEqual([], self.calls)


class NavigatorTests(unittest.TestCase):
    """导航里停着等的那几处，都要说一声；飞起来了要收回。"""

    def test_waiting_for_a_fix_is_told_and_taken_back(self):
        from src.kibo.route import Navigator, Route, Waypoint
        from src.kibo.route_sim import SimWorld
        world, said = SimWorld(), []

        def state():
            seen = world.state()
            return replace(seen, fix=False) if 3 < world.time < 12 else seen
        nav = Navigator(state, mock.Mock(), world.forward, mock.Mock(), world.sleep, lambda: world.time, mock.Mock())
        nav.stand = lambda key="": said.append(key)
        nav.walk(Route("测试", "模拟", [Waypoint(0, -50), Waypoint(0, -100)]))
        self.assertIn("lost", said)
        self.assertEqual("", said[-1])


class PageTests(unittest.TestCase):
    """自己的桌面上传送没成：说清游戏停在哪一页，不替他点。"""

    def setUp(self):
        task = self.task = KiboRouteTask.__new__(KiboRouteTask)
        vars(task).update(_child=None, _took_over=True, log_info=mock.Mock(), logger=mock.Mock(), _world_hud=lambda frame: False, next_frame=lambda: "画面",
                          ocr=lambda **_: [], send_key=mock.Mock(), click=mock.Mock())
        self.enterContext(mock.patch("src.tasks.AIControlTask.look_at", lambda *_: None))

    def told(self, scene, name=""):
        from src.kibo.channel import pages
        with mock.patch.object(pages, "recognise", lambda look: types.SimpleNamespace(scene=scene, name=name)):
            self.task._say_page()
        return [call.args[0] for call in self.task.log_info.mock_calls]

    def test_a_page_in_the_way_is_named_once_and_never_touched(self):
        self.told("popup", "提示框")
        said = self.told("popup", "提示框")
        self.assertEqual(1, len(said))
        self.assertIn("停在「提示框」", said[0])
        self.assertEqual([], self.task.send_key.mock_calls + self.task.click.mock_calls)

    def test_what_teleporting_opens_itself_is_not_told(self):
        for scene in (*module.NOT_IN_THE_WAY, "world_ride"):
            self.assertEqual([], self.told(scene), scene)

    def test_not_in_the_back(self):
        self.task._child = mock.Mock()
        self.assertEqual([], self.told("popup", "提示框"))


class HomeTests(Film):
    """首页照着写：在等什么，接下来怎么做。"""

    def aloft(self, **more):
        self.start()
        self.next(enabled=True, running=True, pending=False)
        self.next(20, progress="新芽山谷 第 1/3 段 · 点 1/10", overall="新芽山谷 第 1/3 段", plan=(10, 10, 10), **more)
        return self.next(3)

    def test_what_it_is_waiting_for_is_on_the_home_page(self):
        self.assertNotIn("停在原地", self.aloft().say)
        self.next(3, flight=standing.HEAD + standing.WHY["takeoff"])
        self.assertIn("先停在原地等一等", self.view.say)
        self.assertEqual(standing.WHY["takeoff"], self.view.line)
        self.next(3, flight="离地约 30 米（按三维地形）")
        self.assertNotIn("停在原地", self.view.say)

    def test_lost_and_waiting_uses_the_whole_sentence(self):
        self.aloft()
        self.next(8, here=None)
        self.next(12, flight=standing.HEAD + standing.WHY["lost"])
        self.assertEqual(standing.WHY["lost"], self.view.line)

    def test_his_own_pause_does_not_promise_anything(self):
        """说着「再认不出就传送，不用你动手」的时候他按了暂停：不点「接着跑」，它什么都不会做。"""
        self.aloft()
        self.next(2, paused=True, flight=standing.HEAD + standing.WHY["lost"])
        self.assertEqual("pause", self.view.id)
        self.assertNotIn("不用你动手", self.view.line)

    def test_a_pause_he_did_not_press_says_why(self):
        self.aloft(back=False)
        self.next(2, paused=True, front=False, flight=standing.HEAD + standing.WHY["window"])
        self.assertEqual("pause", self.view.id)
        self.assertEqual(standing.WHY["window"], self.view.line)


if __name__ == "__main__":
    unittest.main()
