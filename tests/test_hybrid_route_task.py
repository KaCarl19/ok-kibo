from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.tasks.KiboRouteTask import (
    GRID_LANDING_GUARD,
    KiboRouteTask,
)


class HybridRouteTaskTests(TestCase):
    def test_route_task_is_registered_and_the_grid_guards_default_on(self):
        from src.config import config

        self.assertIn(["src.tasks.KiboRouteTask", "KiboRouteTask"], config["onetime_tasks"])
        task = KiboRouteTask(executor=Mock(), app=Mock())
        self.assertTrue(task.default_config["智能三维落点校验"])
        self.assertTrue(task.default_config["智能三维脱困选路"])

    def test_disabled_landing_guard_keeps_base_behavior(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {GRID_LANDING_GUARD: False}
        task._grid_landing_review = Mock()

        self.assertTrue(task._grid_landing_allows_ground(SimpleNamespace(), SimpleNamespace()))
        task._grid_landing_review.assert_not_called()

    def test_adjusted_candidate_cannot_be_used_as_current_ground(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {GRID_LANDING_GUARD: True}
        task._grid_landing_review = Mock(return_value=SimpleNamespace(status="adjusted"))

        self.assertFalse(task._grid_landing_allows_ground(SimpleNamespace(), SimpleNamespace(), 0))

    def test_grid_recovery_selector_delegates_without_input(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        terrain = SimpleNamespace(region="xysg", scale=0.25)
        task._grid_context = Mock(return_value=(terrain, ()))
        fake_selector = Mock(return_value=60.0)
        with patch("src.kibo.recovery_detour.make_owner_selector", return_value=fake_selector):
            self.assertEqual(task._owner_side_selector("xysg", (10.0, 20.0), .25,
                                                       (30.0, 90.0), 16.0), 60.0)
        fake_selector.assert_called_once_with("xysg", (10.0, 20.0), .25, (30.0, 90.0), 16.0)

    def test_owner_touch_does_not_descend_on_adjusted_candidate(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {GRID_LANDING_GUARD: True}
        task._transfer_pending = False
        task.log_info = Mock()
        task._in_combat = Mock(return_value=False)
        task._owner_near_boss = Mock(return_value=False)
        task._hold_forward = Mock()
        task.sleep = Mock()
        task._descend_probe = Mock(return_value=("下探已触地", 1.0, SimpleNamespace()))
        task._grid_landing_review = Mock(return_value=SimpleNamespace(status="adjusted"))

        sample = SimpleNamespace(located=True, region="xysg", m_per_px=1.0,
                                 x=10.0, y=20.0, mounted=True)
        nav = SimpleNamespace(flight=SimpleNamespace(), state=Mock(return_value=sample),
                              owner_route=SimpleNamespace(waypoints=(SimpleNamespace(x=10, y=20),)),
                              remaining_index=0)
        with patch("src.tasks.KiboRouteTask.probe_avoided", return_value=False), \
             patch("src.tasks.KiboRouteTask.over_water", return_value=False):
            self.assertFalse(task._owner_touch(nav))
        task._descend_probe.assert_not_called()

