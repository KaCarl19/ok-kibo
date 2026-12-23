"""镜头低头多少度：放平是盲操作，平飞时用画面量到的来改正。"""
import math
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.kibo.camera_pitch import BIAS_DEG, CameraPitch, View, degrees, view_of
from src.kibo.camera_rate import Rates
from src.kibo.flight_motion import FlightKeys
from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask

NOMINAL = 7.


class PitchTest(unittest.TestCase):
    def setUp(self):
        self.pitch = CameraPitch()

    def feed(self, *values):
        for value in values:
            self.pitch.feed(value)

    def test_without_readings_trusts_the_levelling(self):
        self.assertAlmostEqual(NOMINAL + BIAS_DEG, self.pitch.now(NOMINAL))
        self.feed(13., 12.5)
        self.assertAlmostEqual(NOMINAL + BIAS_DEG, self.pitch.now(NOMINAL))
        self.assertEqual(0., self.pitch.now(0.))                       # 故意放平时就是平的

    def test_three_readings_that_agree_win(self):
        """实飞 20261222_115306 第 1212 秒那次放平：该低头 7 度，其实低了 13 度，一百多秒里升降的比例全用错。"""
        self.feed(11.7, 13., 12.5)
        self.assertAlmostEqual(12.5, self.pitch.now(NOMINAL))
        self.assertTrue(self.pitch.off(NOMINAL))

    def test_one_wild_reading_changes_nothing(self):
        self.feed(7.5, 8.1, 29.2, 7.8, -5.)
        self.assertAlmostEqual(7.8, self.pitch.now(NOMINAL))
        self.assertFalse(self.pitch.off(NOMINAL))
        self.assertTrue(self.pitch.proven(NOMINAL))

    def test_readings_that_disagree_prove_nothing(self):
        self.feed(2., 9., 16.)
        self.assertAlmostEqual(NOMINAL + BIAS_DEG, self.pitch.now(NOMINAL))
        self.assertFalse(self.pitch.proven(NOMINAL) or self.pitch.off(NOMINAL))

    def test_levelling_again_starts_over(self):
        self.feed(12.5, 12.5, 12.5)
        self.pitch.levelled()
        self.assertAlmostEqual(NOMINAL + BIAS_DEG, self.pitch.now(NOMINAL))

    def test_odd_values(self):
        self.feed(None, math.nan, math.inf, 80., -60.)
        self.assertAlmostEqual(NOMINAL + BIAS_DEG, self.pitch.now(NOMINAL))

    def test_horizon_to_degrees(self):
        self.assertAlmostEqual(0., degrees(.5))
        self.assertAlmostEqual(8.3, degrees(.375), delta=.05)
        self.assertAlmostEqual(16.95, degrees(.24), delta=.05)


class ViewTest(unittest.TestCase):
    """每度几像素只从这里拿：没量过照 12.5，量过照量到的，转的角度都一样。"""

    def test_never_measured_pushes_the_same_pixels_as_before(self):
        """实飞验证过的：抬 865 像素，弗利斯低头 104、新芽低头 212。"""
        view = view_of()
        self.assertEqual((865, 104, 212, 0, 1500), (view.level, view.look(.375), view.look(.24), view.look(.5), view.scaled(1500)))
        self.assertLess(view.look(.6), 0)
        self.assertFalse(view.measured)

    def test_same_angles_at_any_sensitivity(self):
        for rate in (5., 12.493, 25., 60.):
            with self.subTest(rate=rate):
                view = view_of(Rates(rate, rate, .01, 4), 13.)
                self.assertTrue(view.measured)
                for px, same in ((view.level, 865), (view.look(.375), 104), (view.look(.24), 212), (view.scaled(1500), 1500)):
                    self.assertAlmostEqual(same / 12.5, px / rate, delta=.6 / rate + .02)

    def test_the_setting_counts_only_until_measured(self):
        self.assertEqual(View(20., 20.), view_of(None, 20.))
        for bad in (-1, 1001., float("nan")):
            with self.assertRaises(ValueError):
                view_of(None, bad)


class TaskTest(unittest.TestCase):
    def task(self, look=104, **more):
        return SimpleNamespace(_owner_replay=True, _owner_pitch_px=look, _look_px=look, _camera_leveled=True, _holding=True,
                               _pressed=set(), _camera_pitch=CameraPitch(),
                               _level_camera=Mock(), next_frame=Mock(), log_info=Mock(), **more)

    def cruise(self, task, age):
        with patch.object(module, "_flight_settings", return_value={"视角放平(像素)": 1100}), \
                patch.object(module, "time", SimpleNamespace(monotonic=lambda: 1000.)):
            task._last_full_level = 1000. - age
            KiboRouteTask._cruise_camera(task)
        return task._level_camera.call_count

    def test_measured_camera_need_not_be_levelled_again(self):
        """每次重新放平要停四秒，一趟二十多次。量得准就不用。"""
        task = self.task()
        for value in (9.0, 9.3, 8.8):
            task._camera_pitch.feed(value)
        self.assertEqual(0, self.cruise(task, 95.))
        self.assertEqual(1000., task._last_full_level)                 # 过 90 秒再看
        self.assertEqual(0, task._pitch_off)
        self.assertEqual(0, self.cruise(task, 30.))

    def test_unmeasured_camera_is_levelled_every_90_seconds(self):
        self.assertEqual(1, self.cruise(self.task(), 95.))
        self.assertEqual(0, self.cruise(self.task(), 60.))

    def test_camera_found_off_is_levelled_at_once(self):
        task = self.task()
        for value in (14.4, 15., 14.6):
            task._camera_pitch.feed(value)
        self.assertEqual(1, self.cruise(task, 25.))
        task._level_camera.reset_mock()
        self.assertEqual(0, self.cruise(task, 10.))                    # 刚放平过，别反复来

    def test_reading_counts_only_in_steady_level_flight(self):
        """刚升降完那两三秒，画面散开的中心还跟着人往上往下走，不是镜头的角度。"""
        clock = [100.]
        keys = FlightKeys(clock=lambda: clock[0])
        task = self.task()
        task._flight_keys = keys
        reading = SimpleNamespace(horizon=.375, confidence=.9)
        keys.key("down", True)
        clock[0] = 102.
        keys.key("down", False)
        for now, count in ((103., 0), (104.4, 0), (104.6, 1)):
            clock[0] = now
            KiboRouteTask._note_pitch(task, reading, now)
            self.assertEqual(count, len(task._camera_pitch.seen))
        KiboRouteTask._note_pitch(task, SimpleNamespace(horizon=.375, confidence=.6), 110.)
        self.assertEqual(1, len(task._camera_pitch.seen))
        KiboRouteTask._camera_reset(task)                              # 传送过：之前量的不要，镜头差不多是平的
        self.assertEqual(0, len(task._camera_pitch.seen))
        self.assertEqual(0., KiboRouteTask._nominal_pitch(task))
        task._camera_leveled = False                                   # 开跑后还没放平过
        KiboRouteTask._note_pitch(task, reading, 110.)
        self.assertEqual(0, len(task._camera_pitch.seen))


class LevelTest(unittest.TestCase):
    """放平时抬多少、再低多少头。"""

    def level(self, owner=True, **state):
        moved = []
        task = SimpleNamespace(config={}, _holding=False, _hold_forward=Mock(), sleep=lambda s: None, next_frame=lambda: None,
                               _require_front=Mock(), log_info=Mock(), _child=Mock(call=lambda name, dx, dy: moved.append(dy)), **state)
        task._pitch = lambda px: moved.append(px)
        with patch.object(module, "_flight_settings", return_value={"视角放平(像素)": 1100}), \
                patch("src.kibo.camera_check.horizon", return_value=SimpleNamespace(row=.05, confidence=.8)), \
                patch("src.kibo.camera_check.yaw_offset", return_value=None):
            KiboRouteTask._level_camera(task, owner=owner)
        return task, sum(dy for dy in moved if dy < 0), moved[-1]

    def test_refly_by_real_terrain_looks_the_same_as_a_replay(self):
        """实飞 20261222_103841 补飞：多抬了 235 像素，镜头仰着十五度，升降推算却当它是平的，越飞越高。"""
        for state in (dict(_owner_replay=True, _owner_region="fls"), dict(_owner_replay=False, _exact_region="fls")):
            task, up, look = self.level(**state)
            self.assertEqual((-865, 104), (up, look))
            self.assertAlmostEqual(8.3, KiboRouteTask._nominal_pitch(task), delta=.1)

    def test_other_flights_know_the_camera_points_up(self):
        task, up, _ = self.level(_owner_replay=False)
        self.assertEqual(-1100, up)
        self.assertAlmostEqual(-18.8, KiboRouteTask._nominal_pitch(task), delta=.1)

    def test_lost_position_levels_without_looking_down(self):
        task, up, _ = self.level(owner=False, _owner_replay=False, _exact_region="xysg")
        self.assertEqual(-865, up)
        self.assertEqual(0., KiboRouteTask._nominal_pitch(task))


if __name__ == "__main__":
    unittest.main()
