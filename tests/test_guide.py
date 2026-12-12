"""新手教程：检查项和「恢复开发测试配置」（只改本软件设置，不碰风险确认）。"""
import types
import unittest

from src.ui.GuideTab import RISK, checks, stable_config


class GuideTests(unittest.TestCase):
    def manager(self, w=1920, h=1080, exists=True, child=True):
        window = types.SimpleNamespace(width=w, height=h, exists=exists)
        return types.SimpleNamespace(hwnd_window=window, uses_child_session=lambda: child)

    def test_stable_config_never_ticks_risk(self):
        self.assertNotIn(RISK, stable_config())

    def test_stable_config_matches_code_defaults_for_tuned_values(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        import inspect
        init = inspect.getsource(KiboRouteTask.__init__)
        for key in ("巡航离地高度(米)", "视角放平(像素)", "地势提示(试验)"):
            self.assertIn(f'"{key}": {stable_config()[key]!r}'.replace("50.0", "50."), init.replace("50.,", "50.,"))

    def test_all_good(self):
        task = types.SimpleNamespace(config={RISK: True, **stable_config()})
        self.assertTrue(all(ok for ok, _ in checks(task, self.manager())))

    def test_flags_wrong_size_desktop_mode_and_missing_risk(self):
        task = types.SimpleNamespace(config=dict(stable_config(), **{"巡航离地高度(米)": 40.}))
        rows = checks(task, self.manager(w=2560, h=1080, child=False))
        self.assertEqual([ok for ok, _ in rows], [False, False, False, False])
        self.assertIn("巡航离地高度", rows[3][1])

    def test_windowed_size_close_to_16_9_is_ok(self):
        task = types.SimpleNamespace(config={RISK: True, **stable_config()})
        rows = checks(task, self.manager(w=1920, h=1051))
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
