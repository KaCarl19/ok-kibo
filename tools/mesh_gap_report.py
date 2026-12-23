"""Read-only mesh gap and supplement audit.

The report is deliberately diagnostic. It never writes a route cache, changes
the ``executable`` flag, captures a frame, or sends game input.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

# Keep the documented ``python tools/mesh_gap_report.py`` invocation usable.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.kibo import susu
from src.kibo.patrol_mesh import apc_local, apc_network
from src.kibo.patrol_mesh.apc_batch import SCENARIOS, evaluate
from src.kibo.patrol_mesh.apc_verify import verify
from src.kibo.patrol_mesh.space_cache import cached
from src.kibo.mesh_route_planner import _mesh_digest
from src.kibo.target_height_evidence import load_target_levels
from src.kibo.validated_corridors import load_validated_corridors


def classify_gap(*, has_levels: bool, has_cover_cell: bool,
                 has_entry_component: bool) -> str:
    """Return the stable reason used for one uncovered target."""

    if not has_levels:
        return "no_mesh_levels"
    if not has_cover_cell:
        return "no_safe_cover_cell"
    if not has_entry_component:
        return "no_transfer_entry_component"
    return "not_selected"


def _supplement_audit(folder: Path, region: str, terrain: Any, volumes: Any,
                      catalog: Any) -> dict[str, Any]:
    path = folder / "apc-supplement.json"
    if not path.is_file():
        return {"present": False, "executable": False}
    data = json.loads(path.read_text(encoding="utf-8"))
    region_data = data.get(region, {})
    stations = {
        point.sid: (point.x, point.y)
        for point in catalog.points
        if point.region == region and point.category == "transfer"
        and point.sub != "sceneBorderTransfer"
    }
    passed = failed = legs = 0
    structural_ok = False
    try:
        verify(terrain, volumes, catalog, region_data)
        structural_ok = True
    except (KeyError, TypeError, ValueError):
        structural_ok = False
    for leg in region_data.get("legs", ()):
        legs += 1
        station = stations.get(leg.get("entry", {}).get("station"))
        if station is None:
            failed += len(SCENARIOS)
            continue
        try:
            good, bad = evaluate(terrain, station, leg)
        except (KeyError, TypeError, ValueError):
            good, bad = (), {"evaluation_error": len(SCENARIOS)}
        passed += len(good)
        failed += sum(bad.values())
    return {
        "present": True,
        "version": data.get("version"),
        "executable": data.get("executable") is True,
        "scanned": data.get("scanned"),
        "legs": legs,
        "structural_ok": structural_ok,
        "scenario_total": legs * len(SCENARIOS),
        "scenario_passed": passed,
        "scenario_failed": failed,
    }


def audit_region(folder: str | Path, region: str, catalog: Any | None = None) -> dict[str, Any]:
    """Audit one verified local mesh without changing any local artifact."""

    folder = Path(folder)
    catalog = catalog or susu.load()
    terrain = apc_local.load(folder, region, catalog)
    volumes = cached(folder, region)
    result = apc_network.solve(terrain, volumes, catalog)
    points = {
        point.sid: terrain.mesh.world(point.x, point.y)
        for point in catalog.points
        if point.category == "kiboHabitat" and point.region == region
    }
    levels = {sid: terrain.mesh.levels(*point) for sid, point in points.items()}
    cells = apc_network.nodes(terrain, volumes, catalog)
    caution = apc_network.caution_cells(terrain, catalog)
    graph = apc_network.edges(cells, caution)
    groups = apc_network.components(graph)
    targets = apc_network.cover_sets(terrain.mesh, cells, points, levels)
    entries = apc_network.entrances(terrain, catalog, cells, groups, caution)
    entry_components = set(entries)
    covered = {
        target
        for leg in result.get("legs", ())
        for visit in leg.get("visits", ())
        for target in visit.get("ids", ())
    }
    reasons: dict[str, int] = {}
    for target in set(result.get("missing", ())):
        cover_cells = {cell for cell, ids in targets.items() if target in ids}
        reason = classify_gap(
            has_levels=bool(levels[target]),
            has_cover_cell=bool(cover_cells),
            has_entry_component=any(groups[cell] in entry_components for cell in cover_cells),
        )
        reasons[reason] = reasons.get(reason, 0) + 1
    evidence_path = folder.parent / "incoming-scene-audit" / "target-height-evidence.json"
    mesh_digest = _mesh_digest(folder, region)
    target_levels = load_target_levels(
        evidence_path,
        region=region,
        mesh_version=terrain.mesh.version,
        mesh_digest=mesh_digest,
        catalog=catalog,
        mesh=terrain.mesh,
    )
    corridor_path = folder.parent / "incoming-scene-audit" / "validated-corridors.json"
    corridor_edges = load_validated_corridors(
        corridor_path,
        region=region,
        mesh_version=terrain.mesh.version,
        mesh_digest=mesh_digest,
        terrain=terrain,
        cells=cells,
    )
    evidence_result = None
    evidence_reasons: dict[str, int] = {}
    if target_levels:
        evidence_result = apc_network.solve(
            terrain, volumes, catalog, target_levels=target_levels,
            corridor_edges=corridor_edges,
        )
        evidence_points = dict(points)
        evidence_levels = {
            sid: tuple(target_levels.get(sid, terrain.mesh.levels(*point)))
            for sid, point in points.items()
        }
        evidence_targets = apc_network.cover_sets(
            terrain.mesh, cells, evidence_points, evidence_levels
        )
        evidence_covered = {
            target
            for leg in evidence_result.get("legs", ())
            for visit in leg.get("visits", ())
            for target in visit.get("ids", ())
        }
        for target in set(evidence_result.get("missing", ())):
            cover_cells = {cell for cell, ids in evidence_targets.items() if target in ids}
            reason = classify_gap(
                has_levels=bool(evidence_levels[target]),
                has_cover_cell=bool(cover_cells),
                has_entry_component=any(groups[cell] in entry_components for cell in cover_cells),
            )
            evidence_reasons[reason] = evidence_reasons.get(reason, 0) + 1
        evidence_summary = {
            "present": True,
            "valid_target_heights": len(target_levels),
            "covered_targets": len(evidence_covered),
            "missing_targets": len(set(evidence_result.get("missing", ()))),
            "missing_reasons": dict(sorted(evidence_reasons.items())),
            "validated_corridors": len(corridor_edges),
        }
    else:
        evidence_summary = {
            "present": evidence_path.is_file(),
            "valid_target_heights": 0,
            "covered_targets": 0,
            "missing_targets": 0,
            "missing_reasons": {},
            "validated_corridors": len(corridor_edges),
        }
    return {
        "region": region,
        "mesh_version": terrain.mesh.version,
        "total_targets": len(points),
        "covered_targets": len(covered),
        "missing_targets": len(set(result.get("missing", ()))),
        "missing_reasons": dict(sorted(reasons.items())),
        "route_legs": len(result.get("legs", ())),
        "mesh_components": len(set(groups.values())),
        "entry_components": len(entry_components),
        "executable": False,
        "supplement": _supplement_audit(folder, region, terrain, volumes, catalog),
        "target_height_evidence": evidence_summary,
    }


def build_report(folder: str | Path, regions: tuple[str, ...] = ("xysg", "fls")) -> dict[str, Any]:
    """Build a local report for all requested regions."""

    catalog = susu.load()
    return {
        "mesh_version": apc_local.VERSION,
        "executable": False,
        "regions": [audit_region(folder, region, catalog) for region in regions],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="网格缺口只读审计")
    parser.add_argument("folder", type=Path, help="terrain_local/<version> directory")
    parser.add_argument("--region", choices=("xysg", "fls"), action="append")
    args = parser.parse_args()
    regions = tuple(args.region) if args.region else ("xysg", "fls")
    print(json.dumps(build_report(args.folder, regions), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
