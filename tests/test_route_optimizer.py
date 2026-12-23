import json
import tempfile
import types
import unittest
from pathlib import Path

from src.kibo.route_optimizer import RouteOptimizer, meta_file


class FakeJob:
    def __init__(self, done=True):
        self.done = done

    def poll(self):
        return 0 if self.done else None


class OptimizerTests(unittest.TestCase):
    def test_apply_swaps_staged_routes_and_backs_up(self):
        with tempfile.TemporaryDirectory() as root:
            opt = RouteOptimizer(Path(root), popen=lambda *a, **k: FakeJob())
            routes = opt.routes
            routes.mkdir(parents=True)
            (routes / "full-fls-01.json").write_text("old")
            self.assertFalse(opt.apply("fls"))  # 没有暂存
            staging = opt.staging("fls")
            staging.mkdir(parents=True)
            (staging / "full-fls-01.json").write_text("new1")
            (staging / "full-fls-02.json").write_text("new2")
            meta_file(staging, "fls").write_text("[]")
            self.assertFalse(opt.apply("fls"))  # 还没 READY
            (staging / "READY").write_text("ok")
            self.assertTrue(opt.apply("fls"))
            self.assertEqual((routes / "full-fls-01.json").read_text(), "new1")
            self.assertTrue((routes / "full-fls-02.json").exists())
            backups = list((routes / "old").glob("fls_*/full-fls-01.json"))
            self.assertEqual(backups[0].read_text(), "old")
            self.assertFalse((staging / "READY").exists())

    def test_busy_job_blocks_apply_and_duplicate_start(self):
        with tempfile.TemporaryDirectory() as root:
            started = []
            (Path(root) / "tools").mkdir()
            (Path(root) / "tools" / "plan_full.py").write_text("")
            opt = RouteOptimizer(Path(root), popen=lambda *a, **k: started.append(a) or FakeJob(done=False))
            self.assertTrue(opt.start("xysg"))
            self.assertFalse(opt.start("xysg"))
            self.assertTrue(opt.busy("xysg"))
            staging = opt.staging("xysg")
            staging.mkdir(parents=True)
            (staging / "full-xysg-01.json").write_text("x")
            (staging / "READY").write_text("ok")
            self.assertFalse(opt.apply("xysg"))
            self.assertEqual(len(started), 1)


    def test_installed_package_without_tools_never_optimizes(self):
        with tempfile.TemporaryDirectory() as root:
            started = []
            opt = RouteOptimizer(Path(root), popen=lambda *a, **k: started.append(a) or FakeJob(done=False))
            self.assertFalse(opt.start("xysg"))
            self.assertEqual(started, [])


class RunFullTests(unittest.TestCase):
    def test_optimizes_second_map_while_first_runs(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        log, events = [], []
        task.log_info = lambda msg, **kw: log.append(msg)
        task.config = {"从第几段开始": 2}
        task._full_segments = lambda region: [Path(f"full-{region}-{i:02d}.json") for i in range(1, 4)]

        class Opt:
            def apply(self, region):
                events.append(("apply", region))
                return region == "xysg" and ("start", "xysg") in events

            def busy(self, region):
                return False

            def start(self, region):
                events.append(("start", region))

        def run_segment(region, k, total, path):
            events.append(("run", region, k, total))

        self.assertTrue(task._run_full(["fls", "xysg"], run_segment, Opt()))
        runs = [e for e in events if e[0] == "run"]
        self.assertEqual(runs[0], ("run", "fls", 2, 3))  # 从第 2 段开始只作用于第一张图
        self.assertEqual(runs[2], ("run", "xysg", 1, 3))
        self.assertLess(events.index(("start", "xysg")), events.index(("run", "fls", 2, 3)))
        self.assertLess(events.index(("run", "fls", 3, 3)), events.index(("start", "fls")))
        self.assertIn("新芽山谷的路线已按录像优化好，换上新路线", log)

    def test_stop_returns_false(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.log_info = lambda msg, **kw: None
        task.config = {"从第几段开始": 1}
        task._full_segments = lambda region: [Path("a.json"), Path("b.json")]
        opt = types.SimpleNamespace(apply=lambda r: False, busy=lambda r: False, start=lambda r: None)
        self.assertFalse(task._run_full(["fls"], lambda *a: False, opt))


if __name__ == "__main__":
    unittest.main()


class BundledRoutesTests(unittest.TestCase):
    def test_every_full_map_has_bundled_routes(self):
        """安装包不带 tools/plan_full.py：两张整图都必须随包带实测路线（玩家反馈 2026-12-10）。"""
        import json
        from src.kibo.route import Route
        root = Path(__file__).resolve().parents[1]
        deploy = (root / "deploy.txt").read_text(encoding="utf-8").split()
        self.assertIn("assets", deploy)
        self.assertNotIn("tools", deploy)
        from src.tasks.KiboRouteTask import FULL_REGIONS
        for region in set(FULL_REGIONS.values()):
            files = sorted((root / "assets/routes/full").glob(f"full-{region}-*.json"))
            self.assertTrue(files, region)
            for f in files:
                route = Route.load(f)
                self.assertEqual(route.region, region)
                self.assertTrue(route.waypoints)
