"""src/config.py 里页面和任务的顺序。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.config import config, dev_tasks


class OrderTests(unittest.TestCase):
    def test_route_task_is_what_the_task_page_opens_on(self):
        """任务页一打开选中第一个任务：要是自动跑图，不是三维路线预检。"""
        self.assertEqual(["src.tasks.KiboRouteTask", "KiboRouteTask"], config["onetime_tasks"][0])

    def test_home_is_the_first_page(self):
        self.assertEqual(["src.ui.HomeTab", "HomeTab"], config["custom_tabs"][0])

    def test_recording_a_route_has_an_entry(self):
        """「回放我的录制」一直能选，录制的入口却被去掉过（主人 2026-12-22 定：加回来）。"""
        self.assertIn(["src.tasks.RecordRouteTask", "RecordRouteTask"], config["onetime_tasks"])

    def test_preflight_is_only_for_those_who_have_the_terrain(self):
        """「三维路线预检」要的资料别人电脑上没有，摆出来点了只会报错。"""
        with TemporaryDirectory() as folder:
            self.assertEqual([], dev_tasks(folder))
            (Path(folder) / "terrain_local").mkdir()
            self.assertEqual([["src.tasks.MeshPlanTask", "MeshPlanTask"]], dev_tasks(folder))

    def test_every_entry_can_be_loaded(self):
        from importlib import import_module
        for module, name in (*config["onetime_tasks"], *config["custom_tabs"]):
            with self.subTest(name=name):
                self.assertTrue(hasattr(import_module(module), name))

    def test_no_entry_is_listed_twice(self):
        for key in ("onetime_tasks", "custom_tabs"):
            names = [tuple(item) for item in config[key]]
            self.assertEqual(len(names), len(set(names)))


if __name__ == "__main__":
    unittest.main()
