import unittest
from math import dist
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace

from src.kibo.planner import _nearest, _two_opt, plan


def run(coords, start=(0, 0), inside=lambda x, y: True, **kwargs):
    points = [SimpleNamespace(id=i, x=x, y=y) for i, (x, y) in enumerate(coords)]
    return plan(points, start, "test", 1, inside=inside, **kwargs)


class PlannerTests(unittest.TestCase):
    def test_boundary_and_midpoint(self):
        result = run([(10, 0), (150, 0), (-1, 0)], inside=lambda x, y: x >= 0)
        self.assertEqual(result.covered_ids, {0, 1})
        self.assertEqual(result.skipped_ids, {2})
        self.assertEqual(len(result.waypoints), 1)
        self.assertEqual(result.waypoints[0].x, 80)

    def test_two_opt(self):
        stops = [(4, 2), (1, 3), (0, 4), (4, 7), (2, 1)]
        order = _nearest((0, 0), stops, dist)
        improved = _two_opt(order, dist)
        length = lambda seq: sum(dist(a, b) for a, b in zip(seq, seq[1:]))
        self.assertCountEqual(improved, order)
        self.assertEqual(improved[0], order[0])
        self.assertLessEqual(length(improved), length(order))

    def test_budget_and_minimum(self):
        coords = [(10, 0), (190, 0)]
        result = run(coords, max_minutes=.001)
        self.assertEqual(result.covered_ids, {0})
        self.assertEqual(result.skipped_ids, {1})
        self.assertAlmostEqual(result.est_seconds, 1.25)

    def test_boundary_cost_and_densification(self):
        inside = lambda x, y: not (15 < x < 25 and abs(y) < 2)
        coords = [(40, 0), (0, 55)]
        result = run(coords, inside=inside, spacing_m=5, scan_m=1)
        self.assertEqual((result.waypoints[0].x, result.waypoints[0].y), (0, 55))
        self.assertGreater(len(result.waypoints), 2)
        self.assertEqual(result.risky_segments, 0)
        forced = run([(0, 0), (40, 0)], inside=inside, spacing_m=5, scan_m=1)
        self.assertEqual(forced.risky_segments, 1)
        self.assertEqual(len(forced.waypoints), 2)

    def test_determinism_and_empty(self):
        coords = [(i * 7 % 101, i * 53 % 109) for i in range(200)]
        self.assertEqual(run(coords, scan_m=8), run(coords, scan_m=8))
        self.assertFalse(run(coords, inside=lambda x, y: False).waypoints)

    def test_next_lap_reads_latest_recorded_coverage(self):
        from src.kibo.sweep_store import SweepPoint, SweepStore

        points = (SweepPoint("a", "甲", 2500, 4145, "可捕捉奇波"),
                  SweepPoint("b", "乙", 6000, 4145, "地区首领"))
        queued = Event()

        class Requests(SimpleQueue):
            def put(self, item):
                super().put(item)
                queued.set()

        with TemporaryDirectory() as folder, ThreadPoolExecutor(1) as pool:
            store = SweepStore(Path(folder) / "sweep.json", legacy=None)
            store.requests = Requests()

            def snapshot():
                queued.clear()
                result = pool.submit(store.uncovered, "xysg", points)
                self.assertTrue(queued.wait(2))
                store.answer_requests()
                return result.result()

            self.assertCountEqual(snapshot(), points)
            store.tracker.record("xysg", 2500, 4145, mounted=True)
            self.assertEqual(snapshot(), (points[1],))
            store.tracker.set_enabled(False)
            with self.assertRaisesRegex(ValueError, "开启扫图"):
                snapshot()


class SegmentTests(unittest.TestCase):
    def test_full_cover_split_by_transfers(self):
        from types import SimpleNamespace as P
        from src.kibo.planner import plan_segments
        # 两团相距很远的点，各有一个传送点：应切成两段，各从自己的传送点出发，全部覆盖。
        pts = [P(id=f"a{i}", x=100 + i * 30, y=100, category="可捕捉奇波") for i in range(5)]
        pts += [P(id=f"b{i}", x=5000 + i * 30, y=5000, category="可捕捉奇波") for i in range(5)]
        segs, missed = plan_segments(pts, [(90, 90), (4990, 4990)], "模拟", 1, inside=lambda x, y: True)
        self.assertEqual(missed, set())
        self.assertEqual(len(segs), 2)
        self.assertEqual({s.transfer for s in segs}, {(90.0, 90.0), (4990.0, 4990.0)})
        self.assertEqual(set().union(*(s.covered_ids for s in segs)), {p.id for p in pts})


class BossAvoidTests(unittest.TestCase):
    def test_route_bends_around_boss(self):
        from math import dist
        from types import SimpleNamespace as P
        from src.kibo.planner import plan_segments
        pts = [P(id="a", x=0, y=0, category="可捕捉奇波"), P(id="b", x=400, y=0, category="可捕捉奇波")]
        segs, _ = plan_segments(pts, [(-10, 0)], "模拟", 1, inside=lambda x, y: True,
                                scan_m=50, avoid=[(200, 0)], avoid_m=60, jump_m=10_000)
        path = [(w.x, w.y) for s in segs for w in s.waypoints]
        self.assertTrue(all(dist(p, (200, 0)) > 60 for p in path), path)
        self.assertTrue(any(abs(p[1]) > 60 for p in path), path)
