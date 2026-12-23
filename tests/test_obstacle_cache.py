import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from src.kibo import obstacles


class ObstacleCacheTest(unittest.TestCase):
    def test_missing_mask_builds_once(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(obstacles, "ROOT", Path(tmp)):
            maps = Path(tmp) / "apmap/maps"
            cache = maps / "cache"
            cache.mkdir(parents=True)
            pixels = np.full((8, 8), 255, np.uint8)
            data = cv2.imencode(".png", pixels)[1].tobytes()
            (cache/"fls_z7_d2.png").write_bytes(data)

            def build(root, regions):
                self.assertEqual((root, regions), (maps, ["fls"]))
                (cache/"fls_z7_d2_mask.png").write_bytes(data)

            with patch("apmap.bsm.mapdata.build_maps", side_effect=build) as mocked:
                for _ in range(2):
                    image, valid = obstacles.raster("fls")
                    self.assertEqual(image.shape, (4, 4, 3))
                    self.assertTrue(valid.all())
                mocked.assert_called_once()
