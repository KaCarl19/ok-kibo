import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.tasks.KiboRouteTask import KiboRouteTask


class LandedTakeoffTest(unittest.TestCase):
    def make(self, texts):
        task = Mock()
        task._landed_check = 0
        task._landed_tries = 0
        task._holding = False
        task._mounted.return_value = True
        task._flight = SimpleNamespace(grounded=0, height=40., level=3., last_anchor=1)
        task._landed = KiboRouteTask._landed.__get__(task)
        task._takeoff_if_landed = KiboRouteTask._takeoff_if_landed.__get__(task)
        task.ocr = Mock(side_effect=[[SimpleNamespace(name=t)] for t in texts])
        return task

    def spot(self):
        return SimpleNamespace(mounted=True, located=True, region="xysg", x=5760, y=4378, m_per_px=1.)

    def test_fly_only_probe_return_and_miss(self):
        from test_route_v7 import TouchProbeTest
        for result, seconds in (("下探已触地", 18.8), ("下探未触地", 15.)):
            with self.subTest(result=result):
                probe = TouchProbeTest()
                probe.setUp()
                probe.task._fly_only = True
                probe.nav._climb = Mock()
                with patch.object(KiboRouteTask, "_descend_probe", return_value=(result, seconds, probe.sample)):
                    self.assertTrue(probe.run_probe())
                self.assertTrue(probe.nav.takeoff_pending)
                if result == "下探已触地":
                    # 回升上限 = 巡航目标 + 35（主人贴地飞，实跑 150 米来回下探）
                    self.assertAlmostEqual(probe.flight.floor_pending, min(150, probe.flight.target + 35))
                else:
                    probe.nav._climb.assert_called_once_with(10. / probe.flight.up, hover=True)
                    self.assertFalse(any(c.args == (True,) for c in probe.task._hold_forward.call_args_list))

    def test_scan_before_hover_return(self):
        from src.kibo.route import FlightHeight, Navigator, Route, Waypoint
        from src.kibo.route_sim import SimWorld
        for scan_time in (1., 8.):
            world = SimWorld()
            world.mounted = True
            flight = FlightHeight(target=50, floor_pending=150)
            scans, climbs = [], []
            def scan(state):
                self.assertFalse(world.holding)
                scans.append(world.time)
                return world.time - scans[0] < scan_time
            def climb(seconds):
                climbs.append((seconds, world.time, world.holding))
                world.sleep(seconds)
            nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep, lambda: world.time,
                            Mock(), flight=flight, climb=climb, tick=.25)
            nav.scan_near = scan
            nav.walk(Route("测试", "模拟", [Waypoint(0, 0)]))
            self.assertEqual([c[0] for c in climbs], [50/8, (150-50)/8])
            self.assertTrue(all(not c[2] for c in climbs))
            self.assertAlmostEqual(climbs[1][1] - scans[0], min(3., scan_time), delta=.26)
            self.assertEqual((flight.floor, flight.floor_pending, flight.height), (150, 0, 150))

    def test_hop_counts_as_failure(self):
        task = self.make(["起飞", "下降", "起飞", "起飞"])
        with patch("time.monotonic", return_value=10), patch("time.sleep"):
            self.assertTrue(task._takeoff_if_landed(self.spot(), now=10))
            self.assertFalse(task._takeoff_if_landed(self.spot(), now=12))
        task.log_info.assert_any_call("起飞后又落回原地，按跳跃算")
        self.assertEqual((task._takeoff_fail[0], task.send_key.call_count), (2, 4))

    def test_ladder_summon_escape_giveup(self):
        task = self.make(["起飞"] * 12)
        sample = self.spot()
        task._last_landing = ("xysg", 5760, 4378)
        task._last_transfer = ("xysg", 5750, 4370)
        with patch("time.sleep"):
            for n, double_taps in enumerate([1, 2, 2, 2, 3, 3], 1):
                task._landed_check = 0
                self.assertFalse(task._takeoff_if_landed(sample))
                self.assertEqual(task.send_key.call_count, 2 * double_taps)
                self.assertEqual(task._tap.call_count, 3 if n >= 3 else 0)
                if n == 4:
                    self.assertTrue(task._flight.takeoff_escape)
                    self.assertEqual(task._landed_check, 0)
        self.assertEqual([c.args[0] for c in task._tap.call_args_list], ["t", "s", "space"])
        self.assertTrue(task._flight.takeoff_blocked)
        self.assertEqual(task._takeoff_traps, [task._last_landing])
        self.assertEqual(task._takeoff_bad, {task._last_transfer})

    def test_moving_resets_counter(self):
        task = self.make(["起飞"] * 8)
        sample = self.spot()
        with patch("time.sleep"):
            for _ in range(4):
                task._landed_check = 0
                sample.x += 50
                task._takeoff_if_landed(sample)
                self.assertEqual(task._takeoff_fail[0], 1)
        self.assertEqual(task.send_key.call_count, 8)

    def test_old_claim_resets_counter(self):
        task = self.make(["起飞", "下降", "起飞", "起飞"])
        with patch("time.monotonic", return_value=10), patch("time.sleep"):
            self.assertTrue(task._takeoff_if_landed(self.spot(), now=10))
            self.assertFalse(task._takeoff_if_landed(self.spot(), now=19))
        self.assertEqual(task._takeoff_fail[0], 1)

    def test_double_space_when_landed(self):
        task = self.make(["双击空格起飞", "下降"])
        self.assertTrue(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10))
        self.assertEqual([c.args[0] for c in task.send_key.call_args_list], ["space", "space"])
        self.assertAlmostEqual(task._flight.height, 1.2 * 8.)  # 双击起飞跃起高度

    def test_no_action_in_air(self):
        task = self.make(["唤回奇波Z"])
        self.assertFalse(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10))
        task.send_key.assert_not_called()
        self.assertEqual(task._flight.height, 40.)

    def test_dismount_and_long_press_after_two_failed_double_taps(self):
        task = self.make(["双击空格起飞"] * 5 + ["下降"])
        task.config = {"长按空格时长(秒)": 1.2}
        for attempt in range(3):
            task._landed_check = 0
            self.assertEqual(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10), attempt == 2)
            self.assertEqual(task._flight.grounded, int(attempt == 2))
        task._hold_forward.assert_called_with(False)
        self.assertEqual([c.args for c in task._tap.call_args_list], [("t", 0.08), ("s", 1.0), ("space", 1.5)])
        self.assertEqual(task.send_key.call_count, 4)

    def test_takeoff_holds_position_and_rejects_reentry(self):
        task = self.make(["双击空格起飞", "下降"])
        task._holding = True
        sample = SimpleNamespace(mounted=True)
        task.sleep.side_effect = lambda _: self.assertFalse(task._takeoff_if_landed(sample))
        task._level_camera.side_effect = lambda: task._hold_forward.assert_called_with(False)
        self.assertTrue(task._takeoff_if_landed(sample))
        task._hold_forward.assert_called_with(True)
        self.assertEqual(task._flight.grounded, 1)

    def test_throttled_and_needs_mount(self):
        task = self.make(["双击空格起飞"] * 5 + ["下降"])
        self.assertFalse(task._takeoff_if_landed(SimpleNamespace(mounted=False), now=10))
        task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10)
        self.assertFalse(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=11))
        self.assertEqual(task.ocr.call_count, 2)


if __name__ == "__main__":
    unittest.main()
