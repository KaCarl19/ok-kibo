"""合成同名同址群落、折返路线与定位帧，不读取玩家数据。"""
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import daily_search as ds, habitat_patrol as hp
from src.kibo.patrol import Hold, PROJECTIONS, REGIONS, Route
from src.kibo.patrol_mesh.apc_entry import Capture
from src.kibo.patrol_mesh.apc_network import pixel, world
from src.kibo.records import BEIJING
from src.kibo.susu import SusuPoint


RESET = datetime(2026, 12, 19, 4, tzinfo=BEIJING).timestamp()
GATE, FIRST, TURN, LAST = (4100., 4100.), (4112., 4100.), (4112., 4112.), (4136., 4100.)


def _trial(region: str) -> hp.Trial:
    name = f"{REGIONS[region]} · 短线 1"
    route = Route(name, name, region, (GATE, FIRST, TURN, FIRST, LAST), (FIRST, LAST), 1, 3)
    return hp.Trial(name, 2, 2, 9, 9, "", route, ("a", "b", "c"), groups=(("a",), ("b", "c")))


def _point(region: str, sid: str) -> SusuPoint:
    xy = FIRST if sid == "a" else LAST
    return SusuPoint(sid, "同名群落", "kiboHabitat", "500044", None, region, *xy, None)


def _checked(*trials: hp.Trial, offset: float = 0.) -> tuple[ds.SearchPlan, ds._CheckedSurvey]:
    survey = hp.Survey.__new__(hp.Survey)
    survey.inputs, survey.lines, survey.assignments = {}, {}, []
    points: list[SusuPoint] = []
    for region in REGIONS:
        points.append(SusuPoint("gate", REGIONS[region]+"·简易节点", "transfer", "subTransfer",
                                None, region, *GATE, None))
        for sid in ("a", "b", "c"):
            p = _point(region, sid)
            if sid == "c":
                p = replace(p, x=p.x+offset)
            points.append(p)
            survey.assignments.append(hp.Assignment(p))
    survey.catalog = SimpleNamespace(points=points)
    plan = ds.network_plan(survey, now=RESET)
    with patch.object(survey, "check", return_value=trials):
        batch = ds.check_survey(plan, survey, Mock(return_value=False), Mock(), clock=Mock(return_value=RESET+1))
    return plan, batch


class DailyRouteScope(TestCase):
    def test_selected_segment_preserves_backtrack_but_counts_one_target(self) -> None:
        trial = _trial("xysg")
        for sid in ("b", "c"):
            part = ds.short_section(trial, _point("xysg", sid))
            self.assertEqual(part.route.points, (FIRST, TURN, FIRST, LAST))
            self.assertEqual(part.route.stops, (LAST,))
            self.assertEqual(part.route.targets, 1)
            self.assertEqual(part.groups, (("b", "c"),))
        self.assertEqual(trial.covered, ("a", "b", "c"))
        with self.assertRaises(Hold):
            ds.short_section(trial, _point("fls", "c"))

    def test_assigned_route_checks_the_selected_stop_not_nearest_path_point(self) -> None:
        mesh = SimpleNamespace(map_params=PROJECTIONS["xysg"])
        path = [(i, 0) for i in range(11)]
        points = tuple(pixel(mesh, world(node)) for node in path)
        name = "合成主线"
        leg = {"route": path, "visits": [{"node": path[-1], "ids": ["b", "c"]}]}
        route = Route(name, name, "xysg", (GATE, *points), (points[-1],), 1, 2)
        chosen = _point("xysg", "c")
        for i in (0, 1):
            x, y = points[i]
            row = hp.Assignment(replace(chosen, x=x, y=y), name, 1)
            survey = SimpleNamespace(lines={name: (route, leg)}, assignments=[row])
            if i == 0:  # 虽在途经点上，距指定站 80 米，加上原 5 米余量已超限。
                with self.assertRaises(Hold):
                    ds.assigned_route(survey, row)
            else:
                local = ds.assigned_route(survey, row)
                self.assertEqual((local.points, local.targets), (route.points, 1))
                self.assertEqual(ds.assigned_route(survey, row, whole=True).targets, 2)

    def test_misplaced_nonleading_member_invalidates_line(self) -> None:
        for region in REGIONS:
            trial = _trial(region)
            p = _point(region, "c")
            offset = 78. * 8192 / PROJECTIONS[region][2]
            with self.subTest(region=region), self.assertRaises(Hold):
                ds.short_section(trial, replace(p, x=p.x+offset))
            plan, batch = _checked(trial, offset=offset)
            self.assertEqual(ds.shortlist(plan, batch, now=RESET+2), ())

    def test_region_local_dedup_selection_and_explicit_whole_line(self) -> None:
        trial = _trial("xysg")
        plan, batch = _checked(trial, trial, _trial("fls"))
        rows = ds.shortlist(plan, batch, now=RESET+2)
        self.assertEqual([(r.region, r.count) for r in rows], [("xysg", 3), ("fls", 3)])
        chosen = _point("fls", "c")
        fix = Capture(1, RESET+2.01, RESET+2, "fls", GATE, PROJECTIONS["fls"][2]/8192, True, False)
        visible = (_point("xysg", "c"), chosen, chosen)
        self.assertEqual(ds.nearest_entry(plan, batch, fix, 1, visible, now=RESET+2.1), (2, chosen, 0.))
        line = rows[1].trial.alternative
        assert line is not None
        route = replace(line, key="network-preview/fls/"+line.key)
        guide = ds.Guide.whole(plan, batch, route, chosen, now=RESET+2)
        self.assertEqual((guide.stations, guide.route.targets), ((1, 4), 3))
        self.assertEqual(guide.section.groups, trial.groups)
        with self.assertRaises(Hold):
            ds.nearest_entry(plan, batch, fix, 2, visible, now=RESET+2.1)

    def test_single_guide_rejects_relabelled_whole_or_extra_tail(self) -> None:
        trial = _trial("xysg")
        plan, _ = _checked(trial)
        item = ds.short_section(trial, _point("xysg", "a"))
        ds.Guide(plan, item, now=RESET+2)
        assert trial.alternative is not None
        for route in (replace(trial.alternative, key=item.route.key),
                      replace(item.route, points=(GATE, FIRST, TURN))):
            with self.subTest(route=route), self.assertRaises(Hold):
                ds.Guide(plan, replace(item, route=route), now=RESET+2)

    def test_recheck_live_lookup_at_return_for_age_rollback_and_reset(self) -> None:
        plan, batch = _checked(_trial("xysg"))
        point = _point("xysg", "c")
        fresh = Capture(1, RESET+2.01, RESET+2, "xysg", GATE, PROJECTIONS["xysg"][2]/8192, True, False)
        with patch.object(ds, "time") as clock:
            clock.time.side_effect = (RESET+2.1, RESET+2.65)
            self.assertEqual(ds.nearest_entry(plan, batch, fresh, 1, (point,)), (1, point, 0.))
        for start, finish in ((RESET+3, RESET+3.7), (RESET+3, RESET+2.99),
                              (RESET+86399.9, RESET+86400)):
            fix = Capture(1, start-.01, start-.02, "xysg", GATE, PROJECTIONS["xysg"][2]/8192, True, False)
            with self.subTest(finish=finish), patch.object(ds, "time") as clock:
                clock.time.side_effect = (start, finish)
                with self.assertRaises(Hold):
                    ds.nearest_entry(plan, batch, fix, 1, (point,))
