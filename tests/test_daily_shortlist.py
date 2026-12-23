"""只在内存中生成双图目录、预检结果和定位帧，不接入任务或玩家记录。"""
from dataclasses import FrozenInstanceError, replace
from datetime import datetime
from hashlib import sha256
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import daily_search as ds, habitat_patrol as hp, susu
from src.kibo.mesh_sketch import Drafts
from src.kibo.patrol import Hold, PROJECTIONS, REGIONS, Route
from src.kibo.patrol_mesh import apc_verify
from src.kibo.patrol_mesh.apc_entry import Capture
from src.kibo.patrol_mesh.apc_flight import Terrain
from src.kibo.patrol_mesh.apc_network import pixel
from src.kibo.records import BEIJING


RESET = datetime(2026, 12, 19, 4, tzinfo=BEIJING).timestamp()
GATE = (4100., 4110.)
NODES = ((4112., 4110.), (4124., 4110.), (4136., 4110.))


def line(region="xysg", groups=(("a", "ab"), ("b",)), *, detour=False, number=1):
    name = f"{REGIONS[region]} · {'绕行短线' if detour else '短线'} {number}"
    ids = tuple(uid for group in groups for uid in group)
    stops = (NODES[-1],) if len(groups) == 1 else (NODES[0], NODES[-1])
    route = Route(name, name, region, (GATE, *NODES), stops, number, len(ids))
    return hp.Trial(name, len(groups), len(groups), 9, 9, "", route, ids, groups=groups)


class DailyShortlist(TestCase):
    def setUp(self):
        survey = self.survey = hp.Survey.__new__(hp.Survey)
        survey.catalog = NS(points=[])
        survey.lines, survey.assignments, survey.inputs, survey.documents = {}, [], {}, {}
        self.gates = {}
        for region in REGIONS:
            # 跨图同编号和同坐标；同区多个同名同址群落。不能只按名称、像素或编号排重。
            gate = susu.SusuPoint("gate", REGIONS[region]+"·简易节点", "transfer", "subTransfer",
                                  None, region, *GATE, None)
            self.gates[region] = gate
            survey.catalog.points.append(gate)
            for sid in ("a", "ab", "b", "c", "d"):
                point = susu.SusuPoint(sid, "合成群落", "kiboHabitat", "500044", None,
                                       region, *NODES[1], None)
                survey.catalog.points.append(point)
                survey.assignments.append(hp.Assignment(point))
        self.plan = ds.network_plan(survey, now=RESET)
        self.notify = Mock()

    def check(self, rows, *, plan=None, stopped=lambda: False, clock=lambda: RESET+1):
        # 保留真正的 Survey.check 逐区收集和通知流程。只替换地形加载与耗时试算。
        with patch.object(hp, "load", side_effect=lambda folder, r, cat:
                          NS(region=r, mesh=NS(map_params=PROJECTIONS[r]))), \
                patch.object(hp, "cached", return_value=()), patch.object(hp, "caution_cells", return_value=set()), \
                patch.object(hp, "alternatives", side_effect=lambda terrain, *_: rows.get(terrain.region, ())):
            self.survey.folder = None
            return ds.check_survey(plan or self.plan, self.survey, stopped, self.notify, clock=clock)

    def choices(self, *trials):
        return ds.shortlist(self.plan, self.check({"xysg": trials}), now=RESET+2)

    def test_original_planner_and_nine_models_to_guide(self):
        # 原站、全层覆盖、净空、九组连续飞行、独立 verify 和 Guide 都走真实函数。
        cx, cz, side = PROJECTIONS["xysg"]
        mesh = NS(region="xysg", map_params=(cx, cz, side), hits=lambda x, z: ((10., 0),),
                  levels=lambda x, z: (10.,),
                  world=lambda x, y: (cx+(x-4096.)*side/8192, cz-(y-4096.)*side/8192))
        terrain = Terrain(mesh, lambda a, b: ((10., 90.),), lambda a, b: True)
        gate = replace(self.gates["xysg"], x=pixel(mesh, (-12., 4.))[0], y=pixel(mesh, (-12., 4.))[1])
        sites = [susu.SusuPoint(uid, "合成群落", "kiboHabitat", None, None, "xysg",
                               *pixel(mesh, (x, 4.)), None) for uid, x in (("a", 4.), ("b", 165.))]
        self.survey.catalog.points = [gate, *sites]
        self.survey.assignments = [hp.Assignment(p) for p in sites]
        self.survey.folder = None
        plan = ds.network_plan(self.survey, ("xysg",), now=RESET)
        cells = {(i, 0): (26., 46.) for i in range(13)}
        with patch.object(hp, "load", return_value=terrain), patch.object(hp, "cached", return_value=()), \
                patch.object(hp, "nodes", return_value=cells), patch.object(apc_verify, "nodes", return_value=cells), \
                patch.object(hp, "traverse", wraps=hp.traverse) as calls:
            batch = ds.check_survey(plan, self.survey, lambda: False, self.notify, clock=lambda: RESET+1)
        self.assertEqual({c.args[3:5] for c in calls.call_args_list}, set(hp.SCENARIOS + hp.EXTRA))
        self.assertTrue(all(callable(c.kwargs["check_motion"]) for c in calls.call_args_list))
        rows = ds.shortlist(plan, batch, now=RESET+2)
        self.assertEqual([s for row in rows for s in row.covered], ["a", "b"])
        for row in rows:
            self.assertEqual(row.entry, gate.name)
            for group, item in zip(row.groups, row.sections, strict=True):
                guide = ds.Guide(plan, item, now=RESET+2)
                self.assertEqual(guide.section.groups, (group,))
                self.assertEqual(guide.index, 0)

    def test_preserve_raw_result_and_all_groups_for_ui(self):
        normal = line()
        extra = line(groups=(("c",),), detour=True)
        batch = self.check({"xysg": [normal, extra]})
        self.assertEqual(tuple(batch), (normal, extra))
        self.assertEqual(len(batch), 2)
        self.assertIs(batch[1], extra)
        self.assertEqual([call.args[0] for call in self.notify.call_args_list], list(batch))
        with patch.object(self.survey, "check", side_effect=AssertionError("不能二次预检")):
            rows = ds.shortlist(self.plan, batch, now=RESET+2)
            self.assertEqual(ds.shortlist(self.plan, batch, now=RESET+3), rows)
        self.assertIs(type(rows), tuple)
        first, second = rows
        self.assertIs(first.trial, normal)
        self.assertIs(second.trial, extra)
        self.assertEqual((first.region, first.entry, first.sid), ("xysg", self.gates["xysg"].name, "a"))
        self.assertIs(first.point, self.survey.assignments[0].point)
        self.assertEqual(first.groups, (("a", "ab"), ("b",)))
        self.assertEqual(tuple(p.sid for p in first.points), first.covered)
        self.assertEqual(first.covered, ("a", "ab", "b"))
        self.assertEqual(first.count, 3)
        self.assertAlmostEqual(first.metres, 36.*PROJECTIONS["xysg"][2]/8192)
        self.assertEqual(first.sections[0], ds.short_section(normal, first.points[1]))
        self.assertEqual(first.sections[1].route.points, NODES)
        self.assertEqual(second.sections[0].route.points, (GATE, *NODES))
        with self.assertRaises(FrozenInstanceError):
            first.entry = "改名"

    def test_filter_failed_near_remote_and_non_observation_results(self):
        trial = line()
        remote = replace(trial.alternative, key="remote/xysg/1")
        rejects = [hp.Trial("主线", 1, 1, 9, 9, ""), replace(trial, alternative=remote),
                   replace(trial, passed=81, attempts=81), replace(trial, near=True),
                   replace(trial, reason="末段失败"), replace(trial, reason=None),
                   replace(trial, attempts=8, passed=8), replace(trial, passed=8),
                   replace(trial, passed=9.), replace(trial, prefix=1),
                   replace(trial, stops=True), replace(trial, name="主线"),
                   replace(trial, alternative=replace(trial.alternative, key=trial.name[::-1]))]
        self.assertEqual(self.choices(*rejects), ())
        self.assertEqual([row.trial for row in self.choices(*rejects, trial)], [trial])

    def test_reject_missing_wrong_or_incomplete_group_identity(self):
        trial = line()
        for change in (dict(groups=()), dict(groups=(("a",), ())), dict(groups=(("a",), ("b", "ab"))),
                       dict(covered=("a", "b")), dict(covered=("a", "a", "b"), groups=(("a", "a"), ("b",))),
                       dict(covered=("a", "ab", "x"), groups=(("a", "ab"), ("x",))),
                       dict(alternative=replace(trial.alternative, targets=2))):
            with self.subTest(change=change):
                self.assertEqual(self.choices(replace(trial, **change)), ())

    def test_recheck_later_stops_and_do_not_join_or_truncate(self):
        trial = line()
        route = trial.alternative
        for change in (dict(stops=(NODES[0], NODES[0])), dict(stops=(GATE, NODES[-1])),
                       dict(stops=(NODES[-1], NODES[0])), dict(stops=(NODES[0], NODES[1])),
                       dict(points=(GATE, NODES[0], (6000., 4100.), NODES[-1])),
                       dict(points=(*route.points, GATE))):
            with self.subTest(change=change):
                self.assertEqual(self.choices(replace(trial, alternative=replace(route, **change))), ())

    def test_no_ambiguity_or_nearest_station_substitution(self):
        gate = self.gates["xysg"]
        for change in (dict(sub="sceneBorderTransfer"), dict(prereq="前置"), dict(x=gate.x+.01)):
            self.survey.catalog.points[0] = replace(gate, **change)
            self.assertEqual(self.choices(line()), ())
        self.survey.catalog.points[0] = gate
        for other in (replace(gate, sid="other", name="合成第二站"),
                      replace(gate, region="fls", sid="other", x=5000.),
                      replace(gate, sid="border", x=gate.x+1., name="其他场景", sub="sceneBorderTransfer")):
            self.survey.catalog.points.append(other)
            self.assertEqual(self.choices(line()), ())
            self.survey.catalog.points.pop()

    def test_deduplicate_whole_routes_only_within_region(self):
        first = line()
        overlap = line(groups=(("b", "d"),), number=2)
        extra = line(groups=(("d",),), detour=True)
        city = line("fls")
        batch = self.check({"xysg": [first, first, overlap, extra], "fls": [city]})
        rows = ds.shortlist(self.plan, batch, now=RESET+2)
        self.assertEqual([row.trial for row in rows], [first, extra, city])
        self.assertEqual(sum(row.count for row in rows), 7)
        self.assertEqual(overlap.covered, ("b", "d"))

    def test_scope_day_and_unbound_results(self):
        plan = ds.network_plan(self.survey, ("xysg",), now=RESET)
        batch = self.check({"xysg": [line(), line("fls")]}, plan=plan)
        self.assertEqual([r.region for r in ds.shortlist(plan, batch, now=RESET+1)], ["xysg"])
        for p, result, when in ((self.plan, batch, RESET+1), (replace(plan), batch, RESET+1),
                                (plan, batch, RESET-1), (plan, batch, RESET+.99),
                                (plan, batch, RESET+86400), (plan, tuple(batch), RESET+1)):
            with self.assertRaises(Hold):
                ds.shortlist(p, result, now=when)
        store = Drafts()
        store.commit("xysg", (GATE, NODES[0]))
        with self.assertRaises(Hold):
            self.check({}, plan=ds.drawn_plan(("xysg",), store=store, now=RESET))

    def test_same_name_cannot_replace_another_batches_trial(self):
        first, later = line(), line(groups=(("c",),))
        self.assertEqual(first.name, later.name)
        batch = self.check({"xysg": [first]})
        other = self.check({"xysg": [later]})
        with self.assertRaises(AttributeError):
            batch.trials = other.trials
        with self.assertRaises(TypeError):
            replace(batch, trials=other.trials)
        with self.assertRaises(Hold):
            ds.shortlist(self.plan, other.trials, now=RESET+2)
        self.assertIs(ds.shortlist(self.plan, batch, now=RESET+2)[0].trial, first)
        self.assertIs(ds.shortlist(self.plan, other, now=RESET+2)[0].trial, later)

    def test_expired_or_cancelled_mid_check_returns_no_batch(self):
        for stop in (True, False):
            self.notify.reset_mock()
            with self.assertRaises(Hold):
                self.check({"xysg": [line()]}, stopped=lambda: stop and self.notify.called,
                           clock=lambda: RESET+86400 if not stop and self.notify.called else RESET+1)
            self.notify.assert_called_once()

    def test_backdated_and_changed_assignment_cannot_be_reused(self):
        with self.assertRaises(Hold):
            self.check({"xysg": [line()]}, clock=lambda: RESET+2 if not self.notify.called else RESET+1)
        batch = self.check({"xysg": [line()]})
        p = self.survey.assignments[0].point
        self.survey.assignments[0] = hp.Assignment(replace(p, x=p.x+1.))
        with self.assertRaises(Hold):
            ds.shortlist(self.plan, batch, now=RESET+2)

    def test_changed_original_sources_or_directory_invalidate_batch(self):
        self.survey.inputs["mock"] = sha256(b"frozen").hexdigest()
        self.plan = ds.network_plan(self.survey, now=RESET)
        with patch.object(ds, "read_file", return_value=b"frozen") as read, \
                patch.object(hp, "read_file", return_value=b"frozen"):
            batch = self.check({"xysg": [line()]})
            read.return_value = b"changed"
            with self.assertRaises(Hold):
                ds.shortlist(self.plan, batch, now=RESET+2)
            read.return_value = b"frozen"
            self.survey.catalog.points[0] = replace(self.gates["xysg"], name="改名入口")
            with self.assertRaises(Hold):
                ds.shortlist(self.plan, batch, now=RESET+2)

    def test_guide_stops_without_advancing_or_marking(self):
        first, second = self.choices(line(), line(groups=(("c",),), detour=True))
        selected = first.sections[0]
        guide = ds.Guide(self.plan, selected, now=RESET+1)
        for i, xy in enumerate((GATE, GATE, NODES[0], NODES[0])):
            wall = RESET+2+i*.2
            fix = Capture(1, wall+.01, wall, "xysg", xy, PROJECTIONS["xysg"][2]/8192, True, False)
            message = guide.update(fix, 1, wall+.02, 10+i*.2)
        self.assertIn("未确认实扫", message)
        self.assertTrue(guide.closed)
        self.assertIs(guide.section, selected)
        self.assertNotEqual(guide.section, second.sections[0])
        self.assertFalse(self.survey.lines)
        self.assertTrue(all(not row.stop and not row.line for row in self.survey.assignments))

    def full_route(self, trial=None):
        trial = trial or line()
        batch = self.check({"xysg": [trial]})
        item, = ds.shortlist(self.plan, batch, now=RESET+2)
        route = replace(trial.alternative, key="network-preview/xysg/"+trial.name)
        return batch, item.point, route

    @staticmethod
    def fix(xy, offset=0., region="xysg"):
        stamp = RESET+3+offset
        return Capture(1, stamp+.01, stamp, region, xy, PROJECTIONS[region][2]/8192, True, False)

    def test_guide_whole_tracks_original_stops_without_new_legs(self):
        batch, point, route = self.full_route()
        guide = ds.Guide.whole(self.plan, batch, route, point, now=RESET+2)
        self.assertEqual(guide.stations, (1, 3))
        self.assertEqual(guide.route.points, (GATE, *NODES))
        messages = []
        for i, xy in enumerate(p for p in route.points for _ in range(2)):
            f = self.fix(xy, i*.2)
            messages.append(guide.update(f, 1, f.received+.01, 10+i*.2))
        self.assertIn("1/2 站 · 2 处", messages[1])
        self.assertIn("2/2 站 · 1 处", messages[3])
        self.assertIn("观察位", messages[-2])
        self.assertIn("未确认实扫", messages[-1])
        self.assertTrue(guide.closed)
        self.assertEqual(guide.index, 4)
        self.assertIsNone(guide.last)
        self.assertFalse(self.survey.lines)

    def test_whole_rejects_wrong_plan_route_site_and_changed_day(self):
        batch, point, route = self.full_route()
        for candidate, result, path, p, stamp in (
                (replace(self.plan), batch, route, point, RESET+3),
                (self.plan, tuple(batch), route, point, RESET+3),
                (self.plan, batch, replace(route, points=route.points[:-1]), point, RESET+3),
                (self.plan, batch, replace(route, stops=route.stops[::-1]), point, RESET+3),
                (self.plan, batch, route, replace(point, region="fls"), RESET+3),
                (self.plan, batch, route, replace(point, sid="d"), RESET+3),
                (self.plan, batch, route, point, RESET+86400)):
            with self.assertRaises(Hold):
                ds.Guide.whole(candidate, result, path, p, now=stamp)

    def test_cross_station_keeps_generation_and_time_checks(self):
        batch, point, route = self.full_route()
        for changed in (dict(generation=2), dict(valid=False), dict(frame=RESET+86400)):
            guide = ds.Guide.whole(self.plan, batch, route, point, now=RESET+2)
            for i, xy in enumerate((GATE, GATE, NODES[0], NODES[0])):
                f = self.fix(xy, i*.2)
                guide.update(f, 1, f.received+.01, i*.2)
            self.assertEqual(guide.index, 2)
            f = replace(self.fix(NODES[1], .8), **changed)
            guide.update(f, f.generation, RESET+3.82, .8)
            self.assertTrue(guide.closed)
            self.assertEqual(guide.index, 2)

    def test_one_location_cannot_consume_two_overlapping_waypoints(self):
        raw = line(groups=(("a",),))
        end = (GATE[0]+6., GATE[1])
        trial = replace(raw, alternative=replace(raw.alternative, points=(GATE, end), stops=(end,)))
        batch, point, route = self.full_route(trial)
        for x in (1., 2.9, 3., 3.1, 5.):
            guide = ds.Guide.whole(self.plan, batch, route, point, now=RESET+2)
            for i in range(8):
                f = self.fix((GATE[0]+x, GATE[1]), i*.2)
                guide.update(f, 1, f.received+.01, i*.2)
            self.assertEqual(guide.index, int(x < 3.))
            self.assertFalse(guide.closed)

    def test_nearest_entry_visible_and_same_region_only(self):
        local = line()
        batch = self.check({"xysg": [line(groups=(("c",),), detour=True), local], "fls": [line("fls")]})
        rows = ds.shortlist(self.plan, batch, now=RESET+2)
        visible = tuple(p for row in rows for p in row.points)
        found = ds.nearest_entry(self.plan, batch, self.fix(GATE), 1, visible, now=RESET+3.02)
        self.assertEqual(found, (2, rows[1].point, 0.))
        self.assertEqual(ds.nearest_entry(self.plan, batch, self.fix(GATE, region="fls"), 1,
                                          visible, now=RESET+3.02), (3, rows[2].point, 0.))
        chosen = rows[1].points[-1]
        self.assertEqual(ds.nearest_entry(self.plan, batch, self.fix(GATE), 1,
                                          (chosen,), now=RESET+3.02), (2, chosen, 0.))
        for options, fix in (((), self.fix(GATE)), ((rows[2].point,), self.fix(GATE)),
                             ((chosen,), self.fix(GATE, -1.)), (visible, None),
                             (visible, replace(self.fix(GATE), valid=False)),
                             (visible, replace(self.fix(GATE), scale=1.)),
                             (visible, replace(self.fix(GATE), generation=2))):
            with self.assertRaises(Hold):
                ds.nearest_entry(self.plan, batch, fix, 1, options, now=RESET+3.02)
