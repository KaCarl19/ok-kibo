import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.kibo.mesh_execution_gate import check_mesh_audit, check_mesh_snapshot


def _report(*, safe=True, digest="digest"):
    return {
        "version": "local-v1",
        "scene_binding_verified": True,
        "entry_mapping_verified": True,
        "safe_test_ready": safe,
        "regions": {
            "xysg": {
                "region": "xysg",
                "mesh_digest": digest,
                "entry_mapping_verified": True,
                "surface_anchor_verified": True,
                "bounded_entry_smoke_ready": True,
            }
        },
    }


class MeshExecutionGateTests(unittest.TestCase):
    def test_full_route_requires_safe_test_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "audit.json"
            path.write_text(json.dumps(_report(safe=False)), encoding="utf-8")
            allowed, reason = check_mesh_audit(
                path, region="xysg", mesh_version="local-v1", mesh_digest="digest"
            )
        self.assertFalse(allowed)
        self.assertTrue(reason)

    def test_full_route_requires_matching_region_digest(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "audit.json"
            path.write_text(json.dumps(_report()), encoding="utf-8")
            for region, digest in (("fls", "digest"), ("xysg", "other")):
                allowed, reason = check_mesh_audit(
                    path, region=region, mesh_version="local-v1", mesh_digest=digest
                )
                self.assertFalse(allowed)
                self.assertTrue(reason)

    def test_full_route_accepts_only_complete_matching_audit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "audit.json"
            path.write_text(json.dumps(_report()), encoding="utf-8")
            allowed, reason = check_mesh_audit(
                path, region="xysg", mesh_version="local-v1", mesh_digest="digest"
            )
        self.assertEqual((allowed, reason), (True, ""))

    def test_snapshot_recomputes_digest(self):
        with patch("src.kibo.mesh_execution_gate._mesh_digest", return_value="digest"):
            self.assertEqual(
                check_mesh_snapshot(
                    "mesh", region="xysg", mesh_version="local-v1", mesh_digest="digest"
                ),
                (True, ""),
            )
        with patch("src.kibo.mesh_execution_gate._mesh_digest", return_value="changed"):
            allowed, reason = check_mesh_snapshot(
                "mesh", region="xysg", mesh_version="local-v1", mesh_digest="digest"
            )
        self.assertFalse(allowed)
        self.assertTrue(reason)


if __name__ == "__main__":
    unittest.main()
