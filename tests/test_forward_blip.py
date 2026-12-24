"""自己的桌面上按着前进：两秒松一下再按，不让游戏自己接着往前飞；主线程松了手，就不许再给按回去。"""
import threading
import time
import types
import unittest
from unittest import mock

from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask


class Keyboard:
    """真键盘：记下每一下，和这会儿按没按着。游戏里按满三秒就自己往前飞，松手也不停。"""
    def __init__(self):
        self.down, self.since, self.runaway, self.log = False, 0., False, []

    def press(self, key):
        self.down, self.since, self.runaway = True, time.monotonic(), False
        self.log.append("按")

    def release(self, key):
        self.runaway = self.down and time.monotonic() - self.since >= .3
        self.down = False
        self.log.append("松")


class BlipTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.multiple(module, BLIP_S=.15, BLIP_UP_S=.005, AUTO_RUN_S=.3, FORWARD_PING_S=.05))
        self.keys, self.front = Keyboard(), True
        task = self.task = KiboRouteTask.__new__(KiboRouteTask)
        task.config, task._holding, task._paused, task._child = {"前进键": "w"}, False, False, None
        task.log_info, task._require_front, task._game_front = mock.Mock(), lambda: None, lambda: self.front
        task.send_key_down, task.send_key_up = self.keys.press, lambda key: self.front and self.keys.release(key)
        task._executor = types.SimpleNamespace(interaction=types.SimpleNamespace(_key_controller=lambda key: (self.keys, key)))
        self.addCleanup(setattr, task, "_holding", False)

    def test_letting_go_stops_at_once_however_long_it_flew(self):
        self.task._hold_forward(True)
        time.sleep(.8)
        self.assertGreaterEqual(self.keys.log.count("按"), 3)
        self.task._hold_forward(False)
        self.assertFalse(self.keys.down)
        self.assertFalse(self.keys.runaway, "按满了三秒，松手以后自己接着飞")
        said = len(self.keys.log)
        time.sleep(.4)
        self.assertEqual(said, len(self.keys.log), "松了手就不再按")

    def test_it_still_counts_as_flying_straight_on(self):
        """松那一下，人还在往前飞。直飞满两秒才量速度、认方向的那几处照 _forward_since 算，跟着清零的话，自己的桌面上永远攒不满。"""
        begun = time.monotonic()
        self.task._hold_forward(True)
        time.sleep(.8)
        self.assertGreaterEqual(self.keys.log.count("按"), 3)
        self.assertAlmostEqual(begun, self.task._forward_since, delta=.1)
        said = self.keys.log.count("按")
        self.task._hold_forward(False)
        self.assertEqual(said, self.keys.log.count("按"), "没进自动前进，不用再补点一下")

    def test_never_pressed_again_after_the_main_thread_let_go(self):
        """松手正好撞上「松一下再按」：怎么凑，最后都得是松着的。"""
        for n in range(25):
            self.task._hold_forward(True)
            time.sleep(.14 + n * .004)
            self.task._hold_forward(False)
            time.sleep(.02)
            self.assertFalse(self.keys.down, n)
        time.sleep(.3)
        self.assertFalse(self.keys.down)

    def test_every_key_is_really_let_go_after_he_left(self):
        """正按着升降键时切出去、又点了停止：框架这时不发松开，首页却写着「按键都松开了」。"""
        self.task._executor.reset_scene = lambda **_: None
        self.task._executor.interaction.send_key_up = lambda key: self.front and self.keys.release(key)       # 框架的规矩
        del self.task.send_key_up                # 用真的
        self.task._pressed, self.task.sleep = set(), lambda seconds: setattr(self, "front", False)          # 按着的时候他切走了
        for name in ("space", "ctrl", "t"):
            self.front = True
            self.task._tap(name, .5)
            self.assertFalse(self.keys.down, name)

    def test_nothing_is_typed_into_another_window(self):
        self.task._hold_forward(True)
        self.front, before = False, len(self.keys.log)
        time.sleep(.5)
        self.assertEqual(before, len(self.keys.log))

    def test_still_let_go_every_two_seconds_after_he_came_back(self):
        """切出去过一次、回来接着飞：照样要隔一会儿松一下，不然按满三秒，下一次再切出去人又停不住。"""
        self.task._executor.check_enabled = lambda **_: None
        self.task._pressed, self.task._ai_on = {"w"}, False
        self.task._hold_forward(True)
        self.front = False
        threading.Timer(.3, lambda: setattr(self, "front", True)).start()
        self.task._wait_front()
        self.assertTrue(self.keys.down)
        time.sleep(.8)
        self.front = False                       # 又切出去、按了停止：这时补点不进去，只能松手
        self.task._force_release("w")
        self.assertFalse(self.keys.runaway, "按满了三秒，松手以后自己接着飞")

    def test_paused_means_hands_off(self):
        self.task._hold_forward(True)
        self.task._paused, before = True, len(self.keys.log)
        time.sleep(.5)
        self.assertEqual(before, len(self.keys.log))

    def test_let_go_while_the_framework_has_stopped_everything(self):
        """窗口有一截出了屏幕：框架把软件停了，游戏却还在最前面。主线程卡在里面，没人管往哪飞，不能还隔两秒就按一下。"""
        self.task._hold_forward(True)
        self.task._executor.paused = True
        time.sleep(.3)
        self.assertFalse(self.keys.down)
        said = len(self.keys.log)
        time.sleep(.5)
        self.assertEqual(said, len(self.keys.log))
        self.task._executor.paused = False
        self.task._hold_forward(True)
        self.assertTrue(self.keys.down, "主线程回来了，重新按下")

    def test_he_leaves_in_the_moment_between_the_two(self):
        """松开以后、按下以前他切走了，或者按了暂停、主线程松了手：这一下就不按，不然 W 按进他正用的程序里。人回来了再补上。"""
        def left():
            self.front = False

        def paused():
            self.task._paused = True

        def let_go():
            self.task._holding = False

        def lifted():
            self.task._lifted = True
        for name, leaves in dict(切走=left, 暂停=paused, 松了手=let_go, 别处松了=lifted).items():
            with self.subTest(name):
                self.front, self.task._paused, self.keys.log = True, False, []
                vars(self.task).pop("_lifted", None)
                self.task._hold_forward(True)
                real, self.keys.release = self.keys.release, lambda key: (real(key), leaves())
                time.sleep(.5)
                self.keys.release = real
                self.assertEqual((["按", "松"], False), (self.keys.log, self.keys.down))
                self.front, self.task._paused = True, False
                if name in ("切走", "暂停"):
                    time.sleep(.3)
                    self.assertGreaterEqual(self.keys.log.count("按"), 2, "人回来了，要接着往前飞")
                self.task._lifted = self.task._holding = False

    def came_back(self, *, lifted):
        """往前飞着，切出去又回来。lifted：切走的时候别的线程（取画面满 1 秒、暂停）先松过了。"""
        self.task._executor.check_enabled = lambda **_: None
        self.task._pressed, self.task._ai_on = {"w"}, False
        self.task._hold_forward(True)
        if lifted:
            KiboRouteTask._release_forward_blind(self.task)
        self.front = False
        threading.Timer(.3, lambda: setattr(self, "front", True)).start()
        self.task._wait_front()

    def test_after_another_thread_let_go_it_is_still_let_go_every_two_seconds(self):
        self.came_back(lifted=True)
        before = self.keys.log.count("松")
        time.sleep(.8)
        self.assertGreaterEqual(self.keys.log.count("松"), before + 3)

    def test_letting_go_is_real_even_when_another_thread_did_it_before(self):
        self.came_back(lifted=True)
        self.task._hold_forward(False)
        self.assertEqual((False, False), (self.keys.down, self.task._holding))
        self.task._pressed = {"w"}               # 主线程又按下的那一刻，别的线程记了一笔「松过了」
        self.task._hold_forward(True)
        self.task._lifted = True
        self.task._hold_forward(False)
        self.assertFalse(self.keys.down, "以为早松了，键还按着")

    def test_the_last_tap_waits_for_the_other_thread(self):
        """收尾补按一下再松，正撞上另一条线刚查完、正要按：最后都得是松着的。"""
        main, press, late = threading.current_thread(), self.keys.press, threading.Event()

        def slow(key):
            if threading.current_thread() is not main:
                late.set()
                time.sleep(.12)
            press(key)
        self.keys.press, self.task.send_key_down = slow, slow
        self.task._pressed = {"w"}
        self.task._hold_forward(True)
        self.assertTrue(late.wait(3))
        self.task._release_forward_hard()
        time.sleep(.3)
        self.assertEqual((False, False), (self.keys.down, self.task._holding))

    def test_noted_before_it_is_let_go(self):
        """月卡弹出来、换坐骑没成：先记下松了再松，不然另一条线等到锁的时候以为还按着，又给按回去。"""
        noted = []
        self.task._pressed, self.task._holding = {"w"}, True
        self.task._force_release = lambda key: noted.append(self.task._holding)
        self.task._mount_fallback(RuntimeError("没换成"), "换坐骑")
        self.assertEqual([False], noted)

    def test_nobody_watching_the_way_means_let_go(self):
        """主线程卡在一步里（算路、硬盘停住）：以前这条线替它一直按着往前飞，最长三分钟，首页还说「停在原地」。回来了再按上。"""
        self.enterContext(mock.patch.object(module, "FORWARD_KEEP_S", .4))
        self.task._pressed = {"w"}
        self.task._hold_forward(True)
        time.sleep(.8)
        self.assertEqual((False, True), (self.keys.down, self.task._lifted))
        said = len(self.keys.log)
        time.sleep(.4)
        self.assertEqual(said, len(self.keys.log), "没人看路就不再按")
        self.task._hold_forward(True)
        self.assertTrue(self.keys.down)
        self.task._hold_forward(False)

    def test_the_background_desktop_is_left_alone(self):
        self.task._child = mock.Mock()
        self.task._hold_forward(True)
        time.sleep(.5)
        self.assertEqual(["按"], self.keys.log)
        self.task._hold_forward(False)


if __name__ == "__main__":
    unittest.main()
