import unittest

from tools.mesh_gap_report import classify_gap


class MeshGapReportTests(unittest.TestCase):
    def test_missing_height_takes_priority(self):
        self.assertEqual(
            classify_gap(has_levels=False, has_cover_cell=True, has_entry_component=True),
            "no_mesh_levels",
        )

    def test_missing_safe_cell_is_distinct(self):
        self.assertEqual(
            classify_gap(has_levels=True, has_cover_cell=False, has_entry_component=False),
            "no_safe_cover_cell",
        )

    def test_missing_entry_is_distinct(self):
        self.assertEqual(
            classify_gap(has_levels=True, has_cover_cell=True, has_entry_component=False),
            "no_transfer_entry_component",
        )

    def test_selected_gap_is_not_marked_executable(self):
        self.assertEqual(
            classify_gap(has_levels=True, has_cover_cell=True, has_entry_component=True),
            "not_selected",
        )


if __name__ == "__main__":
    unittest.main()
