"""离线核对已安装游戏的网格源文件。只生成隔离诊断产物。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from src.kibo.patrol_mesh.extract import FILES, VERSION, export

REGIONS = tuple(FILES)
DEFAULT_SOURCE = Path(
    r"AzurPromilia_Game\\AzurPromilia_Data\\StreamingAssets\\.res\\raw_streaming_package"
)
DEFAULT_CURRENT = Path(r"user_data\\terrain_local\\2868078")
DEFAULT_OUTPUT = Path(r"user_data\\terrain_local\\incoming-game-audit")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _scalar(value: Any) -> Any:
    if isinstance(value, np.ndarray) and value.shape == ():
        value = value.item()
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value


def compare_npz(reference: Path, candidate: Path) -> dict[str, Any]:
    """Compare two extracted mesh NPZ files without changing either file."""
    with np.load(reference, allow_pickle=False) as expected, np.load(candidate, allow_pickle=False) as actual:
        expected_keys = tuple(expected.files)
        actual_keys = tuple(actual.files)
        same = expected_keys == actual_keys
        fields: dict[str, bool] = {}
        shapes: dict[str, list[int]] = {}
        for key in expected_keys:
            if key not in actual:
                fields[key] = False
                continue
            left, right = expected[key], actual[key]
            fields[key] = bool(left.shape == right.shape and np.array_equal(left, right))
            shapes[key] = list(left.shape)
        same = bool(same and all(fields.values()))
        return {
            "same": same,
            "reference": str(reference),
            "candidate": str(candidate),
            "reference_sha256": sha256_file(reference),
            "candidate_sha256": sha256_file(candidate),
            "reference_keys": list(expected_keys),
            "candidate_keys": list(actual_keys),
            "field_equal": fields,
            "shapes": shapes,
            "region": _scalar(expected["region"]) if "region" in expected else None,
            "version": _scalar(expected["version"]) if "version" in expected else None,
        }


def _source_rows(source: Path, region: str) -> list[dict[str, Any]]:
    rows = []
    for name, expected_digest in FILES[region]:
        path = source / f"{name}.r"
        rows.append({
            "name": path.name,
            "size": path.stat().st_size,
            "sha256": sha256_file(path),
            "expected_sha256": expected_digest,
            "verified": sha256_file(path) == expected_digest,
        })
    return rows


def audit_game_source(
    source: Path = DEFAULT_SOURCE,
    current: Path = DEFAULT_CURRENT,
    output: Path = DEFAULT_OUTPUT,
) -> dict[str, Any]:
    """Extract both maps into an isolated directory and compare with current data."""
    source = Path(source).absolute()
    current = Path(current).absolute()
    output = Path(output).absolute()
    if output == current:
        raise ValueError("输出目录不能覆盖当前网格目录")
    output.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "schema": 1,
        "version": VERSION,
        "source": str(source),
        "current": str(current),
        "output": str(output),
        "regions": {},
    }
    for region in REGIONS:
        rows = _source_rows(source, region)
        if not all(row["verified"] for row in rows):
            raise ValueError(f"{region} 原始网格源哈希不匹配")
        export(source, output, region)
        extracted = output / f"{region}.npz"
        reference = current / f"{region}.npz"
        comparison = compare_npz(reference, extracted)
        comparison["source_files"] = rows
        result["regions"][region] = comparison
    result["all_source_verified"] = all(
        row["verified"]
        for region in result["regions"].values()
        for row in region["source_files"]
    )
    result["all_meshes_equal_current"] = all(
        region["same"] for region in result["regions"].values()
    )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读核对已安装游戏的网格源")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--current", type=Path, default=DEFAULT_CURRENT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args(argv)
    report = audit_game_source(args.source, args.current, args.output)
    destination = args.report or args.output / "game-mesh-source-audit.json"
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "version": report["version"],
        "all_source_verified": report["all_source_verified"],
        "all_meshes_equal_current": report["all_meshes_equal_current"],
        "report": str(destination.absolute()),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
