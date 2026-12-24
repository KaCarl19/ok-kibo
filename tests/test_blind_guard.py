"""拿不到画面就松键（src/kibo/blind_guard.py 和跑图任务里用到它的地方）。不连游戏，按键都是假的。"""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo.altitude_ledger import GAME_STEP_S, AltitudeLedger
from src.kibo.blind_guard import BlindGuard
from src.kibo.flight_motion import HANG, FlightKeys
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.now, self.released = 100., []
        self.guard = BlindGuard(lambda: self.released.append(self.now), .8, clock=lambda: self.now)

    def test_pictures_keep_the_keys_down(self):
        for _ in range(20):
            self.now += .5
            self.assertFalse(self.guard.check())
            self.guard.fed()
        self.assertEqual([], self.released)
        self.assertIsNone(self.guard.fired)

    def test_releases_once_when_pictures_stop(self):
        self.now += .7
        self.assertFalse(self.guard.check())
        self.now += .2
        self.assertTrue(self.guard.check())
        self.now += 5
        self.assertFalse(self.guard.check())
        self.assertEqual([100.9], [round(t, 2) for t in self.released])
        self.assertAlmostEqual(100.9, self.guard.fired)

    def test_failed_release_is_tried_again(self):
        """助手一时没连上：没松成就下一拍再松，不能当成松过了。"""
        tries = []

        def flaky():
            tries.append(self.now)
            if len(tries) < 3:
                raise ConnectionError("助手没回话")
        guard = BlindGuard(flaky, .8, clock=lambda: self.now)
        for _ in range(5):
            self.now += .9
            guard.check()
        self.assertEqual(3, len(tries))

    def test_thread_works_while_the_caller_is_stuck_and_stops_with_it(self):
        told = threading.Event()
        guard = BlindGuard(told.set, .1, beat=.01).start()
        self.assertTrue(told.wait(2.))
        guard.stop()
        quiet = Mock()
        with BlindGuard(quiet, .05, beat=.01):
            pass
        time.sleep(.12)
        quiet.assert_not_called()


class Task:
    """用真时钟的假任务：取画面那一下会卡住。"""

    def __init__(self, stuck, holding=False, child=True):
        self.stuck, self.shots, self.dark, self.at = stuck, 0, 0, 3         # at：第几眼卡住
        self._holding, self._pressed, self._in_navigation = holding, set(), True
        self._forward_since = time.monotonic()
        self.config = {"前进键": "w"}
        self._flight_keys = FlightKeys(drop_s=2.)
        from src.kibo.flight_rates import FlightRates
        self._flight_rates = FlightRates()
        self._watch_ready = lambda: True
        self._recorder = Mock()
        self.calls, self.froze = [], []
        self._child = SimpleNamespace(call=self.call) if child else None
        self._stall_hook = self.stalled
        self.log_info = Mock()

    def call(self, cmd, **kwargs):
        self.calls.append((time.monotonic(), cmd, kwargs.get("key")))
        KiboRouteTask._child_called(self, cmd, kwargs)

    def stalled(self, start, stop):
        self.froze.append((start, stop))
        return stop - start if any(self._flight_keys.since(k) is not None for k in ("up", "down")) else None

    def _require_front(self):
        pass

    def sleep(self, seconds):
        time.sleep(seconds)

    def _refresh_guard(self, *_):
        pass

    _invalidate_ascent = _refresh_guard
    send_key_down, send_key_up = KiboRouteTask.send_key_down, KiboRouteTask.send_key_up

    def press(self, key, seconds, limit=.15):
        def shoot(task):
            self.shots += 1
            if self.shots == self.at:
                time.sleep(self.stuck)
            if self.stuck and self.at <= self.shots <= self.at + self.dark:
                return None                       # 卡完也没给画面
            time.sleep(.01)
            return "画面"
        scene = SimpleNamespace(feed=lambda frame, t: 0., moved=True, stopped=True, shift=None)
        with patch.object(module, "STALL_S", limit), patch.object(module, "_short_capture", shoot), \
                patch("src.kibo.still_watch.StillWatch", lambda slowed: scene), \
                patch("src.kibo.speed_gauge.read_speed", lambda frame: None if frame is None else 935):
            return KiboRouteTask._tap(self, key, seconds)

    def ups(self, key):
        return [t for t, cmd, k in self.calls if cmd == "key_up" and k == key]


class PressTests(unittest.TestCase):
    def test_key_is_let_go_while_the_capture_still_hangs(self):
        """实飞 20261222_203539 第 47、83、138 秒：取一张画面卡了 4 到 8 秒，键一直按着，高度差出二十米。"""
        task = Task(stuck=.8)
        began = time.monotonic()
        held = task.press("ctrl", .5)
        self.assertLess(task.ups("ctrl")[0] - began, .5)          # 卡住之后 0.15 秒左右就松，不等画面回来
        self.assertLess(held, .5)
        self.assertEqual(1, len(task.froze))
        start, stop = task.froze[0]
        self.assertGreater(stop - start, .5)                      # 没有画面的这一整段都告诉导航
        spans = task._flight_keys.spans(began, time.monotonic())
        self.assertLess(sum(b - a for a, b, _, v in spans if v), .5)     # 按键记录里也是真正松开的时刻

    def test_waits_for_a_picture_before_going_on(self):
        """键松了还是没有画面：停着等，等到了才回主循环，不然它马上又会按下前进。"""
        task = Task(stuck=.4)
        task.dark = 4                                             # 卡完以后，再有四次取不到画面
        task.press("ctrl", .5)
        self.assertGreaterEqual(task.shots, 3 + task.dark + 1)
        self.assertEqual(1, len(task.froze))
        self.assertGreater(task.froze[0][1] - task.froze[0][0], .55)     # 等的这一段也算没有画面

    def test_the_part_really_held_still_counts(self):
        """升了一阵画面断了，替人松键以后又有好几眼取不到：真按着的那一阵照样算升，和账本对得上。少算了，「同一处最多升 60 米」就管不住。"""
        for dark in (0, 8):
            with self.subTest(dark=dark):
                task = Task(stuck=1.4)
                task.at, task.dark = 18, dark
                rates, keys = task._flight_rates, task._flight_keys
                rates.level, rates.kind = 9.35, HANG
                book = AltitudeLedger(rates, keys)
                book.anchor(100., sigma=1., rest=True)

                def stalled(start, stop):
                    book.froze(start, stop)
                    return stop - start - GAME_STEP_S if any(keys.since(k) is not None for k in ("up", "down")) else None
                task._stall_hook = stalled
                task.press("space", 5., limit=module.STALL_S)
                hold = task._last_hold
                time.sleep(1.2)                                   # 松键以后还会滑一段
                self.assertGreater(hold.metres, 8.)
                self.assertAlmostEqual(book.value - 100., hold.metres, delta=4.)
                self.assertAlmostEqual(book.value - 100., hold.went, delta=4.)

    def test_gives_up_waiting_after_a_while(self):
        task = Task(stuck=.2)
        task.dark = 10 ** 6
        with patch.object(module, "BLIND_WAIT_S", .3):
            began = time.monotonic()
            task.press("ctrl", .5)
        self.assertLess(time.monotonic() - began, 1.5)

    def test_forward_is_let_go_too_and_pressed_again_later(self):
        task = Task(stuck=.8, holding=True)
        task._flight_keys.key("forward", True)
        task._hold_hook = lambda t: False
        task.press("space", .5)
        self.assertTrue(task.ups("w"))
        self.assertTrue(task._lifted)                             # _hold_forward 看到它就重新按下前进

    def test_foreground_game_uses_the_forced_release(self):
        """游戏在前台时没有助手：绕过「不在前台就不发」直接松。"""
        task = Task(stuck=.8, child=False)
        released, task.send_key_down, task.send_key_up = [], Mock(), Mock()
        with patch.object(KiboRouteTask, "_force_release", lambda self, key: released.append((time.monotonic(), key))):
            began = time.monotonic()
            task.press("ctrl", .5)
        self.assertEqual(["ctrl"], [key for _, key in released])
        self.assertLess(released[0][0] - began, .5)

    def test_quick_pictures_change_nothing(self):
        task = Task(stuck=.0)
        self.assertAlmostEqual(.4, task.press("ctrl", .4), delta=.12)
        self.assertEqual(1, len(task.ups("ctrl")))
        self.assertEqual([], task.froze)


class ForwardTests(unittest.TestCase):
    """只按着前进时：一次取画面久久不回来，松开前进。"""

    def task(self, shooting, child=True):
        task = Task(stuck=0., child=child)
        task._shooting, task._holding = shooting, True
        return task

    def run_for(self, task, seconds):
        with patch.object(module, "FORWARD_PING_S", .02), patch.object(module, "BLIND_FORWARD_S", .1):
            KiboRouteTask._keep_forward(task)
            time.sleep(seconds)
            task._holding = False
            time.sleep(.05)

    def test_forward_is_released_when_a_picture_never_comes_back(self):
        task = self.task(time.monotonic())
        self.run_for(task, .3)
        self.assertEqual(1, len(task.ups("w")))
        self.assertTrue(task._lifted and KiboRouteTask._was_blind(task))
        self.assertIn("拿不到游戏画面", task.log_info.call_args.args[0])

    def test_auto_run_needs_one_more_tap(self):
        """长按前进两三秒游戏会自己一直往前，光松开不停。"""
        task = self.task(time.monotonic())
        task._forward_since = time.monotonic() - 10.
        self.run_for(task, .3)
        self.assertEqual(["key_up", "tap"], [cmd for _, cmd, key in task.calls if key == "w"])

    def test_slow_thinking_with_a_picture_in_hand_keeps_flying(self):
        """认字、重算路线要几秒：没在等画面，照旧替主线程打招呼。"""
        task = self.task(None)
        self.run_for(task, .2)
        self.assertEqual([], task.ups("w"))
        self.assertTrue(any(cmd == "ping" for _, cmd, _ in task.calls))
        self.assertFalse(KiboRouteTask._was_blind(task))

    def test_foreground_game_is_watched_too(self):
        task = self.task(time.monotonic(), child=False)
        with patch.object(KiboRouteTask, "_force_release", autospec=True) as release:
            self.run_for(task, .3)
        release.assert_called_once_with(task, "w")

    def test_pressing_again_after_the_picture_is_back(self):
        task = self.task(time.monotonic())
        self.run_for(task, .3)
        task._shooting, task._holding, task._child = None, True, task._child
        KiboRouteTask._hold_forward(task, True)
        self.assertEqual("key_down", [cmd for _, cmd, key in task.calls if key == "w"][-1])
        self.assertTrue(task._holding)
        task._holding = False

    def test_every_picture_is_timed(self):
        task = Task(stuck=0.)
        seen = []
        task.executor = SimpleNamespace(next_frame=lambda time_out: seen.append(task._shooting) or "画面")
        self.assertEqual("画面", module._short_capture(task))
        self.assertIsNotNone(seen[0])
        self.assertIsNone(task._shooting)


class LostTests(unittest.TestCase):
    """刚才拿不到画面，接着丢了定位：人停在原地，等认出来再走，不先升高也不闭眼往前滑。"""

    def fly(self, blind):
        import itertools
        from dataclasses import replace

        import numpy as np

        from src.kibo import route as r
        from src.kibo.route_sim import SimWorld
        world, said, ticks = SimWorld(), [], itertools.count()
        world.mounted = True
        nav = r.Navigator(lambda: replace(world.state(), fix=not 4 <= world.time < 7), Mock(), world.forward, world.recover,
                          world.sleep, lambda: world.time, said.append, tick=.25, on_frozen=Mock(), climb=world.sleep,
                          descend=world.sleep, flight=r.FlightHeight())
        nav.forward_held = lambda: world.holding
        nav.frame = lambda: np.full((180, 320), 50 + next(ticks) % 2, np.uint8)
        nav._exact_blind = Mock()
        nav.was_blind = (lambda: 4 <= world.time < 8) if blind else None
        held, forward = [], nav.forward

        def watched(on):
            if 4.3 <= world.time < 7:
                held.append(on)
            forward(on)
        nav.forward = watched
        nav.walk(r.Route("模拟段", "模拟", [r.Waypoint(0, 0), r.Waypoint(0, -300)], replay=True))
        return nav, said, held

    def test_waits_in_place_after_a_blind_spell(self):
        nav, said, held = self.fly(True)
        nav._exact_blind.assert_not_called()
        self.assertFalse(any(held))
        self.assertTrue(any("刚才拿不到画面" in line for line in said))

    def test_ordinary_loss_still_glides(self):
        nav, _, _ = self.fly(False)
        nav._exact_blind.assert_called()


if __name__ == "__main__":
    unittest.main()
