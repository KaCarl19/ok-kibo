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
    def test_bundle_used_until_local_file_exists(self):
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
                self.assertEqual(len(saved), len(bundled) + 1)  # 首次记录时保留随包的点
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
