import unittest
from types import SimpleNamespace
from unittest.mock import PropertyMock, patch

from src.kibo.contracts import MeshRouteLeg, MeshRoutePlan
from src.tasks.KiboRouteTask import KiboRouteTask


def _plan(*, executable=True):
    return MeshRoutePlan(
        schema=1,
        region="xysg",
        mesh_version="local-v1",
        mesh_digest="digest-1234567890",
        legs=(MeshRouteLeg(
            points=({"x": 10, "y": 20}, {"x": 10, "y": 20}, {"x": 30, "y": 40, "scan": False}),
            altitude_window=(18.0, 34.0),
            visits=("kibo-a",),
        ),),
        executable=executable,
        reason="" if executable else "risk acknowledgement and input permission are required",
    )


def _entry_plan(*, executable=True):
    return MeshRoutePlan(
        schema=1,
        region="xysg",
        mesh_version="local-v1",
        mesh_digest="digest-entry-1234",
        legs=(MeshRouteLeg(
            points=({"x": 10, "y": 20, "entry_smoke": True},
                    {"x": 30, "y": 40, "entry_smoke": True}),
            altitude_window=(18.0, 34.0),
            visits=(),
        ),),
        executable=executable,
        reason="" if executable else "risk acknowledgement and input permission are required",
    )


class MeshRouteTaskTests(unittest.TestCase):
    def test_adapter_preserves_mesh_source_and_identity(self):
        route = KiboRouteTask._mesh_route_from_plan(_plan())
        self.assertEqual(route.source, "mesh")
        self.assertEqual([(p.x, p.y) for p in route.waypoints], [(10.0, 20.0), (30.0, 40.0)])
        self.assertEqual(route.mesh_metadata["mesh_version"], "local-v1")
        self.assertEqual(route.mesh_metadata["plan_schema"], 1)
        self.assertEqual(route.mesh_metadata["altitude_windows"], ((18.0, 34.0),))
        self.assertEqual(route.mesh_metadata["visits"], ("kibo-a",))

    def test_non_executable_plan_fails_closed(self):
        with self.assertRaises(RuntimeError):
            KiboRouteTask._mesh_route_from_plan(_plan(executable=False))

    def test_multiple_mesh_legs_fail_closed_in_single_leg_adapter(self):
        plan = _plan()
        plan = MeshRoutePlan(
            schema=plan.schema,
            region=plan.region,
            mesh_version=plan.mesh_version,
            mesh_digest=plan.mesh_digest,
            legs=plan.legs + plan.legs,
            executable=True,
        )
        with self.assertRaisesRegex(RuntimeError, "多个不连通航段"):
            KiboRouteTask._mesh_route_from_plan(plan)

    def test_load_calls_planner_after_location_and_logs_identity(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {"我已了解键鼠模拟的封号风险": True}
        task.log_info = unittest.mock.Mock()
        sample = SimpleNamespace(located=True, region="xysg")
        with patch("src.kibo.susu.load", return_value={}) as catalog, \
                patch("src.kibo.mesh_route_planner.plan_mesh_route", return_value=_plan()) as planner, \
                patch("src.kibo.mesh_execution_gate.check_mesh_audit", return_value=(True, "")):
            route = task._load_mesh_route(lambda: sample)
        self.assertEqual(route.source, "mesh")
        self.assertTrue(planner.called)
        self.assertTrue(catalog.called)
        self.assertTrue(any("自主网格计划已加载" in call.args[0]
                            for call in task.log_info.call_args_list))

    def test_full_mesh_route_stops_when_scene_audit_is_not_ready(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {"我已了解键鼠模拟的封号风险": True}
        task.log_info = unittest.mock.Mock()
        sample = SimpleNamespace(located=True, region="xysg")
        with patch("src.kibo.susu.load", return_value={}), \
                patch("src.kibo.mesh_route_planner.plan_mesh_route", return_value=_plan()), \
                patch("src.kibo.mesh_execution_gate.check_mesh_audit",
                      return_value=(False, "scene audit is not ready")):
            with self.assertRaises(RuntimeError):
                task._load_mesh_route(lambda: sample)

    def test_external_mesh_json_is_rejected(self):
        route = SimpleNamespace(source="mesh")
        with self.assertRaises(RuntimeError):
            KiboRouteTask._reject_external_mesh_route(route)
        planned = SimpleNamespace(source="planned")
        self.assertIs(KiboRouteTask._reject_external_mesh_route(planned), planned)

    def test_risk_revocation_reaches_planner_and_is_rejected(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {"我已了解键鼠模拟的封号风险": False}
        task.log_info = unittest.mock.Mock()
        sample = SimpleNamespace(located=True, region="xysg")
        blocked = _plan(executable=False)
        with patch("src.kibo.susu.load", return_value={}), \
                patch("src.kibo.mesh_route_planner.plan_mesh_route", return_value=blocked) as planner:
            with self.assertRaises(RuntimeError):
                task._load_mesh_route(lambda: sample)
        request = planner.call_args.args[0]
        self.assertFalse(request.risk_ack)
        self.assertTrue(request.allow_input)

    def test_entry_route_adapter_marks_a_two_point_no_visit_segment(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {
            "我已了解键鼠模拟的封号风险": True,
            "单入口站点": "transfer.test",
            "单入口最大距离(米)": 12.0,
        }
        task.log_info = unittest.mock.Mock()
        sample = SimpleNamespace(located=True, region="xysg", x=100.0, y=100.0, mounted=True)
        with patch("src.kibo.susu.load", return_value={}), \
                patch("src.kibo.mesh_entry_smoke.plan_mesh_entry_smoke",
                      return_value=_entry_plan()) as planner:
            route = task._load_mesh_entry_route(lambda: sample)
        self.assertEqual(route.source, "mesh")
        self.assertTrue(route.mesh_metadata["entry_smoke"])
        self.assertTrue(route.mesh_metadata["mesh_folder"])
        self.assertEqual(route.mesh_metadata["visits"], ())
        self.assertEqual(len(route.waypoints), 2)
        audit_path = planner.call_args.kwargs["audit_path"]
        self.assertTrue(audit_path.is_absolute())
        self.assertEqual(planner.call_args.args[0].max_distance_m, 12.0)

    def test_entry_guard_rejects_binding_generation_region_mount_and_distance_changes(self):
        route = KiboRouteTask._mesh_route_from_plan(_entry_plan())
        route.mesh_metadata.update({
            "entry_smoke": True,
            "entry_target": (30.0, 40.0),
            "entry_max_distance_m": 30.0,
            "visits": (),
        })
        child = object()
        sample = SimpleNamespace(located=True, region="xysg", mounted=True,
                                 x=30.0, y=40.0, m_per_px=0.5)
        self.assertEqual(
            KiboRouteTask._entry_smoke_guard(route, sample, child, child, 4, 4),
            (True, ""),
        )
        for current_child, generation, region, mounted, x in (
                (object(), 4, "xysg", True, 30.0),
                (child, 5, "xysg", True, 30.0),
                (child, 4, "fls", True, 30.0),
                (child, 4, "xysg", False, 30.0),
                (child, 4, "xysg", True, 200.0)):
            changed = SimpleNamespace(located=True, region=region, mounted=mounted,
                                      x=x, y=40.0, m_per_px=0.5)
            ok, reason = KiboRouteTask._entry_smoke_guard(
                route, changed, child, current_child, 4, generation,
            )
            self.assertFalse(ok)
            self.assertTrue(reason)

    def test_entry_guard_uses_separate_arrival_radius(self):
        from src.tasks.KiboRouteTask import ENTRY_ARRIVAL_RADIUS_M

        route = KiboRouteTask._mesh_route_from_plan(_entry_plan())
        route.mesh_metadata.update({
            "entry_smoke": True,
            "entry_target": (30.0, 40.0),
            "entry_max_distance_m": 30.0,
            "visits": (),
        })
        child = object()
        near = SimpleNamespace(located=True, region="xysg", mounted=True,
                               x=37.0, y=40.0, m_per_px=0.5)
        far = SimpleNamespace(located=True, region="xysg", mounted=True,
                              x=39.0, y=40.0, m_per_px=0.5)
        self.assertEqual(
            KiboRouteTask._entry_smoke_guard(
                route, near, child, child, 4, 4,
                radius_m=ENTRY_ARRIVAL_RADIUS_M,
            ),
            (True, ""),
        )
        ok, reason = KiboRouteTask._entry_smoke_guard(
            route, far, child, child, 4, 4,
            radius_m=ENTRY_ARRIVAL_RADIUS_M,
        )
        self.assertFalse(ok)
        self.assertIn("当前=4.50米", reason)

    def test_entry_mesh_snapshot_guard_rejects_changed_digest(self):
        route = KiboRouteTask._mesh_route_from_plan(_entry_plan())
        route.mesh_metadata["mesh_folder"] = "mesh"
        with patch("src.kibo.mesh_execution_gate.check_mesh_snapshot",
                   return_value=(False, "digest changed")):
            allowed, reason = KiboRouteTask._entry_smoke_mesh_snapshot_guard(route)
        self.assertFalse(allowed)
        self.assertEqual(reason, "digest changed")

    def test_bounded_executor_does_not_enter_transfer_scan_or_height_paths(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {"我已了解键鼠模拟的封号风险": True}
        task._child = object()
        task.log_info = unittest.mock.Mock()
        task._hold_forward = unittest.mock.Mock()
        route = KiboRouteTask._mesh_route_from_plan(_entry_plan())
        route.mesh_metadata.update({
            "entry_smoke": True,
            "entry_target": (30.0, 40.0),
            "entry_max_distance_m": 30.0,
            "visits": (),
        })
        sample = SimpleNamespace(located=True, region="xysg", mounted=True,
                                 x=30.0, y=40.0, m_per_px=0.5)
        nav = SimpleNamespace()
        nav.walk = lambda route, laps, visit, progress, teleported=False: nav.on_tick(sample)
        service = SimpleNamespace(generation=7)
        state = unittest.mock.Mock(return_value=sample)
        show_route = unittest.mock.Mock()
        for name in ("_teleport_to_start", "_mount", "_finish_transfer_timing", "_level_camera"):
            setattr(task, name, unittest.mock.Mock())
        with patch.object(KiboRouteTask, "enabled", new_callable=PropertyMock,
                          return_value=True), \
                patch.object(KiboRouteTask, "executor", new_callable=PropertyMock,
                             return_value=SimpleNamespace(check_enabled=unittest.mock.Mock())), \
                patch.object(KiboRouteTask, "_entry_smoke_mesh_snapshot_guard",
                             return_value=(True, "")):
            task._execute_entry_smoke(nav, route, state, service, show_route)
        nav.walk  # keep the fake explicit for the assertions below
        show_route.assert_called_once_with(route)
        task._hold_forward.assert_called_once_with(False)
        task._teleport_to_start.assert_not_called()
        task._mount.assert_not_called()
        task._finish_transfer_timing.assert_not_called()
        task._level_camera.assert_not_called()
        self.assertIsNone(nav.climb)
        self.assertIsNone(nav.descend)
        self.assertIsNone(nav.flight)
        self.assertIsNone(nav.on_frozen)
        self.assertIsNone(nav.leave_city)
        self.assertIsNone(nav.owner_side_selector)
        self.assertFalse(nav.vmg_enabled)
        self.assertFalse(nav.taboo_enabled)

    def test_bounded_executor_releases_forward_key_when_cancelled(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {"我已了解键鼠模拟的封号风险": True}
        task._child = object()
        task.log_info = unittest.mock.Mock()
        task._hold_forward = unittest.mock.Mock()
        route = KiboRouteTask._mesh_route_from_plan(_entry_plan())
        route.mesh_metadata.update({
            "entry_smoke": True,
            "entry_target": (30.0, 40.0),
            "entry_max_distance_m": 30.0,
            "visits": (),
        })
        sample = SimpleNamespace(located=True, region="xysg", mounted=True,
                                 x=30.0, y=40.0, m_per_px=0.5)
        nav = SimpleNamespace()
        nav.walk = lambda route, laps, visit, progress, teleported=False: nav.on_tick(sample)
        with patch.object(KiboRouteTask, "enabled", new_callable=PropertyMock,
                          return_value=False), \
                patch.object(KiboRouteTask, "executor", new_callable=PropertyMock,
                             return_value=SimpleNamespace(check_enabled=unittest.mock.Mock())), \
                patch.object(KiboRouteTask, "_entry_smoke_mesh_snapshot_guard",
                             return_value=(True, "")), \
                self.assertRaisesRegex(RuntimeError, "已取消"):
            task._execute_entry_smoke(nav, route, lambda: sample,
                                      SimpleNamespace(generation=7), unittest.mock.Mock())
        task._hold_forward.assert_called_once_with(False)


if __name__ == "__main__":
    unittest.main()
