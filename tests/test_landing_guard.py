import unittest
from collections.abc import Callable
from unittest.mock import patch

from time import perf_counter
from types import SimpleNamespace

from src.kibo.landing_guard import (LandingEvidence, LandingPointResult, check_landing,
                                    inspect_landing, review_landing, validate_landing)
from src.kibo.patrol_mesh.apc_flight import Terrain

try:
    from test_foot_approach import CENTER, Scene
except ModuleNotFoundError:
    from tests.test_foot_approach import CENTER, Scene


def evidence(**changes: object) -> LandingEvidence:
    values: dict[str, object] = {
        "ground_y": 10.0,
        "triangle_ground_y": 10.0,
        "voxel_ground_y": 10.0,
        "headroom_m": 3.0,
    }
    values.update(changes)
    return LandingEvidence(**values)


class LandingGuardTest(unittest.TestCase):
    def test_review_follows_bent_polyline_by_arclength(self) -> None:
        scene = Scene(distance=40.0)
        origin = (CENTER[0] + 8.0, CENTER[1] + 4.0)
        route = SimpleNamespace(
            region="xysg",
            waypoints=(
                SimpleNamespace(x=CENTER[0], y=CENTER[1], stroke_start=False),
                SimpleNamespace(x=CENTER[0] + 16.0, y=CENTER[1], stroke_start=False),
                SimpleNamespace(x=CENTER[0] + 16.0, y=CENTER[1] + 16.0, stroke_start=False),
            ),
        )

        def fake_check(terrain: Terrain, volumes: tuple[object, ...], point: tuple[float, float],
                       *, stopped: Callable[[], bool]) -> LandingPointResult:
            if point == origin:
                return LandingPointResult(point, False, "测试原点拒绝")
            if point[0] > CENTER[0] + 15.0 and point[1] > CENTER[1] + 2.0:
                return LandingPointResult(point, True)
            return LandingPointResult(point, False, "测试候选拒绝")

        with patch("src.kibo.landing_guard.inspect_landing", side_effect=fake_check):
            result = review_landing(scene.t, tuple(scene.volumes), origin, route, 1,
                                    max_distance_m=30.0)
        self.assertEqual(result.status, "adjusted")
        self.assertIsNotNone(result.selected)
        self.assertGreater(result.selected[1], CENTER[1])
        self.assertLessEqual(result.checked[1].route_distance_m, 30.0)

    def test_review_rejects_cross_stroke_and_cross_region_routes(self) -> None:
        scene = Scene(distance=40.0)
        origin = (CENTER[0] + 8.0, CENTER[1])
        cross_stroke = SimpleNamespace(
            region="xysg",
            waypoints=(
                SimpleNamespace(x=CENTER[0], y=CENTER[1], stroke_start=False),
                SimpleNamespace(x=CENTER[0] + 16.0, y=CENTER[1], stroke_start=False),
                SimpleNamespace(x=CENTER[0] + 16.0, y=CENTER[1] + 16.0, stroke_start=True),
            ),
        )
        with patch("src.kibo.landing_guard.inspect_landing",
                   return_value=LandingPointResult(origin, False, "测试原点拒绝")):
            result = review_landing(scene.t, tuple(scene.volumes), origin, cross_stroke, 1)
        self.assertEqual(result.status, "rejected")
        self.assertTrue(all(item.point[1] == CENTER[1] for item in result.checked))

        cross_region = SimpleNamespace(
            region="fls",
            waypoints=(
                SimpleNamespace(x=CENTER[0], y=CENTER[1], stroke_start=False),
                SimpleNamespace(x=CENTER[0] + 16.0, y=CENTER[1], stroke_start=False),
            ),
        )
        result = review_landing(scene.t, tuple(scene.volumes), origin, cross_region, 1)
        self.assertEqual(result.status, "rejected")
        self.assertIn("跨区域", result.reason or "")

    def test_review_stopped_callback_exception_is_terminal(self) -> None:
        scene = Scene(distance=40.0)

        def stopped() -> bool:
            raise OSError("test stop source")

        result = review_landing(scene.t, tuple(scene.volumes), CENTER,
                                (CENTER, (CENTER[0] + 16.0, CENTER[1])), 0,
                                stopped=stopped)
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.reason, "停止状态不可用")
        self.assertEqual(len(result.checked), 1)

    def test_inspect_landing_uses_whole_disk_gate(self) -> None:
        scene = Scene(distance=40.0)
        with patch("src.kibo.landing_guard._whole_disk", return_value="整盘净空不足"):
            result = inspect_landing(scene.t, tuple(scene.volumes), CENTER)
        self.assertFalse(result.valid)
        self.assertEqual(result.reason, "整盘净空不足")

    def test_review_distance_is_bounded(self) -> None:
        scene = Scene(distance=40.0)
        with self.assertRaisesRegex(ValueError, "搜索距离无效"):
            review_landing(scene.t, tuple(scene.volumes), CENTER,
                           (CENTER, (CENTER[0] + 16.0, CENTER[1])), 0,
                           max_distance_m=30.0001)

    def test_real_mesh_point_check_uses_surface_and_voxel_strip(self) -> None:
        scene = Scene(distance=40.0)
        result = inspect_landing(scene.t, tuple(scene.volumes), CENTER)
        self.assertTrue(result.valid, result.reason)
        self.assertEqual(result.samples, 9)
        self.assertIsNotNone(result.ground_m)

    def test_real_mesh_review_only_searches_current_adjacent_segment(self) -> None:
        scene = Scene(distance=40.0)
        origin = (CENTER[0] + 8.0, CENTER[1])
        route = (CENTER, (CENTER[0] + 16.0, CENTER[1]),
                 (CENTER[0] + 16.0, CENTER[1] + 16.0))
        real_inspect = inspect_landing

        def fake_check(terrain: Terrain, volumes: tuple[object, ...], point: tuple[float, float],
                       *, stopped: Callable[[], bool]) -> LandingPointResult:
            if point == origin:
                return LandingPointResult(point, False, "测试原点拒绝")
            return real_inspect(terrain, volumes, point, stopped=stopped)

        with patch("src.kibo.landing_guard.inspect_landing", side_effect=fake_check):
            result = review_landing(scene.t, tuple(scene.volumes), origin, route, 1,
                                    max_distance_m=30.0)
        self.assertEqual(result.status, "adjusted")
        self.assertIsNotNone(result.selected)
        self.assertLessEqual(result.checked[1].route_distance_m, 30.0)
        self.assertTrue(all(item.point[1] == CENTER[1] for item in result.checked))

    def test_real_mesh_rejects_water_or_missing_face_without_fallback(self) -> None:
        scene = Scene(distance=40.0)
        scene.m.tags[:] = 1
        result = inspect_landing(scene.t, tuple(scene.volumes), CENTER)
        self.assertFalse(result.valid)
        self.assertIn("水面", result.reason or "")

    def test_real_mesh_small_sample_is_bounded(self) -> None:
        scene = Scene(distance=40.0)
        started = perf_counter()
        result = inspect_landing(scene.t, tuple(scene.volumes), CENTER)
        elapsed = perf_counter() - started
        self.assertTrue(result.valid, result.reason)
        self.assertLess(elapsed, 2.0)

    def test_stopped_callback_rejects_without_continuing_search(self) -> None:
        scene = Scene(distance=40.0)
        calls = 0

        def stopped() -> bool:
            nonlocal calls
            calls += 1
            return calls >= 2

        result = review_landing(scene.t, tuple(scene.volumes), CENTER,
                                (CENTER, (CENTER[0] + 16.0, CENTER[1])), 0,
                                stopped=stopped)
        self.assertEqual(result.status, "rejected")
        self.assertIn("停止", result.reason or "")

    def test_flat_dry_consistent_point_is_accepted_without_touchdown_claim(self) -> None:
        origin = (100.0, 100.0)
        result = check_landing(origin, (origin, (101.0, 100.0)), 0, {origin: evidence()})
        self.assertEqual((result.status, result.selected, result.checked[0].valid),
                         ("accepted", origin, True))
        self.assertIsNone(result.grounded)
        self.assertFalse(result.executable)

    def test_invalid_origin_uses_nearest_previous_or_next_route_point(self) -> None:
        origin = (100.0, 100.0)
        before = (98.0, 100.0)
        after = (103.0, 100.0)
        source = {origin: evidence(water=True), before: evidence(), after: evidence()}
        result = check_landing(origin, (before, origin, after), 1, source)
        self.assertEqual(result.status, "adjusted")
        self.assertEqual(result.selected, before)
        self.assertEqual([item.point for item in result.checked], [origin, before])

    def test_headroom_and_mesh_disagreement_are_rejected(self) -> None:
        origin = (100.0, 100.0)
        source = {origin: evidence(headroom_m=2.49, voxel_ground_y=10.2)}
        result = check_landing(origin, (origin,), 0, source)
        self.assertEqual(result.status, "rejected")
        self.assertIn("没有合格", result.reason or "")
        self.assertEqual(result.checked[0].reason, "体素与三角面高度不一致")

    def test_missing_grid_is_an_explicit_rejection(self) -> None:
        origin = (100.0, 100.0)
        result = check_landing(origin, (origin,), 0, {})
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.checked[0].reason, "缺少网格证据")
        self.assertIsNone(result.selected)

    def test_explicit_water_stays_hard_rejection_even_without_height(self) -> None:
        origin = (100.0, 100.0)
        result = check_landing(
            origin,
            (origin,),
            0,
            {origin: evidence(water=True, ground_y=None, triangle_ground_y=None,
                              voxel_ground_y=None, headroom_m=None)},
        )
        self.assertEqual(result.checked[0].reason, "水面或非普通导航面")

    def test_missing_height_without_known_surface_stays_unknown_reason(self) -> None:
        origin = (100.0, 100.0)
        result = check_landing(
            origin,
            (origin,),
            0,
            {origin: evidence(ground_y=None, triangle_ground_y=None,
                              voxel_ground_y=None, headroom_m=None)},
        )
        self.assertEqual(result.checked[0].reason, "缺少网格高度或净空")

    def test_out_of_bounds_is_rejected_as_input_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "超出地图范围"):
            check_landing((8192.0, 100.0), ((8192.0, 100.0),), 0, {})

    def test_no_candidate_keeps_origin_unselected(self) -> None:
        origin = (100.0, 100.0)
        route = ((99.0, 100.0), origin, (101.0, 100.0))
        source = {point: evidence(water=True) for point in route}
        result = validate_landing(origin, route, 1, source)
        self.assertEqual(result.status, "rejected")
        self.assertIsNone(result.selected)
        self.assertEqual(len(result.checked), 3)

    def test_disabled_returns_the_unchanged_origin_without_querying_evidence(self) -> None:
        origin = (100.0, 100.0)

        def fail(_: tuple[float, float]) -> LandingEvidence:
            raise AssertionError("disabled guard must not query the mesh")

        result = check_landing(origin, (), 0, fail, enabled=False)
        self.assertEqual((result.status, result.origin, result.selected),
                         ("disabled", origin, origin))
        self.assertEqual(result.checked, ())
        self.assertIsNone(result.grounded)


if __name__ == "__main__":
    unittest.main()
