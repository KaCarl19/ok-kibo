"""画面停住 = 碰到东西（still_watch）。位移序列取自 2026-12-22 标定飞行。"""
import unittest

import numpy as np

from src.kibo.still_watch import StillWatch


def run(values, step=.13, **options):
    """每隔 step 秒来一帧、和上一帧相比移动了 values 里那么多像素；返回每一帧的结果。"""
    feed = iter(values)
    watch = StillWatch(shift=lambda a, b: next(feed), **options)
    frame = np.zeros((108, 192, 3), np.uint8)
    out = []
    for k in range(len(values) + 2):          # 头两帧还没有够旧的画面可比
        out.append(watch.feed(frame, k * step))
    return watch, out[2:]


class StillWatchTest(unittest.TestCase):
    def test_landing_on_flat_ground(self):
        watch, out = run([42, 45, 47, 53, 44, 45, 49, 17, 12, 6, 3, 1, 0, 0, 0])
        self.assertTrue(watch.moved)
        self.assertEqual([0.] * 8, out[:8])
        self.assertGreater(out[-1], .5)
        self.assertGreaterEqual(out[11], .12)     # 镜头还没完全停稳就认出来了

    def test_climbing_away_slows_the_picture_gradually_but_never_counts(self):
        _, out = run([60, 55, 50, 46, 44, 40, 38, 35, 33, 31, 28, 25, 23, 21, 20, 19, 18, 17])
        self.assertEqual({0.}, set(out))

    def test_sliding_down_a_slope_keeps_moving(self):
        _, out = run([45, 46, 27, 43, 29, 24, 35, 27, 25, 13, 13, 14, 13, 20, 22, 14])
        self.assertLess(max(out), .3)

    def test_slower_and_stopped_are_told_apart(self):
        watch, out = run([42, 45, 47, 53, 44, 45, 9, 8])
        self.assertGreater(out[-1], 0.)
        self.assertFalse(watch.stopped)
        self.assertTrue(run([42, 45, 47, 53, 44, 45, 9, .8])[0].stopped)

    def test_nothing_ever_moved(self):
        watch, out = run([0, .3, .5, .2, 0, .1, 0, .2, 0, 0])
        self.assertFalse(watch.moved)
        self.assertGreater(out[-1], 1.)

    def test_forward_flight_asks_for_a_picture_that_really_stands_still(self):
        """实飞 20261222_103841：刚停下来升完、重新往前飞，画面比刚才慢很多但一直在动，被当成顶住。"""
        values = [45, 48, 44, 40, 9, 7, 8, 6, 7, 8, 9]
        self.assertGreater(max(run(values)[1]), .3)
        self.assertEqual({0.}, set(run(values, slowed=0.)[1]))
        self.assertGreater(run([45, 48, 9, .8, .5, .6, .4, .3], slowed=0.)[1][-1], .3)

    def test_unreadable_frames_say_nothing(self):
        watch, out = run([40, None, 41, None, 1, None, .5])
        self.assertEqual([0., None, 0., None], out[:4])
        self.assertIsNone(out[5])
        self.assertGreater(out[6], .2)
        self.assertIsNone(watch.feed(None, 99.))


if __name__ == "__main__":
    unittest.main()
