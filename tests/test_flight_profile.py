"""合成地形与回执。测试只读测高旁路，不向导航提供下降决策。"""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from src.kibo.patrol_mesh import flight_profile as fp
from src.kibo.patrol_mesh.apc_flight import Terrain


def plain():
    return SimpleNamespace(scale=1., region="xysg", ground=lambda _: 23.)


class GroundInspectionTests(TestCase):
    def test_gap_preserves_local_distance_without_connecting_its_edges(self):
        terrain = plain()
        terrain.ground = lambda p: float("nan") if 3 <= p[0] <= 5 else p[0]
        result = fp.inspect_ground(terrain, (0, 1), (8, 1))
        self.assertEqual((result.measured_m, result.length_m), (4., 8.))
        self.assertIsNone(result.complete)
        self.assertIsNone(fp.profile(terrain, (0, 1), (8, 1)))

    def test_single_valid_point_has_no_measurable_span(self):
        terrain = plain()
        terrain.ground = lambda p: 4. if p[0] == 2 else None
        result = fp.inspect_ground(terrain, (0, 0), (4, 0))
        self.assertEqual(result.measured_m, 0.)
        self.assertIsNone(result.complete)

    def test_subnormal_length_with_missing_ground_cannot_divide_by_zero(self):
        terrain = plain()
        terrain.scale = 5e-324
        terrain.ground = Mock(side_effect=ValueError("无地面"))
        self.assertIsNone(fp.profile(terrain, (0, 0), (1, 0)))

    def test_full_cliff_keeps_peak_and_endpoints_in_both_directions(self):
        terrain = plain()
        terrain.scale = .5
        terrain.ground = lambda p: 83. if 7 < p[0] < 9 else (17. if p[0] < 7 else -2.)
        for start, end, rise in ((0., 16., 66.), (16., 0., 85.)):
            row = fp.inspect_ground(terrain, (start, 0), (end, 0))
            self.assertEqual((row.length_m, row.measured_m), (8., 8.))
            self.assertEqual(row.complete.rise, rise)

    def test_bridge_water_and_absent_ground_do_not_join_dry_land(self):
        for hits in ((), ((2., 1),), ((2., 0), (8., 0))):
            mesh = SimpleNamespace(region="xysg", map_params=(0, 0, 8192),
                                   world=lambda x, y: (x, y),
                                   hits=lambda x, y: hits if x == 4. else ((2., 0),))
            grid = Terrain(mesh, None, None)
            row = fp.inspect_ground(grid, (0, 0), (8, 0))
            self.assertIsNone(row.complete)
            self.assertEqual(row.measured_m, 4.)
            review = fp.HeightReview()
            self.assertEqual(review.update(grid, (0, 0), 0., 1., (0., 22.)), (22., 0.))
            self.assertIsNone(review.update(grid, (8, 0), 1., 1.))

    def test_bad_inputs_and_limit_do_not_start_an_unbounded_scan(self):
        terrain = plain()
        terrain.ground = Mock(return_value=3.)
        for stop in ((0, 0), None, (8192, 2), (float("nan"), 4), (10**500, 1)):
            self.assertIsNone(fp.profile(terrain, (0, 0), stop))
        self.assertEqual(fp.inspect_ground(terrain, (0, 0), (289, 0)).length_m, 289.)
        self.assertIsNone(fp.profile(None, (0, 0), (1, 0)))
        terrain.ground.assert_not_called()
        row = fp.profile(terrain, (0, 0), (288, 0))
        self.assertLessEqual(row.samples, 145)
        self.assertEqual(row.samples, terrain.ground.call_count)


class HeightContinuityTests(TestCase):
    def setUp(self):
        self.grid = plain()
        self.review = fp.HeightReview()
        self.assertEqual(self.review.update(self.grid, (2, 1), 10., 6., grounded=True),
                         (0., 0.))

    def test_jump_must_not_reanchor_from_recent_or_delayed_visual(self):
        for grid, xy, now, integral in ((plain(), (2, 1), 10.2, 6.),
                                        (self.grid, (35, 1), 10.2, 6.),
                                        (self.grid, (2, 1), 10.2, 17.),
                                        (self.grid, (2, 1), 12.1, 6.)):
            review = fp.HeightReview()
            review.update(self.grid, (2, 1), 10., 6., grounded=True)
            self.assertIsNone(review.update(grid, xy, now, integral, (now-.1, 30.)))
            self.assertIsNone(review.update(grid, xy, now+.2, integral, (now, 24.)))
            self.assertEqual(review.update(grid, xy, now+.4, integral, (now+.4, 21.)),
                             (21., 0.))

    def test_loss_rejects_readings_issued_during_unusable_frame(self):
        self.assertIsNone(self.review.update(None, None, 10.2, 6., (10.2, 24.)))
        self.assertIsNone(self.review.update(self.grid, (2, 1), 10.3, 6., (10.2, 24.)))
        self.assertEqual(self.review.update(self.grid, (2, 1), 10.5, 6., (10.5, 18.)),
                         (18., 0.))

    def test_missing_clock_prevents_reuse_of_same_visual_stamp(self):
        self.assertIsNone(self.review.update(self.grid, (2, 1), None, 6., (10.2, 24.)))
        self.assertIsNone(self.review.update(self.grid, (2, 1), 10.3, 6., (10.2, 24.)))
        self.assertEqual(self.review.update(self.grid, (2, 1), 10.5, 6., (10.5, 18.)),
                         (18., 0.))

    def test_exact_visual_age_limit_and_outdated_observation(self):
        review = fp.HeightReview()
        self.assertIsNone(review.update(self.grid, (2, 1), 1.1, 6., (0., 18.)))
        self.assertEqual(review.update(self.grid, (2, 1), 2.5, 6., (1.5, 18.)), (18., 1.))
        self.assertEqual(review.update(self.grid, (2, 1), 3.5, 4., (1.5, 40.)), (16., 2.))

    def test_reused_object_with_new_map_or_scale_invalidates_reference(self):
        self.grid.region = "fls"
        self.assertIsNone(self.review.update(self.grid, (2, 1), 10.2, 6., (10.2, 30.)))
        self.review.update(self.grid, (2, 1), 10.4, 6., grounded=True)
        self.grid.scale = .5
        self.assertIsNone(self.review.update(self.grid, (2, 1), 10.6, 6.))

    def test_duplicate_or_reversed_clock_and_invalid_scale(self):
        for stamp in (10., 9.9):
            self.assertIsNone(self.review.update(self.grid, (2, 1), stamp, 6., (stamp, 26.)))
        for scale in (None, 0, False, float("inf"), float("nan")):
            self.grid.scale = scale
            self.assertIsNone(self.review.update(self.grid, (2, 1), 10.4, 6., grounded=True))
            self.assertIsNone(fp.profile(self.grid, (0, 0), (2, 0)))

    def test_fragmented_or_abnormal_readings_do_not_refresh_stamp(self):
        grid = self.grid
        for bad in ((10.3, 24.), (10.1, True), (10.1, -1.), (10.1, 61.),
                    (10.1, 10**500), (10.1,), "24"):
            review = fp.HeightReview()
            self.assertIsNone(review.update(grid, (2, 1), 10.2, 6., bad))

    def test_loss_of_clearance_drops_reference_until_a_new_measurement(self):
        self.grid.ground = lambda p: 23. if p[0] < 4. else 49.
        self.assertIsNone(self.review.update(self.grid, (4, 1), 10.5, 9.))
        self.assertIsNone(self.review.update(self.grid, (2, 1), 10.8, 7., (10.4, 30.)))
        self.assertEqual(self.review.update(self.grid, (2, 1), 11., 7., grounded=True),
                         (0., 0.))
