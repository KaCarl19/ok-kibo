import unittest
from unittest.mock import patch

import numpy as np

from src.kibo import terrain_hint as hint


class TerrainHintTests(unittest.TestCase):
    def test_direction_and_boundaries(self):
        field = np.array([[hint.ZONE_LIMIT, 0., -hint.ZONE_LIMIT]])
        with patch.object(hint, "highland_score", return_value=field):
            for x in (-.01, 4, 12, float("nan")):
                self.assertEqual(hint.zone("fls", x, 0), "unknown")
            a, b = (3.99, 0), (8, 0)
            self.assertEqual(hint.transition("fls", a, b), "descend")
            self.assertEqual(hint.transition("fls", b, a), "climb")
            self.assertIsNone(hint.transition("fls", a, a))
            self.assertIsNone(hint.transition("fls", (4, 0), b))
        self.assertEqual(hint.zone("missing", 0, 0), "unknown")

    def test_ambiguous_path(self):
        for cells in ([1, -1, 1, -1], [1] + [0]*33 + [-1]):
            with patch.object(hint, "highland_score", return_value=np.array([cells])):
                self.assertIsNone(hint.transition("fls", (0, 0), (4*(len(cells)-1), 0)))

    def test_context_and_exclusions(self):
        valid = np.ones((151, 151), bool)
        for background, sign in [((55, 165, 65), 1), ((40, 90, 45), -1)]:
            image = np.full((151, 151, 3), background, np.uint8)
            image[60:90, 60:90] = (60, 155, 175)
            image[30:45, 30:45] = 240
            valid[48, 48] = False
            result = hint._score(image, valid, 1)
            self.assertGreater(result[75, 75]*sign, hint.ZONE_LIMIT)
            self.assertEqual(result[38, 38], 0)
            self.assertEqual(result[48, 48], 0)
            self.assertTrue((abs(result) <= 1).all())
        image[:] = 110
        self.assertEqual(hint._score(image, valid, 1)[75, 75], 0)
