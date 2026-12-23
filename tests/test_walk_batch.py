"""公开短线批量试算。使用合成目录、网格和位图，不访问本地玩家数据。"""
from dataclasses import replace
from math import dist
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from src.kibo import foot_approach as foot
from src.kibo.habitat_patrol import Targets
from src.kibo.patrol import Hold, Route
from src.kibo.patrol_mesh import apc_session as session
from tests.test_foot_approach import CENTER, Scene


class WalkBatch(TestCase):
    def setUp(self):
        self.folder = NS(name=session.VERSION, is_dir=lambda: True)
        s = self.scene = Scene()
        self.points = (replace(s.goal, sid="other", y=4150.), s.goal)
        s.catalog.points.append(self.points[0])
        data = s.prepare()
        use = self.enterContext
        use(patch.dict(session.STARTS, {(p.region, p.sid): s.m.world(*CENTER) for p in self.points}, clear=True))
        use(patch.object(session.susu, "load", return_value=s.catalog))
        self.load = use(patch.object(session, "load", return_value=s.t))
        use(patch.object(session, "cached", return_value=s.volumes))
        self.prepare = use(patch.object(foot, "prepare", return_value=data))
        offline = use(patch.object(session, "connected", side_effect=AssertionError("不得连接游戏")))
        self.addCleanup(offline.assert_not_called)

    def test_one_mesh_load_but_independent_checks_in_requested_order(self):
        progress = []
        with patch.object(foot, "diagnose", wraps=foot.diagnose) as run:
            reports = session.example_routes(self.folder, self.points, Targets(), progress=progress.append)
        self.assertEqual(self.load.call_count, 1)
        self.assertEqual(self.prepare.call_count, 1)
        self.assertEqual([r.point for r in reports], list(self.points))
        self.assertNotEqual(reports[0].route.points, reports[1].route.points)
        for call, r in zip(run.call_args_list, reports, strict=True):
            self.assertIs(call.kwargs["paired"], True)
            self.assertEqual(call.kwargs["target"], r.point.sid)
            self.assertIsNone(r.air)
            self.assertEqual(r.route.key, "sample-preview")
            self.assertAlmostEqual(r.route.metres, 9.69)
            self.assertIn("未实走", r.message)
        self.assertIn("2/2", progress[-1])

    def test_duplicate_empty_unknown_wrong_region_are_not_substituted(self):
        p = self.points[0]
        for items in ((), [p], (p,p), (replace(p, region="fls"),), (None,), (replace(p, sid="absent"),)):
            with self.subTest(items=items), self.assertRaises(Hold):
                session.example_routes(self.folder, items, Targets())
        self.load.assert_not_called()

    def test_site_scope_is_never_expanded(self):
        a, b = self.points
        policy = Targets(b.sub, True, (b.region,b.sid))
        with patch.object(foot, "diagnose") as run, self.assertRaisesRegex(Hold, "范围"):
            session.example_routes(self.folder, (a,b), policy)
        run.assert_not_called()

    def test_geometry_refusal_returns_reason_for_that_row_only(self):
        original = foot.diagnose
        def blocked(*args, **kwargs):
            if kwargs["target"] == "other":
                return foot.FootReport("blocked", "去程制动/缺面")
            return original(*args, **kwargs)
        with patch.object(foot, "diagnose", side_effect=blocked):
            first, second = session.example_routes(self.folder, self.points, Targets())
        self.assertIsNone(first.route)
        self.assertEqual(first.point,self.points[0])
        self.assertIn("不连续", first.summary())
        self.assertEqual(second.route.key, "sample-preview")

    def test_timeout_or_invalid_data_after_success_drops_whole_batch(self):
        first = foot.diagnose(self.prepare.return_value, "xysg", CENTER, target="other",
                              stopped=lambda: False, deadline=10., clock=lambda: 1., paired=True)
        self.assertIsNotNone(first.line)
        for code in ("incomplete", "clock", "cancelled", "timeout", "restriction"):
            with self.subTest(code=code), patch.object(foot,"diagnose", side_effect=[
                    first, foot.FootReport(code, "合成异常")]), self.assertRaisesRegex(Hold, "合成异常"):
                session.example_routes(self.folder, self.points, Targets())

    def test_stop_catalog_and_start_change_in_flight(self):
        for change in ("stop", "catalog", "start"):
            with self.subTest(change=change), patch.dict(session.STARTS):
                cancelled = False
                def progress(message):
                    nonlocal cancelled
                    if not message.startswith("2/2"):
                        return
                    if change == "stop":
                        cancelled = True
                    elif change == "catalog":
                        self.scene.catalog.points[1] = replace(self.scene.goal, name="已更换")
                    else:
                        session.STARTS["xysg", "other"] = (0., 0.)
                with self.assertRaises(Hold):
                    session.example_routes(self.folder, self.points, Targets(),
                                           progress=progress, stopped=lambda: cancelled)
                self.scene.catalog.points[1] = self.scene.goal


class TargetRoute(TestCase):
    def test_extracts_only_the_segment_before_selected_stop(self):
        from src.kibo.patrol_mesh.apc_session import target_route
        point = NS(region="xysg", name="浮蝶")
        route = Route("r", "公开主线", "xysg", ((0., 0.), (1., 0.), (2., 0.), (3., 0.)),
                      ((1., 0.), (3., 0.)), area=1, targets=2)
        result = target_route(route, point, 2)
        self.assertEqual(result.points, ((1., 0.), (2., 0.), (3., 0.)))
        self.assertEqual(result.stops, ((3., 0.),))
        self.assertEqual(result.targets, 1)
        self.assertTrue(result.key.startswith("target-preview/"))

    def test_rejects_missing_or_out_of_order_scan_stop(self):
        from src.kibo.patrol_mesh.apc_session import target_route
        point = NS(region="xysg", name="浮蝶")
        route = Route("r", "公开主线", "xysg", ((0., 0.), (1., 0.)), ((2., 0.),))
        with self.assertRaises(Hold):
            target_route(route, point, 1)


class WalkLabels(TestCase):
    def test_occluded_markers_are_not_reconstructed(self):
        from PySide6.QtCore import QRectF
        from src.ui.ReliefView import _walk_labels
        for pair in ((None,None), ((95.,112.),None), (None,(12.,12.)), ((40.,45.),(90.,80.))):
            self.assertEqual(_walk_labels(*pair, QRectF(0,0,180,180)), pair)

    def test_close_markers_have_separate_labels_inside_canvas(self):
        from PySide6.QtCore import QRectF
        from src.ui.ReliefView import _walk_labels
        bounds = QRectF(0,0,280,170)
        for a, b in (((80., 51.), (82., 51.)), ((35., 141.), (26., 157.)),
                     ((119., 108.), (129., 88.)), ((146., 14.), (146., 15.))):
            labels = _walk_labels(a,b,bounds)
            self.assertGreaterEqual(dist(*labels), 25.)
            for point, text in zip((a,b), labels):
                self.assertTrue(bounds.adjusted(13,13,-13,-13).contains(*text))
                self.assertAlmostEqual(dist(point,text), 23.)
        self.assertEqual(_walk_labels((0.,0.),(1.,1.),QRectF(0,0,19,19)), (None,None))
