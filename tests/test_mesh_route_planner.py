from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.kibo.contracts import MeshRouteRequest
from src.kibo.mesh_route_planner import MeshRoutePlanningError, plan_mesh_route
from src.kibo.patrol_mesh import apc_local


class _Mesh:
    map_params = (0.0, 0.0, 1000.0)


def _terrain():
    return SimpleNamespace(mesh=_Mesh(), volumes=())


def _solver(*, visits=("target-1",), missing=(), nodes=((1, 2), (2, 2)), spans=((20, 60, 40),)):
    return lambda terrain, volumes, catalog: {
        "region": "xysg",
        "legs": [{"route": list(nodes), "spans": list(spans),
                  "visits": [{"node": nodes[-1], "ids": list(visits)}]}],
        "missing": list(missing),
    }


class MeshRoutePlannerTests(unittest.TestCase):
    def setUp(self):
        self.request = MeshRouteRequest(
            region="xysg", mesh_version=apc_local.VERSION,
            targets=("target-1",), risk_ack=False, allow_input=False,
        )

    def _plan(self, request=None, solver=None):
        with patch("src.kibo.mesh_route_planner._mesh_digest", return_value="d" * 64), \
             patch("src.kibo.mesh_route_planner.apc_local.load", return_value=_terrain()):
            return plan_mesh_route(request or self.request, Path("mesh"), object(), solver=solver or _solver())

    def test_valid_plan_is_deterministic_and_fail_closed_without_input_permission(self):
        first = self._plan()
        second = self._plan()
        self.assertEqual(first, second)
        self.assertFalse(first.executable)
        self.assertIn("risk acknowledgement", first.reason)
        self.assertEqual(first.mesh_digest, "d" * 64)
        self.assertEqual(first.legs[0].points[0]["x"], 4194.304)
        self.assertEqual(first.legs[0].altitude_window, (20.0, 60.0))

    def test_risk_ack_and_input_permission_enable_only_the_plan(self):
        request = MeshRouteRequest(
            region="xysg", mesh_version=apc_local.VERSION,
            targets=("target-1",), risk_ack=True, allow_input=True,
        )
        plan = self._plan(request)
        self.assertTrue(plan.executable)
        self.assertEqual(plan.reason, "")

    def test_version_mismatch_returns_blocked_plan(self):
        request = MeshRouteRequest(region="xysg", mesh_version="old", targets=())
        plan = self._plan(request)
        self.assertFalse(plan.executable)
        self.assertEqual(plan.legs, ())
        self.assertIn("version mismatch", plan.reason)

    def test_missing_targets_are_blocked(self):
        plan = self._plan(solver=_solver(missing=("target-2",)))
        self.assertFalse(plan.executable)
        self.assertIn("uncovered", plan.reason)

    def test_duplicate_solver_target_is_rejected(self):
        solver = lambda terrain, volumes, catalog: {
            "region": "xysg",
            "legs": [
                {"route": [(1, 2), (2, 2)], "spans": [(20, 60)],
                 "visits": [{"ids": ["target-1"]}]},
                {"route": [(3, 2), (4, 2)], "spans": [(20, 60)],
                 "visits": [{"ids": ["target-1"]}]},
            ],
            "missing": [],
        }
        with self.assertRaises(MeshRoutePlanningError):
            self._plan(solver=solver)

    def test_bad_node_is_rejected(self):
        with self.assertRaises(MeshRoutePlanningError):
            self._plan(solver=_solver(nodes=((1, 2), (2.5, 2))))

    def test_solver_value_error_returns_blocked_plan(self):
        plan = self._plan(solver=lambda *_: (_ for _ in ()).throw(ValueError("bad")))
        self.assertFalse(plan.executable)
        self.assertIn("ValueError", plan.reason)

    def test_default_solver_receives_validated_target_levels(self):
        result = _solver()(_terrain(), (), object())
        with patch("src.kibo.mesh_route_planner._mesh_digest", return_value="d" * 64), \
                patch("src.kibo.mesh_route_planner.apc_local.load", return_value=_terrain()), \
                patch("src.kibo.mesh_route_planner.load_target_levels",
                      return_value={"target-1": (123.4,)}), \
                patch("src.kibo.mesh_route_planner.apc_network.solve",
                      return_value=result) as solve:
            plan = plan_mesh_route(self.request, Path("mesh"), object())
        self.assertFalse(plan.executable)
        self.assertEqual(solve.call_args.kwargs["target_levels"], {"target-1": (123.4,)})


if __name__ == "__main__":
    unittest.main()
