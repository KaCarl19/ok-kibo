"""同一原路网、绘制草稿及独立定位帧。只读模拟。"""
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
from math import nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from src.kibo import daily_search as ds, habitat_patrol as hp, susu
from src.kibo.mesh_sketch import Drafts
from src.kibo.patrol import Hold, Route, PROJECTIONS
from src.kibo.patrol_mesh.apc_entry import Capture
from src.kibo.patrol_mesh.apc_network import pixel, world
from src.kibo.records import BEIJING


REGION = "xysg"
START = datetime(2026,12,19,4,0,tzinfo=BEIJING).timestamp()
ORIGIN = (4050.,4100.)
END = (4062.,4100.)
S = PROJECTIONS[REGION][2]/8192


def fixtures():
    mesh = NS(map_params=PROJECTIONS[REGION])
    name = "原始线"
    path = [(1,1),(2,1),(1,1),(1,2)]
    coords = tuple(pixel(mesh,world(node)) for node in path)
    visits = [{"node":path[3],"ids":["b","c"]},{"node":path[0],"ids":["a"]}]
    route = Route(name,name,REGION,(ORIGIN,*coords),(coords[0],coords[3]),1,3)
    leg = {"route":path,"visits":visits}
    p = susu.SusuPoint("a","浮蝶","kiboHabitat","500044",None,REGION,*coords[0],None)
    rows = [hp.Assignment(p,name,1),hp.Assignment(replace(p,sid="b"),name,2),
            hp.Assignment(replace(p,sid="c"),name,2), hp.Assignment(replace(p,sid="d")),
            hp.Assignment(replace(p,sid="a",region="fls"))]
    return NS(lines={name:(route,leg)},assignments=rows,inputs={},catalog=NS(points=[a.point for a in rows]))


def capture(t, xy=ORIGIN):
    return Capture(4,t+.02,t,REGION,xy,S,True,False)


class DaySearch(TestCase):
    def setUp(self):
        self.data = fixtures()
        self.store = Drafts()
        self.store.commit(REGION,(ORIGIN,END))

    def plan(self, *, now=START+2):
        return ds.drawn_plan(store=self.store,now=now)

    def test_day_exact_utc8_split_and_invalid_clock(self):
        self.assertNotEqual(ds.game_day(START-1e-4), ds.game_day(START))
        self.assertEqual(ds.game_day(START+86399), ds.game_day(START))
        for t in (True, 0, float("nan"), float("inf"), "0"):
            with self.assertRaises(Hold):
                ds.game_day(t)

    def test_last_representable_old_frame_cannot_cross_reset(self):
        last = nextafter(START, 0.)
        self.assertEqual(ds.game_day(last), "2026-12-18")
        self.assertEqual(ds.game_day(START), "2026-12-19")
        guide = self.guide()
        self.assertIn("结束", guide.update(capture(last), 4, START+.04, 9.))
        self.assertEqual(guide.index, 0)
        for stamp in (1e30, 10**400):
            with self.assertRaises(Hold):
                ds.game_day(stamp)

    def test_station_indices_match_order_including_duplicate_cell(self):
        plan = ds.network_plan(self.data)
        self.assertEqual(plan.covered,3)
        self.assertEqual(plan.unplanned,(("xysg","d"),("fls","a")))
        self.assertEqual(plan.sections[0].groups,(("a",),("b","c")))
        self.assertEqual(ds.network_plan(self.data,("fls",)).covered,0)
        row = self.data.assignments[2]
        route = plan.sections[0].route
        part = ds.assigned_route(self.data,row)
        self.assertEqual(part.points, route.points[1:])
        self.assertEqual(ds.assigned_route(self.data,row,whole=True).points,route.points)
        for other in (replace(row,stop=1),replace(row,stop=True),replace(row,line=""),replace(row,stop=3)):
            with self.assertRaises(Hold):
                ds.assigned_route(self.data,other)

    def test_tampered_directory_missing_duplicate_station_or_pixels(self):
        for mistake in range(7):
            obj = fixtures()
            route,leg = obj.lines["原始线"]
            if mistake==0:
                obj.assignments.pop()
            elif mistake==1:
                obj.assignments.append(obj.assignments[2])
            elif mistake==2:
                obj.catalog.points.pop(0)
            elif mistake==3:
                leg["visits"][0]["ids"].append("b")
            elif mistake==4:
                leg["visits"].append(leg["visits"][0])
            elif mistake==5:
                leg["route"][1] = (True,1)
            else:
                leg["route"][3] = (99,99)
            with self.subTest(mistake=mistake), self.assertRaises(Hold):
                ds.network_plan(obj)

    def test_route_source_changes_stop_plans(self):
        path = Path(self.enterContext(TemporaryDirectory()))/"network"
        path.write_bytes(b"old")
        self.data.inputs[path] = sha256(b"old").hexdigest()
        preset = ds.network_plan(self.data,now=START)
        preset.check_current(now=START+1,check_files=True)
        path.write_bytes(b"altered")
        with self.assertRaises(Hold):
            preset.check_current(now=START+1,check_files=True)
        plan = self.plan()
        self.assertIn("未画线",plan.summary())
        self.store.commit("fls",(ORIGIN,))
        with self.assertRaises(Hold):
            plan.check_current(now=START,store=self.store)
        with self.assertRaises(Hold):
            self.plan()
        self.store.commit("fls",(END,))
        both = self.plan()
        self.assertEqual([s.route.region for s in both.sections],["xysg","fls"])
        self.assertFalse(both.covered)
        with self.assertRaises(Hold):
            both.check_current(now=START+86400,store=self.store)

    def test_same_id_cannot_mask_assignment_or_catalog_drift(self):
        for index in (0, 3):
            obj = fixtures()
            row = obj.assignments[index]
            obj.assignments[index] = replace(row, point=replace(row.point, x=row.point.x+1))
            with self.subTest(index=index), self.assertRaises(Hold):
                ds.network_plan(obj)

    def test_drawn_check_stops_on_rollback_inside_same_day(self):
        plan = self.plan()
        times = iter((START+5., START+5.5, START+5.3))
        def preflight(_, routes, check, report):
            self.assertFalse(check())
            report(1, routes[0], "检查通过")
        with patch.object(ds, "preflight", preflight), self.assertRaises(Hold):
            ds.check_drawn(None, plan, lambda: False, lambda _: None,
                           store=self.store, clock=lambda: next(times))

    def test_drawn_rejects_incomplete_cancel_and_preserves_reason(self):
        plan = self.plan()
        args = (None,plan,lambda:False,lambda text:None)
        def run(routes, check, report):
            self.assertEqual(routes[0],plan.sections[0].route)
            report(1,routes[0],"核对中")
            self.assertFalse(check())
            raise Hold("第 2 段受阻")
        with patch.object(ds,"preflight",side_effect=lambda root,*a:run(*a)):
            with self.assertRaisesRegex(Hold,"新芽山谷.*第 2 段"):
                ds.check_drawn(*args,store=self.store,clock=lambda:START+5)
        with patch.object(ds,"preflight",return_value=()):
            with self.assertRaises(Hold):
                ds.check_drawn(*args,store=self.store,clock=lambda:START+5)
        def change(root,routes,check,report):
            self.store.undo(REGION)
            report(1,routes[0],"1 段静态检查通过")
        with patch.object(ds,"preflight",side_effect=change):
            with self.assertRaises(Hold):
                ds.check_drawn(*args,store=self.store,clock=lambda:START+5)

    def test_short_only_one_approved_stop(self):
        plan = ds.network_plan(self.data)
        route = plan.sections[0].route
        trial = hp.Trial("短线",2,2,9,9,"",route,("a","b","c"),False,(("a",),("b","c")))
        point = self.data.assignments[2].point
        part = ds.short_section(trial,point)
        self.assertEqual(part.route.points, route.points[1:])
        self.assertEqual(part.groups,(("b","c"),))
        for bad in (replace(trial,passed=8),replace(trial,near=True),replace(trial,groups=()),
                    replace(trial,prefix=1),replace(trial,reason="受阻"),replace(trial,covered=("b",)),
                    replace(trial,reason=None),replace(trial,passed=9.),replace(trial,prefix=2.),
                    replace(trial,groups=None)):
            with self.assertRaises(Hold):
                ds.short_section(bad,point)

    def guide(self, now=START):
        plan = self.plan(now=now)
        return ds.Guide(plan,plan.sections[0],store=self.store,now=now)

    def test_follow_never_counts_repeated_frames_or_issues_actions(self):
        g = self.guide()
        f = capture(START)
        for i in range(4):
            self.assertIn("起点",g.update(f,4,START+.04+i*.05,8+i*.05))
        self.assertIn("东",g.update(capture(START+.2),4,START+.24,8.2))
        self.assertEqual(g.index,1)
        self.assertFalse(g.closed)
        for delta in (.4,.6):
            g.update(capture(START+delta,END),4,START+delta+.04,8+delta)
        self.assertIn("未确认实扫", g.closed)
        self.assertIsNone(g.last)

    def test_repeated_frame_does_not_hide_clock_rollback(self):
        fix = capture(START)
        for wall, mono in ((.19, 8.21), (.21, 8.19)):
            g = self.guide()
            for offset in (.04, .2):
                g.update(fix, 4, START+offset, 8.+offset)
            self.assertFalse(g.closed)
            self.assertIn("结束", g.update(fix, 4, START+wall, mono))
            self.assertEqual(g.index, 0)

    def test_invalid_old_new_day_generation_or_discontinuity_never_resumes(self):
        for case in ("day","generation","clock","late","stale","bad","scale","region","jump","repeat","future","draft"):
            with self.subTest(case=case):
                g = self.guide()
                t = START+5
                g.update(capture(t),4,t+.04,3.)
                f = capture(t+.2)
                now, mono = t+.24,3.2
                if case=="day":
                    now += 86400
                elif case=="generation":
                    f = replace(f,generation=6)
                elif case=="clock":
                    mono -= 1
                elif case=="late":
                    f = replace(f,received=f.frame+.151)
                    now,mono=t+.4,3.36
                elif case=="stale":
                    now,mono=t+1.,3.96
                elif case=="bad":
                    f = replace(f,valid=False)
                elif case=="scale":
                    f = replace(f,scale=.33)
                elif case=="region":
                    f = replace(f,region="fls")
                elif case=="jump":
                    f = replace(f,xy=(4200.,4150.))
                elif case=="repeat":
                    f = replace(f,frame=t,received=t+.05)
                elif case=="future":
                    f = replace(f,frame=t+.5,received=t+.52)
                else:
                    self.store.undo(REGION)
                result = g.update(f,f.generation,now,mono)
                self.assertIn("结束",result)
                self.assertEqual(g.update(capture(t+.4),4,t+.44,3.4),result)

    def test_safe_graph_excludes_forbidden_diagonal_before_search(self):
        graph = []
        def starts(t,cat,cells,groups,blocked,stop):
            graph.append((cells,groups))
            return ()
        cells = {(0,0):(23.,25.), (1,1):(23.,25.), (0,1):(23.,25.), (1,0):(23.,25.)}
        with patch.object(hp,"nodes",return_value=cells), patch.object(hp,"caution_cells",return_value={(0,1),(1,0)}), \
                patch.object(hp,"scan_starts",side_effect=starts):
            self.assertFalse(hp.alternatives(NS(region=REGION,mesh=None),(),NS(points=[]),lambda:False))
        safe, groups = graph[0]
        self.assertEqual(set(safe),{(0,0),(1,1)})
        self.assertNotEqual(groups[(0,0)],groups[(1,1)])
        self.assertEqual(len(cells),4)


class DailyMapTests(TestCase):
    def setUp(self) -> None:
        self.mark: dict[str, object] = dict(id="a", region=REGION, x=ORIGIN[0], y=ORIGIN[1],
                                            first=START, last=START, precise_hits=1, edge=False)

    def test_empty_snapshot_never_opens_service_or_records(self) -> None:
        with patch("src.kibo.kibo_marks.KiboMarks.shared", side_effect=AssertionError), \
                patch("src.kibo.records.RecordBook.add", side_effect=AssertionError):
            result = ds.daily_mark_summary([], now=START)
        self.assertEqual((result.day, result.region), ("2026-12-19", None))
        self.assertEqual((result.confirmed, result.suspect, result.total), (0, 0, 0))
        self.assertEqual(result.scanned, 0)
        self.assertFalse(result.executable)

    def test_identity_is_local_to_each_map_and_not_merged_by_distance(self) -> None:
        rows = [self.mark, self.mark.copy(), dict(self.mark, id="b"), dict(self.mark, region="fls"),
                dict(self.mark, region="xll"), dict(self.mark, id="c", edge=True, precise_hits=0)]
        both = ds.daily_mark_summary(rows, now=START)
        self.assertEqual((both.confirmed, both.suspect, both.total), (3, 1, 4))
        first = ds.daily_mark_summary(rows, now=START, region=REGION)
        self.assertEqual((first.region, first.confirmed, first.suspect), (REGION, 2, 1))
        second = ds.daily_mark_summary(tuple(rows), now=START, region="fls")
        self.assertEqual((second.confirmed, second.suspect), (1, 0))
        self.assertEqual((both.scanned, both.executable), (0, False))

    def test_real_store_snapshot_uses_original_grades_and_no_writeback(self) -> None:
        from src.kibo.kibo_marks import KiboMarks, is_confirmed

        path = Path(self.enterContext(TemporaryDirectory())) / "test-marks.json"
        store = KiboMarks(path, lambda: START)
        store.observe(REGION, *ORIGIN, True)
        first = store.marks(include_suspect=True)
        before = path.read_bytes()
        self.assertEqual(ds.daily_mark_summary(first, now=START).suspect, 1)
        self.assertEqual(path.read_bytes(), before)
        store.observe(REGION, *END, False, frame_key=(1, 2))
        second = store.marks(include_suspect=True)
        self.assertEqual(first[0]["id"], second[0]["id"])
        self.assertFalse(is_confirmed(first[0]))
        self.assertTrue(is_confirmed(second[0]))
        self.assertEqual(ds.daily_mark_summary(second, now=START).confirmed, 1)
        self.assertTrue(store.delete(second[0]["id"]))
        self.assertEqual(ds.daily_mark_summary(store.marks(include_suspect=True), now=START).total, 0)

    def test_review_and_edge_evidence_cannot_be_promoted_by_repetition_or_flag(self) -> None:
        edge = dict(self.mark, precise_hits=0, edge=True, confirmed=True)
        review = dict(self.mark, id="b", review="历史零散命中", confirmed=True)
        rows = [edge, review, edge, review]
        original = [row.copy() for row in rows]
        report = ds.daily_mark_summary(rows, now=START)
        self.assertEqual((report.confirmed, report.suspect), (0, 2))
        self.assertEqual(rows, original)

    def test_conflicting_identity_is_refused_in_either_order(self) -> None:
        for other in (dict(self.mark, x=END[0]), dict(self.mark, precise_hits=0),
                      dict(self.mark, review="待核")):
            for pair in ((self.mark, other), (other, self.mark)):
                with self.subTest(pair=pair), self.assertRaises(Hold):
                    ds.daily_mark_summary(pair, now=START)

    def test_four_am_filters_old_marks_even_when_ids_repeat(self) -> None:
        midnight = START - 4*3600
        last = nextafter(START, 0.)
        old = dict(self.mark, first=midnight-1, last=midnight-1)
        self.assertEqual(ds.daily_mark_summary([old], now=midnight).confirmed, 1)
        old.update(last=last)
        self.assertEqual(ds.daily_mark_summary([old], now=last).day, "2026-12-18")
        self.assertEqual(ds.daily_mark_summary([old], now=START).total, 0)
        with patch.object(ds.time, "time", return_value=START):
            report = ds.daily_mark_summary([old, dict(self.mark, precise_hits=0)])
        self.assertEqual((report.day, report.confirmed, report.suspect), ("2026-12-19", 0, 1))
        self.assertEqual(ds.daily_mark_summary([self.mark], now=START+86400).total, 0)

    def test_invalid_times_and_mixed_day_observation_are_refused(self) -> None:
        for changes in ({"first": START-1}, {"first": START+1}, {"first": None}, {"last": True},
                        {"last": float("nan")}, {"last": START+1}, {"last": 10**400}):
            with self.subTest(changes=changes), self.assertRaises(Hold):
                ds.daily_mark_summary([self.mark | changes], now=START)
        with self.assertRaises(Hold):
            ds.daily_mark_summary([self.mark], now=nextafter(START, 0.))
        for stamp in (False, 0, float("nan"), float("inf"), 10**400):
            with self.subTest(stamp=stamp), self.assertRaises(Hold):
                ds.daily_mark_summary([], now=stamp)

    def test_bad_records_cannot_return_partial_counts(self) -> None:
        for changes in ({"id": " "}, {"id": " a"}, {"id": None}, {"x": -1}, {"y": 8192},
                        {"x": float("nan")}, {"y": 10**400}, {"x": False}, {"restored": "no"},
                        {"precise_hits": True}, {"precise_hits": -1}, {"region": None}):
            with self.subTest(changes=changes), self.assertRaises(Hold):
                ds.daily_mark_summary([self.mark, dict(self.mark, id="b") | changes], now=START)
        with self.assertRaises(Hold):
            ds.daily_mark_summary([{}], now=START)
        with self.assertRaises(Hold):
            ds.daily_mark_summary([], region="xll", now=START)
