import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from tools.spatial.reference_atlas import covered_cells, point, history, nearby, cell
from tools.spatial.atlas_geometry import adjacent, screen


class AtlasTests(unittest.TestCase):
    def test_geometry(self):
        rng = np.random.default_rng(8)
        x = rng.uniform([70,100], [570,290], (120,2))
        self.assertEqual(screen(x[:6], x[:6]), "匹配不足")
        self.assertNotEqual(screen(x, x + [10,0]), "可进一步重建")
        y = x.copy()
        y[:,0] -= rng.uniform(5, 50, len(x))
        self.assertEqual(screen(x, y), "可进一步重建")
        self.assertNotEqual(screen(x, y[::-1]), "可进一步重建")

    def test_no_bridging_gaps(self):
        seq = []
        for i in range(4):
            seq.append(dict(seq=seq, i=i, t=i*.1, x=i*2, y=0, scale=1, heading=0,
                            region="xysg", flags=dict(mounted=True)))
        self.assertEqual(adjacent(seq[0])["i"], 2)
        for patch in (dict(t=.6), dict(heading=30), dict(x=80), dict(region="fls")):
            before = seq[1].copy()
            seq[1].update(patch)
            self.assertIsNone(adjacent(seq[0]))
            seq[1] = before

    def test_mask_uses_pixel_centres_and_keeps_holes(self):
        mask = np.zeros((10, 10), np.uint8)
        mask[0, 0] = mask[9, 9] = 1
        self.assertEqual(covered_cells(mask, 100), {(0, 0), (3, 3)})
        self.assertEqual(covered_cells(np.ones((52,52)), 52),
                         {(i,j) for i in range(3) for j in range(3)})

    def test_seams(self):
        q = (24, 24, 359)
        idx = {cell(q): [q]}
        self.assertEqual(list(nearby(idx, (26, 26, 1), 8, 12)), [q])
        self.assertFalse(list(nearby(idx, (30, 30, 1), 8, 12)))
        self.assertFalse(list(nearby(idx, (26, 26, 15), 8, 12)))

    def test_require_good_metadata(self):
        row = dict(x=0, y=0, t=0, heading=0, mounted=True, located=True)
        self.assertIsNotNone(point(row, .25))
        for change in (dict(x=-1), dict(y=8192), dict(t=None), dict(heading=float("nan")),
                       dict(mounted=False), dict(located=False)):
            self.assertIsNone(point({**row, **change}, .25))

    def test_deduplicate_and_require_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for run in ("a", "b", "c"):
                folder = base / run
                (folder/"frames").mkdir(parents=True)
                row = dict(x=0, y=0, t=0, heading=0, mounted=True, located=True,
                           frame=2, region="xysg")
                (folder/"log.jsonl").write_text((json.dumps(row)+"\n")*3 + "{")
                if run != "c":
                    (folder/"frames/000002.jpg").write_bytes(b"x")
            idx = {(0,0): [(0,0,0)]}
            hits = history([base, base], {"xysg": idx, "fls": idx})
            self.assertEqual(hits["xysg"][(0,0)], {"a","b"})
            self.assertFalse(hits["fls"])
