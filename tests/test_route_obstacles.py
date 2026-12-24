"""只用临时文件与合成导航，不接触玩家障碍记忆。"""
from dataclasses import replace
from concurrent.futures import wait
import itertools
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import route as r
from src.kibo.route_sim import SimWorld
from src.tasks import KiboRouteTask as task


class ObstacleMemoryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name) / "local.json"
        patched = patch.object(task, "OBSTACLE_FILE", self.file)
        patched.start()
        self.addCleanup(patched.stop)
        self.nav = n = r.Navigator.__new__(r.Navigator)
        n.owner_replay = True
        n.owner_route = r.Route("回放", "模拟", [r.Waypoint(0, 0), r.Waypoint(1000, 0)])
        n.owner_path, n.owner_cum = [(0, 0), (1000, 0)], [0., 1000.]
        n.owner_progress, n.remaining_index = 420., 1
        n.owner_actions, n.owner_index, n.owner_heights = [], 0, []
        n.flight = r.FlightHeight()
        n.clock = lambda: 100.
        n.sleep = Mock()
        n.forward, n.log, n._descend, n._climb = Mock(), Mock(), Mock(return_value=1.), Mock()
        n.owner_touch, n.takeoff_pending = Mock(return_value=True), False
        n.owner_cal_count = n.owner_cal_retry_s = n.owner_cal_s = 0
        n.owner_cal_unsafe_t = n.last_climb_end = n.owner_takeoff_s = 0.
        self.attach(n)

    def attach(self, nav):
        task.attach_obstacle_memory(nav, nav.log)
        self.addCleanup(nav.close_obstacles)

    def learn(self, x=500, y=0, scale=1):
        route = self.nav.owner_route
        job = self.nav.on_owner_obstacle((route.region, x, y), scale, route.name, 18, "持续受阻")
        if job:
            self.assertFalse(wait([job], timeout=3).not_done)
            self.nav.refresh_obstacles()

    def next_run(self):
        self.attach(self.nav)

    def confirm(self, x=500, y=0):
        self.learn(x, y)
        self.next_run()
        self.learn(x, y)

    def test_two_runs_required_and_scoped_to_segment_and_region(self):
        n = self.nav
        self.learn(scale=.5)
        self.learn(560, scale=.5)
        self.assertIsNone(n._owner_obstacle_ahead(1))
        self.assertEqual([v["count"] for v in r.load_obstacles(self.file)], [1])
        self.next_run()
        self.assertIsNone(n._owner_obstacle_ahead(1))
        self.learn(560, scale=.5)
        self.learn(561, scale=.5)
        self.assertEqual(n._owner_obstacle_ahead(1), 80)
        n.owner_route.name = "另一段"
        self.next_run()
        self.learn()
        self.assertIsNone(n._owner_obstacle_ahead(1))
        n.owner_route.region = "另一区"
        n.owner_route.name = "回放"
        self.next_run()
        self.learn()
        self.assertIsNone(n._owner_obstacle_ahead(1))
        rows = r.load_obstacles(self.file)
        self.assertEqual([(p["region"], p["x"], p["count"]) for p in rows],
                         [("模拟", 500, 2), ("模拟", 561, 1), ("模拟", 500, 1), ("另一区", 500, 1)])
        self.assertEqual(len(set(rows[0]["runs"])), 2)
        self.assertTrue(rows[0]["time"].endswith("+08:00"))
        self.assertEqual((rows[0]["segment"], rows[0]["point"]), ("回放", 18))
        self.assertTrue(any("清除方法" in c.args[0] and "跨趟确认 1" in c.args[0]
                            for c in n.log.call_args_list))

    def test_expired_legacy_and_duplicate_id_do_not_activate(self):
        from datetime import datetime, timedelta
        self.confirm()
        row, = r.load_obstacles(self.file)
        now = datetime.now(task.BEIJING)
        for invalid in (dict(row, time=(now - timedelta(days=30)).isoformat()),
                        dict(row, time=(now + timedelta(days=1)).isoformat()),
                        dict(row, time="损坏"), dict(row, runs=["a", "a"]),
                        dict(row, runs=["a"]), dict(row, runs=None), dict(row, segment=None),
                        {k: v for k, v in row.items() if k != "runs"}):
            self.file.write_text(json.dumps([invalid]), encoding="utf-8")
            self.next_run()
            self.assertIsNone(self.nav._owner_obstacle_ahead(1))
            self.learn()
            self.assertEqual(r.load_obstacles(self.file)[0]["count"], 1)

    def test_cached_pass_expires_during_run_and_cannot_change_segments(self):
        from datetime import datetime, timedelta
        self.confirm()
        n = self.nav
        self.assertEqual(n._owner_obstacle_ahead(1), 80)
        n.owner_route.name = "另一段"
        self.assertIsNone(n._owner_obstacle_ahead(1))
        n.owner_route.name = "回放"
        self.assertEqual(n._owner_obstacle_ahead(1), 80)
        with patch.object(task, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.now(task.BEIJING) + timedelta(days=30)
            self.assertIsNone(n._owner_obstacle_ahead(1))
            self.assertFalse(n.local_obstacles)

    def test_limit_at_load_and_save(self):
        self.confirm()
        row, = r.load_obstacles(self.file)
        self.file.write_text(json.dumps([dict(row, x=i*40) for i in reversed(range(5))]), encoding="utf-8")
        with patch.object(task, "OBSTACLE_LIMIT", 3):
            self.next_run()
            self.assertEqual([p["x"] for p in self.nav.local_obstacles], [80, 40, 0])
            self.learn(700)
            self.assertEqual([p["x"] for p in r.load_obstacles(self.file)], [40, 0, 700])

    def test_bundled_tree_only_blocks_calibration(self):
        # 2026-12-22 加唤雷遗迹北崖两处：三趟贴地实跑在同一处崖边顶住、最后一趟被困传送脱困
        self.assertEqual(len(r.BUNDLED_OBSTACLES), 7)
        n = self.nav
        for region, spots in r.OWNER_TREE_SPOTS.items():
            for x, y in spots:
                n.owner_route.region = region
                n.owner_path = [(x-500, y), (x+500, y)]
                self.confirm(x, y)
                self.assertFalse(self.file.exists())
                self.assertIsNone(n._owner_obstacle_ahead(1))
                self.assertIsNotNone(n._owner_tree_ahead(1))
                n.owner_actions, n.owner_index = [], 0
                self.assertFalse(n._owner_calibrate(1))
                n.owner_actions = [dict(_s=420, key="down", dur=1.)]
                self.assertTrue(n._owner_step(x-80, y, 1))
        self.assertEqual(n._descend.call_count, 2)
        self.assertFalse(any("count" in p for p in r.BUNDLED_OBSTACLES))

    def test_obstacle_resource_is_present_under_deployment_assets(self):
        root = Path(__file__).resolve().parents[1]
        self.assertIn("assets", (root / "deploy.txt").read_text(encoding="utf8").splitlines())
        resource = root / "assets" / "route_obstacles.json"
        self.assertEqual(len(r.load_obstacles(resource, strict_io=True)), 7)

    def test_bundled_walls_always_active(self):
        n = self.nav
        for row in r.BUNDLED_OBSTACLES:
            if row["reason"] == "大树":
                continue
            x, y = row["x"], row["y"]
            n.owner_path = [(x-500, y), (x+500, y)]
            n.owner_route.region = row["region"]
            self.next_run()
            self.assertEqual(n._owner_obstacle_ahead(1), 80)

    def test_city_wall_protects_approach_without_automatic_climb(self):
        from apmap.bsm.render import METERS_PER_PIXEL
        n = self.nav
        n.owner_route = r.Route.load(Path(__file__).resolve().parents[1] / "assets/routes/full/full-fls-01.json")
        n.owner_path = None
        n.remaining_index = 16
        scale = METERS_PER_PIXEL[n.owner_route.region]
        path, cum = n._owner_polyline()
        # 合成位置在进入第 17 点前 26 米，距墙的投影约 4 米。
        x, y = (b + (a-b)*26 / ((cum[16]-cum[15])*scale) for a, b in zip(path[15], path[16]))
        n.owner_actions = r.owner_actions_for(n.owner_route)
        n.owner_index = next(i for i, a in enumerate(n.owner_actions) if a["_s"] > cum[15])
        self.assertFalse(n._owner_step(x, y, scale))
        gap, xy = n._owner_obstacle_pass(scale)
        wall = next(row for row in r.BUNDLED_OBSTACLES if row["reason"] == "石砌城墙")
        self.assertEqual(xy, (wall["x"], wall["y"]))
        self.assertAlmostEqual(gap, 4, delta=.2)
        due = n.owner_actions[n.owner_index]
        self.assertEqual(due["key"], "up")
        self.assertGreater((due["_s"] - n.owner_progress)*scale, r.OWNER_CLIMB_LEAD_M)
        n._climb.assert_not_called()
        n._descend.assert_not_called()

    def test_corrupt_file_and_partial_rows(self):
        for raw in (b"{", b"\xff", b"{}", b'[{},null,{"region":"x","x":NaN,"y":0,"reason":"x"}]'):
            self.file.write_bytes(raw)
            self.attach(self.nav)
            self.assertFalse(self.nav.local_obstacles)
            self.learn()
            self.assertEqual(len(r.load_obstacles(self.file)), 1)
        self.file.write_text(json.dumps([None, *self.nav.local_obstacles]), encoding="utf-8")
        self.assertEqual(len(r.load_obstacles(self.file)), 1)

    def test_write_error_does_not_interrupt_recovery(self):
        with patch.object(Path, "replace", side_effect=PermissionError):
            self.learn()
        self.assertIsNone(self.nav._owner_obstacle_ahead(1))
        self.assertEqual(list(self.file.parent.iterdir()), [self.file.with_suffix(".lock")])
        self.assertIn("保存失败", self.nav.log.call_args.args[0])

    def test_remember_merges_concurrent_snapshots_and_honours_deletion(self):
        from copy import copy
        other = copy(self.nav)
        self.attach(other)
        self.learn(500)
        other.on_owner_obstacle(("模拟", 700, 0), 1., "回放", 2, "持续受阻").result(timeout=3)
        self.learn(500)  # 重复事件不写盘，也要刷新快照
        self.assertEqual([p["x"] for p in self.nav.local_obstacles], [500, 700])
        self.learn(700)
        self.assertEqual([(p["x"], p["count"]) for p in r.load_obstacles(self.file)], [(500, 1), (700, 2)])
        self.file.unlink()
        self.learn(500)
        self.assertEqual([(p["x"], p["count"]) for p in r.load_obstacles(self.file)], [(500, 1)])

    def test_concurrent_writers_and_transient_read_failure(self):
        from concurrent.futures import ThreadPoolExecutor
        from copy import copy
        other = copy(self.nav)
        self.attach(other)
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(n.on_owner_obstacle, ("模拟", 500, 0), 1., "回放", 2, "持续受阻")
                    for n in (self.nav, other)]
            for job in jobs:
                job.result().result(timeout=3)
        self.assertEqual([p["count"] for p in r.load_obstacles(self.file)], [2])
        before = self.file.read_bytes()
        with patch.object(Path, "read_text", side_effect=PermissionError):
            self.learn(700)
        self.assertEqual(self.file.read_bytes(), before)

    def test_lock_contention_does_not_block_navigation_or_lose_next_event(self):
        from threading import Event, get_ident
        import time
        entered = Event()
        caller = get_ident()
        threads = set()

        def contested(path):
            threads.add(get_ident())
            entered.set()
            return real_lock(path)

        n, real_lock = self.nav, task.file_lock
        with real_lock(self.file.with_suffix(".lock")), patch.object(task, "file_lock", contested):
            job = n.on_owner_obstacle(("模拟", 500, 0), 1., "回放", 1, "持续受阻")
            self.assertTrue(entered.wait(1.))
            self.assertNotIn(caller, threads)
            next_job = n.on_owner_obstacle(("模拟", 700, 0), 1., "回放", 2, "持续受阻")
            time.sleep(.15)
            n.refresh_obstacles()
            self.assertFalse(job.done())
            self.assertFalse(n.local_obstacles)
        next_job.result(timeout=3)
        n.refresh_obstacles()
        self.assertEqual([v["x"] for v in n.local_obstacles], [500, 700])
        self.assertEqual(n.local_obstacles, r.load_obstacles(self.file))

    def test_busy_lock_expires_after_one_second_and_falls_back_in_memory(self):
        import time
        with task.file_lock(self.file.with_suffix(".lock")):
            start = time.monotonic()
            self.learn()
            self.assertGreaterEqual(time.monotonic() - start, .95)
        self.assertFalse(self.file.exists())
        self.assertEqual(self.nav.local_obstacles[0]["count"], 1)
        self.assertIn("保存失败", self.nav.log.call_args.args[0])

    def test_missing_or_broken_bundle_warns_and_retains_both_trees(self):
        for raw in (None, "{", "[]"):
            if raw is not None:
                self.file.write_text(raw, encoding="utf8")
            with self.assertLogs(r.__name__, level="WARNING") as logged:
                rows = r._bundled_obstacles(self.file)
            self.assertEqual(len(logged.output), 1)
            self.assertEqual({(p["region"], p["x"], p["y"], p["reason"]) for p in rows},
                             {("xysg", 4236, 5178, "大树"), ("fls", 3930, 2088, "大树")})

    def test_speed_lateral_limit_and_pass(self):
        self.confirm(500, 61)
        row, = r.load_obstacles(self.file)
        self.assertEqual((row["x"], row["y"], row["offset_m"]), (500, 0, 61))
        n = self.nav
        for speed, start in ((2, 440), (8, 420), (20, 380)):
            n.speeds = [(100., speed)]
            n.owner_progress = start - 1
            self.assertIsNone(n._owner_obstacle_ahead(1))
            n.owner_progress = start
            self.assertEqual(n._owner_obstacle_ahead(1), 500-start)
        n.owner_progress = 515
        self.assertEqual(n._owner_obstacle_ahead(1), 0)
        n.owner_progress = 516
        self.assertIsNone(n._owner_obstacle_ahead(1))

    def test_all_descent_paths_and_recovery(self):
        n = self.nav
        self.confirm()
        n.flight.visual_median = 96.
        n.flight.visual_recent = (100., 91.)
        n.flight.replay_samples = ((98., 90.), (99., 95.), (100., 91.))
        self.assertFalse(n._owner_calibrate(1))
        self.assertFalse(n._owner_settle(1))
        n._owner_open_blocked = Mock(return_value=False)
        self.assertFalse(n._owner_open_settle(1))
        self.assertEqual(n._open_misses[-1][1], "已知障碍")
        n.owner_floor_back = (410, 8)
        self.assertFalse(n._owner_lift_back(1))
        n.owner_touch.assert_not_called()
        n._descend.assert_not_called()
        n.owner_progress = 516
        n.owner_floor_back = None
        n.flight.replay_samples = ((96., 44.), (98., 46.), (100., 48.))
        self.assertTrue(n._owner_open_settle(1))
        n.owner_floor_back = (436, 8)  # 516 米处，恰好没有超过 80 米
        self.assertTrue(n._owner_lift_back(1))
        self.assertTrue(n._owner_calibrate(1))
        n.owner_touch.assert_called_once()

    def test_recorded_descent_deferred_without_blocking_climb(self):
        self.confirm()
        n = self.nav
        n.owner_actions = [dict(_s=x, key=key, dur=1) for x, key in
                           [(436, "down"), (437, "up"), (540, "down")]]
        self.assertFalse(n._owner_step(436, 0, 1))
        n._descend.assert_not_called()
        n.flight.visual_recent = (100., 90.)
        n._owner_open_blocked = Mock(return_value=False)
        self.assertTrue(n._owner_step(437, 0, 1))
        n._climb.assert_called_once_with(1, hover=False)
        self.assertFalse(n._owner_step(515, 0, 1))
        n.flight.replay_samples = ((n.clock(), 40.),)
        self.assertTrue(n._owner_step(516, 0, 1))
        n._descend.assert_called_once_with(1, cruise=True)
        self.assertFalse(n._owner_step(517, 0, 1))
        self.assertTrue(n._owner_step(540, 0, 1))
        self.assertEqual(n._descend.call_count, 2)

    def test_multiple_pending_descents_keep_order_and_yield_to_due_climb(self):
        self.confirm()
        n = self.nav
        n.owner_actions = [dict(_s=440, key="down", dur=.5), dict(_s=455, key="down", dur=1.2),
                           dict(_s=517, key="up", dur=1.)]
        self.assertFalse(n._owner_step(440, 0, 1))
        self.assertFalse(n._owner_step(455, 0, 1))
        self.assertTrue(n._owner_step(517, 0, 1))
        n._climb.assert_called_once()
        n._descend.assert_not_called()
        n.flight.replay_samples = ((n.clock(), 40.),)
        self.assertTrue(n._owner_step(520, 0, 1))
        n.flight.replay_samples = ((n.clock(), 40.),)
        self.assertTrue(n._owner_step(530, 0, 1))
        self.assertFalse(n._owner_step(531, 0, 1))
        self.assertEqual([c.args[0] for c in n._descend.call_args_list], [.5, 1.2])

    def test_deferred_requires_actual_clearance_latest_headroom_and_spacing(self):
        self.confirm()
        n = self.nav
        n.owner_actions = [dict(_s=x, key="down", dur=d) for x, d in [(480, .2), (490, 1.)]]
        self.assertFalse(n._owner_step(480, 0, 1))
        self.assertFalse(n._owner_step(490, 0, 1))
        n.owner_progress = 516  # 里程单调，机体仍在障碍旁
        n.flight.replay_samples = ((100., 60.),)
        self.assertFalse(n._owner_step(514, 0, 1))
        for samples in [(), ((96., 60.),), ((99., 60.), (100., 19.)), ((101., 60.),)]:
            n.flight.replay_samples = samples
            self.assertFalse(n._owner_step(516, 0, 1))
        n.flight.replay_samples = ((100., 60.),)
        self.assertTrue(n._owner_step(516, 0, 1))
        self.assertFalse(n.flight.replay_samples)
        n.flight.replay_samples = ((100., 60.),)
        self.assertFalse(n._owner_step(520.99, 0, 1))
        n.flight.replay_samples = ((100., 25.9),)
        self.assertFalse(n._owner_step(521, 0, 1))
        n.flight.replay_samples = ((100., 26.),)
        self.assertTrue(n._owner_step(521, 0, 1))
        self.assertEqual([c.args[0] for c in n._descend.call_args_list], [.2, 1.])

    def test_due_descent_on_release_tick_joins_the_queue(self):
        self.confirm()
        n = self.nav
        n.owner_actions = [dict(_s=x, key="down", dur=.5) for x in (480, 518)]
        self.assertFalse(n._owner_step(480, 0, 1))
        n.flight.replay_samples = ((100., 60.),)
        self.assertTrue(n._owner_step(516, 0, 1))
        n.flight.replay_samples = ((100., 60.),)
        self.assertFalse(n._owner_step(517, 0, 1))
        self.assertTrue(n._owner_step(521, 0, 1))
        self.assertEqual(n._descend.call_count, 2)

    def test_blocked_queue_cannot_be_bypassed_or_hide_a_climb(self):
        self.confirm()
        n = self.nav
        n.owner_actions = [dict(_s=x, key=k, dur=1.) for x, k in
                           [(480, "down"), (518, "down"), (519, "up")]]
        self.assertFalse(n._owner_step(480, 0, 1))
        self.assertFalse(n._owner_step(516, 0, 1))
        self.assertEqual(len(n.owner_deferred_down), 2)
        self.assertTrue(n._owner_step(517, 0, 1))
        n._climb.assert_called_once()
        n._descend.assert_not_called()

    def test_deferred_80m_limit_and_climb_priority(self):
        self.confirm()
        n = self.nav
        n.owner_actions = [dict(_s=x, key="down", dur=d) for x, d in [(420, 1.), (436, .5)]]
        self.assertFalse(n._owner_step(420, 0, 1))
        self.assertFalse(n._owner_step(436, 0, 1))
        n.flight.replay_samples = ((n.clock(), 40.),)
        self.assertTrue(n._owner_step(516, 0, 1))
        n._descend.assert_called_once_with(.5, cruise=True)
        self.assertFalse(n.owner_deferred_down)

    def test_mid_segment_takeoff_or_remount_rechecks_original_spot(self):
        self.confirm()
        for landing in (490, 700):
            world = SimWorld(obstacle=lambda _: True)
            world.heading = world.yaw = 90.
            world.mounted = True

            def mount():
                world.mounted = True
                return True

            n = r.Navigator(world.state, Mock(), world.forward, world.recover, world.sleep,
                            lambda: world.time, Mock(), flight=r.FlightHeight(), climb=world.sleep,
                            mount=Mock(side_effect=mount))
            n._descend = Mock()
            self.attach(n)
            route = r.Route("回放", "模拟", [r.Waypoint(0, 0), r.Waypoint(1000, 0)],
                            actions=[dict(x=480, y=0, key="down", dur=1.)])

            def visit(_):
                if n.remaining_index == 1:
                    if not n.owner_index:
                        world.x = 480
                    elif not n.mount.called:
                        world.x = landing
                        world.mounted = False
                    elif not n.takeoff_pending:
                        return True
                return False

            n.walk(route, visit=visit)
            n.mount.assert_called_once()
            self.assertEqual(bool(n.owner_deferred_down), landing == 490)
            self.assertFalse(n._owner_step(549, 0, 1))
            n.flight.replay_samples = ((n.clock(), 40.),)
            self.assertEqual(n._owner_step(550, 0, 1), landing == 490)
            self.assertEqual(n._descend.call_count, int(landing == 490))

    def test_slice_after_transfer_uses_old_mileage_and_does_not_duplicate(self):
        self.confirm()
        for landing, original, expected in [(490, 480, True), (490, 450, False), (680, 480, False)]:
            world = SimWorld()
            world.mounted = True
            world.x = landing
            n = r.Navigator(world.state, Mock(), world.forward, world.recover, world.sleep,
                            lambda: world.time, Mock(), flight=r.FlightHeight(), climb=world.sleep)
            n._descend = Mock()
            self.attach(n)
            route = r.Route("回放", "模拟", [r.Waypoint(x, 0) for x in (0, 490, 1000)],
                            actions=[dict(x=50, y=0, key="up", dur=1.),
                                     dict(x=original, y=0, key="down", dur=.75)])
            # 第一片产生待补动作。第二片剪掉前一个动作，下标已变化。
            with patch.object(n, "_point", return_value=True):
                n.walk(route)
            n.owner_index = 1
            self.assertFalse(n._owner_step(original, 0, 1))
            self.assertTrue(n.owner_deferred_down)
            n.owner_segment_offset = 1
            n.flight.retry_transfer = n.flight.teleport_pending = True
            n.walk(replace(route, waypoints=route.waypoints[1:]),
                   visit=lambda _: not n.takeoff_pending and not n.flight.teleport_pending, teleported=True)
            self.assertFalse(n.flight.teleport_pending)
            self.assertFalse(n.takeoff_pending)
            self.assertFalse(n.owner_actions)
            self.assertEqual(bool(n.owner_deferred_down), landing == 490)
            self.assertFalse(n._owner_step(549, 0, 1))
            n.flight.replay_samples = ((n.clock(), 40.),)
            self.assertEqual(n._owner_step(550, 0, 1), expected)
            self.assertFalse(n._owner_step(551, 0, 1))
            self.assertEqual(n._descend.call_count, int(expected))

    def test_successful_calibration_replaces_old_compensation(self):
        self.confirm()
        n = self.nav
        n.owner_actions = [dict(_s=480, key="down", dur=1.)]
        self.assertFalse(n._owner_step(480, 0, 1))
        n.owner_progress = 516.
        n._deferred_trim_m = 7.
        n.owner_touch.return_value = False
        self.assertFalse(n._owner_calibrate(1))
        self.assertTrue(n.owner_deferred_down)
        n.owner_cal_retry_s = 0.
        n.owner_touch.return_value = True
        self.assertTrue(n._owner_calibrate(1))
        self.assertFalse(n.owner_deferred_down)
        self.assertEqual(n._deferred_trim_m, 0.)
        self.assertFalse(n._owner_step(517, 0, 1))
        n._descend.assert_not_called()

    def test_deferred_trim_accumulates_then_rechecks_height_once(self):
        self.confirm()
        n = self.nav
        n._owner_open_blocked = Mock(return_value=False)
        n.owner_actions = [dict(_s=x, key="up", dur=1.) for x in (450, 480)]
        for x in (450, 480):
            n.flight.visual_recent = (100., 95.)
            self.assertTrue(n._owner_step(x, 0, 1))
            n._climb.assert_called_with(1., hover=False)
        self.assertFalse(n._owner_step(516, 0, 1))  # 不能沿用爬升前读数
        n.flight.visual_recent = (100., 95.)
        self.assertTrue(n._owner_step(517, 0, 1))
        self.assertAlmostEqual(n._descend.call_args.args[0], .8 * n.flight.up / n.flight.down)
        n.flight.visual_recent = (100., 95.)
        self.assertFalse(n._owner_step(518, 0, 1))
        n._descend.assert_called_once()

    def test_short_protected_climb_cannot_trim_using_pre_climb_height(self):
        self.confirm()
        n = self.nav
        n._owner_open_blocked = Mock(return_value=False)
        n.owner_actions = [dict(_s=480, key="up", dur=.4)]
        n.flight.visual_recent = (99., 95.)
        self.assertTrue(n._owner_step(480, 0, 1))
        self.assertGreater(n._deferred_trim_m, 0.)
        self.assertFalse(n._owner_step(516, 0, 1))
        n.flight.visual_recent = (100., 24.)
        self.assertFalse(n._owner_step(520, 0, 1))
        self.assertEqual(n._deferred_trim_m, 0.)
        n._descend.assert_not_called()

    def test_protection_freezes_only_the_debt_clock(self):
        self.confirm()
        n = self.nav
        n.owner_lost_debt, n.owner_repay_at, n.owner_debt_time = 12., 420., 50.
        self.assertFalse(n._owner_lift_back(1))
        n.clock = lambda: 175.
        n._expire_owner_debt()
        self.assertFalse(n._owner_lift_back(1))
        self.assertEqual(n.owner_lost_debt, 12.)
        n.owner_progress = 516
        n.flight.visual_recent = (175., 60.)
        self.assertTrue(n._owner_lift_back(1))
        self.assertEqual(n.owner_lost_debt, 12. - n.flight.down)
        n.clock = lambda: 186.
        n._expire_owner_debt()
        self.assertEqual(n.owner_lost_debt, 0.)

    def test_blind_lifts_keep_budget_but_do_not_precharge_learning(self):
        n = self.nav
        n.owner_wall_lifts = (None, 0)
        n._climb.return_value = False
        for _ in range(2):
            self.assertTrue(n._owner_wall_lift(1, blind=True))
        self.assertEqual(n.owner_wall_lifts, (None, 0))
        self.assertTrue(n._owner_wall_lift(1))
        self.assertEqual(n.owner_wall_lifts, (1, 1))
        self.assertFalse(n._owner_wall_lift(1))

    def test_live_stall_counted_once_with_offset_and_frozen_excluded(self):
        from dataclasses import replace
        for amplitude in (0, -1, 12, 2, 3, 1):
            world = SimWorld(obstacle=lambda w: not w.backwards)

            def turn(angle):
                world.heading = world.yaw = (world.yaw + angle) % 360

            world.mounted = True
            def state():
                sample = world.state()
                return replace(sample, score=r.TRACK_SCORE - .01) if amplitude == 2 else sample

            nav = r.Navigator(state, turn, world.forward, world.recover, world.sleep,
                              lambda: world.time, Mock(), tick=.25, on_frozen=Mock(),
                              climb=world.sleep, descend=world.sleep, flight=r.FlightHeight(),
                              reverse=lambda sec: world.press("s", sec))
            nav.forward_held = lambda: world.holding
            ticks = itertools.count()

            def image():
                phase = next(ticks) % 2
                frame = np.full((180, 320), 50 + max(0, amplitude) * phase, dtype=np.uint8)
                if amplitude == 12:  # 坐标与小地图冻结，背景仍大幅移动
                    frame[:] = 50
                    frame[20:65, 85:260] += 12 * phase
                if amplitude == 3:  # 世界背景只微变，但小地图大幅跳动
                    frame[:] = 50 + phase
                    frame[:60, :65] = 50 + phase * 80
                if amplitude == -1:
                    frame[165:175, 295:305] = 255 * phase
                return frame

            nav.frame = image
            nav.owner_segment_offset = 16
            self.attach(nav)
            route = r.Route("模拟段", "模拟", [r.Waypoint(0, 0), r.Waypoint(0, -300)], replay=True)
            with self.assertRaises(r.Stuck):
                nav.walk(route)
            nav.close_obstacles()
            rows = r.load_obstacles(self.file)
            if amplitude == 1:
                self.assertEqual([(p["point"], p["count"]) for p in rows], [(18, 1)])
            else:
                self.assertFalse(rows)

    def test_pin_survives_recovery_and_timeout_cannot_teach(self):
        from dataclasses import replace
        for timeout in (False, True):
            world = SimWorld(obstacle=lambda w: True)
            world.mounted = True
            events = []
            ticks = itertools.count()
            nav = r.Navigator(lambda: replace(world.state(), x=(int(world.time*4) % 8) * .5,
                                              heading=180., fix=not 23 <= world.time < 26),
                              Mock(), world.forward, world.recover, world.sleep, lambda: world.time,
                              lambda msg: events.append((world.time, msg)), tick=.25, on_frozen=Mock(),
                              flight=r.FlightHeight(), climb=world.sleep, descend=world.sleep)
            nav.forward_held = lambda: world.holding
            nav.frame = lambda: np.full((180, 320), 50 + next(ticks) % 2, np.uint8)
            nav.on_owner_obstacle = Mock()
            route = r.Route("模拟段", "模拟", [r.Waypoint(0, 0), r.Waypoint(0, -300)], replay=True)
            with patch.object(r, "PIN_SECONDS", 250 if timeout else 40), self.assertRaises(r.Stuck):
                nav.walk(route)
            nav.on_owner_obstacle.assert_not_called()
            message = "180 秒未到达" if timeout else "没离开原地"
            lo, hi = (180, 245) if timeout else (40, 44)
            self.assertTrue(any(lo <= t <= hi and message in msg for t, msg in events), events[-5:])

    def stalled_replay(self, kind, stop=0.):
        """stop：头一次重启定位以后，认不出位置的那一阵里画面停住这么多秒。"""
        world = SimWorld(obstacle=lambda _: True)
        world.mounted = True
        events, restarts, lifts = [], [], []
        ticks = itertools.count()

        def state():
            now = world.time
            lost = bool(restarts and now < restarts[-1] + 2.5)
            if kind == "pin" and lifts:
                elapsed = now - lifts[0]
                lost = 3 <= elapsed < 5 or 6 <= elapsed < 15
            return replace(world.state(), fix=not lost, heading=None if kind in ("heading", "blind") and lifts else 0.)

        n = r.Navigator(state, Mock(), world.forward, world.recover, world.sleep, lambda: world.time,
                        lambda msg: events.append((world.time, msg)), tick=.25,
                        on_frozen=lambda: restarts.append(world.time),
                        climb=world.sleep, descend=world.sleep, flight=r.FlightHeight())
        n.forward_held = lambda: world.holding
        self.stood = []                         # 停着等的时候说在等什么
        n.stand = lambda key="": self.stood.append(key)
        # 隔离等待朝向路径，避免独立的通用避障先跳点。
        n.avoidance = kind != "heading"
        once = [stop]

        def frame():
            if once and restarts and world.time >= restarts[0] + 1:
                gone = once.pop()
                world.time += gone
                restarts[0] += gone
            return np.full((180, 320), 50 + (0 if kind == "freeze" else next(ticks) % 2), np.uint8)
        n.frame = frame
        n.on_owner_obstacle = Mock()
        lift = n._owner_wall_lift

        def count(*args, **kwargs):
            lifts.append(world.time)
            return lift(*args, **kwargs)

        n._owner_wall_lift = count
        n._owner_side_escape = Mock(return_value=False)
        route = r.Route("模拟段", "模拟", [r.Waypoint(0, 0), r.Waypoint(0, -300)], replay=True)
        if kind == "blind":
            n.walk(route)
            self.assertTrue(any("脱困失败，跳过该途径点" in msg for _, msg in events))
        else:
            with self.assertRaises(r.Stuck):
                n.walk(route)
        n.on_owner_obstacle.assert_not_called()
        return n, events, restarts, lifts

    def test_restarts_do_not_postpone_frozen_pin_or_heading_timeout(self):
        for kind, message in (("freeze", "定位冻结与原地不动持续 30 秒"), ("heading", "等待朝向超时")):
            n, events, restarts, lifts = self.stalled_replay(kind)
            self.assertEqual(len(restarts), 2)
            start = 0 if kind == "freeze" else next(t for t, m in events if "侧绕前缺少朝向" in m)
            end = next(t for t, m in events if message in m)
            self.assertTrue(30 <= end - start < 33, events)
            self.assertEqual(len(lifts), int(kind == "heading"))
            self.assertGreater(len([key for key in self.stood if key]), 30, "站着等的三十秒里，每一圈都要说一声在等什么。重启定位以后又认出来的那一下会收回，从头数")

    def test_a_stopped_picture_is_not_time_spent_waiting_for_a_heading(self):
        """等着认朝向时画面停了 100 秒：回来还要接着等满 30 秒，不能当场按被困处理。"""
        _, events, _, _ = self.stalled_replay("heading", stop=100.)
        start = next(t for t, m in events if "侧绕前缺少朝向" in m)
        end = next(t for t, m in events if "等待朝向超时" in m)
        self.assertTrue(127 <= end - start < 134, events)          # 一拍里头 3 秒照算

    def test_second_stall_after_lift_logs_missing_heading(self):
        n, events, _, lifts = self.stalled_replay("blind")
        self.assertEqual(len(lifts), 1)
        n._owner_side_escape.assert_not_called()
        self.assertEqual(sum("第二次受阻，已抬升但缺少朝向，跳过侧绕，继续前进" in msg
                             for _, msg in events), 1, events)

    def test_pinned_lift_survives_two_losses_until_side_escape(self):
        n, events, _, lifts = self.stalled_replay("pin")
        self.assertEqual(len(lifts), 1)
        self.assertEqual(sum("停止前进等待重定位" in m for _, m in events), 2)
        n._owner_side_escape.assert_called_once()
        self.assertEqual(n._wall_budget, (1, 1))

    def test_loss_and_failed_back_never_teach(self):
        from dataclasses import replace
        for lost in (True, False):
            world = SimWorld(obstacle=lambda w: True)
            world.mounted = True
            ticks = itertools.count()
            nav = r.Navigator(lambda: replace(world.state(), fix=not lost or world.time < 12),
                              Mock(), world.forward, world.recover, world.sleep, lambda: world.time,
                              Mock(), tick=.25, on_frozen=Mock(), climb=world.sleep, descend=world.sleep,
                              flight=r.FlightHeight(), reverse=lambda sec: world.press("s", sec))
            nav.forward_held = lambda: world.holding
            nav.frame = lambda: np.full((180, 320), 50 + next(ticks) % 2, np.uint8)
            nav.on_owner_obstacle = Mock()
            route = r.Route("模拟段", "模拟", [r.Waypoint(0, 0), r.Waypoint(0, -300)], replay=True)
            with self.assertRaises(r.Stuck):
                nav.walk(route)
            if lost:
                nav.on_frozen.assert_called()
            else:
                nav.on_frozen.assert_not_called()
                self.assertEqual(nav.owner_side_escapes, (1, 2))
            nav.on_owner_obstacle.assert_not_called()
            self.assertEqual(nav._obstacle_attempts, 0)
            if lost:
                self.assertEqual(nav.owner_wall_lifts, (1, 1))
                self.assertIsNone(nav._obstacle_anchor)

    def test_folded_path_passes_and_segment_start_overshoot(self):
        coords = [(0, 0), (200, 0), (0, 0)]
        passes = list(r.obstacle_passes(coords, [0, 200, 400], [(100, 0)], 1))
        self.assertEqual([s for s, _, _ in passes], [100, 300])
        n = self.nav
        n.owner_path = [(100, 100), (500, 100)]
        n.owner_cum = [0, 400]
        n.owner_progress = 11
        self.confirm(61, 100)
        n.last_route_position = ("模拟", 75, 100)
        self.assertEqual(n._owner_obstacle_ahead(1), 0)
        n.owner_progress = 16
        n.last_route_position = ("模拟", 116, 100)
        self.assertIsNone(n._owner_obstacle_ahead(1))

    def test_no_learning_on_missing_or_local_animation(self):
        a = np.full((36, 64), 50, np.uint8)
        b = a.copy()
        b[5:8, 30:32] = 0
        for frames in ((a, None, b), (a, b, a), (a, a, a+1)):
            self.assertFalse(r.obstacle_scene_updates(frames))
        self.assertTrue(r.obstacle_scene_updates((a, a+1, a)))

    def test_audit_ignores_gated_and_pre_lift_low(self):
        from tools.spatial.replay_obstacle_audit import floor_returns
        rows = [dict(t=1, visual_height=9., visual_gated=None),
                dict(t=2, event="贴树太低"), dict(t=3, visual_height=6., visual_gated="低置信"),
                dict(t=4, event="补升处已飞过，降回 1.5 秒"),
                dict(t=5, visual_height=11., visual_gated=None),
                dict(t=6, event="补升处已飞过，降回 1.2 秒")]
        self.assertEqual(list(floor_returns(rows)), [(4, 1.5, False), (6, 1.2, True)])

    def test_floor_return_capped_by_clearance_and_expires_after_due_distance(self):
        n = self.nav
        n.owner_floor_back = (410, 48.)
        for height in (17., 18., 19.):
            n.flight.replay_samples = ((100., height),)
            self.assertFalse(n._owner_lift_back(.5))
        n.owner_progress = 570  # 到期点后恰好 80 米
        n.flight.replay_samples = ((99., 70.), (100., 22.))
        self.assertTrue(n._owner_lift_back(.5))
        n._descend.assert_called_once_with(.5)
        self.assertIsNone(n.owner_floor_back)
        n.owner_floor_back = (410, 48.)
        n.flight.replay_samples = ((100., 12.),)
        self.assertFalse(n._owner_lift_back(.5))
        n.owner_progress += 1
        n.flight.replay_samples = ((100., 99.),)
        self.assertFalse(n._owner_lift_back(.5))
        self.assertIsNone(n.owner_floor_back)
        self.assertFalse(n._floor_waiting)
        n._descend.assert_called_once()

    def test_recent_low_waits_for_new_safe_reading_then_returns_once(self):
        n = self.nav
        n.owner_floor_back = (410, 12.)
        n.flight.replay_samples = ((97., 17.1), (99., 31.), (100., 33.))
        self.assertTrue(n._owner_lift_back(1))
        n._descend.assert_called_once()
        n._descend.reset_mock()
        n.owner_floor_back = (410, 12.)
        n.flight.replay_samples = ((99., 31.), (100., 17.), (100.1, 40.))
        self.assertFalse(n._owner_lift_back(1))
        self.assertEqual(n.owner_floor_back, (410, 12.))
        n.flight.replay_samples = ()
        self.assertFalse(n._owner_lift_back(1))
        n._descend.assert_not_called()
        n.clock = lambda: 105.
        n.flight.replay_samples = ((100., 40.), (105., float("nan")))
        self.assertFalse(n._owner_lift_back(1))
        n.flight.replay_samples = ((105., 32.),)
        self.assertTrue(n._owner_lift_back(1))
        self.assertFalse(n._owner_lift_back(1))
        self.assertIsNone(n.owner_floor_back)
        n._descend.assert_called_once()
        for t, v in ((96.99, 11.), (100.1, 11.), (100., 18.)):
            self.assertFalse(r.floor_return_unsafe(((t, v),), 100.))
