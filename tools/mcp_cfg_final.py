"""配置覆盖脚本与离线恢复保护。

旧调用仍可在 ok 进程中直接执行本文件，继续写入原来的稳定配置。
离线驱动或受控调用应使用 :func:`run_with_config_snapshot`，它会在进入
前校验并保存内存配置及配置文件，成功、异常和取消都恢复原状态。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol, TypeAlias, TypeVar, cast


T = TypeVar("T")
JsonPrimitive: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonPrimitive | list["JsonValue"] | dict[str, "JsonValue"]


class ConfigLike(Protocol):
    """ok 配置对象需要提供的最小接口。"""

    config_file: str | os.PathLike[str] | None

    def __getitem__(self, key: str) -> JsonValue:
        ...

    def __setitem__(self, key: str, value: JsonValue) -> None:
        ...

    def __delitem__(self, key: str) -> None:
        ...

    def __iter__(self) -> Iterator[str]:
        ...

    def __len__(self) -> int:
        ...

    def clear(self) -> None:
        ...

    def update(self, values: Mapping[str, JsonValue]) -> None:
        ...

    def save_file(self) -> None:
        ...


class TaskLike(Protocol):
    """配置快照驱动需要的最小任务接口。"""

    config: ConfigLike
    default_config: Mapping[str, JsonValue]


class ConfigSnapshotError(ValueError):
    """配置快照无法安全建立或恢复。"""


@dataclass(frozen=True)
class ConfigSnapshot:
    """进入配置覆盖前的内存和持久化文件状态。"""

    values: dict[str, JsonValue]
    file_path: Path | None
    file_exists: bool
    file_bytes: bytes | None


def _config(task: TaskLike) -> ConfigLike:
    config = getattr(task, "config", None)
    if not isinstance(config, MutableMapping):
        raise ConfigSnapshotError("任务配置不是可修改映射")
    return cast(ConfigLike, config)


def _json_value(value: object, path: Path) -> JsonValue:
    """把 JSON 解码结果收窄为递归的 JSON 类型。"""

    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, list):
        return [_json_value(item, path) for item in value]
    if isinstance(value, dict):
        result: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ConfigSnapshotError(f"配置对象键不是字符串：{path}")
            result[key] = _json_value(item, path)
        return result
    raise ConfigSnapshotError(f"配置包含不可序列化值：{path}")


def _json_object(raw: bytes, path: Path) -> dict[str, JsonValue]:
    try:
        value: object = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ConfigSnapshotError(f"配置文件损坏：{path}") from error
    if not isinstance(value, dict):
        raise ConfigSnapshotError(f"配置文件不是对象：{path}")
    return cast(dict[str, JsonValue], _json_value(value, path))


def _file_path(config: ConfigLike) -> Path | None:
    value = getattr(config, "config_file", None)
    if value is None:
        return None
    if isinstance(value, (str, os.PathLike)) and str(value).strip():
        path = Path(cast(str | os.PathLike[str], value))
        if path.exists() and not path.is_file():
            raise ConfigSnapshotError(f"配置路径不是文件：{path}")
        return path
    raise ConfigSnapshotError("配置文件路径无效")


def snapshot_config(task: TaskLike) -> ConfigSnapshot:
    """校验当前配置并建立快照，损坏配置在进入覆盖前直接拒绝。"""

    config = _config(task)
    values = cast(dict[str, JsonValue], deepcopy(dict(config)))
    defaults_value = getattr(task, "default_config", None)
    if isinstance(defaults_value, Mapping) and defaults_value and not values:
        raise ConfigSnapshotError("拒绝为空的任务配置")
    try:
        json.dumps(values, ensure_ascii=False)
    except (TypeError, ValueError) as error:
        raise ConfigSnapshotError("内存配置不可序列化") from error

    path = _file_path(config)
    if path is None:
        return ConfigSnapshot(values, None, False, None)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return ConfigSnapshot(values, path, False, None)
    except OSError as error:
        raise ConfigSnapshotError(f"无法读取配置文件：{path}") from error
    if _json_object(raw, path) != values:
        raise ConfigSnapshotError("配置文件与内存配置不一致")
    return ConfigSnapshot(values, path, True, raw)


def _replace_memory(config: ConfigLike, values: Mapping[str, JsonValue]) -> None:
    """恢复内存映射，绕过 Config.__setitem__ 的逐项持久化。"""

    if isinstance(config, dict):
        mapping = cast(dict[str, JsonValue], config)
        dict.clear(mapping)
        dict.update(mapping, deepcopy(dict(values)))
    else:
        config.clear()
        config.update(deepcopy(dict(values)))


def _write_bytes(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.",
                               suffix=".restore", delete=False) as stream:
            temporary = stream.name
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def restore_config(task: TaskLike, snapshot: ConfigSnapshot) -> None:
    """恢复内存和文件配置，发现当前文件损坏时拒绝覆盖它。"""

    if not isinstance(snapshot, ConfigSnapshot):
        raise ConfigSnapshotError("配置快照类型无效")
    config = _config(task)
    defaults_value = getattr(task, "default_config", None)
    if isinstance(defaults_value, Mapping) and defaults_value and not snapshot.values:
        raise ConfigSnapshotError("拒绝恢复为空的任务配置")
    path = _file_path(config)
    if path != snapshot.file_path:
        raise ConfigSnapshotError("配置文件路径在任务期间发生变化")

    if path is not None:
        try:
            current = path.read_bytes()
        except FileNotFoundError:
            current = None
        except OSError as error:
            raise ConfigSnapshotError(f"无法读取当前配置文件：{path}") from error
        if current is not None:
            _json_object(current, path)
        if snapshot.file_exists:
            if snapshot.file_bytes is None:
                raise ConfigSnapshotError("配置快照缺少文件内容")
            _write_bytes(path, snapshot.file_bytes)
        elif current is not None:
            try:
                path.unlink()
            except OSError as error:
                raise ConfigSnapshotError(f"无法移除临时配置文件：{path}") from error
    _replace_memory(config, snapshot.values)


@contextmanager
def config_snapshot(task: TaskLike, overrides: Mapping[str, JsonValue] | None = None) -> Iterator[ConfigSnapshot]:
    """临时覆盖任务配置，并在任何退出路径恢复原配置。"""

    snapshot = snapshot_config(task)
    config = _config(task)
    if overrides is not None and not isinstance(overrides, Mapping):
        raise ConfigSnapshotError("配置覆盖必须是映射")
    try:
        if overrides:
            for key, value in overrides.items():
                if not isinstance(key, str) or not key:
                    raise ConfigSnapshotError("配置键无效")
                try:
                    json.dumps(value, ensure_ascii=False)
                except (TypeError, ValueError) as error:
                    raise ConfigSnapshotError(f"配置值不可序列化：{key}") from error
                config[key] = cast(JsonValue, deepcopy(value))
        yield snapshot
    finally:
        restore_config(task, snapshot)


def run_with_config_snapshot(task: TaskLike, overrides: Mapping[str, JsonValue],
                             runner: Callable[[TaskLike], T]) -> T:
    """以临时配置运行 ``runner``，成功、失败和取消都恢复配置。"""

    if not callable(runner):
        raise ConfigSnapshotError("配置任务回调无效")
    with config_snapshot(task, overrides):
        return runner(task)


LEGACY_OVERRIDES: dict[str, JsonValue] = {
    "从第几段开始": 1,
    "整图地图": "两图都跑",
    "巡航离地高度(米)": 50.0,
    "长按空格时长(秒)": 1.5,
    "中途传送最少省时(秒)": 20,
    "触地校准间隔(秒)": 0,
    "视角放平(像素)": 1040,
    "地势提示(试验)": True,
    "高度标定(调试)": False,
    "前进爬升对照(调试)": False,
    "逐只坐骑标定(调试)": False,
    "使用坐骑格": "上",
    "轮盘选择方式": "仅点击",
    "跑图录像(供分析)": True,
    "自动关闭每日月卡画面": True,
}


def apply_legacy_config(get_task: Callable[[str], TaskLike | None]) -> tuple[int, float]:
    """保留旧 mcp_cfg_final.py 的直接配置写入调用。"""

    task = get_task("src.tasks.KiboRouteTask.KiboRouteTask")
    if task is None:
        raise ConfigSnapshotError("找不到旧跑图任务")
    config = _config(task)
    defaults_value = getattr(task, "default_config", {})
    if not isinstance(defaults_value, Mapping):
        raise ConfigSnapshotError("旧跑图任务默认配置无效")
    defaults = cast(Mapping[str, JsonValue], defaults_value)
    if not defaults:
        raise ConfigSnapshotError("旧路线任务没有可用的默认配置")
    # A previous interrupted controlled call could leave the persisted task
    # file empty. Rehydrate from the task's validated defaults before applying
    # the legacy baseline, so this maintenance script never writes an empty
    # player configuration back to disk.
    if not config:
        config.update(deepcopy(dict(defaults)))
    for key in list(config):
        if key not in defaults:
            del config[key]
    for key, value in LEGACY_OVERRIDES.items():
        config[key] = value
    save_file = getattr(config, "save_file", None)
    if not callable(save_file):
        raise ConfigSnapshotError("旧配置对象缺少 save_file")
    cast(Callable[[], None], save_file)()
    if not config:
        raise ConfigSnapshotError("旧路线配置写入后为空")
    path = _file_path(config)
    if path is not None and path.exists() and not _json_object(path.read_bytes(), path):
        raise ConfigSnapshotError("旧路线配置写入后为空")
    start = config["从第几段开始"]
    altitude = config["巡航离地高度(米)"]
    if not isinstance(start, int) or isinstance(start, bool):
        raise ConfigSnapshotError("旧配置的起始段无效")
    if not isinstance(altitude, (int, float)) or isinstance(altitude, bool):
        raise ConfigSnapshotError("旧配置的巡航高度无效")
    return start, float(altitude)


# 旧调用通过 ok 进程 exec 本文件时会注入 get_task。普通导入和离线测试
# 不触发任何任务或配置写入。
if "get_task" in globals():
    apply_legacy_config(get_task)
