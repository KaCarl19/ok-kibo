"""演练必须完整消费两区原计划，不能读取游戏或写入真实进度。"""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from src.kibo import egg_collection as collect, egg_routes as routes
from src.kibo.patrol import PROJECTIONS, VERSION, Hold
if __package__:
    from .test_egg_routes import sample
else:
    from test_egg_routes import sample


class PracticeTests(TestCase):
    def setUp(self):
        self.regions = tuple(PROJECTIONS)
        self.events = []
        self.batches = {r: sample(r) for r in self.regions}
        self.data = NS(points=sum((c.points for c, _, _ in self.batches.values()), ()))
        self.enterContext(patch.object(routes.apc_local, "load", side_effect=lambda f, r, c:
            NS(region=r, mesh=NS(map_params=PROJECTIONS[r]))))
        self.enterContext(patch.object(routes.apc_local, "cached", return_value=()))
        self.planner = self.enterContext(patch.object(routes.eggs, "plan", side_effect=lambda t, *a, **kw:
            self.batches[t.region][1]))

    def practice(self, stopped=lambda: False):
        return collect.rehearse(Path(VERSION), self.data, self.regions, stopped, self.events.append)

    def test_real_sweep_and_memory_only(self):
        with patch.object(collect, "run_sweep", wraps=collect.run_sweep) as run, \
                patch.object(collect.sqlite3, "connect", wraps=collect.sqlite3.connect) as db:
            for _ in range(2):
                report = self.practice()
                self.assertEqual(report.simulated, (("xysg","eggNest.a"),("fls","eggNest.a")))
                self.assertIn("2/2", report.summary())
                self.assertIn("1/1", report.summary("fls"))
                self.assertEqual((report.picked, report.executable), (0, False))
                self.assertEqual(len(report.visits), 8)
                first = report.visits[0]
                self.assertEqual((first.station, first.trip, first.number, first.total), ("起点", 1, 1, 1))
                self.assertEqual(report.visits[2].number, 2)
                self.assertEqual(report.visits[3].total, 0)
                self.assertIn("跳过 6 处", report.summary())
        self.assertEqual(run.call_count, 2)
        self.assertEqual([args.args[0] for args in db.call_args_list], [":memory:"]*2)
        self.assertEqual(self.planner.call_count, 4)

    def test_no_near_is_a_valid_zero_and_does_not_enter_trip(self):
        self.regions = ("xysg",)
        data, p, at = self.batches["xysg"]
        p = replace(p, trips=(), blocked={**p.blocked, "eggNest.a": "未核实"}, unseen=p.unseen+("eggNest.a",))
        self.batches["xysg"] = data, p, at
        with patch.object(collect, "_PracticeTrip") as trip:
            report = self.practice()
            self.assertFalse(report.simulated)
            self.assertIn("无近地候选", report.summary())
            trip.assert_not_called()

    def test_missing_independent_receipt_cannot_appear_as_simulated_pick(self):
        observe = collect._PracticeTrip.observe
        def wrong(driver, stop):
            return replace(observe(driver,stop), obtained=False)
        with patch.object(collect._PracticeTrip, "observe", wrong), self.assertRaises(Hold):
            self.practice()
        self.assertEqual(len(self.practice().simulated), 2)

    def test_cancellation_at_first_approach_never_reports_partial_success(self):
        with patch.object(collect._PracticeTrip, "arrive") as enter, self.assertRaises(Hold):
            self.practice(lambda: any("正在核实入口" in line for line in self.events))
        enter.assert_not_called()
