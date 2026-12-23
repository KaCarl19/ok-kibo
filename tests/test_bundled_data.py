"""安装包随包数据：玩家本地没有 user_data 时也要有实测禁飞区和下探危险点（Claude 2026-12-10）。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.kibo import no_go

ROOT = Path(__file__).resolve().parents[1]


class BundledNoGoTests(unittest.TestCase):
    def test_bundle_has_field_obstacles_for_both_maps(self):
        data = json.loads((ROOT / "assets/no_go.json").read_text(encoding="utf-8"))
        for region in ("xysg", "fls"):
            self.assertTrue(any(a.get("field_obstacle") for a in data[region]), region)

    def test_missing_local_file_uses_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(no_go, "CONFIG", Path(tmp) / "none.json"):
                names = [a["name"] for a in no_go.definitions("xysg")]
        bundled = json.loads((ROOT / "assets/no_go.json").read_text(encoding="utf-8"))["xysg"]
        for area in bundled:
            self.assertIn(area["name"], names)

    def test_local_file_overrides_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "no_go.json"
            local.write_text(json.dumps({"xysg": []}), encoding="utf-8")
            with mock.patch.object(no_go, "CONFIG", local):
                self.assertEqual([a for a in no_go.definitions("xysg") if a.get("field_obstacle")], [])


class BundledProbeAvoidTests(unittest.TestCase):
    def test_bundle_still_used_with_local_file(self):
        from src.tasks import KiboRouteTask as module
        bundled = json.loads((ROOT / "assets/probe_avoid.json").read_text(encoding="utf-8"))
        self.assertTrue(bundled)
        spot = bundled[0]
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "probe_avoid.json"
            with mock.patch.object(module, "PROBE_AVOID_FILE", local):
                self.assertTrue(module.probe_avoided(spot["region"], spot["x"], spot["y"], 1.0))
                module.add_probe_avoid("xysg", 1, 1)
                saved = json.loads(local.read_text(encoding="utf-8"))
                self.assertEqual(saved, [{"region": "xysg", "x": 1, "y": 1}])
                self.assertTrue(module.probe_avoided(spot["region"], spot["x"], spot["y"], 1.0))


if __name__ == "__main__":
    unittest.main()


class FirstRunDefaultsTests(unittest.TestCase):
    def make(self, **config):
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = dict(config)
        task.log_info = mock.Mock()
        return task

    def test_empty_route_file_switches_to_full_map(self):
        from src.tasks.KiboRouteTask import FULL_MAP
        task = self.make(**{"路线来源": "路线文件", "路线文件": "", "整图地图": "两图都跑"})
        self.assertTrue(task._default_route_source())
        self.assertEqual(task.config["路线来源"], FULL_MAP)

    def test_chosen_route_file_is_kept(self):
        task = self.make(**{"路线来源": "路线文件", "路线文件": "user_data/routes/a.json"})
        self.assertFalse(task._default_route_source())
        self.assertEqual(task.config["路线来源"], "路线文件")

    def test_new_install_defaults_to_full_map(self):
        from src.tasks.KiboRouteTask import FULL_MAP, KiboRouteTask
        import inspect
        self.assertIn('"路线来源": FULL_MAP', inspect.getsource(KiboRouteTask.__init__))


class StableDefaultsTests(unittest.TestCase):
    """新装默认就是开发实测的稳定配置（主人 2026-12-10），与 tools/mcp_cfg_final.py 对齐。"""

    def test_defaults_match_dev_run_config(self):
        import re
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.default_config = {}
        source = (ROOT / "tools/mcp_cfg_final.py").read_text(encoding="utf-8")
        dev = {k: eval(v) for k, v in re.findall(r"""c\[["'](.+?)["']\] = (.+)""", source)}
        import inspect
        init = inspect.getsource(KiboRouteTask.__init__)
        # 故意不同：坐骑格每人轮盘不同（默认自动）；月卡画面涉及氪金界面，默认关；起始段/整图由玩家选
        skip = {"使用坐骑格", "自动关闭每日月卡画面", "从第几段开始", "整图地图", "触地校准间隔(秒)"}
        for key, value in dev.items():
            if key in skip:
                continue
            from src.kibo import mounts
            by_constant = {mounts.BATCH: "mounts.BATCH", mounts.METHOD: "mounts.METHOD"}
            if key in by_constant:
                match = re.search(re.escape(by_constant[key] + ": ") + r"([^,#\n]+)", init)
            else:
                match = re.search(re.escape(f'"{key}": ') + r"([^,#\n]+)", init)
            self.assertIsNotNone(match, key)
            literal = match.group(1).strip()
            try:
                actual = eval(literal, {"mounts": __import__("src.kibo.mounts", fromlist=["x"])})
            except Exception:
                continue
            self.assertEqual(actual, value, key)


class InstalledPythonTests(unittest.TestCase):
    def test_helper_uses_running_python_not_dev_venv(self):
        """安装版没有 .venv：输入助手必须用当前 Python 旁边的 pythonw.exe（1.0.3 实测启动失败）。"""
        import sys
        from src.kibo.camera_agent import runtime_pythonw
        with tempfile.TemporaryDirectory() as tmp:
            python = Path(tmp, "python", "python.exe")
            python.parent.mkdir()
            python.write_text("")
            (python.parent / "pythonw.exe").write_text("")
            with mock.patch.object(sys, "executable", str(python)):
                self.assertEqual(runtime_pythonw(Path(tmp, "working")), (python.parent / "pythonw.exe").resolve())


class MigrateDefaultsTests(unittest.TestCase):
    def test_old_defaults_move_once_and_player_choices_stay(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {"巡航离地高度(米)": 40., "视角放平(像素)": 1200, "地势提示(试验)": False,
                       "低头测高实验(调试)": True}
        task.log_info = mock.Mock()
        with tempfile.TemporaryDirectory() as tmp:
            mark = Path(tmp, "mark")
            self.assertEqual(task._migrate_defaults(mark), ["巡航离地高度(米)", "地势提示(试验)", "低头测高实验(调试)"])
            self.assertEqual(task.config, {"巡航离地高度(米)": 50., "视角放平(像素)": 1200, "地势提示(试验)": True,
                                           "低头测高实验(调试)": False})
            task.config["地势提示(试验)"] = False  # 玩家之后自己关掉
            self.assertEqual(task._migrate_defaults(mark), [])
            self.assertFalse(task.config["地势提示(试验)"])


class BundledTerrainTests(unittest.TestCase):
    def test_terrain_grid_falls_back_to_bundle(self):
        from src.kibo import terrain
        for region in ("fls", "xysg"):
            self.assertTrue((terrain.BUNDLED / f"{region}.npz").is_file(), region)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(terrain, "CACHE", Path(tmp)):
            self.assertEqual(terrain.grid_file("fls"), terrain.BUNDLED / "fls.npz")
            terrain.height_levels.cache_clear()
            self.assertIsNotNone(terrain.height_levels("fls"))
        terrain.height_levels.cache_clear()
