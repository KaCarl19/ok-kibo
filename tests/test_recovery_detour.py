"""三维脱困选向的纯逻辑专项，不接窗口、游戏或输入后端。"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.kibo.recovery_detour import (
    RecoveryMarker,
    RecoveryRejected,
    RecoverySample,
    _corridor_room,
    choose_detour,
    make_owner_selector,
    plan_recovery,
)
from src.kibo.patrol_mesh.apc_flight import Profile
from src.kibo.patrol_mesh.apc_flight import Hold
from src.kibo.patrol_mesh.extract import MAPS, VERSION


BASE = RecoveryMarker(mode="base_recovery", reason="底座原恢复标记")
ORIGIN = (10.0, 20.0)


class RecoveryDetourTests(unittest.TestCase):
    def test_owner_selector_rejects_wrong_region_without_geometry(self) -> None:
        from src.kibo.patrol_mesh.apc_flight import Terrain
        terrain = object.__new__(Terrain)
        terrain.region = "xysg"
        terrain.scale = .25
        selector = make_owner_selector(terrain, ())
        self.assertIsNone(selector("fls", ORIGIN, .25, (0.0, 60.0), 16.0))

    def test_disabled_choose_is_none_and_does_not_read_inputs(self) -> None:
        calls = 0

        def stopped() -> bool:
            nonlocal calls
            calls += 1
            return True

        self.assertIsNone(
            choose_detour(SimpleNamespace(), (), ORIGIN, (0.0,), distance_m=3.0,
                          enabled=False, stopped=stopped)
        )
        self.assertEqual(calls, 0)

    def test_plan_requires_the_whole_distance_and_keeps_direction_order(self) -> None:
        visited: list[tuple[float, float]] = []

        def probe(point: tuple[float, float]) -> RecoverySample:
            visited.append(point)
            east = point[0] - ORIGIN[0]
            north = ORIGIN[1] - point[1]
            if east > 0.0:
                return RecoverySample(True, 4.0, True)
            if north <= 3.0:
                return RecoverySample(True, 3.0, True)
            return RecoverySample(False, 0.0, False)

        marker = plan_recovery(ORIGIN, (90.0, 0.0), probe, BASE,
                               step_m=1.0, max_distance_m=3.0)
        self.assertEqual(marker.direction_deg, 90.0)
        self.assertEqual(marker.distance_m, 3.0)
        self.assertEqual(marker.point, (13.0, 20.0))
        self.assertEqual(len(visited), 4)

    def test_blocked_near_cell_cannot_jump_to_far_safe_cell(self) -> None:
        def probe(point: tuple[float, float]) -> RecoverySample:
            distance = abs(point[0] - ORIGIN[0]) + abs(point[1] - ORIGIN[1])
            if distance <= 1.01:
                return RecoverySample(False, 9.0, True)
            return RecoverySample(True, 9.0, True)

        with self.assertRaises(RecoveryRejected):
            plan_recovery(ORIGIN, (90.0,), probe, BASE, step_m=1.0,
                          max_distance_m=4.0)

    def test_choose_returns_pixel_target_and_uses_first_success(self) -> None:
        mesh = SimpleNamespace(region="xysg", version=VERSION,
                               map_params=MAPS["xysg"])
        volumes = (SimpleNamespace(scale=1, region="xysg", version=VERSION),)
        terrain = SimpleNamespace(region="xysg", mesh=mesh,
                                  scale=MAPS["xysg"][2] / 8192.0)
        seen: list[tuple[float, float]] = []

        def corridor_room(_terrain: object, _volumes: tuple[object, ...],
                          _start: tuple[float, float], end: tuple[float, float],
                          _stopped: object) -> float:
            seen.append(end)
            if len(seen) == 1:
                raise ValueError("第一方向受阻")
            return 7.0

        with patch("src.kibo.recovery_detour._corridor_room", corridor_room):
            marker = choose_detour(terrain, volumes, (100.0, 100.0), (0.0, 90.0),
                                   distance_m=1.0)
        self.assertIsNotNone(marker)
        assert marker is not None
        self.assertEqual(marker.direction_deg, 90.0)
        self.assertEqual(marker.distance_m, 1.0)
        self.assertAlmostEqual(marker.point[0], 100.0 + 1.0 / terrain.scale)
        self.assertAlmostEqual(marker.point[1], 100.0)

    def test_connected_opening_rejects_unrelated_upper_layer(self) -> None:
        mesh = SimpleNamespace(world=lambda x, y: (x, y))
        terrain = SimpleNamespace(
            mesh=mesh,
            profile=lambda _start, _end: Profile(
                1.0, 1.0, 1.0, 1.0, ((25.0, 40.0),),
                ((1.0, 20.0), (25.0, 40.0)), (11.0, 10.0), 1.0
            ),
        )
        volumes = (SimpleNamespace(scale=1),)
        with patch("src.kibo.recovery_detour._surface_range", return_value=(1.0, 1.0)),              patch("src.kibo.recovery_detour.corridor.guarded",
                   return_value=((25.0, 40.0),)):
            with self.assertRaises(Hold):
                _corridor_room(terrain, volumes, (10.0, 10.0), (11.0, 10.0),
                               lambda: False)

    def test_invalid_direction_sample_and_missing_geometry_reject(self) -> None:
        with self.assertRaises(RecoveryRejected):
            plan_recovery(ORIGIN, (float("nan"),),
                          lambda _point: RecoverySample(True, 4.0, True), BASE)
        with self.assertRaises(RecoveryRejected):
            plan_recovery(ORIGIN, (0.0,), lambda _point: object(), BASE)
        with self.assertRaises(RecoveryRejected):
            choose_detour(SimpleNamespace(), (), ORIGIN, (0.0,), distance_m=1.0)


if __name__ == "__main__":
    unittest.main()
