import unittest
from unittest.mock import Mock

from src.kibo.route import Navigator, OWNER_TREE_AHEAD_M


class OwnerTreeSpotTest(unittest.TestCase):
    def nav(self, region, path):
        n = Navigator.__new__(Navigator)
        n.owner_route = Mock(region=region)
        n.owner_path = path
        cum = [0.]
        for a, b in zip(path, path[1:]):
            cum.append(cum[-1] + ((a[0]-b[0])**2 + (a[1]-b[1])**2) ** .5)
        n.owner_cum = cum
        n.owner_progress = 0.
        return n

    def test_tree_ahead_on_segment_between_vertices(self):
        # 起点在大树前约 240 像素（0.256 m/px ≈ 61 m），中间没有折点
        n = self.nav("xysg", [(4304, 5462), (4200, 5000)])
        gap = n._owner_tree_ahead(.256)
        self.assertIsNotNone(gap)
        self.assertLess(gap, OWNER_TREE_AHEAD_M)

    def test_far_or_other_region(self):
        self.assertIsNone(self.nav("xysg", [(1000, 1000), (1500, 1000)])._owner_tree_ahead(.256))
        self.assertIsNone(self.nav("fls", [(4304, 5462), (4200, 5000)])._owner_tree_ahead(.305))
        self.assertIsNone(self.nav("xysg", [(4236, 6400), (4236, 5900)])._owner_tree_ahead(.256))


if __name__ == "__main__":
    unittest.main()
