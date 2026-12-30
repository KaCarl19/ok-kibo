"""小地图上那块浅色扇形：镜头朝哪边。画面都是画出来的，不用真实截图。"""
import math
import time
import unittest
from types import SimpleNamespace as NS

import cv2
import numpy as np

from src.kibo.camera_check import view_yaw
from src.kibo.map_service import MapService         # noqa: F401  地图那一套的路径由它接好
from src.kibo.route import VIEW_KEEP_S, VIEW_LAG_S, MotionDirection
from bsm.heading import VIEW_FADE, VIEW_RINGS, estimate_view
from bsm.locator import CENTER, FRAME_SIZE, RADIUS


def land(seed, edges=14):
    """一张假的底图：几块颜色不同的地，几条路。"""
    chance, (w, h) = np.random.default_rng(seed), FRAME_SIZE
    page = np.full((h, w, 3), chance.integers(40, 150, 3), np.uint8)
    for _ in range(edges):
        at, size = tuple(int(v) for v in chance.integers(0, w, 2)), int(chance.integers(12, 60))
        cv2.circle(page, at, size, tuple(int(v) for v in chance.integers(30, 190, 3)), -1, cv2.LINE_AA)
    for _ in range(3):
        a, b = (tuple(int(v) for v in chance.integers(0, w, 2)) for _ in range(2))
        cv2.line(page, a, b, (90, 170, 180), 5, cv2.LINE_AA)
    return page


def lit(page, yaw, half=49.5):
    """朝 yaw 那边盖上由里到外变淡的白扇形。"""
    y, x = np.mgrid[:page.shape[0], :page.shape[1]].astype(np.float32)
    far, way = np.hypot(x - CENTER[0], y - CENTER[1]), np.degrees(np.arctan2(x - CENTER[0], CENTER[1] - y))
    inside = np.clip((half - np.abs((way - yaw + 180) % 360 - 180)) * np.maximum(far, 1.) * math.pi / 180 + .5, 0., 1.)       # 扇边一个像素宽
    fade = np.interp(far, [*VIEW_RINGS, 104.], [*VIEW_FADE[:, 0] * 1.12, 0.]) * inside
    return np.clip(262. - (262. - page.astype(np.float32)) * np.exp(-fade)[:, :, None], 0, 255).astype(np.uint8)


class ViewTests(unittest.TestCase):
    def test_reads_where_the_camera_looks(self):
        off = []
        for seed in range(12):
            page = land(seed)
            for yaw in (seed * 31. % 360, (seed * 31. + 170.) % 360):
                got = estimate_view(lit(page, yaw))
                self.assertIsNotNone(got, (seed, yaw))
                off.append(abs((got - yaw + 180) % 360 - 180))
        self.assertLess(np.median(off), 1.5)
        self.assertLess(max(off), 5.)

    def test_says_nothing_without_a_fan(self):
        """底图上碰巧有两条差不多角度的边，也不能当成扇形。"""
        self.assertLessEqual(sum(estimate_view(land(seed)) is not None for seed in range(40)), 2)
        self.assertIsNone(estimate_view(np.zeros((FRAME_SIZE[1], FRAME_SIZE[0], 3), np.uint8)))

    def test_whole_screens_of_any_size(self):
        from bsm.calibrate import prior_circle
        mini = lit(land(3), 200.)
        for w, h in ((1920, 1080), (1280, 720), (2560, 1440)):
            x, y, r = prior_circle(w, h)
            zoom, screen = r / RADIUS, np.zeros((h, w, 3), np.uint8)
            affine = np.float32([[zoom, 0, x - CENTER[0] * zoom], [0, zoom, y - CENTER[1] * zoom]])
            cv2.warpAffine(mini, affine, (w, h), dst=screen, flags=cv2.INTER_AREA if zoom < 1 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_TRANSPARENT)
            got = view_yaw(screen)
            self.assertIsNotNone(got, (w, h))
            self.assertLess(abs(got - 200.), 4., (w, h))
        for nothing in (None, {}, np.zeros((0, 0, 3), np.uint8)):
            self.assertIsNone(view_yaw(nothing))


class GlanceTests(unittest.TestCase):
    """飞行那边：转完以后拍的画面才算数，箭头跟不上的时候照它。"""

    def at(self, view, taken, heading=0.):
        return NS(located=True, m_per_px=.5, x=0., y=0., region="图", heading=heading, view=view, view_at=time.time() - (self.now - taken))

    def test_only_pictures_taken_after_the_turn_count(self):
        look, self.now = MotionDirection(), 100.
        look.keen = True
        self.assertEqual(30., look.glance(self.now, self.at(30., 99.9)))
        self.assertEqual(30., look.correct(250.), "箭头是坐骑的身子，刚转过弯跟不上")
        look.turn(90., 100.)
        self.assertEqual(120., look.view, "转了多少先加上")
        self.now = 100.2
        self.assertEqual(120., look.glance(self.now, self.at(30., 100. + VIEW_LAG_S / 2)), "转之前拍的那张还是老方向")
        self.assertEqual(118., look.glance(self.now, self.at(118., 100. + 2 * VIEW_LAG_S)))
        self.now = 100.2 + VIEW_KEEP_S + 1.
        self.assertIsNone(look.glance(self.now, NS()), "太久没量到的不信")
        self.assertEqual(77., look.correct(77.))

    def test_a_big_turn_is_not_made_twice(self):
        """12-29 实机第 6、12 程：镜头转过去了，箭头还停在老地方，照它又补了四五下 45 度，兜了个大圈。"""
        from src.kibo.exact_follow import ExactFollow
        look, self.now = MotionDirection(), 100.
        look.keen = True
        nav = NS(direction=look, _exact_course=None)
        look.glance(self.now, self.at(150., 99.9))
        self.assertEqual(-150., ExactFollow.exact_turn(nav, 0., 150.))
        look.turn(-150., 100.)
        for heading in (150., 140., 90., 20.):
            self.assertEqual(0., ExactFollow.exact_turn(nav, 0., look.correct(heading)), heading)
        look.view = None
        self.assertEqual(-45., ExactFollow.exact_turn(nav, 0., 150.), "量不出来的照旧看箭头，一次最多四十五度")


if __name__ == "__main__":
    unittest.main()
