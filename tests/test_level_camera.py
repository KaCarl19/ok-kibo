import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from src.kibo import camera_rate
from src.kibo.camera_check import Horizon
from src.kibo.camera_pitch import LEVEL_DEG, RATE
from src.kibo.camera_rate import Rates
from src.kibo.route import Navigator, PitchDriftWatchdog, Route, Waypoint
from src.kibo.route_sim import SimWorld
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask, _level_repeat_metrics, _level_sides
from tools.check_camera_rate import Camera


class Angles(Camera):
    """不画画面的假镜头，只报现在低头几度。"""
    def draw(self, yaw, pitch):
        return np.array([[[yaw, pitch, self.t]]])


class SoftBottom(Angles):
    """最底下九度是软的：往下推的只有一成多算数，往上推的全算。照 2026-12-24 自己的桌面上量的样子。"""
    SOFT, KEEP = 61., 1 / 14

    def push(self, dx, dy):
        before = self.want[1]
        super().push(dx, dy)
        if dy > 0 and self.want[1] > self.SOFT:
            top = max(before, self.SOFT)
            self.want[1] = min(70., top + (max(0., before + dy / self.rate[1] - top)) * self.KEEP)


class LevelCameraTests(unittest.TestCase):
    """压到底、看准了、再抬上来。要快（以前 3.6 秒），又不能停在半路。"""

    def level(self, rate=RATE, up=1040, region="fls", blind=False, measured=True, task=None, camera=Angles, **options):
        game = camera(yaw=rate, pitch=rate, busy=.03, **options)
        task = Mock(_level_doubt=None) if task is None else task
        task.reset_mock()
        task.configure_mock(_holding=True, config={"视角放平(像素)": up}, sleep=game.sleep, next_frame=game.grab, _owner_replay=False, _exact_region=region,
                            _camera_rates=Rates(rate, rate, 0., 4) if measured else None, _rates_due="", _owner_horizon=.5)
        task._child.call.side_effect = lambda name, dx, dy: game.push(dx, dy)
        with patch.object(camera_rate, "see", lambda frame: frame[0, 0]), \
                patch.object(camera_rate, "still", lambda a, b: not blind and a is not None and abs(a[1] - b[1]) < .5), \
                patch.object(camera_rate, "stays", lambda a, b: None if blind or a is None or b is None else bool(abs(a[1] - b[1]) < .3)), \
                patch.object(module, "time", Mock(monotonic=game.clock)), \
                patch("src.kibo.camera_check.horizon", return_value=Horizon(.05, 1.)), \
                patch("src.kibo.camera_check.yaw_offset", return_value=None):
            KiboRouteTask._level_camera(task)
        self.assertEqual(task._hold_forward.call_args_list, [call(False), call(True)])
        self.assertTrue(task._camera_leveled)
        return game, task._recorder.flight.call_args.kwargs

    def test_from_anywhere_in_about_a_second(self):
        for rate in (5., RATE, 40., 78.):
            for tilt in (-70., -13., 8., 70.):
                with self.subTest(rate=rate, tilt=tilt):
                    game, row = self.level(rate, tilt=tilt)
                    self.assertAlmostEqual(70. - LEVEL_DEG, game.now[1], delta=.2)
                    self.assertTrue(row["level_limit_detected"])
                    self.assertLess(game.t, 1.45)
                    self.assertLessEqual(max(abs(dy) for _, dy in game.pushes), 2000)          # 助手一次最多收这么多

    def test_uneven_or_lost_pushes_do_not_stop_it_halfway(self):
        """每一下多转少转一成，再丢掉其中一下：最多差抬的时候丢的那一小下。"""
        whole = len(self.level()[0].pushes)
        for lost in (None, *range(whole)):
            with self.subTest(lost=lost):
                game, _ = self.level(tilt=-70., shaky=.09, luck=lost or 0, lose=() if lost is None else (lost,))
                self.assertAlmostEqual(70. - LEVEL_DEG, game.now[1], delta=2.5 if lost is None else 7.5)

    def test_a_soft_bottom_is_proven_the_first_time(self):
        """压得越狠陷得越低：只压回一小截回不到刚才那么低，每次都当没放平、重来五遍，白花七秒。"""
        for tilt in (-60., 0., 40.):
            game, row = self.level(tilt=tilt, camera=SoftBottom)
            self.assertTrue(row["level_proven"], tilt)
            self.assertLess(game.t, 1.6)

    def test_waits_while_the_picture_is_frozen(self):
        """游戏卡住时交出来的是同一张画面，不能当成「一动不动，到底了」。"""
        for number in range(1, 4):
            with self.subTest(number=number):
                game, row = self.level(tilt=-70., stale=(number, number + 1))
                self.assertAlmostEqual(70. - LEVEL_DEG, game.now[1], delta=.2)
                self.assertTrue(row["level_limit_detected"])

    def test_a_game_that_ignores_the_mouse_for_a_while_is_not_at_the_bottom(self):
        """2026-12-23 实飞三趟：刚骑上坐骑，游戏有一阵不理鼠标，往下压的全丢了；画面没动被当成到底，再抬 69 度，成了仰头看天。
        看着天，下降时画面不动，又被当成碰到地面，高度一下子错了 28 米。"""
        for until in np.arange(.05, 1.6, .05):
            for tilt in (-8., 0., 12., 60.):
                with self.subTest(until=until, tilt=tilt):
                    game, row = self.level(tilt=tilt, deaf=(0., until))
                    self.assertAlmostEqual(70. - LEVEL_DEG, game.now[1], delta=.2)
                    self.assertTrue(row["level_proven"])
                    self.assertLess(game.t, until + 2.8)

    def test_a_game_that_puts_the_camera_back_is_noticed(self):
        """骑上去以后游戏自己把镜头摆回身后：还在试着推的时候摆的，都要从头再来。已经在往上抬了才摆的看不出来，还没见过。"""
        for when in np.arange(.05, .7, .05):
            with self.subTest(when=when):
                game, row = self.level(tilt=0., reset=((when, 5.),))
                self.assertAlmostEqual(70. - LEVEL_DEG, game.now[1], delta=.2)
                self.assertTrue(row["level_proven"])

    def test_when_it_cannot_be_proven_it_says_so_and_levels_again_soon(self):
        """怎么试都没看见镜头跟着转：照样往下做，但是过一会儿再放平一次，这段时间不许靠画面判断碰没碰到地。"""
        game, row = self.level(tilt=0., deaf=(0., 99.), task=(task := Mock()))
        self.assertFalse(row["level_proven"])
        self.assertLess(game.t, 8.)
        self.assertAlmostEqual(game.t - 90 + module.OWNER_RELOOK_S, task._last_full_level, delta=.3)       # 每 90 秒放平一次，这回十来秒以后就再来
        self.assertGreater(task._level_doubt, game.t + 90., "平直飞着才轮得到放平，实飞隔过 39 到 90 秒：没放成之前都不许信点地")
        game, row = self.level(tilt=0., deaf=(0., 99.), task=task)                 # 连着两次都看不准，就照平常的间隔，不然一直停下来放平
        self.assertAlmostEqual(game.t, task._last_full_level, delta=.3)
        self.assertGreater(task._level_doubt, game.t + 90)
        game, row = self.level(tilt=0., task=task)
        self.assertIsNone(task._level_doubt)

    def test_scenery_it_cannot_read_takes_no_longer_than_before(self):
        """水面、大雾里看不准，或者一直没有画面：推了两倍多，就当到底了。"""
        game, row = self.level(blind=True)
        self.assertAlmostEqual(70. - LEVEL_DEG, game.now[1], delta=.2)
        self.assertFalse(row["level_limit_detected"])
        self.assertLess(game.t, 3.6)
        task = Mock(config={"视角放平(像素)": 1040}, _owner_replay=False, _exact_region="fls", _rates_due="", _holding=False)
        task.next_frame.return_value = None
        with patch("src.kibo.camera_check.horizon", return_value=Horizon(.05, 1.)), patch("src.kibo.camera_check.yaw_offset", return_value=None), \
                patch.object(module, "time", Mock(monotonic=lambda: 100.)):
            KiboRouteTask._level_camera(task)
        self.assertFalse(task._recorder.flight.call_args.kwargs["level_limit_detected"])

    def test_other_flights_keep_the_same_angle_at_any_sensitivity(self):
        """不是回放也不是按真实地形飞的，照设置里的像素抬；那个数是照每度 12.5 像素定的，换个灵敏度还是仰 13 度。"""
        for rate in (6., RATE, 30.):
            with self.subTest(rate=rate):
                self.assertAlmostEqual(70. - 1040 / RATE, self.level(rate, region=None)[0].now[1], delta=.3)

    def test_zero_up_sends_no_inputs(self):
        task = Mock()
        task.config = {"视角放平(像素)": 0}
        KiboRouteTask._level_camera(task)
        task._child.call.assert_not_called()
        task._hold_forward.assert_not_called()
        self.assertFalse(task._camera_leveled)

    def test_repeatability_records_only_sides_and_alternates(self):
        task = Mock()
        task.config = {"视角放平(像素)": 1100}
        sample = replace(SimWorld().state(), mounted=True)
        frame = np.zeros((100, 200, 3), np.uint8)
        frame[40:] = 128
        task._level_camera.return_value = frame
        with TemporaryDirectory() as tmp, patch("src.tasks.KiboRouteTask.Path", return_value=Path(tmp)):
            KiboRouteTask._level_repeat_test(task, lambda: sample)
            files = list(Path(tmp).glob("*/*.png"))
            self.assertEqual(len(files), 6)
            for path in files:
                saved = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
                np.testing.assert_array_equal(saved, _level_sides(frame))
                self.assertEqual(saved.shape, (60, 100))
        task._hold_forward.assert_called_once_with(False)
        self.assertEqual(task._level_camera.call_args_list, [call()]*6)
        self.assertIn("15 对", task.log_info.call_args_list[0].args[0])
        shifted = np.roll(frame, 5, axis=0)
        difference, shift = _level_repeat_metrics([_level_sides(frame), _level_sides(shifted)])
        self.assertAlmostEqual(difference, 128*5/60)
        self.assertEqual(shift, 5)


class PitchWatchTests(unittest.TestCase):
    def test_threshold_interrupt_pending_and_cooldown(self):
        watch = PitchDriftWatchdog()
        for t in range(6):
            self.assertIsNone(watch.update(t, 9.4, 10., True))
        for t in range(6, 10):
            self.assertIsNone(watch.update(t, 9., 10., True))
        self.assertEqual(watch.update(10, 9., 10., True), "pending")
        self.assertIsNone(watch.update(11, 9., 10., False))
        for t in range(12, 16):
            self.assertIsNone(watch.update(t, 9., 10., True))
        self.assertEqual(watch.update(16, 9., 10., True), "pending")
        self.assertEqual(watch.update(17, 9., 10., True), "level")
        for t in range(18, 47):
            self.assertIsNone(watch.update(t, 9., 10., True))

    def test_navigation_triggers_next_tick_only_on_clean_unobstructed_flight(self):
        for mode in ("直飞", "关闭", "未按前进", "转向", "爬升", "定位中断", "定位低分", "有墙", "正常速度"):
            with self.subTest(mode=mode):
                world = SimWorld()
                world.mounted = True
                levels, alerts = [], []
                def sleep(dt):
                    if world.holding:
                        speed = 8 if world.time < 8 or mode == "正常速度" else 7
                        world.y -= dt * speed
                    world.time += dt

                def state():
                    sample = world.state()
                    if mode == "定位低分":
                        return replace(sample, score=.4)
                    return replace(sample, fix=False) if mode == "定位中断" and int(world.time) % 3 == 2 else sample

                def tick(_):
                    if mode == "爬升":
                        nav.climb_grace = world.time + 1

                nav = Navigator(state, lambda _: None, world.forward, self.fail, sleep,
                                lambda: world.time, lambda m: alerts.append((world.time, m)),
                                tick=.25, takeoff=0., climb=sleep, on_tick=tick, avoidance=False,
                                straight_controls=lambda: mode != "转向",
                                wall_sample=lambda *args: mode == "有墙",
                                pitch_relevel=None if mode == "关闭" else lambda: levels.append(world.time))
                nav.forward_held = lambda: world.holding and mode != "未按前进"
                nav.walk(Route("直飞", "模拟", [Waypoint(0, -300)]), teleported=True,
                         visit=lambda _: world.time >= 20)
                suspects = [t for t, msg in alerts if msg == "怀疑视角漂移，重新放平"]
                if mode == "直飞":
                    self.assertEqual(len(levels), 1)
                    self.assertEqual(levels, [suspects[0] + nav.tick])
                    self.assertGreaterEqual(suspects[0], 12.)
                else:
                    self.assertEqual((levels, suspects), ([], []))
                if mode == "关闭":
                    self.assertIsNone(nav.vmg)
