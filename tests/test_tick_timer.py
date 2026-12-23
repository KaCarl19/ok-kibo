import types
import unittest

from src.kibo.tick_timer import TickTimer


class TickTimerTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.timer = TickTimer(clock=lambda: self.now)

    def takes(self, seconds, value=None):
        def call(*args, **kwargs):
            self.now += seconds
            return value
        return call

    def test_only_slow_ticks_are_told(self):
        self.assertIsNone(self.timer.tick())
        self.now += .5
        self.assertIsNone(self.timer.tick())
        self.now += 1.5
        self.assertEqual({"一共": 1.5, "其余": 1.5}, self.timer.tick())

    def test_says_what_took_so_long(self):
        nav = types.SimpleNamespace(state=self.takes(.3, "位置"), frame=self.takes(2.), tick=.35, cloud=None)
        self.timer.attach(nav, {"state": "定位", "frame": "取画面", "tick": "不是函数", "cloud": "没有", "missing": "没有"})
        self.timer.tick()
        self.assertEqual("位置", nav.state())
        nav.state(); nav.frame(); self.now += .1
        self.assertEqual({"一共": 2.7, "取画面": 2., "定位": .6, "其余": .1}, self.timer.tick())
        self.assertEqual(["一共", "取画面", "定位", "其余"], list(self.slow_again(nav)))

    def slow_again(self, nav):
        nav.state(); nav.frame(); self.now += .1
        return self.timer.tick()

    def test_nested_calls_are_counted_once(self):
        inner = self.timer.wrap("里面", self.takes(1.))
        outer = self.timer.wrap("外面", lambda: (inner(), inner()))
        self.timer.tick()
        outer()
        self.assertEqual({"一共": 2., "外面": 2., "其余": 0.}, self.timer.tick())

    def test_errors_pass_through_and_are_timed(self):
        def broken():
            self.now += 1.4
            raise OSError("断了")
        self.timer.tick()
        with self.assertRaises(OSError):
            self.timer.wrap("坏的", broken)()
        self.assertEqual({"一共": 1.4, "坏的": 1.4, "其余": 0.}, self.timer.tick())

    def test_teleports_do_not_count_as_a_slow_tick(self):
        self.timer.tick()
        self.now += 26.
        self.timer.rest()
        self.assertIsNone(self.timer.tick())


if __name__ == "__main__":
    unittest.main()
