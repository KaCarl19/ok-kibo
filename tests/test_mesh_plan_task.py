from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.tasks import MeshPlanTask as mesh
from src.kibo.habitat_patrol import Trial
from src.kibo.mesh_sketch import Drafts
from src.kibo.patrol_mesh.apc_entry import Capture


class MeshPlanTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name) / mesh.VERSION
        self.folder.mkdir()
        self.options = {"新芽山谷": True}
        self.report = Mock()

    def check(self, cancelled=False):
        return mesh.check_plan(self.options, lambda: cancelled, self.report, self.folder)

    def test_only_mesh_route_registered(self):
        from src.config import config
        tasks = [name for module, name in config["onetime_tasks"] if module.startswith("src.tasks.")]
        self.assertCountEqual(set(tasks) - {"MeshPlanTask"}, ["KiboRouteTask", "AIControlTask", "RecordRouteTask"])       # 预检有没有看这台电脑，见 test_config_tabs
        task = mesh.MeshPlanTask(executor=Mock(), app=Mock())
        self.assertFalse(task.default_config[mesh.ON_SITE])
        self.assertFalse(task.default_config[mesh.SKETCH])
        self.assertFalse(task.default_config[mesh.HUD])
        self.assertFalse(task.default_config[mesh.NEARBY])
        self.assertFalse(task.default_config[mesh.EGGS])
        self.assertIn("捡蛋点", task.config_description[mesh.EGGS])

    def test_egg_guide_keeps_legacy_preflight_and_declines_unknown_modes(self):
        task = mesh.MeshPlanTask(executor=Mock(), app=Mock())
        self.assertTrue(task.egg_practice_hint)
        task.config = self.options
        self.assertFalse(task.egg_practice_hint)
        task.config[mesh.EGGS] = False
        self.assertFalse(task.egg_practice_hint)
        for value in (True, 1, 0, "true", None):
            with self.subTest(value=value), patch.object(mesh, "bind_location") as bind:
                task.config.update({mesh.EGGS: value, mesh.ON_SITE: True})
                self.assertIn("捡蛋点", task.egg_practice_hint)
                with self.assertRaises(mesh.Hold):
                    self.check()
                bind.assert_not_called()

    def test_egg_mode_change_during_preflight_cannot_switch_to_device_path(self):
        self.options[mesh.EGGS] = True

        def changed():
            self.options.update({mesh.EGGS: False, mesh.ON_SITE: True})
            return False

        with patch.object(mesh, "bind_location") as bind, patch.object(mesh, "Survey") as survey, \
                self.assertRaisesRegex(mesh.Hold, "模式已变化"):
            mesh.check_plan(self.options, changed, self.report, self.folder)
        bind.assert_not_called()
        survey.assert_not_called()

    def test_egg_mode_is_offline_and_exclusive_and_respects_both_regions(self):
        self.options.update({mesh.EGGS: True, "弗利斯城邦": True})
        with patch("src.kibo.egg_collection.rehearse") as practice, patch.object(mesh.susu, "load") as data, \
                patch.object(mesh, "bind_location") as bind, patch.object(mesh, "Survey") as survey:
            practice.return_value.summary.return_value = "未实际拾取"
            for key in (mesh.SKETCH, mesh.HUD, mesh.NEARBY, mesh.ON_SITE):
                with patch.dict(self.options, {key: True}), self.assertRaisesRegex(mesh.Hold, "单独运行"):
                    self.check()
            practice.assert_not_called()
            self.assertEqual(self.check(), "未实际拾取")
            self.assertEqual(practice.call_args.args[1:3], (data.return_value, ("xysg","fls")))
            stopped = practice.call_args.args[3]
            self.assertFalse(stopped())
            self.options["新芽山谷"] = False
            self.assertTrue(stopped())
            practice.side_effect = lambda *a: self.options.update({mesh.EGGS: False})
            with self.assertRaisesRegex(mesh.Hold, "已停止"):
                self.check()
            survey.assert_not_called()
            bind.assert_not_called()

    def test_nearby_needs_stationary_and_returns_diagnosis(self):
        self.options[mesh.NEARBY] = True
        with self.assertRaisesRegex(mesh.Hold, "静止定位"):
            self.check()
        self.options[mesh.ON_SITE] = True
        result = dict(region="xysg", continuous_frames=12, vertical_clear=True)
        with patch.object(mesh, "Survey"), patch.object(mesh.susu, "load"), patch.object(mesh, "cached"), \
                patch.object(mesh, "bind_location", return_value=(Mock(), "xysg", lambda: False, 3)), \
                patch.object(mesh, "load") as load, patch.object(mesh.nearby_patrol, "prepare"), \
                patch.object(mesh, "collect", return_value=(result, Mock())) as collect, \
                patch.object(mesh, "check_nearby", return_value="起点受阻"):
            load.return_value.mesh.map_params = mesh.PROJECTIONS["xysg"]
            self.assertIn("起点受阻", self.check())
            self.assertTrue(collect.call_args.kwargs["with_fix"])

    def test_nearby_drops_stale_or_changed_fix_after_simulation(self):
        anchor = Capture(3, 10.1, 10., "xysg", (20., 30.), 1., True, False)
        terrain = SimpleNamespace(region="xysg")
        for change in (dict(valid=False), dict(xy=(22., 30.)), dict(generation=4), dict(frame=9.),
                       dict(region="fls"), dict(scale=2.), dict(mounted=True), dict(received=10.3)):
            with patch.object(mesh, "snapshot", side_effect=[anchor, replace(anchor, **change)]), \
                    patch.object(mesh.nearby_patrol, "diagnose"), self.assertRaises(mesh.Hold):
                mesh.check_nearby(None, terrain, None, None, anchor, lambda: False, clock=lambda: 10.2)

    def test_hud_cannot_run_without_stationary_check(self):
        self.options[mesh.HUD] = True
        with patch.object(mesh, "bind_location") as bind, self.assertRaisesRegex(mesh.Hold, "静止定位"):
            self.check()
        bind.assert_not_called()

    def test_hud_uses_verified_stationary_anchor(self):
        from ok import og
        self.options.update({mesh.HUD: True, mesh.ON_SITE: True})
        service, anchor, task = Mock(), Mock(), Mock()
        result = dict(region="xysg", continuous_frames=12, vertical_clear=True)
        window = (11, 1280, 720)
        with patch.object(mesh, "Survey"), patch.object(mesh.susu, "load"), \
                patch.object(mesh, "bind_location", return_value=(service, "xysg", lambda: False, 3)), \
                patch.object(mesh, "load") as load, patch.object(og, "device_manager") as manager, \
                patch.object(mesh, "collect", return_value=(result, anchor)) as collect, \
                patch.object(mesh, "checked_window", return_value=window), \
                patch.object(mesh, "sample_hud", return_value="步行提示") as sample:
            load.return_value.mesh.map_params = mesh.PROJECTIONS["xysg"]
            summary = mesh.check_plan(self.options, lambda: False, self.report, self.folder, task=task)
            self.assertTrue(collect.call_args.kwargs["with_fix"])
            self.assertTrue(collect.call_args.kwargs["wait_mount"])
            with patch.object(mesh, "checked_window", return_value=(12, 1280, 720)), self.assertRaises(mesh.Hold):
                collect.call_args.kwargs["tick"]()
            self.assertEqual(sample.call_args.args[:5], (service, anchor, manager.child_session_client(), 3, window))
            self.assertIn("步行提示", summary)
            self.assertIn("尚未确认触地", summary)

    def test_cancel_missing_grid_and_no_selection(self):
        with patch.object(mesh, "Survey") as survey:
            with self.assertRaisesRegex(mesh.Hold, "已停止"):
                self.check(True)
            self.folder = self.folder / "missing"
            with self.assertRaisesRegex(mesh.Hold, "网格"):
                self.check()
            self.options.clear()
            with self.assertRaisesRegex(mesh.Hold, "选择"):
                self.check()
            survey.assert_not_called()

    def test_offline_summary_separates_near_and_short(self):
        route = SimpleNamespace(region="xysg")
        with patch.object(mesh, "Survey") as survey, patch.object(mesh.susu, "load"), \
                patch.object(mesh, "bind_location") as bind:
            survey.return_value.check.return_value = (
                Trial("主线", 9, 2, 1, 9, "中断"), Trial("短线", 1, 1, 9, 9, "", route, (1, 2)),
                Trial("近距", 1, 1, 9, 9, "", route, (1,), True))
            self.assertIn("0/1 条，短线 1 条覆盖 2 处，另有近距候选 1 处", self.check())
            bind.assert_not_called()

    def test_reject_changed_sketch(self):
        self.options[mesh.SKETCH] = True
        with patch.object(mesh, "drafts", Drafts()), patch.object(mesh, "preflight") as verify:
            with self.assertRaisesRegex(mesh.Hold, "画线"):
                self.check()
            mesh.drafts.commit("xysg", [(1, 1), (2, 2)])
            verify.side_effect = lambda *args: mesh.drafts.undo("xysg")
            with self.assertRaisesRegex(mesh.Hold, "草稿"):
                self.check()

    def test_location_change_invalidates_even_after_collect(self):
        self.options[mesh.ON_SITE] = True
        service = SimpleNamespace(generation=8, region="xysg", _child_session=True)
        with patch.object(mesh, "Survey"), patch.object(mesh.susu, "load"), \
                patch.object(mesh.MapService, "running", return_value=service), \
                patch.object(mesh, "uses_child_session", return_value=True), \
                patch("ok.child_session.win_api.current_session_id", return_value=1), \
                patch("ok.child_session.win_api.child_session_id", return_value=3) as session, \
                patch.object(mesh, "load") as load, patch.object(mesh, "collect") as collect:
            load.return_value.mesh.map_params = mesh.PROJECTIONS["xysg"]
            collect.return_value = dict(region="xysg", continuous_frames=12, vertical_clear=True)
            self.assertIn("尚未确认触地", self.check())
            for field, value in (("region", "fls"), ("generation", 9), ("_child_session", False)):
                with self.subTest(field=field):
                    before = getattr(service, field)
                    collect.side_effect = lambda *args: setattr(service, field, value)
                    with self.assertRaisesRegex(mesh.Hold, "现场已变化"):
                        self.check()
                    setattr(service, field, before)
            collect.side_effect = lambda *args: setattr(session, "return_value", 4)
            with self.assertRaisesRegex(mesh.Hold, "现场已变化"):
                self.check()
            for invalid in (1, None):
                session.return_value = invalid
                with self.assertRaisesRegex(mesh.Hold, "未确认"):
                    self.check()
