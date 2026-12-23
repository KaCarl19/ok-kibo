import unittest

from tools.scene_entry_audit import (
    bounded_entry_smoke_ready,
    nearest_reference,
    scene_checks,
    world_from_pixel,
)


class SceneEntryAuditTests(unittest.TestCase):
    def test_projection_round_trip_origin(self):
        self.assertEqual(world_from_pixel((11.0, -44.0, 2100.0), (4096, 4096)), (11.0, -44.0))

    def test_scene_checks_require_all_identity_fields(self):
        good = {
            "plane": 100000,
            "scene": 100,
            "data": "resources 2868078",
        }
        walk = {
            "scene": 100,
            "data": "resources 2868078",
            "nav_mesh": {"scene": 100, "triangles": 12},
        }
        objects = {"data": "resources 2868078"}
        self.assertTrue(scene_checks(good, walk, 12, objects_data=objects)["verified"])
        walk["nav_mesh"]["scene"] = 101
        self.assertFalse(scene_checks(good, walk, 12, objects_data=objects)["verified"])

    def test_nearest_reference_is_unique_within_limit(self):
        objects = {"objects": {"simple_node": [[1.0, 2.0, 3.0, 4, 5, 6, 7]]}}
        result = nearest_reference(objects, (1.02, 2.01))
        self.assertEqual(result["reference"], 7)
        self.assertTrue(result["unique"])

    def test_nearest_reference_rejects_far_object(self):
        objects = {"objects": {"simple_node": [[1.0, 2.0, 3.0, 4, 5, 6, 7]]}}
        self.assertIsNone(nearest_reference(objects, (2.5, 2.0)))

    def test_bounded_smoke_requires_surface_for_each_selected_entry(self):
        candidates = [{"station": "transfer.1"}, {"station": "transfer.2"}]
        entries = [
            {"sid": "transfer.1", "surface_anchor_verified": True},
            {"sid": "transfer.2", "surface_anchor_verified": True},
        ]
        self.assertTrue(bounded_entry_smoke_ready(True, True, candidates, entries))
        entries[1]["surface_anchor_verified"] = False
        self.assertFalse(bounded_entry_smoke_ready(True, True, candidates, entries))
        self.assertFalse(bounded_entry_smoke_ready(True, True, [], entries))


if __name__ == "__main__":
    unittest.main()
