"""最后十几米：转向、按多久前进、降多少，算得准、几步就到、到了就停。"""
import math
import random
import unittest

from src.kibo.spot_approach import Approach, press_seconds

SCALE = .2563


class Rider:
    """骑着飞的人：速度、刹车都不完全准，箭头有几度偏差，位置只到一像素。"""

    def __init__(self, seed, x, y, z, heading):
        self.r = random.Random(seed)
        self.x, self.y, self.z, self.heading = x, y, z, heading
        self.off, self.speed, self.fall = self.r.uniform(-4, 4), self.r.uniform(8.2, 9.8), self.r.uniform(6.5, 8.)

    def seen(self):
        return round(self.x), round(self.y), (self.heading + self.off + self.r.uniform(-2, 2)) % 360

    def do(self, what, much):
        if what == "turn":
            self.heading = (self.heading + much) % 360
        elif what == "forward":
            ramp = self.speed ** 2 / 20
            far = 20 * much ** 2 if much < self.speed / 20 else ramp + (much - self.speed / 20) * self.speed
            a = math.radians(self.heading)
            self.x, self.y = self.x + math.sin(a) * far / SCALE, self.y - math.cos(a) * far / SCALE
        elif what in ("up", "down"):
            self.z = max(self.floor, self.z + self.fall * much * (1 if what == "up" else -1))


class ApproachTests(unittest.TestCase):
    def test_press_time_matches_what_was_measured(self):
        """2026-12-22 实机：按 0.5 秒走 4.1 米，按 1 秒走 8.7 米。"""
        self.assertAlmostEqual(.5, press_seconds(4.1), delta=.05)
        self.assertAlmostEqual(1., press_seconds(8.7), delta=.05)
        self.assertAlmostEqual(0., press_seconds(0.), delta=.001)

    def test_gets_there_from_any_side_in_a_few_steps(self):
        worst = 0
        for seed in range(200):
            r = random.Random(seed)
            rider = Rider(seed, 1000 + r.uniform(-60, 60), 1000 + r.uniform(-60, 60), r.choice((118, 95)) + r.uniform(-3, 3), r.uniform(0, 360))
            approach = Approach((1000., 1000.), 100., SCALE, lambda way, metres: metres / 7.2)
            for n in range(1, 30):
                x, y, heading = rider.seen()
                beside = math.dist((rider.x, rider.y), (1000, 1000)) * SCALE > 2.
                rider.floor = 60. if beside else 100.                  # 蛋在 100 米高的石头顶上，旁边是 60 米的平地
                what, much = approach.step(x, y, heading, rider.z + r.uniform(-1.5, 1.5))
                if what == "there":
                    break
                self.assertFalse(what == "forward" and rider.z < 100, "比石头顶矮还往里走，会一头撞上")
                rider.do(what, much)
            worst = max(worst, n)
            self.assertLess(math.dist((rider.x, rider.y), (1000, 1000)) * SCALE, 1.6, seed)
            self.assertLess(rider.z - 100, 3., seed)
        self.assertLess(worst, 18)

    def test_the_number_on_the_icon_beats_the_guess(self):
        """正上方时蛋图标上的米数就是还差多高，比推算的准。"""
        approach = Approach((1000., 1000.), 100., SCALE, lambda way, metres: metres)
        what, much = approach.step(1000, 1000, 0., 104., read=12)
        self.assertEqual("down", what)
        self.assertAlmostEqual(12., much, delta=.8)
        self.assertEqual("there", approach.step(1000, 1000, 0., 109., read=0)[0])

    def test_height_not_known_stops_above_it(self):
        approach = Approach((1000., 1000.), 100., SCALE, lambda way, metres: metres)
        self.assertEqual("lost", approach.step(1000, 1000, 0., None)[0])


if __name__ == "__main__":
    unittest.main()
