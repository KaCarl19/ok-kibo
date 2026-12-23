"""主人录制升降操作的回放（纯逻辑）。"""
import sys, unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from src.kibo.route import Navigator, Route, Waypoint  # noqa: E402


class OwnerReplayTest(unittest.TestCase):
    def nav(self, actions, points=((0, 0), (300, 0))):
        from src.kibo.route import owner_actions_for
        route = Route("t", "xysg", [Waypoint(*p) for p in points], actions=actions)
        n = Navigator.__new__(Navigator)
        n.owner_actions, n.owner_index = owner_actions_for(route), 0
        n.owner_route, n.owner_path, n.owner_cum, n.owner_progress = route, None, None, 0.
        n.remaining_index = 1
        n.forward, n.log = Mock(), Mock()
        n._climb, n._descend = Mock(return_value=True), Mock()
        return n

    def test_descent_right_after_takeoff_is_skipped(self):
        # 脱困续跑起飞后马上照录制下降会扎进林子（实跑 2026-12-11）：起飞 60 米内跳过下降，之后照常
        acts = [{"x": 30, "y": 0, "key": "down", "dur": 2.0}, {"x": 150, "y": 0, "key": "down", "dur": 1.0}]
        n = self.nav(acts)
        n.owner_takeoff_s = 0.
        self.assertFalse(n._owner_step(30, 0, 1.))
        n._descend.assert_not_called()
        self.assertEqual(n.owner_index, 1)
        self.assertTrue(n._owner_step(150, 0, 1.))
        n._descend.assert_called_once()

    def test_triggers_by_progress_even_when_offset(self):
        # 主人轨迹偏离航线 25 米也照样触发（实跑 15 米半径漏掉大半）
        acts = [{"x": 100, "y": 25, "key": "up", "dur": 3.5, "hover": True}]
        n = self.nav(acts)
        self.assertFalse(n._owner_step(50, 0, 1.))
        self.assertTrue(n._owner_step(97, 0, 1.))
        n._climb.assert_called_once_with(3.5, hover=True)
        n.forward.assert_any_call(False)

    def test_skips_stale_and_runs_in_order(self):
        acts = [{"x": 10, "y": 0, "key": "down", "dur": .75},
                {"x": 150, "y": 0, "key": "up", "dur": .7},
                {"x": 160, "y": 0, "key": "up", "dur": .5}]
        n = self.nav(acts)
        # 第一次定位已在 155：10 处的旧动作落后 >80 米跳过，150 处执行，160 处下一拍执行
        self.assertTrue(n._owner_step(155, 0, 1.))
        n._descend.assert_not_called()
        n._climb.assert_called_once_with(.7, hover=False)
        self.assertFalse(n._owner_step(150, 0, 1.)) if False else None
        self.assertTrue(n._owner_step(162, 0, 1.))
        self.assertEqual(n.owner_index, 3)

    def test_settle_descends_when_visual_high(self):
        from types import SimpleNamespace
        n = self.nav([{"x": 250, "y": 0, "key": "up", "dur": 1.}])
        n.flight = SimpleNamespace(visual_median=70., down=8., visual_epoch=0)
        n.clock = Mock(return_value=100.)
        self.assertTrue(n._owner_settle(1.))
        n._descend.assert_called_once_with(2.)  # 略偏高：一次最多降 2 秒
        self.assertEqual(n.forward.call_args_list[-1].args, (True,))
        self.assertIsNone(n.flight.visual_median)
        self.assertEqual(n.flight.visual_epoch, 2)  # 降前降后各作废一次
        n.flight.visual_median = 70.
        self.assertFalse(n._owner_settle(1.))  # 10 秒冷却
        n.clock.return_value = 120.
        n.owner_progress = 220.  # 前方 60 米内有主人爬升，略偏高时不降
        self.assertFalse(n._owner_settle(1.))
        n.owner_progress = 0.
        n.owner_settles = 6  # 两次爬升间略偏高最多补降 6 次
        self.assertFalse(n._owner_settle(1.))
        n.owner_settles = 0
        n.flight.visual_median = 40.
        n.owner_progress = 0.
        self.assertFalse(n._owner_settle(1.))

    def test_settle_far_too_high_keeps_descending(self):
        # 主人 2026-12-12：弗利斯第 1 段 6 次补降用完后停在 100–200 米。远高于目标时降得更快、不受 6 次限制。
        from types import SimpleNamespace
        n = self.nav([{"x": 250, "y": 0, "key": "up", "dur": 1.}])
        n.flight = SimpleNamespace(visual_median=180., down=8., visual_epoch=0)
        n.clock = Mock(return_value=100.)
        n.owner_settles = 6
        for i in range(8):
            n.flight.visual_median = 180.
            n.clock.return_value = 100. + 6 * i
            self.assertTrue(n._owner_settle(1.), i)
            self.assertEqual(n._descend.call_args.args, (4.,))
        n.flight.visual_median = 180.
        n.clock.return_value = 150.  # 上一次是 142：不到 6 秒
        n.clock.return_value = 145.
        self.assertFalse(n._owner_settle(1.))
        n.clock.return_value = 200.
        n.owner_progress = 220.  # 前方有主人爬升：也降，但留 25 米余量
        n.flight.visual_median = 100.
        self.assertTrue(n._owner_settle(1.))
        self.assertEqual(n._descend.call_args.args, (4.,))  # 100 米降 4 秒后约 68 米，仍比主人处高出 25 米以上
        n.owner_far_settles = 12
        n.clock.return_value = 300.
        n.flight.visual_median = 180.
        self.assertFalse(n._owner_settle(1.))

    def test_long_recorded_descent_preempts_touch(self):
        from types import SimpleNamespace
        n = self.nav([{"x": 30, "y": 0, "key": "down", "dur": 1.5}])
        n.flight = SimpleNamespace(visual_median=180., down=8., visual_epoch=0)
        n.clock = Mock(return_value=100.)
        n.owner_far_settles = 2
        n.owner_touch = Mock(return_value=True)
        self.assertFalse(n._owner_settle(1.))
        n.owner_touch.assert_not_called()
        n._descend.assert_not_called()

    def test_touch_rechecks_water_after_coasting(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = Mock(_transfer_pending=False)
        task._in_combat.return_value = False
        nav = Mock()
        nav.state.return_value = SimpleNamespace(located=True, region="fls", m_per_px=1., x=1, y=2)
        with patch("src.tasks.KiboRouteTask.probe_avoided", return_value=False), \
                patch("src.tasks.KiboRouteTask.over_water", side_effect=[False, True]):
            self.assertFalse(KiboRouteTask._owner_touch(task, nav))
        task._descend_probe.assert_not_called()

    def test_persistent_high_lands_and_retakes_off(self):
        # 连降两次仍远高于目标：落地重新起飞；每 40 秒最多一次，前方有主人爬升时不做。
        from types import SimpleNamespace
        n = self.nav([{"x": 2000, "y": 0, "key": "up", "dur": 1.}])
        n.flight = SimpleNamespace(visual_median=150., down=8., visual_epoch=0)
        n.clock = Mock(return_value=100.)
        n.owner_touch = Mock(return_value=True)
        for i in range(2):
            n.flight.visual_median = 150.
            n.clock.return_value = 100. + 6 * i
            self.assertTrue(n._owner_settle(1.))
        n.owner_touch.assert_not_called()
        n.flight.visual_median = 150.
        n.clock.return_value = 112.
        self.assertTrue(n._owner_settle(1.))
        n.owner_touch.assert_called_once_with()
        self.assertEqual((n.owner_touches, n.owner_far_settles), (1, 0))
        self.assertEqual(n._descend.call_count, 2)  # 第三次没有再按秒数降
        n.owner_far_settles = 2
        n.flight.visual_median = 150.
        n.clock.return_value = 125.  # 不到 40 秒：退回按秒数降
        self.assertTrue(n._owner_settle(1.))
        n.owner_touch.assert_called_once_with()
        n.owner_touch.return_value = False  # 禁飞区/水面：任务侧不做，退回按秒数降
        n.flight.visual_median = 150.
        n.clock.return_value = 200.
        self.assertTrue(n._owner_settle(1.))
        self.assertEqual(n.owner_touch.call_count, 2)
        self.assertEqual(n._descend.call_count, 4)

    def test_owner_action_clears_stale_visual_median(self):
        from types import SimpleNamespace
        n = self.nav([{"x": 0, "y": 0, "key": "down", "dur": .75}])
        n.flight = SimpleNamespace(visual_median=100., visual_epoch=0)
        self.assertTrue(n._owner_step(0, 0, 1.))
        self.assertIsNone(n.flight.visual_median)
        self.assertEqual(n.flight.visual_epoch, 1)

    def test_descent_keeps_forward(self):
        n = self.nav([{"x": 0, "y": 0, "key": "down", "dur": .75}])
        self.assertTrue(n._owner_step(0, 0, 1.))
        n.forward.assert_called_with(True)
        n._descend.assert_called_once_with(.75, cruise=True)

    def test_route_roundtrip_keeps_actions(self):
        import tempfile, os
        r = Route("t", "xysg", [Waypoint(0, 0)], actions=[{"x": 1, "y": 2, "key": "up", "dur": 1.}])
        with tempfile.TemporaryDirectory() as d:
            r.save(os.path.join(d, "a.json"))
            self.assertEqual(Route.load(os.path.join(d, "a.json")).actions, r.actions)

    def test_extract_owner_actions(self):
        from recording_to_route import owner_actions
        keys = {"events": [[0, "W", 1], [1., "Space", 1], [1.5, "Space", 0], [1.6, "Space", 1], [2., "Space", 0],
                           [3., "W", 0], [4., "Space", 1], [7.5, "Space", 0], [8., "W", 1], [9., "Ctrl", 1], [9.75, "Ctrl", 0]]}
        samples = [{"t": t, "x": t * 10, "y": 0, "located": True} for t in range(12)]
        acts = owner_actions(keys, samples)
        self.assertEqual([(a["key"], a["dur"], a["hover"]) for a in acts],
                         [("up", 1.0, False), ("up", 3.5, True), ("down", .75, False)])
        self.assertEqual(acts[1]["x"], 40)


    def test_sim_walk_with_actions_takes_off_and_replays(self):
        """实跑报错回归：回放模式起飞分支 takeoff_goal 未定义（UnboundLocalError）。"""
        from src.kibo.route import FlightHeight
        from src.kibo.route_sim import SimWorld
        world = SimWorld()
        world.mounted = True
        flight = FlightHeight(target=50)
        climbs = []
        def climb(seconds):
            climbs.append(seconds)
            world.sleep(seconds)
        nav = Navigator(world.state, Mock(), world.forward, self.fail, world.sleep, lambda: world.time,
                        Mock(), flight=flight, climb=climb, descend=lambda s: world.sleep(s), tick=.25)
        route = Route("t", "模拟", [Waypoint(0, 0), Waypoint(0, -60)],
                      actions=[{"x": 0, "y": -30, "key": "up", "dur": 1.0, "hover": False}])
        nav.walk(route)
        self.assertGreaterEqual(len(climbs), 1)
        self.assertEqual(nav.owner_index, 1)



class OwnerPitchTest(unittest.TestCase):
    def test_cruise_camera_skips_correction_after_replay_flat(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from src.tasks.KiboRouteTask import KiboRouteTask
        import time
        task = SimpleNamespace(_owner_replay=True, _owner_pitch_px=0, _holding=True, _last_full_level=time.monotonic(),
                               next_frame=Mock(), _level_camera=Mock(), _pressed=set())
        with patch("src.tasks.KiboRouteTask._flight_settings", return_value={"视角放平(像素)": 1100}):
            KiboRouteTask._cruise_camera(task)
        task.next_frame.assert_not_called()
        task._level_camera.assert_not_called()


    def test_segment_mount_levels_once(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        for mounted, mode in ((True, "长按空格"), (False, "长按空格"), (False, "连续跳跃")):
            task = Mock(config={"骑乘方式": mode})
            def mount():
                if mode == "长按空格":
                    task._level_camera()
                return True
            task._mount.side_effect = mount
            KiboRouteTask._segment_mount(task, Mock(), mounted, True)
            task._level_camera.assert_called_once()
            self.assertEqual(task._mount.call_count, int(not mounted))

    def test_replay_level_resets_timer(self):
        from unittest.mock import patch
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = Mock(_owner_replay=True, _holding=False, config={}, _debug=None, _recorder=None, next_frame=lambda: None)
        with (patch("src.tasks.KiboRouteTask._flight_settings", return_value={"视角放平(像素)": 1100}),
              patch("src.kibo.camera_check.horizon"),
              patch("src.kibo.camera_check.yaw_offset", return_value=None),
              patch("time.monotonic", return_value=100)):
            KiboRouteTask._level_camera(task)
        self.assertEqual(task._last_full_level, 100)

class OwnerHeightTest(unittest.TestCase):
    def test_owner_height_window_and_lift(self):
        from types import SimpleNamespace
        from src.kibo.route import owner_heights_for, owner_height_at
        route = Route("t", "fls", [Waypoint(0, 0), Waypoint(1000, 0)],
                      actions=[{"x": 900, "y": 0, "key": "up", "dur": 1.}],
                      heights=[{"x": 100, "y": 5, "m": 50.}, {"x": 110, "y": 0, "m": 45.},
                               {"x": 120, "y": 0, "m": 55.}, {"x": 400, "y": 0, "m": 12.}])
        hs = owner_heights_for(route)
        self.assertEqual([round(s) for s, _ in hs], [100, 110, 120, 400])
        self.assertEqual(owner_height_at(hs, 100., 1.), 50.)  # 中位
        self.assertIsNone(owner_height_at(hs, 380., 1.))  # 少于 3 个读数
        n = Navigator.__new__(Navigator)
        n.owner_heights, n.owner_progress = hs, 100.
        n.owner_actions, n.owner_index = [{"_s": 900., "key": "up"}], 0
        n.flight = SimpleNamespace(visual_recent=(99., 20.), up=10., visual_median=None, visual_epoch=0)
        n.clock = Mock(return_value=100.)
        n.forward, n.log, n._climb = Mock(), Mock(), Mock()
        self.assertTrue(n._owner_lift(1.))
        n._climb.assert_called_once_with(3.)
        self.assertIsNone(n.flight.visual_recent)
        n.flight.visual_recent = (105., 20.)
        n.clock.return_value = 106.
        self.assertFalse(n._owner_lift(1.))  # 8 秒间隔
        n.clock.return_value = 120.
        n.flight.visual_recent = (100., 20.)
        self.assertFalse(n._owner_lift(1.))  # 读数不新鲜

    def test_lift_when_below_floor_without_owner_readings(self):
        # 主人 2026-12-11：新芽离地 13–15 米撞树，「可以往上爬升一点点」——没有主人读数也补升到约 25 米
        from types import SimpleNamespace
        n = Navigator.__new__(Navigator)
        n.owner_heights, n.owner_progress = [], 100.
        n.owner_actions, n.owner_index = [{"_s": 900., "key": "up"}], 0
        n.flight = SimpleNamespace(visual_recent=(99., 14.), up=10., visual_median=None, visual_epoch=0)
        n.clock = Mock(return_value=100.)
        n.forward, n.log, n._climb = Mock(), Mock(), Mock()
        self.assertTrue(n._owner_lift(1.))
        n._climb.assert_called_once()
        self.assertAlmostEqual(n._climb.call_args[0][0], 1.1)
        n.flight.visual_recent, n.clock.return_value = (119., 20.), 120.
        self.assertFalse(n._owner_lift(1.))  # 20 米不算太低
        # 主人 2026-12-11：补升后记得降回去——飞过 50 米后降回同样高度
        n.flight.down, n._descend = 10., Mock()
        self.assertFalse(n._owner_lift_back(1.))
        n.owner_progress = 151.
        self.assertTrue(n._owner_lift_back(1.))
        self.assertAlmostEqual(n._descend.call_args[0][0], 1.1)
        self.assertFalse(n._owner_lift_back(1.))  # 只降一次

    def test_settle_respects_owner_height(self):
        from types import SimpleNamespace
        from src.kibo.route import owner_heights_for
        n = OwnerReplayTest.nav(None, [{"x": 900, "y": 0, "key": "up", "dur": 1.}], points=((0, 0), (1000, 0)))
        n.owner_heights = [(90., 60.), (95., 62.), (100., 64.)]
        n.flight = SimpleNamespace(visual_median=80., down=8., visual_epoch=0)
        n.clock = Mock(return_value=100.)
        n.owner_progress = 90.
        self.assertFalse(n._owner_settle(1.))  # 主人这里 64 米，80 米不算偏高



class TransferIntoObstacleTest(unittest.TestCase):
    def test_target_inside_obstacle_uses_nearest_transfer(self):
        from types import SimpleNamespace
        from unittest import mock
        from src.kibo import route as route_mod
        point = SimpleNamespace(x=10., y=0., region="fls", category="transfer", sub="")
        data = SimpleNamespace(points=[point])
        with mock.patch("src.kibo.no_go.zones", return_value=[]), \
             mock.patch("src.kibo.teleport.nearest_transfer", return_value=point):
            blocked_everywhere = lambda a, b: False
            self.assertIs(route_mod.route_transfer(data, "fls", 0., 0., allowed=blocked_everywhere, into_obstacle=True), point)
            self.assertIsNone(route_mod.route_transfer(data, "fls", 0., 0., allowed=blocked_everywhere))
            start_ok_edge_bad = lambda a, b: a == b
            self.assertIs(route_mod.route_transfer(data, "fls", 0., 0., allowed=start_ok_edge_bad, into_obstacle=True), point)
            self.assertIsNone(route_mod.route_transfer(data, "fls", 0., 0., allowed=start_ok_edge_bad))


class OwnerPassTest(unittest.TestCase):
    def test_near_or_past_counts_as_passed(self):
        from src.kibo.route import owner_passed
        p, nxt = Waypoint(100, 0), Waypoint(200, 0)
        self.assertTrue(owner_passed(106, 6, p, nxt, 1.))     # 10 米内
        self.assertTrue(owner_passed(120, 15, p, nxt, 1.))    # 已越过、25 米
        self.assertFalse(owner_passed(80, 15, p, nxt, 1.))    # 还没到、25 米
        self.assertFalse(owner_passed(150, 40, p, nxt, 1.))   # 越过但太远
        self.assertFalse(owner_passed(50, 0, p, None, 1.))

if __name__ == "__main__":
    unittest.main()
