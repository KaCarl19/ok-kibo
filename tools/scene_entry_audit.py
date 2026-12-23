"""Read-only scene and transfer-entry evidence audit.

The audit cross-checks the local mesh with an already available map reference.
It never changes production catalogs, mesh files, route plans, or execution
flags.  The reference project is evidence only and is not imported as code.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.kibo import susu
from src.kibo.mesh_route_planner import _mesh_digest
from src.kibo.patrol_mesh import apc_local, apc_network
from src.kibo.patrol_mesh.apc_local import VERSION
from src.kibo.patrol_mesh.terrain import Surface


DEFAULT_REFERENCE = Path(r"reference\map")
DEFAULT_CATALOG = Path(__file__).resolve().parents[1] / "apmap/maps/susu/map.json"
DEFAULT_MESH = Path(__file__).resolve().parents[1] / "user_data/terrain_local" / VERSION
DEFAULT_OUTPUT = DEFAULT_MESH.parent / "incoming-scene-audit" / "scene-entry-audit.json"
PLANES = {"100000": "xysg", "101000": "fls"}
MAX_ENTRY_ERROR_M = 1.0


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def world_from_pixel(map_params: Iterable[float], pixel: Iterable[float]) -> tuple[float, float]:
    cx, cz, side = (float(value) for value in map_params)
    px, py = (float(value) for value in pixel)
    if not math.isfinite(side) or side <= 0:
        raise ValueError("invalid map projection")
    return cx + (px - 4096.0) * side / 8192.0, cz + (4096.0 - py) * side / 8192.0


def scene_checks(map_data: Mapping[str, Any], walk_data: Mapping[str, Any],
                 mesh_triangles: int, version: str = VERSION,
                 objects_data: Mapping[str, Any] | None = None) -> dict[str, Any]:
    nav_mesh = walk_data.get("nav_mesh")
    nav_mesh = nav_mesh if isinstance(nav_mesh, Mapping) else {}
    walk_version = str(walk_data.get("data", ""))
    object_version = str((objects_data or {}).get("data", ""))
    scene = map_data.get("scene")
    scene_match = scene == walk_data.get("scene") == nav_mesh.get("scene")
    version_match = version in walk_version and version in object_version
    triangle_count = nav_mesh.get("triangles")
    triangles_match = type(triangle_count) is int and triangle_count == mesh_triangles
    return {
        "plane": map_data.get("plane"),
        "scene": scene,
        "walk_scene": walk_data.get("scene"),
        "nav_mesh_scene": nav_mesh.get("scene"),
        "scene_match": scene_match,
        "version_match": version_match,
        "map_data": str(map_data.get("data", "")),
        "walk_data": walk_version,
        "objects_data": object_version,
        "mesh_triangles": mesh_triangles,
        "reference_triangles": triangle_count,
        "triangles_match": triangles_match,
        "verified": bool(scene_match and version_match and triangles_match),
    }


def _reference_rows(objects: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    groups = objects.get("objects")
    if not isinstance(groups, Mapping):
        return rows
    for category, values in groups.items():
        if not isinstance(values, list):
            continue
        for row in values:
            if not isinstance(row, list) or len(row) < 7:
                continue
            try:
                x, z, y = (float(row[index]) for index in (0, 1, 2))
                object_id, reference = int(row[3]), int(row[6])
            except (TypeError, ValueError):
                continue
            if all(math.isfinite(value) for value in (x, z, y)):
                rows.append({"category": str(category), "x": x, "z": z, "y": y,
                             "object_id": object_id, "reference": reference})
    return rows


def nearest_reference(objects: Mapping[str, Any], world: tuple[float, float],
                      *, limit: float = MAX_ENTRY_ERROR_M) -> dict[str, Any] | None:
    rows = _reference_rows(objects)
    ranked = sorted(((math.hypot(row["x"] - world[0], row["z"] - world[1]), row)
                     for row in rows), key=lambda item: item[0])
    if not ranked or ranked[0][0] > limit:
        return None
    distance, row = ranked[0]
    result = dict(row)
    result["distance_m"] = round(distance, 6)
    result["unique"] = len(ranked) == 1 or ranked[1][0] - distance > 0.01
    return result


def entry_candidates(mesh_root: Path, region: str, catalog: Any) -> list[dict[str, Any]]:
    """Recompute the existing entry gate without changing its inputs."""

    terrain = apc_local.load(mesh_root, region, catalog)
    cells = apc_network.nodes(terrain, terrain.volumes, catalog)
    caution = apc_network.caution_cells(terrain, catalog)
    graph = apc_network.edges(cells, caution)
    groups = apc_network.components(graph)
    sizes: dict[Any, int] = {}
    for component in groups.values():
        sizes[component] = sizes.get(component, 0) + 1
    entries = apc_network.entrances(terrain, catalog, cells, groups, caution)
    result = []
    for component, options in entries.items():
        for node, (gap, station, height) in options.items():
            result.append({
                "component": str(component),
                "component_cells": sizes[component],
                "node": [int(node[0]), int(node[1])],
                "station": station,
                "gap_m": round(float(gap), 6),
                "entry_y": round(float(height), 6),
            })
    return sorted(result, key=lambda item: (item["station"], item["gap_m"], item["node"]))


def bounded_entry_smoke_ready(scene_verified: bool,
                              entry_mapping_verified: bool,
                              candidates: list[dict[str, Any]],
                              entries: list[dict[str, Any]]) -> bool:
    """Return whether a read-only preflight supports a bounded entry smoke test.

    This is deliberately narrower than route execution.  Every selected
    entrance must have a surface anchor, while unrelated transfer points may
    remain unresolved.  The result is evidence for a separately authorized
    native smoke test and never changes an execution flag.
    """
    if not (scene_verified and entry_mapping_verified and candidates):
        return False
    by_sid = {entry["sid"]: entry for entry in entries}
    return all(by_sid.get(candidate["station"], {}).get("surface_anchor_verified", False)
               for candidate in candidates)


def audit_region(reference: Path, mesh_root: Path, region: str,
                 catalog_rows: list[dict[str, Any]], catalog: Any) -> dict[str, Any]:
    plane = next(key for key, value in PLANES.items() if value == region)
    map_path, object_path, walk_path = (reference / plane / name
                                        for name in (f"{plane}.json", "objects.json", "walk.json"))
    map_data = json.loads(map_path.read_text(encoding="utf-8"))
    objects = json.loads(object_path.read_text(encoding="utf-8"))
    walk_data = json.loads(walk_path.read_text(encoding="utf-8"))
    mesh = Surface(mesh_root / f"{region}.npz")
    scene = scene_checks(map_data, walk_data, len(mesh.triangles), objects_data=objects)
    entries = []
    for point in catalog_rows:
        world = mesh.world(point["x"], point["y"])
        reference_row = nearest_reference(objects, world)
        hits = mesh.hits(*world)
        ground_error = None
        if reference_row is not None and hits:
            ground_error = round(min(abs(height - reference_row["y"]) for height, _ in hits), 6)
        entries.append({
            "sid": point["sid"],
            "sub": point["sub"],
            "catalog_pixel": [point["x"], point["y"]],
            "catalog_world": [round(world[0], 6), round(world[1], 6)],
            "reference": reference_row,
            "mesh_levels": [round(height, 6) for height, _ in hits],
            "ground_error_m": ground_error,
            "binding_verified": bool(reference_row and reference_row["unique"]),
            "surface_anchor_verified": bool(hits),
            "verified": bool(reference_row and reference_row["unique"]),
        })
    entries_ok = bool(entries) and all(item["verified"] for item in entries)
    surface_ok = bool(entries) and all(item["surface_anchor_verified"] for item in entries)
    candidates = entry_candidates(mesh_root, region, catalog)
    bounded_ready = bounded_entry_smoke_ready(
        scene["verified"], entries_ok, candidates, entries
    )
    mesh_digest = _mesh_digest(mesh_root, region)
    return {
        "region": region,
        "plane": plane,
        "scene": scene,
        "sources": {name: sha256_file(path) for name, path in
                    ((f"{plane}.json", map_path), ("objects.json", object_path),
                     ("walk.json", walk_path),
                     (f"{region}.npz", mesh_root / f"{region}.npz"))},
        "mesh_digest": mesh_digest,
        "entry_count": len(entries),
        "verified_entries": sum(item["verified"] for item in entries),
        "entry_mapping_verified": entries_ok,
        "surface_anchor_verified": surface_ok,
        "bounded_entry_smoke_ready": bounded_ready,
        "safe_entry_candidates": candidates,
        "entries": entries,
    }


def audit(reference: Path = DEFAULT_REFERENCE, mesh_root: Path = DEFAULT_MESH,
          catalog_path: Path = DEFAULT_CATALOG) -> dict[str, Any]:
    catalog = susu.load(catalog_path)
    rows = {region: [{"sid": point.sid, "x": float(point.x), "y": float(point.y),
                      "sub": point.sub}
                     for point in catalog.points
                     if point.category == "transfer" and point.region == region]
            for region in PLANES.values()}
    regions = {region: audit_region(reference, mesh_root, region, rows[region], catalog)
               for region in PLANES.values()}
    scene_ok = all(item["scene"]["verified"] for item in regions.values())
    entries_ok = all(item["entry_mapping_verified"] for item in regions.values())
    surface_ok = all(item["surface_anchor_verified"] for item in regions.values())
    bounded_ready = all(item["bounded_entry_smoke_ready"] for item in regions.values())
    unresolved_surface = [
        entry["sid"]
        for item in regions.values()
        for entry in item["entries"]
        if not entry["surface_anchor_verified"]
    ]
    return {
        "schema": 1,
        "version": VERSION,
        "reference_root": str(reference),
        "mesh_root": str(mesh_root),
        "scene_binding_verified": scene_ok,
        "entry_mapping_verified": entries_ok,
        "surface_anchor_verified": surface_ok,
        "bounded_entry_smoke_ready": bounded_ready,
        "safe_test_ready": False,
        "blocking_requirements": [
            "连通区和入口连续性仍需通过现有离线门禁",
            "连续高度窗口、避让和目标覆盖仍需保持现有安全边界",
            "角色传送解锁、到达回执和原生独立实测尚未证明",
        ],
        "unresolved_surface_anchors": unresolved_surface,
        "regions": regions,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    parser.add_argument("--mesh", type=Path, default=DEFAULT_MESH)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.mesh.resolve()):
        raise SystemExit("refusing to write inside the current mesh directory")
    report = audit(args.reference, args.mesh, args.catalog)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in
                      ("version", "scene_binding_verified", "entry_mapping_verified",
                       "bounded_entry_smoke_ready", "safe_test_ready")},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
