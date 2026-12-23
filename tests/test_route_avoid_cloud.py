import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import route_avoid_cloud as cloud  # noqa: E402


class StripCloudTest(unittest.TestCase):
    def setUp(self):
        mask = np.zeros((200, 200), bool)
        mask[:, 100:150] = True
        self.patch = patch.object(cloud, "cloud_mask", return_value=mask)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def route(self, xs):
        return {"region": "fls", "waypoints": [{"x": float(x), "y": 50.} for x in xs]}

    def test_drops_points_inside_cloud_but_keeps_ends(self):
        new, drop = cloud.strip(self.route([10, 60, 110, 140, 170, 120]))
        self.assertEqual(drop, [2, 3])
        self.assertEqual([p["x"] for p in new["waypoints"]], [10., 60., 170., 120.])

    def test_keeps_route_when_too_few_points_would_remain(self):
        data = self.route([10, 110, 120, 130, 170])
        new, drop = cloud.strip(data)
        self.assertEqual(drop, [])
        self.assertIs(new, data)

    def test_no_tiles_means_nothing_is_cloud(self):
        with patch.object(cloud, "cloud_mask", return_value=None):
            self.assertFalse(cloud.in_cloud("fls", 120, 50))


if __name__ == "__main__":
    unittest.main()
