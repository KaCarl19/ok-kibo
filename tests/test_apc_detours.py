"""独立短线在合成地图上的完整模拟、全图预检、远端排重。无现场或落盘。"""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from src.kibo import daily_search, foot_approach, habitat_patrol as hp, nearby_patrol, susu
from src.kibo.patrol import Hold, PROJECTIONS, Route, VERSION
from src.kibo.patrol_mesh import apc_detours as d, apc_network as net, apc_remote, apc_verify
from src.kibo.patrol_mesh.apc_flight import Terrain


def running():
    return False


class Detours(TestCase):
    def setUp(self):
        # 用小型合成数据替换归档与空中格生成，保留原起升、飞控、避让及独立路线复核。
        self.scene("xysg")
        self.original = self.enterContext(patch.object(susu, "load", side_effect=lambda: self.catalog))
        self.archives = self.enterContext(patch.object(foot_approach, "_verified_links", return_value=((), ())))
        for module in (hp, net, apc_verify):
            self.enterContext(patch.object(module, "nodes", new=lambda *args: self.cells))

    def scene(self, region):
        cx, cz, side = PROJECTIONS[region]
        mesh = NS(region=region, version=VERSION, map_params=(cx, cz, side),
                  world=lambda x, y: (cx+(x-4096.)*side/8192, cz-(y-4096.)*side/8192),
                  hits=lambda x, z: ((10., 0),), levels=lambda x, z: (10.,),
                  vertices=(), triangles=(), first=(), tags=(), origin=(), rot=(), grid=())
        self.t = Terrain(mesh, lambda a, b: [(10., 90.)], lambda a, b: True)
        self.t.verified_folder = Path(VERSION)
        self.volumes = tuple(NS(scale=s, base=0., side=64//s, ny=100, bounds=(), chunks={})
                             for s in ((1,) if region == "xysg" else (1, 2)))
        self.cells = {(i, 0): (26., 46.) for i in range(13)}
        self.gate = self.point("gate", -12., "transfer", "合成平原·简易节点", "subTransfer")
        self.sites = [self.point("a", 4.), self.point("b", 165.), self.point("c", 165.),
                      self.point("far", 310.)]
        self.events = [self.point(k, x, k) for x, k in
                       ((-160., "exploreChallenge"), (-180., "kiboDuel"), (-200., "boss"))]
        self.catalog = NS(points=[self.gate, *self.sites, *self.events])

    def point(self, sid, x, category="kiboHabitat", name="群落", sub=None):
        return susu.SusuPoint(sid, name, category, sub, None, self.t.region,
                              *net.pixel(self.t.mesh, (x, 4.)), None)

    def compute(self, exclude=(), stopped=running):
        return d.detours(self.t, self.volumes, self.catalog, exclude, stopped)

    def local(self, stopped=running):
        return hp.alternatives(self.t, self.volumes, self.catalog, stopped)

    def survey(self):
        plan = hp.Survey.__new__(hp.Survey)
        plan.folder, plan.catalog = Path(VERSION), self.catalog
        plan.inputs, plan.lines, plan.documents = {}, {}, {}
        plan.assignments = [hp.Assignment(p) for p in self.sites]
        return plan

    def base_only_at_first_cell(self):
        self.enterContext(patch.object(hp, "scan_starts", return_value=(("gate", 27.5, (0, 0)),)))
        self.enterContext(patch.object(hp, "routes", return_value=[[(0, 0)]]))

    def test_original_traverse_all_nine_cases_and_each_group_is_previewable(self):
        for region in PROJECTIONS:
            with self.subTest(region=region):
                self.scene(region)
                self.catalog.points.append(replace(self.sites[0], region="fls" if region == "xysg" else "xysg"))
                with patch.object(hp, "traverse", wraps=hp.traverse) as traverse, \
                        patch.object(d, "verify", wraps=d.verify) as verify:
                    row, = self.compute()
                self.assertEqual([c.args[3:5] for c in traverse.call_args_list], list(hp.SCENARIOS+hp.EXTRA))
                self.assertTrue(all(callable(c.kwargs["check_motion"]) for c in traverse.call_args_list))
                self.assertEqual((row.passed, row.attempts, row.stops, row.prefix), (9, 9, 2, 2))
                self.assertEqual(row.groups, (("a",), ("b", "c")))
                self.assertEqual(row.covered, ("a", "b", "c"))
                self.assertEqual(row.alternative.points[0], (self.gate.x, self.gate.y))
                self.assertEqual(row.alternative.targets, 3)
                self.assertFalse(row.near)
                self.assertEqual(verify.call_args.args[3]["missing"], ["far"])
                for p in self.sites[:3]:
                    section = daily_search.short_section(row, p)
                    self.assertIn(p.sid, section.groups[0])
                self.assertNotIn("ground", vars(self.t))
                self.assertNotIn("profile", vars(self.t))

    def test_survey_keeps_original_near_separate_and_supplements_once(self):
        self.base_only_at_first_cell()
        plan = self.survey()
        progress = []
        with patch.object(hp, "load", return_value=self.t), patch.object(hp, "cached", return_value=self.volumes), \
                patch.object(d, "detours", wraps=d.detours) as extra:
            results = plan.check(("xysg",), running, progress.append)
        self.assertEqual(progress, list(results))
        self.assertEqual(extra.call_count, 1)
        self.assertEqual(extra.call_args.args[3], {"a"})
        self.assertEqual([row.covered for row in results if not row.near], [("a",), ("b", "c")])
        self.assertEqual([row.covered for row in results if row.near], [("a",)])
        self.assertEqual(plan.lines, {})
        self.assertTrue(all(not a.line and not a.stop for a in plan.assignments))
        with self.assertRaises(Hold):
            plan.check(("xysg", "xysg"), running, progress.append)

    def test_remote_excludes_original_and_detour_but_not_near_only(self):
        self.base_only_at_first_cell()
        plan = self.survey()
        # 近距单独分组，不能用它抹掉本应交给远端试算的编号。
        original = hp.select_lines

        def choose(*args, **kw):
            rows = original(*args, **kw)
            if args[7]:
                return [replace(rows[0], covered=("far",), groups=(("far",),))]
            return rows

        result = apc_remote.RemoteCandidate("xysg", (30., 40.), (70., 40.), 30., ("far",), 81)
        with patch.object(hp, "select_lines", side_effect=choose), \
                patch.object(apc_remote, "load_local", return_value=(self.t, self.volumes)), \
                patch.object(nearby_patrol, "prepare", return_value=(self.cells, set())), \
                patch.object(apc_remote, "check", return_value=(result,)) as check:
            row, = plan.remote(("xysg",), running, lambda _: None)
            self.assertEqual(check.call_args.args[3], {"a", "b", "c"})
            self.assertEqual(row.groups, (("far",),))
            check.return_value = (replace(result, covered=("c",)),)
            with self.assertRaises(Hold):
                plan.remote(("xysg",), running, lambda _: None)

    def test_empty_and_unbound_geometry_keep_old_four_argument_call(self):
        del self.t.verified_folder
        self.base_only_at_first_cell()
        with patch.object(d, "detours", side_effect=AssertionError("无原始地形不补线")):
            self.assertEqual([row.covered for row in self.local() if not row.near], [("a",)])
            self.assertEqual(hp.alternatives(NS(region="xysg", mesh=None), (), NS(points=[]), running), [])
        self.original.assert_not_called()
        self.archives.assert_not_called()

    def test_excluded_same_coordinate_and_no_new_sites(self):
        skip = {"a", "b"}
        row, = self.compute(skip)
        self.assertEqual(row.groups, (("c",),))
        self.assertEqual(skip, {"a", "b"})
        self.assertEqual(self.compute({"a", "b", "c"}), ())
        self.assertEqual(self.compute({"a", "b", "c", "far"}), ())
        for wrong in ("a", {"unknown"}, {False}):
            with self.assertRaises(Hold):
                self.compute(wrong)

    def test_ambiguous_border_or_conditional_station_is_never_an_origin(self):
        for change in (dict(sub="sceneBorderTransfer"), dict(prereq="前置"), dict(region="fls")):
            self.catalog.points[0] = replace(self.gate, **change)
            self.assertEqual(self.compute(), ())
        self.catalog.points[0] = self.gate
        for extra in (replace(self.gate, region="fls"), replace(self.gate, sid="other", sub="sceneBorderTransfer",
                                                                name="跨越场景入口")):
            self.catalog.points.append(extra)
            self.assertEqual(self.compute(), ())
            self.catalog.points.pop()

    def test_caution_blocks_entry_and_diagonal_corner_before_graph_search(self):
        with patch.object(net, "caution_cells", return_value={(-1, 0)}):
            self.assertEqual(self.compute(), ())
        self.cells = {(x, z): (26., 46.) for x in (0, 1) for z in (0, 1)}
        self.catalog.points[1] = self.point("a", 80.)
        with patch.object(net, "caution_cells", return_value={(0, 1), (1, 0)}):
            self.assertEqual(self.compute(), ())
        self.assertEqual(len(self.cells), 4)

    def test_missing_water_stacked_and_forbidden_interior(self):
        for hits in ((), ((10., 1),), ((10., 0), (11., 0))):
            self.t.mesh.hits = lambda x, z: hits if 40. <= x <= 56. else ((10., 0),)
            self.assertEqual(self.compute({"a"}), ())
        self.t.mesh.hits = lambda x, z: ((10., 0),)
        self.t.allowed = lambda a, b: self.t.mesh.world(*b)[0] < 50.
        self.assertEqual(self.compute({"a"}), ())
        self.t.allowed = lambda a, b: True
        self.t.bands = lambda a, b: ()
        self.assertEqual(self.compute(), ())

    def test_change_height_checks_both_adjacent_spans_and_all_layers(self):
        cells = {(i, 0): span for i, span in enumerate(((26., 30.), (26., 30.), (26., 39.),
                                                         (38., 39.), (38., 39.)))}
        path = tuple(cells)
        windows = ((26., 30.), (26., 30.), (38., 39.), (38., 39.))
        sites = {"low-only": (-48., 4.), "both": (-35., 4.), "end": (103., 4.)}
        lookup = hp.ScanCoverage(self.t.mesh, cells, set(), sites, running)
        spans, = d._schedules(27.5, windows, cells[path[-1]], lookup.samples[path[-1]])
        _, bounds = apc_verify.check_path(cells, dict(route=path, spans=spans))
        self.assertEqual(bounds[2, 0], (30., 38.05))
        self.assertIn("low-only", lookup.at((2, 0), 30.))
        self.assertEqual([s["ids"] for s in d._stops(lookup, path, spans, set(sites))], [["both"], ["end"]])
        self.assertFalse(list(d._schedules(27.5, windows, cells[path[-1]], [("end", 72., (10., 160.))])))

    def test_ninth_model_failure_after_last_visit_or_off_path_motion_rejects(self):
        self.cells = {(0, 0): (26., 46.)}
        blocked = net.pixel(self.t.mesh, (-160., 4.))

        def interrupted(t, origin, leg, speed, delay, **kw):
            yield 0, 1., 1.
            if (speed, delay) == hp.EXTRA[-1]:
                if movement:
                    kw["check_motion"](blocked, blocked)
                else:
                    raise Hold("最后一拍失败")

        for movement in (False, True):
            with patch.object(hp, "traverse", side_effect=interrupted) as traverse:
                self.assertEqual(self.compute(), ())
                self.assertEqual(traverse.call_count, 9)

    def test_models_version_voxel_and_catalog_required(self):
        for obj, field, bad in ((self.t.mesh, "version", "old"), (self.t.mesh, "region", "fls"),
                                (self.t, "scale", .33), (self.volumes[0], "scale", 2),
                                (hp, "EXTRA", hp.EXTRA[:-1]), (hp, "EXTRA", hp.EXTRA[:3]+hp.EXTRA[:1])):
            with patch.object(obj, field, bad), self.assertRaises(Hold):
                self.compute()
        self.original.side_effect = lambda: NS(points=self.catalog.points[:-1])
        with self.assertRaises(Hold):
            self.compute()
        self.catalog.points.append(self.sites[0])
        with self.assertRaises(Hold):
            self.compute()

    def test_cancellation_during_search_and_at_final_verify_drops_result(self):
        with self.assertRaises(Hold):
            self.compute(stopped=lambda: True)
        with self.assertRaises(Hold):
            self.local(stopped=lambda: True)
        with patch.object(d, "verify", side_effect=ValueError("独立复核未通过")), self.assertRaises(ValueError):
            self.compute()
        with patch.object(d, "verify", wraps=d.verify) as verify, self.assertRaises(Hold):
            self.compute(stopped=lambda: verify.called)
        self.assertNotIn("profile", vars(self.t))
        with patch.object(hp, "simulate_line", wraps=hp.simulate_line) as sim, self.assertRaises(Hold):
            self.compute(stopped=lambda: sim.called)
        self.assertNotIn("ground", vars(self.t))

    def test_source_change_after_simulation_rejects_batch(self):
        self.original.side_effect = [self.catalog, NS(points=self.catalog.points[1:])]
        with self.assertRaises(Hold):
            self.compute()

    def test_reject_malformed_or_overlapping_extras_without_partial_merge(self):
        self.base_only_at_first_cell()
        route = Route("extra", "额外", "xysg", ((101., 102.), (110., 102.)), ((110., 102.),), targets=1)
        ok = hp.Trial("额外", 1, 1, 9, 9, "", route, ("b",), groups=(("b",),))
        for rows in ((ok, ok), (replace(ok, covered=("a",), groups=(("a",),)),),
                     (replace(ok, covered=("bad",), groups=(("bad",),)),),
                     (replace(ok, alternative=replace(route, region="fls")),),
                     (replace(ok, passed=8),), (replace(ok, near=True),), (replace(ok, groups=(("c",),)),)):
            with patch.object(d, "detours", return_value=rows), self.assertRaises(Hold):
                self.local()
