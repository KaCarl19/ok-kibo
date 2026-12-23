import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from tools.spatial.audit_point_pairs import continuation, inspect_pairs, nearby, pair_once
from tools.spatial.compare_owner_frames import recordings
from tools.spatial.flight_comparison import replay


def seq(name, x=0, step=5, count=3):
    rows = []
    for i in range(count):
        rows.append(dict(path=Path(name)/str(i), region="xysg", scale=1., t=float(i),
                         located=True, mounted=True, frame=i, leg="3/3", heading=0.,
                         x=x, y=-i*step, seq=rows, i=i, spans=[]))
    return rows


class PointPairsTests(unittest.TestCase):
    def test_one_to_one_closest_first_and_wrapped_heading(self):
        a = seq("owner")[0]
        a["heading"] = 359
        b, c = seq("old", 4)[0], seq("new", 3)[0]
        hits = list(pair_once([a, a], [b, c, c]))
        self.assertEqual(len(hits), 1)
        self.assertIs(hits[0][2], c)
        for change in (dict(x=8.01), dict(heading=12), dict(region="fls"), dict(path=a["path"])):
            self.assertFalse(list(pair_once([a], [dict(b, **change)])))

    def test_off_route_wrong_leg_and_invalid_fix(self):
        p = seq("test")[0]
        items = [p, dict(p, x=41), dict(p, y=-113), dict(p, located=False),
                 dict(p, leg="2/3"), dict(p, heading=True)]
        self.assertEqual(list(nearby(items, [(0,0), (0,-200)], 1, 1)), [p])

    def test_missing_replay_frame_breaks_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data = [dict(t=i/2, frame=n, region="xysg", located=True, mounted=True,
                         x=1, y=10-i, heading=0, seg="第 3/3 段") for i, n in enumerate((0, None, 1, 3))]
            (folder/"log.jsonl").write_text("\n".join(map(json.dumps, data)), encoding="utf8")
            frames = replay(folder, "xysg", 1.)
            self.assertEqual(len(frames), 3)
            self.assertIsNone(continuation(frames[0]))
            self.assertIsNone(continuation(frames[1]))

    def test_unlocated_manual_sample_and_unreleased_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            samples = [dict(t=i/2, x=0, y=-i*2, region="xysg", located=i!=1,
                            flags=dict(mounted=True, frame=f"{i}.jpg", heading=0)) for i in range(4)]
            (folder/"a.track.json").write_text(json.dumps(dict(region="xysg", samples=samples, m_per_px=1)))
            (folder/"a.keys.json").write_text(json.dumps(dict(frames="a", events=[[1.4, "Ctrl", True]])))
            group = recordings(folder, {"xysg"})["xysg"]
            self.assertEqual(len(group), 3)
            self.assertIsNone(continuation(group[0]))
            self.assertIsNone(continuation(group[1]))

    @patch("tools.spatial.audit_point_pairs.observe", return_value=(.4, 50, .4))
    @patch("tools.spatial.audit_point_pairs.texture", return_value=(1., 10))
    @patch("tools.spatial.audit_point_pairs.load")
    def test_no_shared_flow_endpoints_or_claim_of_layer(self, load, texture, observe):
        load.side_effect = lambda r: np.full((8,8,3), int(r["x"]), np.uint8)
        old, new = seq("a"), seq("b", 1)
        counts, anchors = inspect_pairs(old, new)
        self.assertEqual(len(anchors), 3)
        self.assertEqual(counts["双侧连续"], 1)
        self.assertEqual(counts["待核地形层次"], 1)
        observe.return_value = (.4, 50, None)
        self.assertEqual(inspect_pairs(old, new)[0]["待核地形层次"], 0)
        load.side_effect = lambda _: np.zeros((8,8,3), np.uint8)
        self.assertFalse(inspect_pairs(old, new)[1])

    def test_control_exclusion_prevents_continuation(self):
        p = seq("n")[0]
        self.assertIsNotNone(continuation(p))
        p["spans"] = [(.3, .5)]
        self.assertIsNone(continuation(p))
