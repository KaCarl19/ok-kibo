"""定向空中往返只用内存目录、合成地形和假时钟。"""
from dataclasses import replace
from math import inf, nan, nextafter
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from src.kibo import habitat_patrol, nearby_patrol, susu
from src.kibo.habitat_patrol import Targets
from src.kibo.patrol import Hold, PROJECTIONS, Route, VERSION
from src.kibo.patrol_mesh import apc_remote as remote, apc_session as session
from src.kibo.patrol_mesh.apc_flight import Terrain
from src.kibo.patrol_mesh.apc_network import pixel, world


class TargetAir(TestCase):
    def setUp(self):
        self.folder = NS(name=VERSION, is_dir=lambda: True)
        self.clock = 10.
        self.enterContext(patch.object(session, "time", NS(monotonic=lambda: self.clock)))
        self.enterContext(patch.object(session, "connected", side_effect=AssertionError("禁止连接游戏")))
        self.enterContext(patch.object(habitat_patrol, "alternatives", side_effect=AssertionError("禁止全表试算")))
        self.catalog = NS(points=[])
        self.read = self.enterContext(patch.object(susu, "load", return_value=self.catalog))
        self.load = self.enterContext(patch.object(remote, "load_local"))
        self.cells = {(x, z): (26., 40.) for x in range(-1, 2) for z in range(-1, 2)}
        self.nodes = self.enterContext(patch.object(nearby_patrol, "nodes", return_value=self.cells))
        self.scene("xysg")

    def scene(self, region):
        cx, cz, side = PROJECTIONS[region]
        mesh = NS(region=region, version=VERSION, map_params=(cx, cz, side),
                  world=lambda x, y: (cx+(x-4096.)*side/8192, cz-(y-4096.)*side/8192),
                  hits=lambda x, z: ((10., 0),), levels=lambda x, z: (10.,))
        self.terrain = Terrain(mesh, lambda a, b: [(10., 100.)], lambda a, b: True)
        self.load.return_value = self.terrain, ()
        origin, scan = (pixel(mesh, world(node)) for node in ((0, 0), (1, 0)))
        p = self.point = susu.SusuPoint("kiboHabitat.test~500208~12~4", "松野鹿", "kiboHabitat",
                                       "500208", None, region, *scan, None)
        other = "fls" if region == "xysg" else "xysg"
        self.catalog.points = [p, replace(p, sid="同名", x=p.x+5.),
                               replace(p, sid="其它物种", sub="500206", name="驮驮龙", y=p.y+2.),
                               replace(p, sid="跨区", region=other), replace(p, sid="站点", category="transfer")]
        self.row = remote.RemoteCandidate(region, origin, scan, 32.5, (p.sid,), 81)

    def preview(self, **kw):
        return session.target_air_route(self.folder, replace(self.point), Targets(), **kw)

    def test_both_regions_use_original_search_for_one_site_only(self):
        for region in PROJECTIONS:
            self.scene(region)
            p = self.point
            messages = []
            scope = Targets("500207", True, (region, p.sid))
            with self.subTest(region=region), patch.object(remote, "check", wraps=remote.check) as check, \
                    patch.object(remote, "follow", wraps=remote.follow) as follow:
                report = session.target_air_route(self.folder, replace(p), scope, progress=messages.append)
                self.assertIsInstance(report, session.FieldReport)
                self.assertIs(report.point, p)
                self.assertIsNone(report.air)
                self.assertTrue(messages)
                self.load.assert_called_with(self.folder, region, self.catalog)
                self.nodes.assert_called_with(self.terrain, (), self.catalog)
                check.assert_called_once()
                self.assertEqual(check.call_args.kwargs["exclude"], {"同名", "其它物种"})
                self.assertEqual(check.call_args.kwargs["limit"], 1)
                self.assertGreaterEqual(follow.call_count, 81*2)
                line = report.route
                self.assertIsInstance(line, Route)
                self.assertEqual((line.key, line.region, line.targets), ("air-preview", region, 1))
                self.assertEqual(line.points, (self.row.origin, line.stops[0], self.row.origin))
                self.assertEqual(len(line.stops), 1)
                for text in ("松野鹿", "假设起点", "81/81", f"水平往返 {line.metres:.2f} 米", "世界高度", "未实飞"):
                    self.assertIn(text, report.summary())

    def test_special_only_and_no_route_preserve_the_selected_point(self):
        self.cells.clear()
        report = self.preview()
        self.assertIs(report.point, self.point)
        self.assertIsNone(report.air)
        self.assertIsNone(report.route)
        self.assertIn("未找到", report.summary())
        self.assertNotIn("81/81", report.summary())

    def test_exact_identity_scope_and_no_retargeting(self):
        p = self.point
        for change in (dict(x=p.x+.01), dict(y=nan), dict(region="fls"), dict(region="xll"),
                       dict(category="transfer"), dict(sid="同名"), dict(sid=p.sid[:-1]),
                       dict(name="驮驮龙"), dict(sub="500206")):
            with self.subTest(change=change), self.assertRaises(Hold):
                session.target_air_route(self.folder, replace(p, **change), Targets())
        for scope in (Targets("500207"), Targets(p.sub, False, ("fls", p.sid)),
                      Targets(p.sub, False, (p.region, "同名")), NS()):
            with self.subTest(scope=scope), self.assertRaises(Hold):
                session.target_air_route(self.folder, p, scope)
        for other in (p, replace(p, sid="同址"), replace(p, sid="重叠", x=p.x+.001)):
            with patch.object(self.catalog, "points", [p, other]), self.assertRaises(Hold):
                self.preview()
        self.load.assert_not_called()

    def test_wrong_version_projection_or_missing_models(self):
        for folder in (None, NS(name="other"), NS(name=VERSION, is_dir=lambda: False)):
            with self.assertRaises(Hold):
                session.target_air_route(folder, self.point, Targets())
        for extra in (remote.EXTRA[:-1], remote.EXTRA[:-1]+remote.SCENARIOS[:1]):
            with patch.object(remote, "EXTRA", extra), self.assertRaisesRegex(Hold, "模型"):
                self.preview()
        for field, value in (("region", "fls"), ("scale", nextafter(self.terrain.scale, inf))):
            with patch.object(self.terrain, field, value), self.assertRaises(Hold):
                self.preview()
        self.nodes.assert_not_called()

    def test_wrong_results_never_become_routes(self):
        row = self.row
        far = (row.scan[0]+400., row.scan[1])
        cases = [None, (NS(),), (row, row)]
        for change in (dict(region="fls"), dict(covered=()), dict(covered=("同名",)),
                       dict(covered=row.covered+("同名",)), dict(covered=row.covered*2),
                       dict(groups=80), dict(groups=81.), dict(height=nan), dict(height=True),
                       dict(origin=row.scan), dict(origin=(inf, 1.)), dict(scan=(0., 8192.)),
                       dict(origin=far), dict(origin=far, scan=(far[0]+15., far[1]))):
            cases.append((replace(row, **change),))
        for field, value in (("executable", True), ("grounded", True), ("scanned", 1), ("scanned", False)):
            forged = replace(row)
            object.__setattr__(forged, field, value)
            cases.append((forged,))
        for i, rows in enumerate(cases):
            with self.subTest(i=i), patch.object(remote, "check", return_value=rows), self.assertRaises(Hold):
                self.preview()

    def test_success_only_reports_a_horizontal_projection(self):
        with patch.object(remote, "check", return_value=(self.row,)):
            result = self.preview()
        self.assertEqual(result.route.stops, (self.row.scan,))
        self.assertIn("世界高度 32.50 米", result.summary())
        self.assertIn("水平投影", result.summary())
        self.assertIn("未实飞", result.summary())

    def test_catalog_or_filter_change_discards_success_and_empty_results(self):
        for rows in ((), (self.row,)):
            def mutate(*args, **kw):
                self.catalog.points.pop()
                return rows

            with patch.object(remote, "check", side_effect=mutate), self.assertRaisesRegex(Hold, "目录"):
                self.preview()
            self.scene("xysg")
            with patch.object(remote, "check", return_value=rows), \
                    patch.object(susu, "load", side_effect=[self.catalog, NS(points=[self.point])]), \
                    self.assertRaisesRegex(Hold, "目录"):
                self.preview()
        scope = Targets()
        with patch.object(remote, "check", return_value=(self.row,)), self.assertRaisesRegex(Hold, "范围"):
            session.target_air_route(self.folder, self.point, scope,
                                     progress=lambda _: object.__setattr__(scope, "family", True))

    def test_cancel_before_load_during_search_and_after_last_sample(self):
        for value in (True, None, 0):
            with self.assertRaises(Hold):
                self.preview(stopped=lambda: value)
        self.read.assert_not_called()
        for poll in (True, False):
            cancelled = []

            def finish(*args, stopped, **kw):
                cancelled.append(True)
                if poll:
                    self.assertTrue(stopped())
                    cancelled.clear()
                return self.row,

            with patch.object(remote, "check", side_effect=finish), self.assertRaisesRegex(Hold, "取消"):
                self.preview(stopped=lambda: bool(cancelled))

    def test_single_twenty_second_budget_includes_loading_and_last_result(self):
        def loaded(*args):
            self.clock += 12.
            return self.terrain, ()

        def finish(*args, stopped, **kw):
            self.clock += 8.
            self.assertTrue(stopped())
            return self.row,

        self.load.side_effect = loaded
        with patch.object(remote, "check", side_effect=finish) as check, self.assertRaisesRegex(Hold, "超时"):
            self.preview()
        check.assert_called_once()
        with self.assertRaisesRegex(Hold, "超时"):
            self.preview(progress=lambda _: setattr(self, "clock", self.clock+20.))
        self.load.assert_called_once()

    def test_final_catalog_read_must_finish_before_deadline(self):
        for finish in (nextafter(30., 0.), 30., 9., nan):
            self.clock = 10.

            def reads():
                yield self.catalog
                self.clock = finish
                yield self.catalog

            with self.subTest(finish=finish), patch.object(remote, "check", return_value=(self.row,)), \
                    patch.object(susu, "load", side_effect=reads()):
                if 10. <= finish < 30.:
                    self.assertIsNotNone(self.preview().route)
                else:
                    with self.assertRaisesRegex(Hold, "超时"):
                        self.preview()

    def test_change_to_models_or_selection_during_search_invalidates_the_result(self):
        def replace_model(*args, **kw):
            remote.EXTRA = remote.EXTRA[:-1] + ((1.15, .15),)
            return self.row,

        with patch.object(remote, "EXTRA", remote.EXTRA), patch.object(remote, "check", side_effect=replace_model), \
                self.assertRaisesRegex(Hold, "模型"):
            self.preview()
        selected = replace(self.point)

        def change_selection(*args, **kw):
            object.__setattr__(selected, "x", selected.x+1.)
            return self.row,

        with patch.object(remote, "check", side_effect=change_selection), self.assertRaisesRegex(Hold, "范围"):
            session.target_air_route(self.folder, selected, Targets())
