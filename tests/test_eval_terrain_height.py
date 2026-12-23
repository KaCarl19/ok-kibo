from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.eval_terrain_height import Probe, Reading, evaluate, extract, metrics, snapshot


def reading(t, h):
    return dict(t=t, visual_height=h, visual_confidence=.8, visual_horizon=.2, visual_gated=None)


def touchdown(start):
    return [
        dict(t=start, event="开始按需点地下探（本段第 1 次，水面）"),
        dict(t=start+9, probe_result="下探已触地"),
        dict(t=start+10, event="触地实测约 12 米（估算 40 米）"),
    ]


class TestTerrainHeightEvaluation(unittest.TestCase):
    def test_window_uses_probe_start_and_resets_at_takeoff(self):
        rows = [
            reading(5, 999), dict(t=7, event="坐骑落地在跑，双击空格起飞"),
            dict(t=8, terrain_level=1, located_fix=True, height=43),
            reading(9, 22), dict(t=10, event="视觉测高 999，估算 40 米"),
            reading(16, 111),  # 起探前不足五秒
        ]
        start, result, truth = touchdown(20)
        rows += [start, reading(23, 222), result, truth, truth]
        probes = list(extract(rows, "a", 5, 20, Counter()))
        self.assertEqual(len(probes), 1)
        self.assertEqual((probes[0].truth, probes[0].integral, probes[0].visual), (12, 40, 22))
        self.assertEqual(probes[0].trusted[0].integral, 43)
        self.assertEqual(probes[0].terrain, "地图水面")

    def test_aborted_probe_cannot_supply_truth_or_next_leg_readings(self):
        rows = [reading(4, 100), dict(t=15, event="开始按需点地下探"),
                dict(t=17, probe_result="下探到水面"),
                dict(t=18, event="触地实测约 8 米（估算 50 米）"), *touchdown(23)]
        probes = list(extract(rows, "a", 5, 20, Counter()))
        self.assertEqual(len(probes), 1)
        self.assertEqual(probes[0].readings, ())
        r, _ = evaluate(probes)
        self.assertEqual(r[0][1], (40, None, None, 40))
        self.assertEqual(metrics(r, 3)[3], 1)

    def test_gated_reading_available_only_to_raw_comparison(self):
        rows = [dict(t=7, terrain_level=1, located_fix=True, height=50),
                dict(reading(8, 60), visual_gated="近期定位异常"), *touchdown(16)]
        p, = extract(rows, "a", 5, 20, Counter())
        self.assertEqual(p.visual, 60)
        self.assertFalse(p.trusted)

    def test_held_out_truth_never_changes_its_predictions(self):
        probes = [Probe(run, v+10, 50, (Reading(0, v, .8, 50, True),), "陆地")
                  for run in ("a", "b", "c", "d") for v in (30, 90)]
        modified = [replace(p, truth=1000) if p.run == "a" else p for p in probes]
        def held_out(data):
            return [pred for p, pred in evaluate(data)[0] if p.run == "a"]
        self.assertEqual(held_out(probes), held_out(modified))
        self.assertEqual(held_out(probes)[0], (50, 30, 40, 42))

    def test_live_tail_and_snapshot_limit(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)/"log.jsonl"
            path.write_bytes(b'{"t":1}\n{"t":2}\n{"t":3')
            self.assertEqual(list(snapshot(path, 1, Counter())), [{"t": 1}])
            self.assertEqual(list(snapshot(path, 5, Counter())), [{"t": 1}, {"t": 2}])
