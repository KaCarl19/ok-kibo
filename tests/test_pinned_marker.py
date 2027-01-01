"""画面上的浮标钉在边上：那一只在镜头外面，浮标在画面上哪儿不说明方向。数是 2026-12-30 新芽实飞第 3 段的：真的只有一只，以前多标了一处「可能还有」。"""
import math
from types import SimpleNamespace
import unittest

import numpy as np

from apmap.bsm import kibo_screen
from src.kibo import look_down, screen_marker
from src.kibo.screen_marker import Spot

FIX = SimpleNamespace(region="xysg", x=4158., y=1806.)
SCALE = kibo_screen.METERS_PER_PIXEL["xysg"]
CAMERA = 313.                                   # 镜头朝西北
SHOWN = Spot(.226, 78, True, True)              # 左下角边上，写着 78 米，旁边有个小箭头
TRUE, FALSE = math.radians(-132.), math.radians(-95.5)          # 小地图上真的那个图标；小地图边上一个颜色像的图案


def at(way, metres=60.):
    return FIX.x + math.sin(way) * metres / SCALE, FIX.y - math.cos(way) * metres / SCALE, True


class PinnedTests(unittest.TestCase):
    def test_the_marks_know_they_are_pinned(self):
        """(217, 365) 是那张截图里的位置（960×540），正好在椭圆上；往里一点就不是。"""
        self.assertTrue(look_down.pinned((217 / 960 - .5) * 16 / 9, 365 / 540 - .5))
        self.assertFalse(look_down.pinned((300 / 960 - .5) * 16 / 9, 340 / 540 - .5))
        seen = [screen_marker.Seen(434, 730, .9, (0, 0), 78), screen_marker.Seen(700, 600, .9, (0, 0), 40)]
        look = screen_marker.look
        try:
            screen_marker.look = lambda *_a: seen
            spots = screen_marker.markers(np.zeros((1080, 1920, 3), np.uint8))
        finally:
            screen_marker.look = look
        self.assertEqual([(True, True), (True, False)], [(one.inside, one.pinned) for one in spots])
        self.assertFalse(Spot(.5, 10, True).pinned, "老的叫法不用改")

    def test_a_lookalike_on_the_rim_gets_no_metres_from_it(self):
        """只有一个颜色像的图案，加上钉在边上的浮标：两样都说不准方向，不算看到了一只。"""
        self.assertIsNone(kibo_screen.estimate(FIX, at(FALSE), CAMERA, SHOWN, single_channel=True))
        free = Spot(.226, 78, True)                  # 浮标跟着东西走的时候，两样对得上还是算
        self.assertIsNotNone(kibo_screen.estimate(FIX, at(FALSE), CAMERA, free, single_channel=True))

    def test_the_real_icon_behind_the_camera_keeps_its_metres(self):
        """真图标在左后方，和照浮标换算的方向差 53 度，以前配不上，几米白读了。"""
        self.assertEqual([SHOWN], kibo_screen.pair(FIX, [at(TRUE)], CAMERA, [SHOWN]))
        x, y, edge, source, _ = kibo_screen.estimate(FIX, at(TRUE), CAMERA, SHOWN)
        self.assertEqual((True, "画面测距＋小地图"), (edge, source))
        self.assertAlmostEqual(math.sqrt(78 ** 2 - kibo_screen.DROP_M ** 2), math.dist((x, y), (FIX.x, FIX.y)) * SCALE, delta=.5)
        self.assertAlmostEqual(TRUE, math.atan2(x - FIX.x, FIX.y - y), delta=.01)

    def test_one_far_below_ahead_is_pinned_at_the_bottom(self):
        """正前方低得多的那一只，浮标钉在画面最下边：横着的位置照样说得准，不当成「在两边」。只有一个颜色像的也算看到了。"""
        ahead, side = at(math.radians(CAMERA + 3.)), at(math.radians(CAMERA + 80.))
        low, right = Spot(.542, 65, True, True), Spot(.5 + .32, 62, True, True)
        self.assertEqual([low, None], kibo_screen.pair(FIX, [ahead, side], CAMERA, [low]))
        self.assertEqual([low, right], kibo_screen.pair(FIX, [ahead, side], CAMERA, [low, right]), "两只各有各的")
        self.assertIsNotNone(kibo_screen.estimate(FIX, ahead, CAMERA, low, single_channel=True))
        self.assertIsNone(kibo_screen.estimate(FIX, side, CAMERA, low, single_channel=True))
        self.assertIsNone(kibo_screen.estimate(FIX, ahead, None, low, single_channel=True), "不知道镜头朝哪边")

    def test_a_lookalike_right_behind_is_not_one(self):
        """只有一个颜色像的，差不多在正后方，浮标正好也钉在下边：以前把别的那一只的米数安给了它。"""
        behind, low = at(math.radians(CAMERA + 172.)), Spot(.52, 65, True, True)
        self.assertIsNone(kibo_screen.estimate(FIX, behind, CAMERA, low, single_channel=True))
        self.assertEqual([low], kibo_screen.pair(FIX, [behind], CAMERA, [low]), "整块图案都像的，正后方照样配得上")

    def test_left_is_not_right(self):
        """左右各一只，浮标钉在左右两边：各配各的。"""
        left, right = at(math.radians(CAMERA - 60.)), at(math.radians(CAMERA + 70.), 65.)
        marks = Spot(.5 - .302, 63, True, True), Spot(.5 + .308, 67, True, True)
        self.assertEqual(list(marks), kibo_screen.pair(FIX, [left, right], CAMERA, list(marks)))

    def test_one_right_ahead_does_not_take_a_pinned_marker(self):
        """正前方、不高不低的那一个在镜头里，浮标不会钉在左右两边：不是它的。"""
        ahead, shown = math.radians(CAMERA), Spot(.226, 78, True, True)
        far = kibo_screen._off(CAMERA, shown, 90, ahead)
        self.assertEqual(kibo_screen.AHEAD, far)
        self.assertEqual(0., kibo_screen._off(CAMERA, shown, 90, TRUE))
        self.assertEqual([None, shown], kibo_screen.pair(FIX, [at(ahead), at(TRUE)], CAMERA, [shown]))

    def test_two_icons_outside_stay_unpaired(self):
        """两只都在镜头外面，一个钉着的浮标说不清是谁的：宁可不要米数。"""
        self.assertEqual([None, None], kibo_screen.pair(FIX, [at(TRUE), at(math.radians(100.))], CAMERA, [SHOWN]))


if __name__ == "__main__":
    unittest.main()
