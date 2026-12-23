"""离线双图采集、地形与诊断。不连接任何游戏窗口。"""
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo.gather_routes import plan, plan_regions
from src.kibo.patrol_mesh.flight_profile import HeightReview, profile
from src.kibo.susu import SusuPoint


def point(sid, region="xysg", category="gather", x=20, name="树莓"):
    return SusuPoint(sid, name, category, "transfer" if category == "transfer" else "浆果",
                     None, region, x, 24, None)


def nodes():
    return [point("a", category="transfer", x=1), point("b", "fls", "transfer", x=30),
            point("1"), point("1"), point("2", "fls"), point("2", category="eggNest", name="神秘的蛋"),
            point("3", x=26), point("4", "xll"), point("5", category="boss")]


class GatherTests(TestCase):
    def test_plan_regions_isolates_one_bad_map_and_keeps_preview_only(self):
        rows = nodes() + [point("broken", region="fls", category="eggNest", x=999)]
        legs, failures = plan_regions(rows)
        self.assertTrue(legs)
        self.assertTrue(all(not leg.executable for leg in legs))
        self.assertEqual(failures, ())

        from src.kibo import gather_routes
        original = gather_routes.plan
        def flaky(points, **kwargs):
            if kwargs.get("region") == "fls":
                raise ValueError("synthetic map failure")
            return original(points, **kwargs)
        with patch.object(gather_routes, "plan", side_effect=flaky):
            legs, failures = gather_routes.plan_regions(nodes())
        self.assertTrue(any(leg.region == "xysg" for leg in legs))
        self.assertEqual(failures, (("fls", "ValueError"),))

    def test_plan_cancel_is_checked_before_next_segment(self):
        calls = []
        def cancel():
            calls.append(True)
            return len(calls) > 2
        self.assertEqual(plan(nodes(), cancel=cancel), [])
        self.assertGreaterEqual(len(calls), 3)

    def test_unlock_filter_is_strict_across_regions(self):
        rows = nodes() + [point("f", category="transfer", x=100)]
        choices = plan(rows, region="xysg", unlocked={("xysg", "f")})
        self.assertTrue(choices and all(leg.unlocked and leg.station.sid == "f" for leg in choices))
        self.assertTrue(all(not leg.unlocked for leg in plan(rows)))
        for invalid in (set(), {("fls", "a")}, {"a"}):
            with self.assertRaises(ValueError):
                plan(rows, region="xysg", unlocked=invalid)

    def test_route_evidence_follows_exact_egg_and_stays_preview_only(self):
        from src.kibo.egg_routes import Visit, NEAR, SCOUT, UNSEEN
        rows = nodes()
        egg = next(p for p in rows if p.category == "eggNest")
        for kind in (NEAR, SCOUT, UNSEEN):
            visits = {(egg.region, egg.sid): Visit(egg, kind, "")}
            legs = plan(rows, visits=visits)
            leg, = [leg for leg in legs if leg.access == kind]
            self.assertEqual(leg.items, (egg,))
            self.assertFalse(leg.executable)
            self.assertTrue(all(p != egg for other in plan(rows, done=set(visits)) for p in other.items))
        with self.assertRaises(ValueError):
            plan(rows, visits={("xysg", "2"): Visit(rows[2], NEAR, "")})

    def test_tie_order_is_deterministic_and_duplicate_coordinate_ids_survive(self):
        rows = nodes() + [point("6", x=20)]
        self.assertEqual(plan(rows), plan(reversed(rows)))
        ids = [p.sid for leg in plan(rows, region="xysg") for p in leg.items]
        self.assertCountEqual(ids, ["1", "2", "3", "6"])
        with self.assertRaisesRegex(ValueError, "编号冲突"):
            plan(rows + [point("1", x=18)])

    def test_area_and_id_distinguish_same_position_or_number(self):
        result = plan(nodes())
        self.assertEqual(len(result), 2)
        self.assertEqual(sum(len(leg.items) for leg in result), 4)
        self.assertEqual(result[0].region, "xysg")
        self.assertEqual(len(result[0].points), 3)
        self.assertGreater(result[0].value, result[1].value)
        self.assertTrue(all(not leg.executable for leg in result))

    def test_filter_completion_and_segmentation(self):
        self.assertEqual(len(plan(nodes(), category="奇波蛋", query="神秘")), 1)
        self.assertEqual(len(plan(nodes(), category="浆果", limit=1)), 3)
        self.assertFalse(plan(nodes(), region="fls", done={("fls", "2")}))
        self.assertEqual(plan(nodes(), query="3")[0].items[0].sid, "3")
        for params in (dict(limit=0), dict(limit=True), dict(region="xll")):
            with self.assertRaises(ValueError):
                plan(nodes(), **params)
        with self.assertRaises(ValueError):
            plan([point("6")])

    def test_public_catalog_hits_every_supported_node_once(self):
        from src.kibo.susu import load
        data = load()
        expected = {(p.region, p.sid) for p in data.points if p.region in ("xysg", "fls")
                    and p.category in ("eggNest", "gather")}
        items = [(p.region, p.sid) for leg in plan(data.points) for p in leg.items]
        self.assertTrue(expected)
        self.assertCountEqual(items, expected)


class HeightTests(TestCase):
    def test_uses_intermediate_peak_and_fails_on_gap(self):
        terrain = SimpleNamespace(scale=.5, ground=lambda p: 31. if 15 < p[0] < 35 else 8.)
        row = profile(terrain, (0, 0), (50, 0))
        self.assertEqual((row.rise, row.end), (23., 8.))
        self.assertIsNone(profile(terrain, (0, 0), (600, 0)))
        terrain.ground = lambda p: float("nan") if 15 < p[0] < 35 else 8.
        self.assertIsNone(profile(terrain, (0, 0), (50, 0)))
        terrain.ground = Mock(side_effect=ValueError("多层"))
        self.assertIsNone(profile(terrain, (0, 0), (50, 0)))

    def test_ground_anchor_net_climb_and_terrain_change(self):
        tracker = HeightReview()
        grid = SimpleNamespace(ground=lambda p: p[0]+10., scale=1.)
        self.assertEqual(tracker.update(grid, (0, 5), 1., 3., grounded=True), (0., 0.))
        self.assertEqual(tracker.update(grid, (4, 5), 2., 13.), (6., 1.))
        self.assertEqual(tracker.update(grid, (2, 5), 3., 12.), (7., 2.))
        self.assertIsNone(tracker.update(grid, (100, 5), 4., 12.))

    def test_stale_visual_read_never_refreshes_itself(self):
        tracker = HeightReview()
        grid = SimpleNamespace(ground=lambda p: p[0], scale=1.)
        for n in range(11):
            self.assertEqual(tracker.update(grid, (n, 8), n, 10., (0, 20.)), (20-n, n))
        self.assertIsNone(tracker.update(grid, (11, 8), 11, 10., (0, 20.)))
        self.assertIsNone(tracker.update(grid, (12, 8), 12, 10., (13, 20.)))

    def test_drop_anchor_on_loss_area_change_and_ambiguous_ground(self):
        grid = SimpleNamespace(ground=lambda p: 1., scale=1.)
        tracker = HeightReview()
        for next_grid in (None, SimpleNamespace(ground=grid.ground, scale=1.), grid):
            tracker.update(grid, (0, 0), 1., 1., grounded=True)
            if next_grid is grid:
                grid.ground = Mock(side_effect=ValueError("水域"))
            self.assertIsNone(tracker.update(next_grid, (0, 0), 2., 1.))


class GatherPanelTests(TestCase):
    def test_segment_gaps_never_report_a_complete_height(self):
        from src.ui.GatherPanel import ProfileCheck
        terrain = SimpleNamespace(scale=1., ground=lambda p: None if 9 < p[0] < 14 else p[0])
        worker = ProfileCheck(None, None, plan(nodes())[0])
        self.addCleanup(worker.deleteLater)
        with patch("src.ui.GatherPanel.apc_local.load", return_value=terrain):
            worker.run()
        self.assertIn("完整段 1/2", worker.message)
        self.assertIn("不能确认全程", worker.message)

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def test_plan_worker_reports_unexpected_exception_type(self):
        from src.ui.GatherPanel import PlanWorker
        worker = PlanWorker(nodes(), {}, 9)
        failures = []
        worker.failed.connect(lambda name, generation: failures.append((name, generation)))
        with patch("src.ui.GatherPanel.plan_regions", side_effect=RuntimeError("synthetic")):
            worker.run()
        self.assertEqual(failures, [("RuntimeError", 9)])
        worker.deleteLater()

    def test_refresh_retires_previous_plan_worker_and_dispose_retires_current(self):
        from src.ui.GatherPanel import GatherPanel
        from src.ui.PatrolTab import Preview
        workers = []
        def make_worker(*args):
            worker = SimpleNamespace(
                completed=Mock(), failed=Mock(), start=Mock(), deleteLater=Mock(),
                requestInterruption=Mock(), generation=args[2])
            workers.append(worker)
            return worker
        catalog = SimpleNamespace(points=nodes() * 300)
        with patch("src.ui.GatherPanel.PlanWorker", side_effect=make_worker), \
                patch("src.ui.GatherPanel.stop_worker") as stop:
            page = GatherPanel(catalog, None, Preview(), Mock())
            page.refresh()
            self.assertIs(page.plan_worker, workers[-1])
            self.assertEqual(stop.call_count, 1)
            page.dispose()
            self.assertIsNone(page.plan_worker)
            self.assertEqual(stop.call_count, 2)
            page.deleteLater()

    def test_filter_preview_open_and_clear(self):
        from src.ui.GatherPanel import GatherPanel
        from src.ui.PatrolTab import Preview
        show = Mock(return_value=True)
        page = GatherPanel(SimpleNamespace(points=nodes()), None, Preview(), show)
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.dispose)
        self.assertEqual(page.rows.count(), 2)
        page.kind.setCurrentIndex(page.kind.findData("奇波蛋"))
        page.items.setCurrentRow(0)
        self.assertTrue(page.map_button.isEnabled())
        page.show_map()
        self.assertEqual(show.call_args.args[1].name, "神秘的蛋")
        page.search.setText("没有这个物品")
        self.assertFalse(page.map_button.isEnabled())
        page.refresh()
        self.assertIsNone(page.preview.route)
        self.assertEqual(page.rows.count(), 0)
