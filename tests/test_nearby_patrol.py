from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from src.kibo import nearby_patrol as nearby
from src.kibo.air_line import AirStep, footprint
from src.kibo.patrol import Hold, PROJECTIONS
from src.kibo.patrol_mesh.apc_flight import Terrain
from src.kibo.patrol_mesh.apc_network import pixel


class NearbyTests(TestCase):
    def setUp(self):
        params = np.array(PROJECTIONS["xysg"])
        self.scale = float(params[2])/8192
        self.origin = (4096., 4096.)
        mesh = SimpleNamespace(region="xysg", map_params=params, hits=lambda *args: [(10., 0)],
                               world=lambda east, south: (params[0]+(east-4096)*self.scale,
                                                          params[1]-(south-4096)*self.scale))
        self.terrain = Terrain(mesh, lambda *args: [(10., 90.)], lambda *args: True)
        self.cells = {(east, north): (26., 35.) for east in range(-15, 18) for north in range(-22, 10)}
        self.blocked = set()
        self.points = [self.site("one", 16.)]

    def site(self, uid, metres):
        return SimpleNamespace(x=4096.+metres/self.scale, y=4096., category="kiboHabitat", sid=uid, region="xysg")

    def check(self, stopped=lambda: False):
        return nearby.diagnose(self.terrain, (self.cells, self.blocked), SimpleNamespace(points=self.points),
                               self.origin, stopped)

    def test_numpy_projection_real_nine_scenarios(self):
        report = self.check()
        self.assertEqual(len(nearby.SCENES), 9)
        self.assertEqual(report.trials[0].passed, 9)
        self.assertAlmostEqual(report.trials[0].metres, 16.)
        self.assertIn("九组模拟全通过 1 处", report.summary())
        self.terrain.mesh.world = lambda *args: (np.float64("nan"), 0.)
        with self.assertRaisesRegex(Hold, "投影"):
            self.check()

    def test_blocked_start_retest_avoids_entire_buffer(self):
        self.blocked = {(east, north) for east, north in self.cells
                        if (east*8+4-11)**2+(north*8+4+44)**2 <= 46**2}
        for key in self.blocked:
            self.cells.pop(key)
        with patch.object(nearby, "simulate") as simulation:
            result = self.check()
        simulation.assert_not_called()
        self.assertIn("对决", result.issue)
        self.assertIn("未核对到达路径", result.summary())
        self.assertTrue(result.intersects_caution)
        self.assertIn("禁止直达", result.summary())
        self.assertGreaterEqual(result.retest[1], 44)
        self.terrain.mesh.hits = lambda *args: [(10., 1)]
        self.assertIsNone(self.check().retest)

    def test_intermediate_bearing_is_not_due_south(self):
        goal = nearby.retest_offset(self.origin, self.scale, nearby.DIRECTIONS[7], 8.)
        self.assertGreater(goal[0], self.origin[0])
        self.assertGreater(goal[1], self.origin[1])
        self.assertIn("南偏东", nearby.DIRECTIONS[7])
        self.assertFalse(nearby.crosses_caution(self.terrain, set(), self.origin, goal))

    def test_blocked_overrides_open_cells_at_start_and_between_endpoints(self):
        self.points = [self.site("one", 48.)]
        self.blocked = {(1, -6)}
        with patch.object(nearby, "simulate") as run:
            self.assertIn("避让区", self.check().issue)
            # 所有候选都在屏障另一侧，起终点本身的方格均可用。
            self.blocked = {(3, north) for north in range(-8, -3)}
            trial, = self.check().trials
            self.assertEqual((trial.static_attempts, trial.passed, trial.metres), (0, 0, None))
            run.assert_not_called()
        self.assertTrue(self.blocked.issubset(self.cells))

    def test_tuple_query_refuses_duel_buffer_at_origin(self):
        duel = self.site("duel", 41.)
        duel.category = "kiboDuel"
        catalog = SimpleNamespace(points=[duel, *self.points])
        with patch.object(nearby, "nodes", return_value=self.cells), self.assertRaisesRegex(Hold, "对决避让区"):
            nearby.nearby_trials(self.terrain, (), catalog, self.origin, lambda: False)

    def test_one_transient_overshoot_rejects_otherwise_clear_route(self):
        # 终点 X 为 21.75，越过 22 米即接触下一格的 2 米余量。
        self.points = [self.site("one", 10.75)]
        self.blocked = {(3, -6)}
        overshoot = pixel(self.terrain.mesh, (22.1, -44.))
        follow = nearby.follow

        def drift(flight, goal, height, delay, *, check_motion=None):
            follow(flight, goal, height, delay, check_motion=check_motion)
            if (check_motion and flight.cal.forward > 9. and delay == .10
                    and abs(goal[0]-self.site_xy()[0]) < 1e-6):
                check_motion(flight.last.xy, overshoot)
                check_motion(overshoot, flight.last.xy)

        with patch.object(nearby, "OFFSETS", [(0, 0, 0)]):
            self.assertEqual(self.check().trials[0].passed, 9)
            with patch.object(nearby, "follow", drift):
                trial, = self.check().trials
        self.assertEqual((trial.static_attempts, trial.passed, trial.metres), (1, 8, None))

    def test_stopping_short_cannot_clear_a_blocked_planned_endpoint(self):
        target = (22.1, -44.)
        end = pixel(self.terrain.mesh, target)
        steps = (AirStep(end, 26., 35., 30.),)
        legs, height = nearby.constant_line(self.terrain, self.origin, steps, lambda: False)
        self.cells.pop((3, -6))
        # 九组均可能提前停在 X < 22 的安全侧，原计划仍进入避让余量。
        self.assertEqual(nearby.simulate(self.terrain, self.cells, self.origin, target, legs, height,
                                         lambda: False), 0)

    def test_motion_checks_crossed_cells_even_when_both_ends_are_clear(self):
        target = nearby.projected(self.terrain.mesh, self.site_xy())
        legs, height = nearby.constant_line(self.terrain, self.origin,
                                           (AirStep(self.site_xy(), 26., 35., 30.),), lambda: False)
        self.cells[2, -5] = (height+1., height+2.)
        follow = nearby.follow

        def detour(flight, goal, y, delay, *, check_motion=None):
            if check_motion:
                # 对角经过限高格的扩展角，两端覆盖均不含该格。
                check_motion(pixel(self.terrain.mesh, (19., -44.)), pixel(self.terrain.mesh, (27., -40.)))
            follow(flight, goal, y, delay, check_motion=check_motion)

        with patch.object(nearby, "follow", detour):
            self.assertEqual(nearby.simulate(self.terrain, self.cells, self.origin, target, legs, height,
                                             lambda: False), 0)

    def test_no_valid_cells_or_boundary(self):
        self.cells.clear()
        self.assertIn("安全方格", self.check().issue)
        self.terrain.restriction = lambda *args: "地图边界余量不足"
        self.assertIn("边界", self.check().issue)
        self.assertIsNone(self.check().retest)

    def test_empty_or_incompatible_profile(self):
        with patch.object(nearby, "air_plan", return_value=()):
            self.assertEqual(self.check().trials[0].static_attempts, 0)
        step = AirStep(self.site_xy(), 63., 65., 64.)
        with self.assertRaisesRegex(Hold, "高度不相交"):
            nearby.constant_line(self.terrain, self.origin, (step,), lambda: False)

    def site_xy(self):
        return self.points[0].x, self.points[0].y

    def test_cancel_duplicate_and_range(self):
        with self.assertRaisesRegex(Hold, "已停止"):
            self.check(lambda: True)
        self.points.extend([self.site("near", 1.99), self.site("far", 100.01)])
        self.assertEqual([trial.site for trial in self.check().trials], ["one"])
        self.points.append(self.points[0])
        with self.assertRaisesRegex(Hold, "重复"):
            self.check()
        self.terrain.mesh.map_params[0] += .001
        with self.assertRaisesRegex(Hold, "比例"):
            self.check()

    def test_fifth_candidate_and_stop_at_five(self):
        for final in (8, 9):
            with patch.object(nearby, "simulate", side_effect=[8]*4+[final, 9]) as run:
                trial = self.check().trials[0]
            self.assertEqual(run.call_count, 5)
            self.assertEqual(trial.static_attempts, 5)
            self.assertEqual(trial.passed, final)
            self.assertEqual(trial.metres is not None, final == 9)

    def test_simulated_drift_into_blocked_cell(self):
        steps = (AirStep(self.site_xy(), 26., 35., 30.),)
        legs, height = nearby.constant_line(self.terrain, self.origin, steps, lambda: False)
        endpoint = nearby.projected(self.terrain.mesh, self.site_xy())
        for key in footprint(endpoint, endpoint):
            self.cells.pop(key)
        self.assertEqual(nearby.simulate(self.terrain, self.cells, self.origin, endpoint, legs, height, lambda: False), 0)
