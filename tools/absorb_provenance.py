"""Read-only validation for the local absorption provenance ledger."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.kibo.contracts import ABSORB_CONTRACT_VERSION, AbsorbProvenance

SCHEMA = 1


def _entry(value: Any) -> AbsorbProvenance:
    if not isinstance(value, dict):
        raise ValueError("provenance entry must be an object")
    allowed = {
        "feature_id",
        "source_project",
        "derivation",
        "license_scope",
        "source_files",
        "source_digest",
    }
    unknown = set(value) - allowed
    if unknown:
        raise ValueError("unknown provenance fields: " + ", ".join(sorted(unknown)))
    files = value.get("source_files", ())
    if isinstance(files, list):
        files = tuple(files)
    return AbsorbProvenance(
        value.get("feature_id", ""),
        value.get("source_project", ""),
        value.get("derivation", ""),
        value.get("license_scope", ""),
        files,
        value.get("source_digest"),
    )


def load_provenance(path: str | Path) -> tuple[AbsorbProvenance, ...]:
    """Load a local ledger without importing or executing source repositories."""

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        raise ValueError("unsupported provenance schema")
    if payload.get("contract_version") != ABSORB_CONTRACT_VERSION:
        raise ValueError("provenance contract version mismatch")
    entries = payload.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("provenance entries are required")
    parsed = tuple(_entry(item) for item in entries)
    features = [item.feature_id for item in parsed]
    if len(features) != len(set(features)):
        raise ValueError("duplicate provenance feature")
    return parsed


__all__ = ["SCHEMA", "load_provenance"]
