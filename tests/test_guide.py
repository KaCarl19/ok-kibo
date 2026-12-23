"""三维只读引导与历史设置隔离。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import types
import unittest

from src.tasks.AIControlTask import RISK
from src.ui.GuideTab import FILES, GuideTip, checks


class GuideTests(unittest.TestCase):
    def manager(self, w=1920, h=1080, exists=True, child=True):
        window = types.SimpleNamespace(width=w, height=h, exists=exists)
        return types.SimpleNamespace(hwnd_window=window, uses_child_session=lambda: child)

    def test_readonly_guide(self):
        self.assertFalse(hasattr(GuideTip, "apply_stable"))
        task = types.SimpleNamespace(config={"新芽山谷": True, RISK: False})
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            self.assertFalse(checks(task, self.manager(), folder)[3][0])
            for filename in (*FILES["xysg"], "apc-network.json"):
                (folder / filename).touch()
            self.assertTrue(all(ok for ok, _ in checks(task, self.manager(), folder)))
            self.assertEqual(task.config, {"新芽山谷": True, RISK: False})

    def test_wrong_size_desktop_and_no_selection(self):
        rows = checks(None, self.manager(w=2560, h=1080, child=False))
        self.assertEqual([ok for ok, _ in rows], [False, False], "预检只在开发的电脑上有，别人那里不提它")

    def test_windowed_size_close_to_16_9_is_ok(self):
        rows = checks(None, self.manager(w=1920, h=1051))
        self.assertTrue(rows[0][0])
        self.assertIn("1920×1051", rows[0][1])

    def test_no_game_window(self):
        rows = checks(None, self.manager(exists=False))
        self.assertFalse(rows[0][0])


if __name__ == "__main__":
    unittest.main()


class SimpleSettingsTests(unittest.TestCase):
    def test_only_basic_settings_show_until_advanced_switch(self):
        from unittest import mock
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask(executor=mock.MagicMock(), app=mock.MagicMock())
        keys = list(task.default_config)
        self.assertEqual(keys[0], RISK)
        hidden = set(task.config_type[KiboRouteTask.ADVANCED]["sub_configs"][True])
        shown = [k for k in keys if k not in hidden]
        self.assertLessEqual(len(shown), 13)  # 多了「录制文件」（回放玩家自己的录制，2026-12-12）
        self.assertIn(KiboRouteTask.ADVANCED, shown)
        self.assertNotIn("高度标定(调试)", shown)
