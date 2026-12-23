import json
import tempfile
import unittest
from pathlib import Path

from src.kibo import stuck_points as sp
from src.kibo.planner import plan_segments


def write_run(root, name, rows):
    d = Path(root) / name
    d.mkdir()
    (d / "log.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")


class StuckPointTests(unittest.TestCase):
    def test_cluster_and_save(self):
        with tempfile.TemporaryDirectory() as root:
            frame = lambda x, y: {"t": 0, "located": True, "region": "fls", "x": x, "y": y, "seg": "第 1 段"}
            write_run(root, "a", [frame(100, 100), {"t": 1, "event": "L1 受阻，向前爬升"},
                                  frame(104, 101), {"t": 2, "event": "40 秒没离开原地 10 米，判定被困"},
                                  frame(900, 900), {"t": 3, "event": "L2 后退并绕行"}])
            write_run(root, "b", [frame(102, 99), {"t": 1, "event": "被地形困住：传送脱困，从第 4 个点接着跑"},
                                  {"t": 2, "event": "发现特殊奇波 @ (1, 2)，已记录"}])
            spots = sp.cluster(Path(root), {"fls": 1.0})
            self.assertEqual(len(spots), 2)
            top = spots[0]
            self.assertEqual((top.events, len(top.runs)), (3, 2))
            self.assertAlmostEqual(top.score, 7.0)  # L1 1 + 被困 3 + 传送脱困 3
            out = Path(root) / "stuck.json"
            rows = sp.save(spots, out)
            self.assertEqual(len(rows), 1)  # 只有分数够的才绕开
            self.assertEqual(sp.load_avoid(out, "fls")[0][2], sp.AVOID_M)
            self.assertEqual(sp.load_avoid(out, "xysg"), [])
            self.assertEqual(sp.load_avoid(Path(root) / "missing.json", "fls"), [])


class PlannerAvoidRadiusTests(unittest.TestCase):
    def test_per_point_radius_detours(self):
        class P:
            def __init__(self, i, x, y):
                self.id, self.x, self.y = i, x, y
        points = [P(1, 0, 0), P(2, 1000, 0)]
        segs, missed = plan_segments(points, [(0, 0)], "r", 1.0, inside=lambda x, y: True,
                                     scan_m=10, avoid=[(500, 0, 50)], avoid_m=1)
        self.assertFalse(missed)
        path = [(w.x, w.y) for s in segs for w in s.waypoints]
        self.assertTrue(all(((x - 500) ** 2 + y ** 2) ** .5 > 50 for x, y in path))


if __name__ == "__main__":
    unittest.main()
