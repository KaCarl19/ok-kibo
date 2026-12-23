from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.mcp_cfg_final import (
    ConfigSnapshotError,
    LEGACY_OVERRIDES,
    apply_legacy_config,
    run_with_config_snapshot,
    snapshot_config,
)


class FakeConfig(dict):
    def __init__(self, path: Path, values: dict):
        super().__init__(values)
        self.config_file = path

    def save_file(self):
        self.config_file.write_text(json.dumps(self, ensure_ascii=False, indent=2), encoding="utf-8")


class FakeTask:
    def __init__(self, path: Path, values: dict, defaults: dict | None = None):
        self.config = FakeConfig(path, values)
        self.default_config = dict(values if defaults is None else defaults)


class ConfigRestoreTests(unittest.TestCase):
    def test_empty_player_config_is_rehydrated_before_legacy_write(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "KiboRouteTask.json"
            path.write_text("{}", encoding="utf-8")
            defaults = {"基础": True, **LEGACY_OVERRIDES}
            task = FakeTask(path, {}, defaults)

            result = apply_legacy_config(lambda name: task if name.endswith("KiboRouteTask") else None)

            self.assertEqual(result, (1, 50.0))
            self.assertTrue(task.config)
            self.assertTrue(json.loads(path.read_text(encoding="utf-8")))

    def test_controlled_runner_clearing_config_restores_exact_state(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "KiboRouteTask.json"
            original_values = {"路线来源": "整图全覆盖", "从第几段开始": 2}
            task = FakeTask(path, original_values)
            task.config.save_file()
            original_bytes = path.read_bytes()

            def clear_then_finish(current):
                current.config.clear()
                current.config.save_file()
                return "ok"

            self.assertEqual(run_with_config_snapshot(task, {"从第几段开始": 1}, clear_then_finish), "ok")
            self.assertEqual(dict(task.config), original_values)
            self.assertEqual(path.read_bytes(), original_bytes)

    def test_empty_config_snapshot_fails_closed_when_defaults_exist(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "KiboRouteTask.json"
            path.write_text("{}", encoding="utf-8")
            task = FakeTask(path, {}, {"安全确认": False})

            with self.assertRaises(ConfigSnapshotError):
                snapshot_config(task)


if __name__ == "__main__":
    unittest.main()
