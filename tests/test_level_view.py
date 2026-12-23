"""放平镜头：压到底要亲眼看准，不能照推出去的就当到了。假镜头只报现在低头几度，时间照推了几下、等了多久走。"""
import unittest

from src.kibo import level_view
from src.kibo.camera_pitch import LEVEL_DEG


class Camera:
    """只能从俯 70 度转到仰 70 度。deaf：这段时间不理鼠标。reset：(什么时候, 几度)，游戏自己把镜头摆回去。late：画面晚一拍。lose：第几下推的丢了。"""

    def __init__(self, tilt=0., *, deaf=(0., 0.), reset=None, late=0., lose=(), blind=False):
        self.pitch, self.deaf, self.reset, self.late, self.lose, self.blind = tilt, deaf, reset, late, lose, blind
        self.t, self.pushes, self.past = 0., [], [(0., tilt)]

    def push(self, degrees):
        self.pushes.append(degrees)
        self.wait(min(12, max(1, abs(degrees) * 12.5 / 20)) * .017)
        if not self.deaf[0] <= self.t < self.deaf[1] and len(self.pushes) - 1 not in self.lose:
            self.pitch = max(-70., min(70., self.pitch + degrees))
            self.past.append((self.t, self.pitch))

    def wait(self, seconds):
        self.t += seconds
        if self.reset and self.t >= self.reset[0]:
            self.pitch, self.reset = self.reset[1], None
            self.past.append((self.t, self.pitch))

    def look(self):
        self.wait(.08)
        return [pitch for t, pitch in self.past if t <= max(0., self.t - self.late)][-1]

    def same(self, a, b):
        return None if self.blind else abs(a - b) < .3


class LevelViewTests(unittest.TestCase):
    def level(self, up=0., **camera):
        camera = Camera(**camera)
        proven = level_view.level(camera.push, camera.look, camera.wait, up, camera.same)
        return camera, proven

    def right(self, camera, up=0., delta=.01):
        self.assertAlmostEqual(LEVEL_DEG - 70. + up, camera.pitch, delta=delta)

    def test_from_anywhere_in_about_a_second(self):
        for tilt in (-70., -13., 8., 70.):
            for up in (0., -8., -28., 10.):
                with self.subTest(tilt=tilt, up=up):
                    camera, proven = self.level(up, tilt=tilt)
                    self.assertTrue(proven)
                    self.right(camera, up)
                    self.assertLess(camera.t, 1.6)

    def test_a_game_that_ignores_the_mouse_for_a_while(self):
        """刚切界面、电脑又忙的时候，游戏有一阵不理鼠标：推的全丢了，画面一动不动，不能当成到底了。"""
        for until in (.1, .4, .8, 1.2, 1.5, 2.):
            for tilt in (-8., 5., 20., 60.):
                with self.subTest(until=until, tilt=tilt):
                    camera, proven = self.level(-8., tilt=tilt, deaf=(0., until))
                    self.assertTrue(proven)
                    self.right(camera, -8.)
                    self.assertLess(camera.t, until + 3.2)          # 碰巧白压一遍，再好好压一遍

    def test_a_game_that_puts_the_camera_back(self):
        """还在试着推的时候，游戏自己把镜头摆回身后：从头再来。"""
        for when in (.1, .3, .5, .7, .9):
            with self.subTest(when=when):
                camera, proven = self.level(tilt=0., reset=(when, 5.))
                self.assertTrue(proven)
                self.right(camera)

    def test_one_push_is_lost(self):
        for lost in range(3):
            with self.subTest(lost=lost):
                camera, proven = self.level(tilt=30., lose=(lost,))
                self.assertTrue(proven)
                self.right(camera)

    def test_the_picture_comes_a_little_late(self):
        for late in (.05, .1, .15, .2, .3):
            with self.subTest(late=late):
                camera, proven = self.level(tilt=20., late=late)
                self.assertTrue(proven)
                self.right(camera)
                self.assertLess(camera.t, 2.2)

    def test_it_never_turns(self):
        """怎么推都不动：照实说没看准，也不会一直试下去。"""
        camera, proven = self.level(tilt=0., deaf=(0., 99.))
        self.assertFalse(proven)
        self.assertLess(camera.t, 9.)

    def test_scenery_that_cannot_be_read(self):
        """水面、大雾里看不出挪没挪：再压也看不出来，试两遍就算了。镜头照样放到那里。"""
        camera, proven = self.level(-8., tilt=40., blind=True)
        self.assertFalse(proven)
        self.right(camera, -8.)
        self.assertLess(camera.t, 4.)

    def test_no_picture_at_all(self):
        camera = Camera(30.)
        self.assertFalse(level_view.level(camera.push, lambda: None, camera.wait))
        self.right(camera)


if __name__ == "__main__":
    unittest.main()
