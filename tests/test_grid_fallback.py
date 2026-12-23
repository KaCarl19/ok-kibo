from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import (
    FOLLOW_CLEARANCE,
    FOLLOW_SWITCH,
    GRID_LANDING_GUARD,
    GRID_RECOVERY,
    KiboRouteTask,
)
from src.kibo import mounts
from src.kibo.patrol_mesh.apc_flight import Hold


class GridFallbackTests(TestCase):
    def make_task(self):
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {
            GRID_LANDING_GUARD: True,
            GRID_RECOVERY: True,
        }
        task._grid_contexts = {}
        task.log_info = Mock()
        return task

    def test_missing_grid_warns_once(self):
        task = self.make_task()
        with patch("src.kibo.patrol_mesh.apc_local.load", side_effect=Hold("missing")):
            self.assertIsNone(task._grid_context("xysg"))
            self.assertIsNone(task._grid_context("xysg"))

        self.assertEqual(task.log_info.call_count, 1)
        self.assertIn("三维地形数据", task.log_info.call_args.args[0])

    def with_ground(self, seen=None, follow=True):
        """贴地开着、本机有 100 版的真实地形；seen 是上次看到的游戏版本。没有三维网格。"""
        task, ground = self.make_task(), SimpleNamespace(data=SimpleNamespace(version="100"))
        task.config |= {FOLLOW_SWITCH: follow, FOLLOW_CLEARANCE: 15., "地形提前爬升": True}
        self.enterContext(patch("src.kibo.exact_ground.ground_for", side_effect=lambda _region, _clearance: ground))
        self.enterContext(patch("src.kibo.game_version.last_seen", return_value=seen))
        self.enterContext(patch("src.kibo.patrol_mesh.apc_local.load", side_effect=Hold("missing")))
        self.enterContext(patch.object(module, "FLIGHT_RATES_FILE", Path("不存在/flight_rates.json")))
        return task, ground

    def test_flying_over_the_real_ground_is_not_called_no_terrain(self):
        """只装了数据包的电脑没有三维网格，可是贴地飞用的是真实地形：不能弹一句「没有三维地形数据，按原来的方式飞」。"""
        task, _ = self.with_ground()
        self.assertIsNone(task._grid_context("xysg"))
        self.assertTrue(task._grid_is_unavailable("xysg"))
        task.log_info.assert_not_called()

    def test_follow_switched_off_still_says_there_is_no_grid(self):
        task, _ = self.with_ground(follow=False)
        self.assertIsNone(task._grid_context("xysg"))
        self.assertIn("三维地形数据", task.log_info.call_args.args[0])

    def test_data_of_another_version_says_one_thing_and_which_side_is_behind(self):
        """数据和游戏不是同一版：只弹一句，谁旧说谁，用户能做的说清楚，不写版本号。"""
        for seen, said in ((200, "游戏更新过了.*软件换上新数据"), (50, "比你的游戏新.*游戏更新好.*重开一次软件")):
            with self.subTest(seen):
                task, _ = self.with_ground(seen)
                nav = SimpleNamespace(flight=SimpleNamespace(up=7., down=6.), exact_during=lambda t: False, exact_froze=lambda a, b: 0., exact_roof_near=lambda: False)
                task._attach_exact(nav, 15.)
                self.assertEqual([None, None], [nav.exact_source("xysg"), nav.exact_source("fls")])
                self.assertIsNone(task._grid_context("xysg"))
                self.assertEqual(1, task.log_info.call_count, task.log_info.call_args_list)
                self.assertRegex(task.log_info.call_args.args[0], said)
                self.assertNotRegex(task.log_info.call_args.args[0], r"\d")

    def test_missing_grid_allows_landing_and_original_side_order(self):
        task = self.make_task()
        route = SimpleNamespace(region="xysg", waypoints=(SimpleNamespace(x=1, y=2),))
        sample = SimpleNamespace(located=True, region="xysg", x=1.0, y=2.0)
        with patch("src.kibo.patrol_mesh.apc_local.load", side_effect=Hold("missing")):
            self.assertTrue(task._grid_landing_allows_ground(route, sample))
            self.assertIsNone(task._owner_side_selector("xysg", (1.0, 2.0), 1.0, (30.0, 90.0), 16.0))

    def test_empty_voxels_warn_once_and_allow_base_landing(self):
        task = self.make_task()
        route = SimpleNamespace(region="xysg", waypoints=(SimpleNamespace(x=1, y=2),))
        sample = SimpleNamespace(located=True, region="xysg", x=1.0, y=2.0)
        with patch("src.kibo.susu.load", return_value=object()), \
                patch("src.kibo.patrol_mesh.apc_local.load",
                      return_value=SimpleNamespace(volumes=())):
            self.assertTrue(task._grid_landing_allows_ground(route, sample))
            self.assertTrue(task._grid_landing_allows_ground(route, sample))

        self.assertEqual(task.log_info.call_count, 1)

    def test_missing_grid_uses_existing_recovery_sequence(self):
        task = self.make_task()
        task.config["骑乘方式"] = mounts.NONE
        task._state = lambda: SimpleNamespace(region="xysg")
        task._grid_contexts = {"xysg": None}
        task._grid_unavailable_regions = {"xysg"}
        task._avoid = True
        task._require_front = Mock()
        task.send_key_down = Mock()
        task.send_key_up = Mock()
        task.sleep = Mock()

        task._recover()

        self.assertEqual(task.send_key_down.call_args_list[0].args, ("space",))
        self.assertEqual(task.send_key_down.call_args_list[1].args, ("d",))

    def test_broken_grid_data_still_stops_with_a_readable_error(self):
        # 数据在但读坏了不算「没有数据」，仍按原来的方式报错，不悄悄降级。
        for error in (KeyError("mesh"), TypeError("bad"), ValueError("bad json"), ImportError("x")):
            with self.subTest(error=type(error).__name__):
                task = self.make_task()
                with patch("src.kibo.patrol_mesh.apc_local.load", side_effect=error):
                    with self.assertRaisesRegex(RuntimeError, "三维保护无法加载"):
                        task._grid_context("xysg")
                task.log_info.assert_not_called()

    def test_default_entry_values_are_typed_values(self):
        task = KiboRouteTask(executor=Mock(), app=Mock())
        self.assertEqual(task.default_config["单入口站点"], "")
        self.assertIs(type(task.default_config["单入口站点"]), str)
        self.assertEqual(task.default_config["单入口最大距离(米)"], 30.0)
        self.assertIs(type(task.default_config["单入口最大距离(米)"],), float)
