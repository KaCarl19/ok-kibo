import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.kibo.contracts import MeshEntrySmokeRequest
from src.kibo.mesh_entry_smoke import DEFAULT_AUDIT, plan_mesh_entry_smoke
from src.kibo.patrol_mesh import apc_local


def _request(*, risk_ack=False, allow_input=False, max_distance_m=30.0):
    return MeshEntrySmokeRequest(
        region="xysg",
        station="transfer.test",
        origin_pixel=(100.0, 100.0),
        mesh_version="v1",
        risk_ack=risk_ack,
        allow_input=allow_input,
        max_distance_m=max_distance_m,
    )


def _audit(*, node=(1, 1), entry_y=200.0, schema=1):
    return {
        "schema": schema,
        "version": "v1",
        "mesh_root": "terrain/v1",
        "scene_binding_verified": True,
        "entry_mapping_verified": True,
        "bounded_entry_smoke_ready": True,
        "regions": {
            "xysg": {
                "region": "xysg",
                "mesh_digest": "digest",
                "bounded_entry_smoke_ready": True,
                "safe_entry_candidates": [{
                    "station": "transfer.test",
                    "node": list(node),
                    "entry_y": entry_y,
                }],
                "entries": [{
                    "sid": "transfer.test",
                    "surface_anchor_verified": True,
                }],
            },
        },
    }


class MeshEntrySmokePlannerTests(unittest.TestCase):
    def test_default_audit_is_project_absolute(self):
        self.assertTrue(DEFAULT_AUDIT.is_absolute())

    def _plan(self, *, audit=None, entry_y=200.0, target=(110.0, 100.0),
              risk_ack=False, allow_input=False, max_distance_m=30.0):
        terrain = SimpleNamespace(
            scale=0.5,
            volumes=(),
            mesh=SimpleNamespace(),
            profile=lambda origin, destination: SimpleNamespace(bands=((100.0, 400.0),)),
        )
        station = SimpleNamespace(region="xysg", category="transfer",
                                  sid="transfer.test", sub="transfer",
                                  x=100.0, y=100.0)
        with patch.object(apc_local, "VERSION", "v1"), \
                patch("src.kibo.mesh_entry_smoke._mesh_digest", return_value="digest"), \
                patch("src.kibo.mesh_entry_smoke._read_audit",
                      return_value=audit or _audit(entry_y=entry_y)), \
                patch("src.kibo.mesh_entry_smoke.apc_local.load", return_value=terrain), \
                patch("src.kibo.mesh_entry_smoke.apc_network.pixel", return_value=target), \
                patch("src.kibo.mesh_entry_smoke._station", return_value=station), \
                patch("src.kibo.mesh_entry_smoke._surface_anchor"), \
                patch("src.kibo.mesh_entry_smoke._candidate",
                      return_value=((1, 1), entry_y)):
            return plan_mesh_entry_smoke(
                _request(risk_ack=risk_ack, allow_input=allow_input,
                         max_distance_m=max_distance_m),
                "terrain/v1", {}, audit_path="audit.json",
            )

    def test_selected_entry_is_allowed_even_when_top_surface_flag_is_false(self):
        plan = self._plan(audit={**_audit(), "surface_anchor_verified": False})
        self.assertTrue(plan.legs)
        self.assertFalse(plan.executable)

    def test_risk_gate_controls_executable_without_dropping_the_two_point_plan(self):
        blocked = self._plan()
        allowed = self._plan(risk_ack=True, allow_input=True)
        self.assertFalse(blocked.executable)
        self.assertEqual(len(blocked.legs), 1)
        self.assertTrue(allowed.executable)
        self.assertEqual(len(allowed.legs[0].points), 2)
        self.assertEqual(allowed.legs[0].visits, ())

    def test_audit_schema_and_candidate_mismatch_fail_closed(self):
        self.assertFalse(self._plan(audit=_audit(schema=2)).legs)
        self.assertFalse(self._plan(audit=_audit(node=(2, 2))).legs)
        self.assertFalse(self._plan(audit={**_audit(), "regions": {
            "xysg": {**_audit()["regions"]["xysg"], "mesh_digest": "stale"}
        }}).legs)

    def test_entry_height_must_be_inside_continuous_window(self):
        plan = self._plan(entry_y=500.0)
        self.assertFalse(plan.legs)
        self.assertIn("height", plan.reason)

    def test_endpoint_and_origin_are_both_bounded(self):
        plan = self._plan(target=(180.0, 100.0))
        self.assertFalse(plan.legs)
        self.assertIn("radius", plan.reason)
        self.assertIn("station=", plan.reason)
        self.assertIn("segment=", plan.reason)

    def test_request_rejects_more_than_hard_bounded_radius(self):
        with self.assertRaises(ValueError):
            _request(max_distance_m=30.01)


if __name__ == "__main__":
    unittest.main()
