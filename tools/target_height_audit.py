"""Build a read-only, same-version target-height evidence report."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.kibo import susu
from src.kibo.mesh_route_planner import _mesh_digest
from src.kibo.patrol_mesh import apc_local


DEFAULT_REFERENCE = Path(r"reference\map")
DEFAULT_MESH = Path(__file__).resolve().parents[1] / "user_data/terrain_local" / apc_local.VERSION
DEFAULT_OUTPUT = DEFAULT_MESH.parent / "incoming-scene-audit" / "target-height-evidence.json"
PLANES = {"100000": "xysg", "101000": "fls"}
TARGET_ID = re.compile(r"^kiboHabitat\.(\d+)~")
MAX_DISTANCE_M = 1.0


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _object_rows(path: Path) -> dict[int, list[tuple[str, list[Any]]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    groups = data.get("objects")
    if not isinstance(groups, dict):
        raise ValueError("objects.json 缺少 objects 表")
    result: dict[int, list[tuple[str, list[Any]]]] = {}
    for category, rows in groups.items():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, list) or len(row) < 4:
                continue
            try:
                object_id = int(row[3])
            except (TypeError, ValueError):
                continue
            result.setdefault(object_id, []).append((str(category), row))
    return result


def _target_id(sid: str) -> int:
    match = TARGET_ID.match(sid)
    if match is None:
        raise ValueError(f"无法解析目标 ID: {sid}")
    return int(match.group(1))


def audit_region(reference: Path, mesh_root: Path, region: str, catalog: Any) -> dict[str, Any]:
    plane = next(key for key, value in PLANES.items() if value == region)
    object_path = reference / plane / "objects.json"
    rows = _object_rows(object_path)
    mesh = apc_local.load(mesh_root, region, catalog).mesh
    entries: list[dict[str, Any]] = []
    points = [point for point in catalog.points
              if point.category == "kiboHabitat" and point.region == region]
    for point in points:
        object_id = _target_id(point.sid)
        candidates = rows.get(object_id, [])
        x, z = mesh.world(point.x, point.y)
        ranked: list[tuple[float, str, list[Any]]] = []
        for category, row in candidates:
            try:
                ox, oz, oy = (float(row[index]) for index in (0, 1, 2))
            except (IndexError, TypeError, ValueError):
                continue
            if all(math.isfinite(value) for value in (ox, oz, oy)):
                ranked.append((math.hypot(ox - x, oz - z), category, row))
        ranked.sort(key=lambda item: (item[0], item[1]))
        unique = len(ranked) == 1
        if not ranked:
            entries.append({"sid": point.sid, "object_id": object_id, "unique": False,
                            "reason": "object_not_found"})
            continue
        distance, category, row = ranked[0]
        entry = {
            "sid": point.sid,
            "object_id": object_id,
            "source_category": category,
            "x": round(float(row[0]), 6),
            "z": round(float(row[1]), 6),
            "y": round(float(row[2]), 6),
            "distance_m": round(distance, 6),
            "unique": bool(unique and distance <= MAX_DISTANCE_M),
        }
        if not unique:
            entry["reason"] = "object_id_not_unique"
        elif distance > MAX_DISTANCE_M:
            entry["reason"] = "coordinate_mismatch"
        entries.append(entry)
    return {
        "region": region,
        "plane": plane,
        "mesh_digest": _mesh_digest(mesh_root, region),
        "source_files": {"objects.json": sha256_file(object_path)},
        "target_count": len(points),
        "verified_count": sum(entry.get("unique") is True for entry in entries),
        "entries": entries,
    }


def audit(reference: Path = DEFAULT_REFERENCE, mesh_root: Path = DEFAULT_MESH) -> dict[str, Any]:
    reference = Path(reference).resolve()
    mesh_root = Path(mesh_root).resolve()
    catalog = susu.load()
    regions = {region: audit_region(reference, mesh_root, region, catalog)
               for region in PLANES.values()}
    return {
        "schema": 1,
        "version": apc_local.VERSION,
        "reference_root": str(reference),
        "mesh_root": str(mesh_root),
        "regions": regions,
        "all_targets_verified": all(item["target_count"] == item["verified_count"]
                                     for item in regions.values()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    parser.add_argument("--mesh", type=Path, default=DEFAULT_MESH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    report = audit(args.reference, args.mesh)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "version": report["version"],
        "all_targets_verified": report["all_targets_verified"],
        "output": str(output.resolve()),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
