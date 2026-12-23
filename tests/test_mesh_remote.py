"""纯合成地形。禁止读玩家数据或把模拟当作触地、传送凭据。"""
from collections import Counter
from dataclasses import FrozenInstanceError
from math import inf, nextafter
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from src.kibo.patrol import PROJECTIONS
from src.kibo.patrol_mesh import apc_remote as remote
from src.kibo.patrol_mesh import corridor
from src.kibo.patrol_mesh.apc_flight import Flight, Hold, Terrain
from src.kibo.patrol_mesh.apc_network import pixel, world


class RemoteTests(TestCase):
    def setUp(self):
        self.scale = PROJECTIONS["xysg"][2]/8192
        mesh = SimpleNamespace(region="xysg", map_params=np.array(PROJECTIONS["xysg"]),
                               world=lambda x, y: (11.+(x-4096.)*self.scale, -44.-(y-4096.)*self.scale),
                               hits=lambda x, z: ((10., 0),), levels=lambda x, z: (10.,))
        self.t = Terrain(mesh, lambda a, b: [(10., 100.)], lambda a, b: True)
        self.cells = {(x, z): (26., 40.) for x in range(-1, 2) for z in range(-1, 2)}
        self.blocked = set()
        self.origin = pixel(mesh, world((0, 0)))
        self.catalog = SimpleNamespace(points=[self.site("a")])

    def site(self, uid, node=(1, 0), region="xysg", category="kiboHabitat"):
        x, y = pixel(self.t.mesh, world(node))
        return SimpleNamespace(sid=uid, region=region, category=category, x=x, y=y)

    def check(self, exclude=(), stopped=lambda: False, **kwargs):
        return remote.check(self.t, (self.cells, self.blocked), self.catalog, exclude, stopped, **kwargs)

    def test_each_origin_runs_all_models_on_one_continuous_flight(self):
        self.catalog.points.extend([self.site("b"), self.site("c", region="fls"), self.site("d")])
        seen = Counter()
        movements = []
        land = Flight.land
        follow = remote.follow

        def start(flight, fix, mount, **opts):
            self.assertTrue(flight.simulation)
            self.assertIsNone(flight.receipt)
            seen[fix.xy, flight.cal.forward] += 1
            return land(flight, fix, mount, **opts)

        def step(flight, goal, height, delay, **opts):
            if not flight.distance:
                movements.append((flight.last.xy, flight.cal.forward, delay))
            return follow(flight, goal, height, delay, **opts)

        original = vars(self.t).copy()
        with patch.object(Flight, "land", start), patch.object(remote, "follow", step):
            row, = self.check({"d"})
        self.assertEqual(row.region, "xysg")
        self.assertEqual(row.origin, self.origin)
        self.assertNotEqual(row.scan, row.origin)
        self.assertEqual((row.groups, row.covered), (81, ("a", "b")))
        self.assertEqual(sum(seen.values()), 81)
        expected = {(p, 9.*speed, lag) for p in remote._ring(row.origin, self.scale)
                    for speed, lag in remote.SCENARIOS + remote.EXTRA}
        self.assertEqual(set(movements), expected)
        self.assertEqual(len(movements), 81)
        self.assertEqual((row.executable, row.grounded, row.scanned), (False, False, 0))
        self.assertEqual(original, vars(self.t))
        with self.assertRaises(FrozenInstanceError):
            row.grounded = True

    def test_unique_allocation_limit_and_fresh_inputs(self):
        self.cells.update({(x+25, z): span for (x, z), span in list(self.cells.items())})
        self.catalog.points.append(self.site("far", (25, 0)))
        one, = self.check(limit=1)
        rows = self.check()
        self.assertEqual(rows[0], one)
        self.assertEqual(sorted(uid for row in rows for uid in row.covered), ["a", "far"])
        self.assertEqual(self.check({"a", "far"}), ())
        self.t.mesh.hits = lambda x, z: ((10., 1),)
        self.assertEqual(self.check(), ())

    def test_all_layers_and_missing_ground(self):
        for levels in ((), (10., 120.)):
            self.t.mesh.levels = lambda x, z: levels
            self.assertEqual(self.check(), ())
        self.t.mesh.levels = lambda x, z: (10., 11.)
        self.t.mesh.hits = lambda x, z: ((10., 0), (11., 0))
        self.assertEqual(self.check(), ())

    def test_blocked_precedence_and_catalog_restrictions(self):
        self.blocked.add((0, 0))
        self.assertEqual(self.check(), ())
        self.assertIn((0, 0), self.cells)
        self.blocked.clear()
        self.catalog.points.append(self.site("duel", category="kiboDuel"))
        self.assertEqual(self.check(), ())
        self.catalog.points.pop()
        self.t.allowed = lambda a, b: a == b
        self.assertEqual(self.check(), ())

    def test_one_shifted_ring_fails_even_when_center_is_flat(self):
        cx, cy = self.origin
        # 主起点外 3 米，只有偏移起点的外圈才会看到该点。
        self.t.mesh.hits = lambda x, z: ((11. if abs(x-7.) < .001 and abs(z-4.) < .001 else 10., 0),)
        self.assertEqual(self.check(), ())
        self.assertEqual(self.t.ground((cx, cy)), 10.)

    def test_inconsistent_or_ambiguous_shared_height(self):
        with patch.object(remote, "entry_windows", return_value=[(28., 29.), (31., 32.)]):
            self.assertEqual(self.check(), ())
        with patch.object(remote, "entry_windows",
                          side_effect=lambda t, p, k, span: [(28., 29.)] if p.x == self.origin[0] else [(30., 31.)]):
            self.assertEqual(self.check(), ())

    def test_bad_last_return_or_one_bad_motion_denies_whole_option(self):
        follow = remote.follow
        last_start = remote._ring(self.origin, self.scale)[-1]

        def fail_return(flight, goal, y, delay, **opts):
            follow(flight, goal, y, delay, **opts)
            if goal == last_start and flight.cal.forward == 9.*1.15 and delay == .1:
                raise Hold("最后一组返程异常")

        with patch.object(remote, "follow", fail_return):
            self.assertEqual(self.check(), ())

        def detour(flight, goal, y, delay, *, check_motion):
            if flight.cal.forward == 9.*.85 and delay == .05:
                check_motion(self.origin, pixel(self.t.mesh, world((2, 0))))
            follow(flight, goal, y, delay, check_motion=check_motion)

        with patch.object(remote, "follow", detour):
            self.assertEqual(self.check(), ())

    def test_failure_in_replay_cannot_claim_coverage(self):
        with patch.object(remote, "_replay", side_effect=Hold("失败")), patch.object(remote, "follow") as fly:
            self.assertEqual(self.check(), ())
            fly.assert_not_called()

    def test_cancel_during_simulation_discards_results(self):
        stopped = False
        follow = remote.follow

        def interrupt(*args, **kwargs):
            nonlocal stopped
            follow(*args, **kwargs)
            stopped = True
            raise Hold("同时失败")

        with patch.object(remote, "follow", interrupt), self.assertRaisesRegex(Hold, "停止"):
            self.check(stopped=lambda: stopped)
        with self.assertRaisesRegex(Hold, "停止"):
            self.check(stopped=lambda: True)

    def test_invalid_inputs(self):
        for limit in (0, -1, 1.5, True):
            with self.assertRaises(Hold):
                self.check(limit=limit)
        with self.assertRaises(Hold):
            self.check("a")
        self.catalog.points.append(self.site("a"))
        with self.assertRaisesRegex(Hold, "重复"):
            self.check()
        self.catalog.points.pop()
        self.t.scale = nextafter(self.scale, inf)
        with self.assertRaisesRegex(Hold, "地图"):
            self.check()

    def test_exact_height_margin_and_no_motion(self):
        profile = self.t.profile(self.origin, self.origin)
        self.assertTrue(remote._altitude(profile, 26.5))
        self.assertFalse(remote._altitude(profile, nextafter(26.5, -inf)))
        with patch.object(remote, "follow", return_value=None):
            self.assertEqual(self.check(), ())

    def test_one_shot_cancellation_is_not_a_failed_candidate(self):
        flag = False
        replay = remote._replay

        def stop_once():
            nonlocal flag
            value, flag = flag, False
            return value

        def cancel(*args):
            nonlocal flag
            replay(*args)
            flag = True

        with patch.object(remote, "_replay", cancel), self.assertRaisesRegex(Hold, "停止"):
            self.check(stopped=stop_once)

    def test_actual_return_rim_can_have_a_gap(self):
        follow = remote.follow
        returns = []
        self.t.mesh.hits = lambda x, z: () if abs(x-7.25) < .001 and abs(z-4.) < .001 else ((10., 0),)
        self.assertEqual(len(self.check()), 1)

        def move(flight, goal, y, delay, **opts):
            follow(flight, goal, y, delay, **opts)
            if goal == self.origin:
                # 回程末端仍处于 2 米交接半径，但九点干地外圈多覆盖一个缺面点。
                x, z = goal
                flight.last = remote.Fix(flight.terrain.region, (x+1.75/self.scale, z),
                                         flight.last.time, self.scale)
                returns.append(flight.last.xy)

        with patch.object(remote, "follow", move):
            self.assertEqual(self.check(), ())
        self.assertTrue(returns)

    def test_return_uses_actual_height(self):
        follow = remote.follow
        dry = remote._Search.dry
        last = None
        rejected = []

        def track(flight, goal, y, delay, **opts):
            nonlocal last
            follow(flight, goal, y, delay, **opts)
            if goal == self.origin:
                last = flight.last.xy, flight.y, y

        def check_height(search, position, height):
            if last and last[:2] == (position, height) and last[1] != last[2]:
                rejected.append(height)
                return False
            return dry(search, position, height)

        with patch.object(remote, "follow", track), patch.object(remote._Search, "dry", check_height):
            self.assertEqual(self.check(), ())
        self.assertTrue(rejected)

    def test_invalid_version_height_span_and_incomplete_models(self):
        self.t.mesh.version = "other"
        with self.assertRaisesRegex(Hold, "地图"):
            self.check()
        self.t.mesh.version = remote.VERSION
        self.cells[0, 0] = (26., float("nan"))
        with self.assertRaisesRegex(Hold, "方格"):
            self.check()
        self.cells[0, 0] = (26., 40.)
        with patch.object(remote, "EXTRA", remote.EXTRA[:-1]), self.assertRaisesRegex(Hold, "九组"):
            self.check()

    def test_same_bands_with_both_resolutions_and_unknown_columns(self):
        class Layer:
            def __init__(self, scale):
                self.scale, self.ny, self.base = scale, 24//scale, 0

        mesh = object()
        volumes = (Layer(1), Layer(2))

        def read(volume, i, j):
            if i <= -10:
                return None
            mask = np.ones(volume.ny, dtype=bool)
            mask[1 if volume.scale == 1 else 3] = False
            return mask

        with patch.object(corridor, "intervals", return_value=[(11., 14.)]), \
                patch.object(remote, "intervals", return_value=[(11., 14.)]), \
                patch.object(corridor, "column", side_effect=read), \
                patch.object(remote, "column", side_effect=read) as local:
            cached = remote._cached_bands(mesh, volumes)
            for a, b in [((0., 0.), (0., 0.)), ((1., 2.), (4., 6.)), ((-18., 0.), (-20., 3.))]:
                self.assertEqual(cached(a, b), corridor.guarded(mesh, volumes, a, b, 3.))
            self.assertTrue(local.called)
            self.assertEqual(cached((0., 0.), (0., 0.)), [(0., 1.), (2., 6.), (8., 11.), (14., 24.)])
            self.assertIsNone(cached((-18., 0.), (-20., 3.)))

    def test_bad_actual_scan_cannot_turn_back(self):
        follow = remote.follow
        scans = {pixel(self.t.mesh, world(node)) for node in self.cells if node != (0, 0)}
        visits = []

        def shifted(flight, goal, y, delay, **opts):
            self.assertFalse(getattr(flight, "bad_scan", False), "模拟扫描位置超距后不应继续返程")
            follow(flight, goal, y, delay, **opts)
            if goal in scans:
                visits.append(goal)
                flight.last = remote.Fix(flight.terrain.region, pixel(self.t.mesh, (120., 0.)),
                                         flight.last.time, self.scale)
                flight.bad_scan = True

        with patch.object(remote, "follow", shifted):
            self.assertEqual(self.check(), ())
        self.assertTrue(visits)
