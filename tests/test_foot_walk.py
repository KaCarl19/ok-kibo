"""步行往返纯逻辑的模拟测试。不接游戏，不发输入。"""
import math
import unittest
from types import SimpleNamespace

from src.kibo import foot_walk as fw

SCALE = .25634765625


def line(east=-4.56, north=-1.64):
    return SimpleNamespace(relative_xyz=((0., 0., 0.), (east, -.1, north), (0., 0., 0.)))


class World:
    """镜头朝向 camera，W 沿镜头前方、S 沿反方向；定位按 2 像素取整。"""

    def __init__(self, camera=90., px_per_deg=9., heading_bias=12., origin=(4544., 1908.)):
        self.camera, self.gain, self.bias = camera, px_per_deg, heading_bias
        self.origin = origin
        self.east = self.north = 0.
        self.facing = 0.
        self.now = 0.
        self.released = 0
        self.calls = []
        self.lost = self.wall = self.refuse = False
        self.speed = fw.SPEED_M_S

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def fix(self):
        self.now += .05
        if self.lost:
            return None
        x = self.origin[0] + self.east / SCALE
        y = self.origin[1] - self.north / SCALE
        return 2 * round(x / 2), 2 * round(y / 2), (self.facing + self.bias) % 360

    def hold(self, name, seconds):
        self.calls.append((name, round(seconds, 3)))
        if self.refuse:
            return False
        self.now += seconds
        course = self.camera if name == "w" else self.camera + 180
        self.facing = course % 360
        metres = 0. if self.wall and seconds > .06 else self.speed * seconds + (fw.START_M if seconds > .06 else 0.)
        self.east, self.north = fw.simulate_offset(self.east, self.north, course, metres)
        return True

    def turn(self, pixels):
        self.calls.append(("turn", pixels))
        self.camera = (self.camera + pixels / self.gain) % 360
        return True

    def release(self):
        self.released += 1

    def run(self, target=None, origin=None, stopped=lambda: False):
        return fw.walk(target or line(), origin or self.origin, SCALE, self, stopped=stopped,
                       clock=self.clock, sleep=self.sleep)


class FootWalkTests(unittest.TestCase):
    def test_roundtrip_reaches_target_and_returns(self):
        """定位按约半米取整，个别组合会以 miss 或 cross 如实收场。绝大多数须完成，全部须停在起点附近。"""
        total = done = 0
        for camera in range(0, 360, 30):
            for gain in (9., -9., 3., 25.):
                for bias in (-6., 0., 6.):
                    world = World(camera=float(camera), px_per_deg=gain, heading_bias=bias)
                    result = world.run()
                    total += 1
                    self.assertIn(result.code, {"done", "cross", "miss"}, (camera, gain, bias))
                    self.assertLess(math.hypot(world.east, world.north), 2.2, (camera, gain, bias))
                    self.assertEqual(world.released, 1)
                    if result.code == "done":
                        done += 1
                        self.assertLessEqual(result.out_error_m, .6)
                        self.assertLessEqual(result.back_error_m, .6)
        self.assertGreaterEqual(done / total, .95)

    def test_large_heading_error_ends_safely(self):
        """朝向读数偏差很大时允许中止，但不得走远，且必须松键。"""
        for camera in range(0, 360, 45):
            for bias in (-25., 25.):
                with self.subTest(camera=camera, bias=bias):
                    world = World(camera=float(camera), heading_bias=bias)
                    result = world.run()
                    self.assertIn(result.code, {"done", "cross", "miss"})
                    self.assertLess(math.hypot(world.east, world.north), fw.MAX_LEG_M + 2)
                    self.assertEqual(world.released, 1)

    def test_return_leg_uses_back_only(self):
        world = World()
        result = world.run()
        self.assertEqual(result.code, "done")
        legs = [e["leg"] for e in result.events if "leg" in e]
        self.assertEqual(legs, sorted(legs, key=("out", "back").index))
        first_back = next(i for i, c in enumerate(world.calls) if c[0] == "s")
        self.assertFalse(any(c[0] == "w" for c in world.calls[first_back:]))

    def test_stops_and_releases(self):
        cases = {
            "lost": lambda w: setattr(w, "lost", True),
            "blocked": lambda w: setattr(w, "wall", True),
            "refused": lambda w: setattr(w, "refuse", True),
            "jump": lambda w: setattr(w, "speed", 40.),
        }
        for code, arrange in cases.items():
            with self.subTest(code=code):
                world = World(camera=250., heading_bias=0.)
                arrange(world)
                result = world.run()
                self.assertEqual(result.code, code)
                self.assertEqual(world.released, 1)

    def test_origin_mismatch_sends_nothing(self):
        world = World()
        result = world.run(origin=(4560., 1908.))
        self.assertEqual(result.code, "origin")
        self.assertEqual(world.calls, [])
        self.assertEqual(world.released, 1)

    def test_cancel_before_any_input(self):
        world = World()
        result = world.run(stopped=lambda: True)
        self.assertEqual(result.code, "cancelled")
        self.assertEqual(world.calls, [])

    def test_rejects_bad_lines(self):
        for bad in (line(8., 0.), line(.1, .1),
                    SimpleNamespace(relative_xyz=((0., 0., 0.), (1., 0., 1.))),
                    SimpleNamespace(relative_xyz=((0., 0., 0.), (1., 0., 1.), (1., 0., 0.))),
                    SimpleNamespace(relative_xyz=((0., 0., 0.), (float("nan"), 0., 1.), (0., 0., 0.)))):
            world = World()
            result = world.run(target=bad)
            self.assertEqual(result.code, "line")
            self.assertEqual(world.calls, [])
            self.assertEqual(world.released, 1)

    def test_no_input_library_in_module(self):
        import ast
        import pathlib
        tree = ast.parse(pathlib.Path(fw.__file__).read_text(encoding="utf8"))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertLessEqual(names, {"__future__", "dataclasses", "math"})


class MeasuredWalkTests(unittest.TestCase):
    def test_variable_gain_and_distinct_rates(self) -> None:
        class MeasuredWorld(World):
            def turn(self, pixels: int) -> bool:
                self.gain = 9. + 21. * min(1., abs(pixels) / 750.)
                return super().turn(pixels)

            def hold(self, name: str, seconds: float) -> bool:
                rate = 7.32 if name == "w" else 6.58
                self.speed = rate - (fw.START_M / seconds if seconds > .06 else 0.)
                return super().hold(name, seconds)

        done = 0
        for camera in range(0, 360, 30):
            for bias in (-20., -10., 0., 10., 20.):
                world = MeasuredWorld(camera=float(camera), heading_bias=bias)
                result = world.run()
                self.assertEqual(world.released, 1)
                for leg in ("out", "back"):
                    self.assertLessEqual(sum(e.get("leg") == leg for e in result.events), 10)
                if result.code == "done":
                    done += 1
                    self.assertLessEqual(result.out_error_m, .6)
                    self.assertLessEqual(result.back_error_m, .6)
                    self.assertLessEqual(math.hypot(world.east, world.north), .6 + math.sqrt(2) * SCALE)
                else:
                    self.assertIsNotNone(result.issue)
        self.assertGreater(done, 0)


if __name__ == "__main__":
    unittest.main()
