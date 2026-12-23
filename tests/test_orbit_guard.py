import math
import unittest
from collections import deque
from dataclasses import replace
from unittest.mock import Mock

from src.kibo.route import Navigator, Route, Waypoint, Stuck, angle_diff
from src.kibo.route_sim import SimWorld


class DelayedWorld(SimWorld):
    def __init__(self, speed=14, continuous_yaw=True):
        super().__init__()
        self.continuous_yaw = continuous_yaw
        self.speed = speed
        self.history = deque(maxlen=400)
        self.next_fix = 0

    def move_mouse_relative(self, dx):
        # 保留连续同向转动的累计角度，模拟坐骑持续追赶镜头。
        self.yaw += dx / self.px_per_deg

    def state(self):
        if self.time >= self.next_fix:
            self.fix = next((p for p in reversed(self.history) if p[0] <= self.time - .5),
                            (self.time, self.x, self.y, self.heading))
            self.next_fix = self.time + .5
        _, x, y, heading = self.fix
        return replace(super().state(), x=x, y=y, heading=heading % 360)

    def sleep(self, seconds):
        steps = max(1, math.ceil(seconds / .025))
        dt = seconds / steps
        for _ in range(steps):
            self.time += dt
            if self.holding:
                delta = self.yaw - self.heading if self.continuous_yaw else angle_diff(self.yaw, self.heading)
                self.heading += max(-40 * dt, min(40 * dt, delta))
                self.x += self.speed * dt * math.sin(math.radians(self.heading))
                self.y -= self.speed * dt * math.cos(math.radians(self.heading))
            self.history.append((self.time, self.x, self.y, self.heading))


class OrbitTests(unittest.TestCase):
    def walk(self, world, target, arrive=10):
        self.logs = []
        self.skip = Mock()
        nav = Navigator(world.state, lambda deg: world.move_mouse_relative(round(deg * 8)),
                        world.forward, world.recover, world.sleep, lambda: world.time,
                        self.logs.append, tick=.35, arrive_m=arrive)
        nav.on_skip = self.skip
        nav.walk(Route("测试", "模拟", [Waypoint(*target)], arrive_m=arrive))

    def test_close_orbit(self):
        world = DelayedWorld()
        self.walk(world, (20, 5))
        self.assertIn("绕点打转，按已到达处理", self.logs)
        self.assertLess(world.time, 40)
        self.skip.assert_not_called()

    def test_wide_orbit(self):
        self.walk(DelayedWorld(), (25 * math.sin(math.radians(60)), -12.5), arrive=5)
        self.skip.assert_called_once()
        self.assertIn("绕点打转无进展，跳过该途径点", self.logs)

    def test_slow_progress(self):
        world = DelayedWorld(speed=.9)
        self.walk(world, (0, -25))
        self.assertGreater(world.time, 10)
        self.assertFalse(any("绕点打转" in msg for msg in self.logs))
        self.assertLessEqual(abs(world.y + 25), 10)

    def test_timeout_log(self):
        with self.assertRaises(Stuck):
            self.walk(DelayedWorld(continuous_yaw=False), (55, 5), arrive=1)
        self.assertIn("单个途径点 180 秒未到达", self.logs)

    def test_city_exit_once_and_only_when_far(self):
        for distance, expected in [(15, 0), (25, 1)]:
            with self.subTest(distance=distance):
                world = DelayedWorld(speed=.9)
                leave_city = Mock(return_value=True)
                nav = Navigator(world.state, lambda deg: world.move_mouse_relative(deg * 8), world.forward, self.fail, world.sleep,
                                lambda: world.time, self.fail, tick=.35, leave_city=leave_city)
                nav.walk(Route("测试", "模拟", [Waypoint(0, -distance)], arrive_m=10))
                self.assertEqual(leave_city.call_count, expected)

    def test_repeated_freezes_end_at_hard_deadline(self):
        world = SimWorld()
        def intermittent_fix():
            # 在远离目标的两个位置之间切换，每个位置冻结五秒。
            return replace(world.state(), x=12 * (int(world.time // 5) % 2), y=0)
        logs = []
        nav = Navigator(intermittent_fix, lambda deg: None, world.forward, world.recover, world.sleep,
                        lambda: world.time, logs.append, tick=.35, on_frozen=lambda: None,
                        avoidance=False)
        nav.forward_held = lambda: True
        with self.assertRaises(Stuck):
            nav.walk(Route("测试", "模拟", [Waypoint(0, 0), Waypoint(0, -100)], arrive_m=5))  # 放到 80 米大圈判定之外
        self.assertGreaterEqual(world.time, 240)
        self.assertLess(world.time, 241)
        self.assertIn("单个途径点 180 秒未到达", logs)
