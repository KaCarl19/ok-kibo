import math
import unittest

from src.kibo.route import Navigator, Route, Waypoint, calibrate_turn
from src.kibo.route_sim import SimWorld


class NavigationTest(unittest.TestCase):
    def test_passed_waypoint_keeps_forward(self):
        world = SimWorld()
        releases = []
        progress = []

        def forward(on):
            if not on:
                releases.append(world.y)
            world.forward(on)

        nav = Navigator(world.state, self.fail, forward, self.fail, world.sleep,
                        lambda: world.time, self.fail, tick=1, arrive_m=.1)
        route = Route("空中", "模拟", [Waypoint(0, y) for y in (-2, -5, -10)])
        nav.walk(route, progress=lambda lap, index: progress.append((index, round(world.y))))
        self.assertEqual(progress, [(0, 0), (1, -5), (2, -5)])
        self.assertEqual(len(releases), 1)
        self.assertAlmostEqual(releases[0], -10)

    def walk(self, world, points, sensitivity=8):
        logs = []
        nav = Navigator(world.state, lambda deg: world.move_mouse_relative(round(deg * sensitivity)),
                        world.forward, world.recover, world.sleep, lambda: world.time, logs.append)
        nav.walk(Route("测试", "模拟", [Waypoint(*p) for p in points], arrive_m=4))
        self.assertFalse(world.holding)
        return logs

    def test_courses(self):
        for config in (5.6, 8, 10.4):
            for missing in (0.2, 1):
                for points in ([(0, 44)], [(0, -40), (45, -40)]):
                    with self.subTest(config=config, missing=missing, points=points):
                        world = SimWorld(noise=8, missing=missing)
                        world.yaw = 155
                        self.assertFalse(self.walk(world, points, config))
                        self.assertLessEqual(math.dist((world.x, world.y), points[-1]), 4)
                        self.assertLess(world.time, 38)
                        self.assertLess(world.total_turn, 430)

    def test_recovery(self):
        world = SimWorld(obstacle=lambda w: w.recoveries == 0)
        self.walk(world, [(0, -35)])
        self.assertEqual(world.recoveries, 1)
        self.assertLessEqual(math.dist((world.x, world.y), (0, -35)), 4)
        world = SimWorld(obstacle=lambda w: True)
        logs = self.walk(world, [(0, -35), (0, 0)])
        self.assertIn("跳过", logs[-1])
        self.assertEqual(world.recoveries, 3)
        self.assertLess(world.time, 24)

    def test_far_start(self):
        world = SimWorld()
        with self.assertRaisesRegex(ValueError, "起点"):
            self.walk(world, [(61, 0)])
        self.assertEqual(world.time, 0)
        self.assertEqual(world.total_turn, 0)

    def test_calibration(self):
        for ratio in (7, 11):
            world = SimWorld(px_per_deg=ratio)
            value = calibrate_turn(world.state, world.forward, world.move_mouse_relative, world.sleep)
            self.assertAlmostEqual(value, ratio)
            self.assertFalse(world.holding)
        for world in (SimWorld(missing=1), SimWorld(px_per_deg=40)):
            with self.assertRaises(ValueError):
                calibrate_turn(world.state, world.forward, world.move_mouse_relative, world.sleep)
            self.assertFalse(world.holding)

    def flight(self, world, points, logs, laps=1, visit=lambda s: False):
        world.press("space", 1.2)
        def remount():
            if world.mounted:
                world.press("t", .08)
            world.press("space", 1.2)

        nav = Navigator(world.state, lambda deg: world.move_mouse_relative(deg * 8),
                        world.forward, self.fail, world.sleep, lambda: world.time, logs.append,
                        tick=.2, climb=lambda sec: world.press("space", sec),
                        reverse=lambda sec: world.press("s", sec),
                        mount=remount)
        nav.walk(Route("飞行", "模拟", [Waypoint(*p) for p in points], arrive_m=2),
                 laps=laps, visit=visit)

    def test_low_and_tall_obstacles(self):
        for height, level in [(8, "L1"), (100, "L2")]:
            with self.subTest(height=height):
                world = SimWorld(obstacles=[(0, -30, 3, height)])
                logs = []
                self.flight(world, [(0, -52)], logs)
                self.assertTrue(logs[-1].startswith(level), logs)
                self.assertLessEqual(math.hypot(world.x, world.y+52), 2)

    def test_dismount(self):
        world = SimWorld()
        logs = []
        dropped = False
        def visit(state):
            nonlocal dropped
            if world.y < -18 and not dropped:
                world.press("t", 0)
                dropped = True
        self.flight(world, [(0, -55)], logs, visit=visit)
        self.assertTrue(world.mounted)
        self.assertEqual(logs, ["L3 重新上坐骑"])

    def test_no_mount_zone_walks_then_mounts(self):
        world = SimWorld()
        logs = []
        def mount():
            if world.y > -15:  # 村口：上不了坐骑
                world.sleep(1)
                return False
            world.press("space", 1.2)
            return True
        nav = Navigator(world.state, lambda deg: world.move_mouse_relative(deg * 8),
                        world.forward, self.fail, world.sleep, lambda: world.time, logs.append,
                        tick=.2, climb=lambda sec: world.press("space", sec) if world.mounted else world.sleep(sec),
                        reverse=lambda sec: world.press("s", sec), mount=mount)
        nav.walk(Route("村口", "模拟", [Waypoint(0, -55)], arrive_m=2))
        self.assertTrue(world.mounted)
        self.assertLessEqual(math.hypot(world.x, world.y+55), 2)
        self.assertTrue(any("上不了坐骑" in line for line in logs), logs)
        self.assertNotIn("脱困失败，跳过该途径点", logs)

    def test_consecutive_skips(self):
        world = SimWorld(obstacle=lambda w: True)
        logs = []
        from src.kibo.route import TransferRemainder
        with self.assertRaises(TransferRemainder) as caught:
            self.flight(world, [(0, -30), (0, -55), (0, -80)], logs)
        self.assertEqual(caught.exception.index, 2)
        self.assertEqual(sum("30 米" in msg for msg in logs), 1)
        self.assertEqual(sum("跳过" in msg for msg in logs), 3)
        self.assertTrue(any("跳过" in msg or "判定被困" in msg for msg in logs))
        self.assertFalse(world.holding)

    def test_next_lap_hint(self):
        world = SimWorld(obstacles=[(0, -32, 2, 8)])
        logs = []
        self.flight(world, [(0, -50), (0, 0)], logs, laps=2)
        self.assertEqual(sum("提前爬升" in msg for msg in logs), 1)

    def test_misread_arrow_does_not_circle(self):
        # 箭头 25% 的时候读错：靠实际移动方向纠正，不该绕圈
        world = SimWorld(glitch=.25)
        logs = []
        self.flight(world, [(0, -60), (60, -60), (60, 0)], logs)
        self.assertLess(world.total_turn, 2000)  # 不纠正时约 5000 度

    def test_turn_without_obstacle(self):
        world = SimWorld()
        logs = []
        self.flight(world, [(0, -32), (28, -32), (0, -32)], logs)
        self.assertFalse(logs)


class FrozenFixTests(unittest.TestCase):
    def test_frozen_state_pauses_turning_and_requests_restart(self):
        from src.kibo.route import Navigator, Route, Waypoint
        from src.kibo.apmap_client import MapState
        clock = [0.0]
        turns, logs, restarts = [], [], []
        frozen = MapState("模拟", 0.0, 0.0, 90.0, 1, True, 1, None, 0, True)  # 一直同一个结果
        nav = Navigator(lambda: frozen if clock[0] < 8 else MapState("模拟", 0., -50., 90., 1, True, 1, None, 8, True), turns.append, lambda on: None, lambda: None,
                        lambda s: clock.__setitem__(0, clock[0] + s), lambda: clock[0], logs.append,
                        tick=.2, on_frozen=lambda: restarts.append(1))
        from src.kibo.route import Stuck
        nav.walk(Route("r", "模拟", [Waypoint(0, -50)], arrive_m=2), teleported=True)
        self.assertEqual(restarts, [1])
        self.assertLessEqual(len(turns), 8)  # 卡住后不再继续转
        self.assertIn("定位结果卡住不动，暂停转向，等定位恢复", logs)


class LostFixTests(unittest.TestCase):
    def test_lost_fix_restarts_locator_then_counts_as_stuck(self):
        from src.kibo.route import Navigator, Route, Stuck, Waypoint
        from src.kibo.apmap_client import MapState
        clock = [0.0]
        logs, restarts = [], []
        lost = MapState(None, None, None, None, None, False, None, None, 0, None)
        stops = []
        nav = Navigator(lambda: lost, lambda d: None, lambda on: stops.append(clock[0]), lambda: None,
                        lambda s: clock.__setitem__(0, clock[0] + s), lambda: clock[0], logs.append,
                        tick=.2, on_frozen=lambda: restarts.append(clock[0]))
        with self.assertRaises(Stuck):  # 不再直接 RuntimeError 停止跑图
            nav.walk(Route("r", "模拟", [Waypoint(0, -50)], arrive_m=2), teleported=True)
        self.assertEqual(len(restarts), 1)
        self.assertGreaterEqual(restarts[0], 5)
        self.assertGreaterEqual(clock[0] - restarts[0], 18)
        self.assertGreaterEqual(stops[0], 1.2)
        self.assertFalse(nav._restart_locator(restarts[0] + 19))
        self.assertIn("定位丢失 5 秒，重启定位", logs)

    def test_lost_during_frozen_restart_gets_one_recovery_window(self):
        from src.kibo.route import Navigator, Route, Stuck, Waypoint
        from src.kibo.apmap_client import MapState
        clock = [0.]
        restarts = []
        fix = MapState("模拟", 0., 0., 90., 1, True, 1, None, 0, True)
        lost = MapState(None, None, None, None, None, False, None, None, 0, None)
        restored = MapState("模拟", 0., -50., 90., 1, True, 1, None, 32, True)
        nav = Navigator(lambda: restored if clock[0] >= 32 else (lost if restarts else fix), lambda d: None, lambda down: None,
                        lambda: None, lambda s: clock.__setitem__(0, clock[0] + s),
                        lambda: clock[0], lambda msg: None, tick=.2,
                        on_frozen=lambda: restarts.append(clock[0]))
        nav.walk(Route("测试", "模拟", [Waypoint(0, -50)]), teleported=True)
        self.assertEqual(len(restarts), 2)
        self.assertGreaterEqual(clock[0] - restarts[0], 18)
