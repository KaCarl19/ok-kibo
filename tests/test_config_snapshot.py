"""配置覆盖快照的纯文件回归，不启动 ok、MCP 或游戏。"""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.mcp_cfg_final import (
    JsonValue,
    TaskLike,
    ConfigSnapshotError,
    LEGACY_OVERRIDES,
    apply_legacy_config,
    run_with_config_snapshot,
    snapshot_config,
)


class FakeConfig(dict):
    def __init__(self, path: Path, values: dict[str, JsonValue]) -> None:
        super().__init__(values)
        self.config_file = path
        self.saved = 0

    def save_file(self) -> None:
        self.saved += 1
        self.config_file.write_text(
            json.dumps(self, ensure_ascii=False, indent=2), encoding="utf-8"
        )


class FakeTask:
    def __init__(self, path: Path, values: dict[str, JsonValue]) -> None:
        self.config = FakeConfig(path, values)
        self.default_config = dict(values)


class ConfigSnapshotTests(unittest.TestCase):
    def test_success_restores_memory_and_exact_file_bytes(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "KiboRouteTask.json"
            original = '{\n  "整图地图": "原配置",\n  "自定义": [1, 2]\n}\n'.encode("utf-8")
            path.write_bytes(original)
            task = FakeTask(path, {"整图地图": "原配置", "自定义": [1, 2]})

            result = run_with_config_snapshot(
                task, {"整图地图": "临时配置"}, lambda current: current.config["整图地图"]
            )

            self.assertEqual(result, "临时配置")
            self.assertEqual(dict(task.config), {"整图地图": "原配置", "自定义": [1, 2]})
            self.assertEqual(path.read_bytes(), original)

    def test_failure_and_cancel_restore(self) -> None:
        class Cancelled(BaseException):
            pass

        with TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            task = FakeTask(path, {"value": 1})
            task.config.save_file()
            original = path.read_bytes()

            def fail(_: TaskLike) -> None:
                raise RuntimeError("failed")

            with self.assertRaises(RuntimeError):
                run_with_config_snapshot(task, {"value": 2}, fail)
            self.assertEqual(task.config["value"], 1)
            self.assertEqual(path.read_bytes(), original)

            def cancel(_: TaskLike) -> None:
                raise Cancelled()

            with self.assertRaises(Cancelled):
                run_with_config_snapshot(task, {"value": 3}, cancel)
            self.assertEqual(task.config["value"], 1)
            self.assertEqual(path.read_bytes(), original)

    def test_corrupt_file_refuses_before_overriding(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text("{broken", encoding="utf-8")
            task = FakeTask(path, {"value": 1})

            with self.assertRaises(ConfigSnapshotError):
                run_with_config_snapshot(task, {"value": 2}, lambda _: None)

            self.assertEqual(task.config["value"], 1)
            self.assertEqual(path.read_text(encoding="utf-8"), "{broken")

    def test_file_and_memory_mismatch_refuses(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text('{"value": 9}', encoding="utf-8")
            task = FakeTask(path, {"value": 1})
            with self.assertRaisesRegex(ConfigSnapshotError, "不一致"):
                snapshot_config(task)

    def test_missing_file_is_restored_as_missing(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            task = FakeTask(path, {"value": 1})

            def write_temporarily(current: FakeTask) -> None:
                current.config["value"] = 2
                current.config.save_file()

            run_with_config_snapshot(task, {}, write_temporarily)
            self.assertFalse(path.exists())
            self.assertEqual(task.config["value"], 1)

    def test_legacy_direct_call_remains_compatible(self) -> None:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            values = {"old": True, **LEGACY_OVERRIDES}
            task = FakeTask(path, values)
            task.default_config = dict(LEGACY_OVERRIDES)
            result = apply_legacy_config(
                lambda qualified_name: task if qualified_name.endswith("KiboRouteTask") else None
            )
            self.assertEqual(result, (1, 50.0))
            self.assertGreaterEqual(task.config.saved, 1)
            self.assertNotIn("old", task.config)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["整图地图"], "两图都跑")


if __name__ == "__main__":
    unittest.main()
